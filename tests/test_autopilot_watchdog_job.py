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
import plistlib
import shutil
import signal
import subprocess
import sys
import types
import unittest
from unittest import mock
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)
from autopilot_driver import (  # noqa: E402
    cli, common, hostenv, jobs, sessions, watchdog, watchdogjob)
import test_autopilot_guard as guards  # noqa: E402  (a module import: its tests do not run twice)

REAL_GATE = watchdogjob.auto_start_allowed
SYSTEMS = ('darwin', 'linux', 'windows', 'other')
METHODS = {'darwin': 'launchd', 'linux': 'systemd', 'windows': 'schtasks', 'other': 'detached'}
# the calls of the job manager that start the watchdog, and the calls that end it
STARTS = ('bootstrap', 'start', '/Run')
ENDS = ('bootout', 'stop')
TASK_NS = '{http://schemas.microsoft.com/windows/2004/02/mit/task}'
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

    def command(self, python=None, driver=None):
        return [python or self.python, driver or str(common.SCRIPT), 'watchdog', 'run', '--root',
                str(self.root)]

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


class Start(JobCase):
    """What is the same on each system."""

    def test_the_job_of_each_system_starts_the_watchdog(self):
        for system in SYSTEMS:
            with self.subTest(system):
                self.happens('stop')
                self.assertEqual(self.ensure(system), METHODS[system])
                self.assertEqual(self.job(), {
                    'python': self.python, 'driver': str(common.SCRIPT), 'version': '2.1.0',
                    'method': METHODS[system], 'refused': None})
                self.assertEqual([argv for argv, _ in self.processes],
                                 [self.command()] if system == 'other' else [])

    def test_a_watchdog_that_runs_stays(self):
        for system in SYSTEMS:
            with self.subTest(system):
                self.ensure(system)
                before = self.job()
                self.assertEqual(self.ensure(system), watchdogjob.RUNS)
                self.assertEqual((self.calls, self.processes, self.killed, self.job()),
                                 ([], [], [], before))

    def test_a_job_manager_that_refuses_the_job(self):
        for system, word in (('darwin', 'bootstrap'), ('linux', 'enable'), ('linux', 'start'),
                             ('linux', 'daemon-reload'), ('windows', '/Create'),
                             ('windows', '/Run')):
            with self.subTest(system=system, word=word):
                self.happens('stop')
                self.results = {word: (None, 'no tool')}
                self.assertEqual(self.ensure(system), 'detached')
                self.assertEqual([argv for argv, _ in self.processes], [self.command()])
                self.assertFalse(self.job_file().exists())
                self.assertEqual(self.job()['method'], 'detached')
                self.assertIn('failed: no tool', self.job()['refused'])

    def test_a_job_file_that_cannot_be_written(self):
        blocker = self.home / 'Library'
        blocker.touch()  # a file in the place of the folder
        self.assertEqual(self.ensure('darwin'), 'detached')
        self.assertEqual([argv for argv, _ in self.processes], [self.command()])
        self.assertTrue(self.job()['refused'])

    def test_a_job_with_no_watchdog_gets_one_more_start_with_no_job_manager(self):
        for system in METHODS:
            with self.subTest(system):
                self.happens('stop')
                self.starts = set()
                real, left = self.popen, [2 if system == 'other' else 1]

                def popen(argv, **kwargs):
                    left[0] -= 1
                    self.starts = set() if left[0] else {'run'}
                    return real(argv, **kwargs)
                with mock.patch.object(jobs.subprocess, 'Popen', popen):
                    self.assertEqual(self.ensure(system), 'detached')
                self.assertEqual([argv for argv, _ in self.processes],
                                 [self.command()] * (2 if system == 'other' else 1))
                self.assertEqual(self.job()['method'], 'detached')
                path = self.job_file()
                self.assertFalse(path and path.exists())

    def test_no_watchdog_at_all(self):
        self.starts = set()
        with self.assertRaisesRegex(watchdogjob.WatchdogError, 'output.log'):
            self.ensure()
        self.assertFalse((watchdogjob.home(self.root) / 'install.lock').exists())

    def test_it_waits_until_the_watchdog_holds_its_lock(self):
        self.starts, slept = set(), []

        def sleep(seconds):
            slept.append(seconds)
            if len(slept) == 3:
                self.running()
        with mock.patch.multiple(watchdogjob, START_WAIT_S=60, POLL_S=0.5), \
                guards.own_sleep(watchdogjob, sleep):
            self.assertEqual(self.ensure('linux'), 'systemd')
        self.assertEqual((slept, self.processes), ([0.5] * 3, []))

    def test_the_detached_start(self):
        with mock.patch.dict(os.environ, {'CLAUDECODE': '1'}):
            self.ensure('other')
        [(argv, kwargs)] = self.processes
        folder = watchdogjob.home(self.root)
        self.assertEqual((argv, kwargs['cwd']), (self.command(), str(folder)))
        self.assertEqual(kwargs['stdout'].name, str(folder / 'output.log'))
        self.assertEqual(kwargs['env']['AUTOPILOT_STATE_DIR'], str(self.root))
        self.assertNotIn('CLAUDECODE', kwargs['env'])
        for name, value in common.detach_kwargs().items():
            self.assertEqual(kwargs[name], value)

    def test_another_ensure_at_work(self):
        guards.lock_by(watchdogjob.home(self.root) / 'install.lock', os.getpid(),
                       common.own_token())
        with self.assertRaises(common.LockTimeout):
            self.ensure()
        self.assertEqual((self.calls, self.processes), ([], []))


