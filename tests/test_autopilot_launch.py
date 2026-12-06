"""Start the supervisor outside the host: the clean environment, the user job, the sleep guard
and the host-lifetime probe (Story 1 of the limit-recovery epic)."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
import unittest.mock

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / 'autopilot/skills/autopilot/scripts/autopilot.py'
sys.path.insert(0, str(DRIVER.parent))
from autopilot_driver import common, hostenv, supervisor  # noqa: E402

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


if __name__ == '__main__':
    unittest.main()
