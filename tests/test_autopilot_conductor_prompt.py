"""conductprompt: the prompts of the design session that the conductor runs (Story 4).

Unit tests with no process. The design session is a `Supervisor` object over a session folder of
the flow, with a fake runner (`FakeProc`): the test makes its prompts with `handle_prompt` and
delivers the inbox with `process_inbox`. The decision model is the fake launch of
test_autopilot_decision (`FakeLaunch` writes the decide session by hand, the test writes its end
and its result.json), with a fake `claude` on the program lookup.
"""
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)
from autopilot_driver import (  # noqa: E402
    answers, common, conductprompt, conductrec, decide, flows, flowtext, flowwatch, questions,
    supervisor, timing)
from autopilot_driver.patterns import (  # noqa: E402
    DESIGN_REVIEW_PICK_Q, REVIEW_ALL, REVIEW_APPLY_Q, REVIEW_EXTERNAL, REVIEW_NONE, REVIEW_SAME,
    REVIEW_SKIP, START_STORY_Q, STOP_HERE)
from autopilot_driver.supervisor import prompts  # noqa: E402
import test_autopilot_decision as decisions  # noqa: E402  (a module import: no test runs twice)
from test_autopilot_questions import default_policy  # noqa: E402

SID = '20261210-100000-plan-d1d1'
CHOICE = {'kind': 'choice', 'question': 'Which store should the cache use?',
          'options': ['SQLite', 'Files'], 'free_text': False}


class Killed(BaseException):
    """A kill of the conductor at one step (no `except Exception` catches it)."""


class FakeProc:
    """The runner of the design session: it takes the answers and never ends."""

    def __init__(self):
        self.pid, self.rc, self.returncode = 0, None, None
        self.stdin = mock.MagicMock()

    def poll(self):
        return None


class PromptCase(decisions.DecisionCase):
    """A complex flow with a design session (a Supervisor object) and a fake decision model."""

    def setUp(self):
        super().setUp()
        default_policy(self)  # the asserted times are the built-in ones
        self.flow = flows.start_flow('complex', 'add a design step', str(self.repo))['flow']
        self.sdir = self.state / 'sessions' / SID
        (self.sdir / 'inbox').mkdir(parents=True)
        common.write_json(self.sdir / 'session.json', {
            'kind': 'plan', 'mode': 'design', 'target': 'add a design step',
            'repo': str(self.repo), 'argv': ['ralphex'], 'flow': self.flow,
            'queue_prompts': True, 'policy': timing.load_policy(), 'created': common.now()})
        self.sup = supervisor.Supervisor(self.sdir)
        self.addCleanup(self.sup.log.close)
        self.sup.proc = FakeProc()
        self.sup.save()

    def ask(self, prompt=None):
        """The runner asks prompt: the open prompt of the session state."""
        self.sup.handle_prompt(dict(prompt or CHOICE))
        return self.waiting()

    def waiting(self):
        return common.read_json(self.sdir / 'state.json').get('waiting')

    def record(self):
        return conductrec.read(self.flow) or {}

    def handle(self, waiting=None):
        return conductprompt.handle(self.flow, SID, waiting or self.waiting(), self.record())

    def catch_up(self, waiting=None):
        return conductprompt.catch_up(self.flow, self.record(), SID, waiting)

    def handled(self):
        return self.record().get('handled', {})  # no record yet: nothing handled

    def decision(self, ref):
        return decide.view(decide.read_record(*decide.parse_ref(ref)))

    def decision_refs(self):
        root = decide.decisions_dir(self.flow)
        return sorted(d.name for d in root.iterdir() if decide.ID_RE.fullmatch(d.name)) \
            if root.is_dir() else []

    def inbox(self):
        return [common.read_json(p) for p in sorted((self.sdir / 'inbox').glob('*.json'))]

    def flow_entries(self, **match):
        return [e for e in common.read_jsonl(common.flow_dir(self.flow) / 'decisions.jsonl')
                if all(e.get(k) == v for k, v in match.items())]

    def model_answers(self, ref, choice, reason):
        """The model runs `AP answer --by agent`, the supervisor delivers it, and the model ends
        with the outcome `answered`."""
        w = self.waiting()
        send, summary = answers.to_runner(w, answers.answer_to(
            w['kind'], w.get('options') or [], answers.PROMPT_WORDS, choice))
        answers.post_answer(self.sdir, w, send, summary, 'agent', reason)
        self.sup.process_inbox()
        self.end(self.decision(ref), result={'outcome': 'answered',
                                             'summary': 'the codebase settles it'})

    def model_asks(self, ref):
        """The model adds the critical question with a recommendation and ends with `asked`."""
        w = self.waiting()
        q = questions.add(self.flow, f'decision-{ref}', 'Which store should the cache use?',
                          'a real trade-off of speed and setup', 'recovery', session=SID,
                          prompt=w['id'], recommend=1)
        self.end(self.decision(ref), result={'outcome': 'asked', 'qid': q['qid'],
                                             'summary': 'a real trade-off'})
        return q['qid']

    def model_gives_up(self, ref):
        """Each start of the decision ends with `gave-up`: decide retries once, then it settles
        with the driver question."""
        for _ in range(decide.decidejob.MAX_STARTS):
            view = self.decision(ref)
            if view['state'] == 'settled':
                break
            self.end(view, result={'outcome': 'gave-up', 'summary': 'no answer found'})
            decide.advance(ref)
        view = self.decision(ref)
        self.assertEqual((view['state'], view['outcome']), ('settled', 'gave-up'))
        return view['driver_question']


