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
import socket
import subprocess
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)
from autopilot_driver import (  # noqa: E402
    changeapply, ciwait, common, conductci, conductend, conductfix, conductprompt, conductpush, conductrec,
    control, decide, decidejob, epicmerge, flowdone, flows, flowtext, flowwatch, journal, publish,
    questions, remotes, steps, wake)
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

    def two_attempts(self, event):
        """Both attempts of the cycle give up, and the user wants one more try each time."""
        for _ in range(conductfix.ATTEMPTS):
            self.choose(self.model_gives_up(self.newest(event)), RETRY)
            self.assertIsNone(self.advance())

    def decisions(self, event):
        root = decide.decisions_dir(self.flow)
        found = [common.read_json(d / 'decision.json') for d in root.iterdir()
                 if decide.ID_RE.fullmatch(d.name)] if root.is_dir() else []
        return [rec['ref'] for rec in found if rec['event'] == event]


class Passes(EndCase):
    """A story with a done run goes to its merge with no worker and no chat."""

    def test_publish_ci_and_merge_then_the_dependent_story_starts(self):
        self.checks_run()
        run = self.ran()
        wt = self.worktree('1').resolve()
        self.assertEqual((self.publishes, self.merges), ([], []))
        self.assertIsNone(self.advance())  # one step in a pass
        self.assertEqual((self.stage(), self.publishes), ('ci', [('1', run, wt)]))
        ci = self.story()['ci']
        self.assertEqual((ci['url'], ci['checks'], self.lookups()), (request('1'), None, 0))
        for _ in range(2):  # the checks run
            self.assertIsNone(self.advance())
            self.assertEqual(self.stage(), 'ci')
        self.assertEqual(self.story()['ci']['t'], ci['t'])
        self.checks_pass()
        self.assertIsNone(self.advance())
        self.assertEqual((self.stage(), self.merges), ('merge', []))
        self.assertNotIn('2', self.record()['stories'])
        self.assertIsNone(self.advance())
        [(sid, sha, state, where)] = self.merges
        self.assertEqual((sid, sha, state), ('1', 'sha-1-1', 'running'))
        self.assertNotEqual(where, wt)  # the cleanup removes the story worktree
        self.assertEqual((self.states()['1'], self.states()['2']), ('done', 'queued'))
        self.assertIsNone(self.advance())
        self.assertEqual((self.stage(), self.stage('2')), ('ended', 'plan'))
        self.assertEqual((len(self.publishes), len(self.merges)), (1, 1))
        self.assertEqual(set(flows.load_flow(self.flow).get('workers') or {}) - {'driver'}, set())
        self.assertEqual((self.open_questions(), self.launch.calls), ([], []))
        [entry] = self.notes('the conductor merged story 1')
        self.assertIn('2', entry['reason'])
        self.assertEqual(len(self.notes(
            'story 1 is done: the conductor ends its stages')), 1)

    def test_a_merged_request_and_a_request_with_no_checks_can_merge(self):
        self.to_ci()
        for rows, state in (([], 'OPEN'), ([], 'MERGED')):
            with self.subTest(state=state):
                conductrec.update_story(self.flow, '1', stage='ci', ci=conductci.new(request('1')))
                self.checks(*rows, state=state)
                self.advance()
                self.assertEqual(self.stage(), 'merge')

    def test_no_gh_merges_with_no_ci_wait(self):
        self.has_gh = False
        self.ran()
        self.advance()
        self.assertEqual((self.stage(), self.story()['ci']), ('merge', None))
        [entry] = self.notes('story 1 goes on with no CI wait')
        self.assertEqual(entry['reason'], conductci.NO_REQUEST)
        self.assertEqual(self.open_questions(), [])
        self.advance()
        self.assertEqual((self.states()['1'], self.lookups()), ('done', 0))

    def test_a_request_that_the_driver_cannot_read_merges_with_no_ci_wait(self):
        self.ran()
        with mock.patch.object(conductci, 'no_wait', return_value='install gh') as no_wait:
            self.advance()
        no_wait.assert_called_once_with(request('1'), str(self.worktree('1')))
        self.assertEqual((self.stage(), self.lookups()), ('merge', 0))
        self.assertEqual(self.notes('story 1 goes on with no CI wait')[0]['reason'], 'install gh')

    def test_the_end_of_the_last_story_is_the_end_of_the_record(self):
        self.ran()
        self.only_story_1()
        for stage in ('ci', 'merge', 'merge'):
            self.assertIsNone(self.conductor.step())
            self.assertEqual(self.stage(), stage)
        self.assertEqual(self.states()['1'], 'done')  # merged: the next pass closes it
        self.assertNotIn(self.record()['state'], conductrec.FINAL)
        self.assertEqual(self.conductor.step(), {'flow': self.flow, 'conductor': 'done'})
        self.assertEqual((self.stage(), self.record()['state']), ('ended', 'done'))

    def test_a_finished_flow_waits_for_no_close(self):  # no pass visits its stories
        self.to_merge()
        self.only_story_1()
        self.edit_flow_json(self.flow, epic={**EPIC, 'pr': request('9')})  # a draft by hand
        self.set_done(self.flow, '1')
        self.assertEqual(self.conductor.step(), {'flow': self.flow, 'conductor': 'done'})
        self.assertEqual((self.stage(), self.merges), ('ended', []))

    def test_a_quiet_flow_does_nothing_in_each_stage(self):
        self.ran()
        for stage in conductend.STAGES:
            story = conductrec.update_story(self.flow, '1', stage=stage,
                                            ci=conductci.new(request('1')))
            for state in flows.QUIET_STATES:
                with self.subTest(stage=stage, state=state):
                    self.edit_flow_json(self.flow, state=state)
                    info = dict(flows.load_flow(self.flow), state='active')  # an older read
                    self.assertIsNone(conductend.visit(self.conductor, '1', info['steps']['1'],
                                                       story, self.record(), info))
                    self.assertEqual(self.story(), story)
        self.assertEqual((self.publishes, self.merges, self.lookups(), self.open_questions()),
                         ([], [], 0, []))

    def test_a_story_that_failed_after_the_read_of_the_pass_does_nothing(self):
        self.ran()
        info = flows.load_flow(self.flow)
        flows.set_step(self.flow, '1', 'failed', reason='by hand')
        self.assertIsNone(conductend.visit(self.conductor, '1', info['steps']['1'], self.story(),
                                           self.record(), info))
        self.assertEqual((self.publishes, self.stage()), ([], 'ran'))


