"""Sessions: discovery (list), shims, tool checks and the plan, plan-review and run commands."""
import contextlib
import hashlib
import os
import secrets
import shutil
import sys
import time
from pathlib import Path

from . import account, common, hostenv, jobs
from .common import (
    die, emit, find_cli, log_decision, now, read_json, ROUTER, SCRIPT,
    session_active, state_root, write_json)
from .ini import cli_config_paths, merged
from .timing import load_policy
from .capabilities import (
    codex_fallback_args, codex_fallback_blocker, review_capability, runner_has_plan_review)
from .worktree import dirty_snapshot, flow_baseline
from .place import implementation_place, prepare_worktree
from .wake import host_session_id, own_tab
from .plancheck import check_plan
from .layout import context_block, detect_layout
from .flows import (
    FlowError, launch_problem, load_flow, queue_prompts, session_owner, set_step,
    step_description, step_id)
from .gitlock import story_launch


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
    bindir = sdir / 'bin'
    bindir.mkdir(exist_ok=True)
    py, me = sys.executable, str(SCRIPT)
    for name in ('fzf', 'autopilot-editor'):
        if common.WINDOWS:
            with (bindir / f'{name}.cmd').open('w', encoding='utf-8', newline='') as handle:
                handle.write(f'@echo off\r\n@"{py}" -X utf8 "{me}" _shim {name} %*\r\n'
                             'exit /b %ERRORLEVEL%\r\n')
        else:
            path = bindir / name
            path.write_text(f'#!/bin/sh\nexec "{py}" "{me}" _shim {name} "$@"\n')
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
# how long a launch with no flow waits for a supervisor that has a pid (popen, job-breakaway)
PLAIN_WAIT_S = 5


def launch_lock(flow):
    """The flow lock of a flow with flow.json (else nothing), for the launch of one runner.

    flow stop changes the state under this lock: so it either sees the registered session,
    or the launch sees the stop and starts nothing.
    """
    if load_flow(flow) is None:
        return contextlib.nullcontext()
    return common.file_lock(common.flow_dir(flow) / 'flow.lock')


def wait_for_registration(job, sdir, wait_s):
    """Wait until the supervisor leaves `starting` in state.json; (exited, state).

    A manager job has no pid yet, so asking the manager costs a process: it is asked about once
    a second. A job with a pid is polled at every step.
    """
    deadline = time.monotonic() + wait_s
    tick = 0
    while read_json(sdir / 'state.json', {}).get('status') == 'starting':
        tick += 1
        if (job.proc is not None or tick % 10 == 0) and job.poll() is not None:
            break
        if time.monotonic() >= deadline:
            break
        time.sleep(0.1)
    exited = job.poll() is not None  # before the read: its last write is then visible
    return exited, read_json(sdir / 'state.json', {})


def start_job(sdir, repo, force=None):
    """Start `_supervise` as a user job (see jobs.py); the handle knows how it started."""
    argv = [sys.executable, str(SCRIPT), '_supervise', str(sdir)]
    # the supervisor and its runner run under the account that session.json records: it is passed
    # on purpose and not left to inheritance (a session with no record keeps the environment)
    record = (read_json(sdir / 'session.json', {}) or {}).get('account')
    env = account.env_for(record, hostenv.clean_env())
    # the launcher may use the fallback root below .git when the home folder is read-only for
    # it; the supervisor (no sandbox) must then look at the same folder for flows and questions
    env['AUTOPILOT_STATE_DIR'] = str(common.state_root())
    return jobs.launch_job(argv, repo, sdir / 'supervisor.log', sdir, env, force=force)


def note_launch_attempts(sdir, job):
    """One decision note for the manager methods that failed before this one worked."""
    if job.attempts:
        log_decision(sdir, kind='note', by='autopilot',
                     text=f'started the supervisor with the {job.method} method',
                     reason='; '.join(f'{method}: {reason}' for method, reason in job.attempts))


def launch_supervisor(sdir, repo, flow):
    """Start the supervisor of sdir and wait until it has recorded its pid in state.json.

    The supervisor starts as a user job in a clean environment (jobs.py), outside the chat. A
    supervisor that exits before it has registered fails the launch. A job that died in a
    manager gets one more start with the plain `popen` method, under the same flow lock. A
    flow session, and every manager job (it has no pid until it registers), is checked again
    and registered under the flow lock; one that does not register in time is stopped, because
    flow stop could not see it. Returns the job handle.
    """
    guarded = load_flow(flow) is not None
    with launch_lock(flow):
        problem = launch_problem(flow)
        if problem:
            moved = (read_json(sdir / 'session.json', {}).get('worktree') or {})
            shutil.rmtree(sdir, ignore_errors=True)  # nothing started: no session to report
            die(problem + (f"; the files of this run are in {moved['path']}"
                           if moved.get('moved') else ''))
        job = start_job(sdir, repo)
        for retry in (True, False):
            watched = guarded or job.method in jobs.MANAGER_METHODS
            exited, state = wait_for_registration(
                job, sdir, REGISTER_WAIT_S if watched else PLAIN_WAIT_S)
            if not (exited and state.get('status') == 'starting' and retry
                    and job.method != 'popen'):
                break
            # the manager accepted the job and then lost it: no job or env file may stay
            job.stop()
            log_decision(sdir, kind='note', by='autopilot',
                         text=f'the {job.method} job ended before it registered: started the '
                              'supervisor again with the popen method',
                         reason=f"see {sdir / 'supervisor.log'}")
            job = start_job(sdir, repo, force='popen')
        if state.get('status') == 'starting' and (exited or watched):
            if exited:
                problem = 'the supervisor exited before it started the runner'
            else:
                job.stop()
                problem = f'the supervisor did not start in {REGISTER_WAIT_S}s and was stopped'
            problem += f"; see {sdir / 'supervisor.log'}"
            write_json(sdir / 'state.json', dict(state, status='failed', last_error=problem))
            die(problem)
        note_launch_attempts(sdir, job)
    return job


