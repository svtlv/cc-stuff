"""A session of kind `decide`: a decision model (Story 10). Unit tests with no supervisor process.

The launch is patched (`sessions.launch_supervisor`), the session folders are written by hand,
and the tests of the supervisor mixin build the `Supervisor` object over such a folder and run
it in this process. The child of a mixin test is a short Python script. The cases that start a
real supervisor, and the kill cases, are in test_autopilot_decision_kill.py.
"""
import argparse
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)
import autopilot_route  # noqa: E402
from autopilot_driver import (  # noqa: E402
    account, ciwait, cli, common, control, decide, decidecheck, decidecli, decidejob,
    decidelaunch,
    events, flows, flowwatch, grouped, launchlog, questions, recover, report, sessions,
    simplestory, sleepguard, supervisor, uncommitted, watchdog)
from autopilot_driver.supervisor.attention import AttentionMixin  # noqa: E402
import test_autopilot_guard as guards  # noqa: E402  (a module import: its tests do not run twice)
from test_autopilot import python_tool  # noqa: E402
from test_autopilot_design import COMPLETE  # noqa: E402
from test_autopilot_flowwatch import FlowState, dead_pid  # noqa: E402
from test_autopilot_flows import git  # noqa: E402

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

    def test_a_resume_makes_the_result_folder_beside_the_job_again(self):
        job = common.flow_dir(self.flow) / 'decisions' / DID / 'job.md'
        outside = self.repo / 'elsewhere' / 'job.md'  # not in the state folder: no folder
        for sid, path, made in (('20261209-100000-decide-0001', job, True),
                                ('20261209-100000-decide-0002', outside, False)):
            with self.subTest(made=made):
                self.decide_session(sid, job=str(path))
                self.start({'restore_from': sid, **FIELDS})
                self.assertEqual((path.parent / decide.OUT_DIR).is_dir(), made)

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

    def test_a_decide_session_that_the_user_resumed_gets_no_restart_either(self):
        self.decide_session()
        self.decide_session(guards.NEW, restore_from=guards.OLD)  # AP resume: no restart_by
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


FIND_PROGRAM = decide.find_program  # the real one: DecisionCase patches the module name
TEXT = 'EVENT-TEXT-4711: the runner asks which store to use'
SECRET_TEXT = 'the runner printed: claude --api-key sk-live-0123456789abcdef'


class FakeLaunch:
    """A patched `sessions.launch_reserved`: it records each call with the current folder and
    writes the session folder of a live decision model by hand (no supervisor)."""

    def __init__(self, case):
        self.case, self.calls, self.fail = case, [], []

    def __call__(self, sid, kind, target, cli_args, max_restarts, flow=None, extra=None,
                 prompt=None):
        self.calls.append({'sid': sid, 'kind': kind, 'target': target, 'cli_args': cli_args,
                           'max_restarts': max_restarts, 'flow': flow, 'extra': extra,
                           'cwd': os.getcwd()})
        if self.fail:
            failure = self.fail.pop(0)
            raise failure() if callable(failure) else failure
        fields = {k: v for k, v in extra.items() if k != 'command'}
        shutil.rmtree(self.case.folder(sid), ignore_errors=True)  # as launch_session does
        self.case.make_session(flow, sid, kind=kind, target=target, created=common.now(),
                               **extra['command'], **fields)
        return {'session': sid}


def died(message):
    """A failure of the launch as common.die makes it: it prints the error line, then exits."""
    def failure():
        print(json.dumps({'error': message}))
        return SystemExit(1)
    return failure


class DecisionCase(DecideCase):
    """decide.start and decide.advance with the launch patched and the model faked by hand."""

    def setUp(self):
        super().setUp()
        autopilot_route.no_router(self)  # no real agrouter, no line: the route is `rule`
        self.launch = FakeLaunch(self)
        self.programs = {'claude': '/opt/fake/bin/claude', 'codex': '/opt/fake/bin/codex'}
        for target, name, value in (
                (sessions, 'launch_reserved', self.launch),
                (decide, 'find_program', lambda name, repo: self.programs.get(name))):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def begin(self, event='plan-prompt', subject=None, text=TEXT, **kw):
        subject = {'session': 'no-such-session', 'prompt': 'p1'} if subject is None else subject
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            return decide.start(self.flow, event, text, subject, **kw)

    def advance(self, rec):
        with contextlib.redirect_stdout(io.StringIO()):
            return decide.advance(rec['ref'])

    def end(self, rec, status='done', result=None):
        """The session of the newest start ends with status; result is a dict, raw text or
        None (no result.json)."""
        sdir = self.folder(rec['session'])
        st = common.read_json(sdir / 'state.json')
        common.write_json(sdir / 'state.json', dict(st, status=status))
        if result is not None:
            raw = json.dumps(result) if isinstance(result, dict) else result
            decide.result_file(self.flow, rec['id']).write_text(raw, encoding='utf-8')

    def config(self, text):
        (self.repo / '.ralphex' / 'config').write_text(text, encoding='utf-8')

    def driver_questions(self):
        return [q for q in flows.flow_questions(self.flow) if q.get('from') == decide.DRIVER]

    def flow_log(self, by):
        return [e for e in common.read_jsonl(common.flow_dir(self.flow) / 'decisions.jsonl')
                if e.get('by') == by]

    def assert_gave_up(self, rec, problem, asked=True):
        self.assertEqual((rec['state'], rec['outcome'], rec['problem']),
                         ('settled', 'gave-up', problem))
        found = self.driver_questions()
        self.assertEqual(len(found), 1 if asked else 0)
        self.assertEqual(rec['driver_question'], found[0]['qid'] if asked else None)
        return found[0] if asked else None


