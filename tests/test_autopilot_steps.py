"""Autopilot 2: the integration branch epic/<slug>, story worktrees, merges and the final PR."""
import argparse
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
import unittest
import unittest.mock
from contextlib import redirect_stdout

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_autopilot import python_tool  # noqa: E402
from test_autopilot_design import COMPLETE  # noqa: E402
from test_autopilot_flows import DESIGN, FlowRepo, git  # noqa: E402
from autopilot_driver import control, flows, sessions, steps  # noqa: E402

# a complete design with two parallel stories and one that needs both
SMALL = re.sub(r'### Story 1 .*?(?=## 5\.)', '''### Story 1 — Crawler catalog
**Depends on:** none

- **Done when:** the crawler reads its channels from the database.

### Story 2 — Digest setups
**Depends on:** none

- **Done when:** the seeded setup holds every current source.

### Story 3 — CoreAI wiring
**Depends on:** 1, 2

- **Done when:** the seeded setup runs through the new path.

''', COMPLETE, flags=re.S)
# eight stories without dependencies: all may start at once
FLAT = re.sub(r'\*\*Depends on:\*\* .*', '**Depends on:** none', COMPLETE)
EPIC = 'epic/digest'
PLAN = '''# Plan: Crawler catalog

## Overview

Read the sources from the database.

## Implementation Steps

### Task 1: Store the sources

- [ ] add the table
- [ ] run the tests
'''
# gh: auth status, pr view (an open PR into FAKE_PR_BASE) and pr create (a new URL each time)
GH = '''\
import json, os, sys
from pathlib import Path
calls = Path(os.environ['FAKE_GH_CALLS'])
with open(calls, 'a') as f:
    f.write(json.dumps(sys.argv[1:]) + '\\n')
args = sys.argv[1:]
if args[:2] == ['auth', 'status']:
    sys.exit(1 if os.environ.get('FAKE_GH_LOGGED_OUT') else 0)
if args[:2] == ['pr', 'view']:
    if os.environ.get('FAKE_PR_BASE'):
        print(json.dumps({'url': 'https://github.com/o/r/pull/7', 'state': 'OPEN',
                          'baseRefName': os.environ['FAKE_PR_BASE']}))
        sys.exit(0)
    sys.exit(1)
if args[:2] == ['pr', 'create']:
    n = sum(1 for line in calls.read_text().splitlines() if '"create"' in line)
    print(f'https://github.com/o/r/pull/{10 + n}')
    sys.exit(0)
sys.exit(2)
'''


class Interrupted(Exception):
    """A design merge killed at one point."""


