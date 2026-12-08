"""The wake-up at a limit reset: the wake record, `flow wake --at`, the wake pass of the watchdog,
the line that a supervisor holds back for it, the wake lines of `flow next` and `flow wake --fire`.

Each test has its own temporary state folder. No test starts a watchdog, types into a terminal or
sends a notification; the `orca` command is a fake script. No test calls a model: the cheap call
of the quota probe is a mock.
"""
import contextlib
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
    account, common, flows, flowtext, flowwatch, idlewake, journal, mirror, quota, recover, wake,
    wakecmd, wakeplan, watchdog)
from autopilot_driver.supervisor import attention  # noqa: E402
from autopilot_driver.supervisor.attention import AttentionMixin  # noqa: E402
from test_autopilot_flowwatch import Clocked, DRIVER, FlowState, TAB  # noqa: E402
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

    def test_a_stopped_done_or_unknown_flow_arms_nothing(self):
        for state in flows.QUIET_STATES:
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

    def test_flow_recover_gives_the_command_that_ends_it(self):
        with kill_at('wake.record.done'), self.assertRaises(Killed):
            wakeplan.arm(self.flow, self.at, 'usage limit')

        def items():
            return [i for i in recover.plan(self.flow)['items'] if 'flow wake' in i['command']]
        [item] = items()
        self.assertEqual((item['action'], item['worker'], item['why'], item['command']), (
            'finish-op', 'orchestrator', 'a kill stopped the record of a wake-up',
            f'AP flow wake --flow {self.flow} --at {self.at}'))
        wakecmd.arm(self.flow, item['command'].split()[-1])
        self.assertEqual((items(), self.open_journals()), ([], []))
        self.assertEqual(len(self.decisions()), 1)

    def test_a_rerun_does_not_undo_a_take_that_came_between(self):
        with kill_at('wake.record.done'), self.assertRaises(Killed):
            wakeplan.arm(self.flow, self.at, 'usage limit')
        with kill_at('wake.log.before'), self.assertRaises(Killed):
            wakeplan.arm(self.flow, self.at, 'usage limit')
        self.assertTrue(wakeplan.take(self.flow, self.at))
        record, _ = wakeplan.arm(self.flow, self.at, 'usage limit')
        self.assertTrue(record['taken'])
        self.assertEqual(len(self.decisions()), 1)

    def test_a_rerun_after_a_cancel_that_came_between_arms_it_again(self):
        with kill_at('wake.record.done'), self.assertRaises(Killed):
            wakeplan.arm(self.flow, self.at, 'usage limit')
        with kill_at('wake.log.before'), self.assertRaises(Killed):
            wakeplan.arm(self.flow, self.at, 'usage limit')
        wakeplan.write(self.flow, dict(self.record(), at=None))
        self.assertEqual(wakecmd.arm(self.flow, str(self.at))['at'], self.at)
        self.assertEqual(self.open_journals(), [])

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
        when = wakeplan.local_iso(self.at)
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


class NearerLimit(PassCase):
    """A limit that is over before the wake-up that waits."""

    def test_the_watchdog_replaces_its_own_later_wake_up(self):
        self.limited('s1', self.reset + 90000, step='1')
        self.tick(self.reset - 600)
        self.assertEqual(self.record()['reset'], self.reset + 90000)
        self.limited('s2', self.reset, step='2')
        self.tick(self.reset - 500)
        self.assertEqual((self.record()['reset'], self.record()['by']), (self.reset, 'watchdog'))
        self.assertTrue(wakeplan.take(self.flow, self.at))
        self.tick(self.at + 60)  # the later limit is still open
        self.assertEqual(self.record()['reset'], self.reset + 90000)

    def test_the_wake_up_of_the_chat_stays_also_for_a_nearer_limit(self):
        wakeplan.arm(self.flow, self.at + 90000, 'weekly limit')
        self.limited('s1', self.reset)
        self.tick(self.reset - 600)
        self.assertEqual((self.record()['at'], self.record()['by']), (self.at + 90000, 'chat'))

    def test_a_later_time_for_the_same_limit_is_no_nearer_limit(self):
        self.limited('s1', self.reset)
        wakeplan.arm(self.flow, self.at + 3600, 'after lunch')
        sessions = [(s.dir, s.meta, s.st) for s in watchdog.load_sessions().values()]
        self.assertIsNone(wakeplan.to_arm(self.record(), sessions, self.reset - 600))

    def test_the_watchdog_stores_whole_seconds_so_the_chat_takes_its_record_over(self):
        self.limited('s1', self.reset + 0.4)
        self.tick(self.reset - 600)
        record = self.record()
        self.assertEqual(record['at'], self.at)
        out = wakecmd.arm(self.flow, str(self.at))
        self.assertFalse(out['changed'])
        self.assertEqual(self.record(), dict(record, by='chat'))


