"""The autopilot driver stays a thin entry file over a package of small, portable modules."""
import argparse
import ast
import inspect
from pathlib import Path
import re
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'autopilot/skills/autopilot/scripts'
ENTRY = SCRIPTS / 'autopilot.py'
PACKAGE = SCRIPTS / 'autopilot_driver'
sys.path.insert(0, str(SCRIPTS))
from autopilot_driver import supervisor  # noqa: E402
from autopilot_driver.cli import build_parser  # noqa: E402

SKILLS = ROOT / 'autopilot/skills'
DRIVER_DOC = SKILLS / 'autopilot/references/driver.md'
GROUPS = ('flow', 'question', 'design', 'backlog')  # commands with their own subcommands
# a path in a SKILL.md that the skill reads: its references, sibling skills and scripts
SKILL_PATH_RE = re.compile(r'`((?:references/|scripts/|\.\./)[^`\s<>*]+)`')

MAX_MODULE_LINES = 600
MAX_ENTRY_LINES = 40

# every method of the Supervisor class (1.x and v2), by the mixin module that holds it now
SUPERVISOR_METHODS = {
    'core': ['__init__', 'register', 'save', 'replay_events', 'event', 'worktree_mode',
             'run_branch', 'launch', 'spawn', 'break_external_review', 'kill_child',
             'safe_point', 'attempt', 'classify', 'run', 'sleep_interruptible'],
    'scan': ['reader', 'scan_line', 'scan_review', 'scan_model', 'codex_step', 'router_log',
             'router_log_mark', 'take_selection', 'use_logged_selection', 'selection_from_log',
             'use_selection', 'count_model', 'record_router_pids'],
    'limits': ['new_limit', 'scan_limit', 'end_limit', 'record_resumed', 'wait_out_limit'],
    'prompts': ['send', 'detect_prompt', 'extract_draft', 'handle_prompt', 'review_prompt',
                'review_plan_file', 'process_inbox', 'take_answer', 'queue_answer_line',
                'deliver', 'set_deadline', 'check_deadline'],
    'progress': ['plan_progress', 'task_position', 'announce_step', 'agent_activity_age',
                 'heartbeat', 'git_here', 'new_commits', 'track_progress', 'flush_done',
                 'commit_changes', 'emit_done', 'end_waits', 'emit_waiting', 'report_stop'],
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

    def test_design_merge_lives_in_epicmerge_and_steps_does_not_import_it(self):
        from autopilot_driver import epicmerge, steps
        tree = ast.parse((PACKAGE / 'steps.py').read_text(encoding='utf-8'))
        imported = {alias.name for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
                    for alias in node.names} | \
            {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        self.assertNotIn('epicmerge', imported)  # epicmerge imports steps: no cycle
        moved = ('last_run', 'check_run', 'begin_merge', 'abort_leftover', 'merge_commit',
                 'update_epic_files', 'finish_merge', 'merge_step', 'merge_locked',
                 'cmd_design_merge')
        for name in moved:
            with self.subTest(name=name):
                self.assertFalse(hasattr(steps, name))
                self.assertEqual(getattr(epicmerge, name).__module__,
                                 'autopilot_driver.epicmerge')
        merge = subparsers(subparsers(build_parser())['design'])['merge']
        self.assertIs(merge.get_default('fn'), epicmerge.cmd_design_merge)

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


def subparsers(parser):
    """{name: parser} of the subcommands of parser."""
    action = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    return action.choices


def documented_commands():
    """(command words, the first cell) of every row of the Commands table in driver.md."""
    text = DRIVER_DOC.read_text(encoding='utf-8')
    table = text.split('## Commands', 1)[1].split('\n## ', 1)[0]
    for line in table.splitlines():
        m = re.match(r'\| `([^`]+)`', line)
        if not m or m[1].startswith('--'):  # a row about a flag of many commands
            continue
        words = m[1].replace('\\|', '|').split()
        yield (words[:2] if words[0] in GROUPS else words[:1]), m[1]


def named_commands():
    """(file, words) of every `AP <command> [<subcommand>]` that the skills and references name.

    `AP commands` (a label in a diagram of control.md) is no command.
    """
    docs = sorted(SKILLS.glob('*/SKILL.md')) + sorted(SKILLS.glob('autopilot/references/*.md')) \
        + sorted(SKILLS.glob('autopilot-design/references/*.md'))
    for path in docs:
        for m in re.finditer(r'\bAP ([a-z][a-z-]*)(?: ([a-z][a-z-]*))?',
                             path.read_text(encoding='utf-8')):
            if m[1] != 'commands':
                yield path.name, [m[1], m[2]] if m[1] in GROUPS else [m[1]]


class DocsMatchTheDriver(unittest.TestCase):
    def setUp(self):
        self.top = subparsers(build_parser())

    def parser_of(self, words):
        found = self.top.get(words[0])
        if found is not None and len(words) > 1:
            found = subparsers(found).get(words[1])
        return found

    def test_every_command_in_driver_md_exists_in_the_parser(self):
        rows = list(documented_commands())
        self.assertGreater(len(rows), 40)
        for words, cell in rows:
            with self.subTest(command=' '.join(words)):
                parser = self.parser_of(words)
                self.assertIsNotNone(parser, f'driver.md names {cell!r}')
                flags = {o for a in parser._actions for o in a.option_strings}
                for flag in re.findall(r'(?<![\w-])(--[a-z][a-z-]*)', cell):
                    self.assertIn(flag, flags, f'{flag} of {cell!r}')
        named = list(named_commands())
        self.assertGreater(len(named), 100)
        for name, words in named:
            with self.subTest(doc=name, named=' '.join(words)):
                self.assertIsNotNone(self.parser_of(words), f"{name}: AP {' '.join(words)}")

    def test_the_new_flow_commands_are_documented(self):
        documented = {' '.join(words) for words, _ in documented_commands()}
        for name in ('flow kind', 'flow stop', 'flow next', 'flow list', 'question add'):
            self.assertIn(name, documented)
        self.assertIn('--approve-design', DRIVER_DOC.read_text(encoding='utf-8'))

    def test_every_reference_path_a_skill_names_exists(self):
        skills = sorted(SKILLS.glob('*/SKILL.md'))
        self.assertGreaterEqual(len(skills), 4)
        for skill in skills:
            text = skill.read_text(encoding='utf-8')
            paths = SKILL_PATH_RE.findall(text)
            self.assertTrue(paths, skill)
            for rel in paths:
                with self.subTest(skill=skill.parent.name, path=rel):
                    self.assertTrue((skill.parent / rel).exists(), f'{skill}: {rel}')

    def test_the_orchestrator_skill_links_its_new_references(self):
        text = (SKILLS / 'autopilot/SKILL.md').read_text(encoding='utf-8')
        for name in ('orchestrator.md', 'worker.md', 'backlog.md', 'docs-layout.md'):
            self.assertIn(f'`references/{name}`', text)

    def test_each_line_of_the_code_layout_imports_only_from_the_lines_below(self):
        level = layout_levels()
        imports = package_imports()
        self.assertEqual(sorted(level), sorted(imports), 'the diagram lists every module once')
        for module, deps in sorted(imports.items()):
            for dep in sorted(deps - {module}):
                with self.subTest(module=module, imports=dep):
                    self.assertLess(level[module], level[dep],
                                    f'{module} imports {dep} from its own line or above')

    def test_the_journaled_operations_table_lists_the_steps_of_the_code(self):
        from autopilot_driver import delivery, epicmerge, publish, runcmd, steps
        code = {runcmd.NEW_WORKTREE_STEPS, publish.PUBLISH_STEPS, steps.DESIGN_START_STEPS,
                steps.DESIGN_WORKTREE_STEPS, runcmd.RUN_STEP_STEPS, epicmerge.MERGE_STEPS,
                delivery.ANSWER_STEPS}
        text = DRIVER_DOC.read_text(encoding='utf-8')
        table = text.split('### The Journaled Operations', 1)[1].split('\n#', 1)[0]
        rows = [line for line in table.splitlines() if line.startswith('|')][2:]
        documented = {tuple(re.findall(r'`([a-z-]+)`', row.split('|')[3])) for row in rows}
        self.assertEqual(len(rows), len(code))
        self.assertEqual(documented, code)


TEST_ONLY_HOOKS = re.compile(r'\b(AUTOPILOT_CRASH_AT|AUTOPILOT_LOCK_STALE)\b')


class TestOnlyHooksStayHidden(unittest.TestCase):
    """AUTOPILOT_CRASH_AT and AUTOPILOT_LOCK_STALE are for the tests: driver.md documents them
    as test-only hooks, and no skill, --help text or config template offers them to a user."""

    def test_no_skill_names_a_test_only_hook(self):
        skills = sorted(SKILLS.glob('*/SKILL.md'))
        self.assertGreaterEqual(len(skills), 4)
        for path in skills:
            with self.subTest(skill=path.parent.name):
                self.assertIsNone(TEST_ONLY_HOOKS.search(path.read_text(encoding='utf-8')))

    def test_no_config_template_names_a_test_only_hook(self):
        from autopilot_driver import templates
        texts = {'autopilot config template': templates.autopilot_template()}
        for path in sorted((SKILLS / 'autopilot-setup/assets').rglob('*')):
            if path.is_file():
                texts[path.name] = path.read_text(encoding='utf-8')
        for name, text in texts.items():
            with self.subTest(template=name):
                self.assertIsNone(TEST_ONLY_HOOKS.search(text))

    def test_no_help_text_names_a_test_only_hook(self):
        helps = list(help_texts(build_parser(), 'autopilot.py'))
        self.assertGreater(len(helps), 50)
        for name, text in helps:
            with self.subTest(command=name):
                self.assertIsNone(TEST_ONLY_HOOKS.search(text))

    def test_driver_md_documents_both_hooks_as_test_only(self):
        text = DRIVER_DOC.read_text(encoding='utf-8')
        hooks = text.split('### Test-Only Hooks', 1)[1].split('\n#', 1)[0]
        for name in ('AUTOPILOT_CRASH_AT', 'AUTOPILOT_LOCK_STALE'):
            self.assertIn(f'`{name}=', hooks)


def help_texts(parser, name):
    """(command, --help text) of parser and of every subcommand under it."""
    yield name, parser.format_help()
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for sub, child in action.choices.items():
                yield from help_texts(child, f'{name} {sub}')


def layout_levels():
    """{module: line number} of the Code Layout diagram in driver.md (`supervisor/` is the
    supervisor package); a smaller number is a line higher up."""
    block = DRIVER_DOC.read_text(encoding='utf-8').split('## Code Layout', 1)[1]
    block = block.split('```', 2)[1]
    rows = block.split('└─► cli', 1)[1].splitlines()
    level = {'cli': 0}
    for n, row in enumerate((r for r in rows if r.strip()), start=1):
        for name in re.split(r'\s*·\s*', row.strip()):
            level[name.rstrip('/')] = n
    return level


def package_imports():
    """{module: package modules it imports}; the supervisor package counts as one module."""
    out = {}
    for path in package_modules():
        parts = path.relative_to(PACKAGE).with_suffix('').parts
        if parts == ('__init__',):
            continue
        module, inside = parts[0], parts[0] == 'supervisor'
        deps = out.setdefault(module, set())
        for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
            if not isinstance(node, ast.ImportFrom) or not node.level:
                continue
            if inside and node.level == 1:
                continue  # a supervisor module imports another one of its package
            if node.module:
                deps.add(node.module.split('.')[0])
            else:
                deps.update(alias.name for alias in node.names)
    return out


class RouteAgentDocs(unittest.TestCase):
    """The orchestrator, worker and driver references describe `AP route-agent`."""

    def text(self, name):
        return (SKILLS / 'autopilot/references' / name).read_text(encoding='utf-8')

    def test_the_orchestrator_and_the_driver_name_the_command_and_its_flags(self):
        for name in ('orchestrator.md', 'driver.md'):
            text = self.text(name)
            with self.subTest(doc=name):
                self.assertIn('route-agent', text)
                for flag in ('--flow', '--role', '--type', '--brief-file', '--host'):
                    self.assertIn(flag, text)
                for value in ('watch', 'plan', 'run', 'review'):
                    self.assertIn(value, text)
        parser = subparsers(build_parser())['route-agent']
        flags = {o for a in parser._actions for o in a.option_strings}
        for flag in ('--flow', '--role', '--type', '--brief-file', '--host'):
            self.assertIn(flag, flags)

    def test_the_allowed_types_in_the_docs_are_the_types_of_the_parser(self):
        parser = subparsers(build_parser())['route-agent']
        action = next(a for a in parser._actions if '--type' in a.option_strings)
        self.assertEqual(sorted(action.choices), ['plan', 'review', 'run', 'watch'])
        self.assertIn('watch|plan|run|review', self.text('orchestrator.md'))
        self.assertIn('watch\\|plan\\|run\\|review', self.text('driver.md'))

    def test_the_orchestrator_says_how_the_start_uses_the_route(self):
        text = self.text('orchestrator.md')
        self.assertIn('briefs/<label>.md', text)
        self.assertIn('never a story id', text.replace('\n', ' '))
        self.assertIn('first brief decides', text.replace('\n', ' '))
        self.assertIn('--timeout 60', text)
        self.assertIn('does not apply', text.replace('\n', ' '))

    def test_the_watch_rule_is_in_the_three_references(self):
        for name in ('orchestrator.md', 'worker.md', 'driver.md'):
            with self.subTest(doc=name):
                text = self.text(name).replace('\n', ' ')
                self.assertIn('watch', text)
        worker = self.text('worker.md').replace('\n', ' ')
        self.assertIn('type `watch`', worker)
        self.assertIn('AP next <session> --worker <label>', worker)
        self.assertIn('never polls in short chunks', worker)
        driver = self.text('driver.md')
        self.assertIn('`haiku`', driver)
        self.assertIn('gpt-6-luna', driver)


class InstallDocWindowsRows(unittest.TestCase):
    """The Windows install rows tell the chat to run PowerShell with `pwsh` first."""

    TOKENS = ('pwsh', 'powershell.exe', 'PSModulePath')

    def setUp(self):
        path = SKILLS / 'autopilot-setup/references/install.md'
        self.text = path.read_text(encoding='utf-8')

    def windows_rows(self):
        rows = [line for line in self.text.splitlines()
                if line.startswith('| Windows (PowerShell)')]
        self.assertEqual(len(rows), 2)
        return rows

    def test_both_windows_rows_name_the_shell_order_and_the_variable(self):
        rows = self.windows_rows()
        self.assertIn('ralphex', rows[0])
        self.assertIn('agrouter', rows[1])
        for row in rows:
            for token in self.TOKENS:
                with self.subTest(row=row[:40], token=token):
                    self.assertIn(token, row)

    def test_the_note_under_the_tables_has_the_shared_explanation_and_examples(self):
        head = '## Windows PowerShell Commands'
        self.assertEqual(self.text.count(head), 1)
        note = self.text.split(head, 1)[1].split('\n## ', 1)[0]
        for token in self.TOKENS:
            with self.subTest(token=token):
                self.assertIn(token, note)
        self.assertIn('# Git Bash', note)
        self.assertIn('```powershell', note)
        for row in self.windows_rows():
            self.assertIn('Windows PowerShell Commands', row)


class BacklogLinks(unittest.TestCase):
    """Every relative link in the backlog points to a file, and the finished Windows items are gone."""
    BACKLOG = ROOT / 'docs/backlog'
    LINK_RE = re.compile(r'\]\(([^)#\s]+\.md)\)')

    def test_every_relative_link_in_the_backlog_resolves(self):
        for path in sorted(self.BACKLOG.glob('*.md')):
            for link in self.LINK_RE.findall(path.read_text(encoding='utf-8')):
                if link.startswith('http'):
                    continue
                with self.subTest(file=path.name, link=link):
                    self.assertTrue((path.parent / link).exists())

    def test_every_item_has_a_line_in_the_readme(self):
        readme = (self.BACKLOG / 'README.md').read_text(encoding='utf-8')
        for path in sorted(self.BACKLOG.glob('2*.md')):
            with self.subTest(item=path.name):
                self.assertIn(f'({path.name})', readme)

    def test_the_finished_windows_items_are_deleted_and_the_agrouter_note_exists(self):
        for name in ('20261203-autopilot-windows-runner-console-window.md',
                     '20261203-autopilot-windows-powershell-module-path.md'):
            with self.subTest(item=name):
                self.assertFalse((self.BACKLOG / name).exists())
        note = (self.BACKLOG / '20261206-agrouter-installer-get-filehash.md').read_text(encoding='utf-8')
        for token in ('worth: yes', 'priority: P3', 'Get-FileHash', 'certutil'):
            self.assertIn(token, note)
        self.assertNotIn('\nwhere:', note)


if __name__ == '__main__':
    unittest.main()
