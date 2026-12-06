"""Start the supervisor outside the host: the clean environment, the user job, the sleep guard
and the host-lifetime probe (Story 1 of the limit-recovery epic)."""
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import unittest.mock

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / 'autopilot/skills/autopilot/scripts/autopilot.py'
sys.path.insert(0, str(DRIVER.parent))
from autopilot_driver import common, hostenv, jobs, supervisor  # noqa: E402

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
# account and provider values: not session variables, so the clean environment keeps them
ACCOUNT_VALUES = {
    'CLAUDE_CODE_OAUTH_TOKEN': 'secret-oauth-token',
    'CLAUDE_CODE_USE_BEDROCK': '1',
    'CLAUDE_CODE_USE_VERTEX': '1',
    'CLAUDE_CODE_USE_FOUNDRY': '1',
}
# values that must survive: the PATH, the config folders and an unrelated variable
KEPT_VALUES = {
    'PATH': '/usr/bin:/bin',
    'CLAUDE_CONFIG_DIR': '/home/u/.claude-work',
    'CODEX_HOME': '/home/u/.codex-work',
    'HOME': '/home/u',
    'SOME_OTHER_SETTING': 'keep-me',
}


class CleanEnvironment(unittest.TestCase):
    def test_no_host_variable_remains(self):
        env = hostenv.clean_env({**SESSION_VARS, **KEPT_VALUES})
        for name in SESSION_VARS:
            with self.subTest(name=name):
                self.assertNotIn(name, env)
        self.assertEqual(hostenv.host_vars_in(env), [])

    def test_the_path_the_config_folders_and_unrelated_values_stay(self):
        env = hostenv.clean_env({**SESSION_VARS, **KEPT_VALUES})
        self.assertEqual(env, KEPT_VALUES)

    def test_the_four_account_and_provider_values_stay(self):
        env = hostenv.clean_env({**SESSION_VARS, **ACCOUNT_VALUES, **KEPT_VALUES})
        for name, value in ACCOUNT_VALUES.items():
            with self.subTest(name=name):
                self.assertEqual(env[name], value)
        self.assertEqual(hostenv.host_vars_in(env), [])

    def test_a_token_login_leaves_no_session_variable_and_names_the_kept_value(self):
        env = hostenv.clean_env({**SESSION_VARS, 'CLAUDE_CODE_OAUTH_TOKEN': 'tok'})
        self.assertEqual(hostenv.host_vars_in(env), [])
        self.assertEqual(hostenv.kept_account_vars(env), ['CLAUDE_CODE_OAUTH_TOKEN'])
        # the names only: no value reaches the list
        self.assertNotIn('tok', json.dumps(hostenv.kept_account_vars(env)))

    def test_kept_account_vars_is_empty_in_a_chat_that_sets_none(self):
        self.assertEqual(hostenv.kept_account_vars({**SESSION_VARS, **KEPT_VALUES}), [])

    def test_kept_account_vars_is_sorted_and_lists_only_the_set_ones(self):
        env = {'CLAUDE_CODE_USE_VERTEX': '1', 'CLAUDE_CODE_OAUTH_TOKEN': 't', 'PATH': 'x'}
        self.assertEqual(hostenv.kept_account_vars(env),
                         ['CLAUDE_CODE_OAUTH_TOKEN', 'CLAUDE_CODE_USE_VERTEX'])

    def test_host_vars_in_lists_the_session_variables_that_remain_sorted(self):
        env = {**SESSION_VARS, **ACCOUNT_VALUES, **KEPT_VALUES}
        self.assertEqual(hostenv.host_vars_in(env), sorted(SESSION_VARS))

    def test_the_input_mapping_is_not_changed(self):
        source = {**SESSION_VARS, **ACCOUNT_VALUES, **KEPT_VALUES}
        before = dict(source)
        env = hostenv.clean_env(source)
        self.assertEqual(source, before)
        env['ADDED'] = '1'
        self.assertNotIn('ADDED', source)

    def test_the_default_is_the_process_environment(self):
        with unittest.mock.patch.dict(os.environ, {**SESSION_VARS, 'KEEP_ME': '1'}, clear=True):
            env = hostenv.clean_env()
            self.assertEqual(hostenv.host_vars_in(), sorted(SESSION_VARS))
        self.assertEqual(hostenv.host_vars_in(env), [])
        self.assertEqual(env['KEEP_ME'], '1')
        self.assertIsNot(env, os.environ)

    def test_the_rules_by_name(self):
        for name in ('CLAUDECODE', 'CODEX_THREAD_ID', 'GEMINI_CLI', 'OPENCODE', 'ORCA_ANYTHING',
                     'CLAUDE_CODE_ANYTHING', 'CODEX_SANDBOX', 'CODEX_SANDBOX_NETWORK_DISABLED'):
            with self.subTest(removed=name):
                self.assertTrue(hostenv.is_host_var(name))
        for name in ('PATH', 'CLAUDE_CONFIG_DIR', 'CODEX_HOME', 'CLAUDE_API_KEY', 'ORCA',
                     'MY_ORCA_VALUE', 'CODEX_HOME_EXTRA', 'AUTOPILOT_SESSION',
                     *ACCOUNT_VALUES):
            with self.subTest(kept=name):
                self.assertFalse(hostenv.is_host_var(name))

    def test_common_has_no_second_copy_of_the_rules(self):
        self.assertFalse(hasattr(common, 'HOST_SESSION_VARS'))

    def test_host_detection_still_reads_the_launcher_environment(self):
        # detect_host runs before the cleaning: the clean copy no longer shows the host
        with unittest.mock.patch.dict(os.environ, {'CLAUDECODE': '1'}, clear=True):
            self.assertEqual(common.detect_host()['name'], 'claude-code')
            clean = hostenv.clean_env()
        self.assertNotIn('CLAUDECODE', clean)


