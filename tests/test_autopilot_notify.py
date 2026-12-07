"""Story 20: notification settings and their secrets.

Every test uses temporary home, config and state folders. No test reads a real config, sends a
message or starts a tool other than Git.
"""
import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
from autopilot_driver import capabilities, cli, doctor, ini, templates  # noqa: E402

TELEGRAM = '110201543:AAH-telegram-secret'
SLACK = 'xoxb-slack-secret'
PASSWORD = 'smtp-secret-password'
HOOK = 'https://hooks.example.test/T000/hook-secret?sig=query-secret'
API_KEY = 'sk-classifier-secret'
SECRETS = ('telegram-secret', 'slack-secret', PASSWORD, 'hook-secret', 'query-secret', API_KEY)
SECRET_LINES = {'notify_telegram_token': TELEGRAM, 'notify_slack_token': SLACK,
                'notify_smtp_password': PASSWORD, 'notify_webhook_urls': HOOK}
OTHER_LINES = {'notify_channels': 'telegram', 'notify_telegram_chat': '12345',
               'notify_slack_channel': 'general', 'notify_smtp_host': 'mail.example.test',
               'notify_smtp_port': '587', 'notify_smtp_username': 'bot',
               'notify_smtp_starttls': 'true', 'notify_email_from': 'a@example.test',
               'notify_email_to': 'b@example.test', 'notify_custom_script': 'send.sh',
               'notify_on_error': 'true', 'notify_on_complete': 'true',
               'notify_timeout_ms': '10000'}
POSIX = os.name != 'nt'


def mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


class NotifyCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='ap-notify-')).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        home, self.repo = self.tmp / 'home', self.tmp / 'repo'
        home.mkdir()
        self.repo.mkdir()
        env = mock.patch.dict(os.environ, {
            'HOME': str(home), 'USERPROFILE': str(home),
            'AGROUTER_CONFIG_DIR': str(self.tmp / 'agrouter'),
            'RALPHEX_CONFIG_DIR': str(self.tmp / 'ralphex'),
            'AUTOPILOT_CONFIG': str(self.tmp / 'autopilot.config'),
            'AUTOPILOT_STATE_DIR': str(self.tmp / 'state'),
            'GIT_CEILING_DIRECTORIES': str(self.tmp)})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop('AGROUTER_CLASSIFIER_API_KEY', None)
        os.environ.pop(ini.LOCK_HELD_ENV, None)
        subprocess.run(['git', 'init', '-q'], cwd=self.repo, check=True)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.repo)
        self.local = self.repo / '.ralphex/config'
        self.glob = self.tmp / 'ralphex/config'

    def ap(self, *argv, stdin=None):
        """(exit code, raw output) of one driver command, in this process."""
        args = cli.build_parser().parse_args(list(argv))
        out, code = io.StringIO(), 0
        with contextlib.redirect_stdout(out), \
                mock.patch.object(sys, 'stdin', io.StringIO(stdin or '')):
            try:
                args.fn(args)
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue()

    def write(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode('utf-8'))
        return path

    def assert_no_secret(self, text):
        for secret in SECRETS:
            self.assertNotIn(secret, text)


class SecretKeys(unittest.TestCase):
    def test_every_notification_secret_is_a_secret_key(self):
        for key, value in SECRET_LINES.items():
            with self.subTest(key=key):
                self.assertEqual(ini.redact(key, value), '<set>')
                self.assertEqual(ini.redact(f'"{key}"', value), '<set>')

    def test_other_values_stay_readable(self):
        for key, value in dict(OTHER_LINES, bytes_per_token='2.5',
                               request_tokens='128000').items():
            with self.subTest(key=key):
                self.assertEqual(ini.redact(key, value), value)

    def test_an_api_key_argument_is_hidden_and_the_other_arguments_stay(self):
        for form in (f'--api-key={API_KEY}', f'--api-key {API_KEY}', f'--api-key="{API_KEY}"'):
            with self.subTest(form=form):
                shown = ini.redact('claude_args', f'exec claude {form} -- --verbose')
                self.assertNotIn(API_KEY, shown)
                self.assertTrue(shown.startswith('exec claude --api-key'))
                self.assertTrue(shown.endswith('<set> -- --verbose'))
        empty = 'agrouter --api-key= -p text'
        self.assertEqual(ini.redact('claude_args', empty), empty)


