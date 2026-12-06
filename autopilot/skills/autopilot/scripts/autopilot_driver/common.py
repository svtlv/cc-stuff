"""Shared constants, JSON files, processes, Git and state folders."""
import contextlib
import csv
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

from .patterns import (  # noqa: F401
    TS_RE, is_generated_wrapper, wrapper_version, WRAPPER_MARKER, WRAPPER_VERSION)
from .procinfo import (  # noqa: F401
    detect_host, own_token, process_token, run_child)

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None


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


def crash_point(name):
    """Test-only: end the process like SIGKILL (no finally, no lock release) at this point.

    The kill matrix sets AUTOPILOT_CRASH_AT to one point name; without it this does nothing.
    """
    if os.environ.get('AUTOPILOT_CRASH_AT') == name:
        for stream in (sys.stdout, sys.stderr):
            with contextlib.suppress(OSError, ValueError):
                stream.flush()
        os._exit(137)


def fsync_file(fh):
    """Flush fh to the disk: F_FULLFSYNC on macOS, where a plain fsync stops at the drive cache."""
    fh.flush()
    if getattr(fcntl, 'F_FULLFSYNC', None) is not None:
        try:
            fcntl.fcntl(fh.fileno(), fcntl.F_FULLFSYNC)
            return
        except OSError:
            pass
    os.fsync(fh.fileno())


