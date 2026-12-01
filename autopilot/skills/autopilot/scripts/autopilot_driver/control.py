"""Stop and resume sessions; the fzf and editor shims (_shim)."""
import json
import os
import shutil
import sys
import time
from pathlib import Path

from . import common
from .common import die, emit, now, read_json, session_active, session_dir, write_json
from .flows import FlowError, load_flow, record_step, step_id
from .sessions import start_session

# the keys of session.json that start_session writes itself
SESSION_KEYS = ('start_branch', 'kind', 'target', 'repo', 'argv', 'cli_args', 'owner', 'tab',
                'max_restarts', 'created', 'flow', 'executor', 'policy', 'created_iso',
                'repo_hash', 'plan_review', 'baseline')
# v1 extras that belong to the first start of a run only
FIRST_START_KEYS = ('source_repo', 'worktree', 'mode')


def cmd_stop(args):
    sdir = session_dir(args.session)
    st = read_json(sdir / 'state.json', {}) or {}
    if args.after_task or args.cancel:
        if not session_active(st):
            die('the session is not running')
        (sdir / 'inbox' / f'{time.time_ns()}.json').write_text(json.dumps(
            {'stop_after_task': bool(args.after_task), 'by': args.by, 'reason': args.reason}))
        emit({'ok': True, 'session': sdir.name,
              'status': 'stop queued' if args.after_task else 'stop cancelled'})
        return
    if common.pid_alive(st.get('pid')):
        inbox = sdir / 'inbox'
        (inbox / f'{time.time_ns()}.json').write_text(json.dumps({'stop': True}))
        for _ in range(150):
            if not common.pid_alive(st.get('pid')):
                break
            time.sleep(0.2)
        common.kill_tree(st.get('pid'), graceful=False)
    if common.pid_alive(st.get('child_pid')):
        common.kill_tree(st.get('child_pid'))
    emit({'ok': True, 'session': sdir.name, 'status': 'stopped'})


def cmd_resume(args):
    """Start a stopped or failed run again: same plan, flags and flow, from the first open task."""
    sdir = session_dir(args.session)
    meta = read_json(sdir / 'session.json', {}) or {}
    st = read_json(sdir / 'state.json', {}) or {}
    if meta.get('kind') != 'run':
        die('only run sessions can be resumed; start planning again with plan')
    if session_active(st):
        die('the session is still running')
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
    (the new worktree it made, its source checkout, a review mode) do not repeat.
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
        (sdir / 'fzf-options.txt').write_text(options, encoding='utf-8')
        (sdir / 'fzf-question.txt').write_text(prompt, encoding='utf-8')
        sys.exit(1)  # "no match": the CLI then reads a typed answer from stdin
    if args.name == 'autopilot-editor':
        edited = sdir / 'draft-edited.md'
        if not edited.exists() or not args.rest:
            sys.exit(1)
        shutil.copyfile(edited, args.rest[-1])
        sys.exit(0)
    sys.exit(2)
