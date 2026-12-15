"""conductsimple: the passes of the conductor over a SIMPLE flow (Story 15), the stage `plan`.
The stages `explain` and `decide` are in test_autopilot_simple_decide, and the change requests of
the user are in test_autopilot_simple_changes.

The classes start no process. They call `Conductor.step` in this process over a SIMPLE flow.
`plancmd.start_plan` is a fake that writes the session folder by hand, as the supervisor does. A
plan session is a `Supervisor` object with a fake runner (`FakeProc`), so a test makes its prompts.
The decision model is the fake launch of test_autopilot_decision. `wake.deliver` refuses each call.
The real conductor process is in test_autopilot_conductor_simple_proc (INTEGRATION of
scripts/run_tests.py).
"""
import contextlib
import io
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
    common, conductor, conductprompt, conductrec, conductstory, flowcmd, flows, plancmd,
    questions, sessions, simplestory, supervisor, timing, wake)
from autopilot_driver.patterns import (  # noqa: E402
    REVIEW_EXTERNAL, REVIEW_PICK_Q, REVIEW_SAME, REVIEW_SKIP)
import test_autopilot_conductor_prompt as prompt_tests  # noqa: E402  (no test runs twice)
from test_autopilot_conductor_prompt import FakeProc, Killed, SID  # noqa: E402
from test_autopilot_questions import default_policy  # noqa: E402

TASK = 'add caching'  # the task of the flow that DecideCase makes
SID2 = '20261210-110000-plan-e2e2'
PLAN_REL = 'docs/plans/20261210-cache.md'
PLAN_TEXT = ('# Plan: Add the cache\n\n## Overview\nThe reader gets a cache. It is fast. More text.'
             '\n\n### Task 1: one\n\n- [ ] add the cache\n- [ ] write tests\n')
NO_TASKS = '# Notes\n\nno tasks here\n'


def refuse(name):
    def call(*args, **kwargs):
        raise AssertionError(f'{name} must not run')
    return call