class EpicRepo(FlowRepo):
    """A committed repository with a bare remote behind a GitHub URL and a fake gh."""

    def setUp(self):
        super().setUp()
        base = Path(self.tmp.name)
        self.remote = base / 'remote.git'
        git(base, 'init', '-q', '--bare', str(self.remote))
        git(self.repo, 'remote', 'add', 'origin', 'https://github.com/o/r.git')
        git(self.repo, 'config', f'url.{self.remote}.insteadOf', 'https://github.com/o/r.git')
        git(self.repo, 'push', '-q', 'origin', self.branch)
        fakebin = base / 'bin'
        fakebin.mkdir()
        python_tool(fakebin / 'gh', GH)
        self.calls = base / 'gh.jsonl'
        extra = {'PATH': f"{fakebin}{os.pathsep}{os.environ['PATH']}",
                 'FAKE_GH_CALLS': str(self.calls)}
        self.env.update(extra)
        patcher = unittest.mock.patch.dict(os.environ, extra)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.n = 0

    def start(self, text=SMALL):
        self.write(DESIGN, text)
        flow = flows.start_flow('complex', 'build the digest platform', str(self.repo))['flow']
        self.approve(flow)
        return flow, steps.start_epic(flow, self.repo / DESIGN)

    def gh(self):
        return [json.loads(line) for line in self.calls.read_text().splitlines()] \
            if self.calls.exists() else []

    def remote_sha(self, branch):
        out = git(self.repo, 'ls-remote', str(self.remote), f'refs/heads/{branch}')
        return out.split()[0] if out else None

    def epic_wt(self, flow):
        return Path(self.flow_json(flow)['epic']['worktree'])

    def merges(self, flow):
        return git(self.epic_wt(flow), 'log', '--merges', '--format=%s', EPIC).splitlines()

    def work(self, wt, files, message='work'):
        for name, text in files.items():
            path = Path(wt) / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding='utf-8')
        git(wt, 'add', '.')
        git(wt, 'commit', '-qm', message)
        return git(wt, 'rev-parse', 'HEAD')

    def session(self, flow, sid, wt, status='done'):
        """A run session of a story, as `run --step` makes it."""
        self.n += 1
        name = f'20261201-1000{self.n:02d}-run-{self.n:04x}'
        sdir = self.state / 'sessions' / name
        sdir.mkdir(parents=True)
        branch = git(wt, 'branch', '--show-current')
        (sdir / 'session.json').write_text(json.dumps({
            'kind': 'run', 'target': 'docs/plans/20261201-story.md', 'repo': str(wt),
            'argv': ['ralphex', 'docs/plans/20261201-story.md'], 'cli_args': [],
            'start_branch': branch, 'flow': flow, 'step': sid, 'design': DESIGN,
            'created': time.time() + self.n}), encoding='utf-8')
        (sdir / 'state.json').write_text(json.dumps({'status': status, 'events': []}),
                                         encoding='utf-8')
        return name

    def set_status(self, name, status):
        (self.state / 'sessions' / name / 'state.json').write_text(
            json.dumps({'status': status, 'events': []}), encoding='utf-8')

    def story(self, flow, sid, files, publish=True, status='done'):
        """Open, work, run and (by default) publish one story; its worktree and session."""
        wt = Path(steps.open_step(flow, sid)['worktree'])
        self.work(wt, files, f'story {sid}')
        name = self.session(flow, sid, wt, status)
        flows.set_step(flow, sid, 'running', session=name)
        if publish:
            self.publish(name, wt)
        return wt, name

    def publish(self, name, wt, *args, ok=True, env=None):
        return self.ap('publish', name, *args, cwd=wt, ok=ok, env=env)

    def backlog_add(self, flow, wt, key):
        evidence = Path(self.tmp.name) / f'{key}.md'
        evidence.write_text('Evidence.\n', encoding='utf-8')
        return self.ap('backlog', 'add', '--title', f'Item {key}', '--slug', key, '--worth',
                       'yes', '--priority', 'P2', '--finding-key', key, '--evidence-file',
                       str(evidence), '--criterion', 'Done', '--flow', flow, cwd=wt)


