"""resume as one journaled operation: it stops the runner that a lost supervisor left behind,
starts the same runner command once and moves the open question to the new session. The question
stays open in the gap between the kill and the same prompt of the new runner."""
import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import types
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)
from autopilot_driver import (  # noqa: E402
    account, capabilities, chataccount, common, control, delivery, flowcmd, flows, jobs, procinfo,
    questions, sessions, timing, uncommitted, waiting)
import autopilot_ready  # noqa: E402
import test_autopilot_kill as kill  # noqa: E402  (a module import: its tests do not run twice)
import test_autopilot_questions as queue  # noqa: E402

OLD = '20261206-100000-run-0001'
OTHER_PLAN = 'docs/plans/20261206-catalog.md'  # the plan of a runner that another test run started
# a plan description that ps and Windows show in another form than the argument itself
DESC = 'Add a "catalog" of crawlers\nwith one page – каталог'
GONE = 99_999_999  # no system gives a process this pid
PROMPT = dict(kill.STORE_PROMPT, id=7)
PROMPT_KEY = {'kind': 'choice', 'question': 'Pick a store', 'options': ['SQLite', 'Files']}
POLICY = {'choice': {'timeout': 77, 'remind_before': None}}

# the runner: it logs its arguments and works until it is stopped. It prints nothing, so the
# closed pipe of a killed supervisor does not end it. With FAKE_ASK it asks this choice question
# first and logs what it reads.
RUNNER = """import json, os, sys, time
if '--version' in sys.argv:
    print('ralphex v1.7.0-windows.5')
    sys.exit(0)
with open(os.environ['FAKE_STARTS'], 'a', encoding='utf-8') as fh:
    fh.write(json.dumps(sys.argv[1:]) + '\\n')
if os.environ.get('FAKE_ASK'):
    print(os.environ['FAKE_ASK'] + '\\n  1) SQLite\\n  2) Files')
    sys.stdout.write('Enter number (1-2): ')
    sys.stdout.flush()
    line = sys.stdin.readline()
    with open(os.environ['FAKE_ANSWERS'], 'a', encoding='utf-8') as fh:
        fh.write(line.strip() + '\\n')
time.sleep(600)
"""
SLEEPER = [sys.executable, '-c', 'import time; time.sleep(600)']


