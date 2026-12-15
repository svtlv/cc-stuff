"""The scenario of Story 14: an epic flow goes from a task to the epic pull request on the driver,
with no subagent and no chat. The driver runs the steps by default: no test writes the key
`driver_steps`.

`AP flow start --kind complex --task` starts the detached conductor
(`AUTOPILOT_LAUNCH_METHOD=popen`). It runs the design session, the design check, the design-review
question, `design start`, then the plan and the run of each story, its publish, CI wait and merge,
and the epic pull request. The test is the user only: it answers the questions of the flow with
`AP question answer`. The class `NoChat` is a chat that never calls `flow next`: it answers only
the one question with no recommendation. The repository, its bare remote and the worktrees are
real Git. Only these programs are fakes:

    ralphex   `--design` asks one planner question, shows a draft, writes the epic and prints the
              result line. `--plan` of a story asks one planner question, shows a draft and writes
              the plan. A run writes the file of its story and commits. With FAKE_REPLY_STORY the
              run of that story first asks for free text and writes the answer into FAKE_REPLY
    claude    the decision model of test_autopilot_simple_scenario: it answers the planner
              question of each session with its choice 2
    gh        keeps the requests in a file. Its check compiles each Python file of src/ in the
              pushed commit (test_autopilot_conductor_end_git)
    ssh       serves the bare remote for `git@github.com:o/r.git` (the fixture EpicRepo)

Note: no program of this computer with the name gh, glab, claude, codex or agrouter is on the PATH
of these tests (`tool_path`, `autopilot_route.path_without_router`). The fence turns the end stages
off; `ScenarioCase` turns them on again and keeps `AUTOPILOT_DESIGN=1`.

The SIMPLE flow has the same two tests in test_autopilot_simple_scenario. The kills of a conductor
are in test_autopilot_conductor_kill. This file starts real processes and makes real repositories,
so it is in INTEGRATION of scripts/run_tests.py.
"""
from pathlib import Path
import re
import sys
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)
from autopilot_driver import conductrec, epicexplain, flows  # noqa: E402
from test_autopilot_conductor_end_git import CHECKED_GH, lines  # noqa: E402
from test_autopilot_design import COMPLETE  # noqa: E402
from test_autopilot_flows import DESIGN, git  # noqa: E402
import test_autopilot_simple_scenario as simple  # noqa: E402  (a module import: no test twice)
from test_autopilot_steps import EPIC, request_tool  # noqa: E402

TASK = 'build the digest platform'
FLOW_S = 600  # for the whole flow: three stories with their sessions, decisions and merges
STORIES = ('1', '2', '3')
DRAFTS = ('Accept the epic draft?', 'Accept the plan draft?')
# three stories: 2 depends on 1, and 3 runs beside 1. The design store comes from the answer of the
# decision model to the planner question of the design session
EPIC_TEXT = re.sub(r'### Story 1 .*?(?=## 5\.)', '''### Story 1 — Crawler catalog
**Depends on:** none

- **Done when:** the crawler reads its channels from the database.

### Story 2 — Digest setups
**Depends on:** 1

- **Done when:** the seeded setup holds every current source.

### Story 3 — Scheduler
**Depends on:** none

- **Done when:** each setup has one schedule job.

''', COMPLETE, flags=re.S).replace('Each service owns its data;', 'Each service owns its data in '
                                   'STORE;')