class Publishes(EndCase):
    """The stage `ran`: one publish of the run, and the question of a refused one."""

    def killed(self, name='update_story'):
        with mock.patch.object(conductrec, name, side_effect=Killed(name)):
            with self.assertRaises(Killed):
                self.advance()
        self.assertEqual(self.stage(), 'ran')
        self.restart()

    def test_a_kill_after_the_publish_skips_it(self):
        for has_gh, stage in ((True, 'ci'), (False, 'merge')):
            with self.subTest(has_gh=has_gh):
                self.has_gh = has_gh
                if not self.publishes:
                    self.ran()
                conductrec.update_story(self.flow, '1', stage='ran')
                flows.record_step(self.flow, '1', drop=('published_session',))
                count = len(self.publishes)
                self.killed()
                self.assertIsNone(self.advance())
                self.assertEqual((self.stage(), len(self.publishes)), (stage, count + 1))

    def test_a_kill_after_the_push_and_before_the_request_publishes_again(self):
        self.ran()
        # the step `record-push` of `publish`: no request and no session of the publish yet
        flows.record_step(self.flow, '1', published_sha='sha-of-the-push')
        self.advance()
        self.assertEqual((self.stage(), len(self.publishes)), ('ci', 1))
        self.assertEqual(self.step_info()['pr'], request('1'))

    def test_an_open_publish_journal_publishes_again(self):
        run = self.ran()
        flows.record_step(self.flow, '1', published_sha='s', pr=request('1'),
                          published_session=run, published_status='done')
        self.assertTrue(conductpush.published(self.flow, '1', self.step_info(), run))
        ops = journal.ops_dir(flow=self.flow)
        for key, open_op in (('3', False), ('1', True)):
            common.write_json(ops / f'publish-{key}.json', {'kind': 'publish', 'key': key})
            self.assertEqual(conductpush.open_op(self.flow, 'publish', '1'), open_op)
        self.advance()
        self.assertEqual(len(self.publishes), 1)

    def test_only_the_final_fields_of_this_done_run_skip_the_publish(self):
        good = {'published_session': 'r1', 'published_status': 'done', 'published_sha': 's',
                'pr': request('1')}
        for change, skips in (({}, True), ({'pr': None}, False), ({'published_sha': None}, False),
                              ({'published_session': 'r0'}, False),
                              ({'published_status': 'stopped'}, False),
                              ({'pr': None, 'pr_skipped': publish.NO_TOOL}, True)):
            with self.subTest(change=change):
                self.assertEqual(conductpush.published(self.flow, '1', {**good, **change}, 'r1'),
                                 skips)

    def test_a_refused_publish_asks_and_try_again_publishes_again(self):
        self.ran()
        self.publish_results = [lambda: common.die('git push failed: secret-branch')]
        self.assertIsNone(self.advance())
        q = self.asked('publish')
        self.assertEqual(q['question'], f'The conductor of flow {self.flow} could not publish '
                                        'story 1. Stop the flow, or try again?')
        self.assertNotIn('secret-branch', json.dumps(q))
        [entry] = self.notes('the conductor could not publish story 1')
        self.assertEqual(entry['reason'], 'git push failed: secret-branch')
        self.assertIsNone(self.advance())
        self.assertEqual((self.stage(), len(self.publishes), len(self.open_questions())),
                         ('ran', 1, 1))  # it waits
        self.answer(q, TRY_AGAIN)
        self.advance()
        self.assertIsNone(self.story()['ask'])
        self.advance()
        self.assertEqual((self.stage(), len(self.publishes)), ('ci', 2))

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

    def test_a_refused_publish_asks_when_git_can_read_the_remote(self):
        self.ran()
        self.publish_results = [lambda: common.die('git push failed')]
        with self.network_off(readable=True):
            self.advance()
        self.asked('publish')

    def test_a_flow_that_stops_during_a_refused_publish_gets_no_question(self):
        self.ran()

        def stops():
            self.edit_flow_json(self.flow, state='stopping')
            common.die('git push failed')
        self.publish_results = [stops]
        self.assertEqual(self.advance()['conductor'], 'quiet')
        self.assertEqual((self.stage(), self.story()['ask'], self.open_questions()),
                         ('ran', None, []))

    def test_a_publish_with_no_request_asks(self):
        def no_request():  # gh refused to create it: the push is recorded
            flows.record_step(self.flow, '1', published_sha='s', drop=publish.NO_PR,
                              published_session=self.story()['run_session'],
                              published_status='done')
            common.emit({'pushed': True, 'pr': None, 'skipped': 'pull request not created: no'})
        self.ran()
        self.publish_results = [no_request]
        self.advance()
        self.asked('publish')
        [entry] = self.notes('the conductor could not publish story 1')
        self.assertEqual(entry['reason'], 'pull request not created: no')

    def test_a_held_lock_and_a_lost_worktree_ask_too(self):
        def locked():
            raise common.LockTimeout('publish-1.lock is held')
        self.ran()
        self.publish_results = [locked]
        self.advance()
        self.answer(self.asked('publish'), TRY_AGAIN)
        self.advance()
        flows.record_step(self.flow, '1', worktree=str(Path(self.tmp.name) / 'gone'))
        self.advance()
        self.asked('publish')
        self.assertEqual([e['reason'][:22] for e in
                          self.notes('the conductor could not publish story 1')][0],
                         'publish-1.lock is held')

    def test_a_stop_answer_stops_the_flow(self):
        self.ran()
        self.publish_results = [lambda: common.die('no')]
        self.advance()
        self.answer(self.asked('publish'), STOP_FLOW)
        out = self.advance()
        self.assertEqual((out['conductor'], self.record()['state']), ('stopped', 'stopped'))
        self.assertEqual(len(self.publishes), 1)

    def test_a_commit_that_no_publish_recorded_is_published_before_the_merge(self):
        self.ran()
        first = self.commit('1')
        self.advance()
        self.assertEqual((self.stage(), self.step_info()['published_sha']), ('ci', first))
        second = self.commit('1', 'b.txt')  # pushed by hand: its checks pass
        self.advance()
        self.assertEqual((self.stage(), self.story()['ci'], self.merges), ('ran', None, []))
        self.advance()
        self.assertEqual((self.stage(), self.step_info()['published_sha']), ('ci', second))
        self.advance()
        self.advance()
        self.assertEqual([m[1] for m in self.merges], [second])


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

    def test_failed_checks_get_a_fix_a_second_publish_and_the_merge(self):
        ref = self.fail_checks()
        rec = self.decision(ref)
        self.assertEqual((rec['event'], rec['subject']), (CI, {'story': '1', 'pr': request('1')}))
        job = self.job(ref)
        for part in ('(1 of 2 checks)', f"AP publish {self.story()['run_session']} --step 1."):
            self.assertIn(part, job)
        self.assertNotIn('secret', job)  # the name of the check
        old, lookups = self.story()['ci'], self.lookups()
        self.assertIsNone(self.advance())  # the model runs: no new lookup and no merge
        self.assertEqual((self.lookups(), self.merges), (lookups, []))
        self.fixed(ref)
        self.assertIsNone(self.advance())
        story = self.story()
        self.assertEqual((story['stage'], story['ci']['url'], story['ci']['checks']),
                         ('merge', request('1'), None))
        self.assertGreater(story['ci']['t'], old['t'])  # the failed result does not count
        self.advance()
        self.assertEqual([m[:2] for m in self.merges], [('1', 'sha-1-2')])  # the new commit only
        self.advance()
        self.assertEqual((self.stage(), len(self.publishes), self.decisions(CI)),
                         ('ended', 2, [ref]))
        self.assertEqual(self.open_questions(), [])

    def test_the_new_ci_record_has_the_commit_that_the_decision_checked(self):
        ref = self.fail_checks()
        self.fixed(ref)
        checked = self.step_info()['published_sha']
        decide.advance(ref)  # the model ended: the driver reads the commit and checks the fix
        flows.record_step(self.flow, '1', published_sha='sha-1-later')  # a publish after that
        self.assertEqual(self.decision(ref)['sha'], checked)
        self.advance()
        self.assertEqual((self.stage(), self.story()['ci']['sha']), ('merge', checked))
        self.advance()  # the merge refuses the commit that nobody checked
        self.assertEqual((self.stage(), self.story()['ci']['sha'], self.merges),
                         ('ci', 'sha-1-later', []))

    def test_a_fix_is_refuted_when_a_publish_replaced_the_request_of_the_failed_checks(self):
        ref = self.fail_checks()
        self.fixed(ref)
        flows.record_step(self.flow, '1', pr=request('1', 99), published_sha='sha-1-other')
        self.checks_pass()  # the checks of the old request would pass: they are no checks of the new
        decide.advance(ref)
        rec = self.decision(ref)
        self.assertEqual(rec.get('problem'), 'new-pr')
        self.assertEqual(self.merges, [])

    def test_a_fix_is_not_checked_while_a_publish_has_no_request_yet(self):
        ref = self.fail_checks()
        self.fixed(ref)
        flows.record_step(self.flow, '1', published_sha='sha-1-new', drop=publish.NO_PR)
        with flows.edit_flow(self.flow) as info:  # `record-push` is done, the request is not
            info['steps']['1'].pop('pr', None)
        self.checks_pass()  # the old request shows passing checks: they are of no new commit
        decide.advance(ref)
        rec = self.decision(ref)
        self.assertEqual((rec['state'], rec['check'], rec['sha']), ('checking', 'pending', 'sha-1-new'))
        self.assertEqual(self.merges, [])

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

    def test_a_request_that_replaced_the_checked_one_in_the_pass_is_not_merged_unchecked(self):
        ref = self.fail_checks()
        self.fixed(ref)
        real = conductfix.handle

        def handle(*args, **kwargs):
            out = real(*args, **kwargs)  # the driver checked the fix of the request 11
            flows.record_step(self.flow, '1', pr=request('1', 99))  # then a publish replaced it
            return out

        with mock.patch.object(conductfix, 'handle', side_effect=handle):
            self.advance()
        self.assertEqual(self.decision(ref)['checked_pr'], request('1'))
        self.assertEqual((self.stage(), self.story()['ci']['url']), ('merge', request('1')))
        self.advance()  # the merge refuses the request that nobody checked
        self.assertEqual((self.stage(), self.story()['ci']['url'], self.merges),
                         ('ci', request('1', 99), []))

    def test_a_failure_of_an_older_commit_starts_no_fix_for_the_new_commit(self):
        self.to_ci()
        self.checks_fail()
        flows.record_step(self.flow, '1', published_sha='sha-1-second')  # the request is the same
        self.assertIsNone(self.advance())
        ci = self.story()['ci']
        self.assertEqual((self.stage(), self.decisions(CI), ci['sha'], ci['checks']),
                         ('ci', [], 'sha-1-second', None))
        self.checks_pass()
        self.advance()
        self.advance()
        self.assertEqual([m[1] for m in self.merges], ['sha-1-second'])

    def test_a_failure_stays_while_a_fix_model_of_the_old_commit_works(self):
        ref = self.fail_checks()
        flows.record_step(self.flow, '1', published_sha='sha-1-second')  # the model pushed
        self.assertIsNone(self.advance())
        self.assertEqual((self.stage(), self.decisions(CI), self.story()['ci']['checks']['result']),
                         ('ci', [ref], 'failed'))

    def test_a_new_commit_with_no_request_publishes_again_instead_of_a_ci_record_with_no_url(self):
        self.to_ci()
        self.advance()  # the checks pass
        flows.record_step(self.flow, '1', published_sha='sha-1-second', drop=publish.NO_PR)
        with flows.edit_flow(self.flow) as info:
            info['steps']['1'].pop('pr', None)
        self.advance()
        self.assertEqual((self.stage(), self.story()['ci'], self.merges), ('ran', None, []))

    def test_the_stage_and_the_new_ci_record_are_one_write(self):
        ref = self.fail_checks()
        self.fixed(ref)
        with mock.patch.object(conductrec, 'update_story', side_effect=Killed('write')) as write:
            with self.assertRaises(Killed):
                self.advance()
        [call] = [c for c in write.call_args_list if c.args[1] == '1']
        self.assertEqual((call.kwargs['stage'], call.kwargs['ci']['checks']), ('merge', None))
        self.assertEqual((self.stage(), self.story()['ci']['checks']['result']), ('ci', 'failed'))
        self.restart()
        self.advance()
        self.assertEqual((self.stage(), self.decisions(CI)), ('merge', [ref]))

    def test_a_fix_that_was_pushed_by_hand_is_published_and_checked_again(self):
        self.ran()
        self.commit('1')
        self.advance()
        self.checks_fail()
        self.advance()
        ref = self.newest(CI)
        fix = self.commit('1', 'fix.txt')  # `git push`, not `AP publish`
        self.checks_pass()
        self.model_ends(ref, {'outcome': 'fixed', 'summary': 'pushed a fix'})
        self.advance()
        self.assertEqual((self.stage(), len(self.publishes)), ('ran', 1))
        self.advance()
        self.assertEqual((self.stage(), self.step_info()['published_sha']), ('ci', fix))
        self.checks_fail()  # the old `fixed` does not count for these checks
        self.advance()
        self.assertEqual((self.stage(), len(self.decisions(CI)), self.merges), ('ci', 2, []))

    def test_failed_checks_can_ask_the_user(self):
        self.fail_checks()
        qid = self.model_asks_user(CI)
        self.assertIsNone(self.advance())
        self.assertEqual((len(self.decisions(CI)), self.story()['ask']), (1, None))
        self.choose(qid, 'Ours')
        self.advance()
        self.assertEqual(len(self.decisions(CI)), 2)
        self.assertIn('The answer: Ours', self.job(self.newest(CI)))

    def test_a_stop_answer_to_the_model_stops_the_flow(self):
        self.fail_checks()
        self.choose(self.model_asks_user(CI), 'Stop the story')
        self.assertEqual(self.advance()['conductor'], 'stopped')
        self.assertEqual(self.merges, [])

    def test_two_failed_fixes_give_the_critical_question_and_try_again_a_new_cycle(self):
        self.fail_checks()
        self.two_attempts(CI)
        q = self.asked(CI)
        self.assertIn(f'story 1 of flow {self.flow} failed, and no fix attempt is left',
                      q['question'])
        self.assertIsNone(self.advance())
        self.assertEqual((len(self.decisions(CI)), self.cycle(CI)['exhausted']), (2, True))
        self.answer(q, TRY_AGAIN)
        self.advance()
        story = self.story()
        self.assertEqual((story['ask'], story['ci']['checks']), (None, None))  # a new read too
        self.assertEqual((self.cycle(CI)['base'], self.cycle(CI)['exhausted']), (2, False))
        self.advance()
        self.assertEqual(len(self.decisions(CI)), 3)

    def test_two_fixes_with_checks_that_fail_again_need_no_answer_before_the_limit(self):
        first = self.fail_checks()
        for attempt in range(conductfix.ATTEMPTS):
            self.assertEqual(self.open_questions(), [])  # nobody has to answer between them
            self.assertEqual(len(self.decisions(CI)), attempt + 1)
            self.model_ends(self.newest(CI), {'outcome': 'fixed', 'summary': 'fixed the test'})
            self.assertIsNone(self.advance())
        self.assertEqual((self.decision(first)['problem'], self.decision(first)['driver_question']),
                         ('checks', None))
        q = self.asked(CI)
        self.assertEqual([o['qid'] for o in self.open_questions()], [q['qid']])
        self.assertEqual((len(self.decisions(CI)), self.merges), (2, []))

    def test_a_fix_whose_checks_need_the_user_starts_no_second_model(self):
        self.fail_checks()
        for count, result in enumerate(('manual', 'closed'), 1):
            with self.subTest(result=result):
                ref = self.newest(CI)
                self.model_ends(ref, {'outcome': 'fixed', 'summary': 'fixed the test'})
                with mock.patch.object(ciwait, 'look_up', return_value={'result': result}):
                    for _ in range(3):  # the check of the fix, the read of its checks, the wait
                        self.assertIsNone(self.advance())
                q = self.asked('ci-other')
                self.assertIn(f'ended with the result `{result}`', q['question'])
                self.assertEqual([o['qid'] for o in self.open_questions()], [q['qid']])
                self.assertEqual((len(self.decisions(CI)), self.stage()), (count, 'ci'))
                self.checks_fail()  # the user acted, and now a check failed: a new cycle
                self.answer(q, TRY_AGAIN)
                self.advance()
                self.advance()
                self.assertEqual((len(self.decisions(CI)), self.open_questions()),
                                 (count + 1, []))
                self.assertIn('fix attempt 1 of 2', self.job(self.newest(CI)))
        self.assertEqual(self.merges, [])

    def slow_checks(self):
        """The fix of the newest model is published, and its checks still run after the time that
        the decision waits for them."""
        ref = self.newest(CI)
        self.checks_run()
        self.model_ends(ref, {'outcome': 'fixed', 'summary': 'fixed the test'})
        self.assertIsNone(self.advance())
        flow, did = decide.parse_ref(ref)
        rec = decide.read_record(flow, did)
        self.assertEqual(rec['state'], 'checking')
        rec['starts'][-1]['end'] -= decidejob.CHECK_WAIT_S + 1
        decide.save(rec)

    def test_slow_checks_of_a_fix_go_on_in_the_ci_wait_with_no_question(self):
        ref = self.fail_checks()
        self.slow_checks()
        for _ in range(3):
            self.assertIsNone(self.advance())
            self.assertEqual((self.stage(), self.open_questions()), ('ci', []))
        self.assertEqual(self.decision(ref)['problem'], 'pending')
        self.assertIsNone(self.story()['ci']['checks']['result'])
        self.restart()
        self.checks_pass()
        self.advance()
        self.advance()
        self.assertEqual((self.states()['1'], self.decisions(CI)), ('done', [ref]))

    def test_slow_checks_that_fail_at_last_use_up_the_attempt(self):
        for attempt in range(conductfix.ATTEMPTS):
            if not attempt:
                self.fail_checks()
            self.slow_checks()
            self.advance()
            self.checks_fail()
            self.advance()
        self.assertEqual((len(self.decisions(CI)), self.merges), (2, []))
        self.asked(CI)  # the limit holds: slow checks start no new cycle

    def test_a_lookup_that_fails_for_an_hour_after_a_fix_asks_nothing_with_no_network(self):
        ref = self.fail_checks()
        self.slow_checks()
        with mock.patch.object(ciwait, 'look_up', return_value=None), self.network_off():
            for _ in range(ciwait.MAX_ERRORS + 2):
                self.assertIsNone(self.advance())
        self.assertEqual((self.decision(ref)['problem'], self.open_questions()), ('lookup', []))
        self.checks_pass()
        self.advance()
        self.assertEqual((self.stage(), self.decisions(CI)), ('merge', [ref]))

    def test_try_the_decision_again_starts_no_model_for_checks_that_pass_now(self):
        ref = self.fail_checks()
        qid = self.model_gives_up(ref)
        self.advance()
        self.checks_pass()  # the user fixed the cause while the question was open
        self.choose(qid, RETRY)
        self.advance()
        self.assertEqual((self.stage(), self.decisions(CI)), ('merge', [ref]))

    def test_a_publish_that_did_not_end_runs_again_before_the_merge(self):
        self.to_ci()
        # `publish` of a fix pushed its commit, and a kill came before it found the request
        flows.record_step(self.flow, '1', drop=publish.NO_PR)
        self.advance()
        self.assertEqual((self.stage(), self.story()['ci'], self.merges), ('ran', None, []))
        self.advance()
        self.assertEqual((self.stage(), self.step_info()['pr'], len(self.publishes)),
                         ('ci', request('1'), 2))
        self.assertEqual(self.open_questions(), [])

    def test_a_story_that_the_user_merges_waits_for_the_model_of_its_checks(self):
        for lost in (False, True):  # lost: a kill left the decision out of the record
            with self.subTest(lost=lost):
                ref = self.fail_checks() if not lost else self.decisions(CI)[0]
                if lost:
                    conductrec.update_story(self.flow, '1', fix={}, stage='ci')
                self.set_done(self.flow, '1')
                self.advance()
                self.assertEqual((self.stage(), self.stops), ('ci', []))
        self.checks_pass()
        self.model_ends(ref, {'outcome': 'fixed', 'summary': 'fixed the test'})
        self.advance()
        self.assertEqual((self.stage(), self.open_questions()), ('ended', []))

    def test_try_again_sees_a_fix_of_the_user_with_a_spent_budget(self):
        self.to_ci()
        self.checks_fail()
        with mock.patch.object(decidejob, 'MAX_FLOW_STARTS', 0):
            self.advance()
            q = self.asked(CI)
            self.checks_pass()  # the user fixed the cause
            self.answer(q, TRY_AGAIN)
            self.advance()
            self.advance()
        self.assertEqual((self.stage(), self.decisions(CI)), ('merge', []))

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

    def test_a_kill_between_the_reset_and_the_clear_repeats_the_reset(self):
        self.to_ci()
        self.checks(state='CLOSED')
        self.advance()
        self.answer(self.asked('ci-other'), TRY_AGAIN)
        real = conductrec.update_story

        def kill(flow, sid, **fields):
            if 'ask' in fields:
                raise Killed('clear')
            return real(flow, sid, **fields)

        with mock.patch.object(conductrec, 'update_story', kill):
            with self.assertRaises(Killed):
                self.advance()
        self.assertEqual((self.story()['ci']['checks'], self.story()['ask']['why']),
                         (None, 'ci-other'))
        self.restart()
        self.checks_pass()
        self.advance()
        self.assertEqual((self.story()['ci']['checks'], self.story()['ask']), (None, None))
        self.advance()
        self.assertEqual(self.stage(), 'merge')

    def test_the_checks_belong_to_the_commit_that_was_published_when_they_started(self):
        self.to_ci()
        self.assertEqual(self.story()['ci']['sha'], self.step_info()['published_sha'])

    def test_a_publish_after_the_checks_passed_gets_its_own_wait_before_the_merge(self):
        self.to_ci()
        self.advance()  # the checks of the first commit pass
        self.assertEqual(self.stage(), 'merge')
        first = self.step_info()['published_sha']
        # somebody publishes a second commit before the next pass: the request is the same
        flows.record_step(self.flow, '1', published_sha='sha-1-second')
        self.assertIsNone(self.advance())
        self.assertEqual((self.stage(), self.states()['1'], self.merges), ('ci', 'running', []))
        self.assertEqual((self.story()['ci']['sha'], self.story()['ci']['checks']),
                         ('sha-1-second', None))
        self.assertNotEqual(first, 'sha-1-second')
        self.advance()  # the checks of the second commit pass
        self.assertEqual((self.stage(), self.merges), ('merge', []))
        self.advance()
        self.assertEqual([m[1] for m in self.merges], ['sha-1-second'])

    def test_another_request_of_a_later_publish_gets_its_own_wait(self):
        self.to_ci()
        self.checks(state='CLOSED')
        self.advance()
        flows.record_step(self.flow, '1', pr=request('1', 99))  # the user published again
        self.checks_pass()
        self.answer(self.asked('ci-other'), TRY_AGAIN)
        self.advance()
        self.advance()
        self.assertEqual((self.stage(), self.story()['ci']['url']), ('merge', request('1', 99)))