class ResumeCase(kill.KillCase):
    """A lost session with a live runner and an open question, in a temporary state folder."""

    NEW = '20261206-110000-run-0002'  # the session that new_session makes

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
               'FAKE_ANSWERS': str(folder / 'answers.txt'), 'FAKE_ASK': None,
               'AUTOPILOT_CODEX_LOGIN_OK': '1', 'AUTOPILOT_BACKOFF': '0', 'AUTOPILOT_WAKE': 'off',
               'RALPHEX_CONFIG_DIR': none, 'AGROUTER_CONFIG_DIR': none, 'AUTOPILOT_CONFIG': none,
               'AUTOPILOT_TIMEOUTS': '', 'PYTHONUTF8': '1', 'TMUX': None, 'KITTY_LISTEN_ON': None,
               'PATH': autopilot_ready.tool_path(str(tools) + os.pathsep + os.environ['PATH'])}
        if os.name == 'nt':  # the model CLIs of the case are .py files
            env['PATHEXT'] = os.environ.get('PATHEXT', '') + os.pathsep + '.PY'
        kill.git_out(folder, 'init', '-q', '-b', 'master', str(repo))
        (repo / self.plan).parent.mkdir(parents=True)
        (repo / self.plan).write_text('# Plan: Catalog\n\n### Task 1: a\n\n- [ ] a\n',
                                      encoding='utf-8')
        autopilot_ready.configs(repo)
        kill.git_out(repo, 'add', '.')
        kill.git_out(repo, 'commit', '-qm', 'init')
        kill.git_out(repo, 'checkout', '-qb', 'work')
        ctx = types.SimpleNamespace(
            folder=folder, repo=repo, state=folder / 'state', env=env, kind=kind,
            plan=self.plan, runner=env['AUTOPILOT_CLI'],
            old=folder / 'state' / 'sessions' / OLD, orphan=None)
        with self.in_case(ctx):
            ctx.flow = flows.start_flow('complex', 'build the catalog', str(repo))['flow']
            with flows.edit_flow(ctx.flow) as info:
                info['steps'] = {'1': {'title': 'Catalog', 'state': 'running', 'session': OLD,
                                       'depends_on': []}}
        target, args = (self.plan, [self.plan]) if kind == 'run' else (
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
            'restarts': [{'t': '10:00:00', 'error': 'x', 'category': 'transient'}]})
        with self.in_case(ctx):
            ctx.qid = questions.add(ctx.flow, 'worker-1', 'Pick a store', 'fewer services',
                                    'choice', recommend=2, session=OLD, prompt=7)['qid']
            questions.shown(ctx.qid)
        if state.get('pid') == os.getpid():  # a live supervisor has its start token too
            state.setdefault('pid_token', common.process_token(os.getpid()))
        self.edit_state(ctx.old, **state)  # an ended session takes no question
        ctx.asked = self.question(ctx)
        return ctx

    def case(self, name='case', **kw):
        """A fixture that this test cleans up."""
        ctx = self.fixture(self.dir / name, **kw)
        self.addCleanup(self.cleanup, ctx)
        return ctx

    @staticmethod
    def cleanup(ctx):
        """Stop the supervisors and runners of the new sessions (the case ends its own runner),
        never another program that has the pid of one now."""
        for folder in ResumeCase.new_sessions(ctx):
            st = ResumeCase.settled(folder)
            for pid, token in ((st.get('pid'), st.get('pid_token')),
                               (st.get('child_pid'), st.get('child_token'))):
                if pid != os.getpid() and not common.owner_gone(pid, token):
                    kill.stop_pid(pid)

    @staticmethod
    def settled(folder):
        """The state of a new session, after its supervisor saved the pid of its runner. A runner
        that starts after the stop of its supervisor goes on: it is in a group of its own, and on
        Windows it is not in the list of processes that the stop read. It writes into the folder
        of the case, which then cannot be removed (seen on macOS in CI)."""
        end = time.monotonic() + 10
        while True:
            st = common.read_json(folder / 'state.json', {}) or {}
            if st.get('child_pid') or st.get('pid') == os.getpid() \
                    or not common.pid_alive(st.get('pid')) or time.monotonic() >= end:
                return st
            time.sleep(0.1)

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
    def repo_state(ctx):
        """The commit, the branch, the changes and the plan of the repository."""
        return [kill.git_out(ctx.repo, *args) for args in (
            ('rev-parse', 'HEAD'), ('branch', '--show-current'), ('status', '--porcelain'),
            ('worktree', 'list'))] + [(ctx.repo / ctx.plan).read_bytes()]

    @staticmethod
    def edit_state(folder, **fields):
        st = common.read_json(folder / 'state.json')
        common.write_json(folder / 'state.json', {**st, **fields})

    @staticmethod
    def resume(ctx, crash=None, session=OLD):
        return kill.run_cli(['resume', session], ctx.state, crash, cwd=ctx.folder, env=ctx.env)

    def new_session(self, ctx, **state):
        """The folder of the session NEW of the flow; this test process stands for its supervisor."""
        folder = common.make_dirs(ctx.state / 'sessions' / self.NEW / 'inbox').parent
        common.write_json(folder / 'session.json', {'kind': ctx.kind, 'flow': ctx.flow,
                                                    'step': '1', 'restore_from': OLD})
        common.write_json(folder / 'state.json', {'status': 'running', 'pid': os.getpid(),
                                                  'seq': 1, 'events': [], **state})
        return folder

    def rebind(self, ctx, old=OLD, new=NEW):
        with self.in_case(ctx):
            return questions.rebind(ctx.flow, old, new)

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
        self.argv = [self.runner, '--no-color', self.plan]
        self.meta = {'kind': 'run', 'target': self.plan, 'repo': str(self.dir), 'argv': self.argv}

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
        mine, other = f'{self.runner} --no-color {self.plan}', '/usr/bin/vim notes.txt'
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

    def test_a_launcher_that_execs_the_runner_is_not_proof_to_stop_it(self):
        command = f'/opt/real/ralphex --no-color {self.plan} --wait=900s'
        for saved, now, refused in (('a', 'a', True), (None, 'a', True), ('a', None, True),
                                    ('a', 'b', False)):
            with self.subTest(saved=saved, now=now):
                self.lost(4321, child_token=saved)
                with mock.patch.object(common, 'pid_alive', return_value=True), \
                        mock.patch.object(procinfo, 'process_token', return_value=now), \
                        mock.patch.object(procinfo, 'process_command', return_value=command), \
                        mock.patch.object(common, 'kill_tree') as killed:
                    if refused:
                        with self.assertRaisesRegex(flows.FlowError, 'process 4321 may be'):
                            self.stop()
                    else:
                        self.assertIsNone(self.stop())
                killed.assert_not_called()
        self.lost(None, spawning=True)
        with mock.patch.object(procinfo, 'process_list', return_value=[(4321, command)]), \
                self.assertRaisesRegex(flows.FlowError, 'process 4321'):
            self.stop()
        with mock.patch.object(procinfo, 'process_list',
                               return_value=[(4321, f'/usr/bin/vim {self.plan}')]):
            self.assertIsNone(self.stop())

    def test_a_runner_of_another_test_run_does_not_match(self):
        other = self.start([*SLEEPER, '--no-color', OTHER_PLAN], self.dir)
        self.lost(None, spawning=True)
        self.assertIsNone(self.stop())
        self.meta['target'] = OTHER_PLAN  # the process list does hold that runner
        with self.assertRaisesRegex(flows.FlowError, rf'\b{other.pid}\b'):
            self.stop()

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
        run = {'argv': [runner], 'repo': str(self.dir), 'target': self.plan}
        plan = {'argv': [runner], 'repo': str(self.dir), 'target': DESC}
        moved = {'argv': [runner], 'repo': str(self.dir), 'target': str(self.dir / self.plan)}
        spaced = {**run, 'kind': 'run', 'target': 'docs/plans/my plan.md'}
        for meta, command, expected in (
                (run, f'{runner} --no-color {self.plan} --wait=900s', True),
                (run, f'/usr/bin/python3 {runner} --no-color {self.plan}', True),
                (run, f'cmd.exe /c "{runner}" --no-color "{self.plan}"', True),
                (run, f'{runner} --no-color docs/plans/other.md', False),
                (run, f'/usr/bin/vim {self.plan}', False),
                # ps escapes a line break and what is not ASCII; Windows escapes a quote
                (plan, f'{runner} --plan Add a "catalog" of crawlers\\012with one page M-bM-^@', True),
                (plan, f'"{runner}" --plan "Add a \\"catalog\\" of crawlers\nwith one page ???"', True),
                (plan, f'{runner} --plan Add another thing', False),
                # a run that continues in its worktree gets the path relative to it
                (moved, f'{runner} --no-color {self.plan}', True),
                (moved, f'{runner} --no-color {self.dir / self.plan}', True),
                (moved, f'{runner} --no-color docs/plans/other.md', False),
                # the target is a whole argument, not a part of another path
                (run, f'{runner} --no-color {self.plan}.backup', False),
                (run, f'{runner} --no-color backup/{self.plan}', False),
                (run, f'{runner} --no-color old-{self.plan}', False),
                (moved, f'{runner} --no-color {self.plan}.backup', False),
                ({**run, 'target': f'./{self.plan}'}, f'{runner} --no-color {self.plan}', True),
                (run, f'{runner} --no-color {self.plan}+backup.md', False),
                (run, f'{runner} --no-color {self.plan}~', False),
                (run, f'{runner} --no-color copy+{self.plan}', False),
                ({**run, 'kind': 'run'}, f'{runner} --no-color {self.plan} copy.md', False),
                ({**run, 'kind': 'run'}, f'{runner} --no-color {self.plan} --wait=900s', True),
                ({**run, 'kind': 'run'}, f'cmd.exe /c ""{runner}" --no-color "{self.plan}""', True),
                ({**run, 'kind': 'run'}, f'"{runner}" --no-color "{self.plan}" "--codex"', True),
                # no other word comes between the words of a target
                (spaced, f'{runner} --no-color docs/plans/my plan.md', True),
                (spaced, f'"{runner}" --no-color "docs/plans/my plan.md"', True),
                (spaced, f'{runner} --no-color docs/plans/my new plan.md', False),
                (plan, f'{runner} --plan Add a new "catalog" of crawlers\\012with one page', False)):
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
                'session': new.name, 'prompt_id': None, 'rebound_from_prompt': 7,
                'rebound_prompt': PROMPT_KEY},
            'story': self.story(ctx)['session'] == new.name,
            'reported': common.read_json(ctx.old / 'reported.json', {}).get('by'),
        }

    def check_kills(self, kind):
        matrix = kill.Matrix(self, lambda folder: self.fixture(folder, kind=kind), self.resume,
                             self.snapshot,
                             {'resume': control.RESUME_STEPS},
                             extra=('proc.supervisor.started',), cleanup=self.cleanup)
        self.assertIn('resume.stop-orphan.done', matrix.points())
        # this case has no account change, so a kill at a carry point shows nothing that a kill
        # at the next point does not show: test_autopilot_carry has them, in process
        matrix.run([p for p in matrix.points() if not p.startswith('resume.carry.')])
        # the plan of the case is older than the safety rules: the resume of a run adds them
        rules = ['exact resume lost: the plan got the safety rules'] if kind == 'run' else []
        self.assertEqual(matrix.expected, {
            'sessions': 1, 'runner starts': 2, 'same arguments': True, 'argv': True,
            'restore_from': OLD, 'alive': True, 'orphan': False, 'restarts': 1,
            'restored qid': True, 'restored': [*rules, f'restored state of {OLD}'], 'stopped': 1,
            'question': True, 'story': True, 'reported': 'resume'})

    def test_a_kill_at_every_point_gives_one_runner_and_one_rebind(self):
        self.check_kills('run')

    def test_a_kill_at_every_point_of_a_plan_session(self):
        self.check_kills('plan')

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

    def test_a_plan_session_keeps_its_command_its_story_and_its_question(self):
        ctx = self.case(kind='plan')
        (ctx.repo / self.plan).write_text('# Plan: Catalog\n\n### Task 1: a\n\n- [x] a\n',
                                          encoding='utf-8')  # a ticked plan is no reason to refuse it
        before = self.repo_state(ctx)
        out = self.resumed(ctx)
        self.assertEqual(self.repo_state(ctx), before)  # no commit, no rebase, no plan edit
        meta = common.read_json(Path(out['state_dir']) / 'session.json')
        self.assertEqual((meta['kind'], meta['target'], meta['argv']), ('plan', DESC, ctx.argv))
        self.assertEqual((meta['flow'], meta['step'], meta['repo'], meta['restore_from']),
                         (ctx.flow, '1', str(ctx.repo), OLD))
        self.assertEqual((out['step'], self.story(ctx)['session']), ('1', out['session']))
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
        q = self.question(ctx)  # the first session ended before its runner asked the prompt
        self.assertEqual((q['session'], q['state'], q['stale_reason']),
                         (first, 'stale', 'the session ended (stopped)'))

    def test_a_second_resume_reports_the_active_session(self):
        ctx = self.case(orphan=False)
        first = self.resumed(ctx)
        again = self.resumed(ctx)
        self.assertEqual((again['session'], again['resumed']), (first['session'], True))
        self.assertEqual(len(self.new_sessions(ctx)), 1)

    def test_a_second_resume_reports_the_finished_session(self):
        ctx = self.case(orphan=False)
        newer = self.new_session(ctx, status='done')
        common.write_json(newer / 'session.json', {
            'kind': 'run', 'flow': ctx.flow, 'restore_from': OLD, 'argv': ['x']})
        code, out = self.resume_here(ctx)
        self.assertEqual((code, out['session'], out['resumed']), (0, newer.name, True), out)
        self.assertEqual(self.new_sessions(ctx), [newer])

    def test_a_relative_session_path_stops_the_orphan_and_records_the_resume(self):
        ctx = self.case()
        out = self.resumed(ctx, os.path.relpath(ctx.old, ctx.folder))
        self.assertFalse(common.pid_alive(ctx.orphan.pid))
        self.assertEqual(self.story(ctx)['session'], out['session'])
        self.assertEqual(common.read_json(ctx.old / 'reported.json')['by'], 'resume')
        self.assertEqual(list((ctx.old / 'ops').iterdir()), [])  # no lock and no journal left
        self.assertFalse((ctx.repo / 'state').exists())

    def test_a_second_resume_follows_the_chain_of_resumes(self):
        ctx = self.case(orphan=False)
        middle = self.new_session(ctx, status='stopped')
        last = '20261206-120000-run-0003'
        common.write_json(ctx.state / 'sessions' / last / 'session.json', {
            'kind': 'run', 'flow': ctx.flow, 'restore_from': middle.name, 'argv': ['x']})
        common.write_json(ctx.state / 'sessions' / last / 'state.json', {'status': 'done'})
        code, out = self.resume_here(ctx)
        self.assertEqual((code, out['session'], out['resumed']), (0, last, True), out)
        self.assertEqual(len(self.new_sessions(ctx)), 2)

    def test_a_second_resume_finds_the_end_of_an_older_branch(self):
        ctx = self.case(orphan=False)
        for name, source, status in (('20261206-110000-run-0002', OLD, 'stopped'),
                                     ('20261206-120000-run-0003', OLD, 'stopped'),
                                     ('20261206-130000-run-0004', '20261206-110000-run-0002',
                                      'done')):
            common.write_json(ctx.state / 'sessions' / name / 'session.json', {
                'kind': 'run', 'flow': ctx.flow, 'restore_from': source, 'argv': ['x']})
            common.write_json(ctx.state / 'sessions' / name / 'state.json', {'status': status})
        code, out = self.resume_here(ctx)
        self.assertEqual((code, out['session'], out['resumed']),
                         (0, '20261206-130000-run-0004', True), out)
        self.assertEqual(len(self.new_sessions(ctx)), 3)

    def test_a_late_rerun_keeps_the_newer_session_of_the_story(self):
        ctx = self.case(orphan=False)
        with mock.patch.object(control, 'record_step', side_effect=common.LockTimeout('busy')):
            _, out = self.resume_here(ctx)
        newer = '20261206-120000-run-0003'
        common.write_json(ctx.state / 'sessions' / newer / 'session.json',
                          {'kind': 'run', 'flow': ctx.flow, 'created': common.now() + 60})
        with self.in_case(ctx):
            flows.record_step(ctx.flow, '1', session=newer)
        again = self.resumed(ctx)
        self.assertEqual(again['session'], out['session'])
        self.assertNotIn('step', again)
        self.assertEqual(self.story(ctx)['session'], newer)
        self.assertEqual(kill.left_journals(ctx.state), [])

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


