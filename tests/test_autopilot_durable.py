"""Kill-safe state files: atomic writes, torn-line logs, the crash hook and the lock file."""
import ast
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'autopilot/skills/autopilot/scripts'
PACKAGE = SCRIPTS / 'autopilot_driver'
sys.path.insert(0, str(SCRIPTS))
from autopilot_driver import answers, common, procinfo, report, watch  # noqa: E402
from autopilot_driver.supervisor.core import SupervisorCore  # noqa: E402

KILLED = 137


def run_python(code, env=None, **kwargs):
    """Run code in a fresh interpreter that imports the driver package."""
    prelude = f'import sys; sys.path.insert(0, {str(SCRIPTS)!r})\n'
    return subprocess.run([sys.executable, '-c', prelude + textwrap.dedent(code)],
                          capture_output=True, text=True, timeout=60,
                          env={**os.environ, **(env or {})}, **kwargs)


class TempDir(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        # never the user's state folder: everything here runs in the temp folder
        env = mock.patch.dict(os.environ, {'AUTOPILOT_STATE_DIR': str(self.dir / 'state')})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop('AUTOPILOT_CRASH_AT', None)
        os.environ.pop('AUTOPILOT_LOCK_STALE', None)


class CrashPoint(TempDir):
    def test_crash_point_does_nothing_without_the_variable(self):
        common.crash_point('state-write.tmp')
        with mock.patch.dict(os.environ, {'AUTOPILOT_CRASH_AT': 'another.point'}):
            common.crash_point('state-write.tmp')

    def test_crash_point_ends_the_process_like_a_kill(self):
        marker = self.dir / 'finally.txt'
        res = run_python(f'''
            from autopilot_driver import common
            try:
                print('before', flush=False)
                common.crash_point('x.step.before')
            finally:
                open({str(marker)!r}, 'w').write('ran')
            ''', env={'AUTOPILOT_CRASH_AT': 'x.step.before'})
        self.assertEqual(res.returncode, KILLED)
        self.assertIn('before', res.stdout)  # stdout is flushed
        self.assertFalse(marker.exists())     # no finally block runs

    def test_a_labelled_child_runs_on_after_the_kill(self):
        """The child writes its output after the kill, then ends its work: its output goes to
        a temp file, never to the pipe of a dead parent (SIGPIPE would end it there)."""
        done, gate = self.dir / 'child-done.txt', self.dir / 'gate'
        child = [sys.executable, '-c',
                 'import os, sys, time\n'
                 f'end = time.time() + 30\nwhile not os.path.exists({str(gate)!r}) and '
                 'time.time() < end: time.sleep(0.05)\n'
                 'print("x" * 200000); print("e" * 200000, file=sys.stderr); sys.stdout.flush()\n'
                 f'open({str(done)!r}, "w").write("ok")']
        res = run_python(f'''
            from autopilot_driver import common
            common.run_quiet({child!r}, label='slow')
            print('not reached')
            ''', env={'AUTOPILOT_CRASH_AT': 'proc.slow.started'})
        self.assertEqual(res.returncode, KILLED)
        self.assertNotIn('not reached', res.stdout)
        self.assertFalse(done.exists())  # the CLI did not wait for its child: it waits for gate
        gate.write_text('go')
        for _ in range(100):
            if done.exists():
                break
            time.sleep(0.1)
        self.assertEqual(done.read_text(), 'ok')

    def test_a_label_without_the_crash_point_runs_the_child_as_before(self):
        code, out = common.run_quiet([sys.executable, '-c', 'print("hi")'], label='slow')
        self.assertEqual((code, out), (0, 'hi'))
        both = [sys.executable, '-c',
                # bytes: on Windows a text print would turn the line end into \r\r\n
                'import sys; sys.stdout.buffer.write(b"out\\r\\nmore\\r\\n"); sys.stdout.flush(); '
                'print("err", file=sys.stderr); sys.exit(3)']
        for label in (None, 'slow'):
            with self.subTest(label=label):
                self.assertEqual(common.run_quiet(both, label=label), (3, 'out\nmore\nerr'))
                self.assertEqual(common.run_quiet(both, label=label, stderr=False),
                                 (3, 'out\nmore'))

    def test_the_child_watch_learns_the_pid_before_the_crash_point(self):
        seen = []
        note = lambda label, pid: seen.append((label, pid, os.getpid()))  # noqa: E731
        common.CHILD_WATCH.append(note)
        self.addCleanup(common.CHILD_WATCH.remove, note)
        code, out = common.run_quiet([sys.executable, '-c', 'import os; print(os.getpid())'],
                                     label='slow')
        self.assertEqual((code, seen), (0, [('slow', int(out), os.getpid())]))
        common.run_quiet([sys.executable, '-c', 'pass'])  # no label: no note
        self.assertEqual(len(seen), 1)

    def test_a_note_that_fails_stops_the_child(self):
        done, gate, pids = self.dir / 'child-done.txt', self.dir / 'gate', []
        child = [sys.executable, '-c',
                 'import os, time\n'
                 f'end = time.time() + 30\nwhile not os.path.exists({str(gate)!r}) and '
                 'time.time() < end: time.sleep(0.05)\n'
                 f'open({str(done)!r}, "w").write("ok")']

        def note(label, pid):
            pids.append(pid)
            raise RuntimeError('the journal cannot be written')

        common.CHILD_WATCH.append(note)
        self.addCleanup(common.CHILD_WATCH.remove, note)
        with self.assertRaises(RuntimeError):
            common.run_quiet(child, label='slow')
        [pid] = pids
        self.assertFalse(common.pid_alive(pid))  # stopped and reaped before the error
        gate.write_text('go')
        self.assertFalse(done.exists())  # an unstored child never works on

    @unittest.skipIf(os.name == 'nt', 'the gate needs a POSIX shell')
    def test_a_kill_before_the_note_of_the_pid_leaves_no_child_at_work(self):
        done, pid_file = self.dir / 'child-done.txt', self.dir / 'pid'
        child = [sys.executable, '-c', f'open({str(done)!r}, "w").write("ok")']
        res = run_python(f'''
            import os, signal
            from autopilot_driver import common

            def note(label, pid):
                with open({str(pid_file)!r}, 'w') as fh:
                    fh.write(str(pid))
                os.kill(os.getpid(), signal.SIGKILL)

            common.CHILD_WATCH.append(note)
            common.run_quiet({child!r}, label='slow')
            ''')
        self.assertEqual(res.returncode, -9)
        pid = int(pid_file.read_text())
        for _ in range(100):
            if not common.pid_alive(pid):
                break
            time.sleep(0.1)
        self.assertFalse(common.pid_alive(pid))
        self.assertFalse(done.exists())  # its command never started

    @unittest.skipIf(os.name == 'nt', 'the gate needs a POSIX shell')
    def test_a_command_found_by_a_relative_path_entry_of_the_child_is_gated_too(self):
        folder = self.dir / 'child-folder'
        (folder / 'bin').mkdir(parents=True)
        tool = folder / 'bin' / 'tool-in-child-folder'
        tool.write_text('#!/bin/sh\nexit 0\n')
        tool.chmod(0o755)
        kwargs = {'args': ['tool-in-child-folder'], 'cwd': folder, 'env': {'PATH': 'bin'}}
        self.assertEqual(os.getcwd() == str(folder), False)
        self.assertIsNotNone(procinfo.gated(kwargs))  # a bare which() looks in the cwd of the parent
        self.assertIsNone(procinfo.gated(dict(kwargs, args=['no-such-tool'])))

    def test_a_labelled_child_keeps_its_arguments_and_its_start_token(self):
        tokens = []
        note = lambda label, pid: tokens.append(common.process_token(pid))  # noqa: E731
        common.CHILD_WATCH.append(note)
        self.addCleanup(common.CHILD_WATCH.remove, note)
        text = 'two words; $HOME "quoted" \'single\'\nline'
        code, out = common.run_quiet(
            [sys.executable, '-c', 'import os, sys; sys.path.insert(0, sys.argv[1])\n'
             'from autopilot_driver import common\n'
             'print(repr((sys.argv[2], sys.stdin.read(), common.process_token(os.getpid()))))',
             str(SCRIPTS), text], label='slow')
        self.assertEqual((code, out), (0, repr((text, '', tokens[0]))))
        self.assertIsNone(common.run_quiet(['no-such-command-here'], label='slow')[0])

    def test_a_labelled_child_that_times_out_is_stopped(self):
        code, out = common.run_quiet([sys.executable, '-c', 'import time; time.sleep(30)'],
                                     timeout=0.5, label='slow')
        self.assertIsNone(code)
        self.assertIn('timed out', out)


class AtomicWrite(TempDir):
    def write_killed(self, point, path, data):
        return run_python(f'''
            from autopilot_driver import common
            common.write_json({str(path)!r}, {data!r})
            ''', env={'AUTOPILOT_CRASH_AT': point})

    def assert_sound(self, folder):
        for path in Path(folder).rglob('*'):
            if path.is_file() and not path.name.startswith('.'):
                self.assertTrue(path.read_bytes(), f'{path} is empty')
                json.loads(path.read_text(encoding='utf-8'))

    def test_a_kill_before_the_rename_keeps_the_old_content(self):
        path = self.dir / 'state' / 'state.json'
        common.write_json(path, {'v': 'old'})
        res = self.write_killed('state-write.tmp', path, {'v': 'new'})
        self.assertEqual(res.returncode, KILLED, res.stderr)
        self.assertEqual(common.read_json(path), {'v': 'old'})
        self.assert_sound(path.parent)

    def test_a_kill_after_the_rename_holds_the_new_content(self):
        path = self.dir / 'state' / 'state.json'
        common.write_json(path, {'v': 'old'})
        res = self.write_killed('state-write.renamed', path, {'v': 'new'})
        self.assertEqual(res.returncode, KILLED, res.stderr)
        self.assertEqual(common.read_json(path), {'v': 'new'})
        self.assertEqual([p.name for p in path.parent.iterdir()], ['state.json'])

    def test_a_first_write_killed_before_the_rename_leaves_no_state_file(self):
        path = self.dir / 'state' / 'new.json'
        res = self.write_killed('state-write.tmp', path, {'v': 1})
        self.assertEqual(res.returncode, KILLED, res.stderr)
        self.assertFalse(path.exists())
        self.assert_sound(path.parent)

    def test_text_and_bytes_are_written_as_is(self):
        common.write_text_atomic(self.dir / 'a' / 'b.txt', 'line\r\nnext\n')
        self.assertEqual((self.dir / 'a' / 'b.txt').read_bytes(), b'line\r\nnext\n')
        common.atomic_write(self.dir / 'c.bin', b'\x00\x01')
        self.assertEqual((self.dir / 'c.bin').read_bytes(), b'\x00\x01')
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ['a', 'c.bin'])

    def test_a_failed_write_removes_its_temp_file(self):
        path = self.dir / 'x.json'
        with mock.patch.object(common.os, 'replace', side_effect=OSError('disk')):
            with self.assertRaises(OSError):
                common.write_json(path, {'v': 1})
        self.assertEqual(list(self.dir.iterdir()), [])

    def test_the_file_and_its_folder_are_synced(self):
        synced = []
        with mock.patch.object(common, 'fsync_dir', side_effect=synced.append):
            common.write_json(self.dir / 'x.json', {'v': 1})
        self.assertEqual(synced, [self.dir])


