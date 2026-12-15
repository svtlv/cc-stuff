"""Autopilot 2: `question shown --notify --nudge`: the push notice and the nudge process."""
import argparse
import contextlib
import io
import json
from pathlib import Path
import sys
import types
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / 'autopilot/skills/autopilot/scripts/autopilot.py'
sys.path.insert(0, str(DRIVER.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from autopilot_driver import common, flowwatch, qnudge, questions, timing, wake  # noqa: E402
from test_autopilot_flowwatch import TAB, Clocked  # noqa: E402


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

    def test_a_nudge_that_does_not_start_gives_failed_and_the_form_still_comes(self):
        qid = self.add()
        with unittest.mock.patch.object(qnudge.subprocess, 'Popen', side_effect=OSError('no')):
            out = self.shown(qid, notify=True, nudge=True)
        self.assertEqual((out['nudge'], out['notified']), ('failed', 'sent'))
        self.assertIn('Question', out['text'])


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

    def test_launch_gives_failed_when_the_process_does_not_start(self):
        with unittest.mock.patch.object(qnudge.subprocess, 'Popen', side_effect=OSError('no')):
            self.assertEqual(qnudge.launch_timer('nudge-t1'), 'failed')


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


if __name__ == '__main__':
    unittest.main()
