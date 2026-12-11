"""conductsimple: the passes of the conductor over a SIMPLE flow (Story 15), the stage `plan`.
The stages `explain` and `decide` are in test_autopilot_simple_decide, and the change requests of
the user are in test_autopilot_simple_changes.

The classes start no process. They call `Conductor.step` in this process over a SIMPLE flow.
`plancmd.start_plan` is a fake that writes the session folder by hand, as the supervisor does. A
plan session is a `Supervisor` object with a fake runner (`FakeProc`), so a test makes its prompts.
The decision model is the fake launch of test_autopilot_decision. `wake.deliver` refuses each call.
The real conductor process is in test_autopilot_conductor_simple_proc (INTEGRATION of
scripts/run_tests.py).
"""
import contextlib
import io
import os
from pathlib import Path
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)
from autopilot_driver import (  # noqa: E402
    common, conductor, conductprompt, conductrec, conductsimple, conductstory, flowcmd, flows,
    flowtext, flowwatch, plancmd, questions, sessions, simpleexplain, simplestory, supervisor,
    timing, wake)
from autopilot_driver.patterns import (  # noqa: E402
    REVIEW_EXTERNAL, REVIEW_PICK_Q, REVIEW_SAME, REVIEW_SKIP)
import test_autopilot_conductor_prompt as prompt_tests  # noqa: E402  (no test runs twice)
from test_autopilot_conductor_prompt import CHOICE, FakeProc, Killed, SID  # noqa: E402
from test_autopilot_questions import default_policy  # noqa: E402

TASK = 'add caching'  # the task of the flow that DecideCase makes
SID2 = '20261210-110000-plan-e2e2'
PLAN_REL = 'docs/plans/20261210-cache.md'
PLAN_TEXT = ('# Plan: Add the cache\n\n## Overview\nThe reader gets a cache. It is fast. More text.'
             '\n\n### Task 1: one\n\n- [ ] add the cache\n- [ ] write tests\n')
GOAL = 'The reader gets a cache. It is fast.'
NO_TASKS = '# Notes\n\nno tasks here\n'


def refuse(name):
    def call(*args, **kwargs):
        raise AssertionError(f'{name} must not run')
    return call