class Folders(TempDir):
    def test_make_dirs_syncs_the_parent_of_each_new_level(self):
        synced = []
        with mock.patch.object(common, 'fsync_dir', side_effect=synced.append):
            path = common.make_dirs(self.dir / 'a' / 'b' / 'c')
        self.assertTrue(path.is_dir())
        self.assertEqual(synced, [self.dir, self.dir / 'a', self.dir / 'a' / 'b'])
        synced.clear()
        with mock.patch.object(common, 'fsync_dir', side_effect=synced.append):
            common.make_dirs(self.dir / 'a' / 'b' / 'c')
        self.assertEqual(synced, [])  # nothing new, nothing to sync

    def test_make_dirs_refuses_a_file_in_the_way(self):
        (self.dir / 'f').write_text('x')
        with self.assertRaises(OSError):
            common.make_dirs(self.dir / 'f' / 'g')

    def test_a_new_flow_folder_is_made_durably(self):
        synced = []
        with mock.patch.object(common, 'fsync_dir', side_effect=synced.append):
            common.flow_dir('flow-1', create=True)
        self.assertIn(self.dir / 'state' / 'flows', synced)

    def test_the_folder_fsync_is_skipped_on_windows(self):
        with mock.patch.object(common, 'WINDOWS', True), \
                mock.patch.object(common.os, 'open', side_effect=AssertionError('opened')) as op:
            common.fsync_dir(self.dir)
        op.assert_not_called()

    def test_the_folder_fsync_runs_elsewhere_and_skips_a_folder_it_cannot_open(self):
        if common.WINDOWS:
            self.skipTest('Windows has no folder fsync')
        with mock.patch.object(common.os, 'fsync', wraps=os.fsync) as sync:
            common.fsync_dir(self.dir)
            self.assertEqual(sync.call_count, 1)
            common.fsync_dir(self.dir / 'missing')  # no error
            self.assertEqual(sync.call_count, 1)


