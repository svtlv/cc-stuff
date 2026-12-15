"""What the chat and the worker read about a lost session: next, watch-status and the hooks, before
and after a restart. Nothing starts here: each session is a set of files, and a restart is a
check of the watchdog whose resume runs in this process."""
import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)
from autopilot_driver import common, guard, hooks, watch  # noqa: E402
import test_autopilot_guard as guards  # noqa: E402  (module imports: their tests do not run twice)
import test_autopilot_watchdog as watchdogs  # noqa: E402
from test_autopilot_guard import FLOW, LOST, NEW, OLD  # noqa: E402

LIVE = watchdogs.LIVE
WROTE = 1_700_000_000.0
STAMP = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(WROTE))
AP = f'python3 "{common.SCRIPT}"'
LIMIT_RE = r"LIMIT claude You've hit your limit · resets \d\d:\d\d \(in 30 min\)"


class LostCase(watchdogs.CheckCase):
    """A lost session of chat-1 that wrote last at WROTE."""

    def setUp(self):
        super().setUp()
        os.chdir(self.repo)  # temp_folder goes back

    def session(self, sid=OLD, st=LOST, limit=False, owner='chat-1', **kw):
        st = dict(st, updated=WROTE)
        if limit:
            st['limit'] = {'tool': 'claude', 'message': "You've hit your limit",
                           'resets_at': common.now() + 1800}
        return super().session(sid, st=st, owner=owner, **kw)

    def simple_flow(self, **info):
        """A flow with no claim, no question and no story: only its sessions can keep it active."""
        self.flow(**{'kind': 'simple', 'repo': str(self.repo), 'task': 'add caching',
                     'stage': 'run', 'owner': 'chat-1', **info})

    def restart(self):
        """The watchdog restarts the lost session; the id of the new one."""
        self.child_here()
        self.check()
        return guard.newest(OLD)

    def next(self, session=OLD, worker=None):
        """The lines of AP next."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            watch.cmd_next(argparse.Namespace(session=session, worker=worker, timeout=0,
                                              catch_up=False, json=False))
        return out.getvalue().splitlines()

    def line(self, start, **kw):
        """The one line of AP next that starts with start."""
        [found] = [x for x in self.next(**kw) if x.startswith(start)]
        return found

    def watch_status(self, session=None):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            watch.cmd_watch_status(argparse.Namespace(session=session))
        return {w['session']: w for w in json.loads(out.getvalue())['sessions']}

    def hook(self, event='prompt', chat='chat-1'):
        """The text of a hook, '' when it says nothing."""
        out = io.StringIO()
        data = json.dumps({'session_id': chat, 'cwd': str(self.repo)})
        with mock.patch.object(sys, 'stdin', io.StringIO(data)), \
                guards.own_sleep(hooks, mock.Mock()), contextlib.redirect_stdout(out):
            hooks.cmd_hook(argparse.Namespace(event=event))
        if not out.getvalue():
            return ''
        found = json.loads(out.getvalue())
        return found['reason'] if event == 'stop' \
            else found['hookSpecificOutput']['additionalContext']


class WatchStatus(LostCase):

    def test_a_newer_session_of_the_same_work(self):
        self.session()
        self.session(NEW, age=60, st=LIVE)
        self.assertEqual(list(self.watch_status()), [NEW])
        old = self.watch_status(OLD)[OLD]
        self.assertEqual((old['resume'], old['resume_problem'], old['no_resume'],
                          old['needs_resume']), (None, None, f'{NEW} is newer', False))
        self.assertEqual(self.line('no resume'), f'no resume needed: {NEW} is newer')


class RunHooks(LostCase):
    """The hooks for a session outside a flow with flow.json."""

    def new_session(self, sid, st, **meta):
        return super().new_session(sid, st, owner='chat-1', **meta)

    def test_the_open_limit(self):
        self.session(limit=True)
        self.assertRegex(self.hook(), rf'\(last write {STAMP}; {LIMIT_RE}\)')

    def test_after_a_restart_it_names_the_new_session(self):
        self.session()
        new = self.restart()
        text = self.hook()
        self.assertIn(f'autopilot run session {new} ({self.plan}) goes on for session {OLD} '
                      f'(last write {STAMP}) and is running; no chat is watching it', text)
        self.assertNotIn(f'resume {OLD}', text)
        self.assertIn(f'start `{AP} next {new} --catch-up` in the background', self.hook('stop'))


class FlowHooks(LostCase):
    """The hooks for a flow with flow.json."""

    def recover(self):
        return f'Resume first: run `{AP} flow recover --flow {FLOW}` and do its action.'

    def test_the_stop_hook(self):
        self.simple_flow()
        self.session()
        text = self.hook('stop')
        self.assertIn(f'{self.recover()} Before ending the turn, start `{AP} flow next --flow '
                      f'{FLOW}` in the background', text)
        self.assertEqual(self.hook('stop', chat='chat-2'), '')


if __name__ == '__main__':
    unittest.main()
