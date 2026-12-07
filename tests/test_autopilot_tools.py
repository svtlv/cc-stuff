"""Story 20: the safe check of one tool.

Each test gives its own machine: temporary home, repository and PATH folders. The version run is
patched, so no installed tool starts. The only programs that start are the Python of the test and
scripts that a test writes.
"""
import contextlib
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
from autopilot_driver import common, toolcheck  # noqa: E402

POSIX = os.name != 'nt'
OK = (0, 'tool 1.2.3\n', '')
REFUSED = (1, '', 'unknown option\n')
WINDOWS = {'system': 'win32', 'pathext': ('.exe', '.cmd')}


class ToolCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='ap-tools-')).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.home = self.folder('users/me')
        self.repo = self.folder('repo')
        self.bin = self.folder('system/bin')

    def folder(self, name):
        path = self.tmp / name
        path.mkdir(parents=True, exist_ok=True)
        return path

    def program(self, folder, name='tool', text='#!/bin/sh\n'):
        path = Path(folder) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode('utf-8'))
        path.chmod(0o755)
        return path

    def host(self, **changes):
        values = {'system': 'linux', 'folders': [self.bin], 'env': {}, 'home': self.home,
                  'cwd': self.repo, 'repo': self.repo, 'manager': 'apt-get'}
        values.update(changes)
        values['folders'] = [str(f) for f in values['folders']]
        for name in ('home', 'cwd', 'repo'):
            values[name] = values[name] and str(values[name])
        return toolcheck.Host(**values)

    @contextlib.contextmanager
    def runs(self, **answers):
        """Patch the version run. answers: the result of an argument, by its name with `_` for
        `-`; `any` for all others. The list holds each (path, argument)."""
        calls = []

        def fake(path, arg, host):
            calls.append((path, arg))
            result = answers.get(arg.replace('-', '_'), answers.get('any', OK))
            if isinstance(result, BaseException):
                raise result
            return result

        with mock.patch.object(toolcheck, 'run_version', fake):
            yield calls

    def check(self, entry=None, host=None, known=False, **answers):
        """(result, calls) of one entry."""
        with self.runs(**answers) as calls:
            result = toolcheck.check(entry or {'command': 'tool'}, host or self.host(), known)
        return result, calls


class Entries(ToolCase):
    def test_a_good_entry_reports_the_tool(self):
        path = self.program(self.bin)
        entry = {'command': 'tool', 'version': '>=1.0', 'source': 'Makefile', 'why': 'build',
                 'package': 'tool-dev'}
        result, calls = self.check(entry)
        self.assertEqual(result, {
            'command': 'tool', 'wanted': '>=1.0', 'source': 'Makefile', 'why': 'build',
            'found': True, 'repo_only': False, 'path': str(path), 'starts': True,
            'version': '1.2.3', 'versions': ['1.2.3'], 'fits': True,
            'install': 'sudo apt-get install -y tool-dev'})
        self.assertEqual(calls, [(str(path), '--version')])

    def test_an_unknown_tool_is_not_found(self):
        result, calls = self.check({'command': 'no-such-tool', 'package': 'pkg', 'version': '2'})
        self.assertEqual((result['found'], result['starts'], result['fits'], result['repo_only']),
                         (False, None, None, False))
        self.assertEqual(result['install'], 'sudo apt-get install -y pkg')
        self.assertNotIn('error', result)
        self.assertEqual(calls, [])

    def assert_refused(self, entry, word):
        result, calls = self.check(entry)
        self.assertIn(word, result.get('error', ''))
        self.assertEqual((result['found'], result['starts'], result['fits'], result['install']),
                         (None, None, None, None))
        self.assertEqual(calls, [])

    def test_a_bad_command_name_is_refused(self):
        self.program(self.bin)
        for command in ('-tool', 'to ol', 'bin/tool', '../tool', 'C:\\tool', 'tool;id', '$(id)',
                        'tool\n', '.', '..', 'tööl'):
            with self.subTest(command=command):
                self.assert_refused({'command': command}, 'command')

    def test_a_bad_package_name_is_refused(self):
        self.program(self.bin)
        for package in ('a b', 'a/b', './a', 'a:b', '-a', 'a-', 'a.deb', 'a.RPM', 'a;id', '$(id)',
                        'a|b', 'a&b', '@group', 'a\n'):
            with self.subTest(package=package):
                self.assert_refused({'command': 'tool', 'package': package}, 'package')

    def test_usual_names_are_accepted(self):
        for name in ('g++', 'python3.11', 'golangci-lint', 'x86_64-linux-gnu-gcc', 'r'):
            with self.subTest(command=name):
                self.assertIsNone(toolcheck.refusal({'command': name}))
        for package in ('g++', 'gcc-c++', 'dotnet-sdk-8.0', 'python@3.11', 'r',
                        'Microsoft.DotNet.SDK.8'):
            with self.subTest(package=package):
                self.assertIsNone(toolcheck.refusal({'command': 'tool', 'package': package}))

    def test_only_the_listed_version_arguments_are_accepted(self):
        self.program(self.bin)
        for arg in ('--help', '-c', '--version --x', 'install'):
            with self.subTest(arg=arg):
                self.assert_refused({'command': 'tool', 'version_args': arg}, 'version_args')
        for arg in toolcheck.VERSION_ARGS:
            with self.subTest(arg=arg):
                self.assertIsNone(toolcheck.refusal({'command': 'tool', 'version_args': arg}))

    def test_an_entry_of_the_wrong_form_is_refused(self):
        for entry in ('tool', ['tool'], 7, {}, {'command': ''}, {'why': 'build'}):
            with self.subTest(entry=entry):
                with self.runs() as calls:
                    result = toolcheck.check(entry, self.host())
                self.assertIn('command', result['error'])
                self.assertEqual(calls, [])
        for name in ('command', 'version', 'version_args', 'source', 'why', 'package'):
            for value in (7, 0, ['x']):
                if name == 'command' and not value:
                    continue
                with self.subTest(field=name, value=value):
                    self.assert_refused({'command': 'tool', name: value}, name)


