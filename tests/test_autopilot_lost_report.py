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
from autopilot_driver import (  # noqa: E402
    common, flowdone, flows, guard, hooks, recover, watch, watchdog)
import test_autopilot_guard as guards  # noqa: E402  (module imports: their tests do not run twice)
import test_autopilot_watchdog as watchdogs  # noqa: E402
from test_autopilot_guard import FLOW, LOST, NEW, NEWER, OLD, T  # noqa: E402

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

    def other_branch(self):
        """The run folder of the session is on a branch that nobody expects."""
        guards.git(self.own_repo(), 'checkout', '-q', '-b', 'other')
        os.chdir(self.repo)


class LastWrite(LostCase):

    def last_write(self, sid=OLD):
        return guard.last_write(self.folder(sid), self.state_of(sid))

    def test_the_state_and_the_runner_output(self):
        sdir = self.session()
        self.assertEqual(self.last_write(), STAMP)
        log = sdir / 'output.log'
        log.write_text('a line\n', encoding='utf-8')
        for t, stamp in ((WROTE - 60, STAMP), (WROTE + 1, STAMP[:-2] + '21')):
            os.utime(log, (t, t))
            self.assertEqual(self.last_write(), stamp)

    def test_nothing_is_known(self):
        self.assertIsNone(guard.last_write(self.dir, {}))

    def test_the_end_of_a_lost_session_keeps_it(self):
        self.session()
        self.restart()
        self.assertEqual(self.state_of()['status'], 'stopped')
        self.assertEqual(self.last_write(), STAMP)

    def test_the_end_of_the_budget_keeps_it(self):
        self.session(record={'restarts': watchdog.MAX_RESTARTS, 'mark': {'commits': ['x']}})
        with mock.patch.object(guard, 'measure', return_value={}):
            self.check()
        self.assertEqual(self.state_of()['status'], 'failed')
        self.assertEqual(self.last_write(), STAMP)


class Next(LostCase):

    def test_a_lost_session(self):
        self.session()
        lines = self.next()
        at = lines.index('LOST')
        self.assertEqual(lines[at + 2:at + 4], [
            f'last write: {STAMP}',
            f'resume: run AP resume {OLD} now, then AP next <the session that it returns>'])
        self.assertNotIn('LIMIT', ' '.join(lines))

    def test_the_open_limit(self):
        self.session(limit=True)
        self.assertRegex(self.line('LIMIT'), f'^{LIMIT_RE}$')
        self.assertTrue(self.line('resume: run AP resume'))

    def test_a_worker_keeps_its_label(self):
        self.session()
        self.assertEqual(self.line('resume:', worker='run-1'),
                         f'resume: run AP resume {OLD} now, then AP next <the session that it '
                         'returns> --worker run-1')
        new = self.restart()
        self.assertEqual(self.line('RESUMED', worker='run-1'),
                         f'RESUMED as {new}: run AP next {new} --worker run-1')

    def test_after_a_restart_it_names_the_new_session(self):
        self.session()
        new = self.restart()
        text = '\n'.join(self.next())
        self.assertIn(f'STOPPED: resumed as {new}\n', text)
        self.assertIn(f'RESUMED as {new}: run AP next {new}\n', text)
        self.assertNotIn('resume: run', text)
        # the new one was resumed too: only the newest counts
        self.session(NEWER, age=-1, st=LIVE, restore_from=new)
        self.assertEqual(self.line('RESUMED'), f'RESUMED as {NEWER}: run AP next {NEWER}')

    def test_a_resume_that_a_kill_stopped(self):
        self.session()
        self.session(NEW, age=1, st={'status': 'starting'}, restore_from=OLD)
        common.write_json(self.folder(OLD) / 'ops' / 'resume.json', {'data': {'session': NEW}})
        self.assertTrue(self.line(f'resume: run AP resume {OLD} now'))  # nothing registered yet
        self.assertTrue(watch.watch_status(self.folder(OLD))['needs_resume'])
        self.session(NEW, age=1, st=LIVE, restore_from=OLD)  # the old one is not marked yet
        self.assertEqual(self.line('RESUMED'), f'RESUMED as {NEW}: run AP next {NEW}')
        self.assertFalse(watch.watch_status(self.folder(OLD))['needs_resume'])

    def test_a_folder_that_the_user_must_look_at(self):
        self.other_branch()
        self.session()
        text = '\n'.join(self.next())
        self.assertRegex(text, r'no resume yet, the user must look first: its folder .* is on '
                               r'other, not on work or ')
        self.assertNotIn('resume: run', text)

    def test_a_damaged_guard_record_keeps_the_command(self):
        self.session(record={'branches': 7})
        self.assertTrue(self.line('resume: run AP resume'))

    def test_another_session_has_no_such_lines(self):
        for st in (dict(LOST, status='failed', last_error='x'), dict(LOST, status='stopped'),
                   dict(LOST, status='done'), {'status': 'starting'}):
            with self.subTest(st=st):
                sdir = self.session(st=st)
                self.session(NEW, age=1, st=LIVE, restore_from=OLD)
                out = watch.report(sdir, common.read_json(sdir / 'state.json'), 0)
                self.assertEqual([out[k] for k in ('resumed_as', 'resume', 'resume_problem',
                                                   'no_resume', 'needs_resume')],
                                 [None, None, None, None, False])
                self.assertFalse([x for x in watch.next_text(out, sdir).splitlines()
                                  if x.startswith(('resume:', 'RESUMED', 'no resume'))])

    def test_a_resumed_session_whose_new_session_is_gone(self):
        sdir = self.session(st=dict(LOST, status='stopped', last_error=f'resumed as {NEW}'))
        w = watch.watch_status(sdir)
        self.assertEqual((w['resumed_as'], w['resume']), (None, None))

    def test_the_monitoring_reference_has_each_line(self):
        doc = ' '.join((ROOT / 'autopilot/skills/autopilot/references/monitoring.md').read_text(
            encoding='utf-8').split())
        part = doc.partition('### A Lost Supervisor')[2].partition(' ## ')[0]
        for out in ({'resume': 'AP resume <session>'}, {'resumed_as': '<new session>'},
                    {'resume_problem': '<reason>'}, {'no_resume': '<reason>'}):
            [line] = watch.loss_lines(dict(out, status='stopped'))
            first = line.partition(', then ')[0].partition(': run AP next')[0]
            with self.subTest(line=first):
                self.assertIn(f'| `{first}` |', part)
        self.assertIn('Run it at once. Then watch the session that it returns: '
                      '`AP next <new session>`', part)
        self.assertIn('("A Lost Supervisor" below)', doc)


