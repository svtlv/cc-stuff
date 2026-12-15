"""The wake-up at a limit reset: the wake record, `flow wake --at`, the wake pass of the watchdog,
the line that a supervisor holds back for it, the wake lines of `flow next` and `flow wake --fire`.

Each test has its own temporary state folder. No test starts a watchdog, types into a terminal or
sends a notification; the `orca` command is a fake script. No test calls a model: the cheap call
of the quota probe is a mock.
"""
import json
from pathlib import Path
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
from autopilot_driver import (  # noqa: E402
    account, common, flows, idlewake, quota, wake, wakecmd, wakeplan, watchdog)
from test_autopilot_flowwatch import FlowState  # noqa: E402


class WakeFlow(FlowState):
    """A flow, a reset in one hour, and a watchdog start that only records its call."""

    def setUp(self):
        super().setUp()
        self.flow = flows.start_flow('simple', 'add caching', str(self.repo))['flow']
        self.reset = int(time.time()) + 3600
        self.at = self.reset + wakeplan.MARGIN_S
        patcher = mock.patch.object(wakeplan.watchdogjob, 'session_start')
        self.watchdog = patcher.start()
        self.addCleanup(patcher.stop)

    def limited(self, name, resets_at=None, tool='claude', status='running', since=1000,
                handled_by=None, **meta):
        sdir = self.make_session(self.flow, name, status=status, **meta)
        st = common.read_json(sdir / 'state.json')
        st['limit'] = {'tool': tool, 'since': since, 'resets_at': resets_at,
                       **({'handled_by': handled_by} if handled_by else {})}
        common.write_json(sdir / 'state.json', st)
        return sdir

    def handed_over(self, name='s1', resets_at=None, **meta):
        """A session that ended on a long limit: it keeps its episode."""
        return self.limited(name, resets_at or self.reset, status='failed', handled_by='agent',
                            **meta)

    def record(self):
        return wakeplan.read(self.flow)

    def decisions(self):
        lines = common.read_jsonl(common.flow_dir(self.flow) / 'decisions.jsonl')
        return [d for d in lines if d.get('kind') == 'wake']


class PassCase(WakeFlow):
    """The wake pass with the time that the test gives; the line goes into self.sent. The wake-up of
    an idle flow is off: test_autopilot_idlewake.py has its tests."""

    def setUp(self):
        super().setUp()
        self.sent = []

        def deliver(record, text, notice):
            self.sent.append((text, notice))
            return wake.NOTIFIED, None
        for module, name, new in ((wakeplan, 'wake_mode', lambda: 'type'),
                                  (wakeplan, 'deliver', deliver),
                                  (idlewake, 'wake_mode', lambda: 'off')):
            patcher = mock.patch.object(module, name, new)
            patcher.start()
            self.addCleanup(patcher.stop)

    def tick(self, t):
        """(action, reason, work) of the pass at t for the flow, or None."""
        sessions = watchdog.load_sessions().values()
        return wakeplan.watch_pass(t, sessions, watchdog.flow_finished).get(self.flow)

    def work(self, t, skip=()):
        sessions = watchdog.load_sessions().values()
        return wakeplan.has_work(t, sessions, watchdog.flow_finished, skip)


class WhichLimit(PassCase):
    """The episodes that the pass arms from."""

    def armed(self, t=None):
        self.tick(self.reset - 600 if t is None else t)
        record = self.record() or {}
        return record.get('reset'), record.get('session')

    def test_of_passed_resets_the_last_one_covers_the_others(self):
        t = self.reset + 7200
        self.limited('s1', self.reset, step='1')
        self.limited('s2', self.reset + 3600, step='2')
        self.assertEqual(self.armed(t), (self.reset + 3600, 's2'))
        self.assertTrue(wakeplan.take(self.flow, t + 60))
        self.assertIsNone(self.tick(t + 120))
        self.assertFalse(self.work(t + 120))

    def test_the_disk_record_gives_a_missing_reset_with_no_process(self):
        home = self.state.parent / 'claude-home'
        transcript = home / 'projects' / 'p' / 't.jsonl'
        transcript.parent.mkdir(parents=True)
        transcript.write_text(json.dumps({
            'timestamp': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
            'rate_limit_info': {'status': 'rejected', 'resetsAt': self.reset}}) + '\n',
            encoding='utf-8')
        self.limited('s1', None, account=account.current({'CLAUDE_CONFIG_DIR': str(home)}))
        with mock.patch.object(quota, 'run_call') as model, \
                mock.patch.object(common, 'run_quiet') as command:
            self.assertEqual(self.armed(), (self.reset, 's1'))
        model.assert_not_called()
        command.assert_not_called()
        self.assertEqual(self.record()['at'], self.at)


class FireCase(WakeFlow):
    """A due wake-up of one limit episode; the quota probe runs, its model call is a mock."""

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(quota, 'run_call', return_value=(0, ''))
        self.model = patcher.start()
        self.addCleanup(patcher.stop)

    def episode(self, reset, name='s1', tool='claude'):
        sdir = self.handed_over(name, reset)
        st = common.read_json(sdir / 'state.json')
        st['limit'].update(account=account.current(), tool=tool)
        common.write_json(sdir / 'state.json', st)

    def due(self, ago=60, **change):
        """Arm a wake-up whose time passed `ago` seconds ago."""
        wakeplan.arm(self.flow, int(time.time()) - ago, 'usage limit')
        if change:
            wakeplan.write(self.flow, dict(self.record(), **change))
        return self.record()

    def files(self):
        folder = common.flow_dir(self.flow)
        return [(folder / name).read_bytes() for name in ('wake.json', 'decisions.jsonl', 'flow.json')]

    def probe(self, status='free', resets_at=None, **more):
        """A quota answer in place of the probe."""
        answer = {'status': status, 'cli': 'claude', 'resets_at': resets_at,
                  'source': 'limit-episode', 'error': None, **more}
        patcher = mock.patch.object(quota, 'probe', return_value=answer)
        found = patcher.start()
        self.addCleanup(patcher.stop)
        return found


class FireLimited(FireCase):

    def test_a_limit_with_no_reset_time_tries_again_later(self):
        self.due()
        self.probe(status='limited', source='model-call')
        out = wakecmd.fire(self.flow)
        record = self.record()
        self.assertAlmostEqual(record['at'], time.time() + wakeplan.RETRY_S, delta=60)
        self.assertIsNone(out['limited']['reset_iso'])
        self.assertIn('reset time unknown', wakecmd.fire_text(out))
        before = self.files()
        wakecmd.fire(self.flow)
        self.assertEqual(self.files(), before)


class TimeText(unittest.TestCase):

    def test_a_bad_text_is_no_time(self):
        milliseconds = str(int(time.time() * 1000))
        for text in (None, '', 'soon', '3pm', '15:30', '1530', 'nan', 'inf', '-1', milliseconds,
                     '2026-13-01T00:00:00'):
            with self.subTest(text=text):
                self.assertIsNone(wakecmd.parse_time(text))


if __name__ == '__main__':
    unittest.main()
