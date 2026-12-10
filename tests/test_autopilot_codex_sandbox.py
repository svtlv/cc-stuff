"""Story 20: `codex sandbox` shows that Codex really works.

Every test uses the fixtures of the setup tests: temporary home, config and state folders and a
PATH with placeholder programs. Each program run is patched, so no test starts the real codex.
"""
import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import types
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)
from autopilot_driver import (capabilities, common, control, flows, plancmd,  # noqa: E402
                              runcmd, sessions, supervisor)
from test_autopilot_gate import DoctorCase  # noqa: E402
from test_autopilot_setupcheck import CheckCase, FakeTools, LOGGED_OUT  # noqa: E402

UBUNTU_ERROR = 'bwrap: loopback: Failed RTM_NEWADDR: Operation not permitted'
UBUNTU_FIX = [
    'sudo apt install -y bubblewrap apparmor-profiles',
    'sudo install -m 0644 /usr/share/apparmor/extra-profiles/bwrap-userns-restrict '
    '/etc/apparmor.d/',
    'sudo apparmor_parser -r /etc/apparmor.d/bwrap-userns-restrict']
FAILED = (1, f'starting the sandbox\n{UBUNTU_ERROR}')
FLOW = 'flow-20261207-120000-abcd'
SKILLS = ROOT / 'autopilot/skills'


def no_sandbox_state(case):
    """Each test starts with no kept result and outside a Codex sandbox or the runner image."""
    capabilities.SANDBOX_RESULTS.clear()
    case.addCleanup(capabilities.SANDBOX_RESULTS.clear)
    for name in list(os.environ):
        if name.startswith('CODEX_SANDBOX') or name == 'RALPHEX_DOCKER':
            os.environ.pop(name)  # patch.dict of the fixture restores them


class SandboxFakes:
    """The answer of the patched `codex sandbox`; every other program run keeps its fake."""

    sandbox = (0, '')

    def setUp(self):
        super().setUp()
        no_sandbox_state(self)
        self.checks = []  # (argv, keyword arguments) of each sandbox run
        other = common.run_quiet.side_effect
        answer = common.run_quiet.return_value

        def run(argv, **kwargs):
            argv = [str(part) for part in argv]
            if argv[1:2] == ['sandbox']:
                folder = kwargs.get('cwd')
                self.checks.append((argv, dict(kwargs, empty=not os.listdir(folder))))
                return self.sandbox
            return other(argv, **kwargs) if other else answer

        common.run_quiet.side_effect = run


class Fakes(SandboxFakes, FakeTools):
    pass


