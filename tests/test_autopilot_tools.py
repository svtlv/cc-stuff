"""Story 20: the safe check of one tool, and the three tool groups of `AP tools`.

Each test gives its own machine: temporary home, repository and PATH folders. The version run and
the login checks are patched, so no installed tool starts. The only programs that start are the
Python of the test and scripts that a test writes.
"""
import contextlib
import io
import json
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
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)
from autopilot_driver import (capabilities, common, remotes, setupcli, toolcheck,  # noqa: E402
                              tools)
from autopilot_driver.cli import build_parser  # noqa: E402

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

    def test_without_a_run_the_check_only_looks_up_the_file(self):
        path = self.program(self.bin)
        with self.runs() as calls:
            result = toolcheck.check({'command': 'tool', 'version': '>=1'}, self.host(), run=False)
        self.assertEqual((result['found'], result['path'], result['starts'], result['fits']),
                         (True, str(path), None, None))
        self.assertEqual(calls, [])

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

    def test_a_command_of_the_user_that_refuses_the_argument_is_unknown(self):
        for outcome, starts in ((REFUSED, None), ((127, '', ''), False), ((-9, '', ''), False)):
            with self.subTest(outcome=outcome), self.runs(any=outcome) as calls:
                found = toolcheck.probe(str(self.bin / 'tool'), self.host(), '--version',
                                        known=True, own=True)
                self.assertEqual(found, (starts, None))
                self.assertEqual([arg for _, arg in calls], ['--version'])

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


class AptNames(unittest.TestCase):
    def test_a_name_that_apt_can_read_as_a_pattern_gets_no_command(self):
        for name in ('a.+', 'lib.', 'l.b', 'python3.x'):
            with self.subTest(name=name):
                self.assertIsNone(toolcheck.install_command(name, 'apt-get'))
        for name in ('python3.11', 'dotnet-sdk-8.0', 'g++'):
            with self.subTest(name=name):
                self.assertEqual(toolcheck.install_command(name, 'apt-get'),
                                 f'sudo apt-get install -y {name}')
        self.assertEqual(toolcheck.install_command('Git.Git', 'winget'),
                         'winget install --id Git.Git -e')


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


AUTOPILOT_TOOLS = ('ralphex.windows', 'agrouter', 'git')
OUTPUTS = {'ralphex.windows': 'ralphex v1.7.0-windows.5', 'ralphex': 'ralphex v1.7.0-windows.5',
           'agrouter': 'v1.0.2', 'git': 'git version 2.44.0', 'claude': '2.1.0 (Claude Code)',
           'codex': 'codex-cli 0.140.0', 'gh': 'gh version 2.60.0', 'glab': 'glab 1.50.0'}
NATIVE_URL = 'https://raw.githubusercontent.com/svtlv/'
GITHUB = ('origin', 'https://github.com/owner/project.git')
GITLAB = ('origin', 'git@gitlab.com:owner/project.git')


