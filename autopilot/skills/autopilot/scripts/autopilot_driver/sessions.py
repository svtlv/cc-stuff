"""Sessions: discovery (list), shims, tool checks and the plan, plan-review and run commands."""
import contextlib
import hashlib
import os
import secrets
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import common, journal
from .common import (
    detach_kwargs, die, emit, find_cli, log_decision, now, read_json, ROUTER, SCRIPT,
    session_active, state_root, write_json)
from .ini import cli_config_paths, merged
from .timing import load_policy
from .capabilities import (
    codex_fallback_args, codex_fallback_blocker, review_capability, runner_has_plan_review)
from .worktree import dirty_snapshot, flow_baseline
from .place import (
    WORKTREE_STEPS, implementation_place, move_to_worktree, plan_branch, worktree_plan)
from .wake import host_session_id, own_tab
from .plancheck import check_plan
from .layout import context_block, detect_layout
from .flows import (
    FlowError, launch_problem, load_flow, queue_prompts, session_owner, set_step,
    step_description, step_id)
from .gitlock import git_lock, story_launch


def in_repo(meta, repo):
    """A session belongs to its folder and, for a run in a new worktree, to the source checkout."""
    return repo in (meta.get('repo'), meta.get('source_repo'))


def list_sessions(repo=None, all_repos=False):
    root = state_root() / 'sessions'
    out = []
    if not root.exists():
        return out
    for d in sorted(root.iterdir(), reverse=True):
        meta = read_json(d / 'session.json')
        if not meta or (not all_repos and repo and not in_repo(meta, repo)):
            continue
        st = read_json(d / 'state.json', {})
        out.append({'session': d.name, 'kind': meta['kind'], 'target': meta.get('target'),
                    'status': st.get('status'), 'alive': session_active(st),
                    'created': meta.get('created_iso')})
    return out


def cmd_list(args):
    emit({'sessions': list_sessions(common.git_root(), args.all)[:20]})


def write_shims(sdir):
    bindir = common.make_dirs(sdir / 'bin')
    py, me = sys.executable, str(SCRIPT)
    for name in ('fzf', 'autopilot-editor'):
        if common.WINDOWS:
            common.write_text_atomic(bindir / f'{name}.cmd',
                                     f'@echo off\r\n@"{py}" -X utf8 "{me}" _shim {name} %*\r\n'
                                     'exit /b %ERRORLEVEL%\r\n')
        else:
            path = bindir / name
            common.write_text_atomic(path, f'#!/bin/sh\nexec "{py}" "{me}" _shim {name} "$@"\n')
            path.chmod(0o755)
    return bindir


def require_tools():
    """Stop before anything starts when the runner or the router is missing."""
    cli = find_cli()
    missing = [] if cli else ['ralphex.windows']
    # AUTOPILOT_NO_ROUTER=1 skips the router check (tests with a fake runner)
    if not shutil.which(ROUTER) and not os.environ.get('AUTOPILOT_NO_ROUTER'):
        missing.append(ROUTER)
    if missing:
        die(f"not installed: {', '.join(missing)}; run the autopilot-setup skill first")
    return cli


# how long a launch of a flow session may hold the flow lock until its supervisor registers
REGISTER_WAIT_S = 60


def launch_lock(flow):
    """The flow lock of a flow with flow.json (else nothing), for the launch of one runner.

    flow stop changes the state under this lock: so it either sees the registered session,
    or the launch sees the stop and starts nothing.
    """
    if load_flow(flow) is None:
        return contextlib.nullcontext()
    return common.file_lock(common.flow_dir(flow) / 'flow.lock')


