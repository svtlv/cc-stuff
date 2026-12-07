"""Stop and resume sessions; the fzf and editor shims (_shim)."""
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

from . import common, jobs, journal, procinfo, questions, sessions, uncommitted
from .common import (
    die, emit, log_decision, now, read_json, session_active, session_dir, state_root, write_json)
from .flows import FlowError, load_flow, record_step, step_id

# the keys of session.json that start_session writes itself
SESSION_KEYS = ('start_branch', 'kind', 'target', 'repo', 'argv', 'cli_args', 'owner', 'tab',
                'max_restarts', 'created', 'flow', 'executor', 'policy', 'created_iso',
                'repo_hash', 'plan_review', 'baseline', 'launch', 'account',
                'executor_fallback_reason')
# extras that belong to one start only (op_id: the run --step that started it, restore_from: the
# session that it resumed)
FIRST_START_KEYS = ('source_repo', 'worktree', 'op_id', 'restore_from')
RESUME_STEPS = ('stop-orphan', 'launch', 'rebind', 'record-step')
ORPHAN_GONE_S = 10  # how long a stopped orphan runner may still be there


def stop_session(sdir, after_task=False, cancel=False, by='user', reason=None):
    """The v1 stop of one session: at once, or queued after the current task (or cancelled).

    Returns the result that `stop` prints; a queued stop of a session that does not run
    raises FlowError.
    """
    st = read_json(sdir / 'state.json', {}) or {}
    if after_task or cancel:
        if not session_active(st):
            raise FlowError('the session is not running')
        common.atomic_write(sdir / 'inbox' / f'{time.time_ns()}.json', json.dumps(
            {'stop_after_task': bool(after_task), 'by': by, 'reason': reason}))
        return {'ok': True, 'session': sdir.name,
                'status': 'stop queued' if after_task else 'stop cancelled'}
    if common.pid_alive(st.get('pid')):
        common.atomic_write(sdir / 'inbox' / f'{time.time_ns()}.json', json.dumps({'stop': True}))
        for _ in range(150):
            if not common.pid_alive(st.get('pid')):
                break
            time.sleep(0.2)
        common.kill_tree(st.get('pid'), graceful=False)
    if common.pid_alive(st.get('child_pid')):
        common.kill_tree(st.get('child_pid'))
    end_lost(sdir, f'stopped by {by}')  # a supervisor that was killed wrote no end
    # a supervisor that was killed could not remove its own job from the service manager
    launch = (read_json(sdir / 'session.json', {}) or {}).get('launch')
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
    folder, flow and story."""
    sdir = session_dir(args.session)
    meta = read_json(sdir / 'session.json', {}) or {}
    if session_active(read_json(sdir / 'state.json', {}) or {}):
        die(f'the session is still running: stop it first with AP stop {sdir.name}')
    try:
        emit(resume_session(sdir, meta))
    except (FlowError, journal.JournalError, common.LockTimeout) as exc:
        die(str(exc))


def resume_session(sdir, meta):
    """resume as one journaled operation (journal kind resume, in the ops/ folder of the old
    session sdir); returns the start result of the new session.

    The session id is reserved when the journal begins. stop-orphan ends the runner that a lost
    supervisor left, launch starts the reserved session once, rebind moves the open questions
    to it and record-step points the story to it. A rerun after the journal is gone reports the
    active session that resumed sdir and starts no second runner.
    """
    old, flow, folder = sdir.name, meta.get('flow'), journal.ops_dir(sdir=sdir)
    with journal.op_lock(folder, 'resume'):
        begun = ((read_json(folder / 'resume.json', {}) or {}).get('data') or {}).get('session')
        if not (begun and sessions.launched(begun)):  # no runner of this resume yet
            newer = resumed_as(old, begun)
            if newer:
                return dict(newer, resumed=True)
            check_resume(sdir, meta)  # before any change: a refused resume starts nothing
        os.chdir(meta['repo'])
        j = journal.begin(folder, 'resume', params={'session': old}, steps=RESUME_STEPS,
                          data={'session': sessions.new_session_id(meta['kind'])})
        new = j.data['session']
        try:
            j.step('stop-orphan', lambda: {'pid': stop_orphan_runner(sdir, meta)})
            if not sessions.launched(new):  # again: the runner could tick a task until its stop
                check_work(sdir, meta)
        except FlowError:
            j.finish()  # nothing has started: the next resume begins again
            raise
        extra = dict(resume_extra(meta), restore_from=old)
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
        step = j.step('record-step', lambda: record_session(flow, extra.get('step'), new))
        j.finish()
        return {**result, **step, **({'rebound': moved} if moved else {}),
                **({'resumed': True} if j.resumed else {})}


def check_resume(sdir, meta):
    """Refuse when the session cannot start again now."""
    check_work(sdir, meta)
    sessions.refuse_launch(meta.get('flow'))  # a stopped flow starts no runner


def check_work(sdir, meta):
    """FlowError when the user must do a step first: autopilot changes and commits nothing for
    it. The decision log of the session gets each reason once."""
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
        write_json(sdir / 'state.json', dict(st, status='stopped', last_error=why,
                                             ended=now(), updated=now()))


def resumed_as(old, begun=None):
    """The start result of the active session that resumed session old already, else None.

    When the newest one is lost, FlowError: it holds the newer state and maybe a live runner.
    begun: the session that an open resume journal reserved, which does not count.
    """
    root = state_root() / 'sessions'
    for d in sorted(root.iterdir(), reverse=True) if root.is_dir() else ():
        meta = read_json(d / 'session.json')
        if not isinstance(meta, dict) or meta.get('restore_from') != old or d.name == begun:
            continue
        st = read_json(d / 'state.json', {}) or {}
        if sessions.session_lost(st):
            raise FlowError(f'{old} was resumed as {d.name}, and that session is lost: run '
                            f'AP resume {d.name}')
        return sessions.session_result(d, meta, st) if session_active(st) else None
    return None


def record_session(flow, step, session):
    """Point the story of a resumed session to the new one: the story's newest session."""
    if step is None or load_flow(flow) is None:
        return {}
    try:
        record_step(flow, step, session=session)
    except (FlowError, common.LockTimeout) as exc:
        return {'step_error': str(exc)}
    return {'step': step_id(step)}