class SecondCheck(PassCase):
    """Another command changes the record between the first read and the lock."""

    def changed_under_the_lock(self, **fields):
        real = wakeplan.lock

        @contextlib.contextmanager
        def lock(flow):
            with real(flow) as ops:
                wakeplan.write(flow, dict(wakeplan.read(flow), **fields))
                yield ops
        return mock.patch.object(wakeplan, 'lock', lock)

    def test_a_take_of_a_record_that_another_chat_took(self):
        wakeplan.arm(self.flow, self.at, 'usage limit')
        with self.changed_under_the_lock(taken=self.at):
            self.assertIsNone(wakeplan.take(self.flow, self.at))
        self.assertEqual(self.record()['handled'], [])

    def test_no_line_for_a_record_that_a_chat_took(self):
        wakeplan.arm(self.flow, self.at, 'usage limit')
        with self.changed_under_the_lock(taken=self.at):
            self.assertIsNone(self.tick(self.at))
        self.assertEqual(self.sent, [])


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

    def sends(self, at=None, status='running', kinds=('limit',), waiting=None, taken=False,
              login=None):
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
        if login:
            sup.state['login'] = login
        sup.event = lambda kind, **kw: None
        sup.unwatched_since = common.now() - 3600
        before = len(self.lines)
        sup.check_wake()
        return len(self.lines) > before

    def test_a_flow_with_no_wake_up_gets_the_line_as_before(self):
        self.assertTrue(self.sends())

    def test_a_login_pause_gets_the_line_with_and_with_no_wake_up(self):
        self.assertTrue(self.sends(kinds=('login',)))
        self.assertTrue(self.sends(at=self.at, kinds=('login',), login={'tool': 'claude'}))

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


class EndAfterTheLastLine(PassCase):
    """A run that ends or fails after the last wake line, which no chat took: one line."""

    def setUp(self):
        super().setUp()
        self.runs, self.lines, self.t = iter(range(10, 100)), [], 0

        def deliver(record, text, notice):
            self.lines.append(round((self.t - self.at) / 60))
            return wake.NOTIFIED, None
        for name, new in (('wake_mode', lambda: 'type'), ('deliver', deliver),
                          ('now', lambda: self.t)):
            patcher = mock.patch.object(attention, name, new)
            patcher.start()
            self.addCleanup(patcher.stop)

    def lines_of(self, status, end, idle_line=None):
        """The minutes after the wake time at which the supervisor of a limited run sends a line,
        while the watchdog sends its four. end: the minute at which the run ends.
        idle_line: the minute of an idle line."""
        n = next(self.runs)
        self.flow = flows.start_flow('simple', f'task {n}', str(self.repo))['flow']
        self.lines.clear()
        self.sent.clear()
        sup = AttentionMixin()
        sup.sdir = self.limited(f'20261201-1000{n}-run-aaaa', self.reset, events=[
            {'seq': 1, 'kind': 'limit', 't': '10:00:00', 'tool': 'claude'}])
        sup.meta = common.read_json(sup.sdir / 'session.json')
        sup.state = common.read_json(sup.sdir / 'state.json')
        sup.event = lambda kind, **kw: None
        for minute in range(-30, 6 * 60):
            self.t = self.at + minute * 60
            if minute == idle_line:
                common.write_json(idlewake.mark_file(self.flow),
                                  {'t': self.t, 'by': idlewake.IDLE})
            if minute == end:
                sup.state.update(status=status, ended=self.t)
                common.write_json(sup.sdir / 'state.json', sup.state)
            if minute % 2 == 0:
                self.tick(self.t)
            sup.check_wake()
        self.assertEqual(len(self.sent), 4)  # at 0, 30, 60 and 90 minutes
        return list(self.lines)

    def test_one_line_after_the_last_wake_line(self):
        for status in ('done', 'failed'):
            with self.subTest(status):
                self.assertEqual(self.lines_of(status, end=100), [100])

    def test_no_line_for_an_end_before_it(self):
        for status in ('done', 'failed'):
            for end in (5, 45, 89):
                with self.subTest(status=status, end=end):
                    self.assertEqual(self.lines_of(status, end), [])

    def test_no_line_for_a_run_that_goes_on_or_was_stopped(self):
        self.assertEqual(self.lines_of('done', end=None), [])
        self.assertEqual(self.lines_of('stopped', end=100), [])

    def test_the_line_comes_also_after_an_idle_line(self):
        self.assertEqual(self.lines_of('done', end=150, idle_line=102), [150])
        self.assertTrue(idlewake.read_mark(self.flow)['session'])


