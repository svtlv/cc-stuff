"""Stop and resume sessions; the fzf and editor shims (_shim)."""
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

from . import (
    account, capabilities, chataccount, common, decidelaunch, guard, jobs, journal, loginwait,
    procinfo, questions, sessioncarry, sessions, uncommitted)
from .common import (
    die, emit, log_decision, now, read_json, session_active, session_dir, state_root, write_json)
from .flows import FlowError, load_flow, record_step, step_id
from .wake import host_session_id

# the keys of session.json that start_session writes itself
SESSION_KEYS = ('start_branch', 'kind', 'target', 'repo', 'argv', 'cli_args', 'owner', 'tab',
                'max_restarts', 'created', 'flow', 'executor', 'policy', 'created_iso',
                'repo_hash', 'plan_review', 'baseline', 'launch', 'account',
                'executor_fallback_reason', 'login_vars', 'login_marks', 'path_rule',
                'runner_command')
# extras that belong to one start only (op_id: the run --step that started it, restore_from: the
# session that it resumed, restart_by: the watchdog or a batch of change requests did that,
# plan_got_rules: a resume of this session changed its plan)
FIRST_START_KEYS = ('source_repo', 'worktree', 'op_id', 'restore_from', 'restart_by',
                    'plan_got_rules')
RESUME_STEPS = ('stop-orphan', 'carry', 'launch', 'rebind', 'record-step')
ORPHAN_GONE_S = 10  # how long a stopped orphan runner may still be there
PLAIN = '[A-Za-z0-9_./-]'  # what ps and Windows show as it is
# what stands between two plain words in a shown command line: an escape of ps, or any other
# character
SHOWN_GAP = r'(?:\\[0-7]{3}|\\[nrt]|M-(?:\^.|[^^])|\^[A-Z]|[^A-Za-z0-9_./-])+?'


def stop_session(sdir, after_task=False, cancel=False, by='user', reason=None):
    """The stop of one session: at once, or queued after the current task (or cancelled).

    Returns the result that `stop` prints; a queued stop of a session that does not run
    raises FlowError. It holds the move lock of the session, so neither the watchdog nor an account
    switch resumes a session that the user stops. One of them, or a batch of change requests, can
    have moved it, also during the wait for the lock: then it stops the session that goes on. The
    user may not know that one.
    """
    sdir, moved = Path(os.path.abspath(sdir)), False
    while True:
        try:
            # the resume lock too: the resume child of a killed watchdog goes on without it
            with common.file_lock(sdir / guard.MOVE_LOCK, stale=0), \
                    common.file_lock(journal.ops_dir(sdir=sdir) / 'resume.lock', stale=0):
                switched = switched_to(sdir)
                newer = switched or restarted_as(sdir)
                ended = (read_json(sdir / 'state.json', {}) or {}).get('status') in sessions.ENDED
                # a switch resumes only what it stopped: the old session needs no stop
                if newer is None or not (switched or ended or after_task or cancel):
                    result = stop_here(sdir, moved, after_task, cancel, by, reason)
        except common.LockTimeout as exc:
            raise FlowError(f'another command moves session {sdir.name} now: {exc}') from exc
        if newer is None:
            return result
        sdir, moved = newer, bool(switched)


def switched_to(sdir):
    """The newest session that resumed a session which an account switch moved, else None."""
    if not (sdir / chataccount.SWITCH_FILE).is_file():
        return None
    newest = chataccount.chain(sdir)[-1][0]
    return newest if newest.name != Path(os.path.abspath(sdir)).name else None


def restarted_as(sdir):
    """The folder of the session that goes on for sdir after a restart with no command of the user
    (`restart_by`), also when an account switch moved it later, or None. One that stopped after its
    task goes on too: a batch of change requests can resume it."""
    metas = guard.session_metas()
    newest = sdir.with_name(guard.newest(sdir.name, metas))
    st = read_json(newest / 'state.json', {}) or {}
    if newest == sdir or st.get('status') in sessions.ENDED and not st.get('stopped_after'):
        return None
    meta = metas[newest.name]
    by_switch = (sdir.with_name(meta['restore_from']) / chataccount.SWITCH_FILE).is_file()
    return newest if by_switch or meta.get('restart_by') else None


