"""The state `done` of a flow: what sets it, what opens the flow again, and what stays quiet.

Each test has its own temporary state folder. No test starts a watchdog or a runner, types into a
terminal or sends a notification; `gh` is a fake script.
"""
from pathlib import Path
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
from autopilot_driver import common, flowdone, flows, wake, wakecmd, wakeplan  # noqa: E402
from autopilot_driver.supervisor import attention  # noqa: E402
import test_autopilot_wake as wakes  # noqa: E402
from test_autopilot_flowwatch import FlowState  # noqa: E402

SID = '20261201-100000-run-aaaa'
PR = 'https://github.com/o/r/pull/7'


def finish(flow):
    with flows.edit_flow(flow) as info:
        info['state'] = flows.DONE


class Finished(unittest.TestCase):
    """flow_finished: the test of the watchdog."""

    SIMPLE = {'kind': 'simple', 'state': 'active', 'publish': {'pr': PR}}
    COMPLEX = {'kind': 'complex', 'state': 'active', 'epic': {'pr': PR},
               'steps': {'1': {'state': 'done'}, '2': {'state': 'failed'}}}

    def test_an_older_flow_with_its_publish_is_finished_until_a_run_opens_it(self):
        for info in (self.SIMPLE, self.COMPLEX):
            with self.subTest(info['kind']):
                self.assertTrue(flowdone.flow_finished(info))
                self.assertFalse(flowdone.flow_finished(dict(info, reopened=1.0)))


class Supervisor(FlowState):
    """The line that a supervisor sends to the chat while no chat watches the flow."""

    def setUp(self):
        super().setUp()
        self.flow = flows.start_flow('complex', 'build it', str(self.repo))['flow']
        self.lines = []

        def deliver(record, text, notice):
            self.lines.append(text)
            return wake.NOTIFIED, None
        for name, new in (('wake_mode', lambda: 'type'), ('deliver', deliver)):
            patcher = mock.patch.object(attention, name, new)
            patcher.start()
            self.addCleanup(patcher.stop)

    def supervisor(self, status='done', **state):
        """The supervisor of a session that waits long enough for its line."""
        sup = attention.AttentionMixin()
        sup.sdir = self.make_session(self.flow, SID, step='1', owner='chat-1', status=status)
        sup.meta = common.read_json(sup.sdir / 'session.json')
        sup.state = dict(common.read_json(sup.sdir / 'state.json'), **state)
        sup.unwritable, sup.save, sup.event = False, lambda: None, lambda kind, **kw: None
        sup.unwatched_since = common.now() - 3600
        return sup

    def test_a_lingering_supervisor_ends_when_the_flow_is_done(self):
        sup, sleeps = self.supervisor(), []

        def sleep(seconds):
            sleeps.append(seconds)
            finish(self.flow)
        with mock.patch.object(attention, 'time', types.SimpleNamespace(sleep=sleep)):
            sup.linger()
            self.assertEqual((len(self.lines), len(sleeps)), (1, 1))  # the line of an active flow
            sup.wake_checked = sup.woke_at = 0
            sup.linger()
        self.assertEqual((len(self.lines), len(sleeps)), (1, 1))


class WakeUp(wakes.PassCase):
    """The wake-up at a limit reset."""

    def test_a_done_flow_cancels_it_and_arms_none(self):
        self.handed_over()
        wakeplan.arm(self.flow, self.at, 'usage limit')
        finish(self.flow)
        self.assertFalse(self.work(self.at))
        self.assertEqual(self.tick(self.at)[0], wakeplan.CANCELLED)
        self.assertEqual((self.sent, self.record()['at']), ([], None))
        with self.assertRaisesRegex(flows.FlowError, 'done'):
            wakeplan.arm(self.flow, self.at, 'usage limit')
        out = wakecmd.fire(self.flow)
        self.assertFalse(out['fired'])


if __name__ == '__main__':
    unittest.main()