class NextAndTheWakeUp(Clocked):
    """`flow next` with the clock of the test: the command of a limit, LONG LIMIT and WAKE."""

    limited = WakeFlow.limited
    record = WakeFlow.record

    def setUp(self):
        super().setUp()
        self.clock = 1_800_000_000.0
        self.reset = int(self.clock) + 3600
        self.at = self.reset + wakeplan.MARGIN_S
        patcher = mock.patch.object(wakeplan.watchdogjob, 'session_start')
        patcher.start()
        self.addCleanup(patcher.stop)

    def wake_lines(self, out):
        return [x for x in flowtext.flow_text(out).splitlines()
                if x.startswith(('WAKE', 'LIMIT', 'LONG LIMIT'))]

    def command(self, at=None):
        return f'AP flow wake --flow {self.flow} --at {wakeplan.local_iso(at or self.at)}'

    def test_a_limit_with_a_known_reset_gives_the_exact_command(self):
        self.limited('s1', self.reset)
        started = self.clock
        out = self.next(timeout=60)
        self.assertEqual(self.clock, started)  # at once
        self.assertFalse(out['heartbeat'])
        line = (f'LIMIT (claude): resets at {wakeplan.local_iso(self.reset)} · before you go '
                f'idle, run {self.command()}, then set the wake tool of your host for that time')
        self.assertEqual(self.wake_lines(out), [line])
        again = self.next()  # it stays in the report, but it is news only once
        self.assertTrue(again['heartbeat'])
        self.assertEqual(self.wake_lines(again), [line])
        words = line.split('run ')[1].split(',')[0].split()
        wakecmd.arm(words[words.index('--flow') + 1], words[words.index('--at') + 1])
        self.assertEqual((self.record()['at'], self.record()['reset']), (self.at, self.reset))
        armed = self.next()
        self.assertEqual((self.wake_lines(armed), armed['heartbeat']), ([], True))

    def test_a_new_chat_hears_of_the_limit_again(self):
        self.limited('s1', self.reset)
        self.next()
        os.environ['CLAUDE_CODE_SESSION_ID'] = 'chat-2'
        out = self.next(timeout=60)
        self.assertFalse(out['heartbeat'])
        self.assertEqual(len(self.wake_lines(out)), 1)

    def test_a_wake_up_that_the_watchdog_armed_still_wants_the_host_tool(self):
        wakeplan.arm(self.flow, self.at, 'usage limit', by='watchdog')
        out = self.next()
        [line] = self.wake_lines(out)
        self.assertIn(self.command(), line)
        armed = self.record()
        again = wakecmd.arm(self.flow, str(self.at))  # the chat runs that command
        self.assertFalse(again['changed'])
        self.assertEqual(self.record(), dict(armed, by='chat'))
        self.assertEqual(self.wake_lines(self.next()), [])
        self.assertEqual(len(common.read_jsonl(
            common.flow_dir(self.flow) / 'decisions.jsonl')), 1)

    def test_a_nearer_limit_than_the_wake_up_of_the_chat_gets_its_line(self):
        wakeplan.arm(self.flow, self.at + 90000, 'weekly limit')
        self.limited('s1', self.reset)
        [line] = self.wake_lines(self.next())
        self.assertIn(self.command(), line)
        wakecmd.arm(self.flow, str(self.at))
        self.assertEqual(self.wake_lines(self.next()), [])

    def test_a_kill_before_the_print_leaves_the_wake_up_to_the_watchdog(self):
        wakeplan.arm(self.flow, int(self.clock) - 60, 'usage limit')

        def show(out):
            raise Killed('print')

        with self.assertRaises(Killed):
            flowwatch.flow_next(self.flow, 0, show)
        self.assertIsNone(self.record()['taken'])

    def test_a_reset_more_than_6_hours_away_asks_the_user(self):
        reset = int(self.clock) + 6 * 3600 + 60
        self.handed_over(reset)
        out = self.next(timeout=60)
        self.assertFalse(out['heartbeat'])
        [line] = self.wake_lines(out)
        self.assertEqual(line, (
            f'LONG LIMIT (claude): resets at {wakeplan.local_iso(reset)}, more than 6 h away: '
            'ask the user first, with the limit response time ("Long Limits" in '
            'references/limits.md) · to wait for the reset, run '
            f'{self.command(reset + wakeplan.MARGIN_S)}'))

    def handed_over(self, reset):
        self.limited('s1', reset, status='failed', handled_by='agent')

    def test_exactly_6_hours_away_is_no_long_limit(self):
        self.handed_over(int(self.clock) + wakeplan.LONG_S)
        [line] = self.wake_lines(self.next())
        self.assertTrue(line.startswith('LIMIT '), line)

    def test_the_first_reset_to_come_of_the_open_episodes(self):
        self.limited('s1', self.reset + 3600, step='1')
        self.limited('s2', self.reset, step='2', tool='codex')
        self.limited('s3', int(self.clock) - 3600, step='3')
        self.assertEqual((self.next()['wake_to_arm'] or {}).get('reset'), self.reset)

    def test_no_line_for_a_settled_reset_or_a_stopped_flow(self):
        self.limited('s1', self.reset)
        wakeplan.arm(self.flow, self.at, 'usage limit')
        wakeplan.write(self.flow, dict(self.record(), taken=1, handled=[self.reset]))
        self.assertIsNone(self.next()['wake_to_arm'])
        wakeplan.write(self.flow, dict(self.record(), taken=None, handled=[]))
        with flows.edit_flow(self.flow) as info:
            info['state'] = 'stopped'
        self.clock = self.at + 10
        out = self.next()
        self.assertEqual((out['wake_due'], out['wake_to_arm']), (None, None))
        self.assertIsNone(self.record()['taken'])

    def test_no_news_before_the_wake_time(self):
        self.clock = self.at - 100  # first: the session starts now, so a worker is not due yet
        self.limited('s1', self.reset)
        wakeplan.arm(self.flow, self.at, 'usage limit')
        out = self.next(timeout=30)
        self.assertTrue(out['heartbeat'])
        text = flowtext.flow_text(out)
        self.assertIn('NO NEWS', text)
        self.assertEqual(self.wake_lines(out), [])
        self.assertTrue(wakeplan.pending(self.record()))

    def test_it_returns_at_the_wake_time_and_only_a_later_call_takes_it(self):
        self.clock = self.at - 5
        self.limited('s1', self.reset)
        wakeplan.arm(self.flow, self.at, 'usage limit')
        out = self.next(timeout=3600)  # a call from before the wake time: it can be an old one
        self.assertLess(self.clock, self.at + 5)
        line = (f'WAKE: the usage limit reset at {wakeplan.local_iso(self.reset)} · run AP flow '
                f'wake --flow {self.flow} --fire')
        self.assertEqual((self.wake_lines(out), out['heartbeat']), ([line], False))
        self.assertIsNone(self.record()['taken'])
        self.clock = self.at + 60
        later = self.next(timeout=3600)
        self.assertEqual((self.clock, self.wake_lines(later)), (self.at + 60, [line]))
        self.assertEqual((self.record()['taken'], self.record()['handled']),
                         (self.at + 60, [self.reset]))
        self.assertIsNone(self.record()['fired'])
        taken = self.next()
        self.assertEqual((self.wake_lines(taken), taken['heartbeat']), ([], True))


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