class ConfigSet(NotifyCase):
    def test_a_repository_file_gets_no_notify_key(self):
        for key, value in {**SECRET_LINES, **OTHER_LINES}.items():
            for given in (value, ''):
                with self.subTest(key=key, value=bool(given)):
                    code, out = self.ap('config-set', str(self.local), key, '--value', given)
                    self.assertEqual(code, 1)
                    self.assertIn(f'refusing to write {key} ', json.loads(out)['error'])
                    self.assert_no_secret(out)
                    self.assertFalse(self.local.exists())

    def test_another_spelling_of_the_key_is_refused_too(self):
        for key in ('"notify_channels"', ' NOTIFY_channels', f'notify_webhook_urls: {HOOK}',
                    '`notify_slack_token`'):
            with self.subTest(key=key):
                code, out = self.ap('config-set', str(self.local), key, '--value', 'x')
                self.assertEqual(code, 1)
                self.assert_no_secret(out)
                self.assertFalse(self.local.exists())

    def test_a_repository_file_gets_no_secret_argument(self):
        code, out = self.ap('config-set', str(self.local), 'claude_args', '--value',
                            f'exec claude --api-key={API_KEY} --')
        self.assertEqual(code, 1)
        self.assert_no_secret(out)
        self.assertFalse(self.local.exists())

    def test_the_global_file_takes_secrets_and_the_output_hides_them(self):
        for key, value in SECRET_LINES.items():
            with self.subTest(key=key):
                code, out = self.ap('config-set', str(self.glob), key, '--value', value)
                self.assertEqual((code, json.loads(out)['value']), (0, '<set>'))
                self.assert_no_secret(out)
                code, out = self.ap('config-set', str(self.glob), key, '--value-stdin',
                                    stdin=value + '\n')
                self.assertEqual(code, 0)
                self.assert_no_secret(out)
        self.assertEqual({k: v for _, k, v in ini.ini_active(self.glob.read_text())},
                         SECRET_LINES)

    def test_a_line_break_is_refused_in_the_key_section_and_value(self):
        before = 'plan_model = opus\n'
        self.write(self.glob, before)
        for brk in ('\n', '\r', '\x0b', '\x0c', '\x85', ' '):
            bad = f'{API_KEY}{brk}notify_channels = custom'
            for what, argv in (
                    ('key', [bad, '--value', 'x']),
                    ('section', ['plan_model', '--section', bad, '--value', 'x']),
                    ('value', ['plan_model', '--value', bad])):
                with self.subTest(what=what, brk=repr(brk)):
                    code, out = self.ap('config-set', str(self.glob), *argv)
                    self.assertEqual(code, 1)
                    self.assertIn(f'line break in the {what}', json.loads(out)['error'])
                    self.assert_no_secret(out)
                    self.assertEqual(self.glob.read_text(), before)

    def test_a_line_break_inside_a_stdin_value_is_refused(self):
        code, out = self.ap('config-set', str(self.glob), 'notify_slack_token', '--value-stdin',
                            stdin=f'{SLACK}\rnotify_channels = slack\n')
        self.assertEqual(code, 1)
        self.assert_no_secret(out)
        self.assertFalse(self.glob.exists())


class ConfigShow(NotifyCase):
    def test_no_secret_reaches_the_output(self):
        lines = [f'{k} = {v}' for k, v in {**SECRET_LINES, **OTHER_LINES}.items()]
        # ralphex also reads `name: value`; a `=` in the URL then splits the line elsewhere
        lines += [f'notify_webhook_urls: {HOOK}', f'claude_args = x --api-key={API_KEY}',
                  f'notify_webhook_urls = {HOOK}, \\', f'  {HOOK}']
        self.write(self.glob, '\n'.join(lines) + '\n')
        code, out = self.ap('config-show', str(self.glob))
        self.assertEqual(code, 0)
        self.assert_no_secret(out)
        self.assertIn('notify_telegram_chat = 12345', out)
        self.assertIn('claude_args = x --api-key=<set>', out)


