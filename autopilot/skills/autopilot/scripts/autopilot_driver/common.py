"""Shared constants, JSON files, processes, Git and state folders."""
import contextlib
import csv
import errno
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from .patterns import TS_RE


WINDOWS = os.name == 'nt'
SCRIPT = Path(__file__).resolve().parent.parent / 'autopilot.py'
CLI_NAMES = ('ralphex.windows', 'ralphex')
ROUTER = 'agrouter'
OTHER = 'Other (type your own answer)'
DRAFT_OPTIONS = ['Accept', 'Revise', 'Interactive review', 'Reject']

# no output this long while running (not waiting on a prompt or a limit) is worth a look
STALL_S = int(os.environ.get('AUTOPILOT_STALL_S', 1200))
# a step without a milestone this long gets a "still running" line, so a slow review
# never looks like a stalled run
HEARTBEAT_S = float(os.environ.get('AUTOPILOT_HEARTBEAT_S', 1800))
PROGRESS_S = float(os.environ.get('AUTOPILOT_PROGRESS_S', 5))  # how often the plan is re-read
# waking the owner chat: after this long unwatched with news, then again every WAKE_EVERY_S;
# after the run ends the supervisor keeps trying for LINGER_S
WAKE_AFTER_S = float(os.environ.get('AUTOPILOT_WAKE_AFTER_S', 600))
WAKE_EVERY_S = float(os.environ.get('AUTOPILOT_WAKE_EVERY_S', 1200))
LINGER_S = float(os.environ.get('AUTOPILOT_LINGER_S', 6 * 3600))
WAKE_CHECK_S = float(os.environ.get('AUTOPILOT_WAKE_CHECK_S', 15))
WAKE_EVENTS = {'task-done', 'phase-start', 'all-tasks-done', 'restart', 'failed', 'done', 'stopped',
               'stalled', 'router-fallback', 'limit', 'limit-cleared', 'needs-input', 'auto-answered'}

WRAPPER_MARKER = 'autopilot-wrapper'
# The version of the generated Codex wrappers. The first marker line of a template reads
# `autopilot-wrapper v<N>: ...`; a marker with no `v<N>` is version 1. v2 carries a Codex
# session resume (`exec <options> resume <id> -`) through unchanged.
WRAPPER_VERSION = 2
# The marker counts only at the start of a comment line (`#`, `rem` or `::`): the name, an
# optional ` v<N>`, then `:` or the end of the line. A script that names a path such as
# tools/autopilot-wrapper, or a comment such as `# autopilot-wrapper is installed separately`,
# holds no marker.
WRAPPER_VERSION_RE = re.compile(
    r'(?im)^[ \t]*(?:#|rem\b|::)[ \t]*' + re.escape(WRAPPER_MARKER)
    + r'(?:[ \t]+v(\d+))?(?=:|[ \t]*$)')


def is_generated_wrapper(text):
    """True when the text holds the marker of a generated wrapper."""
    return bool(WRAPPER_VERSION_RE.search(text or ''))


def wrapper_version(text):
    """The version a generated wrapper's marker names: 1 for a bare marker, None for no marker."""
    found = WRAPPER_VERSION_RE.search(text or '')
    if not found:
        return None
    return int(found.group(1)) if found.group(1) else 1

# a chat restarts its watch within this time; a worker renews its lease within it too
WATCH_GAP_S = float(os.environ.get('AUTOPILOT_WATCH_GAP_S', 180))

# file_lock: the longest wait for a lock, and the age after which the lock of an exited
# owner is taken over (the lock of a live owner is never taken over)
LOCK_WAIT_S = float(os.environ.get('AUTOPILOT_LOCK_WAIT_S', 900))
LOCK_STALE_S = float(os.environ.get('AUTOPILOT_LOCK_STALE_S', 60))
FLOW_ID_RE = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]*')


def emit(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=None))


def die(msg, code=1):
    emit({'error': msg})
    sys.exit(code)


def now():
    return time.time()


def read_json(path, default=None):
    """The JSON in path, or default when it is missing or unreadable.

    A state file that exists but cannot be read is being replaced right now (on Windows the
    swap briefly denies access; elsewhere a reader can meet a half-written copy from a
    foreign tool): retry for a short time, so a reader never takes it for an empty state.
    """
    path = Path(path)
    for attempt in range(25):
        try:
            return json.loads(path.read_text(encoding='utf-8'))
        except FileNotFoundError:
            return default
        except (OSError, ValueError):
            if attempt == 24 or not path.exists():
                return default
            time.sleep(0.02)
    return default