class DesignStart(EpicRepo):

    def test_design_start_makes_the_epic_and_moves_no_other_dirty_file(self):
        self.write('wip.txt', 'my own work\n')
        self.write('README.md', 'readme, edited\n')
        self.write('.ralphex/config', 'executor = claude\n')
        self.write(DESIGN, SMALL)
        before = git(self.repo, 'status', '--porcelain', '--untracked-files=all')
        flow, out = self.start()
        wt = Path(out['worktree'])
        self.assertEqual(wt, Path(self.tmp.name).resolve() / 'workspaces/repo/Digest-platform-design')
        self.assertEqual((out['epic'], out['base'], out['design'], out['reused']),
                         (EPIC, self.branch, DESIGN, False))
        self.assertEqual(out['steps'], {'1': 'queued', '2': 'queued', '3': 'queued'})
        self.assertEqual(out['ready'], ['1', '2'])
        self.assertEqual(out['configs'], ['.ralphex/config'])
        self.assertTrue(out['pushed'])
        # one commit with the design only; the configs are copied, not committed
        self.assertEqual(git(wt, 'show', '--name-only', '--format=', EPIC).split(), [DESIGN])
        self.assertEqual(git(wt, 'rev-parse', f'{EPIC}~1'), git(self.repo, 'rev-parse', 'HEAD'))
        self.assertEqual(git(wt, 'status', '--porcelain', '--untracked-files=all'),
                         '?? .ralphex/config')
        self.assertEqual(self.remote_sha(EPIC), git(wt, 'rev-parse', EPIC))
        text = (wt / DESIGN).read_text(encoding='utf-8')
        self.assertIn('<!-- autopilot:steps -->\n| Story | Title |', text)
        self.assertIn('| 3 | CoreAI wiring | 1, 2 | queued |', text)
        # this checkout keeps every file as it was; none of them reached the worktree
        self.assertEqual(git(self.repo, 'status', '--porcelain', '--untracked-files=all'), before)
        self.assertFalse((wt / 'wip.txt').exists())
        self.assertEqual((wt / 'README.md').read_text(encoding='utf-8'), 'readme\n')
        info = self.flow_json(flow)
        self.assertEqual((info['stage'], info['design']['path'], info['epic']['branch'],
                          info['epic']['remote']), ('steps', DESIGN, EPIC, 'origin'))
        status = self.ap('flow', 'status', '--flow', flow)
        self.assertEqual(status['epic']['worktree'], str(wt))
        # a second start (a retry) reuses everything and commits nothing new
        again = self.ap('design', 'start', DESIGN, '--flow', flow)
        self.assertEqual((again['reused'], again['commit'], again['pushed']), (True, None, False))
        self.assertEqual(git(wt, 'rev-list', '--count', EPIC), '2')

    def test_a_second_start_takes_the_re_approved_revision(self):
        flow, out = self.start()
        wt = Path(out['worktree'])
        self.write(DESIGN, SMALL.replace('Digest setups', 'Digest rules'))
        self.approve(flow)
        again = steps.start_epic(flow, self.repo / DESIGN)
        self.assertIn('Digest rules', (wt / DESIGN).read_text(encoding='utf-8'))
        self.assertTrue(again['commit'])

    def test_a_worktree_whose_folder_was_deleted_is_made_again(self):
        flow, out = self.start()
        wt = Path(out['worktree'])
        subprocess.run(['rm', '-rf', str(wt)], check=True)
        again = steps.start_epic(flow, self.repo / DESIGN)
        self.assertFalse(again['reused'])
        self.assertTrue((Path(again['worktree']) / DESIGN).is_file())

    def test_design_start_is_refused_without_a_remote_or_a_signed_in_gh(self):
        self.write(DESIGN, SMALL)
        flow = flows.start_flow('complex', 'x', str(self.repo))['flow']
        self.approve(flow)
        git(self.repo, 'remote', 'rename', 'origin', 'upstream')
        git(self.repo, 'remote', 'remove', 'upstream')
        with self.assertRaisesRegex(flows.FlowError, 'has no git remote'):
            steps.start_epic(flow, self.repo / DESIGN)
        git(self.repo, 'remote', 'add', 'origin', 'https://github.com/o/r.git')
        with unittest.mock.patch.dict(os.environ, {'FAKE_GH_LOGGED_OUT': '1'}):
            with self.assertRaisesRegex(flows.FlowError,
                                        'gh is not logged in to github.com: run "gh auth login"'):
                steps.start_epic(flow, self.repo / DESIGN)
        with unittest.mock.patch.object(steps.shutil, 'which', return_value=None):
            with self.assertRaisesRegex(flows.FlowError, 'gh is not installed'):
                steps.start_epic(flow, self.repo / DESIGN)
        git(self.repo, 'remote', 'set-url', 'origin', 'https://example.com/o/r.git')
        with self.assertRaisesRegex(flows.FlowError, 'no pull request support'):
            steps.start_epic(flow, self.repo / DESIGN)
        self.assertEqual(self.gh()[-1], ['auth', 'status', '--hostname', 'github.com'])
        # nothing was made
        self.assertFalse((Path(self.tmp.name) / 'workspaces').exists())
        self.assertNotEqual(subprocess.run(['git', 'rev-parse', '--verify', '-q', EPIC],
                                           cwd=self.repo).returncode, 0)
        self.assertIsNone(self.flow_json(flow).get('epic'))
        code, out = self.ap('design', 'start', DESIGN, '--flow', flow, ok=False)
        self.assertEqual(code, 1)
        self.assertIn('no pull request support', out['error'])

    def test_design_start_needs_a_complex_flow_and_a_ready_design(self):
        self.write(DESIGN, SMALL.replace('**Depends on:** 1, 2', '**Depends on:** 9'))
        simple = flows.start_flow('simple', 'x', str(self.repo))['flow']
        with self.assertRaisesRegex(flows.FlowError, 'is simple: design start needs a complex'):
            steps.start_epic(simple, self.repo / DESIGN)
        flow = flows.start_flow('complex', 'x', str(self.repo))['flow']
        with self.assertRaisesRegex(flows.FlowError, 'not ready: .*depends on 9'):
            steps.start_epic(flow, self.repo / DESIGN)
        with self.assertRaisesRegex(flows.FlowError, 'inside the repository'):
            steps.start_epic(flow, Path(self.tmp.name) / 'none.md')


