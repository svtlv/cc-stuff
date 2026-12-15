"""Story 15: the texts of a SIMPLE flow with no model (`simpleexplain`): the plan explanation, the
decide question and the pull request body.

Each test has its own temporary state folder, home, config and repository folder. No test starts a
conductor, a runner, a model or a watchdog. Only `RealPlace` makes a Git repository.
"""
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import textwrap
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
from autopilot_driver import common, flows, ini, simpleexplain, timing  # noqa: E402

FLOW = 'flow-20261211-050000-abcd'
PLAN_REL = 'docs/plans/20261211-digest.md'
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


if __name__ == '__main__':
    unittest.main()