def fsync_dir(folder):
    """Make a new entry or a rename in folder durable. Windows has no folder fsync: skipped
    there, and also when the folder cannot be opened."""
    if WINDOWS:
        return
    try:
        fd = os.open(str(folder), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def make_dirs(path):
    """Create path and every missing parent; fsync the parent of each new level, so a power loss
    cannot remove a new folder whose files were synced."""
    path = Path(path)
    missing, level = [], path
    while not level.is_dir() and level.parent != level:
        missing.append(level)
        level = level.parent
    for level in reversed(missing):
        try:
            level.mkdir()
        except FileExistsError:
            if not level.is_dir():
                raise
        fsync_dir(level.parent)
    return path


def atomic_write(path, data):
    """Replace path with data (text or bytes): a kill or a power loss leaves the old or the new
    content, never an empty or torn file. A synced hidden temp file, os.replace, a synced folder."""
    path = Path(path)
    make_dirs(path.parent)
    raw = data.encode('utf-8') if isinstance(data, str) else data
    tmp = path.with_name(f'.{path.name}.{os.getpid()}.{threading.get_ident()}.tmp')
    try:
        with open(tmp, 'wb') as fh:
            fh.write(raw)
            fsync_file(fh)
        crash_point('state-write.tmp')
        for attempt in range(10):
            try:
                os.replace(tmp, path)
                break
            except PermissionError:
                # Windows readers and virus scanners can briefly hold the previous state file.
                if not WINDOWS or attempt == 9:
                    raise
                time.sleep(0.02)
    except BaseException:
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise
    crash_point('state-write.renamed')
    fsync_dir(path.parent)


def write_json(path, data):
    atomic_write(path, json.dumps(data, ensure_ascii=False, indent=1))


def write_text_atomic(path, text):
    """A state text file, written like write_json: the old or the new text after a kill."""
    atomic_write(path, text)


def _repair_tail(path):
    """End a log at a full line: a torn last line (a writer killed in it) is cut back to the last
    newline; a complete record that only lost its newline gets it back."""
    try:
        fh = open(path, 'r+b')
    except FileNotFoundError:
        return
    with fh:
        end = fh.seek(0, os.SEEK_END)
        fh.seek(max(0, end - 1))
        if not end or fh.read(1) == b'\n':
            return
        pos = end
        while pos > 0:
            start = max(0, pos - 65536)
            fh.seek(start)
            cut = fh.read(pos - start).rfind(b'\n')
            if cut >= 0:
                pos = start + cut + 1
                break
            pos = start
        fh.seek(pos)
        try:
            whole = isinstance(json.loads(fh.read().decode('utf-8')), dict)
        except ValueError:
            whole = False
        if whole:
            fh.seek(0, os.SEEK_END)
            fh.write(b'\n')
        else:
            fh.truncate(pos)
        fsync_file(fh)


def append_jsonl(path, obj):
    """Append obj as one line of a JSON-lines log, durably, under the log's lock (<log>.lock):
    a torn last line is repaired first, so the log never keeps a bad line in its middle."""
    path = Path(path)
    make_dirs(path.parent)
    line = (json.dumps(obj, ensure_ascii=False) + '\n').encode('utf-8')
    with file_lock(path.with_name(path.name + '.lock')):
        _repair_tail(path)
        with open(path, 'ab') as fh:
            fh.write(line)
            fsync_file(fh)


def read_jsonl(path, tail=None):
    """Every JSON object of a log, in order. A torn or bad line is skipped, also one cut inside a
    UTF-8 character. tail: read only about the last tail bytes (the first part line is dropped)."""
    try:
        with open(path, 'rb') as fh:
            start = max(0, fh.seek(0, os.SEEK_END) - tail) if tail else 0
            fh.seek(start)
            raw = fh.read()
    except OSError:
        return []
    lines = raw.split(b'\n')
    out = []
    for line in lines[1:] if start else lines:
        try:
            obj = json.loads(line.decode('utf-8', 'replace'))
        except ValueError:
            continue
        if isinstance(obj, dict):
            out.append(obj)
    return out


# a detached supervisor has no console: without this flag every console program it starts
# (git, tasklist, codex ...) opens a window of its own for a moment
CREATE_NO_WINDOW = 0x08000000
NO_WINDOW = {'creationflags': CREATE_NO_WINDOW} if WINDOWS else {}


def run_quiet(argv, timeout=15, cwd=None, env=None, stderr=True, label=None):
    """(exit code, output); stderr=False leaves the diagnostics out of an output to parse,
    stderr='on-failure' keeps them only when the command exits with a non-zero code.

    label: a child that finishes its work when this process is killed (run_child). Each
    CHILD_WATCH callable learns its pid at the start, then comes crash point proc.<label>.started.
    """
    kwargs = dict(command_kwargs(argv), cwd=cwd, env=env, stdin=subprocess.DEVNULL, **NO_WINDOW)
    try:
        if label:
            code, out, err = run_child(kwargs, timeout, lambda pid: child_started(label, pid))
        else:
            res = subprocess.run(**kwargs, capture_output=True, text=True, encoding='utf-8',
                                 errors='replace', timeout=timeout)
            code, out, err = res.returncode, res.stdout, res.stderr
        keep = code != 0 if stderr == 'on-failure' else stderr
        return code, (out + (err if keep else '')).strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return None, str(exc)


def powershell_command(script):
    """(argv, env) that run a PowerShell `script` on Windows.

    `pwsh` (PowerShell 7) runs it when it exists. Else `powershell` (Windows PowerShell 5.1)
    runs it with `PSModulePath` removed: a value that PowerShell 7 set hides the modules of 5.1,
    so cmdlets such as Get-CimInstance fail. env is None when the environment stays as it is.
    """
    flags = ['-NoProfile', '-NonInteractive', '-Command', script]
    if shutil.which('pwsh'):
        return ['pwsh'] + flags, None
    env = {k: v for k, v in os.environ.items() if k.upper() != 'PSMODULEPATH'}
    return ['powershell'] + flags, env


CHILD_WATCH = []  # callables(label, pid): Journal.step puts one here while its do() runs


def child_started(label, pid):
    for note in list(CHILD_WATCH):
        note(label, pid)
    crash_point(f'proc.{label}.started')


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
        make_dirs(path)
    return path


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
    append_jsonl(Path(sdir) / 'decisions.jsonl',
                 {'t': time.strftime('%Y-%m-%d %H:%M:%S'), **entry})


class LockTimeout(TimeoutError):
    """file_lock waited longer than its wait time."""


_held = threading.local()


def held_locks():
    """The lock files (file_lock) that this thread holds now, in the order it took them."""
    return list(getattr(_held, 'paths', ()))


def lock_owner(path):
    """(raw text, pid, start time, process token) of a lock file; None when it does not exist."""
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
    return raw, data.get('pid'), data.get('started') or mtime, data.get('proc')


def owner_gone(pid, token):
    """The owner of a lock has exited, or its live pid now belongs to another process (a pid
    used again after a reboot). Without a token to compare, only the pid counts."""
    if not pid_alive(pid):
        return True
    current = process_token(pid) if token else None
    return bool(current) and current != token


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

    The file is made with O_EXCL and holds the owner pid, its process start token and the start
    time. A lock older than stale seconds is taken over only when its owner process has exited
    (or its pid belongs to another process now), so a slow owner (a long push) keeps it. An
    empty or torn lock file counts from its change time. Raises LockTimeout after wait seconds.
    The lock is not reentrant. AUTOPILOT_LOCK_STALE (test-only) sets the stale time.
    """
    path = Path(path)
    wait = LOCK_WAIT_S if wait is None else wait
    stale = LOCK_STALE_S if stale is None else stale
    if os.environ.get('AUTOPILOT_LOCK_STALE'):
        stale = float(os.environ['AUTOPILOT_LOCK_STALE'])
    make_dirs(path.parent)
    token = json.dumps({'pid': os.getpid(), 'proc': own_token(), 'thread': threading.get_ident(),
                        'started': time.time(), 'id': secrets.token_hex(4)})
    deadline, next_check = time.monotonic() + wait, 0
    while True:
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except (FileExistsError, PermissionError) as exc:
            if isinstance(exc, PermissionError) and not WINDOWS:
                raise  # on Windows it means: the lock file is being removed right now
            owner = lock_owner(path)
            if owner:
                raw, pid, started, proc = owner
                if time.time() - started > stale and time.monotonic() >= next_check:
                    next_check = time.monotonic() + 1  # owner_gone starts ps: not at each poll
                    if owner_gone(pid, proc) and _take_over(path, raw):
                        continue
            if time.monotonic() >= deadline:
                held = f' by pid {owner[1]}' if owner and owner[1] else ''
                raise LockTimeout(f'{path} is still locked{held} after {wait:g}s')
            time.sleep(poll)
            continue
        with os.fdopen(fd, 'w', encoding='utf-8') as fh:
            fh.write(token)
        break
    _held.paths = held_locks() + [path]
    try:
        yield path
    finally:
        _held.paths = [p for p in held_locks() if p is not path]
        try:
            if path.read_text(encoding='utf-8') == token:
                path.unlink()
        except OSError:
            pass
