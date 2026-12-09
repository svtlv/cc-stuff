"""A task counts as done only with its commit (Story 10): uncommitted ticked work."""
import argparse
import io
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
from autopilot_driver import (  # noqa: E402
    common, control, events, plancheck, sessions, supervisor, timing, uncommitted)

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
        text = '### Task 2: B\n\n- [x] b\n\n### Task 1: A\n\n- [x] a\n'
        self.assertEqual(uncommitted.finished_tasks(text), ['Task 2: B', 'Task 1: A'])


class OpenBoxes(unittest.TestCase):
    def test_titles_of_the_sections_with_an_open_box_in_plan_order(self):
        self.assertEqual(uncommitted.open_boxes(OPEN), ['Task 1: First', 'Task 2: Second'])
        self.assertEqual(uncommitted.open_boxes(TASK1_PARTLY), ['Task 1: First', 'Task 2: Second'])
        self.assertEqual(uncommitted.open_boxes(TASK1_TICKED), ['Task 2: Second'])
        self.assertEqual(uncommitted.open_boxes(TASK1_TICKED.replace('- [ ]', '- [x]')), [])

    def test_boxes_before_any_section_and_sections_without_boxes_are_left_out(self):
        self.assertEqual(uncommitted.open_boxes('- [ ] stray\n\n### Task 1: Notes\n\nwords\n'), [])

    def test_boxes_that_the_runner_ignores_belong_to_no_task(self):
        for tail in ('```\n- [ ] example\n```\n', '~~~~md\n~~~\n- [ ] example\n~~~~\n',
                     '## Post-Completion\n\n- [ ] by hand\n', '# Notes\n\n- [ ] later\n',
                     '### Notes\n\nwords\n'):
            with self.subTest(tail=tail):
                text = '# Plan\n\n### Task 1: First\n\n- [x] code\n\n' + tail
                self.assertEqual(uncommitted.open_boxes(text), [])
                self.assertEqual(uncommitted.finished_tasks(text), ['Task 1: First'])

    def test_a_fence_with_an_info_string_does_not_close_a_block(self):
        text = ('### Task 1: First\n\n```\n```python\n- [ ] example\n```\n\n- [ ] more\n')
        self.assertEqual(uncommitted.open_boxes(text), ['Task 1: First'])
        self.assertEqual(uncommitted.task_boxes(text), {'Task 1: First': [0, 1]})

    def test_a_closer_up_to_3_deeper_than_its_opener_ends_the_block(self):
        for opener, closer in (('   ', '    '), ('      ', '   '), ('\t', '       ')):
            with self.subTest(opener=opener, closer=closer):
                text = (f'### Task 1: First\n\n{opener}```\n- [ ] example\n{closer}```\n\n'
                        '- [ ] more\n')
                self.assertEqual(uncommitted.task_boxes(text), {'Task 1: First': [0, 1]})

    def test_a_closer_more_than_3_deeper_than_its_opener_is_content(self):
        text = '### Task 1: First\n\n- [x] code\n\n```\n    ```\n- [ ] example\n```\n'
        self.assertEqual(uncommitted.open_boxes(text), [])

    def test_a_box_that_an_older_runner_sees_is_open(self):
        # before v1.7.0-windows.6 a line indented 4 or more is not a fence
        for tail in ('    ```\n- [ ] more\n    ```\n', '\t~~~\n- [ ] more\n',
                     '```\n- [x] a\n    ```\n```\n\n    ```\n- [ ] more\n'):
            with self.subTest(tail=tail):
                text = '### Task 1: First\n\n- [x] code\n\n' + tail
                self.assertEqual(uncommitted.open_boxes(text), ['Task 1: First'])

    def test_only_a_level_1_or_2_heading_ends_a_task_of_check_plan(self):
        with tempfile.TemporaryDirectory() as tmp:
            plan = Path(tmp) / 'plan.md'
            plan.write_text('# Plan\n\n### Task 1: First\n\n#12 is the issue\n\n- [ ] more\n\n'
                            '## After\n\n- [ ] by hand\n', encoding='utf-8')
            self.assertEqual([t['boxes'] for t in plancheck.check_plan(plan)['tasks']], [1])

    def test_a_sub_heading_stays_a_part_of_its_task(self):
        text = '### Task 1: First\n\n- [x] code\n\n### Tests\n\n- [ ] more\n'
        self.assertEqual(uncommitted.open_boxes(text), ['Task 1: First'])
        self.assertEqual(uncommitted.finished_tasks(text), [])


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


