"""The probe `AP probe host-lifetime`: what survives the end of a chat (Story 1).

The host (Orca) seems to end the supervisor when a chat ends. The probe checks that with three
dummy processes, each a heartbeat that writes a file every 10 s:

| Dummy       | Started as                                            | What it tests            |
|-------------|-------------------------------------------------------|--------------------------|
| `inherited` | detached `Popen`, the host variables kept             | the old supervisor start |
| `clean`     | detached `Popen`, `hostenv.clean_env()` as `env=`     | the clean environment    |
| `job`       | `jobs.launch_job`, clean environment, as the supervisor | the user job           |

Use:

1. `AP probe host-lifetime` starts the three dummies and prints their pids.
2. End the chat (for Orca: switch the profile).
3. `AP probe host-lifetime --report` shows which dummy survived.
4. `AP probe host-lifetime --stop` ends the dummies and releases the job.

Settled rules (Story 1):

- The probe is a check only. No other command reads its result, and it blocks no code.
- A dummy has survived when its pid is alive, the process still belongs to the probe and its
  beat is fresh. A beat ends itself after 24 h, so a pid can belong to another program later.
  Before `--report` counts a pid as alive and before `--stop` signals it, the probe reads the
  command line of the pid (`ps` on POSIX, a PowerShell `Win32_Process` query on Windows). The
  pid counts as the probe only when the command line has `_probe_beat` and the dummy folder.
  A pid that fails the check shows as `pid reused` and is never signalled. A command line that
  cannot be read shows as `identity unknown`, and the pid is not signalled either.
- The beat loads its environment first: with `--env-file` it loads and deletes the file and
  replaces `os.environ` (no re-exec: the probe only reports names). Then it writes
  `<dir>/state.json` (`pid`, `status`, `host_vars`; the job handle reads its pid there), and a
  time to `<dir>/beat.json` every 10 s. At its end, normal or by signal, it sets `status` to
  `ended` and calls `jobs.release_job`, so no probe job stays in `launchd` or `systemd`.
- Files: `<state>/probes/host-lifetime.json` (the record) and
  `<state>/probes/host-lifetime/<dummy>/` (state, beat, log).

`AUTOPILOT_PROBE_BEAT_S` and `AUTOPILOT_PROBE_LIFETIME_S` change the timing. They are test
hooks, not user settings.

The other probe, `codex-resume`, lives in `proberesume.py`; `cmd_probe` hands it over.

This module starts and reads processes. It imports `common`, `hostenv`, `jobs`, `proberesume`
and `wake` from the package.
"""
import os
import re
import shutil
import signal
import sys
import time
from pathlib import Path

from . import common, hostenv, jobs
from .proberesume import PROBE as RESUME_PROBE, cmd_probe_codex_resume
from .wake import host_session_id

PROBE = 'host-lifetime'
NAMES = ('inherited', 'clean', 'job')
BEAT_COMMAND = '_probe_beat'
BEAT_S = float(os.environ.get('AUTOPILOT_PROBE_BEAT_S', 10))
LIFETIME_S = float(os.environ.get('AUTOPILOT_PROBE_LIFETIME_S', 24 * 3600))
FRESH_S = 3 * BEAT_S      # a beat older than this is stale (two missed beats and a margin)
REGISTER_WAIT_S = 5       # how long `start` waits for the job dummy to write its pid
STOP_WAIT_S = 3           # how long a dummy gets to end after SIGTERM
SLICE_S = 0.5             # the beat checks its stop flag this often

IDENTITY_PROBE = 'probe'
IDENTITY_REUSED = 'pid reused'
IDENTITY_UNKNOWN = 'identity unknown'

NEXT_STEP = ('End this chat (for Orca: switch the profile). Then run '
             f'`AP probe {PROBE} --report` in the new chat.')


def probes_root():
    return common.state_root() / 'probes'


def record_path():
    return probes_root() / f'{PROBE}.json'


