"""conductfail: the failed runs of the story stages (Story 11).

The classes start no process. They call `conductstory.advance` in this process over the fixture of
test_autopilot_conductor_story: a complex flow after `design start`, fake starts of the story
stages, and the fake decision launch with a fake `claude` on the program lookup (the test writes
the end and the result.json of each decision model by hand). `wake.deliver` refuses each call.
"""
import json
from pathlib import Path
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)
from autopilot_driver import (  # noqa: E402
    common, conductfail, conductheal, conductrec, conductstory, decide, decidejob, flows,
    questions, runcmd, simplestory)
import test_autopilot_conductor_story as story_tests  # noqa: E402  (no test runs twice)

REVIEW_LIMIT = {'status': 'failed', 'phase': 'external review',
                'limit': {'handled_by': 'agent', 'tool': 'codex', 'resets': 'Jan 2, 09:00'}}
OTHER_LIMIT = {'status': 'failed', 'phase': 'implementing tasks',
               'limit': {'handled_by': 'agent', 'tool': 'claude', 'resets': 'Jan 2, 09:00'}}


class FailCase(story_tests.StoryCase):
    """A story whose run ended failed, and the fake decision model."""

    def fail_run(self, sid='1', **fields):
        """Advance story sid to its run, then the run ends failed."""
        run = self.to_run(sid)
        fields = fields or {'status': 'failed'}
        self.end(run, **dict(fields, last_error='the runner exited with code 1'))
        return run

    def entry(self, session, sid='1'):
        return conductfail.entry_of(self.story(sid), session)

    def refs(self, session, sid='1'):
        return self.entry(session, sid)['refs']

    def run_failed(self):
        root = decide.decisions_dir(self.flow)
        found = [common.read_json(d / 'decision.json') for d in sorted(root.iterdir())
                 if decide.ID_RE.fullmatch(d.name)] if root.is_dir() else []
        return [rec for rec in found if rec.get('event') == conductfail.EVENT]

    def job(self, ref):
        return Path(self.decision(ref)['job']).read_text(encoding='utf-8')

    def model_ends(self, ref, result):
        """The decision model of ref ends with result (its result.json)."""
        view = self.decision(ref)
        sdir = self.folder(view['session'])
        common.write_json(sdir / 'state.json',
                          dict(common.read_json(sdir / 'state.json'), status='done'))
        decide.result_file(self.flow, view['id']).write_text(json.dumps(result),
                                                             encoding='utf-8')

    def model_asks(self, ref, options=('Resume after the reset', 'Stop the story')):
        """The model adds a critical question with a recommendation and ends `asked`."""
        q = questions.add(self.flow, f'decision-{ref}', 'Resume the run of story 1 at the reset?',
                          'the reset is far away', 'recovery', options=list(options),
                          kind='choice', recommend=1)
        self.model_ends(ref, {'outcome': 'asked', 'qid': q['qid'], 'summary': 'ask the user'})
        return q

    def model_gives_up(self, ref):
        """Each start of the decision ends `gave-up`: decide retries once, then it settles with
        its driver question."""
        for _ in range(decidejob.MAX_STARTS):
            if self.decision(ref)['state'] == 'settled':
                break
            self.model_ends(ref, {'outcome': 'gave-up', 'summary': 'no fix found'})
            decide.advance(ref)
        view = self.decision(ref)
        self.assertEqual((view['state'], view['outcome']), ('settled', 'gave-up'))
        return view['driver_question']

    def choose(self, qid, option):
        q = next(q for q in flows.flow_questions(self.flow) if q['qid'] == qid)
        questions.answer(qid, choice=q['options'].index(option) + 1)

    def fail_asks(self):
        return [q for q in self.story_asks() if 'no decision start is left' in q['question']]

    def budget_asks(self):
        return [q for q in self.story_asks() if 'the flow has no decision start' in q['question']]