class InstallLock(JobCase):

    def hold(self):
        guards.lock_by(watchdogjob.home(self.root) / 'install.lock', os.getpid(),
                       common.own_token())

    def test_a_stop_and_the_idle_end_wait_for_an_ensure(self):
        self.on('windows')
        self.running()
        self.hold()
        for name in ('stop', 'idle_end'):
            with self.subTest(name), self.assertRaises(common.LockTimeout):
                getattr(watchdogjob, name)(self.root)
        found, code = self.ap('stop')
        self.assertEqual(code, 1)
        self.assertIn('install.lock', found['error'])
        self.assertEqual((self.calls, self.killed), ([], []))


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


class MacJob(JobCase):

    def plist(self):
        return plistlib.loads(self.job_file().read_bytes())

    def test_the_launch_agent(self):
        self.ensure('darwin')
        self.assertEqual(self.job_file().parent, self.home / 'Library/LaunchAgents')
        found = self.plist()
        argv = found.pop('ProgramArguments')
        self.assertEqual(argv[:2], ['/bin/sh', '-c'])
        self.assertEqual(argv[3:], self.command())
        self.assertEqual(found, {'Label': watchdogjob.label(self.root), 'RunAtLoad': True,
                                 'KeepAlive': {'SuccessfulExit': False},
                                 'AbandonProcessGroup': True})
        self.assertEqual(self.calls[-1],
                         ['launchctl', 'bootstrap', 'gui/501', str(self.job_file())])

    def test_an_old_job_is_out_before_the_new_one_comes(self):
        left = iter([(0, 'state = running'), (0, 'state = running'), (113, 'not found')])
        real = self.manager

        def manager(argv, **kwargs):
            if argv[1] == 'print':
                self.results['print'] = next(left)
            return real(argv, **kwargs)
        with mock.patch.object(common, 'run_quiet', manager), \
                mock.patch.object(watchdogjob, 'END_WAIT_S', 60):
            self.ensure('darwin')
        self.assertEqual([argv[1] for argv in self.calls],
                         ['bootout', 'print', 'print', 'print', 'bootstrap'])
        target = f'gui/501/{watchdogjob.label(self.root)}'
        self.assertEqual({argv[2] for argv in self.calls[:4]}, {target})

    def test_a_job_file_that_is_the_same_is_not_written_again(self):
        self.ensure('darwin')
        self.happens('stop')  # the idle end
        with mock.patch.object(common, 'atomic_write', wraps=common.atomic_write) as write:
            self.assertEqual(self.ensure('darwin'), 'launchd')
            self.assertNotIn(self.job_file(), [call[0][0] for call in write.call_args_list])
            self.happens('stop')
            self.version.return_value = '2.2.0'
            with mock.patch.object(common, 'SCRIPT', Path(self.old['driver'])):
                self.ensure('darwin')  # an upgrade
            self.assertIn(self.job_file(), [call[0][0] for call in write.call_args_list])

    @unittest.skipUnless(os.path.exists('/bin/sh'), 'no /bin/sh')
    def test_the_command_ends_well_when_the_driver_or_the_python_is_gone(self):
        self.ensure('darwin')
        shell = self.plist()['ProgramArguments'][:3]
        driver = self.dir / 'a driver.py'
        driver.write_text('import sys\nprint(sys.argv[1:])\nsys.exit(3)\n', encoding='utf-8')
        for python, path, expected in (
                (sys.executable, driver, (3, "['watchdog', 'run', '--root', 'a b']\n")),
                (sys.executable, self.dir / 'gone.py', (0, '')),
                (str(self.dir / 'gone'), driver, (0, ''))):
            res = subprocess.run([*shell, python, str(path), 'watchdog', 'run', '--root', 'a b'],
                                 capture_output=True, text=True, timeout=60)
            self.assertEqual((res.returncode, res.stdout), expected, res.stderr)


