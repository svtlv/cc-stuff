"""Autopilot 2: the question queue of a flow (question add, shown, wait, answer, extend, list)."""
import contextlib
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / 'autopilot/skills/autopilot/scripts/autopilot.py'
sys.path.insert(0, str(DRIVER.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from autopilot_driver import common, flows, questions, supervisor, timing  # noqa: E402
from autopilot_driver.supervisor import prompts  # noqa: E402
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


class SupervisorQueuePrompts(unittest.TestCase):
    """The supervisor side: a worker session's prompts have no timer of their own."""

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

    def test_a_queue_prompt_has_no_deadline_and_keeps_its_id_over_many_polls(self):
        sdir, sup = self.make(queue=True)
        prompt = {'kind': 'choice', 'question': 'Pick', 'options': ['A', 'B'], 'free_text': False}
        sup.handle_prompt(dict(prompt))
        waiting = sup.state['waiting']
        self.assertEqual((waiting['deadline'], waiting['remind_at'], waiting['queue']),
                         (None, None, True))
        self.assertEqual(waiting['policy_key'], 'runtime')
        for _ in range(5):
            sup.handle_prompt(dict(prompt))
        self.assertIs(sup.state['waiting'], waiting)
        self.assertEqual(sum(e['kind'] == 'waiting' for e in sup.state['events']), 1)
        with unittest.mock.patch.object(prompts, 'now', lambda: time.time() + 30 * 86400):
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
        self.assertEqual((w['kind'], w['queue'], w['deadline']), ('question', True, None))
        self.assertIsNone(rep['auto_answer_in_s'])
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
