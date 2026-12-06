"""resume as one journaled operation: it stops the runner that a lost supervisor left behind,
starts the same runner command once and moves the open question to the new session."""
import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import types
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from autopilot_driver import common, control, flows, procinfo, questions, sessions  # noqa: E402
import test_autopilot_kill as kill  # noqa: E402  (a module import: its tests do not run twice)

OLD = '20261206-100000-run-0001'
PLAN = 'docs/plans/20261206-catalog.md'
# a plan description that ps and Windows show in another form than the argument itself
DESC = 'Add a "catalog" of crawlers\nwith one page – каталог'
GONE = 99_999_999  # no system gives a process this pid
PROMPT = dict(kill.STORE_PROMPT, id=7)
POLICY = {'choice': {'timeout': 77, 'remind_before': None}}

# the runner: it logs its arguments and works until it is stopped. It prints nothing, so the
# closed pipe of a killed supervisor does not end it.
RUNNER = """import json, os, sys, time
if '--version' in sys.argv:
    print('ralphex v1.7.0-windows.5')
    sys.exit(0)
with open(os.environ['FAKE_STARTS'], 'a') as fh:
    fh.write(json.dumps(sys.argv[1:]) + '\\n')
time.sleep(600)
"""
SLEEPER = [sys.executable, '-c', 'import time; time.sleep(600)']


