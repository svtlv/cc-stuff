"""A session of kind `decide`: a decision model (Story 10). Unit tests with no supervisor process.

The launch is patched (`sessions.launch_supervisor`), the session folders are written by hand,
and the tests of the supervisor mixin build the `Supervisor` object over such a folder and run
it in this process. The child of a mixin test is a short Python script. The cases that start a
real supervisor, and the kill cases, are in test_autopilot_decision_kill.py.
"""
import contextlib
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
    cli, common, control, decide, decidelaunch, flows, sessions, supervisor, uncommitted,
    watchdog)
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

    def test_a_start_with_no_argv_is_an_error(self):
        for bad in ({}, {'argv': []}, {'argv': ['', '-p']}, {'argv': 'claude -p'}):
            with self.subTest(command=bad), contextlib.redirect_stdout(io.StringIO()), \
                    self.assertRaises(SystemExit):
                decidelaunch.command('decide', {'command': bad}, [])
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
            decidelaunch.command('decide', {}, [])  # no command and no restore_from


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


class Watchdog(guards.GuardCase):
    """watchdog.decide and watchdog.resume of a lost decide session."""

    def decide_session(self, sid=guards.OLD, **meta):
        return self.session(sid, kind='decide', target=DID, argv=command()['argv'], wake='off',
                            **meta)

    def test_the_resume_still_checks_the_login(self):
        self.decide_session(login_vars=['NO_SUCH_LOGIN_VARIABLE'])
        everyone = watchdog.load_sessions()
        with mock.patch.object(watchdog, 'resume_child', refuse('resume_child')):
            found = watchdog.resume(everyone[guards.OLD], guards.T)
        self.assertEqual(found.action, watchdog.REFUSED)
        self.assertIn('NO_SUCH_LOGIN_VARIABLE', found.reason)


class Mixin(guards.GuardCase):
    """run_decide: one attempt, its end status and its two events, with a fake child."""

    def ends(self, sup):
        return [(e['kind'], e.get('status'), e.get('error')) for e in sup.state['events']]

    def test_a_program_that_cannot_start_is_failed(self):
        sdir = self.session(guards.OLD, st={'status': 'starting', 'seq': 0, 'events': []},
                            kind='decide', target=DID, flow=None, wake='off',
                            argv=[str(self.dir / 'no-such-model')], policy={})
        sup = supervisor.Supervisor(sdir)
        self.addCleanup(sup.log.close)
        sup.run()
        self.assertEqual(self.ends(sup), [('decision-end', 'failed', 'start failed')])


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


class Folder(DecisionCase):
    """decide.folder_of: the subject session, the story worktree, the flow repository."""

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


class Advance(DecisionCase):
    """decide.advance: the result, the retry and the driver question."""

    def open_questions(self):
        return [q['qid'] for q in flows.flow_questions(self.flow) if flows.unanswered(q)]

    def test_a_summary_with_a_secret_is_not_kept(self):
        rec = self.begin()
        self.end(rec, result={'outcome': 'gave-up',
                              'summary': 'it needs --api-key sk-live-0123456789abcdef'})
        rec = self.advance(rec)
        self.assertNotIn('sk-live', json.dumps([rec, common.read_jsonl(
            common.flow_dir(self.flow) / 'decisions.jsonl')]))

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


PR = 'https://github.com/o/r/pull/7'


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

    def session(self, name, **fields):
        """A session of the flow in the repository, written by hand."""
        return self.make_session(self.flow, name, created=common.now(), **fields)

    def waiting(self, name='20261209-100000-plan-a1a1'):
        """A plan session of the flow that waits on its prompt 5."""
        sdir = self.session(name, kind='plan')
        st = common.read_json(sdir / 'state.json')
        common.write_json(sdir / 'state.json', dict(st, status='waiting', waiting={
            'id': 5, 'kind': 'yesno', 'question': 'Go on?'}))
        return sdir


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

    def test_show_and_wait_refuse_an_unknown_or_bad_id(self):
        for cmd in ('show', 'wait'):
            for ref, words in ((f'{self.flow}.d9', 'unknown decision'),
                               ('d1', 'bad decision id')):
                with self.subTest(cmd=cmd, ref=ref):
                    self.assert_refused(self.run_cli('decide', cmd, ref), words)


if __name__ == '__main__':
    unittest.main()
