"""The scenario of Story 12 with real Git: the conductor takes an epic from its ready stories to the
epic pull request and the end of the flow, with no worker and no chat.

The driver code is real: `design start`, the story worktrees, the plan and run sessions under their
supervisors, `publish.publish_run`, `epicmerge.merge_step`, the cleanup, the decision sessions and
`steps.publish_epic`. The repository, its bare remote and the worktrees are real too. Only these
programs are fakes:

    ralphex   writes the plan of a story, and a run writes the files of FAKE_WORK and commits them
    claude    the decision model: it reads its job file, then fixes, publishes and merges with the
              commands that the job names
    gh        keeps the requests in a file. Its check reads the pushed commit in the bare remote:
              each Python file of src/ must compile
    ssh       serves the bare remote for `git@github.com:o/r.git` (the fixture EpicRepo), so
              `remotes.remote_host` finds GitHub with no patch

Note: a check passes after a failure only when a new commit is on the remote, so the second result
of a failed check shows a real fix and a real second publish.

The test makes the passes of the conductor (`Conductor.step`) in this process. The real conductor
process is in test_autopilot_conductor_kill, and the unit tests of the end stages are in
test_autopilot_conductor_end. No program of this computer with the name gh, glab, claude or codex is
on the PATH of these tests.

It starts real processes and makes real repositories, so the file is in INTEGRATION of
scripts/run_tests.py.
"""
import functools
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402  (the state mirror and the watchdog are off in tests)
from autopilot_driver import (  # noqa: E402
    ciwait, common, conductci, conductend, conductor, conductrec, decide, decidejob, epicmerge,
    flows, flowtext, jobs, publish, questions, sessions, steps, wake)
from test_autopilot import python_tool  # noqa: E402
from test_autopilot_design import COMPLETE  # noqa: E402
from test_autopilot_e2e import EndToEnd  # noqa: E402  (it has no test of its own)
from test_autopilot_flows import DESIGN, DRIVER, git  # noqa: E402
from test_autopilot_steps import EPIC, FAKE_PRS, GH, request_tool  # noqa: E402

WAIT_S = 600  # for all passes of one test: a busy machine needs minutes for its processes
CHAIN = re.sub(r'### Story 1 .*?(?=## 5\.)', '''### Story 1 — Crawler catalog
**Depends on:** none

- **Done when:** the crawler reads its channels from the database.

### Story 2 — Digest setups
**Depends on:** 1

- **Done when:** the seeded setup holds every current source.

''', COMPLETE, flags=re.S)  # B (2) needs A (1)
PARALLEL = CHAIN.replace('**Depends on:** 1\n', '**Depends on:** none\n')
CATALOG = {'src/catalog.py': "CHANNELS = ['news']\n"}
SETUPS = {'src/setups.py': 'def setups():\n    return 1\n'}
BROKEN = {'src/setups.py': 'def setups(:\n    return 1\n'}  # the check of the fake gh fails