class ResumeCase(kill.KillCase):
    """A lost session with a live runner and an open question, in a temporary state folder."""

    def start(self, argv, cwd, env=None):
        """Start a process in its own group; a thread reaps it, so its pid is gone at its end."""
        proc = subprocess.Popen(**common.command_kwargs(argv), cwd=str(cwd), env=env,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, **common.detach_kwargs())
        reaper = threading.Thread(target=proc.wait, daemon=True)
        reaper.start()

        def end():
            if proc.poll() is None:
                common.kill_tree(proc.pid, graceful=False)
            reaper.join(timeout=30)
        self.addCleanup(end)
        return proc

    @staticmethod
    @contextlib.contextmanager
    def in_case(ctx):
        """The environment of the case for a call in this process; the folder stays the same."""
        env = {k: v for k, v in ctx.env.items() if v is not None}
        here = os.getcwd()
        with mock.patch.dict(os.environ, {**env, 'AUTOPILOT_STATE_DIR': str(ctx.state),
                                          'AUTOPILOT_LAUNCH_METHOD': 'popen',
                                          'AUTOPILOT_SLEEP_GUARD': 'off'}):
            try:
                yield
            finally:
                os.chdir(here)

    def fixture(self, folder, kind='run', orphan=True, **state):
        """A repository, a flow with one story and its lost session OLD, which waits on a prompt
        that is the shown question q1. The models are logged in; the runner only works."""
        repo, tools = folder / 'repo', folder / 'bin'
        tools.mkdir(parents=True)
        for name in ('claude', 'codex'):
            kill.executable(tools / name, kill.MODEL_CLI)
        none = str(folder / 'none')
        env = {'AUTOPILOT_CLI': str(kill.executable(folder / 'runner', RUNNER)),
               'FAKE_STARTS': str(folder / 'starts.jsonl'), 'AUTOPILOT_NO_ROUTER': '1',
               'AUTOPILOT_CODEX_LOGIN_OK': '1', 'AUTOPILOT_BACKOFF': '0', 'AUTOPILOT_WAKE': 'off',
               'RALPHEX_CONFIG_DIR': none, 'AGROUTER_CONFIG_DIR': none, 'AUTOPILOT_CONFIG': none,
               'AUTOPILOT_TIMEOUTS': '', 'PYTHONUTF8': '1', 'TMUX': None, 'KITTY_LISTEN_ON': None,
               'PATH': str(tools) + os.pathsep + os.environ['PATH']}
        kill.git_out(folder, 'init', '-q', '-b', 'master', str(repo))
        (repo / PLAN).parent.mkdir(parents=True)
        (repo / PLAN).write_text('# Plan: Catalog\n\n### Task 1: a\n\n- [ ] a\n', encoding='utf-8')
        kill.git_out(repo, 'add', '.')
        kill.git_out(repo, 'commit', '-qm', 'init')
        kill.git_out(repo, 'checkout', '-qb', 'work')
        ctx = types.SimpleNamespace(
            folder=folder, repo=repo, state=folder / 'state', env=env, kind=kind,
            runner=env['AUTOPILOT_CLI'], old=folder / 'state' / 'sessions' / OLD, orphan=None)
        with self.in_case(ctx):
            ctx.flow = flows.start_flow('complex', 'build the catalog', str(repo))['flow']
            with flows.edit_flow(ctx.flow) as info:
                info['steps'] = {'1': {'title': 'Catalog', 'state': 'running', 'session': OLD,
                                       'depends_on': []}}
        target, args = (PLAN, [PLAN]) if kind == 'run' else (
            DESC, ['--plan', DESC + ' Read AGENTS.md first.'])
        # an older start fell back to the Codex executor: a new choice would take Claude again
        ctx.argv = [ctx.runner, '--no-color', *args, '--wait=60s', '--codex']
        if orphan:
            ctx.orphan = self.start(ctx.argv, repo, kill.child_env(ctx.state, None, env))
            kill.wait_until(self, lambda: self.starts(ctx), what='the first runner starts')
            state = {'child_pid': ctx.orphan.pid,
                     'child_token': common.process_token(ctx.orphan.pid), **state}
        common.make_dirs(ctx.old / 'inbox')
        common.write_json(ctx.old / 'session.json', {
            'kind': kind, 'target': target, 'repo': str(repo), 'argv': ctx.argv,
            'cli_args': ['--codex'], 'executor': 'codex', 'policy': POLICY, 'max_restarts': 3,
            'executor_fallback_reason': 'claude is not logged in', 'flow': ctx.flow, 'step': '1',
            'design': 'docs/designs/catalog.md', 'queue_prompts': True, 'created': common.now(),
            'restore_from': '20261206-090000-run-0000', 'op_id': 'an older start'})
        common.write_json(ctx.old / 'state.json', {
            'status': 'waiting', 'pid': GONE, 'pid_token': 'its start', 'seq': 9, 'last_seq': 9,
            'events': [], 'attempt': 2, 'waiting': PROMPT,
            'restarts': [{'t': '10:00:00', 'error': 'x', 'category': 'transient'}], **state})
        with self.in_case(ctx):
            ctx.qid = questions.add(ctx.flow, 'worker-1', 'Pick a store', 'fewer services',
                                    'choice', recommend=2, session=OLD, prompt=7)['qid']
            questions.shown(ctx.qid)
        ctx.asked = self.question(ctx)
        return ctx

    def case(self, name='case', **kw):
        """A fixture that this test cleans up."""
        ctx = self.fixture(self.dir / name, **kw)
        self.addCleanup(self.cleanup, ctx)
        return ctx

    @staticmethod
    def cleanup(ctx):
        """Stop the supervisors and runners of the new sessions (the case ends its own runner)."""
        for folder in ResumeCase.new_sessions(ctx):
            st = common.read_json(folder / 'state.json', {}) or {}
            for pid in (st.get('pid'), st.get('child_pid')):
                if pid != os.getpid():
                    kill.stop_pid(pid)

    @staticmethod
    def new_sessions(ctx):
        """The folders of the sessions that a resume made, oldest first."""
        return sorted(d for d in (ctx.state / 'sessions').iterdir() if d.name != OLD)

    @staticmethod
    def starts(ctx):
        """The arguments of every runner start, in order."""
        path = Path(ctx.env['FAKE_STARTS'])
        lines = path.read_text(encoding='utf-8').split('\n')[:-1] if path.exists() else []
        return [json.loads(line) for line in lines]

    @staticmethod
    def question(ctx):
        return common.read_json(ctx.state / 'flows' / ctx.flow / 'questions' / 'q1.json')

    @staticmethod
    def story(ctx):
        return common.read_json(ctx.state / 'flows' / ctx.flow / 'flow.json')['steps']['1']

    @staticmethod
    def edit_state(folder, **fields):
        st = common.read_json(folder / 'state.json')
        common.write_json(folder / 'state.json', {**st, **fields})

    @staticmethod
    def resume(ctx, crash=None, session=OLD):
        return kill.run_cli(['resume', session], ctx.state, crash, cwd=ctx.folder, env=ctx.env)

    def resumed(self, ctx, session=OLD):
        """The output of a resume that works."""
        res = self.resume(ctx, session=session)
        self.assertEqual(res.returncode, 0, kill.explain(res))
        return json.loads(res.stdout.strip().splitlines()[-1])

    def resume_here(self, ctx):
        """(exit code, output) of resume in this process, where a test can patch it."""
        out = io.StringIO()
        with self.in_case(ctx), contextlib.redirect_stdout(out):
            try:
                control.cmd_resume(argparse.Namespace(session=OLD))
                code = 0
            except SystemExit as exc:
                code = exc.code
        return code, json.loads(out.getvalue().strip().splitlines()[-1])

    def assert_refused(self, ctx, result):
        """The resume failed and changed nothing; returns its error."""
        code, out = result
        self.assertEqual(code, 1, out)
        self.assertEqual(self.new_sessions(ctx), [])
        self.assertEqual(kill.left_journals(ctx.state), [])
        self.assertFalse((ctx.old / 'reported.json').exists())
        self.assertEqual(self.question(ctx), ctx.asked)
        self.assertEqual(self.story(ctx)['session'], OLD)
        self.assertLessEqual(len(self.starts(ctx)), 1)  # the runner of the lost session
        return out['error']


