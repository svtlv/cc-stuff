"""Grouped updates: the hold of routine lines in `flow next`, the worker watch and long waits."""
import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import types
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)
import temp_home  # noqa: E402,F401  (a temporary HOME, before the driver)

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / 'autopilot/skills/autopilot/scripts/autopilot.py'
sys.path.insert(0, str(DRIVER.parent))
from autopilot_driver import (  # noqa: E402
    common, events, flows, flowwatch, grouped, patterns, questions, supervisor, timing, watch)
from autopilot_driver.cli import build_parser  # noqa: E402
from autopilot_driver.supervisor.attention import AttentionMixin  # noqa: E402
from test_autopilot_flowwatch import Clocked, FlowState, dead_pid  # noqa: E402

HOLD = grouped.HOLD_S
REFERENCES = ROOT / 'autopilot/skills/autopilot/references'

# one event of each routine kind that has a line (review-skip-queued and the two events of a
# decision model have none)
ROUTINE_EVENTS = [
    {'kind': 'task-start', 'task': 1, 'tasks': 2, 'title': 'Cache'},
    {'kind': 'task-done', 'task': 1, 'tasks': 2, 'title': 'Cache'},
    {'kind': 'task-waiting', 'task': 1, 'title': 'Cache'},
    {'kind': 'all-tasks-done'},
    {'kind': 'phase-start', 'phase': 'review', 'section': 'claude review 0'},
    {'kind': 'commit', 'commit': 'abc', 'subject': 'add x'},
    {'kind': 'plan-review', 'text': 'plan revised', 'warning': False},
    {'kind': 'review-skipped', 'how': 'queued'},
    {'kind': 'router-warning', 'text': 'availability unknown'},
    {'kind': 'router-fallback', 'cli': 'claude'},
    {'kind': 'heartbeat', 'section': 'Task 1', 'minutes': 30, 'output_min': 1},
]
IMPORTANT_EVENTS = [
    {'kind': 'error', 'line': 'boom'},
    {'kind': 'restart', 'category': 'transient', 'error': 'x', 'restart': 1},
    {'kind': 'failed', 'category': 'fatal', 'error': 'x'},
    {'kind': 'stopped'},
    {'kind': 'stop-queued'},
    {'kind': 'limit', 'pattern': 'usage limit'},
    {'kind': 'limit-cleared', 'minutes': 5},
    {'kind': 'login'},  # the login pause: a new kind is important until it is named routine
    {'kind': 'stalled', 'minutes': 20},
    {'kind': 'auto-answered', 'summary': 'yes'},
    {'kind': 'needs-input', 'question': 'Which?'},
    {'kind': 'switch', 'old': 'a', 'new': 'b'},
    {'kind': 'restored', 'session': 's'},
    {'kind': 'done'},
    {'kind': 'plan-review', 'text': 'no reviewer', 'warning': True},
]


def numbered(*evs, first=1):
    return [dict(e, seq=n) for n, e in enumerate(evs, first)]


def commit(subject):
    return {'kind': 'commit', 'commit': 'abc', 'subject': subject}


class Kinds(unittest.TestCase):

    def test_the_routine_kinds(self):
        self.assertEqual(grouped.ROUTINE, {e['kind'] for e in ROUTINE_EVENTS}
                         | {'review-skip-queued', 'decision-start', 'decision-end'})
        for event in ROUTINE_EVENTS:
            with self.subTest(kind=event['kind']):
                self.assertTrue(grouped.routine(event))
                self.assertNotIn(event['kind'], watch.WAIT_QUIET)
                self.assertTrue(events.event_line(event))
        for event in IMPORTANT_EVENTS:
            with self.subTest(kind=event['kind']):
                self.assertFalse(grouped.routine(event))
                self.assertNotIn(event['kind'], watch.WAIT_QUIET)

    def test_only_a_routine_line_is_held(self):
        self.assertTrue(grouped.holds(ROUTINE_EVENTS[:1]))
        self.assertFalse(grouped.holds([{'kind': 'review-skip-queued'}, {'kind': 'section'},
                                        {'kind': 'done'}]))
        self.assertFalse(grouped.holds([{'kind': 'decision-start', 'decision': 'd1'},
                                        {'kind': 'decision-end', 'status': 'done'}]))

    def test_a_routine_update_is_held_for_30_minutes(self):
        self.assertEqual(HOLD, 1800)


