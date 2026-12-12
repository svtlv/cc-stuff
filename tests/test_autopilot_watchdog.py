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
import subprocess
import sys
import threading
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)
from autopilot_driver import (  # noqa: E402
    account, acctswitch, chataccount, cli, common, conductlaunch, conductrec, conductwatch, control,
    events, flows, guard, hostenv, journal, sessions, wake, watchdog, watchdogjob)
import test_autopilot_guard as guards  # noqa: E402  (a module import: its tests do not run twice)
import test_autopilot_restore as restores  # noqa: E402
from test_autopilot_guard import FLOW, GONE, LOST, NEW, OLD, T  # noqa: E402

LIVE = {'status': 'running', 'pid': os.getpid(), 'pid_token': common.own_token()}
DONE = (0, json.dumps({'session': NEW}))
BUSY = (guard.BUSY, json.dumps({'busy': 'flow.lock is still locked'}))
CRASH = (1, 'Traceback (most recent call last):\nOSError: no space left')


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

    def assert_check(self, action, reason=None, sid=OLD, work=True, t=T):
        found = self.check(t)[sid]
        self.assertEqual((found.action, found.work), (action, work), found)
        if reason:
            self.assertIn(reason, found.reason)

    def record(self, sid=OLD):
        return guard.read(self.folder(sid))

    def state_of(self, sid=OLD):
        return common.read_json(self.folder(sid) / 'state.json')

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

    @contextlib.contextmanager
    def no_model(self):
        """Only Git and the process list of the system may start in this block."""
        started, real = [], subprocess.Popen.__init__

        def start(proc, *args, **kw):
            started.append(kw.get('args') or args[0])
            return real(proc, *args, **kw)
        with mock.patch.object(subprocess.Popen, '__init__', start):
            yield
        names = {Path(argv[0]).stem for argv in started}
        self.assertIn('git', names)
        self.assertLessEqual(names, {'git', 'ps', 'tasklist'})


    def switch(self, old, new, **fields):
        """The stored account switch of a chat that left the Claude profile old for new."""
        left, to = (account.current({'CLAUDE_CONFIG_DIR': str(self.dir / name)})
                    for name in (old, new))
        return {'id': 'switch-1', 'switched_at': T - 60, 'to': to, 'sessions': {}, 'from': [
            {'part': 'claude', 'value': account.part_of(left, 'claude'), 'since': None,
             'until': T - 60}], **fields}


class Restart(CheckCase):

    def test_a_lost_session_goes_on_in_the_same_flow_and_story(self):
        self.story()
        self.session(step='1', design='docs/designs/x.md')
        self.child_here()
        self.assert_check(watchdog.RESTARTED)
        [new] = self.sessions()
        old, meta = self.meta(), self.meta(new)
        for key in ('flow', 'step', 'design', 'kind', 'target', 'repo'):
            self.assertEqual(meta[key], old[key], key)
        self.assertEqual((meta['restore_from'], meta['restart_by']), (OLD, 'watchdog'))
        self.assertEqual(flows.load_flow(FLOW)['steps']['1']['session'], new)
        self.assertEqual(self.state_of()['last_error'], f'resumed as {new}')
        self.assertEqual(self.record(new)['restarts'], 1)
        self.assert_check(watchdog.SKIP, 'it is live', sid=new)  # the next check does nothing
        self.assertEqual(self.child.call_count, 1)

    def test_a_session_of_each_host_goes_on_the_same_way(self):
        for name, owner in (('claude-code', 'chat-1'), ('codex', 'chat-1'), ('unknown', None)):
            with self.subTest(host=name), guards.host_chat(name):
                sid, flow = f'20270115-01-run-{name}', f'flow-{name}'
                self.session(sid, flow=flow, owner=owner, target=f'docs/plans/{name}.md')
                self.child_here()
                self.assert_check(watchdog.RESTARTED, sid=sid)
                [new] = [s for s in self.sessions() if self.meta(s).get('restore_from') == sid]
                self.assertEqual((self.meta(new)['flow'], self.meta(new)['restart_by']),
                                 (flow, 'watchdog'))
                self.assertEqual(hostenv.host_vars_in(self.child.call_args[0][1]), [])

    def test_a_check_guards_a_live_session_only(self):
        self.session(st=LIVE, record=False)
        self.session(NEW, record=False)
        found = self.check()
        self.assertEqual((found[OLD].work, found[NEW].work), (True, False))
        self.assertEqual(self.record()['branches'], ['work'])
        self.assertIsNone(self.record(NEW))
        self.child.assert_not_called()

    def test_a_live_session_is_work_also_when_its_record_fails(self):
        self.session(st=LIVE, repo=None)
        self.assert_check(watchdog.ERROR, 'it is live, but its guard record failed')

    def test_a_damaged_session_does_not_stop_the_others(self):
        self.session('20270101-01-run-z', target=7)
        self.session(step=None, flow=FLOW)
        found = self.check()
        self.assertEqual(found['20270101-01-run-z'].action, watchdog.ERROR)
        self.assertEqual(found[OLD].action, watchdog.RESTARTED)

    def test_the_restart_holds_the_move_lock(self):
        sdir, held = self.session(), []
        self.child.side_effect = lambda *args: held.extend(common.held_locks()) or DONE
        self.check()
        self.assertEqual(held, [sdir / guard.MOVE_LOCK])
        self.assertFalse((sdir / guard.MOVE_LOCK).exists())

    def test_no_model_runs(self):
        self.story()
        self.session(step='1', st=dict(LOST, limit={'tool': 'claude', 'resets_at': T - 900}))
        self.session(NEW, st=LIVE, flow='flow-2')
        self.child_here()
        with self.no_model():
            self.assert_check(watchdog.RESTARTED)

    def test_a_session_that_goes_before_its_restart(self):
        self.session()
        with mock.patch.object(watchdog, 'load_sessions',
                               side_effect=[watchdog.load_sessions(), {}]):
            self.assert_check(watchdog.SKIP, 'it is gone', work=False)
        self.child.assert_not_called()

    def test_a_resume_that_a_kill_stopped_is_finished(self):
        self.story()
        self.session(step='1', record={'restarts': watchdog.MAX_RESTARTS},
                     st=dict(LOST, limit={'resets_at': T + 900}))
        with mock.patch.object(control, 'record_session', side_effect=common.LockTimeout('busy')):
            code, out = self.resume_here(OLD)
        self.assertEqual((code, json.loads(out)['step_error'][:4]), (guard.BUSY, 'busy'))
        self.child_here()
        # no runner starts: the limit and the budget are not in the way
        self.assert_check(watchdog.RESTARTED)
        [new] = self.sessions()
        self.assertEqual(flows.load_flow(FLOW)['steps']['1']['session'], new)
        self.assertFalse((self.folder(OLD) / 'ops' / 'resume.json').exists())
        self.assertEqual(self.record()['restarts'], watchdog.MAX_RESTARTS)
        self.assert_check(watchdog.SKIP, 'it is stopped', work=False)

    def test_a_resume_that_a_kill_stopped_before_its_supervisor_registered(self):
        """AP resume of a failed session: the new session has its session.json and no pid, and
        the old session keeps `failed`. The check restarts the old one to finish the resume."""
        self.story()
        sdir = self.session(step='1', st={'status': 'failed'})
        new = '20270115-02-run-half'
        self.new_session(new, {'status': 'starting'}, step='1', restore_from=OLD)
        common.write_json(sdir / 'ops' / 'resume.json', {
            'kind': 'resume', 'params': {'session': OLD}, 'steps': list(control.RESUME_STEPS),
            'done': {}, 'data': {'session': new}})
        self.assert_check(watchdog.RESTARTED)
        self.assertEqual(self.child.call_args[0][0], OLD)

    def test_a_failed_session_with_no_half_started_resume_stays_alone(self):
        self.story()
        sdir = self.session(step='1', st={'status': 'failed'})
        common.write_json(sdir / 'ops' / 'resume.json', {  # reserved: no session.json yet
            'kind': 'resume', 'params': {'session': OLD}, 'steps': list(control.RESUME_STEPS),
            'done': {}, 'data': {'session': '20270115-02-run-none'}})
        self.assert_check(watchdog.SKIP, 'it is failed', work=False)
        self.child.assert_not_called()