class JsonLines(TempDir):
    def setUp(self):
        super().setUp()
        self.log = self.dir / 'decisions.jsonl'

    def test_read_jsonl_skips_a_torn_last_line(self):
        self.log.write_bytes(b'{"a": 1}\n{"a": 2}\n{"a": 3, "te')
        self.assertEqual(common.read_jsonl(self.log), [{'a': 1}, {'a': 2}])

    def test_read_jsonl_skips_a_line_cut_inside_a_utf8_character(self):
        record = json.dumps({'text': 'привет'}, ensure_ascii=False).encode('utf-8')
        cut = record.index('р'.encode('utf-8')) + 1  # inside the two bytes of a letter
        self.log.write_bytes(b'{"a": 1}\n' + record[:cut])
        self.assertEqual(common.read_jsonl(self.log), [{'a': 1}])
        self.log.write_bytes(b'{"a": 1}\n' + record + b'\n')
        self.assertEqual(common.read_jsonl(self.log), [{'a': 1}, {'text': 'привет'}])

    def test_read_jsonl_skips_bad_lines_and_reads_a_missing_log_as_empty(self):
        self.log.write_bytes(b'not json\n[1, 2]\n\n{"a": 1}\n\xff\xfe\n')
        self.assertEqual(common.read_jsonl(self.log), [{'a': 1}])
        self.assertEqual(common.read_jsonl(self.dir / 'missing.jsonl'), [])

    def test_read_jsonl_tail_reads_only_the_end(self):
        self.log.write_text(''.join(json.dumps({'n': i}) + '\n' for i in range(1000)))
        tail = common.read_jsonl(self.log, tail=200)
        self.assertTrue(tail)
        self.assertLess(len(tail), 30)
        self.assertEqual(tail[-1], {'n': 999})
        self.assertEqual([e['n'] for e in tail], list(range(tail[0]['n'], 1000)))

    def test_append_after_a_torn_line_cuts_the_fragment(self):
        self.log.write_bytes(b'{"a": 1}\n{"a": 2, "cut')
        common.append_jsonl(self.log, {'a': 3})
        self.assertEqual(self.log.read_bytes(), b'{"a": 1}\n{"a": 3}\n')

    def test_append_after_a_torn_only_line_starts_the_log_again(self):
        self.log.write_bytes(b'{"a": 1, "c')
        common.append_jsonl(self.log, {'a': 2})
        self.assertEqual(self.log.read_bytes(), b'{"a": 2}\n')

    def test_append_keeps_a_complete_record_that_lost_its_newline(self):
        self.log.write_bytes(b'{"a": 1}\n{"a": 2}')
        common.append_jsonl(self.log, {'a': 3})
        self.assertEqual(common.read_jsonl(self.log), [{'a': 1}, {'a': 2}, {'a': 3}])

    def test_append_after_a_long_torn_line_finds_the_last_newline(self):
        self.log.write_bytes(b'{"a": 1}\n{"pad": "' + b'x' * 200000)
        common.append_jsonl(self.log, {'a': 2})
        self.assertEqual(self.log.read_bytes(), b'{"a": 1}\n{"a": 2}\n')

    def test_append_makes_the_folder_and_leaves_no_lock(self):
        log = self.dir / 'new' / 'events.jsonl'
        common.append_jsonl(log, {'k': 'é'})
        self.assertEqual(log.read_text(encoding='utf-8'), '{"k": "é"}\n')
        self.assertEqual(sorted(p.name for p in log.parent.iterdir()), ['events.jsonl'])

    def test_two_writers_at_the_same_time_keep_every_record(self):
        code = f'''
            import sys
            from autopilot_driver import common
            for i in range(60):
                common.append_jsonl({str(self.log)!r}, {{'w': sys.argv[1], 'i': i, 'pad': 'x' * 300}})
            '''
        prelude = f'import sys; sys.path.insert(0, {str(SCRIPTS)!r})\n'
        procs = [subprocess.Popen([sys.executable, '-c', prelude + textwrap.dedent(code), w])
                 for w in ('a', 'b')]
        for proc in procs:
            self.assertEqual(proc.wait(timeout=120), 0)
        records = common.read_jsonl(self.log)
        self.assertEqual(len(self.log.read_bytes().splitlines()), 120)
        for w in ('a', 'b'):
            self.assertEqual([r['i'] for r in records if r['w'] == w], list(range(60)))

    def test_log_decision_writes_through_append_jsonl(self):
        self.log.write_bytes(b'{"kind": "note"}\n{"kind": "ans')
        common.log_decision(self.dir, kind='decision', by='autopilot', text='x')
        entries = common.read_jsonl(self.log)
        self.assertEqual([e['kind'] for e in entries], ['note', 'decision'])
        self.assertEqual(len(self.log.read_bytes().splitlines()), 2)

    def test_the_report_readers_skip_a_torn_line(self):
        self.log.write_bytes(b'{"t": "2026-12-06 10:00:00", "kind": "note"}\n{"t": "20')
        self.assertEqual([e['kind'] for e in report.read_decisions(self.log, 's1')], ['note'])
        sdir = self.dir / 's1'
        sdir.mkdir()
        (sdir / 'events.jsonl').write_bytes(
            b'{"seq": 1, "t": "10:00:00", "kind": "section", "section": "task iteration 1"}\n'
            b'{"seq": 2, "t": "10:00:05", "kind": "task-start", "title": "Task 1"}\n'
            b'{"seq": 3, "t": "10:0')
        steps = report.session_steps(sdir, {'created': time.time()})
        self.assertEqual([(s[1], s[3]) for s in steps], [('task iteration 1', 'Task 1')])


