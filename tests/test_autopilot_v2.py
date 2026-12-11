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
from autopilot_driver import common, layout, plancmd  # noqa: E402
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
EMPTY_MISSING = ['docs/designs', 'docs/plans', 'docs/plans/completed', 'docs/backlog',
                 'docs/backlog/README.md']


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

    def test_empty_repository(self):
        found = layout.detect_layout(str(self.repo))
        self.assertEqual({name: f['exists'] for name, f in found['folders'].items()},
                         dict.fromkeys(('designs', 'designs_completed', 'plans', 'completed',
                                        'backlog', 'architecture'), False))
        self.assertEqual(found['folders']['plans']['path'], 'docs/plans')
        self.assertEqual(found['plans_dir_source'], 'default')
        self.assertEqual([name for name, f in found['folders'].items() if f.get('optional')],
                         ['designs_completed', 'architecture'])
        self.assertEqual(found['missing'], EMPTY_MISSING)
        self.assertEqual(found['context_files'], [])
        self.assertEqual(found['problems'], [])
        self.assertFalse(any(found['files'].values()))

    def test_each_folder_is_detected(self):
        for name, path in (('designs', 'docs/designs'),
                           ('designs_completed', 'docs/designs/completed'),
                           ('plans', 'docs/plans'), ('completed', 'docs/plans/completed'),
                           ('backlog', 'docs/backlog'), ('architecture', 'docs/architecture')):
            with self.subTest(folder=name):
                (self.repo / path).mkdir(parents=True)
                found = layout.detect_layout(str(self.repo))
                self.assertTrue(found['folders'][name]['exists'])
                self.assertNotIn(path, found['missing'])
                for optional in ('docs/architecture', 'docs/designs/completed'):  # never missing
                    self.assertNotIn(optional, found['missing'])
        self.assertEqual(layout.detect_layout(str(self.repo))['missing'], ['docs/backlog/README.md'])
        self.write('docs/backlog/README.md', '# Backlog\n')
        found = layout.detect_layout(str(self.repo))
        self.assertEqual(found['missing'], [])
        self.assertTrue(found['files']['docs/backlog/README.md'])

    def test_context_files(self):
        self.assertEqual(layout.detect_layout(str(self.repo))['context_files'], [])
        self.write('AGENTS.md', '# agents\n')
        self.assertEqual(layout.detect_layout(str(self.repo))['context_files'], ['AGENTS.md'])
        self.write('CLAUDE.md', '@AGENTS.md\n')
        self.write('docs/architecture/b-storage.md', '# b\n')
        self.write('docs/architecture/a-overview.md', '# a\n')
        self.write('docs/architecture/diagram.txt', 'not markdown\n')
        found = layout.detect_layout(str(self.repo))
        self.assertEqual(found['context_files'],
                         ['CLAUDE.md', 'AGENTS.md', 'docs/architecture/a-overview.md',
                          'docs/architecture/b-storage.md'])
        self.assertEqual(found['files'], {'CLAUDE.md': True, 'AGENTS.md': True,
                                          'docs/backlog/README.md': False})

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

    def test_create_on_an_empty_repository(self):
        out = self.drive('layout', '--create')
        self.assertEqual(out['missing'], [])
        self.assertEqual(sorted(out['created']), sorted([
            'docs/designs', 'docs/plans', 'docs/plans/completed', 'docs/backlog',
            'docs/backlog/README.md', 'docs/designs/.gitkeep', 'docs/plans/completed/.gitkeep']))
        for folder in ('docs/designs', 'docs/plans', 'docs/plans/completed', 'docs/backlog'):
            self.assertTrue((self.repo / folder).is_dir(), folder)
        # the plans folder holds completed/, so it needs no .gitkeep
        self.assertFalse((self.repo / 'docs/plans/.gitkeep').exists())
        self.assertFalse((self.repo / 'docs/architecture').exists())
        self.assertFalse((self.repo / 'docs/designs/completed').exists())
        readme = (self.repo / 'docs/backlog/README.md').read_text(encoding='utf-8')
        self.assertTrue(readme.startswith('# Backlog navigation\n'))
        for heading in layout.BACKLOG_HEADINGS.values():
            self.assertIn(heading + '\n', readme)
        self.assertIn('`docs/backlog/<YYYYMMDD>-<slug>.md`', readme)
        # a second call changes nothing and keeps the README text
        self.write('docs/backlog/README.md', '# Own navigation\n')
        again = self.drive('layout', '--create')
        self.assertEqual(again['created'], [])
        self.assertEqual((self.repo / 'docs/backlog/README.md').read_text(encoding='utf-8'),
                         '# Own navigation\n')
        # without --create the command only reports
        self.assertNotIn('created', self.drive('layout'))

    def test_create_keeps_existing_folders_and_fills_empty_ones(self):
        self.write('docs/designs/20261201-x.md', '# x\n')
        (self.repo / 'docs/backlog').mkdir(parents=True)
        out = self.drive('layout', '--create')
        self.assertNotIn('docs/designs', out['created'])
        self.assertNotIn('docs/designs/.gitkeep', out['created'])
        self.assertIn('docs/backlog/README.md', out['created'])
        self.assertNotIn('docs/backlog/.gitkeep', out['created'])

    def test_designs_never_go_under_the_plans_folder(self):
        for plans in ('docs', 'docs/designs'):
            with self.subTest(plans_dir=plans):
                self.write('.ralphex/config', f'plans_dir = {plans}\n')
                found = layout.detect_layout(str(self.repo))
                self.assertEqual(len(found['problems']), 1)
                self.assertIn('designs never go under the plans folder', found['problems'][0])
                self.assertFalse([p for p in found['missing'] if p.startswith('docs/designs')])
                out = self.drive('layout', '--create')
                self.assertFalse([p for p in out['created'] if p.startswith('docs/designs')])
                self.assertFalse((self.repo / 'docs/designs').exists())
                self.assertEqual(len(out['problems']), 1)

    def test_outside_a_repository(self):
        with tempfile.TemporaryDirectory() as elsewhere:
            res = subprocess.run([sys.executable, str(DRIVER), 'layout'], cwd=elsewhere,
                                 env=self.env, capture_output=True, text=True, timeout=60)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn('not inside a git repository', res.stdout + res.stderr)

    def test_doctor_reports_the_docs_layout(self):
        self.write('AGENTS.md', '# agents\n')
        env = dict(self.env, AUTOPILOT_NO_ROUTER='1', PATH=os.environ['PATH'])
        found = self.drive('doctor', '--json', env=env)['docs_layout']
        self.assertEqual(found['folders']['designs']['path'], 'docs/designs')
        self.assertEqual(found['context_files'], ['AGENTS.md'])
        self.assertEqual(found['missing'], EMPTY_MISSING)