class OrphanRunner(kill.KillCase):
    """stop_orphan_runner: which process it stops, which one it leaves alone, when it refuses."""

    start = ResumeCase.start

    def setUp(self):
        super().setUp()
        self.sdir = self.state / 'sessions' / OLD
        self.runner = str(kill.executable(self.dir / 'runner', RUNNER))
        self.argv = [self.runner, '--no-color', PLAN]
        self.meta = {'kind': 'run', 'target': PLAN, 'repo': str(self.dir), 'argv': self.argv}

    def lost(self, pid, **state):
        common.write_json(self.sdir / 'state.json', {'status': 'running', 'pid': GONE,
                                                     'child_pid': pid, **state})

    def stop(self):
        return control.stop_orphan_runner(self.sdir, self.meta)

    def run_orphan(self):
        started = self.dir / 'starts.jsonl'
        proc = self.start(self.argv, self.dir, dict(os.environ, FAKE_STARTS=str(started)))
        kill.wait_until(self, started.exists, what='the runner starts')
        return proc

    def test_the_runner_of_the_session_is_stopped_and_gone(self):
        for known in (True, False):  # a kill can come before the token is saved
            with self.subTest(token=known):
                proc = self.run_orphan()
                self.lost(proc.pid, child_token=common.process_token(proc.pid) if known else None)
                self.assertEqual(self.stop(), proc.pid)
                self.assertFalse(common.pid_alive(proc.pid))
                (self.dir / 'starts.jsonl').unlink()
        texts = [d['text'] for d in common.read_jsonl(self.sdir / 'decisions.jsonl')]
        self.assertEqual(len(texts), 2)
        self.assertTrue(texts[0].startswith('stopped the runner that the lost supervisor left'))

    def test_a_pid_that_another_program_has_now_is_not_signalled(self):
        proc = self.start(SLEEPER, self.dir)
        for token in (None, 'another start'):
            with self.subTest(token=token):
                self.lost(proc.pid, child_token=token)
                self.assertIsNone(self.stop())
                self.assertTrue(common.pid_alive(proc.pid))
        self.assertFalse((self.sdir / 'decisions.jsonl').exists())

    def test_no_live_pid_needs_no_lookup(self):
        for pid in (None, GONE):
            self.lost(pid)
            with mock.patch.object(procinfo, 'process_command') as look:
                self.assertIsNone(self.stop())
            look.assert_not_called()

    def test_what_the_token_and_the_command_line_decide(self):
        mine, other = f'{self.runner} --no-color {PLAN}', '/usr/bin/vim notes.txt'
        for saved, now, command, expected in (
                ('a', 'a', mine, 'stop'), (None, 'a', mine, 'stop'), ('a', None, mine, 'stop'),
                ('a', 'b', other, None), (None, 'a', other, None), ('a', None, other, None),
                ('a', 'b', None, None),  # another process, whatever its command is
                ('a', 'a', None, 'refuse'), (None, 'a', None, 'refuse'), ('a', None, None, 'refuse'),
                ('a', 'a', other, 'refuse'),  # the same process: a launcher that became another
                ('a', 'b', mine, 'refuse')):  # another runner of this plan
            with self.subTest(saved=saved, now=now, command=command):
                self.lost(4321, child_token=saved)
                alive = [True]
                with mock.patch.object(common, 'pid_alive', lambda pid: alive[0]), \
                        mock.patch.object(procinfo, 'process_token', return_value=now), \
                        mock.patch.object(procinfo, 'process_command', return_value=command), \
                        mock.patch.object(common, 'kill_tree',
                                          side_effect=lambda pid: alive.clear() or
                                          alive.append(False)) as killed:
                    if expected == 'refuse':
                        with self.assertRaisesRegex(flows.FlowError, 'process 4321 may be'):
                            self.stop()
                    else:
                        self.assertEqual(self.stop(), 4321 if expected == 'stop' else None)
                self.assertEqual(killed.call_count, 1 if expected == 'stop' else 0)

    def test_a_runner_that_ends_during_the_check_needs_no_stop(self):
        self.lost(4321)
        with mock.patch.object(common, 'pid_alive', side_effect=[True, False]), \
                mock.patch.object(procinfo, 'process_command', return_value=None):
            self.assertIsNone(self.stop())

    def test_a_runner_that_does_not_stop_is_an_error(self):
        proc = self.run_orphan()
        self.lost(proc.pid)
        with mock.patch.object(common, 'kill_tree'), \
                mock.patch.object(control, 'ORPHAN_GONE_S', 0.3), \
                self.assertRaisesRegex(flows.FlowError, 'does not stop'):
            self.stop()
        self.assertFalse((self.sdir / 'decisions.jsonl').exists())

    def test_the_command_line_needs_the_runner_and_the_target(self):
        runner = '/opt/bin/ralphex'
        run = {'argv': [runner], 'repo': str(self.dir), 'target': PLAN}
        plan = {'argv': [runner], 'repo': str(self.dir), 'target': DESC}
        moved = {'argv': [runner], 'repo': str(self.dir), 'target': str(self.dir / PLAN)}
        for meta, command, expected in (
                (run, f'{runner} --no-color {PLAN} --wait=900s', True),
                (run, f'/usr/bin/python3 {runner} --no-color {PLAN}', True),
                (run, f'cmd.exe /c "{runner}" --no-color "{PLAN}"', True),
                (run, f'{runner} --no-color docs/plans/other.md', False),
                (run, f'/usr/bin/vim {PLAN}', False),
                # ps escapes a line break and what is not ASCII; Windows escapes a quote
                (plan, f'{runner} --plan Add a "catalog" of crawlers\\012with one page M-bM-^@', True),
                (plan, f'"{runner}" --plan "Add a \\"catalog\\" of crawlers\nwith one page ???"', True),
                (plan, f'{runner} --plan Add another thing', False),
                # a run that continues in its worktree gets the path relative to it
                (moved, f'{runner} --no-color {PLAN}', True),
                (moved, f'{runner} --no-color {self.dir / PLAN}', True),
                (moved, f'{runner} --no-color docs/plans/other.md', False)):
            with self.subTest(target=meta['target'], command=command):
                self.assertIs(control.runs_session(command, meta), expected)