class Held(Clocked):
    """flow next holds the routine lines of the sessions of a flow."""

    def session(self, name, *evs, **kw):
        """A session of the flow that a live worker watches, so it is no finding of its own."""
        sdir = self.make_session(self.flow, name, events=numbered(*evs), **kw)
        common.write_json(sdir / 'worker.json', {'pid': os.getpid(), 'worker': 'run-1'})
        return sdir

    def cursor(self):
        return common.read_json(self.state / 'flows' / self.flow / 'seen.json', {})

    def assert_held(self, out, *sessions):
        self.assertEqual((out['updates'], out['heartbeat']), ([], True))
        self.assertIn('NO NEWS', flowwatch.flow_text(out))
        for sdir in sessions:
            self.assertFalse((sdir / 'seen.json').exists(), sdir.name)
        self.assertFalse((self.state / 'flows' / self.flow / 'to-post.json').exists())

    def test_every_routine_kind_waits(self):
        sdir = self.session('20261201-100000-run-a', *ROUTINE_EVENTS)
        start = self.clock
        out = self.next()
        self.assert_held(out, sdir)
        self.assertGreaterEqual(self.clock - start, 3)  # it waited, and did not return for them
        self.assertEqual(self.cursor()['held'], start)

    def test_each_important_event_returns_at_once_with_the_held_lines_in_order(self):
        for n, event in enumerate(IMPORTANT_EVENTS):
            with self.subTest(kind=event['kind'], n=n):
                sdir = self.session(f'20261201-10{n:04d}-run-a', commit('first'),
                                    commit('second'), event)
                start = self.clock
                out = self.next(timeout=60)
                self.assertEqual(self.clock, start)
                lines = [events.event_line(e) for e in numbered(commit('first'),
                                                                commit('second'), event)]
                self.assertEqual(out['updates'], [f'[run] {x}' for x in lines if x])
                self.assertEqual(common.read_json(sdir / 'seen.json')['seq'], 3)
                self.assertIsNone(self.cursor().get('held'))

    def test_the_lines_come_after_30_minutes_in_their_order(self):
        one = self.session('20261201-100000-plan-a', commit('one'), kind='plan')
        two = self.session('20261201-100001-run-b', commit('two'))
        self.assert_held(self.next(), one, two)
        self.clock += HOLD / 2
        self.add_events(two, dict(commit('three'), seq=2))
        self.assert_held(self.next(), one, two)  # a new line does not start the wait again
        start = self.cursor()['held']
        self.clock = start + HOLD - 2
        before = self.clock
        out = self.next(timeout=60)
        self.assertEqual(self.clock, start + HOLD)
        self.assertGreater(self.clock, before)
        self.assertEqual(out['updates'], ['[plan] • Commit abc: one', '[run] • Commit abc: two',
                                          '[run] • Commit abc: three'])
        self.assertFalse(out['heartbeat'])
        self.assertIsNone(self.cursor()['held'])
        # the next routine line gets its own 30 minutes
        self.add_events(two, dict(commit('four'), seq=3))
        self.assertEqual(self.next()['updates'], [])
        self.assertGreater(self.cursor()['held'], start + HOLD - 1)

    def test_a_timeout_of_zero_does_not_flush(self):
        sdir = self.session('20261201-100000-run-a', commit('one'))
        self.assert_held(self.next(timeout=0), sdir)
        self.clock += HOLD - 1
        self.assert_held(self.next(timeout=0), sdir)
        self.clock += 1
        self.assertEqual(self.next(timeout=0)['updates'], ['[run] • Commit abc: one'])

    def test_a_session_with_quiet_events_only_moves_its_cursor_beside_a_held_one(self):
        held = self.session('20261201-100000-run-a', commit('one'))
        quiet = self.session('20261201-100001-run-b', {'kind': 'section', 'section': 'Task 1'})
        self.assert_held(self.next(), held)
        self.assertEqual(common.read_json(quiet / 'seen.json')['seq'], 1)

    def test_a_question_flushes(self):
        self.session('20261201-100000-run-a', commit('one'))
        self.add()
        out = self.next()
        self.assertTrue(out['question'])
        self.assertEqual(out['updates'], ['[run] • Commit abc: one'])

    def test_a_story_state_change_flushes(self):
        flow = self.design_flow()
        self.assertTrue(self.next(flow=flow)['heartbeat'])
        self.make_session(flow, '20261201-100000-run-a', step='2', events=numbered(commit('one')))
        self.assertEqual(self.next(flow=flow)['updates'], [])
        flows.set_step(flow, '1', 'planning')
        out = self.next(flow=flow)
        self.assertTrue(out['steps_changed'])
        self.assertEqual(len(out['updates']), 1)

    def test_a_lost_process_flushes(self):
        self.session('20261201-100000-run-a', commit('one'), pid=dead_pid())
        out = self.next()
        self.assertTrue(out['lost'])
        self.assertEqual(out['updates'], ['[run] • Commit abc: one'])

    def test_a_report_that_is_not_printed_moves_no_cursor(self):
        sdir = self.session('20261201-100000-run-a', commit('one'), {'kind': 'done'})

        def killed(out):
            self.assertFalse((sdir / 'seen.json').exists())
            raise BrokenPipeError

        with self.assertRaises(BrokenPipeError):
            flowwatch.flow_next(self.flow, 3, killed)
        self.assertFalse((sdir / 'seen.json').exists())
        self.assertNotIn('t', self.cursor())  # no report moved the flow cursor
        seen = []
        out = flowwatch.flow_next(self.flow, 3, seen.append)
        self.assertEqual(seen, [out])
        self.assertEqual(len(out['updates']), 2)
        self.assertEqual(common.read_json(sdir / 'seen.json')['seq'], 2)

    def test_the_command_prints_before_it_moves_the_cursor(self):
        sdir = self.session('20261201-100000-run-a', {'kind': 'done'})
        moved = []

        class Out(io.StringIO):
            def flush(self):
                moved.append((sdir / 'seen.json').exists())

        out = Out()
        with contextlib.redirect_stdout(out):
            flowwatch.cmd_flow_next(argparse.Namespace(flow=self.flow, timeout=3, json=False))
        self.assertIn('Run finished', out.getvalue())
        self.assertEqual(moved[0], False)
        self.assertTrue((sdir / 'seen.json').exists())

    def test_a_replaced_watch_writes_no_start_of_the_wait(self):
        self.session('20261201-100000-run-a', commit('one'))
        common.write_json(self.state / 'flows' / self.flow / 'watcher.json', {'pid': 1})
        flowwatch.FlowWatch(self.flow).check(False)
        self.assertNotIn('held', self.cursor())