REAL_START = conductlaunch.start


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

    def test_a_lost_conductor_starts_again_at_once(self):
        self.assert_found(watchdog.RESTARTED, 'its conductor started again (popen)', True)
        self.assertEqual(self.starts, [(FLOW, 'watchdog')])
        self.assertEqual(conductrec.read(FLOW)['restarts'], 1)

    def test_the_real_launch_is_detached_and_no_timed_child(self):
        launched = []

        def launch_job(argv, cwd, log, sdir, env, force=None):
            launched.append(argv)
            return mock.Mock(method='popen', proc=mock.Mock(pid=GONE), attempts=[])
        with mock.patch.object(conductlaunch, 'start', REAL_START), \
                mock.patch.object(conductlaunch.jobs, 'launch_job', launch_job), \
                mock.patch.object(common, 'run_quiet', side_effect=refuse_child):
            self.assert_found(watchdog.RESTARTED, 'its conductor started again (popen)', True)
        [argv] = launched
        self.assertEqual(argv[2:], ['flow', 'conduct', '--flow', FLOW, '--by', 'watchdog'])

    def test_a_damaged_flow_file_does_not_stop_the_scan_for_the_launch_intent(self):
        """A flow.json with a list or a number has no intent: the other flows are still found."""
        (common.flow_dir(FLOW) / conductrec.RECORD).unlink()
        for text in ('[1, 2]', '5', 'null', '"x"', '[]'):
            bad = common.flow_dir('flow-20261212-000000-bad0', create=True)
            (bad / 'flow.json').write_text(text, encoding='utf-8')
            self.assertEqual(conductwatch.record_flows(), [], text)
        self.flow(repo=str(self.repo), stage='design', conduct=True)
        self.assertEqual(conductwatch.record_flows(), [FLOW])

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

    def test_a_done_stopping_or_finished_flow_starts_nothing(self):
        for info in ({'state': 'done'}, {'state': 'stopping'}, {'state': 'stopped'},
                     {'epic': {'pr': 'https://example.invalid/pr/1'},
                      'steps': {'1': {'state': 'done', 'depends_on': []}}}):
            with self.subTest(info=info):
                self.flow(repo=str(self.repo), **info)
                self.assert_found(watchdog.SKIP, 'its conductor has no work', False)
        self.assertEqual(self.starts, [])

    def test_a_lost_conductor_of_a_simple_flow_starts_again(self):
        """Story 15: also when the flow is published and a kill came before its close."""
        for n, info in enumerate(({}, {'publish': {'pr': 'https://example.invalid/pr/1'}}), 1):
            with self.subTest(info=info):
                self.flow(repo=str(self.repo), kind='simple', **info)
                self.conductor(stage='plan', step=f'pass-{n}')
                self.assertTrue(conductwatch.has_work())
                self.assert_found(watchdog.RESTARTED, 'its conductor started again (popen)', True)
                self.assertEqual(self.starts, [(FLOW, 'watchdog')] * n)
        self.flow(repo=str(self.repo), kind='simple', state='done', **info)
        self.assert_found(watchdog.SKIP, 'its conductor has no work', False)
        self.assertFalse(conductwatch.has_work())

    def test_a_done_or_stopped_record_starts_nothing(self):
        for state in conductrec.FINAL:
            with self.subTest(state=state):
                self.conductor(state=state)
                self.assert_found(watchdog.SKIP, 'its conductor has no work', False)
        self.assertEqual(self.starts, [])

    def test_a_live_conductor_is_work_and_gets_no_start(self):
        self.conductor(pid=os.getpid(), token=common.own_token())
        self.assert_found(watchdog.SKIP, 'its conductor is live', True)
        self.conductor()  # a new process holds the lock, but wrote no pid yet
        with common.file_lock(common.flow_dir(FLOW) / conductrec.PROCESS_LOCK):
            self.assert_found(watchdog.SKIP, 'its conductor is live', True)
        self.assertEqual(self.starts, [])

    def test_the_key_off_starts_nothing(self):
        self.key(False)
        self.assert_found(watchdog.SKIP, 'its conductor has no work', False)
        self.assertEqual(self.starts, [])

    def test_the_key_of_the_flow_repository_counts(self):
        self.key(False)
        repo = common.make_dirs(self.dir / 'flow-repo' / '.autopilot').parent
        self.key(True, repo / '.autopilot' / 'config')
        self.flow(repo=str(repo))
        self.assert_found(watchdog.RESTARTED, 'its conductor started again (popen)', True)

    def test_three_starts_with_no_progress_end_the_restarts(self):
        for _ in range(conductrec.MAX_RESTARTS):
            self.assertEqual(self.found().action, watchdog.RESTARTED)
        found = self.found()
        self.assertEqual((found.action, found.work), (watchdog.REFUSED, False))
        self.assertIn('3 times with no progress', found.reason)
        self.assertIn(f'flow conduct --flow {FLOW}', found.reason)
        [line] = [e for e in common.read_jsonl(common.flow_dir(FLOW) / 'decisions.jsonl')
                  if e.get('kind') == 'recovery']
        self.assertEqual(line['text'], conductwatch.GIVE_UP)
        self.assert_found(watchdog.SKIP, 'its conductor has no work', False)
        self.assertEqual(len(self.starts), conductrec.MAX_RESTARTS)

    def test_a_failed_start_is_tried_again(self):
        self.start_error = OSError('no systemd-run')
        found = self.found()
        self.assertEqual((found.action, found.work), (watchdog.RETRY, True))
        self.assertIn('OSError: no systemd-run', found.reason)

    def test_the_watchdog_stays_alive_while_a_conductor_has_work(self):
        self.assertTrue(watchdog.new_work(T, set()))
        self.conductor(pid=os.getpid(), token=common.own_token())  # live: still work
        self.assertTrue(watchdog.new_work(T, set()))
        self.assertFalse(watchdog.new_work(T, {self.KEY}))  # its last check failed: no news
        self.conductor(state='done')
        self.assertFalse(watchdog.new_work(T, set()))
        self.assertEqual(self.starts, [])  # new_work changes nothing

    def test_each_restart_is_logged_once(self):
        logged = {}
        for _ in range(2):
            watchdog.log_changes({self.KEY: self.found()}, logged)
            self.conductor(step=f'step-{len(self.starts)}')  # progress: no refusal
        self.conductor(pid=os.getpid(), token=common.own_token())
        watchdog.log_changes({self.KEY: self.found()}, logged)  # live: a skip is not logged
        lines = [e for e in common.read_jsonl(self.state / 'watchdog' / 'watchdog.log')
                 if e.get('session') == self.KEY]
        self.assertEqual([e['action'] for e in lines], [watchdog.RESTARTED])

    def test_the_pass_makes_no_commit_and_no_fetch(self):
        """The real start path (conductlaunch.start) up to the launch of the job runs no Git."""
        started, launched = [], []
        real = subprocess.Popen.__init__

        def start(proc, *args, **kw):
            started.append(kw.get('args') or args[0])
            return real(proc, *args, **kw)

        def launch_job(argv, cwd, log, sdir, env, force=None):
            launched.append(argv)
            return mock.Mock(method='popen', proc=mock.Mock(pid=GONE), attempts=[])
        with mock.patch.object(subprocess.Popen, '__init__', start), \
                mock.patch.object(conductlaunch, 'start', REAL_START), \
                mock.patch.object(conductlaunch.jobs, 'launch_job', launch_job):
            self.assert_found(watchdog.RESTARTED, 'its conductor started again (popen)', True)
        self.assertEqual(len(launched), 1)
        self.assertEqual([a for a in started if Path(str(a[0])).stem == 'git'], [])

    def test_the_give_up_wake_line_has_fixed_text_and_names_no_recover(self):
        lines = []
        with mock.patch.object(conductwatch, 'wake_mode', return_value='type'), \
                mock.patch.object(conductwatch, 'deliver',
                                  lambda info, line, short: lines.append(line)):
            for _ in range(conductrec.MAX_RESTARTS + 1):
                self.found()
        self.assertEqual(lines, [f'autopilot: reattach to flow {FLOW} (its conductor stopped): '
                                 f'run flow next --flow {FLOW}, then post the missed updates'])

    def test_a_damaged_record_never_stops_the_other_flows(self):
        other = 'flow-20261210-000000-beef'

        def check_flow(flow):
            if flow == FLOW:
                raise ValueError('bad record')
            return (watchdog.SKIP, 'its conductor is live', True)
        with mock.patch.object(conductwatch, 'record_flows', return_value=[FLOW, other]), \
                mock.patch.object(conductwatch, 'check_flow', check_flow):
            out = conductwatch.watch_pass()
        self.assertEqual(out, {self.KEY: (conductwatch.ERROR, 'ValueError: bad record', False),
                               f'conductor {other}': (watchdog.SKIP, 'its conductor is live',
                                                      True)})