class ResumeRun(ResumeCase):

    def snapshot(self, ctx):
        """The end state of a resume, with the new session as <new>."""
        kill.wait_until(self, lambda: len(self.starts(ctx)) > 1, what='the new runner starts')
        found, q, starts = self.new_sessions(ctx), self.question(ctx), self.starts(ctx)
        new = found[0]
        meta, st = (common.read_json(new / name) for name in ('session.json', 'state.json'))
        return {
            'sessions': len(found), 'runner starts': len(starts),
            'same arguments': starts[0] == starts[1],
            'argv': meta['argv'] == ctx.argv, 'restore_from': meta['restore_from'],
            'alive': common.session_active(st), 'orphan': common.pid_alive(ctx.orphan.pid),
            'restarts': len(st['restarts']), 'restored qid': st['restored_prompt']['qid'] == ctx.qid,
            'restored': [d['text'] for d in common.read_jsonl(new / 'decisions.jsonl')
                         if d['kind'] == 'recovery'],
            'stopped': sum(d['text'].startswith('stopped the runner')
                           for d in common.read_jsonl(ctx.old / 'decisions.jsonl')),
            'question': {k: v for k, v in q.items() if q[k] != ctx.asked.get(k)} == {
                'session': new.name, 'prompt_id': None, 'rebound_from_prompt': 7},
            'story': self.story(ctx)['session'] == new.name,
            'reported': common.read_json(ctx.old / 'reported.json', {}).get('by'),
        }

    def test_a_kill_at_every_point_gives_one_runner_and_one_rebind(self):
        matrix = kill.Matrix(self, self.fixture, self.resume, self.snapshot,
                             {'resume': control.RESUME_STEPS},
                             extra=('proc.supervisor.started',), cleanup=self.cleanup)
        self.assertIn('resume.stop-orphan.done', matrix.points())
        matrix.run()
        self.assertEqual(matrix.expected, {
            'sessions': 1, 'runner starts': 2, 'same arguments': True, 'argv': True,
            'restore_from': OLD, 'alive': True, 'orphan': False, 'restarts': 1,
            'restored qid': True, 'restored': [f'restored state of {OLD}'], 'stopped': 1,
            'question': True, 'story': True, 'reported': 'resume'})

    def test_the_new_session_has_the_command_of_the_old_one(self):
        ctx = self.case(orphan=False)
        out = self.resumed(ctx)
        self.assertEqual((out['step'], out['rebound'], out['flow']), ('1', [ctx.qid], ctx.flow))
        self.assertNotIn('resumed', out)  # no kill: nothing continued
        meta = common.read_json(ctx.state / 'sessions' / out['session'] / 'session.json')
        old = common.read_json(ctx.old / 'session.json')
        for key in ('kind', 'target', 'repo', 'argv', 'cli_args', 'executor', 'policy', 'flow',
                    'step', 'design', 'max_restarts', 'executor_fallback_reason'):
            self.assertEqual(meta[key], old[key], key)
        self.assertEqual(meta['restore_from'], OLD)
        self.assertNotIn('op_id', meta)
        texts = [d['text'] for d in common.read_jsonl(Path(out['state_dir']) / 'decisions.jsonl')]
        self.assertEqual([t for t in texts if t.startswith(('switched', 'added', 'started'))], [])
        kill.wait_until(self, lambda: self.starts(ctx), what='the runner starts')
        self.assertEqual(self.starts(ctx), [ctx.argv[1:]])

    def test_a_runner_that_an_upgrade_moved_is_found_again(self):
        ctx = self.case(orphan=False)
        meta = common.read_json(ctx.old / 'session.json')
        meta['argv'][0] = str(ctx.folder / 'old-version' / 'runner')
        common.write_json(ctx.old / 'session.json', meta)
        out = self.resumed(ctx)
        new = Path(out['state_dir'])
        self.assertEqual(common.read_json(new / 'session.json')['argv'],
                         [ctx.runner, *ctx.argv[1:]])
        self.assertIn(f'started the runner {ctx.runner}',
                      [d['text'] for d in common.read_jsonl(new / 'decisions.jsonl')])

    def test_a_plan_session_keeps_its_prompt_and_its_question(self):
        ctx = self.case(kind='plan')
        out = self.resumed(ctx)
        meta = common.read_json(Path(out['state_dir']) / 'session.json')
        self.assertEqual((meta['kind'], meta['target'], meta['argv']), ('plan', DESC, ctx.argv))
        self.assertFalse(common.pid_alive(ctx.orphan.pid))
        kill.wait_until(self, lambda: len(self.starts(ctx)) > 1, what='the new runner starts')
        self.assertEqual(self.starts(ctx), [ctx.argv[1:]] * 2)
        q = self.question(ctx)
        self.assertEqual((q['qid'], q['state'], q['session'], q['prompt_id']),
                         (ctx.qid, 'open', out['session'], None))

    def test_a_resume_of_the_new_session_restores_from_the_new_session(self):
        ctx = self.case(orphan=False)
        first = self.resumed(ctx)['session']
        kill.wait_until(self, lambda: self.starts(ctx), what='the runner starts')
        folder = ctx.state / 'sessions' / first
        res = kill.run_cli(['stop', first], ctx.state, cwd=ctx.folder, env=ctx.env)
        self.assertEqual(res.returncode, 0, kill.explain(res))
        kill.wait_until(self, lambda: not common.session_active(
            common.read_json(folder / 'state.json')), what='the session stops')
        second = self.resumed(ctx, first)
        meta = common.read_json(Path(second['state_dir']) / 'session.json')
        self.assertEqual((meta['restore_from'], meta['argv']), (first, ctx.argv))
        q = self.question(ctx)  # the runner of the first session never asked the prompt
        self.assertEqual((q['session'], q['prompt_id'], q['rebound_from_prompt']),
                         (second['session'], None, 7))

    def test_a_second_resume_reports_the_active_session(self):
        ctx = self.case(orphan=False)
        first = self.resumed(ctx)
        again = self.resumed(ctx)
        self.assertEqual((again['session'], again['resumed']), (first['session'], True))
        self.assertEqual(len(self.new_sessions(ctx)), 1)

    def test_a_second_resume_names_the_newer_session_that_is_lost(self):
        ctx = self.case(orphan=False)
        newer = '20261206-110000-run-0002'
        common.write_json(ctx.state / 'sessions' / newer / 'session.json',
                          {'kind': 'run', 'restore_from': OLD, 'argv': ['x'], 'flow': ctx.flow})
        common.write_json(ctx.state / 'sessions' / newer / 'state.json',
                          {'status': 'running', 'pid': GONE})
        code, out = self.resume_here(ctx)
        self.assertEqual(code, 1)
        self.assertIn(f'AP resume {newer}', out['error'])
        self.assertEqual([d.name for d in self.new_sessions(ctx)], [newer])


