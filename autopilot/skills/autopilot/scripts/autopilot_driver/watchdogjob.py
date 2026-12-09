"""The start of the watchdog and its user job (Story 8), behind a fence.

The watchdog restarts lost supervisors. A user job keeps it alive, one job for each state root:

| System  | Job                                 | Restart after a kill        | Start at login  |
|---------|-------------------------------------|-----------------------------|-----------------|
| macOS   | LaunchAgent                         | `KeepAlive`                 | `RunAtLoad`     |
| Linux   | `systemd --user` unit               | `Restart=on-failure`        | `WantedBy`      |
| Windows | a task of the Task Scheduler        | it repeats each 5 minutes   | a logon trigger |
| else    | none: a detached process            | none                        | none            |

A normal end of the watchdog (code 0) gets no restart. On Windows the watchdog removes its task
at its idle end, because the task would start it again.

A session start calls `session_start`, and so do an armed wake-up (`wakeplan.arm`), `flow start` and
`flow next`. When no watchdog runs, that starts the detached `AP watchdog ensure`, which starts it.
The files, in the folder watchdog/ of the state root:

    job.json         how the watchdog was started: its Python, its driver and the plugin version
    env.json         the login environment: a job starts with a poor one. It holds no secret
    install.lock     held by `ensure`, by `AP watchdog stop` and at the idle end on Windows
    errors.json      the errors of the starts, each different one once, until a start works
    output.log       the output of the detached processes

A job outlives the process that made it, so a test or a throwaway state folder must never make
one.

The fence is `auto_start_allowed(root)`. It fails closed: no job for a state root in a temp
folder, none with the test-only switch `AUTOPILOT_WATCHDOG=off`, and none on an error.

Only the functions here start or end a watchdog, call the job manager for it, or write or remove
its job file. Each one calls `require_allowed(root)` first, so no caller can go around the fence.

A watchdog process has its own fence, `require_run_allowed(root)`: with the switch, it works on a
state root in a temp folder only. So a test can run one, and no test can resume a live session.
"""
import contextlib
import hashlib
import os
import plistlib
import re
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from xml.sax.saxutils import escape

from . import common, hostenv, jobs

SWITCH = 'AUTOPILOT_WATCHDOG'  # test only: any value switches the watchdog off
LABEL_PREFIX = 'autopilot-watchdog-'
MANAGERS = {'darwin': 'launchctl', 'linux': 'systemctl', 'windows': 'schtasks'}

TEMP_VARS = ('TMPDIR', 'TEMP', 'TMP')
TEMP_PARENTS = ('LOCALAPPDATA', 'SystemRoot')  # Windows: the folders that hold a Temp folder
FIXED_TEMP = ('/tmp', '/var/tmp', '/var/folders',
              '/private/tmp', '/private/var/tmp', '/private/var/folders')

# the login environment that env.json keeps: no name here holds a secret
ENV_NAMES = ('PATH', 'HOME', 'SHELL', 'LANG', 'AUTOPILOT_STATE_DIR', 'CLAUDE_CONFIG_DIR',
             'CODEX_HOME')
JOB_PATHS = ('python', 'driver')
DETACHED = 'detached'  # the method of a watchdog with no job
RUNS = 'it runs already'

INSTALL_WAIT_S = 120  # the longest wait for another ensure, or for a stop
START_WAIT_S = 20  # until a new watchdog holds the run lock
END_WAIT_S = 10  # until an old watchdog or its job is gone
POLL_S = 0.2
ERRORS_KEPT = 20


class Fenced(Exception):
    """The fence forbids a watchdog for this state root."""


class WatchdogError(Exception):
    """The watchdog does not start, or does not end."""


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


# --- the watchdog that runs

def home(root):
    """The folder of the watchdog in a state root."""
    return Path(root) / 'watchdog'


def run_lock(root):
    return home(root) / 'run.lock'