class Start(DecisionCase):
    """decide.start: the job, the command, the folder and the launch."""

    def test_the_argv_has_the_prompt_before_add_dir_and_no_event_text(self):
        rec = self.begin()
        self.assertEqual((rec['state'], rec['id'], rec['ref']),
                         ('running', 'd1', f'{self.flow}.d1'))
        [call] = self.launch.calls
        argv = call['extra']['command']['argv']
        prompt = decidejob.prompt_for(rec['job'])
        self.assertEqual(argv[:3], ['/opt/fake/bin/claude', '-p', prompt])
        out = decide.result_file(self.flow, rec['id']).parent
        self.assertEqual(argv[-2:], ['--add-dir', str(out)])
        self.assertEqual(out, Path(rec['job']).parent / 'out')  # not the folder of the record
        self.assertNotIn('EVENT-TEXT', ' '.join(argv))
        self.assertIn(TEXT, Path(rec['job']).read_text(encoding='utf-8'))
        self.assertEqual((call['kind'], call['target'], call['sid'], call['max_restarts']),
                         ('decide', rec['ref'], rec['session'], 0))
        self.assertEqual((call['extra']['decision'], call['extra']['job'],
                          call['extra']['timeout_s']), (rec['ref'], rec['job'], 1200))
        self.assertEqual(Path(call['cwd']), self.repo.resolve())
        record = common.read_json(Path(rec['job']).parent / 'decision.json')
        self.assertEqual(record['job_sha'], hashlib.sha256(
            Path(rec['job']).read_bytes()).hexdigest())
        self.assertEqual(record['subject'], {'session': 'no-such-session', 'prompt': 'p1'})
        self.assertNotIn('EVENT-TEXT', json.dumps(record))
        self.assertEqual([e['text'] for e in self.flow_log('autopilot')],
                         [f"started decision {rec['ref']} (plan-prompt) as session "
                          f"{rec['session']}"])

    def test_each_decision_gets_the_next_id(self):
        self.assertEqual([self.begin()['id'] for _ in range(3)], ['d1', 'd2', 'd3'])

    def test_a_wrong_call_is_refused(self):
        for event, subject, timeout in (('no-such-event', {}, None),
                                        ('plan-prompt', {'session': 's1'}, None),
                                        ('ci-failed', {'story': '2'}, None),
                                        ('plan-prompt', {'session': 's', 'prompt': 'p'}, 0),
                                        ('plan-prompt', {'session': 's', 'prompt': 'p'}, 'x')):
            with self.subTest(event=event, subject=subject, timeout=timeout), \
                    self.assertRaises(decide.DecisionError):
                self.begin(event, subject, timeout=timeout)
        with self.assertRaises(decide.DecisionError):
            decide.start('no-such-flow', 'plan-prompt', TEXT, {'session': 's', 'prompt': 'p'})
        self.assertFalse(decide.decisions_dir(self.flow).exists())
        self.assertEqual(self.launch.calls, [])

    def test_the_time_limit_goes_to_the_session(self):
        self.begin(timeout=90)
        self.assertEqual(self.launch.calls[0]['extra']['timeout_s'], 90)

    def test_a_done_or_stopping_flow_starts_no_model(self):
        for state in ('done', 'stopping', 'stopped'):
            with self.subTest(state=state):
                self.edit_flow_json(self.flow, state=state)
                self.assertIsNone(self.begin())
                self.assertFalse(decide.decisions_dir(self.flow).exists())
                self.assertEqual(self.launch.calls, [])
                self.assertEqual(self.flow_json(self.flow)['state'], state)

    def test_a_job_with_a_secret_starts_no_model(self):
        rec = self.begin(text=SECRET_TEXT)
        self.assertEqual(self.launch.calls, [])
        self.assertFalse(Path(rec['job']).exists())
        self.assertEqual([(s['session'], s['problem']) for s in rec['starts']],
                         [(None, 'secret')])
        question = self.assert_gave_up(rec, 'secret')
        stored = json.dumps([rec, question, common.read_jsonl(
            common.flow_dir(self.flow) / 'decisions.jsonl')])
        self.assertNotIn('sk-live', stored)

    def test_a_design_job_names_the_skill_text_and_starts(self):
        rec = self.begin('design-prompt')
        self.assertIn(f'`{decidejob.skill_path()}`', Path(rec['job']).read_text(encoding='utf-8'))
        self.assertEqual((rec['state'], len(self.launch.calls)), ('running', 1))

    def test_a_missing_skill_text_starts_no_model(self):
        empty = Path(self.tmp.name) / 'no-plugin'
        empty.mkdir()
        with mock.patch.object(decidejob, 'plugin_roots', lambda: [empty]):
            rec = self.begin('design-prompt')
        self.assertEqual(self.launch.calls, [])
        self.assertFalse(Path(rec['job']).exists())
        self.assertEqual([(s['session'], s['problem']) for s in rec['starts']],
                         [(None, 'no-skill')])
        self.assert_gave_up(rec, 'no-skill')
        self.assertEqual(self.advance(rec)['starts'], rec['starts'])  # no retry

    def test_a_story_job_names_the_skill_text_and_starts(self):
        for event, subject in (('plan-prompt', None), ('review-choice', None),
                               ('run-failed', {'story': '1', 'session': 'no-such-run'})):
            with self.subTest(event=event):
                calls = len(self.launch.calls)
                rec = self.begin(event, subject)
                self.assertIn(f'`{decidejob.skill_path()}`',
                              Path(rec['job']).read_text(encoding='utf-8'))
                self.assertEqual((rec['state'], len(self.launch.calls)), ('running', calls + 1))

    def test_a_missing_skill_text_starts_no_model_for_a_story_event(self):
        empty = Path(self.tmp.name) / 'no-plugin'
        empty.mkdir()
        for event, subject in (('plan-prompt', None), ('review-choice', None),
                               ('run-failed', {'story': '1', 'session': 'no-such-run'})):
            with self.subTest(event=event), \
                    mock.patch.object(decidejob, 'plugin_roots', lambda: [empty]):
                rec = self.begin(event, subject)
                self.assertEqual(self.launch.calls, [])
                self.assertFalse(Path(rec['job']).exists())
                self.assertEqual([(s['session'], s['problem']) for s in rec['starts']],
                                 [(None, 'no-skill')])
                self.assertEqual((rec['state'], rec['outcome'], rec['problem']),
                                 ('settled', 'gave-up', 'no-skill'))
                self.assertEqual(self.advance(rec)['starts'], rec['starts'])  # no retry

    def test_a_webhook_path_part_in_the_fixed_job_text_starts_the_model(self):
        self.config('notify_webhook_urls = https://ntfy.sh/autopilot\n')
        rec = self.begin()
        self.assertIn('autopilot', Path(rec['job']).read_text(encoding='utf-8'))
        self.assertEqual((rec['state'], len(self.launch.calls)), ('running', 1))

    def test_a_known_secret_in_the_event_text_starts_no_model(self):
        self.config('notify_webhook_urls = https://ntfy.sh/topic-s3cret-x\n')
        for where in ('text', 'subject'):
            with self.subTest(where=where):
                rec = self.begin(text='see topic-s3cret-x' if where == 'text' else TEXT,
                                 subject={'session': 'topic-s3cret-x', 'prompt': 'p1'}
                                 if where == 'subject' else None)
                self.assertFalse(Path(rec['job']).exists())
                self.assertEqual(rec['problem'], 'secret')
        self.assertEqual(self.launch.calls, [])

    def test_a_start_with_no_cli_gives_the_driver_question_at_once(self):
        self.programs.clear()
        rec = self.begin()
        self.assertEqual(self.launch.calls, [])
        self.assertEqual([(s['session'], s['problem']) for s in rec['starts']],
                         [(None, 'no-cli')])
        question = self.assert_gave_up(rec, 'no-cli')
        self.assertEqual((question['decision'], question['kind'], question['options'],
                          question['recommend']['choice']),
                         ('recovery', 'choice', decide.OPTIONS, 1))
        self.assertEqual(question['question'], (
            f"The decision model found no answer for decision {rec['ref']} (event plan-prompt)."
            ' Stop the story, or try the decision again?'))
        self.assertEqual(self.advance(rec)['starts'], rec['starts'])  # no retry
        self.assertEqual(len(self.driver_questions()), 1)

    def test_the_question_names_the_story(self):
        self.programs.clear()
        rec = self.begin('merge-conflict', {'story': '2'})
        self.assertIn(f"decision {rec['ref']} (event merge-conflict, story 2)",
                      self.assert_gave_up(rec, 'no-cli')['question'])

    def test_the_question_does_not_name_the_virtual_story(self):
        self.programs.clear()
        rec = self.begin('run-failed', {'story': simplestory.SIMPLE_ID, 'session': 's1'})
        self.assertIn(f"decision {rec['ref']} (event run-failed). Stop",
                      self.assert_gave_up(rec, 'no-cli')['question'])

    def test_the_flow_budget(self):
        old = decide.decisions_dir(self.flow) / 'd1'
        common.write_json(old / 'decision.json', {
            'id': 'd1', 'flow': self.flow, 'state': 'settled',
            'starts': [{'session': f's{n}'} for n in range(decidejob.MAX_FLOW_STARTS)]})
        rec = self.begin()
        self.assertEqual((rec['id'], rec['starts']), ('d2', []))
        self.assertEqual(self.launch.calls, [])
        self.assert_gave_up(rec, 'budget')

    def test_the_flow_budget_stops_the_retry(self):
        old = decide.decisions_dir(self.flow) / 'd1'
        common.write_json(old / 'decision.json', {
            'id': 'd1', 'flow': self.flow, 'state': 'settled',
            'starts': [{'session': f's{n}'} for n in range(decidejob.MAX_FLOW_STARTS - 1)]})
        rec = self.begin()
        self.end(rec)
        rec = self.advance(rec)
        self.assertEqual(len(self.launch.calls), 1)
        self.assert_gave_up(rec, 'budget')

    def test_a_flow_that_becomes_done_before_the_launch_gets_none(self):
        real, calls = decide.flow_quiet, []

        def quiet(flow):  # the second check: the flow is done now
            calls.append(flow)
            if len(calls) == 2:
                self.edit_flow_json(self.flow, state='done')
            return real(flow)
        with mock.patch.object(decide, 'flow_quiet', quiet):
            rec = self.begin()
        self.assertEqual(self.launch.calls, [])
        self.assertEqual(self.flow_json(self.flow)['state'], 'done')  # not reopened
        self.assert_gave_up(rec, 'quiet', asked=False)
        self.assertEqual(flows.flow_questions(self.flow), [])

    def test_a_flow_that_becomes_done_before_the_retry_launch_gets_none(self):
        rec = self.begin()
        self.end(rec)
        real, calls = decide.flow_quiet, []

        def quiet(flow):  # the check of the retry passes, the one before its launch does not
            calls.append(flow)
            if len(calls) == 2:
                self.edit_flow_json(self.flow, state='done')
            return real(flow)
        with mock.patch.object(decide, 'flow_quiet', quiet):
            rec = self.advance(rec)
        self.assertEqual(len(self.launch.calls), 1)
        self.assertEqual(self.flow_json(self.flow)['state'], 'done')
        self.assertEqual(rec['starts'][-1]['problem'], 'quiet')
        self.assert_gave_up(rec, 'quiet', asked=False)
        self.assertEqual(flows.flow_questions(self.flow), [])


