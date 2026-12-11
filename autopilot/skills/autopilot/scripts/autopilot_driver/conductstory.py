"""The story stages of the conductor (Story 11): the plan and the run of each ready story.

After `design start`, the conductor (`AP flow conduct`) goes on in the same process with the
stories of the epic. `conduct(conductor, rec, info)` is one pass of the step `stories`:
`advance` makes one pass over them, with no worker, no chat and no model of its own:

    ready story ──► worktree ──► plan ──────────────────────► run ──────────► ran
    (ready_steps)   open_step    plan session, its prompts    run session     waits for the
         │              │        (conductprompt, kind PLAN),  (start_run)     merge (Story 12)
         │              │        plan check of its plan file      │ failed
         │              ▼                 ▼                       ▼
         │      driver question: Stop the flow, and    conductfail: the limit rule or a
         │      Try again or Plan again                `run-failed` decision
         ▼
    a story that is done, failed or blocked in flow.json: stage `ended`

Note: each box is one stage of the story record (`conductrec.story`). A pass does one step of
each story, so a conductor that starts again continues each story at the stage of its record.

Rules:
- The start path: `flows.ready_steps` gives the stories to start (at most `MAX_ACTIVE` stories
  are active). It is the one "next ready story" path, also after a merge (Story 12). A quiet or
  finished flow starts nothing (`decide.flow_quiet`, `flowdone.flow_finished`). A story that
  is queued again (`requeued`: also from `planning`, or with no pass in its end state) starts
  at `worktree` with a new plan session.
- Each step reads the story record and the story of `flow.json` first, and finds its earlier
  work before a start: the worktree of a story in `planning`, the plan session of the story that
  `superseded` does not name, and the run session that the run-step journal marked in
  `flow.json`. A kill between a start and the record write starts no second plan or run.
- A resume (`AP resume`) makes a new session with `restore_from`: each pass reads
  `guard.newest` of the plan session and of the run session and stores the new id.
- The conductor takes no decision on the scope of a story: the prompts of a plan session go to
  `conductprompt` (the rules of the user, a decision model or a queue question). A prompt of a
  run session gets one queue question with the safe answer as its recommendation (`ask_run`).
- A plan session with a long usage limit (`limit.handled_by = agent`) is not lost: no question.
- A failed start, a plan that `plan check` refuses or a lost plan session gets one driver
  question with fixed text and ids only (`ask`); only that story waits for its answer. A run
  that was stopped (`AP stop`) gets one too (`Stop the flow`, `I resumed the run`): the
  conductor never resumes it. A resume of the user while such a question is open (a newer
  session of the plan or the run) cancels the question, and the conductor follows the new
  session: the default `Stop the flow` of its timer never stops a resumed run (also a question
  that the timer answered or that a kill left cancelled: a newer session wins over a stop).
- A failed or stopped run that no newer run of the story replaced (`conductfail.newer_run`) goes to
  `conductfail`; a newer run (a resume of the model, or a run that the limit rule started) is
  followed.
- After each pass `conduct` sets the claim `driver` (`plan` while a story plans and no story
  runs, else `run`) and the watch leases of the newest plan or run session of each story.
- The end rule: the record is `done` only when each story is `done`, `failed` or `blocked` in
  `flow.json`. Else it is `waiting` (`running` when a story record changed in the pass), and
  the process polls: a story in `ran` waits for its merge, a queued story for its dependency.
  The rule reads `flow.json` again after the pass, so a story that a merge ended during the
  pass gets the stage `ended` before the record is `done`.
- The conductor reads the sessions through their `state.json` only. It calls no `wake.deliver`.

Layer: it imports `changeapply` (a story that a change request owns waits), `common`,
`conductfail`, `conductheal`, `conductprompt`, `conductrec`, `decide`, `flowdone`, `flows`, `guard`,
`plancheck`, `plancmd`, `questions`, `runcmd`, `steps` and `watch`. Only `conductor` imports it.
"""
import contextlib
import functools
import io
from pathlib import Path
import sys

