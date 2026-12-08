"""Start the supervisor as a user job, outside the chat that asked for it (Story 1).

The host (Orca) can end every process that a chat started. So the launcher asks the service
manager of the user to start the supervisor, and it falls back to a plain detached start.

Settled rules (Story 1, answers 1 and 3 and the decisions list):

| System  | First try                      | Second try                | Last try                 |
|---------|--------------------------------|---------------------------|--------------------------|
| macOS   | LaunchAgent plist, `bootstrap` | `launchctl submit`        | detached `Popen`         |
| Linux   | `systemd-run --user`           | -                         | detached `Popen`         |
| Windows | `Popen` with a job breakaway   | -                         | plain detached `Popen`   |

- The plist sets `AbandonProcessGroup` and no `KeepAlive`: launchd never kills the runner when
  the supervisor exits, and it never restarts the supervisor. `KillMode=process` does the same
  for systemd.
- The clean environment reaches the supervisor in one of two ways. Where the launcher starts the
  process itself (`popen`, the Windows breakaway) it passes `env=` to `Popen`: no file holds a
  secret there, because a mode 0600 file is not private on Windows. Where a service manager
  starts the process (`launchd`, `launchctl-submit`, `systemd-run`) the launcher writes the clean
  environment to `<session>/supervisor.env` (mode 0600, created with `O_EXCL`), and the
  supervisor loads and deletes the file. No secret appears in a plist, a unit property, argv or
  `ps`. The plist is deleted right after `bootstrap`.
- Every method puts `--launch-method` and `--launch-label` on argv. These are not secret, so the
  supervisor knows its own method when it has no file (the `popen` fallback).
- A manager can accept a job and fail it later. The caller sees that through `Job.poll()`, calls
  `Job.stop()` (which removes the job and the env file) and tries once with `force='popen'`.

`AUTOPILOT_LAUNCH_METHOD=popen` forces the plain start. It is a test hook, not a user setting:
tests set it, so no test calls a real `launchctl`.

This module starts processes and reads `state.json` only. It imports nothing but `common` and
`hostenv` from the package.
"""
import contextlib
import json
import os
import plistlib
import re
import secrets
import shutil
import subprocess
import sys
from pathlib import Path

from . import common, hostenv

LAUNCH_METHOD_ENV = 'AUTOPILOT_LAUNCH_METHOD'
ENV_FILE = 'supervisor.env'
PLIST_FILE = 'supervisor.plist'

# the methods, in the order a launch tries them on each system
METHODS = ('launchd', 'launchctl-submit', 'systemd-run', 'job-breakaway', 'popen')
MANAGER_METHODS = ('launchd', 'launchctl-submit', 'systemd-run')

# Windows creation flags (the constants of `subprocess` exist on Windows only)
CREATE_NEW_PROCESS_GROUP = 0x00000200
DETACHED_PROCESS = 0x00000008
CREATE_BREAKAWAY_FROM_JOB = 0x01000000
# a detached start outside the job object of the chat
BREAKAWAY = CREATE_NEW_PROCESS_GROUP | DETACHED_PROCESS | CREATE_BREAKAWAY_FROM_JOB

_LABEL_CHARS = re.compile(r'[^A-Za-z0-9_.-]+')


def system():
    """`darwin`, `linux`, `windows` or `other`. Tests patch this one place."""
    if common.WINDOWS:
        return 'windows'
    if sys.platform == 'darwin':
        return 'darwin'
    if sys.platform.startswith('linux'):
        return 'linux'
    return 'other'


def preferred_method(which=None):
    """The method a new launch would try first, from the tools found. Starts nothing.

    A tool can be present and still fail (for example `systemd-run` with no user bus), so the
    method that a session recorded is the real one.
    """
    which = which or shutil.which
    kind = system()
    if kind == 'darwin' and which('launchctl'):
        return 'launchd'
    if kind == 'linux' and which('systemd-run'):
        return 'systemd-run'
    if kind == 'windows':
        return 'job-breakaway'
    return 'popen'


def make_label(sdir):
    """A label that is unique per launch: a resume of one session never meets an old job."""
    name = _LABEL_CHARS.sub('-', Path(sdir).name).strip('-') or 'session'
    return f'autopilot-{name}-{secrets.token_hex(3)}'


def remove_file(path):
    try:
        os.unlink(path)
    except OSError:
        pass


def write_private(path, data):
    """Create `path` with mode 0600; an old file is replaced. `data` is bytes."""
    remove_file(path)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'wb') as handle:
        handle.write(data)


def write_env_file(sdir, env):
    """Write the clean environment to `<sdir>/supervisor.env` (mode 0600). Returns the path."""
    path = Path(sdir) / ENV_FILE
    write_private(path, json.dumps(dict(env), ensure_ascii=False).encode('utf-8'))
    return path


def supervise_argv(argv, method, label, env_file=None):
    """The plain supervisor command plus the launch options of one method."""
    out = [str(a) for a in argv]
    if env_file is not None:
        out += ['--env-file', str(env_file)]
    return out + ['--launch-method', method, '--launch-label', label]