class LocateArchivedPlan(GitCase):
    """locate_plan(archived=True): the plan that the runner moved to completed/."""
    DONE_REL = 'docs/plans/completed/20261206-sample-plan.md'

    def meta(self, kind='run', target=PLAN_REL):
        return {'repo': str(self.repo), 'kind': kind, 'target': target,
                'argv': ['ralphex', target]}

    def put(self, rel, text=OPEN, worktree=False):
        base = self.repo / '.ralphex/worktrees/sample-plan' if worktree else self.repo
        path = base / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
        return path

    def find(self, **kw):
        return uncommitted.locate_plan(self.meta(**kw), PLAN_REL, archived=True)

    def test_the_candidates_come_in_the_order_worktree_plan_worktree_done_repo_plan_repo_done(self):
        paths = [self.put(PLAN_REL, worktree=True), self.put(self.DONE_REL, worktree=True),
                 self.put(PLAN_REL), self.put(self.DONE_REL)]
        for index, path in enumerate(paths):
            self.assertEqual(self.find(), (path, index == 1))
            path.unlink()
        self.assertEqual(self.find(), (None, False))

    def test_an_unticked_repo_copy_does_not_hide_the_archived_worktree_copy(self):
        self.put(PLAN_REL)
        done = self.put(self.DONE_REL, TASK1_TICKED, worktree=True)
        self.assertEqual(self.find(), (done, True))

    def test_with_a_run_worktree_a_repo_done_copy_gives_the_text_not_the_signal(self):
        (self.repo / '.ralphex/worktrees/sample-plan').mkdir(parents=True)
        done = self.put(self.DONE_REL)
        self.assertEqual(self.find(), (done, False))

    def test_an_in_place_run_has_the_signal_from_the_repo_done_copy(self):
        done = self.put(self.DONE_REL)
        self.assertEqual(self.find(), (done, True))
        self.assertEqual(self.find(kind='design'), (done, True))

    def test_the_default_call_does_not_look_in_completed(self):
        self.put(self.DONE_REL, worktree=True)
        self.put(self.DONE_REL)
        self.assertIsNone(uncommitted.locate_plan(self.meta(), PLAN_REL))

    def test_no_target_gives_nothing(self):
        self.assertEqual(uncommitted.locate_plan(self.meta(), None, archived=True), (None, False))

    def test_a_renamed_active_plan_wins_over_a_stale_done_copy(self):
        renamed = 'docs/plans/2026-12-06-sample-plan.md'
        for worktree in (False, True):
            with self.subTest(worktree=worktree):
                self.put(self.DONE_REL, TASK1_TICKED, worktree=worktree)
                active = self.put(renamed, worktree=worktree)
                self.assertEqual(self.find(), (active, False))
                self.assertEqual(uncommitted.locate_plan(self.meta(), PLAN_REL), active)

    def test_a_done_copy_under_the_other_date_prefix_is_found(self):
        done = self.put('docs/plans/completed/2026-12-06-sample-plan.md')
        self.assertEqual(self.find(), (done, True))

    def test_the_completed_folder_is_next_to_the_plan(self):
        done = self.put('plans/team/completed/20261206-sample-plan.md')
        target = 'plans/team/20261206-sample-plan.md'
        self.assertEqual(uncommitted.locate_plan(self.meta(target=target), target, archived=True),
                         (done, True))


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

    def test_a_box_that_only_an_older_runner_counts_is_new_work(self):
        # before v1.7.0-windows.6 a line indented 4 or more is not a fence
        text = '### Task 1: First\n\n- [x] code\n\n    ```\n- [ ] more\n    ```\n'
        plan = make_repo(self.repo, plan_text=text)
        plan.write_text(text.replace('- [ ] more', '- [x] more'), encoding='utf-8')
        self.assertEqual(uncommitted.uncommitted_work(plan)['tasks'], ['Task 1: First'])

    def test_a_task_that_an_older_runner_ends_early_is_new_work(self):
        # before v1.7.0-windows.6 `#123` after the title, or `##x`, ends the task, and an
        # open box that shows a box does not keep the task open
        for tail in ('#123 is the issue\n\n- [ ] more\n', '##note\n- [ ] more\n',
                     '- [ ] write `- [ ]` boxes\n'):
            with self.subTest(tail=tail):
                repo = Path(tempfile.mkdtemp(dir=self.repo.parent))
                text = '# Plan\n\n### Task 1: First\n\n- [ ] code\n\n' + tail
                plan = make_repo(repo, plan_text=text)
                plan.write_text(text.replace('- [ ] code', '- [x] code'), encoding='utf-8')
                self.assertEqual(uncommitted.uncommitted_work(plan)['tasks'], ['Task 1: First'])

    def test_a_partly_ticked_task_gives_none(self):
        plan = make_repo(self.repo)
        plan.write_text(TASK1_PARTLY, encoding='utf-8')
        self.assertIsNone(uncommitted.uncommitted_work(plan))

    def test_a_task_the_commit_already_holds_is_not_listed_again(self):
        plan = make_repo(self.repo, plan_text=TASK1_TICKED)
        plan.write_text(TASK1_TICKED.replace('- [ ] more code', '- [x] more code'),
                        encoding='utf-8')
        self.assertEqual(uncommitted.uncommitted_work(plan)['tasks'], ['Task 2: Second'])

    def test_a_plan_that_git_ignores_gives_none(self):
        plan = make_repo(self.repo, commit_plan=False)
        (self.repo / '.gitignore').write_text('docs/\n', encoding='utf-8')
        plan.write_text(TASK1_TICKED, encoding='utf-8')
        (self.repo / 'README.md').write_text('changed\n', encoding='utf-8')
        self.assertIsNone(uncommitted.uncommitted_work(plan))

    def test_a_plan_that_is_not_committed_counts_every_ticked_task(self):
        plan = make_repo(self.repo, plan_text=TASK1_TICKED, commit_plan=False)
        found = uncommitted.uncommitted_work(plan)
        self.assertEqual(found['tasks'], ['Task 1: First'])
        self.assertIn(PLAN_REL, found['untracked'])

    def test_a_git_status_failure_gives_no_list(self):
        make_repo(self.repo)
        with mock.patch.object(uncommitted.common, 'run_quiet', return_value=(1, '')):
            self.assertEqual(uncommitted.changed_files(self.repo), (None, None, None))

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