class Starts(ToolCase):
    """Each row of "does a tool start"."""

    def setUp(self):
        super().setUp()
        self.program(self.bin)

    def starts(self, known=False, version_args=None, host=None, **answers):
        entry = {'command': 'tool'}
        if version_args:
            entry['version_args'] = version_args
        if host and host.system == 'win32':
            self.program(self.bin, 'tool.exe')
        result, calls = self.check(entry, host, known, **answers)
        return result['starts'], [arg for _, arg in calls]

    def test_exit_code_0_starts(self):
        self.assertEqual(self.starts(), (True, ['--version']))

    def test_the_arguments_are_tried_in_order(self):
        self.assertEqual(self.starts(any=REFUSED, version=OK),
                         (True, ['--version', '-version', 'version']))
        self.assertEqual(self.starts(any=REFUSED, _version=OK),
                         (True, ['--version', '-version']))

    def test_a_process_that_cannot_start_does_not_start(self):
        for outcome in (OSError('exec format error'), PermissionError('denied'), (126, '', ''),
                        (127, '', ''), (-9, '', ''), (-11, '', '')):
            with self.subTest(outcome=outcome):
                self.assertEqual(self.starts(any=outcome), (False, ['--version']))

    def test_a_windows_loader_error_does_not_start(self):
        host = self.host(**WINDOWS)
        for code in (0xC0000135, 0xC000007B, 0xC0000005):
            with self.subTest(code=code):
                self.assertEqual(self.starts(host=host, any=(code, '', '')),
                                 (False, ['--version']))

    def test_another_exit_code_of_a_known_tool_does_not_start(self):
        self.assertEqual(self.starts(known=True, any=REFUSED),
                         (False, ['--version', '-version', 'version']))

    def test_another_exit_code_with_version_args_does_not_start(self):
        self.assertEqual(self.starts(version_args='-V', any=REFUSED), (False, ['-V']))

    def test_another_exit_code_of_a_repository_tool_is_unknown(self):
        self.assertEqual(self.starts(any=REFUSED),
                         (None, ['--version', '-version', 'version']))

    def test_a_timeout_is_unknown_also_for_a_known_tool(self):
        for known in (False, True):
            with self.subTest(known=known):
                self.assertEqual(self.starts(known=known, any=(None, '', '')),
                                 (None, ['--version']))


