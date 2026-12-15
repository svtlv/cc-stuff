"""Autopilot 2: the integration branch epic/<slug>, story worktrees, merges and the final PR."""
import argparse
import io
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
from contextlib import redirect_stdout

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_autopilot import fake_ssh, python_tool  # noqa: E402
from test_autopilot_design import COMPLETE  # noqa: E402
from test_autopilot_flows import DESIGN, FlowRepo, git  # noqa: E402
from autopilot_driver import (  # noqa: E402
    account, backlog, changes, cleanup, cli, common, control, designstart, epicmerge, flowcmd,
    flowdone, flows, netwait, plancmd, publish, remotes, questions, runcmd, sessions, steps,
    worktree)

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
# gh: auth status, pr list and pr view (an open PR into FAKE_PR_BASE), pr create (a new URL
# each time) and pr ready. With FAKE_PR_STATE (a JSON file) the requests persist: pr create
# stores one, pr list and pr view read them and pr ready changes one. FAKE_GH_LOOKUP_FAILS
# makes pr list and pr view fail.
FAKE_PRS = '''\
import json, os, sys, time
from pathlib import Path
args = sys.argv[1:]
store = os.environ.get('FAKE_PR_STATE')
prs = json.loads(Path(store).read_text()) if store and Path(store).exists() else []


def save():
    if store:
        Path(store + '.tmp').write_text(json.dumps(prs))
        os.replace(store + '.tmp', store)


def opt(name):
    return args[args.index(name) + 1] if name in args else None


def open_of(head):
    return [p for p in prs if p['head'] == head and p['state'] == 'open']


def created(calls, url_of, head, base):
    if os.environ.get('FAKE_GH_CREATE_FAILS'):
        print('create refused')
        sys.exit(1)
    if os.environ.get('FAKE_PR_CREATE_DELAY'):  # a slow create: it runs on after a kill
        with open(os.environ['FAKE_CHILD_LOG'], 'a') as f:
            f.write(f'{os.getpid()}\\n')
        time.sleep(float(os.environ['FAKE_PR_CREATE_DELAY']))
        prs[:] = json.loads(Path(store).read_text()) if Path(store).exists() else []
    n = sum(1 for line in calls.read_text().splitlines() if '"create"' in line)
    url = url_of(10 + n)
    prs.append({'url': url, 'head': head, 'base': base, 'draft': '--draft' in args,
                'state': 'open'})
    save()
    print(url)
    sys.exit(0)


def lookup_fails():
    if os.environ.get('FAKE_GH_LOOKUP_FAILS'):
        print('HTTP 502: Bad Gateway', file=sys.stderr)
        sys.exit(1)
'''
GH = FAKE_PRS + '''
calls = Path(os.environ['FAKE_GH_CALLS'])
with open(calls, 'a') as f:
    f.write(json.dumps(args) + '\\n')
if args[:2] == ['auth', 'status']:
    sys.exit(1 if os.environ.get('FAKE_GH_LOGGED_OUT') else 0)
if args[:2] == ['pr', 'view'] and args[2].startswith('http'):  # the state of one request
    lookup_fails()
    for p in prs:
        if p['url'] == args[2]:
            print(json.dumps({'state': p['state'].upper(), 'headRefOid': p.get('oid')}))
            sys.exit(0)
    sys.exit(1)
if args[:2] in (['pr', 'list'], ['pr', 'view']):
    lookup_fails()
    head = opt('--head') if args[1] == 'list' else args[2]
    found = [{'url': p['url'], 'state': 'OPEN', 'baseRefName': p['base'], 'isDraft': p['draft'],
              'isCrossRepository': False} for p in open_of(head)]
    if os.environ.get('FAKE_PR_BASE'):
        found = [{'url': os.environ.get('FAKE_PR_URL', 'https://github.com/o/r/pull/7'),
                  'state': 'OPEN', 'baseRefName': os.environ['FAKE_PR_BASE'],
                  'isDraft': bool(os.environ.get('FAKE_PR_DRAFT')), 'isCrossRepository': False}]
    if args[1] == 'list':
        print(json.dumps(found))
        sys.exit(0)
    if found:
        print(json.dumps(found[-1]))
        sys.exit(0)
    print(f'no pull requests found for branch "{head}"', file=sys.stderr)
    sys.exit(1)
if args[:2] == ['pr', 'ready']:
    if os.environ.get('FAKE_GH_READY_FAILS'):
        print('not allowed')
        sys.exit(1)
    for p in prs:
        p['draft'] = p['draft'] and p['url'] != args[2]
    save()
    sys.exit(0)
if args[:2] == ['pr', 'create']:
    created(calls, lambda n: f'https://github.com/o/r/pull/{n}', opt('--head'), opt('--base'))
sys.exit(2)
'''
# glab with the same request state: auth status, mr list, mr create and mr update --ready
GLAB = FAKE_PRS + '''
calls = Path(os.environ['FAKE_GLAB_CALLS'])
with open(calls, 'a') as f:
    f.write(json.dumps(args) + '\\n')
if args[:2] == ['auth', 'status']:
    sys.exit(1 if os.environ.get('FAKE_GH_LOGGED_OUT') else 0)
if args[:2] == ['mr', 'list']:
    lookup_fails()
    print(json.dumps([{'web_url': p['url'], 'state': 'opened', 'target_branch': p['base'],
                       'draft': p['draft'], 'source_project_id': 1, 'target_project_id': 1}
                      for p in open_of(opt('--source-branch'))]))
    sys.exit(0)
if args[:2] == ['mr', 'create']:
    created(calls, lambda n: f'https://gitlab.com/o/r/-/merge_requests/{n}',
            opt('--source-branch'), opt('--target-branch'))
if args[:2] == ['mr', 'update'] and '--ready' in args:
    for p in prs:
        p['draft'] = p['draft'] and not p['url'].endswith('/' + args[2])
    save()
    sys.exit(0)
sys.exit(2)
'''
# a glab that stores its arguments, prints FAKE_GLAB_SAYS and ends with FAKE_GLAB_EXIT
GLAB_CREATE = '''\
import json, os, sys
from pathlib import Path
Path(os.environ['FAKE_GLAB_ARGS']).write_text(json.dumps(sys.argv[1:]), encoding='utf-8')
print(os.environ['FAKE_GLAB_SAYS'])
sys.exit(int(os.environ.get('FAKE_GLAB_EXIT', 0)))
'''


class Interrupted(Exception):
    """A design merge killed at one point."""


def request_tool(fakebin, name, source):
    """A fake gh or glab in fakebin; the environment that it needs beside PATH."""
    if os.name == 'nt':  # cmd.exe cuts %* at a newline of --body: run <name>.py without CMD
        (fakebin / f'{name}.py').write_text(source, encoding='utf-8')
        return {'PATHEXT': os.environ.get('PATHEXT', '') + os.pathsep + '.PY'}
    python_tool(fakebin / name, source)
    return {}


class EpicRepo(FlowRepo):
    """A committed repository with a bare remote behind a GitHub SSH URL and a fake gh."""

    def setUp(self):
        super().setUp()
        base = Path(self.tmp.name)
        self.remote = base / 'remote.git'
        git(base, 'init', '-q', '--bare', str(self.remote))
        git(self.repo, 'remote', 'add', 'origin', str(self.remote))
        # Seed the remote locally. Let Git write setup errors directly to the test log.
        subprocess.run(['git', 'push', '-q', 'origin', self.branch], cwd=self.repo, check=True)
        git(self.repo, 'remote', 'set-url', 'origin', 'git@github.com:o/r.git')
        fakebin = base / 'bin'
        fakebin.mkdir()
        self.calls = base / 'gh.jsonl'
        extra = {'PATH': f"{fakebin}{os.pathsep}{os.environ['PATH']}",
                 'FAKE_GH_CALLS': str(self.calls), **fake_ssh(fakebin, self.remote),
                 **request_tool(fakebin, 'gh', GH)}
        self.env.update(extra)
        patcher = unittest.mock.patch.dict(os.environ, extra)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.n = 0

    def untrack_config(self):
        """For a test that needs a runner config that Git does not track."""
        git(self.repo, 'rm', '-q', '.ralphex/config')
        git(self.repo, 'commit', '-q', '--amend', '--no-edit')  # the history keeps one commit
        git(self.repo, 'push', '-qf', 'origin', self.branch)

    def start(self, text=SMALL):
        self.write(DESIGN, text)
        flow = flows.start_flow('complex', 'build the digest platform', str(self.repo))['flow']
        self.approve(flow)
        return flow, designstart.start_epic(flow, self.repo / DESIGN)

    def gh(self):
        return [json.loads(line) for line in self.calls.read_text().splitlines()] \
            if self.calls.exists() else []

    def remote_sha(self, branch):
        out = git(self.repo, 'ls-remote', str(self.remote), f'refs/heads/{branch}')
        return out.split()[0] if out else None

    def reject_pushes(self):
        """The remote rejects each push until the returned hook file is deleted."""
        hook = self.remote / 'hooks' / 'pre-receive'
        hook.parent.mkdir(exist_ok=True)
        hook.write_bytes(b'#!/bin/sh\necho rejected by policy >&2\nexit 1\n')
        hook.chmod(0o755)
        return hook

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
        self.untrack_config()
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
        again = designstart.start_epic(flow, self.repo / DESIGN)
        self.assertIn('Digest rules', (wt / DESIGN).read_text(encoding='utf-8'))
        self.assertTrue(again['commit'])

    def test_an_edit_during_design_start_is_not_committed(self):
        self.write(DESIGN, SMALL)
        flow = flows.start_flow('complex', 'x', str(self.repo))['flow']
        self.approve(flow)
        real = designstart.publish_access

        def edit_then_check(*args):
            self.write(DESIGN, SMALL.replace('Digest setups', 'Not approved'))
            return real(*args)

        with unittest.mock.patch.object(designstart, 'publish_access', side_effect=edit_then_check):
            out = designstart.start_epic(flow, self.repo / DESIGN)
        text = (Path(out['worktree']) / DESIGN).read_text(encoding='utf-8')
        self.assertIn('Digest setups', text)
        self.assertNotIn('Not approved', text)

    def test_a_listed_file_with_the_committed_content_makes_no_commit(self):
        # Git on Windows can list a file as changed when only its line ends or times differ
        self.write('a.txt', 'a\n')
        self.write('b.txt', 'b\n')
        git(self.repo, 'add', '.')
        git(self.repo, 'commit', '-qm', 'files')
        before = git(self.repo, 'rev-parse', 'HEAD')
        with unittest.mock.patch.object(steps, 'porcelain_paths', return_value=['a.txt']):
            self.assertIsNone(steps.commit_paths(self.repo, ['a.txt'], 'nothing'))
        self.assertEqual(git(self.repo, 'rev-parse', 'HEAD'), before)
        self.write('b.txt', 'changed\n')
        with unittest.mock.patch.object(steps, 'porcelain_paths', return_value=['a.txt', 'b.txt']):
            made = steps.commit_paths(self.repo, ['a.txt', 'b.txt'], 'one change')
        self.assertEqual(git(self.repo, 'rev-parse', 'HEAD'), made)
        self.assertNotEqual(made, before)

    def test_a_stop_during_design_start_changes_no_more_of_git(self):
        self.write(DESIGN, SMALL)
        # (the step that the stop comes during, whether the local branch exists after it)
        for during, made in (('publish_access', False), ('check_epic_branch', False),
                             ('commit_files', True)):
            with self.subTest(during=during):
                flow = flows.start_flow('complex', 'x', str(self.repo))['flow']
                self.approve(flow)
                real, states = getattr(designstart, during), []

                def stop_then_go_on(*args):
                    result = real(*args)
                    states.append(flowcmd.stop_flow(flow)['state'])
                    return result

                with unittest.mock.patch.object(designstart, during, side_effect=stop_then_go_on):
                    with self.assertRaisesRegex(flows.FlowError, r'\(flow stop\)'):
                        designstart.start_epic(flow, self.repo / DESIGN)
                # a stop that comes while the command holds the Git lock is not complete yet
                self.assertEqual(states, ['stopped' if during == 'publish_access'
                                          else 'stopping'])
                self.assertEqual(flowcmd.settle_stop(flow) is None, during == 'publish_access')
                self.assertEqual(self.flow_json(flow)['state'], 'stopped')
                self.assertIsNone(self.remote_sha(EPIC))
                self.assertEqual(bool(git(self.repo, 'branch', '--list', EPIC)), made)

    def test_another_flow_does_not_share_an_epic_branch_with_the_same_slug(self):
        _, out = self.start()
        tip = self.remote_sha(EPIC)
        other = 'docs/designs/20261301-digest.md'
        self.write(other, SMALL.replace('Digest setups', 'Another epic'))
        flow = flows.start_flow('complex', 'x', str(self.repo))['flow']
        self.approve(flow, other)
        with self.assertRaisesRegex(flows.FlowError, f'{EPIC} exists already here'):
            designstart.start_epic(flow, self.repo / other)
        self.assertEqual(self.remote_sha(EPIC), tip)
        self.assertEqual(git(out['worktree'], 'rev-parse', 'HEAD'), tip)
        # the branch of the other epic may be only on the remote
        git(self.repo, 'worktree', 'remove', '--force', out['worktree'])
        git(self.repo, 'branch', '-q', '-D', EPIC)
        with self.assertRaisesRegex(flows.FlowError, f'{EPIC} exists already on origin'):
            designstart.start_epic(flow, self.repo / other)

    def test_an_old_flow_does_not_take_over_an_epic_branch_made_again(self):
        old, out = self.start()
        git(self.repo, 'worktree', 'remove', '--force', out['worktree'])
        git(self.repo, 'branch', '-q', '-D', EPIC)
        git(self.repo, 'push', '-q', 'origin', f':{EPIC}')
        other = 'docs/designs/20261301-digest.md'
        self.write(other, SMALL.replace('Digest setups', 'Another epic'))
        new = flows.start_flow('complex', 'y', str(self.repo))['flow']
        self.approve(new, other)
        designstart.start_epic(new, self.repo / other)
        tip = self.remote_sha(EPIC)
        with self.assertRaisesRegex(flows.FlowError, f'{EPIC} exists already here'):
            designstart.start_epic(old, self.repo / DESIGN)
        for call in (lambda: steps.publish_epic(old), lambda: steps.open_step(old, '1'),
                     lambda: epicmerge.merge_step(old, '1')):
            with self.assertRaisesRegex(flows.FlowError, 'is not the one that flow'):
                call()
        self.assertEqual(self.remote_sha(EPIC), tip)
        self.assertEqual(self.states(old)['1'], 'queued')

    def test_two_flows_that_start_at_once_do_not_share_an_epic_branch(self):
        other = 'docs/designs/20261301-digest.md'
        self.write(DESIGN, SMALL)
        self.write(other, SMALL.replace('Digest setups', 'Another epic'))
        first = flows.start_flow('complex', 'x', str(self.repo))['flow']
        second = flows.start_flow('complex', 'y', str(self.repo))['flow']
        self.approve(first)
        self.approve(second, other)
        real, errors = steps.add_worktree, []

        def start_second():
            try:
                designstart.start_epic(second, self.repo / other)
            except flows.FlowError as exc:
                errors.append(str(exc))

        thread = threading.Thread(target=start_second)

        def slow(*args):
            if thread.ident is None:  # the first flow passed its check, its branch is not there
                thread.start()
                thread.join(timeout=2)
            return real(*args)

        with unittest.mock.patch.object(steps, 'add_worktree', slow):
            out = designstart.start_epic(first, self.repo / DESIGN)
            thread.join(timeout=60)
        self.assertEqual(len(errors), 1)
        self.assertIn(f'{EPIC} exists already', errors[0])
        self.assertEqual(self.remote_sha(EPIC), git(out['worktree'], 'rev-parse', 'HEAD'))

    def test_design_start_checks_the_bytes_that_it_commits(self):
        self.write(DESIGN, SMALL.replace('**Depends on:** 1, 2', '**Depends on:** 9'))
        flow = flows.start_flow('complex', 'x', str(self.repo))['flow']
        self.approve(flow)
        real = designstart.check_design

        def edit_then_check(path, data):
            self.write(DESIGN, SMALL)  # valid now, but not the approved revision
            return real(path, data)

        with unittest.mock.patch.object(designstart, 'check_design', side_effect=edit_then_check):
            with self.assertRaisesRegex(flows.FlowError, 'the design is not ready'):
                designstart.start_epic(flow, self.repo / DESIGN)
        self.assertIsNone(self.remote_sha(EPIC))

    def test_a_retry_after_a_failed_push_keeps_its_own_epic_branch(self):
        self.write(DESIGN, SMALL)
        flow = flows.start_flow('complex', 'x', str(self.repo))['flow']
        self.approve(flow)
        with unittest.mock.patch.object(designstart, 'push_branch',
                                        side_effect=steps.FlowError('git push failed')):
            with self.assertRaisesRegex(flows.FlowError, 'git push failed'):
                designstart.start_epic(flow, self.repo / DESIGN)
        out = designstart.start_epic(flow, self.repo / DESIGN)  # it continues the stopped start
        self.assertEqual((out['reused'], out['pushed'], out['resumed']), (False, True, True))

    def test_a_failed_ownership_write_or_worktree_leaves_a_start_that_can_retry(self):
        self.write(DESIGN, SMALL)
        flow = flows.start_flow('complex', 'x', str(self.repo))['flow']
        self.approve(flow)
        real = steps.git_ok

        def no_config(cwd, *argv, **kwargs):
            if argv[0] == 'config':
                raise flows.FlowError('git config failed')
            return real(cwd, *argv, **kwargs)

        for name, fake in (('git_ok', no_config), ('add_worktree', Interrupted)):
            with self.subTest(failing=name):
                with unittest.mock.patch.object(steps, name, side_effect=fake):
                    with self.assertRaises((flows.FlowError, Interrupted)):
                        designstart.start_epic(flow, self.repo / DESIGN)
                self.assertIsNone(steps.branch_owner(str(self.repo), EPIC))
                self.assertNotEqual(subprocess.run(['git', 'rev-parse', '--verify', '-q', EPIC],
                                                   cwd=self.repo).returncode, 0)
        self.assertEqual(designstart.start_epic(flow, self.repo / DESIGN)['epic'], EPIC)
        self.assertEqual(steps.branch_owner(str(self.repo), EPIC), flow)

    def test_a_worktree_whose_folder_was_deleted_is_made_again(self):
        flow, out = self.start()
        wt = Path(out['worktree'])
        subprocess.run(['rm', '-rf', str(wt)], check=True)
        again = designstart.start_epic(flow, self.repo / DESIGN)
        self.assertFalse(again['reused'])
        self.assertTrue((Path(again['worktree']) / DESIGN).is_file())

    def test_design_start_is_refused_without_a_remote_or_a_signed_in_gh(self):
        self.write(DESIGN, SMALL)
        flow = flows.start_flow('complex', 'x', str(self.repo))['flow']
        self.approve(flow)
        git(self.repo, 'remote', 'rename', 'origin', 'upstream')
        git(self.repo, 'remote', 'remove', 'upstream')
        with self.assertRaisesRegex(flows.FlowError, 'has no git remote'):
            designstart.start_epic(flow, self.repo / DESIGN)
        git(self.repo, 'remote', 'add', 'origin', 'https://github.com/o/r.git')
        with unittest.mock.patch.dict(os.environ, {'FAKE_GH_LOGGED_OUT': '1'}):
            with self.assertRaisesRegex(flows.FlowError,
                                        'gh is not logged in to github.com: run "gh auth login"'):
                designstart.start_epic(flow, self.repo / DESIGN)
        with unittest.mock.patch.object(steps.shutil, 'which', return_value=None):
            with self.assertRaisesRegex(flows.FlowError, 'gh is not installed'):
                designstart.start_epic(flow, self.repo / DESIGN)
        git(self.repo, 'remote', 'set-url', 'origin', 'https://example.com/o/r.git')
        with self.assertRaisesRegex(flows.FlowError, 'no pull request support'):
            designstart.start_epic(flow, self.repo / DESIGN)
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
            designstart.start_epic(simple, self.repo / DESIGN)
        flow = flows.start_flow('complex', 'x', str(self.repo))['flow']
        with self.assertRaisesRegex(flows.FlowError, 'not ready: .*depends on 9'):
            designstart.start_epic(flow, self.repo / DESIGN)
        with self.assertRaisesRegex(flows.FlowError, 'inside the repository'):
            designstart.start_epic(flow, Path(self.tmp.name) / 'none.md')