class Keys(unittest.TestCase):
    """handled_key: the session id, the prompt id and the hash of answers.prompt_key."""

    def test_the_key_has_the_session_the_id_and_a_hash(self):
        key = conductprompt.handled_key(SID, dict(CHOICE, id=5))
        sid, number, digest = key.split(':')
        self.assertEqual((sid, number), (SID, '5'))
        self.assertRegex(digest, '^[0-9a-f]{40}$')
        self.assertEqual(key, conductprompt.handled_key(SID, dict(CHOICE, id=5, deadline=9)))

    def test_a_repeated_identical_prompt_with_a_new_id_has_a_new_key(self):
        first = conductprompt.handled_key(SID, dict(CHOICE, id=5))
        again = conductprompt.handled_key(SID, dict(CHOICE, id=9))
        self.assertNotEqual(first, again)
        self.assertEqual(first.split(':')[2], again.split(':')[2])

    def test_the_same_prompt_id_in_a_resumed_session_has_a_new_key(self):
        """A resumed session counts its seq from 0 again: its prompt is not the old one."""
        first = conductprompt.handled_key(SID, dict(CHOICE, id=5))
        resumed = conductprompt.handled_key('20261210-110000-plan-e2e2', dict(CHOICE, id=5))
        self.assertNotEqual(first, resumed)

    def test_another_text_or_option_has_another_hash(self):
        base = conductprompt.handled_key(SID, dict(CHOICE, id=5))
        for change in ({'question': 'Which cache?'}, {'options': ['SQLite', 'Redis']}):
            with self.subTest(change=change):
                self.assertNotEqual(
                    base, conductprompt.handled_key(SID, dict(CHOICE, id=5, **change)))

    def test_the_kind_of_each_prompt(self):
        review = {'step': 'pick', 'default': {'answer': REVIEW_SAME, 'reason': 'x'}}
        cases = (
            ({'kind': 'text', 'prompt': 'log in', 'login': 'claude'}, 'login'),
            ({'kind': 'choice', 'question': START_STORY_Q, 'options': [STOP_HERE]},
             'supervisor'),
            ({'kind': 'choice', 'question': DESIGN_REVIEW_PICK_Q,
              'options': [REVIEW_EXTERNAL, REVIEW_SAME], 'review': review}, 'default'),
            ({'kind': 'draft', 'question': 'q', 'actions': ['accept']}, 'draft'),
            (CHOICE, 'decision'),
            ({'kind': 'yesno', 'question': 'Go on?'}, 'decision'),
            ({'kind': 'text', 'prompt': 'Enter your answer'}, 'decision'),
        )
        for prompt, kind in cases:
            with self.subTest(kind=kind, prompt=prompt.get('question') or prompt.get('prompt')):
                self.assertEqual(conductprompt.kind_of(prompt), kind)