RUNNER = '''\
import json, os, re, subprocess, sys
from pathlib import Path
args = [a for a in sys.argv[1:] if a != '--no-color']
if args == ['--version']:
    print('ralphex v1.7.0-windows.8')
    sys.exit(0)
work = json.loads(Path(os.environ['FAKE_WORK']).read_text(encoding='utf-8'))
if args[0] == '--plan':
    sid = re.match(r'Story (\\w+) ', args[1]).group(1)
    plan = Path('docs/plans', f'20261210-story-{sid}.md')
    plan.parent.mkdir(parents=True, exist_ok=True)
    plan.write_text(f'# Plan: Story {sid}\\n\\n### Task 1: Write the code\\n\\n'
                    + ''.join(f'- [ ] write {name}\\n' for name in work[sid]))
    print(f'plan creation completed in 1s, created {plan.as_posix()}')
    sys.exit(0)
plan = Path(args[0])
sid = plan.stem.rsplit('-', 1)[1]
print('--- task iteration 1 ---', flush=True)
for name, text in work[sid].items():
    Path(name).parent.mkdir(parents=True, exist_ok=True)
    Path(name).write_text(text)
plan.write_text(plan.read_text().replace('- [ ]', '- [x]'))
subprocess.run(['git', 'add', '-A'], check=True, capture_output=True)
subprocess.run(['git', 'commit', '-qm', f'Task 1: story {sid}'], check=True, capture_output=True)
'''
MODEL = '''\
import json, os, re, subprocess, sys
from pathlib import Path
if '--version' in sys.argv:
    print('cli 0.169.0')
    sys.exit(0)
if 'auth' in sys.argv:
    print(json.dumps({'loggedIn': True}))
    sys.exit(0)


def find(pattern, text):
    return re.search(pattern, text, re.M).groups()


def git(*argv, check=True):
    subprocess.run(['git', *argv], check=check, capture_output=True)


def ap(words, cwd=None):
    res = subprocess.run([*driver, *words.split()], cwd=cwd, capture_output=True, text=True,
                         encoding='utf-8')
    log['commands'].append([words.split()[0], res.returncode,
                            json.loads(res.stdout.strip().splitlines()[-1])])


[path] = find('job file (.+) and do exactly', ' '.join(sys.argv))
job = Path(path).read_text(encoding='utf-8')
[event] = find('^- event: (.+)$', job)
driver = find('^- `"(.+?)" "(.+?)" flow status`$', job)
log = {'event': event, 'cwd': os.getcwd(), 'commands': []}
if event == 'ci-failed':
    for file in Path('src').glob('*.py'):
        file.write_text(file.read_text().replace('(:', '():'))
    git('commit', '-qam', 'fix: the syntax of the setups')
else:
    [branch] = find(r'^Merge (\\S+) into the story branch', job)
    git('merge', branch, check=False)
    for name in re.findall(r'^- (src/\\S+)$', job, re.M):  # keep the work of both stories
        lines = Path(name).read_text().splitlines(keepends=True)
        Path(name).write_text(''.join(
            line for line in lines if not line.startswith(('<<<<<<<', '=======', '>>>>>>>'))))
        git('add', name)
    git('commit', '-q', '--no-edit')
ap(*find(r'AP (publish \\S+ --step \\S+)\\.$', job))
if event == 'merge-conflict':
    folder, words = find(r'^Then go to (.+) and merge the story: AP (design merge .+)\\.$', job)
    ap(words, folder)
with open(os.environ['FAKE_MODEL_CALLS'], 'a', encoding='utf-8') as f:
    f.write(json.dumps(log) + '\\n')
[result] = find('Write exactly one JSON object to `(.+)`:$', job)
Path(result).write_text(json.dumps({'outcome': 'fixed', 'summary': 'fixed and published'}))
'''
# the fake gh of test_autopilot_steps, and its check: `pr view URL --json state,statusCheckRollup`
CHECKED_GH = FAKE_PRS + '''
import subprocess


def check(head):
    """(commit, verdict): each Python file of src/ in the pushed commit of head must compile."""
    def git(*argv):
        return subprocess.run(['git', '--git-dir', os.environ['FAKE_REMOTE'], *argv], check=True,
                              capture_output=True, text=True, encoding='utf-8').stdout
    sha, verdict = git('rev-parse', f'refs/heads/{head}').strip(), 'SUCCESS'
    for name in git('ls-tree', '-r', '--name-only', sha, 'src/').split():
        try:
            compile(git('show', f'{sha}:{name}'), name, 'exec')
        except SyntaxError:
            verdict = 'FAILURE'
    return sha, verdict


if args[:2] == ['pr', 'view'] and 'statusCheckRollup' in args[-1]:
    [pr] = [p for p in prs if p['url'] == args[2]]
    sha, verdict = check(pr['head'])
    with open(os.environ['FAKE_CI_CALLS'], 'a') as f:
        f.write(json.dumps([args[2], sha, verdict]) + '\\n')
    print(json.dumps({'state': pr['state'].upper(), 'statusCheckRollup': [
        {'name': 'compile', 'status': 'COMPLETED', 'conclusion': verdict}]}))
    sys.exit(0)
''' + GH[len(FAKE_PRS):]