class DesignStartMoves(EpicRepo):
    """What the flow changed in the source checkout goes to the epic branch."""

    def flow(self, **files):
        """A flow, then the design and the files that it writes in the source checkout."""
        flow = flows.start_flow('complex', 'x', str(self.repo))['flow']
        self.write(DESIGN, SMALL)
        for name, text in files.items():
            self.write(name, text)
        self.approve(flow)
        return flow

    def commit(self, name, text):
        self.write(name, text)
        git(self.repo, 'add', '--', name)
        git(self.repo, 'commit', '-qm', f'add {name}')

    def status(self, folder=None):
        return git(folder or self.repo, 'status', '--porcelain',
                   '--untracked-files=all').splitlines()

    def committed(self):
        return git(self.repo, 'show', '--name-status', '--format=', EPIC).splitlines()

    def add_item(self, flow, key):
        return backlog.add_item(self.repo, {
            'title': f'Item {key}', 'worth': 'yes', 'priority': 'P2', 'finding_key': key,
            'evidence': 'Evidence.', 'criteria': ['Done'], 'added': '2026-12-01',
            'name': f'20261201-{key}.md'}, flow=flow)

    def test_the_source_checkout_is_clean_and_pulls_the_final_merge(self):
        self.commit('old.txt', 'old\n')
        git(self.repo, 'push', '-q', 'origin', self.branch)
        flow = self.flow(**{'notes/plan.md': 'notes\n', 'README.md': 'readme, new\n'})
        (self.repo / 'old.txt').unlink()
        self.add_item(flow, 'one')
        with unittest.mock.patch.object(backlog, 'waits_for_worktree', return_value=False):
            self.add_item(flow, 'two')  # written into this checkout at the design stage
        out = designstart.start_epic(flow, self.repo / DESIGN)
        wt = Path(out['worktree'])
        files = ['docs/backlog/20261201-two.md', 'docs/backlog/README.md', DESIGN,
                 'notes/plan.md']
        self.assertEqual(out['moved'], sorted(files + ['README.md']))
        self.assertEqual((out['removed'], out['kept'], out['stayed']), (['old.txt'], [], []))
        self.assertEqual(self.committed(), [
            'M\tREADME.md', 'A\tdocs/backlog/20261201-one.md', 'A\tdocs/backlog/20261201-two.md',
            'A\tdocs/backlog/README.md', f'A\t{DESIGN}', 'A\tnotes/plan.md', 'D\told.txt'])
        nav = (wt / 'docs/backlog/README.md').read_text(encoding='utf-8')
        self.assertIn('(20261201-one.md)', nav)
        self.assertIn('(20261201-two.md)', nav)
        self.assertEqual({e['state'] for e in backlog.load_record(flow)['items'].values()},
                         {'merged'})
        self.assertEqual(backlog.land_items(flow, wt), [])  # design publish adds none again
        self.assertEqual(self.status(), [])
        self.assertEqual(self.status(wt), [])
        self.assertFalse((self.repo / 'docs').exists())
        [line] = common.read_jsonl(self.state / 'flows' / flow / 'decisions.jsonl')
        self.assertEqual({k: line[k] for k in designstart.LISTS},
                         {k: out[k] for k in designstart.LISTS})
        git(self.repo, 'push', '-q', 'origin', f'{EPIC}:{self.branch}')  # the final merge
        git(self.repo, 'pull', '-q', '--ff-only', 'origin', self.branch)
        self.assertEqual(self.status(), [])
        self.assertTrue((self.repo / DESIGN).is_file())

    def test_a_file_with_changes_from_before_the_flow_is_copied_and_kept(self):
        self.write('README.md', 'my edit\n')
        self.write('wip.txt', 'my own work\n')
        flow = flows.start_flow('complex', 'x', str(self.repo))['flow']
        self.write('README.md', 'my edit\nand the flow edit\n')
        self.write(DESIGN, SMALL)
        self.approve(flow)
        out = designstart.start_epic(flow, self.repo / DESIGN)
        self.assertEqual((out['moved'], out['kept']), ([DESIGN], ['README.md']))
        self.assertEqual((Path(out['worktree']) / 'README.md').read_text(encoding='utf-8'),
                         'my edit\nand the flow edit\n')
        self.assertEqual(self.status(), ['M README.md', '?? wip.txt'])  # git() strips the output
        self.assertFalse((Path(out['worktree']) / 'wip.txt').exists())

    def test_an_epic_revised_in_its_worktree_starts_with_a_clean_source(self):
        flow = self.flow()
        wt = Path(designstart.start_epic(flow, self.repo / DESIGN)['worktree'])
        revised = (wt / DESIGN).read_text(encoding='utf-8').replace('Digest setups',
                                                                    'Digest rules')
        (wt / DESIGN).write_text(revised, encoding='utf-8')
        review = questions.design_review(flow, flows.require_flow(flow), wt / DESIGN, None)
        self.assertEqual(review['path'], DESIGN)
        flows.accept_design(flow, review, 'user')
        again = designstart.start_epic(flow, wt / DESIGN)
        self.assertTrue(again['commit'])
        self.assertIn('Digest rules', git(wt, 'show', f'{EPIC}:{DESIGN}'))
        self.assertEqual((self.status(), self.status(wt)), ([], []))

    def test_a_committed_revision_with_no_approval_is_not_replaced(self):
        flow = self.flow()
        wt = Path(designstart.start_epic(flow, self.repo / DESIGN)['worktree'])
        text = (wt / DESIGN).read_text(encoding='utf-8')
        (wt / DESIGN).write_text(text.replace('| queued |', '| done |'), encoding='utf-8')
        git(wt, 'commit', '-qam', 'the table only')
        designstart.start_epic(flow, wt / DESIGN)  # the table is output: no new approval
        (wt / DESIGN).write_text(text.replace('Digest setups', 'Digest rules'), encoding='utf-8')
        git(wt, 'commit', '-qam', 'a revision')
        with self.assertRaisesRegex(flows.FlowError, 'changed after its approval'):
            designstart.start_epic(flow, wt / DESIGN)
        self.assertIn('Digest rules', git(wt, 'show', f'{EPIC}:{DESIGN}'))

    def test_a_flow_without_a_baseline_moves_only_the_design(self):
        flow = self.flow(**{'notes.md': 'notes\n'})
        self.edit_flow_json(flow, baseline=None)
        out = designstart.start_epic(flow, self.repo / DESIGN)
        self.assertEqual(self.committed(), [f'A\t{DESIGN}'])
        self.assertEqual([out[k] for k in designstart.LISTS], [[], [], [], []])
        self.assertEqual(self.status(), [f'?? {DESIGN}', '?? notes.md'])

    def test_a_second_start_after_the_source_file_and_its_folder_are_gone(self):
        flow = self.flow()
        accepted = (self.repo / DESIGN).read_bytes()  # Windows writes it with CRLF
        designstart.start_epic(flow, self.repo / DESIGN)
        self.assertFalse((self.repo / 'docs').exists())
        self.assertEqual((self.state / 'flows' / flow / designstart.ACCEPTED).read_bytes(),
                         accepted)
        again = self.ap('design', 'start', DESIGN, '--flow', flow)  # a relative path
        self.assertEqual((again['commit'], again['pushed'], again['moved']), (None, False, []))
        self.assertFalse((self.repo / 'docs').exists())

    def test_a_second_start_takes_the_saved_design_when_the_file_is_back_at_head(self):
        self.commit(DESIGN, 'the old draft\n')
        flow = self.flow()
        out = designstart.start_epic(flow, self.repo / DESIGN)
        self.assertEqual((self.repo / DESIGN).read_text(encoding='utf-8'), 'the old draft\n')
        again = designstart.start_epic(flow, self.repo / DESIGN)
        self.assertIsNone(again['commit'])
        self.assertIn('Digest setups', (Path(out['worktree']) / DESIGN).read_text(
            encoding='utf-8'))

    def test_a_user_edit_after_the_first_start_stays(self):
        flow = self.flow()
        out = designstart.start_epic(flow, self.repo / DESIGN)
        tip = self.remote_sha(EPIC)
        self.write('README.md', 'edited later\n')
        self.write('later.md', 'later\n')
        again = designstart.start_epic(flow, self.repo / DESIGN)
        self.assertEqual((again['commit'], again['pushed']), (None, False))
        self.assertEqual(self.remote_sha(EPIC), tip)
        self.assertEqual(self.status(), ['M README.md', '?? later.md'])
        self.assertFalse((Path(out['worktree']) / 'later.md').exists())

    def test_a_new_config_and_the_runner_progress_stay(self):
        self.untrack_config()
        flow = self.flow(**{'.ralphex/config': 'executor = claude\n',
                            '.ralphex/scripts/review.sh': 'exit 0\n',
                            '.ralphex/progress/progress-x.txt': 'log\n'})
        out = designstart.start_epic(flow, self.repo / DESIGN)
        configs = ['.ralphex/config', '.ralphex/scripts/review.sh']
        self.assertEqual((out['stayed'], out['configs']), (configs, configs))
        self.assertEqual(self.committed(), [f'A\t{DESIGN}'])
        self.assertEqual(self.status(), [
            '?? .ralphex/config', '?? .ralphex/progress/progress-x.txt',
            '?? .ralphex/scripts/review.sh'])
        story = Path(steps.open_step(flow, '1')['worktree'])
        self.assertTrue((story / '.ralphex/config').is_file())
        self.assertTrue((story / '.ralphex/scripts/review.sh').is_file())
        self.assertFalse((story / '.ralphex/progress').exists())

    def test_a_different_base_keeps_the_committed_navigation_of_the_epic(self):
        nav = 'docs/backlog/README.md'
        base = self.branch
        self.commit(nav, '# Backlog\n\n## Worth doing\n\n- [Epic line](a.md) (P2).\n')
        git(self.repo, 'switch', '-q', '-c', 'side', 'HEAD~1')
        self.commit(nav, '# Backlog\n\n## Worth doing\n\n- [Side line](b.md) (P2).\n')
        flow = flows.start_flow('complex', 'x', str(self.repo), base_branch=base)['flow']
        self.write(DESIGN, SMALL)
        self.write(nav, '# Backlog\n\nchanged by the flow\n')
        self.add_item(flow, 'one')
        self.approve(flow)
        out = designstart.start_epic(flow, self.repo / DESIGN)
        self.assertEqual((out['stayed'], out['moved']), ([nav], [DESIGN]))
        text = (Path(out['worktree']) / nav).read_text(encoding='utf-8')
        self.assertIn('- [Epic line](a.md)', text)
        self.assertIn('(20261201-one.md)', text)
        self.assertNotIn('changed by the flow', text)
        self.assertEqual(self.status(), [f'M {nav}'])


    def test_a_source_file_that_changes_after_its_copy_stays(self):
        flow = self.flow(**{'notes.md': 'notes\n'})
        real = designstart.commit_files

        def edit_after(wt, files, message):
            made = real(wt, files, message)
            self.write('notes.md', 'edited meanwhile\n')
            return made

        with unittest.mock.patch.object(designstart, 'commit_files', edit_after):
            out = designstart.start_epic(flow, self.repo / DESIGN)
        self.assertEqual((out['moved'], out['kept']), ([DESIGN], ['notes.md']))
        self.assertEqual((self.repo / 'notes.md').read_text(encoding='utf-8'),
                         'edited meanwhile\n')

    def test_an_unapproved_design_edit_after_the_first_start_is_refused(self):
        flow = self.flow()
        designstart.start_epic(flow, self.repo / DESIGN)
        self.write(DESIGN, SMALL.replace('Digest setups', 'Digest rules'))
        with self.assertRaisesRegex(flows.FlowError, 'changed after its approval'):
            designstart.start_epic(flow, self.repo / DESIGN)

    def test_a_file_that_equals_the_epic_version_does_not_stay(self):
        nav = 'docs/backlog/README.md'
        base = self.branch
        epic_text = '# Backlog\n\n- [Epic line](a.md) (P2).\n'
        self.commit(nav, epic_text)
        git(self.repo, 'switch', '-q', '-c', 'side', 'HEAD~1')
        self.commit(nav, '# Backlog\n\n- [Side line](b.md) (P2).\n')
        flow = flows.start_flow('complex', 'x', str(self.repo), base_branch=base)['flow']
        self.write(DESIGN, SMALL)
        self.write(nav, epic_text)
        self.approve(flow)
        self.assertEqual(designstart.start_epic(flow, self.repo / DESIGN)['stayed'], [])

    def test_design_publish_keeps_a_pending_item_whose_name_holds_another_item(self):
        flow = self.flow()
        item = self.add_item(flow, 'one')
        self.assertTrue(item['pending'])
        folder = Path(self.tmp.name) / 'epic-folder'
        other = folder / item['file']
        other.parent.mkdir(parents=True)
        other.write_text('---\nfinding_key: two\n---\n', encoding='utf-8')
        self.assertEqual(backlog.land_items(flow, folder), [])
        self.assertEqual(backlog.load_record(flow)['items']['one']['state'], 'pending')
        self.assertIn('finding_key: two', other.read_text(encoding='utf-8'))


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

    def test_a_story_branch_of_another_epic_is_refused(self):
        flow, _ = self.start()
        branch = 'feature/digest-1-crawler-catalog'
        git(self.repo, 'branch', branch)  # left behind: no owner mark
        before = git(self.repo, 'worktree', 'list')
        for owner in (None, 'another-flow'):
            if owner:
                git(self.repo, 'config', steps.owner_key(branch), owner)
            with self.assertRaisesRegex(
                    flows.FlowError, f'the branch {branch} exists already .*git branch -m '
                                     f'{branch} .*git branch -D {branch}'):
                steps.open_step(flow, '1')
            self.assertEqual(steps.branch_owner(self.repo, branch), owner)
            self.assertEqual(git(self.repo, 'worktree', 'list'), before)
            self.assertEqual(self.states(flow)['1'], 'queued')
            self.assertNotIn('branch', self.flow_json(flow)['steps']['1'])
        self.assertFalse((self.state / 'flows' / flow / 'ops/design-worktree-1.json').exists())
        # a worktree of that branch does not make it the branch of this flow
        other = Path(self.tmp.name) / 'left-behind'
        git(self.repo, 'worktree', 'add', '-q', str(other), branch)
        with self.assertRaisesRegex(flows.FlowError, 'first remove its worktree .*left-behind'):
            steps.open_step(flow, '1')
        self.assertEqual(self.states(flow)['1'], 'queued')

    def test_the_recorded_branch_of_a_story_is_reused_without_an_owner_mark(self):
        flow, _ = self.start()
        one = steps.open_step(flow, '1')
        self.assertEqual(steps.branch_owner(self.repo, one['branch']), flow)
        git(self.repo, 'config', '--unset', steps.owner_key(one['branch']))  # an older flow
        self.assertTrue(steps.open_step(flow, '1')['reused'])
        git(self.repo, 'config', steps.owner_key(one['branch']), 'another-flow')  # made again
        with self.assertRaisesRegex(flows.FlowError, 'this flow did not make it'):
            steps.open_step(flow, '1')
        self.assertEqual(self.states(flow)['1'], 'queued')

    def test_a_failed_create_of_the_branch_leaves_no_owner_mark(self):
        flow, _ = self.start()
        with unittest.mock.patch.object(steps, 'add_worktree',
                                        side_effect=flows.FlowError('git worktree add failed')):
            with self.assertRaises(flows.FlowError):
                steps.open_step(flow, '1')
        self.assertIsNone(steps.branch_owner(self.repo, 'feature/digest-1-crawler-catalog'))

    def test_a_stop_while_design_worktree_waits_for_the_git_lock_makes_no_branch(self):
        flow, _ = self.start()
        before = git(self.repo, 'branch', '--list')
        real = steps.git_lock

        def stop_then_lock(name):
            flowcmd.stop_flow(name)
            return real(name)

        with unittest.mock.patch.object(steps, 'git_lock', side_effect=stop_then_lock):
            with self.assertRaisesRegex(flows.FlowError, r'is stopped \(flow stop\)'):
                steps.open_step(flow, '1')
        self.assertEqual(git(self.repo, 'branch', '--list'), before)
        self.assertEqual(self.states(flow)['1'], 'queued')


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
        with unittest.mock.patch.object(sessions, 'require_tools'), \
                unittest.mock.patch.object(sessions, 'start_session', side_effect=lambda *a, **kw: {
                    'session': kw['sid'], 'flow': flow, 'state_dir': 'x'}) as start, \
                redirect_stdout(io.StringIO()) as out:
            runcmd.cmd_run(self.run_args(flow))
        args, kwargs = start.call_args
        self.assertEqual(args[:2], ('run', 'docs/plans/20261201-catalog.md'))
        self.assertEqual(args[5], {'step': '1', 'design': DESIGN, 'op_id': unittest.mock.ANY})
        self.assertFalse(kwargs['report'])
        self.assertEqual(json.loads(out.getvalue())['step'], '1')
        step = self.flow_json(flow)['steps']['1']
        self.assertEqual((step['state'], step['session'], step['plan']),
                         ('running', kwargs['sid'], 'docs/plans/20261201-catalog.md'))
        with unittest.mock.patch.object(sessions, 'require_tools'), \
                redirect_stdout(io.StringIO()) as out, self.assertRaises(SystemExit):
            runcmd.cmd_run(self.run_args(flow, new_worktree=True))
        self.assertIn('runs in its own worktree', out.getvalue())
        os.chdir(self.repo)
        self.write('docs/plans/20261201-catalog.md', PLAN)
        with unittest.mock.patch.object(sessions, 'require_tools'), \
                redirect_stdout(io.StringIO()) as out, self.assertRaises(SystemExit):
            runcmd.cmd_run(self.run_args(flow))
        self.assertIn('run story 1 from its worktree', out.getvalue())

    def test_start_run_prints_nothing_and_gives_the_result_of_run_step(self):
        flow, _ = self.start()
        wt = Path(steps.open_step(flow, '1')['worktree'])
        (wt / 'docs/plans').mkdir(parents=True)
        (wt / 'docs/plans/20261201-catalog.md').write_text(PLAN, encoding='utf-8')
        self.in_folder(wt)
        launched = {}

        def start_session(*args, **kwargs):  # registers the session as launch_reserved does
            sdir = self.state / 'sessions' / kwargs['sid']
            common.write_json(sdir / 'session.json', {
                'flow': flow, 'kind': 'run', 'argv': ['ralphex'], 'op_id': args[5]['op_id']})
            common.write_json(sdir / 'state.json', {'status': 'running', 'pid': os.getpid()})
            launched[kwargs['sid']] = args
            return {'session': kwargs['sid'], 'flow': flow, 'state_dir': str(sdir)}

        with unittest.mock.patch.object(sessions, 'require_tools'), \
                unittest.mock.patch.object(sessions, 'start_session', start_session), \
                redirect_stdout(io.StringIO()) as out:
            result = runcmd.start_run(flow, '1', 'docs/plans/20261201-catalog.md')
            again = runcmd.start_run(flow, 'Story 1', 'docs/plans/20261201-catalog.md')
        self.assertEqual(out.getvalue(), '')
        self.assertEqual((result['step'], again['step']), ('1', '1'))
        self.assertEqual(list(launched), [result['session']])  # the journal: no second runner
        self.assertEqual(again['session'], result['session'])
        self.assertTrue(again['resumed'])
        args = launched[result['session']]
        self.assertEqual((args[0], args[1], args[3]), ('run', 'docs/plans/20261201-catalog.md', 5))
        step = self.flow_json(flow)['steps']['1']
        self.assertEqual((step['state'], step['session']), ('running', result['session']))

    def test_start_run_finishes_an_open_journal_after_the_run_archived_its_plan(self):
        flow, _ = self.start()
        wt = Path(steps.open_step(flow, '1')['worktree'])
        (wt / 'docs/plans').mkdir(parents=True)
        plan = wt / 'docs/plans/20261201-catalog.md'
        plan.write_text(PLAN, encoding='utf-8')
        self.in_folder(wt)
        launched = []

        def start_session(*args, **kwargs):
            sdir = self.state / 'sessions' / kwargs['sid']
            common.write_json(sdir / 'session.json', {
                'flow': flow, 'kind': 'run', 'argv': ['ralphex'], 'op_id': args[5]['op_id']})
            common.write_json(sdir / 'state.json', {'status': 'running', 'pid': os.getpid()})
            launched.append(kwargs['sid'])
            return {'session': kwargs['sid'], 'flow': flow, 'state_dir': str(sdir)}

        with unittest.mock.patch.object(sessions, 'require_tools'), \
                unittest.mock.patch.object(sessions, 'start_session', start_session), \
                redirect_stdout(io.StringIO()):
            with unittest.mock.patch.object(runcmd, 'set_step', side_effect=KeyboardInterrupt), \
                    self.assertRaises(KeyboardInterrupt):  # a kill before mark-running
                runcmd.start_run(flow, '1', 'docs/plans/20261201-catalog.md')
            plan.unlink()  # the run finished and archived its plan
            result = runcmd.start_run(flow, '1', 'docs/plans/20261201-catalog.md')
            with self.assertRaises(SystemExit):  # no journal and no plan: still refused
                runcmd.start_run(flow, '1', 'docs/plans/20261201-catalog.md')
        self.assertEqual(launched, [result['session']])
        step = self.flow_json(flow)['steps']['1']
        self.assertEqual((step['state'], step['session']), ('running', result['session']))

    def test_a_recovered_mark_keeps_the_session_that_a_resume_recorded_while_planning(self):
        flow, _ = self.start()
        wt = Path(steps.open_step(flow, '1')['worktree'])
        (wt / 'docs/plans').mkdir(parents=True)
        (wt / 'docs/plans/20261201-catalog.md').write_text(PLAN, encoding='utf-8')
        self.in_folder(wt)
        launched = []

        def start_session(*args, **kwargs):
            sdir = self.state / 'sessions' / kwargs['sid']
            common.write_json(sdir / 'session.json', {
                'flow': flow, 'kind': 'run', 'argv': ['ralphex'], 'op_id': args[5]['op_id']})
            common.write_json(sdir / 'state.json', {'status': 'running', 'pid': os.getpid()})
            launched.append(kwargs['sid'])
            return {'session': kwargs['sid'], 'flow': flow, 'state_dir': str(sdir)}

        with unittest.mock.patch.object(sessions, 'require_tools'), \
                unittest.mock.patch.object(sessions, 'start_session', start_session), \
                redirect_stdout(io.StringIO()):
            with unittest.mock.patch.object(runcmd, 'set_step', side_effect=KeyboardInterrupt), \
                    self.assertRaises(KeyboardInterrupt):  # a kill before mark-running
                runcmd.start_run(flow, '1', 'docs/plans/20261201-catalog.md')
            # AP resume of the run: the story is still `planning` and points to the new session
            flows.set_step(flow, '1', 'planning', session='run-new')
            chain = {launched[0]: {}, 'run-new': {'restore_from': launched[0]}}
            with unittest.mock.patch.object(runcmd.guard, 'session_metas', return_value=chain):
                runcmd.start_run(flow, '1', 'docs/plans/20261201-catalog.md')
        step = self.flow_json(flow)['steps']['1']
        self.assertEqual((step['state'], step['session']), ('running', 'run-new'))

    def test_a_story_that_a_resume_moved_to_a_newer_session_counts_as_marked_running(self):
        flow, _ = self.start()
        steps.open_step(flow, '1')
        flows.set_step(flow, '1', 'running', plan='docs/plans/x.md', session='run-new')
        chain = {'run-old': {}, 'run-new': {'restore_from': 'run-old'}, 'run-other': {}}
        with unittest.mock.patch.object(runcmd.guard, 'session_metas', return_value=chain):
            self.assertEqual(runcmd.story_running(flow, '1', 'run-old'), {'state': 'running'})
            self.assertIsNone(runcmd.story_running(flow, '1', 'run-other'))

    def test_run_step_finishes_an_open_journal_after_the_run_archived_its_plan(self):
        flow, _ = self.start()
        wt = Path(steps.open_step(flow, '1')['worktree'])
        (wt / 'docs/plans').mkdir(parents=True)
        plan = wt / 'docs/plans/20261201-catalog.md'
        plan.write_text(PLAN, encoding='utf-8')
        self.in_folder(wt)

        def start_session(*args, **kwargs):
            sdir = self.state / 'sessions' / kwargs['sid']
            common.write_json(sdir / 'session.json', {
                'flow': flow, 'kind': 'run', 'argv': ['ralphex'], 'op_id': args[5]['op_id']})
            common.write_json(sdir / 'state.json', {'status': 'running', 'pid': os.getpid()})
            return {'session': kwargs['sid'], 'flow': flow, 'state_dir': str(sdir)}

        cli = argparse.Namespace(
            flow=flow, step='1', plan='docs/plans/20261201-catalog.md', force=False,
            max_restarts=5, cli_args=[], branch=None, new_worktree=False, worktree_path=None)
        with unittest.mock.patch.object(sessions, 'require_tools'), \
                unittest.mock.patch.object(sessions, 'start_session', start_session), \
                redirect_stdout(io.StringIO()):
            with unittest.mock.patch.object(runcmd, 'set_step', side_effect=KeyboardInterrupt), \
                    self.assertRaises(KeyboardInterrupt):  # a kill before mark-running
                runcmd.cmd_run(cli)
            plan.unlink()  # the run finished and archived its plan
            runcmd.cmd_run(cli)  # the CLI finishes the journal, as start_run does
        step = self.flow_json(flow)['steps']['1']
        self.assertEqual(step['state'], 'running')

    def test_a_run_of_another_flow_is_never_adopted_by_its_operation_id(self):
        run = self.state / 'sessions' / 'run-of-a'
        common.write_json(run / 'session.json', {
            'flow': 'flow-a', 'kind': 'run', 'argv': ['ralphex'], 'op_id': 'op-1'})
        common.write_json(run / 'state.json', {'status': 'running', 'pid': os.getpid()})
        self.assertIsNone(runcmd.op_session('op-1', True, flow='flow-b'))
        self.assertEqual(runcmd.op_session('op-1', True, flow='flow-a')['session'], 'run-of-a')

    def test_the_session_of_mark_running_is_chosen_inside_the_flow_lock(self):
        flow, _ = self.start()
        steps.open_step(flow, '1')
        chain = {'run-old': {}, 'run-new': {'restore_from': 'run-old'}}
        with unittest.mock.patch.object(runcmd.guard, 'session_metas', return_value=chain):
            pick = runcmd.resumed_run('run-old')
            self.assertEqual(pick({'session': 'run-new'}), 'run-new')  # the newest value wins
            self.assertEqual(pick({'session': 'run-other'}), 'run-old')
            self.assertEqual(pick({}), 'run-old')
            flows.set_step(flow, '1', 'planning', session='run-old')
            flows.set_step(flow, '1', 'running', session=pick)
        self.assertEqual(self.flow_json(flow)['steps']['1']['session'], 'run-old')

    def test_start_run_refuses_with_the_error_of_run_step(self):
        flow, _ = self.start()
        self.in_folder(self.repo)  # not the worktree of the story
        self.write('docs/plans/20261201-catalog.md', PLAN)
        with unittest.mock.patch.object(sessions, 'require_tools'), \
                unittest.mock.patch.object(sessions, 'start_session') as start, \
                redirect_stdout(io.StringIO()) as out, self.assertRaises(SystemExit):
            runcmd.start_run(flow, '1', 'docs/plans/20261201-catalog.md')
        start.assert_not_called()
        self.assertEqual(json.loads(out.getvalue())['error'],
                         f'story 1 has no worktree yet: run design worktree 1 --flow {flow}')

    def test_start_plan_prints_nothing_and_starts_the_plan_of_the_story(self):
        flow, _ = self.start()
        wt = Path(steps.open_step(flow, '1')['worktree'])
        self.in_folder(wt)
        with unittest.mock.patch.object(sessions, 'start_session', return_value={
                'session': 'S1', 'flow': flow}) as start, \
                redirect_stdout(io.StringIO()) as out:
            sid = plancmd.start_plan(flow, '1', ['--wait=1m'])
        self.assertEqual((sid, out.getvalue()), ('S1', ''))
        args, kwargs = start.call_args
        self.assertEqual((args[0], args[2], args[3], args[4]), ('plan', ['--wait=1m'], 2, flow))
        self.assertEqual((kwargs['extra']['step'], kwargs['extra']['design']), ('1', DESIGN))
        self.assertTrue(args[1].startswith('Story 1 — Crawler catalog'), args[1])
        self.assertTrue(kwargs['prompt'].startswith(args[1] + ' Autopilot context: '))
        self.assertFalse(kwargs['report'])
        # `plan --flow --step` gives the same start and prints its result
        with unittest.mock.patch.object(sessions, 'start_session', return_value={
                'session': 'S2', 'flow': flow}) as again:
            plancmd.cmd_plan(argparse.Namespace(
                desc=None, flow=flow, step='1', cli_args=['--wait=1m'], max_restarts=2,
                no_context=False))
        self.assertEqual(again.call_args[0], args)
        self.assertEqual(dict(again.call_args[1], report=False), kwargs)
        self.assertTrue(again.call_args[1]['report'])  # start_session prints the result
        # a change that the story applied: only the text of the runner has it
        changes._append(flow, 'c1', '1', 'story', 'applied', text='Add a column')
        with unittest.mock.patch.object(sessions, 'start_session', return_value={
                'session': 'S3', 'flow': flow}) as third:
            plancmd.start_plan(flow, '1', ['--wait=1m'])
        self.assertEqual(third.call_args[0], args)
        self.assertEqual(third.call_args[1], dict(kwargs, prompt=kwargs['prompt'].replace(
            args[1], f'{args[1]} Changes asked by the user: (c1) Add a column', 1)))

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
        with unittest.mock.patch.object(sessions, 'start_session', side_effect=lambda *a, **kw: {
                'session': kw['sid'], 'flow': flow}) as start, \
                redirect_stdout(io.StringIO()) as out:
            control.cmd_resume(argparse.Namespace(session=name))
        args, kwargs = start.call_args
        self.assertEqual(args[4], flow)
        self.assertEqual(args[5], {'step': '1', 'design': DESIGN, 'context': {'files': []},
                                   'restore_from': name, 'account': account.current()})
        self.assertEqual(Path(os.getcwd()).resolve(), wt.resolve())
        result = json.loads(out.getvalue())
        self.assertEqual((result['step'], result['session']), ('1', kwargs['sid']))
        self.assertEqual(self.flow_json(flow)['steps']['1']['session'], kwargs['sid'])
        self.assertEqual(control.resume_extra({'kind': 'run', 'repo': 'r', 'flow': 'f'}), {})


