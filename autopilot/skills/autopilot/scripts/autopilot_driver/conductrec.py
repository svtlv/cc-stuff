"""The conductor record of a flow (Story 4): `<flow folder>/conductor.json`.

The conductor (`AP flow conduct`) runs a complex or a simple flow with no worker and no chat. The
record keeps each step that it did, so a conductor that starts again continues at the same step and
asks no answered prompt again:

    pid, token      the conductor process and its start token (a pid used again is not it)
    state           running | waiting | done | stopped (done and stopped: nothing restarts it)
    stage, step     where the conductor is (`design`, `design-review`) and its last step
    design_session  the design session of the flow that the conductor reads
    superseded      the design sessions that `Start the design again` replaced
    handled         prompt key: the decision ref or the question id of that prompt
    check, explain  the `design check` verdict and the path of `epic-explain.md`
    review_qid      the design-review question
    ask             the open driver question of the conductor: {qid, why, session}
    stories         story id: the story record of the story stages (Story 11, `story`); a simple
                    flow has the one id `simplestory.SIMPLE_ID` (Story 15):
                        stage         worktree | plan | run | ran | ci | merge | ended; of a
                                      simple flow: plan | explain | decide | run | publish
                        plan_session  the plan session of the story (`guard.newest` follows it)
                        plan_file     the plan file of the done plan session
                        run_session   the run session of the story (`guard.newest` follows it)
                        superseded    the plan sessions that `Plan again` replaced; of a
                                      simple flow also the path of its given plan file
                        ask           the open driver question of the story: {qid, why, session}
                        limit_rule    the run that the rule `skip-review` started again
                        decision      the ref of the open decision of the story
                        failed        failed run session id: {refs: its `run-failed`
                                      decisions, answered: the follow-up of the answer started,
                                      answer: [question, answer] of that follow-up, retried: the
                                      `Try the decision again` starts, grant: `Try again` of the
                                      driver question allows one more start} (`conductfail`)
                        ci            the CI wait of the pull request (Story 12): {url, t, checks}
                        fix           event (`ci-failed`, `merge-conflict`): its decision cycle,
                                      {refs: its decisions, answered, answer, base: the attempts
                                      of the cycles before, exhausted: the limit is reached}
                    these fields are of a simple flow only:
                        title, goal   of the plan, for the pull request when its file is gone
                        places        the places that the implement question offers, in the order
                                      of its options: {option, run_args, path, text}
                        place         the one that the user, the timer or `decide = 0` chose
                        explain       the path of the newest plan explanation
                        question      the id of the newest implement question
                        revisions     the rounds of the implement question that ended: one for
                                      each `Revise the plan`
                        revise        the open round of `Revise the plan` (`simpledecide`): {text:
                                      what must change, ask: the question for it, ref: its
                                      `plan-change` decision, after: the decision before it,
                                      answer: [question, answer] that the decision applies}
                        published     what the publish of the run gave, {pr, pushed, skipped}:
                                      no second publish runs
    epic            the end of the epic (Story 12): {pr: its pull request, ask: the open driver
                    question of the epic step, {qid, why}}
    changes         story id: how far the conductor is with the change requests of the story
                    (Story 13, `change`; the changes are in `changes.jsonl`):
                        wanted        the change ids that the story has to get. A change for the
                                      flow is here for each story that was not merged
                        batch         the change ids that the conductor applies now
                        phase         the step of the batch (CHANGE_PHASES); null: no batch, and
                                      the stages of the story go on (`changeapply.owns`)
                        session       the run session that the batch stopped
                        done          the change ids of the batch that are in the plan
                        refs          change id: the ref of its newest `plan-change` decision
                        last          the ref of the newest one of the story, also after the
                                      batch of its change ended
                        answered      change id: [question, answer] of the user that its newest
                                      decision applies (`changerun`)
    stop_reason     why the stop path ran (state `stopped`)
    restarts        the watchdog starts with no progress in the record (`count_restart`)
    restart_mark    the step fields at the last watchdog start (`progress_mark`)
    refused         why the watchdog starts the conductor no more (a start that is not by the
                    watchdog clears it)
    updated         the time of the last write

The record is in the state mirror (`mirror.MIRRORED`). Each change reads it again under its own
lock and writes it with `write_json`.

The watchdog (`conductwatch`) starts a lost conductor again: `pending` (work is left) and
`restart_due` (work is left and no conductor lives). `simplestory.has_work` is the rule for the
kind and the state of the flow. The watchdog counts each start with `count_restart`:
MAX_RESTARTS starts in a row that change no step field end the restarts (`refused`).

`owns` tells the readers of the claims (`flow recover`, `handoff.needed`) that the claim `driver`
is no chat worker: the conductor runs the parts of the flow, and the watchdog starts a lost one.

Layer: it imports only `common`, `flows`, `simplestory` and `timing`. The caller gives the test of a
finished flow (`flowdone.flow_finished`) to `pending`, `restart_due` and `owns`, so this module
stays below `flowdone`.
"""
import contextlib
import json