class LinuxJob(JobCase):

    def test_the_unit(self):
        self.ensure('linux')
        self.assertEqual(self.job_file().parent, self.home / 'xdg/systemd/user')
        lines = self.job_file().read_text(encoding='utf-8').splitlines()
        for line in ('[Unit]', '[Service]', 'Restart=on-failure', 'KillMode=process',
                     '[Install]', 'WantedBy=default.target'):
            self.assertIn(line, lines)
        self.assertEqual(self.words(), ['stop', 'daemon-reload', 'enable', 'start'])
        self.assertTrue(all(argv[:2] == ['systemctl', '--user'] for argv in self.calls))
        self.assertEqual(self.calls[-1][3], watchdogjob.label(self.root) + '.service')

    def test_a_strange_path_stays_literal(self):
        text = watchdogjob.systemd_unit('/st ate', {
            'python': '/a "b"/python', 'driver': '/c$d/100%/e\\f.py'})
        self.assertIn('ExecStart="/a \\"b\\"/python" "/c$$d/100%%/e\\\\f.py" "watchdog" "run" '
                      '"--root" "/st ate"\n', text)
        self.assertIn('ConditionPathExists=/c$d/100%%/e\\f.py\n', text)


class WindowsJob(JobCase):

    def setUp(self):
        super().setUp()
        self.on('windows')

    def task(self):
        return ElementTree.fromstring(self.job_file().read_bytes())

    def value(self, name):
        return self.task().findtext(f'.//{TASK_NS}{name}')

    def test_the_task_runs_pythonw_with_no_console_window(self):
        self.ensure()
        self.assertEqual(self.value('Command'), self.pythonw)
        self.assertEqual(self.value('Arguments'), subprocess.list2cmdline(self.command()[1:]))
        self.assertEqual(self.job()['python'], self.python)  # for the resume child
        self.assertEqual(self.words(), ['/Create', '/Run'])
        name = watchdogjob.label(self.root)
        self.assertEqual(self.calls, [
            ['schtasks', '/Create', '/TN', name, '/XML', str(self.job_file()), '/F'],
            ['schtasks', '/Run', '/TN', name]])

    def test_the_values_that_are_not_the_defaults_of_windows(self):
        self.ensure()
        for name, value in (('DisallowStartIfOnBatteries', 'false'),
                            ('StopIfGoingOnBatteries', 'false'), ('ExecutionTimeLimit', 'PT0S'),
                            ('MultipleInstancesPolicy', 'IgnoreNew'), ('Interval', 'PT5M'),
                            ('RunLevel', 'LeastPrivilege'), ('Priority', '5')):
            self.assertEqual(self.value(name), value, name)

    def test_the_logon_trigger_is_for_this_user(self):
        self.ensure()
        self.assertEqual(self.value('LogonTrigger/' + TASK_NS + 'UserId'), 'DOM\\me & you')

    def test_windows_refuses_the_logon_trigger(self):
        tries, real = [], self.manager

        def manager(argv, **kwargs):
            if argv[1] == '/Create':
                logon = self.task().find(f'.//{TASK_NS}LogonTrigger') is not None
                tries.append(logon)
                self.results['/Create'] = (1, 'Access is denied.') if logon else (0, '')
            return real(argv, **kwargs)
        with mock.patch.object(common, 'run_quiet', manager):
            self.assertEqual(self.ensure(), 'schtasks')
        self.assertEqual(tries, [True, False])
        self.assertEqual(self.value('Interval'), 'PT5M')

    def test_a_user_with_no_name_has_no_logon_trigger(self):
        os.environ.pop('USERNAME')
        self.ensure()
        self.assertIsNone(self.task().find(f'.//{TASK_NS}LogonTrigger'))
        self.assertEqual(self.words(), ['/Create', '/Run'])

    def test_a_missing_pythonw_gives_the_detached_start(self):
        os.remove(self.pythonw)
        self.assertEqual(self.ensure(), 'detached')
        self.assertEqual([argv for argv, _ in self.processes], [self.command()])
        self.assertIn('pythonw.exe is missing', self.job()['refused'])
        self.assertNotIn('/Create', self.words())

    def test_the_detached_start_and_ensure_leave_the_job_object_of_the_chat(self):
        os.remove(self.pythonw)
        self.ensure()
        self.happens('stop')
        watchdogjob.session_start(self.root / 'sessions' / 's1')
        flags = (jobs.CREATE_NEW_PROCESS_GROUP | jobs.DETACHED_PROCESS
                 | jobs.CREATE_BREAKAWAY_FROM_JOB)
        self.assertEqual([(argv[3], kwargs['creationflags']) for argv, kwargs in self.processes],
                         [('run', flags), ('ensure', flags)])

    def test_a_job_object_that_forbids_it(self):
        self.forbidden_flags = jobs.CREATE_BREAKAWAY_FROM_JOB
        with mock.patch.object(common, 'detach_kwargs', return_value={'creationflags': 0x208}):
            watchdogjob.session_start(self.root / 'sessions' / 's1')
        self.assertEqual([kwargs['creationflags'] for _, kwargs in self.processes], [0x208])


