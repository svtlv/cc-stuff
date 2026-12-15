"""Autopilot: `[timeouts] decide = 0` means that nobody is asked the implement question."""
import os
from pathlib import Path
import sys
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / 'autopilot/skills/autopilot/scripts/autopilot.py'
sys.path.insert(0, str(DRIVER.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from autopilot_driver import common, flows, flowwatch, questions, timing, watch  # noqa: E402
from test_autopilot_flows import FlowRepo  # noqa: E402
from test_autopilot_questions import default_policy  # noqa: E402

PLACE = 'Implement Story 1 → implement in /work/story-1'


class Decide(FlowRepo):
    """A flow with the built-in response times; set_decide overrides the `decide` timeout."""

    def setUp(self):
        super().setUp()
        default_policy(self)
        self.env['AUTOPILOT_TIMEOUTS'] = ''
        self.flow = flows.start_flow('simple', 'add caching', str(self.repo))['flow']

    def set_decide(self, value):
        os.environ['AUTOPILOT_TIMEOUTS'] = f'decide={value}'  # default_policy puts it back
        self.env['AUTOPILOT_TIMEOUTS'] = f'decide={value}'

    def add(self, question='Implement the plan?', decision='decide', **kw):
        kw.setdefault('kind', 'yesno')
        kw.setdefault('recommend', 1)
        return questions.add(self.flow, 'simple-1', question, 'the plan is small', decision, **kw)

    def log_not_asked(self, text=PLACE):
        """The command that a worker runs in place of the implement question."""
        self.ap('log', '--flow', self.flow, '--kind', 'decision', '--by', 'auto', '--question',
                'Implement Story 1?', '--text', text, '--reason', timing.NOT_ASKED)

    def next(self):
        return flowwatch.flow_next(self.flow, 0)  # one check, no wait


class Policy(Decide):

    def test_zero_and_now_mean_a_zero_timeout_without_a_reminder(self):
        for value in ('0', '0s', 'now', ' NOW '):
            with self.subTest(value=value):
                self.set_decide(value)
                rule = timing.load_policy()['decide']
                self.assertEqual((rule['timeout'], rule['remind_before']), (0, None))


class Watch(Decide):

    def test_the_worker_log_makes_no_question_and_is_posted_once(self):
        self.set_decide('0')
        self.log_not_asked()
        self.assertEqual(flows.flow_questions(self.flow), [])
        line = f'⏩ {PLACE} (decide = 0)'
        out = self.next()
        self.assertEqual((out['updates'], out['heartbeat'], out['question']), ([line], False, None))
        self.assertIn(line, flowwatch.flow_text(out).splitlines())
        to_post = common.read_json(self.state / 'flows' / self.flow / watch.TO_POST)
        self.assertEqual(to_post['lines'], [line])
        again = self.next()
        self.assertEqual((again['updates'], again['heartbeat']), ([], True))
        self.log_not_asked('Implement Story 2 → implement in /work/story-2')
        self.assertEqual(self.next()['updates'],
                         ['⏩ Implement Story 2 → implement in /work/story-2 (decide = 0)'])


if __name__ == '__main__':
    unittest.main()
