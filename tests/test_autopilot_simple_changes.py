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
from pathlib import Path
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)
from autopilot_driver import (  # noqa: E402
    changerun, changes, common, conductrec, control, decide, flowcmd, plancmd, simplestory,
    timing)
import test_autopilot_change_apply as apply_tests  # noqa: E402  (no test runs twice)
import test_autopilot_conductor_simple as simple  # noqa: E402
import test_autopilot_simple_decide as decide_tests  # noqa: E402
from test_autopilot_conductor_prompt import SID  # noqa: E402
from test_autopilot_conductor_simple import NO_TASKS, PLAN_REL, PLAN_TEXT, SID2  # noqa: E402
from test_autopilot_flows import git  # noqa: E402
from test_autopilot_simple_decide import NEW_PLAN  # noqa: E402

START_PLAN, STOP_SESSION = plancmd.start_plan, control.stop_session  # a fixture replaces them
CHANGE = 'Use Redis in place of the file store'
SIMPLE = simplestory.SIMPLE_ID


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


class TaskText(Changes, simple.SimpleCase):
    """Before the plan session starts, a change goes into the text that the planner gets."""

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


class Draft(apply_tests.DraftTests, Changes, simple.SimpleCase):
    """The plan session at its draft: the tests of an epic story, for the one story of the flow."""

    STORY, QUESTION = SIMPLE, 'Accept the plan draft?'

    def setUp(self):
        super().setUp()
        self.step()  # the plan session
        self.name = SID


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


class Question(QuestionCase):
    """At the implement question: a `plan-change` decision, then a new explanation and question."""

    def test_a_flow_stop_puts_the_old_plan_back(self):
        [cid] = self.started()
        self.write_plan(NO_TASKS)
        self.edit_flow_json(self.flow, state='stopping')
        self.assertEqual(self.step()['conductor'], 'quiet')
        self.assertEqual((self.text(), self.entry()['phase']), (PLAN_TEXT, None))
        self.assertEqual(self.lines()[-1], (cid, 'refused', None, 'flow-stopping'))

    def test_a_damaged_decision_never_blocks_the_stop(self):
        self.started()
        for rec in self.plan_decisions():
            self.end_session(sdir=common.state_root() / 'sessions' / decide.view(rec)['session'])
        conductrec.update(self.flow, pid=None)
        with mock.patch.object(changerun, 'end_decisions',
                               side_effect=decide.DecisionError('unknown decision')):
            self.assertEqual(flowcmd.stop_flow(self.flow)['state'], 'stopped')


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


if __name__ == '__main__':
    unittest.main()
