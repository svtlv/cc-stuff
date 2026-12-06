"""Story 5: the account record, `AP account` and `AP quota-probe`.

Every test uses its own temporary folder. No test changes the live state of the flow runner
(`~/.local/state/autopilot`), and none calls a real model, a real `claude` or a real login.
"""
import ast
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import types
import unittest
import unittest.mock

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / 'autopilot/skills/autopilot/scripts/autopilot.py'
PACKAGE = DRIVER.parent / 'autopilot_driver'
sys.path.insert(0, str(DRIVER.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from autopilot_driver import (  # noqa: E402
    account, chataccount, cli, common, control, flows, hooks, jobs, limits, sessions, supervisor,
    timing)
from test_autopilot import FAKE, python_tool  # noqa: E402
from test_autopilot_flows import FlowRepo  # noqa: E402

DEFAULT = 'default'
FIELDS = ('claude_config_dir', 'codex_home', 'orca_profile')
SECRETS = {'CLAUDE_CODE_OAUTH_TOKEN': 'sk-ant-oat-SECRET-1', 'ANTHROPIC_API_KEY': 'sk-ant-api-SECRET-2',
           'AGROUTER_CLASSIFIER_API_KEY': 'agr-SECRET-3'}


class TempHome(unittest.TestCase):
    """A fresh home folder in a temporary folder, so `~` never reads the real home."""

    def setUp(self):
        self.tmp_home = Path(tempfile.mkdtemp(prefix='ap-account-'))
        self.addCleanup(shutil.rmtree, self.tmp_home, ignore_errors=True)
        patch = unittest.mock.patch.dict(os.environ, {'HOME': str(self.tmp_home),
                                                      'USERPROFILE': str(self.tmp_home)})
        patch.start()
        self.addCleanup(patch.stop)

    def profile_dir(self, name):
        return str(self.tmp_home / 'orca' / 'claude-profiles' / name / 'home')


class CurrentAccount(TempHome):
    def test_no_variable_gives_default_for_all_three_fields(self):
        self.assertEqual(account.current({}), {'claude_config_dir': DEFAULT, 'codex_home': DEFAULT,
                                               'orca_profile': DEFAULT})

    def test_empty_values_give_default(self):
        record = account.current({'CLAUDE_CONFIG_DIR': '', 'CODEX_HOME': '  '})
        self.assertEqual(record, account.current({}))

    def test_the_default_environment_is_os_environ(self):
        with unittest.mock.patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': self.profile_dir('p9')}):
            self.assertEqual(account.current()['orca_profile'], 'p9')

    def test_an_orca_profile_folder_gives_the_profile_id(self):
        path = self.profile_dir('p1')
        record = account.current({'CLAUDE_CONFIG_DIR': path})
        self.assertEqual(record, {'claude_config_dir': path, 'codex_home': DEFAULT,
                                  'orca_profile': 'p1'})

    def test_a_plain_path_outside_claude_profiles_has_no_profile(self):
        path = str(self.tmp_home / 'work' / 'claude-home')
        record = account.current({'CLAUDE_CONFIG_DIR': path})
        self.assertEqual(record['claude_config_dir'], path)
        self.assertEqual(record['orca_profile'], DEFAULT)

    def test_a_path_that_nearly_matches_the_profile_rule_has_no_profile(self):
        for tail in ('claude-profiles/p1', 'claude-profiles/p1/home/x', 'other/p1/home',
                     'claude-profiles/home'):
            with self.subTest(tail=tail):
                record = account.current({'CLAUDE_CONFIG_DIR': str(self.tmp_home / 'o' / tail)})
                self.assertEqual(record['orca_profile'], DEFAULT)

    def test_the_standard_folder_counts_as_default(self):
        for value in ('~/.claude', str(self.tmp_home / '.claude'), str(self.tmp_home / '.claude') + '/',
                      str(self.tmp_home / 'x' / '..' / '.claude'), '~/./.claude'):
            with self.subTest(value=value):
                self.assertEqual(account.current({'CLAUDE_CONFIG_DIR': value}),
                                 account.current({}))

    def test_the_path_is_normalized_without_a_symlink_resolve(self):
        real = self.tmp_home / 'real'
        real.mkdir()
        link = self.tmp_home / 'link'
        try:
            link.symlink_to(real, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest('no symlinks here')
        record = account.current({'CLAUDE_CONFIG_DIR': str(link / 'sub' / '..' / 'x')})
        self.assertEqual(record['claude_config_dir'], str(link / 'x'))

    def test_a_tilde_path_is_expanded(self):
        record = account.current({'CLAUDE_CONFIG_DIR': '~/orca/claude-profiles/p2/home'})
        self.assertEqual(record['claude_config_dir'], self.profile_dir('p2'))
        self.assertEqual(record['orca_profile'], 'p2')

    def test_codex_home_set_and_unset(self):
        path = str(self.tmp_home / 'codex-b')
        self.assertEqual(account.current({'CODEX_HOME': path})['codex_home'], path)
        self.assertEqual(account.current({})['codex_home'], DEFAULT)
        self.assertEqual(account.current({'CODEX_HOME': '~/.codex'})['codex_home'], DEFAULT)
        self.assertEqual(account.current({'CODEX_HOME': str(self.tmp_home / '.codex')})['codex_home'],
                         DEFAULT)
        # the Codex home has no Orca profile of its own
        self.assertEqual(account.current({'CODEX_HOME': path})['orca_profile'], DEFAULT)

    def test_the_record_reads_two_variables_and_nothing_else(self):
        environ = dict(SECRETS, CLAUDE_CONFIG_DIR=self.profile_dir('p1'),
                       CODEX_HOME=str(self.tmp_home / 'cx'), PATH='/usr/bin', HOME=str(self.tmp_home))
        record = account.current(environ)
        self.assertEqual(sorted(record), sorted(FIELDS))
        text = json.dumps(record)
        for value in SECRETS.values():
            self.assertNotIn(value, text)


class RecordHelpers(TempHome):
    def record(self, **changes):
        return dict({'claude_config_dir': self.profile_dir('a'), 'codex_home': DEFAULT,
                     'orca_profile': 'a'}, **changes)

    def test_same_is_true_for_equal_records_and_false_for_one_changed_field(self):
        base = self.record()
        self.assertTrue(account.same(base, dict(base)))
        for field, value in (('claude_config_dir', self.profile_dir('b')), ('codex_home', '/x/y'),
                             ('orca_profile', 'b')):
            with self.subTest(field=field):
                self.assertFalse(account.same(base, self.record(**{field: value})))

    def test_same_ignores_extra_keys_and_key_order(self):
        base = self.record()
        shuffled = {k: base[k] for k in reversed(FIELDS)}
        shuffled['extra'] = 1
        self.assertTrue(account.same(base, shuffled))

    def test_a_missing_or_damaged_record_is_never_the_same(self):
        base = self.record()
        for other in (None, {}, 'x', [], {'claude_config_dir': 'a'}, self.record(codex_home=''),
                      self.record(orca_profile=None), self.record(codex_home=5)):
            with self.subTest(other=other):
                self.assertFalse(account.same(base, other))
                self.assertFalse(account.same(other, base))
        self.assertFalse(account.same(None, None))
        self.assertFalse(account.same({}, {}))

    def test_key_differs_when_only_one_field_differs(self):
        base = self.record()
        keys = {account.key(base)}
        for field, value in (('claude_config_dir', self.profile_dir('b')), ('codex_home', '/x/y'),
                             ('orca_profile', 'b')):
            keys.add(account.key(self.record(**{field: value})))
        self.assertEqual(len(keys), 4)

    def test_key_is_short_stable_and_safe_for_a_file_name(self):
        base = self.record()
        self.assertEqual(account.key(base), account.key(dict(base)))
        self.assertRegex(account.key(base), r'\A[0-9a-f]{16}\Z')
        self.assertEqual(account.key(None), 'unknown')
        self.assertEqual(account.key({}), 'unknown')

    def test_label_is_the_profile_id_else_the_config_folder(self):
        self.assertEqual(account.label(self.record()), 'a')
        path = str(self.tmp_home / 'plain')
        self.assertEqual(account.label(self.record(claude_config_dir=path, orca_profile=DEFAULT)), path)
        self.assertEqual(account.label(account.current({})), DEFAULT)

    def test_label_of_no_record_is_unknown(self):
        for value in (None, {}, 'x', {'claude_config_dir': DEFAULT}, self.record(orca_profile='')):
            with self.subTest(value=value):
                self.assertEqual(account.label(value), 'unknown')

    def test_env_for_sets_the_two_variables_and_keeps_the_others(self):
        base = {'PATH': '/usr/bin', 'KEEP': '1', 'CLAUDE_CONFIG_DIR': '/old', 'CODEX_HOME': '/old2'}
        record = self.record(codex_home='/new/codex')
        env = account.env_for(record, base)
        self.assertEqual(env, {'PATH': '/usr/bin', 'KEEP': '1',
                               'CLAUDE_CONFIG_DIR': record['claude_config_dir'],
                               'CODEX_HOME': '/new/codex'})
        self.assertEqual(base['CLAUDE_CONFIG_DIR'], '/old')  # the base is not changed

    def test_env_for_removes_a_variable_that_the_record_says_is_default(self):
        base = {'PATH': '/usr/bin', 'CLAUDE_CONFIG_DIR': '/old', 'CODEX_HOME': '/old2'}
        record = {'claude_config_dir': DEFAULT, 'codex_home': DEFAULT, 'orca_profile': DEFAULT}
        self.assertEqual(account.env_for(record, base), {'PATH': '/usr/bin'})
        self.assertEqual(account.env_for(record, {'PATH': 'x'}), {'PATH': 'x'})

    def test_env_for_with_no_record_leaves_the_environment_as_it_is(self):
        base = {'PATH': '/usr/bin', 'CLAUDE_CONFIG_DIR': '/old'}
        for value in (None, {}, {'claude_config_dir': 'x'}):
            with self.subTest(value=value):
                env = account.env_for(value, base)
                self.assertEqual(env, base)
                self.assertIsNot(env, base)

    def test_a_current_record_round_trips_through_env_for(self):
        environ = {'CLAUDE_CONFIG_DIR': self.profile_dir('p1'), 'CODEX_HOME': str(self.tmp_home / 'cx')}
        record = account.current(environ)
        self.assertTrue(account.same(record, account.current(account.env_for(record, {}))))
        plain = account.current({})
        self.assertTrue(account.same(plain, account.current(account.env_for(plain, environ))))


class AccountCommand(TempHome):
    def run_main(self, *argv, **env):
        out = io.StringIO()
        with unittest.mock.patch.dict(os.environ, env), contextlib.redirect_stdout(out):
            cli.main(['account', *argv])
        return out.getvalue()

    def test_the_command_prints_the_three_fields_and_the_label(self):
        text = self.run_main(CLAUDE_CONFIG_DIR=self.profile_dir('p1'))
        data = json.loads(text)
        self.assertEqual(sorted(data), sorted(FIELDS + ('label',)))
        self.assertEqual(data['orca_profile'], 'p1')
        self.assertEqual(data['claude_config_dir'], self.profile_dir('p1'))
        self.assertEqual(data['label'], 'p1')
        self.assertEqual(len(text.strip().splitlines()), 1)  # one JSON object

    def test_the_default_environment_has_the_label_default(self):
        with unittest.mock.patch.dict(os.environ):
            os.environ.pop('CLAUDE_CONFIG_DIR', None)
            os.environ.pop('CODEX_HOME', None)
            data = json.loads(self.run_main())
        self.assertEqual(data, {'claude_config_dir': DEFAULT, 'codex_home': DEFAULT,
                                'orca_profile': DEFAULT, 'label': DEFAULT})

    def test_the_json_flag_is_accepted_and_prints_the_same(self):
        env = {'CLAUDE_CONFIG_DIR': self.profile_dir('p1'), 'CODEX_HOME': str(self.tmp_home / 'cx')}
        self.assertEqual(json.loads(self.run_main('--json', **env)), json.loads(self.run_main(**env)))
        args = cli.build_parser().parse_args(['account', '--json'])
        self.assertIs(args.fn, account.cmd_account)

    def test_no_secret_value_appears_in_the_output(self):
        text = self.run_main('--json', CLAUDE_CONFIG_DIR=self.profile_dir('p1'), **SECRETS)
        for name, value in SECRETS.items():
            self.assertNotIn(value, text, name)
            self.assertNotIn(name, text)

    def test_the_entry_file_runs_the_command_in_a_fresh_process(self):
        tmp_state = Path(tempfile.mkdtemp(prefix='ap-account-state-'))
        self.addCleanup(shutil.rmtree, tmp_state, ignore_errors=True)
        env = dict(os.environ, AUTOPILOT_STATE_DIR=str(tmp_state / 'state'),
                   CLAUDE_CONFIG_DIR=self.profile_dir('p7'), CODEX_HOME=str(self.tmp_home / 'cx'),
                   **SECRETS)
        res = subprocess.run([sys.executable, str(DRIVER), 'account'], cwd=str(tmp_state), env=env,
                             capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual((data['orca_profile'], data['label']), ('p7', 'p7'))
        self.assertEqual(data['codex_home'], str(self.tmp_home / 'cx'))
        for value in SECRETS.values():
            self.assertNotIn(value, res.stdout + res.stderr)
        self.assertEqual(list(tmp_state.iterdir()), [])  # the command writes no state


LIMIT_LINE = ('[26-01-01 10:00:02] rate limit detected: "You\'ve hit your limit" in claude output, '
              'waiting 2s before retry...')
# the fields of the record of the profile `A` of the tests
def profile_record(home, name, codex=DEFAULT):
    path = str(home / 'orca' / 'claude-profiles' / name / 'home')
    return {'claude_config_dir': path, 'codex_home': codex, 'orca_profile': name}


class EpisodeAccount(TempHome):
    """The limit episode of the supervisor holds the account of its session (no process)."""

    def setUp(self):
        super().setUp()
        self.tmp_state = Path(tempfile.mkdtemp(prefix='ap-account-sup-'))
        self.addCleanup(shutil.rmtree, self.tmp_state, ignore_errors=True)

    def supervisor(self, **meta):
        sdir = self.tmp_state / 'run'
        (sdir / 'inbox').mkdir(parents=True)
        common.write_json(sdir / 'session.json', {
            'kind': 'run', 'target': 'p.md', 'repo': str(self.tmp_state), 'executor': 'claude',
            'argv': ['ralphex', 'p.md'], 'cli_args': [], 'policy': timing.load_policy(), **meta})
        sup = supervisor.Supervisor(sdir)
        self.addCleanup(sup.log.close)
        return sup

    def test_a_limit_line_opens_an_episode_with_the_account_of_the_session(self):
        record = profile_record(self.tmp_home, 'A')
        sup = self.supervisor(account=record)
        sup.scan_limit(LIMIT_LINE)
        self.assertEqual(sup.state['limit']['account'], record)
        stored = json.loads((sup.sdir / 'state.json').read_text(encoding='utf-8'))
        self.assertEqual(stored['limit']['account'], record)

    def test_a_session_under_the_default_account_has_the_default_record(self):
        record = {'claude_config_dir': DEFAULT, 'codex_home': DEFAULT, 'orca_profile': DEFAULT}
        sup = self.supervisor(account=record)
        with unittest.mock.patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': self.profile_dir('other')}):
            sup.scan_limit(LIMIT_LINE)  # the process environment does not decide: the record does
        self.assertEqual(sup.state['limit']['account'], record)

    def test_the_session_record_with_only_codex_home_set(self):
        record = {'claude_config_dir': DEFAULT, 'codex_home': str(self.tmp_home / 'cx'),
                  'orca_profile': DEFAULT}
        sup = self.supervisor(account=record)
        sup.scan_limit(LIMIT_LINE)
        self.assertEqual(sup.state['limit']['account'], record)
        self.assertEqual(account.label(sup.state['limit']['account']), DEFAULT)

    def test_an_old_session_with_no_record_reads_the_environment_of_the_supervisor(self):
        sup = self.supervisor()
        env = {'CLAUDE_CONFIG_DIR': self.profile_dir('Z')}
        with unittest.mock.patch.dict(os.environ, env):
            sup.scan_limit(LIMIT_LINE)
        self.assertEqual(sup.state['limit']['account'], account.current(env))
        self.assertEqual(sup.state['limit']['account']['orca_profile'], 'Z')

    def test_the_fallback_episode_of_a_limit_exit_has_the_account_too(self):
        record = profile_record(self.tmp_home, 'A')
        sup = self.supervisor(account=record)
        self.assertIsNone(sup.state.get('limit'))  # the exit came with no limit line before it
        sup.state['exit_code'] = 1
        with unittest.mock.patch.object(sup, 'sleep_interruptible', return_value=True):
            self.assertTrue(sup.wait_out_limit('limit hit'))
        self.assertEqual(sup.state['limit']['account'], record)
        self.assertEqual(sup.state['limit']['handled_by'], 'autopilot')

    def test_the_fallback_episode_of_an_old_session_reads_the_environment(self):
        sup = self.supervisor()
        sup.state['exit_code'] = 1
        env = {'CLAUDE_CONFIG_DIR': self.profile_dir('Y')}
        with unittest.mock.patch.dict(os.environ, env), \
                unittest.mock.patch.object(sup, 'sleep_interruptible', return_value=True):
            sup.wait_out_limit('limit hit')
        self.assertEqual(sup.state['limit']['account'], account.current(env))

    def test_an_open_episode_keeps_its_account_when_the_exit_comes(self):
        record = profile_record(self.tmp_home, 'A')
        sup = self.supervisor(account=record)
        sup.scan_limit(LIMIT_LINE)
        sup.state['exit_code'] = 1
        with unittest.mock.patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': self.profile_dir('B')}), \
                unittest.mock.patch.object(sup, 'sleep_interruptible', return_value=True):
            sup.wait_out_limit('limit hit')
        self.assertEqual(sup.state['limit']['account'], record)


class LimitViewAccount(TempHome):
    def test_an_episode_with_a_record_shows_the_profile_label(self):
        view = limits.limit_view({'since': common.now(), 'tool': 'claude',
                                  'account': profile_record(self.tmp_home, 'A')})
        self.assertEqual(view['account'], 'A')

    def test_an_episode_under_the_default_account_shows_default(self):
        record = {'claude_config_dir': DEFAULT, 'codex_home': DEFAULT, 'orca_profile': DEFAULT}
        self.assertEqual(limits.limit_view({'since': common.now(), 'account': record})['account'],
                         DEFAULT)

    def test_a_plain_config_folder_shows_its_path(self):
        path = str(self.tmp_home / 'work')
        record = {'claude_config_dir': path, 'codex_home': DEFAULT, 'orca_profile': DEFAULT}
        self.assertEqual(limits.limit_view({'since': common.now(), 'account': record})['account'],
                         path)

    def test_an_old_episode_with_no_account_key_shows_unknown(self):
        view = limits.limit_view({'since': common.now(), 'tool': 'claude', 'retries': 1})
        self.assertEqual(view['account'], account.UNKNOWN)

    def test_a_damaged_record_shows_unknown_and_never_raises(self):
        for bad in (None, {}, 'A', 7, {'claude_config_dir': 'x'}):
            with self.subTest(bad=bad):
                view = limits.limit_view({'since': common.now(), 'account': bad})
                self.assertEqual(view['account'], account.UNKNOWN)

    def test_no_episode_has_no_view(self):
        self.assertIsNone(limits.limit_view(None))
        self.assertIsNone(limits.limit_view({}))

    def test_the_view_holds_the_label_and_not_the_record(self):
        view = limits.limit_view({'since': common.now(), 'account': profile_record(self.tmp_home, 'A')})
        self.assertIsInstance(view['account'], str)


class SupervisorEnvironment(TempHome):
    """start_job passes the recorded account on purpose (no job starts: launch_job is patched)."""

    def setUp(self):
        super().setUp()
        self.tmp_state = Path(tempfile.mkdtemp(prefix='ap-account-job-'))
        self.addCleanup(shutil.rmtree, self.tmp_state, ignore_errors=True)
        self.sdir = self.tmp_state / 'sessions' / 's1'
        self.sdir.mkdir(parents=True)
        patch = unittest.mock.patch.dict(os.environ, {'AUTOPILOT_STATE_DIR': str(self.tmp_state)})
        patch.start()
        self.addCleanup(patch.stop)

    def job_env(self, record, **environ):
        """The environment that start_job hands to the job, for a session.json with `record`."""
        meta = {} if record is None else {'account': record}
        common.write_json(self.sdir / 'session.json', meta)
        with unittest.mock.patch.dict(os.environ, environ), \
                unittest.mock.patch.object(jobs, 'launch_job') as launch:
            for name in ('CLAUDE_CONFIG_DIR', 'CODEX_HOME'):
                if name not in environ:
                    os.environ.pop(name, None)
            sessions.start_job(self.sdir, str(self.tmp_state))
        launch.assert_called_once()
        return launch.call_args[0][4]

    def test_the_job_gets_the_recorded_values(self):
        record = profile_record(self.tmp_home, 'A', codex=str(self.tmp_home / 'cx'))
        env = self.job_env(record)
        self.assertEqual(env['CLAUDE_CONFIG_DIR'], record['claude_config_dir'])
        self.assertEqual(env['CODEX_HOME'], record['codex_home'])

    def test_the_recorded_value_beats_the_value_of_the_launcher(self):
        record = profile_record(self.tmp_home, 'A')
        env = self.job_env(record, CLAUDE_CONFIG_DIR=self.profile_dir('B'),
                           CODEX_HOME=str(self.tmp_home / 'cx-b'))
        self.assertEqual(env['CLAUDE_CONFIG_DIR'], record['claude_config_dir'])
        self.assertNotIn('CODEX_HOME', env)  # the record says default: the value is dropped

    def test_a_default_record_drops_both_values(self):
        record = {'claude_config_dir': DEFAULT, 'codex_home': DEFAULT, 'orca_profile': DEFAULT}
        env = self.job_env(record, CLAUDE_CONFIG_DIR=self.profile_dir('B'),
                           CODEX_HOME=str(self.tmp_home / 'cx-b'))
        self.assertNotIn('CLAUDE_CONFIG_DIR', env)
        self.assertNotIn('CODEX_HOME', env)

    def test_the_other_values_stay_and_the_state_folder_is_passed(self):
        env = self.job_env(profile_record(self.tmp_home, 'A'), KEEP_ME='1')
        self.assertEqual(env['KEEP_ME'], '1')
        self.assertEqual(env['AUTOPILOT_STATE_DIR'], str(self.tmp_state))

    def test_a_session_with_no_record_keeps_the_environment_as_it_is(self):
        env = self.job_env(None, CLAUDE_CONFIG_DIR=self.profile_dir('B'))
        self.assertEqual(env['CLAUDE_CONFIG_DIR'], self.profile_dir('B'))

    def test_the_host_variables_are_still_cleaned(self):
        env = self.job_env(profile_record(self.tmp_home, 'A'), CLAUDECODE='1',
                           ORCA_AGENT_SESSION_ID='x')
        self.assertNotIn('CLAUDECODE', env)
        self.assertNotIn('ORCA_AGENT_SESSION_ID', env)

    def test_the_token_values_of_the_launcher_still_reach_the_job(self):
        # the record omits them, but the login of the account must work in the runner
        env = self.job_env(profile_record(self.tmp_home, 'A'), **SECRETS)
        for name, value in SECRETS.items():
            self.assertEqual(env[name], value)


class ResumeKeys(unittest.TestCase):
    def test_account_is_a_key_that_start_session_writes_itself(self):
        self.assertIn('account', control.SESSION_KEYS)

    def test_resume_extra_drops_the_old_account(self):
        meta = {'kind': 'run', 'target': 'p.md', 'account': {'orca_profile': 'A'}, 'step': '1',
                'design': 'd.md', 'context': None}
        self.assertEqual(control.resume_extra(meta), {'step': '1', 'design': 'd.md', 'context': None})


class DriverProcess(TempHome):
    """Real driver processes with the fake runner: the account in the files of a session."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='ap-account-run-'))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.repo = self.tmp / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q'], cwd=self.repo, check=True)
        fake = self.tmp / ('fake-cli.py' if os.name == 'nt' else 'fake-cli')
        fake.write_text(f'#!{sys.executable}\n' + FAKE, encoding='utf-8')
        fake.chmod(0o755)
        clis = self.tmp / 'bin'
        clis.mkdir()
        for name in ('claude', 'codex'):
            python_tool(clis / name, ("import json, sys\nif '--version' in sys.argv:\n"
                                      "    print('cli 0.169.0')\nelif 'auth' in sys.argv:\n"
                                      "    print(json.dumps({'loggedIn': True}))\nelse:\n"
                                      "    print('No findings.')\n"))
        self.state = self.tmp / 'state'
        self.env = dict(os.environ, AUTOPILOT_CLI=str(fake), AUTOPILOT_STATE_DIR=str(self.state),
                        AUTOPILOT_BACKOFF='0', AUTOPILOT_NO_ROUTER='1', AUTOPILOT_LIMIT_MIN='1',
                        AUTOPILOT_CODEX_LOGIN_OK='1', AUTOPILOT_LAUNCH_METHOD='popen',
                        AUTOPILOT_SLEEP_GUARD='off', AUTOPILOT_WAKE='off', PYTHONUTF8='1',
                        RALPHEX_CONFIG_DIR=str(self.tmp / 'no-runner-config'),
                        AGROUTER_CONFIG_DIR=str(self.tmp / 'no-router-config'),
                        AUTOPILOT_CONFIG=str(self.tmp / 'no-autopilot-config'),
                        AUTOPILOT_DRIVER_DIR=str(DRIVER.parent), FAKE_COUNTER=str(self.tmp / 'counter'),
                        PATH=str(clis) + os.pathsep + os.environ['PATH'])
        for var in ('ORCA_TERMINAL_HANDLE', 'TMUX', 'TMUX_PANE', 'WEZTERM_PANE', 'KITTY_WINDOW_ID',
                    'KITTY_LISTEN_ON', 'ITERM_SESSION_ID', 'CLAUDE_CODE_SESSION_ID',
                    'CODEX_THREAD_ID', 'CLAUDE_CONFIG_DIR', 'CODEX_HOME'):
            self.env.pop(var, None)
        super().setUp()
        (self.repo / 'p.md').write_text('### Task 1: a\n- [ ] a\n', encoding='utf-8')

    def drive(self, *args, **env):
        res = subprocess.run([sys.executable, str(DRIVER), *args], cwd=self.repo,
                             env=dict(self.env, **env), capture_output=True, text=True,
                             encoding='utf-8', timeout=60)
        self.assertTrue(res.stdout.strip(), res.stderr)
        return json.loads(res.stdout.strip().splitlines()[-1])

    def until(self, sid, status):
        since, deadline, rep = 0, time.time() + 40, None
        while time.time() < deadline:
            rep = self.drive('wait', sid, '--timeout', '20', '--since', str(since))
            if rep['status'] == status:
                return rep
            since = rep['seq']
        self.fail(f'never reached {status}: {rep}')

    def sdir(self, sid):
        return self.state / 'sessions' / sid

    def meta(self, sid):
        return json.loads((self.sdir(sid) / 'session.json').read_text(encoding='utf-8'))

    def decisions(self, sid):
        lines = (self.sdir(sid) / 'decisions.jsonl').read_text(encoding='utf-8').splitlines()
        return [json.loads(line) for line in lines if line.strip()]

    def test_a_session_under_profile_a_records_a_in_session_json_and_in_its_limit_episode(self):
        record = profile_record(self.tmp_home, 'A')
        start = self.drive('run', '--plan', 'p.md', FAKE_MODE='limit-wait',
                           CLAUDE_CONFIG_DIR=record['claude_config_dir'])
        sid = start['session']
        self.assertEqual(self.meta(sid)['account'], record)
        rep = self.drive('wait', sid, '--timeout', '20')
        self.assertEqual(rep['limit']['account'], 'A')  # the label of the episode of the limit line
        self.assertEqual(json.loads((self.sdir(sid) / 'state.json').read_text())['limit']['account'],
                         record)
        self.until(sid, 'done')

    def test_a_session_with_no_variable_records_default(self):
        sid = self.drive('run', '--plan', 'p.md', FAKE_MODE='env')['session']
        self.assertEqual(self.meta(sid)['account'],
                         {'claude_config_dir': DEFAULT, 'codex_home': DEFAULT, 'orca_profile': DEFAULT})
        self.until(sid, 'done')

    def test_a_session_with_only_codex_home_set(self):
        cx = str(self.tmp_home / 'cx')
        sid = self.drive('run', '--plan', 'p.md', FAKE_MODE='env', CODEX_HOME=cx)['session']
        self.assertEqual(self.meta(sid)['account'],
                         {'claude_config_dir': DEFAULT, 'codex_home': cx, 'orca_profile': DEFAULT})
        self.until(sid, 'done')

    def test_the_decision_log_names_the_account(self):
        sid = self.drive('run', '--plan', 'p.md', FAKE_MODE='env',
                         CLAUDE_CONFIG_DIR=self.profile_dir('A'))['session']
        notes = [d for d in self.decisions(sid) if d.get('text') == 'account: A']
        self.assertEqual(len(notes), 1)
        self.assertEqual((notes[0]['kind'], notes[0]['by']), ('note', 'autopilot'))
        self.until(sid, 'done')

    def test_resume_from_a_chat_under_profile_b_records_b_and_not_a(self):
        first = self.drive('run', '--plan', 'p.md', FAKE_MODE='env',
                           CLAUDE_CONFIG_DIR=self.profile_dir('A'))['session']
        self.until(first, 'done')
        self.assertEqual(self.meta(first)['account']['orca_profile'], 'A')
        resumed = self.drive('resume', first, FAKE_MODE='env',
                             CLAUDE_CONFIG_DIR=self.profile_dir('B'))['session']
        self.assertNotEqual(resumed, first)
        self.assertEqual(self.meta(resumed)['account'], profile_record(self.tmp_home, 'B'))
        self.assertEqual(self.meta(first)['account']['orca_profile'], 'A')  # the old record stays
        self.assertIn('account: B', [d.get('text') for d in self.decisions(resumed)])
        self.until(resumed, 'done')

    def test_the_runner_runs_under_the_recorded_account(self):
        cli_file = self.tmp / 'show-account'
        python_tool(cli_file, "import os\nprint('CFG=' + os.environ.get('CLAUDE_CONFIG_DIR', 'unset'))\n"
                              "print('CDX=' + os.environ.get('CODEX_HOME', 'unset'))\n")
        cx = str(self.tmp_home / 'cx')
        sid = self.drive('run', '--plan', 'p.md', AUTOPILOT_CLI=str(cli_file),
                         CLAUDE_CONFIG_DIR=self.profile_dir('A'), CODEX_HOME=cx)['session']
        log = Path(self.until(sid, 'done')['log']).read_text(encoding='utf-8')
        self.assertIn('CFG=' + self.profile_dir('A'), log)
        self.assertIn('CDX=' + cx, log)
        # a session of the default account runs with neither variable
        sid = self.drive('run', '--plan', 'p.md', AUTOPILOT_CLI=str(cli_file))['session']
        log = Path(self.until(sid, 'done')['log']).read_text(encoding='utf-8')
        self.assertIn('CFG=unset', log)
        self.assertIn('CDX=unset', log)

    def test_no_token_value_reaches_the_files_of_the_session(self):
        sid = self.drive('run', '--plan', 'p.md', FAKE_MODE='env',
                         CLAUDE_CONFIG_DIR=self.profile_dir('A'), **SECRETS)['session']
        self.until(sid, 'done')
        files = [f for f in self.sdir(sid).rglob('*') if f.is_file()]
        self.assertTrue(any(f.name == 'session.json' for f in files))
        for path in files:
            text = path.read_text(encoding='utf-8', errors='replace')
            for name, value in SECRETS.items():
                self.assertNotIn(value, text, f'{name} in {path.name}')
        for name in ('session.json', 'state.json', 'decisions.jsonl'):
            self.assertTrue((self.sdir(sid) / name).exists(), name)


class ChatAccountFlow(FlowRepo):
    """The account of the chat in flow.json: `flow next`, the hooks and the owner lookup.

    The flow lives in the state folder of the test (a fresh temporary folder, never a real flow).
    """

    def setUp(self):
        super().setUp()
        # the hook of an in-process test changes the folder to the repository: restore it before
        # the temporary folder goes, or the next test starts in a folder that no longer exists
        self.addCleanup(os.chdir, os.getcwd())
        self.home = Path(self.tmp.name) / 'home'
        self.home.mkdir()
        for var in ('CLAUDE_CONFIG_DIR', 'CODEX_HOME'):
            self.env.pop(var, None)
        self.env.update(HOME=str(self.home), USERPROFILE=str(self.home))
        patcher = unittest.mock.patch.dict(os.environ, {'HOME': str(self.home),
                                                        'USERPROFILE': str(self.home)})
        patcher.start()
        self.addCleanup(patcher.stop)
        for var in ('CLAUDE_CONFIG_DIR', 'CODEX_HOME'):
            os.environ.pop(var, None)  # patch.dict puts them back after the test

    def profile(self, name):
        return str(self.home / 'orca' / 'claude-profiles' / name / 'home')

    def start(self, chat='chat-1'):
        """A flow that `chat` started (the owner is the chat id, as `flow start` writes it)."""
        env = dict(self.env, CLAUDE_CODE_SESSION_ID=chat)
        return self.ap('flow', 'start', '--kind', 'complex', '--task', 'build the digest',
                       env=env)['flow']

    def flow_next(self, flow, chat, **env):
        """`flow next` of `chat` under the given environment; it ends at once (timeout 0)."""
        return self.ap('flow', 'next', '--flow', flow, '--timeout', '0', '--json',
                       env=dict(self.env, CLAUDE_CODE_SESSION_ID=chat, **env))

    def hook(self, event, chat, check=True, **env):
        res = subprocess.run([sys.executable, str(DRIVER), 'hook', event], cwd=self.repo,
                             env=dict(self.env, **env), input=json.dumps(
                                 {'session_id': chat, 'cwd': str(self.repo)}),
                             capture_output=True, text=True, timeout=60)
        if check:
            self.assertEqual(res.returncode, 0, res.stderr)
        return res

    def flow_file(self, flow):
        return self.state / 'flows' / flow / 'flow.json'

    def record(self, flow):
        info = self.flow_json(flow)
        return info.get('chat_account'), info.get('chat_account_owner'), info.get('chat_account_at')

    def test_flow_next_records_the_account_the_owner_and_the_time(self):
        flow = self.start()
        self.assertEqual(self.record(flow), (None, None, None))
        self.flow_next(flow, 'chat-1', CLAUDE_CONFIG_DIR=self.profile('A'))
        record, owner, at = self.record(flow)
        self.assertEqual(record, account.current({'CLAUDE_CONFIG_DIR': self.profile('A')}))
        self.assertEqual(record['orca_profile'], 'A')
        self.assertEqual(owner, 'chat-1')
        self.assertLessEqual(abs(at - time.time()), 60)

    def test_a_flow_with_the_right_owner_but_no_record_gets_one_from_flow_next(self):
        flow = self.start()  # `flow start` made chat-1 the owner: the owner block does not run
        self.assertEqual(self.flow_json(flow)['owner'], 'chat-1')
        self.flow_next(flow, 'chat-1')
        record, owner, _at = self.record(flow)
        self.assertEqual(record, account.current({}))  # no variable: the default account
        self.assertEqual(owner, 'chat-1')

    def test_a_new_chat_under_profile_b_replaces_the_record(self):
        flow = self.start()
        self.flow_next(flow, 'chat-1', CLAUDE_CONFIG_DIR=self.profile('A'))
        self.flow_next(flow, 'chat-2', CLAUDE_CONFIG_DIR=self.profile('B'))
        record, owner, _at = self.record(flow)
        self.assertEqual((record['orca_profile'], owner), ('B', 'chat-2'))
        self.assertEqual(self.flow_json(flow)['owner'], 'chat-2')

    def test_a_switch_of_the_account_inside_the_same_chat_replaces_the_record(self):
        flow = self.start()
        self.flow_next(flow, 'chat-1', CLAUDE_CONFIG_DIR=self.profile('A'))
        self.flow_next(flow, 'chat-1', CLAUDE_CONFIG_DIR=self.profile('B'), CODEX_HOME='/x/codex')
        record, owner, _at = self.record(flow)
        self.assertEqual((record['orca_profile'], record['codex_home'], owner),
                         ('B', '/x/codex', 'chat-1'))

    def test_the_same_account_does_not_write_the_file_again(self):
        flow = self.start()
        self.flow_next(flow, 'chat-1', CLAUDE_CONFIG_DIR=self.profile('A'))
        path = self.flow_file(flow)
        os.utime(path, (1_000_000, 1_000_000))  # an old mark: any write would move it
        before = self.record(flow)
        with unittest.mock.patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': self.profile('A')}):
            self.assertFalse(chataccount.record_chat(flow, 'chat-1'))
        self.assertEqual(path.stat().st_mtime, 1_000_000)
        self.assertEqual(self.record(flow), before)
        with unittest.mock.patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': self.profile('B')}):
            self.assertTrue(chataccount.record_chat(flow, 'chat-1'))
        self.assertGreater(path.stat().st_mtime, 1_000_000)

    def test_a_flow_that_does_not_exist_raises_nothing(self):
        self.assertFalse(chataccount.record_chat('flow-20260101-000000-dead', 'chat-1'))
        self.assertFalse(chataccount.record_chat('not a flow id', 'chat-1'))
        self.assertFalse(chataccount.record_chat(None, 'chat-1'))
        self.assertFalse((self.state / 'flows').exists() and any((self.state / 'flows').iterdir()))

    def test_a_flow_that_vanishes_under_the_lock_raises_nothing(self):
        flow = self.start()
        with unittest.mock.patch.object(chataccount, 'edit_flow',
                                        side_effect=flows.FlowError('gone')):
            self.assertFalse(chataccount.record_chat(flow, 'chat-1'))

    def test_the_hook_of_the_owner_records_the_account_when_no_flow_needs_attention(self):
        flow = self.start()
        # nothing runs and no question is open: the hook has nothing to say, and still records
        res = self.hook('prompt', 'chat-1', CLAUDE_CONFIG_DIR=self.profile('A'))
        self.assertEqual(res.stdout.strip(), '')
        record, owner, _at = self.record(flow)
        self.assertEqual((record['orca_profile'], owner), ('A', 'chat-1'))

    def test_the_session_start_hook_records_too_and_a_switch_shows_up_on_the_next_prompt(self):
        flow = self.start()
        self.hook('session-start', 'chat-1', CLAUDE_CONFIG_DIR=self.profile('A'))
        self.assertEqual(self.record(flow)[0]['orca_profile'], 'A')
        self.hook('prompt', 'chat-1', CLAUDE_CONFIG_DIR=self.profile('B'))
        self.assertEqual(self.record(flow)[0]['orca_profile'], 'B')

    def test_the_hook_of_another_chat_does_not_record(self):
        flow = self.start('chat-1')
        before = self.flow_json(flow)
        self.hook('prompt', 'chat-2', CLAUDE_CONFIG_DIR=self.profile('B'))
        self.hook('session-start', 'chat-2', CLAUDE_CONFIG_DIR=self.profile('B'))
        self.assertEqual(self.flow_json(flow), before)
        self.assertEqual(self.record(flow), (None, None, None))

    def test_a_new_chat_records_nothing_until_it_runs_flow_next(self):
        flow = self.start('chat-1')
        self.flow_next(flow, 'chat-1', CLAUDE_CONFIG_DIR=self.profile('A'))
        # the user switches the profile and opens chat-2: it is not the owner yet
        self.hook('session-start', 'chat-2', CLAUDE_CONFIG_DIR=self.profile('B'))
        self.hook('prompt', 'chat-2', CLAUDE_CONFIG_DIR=self.profile('B'))
        record, owner, _at = self.record(flow)
        self.assertEqual((record['orca_profile'], owner), ('A', 'chat-1'))  # stale, by the rule
        self.flow_next(flow, 'chat-2', CLAUDE_CONFIG_DIR=self.profile('B'))
        record, owner, _at = self.record(flow)
        self.assertEqual((record['orca_profile'], owner), ('B', 'chat-2'))
        # now chat-2 is the owner: its hooks follow a later switch
        self.hook('prompt', 'chat-2', CLAUDE_CONFIG_DIR=self.profile('C'))
        self.assertEqual(self.record(flow)[0]['orca_profile'], 'C')
        self.hook('prompt', 'chat-1', CLAUDE_CONFIG_DIR=self.profile('A'))
        self.assertEqual(self.record(flow)[0]['orca_profile'], 'C')  # chat-1 lost the flow

    def test_the_stop_event_never_records(self):
        flow = self.start()
        self.hook('stop', 'chat-1', CLAUDE_CONFIG_DIR=self.profile('A'))
        self.assertEqual(self.record(flow), (None, None, None))

    def test_a_hook_error_gives_no_output_and_exit_0(self):
        self.start()
        data = json.dumps({'session_id': 'chat-1', 'cwd': str(self.repo)})
        out = io.StringIO()
        with unittest.mock.patch.object(chataccount, 'record_chat', side_effect=RuntimeError('x')), \
                unittest.mock.patch.object(sys, 'stdin', io.StringIO(data)), \
                contextlib.redirect_stdout(out):
            hooks.cmd_hook(types.SimpleNamespace(event='prompt'))
        self.assertEqual(out.getvalue(), '')
        # a lookup error is ignored the same way
        with unittest.mock.patch.object(chataccount, 'flows_of_chat', side_effect=OSError('x')), \
                unittest.mock.patch.object(sys, 'stdin', io.StringIO(data)), \
                contextlib.redirect_stdout(out):
            hooks.cmd_hook(types.SimpleNamespace(event='session-start'))
        self.assertEqual(out.getvalue(), '')

    def test_a_hook_that_cannot_record_still_tells_about_a_flow_that_needs_attention(self):
        flow = self.start('chat-1')
        self.ap('flow', 'claim', '--flow', flow, '--worker', 'triage-1', '--stage', 'triage')
        data = json.dumps({'session_id': 'chat-2', 'cwd': str(self.repo)})
        out = io.StringIO()
        with unittest.mock.patch.object(chataccount, 'flows_of_chat', side_effect=OSError('x')), \
                unittest.mock.patch.object(sys, 'stdin', io.StringIO(data)), \
                contextlib.redirect_stdout(out), \
                unittest.mock.patch.dict(os.environ, {'AUTOPILOT_STATE_DIR': str(self.state)}):
            hooks.cmd_hook(types.SimpleNamespace(event='session-start'))
        self.assertIn(flow, out.getvalue())

    def test_the_flow_file_holds_no_token_value(self):
        flow = self.start()
        self.flow_next(flow, 'chat-1', CLAUDE_CONFIG_DIR=self.profile('A'), **SECRETS)
        self.hook('prompt', 'chat-1', CLAUDE_CONFIG_DIR=self.profile('A'), **SECRETS)
        for path in (self.state / 'flows' / flow).rglob('*'):
            if path.is_file():
                text = path.read_text(encoding='utf-8', errors='replace')
                for name, value in SECRETS.items():
                    self.assertNotIn(value, text, f'{name} in {path.name}')

    def make_flows(self, count, owner='chat-1'):
        """`count` flow folders with a flow.json, each with a later modification time."""
        names = []
        for i in range(count):
            name = f'flow-20261201-1000{i:02d}-{i:04x}'
            folder = self.state / 'flows' / name
            folder.mkdir(parents=True)
            common.write_json(folder / 'flow.json', {'flow': name, 'owner': owner})
            os.utime(folder, (1_000_000 + i, 1_000_000 + i))
            names.append(name)
        return names

    def test_flows_of_chat_reads_at_most_20_folders_and_never_calls_flow_list(self):
        names = self.make_flows(25)
        real = chataccount.load_flow
        with unittest.mock.patch.object(chataccount, 'load_flow', side_effect=real) as load, \
                unittest.mock.patch('autopilot_driver.flowwatch.flow_list',
                                    side_effect=AssertionError('flow_list is too heavy')), \
                unittest.mock.patch('autopilot_driver.hooks.flow_list',
                                    side_effect=AssertionError('flow_list is too heavy')):
            found = chataccount.flows_of_chat('chat-1')
        self.assertEqual(load.call_count, 20)
        self.assertEqual(sorted(found), sorted(names[5:]))  # the 20 newest by modification time

    def test_flows_of_chat_returns_only_the_flows_of_that_chat(self):
        mine = self.make_flows(3)
        other = self.state / 'flows' / 'flow-20261201-200000-beef'
        other.mkdir()
        common.write_json(other / 'flow.json', {'owner': 'chat-2'})
        (self.state / 'flows' / 'flow-20261201-200001-beef').mkdir()  # no flow.json (a v1 folder)
        (self.state / 'flows' / 'stray.txt').write_text('x', encoding='utf-8')
        self.assertEqual(sorted(chataccount.flows_of_chat('chat-1')), sorted(mine))
        self.assertEqual(chataccount.flows_of_chat('chat-2'), [other.name])
        self.assertEqual(chataccount.flows_of_chat('chat-3'), [])

    def test_flows_of_chat_has_nothing_to_find_for_no_chat_or_no_folder(self):
        self.assertEqual(chataccount.flows_of_chat('chat-1'), [])  # no flows folder yet
        self.make_flows(2, owner=None)
        for chat in ('', None):
            self.assertEqual(chataccount.flows_of_chat(chat), [])

    def test_a_steady_chat_does_only_a_scan_and_no_write(self):
        flow = self.start()
        self.hook('prompt', 'chat-1', CLAUDE_CONFIG_DIR=self.profile('A'))
        path = self.flow_file(flow)
        os.utime(path, (1_000_000, 1_000_000))
        self.hook('prompt', 'chat-1', CLAUDE_CONFIG_DIR=self.profile('A'))
        self.hook('session-start', 'chat-1', CLAUDE_CONFIG_DIR=self.profile('A'))
        self.assertEqual(path.stat().st_mtime, 1_000_000)


class ModuleLayer(unittest.TestCase):
    def package_imports(self, name):
        """The sibling modules that a module of the package imports (relative imports)."""
        tree = ast.parse((PACKAGE / name).read_text(encoding='utf-8'))
        found = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level:
                if node.module:
                    found.add(node.module.split('.')[0])
                else:
                    found.update(alias.name.split('.')[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module and \
                    node.module.split('.')[0] == 'autopilot_driver':
                found.update(alias.name for alias in node.names)
            elif isinstance(node, ast.Import):
                found.update(a.name.split('.')[1] for a in node.names
                             if a.name.startswith('autopilot_driver.'))
        return found

    def test_account_imports_only_common_and_hostenv_from_the_package(self):
        found = self.package_imports('account.py')
        self.assertLessEqual(found, {'common', 'hostenv'})
        for name in ('sessions', 'flows', 'quota', 'limits', 'control', 'supervisor'):
            self.assertNotIn(name, found)

    def test_chataccount_imports_only_account_common_and_flows_from_the_package(self):
        found = self.package_imports('chataccount.py')
        self.assertLessEqual(found, {'account', 'common', 'flows'})
        for name in ('sessions', 'flowwatch', 'hooks', 'quota', 'limits', 'supervisor'):
            self.assertNotIn(name, found)

    def test_the_hooks_and_the_flow_watcher_import_chataccount(self):
        self.assertIn('chataccount', self.package_imports('hooks.py'))
        self.assertIn('chataccount', self.package_imports('flowwatch.py'))

    def test_the_import_helper_sees_a_forbidden_import(self):
        # the check above must be able to fail: run the helper on a module that has imports
        self.assertIn('common', self.package_imports('sessions.py'))


if __name__ == '__main__':
    unittest.main()