class Offline(EndCase):
    """`conductpush.offline` with a real connection to a port of this computer."""

    def off(self, port):
        at = (self.tmp.name, 'origin', f'ssh://git@127.0.0.1:{port}/g/r.git')
        with mock.patch.object(conductpush, 'epic_remote', return_value=at), \
                mock.patch.object(common, 'run_quiet', return_value=(1, '')), \
                mock.patch.dict(os.environ):
            os.environ.pop('AUTOPILOT_NET_CHECK')
            return conductpush.offline(self.flow, 'publish of story 1', 'git push failed')

    def test_the_check_uses_the_port_of_the_remote(self):
        self.epic_on_remote = None  # for example an expired login: no lost network
        with socket.create_server(('127.0.0.1', 0)) as server:
            self.assertFalse(self.off(server.getsockname()[1]))

    def test_a_closed_port_is_a_lost_network_only_when_git_cannot_read_the_remote(self):
        with socket.socket() as bound:  # bound and not listening: each connection is refused
            bound.bind(('127.0.0.1', 0))
            port = bound.getsockname()[1]
            self.assertFalse(self.off(port))
            self.epic_on_remote = None
            self.assertTrue(self.off(port))


class PushedElsewhere(EndCase):
    """A commit that is on the remote only: the checks of the request belong to it, and the merge
    takes the published commit. The remote of story 1 is a real bare repository here."""

    REAL = staticmethod(remotes.remote_sha)

    def setUp(self):
        super().setUp()
        self.ran()
        self.old = self.commit('1')
        self.wt, self.branch = self.worktree('1'), self.step_info()['branch']
        self.bare, self.clone = (Path(self.tmp.name) / n for n in ('story.git', 'clone'))
        self.git(self.wt, 'init', '-q', '--bare', str(self.bare))
        self.git(self.wt, 'remote', 'add', 'origin', str(self.bare))
        self.git(self.wt, 'push', '-q', 'origin', self.branch)
        self.edit_flow_json(self.flow, epic=dict(EPIC, worktree=str(self.wt)))
        patcher = mock.patch.object(remotes, 'remote_sha', self.REAL)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.advance()
        self.assertEqual((self.stage(), self.step_info()['published_sha']), ('ci', self.old))

    def user_pushes(self):
        """The user pushes a fix from another clone; its commit."""
        self.git(self.wt, 'clone', '-q', '-b', self.branch, str(self.bare), str(self.clone))
        (self.clone / 'fix.txt').write_text('fix', encoding='utf-8')
        self.git(self.clone, 'add', 'fix.txt')
        self.git(self.clone, 'commit', '-qm', 'fix')
        self.git(self.clone, 'push', '-q', 'origin', self.branch)
        return self.git(self.clone, 'rev-parse', 'HEAD')

    def merges_only(self, fix):
        """The story publishes the fix, waits for its checks and merges it, with no question."""
        self.assertEqual((self.stage(), self.story()['ci'], self.merges), ('ran', None, []))
        self.advance()
        self.assertEqual((self.stage(), self.step_info()['published_sha'], len(self.publishes)),
                         ('ci', fix, 2))
        self.assertEqual(self.git(self.wt, 'rev-parse', self.branch), fix)
        self.advance()
        self.advance()
        self.assertEqual([m[1] for m in self.merges], [fix])
        self.assertEqual(self.open_questions(), [])

    def test_the_fix_of_the_user_is_merged_and_not_the_commit_that_failed(self):
        self.checks_fail()
        with mock.patch.object(decidejob, 'MAX_FLOW_STARTS', 0):
            self.advance()
            fix = self.user_pushes()
            self.checks_pass()
            self.answer(self.asked(CI), TRY_AGAIN)
            self.advance()
            self.advance()
        self.merges_only(fix)

    def test_try_the_decision_again_takes_the_fix_of_the_user_too(self):
        self.checks_fail()
        self.advance()
        qid = self.model_gives_up(self.newest(CI))
        self.advance()
        fix = self.user_pushes()
        self.checks_pass()
        self.choose(qid, RETRY)
        self.advance()
        self.merges_only(fix)

    def test_a_branch_that_cannot_fast_forward_asks_and_merges_nothing(self):
        fix = self.user_pushes()
        (self.wt / 'fix.txt').write_text('the own text of the worktree', encoding='utf-8')
        self.advance()
        self.advance()
        q = self.asked('publish')
        self.assertIn(f'{fix[:12]} of {self.branch}', self.notes(
            'the conductor could not publish story 1')[0]['reason'])
        self.assertEqual((self.git(self.wt, 'rev-parse', 'HEAD'), self.merges), (self.old, []))
        (self.wt / 'fix.txt').unlink()  # the user removes the cause
        self.answer(q, TRY_AGAIN)
        self.advance()
        self.merges_only(fix)

    def test_a_worktree_on_another_branch_is_not_changed(self):
        self.user_pushes()
        self.git(self.wt, 'checkout', '-q', '-b', 'other')
        self.advance()
        self.advance()
        self.asked('publish')
        self.assertEqual((self.git(self.wt, 'rev-parse', 'other'), self.merges), (self.old, []))

    def test_a_remote_that_git_cannot_read_merges_nothing(self):
        with mock.patch.object(remotes, 'remote_sha', return_value=None):
            self.advance()
            self.assertEqual((self.stage(), self.merges), ('ran', []))
            self.advance()
        q = self.asked('publish')
        self.answer(q, TRY_AGAIN)
        for _ in range(4):
            self.advance()
        self.assertEqual(([m[1] for m in self.merges], len(self.publishes)), ([self.old], 1))

    def test_a_fix_that_came_during_the_question_of_the_merge_is_merged(self):
        def refused():
            raise flows.FlowError('a lock is held')
        self.advance()
        self.merge_results = [refused]
        self.advance()
        q = self.asked('merge')
        fix = self.user_pushes()
        self.merges.clear()
        self.answer(q, TRY_AGAIN)
        self.advance()
        self.advance()
        self.merges_only(fix)

    def test_a_conflict_that_the_user_resolved_elsewhere_needs_no_new_model(self):
        self.advance()
        self.conflicts['1'] = FILES
        self.advance()
        self.two_attempts(MERGE)
        q = self.asked(MERGE)
        fix = self.user_pushes()
        self.merges.clear()
        self.answer(q, TRY_AGAIN)
        self.advance()
        self.advance()
        self.merges_only(fix)
        self.assertEqual((self.states()['1'], len(self.decisions(MERGE))), ('done', 2))

    def user_merges_on_the_host(self):
        """The user resolves the conflict in the request and merges it there."""
        self.user_pushes()
        self.git(self.clone, 'push', '-q', 'origin', f"{self.branch}:{EPIC['branch']}")
        self.merges.clear()

    def assert_merged_with(self, decisions):
        self.assertEqual((self.states()['1'], [m[1] for m in self.merges], len(self.publishes)),
                         ('done', [self.old], 1))
        self.assertEqual((len(self.decisions(MERGE)), self.open_questions()), (decisions, []))

    def test_a_conflict_that_the_user_merged_on_the_host_ends_at_try_again(self):
        self.advance()
        self.conflicts['1'] = FILES
        self.advance()
        self.two_attempts(MERGE)
        q = self.asked(MERGE)
        self.commit('1', 'half.txt')  # a fix model left a commit that no publish took
        self.user_merges_on_the_host()
        self.answer(q, TRY_AGAIN)
        self.advance()
        self.advance()
        self.assert_merged_with(decisions=2)

    def test_a_conflict_that_the_user_merged_on_the_host_starts_no_next_attempt(self):
        self.advance()
        self.conflicts['1'] = FILES
        self.advance()
        ref = self.newest(MERGE)
        self.user_merges_on_the_host()
        with mock.patch.object(conductpush, 'in_epic') as lookup:
            self.advance()
        lookup.assert_not_called()  # no Git command in each pass while the model runs
        self.assertEqual(self.merges, [])
        self.model_ends(ref, {'outcome': 'fixed', 'summary': 'the push was refused'})
        self.advance()
        self.assert_merged_with(decisions=1)

    def test_a_merge_of_the_model_that_stopped_after_its_push_goes_on(self):
        self.advance()
        self.conflicts['1'] = FILES
        self.advance()
        self.user_merges_on_the_host()  # the push of `design merge`; then a kill
        flows.record_step(self.flow, '1', state='merging', merging_sha=self.old,
                          drop=('conflicts', 'conflict_sha'))
        self.model_ends(self.newest(MERGE), {'outcome': 'fixed', 'summary': 'merged it'})
        self.advance()
        self.assertEqual(self.merges[0][2], 'merging')
        self.assert_merged_with(decisions=1)

    def test_a_refused_merge_of_a_request_that_the_host_merged_asks(self):
        def refused():
            raise flows.FlowError('the checkout is on another branch')
        self.advance()
        self.conflicts['1'] = FILES
        self.advance()
        self.user_merges_on_the_host()
        self.merge_results = [refused]
        self.model_ends(self.newest(MERGE), {'outcome': 'fixed', 'summary': 'resolved it'})
        self.advance()
        self.answer(self.asked('merge'), TRY_AGAIN)
        self.merges.clear()
        self.advance()
        self.advance()
        self.assert_merged_with(decisions=1)

    def test_a_stopped_merge_goes_on_with_its_own_commit(self):
        self.advance()
        self.user_pushes()
        flows.record_step(self.flow, '1', state='merging', merging_sha=self.old)
        self.advance()
        self.assertEqual([m[1:3] for m in self.merges], [(self.old, 'merging')])

    def test_a_fix_that_the_user_merged_on_the_host_is_no_new_commit(self):
        fix = self.user_pushes()  # the host keeps the branch after the merge of the request
        self.assertTrue(conductpush.newer(self.flow, self.step_info()))
        self.git(self.clone, 'push', '-q', 'origin', f"{self.branch}:{EPIC['branch']}")
        for where in ('only on the remote', 'in the story worktree too'):
            with self.subTest(where=where):
                self.assertFalse(conductpush.newer(self.flow, self.step_info()))
            self.git(self.wt, 'merge', '-q', '--ff-only', fix)
        self.checks(state='MERGED')
        self.advance()
        self.assertEqual((self.stage(), len(self.publishes)), ('merge', 1))

    def test_a_branch_that_the_host_deleted_holds_no_merge(self):
        self.git(self.wt, 'push', '-q', 'origin', f':{self.branch}')
        self.checks(state='MERGED')
        self.advance()
        self.assertEqual(self.stage(), 'merge')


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

    def test_a_refused_merge_asks_and_try_again_merges_again(self):
        def refused():
            raise flows.FlowError('the checkout is on secret-branch')
        self.to_merge()
        self.merge_results = [refused]
        self.advance()
        q = self.asked('merge')
        self.assertEqual(q['question'], f'The conductor of flow {self.flow} could not merge '
                                        'story 1. Stop the flow, or try again?')
        self.assertNotIn('secret-branch', json.dumps(q))
        self.assertEqual(self.notes('the conductor could not merge story 1')[0]['reason'],
                         'the checkout is on secret-branch')
        self.advance()
        self.assertEqual(len(self.merges), 1)
        self.answer(q, TRY_AGAIN)
        self.advance()
        self.advance()
        self.assertEqual((self.states()['1'], len(self.merges)), ('done', 2))

    def test_a_lost_network_asks_nothing_and_the_merge_runs_again(self):
        def refused():
            raise flows.FlowError('git push of epic/digest failed')
        self.to_merge()
        self.merge_results = [refused]
        with self.network_off():
            self.assertIsNone(self.advance())
        self.assertEqual((self.stage(), self.open_questions()), ('merge', []))
        self.advance()
        self.assertEqual((self.states()['1'], len(self.merges)), ('done', 2))

    def test_a_refused_merge_asks_when_git_can_read_the_remote(self):
        def refused():
            raise flows.FlowError('the epic file has changes with no commit')
        self.to_merge()
        self.merge_results = [refused]
        with self.network_off(readable=True):
            self.advance()
        self.asked('merge')

    def test_an_orphan_of_a_killed_merge_asks_and_does_not_end_the_conductor(self):
        def orphan():
            raise journal.OrphanRunning('git push (pid 7) of a stopped merge still runs')
        self.to_merge()
        self.merge_results = [orphan]
        self.advance()
        self.asked('merge')

    def test_a_conflict_starts_one_decision_with_its_facts(self):
        ref = self.conflict()
        self.assertEqual(self.decision(ref)['subject'], {'story': '1'})
        job = self.job(ref)
        for part in ('merge of the story into epic/digest stopped on a conflict', '- src/app.py',
                     f"AP publish {self.story()['run_session']} --step 1.", 'go to /wt/epic'):
            with self.subTest(part=part):
                self.assertIn(part, job)
        for _ in range(2):  # it runs
            self.assertIsNone(self.advance())
        self.assertEqual((self.decisions(MERGE), len(self.merges)), ([ref], 1))
        self.assertEqual(self.open_questions(), [])

    def test_fixed_waits_for_the_end_of_the_model_then_cleans_up_and_ends(self):
        ref = self.conflict()
        self.only_story_1()
        self.model_merges()
        count = len(self.merges)
        for _ in range(2):  # the story is done, but its decision still runs
            self.assertIsNone(self.conductor.step())
            self.assertEqual((self.stage(), self.record()['state'] in conductrec.FINAL),
                             ('merge', False))
        self.assertEqual(len(self.merges), count)
        self.model_ends(ref, {'outcome': 'fixed', 'summary': 'resolved and merged'})
        self.kept = []
        self.assertEqual(self.conductor.step(), {'flow': self.flow, 'conductor': 'done'})
        self.assertEqual((self.decision(ref)['outcome'], self.stage()), ('fixed', 'ended'))
        self.assertEqual((self.merges[-1][2], len(self.merges)), ('done', count + 1))  # cleanup
        self.assertTrue(self.step_info()['cleaned'])
        self.assertEqual(len(self.decisions(MERGE)), 1)

    def test_a_merged_story_frees_the_stories_that_its_conflict_blocked(self):
        ref = self.conflict()
        self.assertEqual(self.states()['2'], 'blocked')
        self.model_merges()
        self.model_ends(ref, {'outcome': 'fixed', 'summary': 'resolved and merged'})
        self.advance()
        self.assertEqual((self.stage(), self.stage('2')), ('ended', 'plan'))

    def test_a_model_that_merged_and_gave_no_result_leaves_no_question(self):
        ref = self.conflict()
        self.model_merges()
        for _ in range(decidejob.MAX_STARTS):
            self.model_ends(ref, {'outcome': 'gave-up', 'summary': 'no idea'})
            self.advance()
        self.assertEqual((self.decision(ref)['outcome'], self.stage()), ('gave-up', 'ended'))
        self.assertEqual(self.open_questions(), [])

    def test_a_decision_that_a_kill_left_out_of_the_record_still_counts(self):
        ref = self.conflict()
        conductrec.update_story(self.flow, '1', fix={})
        self.model_merges()
        self.advance()
        self.assertEqual(self.stage(), 'merge')
        self.model_ends(ref, {'outcome': 'fixed', 'summary': 'resolved and merged'})
        self.advance()
        self.assertEqual(self.stage(), 'ended')

    def test_asked_waits_and_the_answer_starts_a_follow_up(self):
        self.conflict()
        qid = self.model_asks_user(MERGE)
        self.advance()
        self.assertEqual(len(self.decisions(MERGE)), 1)
        self.choose(qid, 'Ours')
        self.advance()
        self.assertEqual(len(self.decisions(MERGE)), 2)
        self.assertIn('The answer: Ours', self.job(self.newest(MERGE)))

    def test_gave_up_can_try_again_or_stop(self):
        ref = self.conflict()
        self.choose(self.model_gives_up(ref), RETRY)
        self.advance()
        second = self.newest(MERGE)
        self.assertNotEqual(second, ref)
        self.choose(self.model_gives_up(second), STOP)
        out = self.advance()
        self.assertEqual((out['conductor'], out['reason']),
                         ('stopped', 'merge-conflict decision stopped'))

    def test_the_limit_question_and_try_again_start_a_new_cycle(self):
        self.conflict()
        self.two_attempts(MERGE)
        q = self.asked(MERGE)
        self.assertIn('has a conflict, and no fix attempt is left', q['question'])
        self.assertNotIn('src/', json.dumps(q))
        self.answer(q, TRY_AGAIN)
        self.advance()
        self.advance()
        self.assertEqual((len(self.decisions(MERGE)), len(self.merges)), (3, 1))

    def test_a_conflict_that_the_user_resolved_merges_with_no_decision(self):
        self.conflict()
        self.two_attempts(MERGE)
        flows.record_step(self.flow, '1', published_sha='resolved')
        self.answer(self.asked(MERGE), TRY_AGAIN)
        self.advance()
        self.advance()
        self.assertEqual((self.states()['1'], self.merges[-1][1]), ('done', 'resolved'))
        self.assertEqual(len(self.decisions(MERGE)), 2)

    def test_try_again_publishes_a_fix_whose_publish_did_not_end(self):
        self.conflict()
        self.two_attempts(MERGE)
        # the publish of the model pushed its commit, and then it stopped before the request
        flows.record_step(self.flow, '1', published_sha='resolved', drop=publish.NO_PR)
        self.answer(self.asked(MERGE), TRY_AGAIN)
        self.advance()
        self.advance()
        self.assertEqual((self.stage(), len(self.merges), len(self.publishes)), ('ran', 1, 1))
        for _ in range(3):  # the publish, its checks and the merge
            self.advance()
        self.assertEqual((self.states()['1'], len(self.merges), len(self.publishes)),
                         ('done', 2, 2))
        self.assertEqual((self.step_info()['pr'], self.open_questions()), (request('1'), []))

    def test_an_open_question_goes_when_the_user_merges_the_story(self):
        self.conflict()
        self.two_attempts(MERGE)
        self.asked(MERGE)
        self.set_done(self.flow, '1')
        self.advance()
        self.assertEqual((self.stage(), self.story()['ask'], self.open_questions()),
                         ('ended', None, []))

    def test_the_question_of_the_model_goes_when_the_user_merges_the_story(self):
        self.conflict()
        self.model_asks_user(MERGE)
        self.assertEqual(len(self.open_questions()), 1)
        self.set_done(self.flow, '1')
        self.advance()
        self.assertEqual((self.stage(), self.open_questions()), ('ended', []))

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

    def test_a_story_that_leaves_its_conflict_stops_the_model(self):
        for state in ('failed', 'queued'):
            with self.subTest(state=state):
                if state == 'queued':  # the same story again, with a new conflict
                    flows.set_step(self.flow, '1', 'queued')
                    self.advance()
                ref = self.conflict()
                model = self.decision(ref)['session']
                flows.set_step(self.flow, '1', state, reason='by hand')
                self.advance()
                self.assertIn(model, self.stops)
                self.assertEqual((self.decision(ref)['state'], self.decision(ref)['problem']),
                                 ('settled', 'session-stopped'))
                self.assertEqual(self.open_questions(), [])
                self.assertEqual(self.stage(), 'ended' if state == 'failed' else 'plan')
                self.merges.clear()

    def test_a_failed_story_leaves_no_question_behind(self):
        self.conflict()
        self.two_attempts(MERGE)
        self.asked(MERGE)
        flows.set_step(self.flow, '1', 'failed', reason='by hand')
        self.advance()
        self.assertEqual((self.stage(), self.story()['ask'], self.open_questions()),
                         ('ended', None, []))

    def test_a_requeue_waits_for_a_model_that_cannot_be_stopped(self):
        self.conflict()
        flows.set_step(self.flow, '1', 'queued')
        with mock.patch.object(control, 'stop_session', side_effect=flows.FlowError('busy')):
            self.advance()
            self.assertEqual(self.stage(), 'merge')  # no new plan next to the old model
        self.advance()
        self.assertEqual(self.stage(), 'plan')

    def test_a_story_that_is_blocked_by_hand_after_a_requeue_ends(self):
        self.conflict()
        flows.set_step(self.flow, '1', 'queued')
        self.advance()
        flows.set_step(self.flow, '1', 'blocked', reason='by hand')
        self.advance()
        self.assertEqual((self.step_info().get('conflicts'), self.stage()), (None, 'ended'))

    def test_a_cleanup_that_is_refused_gets_a_note_and_the_story_ends(self):
        def locked():
            raise common.LockTimeout('git.lock is held')
        self.to_merge()
        self.kept = ['it has changes']
        self.advance()
        self.merge_results = [locked]
        self.advance()
        [entry] = self.notes('the cleanup of story 1 is not complete')
        self.assertEqual((entry['reason'], self.stage()), ('git.lock is held', 'ended'))

    def test_a_cleanup_that_is_kept_gets_one_more_try_and_a_note(self):
        self.to_merge()
        self.kept = ['it has changes or untracked files: a.txt']
        self.advance()
        self.assertEqual((self.states()['1'], self.stage()), ('done', 'merge'))
        self.assertEqual(self.notes('the cleanup of story 1 is not complete'), [])
        self.advance()
        [entry] = self.notes('the cleanup of story 1 is not complete')
        self.assertEqual(entry['reason'], self.kept[0])
        self.advance()
        self.assertEqual((self.stage(), len(self.merges)), ('ended', 2))

    def test_an_open_merge_journal_of_a_done_story_is_finished(self):
        self.to_merge()
        self.advance()
        common.write_json(journal.ops_dir(flow=self.flow) / 'merge-1.json',
                          {'kind': 'merge', 'key': '1'})
        self.advance()
        self.assertEqual((self.stage(), [m[2] for m in self.merges]),
                         ('ended', ['running', 'done']))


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

    def killed_before(self, target, name):
        """One pass that a kill ends before the first call of target.name."""
        with mock.patch.object(target, name, side_effect=Killed(name)), \
                self.assertRaises(Killed):
            self.step()
        self.restart()

    def real_merges(self):
        """The merge calls that merged a commit or found its conflict: a call for a story that was
        done already runs its cleanup only."""
        return [(sid, sha) for sid, sha, state, _ in self.merges if state != 'done']

    def test_a_kill_in_the_publish_makes_one_publish(self):
        self.ran()
        folder = Path.cwd()
        self.killed_after(publish, 'publish_run')
        self.assertEqual((self.stage(), Path.cwd()), ('ran', folder))
        self.step()
        self.assertEqual((self.stage(), len(self.publishes)), ('ci', 1))
        self.assertEqual(self.story()['ci']['url'], request('1'))

    def test_a_kill_in_the_publish_with_no_gh_makes_one_publish(self):
        self.has_gh = False
        self.ran()
        self.killed_after(publish, 'publish_run')
        self.assertEqual(self.stage(), 'ran')
        self.step()
        self.assertEqual((self.stage(), len(self.publishes)), ('merge', 1))

    def test_a_kill_in_the_ci_wait_goes_on_with_the_same_wait(self):
        self.to_ci()
        self.checks_run()
        self.step()
        ci = self.story()['ci']
        self.assertEqual((ci['checks']['result'], self.lookups()), (None, 1))
        self.killed_after(ciwait, 'look_up')  # before the write of its result
        self.assertEqual((self.story()['ci'], self.lookups()), (ci, 2))
        with mock.patch.object(ciwait, 'POLL_S', 3600):  # the time since the last lookup counts
            self.step()
        self.assertEqual((self.story()['ci'], self.lookups()), (ci, 2))
        self.step()
        after = self.story()['ci']
        self.assertEqual((after['t'], after['url'], self.lookups()), (ci['t'], ci['url'], 3))
        self.assertGreater(after['checks']['polled'], ci['checks']['polled'])
        self.checks_pass()
        self.step()
        self.assertEqual((self.stage(), self.story()['ci']['t']), ('merge', ci['t']))
        self.assertEqual(len(self.publishes), 1)
        self.assertEqual(len(self.notes('the conductor waits for the checks of story 1')), 1)

    def test_a_kill_in_the_ci_wait_starts_no_new_wait_for_late_checks(self):
        self.to_ci()
        self.checks()  # the host has no checks yet
        with mock.patch.object(ciwait, 'NO_CHECKS_S', 300):
            self.step()
            ci = self.story()['ci']
            self.assertIsNone(ci['checks']['result'])
            conductrec.update_story(self.flow, '1', ci={**ci, 't': ci['t'] - 300})
            self.restart()
            self.step()
        self.assertEqual((self.stage(), self.story()['ci']['checks']['result']),
                         ('merge', 'none'))

    def test_a_kill_in_a_ci_failed_decision_starts_one_decision(self):
        self.to_ci()
        self.checks_fail()
        self.killed_before(conductfix, 'save')  # the decision started: its ref is not recorded
        [ref] = self.decisions(CI)
        self.assertEqual(self.cycle(CI)['refs'], [])
        lookups = self.lookups()
        for _ in range(2):  # the model runs, and a second kill comes
            self.assertIsNone(self.step())
            self.assertEqual((self.cycle(CI)['refs'], self.decisions(CI)), ([ref], [ref]))
            self.restart()
        self.assertEqual((self.lookups(), len(self.launch.calls)), (lookups, 1))
        self.checks_pass()
        self.model_ends(ref, {'outcome': 'fixed', 'summary': 'fixed the test'})
        self.killed_before(conductrec, 'update_story')  # the outcome is settled, the stage is old
        self.assertEqual((self.decision(ref)['outcome'], self.stage()), ('fixed', 'ci'))
        self.step()
        self.assertEqual((self.stage(), self.decisions(CI), self.open_questions()),
                         ('merge', [ref], []))

    def test_a_kill_after_a_conflict_merges_no_second_time(self):
        self.to_merge()
        self.conflicts['1'] = FILES
        self.killed_after(epicmerge, 'merge_step')  # flow.json has the conflict, and no decision
        self.assertEqual((self.states()['1'], self.decisions(MERGE)), ('blocked', []))
        self.step()
        self.assertEqual((self.stage(), len(self.merges), len(self.decisions(MERGE))),
                         ('merge', 1, 1))
        self.assertIn('- src/app.py', self.job(self.newest(MERGE)))

    def test_a_kill_in_a_merge_conflict_decision_starts_one_decision(self):
        self.to_merge()
        self.conflicts['1'] = FILES
        self.killed_before(conductfix, 'save')
        [ref] = self.decisions(MERGE)
        self.assertEqual(self.cycle(MERGE)['refs'], [])
        for _ in range(2):  # the model runs, and a second kill comes
            self.assertIsNone(self.step())
            self.assertEqual((self.cycle(MERGE)['refs'], self.decisions(MERGE)), ([ref], [ref]))
            self.restart()
        self.assertEqual((len(self.merges), len(self.launch.calls)), (1, 1))
        self.assertEqual(self.open_questions(), [])

    def test_a_kill_in_the_merge_makes_one_merge_commit(self):
        self.to_merge()
        self.killed_after(epicmerge, 'merge_step')
        self.assertEqual((self.states()['1'], self.stage()), ('done', 'merge'))
        self.step()
        self.assertEqual(self.real_merges(), [('1', 'sha-1-1')])
        self.assertEqual((self.stage(), self.stage('2')), ('ended', 'plan'))
        self.step()
        self.assertEqual((self.opens.count('2'), len(self.merges)), (1, 1))

    def test_a_kill_between_the_merge_and_its_cleanup_runs_the_cleanup_only(self):
        self.to_merge()
        with mock.patch.object(self, 'clean', side_effect=Killed('cleanup')), \
                self.assertRaises(Killed):
            self.step()
        self.restart()
        self.assertNotIn('cleaned', self.step_info())
        self.step()
        self.assertEqual([state for _, _, state, _ in self.merges], ['running', 'done'])
        self.assertTrue(self.step_info()['cleaned'])
        self.assertEqual((self.stage(), len(self.real_merges())), ('ended', 1))

    def test_a_kill_between_the_done_merge_and_the_stage_ended_ends_it_once(self):
        self.to_merge()
        self.assertIsNone(self.step())
        self.killed_before(conductrec, 'update_story')
        self.assertEqual((self.states()['1'], self.stage()), ('done', 'merge'))
        self.step()
        self.assertEqual((self.stage(), len(self.merges), self.opens.count('2')),
                         ('ended', 1, 1))
        self.step()
        self.assertEqual(
            len(self.notes('story 1 is done: the conductor ends its stages')), 1)

    def test_a_kill_in_the_epic_publish_opens_one_request(self):
        self.to_merge()
        self.others_merged()
        self.step()
        self.killed_after(steps, 'publish_epic')
        self.assertEqual((self.stage(), self.record()['epic']), ('ended', None))
        self.assertEqual(flows.load_flow(self.flow)['state'], flows.DONE)
        self.assertEqual(self.step()['conductor'], 'quiet')
        info = flows.load_flow(self.flow)  # the watchdog starts no conductor for it
        self.assertIsNone(conductrec.pending(self.flow, flowdone.flow_finished(info), info))
        self.assertEqual((len(self.epics), self.open_questions()), (1, []))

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

    def test_a_kill_before_each_record_write_does_nothing_twice(self):
        """Story 1 passes each end stage with a failed check and a conflict, then the epic ends.
        Each new state of the record gets a kill before its first write."""
        self.ran()
        self.others_merged()
        self.checks_fail()
        seen, kills, real = set(), [], conductrec.write_json

        def write(path, rec):
            story = conductrec.story(rec, '1')
            ci = story['ci'] or {}
            step = (rec['state'], story['stage'], (ci.get('checks') or {}).get('result'),
                    json.dumps([story['fix'], story['ask'], rec['epic']], sort_keys=True))
            if step not in seen:
                seen.add(step)
                kills.append(self.stage())  # the stage that the next conductor finds
                raise Killed(step)
            real(path, rec)

        def until(test):
            for _ in range(40):
                try:
                    out = self.step()
                except Killed:
                    self.restart()
                    continue
                if test(out):
                    return out
            self.fail(f'the end did not come: {self.story()}')

        def model_publishes():
            with decide.in_folder(self.worktree('1')):
                publish.publish_run(mock.Mock(step='1', session=self.story()['run_session']))

        with mock.patch.object(conductrec, 'write_json', write):
            until(lambda out: self.cycle(CI)['refs'])
            model_publishes()
            self.checks_pass()
            self.conflicts['1'] = FILES
            self.model_ends(self.newest(CI), {'outcome': 'fixed', 'summary': 'fixed the test'})
            until(lambda out: self.cycle(MERGE)['refs'])
            model_publishes()
            epicmerge.merge_step(self.flow, '1')
            self.model_ends(self.newest(MERGE), {'outcome': 'fixed', 'summary': 'merged'})
            out = until(lambda out: out is not None)
        self.assertEqual(out['conductor'], 'quiet')  # the last kill: the flow is done already
        self.assertEqual(flows.load_flow(self.flow)['state'], flows.DONE)
        self.assertEqual(set(kills), {'ran', 'ci', 'merge', 'ended'})
        # one publish of the conductor, and one of each model
        self.assertEqual(len(self.publishes), 3)
        self.assertEqual(self.real_merges(), [('1', 'sha-1-2'), ('1', 'sha-1-3')])
        self.assertEqual(self.step_info()['merged_sha'], 'merged-sha-1-3')  # the first conflicted
        self.assertEqual((len(self.decisions(CI)), len(self.decisions(MERGE))), (1, 1))
        self.assertEqual((len(self.epics), self.open_questions()), (1, []))


