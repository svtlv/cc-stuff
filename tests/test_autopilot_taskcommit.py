"""A task counts as done only with its commit (Story 10): uncommitted ticked work."""
import argparse
import io
import json
import os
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
    common, control, events, sessions, supervisor, timing, uncommitted)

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


class LocatePlan(GitCase):
    def meta(self, kind='run', target=PLAN_REL, argv=None):
        return {'repo': str(self.repo), 'kind': kind, 'target': target,
                'argv': argv or ['ralphex', target]}

    def test_a_path_outside_the_repo_is_used_as_it_is(self):
        outside = self.tmp / 'elsewhere.md'
        outside.write_text(OPEN, encoding='utf-8')
        self.repo.mkdir()
        self.assertEqual(uncommitted.locate_plan(self.meta(), str(outside)), outside)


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


class StoppedEventReportsUncommittedWork(SupervisorCase):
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

    def test_the_discard_advice_lists_only_the_changed_files(self):
        self.tick()
        text = self.resume()[1]['error']
        self.assertIn(f'restore --staged --worktree -- {PLAN_REL}', text)
        self.assertIn('clean -f -- src/new.py', text)
        for bad in (' . ', ' .\n', ' -d', 'clean -fd', 'clean -fdx', 'reset --hard'):
            self.assertNotIn(bad, text + '\n')


if __name__ == '__main__':
    unittest.main()