class SimpleCase(prompt_tests.PromptCase):
    """A SIMPLE flow with no session yet, and a conductor object of this process."""

    META, KIND = {'executor': 'claude'}, conductprompt.PLAN

    def setUp(self):
        # the flow of DecideCase is a simple one: no complex flow and no design session
        super(prompt_tests.PromptCase, self).setUp()
        default_policy(self)
        self.ids, self.plans, self.blocks = [SID, SID2], [], []
        for target, name, value in (
                (plancmd, 'start_plan', self.fake_plan),
                (flowcmd, 'stop_session', self.fake_stop),
                (wake, 'deliver', refuse('wake.deliver'))):  # no line for the owner chat
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        # no process starts here. This is for a start that a fake misses: never a real user job
        env = mock.patch.dict(os.environ, {'AUTOPILOT_LAUNCH_METHOD': 'popen'})
        env.start()
        self.addCleanup(env.stop)
        conductrec.update(self.flow, pid=os.getpid(), token=common.own_token(), state='running')
        self.new_conductor()

    def new_conductor(self):
        self.conductor = conductor.Conductor(self.flow, 'test')
        self.addCleanup(self.conductor.leases.close)

    # the fakes ----------------------------------------------------------------------------------

    def fake_plan(self, flow, sid, cli_args=(), max_restarts=2, report=False, desc=None,
                  no_context=False, block=''):
        """`plancmd.start_plan` with no story: a plan session of the flow with no `step`."""
        self.assertEqual((flow, sid, report), (self.flow, None, False))
        self.plans.append({'desc': desc, 'cli_args': list(cli_args), 'cwd': Path.cwd().resolve()})
        self.blocks.append(block)  # the change requests of the user
        return self.plan_session(self.ids.pop(0), target=desc)

    def plan_session(self, name, **meta):
        """The folder of a plan session and its `Supervisor` object (self.sup, self.sdir)."""
        self.sdir = self.state / 'sessions' / name
        (self.sdir / 'inbox').mkdir(parents=True)
        common.write_json(self.sdir / 'session.json', {
            'kind': 'plan', **self.META, 'repo': str(self.repo), 'argv': ['ralphex'],
            'flow': self.flow, 'queue_prompts': True, 'policy': timing.load_policy(),
            'created': common.now(), **meta})
        self.sup = supervisor.Supervisor(self.sdir)
        self.addCleanup(self.sup.log.close)
        self.sup.proc = FakeProc()
        self.sup.state['plan_file'] = PLAN_REL  # the reviewer pick reads it
        self.sup.save()
        return name

    @staticmethod
    def fake_stop(sdir, after_task=False, by='user', reason=None):
        st = common.read_json(Path(sdir) / 'state.json', {}) or {}
        common.write_json(Path(sdir) / 'state.json', dict(st, status='stopped'))
        return {'session': Path(sdir).name, 'stopped': True}

    # helpers ------------------------------------------------------------------------------------

    def step(self):
        with contextlib.redirect_stdout(io.StringIO()):
            return self.conductor.step()

    def story(self):
        return conductrec.story(self.record(), simplestory.SIMPLE_ID)

    def write_plan(self, text=PLAN_TEXT, path=None):
        path = path or self.repo / PLAN_REL
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
        return path

    def end_session(self, status='done', sdir=None, **fields):
        sdir = sdir or self.sdir
        st = common.read_json(sdir / 'state.json')
        common.write_json(sdir / 'state.json', dict(st, status=status, waiting=None, **fields))

    def finish(self, text=PLAN_TEXT, plan_file=PLAN_REL):
        """The plan session writes its plan file and ends done."""
        self.write_plan(text)
        self.end_session(plan_file=plan_file)

    def given(self, text=PLAN_TEXT, path=None):
        """The flow started with a plan file: `flow start --plan <file>`."""
        path = self.write_plan(text, path)
        self.edit_flow_json(self.flow, plan=str(path.resolve()))
        return path

    def asks(self):
        return [q for q in flows.flow_questions(self.flow) if q.get('from') == conductrec.LABEL
                and q.get('decision') == conductstory.ASK_KEY]

    def answer(self, q, option):
        questions.answer(q['qid'], choice=q['options'].index(option) + 1)

    def notes(self):
        return [e['text'] for e in self.flow_entries(kind='note', by='autopilot')]

    def claim(self):
        return (flows.load_flow(self.flow).get('workers') or {}).get(conductrec.LABEL) or {}

    def lease(self, name=SID):
        return common.read_json(self.state / 'sessions' / name / 'worker.json', {}) or {}

    def kill_on(self, field):
        """update_story raises Killed once, when it writes field."""
        real, killed = conductrec.update_story, []

        def update(flow, sid, **fields):
            if field in fields and not killed:
                killed.append(field)
                raise Killed(field)
            return real(flow, sid, **fields)
        patcher = mock.patch.object(conductrec, 'update_story', update)
        patcher.start()
        self.addCleanup(patcher.stop)


