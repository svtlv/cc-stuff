"""Autopilot 2: the docs layout of a repository and the context block of planning."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / 'autopilot/skills/autopilot/scripts/autopilot.py'
sys.path.insert(0, str(DRIVER.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_ready  # noqa: E402
from autopilot_driver import common, layout  # noqa: E402
from test_autopilot import python_tool  # noqa: E402

# a runner that records its arguments and ends at once
ARGS_RUNNER = textwrap.dedent('''\
    import json, os, sys
    from pathlib import Path
    args = [a for a in sys.argv[1:] if a != '--no-color']
    if args == ['--version']:
        print('ralphex v1.7.0-windows.4'); sys.exit(0)
    Path(os.environ['FAKE_ARGS']).write_text(json.dumps(args), encoding='utf-8')
    print('--- plan iteration 1 ---')
    sys.exit(0)
''')


class Repo(unittest.TestCase):
    """A fresh git repository and a driver environment without global configs."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.repo = base / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q'], cwd=self.repo, check=True)
        self.env = dict(os.environ, RALPHEX_CONFIG_DIR=str(base / 'no-runner-config'),
                        AGROUTER_CONFIG_DIR=str(base / 'no-router-config'),
                        AUTOPILOT_CONFIG=str(base / 'no-autopilot-config'),
                        AUTOPILOT_STATE_DIR=str(base / 'state'), PYTHONUTF8='1',
                        AUTOPILOT_WAKE='off', **autopilot_ready.NO_SANDBOX_CHECK)
        patcher = unittest.mock.patch.dict(os.environ, {'RALPHEX_CONFIG_DIR': self.env['RALPHEX_CONFIG_DIR']})
        patcher.start()
        self.addCleanup(patcher.stop)

    def write(self, rel, text=''):
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
        return path

    def drive(self, *args, env=None):
        res = subprocess.run([sys.executable, str(DRIVER), *args], cwd=self.repo,
                             env=env or self.env, capture_output=True, text=True,
                             encoding='utf-8', timeout=60)
        self.assertEqual(res.returncode, 0, res.stderr)
        return json.loads(res.stdout.strip().splitlines()[-1])

    def start_plan(self, *flags, args=('--desc', 'add caching'), env_extra=None):
        """Start `plan` with a runner that records its argv; (session.json, runner argv)."""
        autopilot_ready.configs(self.repo)
        base = Path(self.tmp.name)
        fake = base / ('fake-cli.py' if os.name == 'nt' else 'fake-cli')
        fake.write_text(f'#!{sys.executable}\n' + ARGS_RUNNER, encoding='utf-8')
        fake.chmod(0o755)
        fakebin = base / 'bin'
        fakebin.mkdir(exist_ok=True)
        for name in ('claude', 'codex'):
            python_tool(fakebin / name, textwrap.dedent('''\
                import json, sys
                if '--version' in sys.argv:
                    print('cli 0.169.0')
                elif 'auth' in sys.argv:
                    print(json.dumps({'loggedIn': True}))
                '''))
        args_file = base / 'runner-args.json'
        if args_file.exists():  # from an earlier start in the same test
            args_file.unlink()
        env = dict(self.env, AUTOPILOT_CLI=str(fake), AUTOPILOT_NO_ROUTER='1',
                   AUTOPILOT_LAUNCH_METHOD='popen', AUTOPILOT_SLEEP_GUARD='off',
                   AUTOPILOT_BACKOFF='0', AUTOPILOT_CODEX_LOGIN_OK='1',
                   AUTOPILOT_DRIVER_DIR=str(DRIVER.parent), FAKE_ARGS=str(args_file),
                   PATH=str(fakebin) + os.pathsep + os.environ['PATH'])
        for var in ('ORCA_TERMINAL_HANDLE', 'TMUX', 'TMUX_PANE', 'WEZTERM_PANE', 'KITTY_WINDOW_ID',
                    'KITTY_LISTEN_ON', 'ITERM_SESSION_ID', 'CLAUDE_CODE_SESSION_ID',
                    'CODEX_THREAD_ID'):
            env.pop(var, None)
        env.update(env_extra or {})
        start = self.drive('plan', *args, '--max-restarts', '0', *flags, env=env)
        meta = json.loads((Path(start['state_dir']) / 'session.json').read_text(encoding='utf-8'))
        deadline = time.time() + 30
        # the file exists before the runner writes its text: wait for the text
        while time.time() < deadline and not (args_file.exists() and args_file.stat().st_size):
            time.sleep(0.1)
        runner = json.loads(args_file.read_text(encoding='utf-8'))
        state = Path(start['state_dir']) / 'state.json'
        # read_json: on Windows a replace of the file briefly denies access
        while time.time() < deadline and common.read_json(state, {}).get(
                'status') not in ('done', 'failed', 'stopped'):
            time.sleep(0.1)
        # Windows cannot remove the temp folder while the supervisor has its log open
        # and while its runner (or a Git process of it) works: it holds a file of the folder
        while os.name == 'nt' and time.time() < deadline and any(
                pid and common.pid_alive(pid) for pid in (
                    start['supervisor_pid'],
                    (common.read_json(state, {}) or {}).get('child_pid'))):
            time.sleep(0.1)
        return meta, runner


class DocsLayout(Repo):

    def test_custom_plans_dir(self):
        self.write('.ralphex/config', 'plans_dir = plans\n')
        found = layout.detect_layout(str(self.repo))
        self.assertEqual(found['plans_dir_source'], 'config')
        self.assertEqual(found['folders']['plans']['path'], 'plans')
        self.assertEqual(found['folders']['completed']['path'], 'plans/completed')
        self.assertEqual(found['folders']['designs']['path'], 'docs/designs')
        created = self.drive('layout', '--create')['created']
        self.assertIn('plans', created)
        self.assertIn('plans/completed/.gitkeep', created)
        self.assertFalse((self.repo / 'docs/plans').exists())
        # an absolute plans_dir inside the repository reads as a relative path
        self.write('.ralphex/config', f"plans_dir = {(self.repo / 'work/plans').as_posix()}\n")
        self.assertEqual(layout.detect_layout(str(self.repo))['folders']['plans']['path'],
                         'work/plans')


if __name__ == '__main__':
    unittest.main()