def stop_here(sdir, moved, after_task, cancel, by, reason):
    """stop_session for this session, under its locks. moved: a switch started it, maybe a moment
    ago, so wait until its supervisor registers; one that does not in time finds the stop in its
    inbox."""
    st = read_json(sdir / 'state.json', {}) or {}
    meta = read_json(sdir / 'session.json', {}) or {}
    deadline = time.monotonic() + sessions.REGISTER_WAIT_S
    while moved and st.get('status') == 'starting' and not st.get('pid'):
        if time.monotonic() >= deadline:
            common.atomic_write(sdir / 'inbox' / f'{time.time_ns()}.json',
                                json.dumps({'stop': True}))
            return {'ok': True, 'session': sdir.name, 'status': 'stop queued'}
        time.sleep(0.1)
        st = read_json(sdir / 'state.json', {}) or {}
    if after_task or cancel:
        if not session_active(st):
            raise FlowError('the session is not running')
        common.atomic_write(sdir / 'inbox' / f'{time.time_ns()}.json', json.dumps(
            {'stop_after_task': bool(after_task), 'by': by, 'reason': reason}))
        return {'ok': True, 'session': sdir.name,
                'status': 'stop queued' if after_task else 'stop cancelled'}
    if by == 'user' and st.get('stopped_after'):
        # a batch of change requests stopped it: this line keeps the batch from its resume
        log_decision(sdir, kind='decision', by=by, text='stop: the session stays stopped',
                     reason=reason)
    # owner_gone, not pid_alive: after a reboot another program can have a recorded pid
    if not common.owner_gone(st.get('pid'), st.get('pid_token')):
        common.atomic_write(sdir / 'inbox' / f'{time.time_ns()}.json', json.dumps({'stop': True}))
        for _ in range(150):
            if not common.pid_alive(st.get('pid')):  # owner_gone starts ps: not at each poll
                break
            time.sleep(0.2)
        if not common.owner_gone(st.get('pid'), st.get('pid_token')):
            common.kill_tree(st.get('pid'), graceful=False)
    elif meta.get('restart_by') and st.get('status') == 'starting':
        # the supervisor of a restart can still register: it finds the stop then
        common.atomic_write(sdir / 'inbox' / f'{time.time_ns()}.json', json.dumps({'stop': True}))
    if not common.owner_gone(st.get('child_pid'), st.get('child_token')):
        common.kill_tree(st.get('child_pid'))
    end_lost(sdir, f'stopped by {by}')  # a supervisor that was killed wrote no end
    loginwait.forget(sdir, 'its run is stopped')  # nor took its login question back
    # a supervisor that was killed could not remove its own job from the service manager
    launch = meta.get('launch')
    if not isinstance(launch, dict):
        launch = {}
    jobs.release_job(launch.get('method'), launch.get('label'))
    return {'ok': True, 'session': sdir.name, 'status': 'stopped'}


def cmd_stop(args):
    try:
        emit(stop_session(session_dir(args.session), args.after_task, args.cancel, args.by,
                          args.reason))
    except FlowError as exc:
        die(str(exc))


def cmd_resume(args):
    """Start a stopped, failed or lost session (a run or a plan) again: the same runner command,
    folder, flow and story.

    --by watchdog: a busy lock, a child of a killed resume that still runs, and a story that
    could not be recorded give the exit code guard.BUSY and no error. The watchdog tries again.
    """
    sdir = session_dir(args.session).resolve()  # resume changes the folder
    meta = read_json(sdir / 'session.json', {}) or {}
    by = getattr(args, 'by', None)
    if session_active(read_json(sdir / 'state.json', {}) or {}):
        die(f'the session is still running: stop it first with AP stop {sdir.name}')
    try:
        result = resume_session(sdir, meta, by=by)
    except (FlowError, journal.JournalError, common.LockTimeout) as exc:
        if not (by and isinstance(exc, (common.LockTimeout, journal.OrphanRunning))):
            die(str(exc))
        result = {'busy': str(exc)}
    emit(result)
    if by and ('busy' in result or 'step_error' in result):
        sys.exit(guard.BUSY)


