"""Autopilot 2: the integration branch epic/<slug>, story worktrees, merges and the final PR."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_autopilot import fake_ssh, python_tool  # noqa: E402
from test_autopilot_design import COMPLETE  # noqa: E402
from test_autopilot_flows import DESIGN, FlowRepo, git  # noqa: E402
from autopilot_driver import (  # noqa: E402
    cleanup, common, designstart, epicmerge, flows, netwait, publish, remotes, steps)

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


class Merge(EpicRepo):

    def interrupt(self, flow, point):
        with unittest.mock.patch.object(epicmerge, point, side_effect=Interrupted):
            with self.assertRaises(Interrupted):
                epicmerge.merge_step(flow, '1')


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


class GitLabRequests(unittest.TestCase):
    """The open request of a branch (glab also lists closed and merged ones; gh), a lookup that
    fails, a request from a fork."""

    URL = 'https://gitlab.com/o/r/-/merge_requests/12'

    REPO = ['--repo', 'https://gitlab.com/o/r']

    def glab(self, output, call):
        with unittest.mock.patch.object(common, 'run_quiet', return_value=(0, output)) as run:
            return call(), run.call_args[0][0]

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


class RewrittenRemotes(EpicRepo):

    def test_start_does_not_print_the_credentials_of_a_rewrite(self):
        git(self.repo, 'config', 'url.https://u:secret@host.example/.insteadOf', 'git@github.com:')
        with self.assertRaises(flows.FlowError) as caught:
            steps.publish_access(self.repo)
        self.assertIn('host.example', str(caught.exception))
        self.assertNotIn('secret', str(caught.exception))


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