def owner(root):
    """(pid, start token) of the watchdog that runs, or None."""
    found = common.lock_owner(run_lock(root))
    return (found[1], found[3]) if found and not common.owner_gone(found[1], found[3]) else None


def end_watchdog(root):
    """End the watchdog that runs. The processes that it started go on."""
    require_allowed(root)
    found = owner(root)
    if found is None:
        return
    pid, token = found
    if token and common.process_token(pid) == token:  # never another process with its pid
        with contextlib.suppress(OSError):
            os.kill(pid, signal.SIGTERM)
    if not wait_for(lambda: owner(root) is None, END_WAIT_S):
        raise WatchdogError(f'the watchdog with the pid {pid} does not end')


def wait_for(test, seconds):
    """True when test() gives a true value in time."""
    deadline = time.monotonic() + seconds
    while not test():
        if time.monotonic() >= deadline:
            return False
        time.sleep(POLL_S)
    return True


# --- the job record

def console_python():
    """The Python of this process. Below pythonw.exe, which has no output: the python.exe."""
    path = Path(sys.executable)
    return str(path.with_name('python.exe')) if path.name.lower() == 'pythonw.exe' \
        else sys.executable


def plugin_version():
    """The version in the manifest of this plugin; None for a driver with no manifest."""
    for folder in ('.claude-plugin', '.codex-plugin'):
        manifest = common.read_json(common.SCRIPT.parents[3] / folder / 'plugin.json')
        if isinstance(manifest, dict) and manifest.get('version'):
            return str(manifest['version'])
    return None


def version_key(text):
    """The sort key of a version: an unknown one is the oldest."""
    return [int(number) for number in re.findall(r'\d+', str(text or ''))[:3]]


def own_job():
    """The job record of this driver."""
    return {'python': console_python(), 'driver': str(common.SCRIPT), 'version': plugin_version()}


def read_job(root):
    """The job record of the last start, or None."""
    job = common.read_json(home(root) / 'job.json')
    return job if isinstance(job, dict) and all(isinstance(job.get(name), str)
                                                for name in JOB_PATHS) else None


def outdated(job):
    """True when a start must not use this job record: none, a path is gone, or the plugin is
    newer. The record of an equal or a newer plugin stays."""
    return job is None or not all(os.path.isfile(job[name]) for name in JOB_PATHS) \
        or version_key(job.get('version')) < version_key(plugin_version())


def needs_ensure(root):
    """True when `ensure` has work: no watchdog runs, or it must be another one."""
    return outdated(read_job(root)) or owner(root) is None


# --- the login environment

def login_env(root):
    """What env.json holds."""
    env = dict(hostenv.clean_env(), AUTOPILOT_STATE_DIR=str(root))
    return {name: env[name] for name in ENV_NAMES if name in env}


def load_env(root):
    """Take env.json into the environment of this watchdog process."""
    values = common.read_json(home(root) / 'env.json')
    for name in ENV_NAMES if isinstance(values, dict) else ():
        if isinstance(values.get(name), str):
            os.environ[name] = values[name]
    os.environ['AUTOPILOT_STATE_DIR'] = str(root)  # also when the state folder was moved


# --- the errors of the starts

def start_errors(root):
    found = common.read_json(home(root) / 'errors.json')
    return [e for e in found if isinstance(e, dict)] if isinstance(found, list) else []


def last_error(root):
    """{t, error} of the last start that failed; None after a start that worked."""
    return (start_errors(root) or [None])[-1]


def note_error(root, exc):
    """Log an error of a start, each different one once. No error leaves this function."""
    with contextlib.suppress(Exception):
        text, known = f'{type(exc).__name__}: {exc}', start_errors(root)
        if all(e.get('error') != text for e in known):
            entry = {'t': time.strftime('%Y-%m-%d %H:%M:%S'), 'error': text}
            common.write_json(home(root) / 'errors.json', [*known, entry][-ERRORS_KEPT:])


# --- the job of each system

