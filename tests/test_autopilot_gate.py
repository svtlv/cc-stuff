"""Story 20: the setup gate, the items that new work needs, and how `doctor` reports it.

Every test uses temporary home, config and state folders, and a PATH with placeholder programs
that nothing starts. No test reads a real config.
"""
import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)
import autopilot_ready  # noqa: E402
from autopilot_driver import (capabilities, cli, common, conductlaunch, control,  # noqa: E402
                              doctor, flowcmd, flows, gate, ini, journal, notify, plancmd, runcmd,
                              sessions,
                              templaterecord, toolcheck, tools)

SKILLS = ROOT / 'autopilot/skills'
PREFLIGHT = SKILLS / 'autopilot/references/preflight.md'
GATED_SKILLS = ('autopilot', 'autopilot-design', 'autopilot-plan', 'autopilot-run')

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
        self.assertEqual(sorted(gate_report), ['epic', 'optional', 'ready', 'required'])
        self.assertEqual(gate_report['ready'], not gate_report['required'])
        for item in gate_report['required'] + gate_report['optional'] + gate_report['epic']:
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
        self.assertEqual(self.optional(report), [f"update:{report['cli']['name']}", 'notifications'])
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

    def test_an_unchecked_claude_login_adds_no_setup_line(self):
        self.logins['claude'] = (False, capabilities.CLAUDE_UNCHECKED)
        report = self.report()
        self.assertEqual([x for x in report['setup_incomplete'] if 'claude' in x], [])
        self.assertEqual(report['setup_case'], 'ready')
        self.logins['claude'] = (False, capabilities.CLAUDE_LOGGED_OUT)
        report = self.report()
        line, = [x for x in report['setup_incomplete'] if 'claude' in x]
        self.assertIn(capabilities.CLAUDE_LOGGED_OUT, line)
        self.assertEqual(report['setup_case'], 'problems')

    def test_doctor_takes_the_runner_flags(self):
        self.remove('codex')
        self.logins['codex'] = (False, 'codex is not installed')
        args = cli.build_parser().parse_args(['doctor', '--json'])
        args.cli_args = ['--codex']
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            args.fn(args)
        report = json.loads(out.getvalue())
        self.assertEqual(report['cli_config']['executor'], 'codex')
        self.assertEqual(self.required(report), ['agent'])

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


    def test_outside_a_repository_the_full_check_gives_the_logins(self):
        self.set_key()
        self.patch(common, 'git_root', return_value=None)
        os.chdir(self.home)
        self.assertEqual(self.required(self.report('--setup')), [])
        self.logins['claude'] = (False, capabilities.CLAUDE_LOGGED_OUT)
        self.logins['codex'] = (False, capabilities.CODEX_LOGGED_OUT)
        report = self.report('--setup')
        self.assertEqual(self.required(report), ['agent'])
        self.assertIn('log in with claude auth login, or log in with codex login',
                      report['setup_gate']['required'][0]['fix'])

    def test_an_executor_value_that_ralphex_refuses_still_gives_a_report(self):
        for value, executor in (('"codex"', 'codex'), ('foo', 'claude')):
            with self.subTest(value=value):
                self.direct(f'executor = {value}\n')
                self.assertEqual(self.report()['cli_config']['executor'], executor)


