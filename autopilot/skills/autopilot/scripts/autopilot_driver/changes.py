"""The change requests of a flow (Story 13): the record `<flow folder>/changes.jsonl`.

The user asks for a change of a story or of the whole flow (`AP change add`), and the conductor
applies it at the next safe point of its target. The record is append-only:

    add ──► line 1: id, story, target, state (`recorded`, or `refused` at once), text
    mark ─► later lines: id, story, target, state (`applying`, `applied`, `refused`), task, reason

    id       `c<N>`, counted under the lock of the record; `<flow>.c<N>` names it outside the flow
    story    the story id of the line, or null for the flow
    target   `story` or `flow`: what the user asked for. A change for the flow gets its own lines
             for each story that is not merged. A simple flow has one story with the fixed id
             `simplestory.SIMPLE_ID`, and each change of the flow is for this story
    task     the number of the plan task that holds the change: in an `applied` line, or in an
             `applying` line of a stopped run whose plan has the change already
    reason   the fixed class of a refusal (REASONS), never free text. The full reason is one entry
             of the flow log (kind `change`)
    t        the time of the line

No line stores a state twice: `view` folds the lines of one change. The text is user text. It is
bounded and checked for a secret before any write, and only `view` (`change show`) and the paths
that apply the change read it: `brief` drops it for each other output. `flow next` shows each new
line once (`update_lines`): fixed text, the ref, the story, the task number and the reason class.
`block` is the one bounded line that gives changes to a runner or a decision model; `story_block` is
the one of the story text of `plan`, with the applied changes of a story.

Layer: it imports nothing of the conductor but its record (`conductrec`) and the virtual story of a
simple flow (`simplestory`). So `flow next`, `plan` and the conductor all read the changes here.
"""
import re

from . import common, conductrec, decidejob, flowdone, flows, ini, simplestory, timing
from .simplestory import SIMPLE_ID

RECORD = 'changes.jsonl'
LOCK = 'changes.lock'  # held while an id is counted and its first line is written
STATES = ('recorded', 'applying', 'applied', 'refused')
FINAL = ('applied', 'refused')  # nothing more happens for this story (or flow)
REASONS = ('story-merged', 'flow-stopping', 'run-finished', 'unknown-story', 'no-decision',
           'no-edit', 'plan-check', 'lost-work', 'uncommitted', 'resume-failed')
TEXT_CHARS = 4000  # the longest change text
BLOCK = 'Changes asked by the user'
BLOCK_CHARS = 4500  # the longest block in a story text: one change of any size stays whole
CUT = ' ... (cut)'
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
    sid = found['story'] if story is None else story
    # A final state stays: a pass that read the open changes before `flow stop` refused them must
    # not bring one back to `applying`, which no later stop check would find.
    now = found['state'] if sid is None else (found['stories'].get(sid) or {}).get('state')
    if state == 'applying' and now in FINAL:
        return
    _append(flow, cid, sid, found['target'], state, task, reason)


def refuse(flow, cid, reason, why, story=None):
    """Refuse a known change for the story (None: for what the user named): its `refused` line with
    the fixed class, and the full reason `why` in the flow log.

    The log comes first. A kill between the two leaves the change open, and the next call finds
    the entry of the log, so it writes no second one.
    """
    if reason not in REASONS:  # before the log entry: `mark` writes nothing then
        raise ValueError(f'bad reason class {reason!r}')
    sid = view(flow, cid)['story'] if story is None else story
    _log_refusal(flow, cid, sid, reason, why)
    mark(flow, cid, 'refused', sid, reason=reason)


def _log_refusal(flow, cid, sid, reason, why):
    """One entry of the flow log for each refused change and story."""
    folder, ref = common.flow_dir(flow), ref_of(flow, cid)
    if any(d.get('kind') == 'change' and (d.get('change'), d.get('story')) == (ref, sid)
           for d in common.read_jsonl(folder / 'decisions.jsonl')):
        return
    common.log_decision(folder, kind='change', by='autopilot', change=ref, story=sid,
                        text=f'{_name(flow, cid, sid)} · refused: {reason}',
                        reason=common.one_line(why))


