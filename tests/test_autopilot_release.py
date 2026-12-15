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

    def test_root_readme_row_names_no_worker(self):
        text = (ROOT / 'README.md').read_text(encoding='utf-8')
        row = next(line for line in text.splitlines()
                   if line.startswith('| [autopilot](./autopilot/)'))
        self.assertIsNone(re.search(r'(?i)\bworkers?\b', row), row)

    @staticmethod
    def root_section():
        """The section "autopilot" of the root README, up to the next plugin section."""
        text = (ROOT / 'README.md').read_text(encoding='utf-8')
        start = text.index('### [autopilot](./autopilot/)')
        end = text.find('\n### ', start + 1)
        return text[start:] if end < 0 else text[start:end]

    def test_root_readme_section_names_no_worker(self):
        self.assertIsNone(re.search(r'(?i)\bworkers?\b', self.root_section()))

    def test_root_readme_requires_line_names_the_runner_version_of_an_epic(self):
        line = next(item for item in self.root_section().splitlines()
                    if item.startswith('**Requires:**'))
        self.assertIn('an epic needs v1.7.0-windows.7 or newer', line)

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


PATCH_HEADING = f"## What Is New in {manifest('claude')['version']}"
NEW_HEADING = '## What Is New in 2.2.0'  # the last release with its own epic
BACKLOG_ADOPT = '20261212-autopilot-adopt-a-flow-from-2-1-0.md'
# the five backlog items of the epic: Story 8 deletes the last one (full names, never a part)
EPIC_BACKLOG_ITEMS = (
    '20261206-autopilot-false-failed-update.md',
    '20261206-autopilot-router-warning-reason.md',
    '20261207-autopilot-held-prompt-timers.md',
    '20261209-autopilot-missing-text-file-traceback.md',
    '20261207-autopilot-use-ralphex-design-step.md',
)


def whats_new(heading=NEW_HEADING):
    """The part of the plugin README under heading (by default the 2.2.0 part)."""
    text = (PLUGIN / 'README.md').read_text(encoding='utf-8')
    start = text.index(heading)
    end = text.find('\n## ', start + 1)
    return text[start:end if end != -1 else len(text)]


def readme_anchors(text):
    """The anchors of the headings of a README, as the Git hosts make them."""
    return {re.sub(r'[^a-z0-9 -]', '', h.lower()).replace(' ', '-')
            for h in re.findall(r'^#{1,6} (.+)$', text, re.M)}


def command_known(parser, words):
    """True when each word that names a nested command is a command of its parser."""
    for word in words:
        if word.startswith('-') or word.startswith('<'):
            return True
        subs = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
        if not subs or word not in subs[0].choices:
            return False
        parser = subs[0].choices[word]
    return True


BACKLOG_WORKER_CODE = '20261211-autopilot-remove-the-worker-path-code.md'
# the rows of the legacy commands: the code still has them, and the backlog item removes them
LEGACY_ROWS = ('| `flow claim`, `flow release` |', '| `flow handoff` |')
# the one action that the old path of a flow with no conductor record still gives
RECOVER_ROW = '| `flow recover` |'
WORKER_RE = re.compile(r'(?i)\bworker\b')
OLD_PHRASES = ('WORKER NEEDED', 'AP route-agent', 'design worker', 'story worker', 'final worker',
               'SIMPLE worker', 'next --worker', 'lost worker', 'A worker waits')


def readme_parts():
    """The README as three lists of lines: the 2.2.0 part, the 2.1.0 part and the rest.

    A part runs from its `## ` heading to the next `## ` heading, so the `###` notes stay in it.
    """
    parts = {'new': [], 'old': [], 'rest': []}
    where = 'rest'
    for line in (PLUGIN / 'README.md').read_text(encoding='utf-8').splitlines():
        if line.startswith('## '):
            where = ('new' if line == NEW_HEADING else
                     'old' if line == '## What Is New in 2.1.0' else 'rest')
        parts[where].append(line)
    return parts


