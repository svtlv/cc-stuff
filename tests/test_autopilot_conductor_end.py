"""conductend: the end stages of a story in the conductor (Story 12): publish, CI, fix, merge and
cleanup, then the epic pull request and the end of the flow.

The classes start no conductor process. They make the passes of the conductor in this process over
the fixture of test_autopilot_conductor_fail: a complex flow after `design start`, fake starts of
the story stages, and the fake decision launch with a fake `claude` on the program lookup.
`publish.publish_run`, `epicmerge.merge_step` and `steps.publish_epic` are fakes that write
`flow.json` as the real ones do. The checks come from a fake `gh` on a temporary PATH. The fixture
removes the test-only variable AUTOPILOT_END_STAGES, so the end stages run. `wake.deliver` records
each call: there must be none.
"""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)
from autopilot_driver import (  # noqa: E402
    ciwait, common, conductend, conductfix, conductprompt, conductpush, conductrec, control,
    decide, epicmerge, flowdone, flows, publish, questions, remotes, steps, wake)
from test_autopilot import python_tool  # noqa: E402
import test_autopilot_conductor_fail as fail_tests  # noqa: E402  (no test runs twice)
import test_autopilot_handoff as handoff_tests  # noqa: E402  (the fake gh)

CI, MERGE = conductend.CI, conductend.MERGE
RETRY, STOP = conductprompt.RETRY, conductprompt.STOP
STOP_FLOW, TRY_AGAIN = conductend.STOP_FLOW, conductend.TRY_AGAIN
Killed = fail_tests.story_tests.Killed
run_check = handoff_tests.run_check
EPIC = {'branch': 'epic/digest', 'worktree': '/wt/epic', 'remote': 'origin'}
FILES = ['src/app.py', 'src/secret-name.py']
NO_GH = 'pushed only: install and log in to gh to open the pull request'
EPIC_PR = 'https://github.com/o/r/pull/99'


def request(sid, n=0):
    return f'https://github.com/o/r/pull/{n or 10 + int(sid)}'