def add(flow, story, text):
    """Record a change of the story (None: of the flow); its view. FlowError: nothing is written.

    A merged story and a flow that stops or ended get a record that is `refused` at once. In a
    simple flow the change is always for its one story.

    The flow lock holds the state of the flow from its check to the new line. So a `flow stop` or an
    end of the flow comes before the check (refused at once) or after the line (it finds the change).
    """
    info = flows.require_flow(flow)
    repo = info.get('repo')
    if not timing.driver_steps(repo):
        raise flows.FlowError(f'driver_steps is off: the driver applies no change; {MANUAL}')
    if info.get('kind') not in flows.KINDS:
        raise flows.FlowError(f"flow {flow} is {info.get('kind')}: the driver applies a change "
                              f'only in a simple or a complex flow; {MANUAL}')
    check_text(text, repo)
    folder = common.flow_dir(flow)
    with common.file_lock(folder / LOCK), common.file_lock(folder / 'flow.lock'):
        info = flows.require_flow(flow)
        sid = known_story(flow, info, story)
        reason, why = refusal(info, sid)
        if reason is None and conductrec.pending(flow, flowdone.flow_finished(info), info) is None:
            raise flows.FlowError(f'flow {flow} has no conductor at work, so nothing applies a '
                                  f'change; {MANUAL}')
        numbers = [int(line['id'][1:]) for line in lines(flow)]
        cid = f'c{max(numbers, default=0) + 1}'
        _append(flow, cid, sid, 'flow' if sid is None else 'story',
                'refused' if reason else 'recorded', reason=reason, text=text.strip())
    if reason:
        _log_refusal(flow, cid, sid, reason, why)
    return view(flow, cid)


# the checks before a write -------------------------------------------------------------------

def check_text(text, repo):
    """FlowError for a text that is empty, too long, no UTF-8, or has a NUL character or a secret.
    No error names a part of the text."""
    text = (text or '').strip()
    if not text:
        raise flows.FlowError('the change text is empty: give --text or --text-file')
    if len(text) > TEXT_CHARS:
        raise flows.FlowError(f'the change text has {len(text)} characters: at most {TEXT_CHARS}')
    if '\0' in text:  # no command line can hold it, and the runner gets the text in one
        raise flows.FlowError('the change text has a NUL character: give plain text')
    try:
        text.encode('utf-8')
    except UnicodeEncodeError:
        raise flows.FlowError('the change text is not valid UTF-8') from None
    if ini.names_secret(text) or decidejob.secret_in(text, decidejob.known_secrets(repo)):
        raise flows.FlowError('the change text holds a secret or the name of a secret key (such '
                              'as password or api_key): nothing is stored. Write it without them')


def known_story(flow, info, story):
    """The story id of --step as flow.json has it, or None for the flow. A simple flow is its one
    story, with or without a --step."""
    sid, known = flows.step_id(story), simplestory.story_ids(info)
    if sid is None and simplestory.is_simple(info):
        return SIMPLE_ID
    if sid is not None and sid not in known:
        known = ', '.join(known) or 'none yet (design start makes them)'
        raise flows.FlowError(f'unknown-story: flow {flow} has no story {sid}; its stories: '
                              f'{known}')
    return sid


def merged(info, sid):
    """True when the story takes no change any more: it is merged, or its simple flow is done."""
    if simplestory.is_virtual(info, sid):
        return info.get('state') == flows.DONE
    return ((info.get('steps') or {}).get(sid) or {}).get('state') == 'done'


def refusal(info, sid):
    """(reason class, full reason) that refuse a new change at once, or (None, None). The merged
    story comes first: it is the more exact reason in a flow that ended."""
    targets = [sid] if sid is not None else simplestory.story_ids(info)
    if targets and all(merged(info, target) for target in targets):
        if simplestory.is_simple(info):
            return 'story-merged', 'the flow is done, and a done flow takes no change'
        what = 'each story of the flow' if sid is None else f'Story {sid}'
        return 'story-merged', f'{what} is merged, and a merged story takes no change'
    if info.get('state') in flows.QUIET_STATES:
        return 'flow-stopping', f"the flow is {info['state']}, so nothing applies a change"
    return None, None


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
        for sid in simplestory.story_ids(info):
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


