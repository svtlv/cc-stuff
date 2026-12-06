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
import unittest
import unittest.mock

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / 'autopilot/skills/autopilot/scripts/autopilot.py'
PACKAGE = DRIVER.parent / 'autopilot_driver'
sys.path.insert(0, str(DRIVER.parent))
from autopilot_driver import account, cli  # noqa: E402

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

    def test_the_import_helper_sees_a_forbidden_import(self):
        # the check above must be able to fail: run the helper on a module that has imports
        self.assertIn('common', self.package_imports('sessions.py'))


if __name__ == '__main__':
    unittest.main()