class EndCase(fail_tests.FailCase):
    """The end stages are on; story 1 can go from its run to its merge."""

    def setUp(self):
        super().setUp()
        self.publishes, self.merges, self.epics = [], [], []
        self.epic_results = []  # what the next calls of `design publish` do instead
        self.publish_results, self.merge_results = [], []  # what the next calls do instead
        self.conflicts = {}   # story id: the conflict files of the commit in `conflict_of`
        self.epic_on_remote = ''  # what Git reads there; None: it cannot read the remote
        self.has_gh = True
        self.kept = []        # the reasons that keep a story worktree
        fakebin = Path(self.tmp.name) / 'ci-bin'
        fakebin.mkdir()
        python_tool(fakebin / 'gh', handoff_tests.FAKE_CHECKS)
        self.calls_file = Path(self.tmp.name) / 'ci-calls.jsonl'
        self.answer_file = Path(self.tmp.name) / 'ci-answer'
        self.deliver = mock.Mock()  # a mock that records: a caught error would hide a call
        for patcher in (
                mock.patch.dict(os.environ, {
                    'PATH': f"{fakebin}{os.pathsep}{os.environ['PATH']}",
                    'FAKE_CI_CALLS': str(self.calls_file),
                    'FAKE_CI_ANSWER': str(self.answer_file)}),
                mock.patch.object(ciwait, 'POLL_S', 0),       # each pass makes a lookup
                mock.patch.object(ciwait, 'NO_CHECKS_S', 0),  # no checks is a result at once
                mock.patch.object(publish, 'publish_run', self.fake_publish_run),
                mock.patch.object(epicmerge, 'merge_step', self.fake_merge_step),
                mock.patch.object(steps, 'publish_epic', self.fake_publish_epic),
                mock.patch.object(remotes, 'remote_sha', self.fake_remote_sha),
                mock.patch.object(wake, 'deliver', self.deliver),
                mock.patch.object(sys, 'stdout', io.StringIO())):  # the log of the conductor
            patcher.start()
            self.addCleanup(patcher.stop)
        os.environ.pop(conductend.SWITCH)  # the patch of os.environ puts it back
        self.edit_flow_json(self.flow, epic=EPIC)
        conductrec.update(self.flow, stage='stories', step='stories', state='running')
        self.checks_pass()

    def tearDown(self):
        self.deliver.assert_not_called()
        super().tearDown()

    # the fake gh --------------------------------------------------------------------------------

    def checks(self, *rows, state='OPEN'):
        self.answer_file.write_text(json.dumps({'state': state, 'statusCheckRollup': list(rows)}))

    def checks_pass(self):
        self.checks(run_check('SUCCESS'))

    def checks_fail(self):
        self.checks(run_check('FAILURE'), run_check('SUCCESS'))

    def checks_run(self):
        self.checks(run_check(status='IN_PROGRESS'))

    def lookups(self):
        return len(self.calls_file.read_text().splitlines()) if self.calls_file.exists() else 0

    # the fakes of the two commands --------------------------------------------------------------

    def tip(self, sid, wt):
        """The commit that a publish of the story pushes: the tip of its branch, or a new name."""
        if (Path(wt) / '.git').exists():
            return self.git(wt, 'rev-parse', 'HEAD')
        return f'sha-{sid}-{len(self.publishes)}'

    def fake_publish_run(self, args):
        """`AP publish`: the pushed commit, the request and the run session go to flow.json."""
        sid, wt = args.step, Path.cwd()
        self.publishes.append((sid, args.session, wt.resolve()))
        if self.publish_results:
            return self.publish_results.pop(0)()
        pr = request(sid) if self.has_gh else None
        flows.record_step(
            self.flow, sid, published_sha=self.tip(sid, wt), pr=pr, published_status='done',
            published_session=args.session, pr_skipped=None if pr else publish.NO_TOOL,
            drop=('pr_skipped',) if pr else ('pr',))
        common.emit({'step': sid, 'pushed': True, 'pr': pr and {'url': pr},
                     'skipped': None if pr else NO_GH})

    def fake_remote_sha(self, folder, remote, branch):
        """The commit of a story branch on the remote: what the last publish pushed."""
        if branch == EPIC['branch']:
            return self.epic_on_remote
        [step] = [s for s in flows.load_flow(self.flow)['steps'].values()
                  if s.get('branch') == branch]
        return step.get('published_sha') or ''

    def clean(self, sid):
        """The cleanup of a merged story: it is complete, or `self.kept` says why not."""
        if not self.kept:
            flows.record_step(self.flow, sid, cleaned=True, worktree_removed=True)
        return {'removed': not self.kept, 'done': not self.kept, 'kept': list(self.kept)}

    def fake_merge_step(self, flow, sid, expect=None, expect_pr=None):
        """`AP design merge`: the merge of the published commit, its conflict or its cleanup."""
        step = flows.load_flow(flow)['steps'][sid]
        if step['state'] != 'done' and ((expect and step.get('published_sha') != expect)
                                        or (expect_pr and step.get('pr') != expect_pr)):
            raise epicmerge.CommitChanged('the published commit is not the checked one')
        self.merges.append((sid, step.get('published_sha'), step['state'], Path.cwd().resolve()))
        if self.merge_results:
            return self.merge_results.pop(0)()
        if step['state'] == 'done':
            return {'merged': True, 'state': 'done', 'already': True, 'cleanup': self.clean(sid)}
        files, sha = self.conflicts.get(sid), step['published_sha']
        if files:
            del self.conflicts[sid]  # a new commit resolves it
            flows.set_step(flow, sid, 'blocked', reason='merge conflict',
                           extra={'conflicts': files, 'conflict_sha': sha})
            return {'merged': False, 'state': 'blocked', 'conflicts': files}
        with flows.edit_flow(flow) as info:
            info['steps'][sid].update(state='done', merged_sha=f'merged-{sha}',
                                      merged_at=common.now())
            for key in ('conflicts', 'conflict_sha', 'manual_block'):
                info['steps'][sid].pop(key, None)
            flows.free_dependents(info['steps'], sid)
        return {'merged': True, 'state': 'done', 'cleanup': self.clean(sid),
                'ready': flows.ready_steps(flows.load_flow(flow))}

    def fake_publish_epic(self, flow, body=None, title=None):
        """`AP design publish`: the request goes to flow.json, and a flow with no live session and
        every story done is done."""
        self.epics.append(body)
        if self.epic_results:
            return self.epic_results.pop(0)()
        if not self.has_gh:
            return {'pr': None, 'skipped': NO_GH, 'flow_done': False}
        with flows.edit_flow(flow) as info:
            info['epic'].update(pr=EPIC_PR, published_at=common.now())
            done = flowdone.close_epic(info)
        return {'pr': {'url': EPIC_PR, 'created': True}, 'skipped': None, 'flow_done': done}

    # helpers ------------------------------------------------------------------------------------

    @staticmethod
    def git(cwd, *args):
        return subprocess.run(['git', *args], cwd=cwd, check=True, capture_output=True,
                              text=True).stdout.strip()

    def commit(self, sid, name='a.txt'):
        """A commit on the branch of story sid in its worktree (a real repository now)."""
        wt = self.worktree(sid)
        if not (wt / '.git').exists():
            self.git(wt, 'init', '-q')
            self.git(wt, 'checkout', '-q', '-b', self.step_info(sid)['branch'])
        (wt / name).write_text(name, encoding='utf-8')
        self.git(wt, 'add', name)
        self.git(wt, 'commit', '-qm', name)
        return self.git(wt, 'rev-parse', 'HEAD')

    def story(self, sid='1'):
        return super().story(sid)

    def step_info(self, sid='1'):
        return flows.load_flow(self.flow)['steps'][sid]

    def stage(self, sid='1'):
        return self.story(sid)['stage']

    def ran(self, sid='1'):
        """Story sid with a done run: the stage `ran`; its run session."""
        run = self.to_run(sid)
        self.end(run)
        self.advance()
        self.assertEqual(self.stage(sid), 'ran')
        return run

    def to_ci(self, sid='1'):
        run = self.ran(sid)
        self.advance()
        self.assertEqual(self.stage(sid), 'ci')
        return run

    def to_merge(self, sid='1'):
        """Story sid in the stage `merge`, with checks that passed."""
        run = self.to_ci(sid)
        self.advance()
        self.assertEqual(self.stage(sid), 'merge')
        return run

    def only_story_1(self):
        """The other stories ended: the end of story 1 is the end of the flow."""
        flows.set_step(self.flow, '3', 'failed', reason='by hand')
        flows.set_step(self.flow, '2', 'blocked', reason='by hand')

    def others_merged(self):
        """The other stories are merged and each live session ended: story 1 is the last one."""
        self.set_done(self.flow, '2', '3')
        for session in conductend.live_sessions(self.flow):  # the design and the plan of story 3
            self.end(session)

    def restart(self):
        """A new conductor object, as after a kill."""
        self.conductor.leases.close()
        self.conductor = fail_tests.story_tests.conductor_tests.conductor.Conductor(
            self.flow, 'watchdog')
        self.addCleanup(self.conductor.leases.close)

    def notes(self, text):
        return self.flow_entries(kind='note', text=text)

    def network_off(self, readable=False):
        """The network to the remote of the epic is off inside this context. readable: only its
        address does not answer (a jump host), and Git reads the remote."""
        at = (self.tmp.name, 'origin', 'https://github.com/o/r.git')
        off = contextlib.ExitStack()
        off.enter_context(mock.patch.dict(os.environ, {'AUTOPILOT_NET_CHECK': 'off'}))
        off.enter_context(mock.patch.object(conductpush, 'epic_remote', return_value=at))
        off.enter_context(mock.patch.object(self, 'epic_on_remote', 'tip' if readable else None))
        return off

    def cycle(self, event, sid='1'):
        return conductfix.entry_of(self.story(sid), event)

    def newest(self, event, sid='1'):
        """The ref of the newest decision in the cycle of the event."""
        return self.cycle(event, sid)['refs'][-1]

    def asked(self, why, sid='1'):
        """The open question `why` of story sid: it is the question of the story record."""
        ask = self.story(sid)['ask']
        self.assertEqual(ask and ask['why'], why)
        [q] = [q for q in flows.flow_questions(self.flow) if q['qid'] == ask['qid']]
        self.assertTrue(flows.unanswered(q))
        self.assertEqual(
            (q['from'], q['decision'], q['options'], q['recommend']['summary']),
            ('driver', 'recovery', [STOP_FLOW, TRY_AGAIN], STOP_FLOW))
        return q

    def open_questions(self):
        return [q for q in flows.flow_questions(self.flow) if flows.unanswered(q)]

    def model_asks_user(self, event, options=('Ours', 'Stop the story')):
        """The model of the newest decision of the event adds a critical question; its qid."""
        ref = self.newest(event)
        q = questions.add(self.flow, f'decision-{ref}', 'Which side is right?', 'both changed it',
                          'recovery', options=list(options), kind='choice', recommend=1)
        self.model_ends(ref, {'outcome': 'asked', 'qid': q['qid'], 'summary': 'ask the user'})
        self.assertIsNone(self.advance())
        self.assertEqual(self.decision(ref)['outcome'], 'asked')
        return q['qid']

    def decisions(self, event):
        root = decide.decisions_dir(self.flow)
        found = [common.read_json(d / 'decision.json') for d in root.iterdir()
                 if decide.ID_RE.fullmatch(d.name)] if root.is_dir() else []
        return [rec['ref'] for rec in found if rec['event'] == event]


