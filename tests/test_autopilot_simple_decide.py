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
from autopilot_driver import (  # noqa: E402
    changerun, changeresume, common, conductprompt, conductrec, conductstory, flows, flowtext, flowwatch,
    questions, runcmd, simpledecide, simpleexplain)
from autopilot_driver.watch import queue_lock  # noqa: E402
import test_autopilot_conductor_simple as simple  # noqa: E402  (no test runs twice)
from test_autopilot_conductor_prompt import Killed  # noqa: E402
from test_autopilot_conductor_simple import NO_TASKS, PLAN_REL, PLAN_TEXT, SID  # noqa: E402
from test_autopilot_flows import git  # noqa: E402

WISH = 'use Redis in place of the file store'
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

    def revise(self, text=WISH):
        """`Revise the plan` with its text, until its decision runs; the ref of the decision."""
        self.choose(simpleexplain.REVISE, text)
        self.steps(2)  # the round opens, then its decision starts
        return self.story()['revise']['ref']

    def fix(self, ref, text=NEW_PLAN):
        """The model revises the plan and ends with `fixed`."""
        self.write_plan(text)
        self.end(self.decision(ref), result={'outcome': 'fixed', 'summary': 'the plan has Redis'})

    def model_question(self, ref, text='Which Redis version?', options=('7', '8')):
        q = questions.add(self.flow, f'decision-{ref}', text, 'the code names none', 'recovery',
                          options=list(options), recommend=1)
        self.end(self.decision(ref), result={'outcome': 'asked', 'qid': q['qid'],
                                             'summary': 'the version is open'})
        self.steps(1)  # the driver checks the open question before the user answers it
        return q

    def job(self, ref):
        return Path(self.decision(ref)['job']).read_text(encoding='utf-8')

    def state_of(self, qid):
        return next(q['state'] for q in flows.flow_questions(self.flow) if q['qid'] == qid)

    def assert_stopped(self, out, reason):
        self.assertEqual((out['conductor'], out['reason']), ('stopped', reason))
        self.assertEqual(self.record()['state'], 'stopped')
        self.assertIn(flows.load_flow(self.flow)['state'], flows.STOP_STATES)


class Explain(DecideCase):
    """The stage `explain`: the explanation file, then one question."""

    def test_the_explanation_is_the_details_file_of_the_question(self):
        self.assertEqual(self.story()['stage'], 'explain')
        q = self.question()
        details = simpleexplain.explain_path(self.flow, 1)
        self.assertEqual(q['details_file'], str(details.resolve()))
        self.assertTrue(details.read_text(encoding='utf-8').startswith('# Add the cache'))
        self.assertEqual(q['options'], [f'Implement in {p["text"]}' for p in self.story()['places']]
                         + ['Revise the plan', 'Stop here'])
        self.assertEqual((q['from'], q['decision'], q['recommend']['choice']),
                         ('driver', 'decide', 1))
        story = self.story()
        self.assertEqual((story['stage'], story['question'], story['explain'], story['place']),
                         ('decide', q['qid'], str(details), None))
        self.assertEqual(self.claim()['stage'], 'decide')
        self.steps(2)  # it waits for the answer
        self.assertEqual((len(self.asked()), self.record()['state']), (1, 'waiting'))
        self.assertEqual(self.launch.calls, [])  # no model

    def test_a_flow_that_stops_before_the_question_gets_none(self):
        real = simpleexplain.write_explain

        def write(*args):
            self.edit_flow_json(self.flow, state='stopping')
            return real(*args)
        with mock.patch.object(simpleexplain, 'write_explain', write):
            self.assertEqual(self.step()['conductor'], 'quiet')
        self.assertEqual(self.asked(), [])

    def test_with_no_place_the_driver_question_has_no_timer_and_takes_free_text(self):
        git(self.repo, 'checkout', '-q', '--detach')
        self.steps(2)
        [q] = self.asks()
        self.assertEqual(q['question'], f'No place can hold the run of flow {self.flow} now. Stop '
                                        'the flow, or try again?')
        self.assertEqual((q['kind'], q['options'], q['recommend']),
                         ('question', ['Stop the flow', 'Try again'], None))
        self.assertIn('HEAD is detached', self.flow_entries(
            kind='note', text='no place can hold the run of the flow')[0]['reason'])
        self.assertFalse(simpleexplain.explain_path(self.flow, 1).exists())
        self.assertEqual(self.asked(), [])
        git(self.repo, 'checkout', '-q', 'master')
        questions.answer(q['qid'], text='I am on master again')
        self.steps(2)  # the answer, then the question
        self.assertEqual((len(self.asks()), len(self.asked())), (1, 1))

    def test_with_no_place_a_stop_word_stops_the_flow(self):
        git(self.repo, 'checkout', '-q', '--detach')
        self.steps(1)
        [q] = self.asks()
        questions.answer(q['qid'], text='stop')
        self.assert_stopped(self.step(), f"the driver question {q['qid']}: stop")

    def test_decide_0_after_the_plan_check_asks_nothing(self):
        with mock.patch.dict(os.environ, UNASKED):
            self.steps(2)
        self.assertEqual((self.story()['stage'], flows.flow_questions(self.flow)), ('run', []))


