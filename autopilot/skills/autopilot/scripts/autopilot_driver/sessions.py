"""Sessions: discovery (list), shims, tool checks, the session launch and the plan and
plan-review commands. The run command is in runcmd."""
import contextlib
import hashlib
import os
import secrets
import shlex
import shutil
import sys
import time
from pathlib import Path

from . import account, common, gate, guard, hostenv, jobs, resumematch, watchdogjob
from .common import (
    die, emit, log_decision, now, read_json, ROUTER, SCRIPT,
    session_active, state_root, write_json)
from .findcli import find_cli
from .timing import load_policy
from .capabilities import (
    base_command, codex_fallback_args, codex_fallback_blocker, review_capability,
    runner_has_design, runner_has_plan_review, sandbox_advice)
from .events import DESIGN_MODES
from .ini import redact
from .worktree import dirty_snapshot
from .wake import host_session_id, own_tab
from .layout import context_block, detect_layout, ensure_safety_rules, lacks_safety_rules
from .flowdone import reopen
from .flows import (
    FlowError, launch_problem, load_flow, session_owner, step_description)
from .gitlock import story_launch


def in_repo(meta, repo):
    """A session belongs to its folder and, for a run in a new worktree, to the source checkout."""
    return repo in (meta.get('repo'), meta.get('source_repo'))


ENDED = ('done', 'failed', 'stopped')  # the statuses of a session that ended


def session_lost(st):
    """The supervisor of this state.json died before the session ended (its pid is gone, or
    belongs to another process now). A session that no supervisor registered is not lost."""
    return bool(st.get('pid')) and st.get('status') not in ENDED \
        and common.owner_gone(st['pid'], st.get('pid_token'))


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
                    'created': meta.get('created_iso'),
                    **({'mode': meta['mode']} if meta.get('mode') else {})})
    return out


def cmd_list(args):
    emit({'sessions': list_sessions(common.git_root(), args.all)[:20]})


def standalone_sessions(flow, repo):
    """The session.json of each session of this repository that records the flow id."""
    root = state_root() / 'sessions'
    if not flow or not root.is_dir():
        return []
    metas = (read_json(d / 'session.json') for d in root.iterdir())
    return [m for m in metas
            if isinstance(m, dict) and m.get('flow') == flow and in_repo(m, repo)]


def flow_exists(flow, repo):
    """A flow with flow.json, or a standalone flow: a session.json of this repository records
    the id that the driver made, and a later command passes it on."""
    return load_flow(flow) is not None or bool(standalone_sessions(flow, repo))


def path_mark(flow, repo, source=None):
    """True when a new session gets the PATH rule of new work (launch_env).

    A resume takes the mark of its source session. A session of a flow takes the mark of its
    flow.json, and of a standalone flow the mark of its newest session. A new session with no
    flow has the mark. A flow or session of an older version has none, so its PATH stays.
    """
    if source:
        marked = read_json(state_root() / 'sessions' / source / 'session.json', {}) or {}
    else:
        marked = load_flow(flow)
        if marked is None:
            found = standalone_sessions(flow, repo)
            if not found:
                return True
            marked = max(found, key=lambda m: m.get('created') or 0)
    return marked.get('path_rule') is True


def require_setup(flow, cli_args):
    """The setup gate (gate.require_ready) of plan, plan-review and run with no existing flow.
    Outside a repository the launch refuses anyway."""
    repo = common.git_root()
    if repo and not flow_exists(flow, repo):
        gate.require_ready(repo, cli_args)


def write_shims(sdir, bindir):
    """The fzf and editor shims of a runner, in bindir. Each one holds the session folder in
    its own text, so the runner environment never names it."""
    bindir = common.make_dirs(bindir)
    py, me = sys.executable, str(SCRIPT)
    for name in ('fzf', 'autopilot-editor'):
        if common.WINDOWS:
            common.write_text_atomic(bindir / f'{name}.cmd',
                                     f'@echo off\r\n@"{py}" -X utf8 "{me}" _shim {name} '
                                     f'"{str(sdir).replace("%", "%%")}" %*\r\n'
                                     'exit /b %ERRORLEVEL%\r\n')
        else:
            path = bindir / name
            common.write_text_atomic(path, f'#!/bin/sh\nexec "{py}" "{me}" _shim {name} '
                                           f'{shlex.quote(str(sdir))} "$@"\n')
            path.chmod(0o755)
    return bindir


