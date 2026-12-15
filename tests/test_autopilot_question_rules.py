"""The autopilot references keep one rule for showing a question: plain text, never a dialog.

A timed question is the last part of the last message, with a push notification, and the turn
ends. A dialog is allowed only for an untimed question. These checks read the docs, so the
rule cannot drift back. They cover the references first and then the five skills.
"""
from pathlib import Path
import re
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / 'autopilot/skills'
REFS = SKILLS / 'autopilot/references'

RULE = 'Showing a Question'
# the files that ask the user and so link to the rule
LINKING = ('hosts.md', 'orchestrator.md', 'response-times.md', 'monitoring.md',
           'preflight.md', 'recovery.md', 'limits.md', 'control.md')
NOTHING_FOLLOWS = re.compile(r'nothing\s+(?:follows|after)', re.I)

# a sentence that names a dialog or a question tool must also forbid it or limit it to an
# untimed question
DIALOG = re.compile(r'AskUserQuestion|question tool|\bdialog\b', re.I)
LIMIT = re.compile(r"\b(never|not|no|only|untimed|stops?|without|instead|else|allowed)\b|n't",
                   re.I)
# an instruction to ask with a dialog, in any wording
INSTRUCTION = re.compile(
    r'\b(?:ask|asks|asking|show|use)\b[^.\n]{0,30}\b(?:with|through|using|via)\b'
    r'[^.\n]{0,20}(?:question tool|AskUserQuestion|dialog)', re.I)


def text(name):
    return (REFS / name).read_text(encoding='utf-8')


def flat(name):
    """The text of a reference with every run of white space cut to one space."""
    return re.sub(r'\s+', ' ', text(name))


def sentences(body):
    """The sentences of a Markdown text: paragraphs joined, then cut after a full stop."""
    flat = re.sub(r'\s+', ' ', body)
    return [s.strip() for s in re.split(r'(?<=[.:;])\s+', flat) if s.strip()]


def dialog_problems(body):
    """The sentences that tell the chat to use a dialog, or name one without a limit."""
    found = []
    for sentence in sentences(body):
        if INSTRUCTION.search(sentence):
            found.append(sentence)
        elif DIALOG.search(sentence) and not LIMIT.search(sentence):
            found.append(sentence)
    return found


def reference_files():
    return sorted(SKILLS.glob('*/references/*.md'))


# the five skills; only these four may name the question dialog tool in `allowed-tools`
SKILL_NAMES = ('autopilot', 'autopilot-plan', 'autopilot-run', 'autopilot-design',
               'autopilot-setup')
DIALOG_SKILLS = ('autopilot', 'autopilot-plan', 'autopilot-run', 'autopilot-setup')
FRONT = re.compile(r'\A---\n(.*?)\n---\n', re.S)


def skill_text(name):
    return (SKILLS / name / 'SKILL.md').read_text(encoding='utf-8')


def skill_parts(name):
    """The front matter and the body of a SKILL.md."""
    whole = skill_text(name)
    match = FRONT.match(whole)
    return match.group(1), whole[match.end():]


def allowed_tools(name):
    front, _ = skill_parts(name)
    line = next(line for line in front.splitlines() if line.startswith('allowed-tools:'))
    return [tool.strip() for tool in line.split(':', 1)[1].split(',')]


def skill_flat(name):
    """The body of a skill with every run of white space cut to one space."""
    return re.sub(r'\s+', ' ', skill_parts(name)[1])


class TheLintFindsADialogInstruction(unittest.TestCase):
    def test_it_flags_an_instruction_to_use_a_dialog(self):
        for bad in ('Ask with the question tool.',
                    "Use the host's question tool when it has one.",
                    'Ask the user through AskUserQuestion.',
                    'Show it in a dialog.'):
            with self.subTest(bad=bad):
                self.assertTrue(dialog_problems(bad), bad)

    def test_it_accepts_a_limit_on_a_dialog(self):
        for good in ('Never use a blocking dialog for a timed question.',
                     'A dialog is for an untimed question only.',
                     'Ask in plain text, not in a dialog.',
                     'Show a timed question in plain text.'):
            with self.subTest(good=good):
                self.assertEqual(dialog_problems(good), [], good)


