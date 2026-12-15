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
from autopilot_driver import backlog, limits  # noqa: E402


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


if __name__ == '__main__':
    unittest.main()