class WatchStatus(LostCase):

    def test_it_lists_a_guarded_lost_session(self):
        self.session()
        w = self.watch_status()[OLD]
        self.assertEqual(
            (w['status'], w['unseen_updates'], w['last_write'], w['limit'], w['resume'],
             w['resumed_as'], w['resumed_from']),
            ('lost', 0, STAMP, None, f'AP resume {OLD}', None, None))
        self.assertEqual(self.watch_status(OLD)[OLD], w)

    def test_the_open_limit(self):
        self.session(limit=True)
        limit = self.watch_status()[OLD]['limit']
        self.assertEqual(limit['tool'], 'claude')
        self.assertAlmostEqual(limit['resets_in_s'], 1800, delta=60)

    def test_the_new_session_after_a_restart(self):
        self.session()
        new = self.restart()
        found = self.watch_status()
        self.assertEqual(list(found), [new])
        self.assertEqual(found[new]['resumed_from'], {'session': OLD, 'last_write': STAMP})
        self.assertEqual((found[new]['alive'], found[new]['resume']), (True, None))
        old = self.watch_status(OLD)[OLD]
        self.assertEqual((old['status'], old['resumed_as'], old['resume']), ('stopped', new, None))

    def test_it_does_not_list_a_lost_session_that_needs_no_resume(self):
        def stop_request():
            common.write_json(self.folder(OLD) / 'inbox' / '1.json', {'stop': True})
        for name, record, change in (
                ('unguarded', False, lambda: None),
                ('reported', None, lambda: common.write_json(
                    self.folder(OLD) / 'reported.json', {'t': 1})),
                ('stop request', None, stop_request),
                ('stopped flow', None, lambda: self.simple_flow(state='stopped'))):
            with self.subTest(name):
                self.session(record=record)
                change()
                self.assertEqual(self.watch_status(), {})
                for path in ('reported.json', 'inbox/1.json'):
                    (self.folder(OLD) / path).unlink(missing_ok=True)

    def test_a_newer_session_of_the_same_work(self):
        self.session()
        self.session(NEW, age=60, st=LIVE)
        self.assertEqual(list(self.watch_status()), [NEW])
        old = self.watch_status(OLD)[OLD]
        self.assertEqual((old['resume'], old['resume_problem'], old['no_resume'],
                          old['needs_resume']), (None, None, f'{NEW} is newer', False))
        self.assertEqual(self.line('no resume'), f'no resume needed: {NEW} is newer')

    def test_another_repository(self):
        self.session(repo=str(self.dir))
        self.assertEqual(self.watch_status(), {})

    def test_an_old_lost_session_is_among_many_others(self):
        def made(sid, st, record=None):
            return sid, watchdog.Session(sid, None, {}, st, record)
        everyone = dict([made('a-guarded', LOST, {'restarts': 0}), made('b-unguarded', LOST),
                         made('c-done', {'status': 'done'}, {'restarts': 0})]
                        + [made(f's{n:02}', {'status': 'done'}) for n in range(40)])
        self.assertEqual([s.id for s in watch.recent_sessions(everyone)],
                         [f's{n:02}' for n in reversed(range(40))] + ['a-guarded'])