class ReportCase(ToolCase):
    """tools.report on a machine of temporary folders."""

    def setUp(self):
        super().setUp()
        configs = self.folder('configs')
        env = mock.patch.dict(os.environ, {
            'HOME': str(self.home), 'USERPROFILE': str(self.home), 'PATH': str(self.bin),
            'PATHEXT': '.exe;.cmd', 'RALPHEX_CONFIG_DIR': str(configs / 'ralphex'),
            'AGROUTER_CONFIG_DIR': str(configs / 'agrouter'),
            'AUTOPILOT_STATE_DIR': str(configs / 'state')})  # the version cache is there
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop('AUTOPILOT_CLI', None)  # patch.dict restores it
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.folder('work'))
        self.runs_made = []
        self.patch(toolcheck, 'run_version', side_effect=self.version_run)
        self.claude = self.patch(capabilities, 'claude_status', return_value=(True, None))
        self.codex = self.patch(capabilities, 'codex_status', return_value=(True, None))
        self.remote = self.patch(remotes, 'git_remote', return_value=(None, None))
        self.patch(remotes, 'ssh_hostname', side_effect=lambda alias, *_: alias)
        self.quiet = self.patch(common, 'run_quiet', return_value=(0, ''))
        self.sandbox = self.patch(tools, 'detect_host', return_value={'network_disabled': False})

    def patch(self, target, name, **kwargs):
        patcher = mock.patch.object(target, name, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def version_run(self, path, arg, host):
        name = Path(path).name
        name = name[:-4] if name.endswith(('.exe', '.cmd')) else name
        self.runs_made.append(name)
        return 0, OUTPUTS.get(name, f'{name} 1.2.3') + '\n', ''

    def install_all(self, *names, system='linux'):
        for name in names:
            self.program(self.bin, name + ('.exe' if system == 'win32' else ''))

    def report(self, entries=(), repo='own', system='linux', full=True):
        repo = str(self.repo) if repo == 'own' else repo
        return tools.report(repo, entries, system=system, full=full)

    def rows(self, **kwargs):
        return {row['command']: row for row in self.report(**kwargs)['tools']}

    def repo_config(self, text):
        path = self.repo / '.ralphex/config'
        path.parent.mkdir(exist_ok=True)
        path.write_text(text, encoding='utf-8')

    def needed(self, **kwargs):
        return sorted(name for name, row in self.rows(**kwargs).items() if row['needed'])


class Groups(ReportCase):
    def test_a_full_report(self):
        self.install_all(*AUTOPILOT_TOOLS, 'claude', 'codex', 'gh', 'apt-get')
        self.remote.return_value = GITHUB
        report = self.report()
        self.assertEqual((report['system'], report['package_manager'], report['remote']),
                         ('linux', 'apt-get', 'github'))
        self.assertEqual([(r['group'], r['command']) for r in report['tools']], [
            ('autopilot', 'ralphex.windows'), ('autopilot', 'agrouter'), ('autopilot', 'git'),
            ('autopilot', 'python'), ('agents', 'claude'), ('agents', 'codex'), ('agents', 'gh')])
        for row in report['tools']:
            with self.subTest(tool=row['command']):
                self.assertEqual((row['found'], row['starts']), (True, True))
                self.assertTrue(row['why'])
                self.assertTrue(row['source'])
                self.assertTrue(row['version'])
                self.assertTrue(row['install'])
                self.assertTrue(row['link'].startswith('https://'))
        rows = {r['command']: r for r in report['tools']}
        self.assertEqual([rows[n]['login'] for n in ('claude', 'codex', 'gh')], [True] * 3)
        self.assertEqual([rows[n]['login'] for n in ('git', 'agrouter')], [None, None])
        self.assertEqual((rows['codex']['wanted'], rows['codex']['fits']), ('>=0.130.0', True))
        self.assertEqual((rows['python']['fits'], rows['python']['path']), (True, sys.executable))
        self.assertNotIn('python', self.runs_made)  # the driver runs in it
        self.claude.assert_called_once_with(path=str(self.bin / 'claude'))
        self.codex.assert_called_once_with(path=str(self.bin / 'codex'))

    def test_the_runner_is_also_ralphex(self):
        self.install_all('ralphex')
        row = self.report()['tools'][0]
        self.assertEqual((row['command'], row['found']), ('ralphex', True))
        self.install_all('ralphex.windows')
        self.assertEqual(self.report()['tools'][0]['command'], 'ralphex.windows')

    def test_the_runner_of_autopilot_cli_wins(self):
        self.install_all('ralphex.windows')
        other = self.program(self.folder('own-runner'), 'my-runner')
        with mock.patch.dict(os.environ, {'AUTOPILOT_CLI': str(other)}):
            row = self.report()['tools'][0]
        self.assertEqual((row['command'], row['path']), ('my-runner', str(other)))
        with mock.patch.dict(os.environ, {'AUTOPILOT_CLI': 'no-such-runner'}):
            row = self.report()['tools'][0]
        self.assertEqual((row['command'], row['found']), ('no-such-runner', False))

    def test_a_relative_autopilot_cli_starts_at_the_repository_root(self):
        other = self.program(self.repo.parent / 'own-runner', 'my-runner')
        relative = os.path.join('..', 'own-runner', other.name)
        with mock.patch.dict(os.environ, {'AUTOPILOT_CLI': relative}):
            row = self.report()['tools'][0]
        self.assertEqual((row['found'], os.path.realpath(row['path'])),
                         (True, os.path.realpath(other)))

    def test_a_lookup_only_check_starts_no_runner_of_autopilot_cli(self):
        other = self.program(self.folder('own-runner'), 'my-runner')
        with mock.patch.dict(os.environ, {'AUTOPILOT_CLI': str(other)}):
            row = self.report(full=False)['tools'][0]
        self.assertEqual((row['found'], row['starts'], self.runs_made), (True, None, []))

    def test_the_runner_of_autopilot_cli_starts_with_the_usual_path(self):
        other = self.program(self.folder('own-runner'), 'my-runner')
        with mock.patch.dict(os.environ, {'AUTOPILOT_CLI': str(other)}):
            self.report()
        runs = [c.args for c in toolcheck.run_version.call_args_list if c.args[0] == str(other)]
        self.assertTrue(runs)
        folders = toolcheck.child_env(runs[0][2])['PATH'].split(os.pathsep)
        self.assertEqual(folders, [str(other.parent), str(self.bin)])

    def test_an_old_codex_does_not_fit(self):
        self.install_all('codex')
        with mock.patch.dict(OUTPUTS, {'codex': 'codex-cli 0.120.0'}):
            self.assertIs(self.rows()['codex']['fits'], False)

    def test_a_repository_file_is_never_started_or_logged_in(self):
        self.program(self.repo / 'bin', 'claude')
        with mock.patch.dict(os.environ, {'PATH': str(self.repo / 'bin')}):
            row = self.rows()['claude']
        self.assertEqual((row['repo_only'], row['starts'], row['login']), (True, None, None))
        self.claude.assert_not_called()

    def test_fast_mode_starts_no_version_and_no_login_process(self):
        self.install_all(*AUTOPILOT_TOOLS, 'claude', 'codex', 'gh', 'apt-get', 'dotnet')
        self.remote.return_value = GITHUB
        rows = self.rows(entries=[{'command': 'dotnet'}], full=False)
        self.assertEqual(self.runs_made, [])
        self.quiet.assert_not_called()  # no gh login; the remote is a patched local Git call
        self.claude.assert_not_called()
        self.codex.assert_not_called()
        for name in ('ralphex.windows', 'agrouter', 'git', 'claude', 'codex', 'gh', 'dotnet'):
            with self.subTest(tool=name):
                self.assertEqual((rows[name]['found'], rows[name]['starts'], rows[name]['login']),
                                 (True, None, None))


class MissingTools(ReportCase):
    """A missing tool of each group, with its install command for each system."""

    ENTRY = {'command': 'dotnet', 'package': 'dotnet-sdk-8.0'}

    def missing(self, system, manager, remote=GITHUB):
        if manager:
            self.install_all(manager, system=system)
        self.remote.return_value = remote
        with mock.patch.object(tools, 'python_version', return_value='3.8.10'):
            report = self.report(entries=[self.ENTRY], system=system)
        self.assertEqual(report['package_manager'], manager)
        rows = {r['command']: r for r in report['tools']}
        for name, row in rows.items():
            with self.subTest(tool=name):
                if name != 'python':
                    self.assertEqual((row['found'], row['starts']), (False, None))
                self.assertNotIn('go install', row['install'] or '')
        self.assertEqual((rows['python']['found'], rows['python']['fits']), (True, False))
        return {name: row['install'] for name, row in rows.items()}, rows

    def test_macos(self):
        commands, _ = self.missing('darwin', 'brew')
        self.assertEqual(commands, {
            'ralphex.windows': 'brew tap svtlv/ralphex https://github.com/svtlv/ralphex.git && '
                               'brew install --cask ralphex.windows',
            'agrouter': 'brew tap svtlv/agrouter https://github.com/svtlv/agrouter.git && '
                        'brew install --cask agrouter',
            'git': 'brew install git', 'python': 'brew install python3',
            'claude': 'brew install --cask claude-code', 'codex': 'brew install --cask codex',
            'gh': 'brew install gh', 'dotnet': 'brew install dotnet-sdk-8.0'})

    def test_linux_with_apt(self):
        commands, rows = self.missing('linux', 'apt-get', remote=GITLAB)
        self.assertEqual(commands, {
            'ralphex.windows': 'sudo apt install ./<file>.deb',
            'agrouter': 'sudo apt install ./<file>.deb',
            'git': 'sudo apt-get install -y git', 'python': 'sudo apt-get install -y python3',
            'claude': 'curl -fsSL https://claude.ai/install.sh | bash',
            'codex': 'npm install -g @openai/codex', 'glab': 'sudo apt-get install -y glab',
            'dotnet': 'sudo apt-get install -y dotnet-sdk-8.0'})
        self.assertIn('Linux Packages', rows['agrouter']['note'])

    def test_linux_with_dnf_and_pacman(self):
        commands, _ = self.missing('linux', 'dnf')
        self.assertEqual(commands['agrouter'], 'sudo dnf install ./<file>.rpm')
        (self.bin / 'dnf').unlink()
        commands, _ = self.missing('linux', 'pacman')
        self.assertEqual((commands['python'], commands['gh']),
                         ('sudo pacman -S --noconfirm python',
                          'sudo pacman -S --noconfirm github-cli'))
        self.assertEqual(commands['ralphex.windows'],
                         f'curl -fsSL {NATIVE_URL}ralphex/windows/scripts/install.sh | sh')

    def test_windows(self):
        commands, rows = self.missing('win32', 'winget')
        self.assertEqual(commands, {
            'ralphex.windows': f'irm {NATIVE_URL}ralphex/windows/scripts/install-windows.ps1 | iex',
            'agrouter': f'irm {NATIVE_URL}agrouter/master/scripts/install-windows.ps1 | iex',
            'git': 'winget install --id Git.Git -e',
            'python': 'winget install --id Python.Python.3.13 -e',
            'claude': 'winget install Anthropic.ClaudeCode',
            'codex': 'winget install OpenAI.Codex', 'gh': 'winget install --id GitHub.cli -e',
            'dotnet': 'winget install --id dotnet-sdk-8.0 -e'})
        self.assertIn('PowerShell', rows['agrouter']['note'])

    def test_no_package_manager_gives_the_official_link(self):
        for system in ('darwin', 'linux', 'win32'):
            with self.subTest(system=system):
                commands, rows = self.missing(system, None)
                self.assertIsNone(commands['git'])
                self.assertIsNone(commands['gh'])
                self.assertIsNone(commands['dotnet'])
                self.assertEqual(rows['git']['link'], 'https://git-scm.com/downloads')
                self.assertEqual(rows['claude']['link'], 'https://code.claude.com/docs/en/setup')
                self.assertTrue(commands['agrouter'])  # the installer script needs no manager
                self.assertEqual(commands['claude'] is None, system != 'linux')

    def test_the_native_commands_are_those_of_install_md(self):
        doc = (ROOT / 'autopilot/skills/autopilot-setup/references/install.md').read_text(
            encoding='utf-8')
        for system, manager in (('darwin', 'brew'), ('darwin', None), ('win32', 'winget')):
            for name in tools.NATIVE:
                with self.subTest(system=system, manager=manager, tool=name):
                    host = self.host(system=system, manager=manager)
                    command = tools.native_install(name, host)[0]
                    for part in command.split(' && '):
                        self.assertIn(part.split(' | ')[0], doc)


class Remotes(ReportCase):
    def host_rows(self, **kwargs):
        report = self.report(**kwargs)
        return report['remote'], [r for r in report['tools'] if r['command'] in ('gh', 'glab')]

    def test_no_repository_and_no_remote_give_no_host_cli(self):
        self.install_all('gh', 'glab')
        self.assertEqual(self.host_rows(repo=None), (None, []))
        self.remote.assert_not_called()
        self.assertEqual(self.host_rows(), (None, []))

    def test_another_host_gives_no_host_cli(self):
        self.remote.return_value = ('origin', 'https://git.example.org/owner/project.git')
        self.assertEqual(self.host_rows(), (None, []))

    def test_the_host_of_the_remote_selects_gh_or_glab(self):
        self.install_all('gh', 'glab')
        for remote, kind, command, hostname in ((GITHUB, 'github', 'gh', 'github.com'),
                                                (GITLAB, 'gitlab', 'glab', 'gitlab.com')):
            with self.subTest(kind=kind):
                self.remote.return_value = remote
                self.quiet.reset_mock()
                found, rows = self.host_rows()
                self.assertEqual((found, [r['command'] for r in rows]), (kind, [command]))
                self.assertEqual((rows[0]['source'], rows[0]['needed']),
                                 ('git remote origin', False))
                self.quiet.assert_called_once_with(
                    [str(self.bin / command), 'auth', 'status', '--hostname', hostname],
                    timeout=tools.LOGIN_TIMEOUT_S, env=None)

    def test_the_states_of_a_host_login(self):
        self.install_all('gh')
        self.remote.return_value = GITHUB
        for code, offline, login in ((0, False, True), (1, False, False), (None, False, None),
                                     (1, True, None), (0, True, True)):
            with self.subTest(code=code, offline=offline):
                self.quiet.return_value = (code, 'Token: gho_secret')
                self.sandbox.return_value = {'network_disabled': offline}
                report = self.report()
                row = next(r for r in report['tools'] if r['command'] == 'gh')
                self.assertIs(row['login'], login)
                self.assertNotIn('gho_secret', json.dumps(report))


class AgentLogins(ReportCase):
    def setUp(self):
        super().setUp()
        self.install_all('claude', 'codex')

    def test_claude(self):
        for status, offline, login in (
                ((True, None), False, True),
                ((False, 'claude is not logged in (run: claude auth login)'), False, False),
                ((False, capabilities.CLAUDE_UNCHECKED), False, None),
                ((False, 'claude is not logged in (run: claude auth login)'), True, None)):
            with self.subTest(status=status, offline=offline):
                self.claude.return_value = status
                self.sandbox.return_value = {'network_disabled': offline}
                self.assertIs(self.rows()['claude']['login'], login)

    def test_codex(self):
        for status, login in (((False, capabilities.CODEX_LOGGED_OUT), False),
                              ((False, capabilities.CODEX_UNCHECKED), None),
                              ((False, 'codex is older than 0.130.0'), None)):
            with self.subTest(status=status):
                self.codex.return_value = status
                self.assertIs(self.rows()['codex']['login'], login)

    def test_a_tool_that_does_not_start_has_no_login_check(self):
        with mock.patch.object(toolcheck, 'run_version', return_value=(127, '', '')):
            rows = self.rows()
        self.assertEqual((rows['claude']['starts'], rows['claude']['login']), (False, None))
        self.claude.assert_not_called()
        self.codex.assert_not_called()


class CodexStatus(unittest.TestCase):
    def test_a_login_check_that_times_out_is_not_a_logout(self):
        with mock.patch.object(capabilities, 'tool_info', return_value={'version': '0.140.0'}) \
                as info, \
                mock.patch.object(capabilities, 'codex_custom_provider', return_value=None), \
                mock.patch.dict(os.environ, {'AUTOPILOT_CODEX_LOGIN_OK': ''}), \
                mock.patch.object(common, 'run_quiet') as quiet:
            for code, expected in ((0, (True, None)), (1, (False, capabilities.CODEX_LOGGED_OUT)),
                                   (None, (False, capabilities.CODEX_UNCHECKED))):
                with self.subTest(code=code):
                    quiet.return_value = (code, '')
                    self.assertEqual(capabilities.codex_status(path='/opt/codex'), expected)
        info.assert_called_with('/opt/codex', None)
        quiet.assert_called_with(['/opt/codex', 'login', 'status'], timeout=20, env=None)


class Needed(ReportCase):
    def setUp(self):
        super().setUp()
        self.install_all(*AUTOPILOT_TOOLS, 'claude', 'codex')
        if os.name == 'nt':  # the fallback check looks codex up as Windows does
            self.install_all('codex', system='win32')
        self.remote.return_value = GITHUB

    def logged_out(self, *names):
        reasons = {'claude': (self.claude, 'claude is not logged in'),
                   'codex': (self.codex, capabilities.CODEX_LOGGED_OUT)}
        for name in names:
            patched, why = reasons[name]
            patched.return_value = (False, why)

    def test_the_usual_setup(self):
        self.assertEqual(self.needed(entries=[{'command': 'make'}]),
                         ['agrouter', 'claude', 'git', 'make', 'python', 'ralphex.windows'])

    def test_agrouter_only_when_the_repository_uses_it(self):
        self.assertIn('agrouter', self.needed(repo=None))
        self.assertIn('agrouter', self.needed())  # no repository config
        self.repo_config('plan_model = opus\n')
        self.assertNotIn('agrouter', self.needed())
        self.repo_config('claude_command = agrouter\n')
        self.assertIn('agrouter', self.needed())
        glob = Path(os.environ['RALPHEX_CONFIG_DIR']) / 'config'
        glob.parent.mkdir(parents=True)
        glob.write_text('claude_command = agrouter\n', encoding='utf-8')
        self.repo_config('plan_model = opus\n')  # the global command still routes
        self.assertIn('agrouter', self.needed())

    def agents(self, **kwargs):
        return [n for n in self.needed(**kwargs) if n in ('claude', 'codex')]

    def test_the_codex_fallback_is_sufficient(self):
        self.logged_out('claude')
        self.assertEqual(self.agents(), ['codex'])

    def test_a_blocked_fallback_leaves_claude(self):
        self.logged_out('claude')
        self.repo_config('codex_sandbox = read-only\n')
        self.assertEqual(self.agents(), ['claude'])

    def test_with_no_usable_agent_both_are_needed(self):
        self.logged_out('claude', 'codex')
        self.assertEqual(self.agents(), ['claude', 'codex'])
        for name in ('claude', 'codex'):
            (self.bin / name).unlink()
        self.assertEqual(self.agents(), ['claude', 'codex'])

    def test_an_unchecked_login_counts_as_usable(self):
        self.claude.return_value = (False, capabilities.CLAUDE_UNCHECKED)
        self.assertEqual(self.agents(), ['claude'])

    def test_the_codex_executor_needs_codex(self):
        self.repo_config('executor = codex\n')
        self.logged_out('codex')
        self.assertEqual(self.agents(), ['codex'])


class RepositoryLists(ReportCase):
    LISTS = {
        '.NET': [{'command': 'dotnet', 'version': '>=8.0', 'version_args': '--list-sdks',
                  'source': 'global.json', 'why': 'build and tests'}],
        'Go': [{'command': 'go', 'version': '>=1.22', 'source': 'go.mod'},
               {'command': 'golangci-lint', 'source': '.golangci.yml'},
               {'command': 'gcc', 'why': 'go test -race'}],
        'Node': [{'command': 'node', 'version': '20'}, {'command': 'npm'}],
    }

    def repository(self, **kwargs):
        return [r for r in self.report(**kwargs)['tools'] if r['group'] == 'repository']

    def test_each_list_gives_only_its_own_tools(self):
        (self.repo / 'go.mod').write_text('module m\n', encoding='utf-8')
        self.install_all('dotnet', 'go', 'node')
        for language, entries in self.LISTS.items():
            with self.subTest(language=language):
                rows = self.repository(entries=entries)
                self.assertEqual([r['command'] for r in rows], [e['command'] for e in entries])
                self.assertTrue(all(r['needed'] and r['login'] is None for r in rows))

    def test_the_source_the_reason_and_a_wrong_version(self):
        self.install_all('dotnet', 'node')
        with mock.patch.dict(OUTPUTS, {'node': 'v18.19.0'}):
            dotnet, node = self.repository(
                entries=self.LISTS['.NET'] + [{'command': 'node', 'version': '20'}])
        self.assertEqual((dotnet['source'], dotnet['why']), ('global.json', 'build and tests'))
        self.assertEqual((node['version'], node['fits']), ('18.19.0', False))

    def test_a_tool_of_an_unknown_language_is_checked(self):
        self.install_all('gleam')
        row, = self.repository(entries=[{'command': 'gleam'}])
        self.assertEqual((row['starts'], row['version']), (True, '1.2.3'))

    def test_a_refused_entry_stays_in_the_list_with_its_error(self):
        row, = self.repository(entries=['make; rm -rf /'])
        self.assertIn('command', row['error'])
        self.assertEqual(self.runs_made, [])

    def test_no_list_gives_an_empty_group(self):
        (self.repo / 'go.mod').write_text('module m\n', encoding='utf-8')
        self.install_all('go')
        self.assertEqual(self.repository(), [])
        self.assertNotIn('go', self.runs_made)


class ToolsCommand(ToolCase):
    LIST = [{'command': 'dotnet', 'why': 'bau — ünïcode'}]

    def file(self, text, encoding='utf-8'):
        path = self.tmp / 'list.json'
        path.write_text(text, encoding=encoding)
        return str(path)

    def stdin(self, data):
        return mock.patch.object(sys, 'stdin', mock.Mock(buffer=io.BytesIO(data)))

    def test_a_list_from_a_file_and_from_stdin(self):
        text = json.dumps(self.LIST, ensure_ascii=False)
        for encoding in ('utf-8', 'utf-8-sig'):
            with self.subTest(encoding=encoding):
                self.assertEqual(tools.read_list(self.file(text, encoding)), self.LIST)
                with self.stdin(text.encode(encoding)):
                    self.assertEqual(tools.read_list('-'), self.LIST)

    def test_a_list_that_the_driver_cannot_use(self):
        for text, word in (('{"command": "x"}', 'JSON list'), ('[', 'Expecting'),
                           (json.dumps([{'command': 'x'}] * 41), 'limit is 40')):
            with self.subTest(word=word):
                with self.assertRaisesRegex(ValueError, word):
                    tools.read_list(self.file(text))
        self.assertEqual(len(tools.read_list(self.file(json.dumps([{}] * 40)))), 40)

    def run_command(self, *argv):
        args = build_parser().parse_args(['tools', *argv])
        self.assertIs(args.fn, setupcli.cmd_tools)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), \
                mock.patch.object(common, 'git_root', return_value=None), \
                mock.patch.object(tools, 'report', return_value={'tools': []}) as report:
            try:
                args.fn(args)
            except SystemExit as exc:
                return exc.code, out.getvalue(), report
        return 0, out.getvalue(), report

    def test_the_command_passes_the_list_to_the_report(self):
        for argv, entries in (((), []), (('--list', self.file('[{"command": "go"}]')),
                                         [{'command': 'go'}])):
            with self.subTest(argv=argv):
                code, out, report = self.run_command(*argv)
                self.assertEqual((code, json.loads(out)), (0, {'ok': True, 'tools': []}))
                report.assert_called_once_with(None, entries)

    def test_a_bad_list_ends_the_command(self):
        for argv in (('--list', str(self.tmp / 'none.json')), ('--list', self.file('{}'))):
            with self.subTest(argv=argv):
                code, out, report = self.run_command(*argv)
                self.assertEqual(code, 1)
                self.assertIn('cannot read the tool list', json.loads(out)['error'])
                report.assert_not_called()


if __name__ == '__main__':
    unittest.main()
