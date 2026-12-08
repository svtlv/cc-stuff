"""The wake-up at a limit reset: the wake record and `flow wake --at`.

Each test has its own temporary state folder. No test starts a watchdog or sends a line.
"""
from pathlib import Path
import subprocess
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
from autopilot_driver import (  # noqa: E402
    account, common, flows, journal, mirror, wakecmd, wakeplan)
from test_autopilot_flowwatch import DRIVER, FlowState  # noqa: E402


class Killed(BaseException):
    """Stands for a kill at a crash point: no code of the driver catches it."""


def kill_at(point):
    def crash(name):
        if name == point:
            raise Killed(name)
    return mock.patch.object(common, 'crash_point', crash)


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

    def limited(self, name, resets_at=None, tool='claude', status='running', since=1000):
        sdir = self.make_session(self.flow, name, status=status)
        st = common.read_json(sdir / 'state.json')
        st['limit'] = {'tool': tool, 'since': since, 'resets_at': resets_at}
        common.write_json(sdir / 'state.json', st)

    def record(self):
        return wakeplan.read(self.flow)

    def decisions(self):
        lines = common.read_jsonl(common.flow_dir(self.flow) / 'decisions.jsonl')
        return [d for d in lines if d.get('kind') == 'wake']

    def open_journals(self):
        return journal.open_ops(common.flow_dir(self.flow) / 'ops', 'wake')


class Arm(WakeFlow):

    def test_the_record_and_the_decision_of_an_armed_wake_up(self):
        self.limited('s1', self.reset)
        record, changed = wakeplan.arm(self.flow, self.at, 'usage limit')
        self.assertTrue(changed)
        self.assertEqual(record, self.record())
        self.assertAlmostEqual(record.pop('armed'), time.time(), delta=60)
        self.assertEqual(record, {
            'at': self.at, 'reset': self.reset, 'reason': 'usage limit', 'by': 'chat',
            'account': account.current(), 'cli': 'claude', 'session': 's1', 'sends': [],
            'taken': None, 'fired': None, 'handled': []})
        [line] = self.decisions()
        self.assertEqual((line['by'], line['reason'], line['at']),
                         ('agent', 'usage limit', self.at))
        self.assertIn(time.strftime('%H:%M', time.localtime(self.at)), line['text'])
        self.assertEqual(self.open_journals(), [])
        self.watchdog.assert_called_once_with(common.flow_dir(self.flow))

    def test_the_same_time_again_changes_nothing(self):
        wakeplan.arm(self.flow, self.at, 'usage limit')
        folder = common.flow_dir(self.flow)
        before = [(folder / name).read_bytes() for name in ('wake.json', 'decisions.jsonl')]
        record, changed = wakeplan.arm(self.flow, self.at, 'another reason')
        self.assertFalse(changed)
        self.assertEqual(record['reason'], 'usage limit')
        self.assertEqual(
            [(folder / name).read_bytes() for name in ('wake.json', 'decisions.jsonl')], before)
        self.assertEqual(self.open_journals(), [])
        self.assertEqual(self.watchdog.call_count, 2)  # it still waits: it needs the watchdog

    def test_another_time_replaces_the_record_and_keeps_the_settled_resets(self):
        wakeplan.arm(self.flow, self.at, 'usage limit')
        wakeplan.write(self.flow, dict(self.record(), handled=[111], taken=5))
        record, changed = wakeplan.arm(self.flow, self.at + 600, 'a later reset')
        self.assertTrue(changed)
        self.assertEqual((record['at'], record['taken'], record['handled']),
                         (self.at + 600, None, [111]))
        self.assertEqual([d['at'] for d in self.decisions()], [self.at, self.at + 600])

    def test_a_cancelled_record_takes_the_same_time_again_with_its_own_decision(self):
        wakeplan.arm(self.flow, self.at, 'usage limit')
        wakeplan.write(self.flow, dict(self.record(), at=None))
        with mock.patch.object(common, 'now', lambda: self.reset + 1.0):
            _, changed = wakeplan.arm(self.flow, self.at, 'usage limit')
        self.assertTrue(changed)
        self.assertEqual(len(self.decisions()), 2)

    def test_a_taken_wake_up_starts_no_watchdog(self):
        wakeplan.arm(self.flow, self.at, 'usage limit')
        wakeplan.write(self.flow, dict(self.record(), taken=self.at))
        self.watchdog.reset_mock()
        _, changed = wakeplan.arm(self.flow, self.at, 'usage limit')
        self.assertFalse(changed)
        self.watchdog.assert_not_called()

    def test_a_stopped_or_unknown_flow_arms_nothing(self):
        for state in flows.STOP_STATES:
            with flows.edit_flow(self.flow) as info:
                info['state'] = state
            with self.subTest(state=state), self.assertRaisesRegex(flows.FlowError, state):
                wakeplan.arm(self.flow, self.at, 'usage limit')
        with self.assertRaisesRegex(flows.FlowError, 'unknown flow'):
            wakeplan.arm('flow-20990101-000000-0000', self.at, 'usage limit')
        self.assertIsNone(self.record())
        self.assertEqual(self.decisions(), [])
        self.watchdog.assert_not_called()

    def test_the_mirror_keeps_the_record(self):
        self.assertIn('wake.json', mirror.MIRRORED['flows'][1])