class EnvFile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'supervisor.env'

    def test_it_returns_the_mapping_and_deletes_the_file(self):
        self.path.write_text(json.dumps({'PATH': '/bin', 'KEEP': '1'}))
        self.assertEqual(hostenv.load_env_file(self.path), {'PATH': '/bin', 'KEEP': '1'})
        self.assertFalse(self.path.exists())

    def test_a_missing_file_returns_none(self):
        self.assertIsNone(hostenv.load_env_file(self.path))

    def test_a_malformed_file_returns_none_and_is_deleted(self):
        self.path.write_text('{not json')
        self.assertIsNone(hostenv.load_env_file(self.path))
        self.assertFalse(self.path.exists())

    def test_a_file_that_is_not_a_mapping_returns_none_and_is_deleted(self):
        self.path.write_text('["PATH", "/bin"]')
        self.assertIsNone(hostenv.load_env_file(self.path))
        self.assertFalse(self.path.exists())

    def test_the_file_is_deleted_a_second_load_finds_nothing(self):
        self.path.write_text('{"A": "1"}')
        hostenv.load_env_file(str(self.path))
        self.assertIsNone(hostenv.load_env_file(str(self.path)))

    def test_every_value_is_a_string(self):
        self.path.write_text(json.dumps({'A': 1, 'B': None}))
        self.assertEqual(hostenv.load_env_file(self.path), {'A': '1', 'B': 'None'})


class RunnerEnvironment(unittest.TestCase):
    def test_the_runner_of_spawn_gets_no_host_variable(self):
        with tempfile.TemporaryDirectory() as tmp:
            sdir = Path(tmp)
            (sdir / 'session.json').write_text(json.dumps({
                'repo': tmp, 'argv': ['ralphex', 'plan.md']}))
            sup = supervisor.Supervisor(sdir)
            try:
                with unittest.mock.patch.dict(os.environ, {**SESSION_VARS, **KEPT_VALUES,
                                                           **ACCOUNT_VALUES}, clear=True), \
                        unittest.mock.patch.object(subprocess, 'Popen') as popen, \
                        unittest.mock.patch.object(threading, 'Thread'):
                    sup.spawn()
                env = popen.call_args.kwargs['env']
            finally:
                sup.log.close()
        self.assertEqual(hostenv.host_vars_in(env), [])
        for name in SESSION_VARS:
            with self.subTest(name=name):
                self.assertNotIn(name, env)
        for name, value in {**ACCOUNT_VALUES, 'CLAUDE_CONFIG_DIR': KEPT_VALUES['CLAUDE_CONFIG_DIR'],
                            'CODEX_HOME': KEPT_VALUES['CODEX_HOME'],
                            'SOME_OTHER_SETTING': 'keep-me'}.items():
            with self.subTest(kept=name):
                self.assertEqual(env[name], value)

    def test_spawn_adds_its_own_values_after_the_cleaning(self):
        with tempfile.TemporaryDirectory() as tmp:
            sdir = Path(tmp)
            (sdir / 'session.json').write_text(json.dumps({
                'repo': tmp, 'argv': ['ralphex', 'plan.md']}))
            sup = supervisor.Supervisor(sdir)
            try:
                with unittest.mock.patch.dict(os.environ, {**SESSION_VARS, 'PATH': '/usr/bin'},
                                              clear=True), \
                        unittest.mock.patch.object(subprocess, 'Popen') as popen, \
                        unittest.mock.patch.object(threading, 'Thread'):
                    sup.spawn()
                env = popen.call_args.kwargs['env']
            finally:
                sup.log.close()
        self.assertEqual(env['AUTOPILOT_SESSION'], str(sdir))
        self.assertEqual(env['PATH'], str(sdir / 'bin') + os.pathsep + '/usr/bin')
        self.assertEqual(env['AUTOPILOT_PYTHON'], sys.executable)
        self.assertEqual(env['NO_COLOR'], '1')
        self.assertEqual(hostenv.host_vars_in(env), [])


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

    def tail(self, method, label):
        return ['--launch-method', method, '--launch-label', label]