class Killed(FlowState):
    """A real `flow next` that is killed while it holds lines loses nothing."""

    def start(self, flow, **env):
        return subprocess.Popen(
            [sys.executable, str(DRIVER), 'flow', 'next', '--flow', flow, '--timeout', '60'],
            cwd=self.repo, env=dict(self.env, AUTOPILOT_FLOW_POLL_S='0.05',
                                    AUTOPILOT_LOCK_STALE_S='1', **env),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8')

    def test_a_kill_keeps_the_held_lines_and_the_start_of_the_wait(self):
        flow = flows.start_flow('simple', 'add caching', str(self.repo))['flow']
        sdir = self.make_session(flow, '20261201-100000-run-a',
                                 events=numbered(commit('one'), commit('two')))
        cursor = self.state / 'flows' / flow / 'seen.json'
        proc = self.start(flow)
        self.addCleanup(proc.kill)
        end = time.monotonic() + 30
        while not (common.read_json(cursor, {}) or {}).get('held'):
            self.assertIsNone(proc.poll(), 'flow next returned for routine lines')
            self.assertLess(time.monotonic(), end)
            time.sleep(0.05)
        proc.kill()
        self.assertEqual(proc.communicate(timeout=30)[0], '')
        since = common.read_json(cursor)['held']
        self.assertFalse((sdir / 'seen.json').exists())
        proc = self.start(flow, AUTOPILOT_HOLD_S='0.01')
        out, err = proc.communicate(timeout=60)
        self.assertEqual(proc.returncode, 0, err)
        self.assertLess(out.index('Commit abc: one'), out.index('Commit abc: two'))
        self.assertGreater(common.read_json(cursor)['t'], since)
        self.assertEqual(common.read_json(sdir / 'seen.json')['seq'], 2)


class WorkerNext(FlowState):
    """`next --worker` returns no routine event; `next` of a run with no flow does not change."""

    def setUp(self):
        super().setUp()
        self.clock = 0
        for patcher in (
                unittest.mock.patch.object(watch, 'now', lambda: self.clock),
                unittest.mock.patch.object(watch, 'time', types.SimpleNamespace(sleep=self.tick))):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.flow = flows.start_flow('simple', 'add caching', str(self.repo))['flow']

    def tick(self, seconds):
        self.clock += seconds

    def watch(self, sdir, **kw):
        return watch.watch(sdir, lambda: (0, 0), 10, **kw)

    def test_a_routine_event_does_not_end_the_wait_of_a_worker(self):
        sdir = self.make_session(self.flow, '20261201-100000-run-a',
                                 events=numbered(*ROUTINE_EVENTS))
        out = self.watch(sdir, worker='run-1')
        self.assertEqual(self.clock, 10)
        self.assertEqual((out['updates'], out['new_events'], out['heartbeat']), ([], [], True))
        self.assertIn('NO NEWS', watch.next_text(out, sdir, 'run-1'))
        self.assertEqual(common.read_json(sdir / 'worker-seen.json')['seq'], len(ROUTINE_EVENTS))

    def test_an_important_event_comes_without_the_routine_ones(self):
        sdir = self.make_session(self.flow, '20261201-100000-run-a', status='done',
                                 events=numbered(commit('one'), {'kind': 'done'}))
        out = self.watch(sdir, worker='run-1')
        self.assertEqual(self.clock, 0)
        self.assertEqual([e['kind'] for e in out['new_events']], ['done'])
        self.assertEqual(len(out['updates']), 1)
        self.assertEqual(out['seq'], 2)

    def test_wait_with_any_gives_a_worker_every_event(self):
        sdir = self.make_session(self.flow, '20261201-100000-run-a',
                                 events=numbered(commit('one')))
        out = self.watch(sdir, worker='run-1', any_event=True)
        self.assertEqual((self.clock, len(out['updates'])), (0, 1))

    def test_the_chat_of_a_run_with_no_flow_still_gets_them(self):
        sdir = self.make_session(None, '20261201-100000-run-a', events=numbered(commit('one')))
        out = self.watch(sdir)
        self.assertEqual((self.clock, out['updates'], out['heartbeat']),
                         (0, ['• Commit abc: one'], False))


class WakeLine(FlowState):
    """A flow session wakes no chat for a routine event."""

    def needs_chat(self, flow, name, kind):
        event = next((e for e in ROUTINE_EVENTS if e['kind'] == kind), {'kind': kind})
        sdir = self.make_session(flow, name, events=numbered(event))
        sup = AttentionMixin()
        sup.sdir, sup.meta = sdir, common.read_json(sdir / 'session.json')
        sup.state = common.read_json(sdir / 'state.json')
        return sup.needs_chat()

    def test_the_four_routine_kinds_that_wake_a_run_with_no_flow(self):
        kinds = sorted(grouped.ROUTINE & common.WAKE_EVENTS)
        self.assertEqual(kinds, ['all-tasks-done', 'phase-start', 'router-fallback', 'task-done'])
        flow = flows.start_flow('simple', 'add caching', str(self.repo))['flow']
        for n, kind in enumerate(kinds):
            with self.subTest(kind=kind):
                self.assertIsNone(self.needs_chat(flow, f'20261201-10000{n}-run-a{n}', kind))
                self.assertEqual(self.needs_chat(None, f'20261201-11000{n}-run-b{n}', kind),
                                 '1 update(s) not seen')

    def test_an_important_event_of_a_flow_session_still_wakes(self):
        flow = flows.start_flow('simple', 'add caching', str(self.repo))['flow']
        self.assertEqual(self.needs_chat(flow, '20261201-100000-run-a', 'limit'),
                         '1 update(s) not seen')


class SupervisorState(FlowState):

    def supervisor(self, name):
        sdir = self.make_session(None, name)
        meta = common.read_json(sdir / 'session.json')
        common.write_json(sdir / 'session.json', dict(
            meta, argv=['ralphex', 'docs/plans/x.md'], policy=timing.load_policy(),
            max_restarts=5))
        sup = supervisor.Supervisor(sdir)
        self.addCleanup(sup.log.close)
        return sup


class RouterWarning(SupervisorState):

    def test_one_router_warning_for_each_run(self):
        sup = self.supervisor('20261201-100000-run-a')
        for text in ('availability unknown', 'availability unknown', 'something else'):
            sup.scan_line(f'agrouter: warning: {text}')
        warnings = [e for e in sup.state['events'] if e['kind'] == 'router-warning']
        self.assertEqual([e['text'] for e in warnings], ['availability unknown'])
        self.assertTrue(common.read_json(sup.sdir / 'state.json')['router_warned'])

    def test_a_classifier_failure_is_not_the_warning_of_the_run(self):
        sup = self.supervisor('20261201-100000-run-a')
        sup.scan_line('agrouter: warning: Classifier routing failed: no key')
        self.assertNotIn('router_warned', sup.state)

    def feed(self, sup, *texts, end=True):
        """Give lines to the reader through a pipe, as the runner writes them."""
        read_end, write_end = os.pipe()
        sup.proc = types.SimpleNamespace(stdout=os.fdopen(read_end, 'rb'))
        data = ''.join(f'[26-12-06 09:54:59] {text}\n' for text in texts)
        os.write(write_end, data.encode())
        os.close(write_end)
        self.addCleanup(sup.proc.stdout.close)
        sup.reader()

    def warnings(self, sup):
        return [e for e in sup.state['events'] if e['kind'] == 'router-warning']

    def test_the_two_line_warning_gives_one_update_line_with_the_reason(self):
        sup = self.supervisor('20261201-100000-run-a')
        self.feed(sup, 'agrouter: warning: claude availability unknown:', 'not_reported',
                  'agrouter: selection:')
        warnings = self.warnings(sup)
        self.assertEqual([e['text'] for e in warnings],
                         ['claude availability unknown: not_reported'])
        line = events.event_line(warnings[0])
        self.assertTrue(line.startswith('⚠ Router: claude availability unknown: not_reported. '))
        self.assertIn('no quota value', line)

    def test_an_unknown_reason_is_shown_as_it_is(self):
        line = events.event_line({'kind': 'router-warning',
                                  'text': 'claude availability unknown: odd_reason'})
        self.assertEqual(line, '⚠ Router: claude availability unknown: odd_reason')

    def test_a_warning_at_the_end_of_the_output_is_posted_alone(self):
        sup = self.supervisor('20261201-100000-run-a')
        self.feed(sup, 'agrouter: warning: claude availability unknown:')
        self.assertEqual([e['text'] for e in self.warnings(sup)],
                         ['claude availability unknown:'])

    def test_a_warning_with_its_reason_on_one_line_works_as_before(self):
        sup = self.supervisor('20261201-100000-run-a')
        self.feed(sup, 'agrouter: warning: claude availability unknown: not_reported')
        self.assertEqual([e['text'] for e in self.warnings(sup)],
                         ['claude availability unknown: not_reported'])

    def test_a_line_that_fits_on_the_warning_line_is_not_its_reason(self):
        sup = self.supervisor('20261201-100000-run-a')
        self.feed(sup, 'agrouter: warning: claude availability unknown:', 'task one')
        self.assertEqual([e['text'] for e in self.warnings(sup)],
                         ['claude availability unknown:'])

    def test_a_second_warning_in_the_run_gives_no_second_event(self):
        sup = self.supervisor('20261201-100000-run-a')
        self.feed(sup, 'agrouter: warning: claude availability unknown:', 'not_reported',
                  'agrouter: warning: codex availability unknown:', 'not_reported')
        self.assertEqual(len(self.warnings(sup)), 1)

    def test_a_held_warning_is_posted_by_the_next_scan_line_call(self):
        sup = self.supervisor('20261201-100000-run-a')
        sup.scan_line('agrouter: warning: claude availability unknown:')
        self.assertEqual(self.warnings(sup), [])
        sup.scan_line('some other line')
        self.assertEqual([e['text'] for e in self.warnings(sup)],
                         ['claude availability unknown:'])

    def test_a_held_warning_is_posted_by_the_timer_without_a_further_line(self):
        sup = self.supervisor('20261201-100000-run-a')
        sup.scan_line('agrouter: warning: claude availability unknown:')
        sup.flush_warning(after=patterns.WARNING_HOLD_S)
        self.assertEqual(self.warnings(sup), [])  # the hold time has not passed
        with unittest.mock.patch('autopilot_driver.supervisor.scan.now',
                                 return_value=time.time() + patterns.WARNING_HOLD_S + 1):
            sup.flush_warning(after=patterns.WARNING_HOLD_S)
        self.assertEqual([e['text'] for e in self.warnings(sup)],
                         ['claude availability unknown:'])
        sup.flush_warning()
        self.assertEqual(len(self.warnings(sup)), 1)

    def test_the_wrap_width_follows_the_columns_of_the_runner(self):
        self.assertEqual(patterns.wrap_width(None), 58)
        self.assertEqual(patterns.wrap_width('100'), 78)
        self.assertEqual(patterns.wrap_width('50'), 40)
        self.assertEqual(patterns.wrap_width('wide'), 58)

    def test_the_continuation_rule(self):
        warning = 'agrouter: warning: claude availability unknown:'
        self.assertTrue(patterns.continues_wrapped(warning, 'not_reported', 58))
        self.assertFalse(patterns.continues_wrapped(warning, 'not_reported', 78))  # it fits
        self.assertFalse(patterns.continues_wrapped('x' * 59, 'not_reported', 58))  # too long
        self.assertFalse(patterns.continues_wrapped(None, 'not_reported', 58))
        self.assertFalse(patterns.continues_wrapped(warning, '', 58))

    def test_a_router_line_is_never_the_reason_of_a_warning(self):
        # a long warning: the selection line would pass the length rule, and it must stay
        sup = self.supervisor('20261201-100000-run-a')
        long_warning = 'agrouter: warning: classifier cache write failed:'
        self.assertTrue(patterns.continues_wrapped(long_warning, 'agrouter: selection: {'))
        self.feed(sup, long_warning, 'agrouter: selection: {')
        self.assertEqual([e['text'] for e in self.warnings(sup)],
                         ['classifier cache write failed:'])

    def test_a_line_without_a_timestamp_is_not_the_reason(self):
        sup = self.supervisor('20261201-100000-run-a')
        sup.read_line('[26-12-06 09:54:59] agrouter: warning: claude availability unknown:')
        sup.read_line('not_reported')
        self.assertEqual([e['text'] for e in self.warnings(sup)],
                         ['claude availability unknown:'])

    def test_a_held_warning_is_not_marked_as_posted_before_the_event(self):
        sup = self.supervisor('20261201-100000-run-a')
        sup.scan_line('agrouter: warning: claude availability unknown:')
        self.assertNotIn('router_warned', sup.state)  # a lost supervisor could not post it
        sup.flush_warning()
        self.assertTrue(sup.state['router_warned'])

    def test_a_wider_runner_does_not_wrap_the_warning(self):
        sup = self.supervisor('20261201-100000-run-a')
        sup.columns = '100'
        self.feed(sup, 'agrouter: warning: claude availability unknown:', 'not_reported')
        self.assertEqual([e['text'] for e in self.warnings(sup)],
                         ['claude availability unknown:'])


class AgentTextIsNotAFailure(SupervisorState):
    """Only the footer form of `Failed:` is a runner failure (settled rule, open question 9)."""

    def lines(self, *texts):
        self.count = getattr(self, 'count', 0) + 1
        sup = self.supervisor(f'20261201-10000{self.count}-run-a')
        for text in texts:
            sup.read_line(f'[26-12-06 10:42:29] {text}')  # with the wrap rule, as the reader does
        return [e for e in sup.state['events'] if e['kind'] == 'error']

    def test_the_wrapped_heredoc_line_gives_no_failure_update(self):
        errors = self.lines("        self.assertEqual(guard.reason, 'sleep guard", "failed: odd')")
        self.assertEqual(errors, [])

    def test_a_bare_failed_line_of_agent_text_gives_no_event(self):
        self.assertEqual(self.lines('failed: 3 tests'), [])

    def test_the_footer_of_a_real_failure_still_gives_its_update_line(self):
        errors = self.lines('Failed: 2026-01-01 10:00:01 (1s) - runner: task phase: killed')
        self.assertEqual(len(errors), 1)
        self.assertEqual(events.event_line(errors[0]),
                         '⚠ Failed: 2026-01-01 10:00:01 (1s) - runner: task phase: killed')

    def test_an_error_line_is_found_after_a_full_line_of_58_characters(self):
        errors = self.lines('x' * 58, 'ERROR: claude execution: signal: killed')
        self.assertEqual([e['line'] for e in errors], ['ERROR: claude execution: signal: killed'])

    def test_an_error_line_is_found_after_a_long_line(self):
        errors = self.lines('word ' * 30, 'ERROR: x')
        self.assertEqual([e['line'] for e in errors], ['ERROR: x'])

    def test_the_other_alternatives_still_ignore_the_case(self):
        # the limit scanner takes these lines first in a run: the pattern itself is checked
        for text in ("You've HIT YOUR usage limit", 'api error: 500', 'Error: x', 'PANIC: x'):
            with self.subTest(text=text):
                self.assertTrue(patterns.ERROR_RE.search(text))

    def test_failed_without_the_footer_form_gives_none_in_any_case(self):
        for text in ('FAILED: 2026-01-01 10:00:01 (1s) - x', 'failed: 2026-01-01 10:00:01 (1s) - x',
                     'Failed: odd\')', 'Failed: 2026-01-01 (1s) - x'):
            with self.subTest(text=text):
                self.assertEqual(self.lines(text), [])

    def test_the_explanation_of_a_failed_attempt_is_the_footer_not_agent_text(self):
        sup = self.supervisor('20261201-100001-run-a')
        footer = 'Failed: 2026-01-01 10:00:01 (1s) - runner: task phase: killed'
        sup.buf = f"{footer}\nFailed: odd')\n"  # a wrapped line of agent text after the footer
        self.assertEqual(sup.classify(), ('transient', footer))


class LongWaits(unittest.TestCase):

    def test_question_wait_stays_below_the_command_limit_of_claude_code(self):
        args = build_parser().parse_args(['question', 'wait', 'flow-1.q1'])
        self.assertEqual(args.timeout, 540)
        self.assertEqual(questions.wait.__defaults__, (540,))

    def test_the_watch_of_the_chat_and_of_a_worker_blocks_for_a_long_chunk(self):
        for argv in (['flow', 'next', '--flow', 'flow-1'], ['next', 'sid', '--worker', 'run-1']):
            with self.subTest(command=argv[:2]):
                self.assertEqual(build_parser().parse_args(argv).timeout, 6900)

    def test_the_references_give_the_timeout_of_each_host(self):
        # Story 14: the chat waits with `flow next`; no worker waits in a chat
        for name, heading in (('hosts.md', '## Long Waits of the Chat'),):
            with self.subTest(doc=name):
                text = (REFERENCES / name).read_text(encoding='utf-8')
                part = text.split(f'\n{heading}\n', 1)[1].split('\n##', 1)[0]
                for words in ('Claude Code', 'Bash timeout 7200000 ms', 'Codex', '--timeout 6900',
                              'same process', '60 when the limit is unknown'):
                    self.assertIn(words, part)
                self.assertNotIn('--worker', part)

    def test_driver_md_names_every_routine_kind(self):
        text = (REFERENCES / 'driver.md').read_text(encoding='utf-8')
        part = text.split('\n## Grouped Updates\n', 1)[1].split('\n## ', 1)[0]
        for kind in grouped.ROUTINE:
            with self.subTest(kind=kind):
                self.assertIn(f'`{kind}`', part)


if __name__ == '__main__':
    unittest.main()
