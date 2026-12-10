"""Story 20: notification settings, their secrets and `AP notifications`.

Every test uses temporary home, config and state folders. No test reads a real config or sends a
message: the senders are patched and a socket cannot connect. The only programs that start are
Git and scripts that a test writes. The template is a copy of the ralphex v1.7.0-windows.5
defaults.
"""
import argparse
import base64
import contextlib
import http.server
import io
import json
import os
from pathlib import Path
import shutil
import smtplib
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
import urllib.error
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)
from autopilot_driver import (capabilities, cli, common, configchanges, doctor,  # noqa: E402
                              findcli, ini, notify, setupcli, templates, userconfig, wake)

TEMPLATE = (ROOT / 'tests/fixtures/ralphex-template.config').read_text(encoding='utf-8')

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
FILLED = {
    'telegram': {'notify_telegram_token': TELEGRAM, 'notify_telegram_chat': '12345'},
    'slack': {'notify_slack_token': SLACK, 'notify_slack_channel': 'general'},
    'email': {'notify_smtp_host': 'mail.example.test', 'notify_email_from': 'a@example.test',
              'notify_email_to': 'b@example.test', 'notify_smtp_password': PASSWORD},
    'webhook': {'notify_webhook_urls': HOOK},
    'custom': {'notify_custom_script': 'send.sh'},
}
PREPARED = {
    'telegram': ('notify_telegram_token', 'notify_telegram_chat'),
    'slack': ('notify_slack_token', 'notify_slack_channel'),
    'email': ('notify_smtp_host', 'notify_email_from', 'notify_email_to',
              'notify_smtp_username', 'notify_smtp_password'),
    'webhook': ('notify_webhook_urls',),
    'custom': ('notify_custom_script',),
}


