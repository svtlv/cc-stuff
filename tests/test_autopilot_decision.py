"""A session of kind `decide`: a decision model (Story 10). Unit tests with no supervisor process.

The launch is patched (`sessions.launch_supervisor`), the session folders are written by hand,
and the tests of the supervisor mixin build the `Supervisor` object over such a folder and run
it in this process. The child of a mixin test is a short Python script. The cases that start a
real supervisor, and the kill cases, are in test_autopilot_decision_kill.py.
"""
import argparse
import contextlib
import io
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
    account, common, control, decidelaunch, events, flows, flowwatch, grouped, launchlog, recover,
    report, sessions, sleepguard, supervisor, uncommitted, watchdog)
from autopilot_driver.supervisor.attention import AttentionMixin  # noqa: E402
import test_autopilot_guard as guards  # noqa: E402  (a module import: its tests do not run twice)
from test_autopilot_flowwatch import FlowState, dead_pid  # noqa: E402

DID = 'd1'
FIELDS = {'decision': DID, 'story': '2', 'timeout_s': 60}


def command(program=sys.executable, *rest):
    """The command that decide.start gives in extra['command']."""
    argv = [program, '-p', 'Read the decision job file /x/job.md and do exactly what it says.',
            '--add-dir', '/x', *rest]
    return {'argv': argv, 'cli_args': ['--dangerously-skip-permissions'], 'executor': 'claude',
            'runner_command': 'claude', 'policy': {'runtime': 300}}


class FakeJob:
    """The job handle that a patched `launch_supervisor` returns."""
    pid, method = 4242, 'popen'


def refuse(name):
    """A patch that fails the test when the code calls it."""
    return mock.Mock(side_effect=AssertionError(f'{name} must not run for a decide session'))


class Rules(unittest.TestCase):
    """The pure rules of decidelaunch."""

    def test_prepare_drops_the_command_and_the_step_and_sets_wake_off(self):
        extra = {'command': command(), 'step': '2', 'wake': 'type', 'restore_from': 's0', **FIELDS}
        out = decidelaunch.prepare(extra)
        self.assertNotIn('command', out)
        self.assertNotIn('step', out)
        self.assertEqual(out['wake'], 'off')
        self.assertEqual((out['restore_from'], out['decision'], out['story']), ('s0', DID, '2'))
        self.assertEqual(decidelaunch.prepare(None), {'wake': 'off'})

    def test_command_is_none_for_every_other_kind(self):
        for kind in ('plan', 'run', None):
            with self.subTest(kind=kind):
                self.assertIsNone(decidelaunch.command(kind, {'command': command()}, []))

    def test_the_command_of_a_start(self):
        found, decisions = decidelaunch.command('decide', {'command': command()}, [])
        self.assertEqual(found, command())
        self.assertEqual(decisions, [])

    def test_a_start_with_no_argv_is_an_error(self):
        for bad in ({}, {'argv': []}, {'argv': ['', '-p']}, {'argv': 'claude -p'}):
            with self.subTest(command=bad), contextlib.redirect_stdout(io.StringIO()), \
                    self.assertRaises(SystemExit):
                decidelaunch.command('decide', {'command': bad}, [])
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
            decidelaunch.command('decide', {}, [])  # no command and no restore_from

    def test_resume_skips_and_is_decide(self):
        self.assertTrue(decidelaunch.resume_skips({'kind': 'decide'}))
        self.assertFalse(decidelaunch.resume_skips({'kind': 'run'}))
        self.assertTrue(decidelaunch.is_decide('decide'))
        self.assertFalse(decidelaunch.is_decide({'kind': 'plan'}))

    def test_the_orphan_view_takes_the_job_file_as_the_target(self):
        meta = {'kind': 'decide', 'target': DID, 'job': '/state/flows/f/decisions/d1/job.md',
                'argv': ['/bin/claude', '-p', 'Read the decision job file '
                         '/state/flows/f/decisions/d1/job.md and do exactly what it says.'],
                'repo': '/repo'}
        view = decidelaunch.orphan_view(meta)
        self.assertEqual(view['target'], meta['job'])
        shown = '/bin/claude -p Read the decision job file /state/flows/f/decisions/d1/job.md ' \
                'and do exactly what it says. --add-dir /repo'
        self.assertTrue(control.runs_session(shown, view))
        self.assertFalse(control.runs_session(shown, meta))  # the id is no word of the argv
        other = shown.replace('/d1/', '/d2/')
        self.assertFalse(control.runs_session(other, view))
        run = {'kind': 'run', 'target': 'p.md'}
        self.assertIs(decidelaunch.orphan_view(run), run)
        no_job = {'kind': 'decide', 'target': DID}
        self.assertIs(decidelaunch.orphan_view(no_job), no_job)

    def test_the_two_events_are_routine_with_no_line_and_wake_nobody(self):
        for kind in ('decision-start', 'decision-end'):
            with self.subTest(kind=kind):
                event = {'kind': kind, 'decision': DID, 'status': 'done'}
                self.assertTrue(grouped.routine(event))
                self.assertIsNone(events.event_line(event))
                self.assertNotIn(kind, common.WAKE_EVENTS)


