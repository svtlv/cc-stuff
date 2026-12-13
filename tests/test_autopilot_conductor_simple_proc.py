"""conductsimple in a real conductor process (Story 15): the cases that start a process.

A real `AP flow conduct` process (`AUTOPILOT_LAUNCH_METHOD=popen`) runs a SIMPLE flow to its end.
Its plan session and its run are real too: a supervisor and a fake runner, which writes a plan file,
or does the plan and commits. The runner is older than v1.7.0-windows.7, so it has no design step: a
SIMPLE flow does not need one. The test answers the implement question. The fake `claude` on PATH
writes a mark when a decision model starts: no model may start here.

It starts real processes, so the file is in INTEGRATION of scripts/run_tests.py. The cases with
fakes in this process are in test_autopilot_conductor_simple and test_autopilot_simple_run. The
publish with a remote and a kill in it is in test_autopilot_simple_run_proc.
"""
import json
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
    common, conductend, conductlaunch, conductrec, flows, gate, questions, simpleexplain,
    simplestory)
import test_autopilot_conductor_kill as conductors  # noqa: E402  (no test runs twice)
import test_autopilot_kill as kill  # noqa: E402  (a module import: its tests do not run twice)

PLAN_REL = 'docs/plans/20261210-cache.md'
PLAN_TEXT = '# Plan: Add the cache\n\n### Task 1: one\n\n- [ ] add the cache\n- [ ] write tests\n'
ARCHIVED = 'docs/plans/completed/20261210-cache.md'
# a runner with no design step: `--plan <task>` writes the plan file and ends; `<plan>` does the
# plan on the branch of its folder, commits it into completed/ and ends
RUNNER = textwrap.dedent(f'''\
    import json, os, subprocess, sys
    from pathlib import Path
    if '--version' in sys.argv:
        print('ralphex v1.7.0-windows.4')
        sys.exit(0)
    plan = Path({PLAN_REL!r})
    if '--plan' in sys.argv:
        print('--- plan iteration 1 ---', flush=True)
        plan.parent.mkdir(parents=True, exist_ok=True)
        plan.write_text({PLAN_TEXT!r}, encoding='utf-8')
        print('plan creation completed in 1s, created ' + plan.as_posix(), flush=True)
        sys.exit(0)
    with open(os.environ['FAKE_RUNS'], 'a', encoding='utf-8') as out:
        out.write(json.dumps({{'argv': sys.argv[1:], 'cwd': os.getcwd()}}) + '\\n')
    print('--- task iteration 1 ---', flush=True)
    done = Path({ARCHIVED!r})
    done.parent.mkdir(parents=True, exist_ok=True)
    done.write_text(plan.read_text(encoding='utf-8').replace('- [ ]', '- [x]'), encoding='utf-8')
    plan.unlink()
    subprocess.run(['git', 'add', '-A', 'docs'], check=True)
    subprocess.run(['git', 'commit', '-qm', 'feat: add the cache'], check=True)
    ''')


class SimpleCase(conductors.ProcCase):
    """A SIMPLE flow with `driver_steps = on`, a real conductor and an old fake runner."""

    CLI_ARGS = []

    def setUp(self):
        super().setUp()
        base = Path(self.tmp.name)
        self.runs_file = base / 'runs.jsonl'
        extra = {'AUTOPILOT_CLI': str(kill.executable(base / 'ralphex-old', RUNNER)),
                 'AUTOPILOT_NO_ROUTER': '1', 'AUTOPILOT_CODEX_LOGIN_OK': '1', 'PYTHONUTF8': '1',
                 'FAKE_RUNS': str(self.runs_file)}
        self.env.update(extra)
        patcher = mock.patch.dict(os.environ, extra)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop('AUTOPILOT_DESIGN', None)  # the fence says that each runner is new
        os.environ.pop(conductend.SWITCH)  # the publish runs: this repository has its own remote
        self.addCleanup(kill.stop_sessions, self.state)
        self.flow = flows.start_flow('simple', 'add caching', str(self.repo),
                                     record={'cli_args': self.CLI_ARGS})['flow']

    def story(self):
        return conductrec.story(self.record(), simplestory.SIMPLE_ID)

    def given(self):
        """The flow started with a plan file."""
        path = self.repo / PLAN_REL
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(PLAN_TEXT, encoding='utf-8')
        with flows.edit_flow(self.flow) as info:
            info['plan'] = str(path.resolve())

    def begin(self):
        """Start the conductor, and answer its implement question with the recommended place."""
        conductlaunch.start(self.flow, 'flow-kind')
        qid = self.wait_for(lambda: self.story()['question'], 'implement question')
        questions.answer(qid, choice=1)

    def ended(self):
        """Wait for the end of the conductor: its result."""
        self.procs[-1].wait(timeout=conductors.WAIT_S)
        return self.last_line()

    def runs(self):
        """What each run of the fake runner got."""
        return [json.loads(line) for line in self.runs_file.read_text().splitlines()]

    def done_notes(self):
        return [e for e in common.read_jsonl(common.flow_dir(self.flow) / 'decisions.jsonl')
                if e.get('text') == 'the flow is done']


class SimpleProcess(SimpleCase):
    """From the task, or from a plan file, to the end of the flow. The repository has no remote:
    the publish ends with no push, and the flow is done."""

    CLI_ARGS = ['--external-review-tool=none', '--wait=1h']

    def assert_done(self, last, sessions):
        self.assertEqual((last['flow'], last['conductor']), (self.flow, 'done'), self.output())
        self.assertEqual((flows.load_flow(self.flow)['state'], self.record()['state']),
                         ('done', 'done'))
        found = self.story()
        self.assertEqual((found['stage'], found['plan_file'], found['title'], found['place']),
                         ('publish', PLAN_REL, 'Add the cache', found['places'][0]))
        self.assertEqual((found['published']['pr'], found['published']['pushed']), (None, False))
        self.assertTrue(found['published']['skipped'])
        self.assertEqual([s['kind'] for s in flows.flow_sessions(self.flow)], sessions)
        [q] = flows.flow_questions(self.flow)
        self.assertEqual((q['question'], q['details_file']), (
            simpleexplain.QUESTION, str(simpleexplain.explain_path(self.flow, 1).resolve())))
        self.assertEqual(len(self.done_notes()), 1)
        self.assertFalse(self.mark.exists(), 'no decision CLI starts')

    def test_a_plan_from_a_task_goes_to_the_end_with_an_old_runner(self):
        self.assertTrue(gate.epic_items())  # the runner is too old for an epic
        self.begin()
        self.assert_done(self.ended(), ['plan', 'run'])
        plan, run = (common.read_json(self.state / 'sessions' / s['session'] / 'session.json')
                     for s in flows.flow_sessions(self.flow))
        self.assertEqual((plan['target'], plan.get('step'), run['target'], run.get('step')),
                         ('add caching', None, PLAN_REL, None))

    def test_a_given_plan_file_runs_in_the_worktree_with_the_flags_of_the_flow(self):
        self.given()
        self.begin()
        self.assert_done(self.ended(), ['run'])
        [run] = self.runs()
        folder = flows.load_flow(self.flow)['run']['path']
        self.assertEqual(Path(run['cwd']).resolve(), Path(folder).resolve())
        self.assertNotEqual(Path(folder).resolve(), self.repo.resolve())
        for arg in (*self.CLI_ARGS, '--branch', 'feature/cache', PLAN_REL):  # the flags after `--`
            self.assertIn(arg, run['argv'])
        self.assertTrue((Path(folder) / ARCHIVED).is_file())


if __name__ == '__main__':
    unittest.main()