class QuestionPrompts(PromptCase):
    """A question prompt goes to a decision model (`design-prompt`)."""

    def test_a_trivial_prompt_gives_the_answer_the_log_entry_and_the_line(self):
        w = self.ask()
        out = self.handle()
        self.assertEqual(out['did'], 'decision')
        ref = out['ref']
        [call] = self.launch.calls
        self.assertEqual(call['target'], ref)
        rec = self.decision(ref)
        self.assertEqual((rec['event'], rec['subject']),
                         ('design-prompt', {'session': SID, 'prompt': str(w['id'])}))
        self.assertIn('Which store should the cache use?', Path(rec['job']).read_text())
        self.assertEqual(self.handled(), {conductprompt.handled_key(SID, w): ref})
        self.model_answers(ref, 1, 'the repository already uses SQLite')
        self.sup.proc.stdin.write.assert_called_with(b'1\n')  # the runner got the answer
        self.assertIsNone(self.waiting())
        self.assertEqual(self.catch_up(), [{'did': 'answered', 'key': conductprompt.handled_key(SID, w),
                                            'ref': ref}])
        [entry] = self.flow_entries(trivial=True)
        self.assertEqual((entry['kind'], entry['by'], entry['text'], entry['reason']),
                         ('decision', 'agent', 'Which store should the cache use? → SQLite',
                          'trivial: the repository already uses SQLite'))
        self.assertEqual((entry['decision'], entry['session'], entry['prompt']),
                         (ref, SID, str(w['id'])))
        found = flowwatch.not_asked(common.flow_dir(self.flow))
        self.assertEqual([flowtext.skipped_line(d) for d in found],
                         ['⏩ Which store should the cache use? → SQLite '
                          '(trivial: the repository already uses SQLite)'])
        self.assertEqual(self.catch_up(), [])  # logged once
        self.assertEqual(self.handle(w)['did'], 'answered')  # the old prompt: no second entry
        self.assertEqual(len(self.flow_entries(trivial=True)), 1)
        self.assertEqual(len(self.launch.calls), 1)

    def test_a_critical_prompt_gives_a_queue_question_with_a_recommendation(self):
        w = self.ask()
        ref = self.handle()['ref']
        qid = self.model_asks(ref)
        out = self.handle()
        self.assertEqual(out, {'did': 'asked', 'key': conductprompt.handled_key(SID, w), 'ref': ref,
                               'qid': qid})
        q = next(q for q in flows.flow_questions(self.flow) if q['qid'] == qid)
        self.assertEqual((q['state'], q['session'], q['prompt_id'], q['recommend']['summary']),
                         ('open', SID, w['id'], 'SQLite'))
        self.assertEqual(self.flow_entries(trivial=True), [])
        self.assertEqual(self.handle()['did'], 'asked')  # nothing more is added
        self.assertEqual(len(flows.flow_questions(self.flow)), 1)

    def test_a_second_handle_call_starts_no_second_decision(self):
        w = self.ask()
        first = self.handle()
        for _ in range(3):
            again = self.handle()
            self.assertEqual((again['did'], again['ref']), ('decision', first['ref']))
        self.assertEqual(len(self.launch.calls), 1)
        self.assertEqual(self.decision_refs(), ['d1'])
        self.assertEqual(list(self.handled()), [conductprompt.handled_key(SID, w)])

    def test_a_kill_between_the_start_and_the_record_starts_no_second_decision(self):
        self.ask()
        with mock.patch.object(conductprompt, 'remember', side_effect=Killed):
            with self.assertRaises(Killed):
                self.handle()
        self.assertEqual(self.handled(), {})  # the start is there, the record write is not
        out = self.handle()
        self.assertEqual((out['did'], out['ref']), ('decision', f'{self.flow}.d1'))
        self.assertEqual((len(self.launch.calls), self.decision_refs()), (1, ['d1']))

    def test_a_repeated_identical_prompt_with_a_new_id_gets_its_own_decision(self):
        first = self.ask()
        ref = self.handle()['ref']
        self.model_answers(ref, 1, 'the repository already uses SQLite')
        again = self.ask()  # the runner asks the same text again
        self.assertNotEqual(first['id'], again['id'])
        out = self.handle()
        self.assertNotEqual(out['ref'], ref)
        self.assertEqual(len(self.handled()), 2)