class Killed(BaseException):
    """A kill of the conductor at one point (no `except Exception` catches it)."""


@functools.lru_cache(maxsize=None)
def tool_path():
    """The PATH of this computer with no request tool and no model CLI: no real one can start."""
    path = os.environ['PATH']
    for name in ('gh', 'glab', 'claude', 'codex'):
        path = autopilot_fence.path_without(name, path)
    return path


def lines(path):
    """The JSON lines that a fake program wrote."""
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()] \
        if path.exists() else []


class EndGitCase(EndToEnd):
    """The repository of EndToEnd (bare remote, fake ssh), `driver_steps = on`, the fake programs
    of this file and a conductor object of this process."""

    def setUp(self):
        patcher = mock.patch.dict(os.environ, {'PATH': tool_path()})
        patcher.start()
        self.addCleanup(patcher.stop)
        super().setUp()
        base = Path(self.tmp.name)
        Path(self.env['AUTOPILOT_CLI']).write_text(f'#!{sys.executable}\n' + RUNNER,
                                                   encoding='utf-8')
        python_tool(base / 'model-clis' / 'claude', MODEL)
        request_tool(base / 'bin', 'gh', CHECKED_GH)
        Path(self.env['AUTOPILOT_CONFIG']).write_text('driver_steps = on\n', encoding='utf-8')
        self.work_file, self.ci_calls = base / 'work.json', base / 'ci.jsonl'
        self.model_calls = base / 'model.jsonl'
        self.env.update(FAKE_WORK=str(self.work_file), FAKE_CI_CALLS=str(self.ci_calls),
                        FAKE_MODEL_CALLS=str(self.model_calls), FAKE_REMOTE=str(self.remote),
                        FAKE_PR_STATE=str(base / 'prs.json'))
        del self.env[conductend.SWITCH]  # the end stages are on
        self.procs, self.deliver = [], mock.Mock()
        real = jobs.launch_job

        def launch_job(*args, **kwargs):  # keep the handle: the supervisor is a child of the test
            job = real(*args, **kwargs)
            self.procs.append(job.proc)
            return job
        for patcher in (
                # the conductor of this process has the environment of the driver commands
                mock.patch.dict(os.environ, self.env, clear=True),
                mock.patch.object(jobs, 'launch_job', launch_job),
                mock.patch.object(ciwait, 'POLL_S', 0),       # each pass makes a lookup
                mock.patch.object(wake, 'deliver', self.deliver),
                mock.patch.object(sys, 'stdout', io.StringIO())):  # the log of the conductor
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(self.end_sessions)
        for name in ('gh', 'claude', 'codex'):  # a real one costs money or writes to GitHub
            self.assertTrue(Path(shutil.which(name)).is_relative_to(base), name)

    def end_sessions(self):
        """Stop what a failed test left, then wait for each supervisor: it writes into the folder
        that the test removes."""
        for sdir in (self.state / 'sessions').glob('*'):
            if (common.read_json(sdir / 'state.json', {}) or {}).get('status') \
                    not in sessions.ENDED:
                self.ap('stop', sdir.name, ok=False)
        for proc in self.procs:
            proc.wait(timeout=60)

    # the conductor ------------------------------------------------------------------------------

    def begin(self, work, epic=CHAIN):
        """The flow after a real `design start`. work: {story: {file: text}}, what the runner
        writes for each story."""
        self.work_file.write_text(json.dumps(work), encoding='utf-8')
        self.flow, _ = self.start(epic)
        self.epic = self.epic_wt(self.flow)
        conductrec.update(self.flow, pid=os.getpid(), token=common.own_token(), state='running',
                          stage='stories', step='stories')
        self.conductor = None
        self.new_conductor()

    def new_conductor(self):
        if self.conductor:
            self.conductor.leases.close()
        self.conductor = conductor.Conductor(self.flow, 'test')
        self.addCleanup(self.conductor.leases.close)

    def passes(self, test=lambda: False):
        """The passes of the conductor until test() is true (None) or the conductor ends (its
        result). A new conductor follows each kill."""
        end = time.monotonic() + WAIT_S
        while time.monotonic() < end:
            try:
                out = self.conductor.step()
            except Killed:
                self.new_conductor()
                continue
            if out is not None or test():
                return out
            time.sleep(0.1)
        self.fail(f'the end did not come in {WAIT_S} s: {self.record()}')

    def record(self):
        return conductrec.read(self.flow)

    def story_record(self, sid):
        return conductrec.story(self.record(), sid)

    def step_info(self, sid):
        return self.flow_json(self.flow)['steps'][sid]

    def notes(self):
        entries = common.read_jsonl(common.flow_dir(self.flow) / 'decisions.jsonl')
        return [e['text'] for e in entries if e.get('kind') == 'note']

    def decisions(self):
        """(event, story, state, outcome, starts) of each decision of the flow."""
        root = decide.decisions_dir(self.flow)
        found = [common.read_json(d / 'decision.json') for d in sorted(root.iterdir())
                 if decide.ID_RE.fullmatch(d.name)] if root.is_dir() else []
        return [(r['event'], r['story'], r['state'], r['outcome'], len(r['starts']))
                for r in found]

    # what the end stages left -------------------------------------------------------------------

    def creates(self):
        """(head, base, draft) of each `gh pr create`."""
        return [(c[c.index('--head') + 1], c[c.index('--base') + 1], '--draft' in c)
                for c in self.gh() if c[:2] == ['pr', 'create']]

    def epic_log(self, *options):
        """The subjects of the first-parent line of the integration branch, the oldest first."""
        return git(self.epic, 'log', '--first-parent', '--reverse', '--format=%s', *options,
                   EPIC).splitlines()

    def assert_story_ended(self, sid):
        """The story is merged and published, and its worktree and its branches are gone."""
        step = self.step_info(sid)
        self.assertEqual((step['state'], self.story_record(sid)['stage']), ('done', 'ended'))
        self.assertTrue(step['cleaned'], step)
        self.assertFalse(Path(step['worktree']).exists())
        self.assertIsNone(self.remote_sha(step['branch']))
        self.assertEqual(git(self.repo, 'branch', '--list', step['branch']), '')
        git(self.epic, 'merge-base', '--is-ancestor', step['published_sha'], EPIC)

    def assert_flow_done(self):
        """The flow ended: its work is on the remote, and no worker, chat or question was needed.
        `flow next` ends with `FLOW done`."""
        info = self.flow_json(self.flow)
        self.assertEqual(info['state'], flows.DONE)
        self.assertEqual(set(info['workers']), {'driver'})
        self.deliver.assert_not_called()
        self.assertEqual(self.remote_sha(EPIC), git(self.epic, 'rev-parse', EPIC))
        moved = f'docs/designs/completed/{Path(DESIGN).name}'
        self.assertEqual(info['design']['path'], moved)
        self.assertIn(moved, git(self.epic, 'ls-tree', '-r', '--name-only', EPIC).splitlines())
        res = subprocess.run([sys.executable, str(DRIVER), 'flow', 'next', '--flow', self.flow,
                              '--timeout', '5'], cwd=self.repo, env=self.env, capture_output=True,
                             text=True, encoding='utf-8', timeout=60)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout.strip().splitlines()[-1], flowtext.FLOW_DONE)