class SandboxRun(Fakes):
    def failure(self, mode='read-only', env=None):
        capabilities.SANDBOX_RESULTS.clear()
        return capabilities.sandbox_failure(mode, env)

    def test_the_command_the_empty_folder_and_the_timeout(self):
        self.assertIsNone(self.failure())
        (argv, kwargs), = self.checks
        self.assertEqual(argv[1:], ['sandbox', '--', 'true'] if not common.WINDOWS else
                         ['sandbox', '--', 'cmd', '/c', 'exit', '0'])
        self.assertEqual(Path(argv[0]).stem, 'codex')
        self.assertEqual((kwargs['timeout'], kwargs['empty']), (10, True))
        self.assertFalse(Path(kwargs['cwd']).exists())  # removed after the check

    def test_the_windows_command(self):
        path = str(self.bin / 'codex')
        with mock.patch.object(common, 'WINDOWS', True):
            capabilities.run_sandbox(path)
        (argv, _), = self.checks
        self.assertEqual(argv, [path, 'sandbox', '--', 'cmd', '/c', 'exit', '0'])

    def test_the_ubuntu_error_gives_the_three_commands(self):
        self.sandbox = FAILED
        found = self.failure()
        self.assertEqual(found, {'reason': f'codex sandbox: {UBUNTU_ERROR}', 'fix': UBUNTU_FIX})
        advice = capabilities.sandbox_advice(found)
        places = [advice.index(f'`{command}`') for command in UBUNTU_FIX]
        self.assertEqual(places, sorted(places))  # in their order

    def test_another_error_gives_no_command(self):
        self.sandbox = (1, 'bwrap: No permissions to create a new namespace\n\n')
        found = self.failure()
        self.assertEqual(found['reason'],
                         'codex sandbox: bwrap: No permissions to create a new namespace')
        self.assertEqual(found['fix'], [])
        self.assertNotIn('`', capabilities.sandbox_advice(found))
        self.sandbox = (101, '')
        self.assertEqual(self.failure()['reason'], 'codex sandbox: exit code 101')

    def test_what_the_driver_cannot_tell(self):
        for name, answer in (('no such command', (2, "error: unrecognized subcommand '--'")),
                             ('a timeout or no start', (None, 'timed out after 10 seconds')),
                             ('not supported', (1, 'Sandbox is not supported on this platform'))):
            with self.subTest(name):
                self.sandbox = answer
                self.assertIsNone(self.failure())
        self.sandbox = (1, 'it failed')
        self.assertIsNotNone(self.failure())

    def test_inside_a_codex_sandbox_nothing_runs(self):
        self.sandbox = FAILED
        for name in ('CODEX_SANDBOX', 'CODEX_SANDBOX_NETWORK_DISABLED'):
            with self.subTest(name), mock.patch.dict(os.environ, {name: '1'}):
                # also for the environment of the runner, which has no such variable
                self.assertIsNone(self.failure(env={'PATH': str(self.bin)}))
        self.assertEqual(self.checks, [])

    def test_no_check_with_no_sandbox(self):
        self.sandbox = FAILED
        self.assertIsNone(self.failure(capabilities.FULL_ACCESS))
        self.assertIsNone(self.failure(None))
        self.assertIsNone(self.failure(env={'PATH': str(self.bin), 'RALPHEX_DOCKER': '1'}))
        with mock.patch.dict(os.environ, {'RALPHEX_DOCKER': '1'}):
            self.assertIsNone(self.failure())
        self.assertIsNone(self.failure(env={'PATH': str(self.tmp / 'empty')}))  # no codex
        self.assertEqual(self.checks, [])

    def test_one_command_runs_the_check_one_time(self):
        self.sandbox = FAILED
        first = capabilities.sandbox_failure('read-only')
        self.assertEqual(capabilities.sandbox_failure('workspace-write'), first)
        self.assertEqual(len(self.checks), 1)


class Uses(Fakes):
    """The two Codex states of review_capability."""

    def capability(self, text='', existing=False):
        self.direct(text)
        capabilities.SANDBOX_RESULTS.clear()
        self.checks.clear()
        return capabilities.review_capability(str(self.repo), existing=existing)

    def test_a_failed_review_sandbox_leaves_the_work_and_the_fallback(self):
        self.sandbox, self.claude = FAILED, LOGGED_OUT
        found = self.capability()
        self.assertFalse(found['codex']['usable'])
        self.assertIn(UBUNTU_ERROR, found['codex']['reason'])
        self.assertEqual(found['codex']['fix'], UBUNTU_FIX)
        self.assertEqual(found['codex_executor'], {'usable': True, 'reason': None})
        self.assertEqual((found['code_review']['usable'], found['code_review']['reason']),
                         (False, found['codex']['reason']))
        self.assertEqual(found['execution']['fallback'], 'codex')
        self.assertEqual(len(self.checks), 1)

    def test_a_failed_check_of_the_codex_executor(self):
        self.sandbox = FAILED
        found = self.capability('executor = codex\ncodex_sandbox = workspace-write\n')
        for use in ('codex', 'codex_executor'):
            self.assertFalse(found[use]['usable'], use)
            self.assertIn(UBUNTU_ERROR, found[use]['reason'], use)
        self.assertEqual((found['execution']['usable'], found['execution']['state']),
                         (False, False))
        self.assertIn(UBUNTU_ERROR, found['execution']['reason'])
        self.assertEqual(len(self.checks), 1)  # one run for both uses

    def test_full_access_set_or_built_in_stays_usable_with_no_check(self):
        self.sandbox = FAILED
        for text in ('executor = codex\n',
                     'executor = codex\ncodex_sandbox = danger-full-access\n',
                     'codex_sandbox = danger-full-access\n',
                     'external_review_tool = none\n',
                     'codex_enabled = false\n'):
            with self.subTest(text):
                found = self.capability(text)
                self.assertTrue(found['codex']['usable'] and found['codex_executor']['usable'])
                self.assertEqual(self.checks, [])

    def test_a_command_of_the_user_and_a_logged_out_codex_have_no_check(self):
        self.sandbox = FAILED
        self.program(self.bin / 'my-codex')
        self.capability('codex_command = my-codex\n')
        self.assertEqual(self.checks, [])
        self.codex_code = 1
        found = self.capability()
        self.assertEqual(found['codex']['reason'], capabilities.CODEX_LOGGED_OUT)
        self.assertEqual(self.checks, [])

    def test_an_existing_flow_keeps_the_work_use(self):
        self.sandbox = FAILED
        found = self.capability('executor = codex\ncodex_sandbox = workspace-write\n',
                                existing=True)
        self.assertTrue(found['execution']['usable'])
        self.assertTrue(found['codex_executor']['usable'])
        self.assertEqual(found['codex_executor']['sandbox']['fix'], UBUNTU_FIX)
        self.assertFalse(found['codex']['usable'])  # the reviews follow the check