def launch_supervisor(sdir, repo, flow):
    """Start the supervisor of sdir and wait until it has recorded its pid in state.json.

    A supervisor that exits before it did so fails the launch. A flow session is checked
    again and registered under the flow lock; one that does not register in time is killed,
    because flow stop could not see it.
    """
    guarded = load_flow(flow) is not None
    with launch_lock(flow):
        problem = launch_problem(flow)
        if problem:
            moved = (read_json(sdir / 'session.json', {}).get('worktree') or {})
            shutil.rmtree(sdir, ignore_errors=True)  # nothing started: no session to report
            die(problem + (f"; the files of this run are in {moved['path']}"
                           if moved.get('moved') else ''))
        with open(sdir / 'supervisor.log', 'ab') as log:  # the supervisor keeps its own handle
            proc = subprocess.Popen([sys.executable, str(SCRIPT), '_supervise', str(sdir)],
                                    cwd=repo, stdin=subprocess.DEVNULL, stdout=log,
                                    stderr=subprocess.STDOUT, **detach_kwargs())
        deadline = time.monotonic() + (REGISTER_WAIT_S if guarded else 5)
        while read_json(sdir / 'state.json', {}).get('status') == 'starting':
            if proc.poll() is not None or time.monotonic() >= deadline:
                break
            time.sleep(0.1)
        exited = proc.poll() is not None  # before the read: its last write is then visible
        state = read_json(sdir / 'state.json', {})
        if state.get('status') == 'starting' and (exited or guarded):
            if exited:
                problem = 'the supervisor exited before it started the runner'
            else:
                common.kill_tree(proc.pid, graceful=False)
                problem = f'the supervisor did not start in {REGISTER_WAIT_S}s and was stopped'
            problem += f"; see {sdir / 'supervisor.log'}"
            write_json(sdir / 'state.json', dict(state, status='failed', last_error=problem))
            die(problem)
    return proc


def start_session(kind, target, cli_args, max_restarts, flow=None, extra=None, prompt=None,
                  report=True, sid=None):
    """Start a supervised runner session; prompt replaces target in the runner argv only.

    Returns the start result; report=False leaves the output to the caller. Every runner
    launch comes here, so a flow in triage or a stopped flow is refused here. A story run
    waits for a running design merge of its flow, and a merged story is refused. sid: the
    session id that a journal reserved (launch_reserved).
    """
    refuse_launch(flow)
    step = (extra or {}).get('step') if kind == 'run' else None
    try:
        with story_launch(flow, step):
            result = launch_session(kind, target, cli_args, max_restarts, flow, extra, prompt,
                                    sid)
    except (FlowError, common.LockTimeout) as exc:
        die(str(exc))
    if report:
        emit(result)
    return result


def new_session_id(kind):
    return f"{time.strftime('%Y%m%d-%H%M%S')}-{kind}-{secrets.token_hex(2)}"


def launch_reserved(sid, kind, target, cli_args, max_restarts, flow=None, extra=None,
                    prompt=None):
    """Start the session that a journal reserved as sid, once (no output).

    A journal step stores sid before the launch, so a rerun after a kill starts no second
    runner: launched(sid) finds a registered supervisor, and a session.json with no registered
    supervisor (an incomplete launch) gets only its supervisor.
    """
    return start_session(kind, target, cli_args, max_restarts, flow, extra, prompt=prompt,
                         report=False, sid=sid)


def launched(sid):
    """The start result of session sid when its supervisor registered (its pid in state.json),
    else None. The check of a journal launch step: another session, also an older run of the
    same plan, never counts."""
    sdir = state_root() / 'sessions' / sid
    meta = read_json(sdir / 'session.json')
    st = read_json(sdir / 'state.json', {}) or {}
    return session_result(sdir, meta, st) if meta and st.get('pid') else None


def session_result(sdir, meta, st):
    """The start result of a session, from its session.json and state.json."""
    return {'session': Path(sdir).name, 'flow': meta['flow'], 'state_dir': str(sdir),
            'supervisor_pid': st.get('pid'), 'command': ' '.join(meta['argv']),
            'executor': meta.get('executor'),
            'executor_fallback_reason': meta.get('executor_fallback_reason'),
            **({'plan_review': meta.get('plan_review')} if meta.get('kind') == 'plan' else {})}


