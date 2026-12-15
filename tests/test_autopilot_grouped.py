"""Grouped updates: the hold of routine lines in `flow next`, the worker watch and long waits."""
import os
from pathlib import Path
import sys
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)
import temp_home  # noqa: E402,F401  (a temporary HOME, before the driver)

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / 'autopilot/skills/autopilot/scripts/autopilot.py'
sys.path.insert(0, str(DRIVER.parent))
from autopilot_driver import common, events, grouped, supervisor, timing, watch  # noqa: E402
from test_autopilot_flowwatch import Clocked, FlowState  # noqa: E402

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


class Held(Clocked):
    """flow next holds the routine lines of the sessions of a flow."""

    def session(self, name, *evs, **kw):
        """A session of the flow that a live worker watches, so it is no finding of its own."""
        sdir = self.make_session(self.flow, name, events=numbered(*evs), **kw)
        common.write_json(sdir / 'worker.json', {'pid': os.getpid(), 'worker': 'run-1'})
        return sdir

    def cursor(self):
        return common.read_json(self.state / 'flows' / self.flow / 'seen.json', {})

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

    def warnings(self, sup):
        return [e for e in sup.state['events'] if e['kind'] == 'router-warning']

    def test_a_line_without_a_timestamp_is_not_the_reason(self):
        sup = self.supervisor('20261201-100000-run-a')
        sup.read_line('[26-12-06 09:54:59] agrouter: warning: claude availability unknown:')
        sup.read_line('not_reported')
        self.assertEqual([e['text'] for e in self.warnings(sup)],
                         ['claude availability unknown:'])


if __name__ == '__main__':
    unittest.main()