class Publishes(EndCase):
    """The stage `ran`: one publish of the run, and the question of a refused one."""

    def test_a_lost_network_asks_nothing_and_the_publish_runs_again(self):
        self.ran()
        self.publish_results = [lambda: common.die('git push failed')] * 2
        with self.network_off():
            for count in (1, 2):
                self.assertIsNone(self.advance())
                self.assertEqual((self.stage(), self.story()['ask'], self.open_questions(),
                                  len(self.publishes)), ('ran', None, [], count))
        text = 'the network is off: the conductor tries the publish of story 1 again'
        [note] = self.notes(text)  # one note for the whole outage, and it names the problem
        self.assertIn('git push failed', note['reason'])
        self.advance()
        self.assertEqual((self.stage(), len(self.publishes)), ('ci', 3))


class Checks(EndCase):
    """The stage `ci`: failed checks, and the results that need the user."""

    def fail_checks(self):
        """Story 1 waits for the first `ci-failed` decision; its ref."""
        self.to_ci()
        self.checks_fail()
        self.assertIsNone(self.advance())
        self.assertEqual(self.stage(), 'ci')
        return self.newest(CI)

    def fixed(self, ref):
        """The model commits a fix, publishes it again, and the new checks pass."""
        with decide.in_folder(self.worktree('1')):
            publish.publish_run(mock.Mock(step='1', session=self.story()['run_session']))
        self.checks_pass()
        self.model_ends(ref, {'outcome': 'fixed', 'summary': 'fixed the test'})

    def test_the_retry_of_a_gave_up_decision_merges_only_the_commit_that_it_checked(self):
        ref = self.fail_checks()
        qid = self.model_gives_up(ref)
        self.advance()
        checked = self.step_info()['published_sha']
        self.checks_pass()
        real = ciwait.look_up

        def look_up(*args, **kwargs):
            found = real(*args, **kwargs)
            flows.record_step(self.flow, '1', published_sha='sha-1-later')  # a publish meanwhile
            return found

        self.choose(qid, RETRY)
        with mock.patch.object(ciwait, 'look_up', side_effect=look_up):
            self.advance()
        self.assertEqual(self.decision(ref)['sha'], checked)
        self.assertEqual((self.stage(), self.story()['ci']['sha']), ('merge', checked))
        self.advance()  # the merge refuses the commit that nobody checked
        self.assertEqual((self.stage(), self.story()['ci']['sha'], self.merges),
                         ('ci', 'sha-1-later', []))

    def test_a_result_that_needs_the_user_asks_and_try_again_reads_the_checks_again(self):
        broken = {'state': 'OPEN', 'statusCheckRollup': 'broken'}  # no list: a failed lookup
        self.to_ci()
        for result in ('closed', 'unknown', 'manual'):
            with self.subTest(result=result):
                if result == 'closed':
                    self.checks(state='CLOSED')
                elif result == 'unknown':
                    self.answer_file.write_text(json.dumps(broken))
                seen = mock.patch.object(ciwait, 'look_up', return_value={'result': 'manual'}) \
                    if result == 'manual' else mock.patch.object(ciwait, 'MAX_ERRORS', 1)
                with seen:
                    self.assertIsNone(self.advance())
                q = self.asked('ci-other')
                self.assertEqual(q['question'], 'The checks of the pull request of story 1 of '
                                 f'flow {self.flow} ended with the result `{result}`. Stop the '
                                 'flow, or try again?')
                lookups = self.lookups()
                self.assertIsNone(self.advance())
                self.assertEqual((self.stage(), self.lookups()), ('ci', lookups))  # it waits
                self.checks_run()
                self.answer(q, TRY_AGAIN)
                self.advance()
                self.assertIsNone(self.story()['ci']['checks'])
                self.advance()
                self.assertEqual((self.lookups(), self.open_questions()), (lookups + 1, []))
        self.assertEqual((self.decisions(CI), self.merges), ([], []))


