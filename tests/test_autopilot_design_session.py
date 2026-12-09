"""Story 2 of the design step: the design sessions of the runner and the model key design_model."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)
import autopilot_ready  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / 'autopilot/skills/autopilot/scripts/autopilot.py'
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
from autopilot_driver import capabilities, events, ini, resumematch  # noqa: E402


class ModelRepo(unittest.TestCase):
    """A temporary repository and a temporary global runner config."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.repo, self.glob = base / 'repo', base / 'global'
        (self.repo / '.ralphex').mkdir(parents=True)
        self.glob.mkdir()
        subprocess.run(['git', 'init', '-q'], cwd=self.repo, check=True)
        patcher = unittest.mock.patch.dict(os.environ, {'RALPHEX_CONFIG_DIR': str(self.glob)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.env = dict(os.environ, AGROUTER_CONFIG_DIR=str(self.glob / 'r'),
                        AUTOPILOT_STATE_DIR=str(base / 'state'), AUTOPILOT_CONFIG='/none',
                        HOME=str(base), USERPROFILE=str(base), **autopilot_ready.NO_SANDBOX_CHECK)

    def config(self, glob='', local=''):
        (self.glob / 'config').write_text(glob)
        (self.repo / '.ralphex/config').write_text(local)

    def ap(self, *args):
        res = subprocess.run([sys.executable, str(DRIVER), *args], cwd=self.repo, env=self.env,
                             capture_output=True, text=True)
        return json.loads(res.stdout)


class DesignModelTests(ModelRepo):
    def test_the_key_is_one_of_the_phase_keys(self):
        self.assertEqual(ini.PHASE_MODEL_KEYS,
                         ('plan_model', 'design_model', 'task_model', 'review_model'))
        self.assertEqual(resumematch.PHASE_KEYS, ini.PHASE_MODEL_KEYS)

    def test_a_run_flag_beats_the_repo_config_which_beats_the_global_one(self):
        self.config('design_model = sonnet\n', 'design_model = opus:high\n')
        spec = events.model_setup(self.repo, [], 'claude', 'design')['specs']['design_model']
        self.assertEqual(spec['where'], 'design_model = opus:high in .ralphex/config')
        self.config('design_model = sonnet\n', '')
        spec = events.model_setup(self.repo, [], 'claude', 'design')['specs']['design_model']
        self.assertEqual(spec['value'], 'sonnet')
        self.assertTrue(spec['where'].startswith('design_model = sonnet in '))
        self.config('design_model = sonnet\n', 'design_model = opus:high\n')
        for args in (['--design-model=haiku'], ['--design-model', 'haiku']):
            spec = events.model_setup(self.repo, args, 'claude', 'design')['specs']['design_model']
            self.assertEqual(spec, {'value': 'haiku', 'where': '--design-model=haiku on the run'})

    def how(self, mode, args=(), phase='planning', section='plan iteration 1'):
        setup = events.model_setup(self.repo, list(args), 'claude', mode)
        return events.model_how({'cli': 'claude', 'model': 'm', 'effort': 'e'}, setup, phase, section)

    def test_a_design_session_uses_design_model_then_plan_model_then_task_model(self):
        for mode in ('design', 'design-review'):
            with self.subTest(mode=mode):
                self.config('', 'design_model = opus:high\nplan_model = sonnet:low\ntask_model = haiku:low\n')
                self.assertEqual(self.how(mode), 'set by design_model = opus:high in .ralphex/config')
                self.assertEqual(self.how(mode, phase='plan review', section='plan review round 1'),
                                 'set by design_model = opus:high in .ralphex/config')
                self.config('', 'plan_model = sonnet:low\ntask_model = haiku:low\n')
                self.assertEqual(self.how(mode), 'set by plan_model = sonnet:low in .ralphex/config')
                self.config('', 'task_model = haiku:low\n')
                self.assertEqual(self.how(mode), 'set by task_model = haiku:low in .ralphex/config')

    def test_a_plain_plan_session_ignores_design_model(self):
        self.config('', 'design_model = opus:high\nplan_model = sonnet:low\n')
        for mode in (None, 'review'):
            with self.subTest(mode=mode):
                self.assertEqual(self.how(mode), 'set by plan_model = sonnet:low in .ralphex/config')
        self.config('', 'design_model = opus:high\n')
        self.assertEqual(self.how(None), 'claude default (not routed)')

    def test_the_effort_half_follows_the_same_chain(self):
        self.config('', 'design_model = :high\nplan_model = opus:\n')
        pins = events.step_pins(events.model_setup(self.repo, [], 'claude', 'design'),
                                'planning', 'plan iteration 1')
        self.assertEqual(pins, {'model': None,
                                'effort': 'design_model = :high in .ralphex/config'})

    def test_the_external_codex_branch_stays_first(self):
        self.config('', 'design_model = opus:high\ncodex_model = gpt-6.2-sol\n')
        pins = events.step_pins(events.model_setup(self.repo, [], 'claude', 'design'),
                                'planning', 'codex iteration 1')
        self.assertEqual(pins['model'], 'codex_model = gpt-6.2-sol in .ralphex/config')

    def test_spec_problems_flag_a_model_of_the_wrong_executor(self):
        found = capabilities.spec_problems('claude', {'design_model': 'gpt-5'})
        self.assertEqual(len(found), 1)
        self.assertTrue(found[0].startswith('design_model = gpt-5 names a model'))
        self.assertEqual(capabilities.spec_problems('claude', {'design_model': 'opus:high'}), [])
        found = capabilities.spec_problems('codex', {'design_model': 'opus:high'})
        self.assertTrue(found and found[0].startswith('design_model = opus:high'))

    def test_a_bad_codex_effort_of_design_model_is_found(self):
        found = capabilities.spec_problems('codex', {'design_model': 'gpt-6.1-sol:max'})
        self.assertTrue(any('design_model = gpt-6.1-sol:max: the runner drops a phase-level "max"' in p
                            for p in found))

    def test_model_notes_name_a_pinned_design_model(self):
        notes = resumematch.model_notes({'design_model': 'opus:high'})
        self.assertEqual(len(notes), 1)
        self.assertTrue(notes[0].startswith('design_model pins a model: '))
        self.assertEqual(resumematch.model_notes({'design_model': ':high'}), [])

    def test_config_summary_and_doctor_list_design_model_with_its_source(self):
        self.config('design_model = opus:high\n', '')
        phases = self.ap('config-summary')['phases']
        self.assertEqual(list(phases), ['plan_model', 'design_model', 'task_model', 'review_model'])
        self.assertEqual((phases['design_model']['value'], phases['design_model']['source']),
                         ('opus:high', 'global'))
        self.assertEqual(phases['design_model']['mode'], 'fixed')
        self.config('design_model = opus:high\n', 'design_model = :\n')
        phases = self.ap('config-summary')['phases']
        self.assertEqual((phases['design_model']['value'], phases['design_model']['source'],
                          phases['design_model']['mode']), (':', 'local', 'routed'))
        self.assertEqual(self.ap('doctor', '--json')['cli_config']['effective']['design_model'], ':')


if __name__ == '__main__':
    unittest.main()