class NewerRun(EndCase):
    """A newer run of the story replaces the work of the end stages."""

    def test_the_story_goes_back_to_its_run_and_publishes_again(self):
        self.to_ci()
        self.checks_fail()
        self.advance()
        ref = self.newest(CI)
        new = self.resume(self.story()['run_session'], 'run')
        self.advance()
        story = self.story()
        self.assertEqual((story['stage'], story['run_session'], story['ci']), ('run', new, None))
        self.assertEqual(self.cycle(CI)['base'], 1)
        self.assertEqual(self.stops, [self.decision(ref)['session']])  # its model works no more
        self.advance()
        self.end(new)
        self.advance()
        self.advance()
        self.assertEqual((self.stage(), self.publishes[-1][1]), ('ci', new))
        self.advance()  # the old decision does not count for the new run
        self.assertEqual((self.stage(), len(self.decisions(CI))), ('ci', 2))

    def test_its_open_question_is_cancelled(self):
        self.to_ci()
        self.checks(state='CLOSED')
        self.advance()
        self.asked('ci-other')
        new = self.resume(self.story()['run_session'], 'run')
        self.advance()
        self.assertEqual((self.story()['run_session'], self.story()['ask'],
                          self.open_questions()), (new, None, []))


    def test_the_question_of_its_model_is_cancelled(self):
        self.to_ci()
        self.checks_fail()
        self.advance()
        self.model_asks_user(CI)
        self.assertEqual(len(self.open_questions()), 1)
        self.resume(self.story()['run_session'], 'run')
        self.advance()
        self.assertEqual((self.stage(), self.open_questions()), ('run', []))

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

    def test_the_last_merge_opens_the_request_and_ends_the_flow(self):
        self.last_story()
        self.is_done(self.merge_last())
        [body] = self.epics
        for part in (request('1'), 'merged-sha-1', conductend.conductpr.END):
            self.assertIn(part, body)
        self.assertEqual(self.record()['epic'], {'pr': EPIC_PR, 'ask': None})
        self.assertEqual(self.stage(), 'ended')
        self.assertEqual(self.notes('the conductor published the epic pull request')[0]['reason'],
                         EPIC_PR)
        text = flowtext.flow_text(flowwatch.flow_next(self.flow, 0))
        self.assertEqual(text.splitlines()[-1], flowtext.FLOW_DONE)
        self.assertEqual(self.launch.calls, [])  # no model

    def test_a_restart_after_the_publish_publishes_no_second_time(self):
        self.last_story()
        self.merge_last()
        conductrec.update(self.flow, state='running', step='stories')  # a kill before its write
        self.restart()
        self.assertEqual(self.step()['conductor'], 'quiet')
        self.assertIs(conductend.epic(self.conductor, flows.load_flow(self.flow)), True)
        self.assertEqual(len(self.epics), 1)

    def test_a_flow_that_the_user_ended_gets_no_request(self):
        self.last_story()
        self.assertIsNone(self.step())
        older = flows.load_flow(self.flow)  # the read of the pass
        self.edit_flow_json(self.flow, state=flows.DONE)
        self.assertIs(conductend.epic(self.conductor, older), True)
        self.assertEqual((self.epics, flows.load_flow(self.flow)['epic'].get('pr')), ([], None))

    def test_a_failed_or_blocked_story_gives_no_request(self):
        self.to_merge()
        flows.set_step(self.flow, '3', 'failed', reason='by hand')
        self.set_done(self.flow, '2')
        self.assertIsNone(self.step())
        self.assertEqual(self.step(), {'flow': self.flow, 'conductor': 'done'})
        self.assertEqual((self.epics, self.record()['epic'], self.flow_state()),
                         ([], None, 'active'))
        [entry] = self.notes(conductend.NO_EPIC_PR)
        self.assertEqual(entry['reason'], 'these stories are not done: 3')
        self.assertIs(conductend.epic(self.conductor, flows.load_flow(self.flow)), True)
        self.assertEqual(len(self.notes(conductend.NO_EPIC_PR)), 1)

    def test_a_stopped_flow_publishes_nothing(self):
        self.last_story()
        self.step()
        for state in flows.STOP_STATES:
            self.edit_flow_json(self.flow, state=state)
            older = dict(flows.load_flow(self.flow), state='active')  # the read of the pass
            self.assertIsNone(conductend.epic(self.conductor, older))
        self.assertEqual((self.epics, self.record()['epic']), ([], None))

    def test_the_switch_stops_the_epic_step_too(self):
        self.last_story()
        self.step()
        with mock.patch.dict(os.environ, {conductend.SWITCH: 'off'}):
            self.assertIs(conductend.epic(self.conductor, flows.load_flow(self.flow)), True)
        self.assertEqual(self.epics, [])

    def test_the_request_of_an_earlier_publish_gets_the_last_stories(self):
        self.last_story()
        # a draft that the user opened before the last merge
        self.edit_flow_json(self.flow, epic={**EPIC, 'pr': EPIC_PR, 'published_at': common.now()})
        # the draft is no end: the flow is open, the pass merges, the next pass publishes
        self.assertFalse(flowdone.flow_finished(flows.load_flow(self.flow)))
        self.is_done(self.merge_last())
        self.assertEqual((self.states()['1'], len(self.epics)), ('done', 1))

    def test_a_request_that_stays_a_draft_has_its_reason_in_the_log(self):
        real = self.fake_publish_epic
        self.epic_results = [lambda: dict(real(self.flow), skipped='it stays a draft: no')]
        self.last_story()
        self.is_done(self.merge_last())
        self.assertEqual(self.notes('the conductor published the epic pull request')[0]['reason'],
                         f'{EPIC_PR}: it stays a draft: no')

    def test_a_live_session_asks_and_its_end_closes_the_flow(self):
        self.last_story()
        live = self.live()
        self.assertIsNone(self.merge_last())
        q = self.epic_asked('epic-publish')
        self.assertEqual(self.record()['epic']['pr'], EPIC_PR)
        self.assertNotIn(live, json.dumps(q))
        [entry] = self.notes('the epic is published, but its flow is not done')
        self.assertIn(live, entry['reason'])
        self.restart()
        self.assertIsNone(self.step())
        before = flows.load_flow(self.flow)
        for _ in range(2):
            self.assertIsNone(self.step())
            self.assertEqual(self.epic_asked('epic-publish')['qid'], q['qid'])
        self.assertEqual(flows.load_flow(self.flow), before)  # a pass that waits writes nothing
        self.end(live)
        self.is_done(self.step())
        self.assertEqual(self.record()['epic'], {'pr': EPIC_PR, 'ask': None})
        self.assertEqual(len(self.epics), 1)

    def test_a_kill_after_the_request_leaves_a_flow_that_the_watchdog_restarts(self):
        self.last_story()
        self.live()

        def request_then_kill():  # `design publish` saved the request, and the process died
            with flows.edit_flow(self.flow) as info:
                info['epic'].update(pr=EPIC_PR, published_at=common.now(), published_all=True)
            raise Killed('after the request')

        self.epic_results.append(request_then_kill)
        self.assertIsNone(self.step())
        with self.assertRaises(Killed):
            self.step()
        info = flows.load_flow(self.flow)
        self.assertEqual((info['state'], flowdone.flow_finished(info)), ('active', False))
        self.assertIsNotNone(conductrec.pending(self.flow, flowdone.flow_finished(info), info))

    def test_a_session_that_starts_after_the_look_keeps_the_flow_open(self):
        self.last_story()
        live = self.live()
        with mock.patch.object(conductend, 'live_sessions', return_value=[]):  # an older look
            self.assertIsNone(self.merge_last())
        self.epic_asked('epic-publish')
        self.end(live)
        self.is_done(self.step())
        self.assertEqual(len(self.epics), 1)

    def test_try_again_with_a_live_session_asks_again_and_publishes_no_second_time(self):
        self.last_story()
        self.live()
        self.merge_last()
        first = self.epic_asked('epic-publish')
        self.answer(first, TRY_AGAIN)
        self.assertIsNone(self.step())
        self.assertIsNone(self.record()['epic']['ask'])
        self.assertIsNone(self.step())
        second = self.epic_asked('epic-publish')
        self.assertNotEqual(second['qid'], first['qid'])
        self.answer(second, STOP_FLOW)
        self.assertEqual(self.step()['conductor'], 'stopped')
        self.assertEqual((self.record()['state'], len(self.epics)), ('stopped', 1))

    def test_a_kill_before_the_record_of_the_question_asks_it_once(self):
        self.last_story()
        self.live()
        with mock.patch.object(conductend, 'save_epic', side_effect=[None, Killed('ask')]):
            with self.assertRaises(Killed):
                self.merge_last()
        self.assertIsNone(self.record()['epic'])
        self.goes_on()
        self.restart()
        self.assertIsNone(self.step())
        self.epic_asked('epic-publish')
        self.assertEqual(len(self.epics), 1)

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

    def test_a_lost_network_asks_nothing_and_the_epic_is_published_again(self):
        self.last_story()
        self.epic_results = [self.refused, lambda: {'pr': None, 'skipped': 'gh: no network'}]
        with self.network_off():
            self.assertIsNone(self.merge_last())
            self.assertIsNone(self.step())
        self.assertEqual((len(self.epics), self.open_questions()), (2, []))
        self.goes_on()
        self.is_done(self.step())

    def test_a_refused_epic_asks_when_git_can_read_the_remote(self):
        self.last_story()
        self.epic_results = [self.refused, lambda: {'pr': None, 'skipped': 'gh: refused'}]
        with self.network_off(readable=True):
            self.merge_last()
            self.answer(self.epic_asked('epic-publish'), TRY_AGAIN)
            self.step()
            self.step()
            self.epic_asked('epic-no-pr')

    def test_a_stop_answer_to_a_refused_publish_stops_the_flow(self):
        self.last_story()
        self.epic_results = [self.refused]
        self.merge_last()
        self.answer(self.epic_asked('epic-publish'), STOP_FLOW)
        out = self.step()
        self.assertEqual((out['conductor'], self.record()['state']), ('stopped', 'stopped'))
        self.assertIn(self.flow_state(), flows.STOP_STATES)
        self.assertEqual(len(self.epics), 1)

    def no_request(self):
        """The host has no gh: the epic is pushed and has no request; its question."""
        self.last_story()
        self.has_gh = False
        self.assertIsNone(self.merge_last())
        self.assertEqual(self.notes('the publish of the epic opened no pull request')[0]['reason'],
                         NO_GH)
        return self.epic_asked('epic-no-pr')

    def test_no_request_can_finish_the_flow(self):
        self.answer(self.no_request(), conductend.FINISH)
        self.is_done(self.step())
        self.assertNotIn('pr', flows.load_flow(self.flow)['epic'])
        self.assertEqual((len(self.epics), self.record()['stop_reason']), (1, None))

    def test_no_request_can_try_again(self):
        q = self.no_request()
        self.has_gh = True  # the user installed it
        self.answer(q, TRY_AGAIN)
        self.assertIsNone(self.step())
        self.assertEqual(self.record()['epic'], {'pr': None, 'ask': None})
        self.is_done(self.step())
        self.assertEqual(len(self.epics), 2)

    def test_no_request_and_no_answer_stops_the_flow(self):
        questions.cancel(self.flow, 'by hand', qid=self.no_request()['qid'])
        out = self.step()
        self.assertEqual(out['conductor'], 'stopped')
        self.assertIn('no answer', out['reason'])

    def test_a_request_of_the_user_ends_the_flow_and_the_question(self):
        self.no_request()
        live = self.live()
        self.has_gh = True
        steps.publish_epic(self.flow)  # `AP design publish` by hand
        self.assertIsNone(self.step())
        self.end(live)
        self.is_done(self.step())
        self.assertEqual(self.record()['epic'], {'pr': EPIC_PR, 'ask': None})

    def test_finish_waits_for_the_end_of_a_live_session(self):
        self.answer(self.no_request(), conductend.FINISH)
        live = self.live()
        for _ in range(2):
            self.assertIsNone(self.step())
            self.goes_on()
        [entry] = self.notes(conductend.NOT_DONE_YET)
        self.assertIn(live, entry['reason'])
        self.end(live)
        self.is_done(self.step())

    def test_a_flow_that_gets_quiet_before_the_question_asks_nothing(self):
        self.last_story()
        self.step()
        with mock.patch.object(conductprompt, 'driver_question', return_value=None):
            out = conductend.ask_epic(self.conductor, 'epic-publish')
        self.assertEqual((out['conductor'], self.record()['epic']), ('quiet', None))


