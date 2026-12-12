"""The run command: a run here, a story run (--step, journal run-step) and a run in a new
worktree (--new-worktree, journal new-worktree).

The session launch comes from sessions, called through the module (sessions.start_session),
so one test patch reaches every caller. The conductor starts a story run with start_run and the
run of a simple flow with start_simple_run, in this process.
"""
import argparse
import contextlib
import io
import json
import os
from pathlib import Path

from . import common, guard, journal, sessions
from .backlog import mark_written, write_pending
from .common import die, emit, read_json, session_active, state_root
from .flows import FlowError, edit_flow, load_flow, set_step, step_id
from .gitlock import git_guard
from .place import (
    WORKTREE_STEPS, implementation_place, move_to_worktree, plan_branch, worktree_plan)
from .plancheck import check_plan
from .worktree import flow_baseline


def add_parser(sub):
    """Add `run` to the commands. start_simple_run parses with it too, so it has each default."""
    s = sub.add_parser('run')
    s.add_argument('--plan', required=True)
    s.add_argument('--max-restarts', type=int, default=5)
    s.add_argument('--force', action='store_true', help='run even when check-plan says redesign')
    s.add_argument('--flow', help='flow id shared by the sessions of one full run')
    s.add_argument('--new-worktree', action='store_true',
                   help='make a worktree in <parent>/workspaces/<repo>/<Summary> and run there')
    s.add_argument('--worktree-path', help='folder for the new worktree (implies --new-worktree)')
    s.add_argument('--branch', help='name of the run branch (passed to the runner as --branch)')
    s.add_argument('--step', help='a story of the flow\'s design: run in its worktree and '
                                  'record the session in flow.json (needs --flow)')
    s.set_defaults(fn=cmd_run)


def cmd_run(args):
    sessions.refuse_launch(args.flow)
    cli_args = list(args.cli_args)
    if getattr(args, 'branch', None) and not any(a == '--branch' or a.startswith('--branch=') for a in cli_args):
        cli_args += ['--branch', args.branch]  # the runner's flag: the run branch's name
    new_worktree = args.new_worktree or bool(args.worktree_path)
    if '--worktree' in cli_args:
        # the runner's own worktree lands inside .ralphex/worktrees/; make it beside the folder
        cli_args.remove('--worktree')
        new_worktree = True
    if new_worktree:
        run_in_new_worktree(args, cli_args)
        return
    plan, repo = run_checks(args, cli_args, need_plan=not (
        args.flow and getattr(args, 'step', None) is not None and open_session(args.flow, args.step)))
    story = story_run(args, repo)
    if story:
        emit(run_story(args, repo, plan, story, cli_args))
        return
    plan_checks(args, repo, plan)
    place_check(args, repo, plan, 'here')
    sessions.start_session('run', plan.as_posix(), cli_args, args.max_restarts, args.flow)


def start_run(flow, sid, plan, cli_args=(), max_restarts=5):
    """Start the run of story sid of flow with plan (`run --step`): the start result.

    Call it in the worktree of the story. It prints nothing; a refusal ends with `die`
    (SystemExit), which the caller catches. The checks come in the order of `run`: the
    refusal of the flow, the setup gate, the tools, the plan, the story. The run-step journal
    makes a second call start no second runner. The defaults are the ones of `run`."""
    args = argparse.Namespace(flow=flow, step=sid, plan=str(plan), force=False,
                              max_restarts=max_restarts)
    cli_args = list(cli_args)
    sessions.refuse_launch(flow)
    plan, repo = run_checks(args, cli_args, need_plan=not open_session(flow, sid))
    return run_story(args, repo, plan, story_run(args, repo), cli_args)


def start_simple_run(flow, plan, run_args=(), cli_args=()):
    """`AP run --plan <plan> --flow <flow> <run_args> -- <cli_args>` in this process, for the run of
    a simple flow: the start result.

    run_args: the argument tokens of `AP place` (`--new-worktree`, `--branch X`, `--worktree-path
    P`). Call it in the folder of the run, or in the flow repository for a new worktree. A refusal
    is a FlowError with its text. `run --new-worktree` changes the folder of the process to the new
    worktree; here the process gets its folder back, also after a refusal: the conductor reads the
    repository of the flow in its later passes. What the command printed goes to stdout."""
    out, here = io.StringIO(), os.getcwd()
    parser = argparse.ArgumentParser(prog='autopilot.py')
    add_parser(parser.add_subparsers(dest='cmd', required=True))
    try:
        with contextlib.redirect_stdout(out):
            args = parser.parse_args(['run', '--plan', str(plan), '--flow', flow, *run_args])
            args.cli_args = list(cli_args)
            cmd_run(args)
    except SystemExit:
        raise FlowError(last_json(out.getvalue()).get('error')
                        or 'the run command refused its arguments') from None
    finally:
        os.chdir(here)
        print(out.getvalue(), end='')
    return last_json(out.getvalue())