class Decisions(FailCase):
    """A failed run gets one `run-failed` decision; its outcome decides what comes next."""

    def test_a_failed_run_starts_one_decision(self):
        run = self.fail_run()
        self.assertIsNone(self.advance())
        [ref] = self.refs(run)
        rec = self.decision(ref)
        self.assertEqual((rec['event'], rec['subject'], rec['story']),
                         ('run-failed', {'story': '1', 'session': run}, '1'))
        job = self.job(ref)
        self.assertIn(f'The run session {run} of story 1 ended failed.', job)
        self.assertIn('Its last error: the runner exited with code 1', job)
        self.advance()
        self.advance()
        self.assertEqual((self.refs(run), len(self.run_failed()), len(self.launch.calls)),
                         ([ref], 1, 1))
        self.assertEqual(self.story_asks(), [])

    def test_a_kill_after_the_start_starts_no_second_decision(self):
        run = self.fail_run()
        real = conductfail.save
        with mock.patch.object(conductfail, 'save', side_effect=story_tests.Killed('save')):
            with self.assertRaises(story_tests.Killed):
                self.advance()
        self.assertEqual(self.refs(run), [])
        with mock.patch.object(conductfail, 'save', real):
            self.advance()
        self.assertEqual((len(self.refs(run)), len(self.run_failed())), (1, 1))

    def test_fixed_the_conductor_follows_the_resumed_run(self):
        run = self.fail_run()
        self.advance()
        [ref] = self.refs(run)
        new = self.resume(run, 'run')  # the model ran AP resume
        self.model_ends(ref, {'outcome': 'fixed', 'summary': 'resumed the run'})
        self.advance()
        self.assertEqual(self.story('1')['run_session'], new)
        self.assertEqual(self.decision(ref)['outcome'], 'fixed')  # catch_up settled it
        self.end(new)
        self.advance()
        self.assertEqual(self.story('1')['stage'], 'ran')
        self.assertEqual((len(self.run_failed()), len(self.runs)), (1, 1))

    def test_a_new_run_of_the_story_is_followed_too(self):
        run = self.fail_run()
        new = self.session(self.new_id('run', '1'), 'run', '1', self.worktree('1'))
        self.advance()
        self.assertEqual(self.story('1')['run_session'], new)
        self.assertEqual(self.run_failed(), [])

    def test_a_resumed_run_that_fails_again_gets_its_own_decision(self):
        run = self.fail_run()
        self.advance()
        new = self.resume(run, 'run')
        self.model_ends(self.refs(run)[0], {'outcome': 'fixed', 'summary': 'resumed'})
        self.advance()
        self.end(new, status='failed')
        self.advance()
        self.assertEqual((len(self.refs(run)), len(self.refs(new))), (1, 1))
        self.assertEqual([r['subject']['session'] for r in self.run_failed()], [run, new])


