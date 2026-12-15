"""Autopilot 2: backlog items, the flow record, the lock file and the publish commit."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / 'autopilot/skills/autopilot/scripts/autopilot.py'
sys.path.insert(0, str(DRIVER.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from autopilot_driver import backlog, common  # noqa: E402
import test_autopilot as v1  # noqa: E402  (not `import Publish`: its tests would run twice)

git = v1.git

IDENTITY = {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t', 'GIT_COMMITTER_NAME': 't',
            'GIT_COMMITTER_EMAIL': 't@t'}
TODAY, DAY = time.strftime('%Y-%m-%d'), time.strftime('%Y%m%d')


def write(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')
    return path


class BacklogRepo(unittest.TestCase):
    """A git repository with one commit and a driver environment without global configs."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.repo = self.base / 'repo'
        self.repo.mkdir()
        git(self.repo, 'init', '-q', '-b', 'master')
        write(self.repo / 'README.md', 'x\n')
        git(self.repo, 'add', '.')
        git(self.repo, 'commit', '-qm', 'init')
        self.state = self.base / 'state'
        self.env = dict(os.environ, **IDENTITY, AUTOPILOT_STATE_DIR=str(self.state),
                        AUTOPILOT_CONFIG=str(self.base / 'none'),
                        RALPHEX_CONFIG_DIR=str(self.base / 'none'), PYTHONUTF8='1')
        self.evidence = write(self.base / 'evidence.md', 'The cache is never cleared.\n\n'
                              'Seen in review.\n')

    def drive(self, *args, cwd=None, code=0):
        res = subprocess.run([sys.executable, str(DRIVER), *args], cwd=cwd or self.repo,
                             env=self.env, capture_output=True, text=True, encoding='utf-8',
                             timeout=60)
        self.assertEqual(res.returncode, code, res.stderr + res.stdout)
        return json.loads(res.stdout.strip().splitlines()[-1]) if res.stdout.strip() else None

    def add(self, key='cache-clear', slug='cache-clear', worth='yes', priority='P2',
            title='Clear the cache', cwd=None, extra=(), code=0):
        return self.drive('backlog', 'add', '--title', title, '--slug', slug, '--worth', worth,
                          '--priority', priority, '--finding-key', key,
                          '--evidence-file', str(self.evidence), '--criterion', 'Cache cleared',
                          *extra, cwd=cwd, code=code)

    def items(self, folder=None):
        found = (Path(folder or self.repo) / 'docs/backlog').glob('*.md')
        return sorted(p.name for p in found if p.name != 'README.md')

    def readme(self, folder=None):
        return (Path(folder or self.repo) / 'docs/backlog/README.md').read_text(encoding='utf-8')

    def worktree(self, name, branch):
        path = self.base / name
        git(self.repo, 'worktree', 'add', '-q', '-b', branch, str(path))
        return path.resolve()

    def record(self, flow='f1'):
        return json.loads((self.state / 'flows' / flow / 'backlog.json').read_text(encoding='utf-8'))


class BacklogItems(BacklogRepo):

    def test_item_file_format(self):
        out = self.add(extra=['--where', 'src/cache.py:42', '--criterion', 'A test covers it',
                              '--related', 'PR #12 added the cache', '--related', '- Plan x'])
        self.assertEqual((out['created'], out['file'], out['readme']),
                         (True, f'docs/backlog/{DAY}-cache-clear.md', 'added'))
        self.assertEqual(Path(out['path']).read_text(encoding='utf-8'), f'''\
---
worth: yes
added: {TODAY}
where: src/cache.py:42
finding_key: cache-clear
priority: P2
---
# Clear the cache

## Evidence

The cache is never cleared.

Seen in review.

## Acceptance criteria

- [ ] Cache cleared
- [ ] A test covers it

## Related work

- PR #12 added the cache
- Plan x
''')
        item = backlog.parse_item(out['path'])
        self.assertEqual((item['title'], item['worth'], item['where'], item['priority']),
                         ('Clear the cache', 'yes', 'src/cache.py:42', 'P2'))