def refuse_child(*args, **kwargs):
    raise AssertionError('the conductor pass starts no timed child')


class ChildEnvironment(CheckCase):
    """The account and the environment of the resume child."""

    def env(self, **meta):
        self.session(**meta)
        self.check()
        return self.child.call_args[0][1]

    def account(self, name):
        return account.current({'CLAUDE_CONFIG_DIR': str(self.dir / name)})

    def test_the_account_of_the_session(self):
        os.environ.update(CLAUDECODE='1', CODEX_HOME=str(self.dir / 'codex'))
        self.flow(chat_account=self.account('chat'))
        env = self.env(account=self.account('run'))
        self.assertEqual(env['CLAUDE_CONFIG_DIR'], str(self.dir / 'run'))
        self.assertNotIn('CODEX_HOME', env)  # the account of the session has the default
        self.assertNotIn('CLAUDECODE', env)
        self.assertEqual(env['AUTOPILOT_STATE_DIR'], str(self.state))

    def test_the_account_of_the_chat_that_it_followed(self):
        self.flow(chat_account=self.account('chat'))
        env = self.env(account=self.account('run'), record={'follows_chat': True})
        self.assertEqual(env['CLAUDE_CONFIG_DIR'], str(self.dir / 'chat'))

    def test_a_flow_with_no_chat_account(self):
        env = self.env(account=self.account('run'), record={'follows_chat': True})
        self.assertEqual(env['CLAUDE_CONFIG_DIR'], str(self.dir / 'run'))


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

    def test_one_pass_for_all_live_sessions_of_a_flow(self):
        self.flow(account_switch=self.switch('A', 'B'))
        self.live()
        self.live(NEW, target='docs/plans/other.md')
        self.assert_check(watchdog.SKIP, 'it is live')
        (session, env), = [call[0] for call in self.pass_.call_args_list]
        self.assertEqual(session, OLD)
        self.assertEqual(env['AUTOPILOT_STATE_DIR'], str(self.state))

    def test_a_session_with_no_flow(self):
        sdir = self.live()
        common.write_json(sdir / 'chat-account.json', {'account_switch': self.switch('A', 'B')})
        self.check()
        self.assertEqual(self.pass_.call_count, 1)

    def test_the_check_sees_what_the_pass_changed(self):
        self.flow(account_switch=self.switch('A', 'B'))
        self.live()

        def moved(session, env):
            common.write_json(self.folder(OLD) / 'state.json', dict(LOST, status='stopped'))
            self.new_session(NEW, LIVE, restore_from=OLD)
            return 0, '{}'
        self.pass_.side_effect = moved
        self.assert_check(watchdog.SKIP, 'it is live', sid=NEW)
        self.child.assert_not_called()

    def test_no_pass(self):
        switch = self.switch('A', 'B')
        for name, info, meta in (
                ('no switch', {}, {}),
                ('settled', {'account_switch': dict(switch, settled=T)}, {}),
                ('the flow stops', {'account_switch': switch, 'state': 'stopping'}, {}),
                ('the flow is done', {'account_switch': switch, 'state': 'done'}, {}),
                ('no login', {'account_switch': switch}, {'login_vars': ['ANTHROPIC_API_KEY']})):
            with self.subTest(name), mock.patch.dict(os.environ):
                os.environ.pop('ANTHROPIC_API_KEY', None)
                self.flow(**info)
                self.live(**meta)
                self.assert_check(watchdog.SKIP, 'it is live')
                self.pass_.assert_not_called()

    def test_a_lost_session_needs_no_pass(self):
        self.flow(account_switch=self.switch('A', 'B'))
        self.session()
        self.assert_check(watchdog.RESTARTED)
        self.pass_.assert_not_called()

    def test_an_error_of_a_pass_stops_no_check(self):
        self.flow(account_switch=self.switch('A', 'B'))
        self.live()
        for result in ([(1, 'Traceback')], OSError('no python')):
            self.pass_.side_effect = result
            self.assert_check(watchdog.SKIP, 'it is live')

    def test_the_restart_after_a_killed_switch_takes_its_account(self):
        """The switch stopped the supervisor, and its process was killed before the resume."""
        switch = self.switch('A', 'B')
        self.flow(account_switch=switch)
        sdir = self.session(account=account.current({'CLAUDE_CONFIG_DIR': str(self.dir / 'A')}))
        common.write_json(sdir / 'switch.json', {
            'switch': switch['id'], 'parts': ['claude'], 'target': switch['to']})
        self.child_here()
        with guards.host_chat('unknown'):
            self.assert_check(watchdog.RESTARTED)
        [new] = self.sessions()
        self.assertEqual(self.meta(new)['account'], switch['to'])
        self.assertIn('claude', self.meta(new)['follows_chat'])

    def test_the_command_of_the_pass(self):
        self.flow()
        self.session()
        out = io.StringIO()
        with mock.patch.object(acctswitch, 'switch', return_value=None) as run, \
                contextlib.redirect_stdout(out):
            cli.main(['watchdog', 'move', OLD])
        run.assert_called_once_with(FLOW)
        self.assertEqual(json.loads(out.getvalue()), {'switch': None})

    def test_the_switch_and_the_watchdog_use_one_lock(self):
        self.assertEqual(guard.MOVE_LOCK, chataccount.MOVE_LOCK)


class RealChild(unittest.TestCase):
    """resume_child with a real process: a script in the place of autopilot.py."""

    def test_the_child_and_its_timeout(self):
        state = {'AUTOPILOT_STATE_DIR': str(guards.temp_folder(self))}
        with mock.patch.dict(os.environ, state), \
                mock.patch.object(common, 'run_quiet', return_value=DONE) as run:
            self.assertEqual(watchdog.resume_child(OLD, {'A': 'b'}), DONE)
        self.assertEqual(run.call_args[0][0], [sys.executable, str(common.SCRIPT), 'resume', OLD,
                                               '--by', 'watchdog'])
        self.assertEqual((run.call_args[1]['timeout'], run.call_args[1]['env']),
                         (20 * 60, {'A': 'b'}))
        self.assertGreater(watchdog.CHILD_TIMEOUT_S, common.LOCK_WAIT_S)

    def child(self, script, timeout=60):
        folder = guards.temp_folder(self)
        (folder / 'ap.py').write_text(script, encoding='utf-8')
        with mock.patch.dict(os.environ, {'AUTOPILOT_STATE_DIR': str(folder)}), \
                mock.patch.object(common, 'SCRIPT', folder / 'ap.py'), \
                mock.patch.object(watchdog, 'CHILD_TIMEOUT_S', timeout):
            return watchdog.resume_child(OLD, dict(os.environ))

    def test_the_error_text_of_a_crash(self):
        code, out = self.child('raise OSError("no space left")\n')
        self.assertEqual((code, out.splitlines()[-1]), (1, 'OSError: no space left'))

    def test_a_result_and_an_exit_code(self):
        code, out = self.child('import json, sys\nprint(json.dumps({"busy": sys.argv[1:]}))\n'
                               'sys.exit(75)\n')
        self.assertEqual((code, json.loads(out)),
                         (guard.BUSY, {'busy': ['resume', OLD, '--by', 'watchdog']}))

    def test_a_timeout_ends_the_child(self):
        code, out = self.child('import time\ntime.sleep(60)\n', timeout=0.2)
        self.assertIsNone(code)
        self.assertEqual(watchdog.last_json(out), {})


class LimitWait(CheckCase):

    def limited(self, **limit):
        return self.session(st=dict(LOST, limit={'tool': 'claude', **limit}))

    def test_a_session_waits_for_the_reset_and_two_minutes(self):
        self.limited(resets_at=T + 600)
        for t in (T, T + 600, T + 600 + 119):
            self.assert_check(watchdog.WAIT, 'has not reset', t=t)
        self.child.assert_not_called()
        self.assertEqual(self.record()['restarts'], 0)
        self.assert_check(watchdog.RESTARTED, t=T + 600 + 120)

    def test_with_no_known_reset_it_starts_at_once(self):
        for limit in ({}, {'resets_at': None}):
            with self.subTest(limit=limit):
                self.limited(**limit)
                self.assert_check(watchdog.RESTARTED)

    def test_the_limit_of_an_account_that_the_chat_left(self):
        left = account.current({'CLAUDE_CONFIG_DIR': str(self.dir / 'A')})
        self.flow(account_switch=self.switch('A', 'B'))
        for tool, action in (('claude', watchdog.RESTARTED), ('codex', watchdog.WAIT),
                             (None, watchdog.RESTARTED)):
            with self.subTest(tool=tool):
                self.limited(tool=tool, resets_at=T + 600)
                common.write_json(self.folder(OLD) / 'session.json', dict(self.meta(), account=left))
                self.assert_check(action)

    def test_a_limit_that_is_over(self):
        self.session(st=dict(LOST, limit=None))
        self.assert_check(watchdog.RESTARTED)