class TheEnd(JobCase):
    """AP watchdog run removes a Windows task at its idle end, and only then."""

    def end(self, ended, system='windows'):
        self.on(system)
        self.calls.clear()
        with mock.patch.object(watchdog, 'run', return_value=ended):
            self.assertEqual(self.ap('run'), ({'ended': ended}, 0))
        return self.words()

    def test_the_idle_end_removes_the_task(self):
        self.ensure('windows')
        self.happens('stop')
        self.assertEqual(self.end(watchdog.IDLE), ['/Delete'])
        self.assertFalse(self.job_file().exists())
        self.assertTrue(watchdogjob.needs_ensure(self.root))
        self.assertEqual(self.ensure(), 'schtasks')  # the next session start makes it again
        self.assertTrue(self.job_file().exists())

    def test_a_second_start_keeps_the_task(self):
        self.ensure('windows')
        with contextlib.redirect_stdout(io.StringIO()):
            cli.main(['watchdog', 'run', '--root', str(self.root)])  # the lock is held
        self.assertEqual(self.words(), ['/Create', '/Run'])
        self.assertTrue(self.job_file().exists())

    def test_each_other_end_keeps_the_job(self):
        self.ensure('windows')
        self.happens('stop')
        for ended in (watchdog.SECOND, watchdog.ONCE):
            self.assertEqual(self.end(ended), [])
        for system in ('darwin', 'linux', 'other'):
            self.assertEqual(self.end(watchdog.IDLE, system), [])

    def test_a_session_start_that_was_faster_keeps_its_task(self):
        self.ensure('windows')
        self.assertEqual(self.end(watchdog.IDLE), [])
        self.assertTrue(self.job_file().exists())

    def test_the_fence(self):
        self.gate.return_value = False
        self.assertEqual(self.end(watchdog.IDLE), [])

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

    def test_the_names(self):
        self.assertEqual(watchdogjob.ENV_NAMES, (
            'PATH', 'HOME', 'SHELL', 'LANG', 'AUTOPILOT_STATE_DIR', 'CLAUDE_CONFIG_DIR',
            'CODEX_HOME'))
        self.assertFalse(set(watchdogjob.ENV_NAMES) & set(hostenv.ACCOUNT_VARS))

    def run_with(self, values, *args):
        """The environment that a watchdog process sees, below env.json with these values."""
        common.write_json(watchdogjob.home(self.root) / 'env.json', values)
        seen = {}

        def run(once):
            seen.update(os.environ)
            return watchdog.ONCE
        with mock.patch.object(watchdog, 'run', run):
            self.ap('run', *args)
        return seen

    def test_the_watchdog_loads_it(self):
        seen = self.run_with({'PATH': '/login/bin', 'CODEX_HOME': '/codex', 'LANG': 7,
                              'GH_TOKEN': 'x', 'AUTOPILOT_STATE_DIR': '/old/place'})
        self.assertEqual((seen['PATH'], seen['CODEX_HOME']), ('/login/bin', '/codex'))
        self.assertNotEqual(seen.get('LANG'), 7)
        self.assertNotEqual(seen.get('GH_TOKEN'), 'x')  # only the names of the list
        self.assertEqual(seen['AUTOPILOT_STATE_DIR'], str(self.root))

    def test_a_job_names_the_state_root(self):
        os.environ.pop('AUTOPILOT_STATE_DIR')
        with mock.patch.object(common, 'writable', side_effect=AssertionError):
            seen = self.run_with({'PATH': '/login/bin'}, '--root', str(self.root))
        self.assertEqual((seen['AUTOPILOT_STATE_DIR'], seen['PATH']),
                         (str(self.root), '/login/bin'))

    def test_a_damaged_or_missing_file(self):
        before = os.environ['PATH']
        for values in ([], None, 'x'):
            self.assertEqual(self.run_with(values)['PATH'], before)
        (watchdogjob.home(self.root) / 'env.json').unlink()
        watchdogjob.load_env(self.root)
        self.assertEqual(os.environ['PATH'], before)


