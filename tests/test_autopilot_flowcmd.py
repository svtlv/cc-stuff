"""Autopilot 2: triage (flow kind), the approved epic revision, flow stop, story names and the
inline loop of one chat that is orchestrator and worker at once."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest
import unittest.mock

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / 'autopilot/skills/autopilot/scripts/autopilot.py'
sys.path.insert(0, str(DRIVER.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from autopilot_driver import common, flowcmd, flows, questions, steps  # noqa: E402
import test_autopilot  # noqa: E402  (a module import: its test classes do not run twice)
from test_autopilot_flows import DESIGN  # noqa: E402
from test_autopilot_flowwatch import FlowState, dead_pid  # noqa: E402
from test_autopilot_questions import default_policy  # noqa: E402
from test_autopilot_steps import EpicRepo, SMALL  # noqa: E402


class Triage(FlowState):

    def test_a_flow_without_a_kind_waits_for_triage(self):
        out = self.ap('flow', 'start', '--task', 'build the digest platform')
        flow = out['flow']
        self.assertEqual((out['kind'], out['stage']), ('pending', 'triage'))
        # the triage question has a flow ID for the queue
        q = questions.add(flow, 'orchestrator', 'One story or an epic?', 'two parts',
                          'triage', options=['one story', 'an epic'], recommend=2)
        self.assertEqual(q['head'], True)
        wait = f'flow {flow} waits for triage: record the result first with flow kind'
        self.write('docs/plans/x.md', '# Plan: x\n\n### Task 1: a\n\n- [ ] a\n')
        for argv in (('plan', '--desc', 'x', '--flow', flow),
                     ('run', '--plan', 'docs/plans/x.md', '--flow', flow),
                     ('plan-review', 'docs/plans/x.md', '--flow', flow),
                     ('design', 'start', DESIGN, '--flow', flow)):
            with self.subTest(command=argv[0]):
                code, err = self.ap(*argv, ok=False)
                self.assertEqual(code, 1)
                self.assertIn(wait, err['error'])
        questions.answer(q['qid'], choice=2, by='user')
        kind = self.ap('flow', 'kind', '--flow', flow, '--kind', 'complex', '--reason', 'an epic')
        self.assertEqual(kind, {'flow': flow, 'kind': 'complex', 'stage': 'design'})
        info = self.flow_json(flow)
        self.assertEqual((info['kind'], info['stage'], info['triage']['reason']),
                         ('complex', 'design', 'an epic'))
        code, err = self.ap('flow', 'kind', '--flow', flow, '--kind', 'simple', ok=False)
        self.assertEqual(err['error'], f'flow {flow} is complex already: triage records its '
                                       'result once')
        notes = [json.loads(line).get('text') for line in (self.state / 'flows' / flow /
                 'decisions.jsonl').read_text(encoding='utf-8').splitlines()]
        self.assertIn('triage: an epic (complex)', notes)

    def test_a_flow_with_a_kind_skips_triage(self):
        out = self.ap('flow', 'start', '--kind', 'simple', '--task', 'add caching')
        self.assertEqual((out['kind'], out['stage']), ('simple', 'plan'))
        code, err = self.ap('flow', 'kind', '--flow', out['flow'], '--kind', 'complex', ok=False)
        self.assertIn('is simple already', err['error'])


class DesignApproval(EpicRepo):

    def test_design_start_takes_only_the_approved_revision(self):
        self.write(DESIGN, SMALL)
        flow = flows.start_flow('complex', 'build the digest platform', str(self.repo))['flow']
        simple = flows.start_flow('simple', 'x', str(self.repo))['flow']
        with self.assertRaisesRegex(questions.QuestionError, 'only a complex flow has an epic'):
            questions.add(simple, 'design-1', 'Start the stories?', 'ready', 'design',
                          recommend=1, approve_design=str(self.repo / DESIGN))
        with self.assertRaisesRegex(flows.FlowError, 'the epic has no accepted revision'):
            steps.start_epic(flow, self.repo / DESIGN)
        ask = ('design-1', 'Start the stories of this epic?', 'the design is ready', 'design')
        first = questions.add(flow, *ask, recommend=1, approve_design=str(self.repo / DESIGN))
        self.assertEqual((first['kind'], first['options']), ('yesno', ['yes', 'no']))
        questions.answer(first['qid'], choice=2, by='user')  # no: nothing is accepted
        self.assertIsNone(self.flow_json(flow).get('accepted_design'))
        # the CLI form, answered yes: the blob hash of the file is the accepted revision
        q = self.ap('question', 'add', '--flow', flow, '--from', 'design-1', '--question',
                    'Start the stories of this epic?', '--approve-design', DESIGN,
                    '--recommend', '1', '--reason', 'revised', '--decision', 'design')
        blob = git(self.repo, 'hash-object', DESIGN)
        self.assertEqual(q['design_review'], {'path': DESIGN, 'blob': blob})
        out = self.ap('question', 'answer', q['qid'], '--choice', '1', '--by', 'user')
        self.assertEqual((out['accepted']['path'], out['accepted']['blob'],
                          out['accepted']['by']), (DESIGN, blob, 'user'))
        self.assertEqual(self.ap('flow', 'status', '--flow', flow)['accepted_design']['blob'],
                         blob)
        # a change after the approval needs a new design-review question
        self.write(DESIGN, SMALL + '\nOne more line.\n')
        with self.assertRaisesRegex(flows.FlowError, 'changed after its approval'):
            steps.start_epic(flow, self.repo / DESIGN)
        self.write(DESIGN, SMALL)  # the approved bytes again
        self.assertEqual(steps.start_epic(flow, self.repo / DESIGN)['epic'], 'epic/digest')

    def test_an_approval_question_must_be_yes_or_no(self):
        self.write(DESIGN, SMALL)
        flow = flows.start_flow('complex', 'x', str(self.repo))['flow']
        with self.assertRaisesRegex(questions.QuestionError, 'asks a yes/no question'):
            questions.add(flow, 'design-1', 'Start?', 'ready', 'design', kind='draft',
                          recommend=1, approve_design=str(self.repo / DESIGN))
        with self.assertRaisesRegex(questions.QuestionError, 'epic file not found'):
            questions.add(flow, 'design-1', 'Start?', 'ready', 'design', recommend=1,
                          approve_design=str(self.repo / 'none.md'))


def git(cwd, *args):
    return subprocess.run(['git', *args], cwd=cwd, check=True, capture_output=True,
                          text=True).stdout.strip()


class StoppedFlow(FlowState):

    def test_a_stopped_flow_refuses_every_runner_launch(self):
        flow = self.design_flow(text=SMALL)
        run = self.make_session(flow, '20261201-100000-run-aaaa', status='stopped',
                                pid=dead_pid(), kind='run')
        out = self.ap('flow', 'stop', '--flow', flow, '--reason', 'the user said stop')
        # nothing runs and nobody claims: the flow is stopped at once
        self.assertEqual((out['state'], out['sessions'], out['cancelled']), ('stopped', [], []))
        stopped = f'flow {flow} is stopped (flow stop): it starts no new runner'
        self.write('docs/plans/x.md', '# Plan: x\n\n### Task 1: a\n\n- [ ] a\n')
        for argv in (('plan', '--desc', 'x', '--flow', flow),
                     ('plan', '--flow', flow, '--step', '1'),
                     ('plan-review', 'docs/plans/x.md', '--flow', flow),
                     ('run', '--plan', 'docs/plans/x.md', '--flow', flow),
                     ('resume', run.name),
                     ('design', 'worktree', '1', '--flow', flow)):
            with self.subTest(command=' '.join(argv[:2])):
                code, err = self.ap(*argv, ok=False)
                self.assertEqual(code, 1)
                self.assertEqual(err['error'], stopped)
        self.assertFalse((run / 'reported.json').exists())  # resume changed nothing
        code, err = self.ap('flow', 'stop', '--flow', flow, ok=False)
        self.assertEqual(err['error'], f'flow {flow} is stopped already')

    def test_a_stopping_flow_ends_each_claim_when_its_session_stops(self):
        flow = self.design_flow(text=SMALL)
        flows.claim(flow, 'design-1', 'design')
        flows.claim(flow, 'story-1', 'plan', step='1')
        live = self.make_session(flow, '20261201-100000-plan-aaaa', step='1', kind='plan')
        q1 = questions.add(flow, 'story-1', 'Which store?', 'fewer services', 'choice',
                           options=['SQLite', 'Files'], recommend=1)
        q2 = questions.add(flow, 'design-1', 'Which name?', 'short', 'question')
        with unittest.mock.patch.object(flowcmd, 'stop_session',
                                        lambda sdir, **kw: {'session': sdir.name,
                                                            'status': 'stop queued'}):
            out = flowcmd.stop_flow(flow, after_task=True)
        # the design worker has no runner: its claim and its question end now
        self.assertEqual((out['state'], out['stopped_claims'], out['cancelled']),
                         ('stopping', ['design-1'], [q2['qid']]))
        self.assertEqual(out['sessions'], [{'session': live.name, 'status': 'stop queued',
                                            'step': '1'}])
        self.assertEqual(questions.answer(q1['qid'], choice=2, by='user')['state'], 'answered')
        self.assertEqual(flowcmd.settle_stop(flow)['state'], 'stopping')  # the run still works
        common.write_json(live / 'state.json', {'status': 'stopped', 'pid': dead_pid()})
        self.assertEqual(flowcmd.settle_stop(flow),
                         {'ended_claims': ['story-1'], 'cancelled': [], 'state': 'stopped'})
        info = self.flow_json(flow)
        self.assertEqual({k: w['state'] for k, w in info['workers'].items()},
                         {'design-1': 'stopped', 'story-1': 'stopped'})
        self.assertEqual(info['state'], 'stopped')


class StoryNames(FlowState):

    def test_next_and_flow_next_name_the_story(self):
        flow = self.design_flow(text=SMALL)
        commit = {'seq': 1, 'kind': 'commit', 'commit': 'abc123', 'subject': 'add the cache'}
        sdir = self.make_session(flow, '20261201-100000-run-aaaa', step='2', events=[commit])
        res = subprocess.run([sys.executable, str(DRIVER), 'next', sdir.name, '--timeout', '1'],
                             cwd=self.repo, env=self.env, capture_output=True, text=True,
                             encoding='utf-8', timeout=60)
        lines = res.stdout.splitlines()
        self.assertIn(' · Story 2: Digest setups · run · ', lines[0])
        self.assertIn('[Story 2: Digest setups] • Commit abc123: add the cache', lines)
        common.write_json(sdir / 'seen.json', {'seq': 0})
        res = subprocess.run([sys.executable, str(DRIVER), 'flow', 'next', '--flow', flow,
                              '--timeout', '1'], cwd=self.repo, env=self.env,
                             capture_output=True, text=True, encoding='utf-8', timeout=60)
        self.assertIn('[Story 2: Digest setups · run] • Commit abc123: add the cache',
                      res.stdout.splitlines())
        # a question of a story worker names the story too
        flows.claim(flow, 'story-2', 'plan', step='2')
        q = questions.add(flow, 'story-2', 'Which store?', 'x', 'choice',
                          options=['SQLite', 'Files'], recommend=1)
        self.assertEqual(q['story'], 'Story 2: Digest setups')


class WithRunner(unittest.TestCase):
    """The fake runner: flow stop of live sessions, and the inline loop of one chat."""

    def setUp(self):
        test_autopilot.AutopilotDriver.setUp(self)
        default_policy(self)

    drive = test_autopilot.AutopilotDriver.drive
    wait = test_autopilot.AutopilotDriver.wait
    until = test_autopilot.AutopilotDriver.until
    milestone_env = test_autopilot.AutopilotDriver.milestone_env

    def test_inline_loop_relays_its_own_question_without_question_wait(self):
        flow = self.drive('flow', 'start', '--kind', 'simple', '--task', 'add caching')['flow']
        self.drive('flow', 'claim', '--flow', flow, '--worker', 'inline', '--stage', 'plan')
        sid = self.drive('plan', '--desc', 'add caching', '--flow', flow)['session']
        rep = self.until(sid, 'waiting')
        # the worker role: the prompt is critical, so it goes to the queue
        q = self.drive('question', 'add', '--flow', flow, '--from', 'inline', '--session', sid,
                       '--prompt', str(rep['waiting']['id']), '--question',
                       'Which cache backend?', '--recommend', '2', '--reason', 'no new service',
                       '--decision', 'question')
        # the orchestrator role: flow next in a short chunk returns the head
        out = self.drive('flow', 'next', '--flow', flow, '--timeout', '5', '--json')
        self.assertEqual((out['question']['qid'], out['question']['head']), (q['qid'], True))
        self.assertTrue(self.drive('question', 'shown', q['qid'])['shown'])
        answered = self.drive('question', 'answer', q['qid'], '--choice', '2', '--by', 'user')
        self.assertTrue(answered['sent'])
        # the worker role again: the run continues with the answer
        rep = self.until(sid, 'waiting', rep['seq'])
        self.assertEqual(rep['waiting']['kind'], 'draft')
        sdir = Path(self.env['AUTOPILOT_STATE_DIR']) / 'sessions' / sid
        self.assertIn('ANSWER: In-memory, local',
                      (sdir / 'output.log').read_text(encoding='utf-8'))
        self.drive('stop', sid)

    def test_flow_stop_at_once_cancels_questions_and_stops_sessions(self):
        flow = self.drive('flow', 'start', '--kind', 'simple', '--task', 'add caching')['flow']
        self.drive('flow', 'claim', '--flow', flow, '--worker', 'simple-1', '--stage', 'plan')
        sid = self.drive('plan', '--desc', 'add caching', '--flow', flow)['session']
        rep = self.until(sid, 'waiting')
        q = self.drive('question', 'add', '--flow', flow, '--from', 'simple-1', '--session',
                       sid, '--prompt', str(rep['waiting']['id']), '--question',
                       'Which cache backend?', '--recommend', '2', '--reason', 'x',
                       '--decision', 'question')
        waiter = subprocess.Popen([sys.executable, str(DRIVER), 'question', 'wait', q['qid'],
                                   '--timeout', '60', '--worker', 'simple-1'],
                                  cwd=self.repo, env=self.env, stdout=subprocess.PIPE,
                                  text=True, encoding='utf-8')
        self.addCleanup(waiter.kill)
        out = self.drive('flow', 'stop', '--flow', flow)
        self.assertEqual((out['state'], out['cancelled'], out['stopped_claims']),
                         ('stopped', [q['qid']], ['simple-1']))
        self.assertEqual([(s['session'], s['status']) for s in out['sessions']],
                         [(sid, 'stopped')])
        got, _ = waiter.communicate(timeout=30)
        self.assertEqual(json.loads(got.strip().splitlines()[-1])['state'], 'cancelled')
        self.assertEqual(self.drive('wait', sid, '--timeout', '1')['status'], 'stopped')
        err = self.drive('plan', '--desc', 'again', '--flow', flow)
        self.assertEqual(err['error'], f'flow {flow} is stopped (flow stop): it starts no new '
                                       'runner')

    def test_flow_stop_after_the_task_keeps_the_queue_until_the_run_stops(self):
        env = self.milestone_env()
        flow = self.drive('flow', 'start', '--kind', 'simple', '--task', 'add caching',
                          env=env)['flow']
        self.drive('flow', 'claim', '--flow', flow, '--worker', 'simple-1', '--stage', 'run',
                   env=env)
        sid = self.drive('run', '--plan', 'p.md', '--flow', flow, env=env)['session']
        rep = self.wait(sid)
        while not any(u.startswith('▶ Task 1/2') for u in rep['updates']):
            rep = self.wait(sid, rep['seq'])
        q = self.drive('question', 'add', '--flow', flow, '--from', 'simple-1', '--question',
                       'Keep the old cache file?', '--option', 'keep', '--option', 'remove',
                       '--recommend', '1', '--reason', 'safe', '--decision', 'runtime', env=env)
        out = self.drive('flow', 'stop', '--flow', flow, '--after-task', env=env)
        self.assertEqual((out['state'], out['cancelled'], out['stopped_claims']),
                         ('stopping', [], []))
        self.assertEqual([(s['session'], s['status']) for s in out['sessions']],
                         [(sid, 'stop queued')])
        err = self.drive('plan', '--desc', 'more', '--flow', flow, env=env)
        self.assertEqual(err['error'], f'flow {flow} is stopping (flow stop): it starts no new '
                                       'runner')
        # the worker can still answer what its runner needs before the task boundary
        self.assertEqual(self.drive('question', 'answer', q['qid'], '--choice', '1', '--by',
                                    'user', env=env)['state'], 'answered')
        deadline = time.time() + 30
        while rep['status'] not in ('stopped', 'done', 'failed') and time.time() < deadline:
            rep = self.wait(sid, rep['seq'])
        self.assertEqual(rep['status'], 'stopped')
        self.assertIn('- [ ] c', (self.repo / 'p.md').read_text())  # task 2 never started
        status = self.drive('flow', 'status', '--flow', flow, env=env)
        self.assertEqual((status['state'], [c['state'] for c in status['claims']]),
                         ('stopped', ['stopped']))


if __name__ == '__main__':
    unittest.main()
