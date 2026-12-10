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

Rules:
- The record `conductor.json` keeps the change ids of each story (`conductrec.change`, `wanted`).
  `expand` writes them once: the story of a change, or each story that is not merged for a change of
  the flow. So a story that merges before it got the change is refused, and does not vanish.
- Each pass reads that map and the lines of `changes.jsonl` first. A story with a final line gets no
  second one, also after a kill between two writes.
- A batch (`phase` of the map is set) owns its story: `owns` keeps the stages of `conductstory` off
  it, so a run that the batch stopped gets no `run-stopped` question. The batch ends with no result
  when the flow or the story leaves its run (`holds`): its open changes are routed again.
- TEXT writes the final line before the plan starts, and `plancmd.start_plan` reads the record at
  each start (`changes.story_block`). So a kill between them, a second try and a new plan of the
  story all give the same text.
- The paths PLAN_SESSION, PLAN_READY and RUN are steps of the story plan: until then each one
  leaves its changes open.

Layer: it imports `changes`, `conductheal`, `conductprompt`, `conductrec`, `flows`, `guard` and
`watch`. `conductor` and `conductstory` import it.
"""
from typing import NamedTuple, Optional

from . import changes, conductheal, conductprompt, conductrec, flows, guard
from .watch import answer_pending

REFUSED, WAIT = 'refused', 'wait'
TEXT, PLAN_SESSION, PLAN_READY, RUN = 'story-text', 'plan-session', 'plan-ready', 'run'
WHY = {  # reason class: the full reason in the flow log
    'flow-stopping': 'the flow is stopping, so nothing applies a change',
    'story-merged': 'the story is merged, and a merged story takes no change',
    'run-finished': 'the run of the story ended, so no run can take the change'}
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
    if stage in ('ran', 'ended'):
        return REFUSED, 'run-finished'
    if stage is None or session.asked:
        return WAIT, None
    if stage == 'plan':
        return _plan_target(session), None
    if session.status == 'done':
        return REFUSED, 'run-finished'
    return {None: PLAN_READY, 'running': RUN}.get(session.status, WAIT), None


def _plan_target(session):
    if session.prompt:
        return PLAN_SESSION
    return {None: TEXT, 'done': PLAN_READY}.get(session.status, WAIT)


def session_of(flow, sid, step, story):
    """The `Session` of the story: the newest plan session in the stage `plan`, else the newest run
    session. A session that a kill left out of the story record counts too, so a plan or a run that
    started already is never taken for one that did not."""
    asked = bool(story['ask'])
    if story['stage'] == 'plan':
        found = [story['plan_session']] if story['plan_session'] \
            else conductheal.plan_sessions(flow, sid, story['superseded'])
        first = found[-1] if found else None
    elif conductheal.open_run_journal(flow, sid):  # the start of a run goes on: no safe point
        return Session('starting', asked=asked)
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
    """True while a batch can go on: the flow is active, and the story plans or runs."""
    return flow_state not in flows.QUIET_STATES and step_state in ('planning', 'running') \
        and stage in ('plan', 'run')


# the pass ------------------------------------------------------------------------------------

def route(conductor, rec, info):
    """One pass over the open changes of the flow: the final line of each change that its story can
    not get, and one step of the path of each other one. A stopped or done flow gets nothing."""
    flow, state = conductor.flow, (info or {}).get('state')
    if not info or state in flows.QUIET_STATES and state != 'stopping':
        return
    found = {view['id']: view for view in changes.views(flow)}
    if not found:
        return  # no change request: no write and no read of a session
    rec = expand(flow, rec, info, found)
    for sid, step in (info.get('steps') or {}).items():
        entry = conductrec.change(rec, sid)
        left = [found[cid] for cid in entry['wanted'] if cid in found
                and (found[cid]['stories'].get(sid) or {}).get('state') not in changes.FINAL]
        known = sid in (rec.get('stories') or {})
        story = conductrec.story(rec, sid)
        stage, step_state = story['stage'] if known else None, step.get('state') or 'queued'
        batch = entry['phase'] is not None
        if batch and not holds(state, step_state, stage):
            conductrec.update_change(flow, sid, batch=[], phase=None, session=None, done=[])
            batch = False
        if batch:  # its own run is stopped: the batch goes on, not a new route
            path, reason = RUN if entry['session'] else PLAN_READY, None
        elif left:
            session = session_of(flow, sid, step, story) if stage in ('plan', 'run') else Session()
            path, reason = target_of(state, step_state, stage, session)
        else:
            continue
        if path == REFUSED:
            for view in left:
                changes.refuse(flow, view['id'], reason, WHY[reason], story=sid)
            continue
        take = {TEXT: to_story_text, PLAN_SESSION: to_plan_session, PLAN_READY: to_plan_ready,
                RUN: to_run}.get(path)
        if take:
            take(conductor, info, sid, left)


def expand(flow, rec, info, found):
    """Write the ids of the open changes that are new to `wanted` of each story that has to get
    them; the record. found: the views of the changes, oldest first. A change of the flow with no
    story to go to is refused as a whole."""
    new, steps = {}, info.get('steps') or {}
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
# Each one takes the open changes of the story (their views, oldest first) and returns True when it
# wrote a step of one. Each one but to_story_text is a stub now: it leaves the changes open.

def to_story_text(conductor, info, sid, left):
    """TEXT: the story did not start, so each change is applied with no task: the text that `plan`
    gets holds it.

    A first start adopts a plan session that somebody started before (`conductheal.old_plans`),
    and that session got the old text. Its changes stay open for the path of the plan session.
    """
    flow = conductor.flow
    story = conductrec.story(conductrec.read(flow), sid)
    if story['stage'] == 'worktree' and conductheal.plan_sessions(flow, sid, story['superseded']):
        return False
    for view in left:
        changes.mark(flow, view['id'], 'applied', sid)
    return True


def to_plan_session(conductor, info, sid, left):
    """PLAN_SESSION: the open draft or question of the plan session gets the changes."""
    return False


def to_plan_ready(conductor, info, sid, left):
    """PLAN_READY: the plan is ready and no run started, so only the plan file changes."""
    return False


def to_run(conductor, info, sid, left):
    """RUN: stop the run after its task, revise the plan and resume the run."""
    return False