class Versions(ToolCase):
    def setUp(self):
        super().setUp()
        self.program(self.bin)

    def fits(self, wanted, out, err='', version_args=None):
        entry = {'command': 'tool', 'version': wanted}
        if version_args:
            entry['version_args'] = version_args
        result, _ = self.check(entry, any=(0, out, err))
        return result['version'], result['fits']

    def test_a_minimum(self):
        self.assertEqual(self.fits('>=20', 'v20.11.1\n'), ('20.11.1', True))
        self.assertEqual(self.fits('>= 20.11.1', 'v20.11.1\n'), ('20.11.1', True))
        self.assertEqual(self.fits('>=8.0.0', '8.0\n'), ('8.0', True))
        self.assertEqual(self.fits('>=20', 'v18.19.0\n'), ('18.19.0', False))
        self.assertEqual(self.fits('>=3.9', 'Python 3.10.2\n'), ('3.10.2', True))

    def test_an_exact_version(self):
        self.assertEqual(self.fits('==8.0.100', '8.0.100\n'), ('8.0.100', True))
        self.assertEqual(self.fits('==8.0', '8.0.0\n'), ('8.0.0', True))
        self.assertEqual(self.fits('==8.0.100', '8.0.101\n'), ('8.0.101', False))
        self.assertEqual(self.fits('==8.0', '8.0.100\n'), ('8.0.100', False))

    def test_a_prefix(self):
        for wanted in ('3.11', '3.11.x'):
            with self.subTest(wanted=wanted):
                self.assertEqual(self.fits(wanted, 'Python 3.11.4\n'), ('3.11.4', True))
                self.assertEqual(self.fits(wanted, 'Python 3.12.1\n'), ('3.12.1', False))
                self.assertEqual(self.fits(wanted, 'Python 3.1.1\n'), ('3.1.1', False))
        self.assertEqual(self.fits('8', '8.0.100\n'), ('8.0.100', True))

    def test_another_requirement_is_for_the_chat_to_judge(self):
        for wanted in ('^18', '~=3.11', '>20', '<=20', 'lts/*', 'latest', '>=1.2, <2', None):
            with self.subTest(wanted=wanted):
                self.assertEqual(self.fits(wanted, 'v20.11.1\n'), ('20.11.1', None))

    def test_a_text_with_no_version_gives_null(self):
        for out in ('', 'build 20240101\n', 'tool for x86_64\n'):
            with self.subTest(out=out):
                self.assertEqual(self.fits('>=1', out), (None, None))

    def test_the_version_of_usual_outputs(self):
        for out, err, version in (
                ('go version go1.22.1 darwin/arm64\n', '', '1.22.1'),
                ('git version 2.39.3 (Apple Git-146)\n', '', '2.39.3'),
                ('', 'openjdk version "17.0.2" 2022-01-18\n', '17.0.2'),
                ('GNU Make 3.81\n', 'warning: 9.9\n', '3.81'),
                ('rustc 1.77.0 (aedd173a2 2024-03-17)\n', '', '1.77.0')):
            with self.subTest(out=out or err):
                self.assertEqual(self.fits(None, out, err)[0], version)

    def test_one_of_more_installed_versions_is_sufficient(self):
        sdks = ('6.0.418 [/opt/dotnet/sdk]\n8.0.100 [/opt/dotnet/sdk]\n'
                '9.0.100 [/opt/dotnet/sdk]\n')
        entry = {'command': 'tool', 'version': '8.0', 'version_args': '--list-sdks'}
        result, calls = self.check(entry, any=(0, sdks, ''))
        self.assertEqual(result['versions'], ['6.0.418', '8.0.100', '9.0.100'])
        self.assertEqual((result['version'], result['fits']), ('8.0.100', True))
        self.assertEqual([arg for _, arg in calls], ['--list-sdks'])
        self.assertEqual(self.fits('>=10', sdks, version_args='--list-sdks'), ('9.0.100', False))
        runtimes = ('Microsoft.AspNetCore.App 7.0.1 [/opt/dotnet/shared]\n'
                    'Microsoft.NETCore.App 8.0.0 [/opt/dotnet/shared]\n')
        self.assertEqual(self.fits('>=8', runtimes, version_args='--list-runtimes'),
                         ('8.0.0', True))

    def test_an_empty_list_does_not_fit(self):
        self.assertEqual(self.fits('>=8', '', version_args='--list-sdks'), (None, False))
        self.assertEqual(self.fits('>=8', 'no SDKs\n', version_args='--list-sdks'), (None, None))
        self.assertEqual(self.fits(None, '', version_args='--list-sdks'), (None, None))

    def test_a_tool_that_does_not_start_has_no_version(self):
        result, _ = self.check({'command': 'tool', 'version': '>=1'}, any=(127, 'tool 1.0', ''))
        self.assertEqual((result['starts'], result['version'], result['fits']), (False, None, None))