def job_file(root):
    """The plist, unit or task XML of the job, or None on a system with no job manager."""
    kind, name = jobs.system(), label(root)
    if kind == 'darwin':
        return Path.home() / 'Library/LaunchAgents' / f'{name}.plist'
    if kind == 'linux':
        config = os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config'
        return Path(config) / 'systemd/user' / f'{name}.service'
    if kind == 'windows':
        return home(root) / f'{name}.xml'
    return None


def run_manager(root, *args):
    """Call the job manager of this system: (exit code, output), like `common.run_quiet`."""
    require_allowed(root)
    manager = MANAGERS.get(jobs.system())
    if manager is None:
        return None, 'this system has no job manager'
    return common.run_quiet([manager, *args])


def write_job_file(root, data):
    """Write the job file, unless it has this data: macOS can tell the user about each new one.
    Returns its path, or None on a system with no job manager."""
    require_allowed(root)
    path = job_file(root)
    if path is not None:
        raw = data.encode('utf-8') if isinstance(data, str) else data
        with contextlib.suppress(OSError):
            if path.read_bytes() == raw:
                return path
        common.atomic_write(path, raw)
    return path


def remove_job_file(root):
    """Remove the job file. Best effort, no error when it is gone."""
    require_allowed(root)
    path = job_file(root)
    if path is not None:
        jobs.remove_file(path)


def command(root, job):
    """The command of the watchdog process."""
    return [job['python'], job['driver'], 'watchdog', 'run', '--root', str(root)]


# a plugin update can remove the driver: then the job ends with code 0, so launchd does not start
# it again and again until the next session start repairs it
ONLY_WHEN_THERE = '[ -x "$0" ] && [ -f "$1" ] || exit 0; exec "$0" "$@"'


def launch_agent(root, job):
    """The plist of macOS. AbandonProcessGroup keeps the supervisors alive."""
    return plistlib.dumps({
        'Label': label(root),
        'ProgramArguments': ['/bin/sh', '-c', ONLY_WHEN_THERE, *command(root, job)],
        'RunAtLoad': True, 'KeepAlive': {'SuccessfulExit': False}, 'AbandonProcessGroup': True})


def start_launchd(root, job):
    path = write_job_file(root, launch_agent(root, job))
    code, out = run_manager(root, 'bootstrap', jobs.user_domain(), str(path))
    return None if code == 0 else f'launchctl bootstrap failed: {out}'


def systemd_quote(text):
    return '"' + jobs.systemd_escape(text.replace('\\', '\\\\').replace('"', '\\"')) + '"'


def systemd_unit(root, job):
    """The unit of Linux. KillMode=process keeps the supervisors alive; with no driver (a plugin
    update removed it) the unit does not start."""
    return ('[Unit]\n'
            'Description=autopilot watchdog\n'
            f"ConditionPathExists={job['driver'].replace('%', '%%')}\n"
            '\n'
            '[Service]\n'
            f"ExecStart={' '.join(map(systemd_quote, command(root, job)))}\n"
            'Restart=on-failure\n'
            'RestartSec=10\n'
            'KillMode=process\n'
            '\n'
            '[Install]\n'
            'WantedBy=default.target\n')


def unit_name(root):
    return f'{label(root)}.service'


def start_systemd(root, job):
    write_job_file(root, systemd_unit(root, job))
    for args in (('daemon-reload',), ('enable', unit_name(root)), ('start', unit_name(root))):
        code, out = run_manager(root, '--user', *args)
        if code != 0:
            return f'systemctl {args[0]} failed: {out}'
    return None


