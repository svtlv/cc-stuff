"""`remotes.fetch_pushed`: a fetch from the place where a push goes, as `remote_sha` reads it.

Each test makes its own temporary repositories. No network and no real home folder is used.
"""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (a temporary HOME)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
from autopilot_driver import remotes  # noqa: E402


def git(cwd, *args):
    return subprocess.run(['git', *args], cwd=cwd, check=True, capture_output=True,
                          text=True).stdout.strip()


class PushUrlOfAnotherRepository(unittest.TestCase):
    """The fetch URL and the push URL of the remote name two repositories."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.fetch_side, self.push_side = root / 'fetch.git', root / 'push.git'
        for bare in (self.fetch_side, self.push_side):
            git(root, 'init', '-q', '--bare', str(bare))
        self.work = root / 'work'
        git(root, 'init', '-q', str(self.work))
        git(self.work, 'config', 'user.email', 'a@b.c')
        git(self.work, 'config', 'user.name', 'a')
        git(self.work, 'remote', 'add', 'origin', str(self.fetch_side))
        git(self.work, 'remote', 'set-url', '--push', 'origin', str(self.push_side))
        (self.work / 'a.txt').write_text('a', encoding='utf-8')
        git(self.work, 'add', 'a.txt')
        git(self.work, 'commit', '-qm', 'a')
        git(self.work, 'branch', '-M', 'story')
        git(self.work, 'push', '-q', 'origin', 'story')  # to the push URL only
        self.tip = git(self.work, 'rev-parse', 'HEAD')
        # a clone that has no commit of the story branch
        self.clone = root / 'clone'
        git(root, 'init', '-q', str(self.clone))
        git(self.clone, 'remote', 'add', 'origin', str(self.fetch_side))
        git(self.clone, 'remote', 'set-url', '--push', 'origin', str(self.push_side))

    def has(self, folder, sha):
        return subprocess.run(['git', 'cat-file', '-e', f'{sha}^{{commit}}'], cwd=folder,
                              capture_output=True).returncode == 0

    def test_the_tip_is_read_where_a_push_goes_and_the_fetch_takes_it_from_there(self):
        self.assertEqual(remotes.remote_sha(self.clone, 'origin', 'story'), self.tip)
        code, _ = remotes.fetch_pushed(self.clone, 'origin', 'story')
        self.assertEqual(code, 0)
        self.assertTrue(self.has(self.clone, self.tip))

    def test_a_fetch_by_name_does_not_find_the_commit(self):  # the fault of the old call
        subprocess.run(['git', 'fetch', 'origin', 'refs/heads/story'], cwd=self.clone,
                       capture_output=True)
        self.assertFalse(self.has(self.clone, self.tip))

    def test_a_remote_with_one_url_is_fetched_by_its_name(self):
        git(self.clone, 'remote', 'set-url', 'origin', str(self.push_side))
        git(self.clone, 'config', '--unset', 'remote.origin.pushurl')
        self.assertEqual(remotes.push_target(self.clone, 'origin'), ('origin', None))
        code, _ = remotes.fetch_pushed(self.clone, 'origin', 'story')
        self.assertEqual(code, 0)
        self.assertTrue(self.has(self.clone, self.tip))


if __name__ == '__main__':
    unittest.main()