class SupervisorCase(GitCase):
    """A supervisor on a real temp repo: the runner is the test, which ticks and commits."""

    def setUp(self):
        super().setUp()
        # the supervisor writes only into its own session folder, inside the temp folder
        patcher = mock.patch.dict(os.environ, {'AUTOPILOT_STATE_DIR': str(self.tmp / 'state')})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.plan = make_repo(self.repo)
        sdir = self.tmp / 'run'
        (sdir / 'inbox').mkdir(parents=True)
        common.write_json(sdir / 'session.json', {
            'kind': 'run', 'target': PLAN_REL, 'repo': str(self.repo),
            'argv': ['ralphex', PLAN_REL], 'policy': timing.load_policy()})
        self.sup = supervisor.Supervisor(sdir)
        self.addCleanup(self.sup.log.close)
        self.sup.state['status'] = 'running'
        self.sup.track_progress()  # the baseline: the plan has no ticked task, HEAD is known

    def events(self, *kinds):
        return [e for e in self.sup.state['events'] if e['kind'] in kinds]

    def lines(self):
        return [events.event_line(e) for e in self.sup.state['events']]

    def tick(self, text=TASK1_TICKED):
        self.plan.write_text(text, encoding='utf-8')

    def commit(self, message, name=None):
        if name:
            (self.repo / name).write_text('x = 1\n', encoding='utf-8')
        git(self.repo, 'add', '-A')
        git(self.repo, 'commit', '-q', '-m', message)

    def age_pending(self, seconds=120):
        for pending in self.sup.done_pending:
            pending['at'] -= seconds