from . import (
    changeapply, common, conductfail, conductheal, conductprompt, conductrec, decide, flowdone,
    flows, guard, plancheck, plancmd, questions, runcmd, steps)
from .watch import answer_pending

LABEL = conductrec.LABEL        # the sender of a driver question of the conductor: `driver`
ASK_KEY = conductprompt.DRIVER_KEY  # its decision key, as the driver questions of the design stage
PLAN = conductprompt.PLAN
STOP_FLOW, TRY_AGAIN, PLAN_AGAIN = 'Stop the flow', 'Try again', 'Plan again'
RESUMED = 'I resumed the run'   # the user resumed a stopped or failed run (AP resume)
GO_ON = (TRY_AGAIN, PLAN_AGAIN, RESUMED)  # the answers that do not stop the flow
ENDED = ('done', 'failed', 'blocked')  # a story of flow.json that needs no stage any more
AFTER_WORKTREE = ('plan', 'run', 'ran')  # the stages of a story that left `queued` in flow.json
USABLE = ('ready', 'warnings')  # the verdicts of `plan check` that the runner can run
STORIES_RAN = 'the stories ran'  # the note of the end rule
ASKS = {  # why: (options, reason)
    'worktree': ([STOP_FLOW, TRY_AGAIN],
                 'the worktree of the story did not open; the flow decision log has the reason'),
    'plan-start': ([STOP_FLOW, TRY_AGAIN],
                   'the plan session of the story did not start; the flow decision log has the '
                   'reason'),
    'plan': ([STOP_FLOW, PLAN_AGAIN],
             'the driver never runs a plan that the runner cannot use; a new plan session '
             'starts again'),
    'run-start': ([STOP_FLOW, TRY_AGAIN],
                  'the run of the story did not start; the flow decision log has the reason'),
    conductfail.WHY: ([STOP_FLOW, TRY_AGAIN],
                      'no decision start is left for the failed run; the flow decision log has '
                      'the reason'),
    conductfail.BUDGET: ([STOP_FLOW, RESUMED],
                         'the flow budget of decision starts is spent, so no model can resume '
                         'the failed run; AP resume resumes it'),
    'run-stopped': ([STOP_FLOW, RESUMED],
                    'the conductor never resumes a run that was stopped; AP resume resumes it'),
}
FAILED_STARTS = conductheal.FAILED_STARTS


def ask_text(why, flow, sid, session=None):
    """The fixed text of a driver question of a story: ids only, no repository text."""
    if why == 'worktree':
        return (f'The conductor of flow {flow} could not open the worktree of story {sid}. '
                'Stop the flow, or try again?')
    if why == 'plan-start':
        return (f'The conductor of flow {flow} could not start the plan session of story {sid}. '
                'Stop the flow, or try again?')
    if why == 'run-start':
        return (f'The conductor of flow {flow} could not start the run of story {sid}. '
                'Stop the flow, or try again?')
    if why == conductfail.WHY:
        return (f'The run {session} of story {sid} of flow {flow} failed, and no decision start '
                'is left for it. Stop the flow, or try again?')
    if why == conductfail.BUDGET:
        return (f'The run {session} of story {sid} of flow {flow} failed, and the flow has no '
                f'decision start left. Resume it with AP resume {session}, or stop the flow?')
    if why == 'run-stopped':
        return (f'The run {session} of story {sid} of flow {flow} was stopped. Resume it with '
                f'AP resume {session}, or stop the flow?')
    return (f'The plan session {session} of story {sid} of flow {flow} ended with no plan that '
            'the runner can use. Stop the flow, or plan again?')


note = conductprompt.note
problem_of = conductprompt.problem_of


state_of = conductheal.state_of
plan_sessions = conductheal.plan_sessions


