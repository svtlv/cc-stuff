"""Story 9: the route of each decision model start (`decideroute`, `decide.new_start`).

The classes use the fixture of test_autopilot_decision (a flow in a committed repository, a fake
launch of the model, a fake `claude` on the program lookup) and a fake agrouter: `common.run_quiet`
answers a run of `agrouter` and passes every other process on. No test calls the real agrouter,
starts a model, or sends a line to a chat: `wake.deliver` is a mock. Every test has its own
temporary state folder.
"""
import contextlib
import hashlib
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
from autopilot_driver import (  # noqa: E402
    changes, common, decide, decidebrief, decidejob, decideroute, flows, routing, sessions, wake)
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


class Killed(BaseException):
    """A kill: no `except Exception` of the driver catches it."""


def answer(model='claude-opus-5-5', effort='high', cli='claude'):
    return (0, json.dumps({'cli': cli, 'model': model, 'effort': effort}))


ERROR = (1, AGROUTER_TEXT)
TIMEOUT = (None, common.TIMED_OUT)
NO_DECISION = (0, AGROUTER_TEXT)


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

    def flags(self, call):
        return call['extra']['command']['argv'][-4:]


class Routed(RouteCase):
    def test_a_start_asks_agrouter_with_its_brief_and_gets_the_flags(self):
        rec = self.begin()
        [run] = self.runs
        brief = self.brief_of(rec)
        self.assertEqual(run['argv'][:5], [ROUTER_PATH, '--cli', 'claude', '--prompt-file',
                                           str(brief)])
        [call] = self.launch.calls
        argv = call['extra']['command']['argv']
        out = decide.result_file(self.flow, rec['id']).parent
        self.assertEqual(argv[-6:], ['--add-dir', str(out), '--model', 'claude-opus-5-5', '--effort', 'high'])
        [begun] = self.record(rec)['starts']
        self.assertEqual((begun['host'], begun['model'], begun['effort'], begun['source']),
                         ('claude', 'claude-opus-5-5', 'high', 'agrouter'))
        self.assertEqual((begun['fail'], begun['reused'], begun['warned']), (None, False, False))
        self.assertEqual(begun['brief_sha'], hashlib.sha256(brief.read_bytes()).hexdigest())
        self.assertEqual(begun['job_sha'], rec['job_sha'])
        self.deliver.assert_not_called()
        self.assertEqual(len(self.flow_log('autopilot')), 1)  # the start note only

    def test_a_codex_start_gets_its_flags_before_the_prompt(self):
        self.config('executor = codex\ncodex_sandbox = workspace-write\n')
        self.answers.append(answer('gpt-6.2-sol', 'low', cli='codex'))
        rec = self.begin()
        argv = self.launch.calls[0]['extra']['command']['argv']
        out = str(decide.result_file(self.flow, rec['id']).parent)
        self.assertEqual(argv[-8:], ['--add-dir', out, '-m', 'gpt-6.2-sol', '-c',
                                     'model_reasoning_effort="low"', '--',
                                     decidejob.prompt_for(rec['job'])])
        self.assertEqual(self.runs[0]['argv'][2], 'codex')

    def test_two_decisions_ask_agrouter_two_times(self):
        self.begin()
        self.begin()
        self.assertEqual(len(self.runs), 2)

    def test_the_brief_file_holds_the_event_the_story_section_and_a_change_request(self):
        changes._append(self.flow, 'c1', None, 'flow', 'recorded', text='Add a filter to the list')
        rec = self.begin()
        brief = self.brief_of(rec).read_text(encoding='utf-8')
        self.assertIn('Event: plan-prompt', brief)
        self.assertIn(f'Event text: {TEXT}', brief)
        self.assertIn('Flow task: add caching', brief)  # a flow with no story: the flow task
        self.assertIn('Add a filter to the list', brief)
        self.assertEqual(brief, decidebrief.compose(
            rec, flows.load_flow(self.flow), decideroute.event_text(rec))[0])
        self.assertEqual(decideroute.event_file(rec).read_text(encoding='utf-8'), TEXT)

    def test_the_job_bytes_are_those_of_a_start_with_no_route(self):
        rec = self.begin()
        out = decide.result_file(self.flow, rec['id'])
        job = decidejob.build_job(rec['ref'], self.flow, rec['event'], rec['subject'], TEXT,
                                  decidejob.flow_rules(self.flow), str(out))
        self.assertEqual(Path(rec['job']).read_bytes(), job.encode('utf-8'))
        self.assertNotIn('opus', job)


