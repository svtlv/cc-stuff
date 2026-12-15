"""The wake-up of an idle flow (idlewake): work is left, but no chat watches and nothing runs.

The clock, the network check and the wake target are fakes. No test starts a watchdog, opens a
connection, types into a terminal or sends a notification.
"""
from pathlib import Path
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
from autopilot_driver import (  # noqa: E402
    common, flowdone, flows, idlewake, netwait, wake, wakeplan, watchdog)
from test_autopilot_flowwatch import FlowState  # noqa: E402

MIN, HOUR, DAY = 60, 3600, 24 * 3600
CHECK = watchdog.CHECK_S
CLAUDE, CODEX = 'https://api.anthropic.com', 'https://api.openai.com'


class IdleCase(FlowState):
    """A flow, a clock (self.t), the network check (self.online) and the lines (self.sent)."""

    def setUp(self):
        super().setUp()
        self.flow = flows.start_flow('simple', 'add caching', str(self.repo))['flow']
        self.t = common.now()
        self.sent = []

        def deliver(record, text, notice):
            self.sent.append((self.t, record.get('flow'), text, notice))
            return wake.NOTIFIED, None
        self.online = mock.Mock(return_value=True)
        self.deliver = mock.Mock(side_effect=deliver)
        for target, name, new in ((idlewake, 'wake_mode', lambda: 'type'),
                                  (idlewake, 'deliver', self.deliver),
                                  (wakeplan, 'wake_mode', lambda: 'type'),
                                  (wakeplan, 'deliver', self.deliver),
                                  (netwait, 'online', self.online),
                                  # the time of the last action must be the one of the test
                                  (common, 'now', lambda: self.t),
                                  (flows, 'now', lambda: self.t),
                                  (flowdone, 'now', lambda: self.t)):
            patcher = mock.patch.object(target, name, new)
            patcher.start()
            self.addCleanup(patcher.stop)

    def check(self, flow=None):
        """(action, reason, work) of the pass now, or None."""
        found = idlewake.watch_pass(self.t, list(watchdog.load_sessions().values()))
        return found.get(flow or self.flow)

    def work(self, skip=()):
        return idlewake.has_work(self.t, list(watchdog.load_sessions().values()), skip)

    def checks(self, seconds):
        """The checks of this time, the first one now; what the last one found."""
        end, found = self.t + seconds, self.check()
        while self.t < end:
            self.t += CHECK
            found = self.check()
        return found

    def lines(self, since):
        """The times of the lines, in seconds after `since`."""
        return [round(t - since) for t, *_ in self.sent]

    def assert_idle(self):
        """The flow gets its lines, the first one 10 minutes from now."""
        self.sent.clear()
        start = self.t
        self.checks(10 * MIN - CHECK)
        self.assertEqual(self.sent, [])
        self.checks(2 * CHECK)
        self.assertEqual(self.lines(start), [10 * MIN])

    def lease(self, **lease):
        common.write_json(common.flow_dir(self.flow) / 'watcher.json', lease)

    def end_watch(self):
        self.lease(pid=None, ended=self.t)

    def ended_session(self, name='s1', status='done', **meta):
        meta.setdefault('created', self.t)
        return self.make_session(self.flow, name, status=status, started=self.t, **meta)


class WorkLeft(IdleCase):
    """The flows that get a line: no final report covers their work."""

    def report(self):
        self.t += MIN
        flowdone.mark_flow(self.flow)
        self.t += MIN

    def claim(self, stage='plan', worker='simple-1'):
        flows.claim(self.flow, worker, stage)

    def test_new_work_after_the_report(self):
        for name, new in (('a claim', self.claim),
                          ('the same claim again', self.claim),
                          ('a session', self.ended_session)):
            with self.subTest(name):
                self.report()
                self.assertFalse(self.work())
                new()
                self.assertTrue(self.work())
                self.assert_idle()
                self.end_watch()


if __name__ == '__main__':
    unittest.main()
