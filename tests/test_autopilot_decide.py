"""Autopilot: `[timeouts] decide = 0` means that nobody is asked the implement question."""
import os
from pathlib import Path
import sys
import unittest
import unittest.mock

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / 'autopilot/skills/autopilot/scripts/autopilot.py'
sys.path.insert(0, str(DRIVER.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from autopilot_driver import (  # noqa: E402
    common, flows, flowwatch, questions, templates, timing, watch)
from test_autopilot_flows import FlowRepo  # noqa: E402
from test_autopilot_questions import Killed, default_policy  # noqa: E402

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

    def log_lines(self):
        return common.read_jsonl(self.state / 'flows' / self.flow / 'decisions.jsonl')


class Policy(Decide):

    def test_zero_and_now_mean_a_zero_timeout_without_a_reminder(self):
        for value in ('0', '0s', 'now', ' NOW '):
            with self.subTest(value=value):
                self.set_decide(value)
                rule = timing.load_policy()['decide']
                self.assertEqual((rule['timeout'], rule['remind_before']), (0, None))

    def test_the_default_stays_an_hour_with_a_reminder(self):
        rule = timing.load_policy()['decide']
        self.assertEqual((rule['timeout'], rule['remind_before']), (3600, 900))

    def test_the_config_template_names_the_zero(self):
        self.assertIn('# decide: implement or stop after the plan explanation; 0: do not ask',
                      templates.autopilot_template())


class Queue(Decide):

    def test_a_decide_question_is_answered_at_once_by_auto(self):
        self.set_decide('0')
        first = self.add('Which store?', 'choice', kind=None, options=['SQLite', 'Files'])
        out = self.add()  # not the head: it is answered all the same
        self.assertEqual((out['state'], out['position']), ('answered', None))
        self.assertEqual((out['answer']['by'], out['answer']['summary'], out['answer']['reason']),
                         ('auto', 'yes', timing.NOT_ASKED))
        listed = questions.list_questions(self.flow)
        self.assertEqual((listed['head'], listed['open']), (first['qid'], 1))
        self.assertEqual([(d['kind'], d['by'], d['reason'], d['qid']) for d in self.log_lines()],
                         [('answer', 'auto', timing.NOT_ASKED, out['qid'])])

    def test_the_default_still_asks(self):
        out = self.add()
        self.assertEqual((out['state'], out['head']), ('open', True))
        self.assertEqual(questions.poll(self.flow)[1]['qid'], out['qid'])
        self.assertEqual(self.log_lines(), [])

    def test_a_question_without_a_recommendation_still_waits(self):
        self.set_decide('0')
        out = self.add('No place for the run?', kind='question', recommend=None)
        self.assertEqual((out['state'], out['never_expires']), ('open', True))
        self.assertIsNone(questions.shown(out['qid'])['auto_answer_in_s'])

    def test_the_cli_reads_the_repository_config(self):
        self.write('.autopilot/config', '[timeouts]\ndecide = 0\n')
        out = self.ap('question', 'add', '--flow', self.flow, '--from', 'simple-1', '--kind',
                      'yesno', '--question', 'Implement the plan?', '--recommend', '1',
                      '--reason', 'the plan is small', '--decision', 'decide')
        self.assertEqual((out['state'], out['answer']['by']), ('answered', 'auto'))

    def stopped_add(self):
        """A decide question whose add stopped after it saved the record."""
        self.set_decide('0')
        with unittest.mock.patch.object(questions, 'settle', side_effect=Killed('answer')):
            with self.assertRaises(Killed):
                self.add()
        q, = flows.flow_questions(self.flow)
        self.assertEqual(q['state'], 'open')
        return q

    def test_the_next_queue_call_finishes_a_stopped_add(self):
        qid = self.stopped_add()['qid']
        found, head, _ = questions.poll(self.flow)
        self.assertIsNone(head)
        self.assertEqual([(q['qid'], q['state'], q['answer']['by'], q['answer']['reason'])
                          for q in found], [(qid, 'answered', 'auto', timing.NOT_ASKED)])

    def test_a_stuck_journal_keeps_the_question_open(self):
        qid = self.stopped_add()['qid']
        ops = common.make_dirs(self.state / 'flows' / self.flow / 'ops')
        common.write_text_atomic(ops / f'answer-{qid}.json', 'not json')
        found, head, _ = questions.poll(self.flow)
        self.assertEqual((head['qid'], found[0]['state']), (qid, 'open'))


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

    def test_another_auto_decision_is_not_posted(self):
        self.ap('log', '--flow', self.flow, '--kind', 'decision', '--by', 'auto', '--text',
                'took the default', '--reason', 'no reply')
        self.assertEqual(self.next()['updates'], [])

    def test_an_answered_question_is_not_shown_as_a_timeout(self):
        self.set_decide('0')
        self.add()
        out = self.next()
        self.assertEqual(out['updates'], [])  # the closed question is its one line
        text = flowwatch.flow_text(out)
        self.assertIn('⏩ Implement the plan? → yes (decide = 0)', text.splitlines())
        self.assertNotIn('⏱', text)
        self.assertNotIn('⏩', flowwatch.flow_text(self.next()))


class Report(Decide):

    def test_the_decisions_are_without_the_user_but_are_no_timeouts(self):
        self.set_decide('0')
        self.log_not_asked()
        self.add()
        self.ap('log', '--flow', self.flow, '--kind', 'decision', '--by', 'auto', '--text',
                'took the default', '--reason', 'no reply')
        out = self.ap('report', '--flow', self.flow)
        self.assertEqual(sorted((d['chosen'], d['by'], d['reason']) for d in out['without_user']),
                         sorted([(PLACE, 'auto', timing.NOT_ASKED),
                                 ('yes', 'auto', timing.NOT_ASKED),
                                 ('took the default', 'auto', 'no reply')]))
        self.assertEqual([d['chosen'] for d in out['timeouts']], ['took the default'])


if __name__ == '__main__':
    unittest.main()