class FireFree(FireCase):

    def test_a_free_quota_settles_the_record_and_prints_the_plan(self):
        reset = int(time.time()) - 300
        self.episode(reset)
        armed = int(time.time()) - 3600
        self.due(armed=armed)
        out = wakecmd.fire(self.flow)
        self.assertEqual((out['fired'], out['why'], out['limited']), (True, None, None))
        self.assertEqual((out['quota']['status'], out['quota']['source']),
                         ('free', 'limit-episode'))
        self.model.assert_not_called()
        record = self.record()
        self.assertTrue(record['fired'] and record['taken'])
        self.assertEqual(record['handled'], [record['reset']])
        [fired] = [d for d in self.decisions() if d.get('fired')]
        self.assertEqual((fired['by'], fired['waited_min'], fired['armed'], fired['reason']),
                         ('agent', 60, armed, 'usage limit'))
        self.assertIn('after 60 min', fired['text'])
        self.assertEqual(out['recover']['flow'], self.flow)
        lines = wakecmd.fire_text(out).splitlines()
        self.assertEqual(lines[0], f'flow {self.flow} · the wake-up fired · the quota is free '
                                   '(limit-episode)')
        self.assertTrue(lines[1].startswith(f'flow {self.flow} · simple · stage plan'), lines[1])
        self.assertEqual(lines[-1],
                         f'next: do each item, then run AP flow next --flow {self.flow}')

    def test_a_second_fire_writes_nothing_and_prints_the_plan_again(self):
        self.episode(int(time.time()) - 300)
        self.due()
        first = wakecmd.fire(self.flow)
        before = self.files()
        with mock.patch.object(quota, 'probe') as probe, \
                mock.patch.object(wakecmd, 'check_account') as check:
            again = wakecmd.fire(self.flow)
        probe.assert_not_called()
        check.assert_not_called()
        self.assertEqual(self.files(), before)
        self.assertFalse(again['fired'])
        self.assertTrue(again['why'].startswith('it fired at '), again['why'])
        self.assertEqual(again['recover'], first['recover'])
        self.assertIn('no wake-up fired: it fired at ', wakecmd.fire_text(again))

    def test_the_probe_gets_the_tool_and_the_session_of_the_limit_episode(self):
        self.episode(int(time.time()) - 300, tool='codex')
        self.due()
        probe = self.probe()
        wakecmd.fire(self.flow)
        probe.assert_called_once_with('codex', 's1')

    def test_a_probe_with_no_answer_continues(self):
        self.due()
        self.probe(status=None, error='no answer from the disk record')
        out = wakecmd.fire(self.flow)
        self.assertTrue(out['fired'])
        self.assertIn('no quota answer (no answer from the disk record), so continue',
                      wakecmd.fire_text(out))
        [fired] = [d for d in self.decisions() if d.get('fired')]
        self.assertIn('gave no answer', fired['text'])

    def test_a_kill_before_the_mark_logs_the_fire_once(self):
        self.due()
        self.probe()
        with mock.patch.object(wakeplan, 'write', side_effect=Killed), \
                self.assertRaises(Killed):
            wakecmd.fire(self.flow)
        self.assertIsNone(self.record()['fired'])
        self.assertTrue(wakecmd.fire(self.flow)['fired'])
        self.assertEqual(len([d for d in self.decisions() if d.get('fired')]), 1)
        self.assertEqual(len(self.decisions()), 2)

    def test_a_wake_up_that_another_command_replaced_is_left_alone(self):
        record = self.due()
        self.assertIsNone(wakeplan.fire(self.flow, record['armed'] - 1))
        self.assertEqual(self.record(), record)

    def test_nothing_to_fire(self):
        probe = self.probe()

        def why():
            out = wakecmd.fire(self.flow)
            self.assertEqual((out['fired'], out['recover']['flow']), (False, self.flow))
            return out['why']
        self.assertEqual(why(), 'no wake-up is armed')
        self.due(at=None)
        self.assertEqual(why(), 'it was cancelled')
        self.due()
        for state in flows.QUIET_STATES:
            with flows.edit_flow(self.flow) as info:
                info['state'] = state
            self.assertEqual(why(), f'the flow is {state}')
        probe.assert_not_called()
        self.assertIsNone(self.record()['fired'])


