"""The wake-up at a limit reset: the wake record, `flow wake --at`, the wake pass of the watchdog
and the line that a supervisor holds back for it.

Each test has its own temporary state folder. No test starts a watchdog, types into a terminal or
sends a notification; the `orca` command is a fake script.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
from autopilot_driver import (  # noqa: E402
    account, common, flows, journal, mirror, quota, wake, wakecmd, wakeplan, watchdog)
from autopilot_driver.supervisor import attention  # noqa: E402
from autopilot_driver.supervisor.attention import AttentionMixin  # noqa: E402
from test_autopilot_flowwatch import DRIVER, FlowState, TAB  # noqa: E402
from test_autopilot_wake_targets import FakeOrca  # noqa: E402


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


class PassCase(WakeFlow):
    """The wake pass with the time that the test gives; the line goes into self.sent."""

    def setUp(self):
        super().setUp()
        self.sent = []

        def deliver(record, text, notice):
            self.sent.append((text, notice))
            return wake.NOTIFIED, None
        for name, new in (('wake_mode', lambda: 'type'), ('deliver', deliver)):
            patcher = mock.patch.object(wakeplan, name, new)
            patcher.start()
            self.addCleanup(patcher.stop)

    def tick(self, t):
        """(action, reason, work) of the pass at t for the flow, or None."""
        sessions = watchdog.load_sessions().values()
        return wakeplan.watch_pass(t, sessions, watchdog.flow_finished).get(self.flow)

    def work(self, t, skip=()):
        sessions = watchdog.load_sessions().values()
        return wakeplan.has_work(t, sessions, watchdog.flow_finished, skip)


class AtTheReset(PassCase):

    def test_it_arms_from_the_open_episode_and_sends_at_its_time(self):
        self.limited('s1', self.reset)
        self.assertTrue(self.work(self.reset - 600))
        self.assertIsNone(self.record())  # the work check changes nothing
        self.assertEqual(self.tick(self.reset - 600)[::2], (wakeplan.WAIT, True))
        record = self.record()
        self.assertEqual(
            (record['at'], record['reset'], record['by'], record['cli'], record['session']),
            (self.at, self.reset, 'watchdog', 'claude', 's1'))
        [line] = self.decisions()
        self.assertEqual((line['by'], line['at']), ('autopilot', self.at))
        self.assertEqual(self.tick(self.at - 1)[0], wakeplan.WAIT)
        self.assertEqual(self.sent, [])
        action, reason, work = self.tick(self.at)
        self.assertEqual((action, work), (wakeplan.SENT, True))
        self.assertIn('line 1 of 4', reason)
        self.assertEqual(self.sent, [(
            f'autopilot: wake flow {self.flow} (the reset time of its usage limit passed): run '
            f'flow wake --flow {self.flow} --fire, then flow next --flow {self.flow}',
            f'flow {self.flow}: its usage limit reset. Open the chat that runs it.')])
        self.assertEqual(self.tick(self.at + 120)[0], wakeplan.WAIT)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(len(self.decisions()), 1)
        self.watchdog.assert_not_called()  # the watchdog arms: it needs no start

    def test_the_line_comes_again_each_30_minutes_three_times_and_no_more(self):
        self.handed_over()
        self.tick(self.reset)
        sent_at = []
        for t in range(self.at, self.at + 6 * 3600, watchdog.CHECK_S):
            before = len(self.sent)
            self.tick(t)
            if len(self.sent) > before:
                sent_at.append(t - self.at)
        self.assertEqual(sent_at, [0, 1800, 3600, 5400])
        record = self.record()
        self.assertEqual((len(record['sends']), record['handled'], record['taken']),
                         (4, [self.reset], None))
        self.assertIsNone(self.tick(self.at + 7 * 3600))  # the episode stays, the reset is settled
        self.assertFalse(self.work(self.at + 7 * 3600))
        self.assertEqual(len(self.decisions()), 1)

    def test_a_chat_that_takes_it_gets_no_further_line(self):
        self.handed_over()
        wakeplan.arm(self.flow, self.at, 'usage limit')
        self.tick(self.at)
        self.assertTrue(wakeplan.take(self.flow, self.at + 60))
        self.assertIsNone(self.tick(self.at + 3600))
        self.assertEqual((len(self.sent), self.record()['handled']), (1, [self.reset]))

    def test_the_wake_up_of_the_chat_stays(self):
        self.limited('s1', self.reset)
        wakeplan.arm(self.flow, self.at + 600, 'usage limit')
        self.assertEqual(self.tick(self.at)[0], wakeplan.WAIT)
        self.assertEqual((self.record()['at'], self.record()['by']), (self.at + 600, 'chat'))
        self.assertEqual(self.sent, [])
        self.assertTrue(self.work(self.at))

    def test_the_decision_of_a_killed_command_comes_with_the_line(self):
        with kill_at('wake.record.done'), self.assertRaises(Killed):
            wakeplan.arm(self.flow, self.at, 'usage limit')
        self.assertEqual(self.decisions(), [])
        self.tick(self.at)
        self.assertEqual([d['at'] for d in self.decisions()], [self.at])

    def test_a_wake_mode_of_off_does_nothing(self):
        self.limited('s1', self.reset)
        with mock.patch.object(wakeplan, 'wake_mode', lambda: 'off'):
            self.assertIsNone(self.tick(self.at))
            self.assertFalse(self.work(self.at))
        self.assertIsNone(self.record())

    def test_a_flow_that_fails_does_not_stop_the_others(self):
        self.limited('s1', self.reset)
        first = self.flow
        self.flow = flows.start_flow('simple', 'another', str(self.repo))['flow']
        self.limited('s2', self.reset)
        real = wakeplan.pass_flow

        def fail_one(flow, *args):
            if flow == first:
                raise OSError('no disk')
            return real(flow, *args)
        with mock.patch.object(wakeplan, 'pass_flow', fail_one):
            found = wakeplan.watch_pass(self.reset, watchdog.load_sessions().values(),
                                        watchdog.flow_finished)
        self.assertEqual(found[first], (wakeplan.ERROR, 'OSError: no disk', False))
        self.assertEqual(found[self.flow][0], wakeplan.WAIT)
        self.assertTrue(self.work(self.reset, skip={first}))
        self.assertFalse(self.work(self.reset, skip={first, self.flow}))


class WhichLimit(PassCase):
    """The episodes that the pass arms from."""

    def armed(self, t=None):
        self.tick(self.reset - 600 if t is None else t)
        record = self.record() or {}
        return record.get('reset'), record.get('session')

    def new_flow(self, name):
        self.flow = flows.start_flow('simple', name, str(self.repo))['flow']

    def test_an_episode_that_is_not_open_arms_nothing(self):
        cases = {'done': {'status': 'done'}, 'stopped': {'status': 'stopped'},
                 'failed': {'status': 'failed'},
                 'no reset': {'resets_at': None},
                 'long passed': {'resets_at': self.reset - wakeplan.OLD_S - 3600}}
        for n, (name, change) in enumerate(cases.items()):
            with self.subTest(name=name):
                self.new_flow(name)
                self.limited(f'case{n}', **{'resets_at': self.reset, **change})
                self.assertFalse(self.work(self.reset))
                self.assertEqual(self.armed(self.reset), (None, None))

    def test_a_later_session_of_the_step_replaces_the_episode(self):
        self.handed_over('s1')
        self.make_session(self.flow, 's2')
        self.assertEqual(self.armed(), (None, None))

    def test_each_step_of_a_design_has_its_own_episode(self):
        self.limited('s1', self.reset + 3600, step='1')
        self.limited('s2', self.reset, step='2')
        self.assertEqual(self.armed(), (self.reset, 's2'))  # the first one to come

    def test_of_passed_resets_the_last_one_covers_the_others(self):
        t = self.reset + 7200
        self.limited('s1', self.reset, step='1')
        self.limited('s2', self.reset + 3600, step='2')
        self.assertEqual(self.armed(t), (self.reset + 3600, 's2'))
        self.assertTrue(wakeplan.take(self.flow, t + 60))
        self.assertIsNone(self.tick(t + 120))
        self.assertFalse(self.work(t + 120))

    def test_the_next_reset_is_armed_after_a_settled_one(self):
        self.limited('s1', self.reset, step='1')
        self.limited('s2', self.reset + 7200, step='2')
        self.assertEqual(self.armed(), (self.reset, 's1'))
        self.assertTrue(wakeplan.take(self.flow, self.at))
        self.assertEqual(self.armed(self.at + 60), (self.reset + 7200, 's2'))
        self.assertEqual(self.record()['handled'], [self.reset])
        self.assertEqual(len(self.decisions()), 2)

    def test_a_limit_that_the_session_leaves_arms_nothing(self):
        left = account.current({'CLAUDE_CONFIG_DIR': str(self.state / 'A')})
        now_on = account.current({'CLAUDE_CONFIG_DIR': str(self.state / 'B')})
        self.edit_flow_json(self.flow, account_switch={
            'id': 'switch-1', 'switched_at': time.time(), 'to': now_on, 'sessions': {},
            'from': [{'part': 'claude', 'value': account.part_of(left, 'claude'),
                      'since': None, 'until': time.time()}]})
        self.limited('s1', self.reset, account=left, follows_chat=['claude'])
        self.assertEqual(self.armed(), (None, None))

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


class Cancel(PassCase):

    def cancelled(self, name='s1', **info):
        self.handed_over(name)
        wakeplan.arm(self.flow, self.at, 'usage limit')
        self.edit_flow_json(self.flow, **info)
        self.assertFalse(self.work(self.at))
        action, reason, work = self.tick(self.at)
        self.assertEqual((action, work), (wakeplan.CANCELLED, False))
        record = self.record()
        self.assertEqual((record['at'], record['handled']), (None, [self.reset]))
        self.assertIsNone(self.tick(self.at + 60))
        self.assertEqual(self.sent, [])
        return reason

    def test_a_stopped_flow(self):
        for state in flows.STOP_STATES:
            with self.subTest(state=state):
                self.flow = flows.start_flow('simple', state, str(self.repo))['flow']
                self.assertIn(f'its flow is {state}', self.cancelled(state, state=state))

    def test_a_finished_flow(self):
        self.assertIn('finished', self.cancelled(publish={'pr': 'https://x/1'}))

    def test_another_account_of_the_chat(self):
        other = account.current({'CLAUDE_CONFIG_DIR': str(self.state / 'B')})
        self.assertIn('account of its chat', self.cancelled(chat_account=other))

    def test_a_stopped_flow_arms_nothing(self):
        self.limited('s1', self.reset)
        self.edit_flow_json(self.flow, state='stopped')
        self.assertIsNone(self.tick(self.at))
        self.assertFalse(self.work(self.at))
        self.assertIsNone(self.record())


class Fire(PassCase):

    def test_the_first_fire_settles_each_passed_reset(self):
        now = int(time.time())
        self.limited('s1', now - 600, step='1')
        self.limited('s2', now - 60, step='2')
        self.limited('s3', now + 3600, step='3')
        wakeplan.arm(self.flow, now - 480, 'usage limit')
        record = wakeplan.fire(self.flow)
        self.assertEqual(record, self.record())
        self.assertTrue(record['fired'] and record['taken'])
        self.assertEqual(sorted(record['handled']), [now - 600, now - 60])
        self.assertFalse(wakeplan.pending(record))
        self.assertIsNone(wakeplan.fire(self.flow))
        self.assertEqual(record, self.record())
        self.tick(now + 60)
        self.assertEqual(self.record()['reset'], now + 3600)  # only the reset to come

    def test_no_record_and_a_cancelled_one_do_not_fire(self):
        self.assertIsNone(wakeplan.fire(self.flow))
        wakeplan.arm(self.flow, self.at, 'usage limit')
        wakeplan.write(self.flow, dict(self.record(), at=None))
        self.assertIsNone(wakeplan.fire(self.flow))
        self.assertIsNone(self.record()['fired'])


class TargetsAtTheReset(WakeFlow):
    """The watchdog wakes the chat at the reset plus the margin, on each kind of target."""

    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = tmp.name
        self.typed = []
        real = common.run_quiet

        def run(argv, *args, **kw):
            if argv[0] != TAB['bin']:  # only the typist is fake; a fake orca runs
                return real(argv, *args, **kw)
            self.typed.append(argv)
            return 0, ''
        for target, name, new in ((common, 'run_quiet', run),
                                  (wakeplan, 'wake_mode', lambda: 'type'),
                                  (wake, 'notify', mock.Mock(return_value='sent'))):
            patcher = mock.patch.object(target, name, new)
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)
        self.handed_over()

    def wake_up(self, **targets):
        """The checks before and at the wake time; the reason of the sent line."""
        self.edit_flow_json(self.flow, **targets)
        self.assertEqual(watchdog.check(self.reset - 60)[self.flow].action, wakeplan.WAIT)
        self.assertEqual((self.typed, self.notify.call_count), ([], 0))
        found = watchdog.check(self.at)[self.flow]
        self.assertEqual((found.action, found.work), (wakeplan.SENT, True))
        return found.reason

    def line(self):
        return (f'autopilot: wake flow {self.flow} (the reset time of its usage limit passed): '
                f'run flow wake --flow {self.flow} --fire, then flow next --flow {self.flow}')

    def test_a_tmux_tab_with_no_orca_gets_the_typed_line(self):
        self.assertIn('typed into the tmux tab', self.wake_up(tab=TAB, agent=None))
        self.assertEqual(self.typed, [wake.wake_argv(TAB, self.line())])
        self.notify.assert_not_called()

    def test_a_plain_terminal_with_no_orca_gets_a_notification(self):
        self.assertIn(wake.NOTIFIED, self.wake_up(tab=None, agent=None))
        self.notify.assert_called_once()

    def test_an_orca_chat_gets_the_line_with_agent_send(self):
        orca = FakeOrca(self.folder)
        self.assertIn(wake.SENT_TO_AGENT, self.wake_up(tab=None, agent=orca.record()))
        self.assertEqual(orca.calls(), [['agent', 'send', 'orca-chat', self.line()]])
        self.notify.assert_not_called()

    def test_an_orca_chat_whose_command_fails_gets_a_notification(self):
        orca = FakeOrca(self.folder, code=1)
        self.assertIn(wake.NOTIFIED, self.wake_up(tab=None, agent=orca.record()))
        self.assertEqual(len(orca.calls()), 1)
        self.notify.assert_called_once()


class TheWatchdogStays(PassCase):
    """The loop of the watchdog with a fake clock: a pending wake-up is work."""

    def test_it_lives_until_the_last_line_and_then_ends(self):
        self.handed_over()
        self.t = self.reset - 3600

        def sleep(seconds):
            self.assertLess(self.t, self.at + 12 * 3600, 'the loop does not end')
            self.t += seconds
        self.assertEqual(watchdog.run(clock=lambda: self.t, sleep=sleep), watchdog.IDLE)
        self.assertEqual(len(self.sent), 4)
        self.assertEqual(self.t, self.at + 3 * wakeplan.RESEND_S + watchdog.IDLE_S)

    def test_a_pending_wake_up_is_new_work(self):
        self.handed_over()
        wakeplan.arm(self.flow, self.at, 'usage limit')
        self.assertTrue(watchdog.new_work(self.reset, set()))
        self.assertFalse(watchdog.new_work(self.reset, {self.flow}))
        wakeplan.take(self.flow, self.at)
        self.assertFalse(watchdog.new_work(self.at, set()))


# the fields that the text of each event needs
EVENT_FIELDS = {
    'task-done': {'task': 1, 'title': 'Catalog'}, 'stalled': {'minutes': 20},
    'phase-start': {'phase': 'review', 'section': 'claude review'},
    'restart': {'error': 'x', 'attempt': 1}, 'failed': {'error': 'x'},
    'limit-cleared': {'minutes': 5}, 'auto-answered': {'question': 'q', 'answer': 'a'}}


class SupervisorLine(WakeFlow):
    """What a supervisor sends while the wake-up of its flow is pending."""

    def setUp(self):
        super().setUp()
        self.lines, self.numbers = [], iter(range(10, 100))

        def deliver(record, text, notice):
            self.lines.append(text)
            return wake.NOTIFIED, None
        for name, new in (('wake_mode', lambda: 'type'), ('deliver', deliver)):
            patcher = mock.patch.object(attention, name, new)
            patcher.start()
            self.addCleanup(patcher.stop)

    def sends(self, at=None, status='running', kinds=('limit',), waiting=None, taken=False):
        """True when the supervisor of a new flow sends its line; at: the wake time of the flow
        (None: no record)."""
        n = next(self.numbers)
        self.flow = flows.start_flow('simple', f'task {n}', str(self.repo))['flow']
        if at is not None:
            wakeplan.arm(self.flow, at, 'usage limit')
            if taken:
                wakeplan.take(self.flow, at)
        events = [{'seq': i, 'kind': kind, 't': '10:00:00', **EVENT_FIELDS.get(kind, {})}
                  for i, kind in enumerate(kinds, 1)]
        sup = AttentionMixin()
        sup.sdir = self.make_session(self.flow, f'20261201-1000{n}-run-aaaa', status=status,
                                     events=events)
        sup.meta = common.read_json(sup.sdir / 'session.json')
        sup.state = common.read_json(sup.sdir / 'state.json')
        if waiting:
            sup.state['waiting'] = waiting
        sup.event = lambda kind, **kw: None
        sup.unwatched_since = common.now() - 3600
        before = len(self.lines)
        sup.check_wake()
        return len(self.lines) > before

    def test_a_flow_with_no_wake_up_gets_the_line_as_before(self):
        self.assertTrue(self.sends())

    def test_before_the_wake_time_a_limit_or_another_update_sends_no_line(self):
        for kinds in (('limit',), ('task-done', 'phase-start', 'limit', 'limit-cleared'),
                      ('restart', 'auto-answered')):
            with self.subTest(kinds=kinds):
                self.assertFalse(self.sends(self.at, kinds=kinds))

    def test_before_the_wake_time_a_real_event_sends_the_line(self):
        for status in ('done', 'failed', 'stopped'):
            with self.subTest(status=status):
                self.assertTrue(self.sends(self.at, status=status, kinds=(status,)))
        self.assertTrue(self.sends(self.at, kinds=('limit', 'stalled')))
        self.assertTrue(self.sends(self.at, waiting={'id': 1, 'kind': 'choice'}))

    def test_from_the_wake_time_only_the_watchdog_sends_but_for_a_question(self):
        due = int(time.time()) - 10
        for status in ('running', 'done', 'failed'):
            with self.subTest(status=status):
                self.assertFalse(self.sends(due, status=status, kinds=('stalled',)))
        self.assertTrue(self.sends(due, waiting={'id': 1, 'kind': 'choice'}))

    def test_after_a_chat_took_it_the_line_comes_as_before(self):
        self.assertTrue(self.sends(int(time.time()) - 10, taken=True))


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