class Budget(CheckCase):

    def lose(self):
        """One check; the new session is lost too."""
        self.child_here(st=LOST)
        found = self.check()
        return [sid for sid, d in found.items() if d.action == watchdog.RESTARTED], found

    def test_three_restarts_with_no_progress_then_failed(self):
        self.session()
        last = OLD
        for n in range(1, watchdog.MAX_RESTARTS + 1):
            self.assertEqual(self.lose()[0], [last])
            last = guard.newest(OLD)
            self.assertEqual(self.record(last)['restarts'], n)
        with mock.patch.object(watchdog, 'tell') as tell:
            _, found = self.lose()
            self.assertEqual((found[last].action, found[last].work), (watchdog.SPENT, False))
            self.assertEqual(self.child.call_count, watchdog.MAX_RESTARTS)
            self.assert_check(watchdog.SKIP, 'it is failed', sid=last, work=False)
        tell.assert_called_once()
        st = self.state_of(last)
        self.assertEqual((st['status'], st['ended']), ('failed', T))
        self.assertIn('restarted this work 3 times with no progress', st['last_error'])
        self.assertIn(f'AP resume {last}', st['last_error'])

    def test_progress_starts_the_count_again(self):
        self.session(st=dict(LOST, tasks={'done': 4}),
                     record={'restarts': watchdog.MAX_RESTARTS, 'mark': {'done': 3}})
        self.check()
        self.assertEqual((self.record()['restarts'], self.record()['mark']['done']), (1, 4))

    def test_a_worker_restart_keeps_the_count(self):
        self.session()
        self.lose()
        first = guard.newest(OLD)
        self.resume_here(first, LOST, by=None)
        second = guard.newest(OLD)
        self.assertNotEqual(first, second)
        self.assertEqual(self.record(second)['restarts'], 1)
        self.lose()
        self.assertEqual(self.record(guard.newest(OLD))['restarts'], 2)

    def test_a_second_try_does_not_count_again(self):
        self.session()
        self.child.return_value = BUSY
        for _ in range(5):
            self.assert_check(watchdog.RETRY)
        self.assertEqual(self.record()['restarts'], 1)
        self.child.return_value = DONE
        self.assert_check(watchdog.RESTARTED)

    def test_the_count_is_written_before_the_child_starts(self):
        self.session()
        self.child.side_effect = guards.Killed
        with self.assertRaises(guards.Killed):
            self.check()
        self.assertEqual(self.record()['restarts'], 1)

    def test_the_failed_event_comes_after_the_last_one(self):
        sdir = self.session(st=dict(LOST, seq=7), record={'restarts': watchdog.MAX_RESTARTS,
                                                          'mark': {'done': 1}})
        with mock.patch.object(guard, 'measure', return_value={}):
            common.append_jsonl(sdir / 'events.jsonl', {'seq': 8, 'kind': 'section'})
            self.assert_check(watchdog.SPENT, work=False)
        event = common.read_jsonl(sdir / 'events.jsonl')[-1]
        self.assertEqual((event['seq'], event['kind']), (9, 'failed'))
        self.assertIn('✗ Run failed (watchdog): the watchdog restarted this work 3 times',
                      events.event_line(event))


class Progress(CheckCase):
    """The progress mark: guard.measure and guard.advance."""

    def mark(self, mark, **st):
        """(mark, progress) of the session OLD with this state."""
        sdir = self.folder(OLD)
        common.write_json(sdir / 'state.json', st)
        return guard.advance(mark, guard.measure(sdir, self.meta(), st))

    def assert_progress(self, mark, *states):
        """Each state is progress the first time and no progress the second time."""
        for st in states:
            with self.subTest(**st):
                mark, progress = self.mark(mark, **st)
                self.assertTrue(progress)
                self.assertEqual(self.mark(mark, **st), (mark, False))
        return mark

    @staticmethod
    def steps(*phases):
        return [{'phase': phase, 'section': 'x'} for phase in phases]

    def test_a_run_task_and_a_run_phase(self):
        self.session()
        mark, _ = self.mark({}, tasks=None)
        mark = self.assert_progress(
            mark, {'tasks': {'done': 1}}, {'tasks': {'done': 5}},
            {'steps': self.steps('implementing tasks', 'code review')},
            {'steps': self.steps('code review', 'external review')})
        self.assertEqual((mark['done'], mark['phases']),
                         (5, ['implementing tasks', 'code review']))

    def test_a_phase_that_goes_on_or_comes_again_is_no_progress(self):
        self.session()
        mark, _ = self.mark({}, steps=self.steps('implementing tasks', 'code review'))
        for phases in (('implementing tasks',) * 3, ('implementing tasks', 'code review') * 1,
                       ('code review',), ()):
            with self.subTest(phases=phases):
                self.assertFalse(self.mark(mark, steps=self.steps(*phases))[1])
        self.assertFalse(self.mark(mark, tasks={'done': 0}, errors=['x'], seq=99)[1])

    def test_a_run_commit(self):
        repo = self.own_repo()
        self.session()
        mark, _ = self.mark({})
        self.assertEqual(self.mark(mark), (mark, False))
        guards.git(repo, 'commit', '-q', '--allow-empty', '-m', 'task 1')
        mark, progress = self.mark(mark)
        self.assertTrue(progress)
        guards.git(repo, 'reset', '-q', '--hard', 'HEAD~1')
        self.assertEqual(self.mark(mark), (mark, False))  # an earlier commit

    def test_a_folder_that_git_cannot_read_has_no_commit(self):
        self.session(repo=str(common.make_dirs(self.dir / 'plain')))
        self.assertEqual(self.mark({})[0]['commits'], [])

    def test_a_plan_session(self):
        self.session(kind='plan', target='Add a catalog')
        mark, _ = self.mark({})
        self.assert_progress(mark, {'plan_file': 'docs/plans/a.md'}, {'review_rounds': 1},
                             {'review_revised': 1}, {'review_rounds': 2},
                             {'steps': self.steps('planning', 'plan review')})
        mark, _ = self.mark(mark, plan_file='docs/plans/a.md')
        self.assertFalse(self.mark(mark, plan_file='docs/plans/b.md')[1])  # not the first one
        self.assertFalse(self.mark(mark, tasks={'done': 9})[1])

    def test_an_answered_question_of_a_plan_session(self):
        sdir = self.session(kind='plan', target='Add a catalog')
        mark, _ = self.mark({})

        def log(kind, question=None):
            common.log_decision(sdir, kind=kind, question=question)
            return self.mark(mark)
        for kind, question, expected in (
                ('sending', 'Pick a store', False), ('note', None, False),
                ('answer', None, False), ('answer', 'Pick a store', True),
                ('answer', 'Pick a store', False), ('answer', 'Accept the draft?', True)):
            with self.subTest(kind=kind, question=question):
                mark, progress = log(kind, question)
                self.assertEqual(progress, expected)
        (sdir / 'decisions.jsonl').unlink()  # a new session asks the same question again
        self.assertEqual(log('answer', 'Pick a store'), (mark, False))