class Folder(DecisionCase):
    """decide.folder_of: the subject session, the story worktree, the flow repository."""

    def other_repo(self, name):
        path = Path(self.tmp.name) / name
        path.mkdir()
        git(path, 'init', '-q')
        return path.resolve()

    def test_the_order_of_the_folders(self):
        session_repo, worktree = self.other_repo('session-repo'), self.other_repo('worktree')
        self.make_session(self.flow, 's-plan', repo=str(session_repo))
        self.make_session('other-flow', 's-other', repo=str(session_repo))
        self.edit_flow_json(self.flow, steps={'2': {'worktree': str(worktree)}})
        sub = worktree / 'sub'
        sub.mkdir()
        cases = (({'session': 's-plan', 'story': '2'}, session_repo),
                 ({'session': 's-other', 'story': '2'}, worktree),  # not a session of the flow
                 ({'story': '2'}, worktree),
                 ({'story': '9'}, self.repo.resolve()),
                 ({}, self.repo.resolve()))
        for subject, wanted in cases:
            with self.subTest(subject=subject):
                self.assertEqual(decide.folder_of(self.flow, subject), str(wanted))
        self.edit_flow_json(self.flow, steps={'2': {'worktree': str(sub)}})  # no Git root
        self.assertEqual(decide.folder_of(self.flow, {'story': '2'}), str(self.repo.resolve()))

    def test_the_folder_of_a_simple_flow(self):
        """Story 15: the repository before the run, then the worktree of the run."""
        subject, repo = {'story': simplestory.SIMPLE_ID}, str(self.repo.resolve())
        self.assertEqual(decide.folder_of(self.flow, subject), repo)
        run = self.other_repo('run')
        self.edit_flow_json(self.flow, run={'path': str(run), 'branch': 'b', 'base': 'master'})
        self.assertEqual(decide.folder_of(self.flow, subject), str(run))
        self.make_session(self.flow, 's-run', repo=repo)  # the folder of its session comes first
        self.assertEqual(decide.folder_of(self.flow, dict(subject, session='s-run')), repo)
        shutil.rmtree(run)
        self.assertEqual(decide.folder_of(self.flow, subject), repo)
        self.edit_flow_json(self.flow, kind='complex')  # an epic has no such story
        self.assertEqual(decide.folder_of(self.flow, subject), repo)

    def test_the_model_starts_in_the_worktree_and_the_folder_comes_back(self):
        worktree = self.other_repo('worktree')
        self.edit_flow_json(self.flow, steps={'2': {'worktree': str(worktree)}})
        before = os.getcwd()
        self.begin('run-failed', {'story': '2', 'session': 'no-such-session'})
        self.assertEqual(Path(self.launch.calls[0]['cwd']), worktree)
        self.assertEqual(os.getcwd(), before)

    def test_no_git_root_gives_no_folder_the_question_and_no_retry(self):
        plain = Path(self.tmp.name) / 'plain'
        plain.mkdir()
        self.edit_flow_json(self.flow, repo=str(plain))
        rec = self.begin()
        self.assertEqual(self.launch.calls, [])
        self.assertEqual([(s['session'], s['problem']) for s in rec['starts']],
                         [(None, 'no-folder')])
        self.assert_gave_up(rec, 'no-folder')
        self.assertEqual(self.advance(rec)['starts'], rec['starts'])

    def test_a_failed_launch_counts_as_a_start_and_the_folder_comes_back(self):
        before = os.getcwd()
        self.launch.fail.append(died('the supervisor exited before it started the runner'))
        rec = self.begin()
        self.assertEqual(os.getcwd(), before)
        self.assertEqual([s['problem'] for s in rec['starts']], ['launch', None])
        self.assertEqual(rec['starts'][0]['detail'],
                         'the supervisor exited before it started the runner')
        self.assertEqual([c['sid'] for c in self.launch.calls],
                         [s['session'] for s in rec['starts']])
        self.assertEqual(rec['state'], 'running')

    def test_a_busy_lock_keeps_the_start_and_launches_the_same_id_again(self):
        self.launch.fail.append(common.LockTimeout('busy'))
        rec = self.begin()
        self.assertEqual((rec['state'], len(rec['starts'])), ('starting', 1))
        rec = self.advance(rec)
        self.assertEqual(rec['state'], 'running')
        self.assertEqual([c['sid'] for c in self.launch.calls], [rec['session']] * 2)


class Rights(DecisionCase):
    """The rights of the model: the ones of a ralphex agent, never wider (open question 17)."""

    def test_claude_rights(self):
        cases = (
            ('exec claude --doc=a.md --doc "b c.md" -- --dangerously-skip-permissions '
             '--output-format stream-json --verbose', ['--dangerously-skip-permissions']),
            ('--permission-mode acceptEdits --verbose', ['--permission-mode', 'acceptEdits']),
            ('--permission-mode=acceptEdits', ['--permission-mode', 'acceptEdits']),
            ('--dangerously-skip-permissions --permission-mode plan',
             ['--dangerously-skip-permissions', '--permission-mode', 'plan']),
            ('exec claude --doc=--dangerously-skip-permissions -- --verbose', []),
            ('--output-format stream-json --verbose', []),
            ('', []), (None, []))
        for value, wanted in cases:
            with self.subTest(claude_args=value):
                self.assertEqual(decide.claude_rights(value), wanted)

    def test_a_router_style_claude_args_gives_only_the_permission_flag(self):
        self.config('claude_args = exec claude --doc=docs/a.md -- '
                    '--dangerously-skip-permissions --output-format stream-json --verbose\n')
        self.begin()
        command = self.launch.calls[0]['extra']['command']
        self.assertEqual(command['cli_args'], ['--dangerously-skip-permissions'])
        self.assertIn('--dangerously-skip-permissions', command['argv'])
        self.assertFalse([a for a in command['argv'] if 'doc' in a or a == '--verbose'])
        self.assertEqual((command['executor'], command['runner_command']), ('claude', 'claude'))

    def test_a_claude_args_with_no_permission_flag_adds_none(self):
        self.config('claude_args = --output-format stream-json --verbose\n')
        self.begin()
        command = self.launch.calls[0]['extra']['command']
        self.assertEqual(command['cli_args'], [])
        self.assertFalse([a for a in command['argv'] if a.startswith('--')
                          and a != '--add-dir'])

    def test_codex_with_an_unset_sandbox_gets_full_access(self):
        self.config('executor = codex\n')
        rec = self.begin()
        argv = self.launch.calls[0]['extra']['command']['argv']
        out = decide.result_file(self.flow, rec['id']).parent
        self.assertEqual(argv, ['/opt/fake/bin/codex', 'exec', '--sandbox', 'danger-full-access',
                                '--add-dir', str(out), '--',
                                decidejob.prompt_for(rec['job'])])
        self.assertEqual(self.launch.calls[0]['extra']['command']['executor'], 'codex')

    def test_codex_with_a_set_sandbox_keeps_it(self):
        self.config('executor = codex\ncodex_sandbox = workspace-write\n')
        self.begin()
        argv = self.launch.calls[0]['extra']['command']['argv']
        self.assertEqual(argv[2:4], ['--sandbox', 'workspace-write'])

    def test_a_read_only_codex_sandbox_is_a_failed_start_with_no_retry(self):
        self.config('executor = codex\ncodex_sandbox = read-only\n')
        rec = self.begin()
        self.assertEqual(self.launch.calls, [])
        self.assertEqual([(s['session'], s['problem']) for s in rec['starts']],
                         [(None, 'sandbox')])
        self.assert_gave_up(rec, 'sandbox')
        self.assertEqual(self.advance(rec)['starts'], rec['starts'])

    def test_find_program_never_takes_a_file_of_the_repository(self):
        outside = Path(self.tmp.name) / 'tools'
        paths = []
        for folder in (self.repo / 'bin', outside):
            folder.mkdir()
            paths.append(python_tool(folder / 'claude', 'pass\n'))  # claude.cmd on Windows
        with mock.patch.dict(os.environ, {'PATH': str(self.repo / 'bin')}):
            self.assertIsNone(FIND_PROGRAM('claude', str(self.repo)))
        with mock.patch.dict(os.environ, {
                'PATH': os.pathsep.join([str(self.repo / 'bin'), str(outside)])}):
            # Windows matches PATHEXT case-insensitively (claude.CMD == claude.cmd).
            self.assertEqual(os.path.normcase(FIND_PROGRAM('claude', str(self.repo))),
                             os.path.normcase(str(paths[1])))