class FileLockRelease(TempDir):
    """On Windows a waiter that reads the lock file blocks its removal by the owner."""

    def setUp(self):
        super().setUp()
        self.lock = self.dir / 'x.lock'

    def release(self, failures, windows):
        real, calls = Path.unlink, []

        def unlink(path, *args, **kwargs):
            calls.append(path)
            if len(calls) <= failures:
                raise PermissionError(13, 'used by another process')
            return real(path, *args, **kwargs)

        with mock.patch.object(common, 'WINDOWS', windows), mock.patch.object(common, 'fsync_dir'), \
                mock.patch.object(Path, 'unlink', unlink):
            with common.file_lock(self.lock, wait=1):
                pass
        return len(calls)

    def test_a_removal_that_fails_for_a_moment_is_tried_again(self):
        self.assertEqual(self.release(failures=3, windows=True), 4)
        self.assertFalse(self.lock.exists())
        with common.file_lock(self.lock, wait=0.2):  # the next owner gets it at once
            pass

    def test_the_tries_end(self):
        with mock.patch.object(common, 'RELEASE_TRIES', 3):
            self.assertEqual(self.release(failures=99, windows=True), 3)

    def test_one_try_elsewhere(self):
        self.assertEqual(self.release(failures=99, windows=False), 1)

    @unittest.skipUnless(os.name == 'nt', 'only Windows blocks the removal of an open file')
    def test_an_open_reader_delays_the_removal(self):
        with common.file_lock(self.lock, wait=1):
            reader = open(self.lock, encoding='utf-8')
            self.addCleanup(reader.close)
            threading.Timer(0.3, reader.close).start()
        self.assertFalse(self.lock.exists())


