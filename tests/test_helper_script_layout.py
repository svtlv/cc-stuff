"""The large-helper-script rule in AGENTS.md matches the entry points and packages on disk."""
import ast
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
ROW_RE = re.compile(r'^\| `([^`]+\.py)` \| `([A-Za-z_]+)/` \|$', re.M)


def section(title):
    text = (ROOT / 'AGENTS.md').read_text(encoding='utf-8')
    return text.split(f'## {title}\n', 1)[1].split('\n## ', 1)[0]


class HelperScriptLayout(unittest.TestCase):
    def setUp(self):
        self.text = section('Large Helper Scripts')
        self.rows = ROW_RE.findall(self.text)

    def test_table_names_both_packages(self):
        self.assertEqual(sorted(package for _, package in self.rows),
                         ['autopilot_driver', 'partner_agents'])

    def test_each_entry_is_thin_and_calls_its_package(self):
        for entry, package in self.rows:
            with self.subTest(entry=entry):
                path = ROOT / entry
                self.assertTrue(path.is_file(), entry)
                self.assertNotEqual(path.stem, package)
                self.assertTrue((path.parent / package / '__init__.py').is_file())
                self.assertTrue((path.parent / package / 'cli.py').is_file())
                tree = ast.parse(path.read_text(encoding='utf-8'))
                defs = [n for n in tree.body
                        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
                self.assertEqual(defs, [], f'{entry} defines code')
                imports = [n for n in tree.body if isinstance(n, ast.ImportFrom)]
                self.assertIn((f'{package}.cli', 'main'),
                              [(n.module, a.name) for n in imports for a in n.names])

    def test_patch_examples_name_real_lookups(self):
        package = ROOT / 'autopilot/skills/autopilot/scripts/autopilot_driver'
        self.assertIn("mock.patch.object(sessions, 'require_tools')", self.text)
        self.assertIn('common.run_quiet(...)', self.text)
        sessions = (package / 'sessions.py').read_text(encoding='utf-8')
        self.assertIn('def require_tools(', sessions)
        # a bare call of the name in sessions (a decide session skips it: `None if chosen else`)
        self.assertRegex(sessions, r'\n\s+cli = [^\n]*(?<![.\w])require_tools\(')
        self.assertIn('def run_quiet(', (package / 'common.py').read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
