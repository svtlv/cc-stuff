"""conductsimple in a real conductor process (Story 15): the cases that start a process.

A real `AP flow conduct` process (`AUTOPILOT_LAUNCH_METHOD=popen`) runs a SIMPLE flow. Its plan
session is real too: a supervisor and a fake runner that writes a plan file and ends. The runner is
older than v1.7.0-windows.7, so it has no design step: a SIMPLE flow does not need one. The test
answers the implement question, and the conductor ends at the stage `run`, which is not here yet.
The fake `claude` on PATH writes a mark when a decision model starts: no model may start here.

It starts real processes, so the file is in INTEGRATION of scripts/run_tests.py. The cases with
fakes in this process are in test_autopilot_conductor_simple.
"""
import os
from pathlib import Path
import sys
import textwrap
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)
from autopilot_driver import (  # noqa: E402
    common, conductlaunch, conductrec, flows, gate, questions, simpleexplain, simplestory)
import test_autopilot_conductor_kill as conductors  # noqa: E402  (no test runs twice)
import test_autopilot_kill as kill  # noqa: E402  (a module import: its tests do not run twice)

PLAN_REL = 'docs/plans/20261210-cache.md'
PLAN_TEXT = '# Plan: Add the cache\n\n### Task 1: one\n\n- [ ] add the cache\n- [ ] write tests\n'
# a runner with no design step: `--plan <task>` writes the plan file and ends
RUNNER = textwrap.dedent(f'''\
    import sys
    from pathlib import Path
    if '--version' in sys.argv:
        print('ralphex v1.7.0-windows.4')
        sys.exit(0)
    assert '--plan' in sys.argv, sys.argv
    print('--- plan iteration 1 ---', flush=True)
    plan = Path({PLAN_REL!r})
    plan.parent.mkdir(parents=True, exist_ok=True)
    plan.write_text({PLAN_TEXT!r}, encoding='utf-8')
    print('plan creation completed in 1s, created ' + plan.as_posix(), flush=True)
    ''')


class SimpleProcess(conductors.ProcCase):
    """A SIMPLE flow with `driver_steps = on`, a real conductor and an old fake runner."""

    def setUp(self):
        super().setUp()
        runner = kill.executable(Path(self.tmp.name) / 'ralphex-old', RUNNER)
        extra = {'AUTOPILOT_CLI': str(runner), 'AUTOPILOT_NO_ROUTER': '1',
                 'AUTOPILOT_CODEX_LOGIN_OK': '1', 'PYTHONUTF8': '1'}
        self.env.update(extra)
        patcher = mock.patch.dict(os.environ, extra)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop('AUTOPILOT_DESIGN', None)  # the fence says that each runner is new
        self.addCleanup(kill.stop_sessions, self.state)
        self.flow = flows.start_flow('simple', 'add caching', str(self.repo))['flow']

    def story(self):
        return conductrec.story(self.record(), simplestory.SIMPLE_ID)

    def conducted(self):
        """Start the conductor, answer its implement question with the recommended place and wait
        for its end: the stage `run` is not here yet."""
        conductlaunch.start(self.flow, 'flow-kind')
        qid = self.wait_for(lambda: self.story()['question'], 'implement question')
        questions.answer(qid, choice=1)
        self.procs[-1].wait(timeout=conductors.WAIT_S)
        return self.last_line()

    def assert_planned(self, sessions):
        story = self.story()
        self.assertEqual((story['stage'], story['plan_file'], story['title']),
                         ('run', PLAN_REL, 'Add the cache'), self.output())
        self.assertEqual(story['place'], story['places'][0])
        self.assertEqual([s['kind'] for s in flows.flow_sessions(self.flow)], sessions)
        [q] = flows.flow_questions(self.flow)
        self.assertEqual((q['question'], q['details_file']), (
            simpleexplain.QUESTION, str(simpleexplain.explain_path(self.flow, 1).resolve())))
        self.assertFalse(self.mark.exists(), 'no decision CLI starts')

    def test_a_plan_from_a_task_goes_to_the_stage_run_with_an_old_runner(self):
        self.assertTrue(gate.epic_items())  # the runner is too old for an epic
        last = self.conducted()
        self.assertEqual((last['flow'], last['conductor']), (self.flow, 'quiet'))
        self.assert_planned(['plan'])
        [session] = flows.flow_sessions(self.flow)
        meta = common.read_json(self.state / 'sessions' / session['session'] / 'session.json')
        self.assertEqual((meta['target'], meta.get('step')), ('add caching', None))
        self.assertNotIn(self.record()['state'], conductrec.FINAL)

    def test_a_given_plan_file_goes_there_with_no_session(self):
        path = self.repo / PLAN_REL
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(PLAN_TEXT, encoding='utf-8')
        with flows.edit_flow(self.flow) as info:
            info['plan'] = str(path.resolve())
        self.assertEqual(self.conducted()['conductor'], 'quiet')
        self.assert_planned([])


if __name__ == '__main__':
    unittest.main()