class Advance(DecisionCase):
    """decide.advance: the result, the retry and the driver question."""

    def test_a_live_session_is_running_and_a_lost_one_is_lost(self):
        rec = self.begin()
        self.assertEqual(self.advance(rec)['state'], 'running')
        sdir = self.folder(rec['session'])
        common.write_json(sdir / 'state.json', dict(common.read_json(sdir / 'state.json'),
                                                    pid=dead_pid()))
        rec = self.advance(rec)
        self.assertEqual((rec['state'], rec['fix']), ('lost', f"AP resume {rec['session']}"))

    def test_advance_follows_the_resumed_session(self):
        rec = self.begin()
        first = rec['session']
        self.end(rec, status='stopped')
        self.make_session(self.flow, '29991231-000000-decide-beef', kind='decide',
                          target=rec['ref'], decision=rec['ref'], restore_from=first,
                          created=common.now() + 5)
        rec = self.advance(rec)
        self.assertEqual((rec['state'], rec['session']),
                         ('running', '29991231-000000-decide-beef'))
        self.end(rec, result={'outcome': 'asked', 'summary': 'asked the user',
                              'qid': f'{self.flow}.q1'})
        with mock.patch.object(decidecheck, 'check', return_value=(True, None)):
            rec = self.advance(rec)
        self.assertEqual((rec['state'], rec['outcome'], len(rec['starts'])),
                         ('settled', 'asked', 1))

    def test_each_outcome_gets_recorded(self):
        cases = (('plan-prompt', {'session': 's', 'prompt': 'p'}, 'answered', None),
                 ('plan-prompt', {'session': 's', 'prompt': 'p'}, 'asked', 'f.q3'),
                 ('design-format', {'file': 'docs/designs/x.md'}, 'fixed', None),
                 ('merge-conflict', {'story': '2'}, 'fixed', None))
        for event, subject, outcome, qid in cases:
            with self.subTest(event=event, outcome=outcome):
                rec = self.begin(event, subject)
                result = {'outcome': outcome, 'summary': f'the model {outcome} it',
                          **({'qid': qid} if qid else {})}
                self.end(rec, result=result)
                with mock.patch.object(decidecheck, 'check', return_value=(True, None)):
                    rec = self.advance(rec)
                self.assertEqual((rec['state'], rec['outcome'], rec['qid'], rec['check']),
                                 ('settled', outcome, qid, 'ok'))
                self.assertEqual(rec['summary'], f'the model {outcome} it')
                self.assertIn(f'the model {outcome} it',
                              [e['text'] for e in self.flow_log('decision-model')])
        self.assertEqual(self.driver_questions(), [])

    def test_an_outcome_that_the_event_does_not_allow_gives_up_with_no_retry(self):
        rec = self.begin()
        self.end(rec, result={'outcome': 'fixed', 'summary': 'fixed it'})
        rec = self.advance(rec)
        self.assertEqual((rec['check'], len(rec['starts'])), ('outcome', 1))
        self.assert_gave_up(rec, 'outcome')

    def test_a_missing_result_gets_one_retry_with_the_same_job_and_then_the_question(self):
        rec = self.begin()
        job = Path(rec['job']).read_bytes()
        self.end(rec)
        rec = self.advance(rec)
        self.assertEqual((rec['state'], len(rec['starts']), rec['starts'][0]['problem']),
                         ('running', 2, 'no-result'))
        first, second = self.launch.calls
        self.assertNotEqual(first['sid'], second['sid'])
        self.assertEqual(first['extra'], second['extra'])  # the same argv and job file
        self.assertEqual(Path(rec['job']).read_bytes(), job)
        self.assertEqual(self.driver_questions(), [])
        self.end(rec)
        rec = self.advance(rec)
        question = self.assert_gave_up(rec, 'no-result')
        self.assertEqual(len(self.launch.calls), 2)
        self.assertNotIn('EVENT-TEXT', json.dumps(question))

    def model_question(self, rec):
        """A free question that the model of rec adds, as its job tells it."""
        return questions.add(self.flow, f"decision-{rec['ref']}", 'Which store?',
                             'the model asks', decide.QUESTION_KEY, options=['A', 'B'],
                             kind='choice', recommend=1)['qid']

    def open_questions(self):
        return [q['qid'] for q in flows.flow_questions(self.flow) if flows.unanswered(q)]

    def test_a_retry_cancels_the_question_of_the_first_start(self):
        rec = self.begin()
        first = self.model_question(rec)
        self.end(rec, result={'outcome': 'asked', 'summary': 'asked', 'qid': 'bad id'})
        rec = self.advance(rec)
        self.assertEqual((rec['state'], len(rec['starts'])), ('running', 2))
        self.assertEqual(self.open_questions(), [])
        second = self.model_question(rec)
        self.assertNotEqual(first, second)
        self.assertEqual(self.open_questions(), [second])

    def test_a_decision_that_gives_up_cancels_the_model_question(self):
        rec = self.begin()
        self.end(rec)
        rec = self.advance(rec)
        self.model_question(rec)
        self.end(rec, result={'outcome': 'gave-up', 'summary': 'no idea'})
        question = self.assert_gave_up(self.advance(rec), 'gave-up')
        self.assertEqual(self.open_questions(), [question['qid']])

    def test_a_wrong_result_is_removed_before_the_retry(self):
        rec = self.begin()
        self.end(rec, result='{"outcome": "answered"')
        rec = self.advance(rec)
        self.assertEqual(rec['starts'][0]['problem'], 'not-json')
        self.assertFalse(decide.result_file(self.flow, rec['id']).exists())
        self.end(rec, result={'outcome': 'gave-up', 'summary': 'no idea'})
        rec = self.advance(rec)
        self.assertEqual(rec['starts'][1]['problem'], 'gave-up')
        self.assert_gave_up(rec, 'gave-up')
        self.assertIn('no idea', [e['text'] for e in self.flow_log('decision-model')])

    def test_a_retry_makes_the_result_folder_again(self):
        rec = self.begin()
        out = decide.result_file(self.flow, rec['id']).parent
        out.rmdir()  # a restore from the mirror brings back the files only
        self.end(rec)
        rec = self.advance(rec)
        self.assertEqual((rec['state'], len(rec['starts'])), ('running', 2))
        self.assertTrue(out.is_dir())

    def test_a_failed_session_with_no_result_retries(self):
        rec = self.begin()
        self.end(rec, status='failed')
        rec = self.advance(rec)
        self.assertEqual((rec['starts'][0]['problem'], len(self.launch.calls)),
                         ('session-failed', 2))

    def test_a_changed_job_file_gets_no_retry(self):
        rec = self.begin()
        Path(rec['job']).write_text('another job', encoding='utf-8')
        self.end(rec)
        self.assert_gave_up(self.advance(rec), 'job-changed')
        self.assertEqual(len(self.launch.calls), 1)

    def test_a_summary_with_a_secret_is_not_kept(self):
        rec = self.begin()
        self.end(rec, result={'outcome': 'gave-up',
                              'summary': 'it needs --api-key sk-live-0123456789abcdef'})
        rec = self.advance(rec)
        self.assertNotIn('sk-live', json.dumps([rec, common.read_jsonl(
            common.flow_dir(self.flow) / 'decisions.jsonl')]))

    def test_one_driver_question_only(self):
        self.programs.clear()
        rec = self.begin()
        for _ in range(2):
            self.advance(rec)
        self.assertEqual(len(self.driver_questions()), 1)
        record = common.read_json(Path(rec['job']).parent / 'decision.json')
        record['state'] = 'asking'  # a kill came after the question and before the record
        common.write_json(Path(rec['job']).parent / 'decision.json', record)
        self.assertEqual(self.advance(rec)['state'], 'settled')
        self.assertEqual(len(self.driver_questions()), 1)

    def test_a_flow_that_becomes_done_before_the_driver_question_gets_none(self):
        rec = self.begin()
        self.end(rec)
        rec = self.advance(rec)
        self.edit_flow_json(self.flow, state='done')
        self.end(rec)
        rec = self.advance(rec)
        self.assert_gave_up(rec, 'no-result', asked=False)
        self.assertEqual(self.flow_json(self.flow)['state'], 'done')
        self.assertEqual(flows.flow_questions(self.flow), [])

    def test_a_kill_after_a_failed_launch_starts_the_retry_once(self):
        rec = self.begin()
        record = decide.read_record(self.flow, rec['id'])
        record['starts'][-1]['problem'] = 'launch'  # saved; a kill came before the retry
        decide.save(record)
        rec = self.advance(rec)
        self.assertEqual((rec['state'], len(rec['starts'])), ('running', 2))
        self.assertEqual(self.advance(rec)['state'], 'running')
        self.assertEqual(len(self.launch.calls), 2)

    def test_a_kill_inside_the_launch_starts_the_same_id_again(self):
        rec = self.begin()
        sdir = self.folder(rec['session'])
        common.write_json(sdir / 'state.json', dict(common.read_json(sdir / 'state.json'),
                                                    status='starting', pid=None))
        rec = self.advance(rec)
        self.assertEqual([c['sid'] for c in self.launch.calls], [rec['session']] * 2)
        self.assertEqual((rec['state'], len(rec['starts'])), ('running', 1))

    def test_a_missing_session_asks_the_mirror_before_the_launch(self):
        self.launch.fail.append(common.LockTimeout('busy'))
        rec = self.begin()
        with mock.patch.object(common, 'on_missing') as missing:
            rec = self.advance(rec)
        missing.assert_any_call(self.folder(rec['session']))
        self.assertEqual(rec['state'], 'running')

    def test_a_lost_record_asks_the_mirror(self):
        with mock.patch.object(common, 'on_missing') as missing, \
                self.assertRaises(decide.DecisionError):
            decide.advance(f'{self.flow}.d9')
        missing.assert_called_once_with(common.flow_dir(self.flow))

    def test_a_session_that_the_user_stopped_gets_no_retry(self):
        rec = self.begin()
        self.end(rec, status='stopped')
        self.assert_gave_up(self.advance(rec), 'session-stopped')
        self.assertEqual(len(self.launch.calls), 1)

    def test_a_result_that_cannot_be_read_or_removed_gives_up(self):
        rec = self.begin()
        decide.result_file(self.flow, rec['id']).mkdir()
        self.end(rec)
        self.assert_gave_up(self.advance(rec), 'unreadable')
        self.assertEqual(len(self.launch.calls), 1)

    @unittest.skipIf(sys.platform == 'win32', 'a link needs rights on Windows')
    def test_a_result_that_is_a_link_is_not_followed(self):
        rec = self.begin()
        target = self.state / 'elsewhere.json'
        target.write_text(json.dumps({'outcome': 'answered', 'summary': 'done'}),
                          encoding='utf-8')
        decide.result_file(self.flow, rec['id']).symlink_to(target)
        self.end(rec)
        rec = self.advance(rec)
        self.assertEqual(rec['starts'][0]['problem'], 'unreadable')

    def test_a_large_result_is_read_only_to_the_limit(self):
        rec = self.begin()
        path = decide.result_file(self.flow, rec['id'])
        path.write_bytes(b' ' * (decidejob.RESULT_BYTES * 50))
        self.assertEqual(len(decidejob.read_plain(path)), decidejob.RESULT_BYTES + 1)
        self.end(rec)
        self.assertEqual(self.advance(rec)['starts'][0]['problem'], 'size')

    def test_a_refused_driver_question_settles_with_none(self):
        self.programs.clear()
        with mock.patch.object(questions, 'add', side_effect=questions.QuestionError('no')):
            rec = self.begin()
        self.assertEqual((rec['state'], rec['driver_question']), ('settled', None))
        self.assertIn('QuestionError', [e.get('reason') for e in self.flow_log('autopilot')])

    def test_a_kill_before_the_first_launch_settles_as_interrupted(self):
        rec = decide.new_record(self.flow, 'plan-prompt', {'session': 's', 'prompt': 'p'}, 60)
        self.assert_gave_up(self.advance(rec), 'interrupted')
        self.assertEqual(self.launch.calls, [])

    def test_a_bad_ref_is_refused(self):
        for ref in ('', 'd1', f'{self.flow}.q1', f'{self.flow}.d9'):
            with self.subTest(ref=ref), self.assertRaises(decide.DecisionError):
                decide.advance(ref)