class Reuse(RouteCase):
    def test_a_retry_with_the_same_job_and_brief_reuses_the_route(self):
        rec = self.begin()
        self.answers.append(ERROR)  # a second call would fail: it must not happen
        rec = self.fail_start(rec)
        self.assertEqual(len(self.runs), 1)
        first, second = self.record(rec)['starts']
        self.assertEqual((second['model'], second['effort'], second['source']),
                         ('claude-opus-5-5', 'high', 'agrouter'))
        self.assertEqual((first['reused'], second['reused']), (False, True))
        self.assertEqual((second['brief_sha'], second['job_sha']),
                         (first['brief_sha'], first['job_sha']))
        self.assertNotEqual(second['session'], first['session'])
        self.assertEqual(self.flags(self.launch.calls[1]), ['--model', 'claude-opus-5-5', '--effort', 'high'])
        self.deliver.assert_not_called()

    def test_a_changed_brief_gets_a_new_call(self):
        rec = self.begin()
        self.edit_task('a new task for the flow')
        self.answers.append(answer('claude-sonnet-5-5', 'low'))
        rec = self.fail_start(rec)
        self.assertEqual(len(self.runs), 2)
        first, second = self.record(rec)['starts']
        self.assertNotEqual(first['brief_sha'], second['brief_sha'])
        self.assertEqual((second['model'], second['effort'], second['reused']),
                         ('claude-sonnet-5-5', 'low', False))

    def test_a_failed_first_route_is_not_reused(self):
        self.answers.append(ERROR)
        rec = self.begin()
        rec = self.fail_start(rec)
        self.assertEqual(len(self.runs), 2)  # the retry asked agrouter again
        first, second = self.record(rec)['starts']
        self.assertEqual((first['source'], first['model']), ('default', None))
        self.assertEqual((second['source'], second['model'], second['reused']),
                         ('agrouter', 'claude-opus-5-5', False))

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

    def test_a_route_of_another_host_is_not_reused(self):
        route = {'host': 'codex', 'source': 'agrouter', 'model': 'x', 'job_sha': 'j',
                 'brief_sha': 'b', 'reason': 'r', 'fail': None, 'effort': None}
        rec = {'job_sha': 'j', 'starts': [route]}
        self.assertIsNone(decideroute.reusable(rec, 'claude', 'b'))
        self.assertIsNotNone(decideroute.reusable(rec, 'codex', 'b'))
        self.assertIsNone(decideroute.reusable(rec, 'codex', 'other'))
        self.assertIsNone(decideroute.reusable({**rec, 'job_sha': 'other'}, 'codex', 'b'))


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

    def test_an_error_starts_the_host_default_with_one_line(self):
        self.answers.append(ERROR)
        self.assert_default(self.begin(), 'error')

    def test_a_timeout_starts_the_host_default_with_one_line(self):
        self.answers.append(TIMEOUT)
        self.assert_default(self.begin(), 'timeout')

    def test_no_decision_starts_the_host_default_with_one_line(self):
        self.answers.append(NO_DECISION)
        self.assert_default(self.begin(), 'no-decision')

    def test_a_refused_repository_config_makes_no_call(self):
        (self.repo / '.agrouter').mkdir()
        (self.repo / '.agrouter' / 'config').write_text('api_key = sk-repo\n',
                                                         encoding='utf-8')
        rec = self.begin()
        self.assertEqual(self.runs, [])
        self.assert_default(rec, 'config')

    def test_a_classifier_url_of_the_repository_is_routed_with_no_line(self):
        (self.repo / '.agrouter').mkdir()
        (self.repo / '.agrouter' / 'config').write_text(
            '[classifier.typesafe]\nurl = https://jev.example/v1\n', encoding='utf-8')
        rec = self.begin()
        self.assertEqual(len(self.runs), 1)
        [begun] = self.record(rec)['starts']
        self.assertEqual((begun['source'], begun['fail']), ('agrouter', None))
        self.deliver.assert_not_called()

    def test_a_secret_in_the_brief_makes_no_call_and_no_brief_file(self):
        self.edit_task(decisions.SECRET_TEXT)  # the flow task goes into the brief, not the job
        rec = self.begin()
        self.assertEqual(self.runs, [])
        self.assertFalse(self.brief_of(rec).exists())
        self.assert_default(rec, 'secret')
        stored = json.dumps([self.record(rec), self.flow_log('autopilot')])
        self.assertNotIn('sk-live', stored)

    def test_a_key_line_of_a_story_section_makes_no_call(self):
        """The brief joins the story lines: the check reads the lines as the epic has them."""
        epic = ('### Story 1 \u2014 Add caching\n\n**Depends on:** none\n\n'
                'Cache the list.\napi_key = sk-live-0123456789abcdef\nKeep it small.\n\n'
                '**Done when:** the list is cached.\n')
        found = {'path': 'docs/designs/x.md'}
        with mock.patch.object(flows, 'step_text', return_value=(epic, found, '1')):
            rec = self.begin('plan-prompt',
                             {'story': '1', 'session': 'no-such-session', 'prompt': 'p1'})
        self.assertEqual(self.runs, [])
        self.assertFalse(self.brief_of(rec).exists())
        self.assert_default(rec, 'secret')
        self.assertNotIn('sk-live', json.dumps([self.record(rec), self.flow_log('autopilot')]))

    def test_a_brief_that_cannot_be_built_makes_no_call_and_starts_the_host_default(self):
        with mock.patch.object(decideroute.decidebrief, 'compose', side_effect=OSError('x')):
            rec = self.begin()
        self.assertEqual(self.runs, [])
        self.assert_default(rec, 'error')

    def test_a_brief_that_cannot_be_written_makes_no_call_and_starts_the_host_default(self):
        real = common.atomic_write

        def write(path, *args, **kwargs):
            if Path(path).name == decideroute.BRIEF_FILE:
                raise OSError('disk full')
            return real(path, *args, **kwargs)

        with mock.patch.object(common, 'atomic_write', write):
            rec = self.begin()
        self.assertEqual(self.runs, [])
        self.assertFalse(self.brief_of(rec).exists())
        self.assert_default(rec, 'error')

    def test_a_flow_id_that_is_not_plain_gets_a_log_note_and_no_line(self):
        rec = {'flow': 'not a plain id', 'ref': 'x.d1', 'event': 'plan-prompt'}
        begun = {'warned': True, 'fail': 'error', 'reason': 'x'}
        with mock.patch.object(decideroute.common, 'log_decision') as log, \
                mock.patch.object(decideroute.common, 'flow_dir'):
            self.assertTrue(decideroute.announce(rec, begun, {}))
        log.assert_called_once()
        self.deliver.assert_not_called()

    def test_a_retry_that_fails_again_sends_a_second_line(self):
        self.answers.extend([ERROR, TIMEOUT])
        rec = self.begin()
        self.assertEqual(self.deliver.call_count, 1)
        rec = self.fail_start(rec)
        self.assertEqual(self.deliver.call_count, 2)
        lines = [call[0][1] for call in self.deliver.call_args_list]
        self.assertIn('(error)', lines[0])
        self.assertIn('(timeout)', lines[1])
        first, second = self.record(rec)['starts']
        self.assertEqual((first['fail'], second['fail']), ('error', 'timeout'))

    def test_no_line_when_the_wake_mode_is_off(self):
        with mock.patch.dict(os.environ, {'AUTOPILOT_WAKE': 'off'}):
            self.answers.append(ERROR)
            rec = self.begin()
        self.deliver.assert_not_called()
        [begun] = self.record(rec)['starts']
        self.assertEqual(begun['fail'], 'error')  # the start record and the log still say it
        self.assertEqual(len(self.flow_log('autopilot')), 2)