class FromTask(SimpleCase):
    """A flow with a task: one plan session, its plan check, then the next stage."""

    def test_the_first_pass_starts_the_plan_session_of_the_task(self):
        self.edit_flow_json(self.flow, cli_args=['--codex'])
        self.assertIsNone(self.step())
        self.assertEqual(self.plans, [{'desc': TASK, 'cli_args': ['--codex'],
                                       'cwd': self.repo.resolve()}])
        story = self.story()
        self.assertEqual((story['stage'], story['plan_session'], story['ask']),
                         ('plan', SID, None))
        self.assertEqual(flows.load_flow(self.flow)['steps'], {})  # the story is virtual
        claim = self.claim()
        self.assertEqual((claim['stage'], claim['step'], claim['state']),
                         ('plan', None, 'active'))
        self.assertEqual((self.lease()['worker'], self.lease()['pid']), ('driver', os.getpid()))
        self.assertIn(f'the conductor started the plan session {SID} of the flow', self.notes())
        self.assertIsNone(self.step())  # the planner works: nothing changes
        self.assertEqual((len(self.plans), self.story()), (1, story))
        self.assertEqual(self.record()['state'], 'waiting')

    def test_a_usable_plan_goes_to_the_stage_explain(self):
        self.step()
        self.finish()
        self.assertIsNone(self.step())
        story = self.story()
        self.assertEqual((story['stage'], story['plan_file'], story['title'], story['goal']),
                         ('explain', PLAN_REL, 'Add the cache', GOAL))
        self.assertEqual(self.claim()['stage'], 'explain')
        self.assertIsNone(self.lease()['pid'])  # the session ended: no watch lease
        [entry] = self.flow_entries(
            kind='note', text=f'the plan session {SID} wrote the plan {PLAN_REL}')
        self.assertTrue(entry['reason'].startswith('plan check: '), entry['reason'])
        self.assertEqual((len(self.plans), self.asks()), (1, []))

    def test_decide_0_gives_no_stage_explain(self):
        self.step()
        self.finish()
        with mock.patch.dict(os.environ, {'AUTOPILOT_TIMEOUTS': 'decide=0'}):
            self.step()
        self.assertEqual(self.story()['stage'], 'decide')
        self.assertEqual(self.claim()['stage'], 'decide')
        self.assertFalse(simpleexplain.explain_path(self.flow, 1).exists())

    def test_a_quiet_flow_starts_nothing(self):
        with mock.patch.object(conductsimple.decide, 'flow_quiet', return_value=True):
            self.assertIsNone(self.step())  # `flow stop` came after the read of the pass
        self.edit_flow_json(self.flow, state='stopping')
        self.assertEqual(self.step()['conductor'], 'quiet')
        self.assertEqual(self.plans, [])

    def test_a_flow_that_a_publish_by_hand_ended_gets_its_question_cancelled(self):
        self.step()
        q = questions.add(self.flow, conductrec.LABEL, 'Publish again?', 'a refused publish',
                          'recovery', options=['Stop the flow', 'Try again'], recommend=1)
        self.edit_flow_json(self.flow, state='done')
        self.assertEqual(self.step()['conductor'], 'quiet')
        self.assertEqual([x['state'] for x in flows.flow_questions(self.flow)
                          if x['qid'] == q['qid']], ['cancelled'])
        self.assertEqual(self.record()['state'], 'done')

    def test_a_published_flow_gets_its_end_only(self):
        self.edit_flow_json(self.flow, publish={'pr': 'https://example.invalid/pr/1'})
        self.assertEqual(self.step()['conductor'], 'done')
        self.assertEqual((flows.load_flow(self.flow)['state'], self.record()['state']),
                         ('done', 'done'))
        self.assertEqual((self.plans, flows.flow_questions(self.flow)), ([], []))

    def test_other_sessions_of_the_flow_are_not_the_plan_session(self):
        self.plan_session('20261210-090000-plan-aaaa', mode='review')  # `AP plan-review`
        self.plan_session('20261210-090100-plan-bbbb', step='1')
        self.plan_session('20261210-090200-run-cccc', kind='run')
        self.plan_session('20261210-090300-plan-dddd', flow='flow-20261210-000000-abcd')
        self.step()
        self.assertEqual((len(self.plans), self.story()['plan_session']), (1, SID))


