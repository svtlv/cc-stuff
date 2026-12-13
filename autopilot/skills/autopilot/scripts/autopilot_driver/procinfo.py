"""Process facts: the agent host of this process, the start token and the command line of a
pid, the PowerShell command of Windows, a child that outlives a killed parent."""
import contextlib
import os
import shutil
import subprocess
import sys
import tempfile

from . import hostenv

ON_WINDOWS = os.name == 'nt'


def detect_host():
    """Best-effort hint about the agent host running this script.

    The facts of each host are in `hostenv.HOSTS`. It reads the launcher environment, so it runs
    before `hostenv.clean_env()` removes the session variables.
    """
    name = next((host.name for host in hostenv.HOSTS if hostenv.any_set(host.markers)), 'unknown')
    offline = any(hostenv.any_set(host.no_network) for host in hostenv.HOSTS)
    sandboxed = offline or any(hostenv.any_set(host.sandbox) for host in hostenv.HOSTS)
    return {'name': name, 'sandboxed': sandboxed, 'network_disabled': offline}


def alive_by_api(pid):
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


def win_start_time(pid):
    """The creation time of a Windows process (100 ns ticks as text); None when unknown."""
    try:
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        handle = kernel32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return None
        try:
            times = [wintypes.FILETIME() for _ in range(4)]  # creation, exit, kernel, user
            if not kernel32.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
                return None
            return str((times[0].dwHighDateTime << 32) | times[0].dwLowDateTime)
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return None


def linux_start_token(pid, proc='/proc'):
    """The boot id and the start tick of a Linux process as text; None when they cannot be read.
    The start time that ps prints is not fixed there: it moves when the clock is set."""
    try:
        with open(f'{proc}/sys/kernel/random/boot_id', 'rb') as fh:
            boot = fh.read().decode('ascii').strip()
        with open(f'{proc}/{pid}/stat', 'rb') as fh:
            stat = fh.read()
        # field 22; the name in field 2 can hold spaces and brackets, so count after its end
        tick = stat[stat.rindex(b')') + 1:].split()[19].decode('ascii')
    except (OSError, ValueError, IndexError):
        return None
    return f'{boot}:{tick}'


def process_token(pid):
    """The start of process pid as text: it tells the process from a later one that got
    the same pid (after a reboot). None when it cannot be read."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return None
    if os.name == 'nt':
        return win_start_time(pid)
    if sys.platform.startswith('linux'):
        return linux_start_token(pid)
    # one fixed format: the token of a process must not change with the reader's locale or zone
    env = dict(os.environ, LC_ALL='C', TZ='UTC')
    try:
        res = subprocess.run(['ps', '-o', 'lstart=', '-p', str(pid)], capture_output=True,
                             text=True, timeout=5, env=env, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    out = ' '.join(res.stdout.split())
    return out if res.returncode == 0 and out else None


def read_output(argv, env=None):
    """(exit code, stdout) of a short command; (None, '') when it cannot run."""
    no_window = {'creationflags': 0x08000000} if ON_WINDOWS else {}  # CREATE_NO_WINDOW
    try:
        res = subprocess.run(argv, capture_output=True, text=True, encoding='utf-8', env=env,
                             errors='replace', timeout=15, stdin=subprocess.DEVNULL, **no_window)
    except (OSError, subprocess.SubprocessError):
        return None, ''
    return res.returncode, res.stdout


def process_command(pid):
    """The command line of process pid, or None when it cannot be read."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return None
    if pid <= 0:
        return None
    if ON_WINDOWS:
        argv, env = powershell_command(
            f'(Get-CimInstance Win32_Process -Filter "ProcessId={pid}").CommandLine')
    else:
        argv, env = ['ps', '-p', str(pid), '-ww', '-o', 'command='], None
    code, out = read_output(argv, env=env)
    return out.strip() or None if code == 0 else None


def process_list():
    """(pid, command line) of every process, one line each; None when they cannot be read."""
    if ON_WINDOWS:
        argv, env = powershell_command(
            'Get-CimInstance Win32_Process | ForEach-Object '
            '{ "$($_.ProcessId) $($_.CommandLine -replace \'[\\r\\n]+\', \' \')" }')
    else:
        argv, env = ['ps', '-A', '-ww', '-o', 'pid=,command='], None
    code, out = read_output(argv, env=env)
    if code != 0:
        return None
    found = []
    for line in out.splitlines():
        pid, _, command = line.strip().partition(' ')
        if pid.isdigit():
            found.append((int(pid), command.strip()))
    return found or None


_OWN_TOKEN = None


def own_token():
    """process_token of this process, read once."""
    global _OWN_TOKEN
    if _OWN_TOKEN is None:
        _OWN_TOKEN = process_token(os.getpid())
    return _OWN_TOKEN


# the shell waits for one line, then becomes the command: the same pid and the same start token. The
# end of the pipe with no line (the parent is dead) ends it, and the command never runs
GATE = ['/bin/sh', '-c', 'read -r go && exec "$@" </dev/null', 'sh']


def found_by_child(kwargs):
    """The path of the command as the child finds it, or None. A relative PATH entry or command
    name counts from the folder of the child (`cwd`), not from the one of this process."""
    command, cwd = kwargs['args'][0], kwargs.get('cwd')
    path = (kwargs.get('env') or os.environ).get('PATH')
    if cwd:
        cwd = os.fspath(cwd)
        if os.sep in command and not os.path.isabs(command):
            command = os.path.join(cwd, command)
        if path is not None:
            path = os.pathsep.join(entry if os.path.isabs(entry) else os.path.join(cwd, entry)
                                   for entry in path.split(os.pathsep))
    return shutil.which(command, path=path)


def gated(kwargs):
    """The Popen arguments that start the command behind GATE, or None: on Windows, and for a
    command that does not exist (Popen gives its error)."""
    if ON_WINDOWS or found_by_child(kwargs) is None:
        return None
    return dict(kwargs, args=GATE + kwargs['args'], stdin=subprocess.PIPE)


def run_child(kwargs, timeout, started, released=lambda: None):
    """subprocess.run of a child that must finish its work when its parent is killed: (exit
    code, stdout, stderr). Its output goes to temp files, not pipes, because the pipe of a dead
    parent ends the child with SIGPIPE at its next write. started(pid) runs right after the
    start; when it raises, the child is stopped. The command waits for the end of started (`gated`;
    not on Windows), so a parent that dies before it stored the pid leaves no unknown child at
    work. released() runs when the command may work.
    """
    gate = gated(kwargs)
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(**(gate or kwargs), stdout=out, stderr=err)
        try:
            started(proc.pid)
            if gate:
                with contextlib.suppress(BrokenPipeError), proc.stdin as pipe:
                    pipe.write(b'go\n')
            released()
            proc.wait(timeout=timeout)
        except BaseException:
            proc.kill()
            proc.wait()
            if proc.stdin:
                proc.stdin.close()
            raise

        def text(fh):
            fh.seek(0)
            return fh.read().decode('utf-8', 'replace').replace('\r\n', '\n')
        return proc.returncode, text(out), text(err)
