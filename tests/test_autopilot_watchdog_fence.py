"""The fence of the watchdog job: no test and no temp state root can make a real user job.

No test here calls a job manager or touches the real home folder. The calls that pass the fence
use a patched fence, a fake manager, a temporary home folder and a temporary state root.
"""
import ast
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (no state mirror and no watchdog in tests)

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'autopilot/skills/autopilot/scripts'
PACKAGE = SCRIPTS / 'autopilot_driver'
sys.path.insert(0, str(SCRIPTS))
from autopilot_driver import common, hostenv, jobs, watchdogjob  # noqa: E402

SYSTEMS = ('darwin', 'linux', 'windows', 'other')
# a folder that no system has: the fence only computes with its name
NOWHERE = os.path.abspath(os.sep + 'ap-no-such-folder')
LIVE_LIKE = os.path.join(NOWHERE, 'home', 'state', 'autopilot')


def switch(value=None):
    """Set the test-only switch for one test; None removes it."""
    env = dict(os.environ)
    env.pop(watchdogjob.SWITCH, None)
    if value is not None:
        env[watchdogjob.SWITCH] = value
    return unittest.mock.patch.dict(os.environ, env, clear=True)


class TheSwitch(unittest.TestCase):
    def test_the_fence_module_sets_the_switch(self):
        self.assertEqual(os.environ.get(watchdogjob.SWITCH), 'off')

    def test_the_supervisor_environment_keeps_the_switch(self):
        self.assertEqual(hostenv.clean_env().get(watchdogjob.SWITCH), 'off')

    def test_a_child_process_inherits_the_switch(self):
        code = ('import sys; sys.path.insert(0, sys.argv[1]); '
                'from autopilot_driver import watchdogjob; '
                'print(watchdogjob.auto_start_allowed(sys.argv[2]))')
        res = subprocess.run([sys.executable, '-c', code, str(SCRIPTS), LIVE_LIKE],
                             capture_output=True, text=True, encoding='utf-8', timeout=60)
        self.assertEqual((res.returncode, res.stdout.strip()), (0, 'False'), res.stderr)

    def test_each_value_of_the_switch_gives_no_watchdog(self):
        for value in ('off', 'OFF', '0', 'on'):
            with self.subTest(value=value), switch(value):
                self.assertFalse(watchdogjob.auto_start_allowed(LIVE_LIKE))

    def test_without_the_switch_a_normal_state_root_is_allowed(self):
        with switch():
            self.assertIs(watchdogjob.auto_start_allowed(LIVE_LIKE), True)
            self.assertIs(watchdogjob.auto_start_allowed(Path(LIVE_LIKE)), True)