# The settings are not the defaults of Windows, which stop a long task: no start on battery power,
# a stop at a change to battery power, an end after 72 hours, and a low priority that each run
# would inherit. The time trigger is the restart after a kill: a task that runs gets no second one.
TASK = """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>autopilot watchdog</Description>
  </RegistrationInfo>
  <Triggers>
    <TimeTrigger>
      <Repetition>
        <Interval>PT5M</Interval>
      </Repetition>
      <StartBoundary>2026-01-01T00:00:00</StartBoundary>
    </TimeTrigger>{logon}
  </Triggers>
  <Principals>
    <Principal id="Author">
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <StartWhenAvailable>true</StartWhenAvailable>
    <Priority>5</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{command}</Command>
      <Arguments>{arguments}</Arguments>
    </Exec>
  </Actions>
</Task>
"""
LOGON = """
    <LogonTrigger>
      <UserId>{user}</UserId>
    </LogonTrigger>"""


def task_xml(root, job, user=None):
    """The task of Windows, in UTF-16 as schtasks wants it; user: who starts it with a logon."""
    program, *arguments = command(root, job)
    return TASK.format(logon=LOGON.format(user=escape(user)) if user else '',
                       command=escape(program),
                       arguments=escape(subprocess.list2cmdline(arguments))).encode('utf-16')


def windows_user():
    """DOMAIN\\name of this user, or None."""
    names = [os.environ.get(name) for name in ('USERDOMAIN', 'USERNAME')]
    return '\\'.join(filter(None, names)) if names[1] else None


def start_task(root, job):
    """pythonw.exe runs the task: python.exe would open a console window."""
    pythonw = Path(job['python']).with_name('pythonw.exe')
    if not pythonw.is_file():
        return f'{pythonw} is missing'
    job, out = dict(job, python=str(pythonw)), ''
    for user in dict.fromkeys((windows_user(), None)):  # None: Windows refused the logon trigger
        path = write_job_file(root, task_xml(root, job, user))
        code, out = run_manager(root, '/Create', '/TN', label(root), '/XML', str(path), '/F')
        if code == 0:
            code, out = run_manager(root, '/Run', '/TN', label(root))
            return None if code == 0 else f'schtasks /Run failed: {out}'
    return f'schtasks /Create failed: {out}'


# the start of the job: (method, function). The function gives None, or why there is no job
STARTS = {'darwin': ('launchd', start_launchd), 'linux': ('systemd', start_systemd),
          'windows': ('schtasks', start_task)}


def unload(root):
    """Stop the job in the job manager; its file stays. Best effort. A Windows task stays: it has
    no process to stop but the watchdog itself."""
    kind = jobs.system()
    if kind == 'darwin':
        target = f'{jobs.user_domain()}/{label(root)}'
        run_manager(root, 'bootout', target)
        # launchctl does not wait for the end of the job, and a bootstrap before it fails
        wait_for(lambda: run_manager(root, 'print', target)[0] != 0, END_WAIT_S)
    elif kind == 'linux':
        run_manager(root, '--user', 'stop', unit_name(root))


def remove_job(root):
    """Remove the job and its file. Best effort. The watchdog of a Windows task goes on."""
    unload(root)
    kind = jobs.system()
    if kind == 'linux':
        run_manager(root, '--user', 'disable', unit_name(root))
    elif kind == 'windows':
        run_manager(root, '/Delete', '/TN', label(root), '/F')
    remove_job_file(root)
    if kind == 'linux':
        run_manager(root, '--user', 'daemon-reload')


def forget(root):
    """The state folder of the job is gone: remove the job, so that no later login makes the
    folder again. The running process is not stopped: it ends by itself. Best effort."""
    with contextlib.suppress(Fenced):
        require_allowed(root)
        kind = jobs.system()
        if kind == 'linux':
            run_manager(root, '--user', 'disable', unit_name(root))
        elif kind == 'windows':
            run_manager(root, '/Delete', '/TN', label(root), '/F')
        remove_job_file(root)
        if kind == 'linux':
            run_manager(root, '--user', 'daemon-reload')


# --- start and stop

def detach(root, argv):
    """Start argv as a detached process; on Windows outside the job object of the chat too."""
    require_allowed(root)
    return jobs.spawn_detached(argv, str(common.make_dirs(home(root))),
                               home(root) / 'output.log',
                               dict(hostenv.clean_env(), AUTOPILOT_STATE_DIR=str(root)))


