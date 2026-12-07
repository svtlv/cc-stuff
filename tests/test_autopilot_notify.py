"""Story 20: notification settings, their secrets and `AP notifications`.

Every test uses temporary home, config and state folders. No test reads a real config, sends a
message or starts a tool other than Git. The template is a copy of the ralphex
v1.7.0-windows.5 defaults.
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
from autopilot_driver import (capabilities, cli, common, doctor, ini, notify,  # noqa: E402
                              setupcli, templates, userconfig, wake)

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


class Notifications(NotifyCase):
    """`AP notifications`: the status, --prepare, --on and --off."""

    def setUp(self):
        super().setUp()
        self.template = self.patch(templates, 'runner_template', return_value=TEMPLATE)
        self.find_cli = self.patch(common, 'find_cli', return_value='ralphex.windows')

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


class Parsers(unittest.TestCase):
    def test_notify_and_notifications_reach_their_own_functions(self):
        parser = cli.build_parser()
        desktop = parser.parse_args(['notify', '--text', 'done'])
        self.assertIs(desktop.fn, wake.cmd_notify)
        self.assertEqual(desktop.text, 'done')
        self.assertIs(parser.parse_args(['notifications']).fn, setupcli.cmd_notifications)


if __name__ == '__main__':
    unittest.main()