class RunHooks(LostCase):
    """The hooks for a session outside a flow with flow.json."""

    def new_session(self, sid, st, **meta):
        return super().new_session(sid, st, owner='chat-1', **meta)

    def test_a_new_chat_hears_of_a_lost_session_and_resumes_it(self):
        self.session()
        text = self.hook(chat='chat-2')
        self.assertIn(f'autopilot run session {OLD} ({self.plan}) is lost, its supervisor is '
                      f'gone (last write {STAMP}); 0 update(s) not posted yet. Another chat '
                      f'started it. Resume it first: run `{AP} resume {OLD}` and start `{AP} next '
                      '<the session that it returns>` in the background.', text)
        self.assertIn('in a chat that did not start the run, offer this instead', text)
        self.assertIn('This chat started it.', self.hook())

    def test_the_open_limit(self):
        self.session(limit=True)
        self.assertRegex(self.hook(), rf'\(last write {STAMP}; {LIMIT_RE}\)')

    def test_the_stop_hook_keeps_the_owner_chat(self):
        self.session()
        text = self.hook('stop')
        self.assertIn(f'Resume it first: run `{AP} resume {OLD}` and', text)
        self.assertIn('Before ending the turn, do this', text)
        self.assertIn(f'`{AP} mark-reported {OLD}`', text)
        self.assertEqual(self.hook('stop', chat='chat-2'), '')
        with contextlib.redirect_stdout(io.StringIO()):
            flowdone.cmd_mark_reported(argparse.Namespace(session=OLD, flow=None))
        self.assertEqual(self.hook('stop') + self.hook(), '')

    def test_a_folder_that_the_user_must_look_at(self):
        self.other_branch()
        self.session()
        text = self.hook()
        self.assertIn('is on other, not on work', text)
        self.assertIn(f'Ask the user first, then run `{AP} resume {OLD}`', text)

    def test_after_a_restart_it_names_the_new_session(self):
        self.session()
        new = self.restart()
        text = self.hook()
        self.assertIn(f'autopilot run session {new} ({self.plan}) goes on for session {OLD} '
                      f'(last write {STAMP}) and is running; no chat is watching it', text)
        self.assertNotIn(f'resume {OLD}', text)
        self.assertIn(f'start `{AP} next {new} --catch-up` in the background', self.hook('stop'))

    def test_it_is_quiet_between_two_watches(self):
        self.session()
        for ago, quiet in ((1, True), (common.WATCH_GAP_S + 1, False)):
            common.write_json(self.folder(OLD) / 'watcher.json',
                              {'pid': None, 'ended': common.now() - ago})
            self.assertEqual(self.hook() == '', quiet)
        self.assertEqual(self.hook('stop')[:9], 'autopilot')

    def test_an_unguarded_lost_session_is_no_news(self):
        self.session(record=False)
        self.assertEqual(self.hook() + self.hook('stop'), '')