class RunStepGuards(FlowRepo):
    """Each guard of `run --step` refuses before the driver starts, records or makes anything."""

    FILE = 'docs/plans/20261201-catalog.md'

    def setUp(self):
        super().setUp()
        self.write(self.FILE, PLAN)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.repo)

    def flow(self, **changes):
        """A flow whose story 1 passes each guard in this folder, with changes to its record."""
        flow = self.design_flow(SMALL)
        stories = self.flow_json(flow)['steps']
        stories['1'].update({'state': 'planning', 'worktree': str(self.repo), **changes})
        self.edit_flow_json(flow, steps=stories)
        return flow

    def run_args(self, *argv, runner=()):
        args = cli.build_parser().parse_args(['run', '--plan', self.FILE, *argv])
        args.cli_args = list(runner)
        return args

    def everything(self):
        """The flows, sessions and journals, and the worktrees and branches of the repository."""
        files = {path: path.read_bytes() for name in ('flows', 'sessions', 'ops')
                 for path in (self.state / name).rglob('*') if path.is_file()}
        return files, git(self.repo, 'worktree', 'list'), git(self.repo, 'branch', '--list')

    def refused(self, *argv, runner=()):
        """The error of the command that argv refuses."""
        args, before = self.run_args(*argv, runner=runner), self.everything()
        with unittest.mock.patch.object(sessions, 'start_session') as start, \
                redirect_stdout(io.StringIO()) as out, self.assertRaises(SystemExit) as end:
            args.fn(args)
        start.assert_not_called()
        self.assertEqual(end.exception.code, 1)
        self.assertEqual(self.everything(), before)
        return json.loads(out.getvalue())['error']

    def accepted(self, *argv):
        """The story that the guards give to the launch."""
        args = self.run_args(*argv)
        with unittest.mock.patch.object(runcmd, 'run_story', return_value={}) as launch, \
                unittest.mock.patch.object(sessions, 'start_session') as start, \
                redirect_stdout(io.StringIO()):
            args.fn(args)
        start.assert_not_called()  # the launch of a plain run
        launch.assert_called_once()
        return launch.call_args[0][3]

    def test_a_story_in_its_worktree_passes(self):
        for state in ('planning', 'running'):
            for name in ('1', 'Story 1'):
                with self.subTest(state=state, step=name):
                    self.assertEqual(
                        self.accepted('--flow', self.flow(state=state), '--step', name),
                        {'step': '1', 'design': DESIGN, 'worktree': str(self.repo)})

    def test_a_story_needs_a_flow(self):
        error = '--step needs --flow: the story belongs to the design of a flow'
        self.assertEqual(self.refused('--step', '1'), error)
        self.assertEqual(self.refused('--step', '1', '--new-worktree'), error)

    def test_a_flow_with_no_record_is_refused_and_gets_no_folder(self):
        flow = 'flow-20261201-100000-abcd'
        for extra in ([], ['--new-worktree']):
            with self.subTest(extra=extra):
                self.assertEqual(self.refused('--flow', flow, '--step', '1', *extra),
                                 f'flow {flow} has no flow.json: start it with flow start')
                self.assertFalse((self.state / 'flows' / flow).exists())

    def test_a_story_that_the_flow_lacks_is_refused(self):
        simple = flows.start_flow('simple', 'x', str(self.repo))['flow']
        for flow, step in ((self.flow(), '9'), (simple, '1'), (simple, '')):
            with self.subTest(flow=flow, step=step):
                self.assertEqual(self.refused('--flow', flow, '--step', step),
                                 f'flow {flow} has no story {step}')

    def test_a_story_with_no_worktree_is_refused(self):
        flow = self.flow(worktree=None)
        self.assertEqual(
            self.refused('--flow', flow, '--step', '1'),
            f'story 1 has no worktree yet: run design worktree 1 --flow {flow}')

    def test_a_story_runs_only_in_its_own_worktree(self):
        trees = [Path(self.tmp.name) / name for name in ('story-1', 'story-2')]
        for tree in trees:
            git(self.repo, 'worktree', 'add', '-q', '-b', tree.name, str(tree))
            (tree / self.FILE).parent.mkdir(parents=True)
            (tree / self.FILE).write_text(PLAN, encoding='utf-8')
        flow = self.flow(worktree=str(trees[0]))
        for folder in (self.repo, trees[1]):  # the main checkout, the worktree of another story
            os.chdir(folder)
            for extra in ([], ['--new-worktree']):
                with self.subTest(folder=folder.name, extra=extra):
                    self.assertEqual(self.refused('--flow', flow, '--step', '1', *extra),
                                     f'run story 1 from its worktree: {trees[0]}')
        os.chdir(trees[0])
        self.assertEqual(self.accepted('--flow', flow, '--step', '1')['worktree'], str(trees[0]))

    def test_a_story_in_another_state_is_refused(self):
        others = [state for state in flows.STEP_STATES if state not in ('planning', 'running')]
        self.assertEqual(len(others), 5)
        for state in (*others, None):  # an old record has no state: the story is queued
            with self.subTest(state=state):
                self.assertEqual(
                    self.refused('--flow', self.flow(state=state), '--step', '1'),
                    f'story 1 is {state or "queued"}: a run starts from planning (design '
                    'worktree) or continues a running story')

    def test_a_story_gets_no_second_worktree(self):
        flow = self.flow()
        path = str(Path(self.tmp.name) / 'second')
        for extra, runner in ((['--new-worktree'], []), (['--worktree-path', path], []),
                              ([], ['--worktree'])):
            with self.subTest(extra=extra, runner=runner):
                self.assertEqual(
                    self.refused('--flow', flow, '--step', '1', *extra, runner=runner),
                    f'story 1 runs in its own worktree ({self.repo}): drop --new-worktree, '
                    '--worktree-path and the runner flag --worktree')
        self.assertFalse(os.path.exists(path))