def lines_of(channel, drop=()):
    return ''.join(f'{k} = {v}\n' for k, v in FILLED[channel].items() if k not in drop)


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

    def test_design_model_in_the_user_config_follows_plan_model(self):
        self.write(self.glob, TEMPLATE)
        lines = TEMPLATE.splitlines()
        self.assertIn('# design_model =', lines)
        self.assertNotIn('design_model', [k for _, k, _ in ini.ini_active(TEMPLATE)])
        spot = lines.index('# design_model =')
        for value in (':', 'opus:high'):
            with self.subTest(value=value):
                self.write(self.glob, TEMPLATE)         # each value starts from the template
                code, out = self.ap('config-set', str(self.glob), 'design_model',
                                    '--value', value)
                self.assertEqual((code, json.loads(out)['ok']), (0, True), out)
                text = self.glob.read_text(encoding='utf-8').splitlines()
                self.assertEqual(len(text), len(lines))      # the same line, in place
                self.assertEqual(text[spot], f'design_model = {value}')
                self.assertEqual(text[:spot] + text[spot + 1:], lines[:spot] + lines[spot + 1:])
                self.assertEqual([v for _, k, v in ini.ini_active(
                    self.glob.read_text(encoding='utf-8')) if k == 'design_model'], [value])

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
        login = {'usable': True, 'reason': None}
        reviews = {'execution': {'usable': True}, 'claude': login, 'codex': login,
                   'codex_executor': login,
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
        self.patch(configchanges, 'installed', return_value=None)  # no tool of this computer
        for flags in ([], ['--json']):
            with self.subTest(flags=flags):
                args = argparse.Namespace(latest=False, updates=False, skip_updates=False,
                                          setup=False, repo_tools=None, json=bool(flags))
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


class Notifications(NotifyCase):
    """`AP notifications`: the status, --prepare, --on and --off."""

    def setUp(self):
        super().setUp()
        self.template = self.patch(templates, 'runner_template', return_value=TEMPLATE)
        self.find_cli = self.patch(findcli, 'find_cli', return_value='ralphex.windows')

    def patch(self, target, name, **kwargs):
        patch = mock.patch.object(target, name, **kwargs)
        self.addCleanup(patch.stop)
        return patch.start()

    def run_ap(self, *argv):
        """(exit code, JSON output) of `AP notifications`; no output holds a secret."""
        code, out = self.ap('notifications', *argv)
        self.assert_no_secret(out)
        return code, json.loads(out)

    def active(self, path=None):
        return {(sec, k): v for _, _, sec, k, v in
                ini.ralphex_items((path or self.glob).read_text(encoding='utf-8')) if k}

    def top(self, path=None):
        return {key: value for (_, key), value in self.active(path).items()}

    def test_the_template_fixture_is_a_ralphex_template(self):
        self.write(self.glob, TEMPLATE)
        self.assertEqual(templates.config_state(self.glob, 'ralphex'), 'full')
        self.assertIn('# notify_channels =', TEMPLATE)

    def test_the_status_with_no_file_reads_only(self):
        code, out = self.run_ap()
        self.assertEqual(code, 0)
        self.assertEqual((out['path'], out['exists'], out['changed']),
                         (str(self.glob), False, False))
        self.assertEqual((out['on'], out['unknown'], out['repo_overrides']), ([], [], []))
        self.assertEqual(out['channels']['telegram'],
                         {'on': False, 'missing': list(FILLED['telegram'])})
        self.assertEqual(sorted(out['channels']), sorted(FILLED))
        self.assertFalse(self.glob.parent.exists())
        self.template.assert_not_called()

    def test_prepare_makes_a_new_file_from_the_template(self):
        for channel, keys in PREPARED.items():
            with self.subTest(channel=channel):
                shutil.rmtree(self.glob.parent, ignore_errors=True)
                code, out = self.run_ap('--prepare', channel)
                self.assertEqual((code, out['changed'], out['path']),
                                 (0, True, str(self.glob)))
                self.assertEqual(self.active(), {(None, key): '' for key in keys})
                text = self.glob.read_text(encoding='utf-8').splitlines()
                self.assertEqual(len(text), len(TEMPLATE.splitlines()))  # in place
                for key in keys:
                    self.assertEqual(text[out['lines'][key] - 1], f'{key} =')
                self.assertEqual(out['editor'], userconfig.editor_command(
                    self.glob, out['lines'][keys[0]]))
                self.assertEqual(out['channels'][channel]['on'], False)
                if POSIX:
                    self.assertEqual((mode(self.glob), mode(self.glob.parent)), (0o600, 0o700))

    def test_prepare_leaves_the_smtp_port_and_starttls_commented(self):
        self.run_ap('--prepare', 'email')
        text = self.glob.read_text(encoding='utf-8')
        self.assertIn('\n# notify_smtp_port = 587\n', text)
        self.assertIn('\n# notify_smtp_starttls = false\n', text)

    def test_prepare_activates_the_lines_of_an_untouched_template_in_place(self):
        self.write(self.glob, templates.comment_out_values(TEMPLATE))
        code, _ = self.run_ap('--prepare', 'slack')
        self.assertEqual(code, 0)
        self.assertEqual(len(self.glob.read_text(encoding='utf-8').splitlines()), len(TEMPLATE.splitlines()))
        self.template.assert_not_called()

    def test_a_file_with_active_content_keeps_every_line(self):
        before = '# mine\r\nplan_model = opus\r\n\r\n# last\r\n'
        for channel, keys in PREPARED.items():
            with self.subTest(channel=channel):
                self.write(self.glob, before)
                if POSIX:
                    os.chmod(self.glob, 0o644)
                code, out = self.run_ap('--prepare', channel)
                self.assertEqual((code, out['changed']), (0, True))
                text = self.glob.read_bytes().decode()
                added = ''.join(f'{key} =\r\n' for key in keys)
                self.assertEqual(text, before.replace('opus\r\n', 'opus\r\n' + added))
                if POSIX:
                    self.assertEqual(mode(self.glob), 0o600)
        self.template.assert_not_called()

    def test_prepare_keeps_a_value_in_each_form_that_ralphex_reads(self):
        for text in (f'notify_slack_token: {SLACK}\nnotify_slack_channel = general\n',
                     f'notify_slack_token={SLACK}\n[DEFAULT]\nnotify_slack_channel: general\n'):
            with self.subTest(text=text.count(':')):
                self.write(self.glob, text)
                code, out = self.run_ap('--prepare', 'slack')
                self.assertEqual((code, out['changed']), (0, False))
                self.assertEqual(self.glob.read_text(encoding='utf-8'), text)
                self.assertEqual(out['channels']['slack']['missing'], [])

    def test_prepare_opens_the_editor_at_the_first_missing_value(self):
        self.write(self.glob, f'notify_telegram_token = {TELEGRAM}\n')
        code, out = self.run_ap('--prepare', 'telegram')
        self.assertEqual(out['lines'], {'notify_telegram_token': 1, 'notify_telegram_chat': 2})
        self.assertEqual(out['editor'], userconfig.editor_command(self.glob, 2))

    def test_the_default_global_path(self):
        os.environ.pop('RALPHEX_CONFIG_DIR')
        code, out = self.run_ap('--prepare', 'custom')
        path = Path(os.environ['HOME']) / '.config/ralphex/config'
        self.assertEqual((code, out['path']), (0, str(path)))
        self.assertTrue(path.is_file())
        self.assertFalse(self.glob.exists())

    def test_on_and_off_for_each_channel(self):
        for channel in FILLED:
            with self.subTest(channel=channel):
                before = lines_of(channel) + 'plan_model = opus\n'
                self.write(self.glob, before)
                code, out = self.run_ap('--on', channel)
                self.assertEqual((code, out['changed'], out['on']), (0, True, [channel]))
                self.assertEqual(out['channels'][channel], {'on': True, 'missing': []})
                self.assertEqual(self.glob.read_text(encoding='utf-8'),
                                 before + f'notify_channels = {channel}\n')
                code, out = self.run_ap('--on', channel)
                self.assertEqual((code, out['changed']), (0, False))
                code, out = self.run_ap('--off', channel)
                self.assertEqual((code, out['changed'], out['on']), (0, True, []))
                self.assertEqual(self.glob.read_text(encoding='utf-8'), before + 'notify_channels =\n')
                code, out = self.run_ap('--off', channel)
                self.assertEqual((code, out['changed']), (0, False))

    def test_on_and_off_keep_the_other_channels(self):
        self.write(self.glob, lines_of('slack') + lines_of('custom')
                   + 'notify_channels: "Slack"\n')
        code, out = self.run_ap('--on', 'custom')
        self.assertEqual((code, out['on']), (0, ['slack', 'custom']))
        self.assertEqual(self.top()['notify_channels'], 'Slack, custom')
        code, out = self.run_ap('--off', 'slack')
        self.assertEqual((code, out['on']), (0, ['custom']))
        self.assertEqual(self.top(), {**FILLED['slack'], **FILLED['custom'],
                                      'notify_channels': 'custom'})

    def test_on_refuses_missing_values_by_name(self):
        for channel in FILLED:
            for key in notify.CHANNELS[channel]:
                for text in (lines_of(channel, drop=[key]),
                             lines_of(channel, drop=[key]) + f'{key} =\n'):
                    with self.subTest(channel=channel, key=key, empty=f'{key} =' in text):
                        self.write(self.glob, text)
                        code, out = self.run_ap('--on', channel)
                        self.assertEqual((code, out['ok'], out['error'], out['missing']),
                                         (1, False, 'missing_values', [key]))
                        self.assertEqual(self.glob.read_text(encoding='utf-8'), text)

    def test_a_list_with_no_entry_is_a_missing_value(self):
        self.write(self.glob, 'notify_webhook_urls = , ,\n')
        code, out = self.run_ap('--on', 'webhook')
        self.assertEqual((code, out['missing']), (1, ['notify_webhook_urls']))

    def test_on_and_off_with_no_file_write_nothing(self):
        code, out = self.run_ap('--on', 'telegram')
        self.assertEqual((code, out['missing']), (1, list(FILLED['telegram'])))
        code, out = self.run_ap('--off', 'telegram')
        self.assertEqual((code, out['changed'], out['exists']), (0, False, False))
        self.assertFalse(self.glob.exists())

    def test_telegram_values_go_only_to_the_global_file(self):
        local = 'plan_model = sonnet\n'
        self.write(self.local, local)
        self.assertEqual(self.run_ap('--prepare', 'telegram')[0], 0)
        for key, value in FILLED['telegram'].items():
            self.ap('config-set', str(self.glob), key, '--value-stdin', stdin=value + '\n')
        code, out = self.run_ap('--on', 'telegram')
        self.assertEqual((code, out['on']), (0, ['telegram']))
        self.assertEqual(self.top(), {**FILLED['telegram'], 'notify_channels': 'telegram'})
        self.assertEqual(self.local.read_text(encoding='utf-8'), local)
        self.assertEqual(sorted(p.name for p in self.local.parent.iterdir()), ['config'])

    def test_the_repository_overrides_are_named(self):
        self.write(self.glob, ''.join(map(lines_of, FILLED))
                   + 'notify_channels = telegram, slack\n')
        # an empty line replaces only a list value
        self.write(self.local, 'notify_channels = email, webhook\nnotify_slack_token =\n'
                               f'notify_webhook_urls =\nnotify_telegram_token: {TELEGRAM}\n'
                               'plan_model = opus\n')
        code, out = self.run_ap()
        self.assertEqual(code, 0)
        self.assertEqual(out['on'], ['email', 'webhook'])
        self.assertEqual(out['repo_path'], str(self.local))
        self.assertEqual(out['repo_overrides'],
                         ['notify_channels', 'notify_telegram_token', 'notify_webhook_urls'])
        self.assertEqual(out['channels']['webhook'],
                         {'on': True, 'missing': ['notify_webhook_urls']})
        self.assertEqual(out['channels']['slack'], {'on': False, 'missing': []})
        code, out = self.run_ap('--on', 'webhook')
        self.assertEqual((code, out['missing']), (1, ['notify_webhook_urls']))

    def test_on_needs_the_values_in_the_global_file(self):
        self.write(self.local, lines_of('custom'))
        code, out = self.run_ap('--on', 'custom')
        self.assertEqual((code, out['missing']), (1, ['notify_custom_script']))
        self.assertFalse(self.glob.exists())

    def test_an_unknown_channel_is_named_but_other_text_is_not(self):
        self.write(self.glob, f'notify_channels = pager, {HOOK}, {TELEGRAM}, custom\n')
        code, out = self.run_ap()
        self.assertEqual((code, out['on']), (0, ['custom']))
        self.assertEqual(out['unknown'], ['pager', '<not a name>', '<not a name>'])

    def test_no_output_holds_a_secret(self):
        self.write(self.glob, ''.join(map(lines_of, FILLED)))
        self.write(self.local, lines_of('webhook') + lines_of('telegram'))
        for argv in ([], ['--prepare', 'email'], ['--prepare', 'webhook'], ['--on', 'telegram'],
                     ['--on', 'webhook'], ['--off', 'telegram']):
            with self.subTest(argv=argv):
                self.assertEqual(self.run_ap(*argv)[0], 0)

    def test_a_file_that_cannot_be_read_gives_no_value(self):
        self.write(self.glob, '')
        self.glob.write_bytes(f'notify_slack_token = {SLACK}\n'.encode() + b'\xff\n')
        code, out = self.run_ap()
        self.assertEqual(code, 1)
        self.assertIn(str(self.glob), out['error'])

    def test_a_global_file_in_a_repository_is_not_written(self):
        os.environ['RALPHEX_CONFIG_DIR'] = str(self.repo / 'cfg')
        glob = self.write(self.repo / 'cfg/config', lines_of('custom'))
        for action in ('--prepare', '--on', '--off'):
            with self.subTest(action=action):
                code, out = self.run_ap(action, 'custom')
                self.assertEqual(code, 1)
                self.assertIn('edit the file by hand', out['error'])
                self.assertEqual(glob.read_text(encoding='utf-8'), lines_of('custom'))
        self.assertEqual(self.run_ap()[0], 0)

    def test_a_new_file_needs_ralphex(self):
        self.find_cli.return_value = None
        for text in (None, ''):
            with self.subTest(text=text):
                if text is not None:
                    self.write(self.glob, text)
                code, out = self.run_ap('--prepare', 'slack')
                self.assertEqual((code, out['error'], out['path']),
                                 (1, 'ralphex_missing', str(self.glob)))
                self.assertIn('install.md', out['fix'])
        self.assertEqual(self.glob.read_text(encoding='utf-8'), '')
        self.template.assert_not_called()
        self.assertEqual(self.run_ap()[0], 0)

    def test_one_action_at_a_time(self):
        with contextlib.redirect_stderr(io.StringIO()):
            for argv in (['--on', 'slack', '--off', 'slack'], ['--on', 'pager']):
                with self.subTest(argv=argv), self.assertRaises(SystemExit):
                    cli.build_parser().parse_args(['notifications', *argv])


class Answer(io.BytesIO):
    """A 2xx answer of urllib."""


def ok(**fields):
    return Answer(json.dumps({'ok': True, **fields}).encode())


def refusal(code, text, url='https://example.test/'):
    return urllib.error.HTTPError(url, code, 'refused', {}, io.BytesIO(text.encode()))


def encoded(secret):
    raw = secret.encode()
    return (urllib.parse.quote(secret, safe=''), base64.b64encode(raw).decode().rstrip('='))


class SendCase(NotifyCase):
    """`AP notifications --test` with patched senders; a connect of a socket fails the test."""

    def setUp(self):
        super().setUp()
        self.answers = []
        self.requests = []
        self.open_url = self.patch(notify, 'open_url', side_effect=self.answer)
        self.smtp = self.patch(notify.smtplib, 'SMTP')
        self.smtp.return_value.send_message.return_value = {}
        self.popen = self.patch(notify.subprocess, 'Popen', wraps=subprocess.Popen)
        self.connect = self.patch(socket.socket, 'connect',
                                  side_effect=AssertionError('a network call'))

    def patch(self, target, name, **kwargs):
        patch = mock.patch.object(target, name, **kwargs)
        self.addCleanup(patch.stop)
        return patch.start()

    def answer(self, request, timeout):
        self.requests.append((request, timeout))
        result = self.answers.pop(0) if self.answers else ok()
        if isinstance(result, BaseException):
            raise result
        return result

    def send(self, channel, extra='', drop=()):
        """(exit code, JSON output) of one test on channel; no output holds a secret."""
        self.write(self.glob, lines_of(channel, drop) + extra)
        return self.run_test(channel)

    def run_test(self, channel):
        # git_root is a subprocess too, so the Popen of the script is the only one counted
        with mock.patch.object(common, 'git_root', return_value=str(self.repo)):
            code, out = self.ap('notifications', '--test', channel)
        self.assert_no_secret(out)
        for secret in SECRETS:
            for form in encoded(secret):
                self.assertNotIn(form, out)
        return code, json.loads(out)

    def assert_nothing_sent(self):
        self.open_url.assert_not_called()
        self.smtp.assert_not_called()
        self.popen.assert_not_called()
        self.connect.assert_not_called()

    def failed(self, channel, extra=''):
        """The reason of a send that fails."""
        code, out = self.send(channel, extra)
        self.assertEqual((code, out['ok'], out['error'], out['channel']),
                         (1, False, 'send_failed', channel))
        self.assertNotIn('://', out['detail'])
        return out['detail']


class SendRules(SendCase):
    def test_a_missing_value_sends_nothing(self):
        for channel in FILLED:
            for key in notify.CHANNELS[channel]:
                with self.subTest(channel=channel, key=key):
                    code, out = self.send(channel, drop=[key])
                    self.assertEqual((code, out['error'], out['missing']),
                                     (1, 'missing_values', [key]))
        self.assert_nothing_sent()

    def test_only_the_global_file_gives_the_values(self):
        for channel in FILLED:
            self.write(self.local, lines_of(channel))
            with self.subTest(channel=channel):
                code, out = self.run_test(channel)
                self.assertEqual((code, out['missing']), (1, list(notify.CHANNELS[channel])))
        self.assert_nothing_sent()
        self.write(self.local, 'notify_telegram_token = 1:other\nnotify_telegram_chat = 999\n')
        code, out = self.send('telegram')
        self.assertEqual((code, out['sent']), (0, 'telegram'))
        request = self.requests[0][0]
        self.assertIn(TELEGRAM, request.full_url)
        self.assertEqual(json.loads(request.data)['chat_id'], '12345')

    def test_a_value_that_ralphex_cannot_parse_sends_nothing(self):
        for channel, key, value in (('slack', 'notify_timeout_ms', 'soon'),
                                    ('slack', 'notify_timeout_ms', ''),
                                    ('slack', 'notify_timeout_ms', '-1'),
                                    ('email', 'notify_smtp_port', ''),
                                    ('email', 'notify_smtp_starttls', 'maybe')):
            with self.subTest(key=key, value=value):
                code, out = self.send(channel, f'{key} = {value}\n')
                self.assertEqual((code, out['error'], out['keys']), (1, 'bad_values', [key]))
        self.assert_nothing_sent()

    def test_the_timeout_comes_from_the_config(self):
        for line, seconds in (('', 10), ('notify_timeout_ms = 0\n', 10),
                              ('notify_timeout_ms = 3000\n', 3),
                              ('notify_timeout_ms = 999999999999\n', 600)):
            with self.subTest(line=line):
                self.requests.clear()
                self.assertEqual(self.send('telegram', line)[0], 0)
                self.assertAlmostEqual(self.requests[0][1], seconds, delta=1)

    def test_the_test_writes_no_file(self):
        code, out = self.send('telegram')
        self.assertEqual((code, out['ok'], out['changed'], out['on']), (0, True, False, []))
        self.assertEqual(self.glob.read_text(encoding='utf-8'), lines_of('telegram'))
        self.connect.assert_not_called()

    def test_no_redirect_is_followed(self):
        self.assertIsNone(notify.NoRedirect().redirect_request(
            None, None, 302, 'Found', {}, 'https://elsewhere.test/'))

    def test_an_unexpected_error_gives_only_its_type(self):
        self.answers = [RuntimeError(f'{TELEGRAM} {HOOK}')]
        self.assertEqual(self.failed('telegram'), 'RuntimeError')
        self.answers = [ValueError(f'Invalid header value {SLACK[:9]}')]
        self.assertEqual(self.failed('telegram'), notify.NOT_VALID)

    def test_one_action_at_a_time(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            cli.build_parser().parse_args(['notifications', '--on', 'slack', '--test', 'slack'])


class Redirects(unittest.TestCase):
    """The real opener, against a server of this process on the local address."""

    def test_the_request_does_not_follow_a_redirect(self):
        seen = []

        class Moved(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(self.path)
                self.send_response(302)
                self.send_header('Location', '/elsewhere')
                self.end_headers()

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(('127.0.0.1', 0), Moved)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        request = urllib.request.Request(f'http://127.0.0.1:{server.server_port}/first',
                                         headers={'Authorization': 'Bearer not-a-token'})
        with mock.patch.dict(os.environ, {'no_proxy': '*', 'NO_PROXY': '*'}), \
                self.assertRaises(urllib.error.HTTPError) as caught:
            notify.open_url(request, 5)
        caught.exception.close()
        self.assertEqual((caught.exception.code, seen), (302, ['/first']))


class SendTelegram(SendCase):
    def test_success(self):
        code, out = self.send('telegram')
        self.assertEqual((code, out['sent'], len(self.requests)), (0, 'telegram', 1))
        request = self.requests[0][0]
        self.assertEqual(request.full_url,
                         f'https://api.telegram.org/bot{TELEGRAM}/sendMessage')
        body = json.loads(request.data)
        self.assertEqual(body['chat_id'], '12345')
        self.assertIn('autopilot test message', body['text'])

    def test_a_chat_name_gets_the_at_of_ralphex(self):
        self.write(self.glob, f'notify_telegram_token = {TELEGRAM}\nnotify_telegram_chat = news\n')
        self.assertEqual(self.run_test('telegram')[0], 0)
        self.assertEqual(json.loads(self.requests[0][0].data)['chat_id'], '@news')
        self.write(self.glob, f'notify_telegram_token = {TELEGRAM}\nnotify_telegram_chat = @news\n')
        self.answers = [refusal(400, '{"ok":false,"description":"chat not found"}')]
        code, out = self.run_test('telegram')
        self.assertEqual(code, 1)
        self.assertIn('chat not found', out['detail'])
        self.assertIn('with no @', out['detail'])
        self.assertEqual(json.loads(self.requests[1][0].data)['chat_id'], '@@news')

    def test_an_error_holds_no_token(self):
        url = f'https://api.telegram.org/bot{TELEGRAM}/sendMessage'
        part = TELEGRAM.partition(':')[2]
        for error in (refusal(401, f'{{"description":"Unauthorized {url}"}}', url),
                      refusal(404, ' '.join([TELEGRAM, part, *encoded(TELEGRAM),
                                             url.replace('/', '\\/')])),
                      urllib.error.URLError(f'cannot open {url}'),
                      OSError(f'reset while sending to /bot{TELEGRAM.lower()}/'),
                      Answer(f'{{"ok":false,"description":"bad {TELEGRAM}"}}'.encode())):
            with self.subTest(error=type(error).__name__):
                self.answers = [error]
                detail = self.failed('telegram')
                self.assertNotIn(part.lower(), detail.lower())

    def test_a_long_error_is_cut_after_the_secrets_are_removed(self):
        for start in range(notify.PART_LIMIT - 40, notify.PART_LIMIT, 7):
            with self.subTest(start=start):
                self.answers = [refusal(500, 'x' * start + ' ' + TELEGRAM)]
                detail = self.failed('telegram')
                self.assertNotIn('110201543', detail)
                self.assertLessEqual(len(detail), notify.PART_LIMIT)

    def test_an_answer_that_is_not_json_is_a_failure(self):
        for answer in (b'<html>', b'[]'):
            with self.subTest(answer=answer):
                self.answers = [Answer(answer)]
                self.assertIn('not the JSON', self.failed('telegram'))


class SendSlack(SendCase):
    ID = f'notify_slack_token = {SLACK}\nnotify_slack_channel = C0123\n'

    def test_a_channel_id_takes_one_request(self):
        self.write(self.glob, self.ID)
        code, out = self.run_test('slack')
        self.assertEqual((code, out['sent'], len(self.requests)), (0, 'slack', 1))
        request = self.requests[0][0]
        self.assertEqual(request.full_url, 'https://slack.com/api/chat.postMessage')
        self.assertEqual(request.get_header('Authorization'), f'Bearer {SLACK}')
        self.assertEqual(json.loads(request.data)['channel'], 'C0123')

    def test_a_channel_name_is_looked_up_as_ralphex_does(self):
        self.answers = [ok(channels=[{'name': 'random', 'id': 'C1'}],
                           response_metadata={'next_cursor': 'n=1'}),
                        ok(channels=[{'name': 'general', 'id': 'C2'}]), ok()]
        self.assertEqual(self.send('slack')[0], 0)
        self.assertEqual([r.full_url.rpartition('/')[2] for r, _ in self.requests],
                         ['conversations.list', 'conversations.list?cursor=n%3D1',
                          'chat.postMessage'])
        self.assertEqual(json.loads(self.requests[2][0].data)['channel'], 'C2')

    def test_a_name_with_no_channel_is_a_failure(self):
        self.answers = [ok(channels=[])]
        self.assertIn('no public channel with the name general', self.failed('slack'))
        self.assertEqual(len(self.requests), 1)

    def test_a_channel_list_stops_at_the_time_limit(self):
        with self.assertRaises(notify.SendError) as caught:
            notify.slack_channel_id('general', {}, time.monotonic() - 1)
        self.assertIn('did not end in time', str(caught.exception))
        self.open_url.assert_not_called()

    def test_ok_false_is_a_failure(self):
        self.write(self.glob, self.ID)
        self.answers = [Answer(f'{{"ok":false,"error":"invalid_auth {SLACK}"}}'.encode())]
        code, out = self.run_test('slack')
        self.assertEqual((code, out['error']), (1, 'send_failed'))
        self.assertIn('invalid_auth', out['detail'])


class SendWebhook(SendCase):
    TWO = ('notify_webhook_urls = https://one.example.test/hook-secret, '
           'http://two.example.test/b?sig=query-secret\n')

    def test_each_url_gets_one_post(self):
        self.write(self.glob, self.TWO)
        code, out = self.run_test('webhook')
        self.assertEqual((code, out['sent']), (0, 'webhook'))
        self.assertEqual([r.full_url for r, _ in self.requests],
                         ['https://one.example.test/hook-secret',
                          'http://two.example.test/b?sig=query-secret'])
        for request, _ in self.requests:
            self.assertEqual(request.get_method(), 'POST')
            self.assertIn(b'autopilot test message', request.data)
            self.assertEqual(request.get_header('Content-type'), 'text/plain; charset=utf-8')

    def test_one_failure_does_not_stop_the_other_url(self):
        self.write(self.glob, self.TWO)
        self.answers = [refusal(404, 'no route /hook-secret for sig=query-secret')]
        code, out = self.run_test('webhook')
        self.assertEqual((code, out['error'], len(self.requests)), (1, 'send_failed', 2))
        self.assertIn('URL 1 of 2: HTTP 404', out['detail'])
        self.assertNotIn('URL 2', out['detail'])

    def test_only_http_and_https_are_sent(self):
        for url in ('file:///etc/hook-secret', 'ftp://h.example.test/hook-secret',
                    'hooks.example.test/hook-secret', 'https:///hook-secret'):
            with self.subTest(url=url):
                self.write(self.glob, f'notify_webhook_urls = {url}\n')
                code, out = self.run_test('webhook')
                self.assertEqual((code, out['detail']),
                                 (1, 'URL 1 of 1: not an http or https address'))
        self.assert_nothing_sent()

    def test_a_login_in_the_address_goes_in_the_header(self):
        self.write(self.glob, 'notify_webhook_urls = https://bot:pass%40secret@h.example.test/x\n')
        self.answers = [refusal(403, 'pass@secret ' + base64.b64encode(
            b'bot:pass@secret').decode() + ' pass%40secret')]
        code, out = self.run_test('webhook')
        self.assertEqual((code, out['detail']),
                         (1, 'URL 1 of 1: HTTP 403: [hidden] [hidden] [hidden]'))
        request = self.requests[0][0]
        self.assertEqual(request.full_url, 'https://h.example.test/x')
        self.assertEqual(request.get_header('Authorization'),
                         'Basic ' + base64.b64encode(b'bot:pass@secret').decode())


class SendEmail(SendCase):
    TLS = 'notify_smtp_username = bot\nnotify_smtp_port = 587\nnotify_smtp_starttls = yes\n'

    def test_success_with_starttls_and_a_login(self):
        code, out = self.send('email', self.TLS)
        self.assertEqual((code, out['sent']), (0, 'email'))
        self.assertEqual(self.smtp.call_args[0], ('mail.example.test', 587))
        server = self.smtp.return_value
        self.assertEqual([c[0] for c in server.method_calls],
                         ['starttls', 'login', 'send_message', 'quit', 'close'])
        server.login.assert_called_once_with('bot', PASSWORD)
        sent = server.send_message.call_args[0][0]
        self.assertEqual((sent['From'], sent['To'], sent['Subject']),
                         ('a@example.test', 'b@example.test', 'ralphex notification'))

    def test_the_port_of_a_run_and_no_login_without_a_user(self):
        code, _ = self.send('email')  # a password and no username: ralphex does not log in
        self.assertEqual((code, self.smtp.call_args[0]), (0, ('mail.example.test', 25)))
        self.smtp.return_value.starttls.assert_not_called()
        self.smtp.return_value.login.assert_not_called()

    def test_no_login_without_tls_to_another_host(self):
        for tls in ('', 'notify_smtp_starttls = false\n'):
            with self.subTest(tls=tls):
                detail = self.failed('email', 'notify_smtp_username = bot\n' + tls)
                self.assertIn('no login without TLS', detail)
        self.smtp.assert_not_called()

    def test_a_login_without_tls_to_localhost(self):
        for host in notify.LOCAL_HOSTS:
            with self.subTest(host=host):
                code, _ = self.send('email', f'notify_smtp_host = {host}\n'
                                             'notify_smtp_username = bot\n')
                self.assertEqual((code, self.smtp.call_args[0][0]), (0, host))
        self.smtp.return_value.login.assert_called_with('bot', PASSWORD)

    def test_an_error_names_the_settings_and_no_password(self):
        echo = base64.b64encode(f'\0bot\0{PASSWORD}'.encode())
        self.smtp.return_value.login.side_effect = smtplib.SMTPAuthenticationError(
            535, b'refused ' + echo + b' ' + PASSWORD.encode())
        detail = self.failed('email', self.TLS)
        self.assertIn('mail.example.test port 587, STARTTLS on', detail)
        self.assertIn('535', detail)
        self.assertNotIn(echo.decode().rstrip('='), detail)
        self.smtp.return_value.send_message.assert_not_called()
        self.smtp.return_value.close.assert_called_once_with()

    def test_an_unreachable_server_and_a_refused_recipient(self):
        self.smtp.side_effect = ConnectionRefusedError('Connection refused')
        detail = self.failed('email')
        self.assertIn('port 25 (notify_smtp_port is not set), STARTTLS off', detail)
        self.smtp.side_effect = None
        self.smtp.return_value.send_message.return_value = {'b@example.test': (550, b'no')}
        self.assertIn('refused 1 of the recipients', self.failed('email'))

    def test_a_failed_quit_after_the_send_is_a_success(self):
        self.smtp.return_value.quit.side_effect = smtplib.SMTPServerDisconnected('gone')
        self.assertEqual(self.send('email')[0], 0)


class SendCustom(SendCase):
    def script(self, value):
        self.write(self.glob, f'notify_custom_script = {value}\n')
        return self.run_test('custom')

    def fake(self, code, output=''):
        def start(argv, stdin, stdout, **kwargs):
            self.stdin = json.loads(stdin.read())
            stdout.write(output.encode())
            proc = mock.Mock()
            proc.wait.return_value = code
            return proc
        self.popen.side_effect = start

    def test_success_gives_the_result_of_ralphex_on_stdin(self):
        self.fake(0)
        path = self.tmp / 'send.sh'
        code, out = self.script(path)
        self.assertEqual((code, out['sent']), (0, 'custom'))
        self.assertEqual(self.popen.call_args[0][0], [str(path)])
        self.assertEqual(sorted(self.stdin), ['additions', 'branch', 'deletions', 'duration',
                                              'files', 'mode', 'plan_file', 'status'])
        self.assertEqual((self.stdin['status'], self.stdin['mode']), ('success', 'test'))
        self.assertNotIn(str(self.repo), self.popen.call_args[1]['cwd'])
        self.assertFalse(Path(self.popen.call_args[1]['cwd']).exists())

    def test_the_tilde_is_the_home_folder(self):
        self.fake(0)
        self.assertEqual(self.script('~/send.sh')[0], 0)
        self.assertEqual(self.popen.call_args[0][0],
                         [os.path.expanduser('~') + '/send.sh'])

    def test_a_failure_shows_the_exit_code_and_the_clean_end_of_the_output(self):
        self.fake(3, 'start\n' + 'y' * 500 + f'\ncannot post {SLACK} to {HOOK}\n')
        self.write(self.glob, f'notify_custom_script = {self.tmp / "send.sh"}\n'
                              f'notify_slack_token = {SLACK}\n')
        code, out = self.run_test('custom')
        self.assertEqual((code, out['error']), (1, 'send_failed'))
        self.assertTrue(out['detail'].startswith('exit code 3: '))
        self.assertTrue(out['detail'].endswith('cannot post [hidden] to [url]'))
        self.assertNotIn('start', out['detail'])

    def test_a_relative_path_starts_nothing(self):
        self.write(self.repo / 'send.sh', '#!/bin/sh\n')
        for value in ('./send.sh', 'scripts/send.sh'):
            with self.subTest(value=value):
                code, out = self.script(value)
                self.assertEqual(code, 1)
                self.assertIn('relative path', out['detail'])
        self.popen.assert_not_called()

    def test_a_bare_name_comes_only_from_an_absolute_path_folder(self):
        tool = self.write(self.tmp / 'bin/ap-send.exe', '')
        os.chmod(tool, 0o755)
        self.write(self.repo / 'ap-send.exe', '')
        os.chmod(self.repo / 'ap-send.exe', 0o755)
        self.fake(0)
        with mock.patch.dict(os.environ, {'PATH': os.pathsep.join(['.', '', str(tool.parent)]),
                                          'PATHEXT': '.EXE'}):
            self.assertEqual(self.script('ap-send.exe')[0], 0)
            self.assertEqual(self.popen.call_args[0][0], [str(tool)])
            os.remove(tool)
            code, out = self.script('ap-send.exe')
        self.assertEqual(code, 1)
        self.assertIn('not on PATH', out['detail'])
        self.assertEqual(self.popen.call_count, 1)

    @unittest.skipUnless(POSIX, 'the scripts of this test need a shell')
    def test_a_real_script(self):
        script = self.write(self.tmp / 'send.sh', '#!/bin/sh\ncat > "$0.stdin"\n')
        os.chmod(script, 0o755)
        self.assertEqual(self.script(script)[0], 0)
        self.assertEqual(json.loads((self.tmp / 'send.sh.stdin').read_text()), notify.RESULT)
        self.write(script, '#!/bin/sh\necho no route >&2\nexit 7\n')
        self.assertEqual(self.script(script)[1]['detail'], 'exit code 7: no route')
        missing = self.script(self.tmp / 'none.sh')[1]
        self.assertEqual(missing['error'], 'send_failed')

    @unittest.skipUnless(POSIX, 'the scripts of this test need a shell')
    def test_a_slow_script_ends_with_its_children(self):
        script = self.write(self.tmp / 'send.sh', '#!/bin/sh\nsleep 30 &\nwait\n')
        os.chmod(script, 0o755)
        self.write(self.glob, f'notify_custom_script = {script}\nnotify_timeout_ms = 300\n')
        start = time.monotonic()
        code, out = self.run_test('custom')
        self.assertEqual(code, 1)
        self.assertIn('did not end in time', out['detail'])
        self.assertLess(time.monotonic() - start, 10)


class Parsers(unittest.TestCase):
    def test_notify_and_notifications_reach_their_own_functions(self):
        parser = cli.build_parser()
        desktop = parser.parse_args(['notify', '--text', 'done'])
        self.assertIs(desktop.fn, wake.cmd_notify)
        self.assertEqual(desktop.text, 'done')
        self.assertIs(parser.parse_args(['notifications']).fn, setupcli.cmd_notifications)


if __name__ == '__main__':
    unittest.main()