class Scenario(EndGitCase):
    """"Done when" of Story 12: from the ready stories to `FLOW done`."""

    def test_two_stories_with_a_ci_fix_reach_the_epic_pull_request(self):
        self.begin({'1': CATALOG, '2': BROKEN})
        self.passes(lambda: self.step_info('1')['state'] == 'done')
        self.assertEqual((self.step_info('2')['state'], self.decisions()), ('queued', []))
        out = self.passes()
        self.assertEqual(out, {'flow': self.flow, 'conductor': 'done'})
        self.assertEqual(self.record()['state'], 'done')
        one, two = self.step_info('1'), self.step_info('2')
        # story 2 started from the merge of story 1
        git(self.epic, 'merge-base', '--is-ancestor', one['merged_sha'], two['forked_from'])
        # one request for each story into the integration branch, then the one of the epic
        self.assertEqual(self.creates(), [
            (one['branch'], EPIC, False), (two['branch'], EPIC, False),
            (EPIC, self.branch, False)])
        # the check of story 2 failed once, and a new commit on the remote passed it
        checks = lines(self.ci_calls)
        self.assertEqual(dict((url, verdict) for url, _, verdict in checks),
                         {one['pr']: 'SUCCESS', two['pr']: 'SUCCESS'})
        [broken] = {sha for _, sha, verdict in checks if verdict == 'FAILURE'}
        self.assertNotEqual(broken, two['published_sha'])
        self.assertEqual(git(self.epic, 'rev-parse', f"{two['published_sha']}^"), broken)
        self.assertEqual(self.decisions(), [('ci-failed', '2', 'settled', 'fixed', 1)])
        [call] = lines(self.model_calls)
        self.assertEqual(Path(call['cwd']).resolve(), Path(two['worktree']).resolve())
        [(command, code, published)] = call['commands']
        self.assertEqual((command, code, published['pr']['created'], published['pr']['url']),
                         ('publish', 0, False, two['pr']))
        # one merge and one table commit for each story, then the design in its completed folder
        self.assertEqual(self.epic_log('-5')[:4], [
            f"Merge story 1: Crawler catalog ({one['pr']})", 'docs(epic): story 1 done',
            f"Merge story 2: Digest setups ({two['pr']})", 'docs(epic): story 2 done'])
        self.assertEqual((self.epic / 'src/setups.py').read_text(encoding='utf-8'),
                         SETUPS['src/setups.py'])
        self.assert_story_ended('1')
        self.assert_story_ended('2')
        # the text of the epic pull request comes from the driver: the goal and the story table
        create = [c for c in self.gh() if c[:2] == ['pr', 'create']][-1]
        body = create[create.index('--body') + 1]
        self.assertIn('Every user gets their own digests.', body)
        for sid, step in (('1', one), ('2', two)):
            self.assertIn(f"| {sid} | {step['title']} | done | {step['pr']} | "
                          f"{step['merged_sha'][:12]} |", body)
        epic = self.flow_json(self.flow)['epic']
        self.assertEqual(self.record()['epic'], {'pr': epic['pr'], 'ask': None})
        self.assertEqual(flows.flow_questions(self.flow), [])
        self.assert_flow_done()

    def test_a_conflict_of_two_stories_gets_its_decision_and_merges(self):
        sources = {sid: {'src/sources.py': f"{name} = ['{name.lower()}']\n"}
                   for sid, name in (('1', 'RSS'), ('2', 'TELEGRAM'))}
        self.begin(sources, PARALLEL)
        out = self.passes()
        self.assertEqual(out, {'flow': self.flow, 'conductor': 'done'})
        # the story that merged second has the conflict: each of the two can be the second one
        [(event, sid, state, outcome, starts)] = self.decisions()
        self.assertEqual((event, state, outcome, starts),
                         ('merge-conflict', 'settled', 'fixed', 1))
        other = {'1': '2', '2': '1'}[sid]
        history = [(h['from'], h['to']) for h in self.step_info(sid)['history']]
        self.assertEqual(history[-4:], [('running', 'merging'), ('merging', 'blocked'),
                                        ('blocked', 'merging'), ('merging', 'done')])
        self.assertNotIn('blocked', [h['to'] for h in self.step_info(other)['history']])
        [call] = lines(self.model_calls)
        self.assertEqual([(command, code) for command, code, _ in call['commands']],
                         [('publish', 0), ('design', 0)])
        merged = call['commands'][1][2]
        self.assertEqual((merged['merged'], merged['state']), (True, 'done'))
        # its live session kept the story worktree, and the conductor removed it after the end
        self.assertIn('a live session works in it', ' '.join(merged['cleanup']['kept']))
        self.assertEqual([s.split(':')[0] for s in self.epic_log('-5')[:4]],
                         [f'Merge story {other}', 'docs(epic)', f'Merge story {sid}', 'docs(epic)'])
        text = (self.epic / 'src/sources.py').read_text(encoding='utf-8')
        self.assertEqual(sorted(text.splitlines()), ["RSS = ['rss']", "TELEGRAM = ['telegram']"])
        self.assertEqual((len(self.creates()), self.creates()[-1]),
                         (3, (EPIC, self.branch, False)))
        self.assert_story_ended('1')
        self.assert_story_ended('2')
        self.assertEqual(flows.flow_questions(self.flow), [])
        self.assert_flow_done()

    def test_a_request_that_the_user_merges_on_the_host_holds_no_story(self):
        self.begin({'1': CATALOG, '2': SETUPS})
        self.passes(lambda: self.story_record('1')['stage'] == 'ci')
        branch, clone = self.step_info('1')['branch'], Path(self.tmp.name) / 'user'
        git(self.tmp.name, 'clone', '-q', '-b', EPIC, str(self.remote), str(clone))
        git(clone, 'merge', '-q', '--no-ff', '-m', 'Merge pull request #11', f'origin/{branch}')
        git(clone, 'push', '-q', 'origin', EPIC)  # the host keeps the branch of the story
        requests = Path(self.env['FAKE_PR_STATE'])
        requests.write_text(requests.read_text(encoding='utf-8').replace('"open"', '"merged"'),
                            encoding='utf-8')
        self.assertEqual(self.passes(), {'flow': self.flow, 'conductor': 'done'})
        self.assertEqual(self.story_record('1')['ci']['checks']['result'], 'merged')
        self.assertEqual([s.split(' (')[0] for s in self.epic_log('-5')[:4]], [
            'Merge pull request #11', 'docs(epic): story 1 done',
            'Merge story 2: Digest setups', 'docs(epic): story 2 done'])
        for sid in ('1', '2'):
            self.assert_story_ended(sid)
        self.assertEqual((self.decisions(), flows.flow_questions(self.flow)), ([], []))
        self.assert_flow_done()

    def test_a_conflict_that_the_user_merges_on_the_host_holds_no_story(self):
        self.begin({sid: {'src/sources.py': f"{name} = ['{name.lower()}']\n"}
                    for sid, name in (('1', 'RSS'), ('2', 'TELEGRAM'))}, PARALLEL)

        def asked():
            return [sid for sid, story in (self.record().get('stories') or {}).items()
                    if (story.get('ask') or {}).get('why') == conductend.MERGE]
        with mock.patch.object(decidejob, 'MAX_FLOW_STARTS', 0):  # the user resolves it
            self.assertIsNone(self.passes(asked))
        [sid] = asked()
        branch, clone = self.step_info(sid)['branch'], Path(self.tmp.name) / 'user'
        git(self.tmp.name, 'clone', '-q', '-b', branch, str(self.remote), str(clone))
        git(clone, 'merge', '-q', '-X', 'ours', '-m', 'resolve the conflict', f'origin/{EPIC}')
        git(clone, 'switch', '-q', EPIC)
        git(clone, 'merge', '-q', '--no-ff', '-m', 'Merge pull request #12', branch)
        git(clone, 'push', '-q', 'origin', EPIC, branch)  # the host keeps the branch of the story
        [q] = flows.flow_questions(self.flow)
        questions.answer(q['qid'], choice=q['options'].index(conductend.TRY_AGAIN) + 1)
        self.assertEqual(self.passes(), {'flow': self.flow, 'conductor': 'done'})
        self.assertEqual([s.split(' (')[0] for s in self.epic_log('-4')[1:3]], [
            'Merge pull request #12', f'docs(epic): story {sid} done'])
        for story in ('1', '2'):
            self.assert_story_ended(story)
        self.assertEqual(len(self.creates()), 3)  # no second request for the story
        self.assertEqual((self.decisions(), len(flows.flow_questions(self.flow))), ([], 1))
        self.assert_flow_done()

    def test_no_gh_merges_with_no_ci_wait(self):
        self.begin({'1': CATALOG, '2': BROKEN})  # nobody reads a check, so the fault stays
        # `design start` refuses a repository with no gh (`steps.publish_access`): it goes after it
        for path in (Path(self.tmp.name) / 'bin').glob('gh*'):
            path.unlink()
        self.calls.unlink()
        self.assertIsNone(self.passes(lambda: (self.record()['epic'] or {}).get('ask')))
        for sid in ('1', '2'):
            step = self.step_info(sid)
            self.assertEqual((step.get('pr'), step['pr_skipped']), (None, publish.NO_TOOL))
            self.assertIsNone(self.story_record(sid)['ci'])
            self.assertIn(f'story {sid} goes on with no CI wait', self.notes())
            self.assert_story_ended(sid)
        self.assertEqual(self.epic_log('-5')[:4], [
            'Merge story 1: Crawler catalog', 'docs(epic): story 1 done',
            'Merge story 2: Digest setups', 'docs(epic): story 2 done'])
        self.assertEqual((self.gh(), lines(self.ci_calls), self.decisions()), ([], [], []))
        # the epic is on the remote, and the user decides about its pull request
        [q] = flows.flow_questions(self.flow)
        self.assertEqual(q['options'], [conductend.FINISH, conductend.TRY_AGAIN])
        self.assertEqual(self.flow_json(self.flow)['state'], 'active')
        questions.answer(q['qid'], choice=1)
        self.assertEqual(self.passes(), {'flow': self.flow, 'conductor': 'done'})
        self.assert_flow_done()