class AgentFixes(GateCase):
    def fix(self, executor, claude, codex):
        found, = gate.login_items(str(self.repo), {}, executor,
                                  {'claude': claude, 'codex': codex})
        return found['fix']

    def test_a_login_repairs_only_a_logged_out_cli(self):
        for why, way in ((capabilities.CODEX_LOGGED_OUT, 'log in with codex login'),
                         ('codex is not installed', 'install Codex'),
                         ('codex does not start', 'reinstall or upgrade Codex'),
                         ('codex is older than the runner needs', 'reinstall or upgrade Codex'),
                         ('codex is disabled for routing', 'correct the setting')):
            with self.subTest(why=why):
                self.assertEqual(self.fix('codex', (True, None), (False, why)),
                                 f'{way}; {gate.SETUP}')

    def test_with_no_usable_agent_each_gets_its_own_way(self):
        self.assertEqual(
            self.fix('claude', (False, 'claude does not start'),
                     (False, capabilities.CODEX_LOGGED_OUT)),
            f'reinstall or upgrade Claude Code, or log in with codex login; {gate.SETUP}')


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

    def test_a_classifier_setting_in_the_repository_config_that_belongs_to_the_user(self):
        self.routed()
        path, user = self.repo / '.agrouter/config', str(self.tmp / 'agrouter/config')
        cases = (
            ('url', '[classifier.typesafe]\nurl = https://secret.example/v1\n',
             ('config-unset .agrouter/config url --section classifier.typesafe', user)),
            ('url', '[classifier.typesafe]\nurl = x\n[classifier.openai]\nurl = y\n',
             ('--section classifier.typesafe', '--section classifier.openai')),
            ('url', '[secret.example]\nurl = x\n', ('comment the line out: agrouter knows',)),
            ('api_key', '[classifier.openai]\napi_key = sk-secret.example\n',
             ('delete the line', 'Make a new key', user)),
            ('classifier_provider', '[agrouter]\nclassifier_provider = secret.example\n',
             ('typesafe or openai',)),
        )
        for key, text, parts in cases:
            with self.subTest(text=text):
                self.write(path, text)
                # an unknown provider has no key too: the classifier_key item is there as before
                item, = [i for i in self.items() if i['item'] != 'classifier_key']
                self.assertEqual(item['item'], f'router_place:{key}')
                self.assertIn(f'`{key}`', item['text'])
                for part in parts:
                    self.assertIn(part, item['fix'])
                self.assertNotIn('secret.example', json.dumps(item))
        self.write(path, cases[0][1] + 'api_key = x\n')
        self.assertEqual(self.names(), ['router_place:url', 'router_place:api_key'])

    def test_the_fix_of_a_classifier_address_closes_the_item(self):
        self.routed()
        path = self.repo / '.agrouter/config'
        self.write(path, '[agrouter]\nclassifier_provider = openai\n'
                         '[classifier.openai]\nurl = https://api.openai.com/v1/decisions\n')
        self.set_key()
        self.write(self.tmp / 'agrouter/config', f'[classifier.openai]\napi_key = {KEY}\n'
                                                 'url = https://proxy.example/v1\n')
        self.assertEqual(self.names(), ['router_place:url'])
        with contextlib.redirect_stdout(io.StringIO()):
            ini.cmd_config_unset(argparse.Namespace(file=str(path), key='url',
                                                    section='classifier.openai'))
        self.assertEqual(self.names(), [])

    def test_a_repository_without_the_router_can_keep_its_classifier_settings(self):
        self.direct()
        self.write(self.repo / '.agrouter/config', '[classifier.typesafe]\nurl = x\n')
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

    def test_the_settings_are_read_as_ralphex_reads_them(self):
        self.remove('codex')
        for text in ('claude_command = "claude"\n', "claude_command: 'claude'\n",
                     '[DEFAULT]\nclaude_command = `claude`\n', 'claude_command = ""\n'):
            with self.subTest(found=text):
                self.direct(text)
                self.assertEqual(self.names(), [])
        for text in ('claude_command: no-claude\n', '[DEFAULT]\nclaude_command = "no-claude"\n'):
            with self.subTest(missing=text):
                self.direct(text)
                self.assertEqual(self.names(), ['agent'])
        self.direct('executor: "codex"\n')
        item, = self.items()
        self.assertIn('Codex executor', item['text'])

    def test_an_empty_value_keeps_the_global_one(self):
        self.remove('codex')
        self.global_ralphex('claude_command = no-claude\n')
        for text in ('claude_command =\n', 'claude_command = ""\n'):
            with self.subTest(text=text):
                self.direct(text)
                self.assertEqual(self.names(), ['agent'])

    def test_an_empty_value_of_some_codex_keys_replaces_the_global_one(self):
        keys = ('executor', 'codex_model', 'codex_reasoning_effort', 'codex_sandbox',
                'external_review_tool')
        self.global_ralphex('executor = codex\ncodex_model = gpt-global\n'
                            'codex_reasoning_effort = high\ncodex_sandbox = read-only\n'
                            'external_review_tool = custom\n')
        for empty in (' =', ' = ""'):
            with self.subTest(empty=empty):
                self.direct(''.join(f'{key}{empty}\n' for key in keys))
                cfg = gate.effective_config(str(self.repo))
                self.assertEqual([cfg.get(key) for key in keys], [''] * len(keys))
                self.assertEqual(capabilities.review_tool(cfg), 'codex')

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


class ReadyHelper(GateCase):
    """tests/autopilot_ready.py, which the other tests use, leaves no required item."""

    def test_the_helper_gives_a_ready_setup_with_and_without_the_router(self):
        self.remove(*(name for name in TOOLS if name != 'git'))
        autopilot_ready.configs(self.repo)
        with mock.patch.dict(os.environ, autopilot_ready.environment(os.environ['PATH'])):
            self.assertEqual(self.names(), [])
        self.write(self.repo / '.ralphex/config', ROUTED)
        autopilot_ready.configs(self.repo, routed=True)
        routed = autopilot_ready.environment(os.environ['PATH'], routed=True)
        with mock.patch.dict(os.environ, routed):
            found = gate.required_items(str(self.repo))
        self.assertEqual(found, [])


FLOW = 'flow-20261207-120000-abcd'
OLD = '20261207-120000-plan-abcd'
NO_CONFIG = 'this repository has no .autopilot/config: run autopilot-setup repo'


