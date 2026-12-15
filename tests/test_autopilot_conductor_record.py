"""Story 4: the key `driver_steps` and the conductor record of a flow (`conductrec`).

Each test has its own temporary state folder, home and config files. No test starts a conductor,
a runner or a watchdog; the dead conductor is a short Python process that has exited.
"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
from autopilot_driver import common, conductrec, flowdone, flows, simplestory  # noqa: E402

FLOW = 'flow-20261210-040000-abcd'


def dead_pid():
    """The pid of a process that has exited."""
    proc = subprocess.Popen([sys.executable, '-c', 'pass'])
    proc.wait()
    return proc.pid


class TempCase(unittest.TestCase):
    """A temporary state folder, home, global config and repository folder."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='ap-conductrec-')).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.state, self.repo, self.home = (self.tmp / n for n in ('state', 'repo', 'home'))
        for folder in (self.state, self.repo, self.home):
            folder.mkdir()
        self.global_config = self.tmp / 'autopilot.config'
        env = mock.patch.dict(os.environ, {
            'AUTOPILOT_STATE_DIR': str(self.state), 'HOME': str(self.home),
            'USERPROFILE': str(self.home), 'AUTOPILOT_CONFIG': str(self.global_config),
            'AUTOPILOT_LAUNCH_METHOD': 'popen'})
        env.start()
        self.addCleanup(env.stop)
        root = mock.patch.object(common, 'git_root', side_effect=lambda *a: str(self.repo))
        root.start()
        self.addCleanup(root.stop)

    def make_flow(self, flow=FLOW, kind='complex', state='active', **fields):
        common.write_json(common.flow_dir(flow, create=True) / 'flow.json',
                          {'flow': flow, 'kind': kind, 'state': state, 'stage': 'design',
                           'repo': str(self.repo), **fields})
        return flow


class RestartDue(TempCase):
    """restart_due: the test of the watchdog pass (Task 5)."""

    def setUp(self):
        super().setUp()
        self.make_flow()
        self.dead = dead_pid()

    def record(self, state, pid=None):
        conductrec.update(FLOW, state=state, pid=self.dead if pid is None else pid,
                          token=None)


class SimpleFlow(TempCase):
    """A SIMPLE flow (Story 15): its conductor has work until the flow is closed."""

    record = RestartDue.record

    def setUp(self):
        super().setUp()
        self.dead = dead_pid()
        self.global_config.write_text('driver_steps = on\n', encoding='utf-8')

    def simple(self, **fields):
        """The simple flow with these fields; (its flow.json, whether it is finished)."""
        self.make_flow(kind='simple', **fields)
        info = flows.load_flow(FLOW)
        return info, flowdone.flow_finished(info)

    def test_the_kind_test_and_the_reason_of_an_idle_flow(self):
        for info, simple, reason in (
                (None, False, 'unknown flow'), ({'kind': 'simple'}, True, None),
                ({'kind': 'complex'}, False, None),
                ({'kind': flows.PENDING}, False, 'the flow is pending, not simple or complex'),
                ({'kind': 'simple', 'state': 'stopping'}, True, 'the flow is stopping')):
            with self.subTest(info=info):
                self.assertIs(simplestory.is_simple(info), simple)
                self.assertEqual(simplestory.idle_reason(info), reason)
        self.global_config.write_text('driver_steps = off\n', encoding='utf-8')
        self.assertEqual(simplestory.idle_reason({'kind': 'simple'}), 'driver_steps is off')


class VirtualStory(TempCase):
    """The helpers of `simplestory` that take a story of an epic or the one of a SIMPLE flow."""

    PLAN = 'docs/plans/20261211-cache.md'

    def setUp(self):
        super().setUp()
        self.wt = self.tmp / 'run-worktree'
        self.make_flow(kind='simple', steps={})

    def info(self, **fields):
        """The flow.json of the simple flow with these fields."""
        self.make_flow(kind='simple', steps={}, **fields)
        return flows.load_flow(FLOW)

    def with_run(self, **fields):
        self.wt.mkdir(exist_ok=True)
        return self.info(run={'path': str(self.wt), 'branch': 'cache', 'base': 'master'}, **fields)

    @staticmethod
    def put(folder, rel):
        path = Path(folder) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('# Plan\n', encoding='utf-8')
        return path

    def test_a_given_plan_outside_the_repository(self):
        given = self.put(self.tmp / 'notes', 'plan.md')
        info = self.with_run(plan=str(given))
        self.assertEqual(simplestory.plan_path(info), given)
        given.unlink()
        self.assertIsNone(simplestory.plan_path(info))
        archived = self.put(self.tmp / 'notes', 'completed/plan.md')
        self.assertEqual(simplestory.plan_path(info), archived)


if __name__ == '__main__':
    unittest.main()
