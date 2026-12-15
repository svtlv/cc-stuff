"""Story 7: `AP probe account-resume` with a fake CLI and fake profile folders.

No test starts a real `claude` or `codex`, and none reads or writes a real profile or login. The
fake is a Python file, so it also starts on Windows.
"""
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)
import temp_home  # noqa: E402,F401  (no test reads the real home folder)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
from autopilot_driver import cli, probeaccount  # noqa: E402

# it keeps a session as a file of its profile folder, as the real CLIs do, and logs each call
FAKE = r'''
import json, os, re, sys, time, uuid
from pathlib import Path

argv = sys.argv[1:]
codex = argv[:1] == ['exec']
variable, standard = ('CODEX_HOME', '.codex') if codex else ('CLAUDE_CONFIG_DIR', '.claude')
home = Path(os.environ.get(variable) or os.path.expanduser(os.path.join('~', standard)))
with open(os.environ['FAKE_LOG'], 'a', encoding='utf-8') as log:
    log.write(json.dumps({
        'argv': argv, 'cwd': os.getcwd(), 'prompt': sys.stdin.read(),
        'claude': os.environ.get('CLAUDE_CONFIG_DIR'), 'codex': os.environ.get('CODEX_HOME'),
        'host': os.environ.get('CLAUDECODE')}) + '\n')
time.sleep(float(os.environ.get('FAKE_SLEEP', '0')))
old = None
if codex and 'resume' in argv:
    old = argv[-2]
elif '--resume' in argv:
    old = argv[argv.index('--resume') + 1]


def fail(result, stderr):
    sys.stderr.write(stderr + '\n')
    if not codex:
        print(json.dumps({'type': 'result', 'is_error': True, 'result': result}))
    sys.exit(1)


if os.environ.get('FAKE_FAIL'):
    fail('Not logged in - Please run /login', 'token=sk-secret-value')
if os.environ.get('FAKE_UNKNOWN'):
    fail('boom token=sk-secret-value', 'token=sk-secret-value')
if old:
    if not list(home.rglob(f'*{old}.jsonl')):
        fail('', f'No conversation found with session ID: {old}')
    session = os.environ.get('FAKE_RESUME_ID') or old
else:
    session = str(uuid.uuid4())
    if codex:
        path = home / 'sessions/2026/12/08' / f'rollout-2026-12-08T00-00-00-{session}.jsonl'
        record = {'type': 'session_meta', 'payload': {'id': session, 'cwd': os.getcwd()}}
    else:
        path = home / 'projects' / re.sub(r'[^A-Za-z0-9]', '-', os.getcwd()) / f'{session}.jsonl'
        record = {'type': 'user', 'cwd': os.getcwd()}
    if not os.environ.get('FAKE_NO_FILE'):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record) + '\n', encoding='utf-8')
session = os.environ.get('FAKE_PRINT_ID') or session
if codex:
    sys.stderr.write(f'OpenAI Codex v0\nsession id: {session}\n')
    print('ready')
else:
    result = {'type': 'result', 'is_error': bool(os.environ.get('FAKE_IS_ERROR')),
              'session_id': session, 'result': 'ready'}
    if os.environ.get('FAKE_VERBOSE'):
        result = [{'type': 'system', 'session_id': session}, result]
    print(json.dumps(result))
'''


class Probe(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name).resolve()
        self.home, self.a, self.b = self.tmp / 'home', self.tmp / 'a', self.tmp / 'b'
        for folder in (self.home, self.a, self.b):
            folder.mkdir()
        self.log = self.tmp / 'calls.log'
        self.fake = self.tmp / 'fake_cli.py'
        self.fake.write_text(FAKE, encoding='utf-8')
        self.environ(HOME=str(self.home), USERPROFILE=str(self.home), CLAUDECODE='1',
                     AUTOPILOT_STATE_DIR=str(self.tmp / 'state'), FAKE_LOG=str(self.log))

    def environ(self, **values):
        patch = mock.patch.dict(os.environ, values)
        patch.start()
        self.addCleanup(patch.stop)

    def run_probe(self, *argv, found=True, name='account-resume'):
        """(exit code, the printed JSON). With `found`, the lookup gives the fake CLI."""
        args = cli.build_parser().parse_args(['probe', name, *map(str, argv)])
        lookup = mock.patch.object(probeaccount.toolcheck, 'lookup',
                                   return_value=(str(self.fake), False))
        out, code = io.StringIO(), 0
        with contextlib.redirect_stdout(out), lookup if found else contextlib.nullcontext():
            try:
                args.fn(args)
            except SystemExit as exc:
                code = exc.code
        return code, json.loads(out.getvalue())

    def calls(self):
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text(encoding='utf-8').splitlines()]

    def between(self, *more, **kwargs):
        return self.run_probe('--from', self.a, '--to', self.b, *more, **kwargs)

    def test_a_text_that_is_no_session_id_reaches_no_command_line(self):
        self.environ(FAKE_PRINT_ID='--dangerously-skip-permissions')
        for name in ('claude', 'codex'):
            with self.subTest(cli=name):
                _code, out = self.between('--cli', name)
                self.assertEqual(out['error'], 'the first call: no session id in the output')
                self.assertIsNone(out['session_id'])
        self.assertEqual(len(self.calls()), 2)  # no resume call

    @unittest.skipIf(os.name == 'nt', 'the fake CLI on PATH is a POSIX script')
    def test_the_cli_comes_from_path(self):
        tools = self.tmp / 'bin'
        tools.mkdir()
        self.program(tools)
        self.environ(PATH=str(tools))  # no real CLI can answer
        with mock.patch.object(probeaccount.common, 'git_root', return_value=None):
            _code, out = self.between(found=False)
        self.assertTrue(out['ok'], out)

    def program(self, folder):
        program = folder / 'claude'
        program.write_text(f'#!{sys.executable}\n{FAKE}', encoding='utf-8')
        program.chmod(0o755)

    def test_wrong_arguments_stop_with_exit_code_2(self):
        for argv, part in ((['--from', self.a], '--to'),
                           (['--from', self.a, '--to', self.tmp / 'none'], 'does not exist'),
                           (['--from', self.a, '--to', self.b, '--report'], 'other probes'),
                           (['--from', self.a, '--to', self.b, '--wrapper', 'w'], 'other probes')):
            with self.subTest(argv=argv):
                code, out = self.run_probe(*argv)
                self.assertEqual(code, 2, out)
                self.assertIn(part, out['error'])
        for name in ('host-lifetime', 'codex-resume'):
            with self.subTest(probe=name):
                for argv in (['--cli', 'codex'], ['--from', self.a], ['--to', self.b]):
                    code, out = self.run_probe(*argv, name=name)
                    self.assertEqual(code, 2, out)
                    self.assertIn('account-resume', out['error'])
        self.assertFalse((self.tmp / 'none').exists())
        self.assertEqual(self.calls(), [])


if __name__ == '__main__':
    unittest.main()