class StoryWorktrees(EpicRepo):

    def test_two_parallel_story_worktrees_from_the_epic(self):
        flow, out = self.start()
        head = git(self.repo, 'rev-parse', EPIC)
        one, two = steps.open_step(flow, '1'), steps.open_step(flow, 'Story 2')
        root = Path(self.tmp.name).resolve() / 'workspaces/repo'
        self.assertEqual((one['branch'], Path(one['worktree'])),
                         ('feature/digest-1-crawler-catalog', root / 'Digest-platform-design-1'))
        self.assertEqual((two['branch'], Path(two['worktree'])),
                         ('feature/digest-2-digest-setups', root / 'Digest-platform-design-2'))
        for story in (one, two):
            self.assertEqual((story['state'], story['base'], story['forked_from']),
                             ('planning', EPIC, head))
            self.assertEqual(git(story['worktree'], 'branch', '--show-current'), story['branch'])
            self.assertTrue((Path(story['worktree']) / DESIGN).is_file())
        info = self.flow_json(flow)
        self.assertEqual(info['steps']['1']['branch'], one['branch'])
        self.assertEqual(info['steps']['2']['worktree'], two['worktree'])
        with self.assertRaisesRegex(flows.FlowError, 'waits for step'):
            steps.open_step(flow, '3')
        self.assertEqual(self.states(flow)['3'], 'queued')
        # a story in planning gets its worktree again
        self.assertTrue(steps.open_step(flow, '1')['reused'])
        cli = self.ap('design', 'worktree', '2', '--flow', flow)
        self.assertEqual((cli['reused'], cli['worktree']), (True, two['worktree']))

    def test_four_threads_reserve_only_three_stories(self):
        flow, _ = self.start(FLAT)
        results, errors = {}, {}

        def worker(sid):
            try:
                results[sid] = steps.open_step(flow, sid)
            except flows.FlowError as exc:
                errors[sid] = str(exc)

        threads = [threading.Thread(target=worker, args=(sid,)) for sid in ('1', '2', '3', '4')]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual((len(results), len(errors)), (3, 1))
        refused = next(iter(errors))
        self.assertIn('at most 3 steps plan, run or merge at the same time', errors[refused])
        states = self.states(flow)
        self.assertEqual(sorted(k for k, v in states.items() if v == 'planning'), sorted(results))
        self.assertEqual(states[refused], 'queued')
        for out in results.values():
            self.assertTrue(Path(out['worktree']).is_dir())

    def test_a_failed_create_queues_the_story_again(self):
        flow, _ = self.start()
        with unittest.mock.patch.object(steps, 'add_worktree',
                                        side_effect=flows.FlowError('git worktree add failed')):
            with self.assertRaisesRegex(flows.FlowError, 'git worktree add failed'):
                steps.open_step(flow, '1')
        self.assertEqual(self.states(flow)['1'], 'queued')
        flows.set_step(flow, '2', 'failed')
        with self.assertRaisesRegex(flows.FlowError, 'story 2 is failed: design worktree takes'):
            steps.open_step(flow, '2')


class RunAndResume(EpicRepo):

    def run_args(self, flow, **extra):
        values = dict(plan='docs/plans/20261201-catalog.md', flow=flow, step='1', force=False,
                      new_worktree=False, worktree_path=None, branch=None, cli_args=[],
                      max_restarts=5)
        values.update(extra)
        return argparse.Namespace(**values)

    def in_folder(self, folder):
        cwd = os.getcwd()
        os.chdir(folder)
        self.addCleanup(os.chdir, cwd)

    def test_run_step_records_the_session_and_the_plan(self):
        flow, _ = self.start()
        wt = Path(steps.open_step(flow, '1')['worktree'])
        (wt / 'docs/plans').mkdir(parents=True)
        (wt / 'docs/plans/20261201-catalog.md').write_text(PLAN, encoding='utf-8')
        self.in_folder(wt)
        started = {'session': 'S1', 'flow': flow, 'state_dir': 'x'}
        with unittest.mock.patch.object(sessions, 'require_tools'), \
                unittest.mock.patch.object(sessions, 'start_session',
                                           return_value=started) as start, \
                redirect_stdout(io.StringIO()) as out:
            sessions.cmd_run(self.run_args(flow))
        args, kwargs = start.call_args
        self.assertEqual(args[:2], ('run', 'docs/plans/20261201-catalog.md'))
        self.assertEqual(args[5], {'step': '1', 'design': DESIGN})
        self.assertFalse(kwargs['report'])
        self.assertEqual(json.loads(out.getvalue())['step'], '1')
        step = self.flow_json(flow)['steps']['1']
        self.assertEqual((step['state'], step['session'], step['plan']),
                         ('running', 'S1', 'docs/plans/20261201-catalog.md'))
        with unittest.mock.patch.object(sessions, 'require_tools'), \
                redirect_stdout(io.StringIO()) as out, self.assertRaises(SystemExit):
            sessions.cmd_run(self.run_args(flow, new_worktree=True))
        self.assertIn('runs in its own worktree', out.getvalue())
        os.chdir(self.repo)
        self.write('docs/plans/20261201-catalog.md', PLAN)
        with unittest.mock.patch.object(sessions, 'require_tools'), \
                redirect_stdout(io.StringIO()) as out, self.assertRaises(SystemExit):
            sessions.cmd_run(self.run_args(flow))
        self.assertIn('run story 1 from its worktree', out.getvalue())

    def test_a_resumed_story_session_keeps_its_step(self):
        flow, _ = self.start()
        wt = Path(steps.open_step(flow, '1')['worktree'])
        name = self.session(flow, '1', wt, status='failed')
        meta_path = self.state / 'sessions' / name / 'session.json'
        meta = json.loads(meta_path.read_text(encoding='utf-8'))
        meta.update(context={'files': []}, worktree={'path': 'x'}, source_repo='y')
        meta_path.write_text(json.dumps(meta), encoding='utf-8')
        flows.set_step(flow, '1', 'running', session=name)
        self.in_folder(self.repo)
        with unittest.mock.patch.object(control, 'start_session',
                                        return_value={'session': 'S2', 'flow': flow}) as start, \
                redirect_stdout(io.StringIO()) as out:
            control.cmd_resume(argparse.Namespace(session=name))
        args, kwargs = start.call_args
        self.assertEqual(args[4], flow)
        self.assertEqual(args[5], {'step': '1', 'design': DESIGN, 'context': {'files': []}})
        self.assertEqual(Path(os.getcwd()).resolve(), wt.resolve())
        self.assertEqual(json.loads(out.getvalue())['step'], '1')
        self.assertEqual(self.flow_json(flow)['steps']['1']['session'], 'S2')
        self.assertEqual(control.resume_extra({'kind': 'run', 'repo': 'r', 'flow': 'f'}), {})


