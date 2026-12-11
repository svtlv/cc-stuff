"""How the conductor applies the change requests of a flow (Story 13): the router.

`route(conductor, rec, info)` is one pass over the open changes (`changes`). The conductor calls it
in the step `stories`, before the stages of the stories (`conductstory.conduct`), so a story that
starts in this pass gets its changes first. `target_of` gives the path of each story:

    the story now                                        the path of its open changes
    the flow is stopping                                 REFUSED `flow-stopping`
    merged                                               REFUSED `story-merged`
    merging, or its run ended                            REFUSED `run-finished`
    queued, the worktree stage, or no plan session yet   TEXT: the story text that `plan` gets
    a plan session at a draft or a question              PLAN_SESSION: `revise` feedback
    a plan that is ready, and no run yet                 PLAN_READY: revise, check and commit
    a run session that runs                              RUN: stop, revise, commit, resume
    each other case                                      WAIT: the next pass looks again

Note: the first line that fits counts. WAIT writes no line, so the change stays `recorded` and the
user sees no update line twice. It is the case of a failed or blocked story (it gets the change in
its story text when it is queued again), of an open driver question of the story, of a run at a
prompt and of a run that failed or that the user stopped.

A simple flow (Story 15) has one story, `simplestory.SIMPLE_ID`. `simple_target` gives its path, and
`conductsimple` calls `route` before the stage of the flow. These lines differ:

    the flow now                                         the path of its open changes
    it is done                                           REFUSED `story-merged`
    it is stopped, with no batch of changes              REFUSED `flow-stopping`
    the stage `publish`                                  REFUSED `run-finished`
    a plan file that the flow started with               WAIT: no plan session gets a text
    the plan is ready, and no run yet                    WAIT: `simpledecide` starts the batch
                                                         before the implement question, and
                                                         PLAN_READY goes on with it

Note: the plan of a simple flow is in the checkout of the user until the run starts. So this batch
makes no commit, and the user gets a new explanation and a new question after it.

Rules:
- The record `conductor.json` keeps the change ids of each story (`conductrec.change`, `wanted`).
  `expand` writes them once: the story of a change, or each story that is not merged for a change of
  the flow. So a story that merges before it got the change is refused, and does not vanish.
- Each pass reads that map and the lines of `changes.jsonl` first. A story with a final line gets no
  second one, also after a kill between two writes.
- A batch (`phase` of the map is set) owns its story: `owns` keeps the stages of `conductstory` off
  it, so a run that the batch stopped gets no `run-stopped` question. The batch ends with no result
  when the flow or the story leaves its run (`holds`): its open changes are routed again. A flow
  that is `stopped` already ends its batches too, so no half edit stays in a plan. A batch whose
  model may still run does not end: `route` gives True, and the caller comes again.
- TEXT writes the final line before the plan starts, and `plancmd.start_plan` reads the record at
  each start (`changes.story_block`). So a kill between them, a second try and a new plan of the
  story all give the same text.
- PLAN_SESSION answers an open draft `revise` with the changes (`revise_draft`). A question gets
  nothing: the job of its decision names the changes, and they wait for the next draft.
- The design session gets the changes of the flow in the same way before the stories exist
  (`to_design_session`, called in the design step of the conductor). A change that comes after its
  last draft waits for the step `stories`, where each story gets it.
- `revise_draft` writes no final line. The receipt of the supervisor (the `answer` line in the log
  of the session) proves that the runner got the changes, and `settle` then marks them `applied`.
  So a kill after the post gives no second answer, and an answer that no runner got loses no change.
- PLAN_READY and RUN are in `changerun`: the batch, the stop of the run, the decision that revises
  the plan, the check and the commit. `changeresume` has the last step of RUN: the resume.

Layer: it imports `answers`, `changerun`, `changes`, `common`, `conductheal`, `conductprompt`,
`conductrec`, `flows`, `guard`, `simplestory` and `watch`. `conductor`, `conductstory`, `conductend`
and `conductsimple` import it, and `flowcmd` for the batch of a dead conductor in a flow that
stopped (`refuse_changes`: the router reads only `conductor.flow` then).
"""
from typing import NamedTuple, Optional

from . import (
    answers, changerun, changes, common, conductheal, conductprompt, conductrec, flows, guard,
    simplestory)
from .changerun import to_plan_ready, to_run
from .watch import answer_lock, answer_pending