class GivenPlan(SimpleCase):
    """`flow start --plan <file>`: the plan check only, with no plan session."""

    def test_a_usable_file_is_the_plan_with_no_session(self):
        self.given()
        self.assertIsNone(self.step())
        story = self.story()
        self.assertEqual((story['stage'], story['plan_file'], story['title'], story['goal']),
                         ('explain', PLAN_REL, 'Add the cache', GOAL))
        self.assertEqual((self.plans, self.asks(), story['plan_session']), ([], [], None))
        self.assertIn(f'the flow started with the plan {PLAN_REL}: no plan session',
                      self.notes())

    def test_a_file_outside_the_repository_keeps_its_path(self):
        path = self.given(path=Path(self.tmp.name) / 'elsewhere' / 'cache.md')
        self.step()
        story = self.story()
        self.assertEqual((story['stage'], story['plan_file']), ('explain', str(path.resolve())))

    def test_an_unusable_file_asks_once_and_plan_again_plans_from_the_task(self):
        path = self.given(NO_TASKS)
        self.assertEqual(simplestory.plan_path(flows.load_flow(self.flow)).resolve(), path.resolve())  # macOS: /var is /private/var
        self.assertIsNone(self.step())
        self.step()
        [q] = self.asks()
        self.assertEqual(q['question'],
                         f'The runner cannot use the plan file that flow {self.flow} started '
                         'with. Stop the flow, or plan again?')
        self.assertEqual((q['options'], q['recommend']['choice']),
                         (['Stop the flow', 'Plan again'], 1))
        self.assertIn('from the task of the flow', q['reason'])
        self.assertEqual((self.plans, self.story()['stage']), ([], 'plan'))
        self.answer(q, 'Plan again')
        self.step()
        story = self.story()
        self.assertEqual((story['ask'], story['superseded'], story['stage']),
                         (None, [str(path.resolve())], 'plan'))
        info = flows.load_flow(self.flow)
        self.assertIsNone(simplestory.given_plan(info))
        self.assertIsNone(simplestory.plan_path(info))  # the replaced file is not the plan
        self.step()
        self.assertEqual([p['desc'] for p in self.plans], [TASK])
        self.finish()
        self.step()
        self.assertEqual((self.story()['stage'], self.story()['plan_file']),
                         ('explain', PLAN_REL))
        self.assertEqual(len(self.asks()), 1)

    def test_a_file_that_is_gone_asks(self):
        self.given().unlink()
        self.step()
        [q] = self.asks()
        self.assertIn('cannot use the plan file', q['question'])
        [entry] = self.flow_entries(kind='note', text='the plan of the flow fails plan check')
        self.assertEqual(entry['reason'], 'plan check: no plan file')

    def test_a_kill_before_the_record_write_checks_the_file_again(self):
        self.given()
        self.kill_on('plan_file')
        with self.assertRaises(Killed):
            self.step()
        self.new_conductor()
        self.step()
        self.assertEqual((self.story()['stage'], self.plans), ('explain', []))


class Questions(SimpleCase):
    """The driver questions of the plan stage, and the answers."""

    def test_a_failed_start_asks_and_try_again_starts(self):
        def die(*args, **kwargs):
            common.die('the runner is too old')
        with mock.patch.object(plancmd, 'start_plan', die):
            self.assertIsNone(self.step())
            self.step()  # the question waits: no crash loop
        [q] = self.asks()
        self.assertEqual(q['question'],
                         f'The conductor could not start the plan session of flow {self.flow}. '
                         'Stop the flow, or try again?')
        self.assertEqual(q['options'], ['Stop the flow', 'Try again'])
        [entry] = self.flow_entries(
            kind='note', text='the conductor could not start the plan session of the flow')
        self.assertEqual(entry['reason'], 'the runner is too old')
        self.answer(q, 'Try again')
        self.step()
        self.assertEqual((self.story()['ask'], self.plans), (None, []))
        self.step()
        self.assertEqual((len(self.plans), self.story()['plan_session']), (1, SID))

    def test_stop_the_flow_runs_the_stop_path(self):
        self.step()
        self.end_session('failed')
        self.step()
        [q] = self.asks()
        self.answer(q, 'Stop the flow')
        out = self.step()
        self.assertEqual(out['conductor'], 'stopped')
        rec = self.record()
        self.assertEqual(rec['state'], 'stopped')
        self.assertIn(q['qid'], rec['stop_reason'])
        self.assertIn(flows.load_flow(self.flow)['state'], flows.STOP_STATES)
        self.assertEqual(len(self.plans), 1)

    def test_a_plan_that_fails_the_check_asks_and_plan_again_supersedes_the_session(self):
        self.step()
        self.finish(NO_TASKS)
        self.assertIsNone(self.step())
        self.step()
        [q] = self.asks()
        self.assertEqual(q['question'],
                         f'The plan session {SID} of flow {self.flow} ended with no plan that the '
                         'runner can use. Stop the flow, or plan again?')
        self.answer(q, 'Plan again')
        self.step()
        story = self.story()
        self.assertEqual((story['plan_session'], story['superseded'], story['plan_file']),
                         (None, [SID], None))
        self.step()
        self.assertEqual((len(self.plans), self.story()['plan_session']), (2, SID2))

    def test_a_plan_file_outside_the_repository_is_not_taken_from_a_session(self):
        self.step()
        outside = self.write_plan(path=Path(self.tmp.name) / 'outside.md')
        self.end_session(plan_file=str(outside))
        self.step()
        [q] = self.asks()
        self.assertIn(f'The plan session {SID}', q['question'])
        self.assertEqual(self.story()['stage'], 'plan')

    def test_a_lost_session_asks_and_a_resume_of_the_user_wins(self):
        self.step()
        self.end_session('stopped')
        self.step()
        [q] = self.asks()
        self.assertIn(f'the plan session {SID} of the flow is stopped', self.notes())
        self.plan_session(SID2, restore_from=SID)  # `AP resume`, and no answer
        self.step()
        self.assertEqual(self.story()['ask'], None)
        [q] = [x for x in flows.flow_questions(self.flow) if x['qid'] == q['qid']]
        self.assertEqual(q['state'], 'cancelled')
        self.step()
        self.assertEqual((self.story()['plan_session'], self.lease(SID2)['worker']),
                         (SID2, 'driver'))
        self.assertEqual(len(self.plans), 1)

    def test_a_long_usage_limit_gives_a_note_and_no_question(self):
        self.step()
        self.end_session('failed', limit={'handled_by': 'agent', 'resets': '18:00'})
        self.step()
        self.step()
        self.assertEqual(self.asks(), [])
        self.assertEqual(self.notes().count(
            f'the plan session {SID} of the flow waits for a long usage limit'), 1)

    def test_each_question_text_names_the_flow_and_never_the_story(self):
        whys = (set(conductstory.ASKS) - {'worktree'}) | set(conductsimple.ASKS)
        self.assertEqual(set(simplestory.ASK_TEXTS), whys)
        for why in sorted(whys):
            with self.subTest(why=why):
                text = conductstory.ask_text(why, self.flow, simplestory.SIMPLE_ID, SID)
                self.assertEqual(text, simplestory.ask_text(why, self.flow, SID))
                self.assertIn(f'flow {self.flow}', text)
                self.assertNotIn('story', text)
                self.assertNotIn('None', text)
                self.assertTrue(text.endswith('?'))
        self.assertIn('of story 2 of flow', conductstory.ask_text('plan', self.flow, '2', SID))

    def test_no_log_line_and_no_question_names_the_virtual_story(self):
        self.step()
        self.end_session('failed')
        self.step()
        [q] = self.asks()
        self.answer(q, 'Plan again')
        self.step()
        self.step()
        self.finish(NO_TASKS)
        self.step()
        texts = [str(e) for e in self.flow_entries()]
        texts += [f"{q['question']} {q['reason']}" for q in flows.flow_questions(self.flow)]
        self.assertGreater(len(texts), 6)
        for text in texts:
            self.assertNotIn('story simple', text)


