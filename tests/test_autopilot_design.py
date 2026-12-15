"""Autopilot 2: design (epic) files: steps, `design check`, dependency waves, the step table,
the epic format of the autopilot-design skill and the epic draft questions through the flow
queue."""
from pathlib import Path
import sys
import tempfile
import textwrap
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / 'autopilot/skills/autopilot/scripts/autopilot.py'
FORMAT = ROOT / 'autopilot/skills/autopilot-design/references/design-format.md'
sys.path.insert(0, str(DRIVER.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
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


def flat(steps):
    return [{k: v for k, v in s.items() if k != 'line'} for s in steps]


class DesignFile(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def check(self, text, name='design.md'):
        path = Path(self.tmp.name) / name
        path.write_bytes(text.encode('utf-8'))
        return design.check_design(path)


class Steps(DesignFile):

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


class Dependencies(DesignFile):

    def test_each_cycle_is_reported_once(self):
        text = COMPLETE.replace('**Depends on:** none\n', '**Depends on:** 6a\n')
        problems = self.check(text)['problems']
        self.assertEqual(problems, [f'dependency cycle: 1 needs 6a, 6a needs 5, 5 needs {sid}, '
                                    f'{sid} needs 1: remove one of these dependencies'
                                    for sid in ('2', '3', '4')])
        self.assertEqual(self.check(text)['waves'], [])


def format_doc():
    return FORMAT.read_text(encoding='utf-8')


def required_parts():
    """{part: (what design check reads, the problem)} of "The Required Parts" of design-format.md."""
    part = format_doc().split('\n## The Required Parts\n', 1)[1].split('\n## ', 1)[0]
    rows = [line.split(' | ') for line in part.splitlines()
            if line.startswith('| ') and not line.startswith('| Part |')]
    return {cells[0][2:]: (cells[1], cells[2][:-2]) for cells in rows}


class DesignFormat(DesignFile):
    """references/design-format.md of the autopilot-design skill: the runner writes the epic, so
    the reference keeps the parts that `design check` reads, the story rules and the conversion
    (Story 14: no template)."""

    def test_the_graph_and_the_note_problems_are_the_ones_of_design_check(self):
        _, problem = required_parts()['Implementation steps']
        graph = COMPLETE[COMPLETE.index('```\n1 Catalog'):COMPLETE.index('**Note:**')]
        for text, named in ((COMPLETE.replace(graph, ''), 'has no graph'),
                            (COMPLETE.replace('**Note:** 2, 3', '2, 3'), 'has no **Note:**')):
            with self.subTest(problem=named):
                self.assertIn(f'`{named}`', problem)
                self.assertIn(named, self.check(text)['problems'][0])


if __name__ == '__main__':
    unittest.main()
