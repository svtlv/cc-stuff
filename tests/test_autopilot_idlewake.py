"""The wake-up of an idle flow (idlewake): work is left, but no chat watches and nothing runs.

The clock, the network check and the wake target are fakes. No test starts a watchdog, opens a
connection, types into a terminal or sends a notification.
"""
import contextlib
import io
import os
from pathlib import Path
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
from autopilot_driver import (  # noqa: E402
    cli, common, flowdone, flows, flowwatch, guard, idlewake, netwait, questions, wake, wakeplan,
    watchdog, watchdogjob)
from autopilot_driver.supervisor import attention  # noqa: E402
from test_autopilot_flows import FlowRepo  # noqa: E402
from test_autopilot_flowwatch import dead_pid, FlowState, TAB  # noqa: E402

MIN, HOUR, DAY = 60, 3600, 24 * 3600
CHECK = watchdog.CHECK_S
LINES = [10 * MIN, 40 * MIN, 70 * MIN, 100 * MIN]  # after the first check that finds nobody
CLAUDE, CODEX = 'https://api.anthropic.com', 'https://api.openai.com'
PR = 'https://github.com/o/r/pull/7'


class Killed(BaseException):
    """Stands for a kill: no code of the driver catches it."""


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

    def assert_quiet(self, work):
        """The flow gets no line. work: the watchdog stays alive for it."""
        self.sent.clear()
        found = self.checks(3 * HOUR)
        self.assertEqual((self.sent, self.work()), ([], work))
        self.assertEqual(bool(found and found[2]), work)

    def lease(self, **lease):
        common.write_json(common.flow_dir(self.flow) / 'watcher.json', lease)

    def watch(self):
        """A chat watches the flow from now on: this process is its `flow next`."""
        self.lease(pid=os.getpid(), started=self.t)

    def end_watch(self):
        self.lease(pid=None, ended=self.t)

    def ended_session(self, name='s1', status='done', **meta):
        meta.setdefault('created', self.t)
        return self.make_session(self.flow, name, status=status, started=self.t, **meta)

    def ask(self):
        questions.add(self.flow, 'plan-1', 'Which store?', 'fewer services', 'choice',
                      options=['SQLite', 'Files'], recommend=1)

    def set_state(self, sdir, **fields):
        common.write_json(sdir / 'state.json', dict(common.read_json(sdir / 'state.json'), **fields))