class HostsHoldsTheRule(unittest.TestCase):
    def setUp(self):
        self.hosts = text('hosts.md')

    def test_the_parts_exist(self):
        for heading in (f'## {RULE}', '### Waking the chat after a question',
                        '### Reminders of runner prompts'):
            self.assertIn(heading, self.hosts)

    def test_the_rule_names_its_steps(self):
        for part in ('last part', 'Open question', '--nudge', '--notify', 'PushNotification',
                     'AP notify', 'REPLAY', 'REPOST', 'NOT SHOWN', '--reply', 'understood: false',
                     'last 5 minutes', 'untimed'):
            with self.subTest(part=part):
                self.assertIn(part, self.hosts)

    def test_the_wake_part_covers_both_hosts(self):
        part = self.hosts.split('### Waking the chat after a question', 1)[1]
        part = part.split('### Reminders of runner prompts', 1)[0]
        for word in ('Claude Code', 'Codex', 'flow next', '--nudge', 'write_stdin'):
            with self.subTest(word=word):
                self.assertIn(word, part)

    def test_the_reminder_part_shows_the_whole_form(self):
        part = self.hosts.split('### Reminders of runner prompts', 1)[1]
        part = part.split('\n## ', 1)[0]
        part = re.sub(r'\s+', ' ', part)
        for word in ('ask-timer wait', 'reminder', 'AP notify', 'ask-timer start --text',
                     'whole stored form'):
            with self.subTest(word=word):
                self.assertIn(word, part)

    def test_the_question_tool_row_allows_only_an_untimed_question(self):
        row = next(line for line in self.hosts.splitlines()
                   if line.startswith('| Question tool'))
        self.assertIn('untimed', row)
        self.assertNotIn('setup, which never runs unattended', row)


class TheReferencesLinkTheRule(unittest.TestCase):
    def test_each_file_that_asks_the_user_links_it(self):
        for name in LINKING:
            with self.subTest(file=name):
                self.assertIn(RULE, text(name))

    def test_each_linking_file_says_that_nothing_follows_the_question(self):
        for name in LINKING:
            with self.subTest(file=name):
                self.assertRegex(text(name), NOTHING_FOLLOWS)

    def test_orchestrator_orders_the_relay(self):
        body = text('orchestrator.md')
        for part in ('last part', 'Open question', 'question shown <qid> --nudge', 'REPLAY',
                     'REPOST', 'NOT SHOWN', '--reply', 'open_block', 'waiting for you'):
            with self.subTest(part=part):
                self.assertIn(part, body)

    def test_a_reminder_shows_the_whole_form_again_and_sends_a_notification(self):
        for name in ('response-times.md', 'monitoring.md'):
            body = text(name)
            with self.subTest(file=name):
                self.assertIn('whole form', body)
                self.assertIn('AP notify', body)

    def test_response_times_describe_the_repost_and_the_reply_words(self):
        body = text('response-times.md')
        for part in ('REPOST', 'a third of its wait', 'built-in default', '--reply', '`wait`',
                     '`never`', 'no auto-answer', 'ask-timer', '--text', 'clock time'):
            with self.subTest(part=part):
                self.assertIn(part, body)

    def test_preflight_splits_untimed_and_timed_questions(self):
        body = text('preflight.md')

        def step(heading):
            part = body.split(f'\n## {heading}\n', 1)[1].split('\n## ', 1)[0]
            return re.sub(r'\s+', ' ', part)

        for word in ('untimed', 'dialog is allowed'):
            self.assertIn(word, step('A Required Item'))
        for heading in ('An Update', 'Optional Items'):
            part = step(heading)
            with self.subTest(step=heading):
                self.assertRegex(part, r'\btimed\b')
                self.assertIn('plain text', part)
                self.assertNotIn('untimed', part)
                self.assertNotIn('dialog is allowed', part)


class NoReferenceTellsTheChatToUseADialog(unittest.TestCase):
    def test_no_reference_uses_a_dialog_for_a_timed_question(self):
        files = reference_files()
        self.assertGreaterEqual(len(files), 17)
        for path in files:
            with self.subTest(file=f'{path.parent.parent.name}/{path.name}'):
                self.assertEqual(dialog_problems(path.read_text(encoding='utf-8')), [])


