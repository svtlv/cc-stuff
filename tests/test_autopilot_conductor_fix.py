"""conductfix: the fix cycle of the end stages (Story 12), the events `ci-failed` and
`merge-conflict`.

The classes start no process. They call `conductfix.handle` in this process over the fixture of
test_autopilot_conductor_fail: a complex flow after `design start`, and the fake decision launch
with a fake `claude` on the program lookup (the test writes the end and the result.json of each
decision model by hand). The lookup of the checks is a fake too. The limit question of the caller
is a function that records its calls. `wake.deliver` refuses each call.
"""
import functools
from pathlib import Path
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)
from autopilot_driver import (  # noqa: E402
    ciwait, common, conductend, conductfix, conductprompt, conductrec, decide, decidejob, flows,
    questions)
import test_autopilot_conductor_fail as fail_tests  # noqa: E402  (no test runs twice)

CI, MERGE, FIXED, WAIT = conductfix.CI, conductfix.MERGE, conductfix.FIXED, conductfix.WAIT
USER, LATER = conductfix.USER, conductfix.LATER
Killed = fail_tests.story_tests.Killed
PR = 'https://github.com/o/r/pull/7'
RUN = '20261210-120000-run-s1'
RETRY, STOP = conductprompt.RETRY, conductprompt.STOP
ASK = 'Which side of the conflict is right?'


class FixCase(fail_tests.FailCase):
    """Story 1 after its run: its checks failed, or its merge stopped on a conflict."""

    def setUp(self):
        super().setUp()
        self.asks = []
        # the publish of the story is complete: a request, and the commit that it pushed
        flows.record_step(self.flow, '1', pr=PR, published_sha='sha-1')
        self.checks = {'result': 'failed', 'failed': 1, 'total': 2}
        for target, name, value in ((ciwait, 'look_up', lambda url, folder=None: self.checks),
                                    (ciwait, 'POLL_S', 0)):  # failed checks are final at once
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    # the call of the end stages -------------------------------------------------------------------

    def limit_question(self, why):
        """The question function of the caller; a test can give another result."""
        self.asks.append(why)

    def handle(self, event=CI, sid='1', gone=None):
        subject = {'story': sid, 'pr': PR} if event == CI else {'story': sid}
        facts = {'session': RUN, 'pr': PR, 'checks': {'failed': 2, 'total': 5},
                 'branch': 'epic/digest', 'worktree': '/wt/epic', 'conflicts': ['src/app.py']}
        return conductfix.handle(
            self.conductor, sid, self.story(sid), event, subject,
            functools.partial(conductfix.event_text, event, self.flow, sid, facts),
            self.limit_question, gone)

    def cycle(self, event=CI, sid='1'):
        return conductfix.entry_of(self.story(sid), event)

    def decisions(self, event=CI):
        """The refs of the decisions of the event in the flow, the oldest first."""
        root = decide.decisions_dir(self.flow)
        found = [common.read_json(d / 'decision.json') for d in root.iterdir()
                 if decide.ID_RE.fullmatch(d.name)] if root.is_dir() else []
        return [rec['ref'] for rec in sorted(found, key=lambda r: conductprompt.number(r['id']))
                if rec['event'] == event]

    # the outcomes of the model --------------------------------------------------------------------

    def first(self, event=CI, sid='1'):
        """The first attempt runs; its ref."""
        self.assertEqual(self.handle(event, sid), WAIT)
        return self.cycle(event, sid)['refs'][-1]

    def asks_user(self, ref, options=('Ours', 'Stop the story'), event=CI):
        """The decision of ref ends `asked`, and `handle` reads it; the question."""
        q = questions.add(self.flow, f'decision-{ref}', ASK, 'both sides changed the same rule',
                          'recovery', options=list(options), kind='choice', recommend=1)
        self.model_ends(ref, {'outcome': 'asked', 'qid': q['qid'], 'summary': 'ask the user'})
        self.assertEqual(self.handle(event), WAIT)
        self.assertEqual(self.decision(ref)['outcome'], 'asked')
        return q['qid']

    def gives_up(self, ref, then, event=CI):
        """The decision of ref gives up, and the user picks `then` in its driver question."""
        qid = self.model_gives_up(ref)
        self.assertEqual(self.handle(event), WAIT)  # its driver question waits
        self.assertEqual(self.cycle(event)['refs'][-1], ref)
        self.choose(qid, then)

    def two_attempts(self, event=CI):
        """Both attempts of the cycle give up, and the user wants one more try each time."""
        self.gives_up(self.first(event), RETRY, event)
        self.assertEqual(self.handle(event), WAIT)
        self.gives_up(self.cycle(event)['refs'][-1], RETRY, event)

    def merge_by_hand(self, sid='1'):
        """What `design merge` writes for a merged story."""
        with flows.edit_flow(self.flow) as info:
            info['steps'][sid].update(state='done', merged_sha='abc123')
            info['steps'][sid].pop('conflicts', None)