def last_json(output):
    """The object in the last line that a command printed, or {}."""
    lines = output.strip().splitlines()
    try:
        found = json.loads(lines[-1]) if lines else None
    except ValueError:
        found = None
    return found if isinstance(found, dict) else {}


def with_flags(cli_args, extra):
    """The runner flags cli_args with the flags of extra (`--name=value`): each flag of the same
    name goes first, also in the form `--name value`."""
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


def open_session(flow, sid):
    """True when the run-step journal of story sid is open with a session: its run may be done,
    and its plan archived already, so the plan file need not exist. Read only: ops_dir would
    make the folder of a flow that the setup gate refuses."""
    old = read_json(common.flow_dir(flow) / 'ops' / f'run-step-{step_id(sid)}.json')
    return isinstance(old, dict) and has_session(old)


def run_checks(args, cli_args, need_plan=True):
    """(plan, repo) of a run here or a story run, after the setup gate, the tools and the
    plan file (need_plan False: the file may be gone, since the run archived it)."""
    sessions.require_setup(args.flow, cli_args)
    sessions.require_tools(cli_args)
    plan = Path(args.plan)
    if need_plan and not plan.exists():
        die(f'plan file not found: {plan}')
    return plan, common.git_root() or '.'


def plan_checks(args, repo, plan):
    """Stop before any change when the runner cannot use the plan or Git ignores it."""
    verdict = check_plan(plan)
    if verdict['verdict'] == 'redesign' and not args.force:
        die('the runner cannot use this plan: ' + '; '.join(verdict['problems']) +
            '. Redesign it with the autopilot-plan skill (--redesign), or pass --force')
    if common.run_quiet(['git', 'check-ignore', '-q', '--', str(plan.resolve())], cwd=repo)[0] == 0:
        # a setup error in the repository: the run commits its plan, git refuses an ignored one
        die(f'git ignores the plan {plan}: remove its folder from .gitignore. The run commits '
            'the plan and archives it to completed/ at the end')


def place_check(args, repo, plan, wanted):
    """Stop when the run cannot work in the wanted place (worktree or here)."""
    place = implementation_place(repo, plan=plan)
    choice = next(o for o in place['options'] if o['option'] == wanted)
    if not choice['usable'] and not args.force:
        die(f"cannot run in {choice['text']}: {choice['reason']}. "
            + (f"Recommended: {place['recommended']} ({place['why']})" if place['recommended']
               else 'Fix it first') + '; see the place command')


RUN_STEP_STEPS = ('reserve', 'launch', 'mark-running')


def run_story(args, repo, plan, story, cli_args):
    """run --step as one journaled operation (journal kind run-step, key the story id); its
    start result, with no output.

    The journal is run-step-<sid>.json in the flow's ops/ folder; its lock is held from the
    first lookup until mark-running is marked, and story_launch takes git_lock inside it for
    the launch. reserve stores the session id, launch starts that session once
    (launch_reserved) and mark-running records the story as running with it, once. A rerun
    after the journal is gone reports the active session of this operation (op_id in its
    session.json) and starts no second runner. A journal with no session (has_session) started
    nothing: another plan or other runner flags replace it.
    """
    flow, sid = args.flow, story['step']
    target = Path(os.path.relpath(plan.resolve(), repo)).as_posix() if plan.is_absolute() \
        else plan.as_posix()
    params = {'plan': target}
    folder = journal.ops_dir(flow=flow)

    def resumable(old):
        return has_session(old.record) or old.data.get('cli_args') == cli_args

    def replace(old):
        if has_session(old.record):
            raise journal.PendingOperation(old.path, old.record)

    try:
        with journal.op_lock(folder, 'run-step', sid):
            path = folder / f'run-step-{sid}.json'
            fresh = not path.exists()
            if fresh:
                started = op_session(journal.op_id('run-step', sid, params), active_only=True,
                                     flow=flow)
                if started:
                    return dict(started, step=sid, resumed=True)
            old = read_json(path)
            if fresh or isinstance(old, dict) and old.get('params') != params \
                    and not has_session(old):
                plan_checks(args, repo, plan)
                place_check(args, repo, plan, 'here')
            j = journal.begin(folder, 'run-step', sid, params=params, steps=RUN_STEP_STEPS,
                              data={'cli_args': cli_args}, resume=resumable, reconcile=replace)
            run = j.step('reserve', lambda: {'session': sessions.new_session_id('run')})['session']
            extra = {'step': sid, 'design': story['design'], 'op_id': j.op_id}
            try:
                result = j.step('launch', lambda: sessions.launch_reserved(
                    run, 'run', target, j.data['cli_args'], args.max_restarts, flow, extra),
                    check=lambda: sessions.launched(run))
            except SystemExit:  # the launch was refused
                if not (state_root() / 'sessions' / run / 'session.json').is_file():
                    j.finish()  # it made no session: a run of another plan is not blocked
                raise

            def mark_running():
                try:
                    set_step(flow, sid, 'running', plan=target, session=resumed_run(run))
                except (FlowError, common.LockTimeout) as exc:
                    die(f'the run {run} started, but story {sid} is not marked running: {exc}')
                return {'state': 'running'}

            j.step('mark-running', mark_running, check=lambda: story_running(flow, sid, run))
            resumed = j.resumed
            j.finish()
    except journal.JournalError as exc:
        die(str(exc))
    except common.LockTimeout as exc:
        die(str(exc))
    return dict(result, step=sid, **({'resumed': True} if resumed else {}))


