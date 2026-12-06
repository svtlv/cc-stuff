"""Hold an idle-sleep assertion while a run is active (Story 1).

A laptop that goes to sleep stops the runner, and the limit retries stop with it. So the
supervisor asks the system not to sleep on its own while a run is active:

| System  | Assertion                                                                  |
|---------|----------------------------------------------------------------------------|
| macOS   | `caffeinate -i -w <supervisor pid>`                                        |
| Linux   | `systemd-inhibit --what=idle --mode=block ... tail --pid=<supervisor pid>` |
| Windows | `SetThreadExecutionState(ES_CONTINUOUS + ES_SYSTEM_REQUIRED)`              |

Settled rules (Story 1, answer 3 and the decisions list):

- Every helper ends when the supervisor ends, also after `SIGKILL` (`caffeinate -w`,
  `tail --pid`). On Windows the flag belongs to the thread, and it ends with the process.
- Linux takes the `idle` lock only. The epic names `idle:sleep`, but a `sleep` block lock also
  blocks `systemctl suspend` of the user, and the docs promise that a user sleep still works.
  The `idle` lock stops the automatic idle action and leaves a manual suspend and the lid
  close free. A desktop that suspends by its own timer, without the `idle` lock, can still sleep.
- The helpers start in their own session, so a stop of the runner does not reach them. On POSIX
  the whole group ends at `release()`: `systemd-inhibit` can hold its `tail` child.
- A guard is checked after the start. `Popen` can succeed while the helper exits at once (for
  example `logind` denies the lock), so the guard waits `GRACE_S` and then asks the helper. A
  helper that has exited is inactive, and `reason` keeps the exit code and the helper's message.
  On Windows a zero return value from `SetThreadExecutionState` means failure.
- No guard, and no error, when the tool is missing or the start fails. `describe()` says why.
- `SetThreadExecutionState` belongs to one thread: call `acquire()` and `release()` on the same
  (main) thread.

`AUTOPILOT_SLEEP_GUARD=off` starts no helper. It is a test hook, not a user setting: tests set
it, so a test never holds a real power assertion.

This module starts helper processes only. It imports `common` and `jobs` from the package.
"""
import os
import shutil
import signal
import subprocess
import tempfile
import time

from . import common, jobs

GUARD_ENV = 'AUTOPILOT_SLEEP_GUARD'
HOOK_REASON = 'off (test hook AUTOPILOT_SLEEP_GUARD)'
GRACE_S = 0.5     # how long a helper must live before the guard counts as active
STOP_WAIT_S = 2   # how long a helper gets to end after a signal
WHY = 'Autopilot run in progress'

# the flags of SetThreadExecutionState
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001

WINDOWS_TOOL = 'SetThreadExecutionState'


def set_execution_state(flags):
    """Windows: call `SetThreadExecutionState` for the calling thread. Returns the old state,
    and 0 when the call failed."""
    import ctypes
    function = ctypes.windll.kernel32.SetThreadExecutionState
    function.argtypes = [ctypes.c_uint32]
    function.restype = ctypes.c_uint32
    return function(flags)


def choose(pid, which=None):
    """The tool of this system, the helper command and why it cannot run: `(tool, argv, reason)`.

    `argv` is None for Windows (no helper process) and when a tool is missing. `reason` is None
    when the tool is available. Starts nothing.
    """
    which = which or shutil.which
    kind = jobs.system()
    if kind == 'windows':
        return WINDOWS_TOOL, None, None
    if kind == 'darwin':
        tool, needs = 'caffeinate', ('caffeinate',)
        argv = ['caffeinate', '-i', '-w', str(pid)]
    elif kind == 'linux':
        tool, needs = 'systemd-inhibit', ('systemd-inhibit', 'tail')
        argv = ['systemd-inhibit', '--what=idle', '--mode=block', '--who=autopilot',
                f'--why={WHY}', 'tail', f'--pid={pid}', '-f', '/dev/null']
    else:
        return None, None, 'no sleep guard for this system'
    for name in needs:
        if not which(name):
            return tool, None, f'{name} is not installed'
    return tool, argv, None