class ChildResults(CheckCase):
    """Each row of the child result table."""

    def test_success(self):
        self.session()
        self.assert_check(watchdog.RESTARTED, f'it goes on as {NEW}')
        self.assertEqual(self.log(), [])

    def test_a_busy_lock_tries_again_with_no_end(self):
        self.session()
        open_step = json.dumps({'session': NEW, 'step_error': 'queue is busy'})
        for result, reason in ((BUSY, 'flow.lock is still locked'), ((guard.BUSY, ''), None),
                               ((guard.BUSY, open_step), 'queue is busy')) * 2:
            self.child.return_value = result
            self.assert_check(watchdog.RETRY, reason)
        self.assertNotIn('crashes', self.record())
        self.assertEqual(self.log(), [])

    def test_a_refusal_is_logged_once_and_not_tried_again(self):
        self.session()
        self.child.return_value = (1, json.dumps({'error': 'exact resume lost: Task 1\nCommit'}))
        with mock.patch.object(watchdog, 'tell', wraps=watchdog.tell) as tell:
            self.assert_check(watchdog.REFUSED, 'exact resume lost: Task 1', work=False)
            for _ in range(2):
                self.assert_check(watchdog.SKIP, 'its restart was refused', work=False)
        tell.assert_called_once()
        self.child.assert_called_once()
        [line] = self.log()
        self.assertEqual((line['kind'], line['by'], line['reason']),
                         ('recovery', 'autopilot', 'exact resume lost: Task 1'))

    def test_three_crashes_or_timeouts_are_a_refusal(self):
        timeout = (None, "Command '...' timed out after 1200 seconds")
        for name, result in (('crash', CRASH), ('timeout', timeout), ('no JSON', (0, 'x\n[1]'))):
            with self.subTest(result=name):
                self.session()
                self.child.reset_mock()
                self.child.return_value = result
                for _ in range(watchdog.MAX_CRASHES - 1):
                    self.assert_check(watchdog.RETRY, result[1].splitlines()[-1])
                self.assert_check(watchdog.REFUSED, 'gave no result', work=False)
                self.assert_check(watchdog.SKIP, 'was refused', work=False)
                self.assertEqual(self.child.call_count, watchdog.MAX_CRASHES)
                self.assertEqual(self.record()['restarts'], 1)
        self.assertEqual(len(self.log()), 3)

    def test_a_missing_account_variable_starts_no_child(self):
        self.session(launch={'kept_account_vars': ['CLAUDE_CODE_USE_BEDROCK']})
        os.environ.pop('CLAUDE_CODE_USE_BEDROCK', None)
        self.assert_check(watchdog.REFUSED, 'CLAUDE_CODE_USE_BEDROCK', work=False)
        self.child.assert_not_called()
        self.assertEqual((self.record()['restarts'], len(self.log())), (0, 1))

    def test_an_account_variable_that_is_there(self):
        self.session(launch={'kept_account_vars': ['CLAUDE_CODE_USE_BEDROCK']})
        os.environ['CLAUDE_CODE_USE_BEDROCK'] = '1'
        self.assert_check(watchdog.RESTARTED)

    def test_the_last_json_object_of_an_output(self):
        for out, expected in (('', {}), ('[1]\n7', {}), ('{"a": 1}\nnoise', {'a': 1}),
                              ('{"a": 1}\n{"b": 2}\n', {'b': 2})):
            self.assertEqual(watchdog.last_json(out), expected)


class Logins(CheckCase):

    def child_env(self):
        self.assert_check(watchdog.RESTARTED)
        return self.child.call_args[0][1]

    def test_a_missing_login_variable_starts_no_child(self):
        self.session(login_vars=['ANTHROPIC_API_KEY'])
        os.environ.pop('ANTHROPIC_API_KEY', None)
        self.assert_check(watchdog.REFUSED, 'ANTHROPIC_API_KEY', work=False)
        self.child.assert_not_called()

    def test_the_child_gets_no_login_that_the_session_did_not_have(self):
        os.environ.update(ANTHROPIC_API_KEY='k', ANTHROPIC_BASE_URL='u', CLAUDE_CODE_USE_VERTEX='1')
        self.session(login_vars=['ANTHROPIC_API_KEY'])
        env = self.child_env()
        self.assertEqual(env['ANTHROPIC_API_KEY'], 'k')
        self.assertNotIn('ANTHROPIC_BASE_URL', env)
        self.assertNotIn('CLAUDE_CODE_USE_VERTEX', env)

    def test_another_value_of_a_login_variable_starts_no_child(self):
        os.environ['ANTHROPIC_API_KEY'] = 'key of this chat'
        self.session(login_vars=['ANTHROPIC_API_KEY'],
                     login_marks=hostenv.login_marks({'ANTHROPIC_API_KEY': 'key of the run'}))
        self.assert_check(watchdog.REFUSED, 'another value', work=False)
        self.child.assert_not_called()

    def test_the_same_value_of_a_login_variable_restarts(self):
        os.environ['ANTHROPIC_API_KEY'] = 'k'
        marks = hostenv.login_marks({'ANTHROPIC_API_KEY': 'k'})
        self.assertNotIn('k', marks.values())
        self.session(login_vars=['ANTHROPIC_API_KEY'], login_marks=marks)
        self.assertEqual(self.child_env()['ANTHROPIC_API_KEY'], 'k')

    def test_a_session_with_no_record_of_its_logins_keeps_the_environment(self):
        os.environ['ANTHROPIC_BASE_URL'] = 'u'
        self.session()
        self.assertEqual(self.child_env()['ANTHROPIC_BASE_URL'], 'u')


class AfterAKill(CheckCase):

    def test_a_young_move_lock_of_a_dead_process_is_taken(self):
        sdir = self.session()
        common.write_json(sdir / guard.MOVE_LOCK, {'pid': guards.GONE, 'proc': 'its start',
                                                   'started': common.time.time()})
        self.assert_check(watchdog.RESTARTED)

    def test_a_young_run_lock_of_a_dead_process_is_taken(self):
        common.write_json(watchdog.run_lock(), {'pid': guards.GONE, 'proc': 'its start',
                                                'started': common.time.time()})
        self.assertEqual(watchdog.run(once=True), watchdog.ONCE)

    def test_the_user_gets_one_line_also_when_the_line_fails(self):
        self.session(record={'branches': ['work', 'gone']})
        with mock.patch.object(watchdog, 'tell', side_effect=OSError('no tab')) as tell:
            self.assert_check(watchdog.ERROR, 'no tab', work=False)
            self.assert_check(watchdog.USER, work=False)
        self.assertEqual(tell.call_count, 1)


class StopIdentity(CheckCase):

    def test_a_stop_ends_no_process_that_got_a_recorded_pid(self):
        sdir = self.session(st={'status': 'running', 'pid': os.getpid(), 'pid_token': 'another',
                                'child_pid': os.getpid(), 'child_token': 'another'})
        with mock.patch.object(common, 'kill_tree') as kill:
            self.assertEqual(control.stop_session(sdir)['status'], 'stopped')
        kill.assert_not_called()

    def test_a_stop_waits_for_the_resume_child_of_a_dead_watchdog(self):
        sdir = self.session()
        guards.lock_by(sdir / 'ops' / 'resume.lock', os.getpid(), common.own_token())
        with mock.patch.object(common, 'LOCK_WAIT_S', 0), \
                self.assertRaisesRegex(flows.FlowError, 'another command moves session'):
            control.stop_session(sdir)
        self.assertEqual(self.state_of()['status'], 'running')


class NeedsTheUser(CheckCase):

    def test_a_problem_is_logged_once(self):
        self.session(record={'branches': ['work', 'gone']})
        for _ in range(3):
            self.assert_check(watchdog.USER, 'its branch gone is gone', work=False)
        [line] = self.log()
        self.assertIn('gone is gone', line['reason'])
        self.child.assert_not_called()

    def test_a_problem_that_goes_away_gets_a_restart(self):
        self.session(record={'branch': 'other', 'branches': []})
        self.assert_check(watchdog.USER, work=False)
        guard.write(self.folder(OLD), dict(self.record(), branch='work'))
        self.assert_check(watchdog.RESTARTED)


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

    def test_it_is_typed_once_into_the_tab_of_the_flow(self):
        self.flow(tab=self.TAB)
        self.wake(tab={'kind': 'tmux', 'handle': '%9', 'bin': 'tmux'})
        [argv] = self.typed
        self.assertIn('%1', argv)
        [text] = [arg for arg in argv if arg.startswith('autopilot:')]
        self.assertEqual(text, f'autopilot: reattach to flow {FLOW} (a lost run needs you): run '
                               f'flow recover --flow {FLOW}, then flow next --flow {FLOW}')
        self.notify.assert_not_called()

    def test_a_session_with_no_flow_json_has_its_own_tab(self):
        self.wake(tab=self.TAB)
        [argv] = self.typed
        self.assertIn(f'autopilot: reattach to flow {FLOW} (a lost run needs you): run '
                      'watch-status', argv)

    def test_a_notification_when_nothing_can_be_typed(self):
        for name, tab, code in (('no tab', None, 0), ('a tab that is gone', self.TAB, 1),
                                ('a damaged tab', {'kind': 'other'}, 0), ('no tab', 'x', 0)):
            with self.subTest(name):
                self.typing = code
                self.notify.reset_mock()
                self.wake(tab=tab)
                self.notify.assert_called_once()
                title, text = self.notify.call_args[0]
                self.assertEqual(title, 'autopilot')
                self.assertNotIn('rm', text)

    def test_the_wake_can_be_off(self):
        os.environ['AUTOPILOT_WAKE'] = 'off'
        self.wake(tab=self.TAB)
        os.environ.pop('AUTOPILOT_WAKE')
        self.wake(tab=self.TAB, wake='off')
        self.assertEqual(self.typed, [])
        self.notify.assert_not_called()
        self.assertEqual(len(self.log()), 2)  # the log line stays

    def test_a_flow_id_that_is_not_plain_is_left_out(self):
        self.wake(flow='x; rm -rf /')
        self.assertEqual(self.notify.call_args[0][1],
                         'autopilot: reattach to flow  (a lost run needs you): run watch-status')

    def test_the_budget_and_a_user_problem_wake_once_too(self):
        for name, meta in (('budget', {'record': {'restarts': 3}}),
                           ('user', {'repo': str(self.dir / 'nowhere')})):
            with self.subTest(name), mock.patch.object(guard, 'measure', return_value={}):
                self.notify.reset_mock()
                self.wake(**meta)
                self.notify.assert_called_once()