PR = 'https://github.com/o/r/pull/7'
EPIC_FILE = 'docs/designs/20261209-epic.md'
PLAN_FILE = 'docs/plans/20261209-story.md'
OPEN_PLAN = '# Plan: story\n\n### Task 1: first\n- [ ] a\n- [ ] run the tests\n'
# a gh that prints the answer file, or fails for the answer `error` (the lookup gives None)
FAKE_GH = '''\
import os, sys
from pathlib import Path
answer = Path(os.environ['FAKE_CI_ANSWER']).read_text()
if answer == 'error':
    sys.exit(1)
print(answer)
'''


def ci_checks(conclusion):
    """The `gh pr view` answer of an open request with one finished check."""
    return json.dumps({'state': 'OPEN', 'statusCheckRollup': [
        {'status': 'COMPLETED', 'conclusion': conclusion}]})


class Checks(DecisionCase):
    """decidecheck: each outcome against the real state, through decide.advance."""

    def outcome(self, event, subject, outcome, qid=None, then=None):
        """The decision after one start whose model wrote outcome; then() changes the real
        state while the model runs."""
        rec = self.begin(event, subject)
        if then:
            then()
        self.end(rec, result={'outcome': outcome, 'summary': f'{outcome} by the model',
                              **({'qid': qid} if qid else {})})
        return self.advance(rec)

    def assert_kept(self, rec, outcome):
        self.assertEqual((rec['state'], rec['outcome'], rec['check'], rec['problem']),
                         ('settled', outcome, 'ok', None))

    def assert_failed(self, rec, reason, asked=True):
        """A failed check: `gave-up` with the reason class in the record and the flow log, no
        retry, and the driver question (asked False: the state refuted a fix, no question)."""
        self.assertEqual((rec['state'], rec['outcome'], rec['problem'], rec['check']),
                         ('settled', 'gave-up', reason, reason))
        self.assertEqual(len(rec['starts']), 1)
        self.assertEqual(bool(rec['driver_question']), asked)
        settled = [e for e in self.flow_log('autopilot')
                   if e.get('decision') == rec['ref'] and e.get('kind') == 'decision']
        self.assertEqual(settled[-1]['reason'], reason)

    def session(self, name, **fields):
        """A session of the flow in the repository, written by hand."""
        return self.make_session(self.flow, name, created=common.now(), **fields)

    def test_the_table_has_one_check_for_each_allowed_pair(self):
        allowed = {(event, outcome) for event, spec in decidejob.EVENTS.items()
                   for outcome in spec.outcomes}
        self.assertEqual(set(decidecheck.CHECKS), allowed)
        for event in ('ci-failed', 'merge-conflict'):  # Story 12: a fix or a question, no answer
            with self.subTest(event=event):
                self.assertEqual({outcome for name, outcome in allowed if name == event},
                                 {'fixed', 'asked'})
                self.assertEqual(decidecheck.check({'event': event, 'flow': self.flow},
                                                   {'outcome': 'answered'}), (False, 'outcome'))
        rec = {'event': 'design-format', 'flow': self.flow, 'subject': {'file': EPIC_FILE}}
        for outcome in ('answered', 'gave-up'):
            with self.subTest(outcome=outcome):
                self.assertEqual(decidecheck.check(rec, {'outcome': outcome}),
                                 (False, 'outcome'))

    def waiting(self, name='20261209-100000-plan-a1a1'):
        """A plan session of the flow that waits on its prompt 5."""
        sdir = self.session(name, kind='plan')
        st = common.read_json(sdir / 'state.json')
        common.write_json(sdir / 'state.json', dict(st, status='waiting', waiting={
            'id': 5, 'kind': 'yesno', 'question': 'Go on?'}))
        return sdir

    def test_answered_with_an_open_prompt_gives_up(self):
        sdir = self.waiting()
        rec = self.outcome('plan-prompt', {'session': sdir.name, 'prompt': '5'}, 'answered')
        self.assert_failed(rec, 'prompt-open')

    def test_answered_with_a_prompt_open_in_the_resumed_session_gives_up(self):
        old = self.session('20261209-090000-plan-a0a0', kind='plan', status='stopped')
        self.waiting('20261209-100000-plan-a1a1')
        meta = common.read_json(self.folder('20261209-100000-plan-a1a1') / 'session.json')
        common.write_json(self.folder('20261209-100000-plan-a1a1') / 'session.json',
                          dict(meta, restore_from=old.name, created=common.now() + 5))
        rec = self.outcome('plan-prompt', {'session': old.name, 'prompt': '5'}, 'answered')
        self.assert_failed(rec, 'prompt-open')

    def test_answered_with_a_closed_prompt_is_kept(self):
        sdir = self.waiting()

        def answer():
            st = common.read_json(sdir / 'state.json')
            common.write_json(sdir / 'state.json', dict(st, status='running', waiting=None))
        rec = self.outcome('review-choice', {'session': sdir.name, 'prompt': '5'}, 'answered',
                           then=answer)
        self.assert_kept(rec, 'answered')

    def test_answered_by_a_failed_or_unknown_session_gives_up(self):
        sdir = self.session('20261209-100000-plan-a1a1', kind='plan', status='failed')
        cases = ((sdir.name, 'session-failed'), ('20261209-100000-plan-none', 'session'))
        for sid, reason in cases:
            with self.subTest(reason=reason):
                rec = self.outcome('design-prompt', {'session': sid, 'prompt': '5'}, 'answered')
                self.assert_failed(rec, reason)

    def test_fixed_design_format(self):
        self.write(EPIC_FILE, '# notes\n')
        rec = self.outcome('design-format', {'file': EPIC_FILE}, 'fixed')
        self.assert_failed(rec, 'design')
        rec = self.outcome('design-format', {'file': EPIC_FILE}, 'fixed',
                           then=lambda: self.write(EPIC_FILE, COMPLETE))
        self.assert_kept(rec, 'fixed')

    def test_fixed_run_failed(self):
        old = self.session('20261209-100000-run-b1b1', kind='run', step='2', status='failed')
        subject = {'story': '2', 'session': old.name}
        # an older run of the story, and a newer run of another story, do not count
        self.make_session(self.flow, '20261209-090000-run-b0b0', kind='run', step='2',
                          created=common.now() - 600)
        self.session('20261209-100100-run-c1c1', kind='run', step='3')
        self.assert_failed(self.outcome('run-failed', subject, 'fixed'), 'no-run')
        for name, status, pid in (('20261209-100200-run-d1d1', 'running', None),
                                  ('20261209-100300-run-d2d2', 'done', dead_pid())):
            with self.subTest(status=status):
                rec = self.outcome('run-failed', subject, 'fixed', then=lambda: self.session(
                    name, kind='run', step='2', status=status, pid=pid))
                self.assert_kept(rec, 'fixed')

    def test_fixed_run_failed_of_a_simple_flow(self):
        """Story 15: its runs have no `step`."""
        old = self.session('20261209-100000-run-b1b1', kind='run', status='failed')
        subject = {'story': simplestory.SIMPLE_ID, 'session': old.name}
        self.make_session(self.flow, '20261209-090000-run-b0b0', kind='run',
                          created=common.now() - 600)
        self.session('20261209-100100-plan-c1c1', kind='plan')
        self.session('20261209-100100-run-c1c1', kind='run', step='2')
        rec = self.outcome('run-failed', subject, 'fixed')
        self.assertEqual((rec['story'], rec['subject'], rec['folder']),
                         ('simple', subject, str(self.repo.resolve())))
        self.assertIn('- story: simple\n', Path(rec['job']).read_text(encoding='utf-8'))
        self.assert_failed(rec, 'no-run')
        rec = self.outcome('run-failed', subject, 'fixed', then=lambda: self.session(
            '20261209-100200-run-d1d1', kind='run'))
        self.assert_kept(rec, 'fixed')

    def test_a_lost_newer_run_does_not_fix_the_failed_run(self):
        old = self.session('20261209-100000-run-b1b1', kind='run', step='2', status='failed')
        rec = self.outcome('run-failed', {'story': '2', 'session': old.name}, 'fixed',
                           then=lambda: self.session('20261209-100500-run-e1e1', kind='run',
                                                     step='2', pid=dead_pid()))
        self.assert_failed(rec, 'no-run')

    def test_a_failed_run_of_an_unknown_session_is_not_fixed_by_any_run(self):
        # no session.json of the subject: each run of the story would look newer
        rec = self.outcome('run-failed', {'story': '2', 'session': '20261209-100000-run-none'},
                           'fixed', then=lambda: self.session('20261209-100500-run-e1e1',
                                                              kind='run', step='2',
                                                              status='done', pid=dead_pid()))
        self.assert_failed(rec, 'session')

    def test_the_story_id_of_a_subject_is_the_one_of_the_design(self):
        for given in ('2', 'Story 2', ' story 2 '):
            with self.subTest(given=given):
                subject = decide.subject_of('run-failed', {'story': given, 'session': 's'})
                self.assertEqual(subject['story'], '2')

    def fake_gh(self):
        """A fake `gh` on PATH that prints the text of the returned file ('error': it fails).
        The publish of story 2 is complete: its request and its commit are in flow.json."""
        self.edit_flow_json(self.flow, steps={'2': {'pr': PR, 'published_sha': 'sha-2'}})
        fakebin = Path(self.tmp.name) / 'ci-bin'
        fakebin.mkdir()
        python_tool(fakebin / 'gh', FAKE_GH)
        answer = Path(self.tmp.name) / 'ci-answer'
        patcher = mock.patch.dict(os.environ, {
            'PATH': f"{fakebin}{os.pathsep}{os.environ['PATH']}",
            'FAKE_CI_ANSWER': str(answer)})
        patcher.start()
        self.addCleanup(patcher.stop)
        return answer

    def test_ci_checks_that_are_not_final_keep_the_decision_checking(self):
        answer = self.fake_gh()
        subject = {'story': '2', 'pr': PR}
        for rows in ([{'status': 'IN_PROGRESS'}], []):  # the checks run; none started yet
            with self.subTest(rows=rows):
                answer.write_text(json.dumps({'state': 'OPEN', 'statusCheckRollup': rows}),
                                  encoding='utf-8')
                rec = self.outcome('ci-failed', subject, 'fixed')
                self.assertEqual((rec['state'], rec['check'], rec.get('outcome')),
                                 ('checking', 'pending', None))
                self.assertEqual(self.advance(rec)['state'], 'checking')
                answer.write_text(ci_checks('SUCCESS'), encoding='utf-8')
                with mock.patch.object(ciwait, 'POLL_S', 60):  # no second lookup in a minute
                    self.assertEqual(self.advance(rec)['state'], 'checking')
                rec = self.advance(self.check_due(rec))
                self.assert_kept(rec, 'fixed')
                self.assertEqual(len(rec['starts']), 1)
                notes = [e for e in self.flow_log('decision-model')
                         if e.get('decision') == rec['ref']]
                self.assertEqual(len(notes), 1)  # the summary is logged once

    def check_due(self, rec):
        """The last check of a `checking` decision is old: the next advance checks again."""
        flow, did = decide.parse_ref(rec['ref'])
        decide.save(dict(decide.read_record(flow, did), checked=0))
        return rec

    def model_ended_long_ago(self, rec, seconds):
        """Move the end of the newest start of the decision, and its last check, back by seconds."""
        flow, did = decide.parse_ref(rec['ref'])
        old = decide.read_record(flow, did)
        old['starts'][-1]['end'] -= seconds
        old['checked'] -= seconds
        decide.save(old)

    def test_ci_checks_that_stay_not_final_fail_after_the_wait(self):
        answer = self.fake_gh()
        subject = {'story': '2', 'pr': PR}
        queued = json.dumps({'state': 'OPEN', 'statusCheckRollup': [{'status': 'QUEUED'}]})
        for text, reason in ((queued, 'pending'), ('error', 'lookup')):
            with self.subTest(reason=reason):
                answer.write_text(text, encoding='utf-8')
                rec = self.outcome('ci-failed', subject, 'fixed')
                self.assertEqual((rec['state'], rec['check']), ('checking', reason))
                self.model_ended_long_ago(rec, decidejob.CHECK_WAIT_S + 1)
                # no check failed: the caller waits on, and its user gets no question
                self.assert_failed(self.advance(rec), reason, asked=False)

    def test_a_failed_lookup_or_early_failed_checks_keep_the_decision_checking(self):
        answer = self.fake_gh()
        subject = {'story': '2', 'pr': PR}
        # a lookup that failed once; failed checks right after the end can be those of the
        # head before the push of the model
        for text, reason in (('error', 'lookup'), (ci_checks('FAILURE'), 'pending')):
            with self.subTest(reason=reason), mock.patch.object(ciwait, 'POLL_S', 60):
                answer.write_text(text, encoding='utf-8')
                rec = self.outcome('ci-failed', subject, 'fixed')
                self.assertEqual((rec['state'], rec['check'], rec.get('outcome')),
                                 ('checking', reason, None))
                answer.write_text(ci_checks('SUCCESS'), encoding='utf-8')
                with mock.patch.object(ciwait, 'POLL_S', 60):  # no second lookup in a minute
                    self.assertEqual(self.advance(rec)['state'], 'checking')
                rec = self.advance(self.check_due(rec))
                self.assert_kept(rec, 'fixed')
                self.assertEqual(len(rec['starts']), 1)

    def test_fixed_ci_failed_with_a_fake_gh(self):
        answer = self.fake_gh()
        subject = {'story': '2', 'pr': PR}
        answer.write_text(ci_checks('SUCCESS'), encoding='utf-8')
        self.assert_kept(self.outcome('ci-failed', subject, 'fixed'), 'fixed')
        answer.write_text(ci_checks('FAILURE'), encoding='utf-8')
        with mock.patch.object(ciwait, 'POLL_S', 60):
            rec = self.outcome('ci-failed', subject, 'fixed')
            self.assertEqual(rec['check'], 'pending')
            self.model_ended_long_ago(rec, 61)  # now the failed checks are those of the fix
            self.assert_failed(self.advance(rec), 'checks', asked=False)

    def test_checks_of_a_fix_that_need_the_user_have_their_own_class(self):
        subject = {'story': '2', 'pr': PR}
        self.edit_flow_json(self.flow, steps={'2': {'pr': PR, 'published_sha': 'sha-2'}})
        for result in ('manual', 'closed'):  # no check failed, so the class is not `checks`
            with self.subTest(result=result), mock.patch.object(ciwait, 'POLL_S', 0), \
                    mock.patch.object(ciwait, 'look_up', return_value={'result': result}):
                self.assert_failed(self.outcome('ci-failed', subject, 'fixed'), result,
                                   asked=False)

    def test_fixed_merge_conflict(self):
        self.edit_flow_json(self.flow, steps={'2': {'state': 'blocked', 'conflicts': ['a.py']}})
        self.assert_failed(self.outcome('merge-conflict', {'story': '2'}, 'fixed'), 'no-merge',
                           asked=False)  # the fix cycle starts the next attempt
        rec = self.outcome('merge-conflict', {'story': '2'}, 'fixed',
                           then=lambda: self.edit_flow_json(self.flow, steps={
                               '2': {'state': 'done', 'merged_sha': 'abc123'}}))
        self.assert_kept(rec, 'fixed')

    def test_fixed_plan_change(self):
        self.write(PLAN_FILE, OPEN_PLAN)
        subject = {'story': '2', 'file': PLAN_FILE}
        rec = self.outcome('plan-change', subject, 'fixed')
        self.assert_failed(rec, 'unchanged')
        # the bytes of the file: Windows writes CRLF in text mode
        self.assertEqual(rec['file_sha'], hashlib.sha256(
            (self.repo / PLAN_FILE).read_bytes()).hexdigest())
        rec = self.outcome('plan-change', subject, 'fixed',
                           then=lambda: self.write(PLAN_FILE, '# notes, no tasks\n'))
        self.assert_failed(rec, 'plan')
        rec = self.outcome('plan-change', subject, 'fixed',
                           then=lambda: self.write(PLAN_FILE, OPEN_PLAN + '- [ ] b\n'))
        self.assert_kept(rec, 'fixed')

    def test_fixed_plan_change_of_a_simple_flow(self):
        """Story 15: the plan is in the checkout before the run, then in the worktree of the run."""
        self.write(PLAN_FILE, OPEN_PLAN)
        subject = {'story': simplestory.SIMPLE_ID, 'file': PLAN_FILE}
        rec = self.outcome('plan-change', subject, 'fixed')
        self.assert_failed(rec, 'unchanged')
        self.assertEqual((rec['folder'], rec['file_sha']), (
            str(self.repo.resolve()),
            hashlib.sha256((self.repo / PLAN_FILE).read_bytes()).hexdigest()))
        rec = self.outcome('plan-change', subject, 'fixed',
                           then=lambda: self.write(PLAN_FILE, OPEN_PLAN + '- [ ] b\n'))
        self.assert_kept(rec, 'fixed')
        run = (Path(self.tmp.name) / 'run').resolve()
        (run / PLAN_FILE).parent.mkdir(parents=True)
        git(run, 'init', '-q')
        (run / PLAN_FILE).write_text(OPEN_PLAN, encoding='utf-8')
        self.edit_flow_json(self.flow, run={'path': str(run), 'branch': 'b', 'base': 'master'})
        rec = self.outcome('plan-change', subject, 'fixed',  # the file of the checkout: no change
                           then=lambda: self.write(PLAN_FILE, OPEN_PLAN + '- [ ] c\n'))
        self.assert_failed(rec, 'unchanged')
        rec = self.outcome('plan-change', subject, 'fixed', then=lambda: (
            run / PLAN_FILE).write_text(OPEN_PLAN + '- [ ] c\n', encoding='utf-8'))
        self.assertEqual(rec['folder'], str(run))
        self.assert_kept(rec, 'fixed')

    def add_question(self, **kw):
        return questions.add(self.flow, 'worker', 'Which store?', 'the runner asks',
                             'recovery', **kw)['qid']

    def test_asked_with_an_open_new_question_is_kept(self):
        qid = []
        rec = self.outcome('merge-conflict', {'story': '2'}, 'asked', qid=f'{self.flow}.q1',
                           then=lambda: qid.append(self.add_question(
                               options=['A', 'B'], kind='choice', recommend=1)))
        self.assertEqual(qid, [f'{self.flow}.q1'])
        self.assert_kept(rec, 'asked')
        self.assertEqual(rec['qid'], qid[0])

    def test_asked_with_no_recommendation_gives_up(self):
        rec = self.outcome('plan-prompt', {'session': 's', 'prompt': 'p'}, 'asked',
                           qid=f'{self.flow}.q1', then=lambda: self.add_question())
        self.assert_failed(rec, 'no-recommendation')

    def test_asked_with_a_closed_question_gives_up(self):
        def ask_and_answer():
            questions.answer(self.add_question(options=['A', 'B'], kind='choice',
                                               recommend=1), choice=2)
        rec = self.outcome('plan-prompt', {'session': 's', 'prompt': 'p'}, 'asked',
                           qid=f'{self.flow}.q1', then=ask_and_answer)
        self.assert_failed(rec, 'question-closed')

    def test_asked_with_an_unknown_or_old_question_gives_up(self):
        old = self.add_question(options=['A', 'B'], kind='choice', recommend=1)
        path = common.flow_dir(self.flow) / 'questions' / 'q1.json'
        common.write_json(path, dict(common.read_json(path), created=1.0))
        for qid, reason in (('other-flow.q1', 'question'), (f'{self.flow}.q99', 'question'),
                            (old, 'question-old')):
            with self.subTest(qid=qid):
                rec = self.outcome('design-format', {'file': EPIC_FILE}, 'asked', qid=qid)
                self.assert_failed(rec, reason)

    def test_a_state_that_cannot_be_read_gives_up(self):
        rec = self.begin('plan-change', {'story': '2', 'file': PLAN_FILE})
        self.end(rec, result={'outcome': 'fixed', 'summary': 'fixed'})
        with mock.patch.object(decidecheck, 'file_sha', side_effect=OSError('gone')):
            rec = self.advance(rec)
        self.assert_failed(rec, 'unreadable')


