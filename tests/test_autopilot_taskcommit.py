"""A task counts as done only with its commit (Story 10): uncommitted ticked work."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
from autopilot_driver import uncommitted  # noqa: E402

PLAN_REL = 'docs/plans/20261206-sample-plan.md'
OPEN = """# Sample plan

### Task 1: First

- [ ] write the code
- [ ] write the tests

### Task 2: Second

- [ ] more code
"""
TASK1_TICKED = OPEN.replace('- [ ] write the code', '- [x] write the code') \
    .replace('- [ ] write the tests', '- [x] write the tests')
TASK1_PARTLY = OPEN.replace('- [ ] write the code', '- [x] write the code')


def git(where, *argv):
    out = subprocess.run(
        ['git', '-c', 'user.name=Tester', '-c', 'user.email=tester@example.com',
         '-c', 'commit.gpgsign=false', *argv],
        cwd=where, capture_output=True, text=True, check=True)
    return out.stdout.strip()


def make_repo(root, plan_text=OPEN, commit_plan=True):
    """A git repo in `root` with one commit; the plan is committed when commit_plan is true."""
    root.mkdir(parents=True, exist_ok=True)
    git(root, 'init', '-q')
    (root / 'README.md').write_text('hello\n', encoding='utf-8')
    git(root, 'add', 'README.md')
    git(root, 'commit', '-q', '-m', 'init')
    plan = root / PLAN_REL
    plan.parent.mkdir(parents=True, exist_ok=True)
    plan.write_text(plan_text, encoding='utf-8')
    if commit_plan:
        git(root, 'add', PLAN_REL)
        git(root, 'commit', '-q', '-m', 'add plan')
    return plan


class GitCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        # a temp folder inside some other repo must not count as that repo's work tree
        patcher = mock.patch.dict(os.environ, {'GIT_CEILING_DIRECTORIES': str(self.tmp.parent)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.repo = self.tmp / 'repo'


class FinishedTasks(unittest.TestCase):
    def test_only_sections_with_every_box_ticked_count(self):
        self.assertEqual(uncommitted.finished_tasks(TASK1_TICKED), ['Task 1: First'])
        self.assertEqual(uncommitted.finished_tasks(TASK1_PARTLY), [])
        self.assertEqual(uncommitted.finished_tasks(OPEN), [])

    def test_a_section_without_boxes_and_boxes_before_any_section_are_left_out(self):
        text = '- [x] stray\n\n### Task 1: Notes\n\nonly words\n\n### Task 2: Real\n\n- [X] done\n'
        self.assertEqual(uncommitted.finished_tasks(text), ['Task 2: Real'])

    def test_plan_order_is_kept(self):
        text = '### B\n\n- [x] b\n\n### A\n\n- [x] a\n'
        self.assertEqual(uncommitted.finished_tasks(text), ['B', 'A'])


class LocatePlan(GitCase):
    def meta(self, kind='run', target=PLAN_REL, argv=None):
        return {'repo': str(self.repo), 'kind': kind, 'target': target,
                'argv': argv or ['ralphex', target]}

    def test_the_run_worktree_copy_comes_before_the_repo_copy(self):
        repo_copy = self.repo / PLAN_REL
        branch_copy = self.repo / '.ralphex/worktrees/sample-plan' / PLAN_REL
        for path in (repo_copy, branch_copy):
            path.parent.mkdir(parents=True)
            path.write_text(OPEN, encoding='utf-8')
        self.assertEqual(uncommitted.locate_plan(self.meta(), PLAN_REL), branch_copy)
        self.assertEqual(uncommitted.locate_plan(self.meta(), str(repo_copy)), branch_copy)

    def test_a_branch_flag_names_the_worktree_folder(self):
        branch_copy = self.repo / '.ralphex/worktrees/my-branch' / PLAN_REL
        branch_copy.parent.mkdir(parents=True)
        branch_copy.write_text(OPEN, encoding='utf-8')
        meta = self.meta(argv=['ralphex', '--branch', 'my-branch', PLAN_REL])
        self.assertEqual(uncommitted.locate_plan(meta, PLAN_REL), branch_copy)

    def test_the_repo_copy_is_the_fallback_and_other_kinds_use_it_only(self):
        repo_copy = self.repo / PLAN_REL
        repo_copy.parent.mkdir(parents=True)
        repo_copy.write_text(OPEN, encoding='utf-8')
        branch_copy = self.repo / '.ralphex/worktrees/sample-plan' / PLAN_REL
        self.assertEqual(uncommitted.locate_plan(self.meta(), PLAN_REL), repo_copy)
        branch_copy.parent.mkdir(parents=True)
        branch_copy.write_text(OPEN, encoding='utf-8')
        self.assertEqual(uncommitted.locate_plan(self.meta(kind='design'), PLAN_REL), repo_copy)

    def test_no_plan_gives_none(self):
        self.repo.mkdir()
        self.assertIsNone(uncommitted.locate_plan(self.meta(), PLAN_REL))
        self.assertIsNone(uncommitted.locate_plan(self.meta(), None))

    def test_a_path_outside_the_repo_is_used_as_it_is(self):
        outside = self.tmp / 'elsewhere.md'
        outside.write_text(OPEN, encoding='utf-8')
        self.repo.mkdir()
        self.assertEqual(uncommitted.locate_plan(self.meta(), str(outside)), outside)


class UncommittedWork(GitCase):
    def test_a_ticked_plan_with_no_commit_gives_the_task_and_the_files(self):
        plan = make_repo(self.repo)
        plan.write_text(TASK1_TICKED, encoding='utf-8')
        (self.repo / 'src').mkdir()
        (self.repo / 'src/new code.py').write_text('x = 1\n', encoding='utf-8')
        (self.repo / 'README.md').write_text('changed\n', encoding='utf-8')
        found = uncommitted.uncommitted_work(plan)
        self.assertEqual(found['tasks'], ['Task 1: First'])
        self.assertEqual(sorted(found['files']), sorted([PLAN_REL, 'README.md', 'src/new code.py']))
        self.assertEqual(found['untracked'], ['src/new code.py'])
        self.assertEqual(Path(found['dir']).resolve(), self.repo.resolve())

    def test_a_commit_ends_it(self):
        plan = make_repo(self.repo)
        plan.write_text(TASK1_TICKED, encoding='utf-8')
        self.assertIsNotNone(uncommitted.uncommitted_work(plan))
        git(self.repo, 'add', '-A')
        git(self.repo, 'commit', '-q', '-m', 'task 1')
        self.assertIsNone(uncommitted.uncommitted_work(plan))

    def test_a_partly_ticked_task_gives_none(self):
        plan = make_repo(self.repo)
        plan.write_text(TASK1_PARTLY, encoding='utf-8')
        self.assertIsNone(uncommitted.uncommitted_work(plan))

    def test_a_task_the_commit_already_holds_is_not_listed_again(self):
        plan = make_repo(self.repo, plan_text=TASK1_TICKED)
        plan.write_text(TASK1_TICKED.replace('- [ ] more code', '- [x] more code'),
                        encoding='utf-8')
        self.assertEqual(uncommitted.uncommitted_work(plan)['tasks'], ['Task 2: Second'])

    def test_a_plan_outside_git_gives_none(self):
        folder = self.tmp / 'plain'
        folder.mkdir()
        plan = folder / 'plan.md'
        plan.write_text(TASK1_TICKED, encoding='utf-8')
        self.assertIsNone(uncommitted.uncommitted_work(plan))

    def test_a_missing_plan_gives_none(self):
        make_repo(self.repo)
        self.assertIsNone(uncommitted.uncommitted_work(self.repo / PLAN_REL / 'nope.md'))
        self.assertIsNone(uncommitted.uncommitted_work(self.repo / 'docs/plans/missing.md'))

    def test_a_new_plan_not_tracked_at_head_counts_its_ticked_task(self):
        plan = make_repo(self.repo, plan_text=TASK1_TICKED, commit_plan=False)
        found = uncommitted.uncommitted_work(plan)
        self.assertEqual(found['tasks'], ['Task 1: First'])
        self.assertEqual(found['files'], [PLAN_REL])
        self.assertEqual(found['untracked'], [PLAN_REL])

    def test_a_plan_that_git_ignores_gives_none(self):
        plan = make_repo(self.repo, plan_text=TASK1_TICKED, commit_plan=False)
        (self.repo / '.git/info/exclude').write_text('docs/plans/\n', encoding='utf-8')
        (self.repo / 'other.py').write_text('x = 1\n', encoding='utf-8')
        self.assertIsNone(uncommitted.uncommitted_work(plan))

    def test_a_repo_with_no_commit_counts_the_ticked_task(self):
        self.repo.mkdir()
        git(self.repo, 'init', '-q')
        plan = self.repo / PLAN_REL
        plan.parent.mkdir(parents=True)
        plan.write_text(TASK1_TICKED, encoding='utf-8')
        self.assertEqual(uncommitted.uncommitted_work(plan)['tasks'], ['Task 1: First'])

    def test_a_renamed_file_lists_both_paths(self):
        plan = make_repo(self.repo)
        (self.repo / 'old.py').write_text('x = 1\ny = 2\nz = 3\n', encoding='utf-8')
        git(self.repo, 'add', 'old.py')
        git(self.repo, 'commit', '-q', '-m', 'old')
        git(self.repo, 'mv', 'old.py', 'new.py')
        plan.write_text(TASK1_TICKED, encoding='utf-8')
        files = uncommitted.uncommitted_work(plan)['files']
        self.assertIn('old.py', files)
        self.assertIn('new.py', files)

    def test_a_plan_in_a_nested_worktree_gives_the_task_and_the_worktree_files(self):
        make_repo(self.repo)
        branch = 'sample-plan'
        wt = self.repo / '.ralphex/worktrees' / branch
        git(self.repo, 'worktree', 'add', '-q', str(wt), '-b', branch)
        plan = wt / PLAN_REL
        plan.write_text(TASK1_TICKED, encoding='utf-8')
        (wt / 'feature.py').write_text('x = 1\n', encoding='utf-8')
        found = uncommitted.uncommitted_work(plan)
        self.assertEqual(found['tasks'], ['Task 1: First'])
        self.assertEqual(sorted(found['files']), sorted([PLAN_REL, 'feature.py']))
        self.assertEqual(Path(found['dir']).resolve(), wt.resolve())
        # the repo checkout has no ticked task of its own
        self.assertIsNone(uncommitted.uncommitted_work(self.repo / PLAN_REL))
        git(wt, 'add', '-A')
        git(wt, 'commit', '-q', '-m', 'task 1')
        self.assertIsNone(uncommitted.uncommitted_work(plan))


if __name__ == '__main__':
    unittest.main()