REFUSED, WAIT = 'refused', 'wait'
TEXT, PLAN_SESSION, PLAN_READY, RUN = 'story-text', 'plan-session', 'plan-ready', 'run'
WHY = {  # reason class: the full reason in the flow log
    'flow-stopping': 'the flow is stopping, so nothing applies a change',
    'story-merged': 'the story is merged, and a merged story takes no change',
    'run-finished': 'the run of the story ended, so no run can take the change'}
SIMPLE_WHY = {  # the same for a simple flow
    **WHY, 'story-merged': 'the flow is done, and a done flow takes no change',
    'run-finished': 'the run of the flow ended, so no run can take the change'}
KEPT = '; the plan has the change already, and its commit stays'  # its batch ended after it
GIVEN = 'the user asked for the changes '  # the reason of a `revise` answer: then the change ids
CHANGE = 'change'  # the handled value of a draft that got changes
PROMPTS = {'draft': 'draft', 'review': 'question', 'decision': 'question'}  # kind_of: the prompt


class Session(NamedTuple):
    """What the route needs to know of the newest plan or run session of a story."""
    status: Optional[str] = None  # the status of its state.json; None: no session started yet
    prompt: Optional[str] = None  # `draft` or `question`: its open prompt can take a change
    asked: bool = False           # an open driver question: the user decides on the session first


def target_of(flow_state, step_state, stage, session=Session()):
    """(path, reason class) of the open changes of one story; the reason is for REFUSED only.

    flow_state and step_state: of `flow.json`; stage: the stage of the story record, or None for a
    story that the conductor did not start; session: the newest session of the stage.
    """
    if flow_state == 'stopping':
        return REFUSED, 'flow-stopping'
    if flow_state in flows.QUIET_STATES:
        return WAIT, None
    if step_state == 'done':
        return REFUSED, 'story-merged'
    if step_state == 'merging':
        return REFUSED, 'run-finished'
    if step_state in ('failed', 'blocked'):  # before the stage: it is `ended` now
        return WAIT, None
    if step_state == 'queued' or stage == 'worktree':  # queued again: the old stage does not count
        return TEXT, None
    if stage in ('ran', 'publish', 'ci', 'merge', 'ended'):  # the end stages count as finished
        return REFUSED, 'run-finished'
    if stage is None or session.asked:
        return WAIT, None
    if stage == 'plan':
        return _plan_target(session), None
    if session.status == 'done':
        return REFUSED, 'run-finished'
    return {None: PLAN_READY, 'running': RUN}.get(session.status, WAIT), None


def simple_target(flow_state, step_state, stage, session=Session(), given=False):
    """`target_of` for the one story of a simple flow (the table at the top). given: the flow
    started with this plan file, so no plan session gets a text."""
    if flow_state == flows.DONE:
        return REFUSED, 'story-merged'
    if flow_state == 'stopped':  # the same result as a `stopping` flow, whichever the pass sees
        return REFUSED, 'flow-stopping'
    path, reason = target_of(flow_state, step_state, stage, session)
    if path == PLAN_READY or path == TEXT and given:
        return WAIT, None
    return path, reason


def _plan_target(session):
    if session.prompt:
        return PLAN_SESSION
    return {None: TEXT, 'done': PLAN_READY}.get(session.status, WAIT)


def plan_session(flow, sid, story):
    """The plan session of the story (the first one of its chain), also one that a kill left out
    of the story record; None when no session started."""
    found = [story['plan_session']] if story['plan_session'] \
        else conductheal.plan_sessions(flow, sid, story['superseded'])
    return found[-1] if found else None


def session_of(flow, sid, step, story):
    """The `Session` of the story: the newest plan session in the stage `plan`, else the newest run
    session. A session that a kill left out of the story record counts too, so a plan or a run that
    started already is never taken for one that did not."""
    asked = bool(story['ask'])
    if story['stage'] == 'plan':
        first = plan_session(flow, sid, story)
    elif conductheal.open_run_journal(flow, sid) or sid == simplestory.SIMPLE_ID \
            and conductheal.open_worktree_journal(flow, story['plan_file']):
        return Session('starting', asked=asked)  # the start of a run goes on: no safe point
    else:
        first = story['run_session'] \
            or (step.get('session') if step.get('state') == 'running' else None)
    if not first:
        return Session(asked=asked)
    newest = guard.newest(first)
    st = conductheal.state_of(newest)
    waiting = st.get('waiting') if st.get('status') == 'waiting' else None
    prompt = None
    if waiting and not answer_pending(conductprompt.session_folder(newest), st):
        prompt = PROMPTS.get(conductprompt.kind_of(waiting, conductprompt.PLAN))
    return Session(st.get('status') or 'starting', prompt, asked)


