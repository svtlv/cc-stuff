"""Autopilot 2: regressions found by the code review of the branch."""
import sys
import tempfile
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from autopilot_driver import (  # noqa: E402
    backlog, common, design, flowwatch, limits, questions, remotes)
from test_autopilot_flowwatch import Clocked  # noqa: E402


class FlowSessionListing(Clocked):
    def test_a_session_folder_without_session_json_is_read_again_later(self):
        folder = self.state / 'sessions' / 's1'
        folder.mkdir(parents=True)  # a new session: the folder exists before session.json
        cache = {}
        self.assertEqual(flowwatch.flow_session_dirs(self.flow, cache), [])
        common.write_json(folder / 'session.json', {'flow': self.flow, 'kind': 'run'})
        found = flowwatch.flow_session_dirs(self.flow, cache)
        self.assertEqual([d.name for d, _ in found], ['s1'])

    def test_a_complete_listing_is_cached_until_the_folder_changes(self):
        folder = self.state / 'sessions' / 's1'
        folder.mkdir(parents=True)
        common.write_json(folder / 'session.json', {'flow': self.flow, 'kind': 'run'})
        cache = {}
        flowwatch.flow_session_dirs(self.flow, cache)
        self.assertIsNotNone(cache['stamp'])


class FlowActivity(Clocked):
    def test_unfinished_stories_keep_a_running_flow_active(self):
        info = {'state': 'active', 'steps': {'2': {'state': 'queued'}}}
        self.assertEqual(flowwatch.flow_activity(self.flow, info, sessions=[]),
                         ['stories left: 2'])

    def test_a_stopped_flow_is_not_active_for_the_stories_it_left(self):
        for state in ('stopping', 'stopped'):
            info = {'state': state, 'steps': {'2': {'state': 'queued'}, '3': {'state': 'planning'}}}
            self.assertEqual(flowwatch.flow_activity(self.flow, info, sessions=[]), [], state)


class AcceptError(Clocked):
    def test_the_view_and_the_report_show_why_the_epic_was_not_accepted(self):
        self.add()
        q = questions.flow_questions(self.flow)[0]
        q['accept_error'] = 'the epic has changed'
        self.assertEqual(questions.view(q, [q])['accept_error'], 'the epic has changed')
        text = flowwatch.flow_text({
            'flow': self.flow, 'kind': 'complex', 'stage': 'design',
            'closed': [{'qid': q['qid'], 'state': 'answered', 'answer': {},
                        'accept_error': 'the epic has changed'}]})
        self.assertIn('the epic was not accepted: the epic has changed', text)


class BacklogStepIds(unittest.TestCase):
    def test_an_item_of_story_6a_is_lost_when_the_story_works_elsewhere_under_another_spelling(self):
        with tempfile.TemporaryDirectory() as tmp:
            worktree = Path(tmp)
            (worktree / 'f.md').write_text('x')
            entry = {'step': '6a', 'worktree': str(worktree), 'file': 'f.md', 'state': 'written'}
            self.assertTrue(backlog.lost(entry, {}, Path(tmp) / 'other', 'Story 6A'))
            self.assertFalse(backlog.lost(entry, {}, Path(tmp) / 'other', 'Story 7'))


class LimitTimes(unittest.TestCase):
    def test_parse_reset_reads_iso_text_and_bad_values(self):
        epoch, shown = limits.parse_reset('limit reached, resets at 2026-12-02T08:00:00Z')
        self.assertEqual(shown, '2026-12-02T08:00:00Z')
        self.assertEqual(epoch, 1796198400.0)
        self.assertEqual(limits.parse_reset('limit reached, try later'), (None, None))
        epoch, shown = limits.parse_reset('resets at 2026-13-45T99:00:00Z')
        self.assertIsNone(epoch)

    def test_limit_view_clamps_past_times_and_handles_none(self):
        self.assertIsNone(limits.limit_view(None))
        now = common.now()
        view = limits.limit_view({'since': now - 120, 'resets_at': now - 60,
                                  'next_retry_at': now + 90})
        self.assertEqual(view['resets_in_s'], 0)
        self.assertTrue(0 < view['next_retry_in_s'] <= 90)
        self.assertGreaterEqual(view['waiting_min'], 2)


class DependencyLines(unittest.TestCase):
    def test_a_value_with_more_than_one_id_in_a_part_is_unreadable(self):
        for raw in ('1-3', '1, 2, 4-6', '2 or 3', '1 2', '1/2', 'Story 1 + Story 2'):
            with self.subTest(raw=raw):
                ids, bad = design.parse_deps(raw)
                self.assertIsNone(ids)
                self.assertTrue(bad)

    def test_readable_values_still_give_their_ids(self):
        self.assertEqual(design.parse_deps('Story 1, step 2a and 3 (the parser)'),
                         (['1', '2a', '3'], None))
        self.assertEqual(design.parse_deps('none'), ([], None))


class RemoteUrls(unittest.TestCase):
    def test_the_host_of_https_ssh_and_scp_like_remote_urls(self):
        for url, host in (('https://github.com/o/r.git', 'github.com'),
                          ('ssh://git@gitlab.example.com:22/o/r.git', 'gitlab.example.com'),
                          ('git@github.com:o/r.git', 'github.com'),
                          ('gitea.local:o/r.git', 'gitea.local'),
                          ('/local/path/r.git', None), ('', None)):
            with self.subTest(url=url):
                self.assertEqual(remotes.url_hostname(url), host)

    def test_the_tool_of_a_remote(self):
        self.assertEqual(remotes.remote_host('git@github.com:o/r.git'), 'github')
        self.assertEqual(remotes.remote_host('https://gitlab.com/o/r.git'), 'gitlab')
        self.assertIsNone(remotes.remote_host('https://example.com/o/r.git'))


if __name__ == '__main__':
    unittest.main()