def conduct(conductor, rec, info):
    """One pass of the step `stories` of the conductor: the stages of each story, then the claim,
    the watch leases and the end rule. None to go on, else the result of the process."""
    flow, leases = conductor.flow, conductor.leases
    leases.hold('flow conduct')  # `design start` released the claim and its lease
    leases.claim(claim_stage((rec or {}).get('stories') or {}))
    out = advance(conductor, rec, info)
    if out is not None:
        return out
    fresh = conductrec.read(flow) or {}
    now = flows.load_flow(flow) or info  # a merge can come after the read of the pass
    if all_ended(now):
        return finish(conductor, now)
    stories = fresh.get('stories') or {}
    leases.claim(claim_stage(stories))
    leases.watch_set(watched(stories))
    state = 'running' if stories != ((rec or {}).get('stories') or {}) else 'waiting'
    if fresh.get('state') != state:  # a story that waits for a merge or a dependency: waiting
        conductrec.update(flow, state=state)
    return None


def claim_stage(stories):
    """The stage of the claim `driver`: `plan` while a story plans (or before the first story)
    and no story runs, else `run`."""
    stages = {s.get('stage') for s in stories.values() if isinstance(s, dict)}
    if 'run' in stages or stages and not stages & {'worktree', 'plan'}:
        return 'run'
    return 'plan'


def watched(stories):
    """The sessions that the conductor watches: the newest plan or run session of each story in
    the stage `plan` or `run`."""
    metas, out = guard.session_metas(), set()
    for s in stories.values():
        field = {'plan': 'plan_session', 'run': 'run_session'}.get((s or {}).get('stage'))
        if field and s.get(field):
            out.add(guard.newest(s[field], metas))
    return out


def all_ended(info):
    """True when every story of the flow is done, failed or blocked in flow.json."""
    found = (info or {}).get('steps') or {}
    return bool(found) and all((s.get('state') or 'queued') in ENDED for s in found.values())


def finish(conductor, info):
    """The end rule: every story ended, so the record is `done` and the process ends. The stage
    of each story that ended after the read of the pass becomes `ended` first. The note comes
    next: a kill before the record write writes it no second time."""
    flow = conductor.flow
    stories = (conductrec.read(flow) or {}).get('stories') or {}
    for sid, step in sorted(((info or {}).get('steps') or {}).items()):
        if sid in stories:
            end_stage(flow, sid, conductrec.story({'stories': stories}, sid), step)
    if changeapply.route(conductor, conductrec.read(flow), info):  # a story merged in this pass
        return None  # a model of its batch may still run: the next pass comes here again
    if not conductprompt.logged(flow, kind='note', text=STORIES_RAN):
        note(flow, STORIES_RAN, 'every story is done, failed or blocked in flow.json')
    conductrec.update(flow, state='done', step='done')
    conductor.leases.end_all()
    conductor.leases.release()
    return conductor.result('done')


def unhold(flow, rec):
    """A quiet flow: the held prompt of each plan session gets its safety deadline again
    (`conductprompt.unhold`)."""
    metas = guard.session_metas()
    for s in ((rec or {}).get('stories') or {}).values():
        if isinstance(s, dict) and s.get('plan_session'):
            conductprompt.unhold(flow, guard.newest(s['plan_session'], metas), rec, PLAN)


def advance(conductor, rec, info):
    """One pass over the stories of the flow: None to go on, else the result of the process
    (the stop path)."""
    flow = conductor.flow
    if decide.flow_quiet(flow) or flowdone.flow_finished(info):
        return None
    conductprompt.catch_up(flow, rec, kind=PLAN)
    ready = flows.ready_steps(info)
    known = (rec or {}).get('stories') or {}
    for sid, step in (info.get('steps') or {}).items():
        story = conductrec.story(rec, sid)
        if sid in ready and (sid not in known or story['stage'] == 'ended') \
                or sid in known and requeued(step, story):
            story = begin(flow, sid, story, sid in known, sid in ready)
            if story is None:
                continue  # an old session still runs: the next pass stops it again
        elif sid not in known:
            continue  # not started by the conductor, and not ready
        out = visit(conductor, sid, step, story, rec, info, ready)
        if out is not None:
            return out
    conductfail.catch_up(flow, conductrec.read(flow))  # after the visits: the newest runs
    return None