class QueuedStopWaitsForTheCommit(SupervisorCase):
    def setUp(self):
        super().setUp()
        self.sup.state['stop_after'] = True

    def test_a_stop_queued_before_the_commit_does_not_fire_even_after_a_minute(self):
        self.tick()
        self.sup.track_progress()
        self.assertEqual([p['title'] for p in self.sup.done_pending], ['Task 1: First'])
        self.assertFalse(self.sup.stop_requested)
        self.age_pending()
        self.sup.track_progress()
        self.assertFalse(self.sup.stop_requested)
        self.assertEqual(len(self.sup.done_pending), 1)  # still pending: only a commit ends it
        self.assertEqual(self.events('task-done'), [])
        self.assertEqual(len(self.events('task-waiting')), 1)

    def test_the_commit_fires_the_stop_at_once_with_the_task_label(self):
        self.tick()
        self.age_pending()
        self.sup.track_progress()
        self.age_pending()
        self.commit('Task 1: First', 'feature.py')
        self.sup.track_progress()
        self.assertTrue(self.sup.stop_requested)
        self.assertEqual(self.sup.state['stopped_after'], 'Task 1/2')
        self.assertEqual(self.sup.done_pending, [])
        [done] = self.events('task-done')
        self.assertEqual(done['commit'], git(self.repo, 'rev-parse', '--short', 'HEAD'))
        self.assertEqual(done['title'], 'Task 1: First')

    def test_the_commit_in_the_same_tick_as_the_ticks_fires_the_stop_too(self):
        self.tick()
        self.commit('Task 1: First', 'feature.py')
        self.sup.track_progress()
        self.assertTrue(self.sup.stop_requested)
        self.assertEqual(len(self.events('task-done')), 1)
        self.assertEqual(self.events('task-waiting'), [])

    def test_a_new_section_without_a_commit_fires_the_stop_and_drops_the_entry(self):
        self.tick()
        self.sup.track_progress()
        self.sup.scan_line('--- claude review 0: all findings ---')
        self.assertFalse(self.sup.stop_requested)  # the scan thread only marks; the next tick acts
        self.assertEqual(len(self.sup.done_pending), 1)
        self.sup.track_progress()
        self.assertTrue(self.sup.stop_requested)
        self.assertEqual(self.sup.state['stopped_after'], 'Task 1/2')
        self.assertEqual(self.sup.done_pending, [])
        self.assertEqual(len(self.events('task-waiting')), 1)
        self.assertEqual(self.events('task-done'), [])

    def test_a_review_fix_commit_after_that_section_is_a_plain_commit(self):
        self.tick()
        self.sup.track_progress()
        self.sup.scan_line('--- claude review 0: all findings ---')
        self.sup.track_progress()
        self.commit('fix: review finding', 'fix.py')
        self.sup.track_progress()
        self.assertEqual(self.events('task-done'), [])
        [plain] = self.events('commit')
        self.assertEqual(plain['subject'], 'fix: review finding')

    def test_a_commit_that_lands_with_the_section_header_still_pairs(self):
        self.tick()
        self.sup.track_progress()
        self.commit('Task 1: First', 'feature.py')
        self.sup.scan_line('--- claude review 0: all findings ---')
        self.sup.track_progress()  # one tick sees the commit and the header: the commit wins
        self.assertEqual(len(self.events('task-done')), 1)
        self.assertEqual(self.events('task-waiting'), [])

    def test_the_waiting_line_posts_once_only(self):
        self.tick()
        self.sup.track_progress()
        self.age_pending()
        for _ in range(3):
            self.sup.track_progress()
        self.sup.scan_line('--- claude review 0: all findings ---')
        self.sup.track_progress()
        self.assertEqual(len(self.events('task-waiting')), 1)

    def test_a_new_attempt_starts_with_no_pending_task(self):
        self.tick()
        self.sup.track_progress()

        class Exited:
            returncode = 1
            pid = 0

            def poll(self):
                return 1

        def spawn():
            self.sup.proc = Exited()
        with mock.patch.object(self.sup, 'spawn', side_effect=spawn):
            self.assertEqual(self.sup.attempt(), 1)
        self.assertEqual(self.sup.done_pending, [])
        self.assertFalse(self.sup.stop_requested)  # the end of an attempt never fires a stop
        self.assertEqual(len(self.events('task-waiting')), 1)
        # the next attempt's first commit is a plain commit, never the old task's commit
        self.commit('fix: something', 'fix.py')
        self.sup.track_progress()
        self.assertEqual(self.events('task-done'), [])
        self.assertEqual(len(self.events('commit')), 1)

    def test_the_waiting_path_writes_no_done_fields_into_the_task_log(self):
        self.sup.state['task_log']['Task 1: First'] = {
            'index': 1, 'started': common.now() - 300, 'models': ['m'], 'iterations': 1}
        self.tick()
        self.sup.track_progress()
        self.age_pending()
        self.sup.track_progress()
        self.sup.scan_line('--- claude review 0: all findings ---')
        self.sup.track_progress()
        entry = self.sup.state['task_log']['Task 1: First']
        for key in ('done', 'minutes', 'did', 'changes', 'commit'):
            self.assertNotIn(key, entry)

    def test_the_commit_writes_them(self):
        self.tick()
        self.sup.track_progress()
        self.age_pending()
        self.sup.track_progress()
        self.commit('Task 1: First', 'feature.py')
        self.sup.track_progress()
        entry = self.sup.state['task_log']['Task 1: First']
        for key in ('done', 'minutes', 'did', 'changes', 'commit'):
            self.assertIn(key, entry)
        self.assertEqual(len(self.events('task-waiting')), 1)  # then the real line follows
        self.assertEqual(len(self.events('task-done')), 1)

    def test_the_lines_the_chat_sees(self):
        self.tick()
        self.sup.track_progress()
        self.age_pending()
        self.sup.track_progress()
        self.commit('Task 1: First', 'feature.py')
        self.sup.track_progress()
        waiting, done = self.lines()[-2:]
        self.assertEqual(waiting, '… Task 1/2: First: boxes ticked, waiting for the commit')
        self.assertNotIn('done', waiting)
        self.assertTrue(done.startswith('✓ Task 1/2 done'), done)
        self.assertNotIn('no commit yet', done)
        self.assertIn(git(self.repo, 'rev-parse', '--short', 'HEAD'), done)

    def test_the_waiting_line_does_not_wake_the_chat_and_the_done_line_does(self):
        self.assertNotIn('task-waiting', common.WAKE_EVENTS)
        self.assertIn('task-done', common.WAKE_EVENTS)

    def test_a_task_done_event_without_a_commit_has_no_commit_text(self):
        line = events.event_line({'kind': 'task-done', 'task': 1, 'tasks': 2, 'title': 'Task 1: One',
                                  'models': ['m']})
        self.assertNotIn('no commit yet', line)

    def test_a_stop_with_no_queued_stop_still_ends_the_wait_quietly(self):
        self.sup.state['stop_after'] = False
        self.tick()
        self.sup.track_progress()
        self.sup.scan_line('--- claude review 0: all findings ---')
        self.sup.track_progress()
        self.assertFalse(self.sup.stop_requested)
        self.assertEqual(self.sup.done_pending, [])