class ChangeRequests(EndCase):
    """Story 13 with the end stages of Story 12: a change request holds the end of a story and of
    the flow."""

    def own(self, sid='1'):
        """A batch of change requests owns the story: its stages wait."""
        conductrec.update_change(self.flow, sid, phase='revising', batch=['c1'], wanted=['c1'])

    def free(self, sid='1'):
        conductrec.update_change(self.flow, sid, phase=None, batch=[])

    def held(self, stage):
        """The story is owned: three passes change nothing, and no publish, lookup or merge runs."""
        before = (len(self.publishes), len(self.merges), self.lookups())
        self.own()
        for _ in range(3):
            self.assertIsNone(self.advance())
        self.assertEqual((self.stage(), len(self.publishes), len(self.merges), self.lookups()),
                         (stage, *before))
        self.free()

    def test_a_batch_that_owns_a_story_holds_the_publish_the_ci_wait_and_the_merge(self):
        run = self.ran()
        wt = self.worktree('1').resolve()
        self.checks_pass()
        self.held('ran')
        self.assertIsNone(self.advance())
        self.assertEqual((self.stage(), self.publishes), ('ci', [('1', run, wt)]))
        self.held('ci')
        self.assertIsNone(self.advance())
        self.assertEqual((self.stage(), self.merges), ('merge', []))
        self.held('merge')
        self.assertIsNone(self.advance())
        self.assertEqual((len(self.merges), self.states()['1']), (1, 'done'))
        self.assertEqual(self.open_questions(), [])

    def test_the_end_waits_for_a_change_request_before_the_epic_and_the_record_done(self):
        self.to_merge()
        self.others_merged()
        self.assertIsNone(self.conductor.step())  # the merge of the last story
        info = flows.load_flow(self.flow)
        self.assertEqual((self.states()['1'], self.epics), ('done', []))
        with mock.patch.object(changeapply, 'route', return_value=True) as route:
            self.assertIsNone(self.conductor.step())
            self.assertIsNone(conductend.epic(self.conductor, info))
            self.assertIsNone(conductend.finish(self.conductor, info))
            self.assertTrue(route.called)
        self.assertEqual((self.epics, self.record()['state'], self.stage()), ([], 'running', 'ended'))
        self.assertEqual(self.notes(conductend.STORIES_RAN), [])
        out = self.conductor.step()  # the change requests have no work now
        self.assertEqual(out, {'flow': self.flow, 'conductor': 'done'})
        self.assertEqual((len(self.epics), self.record()['state']), (1, 'done'))