class DoctorSandbox(SandboxFakes, DoctorCase):
    def advised(self, items, name):
        found, = [item for item in items if item['item'] == name]
        return found

    def test_a_failed_review_sandbox_is_optional(self):
        self.direct()
        self.sandbox = FAILED
        report = self.report()
        self.assertEqual(report['reviews']['codex']['fix'], UBUNTU_FIX)
        line, = [text for text in report['setup_incomplete'] if UBUNTU_ERROR in text]
        self.assertTrue(all(command in line for command in UBUNTU_FIX), line)
        item = self.advised(report['setup_gate']['optional'], 'review_model')
        self.assertTrue(all(command in item['fix'] for command in UBUNTU_FIX), item)
        self.assertTrue(report['setup_gate']['ready'])
        self.assertNotIn('danger', json.dumps([report['setup_incomplete'], report['setup_gate']]))

    def test_with_no_other_agent_it_is_required(self):
        self.direct('executor = codex\ncodex_sandbox = workspace-write\n')
        self.sandbox = FAILED
        report = self.report()
        self.assertEqual(self.required(report), ['agent'])
        item = self.advised(report['setup_gate']['required'], 'agent')
        self.assertIn(UBUNTU_ERROR, item['text'])
        self.assertTrue(all(command in item['fix'] for command in UBUNTU_FIX), item)
        self.assertNotIn('codex login', item['fix'])
        self.assertTrue(any(UBUNTU_ERROR in text for text in report['setup_incomplete']))
        self.assertNotIn('danger', json.dumps([report['setup_incomplete'], report['setup_gate']]))

    def test_a_blocked_fallback_of_a_logged_out_claude_is_required(self):
        self.direct('codex_sandbox = workspace-write\n')
        self.sandbox = FAILED
        self.logins['claude'] = (False, capabilities.CLAUDE_LOGGED_OUT)
        report = self.report()
        self.assertEqual(self.required(report), ['agent'])
        item = self.advised(report['setup_gate']['required'], 'agent')
        self.assertIn(UBUNTU_ERROR, item['text'])
        self.assertIn('claude auth login', item['fix'])
        self.assertTrue(all(command in item['fix'] for command in UBUNTU_FIX), item)
        # the required item says it: no optional copy
        self.assertFalse([i for i in report['setup_gate']['optional']
                          if i['text'].startswith('Codex cannot take over')])

    def test_the_built_in_fallback_stays_with_a_failed_review_sandbox(self):
        self.direct()
        self.sandbox = FAILED
        self.logins['claude'] = (False, capabilities.CLAUDE_LOGGED_OUT)
        report = self.report()
        self.assertEqual(self.required(report), [])
        self.assertEqual(report['reviews']['execution']['fallback'], 'codex')