class Starts(FixCase):
    """The first attempt of an event, and its job."""

    def test_failed_checks_start_one_decision(self):
        ref = self.first()
        rec = self.decision(ref)
        self.assertEqual((rec['event'], rec['subject'], rec['story'], rec['state']),
                         ('ci-failed', {'story': '1', 'pr': PR}, '1', 'running'))
        self.assertEqual(self.cycle(), {'refs': [ref], 'answered': False, 'answer': None,
                                        'base': 0, 'exhausted': False})
        self.assertEqual((self.handle(), self.handle()), (WAIT, WAIT))  # it runs
        self.assertEqual((self.decisions(), len(self.launch.calls)), ([ref], 1))
        [entry] = self.flow_entries(kind='note', decision=ref, reason='fix attempt 1 of 2')
        self.assertEqual(entry['text'], f'decision {ref} handles the event ci-failed of story 1')
        self.assertEqual(self.asks, [])

    def test_the_job_of_failed_checks_has_its_facts_its_rules_and_publish(self):
        job = self.job(self.first())
        for part in ('This is fix attempt 1 of 2 for story 1', f'pull request {PR} failed (2 of '
                     '5 checks).', f'AP publish {RUN} --step 1.', '## The Skill Text',
                     str(decidejob.skill_path()), f'"{common.SCRIPT}" publish`'):
            with self.subTest(part=part):
                self.assertIn(part, job)
        self.assertNotIn('design merge', job)
        self.assertNotIn('The answer:', job)

    def test_the_job_of_a_conflict_has_its_files_its_rules_publish_and_the_merge(self):
        ref = self.first(MERGE)
        self.assertEqual(self.decision(ref)['subject'], {'story': '1'})
        job = self.job(ref)
        for part in ('merge of the story into epic/digest stopped on a conflict', '- src/app.py',
                     f'AP publish {RUN} --step 1.', 'go to /wt/epic and merge the story: '
                     f'AP design merge 1 --flow {self.flow}.', '## The Skill Text',
                     f'"{common.SCRIPT}" publish`', f'"{common.SCRIPT}" design merge`'):
            with self.subTest(part=part):
                self.assertIn(part, job)

    def test_each_event_and_each_story_has_its_own_cycle(self):
        refs = [self.first(), self.first(MERGE), self.first(MERGE, '3')]
        self.assertEqual(len(set(refs)), 3)
        self.assertEqual([self.cycle(CI)['refs'], self.cycle(MERGE)['refs'],
                          self.cycle(MERGE, '3')['refs']], [[ref] for ref in refs])
        self.assertEqual(self.cycle(CI, '3')['refs'], [])

    def test_a_quiet_flow_starts_nothing_and_moves_nothing(self):
        for state in flows.QUIET_STATES:
            with self.subTest(state=state):
                self.edit_flow_json(self.flow, state=state)
                self.assertEqual(self.handle(), WAIT)
                self.assertEqual((self.decisions(), self.asks), ([], []))
        self.edit_flow_json(self.flow, state='active')
        ref = self.first()
        self.model_ends(ref, {'outcome': 'gave-up', 'summary': 'no fix found'})
        self.edit_flow_json(self.flow, state='stopping')
        self.assertEqual(self.handle(), WAIT)
        self.assertEqual((self.decision(ref)['state'], len(self.launch.calls)), ('running', 1))

    def test_a_flow_that_stops_before_the_start_gets_no_decision(self):
        def stops(flow):  # after the first look of `handle` at the flow
            self.edit_flow_json(flow, state='stopping')
            return 0
        with mock.patch.object(decide, 'flow_starts', stops):
            self.assertEqual(self.handle(), WAIT)
        self.assertEqual((self.decisions(), self.cycle()['refs'], self.asks), ([], [], []))
        self.assertEqual(self.launch.calls, [])


