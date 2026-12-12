"""Autopilot 2: `question shown --notify --nudge`: the push notice and the nudge process."""
import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import sys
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
import autopilot_ready  # noqa: E402
from autopilot_driver import (  # noqa: E402
    common, flows, flowwatch, qnudge, qshow, questions, timing, wake, watch)
from test_autopilot_flowwatch import TAB, Clocked, dead_pid  # noqa: E402
from test_autopilot_flows import FlowRepo  # noqa: E402


class Stop(Exception):
    """Ends a nudge run in the middle, so a test can act between two wake lines."""


class NudgeBase(Clocked):
    """A flow with a chat tab that can be typed into, a clock the test moves and a fake typist."""

    def setUp(self):
        super().setUp()
        for module, name, value in ((qnudge, 'now', lambda: self.clock),
                                    (timing, 'now', lambda: self.clock),  # the clock times
                                    (qnudge, 'time', types.SimpleNamespace(sleep=self.sleep)),
                                    (qnudge, 'POLL_S', 60),
                                    (qnudge, 'wake_mode', lambda: 'type')):
            patcher = unittest.mock.patch.object(module, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.typed, self.stop_at, self.notices = [], None, []
        self.real_run_quiet = common.run_quiet
        for patcher in (
                unittest.mock.patch.object(common, 'run_quiet', self.type_line),
                # `question shown --notify`, and the notice of the wake line
                unittest.mock.patch.object(qnudge, 'notify', self.notice),
                unittest.mock.patch.object(wake, 'notify', self.notice)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.edit_flow_json(self.flow, tab=TAB)

    def sleep(self, seconds):
        self.clock += seconds
        if self.stop_at is not None and len(self.typed) + len(self.notices) >= self.stop_at:
            raise Stop

    def type_line(self, argv, **kwargs):
        if argv[0] != TAB['bin']:  # only the typist is fake
            return self.real_run_quiet(argv, **kwargs)
        self.typed.append((self.clock, argv))
        return 0, ''

    def notice(self, title, text):
        self.notices.append((self.clock, title, text))
        return 'sent'

    def nudge(self, qid, stop_at=None):
        """Run the nudge until the question is closed (or until stop_at wake lines were made)."""
        self.stop_at = stop_at
        try:
            qnudge.run(self.flow, qid)
        except Stop:
            pass

    def head(self, **kw):
        return self.add('Accept the epic?', kind='draft', options=None, decision='design', **kw)


class ShownNotification(NudgeBase):

    def shown(self, qid, **flags):
        args = argparse.Namespace(**dict(dict(qid=qid, notify=False, nudge=False), **flags))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            qnudge.cmd_question_shown(args)
        return json.loads(out.getvalue())

    def test_one_notice_for_a_shown_question_and_one_for_each_later_show(self):
        qid = self.add()
        out = self.shown(qid, notify=True)
        self.assertEqual(out['notified'], 'sent')
        self.assertEqual(len(self.notices), 1)
        _, title, text = self.notices[0]
        self.assertEqual(title, f'Autopilot question · {self.flow}')
        at = time.strftime('%H:%M', time.localtime(self.clock + 600))
        self.assertEqual(text, f'Which store? (default at {at})')  # the question and the clock
        # shown before (a replay or a reminder): the notice goes out again
        self.clock += 400
        again = self.shown(qid, notify=True)
        self.assertEqual((again['already_shown'], again['notified']), (True, 'sent'))
        self.assertEqual(len(self.notices), 2)
        self.assertIn(f"(default at {time.strftime('%H:%M', time.localtime(self.clock + 200))})",
                      self.notices[1][2])

    def test_no_notice_without_the_flag_and_the_status_comes_back(self):
        qid = self.add()
        out = self.shown(qid)
        self.assertNotIn('notified', out)
        self.assertNotIn('nudge', out)
        self.assertEqual(self.notices, [])
        with unittest.mock.patch.object(qnudge, 'notify', return_value='no-tool'):
            self.assertEqual(self.shown(qid, notify=True)['notified'], 'no-tool')

    def test_the_notice_text_is_short_and_has_no_default_for_a_question_that_waits(self):
        long = 'Which store? ' + 'x' * 400
        view = {'flow': 'f', 'story': 'Story 3: UserService', 'question': long,
                'default_in_s': None}
        title, text = qshow.notice(view)
        self.assertEqual(title, 'Autopilot question · f · Story 3: UserService')
        self.assertLessEqual(len(text), qshow.NOTICE_MAX)
        self.assertTrue(text.endswith('…'))
        self.assertNotIn('default', text)

    def test_a_nudge_that_does_not_start_gives_failed_and_the_form_still_comes(self):
        qid = self.add()
        with unittest.mock.patch.object(qnudge.subprocess, 'Popen', side_effect=OSError('no')):
            out = self.shown(qid, notify=True, nudge=True)
        self.assertEqual((out['nudge'], out['notified']), ('failed', 'sent'))
        self.assertIn('Question', out['text'])

    def test_shown_with_the_nudge_flag_starts_the_nudge(self):
        qid = self.add()
        with unittest.mock.patch.object(qnudge, 'launch', return_value='started') as launch:
            out = self.shown(qid, nudge=True)
        launch.assert_called_once_with(self.flow, qid)
        self.assertEqual(out['nudge'], 'started')


class TimerNudge(NudgeBase):
    """The nudge of `ask-timer start --nudge`: a wake line at the reminder and at the deadline."""

    def setUp(self):
        super().setUp()
        patcher = unittest.mock.patch.object(qnudge, 'own_tab', lambda: TAB)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.path = timing.timer_path('nudge-t1')
        self.addCleanup(lambda: self.path.exists() and self.path.unlink())
        common.write_json(self.path, {'decision': 'run_start', 'started': self.clock,
                                      'state': 'pending', 'deadline': self.clock + 1800,
                                      'remind_before': 600, 'reminded': False, 'text': 'form'})

    def run_nudge(self):
        try:
            qnudge.run_timer('nudge-t1')
        except Stop:
            self.fail('the nudge did not end')

    def test_one_line_at_the_reminder_and_one_at_the_deadline(self):
        start = self.clock
        self.run_nudge()
        self.assertEqual(len(self.typed), 2)
        self.assertEqual([t[0] - start for t in self.typed], [1200, 1800])
        self.assertIn('timer nudge-t1 reminder', ' '.join(self.typed[0][1]))
        self.assertIn('timer nudge-t1 expired', ' '.join(self.typed[1][1]))
        self.assertIn('AP ask-timer wait --id nudge-t1', ' '.join(self.typed[1][1]))

    def test_it_ends_at_once_when_the_timer_is_not_pending(self):
        common.write_json(self.path, dict(common.read_json(self.path), state='cancelled'))
        self.run_nudge()
        self.assertEqual((self.typed, self.notices), ([], []))

    def test_without_a_tab_it_sends_a_notice(self):
        with unittest.mock.patch.object(qnudge, 'own_tab', lambda: None):
            self.run_nudge()
        self.assertEqual((len(self.typed), len(self.notices)), (0, 2))

    def test_an_orca_chat_gets_the_lines_with_agent_send(self):
        agent = {'id': 'orca-chat', 'bin': TAB['bin']}  # the fake typist records it
        with unittest.mock.patch.object(qnudge, 'own_tab', lambda: None), \
                unittest.mock.patch.object(qnudge, 'own_agent', lambda: agent):
            self.run_nudge()
        self.assertEqual([argv[1:4] for _, argv in self.typed],
                         [['agent', 'send', 'orca-chat']] * 2)
        self.assertEqual(self.notices, [])

    def test_launch_gives_failed_when_the_process_does_not_start(self):
        with unittest.mock.patch.object(qnudge.subprocess, 'Popen', side_effect=OSError('no')):
            self.assertEqual(qnudge.launch_timer('nudge-t1'), 'failed')


class Launch(NudgeBase):

    class Proc:
        pid = os.getpid()  # a process that lives

    def test_one_nudge_for_each_question_and_timer(self):
        qid = self.add()
        self.assertEqual(qnudge.launch(self.flow, qid), 'none')  # not shown yet: no timer
        questions.shown(qid)
        with unittest.mock.patch.object(qnudge.subprocess, 'Popen',
                                        return_value=self.Proc) as popen:
            self.assertEqual(qnudge.launch(self.flow, qid), 'started')
            self.assertEqual(qnudge.launch(self.flow, qid), 'running')
            self.assertEqual(qnudge.launch(self.flow, qid), 'running')
        popen.assert_called_once()
        argv = popen.call_args[0][0]
        self.assertEqual(argv[1:], [str(common.SCRIPT), '_nudge', self.flow, qid])
        record = common.read_json(qnudge.nudge_file(self.flow, qid))
        self.assertEqual((record['pid'], record['shown']), (os.getpid(), self.clock))
        # the nudge process is gone (a reboot): the next show starts one again
        common.write_json(qnudge.nudge_file(self.flow, qid), dict(record, pid=dead_pid()))
        with unittest.mock.patch.object(qnudge.subprocess, 'Popen',
                                        return_value=self.Proc) as popen:
            self.assertEqual(qnudge.launch(self.flow, qid), 'started')
        popen.assert_called_once()

    def test_nothing_starts_for_a_closed_question(self):
        qid = self.add()
        questions.shown(qid)
        questions.answer(qid, choice=1, by='user')
        with unittest.mock.patch.object(qnudge.subprocess, 'Popen') as popen:
            self.assertEqual(qnudge.launch(self.flow, qid), 'none')
        popen.assert_not_called()


class Silence(NudgeBase):
    """The chat shows a question, ends its turn and nobody answers."""

    def test_wake_at_the_reminder_then_repost_then_the_deadline_closes_it(self):
        qid = self.head()
        second = self.add('Which cache?')
        self.next()  # the chat gets the head ...
        questions.shown(qid)  # ... shows it and ends its turn
        remind_at = self.clock + 3600 - 900
        self.nudge(qid, stop_at=1)
        # one wake line, typed into the tab of the chat at the reminder time
        self.assertEqual(len(self.typed), 1)
        at, argv = self.typed[0]
        self.assertTrue(remind_at <= at < remind_at + 60)
        self.assertEqual(argv[:2], ['/usr/bin/tmux', 'send-keys'])
        self.assertIn(f'autopilot: question {qid} waits: run AP flow next --flow {self.flow}',
                      argv)
        # the woken chat runs flow next and gets the form again (REPOST)
        out = self.next()
        self.assertEqual((out['question']['qid'], out['question']['reminder']), (qid, True))
        self.assertIn('REPOST', flowwatch.flow_text(out))
        # it shows the form and ends its turn again; no reply: the nudge goes on to the deadline
        self.nudge(qid)
        self.assertEqual(len(self.typed), 2)  # no second line at the reminder time
        deadline_wake = self.typed[1][0]
        self.assertTrue(deadline_wake >= remind_at + 900)
        got = questions.list_questions(self.flow)['questions'][0]
        self.assertEqual((got['state'], got['answer']['by'], got['answer']['summary']),
                         ('answered', 'auto', 'accept'))
        # flow next now gives the closed line and the next head
        out = self.next()
        self.assertEqual([c['qid'] for c in out['closed']], [qid])
        self.assertEqual(out['question']['qid'], second)
        self.assertIn(f'⏱ {qid} no reply in 60 min: took "accept"', flowwatch.flow_text(out))
        self.assertEqual(self.notices, [])  # a tab exists: no desktop notice

    def test_the_nudge_sweeps_at_the_deadline_when_the_chat_is_idle(self):
        qid = self.add()  # a choice: 10 min, a reminder when a third is left
        questions.shown(qid)
        self.nudge(qid)
        self.assertEqual(len(self.typed), 2)  # the reminder (at 6m40s) and the deadline
        self.assertEqual(self.get_state(qid), ('answered', 'auto'))

    def get_state(self, qid):
        q = next(x for x in questions.list_questions(self.flow)['questions'] if x['qid'] == qid)
        return q['state'], (q['answer'] or {}).get('by')

    def test_without_a_tab_it_sends_a_desktop_notice_instead(self):
        self.edit_flow_json(self.flow, tab=None)
        qid = self.add()
        questions.shown(qid)
        self.nudge(qid)
        self.assertEqual(self.typed, [])
        self.assertEqual(len(self.notices), 2)
        self.assertIn(qid, self.notices[0][2])

    def test_a_tab_that_cannot_be_typed_into_gives_a_notice_too(self):
        qid = self.add()
        questions.shown(qid)
        with unittest.mock.patch.object(common, 'run_quiet', return_value=(1, 'no pane')):
            self.nudge(qid, stop_at=1)  # the typist fails
        self.assertEqual(len(self.notices), 1)

    def test_it_ends_after_an_answer_and_wakes_nobody(self):
        qid = self.add()
        questions.shown(qid)
        questions.answer(qid, choice=1, by='user')
        self.nudge(qid)
        self.assertEqual((self.typed, self.notices), ([], []))

    def test_a_chat_that_waits_in_flow_next_needs_no_wake_line(self):
        qid = self.add()
        questions.shown(qid)
        common.write_json(self.state / 'flows' / self.flow / 'watcher.json',
                          {'pid': os.getpid(), 'owner': 'chat-1', 'started': self.clock})
        self.nudge(qid)  # the watcher reports the reminder and the closed question itself
        self.assertEqual((self.typed, self.notices), ([], []))
        self.assertEqual(self.get_state(qid), ('answered', 'auto'))

    def test_a_closed_question_that_the_chat_reported_needs_no_wake_line(self):
        qid = self.add()
        questions.shown(qid)
        self.clock += 700
        questions.list_questions(self.flow)  # another call closes it
        out = self.next()  # the chat reports it
        self.assertEqual([c['qid'] for c in out['closed']], [qid])
        self.nudge(qid)
        self.assertEqual((self.typed, self.notices), ([], []))

    def test_more_time_moves_the_wake_lines(self):
        qid = self.add()
        questions.shown(qid)
        questions.extend(qid, by='3h')
        self.nudge(qid)
        self.assertEqual(len(self.typed), 1)  # no reminder; only the deadline, 3 h later
        self.assertGreaterEqual(self.typed[0][0], 1_000_000.0 + 3 * 3600)

    def test_a_question_without_a_timer_never_wakes_the_chat(self):
        qid = self.add(options=None, recommend=None, decision='question')
        questions.shown(qid)
        self.stop_at = None
        calls = []

        def sleep(seconds):
            calls.append(seconds)
            self.clock += seconds
            if len(calls) > 50:
                questions.answer(qid, text='ok', by='user')  # the user answers at last
        with unittest.mock.patch.object(qnudge, 'time', types.SimpleNamespace(sleep=sleep)):
            qnudge.run(self.flow, qid)
        self.assertEqual((self.typed, self.notices), ([], []))
        self.assertGreater(len(calls), 50)

    def test_a_gone_flow_ends_the_command_with_an_error(self):
        args = argparse.Namespace(flow='flow-none', qid='flow-none.q1')
        with self.assertRaises(SystemExit):
            with contextlib.redirect_stdout(io.StringIO()):
                qnudge.cmd_nudge(args)


class Unwatched(Clocked):
    """Story 14: a flow that no chat watches goes on. On each pass the conductor runs
    `qnudge.unwatched`: a head with a recommendation takes it at its time, a head with no
    recommendation gets one notice and waits for the user."""

    def watcher(self, **lease):
        """The flow watcher lease of `flow next` (flows/<flow>/watcher.json)."""
        common.write_json(common.flow_dir(self.flow) / 'watcher.json', lease)

    def stored(self, qid):
        return next(q for q in flows.flow_questions(self.flow) if q['qid'] == qid)

    def test_with_no_chat_the_driver_starts_the_timer_of_each_head(self):
        first = self.add(recommend=2)
        free = self.add('What else?', options=None, recommend=None, decision='question')
        self.assertEqual(qnudge.unwatched(self.flow), first)
        q = self.stored(first)
        self.assertEqual((q['shown'], q['shown_by'], q['deadline']),
                         (self.clock, 'driver', self.clock + 600))
        self.assertIsNone(qnudge.unwatched(self.flow))  # its timer runs: nothing to start
        self.clock += 599
        self.assertEqual(self.stored(first)['state'], 'open')
        self.clock += 2
        # the sweep takes the recommendation; the next head, with no recommendation, gets the
        # driver mark and its notice in the same pass, but no deadline
        self.assertEqual(qnudge.unwatched(self.flow), free)
        got = self.stored(first)
        self.assertEqual((got['state'], got['answer']['by'], got['answer']['summary']),
                         ('answered', 'auto', 'Files'))
        got = self.stored(free)
        self.assertEqual((got['shown_by'], got['deadline']), ('driver', None))
        self.clock += 30 * 24 * 3600
        self.assertIsNone(qnudge.unwatched(self.flow))  # it waits for the user: no second notice
        self.assertEqual(self.stored(free)['state'], 'open')
        questions.answer(free, text='nothing', by='user')
        self.assertEqual(self.stored(free)['state'], 'answered')

    def test_a_notice_that_fails_goes_on_to_the_wake_line_of_the_chat(self):
        with unittest.mock.patch.object(qnudge, 'wake_mode', return_value='type'), \
                unittest.mock.patch.object(qnudge, 'reach_flow_chat', return_value=True) as reach:
            for status, woken in (('sent', False), ('no-tool', True), ('failed', True)):
                with self.subTest(status=status):
                    reach.reset_mock()
                    qid = self.add('What else?', options=None, recommend=None,
                                   decision='question')
                    with unittest.mock.patch.object(qnudge, 'notify', return_value=status):
                        self.assertEqual(qnudge.unwatched(self.flow), qid)
                    self.assertEqual(reach.call_args_list,
                                     [unittest.mock.call(self.flow, qid)] if woken else [])
                    self.assertIn('driver_notified', self.stored(qid))
                    questions.answer(qid, text='ok', by='user')

    def test_a_notice_and_a_wake_line_that_both_fail_are_sent_again_on_the_next_pass(self):
        qid = self.add('What else?', options=None, recommend=None, decision='question')
        with unittest.mock.patch.object(qnudge, 'wake_mode', return_value='type'), \
                unittest.mock.patch.object(qnudge, 'notify', return_value='failed'), \
                unittest.mock.patch.object(qnudge, 'reach_flow_chat', return_value=False):
            self.assertEqual(qnudge.unwatched(self.flow), qid)
            self.assertNotIn('driver_notified', self.stored(qid))  # no way went through
        with unittest.mock.patch.object(qnudge, 'wake_mode', return_value='type'), \
                unittest.mock.patch.object(qnudge, 'notify', return_value='sent') as notify:
            self.assertEqual(qnudge.unwatched(self.flow), qid)  # the target is back
            self.assertEqual(notify.call_count, 1)
            self.assertIsNone(qnudge.unwatched(self.flow))
        self.assertIn('driver_notified', self.stored(qid))

    def test_a_pid_that_another_process_uses_is_no_watch(self):
        qid = self.add()
        me = common.own_token()
        self.watcher(pid=os.getpid(), proc=me, owner='chat-1')
        self.assertTrue(flows.watcher_state(self.flow)['watched'])
        self.watcher(pid=os.getpid(), proc='the token of an older process', owner='chat-1')
        self.assertFalse(flows.watcher_state(self.flow)['watched'])
        self.assertEqual(qnudge.unwatched(self.flow), qid)  # the timer starts: nobody watches

    def test_a_chat_that_watches_shows_the_head_itself(self):
        qid = self.add()
        self.watcher(pid=os.getpid(), owner='chat-1')  # a live `flow next`
        self.assertIsNone(qnudge.unwatched(self.flow))
        self.watcher(pid=None, ended=self.clock)  # between two watches of the chat
        self.assertIsNone(qnudge.unwatched(self.flow))
        self.assertIsNone(self.stored(qid)['shown'])
        self.watcher(pid=None, ended=self.clock - common.WATCH_GAP_S - 5)  # the chat is gone
        self.assertEqual(qnudge.unwatched(self.flow), qid)
        # a chat that comes later shows the same head with the time that is left
        self.clock += 100
        again = questions.shown(qid)
        self.assertEqual((again['already_shown'], again['auto_answer_in_s']), (True, 500))

    def test_a_watcher_that_died_with_no_end_is_no_watch(self):
        qid = self.add()
        self.watcher(pid=dead_pid(), owner='chat-1')  # a killed `flow next`: no `ended`
        self.assertEqual(qnudge.unwatched(self.flow), qid)

    def test_a_driver_timer_sends_one_notice_and_none_in_tests(self):
        qid = self.add()
        notices = []
        with unittest.mock.patch.object(
                qnudge, 'notify', lambda title, text: notices.append((title, text)) or 'sent'):
            with unittest.mock.patch.object(qnudge, 'wake_mode', lambda: 'type'):
                self.assertEqual(qnudge.unwatched(self.flow), qid)
                self.assertIsNone(qnudge.unwatched(self.flow))  # its timer runs: no second notice
            self.assertEqual(len(notices), 1)
            self.assertEqual(notices[0][0], f'Autopilot question · {self.flow}')
            self.assertTrue(notices[0][1].startswith('Which store?'), notices)
            second = self.add('Which cache?')
            questions.answer(qid, choice=1, by='user')
            self.assertEqual(qnudge.unwatched(self.flow), second)  # AUTOPILOT_WAKE=off
            self.assertEqual(len(notices), 1)
            free = self.add('What else?', options=None, recommend=None, decision='question')
            questions.answer(second, choice=1, by='user')
            with unittest.mock.patch.object(qnudge, 'wake_mode', lambda: 'type'):
                self.assertEqual(qnudge.unwatched(self.flow), free)  # no recommendation: one notice
                self.assertIsNone(qnudge.unwatched(self.flow))
            self.assertEqual(len(notices), 2)
            self.assertTrue(notices[1][1].startswith('What else?'), notices)

    def test_a_stop_before_the_notice_sends_it_on_the_next_pass(self):
        qid = self.add(decision='question', recommend=None, options=None)
        with unittest.mock.patch.object(qnudge, 'wake_mode', return_value='type'), \
                unittest.mock.patch.object(qnudge, 'notify', return_value='sent') as notify, \
                unittest.mock.patch.object(qnudge, 'mark_notified'):  # the conductor stops here
            self.assertEqual(qnudge.unwatched(self.flow), qid)
        self.assertNotIn('driver_notified', self.stored(qid))
        with unittest.mock.patch.object(qnudge, 'wake_mode', return_value='type'), \
                unittest.mock.patch.object(qnudge, 'notify', return_value='sent') as notify:
            self.assertEqual(qnudge.unwatched(self.flow), qid)  # the next conductor
            self.assertEqual(notify.call_count, 1)
            self.assertIsNone(qnudge.unwatched(self.flow))  # marked: no third notice
            self.assertEqual(notify.call_count, 1)
        self.assertIn('driver_notified', self.stored(qid))

    def test_a_driver_timer_is_no_show_to_the_user(self):
        qid = self.add(decision='triage')
        self.assertEqual(qnudge.unwatched(self.flow), qid)
        q = self.stored(qid)
        self.assertIsNotNone(qshow.unshown_warning(q, 'agent'))  # the user never saw it
        # the same chat comes back after the watch gap: the head it got before comes again
        common.write_json(common.flow_dir(self.flow) / 'seen.json', {'head': qid})
        out = self.next()
        self.assertEqual((out['question']['qid'], out['question']['not_shown']), (qid, True))
        shown = questions.shown(qid)  # the chat shows it: the timer keeps its deadline
        self.assertEqual((shown['already_shown'], 'shown_by' in shown), (True, False))
        self.assertNotIn('shown_by', self.stored(qid))
        self.assertIsNone(qshow.unshown_warning(self.stored(qid), 'agent'))

    def test_the_time_of_question_extend_wins_and_a_busy_lock_waits(self):
        qid = self.add()
        questions.extend(qid, by='30m')
        with watch.queue_lock(self.flow):  # a queue command holds the lock: the next pass
            self.assertIsNone(qnudge.unwatched(self.flow))
        self.assertIsNone(self.stored(qid)['shown'])
        self.assertEqual(qnudge.unwatched(self.flow), qid)
        [view] = questions.list_questions(self.flow)['questions']
        self.assertEqual(view['auto_answer_in_s'], 1800)


class RealProcess(FlowRepo):
    """The detached nudge process of `question shown --nudge`, end to end."""

    def setUp(self):
        super().setUp()
        self.env.update(AUTOPILOT_NUDGE_POLL_S='0.2', AUTOPILOT_WAKE='off')
        autopilot_ready.driver_off(self.env['AUTOPILOT_CONFIG'])  # no conductor: the nudge only
        self.flow = self.ap('flow', 'start', '--kind', 'simple', '--task', 'cache')['flow']

    def pid_gone(self, pid, seconds=15):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if not common.pid_alive(pid):
                return True
            time.sleep(0.1)
        return False

    def test_the_process_lives_while_the_question_is_open_and_ends_after_the_answer(self):
        q = self.ap('question', 'add', '--flow', self.flow, '--from', 'plan-1', '--question',
                    'Which store?', '--option', 'SQLite', '--option', 'Files', '--recommend',
                    '1', '--reason', 'fewer services', '--decision', 'choice')
        first = self.ap('question', 'shown', q['qid'], '--nudge')
        self.assertEqual(first['nudge'], 'started')
        record = common.read_json(qnudge.nudge_file(self.flow, q['qid']))
        self.addCleanup(common.kill_tree, record['pid'], False)
        time.sleep(0.5)
        self.assertTrue(common.pid_alive(record['pid']))
        self.assertEqual(self.ap('question', 'shown', q['qid'], '--nudge')['nudge'], 'running')
        self.ap('question', 'answer', q['qid'], '--reply', '2')
        self.assertTrue(self.pid_gone(record['pid']), 'the nudge did not end')


if __name__ == '__main__':
    unittest.main()