class ResumeRefused(ResumeCase):

    def test_a_session_that_runs_must_be_stopped_first(self):
        ctx = self.case(orphan=False, pid=os.getpid(), status='running')
        error = self.assert_refused(ctx, self.resume_here(ctx))
        self.assertIn('still running', error)
        self.assertIn(f'AP stop {OLD}', error)

    def test_an_ended_session_resumes_while_its_supervisor_lingers(self):
        for status in ('stopped', 'failed'):
            with self.subTest(status=status):
                ctx = self.case(status, orphan=False, pid=os.getpid(), status=status,
                                waiting=PROMPT)
                out = self.resumed(ctx)
                st = common.read_json(Path(out['state_dir']) / 'state.json')
                self.assertEqual(st['restarts'], [])  # only a lost session gives its state

    def test_an_orphan_that_stays_alive_starts_no_runner(self):
        ctx = self.case()
        with mock.patch.object(common, 'kill_tree'), \
                mock.patch.object(control, 'ORPHAN_GONE_S', 0.3):
            error = self.assert_refused(ctx, self.resume_here(ctx))
        self.assertIn('does not stop', error)
        self.assertIn(str(ctx.orphan.pid), error)
        self.assertTrue(common.pid_alive(ctx.orphan.pid))
        self.resumed(ctx)  # the next resume stops it: nothing of the refused one is in the way
        self.assertFalse(common.pid_alive(ctx.orphan.pid))
        self.assertEqual(len(self.new_sessions(ctx)), 1)

    def test_a_command_line_that_cannot_be_read_starts_no_runner(self):
        ctx = self.case()
        with mock.patch.object(procinfo, 'process_command', return_value=None):
            error = self.assert_refused(ctx, self.resume_here(ctx))
        self.assertIn('not readable', error)
        self.assertIn(f'process {ctx.orphan.pid}', error)
        self.assertTrue(common.pid_alive(ctx.orphan.pid))

    def test_a_stopped_flow_starts_no_runner(self):
        ctx = self.case(orphan=False)
        with self.in_case(ctx), flows.edit_flow(ctx.flow) as info:
            info['state'] = 'stopped'
        self.assertIn('starts no new runner', self.assert_refused(ctx, self.resume_here(ctx)))