def has_session(record):
    """True when a run-step journal record has a session to continue: its launch is marked, or
    the reserved id has a session.json (a supervisor of it may run or still start)."""
    done = record.get('done') or {}
    run = ((done.get('reserve') or {}).get('data') or {}).get('session')
    return 'launch' in done or bool(run) and (
        state_root() / 'sessions' / run / 'session.json').exists()


def resumed_run(run):
    """The session value of mark-running for set_step, which calls it with the step inside the
    flow lock: a session that resumed the run (`AP resume` points the story to it, also while
    the story is still `planning`) stays; else the run itself. The read and the write share one
    lock, so a resume that saves its session in between is never overwritten."""
    def pick(step):
        now = step.get('session')
        return now if now and now != run and now in guard.chain(run, guard.session_metas()) \
            else run
    return pick


def story_running(flow, sid, run):
    """The check of mark-running: the story is running with the reserved session already, so
    set_step (which adds a history line each time) is not called again. A session that resumed
    the run (`AP resume` points the story to it) counts too: the mark never goes back to run."""
    step = ((load_flow(flow) or {}).get('steps') or {}).get(sid) or {}
    if step.get('state') == 'running' and (step.get('session') == run or step.get('session')
                                           in guard.chain(run, guard.session_metas())):
        return {'state': 'running'}
    return None


NEW_WORKTREE_STEPS = (*WORKTREE_STEPS, 'reserve', 'launch')