class LaunchLog(unittest.TestCase):
    """launchlog.write: the log lines that launch_session wrote itself before."""

    def test_the_lines_of_a_launch(self):
        sdir = guards.temp_folder(self)
        record = {'claude_config_dir': '/home/a/.claude'}
        moved = [f'f{n}.py' for n in range(10)]
        launchlog.write(sdir, 'plan', '/bin/ralphex', False,
                        [('added --wait=900s', 'no wait'), ('a login', 'not checked', 'note')],
                        record, {'moved': moved, 'path': '/wt', 'restore_problems': ['x'],
                                 'kept_here': ['k.py']})
        lines = [(d['kind'], d['text'], d['reason'])
                 for d in common.read_jsonl(sdir / 'decisions.jsonl')]
        self.assertEqual(lines, [
            ('note', f'account: {account.label(record)}',
             'the supervisor and the runner run under this account'),
            ('note', 'the runner has no plan review: the plan gets no review by another model',
             'ralphex is older than v1.7.0-windows.4; upgrade it with autopilot-setup'),
            ('decision', 'added --wait=900s', 'no wait'),
            ('note', 'a login', 'not checked'),
            ('decision', 'moved 10 file(s) changed during the flow to /wt: '
                         'f0.py, f1.py, f2.py, f3.py, f4.py, f5.py, f6.py, f7.py (+2 more)',
             'the run works in a new worktree; the source checkout got these files back as '
             'committed; restore problems: x'),
            ('decision', 'copied but kept in the source checkout: k.py',
             'these files had changes before the flow started; only a copy moved')])

    def test_a_decide_launch_writes_only_the_account(self):
        sdir = guards.temp_folder(self)
        launchlog.write(sdir, 'decide', None, None, [], None, {})
        self.assertEqual([d['text'][:8] for d in common.read_jsonl(sdir / 'decisions.jsonl')],
                         ['account:'])


class DecideCase(FlowState):
    """A flow in a committed repository, and the session folders of decision models."""

    def setUp(self):
        super().setUp()
        self.flow = flows.start_flow('simple', 'add caching', str(self.repo))['flow']
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.repo)

    def folder(self, sid):
        return self.state / 'sessions' / sid

    def meta(self, sid):
        return common.read_json(self.folder(sid) / 'session.json')

    def decide_session(self, sid, status='running', pid=None, **meta):
        """A decide session of the flow, written by hand (dead pid: lost)."""
        fields = {'kind': 'decide', 'target': DID, 'wake': 'off', **command(), **FIELDS, **meta}
        return self.make_session(self.flow, sid, status=status,
                                 pid=dead_pid() if pid is None else pid, **fields)

    def start(self, extra, **patches):
        """start_session of kind decide with the launch patched; the session.json it wrote."""
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(sessions, 'launch_supervisor',
                                                  return_value=FakeJob()))
            for name in ('require_tools', 'new_command', 'resumed_command', 'runner_of',
                         'ensure_safety_rules', 'runner_has_plan_review'):
                stack.enter_context(mock.patch.object(sessions, name, refuse(name)))
            for name, value in patches.items():
                stack.enter_context(mock.patch.object(sessions, name, value))
            result = sessions.start_session('decide', DID, [], 0, self.flow, extra=extra,
                                            report=False)
        return result, self.meta(result['session'])


