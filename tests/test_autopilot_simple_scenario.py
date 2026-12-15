"""The scenario of Stories 15 and 14: a SIMPLE flow goes from `flow start` to its pull request on
the driver, with no subagent and no chat. The driver runs the steps by default (Story 14): no test
writes the key `driver_steps`, only the class `KeyOff` writes `off`.

Each step is a real driver command or a real process: `AP flow start` starts the detached conductor
(`AUTOPILOT_LAUNCH_METHOD=popen`), and the conductor starts the plan session, the decision models
and the run under their supervisors. The test is the user only: it answers the questions of the flow
with `AP question answer`. The repository, its bare remote and the worktrees are real Git. Only
these programs are fakes:

    ralphex   `--plan` asks one planner question, shows a draft and writes the plan. A run makes its
              branch, does each task, archives the plan and commits. FAKE_VERSION is its version.
              With FAKE_REPLY a run first asks for free text (a prompt with no safe answer) and
              writes the answer into that file
    claude    the decision model: it answers the planner question (choice 2) of a plan or design
              session, or adds a task for `Revise the plan`, as its job file says
    gh        keeps the requests in a file (test_autopilot_steps)
    ssh       serves the bare remote for `git@github.com:o/r.git` (the fixture EpicRepo)

Note: no program of this computer with the name gh, glab, claude, codex or agrouter is on the PATH
of these tests (`tool_path`, `autopilot_route.path_without_router`).

The class `NoChat` is a chat that never calls `flow next` (Story 14): the conductor starts the
timer of each question, so each recommendation comes at its time, and a question with no
recommendation waits for the test. The epic flow has the same tests in
test_autopilot_epic_scenario, on the helpers of `ScenarioCase`.

The kills are in test_autopilot_conductor_simple_kill. It starts real processes and makes real
repositories, so the file is in INTEGRATION of scripts/run_tests.py.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)
import autopilot_route  # noqa: E402
from autopilot_driver import (  # noqa: E402
    common, conductend, conductlaunch, conductrec, decide, flows, flowtext, simpleexplain,
    simplestory, timing)
import test_autopilot_kill as kill  # noqa: E402  (a module import: its tests do not run twice)
from test_autopilot import python_tool  # noqa: E402
from test_autopilot_conductor_end_git import lines, tool_path  # noqa: E402
from test_autopilot_e2e import EndToEnd  # noqa: E402  (it has no test of its own)
from test_autopilot_flows import DRIVER, git  # noqa: E402

WAIT_S = 90  # for one step of the flow: a busy machine needs time for its processes
TIMER_S = 2  # the time of each question in the tests with no chat
REPLY = 'go on with the cache'  # the answer of the user to the run prompt with no safe answer
TASK = 'add caching'
WISH = 'Add a guide for the cache'
NEW, OLD = 'v1.7.0-windows.8', 'v1.7.0-windows.4'  # with and without the design step
HERE, WORKTREE = 'Implement in a new branch', 'Implement in a new worktree'
PLAN_REL = 'docs/plans/20261210-cache.md'
ARCHIVED = 'docs/plans/completed/20261210-cache.md'
BRANCH = 'feature/cache'
GOAL = 'The reader gets a cache. It is fast.'
PLAN_TEXT = f'''# Plan: Add the cache

## Overview
{GOAL}

### Task 1: the store

**Files:**
- Create: `src/cache.py`

- [ ] add the store (BACKEND)
- [ ] write tests
'''
GUIDE = '\n### Task 2: the guide\n\n- [ ] write the guide\n- [ ] write tests\n'
RUNNER = f'''\
import json, os, shutil, subprocess, sys
from pathlib import Path
args = [a for a in sys.argv[1:] if a != '--no-color']
if args == ['--version']:
    print('ralphex ' + os.environ['FAKE_VERSION'])
    sys.exit(0)


def git(*argv):
    return subprocess.run(['git', *argv], check=True, capture_output=True, text=True).stdout


def out(text, end='\\n'):
    print(text, end=end, flush=True)


with open(os.environ['FAKE_RUNS'], 'a', encoding='utf-8') as calls:
    calls.write(json.dumps({{'argv': args, 'cwd': os.getcwd()}}) + '\\n')
plan = Path({PLAN_REL!r})
if '--plan' in args:
    out('--- plan iteration 1 ---')
    # like the runner: fzf (the shim of the driver) says "no match", then the answer is on stdin
    subprocess.run([shutil.which('fzf'), '--prompt', 'Which cache backend?: ', '--height', '10'],
                   input='Redis\\nIn-memory, local\\nOther (type your own answer)\\n', text=True,
                   capture_output=True)
    out('Enter your answer: ', end='')
    text = {PLAN_TEXT!r}.replace('BACKEND', sys.stdin.readline().strip())
    out('\\n━━━ Plan Draft ━━━\\n' + text + '━━━━━━━━━━━━━━━━━━\\n')
    out('Review the plan draft')
    for n, option in enumerate(('Accept', 'Revise', 'Interactive review', 'Reject'), 1):
        out(f'  {{n}}) {{option}}')
    out('Enter number (1-4): ', end='')
    if sys.stdin.readline().strip() != '1':
        sys.exit(1)
    plan.parent.mkdir(parents=True, exist_ok=True)
    plan.write_text(text, encoding='utf-8')
    out('plan creation completed in 1s, created ' + plan.as_posix())
    sys.exit(0)
branch = args[args.index('--branch') + 1]
if git('branch', '--show-current').strip() != branch:
    git('checkout', '-q', '-b', branch)
out('--- task iteration 1 ---')
if os.environ.get('FAKE_REPLY'):  # a prompt with no safe answer: only the user can answer it
    out('Enter your answer: ', end='')
    Path(os.environ['FAKE_REPLY']).write_text(sys.stdin.readline().strip(), encoding='utf-8')
Path('src').mkdir(exist_ok=True)
Path('src/cache.py').write_text('cache = {{}}\\n')
done = Path({ARCHIVED!r})
done.parent.mkdir(parents=True, exist_ok=True)
done.write_text(plan.read_text(encoding='utf-8').replace('- [ ]', '- [x]'), encoding='utf-8')
plan.unlink()
git('add', '-A')
git('commit', '-qm', 'feat: add the cache')
'''
MODEL = f'''\
import json, os, re, shlex, subprocess, sys
from pathlib import Path
if '--version' in sys.argv:
    print('cli 0.169.0')
    sys.exit(0)
if 'auth' in sys.argv:
    print(json.dumps({{'loggedIn': True}}))
    sys.exit(0)


def find(pattern, text):
    return re.search(pattern, text, re.M).groups()


[path] = find('job file (.+) and do exactly', ' '.join(sys.argv))
job = Path(path).read_text(encoding='utf-8')
[event] = find('^- event: (.+)$', job)
with open(os.environ['FAKE_MODEL_CALLS'], 'a', encoding='utf-8') as calls:
    calls.write(json.dumps({{'event': event, 'cwd': os.getcwd(), 'job': job}}) + '\\n')
qid = None
if '- review: draft' in job.splitlines():
    [session], [prompt] = find('^- session: (.+)$', job), find('^- prompt: (.+)$', job)
    driver = find('^- `"(.+?)" "(.+?)" answer`$', job)
    if os.environ.get('FAKE_ROUTINE_REVIEW'):
        subprocess.run([*driver, 'answer', session, '--prompt', prompt, '--action', 'accept',
                        '--by', 'agent', '--reason', 'the plan follows the agreed scope'],
                       check=True, capture_output=True)
        outcome = 'answered'
    else:
        [command] = find('^- `(.+ question add --flow .+)`$', job)
        args = shlex.split(command.replace('<N>', '1').replace('<one line>', 'confirm the scope'))
        out = subprocess.run(args, check=True, capture_output=True, encoding='utf-8')
        qid = json.loads(out.stdout)['qid']
        outcome = 'asked'
elif event in ('plan-prompt', 'design-prompt'):  # the planner question of a session
    [session], [prompt] = find('^- session: (.+)$', job), find('^- prompt: (.+)$', job)
    driver = find('^- `"(.+?)" "(.+?)" answer`$', job)
    subprocess.run([*driver, 'answer', session, '--prompt', prompt, '--choice', '2', '--by',
                    'agent', '--reason', 'no new service'], check=True, capture_output=True)
    outcome = 'answered'
else:  # plan-change
    [file] = find('^- file: (.+)$', job)
    with open(file, 'a', encoding='utf-8') as plan:
        plan.write({GUIDE!r})
    outcome = 'fixed'
[result] = find('Write exactly one JSON object to `(.+)`:$', job)
Path(result).write_text(json.dumps(dict(outcome=outcome, summary='done',
                                      **({{'qid': qid}} if qid else {{}}))), encoding='utf-8')
'''


class ScenarioCase(EndToEnd):
    """The repository of EndToEnd (bare remote, fake ssh and gh), no key `driver_steps` (the driver
    runs the steps by default) and the fake programs `runner` and `model`."""

    runner, model = RUNNER, MODEL
    wait_s = WAIT_S  # for one step of the flow

    def setUp(self):
        path = autopilot_route.path_without_router(tool_path())
        patcher = mock.patch.dict(os.environ, {'PATH': path})
        patcher.start()
        self.addCleanup(patcher.stop)
        super().setUp()
        base = Path(self.tmp.name)
        Path(self.env['AUTOPILOT_CLI']).write_text(f'#!{sys.executable}\n' + self.runner,
                                                   encoding='utf-8')
        python_tool(base / 'model-clis' / 'claude', self.model)
        self.runs_file, self.model_calls = base / 'runs.jsonl', base / 'model.jsonl'
        self.env.update(FAKE_VERSION=NEW, FAKE_RUNS=str(self.runs_file),
                        FAKE_MODEL_CALLS=str(self.model_calls), AUTOPILOT_CONDUCT_POLL_S='0.1',
                        FAKE_PR_STATE=str(base / 'prs.json'))
        del self.env[conductend.SWITCH]  # the publish is on
        for name in ('gh', 'claude', 'codex'):  # a real one costs money or writes to GitHub
            found = Path(shutil.which(name, path=self.env['PATH']))
            self.assertTrue(found.is_relative_to(base), name)
        self.assertIsNone(shutil.which('agrouter', path=self.env['PATH']))
        self.flow = self.pid = None
        self.addCleanup(self.end_processes)

    def config(self, text):
        Path(self.env['AUTOPILOT_CONFIG']).write_text(text, encoding='utf-8')

    # the processes ------------------------------------------------------------------------------

    def begin(self, *args, kind='simple', task=TASK):
        """`AP flow start` of the flow: the conductor runs when the command ends."""
        out = self.ap('flow', 'start', '--kind', kind, '--task', task, *args)
        self.flow, self.pid = out['flow'], out['conductor']['pid']
        self.assertEqual((out['conductor']['by'], out['conductor']['method']),
                         ('flow-start', 'popen'))

    def given(self):
        """The flow starts with a plan file of the user."""
        self.write(PLAN_REL, PLAN_TEXT)
        self.begin('--plan', PLAN_REL)

    def owners(self):
        """(pid, token) of the conductor and of each supervisor."""
        states = [common.read_json(path, {}) or {}
                  for path in (self.state / 'sessions').glob('*/state.json')]
        return [(self.record().get('pid') or self.pid, self.record().get('token')),
                *((st.get('pid'), st.get('pid_token')) for st in states)]

    def end_processes(self):
        """No process outlives the test: it would write into the folder that the test removes."""
        if not self.pid:
            return
        if self.record().get('state') not in conductrec.FINAL:
            kill.stop_pid(self.pid)  # first: a live conductor can start one more session
        kill.stop_sessions(self.state)
        end = time.monotonic() + self.wait_s
        while not all(common.owner_gone(*owner) for owner in self.owners() if owner[0]):
            if time.monotonic() > end:
                self.fail('a process of the flow did not end')
            time.sleep(0.1)

    def output(self):
        log = common.flow_dir(self.flow) / conductlaunch.FOLDER / conductlaunch.LOG
        return log.read_text(encoding='utf-8', errors='replace') if log.is_file() else ''

    def wait_for(self, test, what, ending=False):
        """The value of test() as soon as it has one. ending: the record can be final already."""
        end = time.monotonic() + self.wait_s
        while time.monotonic() < end:
            # before the test: the conductor can make the value and end between the two
            ended = not ending and self.record().get('state') in conductrec.FINAL
            value = test()
            if value:
                return value
            if ended:
                self.fail(f'the conductor ended before {what}:\n{self.output()}')
            time.sleep(0.1)
        self.fail(f'no {what} in {self.wait_s} s: {self.record()}\n{self.output()}')

    def ended(self):
        """Wait for the end of the conductor process; the result line that it prints last."""
        self.wait_for(lambda: self.record().get('state') in conductrec.FINAL, 'end of the flow')
        rec = self.record()
        self.assertEqual(rec['pid'], self.pid)  # one process ran the flow
        self.wait_for(lambda: common.owner_gone(rec['pid'], rec['token']), 'end of the process',
                      ending=True)
        return json.loads(self.output().strip().splitlines()[-1])

    # the user -----------------------------------------------------------------------------------

    def asked(self, text=simpleexplain.QUESTION):
        return [q for q in flows.flow_questions(self.flow) if q['question'] == text]

    def question(self, text=simpleexplain.QUESTION, n=1):
        """The question n (from 1) of the flow with this text, as soon as it is in the queue."""
        return self.wait_for(lambda: self.asked(text)[n - 1:], f'question {n}: {text}')[0]

    def answer(self, q, *answer):
        self.assertEqual(self.ap('question', 'answer', q['qid'], *answer, '--by', 'user')['state'],
                         'answered')

    def choose(self, q, option, *more):
        """The user takes the option that starts with this text."""
        n = next(n for n, o in enumerate(q['options'], 1) if o.startswith(option))
        self.answer(q, '--choice', str(n), *more)

    # what the flow left -------------------------------------------------------------------------

    def record(self):
        return (conductrec.read(self.flow) if self.flow else None) or {}

    def story(self):
        return conductrec.story(self.record(), simplestory.SIMPLE_ID)

    def log(self, **match):
        entries = common.read_jsonl(common.flow_dir(self.flow) / 'decisions.jsonl')
        return [e for e in entries if all(e.get(k) == v for k, v in match.items())]

    def runs(self):
        """The starts of the fake runner: the plan sessions, then the runs."""
        found = lines(self.runs_file)
        return ([r for r in found if '--plan' in r['argv']],
                [r for r in found if '--plan' not in r['argv']])

    def decisions(self):
        """(event, state, outcome, sources of the route of each start) of each decision."""
        root = decide.decisions_dir(self.flow)
        found = [common.read_json(d / 'decision.json') for d in sorted(root.iterdir())
                 if decide.ID_RE.fullmatch(d.name)] if root.is_dir() else []
        return [(r['event'], r['state'], r['outcome'], [s['source'] for s in r['starts']])
                for r in found]

    def creates(self):
        """The options of each `gh pr create`."""
        return [{c[n]: c[n + 1] for n in range(2, len(c) - 1) if c[n].startswith('--')}
                for c in self.gh() if c[:2] == ['pr', 'create']]

    def assert_explains(self, q, n, *texts):
        """The details file of the implement question is the built-in explanation of round n."""
        path = simpleexplain.explain_path(self.flow, n)
        self.assertEqual(q['details_file'], str(path.resolve()))
        text = path.read_text(encoding='utf-8')
        self.assertTrue(text.startswith(f'# Add the cache\n\n{GOAL}\n'), text)
        for part in ('## Summary', '## Explanation', '| the store | `src/cache.py` | 2 |', *texts):
            with self.subTest(explanation=part):
                self.assertIn(part, text)

    def assert_published(self, place, tasks=1):
        """The flow is done: one run in this place, one commit on the remote, one pull request
        into the base branch. Nobody but the driver worked on it."""
        self.assertEqual(self.ended(), {'flow': self.flow, 'conductor': 'done'})
        info = self.flow_json(self.flow)
        self.assertEqual((info['state'], set(info['workers']), info['steps']),
                         (flows.DONE, {conductrec.LABEL}, {}))
        self.assertEqual(self.story()['place']['option'], place)
        _, [run] = self.runs()
        folder = Path(info['run']['path']) if place == 'worktree' else self.repo
        self.assertEqual(Path(run['cwd']).resolve(), folder.resolve())
        self.assertEqual(place == 'worktree', folder.resolve() != self.repo.resolve())
        self.assertIn(PLAN_REL, run['argv'])
        self.assertTrue((folder / ARCHIVED).is_file())
        # a run takes the plan of its flow along. A plan that was there before the flow stays too
        self.assertEqual((self.repo / PLAN_REL).exists(),
                         place == 'worktree' and bool(info['plan']))
        self.assertEqual(git(folder, 'branch', '--show-current'), BRANCH)
        self.assertEqual(self.remote_sha(BRANCH), git(folder, 'rev-parse', 'HEAD'))
        [create] = self.creates()
        self.assertEqual((create['--head'], create['--base'], create['--title']),
                         (BRANCH, self.branch, 'Add the cache'))
        self.assertNotIn('--draft', create)
        body = create['--body'].splitlines()
        self.assertEqual((body[0], body[2], body[-1]), ('Add the cache', GOAL, '(autopilot)'))
        rows = [line for line in body if line.endswith('| done |')]
        self.assertEqual(rows, ['| 1 | the store | done |', '| 2 | the guide | done |'][:tasks])
        self.assertEqual((info['publish']['pr'], self.story()['published']['pr']),
                         ('https://github.com/o/r/pull/11',) * 2)
        self.assert_no_worker()

    def assert_no_worker(self):
        """Nobody but the driver worked on the done flow (Story 14): `flow recover` has no item,
        and `flow next` ends with `FLOW done` and has no line about a worker or a lost session."""
        self.assertEqual(self.flow_json(self.flow)['state'], flows.DONE)
        self.assertEqual(self.ap('flow', 'recover', '--flow', self.flow, '--json')['items'], [])
        res = subprocess.run([sys.executable, str(DRIVER), 'flow', 'next', '--flow', self.flow,
                              '--timeout', '5'], cwd=self.repo, env=self.env, capture_output=True,
                             text=True, encoding='utf-8', timeout=60)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout.strip().splitlines()[-1], flowtext.FLOW_DONE)
        for mark in ('WORKER NEEDED', 'NO WORKER', 'QUIET WORKER', 'LOST'):
            self.assertNotIn(mark, res.stdout)

    def unwatched_answers(self, *texts):
        """The chat never called `flow next`: the questions with these texts took their
        recommendation (`by auto`) at the time that the conductor started (`shown_by: driver`)."""
        self.assertFalse((common.flow_dir(self.flow) / 'watcher.json').exists())
        for text in texts:
            self.assertTrue(self.asked(text), f'no question {text!r} in the queue')
            for q in self.asked(text):
                with self.subTest(question=text, qid=q['qid']):
                    self.assertEqual((q['state'], q['shown_by'], q['answer']['by']),
                                     ('answered', 'driver', 'auto'))
                    self.assertIn('took the recommended option', q['answer']['reason'])

    def free_text(self, waits=None):
        """The question of the run prompt with no safe answer, as soon as it is in the queue. It
        has no recommendation, so it still waits after more than the time of each other one. Then
        waits() checks what waits with it, and the user answers it."""
        q = self.wait_for(lambda: [x for x in flows.flow_questions(self.flow)
                                   if x['decision'] == 'runtime'], 'the run question')[0]
        self.assertIsNone(q['recommend'])
        time.sleep(3 * TIMER_S)
        self.assertEqual(self.asked(q['question'])[0]['state'], 'open')
        self.assertNotIn(self.record().get('state'), conductrec.FINAL)
        if waits:
            waits()
        self.answer(q, '--text', REPLY)
        return q


class ToTheRequest(ScenarioCase):
    """From `flow start` to the published pull request."""

    def from_the_task(self):
        """The plan session asks and drafts, the user takes the draft and the new worktree."""
        self.begin('--', '--wait=1h')
        draft = self.question('Accept the plan draft?')
        self.assertEqual(draft['kind'], 'draft')
        self.answer(draft, '--action', 'accept')
        q = self.question()
        # the decision model answered the planner question, and the plan has its answer
        self.assertEqual(self.decisions(), [('plan-prompt', 'settled', 'answered', ['rule']),
                                            ('plan-prompt', 'settled', 'asked', ['rule'])])
        self.assertIn('add the store (In-memory, local)',
                      (self.repo / PLAN_REL).read_text(encoding='utf-8'))
        self.assertEqual([(e['text'], e['reason']) for e in self.log(trivial=True)], [
            ('Which cache backend? → In-memory, local', 'trivial: no new service')])
        # the table of the decisions has what nobody asked the user
        self.assert_explains(q, 1, '| Which cache backend? → In-memory, local | agent |')
        self.choose(q, WORKTREE)
        self.assert_published('worktree')
        [plan], [run] = self.runs()
        self.assertIn(TASK, ' '.join(plan['argv']))
        self.assertEqual(Path(plan['cwd']).resolve(), self.repo.resolve())
        for call in (plan, run):  # the runner flags after `--`
            self.assertIn('--wait=1h', call['argv'])
        self.assertEqual([s['kind'] for s in flows.flow_sessions(self.flow)
                          if s['kind'] != 'decide'], ['plan', 'run'])
        self.assertEqual([q['question'] for q in flows.flow_questions(self.flow)],
                         ['Accept the plan draft?', simpleexplain.QUESTION])

    def test_a_task_goes_to_the_request_in_a_new_worktree(self):
        self.from_the_task()
        report = self.ap('report', '--flow', self.flow)
        self.assertEqual(report['git']['published'],
                         f'Opened pull request https://github.com/o/r/pull/11 ({BRANCH} into '
                         f'{self.branch})')

    def test_a_runner_with_no_design_step_runs_the_flow(self):
        self.env['FAKE_VERSION'] = OLD
        del self.env['AUTOPILOT_DESIGN']  # the fence says that each runner is new
        code, out = self.ap('flow', 'start', '--kind', 'complex', '--task', TASK, ok=False)
        self.assertNotEqual(code, 0)  # only an epic needs a newer runner
        self.assertIn('v1.7.0-windows.7', out['error'])
        self.from_the_task()

    def test_a_plan_file_goes_to_the_request_in_this_checkout(self):
        self.given()
        q = self.question()
        self.assert_explains(q, 1)
        self.assertEqual([o.split(' (')[0] for o in q['options'][1:]],
                         ['Implement in a new branch in this checkout', simpleexplain.REVISE,
                          simpleexplain.STOP])
        self.choose(q, HERE)
        self.assert_published('here')
        self.assertEqual((self.runs()[0], self.decisions()), ([], []))  # no plan session, no model

    def test_decide_0_runs_with_no_question(self):
        self.config('[timeouts]\ndecide = 0\n')
        self.given()
        self.assert_published('worktree')
        self.assertEqual((flows.flow_questions(self.flow), self.decisions()), ([], []))
        self.assertFalse(simpleexplain.explain_path(self.flow, 1).exists())
        [line] = self.log(kind='decision')
        self.assertEqual((line['by'], line['reason']), ('auto', timing.NOT_ASKED))
        self.assertTrue(line['text'].startswith(f'Implement {PLAN_REL} → implement in a new '
                                                'worktree in '), line)


class BeforeTheRun(ScenarioCase):
    """The answers that start no run."""

    def test_revise_the_plan_gives_a_new_explanation_and_a_new_question(self):
        self.given()
        first = self.question()
        self.choose(first, simpleexplain.REVISE, '--text', WISH)
        second = self.question(n=2)
        [call] = lines(self.model_calls)
        self.assertEqual((call['event'], Path(call['cwd']).resolve()),
                         ('plan-change', self.repo.resolve()))
        self.assertIn(WISH, call['job'])
        self.assertEqual(self.decisions(), [('plan-change', 'settled', 'fixed', ['rule'])])
        self.assertNotIn('the guide', Path(first['details_file']).read_text(encoding='utf-8'))
        self.assert_explains(second, 2, '| the guide | — | 2 |')
        self.assertEqual(self.runs(), ([], []))  # no run before the second answer
        self.choose(second, WORKTREE)
        self.assert_published('worktree', tasks=2)
        self.assertEqual((len(self.asked()), self.story()['revisions']), (2, 1))

    def test_stop_here_ends_the_flow_and_keeps_the_plan(self):
        self.given()
        self.choose(self.question(), simpleexplain.STOP)
        last = self.ended()
        self.assertEqual((last['conductor'], last['reason']),
                         ('stopped', 'the user chose `Stop here`: no run started'))
        self.assertIn(self.flow_json(self.flow)['state'], flows.STOP_STATES)
        self.assertEqual((self.repo / PLAN_REL).read_text(encoding='utf-8'), PLAN_TEXT)
        [note] = self.log(text=f'the plan {PLAN_REL} stays where it is, with no run')
        self.assertEqual(note['reason'], f'to run it later: AP run --plan {PLAN_REL}')
        self.assertEqual((self.runs(), self.creates(), self.remote_sha(BRANCH)),
                         (([], []), [], None))


class NoChat(ScenarioCase):
    """Without a chat, a routine review proceeds at once and the implementation choice uses
    its timer. The run prompt with no safe answer waits until the test answers it."""

    def test_each_recommendation_comes_at_its_time_and_free_text_waits(self):
        reply = Path(self.tmp.name) / 'reply.txt'
        self.env.update(AUTOPILOT_TIMEOUTS=f'draft={TIMER_S}s,decide={TIMER_S}s',
                        FAKE_REPLY=str(reply), FAKE_ROUTINE_REVIEW='1')
        self.begin()
        q = self.free_text()  # the draft and the implement question came before the run
        self.unwatched_answers(simpleexplain.QUESTION)
        self.assert_published('worktree')  # its `flow next` is the first watch of the flow
        self.assertEqual(reply.read_text(encoding='utf-8'), REPLY)
        self.assertEqual([x['question'] for x in flows.flow_questions(self.flow)],
                         [simpleexplain.QUESTION, q['question']])
        self.assertEqual([(e['text'], e['reason']) for e in self.log(trivial=True)][-1],
                         ('Review the plan draft → accept', 'trivial: the plan follows the agreed scope'))
        [run] = self.asked(q['question'])
        self.assertEqual((run['answer']['by'], run['answer']['text']), ('user', REPLY))
        self.assertEqual(self.decisions(), [('plan-prompt', 'settled', 'answered', ['rule'])] * 2)


class KeyOff(ScenarioCase):
    """With `driver_steps = off` (the switch of the tests of the old worker path) nothing changes:
    a chat worker runs the flow."""

    def test_no_conductor_starts_and_flow_next_serves_the_worker(self):
        self.config('driver_steps = off\n')
        out = self.ap('flow', 'start', '--kind', 'simple', '--task', TASK)
        self.flow = out['flow']
        self.assertEqual((out['stage'], 'conductor' in out), ('plan', False))
        self.worker_path()
        folder = common.flow_dir(self.flow)
        self.assertEqual([name for name in ('conductor.json', conductlaunch.FOLDER)
                          if (folder / name).exists()], [])
        self.assertEqual(self.ap('flow', 'conduct', '--flow', self.flow), {
            'flow': self.flow, 'conductor': 'idle', 'reason': 'driver_steps is off'})
        self.assertEqual(self.runs(), ([], []))

    def worker_path(self):
        """The worker asks through the queue. Then it is lost, and `flow next` tells the chat."""
        self.ap('flow', 'claim', '--flow', self.flow, '--worker', 'simple-1', '--stage', 'plan')
        q = self.ap('question', 'add', '--flow', self.flow, '--from', 'simple-1', '--kind',
                    'yesno', '--question', simpleexplain.QUESTION, '--recommend', '1',
                    '--reason', 'the plan is small', '--decision', 'decide')
        _, got = self.relay(self.flow, q['qid'], '--choice', '1')
        self.assertEqual(got['answer']['summary'], 'yes')
        time.sleep(1.5)
        gap = dict(self.env, AUTOPILOT_WATCH_GAP_S='1')
        watch = self.ap('flow', 'next', '--flow', self.flow, '--timeout', '10', '--json', env=gap)
        self.assertEqual([(w['worker'], w['stage']) for w in watch['lapsed']],
                         [('simple-1', 'plan')])


if __name__ == '__main__':
    unittest.main()