class NewWork(GateCase):
    """flow start, plan, plan-review and run refuse new work while a required item is open; work
    that exists already goes on. The launch runs up to the start of the supervisor."""

    def setUp(self):
        super().setUp()
        self.direct()
        self.write(self.repo / 'p.md', '### Task 1: a\n- [ ] a\n')
        os.chdir(self.repo)
        self.state = self.tmp / 'state'
        ok = {'usable': True, 'fallback': None, 'reason': None, 'tool': 'claude'}
        self.patch(common, 'git_root', return_value=str(self.repo))
        self.patch(common, 'run_quiet', return_value=(0, ''))  # no Git process
        self.patch(flows, 'dirty_snapshot', return_value={})
        self.patch(sessions, 'dirty_snapshot', return_value={})
        self.patch(sessions, 'require_tools', return_value='/fake/ralphex')
        self.patch(sessions, 'review_capability',
                   return_value={'execution': ok, 'code_review': ok, 'codex_executor': ok})
        self.patch(sessions, 'runner_has_plan_review', return_value=True)
        self.supervisor = self.patch(
            sessions, 'launch_supervisor',
            return_value=types.SimpleNamespace(pid=4242, method='popen'))
        # `flow start` starts the conductor (driver_steps is on by default): no process here
        self.conductor = self.patch(conductlaunch, 'start', side_effect=lambda flow, by: {
            'flow': flow, 'by': by, 'method': 'popen', 'pid': None})
        self.patch(runcmd, 'plan_checks')
        self.patch(runcmd, 'place_check')
        self.patch(runcmd, 'flow_baseline', return_value=None)
        self.patch(runcmd, 'worktree_plan', return_value={'target': 'p.md', 'plan_rel': 'p.md'})
        self.move = self.patch(runcmd, 'move_to_worktree',
                               return_value={
                                   'path': str(self.repo), 'branch': 'feature/x',
                                   'base': 'main', 'pending': []})

    def patch(self, target, name, **kwargs):
        patch = mock.patch.object(target, name, **kwargs)
        self.addCleanup(patch.stop)
        return patch.start()

    def commands(self, flow=None):
        """{name: (command, arguments)} of the commands that can start new work."""
        base = {'flow': flow, 'cli_args': [], 'max_restarts': 1}
        run = {'plan': 'p.md', 'branch': None, 'worktree_path': None, 'step': None,
               'force': False, **base}
        found = {
            'plan': (plancmd.cmd_plan,
                     {'desc': 'add caching', 'step': None, 'no_context': True, **base}),
            'plan-review': (plancmd.cmd_plan_review, {'plan': 'p.md', **base}),
            'run': (runcmd.cmd_run, {'new_worktree': False, **run}),
            'run --new-worktree': (runcmd.cmd_run, {'new_worktree': True, **run})}
        if flow is None:
            found['flow start'] = (flowcmd.cmd_flow_start, {
                'task': 'add caching', 'plan': None, 'kind': 'complex', 'base': None})
        return {name: (fn, argparse.Namespace(**args)) for name, (fn, args) in found.items()}

    def made(self):
        """The flows and sessions of the state folder."""
        return sorted(p.relative_to(self.state).as_posix() for pattern in
                      ('flows/*/flow.json', 'sessions/*') for p in self.state.glob(pattern))

    def call(self, command):
        """The last JSON line of a command, and True when it ended with an error."""
        fn, args = command
        out, failed = io.StringIO(), False
        with contextlib.redirect_stdout(out):
            try:
                fn(args)
            except SystemExit:
                failed = True
        os.chdir(self.repo)  # run --new-worktree changes the folder
        return json.loads(out.getvalue().splitlines()[-1]), failed

    def refused(self, command):
        before = self.made()
        out, failed = self.call(command)
        self.assertTrue(failed, out)
        self.assertEqual(self.made(), before)  # nothing started
        self.supervisor.assert_not_called()
        return out['error']

    def started(self, name, command):
        before = len(self.made())
        out, failed = self.call(command)
        self.assertFalse(failed, out)
        self.assertEqual(len(self.made()), before + 1, name)  # one new flow or session

    def break_setup(self):
        (self.repo / '.autopilot/config').unlink()

    def session(self, flow, **meta):
        """An ended session that records the flow id."""
        sdir = self.state / 'sessions' / OLD
        common.write_json(sdir / 'session.json', {
            'flow': flow, 'kind': 'plan', 'target': 'add caching', **meta})
        common.write_json(sdir / 'state.json', {'status': 'stopped'})
        return sdir

    def test_a_required_item_refuses_each_command_that_starts_new_work(self):
        self.break_setup()
        self.remove('ralphex.windows')
        for name, command in self.commands().items():
            with self.subTest(name):
                error = self.refused(command)
                self.assertIn('nothing starts', error)
                self.assertIn('\n- the plan runner (ralphex.windows) is not installed: '
                              'run the autopilot-setup skill', error)
                self.assertIn('\n- ' + NO_CONFIG, error)
        self.assertEqual(list(self.state.glob('flows/*')), [])  # not even a flow folder
        self.move.assert_not_called()

    def starts(self, flow):
        """{name: command} of the starts of the conductor (no output when they start)."""
        return {'start_plan': (lambda _: plancmd.start_plan(flow, None, desc='add caching',
                                                            no_context=True), None),
                'start_run': (lambda _: runcmd.start_run(flow, '1', 'p.md'), None)}

    def test_the_starts_of_the_conductor_check_the_flow_before_the_setup(self):
        self.break_setup()
        for name, command in self.starts(FLOW).items():
            with self.subTest(name):
                self.assertIn(NO_CONFIG, self.refused(command))
        stopped = f'flow {FLOW} is stopped (flow stop): it starts no new runner'
        self.patch(sessions, 'launch_problem', return_value=stopped)
        for name, command in self.starts(FLOW).items():
            with self.subTest(name, stopped=True):
                self.assertEqual(self.refused(command), stopped)  # not the setup error
        self.assertEqual(list(self.state.glob('flows/*')), [])

    def test_the_starts_of_the_conductor_keep_the_order_of_plan_and_run(self):
        order = []

        def check(name, refuse=False):
            def step(*args):
                order.append(name)
                if refuse:
                    common.die(f'{name} refused')
                return ('brief', {'step': '1'}) if name == 'story' else None
            return step

        self.patch(sessions, 'refuse_launch', side_effect=check('refuse'))
        self.patch(sessions, 'require_tools', side_effect=check('tools'))
        self.patch(plancmd, 'step_description', side_effect=check('story'))
        self.patch(runcmd, 'story_run', side_effect=check('story', refuse=True))
        self.patch(sessions, 'require_setup', side_effect=check('setup', refuse=True))
        self.assertEqual(self.refused((lambda _: plancmd.start_plan(FLOW, '1'), None)),
                         'setup refused')
        self.assertEqual(order, ['refuse', 'story', 'setup'])
        order.clear()
        self.patch(sessions, 'require_setup', side_effect=check('setup'))
        self.assertEqual(self.refused(self.starts(FLOW)['start_run']), 'story refused')
        self.assertEqual(order, ['refuse', 'setup', 'tools', 'story'])

    def test_a_plan_with_no_story_text_or_plan_file_starts_nothing(self):
        """The refusals of start_plan and plan-review: one error line each, before the setup gate,
        and no flow or session."""
        setup = self.patch(sessions, 'require_setup')
        self.patch(plancmd, 'step_description',
                   side_effect=flows.FlowError(f'story 9 is not in the design of flow {FLOW}'))
        review = argparse.Namespace(plan='missing.md', flow=None, cli_args=[], max_restarts=1)
        cases = {
            '--step needs --flow: the step belongs to the design of a flow':
                (lambda _: plancmd.start_plan(None, '1'), None),
            f'story 9 is not in the design of flow {FLOW}':
                (lambda _: plancmd.start_plan(FLOW, '9'), None),
            'plan needs --desc, or --flow and --step for a story of a design':
                (lambda _: plancmd.start_plan(FLOW, None, desc=''), None),
            'plan file not found: missing.md': (plancmd.cmd_plan_review, review)}
        for error, command in cases.items():
            with self.subTest(error):
                self.assertEqual(self.refused(command), error)
        setup.assert_not_called()
        self.assertEqual(list(self.state.glob('flows/*')), [])

    def test_the_runner_flags_of_the_command_count(self):
        self.remove('codex')
        for name, command in self.commands().items():
            if name == 'flow start':
                continue
            command[1].cli_args = ['--codex']
            with self.subTest(name):
                self.assertIn('the Codex executor cannot start', self.refused(command))

    def test_flow_start_takes_the_runner_flags(self):
        self.remove('codex')
        command = self.commands()['flow start']
        command[1].cli_args = ['--codex']
        self.assertIn('the Codex executor cannot start', self.refused(command))
        command[1].cli_args = []
        self.started('flow start', command)

    def test_an_old_runner_refuses_only_an_epic(self):
        os.environ.pop('AUTOPILOT_DESIGN', None)  # the fence value; the cleanup restores it
        info = self.patch(capabilities, 'tool_info', side_effect=lambda name: {
            'path': shutil.which(name), 'version': 'v1.7.0-windows.6'})
        commands = self.commands()
        error = self.refused(commands['flow start'])  # kind complex
        self.assertEqual(error, gate.epic_refusal('flow start'))
        self.assertIn('cannot write an epic', error)
        self.assertIn('- the plan runner is older than v1.7.0-windows.7', error)
        # `flow start` makes no flow, so it cannot say "run flow kind again"
        self.assertTrue(error.endswith(f'{gate.SETUP}\nrun flow start again after the upgrade'))
        self.assertEqual(list(self.state.glob('flows/*')), [])  # no flow folder
        reads = info.call_count
        simple = self.commands()['flow start']
        simple[1].kind = 'simple'
        self.started('flow start --kind simple', simple)
        simple[1].kind = None  # no kind: the triage starts later
        self.started('flow start', simple)
        self.started('plan', commands['plan'])
        self.started('plan-review', commands['plan-review'])
        self.started('run', commands['run'])
        self.started('run --new-worktree', commands['run --new-worktree'])
        # only an epic reads the version record, which can start a version process
        self.assertEqual(info.call_count, reads)

    def test_a_new_runner_starts_an_epic(self):
        os.environ.pop('AUTOPILOT_DESIGN', None)
        self.patch(capabilities, 'tool_info', side_effect=lambda name: {
            'path': shutil.which(name), 'version': 'v1.7.0-windows.7'})
        self.started('flow start', self.commands()['flow start'])

    def test_a_required_item_comes_before_the_epic_item(self):
        os.environ.pop('AUTOPILOT_DESIGN', None)
        self.patch(capabilities, 'tool_info', side_effect=lambda name: {
            'path': shutil.which(name), 'version': 'v1.7.0-windows.6'})
        self.break_setup()
        error = self.refused(self.commands()['flow start'])
        self.assertIn('nothing starts', error)
        self.assertNotIn('cannot write an epic', error)

    def test_an_optional_item_does_not_block(self):
        self.write(self.repo / '.ralphex/config', 'wait_on_limit = 1m\n')  # partial, no gh
        for name, command in self.commands().items():
            with self.subTest(name):
                self.started(name, command)

    def test_a_command_of_an_existing_flow_is_not_blocked(self):
        self.break_setup()
        common.write_json(self.state / 'flows' / FLOW / 'flow.json',
                          {'flow': FLOW, 'kind': 'simple', 'state': 'active', 'steps': {}})
        for name, command in self.commands(FLOW).items():
            with self.subTest(name):
                self.started(name, command)

    def test_a_standalone_restart_with_the_flow_id_of_its_session_is_not_blocked(self):
        self.break_setup()
        for meta in ({'repo': str(self.repo)},
                     {'repo': str(self.tmp / 'worktree'), 'source_repo': str(self.repo)}):
            self.session(FLOW, **meta)
            for name, command in self.commands(FLOW).items():
                with self.subTest(name, meta=sorted(meta)):
                    self.started(name, command)

    def test_an_unknown_id_and_an_id_of_another_repository_are_new_work(self):
        self.break_setup()
        self.session(FLOW, repo=str(self.tmp / 'other'))
        for flow in (FLOW, 'flow-20261207-120000-ffff'):
            for name, command in self.commands(flow).items():
                with self.subTest(name, flow=flow):
                    self.assertIn(NO_CONFIG, self.refused(command))

    def test_a_resume_is_not_blocked(self):
        sdir = self.session(FLOW, repo=str(self.repo), argv=['/fake/ralphex', '--plan', 'x'],
                            cli_args=[], executor='claude')
        self.break_setup()
        self.patch(control, 'check_resume')
        self.patch(control, 'check_work')
        before = len(self.made())
        out, failed = self.call((control.cmd_resume, argparse.Namespace(session=str(sdir))))
        self.assertFalse(failed, out)
        self.assertEqual(len(self.made()), before + 1)
        self.supervisor.assert_called_once()

    def removed_setting(self):
        """A record with a removed key that the repository config sets."""
        common.write_json(templaterecord.record_path(), {'templates': {'ralphex': {
            'version': 'v2', 'template': {}, 'removed': {'': {'old_name': {
                'value': 'x', 'text': '', 'version': 'v2', 'candidates': []}}}}}})
        self.write(self.repo / '.ralphex/config', HEADS['.ralphex/config'] + 'old_name = 1\n')

    def test_a_required_config_change_blocks_new_work(self):
        self.removed_setting()
        for name, command in self.commands().items():
            with self.subTest(name):
                self.assertIn('ralphex v2 removed the setting old_name', self.refused(command))

    def test_a_required_config_change_stops_no_existing_flow_and_no_resume(self):
        sdir = self.session(FLOW, repo=str(self.repo), argv=['/fake/ralphex', '--plan', 'x'],
                            cli_args=[], executor='claude')
        self.removed_setting()
        for name, command in self.commands(FLOW).items():
            with self.subTest(name):
                self.started(name, command)
        self.patch(control, 'check_resume')
        self.patch(control, 'check_work')
        out, failed = self.call((control.cmd_resume, argparse.Namespace(session=str(sdir))))
        self.assertFalse(failed, out)

    def test_a_rerun_that_continues_a_new_worktree_journal_is_not_blocked(self):
        command = self.commands()['run --new-worktree']
        # the first run stops after its journal began
        self.move.side_effect = journal.OrphanRunning('worktree add still runs')
        out, failed = self.call(command)
        self.assertEqual((failed, out['error']), (True, 'worktree add still runs'))
        self.break_setup()
        self.move.side_effect = None
        self.started('rerun', command)
        # that journal is finished: the next run of the plan is new work again
        self.supervisor.reset_mock()
        self.assertIn(NO_CONFIG, self.refused(command))

    def test_a_continued_journal_with_no_runner_changes_nothing(self):
        command = self.commands()['run --new-worktree']
        self.move.side_effect = journal.OrphanRunning('worktree add still runs')
        self.call(command)
        self.move.reset_mock()
        self.patch(sessions, 'require_tools', side_effect=lambda *a: common.die('no runner'))
        out, failed = self.call(command)
        self.assertEqual((failed, out['error']), (True, 'no runner'))
        self.move.assert_not_called()
        self.supervisor.assert_not_called()