class MacLaunch(LaunchBase):
    def test_launchd_bootstraps_a_plist_and_deletes_it(self):
        job, popen = self.launch('darwin')
        self.assertEqual(job.method, 'launchd')
        self.assertTrue(job.label.startswith('autopilot-session-1-'))
        self.assertEqual(self.tools.calls[0][:3], ['launchctl', 'bootstrap', 'gui/501'])
        self.assertEqual(self.tools.calls[0][3], str(self.plist_path))
        self.assertFalse(self.plist_path.exists())
        popen.assert_not_called()
        self.assertEqual(job.attempts, [])

    def test_the_plist_content(self):
        job, _ = self.launch('darwin')
        plist = self.tools.plist
        self.assertEqual(plist['Label'], job.label)
        self.assertTrue(plist['AbandonProcessGroup'])
        self.assertTrue(plist['RunAtLoad'])
        self.assertNotIn('KeepAlive', plist)
        self.assertEqual(plist['WorkingDirectory'], self.repo)
        self.assertEqual(plist['StandardOutPath'], str(self.log))
        self.assertEqual(plist['StandardErrorPath'], str(self.log))
        self.assertEqual(plist['ProgramArguments'],
                         [*self.argv, '--env-file', str(self.env_path),
                          *self.tail('launchd', job.label)])

    def test_no_secret_value_reaches_the_plist_or_any_argv(self):
        self.launch('darwin')
        self.assertNotIn('secret-oauth-token', json.dumps(self.tools.plist))
        for call in self.tools.calls:
            self.assertNotIn('secret-oauth-token', ' '.join(call))

    @unittest.skipIf(os.name == 'nt', 'a mode 0600 file means nothing on Windows')
    def test_the_plist_and_the_env_file_are_private(self):
        self.launch('darwin')
        self.assertEqual(self.tools.plist_mode, 0o600)
        self.assertEqual(self.env_path.stat().st_mode & 0o777, 0o600)

    def test_the_env_file_holds_the_clean_environment(self):
        self.launch('darwin')
        self.assertEqual(json.loads(self.env_path.read_text()), CLEAN_ENV)

    def test_a_failed_bootstrap_falls_back_to_submit(self):
        self.tools.results['launchctl bootstrap'] = (5, 'Bootstrap failed: 5')
        job, popen = self.launch('darwin')
        self.assertEqual(job.method, 'launchctl-submit')
        submit = self.tools.argvs('launchctl', 'submit')[0]
        self.assertEqual(submit[:7], ['launchctl', 'submit', '-l', job.label, '-o',
                                      str(self.log), '-e'])
        self.assertEqual(submit[7:10], [str(self.log), '--', *self.argv[:1]])
        self.assertEqual(submit[9:], [*self.argv, '--env-file', str(self.env_path),
                                      *self.tail('launchctl-submit', job.label)])
        self.assertEqual([m for m, _ in job.attempts], ['launchd'])
        self.assertIn('Bootstrap failed', job.attempts[0][1])
        popen.assert_not_called()
        self.assertFalse(self.plist_path.exists())

    def test_the_env_file_is_rewritten_for_submit(self):
        self.tools.results['launchctl bootstrap'] = (5, 'no')
        self.launch('darwin')
        self.assertEqual(json.loads(self.env_path.read_text()), CLEAN_ENV)

    def test_both_manager_methods_failing_fall_back_to_popen(self):
        self.tools.results['launchctl bootstrap'] = (5, 'no')
        self.tools.results['launchctl submit'] = (1, 'no')
        job, popen = self.launch('darwin')
        self.assertEqual(job.method, 'popen')
        self.assertEqual([m for m, _ in job.attempts], ['launchd', 'launchctl-submit'])
        popen.assert_called_once()
        self.assertFalse(self.env_path.exists())
        self.assertFalse(self.plist_path.exists())
        # the half-made submit job is removed
        self.assertEqual(self.tools.argvs('launchctl', 'remove')[0][2], self.tools.argvs(
            'launchctl', 'submit')[0][3])

    def test_a_missing_launchctl_falls_back_to_popen(self):
        self.tools.results['launchctl bootstrap'] = (None, '[Errno 2] No such file')
        self.tools.results['launchctl submit'] = (None, '[Errno 2] No such file')
        job, _ = self.launch('darwin')
        self.assertEqual(job.method, 'popen')
        self.assertFalse(self.env_path.exists())

    def test_a_stale_env_file_is_replaced(self):
        self.env_path.write_text('old')
        self.launch('darwin')
        self.assertEqual(json.loads(self.env_path.read_text()), CLEAN_ENV)

    def test_stop_boots_the_job_out_and_deletes_the_env_file(self):
        job, _ = self.launch('darwin')
        self.tools.calls.clear()
        job.stop()
        self.assertEqual(self.tools.calls, [['launchctl', 'bootout', f'gui/501/{job.label}']])
        self.assertFalse(self.env_path.exists())

    def test_stop_of_a_submit_job_removes_it(self):
        self.tools.results['launchctl bootstrap'] = (5, 'no')
        job, _ = self.launch('darwin')
        self.tools.calls.clear()
        job.stop()
        self.assertEqual(self.tools.calls, [['launchctl', 'remove', job.label]])
        self.assertFalse(self.env_path.exists())