def requeued(step, story):
    """True when the user queued the story again (`design step <id> --state queued`) and no pass
    saw an end state between: from `planning`, or from `failed` or `blocked` while no conductor
    ran. Its record keeps a stage of the old work, which a queued story never has: the worktree
    stage sets `planning` before `plan`."""
    return (step.get('state') or 'queued') == 'queued' and story['stage'] in AFTER_WORKTREE


def begin(flow, sid, story, again, ready=True):
    """Write the story record of a ready story before its first step. A story that ended and
    is queued again starts with a new plan session: the old one is superseded. A requeued story
    that is not ready waits in the stage `worktree` for its slot. None when an old session could
    not be stopped: the record keeps its ids, and the next pass tries again."""
    olds = conductheal.old_plans(flow, sid, story, again)
    runs = [story['run_session'], *(conductheal.old_runs(flow, sid) if again else ())]
    if not all([conductheal.stop_old(flow, sid, s) for s in dict.fromkeys((*olds, *runs))]):
        return None
    if again and not conductheal.drop_run_journal(flow, sid, runs):
        return None
    superseded = story['superseded'] + [s for s in olds if s not in story['superseded']]
    asked = (story['ask'] or {}).get('qid')
    if asked:  # the question is about the old work: it never blocks the queue of the new one
        questions.cancel(flow, f'story {sid} is queued again: its old work is superseded',
                         qid=asked)
    story = conductrec.update_story(flow, sid, stage='worktree', plan_session=None,
                                    plan_file=None, run_session=None, ask=None, decision=None,
                                    limit_rule=None, superseded=superseded)
    note(flow, f'the conductor starts story {sid}' + (' again' if again else ''),
         'the story is ready: its dependencies are done and a slot is free' if ready
         else 'the story is queued again: it waits for its dependencies and a free slot')
    return story


def visit(conductor, sid, step, story, rec, info, ready):
    """One step of the story sid; None, or the result of the stop path."""
    flow = conductor.flow
    if end_stage(flow, sid, story, step) or changeapply.owns(flow, sid):
        return None
    if story['ask']:
        return wait_ask(conductor, sid, story)
    if story['stage'] == 'worktree':
        return worktree(conductor, sid, step, ready)
    if story['stage'] == 'plan':
        return plan(conductor, sid, step, story, rec, info)
    if story['stage'] == 'run':
        return run(conductor, sid, step, story, rec, info)
    return None  # `ran`: the story waits for its merge (Story 12)


def end_stage(flow, sid, story, step):
    """True when the story is done, failed or blocked in flow.json; its stage becomes `ended`
    (once, with a note)."""
    state = step.get('state') or 'queued'
    if state not in ENDED:
        return False
    if story['stage'] != 'ended':
        conductrec.update_story(flow, sid, stage='ended')
        note(flow, f'story {sid} is {state}: the conductor ends its stages',
             'the state of the story in flow.json')
    return True


# the worktree ----------------------------------------------------------------------------------

def worktree(conductor, sid, step, ready):
    """`design worktree` of the story (journaled: a second call reuses the open worktree)."""
    flow = conductor.flow
    state = step.get('state') or 'queued'
    if state != 'queued' and step.get('worktree'):  # planning: the worktree is open
        conductrec.update_story(flow, sid, stage='plan')
        return None
    if state == 'queued' and sid not in ready:
        return None  # no free slot now: the next pass tries again
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out):
            made = steps.open_step(flow, sid)
    except FAILED_STARTS as exc:
        sys.stdout.write(out.getvalue())
        note(flow, f'the conductor could not open the worktree of story {sid}',
             problem_of(exc, out.getvalue()))
        return ask(conductor, sid, 'worktree')
    sys.stdout.write(out.getvalue())
    conductrec.update_story(flow, sid, stage='plan')
    note(flow, f"the conductor opened the worktree of story {sid}: {made.get('worktree')}",
         'design worktree' + (' (reused)' if made.get('reused') else ''))
    return None


# the plan ----------------------------------------------------------------------------------------

