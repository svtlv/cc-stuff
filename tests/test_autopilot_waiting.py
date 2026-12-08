"""Autopilot story 3: which workers and sessions of a flow wait for the user (`waiting for you`)."""
import ast
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / 'autopilot/skills/autopilot/scripts/autopilot.py'
sys.path.insert(0, str(DRIVER.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from autopilot_driver import common, flowwatch, flows, questions, waiting  # noqa: E402
from test_autopilot_flowwatch import Clocked, dead_pid  # noqa: E402

CHOICE = {'id': 3, 'kind': 'choice', 'question': 'Pick a store', 'options': ['SQLite', 'Files'],
          'free_text': False, 'queue': True, 'deadline': None}
COMMIT = {'seq': 1, 'kind': 'commit', 'commit': 'abc123', 'subject': 'add the cache'}


class Waits(Clocked):
    """The flow has one worker label (plan-1) that may have a claim, a lease and a question."""

    def hold(self, worker='plan-1', command='question wait', holding=True):
        """Write the lease of worker as a worker command would."""
        flows._write_lease(self.flow, worker, command, holding)

    def bound_session(self, name='20261201-100000-run-aaaa', prompt=None, pid=None, **meta):
        """A live runner session of the flow that waits on a prompt, and its bound question."""
        sdir = self.make_session(self.flow, name, status='waiting', pid=pid, **meta)
        st = common.read_json(sdir / 'state.json')
        st['waiting'] = dict(CHOICE, **(prompt or {}))
        common.write_json(sdir / 'state.json', st)
        return sdir


class WaitingWorkers(Waits):

    def test_a_worker_in_question_wait_waits_for_you(self):
        flows.claim(self.flow, 'plan-1', 'plan')
        qid = self.add(sender='plan-1')
        with flows.worker_lease(self.flow, 'plan-1', 'question wait'):
            out = waiting.status_view(self.flow)
            claim = out['claims'][0]
            self.assertEqual(claim['activity'], f'waiting for you: {qid}')
            self.assertNotIn('question_open', claim)
            self.assertEqual(out['waiting_for_you'], [{'worker': 'plan-1', 'qid': qid}])
            self.assertEqual(waiting.waiting_map(self.flow), ({'plan-1': qid}, {}))
            # the answer closes the question: the worker is working again, its lease still held
            questions.answer(qid, choice=1, by='user')
            out = waiting.status_view(self.flow)
            self.assertEqual(out['claims'][0]['activity'], 'working')
            self.assertNotIn('question_open', out['claims'][0])
            self.assertEqual(out['waiting_for_you'], [])

    def test_the_status_keeps_every_field_of_flows_status(self):
        flows.claim(self.flow, 'plan-1', 'plan')
        self.add(sender='plan-1')
        out, base = waiting.status_view(self.flow), flows.status(self.flow)
        for key, value in base.items():
            if key != 'claims':
                self.assertEqual(out[key], value, key)
        self.assertEqual([{k: c[k] for k in base['claims'][0]} for c in out['claims']],
                         base['claims'])

    def test_the_head_question_of_a_worker_comes_first(self):
        flows.claim(self.flow, 'plan-1', 'plan')
        first, second = self.add('First?', sender='plan-1'), self.add('Second?', sender='plan-1')
        self.hold()
        self.assertEqual(waiting.waiting_map(self.flow)[0], {'plan-1': first})
        questions.answer(first, choice=1, by='user')
        self.assertEqual(waiting.waiting_map(self.flow)[0], {'plan-1': second})

    def test_an_open_question_alone_does_not_make_a_worker_wait(self):
        flows.claim(self.flow, 'plan-1', 'plan')
        qid = self.add(sender='plan-1')

        def stale():
            self.hold()
            self.clock += common.WATCH_GAP_S + 1

        cases = {
            'no lease': lambda: flows.lease_file(self.flow, 'plan-1').unlink(missing_ok=True),
            'a stale lease': stale,
            'a lease of another command': lambda: self.hold(command='design merge'),
            'a lease that holds nothing': lambda: self.hold(holding=False),
            'the lease of another worker': lambda: self.hold(worker='plan-2'),
        }
        for name, prepare in cases.items():
            with self.subTest(name):
                flows.lease_file(self.flow, 'plan-1').unlink(missing_ok=True)
                prepare()
                out = waiting.status_view(self.flow)
                self.assertEqual((out['claims'][0]['activity'], out['claims'][0]['question_open'],
                                  out['waiting_for_you']), ('working', qid, []))
                self.assertEqual(waiting.waiting_map(self.flow), ({}, {}))

    def test_a_fresh_lease_waits_and_a_lease_at_the_gap_does_not(self):
        flows.claim(self.flow, 'plan-1', 'plan')
        qid = self.add(sender='plan-1')
        self.hold()
        self.clock += common.WATCH_GAP_S - 1
        self.assertEqual(waiting.waiting_map(self.flow)[0], {'plan-1': qid})
        self.clock += 1
        self.assertEqual(waiting.waiting_map(self.flow)[0], {})

    def test_a_claim_without_a_question_is_working_and_a_released_claim_has_no_activity(self):
        flows.claim(self.flow, 'plan-1', 'plan')
        claim = waiting.status_view(self.flow)['claims'][0]
        self.assertEqual(claim['activity'], 'working')
        self.assertNotIn('question_open', claim)
        flows.release(self.flow, 'plan-1')
        self.assertNotIn('activity', waiting.status_view(self.flow)['claims'][0])

    def test_a_lease_without_a_question_waits_for_nothing(self):
        flows.claim(self.flow, 'plan-1', 'plan')
        self.hold()
        out = waiting.status_view(self.flow)
        self.assertEqual((out['claims'][0]['activity'], out['waiting_for_you']), ('working', []))

    def test_a_broken_lease_file_is_no_wait(self):
        flows.claim(self.flow, 'plan-1', 'plan')
        self.add(sender='plan-1')
        path = flows.lease_file(self.flow, 'plan-1')
        for text in ('not json', '[]', 'null'):
            with self.subTest(text):
                path.write_text(text, encoding='utf-8')
                self.assertEqual(waiting.waiting_map(self.flow), ({}, {}))


class WaitingSessions(Waits):

    def test_a_live_session_with_a_bound_open_question_waits_for_you(self):
        sdir = self.bound_session()
        qid = questions.add(self.flow, 'plan-1', 'Pick a store', 'fewer services', 'choice',
                            recommend=1, session=sdir.name, prompt=3)['qid']
        out = waiting.status_view(self.flow)
        entry = next(s for s in out['sessions'] if s['session'] == sdir.name)
        self.assertEqual(entry['waiting_for_you'], qid)
        self.assertEqual(out['waiting_for_you'], [{'session': sdir.name, 'qid': qid}])
        self.assertEqual(waiting.waiting_map(self.flow), ({}, {sdir.name: qid}))
        questions.answer(qid, choice=1, by='user')
        out = waiting.status_view(self.flow)
        self.assertNotIn('waiting_for_you', out['sessions'][0])
        self.assertEqual(out['waiting_for_you'], [])

    def test_a_dead_session_or_a_moved_prompt_does_not_wait(self):
        sdir = self.bound_session()
        qid = questions.add(self.flow, 'plan-1', 'Pick a store', 'fewer services', 'choice',
                            recommend=1, session=sdir.name, prompt=3)['qid']
        state = common.read_json(sdir / 'state.json')
        for name, change in (('the supervisor is gone', {'pid': dead_pid()}),
                             ('the run ended', {'status': 'done'}),
                             ('the prompt moved', {'waiting': dict(CHOICE, id=4)})):
            with self.subTest(name):
                common.write_json(sdir / 'state.json', dict(state, **change))
                self.assertEqual(waiting.waiting_map(self.flow)[1], {})
                out = waiting.status_view(self.flow)
                self.assertNotIn('waiting_for_you', out['sessions'][0])
                self.assertEqual(out['waiting_for_you'], [])
        common.write_json(sdir / 'state.json', state)
        self.assertEqual(waiting.waiting_map(self.flow)[1], {sdir.name: qid})


class WaitingInFlowNext(Waits):

    def test_the_header_and_the_json_name_the_waiting_worker(self):
        flows.claim(self.flow, 'plan-1', 'plan')
        qid = self.add(sender='plan-1')
        other = self.add('Second?', sender='plan-2')
        out = self.next()
        header = flowwatch.flow_text(out).splitlines()[0]
        self.assertIn('2 open question(s)', header)
        self.assertNotIn('waiting for you', header)
        self.assertEqual(out['waiting_for_you'], [])
        questions.shown(qid)
        with flows.worker_lease(self.flow, 'plan-1', 'question wait'):
            out = self.next()
            self.assertEqual(out['waiting_for_you'], [{'worker': 'plan-1', 'qid': qid}])
            self.assertEqual(out['open_questions'], 2)
            header = flowwatch.flow_text(out).splitlines()[0]
            self.assertIn(f'waiting for you: {qid} (worker plan-1)', header)
            self.assertIn('1 more open question(s)', header)
            self.assertNotIn(other, header)
            # a return with nothing new shows it too
            out = self.next()
            text = flowwatch.flow_text(out)
            self.assertTrue(out['heartbeat'])
            self.assertIn('NO NEWS', text)
            self.assertIn(f'waiting for you: {qid} (worker plan-1)', text.splitlines()[0])
            self.assertEqual(out['waiting_for_you'], [{'worker': 'plan-1', 'qid': qid}])

    def test_a_header_with_only_waiting_workers_has_no_count(self):
        flows.claim(self.flow, 'plan-1', 'plan')
        qid = self.add(sender='plan-1')
        questions.shown(qid)
        with flows.worker_lease(self.flow, 'plan-1', 'question wait'):
            header = flowwatch.flow_text(self.next()).splitlines()[0]
        self.assertIn(f'waiting for you: {qid} (worker plan-1)', header)
        self.assertNotIn('open question(s)', header)

    def test_an_update_line_of_a_waiting_story_has_the_suffix(self):
        flows.claim(self.flow, 'story-2-r1', 'run', step='2')
        qid = self.add(sender='story-2-r1')
        self.make_session(self.flow, '20261201-100000-run-aaaa', step='2', events=[COMMIT])
        self.make_session(self.flow, '20261201-100001-run-bbbb', step='3',
                          events=[dict(COMMIT, subject='add the queue')])
        self.make_session(self.flow, '20261201-100002-plan-cccc', kind='plan',
                          events=[dict(COMMIT, subject='add the plan')])
        with flows.worker_lease(self.flow, 'story-2-r1', 'question wait'):
            out = self.next()
        self.assertEqual(out['updates'], [
            f'[Story 2 · run · waiting for you: {qid}] • Commit abc123: add the cache',
            '[Story 3 · run] • Commit abc123: add the queue',
            '[plan] • Commit abc123: add the plan'])

    def test_an_update_line_of_a_waiting_session_has_the_suffix(self):
        sdir = self.bound_session('20261201-100000-plan-aaaa', kind='plan', events=[COMMIT])
        run = self.make_session(self.flow, '20261201-100001-run-bbbb', step='2',
                                events=[dict(COMMIT, subject='add the queue')])
        qid = questions.add(self.flow, 'plan-1', 'Pick a store', 'fewer services', 'choice',
                            recommend=1, session=sdir.name, prompt=3)['qid']
        out = self.next()
        self.assertEqual(out['updates'], [
            f'[plan · waiting for you: {qid}] • Commit abc123: add the cache',
            '[Story 2 · run] • Commit abc123: add the queue'])
        self.assertEqual(out['waiting_for_you'], [])  # a session is not a worker
        self.assertTrue(run.is_dir())

    def test_a_worker_without_a_claim_step_tags_no_story(self):
        flows.claim(self.flow, 'plan-1', 'plan')
        qid = self.add(sender='plan-1')
        self.make_session(self.flow, '20261201-100000-run-aaaa', step='2', events=[COMMIT])
        with flows.worker_lease(self.flow, 'plan-1', 'question wait'):
            out = self.next()
        self.assertEqual(out['updates'], ['[Story 2 · run] • Commit abc123: add the cache'])
        self.assertEqual(out['waiting_for_you'], [{'worker': 'plan-1', 'qid': qid}])


class FlowStatusCommand(Waits):

    def test_the_command_prints_the_activity(self):
        flows.claim(self.flow, 'plan-1', 'plan')
        qid = self.add(sender='plan-1')
        out = self.ap('flow', 'status', '--flow', self.flow)
        self.assertEqual((out['claims'][0]['activity'], out['claims'][0]['question_open']),
                         ('working', qid))
        self.assertEqual(out['waiting_for_you'], [])


class ModuleLayout(unittest.TestCase):

    def test_waiting_imports_only_common_and_flows(self):
        tree = ast.parse((DRIVER.parent / 'autopilot_driver' / 'waiting.py').read_text(
            encoding='utf-8'))
        found = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level:
                found |= {node.module} if node.module else {a.name for a in node.names}
        self.assertEqual(found, {'common', 'flows'})

    def test_flows_does_not_import_waiting_and_stays_small(self):
        flows_py = (DRIVER.parent / 'autopilot_driver' / 'flows.py').read_text(encoding='utf-8')
        self.assertNotIn('from .waiting', flows_py)
        self.assertNotIn('import waiting', flows_py)
        self.assertNotIn('from . import waiting', flows_py)
        self.assertLessEqual(len(flows_py.splitlines()), 597)


if __name__ == '__main__':
    unittest.main()