def runs_session(command, meta):
    """True when a command line holds the runner path and the target of the session.

    They are compared word by word: ps escapes what is not plain ASCII, and Windows adds quotes.
    A run that continues in its worktree has the plan path relative to the repository.
    """
    targets = [str(meta['target'])]
    if os.path.isabs(targets[0]):
        try:
            targets.append(Path(targets[0]).resolve().relative_to(
                Path(meta['repo']).resolve()).as_posix())
        except ValueError:  # not inside the repository
            pass

    def holds(text):
        at = 0
        for word in re.findall(r'[A-Za-z0-9_./-]+', text):
            at = command.find(word, at)
            if at < 0:
                return False
            at += len(word)
        return True

    return any(holds(f"{meta['argv'][0]} {t}") for t in targets)


def stop_orphan_runner(sdir, meta):
    """Stop the runner that the lost supervisor of session sdir left behind and wait until it is
    gone; its pid, or None when there is none. Two runners never run one plan in one folder.

    The recorded child_pid is that runner when its command line is the one of the session and
    its start token is the recorded one (when there is one). A pid that belongs to another
    process now is left alone. FlowError, and no runner may start: it is not clear which
    process has the pid, or the runner does not stop.
    """
    st = read_json(sdir / 'state.json', {}) or {}
    pid, token = st.get('child_pid'), st.get('child_token')
    if not common.pid_alive(pid):
        return None
    command = procinfo.process_command(pid)
    now_token = procinfo.process_token(pid) if token else None
    if not common.pid_alive(pid):  # it ended while we looked
        return None
    # each fact is True, False or None (not known)
    facts = (now_token == token if now_token else None,
             runs_session(command, meta) if command else None)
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


def resume_extra(meta):
    """The session metadata that start_session takes as extra: step, design, context ...

    The keys start_session writes itself are made again; the extras of one start only (the new
    worktree it made, its source checkout, the op_id of the run --step that started it, the
    session that it resumed) do not repeat.
    """
    return {k: v for k, v in meta.items() if k not in SESSION_KEYS + FIRST_START_KEYS}


def cmd_shim(args):
    sdir = Path(os.environ.get('AUTOPILOT_SESSION', '.'))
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
        edited = sdir / 'draft-edited.md'
        if not edited.exists() or not args.rest:
            sys.exit(1)
        shutil.copyfile(edited, args.rest[-1])
        sys.exit(0)
    sys.exit(2)