class RepairAndUpgrade(JobCase):
    """Which plugin the watchdog comes from, after an update."""

    def own(self):
        return {'python': self.python, 'driver': str(common.SCRIPT), 'version': '2.1.0'}

    def check(self, repaired):
        """One ensure, below a watchdog that runs and a job record."""
        self.running()
        before = self.job()
        self.assertEqual(watchdogjob.needs_ensure(self.root), repaired)
        method = self.ensure('linux')
        job = {name: self.job()[name] for name in ('python', 'driver', 'version')}
        if repaired:
            self.assertEqual((method, job), ('systemd', self.own()))
        else:
            self.assertEqual((method, self.job(), self.calls), (watchdogjob.RUNS, before, []))

    def test_an_equal_or_a_newer_version_stays(self):
        for version in ('2.1.0', '2.1.1', '2.10.0', '3.0'):
            with self.subTest(version):
                self.record(version=version)
                self.check(repaired=False)

    def test_an_older_version_is_replaced(self):
        for version in ('2.0.9', '1.12.0', None, ''):
            with self.subTest(version):
                self.record(version=version)
                self.check(repaired=True)

    def test_a_path_that_is_gone_is_replaced(self):
        for name in ('python', 'driver'):
            with self.subTest(name):
                self.record(**{name: str(self.dir / 'gone')}, version='9.0.0')
                self.check(repaired=True)

    def test_a_missing_or_damaged_record_is_replaced(self):
        for record in (None, [], {}, {'python': 1, 'driver': 'x'}):
            with self.subTest(record):
                common.write_json(watchdogjob.home(self.root) / 'job.json', record)
                self.check(repaired=True)

    def test_a_driver_with_no_manifest_replaces_nothing(self):
        self.version.return_value = None
        for version in ('1.0.0', None):
            self.record(version=version)
            self.check(repaired=False)

    def test_a_watchdog_of_a_newer_plugin_starts_again_after_its_end(self):
        self.record(version='2.2.0')
        self.assertEqual(self.ensure('other'), 'detached')
        self.assertEqual([argv for argv, _ in self.processes],
                         [self.command(self.old['python'], self.old['driver'])])
        self.assertEqual(self.job()['version'], '2.2.0')

    def test_a_newer_plugin_that_does_not_start_is_replaced(self):
        self.record(version='2.2.0')
        real = self.popen

        def popen(argv, **kwargs):
            self.starts = {'run'} if argv[0] == self.python else set()
            return real(argv, **kwargs)
        with mock.patch.object(jobs.subprocess, 'Popen', popen):
            self.assertEqual(self.ensure('other'), 'detached')
        self.assertEqual(self.job()['driver'], str(common.SCRIPT))

    def test_an_upgrade_ends_the_older_watchdog_and_not_its_children(self):
        for system in SYSTEMS:
            with self.subTest(system):
                self.record(version='2.0.0')
                self.running()
                self.killed.clear()
                self.ends = {'kill'}  # no job manager runs it
                with mock.patch.object(common, 'kill_tree', side_effect=AssertionError):
                    self.assertEqual(self.ensure(system), METHODS[system])
                self.assertEqual(self.killed, [(os.getpid(), signal.SIGTERM)])

    def test_an_older_watchdog_that_does_not_end(self):
        self.record(version='2.0.0')
        self.running()
        self.ends = set()
        with self.assertRaisesRegex(watchdogjob.WatchdogError, 'does not end'):
            self.ensure()
        self.assertEqual(self.job()['version'], '2.0.0')  # the next session start tries again
        self.assertNotIn('bootstrap', [argv[1] for argv in self.calls])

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

    def test_the_version_of_this_plugin(self):
        for name in ('.claude-plugin', '.codex-plugin'):
            manifest = common.read_json(ROOT / 'autopilot' / name / 'plugin.json')
            self.assertEqual(watchdogjob.plugin_version(), manifest['version'])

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

    def test_the_order_of_versions(self):
        order = [None, '', '1.9.9', '2.0.0', '2.0.10', '2.10.0', '10.0.0']
        keys = [watchdogjob.version_key(v) for v in order]
        self.assertEqual(keys, sorted(keys))


