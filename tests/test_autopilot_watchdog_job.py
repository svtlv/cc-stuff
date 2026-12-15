"""The start of the watchdog and its user job (watchdogjob.py).

No test here calls a job manager, starts or ends a watchdog, or touches the real home folder. The
fence is open (a patched auto_start_allowed) only with a fake job manager, a fake Popen, a fake
os.kill, a temporary home folder and a temporary state root.
"""
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import types
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)
from autopilot_driver import cli, common, jobs, watchdog, watchdogjob  # noqa: E402
import test_autopilot_guard as guards  # noqa: E402  (a module import: its tests do not run twice)

SYSTEMS = ('darwin', 'linux', 'windows', 'other')
# the calls of the job manager that start the watchdog, and the calls that end it
STARTS = ('bootstrap', 'start', '/Run')
ENDS = ('bootout', 'stop')
SECRETS = {'ANTHROPIC_API_KEY': 'secret-1', 'CLAUDE_CODE_OAUTH_TOKEN': 'secret-2',
           'ORCA_AGENT_SESSION_SPAWN_TOKEN': 'secret-3', 'GH_TOKEN': 'secret-4'}


class JobCase(unittest.TestCase):
    """An open fence. The fake job manager, Popen and os.kill start and end a watchdog that is
    only its lock file: self.starts (what starts it) and self.ends (what ends it)."""

    def setUp(self):
        self.dir = guards.temp_folder(self)
        self.home, self.root = self.dir / 'home', self.dir / 'state'
        self.home.mkdir()
        tools = self.dir / 'python with space'
        tools.mkdir()
        for name in ('python.exe', 'pythonw.exe', 'old.exe', 'old.py'):
            (tools / name).touch()
        self.python, self.pythonw = str(tools / 'python.exe'), str(tools / 'pythonw.exe')
        self.old = {'python': str(tools / 'old.exe'), 'driver': str(tools / 'old.py')}
        self.calls, self.processes, self.killed = [], [], []
        self.results = {}  # {word of a job manager call: (exit code, output)}
        self.starts, self.ends = {*STARTS, 'run'}, {*ENDS, 'kill'}
        self.forbidden_flags = 0
        self.patch(mock.patch.dict(os.environ, {
            'HOME': str(self.home), 'USERPROFILE': str(self.home),
            'XDG_CONFIG_HOME': str(self.home / 'xdg'), 'AUTOPILOT_STATE_DIR': str(self.root),
            'USERDOMAIN': 'DOM', 'USERNAME': 'me & you'}))
        os.environ.pop('AUTOPILOT_LOCK_STALE', None)  # patch.dict puts it back
        self.gate = self.patch(mock.patch.object(watchdogjob, 'auto_start_allowed',
                                                 return_value=True))
        self.version = self.patch(mock.patch.object(watchdogjob, 'plugin_version',
                                                    return_value='2.1.0'))
        self.patch(mock.patch.object(common, 'run_quiet', self.manager))
        self.patch(mock.patch.object(jobs, 'user_domain', return_value='gui/501'))
        self.patch(mock.patch.object(jobs, 'subprocess', types.SimpleNamespace(
            Popen=self.popen, DEVNULL=subprocess.DEVNULL, STDOUT=subprocess.STDOUT)))
        self.patch(mock.patch.object(watchdogjob, 'console_python', return_value=self.python))
        self.real_kill = os.kill
        self.patch(mock.patch.object(os, 'kill', self.kill))
        for name in ('START_WAIT_S', 'END_WAIT_S', 'INSTALL_WAIT_S', 'POLL_S'):
            self.patch(mock.patch.object(watchdogjob, name, 0))
        self.kind = self.patch(mock.patch.object(jobs, 'system', return_value='darwin'))

    def patch(self, patcher):
        self.addCleanup(patcher.stop)
        return patcher.start()

    # --- the fakes

    def manager(self, argv, **kwargs):
        self.assertIn(argv[0], watchdogjob.MANAGERS.values(), argv)
        self.calls.append(argv)
        word = argv[2] if argv[1] == '--user' else argv[1]
        code, out = self.results.get(word, (113, '') if word == 'print' else (0, ''))
        if code == 0:
            self.happens(word)
        return code, out

    def popen(self, argv, **kwargs):
        if kwargs.get('creationflags', 0) & self.forbidden_flags:
            raise OSError('access denied')
        self.processes.append((argv, kwargs))
        self.happens(argv[3])
        return types.SimpleNamespace(pid=4242)

    def kill(self, pid, sig):
        if sig == 0:  # common.pid_alive asks
            return self.real_kill(pid, sig)
        self.killed.append((pid, sig))
        self.happens('kill')

    def happens(self, word):
        if word in self.starts:
            self.running()
        elif word in self.ends:
            watchdogjob.run_lock(self.root).unlink(missing_ok=True)

    def running(self, token=None):
        """A watchdog runs: its lock names this process."""
        guards.lock_by(watchdogjob.run_lock(self.root), os.getpid(), token or common.own_token())

    # --- what the tests read

    def on(self, system):
        self.kind.return_value = system

    def words(self):
        """The job manager calls, each without the name of the job and of its file."""
        found = []
        for argv in self.calls:
            found.append(' '.join(a for a in argv[1:] if a != '--user' and 'autopilot-watchdog-'
                                  not in a and a not in ('/TN', '/XML', '/F', 'gui/501')))
        return found

    def ensure(self, system=None):
        if system:
            self.on(system)
        self.calls.clear()
        self.processes.clear()
        return watchdogjob.ensure(self.root)

    def record(self, **fields):
        """job.json of an earlier start."""
        common.write_json(watchdogjob.home(self.root) / 'job.json',
                          {**self.old, 'version': '2.1.0', 'method': 'launchd', **fields})

    def job(self):
        return watchdogjob.read_job(self.root)

    def job_file(self):
        return watchdogjob.job_file(self.root)

    def ap(self, *args):
        """(the JSON output, the exit code) of a command in this process."""
        out = io.StringIO()
        code = 0
        with contextlib.redirect_stdout(out):
            try:
                cli.main(['watchdog', *args])
            except SystemExit as exc:
                code = exc.code
        return json.loads(out.getvalue()), code

    def files(self):
        return sorted(p.relative_to(self.dir).as_posix() for p in self.dir.rglob('*')
                      if p.is_file() and 'python with space' not in p.parts)


