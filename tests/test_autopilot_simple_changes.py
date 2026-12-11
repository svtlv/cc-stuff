"""The change requests of the user in a SIMPLE flow (Story 13 in Story 15), from `changes.add` to the
last line of each change.

One class for each safe point: the text of a plan session that did not start (`TaskText`), the draft
of the plan session (`Draft`), the implement question (`Question`, `QuestionKills`) and the run at
work (`Running`, `RunKills`). `End` has the refusals. The classes start no process but Git. They call
`Conductor.step` in this process over the fixtures of test_autopilot_conductor_simple,
test_autopilot_simple_decide and test_autopilot_simple_run: the sessions are folders that the test
edits, and the decision model is a fake launch. The same paths of an epic story are in
test_autopilot_change_apply and test_autopilot_change_run.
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
    changeapply, changerun, changes, common, conductrec, conductsimple, conductstory, control,
    decide, decidejob, flowcmd, flows, plancmd, publish, questions, sessions, simpledecide, simpleexplain,
    simplestory, supervisor, timing)
import test_autopilot_change_apply as apply_tests  # noqa: E402  (no test runs twice)
import test_autopilot_conductor_simple as simple  # noqa: E402
import test_autopilot_simple_decide as decide_tests  # noqa: E402
import test_autopilot_simple_run as run_tests  # noqa: E402
from test_autopilot_conductor_prompt import Killed, SID  # noqa: E402
from test_autopilot_conductor_simple import NO_TASKS, PLAN_REL, PLAN_TEXT, SID2, TASK  # noqa: E402
from test_autopilot_flows import git  # noqa: E402
from test_autopilot_simple_decide import NEW_PLAN, NEWER_PLAN, UNASKED  # noqa: E402
from test_autopilot_simple_run import HERE, WORKTREE  # noqa: E402

START_PLAN, STOP_SESSION = plancmd.start_plan, control.stop_session  # a fixture replaces them
CHANGE = 'Use Redis in place of the file store'
SIMPLE = simplestory.SIMPLE_ID
DONE_TASK = PLAN_TEXT.replace('- [ ]', '- [x]')  # the first task is finished
REVISED = NEW_PLAN.replace('- [ ] add the cache\n- [ ] write tests',
                           '- [x] add the cache\n- [x] write tests')  # and a new one follows


def stop_at(point):
    """common.crash_point that stops the conductor at point, as a kill does."""
    def crash(name):
        if name == point:
            raise Killed(point)
    return mock.patch.object(common, 'crash_point', crash)


class Changes:
    """The helpers of each class: `driver_steps` is on, and the user asks for changes."""

    def setUp(self):
        super().setUp()
        for target, name, value in ((timing, 'driver_steps', lambda *args: True),
                                    (control, 'stop_session', self.stop_session)):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def stop_session(self, sdir, after_task=False, **kwargs):
        """The real stop after a task writes one message. A stop at once is a fake: the pid of a
        session of this module is the one of the test process."""
        return STOP_SESSION(sdir, after_task=True, **kwargs) if after_task \
            else self.fake_stop(sdir, **kwargs)

    def add(self, text=CHANGE):
        return changes.add(self.flow, None, text)['id']

    def lines(self):
        """(id, state, task, reason class) of each line but the first one of a change. Each line is
        for the one story."""
        found = [line for line in changes.lines(self.flow) if 'text' not in line]
        self.assertEqual({line['story'] for line in found} - {SIMPLE}, set())
        return [(line['id'], line['state'], line['task'], line['reason']) for line in found]

    def entry(self):
        return conductrec.change(self.record(), SIMPLE)

    def updates(self):
        return changes.update_lines(self.flow, changes.lines(self.flow))

    def killed(self):
        """One pass that a kill ends, then a new conductor."""
        with self.assertRaises(Killed):
            self.step()
        os.chdir(self.repo)  # the next process starts in the repository of the flow
        self.new_conductor()

    def plan_decisions(self):
        root = decide.decisions_dir(self.flow)
        found = [common.read_json(d / 'decision.json') for d in root.iterdir()
                 if decide.ID_RE.fullmatch(d.name)] if root.is_dir() else []
        return sorted((rec for rec in found if rec['event'] == changerun.EVENT),
                      key=lambda rec: int(rec['id'][1:]))

    def model(self, text=None, outcome='fixed', path=None, **result):
        """The model of the newest decision writes the plan, then its result."""
        if text is not None:
            self.write_plan(text, path)
        rec = decide.view(self.plan_decisions()[-1])
        self.end(rec, result={'outcome': outcome, 'summary': 'the model ended', **result})

    def newest_job(self):
        return Path(self.plan_decisions()[-1]['job']).read_text(encoding='utf-8')


class TaskText(Changes, simple.SimpleCase):
    """Before the plan session starts, a change goes into the text that the planner gets."""

    def test_the_planner_gets_the_task_and_the_change(self):
        cid = self.add()
        self.assertIsNone(self.step())
        self.assertEqual([p['desc'] for p in self.plans], [TASK])
        self.assertEqual(self.blocks, [f'Changes asked by the user: ({cid}) {CHANGE}'])
        self.assertEqual(self.lines(), [(cid, 'applied', None, None)])
        self.assertEqual(self.updates(), [
            f'• Change {self.flow}.{cid} · flow · recorded: the driver applies it at the next safe '
            'point', f'✓ Change {self.flow}.{cid} · flow · applied'])
        self.assertIsNone(self.step())
        self.assertEqual((len(self.plans), len(self.lines())), (1, 1))

    def test_the_session_start_puts_it_in_the_prompt_and_not_in_the_target(self):
        cid = self.add()
        with mock.patch.object(plancmd, 'start_plan', START_PLAN), \
                mock.patch.object(sessions, 'require_setup'), \
                mock.patch.object(sessions, 'start_session', return_value={'session': SID}) as start:
            self.plan_session(SID, target=TASK)
            conductsimple.start_plan(self.conductor, flows.load_flow(self.flow))
            changes.mark(self.flow, cid, 'applied', SIMPLE)
            conductsimple.start_plan(self.conductor, flows.load_flow(self.flow))
        before, after = start.call_args_list
        self.assertEqual((before[0], after[0]), ((('plan', TASK, [], 2, self.flow)),) * 2)
        self.assertNotIn('Redis', before[1]['prompt'])  # an open change has its own path
        self.assertTrue(after[1]['prompt'].startswith(
            f'{TASK} Changes asked by the user: ({cid}) {CHANGE}'), after[1]['prompt'])

    def test_a_kill_between_the_line_and_the_session_loses_no_change(self):
        self.add()
        with mock.patch.object(plancmd, 'start_plan', side_effect=Killed):
            self.killed()
        self.assertIsNone(self.step())
        self.assertIn(CHANGE, self.blocks[0])
        self.assertEqual(len(self.lines()), 1)

    def test_a_new_plan_session_gets_the_changes_of_the_old_one(self):
        cid = self.add()
        self.step()
        self.end_session('failed')
        self.step()
        later = self.add('Write a guide')  # the driver question is open: it waits
        self.step()
        self.assertEqual(self.lines(), [(cid, 'applied', None, None)])
        self.answer(self.asks()[0], 'Plan again')
        self.step()
        self.step()
        self.assertEqual(self.blocks[1],
                         f'Changes asked by the user: ({cid}) {CHANGE} ({later}) Write a guide')
        self.assertEqual(self.story()['plan_session'], SID2)

    def test_a_change_after_the_start_waits_for_the_planner(self):
        self.step()
        self.add()
        self.step()
        self.assertEqual((self.lines(), self.blocks), ([], ['']))

    def test_a_given_plan_has_no_task_text(self):
        self.given(NO_TASKS)
        cid = self.add()
        self.step()  # the plan check fails: the driver question
        self.step()
        self.assertEqual(self.lines(), [])
        self.answer(self.asks()[0], 'Plan again')
        self.step()
        self.step()
        self.assertEqual((self.blocks, self.lines()), (
            [f'Changes asked by the user: ({cid}) {CHANGE}'], [(cid, 'applied', None, None)]))


class Draft(apply_tests.DraftTests, Changes, simple.SimpleCase):
    """The plan session at its draft: the tests of an epic story, for the one story of the flow."""

    STORY, QUESTION = SIMPLE, 'Accept the plan draft?'

    def setUp(self):
        super().setUp()
        self.step()  # the plan session
        self.name = SID

    def test_a_stopping_flow_refuses_the_change_and_posts_no_answer(self):
        cid = self.new()
        self.draft()
        self.edit_flow_json(self.flow, state='stopping')
        self.assertEqual(self.step()['conductor'], 'quiet')
        self.assertEqual((self.sends(), self.lines()),
                         ([], [(cid, 'refused', None, 'flow-stopping')]))

    def test_a_flow_that_stopped_at_once_refuses_the_change_too(self):
        # `flow stop` can pass `stopping` in one call: the result is the same as with the pass
        cid = self.new()
        self.draft()
        self.edit_flow_json(self.flow, state='stopped')
        self.assertEqual(self.step()['conductor'], 'quiet')
        self.assertEqual((self.sends(), self.lines()),
                         ([], [(cid, 'refused', None, 'flow-stopping')]))

    def test_a_refused_change_never_goes_back_to_applying(self):
        # the pass read the open change, then `flow stop` refused it: the batch must not mark it
        cid = self.new()
        changes.refuse(self.flow, cid, 'flow-stopping', 'the flow stopped', story=SIMPLE)
        changes.mark(self.flow, cid, 'applying', SIMPLE)
        self.assertEqual(self.lines(), [(cid, 'refused', None, 'flow-stopping')])


class QuestionCase(Changes, decide_tests.DecideCase):
    """A flow whose given plan passed its check: the implement question is next."""

    def setUp(self):
        super().setUp()
        git(self.repo, 'add', '-A')
        git(self.repo, 'commit', '-qm', 'docs: the plan')  # the user keeps the plan on the base
        self.head = git(self.repo, 'rev-parse', 'HEAD')

    def text(self):
        return (self.repo / PLAN_REL).read_text(encoding='utf-8')

    def started(self, *texts):
        """The batch of these changes runs its first decision; the ids."""
        ids = [self.add(text) for text in texts or (CHANGE,)]
        self.steps(2)  # the batch, then its decision
        self.assertEqual((self.entry()['phase'], self.entry()['batch']), ('revising', ids))
        return ids

    def assert_next_question(self, n, text, count=None):
        """The batch ended, and the next pass asks the question n with its own explanation."""
        self.assertEqual((self.story()['stage'], self.entry()['phase'], self.entry()['batch']),
                         ('explain', None, []))
        q = self.question()
        path = simpleexplain.explain_path(self.flow, n)
        self.assertEqual((q['state'], q['details_file'], len(self.asked())),
                         ('open', str(path.resolve()), count or n))
        self.assertIn(text, path.read_text(encoding='utf-8'))
        self.assertEqual([q for q in self.asks() if flows.unanswered(q)], [])
        return q

    def assert_no_commit(self):
        self.assertEqual(git(self.repo, 'rev-parse', 'HEAD'), self.head)
        self.assertEqual(git(self.repo, 'diff', '--cached', '--name-only'), '')


class Question(QuestionCase):
    """At the implement question: a `plan-change` decision, then a new explanation and question."""

    def test_a_change_takes_the_open_question_back_and_gives_a_new_one(self):
        old = self.question()
        cid = self.add()
        self.steps(1)
        self.assertEqual(self.state_of(old['qid']), 'cancelled')
        self.assertEqual(self.plan_decisions(), [])
        self.steps(3)  # the question ended, the batch starts, its decision starts
        [rec] = self.plan_decisions()
        self.assertEqual((rec['subject'], Path(rec['folder']).resolve()),
                         ({'story': SIMPLE, 'file': PLAN_REL}, self.repo.resolve()))
        job = self.newest_job()
        self.assertIn(f'```text\n{CHANGE}\n```', job)
        self.assertIn(f'a change of the flow (change request {self.flow}.{cid})', job)
        self.assertIn('No run of the story started yet.', job)
        self.assertEqual((self.lines(), self.asks()), ([(cid, 'applying', None, None)], []))
        self.steps(2)  # the model works, and nobody asks
        self.assertEqual((len(self.launch.calls), len(self.asked())), (1, 1))
        self.model(NEW_PLAN)
        self.steps(1)
        self.assertEqual(self.lines()[1:], [(cid, 'applied', 2, None)])
        self.assertEqual(self.updates()[-1],
                         f'✓ Change {self.flow}.{cid} · flow · applied · Task 2')
        self.assertIn(f'the plan {PLAN_REL} got its change requests', self.notes())
        self.assert_next_question(2, 'Redis')
        self.assertNotIn('Redis', simpleexplain.explain_path(self.flow, 1).read_text('utf-8'))
        self.assertEqual(self.text(), NEW_PLAN)
        self.assert_no_commit()  # the plan is in the checkout of the user: the run commits it
        self.assertFalse([n for n in self.notes() if 'story' in n])
        self.choose('Implement in a new worktree')
        self.steps(1)
        self.assertEqual(self.story()['stage'], 'run')

    def test_a_change_before_the_question_goes_first(self):
        self.started()
        self.assertEqual(self.asked(), [])
        self.model(NEW_PLAN)
        self.steps(1)
        self.assert_next_question(1, 'Redis')

    def test_each_change_gets_its_decision_and_the_user_gets_one_question(self):
        one, two = self.started(CHANGE, 'Write a guide')
        self.model(NEW_PLAN)
        self.steps(2)
        self.assertEqual(len(self.plan_decisions()), 2)
        self.assertIn('Write a guide', self.newest_job())
        self.model(NEWER_PLAN)
        self.steps(1)
        self.assertEqual([line for line in self.lines() if line[1] == 'applied'],
                         [(one, 'applied', 2, None), (two, 'applied', 3, None)])
        self.assert_next_question(1, 'the guide')

    def test_a_decision_that_gave_up_puts_the_plan_back_and_asks_again(self):
        self.write_plan(PLAN_TEXT + '\nA line of the user with no commit.\n')
        before = self.text()
        [cid] = self.started()
        for _ in range(decidejob.MAX_STARTS):
            self.model(NO_TASKS, outcome='gave-up')
            self.steps(1)
        self.assertEqual(self.lines()[1:], [(cid, 'refused', None, 'no-decision')])
        self.assertEqual(self.text(), before)
        self.assertEqual([q for q in flows.flow_questions(self.flow) if flows.unanswered(q)], [])
        self.assert_next_question(1, 'Add the cache')

    def test_a_lost_copy_of_the_plan_keeps_the_work_of_the_user(self):
        self.write_plan(PLAN_TEXT + '\nA line of the user with no commit.\n')
        [cid] = self.started()
        (common.flow_dir(self.flow) / changerun.COPIES / cid / f'{SIMPLE}.md').unlink()
        text = self.text() + '\nA line of the model.\n'
        self.model(text)
        self.steps(1)
        self.assertEqual(self.lines()[1:], [(cid, 'refused', None, 'lost-work')])
        self.assertEqual(self.text(), text)  # the last commit does not have the line of the user
        [entry] = self.flow_entries(kind='change')
        self.assertNotIn('last commit', entry['reason'])

    def test_the_answer_to_a_question_of_the_model_goes_to_one_more_decision(self):
        [cid] = self.started()
        q = self.model_question(self.entry()['refs'][cid])
        self.steps(2)
        self.assertEqual(len(self.plan_decisions()), 1)
        questions.answer(q['qid'], choice=1)
        self.steps(1)
        self.assertIn('The answer: 7', self.newest_job())
        self.model(NEW_PLAN)
        self.steps(1)
        self.assertEqual(self.lines()[-1], (cid, 'applied', 2, None))
        self.assert_next_question(1, 'Redis')

    def test_an_answer_of_the_user_comes_before_the_change(self):
        self.question()
        self.choose(WORKTREE)
        self.add()
        self.steps(1)
        self.assertEqual((self.story()['stage'], self.lines(), self.plan_decisions()),
                         ('run', [], []))
        self.assertEqual(self.entry()['phase'], None)

    def test_an_answer_in_the_middle_of_the_pass_counts(self):
        q, cancel = self.question(), questions.cancel
        self.add()

        def race(*args, **kwargs):
            self.choose(WORKTREE)
            return cancel(*args, **kwargs)
        with mock.patch.object(questions, 'cancel', race):
            self.steps(1)
        self.assertEqual(self.state_of(q['qid']), 'answered')
        self.steps(1)
        self.assertEqual((self.story()['stage'], self.lines()), ('run', []))

    def test_a_round_of_the_user_ends_before_the_change_starts(self):
        self.question()
        first = self.revise()  # `Revise the plan`
        cid = self.add('Write a guide')
        self.steps(2)
        self.assertEqual((self.lines(), len(self.launch.calls)), ([], 1))
        self.fix(first)
        self.steps(1)
        self.assertEqual(self.story()['stage'], 'explain')
        self.steps(2)  # the batch comes before the question, with a decision of its own
        ref = self.entry()['refs'][cid]
        self.assertNotEqual(ref, first)
        self.assertEqual((len(self.launch.calls), len(self.asked())), (2, 1))
        self.model(NEWER_PLAN)
        self.steps(1)
        self.assertEqual(self.lines()[-1], (cid, 'applied', 3, None))
        self.assert_next_question(2, 'the guide')
        again = self.revise('Sort it')  # and the next round is not the decision of the change
        self.assertNotIn(again, (first, ref))
        self.assertIn('Sort it', self.job(again))

    def test_with_decide_0_the_change_goes_into_the_plan_with_no_question(self):
        with mock.patch.dict(os.environ, UNASKED):
            self.steps(1)
            self.assertEqual(self.story()['stage'], 'decide')
            [cid] = self.started()
            self.model(NEW_PLAN)
            self.steps(1)
            self.assertEqual((self.lines()[-1], self.story()['stage']),
                             ((cid, 'applied', 2, None), 'decide'))
            self.steps(1)
        self.assertEqual((self.story()['stage'], flows.flow_questions(self.flow)), ('run', []))

    def test_a_flow_stop_puts_the_old_plan_back(self):
        [cid] = self.started()
        self.write_plan(NO_TASKS)
        self.edit_flow_json(self.flow, state='stopping')
        self.assertEqual(self.step()['conductor'], 'quiet')
        self.assertEqual((self.text(), self.entry()['phase']), (PLAN_TEXT, None))
        self.assertEqual(self.lines()[-1], (cid, 'refused', None, 'flow-stopping'))

    def test_a_flow_stop_ends_the_batch_of_a_dead_conductor(self):
        [cid] = self.started()
        self.write_plan(NO_TASKS)  # half an edit
        for rec in self.plan_decisions():  # its model is gone too
            self.end_session(sdir=common.state_root() / 'sessions' / decide.view(rec)['session'])
        self.assertTrue(conductrec.alive(self.record()))  # the process of this test
        flowcmd.refuse_changes(self.flow)
        self.assertIsNotNone(self.entry()['phase'])  # a live conductor ends it in its own pass
        conductrec.update(self.flow, pid=None)  # now it is dead
        self.edit_flow_json(self.flow, workers={})
        self.assertEqual(flowcmd.stop_flow(self.flow)['state'], 'stopped')
        self.assertEqual((self.text(), self.entry()['phase']), (PLAN_TEXT, None))
        self.assertEqual(self.lines()[-1], (cid, 'refused', None, 'flow-stopping'))
        self.assertEqual(changes.pending(self.flow), [])

    def test_a_flow_stop_waits_for_the_model_of_a_dead_conductor(self):
        [cid] = self.started()
        self.write_plan(NO_TASKS)  # half an edit
        for rec in self.plan_decisions():
            self.end_session(sdir=common.state_root() / 'sessions' / decide.view(rec)['session'])
        conductrec.update(self.flow, pid=None)
        with mock.patch.object(changerun, 'end_decisions', return_value=False):  # it may still run
            self.assertEqual(flowcmd.stop_flow(self.flow)['state'], 'stopping')
            self.assertEqual(flowcmd.settle_stop(self.flow)['state'], 'stopping')
        self.assertEqual((self.text(), self.entry()['phase']), (NO_TASKS, 'revising'))
        self.assertEqual(flowcmd.settle_stop(self.flow)['state'], 'stopped')
        self.assertEqual((self.text(), self.entry()['phase']), (PLAN_TEXT, None))
        self.assertEqual(self.lines()[-1], (cid, 'refused', None, 'flow-stopping'))

    def test_a_flow_stop_waits_for_the_batch_of_a_live_conductor(self):
        [cid] = self.started()
        self.write_plan(NO_TASKS)
        for rec in self.plan_decisions():
            self.end_session(sdir=common.state_root() / 'sessions' / decide.view(rec)['session'])
        self.assertEqual(flowcmd.stop_flow(self.flow)['state'], 'stopping')
        self.assertEqual(self.step()['conductor'], 'quiet')  # its last pass ends the stop too
        self.assertEqual((flows.load_flow(self.flow)['state'], self.text()),
                         ('stopped', PLAN_TEXT))
        self.assertEqual(self.lines()[-1], (cid, 'refused', None, 'flow-stopping'))

    def test_a_damaged_decision_never_blocks_the_stop(self):
        self.started()
        for rec in self.plan_decisions():
            self.end_session(sdir=common.state_root() / 'sessions' / decide.view(rec)['session'])
        conductrec.update(self.flow, pid=None)
        with mock.patch.object(changerun, 'end_decisions',
                               side_effect=decide.DecisionError('unknown decision')):
            self.assertEqual(flowcmd.stop_flow(self.flow)['state'], 'stopped')

    def test_a_run_by_hand_takes_the_change_and_the_question_stays(self):
        q = self.question()
        sdir = self.make_session(self.flow, '20261210-120000-run-cccc', kind='run',
                                 target=PLAN_REL, repo=str(self.repo), argv=['ralphex', PLAN_REL],
                                 created=common.now() + 5)
        cid = self.add()
        self.steps(3)
        self.assertEqual((self.state_of(q['qid']), self.lines(), self.plan_decisions()),
                         ('open', [], []))
        self.choose(HERE)
        self.steps(2)  # the conductor follows that run, and its next pass stops it
        self.steps(1)
        self.assertEqual(self.story()['run_session'], sdir.name)
        self.assertEqual((self.entry()['phase'], self.entry()['session']), ('stopping', sdir.name))
        self.assertEqual(self.lines(), [(cid, 'applying', None, None)])

    def test_a_run_by_hand_in_the_batch_keeps_its_plan(self):
        [cid] = self.started()
        self.make_session(self.flow, '20261210-120000-run-cccc', kind='run', target=PLAN_REL,
                          repo=str(self.repo), argv=['ralphex', PLAN_REL],
                          created=common.now() + 5)
        self.write_plan(DONE_TASK)
        self.steps(1)
        self.assertEqual((self.text(), self.entry()['phase'], self.lines()),
                         (DONE_TASK, None, [(cid, 'applying', None, None)]))


class OutsidePlan(Changes, simple.SimpleCase):
    """`flow start --plan <file>` with a file of another folder: the change goes into that file."""

    def test_the_change_goes_into_the_file(self):
        path = self.given(path=Path(self.tmp.name) / 'elsewhere' / 'cache.md')
        self.step()
        cid = self.add()
        self.step()
        self.step()
        self.model(NEW_PLAN, path=path)
        self.step()
        self.assertEqual(self.lines()[-1], (cid, 'applied', 2, None))
        self.assertEqual(path.read_text(encoding='utf-8'), NEW_PLAN)


class QuestionKills(QuestionCase):
    """A kill in each part of the batch at the implement question: one decision and one line."""

    def assert_one(self, cid):
        self.assertEqual([line[1:3] for line in self.lines()],
                         [('applying', None), ('applied', 2)])
        self.assertEqual((len(self.plan_decisions()), self.text()), (1, NEW_PLAN))
        self.assertEqual(self.lines()[-1][0], cid)

    def test_a_kill_after_the_question_ended(self):
        old, cid = self.question(), self.add()
        self.steps(1)
        self.kill_on('question')  # before the record knows that the question ended
        self.killed()
        self.steps(3)
        self.model(NEW_PLAN)
        self.steps(1)
        self.assert_one(cid)
        self.assert_next_question(2, 'Redis')
        self.assertEqual(self.state_of(old['qid']), 'cancelled')

    def test_a_kill_after_the_start_of_the_decision(self):
        self.question()  # an older round gives an older decision of the same plan
        self.fix(self.revise(), PLAN_TEXT.replace('It is fast. ', ''))
        self.steps(1)
        cid, real = self.add(), changerun.start
        self.steps(1)

        def start(*args, **kwargs):
            real(*args, **kwargs)
            raise Killed
        with mock.patch.object(changerun, 'start', start):
            self.killed()
        self.assertEqual(self.entry()['refs'], {})
        self.steps(2)
        self.assertEqual(len(self.plan_decisions()), 2)  # the old one and the one of the change
        self.assertEqual(self.entry()['refs'][cid], decide.view(self.plan_decisions()[-1])['ref'])
        self.model(NEW_PLAN.replace('It is fast. ', ''))
        self.steps(1)
        self.assertEqual(self.lines()[-1], (cid, 'applied', 2, None))

    def test_a_kill_before_and_after_the_line(self):
        for name, patch in (('before', stop_at('change.revised')),
                            ('after', mock.patch.object(changerun, 'note', side_effect=Killed))):
            with self.subTest(name):
                if name == 'after':
                    self.setUp()
                [cid] = self.started()
                self.model(NEW_PLAN)
                with patch:
                    self.killed()
                self.steps(1)
                self.assert_one(cid)
                self.assert_next_question(1, 'Redis')

    def test_a_kill_before_and_after_the_plan_check_of_the_end(self):
        for name, target in (('before', conductsimple.conductstory), ('after', changerun)):
            with self.subTest(name):
                if name == 'after':
                    self.setUp()
                [cid] = self.started()
                self.model(NEW_PLAN)
                with mock.patch.object(
                        target, 'plan_verdict' if name == 'before' else 'release',
                        side_effect=Killed):
                    self.killed()
                self.assertEqual(self.entry()['phase'], 'committed')
                self.steps(1)
                self.assert_one(cid)
                self.assert_next_question(1, 'Redis')


class RunningCase(Changes, run_tests.RunCase):
    """The run of the flow is at work, and its first task is finished and committed."""

    def running(self, option=WORKTREE):
        run, self.where = self.to_run(option)
        if option == HERE:
            git(self.where, 'checkout', '-q', '-b', 'feature/cache')  # the runner does it
        self.write_plan(DONE_TASK, self.plan)
        (self.where / 'cache.py').write_text('cache = {}\n', encoding='utf-8')
        git(self.where, 'add', '-A')
        git(self.where, 'commit', '-qm', 'feat: add the cache')
        return run

    @property
    def plan(self):
        return self.where / PLAN_REL

    def inbox_of(self, run):
        return [common.read_json(p) for p in sorted((self.folder(run) / 'inbox').glob('*.json'))]

    def stops_after_task(self, run):
        """The supervisor takes the stop, and the run stops after its task."""
        sup = supervisor.Supervisor(self.folder(run))
        try:
            sup.process_inbox()
            sup.save()
        finally:
            sup.log.close()
        self.end_run(run, 'stopped', stopped_after='Task 1/1')

    def revising(self, option=WORKTREE):
        """The run stopped for one change, and its decision runs: the run and the change."""
        run = self.running(option)
        cid = self.add()
        self.steps(1)
        self.stops_after_task(run)
        self.steps(2)
        self.assertEqual(self.entry()['phase'], 'revising')
        return run, cid

    def commits(self):
        return [s for s in git(self.where, 'log', '--format=%s').splitlines()
                if s.startswith('docs(plan)')]

    def assert_applied_once(self, run, cid):
        """One decision, one commit, one resume, one last line."""
        self.assertEqual((len(self.plan_decisions()), self.commits(), len(self.runs)),
                         (1, [f'docs(plan): apply change request {self.flow}.{cid} to the flow'], 2))
        new = self.story()['run_session']
        self.assertEqual((self.meta(new)['restore_from'], self.lines()[-1]),
                         (run, (cid, 'applied', 2, None)))
        self.assertEqual([line[1] for line in self.lines()].count('applied'), 1)
        self.assertEqual((self.entry()['phase'], self.asks()), (None, []))
        return new


class Running(RunningCase):
    """A run at work: one stop after its task, the change in the plan, one resume."""

    def test_the_whole_path_in_a_new_worktree(self):
        run = self.running()
        base = git(self.repo, 'rev-parse', 'master')
        cid = self.add()
        self.steps(1)
        [message] = self.inbox_of(run)
        self.assertEqual((message['stop_after_task'], message['reason']),
                         (True, f'the run stops for the change requests {cid}'))
        self.assertEqual((self.entry()['phase'], self.entry()['session']), ('stopping', run))
        self.stops_after_task(run)
        self.steps(2)  # the stop is seen, then the decision starts
        [rec] = self.plan_decisions()
        self.assertEqual((rec['subject'], Path(rec['folder']).resolve()),
                         ({'story': SIMPLE, 'file': PLAN_REL}, self.where.resolve()))
        self.assertIn('is stopped after a task', self.newest_job())
        self.assertEqual(self.asks(), [])  # the batch stopped it: no `run-stopped` question
        self.model(REVISED, path=self.plan)
        self.steps(1)
        self.assertEqual(git(self.where, 'show', '--format=%s', '--name-only', 'HEAD').split('\n\n'),
                         [f'docs(plan): apply change request {self.flow}.{cid} to the flow',
                          PLAN_REL])
        self.assertEqual(self.lines()[-1], (cid, 'applying', 2, None))
        self.steps(1)
        new = self.assert_applied_once(run, cid)
        self.assertEqual((self.runs[1]['cwd'], self.runs[1]['target']), (str(self.where), PLAN_REL))
        self.assertEqual((git(self.repo, 'rev-parse', 'master'), len(self.worktrees())), (base, 1))
        self.assert_home()
        notes = self.notes()
        self.assertIn(f'the run {run} of the flow stops after its task', notes)
        self.assertIn(f'the run {new} of the flow goes on after its change requests', notes)
        self.assertFalse([n for n in notes if 'story' in n])
        self.steps(2)
        self.assertEqual((self.inbox_of(new), len(self.runs)), ([], 2))
        self.end_run(new)
        self.steps(1)
        self.assertEqual(self.story()['stage'], 'publish')

    def test_the_run_in_the_checkout(self):
        run, cid = self.revising(HERE)
        self.model(REVISED, path=self.plan)
        self.steps(2)
        self.assert_applied_once(run, cid)
        self.assertEqual(self.commits()[0], git(self.repo, 'log', '-1', '--format=%s'))

    def test_a_round_before_the_run_is_not_the_decision_of_the_change(self):
        self.question()
        self.fix(self.revise('Say what the reader is'), PLAN_TEXT + '\nA note.\n')
        self.steps(1)
        run, cid = self.revising()
        self.assertEqual(len(self.plan_decisions()), 2)
        self.assertIn(CHANGE, self.newest_job())
        self.model(REVISED, path=self.plan)
        self.steps(2)
        self.assertEqual(self.lines()[-1], (cid, 'applied', 2, None))
        self.assertEqual(self.meta(self.story()['run_session'])['restore_from'], run)

    def test_a_refused_change_resumes_the_run_with_the_old_plan(self):
        run, cid = self.revising()
        self.model(NEW_PLAN, path=self.plan)  # the finished task is open again
        self.steps(2)
        self.assertEqual(self.lines()[-1], (cid, 'refused', None, 'lost-work'))
        self.assertEqual((self.plan.read_text(encoding='utf-8'), self.commits()), (DONE_TASK, []))
        self.assertEqual(self.meta(self.story()['run_session'])['restore_from'], run)

    def test_a_run_that_the_user_resumes_in_the_revision_keeps_its_work(self):
        run, cid = self.revising()
        new = self.resume(run)
        ticked = REVISED.replace('- [ ]', '- [x]')
        self.write_plan(ticked, self.plan)
        self.steps(1)
        self.assertEqual((self.entry()['phase'], self.plan.read_text(encoding='utf-8')),
                         (None, ticked))
        self.steps(1)  # the change waits for the next stop, of the run that goes on
        self.assertEqual((self.entry()['phase'], self.entry()['session']), ('stopping', new))
        self.assertEqual(self.lines(), [(cid, 'applying', None, None)])
        self.assertEqual(len(self.inbox_of(new)), 1)

    def test_a_plan_that_is_gone_refuses_the_change(self):
        run = self.running()
        cid = self.add()
        self.steps(1)
        self.stops_after_task(run)
        self.plan.unlink()
        self.write_plan(PLAN_TEXT)  # a file in the checkout is not the plan of this run
        self.steps(2)
        self.assertEqual(self.lines()[-1], (cid, 'refused', None, 'plan-check'))
        self.assertEqual((self.plan_decisions(), (self.repo / PLAN_REL).read_text('utf-8')),
                         ([], PLAN_TEXT))

    def test_a_change_before_the_run_session_waits_for_it(self):
        self.place(WORKTREE)
        cid = self.add()
        with mock.patch.object(sessions, 'launch_session', side_effect=Killed('launch')):
            self.killed()  # the new-worktree journal is open
        self.assertEqual(changeapply.session_of(
            self.flow, SIMPLE, simplestory.step_of(self.info(), SIMPLE), self.story()).status,
            'starting')
        self.steps(1)
        self.assertEqual((self.lines(), self.plan_decisions()), ([], []))
        self.steps(1)
        self.assertEqual((self.lines(), self.entry()['session']),
                         ([(cid, 'applying', None, None)], self.story()['run_session']))

    def test_a_failed_run_and_a_run_that_the_user_stopped_keep_the_change_open(self):
        run = self.running()
        self.end_run(run, 'stopped')
        self.add()
        self.steps(2)
        self.assertEqual((self.lines(), self.story()['ask']['why']), ([], 'run-stopped'))
        new = self.resume(run)
        self.steps(2)
        self.assertEqual(self.entry()['session'], new)

    def test_a_run_that_ended_refuses_the_change(self):
        run = self.running()
        self.end_run(run)
        cid = self.add()
        self.steps(1)
        self.assertEqual(self.lines(), [(cid, 'refused', None, 'run-finished')])
        later = self.add()  # the stage `publish`
        self.steps(1)
        self.assertEqual(self.lines()[1:], [(later, 'refused', None, 'run-finished')])
        self.assertEqual(self.updates()[-1],
                         f'✗ Change {self.flow}.{later} · flow · refused: run-finished')

    def test_a_flow_stop_in_the_revision_puts_the_plan_back(self):
        run, cid = self.revising()
        self.write_plan(NO_TASKS, self.plan)
        self.edit_flow_json(self.flow, state='stopping')
        self.assertEqual(self.step()['conductor'], 'quiet')
        self.assertEqual((self.plan.read_text(encoding='utf-8'), self.entry()['phase']),
                         (DONE_TASK, None))
        self.assertEqual(self.lines()[-1], (cid, 'refused', None, 'flow-stopping'))


class RunKills(RunningCase):
    """A kill in each part of the batch of a running run."""

    def test_each_point_applies_the_change_once(self):
        for point in ('stop', 'change.revised', 'change.committed', 'change.resumed'):
            with self.subTest(point):
                if point != 'stop':
                    self.setUp()
                run = self.running()
                cid = self.add()
                if point == 'stop':
                    with mock.patch.object(control, 'stop_session', side_effect=Killed):
                        self.killed()
                self.steps(1)
                self.assertEqual(len(self.inbox_of(run)), 1)
                self.stops_after_task(run)
                self.steps(2)
                self.model(REVISED, path=self.plan)
                with stop_at(point):
                    for _ in range(0 if point == 'stop' else 2):
                        try:
                            self.step()
                        except Killed:
                            break
                os.chdir(self.repo)
                self.new_conductor()
                self.steps(3)
                self.assert_applied_once(run, cid)


class Published(RunningCase, run_tests.PublishCase):
    """The publish after a batch: the run is a resumed session now."""

    def published_after(self, option):
        run, cid = self.revising(option)
        self.model(REVISED, path=self.plan)
        self.steps(2)
        new = self.assert_applied_once(run, cid)
        self.write_plan(REVISED.replace('- [ ]', '- [x]'), self.plan)
        git(self.where, 'commit', '-qam', 'feat: Redis')
        self.end_run(new)
        self.steps(1)
        self.assert_done(self.step())
        [create] = self.created()
        opts = dict(zip(create[2::2], create[3::2]))
        self.assertEqual((opts['--head'], opts['--base'], opts['--title']),
                         ('feature/cache', 'master', 'Add the cache'))
        self.assertIn('| 2 | Redis | done |', opts['--body'])
        self.assertEqual(self.published, [new])

    def test_the_request_of_a_run_in_a_new_worktree(self):
        self.published_after(WORKTREE)

    def test_the_request_of_a_run_in_the_checkout(self):
        self.published_after(HERE)


class End(Changes, run_tests.PublishCase):
    """The end of the flow refuses each change that nothing can apply."""

    def test_a_change_that_comes_in_the_last_pass(self):
        self.ran()
        real, ids = publish.publish_run, []

        def publish_run(args):
            ids.append(self.add())
            return real(args)
        with mock.patch.object(publish, 'publish_run', publish_run):
            self.assert_done(self.step())
        self.assertEqual(self.lines(), [(ids[0], 'refused', None, 'story-merged')])
        [entry] = self.flow_entries(kind='change')
        self.assertIn('the flow is done', entry['reason'])
        self.assertEqual(changes.pending(self.flow), [])

    def test_a_change_after_the_end_is_refused_at_once(self):
        self.ran()
        self.assert_done(self.step())
        found = changes.add(self.flow, None, CHANGE)
        self.assertEqual((found['state'], found['reason']), ('refused', 'story-merged'))

    def test_a_flow_that_the_user_published_by_hand_refuses_the_change(self):
        run = self.ran()
        cid = self.add()
        self.by_hand(run)
        self.assertEqual(self.info()['state'], 'done')
        self.assertEqual(self.step()['conductor'], 'quiet')
        self.assertEqual(self.lines(), [(cid, 'refused', None, 'story-merged')])


if __name__ == '__main__':
    unittest.main()