class PlanContext(Repo):

    def test_context_block_text(self):
        prompt, extra = plancmd.plan_prompt('add caching ', str(self.repo))
        self.assertTrue(prompt.startswith('add caching Autopilot context: Side findings:'), prompt)
        self.assertIn('backlog item in docs/backlog/', prompt)
        self.assertIn('its own new folder from mktemp -d', prompt)
        self.assertEqual(extra, {'context': {'files': [], 'backlog': 'docs/backlog'}})
        self.write('CLAUDE.md')
        self.write('docs/architecture/overview.md')
        prompt, extra = plancmd.plan_prompt('add caching', str(self.repo))
        self.assertIn('before planning, read CLAUDE.md, docs/architecture/overview.md.', prompt)
        self.assertEqual(extra['context']['files'], ['CLAUDE.md', 'docs/architecture/overview.md'])
        # one line: no newline reaches a runner started through a .cmd file on Windows
        self.assertNotIn('\n', prompt)
        self.assertEqual(plancmd.plan_prompt('add caching', str(self.repo), no_context=True),
                         ('add caching', {'context': None}))

    def test_context_block_in_the_runner_argv(self):
        self.write('AGENTS.md', '# agents\n')
        meta, runner = self.start_plan()
        prompt = runner[runner.index('--plan') + 1]
        self.assertTrue(prompt.startswith('add caching Autopilot context: before planning, '
                                          'read AGENTS.md.'), prompt)
        self.assertIn('backlog item in docs/backlog/', prompt)
        self.assertEqual(meta['argv'][meta['argv'].index('--plan') + 1], prompt)
        # the session keeps the user's description as its target
        self.assertEqual(meta['target'], 'add caching')
        self.assertEqual(meta['context'], {'files': ['AGENTS.md'], 'backlog': 'docs/backlog'})

    def test_no_context_keeps_the_description(self):
        self.write('AGENTS.md', '# agents\n')
        meta, runner = self.start_plan('--no-context')
        self.assertEqual(runner[runner.index('--plan') + 1], 'add caching')
        self.assertEqual(meta['target'], 'add caching')
        self.assertIsNone(meta['context'])


if __name__ == '__main__':
    unittest.main()