def replace_file(tmp, path):
    """Move tmp over path. Windows readers and virus scanners can briefly hold the old file."""
    for attempt in range(10):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if not WINDOWS or attempt == 9:
                raise
            time.sleep(0.02)


def write_json(path, data):
    path = Path(path)
    tmp = path.with_name(f'.{path.name}.{os.getpid()}.{threading.get_ident()}.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding='utf-8')
    replace_file(tmp, path)


def copy_access(src, dst):
    """Give dst the access rules of src: the mode and, where the OS shows them, the POSIX ACLs.

    A new file in a folder with a default ACL gets entries that src may not have, so the ACL
    names are copied and the extra ones are removed. A failure other than "no ACL support"
    is raised: the write fails and the old file stays, so access is never widened. An ACL
    that the OS keeps out of the extended attributes (macOS, Windows) is not copied.
    """
    if hasattr(os, 'listxattr'):
        old = {n for n in os.listxattr(src) if n.startswith('system.posix_acl_')}
        new = {n for n in os.listxattr(dst) if n.startswith('system.posix_acl_')}
        try:
            for name in new - old:
                os.removexattr(dst, name)
            for name in old:
                os.setxattr(dst, name, os.getxattr(src, name))
        except OSError as exc:
            if exc.errno not in (errno.ENOTSUP, errno.ENODATA, errno.ENOSYS):
                raise
    shutil.copymode(src, dst)


def write_atomic(path, data, newline=None):
    """Write str or bytes to path through a temporary file, so a failed write keeps the old file.

    A symbolic link at path stays a link: the file it points to is replaced. The temporary file
    is created owner-only and gets the mode and the ACLs of the old file (see copy_access). A new file gets the
    default mode. newline='' stops the platform line-end translation of a str. When the write
    fails, the temporary file is removed and path is as it was before the call.
    """
    path = Path(os.path.realpath(path))
    tmp = path.with_name(f'.{path.name}.{os.getpid()}.{threading.get_ident()}.tmp')
    existed = path.exists()
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0),
                     0o600 if existed else 0o666)
        if isinstance(data, str):
            handle = os.fdopen(fd, 'w', encoding='utf-8', newline=newline)
        else:
            handle = os.fdopen(fd, 'wb')
        with handle:
            handle.write(data)
        if existed:
            copy_access(path, tmp)
        replace_file(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


# a detached supervisor has no console: without this flag every console program it starts
# (git, tasklist, codex ...) opens a window of its own for a moment
NO_WINDOW = {'creationflags': 0x08000000} if WINDOWS else {}  # CREATE_NO_WINDOW


def run_quiet(argv, timeout=15, cwd=None, env=None, stderr=True):
    """(exit code, output).

    stderr=False leaves the diagnostics out of an output to parse. stderr='on-failure' leaves
    them out of a successful run and adds them when the command exits with a non-zero code.
    """
    try:
        res = subprocess.run(**command_kwargs(argv), capture_output=True, text=True,
                             encoding='utf-8', errors='replace', timeout=timeout,
                             cwd=cwd, env=env, stdin=subprocess.DEVNULL, **NO_WINDOW)
        keep = res.returncode != 0 if stderr == 'on-failure' else bool(stderr)
        return res.returncode, (res.stdout + (res.stderr if keep else '')).strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return None, str(exc)


def command_kwargs(argv):
    """Resolve Windows batch CLIs and invoke our Python helpers without file associations."""
    argv = list(map(str, argv))
    command = shutil.which(argv[0]) or argv[0]
    path = Path(command)
    if path.suffix.lower() == '.py':
        return {'args': [sys.executable, command, *argv[1:]]}
    if WINDOWS and path.suffix.lower() in ('.cmd', '.bat'):
        companion = path.with_suffix('.py')
        if path.name.lower() == 'codex-agrouter.cmd' and companion.is_file() \
                and is_generated_wrapper(companion.read_text(encoding='utf-8')):
            return {'args': [sys.executable, str(companion), *argv[1:]]}
        # npm installs codex/claude as batch launchers. Prompts stay on stdin.
        return {'args': [command, *argv[1:]], 'shell': True}
    return {'args': argv}


def find_cli():
    override = os.environ.get('AUTOPILOT_CLI')
    if override:
        return shutil.which(override) or override
    for name in CLI_NAMES:
        path = shutil.which(name)
        if path:
            return path
    return None


def git_root(start=None):
    code, out = run_quiet(['git', 'rev-parse', '--show-toplevel'], cwd=start)
    return str(Path(out).resolve()) if code == 0 and out else None


def writable(path):
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / f'.probe-{os.getpid()}'
        probe.write_text('')
        probe.unlink()
        return True
    except OSError:
        return False


def git_common_dir(cwd=None):
    """The absolute common Git folder of the checkout, or None outside a repository.

    It is the same folder for the main checkout and every linked worktree, unlike
    --absolute-git-dir, which names the worktree's own folder below .git/worktrees/.
    """
    code, out = run_quiet(['git', 'rev-parse', '--git-common-dir'], cwd=cwd)
    if code != 0 or not out:
        return None
    return (Path(cwd or Path.cwd()) / out.splitlines()[-1].strip()).resolve()


def state_root():
    """User state dir; inside the common .git folder when a sandboxed host cannot write there.

    A relative AUTOPILOT_STATE_DIR is resolved once, against the main checkout (the folder
    of the common .git; else the current folder), and written back as an absolute path: the
    main checkout, every linked worktree and every child process then use the same folder.
    """
    base = os.environ.get('AUTOPILOT_STATE_DIR')
    if base:
        path = Path(base).expanduser()
        if not path.is_absolute():
            git_dir = git_common_dir()
            anchor = git_dir.parent if git_dir and git_dir.name == '.git' else Path.cwd()
            path = Path(os.path.normpath(anchor / path))
            os.environ['AUTOPILOT_STATE_DIR'] = str(path)
        return path
    if WINDOWS:
        user = Path(os.environ.get('LOCALAPPDATA', Path.home() / 'AppData/Local')) / 'autopilot'
    else:
        user = Path(os.environ.get('XDG_STATE_HOME') or Path.home() / '.local/state') / 'autopilot'
    if writable(user):
        return user
    git_dir = git_common_dir()
    if git_dir:
        return git_dir / 'autopilot'
    return user


def flow_dir(flow, create=False):
    """The state folder of a flow: <state>/flows/<flow>/, shared by all worktrees of the flow."""
    if not FLOW_ID_RE.fullmatch(flow or ''):
        die(f'bad flow id: {flow!r}')
    path = state_root() / 'flows' / flow
    if create:
        path.mkdir(parents=True, exist_ok=True)
    return path


def detect_host():
    """Best-effort hint about the agent host running this script.

    It reads the launcher environment, so it runs before `hostenv.clean_env()` removes the
    session variables (the clean environment of the supervisor and the runner is in `hostenv`).
    """
    env = os.environ
    if env.get('CLAUDECODE') or env.get('CLAUDE_CODE_SESSION_ID'):
        name = 'claude-code'
    elif env.get('CODEX_THREAD_ID') or env.get('CODEX_SANDBOX'):
        name = 'codex'
    elif env.get('GEMINI_CLI'):
        name = 'gemini-cli'
    elif env.get('OPENCODE'):
        name = 'opencode'
    else:
        name = 'unknown'
    sandboxed = bool(env.get('CODEX_SANDBOX') or env.get('CODEX_SANDBOX_NETWORK_DISABLED'))
    return {'name': name, 'sandboxed': sandboxed,
            'network_disabled': bool(env.get('CODEX_SANDBOX_NETWORK_DISABLED'))}


def session_dir(ref):
    path = Path(ref)
    if path.is_dir() and (path / 'session.json').exists():
        return path
    candidate = state_root() / 'sessions' / ref
    if (candidate / 'session.json').exists():
        return candidate
    die(f'unknown session: {ref}')


def session_active(st):
    """The run is still going: its supervisor lives and has not ended (it may linger after the
    end to wake the chat, which does not count)."""
    return pid_alive(st.get('pid')) and st.get('status') not in ('done', 'failed', 'stopped')


def win_pid_alive(pid):
    """True/False from the Windows API without starting a process; None when it cannot tell."""
    try:
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        handle = kernel32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ctypes.get_last_error() == 5  # access denied: it exists
        try:
            code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return None
            return code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return None


def pid_alive(pid):
    if not pid:
        return False
    if WINDOWS:
        alive = win_pid_alive(pid)
        if alive is not None:
            return alive
        code, out = run_quiet(['tasklist', '/FI', f'PID eq {pid}', '/FO', 'CSV', '/NH'])
        return code == 0 and any(len(row) > 1 and row[1] == str(pid)
                                 for row in csv.reader(out.splitlines()))
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def kill_tree(pid, graceful=True):
    if not pid:
        return
    if WINDOWS:
        run_quiet(['taskkill', '/T', '/F', '/PID', str(pid)])
        return
    try:
        pgid = os.getpgid(pid)
    except ProcessLookupError:
        return
    sigs = [signal.SIGINT, signal.SIGTERM, signal.SIGKILL] if graceful else [signal.SIGKILL]
    for sig in sigs:
        try:
            os.killpg(pgid, sig)
        except ProcessLookupError:
            return
        for _ in range(50):
            if not pid_alive(pid):
                return
            time.sleep(0.2)


def detach_kwargs():
    if WINDOWS:
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | 0x00000008  # DETACHED_PROCESS
        return {'creationflags': flags}
    return {'start_new_session': True}


def clean_line(line):
    return TS_RE.sub('', line).strip()


def log_decision(sdir, **entry):
    entry = {'t': time.strftime('%Y-%m-%d %H:%M:%S'), **entry}
    with open(Path(sdir) / 'decisions.jsonl', 'a', encoding='utf-8') as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + '\n')


