"""The passes of the conductor over a SIMPLE flow (Story 15): one story, no epic.

`Conductor.step` calls `conduct` for a SIMPLE flow after its checks of a quiet flow and of a final
record. One pass does one step of the virtual story (`simplestory.SIMPLE_ID`) in `conductor.json`:

    plan ──────────────────────► explain ─► decide ─► run ───────► publish ───────► flow `done`,
      │ a task: the plan session     └── simpledecide ──┘ │             │           record `done`
      │ a given file: no session  ▲                       │ failed      │ refused
      └─► plan check ─────────────┘                       ▼             ▼
             │ not usable                           conductfail   driver question:
             ▼                                                    Stop the flow | Try again
      driver question: Stop the flow | Plan again (a new plan session from the task)

Note: each word of the first line is one stage of the story record. With `decide = 0` the stage
after the plan check is `decide` at once. A conductor that starts again reads the record, the
sessions and the publish of the flow first, so no plan session, run or publish starts twice. The
flow ends at the publish: no CI wait and no merge.

Rules of the plan:
- The plan session follows the rules of an epic story (`conductstory.plan_session`): its prompts
  go to `conductprompt` with the kind `PLAN`, a failed start and a lost session get one driver
  question. It runs in the flow repository with the task of the flow and the runner flags of `flow
  start`, and it has no `step`.
- A plan file that the flow started with (`flow start --plan`) gets the plan check only. `Plan
  again` puts its path into `superseded`, so the next pass plans from the task.
- `check` is the one way into the stages after the plan, also for a revised plan (`simpledecide`).
  Its write drops the question, the places and the open revision of the plan before it, so no old
  answer starts a run.
- `title` and `goal` of the plan go into the story record: the runner can move the plan file before
  the pull request text needs them.

Rules of the run:
- `run` starts `AP run` in this process (`runcmd.start_simple_run`) with the place that the user,
  the timer or `decide = 0` chose and the runner flags of `flow start`. It looks for earlier work
  first: an open new-worktree journal (the same start goes on), the run of the record, and a run
  session of the flow that a kill left with no record (`conductheal.last_run`).
- The watch of the run is the one of an epic story (`conductstory.watch_run`): the prompts, a
  resume, a stopped run (a driver question) and a failed run (`conductfail`: `run-failed`, the limit
  rule).
- The limit rule starts the run again in the folder of the run (`start_again`), never in a second
  worktree.

Rules of the change requests (Story 13, `AP change add`):
- `changeapply.route` runs first in each pass. It puts an open change into the text of a plan
  session that did not start, into the feedback of a draft, or into the batch of a running run.
- At the implement question, `simpledecide` starts the batch. `route` goes on with it, and it owns
  the flow until `changed` checks the new plan. Then the user gets a new explanation and question.
- The end of the flow refuses each change that is still open (`close`).

Rules of the publish:
- Only a run that ended `done` is published. The flow keeps its `publish_choice`. A request is not
  necessary: `AP publish` ends the flow also with a push only, with no `gh`, or with no remote.
- `published` in the story record is the guard. A publish that a kill left with no record is found
  in `flow.json` or in the log of the run session (`publish.ended_publish`).
- A refused publish asks one driver question. With no network it asks nothing (`offline`), and a
  later pass tries again.
- `AP publish` closes the flow when no session of it is live. Else `close` does it in a later pass,
  with no second publish. It also ends a flow that a kill left published and not closed.
- A newer run of the flow (the user started it) replaces the published one: back to the stage `run`.

No runner gate: only an epic needs a new runner (`gate.require_epic`).

Layer: it imports `changeapply`, `changerun`, `changes`, `common`, `conductend`, `conductfail`,
`conductheal`, `conductprompt`, `conductpush`, `conductrec`, `conductstory`, `decide`, `flowdone`,
`flows`, `layout`, `place`, `publish`, `questions`, `remotes`, `runcmd`, `simpledecide`,
`simpleexplain` and `simplestory`. Only `conductor` imports it.
"""
import functools
from pathlib import Path

from . import (
    changeapply, changerun, changes, common, conductend, conductfail, conductheal, conductprompt,
    conductpush, conductrec, conductstory, decide, flowdone, flows, layout, publish, questions,
    remotes, runcmd, simpledecide, simpleexplain, simplestory)
from .place import implementation_place, run_work
from .simplestory import given_plan, SIMPLE_ID