class WorkerAndWatchdog(CheckCase):
    """A worker and the watchdog resume the same session: one new session."""

    def test_the_worker_came_first(self):
        self.session()
        self.resume_here(OLD, by=None)
        self.assert_check(watchdog.SKIP, 'it is stopped', work=False)
        self.child.assert_not_called()
        self.assertEqual(len(self.sessions()), 1)

    def test_the_worker_came_between_the_decision_and_the_child(self):
        self.session()

        def child(session, env):
            self.resume_here(OLD, by=None)
            return self.resume_here(OLD)
        self.child.side_effect = child
        self.assert_check(watchdog.RESTARTED)
        [new] = self.sessions()
        self.assertNotIn('restart_by', self.meta(new))  # the worker started it

    def test_the_worker_resumes_at_the_same_time(self):
        sdir = self.session()
        self.child_here()
        guards.lock_by(sdir / 'ops' / 'resume.lock', os.getpid(), common.own_token())
        with mock.patch.object(watchdog, 'busy_lock', return_value=None):
            self.assert_check(watchdog.RETRY, 'resume.lock is still locked')
        self.assertEqual(self.sessions(), [])

    def test_a_later_resume_by_a_worker_is_no_restart_of_the_watchdog(self):
        self.session()
        self.child_here(st=LOST)
        self.check()
        first = guard.newest(OLD)
        self.assertEqual(self.meta(first)['restart_by'], 'watchdog')
        self.resume_here(first, by=None)
        self.assertNotIn('restart_by', self.meta(guard.newest(first)))


class StopAndWatchdog(CheckCase):
    """A stop before or during a restart leaves no live session."""

    def setUp(self):
        super().setUp()
        self.stopped = []

    def stop(self, sid=OLD, **kw):
        """AP stop in this process. It only marks the session: LIVE has the pid of this process."""
        def stop_here(sdir, *args):
            self.stopped.append(sdir.name)
            common.write_json(sdir / 'state.json', dict(LOST, status='stopped',
                                                        last_error='stopped by user'))
            return {'ok': True, 'session': sdir.name, 'status': 'stopped'}
        with mock.patch.object(control, 'stop_here', stop_here):
            return control.stop_session(self.folder(sid), **kw)

    def assert_nothing_lives(self):
        for s in watchdog.load_sessions().values():
            self.assertFalse(common.session_active(s.st), s.id)
        calls = self.child.call_count
        self.assertFalse(any(d.work for d in self.check().values()))
        self.assertEqual(self.child.call_count, calls)

    def test_a_stop_before_the_decision(self):
        self.session()
        self.stop()
        self.assert_nothing_lives()
        self.child.assert_not_called()

    def test_a_stop_after_a_restart_and_a_later_account_switch(self):
        """The switch moved the session that the watchdog started: the stop reaches the last one."""
        self.session(st=dict(LOST, status='stopped'))
        middle = self.new_session(NEW, dict(LOST, status='stopped'), restore_from=OLD,
                                  restart_by='watchdog')
        common.write_json(middle / 'switch.json', {'switch': 'switch-1'})
        self.new_session(f'{NEW}-2', LIVE, restore_from=NEW)
        self.assertEqual(self.stop()['session'], f'{NEW}-2')
        self.assertEqual(self.stopped, [f'{NEW}-2'])

    def test_a_stop_between_the_decision_and_the_lock(self):
        self.session()
        real, calls = watchdog.load_sessions, []

        def load():
            if calls:  # the second read, under the lock
                common.write_json(self.folder(OLD) / 'state.json', dict(LOST, status='stopped'))
            calls.append(1)
            return real()
        with mock.patch.object(watchdog, 'load_sessions', load):
            self.assert_check(watchdog.SKIP, 'it is stopped', work=False)
        self.assert_nothing_lives()
        self.child.assert_not_called()

    def test_a_stop_that_holds_the_lock(self):
        sdir = self.session()
        guards.lock_by(sdir / guard.MOVE_LOCK, os.getpid(), common.own_token())
        with mock.patch.object(watchdog, 'busy_lock', return_value=None):
            self.assert_check(watchdog.SKIP, 'move.lock is still locked')
        self.child.assert_not_called()

    def test_a_stop_during_the_restart_stops_the_new_session(self):
        self.session()
        stop = threading.Thread(target=self.stop, daemon=True)

        def child(session, env):
            stop.start()  # it waits for the lock
            stop.join(0.2)
            self.assertEqual(self.stopped, [])
            return self.resume_here(session)
        self.child.side_effect = child
        self.assert_check(watchdog.RESTARTED)
        stop.join(30)
        self.assertEqual(self.stopped, self.sessions())
        self.assert_nothing_lives()

    def test_a_stop_after_the_restart_names_the_old_session(self):
        self.session()
        self.child_here()
        self.check()
        [new] = self.sessions()
        self.assertEqual(self.stop()['session'], new)
        self.assertEqual(self.stopped, [new])
        self.assert_nothing_lives()

    def test_a_restart_that_is_not_finished_stops_both(self):
        self.session()
        self.new_session(NEW, LIVE, restore_from=OLD, restart_by='watchdog')
        self.stop()
        self.assertEqual(self.stopped, [OLD, NEW])
        self.assert_nothing_lives()

    def test_a_queued_stop_goes_to_the_session_that_goes_on(self):
        self.session()
        self.new_session(NEW, LIVE, restore_from=OLD, restart_by='watchdog')
        self.stop(after_task=True)
        self.assertEqual(self.stopped, [NEW])

    def test_a_session_that_a_worker_started_or_that_ended_is_not_stopped(self):
        for st, meta in ((LIVE, {}), (dict(LOST, status='done'), {'restart_by': 'watchdog'})):
            with self.subTest(**meta):
                self.stopped.clear()
                self.session()
                self.new_session(NEW, st, restore_from=OLD, **meta)
                self.stop()
                self.assertEqual(self.stopped, [OLD])

    def test_a_restart_whose_supervisor_is_not_there_yet_finds_the_stop(self):
        starting = {'status': 'starting', 'seq': 0}
        for meta, expected in (({'restart_by': 'watchdog'}, [{'stop': True}]), ({}, [])):
            with self.subTest(**meta):
                sdir = self.session(NEW, st=starting, restore_from=OLD, **meta)
                control.stop_session(sdir)
                inbox = list((sdir / 'inbox').iterdir())
                self.assertEqual([common.read_json(p) for p in inbox], expected)
                for path in inbox:
                    path.unlink()


