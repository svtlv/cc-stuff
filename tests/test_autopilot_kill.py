"""Kill safety: the step journal (journal.py) and the kill-test harness.

The harness runs a real process with AUTOPILOT_CRASH_AT, so it ends like SIGKILL (exit 137, no
finally block, no lock release). It checks the state folder, runs the same command again with
no kill and compares the end state with a twin run that had no kill. Every test uses its own
temporary state folder, never the user's.
"""
import argparse
import collections
import contextlib
import io
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'autopilot/skills/autopilot/scripts'
CLI = SCRIPTS / 'autopilot.py'
DRIVER_DOC = ROOT / 'autopilot/skills/autopilot/references/driver.md'
sys.path.insert(0, str(SCRIPTS))
from autopilot_driver import (  # noqa: E402
    backlog, chataccount, cleanup, common, delivery, designstart, epicmerge, flows, gate, gitlock,
    journal, layout, procinfo, publish, questions, runcmd, sessions, steps)
from autopilot_driver.supervisor import Supervisor  # noqa: E402
from autopilot_driver.worktree import porcelain_paths  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_ready  # noqa: E402
from test_autopilot_flows import DESIGN  # noqa: E402
from test_autopilot_steps import EPIC, GH, GLAB, PLAN, SMALL  # noqa: E402

KILLED = 137
STALE_S = 1  # AUTOPILOT_LOCK_STALE of a killed run, of its rerun and of the lock check
TEST_ONLY = ('AUTOPILOT_CRASH_AT', 'AUTOPILOT_LOCK_STALE')
HOST_VARS = ('CLAUDE_CODE_SESSION_ID', 'CODEX_THREAD_ID', 'ORCA_TERMINAL_HANDLE', 'TMUX_PANE',
             'WEZTERM_PANE', 'KITTY_WINDOW_ID', 'ITERM_SESSION_ID')
GIT_ID = {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t',
          'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@t'}


def child_env(state, crash=None, extra=None):
    """The environment of a child: its own state folder and the short stale time; the crash
    point when one is given. No host session variable, so no chat is woken. A None value in
    extra removes the variable."""
    env = {k: v for k, v in os.environ.items() if k not in TEST_ONLY + HOST_VARS}
    env.update(GIT_ID, AUTOPILOT_STATE_DIR=str(state), AUTOPILOT_LOCK_STALE=str(STALE_S),
               AUTOPILOT_LAUNCH_METHOD='popen',  # no test calls a real launchctl
               AUTOPILOT_SLEEP_GUARD='off',  # no test holds a real power assertion
               **(extra or {}))
    if crash:
        env['AUTOPILOT_CRASH_AT'] = crash
    return {k: v for k, v in env.items() if v is not None}


def run_process(argv, state, crash=None, cwd=None, env=None, timeout=120):
    return subprocess.run([str(a) for a in argv], cwd=cwd, env=child_env(state, crash, env),
                          capture_output=True, text=True, encoding='utf-8', errors='replace',
                          timeout=timeout, stdin=subprocess.DEVNULL)


def run_cli(args, state, crash=None, cwd=None, env=None, program=CLI, timeout=120):
    """The real CLI (autopilot.py), or another driver program, in a child process."""
    return run_process([sys.executable, program, *args], state, crash, cwd, env, timeout)


def explain(res):
    return f'exit {res.returncode}\nstdout: {res.stdout[-3000:]}\nstderr: {res.stderr[-3000:]}'


def state_problems(state_dir):
    """What a kill left unsound: an empty or bad JSON file, a bad line inside a log.

    A hidden file is the temp file of a killed write, never read. The part of a log after its
    last newline is a torn tail: the next append_jsonl repairs it, so it is allowed.
    """
    problems = []
    for path in sorted(Path(state_dir).rglob('*')):
        if not path.is_file() or path.name.startswith('.'):
            continue
        if path.suffix == '.json':
            raw = path.read_bytes()
            try:
                if not raw.strip():
                    raise ValueError('empty file')
                json.loads(raw.decode('utf-8'))
            except ValueError as exc:
                problems.append(f'{path}: {exc}')
        elif path.suffix == '.jsonl':
            for n, line in enumerate(path.read_bytes().split(b'\n')[:-1], 1):
                try:
                    whole = isinstance(json.loads(line.decode('utf-8')), dict)
                except ValueError:
                    whole = False
                if not whole:
                    problems.append(f'{path}:{n}: bad line {line[:80]!r}')
    return problems


def stuck_locks(state_dir, wait=None):
    """The lock files of the state folder that cannot be taken again after the stale time."""
    stuck = []
    with mock.patch.dict(os.environ, {'AUTOPILOT_LOCK_STALE': str(STALE_S)}):
        for path in sorted(Path(state_dir).rglob('*.lock')):
            try:
                with common.file_lock(path, wait=STALE_S + 4 if wait is None else wait):
                    pass
            except common.LockTimeout:
                stuck.append(str(path))
    return stuck


def left_journals(state_dir, kind=None):
    """The open journals in every ops/ folder of the state folder."""
    return [record for ops in sorted(Path(state_dir).rglob('ops')) if ops.is_dir()
            for record in journal.open_ops(ops, kind)]


def orphan_pids(state_dir):
    """The labelled children (common.run_quiet(label=...)) that the open journals hold: the
    children of a killed run, which may still run."""
    return [child['pid'] for record in left_journals(state_dir)
            for child in record.get('children') or []]


def wait_until(test, ready, timeout=60, what='the condition'):
    """Poll ready() until it is true; fail the test after timeout seconds."""
    deadline = time.monotonic() + timeout
    while not ready():
        if time.monotonic() >= deadline:
            test.fail(f'{what}: not reached in {timeout}s')
        time.sleep(0.1)


def reap(pids):
    """Stop the orphan children of a case that still run."""
    for pid in pids:
        stop_pid(pid)


def remove_folder(tmp):
    """Remove a TemporaryDirectory. Windows: a process that was just stopped can hold its files
    for a moment after its end, so try again for a short time. A supervisor that was stopped
    while it started its runner leaves a runner that no state.json names: stop it too."""
    start, looked = time.monotonic(), False
    while True:
        try:
            return tmp.cleanup()
        except PermissionError:
            waited = time.monotonic() - start
            if os.name != 'nt' or waited >= 20:
                raise
            if waited >= 2 and not looked:
                looked = True
                name = Path(tmp.name).name  # its random name: only this case uses it
                for pid, command in procinfo.process_list() or ():
                    if name in command and pid != os.getpid():
                        stop_pid(pid)
            time.sleep(0.1)


