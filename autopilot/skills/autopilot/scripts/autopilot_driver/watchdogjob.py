"""The user job of the watchdog (Story 8), behind a fence.

The watchdog restarts lost supervisors. A user job (launchd, systemd or the Windows Task
Scheduler) keeps it alive, one job for each state root. A job outlives the process that made
it, so a test or a throwaway state folder must never make one.

The fence is `auto_start_allowed(root)`. It fails closed: no job for a state root in a temp
folder, none with the test-only switch `AUTOPILOT_WATCHDOG=off`, and none on an error.

Only the functions here call the job manager for the watchdog, or write or remove its job file.
Each one calls `require_allowed(root)` first, so no caller can go around the fence.

A watchdog process has its own fence, `require_run_allowed(root)`: with the switch, it works on a
state root in a temp folder only. So a test can run one, and no test can resume a live session.
"""
import hashlib
import os
import tempfile
from pathlib import Path

from . import common, jobs

SWITCH = 'AUTOPILOT_WATCHDOG'  # test only: any value switches the watchdog off
LABEL_PREFIX = 'autopilot-watchdog-'
MANAGERS = {'darwin': 'launchctl', 'linux': 'systemctl', 'windows': 'schtasks'}

TEMP_VARS = ('TMPDIR', 'TEMP', 'TMP')
TEMP_PARENTS = ('LOCALAPPDATA', 'SystemRoot')  # Windows: the folders that hold a Temp folder
FIXED_TEMP = ('/tmp', '/var/tmp', '/var/folders',
              '/private/tmp', '/private/var/tmp', '/private/var/folders')


class Fenced(Exception):
    """The fence forbids a watchdog for this state root."""


def temp_folders():
    """The temp folders of this user and of the system."""
    found = [tempfile.gettempdir(), *FIXED_TEMP]
    found += [os.environ[name] for name in TEMP_VARS if os.environ.get(name)]
    found += [os.path.join(os.environ[name], 'Temp') for name in TEMP_PARENTS
              if os.environ.get(name)]
    return found


def _forms(path):
    """The parts of a path, as given and with its links resolved, in one letter case."""
    return {Path(form.casefold()).parts
            for form in (os.path.abspath(path), os.path.realpath(path))}


def in_temp(root):
    """True when `root` is a temp folder or lies in one, by its name or through a link."""
    temps = {form for folder in temp_folders() for form in _forms(folder)}
    return any(form[:len(temp)] == temp for form in _forms(root) for temp in temps)


def auto_start_allowed(root):
    """True when the state root `root` can have a watchdog and its job. Each doubt gives False."""
    try:
        return not os.environ.get(SWITCH) and os.path.isabs(root) and not in_temp(root)
    except Exception:  # fail closed: no watchdog is better than one for a wrong folder
        return False


def require_allowed(root):
    if not auto_start_allowed(root):
        raise Fenced(f'no watchdog job for the state root {root}: it is in a temp folder, '
                     'or the watchdog is off')


def require_run_allowed(root):
    if os.environ.get(SWITCH) and not in_temp(root):
        raise Fenced(f'no watchdog for the state root {root}: the watchdog is off')


def label(root):
    """The job label of a state root."""
    path = os.path.normcase(os.path.realpath(root))
    return LABEL_PREFIX + hashlib.sha256(path.encode('utf-8', 'surrogatepass')).hexdigest()[:10]


def job_file(root):
    """The plist, unit or task XML of the job, or None on a system with no job manager."""
    kind, name = jobs.system(), label(root)
    if kind == 'darwin':
        return Path.home() / 'Library/LaunchAgents' / f'{name}.plist'
    if kind == 'linux':
        config = os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config'
        return Path(config) / 'systemd/user' / f'{name}.service'
    if kind == 'windows':
        return Path(root) / 'watchdog' / f'{name}.xml'
    return None


def run_manager(root, *args):
    """Call the job manager of this system: (exit code, output), like `common.run_quiet`."""
    require_allowed(root)
    manager = MANAGERS.get(jobs.system())
    if manager is None:
        return None, 'this system has no job manager'
    return common.run_quiet([manager, *args])


def write_job_file(root, data):
    """Write the job file. Returns its path, or None on a system with no job manager."""
    require_allowed(root)
    path = job_file(root)
    if path is not None:
        common.atomic_write(path, data)
    return path


def remove_job_file(root):
    """Remove the job file. Best effort, no error when it is gone."""
    require_allowed(root)
    path = job_file(root)
    if path is not None:
        jobs.remove_file(path)