class PublishStory(EpicRepo):

    def test_publish_step_opens_a_pr_into_the_epic_and_records_the_pushed_commit(self):
        flow, _ = self.start()
        wt, name = self.story(flow, '1', {'a.txt': 'a\n'}, publish=False)
        out = self.publish(name, wt)
        self.assertEqual((out['base'], out['step'], out['pushed']), (EPIC, '1', True))
        branch = 'feature/digest-1-crawler-catalog'
        self.assertEqual(out['published_sha'], self.remote_sha(branch))
        create = self.gh()[-1]
        self.assertEqual(create[:2], ['pr', 'create'])
        self.assertEqual((create[create.index('--base') + 1], create[create.index('--head') + 1]),
                         (EPIC, branch))
        step = self.flow_json(flow)['steps']['1']
        self.assertEqual((step['pr'], step['published_sha'], step['session']),
                         (out['pr']['url'], out['published_sha'], name))

    def test_publish_step_refuses_another_base_and_a_push_without_a_pr(self):
        flow, _ = self.start()
        wt, name = self.story(flow, '1', {'a.txt': 'a\n'}, publish=False)
        code, out = self.publish(name, wt, '--base', self.branch, ok=False)
        self.assertEqual(code, 1)
        self.assertIn(f'goes into the integration branch {EPIC}, not into {self.branch}',
                      out['error'])
        code, out = self.publish(name, wt, '--mode', 'push', ok=False)
        self.assertIn('needs a pull request into', out['error'])
        code, out = self.publish(name, wt, '--step', '2', ok=False)
        self.assertIn('belongs to story 1, not to story 2', out['error'])

    def test_a_missing_remote_base_fails(self):
        flow, _ = self.start()
        wt, name = self.story(flow, '1', {'a.txt': 'a\n'}, publish=False)
        git(self.repo, 'push', '-q', 'origin', '--delete', EPIC)
        code, out = self.publish(name, wt, ok=False)
        self.assertEqual(code, 1)
        self.assertIn(f'the integration branch {EPIC} is not on origin', out['error'])
        self.assertIsNone(self.remote_sha('feature/digest-1-crawler-catalog'))
        self.assertFalse(any(c[:2] == ['pr', 'create'] for c in self.gh()))
        # the final pull request needs its base on the remote too
        git(self.repo, 'branch', 'develop')
        self.edit_flow_json(flow, base_branch='develop')
        with self.assertRaisesRegex(flows.FlowError, 'base branch develop is not on origin'):
            steps.publish_epic(flow)

    def test_a_reused_pr_with_a_wrong_base_fails(self):
        flow, _ = self.start()
        wt, name = self.story(flow, '1', {'a.txt': 'a\n'}, publish=False)
        code, out = self.publish(name, wt, ok=False, env=dict(self.env, FAKE_PR_BASE=self.branch))
        self.assertEqual(code, 1)
        self.assertIn(f'goes into {self.branch}, not into {EPIC}', out['error'])
        self.assertNotIn('pr', self.flow_json(flow)['steps']['1'])
        out = self.publish(name, wt, env=dict(self.env, FAKE_PR_BASE=EPIC))
        self.assertEqual(out['pr'], {'url': 'https://github.com/o/r/pull/7', 'created': False,
                                     'base': EPIC})
        self.assertEqual(self.flow_json(flow)['steps']['1']['pr'], 'https://github.com/o/r/pull/7')
        with unittest.mock.patch.dict(os.environ, {'FAKE_PR_BASE': EPIC}):
            with self.assertRaisesRegex(flows.FlowError, f'not into {self.branch}'):
                steps.publish_epic(flow)