class Fixed(FixCase):
    """`fixed`: the driver checked the real state."""

    def test_checks_that_pass_give_fixed_and_start_nothing_more(self):
        ref = self.first()
        self.checks = {'result': 'passed'}
        self.model_ends(ref, {'outcome': 'fixed', 'summary': 'fixed the test'})
        self.assertEqual((self.handle(), self.handle()), (FIXED, FIXED))  # also after a kill
        self.assertEqual((self.decisions(), self.cycle()['refs']), ([ref], [ref]))

    def test_checks_that_still_run_wait(self):
        ref = self.first()
        self.model_ends(ref, {'outcome': 'fixed', 'summary': 'fixed the test'})
        self.checks = {'result': 'pending'}
        self.assertEqual(self.handle(), WAIT)
        self.assertEqual(self.decision(ref)['state'], 'checking')
        self.checks = {'result': 'passed'}
        self.assertEqual(self.handle(), FIXED)

    def test_a_fix_that_the_state_refutes_is_a_used_attempt_with_no_question(self):
        for event, problem in ((CI, 'checks'), (MERGE, 'no-merge')):
            with self.subTest(event=event):
                self.asks.clear()
                for count in (1, 2):
                    ref = self.first(event) if count == 1 else self.cycle(event)['refs'][-1]
                    self.model_ends(ref, {'outcome': 'fixed', 'summary': 'fixed it'})
                    self.assertEqual(self.handle(event), WAIT)
                    rec = self.decision(ref)
                    self.assertEqual((rec['outcome'], rec['problem'], rec['driver_question']),
                                     ('gave-up', problem, None))
                self.assertEqual((len(self.decisions(event)), self.asks), (2, [event]))

    def test_checks_that_need_the_user_start_no_attempt_and_ask_nothing(self):
        for result in ('manual', 'closed'):
            with self.subTest(result=result):
                conductfix.renew(self.flow, '1', CI)
                ref, count = self.first(), len(self.decisions())
                self.checks = {'result': result}
                self.model_ends(ref, {'outcome': 'fixed', 'summary': 'fixed the test'})
                self.assertEqual((self.handle(), self.handle()), (USER, USER))
                rec = self.decision(ref)
                self.assertEqual((rec['outcome'], rec['problem'], rec['driver_question']),
                                 ('gave-up', result, None))
                self.assertEqual((len(self.decisions()), self.asks), (count, []))

    def test_try_the_decision_again_sees_checks_that_need_the_user(self):
        ref = self.first()
        self.gives_up(ref, RETRY)
        self.checks = {'result': 'manual'}  # a fix of the user, with a manual job
        self.assertEqual(self.handle(), USER)
        self.assertEqual((self.decisions(), self.asks), ([ref], []))

    def slow_checks(self, ref, result):
        """The model of ref fixed it, and its checks have no result after CHECK_WAIT_S."""
        self.checks = result
        self.model_ends(ref, {'outcome': 'fixed', 'summary': 'fixed the test'})
        self.assertEqual(self.handle(), WAIT)
        flow, did = decide.parse_ref(ref)
        rec = decide.read_record(flow, did)
        rec['starts'][-1]['end'] -= decidejob.CHECK_WAIT_S + 1
        decide.save(rec)

    def test_checks_with_no_result_go_back_to_the_ci_wait_and_use_no_attempt(self):
        for result, problem in (({'result': 'pending'}, 'pending'), (None, 'lookup')):
            with self.subTest(problem=problem):
                conductfix.renew(self.flow, '1', CI)
                conductrec.update_story(self.flow, '1', ci={'url': PR, 't': common.now() - 9,
                                                            'checks': {'result': 'failed'}})
                ref, count = self.first(), len(self.decisions())
                self.slow_checks(ref, result)
                self.assertEqual((self.handle(), self.handle()), (LATER, LATER))  # after a kill
                rec = self.decision(ref)
                self.assertEqual((rec['outcome'], rec['problem'], rec['driver_question']),
                                 ('gave-up', problem, None))
                self.assertEqual((len(self.decisions()), self.asks), (count, []))
                # the caller read the checks again, and now they failed: the next attempt
                conductrec.update_story(self.flow, '1', ci={'url': PR, 't': common.now(),
                                                            'checks': {'result': 'failed'}})
                self.assertEqual(self.handle(), WAIT)
                self.assertEqual((len(self.decisions()), self.asks), (count + 1, []))
                self.assertIn('fix attempt 2 of 2', self.job(self.cycle()['refs'][-1]))

    def test_a_cause_that_is_gone_starts_no_attempt_and_asks_no_limit_question(self):
        gone = mock.Mock(return_value=True)
        self.assertEqual(self.handle(MERGE, gone=gone), FIXED)
        self.assertEqual((self.decisions(MERGE), self.asks), ([], []))
        for count in (1, 2):
            with self.subTest(attempts=count):
                ref = self.first(MERGE) if count == 1 else self.cycle(MERGE)['refs'][-1]
                gone.reset_mock()
                self.assertEqual(self.handle(MERGE, gone=gone), WAIT)
                gone.assert_not_called()  # the model runs: no lookup in each pass
                self.model_ends(ref, {'outcome': 'fixed', 'summary': 'fixed it'})
                self.assertEqual(self.handle(MERGE, gone=gone), FIXED)
                self.assertEqual((len(self.decisions(MERGE)), self.asks), (count, []))
                gone.return_value = False
                self.assertEqual(self.handle(MERGE, gone=gone), WAIT)
                gone.return_value = True
        self.assertEqual(self.asks, [MERGE])

    def test_a_stop_answer_wins_over_a_cause_that_is_gone(self):
        self.choose(self.asks_user(self.first(MERGE), event=MERGE), 'Stop the story')
        self.assertEqual(self.handle(MERGE, gone=lambda: True)['conductor'], 'stopped')

    def test_the_checks_of_a_fix_get_one_lookup_each_poll_time(self):
        ref, seen = self.first(), []

        def look_up(url, folder=None):
            seen.append(url)
            return {'result': 'pending'}

        self.model_ends(ref, {'outcome': 'fixed', 'summary': 'fixed the test'})
        with mock.patch.object(ciwait, 'look_up', look_up), \
                mock.patch.object(ciwait, 'POLL_S', 60):
            for _ in range(5):
                self.assertEqual(self.handle(), WAIT)
            self.assertEqual(seen, [PR])
            flow, did = decide.parse_ref(ref)
            rec = decide.read_record(flow, did)
            decide.save(dict(rec, checked=rec['checked'] - 60))
            self.handle()
        self.assertEqual(seen, [PR, PR])

    def test_a_merged_story_gives_fixed(self):
        ref = self.first(MERGE)
        self.merge_by_hand()
        self.model_ends(ref, {'outcome': 'fixed', 'summary': 'resolved and merged'})
        self.assertEqual(self.handle(MERGE), FIXED)
        self.assertEqual(self.decisions(MERGE), [ref])


