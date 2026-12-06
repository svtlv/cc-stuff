"""Process facts: the agent host of this process, the start token of a pid, a child that
outlives a killed parent."""
import os
import subprocess
import tempfile


# environment of the host agent's own session: never inherited by the runner's children,
# so a nested claude/codex does not think it runs inside the host's session or sandbox
HOST_SESSION_VARS = ('CLAUDECODE', 'CLAUDE_CODE_ENTRYPOINT', 'CLAUDE_CODE_SESSION_ID',
                     'CODEX_THREAD_ID', 'CODEX_SANDBOX', 'CODEX_SANDBOX_NETWORK_DISABLED',
                     'GEMINI_CLI', 'OPENCODE')


def detect_host():
    """Best-effort hint about the agent host running this script."""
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


def process_token(pid):
    """The start time of process pid as text: it tells the process from a later one that got
    the same pid (after a reboot). None when it cannot be read."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return None
    if os.name == 'nt':
        return win_start_time(pid)
    # one fixed format: the token of a process must not change with the reader's locale or zone
    env = dict(os.environ, LC_ALL='C', TZ='UTC')
    try:
        res = subprocess.run(['ps', '-o', 'lstart=', '-p', str(pid)], capture_output=True,
                             text=True, timeout=5, env=env, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    out = ' '.join(res.stdout.split())
    return out if res.returncode == 0 and out else None


_OWN_TOKEN = {}


def own_token():
    """process_token of this process, read once."""
    pid = os.getpid()
    if pid not in _OWN_TOKEN:
        _OWN_TOKEN[pid] = process_token(pid)
    return _OWN_TOKEN[pid]


def run_child(kwargs, timeout, started):
    """subprocess.run of a child that must finish its work when its parent is killed: (exit
    code, stdout, stderr). Its output goes to temp files, not pipes, because the pipe of a dead
    parent ends the child with SIGPIPE at its next write. started(pid) runs right after the
    start; when it raises, the child is stopped.
    """
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(**kwargs, stdout=out, stderr=err)
        try:
            started(proc.pid)
            proc.wait(timeout=timeout)
        except BaseException:
            proc.kill()
            proc.wait()
            raise

        def text(fh):
            fh.seek(0)
            return fh.read().decode('utf-8', 'replace').replace('\r\n', '\n')
        return proc.returncode, text(out), text(err)
