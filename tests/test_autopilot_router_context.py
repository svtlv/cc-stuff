"""Long-context routing: setup writes it for every repository with routing docs and TypeSafe."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / 'autopilot/skills/autopilot/scripts/autopilot.py'
sys.path.insert(0, str(DRIVER.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_ready  # noqa: E402
from autopilot_driver import doctor  # noqa: E402

ROUTED = ('claude_command = agrouter\n'
          'claude_args = exec claude --doc=AGENTS.md --doc=README.md -- --verbose\n')
LONG = ('[agrouter]\nclassifier_provider = typesafe\ntimeout = 120s\n'
        '[classifier.typesafe]\nlong_context = true\nrequest_tokens = 128000\n'
        'bytes_per_token = 2.5\n')
SHORT = '[agrouter]\nclassifier_provider = typesafe\n'


class RouterContext(unittest.TestCase):
    """A git repository with its own runner and router configs and no global config."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.repo, self.glob = base / 'repo', base / 'global'
        self.repo.mkdir()
        self.glob.mkdir()
        subprocess.run(['git', 'init', '-q'], cwd=self.repo, check=True)
        for name in ('AGENTS.md', 'README.md'):
            (self.repo / name).write_text('x')
        self.env = dict(os.environ, RALPHEX_CONFIG_DIR=str(self.glob),
                        AGROUTER_CONFIG_DIR=str(self.glob / 'r'),
                        AUTOPILOT_STATE_DIR=str(base / 'state'), AUTOPILOT_CONFIG='/none',
                        AUTOPILOT_NO_ROUTER='1', AGROUTER_CLASSIFIER_API_KEY='',
                        **autopilot_ready.NO_SANDBOX_CHECK)

    def write(self, rel, text):
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def configure(self, runner=ROUTED, router=SHORT):
        self.write('.ralphex/config', runner)
        if router is not None:
            self.write('.agrouter/config', router)

    def missing(self):
        """missing_long_context in process, with the test's configs."""
        with unittest.mock.patch.dict(os.environ, {'AGROUTER_CONFIG_DIR': str(self.glob / 'r'),
                                                   'RALPHEX_CONFIG_DIR': str(self.glob)}):
            cfg = doctor.merged(doctor.cli_config_paths(str(self.repo))).get('', {})
            return doctor.missing_long_context(str(self.repo), cfg)

    def test_codex_wrapper_docs_count_as_routing_docs(self):
        self.write('.ralphex/scripts/codex-agrouter.sh',
                   "docs=( 'AGENTS.md' )\ndoc_dirs=( )\nexec agrouter exec codex \"$@\"\n")
        self.configure(runner='claude_command = claude\nclaude_args = --verbose\nexecutor = codex\n'
                              'codex_command = .ralphex/scripts/codex-agrouter.sh\n')
        self.assertEqual(len(self.missing()), 4)
        self.configure(runner='claude_command = claude\nclaude_args = --verbose\nexecutor = codex\n'
                              'codex_command = .ralphex/scripts/codex-agrouter.sh\n', router=LONG)
        self.assertEqual(self.missing(), [])


if __name__ == '__main__':
    unittest.main()