class LinuxLaunch(LaunchBase):
    def test_systemd_run_argv(self):
        job, popen = self.launch('linux')
        self.assertEqual(job.method, 'systemd-run')
        self.assertEqual(self.tools.calls[0], [
            'systemd-run', '--user', '--collect', f'--unit={job.label}',
            '--property=Type=exec', '--property=KillMode=process',
            f'--property=StandardOutput=append:{self.log}', '--', *self.argv,
            '--env-file', str(self.env_path), *self.tail('systemd-run', job.label)])
        popen.assert_not_called()
        self.assertEqual(json.loads(self.env_path.read_text()), CLEAN_ENV)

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

    def test_a_missing_systemd_run_falls_back_without_a_call(self):
        job, popen = self.launch('linux', which=lambda name: None)
        self.assertEqual(job.method, 'popen')
        self.assertEqual(self.tools.calls, [])
        self.assertEqual(job.attempts[0][0], 'systemd-run')
        self.assertFalse(self.env_path.exists())
        popen.assert_called_once()

    def test_stop_stops_the_unit_resets_it_and_deletes_the_env_file(self):
        job, _ = self.launch('linux')
        self.tools.calls.clear()
        job.stop()
        self.assertEqual(self.tools.calls, [['systemctl', '--user', 'stop', job.label],
                                            ['systemctl', '--user', 'reset-failed', job.label]])
        self.assertFalse(self.env_path.exists())


class WindowsLaunch(LaunchBase):
    def test_the_breakaway_flags_and_env_are_passed_directly(self):
        job, popen = self.launch('windows')
        self.assertEqual(job.method, 'job-breakaway')
        flags = (jobs.CREATE_NEW_PROCESS_GROUP | jobs.DETACHED_PROCESS
                 | jobs.CREATE_BREAKAWAY_FROM_JOB)
        self.assertEqual(popen.call_args.kwargs['creationflags'], flags)
        self.assertEqual(popen.call_args.kwargs['env'], CLEAN_ENV)
        self.assertEqual(popen.call_args.args[0],
                         [*self.argv, *self.tail('job-breakaway', '')])
        self.assertEqual(popen.call_args.kwargs['cwd'], self.repo)
        self.assertEqual(job.pid, 4242)

    def test_no_file_and_no_service_command(self):
        self.launch('windows')
        self.assertEqual(list(self.sdir.glob('supervisor.*')), [self.log])
        self.assertEqual(self.tools.calls, [])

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

    def test_force_popen_uses_the_plain_flags_at_once(self):
        with unittest.mock.patch.object(common, 'detach_kwargs',
                                        return_value={'creationflags': 0x208}):
            job, popen = self.launch('windows', force='popen')
        self.assertEqual(job.method, 'popen')
        popen.assert_called_once()
        self.assertEqual(popen.call_args.kwargs['creationflags'], 0x208)