class Episode(WakeFlow):
    """The limit episode that gives `reset`, `cli` and `session`."""

    def armed(self, at=None):
        record, _ = wakeplan.arm(self.flow, at or self.at, 'usage limit')
        return record['reset'], record['cli'], record['session']

    def test_the_last_reset_up_to_the_wake_time_wins(self):
        self.limited('s1', self.reset, tool='codex')
        self.limited('s2', self.reset - 900)
        self.limited('s3', self.reset + 7200)
        self.limited('s4', self.reset + 60, status='done')
        self.assertEqual(self.armed(), (self.reset, 'codex', 's1'))

    def test_of_equal_resets_the_newer_session_wins(self):
        self.limited('s1', self.reset, status='failed')
        self.limited('s2', self.reset)
        self.assertEqual(self.armed(), (self.reset, 'claude', 's2'))

    def test_with_no_reset_up_to_the_wake_time_the_newest_episode_gives_the_tool(self):
        self.limited('s1', None, since=2000, tool='codex')
        self.limited('s2', self.reset + 7200, since=1000)
        self.assertEqual(self.armed(), (self.at - wakeplan.MARGIN_S, 'codex', 's1'))

    def test_with_no_episode_the_reset_is_the_wake_time_minus_the_margin(self):
        self.make_session(self.flow, 's1')
        self.assertEqual(self.armed(), (self.reset, None, None))

    def test_an_unknown_tool_is_no_tool(self):
        self.limited('s1', self.reset, tool=None)
        self.assertEqual(self.armed(), (self.reset, None, 's1'))


class Take(WakeFlow):

    def test_a_watch_from_the_wake_time_on_takes_it_once(self):
        wakeplan.arm(self.flow, self.at, 'usage limit')
        self.assertTrue(wakeplan.pending(self.record()))
        self.assertFalse(wakeplan.due(self.record(), self.at - 1))
        self.assertTrue(wakeplan.due(self.record(), self.at))
        self.assertIsNone(wakeplan.take(self.flow, self.at - 1))  # an old watch
        self.assertIsNone(self.record()['taken'])
        taken = wakeplan.take(self.flow, self.at)
        self.assertEqual(taken, self.record())
        self.assertTrue(taken['taken'])
        self.assertEqual(taken['handled'], [self.reset])
        self.assertFalse(wakeplan.pending(taken))
        self.assertIsNone(wakeplan.take(self.flow, self.at + 60))

    def test_no_record_and_a_fired_one_are_not_due(self):
        self.assertIsNone(wakeplan.take(self.flow, self.at))
        self.assertFalse(wakeplan.pending(None))
        self.assertFalse(wakeplan.due({'at': self.at, 'fired': 1}, self.at))
        self.assertFalse(wakeplan.due({'at': None}, self.at))