class FireLimited(FireCase):

    def test_a_limited_quota_moves_the_wake_up_to_the_new_reset(self):
        reset = int(time.time()) + 3600
        self.episode(reset)
        old = self.due()
        self.watchdog.reset_mock()
        out = wakecmd.fire(self.flow)
        self.assertEqual((out['fired'], out['recover'], out['quota']['status']),
                         (False, None, 'limited'))
        self.model.assert_not_called()
        record = self.record()
        self.assertEqual(
            (record['at'], record['reset'], record['by'], record['cli'], record['session']),
            (reset + wakeplan.MARGIN_S, reset, 'chat', 'claude', 's1'))
        self.assertTrue(wakeplan.pending(record))
        self.watchdog.assert_called_once()
        self.assertEqual([(d['at'], bool(d.get('fired'))) for d in self.decisions()],
                         [(old['at'], False), (old['at'], True), (record['at'], False)])
        when = wakeplan.local_iso(record['at'])
        self.assertEqual(wakecmd.fire_text(out).splitlines(), [
            f'flow {self.flow} · still limited (claude): resets at {wakeplan.local_iso(reset)} · '
            f'wake-up at {when}',
            f'next: set the wake tool of your host for {when}, then run AP flow next --flow '
            f'{self.flow}'])
        before = self.files()
        again = wakecmd.fire(self.flow)  # before the new time: the same wake-up stays
        self.assertEqual(again['limited'], out['limited'])
        self.assertEqual(self.files(), before)

    def test_a_new_reset_more_than_6_hours_away_asks_the_user(self):
        self.episode(int(time.time()) + 7 * 3600)
        self.due()
        out = wakecmd.fire(self.flow)
        self.assertTrue(out['limited']['long'])
        self.assertIn('LONG LIMIT: more than 6 h away: ask the user first',
                      wakecmd.fire_text(out))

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

    def test_a_past_reset_of_the_call_is_no_reset_time(self):
        self.due()
        self.probe(status='limited', resets_at=time.time() - 600, source='model-call')
        out = wakecmd.fire(self.flow)
        self.assertIsNone(out['limited']['reset_iso'])
        self.assertGreater(self.record()['at'], time.time())