class Asked(FixCase):
    """`asked`: the queue question waits, and its answer goes into the next attempt."""

    def test_the_answer_starts_one_follow_up_that_holds_it(self):
        for event in (CI, MERGE):
            with self.subTest(event=event):
                ref = self.first(event)
                qid = self.asks_user(ref, event=event)
                self.assertEqual(self.handle(event), WAIT)
                self.assertEqual(self.decisions(event), [ref])  # the question waits
                self.choose(qid, 'Ours')
                self.assertEqual((self.handle(event), self.handle(event)), (WAIT, WAIT))
                entry = self.cycle(event)
                self.assertEqual((len(entry['refs']), entry['answered'], entry['answer']),
                                 (2, True, [ASK, 'Ours']))
                job = self.job(entry['refs'][-1])
                for part in ('fix attempt 2 of 2', f'The last decision asked: {ASK}',
                             'The answer: Ours', 'Apply this answer.'):
                    self.assertIn(part, job)
                self.assertEqual(self.asks, [])

    def test_a_stop_answer_runs_the_stop_path(self):
        ref = self.first(MERGE)
        self.choose(self.asks_user(ref, event=MERGE), 'Stop the story')
        out = self.handle(MERGE)
        self.assertEqual(out['conductor'], 'stopped')
        self.assertIn(f'of decision {ref}: Stop the story', out['reason'])
        self.assertEqual((self.record()['state'], self.decisions(MERGE)), ('stopped', [ref]))

    def test_the_answer_at_the_limit_goes_into_the_new_cycle(self):
        self.choose(self.asks_user(self.first()), 'Ours')
        self.handle()
        second = self.cycle()['refs'][-1]
        self.choose(self.asks_user(second, options=('Theirs', 'Stop the story')), 'Theirs')
        self.assertEqual(self.handle(), WAIT)
        entry = self.cycle()
        self.assertEqual((self.asks, entry['exhausted'], entry['answered'], entry['answer']),
                         ([CI], True, False, [ASK, 'Theirs']))
        conductfix.renew(self.flow, '1', CI)
        self.assertEqual(self.handle(), WAIT)
        entry = self.cycle()
        self.assertEqual((len(entry['refs']), entry['answered']), (3, True))
        self.assertIn('The answer: Theirs', self.job(entry['refs'][-1]))

    def test_a_cancelled_question_gives_the_limit_question_and_try_again_starts_one(self):
        ref = self.first()
        questions.cancel(self.flow, 'not needed', qid=self.asks_user(ref))
        self.assertEqual(self.handle(), WAIT)
        self.assertEqual((self.asks, self.decisions()), ([CI], [ref]))
        conductfix.renew(self.flow, '1', CI)
        self.assertEqual(self.handle(), WAIT)  # no second limit question for the same answer
        self.assertEqual((self.asks, len(self.decisions())), ([CI], 2))