def availability(which=None):
    """What `doctor` shows: `{tool, available, reason}`. Starts nothing."""
    tool, _argv, reason = choose(os.getpid(), which)
    return {'tool': tool, 'available': tool is not None and reason is None, 'reason': reason}


def end_helper(proc):
    """End a helper and its group (it has its own session, so the group id is its pid)."""
    if proc.poll() is not None:
        return
    for sig, method in ((signal.SIGTERM, 'terminate'), (getattr(signal, 'SIGKILL', None), 'kill')):
        try:
            os.killpg(proc.pid, sig)
        except (OSError, AttributeError, TypeError):
            getattr(proc, method)()
        try:
            proc.wait(timeout=STOP_WAIT_S)
            return
        except subprocess.TimeoutExpired:
            continue


class SleepGuard:
    """The idle-sleep assertion of one supervisor: `acquire()`, `release()` and `describe()`."""

    def __init__(self, pid=None):
        self.pid = pid or os.getpid()
        self.tool = None
        self.active = False
        self.reason = None
        self.proc = None
        self.errors = None      # the file that holds the stderr of the helper
        self.windows = False    # True while SetThreadExecutionState is set

    def describe(self):
        """`{tool, active, reason}`; `reason` says why a guard is not active."""
        return {'tool': self.tool, 'active': self.active, 'reason': self.reason}

    def problem(self):
        """The event data when no guard holds and a reader should hear it, else None."""
        if self.active or self.reason in (None, HOOK_REASON):
            return None
        return {'tool': self.tool, 'active': False, 'reason': self.reason}

    def acquire(self):
        """Start the assertion. Never raises: a failure leaves `active` false with a `reason`."""
        if self.active:
            return self.describe()
        self.reason = None
        if os.environ.get(GUARD_ENV) == 'off':
            self.reason = HOOK_REASON
            return self.describe()
        try:
            self.tool, argv, self.reason = choose(self.pid)
            if self.reason is None and argv is None:
                self.hold_windows()
            elif self.reason is None:
                self.hold_helper(argv)
        except Exception as exc:  # a guard that fails must never stop the run
            self.release()
            self.reason = f'{self.tool or "sleep guard"} failed: {exc}'
        return self.describe()

    def hold_windows(self):
        try:
            result = set_execution_state(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
        except Exception as exc:  # no `windll`, or a call that raises
            self.reason = f'{WINDOWS_TOOL} failed: {exc}'
            return
        if not result:
            self.reason = f'{WINDOWS_TOOL} returned 0'
            return
        self.windows = True
        self.active = True

    def hold_helper(self, argv):
        self.errors = tempfile.TemporaryFile()
        try:
            self.proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                         stderr=self.errors, **common.detach_kwargs())
        except OSError as exc:
            self.reason = f'{self.tool} did not start: {exc}'
            self.close_errors()
            return
        time.sleep(GRACE_S)
        code = self.proc.poll()
        if code is None:
            self.active = True
            return
        self.reason = f'{self.tool} exited with code {code}'
        message = self.read_errors()
        if message:
            self.reason += f': {message}'
        self.release()

    def read_errors(self):
        """The first words of what the helper wrote to stderr (a short, one-line text)."""
        try:
            self.errors.seek(0)
            text = self.errors.read(400).decode('utf-8', 'replace')
        except (OSError, ValueError, AttributeError):
            return ''
        return ' '.join(text.split())

    def close_errors(self):
        errors, self.errors = self.errors, None
        if errors is not None:
            try:
                errors.close()
            except OSError:
                pass

    def release(self):
        """End the assertion. Safe to call twice, and when nothing was acquired."""
        self.active = False
        if self.windows:
            self.windows = False
            try:
                set_execution_state(ES_CONTINUOUS)
            except Exception:  # best effort: the flag also ends with the process
                pass
        proc, self.proc = self.proc, None
        if proc is not None:
            try:
                end_helper(proc)
            except Exception:  # best effort: the helper also ends with the supervisor
                pass
        self.close_errors()