class Merge(EpicRepo):

    def test_merge_order_the_table_commit_and_a_dependent_story_from_the_merged_head(self):
        flow, _ = self.start()
        self.story(flow, '1', {'a.txt': 'a\n'})
        self.story(flow, '2', {'b.txt': 'b\n'})
        two = steps.merge_step(flow, '2')
        self.assertEqual((two['merged'], two['state'], two['retry'], two['ready']),
                         (True, 'done', False, []))
        wt = self.epic_wt(flow)
        # the table commit: only the design, with story 2 done
        self.assertEqual(git(wt, 'log', '-1', '--format=%s'), 'docs(epic): story 2 done')
        self.assertEqual(git(wt, 'show', '--name-only', '--format=', 'HEAD').split(), [DESIGN])
        text = (wt / DESIGN).read_text(encoding='utf-8')
        self.assertIn('| 2 | Digest setups | none | done | — | `feature/digest-2-digest-setups` |'
                      ' [#', text)
        self.assertIn('| 1 | Crawler catalog | none | running |', text)
        one = steps.merge_step(flow, '1')
        self.assertEqual(one['ready'], ['3'])
        self.assertEqual(self.merges(flow), [
            'Merge story 1: Crawler catalog (https://github.com/o/r/pull/11)',
            'Merge story 2: Digest setups (https://github.com/o/r/pull/12)'])
        self.assertEqual(self.remote_sha(EPIC), git(wt, 'rev-parse', EPIC))
        self.assertEqual(self.flow_json(flow)['steps']['1']['merged_sha'], git(wt, 'rev-parse', EPIC))
        three = steps.open_step(flow, '3')
        self.assertEqual(three['forked_from'], git(wt, 'rev-parse', EPIC))
        for name in ('a.txt', 'b.txt'):
            self.assertTrue((Path(three['worktree']) / name).is_file())
        again = self.ap('design', 'merge', '1', '--flow', flow)
        self.assertEqual((again['already'], again['state']), (True, 'done'))

    def test_a_conflict_blocks_the_story_until_it_is_published_again(self):
        flow, _ = self.start()
        self.story(flow, '1', {'shared.txt': 'one\n'})
        wt2, name2 = self.story(flow, '2', {'shared.txt': 'two\n'})
        steps.merge_step(flow, '1')
        wt = self.epic_wt(flow)
        head = git(wt, 'rev-parse', 'HEAD')
        out = steps.merge_step(flow, '2')
        self.assertEqual((out['merged'], out['state'], out['conflicts'], out['blocked']),
                         (False, 'blocked', ['shared.txt'], ['3']))
        self.assertEqual(git(wt, 'rev-parse', 'HEAD'), head)
        self.assertEqual(git(wt, 'status', '--porcelain'), '')
        self.assertFalse((Path(git(wt, 'rev-parse', '--absolute-git-dir')) / 'MERGE_HEAD').exists())
        info = self.flow_json(flow)
        self.assertEqual((info['steps']['2']['conflicts'], info['steps']['3']['state'],
                          info['steps']['3']['blocked_by']), (['shared.txt'], 'blocked', ['2']))
        with self.assertRaisesRegex(flows.FlowError, 'still has the commit that conflicted'):
            steps.merge_step(flow, '2')
        # the worker merges the epic into the story, resolves and publishes again
        subprocess.run(['git', 'merge', '-q', EPIC], cwd=wt2, capture_output=True)
        self.work(wt2, {'shared.txt': 'one and two\n'}, 'resolve the conflict')
        self.publish(name2, wt2)
        done = steps.merge_step(flow, '2')
        self.assertEqual((done['state'], done['unblocked'], done['ready']), ('done', ['3'], ['3']))
        self.assertEqual((wt / 'shared.txt').read_text(encoding='utf-8'), 'one and two\n')
        self.assertNotIn('conflicts', self.flow_json(flow)['steps']['2'])

    def test_readme_navigation_after_two_parallel_merges(self):
        flow, _ = self.start()
        for sid in ('1', '2'):
            wt = Path(steps.open_step(flow, sid)['worktree'])
            self.work(wt, {f'{sid}.txt': sid}, f'story {sid}')
            added = self.backlog_add(flow, wt, f'item-{sid}')
            self.assertTrue(added['readme'].startswith('skipped'))
            name = self.session(flow, sid, wt)
            flows.set_step(flow, sid, 'running', session=name)
            self.assertEqual(len(self.publish(name, wt)['backlog']['files']), 1)
        for sid in ('1', '2'):
            out = steps.merge_step(flow, sid)
            self.assertEqual(out['state'], 'done')
        wt = self.epic_wt(flow)
        readme = (wt / 'docs/backlog/README.md').read_text(encoding='utf-8')
        for key in ('item-1', 'item-2'):
            self.assertEqual(readme.count(f'-{key}.md)'), 1)
        self.assertEqual(git(wt, 'status', '--porcelain'), '')
        self.assertEqual(sorted(git(wt, 'show', '--name-only', '--format=', 'HEAD').split()),
                         ['docs/backlog/README.md', DESIGN])
        record = json.loads((self.state / 'flows' / flow / 'backlog.json').read_text())
        self.assertEqual({k: e['state'] for k, e in record['items'].items()},
                         {'item-1': 'merged', 'item-2': 'merged'})

    def test_a_merge_is_refused_without_a_finished_published_run(self):
        flow, _ = self.start()
        wt = Path(steps.open_step(flow, '1')['worktree'])
        self.work(wt, {'a.txt': 'a\n'})
        with self.assertRaisesRegex(flows.FlowError, 'story 1 is planning: design merge takes'):
            steps.merge_step(flow, '1')
        flows.set_step(flow, '1', 'running')
        with self.assertRaisesRegex(flows.FlowError, 'story 1 has no run session'):
            steps.merge_step(flow, '1')
        name = self.session(flow, '1', wt, status='running')
        with self.assertRaisesRegex(flows.FlowError, 'is running, not done'):
            steps.merge_step(flow, '1')
        self.set_status(name, 'done')
        with self.assertRaisesRegex(flows.FlowError, 'has no pull request yet: run publish'):
            steps.merge_step(flow, '1')
        code, out = self.ap('design', 'merge', '1', '--flow', flow, ok=False)
        self.assertEqual(code, 1)
        self.assertIn('has no pull request yet', out['error'])
        self.assertEqual(self.states(flow)['1'], 'running')
        self.assertEqual(self.merges(flow), [])

    def test_the_merge_takes_the_published_commit_when_the_story_head_moved(self):
        flow, _ = self.start()
        wt, _ = self.story(flow, '1', {'a.txt': 'a\n'})
        published = self.flow_json(flow)['steps']['1']['published_sha']
        late = self.work(wt, {'late.txt': 'not published\n'}, 'later work')
        out = steps.merge_step(flow, '1')
        self.assertEqual(out['published_sha'], published)
        epic = self.epic_wt(flow)
        self.assertTrue((epic / 'a.txt').is_file())
        self.assertFalse((epic / 'late.txt').exists())
        self.assertEqual(git(epic, 'rev-parse', 'HEAD~1^2'), published)
        self.assertNotEqual(subprocess.run(['git', 'merge-base', '--is-ancestor', late, EPIC],
                                           cwd=epic).returncode, 0)

    def test_a_retry_after_an_interruption_makes_one_merge_commit(self):
        flow, _ = self.start()
        self.story(flow, '1', {'a.txt': 'a\n'})
        self.story(flow, '2', {'b.txt': 'b\n'})
        epic = self.epic_wt(flow)
        # killed after the merge, after the table commit, after the push
        for sid, point in (('1', 'update_epic_files'), ('2', 'push_branch'), ('3', 'finish_merge')):
            with self.subTest(after=point):
                if sid == '3':
                    self.story(flow, '3', {'c.txt': 'c\n'})
                with unittest.mock.patch.object(steps, point, side_effect=Interrupted):
                    with self.assertRaises(Interrupted):
                        steps.merge_step(flow, sid)
                step = self.flow_json(flow)['steps'][sid]
                self.assertEqual((step['state'], step['merging_sha']),
                                 ('merging', step['published_sha']))
                self.assertFalse((self.state / 'flows' / flow / 'git.lock').exists())
                out = steps.merge_step(flow, sid)
                self.assertEqual((out['state'], out['retry'], out['merge_commit']),
                                 ('done', True, None))
                self.assertEqual(out['table_commit'] is None, point != 'update_epic_files')
                self.assertEqual(out['pushed'], point != 'finish_merge')
                self.assertEqual(len(self.merges(flow)), int(sid))
                self.assertEqual(self.remote_sha(EPIC), git(epic, 'rev-parse', EPIC))
                self.assertEqual(git(epic, 'status', '--porcelain'), '')
        self.assertEqual(self.states(flow), {'1': 'done', '2': 'done', '3': 'done'})


