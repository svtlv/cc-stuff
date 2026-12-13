"""`flow handoff`: a worker ends and the driver waits for its session, its question or the checks
of its pull request.

The sessions are fake ones (no supervisor): a live one has the pid of this process, a lost one a
dead pid. The clock of the driver moves only with the polls of `flow next` and with `sleep`. The
checks come from a fake `gh` and `glab` on PATH.
"""
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import time
import types
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)
import temp_home  # noqa: E402,F401  (a temporary HOME, before the driver)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
from autopilot_driver import (  # noqa: E402
    ciwait, cli, common, flows, flowwatch, handoff, journal, netwait, questions, recovertext,
    sessions, waiting, watch)
from test_autopilot import python_tool  # noqa: E402
from test_autopilot_flows import git  # noqa: E402
from test_autopilot_recover import OPEN_PLAN, PLAN, TICKED_PLAN, SwitchedFlow  # noqa: E402

PROMPT = {'id': 5, 'kind': 'yesno', 'question': 'Continue?'}
NEXT = 'publish the run'
PR = 'https://github.com/o/r/pull/7'
MR = 'https://gitlab.com/o/r/-/merge_requests/7'
# a gh or glab that logs its call and prints the answer file; `error` makes it fail
FAKE_CHECKS = '''\
import json, os, sys
from pathlib import Path
with open(os.environ['FAKE_CI_CALLS'], 'a') as f:
    f.write(json.dumps([Path(sys.argv[0]).stem] + sys.argv[1:]) + '\\n')
answer = Path(os.environ['FAKE_CI_ANSWER']).read_text()
if answer == 'error':
    print('HTTP 401: bad token secret-token', file=sys.stderr)
    sys.exit(1)
print(answer)
'''


def run_check(conclusion='', status='COMPLETED'):
    """A check run of statusCheckRollup, as gh prints it."""
    return {'__typename': 'CheckRun', 'name': 'secret-check-name', 'status': status,
            'conclusion': conclusion}


def commit_status(state):
    """A commit status of statusCheckRollup."""
    return {'__typename': 'StatusContext', 'context': 'secret-check-name', 'state': state}


class Handoffs(SwitchedFlow):
    """A flow, its claims and its fake sessions; `flow next` with a clock the test moves."""

    def setUp(self):
        super().setUp()
        self.clock = time.time()
        for module in (questions, flowwatch, flows, watch, common):
            patcher = unittest.mock.patch.object(module, 'now', lambda: self.clock)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = unittest.mock.patch.object(
            flowwatch, 'time', types.SimpleNamespace(sleep=self.sleep))
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ['CLAUDE_CODE_SESSION_ID'] = 'chat-1'

    def sleep(self, seconds):
        self.clock += seconds

    def next(self, flow, timeout=3):
        return flowwatch.flow_next(flow, timeout)

    def running(self, stage='run', worker='simple-1', step=None, flow=None, **kw):
        """(flow, session) of a worker that watches a live session of the stage."""
        flow = flow or self.simple()
        flows.claim(flow, worker, stage, step)
        kind = 'run' if stage == 'run' else 'plan'
        return flow, self.add_session(flow, kind=kind, live=True, step=step, **kw)

    def hand(self, flow, worker='simple-1', then=NEXT, **what):
        return handoff.record(flow, worker, then, **what)

    def handed(self, **kw):
        """(flow, session) of a worker that handed off its live session."""
        flow, sid = self.running(**kw)
        self.hand(flow, kw.get('worker', 'simple-1'), session=sid)
        return flow, sid

    def due(self, flow, worker='simple-1'):
        record = self.flow_json(flow)['workers'][worker]['handoff']
        return handoff.due(flow, record, handoff.flow_metas(flow))

    def prompt(self, sid, **more):
        """The runner of the session asks PROMPT."""
        self.change(sid, 'state.json', status='waiting', waiting=PROMPT, seq=PROMPT['id'], **more)

    def relay(self, flow, sid, worker='simple-1'):
        return questions.add(flow, worker, 'Continue?', 'it is needed', 'choice', recommend=1,
                             session=sid, prompt=PROMPT['id'])['qid']

    def needed(self, out):
        return [(n['worker'], n['why']) for n in out['needed']]