class Prompts(SimpleCase):
    """Each prompt of the plan session goes to conductprompt with the kind PLAN."""

    PICK = {'kind': 'choice', 'question': REVIEW_PICK_Q,
            'options': [REVIEW_EXTERNAL, REVIEW_SAME, REVIEW_SKIP], 'free_text': False}

    def setUp(self):
        super().setUp()
        self.step()  # the plan session

    def test_a_rule_of_the_user_answers_the_review_pick(self):
        common.log_decision(common.flow_dir(self.flow), kind='decision', by='user',
                            text='rule: skip-plan-review')
        self.ask(self.PICK)
        self.assertIsNone(self.step())
        [message] = self.inbox()
        self.assertEqual((message['summary'], message['by']), (REVIEW_SKIP, 'autopilot'))
        self.assertEqual((self.launch.calls, self.asks()), ([], []))  # no model, no question

    def test_with_no_rule_a_review_choice_decision_picks(self):
        w = self.ask(self.PICK)
        self.step()
        self.step()
        [ref] = self.handled().values()
        rec = self.decision(ref)
        self.assertEqual((rec['event'], rec['subject']),
                         ('review-choice', {'session': SID, 'prompt': str(w['id'])}))
        self.assertEqual(len(self.launch.calls), 1)

    def test_an_answered_planner_prompt_gives_the_skipped_line(self):
        self.ask()
        self.step()
        [ref] = self.handled().values()
        self.assertEqual(self.decision(ref)['event'], 'plan-prompt')
        self.assertEqual(Path(self.launch.calls[0]['cwd']), self.repo.resolve())
        self.model_answers(ref, 1, 'the repository already uses SQLite')
        self.step()
        self.step()
        found = flowwatch.not_asked(common.flow_dir(self.flow))
        self.assertEqual([flowtext.skipped_line(d) for d in found],
                         ['⏩ Which store should the cache use? → SQLite '
                          '(trivial: the repository already uses SQLite)'])
        self.assertEqual(flows.flow_questions(self.flow), [])

    def test_a_critical_prompt_gives_one_queue_question(self):
        self.ask()
        self.step()
        [ref] = self.handled().values()
        qid = self.model_asks(ref)
        self.step()
        self.step()
        [q] = flows.flow_questions(self.flow)
        self.assertEqual((q['qid'], q['state'], q['recommend']['summary']),
                         (qid, 'open', 'SQLite'))
        self.assertEqual(self.story()['ask'], None)

    def test_a_decision_that_gave_up_gives_the_driver_question_and_stop_stops(self):
        self.ask()
        self.step()
        [ref] = self.handled().values()
        qid = self.model_gives_up(ref)
        self.assertIsNone(self.step())
        [q] = flows.flow_questions(self.flow)
        self.assertEqual((q['qid'], q['from']), (qid, 'driver'))
        self.assertNotIn('story simple', q['question'])
        questions.answer(qid, choice=1)
        out = self.step()
        self.assertEqual((out['conductor'], out['reason']),
                         ('stopped', conductprompt.PLAN.stop_reason))

    def test_the_draft_gets_the_queue_question_once(self):
        self.DRAFT = prompt_tests.Drafts.DRAFT
        w = self.ask(prompt_tests.Drafts.draft_prompt(self, problems=False))
        self.step()
        self.step()
        [q] = flows.flow_questions(self.flow)
        self.assertEqual((q['question'], q['decision'], q['session'], q['prompt_id']),
                         ('Accept the plan draft?', 'draft', SID, w['id']))
        self.assertEqual(self.launch.calls, [])

    def test_a_stopping_flow_gives_a_held_prompt_its_deadline_again(self):
        self.ask(CHOICE)
        self.step()  # the decision holds the prompt
        self.sup.process_inbox()
        self.assertIsNone(self.waiting()['deadline'])
        self.edit_flow_json(self.flow, state='stopping')
        self.assertEqual(self.step()['conductor'], 'quiet')
        self.assertEqual([m['extend'] for m in self.inbox() if 'extend' in m],
                         [conductprompt.UNHOLD_S])