class SetupCheckSandbox(SandboxFakes, CheckCase):
    def codex(self, items):
        return self.state(items, 'agent:codex')

    def test_the_second_cli_is_optional(self):
        self.direct()
        self.sandbox = FAILED
        report, items = self.check()
        self.assertTrue(report['ready'])
        self.assertEqual(self.codex(items), (False, False))
        self.assertIn(UBUNTU_ERROR, items['agent:codex']['text'])
        self.assertTrue(all(c in items['agent:codex']['fix'] for c in UBUNTU_FIX))
        self.assertEqual(len(self.checks), 1)
        self.assertEqual(Path(self.checks[0][0][0]).parent, self.bin)
        self.assertEqual(self.checks[0][1]['env']['PATH'], str(self.bin))  # of the runner

    def test_the_built_in_fallback_of_a_logged_out_claude_is_ready(self):
        self.direct()
        self.sandbox, self.claude = FAILED, LOGGED_OUT
        report, items = self.check()
        self.assertTrue(report['ready'])
        self.assertEqual(self.codex(items), (True, True))
        self.assertEqual(len(self.checks), 1)  # only the review sandbox of the settings

    def test_with_no_other_agent_it_is_required(self):
        for name, text, claude in (
                ('the Codex executor', 'executor = codex\ncodex_sandbox = workspace-write\n',
                 self.claude),
                ('a blocked fallback', 'codex_sandbox = workspace-write\n', LOGGED_OUT)):
            with self.subTest(name):
                capabilities.SANDBOX_RESULTS.clear()
                self.direct(text)
                self.sandbox, self.claude = FAILED, claude
                report, items = self.check()
                self.assertFalse(report['ready'])
                self.assertEqual(self.codex(items), (True, False))
                self.assertTrue(all(c in items['agent:codex']['fix'] for c in UBUNTU_FIX))

    def test_a_working_sandbox_and_an_unknown_answer_are_ready(self):
        self.direct()
        for answer in ((0, ''), (2, 'usage'), (None, 'timeout')):
            with self.subTest(answer=answer):
                capabilities.SANDBOX_RESULTS.clear()
                self.sandbox = answer
                _, items = self.check()
                self.assertEqual(self.codex(items), (False, True))


