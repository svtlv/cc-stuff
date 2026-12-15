"""Start the supervisor outside the host: the clean environment, the user job, the sleep guard
and the host-lifetime probe (Story 1 of the limit-recovery epic)."""
import argparse
import contextlib
import ctypes
import io
import json
import os
from pathlib import Path
import plistlib
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import types
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / 'autopilot/skills/autopilot/scripts/autopilot.py'
sys.path.insert(0, str(DRIVER.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import temp_home  # noqa: E402,F401  (before the driver: no test reads the real home)
from autopilot_driver import (  # noqa: E402
    common, hostenv, jobs, probe, procinfo, sessions, sleepguard, supervisor, wake)

# the session variables that an Orca chat, Claude Code and Codex set
SESSION_VARS = {
    'CLAUDECODE': '1',
    'CLAUDE_CODE_ENTRYPOINT': 'cli',
    'CLAUDE_CODE_SESSION_ID': 'sid',
    'CLAUDE_CODE_MESSAGING_TOKEN': 'secret-message-token',
    'ORCA_AGENT_SESSION_ID': 'orca-sid',
    'ORCA_AGENT_SESSION_SPAWN_TOKEN': 'secret-spawn-token',
    'ORCA_STRUCTURED_SESSION': '1',
    'CODEX_THREAD_ID': 'thread',
    'CODEX_SANDBOX': 'seatbelt',
    'CODEX_SANDBOX_NETWORK_DISABLED': '1',
    'GEMINI_CLI': '1',
    'OPENCODE': '1',
}


class CleanEnvironment(unittest.TestCase):
    def test_a_token_login_leaves_no_session_variable_and_names_the_kept_value(self):
        env = hostenv.clean_env({**SESSION_VARS, 'CLAUDE_CODE_OAUTH_TOKEN': 'tok'})
        self.assertEqual(hostenv.host_vars_in(env), [])
        self.assertEqual(hostenv.kept_account_vars(env), ['CLAUDE_CODE_OAUTH_TOKEN'])
        # the names only: no value reaches the list
        self.assertNotIn('tok', json.dumps(hostenv.kept_account_vars(env)))


CLEAN_ENV = {'PATH': '/usr/bin:/bin', 'CLAUDE_CODE_OAUTH_TOKEN': 'secret-oauth-token',
             'CLAUDE_CONFIG_DIR': '/home/u/.claude-work'}
SUPERVISE = ['/usr/bin/python3', '/plugin/autopilot.py', '_supervise']


class FakeTools:
    """A scripted `common.run_quiet`: the first word pair of argv picks the result."""

    def __init__(self, results=None):
        self.results = results or {}
        self.calls = []
        self.plist = None       # the plist at the moment `launchctl bootstrap` ran
        self.plist_mode = None
        self.env_files = {}     # path -> text of the env file when a command ran

    def __call__(self, argv, **kwargs):
        argv = [str(a) for a in argv]
        self.calls.append(argv)
        if argv[:2] == ['launchctl', 'bootstrap']:
            path = Path(argv[3])
            self.plist = plistlib.loads(path.read_bytes())
            self.plist_mode = path.stat().st_mode & 0o777
        for token in argv:
            if token.endswith(jobs.ENV_FILE) and Path(token).exists():
                self.env_files[token] = Path(token).read_text()
        for size in (3, 2):
            key = ' '.join(argv[:size])
            if key in self.results:
                return self.results[key]
        return 0, ''

    def argvs(self, *prefix):
        return [c for c in self.calls if c[:len(prefix)] == list(prefix)]


class LaunchBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.sdir = Path(self.tmp.name) / 'session-1'
        self.sdir.mkdir()
        self.repo = self.tmp.name
        self.log = self.sdir / 'supervisor.log'
        self.argv = [*SUPERVISE, str(self.sdir)]
        self.env_path = self.sdir / jobs.ENV_FILE
        self.plist_path = self.sdir / jobs.PLIST_FILE
        self.tools = FakeTools()
        for patch in (unittest.mock.patch.object(common, 'run_quiet', self.tools),
                      unittest.mock.patch.object(jobs, 'user_domain', return_value='gui/501'),
                      unittest.mock.patch.dict(os.environ, {jobs.LAUNCH_METHOD_ENV: ''})):
            patch.start()
            self.addCleanup(patch.stop)
        os.environ.pop(jobs.LAUNCH_METHOD_ENV, None)

    def launch(self, system, force=None, popen=None, which=None):
        """Run `launch_job` on a patched system; returns (job, the Popen mock)."""
        which = which if which is not None else (lambda name: f'/usr/bin/{name}')
        with unittest.mock.patch.object(jobs, 'system', return_value=system), \
                unittest.mock.patch.object(shutil, 'which', side_effect=which), \
                unittest.mock.patch.object(subprocess, 'Popen') as fake_popen:
            fake_popen.return_value.pid = 4242
            fake_popen.return_value.poll.return_value = None
            if popen is not None:
                fake_popen.side_effect = popen
            job = jobs.launch_job(self.argv, self.repo, self.log, self.sdir, CLEAN_ENV,
                                  force=force)
        return job, fake_popen


class MacLaunch(LaunchBase):
    def test_no_secret_value_reaches_the_plist_or_any_argv(self):
        self.launch('darwin')
        self.assertNotIn('secret-oauth-token', json.dumps(self.tools.plist))
        for call in self.tools.calls:
            self.assertNotIn('secret-oauth-token', ' '.join(call))

    def test_a_missing_launchctl_falls_back_to_popen(self):
        self.tools.results['launchctl bootstrap'] = (None, '[Errno 2] No such file')
        self.tools.results['launchctl submit'] = (None, '[Errno 2] No such file')
        job, _ = self.launch('darwin')
        self.assertEqual(job.method, 'popen')
        self.assertFalse(self.env_path.exists())

    def test_stop_of_a_submit_job_removes_it(self):
        self.tools.results['launchctl bootstrap'] = (5, 'no')
        job, _ = self.launch('darwin')
        self.tools.calls.clear()
        job.stop()
        self.assertEqual(self.tools.calls, [['launchctl', 'remove', job.label]])
        self.assertFalse(self.env_path.exists())


class LinuxLaunch(LaunchBase):
    def test_no_secret_value_reaches_an_argv(self):
        self.launch('linux')
        for call in self.tools.calls:
            self.assertNotIn('secret-oauth-token', ' '.join(call))

    def test_a_failed_systemd_run_removes_the_env_file_and_the_unit_then_falls_back(self):
        self.tools.results['systemd-run --user'] = (1, 'Failed to connect to bus')
        job, popen = self.launch('linux')
        self.assertEqual(job.method, 'popen')
        self.assertEqual([m for m, _ in job.attempts], ['systemd-run'])
        self.assertIn('Failed to connect to bus', job.attempts[0][1])
        unit = self.tools.calls[0][3].split('=', 1)[1]
        self.assertIn(['systemctl', '--user', 'stop', unit], self.tools.calls)
        self.assertIn(['systemctl', '--user', 'reset-failed', unit], self.tools.calls)
        self.assertFalse(self.env_path.exists())
        popen.assert_called_once()


class WindowsLaunch(LaunchBase):
    def test_a_job_that_forbids_a_breakaway_falls_back_to_the_plain_start(self):
        calls = []

        def popen(argv, **kwargs):
            calls.append(kwargs)
            if kwargs.get('creationflags', 0) & jobs.CREATE_BREAKAWAY_FROM_JOB:
                raise OSError('access denied')
            return unittest.mock.Mock(pid=77)

        plain = {'creationflags': 0x208}
        with unittest.mock.patch.object(common, 'detach_kwargs', return_value=plain):
            job, _ = self.launch('windows', popen=popen)
        self.assertEqual(job.method, 'popen')
        self.assertEqual([m for m, _ in job.attempts], ['job-breakaway'])
        self.assertIn('access denied', job.attempts[0][1])
        self.assertEqual(calls[1]['creationflags'], 0x208)
        self.assertEqual(calls[1]['env'], CLEAN_ENV)
        self.assertEqual(job.pid, 77)


class ManagerJobState(LaunchBase):
    """`poll()` of a manager job: the pid from state.json, else the manager."""

    def job(self, method):
        return jobs.Job(method, 'autopilot-x-1', self.sdir)

    def write_state(self, **state):
        (self.sdir / 'state.json').write_text(json.dumps(state))

    def test_a_loaded_job_that_has_ended_is_exited(self):
        self.write_state(status='starting')
        self.tools.results['launchctl print'] = (
            0, 'state = not running\n\tlast exit code = 78: EX_CONFIG\n')
        self.assertEqual(self.job('launchctl-submit').poll(), 0)


class FakeJob:
    """A job handle for `launch_supervisor`: `registers_after` polls it writes `running`."""

    def __init__(self, sdir, method='popen', manager=False, registers_after=None, exit_code=None,
                 attempts=None):
        self.sdir = Path(sdir)
        self.method = method
        self.label = ''
        # a manager job has no process: the launch asks the manager about once a second
        self.proc = None if manager else object()
        self.attempts = attempts or []
        self.registers_after = registers_after
        self.exit_code = exit_code
        self.polls = 0
        self.stopped = 0

    @property
    def pid(self):
        return 4242

    def poll(self):
        self.polls += 1
        if self.registers_after is not None and self.polls >= self.registers_after:
            common.write_json(self.sdir / 'state.json', {'status': 'running', 'pid': 4242})
        return self.exit_code

    def stop(self):
        self.stopped += 1


class LaunchSupervisor(unittest.TestCase):
    """`launch_supervisor` starts the supervisor through a job handle and waits for it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.sdir = Path(self.tmp.name) / 'sessions' / 's1'
        self.sdir.mkdir(parents=True)
        common.write_json(self.sdir / 'session.json', {'kind': 'plan', 'flow': None})
        common.write_json(self.sdir / 'state.json', {'status': 'starting', 'seq': 0, 'events': []})
        self.starts = []

    def launch(self, *jobs_made, flow=None, wait_s=None, plain_s=None):
        """Run `launch_supervisor` with `launch_job` giving `jobs_made` in turn."""
        queue = list(jobs_made)

        def launch_job(argv, cwd, log, sdir, env, force=None):
            self.starts.append({'argv': argv, 'cwd': cwd, 'log': log, 'env': env, 'force': force})
            return queue.pop(0)

        patches = [unittest.mock.patch.object(jobs, 'launch_job', launch_job),
                   unittest.mock.patch.object(sessions, 'die', side_effect=SystemExit),
                   unittest.mock.patch.object(sessions, 'REGISTER_WAIT_S',
                                              60 if wait_s is None else wait_s),
                   unittest.mock.patch.object(sessions, 'PLAIN_WAIT_S',
                                              5 if plain_s is None else plain_s)]
        with contextlib.ExitStack() as stack:
            mocks = [stack.enter_context(p) for p in patches]
            self.die = mocks[1]
            return sessions.launch_supervisor(self.sdir, self.tmp.name, flow)

    def error(self):
        return self.die.call_args[0][0]

    def test_a_job_that_never_registers_is_stopped_at_the_timeout_also_with_no_flow(self):
        job = FakeJob(self.sdir, method='launchd', manager=True)
        with self.assertRaises(SystemExit):
            self.launch(job, wait_s=0)
        self.assertEqual(job.stopped, 1)
        self.assertIn('did not start in 0s and was stopped', self.error())
        self.assertEqual(common.read_json(self.sdir / 'state.json')['status'], 'failed')


class FakeSupervisor:
    """The part of `Supervisor` that `cmd_supervise` touches."""
    made = []

    def __init__(self, sdir):
        self.sdir = Path(sdir)
        self.meta = common.read_json(self.sdir / 'session.json', {}) or {}
        self.state = {}
        self.switching = self.stop_requested = False
        self.calls = []
        self.fail = None
        self.events = []
        self.removed_after = None  # the calls before the runner folder was removed
        self.left_after = None  # the calls before the supervisor left the worktree folder
        FakeSupervisor.made.append(self)

    def run(self):
        self.calls.append('run')
        if self.fail:
            raise self.fail

    def linger(self):
        self.calls.append('linger')

    def register(self):
        return True

    def leave_worktree(self):
        self.left_after = list(self.calls)

    def event(self, kind, **data):
        self.events.append((kind, data))

    def remove_runner_folder(self):
        self.removed_after = list(self.calls)


class FakeGuard:
    """A `SleepGuard` that holds nothing and records its calls in `FakeGuard.calls`."""
    calls = []
    held = {'tool': 'fake', 'active': True, 'reason': None}

    def acquire(self):
        FakeGuard.calls.append('acquire')
        return self.describe()

    def release(self):
        FakeGuard.calls.append('release')

    def describe(self):
        return dict(FakeGuard.held)

    def problem(self):
        held = FakeGuard.held
        return None if held['active'] else dict(held)


class Supervise(unittest.TestCase):
    """`_supervise` with and without `--env-file`, and the record of how it started."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.sdir = Path(self.tmp.name) / 'sessions' / 's1'
        self.sdir.mkdir(parents=True)
        self.repo = Path(self.tmp.name) / 'repo'
        self.repo.mkdir()
        common.write_json(self.sdir / 'session.json', {'kind': 'run', 'repo': str(self.repo)})
        self.env_file = self.sdir / jobs.ENV_FILE
        FakeSupervisor.made = []
        FakeGuard.calls = []
        FakeGuard.held = {'tool': 'fake', 'active': True, 'reason': None}
        self.tools = FakeTools()
        self.chdir = unittest.mock.Mock()
        for patch in (unittest.mock.patch.object(supervisor, 'Supervisor', FakeSupervisor),
                      unittest.mock.patch.object(sleepguard, 'SleepGuard', FakeGuard),
                      unittest.mock.patch.object(common, 'run_quiet', self.tools),
                      unittest.mock.patch.object(jobs, 'user_domain', return_value='gui/501'),
                      unittest.mock.patch.object(os, 'chdir', self.chdir),
                      unittest.mock.patch.object(common, 'WINDOWS', False)):
            patch.start()
            self.addCleanup(patch.stop)

    def args(self, **kwargs):
        values = {'sdir': str(self.sdir), 'env_file': None, 'launch_method': 'popen',
                  'launch_label': ''}
        return argparse.Namespace(**{**values, **kwargs})

    def test_the_re_executed_command_has_no_env_file(self):
        self.env_file.write_text(json.dumps(CLEAN_ENV))
        with unittest.mock.patch.object(os, 'execve') as execve:
            supervisor.cmd_supervise(self.args(env_file=str(self.env_file)))
        self.assertNotIn('--env-file', execve.call_args[0][1])

    def test_a_start_with_an_env_file_that_is_gone_releases_the_job_and_exits_with_zero(self):
        with unittest.mock.patch.object(os, 'execve') as execve:
            with self.assertRaises(SystemExit) as raised:
                supervisor.cmd_supervise(self.args(env_file=str(self.env_file),
                                                   launch_method='launchctl-submit',
                                                   launch_label='autopilot-x-1'))
        self.assertEqual(raised.exception.code, 0)
        execve.assert_not_called()
        self.assertEqual(FakeSupervisor.made, [])
        self.assertEqual(self.tools.calls, [['launchctl', 'remove', 'autopilot-x-1']])  # once

    def test_a_failed_exec_removes_the_job_and_raises(self):
        self.env_file.write_text(json.dumps(CLEAN_ENV))
        with unittest.mock.patch.object(os, 'execve', side_effect=OSError('no exec')):
            with self.assertRaises(OSError):
                supervisor.cmd_supervise(self.args(env_file=str(self.env_file),
                                                   launch_method='launchd', launch_label='l1'))
        self.assertEqual(self.tools.calls, [['launchctl', 'bootout', 'gui/501/l1']])

    def test_windows_applies_the_file_in_place_and_runs(self):
        self.env_file.write_text(json.dumps({'ONLY': 'this'}))
        with unittest.mock.patch.object(common, 'WINDOWS', True), \
                unittest.mock.patch.object(os, 'execve') as execve, \
                unittest.mock.patch.dict(os.environ, {'GONE': '1'}):
            supervisor.cmd_supervise(self.args(env_file=str(self.env_file)))
            self.assertEqual(dict(os.environ), {'ONLY': 'this'})
        execve.assert_not_called()  # Windows has no exec that keeps the pid
        self.assertEqual(FakeSupervisor.made[0].calls, ['run', 'linger'])

    def test_the_guard_is_released_when_the_run_raises(self):
        def run(sup):
            raise RuntimeError('boom')

        with unittest.mock.patch.object(FakeSupervisor, 'run', run):
            with self.assertRaises(RuntimeError):
                supervisor.cmd_supervise(self.args())
        self.assertEqual(FakeGuard.calls, ['acquire', 'release'])


class RunnerSurvives(unittest.TestCase):
    """The runner stops only for a stop request, the stop-after-task point, an account switch, a
    restart path and a loss that it cannot survive (its worktree, or a state folder that cannot be
    written).

    A chat that ends, a limit episode, a change of owner and a wake must never stop it while the
    supervisor lives. A crash of the supervisor is not covered: it closes the runner pipes and
    the runner can die of SIGPIPE; Stories 4 and 8 recover from that.
    """

    # the audit of the call sites that can end a process (Story 1, Task 3). A new site must
    # be added here with a reason, so the next reader checks it against the rule above.
    SITES = {
        'acctswitch.py': ['stop_supervisor'],  # the account switch: a supervisor that stays, after the token check
        'common.py': ['kill_tree',            # the helper itself (os.killpg)
                      'pid_alive'],           # signal 0 only: it asks, it never stops
        'control.py': ['stop_here',            # the stop request of the user or the flow
                       'stop_orphan_runner'],  # `resume`: the runner of a lost session, after the identity check
        'jobs.py': ['Job.stop'],              # a launch that failed: the supervisor itself
        'probe.py': ['end_process'],          # `probe --stop`: the dummy beats, never a runner
        'proberesume.py': ['stop_run'],       # `probe codex-resume`: its own timed-out codex run
        'procinfo.py': ['run_child'],         # a short Git or PR command that timed out, never a runner
        'quota.py': ['stop_tree'],            # the cheap call of `quota-probe` that timed out, never a runner
        'sleepguard.py': ['end_helper'],      # the sleep helper of the supervisor, never the runner
        'supervisor/core.py': [
            'SupervisorCore.break_external_review',  # restart path: skip the external review
            'SupervisorCore.kill_child',             # the stop itself (os.killpg)
            'SupervisorCore.safe_point'],            # the stop-after-task point
        # the time limit of a decision model, and its stop, switch or loss; never a ralphex runner
        'supervisor/decision.py': ['DecisionMixin.run_decide'],
        'supervisor/prompts.py': ['PromptMixin.process_inbox',  # the stop message
                                  'PromptMixin.take_switch'],   # the account switch message
        'supervisor/survive.py': [
            'SurviveMixin.give_up_state',     # the state folder cannot be written again
            'SurviveMixin.give_up_worktree'],  # the worktree of the run is gone
        'toolcheck.py': ['stop_tree'],        # a check or test run that timed out, never a runner
        'watchdogjob.py': ['end_watchdog'],   # the watchdog itself, never a supervisor or a runner
    }

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.sdir = Path(self.tmp.name)
        self.sdir.joinpath('inbox').mkdir()
        self.write_meta(owner='chat-1')
        self.sup = supervisor.Supervisor(self.sdir)
        self.addCleanup(self.sup.log.close)
        self.sup.proc = types.SimpleNamespace(pid=999999, returncode=None, poll=lambda: None)
        self.sup.state.update({'status': 'running', 'waiting': {'id': 'p1', 'kind': 'question'}})
        self.sup.save()
        self.stopped = []
        real_kill = os.kill

        def kill(pid, sig):
            if sig == 0:
                return real_kill(pid, sig)
            self.stopped.append(('kill', pid, sig))

        for patch in (
                unittest.mock.patch.object(os, 'kill', kill),
                unittest.mock.patch.object(os, 'killpg',
                                           lambda *a: self.stopped.append(('killpg',) + a),
                                           create=True),  # Windows has no os.killpg
                unittest.mock.patch.object(common, 'kill_tree',
                                           lambda *a, **k: self.stopped.append(('kill_tree',) + a)),
                unittest.mock.patch.object(supervisor.Supervisor, 'kill_child',
                                           lambda sup: self.stopped.append(('kill_child',))),
                # the fence turns the wake off; here it runs, with no real notice or command
                unittest.mock.patch.dict(os.environ, {'AUTOPILOT_WAKE': 'type'}),
                unittest.mock.patch.object(wake, 'notify'),
                unittest.mock.patch.object(supervisor.attention, 'WAKE_AFTER_S', 0),
                unittest.mock.patch.object(common, 'run_quiet', return_value=(0, ''))):
            patch.start()
            self.addCleanup(patch.stop)

    def write_meta(self, **kwargs):
        common.write_json(self.sdir / 'session.json', {
            'repo': self.tmp.name, 'argv': ['ralphex', 'p.md'], 'kind': 'run', 'target': 'p.md',
            'executor': 'claude', 'flow': None,
            'tab': {'kind': 'tmux', 'handle': '%1', 'bin': '/usr/bin/tmux', 'socket': None},
            **kwargs})

    def wake(self):
        self.sup.wake_checked = 0
        self.sup.woke_at = 0
        self.sup.check_wake()

    def assert_runner_alive(self):
        self.assertEqual(self.stopped, [])
        self.assertIsNone(self.sup.proc.poll())

    def test_a_change_of_owner(self):
        self.write_meta(owner='chat-2', tab={'kind': 'tmux', 'handle': '%9', 'bin': '/usr/bin/tmux',
                                             'socket': None})
        self.assertFalse(self.sup.superseded_in_flow())
        self.wake()
        self.assert_runner_alive()


def real_which(name):
    return f'/usr/bin/{name}'


class GuardBase(unittest.TestCase):
    """A `SleepGuard` on a patched system, with no real helper process and no real signal."""

    def setUp(self):
        self.popen = unittest.mock.patch.object(subprocess, 'Popen').start()
        self.proc = self.popen.return_value
        self.proc.pid = 7001
        self.proc.poll.return_value = None
        self.killpg = unittest.mock.patch.object(os, 'killpg', create=True).start()
        self.which = unittest.mock.patch.object(shutil, 'which', side_effect=real_which).start()
        self.system = unittest.mock.patch.object(jobs, 'system', return_value='linux').start()
        for patch in (unittest.mock.patch.object(sleepguard, 'GRACE_S', 0),
                      unittest.mock.patch.object(common, 'WINDOWS', False),
                      unittest.mock.patch.dict(os.environ, {})):
            patch.start()
        os.environ.pop(sleepguard.GUARD_ENV, None)
        self.addCleanup(unittest.mock.patch.stopall)

    def acquire(self, system, pid=4242):
        self.system.return_value = system
        guard = sleepguard.SleepGuard(pid)
        guard.acquire()
        self.addCleanup(guard.release)  # closes the file of the helper messages
        return guard


class SleepGuardWindows(GuardBase):
    def setUp(self):
        super().setUp()
        self.state = unittest.mock.Mock(return_value=0x80000000)
        self.windll = types.SimpleNamespace(
            kernel32=types.SimpleNamespace(SetThreadExecutionState=self.state))
        unittest.mock.patch.object(ctypes, 'windll', self.windll, create=True).start()

    def flags(self):
        return [call[0][0] for call in self.state.call_args_list]

    def test_the_call_takes_and_returns_a_dword(self):
        self.acquire('windows')
        self.assertEqual(self.state.argtypes, [ctypes.c_uint32])
        self.assertEqual(self.state.restype, ctypes.c_uint32)

    def test_a_call_that_raises_gives_no_guard_and_no_error(self):
        self.state.side_effect = OSError('no kernel32')
        guard = self.acquire('windows')
        self.assertFalse(guard.active)
        self.assertIn('no kernel32', guard.reason)


class SleepGuardFailures(GuardBase):
    def test_a_start_that_raises_gives_no_guard_and_no_error(self):
        self.popen.side_effect = OSError('no fork')
        guard = self.acquire('darwin')
        self.assertFalse(guard.active)
        self.assertEqual(guard.reason, 'caffeinate did not start: no fork')
        self.assertIsNone(guard.errors)  # the message file is closed again

    def test_a_helper_that_exits_at_once_is_not_an_active_guard(self):
        def popen(argv, **kwargs):  # logind denies the lock
            kwargs['stderr'].write(b'Failed to inhibit: Access denied\n')
            kwargs['stderr'].flush()
            self.proc.poll.return_value = 1
            return self.proc

        self.popen.side_effect = popen
        guard = self.acquire('linux')
        self.assertFalse(guard.active)
        self.assertEqual(guard.reason,
                         'systemd-inhibit exited with code 1: Failed to inhibit: Access denied')
        self.assertEqual(guard.problem(), {'tool': 'systemd-inhibit', 'active': False,
                                           'reason': guard.reason})
        self.killpg.assert_not_called()  # an exited helper needs no signal

    def test_a_choice_that_raises_never_stops_the_run(self):
        with unittest.mock.patch.object(sleepguard, 'choose', side_effect=RuntimeError('odd')):
            guard = self.acquire('darwin')
        self.assertFalse(guard.active)
        self.assertEqual(guard.reason, 'sleep guard failed: odd')


class SleepGuardRelease(GuardBase):
    def test_a_release_that_fails_never_raises(self):
        guard = self.acquire('darwin')
        self.proc.wait.side_effect = RuntimeError('odd')
        guard.release()
        self.assertFalse(guard.active)


class Helpers(unittest.TestCase):
    def test_the_preferred_method_follows_the_tools_found(self):
        found = lambda name: f'/usr/bin/{name}'  # noqa: E731
        for kind, which, expected in (
                ('darwin', found, 'launchd'), ('darwin', lambda n: None, 'popen'),
                ('linux', found, 'systemd-run'), ('linux', lambda n: None, 'popen'),
                ('windows', found, 'job-breakaway'), ('other', found, 'popen')):
            with self.subTest(system=kind, expected=expected):
                with unittest.mock.patch.object(jobs, 'system', return_value=kind):
                    self.assertEqual(jobs.preferred_method(which), expected)

    def test_the_system_names(self):
        for windows, platform, expected in ((True, 'win32', 'windows'), (False, 'darwin', 'darwin'),
                                            (False, 'linux', 'linux'), (False, 'freebsd13', 'other')):
            with self.subTest(platform=platform), \
                    unittest.mock.patch.object(common, 'WINDOWS', windows), \
                    unittest.mock.patch.object(sys, 'platform', platform):
                self.assertEqual(jobs.system(), expected)


class ProbeBase(unittest.TestCase):
    """The probe on a temporary state folder: no real dummy and no real signal."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = Path(self.tmp.name) / 'state'
        patch = unittest.mock.patch.dict(os.environ, {'AUTOPILOT_STATE_DIR': str(self.state)})
        patch.start()
        self.addCleanup(patch.stop)
        # the chat that runs the tests can set session variables: the probe tests need none
        for name in [n for n in os.environ if hostenv.is_host_var(n)]:
            os.environ.pop(name, None)
        os.environ.pop(jobs.LAUNCH_METHOD_ENV, None)

    def write_dummy(self, name, pid=1234, method='popen', label='', beat_age=2.0,
                    status='running', host_vars=(), record_pid=True):
        """Make the folder of one dummy; returns its entry for the record."""
        folder = probe.dummy_root() / name
        folder.mkdir(parents=True, exist_ok=True)
        common.write_json(folder / 'state.json', {'pid': pid, 'status': status,
                                                  'host_vars': list(host_vars)})
        if beat_age is not None:
            common.write_json(folder / 'beat.json', {'pid': pid, 'time': common.now() - beat_age})
        return {'dir': str(folder), 'pid': pid if record_pid else None, 'method': method,
                'label': label, 'started': common.now(), 'attempts': []}

    def write_record(self, dummies, chat=None):
        probe.probes_root().mkdir(parents=True, exist_ok=True)
        common.write_json(probe.record_path(), {'probe': probe.PROBE, 'started': common.now(),
                                                'chat': chat, 'dummies': dummies})

    def call(self, report=False, stop=False):
        """Run `probe host-lifetime`; returns (exit code, the JSON it printed)."""
        out, code = io.StringIO(), 0
        with contextlib.redirect_stdout(out):
            try:
                probe.cmd_probe(argparse.Namespace(name=probe.PROBE, report=report, stop=stop,
                                                    wrapper=None, source=None, target=None,
                                                    cli=None))
            except SystemExit as exc:
                code = exc.code
        return code, json.loads(out.getvalue())

    def command_of(self, folder_for=None):
        """A `process_command` for a pid that belongs to the probe (and to `folder_for`)."""
        return lambda pid: f'python autopilot.py {probe.BEAT_COMMAND} {folder_for}'


class ProbeStart(ProbeBase):
    def setUp(self):
        super().setUp()
        procinfo.own_token()  # it starts `ps` once for each process: not through the fake Popen

    def popen_pids(self):
        pids = iter(range(101, 200))
        return lambda *a, **k: types.SimpleNamespace(pid=next(pids), poll=lambda: None)

    def start(self, environ, system=None, tools=None):
        """Start the probe with `environ` as the whole environment; returns (code, out, Popen)."""
        env = {'AUTOPILOT_STATE_DIR': str(self.state), **environ}
        with unittest.mock.patch.dict(os.environ, env, clear=True), \
                unittest.mock.patch.object(subprocess, 'Popen') as popen, \
                unittest.mock.patch.object(shutil, 'which', side_effect=real_which), \
                unittest.mock.patch.object(common, 'run_quiet', tools or FakeTools()), \
                unittest.mock.patch.object(jobs, 'user_domain', return_value='gui/501'), \
                unittest.mock.patch.object(probe, 'REGISTER_WAIT_S', 0):
            popen.side_effect = self.popen_pids()
            if system:
                with unittest.mock.patch.object(jobs, 'system', return_value=system):
                    code, out = self.call()
            else:
                code, out = self.call()
        return code, out, popen

    def test_a_job_that_has_not_registered_is_recorded_without_a_pid(self):
        code, out, _ = self.start({}, system='linux')
        self.assertIsNone(out['dummies']['job']['pid'])
        self.assertEqual(out['dummies']['job']['method'], 'systemd-run')

    def test_a_probe_that_still_runs_is_not_started_again(self):
        entry = self.write_dummy('inherited')
        self.write_record({'inherited': entry})
        with unittest.mock.patch.object(common, 'pid_alive', return_value=True), \
                unittest.mock.patch.object(probe, 'process_command',
                                           self.command_of(entry['dir'])):
            code, out, popen = self.start({jobs.LAUNCH_METHOD_ENV: 'popen'})
        self.assertEqual(code, 1)
        self.assertIn('a probe is running', out['error'])
        self.assertIn('--report', out['error'])
        popen.assert_not_called()

    def test_a_dummy_that_cannot_start_stops_the_others_and_leaves_no_record(self):
        env = {'AUTOPILOT_STATE_DIR': str(self.state), jobs.LAUNCH_METHOD_ENV: 'popen'}
        first = types.SimpleNamespace(pid=101, poll=lambda: None)
        with unittest.mock.patch.dict(os.environ, env, clear=True), \
                unittest.mock.patch.object(subprocess, 'Popen',
                                           side_effect=[first, OSError('no fork')]), \
                unittest.mock.patch.object(common, 'kill_tree') as kill:
            code, out = self.call()
        self.assertEqual(code, 1)
        self.assertIn('clean dummy', out['error'])
        self.assertIn('no fork', out['error'])
        kill.assert_called_once_with(101, graceful=False)
        self.assertFalse(probe.record_path().exists())


class ProbeReport(ProbeBase):
    def report(self, entries, chat=None, alive=True, command='probe', env_chat=None):
        """`--report` for `entries`; `command` is the command line of every pid."""
        self.write_record(entries, chat=chat)
        folders = {e['dir'] for e in entries.values()}
        if command == 'probe':
            lookup = lambda pid: next(  # noqa: E731
                f'python autopilot.py {probe.BEAT_COMMAND} {d}' for d in folders
                if str(pid) in d)
        else:
            lookup = lambda pid: command  # noqa: E731
        env = {'CLAUDE_CODE_SESSION_ID': env_chat} if env_chat else {}
        with unittest.mock.patch.object(common, 'pid_alive', return_value=alive), \
                unittest.mock.patch.object(probe, 'process_command', side_effect=lookup) as ps, \
                unittest.mock.patch.dict(os.environ, env):
            code, out = self.call(report=True)
        self.assertEqual(code, 0)
        return out, ps

    def test_a_job_without_a_recorded_pid_uses_the_pid_of_its_state_file(self):
        entry = self.write_dummy('job-4444', pid=4444, record_pid=False, method='systemd-run')
        out, _ = self.report({'job': entry})
        self.assertEqual(out['dummies']['job']['pid'], 4444)
        self.assertTrue(out['dummies']['job']['survived'])


class ProbeStop(ProbeBase):
    def setUp(self):
        super().setUp()
        self.alive = {}
        self.kills = []

        def kill(pid, sig):
            self.kills.append((pid, sig))
            if sig == signal.SIGTERM and pid in self.alive and not self.stubborn:
                self.alive[pid] = False
            if sig == signal.SIGKILL:
                self.alive[pid] = False

        self.stubborn = False
        self.release = unittest.mock.patch.object(jobs, 'release_job').start()
        self.addCleanup(unittest.mock.patch.stopall)
        if not common.WINDOWS:
            unittest.mock.patch.object(os, 'kill', side_effect=kill).start()
        unittest.mock.patch.object(common, 'pid_alive',
                                   side_effect=lambda pid: self.alive.get(pid, False)).start()

    def stop(self, command='probe'):
        folders = {int(p): e['dir'] for p, e in self.entries.items()}
        if command == 'probe':
            lookup = lambda pid: f'python autopilot.py {probe.BEAT_COMMAND} {folders[pid]}'  # noqa: E731
        else:
            lookup = lambda pid: command  # noqa: E731
        with unittest.mock.patch.object(probe, 'process_command', side_effect=lookup):
            return self.call(stop=True)

    def make(self, **dummies):
        """`make(inherited=(pid, method, label), ...)`: dummies that are alive."""
        self.entries = {}
        record = {}
        for name, (pid, method, label) in dummies.items():
            entry = self.write_dummy(f'{name}-{pid}', pid=pid, method=method, label=label)
            record[name] = entry
            self.entries[str(pid)] = entry
            self.alive[pid] = True
        self.write_record(record)

    @unittest.skipIf(common.WINDOWS, 'a POSIX signal')
    def test_a_pid_with_an_unreadable_command_line_is_not_signalled(self):
        self.make(inherited=(101, 'popen', ''))
        code, out = self.stop(command=None)
        self.assertEqual(out['skipped'], {'inherited': 'identity unknown'})
        self.assertEqual(self.kills, [])

    def test_it_stops_the_systemd_unit_of_a_job_that_has_not_recorded_its_pid(self):
        self.make(job=(103, 'systemd-run', 'autopilot-job-x'))
        self.alive[103] = False
        with unittest.mock.patch.object(common, 'run_quiet', return_value=(0, '')) as run:
            code, out = self.stop()
        self.assertEqual(out['skipped'], {'job': 'not running'})
        self.assertIn(unittest.mock.call(['systemctl', '--user', 'stop', 'autopilot-job-x']),
                      run.call_args_list)

    @unittest.skipIf(common.WINDOWS, 'a POSIX signal')
    def test_sigkill_checks_the_identity_again(self):
        self.make(clean=(102, 'popen', ''))
        self.stubborn = True
        folder = self.entries['102']['dir']
        answers = iter([f'python a.py {probe.BEAT_COMMAND} {folder}', '/usr/sbin/cupsd'])
        with unittest.mock.patch.object(probe, 'STOP_WAIT_S', 0), \
                unittest.mock.patch.object(probe, 'process_command',
                                           side_effect=lambda pid: next(answers)):
            code, out = self.call(stop=True)
        self.assertEqual(self.kills, [(102, signal.SIGTERM)])  # the pid changed owner


class ProbeBeat(ProbeBase):
    def setUp(self):
        super().setUp()
        self.folder = Path(self.tmp.name) / 'dummy'
        self.release = unittest.mock.patch.object(jobs, 'release_job').start()
        self.addCleanup(unittest.mock.patch.stopall)
        for name, value in (('BEAT_S', 0.01), ('LIFETIME_S', 0.1), ('SLICE_S', 0.01)):
            unittest.mock.patch.object(probe, name, value).start()
        # the beat replaces os.environ: put it back when the test ends
        patch = unittest.mock.patch.dict(os.environ, {})
        patch.start()
        self.addCleanup(patch.stop)

    def args(self, env_file=None, method='popen', label=''):
        return argparse.Namespace(dir=str(self.folder), env_file=env_file,
                                  launch_method=method, launch_label=label)

    def test_the_beat_loads_the_env_file_deletes_it_and_replaces_the_environment(self):
        self.folder.mkdir()
        env_file = self.folder / jobs.ENV_FILE
        jobs.write_private(env_file, json.dumps({'PATH': '/x', 'ORCA_FROM_FILE': '1'}).encode())
        probe.cmd_probe_beat(self.args(env_file=str(env_file), method='launchd', label='lbl'))
        self.assertFalse(env_file.exists())
        self.assertEqual(os.environ.get('PATH'), '/x')
        self.assertEqual(common.read_json(self.folder / 'state.json')['host_vars'],
                         ['ORCA_FROM_FILE'])  # what the file held, not the old environment
        self.assertNotIn('CLAUDECODE', os.environ)


@unittest.skipIf(common.WINDOWS, 'SIGTERM ends a process hard on Windows')
class ProbeRealProcess(ProbeBase):
    """One real beat process: the start of the entry file, a beat, a signal and the end."""

    def wait_for(self, path, seconds=15):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if path.exists():
                return True
            time.sleep(0.05)
        return False

    def test_the_whole_probe_start_report_and_stop_with_real_processes(self):
        env = {'AUTOPILOT_STATE_DIR': str(self.state), jobs.LAUNCH_METHOD_ENV: 'popen',
               'AUTOPILOT_PROBE_BEAT_S': '0.2', 'ORCA_REAL': '1', 'CLAUDE_CODE_SESSION_ID': 'a'}

        def run(*flags, chat='a'):
            res = subprocess.run([sys.executable, str(DRIVER), 'probe', probe.PROBE, *flags],
                                 env={**os.environ, **env, 'CLAUDE_CODE_SESSION_ID': chat},
                                 capture_output=True, text=True, timeout=60)
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            return json.loads(res.stdout)

        started = run()
        self.addCleanup(lambda: run('--stop'))
        folder = self.state / 'probes' / probe.PROBE
        self.assertTrue(self.wait_for(folder / 'job' / 'beat.json'))
        for name in probe.NAMES:
            self.assertTrue(self.wait_for(folder / name / 'beat.json'), name)
        report = run('--report', chat='b')
        self.assertEqual(report['survived'], list(probe.NAMES))
        self.assertFalse(report['same_chat'])
        self.assertEqual(report['dummies']['inherited']['host_vars'],
                         ['CLAUDE_CODE_SESSION_ID', 'ORCA_REAL'])
        self.assertEqual(report['dummies']['clean']['host_vars'], [])
        self.assertEqual(report['dummies']['job']['host_vars'], [])
        pids = [d['pid'] for d in started['dummies'].values()]
        stopped = run('--stop')
        self.assertEqual(stopped['stopped'], list(probe.NAMES))
        end = time.monotonic() + 15
        while time.monotonic() < end and any(common.pid_alive(p) for p in pids):
            time.sleep(0.1)
        ended = run('--report', chat='b')
        self.assertEqual(ended['survived'], [])
        for facts in ended['dummies'].values():
            self.assertEqual(facts['status'], 'ended')


class ProbeIdentity(unittest.TestCase):
    def ps(self, code=0, out='python autopilot.py _probe_beat /state/job\n'):
        return unittest.mock.patch.object(procinfo, 'read_output', return_value=(code, out))

    def test_the_windows_command_is_a_win32_process_query(self):
        with unittest.mock.patch.object(procinfo, 'ON_WINDOWS', True), \
                unittest.mock.patch.object(procinfo.shutil, 'which', return_value=None), \
                self.ps() as run:
            probe.process_command(4321)
        argv = run.call_args.args[0]
        self.assertEqual(argv[0], 'powershell')
        self.assertNotIn('PSModulePath', run.call_args.kwargs['env'])
        self.assertIn('-NoProfile', argv)
        self.assertIn('Win32_Process', argv[-1])
        self.assertIn('ProcessId=4321', argv[-1])
        self.assertIn('.CommandLine', argv[-1])

    def test_a_tool_that_cannot_run_gives_no_command_line(self):
        for error in (OSError('no ps'), subprocess.TimeoutExpired('ps', 15)):
            with self.subTest(error=error), \
                    unittest.mock.patch.object(subprocess, 'run', side_effect=error):
                self.assertIsNone(probe.process_command(55))

    def test_a_bad_pid_is_none_and_starts_nothing(self):
        with self.ps() as run:
            for pid in (None, 0, -3, 'x', ''):
                with self.subTest(pid=pid):
                    self.assertIsNone(probe.process_command(pid))
        run.assert_not_called()


if __name__ == '__main__':
    unittest.main()