class GaveUp(FixCase):
    """`gave-up`: its driver question waits."""

    def test_try_the_decision_again_starts_the_next_attempt(self):
        ref = self.first()
        self.gives_up(ref, RETRY)
        self.assertEqual((self.handle(), self.handle()), (WAIT, WAIT))
        [first, second] = self.cycle()['refs']
        self.assertEqual((first, self.decisions()), (ref, [first, second]))
        self.assertIn('fix attempt 2 of 2', self.job(second))

    def test_stop_the_story_runs_the_stop_path(self):
        for event in (CI, MERGE):
            with self.subTest(event=event):
                self.edit_flow_json(self.flow, state='active')
                self.gives_up(self.first(event), STOP, event)
                out = self.handle(event)
                self.assertEqual((out['conductor'], out['reason']),
                                 ('stopped', f'{event} decision stopped'))
                self.assertEqual(len(self.decisions(event)), 1)


class Limits(FixCase):
    """Two attempts, then the limit question; `renew` starts a new cycle."""

    def test_two_attempts_then_the_limit_question(self):
        for event in (CI, MERGE):
            with self.subTest(event=event):
                self.asks.clear()
                self.two_attempts(event)
                self.assertEqual(self.handle(event), WAIT)
                self.assertEqual((self.asks, len(self.decisions(event))), ([event], 2))
                self.assertTrue(self.cycle(event)['exhausted'])
                [entry] = self.flow_entries(
                    kind='note', text=f'no fix attempt is left for the event {event} of story 1')
                self.assertEqual(entry['reason'], 'the 2 fix attempts of this cycle are used')

    def test_a_cycle_is_idle_before_its_first_attempt_and_at_its_limit_only(self):
        self.assertTrue(conductfix.idle(self.story('1')))
        self.assertEqual(self.handle(), WAIT)  # the first attempt runs
        self.assertFalse(conductfix.idle(self.story('1')))
        self.two_attempts(CI)
        self.assertEqual(self.handle(), WAIT)  # the limit
        self.assertTrue(conductfix.idle(self.story('1')))

    def test_a_kill_before_the_limit_question_asks_it_in_the_next_pass(self):
        self.two_attempts()
        with mock.patch.object(self, 'limit_question', side_effect=Killed('ask')):
            with self.assertRaises(Killed):
                self.handle()
        self.assertEqual(self.handle(), WAIT)
        self.assertEqual((self.asks, len(self.decisions())), ([CI], 2))
        self.assertEqual(len(self.flow_entries(  # the cycle ended once
            kind='note', text='no fix attempt is left for the event ci-failed of story 1')), 1)

    def test_the_result_of_the_question_function_goes_to_the_caller(self):
        self.two_attempts()
        quiet = {'conductor': 'quiet'}
        with mock.patch.object(self, 'limit_question', return_value=quiet):
            self.assertEqual((self.handle(), self.handle()), (quiet, quiet))

    def test_renew_starts_a_new_cycle_of_two_that_takes_no_old_decision(self):
        self.two_attempts()
        self.handle()
        old = self.decisions()
        first = conductfix.renew(self.flow, '1', CI)
        self.assertEqual(conductfix.renew(self.flow, '1', CI), first)  # a kill runs it again
        self.assertEqual((first['refs'], first['base'], first['exhausted']), (old, 2, False))
        new = self.first()
        self.assertNotIn(new, old)
        self.assertIn('fix attempt 1 of 2', self.job(new))
        self.gives_up(new, RETRY)
        self.handle()
        self.assertEqual((len(self.decisions()), self.asks), (4, [CI]))
        self.gives_up(self.cycle()['refs'][-1], RETRY)
        self.handle()
        self.assertEqual((len(self.decisions()), self.asks), (4, [CI, CI]))

    def test_a_story_that_is_queued_again_takes_no_old_decision(self):
        old = self.first()  # it still runs
        conductrec.update_story(self.flow, '1', **conductend.renewed(self.story('1')))
        new = self.first()
        self.assertNotEqual(new, old)
        self.assertEqual((self.cycle()['refs'], self.cycle()['base']), ([old, new], 1))

    def test_a_spent_flow_budget_gives_the_limit_question_and_no_decision(self):
        with mock.patch.object(decidejob, 'MAX_FLOW_STARTS', 0):
            self.assertEqual(self.handle(), WAIT)
        self.assertEqual((self.asks, self.decisions(), self.launch.calls), ([CI], [], []))
        [entry] = self.flow_entries(
            kind='note', text='no fix attempt is left for the event ci-failed of story 1')
        self.assertEqual(entry['reason'], 'the flow budget of 0 decision starts is spent')
        conductfix.renew(self.flow, '1', CI)  # the budget is free again
        self.assertEqual(self.handle(), WAIT)
        self.assertEqual(len(self.decisions()), 1)