PLAN_FILE = 'plan-file'  # the driver question of a given plan file that the runner cannot use
PUBLISH = 'publish'      # the driver question of a refused publish
# why: (options, reason) of each driver question that only a SIMPLE flow has
ASKS = {PLAN_FILE: ([conductstory.STOP_FLOW, conductstory.PLAN_AGAIN],
                    'the driver never runs a plan that the runner cannot use; `Plan again` starts '
                    'a plan session from the task of the flow'),
        PUBLISH: ([conductstory.STOP_FLOW, conductstory.TRY_AGAIN],
                  'the publish of the run did not end; the flow decision log has the reason'),
        **simpledecide.ASKS}
NO_REQUEST = 'its run is done and published with no pull request'  # why the flow is done
CLOSE_WAITS = 'the flow is published: it ends when its live sessions end'

note = conductprompt.note


def conduct(conductor, rec, info):
    """One pass over a SIMPLE flow: None to go on, else the result of the process."""
    flow, before = conductor.flow, rec
    if SIMPLE_ID not in (rec.get('stories') or {}):
        conductrec.update_story(flow, SIMPLE_ID, stage='plan')
    changeapply.route(conductor, conductrec.read(flow), info)  # first: a plan text gets the changes
    rec = conductrec.read(flow) or {}
    story = conductrec.story(rec, SIMPLE_ID)
    conductor.leases.claim(story['stage'])  # each stage of a simple flow is one of `flows.STAGES`
    # a published flow that a kill left open has its end only: no stage starts again
    out = close(conductor) if finished(flow, info) else visit(conductor, story, rec, info)
    if out is not None:
        return out
    conductfail.catch_up(flow, conductrec.read(flow))  # after the visit: the newest run
    fresh = conductrec.read(flow) or {}
    return conductstory.end_pass(conductor, before, fresh,
                                 conductrec.story(fresh, SIMPLE_ID)['stage'])


def finished(flow, info):
    """True when the flow has its end: `flowdone.flow_finished`, and the publish record is of the
    newest run. A run that started after the published one (the user resumed or started it, while
    the flow was open) has a result that no record holds: the stages of the story follow it."""
    if not flowdone.flow_finished(info):
        return False
    saved = info.get('publish') or {}
    if info.get('state') == flows.DONE or not saved.get('session'):
        return True
    return conductfail.newer_run(flow, SIMPLE_ID, saved['session']) is None


def visit(conductor, story, rec, info):
    """One step of the story; None, or the result of the process."""
    flow = conductor.flow
    if decide.flow_quiet(flow):
        return None
    conductprompt.catch_up(flow, rec, kind=conductprompt.PLAN)
    if changeapply.owns(flow, SIMPLE_ID):
        return changed(conductor, story, rec, info)
    if story['ask']:
        if story['ask'].get('why') == simpledecide.NO_PLACE:
            return simpledecide.wait_place(conductor, story)
        return conductstory.wait_ask(conductor, SIMPLE_ID, story, (info.get('plan'),))
    if story['stage'] == 'plan':
        return plan(conductor, story, rec, info)
    if story['stage'] == 'explain':
        return simpledecide.explain(conductor, story, info)
    if story['stage'] == 'decide':
        return simpledecide.follow(conductor, story, info,
                                   functools.partial(check, conductor, info))
    if story['stage'] == 'run':
        return run(conductor, story, rec, info)
    if story['stage'] == 'publish':
        return publish_stage(conductor, story, info)
    return None


# the plan ----------------------------------------------------------------------------------------

def plan(conductor, story, rec, info):
    """The plan of the flow: the file that it started with, or the file of its plan session."""
    given = given_plan(info, story)
    if given:
        rel = layout.repo_relative(info['repo'], given)
        return check(conductor, info, rel,
                     f'the flow started with the plan {rel}: no plan session', PLAN_FILE)
    return conductstory.plan_session(
        conductor, SIMPLE_ID, info['repo'], story, rec, info,
        functools.partial(start_plan, conductor, info), functools.partial(written, conductor, info))


def written(conductor, info, session, st):
    """The plan session is done: the check of the plan file that it names."""
    rel = conductheal.inside(info['repo'], st.get('plan_file'))
    return check(conductor, info, rel, f'the plan session {session} wrote the plan {rel}', 'plan',
                 session)


def start_plan(conductor, info):
    """Start the plan session from the task of the flow, with the changes that the flow has
    (`changeapply.to_story_text`); its id, or None (a driver question)."""
    return conductstory.start_plan(conductor, SIMPLE_ID, info['repo'], info,
                                   desc=info.get('task') or '',
                                   block=changes.story_block(conductor.flow, SIMPLE_ID))