class TheDesignReviewQuestionHasItsExplanation(unittest.TestCase):
    def test_the_orchestrator_names_the_explain_step(self):
        body = flat('orchestrator.md')
        for part in ('explain and summarize', '--details-file', 'design-review details file',
                     'epic-explain.md'):
            with self.subTest(part=part):
                self.assertIn(part, body)

    def test_only_the_chat_asks_and_each_question_names_who_waits(self):
        # the rule of the old worker brief, now in hosts.md: the conductor and a decision model
        # send each question to the queue
        body = flat('hosts.md')
        self.assertIn('never use a question tool', body)
        self.assertIn('the question names who waits (`--from`)', body)
        self.assertIn('Only the orchestrator chat asks the user', body)


class OnlyFourSkillsMayNameTheDialogTool(unittest.TestCase):
    def test_the_five_skills_exist(self):
        found = sorted(path.parent.name for path in SKILLS.glob('*/SKILL.md'))
        self.assertEqual(found, sorted(SKILL_NAMES))

    def test_the_dialog_tool_is_allowed_only_in_four_skills(self):
        for name in SKILL_NAMES:
            with self.subTest(skill=name):
                self.assertEqual('AskUserQuestion' in allowed_tools(name), name in DIALOG_SKILLS)

    def test_the_design_skill_has_no_dialog_tool_at_all(self):
        front, body = skill_parts('autopilot-design')
        self.assertNotIn('AskUserQuestion', front)
        self.assertNotIn('AskUserQuestion', body)

    def test_the_front_matter_reader_finds_the_tools(self):
        self.assertIn('Bash', allowed_tools('autopilot-design'))
        self.assertIn('Skill', allowed_tools('autopilot-design'))


class EachSkillLinksTheRule(unittest.TestCase):
    def test_each_skill_links_the_rule_and_says_that_nothing_follows_a_question(self):
        for name in SKILL_NAMES:
            body = skill_flat(name)
            with self.subTest(skill=name):
                self.assertIn(f'"{RULE}"', body)
                self.assertIn('hosts.md', body)
                self.assertRegex(body, NOTHING_FOLLOWS)

    def test_each_skill_keeps_its_own_list_of_questions_with_their_kind(self):
        for name in SKILL_NAMES:
            with self.subTest(skill=name):
                self.assertRegex(skill_flat(name), r'(?i)\buntimed\b')
        # the four skills with timed questions list each question and its kind in a table
        for name in ('autopilot', 'autopilot-plan', 'autopilot-run', 'autopilot-design'):
            with self.subTest(skill=name, kind='timed'):
                self.assertIn('| Question | Kind |', skill_parts(name)[1])
                self.assertIn('Timed:', skill_flat(name))
                self.assertIn('Untimed:', skill_flat(name))

    def test_a_timed_question_names_the_last_part_and_the_notification(self):
        for name in ('autopilot', 'autopilot-plan', 'autopilot-run', 'autopilot-design'):
            body = skill_flat(name)
            with self.subTest(skill=name):
                self.assertIn('last part', body)
                self.assertRegex(body, r'push notification|AP notify')

    def test_the_plan_skill_shows_a_critical_prompt_as_the_last_part(self):
        body = skill_flat('autopilot-plan')
        step = body.split('3. Show a critical prompt in plain text', 1)[1].split(' 4. On the', 1)[0]
        for part in ('push notification', 'last part of the last message', 'Nothing follows it'):
            with self.subTest(part=part):
                self.assertIn(part, step)
        self.assertNotIn('worker', step)  # the skill has no worker mode (Story 14)
        self.assertIn('reminder', body.split('5. Keep one `AP next', 1)[1])

    def test_the_run_skill_shows_the_start_question_as_the_last_part(self):
        body = skill_text('autopilot-run').split('## Step 2', 1)[1].split('## Step 3', 1)[0]
        body = re.sub(r'\s+', ' ', body)
        for part in ('run_start', 'ask-timer start', '--text', 'AP notify', 'last part',
                     'Nothing follows it'):
            with self.subTest(part=part):
                self.assertIn(part, body)

    def test_the_run_skill_shows_a_critical_prompt_and_a_reminder(self):
        body = skill_text('autopilot-run').split('## Step 4', 1)[1].split('## Step 5', 1)[0]
        body = re.sub(r'\s+', ' ', body)
        for part in ('last part of the message', 'Showing a Question', '| `reminder` |',
                     'AP notify'):
            with self.subTest(part=part):
                self.assertIn(part, body)

    def test_setup_questions_are_untimed_and_a_dialog_needs_a_recent_message(self):
        body = skill_flat('autopilot-setup')
        for part in ('Every setup question is untimed, except the offer of an optional config '
                     'change.', 'wrote in the last 5 minutes', 'plain text with numbered options',
                     'The offer of an optional config change uses the `preflight` response time, '
                     'plain text and no dialog'):
            with self.subTest(part=part):
                self.assertIn(part, body)
        self.assertEqual(body.count('except the offer'), 1)  # the one exception
        self.assertNotIn("Use the host's question tool when it has one", body)