class FileLockTakeOver(TempDir):
    def setUp(self):
        super().setUp()
        self.lock = self.dir / 'x.lock'

    def old_lock(self, text, age=3600):
        self.lock.write_text(text, encoding='utf-8')
        old = time.time() - age
        os.utime(self.lock, (old, old))

    def test_an_empty_lock_file_is_taken_over_after_the_stale_time(self):
        self.old_lock('')
        with common.file_lock(self.lock, wait=5, stale=60):
            self.assertEqual(json.loads(self.lock.read_text())['pid'], os.getpid())
        self.assertFalse(self.lock.exists())

    def test_a_torn_lock_file_is_taken_over_after_the_stale_time(self):
        self.old_lock('{"pid": 12')
        with common.file_lock(self.lock, wait=5, stale=60):
            pass
        self.lock.write_text('{"pid": 12')  # young: kept until the stale time
        with self.assertRaises(common.LockTimeout):
            with common.file_lock(self.lock, wait=0.2, stale=60):
                pass

    def test_a_lock_file_that_its_owner_did_not_write_yet_is_kept(self):
        self.lock.write_text('')  # also with no stale time: the owner writes it right now
        with self.assertRaises(common.LockTimeout):
            with common.file_lock(self.lock, wait=0.2, stale=0):
                pass
        self.old_lock('', age=2)
        with common.file_lock(self.lock, wait=0.2, stale=0):
            pass

    def test_the_lock_file_stores_the_process_start_token(self):
        with common.file_lock(self.lock):
            owner = json.loads(self.lock.read_text())
        self.assertEqual(owner['proc'], common.process_token(os.getpid()))
        if not common.WINDOWS:
            self.assertTrue(owner['proc'])

    def test_the_linux_token_is_the_boot_and_the_start_tick(self):
        random = self.dir / 'sys/kernel/random'
        random.mkdir(parents=True)
        (random / 'boot_id').write_text('boot-1\n')
        (self.dir / '42').mkdir()
        fields = ['S'] + [str(n) for n in range(4, 22)] + ['8765', '23']  # fields 3 to 23
        (self.dir / '42/stat').write_text('42 (a) b) c) ' + ' '.join(fields) + '\n')
        self.assertEqual(procinfo.linux_start_token(42, str(self.dir)), 'boot-1:8765')
        self.assertIsNone(procinfo.linux_start_token(43, str(self.dir)))  # no such process
        (self.dir / '42/stat').write_text('42 (cut) S 1')
        self.assertIsNone(procinfo.linux_start_token(42, str(self.dir)))

    def test_linux_never_takes_the_token_from_the_clock_time_of_ps(self):
        with mock.patch.object(procinfo.sys, 'platform', 'linux'), \
                mock.patch.object(procinfo.os, 'name', 'posix'), \
                mock.patch.object(procinfo, 'linux_start_token', return_value=None), \
                mock.patch.object(procinfo.subprocess, 'run') as ps:
            self.assertIsNone(procinfo.process_token(42))
        ps.assert_not_called()

    def test_a_live_pid_with_another_start_token_is_taken_over(self):
        if not common.process_token(os.getpid()):
            self.skipTest('no process start token on this system')
        self.old_lock(json.dumps({'pid': os.getpid(), 'proc': 'Mon Jan  1 00:00:00 2001',
                                  'started': time.time() - 3600}))
        with common.file_lock(self.lock, wait=5, stale=1):
            self.assertEqual(json.loads(self.lock.read_text())['proc'],
                             common.process_token(os.getpid()))

    def test_a_live_pid_with_its_own_start_token_is_never_taken_over(self):
        self.old_lock(json.dumps({'pid': os.getpid(), 'proc': common.own_token(),
                                  'started': time.time() - 3600}))
        with self.assertRaises(common.LockTimeout):
            with common.file_lock(self.lock, wait=0.3, stale=0.1):
                self.fail('took the lock of a live owner')

    def test_a_waiter_reads_the_token_of_a_live_owner_rarely(self):
        self.old_lock(json.dumps({'pid': os.getpid(), 'proc': 'Mon Jan  1 00:00:00 2001',
                                  'started': time.time() - 3600}))
        with mock.patch.object(common, 'process_token',
                               return_value='Mon Jan  1 00:00:00 2001') as token:
            with self.assertRaises(common.LockTimeout):
                with common.file_lock(self.lock, wait=0.5, stale=0.1):
                    self.fail('took the lock of a live owner')
        self.assertEqual(token.call_count, 1)

    def test_without_a_readable_token_only_the_pid_counts(self):
        self.old_lock(json.dumps({'pid': os.getpid(), 'proc': 'Mon Jan  1 00:00:00 2001',
                                  'started': time.time() - 3600}))
        with mock.patch.object(common, 'process_token', return_value=None):
            with self.assertRaises(common.LockTimeout):
                with common.file_lock(self.lock, wait=0.3, stale=0.1):
                    self.fail('took the lock of a live pid')

    def test_the_test_only_stale_time_comes_from_the_environment(self):
        self.lock.write_text(json.dumps({'pid': 999999999, 'started': time.time() - 2}))
        with self.assertRaises(common.LockTimeout):
            with common.file_lock(self.lock, wait=0.2, stale=60):
                pass
        with mock.patch.dict(os.environ, {'AUTOPILOT_LOCK_STALE': '1'}):
            with common.file_lock(self.lock, wait=5, stale=60):
                pass

    def test_a_lock_of_a_killed_holder_is_reacquired(self):
        res = run_python(f'''
            from autopilot_driver import common
            with common.file_lock({str(self.lock)!r}):
                common.crash_point('lock.held')
            ''', env={'AUTOPILOT_CRASH_AT': 'lock.held'})
        self.assertEqual(res.returncode, KILLED, res.stderr)
        self.assertTrue(self.lock.exists())  # no finally: the lock stays behind
        with mock.patch.dict(os.environ, {'AUTOPILOT_LOCK_STALE': '0.5'}):
            with common.file_lock(self.lock, wait=10):
                pass


