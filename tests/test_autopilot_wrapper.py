"""The generated Codex wrappers carry a new-session and a resume argv through to agrouter."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / 'autopilot/skills/autopilot/scripts/autopilot.py'
sys.path.insert(0, str(DRIVER.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from autopilot_driver import common, configfile, docsconfig, proberesume  # noqa: E402
from unittest import mock  # noqa: E402
ASSETS = ROOT / 'autopilot/skills/autopilot-setup/assets'

FAKE_AGROUTER_RUNS_CODEX = textwrap.dedent('''\
    import subprocess, sys
    import os
    if os.environ.get('FAKE_AGROUTER_LOG'):
        local = os.path.join('.agrouter', 'config')
        with open(os.environ['FAKE_AGROUTER_LOG'], 'a', encoding='utf-8') as log:
            log.write((open(local, encoding='utf-8').read() if os.path.isfile(local) else 'none') + '\\n')
    rest = sys.argv[sys.argv.index('--') + 1:]  # agrouter emits codex's own `exec`
    sys.exit(subprocess.run(['codex', 'exec', *rest]).returncode)
    ''')

FAKE_CODEX = textwrap.dedent('''\
    import os, sys
    argv = sys.argv[1:]
    sys.stdin.read()
    with open(os.environ['FAKE_CODEX_LOG'], 'a', encoding='utf-8') as log:
        log.write(' '.join(argv) + '\\n')
    if os.environ.get('FAKE_CODEX_SLEEP'):
        import time
        time.sleep(float(os.environ['FAKE_CODEX_SLEEP']))
    session = os.environ.get('FAKE_CODEX_ID', '019e0000-0000-7000-8000-000000000001')
    if 'resume' in argv:
        session = os.environ.get('FAKE_CODEX_RESUME_ID') or argv[argv.index('resume') + 1]
        if argv[-1] != '-':
            sys.exit(2)
    if os.environ.get('FAKE_CODEX_NO_BANNER') != '1':
        sys.stderr.write('OpenAI Codex v0\\nmodel: gpt-fake\\nreasoning effort: high\\n'
                         f'session id: {session}\\n')
    if 'resume' in argv and os.environ.get('FAKE_CODEX_RESUME_EXIT'):
        sys.exit(int(os.environ['FAKE_CODEX_RESUME_EXIT']))
    sys.exit(int(os.environ.get('FAKE_CODEX_EXIT', '0')))
    ''')


@unittest.skipIf(os.name == 'nt', 'the fake CLIs are POSIX scripts')
class ProbeCodexResume(unittest.TestCase):
    """`probe codex-resume` with a fake agrouter and a fake codex: no network, no real CLI."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.bin = base / 'bin'
        self.bin.mkdir()
        self.log = base / 'codex.log'
        for name, body in (('agrouter', FAKE_AGROUTER_RUNS_CODEX), ('codex', FAKE_CODEX)):
            tool = self.bin / name
            tool.write_text(f'#!{sys.executable}\n' + body, encoding='utf-8')
            tool.chmod(0o755)
        self.repo = base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q'], cwd=self.repo, check=True)
        (self.repo / 'AGENTS.md').write_text('x', encoding='utf-8')
        self.env = dict(os.environ, PATH=str(self.bin) + os.pathsep + os.environ['PATH'],
                        RALPHEX_CONFIG_DIR=str(base / 'global'),
                        AUTOPILOT_STATE_DIR=str(base / 'state'), AUTOPILOT_CONFIG='/none',
                        FAKE_CODEX_LOG=str(self.log))
        self.env.pop('AUTOPILOT_PYTHON', None)

    def ap(self, *args, env=None):
        res = subprocess.run([sys.executable, str(DRIVER), *args], cwd=self.repo,
                             env=dict(self.env, **(env or {})), capture_output=True,
                             text=True, encoding='utf-8')
        return res.returncode, json.loads(res.stdout)

    def install(self):
        code, out = self.ap('install-wrapper', '--docs', 'AGENTS.md')
        self.assertEqual(code, 0, out)
        (self.repo / '.ralphex').mkdir(exist_ok=True)
        (self.repo / '.ralphex/config').write_text(
            f"codex_command = {out['codex_command']}\n", encoding='utf-8')

    def test_the_probe_folder_gets_the_router_config_of_the_repository(self):
        self.install()
        (self.repo / '.agrouter').mkdir()
        (self.repo / '.agrouter/config').write_text('provider-x', encoding='utf-8')
        seen = self.log.with_name('agrouter.log')
        code, out = self.ap('probe', 'codex-resume', env={'FAKE_AGROUTER_LOG': str(seen)})
        self.assertEqual(code, 0, out)
        self.assertEqual(seen.read_text(encoding='utf-8').split(), ['provider-x', 'provider-x'])

    def test_a_run_over_the_time_limit_stops_and_gives_ok_false(self):
        self.install()
        _code, out = self.ap('probe', 'codex-resume', env={
            'AUTOPILOT_PROBE_CODEX_TIMEOUT_S': '1', 'FAKE_CODEX_SLEEP': '30'})
        self.assertFalse(out['ok'])
        self.assertIsNone(out['first']['exit_code'])
        self.assertIn('took more than 1 s', out['first']['error'])
        self.assertIsNone(out['resume'])

    def test_a_wrapper_path_that_does_not_exist_stops_with_one_clear_line(self):
        code, out = self.ap('probe', 'codex-resume', '--wrapper', str(self.repo / 'none.sh'))
        self.assertEqual(code, 1)
        self.assertIn('does not exist', out['error'])


