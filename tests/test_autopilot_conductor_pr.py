"""conductpr: the text of the epic pull request (Story 12).

The tests read an epic file in their own temporary folder. They start no process: `subprocess.Popen`
is a mock that fails, so a model call or a Git call is an error.
"""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)
from autopilot_driver import conductpr, steps  # noqa: E402

FLOW = 'flow-20261210-120000-aaaa'
REL = 'docs/designs/20261201-digest.md'
EPIC_TEXT = """# Digest

## 1. Goal

The digest shows each channel once. Users read it | every day. The third sentence is too much.

- a list item

## 2. Current state

Nothing is here.
"""


def story(n, **fields):
    return {'title': f'Story title {n}', 'state': 'done', 'merged_sha': f'{n:040x}',
            'pr': f'https://github.com/o/r/pull/{n}', **fields}


class Body(unittest.TestCase):

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.wt = Path(tmp.name)
        self.write(EPIC_TEXT.encode())
        self.info = {'design': {'path': REL}, 'steps': {'1': story(1), '2': story(2)},
                     'epic': {'title': 'Digest service', 'path': REL, 'worktree': str(self.wt)}}
        patcher = mock.patch.object(subprocess, 'Popen',
                                    side_effect=AssertionError('no process starts'))
        patcher.start()
        self.addCleanup(patcher.stop)

    def write(self, data, rel=REL):
        path = self.wt / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def body(self):
        return conductpr.body(FLOW, self.info)

    def rows(self):
        return [line for line in self.body().splitlines() if line.startswith('| ')][1:]

    def test_it_has_the_title_the_goal_the_stories_and_the_links(self):
        lines = self.body().splitlines()
        self.assertEqual(lines, [
            'Digest service', '',
            'The digest shows each channel once. Users read it | every day.', '',
            '| Story | Title | State | Pull request | Merged commit |', '|---|---|---|---|---|',
            f'| 1 | Story title 1 | done | https://github.com/o/r/pull/1 | {"0" * 12} |',
            f'| 2 | Story title 2 | done | https://github.com/o/r/pull/2 | {"0" * 12} |',
            '', '(autopilot design publish)'])

    def test_the_last_line_is_the_one_of_design_publish(self):
        self.assertTrue(steps.epic_body(self.info).rstrip().endswith(conductpr.END))

    def test_windows_line_ends_give_the_same_text(self):
        text = self.body()
        self.write(EPIC_TEXT.replace('\n', '\r\n').encode())
        self.assertEqual(self.body(), text)

    def test_the_file_comes_from_its_place_after_the_move(self):
        moved = 'docs/designs/completed/20261201-digest.md'
        (self.wt / REL).unlink()
        self.write(b'# D\n\n## Goal\n\nThe moved epic.\n', moved)
        self.info['design']['path'] = moved
        self.assertIn('\nThe moved epic.\n', self.body())

    def test_no_epic_file_gives_the_title_and_the_table(self):
        whole = self.body()
        table = whole[whole.index('| Story |'):]
        (self.wt / REL).unlink()
        self.assertEqual(self.body(), f'Digest service\n\n{table}')
        (self.wt / REL).mkdir()  # it is no file
        self.assertEqual(self.body(), f'Digest service\n\n{table}')
        for epic in ({'title': 'Digest service', 'path': REL}, {'title': 'Digest service'}):
            self.info.update(epic=epic, design=None)
            self.assertEqual(self.body(), f'Digest service\n\n{table}')

    def test_no_goal_section_and_bytes_that_are_no_text_are_no_error(self):
        for data in (b'# Digest\n\n## Scope\n\nAll.\n', b'\xff\xfe\x00', b''):
            with self.subTest(data=data):
                self.write(data)
                self.assertTrue(self.body().startswith('Digest service\n\n| Story |'))

    def test_a_flow_with_few_facts_has_a_text(self):
        self.assertEqual(conductpr.body(FLOW, {}).splitlines(), [
            f'The epic of flow {FLOW}', '', *conductpr.HEAD, '', conductpr.END])
        self.info['steps'] = {'1': {}}
        self.assertEqual(self.rows(), ['| 1 | \u2014 | queued | \u2014 | \u2014 |'])

    def test_a_title_stays_in_its_cell_and_in_its_line(self):
        self.info['epic']['title'] = 'Digest\n\n## service ' + 'x' * 500
        self.info['steps'] = {'1': story(1, title='a | b\n| c')}
        lines = self.body().splitlines()
        self.assertTrue(lines[0].startswith('Digest ## service x'))
        self.assertEqual(len(lines[0]), conductpr.TITLE_LIMIT)
        self.assertIn('| 1 | a \\| b \\| c | done |', self.rows()[0])

    def test_a_long_epic_is_cut_at_a_row(self):
        for size in (20, 250):
            with self.subTest(size=size):
                self.info['steps'] = {
                    str(n): story(n, title='t' * size) for n in range(1, 301)}
                text, rows = self.body(), self.rows()
                self.assertLessEqual(len(text), conductpr.LIMIT)
                self.assertGreater(len(text), conductpr.LIMIT - 500)  # no row too few
                self.assertTrue(all(row.endswith(f'| {"0" * 12} |') for row in rows))
                self.assertEqual(text.splitlines()[-3:], [
                    f'More stories: {300 - len(rows)}. See the epic file.', '', conductpr.END])
                self.assertIn('The digest shows each channel once.', text)


if __name__ == '__main__':
    unittest.main()