class Hold(PromptCase):
    """While its decision runs, the prompt holds no safety deadline."""

    def setUp(self):
        super().setUp()
        self.clock = common.now()
        patcher = mock.patch.object(prompts, 'now', lambda: self.clock)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_decision_longer_than_the_safety_time_gets_no_fallback_answer(self):
        w = self.ask()
        safety = prompts.SAFETY_FACTOR * timing.load_policy()['runtime']['timeout']
        self.assertAlmostEqual(w['deadline'] - self.clock, safety, delta=1)
        self.handle()
        [extend] = [m for m in self.inbox() if 'extend' in m]
        self.assertEqual(extend, {'extend': None, 'prompt_id': w['id'], 'by': 'autopilot'})
        self.handle()  # once: the message waits in the inbox
        self.assertEqual(len([m for m in self.inbox() if 'extend' in m]), 1)
        self.sup.process_inbox()
        self.assertIsNone(self.waiting()['deadline'])
        note = self.sup_log()[-1]
        self.assertEqual((note['by'], note['text']), ('autopilot', 'more time to answer: '
                                                                   'no auto-answer'))
        self.clock += 2 * safety + decide.decidejob.START_TIMEOUT_S * 2
        self.sup.check_deadline()
        self.sup.process_inbox()
        self.sup.proc.stdin.write.assert_not_called()
        self.assertEqual(self.waiting()['id'], w['id'])
        self.assertFalse([m for m in self.inbox() if 'send' in m])
        self.handle()  # no deadline left: nothing to hold
        self.assertFalse([m for m in self.inbox() if 'extend' in m])

    def sup_log(self):
        return common.read_jsonl(self.sdir / 'decisions.jsonl')

    def test_a_prompt_with_an_answer_on_the_way_is_not_held(self):
        w = self.ask()
        answers.post_answer(self.sdir, w, '1\n', 'SQLite', 'user')
        self.assertFalse(conductprompt.hold(SID, w))
        self.assertFalse([m for m in self.inbox() if 'extend' in m])

    def test_unhold_leaves_a_prompt_that_no_decision_holds(self):
        w = self.ask()
        answers.post_extend(self.sdir, w, None)  # the user: `AP extend --never`
        self.sup.process_inbox()
        self.assertIsNone(self.waiting()['deadline'])
        self.assertFalse(conductprompt.unhold(self.flow, SID, self.record()))
        self.assertFalse([m for m in self.inbox() if 'extend' in m])

    def test_the_extend_command_keeps_its_output(self):
        w = self.ask()
        args = mock.Mock(session=SID, never=True, by='30m', prompt=None)
        with mock.patch.object(answers, 'emit') as emit:
            answers.cmd_extend(args)
        emit.assert_called_once_with({'ok': True, 'auto_answer_in_s': None})
        self.assertEqual([m for m in self.inbox() if 'extend' in m],
                         [{'extend': None, 'prompt_id': w['id']}])


