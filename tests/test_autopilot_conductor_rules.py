"""Story 11: the rules of the user for the conductor (`conductrules`).

Each test has its own temporary state folder. No test starts a conductor, a runner or a model.
"""
import argparse
import contextlib
import io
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
from autopilot_driver import answers, common, conductrules  # noqa: E402
from autopilot_driver.patterns import (  # noqa: E402
    REVIEW_ALL, REVIEW_APPLY_Q, REVIEW_EXTERNAL, REVIEW_NONE, REVIEW_PICK_Q, REVIEW_SAME,
    REVIEW_SKIP)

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


def findings(options=(REVIEW_ALL, REVIEW_NONE), kind='choice'):
    """A findings question of a plan review."""
    return {'id': 9, 'kind': kind, 'question': REVIEW_APPLY_Q, 'options': list(options),
            'review': {'step': 'apply', 'round': 1, 'plan_file': 'docs/plans/p.md',
                       'findings': [{'n': 1, 'severity': 'MAJOR', 'text': 'x'}],
                       'default': {'answer': '1', 'reason': 'applies the major findings'}}}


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

    def values(self):
        return {name: rule.value for name, rule in conductrules.rules(FLOW).items()}


class Parse(TempCase):
    """rules, skip_review, skip_plan_review and reviewer."""

    def test_a_flow_with_no_log_has_no_rule(self):
        self.assertEqual(conductrules.rules(FLOW), {})
        self.assertFalse(conductrules.skip_review(FLOW))
        self.assertFalse(conductrules.skip_plan_review(FLOW))
        self.assertIsNone(conductrules.reviewer(FLOW))

    def test_each_rule_is_read(self):
        self.log('rule: skip-review')
        self.log('rule: skip-plan-review')
        self.log('rule: reviewer codex')
        self.assertEqual(self.values(), {'skip-review': True, 'skip-plan-review': True,
                                         'reviewer': 'codex'})
        self.assertTrue(conductrules.skip_review(FLOW))
        self.assertTrue(conductrules.skip_plan_review(FLOW))
        self.assertEqual(conductrules.reviewer(FLOW), 'codex')
        self.assertEqual(conductrules.rules(FLOW)['reviewer'].text, 'rule: reviewer codex')

    def test_the_newest_entry_of_a_name_wins(self):
        self.log('rule: reviewer codex')
        self.log('rule: skip-review')
        self.log('rule: reviewer claude')
        self.log('rule: skip-review off')
        self.assertEqual(conductrules.reviewer(FLOW), 'claude')
        self.assertFalse(conductrules.skip_review(FLOW))
        self.log('rule: skip-review on')
        self.assertTrue(conductrules.skip_review(FLOW))

    def test_an_entry_by_another_sender_is_no_rule(self):
        for by in ('agent', 'auto', 'autopilot'):
            self.log('rule: skip-review', by=by)
        self.assertEqual(conductrules.rules(FLOW), {})

    def test_a_text_with_no_rule_prefix_is_ignored(self):
        for text in ('skip-review', 'please rule: skip-review', 'no plan reviews', ''):
            self.log(text)
        self.assertEqual(conductrules.rules(FLOW), {})

    def test_an_unknown_name_or_argument_keeps_the_earlier_rule(self):
        self.log('rule: reviewer codex')
        self.log('rule: skip-review')
        for text in ('rule: reviewer gemini', 'rule: reviewer', 'rule: skip-review maybe',
                     'rule: skip-everything', 'rule: reviewer claude now'):
            self.log(text)
        self.assertEqual(self.values(), {'reviewer': 'codex', 'skip-review': True})

    def test_case_and_space_do_not_matter(self):
        self.log('Rule:  Reviewer   CLAUDE ')
        self.assertEqual(conductrules.reviewer(FLOW), 'claude')

    def test_the_log_command_of_the_orchestrator_writes_a_rule(self):
        args = argparse.Namespace(session=None, flow=FLOW, kind='decision', by='user',
                                  text='rule: skip-plan-review', reason='the user said so',
                                  question=None, waited=None)
        with contextlib.redirect_stdout(io.StringIO()):
            answers.cmd_log(args)
        self.assertTrue(conductrules.skip_plan_review(FLOW))

    def test_parse_skips_bad_entries(self):
        self.assertEqual(conductrules.parse([None, 'text', {'by': 'user'},
                                             {'by': 'user', 'text': 42}]), {})