class ProbeLaunch(unittest.TestCase):
    """The probe starts the file ralphex starts, and a stuck stop never hangs it."""

    def test_a_stop_that_leaves_the_pipes_open_returns(self):
        proc = mock.Mock(pid=1, stdin=mock.Mock(), stdout=mock.Mock(), stderr=mock.Mock())
        proc.communicate.side_effect = subprocess.TimeoutExpired('x', 1)
        with mock.patch.object(common, 'WINDOWS', True), \
                mock.patch.object(common, 'run_quiet', return_value=(1, 'no process')):
            proberesume.stop_run(proc)
        proc.kill.assert_called_once()
        proc.stdout.close.assert_called_once()
        proc.communicate.assert_called_once_with(timeout=proberesume.STOP_WAIT_S)


class InterruptedProbe(unittest.TestCase):
    def test_ctrl_c_stops_the_wrapper_run(self):
        proc = mock.Mock()
        proc.communicate.side_effect = KeyboardInterrupt
        with mock.patch.object(proberesume.subprocess, 'Popen', return_value=proc), \
                mock.patch.object(proberesume, 'stop_run') as stop, \
                self.assertRaises(KeyboardInterrupt):
            proberesume.run_wrapper('w.sh', ['exec'], 'hi', '.')
        stop.assert_called_once_with(proc)


class SetDocsAndUpgradeSafety(unittest.TestCase):
    """Windows hosts, list order and a refused set-docs (Codex review of Story 14)."""

    def test_a_shell_wrapper_on_windows_guards_the_cmd_and_py_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / '.ralphex/scripts').mkdir(parents=True)
            (repo / 'old.sh').write_text('# autopilot-wrapper: generated\n', encoding='utf-8')
            mine = repo / '.ralphex/scripts/codex-agrouter.cmd'
            mine.write_bytes(b'@echo mine\r\n')
            with mock.patch.object(common, 'WINDOWS', True):
                result = docsconfig.regenerate_wrapper(str(repo), {'path': 'old.sh'}, [], [])
            self.assertIn('not overwritten', result['error'])
            self.assertEqual(mine.read_bytes(), b'@echo mine\r\n')