def dummy_root():
    return probes_root() / PROBE


# -- the beat process -------------------------------------------------------------------------

def run_beat(folder, method, label, beat_s=None, lifetime_s=None):
    """Write `state.json` and a beat every `beat_s` until a signal or `lifetime_s` ends it.

    At the end (normal, by signal, or when the folder is gone) it marks `state.json` ended and
    releases its job. The old signal handlers come back at the end.
    """
    beat_s = BEAT_S if beat_s is None else beat_s
    lifetime_s = LIFETIME_S if lifetime_s is None else lifetime_s
    folder = Path(folder)
    stop = []

    def on_signal(signum, frame):
        stop.append(signum)  # a flag only: no lock is taken inside a signal handler

    saved = {}
    for name in ('SIGTERM', 'SIGINT', 'SIGHUP', 'SIGBREAK'):
        sig = getattr(signal, name, None)
        if sig is None:
            continue
        try:
            saved[sig] = signal.signal(sig, on_signal)
        except (ValueError, OSError):  # not the main thread, or a signal the system refuses
            pass
    started = common.now()
    state = {'pid': os.getpid(), 'status': 'running', 'method': method,
             'host_vars': hostenv.host_vars_in(os.environ), 'started': started}
    try:
        folder.mkdir(parents=True, exist_ok=True)
        common.write_json(folder / 'state.json', state)
        while not stop and common.now() < started + lifetime_s:
            common.write_json(folder / 'beat.json', {'pid': os.getpid(), 'time': common.now()})
            end = time.monotonic() + beat_s
            while not stop and time.monotonic() < end and common.now() < started + lifetime_s:
                time.sleep(min(SLICE_S, max(0.0, end - time.monotonic())))
    except OSError:
        pass  # the folder is gone: the probe was cleaned up, so the beat ends
    finally:
        state.update(status='ended', ended=common.now())
        try:
            common.write_json(folder / 'state.json', state)
        except OSError:
            pass
        for sig, handler in saved.items():
            try:
                signal.signal(sig, handler)
            except (ValueError, OSError):
                pass
        jobs.release_job(method, label)  # last: for `launchd` it ends this process


def cmd_probe_beat(args):
    """`_probe_beat <dir>`: the dummy process of the probe (hidden)."""
    method = args.launch_method or 'popen'
    label = args.launch_label or ''
    if args.env_file:
        env = jobs.load_launch_env(args.env_file, method, label)  # a lost file ends the job
        os.environ.clear()
        os.environ.update(env)
    run_beat(args.dir, method, label)


# -- identity of a pid ------------------------------------------------------------------------