class TempRoots(unittest.TestCase):
    def setUp(self):
        patch = switch()  # the temp folder alone must stop the watchdog
        patch.start()
        self.addCleanup(patch.stop)

    def refused(self, *roots):
        for root in roots:
            with self.subTest(root=str(root)):
                self.assertIs(watchdogjob.auto_start_allowed(root), False)

    def test_a_root_in_the_temp_folder_of_this_process(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.refused(tempfile.gettempdir(), tmp, os.path.join(tmp, 'state'),
                         os.path.realpath(tmp), Path(tmp).resolve() / 'not' / 'there')

    def test_the_fixed_temp_folders_also_with_private(self):
        self.refused('/tmp/x/state', '/var/tmp/state', '/var/folders/zz/T/state',
                     '/private/tmp/x/state', '/private/var/tmp/state',
                     '/private/var/folders/zz/T/state')

    def test_the_temp_variables_of_each_system(self):
        for name in watchdogjob.TEMP_VARS:
            folder = os.path.join(NOWHERE, 'my-temp')
            with unittest.mock.patch.dict(os.environ, {name: folder}):
                self.refused(folder, os.path.join(folder, 'state'))

    def test_the_windows_temp_folders_without_a_temp_variable(self):
        for name in ('LOCALAPPDATA', 'SystemRoot'):
            with unittest.mock.patch.dict(os.environ, {name: NOWHERE}):
                self.refused(os.path.join(NOWHERE, 'Temp', 'state'))
                # the default state root on Windows is beside the Temp folder
                self.assertTrue(watchdogjob.auto_start_allowed(os.path.join(NOWHERE, 'autopilot')))

    def test_the_letter_case_makes_no_difference(self):
        with unittest.mock.patch.dict(os.environ, {'TEMP': os.path.join(NOWHERE, 'Temp')}):
            self.refused(os.path.join(NOWHERE, 'TEMP', 'state'),
                         os.path.join(NOWHERE, 'temp', 'state'))

    def test_dots_in_a_path_do_not_hide_the_temp_folder(self):
        with unittest.mock.patch.dict(os.environ, {'TEMP': os.path.join(NOWHERE, 'temp')}):
            self.refused(os.path.join(NOWHERE, 'home', '..', 'temp', 'state'))

    def test_a_folder_with_a_similar_name_is_no_temp_folder(self):
        with unittest.mock.patch.dict(os.environ, {'TEMP': os.path.join(NOWHERE, 'temp')}):
            for name in ('temporary', 'temp-2', 'home'):
                root = os.path.join(NOWHERE, name, 'state')
                with self.subTest(root=root):
                    self.assertTrue(watchdogjob.auto_start_allowed(root))

    @unittest.skipIf(os.name == 'nt', 'a link needs a special right on Windows')
    def test_a_link_into_or_out_of_a_temp_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            (base / 'temp/real').mkdir(parents=True)
            (base / 'home/real').mkdir(parents=True)
            (base / 'home/to-temp').symlink_to(base / 'temp/real')
            (base / 'temp/to-home').symlink_to(base / 'home/real')
            with unittest.mock.patch.object(watchdogjob, 'temp_folders',
                                            return_value=[str(base / 'temp')]):
                self.refused(base / 'home/to-temp/state', base / 'temp/to-home/state')
                self.assertTrue(watchdogjob.auto_start_allowed(base / 'home/real/state'))


class FailsClosed(unittest.TestCase):
    def setUp(self):
        patch = switch()
        patch.start()
        self.addCleanup(patch.stop)

    def test_a_bad_root_gives_no_watchdog(self):
        for root in (None, '', '.', 'state', '~/state', 7, object()):
            with self.subTest(root=root):
                self.assertIs(watchdogjob.auto_start_allowed(root), False)

    def test_an_error_gives_no_watchdog(self):
        for name in ('temp_folders', 'in_temp'):
            for error in (OSError('no temp folder'), ValueError('bad path'), RuntimeError('loop')):
                with self.subTest(name=name, error=error), \
                        unittest.mock.patch.object(watchdogjob, name, side_effect=error):
                    self.assertIs(watchdogjob.auto_start_allowed(LIVE_LIKE), False)


class JobFunctions(unittest.TestCase):
    """The functions that call the job manager, or write or remove the job file."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / 'home'
        self.home.mkdir()
        self.tmp_root = Path(tmp.name) / 'state'
        env = unittest.mock.patch.dict(os.environ, {
            'HOME': str(self.home), 'USERPROFILE': str(self.home),
            'XDG_CONFIG_HOME': str(self.home / 'xdg')})
        manager = unittest.mock.patch.object(common, 'run_quiet', return_value=(0, 'fake'))
        env.start()
        self.addCleanup(env.stop)
        self.manager = manager.start()
        self.addCleanup(manager.stop)

    def on(self, system):
        return unittest.mock.patch.object(jobs, 'system', return_value=system)

    def open_fence(self):
        return unittest.mock.patch.object(watchdogjob, 'auto_start_allowed', return_value=True)

    def files(self):
        base = self.home.parent
        return sorted(p.relative_to(base).as_posix() for p in base.rglob('*') if p.is_file())

    def check_refused(self, root):
        for system in SYSTEMS:
            with self.subTest(system=system, root=str(root)), self.on(system):
                path = watchdogjob.job_file(root)
                inside = path is not None and self.home.parent in path.parents
                if inside:  # an old job file stays as it is
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text('old', encoding='utf-8')
                before = self.files()
                for call in (lambda: watchdogjob.run_manager(root, 'anything'),
                             lambda: watchdogjob.write_job_file(root, 'new'),
                             lambda: watchdogjob.remove_job_file(root)):
                    with self.assertRaises(watchdogjob.Fenced):
                        call()
                self.assertEqual(self.files(), before)
                if inside:
                    self.assertEqual(path.read_text(encoding='utf-8'), 'old')
        self.manager.assert_not_called()

    def test_the_switch_stops_each_function(self):
        self.check_refused(LIVE_LIKE)
        self.assertFalse(os.path.exists(NOWHERE))

    def test_a_temp_root_stops_each_function_without_the_switch(self):
        with switch():
            self.check_refused(self.tmp_root)

    def test_the_job_file_is_in_the_home_folder_or_the_state_root(self):
        name = watchdogjob.label(self.tmp_root)
        self.assertRegex(name, r'^autopilot-watchdog-[0-9a-f]{10}$')
        expected = {'darwin': self.home / 'Library/LaunchAgents' / f'{name}.plist',
                    'linux': self.home / 'xdg/systemd/user' / f'{name}.service',
                    'windows': self.tmp_root / 'watchdog' / f'{name}.xml', 'other': None}
        for system, path in expected.items():
            with self.subTest(system=system), self.on(system):
                self.assertEqual(watchdogjob.job_file(self.tmp_root), path)
        with self.on('linux'), unittest.mock.patch.dict(os.environ, {'XDG_CONFIG_HOME': ''}):
            self.assertEqual(watchdogjob.job_file(self.tmp_root),
                             self.home / '.config/systemd/user' / f'{name}.service')

    def test_each_state_root_has_its_own_label(self):
        one, two = watchdogjob.label(self.tmp_root), watchdogjob.label(self.home)
        self.assertNotEqual(one, two)
        self.assertEqual(one, watchdogjob.label(str(self.tmp_root) + os.sep))

    def test_an_open_fence_calls_the_manager_of_the_system(self):
        with self.open_fence():
            for system, tool in watchdogjob.MANAGERS.items():
                with self.subTest(system=system), self.on(system):
                    self.assertEqual(watchdogjob.run_manager(self.tmp_root, 'a', 'b'), (0, 'fake'))
                    self.manager.assert_called_with([tool, 'a', 'b'])
            self.manager.reset_mock()
            with self.on('other'):
                self.assertIsNone(watchdogjob.run_manager(self.tmp_root, 'a')[0])
            self.manager.assert_not_called()

    def test_an_open_fence_writes_and_removes_only_the_job_file(self):
        for system in watchdogjob.MANAGERS:
            with self.subTest(system=system), self.on(system), self.open_fence():
                path = watchdogjob.write_job_file(self.tmp_root, 'text')
                self.assertEqual(path, watchdogjob.job_file(self.tmp_root))
                self.assertEqual(path.read_text(encoding='utf-8'), 'text')
                self.assertEqual(self.files(), [path.relative_to(self.home.parent).as_posix()])
                watchdogjob.remove_job_file(self.tmp_root)
                watchdogjob.remove_job_file(self.tmp_root)  # it is gone: no error
                self.assertEqual(self.files(), [])
        with self.on('other'), self.open_fence():
            self.assertIsNone(watchdogjob.write_job_file(self.tmp_root, 'text'))
            watchdogjob.remove_job_file(self.tmp_root)
            self.assertEqual(self.files(), [])


# a call of one of these in watchdogjob.py starts or ends a process, or writes or removes a file
FENCED_CALLS = {'run_quiet', 'run', 'Popen', 'spawn', 'spawn_detached', 'kill', 'atomic_write',
                'write_private', 'remove_file', 'unlink', 'remove'}


def call_names(node):
    """The names of the functions that are called in node."""
    return {getattr(c.func, 'attr', getattr(c.func, 'id', None))
            for c in ast.walk(node) if isinstance(c, ast.Call)}


class TheCode(unittest.TestCase):
    def test_each_job_function_asks_the_fence_first(self):
        tree = ast.parse((PACKAGE / 'watchdogjob.py').read_text(encoding='utf-8'))
        found = []
        for func in ast.walk(tree):
            if not isinstance(func, ast.FunctionDef) or not call_names(func) & FENCED_CALLS:
                continue
            found.append(func.name)
            with self.subTest(function=func.name):
                first = func.body[1 if ast.get_docstring(func) else 0]
                self.assertEqual(ast.unparse(first), 'require_allowed(root)')
        self.assertEqual(sorted(found), ['detach', 'end_watchdog', 'ensure', 'remove_job_file',
                                         'run_manager', 'stop', 'write_job_file'])

    def test_no_other_module_makes_a_job_that_stays(self):
        for path in sorted(PACKAGE.rglob('*.py')):
            if path.name == 'watchdogjob.py':
                continue
            text = path.read_text(encoding='utf-8')
            for word in ('schtasks', 'LaunchAgents', 'systemd/user'):
                with self.subTest(module=path.name, word=word):
                    self.assertNotIn(word, text)

    def test_every_autopilot_test_module_imports_the_fence_before_the_driver(self):
        modules = sorted((ROOT / 'tests').glob('test_autopilot*.py'))
        self.assertGreater(len(modules), 30)
        for path in modules:
            with self.subTest(module=path.name):
                names = []
                for node in ast.parse(path.read_text(encoding='utf-8')).body:
                    if isinstance(node, ast.Import):
                        names += [alias.name for alias in node.names]
                    elif isinstance(node, ast.ImportFrom):
                        names.append(node.module)
                self.assertIn('autopilot_fence', names)
                driver = [n for n, name in enumerate(names)
                          if name.split('.')[0] == 'autopilot_driver']
                self.assertLess(names.index('autopilot_fence'), min(driver, default=len(names)))


if __name__ == '__main__':
    unittest.main()