class BusyResume(CheckCase):
    """resume --by watchdog: what another command holds gives the exit code 75, not an error."""

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(common, 'LOCK_WAIT_S', 0.1)
        patcher.start()
        self.addCleanup(patcher.stop)
        for name, value in (('require_tools', sys.executable), ('runner_has_plan_review', True)):
            patcher = mock.patch.object(sessions, name, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def resume(self, by='watchdog'):
        """(exit code, the JSON output) of a resume that starts no supervisor."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out), \
                mock.patch.object(sessions, 'start_job', side_effect=AssertionError('a start')):
            try:
                control.cmd_resume(argparse.Namespace(session=OLD, by=by))
                code = 0
            except SystemExit as exc:
                code = exc.code
        return code, json.loads(out.getvalue())

    def lock(self, path):
        return guards.lock_by(path, os.getpid(), common.own_token())

    def flow_lock(self, name):
        return self.lock(self.state / 'flows' / FLOW / name)

    def assert_busy(self, text):
        """The watchdog tries again; a user gets the error."""
        code, out = self.resume()
        self.assertEqual((code, list(out)), (guard.BUSY, ['busy']), out)
        self.assertIn(text, out['busy'])
        code, out = self.resume(by=None)
        self.assertEqual((code, list(out)), (1, ['error']), out)
        self.assertIn(text, out['error'])

    def test_a_busy_resume_lock_is_not_waited_for(self):
        sdir = self.session()
        self.lock(sdir / 'ops' / 'resume.lock')
        with mock.patch.object(common, 'LOCK_WAIT_S', 60), \
                guards.own_sleep(common, mock.Mock(side_effect=AssertionError('a wait'))):
            code, out = self.resume()
        self.assertEqual(code, guard.BUSY)
        self.assertIn('after 0s', out['busy'])
        self.assert_busy('resume.lock is still locked')

    def test_a_busy_git_lock(self):
        self.story()
        self.session(step='1')
        self.flow_lock('git.lock')
        self.assert_busy('git.lock is still locked')
        self.assertEqual(self.sessions(), [])

    def test_a_busy_flow_lock(self):
        self.flow()
        sdir = self.session(kind='plan', target='Add a catalog', argv=[sys.executable])
        lock = self.flow_lock('flow.lock')
        self.assert_busy('flow.lock is still locked')
        [new] = self.sessions()  # it has no supervisor yet: the open journal knows it
        self.assertEqual(common.read_json(sdir / 'ops' / 'resume.json')['data']['session'], new)
        lock.unlink()
        self.child.side_effect = [(0, json.dumps({'session': new}))]
        self.assert_check(watchdog.RESTARTED, new)

    def test_a_busy_queue_lock(self):
        self.flow()
        self.session()
        self.flow_lock('questions.lock')
        code, out = self.resume_here(OLD)
        self.assertEqual((code, list(json.loads(out))), (guard.BUSY, ['busy']))
        self.assertIn('questions.lock', out)
        self.assertEqual(len(self.sessions()), 1)

    def test_a_child_of_a_killed_resume_that_still_runs(self):
        sdir = self.session()
        self.resume_here(OLD, st=LOST)
        new = guard.newest(OLD)
        common.write_json(sdir / 'state.json', LOST)
        common.write_json(sdir / 'ops' / 'resume.json', {
            'kind': 'resume', 'params': {'session': OLD}, 'steps': list(control.RESUME_STEPS),
            'done': {}, 'data': {'session': new}, 'children': [
                {'pid': os.getpid(), 'token': common.own_token(), 'label': 'git'}]})
        with mock.patch.object(journal, 'ORPHAN_WAIT_S', 0):
            self.assert_busy('still runs')

    def test_a_story_that_could_not_be_recorded(self):
        self.story()
        sdir = self.session(step='1')
        lock = self.flow_lock('flow.lock')
        code, out = self.resume_here(OLD)
        self.assertEqual(code, guard.BUSY)
        self.assertIn('flow.lock is still locked', json.loads(out)['step_error'])
        self.assertTrue((sdir / 'ops' / 'resume.json').exists())
        self.assertEqual(self.resume_here(OLD, by=None)[0], 0)  # as before for a user
        lock.unlink()
        self.assertEqual(self.resume_here(OLD)[0], 0)
        self.assertFalse((sdir / 'ops' / 'resume.json').exists())

    def test_a_refusal_is_an_error(self):
        self.flow(state='stopped')
        self.session()
        code, out = self.resume()
        self.assertEqual((code, list(out)), (1, ['error']))


class RestartReport(restores.RestoreCase):
    """The new supervisor says that the watchdog started it."""

    def flow_log(self):
        return common.read_jsonl(self.dir / 'flows' / restores.FLOW / 'decisions.jsonl')

    def start_again(self, **meta):
        common.write_json(self.dir / 'flows' / restores.FLOW / 'flow.json',
                          {'flow': restores.FLOW, 'kind': 'simple', 'state': 'active'})
        return self.resumed(self.lost(), flow=restores.FLOW, **meta)

    def test_one_event_and_one_flow_decision(self):
        sup = self.start_again(restart_by='watchdog')
        with self.steps(sup):
            sup.run()
        sup.report_restart()  # a second time
        self.assertEqual(self.kinds(sup), ['supervisor-restarted', 'restored', 'done'])
        event = sup.state['events'][0]
        self.assertEqual((event['old'], event['new']), (restores.OLD, restores.NEW))
        self.assertEqual(events.event_line(event), '↻ The watchdog restarted the lost session '
                                                   f'{restores.OLD} as {restores.NEW}.')
        [line] = self.flow_log()
        self.assertEqual((line['kind'], line['by'], line['text']), (
            'recovery', 'autopilot',
            f'the watchdog restarted session {restores.OLD} as {restores.NEW}'))

    def test_the_old_session_is_marked_as_stopped_already(self):
        sup = self.resumed(dict(self.lost(), status='stopped'), restart_by='watchdog')
        sup.report_restored()
        self.assertEqual(self.kinds(sup), ['supervisor-restarted'])  # nothing was restored

    def test_a_resume_by_a_worker_or_the_user_says_nothing(self):
        old = {'restart_by': 'watchdog', 'restore_from': 'older', 'step': '1', 'kind': 'run'}
        extra = control.resume_extra(old)
        self.assertEqual(extra, {'step': '1'})
        sup = self.start_again(**extra)
        with self.steps(sup):
            sup.run()
        self.assertEqual(self.kinds(sup), ['restored', 'done'])
        self.assertEqual(self.flow_log(), [])

    def test_a_flow_log_that_cannot_be_written_does_not_stop_the_run(self):
        sup = self.start_again(restart_by='watchdog')
        with mock.patch('autopilot_driver.supervisor.restore.log_decision',
                        side_effect=common.LockTimeout('busy')):
            sup.report_restart()
        self.assertEqual(self.kinds(sup), ['supervisor-restarted'])


WORK = {OLD: watchdog.Decision(watchdog.SKIP, 'it is live', True)}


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

    def saved(self):
        return common.read_json(self.state / 'watchdog' / 'state.json')

    def files(self):
        """{path: its content} of the state folder."""
        return {p: p.read_bytes() for p in sorted(self.state.rglob('*')) if p.is_file()}


class Loop(LoopCase):

    def test_it_checks_each_two_minutes_and_ends_after_30_minutes_without_work(self):
        self.assertEqual(self.run_loop(), watchdog.IDLE)
        self.assertEqual(self.times, [T + n * 120 for n in range(16)])
        self.assertEqual(self.times[-1] - T, 30 * 60)
        self.assertFalse(self.lock.exists())
        self.assertEqual([line['text'] for line in self.log_lines()],
                         ['started', 'ended: no work'])

    def test_work_starts_the_30_minutes_again(self):
        self.checks = [{}] * 14 + [WORK, {}, WORK]
        self.assertEqual(self.run_loop(), watchdog.IDLE)
        last = T + 16 * 120
        self.assertEqual(self.times[-1], last + 30 * 60)
        self.assertEqual((self.saved()['started'], self.saved()['last_work']), (T, last))

    def test_a_lost_session_waits_for_its_reset_and_then_goes_on(self):
        self.session(st=dict(LOST, limit={'tool': 'claude', 'resets_at': T + 500}))
        restarts = []

        def child(session, env):
            restarts.append(self.t)
            self.assertEqual(self.saved()['sessions'][OLD]['action'], watchdog.WAIT)
            common.write_json(self.folder(OLD) / 'state.json', dict(LOST, status='stopped'))
            return DONE
        self.child.side_effect = child
        self.assertEqual(self.run_loop(check=watchdog.check), watchdog.IDLE)
        self.assertEqual(restarts, [T + 720])  # the first check after the reset and 2 minutes
        self.assertEqual(self.t, T + 720 + 30 * 60)
        self.assertEqual([(line.get('session'), line.get('action')) for line in self.log_lines()],
                         [(None, None), (OLD, watchdog.WAIT), (OLD, watchdog.RESTARTED),
                          (None, None)])

    def test_one_check(self):
        self.checks = [WORK]
        self.assertEqual(self.run_loop(once=True, sleep=None), watchdog.ONCE)
        self.assertEqual(self.times, [T])
        self.assertFalse(self.lock.exists())

    def test_a_check_that_fails_does_not_end_it(self):
        self.checks = [OSError('no disk')] * 3 + [WORK]
        self.assertEqual(self.run_loop(), watchdog.IDLE)
        self.assertEqual(self.times[-1], T + 3 * 120 + 30 * 60)
        errors = [line for line in self.log_lines() if line.get('action')]
        self.assertEqual([(e['action'], e['reason']) for e in errors],
                         [(watchdog.ERROR, 'OSError: no disk')])

    def test_a_session_that_exits_the_process_does_not_end_it(self):
        self.session()
        with mock.patch.object(watchdog, 'decide', side_effect=SystemExit(1)):
            self.assertEqual(self.check()[OLD].action, watchdog.ERROR)

    def test_a_full_disk_does_not_end_it(self):
        with mock.patch.object(common, 'write_json', side_effect=OSError('full')), \
                mock.patch.object(common, 'append_jsonl', side_effect=OSError('full')):
            self.assertEqual(self.run_loop(), watchdog.IDLE)

    def test_the_state_has_the_sessions_that_it_looks_after(self):
        self.checks = [{OLD: watchdog.Decision(watchdog.SKIP, 'it is done', False),
                        **{sid: watchdog.Decision(action, 'why', work) for sid, action, work in (
                            (NEW, watchdog.SKIP, True), ('x', watchdog.USER, False))}}]
        self.run_loop(once=True)
        self.assertEqual(self.saved(), {
            'started': T, 'last_check': T, 'last_work': T, 'sessions': {
                NEW: {'action': 'skip', 'reason': 'why'},
                'x': {'action': 'needs the user', 'reason': 'why'}}})


class OneWatchdog(LoopCase):
    """run.lock: one watchdog for each state root."""

    def held_by(self, pid, token):
        return guards.lock_by(self.lock, pid, token)

    def test_a_second_start_ends_at_once_and_changes_nothing(self):
        self.held_by(os.getpid(), common.own_token())
        before = self.files()
        for once in (False, True):
            self.assertEqual(self.run_loop(once=once, sleep=None), watchdog.SECOND)
        self.assertEqual((self.times, self.files()), ([], before))

    def test_the_lock_of_a_dead_process_is_taken(self):
        for name, pid, token in (('dead', guards.GONE, 'its start'),
                                 ('a pid that is used again', os.getpid(), 'another start')):
            with self.subTest(name):
                self.held_by(pid, token)
                self.assertEqual(self.run_loop(once=True), watchdog.ONCE)
                self.assertFalse(self.lock.exists())

    def test_a_state_folder_that_was_emptied_gets_its_lock_again(self):
        def sleep(seconds):
            self.t += seconds
            if len(self.times) == 3:
                self.lock.unlink()
        self.assertEqual(self.run_loop(sleep=sleep), watchdog.IDLE)
        self.assertEqual(len([e for e in self.log_lines() if e.get('text') == 'started']), 2)
        self.assertFalse(self.lock.exists())

    def test_the_lock_of_a_watchdog_that_came_after_that_stays(self):
        def sleep(seconds):
            self.t += seconds
            self.held_by(os.getppid(), None)
        self.assertEqual(self.run_loop(sleep=sleep), watchdog.SECOND)
        self.assertEqual((len(self.times), self.lock.exists()), (1, True))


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

    def test_a_session_that_started_at_the_end_keeps_it_running(self):
        for name, st, age in (('live', LIVE, 3600), ('starts now', {'status': 'starting'}, -1700)):
            with self.subTest(name):
                self.t, self.times = T, []
                found = self.end({
                    self.LAST: lambda: self.session(st=st, age=age),
                    self.LAST + 1: lambda: self.session(st={'status': 'done'})})
                self.assertEqual(found, (watchdog.IDLE, [True, False]))
                self.assertEqual(len(self.times), 2 * self.LAST)

    def test_another_watchdog_took_the_lock(self):
        real = watchdog.new_work

        def new_work(*args):
            guards.lock_by(self.lock, os.getpid(), common.own_token())
            return real(*args)
        self.session(st=LIVE)
        with mock.patch.object(watchdog, 'new_work', new_work):
            self.assertEqual(self.run_loop(), watchdog.SECOND)
        self.assertEqual(len(self.times), self.LAST)

    def test_a_session_whose_check_fails_is_no_new_work(self):
        self.session()
        self.checks = [{OLD: watchdog.Decision(watchdog.ERROR, 'x', False)}] * 99
        self.assertEqual(self.run_loop(), watchdog.IDLE)
        self.assertEqual(len(self.times), self.LAST)

    def test_new_work_changes_nothing(self):
        self.session()
        self.session(NEW, target=7)  # damaged
        before = self.files()
        self.assertTrue(watchdog.new_work(T, set()))
        self.assertFalse(watchdog.new_work(T, {OLD}))
        self.assertEqual(self.files(), before)
        self.child.assert_not_called()


class Log(LoopCase):

    def test_each_action_of_a_session_comes_once(self):
        def decision(action, reason='why'):
            return {OLD: watchdog.Decision(action, reason, True)}
        logged = {}
        for found in (decision(watchdog.WAIT), decision(watchdog.WAIT), decision(watchdog.SKIP),
                      decision(watchdog.RETRY), decision(watchdog.RETRY, 'busy'),
                      decision(watchdog.RETRY, 'busy')):
            watchdog.log_changes(found, logged)
        self.assertEqual([(e['session'], e['action'], e['reason']) for e in self.log_lines()],
                         [(OLD, 'wait', 'why'), (OLD, 'retry', 'why'), (OLD, 'retry', 'busy')])

    def test_a_long_log_starts_again(self):
        path = self.state / 'watchdog' / 'watchdog.log'
        watchdog.log(text='x' * 100)
        with mock.patch.object(watchdog, 'LOG_MAX', 50):
            watchdog.log(text='next')
        self.assertEqual([e['text'] for e in self.log_lines()], ['next'])
        self.assertEqual(len(common.read_jsonl(path.with_name('watchdog.log.1'))), 1)


class Commands(LoopCase):
    """AP watchdog run and AP watchdog status."""

    def ap(self, *args):
        """The JSON output of a command in this process."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli.main(['watchdog', *args])
        return json.loads(out.getvalue())

    def test_run_once(self):
        self.session(st=LIVE, record=False)
        self.assertEqual(self.ap('run', '--once'), {'ended': watchdog.ONCE})
        self.assertIsNotNone(self.record())
        self.assertEqual(Path.cwd().resolve(), (self.state / 'watchdog').resolve())

    def test_run_is_hidden(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            cli.main(['watchdog', '--help'])
        self.assertIn('status', out.getvalue())
        self.assertNotRegex(out.getvalue(), r'\brun\b')

    def test_no_output_streams(self):
        self.session(created=1)  # the real clock: T is in the future
        with mock.patch.multiple(sys, stdin=None, stdout=None, stderr=None):
            cli.main(['watchdog', 'run', '--once'])
            with mock.patch.object(watchdog, 'run', side_effect=ValueError('broken')), \
                    self.assertRaises(ValueError):
                cli.main(['watchdog', 'run'])
        lines = self.log_lines()
        self.assertEqual([e.get('text') or e['action'] for e in lines],
                         ['started', watchdog.RESTARTED, 'ended: one check',
                          'ended with an error'])
        self.assertIn('ValueError: broken', lines[-1]['error'])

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

    def test_the_status_of_a_state_root_with_no_watchdog(self):
        found = self.ap('status')
        self.assertEqual(found, {
            'running': False, 'pid': None, 'started': None, 'last_check': None,
            'last_work': None, 'sessions': {}, 'job': None, 'start_error': None,
            'state_root': str(self.state),
            'log': str(self.state / 'watchdog' / 'watchdog.log')})
        self.assertFalse(self.state.exists())  # it reads only

    def test_the_status_of_a_watchdog_that_runs(self):
        self.checks, seen = [WORK], []

        def sleep(seconds):
            seen.append(self.ap('status'))
            self.sleep(seconds)
        self.run_loop(sleep=sleep)
        first, last = seen[0], seen[-1]
        self.assertEqual((first['running'], first['pid']), (True, os.getpid()))
        self.assertRegex(first['last_check'], r'^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$')
        self.assertEqual(first['sessions'], {OLD: {'action': 'skip', 'reason': 'it is live'}})
        self.assertEqual(last['sessions'], {})
        for name in ('started', 'last_work'):
            self.assertEqual(last[name], first[name])
        self.assertGreater(last['last_check'], first['last_check'])

    def test_the_status_of_a_watchdog_that_is_dead(self):
        self.run_loop(once=True)
        guards.lock_by(self.lock, guards.GONE, 'its start')
        before = self.files()
        found = self.ap('status')
        self.assertEqual((found['running'], found['pid']), (False, None))
        self.assertIsNotNone(found['last_check'])
        self.assertEqual(self.files(), before)

    def test_the_status_with_a_damaged_file(self):
        for text in ('[]', '{"sessions": null}', ''):
            common.atomic_write(self.state / 'watchdog' / 'state.json', text)
            self.assertEqual(self.ap('status')['sessions'], {})


if __name__ == '__main__':
    unittest.main()
