"""The autopilot driver stays a thin entry file over a package of small, portable modules."""
import ast
import inspect
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'autopilot/skills/autopilot/scripts'
ENTRY = SCRIPTS / 'autopilot.py'
PACKAGE = SCRIPTS / 'autopilot_driver'
sys.path.insert(0, str(SCRIPTS))
from autopilot_driver import supervisor  # noqa: E402

MAX_MODULE_LINES = 600
MAX_ENTRY_LINES = 40

# every method of the Supervisor class (1.x and v2), by the mixin module that holds it now
SUPERVISOR_METHODS = {
    'core': ['__init__', 'save', 'event', 'worktree_mode', 'run_branch', 'launch', 'spawn',
             'break_external_review', 'kill_child', 'safe_point', 'attempt', 'classify', 'run',
             'sleep_interruptible'],
    'scan': ['reader', 'scan_line', 'scan_review', 'scan_model', 'codex_step', 'router_log',
             'router_log_mark', 'take_selection', 'use_logged_selection', 'selection_from_log',
             'use_selection', 'count_model', 'record_router_pids'],
    'limits': ['new_limit', 'scan_limit', 'end_limit', 'record_resumed', 'wait_out_limit'],
    'prompts': ['send', 'detect_prompt', 'extract_draft', 'handle_prompt', 'review_prompt',
                'review_plan_file', 'process_inbox', 'deliver', 'set_deadline', 'check_deadline'],
    'progress': ['plan_progress', 'task_position', 'announce_step', 'agent_activity_age',
                 'heartbeat', 'git_here', 'new_commits', 'track_progress', 'flush_done',
                 'commit_changes', 'emit_done'],
    'attention': ['needs_chat', 'check_wake', 'superseded_in_flow', 'linger'],
}


def package_modules():
    return sorted(PACKAGE.rglob('*.py'))


def line_count(path):
    return len(path.read_text(encoding='utf-8').splitlines())


class DriverLayout(unittest.TestCase):
    def test_the_package_has_the_supervisor_mixins(self):
        names = {p.relative_to(PACKAGE).as_posix() for p in package_modules()}
        for module in SUPERVISOR_METHODS:
            self.assertIn(f'supervisor/{module}.py', names)

    def test_every_package_module_is_small(self):
        for path in package_modules():
            with self.subTest(module=path.relative_to(PACKAGE).as_posix()):
                self.assertLessEqual(line_count(path), MAX_MODULE_LINES)

    def test_the_entry_file_stays_thin(self):
        self.assertLessEqual(line_count(ENTRY), MAX_ENTRY_LINES)

    def test_every_module_parses_as_python_3_9(self):
        for path in [ENTRY, *package_modules()]:
            with self.subTest(module=path.name):
                ast.parse(path.read_text(encoding='utf-8'), str(path), feature_version=(3, 9))

    @unittest.skipUnless(hasattr(sys, 'stdlib_module_names'),
                         'sys.stdlib_module_names needs Python 3.10 or newer')
    def test_every_import_is_the_standard_library_or_the_package(self):
        allowed = set(sys.stdlib_module_names) | {'autopilot_driver'}
        for path in [ENTRY, *package_modules()]:
            tree = ast.parse(path.read_text(encoding='utf-8'), str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    roots = [alias.name.split('.')[0] for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and not node.level:
                    roots = [node.module.split('.')[0]]
                else:
                    continue  # a relative import stays inside the package
                for root in roots:
                    with self.subTest(module=path.name, line=node.lineno, imports=root):
                        self.assertIn(root, allowed)


class SupervisorComposition(unittest.TestCase):
    def test_the_supervisor_keeps_every_v1_method_in_its_mixin(self):
        for module, methods in SUPERVISOR_METHODS.items():
            for name in methods:
                with self.subTest(method=name):
                    found = inspect.getattr_static(supervisor.Supervisor, name)
                    func = getattr(found, '__func__', found)
                    self.assertEqual(func.__module__, f'autopilot_driver.supervisor.{module}')

    def test_no_mixin_defines_a_method_twice(self):
        seen = {}
        for klass in supervisor.Supervisor.__mro__[1:-1]:
            for name, value in vars(klass).items():
                if callable(value) or isinstance(value, staticmethod):
                    self.assertNotIn(name, seen, f'{name}: {seen.get(name)} and {klass.__name__}')
                    seen[name] = klass.__name__
        self.assertEqual(sorted(seen), sorted(m for ms in SUPERVISOR_METHODS.values() for m in ms))

    def test_the_package_keeps_its_v1_names(self):
        self.assertEqual(supervisor.Supervisor.__module__, 'autopilot_driver.supervisor')
        for name in ('ResumeBlocked', 'describe_prompt', 'fallback_answer', 'cmd_supervise'):
            self.assertTrue(callable(getattr(supervisor, name)), name)
        self.assertTrue(issubclass(supervisor.ResumeBlocked, Exception))
        self.assertIsInstance(inspect.getattr_static(supervisor.Supervisor, 'set_deadline'),
                              staticmethod)


if __name__ == '__main__':
    unittest.main()