class Merges(EndCase):
    """The stage `merge`: the merge, its conflict and the cleanup of a merged story."""

    def conflict(self):
        """The merge of story 1 stopped on a conflict: its first decision runs; its ref."""
        self.to_merge()
        self.conflicts['1'] = FILES
        self.assertIsNone(self.advance())
        self.assertEqual((self.stage(), self.states()['1'], len(self.merges)),
                         ('merge', 'blocked', 1))
        return self.newest(MERGE)

    def model_merges(self):
        """The model resolves the conflict, publishes and runs `design merge`; it still runs, so its
        live session keeps the story worktree."""
        self.kept = ['a live session works in it']
        with decide.in_folder(self.worktree('1')):
            publish.publish_run(mock.Mock(step='1', session=self.story()['run_session']))
        epicmerge.merge_step(self.flow, '1')
        self.assertEqual(self.states()['1'], 'done')

    def test_a_conflict_goes_on_when_the_epic_has_an_early_draft_request(self):
        self.only_story_1()
        self.edit_flow_json(self.flow, epic={**EPIC, 'pr': EPIC_PR, 'published_at': 1})
        ref = self.conflict()
        info = flows.load_flow(self.flow)
        # the watchdog starts a lost conductor again
        self.assertIsNotNone(conductrec.pending(self.flow, flowdone.flow_finished(info), info))
        qid = self.model_asks_user(MERGE)
        self.restart()
        self.choose(qid, 'Ours')
        self.advance()
        self.assertEqual(len(self.decisions(MERGE)), 2)
        self.model_merges()
        self.kept = []
        self.model_ends(self.newest(MERGE), {'outcome': 'fixed', 'summary': 'merged'})
        self.conductor.step()
        self.assertEqual((self.states()['1'], self.stage()), ('done', 'ended'))
        self.assertNotEqual(self.newest(MERGE), ref)

    def test_a_requeue_waits_for_a_model_that_cannot_be_stopped(self):
        self.conflict()
        flows.set_step(self.flow, '1', 'queued')
        with mock.patch.object(control, 'stop_session', side_effect=flows.FlowError('busy')):
            self.advance()
            self.assertEqual(self.stage(), 'merge')  # no new plan next to the old model
        self.advance()
        self.assertEqual(self.stage(), 'plan')