def plan(conductor, sid, step, story, rec, info):
    """Find or start the plan session of the story, hand its prompts to `conductprompt` and
    check its plan file."""
    flow, wt = conductor.flow, step.get('worktree')
    if not wt:
        conductrec.update_story(flow, sid, stage='worktree')
        return None
    first = story['plan_session']
    if not first:
        found = plan_sessions(flow, sid, story['superseded'])
        first = found[-1] if found else start_plan(conductor, sid, wt, info)
        if first is None:
            return None  # the start failed: the driver question waits
        problem = conductheal.finish_plan_launch(flow, wt, first, info.get('cli_args') or ()) \
            if found else None
        if problem:
            note(flow, f'the conductor could not finish the start of the plan session {first} '
                       f'of story {sid}', problem)
            ask(conductor, sid, 'plan-start')
            return None  # its supervisor did not start: the driver question waits
        conductrec.update_story(flow, sid, plan_session=first)
        if found:
            note(flow, f'the conductor follows the plan session {first} of story {sid}',
                 'the session started before the conductor wrote its record')
    newest = follow(flow, sid, 'plan_session', first)
    sdir = conductprompt.session_folder(newest)
    st = state_of(newest)
    status = st.get('status')
    waiting = st.get('waiting') if status == 'waiting' else None
    if waiting and not answer_pending(sdir, st):
        out = conductprompt.handle(flow, newest, waiting, rec, PLAN)
        if out.get('did') == 'stop':
            return conductor.stop(out.get('reason') or PLAN.stop_reason)
        return None
    if status == 'done':
        return plan_done(conductor, sid, wt, newest, st)
    if status == 'failed' and (st.get('limit') or {}).get('handled_by') == 'agent':
        if not conductprompt.logged(flow, kind='note', session=newest, limit=True):
            note(flow, f'the plan session {newest} of story {sid} waits for a long usage limit',
                 'the session resumes after the reset ("Long Limits")', session=newest,
                 limit=True)
        return None
    if status in ('failed', 'stopped'):
        note(flow, f'the plan session {newest} of story {sid} is {status}',
             'the conductor never guesses a plan')
        return ask(conductor, sid, 'plan', newest)
    return None


def start_plan(conductor, sid, wt, info):
    """Start the plan session of the story in its worktree; its id, or None when it did not
    start (one driver question then, not a crash loop)."""
    flow, out = conductor.flow, io.StringIO()
    try:
        with contextlib.redirect_stdout(out), decide.in_folder(wt):
            first = plancmd.start_plan(flow, sid, list(info.get('cli_args') or ()))
    except FAILED_STARTS as exc:
        sys.stdout.write(out.getvalue())
        note(flow, f'the conductor could not start the plan session of story {sid}',
             problem_of(exc, out.getvalue()))
        ask(conductor, sid, 'plan-start')
        return None
    sys.stdout.write(out.getvalue())
    note(flow, f'the conductor started the plan session {first} of story {sid}',
         'the plan stage of the story')
    return first


def plan_done(conductor, sid, wt, newest, st):
    """The plan session is done: its plan file must pass `plan check`, else one driver
    question (`Plan again` supersedes the session)."""
    flow, rel = conductor.flow, conductheal.inside(wt, st.get('plan_file'))
    verdict = 'no plan file'
    path = Path(wt) / rel if rel else None
    try:
        if path is not None and path.is_file():
            with decide.in_folder(wt):  # plan check reads the folder of the plans from Git
                verdict = plancheck.check_plan(path)['verdict']
    except OSError:  # a plan that nobody can read (a right): the same driver question
        verdict = 'the plan file cannot be read'
    if verdict in USABLE:
        conductrec.update_story(flow, sid, stage='run', plan_file=rel)
        note(flow, f'the plan session {newest} of story {sid} wrote the plan {rel}',
             f'plan check: {verdict}')
        return None
    note(flow, f'the plan of story {sid} fails plan check', f'plan check: {verdict}')
    return ask(conductor, sid, 'plan', newest)


def follow(flow, sid, field, session):
    """The newest session of the chain of session (a resume replaces it); the story record
    keeps its id."""
    newest = guard.newest(session)
    if newest != session:
        conductrec.update_story(flow, sid, **{field: newest})
        note(flow, f'the conductor follows the session {newest} of story {sid}',
             f'it resumes the session {session}')
    return newest