class ReviewAnswer(TempCase):
    """review_answer: the answer of a plan review prompt from the rules."""

    def answer(self, waiting, **kw):
        return conductrules.review_answer(FLOW, waiting, **kw)

    def test_no_rule_gives_no_answer(self):
        self.assertIsNone(self.answer(pick()))
        self.assertIsNone(self.answer(findings()))

    def test_skip_plan_review_skips_the_pick(self):
        self.log('rule: skip-plan-review')
        send, summary, reason = self.answer(pick())
        self.assertEqual((send, summary), ('3\n', REVIEW_SKIP))
        self.assertEqual(reason, 'the rule of the user: rule: skip-plan-review')
        # a question prompt (the runner's fzf form) takes the option text
        self.assertEqual(self.answer(pick(kind='question'))[:2], (REVIEW_SKIP + '\n', REVIEW_SKIP))

    def test_skip_plan_review_applies_no_finding(self):
        self.log('rule: skip-plan-review')
        self.assertEqual(self.answer(findings())[:2], ('2\n', REVIEW_NONE))

    def test_an_answer_the_prompt_does_not_offer_is_none(self):
        self.log('rule: skip-plan-review')
        self.assertIsNone(self.answer(pick(options=[REVIEW_EXTERNAL, REVIEW_SAME])))
        self.assertIsNone(self.answer(findings(options=[REVIEW_ALL])))

    def test_the_reviewer_rule_picks_the_option_that_runs_that_cli(self):
        cases = [('codex', 'claude', 'codex', REVIEW_EXTERNAL, '1\n'),
                 ('claude', 'claude', 'codex', REVIEW_SAME, '2\n'),
                 ('codex', 'codex', 'codex', REVIEW_SAME, '2\n')]
        for name, executor, tool, option, send in cases:
            with self.subTest(reviewer=name, executor=executor):
                self.log(f'rule: reviewer {name}')
                got = self.answer(pick(), executor=executor, external_tool=tool)
                self.assertEqual(got, (send, option, f'the rule of the user: rule: reviewer {name}'))

    def test_a_reviewer_that_is_not_offered_gives_no_answer(self):
        self.log('rule: reviewer codex')  # the Codex executor offers no external reviewer
        self.assertIsNone(self.answer(pick(options=[REVIEW_SAME, REVIEW_SKIP]),
                                      executor='claude', external_tool='codex'))
        self.assertIsNone(self.answer(pick(), executor='claude', external_tool='custom'))

    def test_the_reviewer_rule_keeps_a_skip_default(self):
        self.log('rule: reviewer claude')
        why = 'one review round already revised the plan'
        send, summary, reason = self.answer(pick(default=REVIEW_SKIP, reason=why))
        self.assertEqual((send, summary), ('3\n', REVIEW_SKIP))
        self.assertEqual(reason, f'the rule of the user: rule: reviewer claude; {why}')

    def test_the_reviewer_rule_does_not_answer_the_findings(self):
        self.log('rule: reviewer claude')
        self.assertIsNone(self.answer(findings()))

    def test_skip_plan_review_off_gives_the_reviewer_rule_back(self):
        self.log('rule: reviewer claude')
        self.log('rule: skip-plan-review')
        self.assertEqual(self.answer(pick())[1], REVIEW_SKIP)
        self.log('rule: skip-plan-review off')
        self.assertEqual(self.answer(pick())[1], REVIEW_SAME)

    def test_a_design_review_or_another_prompt_gets_no_answer(self):
        self.log('rule: skip-plan-review')
        self.assertIsNone(self.answer(pick(noun='design')))
        other = {'id': 3, 'kind': 'question', 'question': 'Which database?',
                 'options': ['A', REVIEW_SKIP]}
        self.assertIsNone(self.answer(other))
        self.assertIsNone(self.answer({'id': 4, 'kind': 'yesno', 'question': REVIEW_PICK_Q,
                                       'review': pick()['review']}))


if __name__ == '__main__':
    unittest.main()