class SimpleCase(prompt_tests.PromptCase):
    """A SIMPLE flow with no session yet, and a conductor object of this process."""

    META, KIND = {'executor': 'claude'}, conductprompt.PLAN

    def setUp(self):
        # the flow of DecideCase is a simple one: no complex flow and no design session
        super(prompt_tests.PromptCase, self).setUp()
        default_policy(self)
        self.ids, self.plans, self.blocks = [SID, SID2], [], []
        for target, name, value in (
                (plancmd, 'start_plan', self.fake_plan),
                (flowcmd, 'stop_session', self.fake_stop),
                (wake, 'deliver', refuse('wake.deliver'))):  # no line for the owner chat
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        # no process starts here. This is for a start that a fake misses: never a real user job
        env = mock.patch.dict(os.environ, {'AUTOPILOT_LAUNCH_METHOD': 'popen'})
        env.start()
        self.addCleanup(env.stop)
        conductrec.update(self.flow, pid=os.getpid(), token=common.own_token(), state='running')
        self.new_conductor()

    def new_conductor(self):
        self.conductor = conductor.Conductor(self.flow, 'test')
        self.addCleanup(self.conductor.leases.close)

    # the fakes ----------------------------------------------------------------------------------

    def fake_plan(self, flow, sid, cli_args=(), max_restarts=2, report=False, desc=None,
                  no_context=False, block=''):
        """`plancmd.start_plan` with no story: a plan session of the flow with no `step`."""
        self.assertEqual((flow, sid, report), (self.flow, None, False))
        self.plans.append({'desc': desc, 'cli_args': list(cli_args), 'cwd': Path.cwd().resolve()})
        self.blocks.append(block)  # the change requests of the user
        return self.plan_session(self.ids.pop(0), target=desc)

    def plan_session(self, name, **meta):
        """The folder of a plan session and its `Supervisor` object (self.sup, self.sdir)."""
        self.sdir = self.state / 'sessions' / name
        (self.sdir / 'inbox').mkdir(parents=True)
        common.write_json(self.sdir / 'session.json', {
            'kind': 'plan', **self.META, 'repo': str(self.repo), 'argv': ['ralphex'],
            'flow': self.flow, 'queue_prompts': True, 'policy': timing.load_policy(),
            'created': common.now(), **meta})
        self.sup = supervisor.Supervisor(self.sdir)
        self.addCleanup(self.sup.log.close)
        self.sup.proc = FakeProc()
        self.sup.state['plan_file'] = PLAN_REL  # the reviewer pick reads it
        self.sup.save()
        return name

    @staticmethod
    def fake_stop(sdir, after_task=False, by='user', reason=None):
        st = common.read_json(Path(sdir) / 'state.json', {}) or {}
        common.write_json(Path(sdir) / 'state.json', dict(st, status='stopped'))
        return {'session': Path(sdir).name, 'stopped': True}

    # helpers ------------------------------------------------------------------------------------

    def step(self):
        with contextlib.redirect_stdout(io.StringIO()):
            return self.conductor.step()

    def story(self):
        return conductrec.story(self.record(), simplestory.SIMPLE_ID)

    def write_plan(self, text=PLAN_TEXT, path=None):
        path = path or self.repo / PLAN_REL
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
        return path

    def end_session(self, status='done', sdir=None, **fields):
        sdir = sdir or self.sdir
        st = common.read_json(sdir / 'state.json')
        common.write_json(sdir / 'state.json', dict(st, status=status, waiting=None, **fields))

    def given(self, text=PLAN_TEXT, path=None):
        """The flow started with a plan file: `flow start --plan <file>`."""
        path = self.write_plan(text, path)
        self.edit_flow_json(self.flow, plan=str(path.resolve()))
        return path

    def asks(self):
        return [q for q in flows.flow_questions(self.flow) if q.get('from') == conductrec.LABEL
                and q.get('decision') == conductstory.ASK_KEY]

    def answer(self, q, option):
        questions.answer(q['qid'], choice=q['options'].index(option) + 1)

    def kill_on(self, field):
        """update_story raises Killed once, when it writes field."""
        real, killed = conductrec.update_story, []

        def update(flow, sid, **fields):
            if field in fields and not killed:
                killed.append(field)
                raise Killed(field)
            return real(flow, sid, **fields)
        patcher = mock.patch.object(conductrec, 'update_story', update)
        patcher.start()
        self.addCleanup(patcher.stop)


class Prompts(SimpleCase):
    """Each prompt of the plan session goes to conductprompt with the kind PLAN."""

    PICK = {'kind': 'choice', 'question': REVIEW_PICK_Q,
            'options': [REVIEW_EXTERNAL, REVIEW_SAME, REVIEW_SKIP], 'free_text': False}

    def setUp(self):
        super().setUp()
        self.step()  # the plan session

    def test_a_rule_of_the_user_answers_the_review_pick(self):
        common.log_decision(common.flow_dir(self.flow), kind='decision', by='user',
                            text='rule: skip-plan-review')
        self.ask(self.PICK)
        self.assertIsNone(self.step())
        [message] = self.inbox()
        self.assertEqual((message['summary'], message['by']), (REVIEW_SKIP, 'autopilot'))
        self.assertEqual((self.launch.calls, self.asks()), ([], []))  # no model, no question


class Restarts(SimpleCase):
    """A kill between a start and the record write starts no second plan session."""

    def test_a_session_that_no_supervisor_registered_gets_its_supervisor(self):
        self.kill_on('plan_session')
        with self.assertRaises(Killed):
            self.step()
        common.write_json(self.sdir / 'state.json', {'status': 'starting', 'seq': 0,
                                                     'events': []})
        launched = mock.Mock(return_value={'session': SID})
        with mock.patch.object(sessions, 'launch_reserved', launched):
            self.step()
        self.assertEqual(launched.call_args[0][:3], (SID, 'plan', TASK))
        self.assertEqual((len(self.plans), self.story()['plan_session']), (1, SID))


if __name__ == '__main__':
    unittest.main()