def section(path, heading=None):
    """The text of a document, or of one of its `## ` parts."""
    text = path.read_text(encoding='utf-8')
    if heading:
        text = text.split(f'\n## {heading}\n', 1)[1].split('\n## ', 1)[0]
    return text


def flat(path, heading=None):
    return ' '.join(section(path, heading).split())


class TextCase(unittest.TestCase):
    def has(self, text, *words):
        for part in words:
            with self.subTest(words=part):
                self.assertIn(part, text)


class PreflightText(TextCase):
    """preflight.md: only new work waits, a required item has no skip, the rest is offered."""

    def test_only_new_work_waits(self):
        self.has(flat(PREFLIGHT, 'Only New Work'),
                 'An existing flow or session: continue, resume, reattach, watch or pause it | no',
                 'A runner restart, a watchdog action, a limit recovery | no',
                 'The conductor of a flow, a decision model, and the inline mode with a flow id '
                 '| no',
                 'never waits for the setup')

    def test_the_gate_reads_both_reports_and_sends_no_paid_request(self):
        self.has(flat(PREFLIGHT, 'Run the Check'),
                 'AP doctor --json --updates -- <runner flags>',
                 'AP setup-check --repo-tools <list> -- <runner flags>',
                 'Give the same flags to `AP flow start`', '`setup_gate.ready`',
                 'The Git remote login (a push dry run)', 'The agent logins',
                 'The gate sends no paid request and runs no build.')
        self.assertNotIn('--routing', flat(PREFLIGHT))

    def test_a_required_item_is_an_untimed_wait_with_no_way_to_continue(self):
        rows = [line.split('|')[1].strip()
                for line in section(PREFLIGHT, 'A Required Item').splitlines()
                if line.startswith('|')]
        self.assertEqual(rows[2:], ['Run setup now (Recommended)', 'Stop'])
        self.has(flat(PREFLIGHT, 'A Required Item'), '`setup_gate.required`',
                 '`required: true` and `ready: false`', 'It is untimed',
                 'Do not offer to continue: a required item has no skip', 'says "done"',
                 'run the check again and show only what is still missing')

    def test_an_optional_item_is_a_timed_offer_that_continues_without_a_reply(self):
        self.has(flat(PREFLIGHT, 'Optional Items'), '`setup_gate.optional`',
                 '`required: false` and `ready: false`', 'once in a conversation',
                 'The offer is timed', 'Without a reply within the response time, continue',
                 '`design start` must push `epic/<slug>`')

    def test_the_epic_row_is_skipped_in_the_optional_offer(self):
        optional = flat(PREFLIGHT, 'Optional Items')
        self.has(optional, '`needed_for: "epic"`', '`epic_runner`',
                 'Skip each row with `needed_for: "epic"`',
                 'The epic item is shown only when `flow kind` refuses', '"An Epic Item"')
        # the skip rule comes before the generic list of the other items
        self.assertLess(optional.index('Skip each row'), optional.index('`update:<tool>`'))

    def test_an_epic_item_is_an_untimed_required_question_after_a_refusal_of_flow_kind(self):
        epic = flat(PREFLIGHT, 'An Epic Item')
        self.has(epic, '`epic_runner`', 'v1.7.0-windows.7',
                 'no item of the general gate',
                 'neither `setup_gate.required` nor `setup_gate.optional`',
                 'AP flow kind --flow <flow> --kind complex', 'AP flow start --kind complex',
                 'the untimed question of "A Required Item"',
                 'run setup now (Recommended), or stop',
                 'run `flow kind` again', 'A runner with an unknown version never blocks',
                 'The refusal leaves the flow `pending`', '`flow start` makes no flow',
                 '`setup_gate.epic`', 'the refusal of `flow kind` is the final check')
        self.assertIn('**Note:**', section(PREFLIGHT, 'An Epic Item'))

    def test_a_new_file_that_can_name_a_tool_makes_the_chat_read_the_repository_again(self):
        self.has(flat(PREFLIGHT, 'When to Check'),
                 'Another repository, a changed or removed source, or a new file that can name '
                 'a tool | as the first row', 'Do not read the repository again',
                 '`git rev-parse HEAD`', '`git hash-object`',
                 '`git ls-files --others --exclude-standard`',
                 '`git diff --name-status <checked commit>`', 'tracked or untracked',
                 'CI, build, project, version or instruction file',
                 'In doubt, read the repository again')

    def test_setup_returns_to_the_original_request(self):
        self.has(flat(PREFLIGHT, 'Running Setup From Another Skill'),
                 'Keep the original request, arguments and runner flags',
                 'After "Setup is complete", continue with the original request')