class StoppedEventReportsUncommittedWork(SupervisorCase):
    def stop_run(self):
        """A hard stop: the runner dies, then the run loop reports it."""
        def attempt():
            self.sup.stop_requested = True
            return -9
        with mock.patch.object(self.sup, 'attempt', side_effect=attempt):
            self.sup.run()
        [stopped] = self.events('stopped')
        return stopped

    def test_a_killed_runner_with_ticked_uncommitted_work_is_reported(self):
        self.tick()
        (self.repo / 'feature.py').write_text('x = 1\n', encoding='utf-8')
        stopped = self.stop_run()
        self.assertIs(stopped['uncommitted'], True)
        self.assertEqual(stopped['tasks'], ['Task 1: First'])
        self.assertEqual(sorted(stopped['files']), sorted([PLAN_REL, 'feature.py']))
        line = events.event_line(stopped)
        self.assertIn('Task 1: First', line)
        self.assertIn('feature.py', line)
        self.assertIn('Commit or discard', line)
        self.assertIn('"resume"', line)
        self.assertEqual(self.sup.state['status'], 'stopped')

    def test_a_clean_stop_has_no_uncommitted_key(self):
        stopped = self.stop_run()
        self.assertNotIn('uncommitted', stopped)
        self.assertNotIn('files', stopped)
        self.assertEqual(events.event_line(stopped), '■ Run stopped.')

    def test_a_stop_after_the_commit_is_clean(self):
        self.tick()
        self.commit('Task 1: First', 'feature.py')
        self.sup.state['stopped_after'] = 'Task 1/2'
        stopped = self.stop_run()
        self.assertNotIn('uncommitted', stopped)
        self.assertEqual(stopped['after'], 'Task 1/2')
        self.assertIn('Say "resume"', events.event_line(stopped))

    def test_the_report_does_not_write_the_result_into_state(self):
        self.tick()
        self.stop_run()
        self.assertNotIn('uncommitted', self.sup.state)

    def test_a_stop_during_the_restart_wait_is_reported_the_same_way(self):
        self.tick()
        self.sup.stop_requested = True
        self.assertFalse(self.sup.sleep_interruptible(5))
        [stopped] = self.events('stopped')
        self.assertIs(stopped['uncommitted'], True)
        self.assertEqual(stopped['tasks'], ['Task 1: First'])

    def test_a_long_file_list_is_shortened_in_the_line_only(self):
        event = {'kind': 'stopped', 'uncommitted': True, 'tasks': ['Task 1: First'],
                 'files': [f'f{n}.py' for n in range(9)]}
        line = events.event_line(event)
        self.assertIn('f0.py', line)
        self.assertIn('+3 more', line)
        self.assertNotIn('f8.py', line)


