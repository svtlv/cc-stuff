"""Story 20: the setup gate, the items that new work needs, and how `doctor` reports it.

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
from autopilot_driver import (capabilities, cli, common, doctor, gate, notify,  # noqa: E402
                              sessions, toolcheck, tools)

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


class DoctorCase(GateCase):
    """`doctor` in the temporary repository, with each version run and login check patched."""

    def setUp(self):
        super().setUp()
        os.environ.pop('CODEX_SANDBOX_NETWORK_DISABLED', None)
        self.logins = {'claude': (True, None), 'codex': (True, None)}
        self.probes = {}   # command: (starts, versions) of its version run
        self.remote = (None, None, None)
        self.gh_login = True
        self.patch(common, 'git_root', side_effect=lambda *a: str(self.repo))
        self.patch(common, 'run_quiet', return_value=(0, ''))  # git status and branch
        self.patch(capabilities, 'claude_status',
                   side_effect=lambda *a, **k: self.logins['claude'])
        self.patch(capabilities, 'codex_status', side_effect=lambda *a, **k: self.logins['codex'])
        self.runs = self.patch(toolcheck, 'probe', side_effect=self.probe)
        self.patch(tools, 'remote_of', side_effect=lambda repo: self.remote)
        self.host_logins = self.patch(tools, 'cli_login', side_effect=lambda *a: self.gh_login)
        self.patch(doctor, 'tool_info', side_effect=self.tool_info)
        self.patch(doctor, 'runner_has_plan_review', return_value=True)
        self.patch(doctor, 'list_sessions', return_value=[])

    def patch(self, target, name, **kwargs):
        patch = mock.patch.object(target, name, **kwargs)
        self.addCleanup(patch.stop)
        return patch.start()

    def routed(self, text=''):
        """A routed repository that `doctor` has no advice for."""
        super().routed(text)
        self.repo_config('.agrouter/config', '[agrouter]\nclassifier_provider = typesafe\n')

    def set_key(self):
        super().set_key()
        (self.tmp / 'agrouter/config').chmod(0o600)

    def probe(self, path, *args):
        return self.probes.get(Path(path).stem if EXE else Path(path).name, (True, ['9.9.9']))

    def tool_info(self, name):
        path = shutil.which(name)
        return {'path': path, 'version': 'v9.9.9' if path else None}

    def ap(self, *argv):
        """(exit code, output) of one driver command; no output holds a secret."""
        args = cli.build_parser().parse_args(list(argv))
        out, code = io.StringIO(), 0
        with contextlib.redirect_stdout(out):
            try:
                args.fn(args)
            except SystemExit as exc:
                code = exc.code
        self.assertNotIn(KEY, out.getvalue())
        self.assertNotIn('telegram-secret', out.getvalue())
        return code, json.loads(out.getvalue())

    def report(self, *flags):
        code, out = self.ap('doctor', '--json', *flags)
        self.assertEqual(code, 0, out)
        gate_report = out['setup_gate']
        self.assertEqual(sorted(gate_report), ['optional', 'ready', 'required'])
        self.assertEqual(gate_report['ready'], not gate_report['required'])
        for item in gate_report['required'] + gate_report['optional']:
            self.assertEqual(sorted(item), ['fix', 'item', 'text'])
            self.assertTrue(item['text'] and item['fix'], item)
        return out

    def with_list(self, *entries):
        """The report of `doctor --setup --repo-tools` with these entries."""
        path = self.write(self.tmp / 'tools.json', json.dumps(list(entries)))
        return self.report('--setup', '--repo-tools', str(path))

    def required(self, report):
        return [item['item'] for item in report['setup_gate']['required']]

    def optional(self, report):
        return [item['item'] for item in report['setup_gate']['optional']]


class RepositoryTools(DoctorCase):
    def setUp(self):
        super().setUp()
        self.direct()

    def test_a_missing_repository_tool_is_required_and_a_removed_entry_is_not(self):
        report = self.with_list({'command': 'dotnet', 'package': 'dotnet-sdk-8.0'})
        self.assertEqual(self.required(report), ['repo_tool:dotnet'])
        self.assertIn('dotnet is not installed', report['setup_gate']['required'][0]['text'])
        self.assertEqual(report['setup_case'], 'problems')
        report = self.with_list()
        self.assertEqual((self.required(report), report['setup_case']), ([], 'ready'))

    def test_a_wrong_version_and_a_tool_that_does_not_start(self):
        self.program(self.bin / 'go')
        entry = {'command': 'go', 'version': '>=1.22'}
        for probe, text in (((True, ['1.20.1']), 'go >=1.22 is needed, found 1.20.1'),
                            ((False, None), 'go does not start')):
            with self.subTest(probe=probe):
                self.probes['go'] = probe
                report = self.with_list(entry)
                self.assertEqual(self.required(report), ['repo_tool:go'])
                self.assertIn(text, report['setup_gate']['required'][0]['text'])
        self.probes['go'] = (True, ['1.23.0'])
        self.assertEqual(self.required(self.with_list(entry)), [])

    def test_what_the_driver_cannot_tell_and_a_refused_entry_do_not_block(self):
        self.program(self.bin / 'go')
        self.program(self.repo / 'tools/build-tool')  # only the repository has it
        os.environ['PATH'] = os.pathsep.join([str(self.bin), str(self.repo / 'tools')])
        entries = ({'command': 'go', 'version': 'a recent one'}, {'command': 'build-tool'},
                   {'command': './gradlew'}, {'command': 'make', 'version_args': '--help'})
        for starts in (True, None):  # None: a timeout
            with self.subTest(starts=starts):
                self.probes['go'] = (starts, None)
                report = self.with_list(*entries)
                self.assertEqual(self.required(report), [])
                only, = [r for r in report['tool_check']['tools'] if r['name'] == 'build-tool']
                self.assertTrue(only['repo_only'])

    def test_the_plain_doctor_checks_no_repository_tool_and_starts_no_version_run(self):
        self.remote = ('origin', 'github', 'github.com')
        self.program(self.bin / 'gh')
        report = self.report()
        rows = report['tool_check']['tools']
        self.assertNotIn('repository', {row['group'] for row in rows})
        self.assertEqual({row['starts'] for row in rows if row['name'] != 'python'}, {None})
        self.runs.assert_not_called()
        self.host_logins.assert_not_called()
        code, out = self.ap('doctor', '--json', '--repo-tools', 'tools.json')
        self.assertEqual((code, out['error']), (1, '--repo-tools needs --setup'))

    def test_a_list_that_the_driver_cannot_read(self):
        path = self.write(self.tmp / 'tools.json', '{"command": "go"}')
        code, out = self.ap('doctor', '--json', '--setup', '--repo-tools', str(path))
        self.assertEqual(code, 1)
        self.assertIn('cannot read the tool list', out['error'])


class SetupGate(DoctorCase):
    def setUp(self):
        super().setUp()
        self.direct()

    def test_optional_items_keep_the_gate_ready(self):
        self.write(self.repo / '.autopilot/config', '[timeouts]\n')  # partial
        self.remote = ('origin', 'github', 'github.com')
        self.logins['codex'] = (False, capabilities.CODEX_LOGGED_OUT)
        report = self.report()
        self.assertEqual(self.required(report), [])
        self.assertTrue(report['setup_gate']['ready'])
        self.assertEqual(self.optional(report), [
            'partial_config:.autopilot/config', 'review_model', 'gh', 'notifications'])

    def test_a_newer_release_is_an_optional_item(self):
        with mock.patch.dict(os.environ, {'AUTOPILOT_LATEST': 'cli=v9.9.10'}):
            report = self.report('--latest')
        self.assertEqual(self.optional(report), ['update:ralphex.windows', 'notifications'])
        self.assertEqual((report['setup_gate']['ready'], report['setup_case']), (True, 'ready'))

    def test_a_logged_out_agent_with_no_fallback_is_required_and_said_once(self):
        self.logins = {'claude': (False, capabilities.CLAUDE_LOGGED_OUT),
                       'codex': (False, capabilities.CODEX_LOGGED_OUT)}
        report = self.report()
        self.assertEqual(self.required(report), ['agent'])
        self.assertIn('claude is not logged in', report['setup_gate']['required'][0]['text'])
        self.assertNotIn('advice', self.optional(report))
        self.assertEqual(report['setup_case'], 'problems')

    def test_a_logged_out_claude_with_the_codex_fallback_is_optional(self):
        self.logins['claude'] = (False, capabilities.CLAUDE_LOGGED_OUT)
        report = self.report()
        self.assertEqual(self.required(report), [])
        self.assertIn('advice', self.optional(report))

    def test_a_null_login_state_does_not_block(self):
        self.remove('codex')
        self.logins = {'claude': (False, capabilities.CLAUDE_UNCHECKED),
                       'codex': (False, 'codex is not installed')}
        self.assertEqual(self.required(self.report()), [])
        self.logins['claude'] = (False, capabilities.CLAUDE_LOGGED_OUT)
        self.assertEqual(self.required(self.report()), ['agent'])
        with mock.patch.dict(os.environ, {'CODEX_SANDBOX_NETWORK_DISABLED': '1'}):
            self.assertEqual(self.required(self.report()), [])

    def test_the_codex_executor_needs_its_login(self):
        self.direct('executor = codex\n')
        self.logins['codex'] = (False, capabilities.CODEX_UNCHECKED)
        self.assertEqual(self.required(self.report()), [])
        self.logins['codex'] = (False, capabilities.CODEX_LOGGED_OUT)
        report = self.report()
        self.assertEqual(self.required(report), ['agent'])
        self.assertIn('Codex executor', report['setup_gate']['required'][0]['text'])

    def test_a_command_of_the_user_has_no_login_to_check(self):
        self.program(self.tmp / 'own/claude')
        self.direct(f'claude_command = {(self.tmp / "own/claude").as_posix()}{EXE}\n')
        self.logins['claude'] = (False, capabilities.CLAUDE_LOGGED_OUT)
        self.logins['codex'] = (False, capabilities.CODEX_LOGGED_OUT)
        self.assertEqual(self.required(self.report()), [])

    def test_a_missing_tool_of_the_first_two_groups(self):
        self.routed()
        self.remove('agrouter', 'claude', 'codex')
        self.assertEqual(self.required(self.report('--setup')), ['agrouter', 'agent'])

    def test_a_tool_that_does_not_start_is_found_by_the_full_check(self):
        self.routed()
        self.probes['agrouter'] = self.probes['claude'] = self.probes['codex'] = (False, None)
        self.assertEqual(self.required(self.report()), [])
        report = self.report('--setup')
        self.assertEqual(self.required(report), ['agent', 'agrouter'])
        self.assertIn('claude does not start', report['setup_gate']['required'][0]['text'])

    def test_a_host_cli_that_is_logged_out_is_a_problem_and_not_required(self):
        self.remote = ('origin', 'gitlab', 'gitlab.com')
        self.program(self.bin / 'glab')
        report = self.report('--setup')
        self.assertEqual(report['setup_case'], 'ready')
        self.assertEqual(self.optional(report), ['notifications'])
        self.gh_login = False
        report = self.report('--setup')
        self.assertEqual((report['setup_case'], self.required(report)), ('problems', []))
        self.assertIn('glab', self.optional(report))
        self.gh_login = None  # not checked
        self.assertEqual(self.report('--setup')['setup_case'], 'ready')


class NotificationReports(DoctorCase):
    """Each row of the notification settings that stop ralphex, from a repository file only."""

    ROWS = (('notify_channels = telegram\n', 'notify:telegram'),
            ('notify_channels = pager\n', 'notify:unknown_channel'),
            ('notify_smtp_port =\n', 'notify:notify_smtp_port'),
            ('notify_smtp_starttls =\n', 'notify:notify_smtp_starttls'),
            ('notify_on_error = sometimes\n', 'notify:notify_on_error'),
            ('notify_on_complete =\n', 'notify:notify_on_complete'),
            ('notify_timeout_ms = -1\n', 'notify:notify_timeout_ms'))

    def test_each_row_blocks(self):
        for text, name in self.ROWS:
            with self.subTest(item=name):
                self.direct(text)
                report = self.report()
                self.assertEqual((self.required(report), report['setup_case']),
                                 ([name], 'problems'))
                line, = [x for x in report['setup_incomplete'] if 'every run stops' in x]
                self.assertIn(report['setup_gate']['required'][0]['text'], line)
                self.assertNotIn('advice', self.optional(report))

    def test_a_complete_channel_does_not_block(self):
        self.direct()
        self.global_ralphex(f'notify_channels = telegram\nnotify_telegram_token = {TOKEN}\n'
                            'notify_telegram_chat = 12345\n').chmod(0o600)
        report = self.report()
        self.assertEqual((self.required(report), self.optional(report)), ([], []))
        self.assertEqual(report['notify']['on'], ['telegram'])

    def test_a_bad_value_after_a_ready_check_closes_the_gate(self):
        self.direct()
        self.assertTrue(self.report()['setup_gate']['ready'])
        self.global_ralphex('notify_timeout_ms = soon\n')
        self.assertEqual(self.required(self.report()), ['notify:notify_timeout_ms'])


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