class SimpleFlow(FailCase):
    """Story 15: the failed run of a SIMPLE flow, whose sessions have no `step`."""

    SID = simplestory.SIMPLE_ID

    def setUp(self):
        super().setUp()
        with flows.edit_flow(self.flow) as info:
            info.update(kind='simple', steps={}, design=None)
        self.run_id = self.session(self.new_id('run', None), 'run', None, self.repo)
        conductrec.update_story(self.flow, self.SID, stage='run', run_session=self.run_id)

    def handle(self):
        """`conductfail.handle` for the failed run, as a stage of the flow calls it."""
        def refuse(*args):
            raise AssertionError(f'no question and no new run: {args}')
        return conductfail.handle(self.conductor, self.SID, self.story(self.SID), self.run_id,
                                  conductstory.state_of(self.run_id), refuse, refuse)

    def test_a_failed_run_gets_one_decision_and_its_resume_is_found(self):
        self.end(self.run_id, status='failed', last_error='the runner exited with code 1')
        self.session(self.new_id('run', '1'), 'run', '1', self.repo)  # a run of another kind
        self.assertIsNone(conductfail.newer_run(self.flow, self.SID, self.run_id))
        self.assertIsNone(self.handle())
        self.assertIsNone(self.handle())
        [ref] = self.refs(self.run_id, self.SID)
        rec = self.decision(ref)
        self.assertEqual((rec['event'], rec['subject'], rec['folder']), (
            conductfail.EVENT, {'story': self.SID, 'session': self.run_id},
            str(self.repo.resolve())))
        self.assertEqual(len(self.run_failed()), 1)
        new = self.resume(self.run_id, 'run')  # the model ran AP resume
        self.assertEqual(conductfail.newer_run(self.flow, self.SID, self.run_id), new)
        self.model_ends(ref, {'outcome': 'fixed', 'summary': 'resumed the run'})
        self.assertIsNone(self.handle())
        self.assertEqual((self.decision(ref)['state'], self.decision(ref)['outcome']),
                         ('settled', 'fixed'))

    def test_a_run_with_no_step_is_no_run_of_a_story(self):
        self.assertIsNone(conductfail.newer_run(self.flow, '1', self.run_id))
        later = self.session(self.new_id('run', None), 'run', None, self.repo)
        self.assertIsNone(conductfail.newer_run(self.flow, '1', self.run_id))
        self.assertEqual(conductfail.newer_run(self.flow, self.SID, self.run_id), later)

    def test_the_finders_of_the_plan_and_run_sessions(self):
        """The design session of the fixture has a mode: it is no plan session of the flow."""
        self.assertEqual(conductheal.plan_sessions(self.flow, self.SID), [])
        plan = self.session(self.new_id('plan', None), 'plan', None, self.repo)
        self.session(self.new_id('plan', '1'), 'plan', '1', self.repo)
        self.session(self.new_id('plan', None), 'plan', None, self.repo, mode='review')
        self.resume(plan, 'plan')  # the first session of the chain names it
        self.assertEqual(conductheal.plan_sessions(self.flow, self.SID), [plan])
        self.assertEqual(conductheal.plan_sessions(self.flow, self.SID, [plan]), [])
        self.assertEqual(conductheal.old_runs(self.flow, self.SID), [self.run_id])
        self.assertEqual(conductheal.old_runs(self.flow, '1'), [])
        self.end(self.run_id)
        self.assertEqual(conductheal.old_runs(self.flow, self.SID), [])


class Asked(FailCase):
    """`asked`: the queue question waits; its answer starts one follow-up decision."""

    def asked(self):
        """The decision of the failed run asks the user; the conductor sees its outcome."""
        run = self.fail_run()
        self.advance()
        [ref] = self.refs(run)
        q = self.model_asks(ref)
        self.advance()
        self.assertEqual(self.decision(ref)['outcome'], 'asked')
        return run, ref, q

    def test_the_question_waits_and_its_answer_starts_one_follow_up(self):
        run, ref, q = self.asked()
        self.advance()
        self.advance()
        self.assertEqual(self.refs(run), [ref])  # the question waits for the user
        self.choose(q['qid'], 'Resume after the reset')
        self.advance()
        [_, new] = self.refs(run)
        entry = self.entry(run)
        self.assertEqual((entry['answered'], entry['answer']),
                         (True, ['Resume the run of story 1 at the reset?',
                                 'Resume after the reset']))
        job = self.job(new)
        self.assertIn('The last decision asked: Resume the run of story 1 at the reset?', job)
        self.assertIn('The answer: Resume after the reset', job)
        self.assertIn('Apply this answer', job)
        # a restart of the conductor starts no second follow-up
        self.conductor.leases.close()
        self.conductor = story_tests.conductor_tests.conductor.Conductor(self.flow, 'watchdog')
        self.addCleanup(self.conductor.leases.close)
        self.advance()
        self.assertEqual((len(self.refs(run)), len(self.run_failed())), (2, 2))

    def test_a_kill_before_the_record_write_finds_the_follow_up(self):
        run, ref, q = self.asked()
        self.choose(q['qid'], 'Resume after the reset')
        real = conductfail.save
        with mock.patch.object(conductfail, 'save', side_effect=story_tests.Killed('save')):
            with self.assertRaises(story_tests.Killed):
                self.advance()
        with mock.patch.object(conductfail, 'save', real):
            self.advance()
        self.assertEqual((len(self.refs(run)), len(self.run_failed())), (2, 2))

    def test_a_stop_answer_runs_the_stop_path_and_starts_no_decision(self):
        run, ref, q = self.asked()
        self.choose(q['qid'], 'Stop the story')
        out = self.advance()
        self.assertEqual(out['conductor'], 'stopped')
        self.assertEqual(self.record()['state'], 'stopped')
        self.assertEqual(len(self.run_failed()), 1)

    def test_the_follow_up_asks_again_then_the_driver_question_and_try_again(self):
        run, ref, q = self.asked()
        self.choose(q['qid'], 'Resume after the reset')
        self.advance()
        follow = self.refs(run)[1]
        q2 = self.model_asks(follow)
        self.advance()
        self.choose(q2['qid'], 'Resume after the reset')
        self.advance()
        [ask] = self.fail_asks()
        self.assertEqual(ask['question'],
                         f'The run {run} of story 1 of flow {self.flow} failed, and no decision '
                         'start is left for it. Stop the flow, or try again?')
        self.assertEqual(ask['options'], ['Stop the flow', 'Try again'])
        self.advance()
        self.assertEqual((len(self.fail_asks()), len(self.run_failed())), (1, 2))
        self.choose(ask['qid'], 'Try again')
        self.advance()  # the answer: one more start is allowed
        self.assertTrue(self.entry(run)['grant'])
        self.advance()
        self.assertEqual((len(self.refs(run)), self.entry(run)['grant']), (3, False))


