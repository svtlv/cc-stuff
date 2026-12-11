"""The run and the publish of a SIMPLE flow in a real conductor process (Story 15): a kill between
the pull request and the end of the flow.

The conductor, the run and its fake runner are the real processes of
test_autopilot_conductor_simple_proc. Here the repository also has a bare remote and the fake `gh`
of test_autopilot_steps. The cases with fakes in this process are in test_autopilot_simple_run.

It starts real processes and kills one, so the file is in INTEGRATION of scripts/run_tests.py.
"""
from pathlib import Path
import sys
import textwrap
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)
from autopilot_driver import flows  # noqa: E402
import test_autopilot_conductor_kill as conductors  # noqa: E402  (no test runs twice)
import test_autopilot_conductor_simple_proc as simple_proc  # noqa: E402
import test_autopilot_steps as step_tests  # noqa: E402
from test_autopilot_flows import git  # noqa: E402

# a conductor that stops between the pull request in flow.json and the end of the flow
ENTRY = textwrap.dedent('''\
    import sys, time
    from pathlib import Path
    sys.path.insert(0, {scripts!r})
    from autopilot_driver import cli, publish

    def close_run(flow, **kwargs):
        Path({mark!r}).write_text(flow, encoding='utf-8')
        time.sleep(600)  # the test kills this process


    publish.close_run = close_run
    cli.main()
    ''')


class PublishKill(simple_proc.SimpleCase, step_tests.EpicRepo):
    """A kill in the publish, with a bare remote and a fake `gh`."""

    def test_a_kill_between_the_request_and_the_close_ends_with_one_publish(self):
        base = Path(self.tmp.name)
        mark, entry = base / 'closing', base / 'entry.py'
        entry.write_text(ENTRY.format(scripts=str(conductors.SCRIPTS), mark=str(mark)),
                         encoding='utf-8')
        self.entry = str(entry)
        self.given()
        self.begin()
        self.wait_for(mark.exists, 'close of the flow')
        info = flows.load_flow(self.flow)
        self.assertTrue(info['publish']['pr'])
        self.assertNotEqual(info['state'], 'done')
        self.assertIsNone(self.story()['published'])
        self.kill()
        self.entry = None  # the watchdog starts the real conductor
        self.restart()
        self.assertEqual(self.ended()['conductor'], 'done', self.output())
        info = flows.load_flow(self.flow)
        self.assertEqual((info['state'], self.record()['state'], len(self.done_notes())),
                         ('done', 'done', 1))
        self.assertEqual(len([a for a in self.gh() if a[:2] == ['pr', 'create']]), 1)
        self.assertEqual(self.remote_sha('feature/cache'),
                         git(self.repo, 'rev-parse', 'feature/cache'))
        self.assertEqual(len(self.runs()), 1)


if __name__ == '__main__':
    unittest.main()