def finish_launch(sdir, meta, flow):
    """A reserved session with session.json and no registered supervisor: a launch that a kill
    stopped. Start only its supervisor; never make a second session."""
    st = read_json(sdir / 'state.json', {}) or {}
    if not st.get('pid'):
        st = {k: v for k, v in st.items() if k != 'last_error'}
        st.update(status='starting', seq=st.get('seq') or 0, events=st.get('events') or [])
        write_json(sdir / 'state.json', st)
        st = {'pid': launch_supervisor(sdir, meta['repo'], flow).pid}
    return session_result(sdir, meta, st)


def launch_session(kind, target, cli_args, max_restarts, flow, extra, prompt, sid=None):
    """The checks, the session folder and the supervisor of start_session.

    session.json is the last file of the folder, written before the supervisor starts: a
    folder without it is a launch that a kill stopped early, and nothing reads it.
    """
    cli = require_tools()
    repo = common.git_root()
    if not repo:
        die('not inside a git repository')
    if Path.cwd().resolve() != Path(repo):
        die(f'run from the repository root: {repo}')
    if sid:
        sdir = state_root() / 'sessions' / sid
        meta = read_json(sdir / 'session.json')
        if meta:
            return finish_launch(sdir, meta, flow)
    for s in list_sessions(repo):
        if s['alive'] and s['kind'] == kind and s['target'] == target:
            die(f"session already active for this target: {s['session']}")
    effective = merged(cli_config_paths(repo)).get('', {})
    executor = 'codex' if '--codex' in cli_args else (effective.get('executor') or 'claude')
    capabilities = review_capability(repo, dict(effective, executor=executor))
    execution = capabilities['execution']
    executor_note = None
    if not execution['usable']:
        if not execution['fallback']:
            die(f"{execution['reason']}; run autopilot-setup or log in before starting")
        blocker = codex_fallback_blocker(repo, effective, cli_args)
        if blocker:
            die(f"{execution['reason']}; {blocker}")
        cli_args = codex_fallback_args(cli_args)
        executor, executor_note = 'codex', execution['reason']
    stamp = time.strftime('%Y%m%d-%H%M%S')
    reserved, sid = bool(sid), sid or new_session_id(kind)
    sdir = state_root() / 'sessions' / sid
    if reserved and sdir.exists():  # the half-made folder of a killed launch: no session.json
        shutil.rmtree(sdir)
    common.make_dirs(sdir / 'inbox')
    write_shims(sdir)
    review_only = (extra or {}).get('mode') == 'review'
    review_native = runner_has_plan_review(cli) if kind == 'plan' else None
    if review_only and review_native is False:
        die(f"{Path(cli).name} has no --plan-review (it needs v1.7.0-windows.4 or newer): "
            'upgrade it with autopilot-setup')
    argv = [cli, '--no-color']
    if kind == 'plan':
        argv += ['--plan-review', target] if review_only else ['--plan', prompt or target]
    else:
        argv += [target]
    added = []
    if not any(a == '--wait' or a.startswith('--wait=') for a in cli_args) \
            and not effective.get('wait_on_limit'):
        # without it the runner exits on a limit and the whole run restarts;
        # with it the runner retries the same step in place
        added = [f"--wait={int(os.environ.get('AUTOPILOT_LIMIT_WAIT', 900))}s"]
    review_note = None
    if kind == 'run' and executor == 'claude' and \
            not any(a.startswith('--external-review-tool') for a in cli_args):
        code_review = capabilities['code_review']
        if code_review['tool'] == 'codex' and not code_review['usable']:
            added.append('--external-review-tool=none')
            review_note = code_review['reason']
    argv += added + cli_args
    _, start_branch = common.run_quiet(['git', 'branch', '--show-current'], cwd=repo)
    # the files that had changes before this flow: a move to a new worktree leaves them here
    baseline = None if flow else dirty_snapshot(repo)
    # a session of a flow with flow.json belongs to the flow's owner chat and tab (the
    # orchestrator), not to the worker that starts it
    owner, tab = session_owner(flow)
    # a worker session: its prompts wait for the flow's question queue, with no timer of their own
    queued = queue_prompts(flow)
    write_json(sdir / 'state.json', {'status': 'starting', 'seq': 0, 'events': [],
                                     **({'plan_file': target} if review_only else {})})
    if kind == 'plan' and review_native is False:
        log_decision(sdir, kind='note', by='autopilot',
                     text='the runner has no plan review: the plan gets no review by another model',
                     reason=f'{Path(cli).name} is older than v1.7.0-windows.4; upgrade it with '
                            'autopilot-setup')
    if executor_note:
        log_decision(sdir, kind='decision', by='autopilot',
                     text='switched this session to the Codex executor; phase models reset to routing',
                     reason=executor_note)
    for flag in added:
        if flag.startswith('--wait'):
            log_decision(sdir, kind='decision', by='autopilot', text=f'added {flag}',
                         reason='wait_on_limit is not set: let the runner wait on rate limits '
                                'and retry the same step instead of exiting')
        else:
            log_decision(sdir, kind='decision', by='autopilot',
                         text='skipped the external code review for this run',
                         reason=review_note)
    wt = (extra or {}).get('worktree') or {}
    if wt.get('moved'):
        names = ', '.join(wt['moved'][:8]) + (f" (+{len(wt['moved']) - 8} more)"
                                              if len(wt['moved']) > 8 else '')
        log_decision(sdir, kind='decision', by='autopilot',
                     text=f"moved {len(wt['moved'])} file(s) changed during the flow to "
                          f"{wt['path']}: {names}",
                     reason='the run works in a new worktree; the source checkout got these '
                            'files back as committed'
                            + (f"; restore problems: {'; '.join(wt['restore_problems'])}"
                               if wt.get('restore_problems') else ''))
    if wt.get('kept_here'):
        log_decision(sdir, kind='decision', by='autopilot',
                     text=f"copied but kept in the source checkout: {', '.join(wt['kept_here'][:8])}",
                     reason='these files had changes before the flow started; only a copy moved')
    # the last file of the folder: from here a rerun of a journal only starts the supervisor
    write_json(sdir / 'session.json', {
        'start_branch': start_branch or None,
        'kind': kind, 'target': target, 'repo': repo, 'argv': argv, 'cli_args': list(cli_args),
        'owner': owner or host_session_id(), 'tab': tab or own_tab(),
        'max_restarts': max_restarts, 'created': now(),
        'flow': flow or f'flow-{stamp}-{secrets.token_hex(2)}', 'executor': executor,
        'policy': load_policy(),
        'created_iso': time.strftime('%Y-%m-%dT%H:%M:%S'),
        'repo_hash': hashlib.sha1(repo.encode()).hexdigest()[:8], 'plan_review': review_native,
        **({'executor_fallback_reason': executor_note} if executor_note else {}),
        **({'baseline': baseline} if baseline is not None else {}),
        **({'queue_prompts': True} if queued else {}), **(extra or {})})
    proc = launch_supervisor(sdir, repo, flow)
    return session_result(sdir, read_json(sdir / 'session.json'), {'pid': proc.pid})


