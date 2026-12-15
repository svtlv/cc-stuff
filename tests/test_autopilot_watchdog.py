"""One check of the watchdog (watchdog.check): the restart of a lost session, the limit wait, the
budget and the line for the user. Then the loop around it (watchdog.run), with a fake clock. No
supervisor, no runner and no watchdog process starts here: the resume child is a fake result or a
call in this process, and a new session is a set of files."""
import argparse
import contextlib
import io
import itertools
import json
import os
from pathlib import Path
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)
from autopilot_driver import (  # noqa: E402
    account, cli, common, conductlaunch, conductrec, conductwatch, control, guard, sessions,
    wake, watchdog, watchdogjob)
import test_autopilot_guard as guards  # noqa: E402  (a module import: its tests do not run twice)
from test_autopilot_guard import FLOW, GONE, NEW, OLD, T  # noqa: E402

LIVE = {'status': 'running', 'pid': os.getpid(), 'pid_token': common.own_token()}
DONE = (0, json.dumps({'session': NEW}))


class CheckCase(guards.GuardCase):
    """A state folder, and a resume child that gives DONE (self.child)."""

    def setUp(self):
        super().setUp()
        os.environ['AUTOPILOT_WAKE'] = 'off'  # GuardCase puts the environment back
        patcher = mock.patch.object(watchdog, 'resume_child', return_value=DONE)
        self.child = patcher.start()
        self.addCleanup(patcher.stop)
        self.ages = itertools.count(3000, -1)  # each new session is younger

    def check(self, t=T):
        return watchdog.check(t)

    def record(self, sid=OLD):
        return guard.read(self.folder(sid))

    def meta(self, sid=OLD):
        return common.read_json(self.folder(sid) / 'session.json')

    def log(self, sid=OLD):
        return common.read_jsonl(self.folder(sid) / 'decisions.jsonl')

    def new_session(self, sid, st, **meta):
        """The files that a session start makes, with a guard record of its own."""
        sdir = self.session(sid, age=next(self.ages), st=st, record=False, **meta)
        guard.start(sdir, self.meta(sid))
        return sdir

    def resume_here(self, session, st=LIVE, by='watchdog'):
        """(exit code, output) of AP resume in this process; the new session has the state st."""
        def start(sid, kind, target, cli_args, max_restarts, flow=None, extra=None):
            self.new_session(sid, st, kind=kind, target=target, flow=flow, **extra)
            return sessions.launched(sid)
        out = io.StringIO()
        with mock.patch.object(sessions, 'launch_reserved', side_effect=start), \
                contextlib.redirect_stdout(out):
            try:
                control.cmd_resume(argparse.Namespace(session=session, by=by))
                code = 0
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue()

    def child_here(self, st=LIVE):
        """The resume child is a real resume in this process."""
        self.child.side_effect = lambda session, env: self.resume_here(session, st)

    def sessions(self, skip=(OLD,)):
        """The ids of the other sessions."""
        return sorted(set(watchdog.load_sessions()) - set(skip))

    def switch(self, old, new, **fields):
        """The stored account switch of a chat that left the Claude profile old for new."""
        left, to = (account.current({'CLAUDE_CONFIG_DIR': str(self.dir / name)})
                    for name in (old, new))
        return {'id': 'switch-1', 'switched_at': T - 60, 'to': to, 'sessions': {}, 'from': [
            {'part': 'claude', 'value': account.part_of(left, 'claude'), 'since': None,
             'until': T - 60}], **fields}


