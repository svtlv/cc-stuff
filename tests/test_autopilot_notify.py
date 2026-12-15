"""Story 20: notification settings, their secrets and `AP notifications`.

Every test uses temporary home, config and state folders. No test reads a real config or sends a
message: the senders are patched and a socket cannot connect. The only programs that start are
Git and scripts that a test writes. The template is a copy of the ralphex v1.7.0-windows.5
defaults.
"""
import argparse
import base64
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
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
from autopilot_driver import (  # noqa: E402
    capabilities, cli, common, configchanges, doctor, findcli, ini, notify, templates)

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


def lines_of(channel, drop=()):
    return ''.join(f'{k} = {v}\n' for k, v in FILLED[channel].items() if k not in drop)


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

    def test_no_output_holds_a_secret(self):
        self.write(self.glob, ''.join(map(lines_of, FILLED)))
        self.write(self.local, lines_of('webhook') + lines_of('telegram'))
        for argv in ([], ['--prepare', 'email'], ['--prepare', 'webhook'], ['--on', 'telegram'],
                     ['--on', 'webhook'], ['--off', 'telegram']):
            with self.subTest(argv=argv):
                self.assertEqual(self.run_ap(*argv)[0], 0)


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

    def failed(self, channel, extra=''):
        """The reason of a send that fails."""
        code, out = self.send(channel, extra)
        self.assertEqual((code, out['ok'], out['error'], out['channel']),
                         (1, False, 'send_failed', channel))
        self.assertNotIn('://', out['detail'])
        return out['detail']


class SendRules(SendCase):
    def test_an_unexpected_error_gives_only_its_type(self):
        self.answers = [RuntimeError(f'{TELEGRAM} {HOOK}')]
        self.assertEqual(self.failed('telegram'), 'RuntimeError')
        self.answers = [ValueError(f'Invalid header value {SLACK[:9]}')]
        self.assertEqual(self.failed('telegram'), notify.NOT_VALID)


class SendTelegram(SendCase):
    def test_a_long_error_is_cut_after_the_secrets_are_removed(self):
        for start in range(notify.PART_LIMIT - 40, notify.PART_LIMIT, 7):
            with self.subTest(start=start):
                self.answers = [refusal(500, 'x' * start + ' ' + TELEGRAM)]
                detail = self.failed('telegram')
                self.assertNotIn('110201543', detail)
                self.assertLessEqual(len(detail), notify.PART_LIMIT)


class SendSlack(SendCase):
    ID = f'notify_slack_token = {SLACK}\nnotify_slack_channel = C0123\n'

    def test_a_channel_name_is_looked_up_as_ralphex_does(self):
        self.answers = [ok(channels=[{'name': 'random', 'id': 'C1'}],
                           response_metadata={'next_cursor': 'n=1'}),
                        ok(channels=[{'name': 'general', 'id': 'C2'}]), ok()]
        self.assertEqual(self.send('slack')[0], 0)
        self.assertEqual([r.full_url.rpartition('/')[2] for r, _ in self.requests],
                         ['conversations.list', 'conversations.list?cursor=n%3D1',
                          'chat.postMessage'])
        self.assertEqual(json.loads(self.requests[2][0].data)['channel'], 'C2')


class SendWebhook(SendCase):
    TWO = ('notify_webhook_urls = https://one.example.test/hook-secret, '
           'http://two.example.test/b?sig=query-secret\n')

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

    def test_an_unreachable_server_and_a_refused_recipient(self):
        self.smtp.side_effect = ConnectionRefusedError('Connection refused')
        detail = self.failed('email')
        self.assertIn('port 25 (notify_smtp_port is not set), STARTTLS off', detail)
        self.smtp.side_effect = None
        self.smtp.return_value.send_message.return_value = {'b@example.test': (550, b'no')}
        self.assertIn('refused 1 of the recipients', self.failed('email'))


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


if __name__ == '__main__':
    unittest.main()