class Lines(IdleCase):

    def test_four_lines_30_minutes_apart_and_no_more(self):
        start = self.t
        found = self.checks(12 * HOUR)
        self.assertEqual(self.lines(start), LINES)
        self.assertEqual((found, self.work()), (None, False))
        self.assertEqual({entry[1:] for entry in self.sent}, {(
            self.flow,
            f'autopilot: reattach to flow {self.flow} (no chat watches it): run flow recover --flow '
            f'{self.flow}, then flow next --flow {self.flow}',
            f'flow {self.flow}: no chat watches it, and work is left. Open the chat that runs it.')})

    def test_what_each_check_tells(self):
        self.assertEqual(self.check(), (wakeplan.WAIT, 'no chat watches it: for less than 10 min',
                                        True))
        self.assertEqual(self.checks(10 * MIN),
                         (wakeplan.SENT, 'idle line 1 of 4: notification', True))
        self.assertEqual(self.checks(CHECK),
                         (wakeplan.WAIT, 'no chat watches it: line 1 sent', True))

    def test_a_new_watch_starts_the_count_again(self):
        self.checks(50 * MIN)
        self.assertEqual(len(self.sent), 2)
        self.watch()
        self.assert_quiet(work=True)
        self.end_watch()
        start = self.t
        self.checks(6 * HOUR)
        self.assertEqual(self.lines(start), LINES)

    def test_a_watch_after_the_last_line_starts_it_again(self):
        self.checks(3 * HOUR)
        self.assertFalse(self.work())
        self.watch()
        self.assertTrue(self.work())
        self.end_watch()
        self.assert_idle()

    def test_a_short_watch_between_two_checks_counts(self):
        self.checks(8 * MIN)
        self.end_watch()  # it started and ended since the last check
        self.assert_idle()

    def test_a_killed_watch_is_no_watch(self):
        self.lease(pid=dead_pid(), started=self.t)
        self.assert_idle()

    def test_a_kill_at_the_line_sends_it_once(self):
        self.checks(8 * MIN)
        self.deliver.side_effect = Killed
        self.t += CHECK
        with self.assertRaises(Killed):
            self.check()
        self.deliver.side_effect = None
        self.assertEqual(self.checks(29 * MIN - CHECK)[1], 'no chat watches it: line 1 sent')
        self.assertEqual(self.deliver.call_count, 1)

    def test_a_flow_that_fails_does_not_stop_the_others(self):
        other, self.flow = self.flow, flows.start_flow('simple', 'x', str(self.repo))['flow']
        self.edit_flow_json(other, workers=7)
        start = self.t
        self.checks(6 * HOUR)
        self.assertEqual(self.lines(start), LINES)
        action, reason, work = self.check(other)
        self.assertEqual((action, work), (wakeplan.ERROR, False))
        self.assertIn('AttributeError', reason)
        self.assertFalse(self.work())

    def test_a_flow_whose_pass_failed_is_no_work(self):
        self.assertTrue(self.work())
        self.assertFalse(self.work(skip={self.flow}))

    def test_the_work_check_changes_nothing(self):
        self.checks(4 * MIN)
        before = {p: p.read_bytes() for p in sorted(self.state.rglob('*')) if p.is_file()}
        self.t += CHECK
        self.assertTrue(self.work())
        self.assertEqual(
            {p: p.read_bytes() for p in sorted(self.state.rglob('*')) if p.is_file()}, before)

    def test_the_line_goes_to_each_kind_of_target(self):
        real, typed = common.run_quiet, []

        def run(argv, *args, **kw):
            if argv[0] != TAB['bin']:
                return real(argv, *args, **kw)
            typed.append(argv)
            return 0, ''
        for tab, how in ((TAB, 'typed into the tmux tab'), (None, wake.NOTIFIED)):
            with self.subTest(how), mock.patch.object(idlewake, 'deliver', wake.deliver), \
                    mock.patch.object(common, 'run_quiet', run), \
                    mock.patch.object(wake, 'notify') as notify:
                self.end_watch()  # the lines start again
                self.edit_flow_json(self.flow, tab=tab)
                typed.clear()
                self.assertEqual(self.checks(10 * MIN)[1], f'idle line 1 of 4: {how}')
                self.assertEqual((len(typed), notify.call_count), (1, 0) if tab else (0, 1))


