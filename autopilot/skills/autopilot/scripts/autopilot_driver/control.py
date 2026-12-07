"""Stop and resume sessions; the fzf and editor shims (_shim)."""
import json
import os
import shutil
import sys
import time
from pathlib import Path

from . import common, jobs, uncommitted
from .common import die, emit, now, read_json, session_active, session_dir, write_json
from .flows import FlowError, load_flow, record_step, step_id
from .sessions import refuse_launch, start_session

# the keys of session.json that start_session writes itself
SESSION_KEYS = ('start_branch', 'kind', 'target', 'repo', 'argv', 'cli_args', 'owner', 'tab',
                'max_restarts', 'created', 'flow', 'executor', 'policy', 'created_iso',
                'repo_hash', 'plan_review', 'baseline', 'launch', 'account',
                'executor_fallback_reason')
# extras that belong to the first start of a run only (op_id: the run --step that started it)
FIRST_START_KEYS = ('source_repo', 'worktree', 'mode', 'op_id')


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
    """Start a stopped or failed run again: same plan, flags and flow, from the first open task."""
    sdir = session_dir(args.session)
    meta = read_json(sdir / 'session.json', {}) or {}
    st = read_json(sdir / 'state.json', {}) or {}
    if meta.get('kind') != 'run':
        die('only run sessions can be resumed; start planning again with plan')
    if session_active(st):
        die('the session is still running')
    if not os.path.isdir(meta['repo']):
        die(f"the folder of the session is gone: {meta['repo']} (the clean-up removes the "
            'worktree of merged work), so the run cannot resume')
    blocked = uncommitted.resume_block(meta)  # before any change: a refused resume leaves no trace
    if blocked:
        die(blocked)
    refuse_launch(meta.get('flow'))  # before anything changes: a stopped flow starts no runner
    os.chdir(meta['repo'])
    write_json(sdir / 'reported.json', {'t': now(), 'by': 'resume'})  # the new session carries on
    extra = resume_extra(meta)
    result = start_session('run', meta['target'], meta.get('cli_args', []),
                           meta.get('max_restarts', 5), meta.get('flow'), extra or None,
                           report=False)
    if extra.get('step') is not None and load_flow(meta.get('flow')):
        try:  # the story's newest run is the new session now
            record_step(meta['flow'], extra['step'], session=result['session'])
            result['step'] = step_id(extra['step'])
        except (FlowError, common.LockTimeout) as exc:
            result['step_error'] = str(exc)
    emit(result)


def resume_extra(meta):
    """The session metadata that start_session takes as extra: step, design, context ...

    The keys start_session writes itself are made again; the v1 extras of the first start
    (the new worktree it made, its source checkout, a review mode, the op_id of the run
    --step that started it) do not repeat.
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
        edited = sdir / 'draft-edited.md'
        if not edited.exists() or not args.rest:
            sys.exit(1)
        shutil.copyfile(edited, args.rest[-1])
        sys.exit(0)
    sys.exit(2)