class OldRunner(DoctorCase):
    """A ready repository whose runner prints `self.version` (windows.6, with no design step).

    The fence sets AUTOPILOT_DESIGN=1: a test of the real version check removes it.
    """

    def setUp(self):
        super().setUp()
        self.direct()
        self.version = 'v1.7.0-windows.6'
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop('AUTOPILOT_DESIGN', None)

    def tool_info(self, name):
        info = super().tool_info(name)
        return dict(info, version=self.version if info['path'] else None)


class DesignVersion(OldRunner):
    """The version check of the design step (ralphex.windows v1.7.0-windows.7+)."""

    def test_the_version_decides(self):
        for text, expected in (('ralphex v1.7.0-windows.6', False), ('v1.7.0-windows.4', False),
                               ('v1.7.0-windows.7', True), ('v1.7.0-windows.8', True),
                               ('v1.8.0', True), ('ralphex v1.7.1', True),
                               ('v1.7.0', False),  # no `-windows.N`: it counts as .0
                               ('ralphex dev build', None), ('', None), (None, None)):
            with self.subTest(text=text):
                self.assertIs(capabilities.design_supported(text), expected)

    def test_a_value_of_the_override_that_is_no_switch_leaves_the_version_to_decide(self):
        for override in ('', 'yes', '2', 'true'):
            for text, expected in (('v1.7.0-windows.6', False), ('v1.7.0-windows.7', True),
                                   ('dev build', None)):
                with self.subTest(override=override, text=text), \
                        mock.patch.dict(os.environ, {'AUTOPILOT_DESIGN': override}):
                    self.assertIs(capabilities.design_supported(text), expected)

    def test_the_override_wins_over_the_version(self):
        for override, expected in (('0', False), ('1', True)):
            for text in ('v1.7.0-windows.6', 'v1.7.0-windows.7', None):
                with self.subTest(override=override, text=text), \
                        mock.patch.dict(os.environ, {'AUTOPILOT_DESIGN': override}):
                    self.assertIs(capabilities.design_supported(text), expected)

    def test_runner_has_design_reads_the_version_record(self):
        with mock.patch.object(capabilities, 'tool_info', side_effect=self.tool_info):
            for version, expected in (('v1.7.0-windows.6', False), ('v1.7.0-windows.7', True),
                                      ('v1.7.0-windows.8', True), ('v1.8.0', True),
                                      ('unreadable', None)):
                self.version = version
                with self.subTest(version=version):
                    self.assertIs(capabilities.runner_has_design('ralphex.windows'), expected)
            self.assertIsNone(capabilities.runner_has_design(None))

    def test_doctor_reports_cli_design(self):
        for version, expected in (('v1.7.0-windows.6', False), ('v1.7.0-windows.7', True),
                                  ('unreadable', None)):
            self.version = version
            with self.subTest(version=version), \
                    mock.patch.object(capabilities, 'tool_info', side_effect=self.tool_info):
                report = self.report()
                self.assertIs(report['cli']['design'], expected)
                self.assertTrue(report['setup_gate']['ready'])  # no line in setup_incomplete

    def test_doctor_has_cli_design_with_the_fence_value(self):
        os.environ['AUTOPILOT_DESIGN'] = '1'
        self.assertIs(self.report()['cli']['design'], True)