class Launch(DecideCase):
    """launch_session of kind decide: no ralphex choice runs."""

    def test_the_meta_of_a_start(self):
        extra = {'command': command(), 'step': '2', 'wake': 'type', **FIELDS}
        result, meta = self.start(extra)
        self.assertEqual(meta['kind'], 'decide')
        self.assertEqual(meta['argv'], command()['argv'])
        self.assertEqual((meta['executor'], meta['runner_command'], meta['cli_args']),
                         ('claude', 'claude', ['--dangerously-skip-permissions']))
        self.assertNotIn('command', meta)
        self.assertNotIn('step', meta)
        self.assertEqual(meta['wake'], 'off')
        self.assertEqual((meta['decision'], meta['story'], meta['timeout_s']), (DID, '2', 60))
        self.assertEqual(result['command'], ' '.join(command()['argv']))
        self.assertEqual(result['executor'], 'claude')

    def test_a_resume_takes_the_argv_of_the_old_session(self):
        self.decide_session('20261209-100000-decide-0001', executor='codex',
                            runner_command='codex-wrapper')
        _, meta = self.start({'restore_from': '20261209-100000-decide-0001', 'wake': 'type',
                              'step': '2', **FIELDS})
        self.assertEqual(meta['argv'], command()['argv'])
        self.assertEqual((meta['executor'], meta['runner_command']), ('codex', 'codex-wrapper'))
        self.assertEqual((meta['wake'], meta['restore_from']),
                         ('off', '20261209-100000-decide-0001'))
        self.assertNotIn('step', meta)

    def test_a_resume_whose_program_is_gone_is_an_error(self):
        self.decide_session('20261209-100000-decide-0001',
                            argv=[str(self.repo / 'no-such-claude'), '-p', 'x'])
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            self.start({'restore_from': '20261209-100000-decide-0001', **FIELDS},
                       find_cli=mock.Mock(return_value='/bin/ralphex'))
        self.assertIn('its decision model', json.loads(out.getvalue())['error'])
        self.assertEqual(sorted(p.name for p in (self.state / 'sessions').iterdir()),
                         ['20261209-100000-decide-0001'])  # no new session

    def test_a_resume_of_a_missing_session_is_an_error(self):
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
            self.start({'restore_from': '20261209-100000-decide-9999', **FIELDS})


class Resume(DecideCase):
    """AP resume of a decide session (control.resume_session)."""

    OLD = '20261209-100000-decide-0001'

    def resume(self, **meta):
        self.decide_session(self.OLD, executor='claude', runner_command='claude-x', **meta)
        guard_patches = (
            mock.patch.object(sessions, 'launch_supervisor', return_value=FakeJob()),
            mock.patch.object(sessions, 'runner_of', refuse('runner_of')),
            mock.patch.object(sessions, 'require_tools', refuse('require_tools')),
            mock.patch.object(uncommitted, 'resume_lost', refuse('resume_lost')),
            mock.patch.object(control, 'record_session', refuse('record_session')))
        with contextlib.ExitStack() as stack:
            for patch in guard_patches:
                stack.enter_context(patch)
            result = control.resume_session(self.folder(self.OLD), self.meta(self.OLD))
        return result, self.meta(result['session'])

    def test_resume_starts_the_same_argv_with_no_ralphex_choice(self):
        result, meta = self.resume()
        self.assertNotEqual(result['session'], self.OLD)
        self.assertEqual(meta['kind'], 'decide')
        self.assertEqual(meta['argv'], command()['argv'])
        self.assertEqual((meta['executor'], meta['runner_command']), ('claude', 'claude-x'))
        self.assertEqual((meta['wake'], meta['restore_from'], meta['target']),
                         ('off', self.OLD, DID))
        self.assertNotIn('step', meta)
        self.assertNotIn('step', result)  # no story record
        old = common.read_json(self.folder(self.OLD) / 'state.json')
        self.assertEqual((old['status'], old['last_error']),
                         ('stopped', f"resumed as {result['session']}"))

    def test_an_old_meta_with_a_step_gives_none(self):
        _, meta = self.resume(step='2')
        self.assertNotIn('step', meta)