class NoRouter(RouteCase):
    def test_a_repository_with_no_router_makes_no_call_and_no_line(self):
        with mock.patch.object(routing, 'uses_router', return_value=False):
            rec = self.begin()
        self.assertEqual(self.runs, [])
        self.deliver.assert_not_called()
        [begun] = self.record(rec)['starts']
        self.assertEqual((begun['source'], begun['model'], begun['effort'], begun['fail'],
                          begun['warned'], begun['brief_sha']),
                         ('rule', None, None, None, False, None))
        self.assertFalse(self.brief_of(rec).exists())
        argv = self.launch.calls[0]['extra']['command']['argv']
        self.assertNotIn('--model', argv)
        self.assertEqual(len(self.flow_log('autopilot')), 1)


class Kills(RouteCase):
    def test_a_kill_before_the_start_record_is_saved(self):
        with mock.patch.object(sessions, 'new_session_id', side_effect=Killed), \
                self.assertRaises(Killed):
            self.begin()
        self.assertEqual(len(self.runs), 1)  # the route was asked
        ref = f'{self.flow}.d1'
        self.assertEqual(decide.read_record(self.flow, 'd1')['starts'], [])
        rec = decide.advance(ref)
        self.assert_gave_up(rec, 'interrupted')
        self.assertEqual(self.launch.calls, [])  # no model, no session
        self.assertIsNone(rec['session'])
        self.deliver.assert_not_called()
        self.assertEqual(len(self.runs), 1)

    def test_a_kill_after_the_save_launches_the_same_session_with_the_stored_route(self):
        with mock.patch.object(decide, 'launch', side_effect=Killed), self.assertRaises(Killed):
            self.begin()
        self.assertEqual(self.launch.calls, [])
        saved = decide.read_record(self.flow, 'd1')
        [begun] = saved['starts']
        self.assertEqual((begun['source'], begun['model']), ('agrouter', 'claude-opus-5-5'))
        self.assertEqual(saved['command']['argv'][-4:], ['--model', 'claude-opus-5-5', '--effort', 'high'])
        rec = self.advance(saved)  # the rerun of the conductor
        [call] = self.launch.calls
        self.assertEqual(call['sid'], begun['session'])
        self.assertEqual(self.flags(call), ['--model', 'claude-opus-5-5', '--effort', 'high'])
        self.assertEqual(rec['state'], 'running')
        self.assertEqual(len(self.runs), 1)  # agrouter was not asked a second time