def check(conductor, info, rel, done, why, session=None):
    """The plan file rel (relative to the flow repository, or absolute) must pass `plan check`,
    else the driver question `why` (session: the plan session that it names). A usable plan goes to
    the next stage, and the log gets the line `done`."""
    flow, path = conductor.flow, Path(info['repo']) / rel if rel else None
    verdict = conductstory.plan_verdict(info['repo'], path)
    if verdict not in conductstory.USABLE:
        note(flow, 'the plan of the flow fails plan check', f'plan check: {verdict}')
        return conductstory.ask(conductor, SIMPLE_ID, why, session, {**conductstory.ASKS, **ASKS})
    title, goal = simpleexplain.head_of(path)
    conductrec.update_story(
        flow, SIMPLE_ID, plan_file=rel, title=title, goal=goal,
        stage='decide' if simpledecide.implements_unasked() else 'explain',
        question=None, places=[], place=None, revise=None)  # they were of the plan before this one
    note(flow, done, f'plan check: {verdict}')
    return None


def changed(conductor, story, rec, info):
    """A batch of change requests owns the flow. When it brought them into a plan with no run, the
    plan gets its check, and the batch ends."""
    entry, rel = conductrec.change(rec, SIMPLE_ID), story['plan_file']
    if entry['phase'] != 'committed' or entry['session']:
        return None  # `changeapply.route` goes on with it
    out = check(conductor, info, rel, f'the plan {rel} got its change requests',
                simpledecide.REVISED)
    if out is None:
        changerun.release(conductor.flow, SIMPLE_ID)
    return out


# the run -----------------------------------------------------------------------------------------

def run(conductor, story, rec, info):
    """Find or start the run of the plan, and watch it to its end."""
    flow, first = conductor.flow, story['run_session']
    opened = conductheal.open_worktree_journal(flow, story['plan_file'])
    if opened or not first:
        found = None if opened else conductheal.last_run(flow, SIMPLE_ID)
        first = adopt(conductor, info, found) if found else start(conductor, story, info)
        if first is None:
            return None  # the driver question waits
        conductrec.update_story(flow, SIMPLE_ID, run_session=first)
    return conductstory.watch_run(conductor, SIMPLE_ID, story, rec, first,
                                  functools.partial(ran, flow),
                                  functools.partial(start_again, conductor, info))


def ran(flow, session):
    conductrec.update_story(flow, SIMPLE_ID, stage='publish')
    note(flow, f'the run {session} of the flow is done: the conductor publishes it',
         'the run session ended done')


def session_meta(session):
    """The session.json of a session, or {}."""
    return common.read_json(conductprompt.session_folder(session) / 'session.json', {}) or {}


def adopt(conductor, info, session):
    """The run session that a kill left with no record: its id, or None when its launch cannot be
    finished (a driver question)."""
    flow = conductor.flow
    problem = conductheal.finish_launch(flow, session_meta(session).get('repo') or info['repo'],
                                        session, info.get('cli_args') or (), 'run')
    if problem:
        return not_started(conductor, problem)
    note(flow, f'the conductor follows the run {session} of the flow',
         'the session started before the conductor wrote its record')
    return session


def start(conductor, story, info):
    """Start the run in the place of the story record: its session id, or None."""
    return launch(conductor, info['repo'], story['plan_file'],
                  (story['place'] or {}).get('run_args') or (), info.get('cli_args') or ())


def start_again(conductor, info, extra):
    """Start the run of the same plan again with more runner flags (extra), in the folder of the
    run: its worktree, or the flow repository. A run that made its branch is on it, so `AP place`
    gives the arguments that fit now."""
    folder, plan = simplestory.worktree_of(info, SIMPLE_ID), simplestory.plan_path(info)
    if plan is None:
        return not_started(conductor, 'the plan file of the run is gone')
    here = next(option for option in implementation_place(folder, plan=plan)['options']
                if option['option'] == 'here')
    flags = [arg for arg in info.get('cli_args') or () if arg != '--worktree']
    return launch(conductor, folder, layout.repo_relative(folder, str(plan)), here['run_args'],
                  runcmd.with_flags(flags, extra))


def launch(conductor, folder, rel, run_args, cli_args):
    """`AP run` of the plan rel in the folder: the session id, or None when it did not start (one
    driver question then)."""
    flow = conductor.flow
    try:
        with decide.in_folder(folder):
            started = runcmd.start_simple_run(flow, rel, run_args, cli_args)
    except conductheal.FAILED_STARTS as exc:
        return not_started(conductor, conductprompt.problem_of(exc, ''))
    note(flow, f"the conductor started the run {started['session']} of the flow",
         f'the plan {rel}' + (' (resumed)' if started.get('resumed') else ''))
    return started['session']


def not_started(conductor, problem):
    """The run did not start: the driver question waits."""
    note(conductor.flow, 'the conductor could not start the run of the flow', problem)
    conductstory.ask(conductor, SIMPLE_ID, 'run-start')
    return None


# the publish and the end of the flow -------------------------------------------------------------

