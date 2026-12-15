"""Story 9: the route of each decision model start (`decideroute`, `decide.new_start`).

The classes use the fixture of test_autopilot_decision (a flow in a committed repository, a fake
launch of the model, a fake `claude` on the program lookup) and a fake agrouter: `common.run_quiet`
answers a run of `agrouter` and passes every other process on. No test calls the real agrouter,
starts a model, or sends a line to a chat: `wake.deliver` is a mock. Every test has its own
temporary state folder.
"""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)
from autopilot_driver import common, decide, decideroute, flows, routing, wake  # noqa: E402
import test_autopilot_decision as decisions  # noqa: E402  (a module import: no test runs twice)

CLAUDE = [
    {'name': 'claude-opus-5-5', 'aliases': 'opus', 'efforts': ['low', 'high', 'max'], 'about': ''},
    {'name': 'claude-sonnet-5-5', 'aliases': 'sonnet', 'efforts': ['low', 'high'], 'about': ''},
]
CODEX = [{'name': 'gpt-6.2-sol', 'aliases': '', 'efforts': ['low', 'high'], 'about': ''}]
CATALOG = {'claude': CLAUDE, 'codex': CODEX}
ROUTER_PATH = str(Path(tempfile.gettempdir()) / 'ap-fake-bin' / 'agrouter')  # no file
TEXT = decisions.TEXT
AGROUTER_TEXT = 'AGROUTER-OUTPUT-9917: the classifier says no'


def answer(model='claude-opus-5-5', effort='high', cli='claude'):
    return (0, json.dumps({'cli': cli, 'model': model, 'effort': effort}))


class RouteCase(decisions.DecisionCase):
    """A routed start: the router check says "a router is used", and a fake agrouter answers."""

    def setUp(self):
        super().setUp()
        self.runs, self.answers = [], []  # the agrouter runs; the next answers, then the default
        real = common.run_quiet
        self.deliver = mock.Mock(return_value=(wake.NOTIFIED, None))
        for target, name, value in (
                (routing, 'uses_router', mock.Mock(return_value=True)),
                (routing, 'router_catalog', lambda repo: (CATALOG, [])),
                (routing, 'find_program', lambda name, repo: ROUTER_PATH),
                (common, 'run_quiet', self.fake_run(real)),
                (wake, 'deliver', self.deliver)):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        env = {'AGROUTER_CONFIG_DIR': str(Path(self.tmp.name) / 'ar'),
               'RALPHEX_CONFIG_DIR': str(Path(self.tmp.name) / 'rx')}
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)

    def fake_run(self, real):
        def run(argv, *args, **kwargs):
            if argv and argv[0] == ROUTER_PATH:
                self.runs.append({'argv': list(argv), 'cwd': kwargs.get('cwd')})
                return self.answers.pop(0) if self.answers else answer()
            return real(argv, *args, **kwargs)
        return run

    def wake_on(self):
        patcher = mock.patch.dict(os.environ, {'AUTOPILOT_WAKE': 'type'})
        patcher.start()
        self.addCleanup(patcher.stop)

    def record(self, rec):
        return decide.read_record(self.flow, rec['id'])

    def brief_of(self, rec):
        return decideroute.brief_file(rec)

    def edit_task(self, task):
        info = flows.load_flow(self.flow)
        common.write_json(flows.flow_file(self.flow), dict(info, task=task))

    def fail_start(self, rec):
        """The session of the newest start ends failed with no result: decide retries it."""
        self.end(rec, status='failed')
        return self.advance(rec)


class Reuse(RouteCase):
    def test_a_retry_is_routed_for_the_executor_that_launches_it(self):
        """The config changes between two starts: the retry asks for Codex and gets Codex flags."""
        rec = self.begin()
        self.config('executor = codex\ncodex_sandbox = workspace-write\n')
        self.answers.append(answer('gpt-6.2-sol', 'low', cli='codex'))
        rec = self.fail_start(rec)
        first, second = self.record(rec)['starts']
        self.assertEqual((first['host'], second['host']), ('claude', 'codex'))
        self.assertEqual((second['model'], second['source']), ('gpt-6.2-sol', 'agrouter'))
        self.assertEqual(self.runs[1]['argv'][2], 'codex')
        argv = self.launch.calls[-1]['extra']['command']['argv']
        self.assertIn('gpt-6.2-sol', argv)


class Failed(RouteCase):
    def setUp(self):
        super().setUp()
        self.wake_on()

    def assert_default(self, rec, fail):
        """The start used the host default, and the owner chat got one fixed line."""
        [begun] = self.record(rec)['starts']
        self.assertEqual((begun['model'], begun['effort'], begun['source'], begun['fail']),
                         (None, None, 'default', fail))
        self.assertTrue(begun['warned'])
        argv = self.launch.calls[0]['extra']['command']['argv']
        self.assertNotIn('--model', argv)
        self.assertNotIn('--effort', argv)
        self.assertEqual(rec['state'], 'running')  # the model started
        self.deliver.assert_called_once()
        record, line, notice = self.deliver.call_args[0]
        self.assertEqual(line, notice)
        self.assertEqual(line, decideroute.warning_line(rec, fail))
        self.assertTrue(line.startswith('⚠'))
        for text in (self.flow, 'plan-prompt', fail):
            self.assertIn(text, line)
        for text in (AGROUTER_TEXT, TEXT, 'add caching'):  # no agrouter and no repository text
            self.assertNotIn(text, line)
        [note] = [e for e in self.flow_log('autopilot') if e['text'].startswith('the route')]
        self.assertTrue(note['reason'].startswith(f'{fail}: '))
        self.assertEqual(note['kind'], 'note')
        self.assertEqual(len(self.flow_log('autopilot')), 2)  # the start note, the route note

    def test_a_secret_in_the_brief_makes_no_call_and_no_brief_file(self):
        self.edit_task(decisions.SECRET_TEXT)  # the flow task goes into the brief, not the job
        rec = self.begin()
        self.assertEqual(self.runs, [])
        self.assertFalse(self.brief_of(rec).exists())
        self.assert_default(rec, 'secret')
        stored = json.dumps([self.record(rec), self.flow_log('autopilot')])
        self.assertNotIn('sk-live', stored)


if __name__ == '__main__':
    unittest.main()