# the batch of a story ------------------------------------------------------------------------

def owns(flow, sid):
    """True while a batch of changes of the story is in progress: the stages of the story wait."""
    return conductrec.change(conductrec.read(flow), sid)['phase'] is not None


def holds(flow_state, step_state, stage):
    """True while a batch can go on: the flow is active, and the story plans or runs, or a simple
    flow is at its implement question."""
    return flow_state not in flows.QUIET_STATES and step_state in ('planning', 'running') \
        and stage in ('plan', 'explain', 'decide', 'run')


# the pass ------------------------------------------------------------------------------------

def route(conductor, rec, info):
    """One pass over the open changes of the flow: the final line of each change that its story can
    not get, and one step of the path of each other one. A stopped or done flow gets no line, but a
    done simple flow refuses its changes; a stopped one ends its batches. True when a batch could
    not end yet (its model may still run): its changes stay as they are, and one more pass has to
    end it."""
    flow, state, again = conductor.flow, (info or {}).get('state'), False
    simple = simplestory.is_simple(info)
    if not info or state == flows.DONE and not simple:
        return again
    found = {view['id']: view for view in changes.views(flow)}
    if not found:
        return again  # no change request: no write and no read of a session
    stopped = state == 'stopped'
    rec = (rec or {}) if stopped and not simple else expand(flow, rec, info, found)
    for sid in simplestory.story_ids(info):
        step, entry = simplestory.step_of(info, sid), conductrec.change(rec, sid)
        if stopped and not simple and entry['phase'] is None:
            continue
        left = [found[cid] for cid in entry['wanted'] if cid in found
                and (found[cid]['stories'].get(sid) or {}).get('state') not in changes.FINAL]
        known = sid in (rec.get('stories') or {})
        story = conductrec.story(rec, sid)
        stage, step_state = story['stage'] if known else None, step.get('state') or 'queued'
        left = settle(flow, story['plan_session'], left, sid)
        batch = entry['phase'] is not None
        if batch and not holds(state, step_state, stage):
            left = changerun.abandon(flow, sid, step, story, entry, left)
            if left is None:
                again = True
                continue
            changerun.release(flow, sid)
            batch = False
        if stopped and (batch or not simple):  # a simple flow that stopped refuses what is left
            continue
        if batch:  # its own run is stopped: the batch goes on, not a new route
            path, reason = RUN if entry['session'] else PLAN_READY, None
        elif left:
            session = session_of(flow, sid, step, story) if stage in ('plan', 'run') else Session()
            path, reason = target_of(state, step_state, stage, session) if not simple else \
                simple_target(state, step_state, stage, session,
                              bool(simplestory.given_plan(info, story)))
        else:
            continue
        if path == REFUSED:
            for view in left:
                kept = KEPT if view['id'] in entry['done'] else ''
                changes.refuse(flow, view['id'], reason,
                               (SIMPLE_WHY if simple else WHY)[reason] + kept, story=sid)
            continue
        take = {TEXT: to_story_text, PLAN_SESSION: to_plan_session, PLAN_READY: to_plan_ready,
                RUN: to_run}.get(path)
        if take:
            take(conductor, info, sid, left)
    return again


def expand(flow, rec, info, found):
    """Write the ids of the open changes that are new to `wanted` of each story that has to get
    them; the record. found: the views of the changes, oldest first. A change of the flow with no
    story to go to is refused as a whole."""
    new, steps = {}, simplestory.story_ids(info)
    for cid, view in found.items():
        if view['state'] in changes.FINAL:
            continue
        targets = [view['story']] if view['target'] == 'story' \
            else [sid for sid in steps if not changes.merged(info, sid)]
        missing = [sid for sid in targets if cid not in conductrec.change(rec, sid)['wanted']]
        for sid in missing:
            new.setdefault(sid, []).append(cid)
        if not targets and not any(cid in conductrec.change(rec, sid)['wanted'] for sid in steps):
            reason, why = changes.refusal(info, None)
            if reason:
                changes.refuse(flow, cid, reason, why)
    for sid, ids in new.items():
        conductrec.update_change(flow, sid, wanted=conductrec.change(rec, sid)['wanted'] + ids)
    return conductrec.read(flow) if new else rec or {}