class Kills(FixCase):
    """A kill between the start of a decision and the write of the record."""

    def killed(self, event=CI):
        with mock.patch.object(conductfix, 'save', side_effect=Killed('save')):
            with self.assertRaises(Killed):
                self.handle(event)

    def restart(self):
        """A new conductor object, as after a kill."""
        self.conductor.leases.close()
        self.conductor = fail_tests.story_tests.conductor_tests.conductor.Conductor(
            self.flow, 'watchdog')
        self.addCleanup(self.conductor.leases.close)

    def test_the_first_start_is_found_again(self):
        self.killed()
        self.assertEqual(self.cycle()['refs'], [])
        self.restart()
        self.assertEqual(self.handle(), WAIT)
        self.assertEqual((self.cycle()['refs'], len(self.launch.calls)), (self.decisions(), 1))
        self.assertEqual(len(self.decisions()), 1)

    def test_a_follow_up_is_found_again_with_its_answer(self):
        self.choose(self.asks_user(self.first(MERGE), event=MERGE), 'Ours')
        self.killed(MERGE)
        self.restart()
        self.assertEqual(self.handle(MERGE), WAIT)
        entry = self.cycle(MERGE)
        self.assertEqual((entry['refs'], entry['answered']), (self.decisions(MERGE), True))
        self.assertEqual(len(entry['refs']), 2)

    def test_the_first_start_of_a_new_cycle_is_found_again(self):
        self.two_attempts()
        self.handle()
        conductfix.renew(self.flow, '1', CI)
        self.killed()
        self.restart()
        self.assertEqual(self.handle(), WAIT)
        self.assertEqual(self.cycle()['refs'], self.decisions())
        self.assertEqual((len(self.decisions()), self.cycle()['base']), (3, 2))


class Texts(unittest.TestCase):
    """event_text: the facts of the event, with their bounds."""

    def test_no_count_of_failed_checks_is_left_out(self):  # GitLab gives no count
        text = conductfix.event_text(CI, 'f1', '2', {'session': RUN, 'pr': PR, 'checks': None}, 1)
        self.assertIn(f'The checks of its pull request {PR} failed.\n', text)

    def test_the_conflict_files_are_bounded(self):
        files = [f'src/{n}-{"x" * 400}.py' for n in range(conductfix.MAX_FILES + 5)]
        text = conductfix.event_text(MERGE, 'f1', '2', {
            'session': RUN, 'branch': 'epic/a', 'worktree': '/wt', 'conflicts': files}, 2)
        lines = [line for line in text.splitlines() if line.startswith('- ')]
        self.assertEqual((len(lines), lines[-1]), (conductfix.MAX_FILES + 1, '- and 5 more'))
        self.assertIn(f'conflict files ({len(files)}):', text)
        self.assertTrue(all(len(line) <= conductprompt.TEXT_CHARS + 2 for line in lines))

    def test_the_answer_is_one_bounded_line(self):
        text = conductfix.event_text(CI, 'f1', '2', {'session': RUN, 'pr': PR}, 2,
                                     ['Which\nfix?', 'a\nb' + 'c' * 1000])
        self.assertIn('The last decision asked: Which fix?\nThe answer: a bc', text)
        self.assertLess(len(text), 1200)


if __name__ == '__main__':
    unittest.main()