def run_in_new_worktree(args, cli_args):
    """run --new-worktree as one journaled operation (journal kind new-worktree).

    The journal is new-worktree-<hash of repo and plan>.json in the flow's ops/ folder, else
    in <state>/ops/; its lock is held from the first lookup to the end. A kill at any point
    leaves it, and the same command continues at the first open step, also when the restore
    step has taken the plan out of this checkout: the plan then comes from the worktree. A
    rerun after the journal is gone finds the session by the op_id in its worktree record.
    """
    repo = common.git_root()
    if not repo:
        die('not inside a git repository')
    if getattr(args, 'step', None) is not None:
        story = story_run(args, repo)
        die(f"story {story['step']} runs in its own worktree ({story['worktree']}): drop "
            '--new-worktree, --worktree-path and the runner flag --worktree')
    plan = Path(args.plan)
    try:
        plan_rel = plan.resolve().relative_to(Path(repo).resolve()).as_posix()
    except ValueError:
        die(f'the plan {plan} is not inside the repository {repo}')
    branch = plan_branch({'argv': ['ralphex', *cli_args], 'target': str(plan)})
    params = {'repo': repo, 'plan': plan_rel, 'branch': branch,
              'path': os.path.abspath(args.worktree_path) if args.worktree_path else None}
    key = journal.digest(repo, plan_rel)
    folder = journal.ops_dir(flow=args.flow)
    try:
        with journal.op_lock(folder, 'new-worktree', key):
            path = folder / f'new-worktree-{key}.json'
            old = read_json(path)
            if not (isinstance(old, dict) and old.get('params') == params):
                if isinstance(old, dict) and old.get('done'):
                    was = old.get('params') or {}
                    die(f"{path} holds an unfinished run of this plan (branch {was.get('branch')}"
                        f", worktree path {was.get('path') or 'default'}): run that command "
                        'again to finish it first')
                started = op_session(journal.op_id('new-worktree', key, params),
                                     active_only=plan.exists())
                if started:
                    emit(dict(started, resumed=True))
                    return
                if not plan.exists():
                    die(f'plan file not found: {plan}')
                sessions.require_setup(args.flow, cli_args)  # only here: a new operation
                plan_checks(args, repo, plan)
                place_check(args, repo, plan, 'worktree')
            sessions.require_tools(cli_args)  # before the first change, also of a continued journal
            try:
                # the PATH mark is decided here, in the source checkout, and a rerun keeps it
                j = journal.begin(folder, 'new-worktree', key, params=params,
                                  steps=NEW_WORKTREE_STEPS,
                                  data={'cli_args': cli_args,
                                        'path_rule': sessions.path_mark(args.flow, repo)})
            except journal.JournalError as exc:
                die(str(exc))
            if 'target' not in j.data:
                j.store(**worktree_plan(repo, plan, branch, params['path'],
                                        flow_baseline(args.flow)))
            moved = move_to_worktree(
                j.step, repo, branch, j.data, git_guard(args.flow),
                extra=(lambda target: write_pending(args.flow, target)) if args.flow else None)
            record_run(args.flow, moved)
            wt = dict(moved, op_id=j.op_id)
            os.chdir(wt['path'])
            sid = j.step('reserve', lambda: {'session': sessions.new_session_id('run')})['session']
            result = j.step('launch', lambda: sessions.launch_reserved(
                sid, 'run', j.data['plan_rel'], j.data.get('cli_args', cli_args),
                args.max_restarts, args.flow,
                {'source_repo': repo, 'worktree': wt,
                 'path_rule': j.data.get('path_rule') is True}),
                check=lambda: sessions.launched(sid))
            resumed = j.resumed
            j.finish()
    except (common.LockTimeout, journal.JournalError, FlowError) as exc:  # OrphanRunning too
        die(str(exc))
    emit(dict(result, resumed=True) if resumed else result)


def record_run(flow, wt):
    """Record the run worktree in flow.json (`run`) and the pending backlog items that its
    commit holds. A flow without flow.json records nothing. Safe to run again."""
    if load_flow(flow) is None:
        return
    with edit_flow(flow) as info:
        info['run'] = {'path': wt['path'], 'branch': wt['branch'], 'base': wt['base']}
    mark_written(flow, wt['pending'], wt['path'], wt['branch'])


def op_session(op_id, active_only, flow=None):
    """The start result of the session that the operation op_id started, for a rerun after its
    journal is gone: the op_id of run --step in session.json, of run --new-worktree in its
    worktree record. With active_only only while that session is active (a new run of an
    ended one starts a session); run --new-worktree finds an ended one when the plan has left
    this checkout (the run moved it). flow: only a session of that flow counts (the id of a
    story run holds no flow: two flows with the same story id and plan path share it)."""
    root = state_root() / 'sessions'
    for d in sorted(root.iterdir(), reverse=True) if root.is_dir() else ():
        meta = read_json(d / 'session.json')
        if not isinstance(meta, dict) or op_id not in (
                meta.get('op_id'), (meta.get('worktree') or {}).get('op_id')):
            continue
        if flow and meta.get('flow') != flow:
            continue
        st = read_json(d / 'state.json', {}) or {}
        if active_only and not session_active(st):
            return None
        return sessions.session_result(d, meta, st)
    return None


def story_run(args, repo):
    """{step, design, worktree} of `run --step`, checked: its flow, its worktree, its state."""
    if getattr(args, 'step', None) is None:
        return None
    if not args.flow:
        die('--step needs --flow: the story belongs to the design of a flow')
    sid = step_id(args.step)
    info = load_flow(args.flow)
    if info is None:
        die(f'flow {args.flow} has no flow.json: start it with flow start')
    step = (info.get('steps') or {}).get(sid)
    if step is None:
        die(f'flow {args.flow} has no story {sid}')
    if not step.get('worktree'):
        die(f'story {sid} has no worktree yet: run design worktree {sid} --flow {args.flow}')
    if Path(step['worktree']).resolve() != Path(repo).resolve():
        die(f"run story {sid} from its worktree: {step['worktree']}")
    state = step.get('state') or 'queued'
    if state not in ('planning', 'running'):
        die(f'story {sid} is {state}: a run starts from planning (design worktree) or '
            'continues a running story')
    return {'step': sid, 'design': (info.get('design') or {}).get('path'),
            'worktree': step['worktree']}