def publish_stage(conductor, story, info):
    """Publish the done run once, then end the flow."""
    flow, session = conductor.flow, story['run_session']
    newer = conductfail.newer_run(flow, SIMPLE_ID, session)
    if newer:
        if not conductheal.launched(flow, newer):  # a kill can leave the start of the run open
            note(flow, f'the conductor could not finish the start of the run {newer}',
                 'the run of the flow stays as it is')
            return conductstory.ask(conductor, SIMPLE_ID, 'run-start')
        conductrec.update_story(flow, SIMPLE_ID, stage='run', run_session=newer, published=None)
        note(flow, f'the conductor follows the run {newer} of the flow',
             f'it started after the run {session}')
        return None
    if not story['published']:
        if not conductend.enabled():
            return None  # test only: `AUTOPILOT_END_STAGES=off`
        given = earlier_publish(info, session)
        if given is None:
            given, problem = publish_run(flow, story, info)
            if problem:
                return refused(conductor, session, problem)
        conductrec.update_story(flow, SIMPLE_ID, published=given)
        note(flow, f'the publish of the run {session} of the flow ended',
             given['pr'] or given['skipped'] or 'the branch is pushed, with no pull request')
    return close(conductor)


def earlier_publish(info, session):
    """What a publish of the run session gave before a kill, or by the hand of the user; None when
    none ended."""
    saved = info.get('publish') or {}
    if saved.get('session') == session and flowdone.publish_done(saved):
        return {'pr': saved.get('pr'), 'pushed': True, 'skipped': None}
    return publish.ended_publish(conductprompt.session_folder(session))


def publish_run(flow, story, info):
    """`AP publish` of the run in its folder, with the built-in text: (what it gave, None), or
    (None, the problem)."""
    out, problem = conductpush.publish_story(
        flow, None, story['run_session'], simplestory.worktree_of(info, SIMPLE_ID),
        title=story['title'], body_file=simpleexplain.pr_body(flow, info))
    if problem is None and 'flow_done' not in out:  # the user must repeat such a publish
        problem = common.one_line(out.get('skipped')) or 'the publish did not end'
    if problem:
        return None, problem
    return {'pr': (out['pr'] or {}).get('url'), 'pushed': out['pushed'],
            'skipped': out['skipped']}, None


def refused(conductor, session, problem):
    """A refused publish: its problem goes to the flow log, and the driver question waits. With no
    network there is no question, and the next pass tries again."""
    flow = conductor.flow
    if decide.flow_quiet(flow) or offline(flow, f'publish of the run {session}', problem):
        return None  # a stop came: the next pass ends the conductor
    note(flow, f'the conductor could not publish the run {session} of the flow', problem)
    return conductstory.ask(conductor, SIMPLE_ID, PUBLISH, session, asks=ASKS)


def offline(flow, what, problem):
    """`conductpush.no_network` for the remote of the run folder. The branch is the base of the pull
    request: the remote has no run branch before the first publish."""
    now = simplestory.view(flows.load_flow(flow) or {})
    folder, meta = now['worktree'], session_meta(now['session'])
    return bool(meta) and conductpush.no_network(
        flow, (folder, *remotes.git_remote(folder)), run_work(meta)[2], what, problem)


def run_after(flow, info):
    """True when a run started after the published one (the run of the story record, or the one of
    the publish record when the user published a newer run): it can have no supervisor yet, so it
    is no live session. The next pass follows it."""
    known = [s for s in (conductrec.story(conductrec.read(flow), SIMPLE_ID)['run_session'],
                         (info.get('publish') or {}).get('session')) if s]
    return bool(known) and all(conductfail.newer_run(flow, SIMPLE_ID, s) for s in known)


def close(conductor):
    """End the published flow, then the record: the result `done`. None while a session of the flow
    lives: the next pass tries again."""
    flow = conductor.flow
    info = flows.load_flow(flow) or {}
    if info.get('state') != flows.DONE:  # else `AP publish` ended it
        live = flowdone.live_sessions(flow)
        if live:  # no write of flow.json in each pass
            simpledecide.note_once(flow, CLOSE_WAITS, f"live sessions: {', '.join(live)}")
            return None
        why = {} if info.get('publish') else {'why': NO_REQUEST}
        if not flowdone.close_run(flow, unless=lambda: run_after(flow, info), **why):
            return None  # a session, a newer run or a stop came between
    # a change request that came in this pass gets its refusal: no later pass does it
    changeapply.route(conductor, conductrec.read(flow), flows.load_flow(flow))
    questions.cancel(flow)  # nobody acts on an answer now
    if not flowdone.end_record(flow):
        return None  # a run opened the flow again: the next pass follows it
    conductor.leases.end_all()
    conductor.leases.release()
    return conductor.result('done')