def refuse_launch(flow):
    """End the command when the flow starts no runner now (pending or stopping/stopped)."""
    problem = launch_problem(flow)
    if problem:
        die(problem)


def plan_prompt(desc, repo, no_context=False):
    """(runner description, session extra): desc plus the context block, unless switched off."""
    if no_context or not repo:
        return desc, {'context': None}
    layout = detect_layout(repo)
    return f'{desc.rstrip()} {context_block(layout)}', {
        'context': {'files': layout['context_files'],
                    'backlog': layout['folders']['backlog']['path']}}


def cmd_plan(args):
    desc, step_extra = args.desc, {}
    refuse_launch(args.flow)
    repo = common.git_root()
    if getattr(args, 'step', None) is not None:
        if not args.flow:
            die('--step needs --flow: the step belongs to the design of a flow')
        try:
            brief, step_extra = step_description(args.flow, args.step, repo)
        except FlowError as exc:
            die(str(exc))
        desc = desc or brief
    if not desc:
        die('plan needs --desc, or --flow and --step for a story of a design')
    prompt, extra = plan_prompt(desc, repo, getattr(args, 'no_context', False))
    start_session('plan', desc, args.cli_args, args.max_restarts, args.flow,
                  extra={**step_extra, **extra}, prompt=prompt)