class SupervisorEvents(TempDir):
    def setUp(self):
        super().setUp()
        self.sdir = self.dir / 'state' / 'sessions' / 's1'
        common.make_dirs(self.sdir / 'inbox')
        common.write_json(self.sdir / 'session.json', {'repo': str(self.dir), 'kind': 'run',
                                                       'argv': [], 'target': 'plan.md'})
        common.write_json(self.sdir / 'state.json', {'status': 'starting', 'seq': 0,
                                                     'events': []})

    def core(self):
        core = SupervisorCore(self.sdir)
        self.addCleanup(core.log.close)
        return core

    def event_in_child(self, kind, crash=None):
        return run_python(f'''
            from autopilot_driver.supervisor.core import SupervisorCore
            core = SupervisorCore({str(self.sdir)!r})
            core.event({kind!r})
            ''', env={'AUTOPILOT_CRASH_AT': crash} if crash else None)

    def test_the_event_is_logged_before_the_state_is_saved(self):
        core = self.core()
        order = []
        with mock.patch('autopilot_driver.supervisor.core.append_jsonl',
                        side_effect=lambda *a: order.append('log')), \
                mock.patch.object(core, 'save', side_effect=lambda: order.append('save')):
            core.event('note')
        self.assertEqual(order, ['log', 'save'])

    def test_a_kill_between_the_log_and_the_save_replays_the_event_at_the_next_start(self):
        self.assertEqual(self.event_in_child('phase-start').returncode, 0)
        res = self.event_in_child('task-done', crash='event.logged')
        self.assertEqual(res.returncode, KILLED, res.stderr)
        st = common.read_json(self.sdir / 'state.json')
        self.assertEqual((st['seq'], st['last_seq'], [e['kind'] for e in st['events']]),
                         (1, 1, ['phase-start']))
        # a watcher sees the event from the log before any restart
        self.assertEqual([e['kind'] for e in watch.events_since(self.sdir, st, 1)], ['task-done'])
        self.assertEqual(watch.report(self.sdir, st, 1)['seq'], 2)
        core = self.core()
        self.assertEqual(core.state['seq'], 2)
        self.assertEqual([e['kind'] for e in core.state['events']], ['phase-start', 'task-done'])
        core.event('done')
        st = common.read_json(self.sdir / 'state.json')
        self.assertEqual([(e['seq'], e['kind']) for e in st['events']],
                         [(1, 'phase-start'), (2, 'task-done'), (3, 'done')])
        self.assertEqual([e['seq'] for e in common.read_jsonl(self.sdir / 'events.jsonl')],
                         [1, 2, 3])

    def test_a_restart_replays_an_event_longer_than_the_log_tail(self):
        core = self.core()
        core.event('phase-start')
        common.append_jsonl(self.sdir / 'events.jsonl',
                            {'seq': 2, 'kind': 'waiting', 'line': 'x' * 100000})
        self.assertEqual(self.core().state['seq'], 2)

    def test_a_new_session_starts_at_seq_zero_and_counts_on_after_a_restart(self):
        core = self.core()
        core.event('phase-start')
        core.event('task-done')
        self.assertEqual(common.read_json(self.sdir / 'state.json')['last_seq'], 2)
        again = self.core()
        again.event('restart')
        st = common.read_json(self.sdir / 'state.json')
        self.assertEqual([e['seq'] for e in st['events']], [1, 2, 3])

    def test_the_buffer_keeps_the_last_40_events(self):
        core = self.core()
        for _ in range(45):
            core.event('task-done')
        st = common.read_json(self.sdir / 'state.json')
        self.assertEqual([e['seq'] for e in st['events']], list(range(6, 46)))
        self.assertEqual(len(common.read_jsonl(self.sdir / 'events.jsonl')), 45)

    def test_events_since_keeps_the_current_run_of_an_older_supervisor(self):
        lines = [{'seq': n, 'kind': 'old'} for n in range(1, 31)] + \
                [{'seq': n, 'kind': 'new'} for n in range(1, 4)]
        (self.sdir / 'events.jsonl').write_text(''.join(json.dumps(e) + '\n' for e in lines))
        st = {'events': [{'seq': n, 'kind': 'new'} for n in range(2, 4)]}
        self.assertEqual([(e['seq'], e['kind']) for e in watch.events_since(self.sdir, st, 0)],
                         [(1, 'new'), (2, 'new'), (3, 'new')])
        self.assertEqual(watch.events_since(self.sdir, st, 20), [])