class Visibility(DecideCase):
    """flow next, recover and report see a decide session as a decision model."""

    def test_a_live_decide_session_is_not_unwatched_and_a_lost_one_is_lost(self):
        long_ago = common.now() - common.WATCH_GAP_S - 300
        self.decide_session('20261209-100000-decide-0001', pid=os.getpid(), started=long_ago)
        self.decide_session('20261209-100001-decide-0002', target='d2', decision='d2')
        self.make_session(self.flow, '20261209-100002-run-0003', pid=os.getpid(),
                          started=long_ago)
        found = flowwatch.FlowWatch(self.flow).check(False)
        self.assertEqual([x['session'] for x in found['unwatched']],
                         ['20261209-100002-run-0003'])
        self.assertEqual([(x['session'], x['kind']) for x in found['lost']],
                         [('20261209-100001-decide-0002', 'decide')])

    def test_recover_names_only_the_lost_decision_model(self):
        self.decide_session('20261209-100000-decide-0001', status='failed')
        self.decide_session('20261209-100001-decide-0002', target='d2', decision='d2')
        out = recover.plan(self.flow)
        resumes = [i for i in out['items'] if i['action'] == 'resume']
        self.assertEqual([(i['command'], i['session'], i['worker']) for i in resumes],
                         [('AP resume 20261209-100001-decide-0002',
                           '20261209-100001-decide-0002', recover.ORCHESTRATOR)])
        text = json.dumps(out)
        self.assertNotIn('20261209-100000-decide-0001', text)
        for item in out['items']:  # the flow part never takes a decision model as its session
            self.assertNotEqual(item['session'], '20261209-100000-decide-0001')

    def test_an_ended_decision_model_needs_no_item(self):
        self.decide_session('20261209-100000-decide-0001', status='done')
        self.assertEqual([i for i in recover.plan(self.flow)['items']
                          if i['action'] == 'resume'], [])

    def test_the_report_lists_both_as_kind_decide(self):
        self.decide_session('20261209-100000-decide-0001', status='done')
        self.decide_session('20261209-100001-decide-0002', target='d2', decision='d2')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            report.cmd_report(argparse.Namespace(session=None, flow=self.flow))
        found = json.loads(out.getvalue())
        self.assertEqual([(s['session'], s['kind'], s['status']) for s in found['sessions']],
                         [('20261209-100000-decide-0001', 'decide', 'done'),
                          ('20261209-100001-decide-0002', 'decide', 'running')])

    def test_needs_chat_gives_none_for_an_ended_decide_session(self):
        for kind, wanted in (('decide', None), ('run', 'the run ended (done)')):
            with self.subTest(kind=kind):
                sdir = self.make_session(None, f'20261209-10000{len(kind)}-{kind}-0001',
                                         status='done', kind=kind)
                sup = AttentionMixin()
                sup.sdir, sup.meta = sdir, common.read_json(sdir / 'session.json')
                sup.state = common.read_json(sdir / 'state.json')
                self.assertEqual(sup.needs_chat(), wanted)