class Restarts(SimpleCase):
    """A kill between a start and the record write starts no second plan session."""

    def test_a_kill_after_the_start_follows_the_same_session(self):
        self.kill_on('plan_session')
        with self.assertRaises(Killed):
            self.step()
        self.assertEqual((len(self.plans), self.story()['plan_session']), (1, None))
        self.new_conductor()
        self.step()
        self.step()
        self.assertEqual((len(self.plans), self.story()['plan_session']), (1, SID))
        self.assertIn(f'the conductor follows the plan session {SID} of the flow', self.notes())

    def test_a_session_that_no_supervisor_registered_gets_its_supervisor(self):
        self.kill_on('plan_session')
        with self.assertRaises(Killed):
            self.step()
        common.write_json(self.sdir / 'state.json', {'status': 'starting', 'seq': 0,
                                                     'events': []})
        launched = mock.Mock(return_value={'session': SID})
        with mock.patch.object(sessions, 'launch_reserved', launched):
            self.step()
        self.assertEqual(launched.call_args[0][:3], (SID, 'plan', TASK))
        self.assertEqual((len(self.plans), self.story()['plan_session']), (1, SID))

    def test_a_kill_after_the_plan_check_checks_again(self):
        self.step()
        self.finish()
        self.kill_on('plan_file')
        with self.assertRaises(Killed):
            self.step()
        self.assertEqual(self.story()['stage'], 'plan')
        self.new_conductor()
        self.step()
        self.assertEqual((self.story()['stage'], len(self.plans)), ('explain', 1))

    def test_a_resumed_session_is_followed(self):
        self.step()
        self.end_session('failed')
        self.plan_session(SID2, restore_from=SID)
        self.step()
        self.assertEqual((self.story()['plan_session'], self.asks()), (SID2, []))
        self.assertIsNone(self.lease(SID)['pid'])
        self.assertEqual(self.lease(SID2)['pid'], os.getpid())


if __name__ == '__main__':
    unittest.main()