class Rows(RouteCase):
    def test_one_row_for_each_routed_start_in_time_order(self):
        self.assertEqual(decideroute.start_rows(self.flow), [])
        self.answers.append(ERROR)
        first = self.begin()
        second = self.begin('run-failed', {'story': '1', 'session': 'no-such-run'})
        with mock.patch.object(routing, 'uses_router', return_value=False):
            third = self.begin()
        rows = decideroute.start_rows(self.flow)
        self.assertEqual([r['decision'] for r in rows],
                         [first['ref'], second['ref'], third['ref']])
        self.assertEqual([(r['source'], r['model'], r['effort']) for r in rows],
                         [('default', None, None), ('agrouter', 'claude-opus-5-5', 'high'),
                          ('rule', None, None)])
        self.assertEqual(rows[1]['story'], '1')
        self.assertEqual(rows[1]['event'], 'run-failed')
        self.assertEqual(set(rows[0]), {'time', 'decision', 'event', 'story', 'session', 'host',
                                        'model', 'effort', 'source', 'reason', 'reused'})
        self.assertEqual(rows[1]['session'], second['session'])

    def test_a_launched_start_of_an_earlier_record_is_a_default_row(self):
        rec = self.begin()
        saved = self.record(rec)
        saved['starts'] = [{'session': 'old-session', 'time': 5, 'end': None, 'problem': None},
                           {'session': None, 'time': 6, 'end': 6, 'problem': 'no-cli'}]
        common.write_json(decide.decisions_dir(self.flow) / rec['id'] / 'decision.json', saved)
        [row] = decideroute.start_rows(self.flow)
        self.assertEqual((row['session'], row['source'], row['model'], row['reused']),
                         ('old-session', 'default', None, False))
        self.assertTrue(row['reason'])

    def test_a_start_that_never_launched_has_no_row(self):
        rec = self.begin(text=decisions.SECRET_TEXT)  # a failed start: no route
        self.assertEqual(decideroute.start_rows(self.flow), [])
        self.assertEqual(len(self.record(rec)['starts']), 1)

    def test_a_retry_shows_its_reuse(self):
        rec = self.begin()
        self.fail_start(rec)
        self.assertEqual([r['reused'] for r in decideroute.start_rows(self.flow)], [False, True])


class FlagsOfTheCommand(unittest.TestCase):
    def test_a_route_of_another_host_adds_no_flag(self):
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(decide.gate, 'effective_config',
                                                  return_value={'executor': 'claude'}))
            stack.enter_context(mock.patch.object(decide, 'find_program',
                                                  return_value='/opt/fake/bin/claude'))
            route = {'host': 'codex', 'model': 'gpt-6.2-sol', 'effort': 'low'}
            command, problem = decide.command_for('/w', Path('/w/job.md'), Path('/w/out'), route)
            plain, _ = decide.command_for('/w', Path('/w/job.md'), Path('/w/out'))
            self.assertIsNone(problem)
            self.assertEqual(command['argv'], plain['argv'])
            same = {**route, 'host': 'claude', 'model': 'opus', 'effort': 'high'}
            routed, _ = decide.command_for('/w', Path('/w/job.md'), Path('/w/out'), same)
            self.assertEqual(routed['argv'], plain['argv'] + ['--model', 'opus', '--effort', 'high'])


if __name__ == '__main__':
    unittest.main()