class FakeSupervisor:
    """The part of Supervisor that cmd_supervise touches."""
    made = []

    def __init__(self, sdir):
        self.sdir = Path(sdir)
        self.meta = common.read_json(self.sdir / 'session.json')
        self.state, self.calls = {}, []
        self.switching = self.stop_requested = False
        FakeSupervisor.made.append(self)

    def register(self):
        return True

    def run(self):
        self.calls.append('run')

    def linger(self):
        self.calls.append('linger')

    def leave_worktree(self):
        pass

    def remove_runner_folder(self):
        pass

    def event(self, kind, **data):
        pass


class NoGuard:
    """A sleep guard that holds nothing."""

    def acquire(self):
        return None

    def release(self):
        pass

    def describe(self):
        return {}

    def problem(self):
        return None


class NoLinger(unittest.TestCase):
    """cmd_supervise: a decide session never lingers after its end."""

    def test_only_a_ralphex_session_lingers(self):
        tmp = guards.temp_folder(self)
        FakeSupervisor.made = []
        with mock.patch.object(supervisor, 'Supervisor', FakeSupervisor), \
                mock.patch.object(sleepguard, 'SleepGuard', NoGuard):
            for kind in ('decide', 'run'):
                sdir = common.make_dirs(tmp / kind)
                common.write_json(sdir / 'session.json', {'kind': kind, 'repo': str(tmp)})
                supervisor.cmd_supervise(argparse.Namespace(
                    sdir=str(sdir), env_file=None, launch_method='popen', launch_label=''))
        self.assertEqual([s.calls for s in FakeSupervisor.made], [['run'], ['run', 'linger']])


class Watchdog(guards.GuardCase):
    """watchdog.decide and watchdog.resume of a lost decide session."""

    def decide_session(self, sid=guards.OLD, **meta):
        return self.session(sid, kind='decide', target=DID, argv=command()['argv'], wake='off',
                            **meta)

    def test_a_lost_decide_session_restarts_once(self):
        self.decide_session()
        self.assert_restart()
        self.decide_session(guards.NEW, restore_from=guards.OLD, restart_by='watchdog')
        self.assert_skip('a decision model restarts once', sid=guards.NEW)

    def test_a_decide_session_waits_for_no_usage_limit(self):
        self.decide_session(st=dict(guards.LOST, limit={'resets_at': guards.T + 3600}))
        self.assert_restart()

    def test_the_resume_of_a_decide_session_counts_no_restart(self):
        self.decide_session()
        everyone = watchdog.load_sessions()
        with mock.patch.object(watchdog, 'count', refuse('count')), \
                mock.patch.object(watchdog, 'give_up', refuse('give_up')), \
                mock.patch.object(watchdog, 'resume_child',
                                  return_value=(0, json.dumps({'session': guards.NEW}))):
            found = watchdog.resume(everyone[guards.OLD], guards.T)
        self.assertEqual(found.action, watchdog.RESTARTED)

    def test_the_resume_still_checks_the_login(self):
        self.decide_session(login_vars=['NO_SUCH_LOGIN_VARIABLE'])
        everyone = watchdog.load_sessions()
        with mock.patch.object(watchdog, 'resume_child', refuse('resume_child')):
            found = watchdog.resume(everyone[guards.OLD], guards.T)
        self.assertEqual(found.action, watchdog.REFUSED)
        self.assertIn('NO_SUCH_LOGIN_VARIABLE', found.reason)


# the children of the mixin tests
REPORT = ('import json, os, sys; json.dump({"state": os.environ.get("AUTOPILOT_STATE_DIR"), '
          '"stdin": sys.stdin.read(), "session": os.environ.get("AUTOPILOT_SESSION")}, '
          'open(sys.argv[1], "w")); print("model output line")')
FAIL = 'print("secret model output"); raise SystemExit(3)'
SLOW = 'import time; time.sleep(60)'