def user_domain():
    return f'gui/{os.getuid()}'


class Job:
    """The handle of a started supervisor: `method`, `label`, `pid`, `poll()` and `stop()`.

    A `Popen` handle uses its process. A manager job has no pid until the supervisor registers
    it in `state.json`; until then `poll()` asks the manager.
    """

    def __init__(self, method, label, sdir, proc=None, env_file=None, attempts=None):
        self.method = method
        self.label = label
        self.sdir = Path(sdir)
        self.proc = proc
        self.env_file = Path(env_file) if env_file else None
        self.attempts = list(attempts or [])  # [(method, reason)] of the methods that failed

    @property
    def pid(self):
        """The pid of the supervisor, or None while a manager job has not registered it."""
        if self.proc is not None:
            return self.proc.pid
        state = common.read_json(self.sdir / 'state.json', {}) or {}
        pid = state.get('pid')
        if state.get('status') != 'starting' and isinstance(pid, int) and pid > 0:
            return pid
        return None

    def poll(self):
        """None while the job runs, else an exit code (0 when only "gone" is known)."""
        if self.proc is not None:
            return self.proc.poll()
        pid = self.pid
        if pid is not None:
            return None if common.pid_alive(pid) else 0
        return None if self.manager_alive() else 0

    def manager_alive(self):
        """Ask the manager about a job that has no pid yet; when it cannot say, the job lives."""
        if self.method in ('launchd', 'launchctl-submit'):
            code, out = common.run_quiet(['launchctl', 'print', f'{user_domain()}/{self.label}'])
            if code is None:
                return True
            if code != 0:
                return False  # the manager does not know the job
            # a job that ran and ended stays loaded, with its last exit code; a job that has
            # not started yet has none, and counts as alive
            return not ('state = not running' in out and 'last exit code' in out
                        and '(never exited)' not in out)
        if self.method == 'systemd-run':
            code, out = common.run_quiet(['systemctl', '--user', 'is-active', self.label],
                                         stderr=False)
            if code is None:
                return True
            lines = out.split()
            return bool(lines) and lines[0] in ('active', 'activating', 'reloading')
        return True

    def stop(self):
        """End the job and delete the env file. Best effort, no raise."""
        try:
            if self.proc is not None:
                if self.proc.poll() is None:
                    common.kill_tree(self.proc.pid, graceful=False)
            elif self.method == 'launchd':
                common.run_quiet(['launchctl', 'bootout', f'{user_domain()}/{self.label}'])
            elif self.method == 'launchctl-submit':
                common.run_quiet(['launchctl', 'remove', self.label])
            elif self.method == 'systemd-run':
                stop_systemd_unit(self.label)
        except Exception:  # a stop that fails must not hide the reason for the stop
            pass
        if self.env_file is not None:
            remove_file(self.env_file)


def release_job(method, label):
    """The supervisor's last step: remove its own job from the manager. Best effort, no raise.

    `systemd-run` needs nothing (`--collect`), and the plain methods have no job.
    """
    try:
        if method == 'launchd':
            common.run_quiet(['launchctl', 'bootout', f'{user_domain()}/{label}'])
        elif method == 'launchctl-submit':
            common.run_quiet(['launchctl', 'remove', label])
    except Exception:
        pass


def load_launch_env(env_file, method, label):
    """The clean environment from the env file of a manager start, which deletes the file.

    A manager can start the job again after the file is gone (a `launchctl submit` restart).
    That start has nothing to run: it removes its job and exits with 0 and no run.
    """
    env = hostenv.load_env_file(env_file)
    if env is None:
        release_job(method, label)
        sys.exit(0)
    return env


def reexec_supervisor(sdir, method, label, env):
    """POSIX: replace this process by a fresh supervisor that has the clean environment.

    A manager starts Python with a poor environment, and the package reads timing values at
    import. The exec makes the imports, the timing values and the process environment
    (`ps eww`, `/proc/<pid>/environ`) all show `env`. The pid stays, so the manager job keeps it.
    """
    argv = [sys.executable, str(common.SCRIPT), '_supervise', str(sdir),
            '--launch-method', method, '--launch-label', label]
    os.execve(sys.executable, argv, env)


def spawn(argv, cwd, log, env, **kwargs):
    """A detached `Popen` whose output goes to `log` (the child keeps its own handle)."""
    with open(log, 'ab') as handle:
        return subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                stdout=handle, stderr=subprocess.STDOUT, **kwargs)


def spawn_detached(argv, cwd, log, env):
    """Start argv with no job manager, for the watchdog; on Windows outside the job object of the
    chat, unless that job forbids it. Returns the process."""
    if system() == 'windows':
        with contextlib.suppress(OSError):
            return spawn(argv, cwd, log, env, creationflags=BREAKAWAY)
    return spawn(argv, cwd, log, env, **common.detach_kwargs())