class KillCase(unittest.TestCase):
    """A test with its own temporary folder, state folder and plan path. `AP resume` looks at the
    processes of the whole machine, so a plan name that another test run has too can match."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(remove_folder, tmp)
        self.dir = Path(tmp.name).resolve()
        self.state = self.dir / 'state'
        self.plan = f'docs/plans/20261206-catalog-{self.dir.name}.md'
        # the mirror is on for the temporary repositories below this folder only
        patcher = mock.patch.dict(os.environ, {'AUTOPILOT_STATE_DIR': str(self.state),
                                               'AUTOPILOT_MIRROR_FENCE': str(self.dir)})
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in TEST_ONLY:
            os.environ.pop(name, None)  # patch.dict puts them back after the test

    def run_killed(self, args, point, state=None, cwd=None, env=None, program=CLI):
        """Run the CLI with AUTOPILOT_CRASH_AT=point; it must end there with exit code 137."""
        res = run_cli(args, state or self.state, crash=point, cwd=cwd, env=env, program=program)
        self.assertEqual(res.returncode, KILLED, f'crash point {point} not reached: '
                                                 + explain(res))
        return res

    def assert_state_sound(self, state_dir=None, lock_wait=None):
        """No empty or half-written state file, no bad log line, and every lock that a killed
        run held is taken again after the stale time."""
        state_dir = state_dir or self.state
        self.assertEqual(state_problems(state_dir), [])
        self.assertEqual(stuck_locks(state_dir, lock_wait), [], 'a lock stays held')


class Matrix:
    """Kill an operation at each of its crash points, check the state folder, run it again with
    no kill, and compare the end state with that of a twin run that had no kill.

    fixture(folder) builds a fresh case in an empty folder and returns its context (an object
    with .state, the state folder of the case); command(ctx, crash) runs the operation once and
    returns its CompletedProcess; snapshot(ctx) gives the end state to compare; cleanup(ctx)
    stops what a case leaves running (leaked supervisors, orphan children).
    operations: {kind: steps} of the journaled operations; extra: more crash points.
    """

    def __init__(self, test, fixture, command, snapshot, operations, extra=(), cleanup=None):
        self.test, self.fixture, self.command = test, fixture, command
        self.snapshot, self.operations, self.cleanup = snapshot, dict(operations), cleanup
        self.extra = list(extra)
        self.expected = None

    def points(self):
        """Every crash point of every operation (also its .closed point), then the extra ones."""
        out = [p for kind, steps in self.operations.items()
               for p in journal.crash_points(kind, steps)]
        return out + [p for p in self.extra if p not in out]

    def case(self, name):
        """A fresh case in its own folder (a second matrix of the same test gets new names)."""
        base = self.test.dir / 'matrix' / re.sub(r'[^A-Za-z0-9._-]', '_', name)
        folder, n = base, 1
        while folder.exists():
            n += 1
            folder = base.with_name(f'{base.name}-{n}')
        folder.mkdir(parents=True)
        return self.fixture(folder)

    def twin(self):
        """The end state of a run with no kill."""
        if self.expected is None:
            ctx = self.case('twin')
            try:
                res = self.command(ctx, None)
                self.test.assertEqual(res.returncode, 0, explain(res))
                self.test.assertEqual(left_journals(ctx.state), [])
                self.expected = self.snapshot(ctx)
            finally:
                if self.cleanup:
                    self.cleanup(ctx)
        return self.expected

    def run_point(self, point):
        """Kill at point, check, run again; raises AssertionError on any difference."""
        expected = self.twin()
        ctx = self.case(point)
        orphans = []
        try:
            killed = self.command(ctx, point)
            self.test.assertEqual(killed.returncode, KILLED,
                                  f'crash point {point} not reached: ' + explain(killed))
            orphans = orphan_pids(ctx.state)
            self.test.assert_state_sound(ctx.state)
            kind = point[:-len('.end')] if point.endswith('.end') else None
            if kind in self.operations:  # the declared steps are the steps a full run marks
                left = left_journals(ctx.state, kind)
                self.test.assertTrue(left, f'no {kind} journal at {point}')
                for record in left:
                    self.test.assertEqual(sorted(record['done']),
                                          sorted(self.operations[kind]), record['path'])
            again = self.command(ctx, None)
            self.test.assertEqual(again.returncode, 0, f'rerun after {point}: ' + explain(again))
            self.test.assert_state_sound(ctx.state)
            self.test.assertEqual(left_journals(ctx.state), [])
            self.test.assertEqual(self.snapshot(ctx), expected, f'end state after {point}')
        finally:
            reap(orphans)
            if self.cleanup:
                self.cleanup(ctx)

    def run_orphan(self, point, at_once, prepare=None, orphans=None):
        """Kill at proc.<label>.started: the child runs on, an orphan. Run the same command
        again at once while the orphan still runs (at_once), or after it ended; the end state
        is the twin's. prepare(ctx) changes a fresh case (a slow fake tool on PATH, so the
        orphan runs long enough); orphans(ctx) gives the pids of the orphans (default: the
        children that the open journals hold)."""
        expected = self.twin()
        ctx = self.case(f"{point}-{'at-once' if at_once else 'after'}")
        found = []
        try:
            if prepare:
                prepare(ctx)
            killed = self.command(ctx, point)
            self.test.assertEqual(killed.returncode, KILLED,
                                  f'crash point {point} not reached: ' + explain(killed))
            found = (orphans or (lambda c: orphan_pids(c.state)))(ctx)
            self.test.assertTrue(found, f'no orphan child at {point}')
            if at_once:
                self.test.assertTrue(any(common.pid_alive(pid) for pid in found),
                                     'the orphan ended before the rerun')
            else:
                wait_until(self.test, lambda: not any(common.pid_alive(p) for p in found),
                           what='the orphan ends')
                self.test.assert_state_sound(ctx.state)
            again = self.command(ctx, None)
            self.test.assertEqual(again.returncode, 0, f'rerun after {point}: ' + explain(again))
            self.test.assert_state_sound(ctx.state)
            self.test.assertEqual(left_journals(ctx.state), [])
            self.test.assertEqual(self.snapshot(ctx), expected, f'end state after {point}')
            return ctx, found, again
        finally:
            reap(found)
            if self.cleanup:
                self.cleanup(ctx)

    def run(self, points=None):
        points = list(points or self.points())
        for kind in self.operations:
            self.test.assertIn(f'{kind}.closed', points)
        for point in points:
            with self.test.subTest(point=point):
                self.run_point(point)


# A small journaled operation for the journal and harness tests: steps a and b leave effect
# files, record logs one line with the op_id. Each do() call adds a line to counter.jsonl, so a
# test sees a do that runs twice. argv: <work folder> <JSON options>.
TOY = r'''
import json, sys
from pathlib import Path
sys.path.insert(0, SCRIPTS)
from autopilot_driver import common, journal

work = Path(sys.argv[1])
opts = json.loads(sys.argv[2]) if len(sys.argv) > 2 else {}
steps = tuple(opts.get('steps', ('a', 'b', 'record')))
no_check = set(opts.get('no_check', ()))
log = common.state_root() / 'toy.jsonl'


def effect(name, **data):
    with open(work / 'counter.jsonl', 'a') as fh:
        fh.write(json.dumps({'do': name}) + '\n')
    common.atomic_write(work / 'effects' / name, json.dumps({'step': name, **data}))
    return {'step': name, **data}


def seen(name):
    if name in no_check:
        return None
    path = work / 'effects' / name
    return json.loads(path.read_text()) if path.exists() else None


folder = journal.ops_dir(flow='f1')
with journal.op_lock(folder, 'toy', 'k1'):
    j = journal.begin(folder, 'toy', 'k1', params={'n': opts.get('n', 1)}, steps=steps)
    a = j.step('a', lambda: effect('a'), check=lambda: seen('a'))
    j.step('b', lambda: effect('b', after=a['step']), check=lambda: seen('b'))

    def record():
        with open(work / 'counter.jsonl', 'a') as fh:
            fh.write(json.dumps({'do': 'record'}) + '\n')
        common.append_jsonl(log, {'t': 'now', 'op_id': j.op_id, 'text': 'toy done'})
        return {'logged': True}

    def recorded():
        return {'logged': True} if any(r.get('op_id') == j.op_id
                                       for r in common.read_jsonl(log)) else None

    j.step('record', record, check=recorded)
    out = {'resumed': j.resumed, 'how': {n: j.mark(n)['how'] for n in j.marked}}
    j.finish()
print(json.dumps(out))
'''.replace('SCRIPTS', repr(str(SCRIPTS)), 1)
TOY_STEPS = ('a', 'b', 'record')


class ToyOperation(KillCase):
    def setUp(self):
        super().setUp()
        self.toy = self.dir / 'toy_op.py'
        self.toy.write_text(TOY, encoding='utf-8')

    def fixture(self, folder):
        return types.SimpleNamespace(folder=folder, state=folder / 'state')

    def toy_command(self, **opts):
        def command(ctx, crash):
            return run_cli([ctx.folder, json.dumps(opts)], ctx.state, crash, program=self.toy)
        return command

    @staticmethod
    def snapshot(ctx):
        counter = ctx.folder / 'counter.jsonl'
        lines = counter.read_text().splitlines() if counter.exists() else []
        effects = ctx.folder / 'effects'
        return {
            'do': dict(collections.Counter(json.loads(line)['do'] for line in lines)),
            'effects': {p.name: json.loads(p.read_text()) for p in sorted(effects.iterdir())
                        if not p.name.startswith('.')} if effects.exists() else {},
            'records': common.read_jsonl(ctx.state / 'toy.jsonl'),
        }

    def matrix(self, **opts):
        return Matrix(self, self.fixture, self.toy_command(**opts), self.snapshot,
                      {'toy': opts.get('steps', TOY_STEPS)},
                      extra=('state-write.tmp', 'state-write.renamed'))


class JournalKills(ToyOperation):
    """The toy operation killed at every point resumes and repeats no side effect."""

    def test_a_run_with_no_kill_runs_every_step_once(self):
        res = run_cli([self.dir, '{}'], self.state, program=self.toy)
        self.assertEqual(res.returncode, 0, explain(res))
        self.assertEqual(json.loads(res.stdout), {
            'resumed': False, 'how': {'a': 'ran', 'b': 'ran', 'record': 'ran'}})
        ctx = types.SimpleNamespace(folder=self.dir, state=self.state)
        self.assertEqual(self.snapshot(ctx)['do'], {'a': 1, 'b': 1, 'record': 1})

    def test_a_kill_at_every_point_resumes_and_no_do_runs_twice(self):
        matrix = self.matrix()
        self.assertEqual(matrix.points(), [
            'toy.begin', 'toy.a.before', 'toy.a.done', 'toy.b.before', 'toy.b.done',
            'toy.record.before', 'toy.record.done', 'toy.end', 'toy.closed',
            'state-write.tmp', 'state-write.renamed'])
        matrix.run()
        self.assertEqual(matrix.expected['do'], {'a': 1, 'b': 1, 'record': 1})
        self.assertEqual(len(matrix.expected['records']), 1)

    def test_a_rerun_after_a_kill_resumes_the_journal(self):
        ctx = self.fixture(self.dir / 'case')
        ctx.folder.mkdir()
        command = self.toy_command()
        self.assertEqual(command(ctx, 'toy.b.before').returncode, KILLED)
        self.assert_state_sound(ctx.state)
        res = command(ctx, None)
        self.assertEqual(res.returncode, 0, explain(res))
        self.assertEqual(json.loads(res.stdout), {
            'resumed': True, 'how': {'a': 'ran', 'b': 'ran', 'record': 'ran'}})

    def test_a_kill_at_closed_logs_no_second_result(self):
        ctx = self.fixture(self.dir / 'case')
        ctx.folder.mkdir()
        command = self.toy_command()
        self.assertEqual(command(ctx, 'toy.closed').returncode, KILLED)
        self.assertEqual(left_journals(ctx.state), [])  # the journal is gone already
        res = command(ctx, None)
        self.assertEqual(res.returncode, 0, explain(res))
        # a new journal: every effect is found, the op_id finds the logged result
        self.assertEqual(json.loads(res.stdout), {
            'resumed': False, 'how': {'a': 'found', 'b': 'found', 'record': 'found'}})
        self.assertEqual(len(common.read_jsonl(ctx.state / 'toy.jsonl')), 1)

    def test_the_matrix_finds_a_step_that_repeats_its_side_effect(self):
        matrix = self.matrix(no_check=['b'])  # b cannot see its effect: a rerun does it again
        with self.assertRaisesRegex(AssertionError, 'end state after toy.b.done'):
            matrix.run_point('toy.b.done')
        matrix.run_point('toy.b.before')  # a kill before the effect is still fine

    def test_the_matrix_finds_a_declared_step_that_a_full_run_does_not_mark(self):
        matrix = self.matrix(steps=['a', 'b', 'record', 'c'])
        with self.assertRaisesRegex(AssertionError, 'toy-k1.json'):
            matrix.run_point('toy.end')

    def test_the_matrix_fails_on_a_point_that_the_command_does_not_reach(self):
        with self.assertRaisesRegex(AssertionError, 'crash point toy.c.before not reached'):
            self.matrix().run_point('toy.c.before')

    def test_the_matrix_needs_the_closed_point_of_every_operation(self):
        with self.assertRaises(AssertionError):
            self.matrix().run(points=['toy.begin'])


class Harness(KillCase):
    """run_killed and assert_state_sound on their own."""

    def repo(self):
        repo = self.dir / 'repo'
        repo.mkdir()
        autopilot_ready.configs(repo)
        for argv in (['init', '-q'], ['add', '.'], ['commit', '-q', '-m', 'init']):
            subprocess.run(['git', *argv], cwd=repo, check=True, capture_output=True,
                           env={**os.environ, **GIT_ID})
        return repo

    def test_run_killed_ends_the_real_cli_at_a_point_and_the_state_stays_sound(self):
        repo = self.repo()
        args = ['flow', 'start', '--kind', 'simple', '--task', 'add caching']
        env = dict(autopilot_ready.isolated(self.dir),
                   AUTOPILOT_CONFIG=str(self.dir / 'autopilot.config'))
        autopilot_ready.driver_off(env['AUTOPILOT_CONFIG'])  # no conductor: the state writes only
        self.run_killed(args, 'state-write.tmp', cwd=repo, env=env)
        self.assert_state_sound()
        self.assertEqual(list(self.state.rglob('flow.json')), [])  # killed before the rename
        res = run_cli(args, self.state, cwd=repo, env=env)
        self.assertEqual(res.returncode, 0, explain(res))
        flow = json.loads(res.stdout.strip().splitlines()[-1])['flow']
        self.assertTrue((self.state / 'flows' / flow / 'flow.json').is_file())
        self.assert_state_sound()

    def test_run_killed_fails_when_the_point_is_not_reached(self):
        with self.assertRaisesRegex(AssertionError, 'never.reached not reached'):
            self.run_killed(['policy'], 'never.reached', cwd=self.dir)

    def test_an_empty_or_bad_json_file_is_unsound(self):
        common.write_json(self.state / 'good.json', {'a': 1})
        self.assert_state_sound()
        (self.state / 'empty.json').write_text('')
        (self.state / 'sessions' / 's1').mkdir(parents=True)
        (self.state / 'sessions' / 's1' / 'state.json').write_text('{"status": "run')
        problems = state_problems(self.state)
        self.assertEqual(len(problems), 2, problems)
        self.assertIn('empty.json: empty file', problems[0])
        with self.assertRaises(AssertionError):
            self.assert_state_sound()

    def test_a_hidden_temp_file_of_a_killed_write_is_not_read(self):
        (self.state / 'ops').mkdir(parents=True)
        (self.state / 'ops' / '.merge-1.json.12.34.tmp').write_text('{"half')
        self.assert_state_sound()

    def test_a_log_may_end_with_a_torn_line_but_has_no_bad_line_inside(self):
        log = self.state / 'decisions.jsonl'
        common.append_jsonl(log, {'a': 1})
        with open(log, 'ab') as fh:
            fh.write(b'{"b": "torn')
        self.assert_state_sound()
        with open(log, 'ab') as fh:
            fh.write(b'\n{"c": 3}\n')
        self.assertEqual(len(state_problems(self.state)), 1)

    def test_a_lock_of_a_killed_run_is_taken_again(self):
        lock = self.state / 'flows' / 'f1' / 'git.lock'
        res = run_process([sys.executable, '-c', f'''
import sys; sys.path.insert(0, {str(SCRIPTS)!r})
from autopilot_driver import common
with common.file_lock({str(lock)!r}):
    common.crash_point('lock.held')
'''], self.state, crash='lock.held')
        self.assertEqual(res.returncode, KILLED, explain(res))
        self.assertTrue(lock.exists())
        self.assert_state_sound()
        self.assertFalse(lock.exists())

    def test_a_lock_that_stays_held_is_unsound(self):
        lock = self.state / 'flows' / 'f1' / 'git.lock'
        holder = subprocess.Popen([sys.executable, '-c', f'''
import sys, time; sys.path.insert(0, {str(SCRIPTS)!r})
from autopilot_driver import common
with common.file_lock({str(lock)!r}):
    print('held', flush=True)
    time.sleep(60)
'''], stdout=subprocess.PIPE, text=True, env=child_env(self.state))
        self.addCleanup(holder.stdout.close)
        self.addCleanup(holder.wait)
        self.addCleanup(holder.kill)
        self.assertEqual(holder.stdout.readline().strip(), 'held')
        self.assertEqual(stuck_locks(self.state, wait=STALE_S + 0.5), [str(lock)])


class JournalContract(KillCase):
    """journal.py in this process, with a small test operation."""

    STEPS = ('a', 'b')

    def setUp(self):
        super().setUp()
        self.folder = journal.ops_dir(flow='f1')

    def begin(self, params=None, **kw):
        """begin under the operation lock, which the test holds until its end."""
        lock = journal.op_lock(self.folder, 'toy', 'k1')
        lock.__enter__()
        self.addCleanup(lock.__exit__, None, None, None)
        kw.setdefault('steps', self.STEPS)
        return journal.begin(self.folder, 'toy', 'k1', params=params, **kw)

    def again(self, params=None, **kw):
        """begin once more while the lock is held (a resumed run in the same process)."""
        kw.setdefault('steps', self.STEPS)
        return journal.begin(self.folder, 'toy', 'k1', params=params, **kw)

    @property
    def path(self):
        return self.folder / 'toy-k1.json'

    def test_the_ops_folders_of_a_flow_a_session_and_neither(self):
        self.assertEqual(self.folder, self.state / 'flows' / 'f1' / 'ops')
        self.assertTrue(self.folder.is_dir())
        sdir = self.state / 'sessions' / 's1'
        self.assertEqual(journal.ops_dir(sdir=sdir), sdir / 'ops')
        self.assertEqual(journal.ops_dir(), self.state / 'ops')
        self.assertTrue((self.state / 'ops').is_dir())
        with self.assertRaises(journal.JournalError):
            journal.ops_dir(flow='f1', sdir=sdir)

    def test_a_full_run_marks_every_declared_step_and_leaves_no_journal(self):
        j = self.begin({'n': 1})
        self.assertFalse(j.resumed)
        self.assertEqual(j.step('a', lambda: {'sha': 'x'}), {'sha': 'x'})
        self.assertEqual(j.step('b', lambda: None), None)
        self.assertEqual(j.marked, list(self.STEPS))
        self.assertEqual(common.read_json(self.path)['done']['a']['how'], 'ran')
        j.finish()
        self.assertFalse(self.path.exists())
        self.assertEqual(journal.open_ops(self.folder), [])
        with self.assertRaises(journal.JournalError):
            j.step('a', lambda: 1)

    def test_a_marked_step_returns_its_stored_data_and_runs_no_do(self):
        self.begin({'n': 1}).step('a', lambda: {'sha': 'x'})
        j = self.again({'n': 1})
        self.assertTrue(j.resumed)
        do = mock.Mock()
        self.assertEqual(j.step('a', do), {'sha': 'x'})
        do.assert_not_called()

    def test_check_skips_a_step_whose_effect_is_visible(self):
        j = self.begin()
        do = mock.Mock()
        self.assertEqual(j.step('a', do, check=lambda: {'pr': 7}), {'pr': 7})
        do.assert_not_called()
        self.assertEqual(j.mark('a')['how'], 'found')
        self.assertEqual(j.step('b', lambda: 'made', check=lambda: False), 'made')
        self.assertEqual(j.mark('b')['how'], 'ran')

    def test_a_check_that_raises_runs_no_do(self):
        j = self.begin()
        do = mock.Mock()

        def unclear():
            raise RuntimeError('the lookup failed')
        with self.assertRaisesRegex(RuntimeError, 'lookup failed'):
            j.step('a', do, check=unclear)
        do.assert_not_called()
        self.assertIsNone(j.mark('a'))
        self.assertEqual(common.read_json(self.path)['done'], {})

    def test_a_step_outside_the_declared_steps_raises(self):
        j = self.begin()
        with self.assertRaisesRegex(journal.JournalError, "no step 'c'"):
            j.step('c', lambda: 1)

    def test_changed_params_with_no_marked_step_replace_the_journal(self):
        old = self.begin({'tip': 'aaa'})
        j = self.again({'tip': 'bbb'})
        self.assertFalse(j.resumed)
        self.assertEqual(j.params, {'tip': 'bbb'})
        self.assertNotEqual(j.op_id, old.op_id)
        record = common.read_json(self.path)
        self.assertEqual(record['superseded'], {'op_id': old.op_id, 'params': {'tip': 'aaa'},
                                                'done': [], 'reconciled': False})
        [line] = common.read_jsonl(self.folder / journal.OPS_LOG)
        self.assertEqual((line['event'], line['journal'], line['by'], line['params']),
                         ('superseded', 'toy-k1', j.op_id, {'tip': 'aaa'}))

    def test_changed_params_with_a_marked_step_raise_pending_operation_without_reconcile(self):
        self.begin({'tip': 'aaa'}).step('a', lambda: 1)
        before = self.path.read_bytes()
        with self.assertRaises(journal.PendingOperation) as caught:
            self.again({'tip': 'bbb'})
        self.assertIn('done: a', str(caught.exception))
        self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse((self.folder / journal.OPS_LOG).exists())

    def test_changed_params_with_a_marked_step_call_reconcile_first(self):
        self.begin({'tip': 'aaa'}).step('a', lambda: {'pushed': 'aaa'})
        seen = []

        def reconcile(old):
            # the old run is still on disk while it is settled
            seen.append((old.params, old.marked, old.mark('a')['data'],
                         common.read_json(self.path)['params']))
        j = self.again({'tip': 'bbb'}, reconcile=reconcile)
        self.assertEqual(seen, [({'tip': 'aaa'}, ['a'], {'pushed': 'aaa'}, {'tip': 'aaa'})])
        self.assertEqual((j.params, j.marked), ({'tip': 'bbb'}, []))
        self.assertEqual(common.read_json(self.path)['superseded']['reconciled'], True)
        [line] = common.read_jsonl(self.folder / journal.OPS_LOG)
        self.assertEqual((line['done'], line['reconciled']), (['a'], True))

    def test_a_reconcile_that_fails_changes_nothing(self):
        self.begin({'tip': 'aaa'}).step('a', lambda: 1)
        before = self.path.read_bytes()

        def reconcile(old):
            raise RuntimeError('cannot settle')
        with self.assertRaisesRegex(RuntimeError, 'cannot settle'):
            self.again({'tip': 'bbb'}, reconcile=reconcile)
        self.assertEqual(self.path.read_bytes(), before)

    def test_resume_false_treats_an_older_run_like_one_with_other_params(self):
        """A state that is data, not a param (a branch tip), changed since the older run."""
        self.begin({'branch': 'x'}, data={'tip': 'aaa'}).step('a', lambda: {'tip': 'aaa'})
        known = []
        with self.assertRaises(journal.PendingOperation):
            self.again({'branch': 'x'}, resume=lambda old: known.append(old.data) or False)
        self.assertEqual(known, [{'tip': 'aaa'}])
        self.assertTrue(self.again({'branch': 'x'}, resume=lambda old: True).resumed)
        seen = []
        j = self.again({'branch': 'x'}, data={'tip': 'ccc'}, resume=lambda old: False,
                       reconcile=lambda old: seen.append(old.marked))
        self.assertEqual((j.resumed, seen, j.data, j.marked), (False, [['a']], {'tip': 'ccc'}, []))
        self.assertEqual(j.record['superseded']['done'], ['a'])
        # no marked step: the older run is replaced with no reconcile
        again = self.again({'branch': 'x'}, data={'tip': 'ddd'}, resume=lambda old: False)
        self.assertEqual((again.resumed, again.data), (False, {'tip': 'ddd'}))

    def test_data_of_the_first_run_wins_and_store_keeps_more(self):
        j = self.begin({'qid': 'q1'}, data={'choice': 2})
        j.store(tip='abc')
        again = self.again({'qid': 'q1'}, data={'choice': 1})
        self.assertEqual(again.data, {'choice': 2, 'tip': 'abc'})

    def test_params_compare_as_json(self):
        self.begin({'paths': ('a', 'b')}).step('a', lambda: 1)
        self.assertTrue(self.again({'paths': ['a', 'b']}).resumed)

    def test_begin_needs_the_operation_lock(self):
        with self.assertRaisesRegex(journal.JournalError, 'hold op_lock'):
            journal.begin(self.folder, 'toy', 'k1', steps=self.STEPS)
        self.assertFalse(self.path.exists())

    def test_bad_names_raise(self):
        for kind, key, steps in (('Toy', None, ()), ('toy', '../x', ()), ('toy', None, ('A',)),
                                 ('toy', None, ('a', 'a'))):
            with self.subTest(kind=kind, key=key, steps=steps), \
                    self.assertRaises(journal.JournalError):
                with journal.op_lock(self.folder, kind, key):
                    journal.begin(self.folder, kind, key, steps=steps)

    def test_an_unreadable_journal_is_kept(self):
        self.path.write_text('{"kind": "toy", "par')
        with self.assertRaisesRegex(journal.JournalError, 'cannot be read'):
            self.begin()
        self.assertEqual(self.path.read_text(), '{"kind": "toy", "par')
        [listed] = journal.open_ops(self.folder, kind='other')
        self.assertEqual(listed['error'], 'unreadable journal')

    def sleeper(self, seconds):
        """A child of this test that sleeps; a thread reaps it, so its pid goes at its end."""
        proc = subprocess.Popen([sys.executable, '-c', f'import time; time.sleep({seconds})'])
        threading.Thread(target=proc.wait, daemon=True).start()
        self.addCleanup(stop_pid, proc.pid)
        return proc

    def orphan(self, j, proc, token=None):
        """Store proc as a child of step a that a killed run left (the journal on disk)."""
        j.record['children'] = [{'step': 'a', 'label': 'slow', 'pid': proc.pid,
                                 'token': token or common.process_token(proc.pid)}]
        j.save()
        return self.again({'n': 1})

    def test_a_labelled_child_of_a_step_is_stored_until_the_marker(self):
        j = self.begin({'n': 1})
        stored = []

        def do():
            code, out = common.run_quiet([sys.executable, '-c', 'import os; print(os.getpid())'],
                                         label='slow')
            stored.extend(common.read_json(self.path)['children'])
            return {'pid': int(out)}

        pid = j.step('a', do)['pid']
        [child] = stored
        self.assertEqual((child['step'], child['label'], child['pid']), ('a', 'slow', pid))
        self.assertIn('token', child)
        self.assertNotIn('children', common.read_json(self.path))  # the marker drops it
        self.assertEqual(common.CHILD_WATCH, [])
        common.run_quiet([sys.executable, '-c', 'pass'], label='slow')  # outside a step
        self.assertNotIn('children', common.read_json(self.path))

    def test_a_resumed_step_waits_for_a_live_orphan_before_its_check(self):
        proc = self.sleeper(1.5)
        j = self.orphan(self.begin({'n': 1}), proc)
        seen = []
        data = j.step('a', lambda: seen.append('do'),
                      check=lambda: seen.append(proc.poll()) or {'found': True})
        self.assertEqual((data, seen), ({'found': True}, [0]))  # the check came after its end
        self.assertNotIn('children', common.read_json(self.path))

    def test_a_pid_that_belongs_to_another_process_now_is_not_waited_for(self):
        proc = self.sleeper(30)
        j = self.orphan(self.begin({'n': 1}), proc, token='another start')
        started = time.monotonic()
        self.assertEqual(j.step('a', lambda: {'ran': True}), {'ran': True})
        self.assertLess(time.monotonic() - started, 5)
        self.assertIsNone(proc.poll())

    def test_an_orphan_that_runs_too_long_stops_the_step_before_its_check(self):
        proc = self.sleeper(30)
        j = self.orphan(self.begin({'n': 1}), proc)
        seen = []
        with mock.patch.object(journal, 'ORPHAN_WAIT_S', 0.3), \
                self.assertRaises(journal.OrphanRunning) as caught:
            j.step('a', lambda: seen.append('do'), check=lambda: seen.append('check'))
        self.assertIn(f'slow (pid {proc.pid}) of a stopped toy still runs', str(caught.exception))
        self.assertEqual(seen, [])
        self.assertEqual(len(common.read_json(self.path)['children']), 1)  # kept for a rerun

    def test_open_ops_lists_the_unfinished_journals_of_a_kind(self):
        self.begin({'n': 1}).step('a', lambda: 1)
        with journal.op_lock(self.folder, 'merge', '2'):
            journal.begin(self.folder, 'merge', '2', params={'sha': 'x'}, steps=('begin',))
        self.assertEqual([r['kind'] for r in journal.open_ops(self.folder)], ['toy', 'merge'])
        [merge] = journal.open_ops(self.folder, kind='merge')
        self.assertEqual((merge['key'], merge['params'], merge['path']),
                         ('2', {'sha': 'x'}, str(self.folder / 'merge-2.json')))
        self.assertEqual(journal.open_ops(self.dir / 'no-such-folder'), [])

    def test_op_id_is_stable_and_depends_on_kind_key_and_params(self):
        j = self.begin({'sha': 'x', 'paths': ('a',)})
        self.assertEqual(j.op_id, journal.op_id('toy', 'k1', {'paths': ['a'], 'sha': 'x'}))
        others = {journal.op_id('merge', 'k1', j.params), journal.op_id('toy', 'k2', j.params),
                  journal.op_id('toy', 'k1', {'sha': 'y', 'paths': ['a']})}
        self.assertNotIn(j.op_id, others)
        self.assertEqual(len(others), 3)
        self.assertRegex(journal.digest('repo', 'plan'), r'^[0-9a-f]{16}$')

    def test_crash_points_list_every_point_in_run_order(self):
        self.assertEqual(journal.crash_points('merge', ('begin', 'merge')), [
            'merge.begin', 'merge.begin.before', 'merge.begin.done', 'merge.merge.before',
            'merge.merge.done', 'merge.end', 'merge.closed'])

    def test_the_crash_points_fire_in_this_order(self):
        reached = []
        with mock.patch.object(common, 'crash_point', side_effect=reached.append):
            j = self.begin()
            j.step('a', lambda: 1)
            j.step('b', lambda: 2, check=lambda: 'there')
            j.finish()
        self.assertEqual([p for p in reached if p.startswith('toy.')],
                         journal.crash_points('toy', self.STEPS))


class OperationLock(KillCase):
    def setUp(self):
        super().setUp()
        self.folder = journal.ops_dir(flow='f1')

    def test_op_lock_blocks_a_second_holder(self):
        errors = []

        def second():
            try:
                with journal.op_lock(self.folder, 'merge', '2', wait=0.3):
                    errors.append('taken twice')
            except common.LockTimeout:
                errors.append('timeout')
        with journal.op_lock(self.folder, 'merge', '2') as path:
            self.assertEqual(path, self.folder / 'merge-2.lock')
            thread = threading.Thread(target=second)
            thread.start()
            thread.join()
        self.assertEqual(errors, ['timeout'])
        self.assertFalse((self.folder / 'merge-2.lock').exists())

    def test_a_killed_holders_lock_is_reacquired(self):
        res = run_process([sys.executable, '-c', f'''
import sys; sys.path.insert(0, {str(SCRIPTS)!r})
from autopilot_driver import common, journal
with journal.op_lock(journal.ops_dir(flow='f1'), 'merge', '2'):
    common.crash_point('merge.held')
'''], self.state, crash='merge.held')
        self.assertEqual(res.returncode, KILLED, explain(res))
        self.assertTrue((self.folder / 'merge-2.lock').exists())
        with mock.patch.dict(os.environ, {'AUTOPILOT_LOCK_STALE': '0.5'}):
            with journal.op_lock(self.folder, 'merge', '2', wait=10):
                pass

    def test_the_lock_is_released_after_an_error(self):
        with self.assertRaises(ValueError):
            with journal.op_lock(self.folder, 'merge', '2'):
                raise ValueError('step failed')
        with journal.op_lock(self.folder, 'merge', '2', wait=0):
            self.assertEqual(common.held_locks(), [self.folder / 'merge-2.lock'])
        self.assertEqual(common.held_locks(), [])


def lock_table():
    """{operation: (operation lock, also held)} of the lock table in the Kill Safety section of
    driver.md: the table under the header `| Operation | Operation lock | Also held |`."""
    text = DRIVER_DOC.read_text(encoding='utf-8').split('## Kill Safety', 1)[1].split('\n## ')[0]
    table = text.split('| Operation | Operation lock | Also held |\n', 1)[1].split('\n\n', 1)[0]
    rows = {}
    for line in table.splitlines()[1:]:  # after the |---| line
        cells = [c.strip() for c in line.strip().strip('|').split('|')]
        if len(cells) == 3:
            rows[cells[0]] = (cells[1], cells[2])
    return rows


class LockTable(KillCase):
    """One test per row of the lock table: the operation lock is taken first, git_lock second,
    the story publish lock inside them; the reverse order raises LockOrderError."""

    FLOW, SID = 'f1', '3'

    def git(self):
        return gitlock.git_lock(self.FLOW)

    def publish(self):
        return gitlock.publish_lock(self.FLOW, self.SID)

    def check_row(self, folder, kind, key, expected, inner=()):
        names = {self.git: 'git.lock', self.publish: f'publish-{self.SID}.lock'}
        with journal.op_lock(folder, kind, key, wait=1) as path, contextlib.ExitStack() as stack:
            self.assertEqual(path, expected)
            self.assertTrue(path.exists())
            for make in inner:  # each inner lock inside the ones before it
                stack.enter_context(make())
            self.assertEqual([p.name for p in common.held_locks()],
                             [expected.name, *(names[make] for make in inner)])
        self.assertEqual(common.held_locks(), [])
        for make in inner:  # never the other way round
            with make(), self.assertRaises(journal.LockOrderError):
                with journal.op_lock(folder, kind, key, wait=1):
                    pass

    def test_the_driver_doc_has_one_row_per_operation(self):
        self.assertEqual(list(lock_table()), [
            '`run --new-worktree`', 'single-run `publish`', 'story `publish`',
            '`design start`, `design worktree`', '`run --step`', '`design merge`',
            'queue answer', '`resume`', 'account switch', '`flow wake`'])

    def test_run_new_worktree(self):
        key = journal.digest('/repo', 'docs/plans/p.md')
        flow_ops = journal.ops_dir(flow=self.FLOW)
        self.check_row(flow_ops, 'new-worktree', key, flow_ops / f'new-worktree-{key}.lock',
                       inner=[self.git])
        self.check_row(journal.ops_dir(), 'new-worktree', key,
                       self.state / 'ops' / f'new-worktree-{key}.lock')
        self.assertIn('git_lock', lock_table()['`run --new-worktree`'][1])

    def test_single_run_publish(self):
        sdir = self.state / 'sessions' / 's1'
        self.check_row(journal.ops_dir(sdir=sdir), 'publish', None, sdir / 'ops' / 'publish.lock',
                       inner=[self.git])
        self.assertEqual(lock_table()['single-run `publish`'],
                         ('`sessions/<id>/ops/publish.lock`', '`git_lock` for the push'))

    def test_story_publish(self):
        ops = journal.ops_dir(flow=self.FLOW)
        self.check_row(ops, 'publish', self.SID, ops / f'publish-{self.SID}.lock',
                       inner=[self.publish])
        self.assertEqual(lock_table()['story `publish`'],
                         ('`flows/<flow>/ops/publish-<sid>.lock`', 'the story publish lock'))

    def test_design_start_and_design_worktree(self):
        ops = journal.ops_dir(flow=self.FLOW)
        self.check_row(ops, 'design-start', None, ops / 'design-start.lock', inner=[self.git])
        self.check_row(ops, 'design-worktree', self.SID, ops / f'design-worktree-{self.SID}.lock',
                       inner=[self.git])
        self.assertEqual(lock_table()['`design start`, `design worktree`'][1], '`git_lock`')

    def test_run_step(self):
        ops = journal.ops_dir(flow=self.FLOW)
        self.check_row(ops, 'run-step', self.SID, ops / f'run-step-{self.SID}.lock',
                       inner=[self.git])
        self.assertIn('mark-running', lock_table()['`run --step`'][0])

    def test_design_merge(self):
        ops = journal.ops_dir(flow=self.FLOW)
        self.check_row(ops, 'merge', self.SID, ops / f'merge-{self.SID}.lock',
                       inner=[self.git, self.publish])
        self.assertEqual(lock_table()['`design merge`'][1],
                         '`git_lock` and the story publish lock')

    def test_queue_answer(self):
        ops = journal.ops_dir(flow=self.FLOW)
        qid = f'{self.FLOW}.q4'
        self.check_row(ops, 'answer', qid, ops / f'answer-{qid}.lock')
        self.assertEqual(lock_table()['queue answer'][1], 'none')
        self.assertIn('inside the queue lock', lock_table()['queue answer'][0])
        with questions.queue_lock(self.FLOW), journal.op_lock(ops, 'answer', qid, wait=1):
            self.assertEqual([p.name for p in common.held_locks()],
                             ['questions.lock', f'answer-{qid}.lock'])

    def test_flow_wake(self):
        ops = journal.ops_dir(flow=self.FLOW)
        self.check_row(ops, 'wake', None, ops / 'wake.lock')
        self.assertEqual(lock_table()['`flow wake`'][1], 'none')

    def test_resume(self):
        sdir = self.state / 'sessions' / 's1'
        ops = journal.ops_dir(sdir=sdir)
        self.check_row(ops, 'resume', None, sdir / 'ops' / 'resume.lock', inner=[self.git])
        self.assertEqual(lock_table()['`resume`'][0], '`sessions/<old id>/ops/resume.lock`')
        with journal.op_lock(ops, 'resume', wait=1), questions.queue_lock(self.FLOW):
            self.assertEqual([p.name for p in common.held_locks()],
                             ['resume.lock', 'questions.lock'])

    def test_account_switch(self):
        sdir = self.state / 'sessions' / 's1'
        ops, resume = journal.ops_dir(flow=self.FLOW), journal.ops_dir(sdir=sdir)
        self.check_row(ops, 'account-switch', None, ops / 'account-switch.lock')
        self.check_row(resume, 'account-switch', None, sdir / 'ops' / 'account-switch.lock')
        own, also = lock_table()['account switch']
        self.assertIn('`flows/<flow>/ops/`', own)
        self.assertIn('`sessions/<id>/move.lock`', also)
        with journal.op_lock(ops, 'account-switch', wait=0), \
                common.file_lock(sdir / chataccount.MOVE_LOCK, wait=0), \
                journal.op_lock(resume, 'resume', wait=1), self.git():
            self.assertEqual([p.name for p in common.held_locks()],
                             ['account-switch.lock', 'move.lock', 'resume.lock', 'git.lock'])

    def test_an_operation_lock_inside_git_lock_names_both(self):
        with self.git(), self.assertRaisesRegex(journal.LockOrderError,
                                                r'merge-3\.lock before .*git\.lock'):
            with journal.op_lock(journal.ops_dir(flow=self.FLOW), 'merge', self.SID):
                pass
        self.assertEqual(common.held_locks(), [])


def git_out(cwd, *args):
    return subprocess.run(['git', *args], cwd=cwd, check=True, capture_output=True, text=True,
                          encoding='utf-8', env={**os.environ, **GIT_ID}).stdout.strip()


def executable(path, source):
    """A Python fixture that a child can start: a .py file on Windows, else a script."""
    if os.name == 'nt':
        path = path.with_suffix('.py')
        path.write_text(source, encoding='utf-8')
    else:
        path.write_text(f'#!{sys.executable}\n' + source, encoding='utf-8')
        path.chmod(0o755)
    return path


# the runner of a killed run's session: it stays alive until the case stops it
RUNNER = """import sys, time
if '--version' in sys.argv:
    print('ralphex v1.7.0-windows.4')
    sys.exit(0)