def resume_session(sdir, meta, account_record=None, by=None):
    """resume as one journaled operation (journal kind resume, in the ops/ folder of the old
    session sdir); returns the start result of the new session.

    account_record: the account that the new session runs under. Without it, the account that the
    switch of the chat gives (chataccount.resume_account); with no switch, the one of this process.
    The journal keeps the first two. Until the new session exists, a newer account replaces it.

    by: guard.WATCHDOG for a watchdog restart, guard.CHANGES for the resume of a batch of change
    requests. Both wait for no other command; the new session records it as restart_by.

    The session id is reserved when the journal begins. stop-orphan ends the runner that a lost
    supervisor left, carry copies its conversation files to the new account, launch starts the
    reserved session once, rebind moves the open questions to it and record-step points the story
    to it; a busy flow lock leaves the journal open, so
    a rerun records the story. A rerun after the journal is gone reports the active or finished
    session that resumed sdir and starts no second runner.
    """
    old, flow, folder = sdir.name, meta.get('flow'), journal.ops_dir(sdir=sdir)
    with journal.op_lock(folder, 'resume', wait=0 if by else None):
        switch = chataccount.switch_data(sdir)
        wanted = account_record or chataccount.resume_account(sdir, meta, switch)
        begun = ((read_json(folder / 'resume.json', {}) or {}).get('data') or {}).get('session')
        if not (begun and sessions.launched(begun)):  # no runner of this resume yet
            newer = resumed_as(old, begun)
            if newer:
                return dict(newer, resumed=True)
            check_resume(sdir, meta)  # before any change: a refused resume starts nothing
        os.chdir(meta['repo'])
        j = journal.begin(folder, 'resume', params={'session': old}, steps=RESUME_STEPS,
                          data={'session': sessions.new_session_id(meta['kind']),
                                'account': wanted})
        new = j.data['session']
        made = (state_root() / 'sessions' / new / 'session.json').is_file()
        if wanted and not made and j.data.get('account') != wanted:
            j.store(account=wanted)
        try:
            j.step('stop-orphan', lambda: {
                'pid': stop_orphan_runner(sdir, decidelaunch.orphan_view(meta))})
            if not sessions.launched(new):  # again: the runner could tick a task until its stop
                check_work(sdir, meta)
        except FlowError:
            j.finish()  # nothing has started: the next resume begins again
            raise
        target = j.data.get('account') or account.current()
        sessioncarry.carry_step(j, sdir, meta, target)  # before the runner can start
        extra = dict(resume_extra(meta), restore_from=old, account=target,
                     **({'restart_by': by} if by else {}))
        if switch and (account_record or chataccount.moved_parts(meta, target)):
            extra['follows_chat'] = chataccount.follow_list(
                meta, target, switch, capabilities.tools_used(meta))
        elif not switch:
            early = chataccount.early_follows(sdir, meta, target, host_session_id())
            if early:
                extra['follows_chat'] = early
        try:
            result = j.step('launch', lambda: sessions.launch_reserved(
                new, meta['kind'], meta['target'], meta.get('cli_args', []),
                meta.get('max_restarts', 5), flow, extra), check=lambda: sessions.launched(new))
        except SystemExit:  # the launch was refused
            if not (state_root() / 'sessions' / new / 'session.json').is_file():
                j.finish()  # it made no session: the next resume begins again
            raise
        write_json(sdir / 'reported.json', {'t': now(), 'by': 'resume'})  # the new one carries on
        moved = j.step('rebind', lambda: questions.rebind(flow, old, new))
        end_lost(sdir, f'resumed as {new}')  # after rebind: an ended session moves no question
        try:
            step = j.step('record-step', lambda: {} if decidelaunch.resume_skips(meta)
                          else record_session(flow, extra.get('step'), new))
            j.finish()
        except common.LockTimeout as exc:  # the journal stays: a rerun records the story
            step = {'step_error': f'{exc}; run AP resume {old} again to record the story'}
        return {**result, **step, **({'rebound': moved} if moved else {}),
                **({'resumed': True} if j.resumed else {})}


def check_resume(sdir, meta):
    """Refuse when the session cannot start again now."""
    check_work(sdir, meta)
    sessions.refuse_launch(meta.get('flow'))  # a stopped flow starts no runner


def check_work(sdir, meta):
    """FlowError when the user must do a step first: autopilot changes and commits nothing for
    it. The decision log of the session gets each reason once. A decision model has no work to
    check (decidelaunch.resume_skips)."""
    if decidelaunch.resume_skips(meta):
        return
    blocked = uncommitted.resume_lost(meta, meta['kind'])
    if not blocked:
        return
    why = blocked.partition('\n')[0]
    if all(d.get('text') != why for d in common.read_jsonl(sdir / 'decisions.jsonl')):
        log_decision(sdir, kind='recovery', by='autopilot', text=why,
                     reason='autopilot changes no file of the run folder before a resume')
    raise FlowError(blocked)


