"""Story 11: the rules of the user for the conductor (`conductrules`).

Each test has its own temporary state folder. No test starts a conductor, a runner or a model.
"""
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
from autopilot_driver import common, conductrules  # noqa: E402
from autopilot_driver.patterns import (  # noqa: E402
    REVIEW_EXTERNAL, REVIEW_PICK_Q, REVIEW_SAME, REVIEW_SKIP)

FLOW = 'flow-20261210-050000-abcd'
PICK = [REVIEW_EXTERNAL, REVIEW_SAME, REVIEW_SKIP]


def pick(options=PICK, kind='choice', default=REVIEW_EXTERNAL, noun=None, reason='why'):
    """A reviewer pick prompt of a plan session."""
    review = {'step': 'pick', 'round': 1, 'plan_file': 'docs/plans/p.md',
              'default': {'answer': default, 'reason': reason}}
    if noun:
        review['noun'] = noun
    return {'id': 7, 'kind': kind, 'question': REVIEW_PICK_Q, 'options': list(options),
            'review': review}


class TempCase(unittest.TestCase):
    """A temporary state folder with one flow and its decision log."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='ap-conductrules-')).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        env = mock.patch.dict(os.environ, {'AUTOPILOT_STATE_DIR': str(self.tmp / 'state')})
        env.start()
        self.addCleanup(env.stop)
        self.folder = common.flow_dir(FLOW, create=True)
        common.write_json(self.folder / 'flow.json',
                          {'flow': FLOW, 'kind': 'complex', 'state': 'active'})

    def log(self, text, by='user', kind='decision'):
        common.log_decision(self.folder, kind=kind, by=by, text=text, reason=None)


class Parse(TempCase):
    """rules, skip_review, skip_plan_review and reviewer."""

    def test_a_flow_with_no_log_has_no_rule(self):
        self.assertEqual(conductrules.rules(FLOW), {})
        self.assertFalse(conductrules.skip_review(FLOW))
        self.assertFalse(conductrules.skip_plan_review(FLOW))
        self.assertIsNone(conductrules.reviewer(FLOW))


class ReviewAnswer(TempCase):
    """review_answer: the answer of a plan review prompt from the rules."""

    def answer(self, waiting, **kw):
        return conductrules.review_answer(FLOW, waiting, **kw)

    def test_the_reviewer_rule_picks_the_option_that_runs_that_cli(self):
        cases = [('codex', 'claude', 'codex', REVIEW_EXTERNAL, '1\n'),
                 ('claude', 'claude', 'codex', REVIEW_SAME, '2\n'),
                 ('codex', 'codex', 'codex', REVIEW_SAME, '2\n')]
        for name, executor, tool, option, send in cases:
            with self.subTest(reviewer=name, executor=executor):
                self.log(f'rule: reviewer {name}')
                got = self.answer(pick(), executor=executor, external_tool=tool)
                self.assertEqual(got, (send, option, f'the rule of the user: rule: reviewer {name}'))


if __name__ == '__main__':
    unittest.main()