print('--- task iteration 1 ---', flush=True)
time.sleep(600)
"""
# the model CLIs that the launch checks: logged in, never the real ones
MODEL_CLI = """import json, sys
if '--version' in sys.argv:
    print('cli 0.169.0')
elif 'auth' in sys.argv:
    print(json.dumps({'loggedIn': True}))
else:
    print('No findings.')
"""
PLAN_REL = 'docs/plans/20261201-add-cache.md'
# git with a slow worktree add: the child that a killed run started is still at work when the
# rerun comes. It logs its pid, so a second add shows as a second line.
SLOW_GIT = """import os, subprocess, sys, time
args = sys.argv[1:]
if args[:2] == ['worktree', 'add']:
    with open(os.environ['FAKE_CHILD_LOG'], 'a') as fh:
        fh.write(f'{os.getpid()}\\n')
    time.sleep(float(os.environ['FAKE_SLOW_S']))
sys.exit(subprocess.call([os.environ['FAKE_REAL_GIT'], *args]))
"""
SLOW_S = '3'  # how long a slow fake child works: longer than the start of the rerun


def logged_pids(folder):
    """The pids that the slow fake children logged (FAKE_CHILD_LOG)."""
    path = Path(folder) / 'children.log'
    return [int(n) for n in path.read_text().split()] if path.exists() else []


def supervisors(state):
    """The pids of the supervisor processes of a state folder that run now (POSIX ps)."""
    out = subprocess.run(['ps', '-ax', '-o', 'pid=,command='], capture_output=True, text=True,
                         check=True).stdout
    return [int(line.split(None, 1)[0]) for line in out.splitlines()
            if '_supervise' in line and str(state) in line]


def stop_pid(pid):
    """Kill a leaked supervisor or runner and its group (never the group of this test)."""
    if not pid or not common.pid_alive(pid):
        return
    if os.name != 'nt':
        with contextlib.suppress(OSError):
            if os.getpgid(pid) == os.getpgid(0):
                os.kill(pid, signal.SIGKILL)
                return
    common.kill_tree(pid, graceful=False)
    end = time.monotonic() + 10  # Windows: the temp folder can go only after the process ended
    while os.name == 'nt' and common.pid_alive(pid) and time.monotonic() < end:
        time.sleep(0.05)


def stop_sessions(state):
    """Stop the supervisors and runners that the sessions of a case left running."""
    for path in sorted(Path(state).glob('sessions/*/state.json')):
        st = common.read_json(path, {}) or {}
        for pid in (st.get('pid'), st.get('child_pid')):
            stop_pid(pid)


class RunNewWorktree(KillCase):
    """run --new-worktree killed at every crash point: the same command continues, also after
    the restore step took the plan out of the source checkout, and starts one session."""

    def fixture(self, folder, flow=True):
        """A repository on master with a flow (its baseline: wip.txt), then the flow changes:
        the plan, a new file, a changed file and a deleted file. The runner only waits."""
        folder.mkdir(parents=True, exist_ok=True)
        repo, tools = folder / 'repo', folder / 'bin'
        repo.mkdir()
        tools.mkdir()
        for name in ('claude', 'codex'):
            executable(tools / name, MODEL_CLI)
        none = str(folder / 'none')
        env = {'AUTOPILOT_CLI': str(executable(folder / 'runner', RUNNER)),
               'AUTOPILOT_NO_ROUTER': '1', 'AUTOPILOT_CODEX_LOGIN_OK': '1',
               'AUTOPILOT_BACKOFF': '0', 'AUTOPILOT_WAKE': 'off', 'RALPHEX_CONFIG_DIR': none,
               'AGROUTER_CONFIG_DIR': none, 'AUTOPILOT_CONFIG': str(folder / 'autopilot.config'),
               'PYTHONUTF8': '1', 'TMUX': None, 'KITTY_LISTEN_ON': None,
               'PATH': autopilot_ready.tool_path(str(tools) + os.pathsep + os.environ['PATH'])}
        # the test runs the session of its flow itself: no conductor
        autopilot_ready.driver_off(env['AUTOPILOT_CONFIG'])
        if os.name == 'nt':  # the model CLIs of the case are .py files
            env['PATHEXT'] = os.environ.get('PATHEXT', '') + os.pathsep + '.PY'
        git_out(folder, 'init', '-q', '-b', 'master', str(repo))
        autopilot_ready.configs(repo)
        (repo / 'README.md').write_text('readme\n', encoding='utf-8')
        (repo / 'gone.txt').write_text('gone\n', encoding='utf-8')
        git_out(repo, 'add', '.')
        git_out(repo, 'commit', '-qm', 'init')
        (repo / 'wip.txt').write_text('before the flow\n', encoding='utf-8')
        ctx = types.SimpleNamespace(folder=folder, repo=repo, state=folder / 'state', env=env,
                                    flow=None)
        if flow:
            res = run_cli(['flow', 'start', '--kind', 'simple', '--task', 'add caching'],
                          ctx.state, cwd=repo, env=env)
            self.assertEqual(res.returncode, 0, explain(res))
            ctx.flow = json.loads(res.stdout.strip().splitlines()[-1])['flow']
        (repo / 'docs/plans').mkdir(parents=True)
        (repo / PLAN_REL).write_text('# Plan: Add the cache\n\n### Task 1: a\n- [ ] a\n',
                                     encoding='utf-8')
        (repo / 'src').mkdir()
        (repo / 'src/new.py').write_text('print(1)\n', encoding='utf-8')
        (repo / 'README.md').write_text('changed in the flow\n', encoding='utf-8')
        (repo / 'gone.txt').unlink()
        return ctx

    def command(self, ctx, crash, *more):
        args = ['run', '--plan', PLAN_REL, '--new-worktree', *more] + \
            (['--flow', ctx.flow] if ctx.flow else [])
        return run_cli(args, ctx.state, crash, cwd=ctx.repo, env=ctx.env)

    @staticmethod
    def cleanup(ctx):
        stop_sessions(ctx.state)

    def snapshot(self, ctx):
        """The end state: worktrees, the new commits, the source checkout, the sessions."""
        repo, case = ctx.repo, str(ctx.folder)

        def norm(value):
            return no_case(value, case) if isinstance(value, str) else value

        trees, path = [], None
        for line in git_out(repo, 'worktree', 'list', '--porcelain').splitlines():
            if line.startswith('worktree '):
                path = line[len('worktree '):]
            elif line.startswith('branch '):
                trees.append((norm(path), line[len('branch refs/heads/'):]))
        others = [branch for _, branch in trees if branch != 'master']
        sessions_dir = ctx.state / 'sessions'
        folders = sorted(sessions_dir.iterdir()) if sessions_dir.is_dir() else []
        found = []
        for d in folders:
            meta = common.read_json(d / 'session.json', {}) or {}
            st = common.read_json(d / 'state.json', {}) or {}
            wt = meta.get('worktree') or {}
            found.append({
                'kind': meta.get('kind'), 'target': meta.get('target'),
                'repo': norm(meta.get('repo')), 'source_repo': norm(meta.get('source_repo')),
                'worktree': {k: norm(wt.get(k)) for k in (
                    'path', 'branch', 'reused', 'copied', 'removed', 'moved', 'kept_here',
                    'restore_problems')},
                'registered': bool(st.get('pid')), 'alive': common.pid_alive(st.get('pid')),
                'decisions': [norm(r.get('text')) for r in common.read_jsonl(d / 'decisions.jsonl')],
            })
        return {
            'worktrees': trees,
            'commits': {b: git_out(repo, 'log', '--format=%s', f'master..{b}').splitlines()
                        for b in others},
            'committed': {b: sorted(git_out(repo, 'show', '--name-status', '--format=', b)
                                    .splitlines()) for b in others},
            'source': {'dirty': sorted(porcelain_paths(repo)),
                       'plan': (repo / PLAN_REL).exists(),
                       'README.md': (repo / 'README.md').read_text(encoding='utf-8'),
                       'gone.txt': (repo / 'gone.txt').exists(), 'src': (repo / 'src').exists()},
            'sessions': found,
        }

    def matrix(self):
        return Matrix(self, self.fixture, self.command, self.snapshot,
                      {'new-worktree': runcmd.NEW_WORKTREE_STEPS},
                      extra=('state-write.tmp', 'state-write.renamed', 'proc.worktree-add.started',
                             'proc.supervisor.started'), cleanup=self.cleanup)

    @staticmethod
    def slow_git(ctx):
        """git on PATH with a slow worktree add (SLOW_S), which logs its pid."""
        tools = ctx.folder / 'slow'
        tools.mkdir()
        executable(tools / 'git', SLOW_GIT)
        ctx.env.update(PATH=str(tools) + os.pathsep + ctx.env['PATH'],
                       FAKE_REAL_GIT=shutil.which('git'), FAKE_SLOW_S=SLOW_S,
                       FAKE_CHILD_LOG=str(ctx.folder / 'children.log'))
        if os.name == 'nt':
            ctx.env['PATHEXT'] = os.environ.get('PATHEXT', '') + os.pathsep + '.PY'

    @staticmethod
    def attempts(ctx):
        """The runner attempts that the supervisors of the case started (output.log headers)."""
        return sum(log.read_text(encoding='utf-8').count('===== autopilot attempt')
                   for log in ctx.state.glob('sessions/*/output.log'))

    def test_a_kill_at_every_point_ends_like_a_run_with_no_kill(self):
        matrix = self.matrix()
        self.assertIn('new-worktree.launch.done', matrix.points())
        self.assertIn('new-worktree.restore.done', matrix.points())
        self.assertIn('proc.worktree-add.started', matrix.points())
        matrix.run()
        end = matrix.expected
        self.assertEqual([b for _, b in end['worktrees']], ['master', 'add-cache'])
        self.assertEqual(end['commits'], {'add-cache': ['add plan and flow changes: add-cache']})
        self.assertEqual(end['committed']['add-cache'], [
            'A\tdocs/plans/20261201-add-cache.md', 'A\tsrc/new.py', 'D\tgone.txt',
            'M\tREADME.md'])
        # the moved files went back to HEAD here; the file of the baseline stays
        self.assertEqual(end['source'], {'dirty': ['wip.txt'], 'plan': False,
                                         'README.md': 'readme\n', 'gone.txt': True,
                                         'src': False})
        [session] = end['sessions']
        self.assertEqual((session['kind'], session['target'], session['registered'],
                          session['alive']), ('run', PLAN_REL, True, True))
        self.assertEqual(session['worktree']['moved'], [
            'README.md', PLAN_REL, 'gone.txt', 'src/new.py'])
        self.assertEqual(sum(t.startswith('moved 4 file(s)') for t in session['decisions']), 1)

    def test_an_orphan_git_worktree_add_ends_before_the_rerun_checks_the_worktree(self):
        """The killed run's git worktree add runs on. The rerun waits for it (the journal holds
        its pid), at once while it works and after it ended, and runs no second add."""
        matrix = self.matrix()
        for at_once in (True, False):
            with self.subTest(at_once=at_once):
                ctx, found, again = matrix.run_orphan('proc.worktree-add.started', at_once,
                                                      prepare=self.slow_git)
                self.assertEqual(logged_pids(ctx.folder), found)
                self.assertTrue(json.loads(again.stdout.strip().splitlines()[-1])['resumed'])

    @unittest.skipIf(os.name == 'nt', 'needs SIGSTOP and ps')
    def test_an_orphan_supervisor_that_registers_late_exits_and_one_runner_runs(self):
        """The killed launch's supervisor is held before it registers, the rerun starts its
        own: the late one then finds a live registered supervisor and exits with no write."""
        matrix = self.matrix()
        expected = matrix.twin()
        ctx = matrix.case('late-supervisor')
        self.addCleanup(self.cleanup, ctx)
        killed = self.command(ctx, 'proc.supervisor.started')
        self.assertEqual(killed.returncode, KILLED, explain(killed))
        [orphan] = supervisors(ctx.state)
        self.addCleanup(stop_pid, orphan)
        os.kill(orphan, signal.SIGSTOP)
        try:
            [sdir] = list((ctx.state / 'sessions').iterdir())
            self.assertNotIn('pid', common.read_json(sdir / 'state.json'))  # not registered
            again = self.command(ctx, None)
        finally:
            os.kill(orphan, signal.SIGCONT)
        self.assertEqual(again.returncode, 0, explain(again))
        out = json.loads(again.stdout.strip().splitlines()[-1])
        st = common.read_json(sdir / 'state.json')
        self.assertNotEqual(st['pid'], orphan)
        self.assertEqual(out['supervisor_pid'], st['pid'])
        wait_until(self, lambda: not common.pid_alive(orphan), what='the late supervisor exits')
        self.assertEqual(common.read_json(sdir / 'state.json')['pid'], st['pid'])
        self.assertEqual(self.attempts(ctx), 1)
        self.assert_state_sound(ctx.state)
        self.assertEqual(self.snapshot(ctx), expected)

    def test_a_rerun_after_the_orphan_supervisor_registered_reports_it(self):
        matrix = self.matrix()
        expected = matrix.twin()
        ctx = matrix.case('registered-supervisor')
        self.addCleanup(self.cleanup, ctx)
        killed = self.command(ctx, 'proc.supervisor.started')
        self.assertEqual(killed.returncode, KILLED, explain(killed))
        [sdir] = list((ctx.state / 'sessions').iterdir())
        wait_until(self, lambda: (common.read_json(sdir / 'state.json', {}) or {}).get('pid'),
                   what='the orphan supervisor registers')
        orphan = common.read_json(sdir / 'state.json')['pid']
        again = self.command(ctx, None)
        self.assertEqual(again.returncode, 0, explain(again))
        self.assertEqual(json.loads(again.stdout.strip().splitlines()[-1])['supervisor_pid'],
                         orphan)
        self.assertEqual(self.attempts(ctx), 1)
        self.assert_state_sound(ctx.state)
        self.assertEqual(self.snapshot(ctx), expected)

    def test_the_rerun_takes_the_plan_from_the_worktree_after_the_restore(self):
        ctx = self.fixture(self.dir / 'case')
        self.addCleanup(self.cleanup, ctx)
        self.run_killed(['run', '--plan', PLAN_REL, '--new-worktree', '--flow', ctx.flow],
                        'new-worktree.restore.done', state=ctx.state, cwd=ctx.repo,
                        env=ctx.env)
        self.assertFalse((ctx.repo / PLAN_REL).exists())  # the restore took it out
        [record] = left_journals(ctx.state)
        key = journal.digest(str(ctx.repo), PLAN_REL)
        self.assertEqual(record['path'], str(ctx.state / 'flows' / ctx.flow / 'ops'
                                             / f'new-worktree-{key}.json'))
        self.assertEqual(record['data']['plan_rel'], PLAN_REL)
        res = self.command(ctx, None)
        self.assertEqual(res.returncode, 0, explain(res))
        out = json.loads(res.stdout.strip().splitlines()[-1])
        self.assertTrue(out['resumed'])
        meta = common.read_json(ctx.state / 'sessions' / out['session'] / 'session.json')
        self.assertEqual((meta['target'], meta['worktree']['moved']),
                         (PLAN_REL, ['README.md', PLAN_REL, 'gone.txt', 'src/new.py']))
        self.assertTrue((Path(meta['worktree']['path']) / PLAN_REL).is_file())
        # the journal is gone: the same command reports the same session again
        again = self.command(ctx, None)
        self.assertEqual(again.returncode, 0, explain(again))
        self.assertEqual(json.loads(again.stdout.strip().splitlines()[-1])['session'],
                         out['session'])
        self.assertEqual(len(list((ctx.state / 'sessions').iterdir())), 1)

    def test_the_rerun_keeps_the_edits_made_here_after_the_kill(self):
        ctx = self.fixture(self.dir / 'case')
        self.addCleanup(self.cleanup, ctx)
        self.assertEqual(self.command(ctx, 'new-worktree.commit.done').returncode, KILLED)
        edits = {'README.md': 'edited after the kill\n', 'gone.txt': 'back again\n',
                 'src/new.py': 'print(2)\n'}
        for name, text in edits.items():
            (ctx.repo / name).write_text(text, encoding='utf-8')
        res = self.command(ctx, None)
        self.assertEqual(res.returncode, 0, explain(res))
        out = json.loads(res.stdout.strip().splitlines()[-1])
        meta = common.read_json(ctx.state / 'sessions' / out['session'] / 'session.json')
        for name, text in edits.items():
            self.assertEqual((ctx.repo / name).read_text(encoding='utf-8'), text, name)
        self.assertFalse((ctx.repo / PLAN_REL).exists())  # not edited: it moved
        self.assertEqual(meta['worktree']['restore_problems'],
                         [f'{name}: changed after the copy, so it stays here' for name in edits])

    def test_a_run_of_the_plan_with_other_names_waits_for_the_unfinished_one(self):
        ctx = self.fixture(self.dir / 'case')
        self.addCleanup(self.cleanup, ctx)
        self.assertEqual(self.command(ctx, 'new-worktree.copy.done').returncode, KILLED)
        [before] = left_journals(ctx.state)
        res = self.command(ctx, None, '--branch', 'other')
        self.assertEqual(res.returncode, 1, explain(res))
        self.assertIn('holds an unfinished run of this plan (branch add-cache', res.stdout)
        self.assertEqual(left_journals(ctx.state), [before])
        res = self.command(ctx, None)
        self.assertEqual(res.returncode, 0, explain(res))
        self.assertEqual(left_journals(ctx.state), [])

    def test_without_a_flow_the_journal_is_in_the_state_folder_and_an_ended_run_reuses_it(self):
        ctx = self.fixture(self.dir / 'case', flow=False)
        self.addCleanup(self.cleanup, ctx)
        self.assertEqual(self.command(ctx, 'new-worktree.commit.done').returncode, KILLED)
        self.assert_state_sound(ctx.state)
        [record] = left_journals(ctx.state)
        key = journal.digest(str(ctx.repo), PLAN_REL)
        self.assertEqual(record['path'], str(ctx.state / 'ops' / f'new-worktree-{key}.json'))
        self.assertEqual(sorted(record['done']), ['copy', 'worktree'])
        res = self.command(ctx, None)
        self.assertEqual(res.returncode, 0, explain(res))
        first = json.loads(res.stdout.strip().splitlines()[-1])
        self.assertTrue(first['resumed'])
        self.assertTrue((ctx.repo / PLAN_REL).exists())  # no baseline: the plan stays here
        self.assertEqual(git_out(ctx.repo, 'log', '--format=%s', 'master..add-cache'),
                         'add plan: add-cache')
        # while its session is active, the same command reports that session
        live = self.command(ctx, None)
        self.assertEqual(live.returncode, 0, explain(live))
        self.assertEqual(json.loads(live.stdout.strip().splitlines()[-1])['session'],
                         first['session'])
        # after it ended, the same command reuses the worktree for a new session
        stop_sessions(ctx.state)
        again = self.command(ctx, None)
        self.assertEqual(again.returncode, 0, explain(again))
        second = json.loads(again.stdout.strip().splitlines()[-1])
        self.assertNotEqual(second['session'], first['session'])
        self.assertNotIn('resumed', second)
        meta = common.read_json(ctx.state / 'sessions' / second['session'] / 'session.json')
        self.assertTrue(meta['worktree']['reused'])
        self.assertEqual(git_out(ctx.repo, 'log', '--format=%s', 'master..add-cache'),
                         'add plan: add-cache')
        self.assertEqual(left_journals(ctx.state), [])


class SupervisorRegistration(KillCase):
    """One supervisor runs a session: a second one, started after a launch that a kill
    stopped, registers only when no other live supervisor did, and writes nothing else."""

    def setUp(self):
        super().setUp()
        self.sdir = self.state / 'sessions' / '20261206-100000-run-0001'
        common.write_json(self.sdir / 'session.json', {
            'kind': 'run', 'target': PLAN_REL, 'repo': str(self.dir), 'argv': ['ralphex']})

    def registered(self, st):
        common.write_json(self.sdir / 'state.json', st)
        sup = Supervisor(self.sdir)
        self.addCleanup(sup.log.close)
        return sup.register(), common.read_json(self.sdir / 'state.json')

    def live(self):
        proc = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        return proc.pid

    def test_a_live_registered_supervisor_keeps_the_session(self):
        pid = self.live()
        st = {'status': 'running', 'pid': pid, 'pid_token': common.process_token(pid)}
        ok, after = self.registered(st)
        self.assertFalse(ok)
        self.assertEqual(after, st)  # nothing written
        ok, after = self.registered({'status': 'running', 'pid': pid})  # an older session
        self.assertFalse(ok)

    def test_no_or_a_dead_registered_supervisor_lets_this_one_register(self):
        dead = subprocess.run([sys.executable, '-c', 'import os; print(os.getpid())'],
                              capture_output=True, text=True).stdout.strip()
        for st in ({'status': 'starting'}, {'status': 'running', 'pid': int(dead)}):
            with self.subTest(st=st):
                ok, after = self.registered(st)
                self.assertTrue(ok)
                self.assertEqual((after['pid'], after['pid_token']),
                                 (os.getpid(), common.own_token()))

    def test_a_live_pid_with_another_start_token_is_not_the_supervisor(self):
        ok, after = self.registered({'status': 'running', 'pid': self.live(),
                                     'pid_token': 'another start'})
        self.assertTrue(ok)
        self.assertEqual(after['pid'], os.getpid())

    def test_the_registration_waits_for_the_register_lock(self):
        lock = self.sdir / 'register.lock'
        with common.file_lock(lock):
            with mock.patch.object(sessions, 'REGISTER_WAIT_S', 0.3), \
                    self.assertRaises(common.LockTimeout):
                self.registered({'status': 'starting'})
        self.assertNotIn('pid', common.read_json(self.sdir / 'state.json'))


class ReservedLaunch(KillCase):
    """sessions.launch_reserved starts the session of a reserved id once; launched() finds only
    a registered supervisor of that id."""

    SID = '20261206-120000-run-abcd'

    def setUp(self):
        super().setUp()
        repo = self.dir / 'repo'
        git_out(self.dir, 'init', '-q', '-b', 'master', str(repo))
        git_out(repo, 'commit', '-q', '--allow-empty', '-m', 'init')
        cwd = os.getcwd()
        os.chdir(repo)
        self.addCleanup(os.chdir, cwd)
        self.sdir = self.state / 'sessions' / self.SID
        ok = {'usable': True, 'fallback': None, 'reason': None, 'tool': 'claude'}
        self.supervisor = mock.Mock(return_value=types.SimpleNamespace(pid=4242, method='popen'))
        for target, name, value in (
                (sessions, 'require_tools', mock.Mock(return_value='/fake/ralphex')),
                (sessions, 'review_capability',
                 mock.Mock(return_value={'execution': ok, 'code_review': ok,
                                        'codex_executor': ok})),
                (gate, 'cli_config_paths', mock.Mock(return_value=[])),
                (sessions, 'launch_supervisor', self.supervisor)):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.dict(os.environ, {'AUTOPILOT_CONFIG': str(self.dir / 'none')})
        patcher.start()
        self.addCleanup(patcher.stop)

    def launch(self):
        return sessions.launch_reserved(self.SID, 'run', 'p.md', [], 1)

    def decisions(self):
        return [r['text'] for r in common.read_jsonl(self.sdir / 'decisions.jsonl')]

    def test_the_session_gets_the_reserved_id(self):
        out = self.launch()
        self.assertEqual((out['session'], out['supervisor_pid']), (self.SID, 4242))
        self.assertEqual(common.read_json(self.sdir / 'session.json')['target'], 'p.md')
        self.supervisor.assert_called_once()
        self.assertEqual(self.supervisor.call_args.args[0], self.sdir)

    def test_a_half_made_folder_of_the_reserved_id_is_made_again(self):
        common.append_jsonl(self.sdir / 'decisions.jsonl', {'text': 'from the killed launch'})
        self.launch()
        self.assertNotIn('from the killed launch', self.decisions())
        self.assertTrue((self.sdir / 'session.json').is_file())

    def registers(self, pid):
        """The mock supervisor registers pid (its own, or the one of an orphan supervisor that
        won the registration); it records the state that the launch gave it."""
        seen = []

        def supervise(sdir, repo, flow):
            st = common.read_json(Path(sdir) / 'state.json', {}) or {}
            seen.append(st)
            common.write_json(Path(sdir) / 'state.json', dict(st, status='running', pid=pid))
            return types.SimpleNamespace(pid=4242, method='popen')

        self.supervisor.side_effect = supervise
        return seen

    def test_an_incomplete_launch_starts_only_the_supervisor(self):
        self.launch()
        decisions = self.decisions()
        self.assertTrue(decisions)
        common.write_json(self.sdir / 'state.json', {'status': 'failed', 'last_error': 'x',
                                                     'seq': 0, 'events': []})
        seen = self.registers(4242)
        out = self.launch()
        self.assertEqual((out['session'], out['supervisor_pid']), (self.SID, 4242))
        self.assertEqual([c.args[0] for c in self.supervisor.call_args_list],
                         [self.sdir, self.sdir])
        self.assertEqual(self.decisions(), decisions)  # no second set of decisions
        self.assertEqual(seen, [{'status': 'starting', 'seq': 0, 'events': []}])
        self.assertEqual([d.name for d in (self.state / 'sessions').iterdir()], [self.SID])

    def test_the_result_names_the_supervisor_that_registered(self):
        """An orphan supervisor of the killed launch registered first: the one started here
        exits, and the result names the orphan."""
        self.launch()
        common.write_json(self.sdir / 'state.json', {'status': 'starting', 'seq': 0,
                                                     'events': []})
        self.registers(5151)
        self.assertEqual(self.launch()['supervisor_pid'], 5151)

    def test_launched_needs_a_registered_supervisor_of_the_reserved_id(self):
        self.assertIsNone(sessions.launched(self.SID))
        self.launch()
        self.assertIsNone(sessions.launched(self.SID))  # session.json, no registration
        common.write_json(self.sdir / 'state.json', {'status': 'running', 'pid': os.getpid()})
        self.assertEqual(sessions.launched(self.SID)['supervisor_pid'], os.getpid())
        self.assertIsNone(sessions.launched('20261206-120000-run-ffff'))
        self.assertEqual(self.launch()['supervisor_pid'], os.getpid())
        self.supervisor.assert_called_once()  # a registered supervisor is not started again

    def test_op_session_finds_the_session_of_an_operation(self):
        other = self.state / 'sessions' / '20261206-110000-run-0000'
        for folder, op in ((self.sdir, 'OP'), (other, 'OTHER')):
            common.write_json(folder / 'session.json', {
                'kind': 'run', 'flow': 'f1', 'argv': ['ralphex', 'p.md'],
                'worktree': {'op_id': op}})
            common.write_json(folder / 'state.json', {'status': 'done', 'pid': 1})
        self.assertEqual(runcmd.op_session('OP', active_only=False)['session'], self.SID)
        self.assertIsNone(runcmd.op_session('OP', active_only=True))  # ended: a new run
        common.write_json(self.sdir / 'state.json', {'status': 'running', 'pid': os.getpid()})
        self.assertEqual(runcmd.op_session('OP', active_only=True)['session'], self.SID)
        self.assertIsNone(runcmd.op_session('NONE', active_only=False))
        common.write_json(other / 'session.json', {  # run --step keeps op_id in session.json
            'kind': 'run', 'flow': 'f1', 'argv': ['ralphex', 'p.md'], 'op_id': 'STEP'})
        self.assertEqual(runcmd.op_session('STEP', active_only=False)['session'], other.name)
        self.assertIsNone(runcmd.op_session('STEP', active_only=True))


# ssh for every remote URL: it serves the bare repository FAKE_REMOTE and logs each push
SSH = """import os, subprocess, sys
if sys.argv[1] == '-G':
    print('hostname ' + sys.argv[-1].split('@')[-1])
    sys.exit(0)
