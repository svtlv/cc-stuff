"""Stories 5 and 6: the account record, `AP account` and `AP quota-probe`.

Every test uses its own temporary folder. No test changes the live state of the flow runner
(`~/.local/state/autopilot`), and none calls a real model, a real `claude` or a real login.
"""
import ast
import contextlib
import hashlib
from datetime import datetime, timezone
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

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / 'autopilot/skills/autopilot/scripts/autopilot.py'
PACKAGE = DRIVER.parent / 'autopilot_driver'
sys.path.insert(0, str(DRIVER.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from autopilot_driver import (  # noqa: E402
    account, chataccount, cli, common, control, flows, hooks, jobs, limits, quota, sessions,
    supervisor, timing)
import temp_home  # noqa: E402
import autopilot_ready  # noqa: E402
from test_autopilot import FAKE, python_tool  # noqa: E402
from test_autopilot_flows import FlowRepo  # noqa: E402

DEFAULT = 'default'
UNKNOWN = 'unknown'
FIELDS = ('claude_config_dir', 'codex_home', 'orca_profile')
SECRETS = {'CLAUDE_CODE_OAUTH_TOKEN': 'sk-ant-oat-SECRET-1', 'ANTHROPIC_API_KEY': 'sk-ant-api-SECRET-2',
           'AGROUTER_CLASSIFIER_API_KEY': 'agr-SECRET-3'}
UUID_A = '11111111-aaaa-4aaa-8aaa-111111111111'
UUID_B = '22222222-bbbb-4bbb-8bbb-222222222222'


def id_for(uuid):
    """The `account_id` of an account uuid: 12 hex characters of its SHA-256."""
    return hashlib.sha256(uuid.encode('utf-8')).hexdigest()[:12]


def write_login(folder, uuid):
    """A fake `.claude.json` in `folder`, with the private values of a real one."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / '.claude.json').write_text(json.dumps({
        'numStartups': 3, 'primaryApiKey': 'sk-ant-SECRET-4',
        'oauthAccount': {'accountUuid': uuid, 'emailAddress': 'someone@example.com',
                         'organizationName': 'Example Org'}}), encoding='utf-8')


class TempHome(unittest.TestCase):
    """A fresh home folder in a temporary folder, so `~` never reads the real home."""

    def setUp(self):
        self.tmp_home = Path(tempfile.mkdtemp(prefix='ap-account-'))
        self.addCleanup(shutil.rmtree, self.tmp_home, ignore_errors=True)
        patch = unittest.mock.patch.dict(os.environ, {'HOME': str(self.tmp_home),
                                                      'USERPROFILE': str(self.tmp_home)})
        patch.start()
        self.addCleanup(patch.stop)
        for name in ('CLAUDE_CONFIG_DIR', 'CODEX_HOME'):  # the account of the caller
            os.environ.pop(name, None)  # patch.dict restores them

    def profile_dir(self, name):
        return str(self.tmp_home / 'orca' / 'claude-profiles' / name / 'home')


class CurrentAccount(TempHome):
    def test_no_variable_gives_default_for_all_three_fields(self):
        self.assertEqual(account.current({}), {'claude_config_dir': DEFAULT, 'codex_home': DEFAULT,
                                               'orca_profile': DEFAULT, 'account_id': UNKNOWN})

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
                                  'orca_profile': 'p1', 'account_id': UNKNOWN})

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
        self.assertEqual(sorted(record), sorted(FIELDS + ('account_id',)))
        text = json.dumps(record)
        for value in SECRETS.values():
            self.assertNotIn(value, text)


class AccountId(TempHome):
    """The short hash of the login of a Claude folder (Story 6)."""

    def test_the_default_account_reads_the_file_of_the_home_folder(self):
        write_login(self.tmp_home, UUID_A)
        record = account.current({})
        self.assertEqual(record['account_id'], id_for(UUID_A))
        self.assertRegex(record['account_id'], r'\A[0-9a-f]{12}\Z')
        self.assertEqual(account.current({'CODEX_HOME': str(self.tmp_home / 'cx')})['account_id'],
                         id_for(UUID_A))  # the Codex home has no part in it

    def test_a_config_folder_reads_its_own_file_and_not_the_one_of_the_home_folder(self):
        write_login(self.tmp_home, UUID_A)
        write_login(self.profile_dir('b'), UUID_B)
        env = {'CLAUDE_CONFIG_DIR': self.profile_dir('b')}
        self.assertEqual(account.current(env)['account_id'], id_for(UUID_B))
        env = {'CLAUDE_CONFIG_DIR': self.profile_dir('empty')}
        self.assertEqual(account.current(env)['account_id'], UNKNOWN)

    def test_a_new_login_in_the_same_folder_gives_another_id(self):
        write_login(self.tmp_home, UUID_A)
        before = account.current({})
        write_login(self.tmp_home, UUID_B)
        after = account.current({})
        self.assertNotEqual(before['account_id'], after['account_id'])
        self.assertFalse(account.same(before, after))

    def test_a_missing_damaged_or_unreadable_file_gives_unknown(self):
        path = self.tmp_home / '.claude.json'
        self.assertEqual(account.current({})['account_id'], UNKNOWN)  # no file
        for text in ('', '{', 'null', '[]', '5', '"x"', '{}', '{"oauthAccount": null}',
                     '{"oauthAccount": "x"}', '{"oauthAccount": []}', '{"oauthAccount": {}}',
                     '{"oauthAccount": {"accountUuid": null}}', '{"oauthAccount": {"accountUuid": 5}}',
                     '{"oauthAccount": {"accountUuid": ""}}', '{"oauthAccount": {"accountUuid": "  "}}',
                     '{"oauthAccount": {"accountUuid": ["x"]}}',
                     '{"oauthAccount": {"accountUuid": "\\ud800"}}', '[' * 200000):
            with self.subTest(text=text[:40]):
                path.write_text(text, encoding='utf-8')
                self.assertEqual(account.current({})['account_id'], UNKNOWN)
        path.write_bytes(b'{"oauthAccount": {"accountUuid": "\xff\xfe"}}')
        self.assertEqual(account.current({})['account_id'], UNKNOWN)
        path.unlink()
        path.mkdir()  # a folder in place of the file
        self.assertEqual(account.current({})['account_id'], UNKNOWN)
        with unittest.mock.patch('builtins.open', side_effect=PermissionError('no')):
            self.assertEqual(account.current({})['account_id'], UNKNOWN)

    def test_no_record_text_or_output_holds_a_private_value(self):
        write_login(self.tmp_home, UUID_A)
        record = account.current({})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli.main(['account'])
        self.assertEqual(json.loads(out.getvalue())['account_id'], id_for(UUID_A))
        for text in (json.dumps(record), account.describe(record), account.key(record),
                     account.label(record), out.getvalue()):
            for value in (UUID_A, 'someone@example.com', 'Example Org', 'sk-ant-SECRET-4'):
                self.assertNotIn(value, text)


class SwitchHelpers(TempHome):
    """`switched`, `moved`, `describe`, and the id in `same` and `key` (Story 6)."""

    def record(self, name='a', **changes):
        return dict({'claude_config_dir': self.profile_dir(name), 'codex_home': DEFAULT,
                     'orca_profile': name, 'account_id': id_for(UUID_A)}, **changes)

    def old(self, record):
        """The record as Story 5 wrote it: no `account_id`."""
        return {name: record[name] for name in FIELDS}

    def test_switched_names_each_part_that_differs(self):
        base = self.record()
        for other, parts in ((dict(base), []),
                             (self.record('b'), ['claude']),
                             (self.record(codex_home='/x/y'), ['codex']),
                             (self.record('b', codex_home='/x/y'), ['claude', 'codex']),
                             (self.record(account_id=id_for(UUID_B)), ['claude'])):
            with self.subTest(other=other):
                self.assertEqual(account.switched(base, other), parts)
                self.assertEqual(account.switched(other, base), parts)

    def test_an_unknown_id_is_never_a_switch(self):
        base = self.record()
        for other in (self.old(base), self.record(account_id=UNKNOWN), self.record(account_id=''),
                      self.record(account_id=None), self.record(account_id=7)):
            with self.subTest(other=other):
                self.assertEqual(account.switched(base, other), [])
                self.assertEqual(account.switched(other, base), [])
                self.assertTrue(account.same(base, other))
                self.assertTrue(account.same(other, base))
        # another folder is a switch, also with no known id
        self.assertEqual(account.switched(self.old(base), self.old(self.record('b'))), ['claude'])

    def test_a_missing_or_damaged_record_is_no_switch(self):
        base = self.record()
        for other in (None, {}, 'x', [], {'claude_config_dir': 'a'}, self.record(codex_home=5)):
            with self.subTest(other=other):
                self.assertEqual(account.switched(base, other), [])
                self.assertEqual(account.switched(other, base), [])

    def test_same_is_false_for_two_known_ids_that_differ(self):
        self.assertTrue(account.same(self.record(), self.record()))
        self.assertFalse(account.same(self.record(), self.record(account_id=id_for(UUID_B))))

    def test_key_includes_a_known_id_only(self):
        base = self.record()
        keys = {account.key(base), account.key(self.record(account_id=id_for(UUID_B))),
                account.key(self.old(base))}
        self.assertEqual(len(keys), 3)
        self.assertEqual(account.key(self.old(base)), account.key(self.record(account_id=UNKNOWN)))
        for value in keys:
            self.assertRegex(value, r'\A[0-9a-f]{16}\Z')

    def test_old_records_compare_as_before(self):
        a, b = self.old(self.record()), self.old(self.record('b'))
        self.assertTrue(account.same(a, dict(a)))
        self.assertFalse(account.same(a, b))
        self.assertEqual(account.key(a), hashlib.sha256(
            '\n'.join(a[name] for name in FIELDS).encode('utf-8')).hexdigest()[:16])
        self.assertEqual(account.fields_of(a), account.fields_of(self.record()))
        self.assertEqual(account.env_for(a, {}), account.env_for(self.record(), {}))
        self.assertEqual(account.id_of(a), UNKNOWN)

    def test_moved_takes_only_the_given_parts(self):
        base = self.record(codex_home='/old/codex')
        to = self.record('b', codex_home='/new/codex', account_id=id_for(UUID_B))
        self.assertEqual(account.moved(base, to, ['claude']), dict(to, codex_home='/old/codex'))
        self.assertEqual(account.moved(base, to, ['codex']), dict(base, codex_home='/new/codex'))
        self.assertEqual(account.moved(base, to, ['claude', 'codex']), to)
        self.assertEqual(account.moved(base, to, []), base)
        self.assertEqual(base['codex_home'], '/old/codex')  # the record is not changed
        for part in account.PARTS:  # the stop rule: a moved part no longer differs
            self.assertNotIn(part, account.switched(account.moved(base, to, [part]), to))

    def test_moved_never_keeps_the_id_of_the_old_folder(self):
        to = self.old(self.record('b'))
        self.assertEqual(account.moved(self.record(), to, ['claude']), dict(to, account_id=UNKNOWN))

    def test_moved_with_a_missing_or_damaged_record(self):
        base = self.record()
        for bad in (None, {}, 'x', {'claude_config_dir': 'a'}):
            with self.subTest(bad=bad):
                got = account.moved(bad, base, ['codex'])
                self.assertEqual(got, base)
                self.assertIsNot(got, base)

    def test_describe_tells_two_logins_and_two_codex_homes_apart(self):
        self.assertEqual(account.describe(self.record()), f'a (login {id_for(UUID_A)})')
        self.assertEqual(account.describe(self.record(account_id=UNKNOWN)), 'a')
        self.assertEqual(account.describe(self.old(self.record())), 'a')
        self.assertEqual(account.describe(self.old(self.record(codex_home='/x/y'))),
                         'a, Codex home /x/y')
        self.assertEqual(account.describe(account.current({})), DEFAULT)
        for bad in (None, {}, 'x'):
            self.assertEqual(account.describe(bad), UNKNOWN)


class TestHome(unittest.TestCase):
    """`tests/temp_home.py`: no test reads the real home folder."""

    def child(self, environ, module='temp_home'):
        """(home, folder exists) of a new process that imports `module` under `environ`."""
        code = ('import os, sys; sys.path.insert(0, sys.argv[1]); __import__(sys.argv[2]); '
                'import json; temp_home = sys.modules["temp_home"]; '
                'names = ("HOME", "USERPROFILE", "AUTOPILOT_TEST_HOME") + temp_home.REMOVED; '
                'print(json.dumps([[os.environ.get(n) for n in names], '
                'os.path.isdir(os.environ["HOME"])]))')
        folder = str(Path(__file__).resolve().parent)
        res = subprocess.run([sys.executable, '-c', code, folder, module], env=environ,
                             capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(res.returncode, 0, res.stderr)
        return json.loads(res.stdout)

    def test_the_test_process_runs_in_the_temporary_home(self):
        self.assertEqual(os.environ['HOME'], os.environ[temp_home.MARK])
        self.assertEqual(str(Path.home()), os.environ[temp_home.MARK])

    def test_a_new_process_gets_a_fresh_home_and_removes_it_at_its_end(self):
        outside = tempfile.mkdtemp(prefix='ap-home-test-')
        self.addCleanup(shutil.rmtree, outside, ignore_errors=True)
        environ = dict(os.environ, HOME=outside, CLAUDE_CONFIG_DIR='/x/c', CODEX_HOME='/x/d',
                       AUTOPILOT_SESSION='/x/s')
        (home, profile, mark, *removed), exists = self.child(environ)
        self.assertEqual((home, profile), (mark, mark))
        self.assertNotIn(home, (outside, os.environ['HOME']))
        self.assertTrue(os.path.isdir(outside))  # it removes only the folder that it made
        self.assertEqual(removed, [None, None, None])
        self.assertTrue(exists)
        self.assertFalse(os.path.exists(home))

    def test_a_test_file_that_runs_alone_gets_the_home_from_the_fence(self):
        real = os.environ['HOME'] + '-real'
        (home, _profile, mark, *_rest), exists = self.child(dict(os.environ, HOME=real),
                                                            'autopilot_fence')
        self.assertEqual((home, exists), (mark, True))
        self.assertNotIn(home, (real, os.environ['HOME']))

    def test_a_child_of_a_test_keeps_the_home_and_the_variables_of_the_test(self):
        environ = dict(os.environ, CLAUDE_CONFIG_DIR='/x/c')
        (home, _profile, mark, claude, *_rest), exists = self.child(environ)
        self.assertEqual((home, mark), (os.environ['HOME'], os.environ['HOME']))
        self.assertEqual(claude, '/x/c')
        self.assertTrue(exists)
        self.assertTrue(os.path.isdir(os.environ['HOME']))  # the child did not remove it

    def test_only_the_process_that_made_the_folder_removes_it(self):
        folder = tempfile.mkdtemp(prefix='ap-home-test-')
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        temp_home.remove(folder, os.getpid() + 1)
        self.assertTrue(os.path.isdir(folder))
        temp_home.remove(folder, os.getpid())
        self.assertFalse(os.path.exists(folder))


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

    def test_the_command_prints_the_four_fields_and_the_label(self):
        text = self.run_main(CLAUDE_CONFIG_DIR=self.profile_dir('p1'))
        data = json.loads(text)
        self.assertEqual(sorted(data), sorted(FIELDS + ('account_id', 'label')))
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
                                'orca_profile': DEFAULT, 'account_id': UNKNOWN,
                                'label': DEFAULT})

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
    return {'claude_config_dir': path, 'codex_home': codex, 'orca_profile': name,
            'account_id': UNKNOWN}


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
        autopilot_ready.hidden(self.repo)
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
                        PATH=autopilot_ready.tool_path(
                            str(clis) + os.pathsep + os.environ['PATH']))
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
        gate = self.tmp / 'gate'  # the limit episode stays open until the test saw it
        start = self.drive('run', '--plan', 'p.md', FAKE_MODE='limit-wait', FAKE_GATE=str(gate),
                           CLAUDE_CONFIG_DIR=record['claude_config_dir'])
        sid = start['session']
        self.assertEqual(self.meta(sid)['account'], record)
        # --since 0: the limit line can come before this wait starts
        rep, deadline = {'limit': None, 'seq': 0}, time.time() + 40
        while not rep['limit'] and time.time() < deadline:
            rep = self.drive('wait', sid, '--timeout', '20', '--since', str(rep['seq']))
        self.assertEqual(rep['limit']['account'], 'A')  # the label of the episode of the limit line
        self.assertEqual(json.loads((self.sdir(sid) / 'state.json').read_text())['limit']['account'],
                         record)
        gate.write_text('go')
        self.until(sid, 'done')

    def test_a_session_with_no_variable_records_default(self):
        sid = self.drive('run', '--plan', 'p.md', FAKE_MODE='env')['session']
        self.assertEqual(self.meta(sid)['account'],
                         {'claude_config_dir': DEFAULT, 'codex_home': DEFAULT,
                          'orca_profile': DEFAULT, 'account_id': UNKNOWN})
        self.until(sid, 'done')

    def test_a_session_with_only_codex_home_set(self):
        cx = str(self.tmp_home / 'cx')
        sid = self.drive('run', '--plan', 'p.md', FAKE_MODE='env', CODEX_HOME=cx)['session']
        self.assertEqual(self.meta(sid)['account'],
                         {'claude_config_dir': DEFAULT, 'codex_home': cx,
                          'orca_profile': DEFAULT, 'account_id': UNKNOWN})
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
        autopilot_ready.driver_off(self.env['AUTOPILOT_CONFIG'])  # no conductor: the owner only
        patcher = unittest.mock.patch.dict(os.environ, {'HOME': str(self.home),
                                                        'USERPROFILE': str(self.home)})
        patcher.start()
        self.addCleanup(patcher.stop)
        for var in ('CLAUDE_CONFIG_DIR', 'CODEX_HOME'):
            os.environ.pop(var, None)  # patch.dict puts them back after the test

    def profile(self, name):
        return str(self.home / 'orca' / 'claude-profiles' / name / 'home')

    def start(self, chat='chat-1', **env):
        """A flow that `chat` started (the owner is the chat id, as `flow start` writes it)."""
        env = dict(self.env, **env, **({'CLAUDE_CODE_SESSION_ID': chat} if chat else {}))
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

    def test_flow_start_records_the_account_of_its_chat(self):
        flow = self.start('chat-1', CLAUDE_CONFIG_DIR=self.profile('A'))
        record, owner, at = self.record(flow)
        self.assertEqual((record['orca_profile'], owner), ('A', 'chat-1'))
        self.assertLessEqual(abs(at - time.time()), 60)
        info = self.flow_json(flow)
        self.assertNotIn('account_switch', info)  # the first observation is no switch
        self.assertNotIn('chat_account_since', info)

    def test_flow_start_with_no_chat_or_in_a_runner_records_nothing(self):
        self.assertEqual(self.record(self.start(chat=None)), (None, None, None))
        flow = self.start('chat-1', AUTOPILOT_SESSION=str(self.state / 'sessions' / 's1'))
        self.assertEqual(self.flow_json(flow)['owner'], 'chat-1')
        self.assertEqual(self.record(flow), (None, None, None))

    def test_a_switch_before_the_first_flow_next_is_a_switch(self):
        flow = self.start('chat-1', CLAUDE_CONFIG_DIR=self.profile('A'))
        self.flow_next(flow, 'chat-2', CLAUDE_CONFIG_DIR=self.profile('B'))
        info = self.flow_json(flow)
        self.assertEqual((info['chat_account']['orca_profile'], info['chat_account_owner']),
                         ('B', 'chat-2'))
        self.assertEqual(info['account_switch']['to'], info['chat_account'])
        self.assertEqual([x['value']['orca_profile'] for x in info['account_switch']['from']],
                         ['A'])

    def test_flow_next_records_the_account_the_owner_and_the_time(self):
        flow = self.start(chat=None)
        self.assertEqual(self.record(flow), (None, None, None))
        self.flow_next(flow, 'chat-1', CLAUDE_CONFIG_DIR=self.profile('A'))
        record, owner, at = self.record(flow)
        self.assertEqual(record, account.current({'CLAUDE_CONFIG_DIR': self.profile('A')}))
        self.assertEqual(record['orca_profile'], 'A')
        self.assertEqual(owner, 'chat-1')
        self.assertLessEqual(abs(at - time.time()), 60)

    def test_a_flow_with_the_right_owner_but_no_record_gets_one_from_flow_next(self):
        flow = self.start()  # `flow start` made chat-1 the owner: the owner block does not run
        info = self.flow_json(flow)
        self.assertEqual(info['owner'], 'chat-1')
        kept = {k: v for k, v in info.items() if not k.startswith('chat_account')}
        self.flow_file(flow).write_text(json.dumps(kept), encoding='utf-8')  # an older flow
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
        codex = str(self.home / 'codex')
        self.flow_next(flow, 'chat-1', CLAUDE_CONFIG_DIR=self.profile('B'), CODEX_HOME=codex)
        record, owner, _at = self.record(flow)
        self.assertEqual((record['orca_profile'], record['codex_home'], owner),
                         ('B', codex, 'chat-1'))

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
                                        side_effect=flows.FlowError('gone')) as edit, \
                unittest.mock.patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': self.profile('B')}):
            self.assertFalse(chataccount.record_chat(flow, 'chat-1'))
        self.assertEqual(edit.call_count, 1)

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
        self.assertEqual(self.record(flow)[1], 'chat-1')

    def test_the_hook_of_a_runner_does_not_record(self):
        flow = self.start('chat-1')
        before = self.flow_json(flow)
        self.hook('prompt', 'chat-1', CLAUDE_CONFIG_DIR=self.profile('B'),
                  AUTOPILOT_SESSION=str(self.state / 'sessions' / 's1'))
        self.assertEqual(self.flow_json(flow), before)

    def test_a_chat_with_no_id_records_only_for_a_flow_with_no_owner(self):
        owned = self.start('chat-1')
        before = self.flow_json(owned)
        for chat in (None, ''):
            self.assertFalse(chataccount.record_chat(owned, chat))
        self.assertEqual(self.flow_json(owned), before)
        flow = self.start(chat=None)  # a host that gives no chat id
        self.assertTrue(chataccount.record_chat(flow, ''))
        self.assertFalse(chataccount.record_chat(flow, None))  # the same chat: no second write
        self.assertIsNone(self.record(flow)[1])
        self.assertEqual(self.record(flow)[0], account.current())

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
        before = self.flow_json(flow)
        self.hook('stop', 'chat-1', CLAUDE_CONFIG_DIR=self.profile('A'))
        self.assertEqual(self.flow_json(flow), before)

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


# ---- Story 6: the pending switch of a holder ----

class SwitchCase(TempHome):
    """A holder in the state folder of the test, with a patched clock: no process, no repository."""

    FLOW = 'flow-20261201-100000-abcd'
    START = 1_796_000_000.0

    def setUp(self):
        super().setUp()
        TMP_STATE = Path(tempfile.mkdtemp(prefix='ap-switch-state-'))
        self.addCleanup(shutil.rmtree, TMP_STATE, ignore_errors=True)
        self.addCleanup(os.chdir, os.getcwd())  # a hook changes the folder
        self.state = TMP_STATE
        env = unittest.mock.patch.dict(os.environ, {'AUTOPILOT_STATE_DIR': str(TMP_STATE)})
        env.start()
        self.addCleanup(env.stop)
        for name in ('CLAUDE_CONFIG_DIR', 'CODEX_HOME', 'AUTOPILOT_SESSION'):
            os.environ.pop(name, None)  # patch.dict puts them back after the test
        self.clock = self.START
        clock = unittest.mock.patch.object(common, 'now', lambda: self.clock)
        clock.start()
        self.addCleanup(clock.stop)

    def make_flow(self, owner='chat-1', flow=FLOW):
        common.write_json(self.state / 'flows' / flow / 'flow.json', {'flow': flow, 'owner': owner})
        return flow

    def session(self, name, owner='chat-1', status='running', limit=None, **meta):
        sdir = self.state / 'sessions' / name
        common.write_json(sdir / 'session.json', {'kind': 'run', 'owner': owner, **meta})
        common.write_json(sdir / 'state.json', {'status': status, 'limit': limit})
        return sdir

    def holders(self):
        """A flow and a chain of one session: each rule is the same for both."""
        return {'flow': self.make_flow(), 'chain': self.session('s1', flow='flow-no-json')}

    def profile(self, name, codex=None, uuid=None):
        """The record of the profile `name`; `uuid` is its login."""
        if uuid:
            write_login(self.profile_dir(name), uuid)
        return account.current({'CLAUDE_CONFIG_DIR': self.profile_dir(name),
                                'CODEX_HOME': str(self.tmp_home / codex) if codex else ''})

    def observe(self, holder, record, after=0, chat='chat-1'):
        self.clock += after
        return chataccount.observe(holder, record, chat)

    def left(self, holder):
        """The left values of the switch: (part, folder, login, since, until), times from START."""
        def rel(at):
            return None if at is None else at - self.START
        return [(x['part'], x['value'].get('orca_profile') or Path(x['value']['codex_home']).name,
                 x['value'].get('account_id'), rel(x['since']), rel(x['until']))
                for x in chataccount.load_holder(holder)['account_switch']['from']]


class PendingSwitch(SwitchCase):
    """`observe`: the account of the chat and the switch that it makes."""

    def test_the_first_observation_records_the_account_with_no_switch(self):
        for name, holder in self.holders().items():
            with self.subTest(holder=name):
                self.assertTrue(self.observe(holder, self.profile('A')))
                info = chataccount.load_holder(holder)
                self.assertEqual((info['chat_account'], info['chat_account_owner'],
                                  info['chat_account_at']),
                                 (self.profile('A'), 'chat-1', self.clock))
                self.assertNotIn('account_switch', info)
                self.assertNotIn('chat_account_since', info)
                self.assertFalse(self.observe(holder, self.profile('A'), 60))

    def test_one_write_holds_the_new_account_and_the_switch_also_with_no_session(self):
        for name, holder in self.holders().items():
            with self.subTest(holder=name):
                self.clock = self.START
                self.observe(holder, self.profile('A'))
                writes, real = [], common.atomic_write

                def spy(path, data):
                    writes.append((Path(path).name, json.loads(data)))
                    real(path, data)

                with unittest.mock.patch.object(common, 'atomic_write', spy):
                    self.assertTrue(self.observe(holder, self.profile('B'), 60))
                self.assertEqual([path for path, _ in writes],
                                 ['flow.json' if name == 'flow' else 'chat-account.json'])
                info = writes[0][1]
                self.assertEqual(info['chat_account'], self.profile('B'))
                self.assertEqual(info['chat_account_since'], {'claude': self.START + 60})
                switch = info['account_switch']
                self.assertEqual(sorted(switch), ['from', 'id', 'sessions', 'switched_at', 'to'])
                self.assertEqual((switch['switched_at'], switch['to'], switch['sessions']),
                                 (self.START + 60, self.profile('B'), {}))
                self.assertEqual(switch['from'], [{
                    'part': 'claude', 'since': None, 'until': self.START + 60,
                    'value': {'claude_config_dir': self.profile_dir('A'), 'orca_profile': 'A',
                              'account_id': UNKNOWN}}])

    def test_a_steady_chat_writes_nothing_and_keeps_the_switch(self):
        for name, holder in self.holders().items():
            with self.subTest(holder=name):
                self.observe(holder, self.profile('A'))
                self.observe(holder, self.profile('B'), 60)
                before = chataccount.load_holder(holder)
                with unittest.mock.patch.object(common, 'atomic_write') as write:
                    self.assertFalse(self.observe(holder, self.profile('B'), 60))
                self.assertEqual(write.call_count, 0)
                self.assertEqual(chataccount.load_holder(holder), before)

    def test_a_b_a_collects_both_values_and_ends_on_a(self):
        flow = self.make_flow()
        self.observe(flow, self.profile('A'))
        self.observe(flow, self.profile('B'), 100)
        first = chataccount.load_holder(flow)['account_switch']['id']
        self.observe(flow, self.profile('A'), 100)
        info = chataccount.load_holder(flow)
        self.assertEqual(info['account_switch']['to'], self.profile('A'))
        self.assertNotEqual(info['account_switch']['id'], first)
        self.assertEqual(self.left(flow), [('claude', 'A', UNKNOWN, None, 100.0),
                                           ('claude', 'B', UNKNOWN, 100.0, 200.0)])
        # a third visit keeps the time of each visit: a session is matched with its own one
        self.observe(flow, self.profile('B'), 100)
        self.assertEqual(self.left(flow)[2:], [('claude', 'A', UNKNOWN, 200.0, 300.0)])

    def test_a_second_switch_adds_the_old_value_and_starts_with_no_result(self):
        flow = self.make_flow()
        self.observe(flow, self.profile('A'))
        self.observe(flow, self.profile('B'), 100)
        first = chataccount.load_holder(flow)['account_switch']['id']
        with chataccount.edit_holder(flow) as info:
            info['account_switch'].update(sessions={'s1': {'outcome': 'moved'}}, settled=1.0)
        self.observe(flow, self.profile('B', codex='cx'), 100)  # the Codex part only
        switch = chataccount.load_holder(flow)['account_switch']
        self.assertNotEqual(switch['id'], first)
        self.assertEqual((switch['sessions'], switch['switched_at'], switch['to']),
                         ({}, self.START + 200, self.profile('B', codex='cx')))
        self.assertNotIn('settled', switch)
        self.assertEqual(self.left(flow), [('claude', 'A', UNKNOWN, None, 100.0),
                                           ('codex', DEFAULT, None, None, 200.0)])
        self.assertEqual(chataccount.load_holder(flow)['chat_account_since'],
                         {'claude': self.START + 100, 'codex': self.START + 200})

    def test_one_switch_of_both_parts_leaves_two_values(self):
        flow = self.make_flow()
        self.observe(flow, self.profile('A', codex='cx-a'))
        self.observe(flow, self.profile('B', codex='cx-b'), 100)
        self.assertEqual(self.left(flow), [('claude', 'A', UNKNOWN, None, 100.0),
                                           ('codex', 'cx-a', None, None, 100.0)])

    def test_a_new_login_in_the_same_folder_is_a_switch_that_keeps_the_time_of_the_folder(self):
        flow = self.make_flow()
        self.observe(flow, self.profile('Z'))
        self.observe(flow, self.profile('A', uuid=UUID_A), 100)
        self.observe(flow, self.profile('A', uuid=UUID_B), 100)
        info = chataccount.load_holder(flow)
        self.assertEqual(info['account_switch']['to']['account_id'], id_for(UUID_B))
        self.assertEqual(self.left(flow)[1:], [('claude', 'A', id_for(UUID_A), 100.0, 200.0)])
        self.assertEqual(info['chat_account_since'], {'claude': self.START + 100})

    def test_an_unknown_login_is_no_switch_and_never_replaces_a_known_one(self):
        flow = self.make_flow()
        known = self.profile('A', uuid=UUID_A)
        self.observe(flow, known)
        (Path(self.profile_dir('A')) / '.claude.json').unlink()
        self.assertEqual(self.profile('A')['account_id'], UNKNOWN)
        self.assertFalse(self.observe(flow, self.profile('A'), 60))
        self.assertEqual(chataccount.load_holder(flow)['chat_account'], known)
        # so a new login is still found after a time with no readable login
        self.assertTrue(self.observe(flow, self.profile('A', uuid=UUID_B), 60))
        self.assertEqual(self.left(flow), [('claude', 'A', id_for(UUID_A), None, 120.0)])

    def test_a_login_that_becomes_known_is_stored_with_no_switch(self):
        flow = self.make_flow()
        old = self.profile('A')
        del old['account_id']  # a record from before Story 6
        common.write_json(self.state / 'flows' / flow / 'flow.json', {
            'owner': 'chat-1', 'chat_account': old, 'chat_account_owner': 'chat-1'})
        known = self.profile('A', uuid=UUID_A)
        self.assertTrue(self.observe(flow, known, 60))
        info = chataccount.load_holder(flow)
        self.assertEqual(info['chat_account'], known)
        self.assertNotIn('account_switch', info)
        # after a switch to a folder with no readable login, the target learns it too
        self.observe(flow, self.profile('B'), 60)
        first = chataccount.load_holder(flow)['account_switch']
        self.assertEqual(first['to']['account_id'], UNKNOWN)
        known = self.profile('B', uuid=UUID_B)
        self.assertTrue(self.observe(flow, known, 60))
        self.assertEqual(chataccount.load_holder(flow)['account_switch'], dict(first, to=known))

    def test_a_second_process_that_sees_the_same_switch_makes_no_second_one(self):
        flow = self.make_flow()
        self.observe(flow, self.profile('A'))
        stale = chataccount.load_holder(flow)
        self.observe(flow, self.profile('B'), 60)
        switch = chataccount.load_holder(flow)['account_switch']
        with unittest.mock.patch.object(chataccount, 'load_holder', return_value=stale):
            self.observe(flow, self.profile('B'), 1)  # it read the file before the other wrote
        self.assertEqual(chataccount.load_holder(flow)['account_switch'], switch)

    def test_a_broken_record_is_never_observed(self):
        flow = self.make_flow()
        for bad in (None, {}, {'claude_config_dir': 'x'}, 'A'):
            self.assertFalse(self.observe(flow, bad))
        self.assertNotIn('chat_account', chataccount.load_holder(flow))

    def test_a_holder_that_does_not_exist_or_cannot_be_written_raises_nothing(self):
        self.assertFalse(self.observe('flow-20260101-000000-dead', self.profile('A')))
        self.assertFalse(self.observe(self.state / 'sessions' / 'gone', self.profile('A')))
        self.assertFalse((self.state / 'sessions').exists())
        for name, holder in self.holders().items():
            with self.subTest(holder=name), \
                    unittest.mock.patch.object(common, 'atomic_write', side_effect=OSError('full')):
                self.assertFalse(self.observe(holder, self.profile('A')))

    def test_no_file_of_a_holder_holds_a_private_value(self):
        for holder in self.holders().values():
            self.observe(holder, self.profile('A', uuid=UUID_A))
            self.observe(holder, self.profile('A', uuid=UUID_B), 60)
        files = [p for p in self.state.rglob('*.json')]
        self.assertTrue([p for p in files if p.name.startswith('login-')])
        for path in files:
            text = path.read_text(encoding='utf-8')
            for value in (UUID_A, UUID_B, 'someone@example.com', 'Example Org', 'sk-ant-SECRET-4'):
                self.assertNotIn(value, text, path.name)


class SwitchOwner(SwitchCase):
    """Only the owner chat records: of the flow, or of the newest session of the chain."""

    def test_a_runner_an_unrelated_chat_and_no_chat_id_record_nothing(self):
        for name, holder in self.holders().items():
            with self.subTest(holder=name):
                self.observe(holder, self.profile('A'))
                before = chataccount.load_holder(holder)
                for chat in ('chat-2', '', None):
                    self.assertFalse(self.observe(holder, self.profile('B'), 60, chat=chat))
                with unittest.mock.patch.dict(os.environ, {'AUTOPILOT_SESSION': 'x'}):
                    self.assertFalse(self.observe(holder, self.profile('B'), 60))
                self.assertEqual(chataccount.load_holder(holder), before)

    def test_a_chat_that_loses_the_flow_before_the_lock_writes_nothing(self):
        for name, holder in self.holders().items():
            with self.subTest(holder=name):
                self.observe(holder, self.profile('A'))
                before = chataccount.load_holder(holder)
                with unittest.mock.patch.object(chataccount, 'owner_of',
                                                side_effect=['chat-1', 'chat-2']):
                    self.assertFalse(self.observe(holder, self.profile('B'), 60))
                self.assertEqual(chataccount.load_holder(holder), before)

    def test_each_session_of_a_resume_chain_gives_the_same_holder(self):
        root = self.session('s1', flow='flow-no-json')
        second = self.session('s2', restore_from='s1')
        third = self.session('s3', restore_from='s2')
        branch = self.session('s4', restore_from='s1')  # a second resume of the first session
        for sdir in (root, second, third, branch, str(third)):
            self.assertEqual(chataccount.holder_of(sdir), root)
        os.chdir(third)
        self.assertEqual(chataccount.holder_of('.').resolve(), root.resolve())
        self.assertEqual(chataccount.holder_of(self.session('s5')), self.state / 'sessions' / 's5')

    def test_the_holder_of_a_flow_session_is_its_flow(self):
        flow = self.make_flow()
        self.session('s1', flow=flow)
        self.assertEqual(chataccount.holder_of(self.session('s2', flow=flow, restore_from='s1')),
                         flow)

    def test_a_chain_with_a_lost_folder_or_a_loop_still_has_one_holder(self):
        second = self.session('s2', restore_from='s1')  # the folder of s1 is gone
        self.assertEqual(chataccount.holder_of(second), second)
        self.assertEqual(chataccount.holder_of(self.session('s3', restore_from='s2')), second)
        self.session('a', restore_from='b')
        chataccount.holder_of(self.session('b', restore_from='a'))  # it ends
        self.assertEqual(chataccount.owner_of(self.state / 'sessions' / 'a', {}), 'chat-1')

    def test_the_chat_of_the_newest_session_owns_the_chain(self):
        root = self.session('s1', created=1)
        self.observe(root, self.profile('A'))
        self.session('s2', owner='chat-2', restore_from='s1', created=2)  # chat-2 resumed it
        self.assertFalse(self.observe(root, self.profile('C'), 60))  # chat-1 lost the chain
        self.assertTrue(self.observe(root, self.profile('B'), 0, chat='chat-2'))
        info = chataccount.load_holder(root)
        self.assertEqual((info['chat_account_owner'], info['account_switch']['to']),
                         ('chat-2', self.profile('B')))
        # the newest one counts, also when it resumed an older session of the chain
        self.session('s3', owner='chat-3', restore_from='s1', created=3)
        self.session('s0', owner='chat-9', created=9)  # another chain
        self.assertEqual(chataccount.owner_of(root, {}), 'chat-3')
        self.assertFalse((self.state / 'sessions' / 's2' / 'chat-account.json').exists())

    def test_a_separate_runner_account_is_no_switch_of_the_chat(self):
        root = self.session('s1', account=self.profile('runner'))
        self.assertTrue(self.observe(root, self.profile('A')))
        second = self.session('s2', account=self.profile('runner-2'), restore_from='s1')
        self.assertFalse(self.observe(chataccount.holder_of(second), self.profile('A'), 60))
        info = chataccount.load_holder(root)
        self.assertEqual(info['chat_account'], self.profile('A'))
        self.assertNotIn('account_switch', info)

    def test_chains_of_chat_gives_the_chains_that_a_switch_can_concern(self):
        mine = self.session('s1')
        self.session('s2', status='stopped', restore_from='s1')
        self.session('s3', restore_from='s2')  # the same chain again
        lost = self.session('s4', status='starting')
        long_limit = self.session('s5', status='failed', limit={'handled_by': 'agent'})
        for name, status in (('e1', 'done'), ('e2', 'stopped'), ('e3', 'failed')):
            self.session(name, status=status)
        self.session('o1', owner='chat-2')
        self.session('f1', flow=self.make_flow())  # the flow is its holder
        (self.state / 'sessions' / 'stray.txt').write_text('x', encoding='utf-8')
        self.assertEqual(sorted(chataccount.chains_of_chat('chat-1')), [mine, lost, long_limit])
        for chat in ('chat-3', '', None):
            self.assertEqual(chataccount.chains_of_chat(chat), [])

    def test_chains_of_chat_reads_the_newest_sessions_only(self):
        self.assertEqual(chataccount.chains_of_chat('chat-1'), [])  # no sessions folder yet
        self.session('s00')
        for i in range(1, chataccount.RECENT_SESSIONS + 1):
            self.session(f's{i:02d}', owner='chat-2')
        self.assertEqual(chataccount.chains_of_chat('chat-1'), [])
        self.assertEqual(len(chataccount.chains_of_chat('chat-2')), chataccount.RECENT_SESSIONS)

    def hook(self, event, chat='chat-1', **env):
        data = json.dumps({'session_id': chat, 'cwd': str(self.state)})
        with unittest.mock.patch.object(sys, 'stdin', io.StringIO(data)), \
                unittest.mock.patch.dict(os.environ, env), \
                contextlib.redirect_stdout(io.StringIO()):
            hooks.cmd_hook(types.SimpleNamespace(event=event))

    def test_the_hooks_record_a_session_with_no_flow_for_its_chat_only(self):
        self.session('s1', status='stopped')
        self.session('s2', restore_from='s1')
        root = self.state / 'sessions' / 's1'
        a = {'CLAUDE_CONFIG_DIR': self.profile_dir('A')}
        b = {'CLAUDE_CONFIG_DIR': self.profile_dir('B')}
        self.hook('stop', **a)
        self.hook('prompt', 'chat-2', **a)
        self.hook('prompt', None, **a)
        self.hook('prompt', AUTOPILOT_SESSION=str(root), **a)
        self.assertEqual(chataccount.load_holder(root), {})
        self.hook('session-start', **a)
        self.assertEqual(chataccount.load_holder(root)['chat_account'], self.profile('A'))
        self.clock += 60
        self.hook('prompt', AUTOPILOT_SESSION=str(root), **b)
        self.assertNotIn('account_switch', chataccount.load_holder(root))
        self.hook('prompt', **b)
        self.assertEqual(self.left(root), [('claude', 'A', UNKNOWN, None, 60.0)])


class FollowRule(SwitchCase):
    """`following`: the parts of a session that follow the chat."""

    def follows(self, flow, record, at=10, **meta):
        """The parts of a session that started under `record`, `at` seconds after START."""
        return chataccount.following({'account': record, 'created': self.START + at, **meta},
                                     chataccount.load_holder(flow))

    def test_a_session_follows_when_it_started_while_the_chat_was_there(self):
        flow = self.make_flow()
        self.observe(flow, self.profile('A'))
        self.observe(flow, self.profile('B'), 1000)
        both = ['claude', 'codex']
        late = 1000 + chataccount.LATE_LAUNCH_S
        for name, at, expected in (
                ('A', 10, both), ('A', -99, both),          # the chat was on A from the start
                ('A', late, both), ('A', late + 1, ['codex']),  # an old process, and a choice
                ('B', 10, ['codex']), ('B', 1001, both),    # before and after the chat came to B
                ('C', 10, ['codex']), ('C', 1001, ['codex'])):
            with self.subTest(name=name, at=at):
                self.assertEqual(self.follows(flow, self.profile(name), at), expected)

    def test_a_late_start_on_a_left_folder_is_separate_also_with_two_known_logins(self):
        flow, a = self.make_flow(), self.profile('A', uuid=UUID_A)
        self.observe(flow, a)
        self.observe(flow, self.profile('B', uuid=UUID_B), 1000)
        late = 1000 + chataccount.LATE_LAUNCH_S
        self.assertIn('claude', self.follows(flow, a, late))
        self.assertNotIn('claude', self.follows(flow, a, late + 1))

    def test_a_session_of_a_left_account_stays_separate_when_the_chat_comes_back(self):
        flow = self.make_flow()
        self.observe(flow, self.profile('A'))
        self.observe(flow, self.profile('B'), 1000)
        self.observe(flow, self.profile('A'), 1000)
        self.observe(flow, self.profile('C'), 1000)
        a = self.profile('A')
        for at, expected in ((500, True), (1500, False), (2500, True), (3200, False)):
            with self.subTest(at=at):
                self.assertEqual('claude' in self.follows(flow, a, at), expected)

    def test_each_part_counts_alone(self):
        flow = self.make_flow()
        self.observe(flow, self.profile('A', codex='cx-a'))
        self.observe(flow, self.profile('A', codex='cx-b'), 1000)
        for name, codex, expected in (('A', 'cx-a', ['claude', 'codex']), ('A', 'cx-z', ['claude']),
                                      ('Z', 'cx-a', ['codex']), ('Z', 'cx-z', [])):
            with self.subTest(name=name, codex=codex):
                self.assertEqual(self.follows(flow, self.profile(name, codex=codex)), expected)

    def test_a_new_login_in_the_same_folder_counts_for_each_session_with_the_old_one(self):
        flow = self.make_flow()
        self.observe(flow, self.profile('Z'))
        old = self.profile('A', uuid=UUID_A)
        self.observe(flow, old, 1000)
        self.observe(flow, self.profile('A', uuid=UUID_B), 1000)
        unknown, other = dict(old, account_id=UNKNOWN), dict(old, account_id='f' * 12)
        for record, at, expected in (
                (old, 10, True), (old, 1500, True), (old, 2900, True),  # no since check
                (unknown, 10, False),                                  # an unknown login: as a folder
                (other, 10, False), (other, 1500, False)):             # the chat never had it
            with self.subTest(record=record['account_id'], at=at):
                self.assertEqual('claude' in self.follows(flow, record, at), expected)
        self.assertIn('claude', self.follows(flow, old, follows_chat=['codex']))

    def test_an_old_login_is_a_left_account_after_a_folder_change(self):
        flow = self.make_flow()
        old = self.profile('A', uuid=UUID_A)
        self.observe(flow, old)
        self.observe(flow, self.profile('A', uuid=UUID_B), 1000)
        self.observe(flow, self.profile('B'), 1000)
        self.assertIn('claude', self.follows(flow, old, 10))
        self.assertNotIn('claude', self.follows(flow, old, 1500))

    def test_only_the_list_counts_for_a_session_that_a_switch_started(self):
        flow = self.make_flow()
        self.observe(flow, self.profile('A'))
        self.observe(flow, self.profile('B'), 1000)
        for listed, expected in ((['claude'], ['claude']), (['codex', 'claude'],
                                                            ['claude', 'codex']), ([], [])):
            for name in ('A', 'B', 'C'):
                with self.subTest(listed=listed, name=name):
                    self.assertEqual(self.follows(flow, self.profile(name), 5000,
                                                  follows_chat=listed), expected)

    def test_the_list_of_the_next_session_never_loses_a_part(self):
        flow = self.make_flow()
        self.observe(flow, self.profile('A'))
        self.observe(flow, self.profile('B'), 1000)
        info, target = chataccount.load_holder(flow), self.profile('B')
        meta = {'account': self.profile('A'), 'created': self.START, 'follows_chat': ['codex']}
        for used in ([], ['claude'], ['claude', 'codex']):  # a part that is not used now stays
            self.assertEqual(chataccount.follow_list(meta, target, info, used),
                             ['claude', 'codex'])
        meta['account'] = target  # nothing moves: no new part
        self.assertEqual(chataccount.follow_list(meta, target, info, ['claude', 'codex']),
                         ['codex'])

    def test_a_session_with_no_account_or_no_start_time(self):
        flow = self.make_flow()
        self.observe(flow, self.profile('A'))
        self.observe(flow, self.profile('B'), 1000)
        for record in (None, {}, {'codex_home': 'x'}):
            self.assertEqual(self.follows(flow, record), [])
        self.assertIn('claude', self.follows(flow, self.profile('A'), created=None))
        self.assertNotIn('claude', self.follows(flow, self.profile('B'), created=None))

    def test_a_damaged_value_of_the_switch_matches_nothing(self):
        flow = self.make_flow()
        self.observe(flow, self.profile('A'))
        self.observe(flow, self.profile('B'), 1000)
        for value in (None, 'A', {}, {'orca_profile': 'C'}):
            with chataccount.edit_holder(flow) as info:
                info['account_switch']['from'] = [{'part': 'claude', 'value': value}]
            self.assertEqual(self.follows(flow, self.profile('C')), ['codex'])

    def test_switch_data_is_the_switch_of_the_holder(self):
        flow = self.make_flow()
        sdir = self.session('s1', flow=flow)
        self.observe(flow, self.profile('A'))
        self.assertEqual(chataccount.switch_data(sdir), {})  # no switch yet
        self.observe(flow, self.profile('B'), 100)
        self.assertEqual(chataccount.switch_data(sdir), chataccount.load_holder(flow))
        with chataccount.edit_holder(flow) as info:
            info['account_switch']['to'] = {}
        self.assertEqual(chataccount.switch_data(sdir), {})
        chain = self.session('s2')
        self.observe(chain, self.profile('A'))
        self.observe(chain, self.profile('B'), 100)
        newer = self.session('s3', restore_from='s2')
        self.assertEqual(chataccount.switch_data(newer)['account_switch']['to'], self.profile('B'))


class LoginTime(SwitchCase):
    """The time of a new login in a Claude folder: `<state>/quota/login-<key>.json`."""

    def files(self):
        return sorted((self.state / 'quota').glob('*')) if (self.state / 'quota').exists() else []

    def test_a_new_login_in_the_same_folder_writes_the_time(self):
        for name, holder in self.holders().items():
            with self.subTest(holder=name):
                record = self.profile(name, uuid=UUID_A)
                self.observe(holder, record)
                self.assertIsNone(account.login_time(record))
                new = self.profile(name, uuid=UUID_B)
                self.observe(holder, new, 60)
                self.assertEqual(account.login_time(new), self.clock)

    def test_the_key_comes_from_the_claude_folder_only(self):
        account.record_login(self.profile('A', uuid=UUID_A), 5.0)
        for record in (self.profile('A', uuid=UUID_B), self.profile('A', codex='cx')):
            self.assertEqual(account.login_time(record), 5.0)
        self.assertIsNone(account.login_time(self.profile('B')))
        self.assertIsNone(account.login_time(account.current({})))
        self.assertEqual(len(self.files()), 1)
        self.assertRegex(self.files()[0].name, r'^login-[0-9a-f]{16}\.json$')

    def test_another_folder_or_an_unknown_login_writes_no_time(self):
        flow = self.make_flow()
        self.observe(flow, self.profile('A', uuid=UUID_A))
        self.observe(flow, self.profile('B', uuid=UUID_B), 60)
        self.observe(flow, self.profile('A', uuid=UUID_A), 60)  # back, with the same login
        self.observe(flow, self.profile('A', codex='cx'), 60)
        (Path(self.profile_dir('A')) / '.claude.json').unlink()
        self.observe(flow, self.profile('A'), 60)
        self.assertEqual(self.files(), [])

    def test_a_login_while_the_chat_used_another_folder_counts_when_it_comes_back(self):
        flow = self.make_flow()
        self.observe(flow, self.profile('A', uuid=UUID_A))
        self.observe(flow, self.profile('B'), 60)
        back = self.profile('A', uuid=UUID_B)
        self.observe(flow, back, 60)
        self.assertEqual(account.login_time(back), self.START + 120)

    def test_a_second_flow_that_sees_the_login_later_keeps_the_first_time(self):
        flow, other = self.make_flow(), self.make_flow(flow='flow-20261201-100000-beef')
        for holder in (flow, other):
            self.observe(holder, self.profile('A', uuid=UUID_A))
        new = self.profile('A', uuid=UUID_B)
        self.observe(flow, new, 60)
        self.assertTrue(self.observe(other, new, 3600))
        self.assertEqual(account.login_time(new), self.START + 60)
        back = self.profile('A', uuid=UUID_A)  # one more login: a new time
        self.observe(other, back, 60)
        self.assertEqual(account.login_time(back), self.clock)

    def test_a_login_time_that_cannot_be_written_does_not_lose_the_switch(self):
        flow = self.make_flow()
        self.observe(flow, self.profile('A', uuid=UUID_A))
        with unittest.mock.patch.object(account, 'record_login', side_effect=OSError('full')):
            self.assertTrue(self.observe(flow, self.profile('A', uuid=UUID_B), 60))
        self.assertIn('account_switch', chataccount.load_holder(flow))

    def test_a_damaged_file_or_record_gives_no_time(self):
        record = self.profile('A')
        account.record_login(record, 5.0)
        path = self.files()[0]
        for text in ('{not json', '[]', '{}', '{"t": "soon"}', '{"t": true}'):
            path.write_text(text, encoding='utf-8')
            self.assertIsNone(account.login_time(record), text)
        for bad in (None, {}, 'A'):
            self.assertIsNone(account.login_time(bad))


# ---- Story 5, Task 4: AP quota-probe, steps 1 and 2 (no model call) ----

def iso(seconds):
    """An ISO time stamp with milliseconds and `Z`, the form of the transcripts and rollouts."""
    return datetime.fromtimestamp(seconds, timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.') + \
        '%03dZ' % int((seconds % 1) * 1000)


def claude_line(status, resets_at=None, stamp=None, field='status'):
    """A transcript line with the real nesting: `apiErrorParams.rate_limit_info`."""
    info = {field: status, 'rateLimitType': 'five_hour', 'overageStatus': 'rejected',
            'isUsingOverage': False}
    if resets_at is not None or field != 'status':
        info['resetsAt'] = resets_at
    return json.dumps({'type': 'assistant', 'timestamp': iso(stamp or time.time()),
                       'apiErrorParams': {'rate_limit_info': info},
                       'message': {'content': 'RAW-REPLY-TEXT that never reaches the output'}})


def window(used, resets_at, minutes=300):
    return {'used_percent': used, 'window_minutes': minutes, 'resets_at': resets_at}


def codex_line(rate_limits, stamp=None):
    """A rollout line with the real nesting: `payload.rate_limits` of a `token_count` event."""
    return json.dumps({'timestamp': iso(stamp or time.time()), 'type': 'event_msg',
                       'payload': {'type': 'token_count', 'info': None,
                                   'rate_limits': rate_limits}})


def codex_limits(primary, secondary, **extra):
    return dict({'limit_id': 'codex', 'limit_name': None, 'primary': primary,
                 'secondary': secondary, 'credits': {'has_credits': False, 'unlimited': False},
                 'plan_type': 'plus', 'rate_limit_reached_type': None}, **extra)


FAKE_CLAUDE = """import json, os, subprocess, sys, time
record = {{'argv': sys.argv[1:], 'cwd': os.getcwd(),
          'env': {{k: os.environ.get(k) for k in ('CLAUDE_CONFIG_DIR', 'CODEX_HOME', 'CLAUDECODE')}}}}
with open({log!r}, 'a') as handle:
    handle.write(json.dumps(record) + '\\n')
try:
    behaviour = json.load(open({behaviour!r}))
except OSError:
    behaviour = {{}}
if behaviour.get('child'):
    child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
    open(behaviour['child'], 'w').write(str(child.pid))
time.sleep(behaviour.get('sleep', 0))
print(behaviour.get('out', 'ok'))
sys.exit(behaviour.get('exit', 0))
"""


class QuotaCase(TempHome):
    """A probe in its own state folder, with a fake `claude` that counts its starts."""

    def setUp(self):
        super().setUp()
        TMP_STATE = Path(tempfile.mkdtemp(prefix='ap-quota-state-'))
        self.addCleanup(shutil.rmtree, TMP_STATE, ignore_errors=True)
        self.tmp_root = TMP_STATE
        self.state = TMP_STATE / 'state'
        self.fakebin = TMP_STATE / 'bin'
        self.fakebin.mkdir()
        self.start_log = TMP_STATE / 'claude-starts.log'
        self.behaviour = TMP_STATE / 'claude-behaviour.json'
        python_tool(self.fakebin / 'claude', FAKE_CLAUDE.format(log=str(self.start_log),
                                                                behaviour=str(self.behaviour)))
        patch = unittest.mock.patch.dict(os.environ, {
            'AUTOPILOT_STATE_DIR': str(self.state),
            'PATH': str(self.fakebin) + os.pathsep + os.environ.get('PATH', ''), **SECRETS})
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop('CLAUDE_CONFIG_DIR', None)
        os.environ.pop('CODEX_HOME', None)

    def starts(self):
        """How many times the fake `claude` started."""
        return len(self.calls())

    def calls(self):
        """One dict for each start of the fake `claude`: its arguments, folder and environment."""
        if not self.start_log.exists():
            return []
        return [json.loads(line) for line in self.start_log.read_text(encoding='utf-8').splitlines()]

    def behave(self, **behaviour):
        """What the fake `claude` does next: `exit`, `out`, `sleep` (seconds), `child` (a process)."""
        self.behaviour.write_text(json.dumps(behaviour), encoding='utf-8')

    def make_session(self, name, limit=None, status='running'):
        sdir = self.state / 'sessions' / name
        sdir.mkdir(parents=True)
        common.write_json(sdir / 'session.json', {'kind': 'run', 'target': 'p.md',
                                                  'repo': str(self.tmp_root)})
        common.write_json(sdir / 'state.json', {'status': status, 'limit': limit})
        return sdir

    def episode(self, resets_at=None, record=None, tool=None, resets=None, **extra):
        """A limit episode of the account `record` (default: the current account)."""
        episode = {'since': time.time() - 60, 'retries': 1, 'account': record or account.current()}
        if tool:
            episode['tool'] = tool
        if resets is not None or resets_at is not None:
            episode.update({'resets': resets or iso(resets_at), 'resets_at': resets_at})
        episode.update(extra)
        return episode

    def write_lines(self, path, lines, mtime=None):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
        if mtime:
            os.utime(path, (mtime, mtime))
        return path

    def transcript(self, lines, name='t1', home=None, mtime=None):
        home = home or (self.tmp_home / '.claude')
        return self.write_lines(home / 'projects' / '-proj' / f'{name}.jsonl', lines, mtime)

    def rollout(self, lines, name='a', home=None, day='2026/12/06', mtime=None):
        home = home or (self.tmp_home / '.codex')
        return self.write_lines(home / 'sessions' / day / f'rollout-{day.replace("/", "-")}-{name}.jsonl',
                                lines, mtime)

    def probe(self, cli='claude', **kwargs):
        """Steps 1 and 2 only: step 3 is cut off, and every process start is forbidden."""
        with unittest.mock.patch('subprocess.Popen') as popen, \
                unittest.mock.patch.object(quota, 'model_step', return_value=None):
            result = quota.probe(cli, **kwargs)
        # a raise would be turned into a note by the probe, so count the starts instead
        self.assertEqual(popen.call_count, 0, 'a process was started')
        # the output holds no raw reply, no token and no secret value
        text = json.dumps(result)
        self.assertNotIn('RAW-REPLY-TEXT', text)
        for value in SECRETS.values():
            self.assertNotIn(value, text)
        self.assertIs(result['model_call'], False)
        return result

    def assertNoStart(self):
        self.assertEqual(self.starts(), 0)


class QuotaEpisodeStep(QuotaCase):
    """Step 1: the reset time of the limit episode of a session with the same account."""

    def test_a_future_reset_time_gives_limited_and_starts_no_process(self):
        future = int(time.time()) + 3600
        self.make_session('s1', self.episode(future))
        result = self.probe()
        self.assertTrue(result['ok'])
        self.assertEqual((result['status'], result['source']), ('limited', 'limit-episode'))
        self.assertEqual(result['resets_at'], future)
        self.assertEqual(result['resets'], iso(future))
        self.assertTrue(3590 <= result['resets_in_s'] <= 3600)
        self.assertEqual(result['cli'], 'claude')
        self.assertEqual(result['account'], dict(account.current(), label='default'))
        self.assertEqual(result['notes'], [])
        self.assertNoStart()

    def test_a_past_reset_time_gives_free(self):
        self.make_session('s1', self.episode(int(time.time()) - 60))
        result = self.probe()
        self.assertEqual((result['status'], result['source']), ('free', 'limit-episode'))
        self.assertIsNone(result['resets_at'])
        self.assertNoStart()

    def test_the_newest_open_episode_of_the_account_wins(self):
        self.make_session('s1', self.episode(int(time.time()) + 7200))
        self.make_session('s2', self.episode(int(time.time()) - 60))  # newer by name
        self.assertEqual(self.probe()['status'], 'free')
        self.make_session('s3', None)  # a session with no open episode is no episode
        self.assertEqual(self.probe()['status'], 'free')

    def test_an_episode_of_another_account_is_skipped(self):
        other = profile_record(self.tmp_home, 'B')
        self.make_session('s1', self.episode(int(time.time()) + 3600, record=other))
        result = self.probe()  # the current account is `default`: step 2 has no record either
        self.assertFalse(result['ok'])
        self.assertIn('limit-episode: only episodes of other accounts', result['notes'])
        self.assertIn('disk-record: no record', result['notes'])
        self.assertNoStart()

    def test_the_account_is_the_current_one_under_a_profile(self):
        record = profile_record(self.tmp_home, 'B')
        self.make_session('s1', self.episode(int(time.time()) + 3600, record=record))
        with unittest.mock.patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': record['claude_config_dir']}):
            result = self.probe()
        self.assertEqual(result['status'], 'limited')
        self.assertEqual(result['account']['label'], 'B')

    def test_an_account_that_differs_in_one_field_is_another_account(self):
        record = dict(account.current(), codex_home=str(self.tmp_home / 'cx'))
        self.make_session('s1', self.episode(int(time.time()) + 3600, record=record))
        self.assertFalse(self.probe()['ok'])

    def test_an_old_episode_with_no_account_key_is_skipped_with_a_note(self):
        episode = self.episode(int(time.time()) + 3600)
        del episode['account']
        self.make_session('s1', episode)
        result = self.probe()
        self.assertFalse(result['ok'])
        self.assertIn('limit-episode: no account record', result['notes'])
        self.assertNoStart()

    def test_an_old_episode_is_skipped_and_an_older_one_of_the_account_answers(self):
        self.make_session('s1', self.episode(int(time.time()) + 3600))
        old = self.episode(int(time.time()) - 60)
        del old['account']
        self.make_session('s2', old)  # newer, but its account is unknown
        result = self.probe()
        self.assertEqual(result['status'], 'limited')
        self.assertEqual(result['notes'], ['limit-episode: no account record'])

    def test_an_episode_with_reset_text_and_no_epoch_gives_no_answer_and_goes_on(self):
        self.make_session('s1', self.episode(None, resets='3pm (Asia/Jerusalem)'))
        self.assertEqual(self.make_session_state('s1')['limit']['resets_at'], None)
        future = int(time.time()) + 1800
        self.transcript([claude_line('rejected', future)])
        result = self.probe()
        # step 1 gave no answer; step 2 answered
        self.assertEqual((result['status'], result['source']), ('limited', 'disk-record'))
        self.assertEqual(result['resets_at'], future)
        self.assertEqual(result['notes'], ['limit-episode: no reset time'])
        self.assertNoStart()

    def make_session_state(self, name):
        return common.read_json(self.state / 'sessions' / name / 'state.json')

    def test_an_episode_of_another_tool_does_not_answer_for_this_cli(self):
        self.make_session('s1', self.episode(int(time.time()) + 3600, tool='codex'))
        self.assertFalse(self.probe('claude')['ok'])
        self.assertEqual(self.probe('codex')['status'], 'limited')
        # an episode that names no tool counts for both
        self.make_session('s2', self.episode(int(time.time()) + 3600))
        self.assertEqual(self.probe('claude')['status'], 'limited')

    def test_the_session_option_reads_that_session_only(self):
        self.make_session('s1', self.episode(int(time.time()) + 3600))
        self.make_session('s2', self.episode(int(time.time()) - 60))
        self.assertEqual(self.probe(session='s1')['status'], 'limited')
        self.assertEqual(self.probe(session='s2')['status'], 'free')
        self.assertEqual(self.probe(session=str(self.state / 'sessions' / 's1'))['status'],
                         'limited')

    def test_an_unknown_session_gives_a_note_and_no_raise(self):
        result = self.probe(session='nope')
        self.assertFalse(result['ok'])
        self.assertIn('limit-episode: unknown session', result['notes'])
        self.assertFalse(self.probe(session='../s1')['ok'])

    def test_only_the_newest_twenty_sessions_are_read(self):
        self.make_session('s00', self.episode(int(time.time()) + 3600))  # the oldest
        for i in range(1, 21):
            self.make_session(f's{i:02d}')
        self.assertFalse(self.probe()['ok'])
        self.assertIn('limit-episode: no open episode', self.probe()['notes'])

    def test_a_damaged_state_file_is_no_answer_and_no_raise(self):
        sdir = self.make_session('s1')
        (sdir / 'state.json').write_text('{not json', encoding='utf-8')
        self.make_session('s2', {'account': 'not a record', 'resets_at': 'soon'})
        result = self.probe()
        self.assertFalse(result['ok'])
        self.assertIn('limit-episode: no account record', result['notes'])

    def test_an_exception_in_a_step_becomes_a_note(self):
        with unittest.mock.patch.object(quota.sessions, 'list_sessions', side_effect=OSError('x')):
            result = self.probe()
        self.assertFalse(result['ok'])
        self.assertIn('limit-episode: failed (OSError)', result['notes'])
        self.assertIn('disk-record: no record', result['notes'])

    def test_an_implausible_reset_time_is_no_answer(self):
        self.make_session('s1', self.episode(int(time.time()) * 1000, resets='soon'))  # milliseconds
        result = self.probe()
        self.assertFalse(result['ok'])
        self.assertIn('limit-episode: no reset time', result['notes'])

    def test_the_closed_episode_makes_no_claim(self):
        self.make_session('s1', None, status='done')
        self.assertFalse(self.probe()['ok'])
        self.assertNoStart()


class QuotaClaudeDiskStep(QuotaCase):
    """Step 2, Claude: `rate_limit_info` in the transcripts, read from disk."""

    def test_a_rejected_record_with_a_future_reset_gives_limited(self):
        future = int(time.time()) + 5400
        self.transcript([claude_line('rejected', future)])
        result = self.probe()
        self.assertEqual((result['status'], result['source']), ('limited', 'disk-record'))
        self.assertEqual(result['resets_at'], future)
        self.assertEqual(result['resets'], iso(future).split('.')[0] + 'Z')
        self.assertEqual(result['notes'], ['limit-episode: no open episode'])
        self.assertNoStart()

    def test_a_rejected_record_with_a_past_reset_gives_free(self):
        self.transcript([claude_line('rejected', int(time.time()) - 600)])
        result = self.probe()
        self.assertEqual((result['status'], result['source']), ('free', 'disk-record'))
        self.assertIsNone(result['resets_at'])

    def test_a_fresh_allowed_record_gives_free_and_a_stale_one_gives_no_answer(self):
        self.transcript([claude_line('allowed', None, stamp=time.time() - 60)])
        self.assertEqual(self.probe()['status'], 'free')
        self.transcript([claude_line('allowed_warning', None, stamp=time.time() - 60)])
        self.assertEqual(self.probe()['status'], 'free')
        self.transcript([claude_line('allowed', None, stamp=time.time() - 3600)])
        result = self.probe()
        self.assertFalse(result['ok'])
        self.assertIn('disk-record: stale or unclear record', result['notes'])
        self.assertNoStart()

    def test_an_allowed_record_with_no_time_stamp_gives_no_answer(self):
        line = json.loads(claude_line('allowed'))
        del line['timestamp']
        self.transcript([json.dumps(line)])
        self.assertFalse(self.probe()['ok'])

    def test_a_renamed_null_or_unknown_field_gives_no_answer(self):
        for line in (claude_line('rejected', field='state'),  # `status` renamed
                     claude_line(None, int(time.time()) + 3600),  # `status` null
                     claude_line('rejected', None),  # no reset time
                     claude_line('rejected', 'tomorrow'),  # a text reset time
                     claude_line('rejected', int(time.time()) * 1000),  # milliseconds
                     claude_line('overloaded', int(time.time()) + 3600),  # an unknown status
                     json.dumps({'timestamp': iso(time.time()),
                                 'apiErrorParams': {'rate_limit_info': None}}),
                     json.dumps({'timestamp': iso(time.time()),
                                 'apiErrorParams': {'rate_limit_info': 'rejected'}})):
            self.transcript([line])
            result = self.probe()
            self.assertFalse(result['ok'], line)
        self.assertNoStart()

    def test_no_transcript_gives_no_answer_with_a_note(self):
        result = self.probe()
        self.assertFalse(result['ok'])
        self.assertEqual(result['notes'], ['limit-episode: no open episode',
                                           'disk-record: no record'])
        self.assertEqual(result['error'], 'no answer from the limit episode, the disk record or '
                                          'the model call')

    def test_the_newest_record_wins(self):
        now = time.time()
        self.transcript([claude_line('rejected', int(now) + 3600, stamp=now - 600),
                         claude_line('allowed', None, stamp=now - 30)])
        self.assertEqual(self.probe()['status'], 'free')
        self.transcript([claude_line('allowed', None, stamp=now - 600),
                         claude_line('rejected', int(now) + 3600, stamp=now - 30)])
        self.assertEqual(self.probe()['status'], 'limited')

    def test_the_newest_record_wins_across_files(self):
        now = time.time()
        self.transcript([claude_line('rejected', int(now) + 3600, stamp=now - 600)], 'old',
                        mtime=now - 900)
        self.transcript([claude_line('allowed', None, stamp=now - 30)], 'new', mtime=now - 10)
        self.assertEqual(self.probe()['status'], 'free')

    def test_a_malformed_line_is_skipped(self):
        future = int(time.time()) + 3600
        self.transcript(['{"rate_limit_info": ', 'rate_limit_info garbage', '\xff\xfe',
                         claude_line('rejected', future), '{"rate_limit_info": {'])
        self.assertEqual(self.probe()['status'], 'limited')

    def test_a_record_at_the_top_level_is_found_too(self):
        future = int(time.time()) + 3600
        self.transcript([json.dumps({'type': 'rate_limit_event', 'timestamp': iso(time.time()),
                                     'rate_limit_info': {'status': 'rejected',
                                                         'resetsAt': future}})])
        self.assertEqual(self.probe()['resets_at'], future)

    def test_the_record_is_read_from_the_end_of_a_large_file(self):
        future = int(time.time()) + 3600
        filler = json.dumps({'type': 'user', 'message': 'x' * 1000})
        lines = [filler] * 600 + [claude_line('rejected', future)]  # about 600 KB
        path = self.transcript(lines)
        self.assertGreater(path.stat().st_size, quota.TAIL_BYTES)
        self.assertEqual(self.probe()['status'], 'limited')
        # a record that only the head of the file holds is not read
        self.transcript([claude_line('rejected', future)] + [filler] * 600)
        self.assertFalse(self.probe()['ok'])

    def test_only_the_newest_transcripts_are_read(self):
        future = int(time.time()) + 3600
        now = time.time()
        self.transcript([claude_line('rejected', future)], 'oldest', mtime=now - 5000)
        for i in range(quota.TRANSCRIPT_FILES):
            self.transcript(['{}'], f'n{i}', mtime=now - 100 + i)
        self.assertFalse(self.probe()['ok'])

    def test_the_folder_of_a_profile_is_read_and_the_default_folder_is_not(self):
        future = int(time.time()) + 3600
        self.transcript([claude_line('rejected', future)])  # in ~/.claude
        record = profile_record(self.tmp_home, 'P')
        with unittest.mock.patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': record['claude_config_dir']}):
            self.assertFalse(self.probe()['ok'])  # the profile folder has no record
            self.transcript([claude_line('allowed', None, stamp=time.time())],
                            home=Path(record['claude_config_dir']))
            result = self.probe()
        self.assertEqual((result['status'], result['account']['label']), ('free', 'P'))
        self.assertEqual(self.probe()['status'], 'limited')  # the default account again

    def test_the_disk_step_starts_no_process_and_reads_no_credential_file(self):
        (self.tmp_home / '.claude').mkdir()
        credentials = self.tmp_home / '.claude' / '.credentials.json'
        credentials.write_text('{"claudeAiOauth": {"accessToken": "TOKEN-IN-FILE"}}')
        self.transcript([claude_line('rejected', int(time.time()) + 3600)])
        opened = []
        real_open = open

        def spy(path, *args, **kwargs):
            opened.append(str(path))
            return real_open(path, *args, **kwargs)

        with unittest.mock.patch('builtins.open', spy):
            result = self.probe()
        self.assertEqual(result['status'], 'limited')
        self.assertFalse([p for p in opened if 'credentials' in p])
        self.assertNotIn('TOKEN-IN-FILE', json.dumps(result))
        self.assertNoStart()


class QuotaCodexDiskStep(QuotaCase):
    """Step 2, Codex: the nested `rate_limits` of the `token_count` events of the rollouts."""

    def answer(self, *lines, **kwargs):
        self.rollout(list(lines))
        return self.probe('codex', **kwargs)

    def test_the_primary_window_at_100_with_a_future_reset_gives_limited(self):
        future = int(time.time()) + 3600
        result = self.answer(codex_line(codex_limits(window(100.0, future), window(12.0, future + 9))))
        self.assertEqual((result['status'], result['source'], result['cli']),
                         ('limited', 'disk-record', 'codex'))
        self.assertEqual(result['resets_at'], future)
        self.assertNoStart()

    def test_the_secondary_window_at_100_gives_limited_with_the_secondary_reset(self):
        now = int(time.time())
        result = self.answer(codex_line(codex_limits(window(44.0, now + 600),
                                                     window(100.0, now + 86400, 10080))))
        self.assertEqual((result['status'], result['resets_at']), ('limited', now + 86400))

    def test_both_windows_at_100_give_limited_with_the_later_reset(self):
        now = int(time.time())
        result = self.answer(codex_line(codex_limits(window(100, now + 600),
                                                     window(100.0, now + 86400, 10080))))
        self.assertEqual((result['status'], result['resets_at']), ('limited', now + 86400))
        result = self.answer(codex_line(codex_limits(window(100, now + 9000),
                                                     window(100.0, now + 600, 10080))))
        self.assertEqual(result['resets_at'], now + 9000)

    def test_a_window_at_100_with_a_past_reset_does_not_count(self):
        now = int(time.time())
        result = self.answer(codex_line(codex_limits(window(100.0, now - 60),
                                                     window(20.0, now + 86400, 10080))))
        self.assertEqual((result['status'], result['source']), ('free', 'disk-record'))
        # the exhausted window with a past reset, and one that is exhausted with a future reset
        result = self.answer(codex_line(codex_limits(window(100.0, now - 60),
                                                     window(100.0, now + 7200, 10080))))
        self.assertEqual((result['status'], result['resets_at']), ('limited', now + 7200))

    def test_both_windows_below_100_and_a_fresh_event_give_free(self):
        now = int(time.time())
        result = self.answer(codex_line(codex_limits(window(31.0, now + 600),
                                                     window(60.0, now + 86400, 10080)),
                                        stamp=time.time() - 120))
        self.assertEqual(result['status'], 'free')
        self.assertIsNone(result['resets_at'])
        self.assertNoStart()

    def test_an_old_event_below_100_gives_no_answer(self):
        now = int(time.time())
        result = self.answer(codex_line(codex_limits(window(31.0, now + 600), window(60.0, now + 9)),
                                        stamp=time.time() - 3600))
        self.assertFalse(result['ok'])
        self.assertIn('disk-record: stale or unclear record', result['notes'])

    def test_an_old_event_with_a_future_reset_still_gives_limited(self):
        future = int(time.time()) + 86400
        result = self.answer(codex_line(codex_limits(window(100.0, future), None),
                                        stamp=time.time() - 7200))
        self.assertEqual((result['status'], result['resets_at']), ('limited', future))

    def test_null_rate_limits_give_no_answer(self):
        result = self.answer(codex_line(None), codex_line(None))
        self.assertFalse(result['ok'])
        self.assertEqual(result['notes'][-1], 'disk-record: no record')

    def test_odd_windows_are_skipped_without_a_raise(self):
        now = int(time.time())
        low = window(10.0, now + 600)
        cases = {
            'missing secondary': ({'primary': low}, 'free'),
            'null primary': (codex_limits(None, window(100.0, now + 600)), 'limited'),
            'null both': (codex_limits(None, None), None),
            'string used_percent': (codex_limits(window('100', now + 600), None), None),
            'string with a valid window': (codex_limits(window('100', now + 600), low), 'free'),
            'string resets_at': (codex_limits(window(100.0, 'soon'), None), None),
            'a window that is a list': (codex_limits([100.0], low), 'free'),
            'a window that is a number': (codex_limits(100, low), 'free'),
            'a bool used_percent': (codex_limits(window(True, now + 600), None), None),
            'unknown extra key': (dict(codex_limits(low, None),
                                       tertiary=window(100.0, now + 600)), 'free'),
            'rate_limits is a list': ([window(100.0, now + 600)], None),
            'rate_limits is a string': ('limited', None),
            'resets_at in milliseconds': (codex_limits(window(100.0, now * 1000), None), None),
        }
        for name, (limits_value, want) in cases.items():
            result = self.answer(codex_line(limits_value))
            self.assertEqual(result['status'], want, name)
            self.assertEqual(result['ok'], want is not None, name)
        self.assertNoStart()

    def test_a_newer_unreadable_exhausted_event_blocks_an_older_free_one(self):
        now = int(time.time())
        older = codex_line(codex_limits(window(10.0, now + 600), None), stamp=now - 120)
        newer = codex_line(codex_limits({'used_percent': 100.0, 'window_minutes': 300}, None),
                           stamp=now - 60)
        result = self.answer(older, newer)
        self.assertFalse(result['ok'])
        self.assertIsNone(result['status'])

    def test_an_exhausted_window_that_cannot_be_read_never_gives_free(self):
        now = int(time.time())
        no_reset = {'used_percent': 100.0, 'window_minutes': 300}
        result = self.answer(codex_line(codex_limits(no_reset, window(10.0, now + 600))))
        self.assertFalse(result['ok'])
        # a readable exhausted window still gives limited
        result = self.answer(codex_line(codex_limits(no_reset, window(100.0, now + 600))))
        self.assertEqual(result['status'], 'limited')

    def test_the_newest_event_with_a_valid_window_wins_over_an_older_limited_one(self):
        now = int(time.time())
        result = self.answer(
            codex_line(codex_limits(window(100.0, now + 3600), None), stamp=time.time() - 300),
            codex_line(codex_limits(window(5.0, now + 3600), None), stamp=time.time() - 30))
        self.assertEqual(result['status'], 'free')

    def test_an_event_without_a_valid_window_does_not_hide_an_older_one(self):
        now = int(time.time())
        result = self.answer(
            codex_line(codex_limits(window(100.0, now + 3600), None), stamp=time.time() - 300),
            codex_line(None, stamp=time.time() - 30),
            codex_line(codex_limits(None, None), stamp=time.time() - 20))
        self.assertEqual((result['status'], result['resets_at']), ('limited', now + 3600))

    def test_other_lines_and_event_types_are_ignored(self):
        now = int(time.time())
        other = json.dumps({'timestamp': iso(time.time()), 'type': 'event_msg',
                            'payload': {'type': 'agent_message', 'message': 'token_count',
                                        'rate_limits': codex_limits(window(100.0, now + 600), None)}})
        wrong_type = json.dumps({'timestamp': iso(time.time()), 'type': 'response_item',
                                 'payload': {'type': 'token_count',
                                             'rate_limits': codex_limits(window(100.0, now + 600),
                                                                         None)}})
        result = self.answer('{"token_count": ', other, wrong_type, 'token_count')
        self.assertFalse(result['ok'])

    def test_the_newest_rollout_files_are_read_and_the_fixed_number_bounds_them(self):
        now = time.time()
        future = int(now) + 3600
        self.rollout([codex_line(codex_limits(window(100.0, future), None), stamp=now - 100)],
                     'x', day='2026/12/01', mtime=now - 5000)
        for i in range(quota.ROLLOUT_FILES):
            self.rollout([codex_line(None, stamp=now - 50)], f'n{i}', day='2026/12/06',
                         mtime=now - 100 + i)
        self.assertFalse(self.probe('codex')['ok'])  # the old day is not read
        # fewer new files: the older day is reached
        for path in (self.tmp_home / '.codex' / 'sessions' / '2026' / '12' / '06').iterdir():
            path.unlink()
        self.assertEqual(self.probe('codex')['status'], 'limited')

    def test_codex_home_decides_the_folder(self):
        future = int(time.time()) + 3600
        home = self.tmp_home / 'cx'
        self.rollout([codex_line(codex_limits(window(100.0, future), None))], home=home)
        self.assertFalse(self.probe('codex')['ok'])  # the default folder has no rollout
        with unittest.mock.patch.dict(os.environ, {'CODEX_HOME': str(home)}):
            result = self.probe('codex')
        self.assertEqual((result['status'], result['resets_at']), ('limited', future))

    def test_no_rollout_folder_gives_no_answer_and_starts_no_process(self):
        result = self.probe('codex')
        self.assertFalse(result['ok'])
        self.assertEqual(result['error'], 'no answer from the limit episode or the disk record '
                                          'of the codex CLI (it has no model call)')
        self.assertNoStart()

    def test_a_claude_record_does_not_answer_for_codex_and_the_reverse(self):
        future = int(time.time()) + 3600
        self.transcript([claude_line('rejected', future)])
        self.assertFalse(self.probe('codex')['ok'])
        self.rollout([codex_line(codex_limits(window(100.0, future), None))])
        self.assertEqual(self.probe('codex')['status'], 'limited')
        shutil.rmtree(self.tmp_home / '.claude')
        self.assertFalse(self.probe('claude')['ok'])


class QuotaAfterLogin(QuotaCase):
    """A new login in the same folder: the older records of the folder are of the old account."""

    def setUp(self):
        super().setUp()
        os.environ.pop('AUTOPILOT_SESSION', None)
        self.now = time.time()
        self.future = int(self.now) + 3600
        write_login(self.tmp_home, UUID_A)

    def log_in(self, ago=600):
        """The chat sees a new login in the default folder, `ago` seconds ago."""
        flow = 'flow-20261201-100000-abcd'
        common.write_json(self.state / 'flows' / flow / 'flow.json', {'owner': 'chat-1'})
        with unittest.mock.patch.object(common, 'now', lambda: self.now - ago):
            self.assertTrue(chataccount.record_chat(flow, 'chat-1'))
            write_login(self.tmp_home, UUID_B)
            self.assertTrue(chataccount.record_chat(flow, 'chat-1'))
        self.assertEqual(account.login_time(account.current()), self.now - ago)

    def old_record(self):
        """The current account as a record from before Story 6: it makes no claim on the login."""
        return {k: v for k, v in account.current().items() if k != 'account_id'}

    def test_an_old_rejected_record_is_ignored_and_a_newer_one_counts(self):
        self.transcript([claude_line('rejected', self.future, stamp=self.now - 700)])
        self.assertEqual(self.probe()['status'], 'limited')
        self.log_in()
        result = self.probe()
        self.assertFalse(result['ok'])
        self.assertIn('disk-record: no record', result['notes'])
        self.transcript([claude_line('rejected', self.future, stamp=self.now - 500)], 't2')
        self.assertEqual((self.probe()['status'], self.probe()['resets_at']),
                         ('limited', self.future))

    def test_an_old_allowed_record_and_a_record_with_no_time_are_ignored(self):
        self.log_in()
        line = json.loads(claude_line('rejected', self.future))
        del line['timestamp']
        self.transcript([json.dumps(line), claude_line('allowed', None, stamp=self.now - 700)])
        self.assertFalse(self.probe()['ok'])

    def test_an_old_episode_is_ignored_also_one_with_no_account_id(self):
        for record in (self.old_record(), account.current()):
            self.make_session(f's{len(record)}', self.episode(self.future, record=record,
                                                              since=self.now - 700))
        self.assertEqual(self.probe()['status'], 'limited')
        self.log_in()
        result = self.probe()
        self.assertFalse(result['ok'])
        self.assertIn('limit-episode: only episodes from before the last login', result['notes'])
        self.make_session('s0', self.episode(self.future, record=self.old_record(),
                                             since=self.now - 500))
        self.assertEqual((self.probe()['status'], self.probe()['source']),
                         ('limited', 'limit-episode'))

    def test_an_episode_with_no_start_time_is_ignored_after_a_login(self):
        self.make_session('s1', self.episode(self.future, record=self.old_record(), since=None))
        self.assertEqual(self.probe()['status'], 'limited')
        self.log_in()
        self.assertFalse(self.probe()['ok'])

    def test_a_codex_probe_is_not_affected(self):
        self.log_in()
        self.make_session('s1', self.episode(self.future, tool='codex', since=self.now - 700))
        self.assertEqual(self.probe('codex')['source'], 'limit-episode')
        common.write_json(self.state / 'sessions' / 's1' / 'state.json', {'status': 'done'})
        self.rollout([codex_line(codex_limits(window(100.0, self.future), None),
                                 stamp=self.now - 700)])
        self.assertEqual(self.probe('codex')['source'], 'disk-record')

    def test_another_claude_folder_is_not_affected(self):
        record = profile_record(self.tmp_home, 'P')
        self.transcript([claude_line('rejected', self.future, stamp=self.now - 700)],
                        home=Path(record['claude_config_dir']))
        self.log_in()
        with unittest.mock.patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': record['claude_config_dir']}):
            self.assertEqual(self.probe()['status'], 'limited')

    def test_the_cached_call_of_the_old_login_is_not_used(self):
        folder = self.state / 'quota'
        folder.mkdir(parents=True)
        common.write_json(folder / f'{account.key(account.current())}.json', {
            'checked_at': self.now - 60, 'kind': 'limited', 'resets_at': self.future,
            'message': 'soon'})
        self.assertEqual(quota.probe('claude')['status'], 'limited')
        self.log_in()
        result = quota.probe('claude')
        self.assertEqual((result['status'], result['model_call']), ('free', True))


class QuotaProbeCommand(QuotaCase):
    """`AP quota-probe` on the command line."""

    def run_main(self, *argv):
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                cli.main(['quota-probe', *argv])
            code = 0
        except SystemExit as exc:
            code = exc.code
        return code, json.loads(out.getvalue())

    def test_an_answer_is_one_json_object_with_exit_code_0(self):
        future = int(time.time()) + 3600
        self.make_session('s1', self.episode(future))
        code, data = self.run_main('--cli', 'claude')
        self.assertEqual(code, 0)
        self.assertEqual(sorted(data), sorted(['ok', 'status', 'resets_at', 'resets', 'resets_in_s',
                                               'source', 'model_call', 'account', 'cli', 'notes']))
        self.assertEqual((data['ok'], data['status'], data['cli']), (True, 'limited', 'claude'))
        self.assertNoStart()

    def test_no_answer_prints_the_error_and_exits_with_1(self):
        code, data = self.run_main('--cli', 'codex')
        self.assertEqual(code, 1)
        self.assertFalse(data['ok'])
        self.assertIn('no answer', data['error'])
        self.assertNoStart()

    def test_the_session_option(self):
        self.make_session('s1', self.episode(int(time.time()) - 60))
        code, data = self.run_main('--cli', 'claude', '--session', 's1')
        self.assertEqual((code, data['status']), (0, 'free'))
        code, data = self.run_main('--cli', 'codex', '--session', 'zz')
        self.assertEqual(code, 1)
        self.assertIn('limit-episode: unknown session', data['notes'])

    def test_an_unknown_cli_is_refused_by_the_parser(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
            cli.build_parser().parse_args(['quota-probe', '--cli', 'gemini'])
        self.assertEqual(caught.exception.code, 2)
        args = cli.build_parser().parse_args(['quota-probe', '--session', 'x'])
        self.assertIs(args.fn, quota.cmd_quota_probe)
        self.assertEqual((args.cli, args.session), (None, 'x'))

    def test_the_default_cli_is_the_executor_of_the_repository_config(self):
        repo = self.tmp_root / 'repo'
        (repo / '.ralphex').mkdir(parents=True)
        (repo / '.ralphex' / 'config').write_text('executor = codex\n', encoding='utf-8')
        env = {'RALPHEX_CONFIG_DIR': str(self.tmp_root / 'noglobal')}
        with unittest.mock.patch.dict(os.environ, env), \
                unittest.mock.patch.object(common, 'git_root', return_value=str(repo)):
            self.assertEqual(quota.default_cli(), 'codex')
            self.assertEqual(quota.probe()['cli'], 'codex')
            (repo / '.ralphex' / 'config').write_text('executor = gemini\n', encoding='utf-8')
            self.assertEqual(quota.default_cli(), 'claude')
            (repo / '.ralphex' / 'config').unlink()
            self.assertEqual(quota.default_cli(), 'claude')
        with unittest.mock.patch.dict(os.environ, env), \
                unittest.mock.patch.object(common, 'git_root', return_value=None):
            self.assertEqual(quota.default_cli(), 'claude')

    def test_the_entry_file_runs_the_command_in_a_fresh_process(self):
        future = int(time.time()) + 3600
        self.make_session('s1', self.episode(future))
        env = dict(os.environ, HOME=str(self.tmp_home), USERPROFILE=str(self.tmp_home))
        res = subprocess.run([sys.executable, str(DRIVER), 'quota-probe', '--cli', 'claude'],
                             cwd=str(self.tmp_root), env=env, capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual((data['status'], data['resets_at'], data['source']),
                         ('limited', future, 'limit-episode'))
        for value in SECRETS.values():
            self.assertNotIn(value, res.stdout + res.stderr)
        self.assertNoStart()


# ---- Story 5, Task 5: AP quota-probe, step 3 (one cheap call) and the cache ----

def limit_text(resets_at):
    """The limit message of the CLI, with an ISO reset time that `parse_reset` reads."""
    stamp = datetime.fromtimestamp(resets_at, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    return f"You've hit your limit - resets at {stamp} RAW-REPLY-TEXT", stamp


class QuotaModelCall(QuotaCase):
    """Step 3: one cheap `claude -p` call, and the cache that guards it."""

    def call_probe(self, cli='claude', **kwargs):
        """The probe with the fake `claude` allowed. Its output holds no raw reply and no secret."""
        result = quota.probe(cli, **kwargs)
        text = json.dumps(result)
        self.assertNotIn('RAW-REPLY-TEXT', text)
        for value in SECRETS.values():
            self.assertNotIn(value, text)
        return result

    def end_episode(self, name):
        common.write_json(self.state / 'sessions' / name / 'state.json',
                          {'status': 'running', 'limit': None})

    def cache_files(self):
        folder = self.state / 'quota'
        return sorted(folder.glob('*.json')) if folder.exists() else []

    def write_cache(self, kind, age_s=0, resets_at=None, message=None, record=None):
        folder = self.state / 'quota'
        folder.mkdir(parents=True, exist_ok=True)
        entry = {'checked_at': time.time() - age_s, 'kind': kind, 'resets_at': resets_at,
                 'message': message}
        common.write_json(folder / f'{account.key(record or account.current())}.json', entry)
        return entry

    # the three results of one call

    def test_exit_0_gives_free_from_a_model_call(self):
        result = self.call_probe()
        self.assertTrue(result['ok'])
        self.assertEqual((result['status'], result['source']), ('free', 'model-call'))
        self.assertIs(result['model_call'], True)
        self.assertIs(result['cached'], False)
        self.assertAlmostEqual(result['checked_at'], time.time(), delta=60)
        self.assertIsNone(result['resets_at'])
        self.assertEqual(self.starts(), 1)
        self.assertIn('limit-episode: no open episode', result['notes'])
        self.assertIn('disk-record: no record', result['notes'])

    def test_a_limit_message_gives_limited_with_the_reset_time(self):
        future = int(time.time()) + 3600
        text, stamp = limit_text(future)
        self.behave(exit=1, out=text)
        result = self.call_probe()
        self.assertTrue(result['ok'])
        self.assertEqual((result['status'], result['source']), ('limited', 'model-call'))
        self.assertEqual(result['resets_at'], future)
        self.assertEqual(result['resets'], stamp)
        self.assertTrue(3590 <= result['resets_in_s'] <= 3600)
        self.assertIs(result['model_call'], True)

    def test_a_limit_message_with_only_a_reset_text_gives_limited_with_no_epoch(self):
        self.behave(exit=1, out="You've hit your limit \u00b7 resets 3pm (Asia/Jerusalem)\nRAW-REPLY-TEXT")
        result = self.call_probe()
        self.assertEqual((result['status'], result['source']), ('limited', 'model-call'))
        self.assertIsNone(result['resets_at'])
        self.assertIsNone(result['resets_in_s'])
        self.assertTrue(result['resets'].startswith('3pm'))

    def test_another_failure_is_an_error_that_names_it_and_never_a_guess(self):
        cases = (('something broke RAW-REPLY-TEXT', 'the claude call failed (exit code 1)'),
                 ('Not logged in \u00b7 Please run /login RAW-REPLY-TEXT', 'claude is not logged in'),
                 ('connect ECONNREFUSED 1.2.3.4:443 RAW-REPLY-TEXT', 'claude could not reach the network'))
        for out, message in cases:
            with self.subTest(message=message):
                shutil.rmtree(self.state / 'quota', ignore_errors=True)
                self.behave(exit=1, out=out)
                result = self.call_probe()
                self.assertFalse(result['ok'])
                self.assertEqual(result['error'], message)
                self.assertEqual((result['source'], result['model_call'], result['status']),
                                 ('model-call', True, None))
                self.assertIs(result['cached'], False)

    def test_a_timeout_is_an_error_and_the_process_tree_is_killed(self):
        child = self.tmp_root / 'child.pid'
        self.behave(sleep=30, child=str(child))
        started = time.monotonic()
        with unittest.mock.patch.object(quota, 'CALL_TIMEOUT_S', 2):
            result = self.call_probe()
        self.assertLess(time.monotonic() - started, 20)
        self.assertFalse(result['ok'])
        self.assertEqual(result['error'], 'the claude call timed out after 2 s')
        self.assertEqual((result['source'], result['model_call']), ('model-call', True))
        if os.name != 'nt':  # the child of the fake dies with it: it shares the process group
            pid = int(child.read_text(encoding='utf-8'))
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    break
                time.sleep(0.1)
            else:
                os.kill(pid, 9)
                self.fail('the child of the timed-out call is still alive')

    def test_a_claude_that_is_not_installed_is_a_note_and_an_error_with_no_cache(self):
        empty = self.tmp_root / 'empty-bin'
        empty.mkdir()
        with unittest.mock.patch.dict(os.environ, {'PATH': str(empty)}):
            result = self.call_probe()
        self.assertFalse(result['ok'])
        self.assertIn('model-call: the claude CLI was not found', result['notes'])
        self.assertIs(result['model_call'], False)
        self.assertEqual(self.cache_files(), [])
        self.assertEqual(self.starts(), 0)

    # what the call is

    def test_the_call_has_the_cheap_flags_and_runs_in_the_quota_folder(self):
        result = self.call_probe()
        self.assertTrue(result['ok'])
        (call,) = self.calls()
        argv = call['argv']
        self.assertEqual(argv[0], '-p')
        self.assertIn('--no-session-persistence', argv)
        self.assertIn('--strict-mcp-config', argv)
        self.assertEqual(argv[argv.index('--tools') + 1], '')  # no tools
        self.assertEqual(argv[argv.index('--model') + 1], 'haiku')
        self.assertEqual(argv[argv.index('--effort') + 1], 'low')
        self.assertEqual(json.loads(argv[argv.index('--settings') + 1]), {'disableAllHooks': True})
        self.assertEqual(argv[-2:], ['--', quota.CALL_PROMPT])  # a fixed prompt, after the options
        self.assertEqual(Path(call['cwd']).resolve(), (self.state / 'quota').resolve())
        for value in SECRETS.values():
            self.assertNotIn(value, json.dumps(argv))

    def test_the_call_runs_under_the_current_account_and_a_clean_environment(self):
        profile = self.profile_dir('A')
        with unittest.mock.patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': profile, 'CLAUDECODE': '1',
                                                   'CODEX_HOME': ''}):
            self.call_probe()
        with unittest.mock.patch.dict(os.environ, {'CLAUDECODE': '1'}):
            os.environ.pop('CLAUDE_CONFIG_DIR', None)
            self.call_probe()
        first, second = self.calls()
        self.assertEqual(first['env']['CLAUDE_CONFIG_DIR'], profile)
        self.assertIsNone(first['env']['CLAUDECODE'])  # a session variable never reaches the call
        self.assertIsNone(second['env']['CLAUDE_CONFIG_DIR'])  # the default account has no variable

    def test_judge_reads_the_exit_code_and_the_limit_wording(self):
        for code, out, kind in ((0, 'ok', 'free'), (0, '', 'free'), (1, '', 'error'),
                                (1, "API Error: 429 RAW-REPLY-TEXT", 'limited'),
                                (2, 'rate limit reached, resets 3pm', 'limited'),
                                ('timeout', '', 'error'), ('start', '', 'error')):
            with self.subTest(code=code, out=out):
                self.assertEqual(quota.judge(code, out)[0], kind)

    # the cache

    def test_a_second_probe_within_10_minutes_makes_no_second_call(self):
        future = int(time.time()) + 3600
        cases = (('free', {}), ('limited', {'exit': 1, 'out': limit_text(future)[0]}),
                 ('error', {'exit': 1, 'out': 'something broke RAW-REPLY-TEXT'}))
        for kind, behaviour in cases:
            with self.subTest(kind=kind):
                shutil.rmtree(self.state / 'quota', ignore_errors=True)
                self.start_log.unlink(missing_ok=True)
                self.behave(**behaviour)
                first = self.call_probe()
                second = self.call_probe()
                self.assertEqual(self.starts(), 1)
                self.assertIs(first['cached'], False)
                self.assertIs(second['cached'], True)
                self.assertIs(second['model_call'], False)
                self.assertEqual(second['checked_at'], first['checked_at'])
                for name in ('ok', 'status', 'resets_at', 'resets', 'source', 'error'):
                    self.assertEqual(second.get(name), first.get(name), name)

    def test_the_cache_entry_has_four_fields_and_no_secret_and_no_raw_reply(self):
        self.behave(exit=1, out='something broke RAW-REPLY-TEXT')
        self.call_probe()
        (path,) = self.cache_files()
        self.assertEqual(path.name, account.key(account.current()) + '.json')
        entry = json.loads(path.read_text(encoding='utf-8'))
        self.assertEqual(sorted(entry), ['checked_at', 'kind', 'message', 'resets_at'])
        self.assertEqual((entry['kind'], entry['message']), ('error', 'the claude call failed (exit code 1)'))
        for value in SECRETS.values():
            self.assertNotIn(value, path.read_text(encoding='utf-8'))
        self.assertNotIn('RAW-REPLY-TEXT', path.read_text(encoding='utf-8'))
        self.assertEqual(sorted(p.name for p in (self.state / 'quota').iterdir()), [path.name])

    def test_an_old_cache_entry_makes_a_new_call(self):
        for kind, age in (('free', 11 * 60), ('error', 11 * 60)):
            with self.subTest(kind=kind):
                self.start_log.unlink(missing_ok=True)
                self.write_cache(kind, age, message='the claude call failed (exit code 1)')
                self.assertEqual(self.call_probe()['source'], 'model-call')
                self.assertEqual(self.starts(), 1)
        for kind, age in (('free', 9 * 60), ('error', 9 * 60)):
            with self.subTest(kind=kind, young=True):
                self.start_log.unlink(missing_ok=True)
                self.write_cache(kind, age, message='the claude call failed (exit code 1)')
                self.assertTrue(self.call_probe()['cached'])
                self.assertEqual(self.starts(), 0)

    def test_a_cached_limited_is_kept_until_its_reset_time_and_then_asked_again(self):
        now = time.time()
        self.write_cache('limited', 3 * 3600, resets_at=int(now) + 600)  # older than 10 minutes
        result = self.call_probe()
        self.assertEqual((result['status'], result['cached'], result['model_call']),
                         ('limited', True, False))
        self.assertEqual(result['resets_at'], int(now) + 600)
        self.assertEqual(self.starts(), 0)
        self.write_cache('limited', 3 * 3600, resets_at=int(now) - 5)  # the reset is past
        result = self.call_probe()
        self.assertEqual((result['status'], result['cached'], result['model_call']),
                         ('free', False, True))
        self.assertEqual(self.starts(), 1)

    def test_a_limited_cache_with_no_reset_time_holds_for_10_minutes_only(self):
        self.write_cache('limited', 300, message='3pm (Asia/Jerusalem)')
        result = self.call_probe()
        self.assertEqual((result['status'], result['resets'], result['cached']),
                         ('limited', '3pm (Asia/Jerusalem)', True))
        self.assertEqual(self.starts(), 0)
        self.write_cache('limited', 700, message='3pm (Asia/Jerusalem)')
        self.assertEqual(self.call_probe()['source'], 'model-call')
        self.assertEqual(self.starts(), 1)

    def test_a_damaged_cache_is_no_cache(self):
        folder = self.state / 'quota'
        folder.mkdir(parents=True)
        path = folder / f'{account.key(account.current())}.json'
        bad = ('not json', '[]', '{"kind": "free"}', '{"kind": "maybe", "checked_at": 1}',
               json.dumps({'kind': 'free', 'checked_at': time.time() + 3600}),
               json.dumps({'kind': 'free', 'checked_at': 'now'}))
        for text in bad:
            with self.subTest(text=text[:30]):
                self.start_log.unlink(missing_ok=True)
                path.write_text(text, encoding='utf-8')
                self.assertEqual(self.call_probe()['source'], 'model-call')
                self.assertEqual(self.starts(), 1)

    def test_a_cached_free_is_beaten_by_an_episode_or_a_disk_record(self):
        self.call_probe()
        self.assertEqual(self.starts(), 1)
        future = int(time.time()) + 3600
        self.make_session('s1', self.episode(future))
        result = self.call_probe()
        self.assertEqual((result['status'], result['source'], result['model_call']),
                         ('limited', 'limit-episode', False))
        self.assertNotIn('cached', result)
        self.end_episode('s1')
        self.transcript([claude_line('rejected', future)])
        result = self.call_probe()
        self.assertEqual((result['status'], result['source']), ('limited', 'disk-record'))
        self.assertEqual(self.starts(), 1)  # no second call

    def test_two_accounts_that_differ_in_one_field_use_two_cache_files(self):
        self.call_probe()
        with unittest.mock.patch.dict(os.environ, {'CODEX_HOME': str(self.tmp_home / 'codex-b')}):
            other = self.call_probe()
            self.assertIs(other['cached'], False)
        with unittest.mock.patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': self.profile_dir('A')}):
            self.assertIs(self.call_probe()['cached'], False)
        self.assertEqual(self.starts(), 3)
        names = [path.name for path in self.cache_files()]
        self.assertEqual(len(names), 3)
        self.assertEqual(len(set(names)), 3)
        self.assertIn(account.key(account.current()) + '.json', names)

    def test_two_probes_at_the_same_time_make_one_call(self):
        import threading
        self.behave(sleep=1)
        results = []
        threads = [threading.Thread(target=lambda: results.append(quota.probe('claude')))
                   for _ in range(3)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(60)
        self.assertEqual(len(results), 3)
        self.assertEqual(self.starts(), 1)
        self.assertTrue(all(r['ok'] and r['status'] == 'free' for r in results))
        self.assertEqual(sorted(r['model_call'] for r in results), [False, False, True])
        self.assertEqual(sorted(r['cached'] for r in results), [False, True, True])

    def test_a_cache_that_cannot_be_written_loses_the_cache_and_not_the_answer(self):
        with unittest.mock.patch.object(common, 'write_json', side_effect=OSError('read-only')):
            result = self.call_probe()
        self.assertEqual((result['status'], result['model_call']), ('free', True))
        self.assertEqual(self.cache_files(), [])

    # no call unless nothing else answers

    def test_an_answer_of_step_1_or_2_never_reaches_step_3(self):
        future = int(time.time()) + 3600
        self.make_session('s1', self.episode(future))
        with unittest.mock.patch.object(quota, 'model_step') as step3:
            self.assertEqual(quota.probe('claude')['source'], 'limit-episode')
            self.end_episode('s1')
            self.transcript([claude_line('rejected', future)])
            self.assertEqual(quota.probe('claude')['source'], 'disk-record')
        self.assertEqual(step3.call_count, 0)
        self.assertEqual(self.starts(), 0)
        self.assertEqual(self.cache_files(), [])
        self.assertFalse((self.state / 'quota').exists())

    def test_codex_with_no_answer_is_an_error_with_no_call_and_no_cache(self):
        result = self.call_probe('codex')
        self.assertFalse(result['ok'])
        self.assertIn('no answer', result['error'])
        self.assertIn('codex', result['error'])
        self.assertEqual((result['source'], result['model_call']), (None, False))
        self.assertEqual(self.starts(), 0)
        self.assertFalse((self.state / 'quota').exists())

    def test_the_command_prints_a_failed_call_and_exits_with_1(self):
        self.behave(exit=1, out='Not logged in')
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as caught:
            cli.main(['quota-probe', '--cli', 'claude'])
        self.assertEqual(caught.exception.code, 1)
        data = json.loads(out.getvalue())
        self.assertEqual((data['ok'], data['error'], data['source']),
                         (False, 'claude is not logged in', 'model-call'))
        self.assertIs(data['model_call'], True)


class QuotaHelpers(unittest.TestCase):
    def test_iso_epoch_reads_the_forms_of_the_cli_stamps(self):
        want = 1794322800.0
        for text in ('2026-11-10T15:00:00Z', '2026-11-10T15:00:00.000Z', '2026-11-10T15:00:00+00:00',
                     '2026-11-10T15:00:00.123456789Z', '2026-11-10T17:00:00+02:00'):
            self.assertAlmostEqual(quota.iso_epoch(text), want, delta=1, msg=text)
        for text in (None, 5, '', 'yesterday', '2026-11-10', '2026-13-40T99:00:00Z'):
            self.assertIsNone(quota.iso_epoch(text), text)

    def test_number_and_epoch_refuse_odd_values(self):
        for value in (True, False, None, 'x', '5', [1], float('nan'), float('inf')):
            self.assertFalse(quota.number(value), value)
        for value in (0, -5, True, None, 'x', 1e12, float('nan')):
            self.assertIsNone(quota.epoch(value), value)
        self.assertEqual(quota.epoch(1794322800), 1794322800.0)

    def test_fresh_allows_a_small_clock_skew_only(self):
        now = 1_000_000.0
        self.assertTrue(quota.fresh(now - 60, now))
        self.assertTrue(quota.fresh(now + 30, now))
        self.assertFalse(quota.fresh(now + 600, now))
        self.assertFalse(quota.fresh(now - 3600, now))
        self.assertFalse(quota.fresh(None, now))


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

    def test_the_hooks_and_the_flow_commands_import_chataccount(self):
        for name in ('hooks.py', 'flowwatch.py', 'flowcmd.py'):
            self.assertIn('chataccount', self.package_imports(name))

    def test_quotadisk_imports_only_account_and_quota_imports_it(self):
        self.assertEqual(self.package_imports('quotadisk.py'), {'account'})
        self.assertIn('quotadisk', self.package_imports('quota.py'))

    def test_the_import_helper_sees_a_forbidden_import(self):
        # the check above must be able to fail: run the helper on a module that has imports
        self.assertIn('common', self.package_imports('sessions.py'))


if __name__ == '__main__':
    unittest.main()