def end_lost(sdir, why):
    """Mark a lost session as stopped: nothing of its state is restored or asked again."""
    st = read_json(sdir / 'state.json', {}) or {}
    if sessions.session_lost(st):
        # not `updated`: it stays the last write of the supervisor
        write_json(sdir / 'state.json', dict(st, status='stopped', last_error=why, ended=now()))


def resumed_as(old, begun=None):
    """The start result of the active or finished (done) session that resumed session old
    already, else None. A resume of a resume counts: one session can be resumed more than once,
    so every branch is followed and only the newest session of each is checked.

    An active one comes before a finished one. FlowError when there is neither and one is lost:
    it holds the newer state and maybe a live runner.
    begun: the session that an open resume journal reserved, which does not count.
    """
    root = state_root() / 'sessions'
    resumes = {}  # session id: the sessions that resumed it
    for d in sorted(root.iterdir()) if root.is_dir() else ():
        meta = read_json(d / 'session.json')
        if isinstance(meta, dict) and meta.get('restore_from') and d.name != begun:
            resumes.setdefault(meta['restore_from'], []).append((d, meta))
    ends, todo = [], list(resumes.pop(old, ()))
    while todo:
        d, meta = todo.pop()
        newer = resumes.pop(d.name, None)
        if newer:
            todo += newer
        else:
            ends.append((d, meta, read_json(d / 'state.json', {}) or {}))
    ends.sort(key=lambda end: end[0].name, reverse=True)  # the newest first
    lost = [d for d, _, st in ends if sessions.session_lost(st)]
    for wanted in (session_active, lambda st: st.get('status') == 'done'):
        for d, meta, st in ends:
            if d not in lost and wanted(st):
                return sessions.session_result(d, meta, st)
    if lost:
        raise FlowError(f'{old} was resumed as {lost[0].name}, and that session is lost: run '
                        f'AP resume {lost[0].name}')
    return None


def record_session(flow, step, session):
    """Point the story of a resumed session to the new one: the story's newest session.

    A rerun of an old journal can come late: a story that has a newer session keeps it.
    """
    if step is None or load_flow(flow) is None:
        return {}

    def made(sid):
        path = state_root() / 'sessions' / str(sid) / 'session.json'
        return (read_json(path, {}) or {}).get('created') or 0
    try:
        story = record_step(flow, step, session=session,
                            unless=lambda s: made(s.get('session')) > made(session) > 0)
    except FlowError as exc:
        return {'step_error': str(exc)}
    return {'step': step_id(step)} if story.get('session') == session else {}


def runs_session(command, meta, head=None):
    """True when a command line holds the runner path and the target of the session.

    The plain words of each must follow one another, with no other word between them: ps
    escapes what is not plain ASCII, and Windows adds quotes. The target is a whole argument: a
    space, a quote or the end is around it (run.md is not run.md+backup), and only options
    follow the plan of a run. An end of it that ps escapes has no such check. A run that
    continues in its worktree has the plan path relative to the repository, in the POSIX form.
    head: a whole argument to find before the target, in the place of the runner path.
    """
    targets = [str(meta['target'])]
    if os.path.isabs(targets[0]):
        try:
            targets.append(Path(targets[0]).resolve().relative_to(
                Path(meta['repo']).resolve()).as_posix())
        except ValueError:  # not inside the repository
            pass
    else:
        targets.append(Path(targets[0]).as_posix())  # ./docs/x.md runs as docs/x.md there
    edge_before = r"""(?<![^\s"'])"""
    edge_end = r"""(?![^\s"'])"""
    # ps joins the arguments with spaces: only an option tells a next argument from a name
    edge_after = (r"""(?=["']*(?:\s*$|\s+["']?-))""" if meta.get('kind') == 'run'
                  else edge_end)

    def shown(text):
        return SHOWN_GAP.join(map(re.escape, re.findall(f'{PLAIN}+', text)))

    first = (edge_before + re.escape(head) + edge_end) if head else shown(meta['argv'][0])
    found = re.search(first, command)
    if not found:
        return False

    def holds(target):
        words = re.findall(f'{PLAIN}+', target)
        pattern = shown(target)
        if words and target.startswith(words[0]):
            pattern = edge_before + pattern
        if words and target.endswith(words[-1]):
            pattern += edge_after
        return re.compile(pattern).search(command, found.end()) is not None

    return any(holds(t) for t in targets)


def runs_arguments(command, meta):
    """True when a command line holds the first runner argument that autopilot adds and the
    target: a runner path that is a launcher (a shim that execs the real runner) is not in the
    command line of its process any more. This is not proof enough to stop a process."""
    return runs_session(command, meta, head='--no-color')


