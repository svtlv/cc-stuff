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
    def assert_refused(self, entry, word):
        result, calls = self.check(entry)
        self.assertIn(word, result.get('error', ''))
        self.assertEqual((result['found'], result['starts'], result['fits'], result['install']),
                         (None, None, None, None))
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


class Lookup(ToolCase):
    def assert_starts(self, host, path, entry=None):
        result, calls = self.check(entry, host)
        self.assertEqual((result['repo_only'], result['path']), (False, str(path)))
        self.assertEqual(calls, [(str(path), '--version')])

    def assert_not_found(self, host):
        result, calls = self.check(host=host)
        self.assertEqual((result['found'], result['repo_only']), (False, False))
        self.assertEqual(calls, [])

    def test_windows_takes_the_endings_of_pathext(self):
        self.program(self.bin, 'tool')  # a shell script beside the launcher, as npm has it
        self.assert_not_found(self.host(**WINDOWS))
        launcher = self.program(self.bin, 'tool.cmd')
        self.assert_starts(self.host(**WINDOWS), launcher)
        self.assert_starts(self.host(**WINDOWS), launcher, {'command': 'tool.cmd'})
        first = self.program(self.bin, 'tool.exe')
        self.assert_starts(self.host(**WINDOWS), first)

    def link(self, link, target):
        try:
            os.symlink(target, link, target_is_directory=Path(target).is_dir())
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f'no links here: {exc}')
        return link


class RealRuns(ToolCase):
    """The only tests that start a process."""

    def real_host(self, **changes):
        return self.host(env=dict(os.environ), **changes)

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
GITHUB = ('origin', 'https://github.com/owner/project.git')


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

    def test_a_relative_autopilot_cli_starts_at_the_repository_root(self):
        other = self.program(self.repo.parent / 'own-runner', 'my-runner')
        relative = os.path.join('..', 'own-runner', other.name)
        with mock.patch.dict(os.environ, {'AUTOPILOT_CLI': relative}):
            row = self.report()['tools'][0]
        self.assertEqual((row['found'], os.path.realpath(row['path'])),
                         (True, os.path.realpath(other)))


class ToolsCommand(ToolCase):
    LIST = [{'command': 'dotnet', 'why': 'bau — ünïcode'}]

    def file(self, text, encoding='utf-8'):
        path = self.tmp / 'list.json'
        path.write_text(text, encoding=encoding)
        return str(path)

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

    def test_a_bad_list_ends_the_command(self):
        for argv in (('--list', str(self.tmp / 'none.json')), ('--list', self.file('{}'))):
            with self.subTest(argv=argv):
                code, out, report = self.run_command(*argv)
                self.assertEqual(code, 1)
                self.assertIn('cannot read the tool list', json.loads(out)['error'])
                report.assert_not_called()


if __name__ == '__main__':
    unittest.main()
