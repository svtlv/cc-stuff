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
import autopilot_ready  # noqa: E402
from autopilot_driver import common, configfile, docsconfig, ini, proberesume  # noqa: E402
from unittest import mock  # noqa: E402
ASSETS = ROOT / 'autopilot/skills/autopilot-setup/assets'

SESSION = '019e1c3a-7b52-7d10-a3c4-5f6e8d9a0b12'
OPTIONS = ['-c', 'model="x y"', '--json']
NEW_ARGV = ['exec', *OPTIONS]
RESUME_ARGV = ['exec', *OPTIONS, 'resume', SESSION, '-']
PROMPT = 'Review the plan: שלום 世界\n'

FAKE_AGROUTER = textwrap.dedent('''\
    import json, sys
    print(json.dumps({'args': sys.argv[1:], 'prompt': sys.stdin.read()}))
    ''')


def fake_agrouter(folder):
    """A fake agrouter that prints its argv and its stdin as one JSON line."""
    folder.mkdir(parents=True, exist_ok=True)
    if os.name == 'nt':
        script = folder / 'agrouter.py'
        script.write_text(FAKE_AGROUTER, encoding='utf-8')
        with (folder / 'agrouter.cmd').open('w', encoding='utf-8', newline='') as handle:
            handle.write(f'@echo off\r\n"{sys.executable}" -X utf8 "{script}" %*\r\n'
                         'exit /b %ERRORLEVEL%\r\n')
        return
    tool = folder / 'agrouter'
    tool.write_text(f'#!{sys.executable}\n' + FAKE_AGROUTER, encoding='utf-8')
    tool.chmod(0o755)