class ResumeDesign(ResumeCase):
    """A lost design session: the resume starts the same --design or --design-review command."""

    def lost(self, mode):
        """A fixture of a plan session with mode design or design-review (no live runner)."""
        ctx = self.case(kind='plan', orphan=False)
        target, flag = (DESC, '--design') if mode == 'design' else (
            'docs/designs/catalog.md', '--design-review')
        argv = [ctx.runner, '--no-color', flag, target + (' Read AGENTS.md first.' if mode == 'design'
                                                          else ''), '--wait=60s', '--codex']
        meta = common.read_json(ctx.old / 'session.json')
        common.write_json(ctx.old / 'session.json', dict(meta, target=target, argv=argv, mode=mode))
        return ctx, argv

    def check(self, mode):
        ctx, argv = self.lost(mode)
        out = self.resumed(ctx)
        meta = common.read_json(Path(out['state_dir']) / 'session.json')
        self.assertEqual((meta['kind'], meta['mode'], meta['argv'], meta['restore_from']),
                         ('plan', mode, argv, OLD))
        kill.wait_until(self, lambda: self.starts(ctx), what='the runner starts')
        self.assertEqual(self.starts(ctx), [argv[1:]])  # the same --design text and flags

    def test_a_lost_design_create_session_starts_the_same_command(self):
        self.check('design')

    def test_a_lost_design_review_session_starts_the_same_command(self):
        self.check('design-review')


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
                self.assertNotIn('rebound', out)
                self.assertEqual(self.question(ctx)['stale_reason'],
                                 f'the session ended ({status})')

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

    def test_ticked_work_with_no_commit_is_left_to_the_user(self):
        ctx = self.case(orphan=False)
        (ctx.repo / self.plan).write_text('# Plan: Catalog\n\n### Task 1: a\n\n- [x] a\n',
                                          encoding='utf-8')
        (ctx.repo / 'catalog.py').write_text('x = 1\n', encoding='utf-8')
        before = self.repo_state(ctx)
        lines = self.assert_refused(ctx, self.resume_here(ctx)).split('\n')
        self.assertTrue(lines[0].startswith(
            'exact resume lost: Task 1: a has all its boxes ticked but no commit.'), lines[0])
        self.assertEqual(uncommitted.RESUME_LOST, 'exact resume lost: ')
        self.assertTrue(lines[2].startswith('Commit the ticked work: git -C '), lines[2])
        self.assertEqual(lines[-1], 'Then run AP resume again.')
        self.assertEqual(self.repo_state(ctx), before)
        self.assertEqual((ctx.repo / 'catalog.py').read_text(encoding='utf-8'), 'x = 1\n')
        kill.git_out(ctx.repo, 'add', '-A')
        kill.git_out(ctx.repo, 'commit', '-qm', 'task 1')
        self.resumed(ctx)

    @staticmethod
    def tick_a_task(ctx):
        (ctx.repo / ctx.plan).write_text('# Plan: Catalog\n\n### Task 1: a\n\n- [x] a\n',
                                         encoding='utf-8')
        (ctx.repo / 'catalog.py').write_text('x = 1\n', encoding='utf-8')

    def lost_lines(self, ctx):
        return [d['text'] for d in common.read_jsonl(ctx.old / 'decisions.jsonl')
                if d['text'].startswith(uncommitted.RESUME_LOST)]

    def test_the_log_has_each_lost_reason_once(self):
        ctx = self.case(orphan=False)
        self.tick_a_task(ctx)
        first = self.assert_refused(ctx, self.resume_here(ctx))
        self.assert_refused(ctx, self.resume_here(ctx))
        self.assertEqual(self.lost_lines(ctx), [first.split('\n')[0]])

    def test_a_task_ticked_while_the_old_runner_stops_refuses_the_resume(self):
        ctx = self.case(orphan=False)

        def stop(sdir, meta):
            self.tick_a_task(ctx)  # the runner ticked it, and the stop came before its commit
        with mock.patch.object(control, 'stop_orphan_runner', side_effect=stop):
            error = self.assert_refused(ctx, self.resume_here(ctx))
        self.assertTrue(error.startswith('exact resume lost: Task 1: a'), error)
        self.assertEqual(len(self.lost_lines(ctx)), 1)

    def test_a_folder_that_is_gone_is_a_lost_resume(self):
        ctx = self.case(orphan=False)
        meta = common.read_json(ctx.old / 'session.json')
        common.write_json(ctx.old / 'session.json', dict(meta, repo=str(ctx.folder / 'gone')))
        error = self.assert_refused(ctx, self.resume_here(ctx))
        self.assertTrue(error.startswith('exact resume lost: the folder '), error)

    def test_a_refused_launch_leaves_no_journal(self):
        ctx = self.case(orphan=False)
        other = ctx.state / 'sessions' / '20261206-103000-run-0009'
        common.write_json(other / 'session.json', {'kind': 'run', 'target': self.plan,
                                                   'repo': str(ctx.repo), 'flow': ctx.flow})
        common.write_json(other / 'state.json', {'status': 'running', 'pid': os.getpid()})
        code, out = self.resume_here(ctx)
        self.assertEqual(code, 1, out)
        self.assertIn('session already active for this target', out['error'])
        self.assertEqual(kill.left_journals(ctx.state), [])
        self.assertEqual(self.new_sessions(ctx), [other])
        self.assertEqual(self.question(ctx), ctx.asked)

    def test_a_stop_ends_a_lost_session(self):
        ctx = self.case(orphan=False)
        with self.in_case(ctx):
            control.stop_session(ctx.old)
        st = common.read_json(ctx.old / 'state.json')
        self.assertEqual((st['status'], st['last_error']), ('stopped', 'stopped by user'))
        self.assertFalse(sessions.session_lost(st))

    def test_the_resumed_session_is_no_lost_one_any_more(self):
        ctx = self.case(orphan=False)
        new = self.resumed(ctx)['session']
        st = common.read_json(ctx.old / 'state.json')
        self.assertEqual((st['status'], st['last_error']), ('stopped', f'resumed as {new}'))
        self.assertFalse(sessions.session_lost(st))  # a later resume of it restores nothing

    def test_a_story_that_cannot_be_recorded_does_not_fail_the_resume(self):
        ctx = self.case(orphan=False)
        with mock.patch.object(control, 'record_step', side_effect=common.LockTimeout('busy')):
            code, out = self.resume_here(ctx)
        self.assertEqual(code, 0, out)
        self.assertEqual(out['step_error'],
                         f'busy; run AP resume {OLD} again to record the story')
        self.assertEqual(self.story(ctx)['session'], OLD)
        self.assertTrue((ctx.old / 'ops' / 'resume.json').is_file())
        again = self.resumed(ctx)
        self.assertEqual((again['session'], again['step']), (out['session'], '1'))
        self.assertEqual(self.story(ctx)['session'], out['session'])
        self.assertEqual(kill.left_journals(ctx.state), [])
        self.assertEqual([d.name for d in self.new_sessions(ctx)], [out['session']])

    def test_a_stopped_flow_starts_no_runner(self):
        ctx = self.case(orphan=False)
        with self.in_case(ctx), flows.edit_flow(ctx.flow) as info:
            info['state'] = 'stopped'
        self.assertIn('starts no new runner', self.assert_refused(ctx, self.resume_here(ctx)))