class PublishStory(EpicRepo):

    def setUp(self):
        super().setUp()
        self.env['AUTOPILOT_LOCK_STALE'] = '1'  # a rerun takes the dead run's lock after 1 s, not 60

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
        view = [c for c in self.gh() if c[:2] == ['pr', 'list']][-1]
        for call in (view, create):  # the pushed remote, not the default repository of gh
            self.assertEqual(call[call.index('--repo') + 1], 'https://github.com/o/r')
        step = self.flow_json(flow)['steps']['1']
        self.assertEqual((step['pr'], step['published_sha'], step['session']),
                         (out['pr']['url'], out['published_sha'], name))

    STORY_PLAN = 'docs/plans/20261201-story.md'
    PLAN_DONE = '# Plan\n\n### Task 1: First\n\n- [x] code\n'
    FINAL_LOG = ('--- claude review 1: critical/major ---\n'
                 '[26-12-06 12:36:02] all phases completed successfully\n')

    def stopped_story(self, flow, finished):
        """A story whose run stopped with every box ticked and committed; finished: the
        reviews ended too (the runner printed its final line)."""
        wt = Path(steps.open_step(flow, '1')['worktree'])
        self.work(wt, {'a.txt': 'a\n'}, 'story 1')
        self.work(wt, {self.STORY_PLAN: self.PLAN_DONE}, 'plan')
        name = self.session(flow, '1', wt, status='stopped')
        (self.state / 'sessions' / name / 'output.log').write_text(
            self.FINAL_LOG if finished else '', encoding='utf-8')
        flows.set_step(flow, '1', 'running', session=name)
        return wt, name

    def test_a_stopped_story_run_that_finished_gets_a_ready_request(self):
        flow, _ = self.start()
        wt, name = self.stopped_story(flow, finished=True)
        out = self.publish(name, wt)
        self.assertEqual(out['draft_reasons'], [])
        self.assertFalse(out['pr']['draft'])
        self.assertNotIn('--draft', self.gh()[-1])
        self.assertEqual(self.flow_json(flow)['steps']['1']['published_status'], 'stopped')

    def test_a_reused_draft_of_a_finished_stopped_story_is_marked_ready(self):
        flow, _ = self.start()
        wt, name = self.stopped_story(flow, finished=True)
        out = self.publish(name, wt, env={**self.env, 'FAKE_PR_BASE': EPIC, 'FAKE_PR_DRAFT': '1'})
        self.assertEqual((out['pr']['created'], out['pr']['draft'], out['draft_reasons']),
                         (False, False, []))
        self.assertEqual(self.gh()[-1][:2], ['pr', 'ready'])

    def test_a_reused_draft_that_stays_a_draft_keeps_its_body_and_names_the_reason(self):
        flow, _ = self.start()
        wt, name = self.stopped_story(flow, finished=False)
        out = self.publish(name, wt, env={**self.env, 'FAKE_PR_BASE': EPIC, 'FAKE_PR_DRAFT': '1'})
        self.assertEqual((out['pr']['created'], out['pr']['draft']), (False, True))
        self.assertEqual(out['draft_reasons'], ['the reviews did not finish (no phase was seen)'])
        self.assertFalse([c for c in self.gh() if c[:2] in (['pr', 'ready'], ['pr', 'edit'],
                                                             ['pr', 'create'])])

    def test_a_retry_of_a_publish_killed_after_the_create_marks_its_draft_ready(self):
        self.retry_marks_the_draft_ready('publish.pull-request.done')

    def test_a_retry_of_a_publish_with_a_stored_draft_marks_it_ready(self):
        self.retry_marks_the_draft_ready('publish.record.before')

    def retry_marks_the_draft_ready(self, point):
        flow, _ = self.start()
        wt, name = self.stopped_story(flow, finished=False)
        env = {**self.env, 'FAKE_PR_STATE': str(self.state / 'prs.json')}  # requests persist
        code, _ = self.publish(name, wt, ok=False,
                               env={**env, 'AUTOPILOT_CRASH_AT': point})
        self.assertEqual(code, 137)
        self.assertIn('--draft', self.gh()[-1])
        folder = self.state / 'sessions' / name
        (folder / 'output.log').write_text(self.FINAL_LOG, encoding='utf-8')
        state = json.loads((folder / 'state.json').read_text(encoding='utf-8'))
        (folder / 'state.json').write_text(json.dumps(dict(state, ended=1)),
                                           encoding='utf-8')
        out = self.publish(name, wt, env=env)
        self.assertEqual((out['pr']['created'], out['pr']['draft'], out['draft_reasons']),
                         (True, False, []))
        self.assertEqual(self.gh()[-1][:2], ['pr', 'ready'])

    def test_a_retry_does_not_record_a_stored_request_that_was_closed(self):
        self.retry_drops_the_closed_request('publish.record.before')

    def test_a_retry_after_the_record_drops_the_closed_request_from_the_flow(self):
        self.retry_drops_the_closed_request('publish.end')

    def retry_drops_the_closed_request(self, point):
        flow, _ = self.start()
        wt, name = self.stopped_story(flow, finished=True)
        code, _ = self.publish(name, wt, ok=False,
                               env={**self.env, 'AUTOPILOT_CRASH_AT': point})
        self.assertEqual(code, 137)
        out = self.publish(name, wt)  # the lookup finds no open request now
        self.assertIsNone(out['pr'])
        self.assertIn('is not open any more', out['skipped'])
        self.assertNotIn('pr', self.flow_json(flow)['steps']['1'])
        again = self.publish(name, wt)
        self.assertEqual(self.gh()[-1][:2], ['pr', 'create'])
        self.assertEqual(self.flow_json(flow)['steps']['1']['pr'], again['pr']['url'])

    def test_a_retry_checks_the_base_of_a_stored_draft_before_it_marks_it_ready(self):
        flow, _ = self.start()
        wt, name = self.stopped_story(flow, finished=False)
        self.publish(name, wt, ok=False,
                     env={**self.env, 'AUTOPILOT_CRASH_AT': 'publish.record.before'})
        folder = self.state / 'sessions' / name
        (folder / 'output.log').write_text(self.FINAL_LOG, encoding='utf-8')
        state = json.loads((folder / 'state.json').read_text(encoding='utf-8'))
        (folder / 'state.json').write_text(json.dumps(dict(state, ended=1)), encoding='utf-8')
        code, out = self.publish(name, wt, ok=False, env={
            **self.env, 'FAKE_PR_BASE': 'main', 'FAKE_PR_DRAFT': '1'})
        self.assertNotEqual(code, 0)
        self.assertIn(f'goes into main, not into {EPIC}', str(out))
        self.assertFalse([c for c in self.gh() if c[:2] == ['pr', 'ready']])

    def test_a_retry_after_the_record_records_a_replaced_request(self):
        flow, _ = self.start()
        wt, name = self.stopped_story(flow, finished=True)
        self.publish(name, wt, ok=False, env={**self.env, 'AUTOPILOT_CRASH_AT': 'publish.end'})
        first = self.flow_json(flow)['steps']['1']['pr']
        other = 'https://github.com/o/r/pull/99'
        out = self.publish(name, wt, env={**self.env, 'FAKE_PR_BASE': EPIC, 'FAKE_PR_URL': other})
        self.assertNotEqual(first, other)
        self.assertEqual((out['pr']['url'], out['pr']['created']), (other, False))
        self.assertEqual(self.flow_json(flow)['steps']['1']['pr'], other)

    def test_a_retry_after_the_record_drops_a_request_with_another_base(self):
        flow, _ = self.start()
        wt, name = self.stopped_story(flow, finished=True)
        self.publish(name, wt, ok=False, env={**self.env, 'AUTOPILOT_CRASH_AT': 'publish.end'})
        self.assertIn('pr', self.flow_json(flow)['steps']['1'])
        code, _ = self.publish(name, wt, ok=False, env={**self.env, 'FAKE_PR_BASE': 'main'})
        self.assertNotEqual(code, 0)
        self.assertNotIn('pr', self.flow_json(flow)['steps']['1'])
        self.publish(name, wt, env={**self.env, 'FAKE_PR_BASE': EPIC})  # the base is back
        self.assertIn('pr', self.flow_json(flow)['steps']['1'])

    def test_a_finished_run_records_itself_after_a_stopped_publish_of_another_run(self):
        flow, _ = self.start()
        wt, name = self.stopped_story(flow, finished=False)
        code, _ = self.publish(name, wt, ok=False,
                               env={**self.env, 'AUTOPILOT_CRASH_AT': 'publish.end'})
        self.assertEqual(code, 137)
        done = self.session(flow, '1', wt, status='done')
        out = self.publish(done, wt, env={**self.env, 'FAKE_PR_BASE': EPIC, 'FAKE_PR_DRAFT': '1'})
        self.assertFalse(out['pr']['draft'])
        step = self.flow_json(flow)['steps']['1']
        self.assertEqual((step['published_session'], step['published_status'], step['pr']),
                         (done, 'done', out['pr']['url']))

    def test_a_later_push_by_another_client_is_not_recorded_as_published(self):
        flow, _ = self.start()
        wt, name = self.story(flow, '1', {'a.txt': 'a\n'}, publish=False)
        head = git(wt, 'rev-parse', 'HEAD')
        branch = 'feature/digest-1-crawler-catalog'
        # the remote branch advances before the push returns
        hook = self.remote / 'hooks' / 'post-receive'
        hook.parent.mkdir(exist_ok=True)
        hook.write_bytes(('#!/bin/sh\n'
                        'export GIT_AUTHOR_NAME=o GIT_AUTHOR_EMAIL=o@example.com\n'
                        'export GIT_COMMITTER_NAME=o GIT_COMMITTER_EMAIL=o@example.com\n'
                        f'ref=refs/heads/{branch}\n'
                        'new=$(git commit-tree -p $ref -m other "$ref^{tree}")\n'
                        'git update-ref $ref $new\n').encode())
        hook.chmod(0o755)
        out = self.publish(name, wt)
        self.assertNotEqual(self.remote_sha(branch), head)  # the other push is there
        self.assertEqual((out['published_sha'], self.flow_json(flow)['steps']['1']['published_sha']),
                         (head, head))

    def test_a_failed_republish_leaves_no_older_commit_to_merge(self):
        flow, _ = self.start()
        wt, name = self.story(flow, '1', {'a.txt': 'a\n'})
        first = self.flow_json(flow)['steps']['1']['published_sha']
        late = self.work(wt, {'late.txt': 'late\n'}, 'late')
        args = argparse.Namespace(session=name, step=None, base=None, mode=None, title=None,
                                  body_file=str(Path(self.tmp.name) / 'missing.md'), draft=False)
        # a body file that cannot be read stops the publish before the push
        with self.assertRaises(SystemExit), redirect_stdout(io.StringIO()):
            publish.publish_run(args)
        step = self.flow_json(flow)['steps']['1']
        self.assertEqual((step['published_sha'], bool(step.get('pr'))), (first, True))
        self.assertEqual(self.remote_sha(step['branch']), first)
        # a publish that stops just after the push leaves no request, so design merge refuses
        args.body_file = None
        real = common.run_quiet

        def stop_after_push(argv, **kwargs):
            if argv[:2] == ['git', 'branch']:
                raise Interrupted
            return real(argv, **kwargs)

        with unittest.mock.patch.object(common, 'run_quiet', side_effect=stop_after_push), \
                self.assertRaises(Interrupted), redirect_stdout(io.StringIO()):
            publish.publish_run(args)
        self.assertEqual(self.remote_sha(step['branch']), late)
        self.assertIsNone(self.flow_json(flow)['steps']['1'].get('pr'))
        with self.assertRaises(flows.FlowError):
            epicmerge.merge_step(flow, '1')
        with unittest.mock.patch.object(publish, 'create_pr', side_effect=Interrupted), \
                self.assertRaises(Interrupted), redirect_stdout(io.StringIO()):
            publish.publish_run(args)
        step = self.flow_json(flow)['steps']['1']
        self.assertEqual((step['published_sha'], step.get('pr')), (late, None))
        with self.assertRaises(flows.FlowError):
            epicmerge.merge_step(flow, '1')

    def test_a_rejected_push_ends_the_publish_and_a_rerun_pushes_once(self):
        flow, _ = self.start()
        wt, name = self.story(flow, '1', {'a.txt': 'a\n'}, publish=False)
        branch = 'feature/digest-1-crawler-catalog'
        hook = self.reject_pushes()
        ops = self.state / 'flows' / flow / 'ops'
        out = self.publish(name, wt)
        self.assertTrue(out['skipped'].startswith('git push failed (never forced): '), out)
        self.assertFalse(out.get('pushed'))
        self.assertIsNone(self.remote_sha(branch))
        self.assertIsNone(self.flow_json(flow)['steps']['1'].get('pr'))
        self.assertFalse((ops / 'publish-1.json').exists())  # the journal ended with the result
        hook.unlink()
        again = self.publish(name, wt)
        self.assertTrue(again['pushed'])
        self.assertEqual(self.remote_sha(branch), git(wt, 'rev-parse', 'HEAD'))
        self.assertEqual(self.flow_json(flow)['steps']['1']['pr'], again['pr']['url'])
        self.assertFalse((ops / 'publish-1.json').exists())

    def test_a_remote_that_cannot_be_read_stops_the_publish_before_any_push(self):
        flow, _ = self.start()
        wt, name = self.story(flow, '1', {'a.txt': 'a\n'}, publish=False)
        branch = 'feature/digest-1-crawler-catalog'
        args = argparse.Namespace(session=name, step=None, base=None, mode=None, title=None,
                                  body_file=None, draft=False)
        real = publish.remote_sha

        def branch_unknown(folder, remote, ref):  # the base is there, the branch is unclear
            return None if ref == branch else real(folder, remote, ref)

        out = io.StringIO()
        with unittest.mock.patch.object(publish, 'remote_sha', side_effect=branch_unknown), \
                self.assertRaises(SystemExit), redirect_stdout(out):
            publish.publish_run(args)
        self.assertIn('cannot read the branches of origin',
                      json.loads(out.getvalue().strip().splitlines()[-1])['error'])
        self.assertIsNone(self.remote_sha(branch))  # never pushed blindly
        self.assertTrue((self.state / 'flows' / flow / 'ops' / 'publish-1.json').exists())
        again = self.publish(name, wt)  # the same command, with the remote readable again
        self.assertTrue(again['pushed'])
        self.assertEqual(self.remote_sha(branch), git(wt, 'rev-parse', 'HEAD'))

    def test_an_orphan_of_a_stopped_publish_is_an_error_not_a_traceback(self):
        flow, _ = self.start()
        wt, name = self.story(flow, '1', {'a.txt': 'a\n'}, publish=False)
        args = argparse.Namespace(session=name, step=None, base=None, mode=None, title=None,
                                  body_file=None, draft=False)
        orphan = publish.journal.OrphanRunning(
            'pr-create (pid 1) of a stopped publish still runs: wait until it ends, then run '
            'the same command again')
        out = io.StringIO()
        with unittest.mock.patch.object(publish, 'push_run', side_effect=orphan), \
                self.assertRaises(SystemExit) as caught, redirect_stdout(out):
            publish.publish_run(args)
        self.assertEqual(caught.exception.code, 1)
        self.assertEqual(json.loads(out.getvalue().strip().splitlines()[-1]),
                         {'error': str(orphan)})

    def test_a_failed_backlog_commit_is_logged_once_by_a_rerun(self):
        sdir = Path(self.tmp.name) / 'session'
        done = {'files': ['docs/backlog/a.md'], 'commit': None, 'message': 'm',
                'error': 'nothing added'}
        for _ in range(2):  # the rerun after a kill finds the line of its op_id
            publish.log_backlog(sdir, 'op-1', done, 'feature/x')
        publish.log_backlog(sdir, 'op-2', done, 'feature/x')  # another publish logs its own
        lines = common.read_jsonl(sdir / 'decisions.jsonl')
        self.assertEqual([(d['op_id'], d['backlog'], d['text']) for d in lines], [
            ('op-1', None, 'did not commit 1 backlog file(s): nothing added'),
            ('op-2', None, 'did not commit 1 backlog file(s): nothing added')])

    def test_publish_pushes_the_recorded_commit_when_the_branch_advances(self):
        flow, _ = self.start()
        wt, name = self.story(flow, '1', {'a.txt': 'a\n'}, publish=False)
        head = git(wt, 'rev-parse', 'HEAD')
        branch = 'feature/digest-1-crawler-catalog'
        real = common.run_quiet

        def commit_then_push(argv, **kwargs):
            if argv[:2] == ['git', 'push']:
                self.work(wt, {'late.txt': 'late\n'}, 'late')
            return real(argv, **kwargs)

        args = argparse.Namespace(session=name, step=None, base=None, mode=None, title=None,
                                  body_file=None, draft=False)
        with unittest.mock.patch.object(common, 'run_quiet', side_effect=commit_then_push), \
                redirect_stdout(io.StringIO()):
            publish.publish_run(args)
        self.assertNotEqual(git(wt, 'rev-parse', 'HEAD'), head)
        self.assertEqual((self.remote_sha(branch),
                          self.flow_json(flow)['steps']['1']['published_sha']), (head, head))
        self.assertEqual(git(wt, 'rev-parse', '--abbrev-ref', f'{branch}@{{upstream}}'),
                         f'origin/{branch}')

    def during_the_pr_call(self, name, wt, other):
        """Publish in this process; start other() while it waits for gh. Did other() wait?"""
        real = common.run_quiet
        threads, waited = [], []

        def slow_gh(argv, **kwargs):
            if argv[:3] == ['gh', 'pr', 'list'] and not threads:
                threads.append(threading.Thread(target=other))
                threads[0].start()
                threads[0].join(timeout=3)
                waited.append(threads[0].is_alive())
            return real(argv, **kwargs)

        args = argparse.Namespace(session=name, step=None, base=None, mode=None, title=None,
                                  body_file=None, draft=False)
        with unittest.mock.patch.object(common, 'run_quiet', side_effect=slow_gh), \
                redirect_stdout(io.StringIO()):
            publish.publish_run(args)
        threads[0].join(timeout=60)
        return waited == [True]

    def test_a_second_publish_waits_so_the_newest_commit_stays_recorded(self):
        flow, _ = self.start()
        wt, name = self.story(flow, '1', {'a.txt': 'a\n'}, publish=False)
        newest = []

        def commit_and_publish():
            newest.append(self.work(wt, {'late.txt': 'late\n'}, 'late'))
            self.publish(name, wt)

        self.assertTrue(self.during_the_pr_call(name, wt, commit_and_publish))
        self.assertEqual(self.flow_json(flow)['steps']['1']['published_sha'], newest[0])

    def test_a_merge_waits_for_the_publish_and_a_done_story_publishes_no_more(self):
        flow, _ = self.start()
        wt, name = self.story(flow, '1', {'a.txt': 'a\n'})
        head = self.work(wt, {'more.txt': 'm\n'})
        merged = []
        self.assertTrue(self.during_the_pr_call(
            name, wt, lambda: merged.append(epicmerge.merge_step(flow, '1'))))
        self.assertEqual(merged[0]['published_sha'], head)
        self.assertFalse(wt.exists())  # the clean-up of the merge removed it
        code, out = self.publish(name, self.repo, ok=False)
        self.assertEqual(code, 1)
        self.assertIn('story 1 is done (merged)', out['error'])
        self.assertEqual(self.flow_json(flow)['steps']['1']['published_sha'], head)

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

    def test_a_failed_lookup_stops_the_final_pull_request(self):
        flow, _ = self.start()
        with unittest.mock.patch.dict(os.environ, {'FAKE_GH_LOOKUP_FAILS': '1'}):
            with self.assertRaisesRegex(flows.FlowError, 'cannot look up the open pull request'):
                steps.publish_epic(flow)
        self.assertFalse(any(c[:2] == ['pr', 'create'] for c in self.gh()))
        self.assertIsNone(self.flow_json(flow)['epic'].get('pr'))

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


    def test_a_publish_without_its_own_pr_cannot_be_merged(self):
        flow, _ = self.start()
        wt, name = self.story(flow, '1', {'a.txt': 'a\n'})
        for n, extra in enumerate(({'FAKE_PR_BASE': self.branch},  # retargeted by hand
                                   {'FAKE_GH_CREATE_FAILS': '1'})):
            with self.subTest(extra=extra):
                self.publish(name, wt, env=dict(self.env, FAKE_PR_BASE=EPIC))
                self.assertIn('pr', self.flow_json(flow)['steps']['1'])
                sha = self.work(wt, {f'more{n}.txt': 'm\n'})
                self.publish(name, wt, ok=False, env=dict(self.env, **extra))
                step = self.flow_json(flow)['steps']['1']
                self.assertEqual((step.get('pr'), step['published_sha']), (None, sha))
                with self.assertRaisesRegex(flows.FlowError, 'has no pull request yet'):
                    epicmerge.merge_step(flow, '1')

    def no_gh(self):
        """The environment of a driver that finds no gh."""
        return dict(self.env, PATH=autopilot_fence.path_without('gh', self.env['PATH']))

    def driver_steps_on(self):
        Path(self.env['AUTOPILOT_CONFIG']).write_text('driver_steps = on\n', encoding='utf-8')

    def test_a_publish_with_no_gh_merges_only_when_the_driver_runs_the_steps(self):
        # the old worker path first: the key on is the default since Story 14
        Path(self.env['AUTOPILOT_CONFIG']).write_text('driver_steps = off\n', encoding='utf-8')
        flow, _ = self.start()
        wt, name = self.story(flow, '1', {'a.txt': 'a\n'}, publish=False)
        out = self.publish(name, wt, env=self.no_gh())
        self.assertEqual((out['pushed'], out['pr']), (True, None))
        self.assertIn('install and log in to gh', out['skipped'])
        step = self.flow_json(flow)['steps']['1']
        self.assertEqual((step.get('pr'), step['pr_skipped'], step['published_session'],
                          step['published_status'], step['published_sha']),
                         (None, publish.NO_TOOL, name, 'done', git(wt, 'rev-parse', 'HEAD')))
        with self.assertRaisesRegex(flows.FlowError, 'has no pull request yet'):  # the key is off
            epicmerge.merge_step(flow, '1')
        self.driver_steps_on()
        self.assertEqual(epicmerge.merge_step(flow, '1')['state'], 'done')
        self.assertEqual(self.merges(flow), ['Merge story 1: Crawler catalog'])

    def test_a_later_publish_ends_the_merge_with_no_request(self):
        flow, _ = self.start()
        wt, name = self.story(flow, '1', {'a.txt': 'a\n'}, publish=False)
        self.driver_steps_on()
        for n, extra in enumerate(({'FAKE_PR_BASE': self.branch},  # it stops after the push
                                   {'FAKE_GH_CREATE_FAILS': '1'})):  # gh refuses the request
            with self.subTest(extra=extra):
                self.publish(name, wt, env=self.no_gh())
                self.assertIn('pr_skipped', self.flow_json(flow)['steps']['1'])
                sha = self.work(wt, {f'more{n}.txt': 'm\n'})
                self.publish(name, wt, ok=False, env=dict(self.env, **extra))
                step = self.flow_json(flow)['steps']['1']
                self.assertEqual((step.get('pr'), step.get('pr_skipped'), step['published_sha']),
                                 (None, None, sha))
                with self.assertRaisesRegex(flows.FlowError, 'has no pull request yet'):
                    epicmerge.merge_step(flow, '1')
        self.publish(name, wt, env=self.no_gh())
        self.publish(name, wt)  # gh is there now
        step = self.flow_json(flow)['steps']['1']
        self.assertEqual((bool(step.get('pr')), step.get('pr_skipped')), (True, None))