def require_tools(cli_args=()):
    """Stop before anything starts when the runner, or a router that is needed, is missing."""
    cli = find_cli()
    missing = [] if cli else ['ralphex.windows']
    # AUTOPILOT_NO_ROUTER=1 skips the router check (tests with a fake runner)
    if not shutil.which(ROUTER) and not os.environ.get('AUTOPILOT_NO_ROUTER'):
        repo = common.git_root()
        if gate.router_needed(repo, gate.effective_config(repo, cli_args)):
            missing.append(ROUTER)
    if missing:
        die(f"not installed: {', '.join(missing)}; run the autopilot-setup skill first")
    return cli


# how long a launch of a flow session may hold the flow lock until its supervisor registers
REGISTER_WAIT_S = 60
# how long a launch with no flow waits for a supervisor that has a pid (popen, job-breakaway)
PLAIN_WAIT_S = 5


def register_lock(sdir):
    """The lock of a supervisor registration (its pid in state.json). The supervisor registers
    under it (SupervisorCore.register) and finish_launch reads and writes state.json under it,
    so a rerun after a kill never starts a second runner beside the orphan supervisor."""
    return common.file_lock(Path(sdir) / 'register.lock', wait=REGISTER_WAIT_S)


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


def launch_env(record, path_rule):
    """The environment of a supervisor and its runner under the account record.

    start_job uses it, and so does a check that must see what a run gets. path_rule: the PATH
    has no folder that ends with the chat session (path_mark).
    """
    env = account.env_for(record, hostenv.clean_env())
    if path_rule and 'PATH' in env:
        # the chat and the account that runs can have different config folders
        env['PATH'] = hostenv.without_session_folders(env['PATH'], os.environ, env)
    # the launcher may use the fallback root below .git when the home folder is read-only for
    # it; the supervisor (no sandbox) must then look at the same folder for flows and questions
    env['AUTOPILOT_STATE_DIR'] = str(common.state_root())
    return env


def start_job(sdir, repo, force=None):
    """Start `_supervise` as a user job (see jobs.py); the handle knows how it started."""
    argv = [sys.executable, str(SCRIPT), '_supervise', str(sdir)]
    # the supervisor and its runner run under the account that session.json records: it is passed
    # on purpose and not left to inheritance (a session with no record keeps the environment)
    meta = read_json(sdir / 'session.json', {}) or {}
    env = launch_env(meta.get('account'), meta.get('path_rule') is True)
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
            common.on_removed(sdir)
            shutil.rmtree(sdir, ignore_errors=True)  # nothing started: no session to report
            die(problem + (f"; the files of this run are in {moved['path']}"
                           if moved.get('moved') else ''))
        reopen(flow)  # first: after a kill, the flow of an orphan supervisor is open
        job = start_job(sdir, repo)
        common.crash_point('proc.supervisor.started')  # the supervisor runs on: an orphan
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
    watchdogjob.session_start(sdir)
    return job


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
    except common.LockTimeout as exc:
        if sid:  # a busy lock is no refusal: the journal of the caller stays open
            raise
        die(str(exc))
    except FlowError as exc:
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
    supervisor (an incomplete launch) gets only its supervisor. A busy lock raises LockTimeout.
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


def session_result(sdir, meta, st, method=None):
    """The start result of a session, from its session.json and state.json."""
    return {'session': Path(sdir).name, 'flow': meta['flow'], 'state_dir': str(sdir),
            'supervisor_pid': st.get('pid'),
            'launch_method': method or (meta.get('launch') or {}).get('method'),
            'command': ' '.join(meta['argv']),
            'executor': meta.get('executor'),
            'executor_fallback_reason': meta.get('executor_fallback_reason'),
            **({'mode': meta['mode']} if meta.get('mode') else {}),
            **({'plan_review': meta.get('plan_review')} if meta.get('kind') == 'plan' else {})}