class FireAfterAnAccountSwitch(FireCase):

    def test_the_account_is_checked_before_the_quota(self):
        homes = [str(self.state.parent / name) for name in ('claude-A', 'claude-B')]
        old = account.current({'CLAUDE_CONFIG_DIR': homes[0]})
        self.edit_flow_json(self.flow, owner='chat-1', chat_account=old,
                            chat_account_owner='chat-1')
        self.episode(int(time.time()) + 3600)
        st = common.read_json(self.state / 'sessions' / 's1' / 'state.json')
        st['limit']['account'] = old
        common.write_json(self.state / 'sessions' / 's1' / 'state.json', st)
        self.due(account=old)
        with mock.patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': homes[1],
                                          'CLAUDE_CODE_SESSION_ID': 'chat-1'}):
            out = wakecmd.fire(self.flow)
            new = account.current()
        self.assertTrue(out['account_changed'])
        self.assertEqual(flows.load_flow(self.flow)['chat_account'], new)
        # the limit of the old account does not count: the model call of the new one says free
        self.assertEqual((out['quota']['status'], out['fired']), ('free', True))
        self.assertTrue(wakecmd.fire_text(out).startswith(
            'ACCOUNT CHANGED: the old reset time does not count · AP flow next --flow '
            f'{self.flow} shows what moved\n'))

    def test_the_chat_that_fires_is_in_charge(self):
        self.edit_flow_json(self.flow, owner='chat-1')
        self.due()
        self.probe()
        with mock.patch.dict(os.environ, {'CLAUDE_CODE_SESSION_ID': 'chat-2'}):
            self.assertFalse(wakecmd.fire(self.flow)['account_changed'])
        self.assertEqual(flows.load_flow(self.flow)['owner'], 'chat-2')


class FireCommand(FireCase):

    def test_the_command_prints_text_or_json(self):
        run = subprocess.run([sys.executable, str(DRIVER), 'flow', 'wake', '--flow', self.flow,
                              '--fire'], cwd=self.repo, env=self.env, capture_output=True,
                             text=True, encoding='utf-8', timeout=60)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(run.stdout.splitlines()[0],
                         f'flow {self.flow} · no wake-up fired: no wake-up is armed')
        out = self.ap('flow', 'wake', '--flow', self.flow, '--fire', '--json')
        self.assertEqual((out['why'], out['recover']['flow']), ('no wake-up is armed', self.flow))

    def test_it_needs_one_of_at_and_fire(self):
        for more in ((), ('--fire', '--at', str(self.at))):
            with self.subTest(more=more):
                run = subprocess.run(
                    [sys.executable, str(DRIVER), 'flow', 'wake', '--flow', self.flow, *more],
                    cwd=self.repo, env=self.env, capture_output=True, timeout=60)
                self.assertEqual(run.returncode, 2)
        self.assertIsNone(self.record())

    def test_an_unknown_flow_is_an_error(self):
        code, out = self.ap('flow', 'wake', '--flow', 'flow-20990101-000000-0000', '--fire',
                            ok=False)
        self.assertEqual(code, 1)
        self.assertIn('unknown flow', out['error'])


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
