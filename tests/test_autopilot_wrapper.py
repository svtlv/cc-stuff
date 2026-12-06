"""The generated Codex wrappers carry a new-session and a resume argv through to agrouter."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / 'autopilot/skills/autopilot/scripts/autopilot.py'
sys.path.insert(0, str(DRIVER.parent))
from autopilot_driver import common, docsconfig  # noqa: E402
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
                        AUTOPILOT_STATE_DIR=str(base / 'state'), AUTOPILOT_CONFIG='/none')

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


if __name__ == '__main__':
    unittest.main()