class Answers(DecideCase):
    """The places and `Stop here`."""

    def setUp(self):
        super().setUp()
        self.q = self.question()

    def test_the_recommended_place_goes_to_the_run_with_its_arguments(self):
        self.choose(self.q['options'][0])
        self.steps(1)
        story = self.story()
        self.assertEqual((story['stage'], story['place']), ('run', story['places'][0]))
        self.assertEqual((story['place']['option'], story['place']['run_args'][0]),
                         ('worktree', '--new-worktree'))
        self.assertIn(story['place']['path'], self.q['options'][0])
        self.assertEqual(self.claim()['stage'], 'run')

    def test_the_other_place_goes_to_the_run_with_its_arguments(self):
        self.choose(self.q['options'][1])
        self.steps(1)
        story = self.story()
        self.assertEqual((story['stage'], story['place']['option'], story['place']['path']),
                         ('run', 'here', None))
        self.assertNotIn('--new-worktree', story['place']['run_args'])

    def test_the_answer_means_the_place_that_the_user_saw(self):
        git(self.repo, 'checkout', '-q', '-b', 'feature/other')  # now only `here` is usable
        self.choose(self.q['options'][0])
        self.steps(1)
        self.assertEqual(self.story()['place']['option'], 'worktree')

    def expire(self):
        """The chat showed the question, and its time is over now."""
        questions.shown(self.q['qid'])
        path = common.flow_dir(self.flow) / 'questions' / f"q{self.q['seq']}.json"
        saved = common.read_json(path)
        self.assertEqual(saved['timeout'], 3600)
        common.write_json(path, dict(saved, deadline=common.now() - 1))

    def test_the_timer_takes_the_recommended_place(self):
        self.expire()
        # a live `flow next` watches: the conductor runs no timer, the next queue call does
        common.write_json(common.flow_dir(self.flow) / 'watcher.json', {'pid': os.getpid()})
        self.steps(1)
        self.assertEqual(self.story()['stage'], 'decide')
        with queue_lock(self.flow):
            questions.sweep(self.flow)
        self.steps(1)
        self.assertEqual((self.asked()[0]['answer']['by'], self.story()['place']['option']),
                         ('auto', 'worktree'))

    def test_with_no_chat_the_conductor_takes_the_recommended_place(self):
        self.expire()
        self.steps(1)  # no chat watches: the pass of the conductor runs the sweep (Story 14)
        self.assertEqual((self.asked()[0]['answer']['by'], self.story()['stage'],
                          self.story()['place']['option']), ('auto', 'run', 'worktree'))

    def test_stop_here_stops_and_the_log_names_the_plan_and_the_command(self):
        self.choose('Stop here')
        self.assert_stopped(self.step(), simpledecide.STOP_REASON)
        [entry] = self.flow_entries(
            kind='note', text=f'the plan {PLAN_REL} stays where it is, with no run')
        self.assertEqual(entry['reason'], f'to run it later: AP run --plan {PLAN_REL}')
        self.assertTrue((self.repo / PLAN_REL).is_file())
        self.assertEqual(self.launch.calls, [])

    def test_a_cancelled_question_is_no_yes_and_comes_again(self):
        questions.cancel(self.flow, 'by hand', qid=self.q['qid'])
        self.steps(2)
        self.assertEqual([q['state'] for q in self.asked()], ['cancelled', 'open'])
        self.assertEqual((self.story()['stage'], self.story()['revisions']), ('decide', 0))