class SessionStart(JobCase):

    def setUp(self):
        super().setUp()
        self.sdir = self.root / 'sessions' / 's1'

    def start(self):
        self.processes.clear()
        watchdogjob.session_start(self.sdir)
        return [argv for argv, _ in self.processes]

    def errors(self):
        return [e['error'] for e in watchdogjob.start_errors(self.root)]

    def test_it_starts_ensure_and_waits_for_nothing(self):
        self.starts = set()
        with guards.own_sleep(watchdogjob, mock.Mock(side_effect=AssertionError)):
            self.assertEqual(self.start(),
                             [[self.python, str(common.SCRIPT), 'watchdog', 'ensure']])
        [(_, kwargs)] = self.processes
        self.assertEqual(kwargs['env']['AUTOPILOT_STATE_DIR'], str(self.root))
        self.assertEqual((self.calls, self.errors()), ([], []))

    def test_each_host_starts_it_the_same_way(self):
        self.starts = set()
        for name in guards.HOSTS:
            with self.subTest(host=name), guards.host_chat(name):
                self.assertEqual(self.start(),
                                 [[self.python, str(common.SCRIPT), 'watchdog', 'ensure']])
                [(_, kwargs)] = self.processes
                self.assertEqual(hostenv.host_vars_in(kwargs['env']), [])

    def test_a_watchdog_that_runs_needs_no_work(self):
        self.ensure('linux')
        before = self.files()
        self.assertEqual((self.start(), self.files()), ([], before))

    def test_a_watchdog_that_is_gone_or_old_needs_work(self):
        self.ensure('linux')
        self.version.return_value = '2.2.0'
        self.assertEqual(len(self.start()), 1)
        self.version.return_value = '2.1.0'
        self.assertEqual(len(self.start()), 0)
        guards.lock_by(watchdogjob.run_lock(self.root), guards.GONE, 'its start')
        self.assertEqual(len(self.start()), 1)

    def test_the_fence_stops_it_before_it_reads_a_file(self):
        self.gate.return_value = False
        with mock.patch.object(watchdogjob, 'needs_ensure', side_effect=AssertionError):
            self.assertEqual(self.start(), [])
        self.assertEqual(self.files(), [])

    def test_the_real_fence_stops_a_temp_root_also_without_the_switch(self):
        with mock.patch.object(watchdogjob, 'auto_start_allowed', REAL_GATE), \
                mock.patch.dict(os.environ):
            os.environ.pop(watchdogjob.SWITCH)
            self.assertEqual(self.start(), [])
            for call in (watchdogjob.ensure, watchdogjob.stop, watchdogjob.end_watchdog,
                         lambda root: watchdogjob.detach(root, ['x'])):
                with self.assertRaises(watchdogjob.Fenced):
                    call(self.root)
        self.assertEqual((self.files(), self.calls, self.killed), ([], [], []))

    def test_an_error_never_leaves_it_and_is_logged_once(self):
        with mock.patch.object(jobs, 'spawn_detached', side_effect=OSError('no process')) as spawn:
            for _ in range(3):
                self.start()
            self.assertEqual(self.errors(), ['OSError: no process'])
            spawn.side_effect = OSError('no memory')
            self.start()
        with mock.patch.object(watchdogjob, 'needs_ensure', side_effect=ValueError('damaged')):
            self.start()
        self.assertEqual(self.errors(), ['OSError: no process', 'OSError: no memory',
                                         'ValueError: damaged'])
        self.assertEqual(watchdogjob.last_error(self.root)['error'], 'ValueError: damaged')

    def test_an_error_that_cannot_be_logged(self):
        with mock.patch.object(jobs, 'spawn_detached', side_effect=OSError('full')), \
                mock.patch.object(common, 'write_json', side_effect=OSError('full')):
            self.assertEqual(self.start(), [])

    def test_the_list_of_errors_stays_short(self):
        for n in range(watchdogjob.ERRORS_KEPT + 5):
            watchdogjob.note_error(self.root, ValueError(n))
        self.assertEqual(len(self.errors()), watchdogjob.ERRORS_KEPT)
        self.assertEqual(self.errors()[-1], f'ValueError: {watchdogjob.ERRORS_KEPT + 4}')

    def test_a_damaged_list_of_errors(self):
        path = watchdogjob.home(self.root) / 'errors.json'
        for value in ({}, [1], 'x'):
            common.write_json(path, value)
            self.assertIsNone(watchdogjob.last_error(self.root))
            watchdogjob.note_error(self.root, ValueError('x'))
            self.assertEqual(self.errors(), ['ValueError: x'])

    def test_a_start_that_works_clears_the_errors(self):
        watchdogjob.note_error(self.root, ValueError('x'))
        self.ensure('linux')
        self.assertIsNone(watchdogjob.last_error(self.root))

    def launch(self):
        """launch_supervisor of the session s1, with a job that registers at once."""
        common.write_json(self.sdir / 'session.json', {'kind': 'plan', 'flow': None})
        common.write_json(self.sdir / 'state.json', {'status': 'running', 'pid': os.getpid()})
        job = types.SimpleNamespace(method='popen', proc=object(), pid=1, attempts=[],
                                    poll=lambda: None)
        with mock.patch.object(jobs, 'launch_job', return_value=job):
            self.assertIs(sessions.launch_supervisor(self.sdir, str(self.dir), None), job)

    def test_each_session_launch_calls_it(self):
        self.launch()
        self.assertEqual([argv[3] for argv, _ in self.processes], ['ensure'])

    def test_a_start_error_never_fails_a_session_start(self):
        with mock.patch.object(jobs, 'spawn_detached', side_effect=OSError('no process')):
            self.launch()
            self.launch()
        self.assertEqual(common.read_json(self.sdir / 'state.json')['status'], 'running')
        self.assertEqual(self.errors(), ['OSError: no process'])

    def test_a_session_that_does_not_start_needs_no_watchdog(self):
        common.write_json(self.sdir / 'session.json', {'kind': 'plan', 'flow': None})
        common.write_json(self.sdir / 'state.json', {'status': 'starting'})
        job = types.SimpleNamespace(method='popen', proc=object(), pid=1, attempts=[],
                                    poll=lambda: 1)
        with mock.patch.object(jobs, 'launch_job', return_value=job), \
                contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
            sessions.launch_supervisor(self.sdir, str(self.dir), None)
        self.assertEqual(self.processes, [])