def stop_orphan_runner(sdir, meta):
    """Stop the runner that the lost supervisor of session sdir left behind and wait until it is
    gone; its pid, or None when there is none. Two runners never run one plan in one folder.

    The recorded child_pid is that runner when its command line is the one of the session and
    its start token is the recorded one (when there is one). A pid that belongs to another
    process now is left alone. A command line with the arguments of the session but not its
    runner path is not known. FlowError, and no runner may start: it is not clear which
    process has the pid, or the runner does not stop. A supervisor that was killed while it
    started the runner saved no pid: see refuse_unrecorded_runner.
    """
    st = read_json(sdir / 'state.json', {}) or {}
    if st.get('spawning'):
        refuse_unrecorded_runner(sdir, meta)
        return None
    pid, token = st.get('child_pid'), st.get('child_token')
    if not common.pid_alive(pid):
        return None
    command = procinfo.process_command(pid)
    now_token = procinfo.process_token(pid) if token else None
    if not common.pid_alive(pid):  # it ended while we looked
        return None
    # each fact is True, False or None (not known)
    runs = None
    if command:
        runs = runs_session(command, meta) or (None if runs_arguments(command, meta) else False)
    facts = (now_token == token if now_token else None, runs)
    if False in facts and True not in facts:
        return None
    if False in facts or facts[1] is None:
        raise FlowError(f'resume refused: process {pid} may be the runner that session '
                        f'{sdir.name} left behind (its command: {(command or "not readable")[:120]}). '
                        'Two runners must not work on one plan. Check this process and stop it '
                        'if it is that runner, then run AP resume again')
    common.kill_tree(pid)
    deadline = time.monotonic() + ORPHAN_GONE_S
    while common.pid_alive(pid):
        if time.monotonic() >= deadline:
            raise FlowError(f'resume refused: the runner that session {sdir.name} left behind '
                            f'(process {pid}) does not stop. Stop it, then run AP resume again')
        time.sleep(0.1)
    log_decision(sdir, kind='recovery', by='autopilot',
                 text=f'stopped the runner that the lost supervisor left behind (process {pid})',
                 reason='two runners must not work on one plan')
    return pid


def refuse_unrecorded_runner(sdir, meta):
    """FlowError while a process runs the command or the runner arguments of session sdir, or
    no process can be read: its supervisor was killed between the start of the runner and the save of its pid. Nothing
    is stopped, because no record says that such a process is that runner."""
    found = procinfo.process_list()
    pids = None if found is None else [
        str(pid) for pid, command in found
        if runs_session(command, meta) or runs_arguments(command, meta)]
    if pids == []:
        return
    what = ('the processes cannot be read' if pids is None
            else f"this runner command runs now (process {', '.join(pids)})")
    raise FlowError(f'resume refused: the supervisor of session {sdir.name} was killed while it '
                    f'started the runner, so no pid is recorded, and {what}. Two runners must '
                    'not work on one plan. Stop that runner, then run AP resume again')


def resume_extra(meta):
    """The session metadata that start_session takes as extra: step, design, context ...

    The keys start_session writes itself are made again; the extras of one start only (the new
    worktree it made, its source checkout, the op_id of the run --step that started it, the
    session that it resumed, the plan change of a resume of it) do not repeat.
    """
    return {k: v for k, v in meta.items() if k not in SESSION_KEYS + FIRST_START_KEYS}


def cmd_shim(args):
    sdir = Path(args.sdir)  # the shim holds it: the runner environment does not
    if args.name == 'fzf':
        prompt = ''
        rest = list(args.rest)
        if '--prompt' in rest:
            i = rest.index('--prompt')
            prompt = rest[i + 1] if i + 1 < len(rest) else ''
        options = sys.stdin.read()
        common.write_text_atomic(sdir / 'fzf-options.txt', options)
        common.write_text_atomic(sdir / 'fzf-question.txt', prompt)
        sys.exit(1)  # "no match": the CLI then reads a typed answer from stdin
    if args.name == 'autopilot-editor':
        state = read_json(sdir / 'state.json', {}) or {}
        edited = Path(state.get('draft_edit_file') or sdir / 'draft-edited.md')
        if not edited.exists() or not args.rest:
            sys.exit(1)
        shutil.copyfile(edited, args.rest[-1])
        sys.exit(0)
    sys.exit(2)