class FinalPullRequest(EpicRepo):

    def test_the_final_pr_is_a_draft_until_every_story_is_done(self):
        flow, _ = self.start()
        self.story(flow, '1', {'a.txt': 'a\n'})
        steps.merge_step(flow, '1')
        out = steps.publish_epic(flow)
        self.assertEqual((out['draft'], out['not_done'], out['base']), (True, ['2', '3'], self.branch))
        create = self.gh()[-1]
        self.assertEqual(create[:2], ['pr', 'create'])
        self.assertEqual((create[create.index('--base') + 1], create[create.index('--head') + 1],
                          create[create.index('--title') + 1]),
                         (self.branch, EPIC, 'Digest platform — design'))
        self.assertIn('--draft', create)
        self.assertIn('| 1 | Crawler catalog | done |', create[create.index('--body') + 1])
        self.assertEqual(self.flow_json(flow)['epic']['pr'], out['pr']['url'])
        self.set_done(flow, '2', '3')
        body = Path(self.tmp.name) / 'body.md'
        body.write_text('The whole epic.\n', encoding='utf-8')
        final = self.ap('design', 'publish', '--flow', flow, '--body-file', str(body))
        self.assertFalse(final['draft'])
        create = self.gh()[-1]
        self.assertNotIn('--draft', create)
        self.assertEqual(create[create.index('--body') + 1], 'The whole epic.\n')
        with unittest.mock.patch.dict(os.environ, {'FAKE_PR_BASE': self.branch}):
            again = steps.publish_epic(flow)
        self.assertEqual((again['pr']['created'], again['pr']['url']),
                         (False, 'https://github.com/o/r/pull/7'))

    def test_design_publish_writes_the_items_of_stories_that_did_not_merge(self):
        flow, _ = self.start()
        wt = Path(steps.open_step(flow, '1')['worktree'])
        item = self.backlog_add(flow, wt, 'lost-item')
        flows.set_step(flow, '1', 'failed', reason='the run failed')
        out = steps.publish_epic(flow)
        self.assertEqual(out['backlog']['items'], [
            {'finding_key': 'lost-item', 'file': item['file'], 'written': True, 'readme': 'added'}])
        epic = self.epic_wt(flow)
        self.assertEqual((epic / item['file']).read_text(encoding='utf-8'),
                         (wt / item['file']).read_text(encoding='utf-8'))
        self.assertIn(Path(item['file']).name, (epic / 'docs/backlog/README.md').read_text())
        self.assertEqual(git(epic, 'log', '-1', '--format=%s'),
                         'docs(backlog): add 1 item(s) of stories that did not merge')
        self.assertEqual(git(epic, 'status', '--porcelain'), '')
        self.assertEqual(self.remote_sha(EPIC), git(epic, 'rev-parse', EPIC))
        record = json.loads((self.state / 'flows' / flow / 'backlog.json').read_text())
        self.assertEqual(record['items']['lost-item']['state'], 'merged')
        # a second publish writes nothing again
        self.assertEqual(steps.publish_epic(flow)['backlog'], {'items': [], 'commit': None})

    def test_a_publish_retry_commits_the_items_a_failed_commit_left_behind(self):
        flow, _ = self.start()
        wt = Path(steps.open_step(flow, '1')['worktree'])
        item = self.backlog_add(flow, wt, 'lost-item')
        flows.set_step(flow, '1', 'failed', reason='the run failed')
        real = steps.git_ok

        def failing(folder, *args, **kwargs):
            if args and args[0] == 'commit':
                raise steps.FlowError('git commit failed: a hook refused it')
            return real(folder, *args, **kwargs)

        with unittest.mock.patch.object(steps, 'git_ok', side_effect=failing):
            with self.assertRaises(steps.FlowError):
                steps.publish_epic(flow)
        out = steps.publish_epic(flow)  # the record says `merged`, the file is still untracked
        epic = self.epic_wt(flow)
        self.assertIsNotNone(out['backlog']['commit'])
        self.assertEqual(git(epic, 'status', '--porcelain'), '')
        self.assertEqual(git(epic, 'ls-files', item['file']), item['file'])


if __name__ == '__main__':
    unittest.main()