class NoLine(IdleCase):

    def test_while_a_chat_watches(self):
        self.watch()
        self.assertEqual(self.check(), (idlewake.SKIP, 'a chat watches it', True))
        self.assert_quiet(work=True)
        self.end_watch()
        self.assert_idle()

    def test_while_a_session_runs(self):
        sdir = self.ended_session(status='running')
        self.assertEqual(self.check()[1], 'a session of it runs')
        self.assert_quiet(work=True)
        self.set_state(sdir, status='failed')
        self.assert_idle()

    def test_a_lost_session_does_not_run(self):
        self.make_session(self.flow, 's1', pid=dead_pid(), started=self.t, created=self.t)
        self.assert_idle()

    def test_while_a_question_waits(self):
        self.ask()
        self.assertEqual(self.check()[1], 'a question waits for the user')
        self.assert_quiet(work=True)
        questions.cancel(self.flow, 'not needed')
        self.assert_idle()

    def test_while_a_limit_wake_up_waits(self):
        wakeplan.arm(self.flow, int(self.t) + 8 * HOUR, 'usage limit')
        self.assertEqual(self.check()[1], 'its limit wake-up waits')
        self.assert_quiet(work=True)
        wakeplan.fire(self.flow)
        self.assert_idle()

    def test_while_the_user_pauses_the_run(self):
        sdir = self.ended_session(status='stopped', kind='run')
        flows.claim(self.flow, 'simple-1', 'run')
        self.t += MIN
        self.set_state(sdir, ended=self.t)
        self.assertEqual(self.check()[1], 'the user stopped its run')
        self.assert_quiet(work=True)
        self.t += MIN
        flows.claim(self.flow, 'simple-1', 'publish')  # work after the stop
        self.assert_idle()

    def test_a_handoff_after_the_stop_is_work(self):
        self.set_state(self.ended_session(status='stopped', kind='run'), ended=self.t)
        flows.claim(self.flow, 'simple-1', 'run')
        self.assertEqual(self.check()[1], 'the user stopped its run')
        self.t += MIN
        workers = flows.load_flow(self.flow)['workers']
        workers['simple-1']['handoff'] = {'question': 'q1', 't': self.t}
        self.edit_flow_json(self.flow, workers=workers)
        self.assert_idle()

    def test_not_for_a_paused_story_or_a_run_that_a_later_one_replaced(self):
        self.set_state(self.ended_session(status='stopped', kind='run'), ended=self.t)
        self.t += MIN
        self.ended_session('s2', status='failed', kind='run')
        self.assert_idle()
        self.edit_flow_json(self.flow, state='stopped')
        self.flow = flows.start_flow('complex', 'an epic', str(self.repo))['flow']
        self.set_state(self.ended_session('s3', status='stopped', kind='run', step='1'),
                       ended=self.t)
        self.assert_idle()

    def test_each_reason_starts_the_10_minutes_again(self):
        self.checks(8 * MIN)
        sdir = self.ended_session(status='running')
        self.check()
        self.set_state(sdir, status='done')
        self.assert_idle()

    def test_right_after_a_sleep_of_the_machine(self):
        self.checks(8 * MIN)
        self.t += 3 * HOUR
        self.assert_idle()
        self.t += 3 * HOUR  # also before the second line
        self.assert_idle()

    def test_the_first_check_of_a_watchdog_counts_nothing(self):
        self.t += 3 * HOUR
        self.assertEqual(self.check()[1], 'no chat watches it: for less than 10 min')

    def test_with_no_network(self):
        self.online.return_value = False
        self.assert_quiet(work=True)
        self.assertEqual(self.check()[1], 'no chat watches it: the network is off')
        self.online.return_value = True
        self.checks(CHECK)
        self.assertEqual(len(self.sent), 1)

    def test_for_a_stopped_done_or_finished_flow(self):
        for name, kind, record in (
                ('stopping', 'simple', {'state': 'stopping'}),
                ('stopped', 'simple', {'state': 'stopped'}),
                ('done', 'complex', {'state': 'done'}),
                ('a published simple flow', 'simple', {'publish': {'pr': PR}}),
                ('a published epic', 'complex',
                 {'epic': {'pr': PR}, 'steps': {'1': {'state': 'done'}}})):
            with self.subTest(name):
                self.edit_flow_json(self.flow, state='stopped')
                self.flow = flows.start_flow(kind, name, str(self.repo))['flow']
                self.assertTrue(self.work())
                self.edit_flow_json(self.flow, **record)
                self.assert_quiet(work=False)

    def test_with_the_wake_mode_off(self):
        with mock.patch.object(idlewake, 'wake_mode', lambda: 'off'):
            self.assert_quiet(work=False)


class WorkLeft(IdleCase):
    """The flows that get a line: no final report covers their work."""

    def report(self):
        self.t += MIN
        flowdone.mark_flow(self.flow)
        self.t += MIN

    def claim(self, stage='plan', worker='simple-1'):
        flows.claim(self.flow, worker, stage)

    def test_none_after_not_now(self):
        self.claim()
        self.ended_session(kind='plan')
        flows.release(self.flow, 'simple-1')
        self.report()
        self.assert_quiet(work=False)

    def test_none_after_not_now_with_a_claim_that_stayed(self):
        self.claim('decide')
        self.report()
        self.assert_quiet(work=False)

    def test_none_after_a_reported_failed_run(self):
        self.claim('run')
        self.ended_session(status='failed')
        self.report()
        self.assert_quiet(work=False)

    def test_a_failed_run_with_no_report(self):
        self.claim('run')
        self.ended_session(status='failed')
        self.assert_idle()

    def test_a_chat_that_ended_between_two_stages(self):
        self.claim()
        self.ended_session(kind='plan')
        flows.release(self.flow, 'simple-1')
        self.assertEqual([c['state'] for c in self.flow_json(self.flow)['workers'].values()],
                         ['released'])
        self.assert_idle()

    def test_a_flow_with_no_claim_and_no_session(self):
        self.assert_idle()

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

    def test_none_after_24_hours_with_no_activity(self):
        self.t += DAY - HOUR
        self.assertTrue(self.work())
        self.checks(HOUR)
        self.assertEqual(len(self.sent), 2)
        self.t += CHECK
        self.assert_quiet(work=False)

    def test_what_counts_as_activity(self):
        self.claim()
        sdir = self.ended_session('s0')
        log = sdir / 'output.log'
        log.write_text('')
        for name, act in (
                ('the flow', lambda: self.edit_flow_json(self.flow, created=self.t)),
                ('a claim', lambda: self.claim(worker='simple-2')),
                ('a claim again', lambda: self.claim(worker='simple-2')),
                ('a release', lambda: flows.release(self.flow, 'simple-2')),
                ('a session start', lambda: self.ended_session('s1')),
                ('a write of a supervisor', lambda: self.set_state(sdir, updated=self.t)),
                ('a line of a runner', lambda: os.utime(log, (self.t, self.t))),
                ('a watch that started', lambda: self.lease(pid=dead_pid(), started=self.t)),
                ('a watch that ended', self.end_watch)):
            with self.subTest(name):
                self.t += DAY + HOUR
                self.assertFalse(self.work())
                act()
                self.assertTrue(self.work())
                self.t += DAY - CHECK
                self.assertTrue(self.work())

    def test_the_last_write_is_the_same_time_as_text(self):
        sdir = self.ended_session()
        self.assertIsNone(guard.last_write(sdir, {}))
        self.assertEqual(guard.write_time(sdir, {}), 0)
        self.assertEqual(guard.write_time(sdir, {'updated': 5}), 5)
        self.assertRegex(guard.last_write(sdir, {'updated': self.t}), r'^\d{4}-\d\d-\d\d \d\d:')