def finish_launch(sdir, meta, flow):
    """A reserved session with session.json and no registered supervisor: a launch that a kill
    stopped. Start only its supervisor; never make a second session.

    The supervisor of the killed launch may still start (an orphan). Under register_lock it
    either registered already (its result is reported) or it finds the one started here and
    exits with no write; the result names the registered supervisor.
    """
    with register_lock(sdir):
        st = read_json(sdir / 'state.json', {}) or {}
        if not st.get('pid'):
            st = {k: v for k, v in st.items() if k != 'last_error'}
            st.update(status='starting', seq=st.get('seq') or 0, events=st.get('events') or [])
            write_json(sdir / 'state.json', st)
    if not st.get('pid'):
        launch_supervisor(sdir, meta['repo'], flow)
        st = read_json(sdir / 'state.json', {}) or {}
        meta = read_json(sdir / 'session.json', meta)  # the supervisor wrote how it started
    return session_result(sdir, meta, st)


def new_command(cli, kind, target, cli_args, repo, prompt, mode, existing=False):
    """(session.json keys, decisions to log) of a new session: the runner argv with the flags
    that autopilot adds, and the executor that is usable now (none ends the command). A login
    that the driver cannot check never ends it. existing: a session of an existing flow, which
    a failed Codex sandbox never stops. A decision is (text, reason[, kind])."""
    effective = gate.effective_config(repo, cli_args)
    executor = effective.get('executor') or 'claude'
    capabilities = review_capability(repo, dict(effective, executor=executor), existing)
    execution = capabilities['execution']
    codex = capabilities['codex_executor']  # Codex as the one that does the work
    fallback, decisions = {}, []
    if not execution['usable']:
        blocker = codex_fallback_blocker(repo, effective, cli_args) \
            if execution['fallback'] else None
        if execution['fallback'] and not blocker:
            cli_args = codex_fallback_args(cli_args, runner_has_design(cli) is not False)
            executor, fallback = 'codex', {'executor_fallback_reason': execution['reason']}
            decisions.append(('switched this session to the Codex executor; phase models reset '
                              'to routing', execution['reason']))
        elif execution['state'] is None:
            decisions.append((f'started the {executor} executor with a login that is not checked',
                              execution['reason'], 'note'))
        elif blocker:
            die(f"{execution['reason']}; {blocker}")
        elif 'fix' in codex:  # the sandbox check failed
            other = '' if executor == 'codex' else f"; Codex cannot take over: {codex['reason']}"
            die(f"{execution['reason']}{other}; {sandbox_advice(codex)}")
        else:
            die(f"{execution['reason']}; run autopilot-setup or log in before starting")
    if executor == 'codex' and codex.get('sandbox'):
        failed = codex['sandbox']
        decisions.append(('started the Codex executor although its sandbox check failed',
                          f"{failed['reason']}; {sandbox_advice(failed)}", 'note'))
    argv = [cli, '--no-color']
    if kind == 'plan':
        argv += {'review': ['--plan-review', target], 'design-review': ['--design-review', target],
                 'design': ['--design', prompt or target]}.get(mode, ['--plan', prompt or target])
    else:
        argv += [target]
    if not any(a == '--wait' or a.startswith('--wait=') for a in cli_args) \
            and not effective.get('wait_on_limit'):
        # without it the runner exits on a limit and the whole run restarts;
        # with it the runner retries the same step in place
        argv.append(f"--wait={int(os.environ.get('AUTOPILOT_LIMIT_WAIT', 900))}s")
        decisions.append((f'added {argv[-1]}', 'wait_on_limit is not set: let the runner wait on '
                          'rate limits and retry the same step instead of exiting'))
    if kind == 'run' and executor == 'claude' and \
            not any(a.startswith('--external-review-tool') for a in cli_args):
        code_review = capabilities['code_review']
        if code_review['tool'] == 'codex' and not code_review['usable']:
            argv.append('--external-review-tool=none')
            decisions.append(('skipped the external code review for this run',
                              code_review['reason']))
    return {'argv': argv + cli_args, 'cli_args': list(cli_args), 'executor': executor,
            'policy': load_policy(), **fallback}, decisions