class GaveUp(PromptCase):
    """A decision that gave up: the driver question and its two answers."""

    def gave_up(self):
        w = self.ask()
        ref = self.handle()['ref']
        qid = self.model_gives_up(ref)
        out = self.handle()
        self.assertEqual(out, {'did': 'gave-up', 'key': conductprompt.handled_key(SID, w),
                               'ref': ref, 'qid': qid})
        q = next(q for q in flows.flow_questions(self.flow) if q['qid'] == qid)
        self.assertEqual((q['from'], q['options']), ('driver', decide.OPTIONS))
        return w, ref, qid

    def test_stop_the_story_gives_the_stop_action(self):
        w, ref, qid = self.gave_up()
        questions.answer(qid, choice=1)
        out = self.handle()
        self.assertEqual(out, {'did': 'stop', 'key': conductprompt.handled_key(SID, w), 'ref': ref,
                               'qid': qid, 'reason': 'design decision stopped'})
        self.assertEqual(self.handled(), {conductprompt.handled_key(SID, w): ref})
        self.assertEqual(self.decision_refs(), ['d1'])

    def test_try_again_starts_one_new_decision(self):
        w, ref, qid = self.gave_up()
        starts = len(self.launch.calls)
        questions.answer(qid, choice=2)
        out = self.handle()
        self.assertEqual((out['did'], out['old']), ('retry', ref))
        self.assertEqual(self.decision_refs(), ['d1', 'd2'])
        self.assertEqual(self.handled(), {conductprompt.handled_key(SID, w): out['ref']})
        self.assertEqual(len(self.launch.calls), starts + 1)
        self.assertEqual(self.decision(ref)['outcome'], 'gave-up')  # the old one stays
        for _ in range(2):
            again = self.handle()
            self.assertEqual((again['did'], again['ref']), ('decision', out['ref']))
        self.assertEqual(self.decision_refs(), ['d1', 'd2'])
        [note] = self.flow_entries(text=f"decision {out['ref']} replaces decision {ref}")
        self.assertIn(qid, note['reason'])

    def test_a_kill_after_the_new_start_starts_no_third_decision(self):
        w, ref, qid = self.gave_up()
        questions.answer(qid, choice=2)
        with mock.patch.object(conductprompt, 'remember', side_effect=Killed):
            with self.assertRaises(Killed):
                self.handle()
        self.assertEqual(self.handled(), {conductprompt.handled_key(SID, w): ref})
        out = self.handle()  # the restart reads the old ref and finds the new decision
        self.assertEqual((out['did'], out['ref']), ('retry', f'{self.flow}.d2'))
        self.assertEqual(self.decision_refs(), ['d1', 'd2'])
        self.assertEqual(self.handle()['did'], 'decision')
        self.assertEqual(self.decision_refs(), ['d1', 'd2'])

    def test_a_kill_before_the_answer_waits_again(self):
        _, ref, qid = self.gave_up()
        out = self.handle()  # a restart before the answer: the same wait, nothing new
        self.assertEqual((out['did'], out['qid']), ('gave-up', qid))
        self.assertEqual(self.decision_refs(), ['d1'])

    def test_a_cancelled_driver_question_gives_the_stop_action(self):
        _, _, qid = self.gave_up()
        questions.cancel(self.flow, 'the user cancelled it', qid=qid)
        self.assertEqual(self.handle()['did'], 'stop')

    def test_a_closed_prompt_cancels_its_open_driver_question(self):
        w, ref, qid = self.gave_up()
        answers.post_answer(self.sdir, w, '2\n', 'Files', 'user')
        self.sup.process_inbox()
        self.assertIsNone(self.waiting())
        self.assertEqual(self.catch_up(), [{'did': 'cancelled', 'key':
                                            conductprompt.handled_key(SID, w), 'ref': ref,
                                            'qid': qid}])
        q = next(q for q in flows.flow_questions(self.flow) if q['qid'] == qid)
        self.assertEqual(q['state'], 'cancelled')
        self.assertEqual(self.catch_up(), [])


