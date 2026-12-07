"""Story 20: the setup gate, the local items that new work needs.

Every test uses temporary home, config and state folders, and a PATH with placeholder programs
that nothing starts. No test reads a real config.
"""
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
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
from autopilot_driver import common, gate, notify, sessions  # noqa: E402

TOOLS = ('ralphex.windows', 'agrouter', 'git', 'claude', 'codex')
# the first line of each template: a file with it is a full config
HEADS = {'.ralphex/config': '# ralphex configuration\n',
         '.agrouter/config': '# agrouter embedded defaults\n',
         '.autopilot/config': '# autopilot repository config\n'}
ROUTED = 'claude_command = agrouter\nclaude_args = exec claude\n'
WRAPPER = '.ralphex/scripts/codex-agrouter.sh'
KEY = 'sk-classifier-secret'
TOKEN = '110201543:AAH-telegram-secret'
EXE = '.cmd' if os.name == 'nt' else ''


class GateCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='ap-gate-')).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.home, self.repo = self.tmp / 'home', self.tmp / 'repo'
        self.bin = self.tmp / 'bin'
        for folder in (self.home, self.repo, self.bin):
            folder.mkdir()
        env = mock.patch.dict(os.environ, {
            'HOME': str(self.home), 'USERPROFILE': str(self.home), 'PATH': str(self.bin),
            'PATHEXT': '.cmd;.exe',
            'AGROUTER_CONFIG_DIR': str(self.tmp / 'agrouter'),
            'RALPHEX_CONFIG_DIR': str(self.tmp / 'ralphex'),
            'AUTOPILOT_CONFIG': str(self.tmp / 'autopilot.config'),
            'AUTOPILOT_STATE_DIR': str(self.tmp / 'state')})
        env.start()
        self.addCleanup(env.stop)
        for name in ('AGROUTER_CLASSIFIER_API_KEY', 'AUTOPILOT_CLI', 'AUTOPILOT_NO_ROUTER'):
            os.environ.pop(name, None)  # patch.dict restores them
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.home)
        for name in TOOLS:
            self.program(self.bin / name)

    def program(self, path):
        path = Path(f'{path}{EXE}')
        self.write(path, '')
        path.chmod(0o755)
        return path

    def remove(self, *names):
        for name in names:
            (self.bin / f'{name}{EXE}').unlink()

    def write(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
        return path

    def repo_config(self, name, text=''):
        return self.write(self.repo / name, HEADS[name] + text)

    def global_ralphex(self, text):
        return self.write(self.tmp / 'ralphex/config', text)

    def set_key(self):
        self.write(self.tmp / 'agrouter/config', f'[classifier.typesafe]\napi_key = {KEY}\n')

    def direct(self, text=''):
        """A ready repository that uses no router."""
        self.repo_config('.ralphex/config', text)
        self.repo_config('.autopilot/config')

    def routed(self, text=''):
        """A ready repository that routes."""
        self.direct(ROUTED + text)
        self.repo_config('.agrouter/config')
        self.set_key()

    def wrapper(self):
        """The configured Codex routing wrapper, as a line of the runner config."""
        self.write(self.repo / WRAPPER, 'exec agrouter exec codex -- "$@"\n').chmod(0o755)
        return f'codex_command = {WRAPPER}\n'

    def items(self, repo='own', **kwargs):
        repo = str(self.repo) if repo == 'own' else repo
        found = gate.required_items(repo, **kwargs)
        for item in found:
            self.assertEqual(sorted(item), ['fix', 'item', 'text'])
            self.assertTrue(item['text'] and item['fix'], item)
        self.assertNotIn(KEY, json.dumps(found))
        self.assertNotIn('telegram-secret', json.dumps(found))
        return found

    def names(self, **kwargs):
        return [item['item'] for item in self.items(**kwargs)]


class RequiredItems(GateCase):
    def test_a_ready_repository_has_no_item(self):
        for setup in (self.direct, self.routed):
            with self.subTest(setup=setup.__name__):
                setup()
                self.assertEqual(self.names(), [])

    def test_each_missing_tool_alone(self):
        self.routed()
        for tool, item in (('ralphex.windows', 'ralphex'), ('agrouter', 'agrouter'),
                           ('git', 'git')):
            with self.subTest(tool=tool):
                self.remove(tool)
                self.assertEqual(self.names(), [item])
                self.program(self.bin / tool)

    def test_the_runner_can_be_ralphex_or_the_file_of_autopilot_cli(self):
        self.direct()
        self.remove('ralphex.windows')
        self.program(self.bin / 'ralphex')
        self.assertEqual(self.names(), [])
        other = self.program(self.tmp / 'own/my-runner')
        for value, names in ((str(other), []), ('no-such-runner', ['ralphex'])):
            with self.subTest(value=value), mock.patch.dict(os.environ, {'AUTOPILOT_CLI': value}):
                self.assertEqual(self.names(), names)

    def test_an_old_python(self):
        self.direct()
        with mock.patch.object(gate, 'PYTHON_MIN', (99, 0)):
            self.assertEqual(self.names(), ['python'])

    def test_the_missing_key(self):
        self.routed()
        (self.tmp / 'agrouter/config').unlink()
        item, = self.items()
        self.assertEqual(item['item'], 'classifier_key')
        self.assertIn('[classifier.typesafe]', item['fix'])
        self.assertIn(str(self.tmp / 'agrouter/config'), item['fix'])
        self.assertIn('No router', item['fix'])
        with mock.patch.dict(os.environ, {'AGROUTER_CLASSIFIER_API_KEY': KEY}):
            self.assertEqual(self.names(), [])

    def test_each_missing_repository_config_alone(self):
        self.routed()
        for name in HEADS:
            with self.subTest(config=name):
                path = self.repo / name
                text = path.read_text(encoding='utf-8')
                path.unlink()
                self.assertEqual(self.names(), [f'repo_config:{name}'])
                self.write(path, text)

    def test_no_repository_needs_no_repository_config(self):
        self.set_key()
        self.assertEqual(self.names(repo=None), [])
        self.global_ralphex(ROUTED + f'codex_command = {WRAPPER}\n')
        self.remove('claude')
        self.assertEqual(self.names(repo=None), ['agent'])  # no wrapper in this folder


class Router(GateCase):
    def test_a_repository_without_the_router_needs_neither_agrouter_nor_the_key(self):
        self.direct()
        self.remove('agrouter')
        self.assertFalse(gate.router_needed(str(self.repo)))
        self.assertEqual(self.names(), [])

    def test_without_a_repository_config_both_are_needed(self):
        self.remove('agrouter')
        self.assertTrue(gate.router_needed(None))
        self.assertTrue(gate.router_needed(str(self.repo)))
        self.assertEqual(self.names(), [
            'agrouter', 'classifier_key', 'repo_config:.ralphex/config',
            'repo_config:.autopilot/config'])

    def test_the_global_command_can_still_route(self):
        self.global_ralphex(ROUTED)
        self.direct()
        self.assertTrue(gate.router_needed(str(self.repo)))
        self.direct('claude_command = claude\n')
        self.assertFalse(gate.router_needed(str(self.repo)))

    def test_the_start_of_a_run_asks_for_agrouter_only_when_it_is_needed(self):
        self.remove('agrouter')
        self.direct()
        with mock.patch.object(common, 'git_root', return_value=str(self.repo)):
            self.assertTrue(sessions.require_tools().startswith(str(self.bin)))
            self.routed()
            out = io.StringIO()
            with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
                sessions.require_tools()
        self.assertIn('not installed: agrouter', out.getvalue())


class Agents(GateCase):
    def test_the_codex_fallback_is_sufficient(self):
        self.direct()
        self.remove('claude')
        self.assertEqual(self.names(), [])
        self.routed(self.wrapper())
        self.assertEqual(self.names(), [])

    def test_with_no_agent_cli(self):
        self.direct()
        self.remove('claude', 'codex')
        item, = self.items()
        self.assertEqual(item['item'], 'agent')
        self.assertIn('claude is not installed', item['text'])

    def test_a_blocked_fallback(self):
        self.remove('claude')
        for name, setup, flags in (
                ('sandbox', lambda: self.direct('codex_sandbox = read-only\n'), ()),
                ('external only', self.direct, ('--external-only',)),
                ('no wrapper', self.routed, ())):
            with self.subTest(blocker=name):
                setup()
                self.assertEqual(self.names(cli_args=flags), ['agent'])

    def test_the_routing_wrapper_still_needs_the_codex_cli(self):
        self.routed(self.wrapper())
        self.remove('codex')
        self.assertEqual(self.names(), [])  # claude does the work
        self.remove('claude')
        item, = self.items()
        self.assertIn('codex is not installed', item['text'])
        item, = self.items(executor='codex')
        self.assertIn('codex is not installed', item['text'])

    def test_the_codex_executor_needs_codex(self):
        self.remove('codex')
        for name, setup, kwargs in (
                ('config', lambda: self.direct('executor = codex\n'), {}),
                ('flag', self.direct, {'cli_args': ('--codex',)}),
                ('argument', self.direct, {'executor': 'codex'})):
            with self.subTest(source=name):
                setup()
                item, = self.items(**kwargs)
                self.assertEqual(item['item'], 'agent')
                self.assertIn('Codex executor', item['text'])
        self.program(self.bin / 'codex')
        self.remove('claude')
        self.assertEqual(self.names(cli_args=('--codex',)), [])

    def test_a_configured_claude_command_is_the_checked_one(self):
        self.direct('claude_command = tools/my-claude\n')
        self.remove('codex')
        item, = self.items()  # a good claude on PATH does not replace it
        self.assertIn('my-claude is not installed', item['text'])
        self.write(self.repo / 'tools/my-claude', '').chmod(0o755)
        self.assertEqual(self.names(), [])
        self.direct(f'claude_command = no-claude --api-key={KEY}\n')
        self.assertEqual(self.names(), ['agent'])  # items() checks that the key is not shown


class OptionalStates(GateCase):
    def test_a_partial_config_and_a_missing_gh_are_no_required_item(self):
        self.write(self.repo / '.ralphex/config', 'plan_model = opus\n')
        self.write(self.repo / '.autopilot/config', '[timeouts]\n')
        self.assertEqual(gate.repo_config_states(str(self.repo), {}),
                         {'.ralphex/config': 'partial', '.autopilot/config': 'partial'})
        self.assertIsNone(shutil.which('gh'))
        self.assertEqual(self.names(), [])

    def test_the_local_items_start_no_process(self):
        refuse = AssertionError('the gate started a process')
        with mock.patch.object(subprocess, 'Popen', side_effect=refuse), \
                mock.patch.object(common, 'run_quiet', side_effect=refuse):
            self.routed(self.wrapper() + 'notify_channels = telegram\n')
            self.assertEqual(self.names(), ['notify:telegram'])
            self.remove(*TOOLS)
            self.assertEqual(self.names(), ['ralphex', 'agrouter', 'git', 'agent',
                                            'notify:telegram'])


class Notifications(GateCase):
    def setUp(self):
        super().setUp()
        self.direct()

    def test_a_channel_that_is_on_without_a_needed_value(self):
        path = self.global_ralphex(f'notify_channels = telegram\nnotify_telegram_token = {TOKEN}\n')
        item, = self.items()
        self.assertEqual(item['item'], 'notify:telegram')
        self.assertIn('notify_telegram_chat', item['text'])
        self.assertIn('every run stops', item['text'])
        self.assertIn(f'turn telegram off in {path}', item['fix'])
        path.write_text(f'notify_telegram_token = {TOKEN}\n', encoding='utf-8')
        self.assertEqual(self.names(), [])
        self.direct('notify_channels = telegram\n')  # only the repository turns it on
        item, = self.items()
        self.assertIn(str(self.repo / '.ralphex/config'), item['fix'])

    def test_a_complete_channel_and_no_channel_pass(self):
        self.assertEqual(self.names(), [])
        self.global_ralphex(f'notify_channels = telegram\nnotify_telegram_token = {TOKEN}\n'
                            'notify_telegram_chat = 12345\n')
        self.assertEqual(self.names(), [])

    def test_an_unknown_channel(self):
        self.global_ralphex(f'notify_channels = pager, {TOKEN}\n')
        item, = self.items()  # items() checks that the token is not shown
        self.assertEqual(item['item'], 'notify:unknown_channel')
        self.assertIn('pager', item['text'])

    def test_a_value_that_ralphex_cannot_read_stops_also_with_no_channel(self):
        for key, values in (('notify_smtp_port', ('', 'smtp')),
                            ('notify_smtp_starttls', ('', 'maybe')),
                            ('notify_on_error', ('', 'sometimes')),
                            ('notify_on_complete', ('', '2')),
                            ('notify_timeout_ms', ('', '-1', '1.5', '10s'))):
            for value in values:
                with self.subTest(key=key, value=value):
                    path = self.global_ralphex(f'{key} = {value}\n')
                    item, = self.items()
                    self.assertEqual(item['item'], f'notify:{key}')
                    self.assertIn(str(path), item['text'])
                    self.assertIn('comment the line out', item['fix'])

    def test_each_switch_word_and_a_timeout_of_zero_pass(self):
        for word in notify.SWITCH_ON + notify.SWITCH_OFF:
            with self.subTest(word=word):
                self.global_ralphex(f'notify_on_error = {word}\nnotify_on_complete = {word}\n'
                                    f'notify_smtp_starttls = {word}\nnotify_timeout_ms = 0\n')
                self.assertEqual(self.names(), [])

    def test_a_repository_value_does_not_hide_a_bad_global_value(self):
        self.global_ralphex('notify_timeout_ms = soon\n')
        self.direct('notify_timeout_ms = 5000\n')
        self.assertEqual(self.names(), ['notify:notify_timeout_ms'])


if __name__ == '__main__':
    unittest.main()