class Revision(DecideCase):
    """`Revise the plan`: one `plan-change` decision, the plan check, then a new question."""

    def setUp(self):
        super().setUp()
        self.q = self.question()

    def assert_new_round(self, n, text):
        """The pass that closed the round, then the next one: question n with its own file."""
        self.assertEqual((self.story()['stage'], self.story()['revise']), ('explain', None))
        q = self.question()
        self.assertEqual(len(self.asked()), n)
        path = simpleexplain.explain_path(self.flow, n)
        self.assertEqual((q['state'], q['details_file']), ('open', str(path.resolve())))
        self.assertIn(text, path.read_text(encoding='utf-8'))
        self.assertEqual(self.story()['question'], q['qid'])

    def test_the_text_of_the_answer_goes_to_the_decision(self):
        ref = self.revise()
        rec = self.decision(ref)
        self.assertEqual((rec['event'], rec['subject'], rec['story']),
                         ('plan-change', {'story': 'simple', 'file': PLAN_REL}, 'simple'))
        self.assertEqual(Path(rec['folder']).resolve(), self.repo.resolve())
        job = self.job(ref)
        self.assertIn(f'```text\n{WISH}\n```', job)
        self.assertIn(f'The user asked for a change of the flow (change request {self.flow}.r1)',
                      job)
        self.assertEqual(self.asked('Revision 1 of the plan: what must change?'), [])
        self.steps(2)  # the model works
        self.assertEqual((len(self.launch.calls), self.story()['revisions']), (1, 1))
        self.fix(ref)
        self.steps(1)
        self.assertIn(f'the plan {PLAN_REL} has its revision 1', self.notes())
        self.assert_new_round(2, 'Redis')
        self.assertNotIn('Redis', simpleexplain.explain_path(self.flow, 1).read_text('utf-8'))
        self.choose('Implement in a new worktree')
        self.steps(1)
        self.assertEqual(self.story()['stage'], 'run')

    def test_with_no_text_a_question_with_no_timer_asks_for_it(self):
        self.choose(simpleexplain.REVISE)
        self.steps(3)
        [q] = self.asked('Revision 1 of the plan: what must change?')
        self.assertEqual((q['kind'], q['recommend'], q['from'], q['decision']),
                         ('question', None, 'driver', 'decide'))
        self.assertEqual(q['details_file'], self.q['details_file'])  # what the user saw
        self.assertEqual(self.launch.calls, [])
        questions.answer(q['qid'], text=WISH)
        self.steps(2)
        ref = self.story()['revise']['ref']
        self.assertIn(WISH, self.job(ref))
        self.fix(ref)
        self.steps(1)
        self.assert_new_round(2, 'Redis')

    def test_stop_in_place_of_the_text_stops_the_flow(self):
        self.choose(simpleexplain.REVISE)
        self.steps(2)
        [q] = self.asked('Revision 1 of the plan: what must change?')
        questions.answer(q['qid'], text='Stop here')
        self.assert_stopped(self.step(), simpledecide.STOP_REASON)

    def test_no_text_at_all_gives_the_question_again(self):
        self.choose(simpleexplain.REVISE)
        self.steps(2)
        [q] = self.asked('Revision 1 of the plan: what must change?')
        questions.cancel(self.flow, 'by hand', qid=q['qid'])
        self.steps(1)
        self.assertEqual(self.launch.calls, [])
        self.assert_new_round(2, 'Add the cache')

    def test_the_user_can_revise_twice(self):
        first = self.revise()
        self.fix(first)
        self.steps(1)
        self.assert_new_round(2, 'Redis')
        second = self.revise('add a guide')
        self.assertNotEqual(first, second)
        self.assertEqual((self.story()['revisions'], len(self.launch.calls)), (2, 2))
        self.assertIn(f'{self.flow}.r2', self.job(second))
        self.fix(second, NEWER_PLAN)
        self.steps(1)
        self.assert_new_round(3, 'the guide')

    def test_a_run_of_the_user_ends_the_revision_before_a_model_edits_the_plan(self):
        self.choose(simpleexplain.REVISE, WISH)
        # the run stage comes in the second pass: no real run (its supervisor outlives the test)
        with mock.patch.object(changerun, 'run_started', return_value=True), \
                mock.patch.object(runcmd, 'start_simple_run',
                                  return_value={'session': '20260101-000000-run-0001'}):
            self.steps(2)
        self.assertEqual(self.launch.calls, [])
        self.assertEqual((self.story()['stage'], self.story()['revise']), ('run', None))
        self.assertIn(f'the plan {PLAN_REL} has a run that the user started', self.notes())

    def test_a_run_of_the_user_after_the_model_started_stops_the_model(self):
        ref = self.revise()
        with mock.patch.object(changerun, 'run_started', return_value=True), \
                mock.patch.object(changeresume, 'end_decisions', return_value=True) as end:
            self.steps(1)
        self.assertEqual(end.call_args.args[2], [ref])
        self.assertEqual((self.story()['stage'], self.story()['revise']), ('run', None))
        self.assertIn(f'the plan {PLAN_REL} has a run that the user started', self.notes())

    def test_a_run_of_the_user_stops_a_model_whose_start_a_kill_left_unrecorded(self):
        ref = self.revise()
        conductrec.update_story(self.flow, SID, revise=dict(self.story()['revise'], ref=None))
        with mock.patch.object(changerun, 'run_started', return_value=True), \
                mock.patch.object(changeresume, 'end_decisions', return_value=True) as end:
            self.steps(1)
        self.assertEqual(end.call_args.args[2], [ref])
        self.assertEqual((self.story()['stage'], self.story()['revise']), ('run', None))

    def test_the_answer_to_a_question_of_the_model_starts_one_more_decision(self):
        first = self.revise()
        q = self.model_question(first)
        self.steps(2)  # its queue question waits
        self.assertEqual(len(self.launch.calls), 1)
        questions.answer(q['qid'], choice=2)
        self.steps(2)
        second = self.story()['revise']['ref']
        job = self.job(second)
        for part in (WISH, 'The last decision asked: Which Redis version?', 'The answer: 8'):
            self.assertIn(part, job)
        again = self.model_question(second, 'Which port?', ('1', '2'))
        self.assertEqual(self.state_of(again['qid']), 'cancelled')  # a second question: no change
        self.assertIn(f'revision 1 of the plan {PLAN_REL} is dropped', self.notes())
        self.assert_new_round(2, 'Add the cache')
        self.assertEqual(len(self.launch.calls), 2)

    def test_drop_the_change_gives_the_question_again(self):
        q = self.model_question(self.revise(), options=('Change it', changerun.DROP))
        questions.answer(q['qid'], choice=2)
        self.steps(1)
        self.assert_new_round(2, 'Add the cache')

    def test_a_stop_answer_to_the_model_stops_the_flow(self):
        ref = self.revise()
        q = self.model_question(ref, options=('Go on', 'Stop the story'))
        questions.answer(q['qid'], choice=2)
        self.assert_stopped(
            self.step(), f"the answer to the question {q['qid']} of decision {ref}: Stop the story")

    def test_gave_up_follows_the_driver_question(self):
        first = self.revise()
        qid = self.model_gives_up(first)
        self.steps(2)
        questions.answer(qid, choice=2)  # Try the decision again
        self.steps(2)
        second = self.story()['revise']['ref']
        self.assertNotEqual(first, second)
        self.assertIn(WISH, self.job(second))
        self.assertIn(f'a new decision replaces decision {first}', self.notes())
        qid = self.model_gives_up(second)
        self.steps(1)
        questions.answer(qid, choice=1)
        self.assert_stopped(self.step(), conductprompt.PLAN.stop_reason)

    def test_a_revised_plan_that_the_runner_cannot_use_asks_and_plan_again_plans(self):
        ref = self.revise()
        self.fix(ref)
        self.assertEqual(simpledecide.decide.advance(ref)['outcome'], 'fixed')
        self.write_plan(NO_TASKS)  # somebody changed it after the check of the decision
        self.steps(2)
        [q] = self.asks()
        self.assertEqual(q['question'], f'The runner cannot use the revised plan of flow '
                                        f'{self.flow}. Stop the flow, or plan again?')
        self.answer(q, 'Plan again')
        self.steps(2)
        self.assertEqual((len(self.plans), self.story()['plan_session']), (1, SID))
        self.finish(NEW_PLAN)
        self.steps(1)
        self.assert_new_round(2, 'Redis')

    def test_a_flow_that_stops_during_the_round_gets_no_question_and_no_decision(self):
        def stopping(real):
            def call(*args):
                self.edit_flow_json(self.flow, state='stopping')
                return real(*args)
            return call
        self.choose(simpleexplain.REVISE)
        self.steps(1)
        for text, target, name in ((None, simpledecide, 'asked_before'),
                                   (WISH, changerun, 'find_decision')):
            with self.subTest(before=name):
                self.edit_flow_json(self.flow, state='active')
                simpledecide.save(self.flow, self.story()['revise'], text=text)
                with mock.patch.object(target, name, stopping(getattr(target, name))):
                    self.assertEqual(self.step(), {'flow': self.flow, 'conductor': 'quiet',
                                                   'reason': 'the flow is quiet'})
        self.assertEqual((len(flows.flow_questions(self.flow)), self.launch.calls), (1, []))

    def test_decide_0_during_the_round_asks_no_more(self):
        self.fix(self.revise())
        with mock.patch.dict(os.environ, UNASKED):
            self.steps(2)
        self.assertEqual((self.story()['stage'], len(self.asked())), ('run', 1))