class SwitchedAccount(ResumeCase):
    """The account of the new session, with a job handle in the place of the supervisor."""

    START = 1_796_000_000.0  # the first observation of the chat; a switch comes each 1000 s

    def record(self, name, codex=None):
        """The account record of the Claude folder `name` and the Codex home `codex`."""
        return account.current({'CLAUDE_CONFIG_DIR': str(self.dir / name),
                                'CODEX_HOME': str(self.dir / codex) if codex else ''})

    def lost(self, name='case', record=None, **meta):
        """A lost Claude session that started under `record` after the chat came to its first
        account. The runner reviews with Codex: no config and no argument says another tool."""
        ctx = self.case(name, orphan=False)
        ctx.argv = [arg for arg in ctx.argv if arg != '--codex']
        old = common.read_json(ctx.old / 'session.json')
        old.pop('executor_fallback_reason')
        common.write_json(ctx.old / 'session.json', {
            **old, 'executor': 'claude', 'argv': ctx.argv, 'cli_args': [],
            'account': record or self.record('A'), 'created': self.START + 10, **meta})
        return ctx

    def switch(self, ctx, *records):
        """The chat of the flow uses each of the records, in order; the id of the last switch."""
        with self.in_case(ctx):
            with flows.edit_flow(ctx.flow) as info:
                info['owner'] = 'chat-1'
            for n, record in enumerate(records):
                with mock.patch.object(common, 'now', return_value=self.START + 1000 * n):
                    self.assertTrue(chataccount.observe(ctx.flow, record, 'chat-1'))
            return flows.load_flow(ctx.flow)['account_switch']['id']

    @contextlib.contextmanager
    def fake_job(self):
        """This test process stands for each new supervisor; the environment that its job gets."""
        seen = {}

        def launch(argv, repo, log, sdir, env, force=None):
            seen.update(env)
            self.edit_state(sdir, status='running', pid=os.getpid(),
                            pid_token=common.process_token(os.getpid()))
            return types.SimpleNamespace(pid=os.getpid(), proc=object(), method='popen',
                                         attempts=[], poll=lambda: None)
        with mock.patch.object(jobs, 'launch_job', side_effect=launch):
            yield seen

    def resume_to(self, ctx, record=None, session=OLD, env=None):
        """resume_session in this process; (session.json of the new session, its job environment).
        `env` is the account record of this process."""
        sdir = ctx.state / 'sessions' / session
        with self.in_case(ctx), self.fake_job() as seen, \
                mock.patch.dict(os.environ, account.env_for(env or self.record('env'), {})):
            result = control.resume_session(sdir, common.read_json(sdir / 'session.json'), record)
        return common.read_json(Path(result['state_dir']) / 'session.json'), seen

    @staticmethod
    def journal_account(ctx):
        return common.read_json(ctx.old / 'ops' / 'resume.json')['data']['account']

    def lose(self, ctx, session):
        self.edit_state(ctx.state / 'sessions' / session, status='running', pid=GONE)

    def test_the_target_wins_over_the_environment(self):
        ctx, target = self.lost(), self.record('B', codex='cx')
        meta, env = self.resume_to(ctx, target)
        self.assertEqual((meta['account'], meta['argv']), (target, ctx.argv))
        self.assertEqual((env['CLAUDE_CONFIG_DIR'], env['CODEX_HOME']),
                         (target['claude_config_dir'], target['codex_home']))
        notes = [d['text'] for d in common.read_jsonl(
            self.new_sessions(ctx)[0] / 'decisions.jsonl') if d['text'].startswith('account:')]
        self.assertEqual(notes, [f'account: {account.label(target)}'])
        self.assertNotIn('follows_chat', meta)  # the chat has no switch
        self.assertEqual(kill.left_journals(ctx.state), [])

    def test_a_default_target_removes_the_variables_of_the_environment(self):
        ctx, target = self.lost(), account.current({})
        meta, env = self.resume_to(ctx, target, env=self.record('env', codex='cx'))
        self.assertEqual(meta['account'], target)
        self.assertEqual({'CLAUDE_CONFIG_DIR', 'CODEX_HOME'} & set(env), set())

    def test_with_no_switch_the_account_of_this_process_counts(self):
        ctx = self.lost()
        meta, _ = self.resume_to(ctx)
        self.assertEqual(meta['account'], self.record('env'))
        self.assertNotIn('follows_chat', meta)

    def observe(self, ctx, record, at, chat='chat-2'):
        """`chat` takes the flow over and records its account at the time `at`."""
        with self.in_case(ctx):
            with flows.edit_flow(ctx.flow) as info:
                info['owner'] = chat
            with mock.patch.object(common, 'now', return_value=at):
                self.assertTrue(chataccount.observe(ctx.flow, record, chat))
            return flows.load_flow(ctx.flow)

    def test_a_resume_before_the_first_switch_record_follows_the_next_switch(self):
        ctx = self.lost()
        self.observe(ctx, self.record('A'), self.START, chat='chat-1')
        with mock.patch.object(control, 'host_session_id', return_value='chat-2'):
            meta, _ = self.resume_to(ctx, env=self.record('B'))  # the new chat, before flow next
        self.assertEqual((meta['account'], meta['follows_chat']),
                         (self.record('B'), ['claude', 'codex']))
        self.observe(ctx, self.record('B'), meta['created'] + 10)  # after the start
        info = self.observe(ctx, self.record('C'), meta['created'] + 1000)
        self.assertIn('claude', chataccount.following(meta, info))

    def test_an_early_resume_gives_no_list_to_a_separate_account(self):
        for name, record, chat in (('a separate runner', self.record('S'), 'chat-2'),
                                   ('a command with no chat', self.record('A'), None)):
            with self.subTest(name):
                ctx = self.lost(name.replace(' ', '-'), record=record)
                self.observe(ctx, self.record('A'), self.START, chat='chat-1')
                with mock.patch.object(control, 'host_session_id', return_value=chat):
                    meta, _ = self.resume_to(ctx, env=self.record('B'))
                self.assertNotIn('follows_chat', meta)

    def test_a_session_of_the_chat_goes_to_the_new_account(self):
        ctx = self.lost()
        self.switch(ctx, self.record('A'), self.record('B'))
        meta, env = self.resume_to(ctx, env=self.record('A'))  # an old process: still on A
        self.assertEqual((meta['account'], meta['argv']), (self.record('B'), ctx.argv))
        self.assertEqual(env['CLAUDE_CONFIG_DIR'], self.record('B')['claude_config_dir'])
        self.assertEqual(meta['follows_chat'], ['claude', 'codex'])

    def test_a_separate_lost_runner_keeps_its_account_after_a_switch(self):
        ctx = self.lost(record=self.record('C'))
        self.switch(ctx, self.record('A'), self.record('B'))
        meta, env = self.resume_to(ctx, env=self.record('B'))
        self.assertEqual((meta['account'], meta['argv']), (self.record('C'), ctx.argv))
        self.assertEqual(env['CLAUDE_CONFIG_DIR'], self.record('C')['claude_config_dir'])
        self.assertNotIn('follows_chat', meta)  # no switch moved it

    def test_each_part_follows_alone(self):
        ctx = self.lost(record=self.record('C', codex='cx-a'))
        self.switch(ctx, self.record('A', codex='cx-a'), self.record('B', codex='cx-b'))
        meta, _ = self.resume_to(ctx)
        self.assertEqual(meta['account'], self.record('C', codex='cx-b'))
        self.assertEqual(meta['follows_chat'], ['codex'])

    def test_a_session_with_no_account_record_takes_the_account_of_the_chat(self):
        ctx = self.lost(account=None)
        self.switch(ctx, self.record('A'), self.record('B'))
        meta, _ = self.resume_to(ctx)
        self.assertEqual((meta['account'], meta['follows_chat']),
                         (self.record('B'), ['claude', 'codex']))

    def test_a_manual_resume_of_a_half_switched_session_uses_switch_json(self):
        # the holder alone says C: only the stored move of this session says D
        for name, stored, expected in (
                ('current', {}, 'D'), ('an older switch', {'switch': 'switch-0'}, 'C'),
                ('a damaged target', {'target': {'codex_home': 'x'}}, 'C')):
            with self.subTest(name):
                ctx = self.lost(name.replace(' ', '-'), record=self.record('C'))
                at = self.switch(ctx, self.record('A'), self.record('B'))
                common.write_json(ctx.old / chataccount.SWITCH_FILE, {
                    'switch': at, 'parts': ['claude'], 'target': self.record('D'), **stored})
                ctx.env['CLAUDE_CONFIG_DIR'] = self.record('A')['claude_config_dir']
                with self.fake_job() as env:
                    code, out = self.resume_here(ctx)  # AP resume from an old process
                self.assertEqual(code, 0, out)
                meta = common.read_json(Path(out['state_dir']) / 'session.json')
                self.assertEqual((meta['account'], meta['argv']),
                                 (self.record(expected), ctx.argv))
                self.assertEqual(env['CLAUDE_CONFIG_DIR'],
                                 self.record(expected)['claude_config_dir'])

    def test_a_new_argument_replaces_the_stored_target_until_the_launch(self):
        ctx = self.lost()
        with mock.patch.object(sessions, 'launch_reserved', side_effect=common.LockTimeout('x')):
            for record, stored in (('B', 'B'), (None, 'B'), ('C', 'C')):
                with self.assertRaises(common.LockTimeout):
                    self.resume_to(ctx, record and self.record(record))
                self.assertEqual(self.journal_account(ctx), self.record(stored))
        meta, _ = self.resume_to(ctx)  # no argument: the stored one
        self.assertEqual(meta['account'], self.record('C'))

    def test_a_newer_switch_replaces_the_stored_target_until_the_launch(self):
        ctx = self.lost()
        self.switch(ctx, self.record('A'), self.record('B'))
        with mock.patch.object(sessions, 'launch_reserved', side_effect=common.LockTimeout('x')), \
                self.assertRaises(common.LockTimeout):
            self.resume_to(ctx)
        self.assertEqual(self.journal_account(ctx), self.record('B'))
        with self.in_case(ctx):
            self.assertTrue(chataccount.observe(ctx.flow, self.record('C'), 'chat-1'))
        meta, _ = self.resume_to(ctx)
        self.assertEqual(meta['account'], self.record('C'))

    def test_the_stored_target_stays_after_the_launch(self):
        ctx = self.lost()
        with mock.patch.object(sessions, 'launch_supervisor', side_effect=common.LockTimeout('x')), \
                self.assertRaises(common.LockTimeout):
            self.resume_to(ctx, self.record('B'))  # session.json is there, no supervisor yet
        new = self.new_sessions(ctx)[0].name
        with mock.patch.object(control, 'record_step', side_effect=common.LockTimeout('busy')):
            meta, env = self.resume_to(ctx, self.record('C'))
        self.assertEqual((meta['account'], self.journal_account(ctx)), (self.record('B'),) * 2)
        self.assertEqual(env['CLAUDE_CONFIG_DIR'], self.record('B')['claude_config_dir'])
        meta, env = self.resume_to(ctx, self.record('C'))  # its supervisor runs: no second start
        self.assertEqual((meta['account'], env), (self.record('B'), {}))
        self.assertEqual([d.name for d in self.new_sessions(ctx)], [new])
        self.assertEqual(kill.left_journals(ctx.state), [])

    def test_the_parts_that_follow_the_chat(self):
        for name, record, argv, expected in (
                ('codex reviews', self.record('A'), [], ['claude', 'codex']),
                ('no codex review', self.record('A'), ['--external-review-tool=none'], ['claude']),
                ('a separate codex home', self.record('A', codex='cx'), [], ['claude'])):
            with self.subTest(name):
                ctx = self.lost(name.replace(' ', '-'), record=record)
                meta = common.read_json(ctx.old / 'session.json')
                common.write_json(ctx.old / 'session.json', {**meta, 'argv': ctx.argv + argv})
                self.switch(ctx, self.record('A'), self.record('B'))
                target = account.moved(record, self.record('B'), ['claude'])
                meta, _ = self.resume_to(ctx, target)
                self.assertEqual((meta['account'], meta['argv']), (target, ctx.argv + argv))
                self.assertEqual(meta['follows_chat'], expected)

    def test_a_later_resume_keeps_the_parts_that_follow_the_chat(self):
        ctx = self.lost()
        self.switch(ctx, self.record('A'), self.record('B'))
        self.resume_to(ctx, self.record('B'))
        first = self.new_sessions(ctx)[0].name
        self.lose(ctx, first)
        meta, _ = self.resume_to(ctx, session=first, env=self.record('A'))  # nothing moves
        self.assertEqual((meta['account'], meta['follows_chat'], meta['restore_from']),
                         (self.record('B'), ['claude', 'codex'], first))
        # the Codex home of the chat changes after that: the part that the first switch left alone
        with self.in_case(ctx):
            chataccount.observe(ctx.flow, self.record('B', codex='cx'), 'chat-1')
        second = next(d.name for d in self.new_sessions(ctx) if d.name != first)
        self.lose(ctx, second)
        meta, _ = self.resume_to(ctx, session=second, env=self.record('A'))
        self.assertEqual((meta['account'], meta['follows_chat']),
                         (self.record('B', codex='cx'), ['claude', 'codex']))