class KilledAfterSpawn(ResumeCase):

    def test_a_kill_before_the_started_event_leaves_a_runner_that_resume_stops(self):
        ctx = self.case(orphan=False)
        # the crash point is in the supervisor: the run command itself ends well
        res = kill.run_cli(['run', '--plan', PLAN], ctx.state, 'proc.runner.started',
                           cwd=ctx.repo, env=ctx.env)
        self.assertEqual(res.returncode, 0, kill.explain(res))
        run = json.loads(res.stdout.strip().splitlines()[-1])['session']
        folder = ctx.state / 'sessions' / run

        def state():
            return common.read_json(folder / 'state.json')
        kill.wait_until(self, lambda: not common.pid_alive(state()['pid']),
                        what='the supervisor ends at the crash point')
        kill.wait_until(self, lambda: self.starts(ctx), what='the runner starts')
        orphan = state()['child_pid']
        self.assertTrue(common.pid_alive(orphan))
        self.assertIsNone(state()['child_token'])
        self.assertNotIn('started', [e['kind'] for e in common.read_jsonl(folder / 'events.jsonl')])
        out = self.resumed(ctx, run)
        self.assertFalse(common.pid_alive(orphan))
        kill.wait_until(self, lambda: len(self.starts(ctx)) > 1, what='the new runner starts')
        starts = self.starts(ctx)
        self.assertEqual((len(starts), starts[0]), (2, starts[1]))
        new = common.read_json(Path(out['state_dir']) / 'state.json')
        self.assertNotEqual(new['child_pid'], orphan)