def _name(flow, cid, sid):
    """How a line names a change: its ref and the story id, with no title (repository text). The
    virtual story of a simple flow is the flow."""
    story = None if sid == SIMPLE_ID else flows.story_label(None, sid)
    return f"Change {ref_of(flow, cid)} · {story or 'flow'}"


def update_lines(flow, entries):
    """The update lines of `flow next` for lines of the record: one for each `recorded`, `applied`
    and `refused` line. They hold fixed text, ids, the task number and the reason class only."""
    out = []
    for line in entries:
        name, state = _name(flow, line['id'], line.get('story')), line['state']
        if state == 'recorded':
            out.append(f'• {name} · recorded: the driver applies it at the next safe point')
        elif state == 'applied':
            task = f" · Task {line['task']}" if line.get('task') is not None else ''
            out.append(f'✓ {name} · applied{task}')
        elif state == 'refused':
            out.append(f"✗ {name} · refused: {line.get('reason')}")
    return out


def pending(flow, sid=None):
    """The views of the changes with work left, oldest first: of the flow, or only the ones that
    the story sid still has to get."""
    left = [v for v in views(flow) if v['state'] not in FINAL]
    if sid is None:
        return left
    return [v for v in left if sid in v['stories'] and v['stories'][sid]['state'] not in FINAL]


# the block of the texts -----------------------------------------------------------------------

def cut(text, limit):
    """text, or its head with the mark CUT when it is longer than limit."""
    return text if len(text) <= limit else text[:limit - len(CUT)].rstrip() + CUT


def block(found, limit=BLOCK_CHARS):
    """The line "Changes asked by the user: (c1) ... (c2) ..." of the views found, or '' for none.

    One line: a story text (`design.step_brief`) and the feedback of a draft are one line each. A
    block over `limit` (BLOCK_CHARS: a story text; a decision model brief gives a smaller one)
    gives each change the same share, so no change is lost as a whole.
    """
    parts = _parts(found)
    if not parts:
        return ''
    if not _whole(parts, limit):
        share = (limit - len(BLOCK) - 1) // len(parts) - 1  # 1: the space before each part
        parts = [cut(part, max(share, len(CUT))) for part in parts]
    return cut(f"{BLOCK}: {' '.join(parts)}", limit)


def _parts(found):
    return [f"({view['id']}) {common.one_line(view['text'])}" for view in found if view['text']]


def _whole(parts, limit=BLOCK_CHARS):
    """True when the block of these parts needs no cut."""
    return len(f"{BLOCK}: {' '.join(parts)}") <= limit


def fitting(found):
    """The first views of found whose texts stay whole in one block: at least one."""
    count = len(found)
    while count > 1 and not _whole(_parts(found[:count])):
        count -= 1
    return found[:count]


def take_open(flow, sid):
    """A new plan of the story sid starts, and no conductor is at work: each story ended, and the
    user queued this one again. Nothing else applies its open changes, so this plan gets them:
    mark them applied before `story_block`."""
    left, info = pending(flow, sid), flows.load_flow(flow)
    if left and conductrec.pending(flow, flowdone.flow_finished(info), info) is None:
        for found in left:
            mark(flow, found['id'], 'applied', sid)


def story_block(flow, sid):
    """The block for the text of a new plan of the story sid, or '' with no change.

    It holds each change that the story applied, in the order of the ids, also one that an older
    plan of the story applied: a story that is queued again starts with a new plan, which knows
    nothing of the old one. A change that is still open is not here: its own path applies it later,
    so no plan gets it twice.
    """
    return block([view for view in views(flow)
                  if (view['stories'].get(sid) or {}).get('state') == 'applied'])