class CheckHost(IdleCase):
    """Where the network check connects."""

    def urls(self, *answers):
        """The URLs that a due line checks."""
        self.online.reset_mock()
        self.online.side_effect = answers
        self.t += HOUR  # a sleep: the count starts again
        self.checks(10 * MIN)
        return [call.args[0] for call in self.online.call_args_list]

    def setUp(self):
        super().setUp()
        patcher = mock.patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in ('ANTHROPIC_BASE_URL', 'OPENAI_BASE_URL'):
            os.environ.pop(name, None)

    def test_with_no_session_the_api_of_claude_or_of_codex(self):
        self.assertEqual(self.urls(False, False), [CLAUDE, CODEX])
        self.assertEqual(self.sent, [])
        self.assertEqual(self.urls(False, True), [CLAUDE, CODEX])
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.urls(True), [CLAUDE])

    def test_the_api_of_the_newest_session(self):
        self.ended_session('s2', executor='claude', created=self.t - 60)
        self.assertEqual(self.urls(True), [CLAUDE])
        self.ended_session('s1', executor='codex', created=self.t)  # the newer one
        self.assertEqual(self.urls(False), [CODEX])

    def test_a_session_that_names_no_known_tool(self):
        self.ended_session(executor=None)
        self.assertEqual(self.urls(False, False), [CLAUDE, CODEX])

    def test_the_base_url_of_the_tool(self):
        os.environ['ANTHROPIC_BASE_URL'] = 'https://proxy.example/v1'
        self.ended_session(executor='claude')
        self.assertEqual(self.urls(True), ['https://proxy.example/v1'])

    def test_no_check_before_a_line_is_due(self):
        self.checks(8 * MIN)
        self.watch()
        self.checks(HOUR)
        self.online.assert_not_called()


class WithTheLimitWakeUp(IdleCase):

    def test_the_idle_lines_come_after_the_4th_limit_line(self):
        at = int(self.t) + HOUR
        self.ended_session(status='failed')
        wakeplan.arm(self.flow, at, 'usage limit')
        while self.t < at + 6 * HOUR:
            watchdog.check(self.t)
            self.t += CHECK
        times = [round((t - at) / MIN) for t, *_ in self.sent]
        texts = ['wake flow' in text for _, _, text, _ in self.sent]
        self.assertEqual(texts, [True] * 4 + [False] * 4)
        # the 4th line is 90 minutes after the wake time
        for found, wanted in zip(times, (0, 30, 60, 90, 102, 132, 162, 192)):
            self.assertAlmostEqual(found, wanted, delta=4)