class PopenMethod(LaunchBase):
    def test_popen_passes_env_directly_writes_no_file_and_names_its_method(self):
        job, popen = self.launch('other')
        self.assertEqual(job.method, 'popen')
        self.assertEqual(job.label, '')
        self.assertEqual(popen.call_args.args[0], [*self.argv, *self.tail('popen', '')])
        self.assertEqual(popen.call_args.kwargs['env'], CLEAN_ENV)
        self.assertEqual(popen.call_args.kwargs['cwd'], self.repo)
        self.assertEqual(popen.call_args.kwargs['stdin'], subprocess.DEVNULL)
        self.assertEqual(popen.call_args.kwargs['stderr'], subprocess.STDOUT)
        for key, value in common.detach_kwargs().items():
            self.assertEqual(popen.call_args.kwargs[key], value)
        self.assertFalse(self.env_path.exists())
        self.assertEqual(self.tools.calls, [])

    def test_force_popen_skips_the_manager_methods(self):
        job, popen = self.launch('darwin', force='popen')
        self.assertEqual(job.method, 'popen')
        self.assertEqual(self.tools.calls, [])
        popen.assert_called_once()
        self.assertEqual(job.attempts, [])

    def test_the_test_hook_forces_popen(self):
        with unittest.mock.patch.dict(os.environ, {jobs.LAUNCH_METHOD_ENV: 'popen'}):
            job, _ = self.launch('linux')
        self.assertEqual(job.method, 'popen')
        self.assertEqual(self.tools.calls, [])

    def test_the_output_goes_to_the_log_file(self):
        _, popen = self.launch('other')
        self.assertEqual(popen.call_args.kwargs['stdout'].name, str(self.log))

    def test_stop_kills_a_running_process_only(self):
        job, popen = self.launch('other')
        with unittest.mock.patch.object(common, 'kill_tree') as kill:
            job.stop()
            kill.assert_called_once_with(4242, graceful=False)
            kill.reset_mock()
            popen.return_value.poll.return_value = 0
            job.stop()
            kill.assert_not_called()
        self.assertEqual(self.tools.calls, [])

    def test_poll_and_pid_use_the_process(self):
        job, popen = self.launch('other')
        self.assertIsNone(job.poll())
        self.assertEqual(job.pid, 4242)
        popen.return_value.poll.return_value = 3
        self.assertEqual(job.poll(), 3)


class ManagerJobState(LaunchBase):
    """`poll()` of a manager job: the pid from state.json, else the manager."""

    def job(self, method):
        return jobs.Job(method, 'autopilot-x-1', self.sdir)

    def write_state(self, **state):
        (self.sdir / 'state.json').write_text(json.dumps(state))

    def test_the_pid_is_unknown_while_the_state_says_starting(self):
        self.write_state(status='starting')
        self.assertIsNone(self.job('launchd').pid)

    def test_the_pid_is_the_one_the_supervisor_wrote(self):
        self.write_state(status='running', pid=777)
        self.assertEqual(self.job('launchd').pid, 777)

    def test_a_missing_state_file_means_no_pid(self):
        self.assertIsNone(self.job('systemd-run').pid)

    def test_a_known_pid_is_checked_by_the_process_table(self):
        self.write_state(status='running', pid=777)
        with unittest.mock.patch.object(common, 'pid_alive', return_value=True):
            self.assertIsNone(self.job('launchd').poll())
        with unittest.mock.patch.object(common, 'pid_alive', return_value=False):
            self.assertEqual(self.job('launchd').poll(), 0)
        self.assertEqual(self.tools.calls, [])

    def test_launchd_asks_launchctl_print_while_the_pid_is_unknown(self):
        self.write_state(status='starting')
        self.tools.results['launchctl print'] = (0, 'state = running\n')
        self.assertIsNone(self.job('launchd').poll())
        self.assertEqual(self.tools.calls[-1], ['launchctl', 'print', 'gui/501/autopilot-x-1'])

    def test_a_loaded_job_that_has_ended_is_exited(self):
        self.write_state(status='starting')
        self.tools.results['launchctl print'] = (
            0, 'state = not running\n\tlast exit code = 78: EX_CONFIG\n')
        self.assertEqual(self.job('launchctl-submit').poll(), 0)

    def test_a_job_that_has_not_started_yet_is_alive(self):
        self.write_state(status='starting')
        self.tools.results['launchctl print'] = (
            0, 'state = not running\n\tlast exit code = (never exited)\n')
        self.assertIsNone(self.job('launchd').poll())

    def test_a_job_the_manager_does_not_know_is_exited(self):
        self.write_state(status='starting')
        self.tools.results['launchctl print'] = (113, 'Could not find service')
        self.assertEqual(self.job('launchd').poll(), 0)

    def test_systemd_states(self):
        self.write_state(status='starting')
        for out, alive in (('active', True), ('activating', True), ('failed', False),
                           ('inactive', False), ('unknown', False)):
            with self.subTest(state=out):
                self.tools.results['systemctl --user is-active'] = (0 if alive else 3, out)
                result = self.job('systemd-run').poll()
                self.assertEqual(result is None, alive)
        self.assertEqual(self.tools.calls[-1],
                         ['systemctl', '--user', 'is-active', 'autopilot-x-1'])

    def test_a_manager_that_cannot_answer_counts_the_job_as_alive(self):
        self.write_state(status='starting')
        self.tools.results['launchctl print'] = (None, 'timed out')
        self.tools.results['systemctl --user is-active'] = (None, 'timed out')
        self.assertIsNone(self.job('launchd').poll())
        self.assertIsNone(self.job('systemd-run').poll())