class ReadmeNavigation(BacklogRepo):

    def test_an_existing_link_line_is_not_added_again(self):
        before = f'# Backlog\n\n## Later (`worth: later`)\n\n1. [Own words]({DAY}-x.md).\n'
        path = write(self.repo / 'docs/backlog/README.md', before)
        self.assertEqual(backlog.readme_add(self.repo, 'yes', 'X', f'{DAY}-x.md', 'P1'), 'exists')
        self.assertEqual(path.read_text(encoding='utf-8'), before)
        self.assertEqual(backlog.readme_add(self.repo, 'yes', 'Y', f'{DAY}-y.md', 'P1'), 'added')
        self.assertEqual(backlog.readme_add(self.repo, 'yes', 'Y', f'{DAY}-y.md', 'P1'), 'exists')
        self.assertEqual(path.read_text(encoding='utf-8').count(f'{DAY}-y.md'), 1)


class BaseCheckout(BacklogRepo):
    """A flow keeps its items out of the checkout where it started."""

    def setUp(self):
        super().setUp()
        patcher = unittest.mock.patch.dict(os.environ, {
            k: self.env[k] for k in (*IDENTITY, 'AUTOPILOT_STATE_DIR', 'AUTOPILOT_CONFIG',
                                     'RALPHEX_CONFIG_DIR')})
        patcher.start()
        self.addCleanup(patcher.stop)

    def flow_json(self, kind='simple', **fields):
        common.write_json(self.state / 'flows/f1/flow.json',
                          {'flow': 'f1', 'kind': kind, 'repo': str(self.repo), 'steps': {},
                           **fields})

    def output(self, folder, *argv):
        return subprocess.check_output(['git', *argv], cwd=folder, text=True).strip()

    def status(self, folder=None):
        return self.output(folder or self.repo, 'status', '--porcelain', '--untracked-files=all')

    def held(self):
        return self.state / 'flows/f1/backlog' / f'{DAY}-cache-clear.md'

    def test_an_item_waits_in_the_flow_folder_until_the_flow_has_its_worktree(self):
        self.flow_json(kind='pending')
        out = self.add(extra=['--flow', 'f1'])
        self.assertEqual((out['created'], out['pending'], out['worktree']), (True, True, None))
        self.assertTrue(out['readme'].startswith('skipped: pending'))
        self.assertEqual(Path(out['path']), self.held())
        self.assertIn('# Clear the cache', self.held().read_text(encoding='utf-8'))
        self.assertEqual(self.status(), '')
        entry = self.record()['items']['cache-clear']
        self.assertEqual((entry['state'], entry['worktree'], entry['branch']),
                         ('pending', None, None))
        listed = self.drive('backlog', 'list', '--flow', 'f1')['items']
        self.assertEqual((listed[0]['state'], listed[0]['exists']), ('pending', True))
        # a pending item is never lost: no second copy, also from another worktree
        other = self.worktree('wt', 'other')
        again = self.add(cwd=other, extra=['--flow', 'f1'])
        self.assertEqual((again['created'], Path(again['path'])), (False, self.held()))
        self.assertEqual(self.items(other), [])
        error = self.add(key='k2', extra=['--flow', 'f1'], code=1)['error']
        self.assertIn('choose another --slug', error)

    def test_the_epic_worktree_keeps_its_navigation_for_design_publish(self):
        wt = self.worktree('epic-wt', 'epic/x')
        self.flow_json(kind='complex', epic={'worktree': str(wt)})
        out = self.add(cwd=wt, extra=['--flow', 'f1'])
        self.assertTrue(out['readme'].startswith('skipped: the epic worktree'))
        self.assertEqual(self.status(wt), f"?? {out['file']}")  # a story merge is not blocked
        [landed] = backlog.land_items('f1', wt)
        self.assertEqual((landed['file'], landed['readme']), (out['file'], 'added'))


if __name__ == '__main__':
    unittest.main()
