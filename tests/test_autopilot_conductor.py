"""conductor: `flow conduct`, the conductor of a flow (Story 4; a simple flow: Story 15).

The classes start no process. They call `Conductor.step` in this process over the fixture of
test_autopilot_conductor_prompt: a design session as a `Supervisor` object with a fake runner, and
the fake decision launch with a fake `claude` on the program lookup. `designstart.start_epic` is a
fake that queues the stories of the epic (the real one pushes to a remote). They run alone too:
`python3 -m unittest tests.test_autopilot_conductor.<Class>`. The real conductor processes are in
test_autopilot_conductor_kill (INTEGRATION of scripts/run_tests.py).
"""
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import types
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)
from autopilot_driver import (  # noqa: E402
    common, conductlaunch, conductor, conductprompt, conductrec, decide, designsession,
    designstart, flowcmd, flows, gate, questions, timing, wake)
import test_autopilot_conductor_prompt as prompt_tests  # noqa: E402  (no test runs twice)
from test_autopilot_conductor_prompt import SID  # noqa: E402
from test_autopilot_design import COMPLETE  # noqa: E402
from test_autopilot_flows import FlowRepo  # noqa: E402

EPIC = 'docs/designs/20261210-digest.md'
SID2 = '20261210-110000-plan-e2e2'
NOT_READY = COMPLETE.replace('## 2. Today', '## 2. Background')


def refuse(name):
    def call(*args, **kwargs):
        raise AssertionError(f'{name} must not run')
    return call


class ConductCase(prompt_tests.PromptCase):
    """A complex flow with its design session, and a conductor object of this process."""

    DRAFT = prompt_tests.Drafts.DRAFT
    draft_prompt = prompt_tests.Drafts.draft_prompt

    def setUp(self):
        super().setUp()
        self.started, self.creates = [], []
        for target, name, value in (
                (designstart, 'start_epic', self.fake_start),
                (designsession, 'start_create', self.fake_create),
                (flowcmd, 'stop_session', self.fake_stop_session),
                (wake, 'deliver', refuse('wake.deliver'))):  # no line for the owner chat
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        conductrec.update(self.flow, pid=os.getpid(), token=common.own_token(), state='running')
        self.conductor = conductor.Conductor(self.flow, 'test')
        self.addCleanup(self.conductor.leases.close)

    def fake_start(self, flow, design_file, cwd=None):
        """`design start`: it queues the stories of the epic, as the record step does."""
        self.started.append(design_file)
        flows.set_design(flow, Path(cwd) / design_file, cwd)
        return {'flow': flow}

    @staticmethod
    def fake_stop_session(sdir, after_task=False, by='user', reason=None):
        """`flow stop` stops the fake design session at once (no supervisor to wait for)."""
        st = common.read_json(Path(sdir) / 'state.json', {}) or {}
        common.write_json(Path(sdir) / 'state.json', dict(st, status='stopped'))
        return {'session': Path(sdir).name, 'stopped': True}

    def fake_create(self, flow, desc, cli_args=(), max_restarts=2, no_context=False,
                    report=False):
        """`designsession.start_create`: the next id of self.creates, a design session folder
        of the flow (a callable raises or prints first)."""
        nxt = self.creates.pop(0)
        if callable(nxt):
            return nxt()
        sdir = self.state / 'sessions' / nxt
        (sdir / 'inbox').mkdir(parents=True)
        common.write_json(sdir / 'session.json', {
            'kind': 'plan', 'mode': 'design', 'target': desc, 'repo': str(self.repo),
            'argv': ['ralphex'], 'flow': flow, 'queue_prompts': True, 'created': common.now()})
        common.write_json(sdir / 'state.json', {'status': 'running', 'pid': os.getpid(),
                                                'seq': 0, 'events': []})
        return nxt

    def step(self):
        return self.conductor.step()

    def epic(self, text=COMPLETE, rel=EPIC):
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
        return path

    def finish(self, rel=EPIC, result=True, status='done', sdir=None):
        """The design session ends; with result, its result line names rel."""
        sdir = sdir or self.sdir
        st = common.read_json(sdir / 'state.json', {}) or {}
        st.update(status=status, waiting=None, epic_file=rel)
        common.write_json(sdir / 'state.json', st)
        if result:
            common.append_jsonl(sdir / 'events.jsonl', {'seq': 900, 'kind': 'design-written',
                                                        'path': rel})

    def driver_asks(self):
        return [q for q in flows.flow_questions(self.flow) if q.get('from') == conductor.LABEL
                and q.get('kind') == 'choice' and q.get('decision') == conductor.ASK_KEY
                and q['question'].startswith(('The conductor', 'The design session'))]

    def reviews(self):
        return [q for q in flows.flow_questions(self.flow) if q.get('design_review')]

    def to_review(self):
        """Run the steps from a written epic to the open design-review question."""
        self.epic()
        self.finish()
        for _ in range(4):
            self.assertIsNone(self.step())
        [q] = self.reviews()
        return q

    def claim(self):
        return (flows.load_flow(self.flow).get('workers') or {}).get(conductor.LABEL) or {}


