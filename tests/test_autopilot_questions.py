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
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / 'autopilot/skills/autopilot/scripts/autopilot.py'
sys.path.insert(0, str(DRIVER.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from autopilot_driver import (  # noqa: E402
    answers, cli, common, flowdone, flows, questions, supervisor, timing, watch)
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


class DoneFlow(Queue):
    """A done flow shows no open question: a command that died after it saved `done` left one."""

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


class FifoAndTimers(Queue):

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


class Kinds(Queue):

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


OTHERS = ['SQLite', 'Files', common.OTHER]
MISSING, NO_OPTION = 'give --choice N or --text', 'give --choice N, or --text matching an option'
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

    def lines(self):
        return [(d['kind'], d.get('answer')) for d in self.flow_log()]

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


class Replies(Queue):
    """question answer --reply: a number, an option, a word or free text."""

    def reply(self, qid, text, **kw):
        return questions.answer_reply(qid, text, **kw)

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


if __name__ == '__main__':
    unittest.main()