def cmd_plan_review(args):
    """The runner's own review of an existing plan file (--plan-review), relayed like planning."""
    plan = Path(args.plan)
    if not plan.is_file():
        die(f'plan file not found: {plan}')
    start_session('plan', args.plan, args.cli_args, args.max_restarts, args.flow,
                  extra={'mode': 'review'})


def cmd_run(args):
    refuse_launch(args.flow)
    require_tools()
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
    plan = Path(args.plan)
    if not plan.exists():
        die(f'plan file not found: {plan}')
    repo = common.git_root() or '.'
    plan_checks(args, repo, plan)
    story = story_run(args, repo)
    place_check(args, repo, plan, 'here')
    if not story:
        start_session('run', plan.as_posix(), cli_args, args.max_restarts, args.flow)
        return
    target = Path(os.path.relpath(plan.resolve(), repo)).as_posix() if plan.is_absolute() \
        else plan.as_posix()
    result = start_session('run', target, cli_args, args.max_restarts, args.flow,
                           {'step': story['step'], 'design': story['design']}, report=False)
    try:
        set_step(args.flow, story['step'], 'running', plan=target, session=result['session'])
    except (FlowError, common.LockTimeout) as exc:
        die(f"the run {result['session']} started, but story {story['step']} is not marked "
            f'running: {exc}')
    emit(dict(result, step=story['step']))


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
                started = op_session(journal.op_id('new-worktree', key, params), plan.exists())
                if started:
                    emit(dict(started, resumed=True))
                    return
                if not plan.exists():
                    die(f'plan file not found: {plan}')
                plan_checks(args, repo, plan)
                place_check(args, repo, plan, 'worktree')
            try:
                j = journal.begin(folder, 'new-worktree', key, params=params,
                                  steps=NEW_WORKTREE_STEPS)
            except journal.JournalError as exc:
                die(str(exc))
            if 'target' not in j.data:
                j.store(**worktree_plan(repo, plan, branch, params['path'],
                                        flow_baseline(args.flow)))
            wt = dict(move_to_worktree(j.step, repo, branch, j.data, git_guard(args.flow)),
                      op_id=j.op_id)
            os.chdir(wt['path'])
            sid = j.step('reserve', lambda: {'session': new_session_id('run')})['session']
            result = j.step('launch', lambda: launch_reserved(
                sid, 'run', j.data['plan_rel'], cli_args, args.max_restarts, args.flow,
                {'source_repo': repo, 'worktree': wt}), check=lambda: launched(sid))
            resumed = j.resumed
            j.finish()
    except common.LockTimeout as exc:
        die(str(exc))
    emit(dict(result, resumed=True) if resumed else result)


def git_guard(flow):
    """The lock of each Git step of run --new-worktree: git_lock of a flow with flow.json."""
    if flow and load_flow(flow) is not None:
        return lambda: git_lock(flow)
    return contextlib.nullcontext


def op_session(op_id, plan_here):
    """The start result of the session that run --new-worktree op_id started, for a rerun
    after its journal is gone: always when the plan has left this checkout (the run moved it),
    else only while that session is active (a new run of an ended one starts a session)."""
    root = state_root() / 'sessions'
    for d in sorted(root.iterdir(), reverse=True) if root.is_dir() else ():
        meta = read_json(d / 'session.json')
        if not isinstance(meta, dict) or (meta.get('worktree') or {}).get('op_id') != op_id:
            continue
        st = read_json(d / 'state.json', {}) or {}
        if plan_here and not session_active(st):
            return None
        return session_result(d, meta, st)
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
