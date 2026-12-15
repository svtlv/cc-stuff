"""conductfix: the fix cycle of the end stages (Story 12), the events `ci-failed` and
`merge-conflict`.

The classes start no process. They call `conductfix.handle` in this process over the fixture of
test_autopilot_conductor_fail: a complex flow after `design start`, and the fake decision launch
with a fake `claude` on the program lookup (the test writes the end and the result.json of each
decision model by hand). The lookup of the checks is a fake too. The limit question of the caller
is a function that records its calls. `wake.deliver` refuses each call.
"""
import functools
from pathlib import Path
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)
from autopilot_driver import ciwait, conductfix, conductprompt, flows  # noqa: E402
import test_autopilot_conductor_fail as fail_tests  # noqa: E402  (no test runs twice)

CI, MERGE, FIXED, WAIT = conductfix.CI, conductfix.MERGE, conductfix.FIXED, conductfix.WAIT
USER, LATER = conductfix.USER, conductfix.LATER
PR = 'https://github.com/o/r/pull/7'
RUN = '20261210-120000-run-s1'
RETRY, STOP = conductprompt.RETRY, conductprompt.STOP


class FixCase(fail_tests.FailCase):
    """Story 1 after its run: its checks failed, or its merge stopped on a conflict."""

    def setUp(self):
        super().setUp()
        self.asks = []
        # the publish of the story is complete: a request, and the commit that it pushed
        flows.record_step(self.flow, '1', pr=PR, published_sha='sha-1')
        self.checks = {'result': 'failed', 'failed': 1, 'total': 2}
        for target, name, value in ((ciwait, 'look_up', lambda url, folder=None: self.checks),
                                    (ciwait, 'POLL_S', 0)):  # failed checks are final at once
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    # the call of the end stages -------------------------------------------------------------------

    def limit_question(self, why):
        """The question function of the caller; a test can give another result."""
        self.asks.append(why)

    def handle(self, event=CI, sid='1', gone=None):
        subject = {'story': sid, 'pr': PR} if event == CI else {'story': sid}
        facts = {'session': RUN, 'pr': PR, 'checks': {'failed': 2, 'total': 5},
                 'branch': 'epic/digest', 'worktree': '/wt/epic', 'conflicts': ['src/app.py']}
        return conductfix.handle(
            self.conductor, sid, self.story(sid), event, subject,
            functools.partial(conductfix.event_text, event, self.flow, sid, facts),
            self.limit_question, gone)

    def cycle(self, event=CI, sid='1'):
        return conductfix.entry_of(self.story(sid), event)

    # the outcomes of the model --------------------------------------------------------------------

    def first(self, event=CI, sid='1'):
        """The first attempt runs; its ref."""
        self.assertEqual(self.handle(event, sid), WAIT)
        return self.cycle(event, sid)['refs'][-1]

    def gives_up(self, ref, then, event=CI):
        """The decision of ref gives up, and the user picks `then` in its driver question."""
        qid = self.model_gives_up(ref)
        self.assertEqual(self.handle(event), WAIT)  # its driver question waits
        self.assertEqual(self.cycle(event)['refs'][-1], ref)
        self.choose(qid, then)

    def two_attempts(self, event=CI):
        """Both attempts of the cycle give up, and the user wants one more try each time."""
        self.gives_up(self.first(event), RETRY, event)
        self.assertEqual(self.handle(event), WAIT)
        self.gives_up(self.cycle(event)['refs'][-1], RETRY, event)


class Limits(FixCase):
    """Two attempts, then the limit question; `renew` starts a new cycle."""

    def test_a_cycle_is_idle_before_its_first_attempt_and_at_its_limit_only(self):
        self.assertTrue(conductfix.idle(self.story('1')))
        self.assertEqual(self.handle(), WAIT)  # the first attempt runs
        self.assertFalse(conductfix.idle(self.story('1')))
        self.two_attempts(CI)
        self.assertEqual(self.handle(), WAIT)  # the limit
        self.assertTrue(conductfix.idle(self.story('1')))


if __name__ == '__main__':
    unittest.main()