# the paths -----------------------------------------------------------------------------------
# Each one takes the open changes of the story (their views, oldest first). to_plan_ready and to_run
# come from `changerun`.

def to_story_text(conductor, info, sid, left):
    """TEXT: the story did not start, so each change is applied with no task: the text that `plan`
    gets holds it.

    A first start adopts a plan session that somebody started before (`conductheal.old_plans`),
    and that session got the old text. Its changes stay open for the path of the plan session.
    """
    flow = conductor.flow
    story = conductrec.story(conductrec.read(flow), sid)
    if story['stage'] == 'worktree' and conductheal.plan_sessions(flow, sid, story['superseded']):
        return
    for view in left:
        changes.mark(flow, view['id'], 'applied', sid)


def to_plan_session(conductor, info, sid, left):
    """PLAN_SESSION: the open draft of the plan session gets the changes as feedback. A question
    leaves them open: the job of its decision names them (`conductprompt.start`)."""
    flow = conductor.flow
    rec = conductrec.read(flow)
    newest = guard.newest(plan_session(flow, sid, conductrec.story(rec, sid)))
    waiting = conductheal.state_of(newest).get('waiting')
    if waiting:
        revise_draft(flow, newest, waiting, rec, conductprompt.PLAN)


def to_design_session(flow, first, newest, waiting, rec):
    """The design session (first and newest of its chain; waiting: its open prompt or None) gets
    the open changes of the flow at its draft. True when an answer is posted now."""
    kind = conductprompt.DESIGN
    settle(flow, first, conductprompt.open_changes(flow, newest, kind))
    return bool(waiting) and revise_draft(flow, newest, waiting, rec, kind)


def revise_draft(flow, sid, waiting, rec, kind):
    """Answer the open draft of the session sid `revise` with its open changes as the feedback, in
    place of the question to the user. True when the answer is posted now. The summary and the
    reason hold the ids only: they are outputs."""
    left = changes.fitting(conductprompt.draft_changes(flow, sid, waiting, rec, kind))
    if not left:
        return False
    sdir, ids = conductprompt.session_folder(sid), ', '.join(view['id'] for view in left)
    send, _ = answers.to_runner(waiting, answers.answer_to(
        'draft', waiting.get('actions') or [], answers.PROMPT_WORDS, action='revise',
        text=changes.block(left)))
    try:
        with answer_lock(sdir, wait=conductprompt.LOCK_WAIT_S):
            if conductprompt.prompt_state(sdir, waiting)[0] != 'open':
                return False  # an answer is on its way, or the prompt closed
            answers.post_answer(sdir, waiting, send, f'revise: {changes.BLOCK} ({ids})',
                                'autopilot', GIVEN + ids)
    except common.LockTimeout:
        return False  # the next pass answers it: no question goes out before that
    conductprompt.remember(flow, rec, conductprompt.handled_key(sid, waiting), CHANGE)
    return True


def given(first):
    """The ids of the changes that the runner of the session first, or of one that resumes it, got
    from `revise_draft`: the receipts in the logs of the sessions."""
    out = set()
    for sid in guard.chain(first, guard.session_metas()):
        for line in common.read_jsonl(conductprompt.session_folder(sid) / 'decisions.jsonl'):
            reason = str(line.get('reason'))
            if (line.get('kind'), line.get('by')) == ('answer', 'autopilot') \
                    and reason.startswith(GIVEN):
                out.update(reason[len(GIVEN):].split(', '))
    return out


def settle(flow, first, left, story=None):
    """Mark each change of left that the runner of the session got as applied, with no task, for
    the story (None: for the flow); the other ones."""
    got = given(first) if left and first else ()
    for view in left:
        if view['id'] in got:
            changes.mark(flow, view['id'], 'applied', story)
    return [view for view in left if view['id'] not in got]


def reopen_design(flow):
    """`Start the design again`: the new design session knows nothing of the changes that the old
    one got, so each one is open again."""
    for view in changes.views(flow):
        if view['target'] == 'flow' and view['state'] == 'applied' and not view['stories']:
            changes.mark(flow, view['id'], 'recorded')
