"""The change requests of a flow (Story 13): the record `<flow folder>/changes.jsonl`.

The user asks for a change of a story or of the whole flow (`AP change add`), and the conductor
applies it at the next safe point of its target. The record is append-only:

    add ──► line 1: id, story, target, state (`recorded`, or `refused` at once), text
    mark ─► later lines: id, story, target, state (`applying`, `applied`, `refused`), task, reason

    id       `c<N>`, counted under the lock of the record; `<flow>.c<N>` names it outside the flow
    story    the story id of the line, or null for the flow
    target   `story` or `flow`: what the user asked for. A change for the flow gets its own lines
             for each story that is not merged
    task     the number of the plan task that holds an applied change
    reason   the fixed class of a refusal (REASONS), never free text
    t        the time of the line

No line stores a state twice: `view` folds the lines of one change. The text is user text. It is
bounded and checked for a secret before any write, and only `view` (`change show`) and the paths
that apply the change read it: `brief` drops it for each other output.

Layer: it imports nothing of the conductor but its record (`conductrec`), so `flow next`, `plan`
and the conductor all read the changes from here.
"""
import re

from . import common, conductrec, decidejob, flowdone, flows, ini, timing

RECORD = 'changes.jsonl'
LOCK = 'changes.lock'  # held while an id is counted and its first line is written
STATES = ('recorded', 'applying', 'applied', 'refused')
FINAL = ('applied', 'refused')  # nothing more happens for this story (or flow)
REASONS = ('story-merged', 'flow-stopping', 'run-finished', 'unknown-story', 'no-decision',
           'no-edit', 'plan-check', 'lost-work', 'uncommitted', 'resume-failed')
TEXT_CHARS = 4000  # the longest change text
ID_RE = re.compile(r'c([0-9]+)')
REF_RE = re.compile(r'(?P<flow>[A-Za-z0-9][A-Za-z0-9._-]*)\.(?P<id>c[0-9]+)')
MANUAL = 'use the manual path: "Mid-Run Requests" in control.md'


def ref_of(flow, cid):
    return f'{flow}.{cid}'


def parse_ref(ref):
    """(flow, id) of a change ref `<flow>.c<N>`."""
    match = REF_RE.fullmatch(ref or '')
    if not match:
        raise flows.FlowError(f'bad change id {ref!r}: it looks like <flow>.c<N>')
    return match['flow'], match['id']


# the record ----------------------------------------------------------------------------------

def lines(flow):
    """Each line of the record, oldest first; a lost state folder comes back from the mirror."""
    folder = common.flow_dir(flow)
    if not (folder / 'flow.json').is_file():
        common.on_missing(folder)
    return [line for line in common.read_jsonl(folder / RECORD)
            if ID_RE.fullmatch(str(line.get('id'))) and line.get('state') in STATES]


def _append(flow, cid, story, target, state, task=None, reason=None, **first):
    if state not in STATES or (reason is not None and reason not in REASONS):
        raise ValueError(f'bad change state {state!r} or reason class {reason!r}')
    common.append_jsonl(common.flow_dir(flow) / RECORD, {
        'id': cid, 'story': story, 'target': target, 'state': state, 'task': task,
        'reason': reason, 't': common.now(), **first})


def mark(flow, cid, state, story=None, task=None, reason=None):
    """Append one line to a known change: its new state for the story (None: for what the user
    named, the story or the flow)."""
    found = view(flow, cid)
    _append(flow, cid, found['story'] if story is None else story, found['target'], state, task,
            reason)


def add(flow, story, text):
    """Record a change of the story (None: of the flow); its view. FlowError: nothing is written.

    A merged story and a flow that stops or ended get a record that is `refused` at once.
    """
    info = flows.require_flow(flow)
    repo = info.get('repo')
    if not timing.driver_steps(repo):
        raise flows.FlowError(f'driver_steps is off: the driver applies no change; {MANUAL}')
    if info.get('kind') != 'complex':
        raise flows.FlowError(f"flow {flow} is {info.get('kind')}: the driver applies a change "
                              f'only in a complex flow; {MANUAL}')
    check_text(text, repo)
    sid = known_story(flow, info, story)
    reason = refusal(info, sid)
    if reason is None and conductrec.pending(flow, flowdone.flow_finished(info), info) is None:
        raise flows.FlowError(f'flow {flow} has no conductor at work, so nothing applies a '
                              f'change; {MANUAL}')
    with common.file_lock(common.flow_dir(flow) / LOCK):
        numbers = [int(line['id'][1:]) for line in lines(flow)]
        cid = f'c{max(numbers, default=0) + 1}'
        _append(flow, cid, sid, 'flow' if sid is None else 'story',
                'refused' if reason else 'recorded', reason=reason, text=text.strip())
    return view(flow, cid)


