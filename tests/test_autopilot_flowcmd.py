"""Autopilot 2: triage (flow kind), the approved epic revision, flow stop, story names and the
inline loop of one chat that is orchestrator and worker at once."""
import os
from pathlib import Path
import subprocess
import sys
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / 'autopilot/skills/autopilot/scripts/autopilot.py'
sys.path.insert(0, str(DRIVER.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from autopilot_driver import common, flowcmd, flows, jobs, sessions, supervisor  # noqa: E402
from test_autopilot_flowwatch import FlowState  # noqa: E402


def git(cwd, *args):
    return subprocess.run(['git', *args], cwd=cwd, check=True, capture_output=True,
                          text=True).stdout.strip()


class LaunchCase(FlowState):
    """A simple flow (self.flow), and start_session with a fake supervisor process."""

    def setUp(self):
        super().setUp()
        self.flow = flows.start_flow('simple', 'add caching', str(self.repo))['flow']
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.repo)
        usable = {'execution': {'usable': True}, 'code_review': {'tool': None, 'usable': True},
                  'codex_executor': {}}
        for name, value in (('require_tools', 'ralphex'), ('review_capability', usable),
                            ('runner_has_plan_review', True)):
            patcher = unittest.mock.patch.object(sessions, name, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        # no test calls a real launchctl or systemd: the launch uses the plain start
        patcher = unittest.mock.patch.dict(os.environ, {jobs.LAUNCH_METHOD_ENV: 'popen'})
        patcher.start()
        self.addCleanup(patcher.stop)


class StopDuringALaunch(LaunchCase):
    """flow stop while start_session prepares or registers its runner."""

    def test_a_supervisor_that_registers_after_a_stop_starts_no_runner(self):
        sdir = self.state / 'sessions' / '20261201-100000-plan-0001'
        sdir.mkdir(parents=True)
        common.write_json(sdir / 'session.json', {
            'kind': 'plan', 'target': 'x', 'repo': str(self.repo), 'argv': ['ralphex'],
            'cli_args': [], 'flow': self.flow, 'executor': 'claude'})
        common.write_json(sdir / 'state.json', {'status': 'starting', 'seq': 0, 'events': []})
        # the launcher was interrupted: it holds no lock, and the stop finds no pid
        self.assertEqual(flowcmd.stop_flow(self.flow)['state'], 'stopped')
        sup = supervisor.Supervisor(sdir)
        self.addCleanup(sup.log.close)
        with unittest.mock.patch.object(sup, 'attempt') as attempt:
            sup.run()
        attempt.assert_not_called()
        state = common.read_json(sdir / 'state.json')
        self.assertEqual(state['status'], 'stopped')
        self.assertIn('is stopped (flow stop)', state['last_error'])


if __name__ == '__main__':
    unittest.main()
