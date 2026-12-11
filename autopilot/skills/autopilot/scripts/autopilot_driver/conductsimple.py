"""The passes of the conductor over a SIMPLE flow (Story 15): one story, no epic.

`Conductor.step` calls `conduct` for a SIMPLE flow after its checks of a quiet flow and of a final
record. One pass does one step of the virtual story (`simplestory.SIMPLE_ID`) in `conductor.json`:

    plan ──────────────────────► explain ─► decide ─► run ─► publish
      │ a task: the plan session      (the next stages of the driver)
      │ a given file: no session  ▲
      └─► plan check ─────────────┘ with `decide = 0` the stage is `decide` at once
             │ not usable
             ▼
      driver question: Stop the flow | Plan again (a new plan session from the task)

Note: each word of the first line is one stage of the story record. A conductor that starts again
reads the record and the sessions of the flow first, so no plan session starts twice. Only the
stage `plan` is here yet: a later stage ends the process and the record stays open. No chat worker
starts for the flow then, and the key `driver_steps` is off by default.

Rules:
- The plan session follows the rules of an epic story (`conductstory.plan_session`): its prompts
  go to `conductprompt` with the kind `PLAN`, a failed start and a lost session get one driver
  question. It runs in the flow repository with the task of the flow and the runner flags of `flow
  start`, and it has no `step`.
- A plan file that the flow started with (`flow start --plan`) gets the plan check only. `Plan
  again` puts its path into `superseded`, so the next pass plans from the task.
- `title` and `goal` of the plan go into the story record: the runner can move the plan file before
  the pull request text needs them.
- No runner gate: only an epic needs a new runner (`gate.require_epic`).

Layer: it imports `conductheal`, `conductprompt`, `conductrec`, `conductstory`, `decide`,
`flowdone`, `layout`, `simpleexplain`, `simplestory` and `timing`. Only `conductor` imports it.
"""
import functools
from pathlib import Path

from . import (
    conductheal, conductprompt, conductrec, conductstory, decide, flowdone, layout, simpleexplain,
    timing)
from .simplestory import given_plan, SIMPLE_ID

PLAN_FILE = 'plan-file'  # the driver question of a given plan file that the runner cannot use
ASKS = {PLAN_FILE: ([conductstory.STOP_FLOW, conductstory.PLAN_AGAIN],
                    'the driver never runs a plan that the runner cannot use; `Plan again` starts '
                    'a plan session from the task of the flow')}

note = conductprompt.note


def conduct(conductor, rec, info):
    """One pass over a SIMPLE flow: None to go on, else the result of the process."""
    flow = conductor.flow
    if flowdone.flow_finished(info):  # published and not closed: no stage can start again
        return conductor.result('quiet', reason='the flow is published')
    story = conductrec.story(rec, SIMPLE_ID)
    if SIMPLE_ID not in (rec.get('stories') or {}):
        story = conductrec.update_story(flow, SIMPLE_ID, stage='plan')
    conductor.leases.claim(story['stage'])  # each stage of a simple flow is one of `flows.STAGES`
    out = visit(conductor, story, rec, info)
    if out is not None:
        return out
    fresh = conductrec.read(flow) or {}
    return conductstory.end_pass(conductor, rec, fresh,
                                 conductrec.story(fresh, SIMPLE_ID)['stage'])


def visit(conductor, story, rec, info):
    """One step of the story; None, or the result of the process."""
    flow = conductor.flow
    if decide.flow_quiet(flow):
        return None
    conductprompt.catch_up(flow, rec, kind=conductprompt.PLAN)
    if story['ask']:
        return conductstory.wait_ask(conductor, SIMPLE_ID, story, (info.get('plan'),))
    if story['stage'] == 'plan':
        return plan(conductor, story, rec, info)
    return conductor.result('quiet', reason=f"the driver has no stage {story['stage']} for a "
                                            'simple flow yet')


# the plan ----------------------------------------------------------------------------------------

def plan(conductor, story, rec, info):
    """The plan of the flow: the file that it started with, or the file of its plan session."""
    given = given_plan(info, story)
    if given:
        return check(conductor, info, layout.repo_relative(info['repo'], given))
    return conductstory.plan_session(
        conductor, SIMPLE_ID, info['repo'], story, rec, info,
        functools.partial(start_plan, conductor, info),
        lambda session, st: check(conductor, info, conductheal.inside(
            info['repo'], st.get('plan_file')), session))


def start_plan(conductor, info):
    """Start the plan session from the task of the flow; its id, or None (a driver question)."""
    return conductstory.start_plan(conductor, SIMPLE_ID, info['repo'], info,
                                   desc=info.get('task') or '')


def check(conductor, info, rel, session=None):
    """The plan file rel (relative to the flow repository, or absolute) must pass `plan check`,
    else one driver question. session: the plan session that wrote it; None: the flow started
    with it."""
    flow, path = conductor.flow, Path(info['repo']) / rel if rel else None
    verdict = conductstory.plan_verdict(info['repo'], path)
    if verdict not in conductstory.USABLE:
        note(flow, 'the plan of the flow fails plan check', f'plan check: {verdict}')
        if session:
            return conductstory.ask(conductor, SIMPLE_ID, 'plan', session)
        return conductstory.ask(conductor, SIMPLE_ID, PLAN_FILE, asks=ASKS)
    title, goal = simpleexplain.head_of(path)
    conductrec.update_story(flow, SIMPLE_ID, plan_file=rel, title=title, goal=goal,
                            stage='decide' if implements_unasked() else 'explain')
    note(flow, f'the plan session {session} wrote the plan {rel}' if session
         else f'the flow started with the plan {rel}: no plan session', f'plan check: {verdict}')
    return None


def implements_unasked():
    """True with `[timeouts] decide = 0`: no explanation and no implement question. A value that
    nobody can read keeps the built-in time, so the question comes."""
    return timing.load_policy([])['decide']['timeout'] == 0
