"""Autopilot: `[timeouts] decide = 0` means that nobody is asked the implement question."""
import os
from pathlib import Path
import re
import shlex
import sys
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / 'autopilot/skills/autopilot/scripts/autopilot.py'
sys.path.insert(0, str(DRIVER.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from autopilot_driver import (  # noqa: E402
    common, flows, flowwatch, questions, templates, timing, watch)
from test_autopilot_flows import FlowRepo  # noqa: E402
from test_autopilot_guard import own_sleep  # noqa: E402
from test_autopilot_questions import Killed, default_policy  # noqa: E402

PLACE = 'Implement Story 1 → implement in /work/story-1'
SKILLS = ROOT / 'autopilot/skills'
DRIVER_DOC = 'autopilot/references/driver.md'
ORCHESTRATOR = 'autopilot/references/orchestrator.md'
SETUP = 'autopilot-setup/SKILL.md'
TIMES = 'autopilot-setup/references/response-times-setup.md'
RUN = 'autopilot-run/SKILL.md'


def doc(rel):
    return (SKILLS / rel).read_text(encoding='utf-8')


def section(rel, start, end=None):
    """The text between two headings of a skill document, on one line."""
    body = doc(rel).split(f'\n{start}', 1)[1]
    if end:
        body = body.split(f'\n{end}', 1)[0]
    return re.sub(r'\s+', ' ', body)


def documented(rel, start, **values):
    """The driver arguments of the command in rel that starts with start, with the
    <placeholders> filled in: `story_or_plan` fills <story or plan>."""
    block = start + doc(rel).split(start, 1)[1].split('```', 1)[0]
    argv = shlex.split(block.replace('\\\n', ' '))[1:]  # without `AP`
    for name, value in values.items():
        argv = [a.replace(f"<{name.replace('_', ' ')}>", value) for a in argv]
    return argv


class Decide(FlowRepo):
    """A flow with the built-in response times; set_decide overrides the `decide` timeout."""

    def setUp(self):
        super().setUp()
        default_policy(self)
        self.env['AUTOPILOT_TIMEOUTS'] = ''
        self.flow = flows.start_flow('simple', 'add caching', str(self.repo))['flow']

    def set_decide(self, value):
        os.environ['AUTOPILOT_TIMEOUTS'] = f'decide={value}'  # default_policy puts it back
        self.env['AUTOPILOT_TIMEOUTS'] = f'decide={value}'

    def add(self, question='Implement the plan?', decision='decide', **kw):
        kw.setdefault('kind', 'yesno')
        kw.setdefault('recommend', 1)
        return questions.add(self.flow, 'simple-1', question, 'the plan is small', decision, **kw)

    def log_not_asked(self, text=PLACE):
        """The command that a worker runs in place of the implement question."""
        self.ap('log', '--flow', self.flow, '--kind', 'decision', '--by', 'auto', '--question',
                'Implement Story 1?', '--text', text, '--reason', timing.NOT_ASKED)

    def next(self):
        return flowwatch.flow_next(self.flow, 0)  # one check, no wait

    def log_lines(self):
        return common.read_jsonl(self.state / 'flows' / self.flow / 'decisions.jsonl')


class Policy(Decide):

    def test_zero_and_now_mean_a_zero_timeout_without_a_reminder(self):
        for value in ('0', '0s', 'now', ' NOW '):
            with self.subTest(value=value):
                self.set_decide(value)
                rule = timing.load_policy()['decide']
                self.assertEqual((rule['timeout'], rule['remind_before']), (0, None))

    def test_the_default_stays_an_hour_with_a_reminder(self):
        rule = timing.load_policy()['decide']
        self.assertEqual((rule['timeout'], rule['remind_before']), (3600, 900))

    def test_the_config_template_names_the_zero(self):
        self.assertIn('# decide: implement or stop after the plan explanation; 0: do not ask',
                      templates.autopilot_template())


class Queue(Decide):

    def test_a_decide_question_is_answered_at_once_by_auto(self):
        self.set_decide('0')
        first = self.add('Which store?', 'choice', kind=None, options=['SQLite', 'Files'])
        out = self.add()  # not the head: it is answered all the same
        self.assertEqual((out['state'], out['position']), ('answered', None))
        self.assertEqual((out['answer']['by'], out['answer']['summary'], out['answer']['reason']),
                         ('auto', 'yes', timing.NOT_ASKED))
        listed = questions.list_questions(self.flow)
        self.assertEqual((listed['head'], listed['open']), (first['qid'], 1))
        self.assertEqual([(d['kind'], d['by'], d['reason'], d['qid']) for d in self.log_lines()],
                         [('answer', 'auto', timing.NOT_ASKED, out['qid'])])

    def test_the_default_still_asks(self):
        out = self.add()
        self.assertEqual((out['state'], out['head']), ('open', True))
        self.assertEqual(questions.poll(self.flow)[1]['qid'], out['qid'])
        self.assertEqual(self.log_lines(), [])

    def test_a_zero_wait_of_another_decision_still_asks(self):
        os.environ['AUTOPILOT_TIMEOUTS'] = 'choice=0'  # default_policy puts it back
        out = self.add('Which store?', 'choice', kind=None, options=['SQLite', 'Files'])
        self.assertEqual((out['state'], self.log_lines()), ('open', []))

    def test_a_question_without_a_recommendation_still_waits(self):
        self.set_decide('0')
        out = self.add('No place for the run?', kind='question', recommend=None)
        self.assertEqual((out['state'], out['never_expires']), ('open', True))
        self.assertIsNone(questions.shown(out['qid'])['auto_answer_in_s'])

    def test_the_cli_reads_the_repository_config(self):
        self.write('.autopilot/config', '[timeouts]\ndecide = 0\n')
        out = self.ap('question', 'add', '--flow', self.flow, '--from', 'simple-1', '--kind',
                      'yesno', '--question', 'Implement the plan?', '--recommend', '1',
                      '--reason', 'the plan is small', '--decision', 'decide')
        self.assertEqual((out['state'], out['answer']['by']), ('answered', 'auto'))

    def stopped_add(self):
        """A decide question whose add stopped after it saved the record."""
        self.set_decide('0')
        with unittest.mock.patch.object(questions, 'settle', side_effect=Killed('answer')):
            with self.assertRaises(Killed):
                self.add()
        q, = flows.flow_questions(self.flow)
        self.assertEqual(q['state'], 'open')
        return q

    def test_the_next_queue_call_finishes_a_stopped_add(self):
        qid = self.stopped_add()['qid']
        found, head, _ = questions.poll(self.flow)
        self.assertIsNone(head)
        self.assertEqual([(q['qid'], q['state'], q['answer']['by'], q['answer']['reason'])
                          for q in found], [(qid, 'answered', 'auto', timing.NOT_ASKED)])

    def test_a_stuck_journal_keeps_the_question_open(self):
        qid = self.stopped_add()['qid']
        ops = common.make_dirs(self.state / 'flows' / self.flow / 'ops')
        common.write_text_atomic(ops / f'answer-{qid}.json', 'not json')
        found, head, _ = questions.poll(self.flow)
        self.assertEqual((head['qid'], found[0]['state']), (qid, 'open'))


class Watch(Decide):

    def test_the_worker_log_makes_no_question_and_is_posted_once(self):
        self.set_decide('0')
        self.log_not_asked()
        self.assertEqual(flows.flow_questions(self.flow), [])
        line = f'⏩ {PLACE} (decide = 0)'
        out = self.next()
        self.assertEqual((out['updates'], out['heartbeat'], out['question']), ([line], False, None))
        self.assertIn(line, flowwatch.flow_text(out).splitlines())
        to_post = common.read_json(self.state / 'flows' / self.flow / watch.TO_POST)
        self.assertEqual(to_post['lines'], [line])
        again = self.next()
        self.assertEqual((again['updates'], again['heartbeat']), ([], True))
        self.log_not_asked('Implement Story 2 → implement in /work/story-2')
        self.assertEqual(self.next()['updates'],
                         ['⏩ Implement Story 2 → implement in /work/story-2 (decide = 0)'])

    def test_the_line_ends_the_wait_of_flow_next(self):
        self.next()  # the cursor has the current state
        self.log_not_asked()
        waited = unittest.mock.Mock(side_effect=AssertionError('flow next waited'))
        with own_sleep(flowwatch, waited):
            out = flowwatch.flow_next(self.flow, 60)
        self.assertEqual(out['updates'], [f'⏩ {PLACE} (decide = 0)'])

    def test_another_auto_decision_is_not_posted(self):
        self.ap('log', '--flow', self.flow, '--kind', 'decision', '--by', 'auto', '--text',
                'took the default', '--reason', 'no reply')
        self.assertEqual(self.next()['updates'], [])

    def test_an_answered_question_is_not_shown_as_a_timeout(self):
        self.set_decide('0')
        self.add()
        out = self.next()
        self.assertEqual(out['updates'], [])  # the closed question is its one line
        text = flowwatch.flow_text(out)
        self.assertIn('⏩ Implement the plan? → yes (decide = 0)', text.splitlines())
        self.assertNotIn('⏱', text)
        self.assertNotIn('⏩', flowwatch.flow_text(self.next()))


class Report(Decide):

    def test_the_decisions_are_without_the_user_but_are_no_timeouts(self):
        self.set_decide('0')
        self.log_not_asked()
        self.add()
        self.ap('log', '--flow', self.flow, '--kind', 'decision', '--by', 'auto', '--text',
                'took the default', '--reason', 'no reply')
        out = self.ap('report', '--flow', self.flow)
        self.assertEqual(sorted((d['chosen'], d['by'], d['reason']) for d in out['without_user']),
                         sorted([(PLACE, 'auto', timing.NOT_ASKED),
                                 ('yes', 'auto', timing.NOT_ASKED),
                                 ('took the default', 'auto', 'no reply')]))
        self.assertEqual([d['chosen'] for d in out['timeouts']], ['took the default'])


class ConductorCommands(Decide):
    """The commands that the conductor runs for `decide = 0` and for a run with no place."""

    def test_a_flow_decision_of_decide_zero_gives_the_posted_line(self):
        # the decision that the conductor writes for `decide = 0`, through the documented command
        self.ap('log', '--flow', self.flow, '--kind', 'decision', '--by', 'auto',
                '--question', 'Implement Story 1?', '--text', PLACE, '--reason', 'decide = 0')
        self.assertEqual(self.next()['updates'], [f'⏩ {PLACE} (decide = 0)'])
        self.assertEqual(flows.flow_questions(self.flow), [])

    def test_the_recovery_question_waits_with_no_deadline(self):
        self.set_decide('0')
        out = self.ap('question', 'add', '--flow', self.flow, '--from', 'driver',
                      '--kind', 'question', '--question',
                      'No place for the run: HEAD is detached. Fix it, then reply.',
                      '--reason', 'HEAD is detached', '--decision', 'recovery')
        self.assertEqual((out['state'], out['decision'], out['recommended']),
                         ('open', 'recovery', None))
        shown = self.ap('question', 'shown', out['qid'])
        self.assertEqual((shown['never_expires'], shown['auto_answer_in_s']), (True, None))
        found, head, _ = questions.poll(self.flow)
        self.assertEqual((head['qid'], head['auto_answer_in_s']), (out['qid'], None))


class DocumentedCommands(Decide):
    """The commands that the documents give work with the driver as written."""

    def test_the_run_skill_log_command_writes_the_session_decision(self):
        sdir = common.make_dirs(self.state / 'sessions' / '20261201-120000-run-1')
        common.write_json(sdir / 'session.json', {'kind': 'run', 'flow': self.flow})
        self.ap(*documented(RUN, 'AP log <session>', session=sdir.name, plan='the plan',
                            place='this worktree'))
        line, = common.read_jsonl(sdir / 'decisions.jsonl')
        self.assertEqual((line['by'], line['reason'], line['text']),
                         ('auto', timing.NOT_ASKED,
                          'Implement the plan → implement in this worktree'))


class Config(Decide):

    def set_wait(self, value, file='.autopilot/config'):
        self.ap('config-set', str(file), 'decide', '--section', 'timeouts', '--value', value)

    def wait_time(self):
        return self.ap('policy')['policy']['decide']['timeout']

    def test_config_set_zero_makes_the_policy_show_zero(self):
        self.assertEqual(self.wait_time(), 3600)
        self.set_wait('0')
        self.assertEqual(self.wait_time(), 0)

    def test_a_global_zero_needs_a_wait_in_the_repository_file(self):
        user_file = Path(self.tmp.name) / 'user-autopilot-config'
        self.env['AUTOPILOT_CONFIG'] = str(user_file)
        self.set_wait('0', user_file)
        self.set_wait('0')
        self.ap('config-unset', '.autopilot/config', 'decide', '--section', 'timeouts')
        self.assertEqual(self.wait_time(), 0)  # the user's file still sets it
        self.set_wait('1h')
        self.assertEqual(self.wait_time(), 3600)


class Documents(unittest.TestCase):

    def has(self, text, *parts):
        for part in parts:
            with self.subTest(part=part):
                self.assertIn(part, text)

    def test_the_conductor_has_the_rule_in_the_driver_reference(self):
        # the rule of the old worker brief, now with its owner: the SIMPLE stages of the conductor
        rules = section(DRIVER_DOC, '### The SIMPLE Stages', '### The State Mirror')
        self.has(rules, 'With `decide = 0`, the flow goes from `plan` to `decide` at once.',
                 'With `[timeouts] decide = 0` there is no explanation and no question.',
                 'The conductor takes the recommended place and writes one decision `by auto` '
                 'with the reason `decide = 0`.', '`flow next` shows it as a `⏩` line.')

    def test_no_place_waits_for_the_user_with_no_timer(self):
        rules = section(DRIVER_DOC, '### The SIMPLE Stages', '### The State Mirror')
        self.has(rules, 'When no place can hold the run (`recommended: null`), one driver question '
                        'has no recommendation and no timer.',
                 '| `no-place` | No place can hold the run |')
        self.has(section(RUN, '### Where the Run Works', '## Step 3'),
                 '| Detached HEAD, rebase or merge in progress | None (`recommended: null`) | None: '
                 'show `why` and stop until the user fixes it |')

    def test_the_orchestrator_leaves_the_policy_to_the_conductor(self):
        # Story 14: the conductor reads `decide`; the chat fills no worker brief with it
        self.has(section(ORCHESTRATOR, '## Start the Flow', '## Keep the Base Checkout Clean'),
                 'The conductor reads the `decide` timeout itself', '`[timeouts] decide = 0`',
                 'no implement question', 'An epic always asks the design-review question')
        self.assertNotIn('| Implement |', doc(ORCHESTRATOR))
        self.has(section(ORCHESTRATOR, '## Watch the Flow', '## Relay a Question'),
                 '| `⏩ ... (decide = 0)` | Post it as one line.',
                 'without the implement question')

    def test_the_run_skill_starts_no_ask_timer_only_with_decide_zero(self):
        step = section(RUN, '## Step 2', '## Step 3')
        self.has(step, 'skip the start question and start no `ask-timer`',
                 '`⏩ Implement <plan> → implement in <place> (decide = 0)`',
                 'With any other `decide` value, the default too, ask the start question.',
                 'Run `ask-timer start` with `--decision run_start`')

    def test_the_autopilot_skill_names_the_exception(self):
        skill = 'autopilot/SKILL.md'
        self.has(section(skill, '## Step 3', '## Step 4'), 'The exception is `[timeouts] decide = 0`')
        self.has(section(skill, '## Rules', '## Output Language'),
                 'The one exception is `decide = 0`')

    def test_the_references_and_the_readme_document_the_value(self):
        self.has(section('autopilot/references/response-times.md', '## Policy',
                         '## Three Kinds of Timers'),
                 '`decide = 0` (also `0s`, `now`)', '`AUTOPILOT_TIMEOUTS="decide=2h',
                 '`decide` also takes `0`, `0s` or `now`')
        self.has((ROOT / 'autopilot/README.md').read_text(encoding='utf-8'),
                 '| Implement without asking |', 'With `decide = 0` it skips')
        self.has(doc('autopilot/references/report.md'), '"autopilot, not asked"')

    def test_setup_offers_both_choices_and_checks_the_result(self):
        self.has(section(SETUP, '## Stage 4b', '## Stage 5'),
                 'Follow `references/response-times-setup.md`', '(`decide = 0`)')
        stage = re.sub(r'\s+', ' ', doc(TIMES))
        self.has(stage, '| Ask before each implementation (default', '| Implement without asking |',
                 'AP config-set <file> decide --section timeouts --value 0',
                 'AP config-unset <file> decide --section timeouts', '(only when the file exists)',
                 'After the implement choice, read `AP policy`', 'timeout is still 0',
                 'a `decide` timeout that is not 0', 'Name that source',
                 'AP config-set .autopilot/config decide --section timeouts --value 1h',
                 'read `AP policy` again', '`AUTOPILOT_TIMEOUTS` sets it')
        self.has(doc('autopilot-setup/references/reconfigure.md'),
                 '"Ask before each implementation"', '"Implement without asking"')


if __name__ == '__main__':
    unittest.main()