class StateFolderGone(JobCase):

    def test_the_job_goes_and_the_folder_stays_away(self):
        for system in ('darwin', 'linux', 'windows'):
            with self.subTest(system):
                self.happens('stop')
                self.ensure(system)
                shutil.rmtree(self.root)
                self.calls.clear()
                found, code = self.ap('run', '--root', str(self.root))
                self.assertEqual((found, code), ({'ended': watchdog.GONE}, 0))
                self.assertFalse(self.root.exists())
                self.assertFalse(self.job_file().exists())
                self.assertEqual(self.words()[:1], {'darwin': [], 'linux': ['disable'],
                                                    'windows': ['/Delete']}[system])


class WindowsJob(JobCase):

    def setUp(self):
        super().setUp()
        self.on('windows')

    def test_the_detached_start_and_ensure_leave_the_job_object_of_the_chat(self):
        os.remove(self.pythonw)
        self.ensure()
        self.happens('stop')
        watchdogjob.session_start(self.root / 'sessions' / 's1')
        flags = (jobs.CREATE_NEW_PROCESS_GROUP | jobs.DETACHED_PROCESS
                 | jobs.CREATE_BREAKAWAY_FROM_JOB)
        self.assertEqual([(argv[3], kwargs['creationflags']) for argv, kwargs in self.processes],
                         [('run', flags), ('ensure', flags)])


class TheEnd(JobCase):
    """AP watchdog run removes a Windows task at its idle end, and only then."""

    def end(self, ended, system='windows'):
        self.on(system)
        self.calls.clear()
        with mock.patch.object(watchdog, 'run', return_value=ended):
            self.assertEqual(self.ap('run'), ({'ended': ended}, 0))
        return self.words()

    def test_an_error_is_in_the_log(self):
        self.on('windows')
        with mock.patch.object(watchdog, 'run', return_value=watchdog.IDLE), \
                mock.patch.object(watchdogjob, 'remove_job', side_effect=ValueError('broken')), \
                self.assertRaises(ValueError):
            cli.main(['watchdog', 'run'])
        [line] = common.read_jsonl(watchdogjob.home(self.root) / 'watchdog.log')
        self.assertIn('ValueError: broken', line['error'])