class Record(Handoffs):

    def test_a_question_handoff_takes_no_folder_of_another_repository(self):
        flow = self.simple()
        flows.claim(flow, 'simple-1', 'plan')
        qid = self.ask(flow, 'simple-1', 'choice')
        record = self.hand(flow, question=qid)['handoff']  # the tests run outside self.repo
        self.assertEqual((record['folder'], record['branch']), (str(self.repo), self.branch))
        below = self.repo / 'docs'
        below.mkdir(exist_ok=True)
        before = os.getcwd()
        os.chdir(below)
        try:
            record = self.hand(flow, question=qid)['handoff']
        finally:
            os.chdir(before)
        self.assertEqual(record['folder'], str(self.repo.resolve()))

    def test_the_record_has_the_stage_step_branch_and_folder(self):
        flow = self.epic()
        _, sid = self.running(worker='story-1', step='1', flow=flow)
        self.add_events(self.sdir(sid), {'seq': 7, 'kind': 'commit'})
        out = self.hand(flow, 'story-1', session=sid)
        record = self.flow_json(flow)['workers']['story-1']['handoff']
        self.assertEqual(record, out['handoff'])
        self.assertEqual(record, {
            'session': sid, 'seen': {'session': sid, 'seq': 7}, 'next': NEXT, 'stage': 'run',
            'step': '1', 'branch': self.branch, 'folder': str(self.repo), 't': self.clock})
        self.assertIsNone(out['due'])
        self.assertIn('end this worker now', out['then'])

    def test_a_question_handoff_has_the_folder_of_its_story(self):
        flow = self.epic()
        self.story(flow, '1', 'planning', worktree=str(self.repo))
        flows.claim(flow, 'story-1', 'plan', '1')
        qid = self.ask(flow, 'story-1', 'choice')
        record = self.hand(flow, 'story-1', question=qid)['handoff']
        self.assertEqual((record['question'], record['stage'], record['step'], record['folder']),
                         (qid, 'plan', '1', str(self.repo)))
        self.assertNotIn('session', record)

    def test_the_next_text_is_one_short_line(self):
        flow, sid = self.running()
        record = self.hand(flow, session=sid, then=' publish\n  the   run ' + 'x' * 900)['handoff']
        self.assertTrue(record['next'].startswith('publish the run x'))
        self.assertEqual(len(record['next']), handoff.NEXT_MAX)

    def refused(self, text, flow, worker='simple-1', then=NEXT, **what):
        before = self.flow_json(flow)['workers']
        with self.assertRaises(flows.FlowError) as caught:
            handoff.record(flow, worker, then, **what)
        self.assertIn(text, str(caught.exception))
        self.assertEqual(self.flow_json(flow)['workers'], before)

    def test_the_claim_of_the_conductor_makes_no_handoff(self):
        flow = self.epic()
        flows.claim(flow, 'driver', 'run')
        self.refused('belongs to the conductor', flow, worker='driver', question='q-1')

    def test_what_is_refused(self):
        flow, sid = self.running()
        self.refused('has no active claim', flow, 'nobody', session=sid)
        self.refused('--next is empty', flow, then='  ', session=sid)
        self.refused('has no session', flow, session='20260101-000000-run-0000')
        self.refused('has no question', flow, question=f'{flow}.q9')
        other, foreign = self.running()
        self.refused('has no session', flow, session=foreign)
        flows.release(other, 'simple-1')
        self.refused('has no active claim', other, session=foreign)
        for state in ('stopped', 'done'):
            self.edit_flow_json(flow, state=state)
            self.refused(f'is {state}', flow, session=sid)

    def test_a_session_of_another_story_is_refused(self):
        flow = self.epic()
        _, first = self.running(worker='story-1', step='1', flow=flow)
        flows.claim(flow, 'story-2', 'run', '2')
        self.refused('belongs to Story 1', flow, 'story-2', session=first)

    def test_a_question_of_a_session_prompt_names_the_session(self):
        flow, sid = self.running()
        self.prompt(sid)
        qid = self.relay(flow, sid)
        self.refused(f'--session {sid}', flow, question=qid)

    def test_the_command(self):
        flow, sid = self.running()
        words = ['flow', 'handoff', '--flow', flow, '--worker', 'simple-1', '--next', NEXT]
        parser = cli.build_parser()
        for wrong in ([], ['--session', sid, '--question', f'{flow}.q1']):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                parser.parse_args(words + wrong)
        args, out = parser.parse_args(words + ['--session', sid]), io.StringIO()
        with contextlib.redirect_stdout(out):
            args.fn(args)
        self.assertEqual(json.loads(out.getvalue())['handoff']['session'], sid)


class LongRun(Handoffs):
    """The "Done when" case: no worker between the start and the end of a long run."""

    def test_no_worker_is_needed_until_the_run_ends(self):
        flow, sid = self.handed()
        self.next(flow)  # the first call of the chat
        for n in range(1, 4):  # hours pass; the run commits
            self.sleep(3 * 3600)
            self.add_events(self.sdir(sid), {'seq': n, 'kind': 'commit', 'commit': 'abc',
                                             'subject': f'task {n}'})
            out = self.next(flow)
            self.assertEqual((out['needed'], out['lapsed'], out['unwatched']), ([], [], []))
            text = flowwatch.flow_text(out)
            for line in ('WORKER NEEDED', 'QUIET WORKER', 'NO WORKER'):
                self.assertNotIn(line, text)
            self.assertEqual(self.none(flow), 'no worker, session or operation is lost')
        self.change(sid, 'state.json', status='done')
        out = self.next(flow, timeout=60)
        why = f'session {sid} is done'
        self.assertEqual(self.needed(out), [('simple-1', why)])
        self.assertFalse(out['heartbeat'])
        self.assertIn(f'WORKER NEEDED simple-1 (run): {why} · run AP flow recover --flow {flow}',
                      flowwatch.flow_text(out))
        again = self.next(flow)
        self.assertEqual((again['needed'], again['heartbeat']), ([], True))

    def test_the_same_run_without_a_handoff_shows_the_quiet_worker(self):
        flow, sid = self.running()
        self.sleep(3600)
        out = self.next(flow)
        self.assertEqual([x['session'] for x in out['unwatched']], [sid])
        self.assertEqual([x['worker'] for x in out['lapsed']], ['simple-1'])

    def test_a_session_that_the_worker_watched_last_gets_no_line(self):
        flow, sid = self.running()
        self.hand(flow, question=self.ask(flow, 'simple-1', 'choice'))
        common.write_json(self.sdir(sid) / 'worker.json',
                          {'pid': self.dead, 'worker': 'simple-1', 'ended': self.clock})
        self.sleep(3600)
        self.assertEqual(self.next(flow)['unwatched'], [])

    def test_a_new_chat_hears_it_again(self):
        flow, sid = self.handed()
        self.change(sid, 'state.json', status='done')
        self.assertTrue(self.next(flow)['needed'])
        self.assertFalse(self.next(flow)['needed'])
        os.environ['CLAUDE_CODE_SESSION_ID'] = 'chat-2'
        self.assertEqual(self.needed(self.next(flow)), [('simple-1', f'session {sid} is done')])
        self.assertFalse(self.next(flow)['needed'])

    def test_each_new_need_is_news_once(self):
        flow, sid = self.handed()
        self.prompt(sid)
        first = self.needed(self.next(flow))
        self.assertIn('asks prompt 5', first[0][1])
        self.assertEqual(self.next(flow)['needed'], [])
        self.change(sid, 'state.json', status='done', waiting=None)  # nobody started a worker
        self.assertEqual(self.needed(self.next(flow)), [('simple-1', f'session {sid} is done')])

    def test_a_kill_before_the_print_keeps_the_request(self):
        flow, sid = self.handed()
        self.change(sid, 'state.json', status='done')

        def killed(out):
            raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            flowwatch.flow_next(flow, 3, killed)
        self.assertTrue(self.next(flow)['needed'])

    def test_an_ended_story_and_a_stopped_or_done_flow_need_no_worker(self):
        flow = self.epic()
        _, sid = self.running(worker='story-1', step='1', flow=flow)
        self.hand(flow, 'story-1', session=sid)
        self.change(sid, 'state.json', status='failed')
        info = self.flow_json(flow)
        self.assertTrue(handoff.needed(flow, info, handoff.flow_metas(flow)))
        for state in ('stopped', 'done'):
            self.assertEqual(handoff.needed(flow, dict(info, state=state),
                                            handoff.flow_metas(flow)), [])
        self.story(flow, '1', 'failed')
        self.assertEqual(self.next(flow)['needed'], [])
        self.assertIn('worker story-1 has no work left: run AP flow release',
                      recovertext.recover_text(self.recover(flow)))