class Merge(EpicRepo):

    def test_merge_order_the_table_commit_and_a_dependent_story_from_the_merged_head(self):
        flow, _ = self.start()
        self.story(flow, '1', {'a.txt': 'a\n'})
        self.story(flow, '2', {'b.txt': 'b\n'})
        two = epicmerge.merge_step(flow, '2')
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
        one = epicmerge.merge_step(flow, '1')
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

    def test_a_merge_keeps_an_epic_revision_that_has_no_commit(self):
        flow, _ = self.start()
        self.story(flow, '1', {'a.txt': 'a\n'})
        wt = self.epic_wt(flow)
        head = git(wt, 'rev-parse', 'HEAD')
        revised = (wt / DESIGN).read_text(encoding='utf-8').replace('Digest setups',
                                                                    'Digest rules')
        (wt / DESIGN).write_text(revised, encoding='utf-8')
        with self.assertRaisesRegex(flows.FlowError, 'has changes with no commit'):
            epicmerge.merge_step(flow, '1')
        self.assertEqual((wt / DESIGN).read_text(encoding='utf-8'), revised)
        self.assertEqual(git(wt, 'rev-parse', 'HEAD'), head)
        self.assertEqual(self.flow_json(flow)['steps']['1']['state'], 'running')
        git(wt, 'checkout', '-q', '--', DESIGN)
        self.assertEqual(epicmerge.merge_step(flow, '1')['state'], 'done')

    def test_a_conflict_blocks_the_story_until_it_is_published_again(self):
        flow, _ = self.start()
        self.story(flow, '1', {'shared.txt': 'one\n'})
        wt2, name2 = self.story(flow, '2', {'shared.txt': 'two\n'})
        epicmerge.merge_step(flow, '1')
        wt = self.epic_wt(flow)
        head = git(wt, 'rev-parse', 'HEAD')
        out = epicmerge.merge_step(flow, '2')
        self.assertEqual((out['merged'], out['state'], out['conflicts'], out['blocked']),
                         (False, 'blocked', ['shared.txt'], ['3']))
        self.assertEqual(git(wt, 'rev-parse', 'HEAD'), head)
        self.assertEqual(git(wt, 'status', '--porcelain'), '')
        self.assertFalse((Path(git(wt, 'rev-parse', '--absolute-git-dir')) / 'MERGE_HEAD').exists())
        info = self.flow_json(flow)
        self.assertEqual((info['steps']['2']['conflicts'], info['steps']['3']['state'],
                          info['steps']['3']['blocked_by']), (['shared.txt'], 'blocked', ['2']))
        with self.assertRaisesRegex(flows.FlowError, 'still has the commit that conflicted'):
            epicmerge.merge_step(flow, '2')
        # the worker merges the epic into the story, resolves and publishes again
        subprocess.run(['git', 'merge', '-q', EPIC], cwd=wt2, capture_output=True)
        self.work(wt2, {'shared.txt': 'one and two\n'}, 'resolve the conflict')
        self.publish(name2, wt2)
        done = epicmerge.merge_step(flow, '2')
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
            out = epicmerge.merge_step(flow, sid)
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
            epicmerge.merge_step(flow, '1')
        flows.set_step(flow, '1', 'running')
        with self.assertRaisesRegex(flows.FlowError, 'story 1 has no run session'):
            epicmerge.merge_step(flow, '1')
        name = self.session(flow, '1', wt, status='running')
        with self.assertRaisesRegex(flows.FlowError, 'is running, not done'):
            epicmerge.merge_step(flow, '1')
        self.set_status(name, 'done')
        with self.assertRaisesRegex(flows.FlowError, 'has no pull request yet: run publish'):
            epicmerge.merge_step(flow, '1')
        code, out = self.ap('design', 'merge', '1', '--flow', flow, ok=False)
        self.assertEqual(code, 1)
        self.assertIn('has no pull request yet', out['error'])
        self.assertEqual(self.states(flow)['1'], 'running')
        self.assertEqual(self.merges(flow), [])

    def test_a_merge_needs_a_publish_of_the_finished_run(self):
        flow, _ = self.start()
        wt, failed = self.story(flow, '1', {'a.txt': 'a\n'}, status='failed')
        # a new run finishes the story, but the published commit is the incomplete one
        self.work(wt, {'b.txt': 'b\n'}, 'the rest')
        name = self.session(flow, '1', wt, status='running')
        with self.assertRaisesRegex(flows.FlowError, 'is running, not done'):
            epicmerge.merge_step(flow, '1')
        self.set_status(name, 'done')
        with self.assertRaisesRegex(flows.FlowError, f'not from the finished run {name}'):
            epicmerge.merge_step(flow, '1')
        # a publish while the run still works is not enough either
        self.set_status(name, 'running')
        self.publish(name, wt)
        self.set_status(name, 'done')
        with self.assertRaisesRegex(flows.FlowError, f'not from the finished run {name}'):
            epicmerge.merge_step(flow, '1')
        self.assertEqual(self.merges(flow), [])
        draft = {**self.env, 'FAKE_PR_BASE': EPIC, 'FAKE_PR_DRAFT': '1'}
        out = self.publish(name, wt, env=draft)
        self.assertFalse(out['pr']['draft'])
        self.assertEqual(self.gh()[-1][:2], ['pr', 'ready'])
        self.assertTrue(epicmerge.merge_step(flow, '1')['merged'])
        self.assertTrue((self.epic_wt(flow) / 'b.txt').is_file())

    def test_the_merge_takes_the_published_commit_when_the_story_head_moved(self):
        flow, _ = self.start()
        wt, _ = self.story(flow, '1', {'a.txt': 'a\n'})
        published = self.flow_json(flow)['steps']['1']['published_sha']
        late = self.work(wt, {'late.txt': 'not published\n'}, 'later work')
        out = epicmerge.merge_step(flow, '1')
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
                with unittest.mock.patch.object(epicmerge, point, side_effect=Interrupted):
                    with self.assertRaises(Interrupted):
                        epicmerge.merge_step(flow, sid)
                step = self.flow_json(flow)['steps'][sid]
                self.assertEqual((step['state'], step['merging_sha']),
                                 ('merging', step['published_sha']))
                self.assertFalse((self.state / 'flows' / flow / 'git.lock').exists())
                out = epicmerge.merge_step(flow, sid)
                # the journal of the stopped run continues: its result is the one operation's
                self.assertEqual((out['state'], out['retry'], out['resumed']), ('done', True, True))
                merge, table = git(epic, 'log', '--format=%H', '-2', EPIC).split()[::-1]
                self.assertEqual((out['merge_commit'], out['table_commit'], out['pushed']),
                                 (merge, table, True))
                self.assertEqual(len(self.merges(flow)), int(sid))
                self.assertEqual(git(epic, 'log', '-1', '--format=%s', EPIC),
                                 f'docs(epic): story {sid} done')
                self.assertEqual(self.remote_sha(EPIC), git(epic, 'rev-parse', EPIC))
                self.assertEqual(git(epic, 'status', '--porcelain'), '')
        self.assertEqual(self.states(flow), {'1': 'done', '2': 'done', '3': 'done'})


    def test_the_merge_of_a_story_never_finishes_another_journal_for_a_newer_commit(self):
        flow, _ = self.start()
        self.story(flow, '1', {'a.txt': 'a\n'})
        self.story(flow, '2', {'b.txt': 'b\n'})
        with unittest.mock.patch.object(epicmerge, 'merge_commit', side_effect=Interrupted):
            with self.assertRaises(Interrupted):
                epicmerge.merge_step(flow, '1')
        info = self.flow_json(flow)  # a publish of story 1 after its checks: no check saw it
        info['steps']['1']['published_sha'] = 'f' * 40
        self.edit_flow_json(flow, steps=info['steps'])
        tip = self.remote_sha(EPIC)
        out = epicmerge.merge_step(flow, '2')
        [other] = out['settled']
        self.assertEqual(other['step'], '1')
        self.assertIn('checks belong to', other['error'])
        self.assertEqual(self.states(flow)['1'], 'merging')
        self.assertEqual(len(self.merges(flow)), 1)  # the merge of story 2 only
        self.assertNotEqual(self.remote_sha(EPIC), tip)

    def test_a_merge_refuses_a_request_that_the_checks_did_not_read(self):
        flow, _ = self.start()
        self.story(flow, '1', {'a.txt': 'a\n'})
        step = self.flow_json(flow)['steps']['1']
        before, tip = self.states(flow)['1'], self.remote_sha(EPIC)
        other = 'https://github.com/o/r/pull/99'
        self.assertNotEqual(step.get('pr'), other)
        with self.assertRaises(epicmerge.CommitChanged):  # the commit is the same: the request not
            epicmerge.merge_step(flow, '1', step['published_sha'], other)
        self.assertEqual((self.states(flow)['1'], self.remote_sha(EPIC), self.merges(flow)),
                         (before, tip, []))
        out = epicmerge.merge_step(flow, '1', step['published_sha'], step.get('pr'))
        self.assertEqual(out['state'], 'done')

    def test_a_merge_retry_needs_the_pr_that_a_later_publish_lost(self):
        flow, _ = self.start()
        _, name = self.story(flow, '1', {'a.txt': 'a\n'})
        wt = self.flow_json(flow)['steps']['1']['worktree']
        tip = self.remote_sha(EPIC)
        with unittest.mock.patch.object(epicmerge, 'merge_commit', side_effect=Interrupted):
            with self.assertRaises(Interrupted):
                epicmerge.merge_step(flow, '1')
        self.publish(name, wt, ok=False, env=dict(self.env, FAKE_PR_BASE=self.branch))
        with self.assertRaisesRegex(flows.FlowError, 'has no pull request yet'):
            epicmerge.merge_step(flow, '1')
        self.assertEqual((self.remote_sha(EPIC), self.merges(flow)), (tip, []))
        self.publish(name, wt, env=dict(self.env, FAKE_PR_BASE=EPIC))
        out = epicmerge.merge_step(flow, '1')
        self.assertEqual((out['state'], out['retry']), ('done', True))


    def interrupt(self, flow, point):
        with unittest.mock.patch.object(epicmerge, point, side_effect=Interrupted):
            with self.assertRaises(Interrupted):
                epicmerge.merge_step(flow, '1')

    def test_a_retry_before_the_merge_checks_a_resumed_run(self):
        flow, _ = self.start()
        wt, _ = self.story(flow, '1', {'a.txt': 'a\n'})
        self.interrupt(flow, 'merge_commit')
        name = self.session(flow, '1', wt, status='running')
        with self.assertRaisesRegex(flows.FlowError, 'is running, not done'):
            epicmerge.merge_step(flow, '1')
        self.set_status(name, 'done')
        with self.assertRaisesRegex(flows.FlowError, f'not from the finished run {name}'):
            epicmerge.merge_step(flow, '1')
        self.assertEqual((self.merges(flow), self.states(flow)['1']), ([], 'merging'))
        self.work(wt, {'b.txt': 'b\n'}, 'the rest')
        self.publish(name, wt)
        self.assertEqual(epicmerge.merge_step(flow, '1')['state'], 'done')
        self.assertTrue((self.epic_wt(flow) / 'b.txt').is_file())

    def test_a_retry_after_the_merge_checks_a_resumed_run(self):
        flow, _ = self.start()
        wt, _ = self.story(flow, '1', {'a.txt': 'a\n'})
        self.interrupt(flow, 'update_epic_files')
        name = self.session(flow, '1', wt, status='running')
        with self.assertRaisesRegex(flows.FlowError, 'is running, not done'):
            epicmerge.merge_step(flow, '1')
        self.assertEqual(self.states(flow)['1'], 'merging')
        # it added nothing, so there is nothing to publish
        self.set_status(name, 'done')
        out = epicmerge.merge_step(flow, '1')
        self.assertEqual((out['state'], out['retry'], out['resumed']), ('done', True, True))
        self.assertEqual(out['merge_commit'], git(self.epic_wt(flow), 'rev-parse', f'{EPIC}~1'))

    def test_new_work_after_the_merge_commit_needs_a_publish(self):
        flow, _ = self.start()
        wt, _ = self.story(flow, '1', {'a.txt': 'a\n'})
        self.interrupt(flow, 'update_epic_files')
        self.work(wt, {'b.txt': 'b\n'}, 'the rest')
        name = self.session(flow, '1', wt)
        with self.assertRaisesRegex(flows.FlowError, f'not from the finished run {name}'):
            epicmerge.merge_step(flow, '1')
        self.publish(name, wt)
        out = epicmerge.merge_step(flow, '1')
        self.assertEqual((out['state'], out['retry']), ('done', False))
        self.assertTrue((self.epic_wt(flow) / 'b.txt').is_file())
        # the flow log keeps what the stopped merge did; the new commit is merged once
        log = common.read_jsonl(self.state / 'flows' / flow / 'decisions.jsonl')
        [replaced] = [d for d in log if d.get('superseded')]
        self.assertEqual(replaced['superseded'], ['begin', 'merge'])
        self.assertIn('A stopped design merge of story 1', replaced['text'])
        self.assertIn('it made the merge commit', replaced['text'])
        story = self.flow_json(flow)['steps']['1']
        self.assertEqual([h['to'] for h in story['history']].count('done'), 1)
        self.assertEqual(self.remote_sha(EPIC), git(self.epic_wt(flow), 'rev-parse', EPIC))

    def test_a_run_that_starts_during_a_merge_retry_waits_and_is_refused(self):
        flow, _ = self.start()
        self.story(flow, '1', {'a.txt': 'a\n'})
        self.interrupt(flow, 'merge_commit')
        refused, waited = [], []

        def die(message):
            refused.append(message)
            raise SystemExit(1)

        def launch():
            try:
                sessions.start_session('run', 'p.md', [], 5, flow, {'step': '1'}, report=False)
            except SystemExit:
                pass

        thread = threading.Thread(target=launch)
        real = epicmerge.merge_commit

        def resume_then_merge(*args):  # the retry passed its check of the last run
            thread.start()
            thread.join(timeout=1)
            waited.append(thread.is_alive())
            return real(*args)

        with unittest.mock.patch.object(sessions, 'die', die), \
                unittest.mock.patch.object(sessions, 'launch_session') as start, \
                unittest.mock.patch.object(epicmerge, 'merge_commit', resume_then_merge):
            self.assertEqual(epicmerge.merge_step(flow, '1')['state'], 'done')
            thread.join(timeout=60)
        self.assertEqual((waited, start.called), ([True], False))
        self.assertEqual(refused, ['story 1 is done (merged): it starts no new run'])

    def test_another_branch_in_the_integration_worktree_is_refused(self):
        flow, _ = self.start()
        self.story(flow, '1', {'a.txt': 'a\n'})
        wt = self.epic_wt(flow)
        tip = git(wt, 'rev-parse', 'HEAD')
        git(wt, 'switch', '-qc', 'debug')
        for call in (lambda: epicmerge.merge_step(flow, '1'), lambda: steps.publish_epic(flow)):
            with self.assertRaisesRegex(flows.FlowError, f'does not have {EPIC} checked out'):
                call()
        self.assertEqual((git(wt, 'rev-parse', 'HEAD'), self.states(flow)['1']), (tip, 'running'))
        git(wt, 'switch', '-q', EPIC)
        self.assertEqual(epicmerge.merge_step(flow, '1')['state'], 'done')