class InboxMessages(TempDir):
    def setUp(self):
        super().setUp()
        self.sdir = self.dir / 'state' / 'sessions' / 's1'
        common.make_dirs(self.sdir / 'inbox')

    def test_post_answer_writes_one_complete_message_and_no_temp_file(self):
        answers.post_answer(self.sdir, {'id': 7}, '1\n', 'Accept', 'user')
        files = list((self.sdir / 'inbox').iterdir())
        self.assertEqual(len(files), 1)
        self.assertRegex(files[0].name, r'^\d+\.json$')
        self.assertEqual(common.read_json(files[0])['prompt_id'], 7)
        self.assertEqual(common.read_json(self.sdir / 'answered.json'), {'prompt_id': 7})

    def test_a_kill_before_the_rename_leaves_no_inbox_message(self):
        res = run_python(f'''
            from autopilot_driver import answers
            answers.post_answer({str(self.sdir)!r}, {{'id': 7}}, '1\\n', 'Accept', 'user')
            ''', env={'AUTOPILOT_CRASH_AT': 'state-write.tmp'})
        self.assertEqual(res.returncode, KILLED, res.stderr)
        self.assertEqual(list((self.sdir / 'inbox').glob('*.json')), [])


# the raw writes that stay: not state files, or files that Git tracks in a worktree
ALLOWED_RAW_WRITES = {
    ('backlog.py', 'add_item'): 'a backlog item file in a worktree (Git tracks it)',
    ('backlog.py', 'land_items'): 'backlog item files in a worktree (Git tracks them)',
    ('control.py', 'cmd_shim'): "the runner's own editor file, not a state file",
    ('docsconfig.py', 'set_docs'): 'a config file of the repository',
    ('ini.py', 'config_set'): 'a config file',
    ('ini.py', 'config_unset'): 'a config file',
    ('jobs.py', 'spawn'): 'supervisor.log: the output stream of the child',
    ('layout.py', 'create_layout'): 'the docs folders of the repository',
    ('place.py', 'copy_into_worktree'): 'the moved files in a new worktree (Git tracks them)',
    ('proberesume.py', 'copy_router_config'): 'a temporary folder of the probe',
    ('qnudge.py', 'launch'): 'the output stream of the nudge process',
    ('sessioncarry.py', 'copy_file'): 'a conversation file in a CLI profile folder',
    ('steps.py', 'copy_configs'): 'config files in the integration worktree',
    ('steps.py', 'write_text'): 'the helper for files that Git tracks in a worktree',
    ('designstart.py', 'write_files'): 'the design file in the integration worktree',
    ('supervisor/core.py', '__init__'): 'output.log: the output stream of the runner',
    ('supervisor/survive.py', 'reopen_log'): 'output.log again after a loss of the state folder',
    ('templates.py', 'read_router_template'): 'a temporary folder',
    ('templates.py', 'write_config_init'): 'config files and their backups',
    ('templates.py', 'write_wrapper'): 'the routing wrapper scripts',
}
WRITE_CALLS = {'write_text', 'write_bytes', 'mkdir', 'makedirs', 'copyfile', 'copy', 'copy2',
               'copytree'}