class ConductorPass(CheckCase):
    """The conductor pass (Story 4): a lost conductor of a flow starts again through
    conductlaunch.start, detached and at once (a fake here), never as a timed child."""

    KEY = f'conductor {FLOW}'

    def setUp(self):
        super().setUp()
        self.global_config = self.dir / 'autopilot.config'
        self.key(True)
        for target, name, value in (
                (os.environ, None, {'AUTOPILOT_CONFIG': str(self.global_config)}),
                (conductlaunch, 'start', self.fake_start),
                (watchdog, 'child', refuse_child)):  # a conductor runs for hours: no timed child
            patcher = mock.patch.dict(target, value) if name is None \
                else mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.starts, self.start_error = [], None
        self.flow(repo=str(self.repo), stage='design')
        self.conductor()

    def key(self, on, path=None):
        (path or self.global_config).write_text(f"driver_steps = {'on' if on else 'off'}\n",
                                                encoding='utf-8')

    def fake_start(self, flow, by):
        if self.start_error:
            raise self.start_error
        self.starts.append((flow, by))
        return {'flow': flow, 'by': by, 'method': 'popen', 'pid': GONE, 'log': 'x'}

    def conductor(self, **fields):
        """The record of a conductor that died in the design stage."""
        return conductrec.update(FLOW, **{'state': 'running', 'stage': 'design', 'step': 'session',
                                          'pid': GONE, 'token': None, **fields})

    def found(self):
        return self.check()[self.KEY]

    def assert_found(self, action, reason, work):
        self.assertEqual(tuple(self.found()), (action, reason, work))

    def test_a_flow_with_the_launch_intent_and_no_record_gets_its_conductor(self):
        """`flow start` stopped after the one write of flow.json and before the record."""
        (common.flow_dir(FLOW) / conductrec.RECORD).unlink()
        self.assertEqual(conductwatch.record_flows(), [])
        self.assertFalse(conductwatch.has_work())
        self.flow(repo=str(self.repo), stage='design', conduct=True)
        self.assertEqual(conductwatch.record_flows(), [FLOW])
        self.assertTrue(conductwatch.has_work())
        self.assertIsNotNone(conductrec.read(FLOW))
        self.assert_found(watchdog.RESTARTED, 'its conductor started again (popen)', True)
        self.assertEqual(self.starts, [(FLOW, 'watchdog')])

    def test_the_give_up_wake_line_has_fixed_text_and_names_no_recover(self):
        lines = []
        with mock.patch.object(conductwatch, 'wake_mode', return_value='type'), \
                mock.patch.object(conductwatch, 'deliver',
                                  lambda info, line, short: lines.append(line)):
            for _ in range(conductrec.MAX_RESTARTS + 1):
                self.found()
        self.assertEqual(lines, [f'autopilot: reattach to flow {FLOW} (its conductor stopped): '
                                 f'run flow next --flow {FLOW}, then post the missed updates'])


def refuse_child(*args, **kwargs):
    raise AssertionError('the conductor pass starts no timed child')


class AccountSwitch(CheckCase):
    """The chat changed its account: the watchdog moves its live sessions with no chat."""

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(watchdog, 'switch_child', return_value=(0, '{}'))
        self.pass_ = patcher.start()
        self.addCleanup(patcher.stop)

    def live(self, sid=OLD, **meta):
        return self.session(sid, st=LIVE, account=account.current(
            {'CLAUDE_CONFIG_DIR': str(self.dir / 'A')}), **meta)

    def test_a_session_with_no_flow(self):
        sdir = self.live()
        common.write_json(sdir / 'chat-account.json', {'account_switch': self.switch('A', 'B')})
        self.check()
        self.assertEqual(self.pass_.call_count, 1)


class WakeLine(CheckCase):
    """The one line for the chat: fixed text and the flow id only."""

    TAB, OTHER_TAB = {'kind': 'tmux', 'handle': '%1', 'bin': 'tmux'}, {'kind': 'gone'}

    def setUp(self):
        super().setUp()
        os.environ.pop('AUTOPILOT_WAKE')
        self.child.return_value = (1, json.dumps({'error': 'rm -rf "$HOME"'}))
        real = common.run_quiet
        self.typed, self.typing = [], 0

        def run(argv, *args, **kw):
            if argv[0] != 'tmux':
                return real(argv, *args, **kw)
            self.typed.append(argv)
            return self.typing, ''
        for target, name, new in ((common, 'run_quiet', run),
                                  (wake, 'notify', mock.Mock(return_value='sent'))):
            patcher = mock.patch.object(target, name, new)
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)

    def wake(self, checks=3, **meta):
        """The checks of a session that its resume refuses."""
        self.session(**meta)
        for _ in range(checks):
            self.check()

    def test_the_budget_and_a_user_problem_wake_once_too(self):
        for name, meta in (('budget', {'record': {'restarts': 3}}),
                           ('user', {'repo': str(self.dir / 'nowhere')})):
            with self.subTest(name), mock.patch.object(guard, 'measure', return_value={}):
                self.notify.reset_mock()
                self.wake(**meta)
                self.notify.assert_called_once()


