"""Story 4: the built-in explanation of an epic (`epicexplain`) and the design-review question.

Each test has its own temporary state folder, home, config and repository folder. No test starts
a conductor, a runner, a model or a watchdog. The kill test runs one short Python process that
ends at the crash point of the state write.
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
SCRIPTS = ROOT / 'autopilot/skills/autopilot/scripts'
sys.path.insert(0, str(SCRIPTS))
from autopilot_driver import common, epicexplain, flows, questions, timing  # noqa: E402

FLOW = 'flow-20261210-050000-abcd'
EPIC_REL = 'docs/designs/20261210-digest.md'
KILLED = 137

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


def run_python(code, env=None):
    """Run code in a new interpreter that imports the driver package."""
    prelude = f'import sys; sys.path.insert(0, {str(SCRIPTS)!r})\n'
    return subprocess.run([sys.executable, '-c', prelude + textwrap.dedent(code)],
                          capture_output=True, text=True, timeout=60,
                          env={**os.environ, **(env or {})})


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
    def test_the_file_has_each_part_of_the_layout(self):
        text = self.explain()
        for heading in ('# Send a daily digest', '## Summary', '## Explanation',
                        '### The Stories', '### The Waves', '### The Graph',
                        '### Open Questions per Story', '### Decisions Made Without the User'):
            self.assertIn(f'\n{heading}\n' if heading != '# Send a daily digest' else heading,
                          text)
        self.assertTrue(text.startswith('# Send a daily digest\n'))

    def test_the_goal_is_two_sentences_of_the_goal_section(self):
        text = self.explain()
        self.assertIn('The service sends one digest mail each day. It collects the new items '
                      'of the day.', text)
        self.assertNotIn('A third sentence', text)
        self.assertNotIn('a list item', text)
        self.assertNotIn('a second mail', text)  # the Non-goals sub-heading ends the goal

    def test_the_story_table_has_each_story_with_its_link(self):
        text = self.explain()
        self.assertIn('| Story | Title | Depends on | Done when |', text)
        lines = EPIC.split('\n')
        for sid, title, deps, done in (
                ('1', 'Collect the items', 'none', 'a test gives the items of one day.'),
                ('2', 'Write the mail template', 'none', 'a test renders the template.'),
                ('3', 'Send the digest', '1', 'a test sends one mail with the items.')):
            line = next(n for n, x in enumerate(lines, 1) if x.startswith(f'### Story {sid} '))
            self.assertIn(f'| [{sid}]({EPIC_REL}:{line}) | {title} | {deps} | {done} |', text)

    def test_the_waves_and_the_graph_with_its_note(self):
        text = self.explain()
        self.assertIn('| 1 | 1 (Collect the items), 2 (Write the mail template) | '
                      'the start of the epic |', text)
        self.assertIn('| 2 | 3 (Send the digest) | wave 1 is merged |', text)
        graph = re.search(r'### The Graph\n\n```\n(.*?)\n```\n\n(\*\*Note:\*\* [^\n]+)', text,
                          re.S)
        self.assertIsNotNone(graph, text)
        self.assertEqual(graph.group(1).split('\n'), [
            'wave 1  ── [1] Collect the items',
            '        ── [2] Write the mail template',
            'wave 2  ── [3] Send the digest  ◀── 1'])
        self.assertIn('at most 3 at the same time', graph.group(2))

    def test_the_open_questions_per_story(self):
        text = self.explain()
        self.assertIn('| 1 | 1 | Which time zone sets the day? |', text)
        self.assertIn('| 3 | 2 | Which mail server sends the digest? |', text)

    def test_the_decisions_made_without_the_user(self):
        common.log_decision(common.flow_dir(FLOW), kind='decision', by='agent',
                            text='Which mail library? → smtplib', reason='trivial: stdlib')
        common.log_decision(common.flow_dir(FLOW), kind='decision', by='user', text='by the user')
        common.log_decision(common.flow_dir(FLOW), kind='note', by='agent', text='a note')
        design = self.state / 'sessions' / '20261210-050000-plan-0001'
        other = self.state / 'sessions' / '20261210-050000-plan-0002'
        for sdir, mode in ((design, 'design'), (other, None)):
            common.write_json(sdir / 'session.json', {'kind': 'plan', 'flow': FLOW,
                                                      **({'mode': mode} if mode else {})})
            common.log_decision(sdir, kind='answer', by='autopilot', prompt='choice',
                                question=f'Pick the review of {sdir.name}', answer='skip',
                                reason='the default of the design review')
        text = self.explain()
        part = text.split('### Decisions Made Without the User', 1)[1]
        self.assertIn('| Plain text mail | agent | Works in each client | the epic |', part)
        self.assertNotIn('One digest each day', part)  # the user decided it
        self.assertIn('| Which mail library? → smtplib | agent | trivial: stdlib | the flow |',
                      part)
        self.assertIn(f'| Pick the review of {design.name} → skip | autopilot | '
                      'the default of the design review | the flow |', part)
        self.assertNotIn(other.name, part)  # not a design session
        self.assertNotIn('by the user', part)
        self.assertNotIn('a note', part)
        self.assertIn('**3 decisions made without the user**', text)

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

    def test_a_missing_epic_still_gives_a_file(self):
        text = self.explain('docs/designs/gone.md')
        self.assertIn('# The epic docs/designs/gone.md', text)
        self.assertIn('cannot read the epic file', text)

    def test_an_absolute_epic_path_gives_the_same_file(self):
        self.assertEqual(self.explain(str(self.epic)), self.explain())

    def test_the_fixed_sentences_have_25_words_or_fewer(self):
        text = self.explain()
        prose, fenced = [], False
        for line in text.split('\n'):
            if line.startswith('```'):
                fenced = not fenced
                continue
            if fenced or line.startswith(('|', '#')) or not line.strip():
                continue
            prose.append(re.sub(r'\[([^\]]*)\]\([^)]*\)', r'\1', line).lstrip('- '))
        for sentence in re.split(r'(?<=[.!?])\s+', ' '.join(prose)):
            self.assertLessEqual(len(sentence.split()), 25, sentence)


class Cycle(unittest.TestCase):
    """A dependency cycle: its stories are in no wave, and the report says so."""

    STEPS = [{'id': '1', 'title': 'Collect', 'depends_on': ['2']},
             {'id': '2', 'title': 'Send', 'depends_on': ['1']}]

    def test_the_wave_table_names_the_stories_of_the_cycle(self):
        self.assertEqual(epicexplain.wave_rows(self.STEPS, [])[-1],
                         '| none | 1, 2 | never: a dependency cycle stops them |')

    def test_the_graph_puts_them_under_no_wave(self):
        self.assertEqual(epicexplain.graph_lines(self.STEPS, []), [
            'no wave  ── [1] Collect  ◀── 2',
            '         ── [2] Send  ◀── 1'])


class WriteKill(TempCase):
    """A kill in the write leaves the old file or no file, never a part of the new one."""

    def write_killed(self):
        return run_python(f'''
            from autopilot_driver import epicexplain
            epicexplain.write_explain({FLOW!r}, {EPIC_REL!r})
            ''', env={'AUTOPILOT_CRASH_AT': 'state-write.tmp'})

    def assert_no_part(self, target):
        names = [p.name for p in target.parent.iterdir() if p.name.endswith('.md')]
        self.assertEqual(names, [target.name] if target.exists() else [])

    def test_a_first_write_killed_before_the_rename_leaves_no_file(self):
        target = self.state / 'flows' / FLOW / 'epic-explain.md'
        res = self.write_killed()
        self.assertEqual(res.returncode, KILLED, res.stderr)
        self.assertFalse(target.exists())
        self.assert_no_part(target)

    def test_a_kill_before_the_rename_keeps_the_old_file(self):
        old = self.explain()
        self.write_epic(EPIC.replace('Send a daily digest', 'A new title'))
        res = self.write_killed()
        self.assertEqual(res.returncode, KILLED, res.stderr)
        target = self.state / 'flows' / FLOW / 'epic-explain.md'
        self.assertEqual(target.read_text(encoding='utf-8'), old)
        self.assert_no_part(target)


class DesignQuestion(TempCase):
    def test_the_arguments_of_the_design_review_question(self):
        details = self.state / 'flows' / FLOW / 'epic-explain.md'
        args = epicexplain.design_question(FLOW, EPIC_REL, details)
        self.assertEqual(args, {
            'flow': FLOW, 'sender': 'driver', 'question': 'Start the stories of this epic?',
            'reason': epicexplain.REASON, 'decision': 'design', 'recommend': 1,
            'details_file': str(details), 'approve_design': str(self.epic)})

    def test_an_absolute_epic_path_stays(self):
        args = epicexplain.design_question(FLOW, str(self.epic), 'x.md')
        self.assertEqual(args['approve_design'], str(self.epic))

    def test_the_question_is_a_design_review_with_yes_recommended(self):
        details = epicexplain.write_explain(FLOW, EPIC_REL)
        view = questions.add(**epicexplain.design_question(FLOW, EPIC_REL, details))
        self.assertNotIn('warning', view)
        q = flows.flow_questions(FLOW)[0]
        self.assertEqual((q['kind'], q['options'], q['recommend']['summary'], q['decision']),
                         ('yesno', ['yes', 'no'], 'yes', 'design'))
        self.assertEqual(q['design_review']['path'], EPIC_REL)
        self.assertEqual(Path(q['details_file']).resolve(), Path(details).resolve())
        self.assertEqual(q['from'], 'driver')


if __name__ == '__main__':
    unittest.main()