class StartFailure(ConductCase):
    """A SystemExit of start_create gives one driver question, not a crash loop."""

    def setUp(self):
        super().setUp()
        conductrec.update(self.flow, superseded=[SID])  # no design session to find

    def fail(self):
        print(json.dumps({'error': 'runner not found: ralphex'}))
        raise SystemExit(1)

    def test_try_again_starts_the_session_again(self):
        self.creates += [self.fail, SID2]
        with contextlib.redirect_stdout(io.StringIO()):
            self.step()
        [q] = self.driver_asks()
        questions.answer(q['qid'], choice=2)
        self.assertIsNone(self.step())
        self.assertIsNone(self.record()['ask'])
        self.assertIsNone(self.step())
        self.assertEqual(self.record()['design_session'], SID2)


class Format(ConductCase):
    """A not-ready epic goes to a `design-format` decision model."""

    def to_decision(self):
        self.epic(NOT_READY)
        self.finish()
        self.assertIsNone(self.step())  # the result line: the step check
        self.assertIsNone(self.step())  # design check: not ready, a decision starts
        ref = self.record()['check']['decision']
        view = self.decision(ref)
        self.assertEqual((view['event'], view['subject']),
                         ('design-format', {'file': EPIC, 'session': SID}))
        return ref

    def test_a_gave_up_decision_waits_and_try_again_starts_one_more(self):
        ref = self.to_decision()
        qid = self.model_gives_up(ref)
        self.assertIsNone(self.step())  # it waits for the driver question
        questions.answer(qid, choice=2)
        self.assertIsNone(self.step())
        new = self.record()['check']['decision']
        self.assertNotEqual(new, ref)
        self.assertEqual(self.decision(new)['event'], 'design-format')
        self.assertIsNone(self.step())
        self.assertEqual(self.record()['check']['decision'], new)  # no third decision

    def test_the_answer_to_the_model_question_goes_into_the_next_decision(self):
        """An answer that is not by the user is not in the user rules of the job: the event
        text of the next decision carries it."""
        ref = self.to_decision()
        q = questions.add(self.flow, f'decision-{ref}', 'Merge stories 2 and 3?',
                          'a change of the story list', 'recovery', kind='choice',
                          options=['Merge them', 'Keep them'], recommend=1)
        self.end(self.decision(ref), result={'outcome': 'asked', 'qid': q['qid'],
                                             'summary': 'a design-level problem'})
        self.assertIsNone(self.step())  # the question waits
        self.assertEqual(self.record()['check']['decision'], ref)
        questions.answer(q['qid'], choice=1, by='agent')
        self.assertIsNone(self.step())
        new = self.record()['check']['decision']
        self.assertNotEqual(new, ref)
        job = Path(decide.read_record(*decide.parse_ref(new))['job']).read_text(encoding='utf-8')
        self.assertIn('The last decision asked: Merge stories 2 and 3?', job)
        self.assertIn('The answer: Merge them', job)


class DesignStartFailure(ConductCase):
    """A failed `design start` gives one driver question; an epic that changed after the yes
    gets a new design-review question instead."""

    def accepted(self):
        q = self.to_review()
        questions.answer(q['qid'], choice=1)
        self.assertIsNone(self.step())
        self.assertEqual(self.record()['step'], 'start')
        return q

    def failing(self):
        def fail(flow, design_file, cwd=None):
            print(json.dumps({'error': 'push refused'}))
            raise SystemExit(1)
        return mock.patch.object(designstart, 'start_epic', fail)

    def design_start_asks(self):
        return [q for q in self.driver_asks() if 'could not run design start' in q['question']]

    def fail_once(self):
        self.accepted()
        with self.failing(), contextlib.redirect_stdout(io.StringIO()):
            self.assertIsNone(self.step())
        [q] = self.design_start_asks()
        return q

    def test_try_again_runs_design_start_once_more(self):
        q = self.fail_once()
        questions.answer(q['qid'], choice=2)
        self.assertIsNone(self.step())
        self.assertIsNone(self.record()['ask'])
        self.assertIsNone(self.step())
        self.assertEqual(self.record()['step'], 'stories')
        self.assertEqual(self.started, [EPIC])