from . import common, flows, simplestory, timing
from .common import now, read_json, write_json

RECORD = simplestory.RECORD
LOCK = 'conductor-record.lock'  # the lock of a record change
PROCESS_LOCK = 'conductor.lock'  # held while a conductor process runs
LABEL = 'driver'  # the claim and lease label of the conductor
MAX_RESTARTS = 3  # the watchdog starts in a row with no progress in the record
STATES = ('running', 'waiting', 'done', 'stopped')
FINAL = ('done', 'stopped')  # a record that no restart continues
DEFAULTS = {'pid': None, 'token': None, 'state': 'running', 'stage': None, 'step': None,
            'design_session': None, 'superseded': [], 'handled': {}, 'check': None,
            'explain': None, 'review_qid': None, 'ask': None, 'stories': {}, 'epic': None,
            'changes': {},
            'stop_reason': None, 'restarts': 0, 'restart_mark': None, 'refused': None,
            'updated': None}
# the step fields: a start of the conductor that changes none of them made no progress
PROGRESS = ('state', 'stage', 'step', 'design_session', 'superseded', 'handled', 'check',
            'explain', 'review_qid', 'ask', 'stories', 'epic', 'changes')
# `explain`, `decide` and `publish` are stages of a SIMPLE flow only
STORY_STAGES = ('worktree', 'plan', 'explain', 'decide', 'run', 'ran', 'publish', 'ci', 'merge',
                'ended')
STORY_DEFAULTS = {'stage': 'worktree', 'plan_session': None, 'plan_file': None,
                  'run_session': None, 'superseded': [], 'ask': None, 'limit_rule': None,
                  'decision': None, 'failed': {}, 'ci': None, 'fix': {},
                  # of a SIMPLE flow only
                  'title': None, 'goal': None, 'places': [], 'place': None, 'explain': None,
                  'question': None, 'revisions': 0, 'revise': None, 'published': None}
CHANGE_PHASES = ('stopping', 'revising', 'committed', 'resuming')
CHANGE_DEFAULTS = {'wanted': [], 'batch': [], 'phase': None, 'session': None, 'done': [],
                   'refs': {}, 'last': None, 'answered': {}}


def path(flow):
    return common.flow_dir(flow) / RECORD


def _filled(data, defaults=DEFAULTS):
    """data with each missing field at its default (a new list or map for each record)."""
    rec = {key: (list(value) if isinstance(value, list) else dict(value)
                 if isinstance(value, dict) else value) for key, value in defaults.items()}
    rec.update(data)
    return rec


def _folder(flow):
    """The folder of a known flow; a lost state folder comes back from the mirror first."""
    folder = common.flow_dir(flow)
    if not (folder / 'flow.json').is_file():
        common.on_missing(folder)
    return folder


def read(flow):
    """The record of the flow with each field, or None when the flow has no conductor record."""
    data = read_json(_folder(flow) / RECORD)
    return _filled(data) if isinstance(data, dict) else None


@contextlib.contextmanager
def edit(flow):
    """The record (a new one when it has none) for a change under its lock. It is written with
    `write_json` when the block ends with no error. FlowError: the flow is unknown."""
    folder = _folder(flow)
    if not (folder / 'flow.json').is_file():  # no lock file in the folder of an unknown flow
        raise flows.FlowError(f'unknown flow {flow}: it has no flow.json')
    with common.file_lock(folder / LOCK):
        data = read_json(folder / RECORD)
        rec = _filled(data if isinstance(data, dict) else {})
        yield rec
        if rec.get('state') not in STATES:
            raise ValueError(f"bad conductor state {rec.get('state')!r}: use {', '.join(STATES)}")
        rec['updated'] = now()
        write_json(folder / RECORD, rec)


def update(flow, **fields):
    """Set fields in the record of the flow; returns a copy of the record."""
    with edit(flow) as rec:
        rec.update(fields)
    return dict(rec)