class InstallCommands(ToolCase):
    def command(self, system, manager, package='gcc'):
        entry = {'command': 'no-such-tool'}
        if package:
            entry['package'] = package
        return self.check(entry, self.host(system=system, manager=manager))[0]['install']

    def test_each_system(self):
        for system, manager, command in (
                ('darwin', 'brew', 'brew install gcc'),
                ('linux', 'apt-get', 'sudo apt-get install -y gcc'),
                ('linux', 'dnf', 'sudo dnf install -y gcc'),
                ('linux', 'pacman', 'sudo pacman -S --noconfirm gcc'),
                ('linux', 'zypper', 'sudo zypper install -y gcc'),
                ('linux', 'apk', 'sudo apk add gcc'),
                ('win32', 'winget', 'winget install --id gcc -e')):
            with self.subTest(manager=manager):
                self.assertEqual(self.command(system, manager), command)

    def test_no_command_without_a_package_or_a_manager(self):
        for system, manager in (('darwin', 'brew'), ('linux', 'apt-get'), ('win32', 'winget')):
            with self.subTest(system=system):
                self.assertIsNone(self.command(system, manager, package=None))
        self.assertIsNone(self.command('linux', None))


class Lookup(ToolCase):
    def assert_repo_only(self, host, entry=None):
        result, calls = self.check(entry, host)
        self.assertEqual((result['found'], result['repo_only'], result['starts'], result['path']),
                         (True, True, None, None))
        self.assertEqual(calls, [])

    def assert_starts(self, host, path, entry=None):
        result, calls = self.check(entry, host)
        self.assertEqual((result['repo_only'], result['path']), (False, str(path)))
        self.assertEqual(calls, [(str(path), '--version')])

    def assert_not_found(self, host):
        result, calls = self.check(host=host)
        self.assertEqual((result['found'], result['repo_only']), (False, False))
        self.assertEqual(calls, [])

    def test_a_repository_file_with_the_name_of_the_tool_never_starts(self):
        self.program(self.repo / 'bin')
        self.assert_repo_only(self.host(folders=[self.repo / 'bin', self.bin]))
        self.assert_repo_only(self.host(folders=['bin', self.bin]))  # a relative PATH folder
        self.program(self.repo)
        self.assert_repo_only(self.host(folders=[self.repo]))
        self.assert_repo_only(self.host(folders=['.', self.bin]))

    def test_a_tool_outside_the_repository_starts(self):
        self.program(self.repo / 'bin')
        system = self.program(self.bin)
        self.assert_starts(self.host(folders=['.', '', self.repo / 'bin', self.bin]), system)

    def test_the_repository_rule_holds_from_a_folder_outside_it(self):
        self.program(self.repo / 'bin')
        self.assert_repo_only(self.host(folders=[self.repo / 'bin'], cwd=self.folder('other')))

    def test_the_current_folder_is_skipped_with_its_subfolders(self):
        other = self.folder('other')
        self.program(other / 'sub')
        self.assert_repo_only(self.host(folders=[other / 'sub'], cwd=other, repo=None))

    def test_windows_never_starts_a_file_of_the_current_folder(self):
        self.program(self.repo, 'tool.cmd')
        self.assert_repo_only(self.host(**WINDOWS))  # not on PATH: only the shell finds it
        self.assert_repo_only(self.host(folders=['.', self.repo], **WINDOWS))
        other = self.folder('other')
        self.program(other, 'tool.exe')
        self.assert_repo_only(self.host(cwd=other, repo=None, **WINDOWS))
        system = self.program(self.bin, 'tool.exe')
        self.assert_starts(self.host(folders=['.', self.repo, self.bin], **WINDOWS), system)

    def test_windows_takes_the_endings_of_pathext(self):
        self.program(self.bin, 'tool')  # a shell script beside the launcher, as npm has it
        self.assert_not_found(self.host(**WINDOWS))
        launcher = self.program(self.bin, 'tool.cmd')
        self.assert_starts(self.host(**WINDOWS), launcher)
        self.assert_starts(self.host(**WINDOWS), launcher, {'command': 'tool.cmd'})
        first = self.program(self.bin, 'tool.exe')
        self.assert_starts(self.host(**WINDOWS), first)

    @unittest.skipUnless(POSIX, 'Windows has no execute mode')
    def test_a_file_without_the_execute_mode_is_no_program(self):
        self.program(self.bin).chmod(0o644)
        self.assert_not_found(self.host())

    def link(self, link, target):
        try:
            os.symlink(target, link, target_is_directory=Path(target).is_dir())
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f'no links here: {exc}')
        return link

    def test_a_link_to_a_repository_file_never_starts(self):
        self.link(self.bin / 'tool', self.program(self.repo / 'scripts', 'real'))
        self.assert_repo_only(self.host())
        # nothing starts, also when a later PATH folder has the tool
        later = self.folder('later')
        self.program(later)
        self.assert_repo_only(self.host(folders=[self.bin, later]))

    def test_a_linked_path_folder_into_the_repository_is_skipped(self):
        self.program(self.repo / 'tools/bin')
        linked = self.link(self.tmp / 'linked', self.repo / 'tools/bin')
        self.assert_repo_only(self.host(folders=[linked]))

    def test_a_link_outside_the_repository_starts_by_its_own_name(self):
        # a link such as cargo -> rustup: the name of the link selects the tool
        link = self.link(self.bin / 'tool', self.program(self.folder('cellar'), 'multi'))
        self.assert_starts(self.host(), link)

    def from_folder(self, cwd):
        local = self.program(self.home / '.local/bin')
        self.program(cwd, 'direct')
        host = self.host(folders=[cwd, self.home / '.local/bin'], cwd=cwd, repo=None)
        self.assert_starts(host, local)
        self.assert_repo_only(host, {'command': 'direct'})
        self.assertEqual(toolcheck.child_env(host)['PATH'], str(self.home / '.local/bin'))

    def test_from_the_home_folder(self):
        self.from_folder(self.home)

    def test_from_a_parent_of_the_home_folder(self):
        self.from_folder(self.home.parent)

    def test_the_path_of_a_version_run_has_no_skipped_folder(self):
        folders = ['.', '', 'bin', self.repo, self.repo / 'bin', self.bin]
        (self.repo / 'bin').mkdir()
        env = toolcheck.child_env(self.host(folders=folders, env={'PATH': 'x', 'LANG': 'C'}))
        self.assertEqual(env, {'PATH': str(self.bin), 'LANG': 'C'})
        env = toolcheck.child_env(self.host(env={'Path': 'x'}, **WINDOWS))
        self.assertEqual(env, {'PATH': str(self.bin)})