def runner_of(repo, argv):
    """(executor, file name of its command) that this runner argv starts with the configs of
    now. session.json records both, and a later start compares them."""
    cfg = gate.effective_config(repo, argv[1:])
    executor = cfg.get('executor') or 'claude'
    key = f'{executor}_command'
    # redact first: a secret argument with a slash would stay in the file name
    return executor, base_command(redact(key, cfg.get(key))) or executor


def resumed_command(source, cli):
    """(session.json keys, decisions to log) of a session that resumes session source: the same
    runner argv (also after an executor fallback) and policy, with no new choice. It ends the
    command when source has no runner command in this state folder. launch_session records the
    executor that this argv starts with the configs of now."""
    old = read_json(state_root() / 'sessions' / source / 'session.json')
    if not isinstance(old, dict) or not old.get('argv'):
        die(f'cannot resume {source}: the state folder {state_root()} has no runner command of it')
    runner, *rest = old['argv']
    decisions = []
    if not (os.path.exists(runner) or shutil.which(runner)):  # an upgrade of the runner moved it
        decisions.append((f'started the runner {cli}', f'the runner {runner} of {source} is gone'))
        runner = cli
    reason = old.get('executor_fallback_reason')
    return {'argv': [runner, *rest], 'cli_args': list(old.get('cli_args') or []),
            'policy': old.get('policy') or load_policy(),
            **({'executor_fallback_reason': reason} if reason else {})}, decisions


