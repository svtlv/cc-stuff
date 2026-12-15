"""Story 4: the built-in explanation of an epic (`epicexplain`) and the design-review question.

Each test has its own temporary state folder, home, config and repository folder. No test starts
a conductor, a runner, a model or a watchdog. The kill test runs one short Python process that
ends at the crash point of the state write.
"""
import os
from pathlib import Path
import shutil
import sys
import tempfile
import textwrap
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'autopilot/skills/autopilot/scripts'
sys.path.insert(0, str(SCRIPTS))
from autopilot_driver import common, epicexplain, timing  # noqa: E402

FLOW = 'flow-20261210-050000-abcd'
EPIC_REL = 'docs/designs/20261210-digest.md'
EPIC = textwrap.dedent('''\
    # Send a daily digest

    | | |
    |---|---|
    | Status | draft |

    ## 1. Goal

    The service sends one digest mail each day. It collects the new items of the day.
    A third sentence that the explanation leaves out.

    - a list item that is no sentence

    ### Non-goals

    - a second mail each day

    ## 2. Today

    No digest exists.

    ## 3. Target architecture

    A job collects the items and a mailer sends them.

    ## 4. Implementation steps

    ```
    1 ──> 3
    2
    ```

    **Note:** story 3 needs story 1.

    ### Story 1 — Collect the items

    The job reads the items of the day.

    **Depends on:** none
    **Done when:** a test gives the items of one day.

    ### Story 2 — Write the mail template

    **Depends on:** none
    **Done when:** a test renders the template.

    ### Story 3 — Send the digest

    **Depends on:** 1
    **Done when:** a test sends one mail with the items.

    ## 5. Open questions

    | # | Story | Question | Proposed default |
    |---|---|---|---|
    | 1 | 1 | Which time zone sets the day? | UTC |
    | 2 | 3 | Which mail server sends the digest? | the local server |

    ## 6. Decision log

    | Decision | Alternatives considered | Why | Decided by |
    |---|---|---|---|
    | One digest each day | One mail each item | The user wants less mail | user |
    | Plain text mail | HTML mail | Works in each client | agent |
    ''')


class TempCase(unittest.TestCase):
    """A temporary state folder, home, config and a repository folder with the epic."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='ap-epicexplain-')).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.state, self.repo, self.home = (self.tmp / n for n in ('state', 'repo', 'home'))
        for folder in (self.state, self.repo, self.home):
            folder.mkdir()
        env = mock.patch.dict(os.environ, {
            'AUTOPILOT_STATE_DIR': str(self.state), 'HOME': str(self.home),
            'USERPROFILE': str(self.home), 'AUTOPILOT_CONFIG': str(self.tmp / 'autopilot.config'),
            'AUTOPILOT_LAUNCH_METHOD': 'popen', 'AUTOPILOT_TIMEOUTS': ''})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop('AUTOPILOT_CRASH_AT', None)
        paths = mock.patch.object(timing, 'autopilot_config_paths', lambda repo=None: [])
        paths.start()
        self.addCleanup(paths.stop)
        self.epic = self.write_epic(EPIC)
        common.write_json(common.flow_dir(FLOW, create=True) / 'flow.json',
                          {'flow': FLOW, 'kind': 'complex', 'state': 'active', 'stage': 'design',
                           'repo': str(self.repo)})

    def write_epic(self, text, rel=EPIC_REL):
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
        return path

    def explain(self, epic=EPIC_REL):
        path = Path(epicexplain.write_explain(FLOW, epic))
        self.assertEqual(path, self.state / 'flows' / FLOW / 'epic-explain.md')
        return path.read_text(encoding='utf-8')


class WriteExplain(TempCase):
    def test_an_epic_with_missing_sections_still_gives_a_file(self):
        self.write_epic('# Only a title\n\nSome text.\n')
        text = self.explain()
        self.assertTrue(text.strip())
        self.assertIn('# Only a title', text)
        self.assertIn('has no Goal section', text)
        self.assertIn('The epic has no stories.', text)
        self.assertIn('No graph: the epic has no stories.', text)
        self.assertIn('No open question names a story.', text)
        self.assertIn('No decision was made without the user.', text)
        self.assertIn('**Design check: redesign', text)

    def test_an_absolute_epic_path_gives_the_same_file(self):
        self.assertEqual(self.explain(str(self.epic)), self.explain())


if __name__ == '__main__':
    unittest.main()