RUNNER = f'''\
import json, os, re, shutil, subprocess, sys
from pathlib import Path
args = [a for a in sys.argv[1:] if a != '--no-color']
if args == ['--version']:
    print('ralphex ' + os.environ['FAKE_VERSION'])
    sys.exit(0)


def out(text, end='\\n'):
    print(text, end=end, flush=True)


def ask(question, options):
    # like the runner: fzf (the shim of the driver) says "no match", then the answer is on stdin
    subprocess.run([shutil.which('fzf'), '--prompt', question + ': ', '--height', '10'],
                   input='\\n'.join(options + ['Other (type your own answer)']) + '\\n',
                   text=True, capture_output=True)
    out('Enter your answer: ', end='')
    return sys.stdin.readline().strip()


def review(noun, text):
    out('\\n━━━ ' + noun + ' Draft ━━━\\n' + text + '━━━━━━━━━━━━━━━━━━\\n')
    out('Review the ' + noun.lower() + ' draft')
    for n, option in enumerate(('Accept', 'Revise', 'Interactive review', 'Reject'), 1):
        out(f'  {{n}}) {{option}}')
    out('Enter number (1-4): ', end='')
    if sys.stdin.readline().strip() != '1':
        sys.exit(1)


with open(os.environ['FAKE_RUNS'], 'a', encoding='utf-8') as calls:
    calls.write(json.dumps({{'argv': args, 'cwd': os.getcwd()}}) + '\\n')
if args[0] == '--design':
    out('--- plan iteration 1 ---')
    text = {EPIC_TEXT!r}.replace('STORE', ask('Which digest store?', ['Postgres', 'SQLite']))
    out('design draft ready for review')
    review('Design', text)
    epic = Path({DESIGN!r})
    epic.parent.mkdir(parents=True, exist_ok=True)
    epic.write_text(text, encoding='utf-8')
    out('design epic written: ' + epic.as_posix())
    out('\\ndesign creation completed in 1s, created ' + epic.as_posix())
    sys.exit(0)
if args[0] == '--plan':
    sid = re.match(r'Story (\\w+) ', args[1]).group(1)
    out('--- plan iteration 1 ---')
    tool = ask(f'Which test tool for story {{sid}}?', ['pytest', 'unittest'])
    text = (f'# Plan: Story {{sid}}\\n\\n### Task 1: Write the code\\n\\n'
            f'- [ ] write src/story{{sid}}.py\\n- [ ] test it with {{tool}}\\n')
    review('Plan', text)
    plan = Path('docs/plans', f'20261210-story-{{sid}}.md')
    plan.parent.mkdir(parents=True, exist_ok=True)
    plan.write_text(text, encoding='utf-8')
    out('plan creation completed in 1s, created ' + plan.as_posix())
    sys.exit(0)
plan = Path(args[0])
sid = plan.stem.rsplit('-', 1)[1]
out('--- task iteration 1 ---')
if os.environ.get('FAKE_REPLY_STORY') == sid:  # a prompt with no safe answer
    out('Enter your answer: ', end='')
    Path(os.environ['FAKE_REPLY']).write_text(sys.stdin.readline().strip(), encoding='utf-8')
Path('src').mkdir(exist_ok=True)
Path(f'src/story{{sid}}.py').write_text(f'STORY = {{sid!r}}\\n')
plan.write_text(plan.read_text().replace('- [ ]', '- [x]'))
subprocess.run(['git', 'add', '-A'], check=True, capture_output=True)
subprocess.run(['git', 'commit', '-qm', f'Task 1: story {{sid}}'], check=True, capture_output=True)
'''


class EpicCase(simple.ScenarioCase):
    """The fixture of the SIMPLE scenario (a real conductor, the fake decision model, a bare remote
    and fake ssh) with the epic runner of this file and the checked gh of
    test_autopilot_conductor_end_git."""

    runner = RUNNER
    wait_s = FLOW_S

    def setUp(self):
        super().setUp()
        base = Path(self.tmp.name)
        request_tool(base / 'bin', 'gh', CHECKED_GH)
        self.ci_calls = base / 'ci.jsonl'
        # a patch of `ciwait` does not reach a conductor process: its environment does
        self.env.update(FAKE_REMOTE=str(self.remote), FAKE_CI_CALLS=str(self.ci_calls),
                        AUTOPILOT_CI_POLL_S='0')

    def begin(self, *args, kind='complex', task=TASK):
        super().begin(*args, kind=kind, task=task)

    def story_record(self, sid):
        return conductrec.story(self.record(), sid)

    def starts(self):
        """The starts of the fake runner: (the design sessions, the plan sessions, the runs)."""
        found = lines(self.runs_file)
        return tuple([r for r in found if test(r['argv'][0])] for test in (
            lambda a: a == '--design', lambda a: a == '--plan', lambda a: not a.startswith('--')))

    def answer_each(self):
        """The user: accept each draft and say yes to the design review, as soon as each question
        is in the queue, until the conductor ends. No other question comes."""
        end = time.monotonic() + self.wait_s
        while self.record().get('state') not in conductrec.FINAL:
            if time.monotonic() > end:
                self.fail(f'the flow did not end in {self.wait_s} s: {self.record()}\n'
                          f'{self.output()}')
            for q in flows.flow_questions(self.flow):
                if flows.unanswered(q):
                    self.assertIn(q['question'], (*DRAFTS, epicexplain.QUESTION), q)
                    self.answer(q, *(('--action', 'accept') if q['kind'] == 'draft'
                                     else ('--choice', '1')))
            time.sleep(0.2)

    def assert_epic_done(self):
        """The flow is done: each story is planned, run, published, checked and merged in its
        order, the epic is in its completed folder and its pull request is open. Nobody but the
        driver worked on it, and only the decision model answered the planner questions."""
        self.assertEqual(self.ended(), {'flow': self.flow, 'conductor': 'done'})
        info = self.flow_json(self.flow)
        self.assertEqual((info['state'], set(info['workers'])), (flows.DONE, {conductrec.LABEL}))
        steps, epic = info['steps'], self.epic_wt(self.flow)
        self.assertEqual({sid: s['state'] for sid, s in steps.items()},
                         dict.fromkeys(STORIES, 'done'))
        # story 2 started from the merge of story 1
        git(epic, 'merge-base', '--is-ancestor', steps['1']['merged_sha'],
            steps['2']['forked_from'])
        for sid in STORIES:
            with self.subTest(story=sid):
                self.assertEqual(self.story_record(sid)['stage'], 'ended')
                self.assertTrue(steps[sid]['cleaned'], steps[sid])
                self.assertFalse(Path(steps[sid]['worktree']).exists())
                self.assertIsNone(self.remote_sha(steps[sid]['branch']))
                self.assertEqual(git(epic, 'show', f'{EPIC}:src/story{sid}.py'), f"STORY = '{sid}'")
        # one request for each story into the integration branch, then the one of the epic
        creates = [(c['--head'], c['--base']) for c in self.creates()]
        self.assertEqual(sorted(creates[:3]),
                         sorted((steps[sid]['branch'], EPIC) for sid in STORIES))
        self.assertEqual(creates[3:], [(EPIC, self.branch)])
        self.assertEqual({url: verdict for url, _, verdict in lines(self.ci_calls)},
                         {steps[sid]['pr']: 'SUCCESS' for sid in STORIES})
        self.assertEqual((info['epic']['pr'], self.record()['epic']['pr']),
                         ('https://github.com/o/r/pull/14',) * 2)
        moved = f'docs/designs/completed/{Path(DESIGN).name}'
        self.assertEqual(info['design']['path'], moved)
        self.assertIn('Each service owns its data in SQLite;', git(epic, 'show', f'{EPIC}:{moved}'))
        self.assertEqual(self.remote_sha(EPIC), git(epic, 'rev-parse', EPIC))
        # the decision model answered the planner question of each session, with no question
        self.assertEqual(sorted(self.decisions()), [
            ('design-prompt', 'settled', 'answered', ['rule']),
            ('design-prompt', 'settled', 'asked', ['rule']),
            *[('plan-prompt', 'settled', 'answered', ['rule'])] * 3,
            *[('plan-prompt', 'settled', 'asked', ['rule'])] * 3])
        self.assertEqual(sorted((e['text'], e['reason']) for e in self.log(trivial=True)), [
            ('Which digest store? → SQLite', 'trivial: no new service'),
            *[(f'Which test tool for story {sid}? → unittest', 'trivial: no new service')
              for sid in STORIES]])
        self.assertEqual(sorted(c['event'] for c in lines(self.model_calls)),
                         [*['design-prompt'] * 2, *['plan-prompt'] * 6])
        self.assertEqual([len(found) for found in self.starts()], [1, 3, 3])  # no second start

    def asked_questions(self):
        """(question, who answered) of each question of the flow, sorted."""
        return sorted((q['question'], (q.get('answer') or {}).get('by'))
                      for q in flows.flow_questions(self.flow))