class EpicItems(OldRunner):
    """The epic item: only an old runner opens it, and no general item list holds it."""

    def setUp(self):
        super().setUp()
        patch = mock.patch.object(capabilities, 'tool_info', side_effect=self.tool_info)
        patch.start()
        self.addCleanup(patch.stop)

    def test_an_old_runner_opens_one_item_with_the_upgrade_fix(self):
        item, = gate.epic_items()
        self.assertEqual(item['item'], 'epic_runner')
        self.assertEqual(sorted(item), ['fix', 'item', 'text'])
        self.assertIn('older than v1.7.0-windows.7', item['text'])
        self.assertIn('cannot write an epic', item['text'])
        self.assertIn(gate.SETUP, item['fix'])

    def test_a_new_runner_an_unknown_version_and_no_runner_open_no_item(self):
        for version in ('v1.7.0-windows.7', 'v1.7.0-windows.8', 'v1.8.0', 'unreadable'):
            self.version = version
            with self.subTest(version=version):
                self.assertEqual(gate.epic_items(), [])
        self.version = 'v1.7.0-windows.6'
        self.remove('ralphex.windows')  # the general gate says that the runner is missing
        self.assertEqual(gate.epic_items(), [])
        self.assertEqual(self.names(), ['ralphex'])

    def test_the_override_decides_before_the_version(self):
        for override, count in (('1', 0), ('0', 1)):
            self.version = 'v1.7.0-windows.7' if override == '0' else 'v1.7.0-windows.6'
            with self.subTest(override=override), \
                    mock.patch.dict(os.environ, {'AUTOPILOT_DESIGN': override}), \
                    mock.patch.object(capabilities, 'tool_info') as info:
                self.assertEqual(len(gate.epic_items()), count)
                info.assert_not_called()  # an override reads no version record

    def test_the_runner_is_the_one_of_autopilot_cli(self):
        other = self.program(self.tmp / 'own/my-runner')
        with mock.patch.dict(os.environ, {'AUTOPILOT_CLI': str(other)}), \
                mock.patch.object(capabilities, 'tool_info') as info:
            info.return_value = {'path': str(other), 'version': 'v1.7.0-windows.7'}
            self.assertEqual(gate.epic_items(), [])
            info.assert_called_once_with(str(other))

    def test_the_general_gate_ignores_the_epic_item(self):
        self.assertEqual(len(gate.epic_items()), 1)
        self.assertEqual(self.names(), [])
        self.assertNotIn('epic_runner', json.dumps(gate.required_items(str(self.repo))))
        gate.require_ready(str(self.repo))  # new work that is no epic starts

    def test_doctor_lists_the_epic_item_apart_from_the_general_gate(self):
        report = self.report()
        item, = report['setup_gate']['epic']
        self.assertEqual(item, gate.epic_items()[0])
        self.assertEqual(item['item'], 'epic_runner')
        self.assertNotIn('epic_runner', self.required(report) + self.optional(report))
        self.assertTrue(report['setup_gate']['ready'])
        self.version = 'v1.7.0-windows.7'
        new = self.report()
        self.assertEqual(new['setup_gate']['epic'], [])
        # the open epic item changes neither the gate nor the case of the setup
        self.assertEqual((report['setup_gate']['required'], report['setup_gate']['optional'],
                          report['setup_gate']['ready'], report['setup_case']),
                         (new['setup_gate']['required'], new['setup_gate']['optional'],
                          new['setup_gate']['ready'], new['setup_case']))

    def test_doctor_has_no_epic_item_for_an_unknown_version_a_missing_runner_or_an_override(self):
        self.version = 'unreadable'
        self.assertEqual(self.report()['setup_gate']['epic'], [])
        self.version = 'v1.7.0-windows.6'
        with mock.patch.dict(os.environ, {'AUTOPILOT_DESIGN': '1'}):
            self.assertEqual(self.report()['setup_gate']['epic'], [])
        with mock.patch.dict(os.environ, {'AUTOPILOT_DESIGN': '0'}):
            self.assertEqual([i['item'] for i in self.report()['setup_gate']['epic']],
                             ['epic_runner'])
        self.remove('ralphex.windows')  # the general gate says that the runner is missing
        report = self.report()
        self.assertEqual(report['setup_gate']['epic'], [])
        self.assertEqual(self.required(report), ['ralphex'])

    def test_the_refusal_lists_each_item_and_the_next_step(self):
        item, = gate.epic_items()
        self.assertEqual(gate.epic_refusal().splitlines(),
                         [f'- {gate.line(item)}', 'run flow kind again after the upgrade'])
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            gate.require_epic()
        # `flow start` makes no flow, so its next step is `flow start` and not `flow kind`
        self.assertEqual(json.loads(out.getvalue())['error'], gate.epic_refusal('flow start'))
        self.assertEqual(gate.epic_refusal('flow start').splitlines()[-1],
                         'run flow start again after the upgrade')
        self.version = 'v1.7.0-windows.7'
        self.assertIsNone(gate.epic_refusal())
        gate.require_epic()  # no exit

    def test_the_version_process_starts_only_when_an_epic_asks(self):
        probe = self.patch(capabilities, 'tool_info', side_effect=self.tool_info)
        gate.required_items(str(self.repo))
        probe.assert_not_called()
        gate.epic_items()
        probe.assert_called_once()