class LoginEnvironment(JobCase):

    def saved(self):
        return common.read_json(watchdogjob.home(self.root) / 'env.json')

    def test_no_file_holds_a_secret(self):
        with mock.patch.dict(os.environ, {**SECRETS, 'CODEX_HOME': '/codex', 'LANG': 'C.UTF-8'}):
            for system in SYSTEMS:
                with self.subTest(system):
                    self.happens('stop')
                    self.ensure(system)
                    texts = [p.read_bytes() for p in self.dir.rglob('*') if p.is_file()]
                    self.assertGreater(len(texts), 3)
                    for text in texts:
                        self.assertNotIn(b'secret', text.replace(b'\0', b''))
                    argvs = json.dumps([*self.calls, *(argv for argv, _ in self.processes)])
                    self.assertNotIn('secret', argvs)
        found = self.saved()
        self.assertLessEqual(set(found), set(watchdogjob.ENV_NAMES))
        self.assertEqual({k: found[k] for k in ('HOME', 'LANG', 'CODEX_HOME', 'PATH')}, {
            'HOME': str(self.home), 'LANG': 'C.UTF-8', 'CODEX_HOME': '/codex',
            'PATH': os.environ['PATH']})
        self.assertEqual(found['AUTOPILOT_STATE_DIR'], str(self.root))


class RepairAndUpgrade(JobCase):
    """Which plugin the watchdog comes from, after an update."""

    def test_a_process_with_another_start_token_is_never_ended(self):
        path = watchdogjob.run_lock(self.root)
        self.ends = set()
        # this pid belongs to another process now: the watchdog is gone
        self.record(version='2.0.0')
        guards.lock_by(path, os.getpid(), 'another start')
        self.assertEqual(self.ensure('linux'), 'systemd')
        # nobody knows which process it is
        self.record(version='2.0.0')
        guards.lock_by(path, os.getpid(), None)
        with self.assertRaisesRegex(watchdogjob.WatchdogError, 'does not end'):
            self.ensure('linux')
        self.assertEqual(self.killed, [])


class Manifest(unittest.TestCase):
    """The version of the plugin, from its manifest."""

    def test_either_manifest_gives_it(self):
        folder = guards.temp_folder(self)
        script = folder / 'skills/autopilot/scripts/autopilot.py'
        with mock.patch.object(common, 'SCRIPT', script):
            self.assertIsNone(watchdogjob.plugin_version())
            for name, manifest, expected in (
                    ('.codex-plugin', {'version': '1.2.3'}, '1.2.3'),
                    ('.claude-plugin', {'version': '1.3.0'}, '1.3.0'),
                    ('.claude-plugin', {'name': 'autopilot'}, '1.2.3')):
                common.write_json(folder / name / 'plugin.json', manifest)
                self.assertEqual(watchdogjob.plugin_version(), expected)


class Commands(JobCase):
    """AP watchdog ensure, stop and status."""

    def test_an_ensure_that_fails_is_in_the_status_once(self):
        self.starts = set()
        for _ in range(2):
            found, code = self.ap('ensure')
            self.assertEqual(code, 1)
            self.assertIn('the watchdog does not start', found['error'])
        found, _ = self.ap('status')
        self.assertIn('the watchdog does not start', found['start_error']['error'])
        self.assertEqual(len(watchdogjob.start_errors(self.root)), 1)
        self.assertFalse(found['running'])

    def test_stop_removes_the_job_and_ends_the_watchdog(self):
        expected = {'darwin': ['bootout', 'print'],
                    'linux': ['stop', 'disable', 'daemon-reload'], 'windows': ['/Delete'],
                    'other': []}
        for system in SYSTEMS:
            with self.subTest(system):
                self.ensure(system)
                self.calls.clear()
                self.killed.clear()
                found, code = self.ap('stop')
                self.assertEqual((found['stopped'], found['pid'], code),
                                 (True, os.getpid(), 0))
                self.assertIn('the supervisors continue', found['note'])
                self.assertIn('the next session start, flow start or flow next can start the '
                              'watchdog again', found['note'])
                self.assertEqual(self.words(), expected[system])
                # a job manager ends its own process, except on Windows
                self.assertEqual(len(self.killed), int(system in ('windows', 'other')))
                path = self.job_file()
                self.assertFalse(path and path.exists())
                self.assertIsNone(self.job())
                self.assertTrue(watchdogjob.needs_ensure(self.root))

    def test_the_fence_stops_both(self):
        self.gate.return_value = False
        self.running()
        before = self.files()
        for name in ('ensure', 'stop'):
            found, code = self.ap(name)
            self.assertEqual(code, 1)
            self.assertIn('no watchdog job for the state root', found['error'])
        self.assertEqual((self.files(), self.calls, self.killed), (before, [], []))


if __name__ == '__main__':
    unittest.main()