class MergedOnTheHost(EpicRepo):
    """The user merged or pushed into the integration branch on the remote: with the steps of the
    driver (`driver_steps`), `design merge` takes these commits before its own."""

    def setUp(self):
        super().setUp()
        self.driver_steps('on')
        self.flow, _ = self.start()
        self.clone = Path(self.tmp.name) / 'clone'

    def driver_steps(self, value):
        Path(self.env['AUTOPILOT_CONFIG']).write_text(f'driver_steps = {value}\n',
                                                      encoding='utf-8')

    def on_host(self, *commands):
        """Git commands on the integration branch in another clone, then its push; its commit."""
        git(self.tmp.name, 'clone', '-q', '-b', EPIC, str(self.remote), str(self.clone))
        for argv in commands:
            git(self.clone, *argv)
        git(self.clone, 'push', '-q', 'origin', EPIC)
        return git(self.clone, 'rev-parse', 'HEAD')

    def branch_of(self, sid):
        return 'origin/' + self.flow_json(self.flow)['steps'][sid]['branch']

    def in_sync(self):
        """The integration branch is the same here and on the remote; its first-parent line."""
        wt = self.epic_wt(self.flow)
        self.assertEqual(self.remote_sha(EPIC), git(wt, 'rev-parse', EPIC))
        return git(wt, 'log', '--first-parent', '--format=%s', EPIC).splitlines()

    def test_a_request_that_was_merged_on_the_host_ends_the_story(self):
        self.story(self.flow, '1', {'a.txt': 'a\n'})
        self.story(self.flow, '2', {'b.txt': 'b\n'})
        self.on_host(('merge', '-q', '--no-ff', '-m', 'Merge pull request #11',
                      self.branch_of('1')))
        out = epicmerge.merge_step(self.flow, '1')
        self.assertEqual((out['state'], out['cleanup']['done']), ('done', True))
        self.assertEqual(self.in_sync()[:2], ['docs(epic): story 1 done',
                                              'Merge pull request #11'])
        self.assertEqual(epicmerge.merge_step(self.flow, '2')['state'], 'done')  # the later ones
        self.in_sync()

    def test_a_request_that_was_squashed_on_the_host_ends_the_story(self):
        self.story(self.flow, '1', {'a.txt': 'a\n'})
        self.on_host(('merge', '-q', '--squash', self.branch_of('1')),
                     ('commit', '-qm', 'Crawler catalog (#11)'))
        self.assertEqual(epicmerge.merge_step(self.flow, '1')['state'], 'done')
        self.assertIn('Crawler catalog (#11)', self.in_sync())

    def test_a_conflict_that_was_resolved_and_merged_on_the_host_ends_the_story(self):
        self.story(self.flow, '1', {'a.txt': 'one\n'})
        self.story(self.flow, '2', {'a.txt': 'two\n'})
        epicmerge.merge_step(self.flow, '1')
        self.assertEqual(epicmerge.merge_step(self.flow, '2')['conflicts'], ['a.txt'])
        with self.assertRaisesRegex(flows.FlowError, 'still has the commit that conflicted'):
            epicmerge.merge_step(self.flow, '2')  # the remote has no merge yet
        self.on_host(('merge', '-q', '--no-ff', '-X', 'ours', '-m', 'Merge pull request #12',
                      self.branch_of('2')))
        out = epicmerge.merge_step(self.flow, '2')
        self.assertEqual((out['merged'], out['state'], out['cleanup']['done']),
                         (True, 'done', True))
        step = self.flow_json(self.flow)['steps']['2']
        self.assertFalse({'conflicts', 'conflict_sha'} & set(step))
        self.assertEqual(self.in_sync()[:2], ['docs(epic): story 2 done',
                                              'Merge pull request #12'])

    def test_a_branch_that_cannot_fast_forward_merges_nothing(self):
        self.story(self.flow, '1', {'a.txt': 'a\n'})
        tip = self.on_host(('commit', '-q', '--allow-empty', '-m', 'on the host'))
        wt = self.epic_wt(self.flow)
        head = self.work(wt, {'own.txt': 'own\n'})
        with self.assertRaisesRegex(flows.FlowError, f'{tip[:12]} of {EPIC}.*cannot fast-forward'):
            epicmerge.merge_step(self.flow, '1')
        self.assertEqual((git(wt, 'rev-parse', 'HEAD'),
                          self.flow_json(self.flow)['steps']['1']['state']), (head, 'running'))
        git(wt, 'merge', '-q', '--no-edit', tip)  # by hand, as the error says
        self.assertEqual(epicmerge.merge_step(self.flow, '1')['state'], 'done')
        self.in_sync()

    def test_with_the_key_off_nothing_changes(self):
        self.story(self.flow, '1', {'a.txt': 'a\n'})
        self.driver_steps('off')
        self.on_host(('commit', '-q', '--allow-empty', '-m', 'on the host'))
        with self.assertRaisesRegex(flows.FlowError, 'never forced'):
            epicmerge.merge_step(self.flow, '1')


class MergeRecovery(EpicRepo):
    """design merge after a stop inside Git, with a commit that it cannot take, a second time, and
    with a push that fails. The old worker path (`driver_steps = off`): MergedOnTheHost tests the
    merge of the driver, which takes the commits of the remote first."""

    def setUp(self):
        super().setUp()
        Path(self.env['AUTOPILOT_CONFIG']).write_text('driver_steps = off\n', encoding='utf-8')

    @staticmethod
    def merging(wt):
        """True while a merge without its commit is in the worktree."""
        return (Path(git(wt, 'rev-parse', '--absolute-git-dir')) / 'MERGE_HEAD').exists()

    def stop_inside_git(self, flow, sid):
        """Stop the merge of a story as a kill inside `git merge` does: the files are merged (or
        in conflict), and no commit is made."""
        def stopped(wt, sha, message):
            subprocess.run(['git', 'merge', '--no-ff', '--no-commit', sha], cwd=wt,
                           capture_output=True)
            raise Interrupted

        with unittest.mock.patch.object(epicmerge, 'merge_commit', stopped), \
                self.assertRaises(Interrupted):
            epicmerge.merge_step(flow, sid)
        self.assertTrue(self.merging(self.epic_wt(flow)))

    def journal(self, flow, sid='1'):
        return self.state / 'flows' / flow / 'ops' / f'merge-{sid}.json'

    def assert_merged_once(self, flow, out, head=None):
        """Story 1 is done with one merge commit, one table commit and one push of both."""
        wt = self.epic_wt(flow)
        tip = git(wt, 'rev-parse', EPIC)
        self.assertEqual((out['state'], out['resumed'], out['pushed']), ('done', True, True))
        if head:  # the commits that the stopped merge made
            self.assertEqual(tip, head)
        self.assertEqual([s for s in git(wt, 'log', '--format=%s', EPIC).splitlines()
                          if s.startswith(('Merge story', 'docs(epic)'))],
                         ['docs(epic): story 1 done', 'Merge story 1: Crawler catalog '
                          '(https://github.com/o/r/pull/11)'])
        self.assertEqual(self.remote_sha(EPIC), tip)
        self.assertEqual(git(wt, 'status', '--porcelain'), '')
        self.assertFalse(self.merging(wt) or self.journal(flow).exists())
        history = [h['to'] for h in self.flow_json(flow)['steps']['1']['history']]
        self.assertEqual(history, ['planning', 'running', 'merging', 'done'])

    def test_a_merge_that_stopped_inside_git_is_made_again(self):
        flow, _ = self.start()
        self.story(flow, '1', {'a.txt': 'a\n'})
        self.stop_inside_git(flow, '1')
        self.assertEqual((self.states(flow)['1'], self.merges(flow)), ('merging', []))
        self.assert_merged_once(flow, epicmerge.merge_step(flow, '1'))
        self.assertTrue((self.epic_wt(flow) / 'a.txt').is_file())

    def test_a_leftover_conflict_of_one_story_does_not_block_another_one(self):
        flow, _ = self.start(FLAT)
        for sid, files in (('1', {'shared.txt': 'one\n'}), ('2', {'shared.txt': 'two\n'}),
                           ('3', {'c.txt': 'c\n'})):
            self.story(flow, sid, files)
        epicmerge.merge_step(flow, '1')
        self.stop_inside_git(flow, '2')
        # its journal cannot be read, so the merge of story 3 does not settle story 2 first
        self.journal(flow, '2').write_text('{torn', encoding='utf-8')
        out = epicmerge.merge_step(flow, '3')
        self.assertEqual((out['state'], out['merged']), ('done', True))
        wt = self.epic_wt(flow)
        self.assertEqual((wt / 'shared.txt').read_text(encoding='utf-8'), 'one\n')
        self.assertEqual((self.merging(wt), git(wt, 'status', '--porcelain')), (False, ''))
        self.assertEqual(self.states(flow)['2'], 'merging')

    def test_a_merge_on_another_branch_of_the_integration_worktree_stays(self):
        flow, _ = self.start()
        self.story(flow, '1', {'a.txt': 'a\n'})
        sha = self.flow_json(flow)['steps']['1']['published_sha']
        wt = self.epic_wt(flow)
        git(wt, 'switch', '-qc', 'debug')
        git(wt, 'merge', '-q', '--no-ff', '--no-commit', sha)  # the merge of the user
        with self.assertRaisesRegex(flows.FlowError, f'does not have {EPIC} checked out'):
            epicmerge.merge_step(flow, '1')
        self.assertTrue(self.merging(wt) and (wt / 'a.txt').is_file())
        self.assertEqual(self.states(flow)['1'], 'running')

    def test_a_published_commit_that_the_repository_lacks_is_refused(self):
        flow, _ = self.start()
        wt, name = self.story(flow, '1', {'a.txt': 'a\n'})
        info = self.flow_json(flow)
        info['steps']['1']['published_sha'] = 'f' * 40
        self.edit_flow_json(flow, steps=info['steps'])
        tip = self.remote_sha(EPIC)
        with self.assertRaisesRegex(flows.FlowError, 'the published commit f{12} of story 1 is not '
                                                     'in the repository: publish the story again'):
            epicmerge.merge_step(flow, '1')
        self.assertEqual((self.states(flow)['1'], self.merges(flow), self.remote_sha(EPIC)),
                         ('running', [], tip))
        self.assertFalse(self.journal(flow).exists())
        self.publish(name, wt, env=dict(self.env, FAKE_PR_BASE=EPIC))
        self.assertEqual(epicmerge.merge_step(flow, '1')['state'], 'done')

    def test_a_commit_that_is_merged_by_hand_is_not_merged_again(self):
        flow, _ = self.start()
        wt, name = self.story(flow, '1', {'a.txt': 'a\n'})
        sha, epic = self.flow_json(flow)['steps']['1']['published_sha'], self.epic_wt(flow)
        git(epic, 'merge', '-q', '--no-ff', '-m', 'by hand', sha)
        head = git(epic, 'rev-parse', 'HEAD')
        with self.assertRaisesRegex(flows.FlowError, f'{sha[:12]} of story 1 is already in {EPIC}: '
                                                     'publish the new work of the story first'):
            epicmerge.merge_step(flow, '1')
        self.assertEqual((git(epic, 'rev-parse', 'HEAD'), self.states(flow)['1']),
                         (head, 'running'))
        self.assertFalse(self.journal(flow).exists())
        self.work(wt, {'b.txt': 'b\n'}, 'the rest')
        self.publish(name, wt)
        out = epicmerge.merge_step(flow, '1')
        self.assertEqual((out['state'], out['retry']), ('done', False))
        self.assertEqual([m.split(':')[0] for m in self.merges(flow)], ['Merge story 1', 'by hand'])

    def test_a_second_merge_of_a_done_story_changes_nothing(self):
        flow, _ = self.start()
        self.story(flow, '1', {'a.txt': 'a\n'})
        first = epicmerge.merge_step(flow, '1')

        def found():
            return (git(self.epic_wt(flow), 'rev-parse', 'HEAD'), self.remote_sha(EPIC),
                    self.flow_json(flow)['steps'], len(self.gh()))

        before = found()
        again = epicmerge.merge_step(flow, '1')
        self.assertEqual((again['already'], again['state'], again['merged_sha']),
                         (True, 'done', first['merged_sha']))
        self.assertEqual(found(), before)
        self.assertFalse(self.journal(flow).exists())

    def test_two_merges_of_one_story_at_once_make_one_merge(self):
        flow, _ = self.start()
        self.story(flow, '1', {'a.txt': 'a\n'})
        second, waited, real = [], [], epicmerge.merge_commit
        thread = threading.Thread(target=lambda: second.append(epicmerge.merge_step(flow, '1')))

        def merge(*args):
            if not waited:
                waited.append(None)
                thread.start()
                thread.join(timeout=0.5)
                waited[0] = thread.is_alive()
            return real(*args)

        with unittest.mock.patch.object(epicmerge, 'merge_commit', merge):
            first = epicmerge.merge_step(flow, '1')
            thread.join(timeout=60)
        self.assertEqual(waited, [True])  # the second one waits for the first one
        self.assertEqual((first['state'], [out['already'] for out in second]), ('done', [True]))
        self.assertEqual(second[0]['merged_sha'], first['merged_sha'])
        self.assertEqual(len(self.merges(flow)), 1)

    def test_a_rejected_push_keeps_the_merge_open_and_a_rerun_pushes_it(self):
        flow, _ = self.start()
        self.story(flow, '1', {'a.txt': 'a\n'})
        wt, tip, hook = self.epic_wt(flow), self.remote_sha(EPIC), self.reject_pushes()
        heads = []
        for _ in range(2):  # a rerun before the cause is gone makes no second commit
            with self.assertRaisesRegex(flows.FlowError,
                                        f'git push of {EPIC} failed \\(never forced\\)'):
                epicmerge.merge_step(flow, '1')
            heads.append(git(wt, 'rev-parse', EPIC))
            self.assertEqual((self.remote_sha(EPIC), self.states(flow)['1']), (tip, 'merging'))
            self.assertEqual(list(common.read_json(self.journal(flow))['done']),
                             ['begin', 'merge', 'table'])
        self.assertEqual(heads[0], heads[1])
        hook.unlink()
        self.assert_merged_once(flow, epicmerge.merge_step(flow, '1'), heads[0])

    def test_the_push_of_a_merge_never_replaces_a_commit_of_the_remote(self):
        flow, _ = self.start()
        self.story(flow, '1', {'a.txt': 'a\n'})
        wt, tip = self.epic_wt(flow), self.remote_sha(EPIC)
        other = git(wt, 'commit-tree', f'{tip}^{{tree}}', '-p', tip, '-m', 'of another clone')
        git(wt, 'push', '-q', 'origin', f'{other}:refs/heads/{EPIC}')
        with self.assertRaisesRegex(flows.FlowError, f'git push of {EPIC} failed'):
            epicmerge.merge_step(flow, '1')
        self.assertEqual((self.remote_sha(EPIC), self.states(flow)['1']), (other, 'merging'))
        git(wt, 'merge', '-q', '--no-edit', other)  # the user takes the commit
        self.assert_merged_once(flow, epicmerge.merge_step(flow, '1'))
        self.assertEqual(git(wt, 'merge-base', other, EPIC), other)

    def test_a_remote_that_cannot_be_read_gets_no_blind_push(self):
        flow, _ = self.start()
        self.story(flow, '1', {'a.txt': 'a\n'})
        away = self.remote.with_name('away.git')
        self.remote.rename(away)
        with unittest.mock.patch.object(epicmerge, 'push_branch') as push, \
                self.assertRaisesRegex(flows.FlowError, 'cannot read the branches of origin: check '
                                       'the network and the login, then merge again'):
            epicmerge.merge_step(flow, '1')
        push.assert_not_called()
        self.assertEqual(self.states(flow)['1'], 'merging')
        head = git(self.epic_wt(flow), 'rev-parse', EPIC)
        away.rename(self.remote)
        self.assert_merged_once(flow, epicmerge.merge_step(flow, '1'), head)


