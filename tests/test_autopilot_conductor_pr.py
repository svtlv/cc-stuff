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
from autopilot_driver import conductpr  # noqa: E402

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


if __name__ == '__main__':
    unittest.main()