class RealRuns(ToolCase):
    """The only tests that start a process."""

    def real_host(self, **changes):
        return self.host(env=dict(os.environ), **changes)

    def test_the_python_of_the_test_starts(self):
        code, out, err = toolcheck.run_version(sys.executable, '--version', self.real_host())
        self.assertEqual(code, 0)
        self.assertIn('Python', out + err)

    @unittest.skipUnless(POSIX, 'a shell script')
    def test_a_run_has_an_empty_folder_and_no_input(self):
        script = self.program(self.bin, text='#!/bin/sh\npwd -P\nls -A\ncat\necho "$1 4.5.6"\n')
        host = self.real_host(folders=[self.bin, '/usr/bin', '/bin'])
        code, out, _ = toolcheck.run_version(str(script), '--version', host)
        folder, said = out.splitlines()  # no file in the folder, nothing on stdin
        self.assertEqual((code, said), (0, '--version 4.5.6'))
        self.assertNotIn(folder, (str(self.repo), os.getcwd()))
        self.assertFalse(Path(folder).exists())

    @unittest.skipUnless(POSIX, 'a shell script')
    def test_a_timeout_ends_the_whole_process_tree(self):
        pid_file = self.tmp / 'pid'
        script = self.program(
            self.bin, text=f'#!/bin/sh\nsleep 60 &\necho $! > "{pid_file}"\nwait\n')
        host = self.real_host(folders=[self.bin, '/usr/bin', '/bin'])
        with mock.patch.object(toolcheck, 'TIMEOUT_S', 3):
            self.assertEqual(toolcheck.run_version(str(script), '--version', host), (None, '', ''))
        child = int(pid_file.read_text(encoding='utf-8'))
        end = time.monotonic() + 10
        while common.pid_alive(child) and time.monotonic() < end:
            time.sleep(0.05)
        self.assertFalse(common.pid_alive(child))

    @unittest.skipUnless(POSIX, 'a file that the system cannot start')
    def test_a_file_that_the_system_cannot_start(self):
        self.program(self.bin, text='no program\n')
        result = toolcheck.check({'command': 'tool'}, self.real_host())
        self.assertEqual((result['found'], result['starts']), (True, False))


if __name__ == '__main__':
    unittest.main()