class ConfigInitMerge(NotifyCase):
    def setUp(self):
        super().setUp()
        patch = mock.patch.object(templates, 'runner_template',
                                  return_value='# ralphex configuration\n# plan_model = opus\n')
        self.template = patch.start()
        self.addCleanup(patch.stop)
        self.backups = self.tmp / 'state/config-backups'

    def merge(self, dest):
        return self.ap('config-init', str(dest), '--tool', 'ralphex', '--merge')

    def test_a_repository_file_with_private_keys_is_refused_by_name(self):
        text = ('plan_model = opus\nnotify_channels =\nnotify_telegram_token = '
                f'{TELEGRAM}\nnotify_webhook_urls: {HOOK}\n[classifier.typesafe]\n'
                f'api_key = {API_KEY}\n')
        self.write(self.local, text)
        code, out = self.merge(self.local)
        self.assertEqual(code, 1)
        error = json.loads(out)['error']
        for name in ('notify_channels', 'notify_telegram_token', 'notify_webhook_urls',
                     '[classifier.typesafe] api_key'):
            self.assertIn(name, error)
        self.assertNotIn('plan_model', error)
        self.assert_no_secret(out)
        self.assertEqual(self.local.read_text(), text)
        self.assertFalse(self.backups.exists())
        self.template.assert_not_called()

    def test_an_empty_secret_does_not_stop_the_merge(self):
        self.write(self.local, 'plan_model = opus\napi_key =\n')
        code, out = self.merge(self.local)
        self.assertEqual((code, json.loads(out)['merged']), (0, ['plan_model', 'api_key']))

    def test_a_global_file_keeps_its_secrets_and_the_output_hides_them(self):
        self.write(self.glob, f'notify_webhook_urls = {HOOK}\n')
        code, out = self.merge(self.glob)
        self.assertEqual((code, json.loads(out)['merged']), (0, ['notify_webhook_urls']))
        self.assert_no_secret(out)
        self.assertIn(('notify_webhook_urls', HOOK),
                      [(k, v) for _, k, v in ini.ini_active(self.glob.read_text())])

    def test_the_backup_is_private(self):
        text = f'notify_slack_token = {SLACK}\n'
        self.write(self.glob, text)
        os.chmod(self.glob, 0o644)
        code, out = self.merge(self.glob)
        self.assertEqual(code, 0)
        backup = Path(json.loads(out)['backup'])
        self.assertEqual(backup.parent, self.backups)
        self.assertEqual(backup.read_text(), text)
        if POSIX:
            self.assertEqual((mode(backup), mode(self.backups)), (0o600, 0o700))

    @unittest.skipUnless(POSIX, 'Windows has no POSIX modes')
    def test_an_older_backup_folder_becomes_private(self):
        self.backups.mkdir(parents=True)
        os.chmod(self.backups, 0o755)
        self.write(self.local, 'plan_model = opus\n')
        code, out = self.merge(self.local)
        self.assertEqual(code, 0)
        self.assertEqual((mode(Path(json.loads(out)['backup'])), mode(self.backups)),
                         (0o600, 0o700))


class Reports(NotifyCase):
    """config-summary, doctor and set-docs with secrets in the user configs."""

    def setUp(self):
        super().setUp()
        self.claude_args = (f'exec claude --api-key={API_KEY} -- --verbose '
                            '--output-format stream-json')
        notify = ''.join(f'{k} = {v}\n' for k, v in SECRET_LINES.items())
        self.write(self.glob, f'claude_command = agrouter\nclaude_args = {self.claude_args}\n'
                              + notify)
        self.write(self.tmp / 'agrouter/config', f'[classifier.typesafe]\napi_key = {API_KEY}\n')
        reviews = {'execution': {'usable': True},
                   'code_review': {'tool': 'none', 'usable': False}}
        self.patch(doctor, 'review_capability', return_value=reviews)

    def patch(self, target, name, **kwargs):
        patch = mock.patch.object(target, name, **kwargs)
        patch.start()
        self.addCleanup(patch.stop)

    def test_config_summary_holds_no_secret(self):
        code, out = self.ap('config-summary')
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out)['classifier']['key_set'])
        self.assert_no_secret(out)

    def test_doctor_holds_no_secret(self):
        self.patch(doctor, 'find_cli', return_value=None)
        self.patch(doctor, 'tool_info', return_value={'path': None, 'version': None})
        self.patch(doctor, 'list_sessions', return_value=[])
        for flags in ([], ['--json']):
            with self.subTest(flags=flags):
                args = argparse.Namespace(latest=False, updates=False, skip_updates=False,
                                          json=bool(flags))
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    doctor.cmd_doctor(args)
                self.assert_no_secret(out.getvalue())
                self.assertIn('--api-key=<set>', out.getvalue())

    def test_the_codex_command_error_holds_no_secret(self):
        command = f'agrouter exec codex --api-key={API_KEY}'
        problem = capabilities.codex_command_problem(str(self.repo), {'codex_command': command})
        self.assertIn('--api-key=<set>', problem)
        self.assert_no_secret(problem)

    def test_set_docs_copies_no_secret_into_the_repository(self):
        self.write(self.repo / 'AGENTS.md', 'x\n')
        code, out = self.ap('set-docs', '--docs', 'AGENTS.md')
        self.assertEqual(code, 1)
        self.assertIn('--api-key', json.loads(out)['error'])
        self.assert_no_secret(out)
        self.assertFalse(self.local.exists())


if __name__ == '__main__':
    unittest.main()
