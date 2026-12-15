"""Story 15: the texts of a SIMPLE flow with no model (`simpleexplain`): the plan explanation, the
decide question and the pull request body.

Each test has its own temporary state folder, home, config and repository folder. No test starts a
conductor, a runner, a model or a watchdog. Only `RealPlace` makes a Git repository.
"""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
from autopilot_driver import (  # noqa: E402
    common, conductpr, epicexplain, flows, ini, mirror, place, questions, simpleexplain, timing)

FLOW = 'flow-20261211-050000-abcd'
PLAN_REL = 'docs/plans/20261211-digest.md'
DONE_REL = 'docs/plans/completed/20261211-digest.md'
SECRET = 'sk-a-value-that-no-text-shows'
WHY = 'planned on the default branch: the run gets its own worktree'

PLAN = textwrap.dedent('''\
    # Plan: Send a daily digest

    ## Overview

    The service sends one digest mail each day. It collects the new items | of the day.
    A third sentence that the explanation leaves out.

    - a list item that is no sentence

    ## Context

    - Files involved (all in `src/` unless noted): `collect.py` (`read_items`), `mailer.py`
      - `src/config.py`: `load_config` reads the time
    - Related patterns: `src/pattern.py`

    ## Implementation Steps

    ### Task 1: Collect the items

    **Files:**
    - Create: `src/collect.py`
    - Modify: `src/app.py`, `src/cli.py` (only if `run_job` in `src/jobs.py` needs it)
    - Create: `tests/test_collect.py`

    - [x] read the items of the day
    - [x] write tests for the collector

    ### Task 2: Send the mail

    **Files:**
    - Modify: `src/app.py`
    - Delete: `Makefile`

    ```
    ### Task 9: an example in a code block
    - [ ] no step of the plan
    ```

    - [x] render the mail
    - [ ] send the mail
    - [ ] run `pytest` - must pass before task 3

    ### Task 3: Write the guide

    - [ ] write the guide

    ## Post-Completion

    - look at the first mail
    ''')


def worktree_option(**fields):
    return {'option': 'worktree', 'usable': True, 'reason': None, 'path': '/work/Send-a-daily-digest',
            'run_args': ['--new-worktree'], 'moves': [PLAN_REL], 'keeps': [],
            'text': 'a new worktree in /work/Send-a-daily-digest from master', **fields}


def here_option(**fields):
    return {'option': 'here', 'usable': True, 'reason': None, 'run_args': [],
            'text': 'a new branch in this checkout', **fields}


def place_of(*options, recommended='worktree', why=WHY, branch='master'):
    """A result of `place.implementation_place`, with the recommended option first."""
    return {'branch': branch, 'recommended': recommended, 'why': why,
            'options': list(options or (worktree_option(), here_option()))}


