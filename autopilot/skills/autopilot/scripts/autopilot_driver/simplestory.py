"""The virtual story of a SIMPLE flow (Story 15): one story, no epic.

With `driver_steps = on` the conductor (`AP flow conduct`) runs a SIMPLE flow too. It keeps the
flow as one story with the fixed id `SIMPLE_ID` in the `stories` of `conductor.json`. The `steps`
of `flow.json` stay empty: a path that reads them handles this id.

The helpers below give such a path one answer for a story of an epic and for the virtual story:

    story_ids     the ids of the stories of a flow: of its `steps`, or the one virtual id
    step_of       the step of the story: the one of `steps`, or the step-like `view` of the flow
    worktree_of   the folder of the story: its worktree, or for the virtual story the worktree of
                  the run, else the flow repository
    of_story      a session.json is of the story: the same `step`, or no step for the virtual one
    story_of      the story id of a session.json, the other way round
    plan_path     the plan file of the virtual story now:

        run worktree: the plan ─► its completed/ ─► flow repository: the plan ─► its completed/

Note: the runner archives the plan to `completed/` at the end of a run. A run in a new worktree
takes a new plan out of the repository, but a committed plan stays there with no tick. So the
archived copy of the run comes before the file of the repository.

`name_of` and `ask_text` give the words of such a path: they name the flow, never "story simple".

`has_work` is the rule of the conductor record (`conductrec`) for a flow that can have work:

    complex    active, and not finished (`flowdone.flow_finished`)
    simple     active, also with a `publish` in flow.json. `flow_finished` is true then, but a kill
               between that record and the close of the flow leaves the state `active`. So the
               watchdog still restarts the conductor, which closes the flow

Layer: it imports only `common`, `flows`, `layout`, `timing` and `uncommitted`. `conductrec`,
`conductor`, `flowcmd`, `decide`, `decidecheck`, `decidebrief`, `changes`, `changeapply`,
`changerun`, `changeresume`, `conductprompt`, `conductfail`, `conductheal`, `conductstory`,
`conductsimple`, `simpledecide` and `simpleexplain` import it, so it imports none of them. It reads
the conductor record as saved for the same reason.
"""
from pathlib import Path

from . import common, flows, layout, timing
from .uncommitted import with_other_date

SIMPLE_ID = 'simple'  # the story id of a SIMPLE flow in conductor.json
RECORD = 'conductor.json'  # the conductor record in the flow folder; `conductrec` writes it
COMPLETED = 'completed'  # the folder next to a plan: the runner archives the plan of a run there
# what the driver runs in a flow of each kind: the reason in a note of the flow log
DRIVER_RUNS = {
    'simple': 'driver_steps = on: the driver runs the plan, the run and the publish of the simple '
              'flow',
    'complex': 'driver_steps = on: the driver runs the design stage and the stories of the complex '
               'flow'}
# why: the driver question of a SIMPLE flow (`ask_text`); `conductstory.ASKS` and
# `conductsimple.ASKS` have the options of each why
ASK_TEXTS = {
    'plan-start': 'The conductor could not start the plan session of flow {flow}. Stop the flow, '
                  'or try again?',
    'plan': 'The plan session {session} of flow {flow} ended with no plan that the runner can '
            'use. Stop the flow, or plan again?',
    'plan-file': 'The runner cannot use the plan file that flow {flow} started with. Stop the '
                 'flow, or plan again?',
    'plan-revise': 'The runner cannot use the revised plan of flow {flow}. Stop the flow, or plan '
                   'again?',
    'no-place': 'No place can hold the run of flow {flow} now. Stop the flow, or try again?',
    'run-start': 'The conductor could not start the run of flow {flow}. Stop the flow, or try '
                 'again?',
    'run-failed': 'The run {session} of flow {flow} failed, and no decision start is left for it. '
                  'Stop the flow, or try again?',
    'run-budget': 'The run {session} of flow {flow} failed, and the flow has no decision start '
                  'left. Resume it with AP resume {session}, or stop the flow?',
    'run-stopped': 'The run {session} of flow {flow} was stopped. Resume it with AP resume '
                   '{session}, or stop the flow?',
    'publish': 'The conductor could not publish the run {session} of flow {flow}. Stop the flow, '
               'or try again?',
}


def is_simple(info):
    """True for the flow.json of a SIMPLE flow."""
    return isinstance(info, dict) and info.get('kind') == 'simple'


def has_work(info, finished):
    """True when the flow of this flow.json can have work for a conductor.

    finished: `flowdone.flow_finished` of the flow. It counts only for a complex flow (see above).
    """
    if not isinstance(info, dict) or info.get('kind') not in flows.KINDS \
            or info.get('state') in flows.QUIET_STATES:
        return False
    return is_simple(info) or not finished


def idle_reason(info):
    """Why a flow needs no conductor by its kind, its state or the key, or None. It reads the key
    of the current folder: the conductor is in the repository of the flow then."""
    if info is None:
        return 'unknown flow'
    if info.get('kind') not in flows.KINDS:
        return f"the flow is {info.get('kind')}, not {' or '.join(flows.KINDS)}"
    if info.get('state') in flows.QUIET_STATES:
        return f"the flow is {info['state']}"
    return None if timing.driver_steps() else 'driver_steps is off'


