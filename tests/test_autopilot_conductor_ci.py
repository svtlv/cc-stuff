"""conductci: the CI wait of a story in the conductor (Story 12).

Each test has its own temporary state folder. The checks come from a fake `gh` and `glab` on a
temporary PATH: they print the answer file that the test changes. The test moves the clock of the
driver, so no test waits. No test starts a conductor.
"""
import json
import os
from pathlib import Path
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)
from autopilot_driver import ciwait, common, conductci, conductrec, netwait  # noqa: E402
from test_autopilot import python_tool  # noqa: E402
import test_autopilot_conductor_record as record_tests  # noqa: E402  (no test runs twice)
import test_autopilot_handoff as handoff_tests  # noqa: E402  (the fake gh and glab)

FLOW = record_tests.FLOW
PR, MR = handoff_tests.PR, handoff_tests.MR
run_check = handoff_tests.run_check
POLL_S, NO_CHECKS_S = 60, 300


class CiCase(record_tests.TempCase):
    """A flow with a conductor record, a fake gh and glab, and a clock that the test moves."""

    def setUp(self):
        super().setUp()
        self.make_flow()
        self.worktree = self.tmp / 'worktree'
        self.worktree.mkdir()
        fakebin = self.tmp / 'bin'
        fakebin.mkdir()
        for tool in ('gh', 'glab'):
            python_tool(fakebin / tool, handoff_tests.FAKE_CHECKS)
        self.calls_file, self.answer_file = self.tmp / 'calls.jsonl', self.tmp / 'answer'
        self.clock = 1_000_000.0
        for patcher in (
                mock.patch.dict(os.environ, {
                    'PATH': f"{fakebin}{os.pathsep}{os.environ['PATH']}",
                    'FAKE_CI_CALLS': str(self.calls_file),
                    'FAKE_CI_ANSWER': str(self.answer_file)}),
                mock.patch.object(common, 'now', lambda: self.clock),
                mock.patch.object(ciwait, 'POLL_S', POLL_S),
                mock.patch.object(ciwait, 'NO_CHECKS_S', NO_CHECKS_S)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.running()

    # the answer of the fake tools ---------------------------------------------------------------

    def github(self, *rows, state='OPEN'):
        self.answer_file.write_text(json.dumps({'state': state, 'statusCheckRollup': list(rows)}))

    def running(self):
        self.github(run_check(status='IN_PROGRESS'))

    def gitlab(self, pipeline, state='opened'):
        self.answer_file.write_text(json.dumps({'state': state,
                                                'head_pipeline': {'status': pipeline}}))

    def no_answer(self):
        self.answer_file.write_text('error')

    def calls(self):
        """The command lines that the fake tools got."""
        if not self.calls_file.exists():
            return []
        return [json.loads(line) for line in self.calls_file.read_text().splitlines()]

    # the wait -----------------------------------------------------------------------------------

    def story(self, sid='1'):
        return conductrec.story(conductrec.read(FLOW), sid)

    def checks(self):
        return self.story()['ci']['checks']

    def poll(self, after=POLL_S):
        """One pass of the conductor `after` seconds from now, with the record on disk."""
        self.clock += after
        return conductci.poll(FLOW, '1', self.story(), str(self.worktree))


class NoWait(CiCase):
    """no_wait: the story goes on with no CI wait."""

    def test_a_request_that_the_driver_can_read_gets_a_wait(self):
        for url in (PR, MR):
            with self.subTest(url=url):
                self.assertIsNone(conductci.no_wait(url, str(self.worktree)))
        self.assertEqual(self.calls(), [])

    def test_no_request_gives_a_reason(self):
        for url in (None, ''):
            self.assertEqual(conductci.no_wait(url), conductci.NO_REQUEST)

    def test_a_url_that_is_no_request_gives_a_reason_with_no_part_of_it(self):
        for url in ('https://secret@github.com/o/r/pull/7', f'{PR}?token=secret',
                    'https://bitbucket.org/o/secret/pull-requests/7'):
            with self.subTest(url=url):
                self.assertEqual(conductci.no_wait(url), conductci.NO_URL)

    def test_an_unsupported_host_gives_a_reason(self):
        self.assertIn('not GitHub or GitLab',
                      conductci.no_wait('https://git.example.com/o/r/pull/7'))

    def test_no_tool_gives_a_reason(self):
        empty = self.tmp / 'empty'
        empty.mkdir()
        with mock.patch.dict(os.environ, {'PATH': str(empty)}):
            for url, tool in ((PR, 'gh'), (MR, 'glab')):
                with self.subTest(tool=tool):
                    self.assertIn(f'install {tool}', conductci.no_wait(url))


class Records(CiCase):
    """begin and reset: the record `ci` of the story."""

    def test_the_record_of_a_new_wait(self):
        conductrec.update_story(FLOW, '1', stage='ran', run_session='r1')
        conductrec.update_story(FLOW, '2', stage='run')
        story = conductci.begin(FLOW, '1', PR)
        self.assertEqual(story['ci'], {'url': PR, 't': self.clock, 'checks': None, 'sha': None})
        self.assertEqual(self.story(), story)
        self.assertEqual((story['stage'], story['run_session']), ('ran', 'r1'))  # they stay
        self.assertIsNone(self.story('2')['ci'])

    def test_a_second_begin_keeps_the_wait(self):
        conductci.begin(FLOW, '1', PR)
        self.poll()
        before = self.story()['ci']
        self.clock += 10
        self.assertEqual(conductci.begin(FLOW, '1', PR)['ci'], before)
        self.assertEqual(self.story()['ci'], before)

    def test_another_request_starts_a_new_wait(self):
        conductci.begin(FLOW, '1', PR)
        self.poll()
        other = PR.replace('/7', '/8')
        self.assertEqual(conductci.begin(FLOW, '1', other)['ci'],
                         {'url': other, 't': self.clock, 'checks': None, 'sha': None})

    def test_a_later_commit_of_the_same_request_keeps_the_wait_and_its_commit(self):
        conductci.begin(FLOW, '1', PR, 'aaa')
        self.poll()
        record = conductci.begin(FLOW, '1', PR, 'bbb')['ci']
        self.assertEqual((record['sha'], record['checks'] is None), ('aaa', False))

    def test_a_record_is_stale_for_another_published_commit_only_when_both_are_known(self):
        record = {'url': PR, 'sha': 'aaa'}
        self.assertTrue(conductci.stale(record, 'bbb'))
        for other, sha in ((record, 'aaa'), (record, None), ({'url': PR, 'sha': None}, 'bbb'),
                           (None, 'bbb')):
            self.assertFalse(conductci.stale(other, sha))

    def test_a_reset_starts_the_wait_again(self):
        conductci.begin(FLOW, '1', PR)
        self.github(run_check('FAILURE'))
        self.assertEqual(self.poll(), 'failed')
        self.clock += 500
        new = {'url': PR, 't': self.clock, 'checks': None, 'sha': None}
        for _ in range(2):  # a kill after the reset repeats it
            self.assertEqual(conductci.reset(FLOW, '1')['ci'], new)
        self.github(run_check('SUCCESS'))
        self.assertIsNone(self.poll(after=POLL_S - 1))  # the checks of the new head start late
        self.assertEqual(self.poll(after=1), 'passed')
        self.assertEqual(len(self.calls()), 2)

    def test_a_reset_with_no_wait_changes_nothing(self):
        before = conductrec.update_story(FLOW, '1', stage='merge')
        self.assertEqual(conductci.reset(FLOW, '1'), before)
        self.assertIsNone(self.story()['ci'])


class Polls(CiCase):
    """poll: one lookup when it is due, and the result."""

    def setUp(self):
        super().setUp()
        conductci.begin(FLOW, '1', PR)

    def test_each_github_result(self):
        for rows, state, result in (([run_check('SUCCESS')], 'OPEN', 'passed'),
                                    ([run_check('FAILURE')], 'OPEN', 'failed'),
                                    ([], 'MERGED', 'merged'), ([], 'CLOSED', 'closed')):
            with self.subTest(result=result):
                conductci.reset(FLOW, '1')
                self.github(*rows, state=state)
                self.assertEqual(self.poll(), result)
        self.assertEqual(self.calls()[0],
                         ['gh', 'pr', 'view', PR, '--json', 'state,statusCheckRollup'])

    def test_each_gitlab_result(self):
        conductci.begin(FLOW, '1', MR)
        for pipeline, result in (('running', None), ('manual', 'manual'), ('success', 'passed'),
                                 ('failed', 'failed')):
            with self.subTest(pipeline=pipeline):
                conductci.reset(FLOW, '1')
                self.gitlab(pipeline)
                self.assertEqual(self.poll(), result)
        self.assertEqual({call[0] for call in self.calls()}, {'glab'})

    def test_the_record_has_the_count_of_the_failed_checks_and_no_name(self):
        self.github(run_check('FAILURE'), run_check('SUCCESS'), run_check('FAILURE'))
        self.assertEqual(self.poll(), 'failed')
        self.assertEqual((self.checks()['failed'], self.checks()['total']), (2, 3))
        self.assertNotIn('secret', json.dumps(conductrec.read(FLOW)))  # the fake check name

    def test_checks_that_run_give_no_result(self):
        for _ in range(3):
            self.assertIsNone(self.poll())
        self.github(run_check('SUCCESS'))
        self.assertEqual(self.poll(), 'passed')

    def test_no_lookup_before_its_time(self):
        for after, count in ((0, 0), (POLL_S - 1, 0), (1, 1), (POLL_S - 1, 1), (1, 2)):
            self.poll(after)
            self.assertEqual(len(self.calls()), count)

    def test_a_result_needs_no_second_lookup(self):
        self.github(run_check('SUCCESS'))
        self.assertEqual(self.poll(), 'passed')
        self.github(run_check('FAILURE'))
        for _ in range(3):
            self.assertEqual(self.poll(), 'passed')
        self.assertEqual(len(self.calls()), 1)

    def test_no_checks_after_the_wait_for_the_first_one(self):
        self.github()
        for _ in range(NO_CHECKS_S // POLL_S - 1):
            self.assertIsNone(self.poll())
        self.assertEqual(self.poll(), 'none')

    def test_the_wait_goes_on_after_a_restart(self):
        start = self.story()['ci']['t']
        self.no_answer()
        self.poll()
        # `poll` of this class reads the record from disk: a new conductor has no other state
        self.assertEqual((self.story()['ci']['t'], self.checks()['polled'],
                          self.checks()['errors']), (start, self.clock, 1))
        self.assertIsNone(self.poll(after=POLL_S - 1))
        self.assertEqual(len(self.calls()), 1)
        self.poll(after=1)
        self.assertEqual(self.checks()['errors'], 2)

    def test_the_lookup_runs_in_the_worktree_when_it_is_there(self):
        for folder, where in ((self.worktree, str(self.worktree)),
                              (self.tmp / 'gone', None), (None, None)):
            with self.subTest(folder=folder), mock.patch.object(
                    ciwait, 'look_up', return_value={'result': 'pending'}) as look_up:
                self.clock += POLL_S
                conductci.poll(FLOW, '1', self.story(), folder and str(folder))
                look_up.assert_called_once_with(PR, where)


class Errors(CiCase):
    """A failed lookup counts as an error only with a network."""

    def setUp(self):
        super().setUp()
        conductci.begin(FLOW, '1', PR)
        self.no_answer()

    def test_too_many_errors_end_the_wait(self):
        for _ in range(ciwait.MAX_ERRORS - 1):
            self.assertIsNone(self.poll())
        self.assertEqual(self.poll(), 'unknown')
        self.assertNotIn('secret', json.dumps(conductrec.read(FLOW)))  # the error of the tool

    def test_a_lookup_with_no_network_is_no_error(self):
        self.poll()
        with mock.patch.dict(os.environ, {'AUTOPILOT_NET_CHECK': 'off'}):
            for _ in range(ciwait.MAX_ERRORS):
                self.assertIsNone(self.poll())
        self.assertEqual(self.checks()['errors'], 1)

    def test_only_a_failed_lookup_needs_the_network_check(self):
        with mock.patch.object(netwait, 'online', return_value=True) as online:
            self.poll()
            online.assert_called_once_with(PR)
            self.running()
            self.poll()
            online.assert_called_once()
        self.assertEqual(self.checks()['errors'], 0)  # a good lookup starts the count again


if __name__ == '__main__':
    unittest.main()
