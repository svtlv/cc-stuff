"""Autopilot 2: the question queue of a flow (question add, shown, wait, answer, extend, list)."""
import argparse
import contextlib
import io
import json
import os
import shutil
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / 'autopilot/skills/autopilot/scripts/autopilot.py'
sys.path.insert(0, str(DRIVER.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from autopilot_driver import (  # noqa: E402
    answers, backlog, cli, common, delivery, design, flowdone, flows, flowwatch, hooks, qshow,
    questions, supervisor, timing, watch)
from autopilot_driver.supervisor import prompts  # noqa: E402
import autopilot_ready  # noqa: E402
import test_autopilot  # noqa: E402  (a module import: its test classes do not run twice)
from test_autopilot_flows import FlowRepo  # noqa: E402

CHOICE = {'id': 3, 'kind': 'choice', 'question': 'Pick a store', 'options': ['SQLite', 'Files'],
          'free_text': False, 'queue': True, 'deadline': None}


class Killed(BaseException):
    """The in-process stand-in of a kill at a crash point: no except clause catches it."""


@contextlib.contextmanager
def killed_at(point):
    """common.crash_point raises Killed at point (the real one ends the process)."""
    def crash(name):
        if name == point:
            raise Killed(name)
    with unittest.mock.patch.object(common, 'crash_point', crash):
        yield


def default_policy(test):
    """Only the built-in response times: no global, repository or environment overrides."""
    for patcher in (unittest.mock.patch.object(timing, 'autopilot_config_paths',
                                               lambda repo=None: []),
                    unittest.mock.patch.dict(os.environ, {'AUTOPILOT_TIMEOUTS': ''})):
        patcher.start()
        test.addCleanup(patcher.stop)


class Queue(FlowRepo):
    """The queue functions in this process, with a clock the test moves."""

    def setUp(self):
        super().setUp()
        default_policy(self)
        self.clock = 1_000_000.0
        patcher = unittest.mock.patch.object(questions, 'now', lambda: self.clock)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.flow = flows.start_flow('simple', 'add caching', str(self.repo))['flow']

    def add(self, question='Which store?', **kw):
        kw.setdefault('options', ['SQLite', 'Files'])
        kw.setdefault('recommend', 1)
        return questions.add(self.flow, kw.pop('sender', 'worker-1'), question,
                             kw.pop('reason', 'fewer services'),
                             kw.pop('decision', 'choice'), **kw)

    def get(self, qid):
        return next(q for q in questions.list_questions(self.flow)['questions']
                    if q['qid'] == qid)

    def flow_log(self):
        path = self.state / 'flows' / self.flow / 'decisions.jsonl'
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]

    def session(self, waiting, status='waiting', flow=None):
        """A runner session of the flow that waits on the prompt waiting (no supervisor)."""
        sdir = self.state / 'sessions' / f'20261201-120000-run-{len(list(self.state.glob("sessions/*")))}'
        (sdir / 'inbox').mkdir(parents=True)
        common.write_json(sdir / 'session.json', {'kind': 'run', 'flow': flow or self.flow,
                                                  'queue_prompts': True})
        common.write_json(sdir / 'state.json', {'status': status, 'waiting': waiting, 'seq': 5})
        return sdir

    @staticmethod
    def inbox(sdir):
        return [json.loads(p.read_text(encoding='utf-8'))
                for p in sorted((sdir / 'inbox').glob('*.json'))]


class DoneFlow(Queue):
    """A done flow shows no open question: a command that died after it saved `done` left one."""

    def test_the_queue_cancels_what_a_dead_command_left_open(self):
        qid = self.add()['qid']
        with flows.edit_flow(self.flow) as info:
            info['state'] = flows.DONE
        listed = questions.list_questions(self.flow)
        self.assertEqual([q['state'] for q in listed['questions']], ['cancelled'])
        self.assertEqual(self.get(qid)['stale_reason'], 'the flow is done')
        with self.assertRaises(questions.QuestionError):
            questions.answer(qid, choice=1)

    def test_a_flow_that_opens_again_does_not_bring_the_old_question_back(self):
        for opens in ('question', 'runner'):
            with self.subTest(opens):
                old = self.add()['qid']
                with flows.edit_flow(self.flow) as info:  # the command dies after this write
                    self.assertIsNone(flowdone.close(info, 'the publish ended'))
                if opens == 'runner':
                    flowdone.reopen(self.flow)
                new = self.add('Which name?')
                self.assertEqual(flows.load_flow(self.flow)['state'], 'active')
                self.assertEqual((self.get(old)['state'], self.get(new['qid'])['state']),
                                 ('cancelled', 'open'))
                self.assertTrue(self.get(new['qid'])['head'])
                questions.cancel(self.flow, 'the end of this case')

    def test_a_question_that_is_saved_while_the_flow_ends_and_opens_again_is_cancelled(self):
        real = questions.load_policy

        def ends():  # `add` read the active flow, and it did not save its question yet
            with flows.edit_flow(self.flow) as info:
                self.assertIsNone(flowdone.close(info, 'the publish ended'))
            flowdone.reopen(self.flow)
            return real()
        with mock.patch.object(questions, 'load_policy', ends):
            old = self.add()['qid']
        new = self.add('Which name?')['qid']
        self.assertEqual((self.get(old)['state'], self.get(new)['state']), ('cancelled', 'open'))

    def test_an_answer_that_a_kill_stopped_does_not_bring_a_cancelled_question_back(self):
        for swept in (False, True):  # True: a queue call came while the flow was done
            with self.subTest(swept=swept):
                old = self.add()['qid']
                with mock.patch.object(delivery, 'save_answer', side_effect=KeyboardInterrupt), \
                        self.assertRaises(KeyboardInterrupt):
                    questions.answer(old, choice=1)
                ops = common.flow_dir(self.flow) / 'ops'
                self.assertTrue((ops / f'answer-{old}.json').exists())
                with flows.edit_flow(self.flow) as info:
                    self.assertIsNone(flowdone.close(info, 'the publish ended'))
                if swept:
                    self.assertEqual(self.get(old)['state'], 'cancelled')
                flowdone.reopen(self.flow)
                self.assertEqual(self.get(old)['state'], 'cancelled')
                self.assertEqual(self.get(old)['state'], 'cancelled')  # also on the next call
                self.assertFalse((ops / f'answer-{old}.json').exists())

    def test_the_end_of_the_flow_keeps_a_question_of_a_run_that_opened_it_again(self):
        old = self.add()['qid']
        with flows.edit_flow(self.flow) as info:
            flowdone.close(info, 'the publish ended')
        flowdone.reopen(self.flow)
        new = self.add('Which name?')['qid']
        questions.cancel(self.flow)  # the process that ended the flow comes late
        self.assertEqual((self.get(old)['state'], self.get(new)['state']), ('cancelled', 'open'))


class FifoAndTimers(Queue):

    def test_fifo_order_and_one_running_timer(self):
        first, second, third = (self.add(f'Question {n}?')['qid'] for n in (1, 2, 3))
        self.assertEqual(first, f'{self.flow}.q1')
        listed = questions.list_questions(self.flow)
        self.assertEqual((listed['head'], listed['open']), (first, 3))
        self.assertEqual([q['position'] for q in listed['questions']], [1, 2, 3])
        with self.assertRaisesRegex(questions.QuestionError, f'show {first} first'):
            questions.shown(second)
        out = questions.shown(first)
        self.assertEqual((out['head'], out['shown'], out['auto_answer_in_s']), (True, True, 600))
        self.assertFalse(out['already_shown'])
        self.assertEqual([self.get(q)['auto_answer_in_s'] for q in (second, third)], [None, None])
        questions.answer(first, choice=2, by='user')
        self.assertEqual(questions.list_questions(self.flow)['head'], second)
        # the new head has no timer until the orchestrator shows it
        self.clock += 7200
        self.assertEqual(self.get(second)['state'], 'open')
        self.assertIsNone(self.get(second)['auto_answer_in_s'])
        self.assertEqual(questions.shown(second)['auto_answer_in_s'], 600)
        self.assertEqual(flows.status(self.flow)['questions'],
                         {'open': 2, 'head': second, 'head_shown': True})

    def test_no_expiry_before_shown_then_the_recommendation_by_auto(self):
        qid = self.add(recommend=2)['qid']
        self.clock += 30 * 24 * 3600
        self.assertEqual(self.get(qid)['state'], 'open')
        shown = questions.shown(qid)
        self.assertEqual(shown['auto_answer_in_s'], 600)
        self.clock += 300
        # shown again (a replay): the timer keeps its deadline
        again = questions.shown(qid)
        self.assertEqual((again['already_shown'], again['auto_answer_in_s']), (True, 300))
        self.clock += 301
        got = self.get(qid)
        self.assertEqual(got['state'], 'answered')
        self.assertEqual((got['answer']['by'], got['answer']['summary']), ('auto', 'Files'))
        self.assertEqual((got['answer']['waited_min'], got['answer']['recommended']), (10.0, True))
        log = self.flow_log()
        self.assertEqual(len(log), 1)
        self.assertEqual({k: log[0][k] for k in ('kind', 'by', 'answer', 'recommended', 'qid')},
                         {'kind': 'answer', 'by': 'auto', 'answer': 'Files',
                          'recommended': True, 'qid': qid})
        self.assertIn('took the recommended option. fewer services', log[0]['reason'])

    def test_a_head_with_a_reminder_stores_its_reminder_time(self):
        qid = self.add('Accept the epic?', kind='draft', options=None, recommend=1,
                       decision='design')['qid']
        out = questions.shown(qid)
        self.assertEqual(out['auto_answer_in_s'], 3600)
        self.assertEqual(out['remind_at'], self.clock + 3600 - 900)

    def test_a_reminder_set_to_never_stays_off(self):
        with unittest.mock.patch.dict(os.environ, {'AUTOPILOT_TIMEOUTS': 'choice.remind=never'}):
            qid = self.add()['qid']  # choice: 10 min wait, its reminder turned off
            out = questions.shown(qid)
        self.assertEqual(out['auto_answer_in_s'], 600)
        self.assertIsNone(out['remind_at'])

    def test_a_key_without_a_reminder_reminds_when_a_third_of_the_wait_is_left(self):
        qid = self.add()['qid']  # choice: 10 min and no reminder in the policy
        self.assertIsNone(questions.load_policy()['choice']['remind_before'])
        out = questions.shown(qid)
        self.assertEqual((out['auto_answer_in_s'], out['remind_at']), (600, self.clock + 400))
        questions.answer(qid, choice=1, by='user')
        triage = self.add('One story or an epic?', options=['one story', 'epic'],
                          decision='triage')['qid']
        self.assertEqual(questions.shown(triage)['remind_at'], self.clock + 600)  # 15 min wait
        questions.answer(triage, choice=1, by='user')
        # more time given before the show: a fixed wait and no reminder, as before
        later = self.add('Later?')['qid']
        questions.extend(later, by='30m')
        self.assertIsNone(questions.shown(later)['remind_at'])
        questions.answer(later, choice=1, by='user')
        # no timer or no auto-answer: nothing to remind of
        pick = self.add('Which plan?', decision='plan_pick')['qid']
        self.assertIsNone(questions.shown(pick)['remind_at'])
        questions.answer(pick, choice=1, by='user')
        free = self.add('Cache key?', options=None, recommend=None, decision='question')['qid']
        self.assertIsNone(questions.shown(free)['remind_at'])

    def test_extend_by_and_never(self):
        qid = self.add()['qid']
        questions.shown(qid)
        self.clock += 500
        out = questions.extend(qid, by='1h')
        self.assertEqual(out['auto_answer_in_s'], 3600)
        self.assertIsNone(out['remind_at'])
        self.clock += 1000
        self.assertEqual(self.get(qid)['state'], 'open')  # the old 600 s deadline is gone
        out = questions.extend(qid, never=True)
        self.assertEqual((out['auto_answer_in_s'], out['never_expires']), (None, True))
        self.clock += 10 * 3600
        self.assertEqual(self.get(qid)['state'], 'open')
        # more time again after never: the timer runs again
        self.assertEqual(questions.extend(qid, by='10m')['auto_answer_in_s'], 600)
        # more time for a question that is not shown yet: its timer starts with that time
        later = self.add('Later?')['qid']
        questions.extend(later, by='5m')
        self.assertIsNone(self.get(later)['auto_answer_in_s'])
        questions.answer(qid, choice=1, by='user')
        self.assertEqual(questions.shown(later)['auto_answer_in_s'], 300)
        notes = [e['text'] for e in self.flow_log() if e['kind'] == 'note']
        self.assertEqual(notes, ['more time to answer: 1h', 'more time to answer: no auto-answer',
                                 'more time to answer: 10m', 'more time to answer: 5m'])
        with self.assertRaisesRegex(questions.QuestionError, 'bad duration'):
            questions.extend(later, by='soon')

    def test_a_free_text_question_without_a_recommendation_never_expires(self):
        out = self.add('What should the cache key be?', options=None, recommend=None,
                       decision='question')
        self.assertEqual((out['kind'], out['never_expires'], out['recommended']),
                         ('question', True, None))
        questions.shown(out['qid'])
        self.clock += 30 * 24 * 3600
        waited = questions.wait(out['qid'], timeout=0)
        self.assertEqual((waited['state'], waited['auto_answer_in_s']), ('open', None))
        done = questions.answer(out['qid'], text='user id plus  day', by='user')
        self.assertEqual((done['state'], done['answer']['summary'], done['sent']),
                         ('answered', 'user id plus day', True))
        with self.assertRaisesRegex(questions.QuestionError, 'is answered .by user'):
            questions.answer(out['qid'], text='again', by='user')

    def test_a_policy_key_without_a_timeout_never_expires(self):
        qid = self.add(decision='plan_pick')['qid']
        questions.shown(qid)
        self.clock += 30 * 24 * 3600
        self.assertEqual(self.get(qid)['state'], 'open')

    def test_wait_returns_the_answer_given_from_another_process(self):
        qid = self.add()['qid']
        questions.shown(qid)
        timer = threading.Timer(0.3, questions.answer, (qid,), {'choice': 2, 'by': 'agent',
                                                                'reason': 'tests pass'})
        with unittest.mock.patch.object(questions, 'POLL_S', 0.05):
            timer.start()
            got = questions.wait(qid, timeout=20)
        timer.join()
        self.assertEqual((got['state'], got['answer']['by'], got['answer']['summary']),
                         ('answered', 'agent', 'Files'))
        self.assertEqual(self.flow_log()[-1]['reason'], 'tests pass')

    def test_unknown_question_bad_id_and_unknown_flow(self):
        with self.assertRaisesRegex(questions.QuestionError, 'bad question id'):
            questions.shown('q1')
        with self.assertRaisesRegex(questions.QuestionError, 'unknown question'):
            questions.shown(f'{self.flow}.q9')
        with self.assertRaisesRegex(flows.FlowError, 'unknown flow'):
            questions.shown('flow-none.q1')
        self.assertEqual(questions.parse_qid('flow-a.b.q12'), ('flow-a.b', 12))


class Kinds(Queue):

    def test_the_prompt_kinds_and_their_answers(self):
        yesno = self.add('Push now?', kind='yesno', options=None, recommend=None,
                         recommend_text='no', decision='yesno')
        self.assertEqual((yesno['options'], yesno['recommended']), (['yes', 'no'], 'no'))
        self.assertEqual(questions.answer(yesno['qid'], text='YES', by='user')['answer']['summary'],
                         'yes')
        draft = self.add('Accept the epic?', kind='draft', options=None, recommend=2,
                         recommend_text='split story 3', decision='design')
        self.assertEqual(draft['options'], ['accept', 'revise', 'edited', 'reject'])
        self.assertEqual(draft['recommended'], 'revise: split story 3')
        with self.assertRaisesRegex(questions.QuestionError, 'revise needs --text'):
            questions.answer(draft['qid'], action='revise', by='user')
        got = questions.answer(draft['qid'], action='revise', text='name the\nstories', by='user')
        self.assertEqual(got['answer']['summary'], 'revise: name the stories')
        choice = self.add('Which store?', recommend=None, recommend_text='Files')
        self.assertEqual(choice['recommended'], 'Files')
        with self.assertRaisesRegex(questions.QuestionError, 'matching an option'):
            questions.answer(choice['qid'], text='Redis', by='user')
        self.assertEqual(questions.answer(choice['qid'], text='SQLite', by='user')['answer']
                         ['choice'], 1)
        free = self.add('Which name?', kind='question', options=['cache', 'store'], recommend=1)
        self.assertEqual(questions.answer(free['qid'], text='kv', by='user')['answer']['summary'],
                         'kv')

    def test_a_choice_by_its_number_keeps_the_text_that_comes_with_it(self):
        choice = self.add('Implement the plan now?', options=['Implement', 'Revise the plan'])
        with self.assertRaisesRegex(questions.QuestionError, 'choice must be 1-2'):
            questions.answer(choice['qid'], choice=3, text='drop task 3')
        for _ in range(2):  # the same command again reports the answer
            got = questions.answer(choice['qid'], choice=2, text='drop\ntask 3')['answer']
            self.assertEqual((got['choice'], got['summary'], got['text']),
                             (2, 'Revise the plan', 'drop task 3'))
        plain = self.add('Which store?')
        for flags in ({'choice': 2}, {'text': 'Files'}):  # no text of its own
            self.assertIsNone(questions.resolve(
                {'kind': 'choice', 'options': plain['options']}, **flags)['text'])

    def test_bad_recommendations_and_inputs_are_refused(self):
        cases = [
            ({'recommend': 5}, 'bad recommendation: choice must be 1-2'),
            ({'recommend': None}, 'a choice question needs a recommendation'),
            ({'recommend': 1, 'recommend_text': 'SQLite'}, 'not both'),
            ({'recommend': None, 'recommend_text': 'Redis'}, 'bad recommendation: .*option'),
            ({'kind': 'yesno', 'options': None, 'recommend': None, 'recommend_text': 'maybe'},
             'bad recommendation: a yes/no question'),
            ({'kind': 'draft', 'options': None, 'recommend': 2}, 'revise needs --text'),
            ({'kind': 'draft', 'options': None, 'recommend': 3}, 'edited needs an edit'),
            ({'kind': 'draft', 'options': None, 'recommend': None}, 'needs a recommendation'),
            ({'kind': 'question', 'options': None, 'recommend': 1}, 'has no options'),
            ({'options': ['only']}, 'two or more --option'),
            ({'kind': 'poll', 'options': None, 'recommend': None}, "bad kind 'poll': use question"),
            ({'kind': 'yesno', 'options': ['ok', 'cancel']}, 'has the options yes, no'),
            ({'decision': 'nope'}, 'unknown decision'),
            ({'sender': ' '}, '--from is empty'),
            ({'details_file': '/no/such/file.md'}, 'details file not found'),
            ({'session': 'x'}, '--session and --prompt go together'),
        ]
        for kw, error in cases:
            with self.subTest(kw=kw), self.assertRaisesRegex(questions.QuestionError, error):
                self.add(**kw)
        self.assertEqual(questions.list_questions(self.flow)['questions'], [])

    def test_details_file_is_kept_with_an_absolute_path(self):
        details = self.write('details.md', '# Why\n')
        out = self.add(details_file=str(details))
        self.assertEqual(out['details_file'], str(details.resolve()))


class SessionQuestions(Queue):

    def test_the_answer_reaches_the_prompt_with_the_recorded_id(self):
        sdir = self.session(dict(CHOICE))
        out = self.add('Pick a store', options=None, recommend=2, session=sdir.name, prompt=3)
        self.assertEqual((out['kind'], out['options'], out['prompt_id'], out['session']),
                         ('choice', ['SQLite', 'Files'], 3, sdir.name))
        got = questions.answer(out['qid'], choice=2, by='user', reason='simple')
        self.assertEqual((got['state'], got['sent']), ('answered', True))
        self.assertEqual(self.inbox(sdir), [{
            'send': '2\n', 'summary': 'Files', 'by': 'user', 'reason': 'simple',
            'prompt_id': 3, 'qid': out['qid']}])
        self.assertEqual(common.read_json(sdir / 'answered.json'), {'prompt_id': 3})
        self.assertEqual(self.flow_log(), [])  # the supervisor logs it when it sends it

    def test_an_expired_session_question_sends_the_recommendation_by_auto(self):
        sdir = self.session(dict(CHOICE))
        qid = self.add('Pick a store', options=None, recommend=1, session=sdir.name,
                       prompt=3)['qid']
        questions.shown(qid)
        self.clock += 601
        self.assertEqual(self.get(qid)['state'], 'answered')
        msg = self.inbox(sdir)[0]
        self.assertEqual({k: msg[k] for k in ('send', 'by', 'recommended', 'waited_min', 'qid')},
                         {'send': '1\n', 'by': 'auto', 'recommended': True, 'waited_min': 10.0,
                          'qid': qid})

    def test_another_prompt_makes_the_question_stale_and_nothing_is_sent(self):
        sdir = self.session(dict(CHOICE))
        qid = self.add('Pick a store', options=None, session=sdir.name, prompt=3)['qid']
        common.write_json(sdir / 'state.json', {'status': 'waiting',
                                                'waiting': dict(CHOICE, id=4)})
        got = questions.answer(qid, choice=1, by='user')
        self.assertEqual((got['state'], got['sent']), ('stale', False))
        self.assertIn('prompt 4', got['stale_reason'])
        self.assertEqual(self.inbox(sdir), [])
        self.assertFalse((sdir / 'answered.json').exists())
        # a dropped prompt (the runner restarted) is found by any queue call
        sdir2 = self.session(dict(CHOICE))
        qid2 = self.add('Pick a store', options=None, session=sdir2.name, prompt=3)['qid']
        common.write_json(sdir2 / 'state.json', {'status': 'running', 'waiting': None})
        self.assertEqual(self.get(qid2)['state'], 'stale')
        self.assertIsNone(questions.list_questions(self.flow)['head'])
        notes = [e for e in self.flow_log() if e['kind'] == 'note']
        self.assertEqual([e['qid'] for e in notes], [qid, qid2])

    def test_add_checks_the_session_and_its_open_prompt(self):
        sdir = self.session(dict(CHOICE))
        other = flows.start_flow('simple', 'other', str(self.repo))['flow']
        foreign = self.session(dict(CHOICE), flow=other)
        cases = [({'session': sdir.name, 'prompt': 4}, 'no open prompt 4'),
                 ({'session': 'nope', 'prompt': 3}, 'unknown session'),
                 ({'session': foreign.name, 'prompt': 3}, 'not a session of flow'),
                 ({'session': sdir.name, 'prompt': 3, 'options': ['a', 'b']}, '--option is for'),
                 ({'session': sdir.name, 'prompt': 3, 'kind': 'yesno'}, 'is a choice, not')]
        for kw, error in cases:
            with self.subTest(kw=kw), self.assertRaisesRegex(questions.QuestionError, error):
                self.add('Pick a store', **dict({'options': None}, **kw))
        common.write_json(sdir / 'answered.json', {'prompt_id': 3})
        with self.assertRaisesRegex(questions.QuestionError, 'answered outside the queue'):
            self.add('Pick a store', options=None, session=sdir.name, prompt=3)

    def test_each_session_prompt_kind_is_sent_as_build_answer_sends_it(self):
        draft, edited = self.write('draft.md', 'x\n'), self.write('draft-edited.md', 'x\n')
        cases = [
            ({'id': 1, 'kind': 'yesno', 'question': 'Push?'}, {'choice': 1}, 'y\n'),
            ({'id': 2, 'kind': 'yesno', 'question': 'Push?'}, {'text': 'no'}, 'n\n'),
            ({'id': 3, 'kind': 'draft', 'question': 'Review the plan draft',
              'draft_file': str(draft), 'edited_file': str(edited)},
             {'action': 'revise', 'text': 'split task 2'}, '2\nsplit task 2\n'),
            ({'id': 4, 'kind': 'draft', 'question': 'Review', 'draft_file': str(draft),
              'edited_file': str(edited)}, {'choice': 4}, '4\n'),
            ({'id': 5, 'kind': 'question', 'question': 'Which cache backend?',
              'options': ['Redis', 'In-memory'], 'free_text': True}, {'choice': 2},
             'In-memory\n'),
            ({'id': 6, 'kind': 'question', 'question': 'Which cache backend?',
              'options': ['Redis'], 'free_text': True}, {'text': 'Memcached'}, 'Memcached\n'),
            ({'id': 7, 'kind': 'choice', 'question': 'Pick', 'options': ['A', common.OTHER]},
             {'text': 'C'}, '2\nC\n'),
            ({'id': 8, 'kind': 'text', 'prompt': 'Enter revision feedback'},
             {'text': 'shorter'}, 'shorter\n'),
        ]
        for prompt, flags, send in cases:
            with self.subTest(prompt=prompt['kind'], flags=flags):
                sdir = self.session(prompt)
                rec = {'recommend': 1} if prompt['kind'] in ('yesno', 'draft', 'choice') else {}
                qid = self.add(prompt.get('question') or prompt['prompt'], options=None,
                               session=sdir.name, prompt=prompt['id'],
                               **dict({'recommend': None}, **rec))['qid']
                self.assertTrue(questions.answer(qid, by='user', **flags)['sent'])
                self.assertEqual(self.inbox(sdir)[0]['send'], send)

    def test_a_design_draft_question_takes_its_format_problems_as_the_details_file(self):
        draft, edited = self.write('draft.md', 'x\n'), self.write('draft-edited.md', 'x\n')
        problems = self.write('draft-problems.md', '- Story 2 names no files\n')
        prompt = {'id': 3, 'kind': 'draft', 'question': 'Review the design draft',
                  'draft_file': str(draft), 'edited_file': str(edited),
                  'problems_file': str(problems)}

        def add(**kw):
            sdir = self.session(dict(prompt))
            return self.add('Accept the epic?', options=None, session=sdir.name, prompt=3,
                            decision='design', **kw)

        self.assertEqual(add()['details_file'], str(problems.resolve()))
        # an explicit --details-file wins
        mine = self.write('why.md', '# Why\n')
        self.assertEqual(add(details_file=str(mine))['details_file'], str(mine.resolve()))
        # a problems file that is gone (a lost state folder) is no error: no details
        problems.unlink()
        self.assertIsNone(add()['details_file'])
        # a question without a session has no problems file
        self.assertIsNone(self.add()['details_file'])


OTHERS = ['SQLite', 'Files', common.OTHER]
MISSING, NO_OPTION = 'give --choice N or --text', 'give --choice N, or --text matching an option'
# (kind, options, flags of `answer`, flags of `question answer`, what the runner reads, summary)
ANSWERS = [
    ('question', ['Redis', 'Disk'], ['--choice', '2'], ['--choice', '2'], 'Disk\n', 'Disk'),
    ('question', ['Redis'], ['--text', 'a\n b'], ['--text', 'a\n b'], 'a b\n', 'a b'),
    ('question', ['Redis'], ['--text', 'Redis'], ['--text', 'Redis'], 'Redis\n', 'Redis'),
    ('question', ['Redis'], ['--choice', '1', '--text', 'x'], ['--choice', '1', '--text', 'x'],
     'Redis\n', 'Redis'),
    ('question', [], ['--text', 'x'], ['--text', 'x'], 'x\n', 'x'),
    ('choice', ['SQLite', 'Files'], ['--choice', '2'], ['--choice', '2'], '2\n', 'Files'),
    ('choice', ['SQLite', 'Files'], ['--text', 'Files'], ['--text', ' Files\n'], '2\n', 'Files'),
    ('choice', OTHERS, ['--text', 'Files'], ['--text', 'Files'], '2\n', 'Files'),
    ('choice', OTHERS, ['--text', 'a\tkv  store'], ['--text', 'a\tkv  store'],
     '3\na kv store\n', 'a kv store'),
    ('choice', OTHERS, ['--choice', '3'], ['--choice', '3'], '3\n', common.OTHER),
    ('yesno', None, ['--yes'], ['--choice', '1'], 'y\n', 'yes'),
    ('yesno', None, ['--no'], ['--choice', '2'], 'n\n', 'no'),
    ('yesno', None, ['--yes'], ['--text', ' Y'], 'y\n', 'yes'),
    ('yesno', None, ['--no'], ['--text', 'No'], 'n\n', 'no'),
    ('draft', None, ['--action', 'accept'], ['--action', 'accept'], '1\n', 'accept'),
    ('draft', None, ['--action', 'accept', '--text', 'fine'],
     ['--action', 'accept', '--text', 'fine'], '1\n', 'accept: fine'),
    ('draft', None, ['--action', 'revise', '--text', 'split\nit'],
     ['--choice', '2', '--text', 'split\nit'], '2\nsplit it\n', 'revise: split it'),
    ('draft', None, ['--action', 'edited'], ['--choice', '3'], '3\n', 'edited'),
    ('draft', None, ['--action', 'reject'], ['--choice', '4'], '4\n', 'reject'),
    ('text', None, ['--text', 'shorter,\nplease'], ['--text', 'shorter,\nplease'],
     'shorter, please\n', 'shorter, please'),
]
# (kind, options, flags of `answer`, its error, flags of `question answer`, its error)
REFUSED = [
    ('question', ['Redis'], [], MISSING, [], MISSING),
    ('question', ['Redis'], ['--text', ' \n'], MISSING, ['--text', ' \n'], MISSING),
    ('question', ['Redis'], ['--choice', '2'], 'choice must be 1-1',
     ['--choice', '2'], 'choice must be 1-1'),
    ('question', ['Redis'], ['--choice', '0'], MISSING, ['--choice', '0'], 'choice must be 1-1'),
    ('question', [], ['--choice', '1'], 'choice must be 1-0',
     ['--choice', '1'], 'this question has no options: give --text'),
    ('choice', OTHERS, ['--choice', '4'], 'choice must be 1-3',
     ['--choice', '4'], 'choice must be 1-3'),
    ('choice', OTHERS, [], NO_OPTION, [], MISSING),
    ('choice', ['SQLite', 'Files'], ['--text', 'Redis'], NO_OPTION, ['--text', 'Redis'], NO_OPTION),
    ('choice', ['SQLite', 'Files'], ['--text', 'files'], NO_OPTION,
     ['--choice', '1', '--action', 'accept'],
     '--action is only for a draft; this question is a choice'),
    ('yesno', None, [], 'give --yes or --no', [],
     'a yes/no question takes --choice 1 (yes) or 2 (no), or --text yes|no'),
    ('yesno', None, ['--yes', '--no'], 'give --yes or --no', ['--text', 'maybe'],
     'a yes/no question takes --choice 1 (yes) or 2 (no), or --text yes|no'),
    ('yesno', None, ['--choice', '1'], 'give --yes or --no', ['--choice', '3'],
     'a yes/no question takes --choice 1 (yes) or 2 (no), or --text yes|no'),
    ('draft', None, ['--text', 'x'], 'draft needs --action accept|revise|edited|reject',
     ['--text', 'x'], 'a draft takes --action accept|revise|edited|reject (or --choice 1-4)'),
    ('draft', None, ['--action', 'revise'], 'revise needs --text with the feedback',
     ['--action', 'revise'], 'revise needs --text with the revision text'),
    ('draft', None, ['--choice', '1'], 'draft needs --action accept|revise|edited|reject',
     ['--choice', '5'], 'choice must be 1-4: accept, revise, edited, reject'),
    ('draft', None, ['--action', 'revise', '--text', ' '], 'revise needs --text with the feedback',
     ['--choice', '1', '--action', 'accept'], 'give --choice or --action, not both'),
    ('text', None, [], 'give --text', [], MISSING),
    ('text', None, ['--choice', '1'], 'give --text',
     ['--choice', '1'], 'this question has no options: give --text'),
]


class AnswerCommands(Queue):
    """The answer commands in this process, for a session prompt and for a queue question."""

    def setUp(self):
        super().setUp()
        self.parser = cli.build_parser()
        self.draft = self.write('draft.md', 'x\n')
        self.edited = self.write('draft-edited.md', 'y\n')

    def command(self, *argv):
        """Run a command in this process: (its exit code, its JSON output)."""
        args, out, code = self.parser.parse_args(argv), io.StringIO(), 0
        with contextlib.redirect_stdout(out):
            try:
                args.fn(args)
            except SystemExit as exc:
                code = exc.code
        return code, json.loads(out.getvalue())

    def prompt(self, kind, options, edited=None):
        """A session that waits on a prompt of this kind."""
        files = {'draft_file': str(self.draft), 'edited_file': str(edited or self.edited)}
        return self.session({'id': 3, 'kind': kind, 'question': 'Which?',
                             **({'options': options} if options is not None else {}),
                             **(files if kind == 'draft' else {})})

    def queued(self, kind, options, edited=None):
        """(session, question id) of a question about such a prompt."""
        sdir = self.prompt(kind, options, edited)
        rec = {'recommend': 1 if kind in questions.NEEDS_RECOMMENDATION else None}
        return sdir, self.add('Which?', options=None, session=sdir.name, prompt=3, **rec)['qid']

    def ask(self, qid, flags):
        return self.command('question', 'answer', qid, *flags, '--by', 'user')


class OneAnswerRule(AnswerCommands):
    """`answer`, `recommend` and `question answer` use one rule for the answer to a prompt. Each
    one keeps its flags and its words."""

    def test_each_answer_through_both_commands(self):
        for kind, options, flags, queue_flags, send, summary in ANSWERS:
            with self.subTest(kind=kind, options=options, flags=flags, queue_flags=queue_flags):
                sdir = self.prompt(kind, options)
                code, out = self.command('answer', sdir.name, *flags)
                self.assertEqual((code, out['answered']), (0, summary))
                direct, = self.inbox(sdir)
                self.assertEqual((direct['send'], direct['summary']), (send, summary))
                sdir, qid = self.queued(kind, options)
                code, out = self.ask(qid, queue_flags)
                self.assertEqual((code, out['sent'], out['answer']['summary']), (0, True, summary))
                queued, = self.inbox(sdir)
                self.assertEqual((queued['send'], queued['summary']), (send, summary))
                sdir = self.prompt(kind, options)
                code, out = self.command('recommend', sdir.name, *flags, '--reason', 'r')
                self.assertEqual((code, out['recommended']), (0, summary))
                self.assertEqual(common.read_json(sdir / 'recommend.json')['send'], send)

    def test_each_refused_answer_through_both_commands(self):
        for kind, options, flags, error, queue_flags, queue_error in REFUSED:
            with self.subTest(kind=kind, options=options, flags=flags, queue_flags=queue_flags):
                sdir = self.prompt(kind, options)
                for command, more in (('answer', []), ('recommend', ['--reason', 'r'])):
                    self.assertEqual(self.command(command, sdir.name, *flags, *more),
                                     (1, {'error': error}))
                queued, qid = self.queued(kind, options)
                self.assertEqual(self.ask(qid, queue_flags), (1, {'error': queue_error}))
                self.assertEqual(self.get(qid)['state'], 'open')
                questions.cancel(self.flow, 'the next case', qid=qid)
                for folder in (sdir, queued):
                    self.assertEqual(self.inbox(folder), [])
                    self.assertFalse((folder / 'answered.json').exists())
                    self.assertFalse((folder / 'recommend.json').exists())

    def test_an_edited_draft_without_an_edit_is_refused_by_both_commands(self):
        for name, text in (('same.md', 'x\n'), ('none.md', None)):
            with self.subTest(name=name):
                path = self.repo / name
                if text:
                    self.write(name, text)
                error = {'error': f'edit {path} first: it still matches the draft'}
                sdir = self.prompt('draft', None, path)
                self.assertEqual(self.command('answer', sdir.name, '--action', 'edited'), (1, error))
                queued, qid = self.queued('draft', None, path)
                self.assertEqual(self.ask(qid, ['--action', 'edited']), (1, error))
                self.assertEqual((self.inbox(sdir), self.inbox(queued)), ([], []))
                self.assertEqual(self.get(qid)['state'], 'open')

    def test_the_text_file_of_both_commands(self):
        path = self.write('answer.txt', 'two\nlines\n')
        sdir = self.prompt('text', None)
        self.assertEqual(self.command('answer', sdir.name, '--text-file', str(path))[0], 0)
        queued, qid = self.queued('text', None)
        self.assertEqual(self.ask(qid, ['--text-file', str(path)])[0], 0)
        self.assertEqual([m['send'] for d in (sdir, queued) for m in self.inbox(d)],
                         ['two lines\n'] * 2)

    def test_a_question_with_no_session_takes_the_same_answer(self):
        qid = self.add('Which store?', options=OTHERS)['qid']
        _, out = self.ask(qid, ['--text', 'a\nkv'])
        answer = {k: out['answer'][k] for k in ('choice', 'action', 'text', 'summary')}
        self.assertEqual(answer, answers.answer_to('choice', OTHERS, answers.PROMPT_WORDS,
                                                   text='a kv'))
        self.assertEqual(answer, {'choice': None, 'action': None, 'text': 'a kv',
                                  'summary': 'a kv'})

    def test_both_commands_have_words_for_each_kind(self):
        for words in (answers.PROMPT_WORDS, questions.QUEUE_WORDS):
            self.assertEqual(sorted(words), sorted(questions.KINDS + ('text', 'revise')))


class MissingTextFile(AnswerCommands):
    """A missing or unreadable --text-file gives one JSON error line and exit code 1, and sends
    nothing."""

    def check(self, sdir, qid, code_out, path):
        code, out = code_out
        self.assertEqual(code, 1)
        self.assertEqual(list(out), ['error'])
        self.assertIn(str(path), out['error'])
        self.assertIn('--text-file', out['error'])
        self.assertEqual(self.inbox(sdir), [])
        self.assertFalse((sdir / 'answered.json').exists())
        self.assertFalse((sdir / 'recommend.json').exists())
        self.assertEqual(self.get(qid)['state'], 'open')

    def test_the_three_commands_refuse_a_missing_file(self):
        gone = Path(self.tmp.name) / 'gone.txt'
        sdir, qid = self.queued('text', None)
        self.check(sdir, qid, self.command('answer', sdir.name, '--text-file', str(gone),
                                           '--by', 'user'), gone)
        self.check(sdir, qid, self.command('recommend', sdir.name, '--text-file', str(gone),
                                           '--reason', 'r'), gone)
        self.check(sdir, qid, self.ask(qid, ['--text-file', str(gone)]), gone)

    def test_a_directory_and_a_file_that_is_not_utf8_are_refused(self):
        sdir, qid = self.queued('text', None)
        folder = Path(self.tmp.name) / 'a-folder'
        folder.mkdir()
        binary = Path(self.tmp.name) / 'binary.txt'
        binary.write_bytes(b'\xff\xfe\x00bad')
        for path in (folder, binary):
            with self.subTest(path=path.name):
                self.check(sdir, qid, self.command('answer', sdir.name, '--text-file', str(path),
                                                   '--by', 'user'), path)
                self.check(sdir, qid, self.ask(qid, ['--text-file', str(path)]), path)

    def test_a_readable_file_is_still_the_text_of_the_answer(self):
        sdir = self.prompt('text', None)
        path = self.write('feedback.txt', 'shorter\n')
        code, out = self.command('answer', sdir.name, '--text-file', str(path), '--by', 'user')
        self.assertEqual((code, out['answered']), (0, 'shorter'))
        self.assertEqual(self.inbox(sdir)[0]['send'], 'shorter\n')


class HeldExtend(AnswerCommands):
    """`extend SESSION` on a prompt that a queue question holds moves the timer of the question."""

    def extend(self, sdir, *flags):
        return self.command('extend', sdir.name, *flags)

    def raw(self, qid):
        return next(q for q in flows.flow_questions(self.flow) if q['qid'] == qid)

    def extends(self, sdir):
        return [m for m in self.inbox(sdir) if 'extend' in m]

    def test_the_timer_of_the_question_moves_and_the_log_has_a_note(self):
        sdir, qid = self.queued('choice', ['SQLite', 'Files'])
        code, out = self.extend(sdir, '--by', '1h')
        self.assertEqual(code, 0)
        self.assertEqual(out['qid'], qid)
        self.assertEqual(self.raw(qid)['extended_s'], 3600)
        self.assertEqual(self.extends(sdir), [])
        self.assertIn('more time to answer: 1h', [e.get('text') for e in self.flow_log()])

    def test_never_sets_never_on_the_question(self):
        sdir, qid = self.queued('choice', ['SQLite', 'Files'])
        code, _ = self.extend(sdir, '--never')
        self.assertEqual(code, 0)
        self.assertTrue(self.raw(qid)['never'])
        self.assertEqual(self.extends(sdir), [])

    def test_an_answered_question_refuses_with_the_question_extend_error(self):
        sdir, qid = self.queued('choice', ['SQLite', 'Files'])
        questions.answer(qid, choice=1, by='user')
        before = self.inbox(sdir)
        code, out = self.extend(sdir, '--by', '1h')
        self.assertEqual(code, 1)
        self.assertEqual(list(out), ['error'])
        self.assertIn(f'question {qid} is answered', out['error'])
        self.assertEqual(self.inbox(sdir), before)
        self.assertEqual(self.extends(sdir), [])

    def test_the_prompt_id_moves_the_timer_and_a_wrong_id_is_refused(self):
        sdir, qid = self.queued('choice', ['SQLite', 'Files'])
        code, _ = self.extend(sdir, '--by', '10m', '--prompt', '3')
        self.assertEqual(code, 0)
        self.assertEqual(self.raw(qid)['extended_s'], 600)
        code, out = self.extend(sdir, '--by', '20m', '--prompt', '9')
        self.assertEqual(code, 1)
        self.assertIn('prompt 9 is closed', out['error'])
        self.assertEqual(self.raw(qid)['extended_s'], 600)

    def test_a_shown_question_gets_a_new_deadline_from_now(self):
        sdir, qid = self.queued('choice', ['SQLite', 'Files'])
        questions.shown(qid)
        code, _ = self.extend(sdir, '--by', '1h')
        self.assertEqual(code, 0)
        self.assertEqual(self.raw(qid)['deadline'], self.clock + 3600)

    def test_a_bad_duration_is_refused_and_changes_nothing(self):
        sdir, qid = self.queued('choice', ['SQLite', 'Files'])
        code, out = self.extend(sdir, '--by', 'soon')
        self.assertEqual((code, list(out)), (1, ['error']))
        self.assertIsNone(self.raw(qid)['extended_s'])
        self.assertEqual(self.extends(sdir), [])

    def test_an_unheld_prompt_still_gets_the_inbox_message(self):
        sdir = self.prompt('choice', ['SQLite', 'Files'])
        code, out = self.extend(sdir, '--by', '1h')
        self.assertEqual((code, out['auto_answer_in_s']), (0, 3600))
        self.assertEqual([m['extend'] for m in self.extends(sdir)], [3600])

    def test_a_session_without_a_flow_gets_the_inbox_message(self):
        sdir = self.prompt('choice', ['SQLite', 'Files'])
        common.write_json(sdir / 'session.json', {'kind': 'run', 'queue_prompts': True})
        code, _ = self.extend(sdir, '--by', '5m')
        self.assertEqual(code, 0)
        self.assertEqual([m['extend'] for m in self.extends(sdir)], [300])


class ClosedPrompts(AnswerCommands):
    """The errors of an answer that comes for no open prompt or question. Nothing changes then."""

    @staticmethod
    def files(sdir):
        return {p.relative_to(sdir).as_posix(): p.read_bytes()
                for p in sdir.rglob('*') if p.is_file()}

    def test_a_prompt_that_is_not_open(self):
        open_, closed = {'status': 'waiting', 'waiting': dict(CHOICE)}, {'status': 'running'}
        no_wait, pending = 'the session is not waiting for input', {'prompt_id': 3}
        cases = [  # (state.json, answered.json, flags, error)
            (dict(closed, waiting=None), None, [], no_wait),
            (dict(closed, waiting=dict(CHOICE)), None, [], no_wait),  # the runner goes on
            (dict(open_, waiting=None), None, [], no_wait),
            (open_, None, ['--prompt', '2'],
             'prompt 2 is closed: nothing done. The session waits on prompt 3'),
            (dict(open_, auto_closed=2), None, [],
             'a response time answered prompt 2: nothing done. Add --prompt with the id this is '
             'for (open now: 3)'),
            (open_, pending, [], 'this prompt is already answered; run wait for the next one'),
            (open_, pending, ['--prompt', '3'],
             'this prompt is already answered; run wait for the next one'),
        ]
        commands = (('answer', ['--choice', '1']), ('extend', []),
                    ('recommend', ['--choice', '1', '--reason', 'r']))
        for state, answered, flags, error in cases:
            sdir = self.session(None)
            common.write_json(sdir / 'state.json', state)
            if answered:
                common.write_json(sdir / 'answered.json', answered)
            before = self.files(sdir)
            for command, more in commands:
                with self.subTest(command=command, error=error, flags=flags):
                    self.assertEqual(self.command(command, sdir.name, *more, *flags),
                                     (1, {'error': error}))
                    self.assertEqual(self.files(sdir), before)
        # the same commands for the open prompt
        sdir = self.session(dict(CHOICE))
        for command, more in reversed(commands):
            self.assertEqual(self.command(command, sdir.name, *more, '--prompt', '3')[0], 0)

    def test_a_question_that_is_not_open(self):
        answered, cancelled = self.add()['qid'], self.add()['qid']
        questions.answer(answered, choice=2, by='user')
        questions.cancel(self.flow, 'the worker ended', qid=cancelled)
        before = self.files(self.state / 'flows' / self.flow)
        for qid, error in (
                ('q1', "bad question id 'q1': it looks like <flow>.q<N>"),
                (f'{self.flow}.q9', f'unknown question {self.flow}.q9'),
                ('flow-none.q1', 'unknown flow flow-none: it has no flow.json; start it with flow '
                                 'start'),
                (answered, f'question {answered} is answered (by user: Files)'),
                (cancelled, f'question {cancelled} is cancelled')):
            for flags in (['--choice', '1', '--by', 'user'], ['--reply', '1'], ['--reply', 'x']):
                with self.subTest(qid=qid, flags=flags):
                    self.assertEqual(self.command('question', 'answer', qid, *flags),
                                     (1, {'error': error}))
            if qid != 'q1':
                with self.subTest(qid=qid, extend=True):
                    self.assertEqual(self.command('question', 'extend', qid), (1, {'error': error}))
        self.assertEqual(self.files(self.state / 'flows' / self.flow), before)

    def test_the_flags_of_an_answer(self):
        qid = self.add()['qid']
        no_by = 'give --by user|agent (or --reply TEXT: then --by is user)'
        whole = '--reply takes the whole answer: drop --choice, --action and --text'
        for flags, error in (
                (['--choice', '1'], no_by), ([], no_by), (['--reply', '1', '--choice', '0'], whole),
                (['--reply', '1', '--action', 'accept'], whole),
                (['--reply', '1', '--text', 'SQLite', '--by', 'user'], whole)):
            with self.subTest(flags=flags):
                self.assertEqual(self.command('question', 'answer', qid, *flags),
                                 (1, {'error': error}))
        for by in ('auto', 'autopilot', None):  # only the driver answers by itself
            with self.subTest(by=by), \
                    self.assertRaisesRegex(questions.QuestionError, '--by is user or agent'):
                questions.answer(qid, choice=1, by=by)
        self.assertEqual(self.get(qid)['state'], 'open')


class SettledAnswers(Queue):
    """questions.settle: an epic that cannot be approved, and a session prompt that is gone."""

    def settle(self, qid, **flags):
        """The question record after questions.settle, which a queue call runs under its lock."""
        with watch.queue_lock(self.flow):
            q = questions.pick(flows.flow_questions(self.flow), qid)
            questions.settle(q, questions.resolve(q, **flags), 'user', 'ready')
        flow = self.state / 'flows' / self.flow
        self.assertEqual(common.read_json(flow / 'questions' / f"q{q['seq']}.json"), q)
        self.assertEqual(list((flow / 'ops').glob('*.json')), [])  # its journal ended
        return q

    def design_flow(self):
        self.flow = flows.start_flow('complex', 'build the digest', str(self.repo))['flow']
        return self.write('docs/designs/20261201-digest.md', '# Digest\n')

    def design_question(self, epic, **kw):
        return self.add('Start the stories of this epic?', options=None, decision='design',
                        approve_design=str(epic), **kw)['qid']

    def lines(self):
        return [(d['kind'], d.get('answer')) for d in self.flow_log()]

    def test_the_answer_stays_when_the_epic_cannot_be_approved(self):
        for error in (flows.FlowError, common.LockTimeout):
            with self.subTest(error=error.__name__):
                qid = self.design_question(self.design_flow())
                if error is flows.FlowError:  # a real one: the flow changed after the question
                    self.edit_flow_json(self.flow, kind='simple')
                    text = f'flow {self.flow} is simple: only a complex flow has an epic'
                    q = self.settle(qid, choice=1)
                else:
                    text = 'flow.lock is still locked'
                    with unittest.mock.patch.object(delivery, 'accept_design',
                                                    side_effect=error(text)):
                        q = self.settle(qid, choice=1)
                self.assertEqual((q['state'], q['answer']['summary'], q['accept_error']),
                                 ('answered', 'yes', text))
                self.assertNotIn('accepted', q)
                self.assertEqual(self.get(qid)['accept_error'], text)  # the chat sees it
                self.assertIsNone(self.flow_json(self.flow).get('accepted_design'))
                self.assertEqual(self.lines(), [('answer', 'yes')])

    def test_only_a_yes_approves_the_epic(self):
        for choice, summary in ((1, 'yes'), (2, 'no')):
            with self.subTest(summary=summary):
                q = self.settle(self.design_question(self.design_flow()), choice=choice)
                self.assertEqual((q['state'], q['answer']['summary']), ('answered', summary))
                accepted = self.flow_json(self.flow).get('accepted_design')
                self.assertEqual(bool(accepted), choice == 1)
                self.assertEqual(q.get('accepted'), accepted)
                self.assertNotIn('accept_error', q)

    def test_an_answer_to_a_prompt_that_is_gone_is_not_sent(self):
        dropped = 'the session prompt was answered, dropped or ended'
        for state, why in (
                ({'status': 'waiting', 'waiting': dict(CHOICE, id=4)},
                 'the session now waits on prompt 4'),
                ({'status': 'running', 'waiting': None}, dropped),
                ({'status': 'done', 'waiting': dict(CHOICE)}, 'the session ended (done)'),
                ('answered', 'the session prompt was answered outside the queue'),
                (None, 'the session is gone')):
            with self.subTest(why=why):
                sdir = self.session(dict(CHOICE))
                qid = self.add('Pick a store', options=None, session=sdir.name, prompt=3)['qid']
                if state is None:
                    shutil.rmtree(sdir)
                elif state == 'answered':
                    common.write_json(sdir / 'answered.json', {'prompt_id': 3})
                else:
                    common.write_json(sdir / 'state.json', state)
                self.clock += 60
                q = self.settle(qid, choice=2)
                self.assertEqual((q['state'], q['stale_reason'], q['ended'], q['answer']),
                                 ('stale', why, self.clock, None))
                self.assertNotIn('delivered', q)
                self.assertEqual(self.inbox(sdir), [])
                self.assertEqual((sdir / 'answered.json').exists(), state == 'answered')
                note = self.flow_log()[-1]
                self.assertEqual((note['qid'], note['kind'], note['reason']), (qid, 'note', why))
        self.assertEqual({kind for kind, _ in self.lines()}, {'note'})

    def test_a_yes_to_a_prompt_that_closes_meanwhile_approves_nothing(self):
        for closes in (True, False):
            with self.subTest(closes=closes):
                epic = self.design_flow()
                sdir = self.session({'id': 3, 'kind': 'yesno', 'question': 'Start?'})
                qid = self.design_question(epic, session=sdir.name, prompt=3)

                def at(point):  # the prompt is open when the answer begins
                    if closes and point == 'answer.post.before':
                        common.write_json(sdir / 'state.json',
                                          {'status': 'running', 'waiting': None})

                with unittest.mock.patch.object(common, 'crash_point', at):
                    q = self.settle(qid, choice=1)
                accepted = self.flow_json(self.flow).get('accepted_design')
                self.assertEqual((q['state'], bool(accepted)),
                                 ('stale', False) if closes else ('answered', True))
                self.assertEqual(q.get('accepted'), accepted)
                self.assertEqual([m['send'] for m in self.inbox(sdir)], [] if closes else ['y\n'])
                self.assertEqual(self.lines(), [('note', None)] if closes else [])


class OneLine(unittest.TestCase):
    def test_empty_and_multi_line_text(self):
        for text, line in ((None, ''), ('', ''), (' \n\t ', ''), ('a', 'a'), (' a  b ', 'a b'),
                           ('a\nb\r\nc', 'a b c'), ('a\n\n  - b\tc\n', 'a - b c'),
                           (12, '12'), ('é \u2028→', 'é →')):
            with self.subTest(text=text):
                self.assertEqual(common.one_line(text), line)

    def test_the_modules_have_no_helper_of_their_own(self):
        for module in (answers, backlog, design, hooks, qshow, questions, watch):
            self.assertIs(module.one_line, common.one_line, module.__name__)
        self.assertFalse(hasattr(design, 'flat') or hasattr(hooks, 'squash'))


class PendingAnswers(Queue):
    """An answer that a kill stopped (an open answer journal) is delivered by the next sweep
    with the stored answer: with or without a deadline, and before any stale check."""

    def journals(self):
        return sorted(p.name for p in (self.state / 'flows' / self.flow / 'ops').glob('*.json'))

    def test_a_question_with_no_deadline(self):
        qid = self.add()['qid']  # never shown: no deadline
        with killed_at('answer.log.before'), self.assertRaises(Killed):
            questions.answer(qid, choice=2, by='user', reason='simple')
        self.assertEqual(self.journals(), [f'answer-{qid}.json'])
        raw = common.read_json(self.state / 'flows' / self.flow / 'questions' / 'q1.json')
        self.assertEqual(raw['state'], 'open')
        got = self.get(qid)  # any queue call: list sweeps the queue
        self.assertEqual((got['state'], got['answer']['summary'], got['answer']['reason']),
                         ('answered', 'Files', 'simple'))
        self.assertEqual(self.journals(), [])
        self.assertEqual([(e['kind'], e['answer']) for e in self.flow_log()], [('answer', 'Files')])

    def test_a_head_past_its_deadline(self):
        qid = self.add(recommend=1)['qid']
        later = self.add('Later?')['qid']
        questions.shown(qid)
        self.clock += 601
        with killed_at('answer.save.before'), self.assertRaises(Killed):
            questions.poll(self.flow)  # the sweep takes the recommendation by auto
        self.assertEqual(self.journals(), [f'answer-{qid}.json'])
        self.clock += 3600  # later: the stored answer keeps its time and its wait
        _, head, _ = questions.poll(self.flow)
        self.assertEqual(head['qid'], later)
        got = self.get(qid)
        self.assertEqual((got['state'], got['answer']['by'], got['answer']['summary'],
                          got['answer']['waited_min']), ('answered', 'auto', 'SQLite', 10.0))
        self.assertEqual(got['answer']['t'], 1_000_000.0 + 601)
        self.assertEqual([(e['kind'], e['by']) for e in self.flow_log()], [('answer', 'auto')])
        self.assertEqual(self.get(later)['state'], 'open')

    def test_a_pending_session_answer_is_never_marked_stale(self):
        sdir = self.session(dict(CHOICE))
        qid = self.add('Pick a store', options=None, recommend=2, session=sdir.name,
                       prompt=3)['qid']
        with killed_at('answer.post.done'), self.assertRaises(Killed):
            questions.answer(qid, choice=1, by='user')
        # the message and answered.json are there: without the journal, the prompt would look
        # answered outside the queue and the question would become stale
        self.assertEqual(common.read_json(sdir / 'answered.json'), {'prompt_id': 3})
        got = questions.answer(qid, choice=1, by='user')  # the same command again
        self.assertEqual((got['state'], got['sent'], got['answer']['summary']),
                         ('answered', True, 'SQLite'))
        self.assertEqual([m['send'] for m in self.inbox(sdir)], ['1\n'])
        self.assertEqual([p.name for p in (sdir / 'inbox').glob('*.json')],
                         [f'answer-{qid}.json'])
        self.assertEqual(self.journals(), [])
        self.assertEqual(self.flow_log(), [])

    def test_a_stopped_answer_to_a_prompt_that_closed_meanwhile_becomes_stale(self):
        sdir = self.session(dict(CHOICE))
        qid = self.add('Pick a store', options=None, recommend=2, session=sdir.name,
                       prompt=3)['qid']
        with killed_at('answer.post.before'), self.assertRaises(Killed):
            questions.answer(qid, choice=1, by='user')
        common.write_json(sdir / 'state.json', {'status': 'running', 'waiting': None})
        got = self.get(qid)
        self.assertEqual((got['state'], got['stale_reason']),
                         ('stale', 'the session prompt was answered, dropped or ended'))
        self.assertEqual(self.inbox(sdir), [])
        self.assertEqual([e['kind'] for e in self.flow_log()], ['note'])


class InboxReceipt(unittest.TestCase):
    """The supervisor side of a queue answer: the message stays until the receipt is logged,
    and a kill in any gap delivers the answer once (the receipt and the prompt state)."""

    QID = 'flow-x.q1'

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.sdir = Path(tmp.name)
        (self.sdir / 'inbox').mkdir()
        common.write_json(self.sdir / 'session.json', {
            'kind': 'run', 'target': 'docs/plans/x.md', 'repo': tmp.name, 'argv': ['ralphex'],
            'policy': timing.load_policy(), 'queue_prompts': True})
        self.sup = self.start()
        self.sup.handle_prompt({'kind': 'choice', 'question': 'Pick', 'options': ['A', 'B'],
                                'free_text': False})
        self.pid = self.sup.state['waiting']['id']
        self.msg = self.sdir / 'inbox' / f'answer-{self.QID}.json'
        common.write_json(self.msg, {'send': '2\n', 'summary': 'B', 'by': 'user',
                                     'reason': None, 'prompt_id': self.pid, 'qid': self.QID})

    def start(self):
        """A supervisor that reads the session from disk, as after a restart."""
        sup = supervisor.Supervisor(self.sdir)
        self.addCleanup(sup.log.close)
        sup.proc = test_autopilot.FakeProc(rc=None)
        return sup

    def lines(self, kind):
        return [d for d in common.read_jsonl(self.sdir / 'decisions.jsonl')
                if d.get('kind') == kind and d.get('qid') == self.QID]

    def writes(self, sup):
        return [c.args[0] for c in sup.proc.stdin.write.call_args_list]

    def test_a_run_with_no_kill(self):
        self.sup.process_inbox()
        self.assertEqual(self.writes(self.sup), [b'2\n'])
        self.assertFalse(self.msg.exists())
        self.assertEqual((len(self.lines('sending')), len(self.lines('answer'))), (1, 1))
        self.assertIsNone(self.sup.state['waiting'])

    def test_a_kill_before_the_send_sends_once_when_the_prompt_is_still_open(self):
        with killed_at('inbox.sending'), self.assertRaises(Killed):
            self.sup.process_inbox()
        self.assertEqual(self.writes(self.sup), [])
        again = self.start()
        self.assertEqual(again.state['waiting']['id'], self.pid)
        again.process_inbox()
        self.assertEqual(self.writes(again), [b'2\n'])
        self.assertFalse(self.msg.exists())
        self.assertEqual((len(self.lines('sending')), len(self.lines('answer'))), (1, 1))

    def test_a_kill_between_the_send_and_the_receipt_sends_once(self):
        with killed_at('inbox.sent'), self.assertRaises(Killed):
            self.sup.process_inbox()
        self.assertEqual(self.writes(self.sup), [b'2\n'])
        self.assertTrue(self.msg.exists())
        self.assertEqual(self.lines('answer'), [])
        again = self.start()  # the saved prompt is closed: the runner got the answer
        again.process_inbox()
        self.assertEqual(self.writes(again), [])
        self.assertFalse(self.msg.exists())
        [receipt] = self.lines('answer')
        self.assertEqual((receipt['how'], receipt['answer'], receipt['by']), ('found', 'B', 'user'))

    def test_a_kill_between_the_receipt_and_the_unlink_sends_once(self):
        with killed_at('inbox.receipt'), self.assertRaises(Killed):
            self.sup.process_inbox()
        self.assertTrue(self.msg.exists())
        again = self.start()
        again.state['waiting'] = {'id': self.pid, 'kind': 'choice'}  # even an open prompt
        again.process_inbox()
        self.assertEqual(self.writes(again), [])
        self.assertFalse(self.msg.exists())
        self.assertEqual(len(self.lines('answer')), 1)
        self.assertNotIn('how', self.lines('answer')[0])

    def test_a_failed_write_keeps_the_message_and_the_prompt_open(self):
        self.sup.proc.stdin.write.side_effect = BrokenPipeError('broken pipe')
        for _ in range(3):
            self.sup.process_inbox()
        self.assertTrue(self.msg.exists())
        self.assertEqual(self.sup.state['waiting']['id'], self.pid)
        self.assertEqual(self.sup.state['status'], 'waiting')
        self.assertEqual(self.lines('answer'), [])
        errors = [e for e in common.read_jsonl(self.sdir / 'events.jsonl')
                  if e['kind'] == 'error']
        self.assertEqual(len(errors), 1)  # logged once, not on every inbox pass
        self.assertIn('could not send the answer "B"', errors[0]['line'])
        self.sup.proc.stdin.write.side_effect = None
        self.sup.process_inbox()
        self.assertFalse(self.msg.exists())
        self.assertEqual((len(self.lines('sending')), len(self.lines('answer'))), (1, 1))
        self.assertEqual(self.writes(self.sup)[-1], b'2\n')

    def test_a_failed_write_then_a_dropped_prompt_logs_no_receipt(self):
        self.sup.proc.stdin.write.side_effect = BrokenPipeError('broken pipe')
        self.sup.process_inbox()
        self.assertEqual(len(self.lines('sending')), 1)
        again = self.start()  # a restart: the saved state names no sent answer
        again.state['waiting'] = None  # the new attempt dropped the old prompt
        again.process_inbox()
        self.assertEqual(self.writes(again), [])
        self.assertFalse(self.msg.exists())
        self.assertEqual(self.lines('answer'), [])
        stale = [e for e in common.read_jsonl(self.sdir / 'events.jsonl')
                 if e['kind'] == 'stale-answer']
        self.assertEqual(len(stale), 1)

    def test_a_closed_runner_input_is_a_failed_write(self):
        self.sup.proc.stdin.write.side_effect = ValueError('write to closed file')
        self.sup.process_inbox()
        self.assertTrue(self.msg.exists())
        self.assertEqual(self.lines('answer'), [])


class PlainForm(Queue):
    """The text the chat shows for a question, and the seconds to its default."""

    def setUp(self):
        super().setUp()
        patcher = unittest.mock.patch.object(timing, 'now', lambda: self.clock)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_form_has_every_part(self):
        qid = self.add(details_file=str(self.write('details.md', '# Why\n')))['qid']
        text = questions.shown(qid)['text']
        for part in (f'Question {qid}: Which store?', '  1. SQLite', '  2. Files',
                     'Recommended: SQLite (fewer services)',
                     f"Default: the recommended answer is taken at {timing.clock(600)}.",
                     'Details: ', 'Reply a number from 1 to 2.', 'Reply wait for 30 more minutes.',
                     'Worker worker-1 waits.'):
            self.assertIn(part, text)
        self.assertEqual(text.splitlines()[-1], 'Worker worker-1 waits.')  # who waits is last

    def test_how_to_answer_follows_the_kind(self):
        cases = [({'kind': 'yesno', 'options': None, 'recommend': 1}, 'Reply yes or no.'),
                 ({'kind': 'draft', 'options': None, 'recommend': 1},
                  'Reply accept, revise: <your text>, edited or reject.'),
                 ({'kind': 'question', 'options': None, 'recommend': None},
                  'Reply your answer as text.'),
                 ({'options': ['A', common.OTHER]}, 'Reply a number, or your own text.')]
        for kw, how in cases:
            with self.subTest(kind=kw.get('kind')):
                qid = self.add(**kw)['qid']
                self.assertIn(how, questions.shown(qid)['text'])
                questions.cancel(self.flow, 'next case')

    def test_the_labels_say_who_waits(self):
        cases = [('design-1', 'The design worker waits for this answer'),
                 ('simple-1', 'The simple worker waits for this answer'),
                 ('story-3-r1', 'The story 3 worker waits for this answer'),
                 ('story-6a', 'The story 6a worker waits for this answer'),
                 ('orchestrator', 'The flow waits for this answer'),
                 ('publisher', 'Worker publisher waits')]
        for label, text in cases:
            with self.subTest(label=label):
                self.assertEqual(questions.qshow.waiting_label(label), text)
        self.assertEqual(questions.qshow.waiting_label('story-3', 'Story 3: Users'),
                         'The story 3 worker waits for this answer (Story 3: Users)')

    def test_a_question_of_the_conductor_or_a_decision_model_names_no_worker(self):
        # Story 14: the conductor asks as `driver`, a decision model as `decision-<ref>`
        for sender in ('driver', 'decision-flow-1.d3', 'decision-20261211-0900-x.d12'):
            with self.subTest(sender=sender):
                label = questions.qshow.waiting_label(sender)
                self.assertEqual(label, 'The flow waits for this answer')
                self.assertNotIn('orker', label)
        self.assertEqual(questions.qshow.waiting_label('driver', 'Story 3: Users'),
                         'The flow waits for this answer (Story 3: Users)')
        self.assertEqual(questions.qshow.waiting_label('decisionmaker'), 'Worker decisionmaker waits')

    def test_the_form_of_a_runner_prompt_for_a_standalone_reminder(self):
        prompt = {'id': 4, 'kind': 'choice', 'question': 'Pick a store',
                  'options': ['SQLite', 'Files']}
        rec = {'prompt_id': 4, 'summary': 'Files', 'reason': 'no new service'}
        form = questions.qshow.prompt_form(prompt, 'run', rec, 300)
        self.assertEqual(form.splitlines()[:3], ['Question prompt 4: Pick a store', '  1. SQLite',
                                                  '  2. Files'])
        for part in ('Recommended: Files (no new service)', 'Default: the recommended answer is '
                     'taken at', 'Reply a number from 1 to 2.', 'Worker run waits.'):
            self.assertIn(part, form)
        bare = questions.qshow.prompt_form(dict(prompt, kind='question', options=[]), 'plan')
        self.assertIn('No default: the question waits for you.', bare)
        self.assertIn('Reply your answer as text.', bare)

    def test_a_form_with_no_recommendation_names_the_fallback_of_the_deadline(self):
        prompt = {'id': 5, 'kind': 'choice', 'question': 'Pick', 'options': ['A', 'B']}
        form = questions.qshow.prompt_form(prompt, 'run', None, 300, ('A', 'the safe fallback'))
        self.assertIn('Recommended: A (the safe fallback)', form)
        self.assertIn('Default: the recommended answer is taken at', form)
        self.assertIn('No default', questions.qshow.prompt_form(prompt, 'run', None, 300))

    def test_a_reply_that_is_an_option_label_with_a_final_period_picks_it(self):
        q = {'qid': 'q1', 'kind': 'choice', 'options': ['Keep the current settings.', 'Reset']}
        self.assertEqual(questions.qshow.parse_reply(q, 'Keep the current settings.'),
                         ('answer', {'choice': 1}))
        self.assertEqual(questions.qshow.parse_reply(q, 'keep the current settings'),
                         ('answer', {'choice': 1}))
        self.assertEqual(questions.qshow.parse_reply(q, 'reset!'), ('answer', {'choice': 2}))

    def test_the_seconds_to_the_default(self):
        qid = self.add()['qid']
        self.assertEqual(self.get(qid)['default_in_s'], 600)  # not shown: as if shown now
        questions.shown(qid)
        self.clock += 100
        self.assertEqual(self.get(qid)['default_in_s'], 500)
        questions.extend(qid, by='1h')
        self.assertEqual(self.get(qid)['default_in_s'], 3600)
        questions.extend(qid, never=True)
        got = self.get(qid)
        self.assertIsNone(got['default_in_s'])
        self.assertIn('No default: the question waits for you.',
                      questions.qshow.plain_form(got, got['default_in_s']))
        early = self.add('Second?')['qid']  # extended before it is shown
        questions.extend(early, by='2h')
        self.assertEqual(self.get(early)['default_in_s'], 7200)
        self.assertEqual(self.add('Third?', recommend=None, recommend_text='Files')['qid'],
                         f'{self.flow}.q3')
        self.assertEqual(self.get(f'{self.flow}.q3')['default_in_s'], 600)

    def test_no_default_without_a_recommendation_or_a_timeout(self):
        free = self.add('Which name?', kind='question', options=None, recommend=None)['qid']
        self.assertIsNone(self.get(free)['default_in_s'])
        picked = self.add('Which plan?', decision='plan_pick')['qid']  # no timeout in the policy
        self.assertIsNone(self.get(picked)['default_in_s'])

    def test_shown_returns_the_text_and_list_the_open_block(self):
        self.assertIsNone(questions.list_questions(self.flow)['open_block'])
        first, second = self.add('First?')['qid'], self.add('Second?')['qid']
        listed = questions.list_questions(self.flow)
        block = listed['open_block']  # the head, not shown yet: as if shown now
        self.assertIn('Open question', block)
        self.assertIn(f'{first} still waits for you: First?', block)
        self.assertIn('  2. Files', block)
        self.assertIn('Recommended: SQLite', block)
        self.assertIn(f"{timing.clock(600)}", block)
        self.assertNotIn('Second?', block)
        out = questions.shown(first)
        self.assertEqual(out['text'].splitlines()[0], f'Question {first}: First?')
        self.assertIn(second, [q['qid'] for q in listed['questions']])
        questions.answer(first, choice=1, by='user')
        self.assertIn(f'{second} still waits', questions.list_questions(self.flow)['open_block'])


class Replies(Queue):
    """question answer --reply: a number, an option, a word or free text."""

    def reply(self, qid, text, **kw):
        return questions.answer_reply(qid, text, **kw)

    def test_a_number_an_option_and_a_yes_or_no(self):
        for text, choice in (('1', 1), ('Files', 2), ('files.', 2), (' 2 ', 2)):
            with self.subTest(text=text):
                qid = self.add()['qid']
                got = self.reply(qid, text)
                self.assertEqual((got['understood'], got['state'], got['answer']['choice'],
                                  got['answer']['by']), (True, 'answered', choice, 'user'))
        yesno = self.add('Push?', kind='yesno', options=None, recommend=2)['qid']
        self.assertEqual(self.reply(yesno, 'Yes')['answer']['summary'], 'yes')
        yesno = self.add('Push?', kind='yesno', options=None, recommend=2)['qid']
        self.assertEqual(self.reply(yesno, 'n')['answer']['summary'], 'no')

    def test_the_draft_words(self):
        for text, summary in (('accept', 'accept'), ('Revise: tighten it', 'revise: tighten it'),
                              ('revise tighten it', 'revise: tighten it'), ('reject', 'reject'),
                              ('edited', 'edited'), ('1', 'accept'), ('4', 'reject')):
            with self.subTest(text=text):
                qid = self.add('Accept?', kind='draft', options=None, recommend=1)['qid']
                self.assertEqual(self.reply(qid, text)['answer']['summary'], summary)

    def test_the_words_recommended_wait_and_never(self):
        qid = self.add(recommend=2)['qid']
        questions.shown(qid)
        got = self.reply(qid, 'wait')
        self.assertEqual((got['understood'], got['state'], got['default_in_s']),
                         (True, 'open', 1800))
        self.assertIn('Default: the recommended answer is taken at', got['text'])
        self.assertEqual(self.reply(qid, 'More time')['default_in_s'], 1800)
        got = self.reply(qid, 'never')
        self.assertEqual((got['never_expires'], got['default_in_s']), (True, None))
        self.assertIn('No default', got['text'])
        self.assertTrue(self.reply(qid, 'no auto-answer')['never_expires'])
        self.assertEqual(self.reply(qid, 'recommended')['answer']['summary'], 'Files')
        draft = self.add('Accept?', kind='draft', options=None, recommend=2,
                         recommend_text='split it')['qid']
        self.assertEqual(self.reply(draft, 'default')['answer']['summary'], 'revise: split it')

    def test_an_option_comes_before_a_word(self):
        qid = self.add(options=['Wait', 'Never'], recommend=1)['qid']
        self.assertEqual(self.reply(qid, 'never')['answer']['summary'], 'Never')

    def test_an_unclear_reply_is_refused_with_the_form_again(self):
        choice = self.add()['qid']
        draft = self.add('Accept?', kind='draft', options=None, recommend=1)['qid']
        free = self.add('Which name?', kind='question', options=None, recommend=None)['qid']
        cases = [(choice, 'maybe later', 'cannot read'), (choice, '9', 'no option 9'),
                 (choice, '', 'empty'), (draft, 'looks good', 'cannot read'),
                 (draft, 'revise', 'revise needs the new text'),
                 (draft, '2', 'revise needs the new text')]
        for qid, text, why in cases:
            with self.subTest(text=text):
                got = self.reply(qid, text)
                self.assertFalse(got['understood'])
                self.assertIn(why, got['reason'])
                self.assertIn(f'Question {qid}:', got['text'])
                self.assertEqual(self.get(qid)['state'], 'open')
        self.assertFalse(self.reply(free, 'recommended')['understood'])  # no recommendation
        self.assertEqual(self.reply(free, 'kv store')['answer']['summary'], 'kv store')

    def test_a_free_text_question_and_the_other_option(self):
        free = self.add('Which name?', kind='question', options=['cache', 'store'],
                        recommend=1)['qid']
        self.assertEqual(self.reply(free, 'kv')['answer']['summary'], 'kv')
        other = self.add(options=['A', common.OTHER], recommend=1)['qid']
        self.assertFalse(self.reply(other, '2')['understood'])  # the number of Other
        self.assertEqual(self.reply(other, 'my own')['answer']['summary'], 'my own')

    def test_a_session_text_question_takes_a_free_reply_and_sends_it(self):
        sdir = self.session({'id': 8, 'kind': 'text', 'prompt': 'Enter revision feedback'})
        qid = self.add('Enter revision feedback', options=None, recommend=None,
                       session=sdir.name, prompt=8)['qid']
        with unittest.mock.patch.object(delivery, 'post_answer') as post:
            got = self.reply(qid, 'shorter, please')
        self.assertTrue(got['understood'])
        self.assertEqual(post.call_args.args[2], 'shorter, please\n')
        self.assertEqual(got['answer']['summary'], 'shorter, please')

    def test_a_question_that_is_not_open_gives_the_error_of_answer(self):
        qid = self.add()['qid']
        self.reply(qid, '1')
        with self.assertRaisesRegex(questions.QuestionError, 'is answered'):
            self.reply(qid, '2')

    def test_the_same_reply_again_reports_the_answer(self):
        qid = self.add()['qid']
        self.reply(qid, '1')
        got = self.reply(qid, '1')  # the same command again, after a kill
        self.assertEqual((got['understood'], got['state'], got['answer']['choice']),
                         (True, 'answered', 1))
        self.assertEqual(len([e for e in self.flow_log() if e['kind'] == 'answer']), 1)

    def test_the_command_line_exit_codes_and_the_default_by(self):
        qid = self.add()['qid']
        code, out = self.ap('question', 'answer', qid, '--reply', 'banana', ok=False)
        self.assertEqual((code, out['understood']), (2, False))
        self.assertIn('cannot read', out['reason'])
        self.assertIn(f'Question {qid}:', out['text'])
        code, out = self.ap('question', 'answer', qid, '--reply', '1', '--choice', '2', ok=False)
        self.assertEqual(code, 1)
        self.assertIn('--reply takes the whole answer', out['error'])
        code, out = self.ap('question', 'answer', qid, '--choice', '2', ok=False)
        self.assertEqual(code, 1)
        self.assertIn('give --by', out['error'])
        out = self.ap('question', 'answer', qid, '--reply', '2')
        self.assertEqual((out['understood'], out['state'], out['answer']['by'],
                          out['answer']['summary']), (True, 'answered', 'user', 'Files'))


class UnshownCriticalAnswers(Queue):
    """An agent answer to a critical question that the user never saw: a warning and a log."""

    def notes(self):
        return [e for e in self.flow_log() if e['kind'] == 'note']

    def test_an_agent_answer_to_an_unshown_critical_question_warns_and_logs(self):
        for key in qshow.CRITICAL:
            with self.subTest(key):
                qid = self.add(f'Decide {key}?', decision=key)['qid']
                out = questions.answer(qid, choice=1, by='agent', reason='the user said so')
                self.assertEqual((out['state'], out['sent']), ('answered', True))
                self.assertIn(f'question {qid} is critical and was never shown', out['warning'])
                self.assertIn('--reason', out['warning'])
                note = self.notes()[-1]
                self.assertEqual((note['qid'], note['by'], note['reason']),
                                 (qid, 'agent', 'the user said so'))
                self.assertIn('without showing', note['text'])
        self.assertEqual(len(self.notes()), len(qshow.CRITICAL))

    def test_the_answer_goes_through_without_a_reason_and_the_log_has_none(self):
        qid = self.add(decision='decide')['qid']
        out = questions.answer(qid, choice=2, by='agent')
        self.assertEqual((out['state'], out['answer']['summary']), ('answered', 'Files'))
        self.assertIn('never shown', out['warning'])
        self.assertIsNone(self.notes()[-1]['reason'])

    def test_a_shown_critical_question_and_the_other_keys_do_not_warn(self):
        shown = self.add('Shown?', decision='decide')['qid']
        questions.shown(shown)
        trivial = [self.add(f'Trivial {key}?', decision=key)['qid']
                   for key in ('choice', 'question', 'plan_pick', 'runtime', 'text')]
        for qid in [shown] + trivial:
            with self.subTest(qid=qid):
                out = questions.answer(qid, choice=1, by='agent', reason='fine')
                self.assertNotIn('warning', out)
        self.assertEqual(self.notes(), [])

    def test_a_routine_document_review_can_take_the_recommendation_without_asking(self):
        file = self.write('design.md', '# Epic\n')
        waiting = {'id': 8, 'kind': 'draft', 'question': 'Accept this design?',
                   'draft_file': str(file), 'edited_file': str(file)}
        sdir = self.session(waiting)
        qid = self.add('Accept this design?', options=None, session=sdir.name, prompt=8,
                       decision='design')['qid']
        out = questions.answer_reply(qid, 'recommended', by='agent',
                                     reason='trivial: the design follows the agreed scope')
        self.assertEqual((out['answer']['action'], out['shown']), ('accept', False))
        self.assertNotIn('warning', out)
        self.assertEqual([m['send'] for m in self.inbox(sdir)], ['1\n'])

        approval = self.add('Start the stories?', kind='yesno', options=None, decision='design')['qid']
        out = questions.answer(approval, choice=1, by='agent', reason='trivial: the design is ready')
        self.assertIn('never shown', out['warning'])

    def test_a_user_answer_never_warns(self):
        qid = self.add(decision='triage')['qid']
        self.assertNotIn('warning', questions.answer(qid, choice=1, by='user'))
        qid = self.add(decision='limit')['qid']
        self.assertNotIn('warning', questions.answer_reply(qid, '1'))
        self.assertEqual(self.notes(), [])

    def test_a_reply_by_an_agent_warns_too(self):
        qid = self.add(decision='recovery')['qid']
        out = questions.answer_reply(qid, 'recommended', by='agent', reason='the user said so')
        self.assertTrue(out['understood'])
        self.assertIn('never shown', out['warning'])
        self.assertEqual(self.notes()[-1]['reason'], 'the user said so')

    def test_a_question_that_became_stale_has_no_warning_and_no_note(self):
        sdir = self.session(dict(CHOICE))
        qid = self.add('Pick a store', options=None, decision='limit', session=sdir.name,
                       prompt=3)['qid']
        common.write_json(sdir / 'state.json', {'status': 'waiting',
                                                'waiting': dict(CHOICE, id=4)})
        out = questions.answer(qid, choice=1, by='agent', reason='x')
        self.assertEqual(out['state'], 'stale')
        self.assertNotIn('warning', out)
        self.assertEqual([n['text'] for n in self.notes() if 'without showing' in n['text']], [])

    def test_the_command_prints_the_warning(self):
        qid = self.add(decision='design')['qid']
        out = self.ap('question', 'answer', qid, '--choice', '1', '--by', 'agent',
                      '--reason', 'the user said so')
        self.assertIn('never shown', out['warning'])
        self.assertEqual(out['state'], 'answered')


class SupervisorQueuePrompts(unittest.TestCase):

    def setUp(self):
        default_policy(self)  # the asserted times are the built-in ones
    """The supervisor side: a worker session's prompts have only a safety deadline."""

    def make(self, queue):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        sdir = Path(tmp.name)
        (sdir / 'inbox').mkdir()
        common.write_json(sdir / 'session.json', {
            'kind': 'run', 'target': 'docs/plans/x.md', 'repo': tmp.name, 'argv': ['ralphex'],
            'policy': timing.load_policy(), **({'queue_prompts': True} if queue else {})})
        sup = supervisor.Supervisor(sdir)
        self.addCleanup(sup.log.close)
        sup.proc = test_autopilot.FakeProc(rc=None)
        return sdir, sup

    def test_a_queue_prompt_has_a_safety_deadline_and_keeps_its_id_over_many_polls(self):
        sdir, sup = self.make(queue=True)
        prompt = {'kind': 'choice', 'question': 'Pick', 'options': ['A', 'B'], 'free_text': False}
        sup.handle_prompt(dict(prompt))
        waiting = sup.state['waiting']
        self.assertAlmostEqual(waiting['deadline'] - waiting['asked_at'], 1800, delta=5)
        self.assertEqual((waiting['remind_at'], waiting['queue']), (None, True))
        self.assertEqual(waiting['policy_key'], 'runtime')
        for _ in range(5):
            sup.handle_prompt(dict(prompt))
        self.assertIs(sup.state['waiting'], waiting)
        self.assertEqual(sum(e['kind'] == 'waiting' for e in sup.state['events']), 1)
        sup.check_deadline()
        self.assertIs(sup.state['waiting'], waiting)
        self.assertFalse((sdir / 'decisions.jsonl').exists())
        # without queue_prompts the prompt keeps the v1 policy deadline
        _, v1 = self.make(queue=False)
        v1.handle_prompt(dict(prompt))
        self.assertIsNotNone(v1.state['waiting']['deadline'])
        self.assertNotIn('queue', v1.state['waiting'])

    def test_an_answer_of_the_queue_is_logged_with_its_question(self):
        sdir, sup = self.make(queue=True)
        sup.handle_prompt({'kind': 'choice', 'question': 'Pick', 'options': ['A', 'B'],
                           'free_text': False})
        pid = sup.state['waiting']['id']
        common.write_json(sdir / 'inbox' / '1.json', {
            'send': '2\n', 'summary': 'B', 'by': 'auto', 'reason': 'no reply', 'prompt_id': pid,
            'qid': 'flow-x.q1', 'recommended': True, 'waited_min': 12.0})
        sup.process_inbox()
        entry = json.loads((sdir / 'decisions.jsonl').read_text().splitlines()[-1])
        self.assertEqual({k: entry[k] for k in ('by', 'answer', 'qid', 'recommended',
                                                'waited_min')},
                         {'by': 'auto', 'answer': 'B', 'qid': 'flow-x.q1', 'recommended': True,
                          'waited_min': 12.0})
        sup.proc.stdin.write.assert_called_with(b'2\n')

    def test_next_shows_the_timer_of_a_prompt_outside_the_queue(self):
        sdir, sup = self.make(queue=False)
        sup.handle_prompt({'kind': 'choice', 'question': 'Pick', 'options': ['A', 'B'],
                           'free_text': False})
        out = watch.report(sdir, common.read_json(sdir / 'state.json'), 0)
        self.assertRegex(watch.next_text(out, sdir),
                         r'· auto-answer at \d\d:\d\d \(in \d+ min\)')
        self.assertIn('· no auto-answer: waits for the user',
                      watch.next_text(dict(out, auto_answer_in_s=None), sdir))


class SafetyDeadline(Queue):
    """A queued prompt that no question claims gets the v1 answer at 3 x the runtime wait."""

    PROMPT = {'kind': 'choice', 'question': 'Pick', 'options': ['A', 'B'], 'free_text': False}

    def setUp(self):
        super().setUp()
        for module in (prompts, watch):
            patcher = unittest.mock.patch.object(module, 'now', lambda: self.clock)
            patcher.start()
            self.addCleanup(patcher.stop)

    def worker(self, prompt=None, policy=None, kind='run'):
        """The supervisor of a worker session of the flow, with one open prompt."""
        sdir = self.state / 'sessions' / '20261201-120000-run-safety'
        (sdir / 'inbox').mkdir(parents=True)
        common.write_json(sdir / 'session.json', {
            'kind': kind, 'target': 'docs/plans/x.md', 'repo': str(self.repo),
            'argv': ['ralphex'], 'flow': self.flow, 'queue_prompts': True,
            'policy': policy or timing.load_policy()})
        sup = supervisor.Supervisor(sdir)
        self.addCleanup(sup.log.close)
        sup.proc = test_autopilot.FakeProc(rc=None)
        sup.handle_prompt(dict(prompt or self.PROMPT))
        return sdir, sup

    def claim(self, sdir, sup):
        return self.add('Pick', options=None, session=sdir.name,
                        prompt=sup.state['waiting']['id'])['qid']

    def check(self, sup, after):
        """Move the clock, check the deadline; what the runner got so far."""
        self.clock += after
        sup.check_deadline()
        return [c.args[0] for c in sup.proc.stdin.write.call_args_list]

    @staticmethod
    def answers(sdir):
        return [d for d in common.read_jsonl(sdir / 'decisions.jsonl') if d['kind'] == 'answer']

    @staticmethod
    def report(sdir):
        return watch.report(sdir, common.read_json(sdir / 'state.json'), 0)

    def recommend(self, sdir):
        """What `AP recommend` prints for the open prompt of the session."""
        args = argparse.Namespace(session=sdir.name, choice=1, text=None, reason='simpler')
        with unittest.mock.patch.object(answers, 'emit') as emit, \
                unittest.mock.patch.object(answers, 'now', lambda: self.clock):
            answers.cmd_recommend(args)
        return emit.call_args.args[0]

    def test_recommend_shows_the_safety_time_of_an_unclaimed_prompt(self):
        sdir, sup = self.worker()
        sup.save()
        self.assertEqual(self.recommend(sdir)['auto_answer_in_s'], 1800)

    def test_the_safety_time_is_3_times_the_runtime_wait(self):
        with unittest.mock.patch.dict(os.environ, {'AUTOPILOT_TIMEOUTS': 'runtime=20m'}):
            policy = timing.load_policy()
        _, sup = self.worker(policy=policy)
        self.assertEqual(sup.state['waiting']['deadline'], self.clock + 3600)

    def test_the_own_wait_of_a_plan_draft_does_not_change_the_safety_time(self):
        draft = {'kind': 'draft', 'question': 'Accept the draft?'}
        _, sup = self.worker(draft, kind='plan')
        self.assertEqual(sup.state['waiting']['policy_key'], 'draft')
        self.assertEqual(sup.state['waiting']['deadline'], self.clock + 1800)

    def test_an_answer_on_its_way_stops_the_safety_answer(self):
        sdir, sup = self.worker()
        answers.post_answer(sdir, sup.state['waiting'], '2\n', 'B', 'agent', 'trivial')
        self.assertEqual(self.check(sup, 1800), [])
        sup.process_inbox()
        self.assertEqual(self.check(sup, 0), [b'2\n'])

    def test_a_prompt_nobody_claims_gets_the_fallback_after_30_minutes(self):
        sdir, sup = self.worker()
        waiting = sup.state['waiting']
        self.assertEqual((waiting['deadline'], waiting['remind_at']), (self.clock + 1800, None))
        out = self.report(sdir)
        self.assertEqual(out['auto_answer_in_s'], 1800)
        self.assertRegex(watch.next_text(out, sdir), r'· safety answer at \d\d:\d\d '
                         r'\(in 30 min\), question add replaces it')
        self.assertEqual((self.check(sup, 1799), self.answers(sdir)), ([], []))
        with unittest.mock.patch.object(watch, 'flow_questions',
                                        wraps=watch.flow_questions) as scans:
            self.assertEqual(self.check(sup, 1), [b'1\n'])
        self.assertEqual(scans.call_count, 1)  # one queue read for the deadline answer
        self.assertEqual(self.check(sup, 60), [b'1\n'])
        [entry] = self.answers(sdir)
        self.assertEqual((entry['by'], entry['answer'], entry['recommended'], entry['waited_min']),
                         ('auto', 'A', False, 30.0))
        self.assertEqual(entry['reason'], 'safety deadline, no question add: no reply and no '
                                          'recommendation: took the first option')

    def test_a_report_does_not_pass_a_next_prompt_that_its_state_lacks(self):
        sdir, sup = self.worker()
        self.check(sup, 1800)
        st = common.read_json(sdir / 'state.json')  # what the watch read
        sup.handle_prompt(dict(self.PROMPT, question='Next'))
        out = watch.report(sdir, st, 0)
        self.assertEqual(out['seq'], st['seq'])
        self.assertLess(out['seq'], sup.state['waiting']['id'])  # it still wakes the next watch
        self.assertEqual(self.report(sdir)['seq'], sup.state['seq'])

    def test_a_long_unsaved_prompt_is_not_passed_by_a_later_event(self):
        sdir, sup = self.worker()
        self.check(sup, 1800)
        st = common.read_json(sdir / 'state.json')  # what the watch read
        sup.handle_prompt(dict(self.PROMPT, question='Next ' * 4000))  # more than the log tail
        sup.event('note')
        out = watch.report(sdir, st, 0)
        self.assertEqual(out['seq'], st['seq'])
        self.assertLess(out['seq'], sup.state['waiting']['id'])
        self.assertEqual(self.report(sdir)['seq'], sup.state['seq'])

    def test_an_event_of_the_output_reader_cannot_take_the_prompt_id(self):
        sdir, sup = self.worker()
        self.check(sup, 1800)
        real = sup.event
        reader = threading.Thread(target=real, args=('section',))

        def event(kind, **data):
            if kind == 'waiting':  # the reader logs just before the prompt event
                reader.start()
                reader.join(0.2)
            real(kind, **data)

        with unittest.mock.patch.object(sup, 'event', event):
            sup.handle_prompt(dict(self.PROMPT, question='Next'))
        reader.join(5)
        [logged] = [e for e in common.read_jsonl(sdir / 'events.jsonl')
                    if e['kind'] == 'waiting' and e['prompt']['question'] == 'Next']
        self.assertEqual(logged['seq'], sup.state['waiting']['id'])

    def test_a_long_last_event_makes_no_full_log_read(self):
        sdir, sup = self.worker()
        for _ in range(200):
            sup.event('note', line='x' * 1000)
        sup.event('note', line='x' * 20000)  # more than the log tail
        st = common.read_json(sdir / 'state.json')
        with unittest.mock.patch.object(watch, 'read_jsonl', wraps=watch.read_jsonl) as reads:
            self.assertEqual(watch.events_since(sdir, st, st['seq']), [])
        size = (sdir / 'events.jsonl').stat().st_size
        self.assertTrue(all(0 < c.kwargs.get('tail', 0) < size for c in reads.call_args_list))

    def test_the_safety_answer_takes_a_registered_recommendation(self):
        sdir, sup = self.worker()
        common.write_json(sdir / 'recommend.json', {
            'prompt_id': sup.state['waiting']['id'], 'send': '2\n', 'summary': 'B',
            'reason': 'simpler'})
        self.assertEqual(self.check(sup, 1800), [b'2\n'])
        [entry] = self.answers(sdir)
        self.assertTrue(entry['recommended'])
        self.assertEqual(entry['reason'], 'safety deadline, no question add: no reply in 30 min: '
                                          'took the recommended option. simpler')

    def test_a_queue_question_holds_the_safety_deadline(self):
        sdir, sup = self.worker()
        deadline = sup.state['waiting']['deadline']
        qid = self.claim(sdir, sup)
        out = self.report(sdir)
        self.assertIsNone(out['auto_answer_in_s'])
        self.assertIn('· in the question queue: its head timer decides', watch.next_text(out, sdir))
        self.assertIsNone(self.recommend(sdir)['auto_answer_in_s'])
        with unittest.mock.patch.object(prompts, 'claimed', wraps=prompts.claimed) as reads:
            self.assertEqual(self.check(sup, 1799), [])
            self.assertEqual(reads.call_count, 0)  # the queue is read only after the deadline
            for after in (2, 0.5, 0.5):
                self.assertEqual(self.check(sup, after), [])
            self.assertEqual(reads.call_count, 1)  # and at most every 2 seconds
        self.assertEqual(sup.state['waiting']['deadline'], deadline)
        self.assertEqual(questions.shown(qid)['auto_answer_in_s'], 600)
        self.clock += 600
        self.assertEqual(self.get(qid)['state'], 'answered')  # the queue timer decided
        self.assertEqual(self.check(sup, 0), [])  # its answer is on the way
        sup.process_inbox()
        self.assertEqual(self.check(sup, 0), [b'1\n'])
        [entry] = self.answers(sdir)
        self.assertEqual((entry['qid'], entry['by']), (qid, 'auto'))
        self.assertNotIn('safety deadline', entry['reason'])

    def test_a_question_cancelled_before_the_deadline_leaves_it_as_it_was(self):
        sdir, sup = self.worker()
        self.claim(sdir, sup)
        questions.cancel(self.flow, 'the worker stopped')
        self.assertEqual(self.report(sdir)['auto_answer_in_s'], 1800)
        self.assertEqual(self.check(sup, 1799), [])
        self.assertEqual(self.check(sup, 1), [b'1\n'])

    def test_a_question_cancelled_after_the_deadline_gives_the_answer_at_the_next_check(self):
        sdir, sup = self.worker()
        self.claim(sdir, sup)
        self.assertEqual(self.check(sup, 1801), [])
        questions.cancel(self.flow, 'the worker stopped')
        self.assertEqual(self.check(sup, prompts.CLAIM_CHECK_S), [b'1\n'])
        [entry] = self.answers(sdir)
        self.assertTrue(entry['reason'].startswith('safety deadline, no question add'))

    def test_a_claim_saved_just_before_the_queue_lock_stops_the_safety_answer(self):
        sdir, sup = self.worker()
        real = watch.queue_lock

        def claim_first(flow, wait=None):
            self.claim(sdir, sup)
            return real(flow, wait)

        with unittest.mock.patch.object(prompts, 'queue_lock', claim_first):
            self.assertEqual(self.check(sup, 1800), [])
        with unittest.mock.patch.object(prompts, 'claimed', wraps=prompts.claimed) as reads:
            for after in (0.2, 0.2):
                self.assertEqual(self.check(sup, after), [])
            self.assertEqual(reads.call_count, 0)  # the queue was read a moment ago
        self.assertEqual(self.answers(sdir), [])
        self.assertEqual(self.get(f'{self.flow}.q1')['state'], 'open')

    def test_the_safety_answer_waits_while_a_queue_call_holds_the_lock(self):
        sdir, sup = self.worker()
        with watch.queue_lock(self.flow):
            self.assertEqual(self.check(sup, 1800), [])
        self.assertEqual(self.check(sup, 0), [b'1\n'])

    def command(self, name, sdir, **args):
        """Run `AP answer`, `recommend` or `extend` for the session; what it printed."""
        with unittest.mock.patch.object(answers, 'emit') as emit, \
                unittest.mock.patch.object(answers, 'die', side_effect=SystemExit) as die, \
                unittest.mock.patch.object(answers, 'now', lambda: self.clock):
            try:
                getattr(answers, f'cmd_{name}')(argparse.Namespace(session=sdir.name, **args))
            except SystemExit:
                return die.call_args.args[0]
        return emit.call_args.args[0]

    def test_a_reply_accepted_while_the_deadline_runs_is_not_replaced(self):
        replies = {'answer': dict(choice=2, text=None, by='user', reason=None),
                   'recommend': dict(choice=2, text=None, reason='simpler'),
                   'extend': dict(never=False, by='10m')}
        for name, args in replies.items():
            with self.subTest(name):
                shutil.rmtree(self.state / 'sessions', ignore_errors=True)
                sdir, sup = self.worker()
                sup.save()
                real, printed = watch.answer_lock, []

                def reply_first(folder, wait=None):
                    with unittest.mock.patch.object(answers, 'answer_lock', real):
                        printed.append(self.command(name, sdir, **args))
                    return real(folder, wait)

                with unittest.mock.patch.object(prompts, 'answer_lock', reply_first):
                    sent = self.check(sup, 1800)
                self.assertTrue(printed[0]['ok'])
                # a recommendation is what the deadline takes; the others stop it
                self.assertEqual(sent, [b'2\n'] if name == 'recommend' else [])
                sup.process_inbox()
                self.assertEqual(self.check(sup, 0), [] if name == 'extend' else [b'2\n'])
                self.assertNotIn('stale-answer', [e['kind'] for e in sup.state['events']])

    def test_the_runner_gets_the_safety_answer_with_no_lock_held(self):
        sdir, sup = self.worker()
        held = []
        sup.proc.stdin.write.side_effect = lambda data: held.append(common.held_locks())
        self.assertEqual(self.check(sup, 1800), [b'1\n'])
        self.assertEqual(held, [[]])

    def test_a_failed_safety_write_is_retried_and_reads_no_queue(self):
        sdir, sup = self.worker()
        sup.proc.stdin.write.side_effect = BrokenPipeError('gone')
        self.check(sup, 1800)
        with unittest.mock.patch.object(prompts, 'claimed') as read:
            for _ in range(5):
                self.check(sup, 3)
        read.assert_not_called()
        self.assertEqual(self.answers(sdir), [])
        self.assertIn('already answered', self.command(
            'answer', sdir, choice=2, text=None, by='user', reason=None))
        sup.proc.stdin.write.side_effect = None
        sup.process_inbox()
        [entry] = self.answers(sdir)
        self.assertEqual((entry['by'], entry['answer']), ('auto', 'A'))
        self.assertIsNone(sup.state['waiting'])

    def test_a_decide_zero_answer_is_not_a_timeout_line_of_the_session(self):
        sdir, sup = self.worker({'kind': 'yesno', 'question': 'Implement it?'})
        answers.post_answer(sdir, sup.state['waiting'], 'y\n', 'yes', 'auto', timing.NOT_ASKED)
        sup.process_inbox()
        [entry] = self.answers(sdir)
        self.assertEqual((entry['by'], entry['reason']), ('auto', timing.NOT_ASKED))
        self.assertEqual([line for line in self.report(sdir)['updates'] if 'yes' in line], [])

    def test_the_deadline_waits_while_a_command_holds_the_answer_lock(self):
        sdir, sup = self.worker()
        with watch.answer_lock(sdir):
            self.assertEqual(self.check(sup, 1800), [])
        self.assertEqual(self.check(sup, 0), [b'1\n'])

    def test_a_reply_after_the_deadline_answer_is_refused(self):
        sdir, sup = self.worker()
        self.assertEqual(self.check(sup, 1800), [b'1\n'])
        printed = self.command('answer', sdir, choice=2, text=None, by='user', reason=None)
        self.assertEqual(printed, 'the session is not waiting for input')

    def test_a_late_reply_never_answers_the_next_prompt(self):
        sdir, sup = self.worker()
        first = sup.state['waiting']['id']
        self.assertEqual(self.check(sup, 1800), [b'1\n'])
        sup.state['seq'] += 1
        sup.handle_prompt({'kind': 'yesno', 'question': 'Delete the branch?'})
        sup.save()
        second = sup.state['waiting']['id']
        replies = {'answer': dict(yes=True, no=False, text=None, choice=None, by='user',
                                  reason=None),
                   'recommend': dict(yes=True, no=False, text=None, choice=None, reason='why'),
                   'extend': dict(never=False, by='10m')}
        for name, args in replies.items():
            with self.subTest(name):
                self.assertIn(f'a response time answered prompt {first}',
                              self.command(name, sdir, **args))
                self.assertIn(f'prompt {first} is closed',
                              self.command(name, sdir, prompt=first, **args))
        self.assertEqual(list((sdir / 'inbox').glob('*.json')), [])
        self.assertFalse((sdir / 'recommend.json').exists())
        self.assertIn(f'answer: AP answer {sdir.name} --prompt {second} --yes',
                      watch.next_text(self.report(sdir), sdir))
        self.assertTrue(self.command('answer', sdir, prompt=second, **replies['answer'])['ok'])

    def test_a_prompt_that_needs_input_reads_no_queue_until_a_recommendation(self):
        sdir, sup = self.worker({'kind': 'text', 'prompt': 'Name the table'})
        self.assertEqual(self.check(sup, 1800), [])
        self.assertTrue(sup.state['waiting']['needs_input'])
        with unittest.mock.patch.object(prompts, 'claimed') as read:
            for _ in range(5):
                self.assertEqual(self.check(sup, 3), [])
        read.assert_not_called()
        common.write_json(sdir / 'recommend.json', {
            'prompt_id': sup.state['waiting']['id'], 'send': 'users\n', 'summary': 'users'})
        self.assertEqual(self.check(sup, 3), [b'users\n'])

    def test_question_add_refuses_a_prompt_that_closed_before_the_queue_lock(self):
        sdir, sup = self.worker()
        sup.save()
        real = watch.queue_lock

        def close_first(flow, wait=None):
            if sup.state['waiting']:
                self.check(sup, 1800)
            return real(flow, wait)

        with unittest.mock.patch.object(prompts, 'queue_lock', real), \
                unittest.mock.patch.object(questions, 'queue_lock', close_first):
            with self.assertRaisesRegex(questions.QuestionError, 'has no open prompt'):
                self.claim(sdir, sup)
        self.assertEqual(questions.list_questions(self.flow)['questions'], [])

    def test_the_relay_line_of_a_free_text_prompt_asks_for_a_text(self):
        sdir, sup = self.worker({'kind': 'text', 'prompt': 'Name the table'})
        self.check(sup, 1800)
        text = watch.next_text(self.report(sdir), sdir)
        self.assertIn('--question "..." --recommend-text "..." --reason', text)
        self.assertNotIn('--recommend N', text)
        qid = self.add('Name?', options=None, recommend=None, recommend_text='users',
                       session=sdir.name, prompt=sup.state['waiting']['id'], decision='text')['qid']
        self.assertEqual(self.get(qid)['recommended'], 'users')

    def test_only_an_open_or_answered_question_of_the_prompt_claims_it(self):
        sdir, sup = self.worker()
        self.claim(sdir, sup)
        waiting = sup.state['waiting']
        path = self.state / 'flows' / self.flow / 'questions' / 'q1.json'
        record = common.read_json(path)
        for state, held in (('open', True), ('answered', True), ('stale', False),
                            ('cancelled', False)):
            with self.subTest(state=state):
                common.write_json(path, dict(record, state=state))
                self.assertIs(watch.claimed(sdir, sup.meta, waiting), held)
        common.write_json(path, record)
        for name, folder, meta, prompt in (
                ('another session', sdir.with_name('other'), sup.meta, waiting),
                ('another prompt', sdir, sup.meta, dict(waiting, id=waiting['id'] + 1)),
                ('no flow', sdir, dict(sup.meta, flow=None), waiting)):
            with self.subTest(name):
                self.assertFalse(watch.claimed(folder, meta, prompt))

    def test_a_new_prompt_does_not_take_the_queue_read_of_the_old_one(self):
        with unittest.mock.patch.dict(os.environ, {'AUTOPILOT_TIMEOUTS': 'runtime=0s'}):
            policy = timing.load_policy()
        sdir, sup = self.worker(policy=policy)
        self.claim(sdir, sup)
        self.assertEqual(self.check(sup, 0), [])  # held: this read is kept for 2 seconds
        sup.handle_prompt(dict(self.PROMPT, question='Pick again'))
        self.assertEqual(self.check(sup, 0), [b'1\n'])

    def test_flow_next_shows_the_question_of_a_replaced_prompt_as_stale(self):
        sdir, sup = self.worker()
        qid = self.claim(sdir, sup)
        sup.handle_prompt(dict(self.PROMPT, question='Pick again'))
        text = flowwatch.flow_text(flowwatch.flow_next(self.flow, 0))  # one check, no wait
        self.assertIn(f'• {qid} is stale, nothing sent: the session now waits on prompt '
                      f"{sup.state['waiting']['id']}", text.splitlines())

    def test_free_text_without_a_recommendation_still_needs_input(self):
        text = {'kind': 'text', 'prompt': 'Enter your answer'}
        sdir, sup = self.worker(text)
        pid = sup.state['waiting']['id']
        self.assertEqual(self.check(sup, 1800), [])
        sup.handle_prompt(dict(text))  # the next poll of the runner output
        self.assertEqual(self.check(sup, 60), [])
        self.assertEqual((sup.state['waiting']['id'], self.answers(sdir)), (pid, []))
        self.assertEqual([e['kind'] for e in sup.state['events']].count('needs-input'), 1)
        out = self.report(sdir)
        self.assertIsNone(out['auto_answer_in_s'])
        shown = watch.next_text(out, sdir)
        self.assertIn(f'PROMPT text (id {pid}) · still needs input: no safe answer at the '
                      'deadline', shown)
        self.assertNotRegex(shown, r'answer at \d')  # no clock time
        posted = flowwatch.flow_next(self.flow, 0)['updates']
        self.assertEqual(sum('⚠ Still needs input:' in line for line in posted), 1)
        # more time is a new deadline: the prompt shows it again
        common.write_json(sdir / 'inbox' / '1.json', {'extend': 600, 'prompt_id': pid})
        sup.process_inbox()
        sup.save()
        self.assertEqual(self.report(sdir)['auto_answer_in_s'], 600)

    def test_a_held_prompt_that_needs_input_reads_the_queue_not_still_needs_input(self):
        sdir, sup = self.worker({'kind': 'text', 'prompt': 'Name the table'})
        self.assertEqual(self.check(sup, 1800), [])
        self.assertTrue(sup.state['waiting']['needs_input'])
        sup.save()
        self.assertIn('still needs input', watch.next_text(self.report(sdir), sdir))
        self.add('Name?', options=None, recommend=None, recommend_text='users',
                 session=sdir.name, prompt=sup.state['waiting']['id'], decision='text')
        shown = watch.next_text(self.report(sdir), sdir)
        self.assertIn('· in the question queue: its head timer decides', shown)
        self.assertNotIn('still needs input', shown)

    def test_runtime_never_gives_no_safety_deadline(self):
        with unittest.mock.patch.dict(os.environ, {'AUTOPILOT_TIMEOUTS': 'runtime=never'}):
            policy = timing.load_policy()
        sdir, sup = self.worker(policy=policy)
        waiting = sup.state['waiting']
        self.assertEqual((waiting['deadline'], waiting['queue']), (None, True))
        self.assertEqual(self.check(sup, 30 * 86400), [])
        self.assertIn('· no timer of its own: relay it with question add',
                      watch.next_text(self.report(sdir), sdir))


class ReplacedWatch(unittest.TestCase):
    """A `next` or `wait` that a newer one replaced reports nothing and moves no cursor."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.sdir = Path(tmp.name)
        common.write_json(self.sdir / 'state.json', {
            'status': 'waiting', 'pid': os.getpid(), 'seq': 2, 'events': [],
            'waiting': {'id': 2, 'kind': 'yesno', 'question': 'Go on?'}})

    def watch(self, worker=None):
        return watch.watch(self.sdir, lambda: (0, 0), 0, worker=worker)

    def test_a_watch_replaced_after_it_found_a_prompt_reports_nothing(self):
        for worker, lease in ((None, 'watcher.json'), ('run-1', 'worker.json')):
            with self.subTest(lease):
                @contextlib.contextmanager
                def newer_takes_over(*args):
                    yield
                    common.write_json(self.sdir / lease, {'pid': 1})

                with unittest.mock.patch.object(watch, 'worker_lease', newer_takes_over):
                    self.assertIsNone(self.watch(worker))
                self.assertEqual(common.read_json(self.sdir / lease), {'pid': 1})
                self.assertFalse((self.sdir / watch.seen_file(worker)).exists())

    def test_the_owner_of_the_session_is_written_under_the_takeover_lock(self):
        common.write_json(self.sdir / 'session.json', {'owner': 'old-chat'})
        lock, held = self.sdir / 'watcher.lock', []
        real = watch.write_json

        def write(path, data):
            if path.name == 'session.json':
                held.append((lock.exists(), data['owner']))
            real(path, data)

        with unittest.mock.patch.object(watch, 'write_json', write), \
                unittest.mock.patch.object(watch, 'host_session_id', lambda: 'new-chat'):
            self.watch()
        self.assertEqual(held, [(True, 'new-chat')])

    def test_the_cursor_is_read_under_the_lock_that_covers_the_report(self):
        lock, held = self.sdir / 'watcher.lock', []

        def cursor():
            held.append(lock.exists())
            return 0, 0

        real = watch.report

        def report(*args):
            held.append(lock.exists())
            return real(*args)

        with unittest.mock.patch.object(watch, 'report', report):
            self.assertEqual(watch.watch(self.sdir, cursor, 0)['seq'], 2)
        self.assertEqual(held, [True, True])
        self.assertFalse(lock.exists())


class Policy(unittest.TestCase):

    def test_triage_and_design_keys_and_their_overrides(self):
        default_policy(self)
        policy = timing.load_policy()
        self.assertEqual((policy['triage']['timeout'], policy['triage']['remind_before']),
                         (900, None))
        self.assertEqual((policy['design']['timeout'], policy['design']['remind_before']),
                         (3600, 900))
        with unittest.mock.patch.dict(os.environ, {
                'AUTOPILOT_TIMEOUTS': 'triage=5m,design=2h,design.remind=20m'}):
            policy = timing.load_policy()
        self.assertEqual((policy['triage']['timeout'], policy['design']['timeout'],
                          policy['design']['remind_before']), (300, 7200, 1200))


class QueueWithRunner(unittest.TestCase):
    """The whole path with the fake runner: a plan session of a flow, its prompts in the queue."""

    def setUp(self):
        test_autopilot.AutopilotDriver.setUp(self)
        self.env['AUTOPILOT_TIMEOUTS'] = ''  # the asserted times are the built-in ones
        # a chat worker relays the prompts of the plan session: the old worker path
        autopilot_ready.driver_off(self.env['AUTOPILOT_CONFIG'])

    drive = test_autopilot.AutopilotDriver.drive
    wait = test_autopilot.AutopilotDriver.wait
    until = test_autopilot.AutopilotDriver.until

    def test_plan_prompts_go_through_the_queue_to_the_runner(self):
        flow = self.drive('flow', 'start', '--kind', 'simple', '--task', 'add caching')['flow']
        sid = self.drive('plan', '--desc', 'add caching', '--flow', flow)['session']
        sdir = Path(self.env['AUTOPILOT_STATE_DIR']) / 'sessions' / sid
        self.assertTrue(common.read_json(sdir / 'session.json')['queue_prompts'])
        rep = self.until(sid, 'waiting')
        w = rep['waiting']
        self.assertEqual((w['kind'], w['queue']), ('question', True))
        self.assertAlmostEqual(w['deadline'] - w['asked_at'], 1800, delta=5)
        self.assertGreater(rep['auto_answer_in_s'], 1700)  # the safety deadline
        for _ in range(3):  # the prompt keeps its ID while the runner waits
            again = self.drive('wait', sid, '--timeout', '1', '--since', str(rep['seq']))
            self.assertEqual(again['waiting']['id'], w['id'])
        bad = self.drive('question', 'add', '--flow', flow, '--from', 'worker-1',
                         '--question', 'Which cache backend?', '--session', sid,
                         '--prompt', str(w['id']), '--recommend', '9', '--reason', 'x',
                         '--decision', 'question')
        self.assertEqual(bad, {'error': 'bad recommendation: choice must be 1-2'})
        q = self.drive('question', 'add', '--flow', flow, '--from', 'worker-1',
                       '--question', 'Which cache backend?', '--session', sid,
                       '--prompt', str(w['id']), '--recommend', '2', '--reason', 'no new service',
                       '--decision', 'question')
        self.assertEqual((q['kind'], q['options'], q['head']),
                         ('question', ['Redis', 'In-memory, local'], True))
        self.assertTrue(self.drive('question', 'shown', q['qid'])['shown'])
        self.assertTrue(self.drive('question', 'answer', q['qid'], '--choice', '2',
                                   '--by', 'user')['sent'])
        rep = self.until(sid, 'waiting', rep['seq'])
        self.assertEqual(rep['waiting']['kind'], 'draft')
        draft = self.drive('question', 'add', '--flow', flow, '--from', 'worker-1',
                           '--question', 'Review the plan draft', '--session', sid,
                           '--prompt', str(rep['waiting']['id']), '--recommend', '1',
                           '--reason', 'it covers the task', '--decision', 'draft')
        self.drive('question', 'shown', draft['qid'])
        self.drive('question', 'answer', draft['qid'], '--action', 'revise', '--text',
                   'split it', '--by', 'user')
        rep = self.until(sid, 'waiting', rep['seq'])
        again = self.drive('question', 'add', '--flow', flow, '--from', 'worker-1',
                           '--question', 'Review the plan draft', '--session', sid,
                           '--prompt', str(rep['waiting']['id']), '--recommend', '1',
                           '--reason', 'revised', '--decision', 'draft')
        self.drive('question', 'answer', again['qid'], '--action', 'accept', '--by', 'agent')
        self.until(sid, 'done', rep['seq'])
        log = (sdir / 'output.log').read_text(encoding='utf-8')
        self.assertIn('ANSWER: In-memory, local', log)
        self.assertIn('FEEDBACK: split it', log)
        answers = [json.loads(line) for line in
                   (sdir / 'decisions.jsonl').read_text(encoding='utf-8').splitlines()
                   if json.loads(line).get('kind') == 'answer' and json.loads(line).get('qid')]
        self.assertEqual([(a['qid'], a['answer']) for a in answers],
                         [(q['qid'], 'In-memory, local'), (draft['qid'], 'revise: split it'),
                          (again['qid'], 'accept')])
        listed = self.drive('question', 'list', '--flow', flow)
        self.assertEqual((listed['open'], [x['state'] for x in listed['questions']]),
                         (0, ['answered', 'answered', 'answered']))


if __name__ == '__main__':
    unittest.main()
