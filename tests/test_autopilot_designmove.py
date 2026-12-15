"""Autopilot: `design publish` moves the design of a finished epic to docs/designs/completed/."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
from autopilot_driver import designmove  # noqa: E402


class Links(unittest.TestCase):

    OLD, NEW = 'docs/designs/20261201-a.md', 'docs/designs/completed/20261201-a.md'

    def relink(self, text, path='docs/plans/p.md'):
        return designmove.relink(text, path, self.OLD, self.NEW)

    def test_a_path_from_the_root_or_from_the_folder_of_the_file(self):
        for path, text, want in (
                ('docs/plans/p.md', '`docs/designs/20261201-a.md`',
                 '`docs/designs/completed/20261201-a.md`'),
                ('docs/plans/p.md', 'where: docs/designs/20261201-a.md:280.',
                 'where: docs/designs/completed/20261201-a.md:280.'),
                ('docs/plans/p.md', '[a](/docs/designs/20261201-a.md)',
                 '[a](/docs/designs/completed/20261201-a.md)'),
                ('docs/plans/p.md', '[a](../designs/20261201-a.md#story-1 "t")',
                 '[a](../designs/completed/20261201-a.md#story-1 "t")'),
                ('docs/plans/completed/p.md', '[a]: <../../designs/20261201-a.md>',
                 '[a]: <../../designs/completed/20261201-a.md>'),
                ('docs/designs/README.md', '[20261201-a.md](./20261201-a.md)',
                 '[completed/20261201-a.md](./completed/20261201-a.md)'),
                ('plan.md', 'docs/designs/20261201-a.md', 'docs/designs/completed/20261201-a.md')):
            with self.subTest(text):
                done = self.relink(text, path)
                self.assertEqual(done, want)
                self.assertEqual(self.relink(done, path), want)  # a second time changes nothing


if __name__ == '__main__':
    unittest.main()
