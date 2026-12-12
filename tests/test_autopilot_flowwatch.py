"""Autopilot 2: the flow watcher (flow next), worker leases, flow list and the wake paths."""
import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import types
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / 'autopilot/skills/autopilot/scripts/autopilot.py'
sys.path.insert(0, str(DRIVER.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from autopilot_driver import (  # noqa: E402
    account, acctswitch, changes, chataccount, common, conductrec, epicmerge, flows, flowtext,
    flowwatch, hooks, publish, questions, switchreport, timing, wake, watch)
from autopilot_driver.supervisor import attention  # noqa: E402
from autopilot_driver.supervisor.attention import AttentionMixin  # noqa: E402
from autopilot_driver.timing import NOT_ASKED  # noqa: E402
import autopilot_ready  # noqa: E402
from test_autopilot_flows import FlowRepo, git  # noqa: E402
from test_autopilot_questions import default_policy  # noqa: E402


def load_policy_remind(key):
    """The remind_before of a policy key (the built-in value, no overrides)."""
    return questions.load_policy()[key]['remind_before']


TAB = {'kind': 'tmux', 'handle': '%1', 'bin': '/usr/bin/tmux', 'socket': None}


def dead_pid():
    """The pid of a process that has exited."""
    proc = subprocess.Popen([sys.executable, '-c', 'pass'])
    proc.wait()
    return proc.pid


class FlowState(FlowRepo):
    """A flow and fake runner sessions of it (no supervisor), in this process."""

    def make_session(self, flow, name, step=None, status='running', pid=None, events=(),
                     started=None, **meta):
        sdir = self.state / 'sessions' / name
        (sdir / 'inbox').mkdir(parents=True)
        common.write_json(sdir / 'session.json', {
            'kind': meta.pop('kind', 'run'), 'flow': flow, 'repo': str(self.repo),
            'target': 'docs/plans/x.md', 'owner': meta.pop('owner', None),
            'queue_prompts': True, **({'step': step} if step is not None else {}), **meta})
        events = list(events)
        common.write_json(sdir / 'state.json', {
            'status': status, 'pid': os.getpid() if pid is None else pid,
            'seq': events[-1]['seq'] if events else 0, 'events': events,
            'started': common.now() if started is None else started})
        return sdir

    def add_events(self, sdir, *events):
        st = common.read_json(sdir / 'state.json')
        st['events'] += list(events)
        st['seq'] = events[-1]['seq']
        common.write_json(sdir / 'state.json', st)


class Clocked(FlowState):
    """flow next with a clock the test moves: each poll of the watcher moves it by POLL_S."""

    def setUp(self):
        super().setUp()
        default_policy(self)
        self.clock = 1_000_000.0
        for mod in (questions, flowwatch, flows, watch):
            patcher = unittest.mock.patch.object(mod, 'now', lambda: self.clock)
            patcher.start()
            self.addCleanup(patcher.stop)
        for patcher in (
                unittest.mock.patch.object(flowwatch, 'time', types.SimpleNamespace(
                    sleep=self.tick)),
                unittest.mock.patch.object(common, 'now', lambda: self.clock)):
            patcher.start()
            self.addCleanup(patcher.stop)
        os.environ['CLAUDE_CODE_SESSION_ID'] = 'chat-1'
        self.flow = flows.start_flow('simple', 'add caching', str(self.repo))['flow']

    def tick(self, seconds):
        self.clock += seconds

    def next(self, timeout=3, flow=None):
        return flowwatch.flow_next(flow or self.flow, timeout)

    def add(self, question='Which store?', **kw):
        kw.setdefault('options', ['SQLite', 'Files'])
        kw.setdefault('recommend', 1)
        return questions.add(self.flow, kw.pop('sender', 'plan-1'), question, 'fewer services',
                             kw.pop('decision', 'choice'), **kw)['qid']


class FlowText(unittest.TestCase):
    """The exact text of a `flow next` report, with every kind of line."""

    def test_flowwatch_still_offers_the_text_and_the_tag(self):
        self.assertIs(flowwatch.flow_text, flowtext.flow_text)
        self.assertIs(flowwatch.tag, flowtext.tag)

    def test_every_line_of_a_full_report(self):
        question = {
            'qid': 'flow-1.q5', 'from': 'plan-1', 'story': 'Story 2: Api', 'kind': 'question',
            'options': ['a', 'b'], 'never_expires': True, 'replay': True, 'reminder': True,
            'not_shown': True, 'shown': False, 'text': 'Which one?\n  1. a'}
        out = {
            'flow': 'flow-1', 'kind': 'complex', 'stage': 'steps', 'state': 'stopping',
            'epic': 'Digest', 'switches': [], 'question': question,
            'stories': {'done': 1, 'total': 3, 'active': {'2': 'running', '3': 'failed'}},
            'waiting_for_you': [{'worker': 'story-2', 'qid': 'flow-1.q1'}], 'open_questions': 3,
            'flow_state': {'from': 'active', 'to': 'stopping'},
            'updates': ['[Story 2: Api · run] task 1 done'],
            'steps_changed': [
                {'step': '3', 'from': 'running', 'to': 'failed', 'title': 'Web',
                 'reason': 'tests\n  fail'},
                {'step': '4', 'from': None, 'to': 'planning', 'title': None, 'reason': 'x'}],
            'closed': [
                {'qid': 'flow-1.q2', 'state': 'stale', 'question': 'Pick',
                 'stale_reason': 'the session ended'},
                {'qid': 'flow-1.q3', 'state': 'answered', 'question': 'Run it?',
                 'answer': {'reason': NOT_ASKED, 'summary': 'yes'}},
                {'qid': 'flow-1.q4', 'state': 'answered', 'question': 'Store?',
                 'answer': {'waited_min': 9.6, 'summary': 'SQLite'},
                 'accept_error': 'the file changed'}],
            'lost': [{'session': 's-lost', 'kind': 'run', 'step': '2', 'status': 'running',
                      'log': '/x/output.log'}],
            'unwatched': [{'session': 's-quiet', 'kind': 'plan', 'step': None, 'quiet_s': 300,
                           'worker': 'plan-1'}],
            'lapsed': [{'worker': 'story-3', 'stage': 'run', 'step': '3', 'quiet_s': 240}],
            'steps': {'2': {'title': 'Api'}, '3': {'title': 'Web'}}}
        self.assertEqual(flowwatch.flow_text(out).splitlines(), [
            'flow flow-1 · complex · stage steps · epic Digest · stopping · stories 1/3 done '
            '(2 running, 3 failed) · waiting for you: flow-1.q1 (worker story-2) · 2 more open '
            'question(s)',
            'FLOW active → stopping',
            '[Story 2: Api · run] task 1 done',
            'Story 3: Web: running → failed (tests fail)',
            'Story 4: new → planning',
            '• flow-1.q2 is stale, nothing sent: the session ended',
            f'⏩ Run it? → yes ({NOT_ASKED})',
            '⏱ flow-1.q4 no reply in 10 min: took "SQLite"',
            '! flow-1.q4: the epic was not accepted: the file changed',
            'LOST session s-lost (Story 2: Api · run): running but its supervisor exited · log: '
            '/x/output.log · run AP flow recover --flow flow-1',
            'NO WORKER session s-quiet (plan) (worker plan-1): no worker watched it for 5 min · '
            'run AP flow recover --flow flow-1',
            'QUIET WORKER story-3 (run, Story 3): no lease for 4 min · check it, then run AP flow '
            'recover --flow flow-1',
            'QUESTION flow-1.q5 (from plan-1, Story 2: Api, question) · REPLAY (shown to an '
            'earlier chat) · REPOST (no reply yet: show it again) · NOT SHOWN (reported before, '
            'never shown) · no auto-answer: waits for the user',
            'show: show it, then run AP question shown flow-1.q5 --nudge: it starts the timer '
            'and prints the final text to show',
            'notify: send a push notification (PushNotification, or the equal tool of your '
            'host); else run AP question shown flow-1.q5 --notify',
            'reply: AP question answer flow-1.q5 --reply "<the reply of the user>"',
            'answer: AP question answer flow-1.q5 --choice N | --text "..." --by user',
            'more time: AP question extend flow-1.q5 --by 30m | --never',
            'next: run AP flow next --flow flow-1 again',
            '----- text to show (a preview: the text of question shown has the final time) -----',
            'Which one?',
            '  1. a',
            '----- end of text -----'])

    def test_a_report_with_no_news(self):
        out = {'flow': 'flow-1', 'kind': 'simple', 'stage': 'plan', 'state': 'active',
               'heartbeat': True}
        self.assertEqual(flowwatch.flow_text(out),
                         'flow flow-1 · simple · stage plan\n'
                         'NO NEWS · run AP flow next --flow flow-1 again')


class FlowNext(Clocked):

    def assert_names_recover(self, out, mark, flow=None):
        """The one line of the flow next text that starts with mark ends with flow recover."""
        [line] = [x for x in flowwatch.flow_text(out).splitlines() if x.startswith(f'{mark} ')]
        self.assertTrue(line.endswith(f'run AP flow recover --flow {flow or self.flow}'), line)

    def test_only_a_problem_line_names_flow_recover(self):
        self.add()
        self.make_session(self.flow, '20261201-100000-plan-aaaa', kind='plan', events=[
            {'seq': 1, 'kind': 'commit', 'commit': 'abc123', 'subject': 'add the plan'}])
        out = self.next()
        self.assertTrue(out['question'] and out['updates'])
        self.assertNotIn('flow recover', flowwatch.flow_text(out))

    def test_a_closed_question_is_news_once_however_many_close_later(self):
        closed = [{'qid': f'{self.flow}.q{n}', 'state': 'stale', 'question': 'Pick'}
                  for n in range(1, 302)]
        with unittest.mock.patch.object(flowwatch, 'poll_queue',
                                        return_value=(closed, None, False)):
            self.assertEqual(len(self.next()['closed']), 301)
            self.assertTrue(self.next()['heartbeat'])

    def test_an_event_that_the_state_lacks_is_posted_once(self):
        sdir = self.make_session(self.flow, '20261201-120000-run-a')
        (sdir / 'events.jsonl').write_text(json.dumps(
            {'seq': 1, 't': '12:00:00', 'kind': 'error', 'line': 'boom'}) + '\n')
        self.assertEqual(len(self.next()['updates']), 1)
        self.assertEqual(self.next()['updates'], [])

    def test_a_new_head_once_then_no_news(self):
        qid = self.add()
        out = self.next()
        q = out['question']
        self.assertEqual((q['qid'], q['head'], q['replay'], q['reminder']),
                         (qid, True, False, False))
        self.assertFalse(out['heartbeat'])
        text = flowwatch.flow_text(out)
        self.assertIn(f'QUESTION {qid} (from plan-1, choice) · not shown yet', text)
        self.assertIn('  2. Files', text)
        self.assertIn(f'run AP question shown {qid}', text)
        self.assertIn(f'answer: AP question answer {qid} --choice N --by user', text)
        self.assertFalse(q['not_shown'])
        # the chat never marked it shown: the next call reports it again, as NOT SHOWN
        again = self.next()
        self.assertEqual((again['question']['qid'], again['question']['not_shown']), (qid, True))
        self.assertIn('NOT SHOWN', flowwatch.flow_text(again))
        questions.shown(qid)
        # the same chat: a shown head is not reported again
        out = self.next()
        self.assertIsNone(out['question'])
        self.assertTrue(out['heartbeat'])
        self.assertIn(f'NO NEWS · run AP flow next --flow {self.flow} again',
                      flowwatch.flow_text(out))
        # the next head after an answer is new
        second = self.add('Which cache?')
        questions.answer(qid, choice=1, by='user')
        self.assertEqual(self.next()['question']['qid'], second)
        lease = common.read_json(self.state / 'flows' / self.flow / 'watcher.json')
        self.assertEqual((lease['pid'], lease['owner'], lease['ended']),
                         (None, 'chat-1', self.clock))

    def test_the_reminder_of_the_head_comes_once_at_its_reminder_time(self):
        qid = self.add('Accept the epic?', kind='draft', options=None, decision='design')
        self.next()
        questions.shown(qid)
        start = self.clock
        with unittest.mock.patch.object(flowwatch, 'POLL_S', 60):
            out = self.next(timeout=7200)
        self.assertEqual(self.clock, start + 2700)  # 60 min timeout, reminder 15 min before
        q = out['question']
        self.assertEqual((q['qid'], q['reminder'], q['replay'], q['auto_answer_in_s']),
                         (qid, True, False, 900))
        text = flowwatch.flow_text(out)
        self.assertIn('· REPOST (no reply yet: show it again) · auto-answer at', text)
        self.assertNotIn('REMINDER', text)
        self.assertIn('--action accept | --action revise --text "..."', text)
        self.assertIn('shown before, so its timer runs on', text)
        self.assertIn('notify: send a push notification (PushNotification', text)
        self.assertIn(f'else run AP question shown {qid} --notify', text)
        # the form is the last block of the text, after the next: line
        lines = text.splitlines()
        self.assertEqual(lines[-1], '----- end of text -----')
        self.assertEqual(lines.index(f'next: run AP flow next --flow {self.flow} again') + 1,
                         next(i for i, line in enumerate(lines)
                              if line.startswith('----- text to show')))
        self.assertIn(f'Question {qid}: Accept the epic?', text.split('----- text to show')[1])
        with unittest.mock.patch.object(flowwatch, 'POLL_S', 60):
            out = self.next(timeout=600)
        self.assertTrue(out['heartbeat'])
        # after the deadline the queue takes the recommendation: flow next says so
        with unittest.mock.patch.object(flowwatch, 'POLL_S', 60):
            out = self.next(timeout=7200)
        self.assertEqual([c['qid'] for c in out['closed']], [qid])
        self.assertIn(f'⏱ {qid} no reply in 60 min: took "accept"', flowwatch.flow_text(out))

    def test_a_triage_question_without_a_reminder_gets_its_repost_at_two_thirds(self):
        qid = self.add('One story or an epic?', options=['one story', 'epic'],
                       decision='triage')
        self.assertIsNone(load_policy_remind('triage'))  # the policy has no reminder for it
        self.next()
        shown = questions.shown(qid)
        self.assertEqual((shown['auto_answer_in_s'], shown['remind_at']),
                         (900, self.clock + 600))  # a third of 15 min is left at the reminder
        start = self.clock
        with unittest.mock.patch.object(flowwatch, 'POLL_S', 30):
            out = self.next(timeout=900)
        self.assertEqual(self.clock, start + 600)
        self.assertEqual((out['question']['qid'], out['question']['reminder']), (qid, True))
        self.assertIn('REPOST', flowwatch.flow_text(out))
        with unittest.mock.patch.object(flowwatch, 'POLL_S', 30):  # once: not twice
            self.assertTrue(self.next(timeout=200)['heartbeat'])

    def test_a_head_with_no_timer_has_no_repost(self):
        qid = self.add('Which plan?', options=['a', 'b'], decision='plan_pick')
        self.next()
        shown = questions.shown(qid)
        self.assertEqual((shown['auto_answer_in_s'], shown['remind_at']), (None, None))
        with unittest.mock.patch.object(flowwatch, 'POLL_S', 600):
            self.assertTrue(self.next(timeout=7200)['heartbeat'])

    def test_the_text_of_a_new_head_has_the_notify_line_and_ends_with_the_form(self):
        qid = self.add()
        out = self.next()
        text = flowwatch.flow_text(out)
        self.assertEqual(out['question']['text'].splitlines()[0], f'Question {qid}: Which store?')
        self.assertIn(f'show: show it, then run AP question shown {qid} --nudge', text)
        self.assertIn('notify: send a push notification', text)
        self.assertIn(f'reply: AP question answer {qid} --reply', text)
        self.assertTrue(text.endswith('----- end of text -----'))
        self.assertIn('a preview', text)  # the text of question shown has the final time
        self.assertLess(text.index('next: run AP flow next'), text.index('----- text to show'))

    def test_update_lines_of_every_session_tagged_with_the_story(self):
        commit = {'seq': 1, 'kind': 'commit', 'commit': 'abc123', 'subject': 'add the cache'}
        plan = self.make_session(self.flow, '20261201-100000-plan-aaaa', kind='plan',
                                 events=[dict(commit, subject='add the plan')])
        run = self.make_session(self.flow, '20261201-100001-run-bbbb', step='2',
                                events=[commit])
        with unittest.mock.patch.object(flowwatch.grouped, 'HOLD_S', 0):  # no wait for commits
            out = self.next()
        self.assertEqual(out['updates'], ['[plan] • Commit abc123: add the plan',
                                          '[Story 2 · run] • Commit abc123: add the cache'])
        self.assertFalse(out['heartbeat'])
        posted = common.read_json(self.state / 'flows' / self.flow / 'to-post.json')
        self.assertEqual(posted['lines'], out['updates'])
        self.assertEqual([common.read_json(d / 'seen.json')['seq'] for d in (plan, run)], [1, 1])
        self.assertTrue(self.next()['heartbeat'])
        # a quiet event alone does not return; with a notable one it comes along
        self.add_events(run, {'seq': 2, 'kind': 'section', 'section': 'Task 2'})
        self.assertTrue(self.next()['heartbeat'])
        self.add_events(run, {'seq': 3, 'kind': 'done'})
        out = self.next()
        self.assertEqual(out['updates'], ['[Story 2 · run] ✓ Run finished. Writing the final '
                                          'report.'])

    def test_a_step_change_and_a_lost_session(self):
        flow = self.design_flow()
        self.assertTrue(self.next(flow=flow)['heartbeat'])  # the first watch notes the states
        flows.set_step(flow, '1', 'planning')
        out = self.next(flow=flow)
        self.assertEqual([(c['step'], c['from'], c['to']) for c in out['steps_changed']],
                         [('1', 'queued', 'planning')])
        text = flowwatch.flow_text(out)
        self.assertIn('Story 1: Crawler catalog: queued → planning', text)
        self.assertIn('stories 0/8 done (1 planning)', text)
        self.assertTrue(self.next(flow=flow)['heartbeat'])
        lost = self.make_session(flow, '20261201-100002-run-cccc', step='1', pid=dead_pid())
        out = self.next(flow=flow)
        self.assertEqual([s['session'] for s in out['lost']], [lost.name])
        self.assertIn(f'LOST session {lost.name} (Story 1: Crawler catalog · run): running but its supervisor '
                      'exited', flowwatch.flow_text(out))
        self.assert_names_recover(out, 'LOST', flow)
        self.assertTrue(self.next(flow=flow)['heartbeat'])  # reported once

    def test_the_report_has_the_story_titles_in_the_shape_that_a_tag_reads(self):
        self.assertEqual(self.next()['steps'], {})  # a simple flow has no stories
        flow = self.design_flow()
        out = json.loads(json.dumps(self.next(flow=flow)))  # as --json prints it
        self.assertEqual(out['steps']['1'], {'title': 'Crawler catalog'})
        self.assertEqual(sorted(out['steps']), sorted(flows.load_flow(flow)['steps']))
        self.assertNotIn('titles', out)
        for meta in ({'kind': 'run', 'step': '1'}, {'kind': 'plan', 'step': 1},
                     {'kind': 'run', 'step': '99'}, {'kind': 'plan'}):
            with self.subTest(meta=meta):
                self.assertEqual(flowtext.tag(meta, out), flowtext.tag(meta, flows.load_flow(flow)))
        self.assertEqual(flowtext.tag({'kind': 'run', 'step': '1'}, out),
                         '[Story 1: Crawler catalog · run]')

    def test_an_account_change_names_the_story_of_a_session(self):
        flow = self.design_flow()
        out = dict(self.next(flow=flow), switches=[{
            'old': 'a', 'new': 'b', 'stage': 'steps', 'story': '1', 'sessions': [{
                'session': 's1', 'outcome': 'ended', 'text': 'x', 'at': None, 'kind': 'run',
                'step': '1', 'user_step': None}]}])
        self.assertIn('\n- ENDED (Story 1: Crawler catalog · run): x\n', flowwatch.flow_text(out))

    def test_a_worker_without_a_lease_for_the_watch_gap(self):
        flows.claim(self.flow, 'plan-1', 'plan')
        self.clock += common.WATCH_GAP_S - 10
        self.assertTrue(self.next(timeout=5)['heartbeat'])
        self.clock += 20
        out = self.next()
        self.assertEqual([(w['worker'], w['stage']) for w in out['lapsed']], [('plan-1', 'plan')])
        self.assertIn('QUIET WORKER plan-1 (plan): no lease for 3 min', flowwatch.flow_text(out))
        self.assert_names_recover(out, 'QUIET WORKER')
        self.assertTrue(self.next()['heartbeat'])  # reported once
        flows.renew_lease(self.flow, 'plan-1', 'question wait')
        self.assertTrue(self.next()['heartbeat'])
        self.clock += common.WATCH_GAP_S + 1
        self.assertEqual([w['worker'] for w in self.next()['lapsed']], ['plan-1'])
        flows.release(self.flow, 'plan-1')
        self.clock += common.WATCH_GAP_S + 1
        self.assertTrue(self.next()['heartbeat'])  # a released claim is no lost worker

    def test_a_live_session_that_no_worker_watches(self):
        sdir = self.make_session(self.flow, '20261201-100000-run-aaaa', step='1',
                                 started=self.clock)
        common.write_json(sdir / 'worker.json', {'pid': os.getpid(), 'worker': 'run-1'})
        self.clock += common.WATCH_GAP_S + 60
        self.assertTrue(self.next()['heartbeat'])  # a live worker lease
        # the worker waits on a question: its flow lease keeps the session watched
        common.write_json(sdir / 'worker.json', {'pid': None, 'worker': 'run-1',
                                                 'ended': self.clock - 400})
        flows.renew_lease(self.flow, 'run-1', 'question wait')
        self.assertTrue(self.next()['heartbeat'])
        self.clock += common.WATCH_GAP_S + 1
        out = self.next()
        self.assertEqual([(s['session'], s['worker']) for s in out['unwatched']],
                         [(sdir.name, 'run-1')])
        self.assertIn(f'NO WORKER session {sdir.name} (Story 1 · run) (worker run-1)',
                      flowwatch.flow_text(out))
        self.assert_names_recover(out, 'NO WORKER')
        self.assertTrue(self.next()['heartbeat'])

    def test_a_newer_flow_next_takes_over(self):
        def other_watch(seconds):
            common.write_json(self.state / 'flows' / self.flow / 'watcher.json', {'pid': 1})
            self.clock += seconds
        with unittest.mock.patch.object(flowwatch, 'time',
                                        types.SimpleNamespace(sleep=other_watch)):
            self.assertIsNone(self.next(timeout=30))


    def test_a_replaced_flow_next_reports_nothing_and_keeps_its_findings(self):
        qid = self.add('Accept the epic?', kind='draft', options=None, decision='design')
        self.next()
        questions.shown(qid)
        folder = self.state / 'flows' / self.flow
        cursor = common.read_json(folder / 'seen.json')
        self.clock += 2700  # the reminder is due: the first check of the call finds it
        check = flowwatch.FlowWatch.check

        def replaced(watch_, replay):
            found = check(watch_, replay)
            common.write_json(folder / 'watcher.json', {'pid': 1})
            return found

        with unittest.mock.patch.object(flowwatch.FlowWatch, 'check', replaced):
            self.assertIsNone(self.next())
        self.assertEqual(common.read_json(folder / 'seen.json'), cursor)
        out = self.next()
        self.assertEqual((out['question']['qid'], out['question']['reminder']), (qid, True))

    def test_the_owner_of_the_flow_is_written_under_the_takeover_lock(self):
        lock, held = self.state / 'flows' / self.flow / 'watcher.lock', []
        edit = flowwatch.edit_flow

        def edit_flow(flow):
            held.append(lock.exists())
            return edit(flow)

        def record_chat(flow, chat):
            held.append(lock.exists())

        with unittest.mock.patch.object(flowwatch, 'edit_flow', edit_flow), \
                unittest.mock.patch.object(flowwatch.chataccount, 'record_chat', record_chat), \
                unittest.mock.patch.object(flowwatch, 'host_session_id', lambda: 'new-chat'):
            self.next()
        self.assertEqual(held[:2], [True, True])
        self.assertEqual(flows.load_flow(self.flow)['owner'], 'new-chat')


class ChangeLines(Clocked):
    """The change requests of the user (Story 13): each new line of the record shows once."""
    MARKER = 'zebra'  # a word of each change text: no output of flow next may hold it

    def setUp(self):
        super().setUp()
        for patcher in (
                unittest.mock.patch.object(timing, 'driver_steps', return_value=True),
                unittest.mock.patch.object(wake, 'deliver', side_effect=AssertionError(
                    'a change sends no line to the chat'))):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.flow = self.design_flow()
        conductrec.update(self.flow, state='running')
        self.assertTrue(self.next()['heartbeat'])  # the first watch notes the states

    def ask(self, story='1'):
        return changes.add(self.flow, story, f'Add the {self.MARKER} column')['id']

    def shown(self):
        """The update lines of one `flow next`. The change text is in no output of it."""
        out = self.next()
        for text in (json.dumps(out), flowwatch.flow_text(out)):
            self.assertNotIn(self.MARKER, text)
        for line in out['updates']:
            self.assertIn(line, flowwatch.flow_text(out).splitlines())
        self.assertEqual(out['heartbeat'], not out['updates'])
        return out['updates']

    def test_each_of_the_three_lines_shows_once(self):
        name = f'Change {self.flow}.c1 · Story 1'
        self.ask()
        start = self.clock
        self.assertEqual(self.shown(), [
            f'• {name} · recorded: the driver applies it at the next safe point'])
        self.assertEqual(self.clock, start)  # it ends the wait at once
        self.assertEqual(self.shown(), [])
        changes.mark(self.flow, 'c1', 'applied', task=4)
        self.assertEqual(self.shown(), [f'✓ {name} · applied · Task 4'])
        self.assertEqual(self.shown(), [])
        self.ask('2')
        changes.refuse(self.flow, 'c2', 'plan-check', f'no test for the {self.MARKER} column')
        self.assertEqual(self.shown(), [
            f'• Change {self.flow}.c2 · Story 2 · recorded: the driver applies it at the next '
            'safe point', f'✗ Change {self.flow}.c2 · Story 2 · refused: plan-check'])
        self.assertEqual(self.shown(), [])
        self.assertEqual(common.read_json(
            common.flow_dir(self.flow) / flowwatch.CURSOR)['changes'], 4)

    def test_a_change_that_is_applied_now_is_no_news(self):
        self.ask()
        self.shown()
        changes.mark(self.flow, 'c1', 'applying')
        self.assertEqual(self.shown(), [])
        changes.mark(self.flow, 'c1', 'applied')
        self.assertEqual(self.shown(), [f'✓ Change {self.flow}.c1 · Story 1 · applied'])

    def test_the_stop_hook_gets_the_lines_to_post(self):
        self.ask()
        lines = self.shown()
        posted = common.read_json(common.flow_dir(self.flow) / 'to-post.json')
        self.assertEqual(posted['lines'], lines)

    def test_a_kill_before_the_cursors_move_shows_the_line_again(self):
        self.ask()
        with unittest.mock.patch.object(flowwatch.FlowWatch, 'commit',
                                        side_effect=KeyboardInterrupt), \
                self.assertRaises(KeyboardInterrupt):
            self.next()
        self.assertEqual(len(self.shown()), 1)
        self.assertEqual(self.shown(), [])

    def test_a_done_flow_still_shows_its_last_lines(self):
        self.edit_flow_json(self.flow, state='done')
        self.ask()
        out = self.next()
        self.assertEqual(out['updates'],
                         [f'✗ Change {self.flow}.c1 · Story 1 · refused: flow-stopping'])
        self.assertEqual(flowwatch.flow_text(out).splitlines()[-1], flowtext.FLOW_DONE)
        self.assertEqual(self.next()['updates'], [])


class Replay(Clocked):

    def test_a_new_chat_gets_the_shown_head_again_with_its_deadline(self):
        qid = self.add()
        self.next()
        self.assertEqual(questions.shown(qid)['auto_answer_in_s'], 600)
        self.clock += 100
        os.environ['CLAUDE_CODE_SESSION_ID'] = 'chat-2'
        os.environ['TMUX_PANE'] = '%5'
        with unittest.mock.patch('shutil.which', lambda name: f'/usr/bin/{name}'):
            out = self.next()
        q = out['question']
        self.assertEqual((q['qid'], q['replay'], q['shown'], q['auto_answer_in_s']),
                         (qid, True, True, 500))
        self.assertIn('REPLAY (shown to an earlier chat) · auto-answer at',
                      flowwatch.flow_text(out))
        info = self.flow_json(self.flow)
        self.assertEqual((info['owner'], info['tab']['handle']), ('chat-2', '%5'))
        again = questions.shown(qid)  # the new chat shows it: the deadline stays
        self.assertEqual((again['already_shown'], again['auto_answer_in_s']), (True, 500))
        self.assertTrue(self.next()['heartbeat'])  # chat-2 has it now

    def test_without_chat_ids_a_watch_after_the_gap_counts_as_a_new_chat(self):
        os.environ.pop('CLAUDE_CODE_SESSION_ID')
        qid = self.add()
        self.next()
        questions.shown(qid)
        self.assertTrue(self.next()['heartbeat'])  # the same chat a moment later
        self.clock += common.WATCH_GAP_S + 1
        self.assertEqual((self.next()['question'] or {}).get('qid'), qid)

    def test_a_new_chat_hears_about_a_reported_lost_worker_again(self):
        flows.claim(self.flow, 'plan-1', 'plan')
        self.clock += common.WATCH_GAP_S + 1
        self.assertEqual(len(self.next()['lapsed']), 1)
        self.assertTrue(self.next()['heartbeat'])
        os.environ['CLAUDE_CODE_SESSION_ID'] = 'chat-2'
        self.assertEqual([w['worker'] for w in self.next()['lapsed']], ['plan-1'])


class AccountSwitch(Clocked):
    """A switch of the chat account in a flow with an open question (the moves of the sessions are
    in test_autopilot_switch.py)."""

    def setUp(self):
        super().setUp()
        self.use('a')

    def use(self, name):
        os.environ['CLAUDE_CONFIG_DIR'] = str(self.state / 'profiles' / name)

    def question(self, qid):
        return next(q for q in flows.flow_questions(self.flow) if q['qid'] == qid)

    def shown(self):
        qid = self.add()
        self.next()
        questions.shown(qid)
        self.clock += 100
        self.assertTrue(self.next()['heartbeat'])
        return qid

    def test_the_first_report_of_each_switch_gives_the_open_question_again(self):
        qid = self.shown()
        before = self.question(qid)
        for name in ('b', 'c'):
            self.use(name)
            out = self.next()
            q = out['question']
            self.assertEqual((q['qid'], q['replay'], q['reminder'], q['not_shown']),
                             (qid, True, False, False))
            self.assertEqual(q['auto_answer_in_s'], int(before['deadline'] - self.clock))
            text = flowwatch.flow_text(out)
            self.assertIn('· REPLAY (shown to an earlier chat) · auto-answer at', text)
            self.assertIn('ACCOUNT CHANGED: ', text)
            self.assertIn('shown before, so its timer runs on', text)
            self.assertTrue(text.endswith('----- end of text -----'))
            self.assertEqual(self.question(qid), before)
            self.assertTrue(self.next()['heartbeat'])
        # the deadline still counts from the first time
        self.clock = before['deadline'] + 1
        self.assertEqual([c['qid'] for c in self.next()['closed']], [qid])

    def test_a_later_line_of_the_same_switch_gives_no_question_again(self):
        self.shown()
        self.use('b')
        self.next()
        switch = flows.load_flow(self.flow)['account_switch']['id']
        chataccount.log_switch(self.flow, switch, session='s1', outcome='ended', text='x')
        out = self.next()
        self.assertEqual((out['question'], out['switches'][0]['first']), (None, False))
        self.assertIn('\n- ENDED: x\n', flowwatch.flow_text(out))

    def test_a_new_question_is_no_replay(self):
        self.next()
        qid = self.add()
        self.use('b')
        q = self.next()['question']
        self.assertEqual((q['qid'], q['replay']), (qid, False))

    def test_a_switch_with_no_session_and_no_question(self):
        self.next()
        self.use('b')
        out = self.next()
        self.assertFalse(out['heartbeat'])
        text = flowwatch.flow_text(out)
        self.assertIn('/a → ', text.replace('\\', '/'))
        self.assertIn(f'workers: run AP flow recover --flow {self.flow}', text)
        self.assertTrue(self.next()['heartbeat'])

    def test_a_replaced_flow_next_leaves_the_switch_to_the_newer_one(self):
        self.next()
        self.use('b')
        check = flowwatch.FlowWatch.check

        def replaced(watch_, replay):
            found = check(watch_, replay)
            common.write_json(self.state / 'flows' / self.flow / 'watcher.json', {'pid': 1})
            return found
        with unittest.mock.patch.object(flowwatch.FlowWatch, 'check', replaced):
            self.assertIsNone(self.next())
        self.assertEqual(len(self.next()['switches']), 1)

    def test_a_stopped_flow_moves_nothing_and_still_reports(self):
        self.next()
        with flows.edit_flow(self.flow) as info:
            info['state'] = 'stopped'
        self.use('b')
        self.assertEqual(len(self.next()['switches']), 1)


class AccountHook(Clocked):
    """The hooks `prompt` and `session-start` tell a chat that its account changed."""

    def setUp(self):
        super().setUp()
        self.addCleanup(os.chdir, os.getcwd())  # a hook changes the folder
        for name in ('switch', 'stop_supervisor', 'resume'):
            patcher = unittest.mock.patch.object(acctswitch, name)
            self.addCleanup(patcher.stop)
            setattr(self, name, patcher.start())
        self.ap_command = f'python3 "{common.SCRIPT}"'

    def tearDown(self):
        for call in (self.stop_supervisor, self.resume):  # a hook never moves a session
            call.assert_not_called()
        super().tearDown()

    def folder(self, name):
        return str(Path(self.tmp.name) / 'profiles' / name)

    def record(self, name):
        return account.current({'CLAUDE_CONFIG_DIR': self.folder(name)})

    def hook(self, name, event='prompt', chat='chat-1', **env):
        """What the hook of `chat` says under the account `name`."""
        data, out = json.dumps({'session_id': chat, 'cwd': str(self.repo)}), io.StringIO()
        env = dict(env, CLAUDE_CONFIG_DIR=self.folder(name))
        with unittest.mock.patch.object(sys, 'stdin', io.StringIO(data)), \
                unittest.mock.patch.dict(os.environ, env), contextlib.redirect_stdout(out):
            hooks.cmd_hook(types.SimpleNamespace(event=event))
        self.switch.assert_not_called()
        text = out.getvalue().strip()
        return json.loads(text)['hookSpecificOutput']['additionalContext'] if text else ''

    def changed(self, *args, **kw):
        """The sentences of the hook text about an account change."""
        text = self.hook(*args, **kw)
        return [f'ACCOUNT CHANGED: {x}' for x in text.split('ACCOUNT CHANGED: ')[1:]]

    def head(self, old, new, *more):
        names = (account.describe(self.record(x)) for x in (old, new))
        return ' · '.join([f"ACCOUNT CHANGED: {' → '.join(names)}", *more]) + '. '

    def files(self):
        return {str(path): (path.stat().st_mtime_ns, path.read_bytes())
                for path in self.state.rglob('*') if path.is_file()}

    def work(self):
        """The chat watched its flow under account a, and a worker has work."""
        self.hook('a')
        flows.claim(self.flow, 'plan-1', 'plan')

    def runner(self, name='20261201-100000-run-aaaa', flow=None, **kw):
        """A session that started under account a."""
        return self.make_session(flow or self.flow, name, account=self.record('a'),
                                 executor='claude', created=self.clock, argv=['ralphex'],
                                 source_repo=common.git_root(self.repo), **kw)

    def unwatched(self):
        """No chat watches the flow any more."""
        self.clock += common.WATCH_GAP_S + 1

    # --- the chat that owns the work

    def test_the_owner_gets_the_action_until_its_watch_reports_the_switch(self):
        self.work()
        self.clock += 100
        for event in ('session-start', 'prompt', 'prompt'):
            [line] = self.changed('b', event)
            self.assertTrue(line.startswith(
                self.head('a', 'b', 'stage plan', f'flow {self.flow}')
                + f'Start `{self.ap_command} flow next --flow {self.flow}` in the background: it '
                'moves the work to the account of this chat. Do not wait for the reset of the old '
                'account.'), line)
        self.assertEqual(flows.load_flow(self.flow)['chat_account'], self.record('b'))
        with unittest.mock.patch.dict(os.environ, CLAUDE_CONFIG_DIR=self.folder('b')):
            self.assertEqual(len(self.next()['switches']), 1)
        self.switch.reset_mock()
        self.assertEqual(self.changed('b'), [])

    def test_the_line_names_the_sessions_and_the_hook_moves_none(self):
        self.work()
        sdir = self.runner(step='1')
        with flows.edit_flow(self.flow) as info:
            info['steps'] = {'1': {'title': 'Catalog', 'state': 'running'}}
        self.clock += 100
        [line] = self.changed('b')
        self.assertTrue(line.startswith(self.head('a', 'b', 'stage plan', 'Story 1', f'flow '
                                                  f'{self.flow}', f'to move: {sdir.name}')), line)
        self.assertEqual(list((sdir / 'inbox').iterdir()), [])
        self.assertFalse((common.flow_dir(self.flow) / 'ops').exists())

    def test_a_watch_that_runs_now_moves_the_work(self):
        self.work()
        common.write_json(common.flow_dir(self.flow) / 'watcher.json', {'pid': os.getpid()})
        self.assertEqual(self.changed('b'), [
            self.head('a', 'b', 'stage plan', f'flow {self.flow}') + 'The watch that runs now moves '
            'the work and reports it: start no other one.'])

    def test_the_stop_event_records_and_says_nothing(self):
        self.work()
        common.write_json(common.flow_dir(self.flow) / 'watcher.json', {'pid': os.getpid()})
        before = self.files()
        self.assertEqual(self.hook('b', 'stop'), '')
        self.assertEqual(self.files(), before)

    def test_a_flow_with_nothing_to_do_gets_no_line(self):
        self.hook('a')
        self.assertEqual(self.hook('b'), '')  # no worker, no session and no question
        self.assertTrue(chataccount.pending(self.flow))
        self.runner(pid=dead_pid())  # its session is lost
        self.assertEqual(len(self.changed('b')), 1)
        for state in flows.QUIET_STATES:
            with flows.edit_flow(self.flow) as info:
                info['state'] = state
            flows.claim(self.flow, 'plan-1', 'plan')
            self.assertEqual(self.changed('b'), [])

    def test_the_owner_hears_of_a_flow_that_has_only_a_long_limit_session(self):
        self.hook('a')
        sdir = self.runner(status='failed')
        common.write_json(sdir / 'reported.json', {'t': 1})
        self.clock += 100
        self.assertEqual(self.changed('b'), [])  # it failed for another reason
        state = common.read_json(sdir / 'state.json')
        common.write_json(sdir / 'state.json', dict(state, limit={'handled_by': 'agent'}))
        self.assertEqual(len(self.changed('b')), 1)

    # --- another chat

    def test_another_chat_gets_an_offer_and_writes_nothing(self):
        self.work()
        self.runner()
        self.unwatched()
        before = self.files()
        for event in ('session-start', 'prompt'):
            [line] = self.changed('b', event, chat='chat-2')
            self.assertTrue(line.startswith(
                self.head('a', 'b', 'stage plan', f'flow {self.flow}',
                          'to move: 20261201-100000-run-aaaa')
                + 'This chat did not start it: offer the user to continue it here with '
                f'`{self.ap_command} flow next --flow {self.flow}`'), line)
        self.assertIn('no chat is watching it', self.hook('a', chat='chat-2'))
        self.assertEqual(self.changed('a', chat='chat-2'), [])  # the same account
        self.assertEqual(self.files(), before)

    def test_another_chat_hears_nothing_of_a_flow_that_is_watched_or_stops(self):
        self.work()
        with unittest.mock.patch.dict(os.environ, CLAUDE_CONFIG_DIR=self.folder('a')):
            self.next()
        self.switch.reset_mock()
        self.assertEqual(self.changed('b', chat='chat-2'), [])  # between two watches
        self.unwatched()
        self.assertEqual(len(self.changed('b', chat='chat-2')), 1)
        with flows.edit_flow(self.flow) as info:
            info['state'] = 'stopping'
        self.assertIn('no chat is watching it', self.hook('b', chat='chat-2'))
        self.assertEqual(self.changed('b', chat='chat-2'), [])

    def test_another_chat_hears_of_a_stored_switch_only_while_a_session_must_move(self):
        self.work()
        self.hook('b')
        self.unwatched()
        self.assertEqual(self.changed('b', chat='chat-2'), [])
        self.clock -= common.WATCH_GAP_S
        self.runner()
        self.assertEqual(len(self.changed('b', chat='chat-2')), 1)

    def test_the_chat_of_a_runner_gets_no_line(self):
        self.work()
        self.runner()
        self.unwatched()
        before = self.files()
        for chat in ('chat-1', 'chat-2'):
            self.assertEqual(self.changed('b', chat=chat, AUTOPILOT_SESSION='x'), [])
        self.assertEqual(self.files(), before)

    # --- a session with no flow

    def test_a_session_with_no_flow(self):
        old = self.runner(flow='flow-with-no-json', owner='chat-1')
        new = self.runner('20261201-100001-run-bbbb', flow='flow-with-no-json', owner='chat-1',
                          restore_from=old.name)
        common.write_json(old / 'state.json', dict(common.read_json(old / 'state.json'),
                                                   status='stopped'))
        common.write_json(old / 'reported.json', {'t': 1})
        self.hook('a')
        self.clock += 100
        head = self.head('a', 'b', 'stage run', f'session {new.name}', f'to move: {new.name}')
        command = f'`{self.ap_command} next {new.name} --catch-up`'
        before = self.files()
        [line] = self.changed('b', chat='chat-2')
        self.assertTrue(line.startswith(
            f'{head}This chat did not start it: offer the user to continue it here with {command}'),
            line)
        self.assertEqual(self.files(), before)
        [line] = self.changed('b')
        self.assertTrue(line.startswith(f'{head}Start {command} in the background'), line)
        # its `next` reported the line
        common.write_json(old / switchreport.SEEN, {'lines': 1})
        self.assertEqual(self.changed('b'), [])

    # --- errors

    def test_an_error_hides_no_other_line(self):
        self.work()
        self.unwatched()
        for name in ('detect', 'stops'):
            with self.subTest(name), unittest.mock.patch.object(
                    acctswitch, name, side_effect=RuntimeError('x')):
                self.assertIn('no chat is watching it', self.hook('b'))
                self.assertEqual(self.changed('b'), [])


class WatchCallbacks(FlowState):
    """The two callbacks of watch.watch, which `next` uses for an account switch."""

    def setUp(self):
        super().setUp()
        os.environ['CLAUDE_CODE_SESSION_ID'] = 'chat-1'
        self.clock = 0
        for patcher in (
                unittest.mock.patch.object(watch, 'now', lambda: self.clock),
                unittest.mock.patch.object(watch, 'time',
                                           types.SimpleNamespace(sleep=self.tick))):
            patcher.start()
            self.addCleanup(patcher.stop)

    def tick(self, seconds):
        self.clock += seconds

    def watch(self, sdir, until=None, **kw):
        return watch.watch(sdir, lambda: (0, 0), 10, until=until, **kw)

    def test_until_ends_the_wait_holds_it_or_leaves_it_to_the_state(self):
        live = self.make_session(None, '20261201-100000-run-live')
        lost = self.make_session(None, '20261201-100000-run-lost', pid=dead_pid())
        done = self.make_session(None, '20261201-100000-run-done', status='done')
        for sdir, answer, waited in (
                (live, None, 10), (live, False, 10), (live, True, 0),
                (lost, None, 0), (lost, False, 10), (done, None, 0), (done, False, 10)):
            with self.subTest(session=sdir.name, until=answer):
                self.clock = 0
                self.assertIsNotNone(self.watch(sdir, until=lambda: answer))
                self.assertEqual(self.clock, waited)

    def test_until_runs_before_the_state_is_read(self):
        sdir = self.make_session(None, '20261201-100000-run-live')

        def end():
            if self.clock == 3:
                common.write_json(sdir / 'state.json', {'status': 'stopped'})
        self.assertEqual(self.watch(sdir, until=end)['status'], 'stopped')
        self.assertEqual(self.clock, 3)

    def test_taken_runs_once_after_the_takeover(self):
        sdir, seen = self.make_session(None, '20261201-100000-run-live', owner='chat-0'), []

        def taken():
            seen.append(((sdir / 'watcher.lock').exists(),
                         common.read_json(sdir / 'session.json')['owner']))
        self.watch(sdir, taken=taken)
        self.assertEqual(seen, [(True, 'chat-1')])


class WorkerWatch(FlowState):
    """next --worker and wait --worker: the worker lease, not the chat's."""

    def setUp(self):
        super().setUp()
        os.environ['CLAUDE_CODE_SESSION_ID'] = 'chat-1'
        self.flow = flows.start_flow('simple', 'add caching', str(self.repo))['flow']

    def test_next_worker_keeps_the_owner_and_leaves_the_update_lines_to_the_chat(self):
        sdir = self.make_session(self.flow, '20261201-100000-run-aaaa', step='1', owner='chat-1',
                                 tab=TAB, events=[{'seq': 3, 'kind': 'error', 'line': 'boom'}])
        os.environ['CLAUDE_CODE_SESSION_ID'] = 'worker-chat'
        args = argparse.Namespace(session=str(sdir), timeout=5, json=False, catch_up=False,
                                  worker='run-1')
        with contextlib.redirect_stdout(io.StringIO()) as out:
            watch.cmd_next(args)
        self.assertIn('⚠ boom', out.getvalue())
        meta = common.read_json(sdir / 'session.json')
        self.assertEqual((meta['owner'], meta['tab']), ('chat-1', TAB))
        lease = common.read_json(sdir / 'worker.json')
        self.assertEqual((lease['pid'], lease['worker']), (None, 'run-1'))
        self.assertFalse((sdir / 'watcher.json').exists())
        self.assertFalse((sdir / 'to-post.json').exists())
        self.assertFalse((sdir / 'seen.json').exists())
        self.assertEqual(common.read_json(sdir / 'worker-seen.json')['seq'], 3)
        lease = common.read_json(flows.lease_file(self.flow, 'run-1'))
        self.assertEqual((lease['command'], lease['holding']), ('watch', False))
        # the chat still gets the line through flow next
        self.assertEqual(flowwatch.flow_next(self.flow, 1)['updates'],
                         ['[Story 1 · run] ⚠ boom'])
        # wait --worker --catch-up continues after the worker's own cursor
        args = argparse.Namespace(session=str(sdir), timeout=0, since=None, any=False,
                                  catch_up=True, worker='run-1')
        with contextlib.redirect_stdout(io.StringIO()) as out:
            watch.cmd_wait(args)
        self.assertEqual(json.loads(out.getvalue())['new_events'], [])

    def test_a_queue_prompt_shows_the_relay_command_to_the_worker(self):
        sdir = self.make_session(self.flow, '20261201-100000-run-aaaa', status='waiting')
        st = common.read_json(sdir / 'state.json')
        st['waiting'] = {'id': 4, 'kind': 'choice', 'question': 'Pick', 'options': ['A', 'B'],
                         'queue': True, 'deadline': None, 'policy_key': 'question'}
        common.write_json(sdir / 'state.json', st)
        text = watch.next_text(watch.report(sdir, st, 0), sdir, 'run-1')
        self.assertIn('PROMPT choice (id 4) · no timer of its own: relay it with question add',
                      text)
        self.assertIn(f'relay: AP question add --flow {self.flow} --from run-1 --session '
                      f'{sdir.name} --prompt 4', text)
        self.assertNotIn('recommended: none registered', text)

    def test_log_flow_writes_a_flow_decision(self):
        out = self.ap('log', '--flow', self.flow, '--kind', 'decision', '--text', 'COMPLEX',
                      '--reason', 'three parts')
        self.assertEqual(out, {'ok': True})
        entry = json.loads((self.state / 'flows' / self.flow / 'decisions.jsonl')
                           .read_text(encoding='utf-8'))
        self.assertEqual((entry['kind'], entry['text'], entry['reason']),
                         ('decision', 'COMPLEX', 'three parts'))
        self.assertEqual(self.ap('log', '--kind', 'note', '--text', 'x', ok=False)[1],
                         {'error': 'give a session or --flow ID, not both'})
        self.assertIn('unknown flow', self.ap('log', '--flow', 'flow-nope', '--kind', 'note',
                                              '--text', 'x', ok=False)[1]['error'])

    def test_a_worker_label_needs_a_flow(self):
        path = self.write('docs/designs/x.md', '# X\n')
        code, out = self.ap('design', 'check', str(path), '--worker', 'design-1', ok=False)
        self.assertEqual(code, 1)
        self.assertIn('--worker design-1 needs a flow', out['error'])
        out = self.ap('design', 'check', str(path), '--worker', 'design-1', '--flow', self.flow)
        self.assertEqual(out['verdict'], 'redesign')
        self.assertTrue(flows.lease_file(self.flow, 'design-1').exists())


class LongCommands(FlowState):
    """A worker in a long command renews its lease: flow next never calls it lost."""

    def setUp(self):
        super().setUp()
        # a gap of 1.5 s: a busy CI machine can stop the renewal thread for half a second
        for patcher in (unittest.mock.patch.object(common, 'WATCH_GAP_S', 1.5),
                        unittest.mock.patch.object(flows, 'LEASE_RENEW_S', 0.05)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.flow = flows.start_flow('complex', 'build it', str(self.repo))['flow']
        flows.claim(self.flow, 'story-1', 'run')

    def busy(self, call, seconds=2.2):
        """Run call in a thread for seconds; the lapsed workers seen meanwhile."""
        seen = []
        flows.claim(self.flow, 'story-1', 'run')  # the gap counts from here, not from the last call
        thread = threading.Thread(target=call)
        with contextlib.redirect_stdout(io.StringIO()):
            thread.start()
            end = time.monotonic() + seconds
            while thread.is_alive() and time.monotonic() < end + 5:
                seen += [w['worker'] for w in flows.lapsed_workers(self.flow)]
                seen += [w['worker'] for w in flowwatch.FlowWatch(self.flow).check(False)
                         .get('lapsed', [])]
                time.sleep(0.05)
            thread.join()
        return seen

    def slow(self, seconds=2.2, result=None):
        def run(*args, **kwargs):
            time.sleep(seconds)
            return result or {'ok': True}
        return run

    def test_question_wait_design_merge_and_publish_keep_the_worker(self):
        qid = questions.add(self.flow, 'story-1', 'Which name?', 'free text', 'question')['qid']
        wait = argparse.Namespace(qid=qid, timeout=2.2, worker='story-1')
        self.assertEqual(self.busy(lambda: questions.cmd_question_wait(wait)), [])
        merge = argparse.Namespace(flow=self.flow, step='1', worker='story-1')
        with unittest.mock.patch.object(epicmerge, 'merge_step', self.slow()):
            self.assertEqual(self.busy(lambda: epicmerge.cmd_design_merge(merge)), [])
        sdir = self.make_session(self.flow, '20261201-100000-run-aaaa', step='1')
        pub = argparse.Namespace(session=str(sdir), worker='story-1')
        with unittest.mock.patch.object(publish, 'publish_run', self.slow()):
            self.assertEqual(self.busy(lambda: publish.cmd_publish(pub)), [])
        lease = common.read_json(flows.lease_file(self.flow, 'story-1'))
        self.assertEqual((lease['command'], lease['holding']), ('publish', False))
        time.sleep(1.6)  # no command for longer than the watch gap: now it is quiet
        self.assertEqual([w['worker'] for w in flows.lapsed_workers(self.flow)], ['story-1'])


class WakeTheFlowChat(FlowState):

    def setUp(self):
        super().setUp()
        self.flow = flows.start_flow('complex', 'build it', str(self.repo))['flow']
        self.edit_flow_json(self.flow, owner='chat-1', tab=TAB)

    def supervisor(self, name, step):
        sdir = self.make_session(self.flow, name, step=step, owner='chat-1',
                                 tab=dict(TAB, handle='%9'), status='waiting')
        common.write_json(sdir / 'worker.json', {'pid': os.getpid(), 'worker': 'run-1'})
        sup = AttentionMixin()
        sup.sdir, sup.meta = sdir, common.read_json(sdir / 'session.json')
        sup.state = dict(common.read_json(sdir / 'state.json'),
                         waiting={'id': 1, 'kind': 'choice'})
        sup.events = []
        sup.event = lambda kind, **kw: sup.events.append(dict(kw, kind=kind))
        sup.unwatched_since = common.now() - 3600
        return sup

    def test_only_the_flow_watcher_lease_counts_and_the_wake_line_names_flow_next(self):
        one, two = (self.supervisor(f'20261201-10000{n}-run-aaa{n}', str(n)) for n in (1, 2))
        self.assertEqual(one.needs_chat(), 'a question is waiting')  # a worker lease only
        status = watch.watch_status(one.sdir)
        self.assertEqual((status['watched'], status['worker_watched'], status['flow_watch'],
                          status['owner']), (False, True, True, 'chat-1'))
        typed = []
        with unittest.mock.patch.object(attention, 'wake_mode', return_value='type'), \
                unittest.mock.patch.object(common, 'run_quiet',
                                           lambda argv, **kw: typed.append(argv) or (0, '')):
            one.check_wake()
            two.check_wake()  # one wake line for the flow, not one per session
        self.assertEqual(len(typed), 1)
        line = next(a for a in typed[0] if a.startswith('autopilot:'))
        self.assertEqual(line, f'autopilot: reattach to flow {self.flow} (a question is waiting '
                               f'in run {one.sdir.name}): run flow next --flow {self.flow}, '
                               'then post the missed updates')
        self.assertIn('%1', typed[0])  # the tab of the flow's chat, not of the session
        self.assertEqual((one.events[-1]['kind'], one.events[-1]['flow']), ('wake', self.flow))
        common.write_json(self.state / 'flows' / self.flow / 'watcher.json',
                          {'pid': os.getpid(), 'owner': 'chat-1'})
        self.assertIsNone(one.needs_chat())


class FindTheFlow(FlowState):
    """flow list and the hooks: a new chat finds a flow before any runner session exists."""

    def hook(self, event, chat, cwd=None, **data):
        res = subprocess.run([sys.executable, str(DRIVER), 'hook', event], cwd=cwd or self.repo,
                             env=self.env, input=json.dumps(dict(
                                 data, session_id=chat, cwd=str(cwd or self.repo))),
                             capture_output=True, text=True, timeout=60)
        return json.loads(res.stdout) if res.stdout.strip() else None

    def start(self, kind='complex', chat='chat-1'):
        env = dict(self.env, CLAUDE_CODE_SESSION_ID=chat)
        autopilot_ready.driver_off(self.env['AUTOPILOT_CONFIG'])  # the worker claims of the test
        return self.ap('flow', 'start', '--kind', kind, '--task', 'build the digest',
                       env=env)['flow']

    def test_a_flow_in_triage_from_the_main_folder_and_a_linked_worktree(self):
        flow = self.start()
        self.assertEqual(self.ap('flow', 'list', '--active')['flows'], [])  # no work yet
        self.ap('flow', 'claim', '--flow', flow, '--worker', 'triage-1', '--stage', 'triage')
        wt = Path(self.tmp.name) / 'wt'
        git(self.repo, 'worktree', 'add', '-q', '-b', 'feature-x', str(wt))
        for cwd in (self.repo, wt):
            out = self.ap('flow', 'list', '--active', cwd=cwd)
            self.assertEqual([f['flow'] for f in out['flows']], [flow])
            f = out['flows'][0]
            self.assertEqual((f['stage'], f['why_active'], f['sessions'], f['watched']),
                             ('triage', ['active worker(s) triage-1'], [], False))
        other = Path(self.tmp.name) / 'other'
        other.mkdir()
        git(other, 'init', '-q')
        self.assertEqual(self.ap('flow', 'list', '--repo', str(other))['flows'], [])
        self.assertEqual(self.ap('flow', 'list', '--repo', str(wt))['count'], 1)
        ctx = self.hook('session-start', 'chat-2', cwd=wt)
        text = ctx['hookSpecificOutput']['additionalContext']
        self.assertIn(f'autopilot complex flow {flow} (build the digest) is at stage triage '
                      '(active worker(s) triage-1); no chat is watching it', text)
        self.assertIn('Another chat started it', text)
        self.assertIn('flow next --flow <flow>', text)
        self.ap('flow', 'release', '--flow', flow, '--worker', 'triage-1')
        self.assertEqual(self.ap('flow', 'list', '--active')['flows'], [])
        self.assertIsNone(self.hook('session-start', 'chat-2'))

    def test_the_stop_hook_directs_the_owner_chat_to_flow_next(self):
        flow = self.start()
        sdir = self.make_session(flow, '20261201-100000-run-aaaa', step='1', owner='chat-1',
                                 events=[{'seq': 1, 'kind': 'commit', 'commit': 'abc',
                                          'subject': 'add x'}])
        out = self.hook('stop', 'chat-1')
        self.assertEqual(out['decision'], 'block')
        self.assertIn(f'start `python3 "{common.SCRIPT}" flow next --flow {flow}` in the '
                      'background', out['reason'])
        self.assertNotIn(f'next {sdir.name}', out['reason'])
        self.assertIn('1 update(s) not posted yet. This chat started it.', out['reason'])
        self.assertIsNone(self.hook('stop', 'chat-2'))  # another chat's flow: no block
        # a watched flow: nothing to say
        common.write_json(self.state / 'flows' / flow / 'watcher.json', {'pid': os.getpid()})
        self.assertIsNone(self.hook('stop', 'chat-1'))
        self.assertIsNone(self.hook('prompt', 'chat-2'))

    def test_the_stop_hook_checks_the_update_lines_of_flow_next(self):
        flow = self.start()
        common.write_json(self.state / 'flows' / flow / 'watcher.json', {'pid': os.getpid()})
        common.write_json(self.state / 'flows' / flow / 'to-post.json',
                          {'t': time.time(), 'lines': ['[Story 1 · run] • Commit abc: add x']})
        out = self.hook('stop', 'chat-1', last_assistant_message='Working on it.')
        self.assertEqual(out['decision'], 'block')
        self.assertIn(f'update lines for flow {flow}', out['reason'])
        self.assertIn('[Story 1 · run] • Commit abc: add x', out['reason'])
        self.assertFalse((self.state / 'flows' / flow / 'to-post.json').exists())


if __name__ == '__main__':
    unittest.main()