# the run ------------------------------------------------------------------------------------------

def run(conductor, sid, step, story, rec, info):
    """Start the run of the story with its plan (once) and watch it to its end. A prompt of the
    run gets one queue question (`conductprompt.ask_run`)."""
    flow = conductor.flow
    first = story['run_session']
    opened = conductheal.open_run_journal(flow, sid)
    if opened:  # a kill before the end of its journal: close it first, also for a recorded run
        first = recover_run(conductor, sid, step, story, info, opened, first)
        if first is None:
            return None
    elif not first:
        if step.get('state') == 'running' and step.get('session'):
            first = step['session']  # the run-step journal marked it before a kill
        else:
            first = start_run(conductor, sid, step, story, info)
            if first is None:
                return None
        conductrec.update_story(flow, sid, run_session=first)
    newest = follow(flow, sid, 'run_session', first)
    st = state_of(newest)
    waiting = st.get('waiting') if st.get('status') == 'waiting' else None
    if waiting and not answer_pending(conductprompt.session_folder(newest), st):
        conductprompt.ask_run(flow, newest, waiting, rec)
    elif st.get('status') == 'done':
        conductrec.update_story(flow, sid, stage='ran')
        note(flow, f'the run {newest} of story {sid} is done: the story waits for its merge',
             'the run session ended done')
    elif st.get('status') in ('failed', 'stopped'):
        newer = conductfail.newer_run(flow, sid, newest)
        if newer:  # a decision model or the user started it: it carries the work on
            conductrec.update_story(flow, sid, run_session=newer)
            note(flow, f'the conductor follows the run {newer} of story {sid}',
                 f"it started after the {st['status']} run {newest}")
            return None
        if st['status'] == 'stopped':  # `AP stop` of the user: only the user resumes it
            note(flow, f'the run {newest} of story {sid} is stopped',
                 'the conductor never resumes a run that was stopped')
            return ask(conductor, sid, 'run-stopped', newest)
        return conductfail.handle(
            conductor, sid, story, newest, st, functools.partial(ask, conductor, sid),
            functools.partial(start_run, conductor, sid, step, story, info))
    return None


def recover_run(conductor, sid, step, story, info, opened, recorded):
    """Finish the open run-step journal `opened` of the story (the supervisor registers, the
    story is marked running); the run that it made, now in the story record, or None when the
    start failed. The run of the limit rule keeps its flag."""
    rule = conductfail.NO_REVIEW in ((opened.get('data') or {}).get('cli_args') or ())
    kept = (opened.get('params') or {}).get('plan') if runcmd.has_session(opened) else None
    first = start_run(conductor, sid, step, story, info, [conductfail.NO_REVIEW] if rule else (),
                      kept)  # a journal with a session keeps the plan of its first start
    if first is not None and first != recorded:
        conductrec.update_story(conductor.flow, sid, run_session=first,
                                **({'limit_rule': first} if rule else {}))
    return first


def start_run(conductor, sid, step, story, info, extra=(), plan=None):
    """`run --step` of the story in its worktree (the run-step journal makes it idempotent);
    the session id, or None when it did not start (one driver question then). extra: more
    runner flags (the limit rule: no external review). plan: the plan of an open run-step journal
    (a recovery): the run goes on with it, though the saved path may have changed since."""
    flow, out = conductor.flow, io.StringIO()
    cli_args = with_flags(list(info.get('cli_args') or ()), extra)
    wt = step.get('worktree') or '.'
    plan_file = plan or conductheal.inside(wt, story['plan_file'])  # the saved path may change
    if plan_file is None:
        note(flow, f'the conductor could not start the run of story {sid}',
             f"the plan {story['plan_file']} is not inside the worktree")
        ask(conductor, sid, 'run-start')
        return None
    try:
        with contextlib.redirect_stdout(out), decide.in_folder(wt):
            started = runcmd.start_run(flow, sid, plan_file, cli_args)
    except FAILED_STARTS as exc:
        sys.stdout.write(out.getvalue())
        note(flow, f'the conductor could not start the run of story {sid}',
             problem_of(exc, out.getvalue()))
        ask(conductor, sid, 'run-start')
        return None
    sys.stdout.write(out.getvalue())
    note(flow, f"the conductor started the run {started['session']} of story {sid}",
         f'the plan {plan_file}' + (' (resumed)' if started.get('resumed') else ''))
    return started['session']