def launch_session(kind, target, cli_args, max_restarts, flow, extra, prompt, sid=None):
    """The checks, the session folder and the supervisor of start_session.

    session.json is the last file of the folder, written before the supervisor starts: a
    folder without it is a launch that a kill stopped early, and nothing reads it. With
    restore_from in extra (a resume), the runner command is the one of that session.
    """
    cli = require_tools(cli_args)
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
    mode = (extra or {}).get('mode')
    review_only, design = mode == 'review', mode in DESIGN_MODES
    if design and runner_has_design(cli) is False:
        die(f'{Path(cli).name} has no --design (v1.7.0-windows.7+): upgrade with autopilot-setup')
    key = (lambda t: resumematch.target_key(repo, t)) if mode == 'design-review' else str
    for s in list_sessions(repo):
        if s['alive'] and s['kind'] == kind and s.get('mode') == mode \
                and key(s['target']) == key(target):
            die(f"session already active for this target: {s['session']}")
    source = (extra or {}).get('restore_from')
    command, decisions = resumed_command(source, cli) if source else new_command(
        cli, kind, target, cli_args, repo, prompt, mode, flow_exists(flow, repo))
    # a resume keeps the argv, so a changed config can still change what the runner starts
    command['executor'], command['runner_command'] = runner_of(repo, command['argv'])
    decisions += resumematch.start_decisions(list_sessions(repo), kind, repo, target, command,
                                             source, mode)
    stamp = time.strftime('%Y%m%d-%H%M%S')
    reserved, sid = bool(sid), sid or new_session_id(kind)
    sdir = state_root() / 'sessions' / sid
    if reserved and sdir.exists():  # the half-made folder of a killed launch: no session.json
        common.on_removed(sdir)
        shutil.rmtree(sdir)
    common.make_dirs(sdir / 'inbox')
    review_native = runner_has_plan_review(cli) if kind == 'plan' and not design else None
    if review_only and review_native is False:
        die(f"{Path(cli).name} has no --plan-review (it needs v1.7.0-windows.4 or newer): "
            'upgrade it with autopilot-setup')
    # also a resume: a plan of an earlier run gets the rules now
    if kind == 'run':
        plan = Path(repo) / target
        if source and resumematch.note_rules(source, lacks_safety_rules(plan)):
            decisions.append(resumematch.RULES_DECISION)
        ensure_safety_rules(plan)
    _, start_branch = common.run_quiet(['git', 'branch', '--show-current'], cwd=repo)
    # the files that had changes before this flow: a move to a new worktree leaves them here
    baseline = None if flow else dirty_snapshot(repo)
    # a session of a flow with flow.json belongs to the flow's owner chat and tab (the
    # orchestrator), not to the worker that starts it
    owner, tab = session_owner(flow)
    chat, chat_tab = host_session_id(), own_tab()
    if source and not chat:  # no chat resumes it: it stays with the chat of its source
        old = read_json(state_root() / 'sessions' / source / 'session.json', {}) or {}
        chat, chat_tab = old.get('owner'), old.get('tab')
    # the account that a resume passes, else the one of this environment: read once, and the
    # supervisor and its runner run under it (start_job)
    record = (extra or {}).get('account') or account.current()
    # a flow with flow.json: the worker (or the inline loop) sends the critical prompts of its
    # session with `question add`, so they wait for the question queue, with a safety deadline
    queued = load_flow(flow) is not None
    write_json(sdir / 'state.json', {'status': 'starting', 'seq': 0, 'events': [],
                                     **({'plan_file': target} if review_only else {})})
    log_decision(sdir, kind='note', by='autopilot', text=f'account: {account.label(record)}',
                 reason='the supervisor and the runner run under this account')
    if review_native is False and kind == 'plan':
        log_decision(sdir, kind='note', by='autopilot',
                     text='the runner has no plan review: the plan gets no review by another model',
                     reason=f'{Path(cli).name} is older than v1.7.0-windows.4; upgrade it with '
                            'autopilot-setup')
    for text, reason, *noted in decisions:
        log_decision(sdir, kind=noted[0] if noted else 'decision', by='autopilot', text=text,
                     reason=reason)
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
    meta = {
        'start_branch': start_branch or None,
        'kind': kind, 'target': target, 'repo': repo, **command,
        'owner': owner or chat, 'tab': tab or chat_tab, 'account': record,
        'login_vars': hostenv.login_vars(), 'login_marks': hostenv.login_marks(),
        'max_restarts': max_restarts, 'created': now(),
        'flow': flow or f'flow-{stamp}-{secrets.token_hex(2)}',
        'created_iso': time.strftime('%Y-%m-%dT%H:%M:%S'),
        'repo_hash': hashlib.sha1(repo.encode()).hexdigest()[:8], 'plan_review': review_native,
        'path_rule': path_mark(flow, repo, source),  # extra wins: the mark of an open journal
        **({'baseline': baseline} if baseline is not None else {}),
        **({'queue_prompts': True} if queued else {}), **(extra or {})}
    guard.start(sdir, meta)
    # the last file of the folder: from here a rerun of a journal only starts the supervisor
    write_json(sdir / 'session.json', meta)
    job = launch_supervisor(sdir, repo, flow)
    return session_result(sdir, read_json(sdir / 'session.json'), {'pid': job.pid}, job.method)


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
    require_setup(args.flow, args.cli_args)
    prompt, extra = plan_prompt(desc, repo, getattr(args, 'no_context', False))
    start_session('plan', desc, args.cli_args, args.max_restarts, args.flow,
                  extra={**step_extra, **extra}, prompt=prompt)


def cmd_plan_review(args):
    """The runner's own review of an existing plan file (--plan-review), relayed like planning."""
    plan = Path(args.plan)
    if not plan.is_file():
        die(f'plan file not found: {plan}')
    require_setup(args.flow, args.cli_args)
    start_session('plan', args.plan, args.cli_args, args.max_restarts, args.flow,
                  extra={'mode': 'review'})
