"""conductsimple in a real conductor process (Story 15): the cases that start a process.

A real `AP flow conduct` process (`AUTOPILOT_LAUNCH_METHOD=popen`) runs a SIMPLE flow to its end.
Its plan session and its run are real too: a supervisor and a fake runner, which writes a plan file,
or does the plan and commits. The runner is older than v1.7.0-windows.7, so it has no design step: a
SIMPLE flow does not need one. The test answers the implement question. The fake `claude` on PATH
writes a mark when a decision model starts: no model may start here.

This file has only the fixture: test_autopilot_conductor_simple_kill uses it. The cases with fakes in
this process are in test_autopilot_conductor_simple and test_autopilot_simple_run.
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
from autopilot_driver import common, conductend, conductrec, flows, simplestory  # noqa: E402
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


if __name__ == '__main__':
    unittest.main()