class LoopCase(CheckCase):
    """The loop in this process: a fake clock, and fake checks (self.checks[n] is the result of
    check n, {} after the last one)."""

    def setUp(self):
        super().setUp()
        self.t, self.times, self.checks = T, [], []
        self.lock = self.state / 'watchdog' / 'run.lock'

    def sleep(self, seconds):
        self.assertTrue(self.lock.exists())
        self.assertLess(len(self.times), 99, 'the loop does not end')
        self.t += seconds

    def fake_check(self, t):
        self.times.append(t)
        n = len(self.times)
        found = self.checks[n - 1] if n <= len(self.checks) else {}
        if isinstance(found, Exception):
            raise found
        return found

    def run_loop(self, check=None, **kw):
        kw.setdefault('sleep', self.sleep)
        with mock.patch.object(watchdog, 'check', check or self.fake_check):
            return watchdog.run(clock=lambda: self.t, **kw)

    def log_lines(self):
        return common.read_jsonl(self.state / 'watchdog' / 'watchdog.log')


class OneWatchdog(LoopCase):
    """run.lock: one watchdog for each state root."""

    def test_a_state_folder_that_was_emptied_gets_its_lock_again(self):
        def sleep(seconds):
            self.t += seconds
            if len(self.times) == 3:
                self.lock.unlink()
        self.assertEqual(self.run_loop(sleep=sleep), watchdog.IDLE)
        self.assertEqual(len([e for e in self.log_lines() if e.get('text') == 'started']), 2)
        self.assertFalse(self.lock.exists())


class TheEnd(LoopCase):
    """The idle end: it gives up the lock, looks at the work again, then ends."""

    LAST = 16  # the check before the end

    def end(self, after_check):
        """(why the loop ended, what it found after each release of the lock).
        after_check: {n: what happens after check n read the sessions}."""
        looked, real = [], watchdog.new_work

        def check(t):
            found = self.fake_check(t)
            after_check.get(len(self.times), lambda: None)()
            return found

        def new_work(*args):
            self.assertFalse(self.lock.exists())
            looked.append(real(*args))
            return looked[-1]
        with mock.patch.object(watchdog, 'new_work', new_work):
            return self.run_loop(check=check), looked

    def test_another_watchdog_took_the_lock(self):
        real = watchdog.new_work

        def new_work(*args):
            guards.lock_by(self.lock, os.getpid(), common.own_token())
            return real(*args)
        self.session(st=LIVE)
        with mock.patch.object(watchdog, 'new_work', new_work):
            self.assertEqual(self.run_loop(), watchdog.SECOND)
        self.assertEqual(len(self.times), self.LAST)


class Commands(LoopCase):
    """AP watchdog run and AP watchdog status."""

    def ap(self, *args):
        """The JSON output of a command in this process."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli.main(['watchdog', *args])
        return json.loads(out.getvalue())

    def test_a_test_has_no_watchdog_for_a_state_root_that_is_not_in_a_temp_folder(self):
        root = os.path.abspath(os.sep + 'ap-no-such-folder')
        os.environ['AUTOPILOT_STATE_DIR'] = root  # GuardCase puts it back
        self.assertEqual(os.environ[watchdogjob.SWITCH], 'off')
        out = io.StringIO()
        with self.assertRaises(watchdogjob.Fenced):
            watchdog.check()
        with mock.patch.object(watchdog, 'check') as check, \
                mock.patch.object(common, 'make_dirs') as made, \
                contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as end:
            cli.main(['watchdog', 'run', '--once'])
        self.assertEqual(end.exception.code, 1)
        self.assertIn('no watchdog for the state root', out.getvalue())
        check.assert_not_called()
        made.assert_not_called()
        with mock.patch.dict(os.environ):
            os.environ.pop(watchdogjob.SWITCH)  # it only computes with the name
            watchdogjob.require_run_allowed(root)


if __name__ == '__main__':
    unittest.main()
