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


if __name__ == '__main__':
    unittest.main()