class DueStates(Handoffs):

    def test_each_end_of_the_session(self):
        for status in sessions.ENDED:
            with self.subTest(status=status):
                flow, sid = self.handed()
                self.assertIsNone(self.due(flow))
                self.change(sid, 'state.json', status=status)
                self.assertEqual(self.due(flow), f'session {sid} is {status}')

    def test_a_plan_session(self):
        flow, sid = self.handed(stage='plan')
        self.change(sid, 'state.json', status='done')
        self.assertEqual(self.due(flow), f'session {sid} is done')

    def test_a_lost_session(self):
        flow, sid = self.handed()
        self.change(sid, 'state.json', pid=self.dead)
        self.assertEqual(self.due(flow), f'session {sid} is lost')

    def test_a_session_that_did_not_start(self):
        flow, sid = self.handed(age=0)
        self.change(sid, 'state.json', status='starting', pid=None)
        self.assertIsNone(self.due(flow))  # its supervisor registers soon
        self.sleep(sessions.REGISTER_WAIT_S + 1)
        self.assertEqual(self.due(flow), f'session {sid} did not start')

    def test_a_session_that_is_gone(self):
        flow, sid = self.handed()
        (self.sdir(sid) / 'session.json').unlink()
        self.assertEqual(self.due(flow), f'session {sid} is gone')

    def test_a_stalled_run(self):
        flow, sid = self.running()
        self.add_events(self.sdir(sid), {'seq': 3, 'kind': 'stalled', 'minutes': 20})
        self.hand(flow, session=sid)  # the worker saw this stall already
        self.assertIsNone(self.due(flow))
        self.add_events(self.sdir(sid), {'seq': 4, 'kind': 'stalled', 'minutes': 25})
        self.assertEqual(self.due(flow), f'session {sid} is stalled: no output for 25 min')

    def test_a_prompt_with_no_question(self):
        flow, sid = self.handed()
        self.prompt(sid)
        self.assertEqual(self.due(flow),
                         f'session {sid} asks prompt 5, and no question holds it')

    def test_a_prompt_with_an_answer_on_the_way(self):
        flow, sid = self.handed()
        self.prompt(sid)
        common.write_json(self.sdir(sid) / 'answered.json', {'prompt_id': PROMPT['id']})
        self.assertIsNone(self.due(flow))

    def test_a_relayed_runner_prompt(self):
        flow, sid = self.running()
        self.prompt(sid)
        qid = self.relay(flow, sid)
        self.hand(flow, session=sid)
        out = self.next(flow)
        self.assertEqual((out['question']['qid'], out['needed']), (qid, []))
        self.assertEqual(out['waiting_for_you'], [{'worker': 'simple-1', 'qid': qid}])
        self.assertIsNone(self.due(flow))
        self.none(flow)
        questions.answer(qid, choice=1, by='user')
        self.assertTrue(list((self.sdir(sid) / 'inbox').iterdir()))  # the queue sent it
        self.assertIsNone(self.due(flow))
        self.change(sid, 'state.json', status='running', waiting=None)
        self.assertIsNone(self.due(flow))
        self.assertEqual(self.next(flow)['needed'], [])

    def test_a_question_that_waits_for_the_resumed_runner(self):
        flow, sid = self.running()
        self.prompt(sid)
        qid = self.relay(flow, sid)
        self.hand(flow, session=sid)
        new = self.add_session(flow, live=True, age=0, restore_from=sid)
        questions.rebind(flow, sid, new)
        record = common.read_json(common.flow_dir(flow) / 'questions' / 'q1.json')
        self.assertEqual((record['qid'], record['session'], record['prompt_id']), (qid, new, None))
        self.prompt(new)  # asked again, not bound yet
        self.assertIsNone(self.due(flow))

    def test_the_resume_chain(self):
        flow, sid = self.handed()
        self.change(sid, 'state.json', pid=self.dead)
        new = self.add_session(flow, live=True, age=0, restore_from=sid)
        self.assertIsNone(self.due(flow))
        self.sleep(3600)
        out = self.next(flow)
        self.assertEqual((out['needed'], out['unwatched']), ([], []))
        self.change(new, 'state.json', status='done')
        self.assertEqual(self.due(flow), f'session {new} is done')

    def test_a_resume_that_runs_now(self):
        flow, sid = self.handed()
        self.change(sid, 'state.json', pid=self.dead)
        with journal.op_lock(journal.ops_dir(sdir=self.sdir(sid)), 'resume'):
            self.assertIsNone(self.due(flow))
        self.assertEqual(self.due(flow), f'session {sid} is lost')