def raw_writes(path):
    """(module, function, call, line) of every raw file write or folder creation in path."""
    module = path.relative_to(PACKAGE).as_posix()
    out = []

    def visit(node, func):
        for child in ast.iter_child_nodes(node):
            name = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) \
                else func
            if isinstance(child, ast.Call):
                fn = child.func
                call = fn.id if isinstance(fn, ast.Name) else getattr(fn, 'attr', None)
                if call == 'open':
                    args = child.args[1:] if isinstance(fn, ast.Name) else child.args[:1]
                    mode = next((k.value for k in child.keywords if k.arg == 'mode'),
                                args[0] if args else None)
                    if isinstance(mode, ast.Constant) and set(str(mode.value)) & set('wax+'):
                        out.append((module, name, f'open {mode.value}', child.lineno))
                elif call in WRITE_CALLS:
                    out.append((module, name, call, child.lineno))
            visit(child, name)

    visit(ast.parse(path.read_text(encoding='utf-8')), '<module>')
    return out


class NoRawStateWrites(unittest.TestCase):
    def test_every_state_write_goes_through_common(self):
        found = [hit for path in sorted(PACKAGE.rglob('*.py')) if path.name != 'common.py'
                 for hit in raw_writes(path)]
        self.assertTrue(found)  # the scan sees the allowed writes
        for module, func, call, line in found:
            with self.subTest(module=module, function=func, line=line):
                self.assertIn((module, func), ALLOWED_RAW_WRITES,
                              f'{module}:{line} {func} writes with {call}: use common.atomic_write, '
                              'write_json, write_text_atomic, append_jsonl or make_dirs')

    def test_the_allow_list_has_no_old_entries(self):
        found = {(m, f) for path in sorted(PACKAGE.rglob('*.py')) if path.name != 'common.py'
                 for m, f, _, _ in raw_writes(path)}
        self.assertEqual(set(ALLOWED_RAW_WRITES) - found, set())


if __name__ == '__main__':
    unittest.main()
