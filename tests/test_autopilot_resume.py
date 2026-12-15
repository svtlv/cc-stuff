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
    account, capabilities, chataccount, common, control, flows, jobs, procinfo, questions)
import autopilot_ready  # noqa: E402
import test_autopilot_kill as kill  # noqa: E402  (a module import: its tests do not run twice)

OLD = '20261206-100000-run-0001'
# a plan description that ps and Windows show in another form than the argument itself
DESC = 'Add a "catalog" of crawlers\nwith one page – каталог'
GONE = 99_999_999  # no system gives a process this pid
PROMPT = dict(kill.STORE_PROMPT, id=7)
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


class ResumeRun(ResumeCase):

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

    def lose(self, ctx, session):
        self.edit_state(ctx.state / 'sessions' / session, status='running', pid=GONE)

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


if __name__ == '__main__':
    unittest.main()