class StopOrder(ConductCase):
    """The stop path: the record `stopped`, the claim released, then `flow stop`."""

    def test_a_stop_after_the_task_gives_a_held_prompt_its_deadline_again(self):
        """`flow stop --after-task` keeps the design session alive, and the conductor exits:
        the prompt that it held for a decision must not wait for ever."""
        self.assertIsNone(self.step())
        w = self.ask()
        self.assertIsNone(self.step())  # a decision starts and holds the prompt
        self.sup.process_inbox()
        self.assertIsNone(self.waiting()['deadline'])
        with mock.patch.object(flowcmd, 'stop_session',
                               lambda sdir, **kw: {'session': Path(sdir).name}):
            flowcmd.stop_flow(self.flow, after_task=True, by='user')
        self.assertEqual(self.step()['conductor'], 'quiet')
        self.assertEqual([m for m in self.inbox() if 'extend' in m],
                         [{'extend': conductprompt.UNHOLD_S, 'prompt_id': w['id'],
                           'by': 'autopilot'}])
        self.sup.process_inbox()
        self.assertIsNotNone(self.waiting()['deadline'])
        self.assertEqual(len(self.flow_entries(kind='note', prompt=w['id'])), 1)
        self.assertEqual(self.step()['conductor'], 'quiet')  # the deadline is there: no more
        self.assertFalse([m for m in self.inbox() if 'extend' in m])


class GateCase(FlowRepo):
    """A repository as the current folder, and a start of the conductor that starts no process."""

    def setUp(self):
        super().setUp()
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.repo)
        self.launched = []
        patcher = mock.patch.object(conductlaunch, 'start',
                                    lambda flow, by: self.launched.append((flow, by))
                                    or {'flow': flow, 'by': by, 'method': 'popen', 'pid': 1})
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(gate, 'epic_refusal', return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def key(self, on):
        return mock.patch.object(timing, 'driver_steps', return_value=on)

    def pending(self):
        return flows.start_flow(None, 'add a design step', str(self.repo))['flow']


class Gate(GateCase):
    """When a conductor starts, and when it exits with no work."""

    def test_a_failed_launch_leaves_a_record_for_the_watchdog(self):
        flow = self.pending()
        with self.key(True), mock.patch.object(conductlaunch, 'start',
                                               side_effect=OSError('no systemd-run')):
            out = flowcmd.set_kind(flow, 'complex')
        self.assertEqual((out['kind'], out['conductor']['error']),
                         ('complex', 'OSError: no systemd-run'))
        rec = conductrec.read(flow)
        self.assertEqual((rec['state'], rec['pid']), ('running', None))
        self.assertTrue(conductrec.restart_due(flow, False))
        [entry] = [e for e in common.read_jsonl(common.flow_dir(flow) / 'decisions.jsonl')
                   if e.get('text', '').startswith('the conductor did not start')]
        self.assertEqual(entry['reason'], 'OSError: no systemd-run')


class SimpleFlow(GateCase):
    """A SIMPLE flow (Story 15): the conductor gives each pass to `conductsimple`."""

    def setUp(self):
        super().setUp()
        self.flow = flows.start_flow('simple', 'add caching', str(self.repo))['flow']
        self.passes = []

    def passed(self, conductor_, rec, info):
        self.passes.append((conductor_.flow, rec['state'], info['kind']))

    def step(self):
        return conductor.Conductor(self.flow, 'test').step()


class ManagerStart(unittest.TestCase):
    """`flow conduct --env-file`: the start of a service manager loads the clean environment."""

    FLOW = 'flow-20261210-000000-abcd'

    def args(self):
        return types.SimpleNamespace(flow=self.FLOW, by='watchdog', env_file='/x/env',
                                     launch_method='systemd', launch_label='ap-conductor')

    def test_a_fresh_process_keeps_who_started_it(self):
        with mock.patch.object(conductor.jobs, 'load_launch_env', return_value={'A': '1'}), \
                mock.patch.object(common, 'WINDOWS', False), \
                mock.patch.object(conductor.os, 'execve',
                                  side_effect=SystemExit('exec')) as execve:
            with self.assertRaises(SystemExit):
                conductor.cmd_flow_conduct(self.args())
        exe, argv, env = execve.call_args[0]
        self.assertEqual(argv[2:], ['flow', 'conduct', '--flow', self.FLOW, '--by', 'watchdog',
                                    '--launch-method', 'systemd',
                                    '--launch-label', 'ap-conductor'])
        self.assertNotIn('--env-file', argv)
        self.assertEqual((exe, env), (sys.executable, {'A': '1'}))


if __name__ == '__main__':
    unittest.main()
