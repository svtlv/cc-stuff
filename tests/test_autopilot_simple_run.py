"""conductsimple: the stages `run` and `publish` of a SIMPLE flow, and its end (Story 15).

The classes start no process but Git and the fakes of `ssh` and `gh`. They call `Conductor.step` in
this process over a flow that started with a plan file, after the user chose a place. The run
command is the real one (`runcmd.start_simple_run`) and the new worktree is a real Git worktree.
Only `sessions.launch_session` is a fake for a run: it writes the session folder by hand, as the
supervisor does, and the test does the work of the runner (`work`) and ends the session. The publish
is the real one too, with the bare remote and the fake `gh` of test_autopilot_steps.

The cases with a real runner are in test_autopilot_conductor_simple_kill (INTEGRATION of
scripts/run_tests.py).
"""
import argparse
import contextlib
import io
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from autopilot_driver import flows, runcmd  # noqa: E402
from autopilot_driver.place import implementation_place  # noqa: E402
import test_autopilot_simple_decide as decide_tests  # noqa: E402  (no test runs twice)
from test_autopilot_conductor_simple import PLAN_REL  # noqa: E402

HERE, WORKTREE = 'Implement in a new branch', 'Implement in a new worktree'


def run_parser():
    parser = argparse.ArgumentParser()
    runcmd.add_parser(parser.add_subparsers(dest='cmd', required=True))
    return parser


class Tokens(decide_tests.DecideCase):
    """The argument tokens of `AP place` go through the parser of `AP run`."""

    def parsed(self, tokens):
        args = run_parser().parse_args(['run', '--plan', PLAN_REL, '--flow', self.flow, *tokens])
        return {k: v for k, v in vars(args).items() if k not in ('cmd', 'fn')}

    def test_each_token_gives_a_namespace_with_every_default(self):
        defaults = {'plan': PLAN_REL, 'flow': self.flow, 'max_restarts': 5, 'force': False,
                    'new_worktree': False, 'worktree_path': None, 'branch': None, 'step': None}
        self.assertEqual(self.parsed([]), defaults)
        place = implementation_place(self.repo, plan=self.repo / PLAN_REL, branch_name='my/cache')
        worktree, here = (o['run_args'] for o in place['options'])
        path = next(o['path'] for o in place['options'] if o['path'])
        self.assertEqual(worktree,
                         ['--new-worktree', '--branch', 'my/cache', '--worktree-path', path])
        self.assertEqual(self.parsed(worktree), {
            **defaults, 'new_worktree': True, 'branch': 'my/cache', 'worktree_path': path})
        self.assertEqual(self.parsed(here), {**defaults, 'branch': 'my/cache'})

    def test_an_unknown_token_is_a_refusal_and_no_end_of_the_process(self):
        with contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()), \
                self.assertRaisesRegex(flows.FlowError, 'refused its arguments'):
            runcmd.start_simple_run(self.flow, PLAN_REL, ['--no-such-flag'])


if __name__ == '__main__':
    unittest.main()