class TheWatchdogStays(IdleCase):
    """The loop of the watchdog with a fake clock."""

    def run_watchdog(self, sleep=lambda: None):
        start = self.t

        def pause(seconds):
            self.assertLess(self.t, start + 3 * DAY, 'the loop does not end')
            self.t += seconds
            sleep()
        self.assertEqual(watchdog.run(clock=lambda: self.t, sleep=pause), watchdog.IDLE)

    def test_for_a_flow_in_the_design_stage_with_no_session(self):
        self.edit_flow_json(self.flow, state='stopped')
        self.flow = flows.start_flow('complex', 'build it', str(self.repo))['flow']
        self.assertEqual(self.flow_json(self.flow)['stage'], 'design')
        self.watch()
        self.ended = None

        def chat():
            if self.ended is None and self.t - start >= 5 * HOUR:
                self.ended = self.t
                self.end_watch()
        start = self.t
        self.run_watchdog(chat)
        self.assertEqual(self.lines(self.ended), LINES)  # all after the end of the chat
        self.assertEqual(self.t, self.ended + LINES[-1] + watchdog.IDLE_S)

    def test_for_24_hours_with_a_question_that_waits(self):
        self.ask()
        start = self.t
        self.run_watchdog()
        self.assertEqual(self.sent, [])
        self.assertAlmostEqual(self.t, start + DAY + watchdog.IDLE_S, delta=2 * CHECK)

    def test_it_ends_for_a_flow_with_no_work_left(self):
        flowdone.mark_flow(self.flow)
        start = self.t
        self.run_watchdog()
        self.assertEqual((self.sent, self.t - start), ([], watchdog.IDLE_S))

    def test_a_flow_that_started_at_the_end_is_new_work(self):
        self.assertTrue(watchdog.new_work(self.t, set()))
        self.assertFalse(watchdog.new_work(self.t, {self.flow}))

    def test_the_status_names_the_flow(self):
        self.watch()
        watchdog.run(once=True, clock=lambda: self.t)
        self.assertEqual(watchdog.status()['sessions'],
                         {self.flow: {'action': 'skip', 'reason': 'a chat watches it'}})

    def test_the_outcome_of_the_limit_wake_up_comes_first(self):
        wakeplan.arm(self.flow, int(self.t) + HOUR, 'usage limit')
        found = watchdog.check(self.t)[self.flow]
        self.assertIn('wake-up at', found.reason)
        self.assertTrue(found.work)


class TheWatchdogStarts(FlowRepo):
    """`flow start` and `flow next` start the watchdog."""

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(watchdogjob, 'session_start')
        self.started = patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.repo)

    def test_flow_start(self):
        args, out = cli.build_parser().parse_args(['flow', 'start', '--task', 'add caching']), \
            io.StringIO()
        with contextlib.redirect_stdout(out):
            args.fn(args)
        [folder] = (self.state / 'flows').iterdir()
        self.assertIn(folder.name, out.getvalue())
        self.started.assert_called_once_with(folder)

    def test_flow_next(self):
        flow = flows.start_flow('simple', 'add caching', str(self.repo))['flow']
        self.started.assert_not_called()
        flowwatch.flow_next(flow, 0)
        self.started.assert_called_once_with(self.state / 'flows' / flow)

    def test_a_flow_that_ended_needs_none(self):
        for state in flows.QUIET_STATES:
            with self.subTest(state):
                flow = flows.start_flow('simple', state, str(self.repo))['flow']
                self.edit_flow_json(flow, state=state)
                flowwatch.flow_next(flow, 0)
                self.started.assert_not_called()