class Kills(EndCase):
    """A kill in each end stage: the next conductor does no publish, merge, decision or epic
    publish a second time. The kill is a `BaseException`, so no code of the driver catches it."""

    def killed_after(self, target, name):
        """One pass in which target.name does its whole effect, and the kill comes before its
        caller writes the result into the record; then a new conductor."""
        real = getattr(target, name)

        def call(*args, **kwargs):
            real(*args, **kwargs)
            raise Killed(name)
        with mock.patch.object(target, name, call), self.assertRaises(Killed):
            self.step()
        self.restart()

    def test_a_kill_in_the_epic_publish_with_a_live_session_opens_one_request(self):
        self.to_merge()
        self.others_merged()
        live = self.session('20261210-230000-run-live', 'run', '3', self.repo)
        self.step()
        self.killed_after(steps, 'publish_epic')
        self.assertEqual((self.stage(), self.record()['epic']), ('ended', None))
        self.assertEqual(flows.load_flow(self.flow)['state'], 'active')
        self.assertIsNone(self.step())  # the request is open: only the end of the flow is left
        self.end(live)
        self.assertEqual(self.step(), {'flow': self.flow, 'conductor': 'done'})
        self.assertEqual((len(self.epics), self.record()['epic']),
                         (1, {'pr': EPIC_PR, 'ask': None}))