class CodexReviewRound3(unittest.TestCase):
    """A hand-written .cmd, a failed installer, and a document name with a parenthesis."""

    def test_a_generated_cmd_pair_is_still_generated(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            scripts = repo / '.ralphex/scripts'
            scripts.mkdir(parents=True)
            for name in ('codex-agrouter.cmd', 'codex-agrouter.py'):
                text = (ASSETS / name).read_text(encoding='utf-8').replace('autopilot-wrapper v2', 'autopilot-wrapper')
                (scripts / name).write_text(text, encoding='utf-8')
            wrapper = docsconfig.parse_wrapper(str(repo), '.ralphex/scripts/codex-agrouter.cmd')
            self.assertEqual((wrapper['style'], wrapper['version']), ('autopilot', 1))


class ProbeSafety(unittest.TestCase):
    def test_a_windows_batch_path_that_cmd_expands_is_refused(self):
        with mock.patch.object(common, 'WINDOWS', True):
            for path in ('C:/100%/codex-agrouter.cmd', 'C:/hi!/codex-agrouter.cmd'):
                with self.subTest(path=path):
                    with self.assertRaises(OSError):
                        proberesume.launch_kwargs(path, ['exec'])
            proberesume.launch_kwargs('C:/my repo/codex-agrouter.cmd', ['exec'])


class CodexReviewRound4(unittest.TestCase):
    """set-docs rollback, the marker, names that start with a dash and an escaped dollar sign."""

    def test_a_failed_wrapper_install_puts_claude_args_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            subprocess.run(['git', 'init', '-q'], cwd=repo, check=True)
            (repo / 'AGENTS.md').write_text('x', encoding='utf-8')
            (repo / '.ralphex').mkdir()
            config = ('codex_command = old.sh\nclaude_command = agrouter\n'
                      'claude_args = --doc=old.md -- --x\n')
            (repo / '.ralphex/config').write_text(config, encoding='utf-8')
            (repo / 'old.sh').write_text('# autopilot-wrapper: generated\n', encoding='utf-8')
            args = mock.Mock(docs=['AGENTS.md'], doc_dirs=[], replace_wrapper=False)
            with mock.patch.object(docsconfig.common, 'git_root', return_value=str(repo)), \
                    mock.patch.object(docsconfig, 'regenerate_wrapper',
                                      return_value={'ok': False, 'error': 'boom'}), \
                    self.assertRaises(SystemExit):
                docsconfig.cmd_set_docs(args)
            self.assertEqual((repo / '.ralphex/config').read_text(encoding='utf-8'), config)


class CodexReviewRound5(unittest.TestCase):
    """A failed install puts the wrapper back, set-docs runs one at a time, prose is no marker."""

    def make_repo(self, tmp, config):
        repo = Path(tmp)
        subprocess.run(['git', 'init', '-q'], cwd=repo, check=True)
        (repo / 'AGENTS.md').write_text('x', encoding='utf-8')
        (repo / '.ralphex/scripts').mkdir(parents=True)
        (repo / '.ralphex/config').write_text(config, encoding='utf-8')
        return repo

    def test_a_failed_codex_command_write_puts_the_wrapper_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = 'codex_command = ./.ralphex/scripts/codex-agrouter.sh\n'
            repo = self.make_repo(tmp, config)
            wrapper = repo / '.ralphex/scripts/codex-agrouter.sh'
            old = "# autopilot-wrapper: generated\ndocs=(\n  'old.md'\n)\n"
            wrapper.write_text(old, encoding='utf-8')
            with mock.patch.object(docsconfig, 'ini_set', side_effect=OSError('read-only')), \
                    self.assertRaises(OSError):
                docsconfig.regenerate_wrapper(
                    str(repo), {'path': './.ralphex/scripts/codex-agrouter.sh'}, ['AGENTS.md'], [])
            self.assertEqual(wrapper.read_text(encoding='utf-8'), old)
            self.assertEqual((repo / '.ralphex/config').read_text(encoding='utf-8'), config)

    def test_a_rollback_goes_on_after_one_file_cannot_be_restored(self):
        with tempfile.TemporaryDirectory() as tmp:
            first, second = Path(tmp) / 'a.cmd', Path(tmp) / 'b.py'
            for path in (first, second):
                path.write_bytes(b'old')
            saved = docsconfig.snapshot_files([first, second])
            for path in (first, second):
                path.write_bytes(b'new')
            real_replace = configfile.replace_file

            def replace_file(tmp, path):
                if Path(path).name == first.name:
                    raise PermissionError('read-only')
                return real_replace(tmp, path)

            with mock.patch.object(configfile, 'replace_file', replace_file), \
                    self.assertRaises(OSError) as caught:
                docsconfig.restore_files(saved)
            self.assertIn('a.cmd', str(caught.exception))
            self.assertEqual(second.read_bytes(), b'old')


class CodexReviewRound6(unittest.TestCase):
    """The lock follows the file, install-wrapper takes it, a first write is rolled back."""

    make_repo = CodexReviewRound5.make_repo

    def test_a_partial_first_config_write_is_rolled_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = ('claude_command = /x/agrouter\nclaude_args = --a -- --b\n')
            repo = self.make_repo(tmp, config)
            args = mock.Mock(docs=['AGENTS.md'], doc_dirs=[], replace_wrapper=False)
            real_replace = configfile.replace_file
            calls = []

            def failing(tmp_path, dest):
                if calls:  # only the first replace fails; the rollback replaces whole
                    return real_replace(tmp_path, dest)
                calls.append(dest)
                raise OSError('disk full')

            with mock.patch.object(docsconfig, 'ROUTER', 'agrouter'), \
                    mock.patch.object(configfile, 'replace_file', failing), \
                    self.assertRaises(OSError):
                docsconfig.set_docs(args, str(repo))
            self.assertEqual((repo / '.ralphex/config').read_text(encoding='utf-8'), config)


class CodexReviewRound8(unittest.TestCase):
    """A config link outside Git is locked, a missing link target stays, more line ends, ACLs."""

    make_repo = CodexReviewRound5.make_repo

    @unittest.skipIf(common.WINDOWS, 'POSIX modes')
    def test_an_acl_that_cannot_be_copied_fails_the_write_and_keeps_the_old_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'config'
            path.write_text('old', encoding='utf-8')
            denied = OSError(13, 'denied')
            with mock.patch.object(os, 'listxattr', lambda p: ['system.posix_acl_access'], create=True), \
                    mock.patch.object(os, 'getxattr', lambda p, n: b'acl', create=True), \
                    mock.patch.object(os, 'setxattr', mock.Mock(side_effect=denied), create=True), \
                    mock.patch.object(os, 'removexattr', lambda p, n: None, create=True), \
                    self.assertRaises(OSError):
                configfile.write_atomic(path, 'new')
            self.assertEqual(path.read_text(encoding='utf-8'), 'old')
            self.assertEqual([p.name for p in Path(tmp).iterdir()], ['config'])


if __name__ == '__main__':
    unittest.main()
