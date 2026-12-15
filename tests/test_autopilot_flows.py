"""Autopilot 2: flow state (flow.json), worker claims, step states and the shared state root."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / 'autopilot/skills/autopilot/scripts/autopilot.py'
sys.path.insert(0, str(DRIVER.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_ready  # noqa: E402
from autopilot_driver import changes, flows, layout  # noqa: E402
from test_autopilot_design import COMPLETE  # noqa: E402
from test_autopilot_v2 import Repo  # noqa: E402

GIT_ID = {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t',
          'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@t'}
HOST_VARS = ('CLAUDE_CODE_SESSION_ID', 'CODEX_THREAD_ID', 'ORCA_TERMINAL_HANDLE', 'TMUX_PANE',
             'WEZTERM_PANE', 'KITTY_WINDOW_ID', 'ITERM_SESSION_ID')
DESIGN = 'docs/designs/20261201-digest.md'
# the steps of COMPLETE without dependencies: eight steps that may all start at once
FLAT = re.sub(r'\*\*Depends on:\*\* .*', '**Depends on:** none', COMPLETE)


def git(cwd, *args):
    return subprocess.run(['git', *args], cwd=cwd, check=True, capture_output=True,
                          text=True).stdout.strip()


class FlowRepo(Repo):
    """A committed repository; the driver state lives in a temporary state folder."""

    def setUp(self):
        super().setUp()
        self.state = Path(self.env['AUTOPILOT_STATE_DIR'])
        for var in HOST_VARS:
            self.env.pop(var, None)
        self.env.update(GIT_ID)
        ready = autopilot_ready.environment(os.environ['PATH'])
        self.env.update(ready)
        patcher = unittest.mock.patch.dict(os.environ, {
            'AUTOPILOT_STATE_DIR': str(self.state), **GIT_ID, **ready,
            'AGROUTER_CONFIG_DIR': self.env['AGROUTER_CONFIG_DIR'],
            'AUTOPILOT_CONFIG': self.env['AUTOPILOT_CONFIG']})
        patcher.start()
        self.addCleanup(patcher.stop)
        for var in HOST_VARS:
            os.environ.pop(var, None)  # patch.dict puts them back after the test
        self.write('README.md', 'readme\n')
        autopilot_ready.configs(self.repo)
        git(self.repo, 'add', '.')
        git(self.repo, 'commit', '-qm', 'init')
        self.branch = git(self.repo, 'branch', '--show-current')

    def ap(self, *args, cwd=None, env=None, ok=True):
        """Run the driver; the last JSON line (ok) or (return code, last JSON line)."""
        res = subprocess.run([sys.executable, str(DRIVER), *args], cwd=cwd or self.repo,
                             env=env or self.env, capture_output=True, text=True,
                             encoding='utf-8', timeout=60)
        lines = res.stdout.strip().splitlines()
        out = json.loads(lines[-1]) if lines else None
        if ok:
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            return out
        return res.returncode, out

    def flow_json(self, flow):
        return json.loads((self.state / 'flows' / flow / 'flow.json').read_text(encoding='utf-8'))

    def edit_flow_json(self, flow, **changes):
        path = self.state / 'flows' / flow / 'flow.json'
        info = json.loads(path.read_text(encoding='utf-8'))
        info.update(changes)
        path.write_text(json.dumps(info), encoding='utf-8')

    def approve(self, flow, rel=DESIGN):
        """Record the epic file as approved (what a yes to the design-review question does)."""
        path = self.repo / rel
        return flows.accept_design(flow, {'path': layout.rel(self.repo, path),
                                          'blob': flows.blob_hash(path.read_bytes())}, 'user')

    def design_flow(self, text=COMPLETE, kind='complex'):
        """A flow with a design attached (what `design start` does in Task 8)."""
        path = self.write(DESIGN, text)
        flow = flows.start_flow(kind, 'build the digest platform', str(self.repo))['flow']
        flows.set_design(flow, path, str(self.repo))
        return flow

    def states(self, flow):
        return {sid: s['state'] for sid, s in self.flow_json(flow)['steps'].items()}

    def set_done(self, flow, *ids):
        """Mark steps done as `design merge` does (the command refuses done)."""
        info = self.flow_json(flow)
        for sid in ids:
            info['steps'][sid]['state'] = 'done'
        self.edit_flow_json(flow, steps=info['steps'])


if __name__ == '__main__':
    unittest.main()
