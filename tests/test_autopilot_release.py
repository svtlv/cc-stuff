"""The autopilot release version and skill list agree across manifests, skills and READMEs."""
import json
from pathlib import Path
import re
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / 'autopilot'
SKILLS = sorted(p.parent.name for p in (PLUGIN / 'skills').glob('*/SKILL.md'))
VERSION_RE = re.compile(r'^metadata:\n(?:  .*\n)*?  version: "([^"]+)"$', re.M)


def manifest(host):
    return json.loads((PLUGIN / f'.{host}-plugin/plugin.json').read_text(encoding='utf-8'))


def frontmatter(skill):
    text = (PLUGIN / 'skills' / skill / 'SKILL.md').read_text(encoding='utf-8')
    return text.split('---', 2)[1]


class Release(unittest.TestCase):
    def test_manifests_share_the_version(self):
        self.assertEqual(manifest('claude')['version'], manifest('codex')['version'])

    def test_every_skill_version_equals_the_manifest_version(self):
        version = manifest('claude')['version']
        self.assertEqual(len(SKILLS), 5)
        for skill in SKILLS:
            with self.subTest(skill=skill):
                found = VERSION_RE.search(frontmatter(skill))
                self.assertIsNotNone(found, f'{skill}: no metadata.version')
                self.assertEqual(found.group(1), version)

    def test_root_readme_table_shows_the_manifest_version(self):
        text = (ROOT / 'README.md').read_text(encoding='utf-8')
        row = next(line for line in text.splitlines()
                   if line.startswith('| [autopilot](./autopilot/)'))
        self.assertTrue(row.rstrip().endswith(f"| {manifest('claude')['version']} |"), row)

    def test_readmes_name_every_skill_for_both_hosts(self):
        root = (ROOT / 'README.md').read_text(encoding='utf-8')
        plugin = (PLUGIN / 'README.md').read_text(encoding='utf-8')
        for skill in SKILLS:
            with self.subTest(skill=skill):
                self.assertIn(f'/autopilot:{skill}', root)
                self.assertIn(f'${skill}`', root)
                self.assertIn(f'/autopilot:{skill}', plugin)
                self.assertIn(f'`${skill}`', plugin)

    def test_keywords_name_the_v2_features(self):
        for keyword in ('orchestrator', 'design', 'backlog'):
            self.assertIn(keyword, manifest('claude')['keywords'])


if __name__ == '__main__':
    unittest.main()