def start_session(kind, target, cli_args, max_restarts, flow=None, extra=None, prompt=None,
                  report=True):
    """Start a supervised runner session; prompt replaces target in the runner argv only.

    Returns the start result; report=False leaves the output to the caller. Every runner
    launch comes here, so a flow in triage or a stopped flow is refused here. A story run
    waits for a running design merge of its flow, and a merged story is refused.
    """
    refuse_launch(flow)
    step = (extra or {}).get('step') if kind == 'run' else None
    try:
        with story_launch(flow, step):
            result = launch_session(kind, target, cli_args, max_restarts, flow, extra, prompt)
    except (FlowError, common.LockTimeout) as exc:
        die(str(exc))
    if report:
        emit(result)
    return result


def launch_session(kind, target, cli_args, max_restarts, flow, extra, prompt):
    """The checks, the session folder and the supervisor of start_session."""
    cli = require_tools()
    repo = common.git_root()
    if not repo:
        die('not inside a git repository')
    if Path.cwd().resolve() != Path(repo):
        die(f'run from the repository root: {repo}')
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
    sid = f'{stamp}-{kind}-{secrets.token_hex(2)}'
    sdir = state_root() / 'sessions' / sid
    (sdir / 'inbox').mkdir(parents=True)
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
    # the account of this environment, read once: a resume records the account that resumes it
    record = account.current()
    # a worker session: its prompts wait for the flow's question queue, with no timer of their own
    queued = queue_prompts(flow)
    write_json(sdir / 'session.json', {
        'start_branch': start_branch or None,
        'kind': kind, 'target': target, 'repo': repo, 'argv': argv, 'cli_args': list(cli_args),
        'owner': owner or host_session_id(), 'tab': tab or own_tab(), 'account': record,
        'max_restarts': max_restarts, 'created': now(),
        'flow': flow or f'flow-{stamp}-{secrets.token_hex(2)}', 'executor': executor,
        'policy': load_policy(),
        'created_iso': time.strftime('%Y-%m-%dT%H:%M:%S'),
        'repo_hash': hashlib.sha1(repo.encode()).hexdigest()[:8], 'plan_review': review_native,
        **({'baseline': baseline} if baseline is not None else {}),
        **({'queue_prompts': True} if queued else {}), **(extra or {})})
    write_json(sdir / 'state.json', {'status': 'starting', 'seq': 0, 'events': [],
                                     **({'plan_file': target} if review_only else {})})
    log_decision(sdir, kind='note', by='autopilot', text=f'account: {account.label(record)}',
                 reason='the supervisor and the runner run under this account')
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
    job = launch_supervisor(sdir, repo, flow)
    meta = read_json(sdir / 'session.json')
    result = {'session': sid, 'flow': meta['flow'], 'state_dir': str(sdir),
              'supervisor_pid': job.pid, 'launch_method': job.method, 'command': ' '.join(argv),
              'executor': executor, 'executor_fallback_reason': executor_note,
              **({'plan_review': review_native} if kind == 'plan' else {})}
    return result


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
    plan = Path(args.plan)
    if not plan.exists():
        die(f'plan file not found: {plan}')
    verdict = check_plan(plan)
    if verdict['verdict'] == 'redesign' and not args.force:
        die('the runner cannot use this plan: ' + '; '.join(verdict['problems']) +
            '. Redesign it with the autopilot-plan skill (--redesign), or pass --force')
    repo = common.git_root() or '.'
    if common.run_quiet(['git', 'check-ignore', '-q', '--', str(plan.resolve())], cwd=repo)[0] == 0:
        # a setup error in the repository: the run commits its plan, git refuses an ignored one
        die(f'git ignores the plan {plan}: remove its folder from .gitignore. The run commits '
            'the plan and archives it to completed/ at the end')
    story = story_run(args, repo)
    cli_args = list(args.cli_args)
    if getattr(args, 'branch', None) and not any(a == '--branch' or a.startswith('--branch=') for a in cli_args):
        cli_args += ['--branch', args.branch]  # the runner's flag: the run branch's name
    new_worktree = args.new_worktree or bool(args.worktree_path)
    if '--worktree' in cli_args:
        # the runner's own worktree lands inside .ralphex/worktrees/; make it beside the folder
        cli_args.remove('--worktree')
        new_worktree = True
    if new_worktree and story:
        die(f"story {story['step']} runs in its own worktree ({story['worktree']}): drop "
            '--new-worktree, --worktree-path and the runner flag --worktree')
    place = implementation_place(repo, plan=plan)
    wanted = 'worktree' if new_worktree else 'here'
    choice = next(o for o in place['options'] if o['option'] == wanted)
    if not choice['usable'] and not args.force:
        die(f"cannot run in {choice['text']}: {choice['reason']}. "
            + (f"Recommended: {place['recommended']} ({place['why']})" if place['recommended']
               else 'Fix it first') + '; see the place command')
    extra = None
    if new_worktree:
        wt = prepare_worktree(repo, plan, cli_args, args.worktree_path, flow_baseline(args.flow))
        os.chdir(wt['path'])
        plan = Path(wt['plan']).resolve().relative_to(Path(wt['path']).resolve())
        extra = {'source_repo': repo, 'worktree': wt}
    if not story:
        start_session('run', plan.as_posix(), cli_args, args.max_restarts, args.flow, extra)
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
