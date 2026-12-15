"""conductprompt: the prompts of the design session that the conductor runs (Story 4).

Unit tests with no process. The design session is a `Supervisor` object over a session folder of
the flow, with a fake runner (`FakeProc`): the test makes its prompts with `handle_prompt` and
delivers the inbox with `process_inbox`. The decision model is the fake launch of
test_autopilot_decision (`FakeLaunch` writes the decide session by hand, the test writes its end
and its result.json), with a fake `claude` on the program lookup.
"""
from pathlib import Path
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)
from autopilot_driver import (  # noqa: E402
    common, conductprompt, conductrec, decide, flows, questions, supervisor, timing)
from autopilot_driver.patterns import (  # noqa: E402
    REVIEW_ALL, REVIEW_APPLY_Q, REVIEW_EXTERNAL, REVIEW_PICK_Q, REVIEW_SAME)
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

    META = {'mode': 'design'}     # the session.json keys of the kind of the session
    KIND = conductprompt.DESIGN   # the kind that handle and catch_up pass

    def setUp(self):
        super().setUp()
        default_policy(self)  # the asserted times are the built-in ones
        self.flow = flows.start_flow('complex', 'add a design step', str(self.repo))['flow']
        self.sdir = self.state / 'sessions' / SID
        (self.sdir / 'inbox').mkdir(parents=True)
        common.write_json(self.sdir / 'session.json', {
            'kind': 'plan', **self.META, 'target': 'add a design step',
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
        return conductprompt.handle(self.flow, SID, waiting or self.waiting(), self.record(),
                                    self.KIND)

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

    def test_the_kind_of_each_plan_prompt(self):
        pick = {'kind': 'choice', 'question': REVIEW_PICK_Q,
                'options': [REVIEW_EXTERNAL, REVIEW_SAME],
                'review': {'step': 'pick', 'default': {'answer': REVIEW_SAME, 'reason': 'x'}}}
        cases = (
            ({'kind': 'text', 'prompt': 'log in', 'login': 'claude'}, 'login'),
            ({'kind': 'yesno', 'question': 'Continue with plan implementation?'}, 'supervisor'),
            (pick, 'review'),
            ({'kind': 'question', 'question': REVIEW_APPLY_Q, 'options': [REVIEW_ALL],
              'review': {'step': 'apply'}}, 'review'),  # no default: still the rules first
            ({'kind': 'draft', 'question': 'q', 'actions': ['accept']}, 'draft'),
            (CHOICE, 'decision'),
        )
        for prompt, kind in cases:
            with self.subTest(kind=kind, prompt=prompt.get('question') or prompt.get('prompt')):
                self.assertEqual(conductprompt.kind_of(prompt, conductprompt.PLAN), kind)
        self.assertEqual(conductprompt.kind_of(pick), 'default')  # the design kind
        self.assertEqual(conductprompt.event_of(pick, conductprompt.PLAN), 'review-choice')
        self.assertEqual(conductprompt.event_of(CHOICE, conductprompt.PLAN), 'plan-prompt')
        self.assertEqual(conductprompt.event_of(pick), 'design-prompt')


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


class Drafts(PromptCase):
    """The design draft: decide whether to answer it or use the queue."""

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


if __name__ == '__main__':
    unittest.main()