def start(root, job):
    """Start the watchdog as a user job, else as a detached process. Returns the method."""
    method, start_job = STARTS.get(jobs.system(), (DETACHED, None))
    if start_job is None:
        return start_detached(root, job)
    try:
        refused = start_job(root, job)
    except OSError as exc:  # the job file cannot be written
        refused = str(exc)
    if refused:
        return start_detached(root, job, refused)
    save_job(root, job, method)
    return method


def start_detached(root, job, refused=None):
    """Start the watchdog with no job; refused: why it has none. Returns the method."""
    remove_job(root)  # a half-made job must not stay
    save_job(root, job, DETACHED, refused)
    detach(root, command(root, job))
    return DETACHED


def save_job(root, job, method, refused=None):
    common.write_json(home(root) / 'job.json', {
        **{name: job.get(name) for name in (*JOB_PATHS, 'version')}, 'method': method,
        'refused': refused and refused[:300]})


def install_lock(root):
    return common.file_lock(home(root) / 'install.lock', wait=INSTALL_WAIT_S, stale=0)


def ensure(root):
    """Start a watchdog of this plugin version or of a newer one, unless one runs. An older one
    ends first. Returns the method of the start, or RUNS."""
    require_allowed(root)
    with install_lock(root):
        if needs_ensure(root):
            job = read_job(root)
            if outdated(job):
                job = own_job()
            common.write_json(home(root) / 'env.json', login_env(root))
            unload(root)
            end_watchdog(root)
            method = start(root, job)
            if not wait_for(lambda: owner(root), START_WAIT_S):  # once more, with no job
                method = start_detached(root, own_job(), 'the first start gave no watchdog')
                if not wait_for(lambda: owner(root), START_WAIT_S):
                    raise WatchdogError('the watchdog does not start: see '
                                        f"{home(root) / 'output.log'}")
        else:
            method = RUNS
        jobs.remove_file(home(root) / 'errors.json')
    return method


def session_start(sdir):
    """A session or a flow started, or a flow is watched or armed a wake-up (sdir: its folder): start
    the watchdog of the state root when it needs that. The caller reads two files here; a detached
    process does the rest. No error leaves this function: a session with no watchdog runs too."""
    root = Path(sdir).parents[1]
    try:
        if auto_start_allowed(root) and needs_ensure(root):
            detach(root, [console_python(), str(common.SCRIPT), 'watchdog', 'ensure'])
    except Exception as exc:
        note_error(root, exc)


def idle_end(root):
    """The watchdog ended with no work. On Windows its task goes, because it would start the
    watchdog again in 5 minutes. The next session start makes it again."""
    if jobs.system() == 'windows' and auto_start_allowed(root):
        with install_lock(root):
            if owner(root) is None:  # else a session start was faster: its watchdog needs the task
                remove_job(root)


def stop(root):
    """Remove the job and end the watchdog: the pid of the one that ran, or None."""
    require_allowed(root)
    with install_lock(root):
        found = owner(root)
        remove_job(root)
        end_watchdog(root)
        jobs.remove_file(home(root) / 'job.json')
    return found[0] if found else None


def cmd_watchdog_ensure(args):
    """Hidden: a session start runs it, detached."""
    root = common.state_root()
    try:
        common.emit({'watchdog': ensure(root)})
    except Exception as exc:
        if not isinstance(exc, Fenced):
            note_error(root, exc)
        common.die(str(exc))


def cmd_watchdog_stop(args):
    try:
        pid = stop(common.state_root())
    except (Fenced, WatchdogError, common.LockTimeout) as exc:
        common.die(str(exc))
    common.emit({'stopped': pid is not None, 'pid': pid,
                 'note': 'the supervisors continue; the next session start, flow start or flow '
                         'next can start the watchdog again'})