def with_flags(cli_args, extra):
    """cli_args with the flags of extra (`--name=value`): each flag of the same name goes first,
    also in the form `--name value`."""
    names = {flag.partition('=')[0] for flag in extra}
    out, drop_next = [], False
    for arg in cli_args:
        if drop_next:
            drop_next = False
        elif arg in names:
            drop_next = True  # its value is the next argument
        elif arg.partition('=')[0] not in names:
            out.append(arg)
    return out + list(extra)


# the driver questions of a story ---------------------------------------------------------------

def ask(conductor, sid, why, session=None):
    """Ask the driver question `why` of the story once (an open one with the same text is
    reused); only this story waits for its answer."""
    flow = conductor.flow
    qid = conductprompt.driver_question(flow, ask_text(why, flow, sid, session), *ASKS[why],
                                        about=f' of story {sid}')
    if qid is None:
        return conductor.result('quiet', reason='the flow is quiet')
    conductrec.update_story(flow, sid, ask={'qid': qid, 'why': why, 'session': session})
    return None


def replaced(flow, sid, asked):
    """The session that replaced the session of an open driver question of the story (a resume,
    or for a run a newer run of the story), else None. A question with no session: None."""
    session = asked.get('session')
    if not session:
        return None
    newest = guard.newest(session)
    if newest != session:
        return newest
    return None if asked.get('why') == 'plan' else conductfail.newer_run(flow, sid, session)


def drop_ask(flow, sid, asked, newer):
    """Clear the driver question of the story: the session newer replaced its session, and the
    next pass follows newer."""
    conductrec.update_story(flow, sid, ask=None)
    note(flow, f"the conductor follows the session {newer} of story {sid}",
         f"it replaced the session {asked['session']} of the driver question "
         f"{asked.get('qid')}", question=asked.get('qid'))
    return None


def wait_ask(conductor, sid, story):
    """Act on the answer to the driver question of the story: `Try again` and `I resumed the
    run` clear it, `Plan again` supersedes the plan session, each other answer runs the stop
    path. A newer session of the question (`replaced`) clears it with no stop."""
    flow, asked = conductor.flow, story['ask']
    q = conductprompt.find_question(flow, asked.get('qid'))
    if q is not None and flows.unanswered(q):
        newer = replaced(flow, sid, asked)
        if newer is None:
            return None
        # the user resumed the session (AP resume) and gave no answer: the question is moot
        questions.cancel(flow, f"the session {newer} replaced the session {asked['session']}",
                         qid=asked.get('qid'))
        return drop_ask(flow, sid, asked, newer)
    answer = conductprompt.chosen(q)
    if answer not in GO_ON:
        # a resume wins over a stop: a kill after the cancel above leaves a cancelled question,
        # and the timer can answer `Stop the flow` in the sweep of the resume (questions.rebind)
        newer = replaced(flow, sid, asked)
        if newer is not None:
            return drop_ask(flow, sid, asked, newer)
        return conductor.stop(f"the driver question {asked.get('qid')}: {answer or 'no answer'}")
    fields = {'ask': None}
    if asked.get('why') == conductfail.WHY and asked.get('session'):
        conductfail.save(flow, sid, asked['session'], grant=True)  # `Try again`: one more start
    if answer == PLAN_AGAIN:
        old = [s for s in (story['plan_session'], asked.get('session'))
               if s and s not in story['superseded']]
        fields.update(stage='plan', plan_session=None, plan_file=None,
                      superseded=story['superseded'] + sorted(set(old)))
    conductrec.update_story(flow, sid, **fields)
    note(flow, f"the answer to the driver question {asked.get('qid')} of story {sid}: {answer}",
         'the conductor goes on', question=asked.get('qid'))
    return None