class MergeCleanup(EpicRepo):
    """design merge removes the story worktree and branches, and nothing that can hold work."""

    def local(self, branch):
        return bool(git(self.repo, 'branch', '--list', branch))

    def decisions(self, flow):
        path = self.state / 'flows' / flow / 'decisions.jsonl'
        return [d for d in common.read_jsonl(path) if d.get('cleanup')]

    def merged_story(self, files=None):
        self.untrack_config()
        flow, _ = self.start()
        wt, _ = self.story(flow, '1', files or {'a.txt': 'a\n'})
        return flow, wt, self.flow_json(flow)['steps']['1']['branch']

    def config_copy(self, wt):
        """An untracked repository config and its copy in wt, as copy_configs makes it (after
        the story commit: `work` would commit it)."""
        self.write('.ralphex/config', 'x = 1\n')
        self.assertEqual(steps.copy_configs(self.repo, wt), ['.ralphex/config'])

    def assert_kept(self, flow, wt, branch, out, reason):
        self.assertEqual((out['state'], out['cleanup']['removed']), ('done', False))
        self.assertRegex('; '.join(out['cleanup']['kept']), reason)
        self.assertTrue(wt.is_dir())
        self.assertTrue(self.local(branch))
        self.assertTrue(self.remote_sha(branch))
        self.assertNotIn('worktree_removed', self.flow_json(flow)['steps']['1'])
        [line] = self.decisions(flow)
        self.assertEqual(line['kind'], 'recovery')
        self.assertRegex(line['text'], reason)

    def test_a_clean_worktree_and_the_merged_branches_are_removed(self):
        flow, wt, branch = self.merged_story()
        self.config_copy(wt)
        out = epicmerge.merge_step(flow, '1')['cleanup']
        self.assertEqual((out['removed'], out['done'], out['remote_branch'], out['local_branch'],
                          out['kept']), (True, True, 'deleted', 'deleted', []))
        self.assertFalse(wt.exists())
        self.assertFalse(self.local(branch))
        self.assertIsNone(self.remote_sha(branch))
        self.assertEqual(sorted(git(self.repo, 'for-each-ref', '--format=%(refname:short)',
                                    'refs/heads').splitlines()), sorted([EPIC, self.branch]))
        trees = [line.split(' ', 1)[1] for line in
                 git(self.repo, 'worktree', 'list', '--porcelain').splitlines()
                 if line.startswith('worktree ')]
        self.assertEqual({Path(t).resolve() for t in trees},
                         {self.repo.resolve(), self.epic_wt(flow).resolve()})
        self.assertEqual((self.repo / '.ralphex/config').read_text(encoding='utf-8'), 'x = 1\n')
        self.assertEqual(self.decisions(flow), [])
        self.assertTrue(self.ap('flow', 'status', '--flow', flow)['steps']['1']['worktree_removed'])
        [row] = [s for s in self.ap('report', '--flow', flow)['steps'] if s['id'] == '1']
        self.assertTrue(row['worktree_removed'])
        again = epicmerge.merge_step(flow, '1')
        self.assertEqual((again['already'], again['cleanup']['already']), (True, True))

    def test_an_uncommitted_file_keeps_the_worktree_and_a_second_merge_tries_again(self):
        flow, wt, branch = self.merged_story()
        self.config_copy(wt)
        (wt / 'notes.txt').write_text('mine\n', encoding='utf-8')
        out = epicmerge.merge_step(flow, '1')
        self.assert_kept(flow, wt, branch, out, 'changes or untracked files: notes.txt')
        self.assertTrue((wt / '.ralphex/config').is_file())  # nothing at all is removed
        epicmerge.merge_step(flow, '1')
        self.assertEqual(len(self.decisions(flow)), 1)  # the same result is logged once
        (wt / '.ralphex/config').write_text('x = 2\n', encoding='utf-8')
        (wt / 'notes.txt').unlink()
        kept = epicmerge.merge_step(flow, '1')['cleanup']['kept']
        self.assertIn('.ralphex/config', kept[0])  # a changed copy is work
        (wt / '.ralphex/config').write_text('x = 1\n', encoding='utf-8')
        self.assertTrue(epicmerge.merge_step(flow, '1')['cleanup']['done'])
        self.assertFalse(wt.exists())

    def test_an_unmerged_remote_branch_stays(self):
        flow, wt, branch = self.merged_story()
        self.work(wt, {'late.txt': 'late\n'}, 'not published')
        git(wt, 'push', '-q', 'origin', branch)
        out = epicmerge.merge_step(flow, '1')
        self.assert_kept(flow, wt, branch, out, 'has commits that are not merged')

    def test_a_refused_branch_delete_keeps_the_branch_with_a_note(self):
        flow, wt, branch = self.merged_story()
        late = self.work(wt, {'late.txt': 'late\n'}, 'only local')
        out = epicmerge.merge_step(flow, '1')['cleanup']
        self.assertEqual((out['removed'], out['done'], out['remote_branch'], out['local_branch']),
                         (True, False, 'deleted', 'kept'))
        self.assertEqual(git(self.repo, 'rev-parse', branch), late)
        [line] = self.decisions(flow)
        self.assertEqual(line['kind'], 'note')
        self.assertTrue(self.flow_json(flow)['steps']['1']['worktree_removed'])
        self.assertEqual(epicmerge.merge_step(flow, '1')['cleanup']['local_branch'], 'kept')

    def test_a_live_session_or_the_command_inside_keeps_the_worktree(self):
        flow, wt, branch = self.merged_story()
        name = self.session(flow, '1', wt)
        sdir = self.state / 'sessions' / name
        meta = json.loads((sdir / 'session.json').read_text(encoding='utf-8'))
        meta.update(kind='plan')
        (sdir / 'session.json').write_text(json.dumps(meta), encoding='utf-8')
        (sdir / 'state.json').write_text(json.dumps({'status': 'running', 'pid': os.getpid()}),
                                         encoding='utf-8')
        out = epicmerge.merge_step(flow, '1')
        self.assert_kept(flow, wt, branch, out, f'a live session works in it \\({name}\\)')
        self.set_status(name, 'done')
        inside = self.ap('design', 'merge', '1', '--flow', flow, cwd=wt)
        self.assertRegex(inside['cleanup']['kept'][0], 'this command runs inside it')
        outside = self.ap('design', 'merge', '1', '--flow', flow, cwd=self.epic_wt(flow))
        self.assertTrue(outside['cleanup']['done'])


    def test_the_router_log_and_the_runner_logs_do_not_block_and_the_report_keeps_models(self):
        flow, wt, _ = self.merged_story()
        [name] = [d.name for d in (self.state / 'sessions').iterdir()]
        files = {'.agrouter/config': '[agrouter]\nlog_dir = .agrouter/logs\n',
                 '.agrouter/.gitignore': '.gitignore\nlogs/\n'}
        for folder in (self.repo, wt):
            for rel, text in files.items():
                (folder / rel).parent.mkdir(exist_ok=True)
                (folder / rel).write_text(text, encoding='utf-8')
        stamp = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(time.time() + 1))
        line = ('{} pid=7 agrouter: selection: {{"cli":"claude","model":"{}",'
                '"effort":"high"}}\n')
        for folder, model in ((wt, 'of-the-story'), (self.repo, 'of-other-work')):
            (folder / '.agrouter/logs').mkdir()
            (folder / '.agrouter/logs/agrouter.log').write_text(line.format(stamp, model),
                                                                encoding='utf-8')
        (wt / '.ralphex/progress').mkdir(parents=True)  # a repository with no ignore rule
        (wt / '.ralphex/progress/progress-x.txt').write_text('log\n', encoding='utf-8')
        self.set_status(name, 'done')
        self.assertTrue(epicmerge.merge_step(flow, '1')['cleanup']['done'])
        self.assertFalse(wt.exists())
        [session] = self.ap('report', '--flow', flow)['sessions']
        models = [s['model'] for s in session['router_log']['selections']]
        self.assertEqual(len(models), 1, models)
        self.assertIn('of-the-story', models[0])
        (self.state / 'sessions' / name / 'router-kept.log').unlink()
        [session] = self.ap('report', '--flow', flow)['sessions']
        self.assertEqual(session['router_log']['selections'], [])  # never the home log

    def test_a_branch_in_the_checkout_of_the_flow_stays_with_its_configs(self):
        flow, wt, branch = self.merged_story()
        self.write('.ralphex/config', 'x = 1\n')
        git(self.repo, 'worktree', 'remove', str(wt))
        (self.repo / DESIGN).unlink()  # untracked here; the story branch has it
        git(self.repo, 'switch', '-q', branch)
        out = epicmerge.merge_step(flow, '1')['cleanup']
        self.assertIn('it is the checkout of the flow', out['kept'])
        self.assertTrue((self.repo / '.ralphex/config').is_file())
        self.assertTrue(self.local(branch))
        self.assertTrue(self.remote_sha(branch))

    def test_a_story_publish_takes_no_pending_item_and_the_list_finds_a_merged_one(self):
        flow, _ = self.start()
        with unittest.mock.patch.object(backlog, 'waits_for_worktree', return_value=True):
            backlog.add_item(self.repo, {
                'title': 'Item later', 'worth': 'yes', 'priority': 'P2', 'finding_key': 'later',
                'evidence': 'Evidence.', 'criteria': ['Done'], 'added': '2026-12-01',
                'name': '20261201-later.md'}, flow=flow)
        wt = Path(steps.open_step(flow, '1')['worktree'])
        self.backlog_add(flow, wt, 'own')
        self.work(wt, {'a.txt': 'a\n'}, 'story 1')
        name = self.session(flow, '1', wt)
        flows.set_step(flow, '1', 'running', session=name)
        self.publish(name, wt)
        self.assertEqual(backlog.load_record(flow)['items']['later']['state'], 'pending')
        self.assertTrue(epicmerge.merge_step(flow, '1')['cleanup']['done'])
        items = {i['finding_key']: i['exists']
                 for i in self.ap('backlog', 'list', '--flow', flow)['items']}
        self.assertEqual(items, {'later': True, 'own': True})

    def test_a_branch_that_another_flow_owns_stays(self):
        flow, wt, branch = self.merged_story()
        git(self.repo, 'config', worktree.owner_key(branch), 'flow-20261201-000000-beef')
        out = epicmerge.merge_step(flow, '1')
        self.assert_kept(flow, wt, branch, out, 'another flow owns the branch')

    def test_a_tracked_file_with_changes_is_no_config_copy(self):
        flow, wt, branch = self.merged_story({'.ralphex/config': 'x = 1\n'})
        self.write('.ralphex/config', 'x = 2\n')
        (wt / '.ralphex/config').write_text('x = 2\n', encoding='utf-8')
        out = epicmerge.merge_step(flow, '1')
        self.assert_kept(flow, wt, branch, out, r'changes or untracked files: \.ralphex/config')

    def test_a_locked_worktree_is_reported_as_kept(self):
        flow, wt, branch = self.merged_story()
        git(self.repo, 'worktree', 'lock', str(wt))
        out = epicmerge.merge_step(flow, '1')
        self.assert_kept(flow, wt, branch, out, 'git worktree remove failed')

    def test_a_refused_remote_delete_keeps_the_branch(self):
        flow, wt, branch = self.merged_story()
        hook = self.remote / 'hooks' / 'pre-receive'
        hook.write_bytes(('#!/bin/sh\nwhile read old new ref; do\n'
                          f'  [ "$ref" = "refs/heads/{branch}" ] && exit 1\ndone\nexit 0\n'
                          ).encode())
        hook.chmod(0o755)
        out = epicmerge.merge_step(flow, '1')['cleanup']
        self.assertEqual((out['removed'], out['done'], out['remote_branch']), (True, False, 'kept'))
        self.assertIn('--delete', out['kept'][0])
        self.assertTrue(self.local(branch))
        self.assertTrue(self.remote_sha(branch))

    def test_a_remote_that_cannot_be_read_removes_nothing(self):
        flow, wt, branch = self.merged_story()
        with unittest.mock.patch.object(cleanup, 'remote_sha', return_value=None):
            out = epicmerge.merge_step(flow, '1')
        self.assert_kept(flow, wt, branch, out, 'cannot read the branches of origin')

    def test_a_commit_pushed_after_the_check_keeps_the_remote_branch(self):
        flow, wt, branch = self.merged_story()
        late = []

        def push_late(point):
            if point == 'cleanup.removed':
                tree = git(self.repo, 'rev-parse', f'{branch}^{{tree}}')
                late.append(git(self.repo, 'commit-tree', tree, '-p', branch, '-m', 'late'))
                git(self.repo, 'push', '-q', 'origin', f'{late[0]}:refs/heads/{branch}')

        with unittest.mock.patch.object(cleanup.common, 'crash_point', push_late):
            out = epicmerge.merge_step(flow, '1')['cleanup']
        self.assertEqual((out['done'], out['remote_branch']), (False, 'kept'))
        self.assertEqual(self.remote_sha(branch), late[0])


class FlowCleanup(EpicRepo):
    """flow cleanup of a simple flow: the run worktree goes when its pull request is merged."""

    BRANCH = 'feature/cache'

    def setUp(self):
        super().setUp()
        self.prs = Path(self.tmp.name) / 'prs.json'
        for patcher in (unittest.mock.patch.dict(os.environ, {'FAKE_PR_STATE': str(self.prs)}),
                        unittest.mock.patch.dict(self.env, {'FAKE_PR_STATE': str(self.prs)})):
            patcher.start()
            self.addCleanup(patcher.stop)

    def published(self):
        """A simple flow with a run worktree, its run done and published."""
        flow = flows.start_flow('simple', 'add the cache', str(self.repo))['flow']
        wt = Path(self.tmp.name).resolve() / 'run-wt'
        git(self.repo, 'worktree', 'add', '-q', '-b', self.BRANCH, str(wt), self.branch)
        record = {'path': str(wt), 'branch': self.BRANCH, 'base': self.branch}
        with flows.edit_flow(flow) as info:
            info['run'] = record
        self.work(wt, {'cache.txt': 'c\n'}, 'the cache')
        name = self.session(flow, None, wt)
        sdir = self.state / 'sessions' / name
        meta = json.loads((sdir / 'session.json').read_text(encoding='utf-8'))
        meta.update(step=None, design=None, worktree=record, source_repo=str(self.repo))
        (sdir / 'session.json').write_text(json.dumps(meta), encoding='utf-8')
        url = self.publish(name, wt)['pr']['url']
        self.assertEqual(self.flow_json(flow)['publish'], {
            'pr': url, 'branch': self.BRANCH, 'base': self.branch, 'remote': 'origin',
            'session': name, 'done': True})
        return flow, wt

    def merge_pr(self, **changes):
        prs = json.loads(self.prs.read_text())
        prs[0].update(state='merged', oid=self.remote_sha(self.BRANCH), **changes)
        self.prs.write_text(json.dumps(prs))

    def squash(self):
        """The base gets the work as one new commit: the branch is no ancestor of it."""
        git(self.repo, 'merge', '-q', '--squash', self.BRANCH)
        git(self.repo, 'commit', '-qm', 'the cache (squashed)')
        git(self.repo, 'push', '-q', 'origin', self.branch)

    def test_an_open_request_changes_nothing(self):
        flow, wt = self.published()
        out = self.ap('flow', 'cleanup', '--flow', flow)
        self.assertEqual((out['removed'], out['state']), (False, 'open'))
        self.assertTrue(wt.is_dir())
        self.assertTrue(self.remote_sha(self.BRANCH))

    def test_a_merged_request_removes_the_worktree_and_the_branches(self):
        flow, wt = self.published()
        git(self.repo, 'merge', '-q', '--no-ff', '-m', 'merge', self.BRANCH)
        self.merge_pr()
        out = self.ap('flow', 'cleanup', '--flow', flow)
        self.assertEqual((out['removed'], out['done'], out['remote_branch'], out['local_branch']),
                         (True, True, 'deleted', 'deleted'))
        self.assertFalse(wt.exists())
        self.assertIsNone(self.remote_sha(self.BRANCH))
        self.assertEqual(git(self.repo, 'branch', '--list', self.BRANCH), '')
        self.assertTrue(self.flow_json(flow)['run']['worktree_removed'])
        self.assertTrue(self.ap('flow', 'cleanup', '--flow', flow)['already'])
        report = self.ap('report', '--flow', flow)
        self.assertTrue(report['git']['worktree_removed'])
        self.assertNotIn('commits', report['git'])  # the branch is gone: no Git error text
        [session] = report['sessions']
        code, out = self.ap('resume', session['session'], ok=False)
        self.assertNotEqual(code, 0)
        self.assertIn('is gone', out['error'])

    def test_a_squash_merge_removes_the_worktree_and_keeps_the_local_branch(self):
        flow, wt = self.published()
        self.squash()
        self.merge_pr()
        out = self.ap('flow', 'cleanup', '--flow', flow)
        self.assertEqual((out['removed'], out['remote_branch'], out['local_branch']),
                         (True, 'deleted', 'kept'))
        self.assertFalse(wt.exists())
        self.assertIsNone(self.remote_sha(self.BRANCH))

    def test_a_remote_tip_that_moved_after_the_merge_stays(self):
        flow, wt = self.published()
        self.squash()
        self.merge_pr()
        late = self.work(wt, {'late.txt': 'late\n'}, 'after the merge')
        git(wt, 'push', '-q', 'origin', self.BRANCH)
        out = self.ap('flow', 'cleanup', '--flow', flow)
        self.assertEqual(out['removed'], False)
        self.assertIn('has commits that are not merged', out['kept'][0])
        self.assertTrue(wt.is_dir())
        self.assertEqual(self.remote_sha(self.BRANCH), late)

    def test_a_closed_request_changes_nothing(self):
        flow, wt = self.published()
        self.merge_pr()
        prs = json.loads(self.prs.read_text())
        prs[0]['state'] = 'closed'
        self.prs.write_text(json.dumps(prs))
        out = self.ap('flow', 'cleanup', '--flow', flow)
        self.assertEqual((out['removed'], out['state']), (False, 'closed'))
        self.assertTrue(wt.is_dir())
        self.assertTrue(self.remote_sha(self.BRANCH))
        self.assertTrue(git(self.repo, 'branch', '--list', self.BRANCH))

    def test_a_merge_that_only_the_remote_base_has_counts(self):
        flow, wt = self.published()
        git(self.repo, 'push', '-q', 'origin', f'{self.BRANCH}:{self.branch}')
        git(self.repo, 'fetch', '-q', 'origin')
        self.merge_pr()
        prs = json.loads(self.prs.read_text())
        prs[0]['oid'] = None  # only the ancestor test is left
        self.prs.write_text(json.dumps(prs))
        out = self.ap('flow', 'cleanup', '--flow', flow)
        self.assertEqual((out['removed'], out['remote_branch']), (True, 'deleted'))

    def test_a_request_of_another_branch_is_refused(self):
        flow, wt = self.published()
        with flows.edit_flow(flow) as info:
            info['publish']['branch'] = 'feature/other'
        with self.assertRaisesRegex(flows.FlowError, 'publish the run first'):
            cleanup.clean_flow(flow)
        self.assertTrue(wt.is_dir())


    def test_flow_cleanup_refuses_what_has_nothing_to_remove(self):
        flow = flows.start_flow('simple', 'add the cache', str(self.repo))['flow']
        with self.assertRaisesRegex(flows.FlowError, 'has no run worktree'):
            cleanup.clean_flow(flow)
        with flows.edit_flow(flow) as info:
            info['run'] = {'path': 'x', 'branch': self.BRANCH, 'base': self.branch}
        with self.assertRaisesRegex(flows.FlowError, 'publish the run first'):
            cleanup.clean_flow(flow)
        other = flows.start_flow('complex', 'an epic', str(self.repo))['flow']
        with self.assertRaisesRegex(flows.FlowError, 'design merge removes'):
            cleanup.clean_flow(other)

    def test_the_state_of_a_gitlab_request(self):
        url = 'https://gitlab.com/o/r/-/merge_requests/11'
        for answer, wanted in (({'state': 'opened', 'sha': 'a1'}, ('open', 'a1')),
                               ({'state': 'merged', 'sha': 'b2'}, ('merged', 'b2'))):
            with unittest.mock.patch.object(common, 'run_quiet',
                                            return_value=(0, json.dumps(answer))) as run:
                self.assertEqual(cleanup.pr_state(self.repo, 'gitlab', url), wanted)
            self.assertEqual(run.call_args[0][0], [
                'glab', 'mr', 'view', '11', '--repo', 'https://gitlab.com/o/r', '--output', 'json'])
        with unittest.mock.patch.object(common, 'run_quiet', return_value=(1, '')):
            with self.assertRaisesRegex(flows.FlowError, 'cannot look up the pull request'):
                cleanup.pr_state(self.repo, 'gitlab', url)


class FinalPullRequest(EpicRepo):

    def test_the_final_pr_is_a_draft_until_every_story_is_done(self):
        flow, _ = self.start()
        self.story(flow, '1', {'a.txt': 'a\n'})
        epicmerge.merge_step(flow, '1')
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

    def test_a_story_that_merges_before_the_save_leaves_the_draft_unpublished(self):
        flow, _ = self.start()
        real = steps.open_pr

        def merged_meanwhile(*args, **kwargs):  # the last merge comes after git_lock is released
            out = real(*args, **kwargs)
            self.set_done(flow, '1', '2', '3')
            return out

        with unittest.mock.patch.object(steps, 'open_pr', merged_meanwhile):
            out = steps.publish_epic(flow)
        info = self.flow_json(flow)
        self.assertEqual((out['draft'], out['flow_done'], info['state']), (True, False, 'active'))
        self.assertIs(info['epic']['published_all'], False)
        self.assertEqual(info['epic']['published_waiting'], ['1', '2', '3'])
        self.assertFalse(flowdone.epic_published(info))
        out = steps.publish_epic(flow)  # the next publish has every story: the request is ready
        info = self.flow_json(flow)
        self.assertEqual((info['epic']['published_all'], out['flow_done']), (True, True))
        self.assertTrue(flowdone.epic_published(info))

    def test_a_reused_draft_becomes_ready_when_every_story_is_done(self):
        flow, _ = self.start()
        draft = {'FAKE_PR_BASE': self.branch, 'FAKE_PR_DRAFT': '1'}
        with unittest.mock.patch.dict(os.environ, draft):
            out = steps.publish_epic(flow)
            self.assertTrue(out['draft'])
            self.assertNotIn(['pr', 'ready', EPIC], self.gh())
            self.set_done(flow, '1', '2', '3')
            with unittest.mock.patch.dict(os.environ, {'FAKE_GH_READY_FAILS': '1'}):
                out = steps.publish_epic(flow)
            self.assertEqual((out['draft'], out['skipped']),
                             (True, 'the pull request stays a draft: not allowed'))
            self.assertTrue(out['flow_done'])  # every story is done and the request exists
            out = steps.publish_epic(flow)
        self.assertEqual((out['draft'], out['skipped']), (False, None))
        self.assertEqual(self.gh()[-1], ['pr', 'ready', 'https://github.com/o/r/pull/7'])

    def test_a_remote_that_cannot_be_read_stops_the_final_pull_request(self):
        flow, _ = self.start()
        self.set_done(flow, '1', '2', '3')
        wt, calls = self.epic_wt(flow), len(self.gh())
        head, away = git(wt, 'rev-parse', EPIC), self.remote.with_name('away.git')
        self.remote.rename(away)
        with self.assertRaisesRegex(flows.FlowError, 'cannot read the branches of origin: check '
                                                     'the network and the login, then publish'):
            steps.publish_epic(flow)
        # nothing is half done: no design move, no commit, no request, no done flow
        self.assertTrue((wt / DESIGN).is_file())
        self.assertEqual((git(wt, 'rev-parse', EPIC), git(wt, 'status', '--porcelain')), (head, ''))
        self.assertEqual(self.gh()[calls:], [])
        info = self.flow_json(flow)
        self.assertEqual((info['state'], info['design']['path'], info['epic'].get('pr')),
                         ('active', DESIGN, None))
        away.rename(self.remote)
        out = steps.publish_epic(flow)
        self.assertEqual((out['pushed'], out['draft'], out['flow_done']), (True, False, True))
        self.assertEqual(self.remote_sha(EPIC), git(wt, 'rev-parse', EPIC))

    def test_a_remote_added_later_does_not_take_the_requests_of_the_epic(self):
        git(self.repo, 'remote', 'rename', 'origin', 'upstream')
        flow, _ = self.start()
        git(self.repo, 'remote', 'add', 'origin', 'https://github.com/other/fork.git')
        self.story(flow, '1', {'a.txt': 'a\n'})
        epicmerge.merge_step(flow, '1')
        self.assertFalse(designstart.start_epic(flow, self.repo / DESIGN)['pushed'])
        self.assertEqual(self.flow_json(flow)['epic']['remote'], 'upstream')
        self.assertTrue(steps.publish_epic(flow)['pr'])
        repos = {c[c.index('--repo') + 1] for c in self.gh() if '--repo' in c}
        self.assertEqual(repos, {'https://github.com/o/r'})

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