# the checks before a write -------------------------------------------------------------------

def check_text(text, repo):
    """FlowError for a text that is empty, too long, no UTF-8 or has a secret. No error names a
    part of the text."""
    text = (text or '').strip()
    if not text:
        raise flows.FlowError('the change text is empty: give --text or --text-file')
    if len(text) > TEXT_CHARS:
        raise flows.FlowError(f'the change text has {len(text)} characters: at most {TEXT_CHARS}')
    try:
        text.encode('utf-8')
    except UnicodeEncodeError:
        raise flows.FlowError('the change text is not valid UTF-8') from None
    if ini.names_secret(text) or decidejob.secret_in(text, decidejob.known_secrets(repo)):
        raise flows.FlowError('the change text holds a secret or the name of a secret key (such '
                              'as password or api_key): nothing is stored. Write it without them')


def known_story(flow, info, story):
    """The story id of --step as flow.json has it, or None for the flow."""
    sid = flows.step_id(story)
    steps = info.get('steps') or {}
    if sid is not None and sid not in steps:
        known = ', '.join(steps) or 'none yet (design start makes them)'
        raise flows.FlowError(f'unknown-story: flow {flow} has no story {sid}; its stories: '
                              f'{known}')
    return sid


def merged(info, sid):
    return ((info.get('steps') or {}).get(sid) or {}).get('state') == 'done'


def refusal(info, sid):
    """The reason class that refuses a new change at once, or None. The merged story comes first:
    it is the more exact reason in a flow that ended."""
    targets = [sid] if sid is not None else list(info.get('steps') or {})
    if targets and all(merged(info, target) for target in targets):
        return 'story-merged'
    return 'flow-stopping' if info.get('state') in flows.QUIET_STATES else None


# the views -----------------------------------------------------------------------------------

def folded(states):
    """One state for the states of all target stories: final when each one is final (`applied`
    when one applied it), `applying` while a part is applied or applies, else `recorded`."""
    states = set(states)
    if states and states <= set(FINAL):
        return 'applied' if 'applied' in states else 'refused'
    return 'applying' if states & {'applying', 'applied'} else 'recorded'


def _view(flow, rows, info):
    """The view of one change from its lines, in order; the first line holds the text.

    `stories` has the newest state of each target story. A flow change targets each story with a
    line and each story that is not merged now, until a final line for the flow itself ends it.
    """
    first, newest = rows[0], {row.get('story'): row for row in rows}
    own = newest.pop(None, None)  # the newest line for the flow itself
    stories = {sid: {key: row.get(key) for key in ('state', 'task', 'reason')}
               for sid, row in newest.items()}
    if own is None:
        own = newest[first['story']]
        state = own['state']
    elif own['state'] in FINAL:
        state = own['state']
    else:
        for sid in info.get('steps') or {}:
            if sid not in stories and not merged(info, sid):
                stories[sid] = {'state': 'recorded', 'task': None, 'reason': None}
        state = folded([s['state'] for s in stories.values()] or [own['state']])
    return {'change': ref_of(flow, first['id']), 'id': first['id'], 'flow': flow,
            'story': first.get('story'), 'target': first.get('target'), 'state': state,
            'task': own.get('task'), 'reason': own.get('reason'), 't': first.get('t'),
            'stories': stories, 'text': first.get('text')}


def views(flow):
    """The view of each change of the flow, oldest first."""
    rows, info = {}, flows.load_flow(flow) or {}
    for line in lines(flow):
        rows.setdefault(line['id'], []).append(line)
    return [_view(flow, found, info) for found in rows.values()]


def view(flow, cid):
    found = next((v for v in views(flow) if v['id'] == cid), None)
    if found is None:
        raise flows.FlowError(f'unknown change: {ref_of(flow, cid)}')
    return found


def brief(found):
    """A view with no change text: each output but `change show` uses it."""
    return {key: value for key, value in found.items() if key != 'text'}


def pending(flow, sid=None):
    """The views of the changes with work left, oldest first: of the flow, or only the ones that
    the story sid still has to get."""
    left = [v for v in views(flow) if v['state'] not in FINAL]
    if sid is None:
        return left
    return [v for v in left if sid in v['stories'] and v['stories'][sid]['state'] not in FINAL]