def story(rec, sid):
    """The story record of the story sid in the record rec, with each field (a new copy)."""
    data = ((rec or {}).get('stories') or {}).get(sid)
    return _filled(data if isinstance(data, dict) else {}, STORY_DEFAULTS)


def update_story(flow, sid, **fields):
    """Set fields in the story record of the story sid; returns a copy of the story record."""
    if fields.get('stage', STORY_STAGES[0]) not in STORY_STAGES:
        raise ValueError(f"bad story stage {fields['stage']!r}: use {', '.join(STORY_STAGES)}")
    with edit(flow) as rec:
        if not isinstance(rec.get('stories'), dict):
            rec['stories'] = {}
        saved = story(rec, sid)
        saved.update(fields)
        rec['stories'][sid] = saved
    return story(rec, sid)


def change(rec, sid):
    """The progress of the change requests of the story sid in the record rec, with each field (a
    new copy)."""
    data = ((rec or {}).get('changes') or {}).get(sid)
    return _filled(data if isinstance(data, dict) else {}, CHANGE_DEFAULTS)


def update_change(flow, sid, **fields):
    """Set fields in the change progress of the story sid; returns a copy of it."""
    if fields.get('phase') not in (None, *CHANGE_PHASES):
        raise ValueError(f"bad change phase {fields['phase']!r}: use {', '.join(CHANGE_PHASES)}")
    with edit(flow) as rec:
        if not isinstance(rec.get('changes'), dict):
            rec['changes'] = {}
        saved = change(rec, sid)
        saved.update(fields)
        rec['changes'][sid] = saved
    return change(rec, sid)


def alive(rec):
    """True while the conductor of the record lives: its pid lives and has the same start token."""
    pid = (rec or {}).get('pid')
    return bool(pid) and not common.owner_gone(pid, rec.get('token'))


def locked(flow):
    """True while a live process holds the process lock of the conductor of the flow (also one
    that started a moment ago and did not write its pid into the record yet)."""
    owner = common.lock_owner(common.flow_dir(flow) / PROCESS_LOCK)
    return bool(owner and owner[1]) and not common.owner_gone(owner[1], owner[3])


def pending(flow, finished, info=None):
    """The record when the conductor of the flow has work left, live or not, else None: an
    active flow with work (`simplestory.has_work`: also a simple flow that is published but not
    closed), and a record that is not `done` or `stopped` and that the watchdog did not give up
    (`refused`).

    finished: `flowdone.flow_finished` of the flow; info: its flow.json, when the caller has it.
    """
    info = info if info is not None else flows.load_flow(flow)
    if not simplestory.has_work(info, finished):
        return None
    rec = read(flow)
    if rec is None or rec.get('state') in FINAL or rec.get('refused'):
        return None
    return rec


def owns(flow, finished, info=None):
    """True when the conductor owns the work of the flow: `driver_steps` is on for its repository,
    and its record is not `done` or `stopped` (a live or lost conductor, also one that the
    watchdog gave up: `refused`). No chat worker starts for a part of such a flow."""
    info = info if info is not None else flows.load_flow(flow)
    if not simplestory.has_work(info, finished):
        return False
    rec = read(flow)
    return rec is not None and rec.get('state') not in FINAL \
        and timing.driver_steps(info.get('repo'))


def restart_due(flow, finished, info=None):
    """True when the conductor of the flow must start again: `pending`, and no conductor lives
    (no live pid with its start token, no live holder of the process lock)."""
    rec = pending(flow, finished, info)
    return rec is not None and not alive(rec) and not locked(flow)


def progress_mark(rec):
    """The step fields of the record as one text."""
    return json.dumps({key: rec.get(key) for key in PROGRESS}, sort_keys=True, default=str)


def count_restart(flow):
    """Count a watchdog start of the conductor, before the start. False when MAX_RESTARTS starts
    in a row changed no step field: the record gets `refused`, and nothing restarts it."""
    with edit(flow) as rec:
        mark = progress_mark(rec)
        restarts = (rec.get('restarts') or 0) if rec.get('restart_mark') == mark else 0
        if restarts >= MAX_RESTARTS:
            rec['refused'] = (f'the watchdog started the conductor {MAX_RESTARTS} times with no '
                              'progress')
        else:
            rec.update(restarts=restarts + 1, restart_mark=mark)
    return not rec.get('refused')