class GitLabRequests(unittest.TestCase):
    """The open request of a branch (glab also lists closed and merged ones; gh), a lookup that
    fails, a request from a fork."""

    URL = 'https://gitlab.com/o/r/-/merge_requests/12'

    REPO = ['--repo', 'https://gitlab.com/o/r']

    def glab(self, output, call):
        with unittest.mock.patch.object(common, 'run_quiet', return_value=(0, output)) as run:
            return call(), run.call_args[0][0]

    def test_only_the_open_requests_are_looked_up(self):
        found = [{'web_url': self.URL, 'state': 'opened', 'target_branch': 'master',
                  'draft': True}]
        out, argv = self.glab(json.dumps(found),
                              lambda: publish.open_pr_of('.', 'gitlab', EPIC, 'https://gitlab.com/o/r.git'))
        self.assertEqual(out, {'url': self.URL, 'base': 'master', 'draft': True})
        self.assertEqual(argv, ['glab', 'mr', 'list', '--source-branch', EPIC,
                                '--output', 'json', *self.REPO])
        out, _ = self.glab('[]', lambda: publish.open_pr_of('.', 'gitlab', EPIC, 'https://gitlab.com/o/r.git'))
        self.assertIsNone(out)

    def test_a_request_of_a_fork_is_not_reused(self):
        fork = {'web_url': self.URL + '0', 'state': 'opened', 'target_branch': 'master',
                'source_project_id': 2, 'target_project_id': 1}
        own = dict(fork, web_url=self.URL, source_project_id=1)
        for found, url in (([fork], None), ([fork, own], self.URL)):
            out, _ = self.glab(json.dumps(found),
                               lambda: publish.open_pr_of('.', 'gitlab', EPIC, 'https://gitlab.com/o/r.git'))
            self.assertEqual(out and out['url'], url)

    def test_a_failed_lookup_raises_and_an_empty_list_is_none(self):
        for host, code, output in (('gitlab', 1, 'HTTP 502'), ('gitlab', 0, 'not json'),
                                   ('github', 1, ''), ('github', 0, '{"url": "u"}'),
                                   ('github', None, 'timed out')):
            with self.subTest(host=host, code=code, output=output), \
                    unittest.mock.patch.object(common, 'run_quiet', return_value=(code, output)):
                with self.assertRaisesRegex(publish.PrLookupError, 'cannot look up'):
                    publish.open_pr_of('.', host, EPIC, 'https://gitlab.com/o/r.git')
        out, argv = self.glab('[]', lambda: publish.open_pr_of('.', 'github', EPIC,
                                                               'https://github.com/o/r.git'))
        self.assertIsNone(out)
        self.assertEqual(argv[:6], ['gh', 'pr', 'list', '--head', EPIC, '--state'])

    def test_a_github_request_of_a_fork_is_not_reused(self):
        fork = {'url': 'u0', 'state': 'OPEN', 'baseRefName': 'master', 'isCrossRepository': True}
        own = dict(fork, url='u1', isCrossRepository=False)
        for found, url in (([fork], None), ([fork, own], 'u1')):
            out, _ = self.glab(json.dumps(found), lambda: publish.open_pr_of(
                '.', 'github', EPIC, 'https://github.com/o/r.git'))
            self.assertEqual(out and out['url'], url)

    def test_a_draft_is_made_ready_by_its_number(self):
        out, argv = self.glab('', lambda: publish.mark_ready('.', 'gitlab', self.URL))
        self.assertIsNone(out)
        self.assertEqual(argv, ['glab', 'mr', 'update', '12', '--ready', *self.REPO])


class GitLabCreate(unittest.TestCase):
    """The arguments of a new merge request, as a glab on PATH gets them."""

    URL = 'https://gitlab.com/o/r/-/merge_requests/12'
    BODY = 'The first line.\n\n- "quoted", $HOME, `code` and 50%\n'
    # what glab prints for a new request
    SAYS = f'Creating merge request for feature/x into master in o/r\n\n!12 Add x (feature/x)\n {URL}'

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.args = self.folder / 'args.json'
        fakebin = self.folder / 'bin'
        fakebin.mkdir()
        extra = request_tool(fakebin, 'glab', GLAB_CREATE)
        patcher = unittest.mock.patch.dict(os.environ, {
            'PATH': f"{fakebin}{os.pathsep}{os.environ['PATH']}", 'PYTHONUTF8': '1',
            'FAKE_GLAB_ARGS': str(self.args), 'FAKE_GLAB_SAYS': self.SAYS, **extra})
        patcher.start()
        self.addCleanup(patcher.stop)

    def create(self, url='https://gitlab.com/o/r.git', draft=False, body=BODY):
        """(the result of create_pr, the arguments that glab got)"""
        out = publish.create_pr(str(self.folder), 'gitlab', url, 'feature/x', 'master', 'Add x: é',
                                body, draft)
        return out, json.loads(self.args.read_text(encoding='utf-8'))

    def test_the_arguments_of_a_request_and_of_a_draft(self):
        for draft in (False, True):
            with self.subTest(draft=draft):
                out, argv = self.create(draft=draft)
                self.assertEqual(argv, [
                    'mr', 'create', '--source-branch', 'feature/x', '--target-branch', 'master',
                    '--title', 'Add x: é', '--description', self.BODY, '--yes',
                    *(['--draft'] if draft else []), '--repo', 'https://gitlab.com/o/r'])
                self.assertEqual(out, ({'url': self.URL, 'created': True, 'draft': draft,
                                        'base': 'master'}, None))

    def test_the_repository_of_the_request(self):
        for url, repo in (
                ('https://me:secret@gitlab.example.com:8443/group/sub/r.git',
                 ['--repo', 'https://gitlab.example.com:8443/group/sub/r']),
                (str(self.folder / 'gitlab.git'), [])):  # a folder: glab finds the repository
            with self.subTest(url=url):
                _, argv = self.create(url)
                self.assertEqual(argv[argv.index('--yes') + 1:], repo)
                self.assertNotIn('secret', ' '.join(argv))

    def test_a_request_that_glab_does_not_make(self):
        for says, code in (('ERROR\n409: a request exists already', '1'),
                           ('409: a request exists already', '0'),  # no link: no request
                           (f'{self.URL}\n409: a request exists already', '1')):
            with self.subTest(says=says, code=code), unittest.mock.patch.dict(
                    os.environ, {'FAKE_GLAB_SAYS': says, 'FAKE_GLAB_EXIT': code}):
                self.assertEqual(self.create()[0], (
                    None, 'pull request not created: 409: a request exists already'))


class RewrittenRemotes(EpicRepo):

    def test_the_request_repository_is_the_one_that_git_pushes_to(self):
        git(self.repo, 'remote', 'set-url', 'origin', 'gh:o/r.git')
        git(self.repo, 'config', 'url.git@github.com:.insteadOf', 'gh:')
        self.assertEqual(remotes.git_remote(self.repo), ('origin', 'git@github.com:o/r.git'))
        git(self.repo, 'config', 'url.git@gitlab.com:.pushInsteadOf', 'gh:')
        self.assertEqual(remotes.git_remote(self.repo), ('origin', 'git@gitlab.com:o/r.git'))

    def test_a_second_rewrite_does_not_move_the_branch_check(self):
        other = Path(self.tmp.name) / 'other.git'
        pushed = Path(self.tmp.name) / 'pushed.git'
        for bare in (other, pushed):
            git(self.repo, 'init', '-q', '--bare', str(bare))
        git(self.repo, 'push', '-q', str(pushed), self.branch)
        git(self.repo, 'remote', 'set-url', 'origin', 'alias:repo')
        git(self.repo, 'config', f'url.{pushed}.pushInsteadOf', 'alias:repo')
        git(self.repo, 'config', f'url.{other}.insteadOf', 'alias:repo')
        git(self.repo, 'config', '--add', f'url.{other}.insteadOf', str(pushed))
        self.assertEqual(remotes.remote_sha(self.repo, 'origin', self.branch),
                         git(self.repo, 'rev-parse', self.branch))

    def test_the_branch_check_keeps_the_push_url_out_of_the_command_line(self):
        pushed = Path(self.tmp.name) / 'a=b.git'  # `git -c` splits at the first `=`
        git(self.repo, 'init', '-q', '--bare', str(pushed))
        git(self.repo, 'push', '-q', str(pushed), self.branch)
        git(self.repo, 'remote', 'set-url', '--push', 'origin', str(pushed))
        # a rule of the user for a similar name does not move the check
        git(self.repo, 'config', f'url.{self.remote}.insteadOf', 'autopilot-push-url:')
        real, seen = common.run_quiet, []

        def spy(argv, **kwargs):
            seen.append(argv)
            return real(argv, **kwargs)

        with unittest.mock.patch.object(common, 'run_quiet', side_effect=spy):
            sha = remotes.remote_sha(self.repo, 'origin', self.branch)
        self.assertEqual(sha, git(self.repo, 'rev-parse', self.branch))
        self.assertNotIn('a=b.git', ' '.join(seen[-1]))

    def test_the_ssh_command_of_git_resolves_the_alias(self):
        script = Path(self.tmp.name) / 'my ssh.py'
        script.write_text("import sys\n"
                          "print('hostname ' + ('github.com' if 'work' in sys.argv else 'no'))\n",
                          encoding='utf-8')
        command = shlex.join([Path(sys.executable).as_posix(), script.as_posix(), 'work'])
        git(self.repo, 'config', 'core.sshCommand', command)
        with unittest.mock.patch.dict(os.environ):
            os.environ.pop('GIT_SSH_COMMAND', None)
            self.assertEqual(remotes.repo_url('alias:o/r.git', self.repo),
                             'https://github.com/o/r')
        git(self.repo, 'config', 'core.sshCommand', 'false')
        with unittest.mock.patch.dict(os.environ, {'GIT_SSH_COMMAND': command}):
            self.assertEqual(remotes.repo_url('alias:o/r.git', self.repo),
                             'https://github.com/o/r')

    def test_start_does_not_print_the_credentials_of_a_rewrite(self):
        git(self.repo, 'config', 'url.https://u:secret@host.example/.insteadOf', 'git@github.com:')
        with self.assertRaises(flows.FlowError) as caught:
            steps.publish_access(self.repo)
        self.assertIn('host.example', str(caught.exception))
        self.assertNotIn('secret', str(caught.exception))

    def test_the_branch_check_matches_only_the_exact_ref(self):
        git(self.repo, 'push', '-q', 'origin', f'{self.branch}:refs/heads/x/refs/heads/absent')
        self.assertEqual(remotes.remote_sha(self.repo, 'origin', 'absent'), '')

    def test_the_branch_check_does_not_read_diagnostics(self):
        git(self.repo, 'push', '-q', 'origin', self.branch)
        sha = git(self.repo, 'rev-parse', self.branch)
        with unittest.mock.patch.dict(os.environ, {'GIT_TRACE': '1'}):  # writes to stderr
            self.assertEqual(remotes.remote_sha(self.repo, 'origin', 'absent'), '')
            self.assertEqual(remotes.remote_sha(self.repo, 'origin', self.branch), sha)

    def test_the_remote_branches_are_read_where_the_push_goes(self):
        other = Path(self.tmp.name) / 'fetch.git'
        git(self.repo, 'init', '-q', '--bare', str(other))
        git(self.repo, 'remote', 'set-url', 'origin', str(other))
        git(self.repo, 'remote', 'set-url', '--push', 'origin', 'git@github.com:o/r.git')
        self.assertEqual(remotes.remote_sha(self.repo, 'origin', self.branch),
                         git(self.repo, 'rev-parse', self.branch))


class RepositoryUrls(unittest.TestCase):

    def test_the_repository_of_a_remote_url(self):
        def ssh(argv, **kwargs):
            if argv[0] == 'git':
                return 1, ''  # no core.sshCommand
            alias = argv[-1].split('@')[-1]
            host = {'work': 'github.com', 'lab': 'gitlab.com'}.get(alias, alias)
            return 0, f'user git\nhostname {host}\nport 22'

        with unittest.mock.patch.object(common, 'run_quiet', side_effect=ssh), \
                unittest.mock.patch.dict(os.environ, {'GIT_SSH_COMMAND': ''}):
            for url, repo in (
                    ('https://u@github.com/o/r.git', 'https://github.com/o/r'),
                    ('https://git.example.com:8443/g/sub/r', 'https://git.example.com:8443/g/sub/r'),
                    ('git@work:o/r.git', 'https://github.com/o/r'),
                    ('ssh://git@ssh.github.com:443/o/r.git', 'https://github.com/o/r'),
                    ('/local/github/r.git', None), ('C:/github/r.git', None),
                    ('file:///github/o/r.git', None)):
                with self.subTest(url=url):
                    self.assertEqual(remotes.repo_url(url), repo)
            self.assertEqual(remotes.remote_host('git@work:team/repo.git'), 'github')
            self.assertIsNone(remotes.remote_host('git@elsewhere:team/repo.git'))
            # the project path never selects the tool
            self.assertEqual(remotes.remote_host('git@lab:team/github-migration.git'), 'gitlab')
            self.assertIsNone(remotes.remote_host('https://example.com/github/gitlab.git'))

    def test_ssh_resolves_the_destination_that_git_uses(self):
        with unittest.mock.patch.object(common, 'run_quiet', return_value=(1, '')) as run, \
                unittest.mock.patch.dict(os.environ, {'GIT_SSH_COMMAND': '', 'GIT_SSH': ''}):
            for url, tail in (('git@work:o/r.git', ['--', 'git@work']),
                              ('work:o/r.git', ['--', 'work']),
                              ('ssh://git@work:2222/o/r.git', ['-p', '2222', '--', 'git@work'])):
                with self.subTest(url=url):
                    remotes.repo_url(url)
                    self.assertEqual(run.call_args[0][0], ['ssh', '-G', *tail])

    def test_an_ssh_url_is_decoded_as_git_decodes_it(self):
        with unittest.mock.patch.object(common, 'run_quiet', return_value=(1, '')) as run, \
                unittest.mock.patch.dict(os.environ, {'GIT_SSH_COMMAND': '', 'GIT_SSH': ''}):
            for url, tail, repo in (
                    ('ssh://g%69t@Work/o%2Dx/r.git', ['--', 'git@Work'], 'https://Work/o-x/r'),
                    ('ssh://git@w%6Frk:22%32/o/r', ['-p', '222', '--', 'git@work'],
                     'https://work/o/r'),
                    ('ssh://git@[fe80::1]:22/o/r', ['-p', '22', '--', 'git@fe80::1'],
                     'https://[fe80::1]/o/r'),
                    ('g%69t@Work:o/r.git', ['--', 'g%69t@Work'], 'https://Work/o/r')):
                with self.subTest(url=url):
                    self.assertEqual(remotes.repo_url(url), repo)
                    self.assertEqual(run.call_args[0][0], ['ssh', '-G', *tail])

    def test_a_bracketed_host_of_a_short_ssh_url(self):
        with unittest.mock.patch.object(common, 'run_quiet', return_value=(1, '')) as run, \
                unittest.mock.patch.dict(os.environ, {'GIT_SSH_COMMAND': '', 'GIT_SSH': ''}):
            v6 = 'https://[2001:db8::1]/o/r'
            for url, tail, repo in (
                    ('git@[2001:db8::1]:o/r.git', ['--', 'git@2001:db8::1'], v6),
                    ('[git@2001:db8::1]:o/r.git', ['--', 'git@2001:db8::1'], v6),
                    ('[2001:db8::1]:o/r.git', ['--', '2001:db8::1'], v6),
                    ('[git@work:2222]:o/r.git', ['-p', '2222', '--', 'git@work'],
                     'https://work/o/r'),
                    ('ssh://git@[2001:db8::1]/o/r.git', ['--', 'git@2001:db8::1'], v6)):
                with self.subTest(url=url):
                    self.assertEqual(remotes.repo_url(url), repo)
                    self.assertEqual(run.call_args[0][0], ['ssh', '-G', *tail])
            self.assertEqual(remotes.repo_url('https://[2001:db8::1]:8443/o/r'),
                             'https://[2001:db8::1]:8443/o/r')

    def test_the_address_of_a_network_check_is_the_one_that_git_connects_to(self):
        config = 'user git\nhostname lab.corp\nport 2200'
        with unittest.mock.patch.object(common, 'run_quiet') as run, \
                unittest.mock.patch.dict(os.environ, {'GIT_SSH_COMMAND': '', 'GIT_SSH': ''}):
            for ssh, url, address in (
                    ((1, ''), 'http://u:secret@lab.corp/g/r.git', 'http://lab.corp'),
                    ((1, ''), 'https://lab.corp:8443/g/r.git', 'https://lab.corp:8443'),
                    ((1, ''), 'ssh://git@lab.corp:2222/g/r.git', 'ssh://lab.corp:2222'),
                    ((1, ''), 'git@lab.corp:g/r.git', 'ssh://lab.corp:22'),
                    ((1, ''), 'git@[2001:db8::1]:g/r.git', 'ssh://[2001:db8::1]:22'),
                    ((0, config), 'git@work:g/r.git', 'ssh://lab.corp:2200'),
                    ((0, 'hostname ssh.github.com\nport 443'), 'git@github.com:o/r.git',
                     'ssh://ssh.github.com:443'),
                    ((1, ''), '/local/r.git', None), ((1, ''), 'C:/r.git', None),
                    ((1, ''), 'file:///g/r.git', None), ((1, ''), None, None)):
                with self.subTest(url=url, ssh=ssh):
                    run.return_value = ssh
                    self.assertEqual(remotes.connect_url(url), address)
                    if address:
                        self.assertIsNotNone(netwait.address(address))

    def test_an_output_to_parse_has_no_diagnostics(self):
        argv = [sys.executable, '-c', "import sys; print('out'); print('note', file=sys.stderr)"]
        self.assertEqual(common.run_quiet(argv, stderr=False), (0, 'out'))
        self.assertIn('note', common.run_quiet(argv)[1])

        def gh(argv, stderr=True, **kwargs):
            found = json.dumps([{'url': 'u', 'state': 'OPEN', 'baseRefName': 'b'}])
            return 0, found + ('\nA new release of gh is available' if stderr else '')

        with unittest.mock.patch.object(common, 'run_quiet', side_effect=gh):
            self.assertEqual(publish.open_pr_of('.', 'github', EPIC, 'https://github.com/o/r'),
                             {'url': 'u', 'base': 'b', 'draft': False})

    def test_a_url_in_a_message_has_no_credentials(self):
        for url, safe in (
                ('https://oauth2:secret@host.example/o/r.git', 'https://host.example/o/r.git'),
                ('https://secret@host.example/o/r.git?token=secret', 'https://host.example/o/r.git'),
                ('hg::https://u:p@ss@host.example/r', 'hg::https://host.example/r'),
                ('git@host.example:o/r.git', 'git@host.example:o/r.git')):
            with self.subTest(url=url):
                self.assertEqual(remotes.safe_url(url), safe)
        _, skipped = publish.open_pr('.', 'https://u:secret@host.example/o/r.git', 'b', 'main',
                                     't', 'b', False)
        self.assertNotIn('secret', skipped)


if __name__ == '__main__':
    unittest.main()