class WhatIsNew(unittest.TestCase):
    def test_the_manifest_version_has_one_part_above_the_older_ones(self):
        text = (PLUGIN / 'README.md').read_text(encoding='utf-8')
        self.assertEqual(text.count(PATCH_HEADING + '\n'), 1)
        self.assertLess(text.index('\n## Skills\n'), text.index(PATCH_HEADING))
        self.assertLess(text.index(PATCH_HEADING), text.index(NEW_HEADING))
        for word in ('`url`', '.agrouter/config', 'AP setup-check', 'router_place'):
            with self.subTest(word=word):
                self.assertIn(word, whats_new(PATCH_HEADING))

    def test_part_comes_after_skills_and_names_commands(self):
        text = (PLUGIN / 'README.md').read_text(encoding='utf-8')
        self.assertEqual(text.count(NEW_HEADING), 1)
        self.assertLess(text.index('\n## Skills\n'), text.index(NEW_HEADING))
        self.assertTrue(re.findall(r'`AP ([^`]+)`', whats_new()))

    def test_every_named_command_exists_in_the_driver(self):
        parser = cli.build_parser()
        for span in re.findall(r'`AP ([^`]+)`', whats_new(PATCH_HEADING) + whats_new()):
            with self.subTest(command=span):
                self.assertTrue(command_known(parser, span.split()), span)

    def test_every_relative_link_resolves(self):
        text = (PLUGIN / 'README.md').read_text(encoding='utf-8')
        anchors = readme_anchors(text)
        for target in re.findall(r'\]\(([^)\s]+)\)', whats_new(PATCH_HEADING) + whats_new()):
            with self.subTest(link=target):
                if target.startswith('#'):
                    self.assertIn(target[1:], anchors)
                elif not target.startswith('http'):
                    self.assertTrue((PLUGIN / target.split('#')[0]).exists())

    def test_every_anchor_link_of_the_whole_readme_has_a_heading(self):
        """The older parts stay as history, but their links must follow a renamed heading."""
        text = (PLUGIN / 'README.md').read_text(encoding='utf-8')
        anchors = readme_anchors(text)
        links = re.findall(r'\]\(#([^)\s]+)\)', text)
        self.assertTrue(links)
        for anchor in sorted(set(links)):
            with self.subTest(anchor=anchor):
                self.assertIn(anchor, anchors)

    def test_the_part_of_the_older_version_stays_below_it(self):
        text = (PLUGIN / 'README.md').read_text(encoding='utf-8')
        self.assertEqual(text.count('## What Is New in 2.1.0\n'), 1)
        self.assertLess(text.index(NEW_HEADING), text.index('## What Is New in 2.1.0\n'))

    def test_part_names_each_change_of_the_release(self):
        part = whats_new()
        for word in ('design_model', 'epic_runner', 'AP change add', 'AP decide start',
                     'AP flow conduct', 'driver_steps', 'ralphex --design',
                     'v1.7.0-windows.7', 'story worker'):
            with self.subTest(word=word):
                self.assertIn(word, part)

    def test_part_has_the_upgrade_notes_for_the_flows_of_the_old_version(self):
        part = whats_new()
        self.assertIn('\n### Upgrade Notes\n', part)
        notes = part[part.index('### Upgrade Notes'):]
        self.assertIn(BACKLOG_ADOPT, notes)
        self.assertIn('v1.7.0-windows.7', notes)
        self.assertIn('design_model', notes)

    def test_part_names_the_invocation_of_both_hosts_and_links_the_install_part(self):
        part = whats_new()
        for skill in ('autopilot', 'autopilot-design', 'autopilot-setup'):
            with self.subTest(skill=skill):
                self.assertIn(f'`/autopilot:{skill}`', part)
                self.assertIn(f'`${skill}`', part)
        self.assertIn('(#install)', part)
        self.assertIn('(#skills)', part)

    def test_part_does_not_repeat_the_install_commands(self):
        part = whats_new()
        for command in ('plugin install', 'plugin update', 'marketplace add', 'plugin add'):
            with self.subTest(command=command):
                self.assertNotIn(command, part)

    def test_the_removed_agent_has_only_its_two_names_in_the_part(self):
        part = re.sub(r'story worker agent|autopilot:story-worker|WORKER NEEDED', '', whats_new())
        self.assertIsNone(re.search(r'(?i)\bworker\b', part))

    def test_the_backlog_item_of_the_upgrade_notes_exists(self):
        self.assertTrue((ROOT / 'docs/backlog' / BACKLOG_ADOPT).is_file())