class DebugCommands(DecisionCase):
    """AP decide start, AP decide wait and AP decide show (decidecli), with the launch patched."""

    def run_cli(self, *argv):
        """(exit code, the JSON lines of the output) of the driver command argv."""
        out, code = io.StringIO(), 0
        with contextlib.redirect_stdout(out):
            try:
                cli.main(list(argv))
            except SystemExit as exc:
                code = exc.code
        return code, [json.loads(line) for line in out.getvalue().splitlines()]

    def text_file(self, text=TEXT):
        path = Path(self.tmp.name) / 'event.txt'
        path.write_text(text, encoding='utf-8')
        return str(path)

    def start_cli(self, *extra, event='plan-prompt'):
        return self.run_cli('decide', 'start', '--flow', self.flow, '--event', event,
                            '--text-file', self.text_file(), *extra)

    def assert_refused(self, result, words):
        code, lines = result
        self.assertEqual(code, 1)
        self.assertEqual(len(lines), 1)
        self.assertEqual(list(lines[0]), ['error'])
        self.assertIn(words, lines[0]['error'])
        return lines[0]['error']

    def test_start_with_a_busy_lock_prints_one_error_line(self):
        with mock.patch.object(decide, 'start', side_effect=common.LockTimeout('ids.lock busy')):
            self.assert_refused(self.start_cli(), 'ids.lock busy')

    def test_start_prints_the_decision_and_the_session_in_one_line(self):
        code, lines = self.start_cli('--session', 's1', '--prompt', 'p1', '--timeout', '90')
        self.assertEqual(code, 0)
        [call] = self.launch.calls
        self.assertEqual(lines, [{'decision': f'{self.flow}.d1', 'session': call['sid'],
                                  'state': 'running', 'outcome': None, 'problem': None,
                                  'driver_question': None}])
        self.assertEqual(call['extra']['timeout_s'], 90)
        rec = decide.read_record(self.flow, 'd1')
        self.assertEqual(rec['subject'], {'session': 's1', 'prompt': 'p1'})
        self.assertIn(TEXT, Path(rec['job']).read_text(encoding='utf-8'))

    def test_start_prints_a_decision_that_settles_at_once(self):
        self.programs.clear()
        code, lines = self.start_cli('--story', '2', event='merge-conflict')
        self.assertEqual(code, 0)
        [line] = lines
        self.assertEqual((line['decision'], line['session'], line['state'], line['outcome'],
                          line['problem']), (f'{self.flow}.d1', None, 'settled', 'gave-up',
                                             'no-cli'))
        self.assertEqual(line['driver_question'], self.driver_questions()[0]['qid'])

    def test_start_in_a_quiet_flow_starts_no_model(self):
        self.edit_flow_json(self.flow, state='done')
        code, [line] = self.start_cli('--session', 's1', '--prompt', 'p1')
        self.assertEqual((code, line['decision'], line['session']), (0, None, None))
        self.assertIn('no model', line['note'])
        self.assertEqual(self.launch.calls, [])

    def test_a_wrong_start_gives_one_error_line_and_exit_code_1(self):
        missing = str(Path(self.tmp.name) / 'no-such-file.txt')
        for argv, words in (
                (('--event', 'no-such-event', '--text-file', self.text_file(),
                  '--session', 's1', '--prompt', 'p1'), "unknown event 'no-such-event'"),
                (('--event', 'plan-prompt', '--text-file', self.text_file(), '--session', 's1'),
                 'the event plan-prompt needs --prompt'),
                (('--event', 'ci-failed', '--text-file', self.text_file(), '--story', '2'),
                 'the event ci-failed needs --pr'),
                (('--event', 'plan-prompt', '--text-file', missing, '--session', 's1',
                  '--prompt', 'p1'), 'cannot read --text-file'),
                (('--event', 'plan-prompt', '--text-file', self.text_file(), '--session', 's1',
                  '--prompt', 'p1', '--timeout', '0'), 'the time limit')):
            with self.subTest(argv=argv):
                error = self.assert_refused(self.run_cli('decide', 'start', '--flow', self.flow,
                                                         *argv), words)
                self.assertNotIn('EVENT-TEXT', error)
        self.assert_refused(self.run_cli('decide', 'start', '--flow', 'no-such-flow', '--event',
                                         'plan-prompt', '--text-file', self.text_file(),
                                         '--session', 's1', '--prompt', 'p1'), 'unknown flow')
        self.assertFalse(decide.decisions_dir(self.flow).exists())
        self.assertEqual(self.launch.calls, [])

    def test_show_prints_the_record(self):
        self.start_cli('--session', 's1', '--prompt', 'p1')
        code, [line] = self.run_cli('decide', 'show', f'{self.flow}.d1')
        self.assertEqual(code, 0)
        self.assertEqual(line, decide.view(decide.read_record(self.flow, 'd1')))
        self.assertEqual(line['session'], self.launch.calls[0]['sid'])
        self.assertNotIn('EVENT-TEXT', json.dumps(line))

    def test_show_and_wait_refuse_an_unknown_or_bad_id(self):
        for cmd in ('show', 'wait'):
            for ref, words in ((f'{self.flow}.d9', 'unknown decision'),
                               ('d1', 'bad decision id')):
                with self.subTest(cmd=cmd, ref=ref):
                    self.assert_refused(self.run_cli('decide', cmd, ref), words)

    def test_wait_moves_the_decision_on_until_it_is_settled(self):
        self.start_cli('--session', 's1', '--prompt', 'p1')
        naps = []

        def sleep(seconds):  # each nap: the session of the newest start fails, no result
            naps.append(seconds)
            self.end(decide.view(decide.read_record(self.flow, 'd1')), status='failed')
        with guards.own_sleep(decidecli, sleep):
            code, [line] = self.run_cli('decide', 'wait', f'{self.flow}.d1', '--timeout', '60')
        self.assertEqual(code, 0)
        self.assertEqual(len(naps), 2)  # the first start, then the retry
        self.assertTrue(all(0 < s <= decidecli.POLL_S for s in naps))
        self.assertEqual(len(self.launch.calls), 2)
        self.assertEqual((line['state'], line['outcome'], line['problem'], line['timed_out']),
                         ('settled', 'gave-up', 'session-failed', False))
        self.assertEqual(line['driver_question'], self.driver_questions()[0]['qid'])

    def test_wait_ends_at_its_time_limit(self):
        self.start_cli('--session', 's1', '--prompt', 'p1')
        with guards.own_sleep(decidecli, refuse('time.sleep')):
            code, [line] = self.run_cli('decide', 'wait', f'{self.flow}.d1', '--timeout', '0')
        self.assertEqual((code, line['state'], line['timed_out']), (0, 'running', True))

    def test_wait_reads_the_record_when_another_caller_holds_the_lock(self):
        self.start_cli('--session', 's1', '--prompt', 'p1')
        with mock.patch.object(decide, 'advance', side_effect=common.LockTimeout('busy')):
            code, [line] = self.run_cli('decide', 'wait', f'{self.flow}.d1', '--timeout', '0')
        self.assertEqual((code, line['state'], line['timed_out']), (0, 'running', True))


if __name__ == '__main__':
    unittest.main()