class Unasked(DecideCase):
    """`[timeouts] decide = 0`: no explanation, no question, one log line."""

    TIMEOUTS = UNASKED

    def unasked(self):
        return flowwatch.not_asked(common.flow_dir(self.flow))

    def test_the_recommended_place_runs_with_one_log_line(self):
        self.assertEqual(self.story()['stage'], 'decide')
        self.steps(1)
        story = self.story()
        self.assertEqual((story['stage'], story['place']['option']), ('run', 'worktree'))
        self.assertEqual(flows.flow_questions(self.flow), [])
        self.assertFalse(simpleexplain.explain_path(self.flow, 1).exists())
        [entry] = self.unasked()
        self.assertEqual((entry['kind'], entry['by'], entry['question']),
                         ('decision', 'auto', f'Implement {PLAN_REL}?'))
        self.assertEqual(flowtext.skipped_line(entry), f'⏩ Implement {PLAN_REL} → implement in '
                                                       f"{story['place']['text']} (decide = 0)")

    def test_a_kill_after_the_log_line_logs_no_second_one(self):
        self.kill_on('stage')
        with self.assertRaises(Killed):
            self.step()
        self.assertEqual((len(self.unasked()), self.story()['stage']), (1, 'decide'))
        self.new_conductor()
        self.steps(1)
        self.assertEqual((len(self.unasked()), self.story()['stage']), (1, 'run'))

    def test_with_no_place_one_driver_question_has_no_recommendation(self):
        git(self.repo, 'checkout', '-q', '--detach')
        self.steps(2)
        [q] = self.asks()
        self.assertEqual((q['recommend'], q['options']), (None, ['Stop the flow', 'Try again']))
        self.assertEqual((self.unasked(), self.story()['stage']), ([], 'decide'))
        git(self.repo, 'checkout', '-q', 'master')
        self.answer(q, 'Try again')
        self.steps(2)
        self.assertEqual((len(self.unasked()), self.story()['stage']), (1, 'run'))

    def test_a_time_that_comes_back_gives_the_question(self):
        with mock.patch.dict(os.environ, {'AUTOPILOT_TIMEOUTS': 'decide=1h'}):
            self.steps(2)
        self.assertEqual((len(self.asked()), self.story()['stage'], self.unasked()),
                         (1, 'decide', []))

    def test_only_the_value_0_implements_with_no_question(self):
        for value, unasked in (('0', True), ('0s', True), ('now', True), ('never', False),
                               ('1h', False), ('soon', False)):  # nobody can read `soon`
            with self.subTest(decide=value), \
                    mock.patch.dict(os.environ, {'AUTOPILOT_TIMEOUTS': f'decide={value}'}):
                self.assertIs(simpledecide.implements_unasked(), unasked)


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

    def test_a_kill_after_the_question_finds_it_and_asks_no_second_one(self):
        self.killed(questions, 'add')
        self.assertEqual((len(self.asked()), self.story()['question']), (1, None))
        self.steps(2)
        [q] = self.asked()
        self.assertEqual((self.story()['question'], self.story()['stage']), (q['qid'], 'decide'))

    def test_a_kill_before_the_question_asks_once(self):
        self.killed(questions, 'add', after=False)
        self.assertEqual(self.asked(), [])
        self.steps(2)
        self.assertEqual(len(self.asked()), 1)

    def test_an_answer_before_the_restart_counts(self):
        self.killed(questions, 'add')
        self.choose('Implement in a new worktree')
        self.steps(2)
        self.assertEqual((len(self.asked()), self.story()['stage']), (1, 'run'))

    def test_round_2_finds_its_own_question_and_not_the_one_of_round_1(self):
        self.question()
        self.fix(self.revise())
        self.steps(1)
        self.killed(questions, 'add')
        self.assertEqual((len(self.asked()), self.story()['question']), (2, None))
        self.steps(2)
        self.assertEqual((len(self.asked()), self.story()['question']),
                         (2, self.asked()[1]['qid']))
        self.assertEqual(self.story()['stage'], 'decide')  # the answer of round 1 is of round 1

    def test_a_kill_before_the_round_opens_counts_it_once(self):
        self.question()
        self.choose(simpleexplain.REVISE, WISH)
        self.kill_on('revisions')
        with self.assertRaises(Killed):
            self.step()
        self.new_conductor()
        self.steps(2)
        self.assertEqual((self.story()['revisions'], len(self.launch.calls)), (1, 1))

    def test_a_kill_after_the_question_for_the_text_asks_no_second_one(self):
        self.question()
        self.choose(simpleexplain.REVISE)
        self.steps(1)
        self.killed(questions, 'add')
        self.steps(2)
        self.assertEqual(len(self.asked('Revision 1 of the plan: what must change?')), 1)

    def test_a_kill_after_the_start_of_the_decision_starts_no_second_one(self):
        self.question()
        self.choose(simpleexplain.REVISE, WISH)
        self.steps(1)
        self.killed(changerun, 'start')
        self.assertIsNone(self.story()['revise']['ref'])
        self.steps(2)
        self.assertEqual((self.decision_refs(), len(self.launch.calls)), (['d1'], 1))
        self.assertEqual(self.story()['revise']['ref'], f'{self.flow}.d1')

    def test_the_decision_of_round_1_is_not_the_one_of_round_2(self):
        self.question()
        self.fix(self.revise())
        self.steps(2)
        self.choose(simpleexplain.REVISE, 'add a guide')
        self.steps(1)
        self.assertEqual(self.story()['revise']['after'], f'{self.flow}.d1')
        self.killed(changerun, 'start')
        self.steps(1)
        self.assertEqual(self.story()['revise']['ref'], f'{self.flow}.d2')
        self.assertEqual(self.decision_refs(), ['d1', 'd2'])

    def test_an_old_yes_never_starts_the_run_of_a_new_plan(self):
        self.question()
        self.choose('Implement in a new worktree')
        # a new plan for the same round: `check` drops the question and the places of the old one
        conductrec.update_story(self.flow, 'simple', stage='plan', question=None, places=[])
        self.steps(1)
        self.steps(2)  # the round gets the next number, then its own question
        self.assertEqual([q['state'] for q in self.asked()], ['answered', 'open'])
        self.assertEqual((self.story()['stage'], self.story()['revisions']), ('decide', 1))
        self.assertIsNone(self.story()['place'])

    def test_a_kill_after_stop_here_writes_one_log_line(self):
        self.question()
        self.choose('Stop here')
        with mock.patch.object(self.conductor, 'stop', side_effect=Killed), \
                self.assertRaises(Killed):
            self.step()
        self.new_conductor()
        self.assert_stopped(self.step(), simpledecide.STOP_REASON)
        self.assertEqual(len(self.flow_entries(
            kind='note', text=f'the plan {PLAN_REL} stays where it is, with no run')), 1)


class Texts(DecideCase):
    """The log and the questions name the flow, never the virtual story."""

    def test_no_line_and_no_question_names_the_story(self):
        self.question()
        ref = self.revise()
        self.model_gives_up(ref)
        self.steps(1)
        texts = [str(e) for e in self.flow_entries()]
        texts += [f"{q['question']} {q['reason']}" for q in flows.flow_questions(self.flow)]
        self.assertGreater(len(texts), 6)
        for text in texts:
            self.assertNotIn('story simple', text)

    def test_the_two_questions_have_their_options_and_texts(self):
        self.assertEqual(set(simpledecide.ASKS), {'no-place', 'plan-revise'})
        for why, (options, reason) in simpledecide.ASKS.items():
            with self.subTest(why=why):
                self.assertEqual(options[0], conductstory.STOP_FLOW)
                self.assertNotIn('story', reason)


if __name__ == '__main__':
    unittest.main()
