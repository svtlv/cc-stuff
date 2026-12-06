"""The autopilot references keep one rule for showing a question: plain text, never a dialog.

A timed question is the last part of the last message, with a push notification, and the turn
ends. A dialog is allowed only for an untimed question. These checks read the docs, so the
rule cannot drift back. Task 5 of the story adds the checks of the skills.
"""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / 'autopilot/skills'
REFS = SKILLS / 'autopilot/references'

RULE = 'Showing a Question'
# the files that ask the user and so link to the rule
LINKING = ('hosts.md', 'orchestrator.md', 'worker.md', 'response-times.md', 'monitoring.md',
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
        self.assertIn('untimed', body)
        self.assertIn('timed', body)
        missing = body.split('`missing_tools` is not empty', 1)[1].split('`updates` is not empty', 1)[0]
        self.assertIn('dialog is allowed', missing)
        for step in ('`updates` is not empty', '`setup_incomplete` is not empty'):
            part = body.split(step, 1)[1].split('\n5. ', 1)[0]
            with self.subTest(step=step):
                self.assertIn('plain text', part)


class NoReferenceTellsTheChatToUseADialog(unittest.TestCase):
    def test_no_reference_uses_a_dialog_for_a_timed_question(self):
        files = reference_files()
        self.assertGreaterEqual(len(files), 17)
        for path in files:
            with self.subTest(file=f'{path.parent.parent.name}/{path.name}'):
                self.assertEqual(dialog_problems(path.read_text(encoding='utf-8')), [])


class TheDesignReviewQuestionHasItsExplanation(unittest.TestCase):
    def test_worker_and_orchestrator_name_the_explain_step(self):
        for name in ('worker.md', 'orchestrator.md'):
            body = text(name)
            for part in ('explain-summarize', '--details-file', 'design-review details file',
                         'epic-explain.md'):
                with self.subTest(file=name, part=part):
                    self.assertIn(part, body)

    def test_the_worker_never_uses_a_dialog_and_names_who_waits(self):
        body = flat('worker.md')
        self.assertIn('never use a question tool or a dialog', body)
        self.assertIn('names the worker that waits', body)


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