class BodyDescribesTheDriver(unittest.TestCase):
    """The README body has no flow path of a worker subagent (the 2.1.0 part is history)."""

    def test_the_three_parts_hold_the_whole_readme(self):
        parts = readme_parts()
        self.assertTrue(parts['new'] and parts['old'] and parts['rest'])
        self.assertIn('### Upgrade Notes', parts['new'])

    def test_route_reuse_names_the_executor_like_decideroute_reusable(self):
        """`decideroute.reusable` also compares the host, so the README says so."""
        text = (ROOT / 'autopilot/README.md').read_text(encoding='utf-8')
        self.assertEqual(text.count('same job, brief and executor'), 2)
        self.assertNotIn('same job and brief', text)

    def test_the_rest_names_no_worker_but_the_legacy_commands(self):
        for number, line in enumerate(readme_parts()['rest'], 1):
            if line.startswith(LEGACY_ROWS):
                continue
            if line.startswith(RECOVER_ROW):
                line = line.replace('`new-worker`', '')
            with self.subTest(line=number, text=line[:60]):
                self.assertIsNone(WORKER_RE.search(line), line)

    def test_the_rest_has_none_of_the_phrases_of_the_worker_path(self):
        rest = '\n'.join(readme_parts()['rest'])
        for phrase in OLD_PHRASES:
            with self.subTest(phrase=phrase):
                self.assertNotIn(phrase.lower(), rest.lower())

    def test_each_legacy_row_is_marked_and_names_the_backlog_item(self):
        rest = readme_parts()['rest']
        for prefix in LEGACY_ROWS:
            row = next(line for line in rest if line.startswith(prefix))
            with self.subTest(row=prefix):
                self.assertIn('Legacy:', row)
                self.assertIn('No flow needs', row)
                self.assertIn(BACKLOG_WORKER_CODE, row)
        self.assertTrue((ROOT / 'docs/backlog' / BACKLOG_WORKER_CODE).is_file())

    def test_the_recover_row_keeps_the_action_only_for_a_flow_with_no_conductor(self):
        row = next(line for line in readme_parts()['rest'] if line.startswith(RECOVER_ROW))
        self.assertEqual(row.count('`new-worker`'), 1)
        self.assertIn('`new-worker` only for a flow with no conductor record', row)

    def test_the_driver_commands_name_the_conductor_and_the_new_command_groups(self):
        rows = [line for line in readme_parts()['rest'] if line.startswith('| `')]
        for first in ('| `flow conduct` |', '| `change add`, `change list`, `change show` |',
                      '| `decide start`, `decide wait`, `decide show` |'):
            with self.subTest(row=first):
                self.assertTrue([line for line in rows if line.startswith(first)])
        decide = next(line for line in rows if line.startswith('| `decide start`'))
        self.assertIn('Debug commands', decide)

    def test_the_intro_shows_the_conductor_and_not_a_worker(self):
        intro = '\n'.join(readme_parts()['rest'][:30])
        for word in ('conductor', 'AP flow conduct', 'AP flow next', 'AP change add',
                     'queue questions'):
            with self.subTest(word=word):
                self.assertIn(word, intro)

    def test_the_requirements_row_names_the_runner_version_of_an_epic(self):
        row = next(line for line in readme_parts()['rest']
                   if line.startswith('| `ralphex.windows` or `ralphex` ('))
        self.assertNotIn('windows.6+ recommended', row)
        self.assertIn('an epic needs v1.7.0-windows.7 or newer', row)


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
    """What a host copies at install: the registry folder holds the plugin of its host."""

    def test_each_registry_source_holds_the_manifest_of_its_host(self):
        for host in REGISTRIES:
            with self.subTest(host=host):
                self.assertTrue((registry_source(host) / f'.{host}-plugin/plugin.json').is_file())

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

    def test_the_readme_links_only_files_that_exist(self):
        folder = ROOT / 'docs/backlog'
        readme = (folder / 'README.md').read_text(encoding='utf-8')
        names = re.findall(r'\]\((\d{8}-[^)\s]+\.md)\)', readme)
        self.assertTrue(names)
        for name in names:
            with self.subTest(item=name):
                self.assertTrue((folder / name).is_file())

    def test_the_relative_links_of_the_readme_point_to_files_that_exist(self):
        """Also the links to the completed plans, not only the item files."""
        folder = ROOT / 'docs/backlog'
        readme = (folder / 'README.md').read_text(encoding='utf-8')
        links = [l.split('#')[0] for l in re.findall(r'\]\(([^)\s]+)\)', readme)
                 if not l.startswith(('http', '#', 'mailto:'))]
        self.assertTrue(links)
        for link in links:
            with self.subTest(link=link):
                self.assertTrue((folder / link).exists())

    def test_the_item_of_the_readme_rewrite_is_gone_with_its_line(self):
        """Task 2 of the plan of Story 8 did the work of this item."""
        name = '20261211-autopilot-readme-describes-workers.md'
        self.assertFalse((ROOT / 'docs/backlog' / name).exists())
        self.assertNotIn(name, (ROOT / 'docs/backlog/README.md').read_text(encoding='utf-8'))

    def test_the_five_items_of_the_epic_are_gone_with_their_lines(self):
        """Full file names only: a name part would also match an open item such as
        `20261209-autopilot-agent-error-line-false-update.md`."""
        folder = ROOT / 'docs/backlog'
        readme = (folder / 'README.md').read_text(encoding='utf-8')
        for name in EPIC_BACKLOG_ITEMS:
            with self.subTest(item=name):
                self.assertFalse((folder / name).exists())
                self.assertNotIn(name, readme)

    def test_the_numbered_list_of_the_readme_counts_from_one_without_a_gap(self):
        """Task 3 removed entry 4 and renumbered the entries below it."""
        readme = (ROOT / 'docs/backlog/README.md').read_text(encoding='utf-8')
        numbers = [int(n) for n in re.findall(r'^(\d+)\. \[', readme, re.MULTILINE)]
        self.assertTrue(numbers)
        self.assertEqual(numbers, list(range(1, len(numbers) + 1)))

    def test_the_autopilot_template_has_only_the_timeouts_section(self):
        text = templates.autopilot_template()
        parsed = templates.parse_template(text)
        self.assertEqual([name for name in parsed if name], ['timeouts'])


if __name__ == '__main__':
    unittest.main()