class Launch(Fakes):
    """`plan`, `plan-review`, `run` and a resume, up to the start of the supervisor."""

    CODEX = 'executor = codex\ncodex_sandbox = workspace-write\n'
    FALLBACK = 'codex_sandbox = workspace-write\n'

    def setUp(self):
        super().setUp()
        self.sandbox = FAILED
        self.write(self.repo / 'p.md', '### Task 1: a\n- [ ] a\n')
        self.state = self.tmp / 'state'
        self.patch(flows, 'dirty_snapshot', return_value={})
        self.patch(sessions, 'dirty_snapshot', return_value={})
        self.patch(sessions, 'runner_has_plan_review', return_value=True)
        self.supervisor = self.patch(
            sessions, 'launch_supervisor',
            return_value=types.SimpleNamespace(pid=4242, method='popen'))
        self.patch(runcmd, 'plan_checks')
        self.patch(runcmd, 'place_check')
        self.patch(control, 'check_resume')
        self.patch(control, 'check_work')

    def start(self, flow=None):
        """{command: (error or None, session.json, the sandbox notes)}."""
        base = {'flow': flow, 'cli_args': [], 'max_restarts': 1}
        commands = {
            'plan': (plancmd.cmd_plan,
                     {'desc': 'add caching', 'step': None, 'no_context': True, **base}),
            'plan-review': (plancmd.cmd_plan_review, {'plan': 'p.md', **base}),
            'run': (runcmd.cmd_run, {'plan': 'p.md', 'branch': None, 'worktree_path': None,
                                     'step': None, 'force': False, 'new_worktree': False,
                                     **base})}
        found = {}
        for name, (fn, args) in commands.items():
            capabilities.SANDBOX_RESULTS.clear()
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                try:
                    fn(argparse.Namespace(**args))
                except SystemExit:
                    pass
            result = json.loads(out.getvalue().splitlines()[-1])
            if 'error' in result:
                found[name] = result['error'], None, []
                continue
            sdir = self.state / 'sessions' / result['session']
            notes = [d for d in common.read_jsonl(sdir / 'decisions.jsonl')
                     if d['kind'] == 'note' and 'sandbox check failed' in d['text']]
            found[name] = None, common.read_json(sdir / 'session.json'), notes
            common.write_json(sdir / 'state.json', {'status': 'stopped'})
        return found

    def flow_file(self):
        common.write_json(self.state / 'flows' / FLOW / 'flow.json', {
            'flow': FLOW, 'kind': 'simple', 'state': 'active', 'steps': {}})

    def assertNoted(self, found):
        for command, (error, meta, notes) in found.items():
            self.assertIsNone(error, command)
            self.assertEqual(meta['executor'], 'codex', command)
            note, = notes
            self.assertIn(UBUNTU_ERROR, note['reason'])
            self.assertTrue(all(c in note['reason'] for c in UBUNTU_FIX), note)

    def test_an_existing_flow_starts_with_the_codex_executor(self):
        self.direct(self.CODEX)
        self.flow_file()
        self.assertNoted(self.start(FLOW))

    def test_an_existing_flow_starts_with_the_codex_fallback(self):
        self.direct(self.FALLBACK)
        self.claude = LOGGED_OUT
        self.flow_file()
        found = self.start(FLOW)
        self.assertNoted(found)
        self.assertIn('--codex', found['plan'][1]['argv'])

    def test_a_standalone_flow_is_an_existing_one(self):
        self.direct(self.CODEX)
        sdir = self.state / 'sessions/20261207-120000-plan-abcd'
        common.write_json(sdir / 'session.json', {
            'flow': FLOW, 'kind': 'plan', 'target': 'older work', 'repo': str(self.repo)})
        common.write_json(sdir / 'state.json', {'status': 'stopped'})
        self.assertNoted(self.start(FLOW))

    def test_with_no_flow_and_no_other_agent_nothing_starts(self):
        for name, text, claude in (('the Codex executor', self.CODEX, self.claude),
                                   ('the Codex fallback', self.FALLBACK, LOGGED_OUT)):
            with self.subTest(name):
                self.direct(text)
                self.claude = claude
                for command, (error, _, _) in self.start().items():
                    self.assertIn(UBUNTU_ERROR, error or '', command)
                    self.assertTrue(all(c in error for c in UBUNTU_FIX), error)
                self.supervisor.assert_not_called()

    def test_a_working_claude_needs_no_codex_work(self):
        self.direct()
        for command, (error, meta, notes) in self.start().items():
            self.assertIsNone(error, command)
            self.assertEqual((meta['executor'], notes), ('claude', []), command)
        # the failed review sandbox skips the external review of this run
        self.assertIn('--external-review-tool=none',
                      common.read_json(self.last('run') / 'session.json')['argv'])

    def last(self, kind):
        return sorted((self.state / 'sessions').glob(f'*-{kind}-*'))[-1]

    def test_a_resume_has_no_check(self):
        self.direct(self.CODEX)
        sdir = self.state / 'sessions/20261207-120000-run-abcd'
        common.write_json(sdir / 'session.json', {
            'flow': FLOW, 'kind': 'run', 'target': 'p.md', 'repo': str(self.repo),
            'argv': ['ralphex.windows', 'p.md'], 'cli_args': [], 'executor': 'codex'})
        common.write_json(sdir / 'state.json', {'status': 'stopped'})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            control.cmd_resume(argparse.Namespace(session=sdir.name))
        result = json.loads(out.getvalue().splitlines()[-1])
        self.assertNotIn('error', result)
        new = common.read_json(self.state / 'sessions' / result['session'] / 'session.json')
        self.assertEqual(new['executor'], 'codex')
        self.supervisor.assert_called_once()
        self.assertEqual(self.checks, [])


