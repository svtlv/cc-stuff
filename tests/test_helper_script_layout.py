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

    def test_table_names_the_package(self):
        self.assertEqual([package for _, package in self.rows], ['partner_agents'])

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

    def test_the_patch_example_names_a_real_lookup(self):
        commands = ROOT / 'partner-agents/skills/partner/scripts/partner_agents/commands'
        self.assertIn("patch.object(session, 'ensure_waker')", self.text)
        session = (commands / 'session.py').read_text(encoding='utf-8')
        self.assertIn('import ensure_waker', session)
        self.assertNotIn('def ensure_waker(', session)


if __name__ == '__main__':
    unittest.main()