def process_command(pid):
    """The command line of process `pid`, or None when it cannot be read."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return None
    if pid <= 0:
        return None
    if common.WINDOWS:
        argv = ['powershell', '-NoProfile', '-NonInteractive', '-Command',
                f'(Get-CimInstance Win32_Process -Filter "ProcessId={pid}").CommandLine']
    else:
        argv = ['ps', '-p', str(pid), '-ww', '-o', 'command=']
    code, out = common.run_quiet(argv, stderr=False)
    if code != 0 or not (out or '').strip():
        return None
    return out.strip()


def identity(pid, folder):
    """`probe`, `pid reused` or `identity unknown`: does `pid` still belong to the dummy?"""
    command = process_command(pid)
    if command is None:
        return IDENTITY_UNKNOWN
    # the argv of the dummy is `python <script>.py _probe_beat <folder> ...`: match these
    # words in a row, so a command that only names a file of the folder does not count
    pattern = (r'\S\.py\s+' + re.escape(BEAT_COMMAND) + r'\s+' + re.escape(str(folder))
               + r'(?=\s|$)')
    if re.search(pattern, command.replace('"', '')):  # Windows quotes a path with spaces
        return IDENTITY_PROBE
    return IDENTITY_REUSED


# -- the record -------------------------------------------------------------------------------

def read_record():
    record = common.read_json(record_path(), None)
    return record if isinstance(record, dict) and isinstance(record.get('dummies'), dict) \
        else None


def dummy_pid(entry):
    """The pid of a dummy: the one recorded, else the one its beat wrote to `state.json`."""
    pid = entry.get('pid')
    if isinstance(pid, int) and pid > 0:
        return pid
    state = common.read_json(Path(entry['dir']) / 'state.json', {}) or {}
    pid = state.get('pid')
    return pid if isinstance(pid, int) and pid > 0 else None


def inspect_dummy(entry):
    """The facts about one dummy: pid, alive, identity, beat age, host_vars and survived."""
    folder = Path(entry['dir'])
    state = common.read_json(folder / 'state.json', {}) or {}
    beat = common.read_json(folder / 'beat.json', {}) or {}
    pid = dummy_pid(entry)
    alive = common.pid_alive(pid) if pid else False
    who = identity(pid, folder) if alive else None
    stamp = beat.get('time')
    age = round(common.now() - stamp, 1) if isinstance(stamp, (int, float)) else None
    fresh = age is not None and age <= FRESH_S
    return {'method': entry.get('method'), 'pid': pid, 'alive': alive, 'identity': who,
            'beat_age_s': age, 'status': state.get('status'),
            'host_vars': state.get('host_vars'),
            'survived': bool(alive and who == IDENTITY_PROBE and fresh
                             and state.get('status') != 'ended')}


def live_probe_dummies(record):
    """The names of the recorded dummies that are alive and still belong to the probe."""
    live = []
    for name, entry in record['dummies'].items():
        facts = inspect_dummy(entry)
        if facts['alive'] and facts['identity'] == IDENTITY_PROBE:
            live.append(name)
    return live


# -- start ------------------------------------------------------------------------------------

def start_dummy(name, folder):
    """Start one dummy; returns its `Job` handle."""
    folder.mkdir(parents=True, exist_ok=True)
    argv = [sys.executable, str(common.SCRIPT), BEAT_COMMAND, str(folder)]
    log = folder / 'probe.log'
    cwd = str(Path.cwd())
    if name == 'inherited':
        return jobs.launch_popen(argv, cwd, log, folder, dict(os.environ))
    if name == 'clean':
        return jobs.launch_popen(argv, cwd, log, folder, hostenv.clean_env())
    return jobs.launch_job(argv, cwd, log, folder, hostenv.clean_env())


def wait_for_pid(job):
    """The pid of a job that has not registered yet, within `REGISTER_WAIT_S`; else None."""
    end = time.monotonic() + REGISTER_WAIT_S
    while True:
        pid = job.pid
        if pid is not None or job.poll() is not None or time.monotonic() >= end:
            return pid
        time.sleep(0.1)


def start_probe():
    old = read_record()
    if old:
        live = live_probe_dummies(old)
        if live:
            common.die(f'a probe is running (dummies: {", ".join(live)}): run '
                       f'`AP probe {PROBE} --report` to read it, or `--stop` to end it first')
    shutil.rmtree(dummy_root(), ignore_errors=True)  # the folders of an earlier probe
    started = common.now()
    dummies, handles = {}, []
    try:
        for name in NAMES:
            folder = dummy_root() / name
            job = start_dummy(name, folder)
            handles.append(job)
            pid = job.pid if job.pid is not None else wait_for_pid(job)
            dummies[name] = {'dir': str(folder), 'pid': pid, 'method': job.method,
                             'label': job.label, 'started': started,
                             'attempts': [f'{m}: {why}' for m, why in job.attempts]}
    except OSError as exc:
        for job in handles:
            job.stop()
        common.die(f'cannot start the {name} dummy: {exc}')
    probes_root().mkdir(parents=True, exist_ok=True)
    common.write_json(record_path(), {'probe': PROBE, 'started': started,
                                      'chat': host_session_id(), 'dummies': dummies})
    common.emit({'probe': PROBE, 'started': started,
                 'dummies': {n: {'pid': d['pid'], 'method': d['method'],
                                 'fallback': d['attempts']} for n, d in dummies.items()},
                 'next': NEXT_STEP})


# -- report and stop --------------------------------------------------------------------------

def chat_note(record):
    """(same_chat, text): is this still the chat of the start call?"""
    then, now = record.get('chat'), host_session_id()
    if not then:
        return None, 'the start call had no chat id: this chat cannot be compared with it'
    if not now:
        return False, 'this call has no chat id: it is not the chat of the start call'
    if then == now:
        return True, ('this is the chat of the start call: it has not ended, so the result '
                      'shows nothing about the end of a chat yet')
    return False, 'this is another chat than the start call: the first chat has ended'


def report_probe():
    record = read_record()
    if record is None:
        common.die(f'no probe was started: run `AP probe {PROBE}` first')
    same, note = chat_note(record)
    dummies = {name: inspect_dummy(entry) for name, entry in record['dummies'].items()}
    common.emit({'probe': PROBE, 'started': record.get('started'), 'same_chat': same,
                 'chat_note': note, 'dummies': dummies,
                 'survived': [n for n, d in dummies.items() if d['survived']]})


def end_process(pid, folder=None):
    """End the dummy `pid`: SIGTERM and a short wait, then SIGKILL (Windows: taskkill).

    With `folder`, the identity is checked again before SIGKILL: the pid can be reused while
    the wait runs.
    """
    if common.WINDOWS:
        common.kill_tree(pid)
        return
    for sig in (signal.SIGTERM, signal.SIGKILL):
        if sig == signal.SIGKILL and folder is not None \
                and identity(pid, folder) != IDENTITY_PROBE:
            return
        try:
            os.kill(pid, sig)
        except ProcessLookupError:
            return
        except PermissionError:
            return
        end = time.monotonic() + STOP_WAIT_S
        while time.monotonic() < end:
            if not common.pid_alive(pid):
                return
            time.sleep(0.1)


def stop_probe():
    record = read_record()
    if record is None:
        common.die(f'no probe was started: run `AP probe {PROBE}` first')
    stopped, skipped = [], {}
    for name, entry in record['dummies'].items():
        folder = Path(entry['dir'])
        pid = dummy_pid(entry)
        if not pid or not common.pid_alive(pid):
            skipped[name] = 'not running'
        else:
            who = identity(pid, folder)
            if who == IDENTITY_PROBE:
                end_process(pid, folder)
                stopped.append(name)
            else:
                skipped[name] = who  # `pid reused` or `identity unknown`: never signalled
        if entry.get('method') in jobs.MANAGER_METHODS:
            jobs.release_job(entry['method'], entry.get('label', ''))
            if entry['method'] == 'systemd-run':  # a job that has not recorded its pid yet
                jobs.stop_systemd_unit(entry.get('label', ''))
        jobs.remove_file(folder / jobs.ENV_FILE)
    record['stopped'] = common.now()
    common.write_json(record_path(), record)
    common.emit({'probe': PROBE, 'stopped': stopped, 'skipped': skipped})


def cmd_probe(args):
    """`probe host-lifetime [--report] [--stop]` and `probe codex-resume [--wrapper <path>]`."""
    if args.name == RESUME_PROBE:
        cmd_probe_codex_resume(args)
        return
    if getattr(args, 'wrapper', None):
        common.die(f'--wrapper belongs to `probe {RESUME_PROBE}`', 2)
    if args.report and args.stop:
        common.die('use --report or --stop, not both')
    if args.report:
        report_probe()
        return
    # one start or stop at a time: two starts would leave processes that no record names
    try:
        with common.file_lock(probes_root() / f'{PROBE}.lock'):
            stop_probe() if args.stop else start_probe()
    except common.LockTimeout as exc:
        common.die(str(exc))