class OneSeries(IdleCase):
    """The lines of a lingering supervisor and of the idle wake-up."""

    def setUp(self):
        super().setUp()
        for name, new in (('wake_mode', lambda: 'type'), ('deliver', self.deliver),
                          ('now', lambda: self.t)):
            patcher = mock.patch.object(attention, name, new)
            patcher.start()
            self.addCleanup(patcher.stop)

    def supervisor(self, name='s1', status='done', **state):
        """The supervisor of a run that ended (or waits) now."""
        sup = attention.AttentionMixin()
        sup.sdir = self.make_session(self.flow, name, status=status, started=self.t - HOUR,
                                     created=self.t - HOUR)
        self.set_state(sup.sdir, ended=self.t, **state)
        sup.meta = common.read_json(sup.sdir / 'session.json')
        sup.state = common.read_json(sup.sdir / 'state.json')
        sup.event = lambda kind, **kw: None
        return sup

    def pass_time(self, sup, seconds, idle=True):
        """What comes in this time, as (minutes after its start, who sent the line)."""
        self.sent.clear()
        start, end, checked = self.t, self.t + seconds, None
        while self.t < end:
            sup.check_wake()
            if idle and (checked is None or self.t - checked >= CHECK):
                checked = self.t
                self.check()
            self.t += 30
        return [(round((t - start) / MIN), 'idle' if 'no chat watches' in text else 'supervisor')
                for t, _, text, _ in self.sent]

    def test_the_idle_lines_go_on_after_the_line_of_the_supervisor(self):
        found = self.pass_time(self.supervisor(), 6 * HOUR)
        (first, who), *idle = found
        self.assertEqual((first, who), (10, 'supervisor'))
        self.assertEqual([who for _, who in idle], ['idle'] * 4)
        at = [minute for minute, _ in idle]
        self.assertTrue(15 <= at[0] <= 18, at)
        self.assertEqual([minute - at[0] for minute in at], [0, 30, 60, 90])

    def test_with_no_idle_wake_up_the_supervisor_sends_as_before(self):
        found = self.pass_time(self.supervisor(), 90 * MIN, idle=False)
        self.assertEqual(found, [(minute, 'supervisor') for minute in (10, 30, 50, 70)])

    def test_an_idle_line_that_is_first_holds_the_supervisor_back(self):
        sup = self.supervisor()
        common.write_json(idlewake.mark_file(self.flow), {'t': self.t, 'by': idlewake.IDLE})
        self.assertEqual(self.pass_time(sup, 3 * HOUR, idle=False), [])

    def test_a_watch_or_a_new_run_after_the_idle_line_ends_that(self):
        for sid, name in (('s1', 'watch'), ('s2', 'run')):
            with self.subTest(name):
                sup = self.supervisor(sid)
                self.lease()
                common.write_json(idlewake.mark_file(self.flow), {'t': self.t, 'by': idlewake.IDLE})
                self.assertEqual(self.pass_time(sup, HOUR, idle=False), [])
                if name == 'watch':
                    self.end_watch()
                else:
                    sup.state['started'] = self.t
                self.assertEqual({who for _, who in self.pass_time(sup, HOUR, idle=False)},
                                 {'supervisor'})

    def test_a_waiting_question_still_gets_its_line(self):
        for name, status in (('s1', 'waiting'), ('s2', 'failed')):  # s2: the run left it at its end
            with self.subTest(status):
                sup = self.supervisor(name, status, waiting={'id': 1, 'kind': 'choice'})
                common.write_json(idlewake.mark_file(self.flow),
                                  {'t': self.t - HOUR / 2, 'by': idlewake.IDLE})
                self.assertTrue(idlewake.in_charge(self.flow, sup.state['started']))
                self.assertEqual(self.pass_time(sup, 15 * MIN, idle=False)[:1],
                                 [(10, 'supervisor')])

    def test_a_run_that_goes_on_still_gets_its_lines(self):
        sup = self.supervisor(status='running', seq=1, events=[
            {'seq': 1, 'kind': 'stalled', 't': '10:00:00', 'minutes': 20}])
        common.write_json(idlewake.mark_file(self.flow), {'t': self.t - HOUR, 'by': idlewake.IDLE})
        with mock.patch.object(idlewake, 'in_charge', return_value=True):
            self.assertEqual(self.pass_time(sup, 15 * MIN), [(10, 'supervisor')])

    def test_the_line_of_a_supervisor_is_no_idle_line(self):
        self.pass_time(self.supervisor(), 12 * MIN, idle=False)
        self.assertEqual(idlewake.read_mark(self.flow)['session'], 's1')
        self.assertFalse(idlewake.in_charge(self.flow, None))


class Docs(unittest.TestCase):

    def test_the_values_and_the_lines(self):
        references = ROOT / 'autopilot/skills/autopilot/references'
        text = (references / 'driver.md').read_text(encoding='utf-8')
        section = text.split('### The Idle Wake-up\n')[1].split('\n## ')[0]
        for value in (f'{idlewake.IDLE_S // 60} min', f'more than {idlewake.LONG_GAP_S // 60} minutes',
                      f'{idlewake.RESENDS + 1} lines at most, {idlewake.RESEND_S // 60} minutes apart',
                      f'no activity for {idlewake.OLD_S // 3600} hours',
                      f'waits {idlewake.AFTER_SUPERVISOR_S // 60} minutes'):
            self.assertIn(value, section)
        with mock.patch.object(idlewake, 'deliver', return_value=(wake.NOTIFIED, None)) as deliver:
            idlewake.send_line('<flow>', {})
        line = f'`{deliver.call_args.args[1]}`'
        for name in ('driver.md', 'control.md'):
            self.assertIn(line, (references / name).read_text(encoding='utf-8'), name)

    def test_the_section_on_sleep_and_network_loss(self):
        references = ROOT / 'autopilot/skills/autopilot/references'
        self.assertIn('\n## Sleep and Network Loss\n',
                      (references / 'recovery.md').read_text(encoding='utf-8'))
        for name in ('limits.md', 'hosts.md', 'control.md', 'orchestrator.md'):
            text = ' '.join((references / name).read_text(encoding='utf-8').split())
            self.assertIn('"Sleep and Network Loss" in `recovery.md`', text, name)


if __name__ == '__main__':
    unittest.main()
