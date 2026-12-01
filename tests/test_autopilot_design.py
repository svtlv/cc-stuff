"""Autopilot 2: design (epic) files: steps, `design check`, dependency waves and the step table."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / 'autopilot/skills/autopilot/scripts/autopilot.py'
FIXTURES = Path(__file__).resolve().parent / 'fixtures'
sys.path.insert(0, str(DRIVER.parent))
from autopilot_driver import design  # noqa: E402

# a complete svtlv-like design: 1 -> 2, 3, 4 -> 5 -> 6a -> 6b; 7 after 3 and 6a
COMPLETE = textwrap.dedent('''\
    # Digest platform — design

    | | |
    |---|---|
    | Status | Not started. |
    | Date | 2026-12-01 |

    ## 1. Goal

    Every user gets their own digests.

    ### Non-goals

    - No billing.

    ## 2. Today

    One digest for one operator.

    ## 3. Target architecture

    Each service owns its data; CoreAI connects them.

    ## 4. Implementation stories

    ```
    1 Catalog ──┬──▶ 2 Setups ────┐
                ├──▶ 3 Users ─────┼──▶ 5 Wiring ──▶ 6a Actions ──▶ 6b Setup
                └──▶ 4 Scheduler ─┘                    └──▶ 7 Memory (also after 3)
    ```
    **Note:** 2, 3 and 4 run in parallel after 1. Memory (7) needs the users of 3 and the chat
    plumbing of 6a.

    ### Story 1 — Crawler catalog
    **Depends on:** none

    - Sources live in a database.
    - **Done when:** the crawler reads its channels from the database.

    ### Story 2 — Digest setups
    **Depends on:** 1

    - Setups, sources and destinations.
    - **Done when:** the seeded setup holds every current source.

    ### Step 3 - User service
    **Depends on:** Story 1

    - People and their logins.

    #### Notes for the plan

    The service has no caller yet.

    **Done when:** one login gives one user.

    ### Story 4 – Scheduler
    **Depends on:** `1`

    - **Done when:** each setup has one schedule job.

    ### Story 5 — CoreAI wiring
    **Depends on:** 2, 3 and 4

    - **Done when:** the seeded setup runs through the new path.

    ### Story 6a — Assistant actions
    **Depends on:** 5

    - **Done when:** a user subscribes from the chat.

    ### Story 6b — Setup and recommendations
    **Depends on:** 6a

    - **Done when:** a new user gets a feed through setup.

    ### Story 7 — Memory in chat
    **Depends on:** 3, 6a (chat plumbing)

    **Done when:** a remembered preference shows up in the next digest
    and `forget` removes it.

    ## 5. Open questions, settled per step

    | # | Step | Question | Proposed default |
    |---|---|---|---|
    | 1 | 2 | Feed caps? | None |

    ## 6. Decision log

    | Decision | Why |
    |---|---|
    | gRPC inside | Reuse the contracts. |
''')
COMPLETE_WAVES = [['1'], ['2', '3', '4'], ['5'], ['6a'], ['6b', '7']]
EXAMPLE_IDS = ['1', '2', '3', '4', '5', '6a', '6b', '7', '8']
# what each required section becomes when it is taken out of COMPLETE
WITHOUT_SECTION = {
    'status table': ('| Status | Not started. |\n', ''),
    'Goal': ('## 1. Goal', '## 1. Purpose'),
    'Non-goals': ('### Non-goals', '### Limits'),
    'Today': ('## 2. Today', '## 2. Background'),
    'Target architecture': ('## 3. Target architecture', '## 3. Architecture'),
    'Implementation steps': ('## 4. Implementation stories', '## 4. Stories'),
    'Open questions': ('## 5. Open questions, settled per step', '## 5. Questions'),
    'Decision log': ('## 6. Decision log', '## 6. Decisions'),
}


def steps_of(text):
    steps, problems = design.parse_steps(text)
    return steps


def flat(steps):
    return [{k: v for k, v in s.items() if k != 'line'} for s in steps]


def simple_steps(*deps):
    """Steps 1..n from one Depends on list per step."""
    return [{'id': str(i), 'depends_on': [str(x) for x in d]} for i, d in enumerate(deps, 1)]


class DesignFile(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def check(self, text, name='design.md'):
        path = Path(self.tmp.name) / name
        path.write_bytes(text.encode('utf-8'))
        return design.check_design(path)


class Steps(DesignFile):

    def test_a_complete_design_is_ready(self):
        found = self.check(COMPLETE)
        self.assertEqual((found['verdict'], found['problems']), ('ready', []))
        self.assertEqual(found['title'], 'Digest platform — design')
        self.assertEqual([s['id'] for s in found['steps']],
                         ['1', '2', '3', '4', '5', '6a', '6b', '7'])
        self.assertEqual(found['waves'], COMPLETE_WAVES)

    def test_fields_and_scope_of_each_step(self):
        steps = {s['id']: s for s in steps_of(COMPLETE)}
        self.assertEqual({sid: s['depends_on'] for sid, s in steps.items()}, {
            '1': [], '2': ['1'], '3': ['1'], '4': ['1'], '5': ['2', '3', '4'], '6a': ['5'],
            '6b': ['6a'], '7': ['3', '6a']})
        self.assertEqual(steps['1']['done_when'], 'the crawler reads its channels from the database.')
        self.assertEqual(steps['7']['done_when'], 'a remembered preference shows up in the next '
                                                  'digest and `forget` removes it.')
        self.assertEqual(steps['1']['scope'], '- Sources live in a database.')
        # a level-4 heading stays in the step; the fields never are part of the scope
        self.assertIn('#### Notes for the plan', steps['3']['scope'])
        self.assertIn('The service has no caller yet.', steps['3']['scope'])
        self.assertNotIn('Done when', steps['3']['scope'])
        self.assertNotIn('Depends on', steps['3']['scope'])
        self.assertEqual(steps['3']['done_when'], 'one login gives one user.')

    def test_story_and_step_headings_with_any_dash_in_one_parser(self):
        steps = {s['id']: s for s in steps_of(COMPLETE)}
        self.assertEqual(steps['1']['keyword'], 'Story')
        self.assertEqual((steps['3']['keyword'], steps['3']['title']), ('Step', 'User service'))
        self.assertEqual((steps['4']['keyword'], steps['4']['title']), ('Story', 'Scheduler'))
        self.assertEqual(steps['2']['title'], 'Digest setups')

    def test_ids_with_letters(self):
        text = COMPLETE.replace('### Story 6b', '### Story 6B').replace(
            '**Depends on:** 3, 6a (chat plumbing)', '**Depends on:** 3, Story 6A')
        steps = {s['id']: s for s in steps_of(text)}
        self.assertIn('6b', steps)
        self.assertEqual(steps['7']['depends_on'], ['3', '6a'])
        self.assertEqual(self.check(text)['waves'], COMPLETE_WAVES)

    def test_a_field_inside_a_code_block_does_not_count(self):
        text = COMPLETE.replace('**Depends on:** 6a\n', '```\n**Depends on:** 6a\n```\n')
        found = self.check(text)
        self.assertEqual(found['verdict'], 'redesign')
        self.assertEqual(len(found['problems']), 1)
        self.assertTrue(found['problems'][0].startswith('Story 6b has no **Depends on:** line'))

    def test_a_heading_in_a_code_block_is_no_step(self):
        text = COMPLETE.replace('## 5. Open questions', '```\n### Story 9 — Example\n```\n\n'
                                '## 5. Open questions')
        self.assertEqual([s['id'] for s in self.check(text)['steps']][-1], '7')

    def test_missing_fields_are_reported_per_step_with_a_fix_hint(self):
        text = COMPLETE.replace('**Depends on:** 6a\n', '').replace(
            '- **Done when:** a user subscribes from the chat.\n', '')
        found = self.check(text)
        self.assertEqual(found['verdict'], 'redesign')
        self.assertEqual(len(found['problems']), 2)
        self.assertIn('Story 6a has no **Done when:** line: add one "**Done when:**',
                      found['problems'][0])
        self.assertIn('Story 6b has no **Depends on:** line: add "**Depends on:** none"',
                      found['problems'][1])
        self.assertIsNone({s['id']: s for s in found['steps']}['6b']['depends_on'])

    def test_unreadable_depends_on_and_two_field_lines(self):
        text = COMPLETE.replace('**Depends on:** 5\n', '**Depends on:** after the wiring\n')
        found = self.check(text)
        self.assertEqual(len(found['problems']), 1)
        self.assertIn('Story 6a: cannot read "after the wiring"', found['problems'][0])
        text = COMPLETE.replace('**Depends on:** 5\n', '**Depends on:** 5\n**Depends on:** 4\n')
        self.assertIn('Story 6a has 2 **Depends on:** lines: keep one', self.check(text)['problems'])

    def test_a_heading_that_is_almost_a_step(self):
        text = COMPLETE.replace('### Story 6b — Setup', '### Story 6b: Setup')
        problems = self.check(text)['problems']
        self.assertTrue(any('is not a step heading' in p and 'Story 6b: Setup' in p
                            for p in problems), problems)

    def test_no_steps(self):
        text = COMPLETE.split('### Story 1')[0] + COMPLETE.split('and `forget` removes it.\n')[1]
        found = self.check(text)
        self.assertEqual(found['verdict'], 'redesign')
        self.assertEqual(len(found['problems']), 1)
        self.assertTrue(found['problems'][0].startswith('no steps'))
        self.assertEqual((found['steps'], found['waves']), ([], []))

    def test_a_missing_file(self):
        found = design.check_design(Path(self.tmp.name) / 'none.md')
        self.assertEqual(found['verdict'], 'redesign')
        self.assertIn('file not found', found['problems'][0])


class Dependencies(DesignFile):

    def test_duplicate_ids(self):
        text = COMPLETE.replace('### Story 4 – Scheduler', '### Story 2 – Scheduler')
        problems = self.check(text)['problems']
        self.assertEqual(len(problems), 2)
        self.assertRegex(problems[0], r'^duplicate step id 2 \(lines \d+, \d+\): give each')
        self.assertEqual(problems[1], 'Story 5 depends on 4, which is not a step of this design')

    def test_an_unknown_dependency(self):
        text = COMPLETE.replace('**Depends on:** 2, 3 and 4', '**Depends on:** 2, 3, 9')
        found = self.check(text)
        self.assertEqual(found['problems'],
                         ['Story 5 depends on 9, which is not a step of this design'])
        # it never ends, so the step never gets ready
        states = dict.fromkeys(['1', '2', '3', '4'], 'done')
        self.assertEqual(design.ready(steps_of(text), states), [])
        self.assertEqual(found['waves'], COMPLETE_WAVES)

    def test_a_cycle(self):
        text = COMPLETE.replace('**Depends on:** 1\n\n- Setups', '**Depends on:** 5\n\n- Setups')
        found = self.check(text)
        self.assertEqual(found['verdict'], 'redesign')
        self.assertEqual(found['problems'], ['dependency cycle: 2 needs 5, 5 needs 2: remove one '
                                             'of these dependencies'])
        # the steps of the cycle and the steps after them are in no wave
        self.assertEqual(found['waves'], [['1'], ['3', '4']])

    def test_each_cycle_is_reported_once(self):
        text = COMPLETE.replace('**Depends on:** none\n', '**Depends on:** 6a\n')
        problems = self.check(text)['problems']
        self.assertEqual(problems, [f'dependency cycle: 1 needs 6a, 6a needs 5, 5 needs {sid}, '
                                    f'{sid} needs 1: remove one of these dependencies'
                                    for sid in ('2', '3', '4')])
        self.assertEqual(self.check(text)['waves'], [])

    def test_a_step_that_needs_itself(self):
        text = COMPLETE.replace('**Depends on:** 6a\n', '**Depends on:** 6a, 6b\n')
        found = self.check(text)
        self.assertEqual(found['problems'],
                         ['dependency cycle: 6b needs 6b: remove one of these dependencies'])
        self.assertEqual(found['waves'], COMPLETE_WAVES[:-1] + [['7']])

    def test_waves(self):
        self.assertEqual(design.waves(steps_of(COMPLETE)), COMPLETE_WAVES)
        self.assertEqual(design.waves(simple_steps([], [], [1])), [['1', '2'], ['3']])
        self.assertEqual(design.waves([]), [])


class ReadySteps(unittest.TestCase):

    def setUp(self):
        self.steps = steps_of(COMPLETE)

    def test_ready_sets_along_the_graph(self):
        done = {}
        self.assertEqual(design.ready(self.steps, done), ['1'])
        done['1'] = 'done'
        self.assertEqual(design.ready(self.steps, done), ['2', '3', '4'])
        done.update({'2': 'done', '3': 'done', '4': 'done'})
        self.assertEqual(design.ready(self.steps, done), ['5'])
        done.update({'5': 'done', '6a': 'done'})
        self.assertEqual(design.ready(self.steps, done), ['6b', '7'])

    def test_a_step_waits_for_every_dependency(self):
        states = {sid: 'done' for sid in ('1', '2', '4', '5', '6a')}
        states['3'] = 'running'
        self.assertEqual(design.ready(self.steps, states), ['6b'])

    def test_only_queued_steps_get_ready(self):
        for state in ('planning', 'running', 'merging', 'done', 'failed', 'blocked'):
            with self.subTest(state=state):
                self.assertNotIn('1', design.ready(self.steps, {'1': state}))
        self.assertEqual(design.ready(self.steps, {'1': 'done', '2': 'blocked', '3': 'failed'}),
                         ['4'])

    def test_at_most_three_active_steps(self):
        steps = simple_steps([], [], [], [], [])
        self.assertEqual(design.ready(steps, {}), ['1', '2', '3'])
        self.assertEqual(design.ready(steps, {'1': 'running', '2': 'merging'}), ['3'])
        self.assertEqual(design.ready(steps, {'1': 'running', '2': 'planning', '3': 'merging'}), [])
        self.assertEqual(design.ready(steps, {'1': 'done', '2': 'failed'}), ['3', '4', '5'])
        self.assertEqual(design.MAX_ACTIVE, 3)

    def test_states_as_dicts(self):
        states = {'1': {'state': 'done', 'plan': 'p.md'}, '2': {'state': 'running'}}
        self.assertEqual(design.ready(self.steps, states), ['3', '4'])

    def test_a_step_without_depends_on_never_gets_ready(self):
        steps = [{'id': '1', 'depends_on': None}, {'id': '2', 'depends_on': []}]
        self.assertEqual(design.ready(steps, {}), ['2'])


class SvtlvExample(DesignFile):
    """The real svtlv design (a full copy), before and after the conversion."""

    def test_the_example_lacks_only_depends_on_and_one_done_when(self):
        found = design.check_design(FIXTURES / 'svtlv-design-example.md')
        self.assertEqual(found['verdict'], 'redesign')
        self.assertEqual([s['id'] for s in found['steps']], EXAMPLE_IDS)
        expected = [f'Step {sid} has no **Depends on:** line' for sid in EXAMPLE_IDS] + [
            'Step 8 has no **Done when:** line']
        self.assertEqual(len(found['problems']), len(expected), found['problems'])
        for problem, start in zip(found['problems'], expected):
            self.assertTrue(problem.startswith(start + ': add '), problem)

    def test_the_converted_example_is_ready_with_the_waves_of_its_graph(self):
        found = design.check_design(FIXTURES / 'svtlv-design-example-converted.md')
        self.assertEqual((found['verdict'], found['problems']), ('ready', []))
        self.assertEqual([s['id'] for s in found['steps']], EXAMPLE_IDS)
        self.assertEqual(found['waves'], [['1', '3', '4'], ['2'], ['5'], ['6a'], ['6b', '7'], ['8']])
        deps = {s['id']: s['depends_on'] for s in found['steps']}
        self.assertEqual(deps['5'], ['2', '3', '4'])
        self.assertEqual(deps['8'], ['6b', '7'])

    def test_the_conversion_adds_only_the_fields(self):
        before = (FIXTURES / 'svtlv-design-example.md').read_text(encoding='utf-8').splitlines()
        after = (FIXTURES / 'svtlv-design-example-converted.md').read_text(encoding='utf-8').splitlines()
        added = [line for line in after if line not in before]
        self.assertEqual(len([a for a in added if a.startswith('**Depends on:** ')]), 9)
        self.assertEqual(len([a for a in added if a.startswith('- **Done when:** ')]), 1)
        self.assertEqual([a for a in added if a.strip() and '**Depends on:**' not in a
                          and '**Done when:**' not in a], [])


class Sections(DesignFile):

    def test_one_problem_per_removed_section(self):
        for name, (old, new) in WITHOUT_SECTION.items():
            with self.subTest(section=name):
                self.assertIn(old, COMPLETE)
                found = self.check(COMPLETE.replace(old, new))
                self.assertEqual(found['verdict'], 'redesign')
                self.assertEqual(len(found['problems']), 1, found['problems'])
                self.assertIn(name, found['problems'][0])
                self.assertTrue(found['problems'][0].startswith('missing'))

    def test_implementation_steps_need_a_graph_and_a_note(self):
        graph = COMPLETE[COMPLETE.index('```\n1 Catalog'):COMPLETE.index('**Note:**')]
        problems = self.check(COMPLETE.replace(graph, ''))['problems']
        self.assertEqual(len(problems), 1)
        self.assertIn('Implementation steps has no graph', problems[0])
        problems = self.check(COMPLETE.replace('**Note:** 2, 3 and 4', '2, 3 and 4'))['problems']
        self.assertEqual(len(problems), 1)
        self.assertIn('Implementation steps has no **Note:**', problems[0])

    def test_a_status_row_after_the_first_section_does_not_count(self):
        text = COMPLETE.replace('| Status | Not started. |\n', '').replace(
            '## 2. Today\n', '## 2. Today\n\n| | |\n|---|---|\n| Status | x |\n')
        self.assertEqual(len(self.check(text)['problems']), 1)


class StepTable(unittest.TestCase):
    STATES = {'1': {'state': 'done', 'plan': 'docs/plans/completed/20261201-catalog.md',
                    'branch': 'feature/digest-1-catalog',
                    'pr': 'https://github.com/o/r/pull/12'},
              '2': {'state': 'running', 'branch': 'feature/digest-2-setups'},
              '3': 'planning'}

    def setUp(self):
        self.steps = steps_of(COMPLETE)

    def test_the_table_goes_under_the_head_table(self):
        text = design.render_steps(COMPLETE, self.steps, self.STATES)
        lines = text.splitlines()
        start = lines.index(design.TABLE_START)
        self.assertEqual(lines[start - 2:start], ['| Date | 2026-12-01 |', ''])
        end = lines.index(design.TABLE_END)
        self.assertEqual(lines[end + 1:end + 3], ['', '## 1. Goal'])
        self.assertEqual(lines[start + 1:start + 3], list(design.TABLE_HEAD))
        rows = lines[start + 3:end]
        self.assertEqual(len(rows), 8)
        self.assertEqual(rows[0], '| 1 | Crawler catalog | none | done | '
                                  '`docs/plans/completed/20261201-catalog.md` | '
                                  '`feature/digest-1-catalog` | [#12](https://github.com/o/r/pull/12) |')
        self.assertEqual(rows[1], '| 2 | Digest setups | 1 | running | — | '
                                  '`feature/digest-2-setups` | — |')
        self.assertEqual(rows[2], '| 3 | User service | 1 | planning | — | — | — |')
        self.assertEqual(rows[4], '| 5 | CoreAI wiring | 2, 3, 4 | queued | — | — | — |')
        # nothing else changed, and the design is still ready
        self.assertEqual(text.replace('\n'.join(lines[start:end + 1]) + '\n\n', ''), COMPLETE)
        self.assertEqual(flat(steps_of(text)), flat(self.steps))

    def test_a_render_again_replaces_the_table(self):
        once = design.render_steps(COMPLETE, self.steps, self.STATES)
        twice = design.render_steps(once, self.steps, dict(self.STATES, **{'2': 'done'}))
        self.assertEqual(twice.count(design.TABLE_START), 1)
        self.assertEqual(twice.count(design.TABLE_END), 1)
        self.assertIn('| 2 | Digest setups | 1 | done |', twice)
        self.assertNotIn('| 2 | Digest setups | 1 | running |', twice)
        self.assertEqual(design.render_steps(twice, self.steps, self.STATES), once)

    def test_the_table_is_never_read_back(self):
        text = design.render_steps(COMPLETE, self.steps, {})
        edited = text.replace('| 7 | Memory in chat | 3, 6a |', '| 7 | Memory in chat | 1 |') \
            .replace(design.TABLE_END, '| 9 | Fake | none | done | — | — | — |\n'
                     + design.TABLE_END)
        self.assertEqual(flat(steps_of(edited)), flat(self.steps))
        self.assertNotIn('| 9 | Fake', design.render_steps(edited, self.steps, {}))

    def test_without_a_head_table_the_table_goes_under_the_title(self):
        text = '# Title\n\nIntro text.\n\n## Goal\n'
        out = design.render_steps(text, self.steps[:1], {})
        self.assertTrue(out.startswith('# Title\n\n' + design.TABLE_START + '\n'), out)
        self.assertTrue(out.endswith(design.TABLE_END + '\n\nIntro text.\n\n## Goal\n'), out)

    def test_markers_in_a_code_block_and_a_lone_marker(self):
        text = COMPLETE.replace('## 6. Decision log', '```\n' + design.TABLE_START + '\n'
                                + design.TABLE_END + '\n```\n\n## 6. Decision log')
        out = design.render_steps(text, self.steps, {})
        self.assertEqual(out.count(design.TABLE_START), 2)
        self.assertLess(out.index(design.TABLE_START), out.index('## 1. Goal'))
        lone = COMPLETE.replace('## 2. Today', design.TABLE_END + '\n\n## 2. Today')
        out = design.render_steps(lone, self.steps, {})
        self.assertEqual(out.count(design.TABLE_END), 1)
        self.assertLess(out.index(design.TABLE_END), out.index('## 1. Goal'))

    def test_windows_line_ends_and_cell_text(self):
        steps = [{'id': '1', 'title': 'Read | write', 'depends_on': []},
                 {'id': '2', 'title': 'Two', 'depends_on': None}]
        out = design.render_steps(COMPLETE.replace('\n', '\r\n'), steps,
                                  {'1': {'state': 'queued', 'pr': 'https://gitlab.com/o/r/-/merge_requests/7'}})
        self.assertNotIn('\n', out.replace('\r\n', ''))
        self.assertIn('| 1 | Read \\| write | none | queued | — | — | '
                      '[#7](https://gitlab.com/o/r/-/merge_requests/7) |', out)
        self.assertIn('| 2 | Two | — | queued |', out)


class StepQuestions(unittest.TestCase):
    """The Open questions rows that a step's plan settles, and the plan description."""

    def numbers(self, text, sid):
        return [q['#'] for q in design.step_questions(text, sid)]

    def test_rows_by_the_step_column_of_the_svtlv_example(self):
        text = (FIXTURES / 'svtlv-design-example-converted.md').read_text(encoding='utf-8')
        self.assertEqual(self.numbers(text, '1'), ['2', '7'])
        self.assertEqual(self.numbers(text, '2'), ['1', '6', '11'])
        self.assertEqual(self.numbers(text, '3'), ['13'])
        self.assertEqual(self.numbers(text, '6a'), ['3', '4', '5', '10'])
        # "1 / 6b" names two steps; "6B" is the same id as "6b"
        self.assertEqual(self.numbers(text, '6B'), ['7', '8', '9', '12'])
        self.assertEqual(self.numbers(text, '5'), [])
        row = design.step_questions(text, '3')[0]
        self.assertEqual(list(row), ['#', 'Step', 'Question', 'Proposed default'])
        self.assertTrue(row['Question'].startswith('How is the Telegram login stored'))

    def test_rows_by_a_mention_when_the_table_has_no_step_column(self):
        text = COMPLETE.replace(
            '| # | Step | Question | Proposed default |\n|---|---|---|---|\n| 1 | 2 | Feed caps? | None |',
            '| Question | Default |\n|:---|---:|\n| Feed caps for Story 2? | None |\n'
            '| Retry \\| backoff in step 6A? | 3 tries |\n| Which story 23 fields? | all |')
        self.assertEqual(design.step_questions(text, '2'),
                         [{'Question': 'Feed caps for Story 2?', 'Default': 'None'}])
        self.assertEqual(design.step_questions(text, '6a'),
                         [{'Question': 'Retry | backoff in step 6A?', 'Default': '3 tries'}])
        self.assertEqual(design.step_questions(text, '3'), [])

    def test_tables_outside_open_questions_and_in_code_blocks_do_not_count(self):
        text = COMPLETE.replace('| gRPC inside | Reuse the contracts. |',
                                '| Step 2 owns it | Story 2. |')
        text = text.replace('| 1 | 2 | Feed caps? | None |',
                            '| 1 | 2 | Feed caps? | None |\n\n```\n| 9 | 2 | In code? | x |\n```')
        self.assertEqual(self.numbers(text, '2'), ['1'])

    def test_the_step_description(self):
        brief = design.step_brief(COMPLETE, '3', 'docs/designs/20261201-digest.md')
        self.assertTrue(brief.startswith(
            'Step 3 — User service, one story of the epic docs/designs/20261201-digest.md: '
            'read its section "### Step 3" and the parts of the epic it names.'), brief)
        self.assertIn(' Scope: - People and their logins. #### Notes for the plan The service '
                      'has no caller yet. ', brief)
        self.assertIn(' Depends on: 1 (merged before this story starts). ', brief)
        self.assertTrue(brief.endswith(' Done when: one login gives one user.'), brief)
        self.assertNotIn('Open questions', brief)
        self.assertNotIn('\n', brief)

    def test_the_step_description_with_its_open_questions(self):
        brief = design.step_brief(COMPLETE, '2', 'd.md')
        self.assertIn(' Depends on: 1 (merged ', brief)
        self.assertTrue(brief.endswith(
            ' Done when: the seeded setup holds every current source. Open questions assigned '
            'to this story (settle each one in the plan and record the answer): (1) #: 1; '
            'Step: 2; Question: Feed caps?; Proposed default: None.'), brief)
        first = design.step_brief(COMPLETE, '1', 'd.md')
        self.assertIn(' Depends on: none. ', first)
        text = (FIXTURES / 'svtlv-design-example-converted.md').read_text(encoding='utf-8')
        brief = design.step_brief(text, '6a', 'docs/designs/20261104-multi-user-digest.md')
        self.assertIn(' (1) #: 3; Step: 6a; Question: Should a new allowed user', brief)
        self.assertIn(' (4) #: 10; Step: 6a; ', brief)
        self.assertNotIn('\n', brief)

    def test_a_long_scope_is_cut_and_an_unknown_step_has_no_description(self):
        text = COMPLETE.replace('- People and their logins.', '- ' + 'word ' * 600)
        brief = design.step_brief(text, '3', 'd.md', limit=100)
        scope = brief.split(' Scope: ', 1)[1].split(' Depends on:', 1)[0]
        self.assertTrue(scope.endswith(' ... (the rest is in the epic)'), scope)
        self.assertLessEqual(len(scope), 100 + len(' ... (the rest is in the epic)'))
        self.assertIsNone(design.step_brief(COMPLETE, '9', 'd.md'))


class DesignCommand(unittest.TestCase):

    def drive(self, *args):
        with tempfile.TemporaryDirectory() as elsewhere:
            res = subprocess.run([sys.executable, str(DRIVER), *args], cwd=elsewhere,
                                 capture_output=True, text=True, encoding='utf-8', timeout=60)
        self.assertEqual(res.returncode, 0, res.stderr)
        return json.loads(res.stdout.strip().splitlines()[-1])

    def test_design_check(self):
        path = FIXTURES / 'svtlv-design-example-converted.md'
        out = self.drive('design', 'check', str(path))
        self.assertEqual((out['verdict'], out['design']), ('ready', str(path)))
        self.assertEqual(out['waves'][0], ['1', '3', '4'])
        self.assertEqual(set(out['steps'][0]), {'id', 'title', 'depends_on', 'done_when', 'line'})
        out = self.drive('design', 'check', str(FIXTURES / 'svtlv-design-example.md'))
        self.assertEqual((out['verdict'], len(out['problems'])), ('redesign', 10))


if __name__ == '__main__':
    unittest.main()