class LockTimeout(TimeoutError):
    """file_lock waited longer than its wait time."""


def lock_owner(path):
    """(raw text, pid, start time) of a lock file; None when it does not exist."""
    path = Path(path)
    try:
        raw = path.read_text(encoding='utf-8')
        mtime = path.stat().st_mtime
    except FileNotFoundError:
        return None
    except OSError:  # Windows: the file is being removed right now
        return None
    try:
        data = json.loads(raw)
    except ValueError:  # the owner made the file but did not write it yet
        data = {}
    data = data if isinstance(data, dict) else {}
    return raw, data.get('pid'), data.get('started') or mtime


def _take_over(path, seen):
    """Remove a lock of an exited owner, when it still has the text seen; True when removed.

    A guard file makes one waiter at a time do the check and the removal, so a waiter never
    removes the new lock that another waiter took after its own take-over.
    """
    guard = Path(path).with_name(Path(path).name + '.takeover')
    try:
        os.close(os.open(guard, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
    except OSError:
        try:  # the guard of a waiter that died during a take-over
            if time.time() - guard.stat().st_mtime > 30:
                guard.unlink()
        except OSError:
            pass
        return False
    try:
        if Path(path).read_text(encoding='utf-8') == seen:
            Path(path).unlink()
            return True
    except OSError:
        pass
    finally:
        try:
            guard.unlink()
        except OSError:
            pass
    return False


@contextlib.contextmanager
def file_lock(path, wait=None, stale=None, poll=0.05):
    """Hold the lock file path for the with block; works across processes and threads.

    The file is made with O_EXCL and holds the owner pid and start time. A lock older than
    stale seconds is taken over only when its owner process has exited, so a slow owner (a
    long push) keeps it. Raises LockTimeout after wait seconds. The lock is not reentrant.
    """
    path = Path(path)
    wait = LOCK_WAIT_S if wait is None else wait
    stale = LOCK_STALE_S if stale is None else stale
    path.parent.mkdir(parents=True, exist_ok=True)
    token = json.dumps({'pid': os.getpid(), 'thread': threading.get_ident(),
                        'started': time.time(), 'id': secrets.token_hex(4)})
    deadline = time.monotonic() + wait
    while True:
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except (FileExistsError, PermissionError) as exc:
            if isinstance(exc, PermissionError) and not WINDOWS:
                raise  # on Windows it means: the lock file is being removed right now
            owner = lock_owner(path)
            if owner:
                raw, pid, started = owner
                if time.time() - started > stale and not pid_alive(pid) and _take_over(path, raw):
                    continue
            if time.monotonic() >= deadline:
                held = f' by pid {owner[1]}' if owner and owner[1] else ''
                raise LockTimeout(f'{path} is still locked{held} after {wait:g}s')
            time.sleep(poll)
            continue
        with os.fdopen(fd, 'w', encoding='utf-8') as fh:
            fh.write(token)
        break
    try:
        yield path
    finally:
        try:
            if path.read_text(encoding='utf-8') == token:
                path.unlink()
        except OSError:
            pass