class WrapperArgv(unittest.TestCase):
    """Install a real wrapper in a temporary repository and run it against a fake agrouter."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name) / 'repo with spaces'
        self.repo.mkdir()
        (self.repo / 'AGENTS.md').write_text('document', encoding='utf-8')
        fakebin = Path(tmp.name) / 'bin'
        fake_agrouter(fakebin)
        self.env = dict(os.environ, PATH=str(fakebin) + os.pathsep + os.environ['PATH'],
                        PYTHONUTF8='1')
        self.env.pop('AUTOPILOT_PYTHON', None)

    def install(self, windows):
        cmd = [sys.executable, str(DRIVER), 'install-wrapper', '--force', '--docs', 'AGENTS.md']
        if windows:
            cmd.append('--windows')
        res = subprocess.run(cmd, cwd=self.repo, env=self.env, capture_output=True, text=True,
                             encoding='utf-8', check=True)
        return self.repo / json.loads(res.stdout)['codex_command']

    def run_argv(self, argv, argv_prefix, shell=False):
        res = subprocess.run(argv_prefix + argv, shell=shell, cwd=self.repo, env=self.env,
                             input=PROMPT, capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(res.returncode, 0, res.stderr)
        return json.loads(res.stdout)

    def bash(self, argv):
        return self.run_argv(argv, ['/bin/bash', str(self.install(False))])

    def python(self, argv):
        wrapper = self.install(True).with_suffix('.py')
        return self.run_argv(argv, [sys.executable, str(wrapper)])

    def cmd(self, argv):
        # the real .cmd launcher runs on Windows only; elsewhere its Python payload runs
        if os.name != 'nt':
            return self.python(argv)
        return self.run_argv(argv, [str(self.install(True))], shell=True)

    def expected(self, tail):
        return ['exec', 'codex', f'--doc={os.path.realpath(self.repo / "AGENTS.md")}', '--', *tail]

    def check(self, captured, tail):
        # bash reports the logical path, Python the resolved one (/var against /private/var)
        args = ['--doc=' + os.path.realpath(a[6:]) if a.startswith('--doc=') else a
                for a in captured['args']]
        self.assertEqual(args, self.expected(tail))
        self.assertEqual(captured['prompt'], PROMPT)

    # new session

    @unittest.skipIf(os.name == 'nt', 'POSIX wrapper')
    def test_bash_new_session_argv(self):
        self.check(self.bash(NEW_ARGV), OPTIONS)

    def test_python_new_session_argv(self):
        self.check(self.python(NEW_ARGV), OPTIONS)

    def test_cmd_new_session_argv(self):
        self.check(self.cmd(NEW_ARGV), OPTIONS)

    # resume

    @unittest.skipIf(os.name == 'nt', 'POSIX wrapper')
    def test_bash_resume_argv(self):
        self.check(self.bash(RESUME_ARGV), [*OPTIONS, 'resume', SESSION, '-'])

    def test_python_resume_argv(self):
        self.check(self.python(RESUME_ARGV), [*OPTIONS, 'resume', SESSION, '-'])

    def test_cmd_resume_argv(self):
        self.check(self.cmd(RESUME_ARGV), [*OPTIONS, 'resume', SESSION, '-'])

    # only the leading exec is dropped

    @unittest.skipIf(os.name == 'nt', 'POSIX wrapper')
    def test_bash_drops_only_one_leading_exec(self):
        self.check(self.bash(['exec', 'exec', 'foo']), ['exec', 'foo'])
        self.check(self.bash(['foo', 'exec']), ['foo', 'exec'])

    def test_python_drops_only_one_leading_exec(self):
        self.check(self.python(['exec', 'exec', 'foo']), ['exec', 'foo'])
        self.check(self.python(['foo', 'exec']), ['foo', 'exec'])

    def test_cmd_drops_only_one_leading_exec(self):
        self.check(self.cmd(['exec', 'exec', 'foo']), ['exec', 'foo'])
        self.check(self.cmd(['foo', 'exec']), ['foo', 'exec'])

    # the cmd text itself, checked on every system

    def test_cmd_text_passes_every_argument_to_the_python_payload(self):
        text = self.install_cmd_text()
        launch = [line for line in text.splitlines() if '%~dp0codex-agrouter.py' in line]
        self.assertEqual(len(launch), 3, text)
        for line in launch:
            self.assertTrue(line.endswith('"%~dp0codex-agrouter.py" %*'), line)

    def install_cmd_text(self):
        wrapper = self.install(True)
        self.assertEqual(wrapper.suffix, '.cmd')
        return wrapper.read_text(encoding='utf-8')

    def test_templates_drop_only_the_leading_exec(self):
        sh = (ASSETS / 'codex-agrouter.sh').read_text(encoding='utf-8')
        py = (ASSETS / 'codex-agrouter.py').read_text(encoding='utf-8')
        self.assertIn('-- "$@"', sh)
        self.assertIn("args[:1] == ['exec']", py)
        self.assertIn('args[1:]', py)


class ForwardsArgs(unittest.TestCase):
    """forwards_args: the borderline forms of "passes all arguments" (a heuristic)."""

    def sh(self, body):
        return docsconfig.forwards_args('#!/bin/bash\n' + body + '\n', '.sh')

    def test_shell_forms_that_forward_every_argument(self):
        for body in ('exec agrouter exec codex -- "$@"', 'exec agrouter -- $@',
                     'exec agrouter -- "${@}"', 'exec agrouter -- ${@}',
                     'exec agrouter -- "${@:1}"', 'exec agrouter -- "${@:0}"',
                     'exec agrouter -- "${@:2}"',
                     'args=("$@")\nexec agrouter -- "${args[@]}"',
                     'args=("$@")\nexec agrouter -- "${args[*]}"',
                     'shift\nexec agrouter -- "$@"'):
            with self.subTest(body=body):
                self.assertTrue(self.sh(body))

    def test_shell_forms_that_drop_arguments(self):
        for body in ('exec agrouter exec codex -- -c foo', 'exec agrouter -- "$1"',
                     'exec agrouter -- "$1" "$2"', 'exec agrouter exec codex',
                     'exec agrouter -- "${@:3}"', 'shift 2\nexec agrouter -- "$@"',
                     'exec agrouter -- "$*"',
                     '# forwards "$@" in a comment only\nexec agrouter -- -c foo',
                     'args=("$@")\nexec agrouter -- -c foo'):
            with self.subTest(body=body):
                self.assertFalse(self.sh(body))

    def test_the_generated_template_forwards(self):
        for name in ('codex-agrouter.sh', 'codex-agrouter.py', 'codex-agrouter.cmd'):
            with self.subTest(template=name):
                text = (ASSETS / name).read_text(encoding='utf-8')
                self.assertTrue(docsconfig.forwards_args(text, Path(name).suffix))

    def test_cmd_python_and_powershell_forms(self):
        self.assertTrue(docsconfig.forwards_args('agrouter exec codex -- %*\n', '.cmd'))
        self.assertFalse(docsconfig.forwards_args('agrouter exec codex -- %1\n', '.cmd'))
        for comment in ('rem %* is only in a comment', 'REM %*', '  :: %*'):
            with self.subTest(comment=comment):
                self.assertFalse(docsconfig.forwards_args(
                    f'@echo off\n{comment}\nagrouter exec codex -- %1\n', '.cmd'))
        self.assertTrue(docsconfig.forwards_args('run(["a", "--"] + sys.argv[1:])', '.py'))
        self.assertTrue(docsconfig.forwards_args('run(["a", "--"] + sys.argv[2:])', '.py'))
        self.assertFalse(docsconfig.forwards_args('run(["a", "--", sys.argv[1]])', '.py'))
        self.assertTrue(docsconfig.forwards_args('agrouter exec codex -- @args', '.ps1'))
        self.assertTrue(docsconfig.forwards_args('agrouter exec codex -- $args', '.ps1'))
        self.assertFalse(docsconfig.forwards_args('agrouter exec codex', '.ps1'))


class DoctorWrapper(unittest.TestCase):
    """doctor: an old generated wrapper, and a hand-written one that does not forward."""
    OLD = 'autopilot-wrapper: generated by autopilot-setup; set-docs regenerates it.'
    NEW = f'autopilot-wrapper v{common.WRAPPER_VERSION}: generated by autopilot-setup; ' \
          'set-docs regenerates it.'

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.repo = base / 'repo'
        (self.repo / '.ralphex/scripts').mkdir(parents=True)
        subprocess.run(['git', 'init', '-q'], cwd=self.repo, check=True)
        (self.repo / 'AGENTS.md').write_text('x', encoding='utf-8')
        self.env = dict(os.environ, RALPHEX_CONFIG_DIR=str(base / 'global'),
                        AGROUTER_CONFIG_DIR=str(base / 'global/r'),
                        AUTOPILOT_STATE_DIR=str(base / 'state'), AUTOPILOT_CONFIG='/none',
                        **autopilot_ready.NO_SANDBOX_CHECK)

    def ap(self, *args):
        res = subprocess.run([sys.executable, str(DRIVER), *args], cwd=self.repo, env=self.env,
                             capture_output=True, text=True, encoding='utf-8')
        return json.loads(res.stdout)

    def point_at(self, name, text):
        path = self.repo / '.ralphex/scripts' / name
        path.write_text(text, encoding='utf-8')
        (self.repo / '.ralphex/config').write_text(
            f'codex_command = .ralphex/scripts/{name}\n', encoding='utf-8')
        return f'.ralphex/scripts/{name}'

    def generated(self, marker):
        text = (ASSETS / 'codex-agrouter.sh').read_text(encoding='utf-8')
        return text.replace('__DOCS__', "  'AGENTS.md'").replace('__DOC_DIRS__', '') \
            .replace(self.NEW, marker)

    def lines(self):
        return [x for x in self.ap('doctor', '--json')['setup_incomplete'] if 'Codex wrapper' in x]

    def warnings(self):
        return [x for x in self.ap('doctor', '--json')['warnings'] if 'Codex wrapper' in x]

    def test_an_old_generated_wrapper_gives_the_upgrade_line(self):
        path = self.point_at('codex-agrouter.sh', self.generated(self.OLD))
        found = self.lines()
        self.assertEqual(found, [f'the Codex wrapper {path} is version 1 '
                                 f'(current {common.WRAPPER_VERSION}): run AP upgrade-wrapper'])

    def test_a_current_generated_wrapper_gives_no_line(self):
        self.point_at('codex-agrouter.sh', self.generated(self.NEW))
        self.assertEqual(self.lines(), [])

    def test_the_upgrade_command_clears_the_line(self):
        self.point_at('codex-agrouter.sh', self.generated(self.OLD))
        self.assertEqual(len(self.lines()), 1)
        self.assertTrue(self.ap('upgrade-wrapper')['upgraded'])
        self.assertEqual(self.lines(), [])

    def test_a_hand_written_wrapper_that_forwards_gives_no_warning(self):
        self.point_at('mine.sh', '#!/bin/bash\nexec agrouter exec codex -- "$@"\n')
        self.assertEqual((self.lines(), self.warnings()), ([], []))

    def test_a_hand_written_wrapper_that_does_not_forward_gives_the_warning(self):
        for body in ('exec agrouter exec codex -- -c foo', 'exec agrouter exec codex'):
            with self.subTest(body=body):
                path = self.point_at('mine.sh', f'#!/bin/bash\n{body}\n')
                found = self.warnings()
                self.assertEqual(len(found), 1, found)
                # setup cannot change a hand-written wrapper: it is no setup item
                self.assertEqual(self.lines(), [])
                for part in (path, 'could not be seen to forward all arguments',
                             'exec <options> resume <id> -', 'Codex session resume'):
                    self.assertIn(part, found[0])

    def test_a_cmd_whose_python_file_drops_arguments_gives_the_warning(self):
        (self.repo / '.ralphex/scripts/mine.py').write_text(
            'import subprocess\nsubprocess.run(["agrouter", "exec", "codex"])\n', encoding='utf-8')
        path = self.point_at('mine.cmd', '@echo off\npython "%~dp0mine.py" %*\n')
        found = self.warnings()
        self.assertEqual(len(found), 1, found)
        self.assertIn(path, found[0])
        (self.repo / '.ralphex/scripts/mine.py').write_text(
            'import subprocess, sys\nsubprocess.run(["agrouter", "--"] + sys.argv[1:])\n',
            encoding='utf-8')
        self.assertEqual(self.warnings(), [])

    def test_a_repository_without_a_wrapper_gives_neither_line(self):
        self.assertEqual((self.lines(), self.warnings()), ([], []))
        (self.repo / '.ralphex/config').write_text(
            'codex_command = .ralphex/scripts/missing.sh\n', encoding='utf-8')
        self.assertEqual((self.lines(), self.warnings()), ([], []))

    def test_config_summary_shows_version_and_forwards(self):
        self.point_at('codex-agrouter.sh', self.generated(self.OLD))
        wrapper = self.ap('config-summary')['docs']['wrapper']
        self.assertEqual((wrapper['version'], wrapper['forwards'], wrapper['style']),
                         (1, True, 'autopilot'))
        self.point_at('mine.sh', '#!/bin/bash\nexec agrouter -- -c foo\n')
        wrapper = self.ap('config-summary')['docs']['wrapper']
        self.assertEqual((wrapper['version'], wrapper['forwards'], wrapper['style']),
                         (None, False, 'hand-written'))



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

    def test_the_same_id_is_the_same_session(self):
        self.install()
        code, out = self.ap('probe', 'codex-resume')
        self.assertEqual(code, 0, out)
        self.assertTrue(out['ok'], out)
        self.assertTrue(out['same_session'])
        self.assertEqual(out['first']['session_id'], out['resume']['session_id'])
        self.assertEqual((out['first']['exit_code'], out['resume']['exit_code']), (0, 0))
        self.assertEqual((out['first']['model'], out['first']['effort']), ('gpt-fake', 'high'))
        first, resume = self.log.read_text(encoding='utf-8').splitlines()
        self.assertEqual(first, 'exec --skip-git-repo-check --sandbox read-only')
        self.assertEqual(resume, 'exec --skip-git-repo-check --sandbox read-only resume '
                                 f"{out['first']['session_id']} -")

    def test_the_probe_folder_gets_the_router_config_of_the_repository(self):
        self.install()
        (self.repo / '.agrouter').mkdir()
        (self.repo / '.agrouter/config').write_text('provider-x', encoding='utf-8')
        seen = self.log.with_name('agrouter.log')
        code, out = self.ap('probe', 'codex-resume', env={'FAKE_AGROUTER_LOG': str(seen)})
        self.assertEqual(code, 0, out)
        self.assertEqual(seen.read_text(encoding='utf-8').split(), ['provider-x', 'provider-x'])

    def test_another_id_is_not_the_same_session(self):
        self.install()
        code, out = self.ap('probe', 'codex-resume',
                            env={'FAKE_CODEX_RESUME_ID': '019e0000-0000-7000-8000-000000000002'})
        self.assertEqual(code, 0, out)
        self.assertFalse(out['ok'])  # a resume that opens another session fails the check
        self.assertFalse(out['same_session'])
        self.assertIsNone(out['resume']['error'])

    def test_a_missing_banner_gives_ok_false(self):
        self.install()
        _code, out = self.ap('probe', 'codex-resume', env={'FAKE_CODEX_NO_BANNER': '1'})
        self.assertFalse(out['ok'])
        self.assertFalse(out['same_session'])
        self.assertIsNone(out['resume'])
        self.assertIn('no session id', out['first']['error'])

    def test_an_exit_code_other_than_zero_gives_ok_false_with_the_stderr_tail(self):
        self.install()
        _code, out = self.ap('probe', 'codex-resume', env={'FAKE_CODEX_EXIT': '3'})
        self.assertFalse(out['ok'])
        self.assertEqual(out['first']['exit_code'], 3)
        self.assertIn('session id', out['first']['stderr_tail'])

    def test_a_failed_resume_gives_ok_false_with_the_stderr_tail(self):
        self.install()
        _code, out = self.ap('probe', 'codex-resume', env={'FAKE_CODEX_RESUME_EXIT': '4'})
        self.assertFalse(out['ok'])
        self.assertFalse(out['same_session'])
        self.assertIsNone(out['first']['error'])
        self.assertEqual(out['resume']['exit_code'], 4)
        self.assertEqual(out['resume']['error'], 'exit code 4')
        self.assertIn('session id', out['resume']['stderr_tail'])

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

    def test_a_hand_written_wrapper_needs_the_wrapper_flag(self):
        (self.repo / '.ralphex/scripts').mkdir(parents=True)
        (self.repo / '.ralphex/scripts/mine.sh').write_text(
            '#!/bin/bash\nexec agrouter exec codex -- "$@"\n', encoding='utf-8')
        (self.repo / '.ralphex/config').write_text(
            'codex_command = .ralphex/scripts/mine.sh\n', encoding='utf-8')
        code, out = self.ap('probe', 'codex-resume')
        self.assertEqual(code, 1)
        self.assertIn('is hand-written: pass --wrapper', out['error'])

    def test_a_missing_cli_stops_with_one_clear_line(self):
        self.install()
        (self.bin / 'codex').unlink()
        # keep the real PATH away from a real codex
        env = {'PATH': str(self.bin) + os.pathsep + '/usr/bin' + os.pathsep + '/bin'}
        code, out = self.ap('probe', 'codex-resume', env=env)
        self.assertEqual(code, 1)
        self.assertIn('codex', out['error'])
        self.assertIn('not found on PATH', out['error'])

    def test_no_wrapper_stops_with_one_clear_line(self):
        code, out = self.ap('probe', 'codex-resume')
        self.assertEqual(code, 1)
        self.assertIn('no Codex wrapper is configured', out['error'])

    def test_the_wrapper_flag_names_a_wrapper(self):
        self.install()
        wrapper = next((self.repo / '.ralphex/scripts').glob('codex-agrouter.sh'))
        (self.repo / '.ralphex/config').unlink()
        code, out = self.ap('probe', 'codex-resume', '--wrapper', str(wrapper))
        self.assertEqual(code, 0, out)
        self.assertTrue(out['same_session'])

    def test_report_and_stop_are_rejected_with_exit_code_2(self):
        for flag in ('--report', '--stop'):
            with self.subTest(flag=flag):
                code, out = self.ap('probe', 'codex-resume', flag)
                self.assertEqual(code, 2)
                self.assertIn('host-lifetime', out['error'])

    def test_the_wrapper_flag_is_rejected_for_host_lifetime(self):
        code, out = self.ap('probe', 'host-lifetime', '--wrapper', 'x')
        self.assertEqual(code, 2)
        self.assertIn('codex-resume', out['error'])
        self.assertFalse((Path(self.env['AUTOPILOT_STATE_DIR']) / 'probes').exists())


class ParseWrapperNames(unittest.TestCase):
    """A document name with `$` or quotes survives install-wrapper and parse_wrapper."""
    NAMES = ['Budget$2026.md', 'Guide "v2".md', "it's.md", 'plain.md']

    def roundtrip(self, windows):
        with tempfile.TemporaryDirectory() as tmp:
            cmd = [sys.executable, str(DRIVER), 'install-wrapper', '--docs', *self.NAMES,
                   '--doc-dirs', 'docs "x"']
            if windows:
                cmd.append('--windows')
            res = subprocess.run(cmd, cwd=tmp, capture_output=True, text=True, encoding='utf-8')
            command = json.loads(res.stdout)['codex_command']
            return docsconfig.parse_wrapper(tmp, command)

    def test_a_shell_wrapper_keeps_the_names(self):
        wrapper = self.roundtrip(False)
        self.assertEqual(wrapper['docs'], sorted(self.NAMES))
        self.assertEqual(wrapper['doc_dirs'], ['docs "x"'])

    def test_a_cmd_and_python_pair_keeps_the_names(self):
        wrapper = self.roundtrip(True)
        self.assertEqual(wrapper['docs'], sorted(self.NAMES))
        self.assertEqual(wrapper['doc_dirs'], ['docs "x"'])

    def test_shell_words_reads_quotes_as_bash_does(self):
        self.assertEqual(docsconfig.shell_words(""" 'a "b".md' "old.md" "$root/x" """),
                         ['a "b".md', 'old.md'])


HAND_WRITTEN = '#!/bin/sh\nexec mine "$@"\n'


def hand_written_installs(repo):
    """A hand-written file at every path install-wrapper may write, so a test holds on any host."""
    scripts = Path(repo) / '.ralphex/scripts'
    scripts.mkdir(parents=True, exist_ok=True)
    paths = [scripts / name for name in ('codex-agrouter.sh', 'codex-agrouter.cmd', 'codex-agrouter.py')]
    for path in paths:
        path.write_bytes(HAND_WRITTEN.encode('utf-8'))
    return paths


class UpgradeKeepsHandWrittenFiles(unittest.TestCase):
    """The upgrade of a generated wrapper at a custom path never overwrites a hand-written file."""

    def test_a_hand_written_file_at_the_install_path_is_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / '.ralphex/scripts').mkdir(parents=True)
            generated = (ASSETS / 'codex-agrouter.sh').read_text(encoding='utf-8') \
                .replace('__DOCS__', "  'AGENTS.md'").replace('__DOC_DIRS__', '')
            (repo / 'old.sh').write_text(generated, encoding='utf-8')
            mine = hand_written_installs(repo)
            result = docsconfig.regenerate_wrapper(
                str(repo), {'path': 'old.sh'}, ['AGENTS.md'], [])
            self.assertIn('not overwritten', result['error'])
            for path in mine:
                self.assertEqual(path.read_bytes(), HAND_WRITTEN.encode('utf-8'))

    def test_a_generated_file_at_the_install_path_is_replaced(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / '.ralphex/scripts').mkdir(parents=True)
            old = '# autopilot-wrapper: generated\n'
            (repo / '.ralphex/scripts/codex-agrouter.sh').write_text(old, encoding='utf-8')
            result = docsconfig.regenerate_wrapper(
                str(repo), {'path': '.ralphex/scripts/codex-agrouter.sh'}, ['AGENTS.md'], [])
            self.assertTrue(result['ok'], result)


class ProbeLaunch(unittest.TestCase):
    """The probe starts the file ralphex starts, and a stuck stop never hangs it."""

    def test_a_windows_cmd_wrapper_runs_as_the_cmd(self):
        with mock.patch.object(common, 'WINDOWS', True):
            kwargs = proberesume.launch_kwargs('C:/r/codex-agrouter.cmd', ['exec', 'resume'])
        self.assertEqual(kwargs, {'args': '"C:/r/codex-agrouter.cmd" exec resume', 'shell': True})

    def test_a_windows_cmd_path_with_an_ampersand_is_quoted_and_runs(self):
        with mock.patch.object(common, 'WINDOWS', True):
            for path in ('C:/Research & Development/x.cmd', 'C:/r&d/x.cmd'):
                with self.subTest(path=path):
                    kwargs = proberesume.launch_kwargs(path, ['exec', 'resume'])
                    self.assertEqual(kwargs['args'], f'"{path}" exec resume')
                    self.assertTrue(kwargs['shell'])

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

    def test_parse_wrapper_keeps_the_order_and_repeats_of_the_lists(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            text = (ASSETS / 'codex-agrouter.sh').read_text(encoding='utf-8') \
                .replace('__DOCS__', "  'z.md'\n  'a.md'\n  'z.md'") \
                .replace('__DOC_DIRS__', "  'docs/y'\n  'docs/b'")
            (repo / 'w.sh').write_text(text, encoding='utf-8')
            wrapper = docsconfig.parse_wrapper(str(repo), 'w.sh')
            self.assertEqual(wrapper['docs'], ['z.md', 'a.md', 'z.md'])
            self.assertEqual(wrapper['doc_dirs'], ['docs/y', 'docs/b'])

    def test_a_refused_set_docs_changes_no_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            subprocess.run(['git', 'init', '-q'], cwd=repo, check=True)
            (repo / 'AGENTS.md').write_text('x', encoding='utf-8')
            (repo / '.ralphex/scripts').mkdir(parents=True)
            (repo / 'old.sh').write_text('# autopilot-wrapper: generated\n', encoding='utf-8')
            mine = hand_written_installs(repo)
            config = 'codex_command = old.sh\n'
            (repo / '.ralphex/config').write_text(config, encoding='utf-8')
            env = dict(os.environ, AUTOPILOT_STATE_DIR=str(repo / 'state'),
                       AUTOPILOT_LAUNCH_METHOD='popen')
            res = subprocess.run([sys.executable, str(DRIVER), 'set-docs', '--docs', 'AGENTS.md'],
                                 cwd=repo, capture_output=True, text=True, env=env)
            self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
            self.assertIn('not overwritten', res.stdout)
            self.assertEqual((repo / '.ralphex/config').read_text(encoding='utf-8'), config)
            for path in mine:
                self.assertEqual(path.read_bytes(), HAND_WRITTEN.encode('utf-8'))


class CodexReviewRound3(unittest.TestCase):
    """A hand-written .cmd, a failed installer, and a document name with a parenthesis."""

    def test_a_hand_written_cmd_over_a_generated_py_stays_hand_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            scripts = repo / '.ralphex/scripts'
            scripts.mkdir(parents=True)
            py = (ASSETS / 'codex-agrouter.py').read_text(encoding='utf-8') \
                .replace('autopilot-wrapper v2', 'autopilot-wrapper')
            (scripts / 'codex-agrouter.py').write_text(py, encoding='utf-8')
            mine = scripts / 'codex-agrouter.cmd'
            mine.write_bytes(b'@echo off\r\npython "%~dp0codex-agrouter.py" %*\r\n')
            wrapper = docsconfig.parse_wrapper(str(repo), '.ralphex/scripts/codex-agrouter.cmd')
            self.assertEqual(wrapper['style'], 'hand-written')
            self.assertIsNone(wrapper['version'])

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

    def test_a_failed_installer_leaves_claude_args_as_they_were(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            subprocess.run(['git', 'init', '-q'], cwd=repo, check=True)
            (repo / 'AGENTS.md').write_text('x', encoding='utf-8')
            (repo / 'NEW.md').write_text('x', encoding='utf-8')
            scripts = repo / '.ralphex/scripts'
            scripts.mkdir(parents=True)
            sh = (ASSETS / 'codex-agrouter.sh').read_text(encoding='utf-8') \
                .replace('__DOCS__', "  'AGENTS.md'").replace('__DOC_DIRS__', '')
            (scripts / 'codex-agrouter.sh').write_text(sh, encoding='utf-8')
            config = ('codex_command = .ralphex/scripts/codex-agrouter.sh\n'
                      'claude_command = agrouter\n'
                      'claude_args = --model x --doc=AGENTS.md -- --tail\n')
            (repo / '.ralphex/config').write_text(config, encoding='utf-8')
            env = dict(os.environ, AUTOPILOT_STATE_DIR=str(repo / 'state'),
                       RALPHEX_CONFIG_DIR=str(repo / 'global'), AUTOPILOT_CONFIG='/none',
                       AUTOPILOT_LAUNCH_METHOD='popen')
            bad = {'ok': False, 'error': 'disk full'}
            with mock.patch.object(docsconfig, 'regenerate_wrapper', return_value=bad), \
                    mock.patch.object(docsconfig.common, 'git_root', return_value=str(repo)), \
                    mock.patch.dict(os.environ, env), \
                    mock.patch.object(docsconfig, 'ROUTER', 'agrouter'), \
                    self.assertRaises(SystemExit):
                docsconfig.cmd_set_docs(mock.Mock(docs=['NEW.md'], doc_dirs=[], replace_wrapper=False))
            self.assertEqual((repo / '.ralphex/config').read_text(encoding='utf-8'), config)

    def test_parse_wrapper_reads_a_double_quoted_name_with_a_parenthesis(self):
        self.assertEqual(docsconfig.shell_words('"Guide (v2).md" "README.md" "a\\"b.md"'),
                         ['Guide (v2).md', 'README.md', 'a"b.md'])
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            text = (ASSETS / 'codex-agrouter.sh').read_text(encoding='utf-8') \
                .replace('__DOCS__', '  "Guide (v2).md" "README.md"').replace('__DOC_DIRS__', '')
            (repo / 'w.sh').write_text(text, encoding='utf-8')
            wrapper = docsconfig.parse_wrapper(str(repo), 'w.sh')
            self.assertEqual(wrapper['docs'], ['Guide (v2).md', 'README.md'])


class ProbeSafety(unittest.TestCase):
    def test_the_session_id_must_be_a_uuid(self):
        self.assertEqual(proberesume.read_banner(f'session id: {SESSION}\n')['session_id'], SESSION)
        for bad in ('session id: x & calc', 'session id: abc', 'session id: ' + SESSION + ' & dir'):
            with self.subTest(bad=bad):
                self.assertIsNone(proberesume.read_banner(bad)['session_id'])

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

    def test_a_script_that_only_names_the_wrapper_path_is_hand_written(self):
        text = '#!/bin/sh\nexec tools/autopilot-wrapper "$@"\n'
        self.assertFalse(common.is_generated_wrapper(text))
        self.assertIsNone(common.wrapper_version(text))
        self.assertFalse(common.is_generated_wrapper('# calls tools/autopilot-wrapper\n'))
        self.assertTrue(common.is_generated_wrapper('#!/bin/sh\n# autopilot-wrapper: x\n'))
        self.assertTrue(common.is_generated_wrapper('@echo off\r\nREM autopilot-wrapper v2: x\r\n'))

    def test_a_name_that_starts_with_a_dash_survives_regeneration(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / '.ralphex/scripts').mkdir(parents=True)
            old = '# autopilot-wrapper: generated\n'
            (repo / '.ralphex/scripts/codex-agrouter.sh').write_text(old, encoding='utf-8')
            result = docsconfig.regenerate_wrapper(
                str(repo), {'path': '.ralphex/scripts/codex-agrouter.sh'},
                ['-notes.md', '--force', 'b.md'], ['-dir'])
            self.assertTrue(result['ok'], result)
            wrapper = docsconfig.parse_wrapper(str(repo), result['codex_command'])
            self.assertEqual(wrapper['docs'], ['-notes.md', '--force', 'b.md'])
            self.assertEqual(wrapper['doc_dirs'], ['-dir'])

    def test_an_escaped_dollar_sign_is_part_of_the_name(self):
        self.assertEqual(docsconfig.shell_words(' "Budget\\$2026.md" "a\\`b.md" "$root/x" "`pwd`" '),
                         ['Budget$2026.md', 'a`b.md'])


class CodexReviewRound5(unittest.TestCase):
    """A failed install puts the wrapper back, set-docs runs one at a time, prose is no marker."""

    def make_repo(self, tmp, config):
        repo = Path(tmp)
        subprocess.run(['git', 'init', '-q'], cwd=repo, check=True)
        (repo / 'AGENTS.md').write_text('x', encoding='utf-8')
        (repo / '.ralphex/scripts').mkdir(parents=True)
        (repo / '.ralphex/config').write_text(config, encoding='utf-8')
        return repo

    def test_a_failed_install_after_the_write_puts_the_wrapper_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = self.make_repo(tmp, 'codex_command = .ralphex/scripts/codex-agrouter.sh\n')
            wrapper = repo / '.ralphex/scripts/codex-agrouter.sh'
            old = "# autopilot-wrapper: generated\ndocs=(\n  'old.md'\n)\n"
            wrapper.write_text(old, encoding='utf-8')
            wrapper.chmod(0o640)
            real_run = subprocess.run

            def run_and_fail(argv, **kwargs):
                real_run(argv, **kwargs)  # the installer writes the new wrapper ...
                return subprocess.CompletedProcess(argv, 1, '{"error": "chmod failed"}', '')

            with mock.patch.object(docsconfig.subprocess, 'run', side_effect=run_and_fail):
                result = docsconfig.regenerate_wrapper(
                    str(repo), {'path': '.ralphex/scripts/codex-agrouter.sh'}, ['AGENTS.md'], [])
            self.assertFalse(result.get('ok'))
            self.assertEqual(wrapper.read_text(encoding='utf-8'), old)
            if not common.WINDOWS:  # Windows keeps no POSIX mode bits
                self.assertEqual(wrapper.stat().st_mode & 0o777, 0o640)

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

    def test_a_new_wrapper_file_is_removed_after_a_failed_install(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = self.make_repo(tmp, 'codex_command = .ralphex/scripts/codex-agrouter.cmd\n')
            real_run = subprocess.run

            def run_and_fail(argv, **kwargs):
                real_run(argv, **kwargs)
                return subprocess.CompletedProcess(argv, 1, '', 'boom')

            with mock.patch.object(docsconfig.subprocess, 'run', side_effect=run_and_fail):
                result = docsconfig.regenerate_wrapper(
                    str(repo), {'path': '.ralphex/scripts/codex-agrouter.sh'}, [], [])
            self.assertFalse(result.get('ok'))
            self.assertEqual(sorted(p.name for p in (repo / '.ralphex/scripts').iterdir()), [])

    def test_a_rollback_skips_a_file_that_did_not_change_and_restores_the_rest(self):
        with tempfile.TemporaryDirectory() as tmp:
            first, second, third = (Path(tmp) / n for n in ('a.cmd', 'b.py', 'c.sh'))
            for path in (first, second, third):
                path.write_bytes(b'old')
            saved = docsconfig.snapshot_files([first, second, third])
            third.write_bytes(b'new')  # only the file that the install wrote changed
            real_write = Path.write_bytes

            def write_bytes(path, data):
                if Path(path).name == first.name:
                    raise PermissionError('read-only')  # an unused wrapper must not be written
                return real_write(path, data)

            with mock.patch.object(Path, 'write_bytes', write_bytes):
                docsconfig.restore_files(saved)
            self.assertEqual(third.read_bytes(), b'old')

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

    def test_config_set_waits_for_the_config_lock_in_the_repository(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = self.make_repo(tmp, 'claude_command = x\n')
            args = mock.Mock(file=str(repo / '.ralphex/config'), key='k', value='v', section=None,
                             comment=None, value_stdin=False, private=False)
            with mock.patch.object(common, 'git_root', return_value=str(repo)), \
                    docsconfig.config_lock(str(repo)), \
                    mock.patch.object(common, 'LOCK_WAIT_S', 0.1), \
                    self.assertRaises(SystemExit):
                ini.cmd_config_set(args)
            self.assertNotIn('k = v', (repo / '.ralphex/config').read_text(encoding='utf-8'))
            with mock.patch.object(common, 'git_root', return_value=str(repo)), \
                    mock.patch.object(ini, 'emit'):
                ini.cmd_config_set(args)  # the lock is free again
            self.assertIn('k = v', (repo / '.ralphex/config').read_text(encoding='utf-8'))

    def test_set_docs_holds_one_lock_so_a_second_call_waits(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = self.make_repo(tmp, 'claude_command = x\n')
            args = mock.Mock(docs=['AGENTS.md'], doc_dirs=[], replace_wrapper=False)
            with mock.patch.object(docsconfig.common, 'git_root', return_value=str(repo)), \
                    docsconfig.config_lock(str(repo)), \
                    mock.patch.object(common, 'LOCK_WAIT_S', 0.1), \
                    self.assertRaises(SystemExit):
                docsconfig.cmd_set_docs(args)
            with mock.patch.object(docsconfig.common, 'git_root', return_value=str(repo)):
                docsconfig.cmd_set_docs(args)  # the lock is free again

    def test_a_comment_that_starts_with_the_marker_name_is_not_a_marker(self):
        for text in ('# autopilot-wrapper is installed separately\n',
                     '#!/bin/sh\n# autopilot-wrapper lives in tools/\n',
                     'rem autopilot-wrapper vX: no\n'):
            with self.subTest(text=text):
                self.assertFalse(common.is_generated_wrapper(text))
        self.assertTrue(common.is_generated_wrapper('# autopilot-wrapper\n'))
        self.assertEqual(common.wrapper_version('# autopilot-wrapper v3: x\n'), 3)


class CodexReviewRound6(unittest.TestCase):
    """The lock follows the file, install-wrapper takes it, a first write is rolled back."""

    make_repo = CodexReviewRound5.make_repo

    def test_config_set_from_another_folder_still_takes_the_repository_lock(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as elsewhere:
            repo = self.make_repo(tmp, 'claude_command = x\n')
            args = mock.Mock(file=str(repo / '.ralphex/config'), key='k', value='v', section=None,
                             comment=None, value_stdin=False, private=False)
            old = os.getcwd()
            os.chdir(elsewhere)  # not a repository: git_root() of the cwd is None
            try:
                with docsconfig.config_lock(str(repo)), \
                        mock.patch.object(common, 'LOCK_WAIT_S', 0.1), \
                        self.assertRaises(SystemExit):
                    ini.cmd_config_set(args)
            finally:
                os.chdir(old)
            self.assertNotIn('k = v', (repo / '.ralphex/config').read_text(encoding='utf-8'))

    def test_install_wrapper_waits_for_the_config_lock(self):
        from autopilot_driver import templates
        with tempfile.TemporaryDirectory() as tmp:
            repo = self.make_repo(tmp, 'claude_command = x\n')
            args = mock.Mock(docs=[], doc_dirs=[], force=True, windows=False)
            # Windows gets the .cmd and .py pair instead of the .sh file
            wrapper = repo / '.ralphex/scripts' / ('codex-agrouter.cmd' if os.name == 'nt'
                                                   else 'codex-agrouter.sh')
            old = os.getcwd()
            os.chdir(repo)
            try:
                with docsconfig.config_lock(str(repo)), \
                        mock.patch.object(common, 'LOCK_WAIT_S', 0.1), \
                        mock.patch.dict(os.environ, {}, clear=False), \
                        mock.patch.object(common, 'emit') as emitted, \
                        self.assertRaises(SystemExit):
                    os.environ.pop(ini.LOCK_HELD_ENV, None)
                    templates.cmd_install_wrapper(args)
                self.assertIn('is still locked', emitted.call_args[0][0]['error'])
                self.assertFalse(wrapper.exists())
                with mock.patch.object(templates, 'emit'):
                    templates.cmd_install_wrapper(args)  # the lock is free again
            finally:
                os.chdir(old)
            self.assertTrue(wrapper.exists())

    def test_set_docs_does_not_deadlock_on_its_own_install_wrapper(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = self.make_repo(tmp, 'codex_command = .ralphex/scripts/codex-agrouter.sh\n')
            (repo / '.ralphex/scripts/codex-agrouter.sh').write_text(
                "# autopilot-wrapper v1: generated\ndocs=(\n  'AGENTS.md'\n)\n", encoding='utf-8')
            args = mock.Mock(docs=['AGENTS.md'], doc_dirs=[], replace_wrapper=False)
            with mock.patch.object(common, 'git_root', return_value=str(repo)), \
                    mock.patch.object(common, 'LOCK_WAIT_S', 5), \
                    mock.patch.object(docsconfig, 'emit') as emitted:
                docsconfig.cmd_set_docs(args)
            self.assertTrue(emitted.call_args[0][0]['wrapper']['ok'])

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

    def test_a_document_name_that_looks_like_an_array_does_not_empty_doc_dirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            wrapper = repo / 'w.sh'
            wrapper.write_text("# autopilot-wrapper v1: generated\ndocs=(\n  'Notes doc_dirs=().md'\n)\n"
                               "doc_dirs=(\n  'docs/x'\n)\n", encoding='utf-8')
            parsed = docsconfig.parse_wrapper(str(repo), 'w.sh')
            self.assertEqual(parsed['docs'], ['Notes doc_dirs=().md'])
            self.assertEqual(parsed['doc_dirs'], ['docs/x'])


class CodexReviewRound7(unittest.TestCase):
    """config-init takes the lock, a config write is atomic, a name has no line break."""

    make_repo = CodexReviewRound5.make_repo

    def test_config_init_waits_for_the_config_lock(self):
        from autopilot_driver import templates
        with tempfile.TemporaryDirectory() as tmp:
            repo = self.make_repo(tmp, 'claude_command = x\n')
            args = mock.Mock(tool='ralphex', dest=str(repo / '.ralphex/config'), force=True, merge=False)
            with docsconfig.config_lock(str(repo)), \
                    mock.patch.object(common, 'LOCK_WAIT_S', 0.1), \
                    mock.patch.dict(os.environ, {}, clear=False), \
                    self.assertRaises(SystemExit):
                os.environ.pop(ini.LOCK_HELD_ENV, None)
                templates.cmd_config_init(args)
            self.assertEqual((repo / '.ralphex/config').read_text(encoding='utf-8'), 'claude_command = x\n')

    def test_a_write_that_fails_twice_keeps_the_config_whole(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = self.make_repo(tmp, 'claude_command = agrouter\nclaude_args = a -- b\n')
            config = (repo / '.ralphex/config').read_text(encoding='utf-8')
            args = mock.Mock(docs=['AGENTS.md'], doc_dirs=[], replace_wrapper=False)
            with mock.patch.object(docsconfig, 'ROUTER', 'agrouter'), \
                    mock.patch.object(configfile, 'replace_file', side_effect=OSError('disk full')), \
                    self.assertRaises(OSError):
                docsconfig.set_docs(args, str(repo))
            self.assertEqual((repo / '.ralphex/config').read_text(encoding='utf-8'), config)
            self.assertEqual([p.name for p in (repo / '.ralphex').iterdir()], ['config', 'scripts'])

    def test_a_document_name_with_a_line_break_is_refused(self):
        from autopilot_driver import templates
        with tempfile.TemporaryDirectory() as tmp:
            repo = self.make_repo(tmp, 'codex_command = .ralphex/scripts/codex-agrouter.sh\n')
            name = 'a\ndoc_dirs=()\n.md'  # Windows cannot create this file: the check is mocked
            args = mock.Mock(docs=[name], doc_dirs=[], replace_wrapper=False)
            with mock.patch.object(Path, 'is_file', return_value=True), \
                    self.assertRaises(SystemExit):
                docsconfig.set_docs(args, str(repo))
            old = os.getcwd()
            os.chdir(repo)
            try:
                with self.assertRaises(SystemExit):
                    templates.write_wrapper(mock.Mock(docs=[name], doc_dirs=[], force=True, windows=False))
            finally:
                os.chdir(old)
            self.assertFalse((repo / '.ralphex/scripts/codex-agrouter.sh').exists())

    def test_a_name_found_in_a_doc_dir_with_a_line_break_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = self.make_repo(tmp, 'claude_command = agrouter\nclaude_args = a -- b\n')
            (repo / 'docs').mkdir()
            config = (repo / '.ralphex/config').read_text(encoding='utf-8')
            args = mock.Mock(docs=[], doc_dirs=['docs'], replace_wrapper=False)
            found = [repo / 'docs' / 'x\nclaude_args=y.md']
            with mock.patch.object(docsconfig, 'ROUTER', 'agrouter'), \
                    mock.patch.object(Path, 'glob', return_value=found), \
                    self.assertRaises(SystemExit):
                docsconfig.set_docs(args, str(repo))
            self.assertEqual((repo / '.ralphex/config').read_text(encoding='utf-8'), config)


class AtomicWrite(unittest.TestCase):
    """write_atomic keeps a link, a private mode and an old file when a write fails."""

    @unittest.skipIf(common.WINDOWS, 'a link needs a privilege on Windows')
    def test_a_symbolic_link_stays_a_link(self):
        with tempfile.TemporaryDirectory() as tmp:
            real = Path(tmp) / 'real'
            real.write_text('old', encoding='utf-8')
            link = Path(tmp) / 'link'
            link.symlink_to(real)
            configfile.write_atomic(link, 'new')
            self.assertTrue(link.is_symlink())
            self.assertEqual(real.read_text(encoding='utf-8'), 'new')

    @unittest.skipIf(common.WINDOWS, 'POSIX modes')
    def test_the_temporary_file_is_never_wider_than_the_old_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'config'
            path.write_text('old', encoding='utf-8')
            path.chmod(0o600)
            modes = []
            real_replace = configfile.replace_file
            def spy(tmp_path, dest):
                modes.append(os.stat(tmp_path).st_mode & 0o777)
                real_replace(tmp_path, dest)
            with mock.patch.object(configfile, 'replace_file', spy):
                configfile.write_atomic(path, 'new')
            self.assertEqual(modes, [0o600])
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)

    def test_a_failed_wrapper_install_keeps_the_old_wrapper(self):
        from autopilot_driver import templates
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / '.ralphex/scripts'
            dest.mkdir(parents=True)
            wrapper = dest / 'codex-agrouter.sh'
            wrapper.write_text('old wrapper', encoding='utf-8')
            old = os.getcwd()
            os.chdir(tmp)
            try:
                with mock.patch.object(configfile, 'replace_file', side_effect=OSError('disk full')), \
                        self.assertRaises(OSError):
                    templates.write_wrapper(mock.Mock(docs=[], doc_dirs=[], force=True, windows=False))
            finally:
                os.chdir(old)
            self.assertEqual(wrapper.read_text(encoding='utf-8'), 'old wrapper')
            self.assertEqual([p.name for p in dest.iterdir()], ['codex-agrouter.sh'])

    def test_a_wrapper_keeps_its_line_ends(self):
        from autopilot_driver import templates
        with tempfile.TemporaryDirectory() as tmp:
            old = os.getcwd()
            os.chdir(tmp)
            try:
                templates.write_wrapper(mock.Mock(docs=[], doc_dirs=[], force=True, windows=True))
            finally:
                os.chdir(old)
            cmd = (Path(tmp) / '.ralphex/scripts/codex-agrouter.cmd').read_bytes()
            self.assertIn(b'\r\n', cmd)
            self.assertNotIn(b'\r\r', cmd)
            self.assertNotIn(b'\r', (Path(tmp) / '.ralphex/scripts/codex-agrouter.py').read_bytes())


class CodexReviewRound8(unittest.TestCase):
    """A config link outside Git is locked, a missing link target stays, more line ends, ACLs."""

    make_repo = CodexReviewRound5.make_repo

    @unittest.skipIf(common.WINDOWS, 'a link needs a privilege on Windows')
    def test_a_config_link_that_points_outside_git_still_takes_the_lock(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as outside:
            repo = self.make_repo(tmp, 'claude_command = x\n')
            target = Path(outside) / 'config'
            target.write_text('claude_command = x\n', encoding='utf-8')
            (repo / '.ralphex/config').unlink()
            (repo / '.ralphex/config').symlink_to(target)
            args = mock.Mock(file=str(repo / '.ralphex/config'), key='k', value='v', section=None,
                             comment=None, value_stdin=False, private=False)
            with docsconfig.config_lock(str(repo)), \
                    mock.patch.object(common, 'LOCK_WAIT_S', 0.1), \
                    self.assertRaises(SystemExit):
                ini.cmd_config_set(args)
            self.assertNotIn('k = v', target.read_text(encoding='utf-8'))

    @unittest.skipIf(common.WINDOWS, 'a link needs a privilege on Windows')
    def test_a_rollback_keeps_a_config_link_whose_target_is_missing(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as outside:
            repo = self.make_repo(tmp, 'x = y\n')
            link = repo / '.ralphex/config'
            link.unlink()
            link.symlink_to(Path(outside) / 'config')
            configfile.write_atomic(link, 'claude_args = new\n')  # set-docs wrote the first config
            docsconfig.restore_config(link, None, 'new')
            self.assertTrue(link.is_symlink())
            self.assertFalse((Path(outside) / 'config').exists())

    def test_every_line_end_of_the_ini_reader_is_a_line_break(self):
        for char in ('\n', '\r', '\x0b', '\x0c', '\x1c', '\x1d', '\x1e', '\x85', '\u2028', '\u2029'):
            self.assertTrue(ini.LINE_BREAK.search('a' + char + 'b'), repr(char))
            self.assertEqual(len(('a' + char + 'b').splitlines()), 2, repr(char))
        self.assertIsNone(ini.LINE_BREAK.search('a b\t.md'))

    def test_a_document_name_with_a_unicode_line_separator_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = self.make_repo(tmp, 'claude_command = agrouter\nclaude_args = a -- b\n')
            args = mock.Mock(docs=['a\u2028b.md'], doc_dirs=[], replace_wrapper=False)
            with mock.patch.object(Path, 'is_file', return_value=True), \
                    self.assertRaises(SystemExit):
                docsconfig.set_docs(args, str(repo))

    @unittest.skipIf(common.WINDOWS, 'POSIX modes')
    def test_the_acl_of_the_old_file_is_copied_and_an_inherited_one_removed(self):
        calls = []
        names = {'old': ['system.posix_acl_access'], 'new': ['system.posix_acl_default', 'user.x']}

        def lister(path):
            return names['old' if str(path) == 'old' else 'new']
        with mock.patch.object(os, 'listxattr', lister, create=True), \
                mock.patch.object(os, 'getxattr', lambda p, n: b'acl', create=True), \
                mock.patch.object(os, 'setxattr', lambda p, n, v: calls.append(('set', p, n)), create=True), \
                mock.patch.object(os, 'removexattr', lambda p, n: calls.append(('rm', p, n)), create=True), \
                mock.patch.object(configfile.shutil, 'copymode') as copymode:
            configfile.copy_access('old', 'new')
        self.assertEqual(sorted(calls), [('rm', 'new', 'system.posix_acl_default'),
                                         ('set', 'new', 'system.posix_acl_access')])
        copymode.assert_called_once_with('old', 'new')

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