class ToolsUsed(kill.KillCase):

    def test_the_tools_whose_account_a_session_uses(self):
        repo = self.dir / 'repo'
        (repo / '.ralphex').mkdir(parents=True)
        config = repo / '.ralphex' / 'config'
        flag = '--external-review-tool'
        both, claude = ['claude', 'codex'], ['claude']
        with mock.patch.dict(os.environ, {'RALPHEX_CONFIG_DIR': str(self.dir / 'none')}):
            for executor, lines, argv, expected in (
                    ('claude', '', [], both), (None, '', [], both),
                    ('claude', 'external_review_tool = none', [], claude),
                    ('claude', 'external_review_tool = custom', [], claude),
                    ('claude', 'codex_enabled = false', [], claude),
                    ('claude', 'codex_enabled = false\nexternal_review_tool = codex', [], both),
                    ('claude', '', [f'{flag}=none'], claude), ('claude', '', [flag, 'none'], claude),
                    ('claude', 'external_review_tool = none', [f'{flag}=codex'], both),
                    ('claude', 'external_review_tool = none', [flag, 'codex'], both),
                    ('codex', '', [], ['codex']), ('codex', '', [f'{flag}=codex'], ['codex'])):
                with self.subTest(executor=executor, lines=lines, argv=argv):
                    config.write_text(lines + '\n', encoding='utf-8')
                    self.assertEqual(capabilities.tools_used(
                        {'executor': executor, 'repo': str(repo),
                         'argv': ['ralphex', '--no-color', self.plan, *argv]}), expected)
            config.write_text('\n', encoding='utf-8')  # Codex reviews a ralphex run here
            for executor, expected in (('claude', claude), (None, claude),
                                       ('codex', ['codex'])):
                with self.subTest(decide=executor):  # a decision model runs no review
                    self.assertEqual(capabilities.tools_used(
                        {'kind': 'decide', 'executor': executor, 'repo': str(repo),
                         'argv': ['claude', '-p', 'job']}), expected)
            config.unlink()
            config.mkdir()  # a config that cannot be read sets nothing
            self.assertEqual(capabilities.tools_used({'repo': str(repo)}), both)