class Rebind(ResumeCase):
    """questions.rebind moves the open questions of one session, once."""

    NEW = '20261206-110000-run-0002'

    def rebind(self, ctx, old=OLD, new=NEW):
        with self.in_case(ctx):
            return questions.rebind(ctx.flow, old, new)

    def test_only_the_prompt_binding_changes(self):
        ctx = self.case(orphan=False)
        self.assertTrue(ctx.asked['shown'] and ctx.asked['deadline'])
        self.assertEqual(self.rebind(ctx), [ctx.qid])
        moved = self.question(ctx)
        self.assertEqual(moved, {**ctx.asked, 'session': self.NEW, 'prompt_id': None,
                                 'rebound_from_prompt': 7})
        self.assertEqual(self.rebind(ctx), [ctx.qid])  # a rerun after a kill
        self.assertEqual(self.question(ctx), moved)

    def test_a_second_loss_keeps_the_prompt_of_the_first(self):
        ctx = self.case(orphan=False)
        self.rebind(ctx)
        self.assertEqual(self.rebind(ctx, self.NEW, 'third'), [ctx.qid])
        q = self.question(ctx)
        self.assertEqual((q['session'], q['prompt_id'], q['rebound_from_prompt']),
                         ('third', None, 7))

    def test_other_questions_stay(self):
        ctx = self.case(orphan=False)
        with self.in_case(ctx):
            plain = questions.add(ctx.flow, 'worker-2', 'Which name?', 'short', 'question')['qid']
            answered = dict(ctx.asked, qid=f'{ctx.flow}.q3', seq=3, state='answered')
            questions.save(answered)
            before = flows.flow_questions(ctx.flow)
            self.assertEqual(questions.rebind(ctx.flow, 'another session', self.NEW), [])
            self.assertEqual(flows.flow_questions(ctx.flow), before)
            self.assertEqual(questions.rebind(ctx.flow, OLD, self.NEW), [ctx.qid])
            self.assertEqual(flows.flow_questions(ctx.flow)[1:], before[1:])
        self.assertEqual(plain, f'{ctx.flow}.q2')

    def test_a_flow_with_no_flow_json_has_no_questions(self):
        with mock.patch.dict(os.environ, {'AUTOPILOT_STATE_DIR': str(self.state)}):
            self.assertEqual(questions.rebind('flow-x', OLD, self.NEW), [])
            self.assertEqual(questions.rebind(None, OLD, self.NEW), [])
        self.assertFalse((self.state / 'flows').exists())


class ResumedCommand(kill.KillCase):

    def test_a_session_that_is_not_here_gives_no_command(self):
        self.assertIsNone(sessions.resumed_command('nowhere', '/bin/ralphex'))

    def test_an_old_session_with_few_keys(self):
        common.write_json(self.state / 'sessions' / OLD / 'session.json',
                          {'argv': [sys.executable, PLAN]})
        command, decisions = sessions.resumed_command(OLD, '/bin/ralphex')
        self.assertEqual(command, {'argv': [sys.executable, PLAN], 'cli_args': [],
                                   'executor': None, 'policy': mock.ANY})
        self.assertTrue(command['policy'])
        self.assertEqual(decisions, [])


if __name__ == '__main__':
    unittest.main()