class SupervisorFallback(Fakes):
    """The restart loop of the supervisor when Claude is gone in the middle of a run."""

    def run_supervisor(self, text='', error='ERROR: claude execution: not logged in\n'):
        self.direct(text)
        sdir = self.tmp / 'state/sessions/20261207-120000-run-abcd'
        common.write_json(sdir / 'session.json', {
            'flow': FLOW, 'kind': 'run', 'target': 'p.md', 'repo': str(self.repo),
            'argv': ['ralphex.windows', '--no-color', 'p.md'], 'executor': 'claude'})
        common.write_json(sdir / 'state.json', {'status': 'starting'})
        codes = [1, 0]

        def attempt(sup):
            sup.buf = error
            return codes.pop(0)

        capabilities.SANDBOX_RESULTS.clear()
        self.paused = []  # (tool, note) of each login pause; the pause itself does not run

        def pause(sup, tool, note=None):
            self.paused.append((tool, note))
            return False

        with mock.patch.object(supervisor.Supervisor, 'attempt', attempt), \
                mock.patch.object(supervisor.Supervisor, 'wait_out_login', pause):
            sup = supervisor.Supervisor(sdir)
            self.addCleanup(sup.log.close)
            sup.run()
        return sup

    def test_a_failed_review_sandbox_does_not_stop_the_switch_to_codex(self):
        self.sandbox = FAILED
        sup = self.run_supervisor()
        self.assertEqual((sup.state['status'], sup.meta['executor']), ('done', 'codex'))
        self.assertIn('--codex', sup.meta['argv'])

    def test_a_failed_sandbox_of_the_work_stops_the_switch(self):
        self.sandbox = FAILED
        sup = self.run_supervisor('codex_sandbox = workspace-write\n')
        self.assertEqual(sup.meta['executor'], 'claude')
        # no other tool takes the work over, so the run waits for the Claude login
        (tool, note), = self.paused
        self.assertEqual(tool, 'claude')
        self.assertIn(UBUNTU_ERROR, note)

    def test_a_refused_claude_with_no_other_tool_ends_the_run(self):
        self.sandbox = FAILED
        sup = self.run_supervisor('codex_sandbox = workspace-write\n',
                                  'ERROR: claude execution: unauthorized\n')
        self.assertEqual((sup.state['status'], sup.state['restarts'], self.paused),
                         ('failed', [], []))
        failed, = [e for e in sup.state['events'] if e['kind'] == 'failed']
        self.assertIn(UBUNTU_ERROR, failed['reason'])


class NoFullAccessAsAFix(unittest.TestCase):
    """No text of setup or of the driver gives `danger-full-access` as a fix."""

    def test_the_driver_names_the_mode_only_where_it_reads_it(self):
        driver = SKILLS / 'autopilot/scripts/autopilot_driver'
        named = [path.name for path in driver.rglob('*.py')
                 if 'danger-full-access' in path.read_text(encoding='utf-8')]
        self.assertEqual(named, ['capabilities.py'])
        for failure in ({'fix': UBUNTU_FIX}, {'fix': []}):
            self.assertNotIn('danger', capabilities.sandbox_advice(failure))
        self.assertNotIn('danger', json.dumps(capabilities.SANDBOX_FIXES))

    def test_a_skill_text_names_the_mode_only_in_a_recipe_or_to_say_no(self):
        recipes = ('config-recipes.md', 'reconfigure.md')  # the settings of the Codex executor
        found = []
        for path in SKILLS.rglob('*.md'):
            if path.name in recipes:
                continue
            lines = path.read_text(encoding='utf-8').splitlines()
            for number, line in enumerate(lines):
                if 'danger-full-access' not in line:
                    continue
                near = ' '.join(lines[max(number - 1, 0):number + 2]).lower()
                found.append(path.name)
                self.assertRegex(near, 'never suggest|no sandbox|no check', f'{path.name}: {line}')
        self.assertIn('tool-check.md', found)

    def test_the_setup_text_shows_the_fix_and_waits(self):
        text = ' '.join((SKILLS / 'autopilot-setup/references/tool-check.md')
                        .read_text(encoding='utf-8').split())
        for part in ('codex sandbox', 'in their order', '"done"', 'check again',
                     'Never suggest `danger-full-access`'):
            self.assertIn(part, text)
        self.assertIn('codex sandbox', (SKILLS / 'autopilot-setup/references/final-check.md')
                      .read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