class Drafts(PromptCase):
    """The design draft: a queue question with the `design` time and no model."""

    DRAFT = '# Epic\n\nThe draft of the epic.\n'

    def draft_prompt(self, problems=True):
        (self.sdir / 'draft.md').write_text(self.DRAFT, encoding='utf-8')
        (self.sdir / 'draft-edited.md').write_text(self.DRAFT, encoding='utf-8')
        if problems:
            (self.sdir / 'draft-problems.md').write_text('- no Goal section\n', encoding='utf-8')
        return {'kind': 'draft', 'question': 'Accept this design?',
                'actions': ['accept', 'revise', 'edited', 'reject'],
                'draft_file': str(self.sdir / 'draft.md'),
                'edited_file': str(self.sdir / 'draft-edited.md'),
                'problems_file': str(self.sdir / 'draft-problems.md') if problems else None}

    def test_the_draft_question_has_the_design_time_and_the_problems_file(self):
        w = self.ask(self.draft_prompt())
        out = self.handle()
        self.assertEqual(out['did'], 'draft')
        [q] = flows.flow_questions(self.flow)
        self.assertEqual(out['qid'], q['qid'])
        self.assertEqual((q['kind'], q['decision'], q['timeout'], q['from']),
                         ('draft', 'design', timing.load_policy()['design']['timeout'], 'driver'))
        self.assertEqual(q['timeout'], 3600)
        self.assertEqual((q['session'], q['prompt_id'], q['recommend']['action']),
                         (SID, w['id'], 'accept'))
        self.assertEqual(Path(q['details_file']), (self.sdir / 'draft-problems.md').resolve())
        self.assertIn('format problems', q['reason'])
        self.assertEqual(self.handled(), {conductprompt.handled_key(SID, w): q['qid']})
        self.assertEqual(self.launch.calls, [])  # no model

    def test_a_draft_with_a_question_is_not_added_again(self):
        self.ask(self.draft_prompt(problems=False))
        first = self.handle()
        self.assertEqual(self.handle(), {'did': 'handled', 'key': first['key'],
                                         'value': first['qid']})
        common.write_json(conductrec.path(self.flow), dict(self.record(), handled={}))
        again = self.handle()  # a kill before the record write: the same question
        self.assertEqual((again['did'], again['qid']), ('draft', first['qid']))
        self.assertEqual(len(flows.flow_questions(self.flow)), 1)


class Defaults(PromptCase):
    """The review pick and the findings question take the Story 3 default at once."""

    def setUp(self):
        super().setUp()
        self.sup.state['epic_file'] = 'docs/designs/20261210-epic.md'

    def check_default(self, prompt):
        w = self.ask(prompt)
        default = w['review']['default']
        out = self.handle()
        self.assertEqual((out['did'], out['answer']), ('default', default['answer']))
        [message] = self.inbox()
        self.assertEqual((message['summary'], message['by'], message['prompt_id']),
                         (default['answer'], 'autopilot', w['id']))
        self.assertEqual(message['reason'], f"took the default: {default['reason']}")
        self.assertEqual(self.handled(), {conductprompt.handled_key(SID, w): 'default'})
        [entry] = self.flow_entries(session=SID, prompt=w['id'])
        self.assertEqual((entry['by'], entry['kind']), ('autopilot', 'decision'))
        self.assertTrue(entry['text'].endswith(f"→ {default['answer']}"))
        self.assertEqual(self.handle()['did'], 'handled')
        self.assertEqual(len(self.inbox()), 1)
        self.sup.process_inbox()
        self.sup.proc.stdin.write.assert_called()
        self.assertIsNone(self.waiting())
        self.assertEqual(self.launch.calls, [])  # no model
        return default

    def test_the_review_pick_takes_the_default(self):
        default = self.check_default({
            'kind': 'choice', 'question': DESIGN_REVIEW_PICK_Q,
            'options': [REVIEW_EXTERNAL, REVIEW_SAME, REVIEW_SKIP], 'free_text': False})
        self.assertIn(default['answer'], (REVIEW_EXTERNAL, REVIEW_SAME))

    def test_the_findings_question_takes_the_default(self):
        self.sup.state['review_findings'] = [
            {'n': 1, 'severity': 'MAJOR', 'text': 'a story has no Done when'},
            {'n': 2, 'severity': 'MINOR', 'text': 'a long title'}]
        default = self.check_default({
            'kind': 'question', 'question': REVIEW_APPLY_Q,
            'options': [REVIEW_ALL, REVIEW_NONE], 'free_text': True})
        self.assertEqual(default['answer'], '1')

    def test_a_kill_after_the_post_logs_and_records_it_once(self):
        w = self.ask({'kind': 'choice', 'question': DESIGN_REVIEW_PICK_Q,
                      'options': [REVIEW_EXTERNAL, REVIEW_SAME], 'free_text': False})
        with mock.patch.object(conductprompt, 'remember', side_effect=Killed):
            with self.assertRaises(Killed):
                self.handle()
        out = self.handle()  # the answer waits in the inbox: no second post
        self.assertEqual(out['did'], 'default')
        self.assertEqual(len(self.inbox()), 1)
        self.assertEqual(len(self.flow_entries(session=SID, prompt=w['id'])), 1)


