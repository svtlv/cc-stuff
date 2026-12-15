"""Story 20: setup, preflight, the gate and the final check work the same in each agent host, and
with only one of `claude` and `codex` installed.

Every test uses temporary home, config and state folders and a PATH with placeholder programs.
No test starts a supervisor, a tool, a login check or a network call.
"""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)
from autopilot_driver import capabilities  # noqa: E402
from test_autopilot_gate import DoctorCase  # noqa: E402

LOGIN = {'claude': 'claude auth login', 'codex': 'codex login'}
LOGGED_OUT = {'claude': capabilities.CLAUDE_LOGGED_OUT, 'codex': capabilities.CODEX_LOGGED_OUT}
OTHER = {'claude': 'codex', 'codex': 'claude'}


class OneAgentLoggedOut(DoctorCase):
    def test_the_fix_names_no_command_of_the_missing_cli(self):
        for name in ('claude', 'codex'):
            with self.subTest(only=name):
                other = OTHER[name]
                self.program(self.bin / name)
                self.remove(other)
                self.direct()
                self.logins = {name: (False, LOGGED_OUT[name]),
                               other: (False, f'{other} is not installed')}
                report = self.report()
                self.assertEqual(self.required(report), ['agent'])
                fix = report['setup_gate']['required'][0]['fix']
                self.assertIn(LOGIN[name], fix)
                self.assertNotIn(LOGIN[other], fix)


if __name__ == '__main__':
    unittest.main()
