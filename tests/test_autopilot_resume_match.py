"""Story 15: autopilot keeps every input of the ralphex session resume, and says when it cannot."""
from pathlib import Path
import sys
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
import test_autopilot_gate  # noqa: E402
from autopilot_driver import report, sessions  # noqa: E402


class RunnerVersion(test_autopilot_gate.DoctorCase):
    """`doctor` with the runner version of RUNNER."""

    RUNNER = 'ralphex v1.7.0-windows.5'

    def tool_info(self, name):
        info = super().tool_info(name)
        if info['path'] and Path(info['path']).name.startswith('ralphex'):
            info['version'] = self.RUNNER
        return info


class DoctorReviewResume(RunnerVersion):
    RUNNER = 'ralphex v1.7.0-windows.6'

    def test_it_reads_the_codex_wrapper_of_the_repository(self):
        self.write(self.repo / '.ralphex/scripts/old.sh',
                   'exec agrouter exec codex --\n').chmod(0o755)
        self.routed('executor = codex\ncodex_command = .ralphex/scripts/old.sh\n')
        found = self.report()['cli']['review_resume']
        self.assertIs(found['resumes'], False)
        self.assertIn('does not forward the resume arguments', found['reason'])


class DoctorSessionResume(RunnerVersion):
    """`doctor` reports the session resume and its warnings, and blocks nothing with them."""

    def breaking(self):
        self.write(self.repo / '.ralphex/scripts/old.sh',
                   'exec agrouter exec codex --\n').chmod(0o755)
        self.routed('claude_args = --no-session-persistence\nuse_worktree = true\n'
                    'codex_command = .ralphex/scripts/old.sh\ntask_model = opus\n')

    def assert_warnings(self, report, texts):
        for text in texts:
            with self.subTest(text=text):
                self.assertEqual(len([w for w in report['warnings'] if text in w]), 1,
                                 report['warnings'])

    def test_every_breaking_setting_is_a_warning(self):
        self.breaking()
        report = self.report()
        self.assertEqual(report['cli']['session_resume'], 'no')
        self.assert_warnings(report, (
            'has no session resume (v1.7.0-windows.6 or newer): a restart repeats the '
            'interrupted step', 'must start with "exec claude"', '--no-session-persistence',
            'use_worktree is true', '.ralphex/.gitignore is missing',
            'the hand-written Codex wrapper'))
        self.assertEqual([note.split()[0] for note in report['notes']], ['task_model'])
        self.routed('claude_command = my-claude\n')
        self.assert_warnings(self.report(), ('claude_command is not claude or agrouter',))


class WhatAStartCompares(unittest.TestCase):
    def test_the_command_name_holds_no_secret(self):
        for secret in ('sk-very-secret', 'sk-very/secret'):
            cfg = {'claude_command': f'claude --api-key={secret}'}
            with unittest.mock.patch.object(sessions.gate, 'effective_config', return_value=cfg):
                self.assertEqual(sessions.runner_of('.', ['ralphex']),
                                 ('claude', 'claude --api-key=<set>'))


if __name__ == '__main__':
    unittest.main()