class TempCase(unittest.TestCase):
    """A temporary state folder, home, config and a repository folder with the plan."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='ap-simpleexplain-')).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.state, self.repo, self.home = (self.tmp / n for n in ('state', 'repo', 'home'))
        for folder in (self.state, self.repo, self.home):
            folder.mkdir()
        env = mock.patch.dict(os.environ, {
            'AUTOPILOT_STATE_DIR': str(self.state), 'HOME': str(self.home),
            'USERPROFILE': str(self.home), 'AUTOPILOT_CONFIG': str(self.tmp / 'autopilot.config'),
            'RALPHEX_CONFIG_DIR': str(self.home / 'ralphex'),
            'AGROUTER_CONFIG_DIR': str(self.home / 'agrouter'),
            'CODEX_HOME': str(self.home / 'codex'),
            'AUTOPILOT_LAUNCH_METHOD': 'popen', 'AUTOPILOT_TIMEOUTS': ''})
        env.start()
        self.addCleanup(env.stop)
        paths = mock.patch.object(timing, 'autopilot_config_paths', lambda repo=None: [])
        paths.start()
        self.addCleanup(paths.stop)
        self.plan = self.write_plan(PLAN)
        self.folder = common.flow_dir(FLOW, create=True)
        self.save_flow()

    def write_plan(self, text, rel=PLAN_REL, folder=None):
        path = (folder or self.repo) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
        return path

    def save_flow(self, **fields):
        common.write_json(self.folder / 'flow.json', {
            'flow': FLOW, 'kind': 'simple', 'state': 'active', 'stage': 'plan',
            'repo': str(self.repo), 'plan': PLAN_REL, 'task': 'send a digest', **fields})

    def save_story(self, **fields):
        common.write_json(self.folder / 'conductor.json', {'stories': {'simple': fields}})

    def explain(self, n=1, plan=PLAN_REL, found=None):
        path = Path(simpleexplain.write_explain(FLOW, plan, n, found or place_of()))
        self.assertEqual(path, self.folder / f'plan-explain-{n}.md')
        return path.read_text(encoding='utf-8')

    def part(self, text, heading):
        """The lines of a part of the explanation, with no empty line."""
        body = text.split(f'\n### {heading}\n', 1)[1].split('\n### ', 1)[0]
        return [line for line in body.split('\n') if line]

    def line_of(self, start):
        return next(n for n, x in enumerate(PLAN.split('\n'), 1) if x.startswith(start))


class WriteExplain(TempCase):
    def test_the_file_has_each_part_of_the_layout(self):
        text = self.explain()
        self.assertTrue(text.startswith('# Send a daily digest\n'))
        parts = ('## Summary', '## Explanation', '### The Tasks', '### The Files',
                 '### The Tests', '### The Run', '### Decisions Made Without the User')
        self.assertEqual([line for line in text.split('\n') if line.startswith('##')],
                         list(parts))
        self.assertIn(f'[Read the full plan](<{(self.repo / PLAN_REL).as_posix()}>)', text)

    def test_the_goal_is_two_sentences_of_the_overview(self):
        text = self.explain()
        self.assertIn('\nThe service sends one digest mail each day. It collects the new items '
                      '| of the day.\n', text)
        self.assertNotIn('A third sentence', text)
        self.assertNotIn('a list item', text)

    def test_the_summary_counts_the_parts(self):
        text = self.explain()
        tasks, goal = self.line_of('### Task 1'), self.line_of('## Overview')
        for line in (f'- **[Goal]({PLAN_REL}:{goal})**, the first two sentences of this file.',
                     f'- **[3 tasks]({PLAN_REL}:{tasks})**, with 6 steps. '
                     'The runner does one task at a time.',
                     '- **7 files** in the file lists of the plan.',
                     '- **2 test steps**, in 2 of the 3 tasks.',
                     '- **Place: a new worktree in /work/Send-a-daily-digest from master**, '
                     'recommended.',
                     '- **0 decisions made without the user**, in the last part.'):
            self.assertIn(f'\n{line}\n', text)

    def test_the_task_table_has_each_task_with_its_link(self):
        rows = self.part(self.explain(), 'The Tasks')
        one, two, three = (self.line_of(f'### Task {n}:') for n in (1, 2, 3))
        self.assertEqual(rows, [
            '| Task | Title | Files | Steps |', '|---|---|---|---|',
            f'| [1]({PLAN_REL}:{one}) | Collect the items | `src/collect.py`, `src/app.py`, '
            '`src/cli.py` and 1 more | 2 (2 done) |',
            f'| [2]({PLAN_REL}:{two}) | Send the mail | `src/app.py`, `Makefile` | 3 (1 done) |',
            f'| [3]({PLAN_REL}:{three}) | Write the guide | — | 1 |'])

    def test_the_file_table_joins_the_tasks_and_the_context(self):
        rows = self.part(self.explain(), 'The Files')
        self.assertEqual(rows[2:], [
            '| `src/collect.py` | Create | 1 |',
            '| `src/app.py` | Modify | 1, 2 |',
            '| `src/cli.py` | Modify | 1 |',  # `src/jobs.py` is in a note: no file of the task
            '| `tests/test_collect.py` | Create | 1 |',
            '| `Makefile` | Delete | 2 |',
            '| `mailer.py` | named in the context | — |',  # `collect.py` has its row already
            '| `src/config.py` | named in the context | — |'])

    def test_the_test_steps_of_each_task(self):
        self.assertEqual(self.part(self.explain(), 'The Tests'), [
            '| Task | Test step |', '|---|---|',
            '| 1 | write tests for the collector |',
            '| 2 | run `pytest` - must pass before task 3 |',
            'Tasks with no test step: 3.'])

    def test_the_place_and_the_end_of_the_run(self):
        reason = 'the runner refuses to branch with uncommitted files: a.txt'
        lines = self.part(self.explain(found=place_of(
            worktree_option(), here_option(usable=False, reason=reason))), 'The Run')
        self.assertEqual(lines[:3], [
            '```', 'plan ─► 3 tasks ─► reviews ─► push ─► pull request into master', '```'])
        self.assertTrue(lines[3].startswith('**Note:** '))
        self.assertEqual(lines[4:], [
            '| Place | Use | Why |', '|---|---|---|',
            f'| a new worktree in /work/Send-a-daily-digest from master | recommended | {WHY} |',
            f'| a new branch in this checkout ({self.repo}) | not possible | {reason} |',
            f'Files that move to the new worktree: `{PLAN_REL}`.',
            'When done, I push the branch and open a pull request into master.'])

    def test_a_free_second_place_is_possible_and_no_place_is_said(self):
        self.assertIn(f'| a new branch in this checkout ({self.repo}) | possible | — |',
                      self.explain())
        text = self.explain(found=place_of(
            worktree_option(usable=False, reason='HEAD is detached'),
            here_option(usable=False, reason='HEAD is detached'), recommended=None, branch=None))
        self.assertIn('- **Place: none**. The run cannot start now.', text)
        self.assertEqual(text.count('| not possible | HEAD is detached |'), 2)
        self.assertNotIn('Files that move', text)

    def test_the_publish_choice_of_the_user_is_in_the_text(self):
        for choice, way, sentence in (
                ({'mode': 'push'}, 'reviews ─► push\n',
                 'When done, I push the branch and open no pull request, as you chose.'),
                ({'mode': 'off'}, 'reviews\n',
                 'When done, I push nothing and open no pull request, as you chose.'),
                ({'mode': 'pr', 'draft': True}, 'pull request into master\n',
                 'When done, I push the branch and open a draft pull request into master.')):
            with self.subTest(choice=choice):
                self.save_flow(publish_choice=choice)
                text = self.explain()
                self.assertIn(f'plan ─► 3 tasks ─► {way}' if 'pull' not in way else way, text)
                self.assertIn(sentence, text)
                self.assertIn(sentence, simpleexplain.decide_question(
                    FLOW, PLAN_REL, 'x.md', place_of())['reason'])

    def test_each_round_has_its_own_file_and_the_same_plan_gives_the_same_bytes(self):
        first = self.explain(1)
        before = (self.folder / 'plan-explain-1.md').read_bytes()
        self.assertEqual(self.explain(1), first)
        self.assertEqual((self.folder / 'plan-explain-1.md').read_bytes(), before)
        self.write_plan(PLAN.replace('Send a daily digest', 'Send a weekly digest'))
        self.assertTrue(self.explain(2).startswith('# Send a weekly digest\n'))
        self.assertEqual((self.folder / 'plan-explain-1.md').read_bytes(), before)
        self.assertEqual(simpleexplain.explain_path(FLOW, 2), self.folder / 'plan-explain-2.md')

    def test_an_absolute_plan_path_and_windows_line_ends_give_the_same_file(self):
        text = self.explain()
        self.assertEqual(self.explain(plan=str(self.plan)), text)
        self.plan.write_bytes(PLAN.replace('\n', '\r\n').encode())
        self.assertEqual(self.explain(), text)

    def test_a_plan_with_missing_parts_still_gives_a_file(self):
        for body in ('Some text.\n', '## Overview\n\n- only a list\n'):
            with self.subTest(body=body):
                self.write_plan(f'# Only a title\n\n{body}')
                text = self.explain()
                for line in ('# Only a title', 'The plan has no tasks.',
                             'The plan names no files.', 'The plan has no test steps.',
                             'No decision was made without the user.',
                             f'The plan {PLAN_REL} has no Overview text. '
                             'Read the plan file for its purpose.'):
                    self.assertIn(f'{line}\n', text)
                self.assertIn('**0 tasks**, with 0 steps.', text)
                self.assertNotIn('| Task |', text)

    def test_an_empty_plan_has_the_file_name_as_its_title(self):
        self.write_plan('')
        self.assertTrue(self.explain().startswith('# 20261211-digest\n'))

    def test_a_missing_plan_still_gives_a_file(self):
        self.assertEqual(self.explain(plan='docs/plans/gone.md'),
                         '# The plan docs/plans/gone.md\n\nThe driver cannot read the plan file. '
                         'Read the plan file before the answer.\n')

    def test_the_fixed_sentences_have_25_words_or_fewer(self):
        text = self.explain()
        prose, fenced = [], False
        for line in text.split('\n'):
            if line.startswith('```'):
                fenced = not fenced
            elif not fenced and line.strip() and not line.startswith(('|', '#')):
                prose.append(re.sub(r'\[([^\]]*)\]\([^)]*\)', r'\1', line).lstrip('- '))
        for sentence in re.split(r'(?<=[.!?])\s+', ' '.join(prose)):
            self.assertLessEqual(len(sentence.split()), 25, sentence)


class Decisions(TempCase):
    """The table of the decisions made without the user."""

    def session(self, sid, **meta):
        sdir = self.state / 'sessions' / sid
        common.write_json(sdir / 'session.json', {'flow': FLOW, **meta})
        common.log_decision(sdir, kind='answer', by='autopilot', prompt='choice',
                            question=f'Pick the review of {sid}', answer='skip', reason='default')

    def test_the_lines_of_the_flow_and_of_its_plan_sessions(self):
        for kind, by, text, reason in (
                ('decision', 'agent', 'Which library? → smtplib', 'trivial: stdlib'),
                ('decision', 'user', 'by the user', None),
                ('change', 'autopilot', 'change c1 · refused: flow-stopping', None),
                ('note', 'autopilot', 'started the conductor (popen)', 'driver_steps = on'),
                ('route', 'agrouter', 'a route', None), ('wake', 'agent', 'a wake-up', None),
                ('switch', 'autopilot', 'an account', None),
                ('sending', 'autopilot', 'a sent answer', None)):
            common.log_decision(self.folder, kind=kind, by=by, text=text, reason=reason)
        common.log_decision(self.folder, kind='note', by='autopilot', question='An old question?',
                            text='question q1 is stale: nothing sent', reason='its prompt is gone')
        self.session('20261211-050000-plan-0001', kind='plan')
        self.session('20261211-050000-plan-0002', kind='plan', step='3')
        self.session('20261211-050000-run-0003', kind='run')
        text = self.explain()
        rows = self.part(text, 'Decisions Made Without the User')
        self.assertEqual(rows[:2], ['| Decision | By | Why |', '|---|---|---|'])
        self.assertEqual(sorted(rows[2:-1]), sorted([
            '| Which library? → smtplib | agent | trivial: stdlib |',
            '| change c1 · refused: flow-stopping | autopilot | no reason given |',
            '| started the conductor (popen) | autopilot | driver_steps = on |',
            '| question q1 is stale: nothing sent | autopilot | its prompt is gone |',
            '| Pick the review of 20261211-050000-plan-0001 → skip | autopilot | default |']))
        self.assertIn('**5 decisions made without the user**', text)
        self.assertNotIn('the epic', text)

    def test_the_oldest_line_comes_first(self):
        for t, text in (('2026-12-11 06:00:00', 'the second'), ('2026-12-11 05:00:00', 'the first')):
            common.append_jsonl(self.folder / 'decisions.jsonl',
                                {'t': t, 'kind': 'decision', 'by': 'auto', 'text': text})
        self.assertEqual([row.split(' | ')[0] for row in simpleexplain.decision_rows(FLOW)[2:]],
                         ['| the first', '| the second'])


class PlanGrammar(unittest.TestCase):
    """The file names of a plan: the **Files:** blocks and the `Files involved` item."""

    def test_the_names_of_one_item(self):
        for text, names in (
                ('`a.py`, `b/c.md`', ['a.py', 'b/c.md']),
                ('`a.py` (`fn`, and `other.py` (or `x.py`))', ['a.py']),
                ('`Dockerfile`', ['Dockerfile']),
                ('`a.py`: `fn` reads it', ['a.py']),
                ('`app/(auth)/page.tsx`', ['app/(auth)/page.tsx']),
                ('src/a.py, src/b.py (only if needed)', ['src/a.py', 'src/b.py']),
                ('none', []), ('the files that use e.g. a name', []), ('', [])):
            with self.subTest(text=text):
                self.assertEqual(simpleexplain.names_in(text), names)

    def test_the_files_block_ends_at_the_first_step_or_other_text(self):
        block = ['**Files:**', '', '- Modify: `a.py`', '* **Create**: `b.py`', '- `c.py`']
        files = [('Modify', 'a.py'), ('Create', 'b.py'), ('', 'c.py')]
        for after in (['- [ ] edit `d.py`'], ['', '- `d.py` is a note'], ['See `d.py`.'],
                      ['```', '- Modify: `d.py`', '```']):
            with self.subTest(after=after):
                self.assertEqual(simpleexplain.file_items([*block, *after]), files)
        self.assertEqual(simpleexplain.file_items(['Files: `a.py`, `b.py`']),
                         [('', 'a.py'), ('', 'b.py')])
        self.assertEqual(simpleexplain.file_items(['- Modify: `a.py`']), [])

    def test_the_context_item_has_its_deeper_lines_only(self):
        text = ('- Files involved:\n  - `a.py` (`fn`)\n  - `fn`: in `b.py`\n'
                '- Patterns: `c.py`\n  - `d.py`\n')
        self.assertEqual(simpleexplain.involved(text), ['a.py', 'b.py'])
        self.assertEqual(simpleexplain.involved('```\n- Files involved: `a.py`\n```\n'), [])


class DecideQuestion(TempCase):
    def question(self, *options, **fields):
        self.details = self.details if hasattr(self, 'details') else Path(
            simpleexplain.write_explain(FLOW, PLAN_REL, 1, place_of()))
        return simpleexplain.decide_question(FLOW, PLAN_REL, self.details,
                                             place_of(*options, **fields))

    def test_the_options_with_both_places(self):
        args = self.question()
        reason = args.pop('reason')
        self.assertEqual(args, {
            'flow': FLOW, 'sender': 'driver', 'question': 'Implement the plan now?',
            'decision': 'decide', 'recommend': 1, 'details_file': str(self.details),
            'options': ['Implement in a new worktree in /work/Send-a-daily-digest from master',
                        f'Implement in a new branch in this checkout ({self.repo})',
                        'Revise the plan', 'Stop here']})
        self.assertEqual(reason, (
            f'The plan is {PLAN_REL}. Recommended place: a new worktree in '
            f'/work/Send-a-daily-digest from master. Why: {WHY}. Files that move to the new '
            f'worktree: `{PLAN_REL}`. When done, I push the branch and open a pull request into '
            'master.'))

    def test_an_unusable_place_is_in_the_reason_and_no_option(self):
        args = self.question(here_option(text='this checkout, branch feature/x'), worktree_option(
            usable=False, reason='the runner makes worktrees only from master'),
            recommended='here', why='already on the feature branch feature/x')
        self.assertEqual(args['options'], [
            f'Implement in this checkout, branch feature/x ({self.repo})',
            'Revise the plan', 'Stop here'])
        self.assertIn('Not possible: a new worktree in /work/Send-a-daily-digest from master '
                      '(the runner makes worktrees only from master).', args['reason'])
        self.assertNotIn('Files that move', args['reason'])

    def test_no_place_gives_no_question(self):
        self.assertIsNone(self.question(
            here_option(usable=False, reason='a rebase is in progress'), worktree_option(
                usable=False, reason='a rebase is in progress'), recommended=None))

    def test_a_long_list_of_moves_is_cut(self):
        moves = [f'src/f{n}.py' for n in range(13)]
        reason = self.question(worktree_option(moves=moves))['reason']
        self.assertIn('`src/f9.py` and 3 more.', reason)
        self.assertNotIn('src/f10.py', reason)

    def test_the_queue_takes_the_question(self):
        questions.add(**self.question())
        q = flows.flow_questions(FLOW)[0]
        self.assertEqual((q['kind'], q['recommend']['choice'], q['decision'], q['from']),
                         ('choice', 1, 'decide', 'driver'))
        self.assertEqual(q['timeout'], timing.load_policy()['decide']['timeout'])
        self.assertEqual(Path(q['details_file']).resolve(), self.details.resolve())
        self.assertEqual(q['details_file'][-len('plan-explain-1.md'):], 'plan-explain-1.md')

    def test_a_new_round_has_a_new_details_file(self):
        names = [Path(simpleexplain.decide_question(
            FLOW, PLAN_REL, simpleexplain.write_explain(FLOW, PLAN_REL, n, place_of()),
            place_of())['details_file']).name for n in (1, 2)]
        self.assertEqual(names, ['plan-explain-1.md', 'plan-explain-2.md'])


class RealPlace(TempCase):
    """The texts with the result of the real `place.implementation_place`."""

    def git(self, *argv):
        subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.com', *argv],
                       cwd=self.repo, check=True, capture_output=True)

    def setUp(self):
        super().setUp()
        self.git('init', '-q', '-b', 'master')
        self.git('commit', '-q', '--allow-empty', '-m', 'first')

    def found(self):
        return place.implementation_place(str(self.repo), plan=str(self.plan), baseline={})

    def test_on_the_default_branch(self):
        found = self.found()
        args = simpleexplain.decide_question(FLOW, PLAN_REL, 'x.md', found)
        wt = next(o for o in found['options'] if o['option'] == 'worktree')
        self.assertEqual(args['options'][0], f"Implement in {wt['text']}")
        self.assertEqual(len(args['options']), 4)
        self.assertIn(f'Files that move to the new worktree: `{PLAN_REL}`.', args['reason'])
        self.assertIn('open a pull request into master.', args['reason'])
        self.assertIn('─► pull request into master\n', self.explain(found=found))

    def test_on_a_feature_branch_the_base_is_its_source(self):
        self.git('checkout', '-q', '-b', 'develop')
        self.git('checkout', '-q', '-b', 'feature/x', 'develop')
        args = simpleexplain.decide_question(FLOW, PLAN_REL, 'x.md', self.found())
        self.assertEqual(args['options'], [
            f'Implement in this checkout, branch feature/x ({self.repo})', 'Revise the plan',
            'Stop here'])
        self.assertIn('open a pull request into develop.', args['reason'])


class PrBody(TempCase):
    HEAD = ['Send a daily digest', '', 'The service sends one digest mail each day. It collects '
            'the new items | of the day.', '']
    TABLE = ['| Task | Title | State |', '|---|---|---|', '| 1 | Collect the items | done |',
             '| 2 | Send the mail | open (1 of 3 steps done) |',
             '| 3 | Write the guide | open (0 of 1 steps done) |', '', '(autopilot)']

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(subprocess, 'Popen',
                                    side_effect=AssertionError('no process starts'))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.wt = self.tmp / 'wt'
        self.wt.mkdir()

    def body(self, **fields):
        self.save_flow(**fields)
        path = Path(simpleexplain.pr_body(FLOW, flows.load_flow(FLOW)))
        self.assertEqual(path, self.folder / 'pr-body.md')
        return path.read_text(encoding='utf-8')

    def test_the_title_the_goal_and_the_state_of_each_task(self):
        self.assertEqual(self.body().splitlines(), self.HEAD + self.TABLE)

    def test_the_plan_is_where_the_run_left_it(self):
        """In the run worktree, or in the `completed/` folder of the worktree or the checkout."""
        ticked, run = PLAN.replace('- [ ]', '- [x]'), {'run': {'path': str(self.wt)}}
        self.plan.unlink()
        for rel, folder, fields in ((PLAN_REL, self.wt, run), (DONE_REL, self.wt, run),
                                    (DONE_REL, self.repo, {})):
            with self.subTest(rel=rel, folder=folder.name):
                path = self.write_plan(ticked, rel, folder)
                lines = self.body(**fields).splitlines()
                self.assertEqual(lines[:4], self.HEAD)
                self.assertEqual([line.rsplit(' | ')[-1] for line in lines[6:9]], ['done |'] * 3)
                path.unlink()

    def test_a_gone_plan_gives_the_facts_of_the_story_record(self):
        self.plan.unlink()
        self.save_story(title='Send a daily digest', goal='One mail each day.')
        self.assertEqual(self.body().splitlines(), [
            'Send a daily digest', '', 'One mail each day.', '',
            'The plan file is not in the run folder: see the commits of the branch.', '',
            '(autopilot)'])
        self.save_story()
        self.assertEqual(self.body().splitlines()[0], f'The plan of flow {FLOW}')

    def test_a_plan_with_no_overview_and_no_tasks(self):
        self.write_plan('# Digest\n')
        self.save_story(title='An old title', goal='One mail each day.')
        self.assertEqual(self.body().splitlines(), [
            'Digest', '', 'One mail each day.', '', 'The plan has no tasks.', '', '(autopilot)'])

    def test_a_long_plan_is_cut_at_a_row(self):
        self.write_plan(f'# {"t" * 500}\n\n## Overview\n\n{"w " * 900}\n\n' + ''.join(
            f'### Task {n}: {"x" * 250}\n\n- [x] a step\n\n' for n in range(1, 301)))
        text = self.body()
        self.assertLessEqual(len(text), conductpr.LIMIT)
        self.assertGreater(len(text), conductpr.LIMIT - 500)  # no row too few
        rows = [line for line in text.splitlines() if line.startswith('| ')][1:]
        self.assertTrue(all(row.endswith('| done |') for row in rows))
        self.assertEqual(text.splitlines()[-3:], [
            f'More tasks: {300 - len(rows)}. See the plan file.', '', '(autopilot)'])
        self.assertEqual(len(text.splitlines()[0]), conductpr.TITLE_LIMIT)

    def test_the_head_of_a_plan_is_its_title_and_its_goal(self):
        self.assertEqual(simpleexplain.head_of(self.plan), (self.HEAD[0], self.HEAD[2]))
        self.assertEqual(simpleexplain.head_of(self.tmp / 'gone.md'), (None, None))


class Limits(TempCase):
    """What the files never hold, and where they are kept."""

    def test_no_secret_key_name_or_value_is_in_a_text(self):
        """The driver adds no line of a config: the texts come from the plan, the place and the
        log."""
        config = f'classifier_api_key = {SECRET}\nnotify_telegram_token = {SECRET}\n'
        for path in (self.home / 'agrouter/config', self.home / 'ralphex/config',
                     self.repo / '.agrouter/config', self.repo / '.ralphex/config'):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(config, encoding='utf-8')
        details = simpleexplain.write_explain(FLOW, PLAN_REL, 1, place_of())
        question = simpleexplain.decide_question(FLOW, PLAN_REL, details, place_of())
        body = simpleexplain.pr_body(FLOW, flows.load_flow(FLOW))
        for text in (Path(details).read_text(encoding='utf-8'), str(question),
                     Path(body).read_text(encoding='utf-8')):
            self.assertNotIn(SECRET, text)
            self.assertFalse([word for word in re.findall(r'\w+', text)
                              if ini.SECRET_KEY.search(word)])

    def test_the_explanation_starts_no_process_but_git(self):
        with mock.patch.object(subprocess, 'Popen', wraps=subprocess.Popen) as popen:
            self.explain()
        argvs = [call.args[0] if call.args else call.kwargs['args']
                 for call in popen.call_args_list]
        self.assertLessEqual({Path(argv[0]).stem for argv in argvs}, {'git'})

    def test_the_state_mirror_takes_the_files(self):
        for name in ('plan-explain-1.md', 'plan-explain-12.md', simpleexplain.BODY,
                     epicexplain.FILE):
            self.assertIsNotNone(mirror._locate(self.folder / name), name)
        for name in ('plan-explain-.md', 'plan-explain-1.md.tmp', 'x-plan-explain-1.md'):
            self.assertIsNone(mirror._locate(self.folder / name), name)


if __name__ == '__main__':
    unittest.main()