class QuestionHandoff(Handoffs):

    def decide(self):
        """(flow, qid) of a simple flow whose plan is done and whose decide question is open."""
        flow = self.simple()
        flows.claim(flow, 'simple-1', 'decide')
        self.add_session(flow, kind='plan', status='done', plan=PLAN)
        return flow, self.ask(flow, 'simple-1', 'decide', question='Implement the plan?',
                              options=['implement', 'stop'])

    def test_no_question_wait_while_the_question_is_open(self):
        flow, qid = self.decide()
        self.lose(flow, 'simple-1')  # a lost worker: a new one would wait for the answer
        item = self.one(flow)
        self.assertEqual(item['command'], f"AP question wait {qid} --worker {item['worker']}")
        self.hand(flow, question=qid, then='start the run after a yes')
        self.none(flow)
        out = self.next(flow)
        self.assertEqual((out['question']['qid'], out['needed'], out['lapsed']), (qid, [], []))
        self.assertEqual(out['waiting_for_you'], [{'worker': 'simple-1', 'qid': qid}])

    def test_the_answer_asks_for_a_worker(self):
        flow, qid = self.decide()
        self.hand(flow, question=qid, then='start the run after a yes')
        self.next(flow)
        questions.answer(qid, choice=1, by='user')
        why = f'{qid} is answered by user: implement'
        self.assertEqual(self.needed(self.next(flow)), [('simple-1', why)])
        item = self.one(flow)
        self.check(item, action='new-worker', worker='simple-1', stage='run', restarts=0,
                   worker_lives=False, replaces=[], folder=str(self.repo))
        self.assertEqual(item['handoff']['due'], why)
        text = item['brief']['text']
        for line in (f'handoff: {why} · branch {self.branch}',
                     'next: start the run after a yes',
                     f'first: AP flow claim --flow {flow} --worker simple-1 --stage run'):
            self.assertIn(line, text)

    def test_a_stale_cancelled_or_gone_question(self):
        flow = self.simple()
        flows.claim(flow, 'simple-1', 'plan')
        qid = self.ask(flow, 'simple-1', 'choice')
        self.hand(flow, question=qid)
        self.assertIsNone(self.due(flow))
        questions.cancel(flow, 'not needed')
        self.assertEqual(self.due(flow), f'question {qid} is cancelled')
        path = common.flow_dir(flow) / 'questions' / 'q1.json'
        common.write_json(path, dict(common.read_json(path), state='stale'))
        self.assertEqual(self.due(flow), f'question {qid} is stale')
        path.unlink()
        self.assertEqual(self.due(flow), f'question {qid} is gone')

    def test_a_user_who_stops_needs_no_new_worker(self):
        flow, qid = self.decide()
        self.hand(flow, question=qid)
        questions.answer(qid, choice=2, by='user')
        out = self.recover(flow)
        self.assertEqual(out['items'], [])
        self.assertIn('worker simple-1 has no work left', recovertext.recover_text(out))

    def test_a_lost_session_while_the_question_is_open(self):
        flow, sid = self.running(stage='plan')
        self.hand(flow, question=self.ask(flow, 'simple-1', 'choice'))
        self.change(sid, 'state.json', pid=self.dead)
        self.check(self.one(flow), action='resume', worker='simple-1', command=f'AP resume {sid}')


class Claims(Handoffs):

    def claim_of(self, flow, worker='simple-1'):
        return self.flow_json(flow)['workers'][worker]

    def test_the_same_claim_again_ends_the_handoff(self):
        flow, _ = self.handed()
        out = flows.claim(flow, 'simple-1', 'run')
        self.assertNotIn('handoff', out)
        self.assertNotIn('handoff', self.claim_of(flow))
        self.assertEqual((out['restarts'], out['replaced']), (0, []))

    def test_a_claim_of_the_next_stage_ends_the_handoff(self):
        flow, _ = self.handed()
        flows.claim(flow, 'simple-1', 'publish')
        self.assertNotIn('handoff', self.claim_of(flow))

    def test_another_label_takes_the_part_over_with_no_restart(self):
        for stage in ('run', 'publish'):
            with self.subTest(stage=stage):
                flow, _ = self.handed()
                out = flows.claim(flow, 'simple-2', stage)
                self.assertEqual((out['replaced'], out['restarts']), (['simple-1'], 0))
                self.assertEqual(self.claim_of(flow)['state'], 'released')
                self.assertEqual(self.flow_json(flow)['restarts'], {})

    def test_a_handoff_of_another_story_stays(self):
        flow = self.epic()
        _, sid = self.running(worker='story-1', step='1', flow=flow)
        self.hand(flow, 'story-1', session=sid)
        flows.claim(flow, 'story-2', 'run', '2')
        self.assertIn('handoff', self.claim_of(flow, 'story-1'))

    def test_flow_status_shows_the_wait(self):
        flow, sid = self.handed()
        claim = waiting.status_view(flow)['claims'][0]
        self.assertEqual((claim['activity'], claim['handoff']['session']), ('handed off', sid))
        self.prompt(sid)
        qid = self.relay(flow, sid)
        claim = waiting.status_view(flow)['claims'][0]
        self.assertEqual(claim['activity'], f'waiting for you: {qid}')


class Recovery(Handoffs):

    def test_a_live_session_has_no_item(self):
        flow, _ = self.handed()
        self.sleep(3600)
        self.none(flow)

    def test_a_prompt_gives_a_watch_item_at_once(self):
        flow, sid = self.running()
        common.write_json(self.sdir(sid) / 'worker.json',  # the worker watched a moment ago
                          {'pid': self.dead, 'worker': 'simple-1', 'ended': self.clock})
        self.hand(flow, session=sid)
        self.prompt(sid)
        self.check(self.one(flow), action='watch', worker='simple-1', restarts=0,
                   why=f'session {sid} asks prompt 5, and no question holds it',
                   command=f'AP next {sid} --worker simple-1 --catch-up')

    def test_a_failed_run_counts_no_restart(self):
        flow, sid = self.handed()
        self.edit_flow_json(flow, restarts={'run:-': 3})
        self.change(sid, 'state.json', status='failed', last_error='boom')
        item = self.one(flow)
        self.check(item, action='resume', worker='simple-1', restarts=0,
                   command=f'AP resume {sid}')
        self.assertNotIn('ask a recovery question', recovertext.recover_text(self.recover(flow)))

    def test_a_done_story_run_gives_its_publish_to_the_same_label(self):
        flow = self.epic()
        self.story(flow, '1', 'running', worktree=str(self.repo))
        _, sid = self.running(worker='story-1', step='1', flow=flow)
        self.hand(flow, 'story-1', session=sid, then='publish, then merge')
        self.change(sid, 'state.json', status='done')
        item = next(i for i in self.recover(flow)['items'] if i['step'] == '1')
        self.check(item, action='new-worker', worker='story-1', stage='publish', restarts=0,
                   command=f'AP publish {sid} --step 1 --worker story-1')
        for line in (f'handoff: session {sid} is done', 'next: publish, then merge',
                     'role: story 1'):
            self.assertIn(line, item['brief']['text'])