class KilledAfterSpawn(ResumeCase):

    def test_a_kill_before_the_started_event_leaves_a_runner_that_resume_stops(self):
        ctx = self.case(orphan=False)
        # the crash point is in the supervisor: the run command itself ends well
        res = kill.run_cli(['run', '--plan', self.plan], ctx.state, 'proc.runner.started',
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


class KilledInsideSpawn(ResumeCase):

    def test_a_runner_with_no_recorded_pid_stops_the_resume_until_it_is_gone(self):
        ctx = self.case(orphan=False)
        self.start([*SLEEPER, '--no-color', OTHER_PLAN], self.dir)  # it does not hold this resume
        res = kill.run_cli(['run', '--plan', self.plan], ctx.state, 'proc.runner.spawned',
                           cwd=ctx.repo, env=ctx.env)
        self.assertEqual(res.returncode, 0, kill.explain(res))
        run = json.loads(res.stdout.strip().splitlines()[-1])['session']
        folder = ctx.state / 'sessions' / run

        def state():
            return common.read_json(folder / 'state.json')
        kill.wait_until(self, lambda: not common.pid_alive(state()['pid']),
                        what='the supervisor ends at the crash point')
        kill.wait_until(self, lambda: self.starts(ctx), what='the runner starts')
        self.assertEqual((state()['spawning'], state()['child_pid']), (True, None))
        meta = common.read_json(folder / 'session.json')
        orphans = [pid for pid, command in procinfo.process_list()
                   if control.runs_session(command, meta)]
        for pid in orphans:
            self.addCleanup(kill.stop_pid, pid)
        self.assertTrue(orphans)
        res = self.resume(ctx, session=run)
        self.assertEqual(res.returncode, 1, kill.explain(res))
        error = json.loads(res.stdout.strip().splitlines()[-1])['error']
        self.assertIn('no pid is recorded', error)
        self.assertIn(str(orphans[0]), error)
        self.assertEqual(len(self.starts(ctx)), 1)
        for pid in orphans:
            kill.stop_pid(pid)
        kill.wait_until(self, lambda: not any(common.pid_alive(p) for p in orphans),
                        what='the runner ends')
        self.resumed(ctx, run)
        kill.wait_until(self, lambda: len(self.starts(ctx)) > 1, what='the new runner starts')

    def test_processes_that_cannot_be_read_start_no_runner(self):
        ctx = self.case(orphan=False, spawning=True)
        with mock.patch.object(procinfo, 'process_list', return_value=None):
            error = self.assert_refused(ctx, self.resume_here(ctx))
        self.assertIn('cannot be read', error)


class Rebind(ResumeCase):
    """questions.rebind moves the open questions of one session, once."""

    def test_only_the_prompt_binding_changes(self):
        ctx = self.case(orphan=False)
        self.assertTrue(ctx.asked['shown'] and ctx.asked['deadline'])
        self.new_session(ctx)  # resume launches it before it moves the question
        self.assertEqual(self.rebind(ctx), [ctx.qid])
        moved = self.question(ctx)
        self.assertEqual(moved, {**ctx.asked, 'session': self.NEW, 'prompt_id': None,
                                 'rebound_from_prompt': 7, 'rebound_prompt': PROMPT_KEY})
        self.assertEqual(self.rebind(ctx), [ctx.qid])  # a rerun after a kill
        self.assertEqual(self.question(ctx), moved)

    def test_a_second_loss_keeps_the_prompt_of_the_first(self):
        ctx = self.case(orphan=False)
        self.new_session(ctx, pid=GONE)
        self.rebind(ctx)
        self.assertEqual(self.rebind(ctx, self.NEW, 'third'), [ctx.qid])
        q = self.question(ctx)
        self.assertEqual((q['session'], q['prompt_id'], q['rebound_from_prompt'],
                          q['rebound_prompt']), ('third', None, 7, PROMPT_KEY))

    def test_a_loss_after_the_prompt_came_again_moves_the_new_prompt(self):
        ctx = self.case(orphan=False)
        self.new_session(ctx, pid=GONE, status='waiting', waiting=dict(PROMPT, id=12))
        self.rebind(ctx)
        self.assertEqual(self.rebind(ctx, self.NEW, 'third'), [ctx.qid])
        q = self.question(ctx)
        self.assertEqual((q['session'], q['prompt_id'], q['rebound_from_prompt'],
                          q['rebound_prompt']), ('third', None, 12, PROMPT_KEY))

    def test_a_question_that_a_killed_resume_did_not_move_follows_the_next_resume(self):
        ctx = self.case(orphan=False)
        self.new_session(ctx, pid=GONE)  # it resumed OLD and was lost before the rebind
        third = common.make_dirs(ctx.state / 'sessions' / 'third')
        common.write_json(third / 'session.json', {'kind': ctx.kind, 'flow': ctx.flow,
                                                   'restore_from': self.NEW})
        common.write_json(third / 'state.json', {'status': 'running', 'pid': os.getpid()})
        self.assertEqual(self.rebind(ctx, self.NEW, 'third'), [ctx.qid])
        moved = self.question(ctx)
        self.assertEqual((moved['session'], moved['rebound_from_prompt']), ('third', 7))
        self.assertEqual(self.rebind(ctx), [])  # the late rerun of the first resume
        self.assertEqual(self.question(ctx), moved)

    def test_a_question_of_an_ended_session_does_not_move(self):
        ctx = self.case(orphan=False, status='failed')
        self.assertEqual(self.rebind(ctx), [])
        self.assertEqual(self.question(ctx)['state'], 'stale')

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


class GapCase(ResumeCase):
    """The question of a lost plan session, in this process, with a clock that the test moves."""

    def setUp(self):
        super().setUp()
        self.clock = common.now()
        patcher = mock.patch.object(questions, 'now', lambda: self.clock)
        patcher.start()
        self.addCleanup(patcher.stop)

    def gap(self, name='case', **kw):
        return self.case(name, kind='plan', orphan=False, **kw)

    def resumed_gap(self, name='case', answer=None, **state):
        """(case, folder of the session that resumes it): the question has moved. answer: the
        option that the user took before."""
        ctx = self.gap(name)
        if answer:
            self.answer(ctx, choice=answer)
        folder = self.new_session(ctx, **state)
        self.assertEqual(self.rebind(ctx), [ctx.qid])
        return ctx, folder

    def look(self, ctx, qid=None):
        """The view of a question (the first one) after a queue call."""
        with self.in_case(ctx):
            return next(q for q in questions.list_questions(ctx.flow)['questions']
                        if q['qid'] == (qid or ctx.qid))

    def answer(self, ctx, by='user', **flags):
        with self.in_case(ctx):
            return questions.answer(ctx.qid, by=by, **flags)

    def add(self, ctx, question='Pick a store', **kw):
        with self.in_case(ctx):
            return questions.add(ctx.flow, 'worker-2', question, 'fewer services', 'choice',
                                 recommend=1, **kw)

    def ask(self, folder, like=PROMPT, **fields):
        """The runner of the session asks a prompt: the old one again, with another id."""
        self.edit_state(folder, status='waiting', waiting={**like, 'id': 12, **fields})

    @staticmethod
    def inbox(folder):
        return {p.name: json.loads(p.read_text(encoding='utf-8'))
                for p in sorted((folder / 'inbox').glob('*.json'))}

    @staticmethod
    def notes(ctx):
        return [d['text'] for d in common.read_jsonl(
            ctx.state / 'flows' / ctx.flow / 'decisions.jsonl') if d['kind'] == 'note']


class GapBeforeTheResume(GapCase):

    def test_how_the_prompt_stands(self):
        ctx = self.gap()

        def stands():
            with self.in_case(ctx):
                return delivery.open_prompt_of(self.question(ctx))
        self.assertEqual(stands(), (delivery.PENDING, ctx.old, PROMPT))
        self.edit_state(ctx.old, pid=os.getpid(), pid_token=common.process_token(os.getpid()))
        self.assertEqual(stands(), (delivery.OPEN, ctx.old, PROMPT))
        if common.process_token(os.getpid()):  # a live process with the pid of the supervisor
            self.edit_state(ctx.old, pid_token='another start')
            self.assertEqual(stands(), (delivery.PENDING, ctx.old, PROMPT))
        self.edit_state(ctx.old, pid=GONE)
        folder = self.new_session(ctx)
        self.rebind(ctx)
        self.assertEqual(stands(), (delivery.PENDING, folder, None))
        self.ask(folder, question='Pick a cache')
        self.assertEqual(stands()[0], delivery.STALE)
        self.assertEqual(self.question(ctx)['state'], 'open')  # the sweep marks it, not the check
        self.ask(folder)
        self.assertEqual(stands(), (delivery.OPEN, folder, dict(PROMPT, id=12)))
        self.assertEqual(self.question(ctx)['prompt_id'], 12)

    def test_the_question_of_a_lost_session_stays_open(self):
        ctx = self.gap()
        with self.in_case(ctx):
            questions.extend(ctx.qid, never=True)
        for hours in (0, 0.1, 30):
            self.clock += hours * 3600
            q = self.look(ctx)
            self.assertEqual((q['state'], q['session'], q['prompt_id'], q['head']),
                             ('open', OLD, 7, True))
            self.assertNotIn('kept_answer', q)

    def test_a_lost_session_that_had_no_prompt_open_has_a_stale_question(self):
        ctx = self.gap(waiting=None, status='running')
        self.assertEqual(self.look(ctx)['state'], 'stale')

    def test_an_answer_is_kept_and_not_sent(self):
        ctx = self.gap()
        later = self.add(ctx, 'Which cache?', options=['Redis', 'Memory'])['qid']
        out = self.answer(ctx, choice=1, reason='simple')
        self.assertEqual((out['state'], out['sent'], out['answer']), ('open', False, None))
        kept = out['kept_answer']
        self.assertEqual((kept['choice'], kept['summary'], kept['by'], kept['reason']),
                         (1, 'SQLite', 'user', 'simple'))
        for _ in range(2):  # the queue calls that follow change nothing
            q = self.look(ctx)
            self.assertEqual((q['state'], q['kept_answer'], q['session']), ('open', kept, OLD))
        self.assertEqual(self.inbox(ctx.old), {})
        self.assertEqual(self.notes(ctx), [f'kept the answer of {ctx.qid}: SQLite'])
        self.assertEqual(kill.left_journals(ctx.state), [])
        # it does not wait for the user: the next question is the head
        with self.in_case(ctx):
            listed = questions.list_questions(ctx.flow)
            self.assertEqual((listed['head'], listed['open']), (later, 1))
            self.assertEqual(flows.queue_summary(ctx.flow)['head'], later)
            self.assertEqual([q['qid'] for q in waiting.open_questions(ctx.flow)], [later])
            questions.shown(later)
        self.assertIsNone(q['position'])
        self.assertIsNone(q['auto_answer_in_s'])
        self.assertIsNone(q['default_in_s'])

    def test_the_first_answer_wins(self):
        ctx = self.gap()
        first = self.answer(ctx, choice=1)
        self.assertEqual(self.answer(ctx, choice=1), first)  # the same command again
        self.assertEqual(len(self.notes(ctx)), 1)
        with self.in_case(ctx):
            again = questions.answer_reply(ctx.qid, 'SQLite')
            self.assertEqual((again['understood'], again['kept_answer']['choice']), (True, 1))
            for command in (lambda: questions.answer(ctx.qid, choice=2),
                            lambda: questions.answer(ctx.qid, choice=1, by='agent'),
                            lambda: questions.answer_reply(ctx.qid, 'Files'),
                            lambda: questions.shown(ctx.qid),
                            lambda: questions.extend(ctx.qid)):
                with self.assertRaisesRegex(questions.QuestionError,
                                            r'is answered \(by user: SQLite\)'):
                    command()
        self.assertEqual(self.look(ctx)['kept_answer']['choice'], 1)

    def test_a_question_that_is_not_asked_keeps_its_recommendation_once(self):
        ctx = self.gap()
        path = ctx.state / 'flows' / ctx.flow / 'questions' / 'q1.json'
        common.write_json(path, {**self.question(ctx), 'decision': 'decide', 'timeout': 0})
        for _ in range(3):
            q = self.look(ctx)
            self.assertEqual((q['state'], q['kept_answer']['reason']), ('open', timing.NOT_ASKED))
        self.assertEqual(len([n for n in self.notes(ctx) if 'kept the answer' in n]), 1)

    def test_a_deadline_in_the_gap_keeps_the_recommendation(self):
        ctx = self.gap()
        self.clock += 3600
        q = self.look(ctx)
        self.assertEqual((q['state'], q['kept_answer']['by'], q['kept_answer']['summary']),
                         ('open', 'auto', 'Files'))
        self.clock += 3600
        folder = self.new_session(ctx)
        self.rebind(ctx)
        self.ask(folder)
        self.assertEqual(self.look(ctx)['state'], 'answered')
        [msg] = self.inbox(folder).values()
        self.assertEqual((msg['send'], msg['by'], msg['recommended']), ('2\n', 'auto', True))
        self.assertAlmostEqual(msg['waited_min'], 60, delta=2)  # until it was taken, not sent

    def test_an_answer_that_a_kill_stopped_before_the_loss_is_kept(self):
        ctx = self.gap(pid=os.getpid())  # the supervisor still lives
        with queue.killed_at('answer.post.before'), self.assertRaises(queue.Killed):
            self.answer(ctx, choice=1)
        self.edit_state(ctx.old, pid=GONE)
        for point in ('answer.log.before', 'answer.save.before', 'answer.end'):
            with queue.killed_at(point), self.assertRaises(queue.Killed):
                self.look(ctx)
        q = self.look(ctx)
        self.assertEqual((q['state'], q['kept_answer']['summary']), ('open', 'SQLite'))
        self.assertEqual(self.inbox(ctx.old), {})
        self.assertEqual(self.notes(ctx), [f'kept the answer of {ctx.qid}: SQLite'])
        self.assertEqual(kill.left_journals(ctx.state), [])

    def test_a_prompt_has_one_question(self):
        ctx = self.gap()
        again = self.add(ctx, 'Which store?', session=OLD, prompt=7)
        self.assertEqual((again['qid'], again['question'], again['from']),
                         (ctx.qid, 'Pick a store', 'worker-2'))  # the worker that waits now
        self.assertTrue(again['shown'])


class GapAfterTheResume(GapCase):

    def test_a_runner_that_stays_quiet_keeps_the_question_open(self):
        ctx, folder = self.resumed_gap()
        with self.in_case(ctx):
            questions.extend(ctx.qid, never=True)
        for state in ({'status': 'starting', 'pid': None}, {'status': 'running'},
                      {'status': 'restarting'}, {'status': 'running', 'pid': GONE}):
            self.edit_state(folder, pid=os.getpid())
            self.edit_state(folder, **state)
            for hours in (0, 0.1, 30):
                self.clock += hours * 3600
                with self.subTest(state=state, hours=hours):
                    q = self.look(ctx)
                    self.assertEqual((q['qid'], q['state'], q['session'], q['prompt_id']),
                                     (ctx.qid, 'open', self.NEW, None))
        self.assertEqual(self.notes(ctx), ['more time to answer: no auto-answer'])

    def test_the_same_prompt_gives_the_question_its_new_id(self):
        ctx, folder = self.resumed_gap()
        self.ask(folder)
        q = self.look(ctx)
        self.assertEqual((q['qid'], q['state'], q['session'], q['prompt_id'], q['shown']),
                         (ctx.qid, 'open', self.NEW, 12, True))
        record = self.question(ctx)
        self.assertEqual({k for k in record if k.startswith('rebound')}, set())
        self.assertEqual((record['shown'], record['deadline']),
                         (ctx.asked['shown'], ctx.asked['deadline']))
        # the worker of the new session relays the prompt: no second question
        self.assertEqual(self.add(ctx, session=self.NEW, prompt=12)['qid'], ctx.qid)
        out = self.answer(ctx, choice=2)
        self.assertEqual((out['state'], out['sent']), ('answered', True))
        [msg] = self.inbox(folder).values()
        self.assertEqual((msg['send'], msg['prompt_id'], msg['qid']), ('2\n', 12, ctx.qid))

    def test_a_kept_answer_is_sent_once_when_the_same_prompt_appears(self):
        ctx, folder = self.resumed_gap(answer=1)
        for _ in range(2):
            self.assertEqual(self.look(ctx)['kept_answer']['summary'], 'SQLite')
        self.assertEqual(self.inbox(folder), {})
        self.ask(folder)
        for _ in range(3):
            q = self.look(ctx)
            self.assertEqual((q['state'], q['answer']['summary'], q['answer']['by']),
                             ('answered', 'SQLite', 'user'))
            self.assertEqual(q['delivered'], {'session': self.NEW, 'prompt_id': 12,
                                              'sent': 'SQLite'})
            self.assertNotIn('kept_answer', q)
            self.assertEqual({name: msg['send'] for name, msg in self.inbox(folder).items()},
                             {f'answer-{ctx.qid}.json': '1\n'})
        self.assertEqual(self.inbox(ctx.old), {})

    def test_a_prompt_that_came_before_the_move_gets_the_kept_answer_at_the_move(self):
        ctx = self.gap()
        self.answer(ctx, choice=1)
        folder = self.new_session(ctx)
        self.ask(folder)
        self.assertEqual(self.rebind(ctx), [ctx.qid])
        record = self.question(ctx)  # read with no queue call
        self.assertEqual((record['state'], record['session'], record['prompt_id']),
                         ('answered', self.NEW, 12))
        self.assertEqual([m['send'] for m in self.inbox(folder).values()], ['1\n'])

    def test_a_prompt_that_is_added_before_the_move_keeps_its_question(self):
        for answer in (None, 1):
            with self.subTest(answer=answer):
                ctx = self.gap(f'add-{answer}')
                if answer:
                    self.answer(ctx, choice=answer)
                folder = self.new_session(ctx)
                self.ask(folder)
                self.assertEqual(self.add(ctx, session=self.NEW, prompt=12)['qid'], ctx.qid)
                self.rebind(ctx)
                with self.in_case(ctx):
                    [q] = flows.flow_questions(ctx.flow)
                self.assertEqual((q['session'], q['prompt_id'], q['state']),
                                 (self.NEW, 12, 'answered' if answer else 'open'))
                self.assertEqual(len(self.inbox(folder)), 1 if answer else 0)

    def test_an_answer_after_the_move_is_kept_too(self):
        ctx, folder = self.resumed_gap()
        out = self.answer(ctx, choice=1)
        self.assertEqual((out['state'], out['sent'], out['kept_answer']['choice']),
                         ('open', False, 1))
        self.ask(folder)
        self.assertEqual(self.look(ctx)['state'], 'answered')
        self.assertEqual([m['send'] for m in self.inbox(folder).values()], ['1\n'])

    def test_a_kill_while_a_kept_answer_goes_out_sends_it_once(self):
        for point in ('answer.begin', 'answer.post.before', 'answer.post.done',
                      'answer.save.before', 'answer.end'):
            with self.subTest(point=point):
                ctx, folder = self.resumed_gap(point, answer=1)
                self.ask(folder)
                with queue.killed_at(point), self.assertRaises(queue.Killed):
                    self.look(ctx)
                q = self.look(ctx)
                self.assertEqual((q['state'], q['answer']['summary']), ('answered', 'SQLite'))
                self.assertEqual([m['send'] for m in self.inbox(folder).values()], ['1\n'])
                self.assertEqual(kill.left_journals(ctx.state), [])

    def test_another_prompt_ends_the_question_and_never_gets_its_answer(self):
        for n, other in enumerate(({'question': 'Pick a cache'}, {'options': ['Files', 'SQLite']},
                                   {'kind': 'question'},
                                   {'kind': 'text', 'question': None, 'prompt': 'Enter a name'})):
            for answer in (None, 1):
                with self.subTest(other=other, answer=answer):
                    ctx, folder = self.resumed_gap(f'case-{n}-{answer}', answer=answer)
                    self.ask(folder, **other)
                    q = self.look(ctx)
                    self.assertEqual((q['state'], q['stale_reason']),
                                     ('stale', 'the resumed session asked another question'))
                    self.assertIsNone(q['answer'])
                    self.ask(folder)  # also when the old prompt comes later
                    self.assertEqual(self.look(ctx)['state'], 'stale')
                    self.assertEqual(self.inbox(folder), {})
                    self.assertIn(f'question {ctx.qid} is stale: nothing sent', self.notes(ctx))
                    # the new prompt gets its own question
                    self.assertEqual(self.add(ctx, session=self.NEW, prompt=12)['qid'],
                                     f'{ctx.flow}.q2')

    def test_an_answer_to_another_prompt_is_not_sent(self):
        ctx, folder = self.resumed_gap()
        self.ask(folder, question='Pick a cache')
        out = self.answer(ctx, choice=1)
        self.assertEqual((out['state'], out['sent']), ('stale', False))
        self.assertEqual(self.inbox(folder), {})

    def test_the_end_of_the_session_closes_the_question(self):
        for status in ('done', 'failed', 'stopped'):
            for answer in (None, 1):
                with self.subTest(status=status, answer=answer):
                    ctx, folder = self.resumed_gap(f'{status}-{answer}', answer=answer)
                    # a runner that fails at its prompt leaves the prompt in the state
                    self.edit_state(folder, status=status,
                                    waiting=dict(PROMPT, id=12) if status == 'failed' else None)
                    q = self.look(ctx)
                    self.assertEqual((q['state'], q['stale_reason']),
                                     ('stale', f'the session ended ({status})'))
                    self.assertEqual(self.inbox(folder), {})

    def test_flow_stop_closes_the_question(self):
        for where in ('before', 'after'):
            for answer in (None, 1):
                with self.subTest(where=where, answer=answer):
                    name = f'{where}-{answer}'
                    # a session with no live supervisor: flow stop has no process to stop
                    ctx = self.resumed_gap(name, answer, pid=GONE)[0] if where == 'after' \
                        else self.gap(name)
                    if answer and where == 'before':
                        self.answer(ctx, choice=answer)
                    with self.in_case(ctx):
                        out = flowcmd.stop_flow(ctx.flow)
                    self.assertEqual((out['state'], out['cancelled']), ('stopped', [ctx.qid]))
                    q = self.look(ctx)
                    self.assertEqual((q['state'], q['stale_reason']),
                                     ('cancelled', 'flow stop: the flow stopped at once'))

    def test_the_end_of_a_session_in_a_flow_that_stops_leaves_the_question_to_flow_stop(self):
        ctx, folder = self.resumed_gap()
        with self.in_case(ctx), flows.edit_flow(ctx.flow) as info:
            info['state'] = 'stopping'
        self.edit_state(folder, status='stopped')
        self.assertEqual(self.look(ctx)['state'], 'open')
        with self.in_case(ctx):
            self.assertEqual(flowcmd.settle_stop(ctx.flow)['cancelled'], [ctx.qid])
        self.assertEqual(self.look(ctx)['state'], 'cancelled')

    def test_between_the_launch_and_the_move_the_question_stays_with_the_old_session(self):
        ctx = self.gap()
        res = self.resume(ctx, 'resume.rebind.before')
        self.assertEqual(res.returncode, kill.KILLED, kill.explain(res))
        [new] = self.new_sessions(ctx)
        self.assertTrue(common.session_active(common.read_json(new / 'state.json')))
        q = self.look(ctx)
        self.assertEqual((q['state'], q['session'], q['prompt_id']), ('open', OLD, 7))
        self.assertEqual(self.answer(ctx, choice=1)['kept_answer']['choice'], 1)
        out = self.resumed(ctx)
        self.assertEqual((out['session'], out['rebound']), (new.name, [ctx.qid]))
        q = self.look(ctx)
        self.assertEqual((q['state'], q['session'], q['kept_answer']['choice']),
                         ('open', new.name, 1))


class GapOfASentAnswer(GapCase):
    """The answer is in the inbox of the supervisor when it dies."""

    def answered(self):
        ctx = self.gap(pid=os.getpid())
        out = self.answer(ctx, choice=1)
        self.assertEqual((out['state'], out['sent']), ('answered', True))
        self.edit_state(ctx.old, pid=GONE)
        return ctx

    def test_an_answer_that_the_supervisor_never_sent_is_kept(self):
        ctx = self.answered()
        self.assertEqual(self.look(ctx)['state'], 'answered')
        folder = self.new_session(ctx)
        self.assertEqual(self.rebind(ctx), [ctx.qid])
        self.assertEqual(self.rebind(ctx), [ctx.qid])
        q = self.look(ctx)
        self.assertEqual((q['state'], q['kept_answer']['summary'], q['delivered']),
                         ('open', 'SQLite', None))
        self.ask(folder)
        q = self.look(ctx)
        self.assertEqual((q['state'], q['answer']['summary'], q['delivered']['session']),
                         ('answered', 'SQLite', self.NEW))
        self.assertEqual([m['send'] for m in self.inbox(folder).values()], ['1\n'])

    def test_an_answer_that_the_runner_got_stays_answered(self):
        ctx = self.answered()
        self.edit_state(ctx.old, status='running', waiting=None,
                        sent_answer={'qid': ctx.qid, 'prompt_id': 7})
        self.new_session(ctx)
        before = self.question(ctx)
        self.assertEqual(self.rebind(ctx), [])
        self.assertEqual(self.question(ctx), before)


class GapOfADraft(GapCase):
    """A draft question: its text is the draft, and its edit belongs to the session folder."""

    TEXT = '# Plan: Catalog\n\n- one page\n'
    EDIT = TEXT + '- каталог\n'

    def draft(self, folder, text=TEXT):
        for name in ('draft.md', 'draft-edited.md'):
            common.write_text_atomic(folder / name, text)
        return {'kind': 'draft', 'question': 'What would you like to do?',
                'actions': list(questions.DRAFT_ACTIONS),
                'draft_file': str(folder / 'draft.md'),
                'edited_file': str(folder / 'draft-edited.md'), 'queue': True}

    def draft_gap(self, name='case'):
        """A lost session whose prompt is a draft; its question replaces the fixture's one."""
        ctx = self.gap(name)
        self.edit_state(ctx.old, waiting={**self.draft(ctx.old), 'id': 8})
        ctx.qid = self.add(ctx, 'Accept the plan draft?', session=OLD, prompt=8)['qid']
        return ctx

    def resume_at(self, ctx, text=TEXT):
        folder = self.new_session(ctx)
        self.assertEqual(self.rebind(ctx), [ctx.qid])
        self.ask(folder, self.draft(folder, text))
        return folder

    def test_the_same_draft_is_the_same_prompt(self):
        ctx = self.draft_gap()
        self.answer(ctx, action='revise', text='split task 2')
        folder = self.resume_at(ctx)
        self.assertEqual(self.look(ctx)['state'], 'answered')
        self.assertEqual([m['send'] for m in self.inbox(folder).values()], ['2\nsplit task 2\n'])

    def test_another_draft_is_another_prompt(self):
        ctx = self.draft_gap()
        self.answer(ctx, action='accept')
        folder = self.resume_at(ctx, '# Plan: Catalog\n\n- two pages\n')
        self.assertEqual(self.look(ctx)['state'], 'stale')
        self.assertEqual(self.inbox(folder), {})

    def test_an_edit_goes_to_the_new_session(self):
        ctx = self.draft_gap()
        with self.assertRaisesRegex(flows.FlowError, 'still matches the draft'):
            self.answer(ctx, action='edited')
        self.assertNotIn('kept_answer', self.look(ctx))
        common.write_text_atomic(ctx.old / 'draft-edited.md', self.EDIT)
        self.assertEqual(self.answer(ctx, action='edited')['kept_answer']['action'], 'edited')
        folder = self.resume_at(ctx)
        self.assertEqual(self.look(ctx)['state'], 'answered')
        self.assertEqual([m['send'] for m in self.inbox(folder).values()], ['3\n'])
        self.assertEqual((folder / 'draft-edited.md').read_text(encoding='utf-8'), self.EDIT)
        self.assertEqual((folder / 'draft.md').read_text(encoding='utf-8'), self.TEXT)

    def test_an_edit_with_no_answer_yet_goes_along(self):
        ctx = self.draft_gap()
        common.write_text_atomic(ctx.old / 'draft-edited.md', self.EDIT)
        folder = self.resume_at(ctx)
        self.assertEqual(self.look(ctx)['state'], 'open')
        self.assertEqual((folder / 'draft-edited.md').read_text(encoding='utf-8'), self.EDIT)
        record = common.read_json(ctx.state / 'flows' / ctx.flow / 'questions' / 'q2.json')
        self.assertEqual((record['draft_file'], record['edited_file']),
                         (str(folder / 'draft.md'), str(folder / 'draft-edited.md')))

    def test_an_edit_that_is_gone_is_not_sent(self):
        ctx = self.draft_gap()
        common.write_text_atomic(ctx.old / 'draft-edited.md', self.EDIT)
        self.answer(ctx, action='edited')
        (ctx.old / 'draft-edited.md').unlink()
        folder = self.resume_at(ctx)
        q = self.look(ctx)
        self.assertEqual((q['state'], q['stale_reason']),
                         ('stale', 'the edited draft of its answer is gone'))
        self.assertEqual(self.inbox(folder), {})


class GapWithARunner(ResumeCase):
    """A real supervisor and a runner that asks: no queue call is needed for the new prompt."""

    def wait(self, ctx, ready, what):
        kill.wait_until(self, lambda: ready(self.question(ctx)), what=what)
        return self.question(ctx)

    @staticmethod
    def read(ctx):
        """What the runner read from its input."""
        path = Path(ctx.env['FAKE_ANSWERS'])
        return path.read_text(encoding='utf-8').split('\n')[:-1] if path.exists() else []

    def answer(self, ctx, choice):
        res = kill.run_cli(['question', 'answer', ctx.qid, '--choice', str(choice), '--by', 'user'],
                           ctx.state, cwd=ctx.repo, env=ctx.env)
        self.assertEqual(res.returncode, 0, kill.explain(res))
        return json.loads(res.stdout.strip().splitlines()[-1])

    def resume_and_ask(self, ctx, question):
        ctx.env['FAKE_ASK'] = question
        return ctx.state / 'sessions' / self.resumed(ctx)['session']

    @staticmethod
    def kinds(folder, *wanted):
        return [e['kind'] for e in common.read_jsonl(folder / 'events.jsonl')
                if e['kind'] in wanted]

    def receipts(self, ctx, folder):
        return [d['answer'] for d in common.read_jsonl(folder / 'decisions.jsonl')
                if d['kind'] == 'answer' and d.get('qid') == ctx.qid]

    def test_the_supervisor_binds_the_prompt_and_the_answer_reaches_the_runner(self):
        ctx = self.case(kind='plan', orphan=False)
        folder = self.resume_and_ask(ctx, 'Pick a store')
        q = self.wait(ctx, lambda q: q['prompt_id'] is not None, 'the question has its prompt')
        self.assertEqual((q['qid'], q['state'], q['session']), (ctx.qid, 'open', folder.name))
        self.assertEqual(common.read_json(folder / 'state.json')['waiting']['id'], q['prompt_id'])
        self.assertEqual(self.kinds(folder, 'prompt-restored', 'prompt-dropped'),
                         ['prompt-restored'])
        self.assertTrue(self.answer(ctx, 2)['sent'])
        kill.wait_until(self, lambda: self.read(ctx), what='the runner reads the answer')
        self.assertEqual(self.read(ctx), ['2'])

    def test_an_answer_of_the_gap_reaches_the_runner_once(self):
        ctx = self.case(kind='plan', orphan=False)
        self.assertEqual(self.answer(ctx, 1)['kept_answer']['summary'], 'SQLite')
        folder = self.resume_and_ask(ctx, 'Pick a store')
        kill.wait_until(self, lambda: self.read(ctx), what='the runner reads the answer')
        kill.wait_until(self, lambda: self.receipts(ctx, folder), what='the receipt')
        q = self.question(ctx)
        self.assertEqual((q['state'], q['answer']['summary'], q['session']),
                         ('answered', 'SQLite', folder.name))
        self.assertEqual((self.read(ctx), self.receipts(ctx, folder)), (['1'], ['SQLite']))
        self.assertEqual(len(list((ctx.state / 'flows' / ctx.flow / 'questions').glob('*.json'))), 1)

    def test_another_prompt_never_gets_the_answer_of_the_gap(self):
        ctx = self.case(kind='plan', orphan=False)
        self.answer(ctx, 1)
        folder = self.resume_and_ask(ctx, 'Pick a cache')
        q = self.wait(ctx, lambda q: q['state'] != 'open', 'the question ends')
        self.assertEqual((q['state'], q['stale_reason']),
                         ('stale', 'the resumed session asked another question'))
        st = common.read_json(folder / 'state.json')
        self.assertEqual((st['status'], st['waiting']['question']), ('waiting', 'Pick a cache'))
        self.assertEqual(self.kinds(folder, 'prompt-restored', 'prompt-dropped'),
                         ['prompt-dropped'])
        self.assertEqual((self.read(ctx), list((folder / 'inbox').iterdir())), ([], []))


class ResumedCommand(kill.KillCase):

    def test_a_session_that_is_not_here_ends_the_command(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            sessions.resumed_command('nowhere', '/bin/ralphex')
        self.assertIn('cannot resume nowhere', json.loads(out.getvalue())['error'])

    def test_an_old_session_with_few_keys(self):
        common.write_json(self.state / 'sessions' / OLD / 'session.json',
                          {'argv': [sys.executable, self.plan]})
        command, decisions = sessions.resumed_command(OLD, '/bin/ralphex')
        self.assertEqual(command, {'argv': [sys.executable, self.plan], 'cli_args': [],
                                   'policy': mock.ANY})
        self.assertTrue(command['policy'])
        self.assertEqual(decisions, [])


if __name__ == '__main__':
    unittest.main()
