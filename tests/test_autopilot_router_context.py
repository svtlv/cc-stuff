"""Long-context routing: setup writes it for every repository with routing docs and TypeSafe."""
import json
import os
from pathlib import Path
import re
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

SETUP = ROOT / 'autopilot/skills/autopilot-setup'
LIMITS = ROOT / 'autopilot/skills/autopilot/references/limits.md'
ISSUE = 'router: short context; long task prompts fail with request_too_long'
ROUTED = ('claude_command = agrouter\n'
          'claude_args = exec claude --doc=AGENTS.md --doc=README.md -- --verbose\n')
DIRECT = 'claude_command = claude\nclaude_args = --dangerously-skip-permissions --verbose\n'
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

    def ap(self, *args):
        res = subprocess.run([sys.executable, str(DRIVER), *args], cwd=self.repo, env=self.env,
                             capture_output=True, text=True, encoding='utf-8', timeout=60)
        self.assertTrue(res.stdout.strip(), res.stderr)
        return json.loads(res.stdout)

    def short_items(self):
        """(doctor setup_incomplete items, config-summary issues) about the short context."""
        found = [i for i in self.ap('doctor', '--json')['setup_incomplete'] if ISSUE in i]
        summary = self.ap('config-summary')
        return found, [i for i in summary['issues'] if ISSUE in i], summary

    def missing(self):
        """missing_long_context in process, with the test's configs."""
        with unittest.mock.patch.dict(os.environ, {'AGROUTER_CONFIG_DIR': str(self.glob / 'r'),
                                                   'RALPHEX_CONFIG_DIR': str(self.glob)}):
            cfg = doctor.merged(doctor.cli_config_paths(str(self.repo))).get('', {})
            return doctor.missing_long_context(str(self.repo), cfg)

    def test_short_context_is_an_item_in_doctor_and_config_summary(self):
        self.configure()
        found, issues, summary = self.short_items()
        self.assertEqual(len(found), 1, found)
        self.assertEqual(issues, found)
        for key in ('long_context = true', 'request_tokens = 128000', 'bytes_per_token = 2.5',
                    '[agrouter] timeout = 120s', 'autopilot-setup reconfigure'):
            self.assertIn(key, found[0])
        self.assertEqual(summary['router_local']['long_context_missing'],
                         [f'[{s}] {k} = {v}' for s, k, v in doctor.LONG_CONTEXT_KEYS])

    def test_an_explicit_false_is_a_short_context(self):
        self.configure(router=LONG.replace('long_context = true', 'long_context = false'))
        self.assertEqual(self.missing(), ['[classifier.typesafe] long_context = true'])

    def test_no_item_with_long_context(self):
        self.configure(router=LONG)
        found, issues, summary = self.short_items()
        self.assertEqual((found, issues), ([], []))
        self.assertEqual(summary['router_local']['long_context_missing'], [])
        self.assertEqual(summary['router_local']['long_context'], 'true')

    def test_long_context_flag_alone_is_enough(self):
        self.configure(router=SHORT + '[classifier.typesafe]\nlong_context = "true"\n')
        self.assertEqual(self.missing(), [])

    def test_no_item_for_openai(self):
        self.configure(router='[agrouter]\nclassifier_provider = openai\n'
                              '[classifier.openai]\nrequest_tokens = 30000\n')
        found, issues, _ = self.short_items()
        self.assertEqual((found, issues), ([], []))

    def test_openai_from_the_global_router_config_counts(self):
        self.configure(router='[agrouter]\ntimeout = 30s\n')
        (self.glob / 'r').mkdir()
        (self.glob / 'r/config').write_text('[agrouter]\nclassifier_provider = openai\n')
        self.assertEqual(self.missing(), [])

    def test_no_item_without_router(self):
        self.configure(runner=DIRECT)
        found, issues, _ = self.short_items()
        self.assertEqual((found, issues), ([], []))

    def test_no_item_without_routing_docs(self):
        self.configure(runner='claude_command = agrouter\nclaude_args = exec claude -- --verbose\n')
        found, issues, _ = self.short_items()
        self.assertEqual((found, issues), ([], []))

    def test_a_missing_router_config_is_its_own_item(self):
        self.configure(router=None)
        found, issues, summary = self.short_items()
        self.assertEqual((found, issues), ([], []))
        self.assertTrue(any('has no router config' in i for i in summary['issues']),
                        summary['issues'])

    def test_codex_wrapper_docs_count_as_routing_docs(self):
        self.write('.ralphex/scripts/codex-agrouter.sh',
                   "docs=( 'AGENTS.md' )\ndoc_dirs=( )\nexec agrouter exec codex \"$@\"\n")
        self.configure(runner='claude_command = claude\nclaude_args = --verbose\nexecutor = codex\n'
                              'codex_command = .ralphex/scripts/codex-agrouter.sh\n')
        self.assertEqual(len(self.missing()), 4)
        self.configure(runner='claude_command = claude\nclaude_args = --verbose\nexecutor = codex\n'
                              'codex_command = .ralphex/scripts/codex-agrouter.sh\n', router=LONG)
        self.assertEqual(self.missing(), [])


def recipe_rows():
    """(section, key, value) rows of the "Long Context" table in config-recipes.md."""
    text = (SETUP / 'references/config-recipes.md').read_text(encoding='utf-8')
    section = text.split('## Long Context', 1)[1].split('\n## ', 1)[0]
    return {(m.group(1), m.group(2), m.group(3)) for m in re.finditer(
        r'^\| `\[([^\]]+)\]` \| `([^`]+)` \| `([^`]+)` \|', section, re.M)}


class LongContextDocs(unittest.TestCase):
    """The recipe, the repository config steps and limits name the same four keys."""

    def test_recipe_table_matches_the_doctor_keys(self):
        self.assertEqual(recipe_rows(), set(doctor.LONG_CONTEXT_KEYS))

    def test_setup_skill_writes_the_same_keys_by_default(self):
        skill = (SETUP / 'SKILL.md').read_text(encoding='utf-8')
        stage = skill.split('\n## Stage 4 ', 1)[1].split('\n## ', 1)[0]
        self.assertIn('`references/repo-config.md`', stage)
        text = (SETUP / 'references/repo-config.md').read_text(encoding='utf-8')
        step = text.split('4. Set the router keys', 1)[1].split('\n5. ', 1)[0]
        flat = ' '.join(step.split())
        for section, key, value in doctor.LONG_CONTEXT_KEYS:
            self.assertIn(f'{key} = {value}', flat)
            self.assertIn(f'[{section}]', flat)
        self.assertNotIn('60 KB', skill + text)

    def test_large_doc_sets_wording_is_gone(self):
        for path in SETUP.rglob('*.md'):
            self.assertNotIn('Large Doc Sets', path.read_text(encoding='utf-8'), path)

    def test_limits_commands_set_the_same_keys(self):
        text = LIMITS.read_text(encoding='utf-8')
        found = set(re.findall(r'AP config-set \.agrouter/config (\S+) --section (\S+) --value (\S+)',
                               text))
        self.assertEqual({(s, k, v) for k, s, v in found}, set(doctor.LONG_CONTEXT_KEYS))
        self.assertIn('request_too_long', text)


if __name__ == '__main__':
    unittest.main()