def launch_launchd(argv, cwd, log, sdir, env):
    """macOS: a LaunchAgent plist loaded with `launchctl bootstrap`. Returns (Job, reason)."""
    label = make_label(sdir)
    env_file = None
    plist = Path(sdir) / PLIST_FILE
    try:
        env_file = write_env_file(sdir, env)
        command = supervise_argv(argv, 'launchd', label, env_file)
        write_private(plist, plistlib.dumps({
            'Label': label, 'ProgramArguments': command, 'WorkingDirectory': str(cwd),
            'StandardOutPath': str(log), 'StandardErrorPath': str(log),
            'RunAtLoad': True, 'AbandonProcessGroup': True}))
        code, out = common.run_quiet(['launchctl', 'bootstrap', user_domain(), str(plist)])
    except OSError as exc:
        code, out = None, str(exc)
    remove_file(plist)  # it holds no secret, and launchd has read it
    if code == 0:
        return Job('launchd', label, sdir, env_file=env_file), None
    # a timeout can follow an accepted job: remove it, so the fallback cannot start a second
    # supervisor for the same session
    common.run_quiet(['launchctl', 'bootout', f'{user_domain()}/{label}'])
    if env_file is not None:
        remove_file(env_file)
    return None, f'launchctl bootstrap failed: {out}'


def launch_submit(argv, cwd, log, sdir, env):
    """macOS: `launchctl submit` (no working directory: the supervisor changes it itself)."""
    label = make_label(sdir)
    env_file = None
    try:
        env_file = write_env_file(sdir, env)
        command = supervise_argv(argv, 'launchctl-submit', label, env_file)
        code, out = common.run_quiet(['launchctl', 'submit', '-l', label, '-o', str(log),
                                      '-e', str(log), '--', *command])
    except OSError as exc:
        code, out = None, str(exc)
    if code == 0:
        return Job('launchctl-submit', label, sdir, env_file=env_file), None
    common.run_quiet(['launchctl', 'remove', label])  # a half-made job must not stay
    if env_file is not None:
        remove_file(env_file)
    return None, f'launchctl submit failed: {out}'


def systemd_escape(text):
    """`systemd-run` expands `$` and `%` in its arguments: double them to keep them literal."""
    return str(text).replace('%', '%%').replace('$', '$$')


def stop_systemd_unit(label):
    common.run_quiet(['systemctl', '--user', 'stop', label])
    common.run_quiet(['systemctl', '--user', 'reset-failed', label])


def launch_systemd(argv, cwd, log, sdir, env):
    """Linux: a transient user service. `Type=exec` makes `systemd-run` wait for the exec."""
    if not shutil.which('systemd-run'):
        return None, 'systemd-run is not installed'
    label = make_label(sdir)
    env_file = None
    try:
        env_file = write_env_file(sdir, env)
        command = supervise_argv(argv, 'systemd-run', label, env_file)
        code, out = common.run_quiet(
            ['systemd-run', '--user', '--collect', f'--unit={label}', '--property=Type=exec',
             '--property=KillMode=process',
             f'--property=StandardOutput=append:{systemd_escape(log)}',
             '--', *map(systemd_escape, command)])
    except OSError as exc:
        code, out = None, str(exc)
    if code == 0:
        return Job('systemd-run', label, sdir, env_file=env_file), None
    stop_systemd_unit(label)  # a failed unit must not stay
    if env_file is not None:
        remove_file(env_file)
    return None, f'systemd-run failed: {out}'


def launch_breakaway(argv, cwd, log, sdir, env):
    """Windows: leave the job object of the chat. A job that forbids it raises `OSError`."""
    command = supervise_argv(argv, 'job-breakaway', '')
    try:
        proc = spawn(command, cwd, log, env, creationflags=BREAKAWAY)
    except OSError as exc:
        return None, f'the job forbids a breakaway: {exc}'
    return Job('job-breakaway', '', sdir, proc=proc), None


def launch_popen(argv, cwd, log, sdir, env):
    """Today's start: a detached `Popen` with `env=` passed directly and no env file."""
    command = supervise_argv(argv, 'popen', '')
    proc = spawn(command, cwd, log, env, **common.detach_kwargs())
    return Job('popen', '', sdir, proc=proc)


# the manager tries of each system, in order: (method, function)
TRIES = {
    'darwin': (('launchd', launch_launchd), ('launchctl-submit', launch_submit)),
    'linux': (('systemd-run', launch_systemd),),
    'windows': (('job-breakaway', launch_breakaway),),
}


def launch_job(argv, cwd, log, sdir, env, force=None):
    """Start `argv` (the plain `_supervise` command) as a job and return its `Job` handle.

    `env` is the clean environment. The handle's `attempts` lists the methods that failed
    first, as `(method, reason)`. `force='popen'` skips the manager methods (the retry after a
    job that died, and the test hook `AUTOPILOT_LAUNCH_METHOD=popen`).
    """
    force = force or os.environ.get(LAUNCH_METHOD_ENV)
    attempts = []
    if force != 'popen':
        for method, launcher in TRIES.get(system(), ()):
            job, reason = launcher(argv, cwd, log, sdir, env)
            if job is not None:
                job.attempts = attempts
                return job
            attempts.append((method, reason))
    job = launch_popen(argv, cwd, log, sdir, env)
    job.attempts = attempts
    return job