class ToTheEpicRequest(EpicCase):
    """From `flow start` to the epic pull request. The user answers each question."""

    def test_a_task_goes_to_the_epic_pull_request(self):
        self.begin()
        self.answer_each()
        self.assert_epic_done()
        self.assertEqual(self.asked_questions(), sorted([
            ('Accept the epic draft?', 'user'), (epicexplain.QUESTION, 'user'),
            *[('Accept the plan draft?', 'user')] * 3]))
        self.assert_no_worker()
        [design], plans, runs = self.starts()
        self.assertEqual((design['argv'][0], Path(design['cwd']).resolve()),
                         ('--design', self.repo.resolve()))
        self.assertIn(TASK, ' '.join(design['argv']))
        self.assertEqual(sorted(p['argv'][1].split(' ', 2)[1] for p in plans), list(STORIES))
        self.assertEqual(sorted(Path(r['argv'][0]).stem[-1] for r in runs), list(STORIES))


class NoChat(EpicCase):
    """Story 14: a chat that never calls `flow next` and never answers. The conductor starts the
    timer of each question; the flow takes each recommendation at its time and ends. The run
    prompt of story 1 has no safe answer and no recommendation: it waits until the test answers
    it, and story 2 (it depends on story 1) waits with it. Story 3 goes on beside them."""

    def test_each_recommendation_comes_at_its_time_and_free_text_waits(self):
        reply = Path(self.tmp.name) / 'reply.txt'
        timer = simple.TIMER_S
        self.env.update(AUTOPILOT_TIMEOUTS=f'design={timer}s,draft={timer}s',
                        FAKE_REPLY=str(reply), FAKE_REPLY_STORY='1')
        self.begin()
        def waits():
            steps = self.flow_json(self.flow)['steps']
            self.assertEqual(steps['2']['state'], 'queued')
            self.assertNotEqual(steps['3']['state'], 'queued')  # one open question stops no other
        q = self.free_text(waits)
        self.ended()
        self.unwatched_answers(*DRAFTS, epicexplain.QUESTION)  # before the first `flow next`
        self.assert_epic_done()
        self.assertEqual(reply.read_text(encoding='utf-8'), simple.REPLY)
        self.assertEqual(self.asked_questions(), sorted([
            ('Accept the epic draft?', 'auto'), (epicexplain.QUESTION, 'auto'),
            *[('Accept the plan draft?', 'auto')] * 3, (q['question'], 'user')]))
        self.assert_no_worker()


if __name__ == '__main__':
    unittest.main()