class Texts(unittest.TestCase):
    """The driver questions of the end stages: fixed text with ids and the result class only."""

    def test_each_question_has_its_text_and_its_reason(self):
        self.assertEqual(set(conductend.WHYS), set(conductend.ASKS))
        for why in conductend.WHYS:
            with self.subTest(why=why):
                text = conductend.ask_text(why, 'f1', '2', 'closed')
                for part in ('flow f1', 'story 2', 'Stop the flow, or try again?'):
                    self.assertIn(part, text)
                self.assertEqual('closed' in text, why == 'ci-other')

    def test_each_question_of_the_epic_step_names_its_options(self):
        self.assertFalse(set(conductend.EPIC_ASKS) & set(conductend.WHYS))
        for why, (options, _reason) in conductend.EPIC_ASKS.items():
            with self.subTest(why=why):
                text = conductend.epic_text(why, 'f1')
                self.assertIn('flow f1', text)
                for option in options:
                    self.assertIn(option.lower(), text.lower().replace(' the flow with', ' with'))

    def test_a_branch_that_git_cannot_read_counts_as_published(self):
        for step in ({}, {'worktree': '/no/such/folder', 'branch': 'b', 'published_sha': 's'}):
            self.assertFalse(conductpush.unpublished(step))


if __name__ == '__main__':
    unittest.main()