# the words of the virtual story ----------------------------------------------------------------

def name_of(sid):
    """The story sid in a text for the user: `story 3`, or `the flow` for the virtual story."""
    return 'the flow' if sid == SIMPLE_ID else f'story {sid}'


def ask_text(why, flow, session=None):
    """The fixed text of the driver question `why` of a SIMPLE flow: ids only, no repository
    text."""
    return ASK_TEXTS[why].format(flow=flow, session=session)


# the virtual story in the place of a step ------------------------------------------------------

def is_virtual(info, sid):
    """True when sid names the virtual story of this flow.json. The id of an epic story is a
    number, so no story of an epic has this id."""
    return is_simple(info) and str(sid) == SIMPLE_ID


def of_story(meta, sid):
    """True when the session of this session.json is of story sid: it has the `step` of the story.
    A session of a SIMPLE flow has no step."""
    step = meta.get('step')
    return step is None if str(sid) == SIMPLE_ID else str(step) == str(sid)


def story_of(info, meta):
    """The id of the story of the session of this session.json, or None: a session with no step in
    a flow that is not simple."""
    step = meta.get('step')
    return str(step) if step is not None else SIMPLE_ID if is_simple(info) else None


def story_ids(info):
    """The ids of the stories of this flow.json, in order."""
    return [SIMPLE_ID] if is_simple(info) else list((info or {}).get('steps') or {})


def step_of(info, sid):
    """The step of story sid of this flow.json: `view` for the virtual story; {} for an unknown
    story."""
    if is_virtual(info, sid):
        return view(info)
    return ((info or {}).get('steps') or {}).get(str(sid)) or {}


def worktree_of(info, sid):
    """The folder of story sid, or None: the worktree of its step. The virtual story has the
    worktree of its run, else the flow repository."""
    if is_virtual(info, sid):
        return run_folder(info) or info.get('repo')
    return step_of(info, sid).get('worktree')


def view(info):
    """The virtual story in the form of a step of `flow.json`, from flow.json and its story record:

        title      the title of its plan, from the story record
        state      queued (no story record yet) | planning | running (a run session is recorded) |
                   done (the flow is done)
        worktree   `worktree_of`
        plan       the absolute path of the plan file now (`plan_path`), or None
        session    the run session, or None
        pr         the pull request of the publish, or None
    """
    story, published, plan = saved_story(info), info.get('publish') or {}, plan_path(info)
    session = story.get('run_session') or published.get('session')
    state = 'running' if session else 'planning' if story else 'queued'
    return {'title': story.get('title'),
            'state': 'done' if info.get('state') == flows.DONE else state,
            'worktree': worktree_of(info, SIMPLE_ID), 'plan': str(plan) if plan else None,
            'session': session, 'pr': published.get('pr')}


def saved_story(info):
    """The story record of the virtual story in conductor.json as saved, with no default field; {}
    when there is none."""
    flow = info.get('flow')
    rec = common.read_json(common.flow_dir(flow) / RECORD) if flow else None
    stories = rec.get('stories') if isinstance(rec, dict) else None
    story = stories.get(SIMPLE_ID) if isinstance(stories, dict) else None
    return story if isinstance(story, dict) else {}


def given_plan(info, story=None):
    """The plan file that the flow started with (`flow start --plan`), or None: there is none, or
    `Plan again` replaced it (the `superseded` of the story record has its path then)."""
    plan = info.get('plan')
    story = saved_story(info) if story is None else story
    return plan if plan and plan not in (story.get('superseded') or ()) else None


def run_folder(info):
    """The worktree that the run of the flow made (`run` in flow.json), or None: a run in the
    repository makes none, and a cleanup removes it."""
    path = (info.get('run') or {}).get('path')
    return path if path and Path(path).is_dir() else None


def plan_path(info):
    """The plan file of a SIMPLE flow where it is now, or None (the order is at the top).

    The name is the `plan_file` of the story record, else the file that the flow started with
    (`given_plan`). In each place the file can have the other date form, as a model can
    rename it. A link out of the folder never counts. A given plan outside the repository stays
    where it is: no run moves it to a worktree.
    """
    story = saved_story(info)
    name = layout.repo_relative(info.get('repo') or '.',
                                story.get('plan_file') or given_plan(info, story))
    if not name:
        return None
    rel, folders = Path(name), (run_folder(info), info.get('repo'))
    if rel.is_absolute():
        rel, folders = Path(rel.name), (rel.parent,)
    for folder in filter(None, folders):
        for place in (rel, rel.parent / COMPLETED / rel.name):
            for path in with_other_date(Path(folder) / place):
                if _is_file_of(folder, path):
                    return path
    return None


def _is_file_of(folder, path):
    """True when path is a file in folder, also after each link of it is followed."""
    try:
        full = path.resolve(strict=True)
        full.relative_to(Path(folder).resolve())
    except (OSError, ValueError, RuntimeError):  # RuntimeError: a link loop (Python 3.9 to 3.12)
        return False
    return full.is_file()