service = sys.argv[-1].split()[0].replace('git-', '', 1)
if service == 'receive-pack':
    with open(os.environ['FAKE_PUSH_LOG'], 'a') as fh:
        fh.write('push\\n')
sys.exit(subprocess.call(['git', service, os.environ['FAKE_REMOTE']]))
"""
HOSTS = {'github': 'git@github.com:o/r.git', 'gitlab': 'git@gitlab.com:o/r.git'}
STORY_SESSION = '20261206-100000-run-0001'
SINGLE_SESSION = '20261206-100000-run-0002'
SINGLE_PLAN = 'docs/plans/20261206-add-cache.md'
STORY_BRANCH = 'feature/digest-1-crawler-catalog'
ITEM = 'docs/backlog/20261206-cache-item.md'
STATE_WRITES = ('state-write.tmp', 'state-write.renamed')


def git_env(cwd, env, *args):
    return subprocess.run(['git', *args], cwd=cwd, check=True, capture_output=True, text=True,
                          encoding='utf-8', env={**os.environ, **env}).stdout.strip()


def remote_tools(folder):
    """The bare remote, ssh (it logs each push), gh and glab with persistent requests: (the
    environment of a child, the remote folder)."""
    fakebin, remote = folder / 'bin', folder / 'remote.git'
    fakebin.mkdir(parents=True)
    git_out(folder, 'init', '-q', '--bare', str(remote))
    ssh = executable(fakebin / 'ssh', SSH)
    for name, source in (('gh', GH), ('glab', GLAB)):
        executable(fakebin / name, source)
    env = {'FAKE_REMOTE': str(remote), 'FAKE_PUSH_LOG': str(folder / 'pushes.log'),
           'FAKE_GH_CALLS': str(folder / 'gh.jsonl'),
           'FAKE_GLAB_CALLS': str(folder / 'glab.jsonl'),
           'FAKE_PR_STATE': str(folder / 'prs.json'), 'AUTOPILOT_CONFIG': str(folder / 'none'),
           'GIT_SSH_COMMAND': shlex.join([Path(sys.executable).as_posix(), ssh.as_posix()]),
           'GIT_SSH_VARIANT': 'ssh', 'PATH': str(fakebin) + os.pathsep + os.environ['PATH'],
           **GIT_ID}
    if os.name == 'nt':
        env['PATHEXT'] = os.environ.get('PATHEXT', '') + os.pathsep + '.PY'
    return env, remote


def remote_repo(folder, env, host):
    """A repository on master with one commit, pushed to the remote of remote_tools."""
    repo = folder / 'repo'
    git_out(folder, 'init', '-q', '-b', 'master', str(repo))
    (repo / 'README.md').write_text('readme\n', encoding='utf-8')
    git_out(repo, 'add', '.')
    git_out(repo, 'commit', '-qm', 'init')
    git_out(repo, 'remote', 'add', 'origin', HOSTS[host])
    git_env(repo, env, 'push', '-q', 'origin', 'master')
    return repo


def clear_logs(folder):
    """The push and request logs start empty after the setup of a case."""
    for name in ('pushes.log', 'gh.jsonl', 'glab.jsonl'):
        with contextlib.suppress(FileNotFoundError):
            (folder / name).unlink()


def push_count(folder):
    pushes = folder / 'pushes.log'
    return len(pushes.read_text().splitlines()) if pushes.exists() else 0


class Publish(KillCase):
    """publish killed at every crash point, for a story and a single run, on GitHub and on
    GitLab: the same command continues, with one push, one request, the same flow record and
    the same decision lines as a run with no kill."""

    @staticmethod
    def tools(folder):
        return remote_tools(folder)

    @staticmethod
    def repo(folder, env, host):
        return remote_repo(folder, env, host)

    @staticmethod
    def ready(ctx):
        """A backlog item for the publish commit; the logs start empty after the setup."""
        (ctx.wt / ITEM).parent.mkdir(parents=True, exist_ok=True)
        (ctx.wt / ITEM).write_text('# Item\n', encoding='utf-8')
        clear_logs(ctx.folder)
        return ctx

    def story_fixture(self, folder, host='github'):
        """A design started (epic/digest pushed), story 1 worked on in its worktree and its run
        session done."""
        folder.mkdir(parents=True, exist_ok=True)
        env, remote = self.tools(folder)
        state = folder / 'state'
        repo = self.repo(folder, env, host)
        with mock.patch.dict(os.environ, {**env, 'AUTOPILOT_STATE_DIR': str(state)}):
            path = repo / DESIGN
            path.parent.mkdir(parents=True)
            path.write_text(SMALL, encoding='utf-8')
            flow = flows.start_flow('complex', 'build the digest platform', str(repo))['flow']
            flows.accept_design(flow, {'path': layout.rel(repo, path),
                                       'blob': flows.blob_hash(path.read_bytes())}, 'user')
            designstart.start_epic(flow, path)
            wt = Path(steps.open_step(flow, '1')['worktree'])
            (wt / 'a.txt').write_text('a\n', encoding='utf-8')
            git_out(wt, 'add', '.')
            git_out(wt, 'commit', '-qm', 'story 1')
            sdir = state / 'sessions' / STORY_SESSION
            common.write_json(sdir / 'session.json', {
                'kind': 'run', 'target': 'docs/plans/20261201-story.md', 'repo': str(wt),
                'argv': ['ralphex', 'docs/plans/20261201-story.md'], 'cli_args': [],
                'start_branch': STORY_BRANCH, 'flow': flow, 'step': '1', 'design': DESIGN,
                'created': time.time()})
            common.write_json(sdir / 'state.json', {'status': 'done', 'events': []})
            flows.set_step(flow, '1', 'running', session=STORY_SESSION)
        return self.ready(types.SimpleNamespace(
            folder=folder, state=state, env=env, remote=remote, repo=repo, wt=wt, cwd=wt,
            session=STORY_SESSION, flow=flow, branch=STORY_BRANCH, base=EPIC))

    def single_fixture(self, folder, host='github'):
        """A run from master in the worktree of add-cache, with one commit; its session done."""
        folder.mkdir(parents=True, exist_ok=True)
        env, remote = self.tools(folder)
        state = folder / 'state'
        repo = self.repo(folder, env, host)
        wt = repo / '.ralphex' / 'worktrees' / 'add-cache'
        git_out(repo, 'worktree', 'add', '-q', '-b', 'add-cache', str(wt), 'master')
        (wt / 'cache.txt').write_text('cache\n', encoding='utf-8')
        git_out(wt, 'add', '.')
        git_out(wt, 'commit', '-qm', 'add the cache')
        sdir = state / 'sessions' / SINGLE_SESSION
        with mock.patch.dict(os.environ, {'AUTOPILOT_STATE_DIR': str(state)}):
            common.write_json(sdir / 'session.json', {
                'kind': 'run', 'target': SINGLE_PLAN, 'repo': str(repo),
                'argv': ['ralphex', SINGLE_PLAN], 'start_branch': 'master', 'flow': 'f1'})
            common.write_json(sdir / 'state.json', {'status': 'done', 'events': []})
        return self.ready(types.SimpleNamespace(
            folder=folder, state=state, env=env, remote=remote, repo=repo, wt=wt, cwd=repo,
            session=SINGLE_SESSION, flow=None, branch='add-cache', base='master'))

    @staticmethod
    def command(ctx, crash, extra=None):
        return run_cli(['publish', ctx.session], ctx.state, crash, cwd=ctx.cwd,
                       env={**ctx.env, **(extra or {})})

    @staticmethod
    def calls(ctx):
        out = []
        for name in ('gh.jsonl', 'glab.jsonl'):
            path = ctx.folder / name
            if path.exists():
                out += [json.loads(line) for line in path.read_text().splitlines()]
        return out

    def snapshot(self, ctx):
        """The end state: pushes, requests, the branch on the remote, the flow record, the
        decision lines of the session."""
        pushes = ctx.folder / 'pushes.log'
        tip = git_out(ctx.wt, 'rev-parse', f'refs/heads/{ctx.branch}')
        there = git_out(ctx.wt, 'ls-remote', str(ctx.remote), f'refs/heads/{ctx.branch}').split()
        upstream = subprocess.run(['git', 'rev-parse', '--abbrev-ref', f'{ctx.branch}@{{upstream}}'],
                                  cwd=ctx.wt, capture_output=True, text=True).stdout.strip()
        prs = ctx.folder / 'prs.json'
        sdir = ctx.state / 'sessions' / ctx.session
        out = {
            'pushes': len(pushes.read_text().splitlines()) if pushes.exists() else 0,
            'creates': sum(c[1:2] == ['create'] for c in self.calls(ctx)),
            'remote_is_tip': there[:1] == [tip], 'upstream': upstream,
            'commits': git_out(ctx.wt, 'log', '--format=%s', f'{ctx.base}..{ctx.branch}'),
            'dirty': sorted(porcelain_paths(str(ctx.wt))),
            'requests': [(p['head'], p['base'], p['draft'], p['state'], p['url'])
                         for p in (json.loads(prs.read_text()) if prs.exists() else [])],
            'decisions': [(d.get('text'), d.get('reason'), bool(d.get('op_id')))
                          for d in common.read_jsonl(sdir / 'decisions.jsonl')],
        }
        if ctx.flow:
            info = common.read_json(ctx.state / 'flows' / ctx.flow / 'flow.json')
            step = info['steps']['1']
            out['story'] = {k: step.get(k) for k in (
                'state', 'pr', 'session', 'published_session', 'published_status')}
            out['story']['published_is_tip'] = step.get('published_sha') == tip
        return out

    def matrix(self, kind, host):
        fixture = self.story_fixture if kind == 'story' else self.single_fixture
        return Matrix(self, lambda folder: fixture(folder, host), self.command, self.snapshot,
                      {'publish': publish.PUBLISH_STEPS},
                      extra=STATE_WRITES + ('proc.pr-create.started',))

    @staticmethod
    def slow_create(ctx):
        """gh pr create and glab mr create take SLOW_S seconds and log their pid."""
        ctx.env.update(FAKE_PR_CREATE_DELAY=SLOW_S, FAKE_CHILD_LOG=str(ctx.folder / 'children.log'))

    def check_end(self, end, branch, base, url):
        self.assertEqual((end['pushes'], end['creates'], end['remote_is_tip'], end['dirty']),
                         (1, 1, True, []))
        self.assertEqual(end['requests'], [(branch, base, False, 'open', url)])
        self.assertEqual(end['commits'].splitlines()[0], 'docs(backlog): add 1 item(s)')
        self.assertEqual([(text, op) for text, _, op in end['decisions']], [
            (f'committed 1 backlog file(s) on {branch}: docs(backlog): add 1 item(s)', True),
            (f'Opened pull request {url} ({branch} into {base})', True)])

    def test_a_story_publish_on_github(self):
        matrix = self.matrix('story', 'github')
        self.assertEqual(matrix.points()[:3], ['publish.begin', 'publish.backlog.before',
                                               'publish.backlog.done'])
        matrix.run()
        end = matrix.expected
        url = 'https://github.com/o/r/pull/11'
        self.check_end(end, STORY_BRANCH, EPIC, url)
        self.assertEqual(end['upstream'], f'origin/{STORY_BRANCH}')
        self.assertEqual(end['story'], {'state': 'running', 'pr': url, 'session': STORY_SESSION,
                                        'published_session': STORY_SESSION,
                                        'published_status': 'done', 'published_is_tip': True})

    def test_a_story_publish_on_gitlab(self):
        matrix = self.matrix('story', 'gitlab')
        matrix.run()
        url = 'https://gitlab.com/o/r/-/merge_requests/11'
        self.check_end(matrix.expected, STORY_BRANCH, EPIC, url)
        self.assertEqual(matrix.expected['story']['pr'], url)

    def test_a_single_run_publish_on_github(self):
        matrix = self.matrix('single', 'github')
        matrix.run()
        self.check_end(matrix.expected, 'add-cache', 'master', 'https://github.com/o/r/pull/11')
        self.assertEqual(matrix.expected['upstream'], 'origin/add-cache')

    def test_a_rerun_without_flags_keeps_the_flags_of_the_killed_publish(self):
        ctx = self.single_fixture(self.dir / 'flags')
        body = ctx.folder / 'body.md'
        body.write_text('the body of the user\n', encoding='utf-8')
        res = run_cli(['publish', ctx.session, '--draft', '--title', 'A title of the user',
                       '--body-file', str(body)], ctx.state, 'publish.push.done', cwd=ctx.cwd,
                      env=ctx.env)
        self.assertNotEqual(res.returncode, 0, explain(res))
        body.unlink()
        res = self.command(ctx, None)
        self.assertEqual(res.returncode, 0, explain(res))
        self.assertEqual([p['draft'] for p in json.loads(
            (ctx.folder / 'prs.json').read_text(encoding='utf-8'))], [True])
        [create] = [c for c in self.calls(ctx) if c[1:2] == ['create']]
        self.assertIn('A title of the user', ' '.join(create))
        self.assertIn('the body of the user', ' '.join(create))

    def test_a_single_run_publish_on_gitlab(self):
        """A GitLab publish that is not strict looks up the open request too: a rerun after
        the request was made opens no second one."""
        matrix = self.matrix('single', 'gitlab')
        matrix.run()
        self.check_end(matrix.expected, 'add-cache', 'master',
                       'https://gitlab.com/o/r/-/merge_requests/11')

    def test_an_orphan_create_ends_before_the_rerun_looks_up_the_request(self):
        """The killed publish's gh pr create (glab mr create) runs on. The rerun waits for it
        (the journal holds its pid), at once while it works and after it ended: one request,
        and the result of a run with no kill (created by this publish)."""
        for kind, host in (('story', 'github'), ('single', 'gitlab')):
            matrix = self.matrix(kind, host)
            for at_once in (True, False):
                with self.subTest(kind=kind, host=host, at_once=at_once):
                    ctx, found, again = matrix.run_orphan('proc.pr-create.started', at_once,
                                                          prepare=self.slow_create)
                    self.assertEqual(logged_pids(ctx.folder), found)
                    out = json.loads(again.stdout.strip().splitlines()[-1])
                    self.assertTrue(out['resumed'])
                    self.assertTrue(out['pr']['created'])

    def test_a_failed_lookup_creates_no_request(self):
        ctx = self.story_fixture(self.dir / 'case')
        res = self.command(ctx, None, {'FAKE_GH_LOOKUP_FAILS': '1'})
        self.assertEqual(res.returncode, 1, explain(res))
        self.assertIn('cannot look up the open pull request', res.stdout)
        self.assertFalse(any(c[:2] == ['pr', 'create'] for c in self.calls(ctx)))
        self.assertNotIn('pr', common.read_json(ctx.state / 'flows' / ctx.flow / 'flow.json')
                         ['steps']['1'])
        [left] = left_journals(ctx.state, 'publish')
        self.assertEqual(list(left['done']), ['backlog', 'prepare', 'push', 'record-push'])
        res = self.command(ctx, None)
        self.assertEqual(res.returncode, 0, explain(res))
        self.assertTrue(json.loads(res.stdout.strip().splitlines()[-1])['resumed'])
        self.check_end(self.snapshot(ctx), STORY_BRANCH, EPIC, 'https://github.com/o/r/pull/11')

    def seed(self, ctx, base, draft):
        (ctx.folder / 'prs.json').write_text(json.dumps([{
            'url': 'https://github.com/o/r/pull/7', 'head': ctx.branch, 'base': base,
            'draft': draft, 'state': 'open'}]), encoding='utf-8')

    def test_a_reused_request_on_another_base_fails_in_strict_mode(self):
        ctx = self.story_fixture(self.dir / 'case')
        self.seed(ctx, 'master', False)
        res = self.command(ctx, None)
        self.assertEqual(res.returncode, 1, explain(res))
        self.assertIn(f'goes into master, not into {EPIC}', res.stdout)
        self.assertFalse(any(c[:2] == ['pr', 'create'] for c in self.calls(ctx)))
        self.assertNotIn('pr', common.read_json(ctx.state / 'flows' / ctx.flow / 'flow.json')
                         ['steps']['1'])

    def test_a_reused_draft_request_is_promoted(self):
        ctx = self.story_fixture(self.dir / 'case')
        self.seed(ctx, EPIC, True)
        res = self.command(ctx, None)
        self.assertEqual(res.returncode, 0, explain(res))
        url = 'https://github.com/o/r/pull/7'
        self.assertEqual(json.loads(res.stdout.strip().splitlines()[-1])['pr'],
                         {'url': url, 'created': False, 'base': EPIC, 'draft': False})
        self.assertIn(['pr', 'ready', url], self.calls(ctx))
        self.assertEqual(self.snapshot(ctx)['requests'], [(STORY_BRANCH, EPIC, False, 'open', url)])

    def test_a_new_tip_after_a_kill_starts_again_and_logs_the_older_run(self):
        ctx = self.story_fixture(self.dir / 'case')
        self.run_killed(['publish', ctx.session], 'publish.record-push.done', state=ctx.state,
                        cwd=ctx.cwd, env=ctx.env)
        pushed = git_out(ctx.wt, 'rev-parse', 'HEAD')
        (ctx.wt / 'late.txt').write_text('late\n', encoding='utf-8')
        git_out(ctx.wt, 'add', '.')
        git_out(ctx.wt, 'commit', '-qm', 'late')
        res = self.command(ctx, None)
        self.assertEqual(res.returncode, 0, explain(res))
        out = json.loads(res.stdout.strip().splitlines()[-1])
        self.assertNotIn('resumed', out)
        end = self.snapshot(ctx)
        self.assertEqual((end['pushes'], end['creates'], end['remote_is_tip']), (2, 1, True))
        self.assertTrue(end['story']['published_is_tip'])
        texts = [text for text, _, _ in end['decisions']]
        self.assertEqual(texts[1], f'A stopped publish of {STORY_BRANCH} is replaced (done: '
                                   f'backlog, prepare, push); it pushed {pushed[:12]}')
        self.assertTrue(texts[2].startswith('Opened pull request'))
        [line] = common.read_jsonl(ctx.state / 'flows' / ctx.flow / 'ops' / journal.OPS_LOG)
        self.assertEqual((line['event'], line['reconciled']), ('superseded', True))



STORY_PLAN = 'docs/plans/20261201-catalog.md'


def no_case(text, case):
    """text with the case folder as <case>; git prints it with / on Windows."""
    return text.replace(str(case), '<case>').replace(Path(case).as_posix(), '<case>')


def worktree_list(repo, case):
    """(path, branch) of every worktree of repo; the case folder becomes <case>."""
    trees, path = [], None
    for line in git_out(repo, 'worktree', 'list', '--porcelain').splitlines():
        if line.startswith('worktree '):
            path = no_case(line[len('worktree '):], case)
        elif line.startswith('branch '):
            trees.append((path, line[len('branch refs/heads/'):]))
    return trees


def history(story):
    return [(h.get('from'), h.get('to')) for h in story.get('history') or []]


class StoryOperations(KillCase):
    """design start, design worktree and run --step killed at every crash point: the same
    command continues and ends like a run with no kill. One epic branch, one design commit,
    one push, one worktree, one session and the right story state."""

    @staticmethod
    @contextlib.contextmanager
    def in_case(ctx):
        """The environment of the case for a step of its setup in this process."""
        env = {k: v for k, v in ctx.env.items() if v is not None}
        with mock.patch.dict(os.environ, {**env, 'AUTOPILOT_STATE_DIR': str(ctx.state)}):
            yield

    def accept(self, ctx):
        """Accept the design file as it is now (the design-review answer)."""
        with self.in_case(ctx):
            flows.accept_design(ctx.flow, {'path': DESIGN, 'blob': flows.blob_hash(
                (ctx.repo / DESIGN).read_bytes())}, 'user')

    def flow_fixture(self, folder, moves=False):
        """A repository with a remote, an untracked runner config and a complex flow whose
        design revision is accepted; the push and request logs start empty. moves: the flow
        starts before the design is written, and it also adds a file, deletes one and adds a
        backlog item, so design start has changes to move."""
        folder.mkdir(parents=True, exist_ok=True)
        env, remote = remote_tools(folder)
        repo = remote_repo(folder, env, 'github')
        (repo / '.ralphex').mkdir()
        (repo / '.ralphex/config').write_text('executor = claude\n', encoding='utf-8')
        ctx = types.SimpleNamespace(folder=folder, state=folder / 'state', env=env,
                                    remote=remote, repo=repo, wt=None)

        def start():
            with self.in_case(ctx):
                ctx.flow = flows.start_flow('complex', 'build the digest platform',
                                            str(repo))['flow']

        if moves:
            start()
        (repo / DESIGN).parent.mkdir(parents=True)
        (repo / DESIGN).write_text(SMALL, encoding='utf-8')
        if moves:
            (repo / 'notes.md').write_text('notes\n', encoding='utf-8')
            (repo / 'README.md').unlink()
            with self.in_case(ctx):
                backlog.add_item(repo, {
                    'title': 'Item', 'worth': 'yes', 'priority': 'P2', 'finding_key': 'k1',
                    'evidence': 'Evidence.', 'criteria': ['Done'], 'added': '2026-12-01',
                    'name': '20261201-item.md'}, flow=ctx.flow)
        else:
            start()
        self.accept(ctx)
        clear_logs(folder)
        return ctx

    def started_fixture(self, folder):
        """flow_fixture after design start."""
        ctx = self.flow_fixture(folder)
        with self.in_case(ctx):
            designstart.start_epic(ctx.flow, ctx.repo / DESIGN)
        clear_logs(folder)
        return ctx

    def story_fixture(self, folder):
        """started_fixture after design worktree 1, with the plan of story 1 in its worktree.
        The runner only waits; the model CLIs are logged in."""
        ctx = self.started_fixture(folder)
        with self.in_case(ctx):
            ctx.wt = Path(steps.open_step(ctx.flow, '1')['worktree'])
        (ctx.wt / STORY_PLAN).parent.mkdir(parents=True, exist_ok=True)
        (ctx.wt / STORY_PLAN).write_text(PLAN, encoding='utf-8')
        for name in ('claude', 'codex'):
            executable(folder / 'bin' / name, MODEL_CLI)
        none = str(folder / 'none')
        ctx.env.update({
            'AUTOPILOT_CLI': str(executable(folder / 'runner', RUNNER)),
            'AUTOPILOT_NO_ROUTER': '1', 'AUTOPILOT_CODEX_LOGIN_OK': '1', 'AUTOPILOT_BACKOFF': '0',
            'AUTOPILOT_WAKE': 'off', 'RALPHEX_CONFIG_DIR': none, 'AGROUTER_CONFIG_DIR': none,
            'PYTHONUTF8': '1', 'TMUX': None, 'KITTY_LISTEN_ON': None})
        return ctx

    @staticmethod
    def start(ctx, crash):
        return run_cli(['design', 'start', DESIGN, '--flow', ctx.flow], ctx.state, crash,
                       cwd=ctx.repo, env=ctx.env)

    @staticmethod
    def open(ctx, crash):
        return run_cli(['design', 'worktree', '1', '--flow', ctx.flow], ctx.state, crash,
                       cwd=ctx.repo, env=ctx.env)

    @staticmethod
    def run_step(ctx, crash):
        return run_cli(['run', '--plan', STORY_PLAN, '--flow', ctx.flow, '--step', '1'],
                       ctx.state, crash, cwd=ctx.wt, env=ctx.env)

    @staticmethod
    def cleanup(ctx):
        stop_sessions(ctx.state)

    @staticmethod
    def info(ctx):
        return common.read_json(ctx.state / 'flows' / ctx.flow / 'flow.json')

    def epic_snapshot(self, ctx):
        """The end state of design start: the epic branch here and on the remote, the
        worktrees, the flow record and the flow log."""
        case, info = str(ctx.folder), self.info(ctx)
        epic = info.get('epic') or {}
        tip = git_out(ctx.repo, 'rev-parse', EPIC)
        there = git_out(ctx.repo, 'ls-remote', str(ctx.remote), f'refs/heads/{EPIC}').split()
        return {
            'pushes': push_count(ctx.folder), 'remote_is_tip': there[:1] == [tip],
            'commits': git_out(ctx.repo, 'log', '--format=%s', f'master..{EPIC}').splitlines(),
            'committed': git_out(ctx.repo, 'show', '--name-only', '--format=', EPIC).split(),
            'dirty': sorted(porcelain_paths(epic['worktree'])),
            'worktrees': worktree_list(ctx.repo, case),
            'owner': steps.branch_owner(str(ctx.repo), EPIC) == ctx.flow,
            'epic': {k: no_case(str(epic.get(k)), case) for k in (
                'branch', 'slug', 'worktree', 'base', 'path', 'remote', 'host', 'title')},
            'stage': info.get('stage'), 'design': (info.get('design') or {}).get('path'),
            'stories': {k: s.get('state') for k, s in info['steps'].items()},
            'decisions': [d.get('text') for d in common.read_jsonl(
                ctx.state / 'flows' / ctx.flow / 'decisions.jsonl')],
            'source': sorted(porcelain_paths(str(ctx.repo))),
            'items': [e.get('state') for e in (common.read_json(
                ctx.state / 'flows' / ctx.flow / 'backlog.json') or {'items': {}})['items']
                .values()],
        }

    def worktree_snapshot(self, ctx):
        """The end state of design worktree: the worktrees, the branches, the story record."""
        case, info = str(ctx.folder), self.info(ctx)
        story = info['steps']['1']
        return {
            'worktrees': worktree_list(ctx.repo, case),
            'branches': git_out(ctx.repo, 'branch', '--format=%(refname:short)').splitlines(),
            'story': {k: no_case(str(story.get(k)), case) for k in (
                'state', 'branch', 'worktree', 'base')},
            'forked_from_epic': story.get('forked_from') == git_out(ctx.repo, 'rev-parse', EPIC),
            'owner': steps.branch_owner(str(ctx.repo), STORY_BRANCH) == ctx.flow,
            'history': history(story),
            'stories': {k: s.get('state') for k, s in info['steps'].items()},
            'config': (Path(story['worktree']) / '.ralphex/config').is_file(),
        }

    def run_snapshot(self, ctx):
        """The end state of run --step: the sessions and the story record."""
        story = self.info(ctx)['steps']['1']
        folder, found = ctx.state / 'sessions', []
        for d in sorted(folder.iterdir()) if folder.is_dir() else ():
            meta = common.read_json(d / 'session.json', {}) or {}
            st = common.read_json(d / 'state.json', {}) or {}
            found.append({'kind': meta.get('kind'), 'target': meta.get('target'),
                          'step': meta.get('step'), 'op_id': bool(meta.get('op_id')),
                          'registered': bool(st.get('pid')), 'alive': common.pid_alive(st.get('pid')),
                          'the_story_session': story.get('session') == d.name})
        return {'sessions': found, 'state': story.get('state'), 'plan': story.get('plan'),
                'history': history(story)}

    def test_design_start(self):
        matrix = Matrix(self, lambda folder: self.flow_fixture(folder, moves=True), self.start,
                        self.epic_snapshot,
                        {'design-start': designstart.DESIGN_START_STEPS}, extra=STATE_WRITES)
        self.assertIn('design-start.restore.done', matrix.points())
        matrix.run()
        end = matrix.expected
        self.assertEqual((end['pushes'], end['remote_is_tip'], end['owner']), (1, True, True))
        [commit] = end['commits']
        self.assertTrue(commit.startswith('docs(design): add the epic '), commit)
        self.assertEqual((end['committed'], end['dirty']), (
            ['README.md', 'docs/backlog/20261201-item.md', 'docs/backlog/README.md', DESIGN,
             'notes.md'], ['.ralphex/config']))
        self.assertEqual((end['source'], end['items']), (['.ralphex/config'], ['merged']))
        self.assertEqual([b for _, b in end['worktrees']], ['master', EPIC])
        self.assertEqual((end['stage'], end['design'], end['epic']['branch']),
                         ('steps', DESIGN, EPIC))
        self.assertEqual(end['stories'], {'1': 'queued', '2': 'queued', '3': 'queued'})
        self.assertEqual(end['decisions'], [
            f'design start took the changes of the flow to {EPIC} (moved: {DESIGN}, notes.md; '
            'removed: README.md)'])

    def test_design_worktree(self):
        matrix = Matrix(self, self.started_fixture, self.open, self.worktree_snapshot,
                        {'design-worktree': steps.DESIGN_WORKTREE_STEPS}, extra=STATE_WRITES)
        matrix.run()
        end = matrix.expected
        self.assertEqual([b for _, b in end['worktrees']], ['master', EPIC, STORY_BRANCH])
        self.assertEqual(end['branches'], [EPIC, STORY_BRANCH, 'master'])
        self.assertEqual((end['story']['state'], end['story']['branch'], end['story']['base']),
                         ('planning', STORY_BRANCH, EPIC))
        self.assertTrue(end['forked_from_epic'])
        self.assertTrue(end['owner'])
        self.assertTrue(end['config'])
        self.assertEqual(end['history'], [('queued', 'planning')])
        self.assertEqual(end['stories'], {'1': 'planning', '2': 'queued', '3': 'queued'})

    def test_run_step(self):
        matrix = Matrix(self, self.story_fixture, self.run_step, self.run_snapshot,
                        {'run-step': runcmd.RUN_STEP_STEPS},
                        extra=STATE_WRITES + ('proc.supervisor.started',), cleanup=self.cleanup)
        self.assertIn('run-step.mark-running.done', matrix.points())
        matrix.run()
        end = matrix.expected
        self.assertEqual(end['sessions'], [{
            'kind': 'run', 'target': STORY_PLAN, 'step': '1', 'op_id': True, 'registered': True,
            'alive': True, 'the_story_session': True}])
        self.assertEqual((end['state'], end['plan']), ('running', STORY_PLAN))
        self.assertEqual(end['history'], [('queued', 'planning'), ('planning', 'running')])

    def test_a_refused_story_launch_leaves_no_journal(self):
        """The launch dies before it makes a session: the journal goes, so a run of the
        story with another plan is not blocked."""
        ctx = self.story_fixture(self.dir / 'case')
        args = argparse.Namespace(flow=ctx.flow, force=True, max_restarts=5)
        cwd = os.getcwd()
        self.addCleanup(os.chdir, cwd)
        os.chdir(ctx.wt)
        with mock.patch.dict(os.environ, {'AUTOPILOT_STATE_DIR': str(ctx.state)}), \
                mock.patch.object(sessions, 'launch_reserved',
                                  side_effect=lambda *a: common.die('refused')), \
                contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
            runcmd.run_story(args, str(ctx.wt), Path(STORY_PLAN),
                             {'step': '1', 'design': DESIGN}, [])
        self.assertEqual(left_journals(ctx.state, 'run-step'), [])

    def test_a_kill_after_set_step_adds_no_second_running_line(self):
        """mark-running checks the flow record: the story is running with the reserved
        session, so set_step is not called again; after the journal is gone the same command
        reports the same session."""
        ctx = self.story_fixture(self.dir / 'case')
        self.addCleanup(self.cleanup, ctx)
        self.run_killed(['run', '--plan', STORY_PLAN, '--flow', ctx.flow, '--step', '1'],
                        'run-step.mark-running.done', state=ctx.state, cwd=ctx.wt, env=ctx.env)
        story = self.info(ctx)['steps']['1']
        self.assertEqual(history(story)[-1], ('planning', 'running'))
        [record] = left_journals(ctx.state, 'run-step')
        self.assertEqual(record['data']['cli_args'], [])
        self.assertEqual(story['session'], record['done']['reserve']['data']['session'])
        res = self.run_step(ctx, None)
        self.assertEqual(res.returncode, 0, explain(res))
        out = json.loads(res.stdout.strip().splitlines()[-1])
        self.assertEqual((out['session'], out['step'], out['resumed']),
                         (story['session'], '1', True))
        self.assertEqual(history(self.info(ctx)['steps']['1']), history(story))
        again = self.run_step(ctx, None)  # the journal is gone: the session of the operation
        self.assertEqual(again.returncode, 0, explain(again))
        self.assertEqual(json.loads(again.stdout.strip().splitlines()[-1])['session'],
                         story['session'])
        self.assertEqual(len(list((ctx.state / 'sessions').iterdir())), 1)
        self.assertEqual(history(self.info(ctx)['steps']['1']), history(story))

    def test_a_run_step_with_no_session_takes_the_new_plan_and_flags(self):
        """A launch that stopped before it made a session started nothing: the next run --step
        replaces its journal instead of keeping the old runner flags or refusing a new plan."""
        other = STORY_PLAN.replace('.md', '-v2.md')
        for name, plan, flags in (('flags', STORY_PLAN, ['--debug']), ('plan', other, [])):
            with self.subTest(name):
                ctx = self.story_fixture(self.dir / name)
                self.addCleanup(self.cleanup, ctx)
                self.run_killed(['run', '--plan', STORY_PLAN, '--flow', ctx.flow, '--step', '1'],
                                'run-step.launch.before', state=ctx.state, cwd=ctx.wt,
                                env=ctx.env)
                (ctx.wt / plan).write_text(PLAN, encoding='utf-8')
                res = run_cli(['run', '--plan', plan, '--flow', ctx.flow, '--step', '1',
                               *(['--', *flags] if flags else [])],
                              ctx.state, None, cwd=ctx.wt, env=ctx.env)
                self.assertEqual(res.returncode, 0, explain(res))
                out = json.loads(res.stdout.strip().splitlines()[-1])
                self.assertNotIn('resumed', out)
                meta = common.read_json(ctx.state / 'sessions' / out['session'] / 'session.json')
                self.assertEqual(meta['target'], plan)
                self.assertTrue(set(flags) <= set(meta['argv']), meta['argv'])
                self.assertEqual(self.info(ctx)['steps']['1']['plan'], plan)
                self.assertEqual(left_journals(ctx.state), [])

    def test_a_run_step_with_a_session_refuses_another_plan(self):
        ctx = self.story_fixture(self.dir / 'case')
        self.addCleanup(self.cleanup, ctx)
        self.run_killed(['run', '--plan', STORY_PLAN, '--flow', ctx.flow, '--step', '1'],
                        'run-step.launch.done', state=ctx.state, cwd=ctx.wt, env=ctx.env)
        other = STORY_PLAN.replace('.md', '-v2.md')
        (ctx.wt / other).write_text(PLAN, encoding='utf-8')
        res = run_cli(['run', '--plan', other, '--flow', ctx.flow, '--step', '1'],
                      ctx.state, None, cwd=ctx.wt, env=ctx.env)
        self.assertNotEqual(res.returncode, 0, explain(res))
        self.assertIn('unfinished run with other params', res.stdout + res.stderr)
        self.assertEqual(len(list((ctx.state / 'sessions').iterdir())), 1)

    def test_a_new_revision_after_a_stopped_design_start_logs_the_stopped_one(self):
        ctx = self.flow_fixture(self.dir / 'case')
        self.run_killed(['design', 'start', DESIGN, '--flow', ctx.flow], 'design-start.push.before',
                        state=ctx.state, cwd=ctx.repo, env=ctx.env)
        first = git_out(ctx.repo, 'rev-parse', EPIC)
        (ctx.repo / DESIGN).write_text(SMALL.replace('Digest setups', 'Digest presets'),
                                       encoding='utf-8')
        self.accept(ctx)
        res = self.start(ctx, None)
        self.assertEqual(res.returncode, 0, explain(res))
        self.assertNotIn('resumed', json.loads(res.stdout.strip().splitlines()[-1]))
        end = self.epic_snapshot(ctx)
        self.assertEqual(len(end['commits']), 2)
        self.assertEqual(git_out(ctx.repo, 'rev-parse', f'{EPIC}~1'), first)
        self.assertEqual((end['pushes'], end['remote_is_tip']), (1, True))
        self.assertIn('Digest presets', git_out(ctx.repo, 'show', f'{EPIC}:{DESIGN}'))
        self.assertEqual(end['decisions'], [
            f'A stopped design start of {DESIGN} is replaced (done: branch, files, commit, '
            f'restore); it committed {first[:12]}',
            f'design start took the changes of the flow to {EPIC} (kept: {DESIGN})'])
        [line] = common.read_jsonl(ctx.state / 'flows' / ctx.flow / 'ops' / journal.OPS_LOG)
        self.assertEqual((line['event'], line['journal'], line['reconciled']),
                         ('superseded', 'design-start', True))
        self.assertEqual(left_journals(ctx.state), [])

    def test_a_rerun_reuses_the_branch_that_the_killed_design_worktree_made(self):
        """Killed with the branch made and not recorded in flow.json, and its folder gone: the
        owner mark alone shows that the branch is of this flow."""
        ctx = self.started_fixture(self.dir / 'case')
        self.run_killed(['design', 'worktree', '1', '--flow', ctx.flow],
                        'design-worktree.worktree.done', state=ctx.state, cwd=ctx.repo,
                        env=ctx.env)
        self.assertNotIn('branch', self.info(ctx)['steps']['1'])
        [record] = left_journals(ctx.state, 'design-worktree')
        self.assertNotIn('worktree', record['done'])
        git_out(ctx.repo, 'worktree', 'remove', '--force',
                steps.worktree_of(str(ctx.repo), STORY_BRANCH))
        res = self.open(ctx, None)
        self.assertEqual(res.returncode, 0, explain(res))
        out = json.loads(res.stdout.strip().splitlines()[-1])
        self.assertEqual((out['branch'], out['resumed']), (STORY_BRANCH, True))
        self.assertEqual(self.info(ctx)['steps']['1']['branch'], STORY_BRANCH)

    def test_a_failed_create_ends_the_journal_and_queues_the_story(self):
        ctx = self.started_fixture(self.dir / 'case')
        with self.in_case(ctx), mock.patch.object(
                steps, 'add_worktree', side_effect=flows.FlowError('git worktree add failed')):
            with self.assertRaisesRegex(flows.FlowError, 'git worktree add failed'):
                steps.open_step(ctx.flow, '1')
        self.assertEqual(left_journals(ctx.state), [])
        story = self.info(ctx)['steps']['1']
        self.assertEqual((story['state'], history(story)),
                         ('queued', [('queued', 'planning'), ('planning', 'queued')]))
        res = self.open(ctx, None)
        self.assertEqual(res.returncode, 0, explain(res))
        self.assertEqual(self.info(ctx)['steps']['1']['state'], 'planning')

    def test_an_open_journal_of_a_story_that_failed_meanwhile_ends_with_the_error(self):
        ctx = self.started_fixture(self.dir / 'case')
        self.run_killed(['design', 'worktree', '1', '--flow', ctx.flow],
                        'design-worktree.reserve.before', state=ctx.state, cwd=ctx.repo,
                        env=ctx.env)
        self.assertEqual(len(left_journals(ctx.state, 'design-worktree')), 1)
        with self.in_case(ctx):
            flows.set_step(ctx.flow, '1', 'failed', reason='given up')
        res = self.open(ctx, None)
        self.assertEqual(res.returncode, 1, explain(res))
        self.assertIn('cannot go from failed to planning', res.stdout)
        self.assertEqual(left_journals(ctx.state), [])
        self.assertEqual(self.info(ctx)['steps']['1']['state'], 'failed')
        self.assertEqual(worktree_list(ctx.repo, ctx.folder)[-1][1], EPIC)  # no story worktree


# a design merge killed inside a write of the integration worktree: the patched write leaves
# the first half of the new text in the file (TORN_FILE names it), like a writer that is
# not atomic, then ends the process like SIGKILL. argv: the CLI arguments.
TORN = r"""import os, sys
from pathlib import Path
sys.path.insert(0, os.environ['TORN_SCRIPTS'])
from autopilot_driver import cli, common
real = common.write_text_atomic