class NothingToDo(PromptCase):
    """The prompts that the conductor leaves alone, and a quiet flow."""

    def assert_nothing(self):
        self.assertEqual((self.launch.calls, flows.flow_questions(self.flow), self.inbox()),
                         ([], [], []))
        self.assertEqual(self.handled(), {})

    def test_the_start_story_prompt_and_a_login_prompt(self):
        for prompt, did in (({'kind': 'choice', 'question': START_STORY_Q,
                              'options': ['Start', STOP_HERE]}, 'supervisor'),
                            ({'kind': 'text', 'prompt': 'log in', 'login': 'claude'}, 'login')):
            with self.subTest(did=did):
                self.assertEqual(self.handle(dict(prompt, id=7))['did'], did)
        self.assert_nothing()

    def test_a_quiet_flow_gets_no_model_no_question_and_no_answer(self):
        self.ask()
        for state in flows.QUIET_STATES:
            with self.subTest(state=state):
                self.edit_flow_json(self.flow, state=state)
                for prompt in (CHOICE, {'kind': 'draft', 'question': 'q',
                                        'actions': ['accept'], 'draft_file': None}):
                    self.assertEqual(self.handle(dict(prompt, id=3))['did'], 'quiet')
                self.assertEqual(self.catch_up(), [])
        self.assert_nothing()


class SkippedLines(unittest.TestCase):
    """The `⏩` line of `flow next`: `decide = 0` as before, and a trivial conductor answer."""

    def test_the_two_kinds_of_line(self):
        self.assertEqual(flowtext.skipped_line({'text': 'Implement Story 2 → implement here',
                                                'reason': timing.NOT_ASKED}),
                         '⏩ Implement Story 2 → implement here (decide = 0)')
        self.assertEqual(flowtext.skipped_line({'text': 'Pick? → A', 'reason': 'trivial: why'}),
                         '⏩ Pick? → A (trivial: why)')

    def test_not_asked_reads_both_in_the_order_of_the_log(self):
        folder = Path(self.tmp())
        entries = [
            {'kind': 'decision', 'by': 'auto', 'reason': timing.NOT_ASKED, 'text': 'one'},
            {'kind': 'decision', 'by': 'agent', 'reason': 'trivial: x', 'text': 'two',
             'trivial': True},
            {'kind': 'decision', 'by': 'agent', 'reason': 'trivial: y', 'text': 'no flag'},
            {'kind': 'answer', 'by': 'auto', 'reason': timing.NOT_ASKED, 'text': 'q',
             'qid': 'f.q1'},
            {'kind': 'decision', 'by': 'agent', 'reason': 'trivial: z', 'text': 'q2',
             'trivial': True, 'qid': 'f.q2'},
        ]
        for entry in entries:
            common.append_jsonl(folder / 'decisions.jsonl', entry)
        self.assertEqual([d['text'] for d in flowwatch.not_asked(folder)], ['one', 'two'])

    def tmp(self):
        path = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, path, ignore_errors=True)
        return path


if __name__ == '__main__':
    unittest.main()
