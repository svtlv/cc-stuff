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
from test_autopilot_setupcheck import FakeTools  # noqa: E402

UBUNTU_ERROR = 'bwrap: loopback: Failed RTM_NEWADDR: Operation not permitted'
UBUNTU_FIX = [
    'sudo apt install -y bubblewrap apparmor-profiles',
    'sudo install -m 0644 /usr/share/apparmor/extra-profiles/bwrap-userns-restrict '
    '/etc/apparmor.d/',
    'sudo apparmor_parser -r /etc/apparmor.d/bwrap-userns-restrict']
FAILED = (1, f'starting the sandbox\n{UBUNTU_ERROR}')
FLOW = 'flow-20261207-120000-abcd'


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


class DoctorSandbox(SandboxFakes, DoctorCase):
    def advised(self, items, name):
        found, = [item for item in items if item['item'] == name]
        return found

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

    def assertNoted(self, found):
        for command, (error, meta, notes) in found.items():
            self.assertIsNone(error, command)
            self.assertEqual(meta['executor'], 'codex', command)
            note, = notes
            self.assertIn(UBUNTU_ERROR, note['reason'])
            self.assertTrue(all(c in note['reason'] for c in UBUNTU_FIX), note)

    def test_a_standalone_flow_is_an_existing_one(self):
        self.direct(self.CODEX)
        sdir = self.state / 'sessions/20261207-120000-plan-abcd'
        common.write_json(sdir / 'session.json', {
            'flow': FLOW, 'kind': 'plan', 'target': 'older work', 'repo': str(self.repo)})
        common.write_json(sdir / 'state.json', {'status': 'stopped'})
        self.assertNoted(self.start(FLOW))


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

    def test_a_refused_claude_with_no_other_tool_ends_the_run(self):
        self.sandbox = FAILED
        sup = self.run_supervisor('codex_sandbox = workspace-write\n',
                                  'ERROR: claude execution: unauthorized\n')
        self.assertEqual((sup.state['status'], sup.state['restarts'], self.paused),
                         ('failed', [], []))
        failed, = [e for e in sup.state['events'] if e['kind'] == 'failed']
        self.assertIn(UBUNTU_ERROR, failed['reason'])


if __name__ == '__main__':
    unittest.main()