class ResumeRefusesToSkipUncommittedWork(GitCase):
    def setUp(self):
        super().setUp()
        self.plan = make_repo(self.repo)
        self.sdir = self.tmp / 'session'
        (self.sdir / 'inbox').mkdir(parents=True)
        meta = {'kind': 'run', 'repo': str(self.repo), 'target': PLAN_REL, 'argv': [],
                'cli_args': [], 'flow': None, 'max_restarts': 5}
        (self.sdir / 'session.json').write_text(json.dumps(meta), encoding='utf-8')
        (self.sdir / 'state.json').write_text(json.dumps({'status': 'stopped'}), encoding='utf-8')
        patcher = mock.patch.dict(os.environ, {'AUTOPILOT_STATE_DIR': str(self.tmp / 'state')})
        patcher.start()
        self.addCleanup(patcher.stop)
        cwd = os.getcwd()
        self.addCleanup(os.chdir, cwd)

    def resume(self):
        """(exit code, printed JSON, calls of start_session)."""
        out = io.StringIO()
        with mock.patch.object(sessions, 'start_session',
                               return_value={'session': 'S2'}) as start, \
                redirect_stdout(out):
            try:
                control.cmd_resume(argparse.Namespace(session=str(self.sdir)))
                code = 0
            except SystemExit as exc:
                code = exc.code
        return code, json.loads(out.getvalue().strip().splitlines()[-1]), start

    def tick(self):
        self.plan.write_text(TASK1_TICKED, encoding='utf-8')
        (self.repo / 'src').mkdir()
        (self.repo / 'src/new.py').write_text('x = 1\n', encoding='utf-8')

    def test_a_ticked_task_without_a_commit_blocks_resume_and_starts_no_session(self):
        self.tick()
        code, out, start = self.resume()
        self.assertEqual(code, 1)
        text = out['error']
        self.assertIn('Task 1: First', text)
        self.assertIn(PLAN_REL, text)
        self.assertIn('src/new.py', text)
        self.assertIn(self.repo.as_posix(), text)  # git prints the path with / on Windows too
        self.assertIn('git -C', text)
        self.assertIn('add -A', text)
        self.assertIn('commit', text)
        self.assertIn('skips a task whose boxes are ticked', text)
        start.assert_not_called()
        self.assertFalse((self.sdir / 'reported.json').exists())  # a refused resume changes no state

    def test_the_discard_advice_lists_only_the_changed_files(self):
        self.tick()
        text = self.resume()[1]['error']
        self.assertIn(f'restore --staged --worktree -- {PLAN_REL}', text)
        self.assertIn('clean -f -- src/new.py', text)
        for bad in (' . ', ' .\n', ' -d', 'clean -fd', 'clean -fdx', 'reset --hard'):
            self.assertNotIn(bad, text + '\n')

    def test_the_commands_leave_out_files_that_are_not_of_the_task(self):
        (self.repo / 'notes.txt').write_text('mine\n', encoding='utf-8')
        (self.repo / '.agrouter').mkdir()
        (self.repo / '.agrouter/config').write_text('x\n', encoding='utf-8')
        meta = common.read_json(self.sdir / 'session.json')
        common.write_json(self.sdir / 'session.json', dict(meta, baseline={'notes.txt': 'abc'}))
        self.tick()
        text = self.resume()[1]['error']
        commands = [line for line in text.splitlines() if line.startswith(('Commit', 'Or '))]
        self.assertIn('clean -f -- src/new.py', commands[1])
        self.assertNotIn('notes.txt', commands[1])
        self.assertNotIn('.agrouter', commands[1])
        # run the commit command: the user's file and the config stay out of the commit
        command = commands[0].partition(': ')[2].replace(' commit -- ', ' commit -m task -- ')
        for part in command.split(' && '):  # without a shell: cmd.exe has other quotes
            git(self.repo, *shlex.split(part)[1:])
        left = uncommitted.changed_files(self.repo)[0]
        self.assertEqual(sorted(left), ['.agrouter/config', 'notes.txt'])

    def test_a_reused_supervisor_pid_does_not_block_resume(self):
        state = common.read_json(self.sdir / 'state.json', {}) or {}
        common.write_json(self.sdir / 'state.json', dict(
            state, status='running', pid=os.getpid(), pid_token='of an older process'))
        self.assertFalse(common.session_active(common.read_json(self.sdir / 'state.json')))
        code, out, start = self.resume()
        self.assertEqual((code, out['session']), (0, 'S2'))
        start.assert_called_once()

    def test_after_a_commit_resume_starts(self):
        self.tick()
        git(self.repo, 'add', '-A')
        git(self.repo, 'commit', '-q', '-m', 'task 1')
        code, out, start = self.resume()
        self.assertEqual((code, out['session']), (0, 'S2'))
        start.assert_called_once()
        self.assertTrue((self.sdir / 'reported.json').exists())

    def test_after_the_listed_changes_are_discarded_resume_starts(self):
        self.tick()
        git(self.repo, 'restore', '--staged', '--worktree', '--', PLAN_REL)
        git(self.repo, 'clean', '-f', '--', 'src/new.py')
        code, out, start = self.resume()
        self.assertEqual((code, out['session']), (0, 'S2'))
        start.assert_called_once()

    def test_resume_block_is_none_for_a_run_without_a_plan(self):
        meta = {'kind': 'run', 'repo': str(self.repo), 'target': 'docs/plans/missing.md', 'argv': []}
        self.assertIsNone(uncommitted.resume_block(meta))
        self.assertIsNone(uncommitted.resume_block({'kind': 'run', 'repo': str(self.repo),
                                                    'target': None, 'argv': []}))