class GaveUp(FailCase):
    """`gave-up`: its driver question; one retry, then the driver question of the story."""

    def test_try_the_decision_again_starts_one_more_then_the_story_asks(self):
        run = self.fail_run()
        self.advance()
        [ref] = self.refs(run)
        qid = self.model_gives_up(ref)
        self.advance()
        self.assertEqual(self.refs(run), [ref])  # its driver question waits
        self.choose(qid, 'Try the decision again')
        self.advance()
        [_, second] = self.refs(run)
        self.assertEqual(self.entry(run)['retried'], 1)
        qid2 = self.model_gives_up(second)
        self.choose(qid2, 'Try the decision again')
        self.advance()
        self.assertEqual(len(self.refs(run)), 2)  # the retry is used
        [ask] = self.fail_asks()
        self.choose(ask['qid'], 'Try again')
        self.advance()
        self.advance()
        self.assertEqual(len(self.refs(run)), 3)

    def test_stop_the_story_runs_the_stop_path(self):
        run = self.fail_run()
        self.advance()
        qid = self.model_gives_up(self.refs(run)[0])
        self.choose(qid, 'Stop the story')
        self.assertEqual(self.advance()['conductor'], 'stopped')
        self.assertEqual(self.record()['stop_reason'], conductfail.STOP_REASON)

    def test_stop_the_flow_of_the_story_question_runs_the_stop_path(self):
        self.fail_run()
        with mock.patch.object(decidejob, 'MAX_FLOW_STARTS', 0):
            self.advance()
        [ask] = self.budget_asks()
        self.choose(ask['qid'], 'Stop the flow')
        self.assertEqual(self.advance()['conductor'], 'stopped')

    def test_a_spent_flow_budget_gives_the_driver_question_and_no_decision(self):
        run = self.fail_run()
        with mock.patch.object(decidejob, 'MAX_FLOW_STARTS', 0):
            self.advance()
            self.advance()
            [ask] = self.budget_asks()
            self.assertEqual(ask['options'], [conductstory.STOP_FLOW, conductstory.RESUMED])
            self.assertIn(f'AP resume {run}', ask['question'])
            self.assertEqual((self.run_failed(), self.launch.calls), ([], []))
            entry = self.flow_entries(
                kind='note', text=f'no decision start is left for the failed run {run} of '
                                  'story 1')
            self.assertEqual(len(entry), 1)
            self.choose(ask['qid'], conductstory.RESUMED)  # but the run was not resumed
            self.advance()
            self.advance()  # still no budget: one new question, no loop
            self.advance()
            asks = self.budget_asks()
            self.assertEqual([q['state'] for q in asks], ['answered', 'open'])
        self.assertEqual(self.run_failed(), [])

    def test_a_spent_flow_budget_follows_the_run_that_the_user_resumed(self):
        run = self.fail_run()
        with mock.patch.object(decidejob, 'MAX_FLOW_STARTS', 0):
            self.advance()
            [ask] = self.budget_asks()
            new = self.resume(run, 'run')  # AP resume of the user
            self.choose(ask['qid'], conductstory.RESUMED)
            self.advance()
            self.advance()
        self.assertEqual(self.story('1')['run_session'], new)
        self.assertIsNone(self.story('1')['ask'])
        self.assertEqual(len(self.budget_asks()), 1)
        self.assertEqual(self.run_failed(), [])

    def test_a_replaced_failed_run_cancels_the_open_driver_question(self):
        run = self.fail_run()
        self.advance()
        qid = self.model_gives_up(self.refs(run)[0])
        self.resume(run, 'run')  # the user resumed it
        self.advance()
        q = next(q for q in flows.flow_questions(self.flow) if q['qid'] == qid)
        self.assertEqual(q['state'], 'cancelled')


