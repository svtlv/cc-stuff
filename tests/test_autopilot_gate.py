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
from autopilot_driver import (  # noqa: E402
    capabilities, cli, common, conductlaunch, doctor, flowcmd, flows, gate, ini, plancmd,
    runcmd, sessions, toolcheck, tools)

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

    def required(self, report):
        return [item['item'] for item in report['setup_gate']['required']]

    def optional(self, report):
        return [item['item'] for item in report['setup_gate']['optional']]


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


class AgentFixes(GateCase):
    def fix(self, executor, claude, codex):
        found, = gate.login_items(str(self.repo), {}, executor,
                                  {'claude': claude, 'codex': codex})
        return found['fix']

    def test_with_no_usable_agent_each_gets_its_own_way(self):
        self.assertEqual(
            self.fix('claude', (False, 'claude does not start'),
                     (False, capabilities.CODEX_LOGGED_OUT)),
            f'reinstall or upgrade Claude Code, or log in with codex login; {gate.SETUP}')


class RequiredItems(GateCase):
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


class Router(GateCase):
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


class OptionalStates(GateCase):
    def test_the_local_items_start_no_process(self):
        refuse = AssertionError('the gate started a process')
        with mock.patch.object(subprocess, 'Popen', side_effect=refuse), \
                mock.patch.object(common, 'run_quiet', side_effect=refuse):
            self.routed(self.wrapper() + 'notify_channels = telegram\n')
            self.assertEqual(self.names(), ['notify:telegram'])
            self.remove(*TOOLS)
            self.assertEqual(self.names(), ['ralphex', 'agrouter', 'git', 'agent',
                                            'notify:telegram'])


FLOW = 'flow-20261207-120000-abcd'
OLD = '20261207-120000-plan-abcd'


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

    def session(self, flow, **meta):
        """An ended session that records the flow id."""
        sdir = self.state / 'sessions' / OLD
        common.write_json(sdir / 'session.json', {
            'flow': flow, 'kind': 'plan', 'target': 'add caching', **meta})
        common.write_json(sdir / 'state.json', {'status': 'stopped'})
        return sdir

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


def section(path, heading=None):
    """The text of a document, or of one of its `## ` parts."""
    text = path.read_text(encoding='utf-8')
    if heading:
        text = text.split(f'\n## {heading}\n', 1)[1].split('\n## ', 1)[0]
    return text


def flat(path, heading=None):
    return ' '.join(section(path, heading).split())


if __name__ == '__main__':
    unittest.main()