class NoSkillTellsTheChatToUseADialog(unittest.TestCase):
    def test_no_skill_uses_a_dialog_for_a_timed_question(self):
        for name in SKILL_NAMES:
            with self.subTest(skill=name):
                self.assertEqual(dialog_problems(skill_parts(name)[1]), [])


class TheDesignSkillExplainsTheEpic(unittest.TestCase):
    def setUp(self):
        self.body = skill_text('autopilot-design')
        self.flat = skill_flat('autopilot-design')

    def test_it_names_the_explain_step_and_its_file(self):
        for part in ('explain and summarize', '--details-file', 'epic-explain.md',
                     'design-review details file', 'Reports for the User'):
            with self.subTest(part=part):
                self.assertIn(part, self.flat)

    def test_the_conductor_explains_the_epic_before_the_design_review(self):
        """Story 14: the conductor writes the explanation; the chat shows it before the
        design-review question."""
        watch = self.body.split('## Step 2', 1)[1].split('## Step 3', 1)[0]
        watch = re.sub(r'\s+', ' ', watch)
        for part in ('The conductor writes `<flow_dir>/epic-explain.md` with no model before the '
                     'design-review question', 'compact built-in report',
                     'Show it in short form, with a link to the full epic, before the question'):
            with self.subTest(part=part):
                self.assertIn(part, watch)

    def test_the_old_review_file_is_gone(self):
        self.assertNotIn('epic-review.md', self.body)

    def test_the_chat_writes_no_draft_of_its_own(self):
        """Story 14: the runner writes the drafts, so no draft round and no draft explanation of
        the chat stays."""
        for part in ('epic-draft-', 'large draft round', '--approve-design'):
            with self.subTest(part=part):
                self.assertNotIn(part, self.body)
        self.assertIn('The runner drafts the design and writes the approved epic.', self.flat)

    def test_the_task_description_is_asked_in_plain_text(self):
        step1 = re.sub(r'\s+', ' ', self.body.split('## Step 1', 1)[1].split('## Step 2', 1)[0])
        self.assertIn('in one open question in plain text (untimed), before the flow starts', step1)

    def test_the_driver_and_the_skill_use_the_same_file_name(self):
        for name in ('driver.md', 'orchestrator.md'):
            with self.subTest(file=name):
                self.assertIn('epic-explain.md', text(name))


class TheDriverDocNamesTheNewCommands(unittest.TestCase):
    def test_driver_md_names_each_part(self):
        body = text('driver.md')
        for part in ('--reply', '--nudge', '--notify', 'AP notify', 'REPOST', 'NOT SHOWN',
                     'waiting for you', 'question_open', 'warning', 'open_block', 'understood',
                     '`start --text`', '`text`', 'no-tool', 'qshow.py', 'waiting.py',
                     'qnudge.py'):
            with self.subTest(part=part):
                self.assertIn(part, body)

    def test_driver_md_has_no_reminder_mark_left(self):
        self.assertNotIn('`REMINDER`', text('driver.md'))
        self.assertNotIn('REMINDER', text('orchestrator.md'))


if __name__ == '__main__':
    unittest.main()