class LimitRule(FailCase):
    """A long limit in the external review: `rule: skip-review` starts the run again with no
    external review; with no rule, or for a limit of another kind, `run-failed`."""

    def rule(self, text='rule: skip-review'):
        common.log_decision(common.flow_dir(self.flow), kind='decision', by='user', text=text)

    def test_the_rule_starts_the_run_again_with_no_external_review(self):
        run = self.fail_run(**REVIEW_LIMIT)
        self.rule()
        cli = []
        real = self.fake_run

        def fake_run(flow, sid, plan, cli_args=(), max_restarts=5):
            cli.append(list(cli_args))
            return real(flow, sid, plan, cli_args, max_restarts)
        with mock.patch.object(story_tests.runcmd, 'start_run', fake_run):
            self.advance()
        self.assertEqual(cli, [[conductfail.NO_REVIEW]])
        story = self.story('1')
        new = story['run_session']
        self.assertNotEqual(new, run)
        self.assertEqual(story['limit_rule'], new)
        self.assertEqual(self.run_failed(), [])
        [entry] = self.flow_entries(kind='decision', by='autopilot', session=new)
        self.assertEqual(entry['reason'], 'rule: skip-review (a rule of the user)')
        self.assertIn(f'the run {run} of story 1 failed on a long usage limit', entry['text'])
        # the run of the rule fails the same way: no second restart, a decision now
        self.end(new, **REVIEW_LIMIT)
        self.advance()
        self.assertEqual(len(self.runs), 2)
        self.assertEqual([r['subject']['session'] for r in self.run_failed()], [new])

    def test_the_flag_of_the_rule_replaces_the_flag_of_the_flow(self):
        self.assertEqual(runcmd.with_flags(
            ['--x', '--external-review-tool', 'codex', '--external-review-tool=custom', '--y'],
            [conductfail.NO_REVIEW]), ['--x', '--y', conductfail.NO_REVIEW])

    def test_no_rule_starts_run_failed(self):
        run = self.fail_run(**REVIEW_LIMIT)
        self.rule('rule: skip-review off')
        self.advance()
        [rec] = self.run_failed()
        self.assertEqual(rec['subject']['session'], run)
        self.assertEqual(len(self.runs), 1)
        self.assertIn('long usage limit in the external review', self.job(rec['ref']))

    def test_a_long_limit_of_another_kind_starts_run_failed(self):
        run = self.fail_run(**OTHER_LIMIT)
        self.rule()  # the rule is for the external review only
        self.advance()
        [rec] = self.run_failed()
        job = self.job(rec['ref'])
        self.assertIn('It stopped on a long usage limit in the run (resets: Jan 2, 09:00).', job)
        self.assertIn('the recommendation `resume after the reset`', job)
        self.assertIn('Never wait in the model.', job)
        self.assertEqual(len(self.runs), 1)

    def test_a_failed_restart_gives_the_run_start_question(self):
        self.fail_run(**REVIEW_LIMIT)
        self.rule()

        def refuse(*args, **kwargs):
            common.die('the setup gate refuses the run')
        with mock.patch.object(story_tests.runcmd, 'start_run', refuse), \
                story_tests.contextlib.redirect_stdout(story_tests.io.StringIO()):
            self.advance()
        [q] = self.story_asks()
        self.assertIn('could not start the run of story 1', q['question'])
        self.assertIsNone(self.story('1')['limit_rule'])


if __name__ == '__main__':
    unittest.main()