class AfterAKill(WakeFlow):
    """A kill at each point of the operation, then the same command again."""

    def test_the_rerun_ends_with_one_record_and_one_decision(self):
        for point in journal.crash_points('wake', wakeplan.STEPS):
            with self.subTest(point=point):
                flow = self.flow = flows.start_flow('simple', point, str(self.repo))['flow']
                with kill_at(point), self.assertRaises(Killed):
                    wakeplan.arm(flow, self.at, 'usage limit')
                record, _ = wakeplan.arm(flow, self.at, 'usage limit')
                self.assertEqual((record['at'], record['reason']), (self.at, 'usage limit'))
                self.assertEqual(len(self.decisions()), 1)
                self.assertEqual(self.open_journals(), [])

    def test_a_rerun_does_not_undo_a_take_that_came_between(self):
        with kill_at('wake.record.done'), self.assertRaises(Killed):
            wakeplan.arm(self.flow, self.at, 'usage limit')
        with kill_at('wake.log.before'), self.assertRaises(Killed):
            wakeplan.arm(self.flow, self.at, 'usage limit')
        self.assertTrue(wakeplan.take(self.flow, self.at))
        record, _ = wakeplan.arm(self.flow, self.at, 'usage limit')
        self.assertTrue(record['taken'])
        self.assertEqual(len(self.decisions()), 1)

    def test_another_time_after_a_kill_logs_both_wake_ups(self):
        # the record is written, with and without the marker of its step
        for point in ('wake.record.done', 'wake.log.before'):
            with self.subTest(point=point):
                self.flow = flows.start_flow('simple', point, str(self.repo))['flow']
                with kill_at(point), self.assertRaises(Killed):
                    wakeplan.arm(self.flow, self.at, 'usage limit')
                record, _ = wakeplan.arm(self.flow, self.at + 600, 'usage limit')
                self.assertEqual(record['at'], self.at + 600)
                self.assertEqual([d['at'] for d in self.decisions()], [self.at, self.at + 600])
                self.assertEqual(self.open_journals(), [])

    def test_a_killed_command_ends_its_work_on_the_next_run(self):
        command = [sys.executable, str(DRIVER), 'flow', 'wake', '--flow', self.flow,
                   '--at', str(self.at)]
        env = dict(self.env, AUTOPILOT_LOCK_STALE='1')
        killed = subprocess.run(command, cwd=self.repo, capture_output=True, timeout=60,
                                env=dict(env, AUTOPILOT_CRASH_AT='wake.record.done'))
        self.assertEqual(killed.returncode, 137, killed.stderr)
        self.assertEqual(self.decisions(), [])
        out = self.ap('flow', 'wake', '--flow', self.flow, '--at', str(self.at), env=env)
        self.assertEqual((out['at'], out['pending']), (self.at, True))
        self.assertEqual(len(self.decisions()), 1)
        self.assertEqual(self.open_journals(), [])


class Command(WakeFlow):

    def test_the_command_arms_once(self):
        self.limited('s1', self.reset)
        when = wakecmd.local_iso(self.at)
        out = self.ap('flow', 'wake', '--flow', self.flow, '--at', when, '--reason', ' 5h\nlimit ')
        self.assertEqual(out, {
            'flow': self.flow, 'changed': True, 'pending': True, 'at': self.at, 'at_iso': when,
            'reset': self.reset, 'reason': '5h limit', 'cli': 'claude', 'session': 's1'})
        again = self.ap('flow', 'wake', '--flow', self.flow, '--at', str(self.at))
        self.assertEqual((again['changed'], again['at']), (False, self.at))
        self.assertEqual(len(self.decisions()), 1)

    def test_a_bad_time_ends_with_an_error_and_no_record(self):
        code, out = self.ap('flow', 'wake', '--flow', self.flow, '--at', '3pm', ok=False)
        self.assertEqual(code, 1)
        self.assertIn("bad time '3pm'", out['error'])
        self.assertIsNone(self.record())

    def test_the_default_reason(self):
        self.assertEqual(wakecmd.arm(self.flow, str(self.at))['reason'], 'usage limit')


class TimeText(unittest.TestCase):

    def test_epoch_seconds_and_iso_text(self):
        at = int(time.time()) + 3600
        utc = time.strftime('%Y-%m-%dT%H:%M:%S', time.gmtime(at))
        local = time.strftime('%Y-%m-%dT%H:%M:%S', time.localtime(at))
        for text in (str(at), f' {at}.9 ', f'{utc}Z', f'{utc}+00:00', local):
            with self.subTest(text=text):
                self.assertEqual(wakecmd.parse_time(text), at)

    def test_a_bad_text_is_no_time(self):
        milliseconds = str(int(time.time() * 1000))
        for text in (None, '', 'soon', '3pm', '15:30', '1530', 'nan', 'inf', '-1', milliseconds,
                     '2026-13-01T00:00:00'):
            with self.subTest(text=text):
                self.assertIsNone(wakecmd.parse_time(text))


if __name__ == '__main__':
    unittest.main()
