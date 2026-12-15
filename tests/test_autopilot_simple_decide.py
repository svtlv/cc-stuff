"""simpledecide: the explanation, the implement question and its answers of a SIMPLE flow
(Story 15).

The classes start no process. They call `Conductor.step` in this process, as
test_autopilot_conductor_simple does, over a flow that started with a plan file. The decision model
is the fake launch of test_autopilot_decision: the test writes its end and its result.json. The
repository is a real Git repository in a temporary folder, so `AP place` gives real places.
"""
import os
from pathlib import Path
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)
from autopilot_driver import flows, questions, simpleexplain  # noqa: E402
import test_autopilot_conductor_simple as simple  # noqa: E402  (no test runs twice)
from test_autopilot_conductor_prompt import Killed  # noqa: E402
from test_autopilot_conductor_simple import PLAN_TEXT  # noqa: E402
from test_autopilot_flows import git  # noqa: E402

NEW_PLAN = PLAN_TEXT + '\n### Task 2: Redis\n\n- [ ] add the Redis store\n- [ ] write tests\n'
NEWER_PLAN = NEW_PLAN + '\n### Task 3: the guide\n\n- [ ] write the guide\n- [ ] write tests\n'
UNASKED = {'AUTOPILOT_TIMEOUTS': 'decide=0'}


class DecideCase(simple.SimpleCase):
    """A SIMPLE flow whose given plan passed the plan check."""

    TIMEOUTS = {}  # more environment for the class, after the policy of the fixture

    def setUp(self):
        super().setUp()
        patcher = mock.patch.dict(os.environ, self.TIMEOUTS)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.given()
        self.step()

    # helpers ------------------------------------------------------------------------------------

    def steps(self, n):
        for _ in range(n):
            self.assertIsNone(self.step())

    def asked(self, text=simpleexplain.QUESTION):
        """The questions of the flow with this text, oldest first."""
        return [q for q in flows.flow_questions(self.flow) if q['question'] == text]

    def question(self):
        """The newest implement question; the pass that adds it is the next one."""
        self.steps(1)
        return self.asked()[-1]

    def choose(self, option, text=None):
        """The user answers the newest implement question with the option that starts with this."""
        q = self.asked()[-1]
        n = next(n for n, o in enumerate(q['options'], 1) if o.startswith(option))
        return questions.answer(q['qid'], choice=n, text=text)

    def assert_stopped(self, out, reason):
        self.assertEqual((out['conductor'], out['reason']), ('stopped', reason))
        self.assertEqual(self.record()['state'], 'stopped')
        self.assertIn(flows.load_flow(self.flow)['state'], flows.STOP_STATES)


class Explain(DecideCase):
    """The stage `explain`: the explanation file, then one question."""

    def test_with_no_place_a_stop_word_stops_the_flow(self):
        git(self.repo, 'checkout', '-q', '--detach')
        self.steps(1)
        [q] = self.asks()
        questions.answer(q['qid'], text='stop')
        self.assert_stopped(self.step(), f"the driver question {q['qid']}: stop")


class Revision(DecideCase):
    """`Revise the plan`: one `plan-change` decision, the plan check, then a new question."""

    def setUp(self):
        super().setUp()
        self.q = self.question()


class Restarts(DecideCase):
    """A kill in these stages asks nothing twice and starts no second decision."""

    def killed(self, target, name, after=True):
        """One pass that dies in the function name of target, after its work or before it."""
        real, dead = getattr(target, name), []

        def call(*args, **kwargs):
            out = real(*args, **kwargs) if after else None
            dead.append(out)
            raise Killed(name)
        with mock.patch.object(target, name, call), self.assertRaises(Killed):
            self.step()
        self.assertEqual(len(dead), 1)
        self.new_conductor()

    def test_a_kill_after_the_question_for_the_text_asks_no_second_one(self):
        self.question()
        self.choose(simpleexplain.REVISE)
        self.steps(1)
        self.killed(questions, 'add')
        self.steps(2)
        self.assertEqual(len(self.asked('Revision 1 of the plan: what must change?')), 1)


if __name__ == '__main__':
    unittest.main()