class NewerRun(EndCase):
    """A newer run of the story replaces the work of the end stages."""

    def test_a_fix_whose_checks_still_run_does_not_hold_the_new_run(self):
        self.to_ci()
        self.checks_fail()
        self.advance()
        ref = self.newest(CI)
        self.checks_run()
        self.model_ends(ref, {'outcome': 'fixed', 'summary': 'fixed the test'})
        self.advance()
        self.assertEqual(self.decision(ref)['state'], 'checking')
        new = self.resume(self.story()['run_session'], 'run')
        self.advance()
        self.assertEqual((self.stage(), self.story()['run_session'], self.stops), ('run', new, []))


class Epic(EndCase):
    """The epic pull request after the last merge, and the end of the flow."""

    def last_story(self):
        """Story 1 can merge, and the other stories are merged: each session ended."""
        self.to_merge()
        self.others_merged()

    def live(self):
        """A session of the flow that still runs: `flowdone.close` refuses."""
        return self.session('20261210-230000-run-live', 'run', '3', self.repo)

    def step(self):
        return self.conductor.step()

    def merge_last(self):
        """The merge of the last story, then the pass that ends it and publishes the epic."""
        self.assertIsNone(self.step())
        self.assertEqual((self.states()['1'], self.epics), ('done', []))
        return self.step()

    def flow_state(self):
        return flows.load_flow(self.flow)['state']

    def is_done(self, out):
        self.assertEqual(out, {'flow': self.flow, 'conductor': 'done'})
        self.assertEqual((self.record()['state'], self.flow_state()), ('done', 'done'))
        self.assertEqual(self.open_questions(), [])

    def goes_on(self):
        """The record and the flow are open, and the watchdog starts a lost conductor again."""
        info = flows.load_flow(self.flow)
        self.assertEqual((self.record()['state'], info['state']), ('running', 'active'))
        self.assertIsNotNone(conductrec.pending(self.flow, flowdone.flow_finished(info), info))

    def epic_asked(self, why):
        """The open question of the epic step: it is in the field `epic`, not in `ask`."""
        rec = self.record()
        self.assertEqual((rec['epic']['ask']['why'], rec['ask']), (why, None))
        [q] = self.open_questions()
        self.assertEqual((q['qid'], q['from'], q['decision'], q['question']),
                         (rec['epic']['ask']['qid'], 'driver', 'recovery',
                          conductend.epic_text(why, self.flow)))
        self.assertEqual(q['options'], conductend.EPIC_ASKS[why][0])
        self.assertEqual(q['recommend']['summary'], q['options'][0])
        self.goes_on()
        return q

    def refused(self):
        raise flows.FlowError('the base branch secret-base is not on origin')

    def test_a_refused_publish_asks_and_try_again_publishes_again(self):
        self.last_story()
        self.epic_results = [self.refused, lambda: common.die('a lock is held')]
        self.assertIsNone(self.merge_last())
        q = self.epic_asked('epic-publish')
        self.assertNotIn('secret-base', json.dumps(q))
        self.assertIsNone(self.record()['epic']['pr'])
        self.assertIsNone(self.step())
        self.assertEqual(len(self.epics), 1)  # it waits
        self.answer(q, TRY_AGAIN)
        self.assertIsNone(self.step())
        self.assertIsNone(self.record()['epic']['ask'])
        self.assertIsNone(self.step())
        self.answer(self.epic_asked('epic-publish'), TRY_AGAIN)
        self.step()
        self.is_done(self.step())
        self.assertEqual(len(self.epics), 3)
        self.assertIn('secret-base',
                      self.notes('the conductor could not publish the epic')[0]['reason'])


if __name__ == '__main__':
    unittest.main()