class Mixin(guards.GuardCase):
    """run_decide: one attempt, its end status and its two events, with a fake child."""

    def supervise(self, code, *args, timeout_s=60, inbox=None):
        """Run a Supervisor of a decide session whose child runs code; it returns it."""
        sdir = self.session(guards.OLD, st={'status': 'starting', 'seq': 0, 'events': []},
                            kind='decide', target=DID, argv=[sys.executable, '-c', code, *args],
                            wake='off', decision=DID, timeout_s=timeout_s, flow=None,
                            executor='claude', policy={})
        if inbox:
            common.write_json(sdir / 'inbox' / '1.json', inbox)
        sup = supervisor.Supervisor(sdir)
        self.addCleanup(sup.log.close)
        with mock.patch.dict(os.environ, {'AUTOPILOT_SESSION': 'the-chat-session'}):
            sup.run()
        return sup

    def ends(self, sup):
        return [(e['kind'], e.get('status'), e.get('error')) for e in sup.state['events']]

    def test_exit_code_0_is_done_and_the_model_gets_the_real_state_folder(self):
        seen = self.dir / 'seen.json'
        sup = self.supervise(REPORT, str(seen))
        self.assertEqual(self.ends(sup), [('decision-start', None, None),
                                          ('decision-end', 'done', None)])
        saved = common.read_json(sup.sdir / 'state.json')
        self.assertEqual((saved['status'], saved['exit_code'], saved['attempt']), ('done', 0, 1))
        self.assertTrue(saved.get('ended'))
        found = json.loads(seen.read_text(encoding='utf-8'))
        self.assertEqual(found, {'state': str(self.state), 'stdin': '', 'session': None})
        self.assertIn('model output line', (sup.sdir / 'output.log').read_text(encoding='utf-8'))

    def test_another_exit_code_is_failed_with_fixed_text(self):
        sup = self.supervise(FAIL)
        self.assertEqual(self.ends(sup)[-1], ('decision-end', 'failed', 'exit code 3'))
        saved = common.read_json(sup.sdir / 'state.json')
        self.assertEqual((saved['status'], saved['last_error']), ('failed', 'exit code 3'))
        self.assertNotIn('secret model output', json.dumps(saved))
        self.assertIn('secret model output',
                      (sup.sdir / 'output.log').read_text(encoding='utf-8'))

    def test_the_time_limit_stops_the_model(self):
        started = common.now()
        sup = self.supervise(SLOW, timeout_s=0.5)
        self.assertLess(common.now() - started, 30)
        self.assertEqual(self.ends(sup)[-1], ('decision-end', 'failed', 'timeout'))
        self.assertFalse(common.pid_alive(sup.proc.pid))

    def test_a_stop_in_the_inbox_stops_the_model(self):
        sup = self.supervise(SLOW, inbox={'stop': True})
        self.assertEqual(self.ends(sup)[-1], ('decision-end', 'stopped', None))
        self.assertEqual(common.read_json(sup.sdir / 'state.json')['status'], 'stopped')

    def test_a_program_that_cannot_start_is_failed(self):
        sdir = self.session(guards.OLD, st={'status': 'starting', 'seq': 0, 'events': []},
                            kind='decide', target=DID, flow=None, wake='off',
                            argv=[str(self.dir / 'no-such-model')], policy={})
        sup = supervisor.Supervisor(sdir)
        self.addCleanup(sup.log.close)
        sup.run()
        self.assertEqual(self.ends(sup), [('decision-end', 'failed', 'start failed')])

    def test_the_timeout_of_the_meta(self):
        from autopilot_driver.supervisor import decision
        self.assertEqual(decision.decision_timeout({'timeout_s': 30}), 30)
        for bad in (None, 0, -5, 'x'):
            with self.subTest(value=bad):
                self.assertEqual(decision.decision_timeout({'timeout_s': bad}), 1200)


if __name__ == '__main__':
    unittest.main()