class SwitchedHandoff(Handoffs):
    """An account switch stops a session with no end status: the driver still waits."""

    def setUp(self):
        super().setUp()
        self.flow = self.simple()
        self.write(PLAN, OPEN_PLAN)
        git(self.repo, 'add', '.')
        git(self.repo, 'commit', '-qm', 'add the plan')
        flows.claim(self.flow, 'simple-1', 'run')
        self.session = self.of_chat(self.flow, live=True)
        self.hand(self.flow, session=self.session)
        self.switch(self.flow, 'a', 'b')

    def lose_session(self):
        self.change(self.session, 'state.json', pid=self.dead)

    def test_an_open_move_is_no_loss(self):
        self.add_op(self.flow, 'account-switch', params={'switch': 'x'},
                    data={'moves': {self.session: {'parts': ['claude']}}})
        self.lose_session()
        self.assertIsNone(self.due(self.flow))
        self.is_switch(self.one(self.flow), self.session)  # the item of the chat, no worker

    def test_a_move_that_failed_gives_its_resume(self):
        self.lose_session()
        self.outcome(self.flow, self.session, 'failed', 'no login')
        self.assertIsNone(self.due(self.flow))
        item = self.one(self.flow)
        self.check(item, action='resume', worker='simple-1', restarts=0,
                   command=f'AP resume {self.session}')
        self.assertIn('did not start again: no login', item['why'])

    def test_a_blocked_move_stays_blocked(self):
        self.write(PLAN, TICKED_PLAN)  # ticked work with no commit: the session cannot move
        self.write('cache.py', 'print(1)\n')
        self.assertIsNone(self.due(self.flow))
        item = self.one(self.flow)
        self.assertEqual(item['action'], 'blocked')
        self.assertIn('cannot move', item['why'])


class EndsThatWait(Handoffs):
    """An end that must not just start the run again."""

    def test_a_wait_that_is_over_leaves_no_record(self):
        flow, sid = self.running()
        self.change(sid, 'state.json', status='done')
        out = self.hand(flow, session=sid)
        self.assertEqual((out['handoff'], out['due']), (None, f'session {sid} is done'))
        self.assertIn('do not end', out['then'])
        self.assertNotIn('handoff', self.flow_json(flow)['workers']['simple-1'])
        self.assertEqual(self.next(flow)['needed'], [])

    def test_a_wait_that_is_over_ends_the_handoff_before_it(self):
        flow, sid = self.handed()
        self.change(sid, 'state.json', status='done')
        self.hand(flow, session=sid)
        self.assertNotIn('handoff', self.flow_json(flow)['workers']['simple-1'])

    def test_a_stopped_session_is_blocked_until_the_user_wants_it(self):
        flow, sid = self.handed()
        self.change(sid, 'state.json', status='stopped')
        self.assertEqual(self.needed(self.next(flow)), [('simple-1', f'session {sid} is stopped')])
        item = self.one(flow)
        self.check(item, action='blocked', why=f'session {sid} was stopped', command=None)
        self.assertIn(f'Run AP resume {sid} only when the user wants', item['user_step'])

    def test_a_long_limit_is_blocked_until_its_reset(self):
        flow, sid = self.handed()
        self.change(sid, 'state.json', status='failed',
                    limit={'tool': 'claude', 'handled_by': 'agent',
                           'resets_at': self.clock + 90000})
        item = self.one(flow)
        self.check(item, action='blocked', command=None)
        self.assertIn(f'session {sid} hit a usage limit that resets at', item['why'])
        self.assertIn('Ask the user first', item['user_step'])
        self.sleep(90001)
        self.check(self.one(flow), action='resume', command=f'AP resume {sid}')

    def test_after_3_failed_runs_the_worker_asks_before_a_new_start(self):
        flow, sid = self.handed()
        self.change(sid, 'state.json', status='failed')
        self.add_session(flow, status='failed', age=300)
        self.assertNotIn('ask a recovery question', self.one(flow)['why'])
        self.add_session(flow, status='failed', age=200)
        self.assertIn('3 runs of this part failed: ask a recovery question',
                      self.one(flow)['brief']['text'])

    def test_a_queued_story_gets_the_stage_of_its_answered_question(self):
        flow = self.epic()
        flows.claim(flow, 'story-3', 'plan', '3')
        qid = self.ask(flow, 'story-3', 'choice')
        self.hand(flow, 'story-3', question=qid)
        questions.answer(qid, choice=1, by='user')
        item = next(i for i in self.recover(flow)['items'] if i['step'] == '3')
        self.check(item, action='new-worker', worker='story-3', stage='plan')


