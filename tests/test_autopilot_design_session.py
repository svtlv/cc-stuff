"""Story 2 of the design step: the design sessions of the runner and the model key design_model.
Story 3: the reference text of the design session."""
from pathlib import Path
import sys
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
from autopilot_driver import capabilities  # noqa: E402


class CodexFallbackArgs(unittest.TestCase):
    def test_the_fallback_resets_design_model_with_the_other_phase_models(self):
        args = capabilities.codex_fallback_args(
            ['--design-model', 'opus', '--plan-model=x', '--keep', '--codex'])
        self.assertEqual(args, ['--keep', '--codex', '--plan-model=:', '--design-model=:',
                                '--task-model=:', '--review-model=:'])


if __name__ == '__main__':
    unittest.main()