class Commands(JobCase):
    """AP watchdog ensure, stop and status."""

    def test_ensure(self):
        self.on('linux')
        self.assertEqual(self.ap('ensure'), ({'watchdog': 'systemd'}, 0))
        self.assertEqual(self.ap('ensure'), ({'watchdog': watchdogjob.RUNS}, 0))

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

    def test_the_status_has_the_job(self):
        self.ensure('linux')
        found, _ = self.ap('status')
        self.assertEqual((found['running'], found['pid'], found['job'], found['start_error']),
                         (True, os.getpid(), self.job(), None))

    def test_doctor_shows_the_watchdog_and_its_last_error(self):
        watchdogjob.note_error(self.root, OSError('no process'))
        none = {name: str(self.dir / 'none') for name in (
            'AUTOPILOT_CONFIG', 'RALPHEX_CONFIG_DIR', 'AGROUTER_CONFIG_DIR')}
        out = io.StringIO()
        os.chdir(self.dir)  # no repository
        with mock.patch.dict(os.environ, {**none, 'PATH': ''}), \
                mock.patch.object(common, 'run_quiet', return_value=(1, '')), \
                contextlib.redirect_stdout(out):
            cli.main(['doctor', '--json'])
        found = json.loads(out.getvalue())['watchdog']
        self.assertEqual(found['start_error']['error'], 'OSError: no process')
        self.assertEqual((found['running'], found['job']), (False, None))
        self.assertEqual(out.getvalue().count('no process'), 1)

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

    def test_stop_with_no_watchdog(self):
        found, code = self.ap('stop')
        self.assertEqual((found['stopped'], found['pid'], code), (False, None, 0))
        self.assertEqual(self.killed, [])

    def test_stop_of_a_watchdog_that_does_not_end(self):
        self.running()
        self.ends = set()
        found, code = self.ap('stop')
        self.assertEqual(code, 1)
        self.assertIn('does not end', found['error'])

    def test_the_fence_stops_both(self):
        self.gate.return_value = False
        self.running()
        before = self.files()
        for name in ('ensure', 'stop'):
            found, code = self.ap(name)
            self.assertEqual(code, 1)
            self.assertIn('no watchdog job for the state root', found['error'])
        self.assertEqual((self.files(), self.calls, self.killed), (before, [], []))

    def test_the_help_shows_status_and_stop_only(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            cli.main(['watchdog', '--help'])
        for name in ('status', 'stop'):
            self.assertRegex(out.getvalue(), rf'(?m)^ +{name} ')
        self.assertNotRegex(out.getvalue(), r'\b(run|ensure)\b')


class TheResumeChild(unittest.TestCase):

    def setUp(self):
        state = {'AUTOPILOT_STATE_DIR': str(guards.temp_folder(self))}
        patcher = mock.patch.dict(os.environ, state)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_below_pythonw_it_runs_the_python_beside_it(self):
        folder = os.path.join(os.sep + 'tools', 'python')
        for name, expected in (('pythonw.exe', 'python.exe'), ('PYTHONW.EXE', 'python.exe'),
                               ('python.exe', 'python.exe'), ('python3', 'python3')):
            with mock.patch.object(sys, 'executable', os.path.join(folder, name)), \
                    mock.patch.object(common, 'run_quiet', return_value=(0, '{}')) as run:
                watchdog.resume_child('s1', {})
                self.assertEqual(run.call_args[0][0][0], os.path.join(folder, expected))

    def test_it_has_no_window(self):
        with mock.patch.object(common, 'NO_WINDOW', {'creationflags': common.CREATE_NO_WINDOW}), \
                mock.patch.object(common, 'run_child', return_value=(0, '{}', '')) as run:
            watchdog.resume_child('s1', {})
        self.assertEqual(run.call_args[0][0]['creationflags'], common.CREATE_NO_WINDOW)


if __name__ == '__main__':
    unittest.main()