class Checks(Handoffs):
    """`flow handoff --ci` with a fake gh and glab on PATH."""

    def setUp(self):
        super().setUp()
        base = Path(self.tmp.name)
        fakebin = base / 'ci-bin'
        fakebin.mkdir()
        for tool in ('gh', 'glab'):
            python_tool(fakebin / tool, FAKE_CHECKS)
        self.calls_file, self.answer_file = base / 'ci-calls.jsonl', base / 'ci-answer'
        patcher = unittest.mock.patch.dict(os.environ, {
            'PATH': f"{fakebin}{os.pathsep}{os.environ['PATH']}",
            'FAKE_CI_CALLS': str(self.calls_file), 'FAKE_CI_ANSWER': str(self.answer_file)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.github('OPEN', run_check(status='IN_PROGRESS'))

    def github(self, state, *rows):
        self.answer_file.write_text(json.dumps({'state': state, 'statusCheckRollup': list(rows)}))

    def gitlab(self, state, pipeline=None):
        self.answer_file.write_text(json.dumps(
            {'state': state, 'head_pipeline': pipeline and {'status': pipeline}}))

    def calls(self):
        """The command lines that the fake tools got."""
        if not self.calls_file.exists():
            return []
        return [json.loads(line) for line in self.calls_file.read_text().splitlines()]

    def wait_ci(self, url=PR, worker='simple-1', step=None, flow=None):
        """The flow of a worker that handed off the checks of url after its publish."""
        flow = flow or self.simple()
        flows.claim(flow, worker, 'publish', step)
        self.hand(flow, worker, ci=url, then='report the checks')
        return flow

    def look(self, flow, after=61):
        """One poll of the checks `after` seconds from now; why a worker is needed, or None."""
        self.sleep(after)
        handoff.poll_checks(flow)
        return self.due(flow)

    def published(self, flow, step=None):
        """A done run whose pull request is published; its session."""
        sid = self.add_session(flow, status='done', plan=PLAN, step=step)
        common.log_decision(self.sdir(sid), kind='decision', by='autopilot',
                            text=f'Opened pull request {PR} (feature into master)')
        return sid


class CheckRecord(Checks):

    def test_the_record(self):
        flow = self.simple()
        flows.claim(flow, 'simple-1', 'publish')
        out = self.hand(flow, ci=f' {PR} ', then='report the checks')
        record = self.flow_json(flow)['workers']['simple-1']['handoff']
        self.assertEqual(record, {
            'ci': PR, 'next': 'report the checks', 'stage': 'publish', 'step': None,
            'branch': self.branch, 'folder': str(self.repo), 't': self.clock})
        self.assertEqual((out['handoff'], out['due'], self.calls()), (record, None, []))

    def test_what_is_refused(self):
        flow = self.simple()
        flows.claim(flow, 'simple-1', 'publish')
        for url, text in (
                ('', 'needs the URL'), ('--repo=x', 'needs the URL'),
                ('https://github.com/o/r', 'needs the URL'),
                ('https://secret@github.com/o/r/pull/7', 'needs the URL'),
                (f'{PR}?token=secret', 'needs the URL'),
                ('https://example.com/o/r/pull/7', 'not GitHub or GitLab')):
            with self.subTest(url=url), self.assertRaises(flows.FlowError) as caught:
                self.hand(flow, ci=url)
            self.assertIn(text, str(caught.exception))
            self.assertNotIn('secret', str(caught.exception))
        with unittest.mock.patch.object(ciwait.shutil, 'which', return_value=None):
            for url, tool in ((PR, 'gh'), (MR, 'glab')):
                with self.assertRaisesRegex(flows.FlowError, f'install {tool} and log in'):
                    self.hand(flow, ci=url)
        self.assertNotIn('handoff', self.flow_json(flow)['workers']['simple-1'])

    def test_the_command(self):
        flow = self.simple()
        flows.claim(flow, 'simple-1', 'publish')
        words = ['flow', 'handoff', '--flow', flow, '--worker', 'simple-1', '--next', NEXT]
        parser = cli.build_parser()
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parser.parse_args(words + ['--ci', PR, '--session', 'x'])
        args, out = parser.parse_args(words + ['--ci', PR]), io.StringIO()
        with contextlib.redirect_stdout(out):
            args.fn(args)
        self.assertEqual(json.loads(out.getvalue())['handoff']['ci'], PR)


class CheckResults(Checks):

    def test_each_github_result(self):
        passed, failed = f'the checks of {PR} passed', f'the checks of {PR} failed'
        for state, rows, why in (
                ('OPEN', [run_check(status='IN_PROGRESS')], None),
                ('OPEN', [run_check('FAILURE'), run_check(status='QUEUED')], None),  # one runs
                ('OPEN', [commit_status('PENDING')], None),
                ('OPEN', [commit_status('EXPECTED')], None),
                ('OPEN', [run_check('SUCCESS'), run_check('SKIPPED'), run_check('NEUTRAL'),
                          commit_status('SUCCESS')], passed),
                ('OPEN', [run_check('SUCCESS'), run_check('FAILURE')], f'{failed} (1 of 2)'),
                ('OPEN', [run_check('CANCELLED'), commit_status('ERROR')], f'{failed} (2 of 2)'),
                ('OPEN', [run_check('TIMED_OUT')], f'{failed} (1 of 1)'),
                ('MERGED', [run_check(status='IN_PROGRESS')], f'{PR} is merged'),
                ('CLOSED', [], f'{PR} is closed with no merge')):
            with self.subTest(state=state, rows=rows):
                self.github(state, *rows)
                self.assertEqual(self.look(self.wait_ci()), why)
        self.assertEqual(self.calls()[0],
                         ['gh', 'pr', 'view', PR, '--json', 'state,statusCheckRollup'])

    def test_each_gitlab_result(self):
        passed, failed = f'the checks of {MR} passed', f'the checks of {MR} failed'
        for state, pipeline, why in (
                ('opened', 'created', None), ('opened', 'pending', None),
                ('opened', 'running', None), ('locked', 'running', None),
                ('opened', 'success', passed), ('opened', 'skipped', passed),
                ('opened', 'failed', failed), ('opened', 'canceled', failed),
                ('opened', 'manual', f'the pipeline of {MR} waits for a manual job'),
                ('merged', 'success', f'{MR} is merged'),
                ('closed', None, f'{MR} is closed with no merge')):
            with self.subTest(state=state, pipeline=pipeline):
                self.gitlab(state, pipeline)
                self.assertEqual(self.look(self.wait_ci(MR)), why)
        self.assertEqual(self.calls()[0], [
            'glab', 'mr', 'view', '7', '--repo', 'https://gitlab.com/o/r', '--output', 'json'])

    def test_no_checks_count_after_5_minutes(self):
        for answer, url in ((lambda: self.github('OPEN'), PR),
                            (lambda: self.gitlab('opened'), MR)):
            with self.subTest(url=url):
                answer()
                flow = self.wait_ci(url)
                self.assertIsNone(self.look(flow))
                self.assertIsNone(self.look(flow, after=200))
                self.assertEqual(self.look(flow), f'{url} has no checks')

    def test_ten_lookup_errors_in_a_row(self):
        flow = self.wait_ci()
        for answer in ('error', 'not json', '[]'):
            self.answer_file.write_text(answer)
            for _ in range(3):
                self.assertIsNone(self.look(flow))
        self.github('OPEN', run_check(status='IN_PROGRESS'))
        self.assertIsNone(self.look(flow))  # a good lookup starts the count again
        self.answer_file.write_text('error')
        for _ in range(ciwait.MAX_ERRORS - 1):
            self.assertIsNone(self.look(flow))
        self.assertEqual(self.look(flow),
                         f'cannot read the checks of {PR}: the lookup failed 10 times')
        self.assertNotIn('secret', json.dumps(self.flow_json(flow)))

    def errors(self, flow):
        """The failed lookups that count."""
        return self.flow_json(flow)['workers']['simple-1']['handoff']['checks']['errors']

    def test_a_lookup_with_no_network_is_no_error(self):
        flow = self.wait_ci()
        self.answer_file.write_text('error')
        for _ in range(3):
            self.look(flow)
        with unittest.mock.patch.object(netwait, 'online', return_value=False) as online:
            for _ in range(2 * ciwait.MAX_ERRORS):
                self.assertIsNone(self.look(flow))
        self.assertEqual({call.args for call in online.call_args_list}, {(PR,)})
        self.assertEqual(self.errors(flow), 3)  # they stay, but no new one counts
        self.github('OPEN', run_check('SUCCESS'))
        self.assertEqual(self.look(flow), f'the checks of {PR} passed')

    def test_the_lookup_errors_with_the_network_on_still_end_the_wait(self):
        flow = self.wait_ci()
        self.answer_file.write_text('error')
        with unittest.mock.patch.object(netwait, 'online', return_value=False):
            for _ in range(ciwait.MAX_ERRORS):
                self.look(flow)
        for _ in range(ciwait.MAX_ERRORS - 1):
            self.assertIsNone(self.look(flow))
        self.assertIn('the lookup failed 10 times', self.look(flow))

    def test_a_good_lookup_needs_no_network_check(self):
        with unittest.mock.patch.object(netwait, 'online') as online:
            self.look(self.wait_ci())
        online.assert_not_called()

    def test_the_network_check_goes_to_the_proxy_or_the_host_of_the_request(self):
        flow = self.wait_ci(MR)
        self.answer_file.write_text('error')
        proxy = {'https': 'http://proxy.example:3128'}
        for proxies, where in (({}, ('gitlab.com', 443)), (proxy, ('proxy.example', 3128))):
            with self.subTest(where=where), unittest.mock.patch.dict(os.environ), \
                    unittest.mock.patch.object(netwait.urllib.request, 'getproxies',
                                               return_value=proxies), \
                    unittest.mock.patch.object(netwait.urllib.request, 'proxy_bypass',
                                               return_value=False), \
                    unittest.mock.patch.object(netwait, 'connects',
                                               return_value=False) as connects:
                del os.environ['AUTOPILOT_NET_CHECK']
                self.look(flow)
                connects.assert_called_once_with(*where)
        self.assertEqual(self.errors(flow), 0)

    def test_no_check_name_reaches_the_record(self):
        self.github('OPEN', run_check('FAILURE'))
        flow = self.wait_ci()
        self.look(flow)
        self.assertNotIn('secret', json.dumps(self.flow_json(flow)))


class CheckPolls(Checks):

    def test_one_lookup_a_minute_until_the_result(self):
        flow = self.wait_ci()
        handoff.poll_checks(flow)
        self.look(flow, after=59)
        self.assertEqual(len(self.calls()), 0)  # the first one comes a minute after the handoff
        for after, count in ((1, 1), (30, 1), (30, 2), (59, 2), (1, 3)):
            self.look(flow, after=after)
            self.assertEqual(len(self.calls()), count)
        self.github('OPEN', run_check('SUCCESS'))
        self.look(flow)
        self.github('OPEN', run_check('FAILURE'))
        self.assertEqual(self.look(flow, after=3600), f'the checks of {PR} passed')
        self.assertEqual(len(self.calls()), 4)  # a result stays

    def test_a_long_wait_needs_no_worker(self):
        flow = self.simple()
        self.published(flow)
        self.wait_ci(flow=flow)
        self.next(flow)  # the first call of the chat
        for n in range(1, 4):  # hours pass; the checks still run
            self.sleep(3 * 3600)
            out = self.next(flow)
            self.assertEqual((out['needed'], out['lapsed'], out['unwatched']), ([], [], []))
            self.assertEqual(len(self.calls()), n)
            self.assertEqual(self.none(flow), 'no worker, session or operation is lost')
        self.github('OPEN', run_check('SUCCESS'))
        self.sleep(61)
        out = self.next(flow, timeout=60)
        why = f'the checks of {PR} passed'
        self.assertEqual(self.needed(out), [('simple-1', why)])
        self.assertIn(f'WORKER NEEDED simple-1 (publish): {why} · run AP flow recover --flow '
                      f'{flow}', flowwatch.flow_text(out))
        self.assertTrue(self.next(flow)['heartbeat'])
        claim = waiting.status_view(flow)['claims'][0]
        self.assertEqual((claim['activity'], claim['handoff']['checks']['result']),
                         ('handed off', 'passed'))

    def test_an_ended_story_and_a_stopped_or_done_flow_get_no_lookup(self):
        flow = self.epic()
        self.wait_ci(worker='story-1', step='1', flow=flow)
        self.story(flow, '1', 'failed')
        others = []
        for state in ('stopped', 'done'):
            others.append(self.wait_ci())
            self.edit_flow_json(others[-1], state=state)
        self.sleep(61)
        for each in (flow, *others):
            handoff.poll_checks(each)
        self.assertEqual(self.calls(), [])

    def test_a_claim_during_the_lookup_gets_no_result(self):
        flow = self.wait_ci()

        def hands_off_again(url, folder=None):
            self.sleep(1)
            flows.claim(flow, 'simple-1', 'publish')
            self.hand(flow, ci=PR)
            return {'result': 'passed'}
        with unittest.mock.patch.object(ciwait, 'look_up', hands_off_again):
            self.look(flow)
        self.assertNotIn('checks', self.flow_json(flow)['workers']['simple-1']['handoff'])


class CheckRecovery(Checks):

    def test_a_published_simple_flow_gets_a_worker_for_the_result(self):
        flow = self.simple()
        self.published(flow)
        self.assertIn('it is finished', self.none(flow))
        self.wait_ci(flow=flow)
        self.assertEqual(self.none(flow), 'no worker, session or operation is lost')
        self.github('OPEN', run_check('FAILURE'))
        why = f'the checks of {PR} failed (1 of 1)'
        self.assertEqual(self.look(flow), why)
        item = self.one(flow)
        self.check(item, action='new-worker', worker='simple-1', stage='publish', restarts=0,
                   why=why, folder=str(self.repo),
                   command=f'AP flow claim --flow {flow} --worker simple-1 --stage publish')
        for line in (f'handoff: {why} · branch {self.branch}', 'next: report the checks'):
            self.assertIn(line, item['brief']['text'])

    def test_the_final_pull_request_gets_a_worker_for_the_result(self):
        flow = self.epic('1', '2', '3')
        info = self.flow_json(flow)
        self.edit_flow_json(flow, epic=dict(info['epic'], pr=PR, published_at=self.clock))
        flows.claim(flow, 'final-1', 'report')
        self.hand(flow, 'final-1', ci=PR, then='report the epic')
        self.none(flow)
        self.github('OPEN', run_check('SUCCESS'))
        self.sleep(61)
        handoff.poll_checks(flow)
        self.check(self.one(flow), action='new-worker', worker='final-1', stage='report')

    def story_with_a_request(self):
        """(flow, the merge item) of a story whose published run has an open pull request."""
        flow = self.epic()
        self.story(flow, '1', 'running', worktree=str(self.repo))
        sid = self.published(flow, step='1')
        self.story(flow, '1', 'running', pr=PR, published_session=sid, published_status='done',
                   published_sha='abc')
        flows.claim(flow, 'story-1', 'publish', '1')
        items = [i for i in self.recover(flow)['items'] if i['step'] == '1']
        return flow, items[0]

    def story_items(self, flow):
        return [i for i in self.recover(flow)['items'] if i['step'] == '1']

    def test_the_checks_of_a_stopped_run_do_not_resume_it(self):
        flow = self.epic()
        self.story(flow, '1', 'running', worktree=str(self.repo))
        sid = self.published(flow, step='1')
        self.change(sid, 'state.json', status='stopped')
        self.story(flow, '1', 'running', pr=PR, published_session=sid,
                   published_status='stopped', published_sha='abc')
        self.wait_ci(worker='story-1', step='1', flow=flow)
        self.github('OPEN', run_check('SUCCESS'))
        self.sleep(61)
        handoff.poll_checks(flow)
        item, = self.story_items(flow)
        self.check(item, action='new-worker', worker='story-1', stage='publish',
                   why=f'the checks of {PR} passed')
        self.assertNotIn('AP resume', item['brief']['text'])

    def test_no_merge_before_the_checks_end(self):
        flow, item = self.story_with_a_request()
        merge = f'AP design merge 1 --flow {flow} --worker story-1'
        self.assertEqual((item['stage'], item['command']), ('merge', merge))
        self.hand(flow, 'story-1', ci=PR, then='merge the story')
        for _ in range(3):
            self.sleep(3600)
            handoff.poll_checks(flow)
            self.assertEqual(self.story_items(flow), [])
        self.github('OPEN', run_check('SUCCESS'))
        self.sleep(61)
        handoff.poll_checks(flow)
        item, = self.story_items(flow)
        self.check(item, action='new-worker', worker='story-1', stage='merge', command=merge,
                   restarts=0)
        self.assertIn(f'handoff: the checks of {PR} passed', item['brief']['text'])

    def test_which_results_give_the_merge(self):
        flow, _ = self.story_with_a_request()
        self.hand(flow, 'story-1', ci=PR, then='merge the story')
        claim = f'AP flow claim --flow {flow} --worker story-1 --stage publish --step 1'
        merge = f'AP design merge 1 --flow {flow} --worker story-1'
        for result in ciwait.WHY:
            with self.subTest(result=result):
                workers = self.flow_json(flow)['workers']
                workers['story-1']['handoff']['checks'] = {'result': result}
                self.edit_flow_json(flow, workers=workers)
                item, = self.story_items(flow)
                if result in ('passed', 'none', 'merged'):
                    self.assertEqual(item['command'], merge)
                else:
                    self.assertEqual(item['command'], claim)
                    self.assertIn('look at the request before any merge', item['why'])

    def test_a_story_has_no_worker_during_its_long_run_and_its_long_ci_wait(self):
        flow = self.epic()
        self.story(flow, '1', 'running', worktree=str(self.repo))
        _, sid = self.running(worker='story-1', step='1', flow=flow)
        self.hand(flow, 'story-1', session=sid)
        self.next(flow)  # the first call of the chat

        def hours_with_no_worker():
            for _ in range(3):
                self.sleep(3 * 3600)
                out = self.next(flow)
                self.assertEqual((out['needed'], out['lapsed'], out['unwatched'], out['lost']),
                                 ([], [], [], []))
                self.assertEqual(self.story_items(flow), [])

        hours_with_no_worker()
        self.change(sid, 'state.json', status='done')
        self.assertEqual(self.needed(self.next(flow, timeout=60)),
                         [('story-1', f'session {sid} is done')])
        # the new worker publishes, hands the checks off and ends
        flows.claim(flow, 'story-1', 'publish', '1')
        common.log_decision(self.sdir(sid), kind='decision', by='autopilot',
                            text=f'Opened pull request {PR} (feature into master)')
        self.story(flow, '1', 'running', pr=PR, published_session=sid, published_status='done',
                   published_sha='abc')
        self.hand(flow, 'story-1', ci=PR, then='merge the story')
        hours_with_no_worker()
        self.github('OPEN', run_check('SUCCESS'))
        self.sleep(61)
        self.assertEqual(self.needed(self.next(flow, timeout=60)),
                         [('story-1', f'the checks of {PR} passed')])


if __name__ == '__main__':
    unittest.main()