class RouterSignal(DoctorCase):
    def test_doctor_marks_agrouter_as_not_needed_with_no_router(self):
        # the field that orchestrator.md reads to skip route-agent
        for prepare, needed in ((self.direct, False), (self.routed, True)):
            prepare()
            rows = {row['name']: row for row in self.report()['tool_check']['tools']}
            with self.subTest(needed=needed):
                self.assertEqual(rows['agrouter']['needed'], needed)


class GateInTheSkills(TextCase):
    def test_each_skill_gates_new_work_only(self):
        for name, words in (
                ('autopilot', ('A continued flow has no gate', 'For new work',
                               'also after a wake line')),
                ('autopilot-design', ('Standalone new work only',
                                      'An existing flow skips it. `--convert` skips it until the design review of its step 5')),
                ('autopilot-plan', ('For new work',
                                    'With a flow id (the inline mode of a flow), skip it')),
                ('autopilot-run', ('For a new run', 'Skip it with a flow id (the inline mode of '
                                   'a flow), and to resume, watch or reattach'))):
            with self.subTest(skill=name):
                self.has(flat(SKILLS / name / 'SKILL.md', 'Step 0 — Setup Gate'),
                         'preflight.md', *words)

    def test_no_skill_continues_with_a_required_item_open(self):
        open_item = r'required (setup )?item'
        wrong = re.compile(rf'(?i)\bcontinue\b[^.,;|]*{open_item}|{open_item}[^.,;|]*\bcontinue\b')
        self.assertRegex('Continue with a required item open.', wrong)
        for name in GATED_SKILLS:
            with self.subTest(skill=name):
                text = flat(SKILLS / name / 'SKILL.md')
                self.assertNotRegex(text, wrong)
                self.assertNotIn('ralphex.windows or agrouter is not installed', text)

    def test_the_question_tables_split_required_and_optional_items(self):
        for name in GATED_SKILLS:
            rows = [line for line in section(SKILLS / name / 'SKILL.md').splitlines()
                    if line.startswith('|')]
            with self.subTest(skill=name):
                self.assertRegex(' '.join(r for r in rows if '| Untimed:' in r),
                                 r'(?i)a required (setup )?item')
                self.assertRegex(' '.join(r for r in rows if '| Timed:' in r),
                                 r'optional (setup )?item')
        self.has(flat(SKILLS / 'autopilot/references/response-times.md'),
                 'an optional item, doc drift, a newer tool release',
                 'a required item of the setup gate (`preflight.md`)')

    def test_triage_shows_the_epic_item_and_runs_flow_kind_again(self):
        triage = flat(SKILLS / 'autopilot/SKILL.md', 'Step 2 — Triage')
        self.has(triage, '`complex` is refused with `epic_runner`',
                 'untimed required question', '"An Epic Item" in `references/preflight.md`',
                 'run setup', 'run `flow kind` again', 'A SIMPLE answer has no such gate')
        self.assertLess(triage.index('AP flow kind'), triage.index('`epic_runner`'))

    def test_the_driver_reference_describes_the_epic_gate(self):
        driver = SKILLS / 'autopilot/references/driver.md'
        self.has(flat(driver, 'The Gate for New Work'),
                 'one more item, `epic_runner`', 'no part of the gate above',
                 '`flow start --kind complex` refuses with it after the gate',
                 'no flow folder stays', 'already recorded', 'stays `pending`',
                 'run flow kind again after the upgrade',
                 'run flow start again after the upgrade', '`find_cli()`')
        self.has(flat(driver, 'The Setup State of doctor'), '`epic` is a third list',
                 'neither `required` nor `optional`', 'never changes `ready` or `setup_case`')
        self.has(flat(driver, 'The Final Check'), '`epic_runner`', '`needed_for: "epic"`')
        text = flat(driver)
        self.has(text, '`cli.design`', '`epic_items`', '`require_epic`', '`runner_has_design`',
                 '`design_supported`')

    def test_flow_start_gets_the_runner_flags(self):
        self.has(flat(SKILLS / 'autopilot/references/orchestrator.md', 'Start the Flow'),
                 'AP flow start --task "<task in one line>" -- <runner flags>',
                 '--plan <plan file> -- <runner flags>')
        self.has(flat(SKILLS / 'autopilot/SKILL.md'), '`flow start` gets all of them, after `--`')


if __name__ == '__main__':
    unittest.main()