class KilledWithRealGit(EndGitCase):
    """A kill in each end stage, at a point that no journal and no record knows yet. The next
    conductor goes on with the real state of Git and of the host."""

    def kill_after(self, target, name):
        """The first call of target.name does its whole effect, and then a kill comes."""
        real = getattr(target, name)

        def call(*args, **kwargs):
            out = real(*args, **kwargs)
            if name not in self.kills:
                self.kills.append(name)
                raise Killed(name)
            return out
        patcher = mock.patch.object(target, name, call)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_kill_in_each_end_stage_publishes_and_merges_once(self):
        self.kills = []
        for target, name in (
                (publish, 'create_pr'),       # the request of story 1 is open
                (publish, 'publish_run'),     # the publish is complete
                (conductci, 'poll'),          # the checks have a result
                (epicmerge, 'merge_commit'),  # the merge commit is in the integration branch
                (epicmerge, 'push_branch'),   # the merge is on the remote
                (epicmerge, 'merge_step'),    # the story is done
                (steps, 'open_pr')):          # the request of the epic is open
            self.kill_after(target, name)
        self.begin({'1': CATALOG, '2': SETUPS})
        out = self.passes()
        self.assertEqual(out, {'flow': self.flow, 'conductor': 'done'})
        self.assertEqual(self.kills, ['create_pr', 'publish_run', 'poll', 'merge_commit',
                                      'push_branch', 'merge_step', 'open_pr'])
        one, two = self.step_info('1'), self.step_info('2')
        self.assertEqual(self.creates(), [
            (one['branch'], EPIC, False), (two['branch'], EPIC, False),
            (EPIC, self.branch, False)])
        self.assertEqual(self.epic_log('-5')[:4], [
            f"Merge story 1: Crawler catalog ({one['pr']})", 'docs(epic): story 1 done',
            f"Merge story 2: Digest setups ({two['pr']})", 'docs(epic): story 2 done'])
        for sid in ('1', '2'):
            self.assert_story_ended(sid)
            done = [h for h in self.step_info(sid)['history'] if h['to'] == 'done']
            self.assertEqual(len(done), 1)
        self.assertEqual((self.decisions(), flows.flow_questions(self.flow)), ([], []))
        self.assert_flow_done()


if __name__ == '__main__':
    unittest.main()