class ReleaseJob(LaunchBase):
    def test_launchd_boots_the_job_out(self):
        jobs.release_job('launchd', 'autopilot-x-1')
        self.assertEqual(self.tools.calls, [['launchctl', 'bootout', 'gui/501/autopilot-x-1']])

    def test_submit_removes_the_job(self):
        jobs.release_job('launchctl-submit', 'autopilot-x-1')
        self.assertEqual(self.tools.calls, [['launchctl', 'remove', 'autopilot-x-1']])

    def test_the_other_methods_run_nothing(self):
        for method in ('systemd-run', 'job-breakaway', 'popen', ''):
            with self.subTest(method=method):
                jobs.release_job(method, '')
        self.assertEqual(self.tools.calls, [])

    def test_a_failing_tool_never_raises(self):
        with unittest.mock.patch.object(common, 'run_quiet', side_effect=RuntimeError('boom')):
            jobs.release_job('launchd', 'autopilot-x-1')
            jobs.release_job('launchctl-submit', 'autopilot-x-1')


class StartWithoutEnvFile(LaunchBase):
    """A manager can start a job again after its env file is gone."""

    def test_a_missing_file_releases_the_job_and_exits_with_zero(self):
        with self.assertRaises(SystemExit) as raised:
            jobs.load_launch_env(self.env_path, 'launchctl-submit', 'autopilot-x-1')
        self.assertEqual(raised.exception.code, 0)
        self.assertEqual(self.tools.calls, [['launchctl', 'remove', 'autopilot-x-1']])

    def test_a_present_file_returns_the_environment_and_deletes_the_file(self):
        self.env_path.write_text(json.dumps(CLEAN_ENV))
        self.assertEqual(jobs.load_launch_env(self.env_path, 'launchd', 'autopilot-x-1'),
                         CLEAN_ENV)
        self.assertFalse(self.env_path.exists())
        self.assertEqual(self.tools.calls, [])


class Helpers(unittest.TestCase):
    def test_labels_are_valid_and_unique_per_launch(self):
        first = jobs.make_label('/state/sessions/20261206-101800-ab12')
        second = jobs.make_label('/state/sessions/20261206-101800-ab12')
        self.assertNotEqual(first, second)
        self.assertRegex(first, r'^autopilot-20261206-101800-ab12-[0-9a-f]{6}$')
        self.assertRegex(jobs.make_label('/s/a b/we ird!'), r'^autopilot-we-ird-[0-9a-f]{6}$')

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

    def test_every_method_name_is_listed(self):
        self.assertEqual(set(jobs.METHODS),
                         {'launchd', 'launchctl-submit', 'systemd-run', 'job-breakaway', 'popen'})
        self.assertTrue(set(jobs.MANAGER_METHODS) <= set(jobs.METHODS))

    def test_supervise_argv_adds_the_launch_options(self):
        self.assertEqual(jobs.supervise_argv(['a', 'b'], 'popen', ''),
                         ['a', 'b', '--launch-method', 'popen', '--launch-label', ''])
        self.assertEqual(jobs.supervise_argv(['a'], 'launchd', 'l', '/f'),
                         ['a', '--env-file', '/f', '--launch-method', 'launchd',
                          '--launch-label', 'l'])


if __name__ == '__main__':
    unittest.main()
