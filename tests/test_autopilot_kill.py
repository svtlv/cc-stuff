"""Kill safety: the step journal (journal.py) and the kill-test harness.

The harness runs a real process with AUTOPILOT_CRASH_AT, so it ends like SIGKILL (exit 137, no
finally block, no lock release). It checks the state folder, runs the same command again with
no kill and compares the end state with a twin run that had no kill. Every test uses its own
temporary state folder, never the user's.
"""
import collections
import contextlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'autopilot/skills/autopilot/scripts'
CLI = SCRIPTS / 'autopilot.py'
DRIVER_DOC = ROOT / 'autopilot/skills/autopilot/references/driver.md'
sys.path.insert(0, str(SCRIPTS))
from autopilot_driver import common, gitlock, journal  # noqa: E402

KILLED = 137
STALE_S = 1  # AUTOPILOT_LOCK_STALE of a killed run, of its rerun and of the lock check
TEST_ONLY = ('AUTOPILOT_CRASH_AT', 'AUTOPILOT_LOCK_STALE')
HOST_VARS = ('CLAUDE_CODE_SESSION_ID', 'CODEX_THREAD_ID', 'ORCA_TERMINAL_HANDLE', 'TMUX_PANE',
             'WEZTERM_PANE', 'KITTY_WINDOW_ID', 'ITERM_SESSION_ID')
GIT_ID = {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t',
          'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@t'}


def child_env(state, crash=None, extra=None):
    """The environment of a child: its own state folder and the short stale time; the crash
    point when one is given. No host session variable, so no chat is woken."""
    env = {k: v for k, v in os.environ.items() if k not in TEST_ONLY + HOST_VARS}
    env.update(GIT_ID, AUTOPILOT_STATE_DIR=str(state), AUTOPILOT_LOCK_STALE=str(STALE_S),
               **(extra or {}))
    if crash:
        env['AUTOPILOT_CRASH_AT'] = crash
    return env


def run_process(argv, state, crash=None, cwd=None, env=None, timeout=120):
    return subprocess.run([str(a) for a in argv], cwd=cwd, env=child_env(state, crash, env),
                          capture_output=True, text=True, encoding='utf-8', errors='replace',
                          timeout=timeout, stdin=subprocess.DEVNULL)


def run_cli(args, state, crash=None, cwd=None, env=None, program=CLI):
    """The real CLI (autopilot.py), or another driver program, in a child process."""
    return run_process([sys.executable, program, *args], state, crash, cwd, env)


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


class KillCase(unittest.TestCase):
    """A test with its own temporary folder and state folder."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve()
        self.state = self.dir / 'state'
        patcher = mock.patch.dict(os.environ, {'AUTOPILOT_STATE_DIR': str(self.state)})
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
        folder = self.test.dir / 'matrix' / re.sub(r'[^A-Za-z0-9._-]', '_', name)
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
        try:
            killed = self.command(ctx, point)
            self.test.assertEqual(killed.returncode, KILLED,
                                  f'crash point {point} not reached: ' + explain(killed))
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
        for argv in (['init', '-q'], ['commit', '-q', '--allow-empty', '-m', 'init']):
            subprocess.run(['git', *argv], cwd=repo, check=True, capture_output=True,
                           env={**os.environ, **GIT_ID})
        return repo

    def test_run_killed_ends_the_real_cli_at_a_point_and_the_state_stays_sound(self):
        repo = self.repo()
        args = ['flow', 'start', '--kind', 'simple', '--task', 'add caching']
        self.run_killed(args, 'state-write.tmp', cwd=repo)
        self.assert_state_sound()
        self.assertEqual(list(self.state.rglob('flow.json')), [])  # killed before the rename
        res = run_cli(args, self.state, cwd=repo)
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
    """{operation: (operation lock, also held)} of the Kill Safety table in driver.md."""
    text = DRIVER_DOC.read_text(encoding='utf-8').split('## Kill Safety', 1)[1].split('\n## ')[0]
    rows = {}
    for line in text.splitlines():
        cells = [c.strip() for c in line.strip().strip('|').split('|')]
        if len(cells) == 3 and cells[0] not in ('Operation', '---'):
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
            'queue answer'])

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

    def test_an_operation_lock_inside_git_lock_names_both(self):
        with self.git(), self.assertRaisesRegex(journal.LockOrderError,
                                                r'merge-3\.lock before .*git\.lock'):
            with journal.op_lock(journal.ops_dir(flow=self.FLOW), 'merge', self.SID):
                pass
        self.assertEqual(common.held_locks(), [])


if __name__ == '__main__':
    unittest.main()