def torn(path, text):
    if Path(path).name == os.environ['TORN_FILE']:
        raw = text.encode('utf-8')
        with open(path, 'wb') as fh:
            fh.write(raw[:len(raw) // 2])
        os._exit(137)
    real(path, text)


common.write_text_atomic = torn
sys.exit(cli.main())
"""
NAV = 'docs/backlog/README.md'
MERGE_SESSIONS = {'1': '20261206-100000-run-0001', '2': '20261206-100000-run-0003'}


def item_fields(sid):
    """The checked fields of backlog add for the item of a story (a fixed date)."""
    return {'title': f'Cache item {sid}', 'slug': f'cache-item-{sid}', 'worth': 'yes',
            'priority': 'P2', 'finding_key': f'cache-{sid}', 'where': '',
            'evidence': 'Evidence.', 'criteria': ['Done'], 'related': [], 'added': '2026-12-06',
            'name': f'20261206-cache-item-{sid}.md'}


class MergeCase(KillCase):
    """The fixture of design merge and design publish: an epic with published stories."""

    in_case = staticmethod(StoryOperations.in_case)

    def fixture(self, folder, item=False, stories=('1',), files=None):
        """A started epic; each story worked on in its worktree (files {sid: {name: text}}),
        its run session done and published (with item: a backlog item of the story)."""
        folder.mkdir(parents=True, exist_ok=True)
        env, remote = remote_tools(folder)
        repo = remote_repo(folder, env, 'github')
        (repo / DESIGN).parent.mkdir(parents=True)
        (repo / DESIGN).write_text(SMALL, encoding='utf-8')
        ctx = types.SimpleNamespace(folder=folder, state=folder / 'state', env=env,
                                    remote=remote, repo=repo, wts={})
        with self.in_case(ctx):
            ctx.flow = flows.start_flow('complex', 'build the digest platform',
                                        str(repo))['flow']
            flows.accept_design(ctx.flow, {'path': DESIGN, 'blob': flows.blob_hash(
                (repo / DESIGN).read_bytes())}, 'user')
            ctx.epic = Path(designstart.start_epic(ctx.flow, repo / DESIGN)['worktree'])
            for sid in stories:
                wt = ctx.wts[sid] = Path(steps.open_step(ctx.flow, sid)['worktree'])
                for name, text in ((files or {}).get(sid) or {f'{sid}.txt': f'{sid}\n'}).items():
                    (wt / name).write_text(text, encoding='utf-8')
                git_out(wt, 'add', '.')
                git_out(wt, 'commit', '-qm', f'story {sid}')
                if item:
                    backlog.add_item(wt, item_fields(sid), flow=ctx.flow, step=sid)
                name = MERGE_SESSIONS[sid]
                sdir = ctx.state / 'sessions' / name
                common.write_json(sdir / 'session.json', {
                    'kind': 'run', 'target': 'docs/plans/20261201-story.md', 'repo': str(wt),
                    'argv': ['ralphex', 'docs/plans/20261201-story.md'], 'cli_args': [],
                    'start_branch': git_out(wt, 'branch', '--show-current'), 'flow': ctx.flow,
                    'step': sid, 'design': DESIGN, 'created': time.time()})
                common.write_json(sdir / 'state.json', {'status': 'done', 'events': []})
                flows.set_step(ctx.flow, sid, 'running', session=name)
        for sid in stories:
            res = run_cli(['publish', MERGE_SESSIONS[sid]], ctx.state, cwd=ctx.wts[sid],
                          env=env)
            self.assertEqual(res.returncode, 0, explain(res))
        clear_logs(folder)
        return ctx

    @staticmethod
    def merge(ctx, crash, sid='1'):
        """design merge of a story; crash torn:<file name> kills inside the write of that
        file of the integration worktree (TORN)."""
        if crash and crash.startswith('torn:'):
            program = executable(ctx.folder / 'torn', TORN)
            return run_cli(['design', 'merge', sid, '--flow', ctx.flow], ctx.state, cwd=ctx.repo,
                           env={**ctx.env, 'TORN_FILE': crash[len('torn:'):],
                                'TORN_SCRIPTS': str(SCRIPTS)}, program=program)
        return run_cli(['design', 'merge', sid, '--flow', ctx.flow], ctx.state, crash,
                       cwd=ctx.repo, env=ctx.env)

    @staticmethod
    def info(ctx):
        return common.read_json(ctx.state / 'flows' / ctx.flow / 'flow.json')

    def snapshot(self, ctx):
        """The end state: the pushes, the commits of the epic, the committed table and
        README, the worktree, the story record and the backlog record."""
        tip = git_out(ctx.repo, 'rev-parse', EPIC)
        there = git_out(ctx.repo, 'ls-remote', str(ctx.remote), f'refs/heads/{EPIC}').split()
        git_dir = Path(git_out(ctx.epic, 'rev-parse', '--absolute-git-dir'))
        has_nav = subprocess.run(['git', 'cat-file', '-e', f'{EPIC}:{NAV}'], cwd=ctx.repo,
                                 capture_output=True).returncode == 0
        stories = self.info(ctx)['steps']
        record = common.read_json(ctx.state / 'flows' / ctx.flow / 'backlog.json', {}) or {}
        return {
            'pushes': push_count(ctx.folder), 'remote_is_tip': there[:1] == [tip],
            'commits': git_out(ctx.repo, 'log', '--first-parent', '--format=%s',
                               f'master..{EPIC}').splitlines(),
            'trailers': git_out(ctx.repo, 'log', '--first-parent', '--format=%(trailers)',
                                f'master..{EPIC}').split(),
            'merge_head': (git_dir / 'MERGE_HEAD').exists(),
            'dirty': sorted(porcelain_paths(str(ctx.epic))),
            'design': git_out(ctx.repo, 'show', f'{EPIC}:{DESIGN}'),
            'readme': git_out(ctx.repo, 'show', f'{EPIC}:{NAV}') if has_nav else None,
            'stories': {k: (s.get('state'), history(s), s.get('merged_sha') == tip
                            if s.get('state') == 'done' else None)
                        for k, s in stories.items()},
            'items': {k: e.get('state') for k, e in (record.get('items') or {}).items()},
            'decisions': [d.get('text') for d in common.read_jsonl(
                ctx.state / 'flows' / ctx.flow / 'decisions.jsonl')],
            'local': git_out(ctx.repo, 'branch', '--format=%(refname:short)').split(),
            'remote': [line.split('refs/heads/')[1] for line in git_out(
                ctx.repo, 'ls-remote', '--heads', str(ctx.remote)).splitlines()],
            'worktrees': {sid: wt.exists() for sid, wt in ctx.wts.items()},
            'cleaned': {k: (s.get('worktree_removed'), s.get('cleaned'))
                        for k, s in stories.items() if k in ctx.wts},
        }

    def matrix(self, item):
        return Matrix(self, lambda folder: self.fixture(folder, item=item), self.merge,
                      self.snapshot, {'merge': epicmerge.MERGE_STEPS},
                      extra=[*STATE_WRITES, *cleanup.CLEANUP_POINTS])

    def check_end(self, end):
        # two pushes: the epic, then the delete of the story branch
        self.assertEqual((end['pushes'], end['remote_is_tip'], end['merge_head'], end['dirty']),
                         (2, True, False, []))
        self.assertEqual((end['worktrees'], end['cleaned']['1']), ({'1': False}, (True, True)))
        self.assertEqual((sorted(end['local']), sorted(end['remote'])),
                         ([EPIC, 'master'], [EPIC, 'master']))
        self.assertEqual(end['commits'][:2], ['docs(epic): story 1 done',
                                              'Merge story 1: Crawler catalog '
                                              '(https://github.com/o/r/pull/11)'])
        self.assertEqual(end['trailers'], ['autopilot-merge:', '1'])
        self.assertEqual(end['stories']['1'], ('done', [
            ('queued', 'planning'), ('planning', 'running'), ('running', 'merging'),
            ('merging', 'done')], True))
        self.assertIn('| 1 | Crawler catalog | none | done |', end['design'])
        self.assertEqual(end['decisions'], [])


class DesignMerge(MergeCase):
    """design merge killed at every crash point, with and without a backlog item: the same
    command continues with one merge commit, one table commit, one push, the story done, and
    no MERGE_HEAD left. A merge of another story first completes an unfinished one."""

    def test_design_merge(self):
        matrix = self.matrix(item=False)
        self.assertEqual(matrix.points()[:3], ['merge.begin', 'merge.begin.before',
                                               'merge.begin.done'])
        matrix.run()
        end = matrix.expected
        self.check_end(end)
        self.assertEqual((end['readme'], end['items']), (None, {}))

    def test_design_merge_with_a_backlog_item(self):
        matrix = self.matrix(item=True)
        matrix.run()
        end = matrix.expected
        self.check_end(end)
        self.assertEqual(end['readme'].count('](20261206-cache-item-1.md) (P2).'), 1)
        self.assertEqual(end['items'], {'cache-1': 'merged'})

    def test_a_torn_write_inside_update_epic_files_is_built_again_from_head(self):
        """A kill in the middle of the write of the table or the README leaves a torn file;
        the retry builds both from HEAD and ends with the files of a run with no kill."""
        matrix = self.matrix(item=True)
        expected = matrix.twin()
        for rel in (DESIGN, NAV):
            with self.subTest(torn=rel):
                ctx = matrix.case(f'torn-{Path(rel).name}')
                killed = self.merge(ctx, f'torn:{Path(rel).name}')
                self.assertEqual(killed.returncode, KILLED, explain(killed))
                torn = (ctx.epic / rel).read_text(encoding='utf-8')
                self.assert_state_sound(ctx.state)
                again = self.merge(ctx, None)
                self.assertEqual(again.returncode, 0, explain(again))
                self.assertTrue(json.loads(again.stdout.strip().splitlines()[-1])['resumed'])
                self.assertEqual(left_journals(ctx.state), [])
                self.assertEqual(self.snapshot(ctx), expected)
                done = (ctx.epic / rel).read_text(encoding='utf-8')
                self.assertTrue(done.startswith(torn) and len(torn) < len(done))

    def test_a_merge_finishes_the_merge_that_a_kill_stopped_first(self):
        """Story 1 killed after its push: the merge of story 2 completes it first, so no
        table commit shows story 1 merging, and each story has one push and one done line."""
        ctx = self.fixture(self.dir / 'case', stories=('1', '2'))
        self.run_killed(['design', 'merge', '1', '--flow', ctx.flow], 'merge.push.done',
                        state=ctx.state, cwd=ctx.repo, env=ctx.env)
        self.assertEqual(self.info(ctx)['steps']['1']['state'], 'merging')
        self.assert_state_sound(ctx.state)
        res = self.merge(ctx, None, sid='2')
        self.assertEqual(res.returncode, 0, explain(res))
        out = json.loads(res.stdout.strip().splitlines()[-1])
        self.assertEqual((out['state'], out['settled']), ('done', [{'step': '1', 'state': 'done'}]))
        end = self.snapshot(ctx)
        self.assertEqual((end['pushes'], end['remote_is_tip'], end['dirty']), (4, True, []))
        self.assertEqual(end['worktrees'], {'1': False, '2': False})
        self.assertEqual([s for s in end['commits'] if s.startswith('docs(epic)')],
                         ['docs(epic): story 2 done', 'docs(epic): story 1 done'])
        for sid in ('1', '2'):
            self.assertEqual(end['stories'][sid][1][-2:], [('running', 'merging'),
                                                            ('merging', 'done')])
        tables = git_out(ctx.repo, 'log', '--format=%H', '--grep=^docs(epic)', EPIC).split()
        for commit in tables:
            self.assertNotIn('| merging |', git_out(ctx.repo, 'show', f'{commit}:{DESIGN}'))
        self.assertEqual(left_journals(ctx.state), [])
        again = self.merge(ctx, None, sid='1')
        self.assertEqual(again.returncode, 0, explain(again))
        self.assertTrue(json.loads(again.stdout.strip().splitlines()[-1])['already'])

    def test_a_pending_merge_that_cannot_finish_is_logged_and_kept(self):
        ctx = self.fixture(self.dir / 'case', stories=('1', '2'))
        self.run_killed(['design', 'merge', '1', '--flow', ctx.flow], 'merge.begin.done',
                        state=ctx.state, cwd=ctx.repo, env=ctx.env)
        common.write_json(ctx.state / 'sessions' / MERGE_SESSIONS['1'] / 'state.json',
                          {'status': 'running', 'events': []})  # its run was resumed
        res = self.merge(ctx, None, sid='2')
        self.assertEqual(res.returncode, 0, explain(res))
        out = json.loads(res.stdout.strip().splitlines()[-1])
        self.assertEqual(out['state'], 'done')
        self.assertEqual(out['settled'][0]['step'], '1')
        self.assertIn('is running, not done', out['settled'][0]['error'])
        [line] = self.snapshot(ctx)['decisions']
        self.assertTrue(line.startswith('The unfinished design merge of story 1 cannot finish '
                                        'before the merge of story 2'), line)
        self.assertEqual([r['key'] for r in left_journals(ctx.state, 'merge')], ['1'])

    def test_a_kill_after_a_conflict_blocks_the_story_once(self):
        both = {'1': {'shared.txt': 'one\n'}, '2': {'shared.txt': 'two\n'}}
        ctx = self.fixture(self.dir / 'case', stories=('1', '2'), files=both)
        self.assertEqual(self.merge(ctx, None).returncode, 0)
        tip = git_out(ctx.repo, 'rev-parse', EPIC)
        self.run_killed(['design', 'merge', '2', '--flow', ctx.flow], 'merge.merge.done',
                        state=ctx.state, cwd=ctx.repo, env=ctx.env)
        res = self.merge(ctx, None, sid='2')
        self.assertEqual(res.returncode, 0, explain(res))
        out = json.loads(res.stdout.strip().splitlines()[-1])
        self.assertEqual((out['state'], out['conflicts'], out['blocked'], out['resumed']),
                         ('blocked', ['shared.txt'], ['3'], True))
        story = self.info(ctx)['steps']['2']
        self.assertEqual(history(story)[-2:], [('running', 'merging'), ('merging', 'blocked')])
        self.assertEqual((git_out(ctx.repo, 'rev-parse', EPIC), left_journals(ctx.state)),
                         (tip, []))
        again = self.merge(ctx, None, sid='2')
        self.assertEqual(again.returncode, 1, explain(again))
        self.assertIn('still has the commit that conflicted', again.stdout)

    def test_adopted_needs_the_guard_lock(self):
        ops = journal.ops_dir(flow='f1')
        with self.assertRaisesRegex(journal.JournalError, 'without its operation lock'):
            with journal.adopted(ops, 'merge', '1', ops / 'git.lock'):
                pass
        with gitlock.git_lock('f1') as held, journal.adopted(ops, 'merge', '1', held):
            j = journal.begin(ops, 'merge', '1', params={'sha': 'a'}, steps=('a',))
            j.finish()
        self.assertEqual(common.held_locks(), [])


class DesignPublish(MergeCase):
    """design publish killed between its push and its pull request, and before its flow
    record: a rerun pushes once and opens one pull request (no journal)."""

    @staticmethod
    def publish(ctx, crash):
        return run_cli(['design', 'publish', '--flow', ctx.flow], ctx.state, crash,
                       cwd=ctx.repo, env=ctx.env)

    def test_a_kill_between_the_push_and_the_pull_request(self):
        for point in steps.DESIGN_PUBLISH_POINTS:
            with self.subTest(point=point):
                ctx = self.fixture(self.dir / point)
                self.assertEqual(self.merge(ctx, None).returncode, 0)
                (ctx.epic / 'notes.txt').write_text('notes\n', encoding='utf-8')
                git_out(ctx.epic, 'add', '.')
                git_out(ctx.epic, 'commit', '-qm', 'notes')
                clear_logs(ctx.folder)
                self.run_killed(['design', 'publish', '--flow', ctx.flow], point,
                                state=ctx.state, cwd=ctx.repo, env=ctx.env)
                self.assert_state_sound(ctx.state)
                res = self.publish(ctx, None)
                self.assertEqual(res.returncode, 0, explain(res))
                out = json.loads(res.stdout.strip().splitlines()[-1])
                calls = [json.loads(line) for line in
                         (ctx.folder / 'gh.jsonl').read_text().splitlines()]
                self.assertEqual((push_count(ctx.folder),
                                  sum(c[:2] == ['pr', 'create'] for c in calls)), (1, 1))
                url = out['pr']['url']
                self.assertEqual(self.info(ctx)['epic']['pr'], url)
                prs = json.loads((ctx.folder / 'prs.json').read_text())
                self.assertEqual([(p['head'], p['base'], p['draft']) for p in prs
                                  if p['head'] == EPIC], [(EPIC, 'master', True)])


# the open prompt of a worker session whose prompts go to the question queue
# a runner that asks one yes/no question at its first start, logs the answer line it reads and
# then waits; a later attempt (a restarted supervisor) asks nothing
ASKING_RUNNER = """import os, sys, time
if '--version' in sys.argv:
    print('ralphex v1.7.0-windows.4')
    sys.exit(0)
print('--- task iteration 1 ---', flush=True)
if not os.path.exists(os.environ['FAKE_ASKED']):
    open(os.environ['FAKE_ASKED'], 'w').close()
    sys.stdout.write('Use the cache? [y/N]: ')
    sys.stdout.flush()
    line = sys.stdin.readline()
    with open(os.environ['FAKE_ANSWERS'], 'a') as fh:
        fh.write(line.strip() + '\\n')
time.sleep(600)
"""


class InboxDelivery(KillCase):
    """A real supervisor killed inside process_inbox after it sent a queue answer to its runner
    (inbox.sent), or after the receipt (inbox.receipt). The runner, its child, runs on with the
    answer. A new supervisor of the session (Story 4 restarts it), started at once while the
    orphan runner runs or after it ended, sends nothing twice: one delivered answer, one
    receipt, no message left, the question answered."""

    def fixture(self, folder):
        ctx = RunNewWorktree.fixture(self, folder)
        ctx.env.update(AUTOPILOT_CLI=str(executable(folder / 'asking', ASKING_RUNNER)),
                       FAKE_ASKED=str(folder / 'asked'), FAKE_ANSWERS=str(folder / 'answers.log'))
        self.addCleanup(stop_sessions, ctx.state)
        return ctx

    @staticmethod
    def st(ctx):
        return common.read_json(ctx.sdir / 'state.json', {}) or {}

    def cli(self, ctx, *args, crash=None):
        res = run_cli(list(args), ctx.state, crash, cwd=ctx.repo, env=ctx.env)
        self.assertEqual(res.returncode, 0, explain(res))
        return json.loads(res.stdout.strip().splitlines()[-1])

    def lines(self, ctx, kind):
        return [d.get('answer') for d in common.read_jsonl(ctx.sdir / 'decisions.jsonl')
                if d.get('kind') == kind and d.get('qid') == ctx.qid]

    def answered(self, ctx):
        """The session prompt is open, its queue question is answered with yes: the answer
        message is in the inbox for the supervisor (whose environment holds crash)."""
        out = self.cli(ctx, 'run', '--plan', PLAN_REL, '--new-worktree', '--flow', ctx.flow,
                       crash=ctx.crash)
        ctx.sdir = ctx.state / 'sessions' / out['session']
        wait_until(self, lambda: (self.st(ctx).get('waiting') or {}).get('id'),
                   what='the runner prompt')
        prompt = self.st(ctx)['waiting']['id']
        ctx.qid = self.cli(ctx, 'question', 'add', '--flow', ctx.flow, '--from', 'worker-1',
                           '--question', 'Use the cache?', '--recommend', '1', '--reason',
                           'faster', '--decision', 'runtime', '--session', ctx.sdir.name,
                           '--prompt', str(prompt))['qid']
        self.cli(ctx, 'question', 'answer', ctx.qid, '--choice', '1', '--by', 'user')

    def delivered(self, ctx):
        """Wait until the message is gone and its receipt is logged; the end state."""
        wait_until(self, lambda: not list((ctx.sdir / 'inbox').glob('*.json'))
                   and self.lines(ctx, 'answer'), what='the receipt')
        answers = Path(ctx.env['FAKE_ANSWERS'])
        wait_until(self, answers.exists, what='the runner reads the answer')
        q = common.read_json(ctx.state / 'flows' / ctx.flow / 'questions' / 'q1.json')
        return {'runner_got': answers.read_text().splitlines(),
                'sending': self.lines(ctx, 'sending'), 'receipts': self.lines(ctx, 'answer'),
                'question': (q['state'], q['answer']['summary'])}

    def twin(self):
        ctx = self.fixture(self.dir / 'twin')
        ctx.crash = None
        self.answered(ctx)
        return self.delivered(ctx)

    def restart(self, ctx):
        """A new supervisor of the session, as Story 4 starts it (no crash point)."""
        with open(ctx.sdir / 'supervisor.log', 'ab') as log:
            proc = subprocess.Popen(
                [sys.executable, str(CLI), '_supervise', str(ctx.sdir)],
                cwd=common.read_json(ctx.sdir / 'session.json')['repo'],
                env=child_env(ctx.state, None, ctx.env), stdin=subprocess.DEVNULL, stdout=log,
                stderr=subprocess.STDOUT, **common.detach_kwargs())
        self.addCleanup(stop_pid, proc.pid)
        threading.Thread(target=proc.wait, daemon=True).start()  # no zombie of this test

    def test_a_kill_after_the_send_delivers_the_answer_once(self):
        expected = self.twin()
        self.assertEqual(expected, {'runner_got': ['y'], 'sending': ['yes'],
                                    'receipts': ['yes'], 'question': ('answered', 'yes')})
        for point, at_once in (('inbox.sent', True), ('inbox.sent', False),
                               ('inbox.receipt', True)):
            with self.subTest(point=point, at_once=at_once):
                ctx = self.fixture(self.dir / f"{point}-{'at-once' if at_once else 'after'}")
                ctx.crash = point
                self.answered(ctx)
                first = self.st(ctx)['pid']
                wait_until(self, lambda: not common.pid_alive(first),
                           what=f'the supervisor ends at {point}')
                runner = self.st(ctx)['child_pid']
                self.addCleanup(stop_pid, runner)
                self.assertTrue((ctx.sdir / 'inbox' / f'answer-{ctx.qid}.json').exists())
                self.assertEqual(self.lines(ctx, 'sending'), ['yes'])
                self.assertEqual(self.lines(ctx, 'answer'),
                                 [] if point == 'inbox.sent' else ['yes'])
                self.assert_state_sound(ctx.state)
                if at_once:
                    self.assertTrue(common.pid_alive(runner), 'the runner ended with it')
                else:
                    stop_pid(runner)
                    wait_until(self, lambda: not common.pid_alive(runner),
                               what='the orphan runner ends')
                self.restart(ctx)
                self.assertEqual(self.delivered(ctx), expected)
                self.assertNotEqual(self.st(ctx)['pid'], first)
                self.assert_state_sound(ctx.state)


STORE_PROMPT = {'id': 3, 'kind': 'choice', 'question': 'Pick a store',
                'options': ['SQLite', 'Files'], 'free_text': False, 'queue': True,
                'deadline': None}


class QueueAnswer(KillCase):
    """question answer killed at every crash point of its answer journal: the next queue call
    delivers the stored answer and ends like a run with no kill. One inbox message, one logged
    answer, one approval, and the question ends answered. The first answer wins."""

    @staticmethod
    @contextlib.contextmanager
    def in_case(ctx):
        with mock.patch.dict(os.environ, {**ctx.env, 'AUTOPILOT_STATE_DIR': str(ctx.state)}):
            yield

    def base_fixture(self, folder, kind):
        folder.mkdir(parents=True, exist_ok=True)
        repo = folder / 'repo'
        git_out(folder, 'init', '-q', '-b', 'master', str(repo))
        (repo / 'README.md').write_text('readme\n', encoding='utf-8')
        git_out(repo, 'add', '.')
        git_out(repo, 'commit', '-qm', 'init')
        ctx = types.SimpleNamespace(folder=folder, state=folder / 'state', repo=repo, sdir=None,
                                    env={'AUTOPILOT_CONFIG': str(folder / 'none'),
                                         'AUTOPILOT_TIMEOUTS': ''})
        with self.in_case(ctx):
            ctx.flow = flows.start_flow(kind, 'add caching', str(repo))['flow']
        return ctx

    def session_fixture(self, folder):
        """A worker session that waits on STORE_PROMPT (no supervisor) and its queue question."""
        ctx = self.base_fixture(folder, 'simple')
        ctx.sdir = ctx.state / 'sessions' / '20261201-120000-run-0001'
        common.make_dirs(ctx.sdir / 'inbox')
        common.write_json(ctx.sdir / 'session.json', {'kind': 'run', 'flow': ctx.flow,
                                                      'queue_prompts': True})
        common.write_json(ctx.sdir / 'state.json', {'status': 'waiting',
                                                    'waiting': dict(STORE_PROMPT), 'seq': 5})
        with self.in_case(ctx):
            ctx.qid = questions.add(ctx.flow, 'worker-1', 'Pick a store', 'fewer services',
                                    'choice', recommend=2, session=ctx.sdir.name,
                                    prompt=3)['qid']
        return ctx

    def review_fixture(self, folder):
        """A complex flow and its design-review question (yes approves the epic file)."""
        ctx = self.base_fixture(folder, 'complex')
        (ctx.repo / DESIGN).parent.mkdir(parents=True)
        (ctx.repo / DESIGN).write_text(SMALL, encoding='utf-8')
        with self.in_case(ctx):
            ctx.qid = questions.add(ctx.flow, 'design-1', 'Start the stories of this epic?',
                                    'the design is ready', 'design', recommend=1,
                                    approve_design=str(ctx.repo / DESIGN))['qid']
        return ctx

    @staticmethod
    def answer(ctx, crash, choice=2):
        return run_cli(['question', 'answer', ctx.qid, '--choice', str(choice), '--by', 'user'],
                       ctx.state, crash, cwd=ctx.repo, env=ctx.env)

    @staticmethod
    def snapshot(ctx):
        fdir = ctx.state / 'flows' / ctx.flow
        q = common.read_json(fdir / 'questions' / 'q1.json')
        info = common.read_json(fdir / 'flow.json')
        untimed = lambda d: {k: v for k, v in (d or {}).items() if k not in ('t', 't_iso')}  # noqa: E731
        out = {
            'question': {'state': q['state'], 'answer': untimed(q.get('answer')),
                         'delivered': q.get('delivered'), 'accepted': untimed(q.get('accepted')),
                         'accept_error': q.get('accept_error')},
            'flow_log': [(d.get('kind'), d.get('by'), d.get('qid'), d.get('answer'))
                         for d in common.read_jsonl(fdir / 'decisions.jsonl')],
            'accepted_design': untimed(info.get('accepted_design')),
        }
        if ctx.sdir:
            out.update(
                inbox={p.name: json.loads(p.read_text(encoding='utf-8'))
                       for p in sorted((ctx.sdir / 'inbox').glob('*.json'))},
                answered=common.read_json(ctx.sdir / 'answered.json'),
                session_log=common.read_jsonl(ctx.sdir / 'decisions.jsonl'))
        return json.loads(json.dumps(out).replace(ctx.flow, '<flow>'))  # each case has its own

    def matrix(self, fixture, command=None):
        return Matrix(self, fixture, command or self.answer, self.snapshot,
                      {'answer': delivery.ANSWER_STEPS}, extra=STATE_WRITES)

    def test_a_session_question(self):
        matrix = self.matrix(self.session_fixture)
        self.assertEqual(matrix.points()[:3],
                         ['answer.begin', 'answer.post.before', 'answer.post.done'])
        matrix.run()
        end = matrix.expected
        self.assertEqual(end['inbox'], {'answer-<flow>.q1.json': {
            'send': '2\n', 'summary': 'Files', 'by': 'user', 'reason': None, 'prompt_id': 3,
            'qid': '<flow>.q1'}})
        self.assertEqual(end['answered'], {'prompt_id': 3})
        self.assertEqual(end['question']['state'], 'answered')
        self.assertEqual(end['question']['delivered'],
                         {'session': '20261201-120000-run-0001', 'prompt_id': 3, 'sent': 'Files'})
        self.assertEqual((end['question']['answer']['summary'], end['question']['answer']['by']),
                         ('Files', 'user'))
        self.assertEqual((end['flow_log'], end['session_log']), ([], []))

    def test_a_design_review_question_with_its_approval(self):
        matrix = self.matrix(self.review_fixture, lambda ctx, crash: self.answer(ctx, crash, 1))
        matrix.run()
        end = matrix.expected
        qid = '<flow>.q1'
        self.assertEqual(end['flow_log'], [['answer', 'user', qid, 'yes']])
        self.assertEqual(end['question']['state'], 'answered')
        self.assertEqual(end['accepted_design']['qid'], qid)
        self.assertEqual(end['accepted_design']['path'], DESIGN)
        self.assertEqual(end['question']['accepted'], end['accepted_design'])
        self.assertIsNone(end['question']['accept_error'])

    def test_a_different_second_answer_does_not_replace_the_first(self):
        for fixture, first, second, point in (
                (self.session_fixture, 2, 1, 'answer.post.before'),
                (self.session_fixture, 2, 1, 'answer.save.before'),
                (self.review_fixture, 1, 2, 'answer.accept.before'),
                (self.review_fixture, 1, 2, 'answer.begin')):
            with self.subTest(fixture=fixture.__name__, point=point):
                ctx = fixture(self.dir / f'{fixture.__name__}-{point}')
                self.assertEqual(self.answer(ctx, point, first).returncode, KILLED)
                self.assert_state_sound(ctx.state)
                res = self.answer(ctx, None, second)
                self.assertEqual(res.returncode, 1, explain(res))
                self.assertIn('is answered (by user: ', res.stdout)
                end = self.snapshot(ctx)
                self.assertEqual(left_journals(ctx.state), [])
                if ctx.sdir:
                    [msg] = end['inbox'].values()
                    self.assertEqual((msg['send'], msg['summary']), ('2\n', 'Files'))
                    self.assertEqual(end['question']['answer']['summary'], 'Files')
                else:
                    self.assertEqual([line[3] for line in end['flow_log']], ['yes'])
                    self.assertEqual(end['question']['answer']['summary'], 'yes')
                    self.assertEqual(end['accepted_design']['qid'], '<flow>.q1')
                # the same first answer again reports it, once more nothing is sent
                again = self.answer(ctx, None, first)
                self.assertEqual(again.returncode, 0, explain(again))
                self.assertTrue(json.loads(again.stdout)['sent'])
                self.assertEqual(self.snapshot(ctx), end)

    def test_a_failed_approval_is_stored_and_not_tried_again_by_a_rerun(self):
        ctx = self.review_fixture(self.dir / 'case')

        class Stop(Exception):
            pass

        with self.in_case(ctx):
            # the approval fails, then a kill comes after its marker (before the save step)
            with mock.patch.object(delivery, 'accept_design',
                                   side_effect=flows.FlowError('the epic has changed')), \
                    mock.patch.object(delivery, 'save_answer', side_effect=Stop), \
                    self.assertRaises(Stop):
                questions.answer(ctx.qid, choice=1, by='user')
            self.assertEqual(len(left_journals(ctx.state)), 1)
            # the rerun takes the stored error: it does not approve now that it could
            with mock.patch.object(delivery, 'accept_design',
                                   wraps=delivery.accept_design) as accept:
                out = questions.answer(ctx.qid, choice=1, by='user')
            accept.assert_not_called()
        self.assertEqual((out['state'], out['accept_error']), ('answered', 'the epic has changed'))
        end = self.snapshot(ctx)
        self.assertEqual(end['question']['accept_error'], 'the epic has changed')
        self.assertEqual((end['question']['accepted'], end['accepted_design']), ({}, {}))
        self.assertEqual([line[0] for line in end['flow_log']], ['answer'])
        self.assertEqual(left_journals(ctx.state), [])

    def test_any_queue_call_continues_a_stopped_answer(self):
        ctx = self.session_fixture(self.dir / 'case')
        self.assertEqual(self.answer(ctx, 'answer.post.done').returncode, KILLED)
        # the message and answered.json are written: the prompt looks answered outside the
        # queue, but the pending journal goes first, so the question is never stale
        listed = run_cli(['question', 'list', '--flow', ctx.flow], ctx.state, cwd=ctx.repo,
                         env=ctx.env)
        self.assertEqual(listed.returncode, 0, explain(listed))
        [q] = json.loads(listed.stdout)['questions']
        self.assertEqual((q['state'], q['answer']['summary']), ('answered', 'Files'))
        self.assertEqual(left_journals(ctx.state), [])
        self.assertEqual(len(list((ctx.sdir / 'inbox').glob('*.json'))), 1)

    def test_an_unreadable_journal_stops_only_its_question(self):
        ctx = self.session_fixture(self.dir / 'case')
        ops = ctx.state / 'flows' / ctx.flow / 'ops'
        common.make_dirs(ops)
        (ops / f'answer-{ctx.qid}.json').write_text('{torn', encoding='utf-8')
        res = self.answer(ctx, None)
        self.assertEqual(res.returncode, 1, explain(res))
        self.assertIn('cannot be read', res.stdout)
        listed = run_cli(['question', 'list', '--flow', ctx.flow], ctx.state, cwd=ctx.repo,
                         env=ctx.env)
        self.assertEqual(listed.returncode, 0, explain(listed))
        self.assertEqual(json.loads(listed.stdout)['questions'][0]['state'], 'open')
        self.assertEqual(list((ctx.sdir / 'inbox').glob('*.json')), [])


if __name__ == '__main__':
    unittest.main()