class FlowHooks(LostCase):
    """The hooks for a flow with flow.json."""

    def recover(self):
        return f'Resume first: run `{AP} flow recover --flow {FLOW}` and do its action.'

    def test_a_flow_with_only_a_lost_session(self):
        self.simple_flow()
        self.session()
        text = self.hook(chat='chat-2')
        self.assertIn(f'autopilot simple flow {FLOW} (add caching) is at stage run (1 lost '
                      'session(s)); no chat is watching it; 0 update(s) not posted yet. Another '
                      f'chat started it. The run session {OLD} is lost, its supervisor is gone '
                      f'(last write {STAMP}). {self.recover()}', text)
        self.assertIn('flow next --flow <flow>', text)
        self.assertEqual(text.count(OLD), 1)  # its sessions are not described one by one

    def test_a_story_and_the_open_limit(self):
        self.simple_flow(kind='complex', steps={'1': {'title': 'Catalog', 'state': 'running'}})
        self.session(step='1', limit=True)
        text = self.hook()
        self.assertIn('(stories left: 1; 1 lost session(s))', text)
        self.assertRegex(text, rf'The run session {OLD} of Story 1 is lost, its supervisor is '
                               rf'gone \(last write {STAMP}; {LIMIT_RE}\)\.')
        self.assertIn(self.recover(), text)

    def test_the_stop_hook(self):
        self.simple_flow()
        self.session()
        text = self.hook('stop')
        self.assertIn(f'{self.recover()} Before ending the turn, start `{AP} flow next --flow '
                      f'{FLOW}` in the background', text)
        self.assertEqual(self.hook('stop', chat='chat-2'), '')

    def test_a_folder_that_the_user_must_look_at(self):
        self.other_branch()
        self.simple_flow()
        self.session()
        text = self.hook()
        self.assertIn('is on other, not on work', text)
        self.assertIn(f'Ask the user first, then run `{AP} flow recover --flow {FLOW}`', text)

    def test_flow_recover_gives_no_resume_for_another_branch(self):
        self.other_branch()
        self.simple_flow()
        self.session()
        [item] = recover.plan(FLOW)['items']
        self.assertEqual(item['action'], 'blocked')
        self.assertIn('exact resume lost: its folder', item['why'])
        self.assertIn('is on other, not on work', item['why'])
        self.assertIn(f'AP resume {OLD}', item['user_step'])

    def test_after_a_restart_it_names_the_new_session(self):
        self.simple_flow(kind='complex', steps={'1': {'title': 'Catalog', 'state': 'running'}})
        self.session(step='1')
        new = self.restart()
        text = self.hook()
        self.assertIn(f'The run session {new} of Story 1 goes on for session {OLD} (last write '
                      f'{STAMP}).', text)
        self.assertNotIn('flow recover', text)

    def test_it_is_quiet_for_a_flow_that_needs_no_resume(self):
        watcher = self.state / 'flows' / FLOW / 'watcher.json'
        self.simple_flow()
        for name, lease, change in (
                ('watched', {'pid': os.getpid()}, {}),
                ('between two watches', {'pid': None, 'ended': common.now()}, {}),
                ('stopped', {}, {'state': 'stopped'}),
                ('published', {}, {'publish': {'pr': 'x'}})):
            with self.subTest(name):
                self.session()
                common.write_json(watcher, lease)
                self.simple_flow(**change)
                self.assertEqual(self.hook(), '')
        common.write_json(watcher, {})
        self.simple_flow()
        self.assertIn(self.recover(), self.hook())
        common.write_json(self.folder(OLD) / 'reported.json', {'t': 1})
        self.assertEqual(self.hook(), '')


class DoneWhen(LostCase):
    """The criteria of Story 8 in one test, from the loss to the new session."""

    def test_a_lost_session_goes_on_after_the_reset_and_no_model_runs(self):
        self.story()
        self.child_here()
        with mock.patch.object(time, 'time', return_value=T), self.no_model():
            self.session(step='1', limit=True)
            lost = self.watch_status()[OLD]
            self.assertEqual((lost['status'], lost['last_write'], lost['limit']['resets_in_s']),
                             ('lost', STAMP, 1800))
            for t in (T, T + 1800 + watchdog.LIMIT_MARGIN_S - 1):
                self.assert_check(watchdog.WAIT, 'has not reset', t=t)
            self.child.assert_not_called()
            self.assert_check(watchdog.RESTARTED, t=T + 1800 + watchdog.LIMIT_MARGIN_S)
            found = self.watch_status()
        [new] = found
        self.assertEqual(self.child.call_count, 1)
        self.assertEqual((self.meta(new)['flow'], self.meta(new)['step']), (FLOW, '1'))
        self.assertEqual(flows.load_flow(FLOW)['steps']['1']['session'], new)
        self.assertEqual(found[new]['resumed_from'], {'session': OLD, 'last_write': STAMP})


if __name__ == '__main__':
    unittest.main()