class AllTasksDoneAndTaskLabels(SupervisorCase):
    ALL_TICKED = TASK1_TICKED.replace('- [ ] more code', '- [x] more code')

    def start_section(self, text):
        self.plan.write_text(text, encoding='utf-8')
        self.sup.step = {'section': 'task iteration 3', 'phase': 'implementing tasks',
                         'at': common.now(), 'model': None}
        self.sup.announce_step(timed_out=True)

    def test_a_section_on_a_plan_with_every_box_ticked_gives_the_all_done_line(self):
        self.start_section(self.ALL_TICKED)
        self.assertEqual(self.events('task-start'), [])
        [done] = self.events('all-tasks-done')
        self.assertEqual(events.event_line(done), '▶ All tasks done; checking the plan, then reviews')
        self.assertEqual(self.sup.state['task_log'], {})

    def test_a_section_with_open_boxes_keeps_the_task_start_line(self):
        self.start_section(TASK1_TICKED)
        self.assertEqual(self.events('all-tasks-done'), [])
        [start] = self.events('task-start')
        self.assertTrue(events.event_line(start).startswith('▶ Task 2/2 started: Second'))

    def test_the_all_done_event_wakes_the_chat(self):
        self.assertIn('all-tasks-done', common.WAKE_EVENTS)

    def test_a_line_without_a_task_number_or_title_has_no_question_mark(self):
        for kind in ('task-start', 'task-done', 'task-waiting', 'heartbeat', 'stalled',
                     'router-fallback', 'stop-queued'):
            line = events.event_line({'kind': kind, 'minutes': 5, 'models': []}) or ''
            self.assertNotIn('?', line, kind)
            self.assertNotIn('Task ?', line, kind)

    def test_the_task_label_has_three_forms(self):
        self.assertEqual(events.task_label({'task': 2, 'tasks': 5}), 'Task 2/5')
        self.assertEqual(events.task_label({'task': 2}), 'Task 2')
        self.assertEqual(events.task_label({}), 'An unknown task')
        self.assertIn('title unknown', events.event_line({'kind': 'task-start'}))


if __name__ == '__main__':
    unittest.main()
