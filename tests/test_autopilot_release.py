"""The autopilot release version and skill list agree across manifests, skills and READMEs."""
import argparse
import json
from pathlib import Path
import re
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'autopilot/skills/autopilot/scripts'))
from autopilot_driver import cli, templates  # noqa: E402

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


NEW_HEADING = '## What Is New in 2.1.0'


def whats_new():
    """The text of the "What Is New in 2.1.0" part of the plugin README."""
    text = (PLUGIN / 'README.md').read_text(encoding='utf-8')
    start = text.index(NEW_HEADING)
    end = text.find('\n## ', start + 1)
    return text[start:end if end != -1 else len(text)]


def command_known(parser, words):
    """True when each word that names a nested command is a command of its parser."""
    for word in words:
        subs = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
        if not subs or word.startswith('-') or word.startswith('<'):
            return True
        if word not in subs[0].choices:
            return False
        parser = subs[0].choices[word]
    return True


class WhatIsNew(unittest.TestCase):
    def test_part_names_the_version(self):
        text = (PLUGIN / 'README.md').read_text(encoding='utf-8')
        self.assertEqual(text.count(NEW_HEADING), 1)
        self.assertRegex(NEW_HEADING, r'\d+\.\d+\.\d+$')

    def test_part_comes_after_skills_and_names_commands(self):
        text = (PLUGIN / 'README.md').read_text(encoding='utf-8')
        self.assertLess(text.index('\n## Skills\n'), text.index(NEW_HEADING))
        self.assertTrue(re.findall(r'`AP ([^`]+)`', whats_new()))

    def test_every_named_command_exists_in_the_driver(self):
        parser = cli.build_parser()
        for span in re.findall(r'`AP ([^`]+)`', whats_new()):
            with self.subTest(command=span):
                self.assertTrue(command_known(parser, span.split()), span)

    def test_every_relative_link_resolves(self):
        text = (PLUGIN / 'README.md').read_text(encoding='utf-8')
        anchors = {re.sub(r'[^a-z0-9 -]', '', h.lower()).replace(' ', '-')
                   for h in re.findall(r'^#{2,3} (.+)$', text, re.M)}
        for target in re.findall(r'\]\(([^)\s]+)\)', whats_new()):
            with self.subTest(link=target):
                if target.startswith('#'):
                    self.assertIn(target[1:], anchors)
                elif not target.startswith('http'):
                    self.assertTrue((PLUGIN / target.split('#')[0]).exists())


REGISTRIES = {
    'claude': ROOT / '.claude-plugin/marketplace.json',
    'codex': ROOT / '.agents/plugins/marketplace.json',
}


def registry_source(host):
    """The plugin folder that the registry of a host gives for autopilot."""
    entries = json.loads(REGISTRIES[host].read_text(encoding='utf-8'))['plugins']
    source = next(e['source'] for e in entries if e['name'] == 'autopilot')
    return ROOT / (source['path'] if isinstance(source, dict) else source)


class InstallSource(unittest.TestCase):
    """What a host copies at install: the registry folder holds every skill."""

    def test_each_registry_source_holds_every_skill(self):
        for host in REGISTRIES:
            source = registry_source(host)
            for skill in SKILLS:
                with self.subTest(host=host, skill=skill):
                    self.assertTrue((source / 'skills' / skill / 'SKILL.md').is_file())

    def test_registries_point_to_the_plugin_folder(self):
        for host in REGISTRIES:
            with self.subTest(host=host):
                self.assertEqual(registry_source(host).resolve(), PLUGIN.resolve())

    def test_codex_manifest_declares_the_skills_folder(self):
        self.assertEqual(manifest('codex')['skills'], './skills/')


class BacklogAndConfig(unittest.TestCase):
    def test_every_backlog_item_has_a_line_in_the_readme(self):
        folder = ROOT / 'docs/backlog'
        readme = (folder / 'README.md').read_text(encoding='utf-8')
        items = sorted(p.name for p in folder.glob('*.md') if p.name != 'README.md')
        self.assertTrue(items)
        for name in items:
            with self.subTest(item=name):
                self.assertIn(f']({name})', readme)

    def test_the_autopilot_template_has_only_the_timeouts_section(self):
        text = templates.autopilot_template()
        self.assertEqual(re.findall(r'^\[([^\]]*)\]\s*$', text, re.M), ['timeouts'])
        parsed = templates.parse_template(text)
        self.assertEqual([name for name in parsed if name], ['timeouts'])


if __name__ == '__main__':
    unittest.main()
