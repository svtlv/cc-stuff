"""The autopilot driver stays a thin entry file over a package of small, portable modules."""
import argparse
import ast
import inspect
import json
from pathlib import Path
import re
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'autopilot/skills/autopilot/scripts'
ENTRY = SCRIPTS / 'autopilot.py'
PACKAGE = SCRIPTS / 'autopilot_driver'
sys.path.insert(0, str(SCRIPTS))
from autopilot_driver import hostenv, probe, supervisor  # noqa: E402
from autopilot_driver.cli import build_parser  # noqa: E402

SKILLS = ROOT / 'autopilot/skills'
DRIVER_DOC = SKILLS / 'autopilot/references/driver.md'
# the commands with their own subcommands
GROUPS = ('flow', 'question', 'design', 'backlog', 'watchdog', 'decide', 'change')
# a path in a SKILL.md that the skill reads: its references, sibling skills and scripts
SKILL_PATH_RE = re.compile(r'`((?:references/|scripts/|\.\./)[^`\s<>*]+)`')

MAX_MODULE_LINES = 600
MAX_ENTRY_LINES = 40

# the modules outside the package that the driver imports. Each one is in the standard library of
# Python 3.9 and of every newer version; a list here works on each Python version that runs the tests
STANDARD_MODULES = frozenset((
    'argparse', 'ast', 'base64', 'codecs', 'collections', 'concurrent', 'contextlib', 'csv',
    'ctypes', 'dataclasses', 'datetime', 'difflib', 'email', 'errno', 'fcntl', 'functools',
    'hashlib', 'http', 'io', 'json', 'math', 'os', 'pathlib', 'plistlib', 'posixpath', 're',
    'secrets', 'shlex', 'shutil', 'signal', 'smtplib', 'socket', 'ssl', 'stat', 'subprocess',
    'sys', 'tempfile', 'threading', 'time', 'traceback', 'typing', 'urllib', 'xml'))

# every method of the Supervisor class (1.x and v2), by the mixin module that holds it now
SUPERVISOR_METHODS = {
    'core': ['__init__', 'register', 'save', 'replay_events', 'event', 'worktree_mode',
             'run_branch', 'launch', 'runner_env', 'remove_runner_folder', 'spawn',
             'break_external_review', 'kill_child',
             'safe_point', 'attempt', 'classify', 'run', 'sleep_interruptible'],
    'scan': ['reader', 'take_output', 'read_line', 'scan_line', 'hold_or_join_warning', 'flush_warning',
             'post_warning',
             'scan_review', 'scan_design', 'take_epic_file', 'scan_epic_problems',
             'scan_draft_problems',
             'scan_model', 'codex_step', 'router_log',
             'router_log_mark', 'take_selection', 'use_logged_selection', 'selection_from_log',
             'use_selection', 'count_model', 'record_router_pids'],
    'limits': ['new_limit', 'scan_limit', 'end_limit', 'record_resumed', 'wait_out_limit',
               'restored_wait', 'wait_restored_limit'],
    'login': ['wait_out_login', 'wait_restored_login', 'login_flow', 'ask_login',
              'login_answered', 'login_pause', 'login_question_over', 'login_renewed',
              'end_login', 'leave_login'],
    'network': ['wait_out_network', 'wait_restored_network', 'network_pause', 'give_up_network',
                'note_progress', 'end_network'],
    'prompts': ['send', 'detect_prompt', 'extract_draft', 'own_answer', 'handle_prompt',
                'review_prompt', 'review_plan_file', 'process_inbox', 'take_stop', 'take_switch',
                'take_answer', 'queue_answer_line', 'deliver', 'set_deadline', 'check_deadline',
                'extend_pending', 'answer_at_deadline'],
    'progress': ['plan_progress', 'task_position', 'announce_step', 'agent_activity_age',
                 'heartbeat', 'git_here', 'new_commits', 'track_progress', 'flush_done',
                 'commit_changes', 'emit_done', 'end_waits', 'emit_waiting', 'report_stop'],
    'attention': ['needs_chat', 'check_wake', 'left_to_wake_up', 'late_end', 'left_to_idle_wake',
                  'superseded_in_flow', 'linger'],
    'survive': ['start_watch', 'watch_checkout', 'worktree_gone', 'leave_worktree',
                'records_lost', 'check_loss', 'restore_records', 'reopen_log', 'rewrite_events',
                'rewrite_shims', 'give_up_state', 'give_up_worktree'],
    'restore': ['prior_state', 'drop_ended_state', 'restore_state', 'report_restart',
                'release_dropped_login', 'other_account', 'report_restored', 'match_restored',
                'settle_question'],
    'decision': ['decide_env', 'start_decision', 'run_decide', 'end_decision'],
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

    def test_every_import_is_the_standard_library_or_the_package(self):
        # Python 3.10 and newer can check the list itself
        self.assertLessEqual(STANDARD_MODULES,
                             getattr(sys, 'stdlib_module_names', STANDARD_MODULES))
        allowed = STANDARD_MODULES | {'autopilot_driver'}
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

    def test_no_file_imports_itself_through_other_files(self):
        imports = file_imports()
        self.assertEqual(len(imports), len(package_modules()))
        self.assertLess({'common', 'supervisor.prompts', 'supervisor.restore'},
                        imports['supervisor.core'])
        self.assertIsNone(import_cycle(imports))

    def test_the_finder_of_import_cycles(self):
        init = 'sub/__init__.py'
        cases = (
            ({'a.py': 'from . import b', 'b.py': 'from .a import x'}, ['a', 'b', 'a']),
            ({'a.py': 'import os, pkg.b', 'b.py': 'from pkg import a'}, ['a', 'b', 'a']),
            ({'a.py': 'from .a import x'}, ['a', 'a']),
            ({'a.py': 'def f():\n    from . import b', 'b.py': 'from . import c',
              'c.py': 'try:\n    from .a import x\nexcept ImportError:\n    pass'},
             ['a', 'b', 'c', 'a']),
            # inside a package, to its __init__ and through the package around it
            ({init: '', 'sub/x.py': 'from . import y', 'sub/y.py': 'from .x import z'},
             ['sub.x', 'sub.y', 'sub.x']),
            ({init: 'from .x import z', 'sub/x.py': 'from . import helper'},
             ['sub', 'sub.x', 'sub']),
            ({init: 'from ..a import z', 'sub/x.py': '', 'a.py': 'from .sub.x import z'},
             ['a', 'sub', 'a']),
            ({init: '', 'sub/x.py': 'from .. import a', 'a.py': 'from .sub import x'},
             ['a', 'sub.x', 'a']),
            # no cycle: a module with the same name one folder up, and another library
            ({init: 'from .x import z', 'sub/x.py': 'from ..x import z\nfrom a import b',
              'x.py': 'import a', 'a.py': 'from .sub import x\nfrom . import x'}, None),
        )
        for files, cycle in cases:
            with self.subTest(files=files), tempfile.TemporaryDirectory() as tmp:
                package = Path(tmp) / 'pkg'
                for name, text in {'__init__.py': '', **files}.items():
                    (package / name).parent.mkdir(parents=True, exist_ok=True)
                    (package / name).write_text(text, encoding='utf-8')
                self.assertEqual(import_cycle(file_imports(package)), cycle)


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
        + sorted(SKILLS.glob('autopilot-design/references/*.md')) \
        + sorted(SKILLS.glob('autopilot-setup/references/*.md'))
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

    def test_each_command_of_the_parser_is_in_driver_md(self):
        documented = {' '.join(words) for words, _ in documented_commands()}
        for name, parser in self.top.items():
            if name.startswith('_'):  # the driver starts it itself
                continue
            for full in [f'{name} {sub}' for sub in subparsers(parser)] if name in GROUPS else [name]:
                with self.subTest(command=full):
                    self.assertIn(full, documented)

    def test_the_readme_names_each_module(self):
        text = (ROOT / 'autopilot/README.md').read_text(encoding='utf-8')
        table = text.split('### Code Layout', 1)[1].split('\n## ', 1)[0]
        for path in package_modules():
            if path.stem != '__init__':
                with self.subTest(module=path.relative_to(PACKAGE).as_posix()):
                    self.assertIn(f'`{path.stem}`', table)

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

    def test_every_relative_path_a_setup_reference_names_exists(self):
        found = [(path, rel) for path in sorted(SKILLS.glob('autopilot-setup/references/*.md'))
                 for rel in SKILL_PATH_RE.findall(path.read_text(encoding='utf-8'))
                 if rel.startswith('../')]
        self.assertIn('repo-config.md', {path.name for path, _ in found})
        for path, rel in found:  # a reference starts a path at its own folder
            with self.subTest(reference=path.name, path=rel):
                self.assertTrue((path.parent / rel).exists(), f'{path.name}: {rel}')

    def test_the_orchestrator_skill_links_its_new_references(self):
        text = (SKILLS / 'autopilot/SKILL.md').read_text(encoding='utf-8')
        for name in ('orchestrator.md', 'backlog.md', 'docs-layout.md'):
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
        from autopilot_driver import (
            acctswitch, control, delivery, designstart, epicmerge, publish, runcmd, steps,
            wakeplan)
        code = {runcmd.NEW_WORKTREE_STEPS, publish.PUBLISH_STEPS, designstart.DESIGN_START_STEPS,
                steps.DESIGN_WORKTREE_STEPS, runcmd.RUN_STEP_STEPS, epicmerge.MERGE_STEPS,
                delivery.ANSWER_STEPS, control.RESUME_STEPS, acctswitch.SWITCH_STEPS,
                wakeplan.STEPS}
        text = DRIVER_DOC.read_text(encoding='utf-8')
        table = text.split('### The Journaled Operations', 1)[1].split('\n#', 1)[0]
        rows = [line for line in table.splitlines() if line.startswith('|')][2:]
        documented = {tuple(re.findall(r'`([a-z-]+)`', row.split('|')[3])) for row in rows}
        self.assertEqual(len(rows), len(code))
        self.assertEqual(documented, code)


TEST_ONLY_HOOKS = re.compile(
    r'\b(AUTOPILOT_CRASH_AT|AUTOPILOT_END_STAGES|AUTOPILOT_LOCK_STALE|AUTOPILOT_MIRROR_FENCE|'
    r'AUTOPILOT_NET_CHECK|AUTOPILOT_WATCHDOG)\b')


class TestOnlyHooksStayHidden(unittest.TestCase):
    """The hooks of TEST_ONLY_HOOKS are for the tests: driver.md documents them as test-only
    hooks, and no skill, --help text or config template offers them to a user."""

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

    def test_driver_md_documents_each_hook_as_test_only(self):
        text = DRIVER_DOC.read_text(encoding='utf-8')
        hooks = text.split('### Test-Only Hooks', 1)[1].split('\n#', 1)[0]
        for name in ('AUTOPILOT_CRASH_AT', 'AUTOPILOT_END_STAGES', 'AUTOPILOT_LOCK_STALE',
                     'AUTOPILOT_MIRROR_FENCE', 'AUTOPILOT_NET_CHECK', 'AUTOPILOT_WATCHDOG'):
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


def file_imports(package=PACKAGE):
    """{file: the files of the package that it imports}, also inside a function. The name of a file
    is its path with dots: `supervisor.core`, `supervisor` (its __init__.py) and '' (the package)."""
    files = {}
    for path in sorted(package.rglob('*.py')):
        parts = path.relative_to(package).with_suffix('').parts
        files[parts[:-1] if path.stem == '__init__' else parts] = path

    def targets(node, home):
        """The files that one statement of a file in the package home names."""
        if isinstance(node, ast.Import):
            names = [tuple(alias.name.split('.')) for alias in node.names]
            return [name[1:] for name in names if name[0] == package.name]
        base = tuple(node.module.split('.')) if node.module else ()
        if node.level:
            base = home[:len(home) - node.level + 1] + base
        elif base[0] == package.name:
            base = base[1:]
        else:
            return []
        return [(*base, alias.name) if (*base, alias.name) in files else base
                for alias in node.names]

    out = {}
    for name, path in files.items():
        home, found = name if path.stem == '__init__' else name[:-1], set()
        for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'), str(path))):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                for target in targets(node, home):
                    # Python also runs the __init__.py of each package that the file is not in
                    found.update(target[:n] for n in range(1, len(target)) if target[:n] != name[:n])
                    found.add(target)
        out['.'.join(name)] = {'.'.join(target) for target in found}
    return out


def import_cycle(imports):
    """The files of one import cycle, with the first one again at the end; None without a cycle."""
    clean = set()

    def follow(name, way):
        if name in way:
            return [*way[way.index(name):], name]
        for other in sorted(imports.get(name, ())) if name not in clean else ():
            found = follow(other, [*way, name])
            if found:
                return found
        clean.add(name)
        return None

    return next(filter(None, (follow(name, []) for name in sorted(imports))), None)


def package_imports():
    """{module: package modules it imports}; the supervisor package counts as one module."""
    out = {}
    for name, found in file_imports().items():
        if name:
            out.setdefault(name.split('.')[0], set()).update(
                other.split('.')[0] for other in found if other)
    return out


class RouteAgentDocs(unittest.TestCase):
    """The driver reference describes `AP route-agent`. The orchestrator starts no worker (Story
    14), so it names the route of the decision model instead."""

    def text(self, name):
        return (SKILLS / 'autopilot/references' / name).read_text(encoding='utf-8')

    def test_the_driver_names_the_command_and_its_flags(self):
        text = self.text('driver.md')
        self.assertIn('route-agent', text)
        for flag in ('--flow', '--role', '--type', '--brief-file', '--host'):
            self.assertIn(flag, text)
        for value in ('watch', 'plan', 'run', 'review'):
            self.assertIn(value, text)
        self.assertNotIn('route-agent', self.text('orchestrator.md'))
        parser = subparsers(build_parser())['route-agent']
        flags = {o for a in parser._actions for o in a.option_strings}
        for flag in ('--flow', '--role', '--type', '--brief-file', '--host'):
            self.assertIn(flag, flags)

    def test_the_allowed_types_in_the_docs_are_the_types_of_the_parser(self):
        parser = subparsers(build_parser())['route-agent']
        action = next(a for a in parser._actions if '--type' in a.option_strings)
        self.assertEqual(sorted(action.choices), ['plan', 'review', 'run', 'watch'])
        self.assertIn('watch\\|plan\\|run\\|review', self.text('driver.md'))

    def test_the_orchestrator_names_the_route_of_each_decision_model(self):
        text = ' '.join(self.text('orchestrator.md').split())
        self.assertIn('with no cache between starts', text)
        self.assertIn('"Routing of a Decision Model" in `driver.md`', text)
        self.assertNotIn('briefs/<label>.md', text)
        self.assertNotIn('first brief decides', text)
        self.assertIn('--timeout 60', text)  # the watcher of a host with no background command

    def test_the_watch_rule_is_in_the_references(self):
        for name in ('orchestrator.md', 'driver.md'):
            with self.subTest(doc=name):
                text = self.text(name).replace('\n', ' ')
                self.assertIn('watch', text)
        driver = self.text('driver.md')
        self.assertIn('`haiku`', driver)
        self.assertIn('gpt-6-luna', driver)


# what each item of `flow recover` can ask for; recover.py and recovertext.py write these words
RECOVER_ACTIONS = ('finish-op', 'watch', 'resume', 'continue', 'new-worker', 'blocked')
# the actions of the old worker path only (`driver_steps = off`, backlog item
# 20261211-autopilot-remove-the-worker-path-code.md): no reference documents them
WORKER_ACTIONS = ('new-worker',)
# the texts of `flow recover` that a chat meets with the conductor (Story 14), and where the code
# writes each one
RECOVER_WORDS = {'run here': 'recovertext.py', 'nothing to recover': 'recovertext.py',
                 'its conductor runs it': 'recover.py', 'its conductor stopped': 'recover.py'}
# the texts for a chat worker of the old path: the orchestrator names none of them
WORKER_WORDS = ('start worker', 'lives: send it this brief', 'was silent since the account change',
                'start no new worker', 'flow release')


class RecoveryDocs(unittest.TestCase):
    """The references send a kill to `AP flow recover` and `AP resume`."""

    def text(self, name):
        return (SKILLS / 'autopilot/references' / name).read_text(encoding='utf-8')

    def section(self, name, heading):
        """The text under a heading, to the next heading of its level or above, in one line."""
        head, _, body = self.text(name).partition(f'\n{heading}\n')
        self.assertTrue(body, f'{name} has no {heading!r}')
        level = len(heading) - len(heading.lstrip('#'))
        return ' '.join(re.split(rf'\n#{{1,{level}}} ', body)[0].split())

    def test_no_reference_commits_before_a_resume(self):
        docs = sorted((ROOT / 'autopilot').rglob('*.md')) + package_modules()
        self.assertGreater(len(docs), 50)
        for path in docs:
            with self.subTest(file=path.name):
                text = ' '.join(path.read_text(encoding='utf-8').split())
                self.assertNotIn('wip: autopilot recovery', text)
        for name, heading in (('recovery.md', '### Exact Resume Lost'),
                              ('driver.md', '### Resume and Recovery')):
            body = self.section(name, heading)
            self.assertIn('no commit, no rebase and no plan edit', body)
            self.assertIn('exact resume lost: ', body)

    def test_the_orchestrator_recovers_the_flow_with_flow_recover(self):
        body = self.section('orchestrator.md', '## Recover the Flow')
        self.assertIn('`AP flow recover --flow <flow>` reads the state and changes nothing', body)
        self.assertIn('Write no command by hand', body)
        self.assertIn('exact resume lost: <reason>', body)
        self.assertIn('run `AP flow conduct --flow <flow>` in the background', body)
        self.assertNotIn('flow status', body)
        self.assertIn('| `LOST`, `NO WORKER`, `QUIET WORKER` | Run `AP flow recover --flow <flow>`',
                      self.section('orchestrator.md', '## Watch the Flow'))

    def test_the_orchestrator_knows_every_text_of_flow_recover(self):
        body = self.section('orchestrator.md', '## Recover the Flow')
        for word, module in RECOVER_WORDS.items():
            with self.subTest(word=word):
                self.assertIn(word, (PACKAGE / module).read_text(encoding='utf-8'))
                self.assertIn(word, body)
        text = self.text('orchestrator.md')
        for word in WORKER_WORDS:
            with self.subTest(word=word):
                self.assertNotIn(word, text, 'a text of the old worker path')

    def test_recovery_md_has_every_action_of_flow_recover(self):
        code = (PACKAGE / 'recover.py').read_text(encoding='utf-8')
        body = self.section('recovery.md', '## After a Kill')
        self.assertIn('AP flow recover --flow <flow>', body)
        self.assertIn('for a run and for a plan session', body)
        for action in RECOVER_ACTIONS:
            with self.subTest(action=action):
                self.assertIn(f"'{action}'", code)
                if action in WORKER_ACTIONS:
                    self.assertNotIn(f'`{action}`', body)
                else:
                    self.assertIn(f'`{action}`', body)
        table = self.section('recovery.md', '## Flows, Workers and Conflicts')
        for problem in ('The chat ends while the flow runs', '`LOST session`',
                        '`NO WORKER` or `QUIET WORKER`'):
            row = next(r for r in self.text('recovery.md').splitlines()
                       if r.startswith('|') and problem in r)
            with self.subTest(problem=problem):
                self.assertIn('`AP flow recover --flow <flow>`', row)
                self.assertIn(' '.join(row.split()), table)

    def test_the_restored_state_is_for_a_lost_session_only(self):
        from autopilot_driver.supervisor import restore
        body = self.section('recovery.md', '### What a Resume Restores')
        self.assertIn('For a lost session only', body)
        self.assertIn('`stopped` or `failed` restores nothing', body)
        for part in ('| Limit wait |', '| Queued stop |', '| Open prompt |', '| Counters |'):
            self.assertIn(part, body)
        driver = self.section('driver.md', '### Resume and Recovery')
        for key in restore.RESTORED_KEYS:
            with self.subTest(key=key):
                self.assertIn(f'`{key}`', driver)

    def test_the_brief_names_no_reference_and_no_agent(self):
        # the brief of the old worker path keeps its facts; its reference file is gone (Story 14)
        from autopilot_driver import recoverbrief
        source = inspect.getsource(recoverbrief)
        names = re.findall(r"\('([a-z ]+)', ", inspect.getsource(recoverbrief.brief))
        self.assertIn('open questions', names)
        self.assertNotIn('agent type', names)
        for words in ('references/', 'agent_type', 'autopilot:'):
            with self.subTest(words=words):
                self.assertNotIn(words, source)
        body = self.section('monitoring.md', '### A Lost Supervisor')
        self.assertIn('`AP resume <session>` takes a run or a plan session', body)

    def test_resume_takes_a_plan_session_in_the_control_reference(self):
        body = ' '.join(self.text('control.md').split())
        self.assertIn('`AP resume <session>` (a run or a plan session)', body)
        self.assertIn('AP flow recover --flow <flow>', body)

    def test_the_readme_has_the_recovery_commands_and_the_restored_state(self):
        readme = (ROOT / 'autopilot/README.md').read_text(encoding='utf-8')
        rows = [r for r in readme.splitlines() if r.startswith('|')]
        command = next(r for r in rows if r.startswith('| `flow recover` |'))
        for action in RECOVER_ACTIONS:
            with self.subTest(action=action):
                self.assertIn(f'`{action}`', command)
        self.assertIn('a run or a plan session', next(r for r in rows
                                                      if r.startswith('| `resume` |')))
        self.assertIn('`AP flow recover`', next(r for r in rows
                                                if r.startswith('| A session is lost |')))
        body = self.section(ROOT / 'autopilot/README.md', '### After a Kill')
        self.assertIn('AP flow recover --flow <flow>', body)
        self.assertIn('AP resume <session>', body)
        for part in ('A usage-limit wait', 'A queued "stop after this task"', 'An open question',
                     'The restart counters'):
            with self.subTest(state=part):
                self.assertIn(f'| {part} |', body)
        self.assertIn('`stopped` or `failed` restores nothing', body)
        self.assertIn('exact resume lost: <reason>', body)

    def test_the_code_layout_has_the_recovery_modules(self):
        levels = layout_levels()
        self.assertLess(levels['recover'], levels['flowwatch'])  # it imports flowwatch
        self.assertLess(levels['recovertext'], levels['recover'])  # it imports recover
        self.assertLess(levels['flowwatch'], levels['flowtext'])  # no cycle: flowtext is below
        self.assertLess(levels['supervisor'], levels['questions'])  # restore imports questions
        table = self.section('driver.md', '## Code Layout')
        for path in package_modules():
            name = path.relative_to(PACKAGE).as_posix()
            if name != '__init__.py':
                with self.subTest(module=name):
                    self.assertIn(f'| `{name}` |', table)


class WatchdogDocs(unittest.TestCase):
    """The references and the README describe the watchdog as the code has it."""

    text, section = RecoveryDocs.text, RecoveryDocs.section

    def test_driver_md_has_each_watchdog_command(self):
        documented = {' '.join(words) for words, _ in documented_commands()}
        commands = subparsers(subparsers(build_parser())['watchdog'])
        self.assertEqual({c for c in documented if c.startswith('watchdog ')},
                         {f'watchdog {name}' for name in commands})

    def test_driver_md_has_the_fixed_values(self):
        from autopilot_driver import watchdog
        body = self.section('driver.md', '### The Watchdog')
        for row in (f'| {watchdog.CHECK_S // 60} min | From one check to the next |',
                    f'| {watchdog.START_GRACE_S // 60} min | A younger session starts now',
                    f'| {watchdog.LIMIT_MARGIN_S // 60} min | Margin after the reset',
                    f'| {watchdog.CHILD_TIMEOUT_S // 60} min | Longest time of the `resume`',
                    f'| {watchdog.MAX_RESTARTS} | Restarts with no progress',
                    f'| {watchdog.MAX_CRASHES} | Crashes of the child',
                    f'| {watchdog.IDLE_S // 60} min | The watchdog ends'):
            with self.subTest(row=row):
                self.assertIn(row, body)

    def test_driver_md_has_the_state_files(self):
        from autopilot_driver import guard, watchdogjob
        body = self.section('driver.md', '### The Watchdog')
        for name in (f'sessions/<id>/{guard.GUARD_FILE}', f'sessions/<id>/{guard.MOVE_LOCK}',
                     *(f'watchdog/{name}' for name in (
                         'run.lock', 'state.json', 'watchdog.log', 'job.json', 'env.json',
                         'install.lock', 'errors.json', 'output.log'))):
            with self.subTest(file=name):
                self.assertIn(f'| `{name}` |', body)
        for name in watchdogjob.ENV_NAMES:
            with self.subTest(variable=name):
                self.assertIn(f'`{name}`', body)

    def test_driver_md_has_the_event_the_lock_and_the_crash_points(self):
        driver = self.text('driver.md')
        self.assertIn('`supervisor-restarted` (old, new', driver)
        self.assertIn('move.lock', self.section('driver.md', '### Journals and Step Markers'))
        hooks = self.section('driver.md', '### Test-Only Hooks')
        code = (PACKAGE / 'watchdog.py').read_text(encoding='utf-8')
        points = re.findall(r"crash_point\('([^']+)'\)", code)
        self.assertEqual(len(points), 2)
        for point in points:
            with self.subTest(point=point):
                self.assertIn(f'`{point}`', hooks)

    def test_the_chat_wake_cron_is_not_the_watchdog(self):
        docs = sorted((ROOT / 'autopilot').rglob('*.md'))
        self.assertGreater(len(docs), 20)
        for path in docs:
            with self.subTest(file=path.name):
                text = ' '.join(path.read_text(encoding='utf-8').split())
                self.assertNotIn('watchdog cron', text.lower())
                self.assertNotIn('No automatic restart exists', text)
        self.assertIn('chat wake cron', self.section('control.md', '### The Watchdog'))
        self.assertIn('chat wake cron', self.text('hosts.md'))

    def test_the_readme_has_the_job_of_each_system_and_the_two_commands(self):
        body = self.section(ROOT / 'autopilot/README.md', '### The Watchdog')
        for text in ('| macOS |', '| Linux |', '| Windows |', '`AP watchdog status`',
                     '`AP watchdog stop`'):
            with self.subTest(text=text):
                self.assertIn(text, body)

    def test_the_fixed_error_of_a_used_budget_has_its_recovery_row(self):
        from autopilot_driver import watchdog
        self.assertIn(f'| `the watchdog restarted this work {watchdog.MAX_RESTARTS} times with no '
                      'progress` |', self.section('recovery.md', '## Known Problems'))


class FlowEndAndNetworkDocs(unittest.TestCase):
    """The README and driver.md describe the end of a flow, a lost network and an idle flow."""

    text, section = RecoveryDocs.text, RecoveryDocs.section
    README = ROOT / 'autopilot/README.md'

    def test_the_readme_has_the_done_state_and_the_completed_epics(self):
        from autopilot_driver import layout
        body = self.section(self.README, '## The End of a Flow')
        for text in ('| The flow is `done` |', 'stops its watcher', '`AP flow done --flow <flow>`',
                     f'`{layout.DESIGNS_COMPLETED}/`', 'A new run, also after `AP resume`, opens it'):
            with self.subTest(text=text):
                self.assertIn(text, body)
        self.assertIn(f'| `{layout.DESIGNS_COMPLETED}/` |',
                      self.section(self.README, '## Docs Layout'))
        commands = self.section(self.README, '### Driver Commands')
        for command in ('flow done', 'mark-reported --flow'):
            with self.subTest(command=command):
                self.assertIn(f'| `{command}` |', commands)

    def test_the_readme_has_the_network_wait_and_the_idle_wake_up(self):
        from autopilot_driver import idlewake
        from autopilot_driver.supervisor import network
        body = self.section(self.README, '### Sleep and Network Loss')
        for text in (f'after {network.FIRST_PAUSE_S} seconds',
                     f'pauses of up to {network.LONGEST_PAUSE_S // 60} minutes',
                     f'After {network.LONGEST_WAIT_S // 3600} hours with no progress',
                     f'After {idlewake.IDLE_S // 60} minutes the watchdog sends a wake line, then '
                     f'{idlewake.RESENDS} more, {idlewake.RESEND_S // 60} minutes apart',
                     f'no activity for {idlewake.OLD_S // 3600} hours', 'no restart used'):
            with self.subTest(text=text):
                self.assertIn(text, body)
        self.assertIn('| A wait for the network |', self.section(self.README, '### After a Kill'))

    def test_driver_md_has_each_state_of_a_flow_and_each_record_of_its_end(self):
        from autopilot_driver import flows
        start = next(line for line in self.text('driver.md').splitlines()
                     if line.startswith('| `flow start '))
        for name in ('active', *flows.QUIET_STATES, 'reported', 'reopened'):
            with self.subTest(name=name):
                self.assertIn(f'`{name}`', start)

    def test_driver_md_has_the_restart_rule_of_a_lost_network(self):
        from autopilot_driver.supervisor import network
        self.assertIn('| network | a network error of the Claude or Codex CLI |',
                      self.section('driver.md', '## Restart Policy'))
        self.assertIn(f'`no network for {network.LONGEST_WAIT_S // 3600} hours` '
                      '(`category: network`)', self.section('driver.md', '## The `wait` Report'))

    def test_each_heading_of_a_reference_is_there_once(self):
        # the references name a part by its heading
        for path in sorted(SKILLS.rglob('references/*.md')):
            text = re.sub(r'(?ms)^ *(`{3,}).*?^ *\1`*$', '', path.read_text(encoding='utf-8'))
            headings = re.findall(r'(?m)^#{1,6} .+$', text)
            with self.subTest(file=path.relative_to(SKILLS).as_posix()):
                self.assertEqual([h for h in headings if headings.count(h) > 1], [])


class AccountSwitchDocs(unittest.TestCase):
    """The references follow a change of the chat account, and never wait for the old reset."""

    text, section = RecoveryDocs.text, RecoveryDocs.section
    OUTCOMES = {'moved', 'blocked', 'held', 'failed', 'ended', 'long-limit'}

    def test_each_outcome_of_a_session_is_documented(self):
        from autopilot_driver import acctswitch as code
        self.assertEqual(self.OUTCOMES, {code.MOVED, code.BLOCKED, code.HELD, code.FAILED,
                                         code.ENDED, code.LONG_LIMIT})
        driver = self.section('driver.md', '### The Account Switch')
        chat = self.section('orchestrator.md', '## After an Account Change')
        for outcome in self.OUTCOMES:
            with self.subTest(outcome=outcome):
                self.assertIn(f'| `{outcome}` |', driver)
                self.assertIn(f'| `{outcome.upper()}` |', chat)

    def test_the_stored_keys_and_files_are_documented(self):
        from autopilot_driver import account, chataccount, switchreport
        old = {'claude_config_dir': '/a', 'codex_home': 'default', 'orca_profile': 'default',
               'account_id': 'unknown'}
        info = {}
        for record in (old, dict(old, claude_config_dir='/b')):
            chataccount.note_account(info, record, 'chat')
        self.assertIn('account_switch', info)
        record = self.section('driver.md', '## The Account Record')
        fields = [field for part in account.PARTS.values() for field in part]
        for name in (*info, *fields, chataccount.CHAT_ACCOUNT):
            with self.subTest(name=name):
                self.assertRegex(record, rf'[`{{ ]{re.escape(name)}[`,}}]')
        switch = self.section('driver.md', '### The Account Switch')
        for key in (*info['account_switch'], 'settled'):
            with self.subTest(key=key):
                self.assertIn(f'| `{key}` |', switch)
        for name in (chataccount.SWITCH_FILE, chataccount.MOVE_LOCK, switchreport.SEEN):
            with self.subTest(file=name):
                self.assertIn(f'{name}`', switch)

    def test_each_crash_point_of_the_switch_is_documented(self):
        from autopilot_driver import acctswitch, journal
        body = self.section('driver.md', '### The Account Switch After a Kill')
        self.assertEqual(re.findall(r'\| `(account-switch\.[^`]+)` \|', body), journal.crash_points(
            acctswitch.KIND, [f'{step}-<session>' for step in acctswitch.SWITCH_STEPS]))

    def test_a_chat_that_comes_back_checks_the_account_then_the_quota(self):
        rule = self.section('limits.md', '## Check the Account First')
        places = [rule.index(text) for text in (
            '1. **Account:** run `AP flow next --flow <flow> --timeout 0`',
            '2. **Quota:** run `AP quota-probe`',
            '3. **Continue:** run `AP flow recover --flow <flow>`')]
        self.assertEqual(places, sorted(places))
        for body in (rule, self.section('orchestrator.md', '## Reattach'),
                     self.section('recovery.md', '## After a Kill')):
            for part in ('new chat', '"Continue where you left off"', 'wake-up'):
                self.assertIn(part, body)
        for name in ('orchestrator.md', 'recovery.md', 'control.md'):
            with self.subTest(file=name):
                self.assertIn('"Check the Account First" in `limits.md`',
                              ' '.join(self.text(name).split()))

    def test_after_a_change_nobody_waits_for_the_old_reset(self):
        for name in ('orchestrator.md', 'recovery.md', 'control.md'):
            body = self.section(name, '## After an Account Change')
            with self.subTest(file=name):
                self.assertRegex(body, 'Do not wait for the reset of the old account')
                if name != 'control.md':  # it sends a long limit to the line of the block
                    self.assertIn('does not move by itself', body)
                    self.assertIn('`AP resume <session>`', body)
        for name in ('recovery.md', 'control.md'):
            with self.subTest(file=name):
                self.assertRegex(self.section(name, '## After an Account Change'),
                                 'Do not run [^.]*`AP resume`[^.]* that the driver moves')
        self.assertIn('It does not move by itself. Run `AP resume <session>`',
                      self.section('limits.md', '## Check the Account First'))
        self.assertIn('| `ACCOUNT CHANGED: <old> → <new> ...` |',
                      self.section('orchestrator.md', '## Watch the Flow'))

    def test_the_watcher_of_a_session_follows_its_new_id(self):
        self.assertIn('AP next <new id> --catch-up',
                      self.section('control.md', '## After an Account Change'))

    def test_the_report_has_one_line_for_each_change(self):
        self.assertIn('`switches`, one entry for each change of the chat account',
                      self.section('report.md', '## Gather'))
        line = next(x for x in self.text('report.md').splitlines()
                    if x.startswith('**Account change:**'))
        self.assertIn('one line for each entry of `switches`', line)

    def test_the_readme_has_the_change_in_short_form(self):
        body = self.section(ROOT / 'autopilot/README.md', '### After an Account Change')
        self.assertIn('`AP resume <session>`', body)
        self.assertIn('never stores the id, the email or a token', body)

    def test_the_test_rules_name_the_temporary_home(self):
        rules = self.section(ROOT / 'AGENTS.md', '## Autopilot Test Isolation')
        self.assertIn('`tests/temp_home.py`', rules)
        self.assertTrue((ROOT / 'tests/temp_home.py').is_file())

    def test_no_test_replaces_the_sleep_of_the_time_module(self):
        # a subprocess that a test waits for sleeps with it too: under load that moves a fake clock
        shared = re.compile(r"patch\.object\(\s*(?:\w+\.)*time,\s*'sleep'|patch\('time\.sleep'")
        found = [path.name for path in sorted((ROOT / 'tests').glob('*.py'))
                 if shared.search(path.read_text(encoding='utf-8'))]
        self.assertEqual(found, [])
        self.assertIn('`own_sleep`', self.section(ROOT / 'AGENTS.md', '## Autopilot Test Isolation'))


class ChangeRequestDocs(unittest.TestCase):
    """driver.md and limits.md describe the change requests as the code has them (Story 13)."""

    text, section = RecoveryDocs.text, RecoveryDocs.section

    def body(self):
        return self.section('driver.md', '## Change Requests')

    def test_the_section_has_each_state_reason_phase_and_field(self):
        from autopilot_driver import changerun, changes, conductrec
        body = self.body()
        for name in (*changes.REASONS, *conductrec.CHANGE_PHASES):
            with self.subTest(row=name):
                self.assertIn(f'| `{name}` |', body)
        for name in (*changes.STATES, *conductrec.CHANGE_DEFAULTS, changes.BLOCK, changerun.EVENT,
                     f'flows/<flow>/{changes.RECORD}', f'flows/<flow>/{changes.LOCK}',
                     f'flows/<flow>/{changerun.COPIES}/<id>/<story>.md',
                     f'at most {changes.TEXT_CHARS} characters'):
            with self.subTest(name=name):
                self.assertIn(name, body)

    def test_the_section_has_the_update_lines_of_the_code(self):
        from autopilot_driver import changes
        rows = changes.update_lines('flow-1', [
            {'id': 'c7', 'story': '3', 'state': 'recorded'},
            {'id': 'c7', 'story': '3', 'state': 'applied', 'task': 4},
            {'id': 'c7', 'story': '3', 'state': 'refused', 'reason': 'no-edit'}])
        self.assertEqual(len(rows), 3)
        for row, names in zip(rows, ((), (('Task 4', 'Task <n>'),),
                                     (('no-edit', '<reason class>'),))):
            for value, name in (('flow-1.c7', '<flow>.c<N>'), ('Story 3', 'Story <id>'), *names):
                row = row.replace(value, name)
            with self.subTest(row=row):
                self.assertIn(f'| `{row}` |', self.body())

    def test_the_section_has_each_crash_point(self):
        from autopilot_driver import changeresume, changerun
        points = (*changerun.CRASH_POINTS, *changeresume.CRASH_POINTS)
        self.assertEqual(sorted(set(re.findall(r'`(change\.[a-z]+)`', self.body()))),
                         sorted(points))

    def test_the_decision_model_has_the_row_of_plan_change(self):
        from autopilot_driver import changerun, decidejob
        self.assertTrue(decidejob.EVENTS[changerun.EVENT].skill)
        self.assertIn('| `plan-change` | `story`, `file` (the plan) | Not allowed | The plan '
                      'differs', self.section('driver.md', '## The Decision Model'))

    def test_limits_md_has_the_one_commit_before_a_resume(self):
        body = self.section('limits.md', '## The Session Resume')
        self.assertIn('it makes no commit before a restart', body)  # the rule stays
        self.assertIn('A change request of the user ("Change Requests" in `driver.md`) does both '
                      'on purpose', body)
        self.assertIn('makes one commit of the plan path for each change', body)
        self.assertIn('no session resume is lost. No fetch, pull, rebase or merge of the base '
                      'happens.', body)


# the modules that may name Orca, the terminal app: each one works without it too
ORCA_MODULES = {'wake', 'account', 'hostenv', 'probe', 'jobs', 'chataccount', 'cli', 'watchdog',
                'watchdogjob', 'wakeplan', 'wakecmd', 'supervisor/attention', 'doctor'}
# the tools of one agent host that a text can name with no other mark
HOST_TOOL_RE = re.compile(
    r'\b(AskUserQuestion|CronCreate|CronDelete|CronList|PushNotification|ScheduleWakeup|SendMessage|'
    r'TaskOutput|TaskStop|TodoWrite|ToolSearch|WebFetch|WebSearch|run_in_background|subagent_type|'
    r'apply_patch|exec_command|request_user_input|spawn_agent|update_plan|wait_agent|write_stdin)\b')
# a tool with a name of one common word counts as `Name` and as "the Name tool"
WORD_TOOL_RE = re.compile(r'`(Agent|Bash|Edit|Glob|Grep|Monitor|Read|Skill|Task|Write)`|'
                          r'\b(Agent|Bash|Edit|Glob|Grep|Monitor|Read|Skill|Task|Write) tool\b')
# `TwoWords` in a skill is a host tool, when it is no name of the driver and none of these examples
CODE_NAME_RE = re.compile(r'`([A-Z][a-z]+(?:[A-Z][a-z]+)+)`')
EXAMPLE_NAMES = {'SaveDigest', 'TriggerDigest'}
# the last column of a table in hosts.md that says what a host without the tool does
FALLBACK_HEADS = ('Fallback', 'When missing', 'Another host or terminal')


def host_tools(text, code):
    """The host tools that a skill or a reference names. code: the source of the driver."""
    found = set(HOST_TOOL_RE.findall(text))
    found.update(a or b for a, b in WORD_TOOL_RE.findall(text))
    found.update(name for name in CODE_NAME_RE.findall(text)
                 if name not in EXAMPLE_NAMES and not re.search(rf'\b{name}\b', code))
    for line in re.findall(r'(?m)^allowed-tools: (.+)$', text):
        found.update(name.strip() for name in line.split(','))
    return found


def fallback_rows(text):
    """The cells before the fallback, as one text, of each table row of hosts.md that has one."""
    head = None
    for line in text.splitlines():
        if not line.startswith('|'):
            head = None
            continue
        cells = [cell.strip() for cell in line.replace('\\|', '/').strip('|').split('|')]
        if head is None:
            head = cells[-1]
        elif head in FALLBACK_HEADS and cells[-1].strip('-— '):
            yield ' '.join(cells[:-1])


class AnyTerminalAndHost(unittest.TestCase):
    """Autopilot needs no Orca and no tool of one agent host."""

    text, section = RecoveryDocs.text, RecoveryDocs.section

    def modules_with(self, pattern):
        return {path.relative_to(SCRIPTS).with_suffix('').as_posix().replace('autopilot_driver/', '')
                for path in [ENTRY, *package_modules()]
                if re.search(pattern, path.read_text(encoding='utf-8'))}

    def test_only_the_listed_modules_name_orca(self):
        named = self.modules_with('(?i)orca')
        self.assertIn('wake', named)
        self.assertEqual(sorted(named - ORCA_MODULES), [])

    def test_the_host_table_is_the_only_place_of_the_host_variables(self):
        names = {name for host in hostenv.HOSTS
                 for name in (*host.markers, *host.sandbox, *host.no_network, host.session_id)
                 if name}
        self.assertIn('CODEX_THREAD_ID', names)
        for name in sorted(names):
            with self.subTest(variable=name):
                # capabilities: the sandbox check of the Codex CLI, also in another host
                self.assertLessEqual(self.modules_with(rf'\b{name}\b'),
                                     {'hostenv'} | ({'capabilities'} if name == 'CODEX_SANDBOX'
                                                    else set()))

    def test_each_host_tool_has_a_row_with_a_fallback(self):
        code = '\n'.join(path.read_text(encoding='utf-8') for path in package_modules())
        rows = list(fallback_rows(self.text('hosts.md')))
        self.assertGreater(len(rows), 10)
        used = {}
        for path in sorted(SKILLS.rglob('*.md')):
            for name in host_tools(path.read_text(encoding='utf-8'), code):
                used.setdefault(name, path.relative_to(SKILLS).as_posix())
        # no `SendMessage` since Story 14: no chat continues a worker subagent
        self.assertLess({'Agent', 'AskUserQuestion', 'Bash', 'CronDelete', 'run_in_background'},
                        set(used))
        self.assertNotIn('SendMessage', used)
        for name, path in sorted(used.items()):
            with self.subTest(tool=name, named_in=path):
                self.assertTrue(any(re.search(rf'\b{name}\b', row) for row in rows),
                                f'hosts.md has no row with a fallback for {name}')

    def test_the_finder_of_host_tools(self):
        text = ('---\nallowed-tools: Bash, CronCreate\n---\nUse `NewHostTool`, the Agent tool or '
                '`Monitor`; run it with run_in_background. Read the file. `FlowError` and '
                '`SaveDigest` are no tools.')
        self.assertEqual(host_tools(text, 'class FlowError'), {
            'Bash', 'CronCreate', 'NewHostTool', 'Agent', 'Monitor', 'run_in_background'})
        table = ('| Tool | Use | Fallback |\n|---|---|---|\n| A | x | plain text |\n| B | x | — |\n'
                 '\n| Tool | Use |\n|---|---|\n| C | x |\n')
        self.assertEqual(list(fallback_rows(table)), ['A x'])

    def test_the_documents_say_that_any_terminal_works(self):
        for path in (ROOT / 'autopilot/README.md', *(SKILLS / 'autopilot/references' / name for name
                     in ('hosts.md', 'control.md', 'recovery.md'))):
            with self.subTest(file=path.name):
                text = ' '.join(path.read_text(encoding='utf-8').split())
                self.assertRegex(text, r'(?i)\bany terminal\b[^.]*\.?[^.]*Orca is optional')

    def test_the_lifetime_check_ends_a_chat_of_any_host(self):
        steps = self.section('recovery.md', '## Checking What Survives the End of a Chat')
        self.assertRegex(steps, r'2\. End the chat, [^.]*for example [^.]*switch the profile in Orca')
        self.assertTrue(probe.NEXT_STEP.startswith('End this chat (for example in Orca: '))

    def test_the_repository_rules_have_the_host_table(self):
        rules = self.section(ROOT / 'AGENTS.md', '## Large Helper Scripts')
        self.assertIn('the `HOSTS` table of `hostenv.py`', rules)
        self.assertIn('a row with a fallback in `hosts.md`', rules)

    def test_hosts_md_says_how_to_add_a_host(self):
        body = self.section('hosts.md', '## Add a New Host')
        for field in hostenv.Host._fields:
            with self.subTest(field=field):
                self.assertIn(f'| `{field}` |', body)
        self.assertIn('works with no change', body)
        self.assertIn('Change no other code', body)
        self.assertIn('`HOSTS` in `scripts/autopilot_driver/hostenv.py`', body)


# each report for the user in the style of explain-summarize, with the places that make it: the path
# from the folder of report.md, and the part that links to the rule (None: the part before the first)
REPORTS = {
    'Explanation of an epic (design) or a plan': (
        ('orchestrator.md', '## The Design-Review Question'),
        ('driver.md', '### The Conductor'),
        ('driver.md', '### The SIMPLE Stages'),
        ('../../autopilot-design/SKILL.md', '## Step 2 — Watch the Design Stage')),
    'Final report': (
        ('orchestrator.md', '## End the Flow'),
        ('../SKILL.md', '## Step 6 — Report'),
        ('../../autopilot-design/SKILL.md', '## Step 3 — End the Flow'),
        ('../../autopilot-plan/SKILL.md', '## Step 6 — Hand Over'),
        ('../../autopilot-run/SKILL.md', '## Step 5 — Final Report')),
    'Report of a setup': (
        ('preflight.md', '## Running Setup From Another Skill'),
        ('../../autopilot-setup/SKILL.md', '## Stage 7 — Final Check'),
        ('../../autopilot-setup/references/final-check.md', '## Setup Is Complete')),
    'Report of a failure or a recovery': (('recovery.md', '## Guardrails'),),
    'Report of a limit': (('limits.md', '## Long Limits: the Agent Decides'),),
    'Report of a plan check': (('plan-check.md', '## Acting on the Verdict'),),
    'Report of a review': (('reviews.md', None),),
    '"What did it build?"': (('control.md', '## Mid-Run Requests'),)}
# the rows of the table that keep their own format
OTHER_TEXTS = {
    'Status of all stories': 'Its own short layout',
    'Update lines, questions, short answers and the pull request description':
    'Their own formats: they are not reports'}
REPORT_LINK_RE = re.compile(r'"Reports for the User" in `([^`]*report\.md)`')

# the start of each heading, field and table of the final report, in this order
FINAL_REPORT = (
    '# Autopilot report: <task in a few words>',
    '**Result:** done | partly done | failed | stopped · <branch> · <N> commits · <duration>',
    '**Epic:** <title> · `<design path>` · `epic/<slug>`',
    '**Pull request:** <link> into <base>',
    '**Worktree:** <path>',
    '**Account change:** <time> · <old> → <new>',
    '**Limit wait:** <waited_min> min',
    '**Decided without you:** <N> decisions',
    '## 1. Decided without you',
    '| When | Decision | Made by | Why | How to change it |',
    '## 2. Goal and what was done',
    '**Goal:** one or two sentences',
    '**What was done:** the branch changes in the style of `explain-summarize`',
    '### Summary',
    '### Explanation',
    '| Task | Status ✓/✗/– | What was done | Model and effort | Chosen by | Minutes | Commit |',
    '| Step | Model and effort | Chosen by |',
    '| Story | State | Plan | Pull request | Depends on |',
    '## Decision models',
    '| Event | Story | Model | Effort | Chosen by |',
    '## Backlog items added',
    '## 3. Open items')

# the layout of the status in monitoring.md: no report, so it stays short and the same
STATUS_EXAMPLE = '''
````markdown
2 of the 6 stories are done, and 2 are running. There are no open questions.

| # | Story | State | Now |
|---|---|---|---|
| 1 | Add the user table | ✅ done | PR #5 |
| 2 | Add the login page | ✅ done | PR #6 |
| 3 | Send the welcome mail | ▶ running | Task 3/8 |
| 4 | Show the profile | ▶ running | PR #8, waits for CI |
| 5 | Export the data | 🟢 ready | starts when a place opens |
| 6 | Release | ⏳ waiting | needs 3, 4, 5 |

```
3, 4, 5 ──▶ 6
```

**Note:** Each arrow points to a story that waits for the story before it.
Story 3 is the main blocker.
````
'''
STATUS_PARTS = ['First line', '`#`, `Story`', '`State`', '`Now`', 'Diagram', '**Note:**']


class ReportStyle(unittest.TestCase):
    """Each report for the user has one style, and its content stays."""

    text, section = RecoveryDocs.text, RecoveryDocs.section

    def part(self, name, heading):
        """The lines under a heading, to the next heading of its level or above."""
        body = self.text(name).partition(f'\n{heading}\n')[2]
        self.assertTrue(body, f'{name} has no {heading!r}')
        return re.split(rf'(?m)^#{{1,{len(heading.split()[0])}}} ', body)[0]

    def fence(self, name, heading):
        """The first code block under a heading, as lines."""
        return self.text(name).split(f'\n{heading}\n', 1)[1].split('\n```', 2)[1].splitlines()[1:]

    def table(self):
        """The rows of the table of the rule: report -> its style and the files that make it."""
        rows = [[cell.strip() for cell in line.strip('|').split('|')]
                for line in self.part('report.md', '## Reports for the User').splitlines()
                if line.startswith('|')]
        self.assertEqual(rows[0], ['Report', 'Style', 'Made in'])
        return {name: (style, files) for name, style, files in rows[2:]}

    def test_each_skill_has_the_simplified_english_rule(self):
        skills = sorted(SKILLS.glob('*/SKILL.md'))
        self.assertEqual([path.parent.name for path in skills], [
            'autopilot', 'autopilot-design', 'autopilot-plan', 'autopilot-run', 'autopilot-setup'])
        for path in skills:
            with self.subTest(skill=path.parent.name):
                self.assertTrue(self.section(path, '## Output Language').startswith(
                    'Write all text for the user in ASD-STE100 Simplified Technical English:'))

    def test_the_rule_has_the_style_and_every_report(self):
        rule = self.section('report.md', '## Reports for the User')
        for text in ('explains something to the user has one style, in Claude Code, Codex and '
                     'every other host', '`explain-summarize` ("Finding explain-summarize" in '
                     '`hosts.md`', 'ASD-STE100 Simplified Technical English',
                     'The content of a report stays as its file says',
                     'The length follows the size of the subject. A small report has a few bullets '
                     'and one short explanation', 'The rule adds no new report. With `decide = 0`, '
                     'there is still no plan explanation'):
            with self.subTest(text=text):
                self.assertIn(text, rule)
        table = self.table()
        self.assertEqual(list(table), [*REPORTS, *OTHER_TEXTS])
        for name, places in REPORTS.items():
            style, files = table[name]
            with self.subTest(report=name):
                self.assertTrue(style.startswith('`explain-summarize`'), style)
                self.assertEqual(set(re.findall('`([^`]+)`', files)), {path for path, _ in places})
        self.assertIn('"Decided without you" stays first', table['Final report'][0])
        for name, style in OTHER_TEXTS.items():
            with self.subTest(text=name):
                self.assertEqual(table[name][0], style)

    def test_each_report_links_to_the_rule(self):
        target = (SKILLS / 'autopilot/references/report.md').resolve()
        for report, places in REPORTS.items():
            for name, heading in places:
                with self.subTest(report=report, file=name, part=heading):
                    body = (self.section(name, heading) if heading else
                            ' '.join(self.text(name).split('\n## ', 1)[0].split()))
                    self.assertRegex(body, REPORT_LINK_RE)
                    folder = (target.parent / name).resolve().parent
                    for path in REPORT_LINK_RE.findall(body):
                        if '/' in path:  # a name with no folder is a file of the references
                            self.assertEqual((folder / path).resolve(), target)

    def test_the_final_report_keeps_each_part_and_field_in_its_order(self):
        parts = self.section('report.md', '## The Final Report')
        self.assertLess(parts.index('1. **Decided without you:**'),
                        parts.index('2. **Goal and what was done:**'))
        layout = self.fence('report.md', '## Layout')
        found = [line for line in layout if re.match(r'#|\||\*\*[^*]+:\*\*', line)]
        self.assertEqual(len(found), len(FINAL_REPORT), found)
        for line, start in zip(found, FINAL_REPORT):
            with self.subTest(part=start):
                self.assertTrue(line.startswith(start), line)
        text = ' '.join(' '.join(layout).split())
        for field in ('Every entry of `without_user`, none skipped, oldest first',
                      '"autopilot, not asked"', '"autopilot, no reply in <N> min"',
                      '"agent, trivial"', '"model router"', '"plan runner"', '"⚠ review"',
                      'the task as the user gave it, and the plan file path',
                      'One row for each entry of `decision_starts`',
                      'One line per item of `backlog`',
                      'Only items that need the user'):
            with self.subTest(field=field):
                self.assertIn(field, text)

    def test_the_final_report_has_a_linked_summary_then_an_explanation(self):
        text = ' '.join(' '.join(self.fence('report.md', '## Layout')).split())
        self.assertIn('### Summary Short bullets, each with a link to the code. ### Explanation '
                      'A diagram of the changes, with a **Note:** under it. Then the important '
                      'parts, with links and tables.', text)
        self.assertIn('For "what was done", use `explain-summarize` on the branch changes',
                      self.section('report.md', '## Gather'))

    def test_the_pull_request_description_keeps_its_format(self):
        lines = self.fence('report.md', '## Pull Request Description')
        self.assertEqual([line for line in lines if line.startswith('## ')], [
            '## Goal', '## What changed', '## Tasks', '## Decided without the user'])
        self.assertIn('<the summarize bullets for the branch>', lines)

    def test_the_status_of_all_stories_keeps_its_short_layout(self):
        body = self.part('monitoring.md', '### The Status of All Stories')
        self.assertIn(STATUS_EXAMPLE, body)
        rules = body.split('| Part | Rule |\n|---|---|\n')[1].strip().splitlines()
        self.assertEqual([line.split(' | ')[0].lstrip('| ') for line in rules], STATUS_PARTS)
        self.assertIn('✅ done, ▶ running (planning, running, merging), 🟢 ready, ⏳ waiting, '
                      '⛔ blocked, ❌ failed', body)
        self.assertNotIn('explain-summarize', body)
        self.assertNotIn('Reports for the User', body)
        self.assertIn('Answer a status request in the layout of "The Status of All Stories" in '
                      '`references/monitoring.md`',
                      self.section('../SKILL.md', '## Step 5 — Watch and Relay'))

    def test_the_built_in_report_has_the_same_layout(self):
        body = self.part('hosts.md', '## Finding explain-summarize')
        self.assertIn('3. Otherwise write the compact built-in report.', body)
        layout = [line.strip() for line in body.split('````')[1].splitlines() if line.strip()]
        self.assertEqual(layout, [
            'markdown', '# <plain title>', '<One or two sentences: what it is and why it matters.>',
            '## Summary', '- **[<main point>](<file>:<line>)**, <short explanation>.',
            '## Explanation', '### <important part>', '```', '<diagram>', '```',
            '**Note:** <what the diagram shows>', '<table, with links>'])
        flat = ' '.join(body.split())
        self.assertIn('Put a **Note:** under each diagram', flat)
        self.assertIn('The length follows the size of the subject: a small report has a few bullets '
                      'and one short explanation', flat)

    def test_the_readme_and_the_manifest_say_what_uses_code_explainer(self):
        readme = (ROOT / 'autopilot/README.md').read_text(encoding='utf-8')
        row = next(x for x in readme.splitlines() if x.startswith('| [code-explainer]'))
        manifest = json.loads((ROOT / 'autopilot/.claude-plugin/plugin.json').read_text(
            encoding='utf-8'))
        reason = next(item['reason'] for item in manifest['optionalDependencies']
                      if item['name'] == 'code-explainer')
        for text in (row, reason):
            with self.subTest(text=text[:40]):
                for part in ('style of each report', 'explain-summarize', 'final report'):
                    self.assertIn(part, text)
        self.assertIn('built-in report with the same layout', row)
        self.assertNotIn('for plan reports', readme)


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


# the docs with no text of the old worker path (Story 14), from the folder of the skills. Each task
# of the story adds the files that it cleans
# the references of task 5 of the story, which name no worker at all
NO_WORKER_DOCS = ('hosts.md', 'control.md', 'plan-revision.md', 'response-times.md', 'reviews.md',
                  'report.md')
GUARDED = ('autopilot/references/orchestrator.md', 'autopilot/references/monitoring.md',
           'autopilot/references/recovery.md', 'autopilot/references/limits.md',
           'autopilot/references/driver.md',
           'autopilot/SKILL.md', 'autopilot-plan/SKILL.md', 'autopilot-run/SKILL.md',
           *(f'autopilot/references/{name}' for name in NO_WORKER_DOCS),
           'autopilot-design/SKILL.md', 'autopilot-design/references/design-format.md',
           'autopilot-design/references/decision-model.md',
           'autopilot/references/docs-layout.md', 'autopilot/references/preflight.md',
           'autopilot/references/backlog.md', 'autopilot/references/plan-check.md',
           'autopilot/references/windows.md',
           *sorted(path.relative_to(SKILLS).as_posix()
                   for path in (SKILLS / 'autopilot-setup').glob('**/*.md')))
# a text that sends a worker to run a story step, write the epic or relay a plan prompt of an epic
# flow, and the switch that keeps that path for its tests only
WORKER_PHRASES = ('WORKER NEEDED', 'Story Worker', 'Design Worker', 'Final Worker', 'SIMPLE Worker',
                  'The Handoff', 'Restart a Worker', 'Route the Worker', 'story-worker',
                  'driver_steps = off')
GONE_RE = re.compile(r'\bno longer\b', re.I)  # a line that says that the old line is gone


def worker_texts(text):
    """(line number, phrase) for each phrase of the old worker path in the text, in any case. A
    `WORKER NEEDED` on a line that says that it no longer exists does not count."""
    return [(n, phrase) for n, line in enumerate(text.splitlines(), 1) for phrase in WORKER_PHRASES
            if phrase.lower() in line.lower()
            and not (phrase == 'WORKER NEEDED' and GONE_RE.search(line))]


class WorkerPathGuard(unittest.TestCase):
    """No guarded doc tells a worker to run a story step, write the epic or relay a plan prompt:
    the conductor does that work (Story 14)."""

    def test_no_guarded_doc_names_the_worker_path(self):
        for rel in GUARDED:
            with self.subTest(doc=rel):
                self.assertEqual(worker_texts((SKILLS / rel).read_text(encoding='utf-8')), [])

    def test_the_guard_finds_each_phrase(self):
        for phrase in WORKER_PHRASES:
            with self.subTest(phrase=phrase):
                self.assertEqual(worker_texts(f'one line\nthen {phrase} here'), [(2, phrase)])
                # also in a sentence: "a story worker", "the design worker"
                self.assertEqual(worker_texts(f'then {phrase.lower()} here'), [(1, phrase)])

    def test_the_guard_covers_every_doc_of_the_skills(self):
        """The "Done when" of Story 14 names every text of the skills and the references."""
        docs = {path.relative_to(SKILLS).as_posix() for path in SKILLS.glob('*/**/*.md')}
        self.assertEqual(sorted(docs - set(GUARDED)), [])
        self.assertEqual(sorted(set(GUARDED) - docs), [])
        self.assertIn('autopilot-setup/SKILL.md', GUARDED)

    def test_a_line_that_says_the_old_line_is_gone_passes(self):
        self.assertEqual(worker_texts('The `WORKER NEEDED` line no longer exists.'), [])
        self.assertEqual(worker_texts('`WORKER NEEDED`\nno longer exists'), [(1, 'WORKER NEEDED')])
        self.assertEqual(worker_texts('The Handoff no longer exists.'), [(1, 'The Handoff')])


class DesignSkillDocs(unittest.TestCase):
    """The autopilot-design skill starts an epic flow and watches it: the runner writes the epic,
    and the skill keeps only the epic format, the story rules and the svtlv conversion (Story 14)."""

    def text(self, rel):
        return (SKILLS / 'autopilot-design' / rel).read_text(encoding='utf-8')

    def flat(self, rel):
        return ' '.join(self.text(rel).split())

    def headings(self, rel):
        return [line for line in self.text(rel).splitlines() if line.startswith('## ')]

    def test_the_worker_mode_and_the_self_writing_steps_are_gone(self):
        skill = self.text('SKILL.md')
        self.assertEqual(self.headings('SKILL.md'), [
            '## Modes', '## Paths', '## Step 0 — Setup Gate', '## Step 1 — Start the Flow',
            '## Step 2 — Watch the Design Stage', '## Step 3 — End the Flow',
            '## Convert an svtlv Design', '## Rules', '## Output Language'])
        for gone in ('| Worker |', '| Inline |', 'AP flow claim', 'AP flow handoff',
                     'AP flow release', 'AP question wait', '--worker', 'epic-draft-',
                     'Clarifying Questions', 'The Draft', 'Write and Check the Epic',
                     'Hand-Over', 'handed-off', 'subagent, with a brief', 'driver_steps'):
            with self.subTest(gone=gone):
                self.assertNotIn(gone, skill)

    def test_the_template_text_is_gone_from_the_format(self):
        fmt = self.text('references/design-format.md')
        for gone in ('## The Template', '## Writing Each Part', '````markdown', '<Epic title>'):
            with self.subTest(gone=gone):
                self.assertNotIn(gone, fmt)
        self.assertNotIn('Writing Each Part', self.text('references/decision-model.md'))
        self.assertNotIn('the template', self.text('references/decision-model.md'))

    def test_the_story_format_and_the_conversion_stay(self):
        self.assertEqual(self.headings('references/design-format.md'), [
            '## The Required Parts', '## Story Rules', '## The Story Table',
            '## Convert an svtlv Design'])
        fmt = self.flat('references/design-format.md')
        for part in ('`### Story <id> — <title>`', '`**Depends on:**`', '`**Done when:**`',
                     'about ten tasks or fewer', '<!-- autopilot:steps -->',
                     'AP design check <file>', 'The waves are then'):
            with self.subTest(part=part):
                self.assertIn(part, fmt)
        convert = self.flat('SKILL.md').split('## Convert an svtlv Design', 1)[1]
        for part in ('"Convert an svtlv Design" in `design-format.md`', 'AP design check <file>',
                     'verdict is `ready`', 'format fix', '`AP design review <file>`',
                     'A converted epic starts no flow yet',
                     'The design review is new work: follow `preflight.md` first'):
            with self.subTest(convert=part):
                self.assertIn(part, convert)
        model = ' '.join(self.text('references/decision-model.md').split(
            '\n## Convert an svtlv Design\n', 1)[1].split('\n## ', 1)[0].split())
        self.assertIn('`AP design review <file>` is in no job', model)

    def test_standalone_starts_the_flow_and_the_chat_watches(self):
        skill = self.flat('SKILL.md')
        modes = skill.split('## Modes', 1)[1].split('## Paths', 1)[0]
        for row in ('| Standalone |', '| Convert |', '| Decision model |'):
            with self.subTest(row=row):
                self.assertEqual(modes.count(row), 1)
        for part in ('`AP flow start --kind complex --task "<task>"`', '`ralphex --design`',
                     'The chat is the watcher'):
            with self.subTest(standalone=part):
                self.assertIn(part, modes.split('| Standalone |', 1)[1].split('| Convert |')[0])
        start = skill.split('## Step 1 — Start the Flow', 1)[1].split('## Step 2', 1)[0]
        self.assertIn('AP flow start --kind complex --task', start)
        self.assertIn('Start no subagent and no session for the flow', start)
        watch = skill.split('## Step 2 — Watch the Design Stage', 1)[1].split('## Step 3', 1)[0]
        for part in ('from "Watch the Flow" to "End the Flow"', '"Relay a Question"',
                     '"The Design-Review Question"', 'a decision model fixes it (`design-format`)',
                     '`AP change add`', 'The conductor writes `<flow_dir>/epic-explain.md`'):
            with self.subTest(watch=part):
                self.assertIn(part, watch)
        self.assertIn('The chat writes no draft and no epic', skill)

    def test_the_paths_table_names_files_that_exist(self):
        paths = self.text('SKILL.md').split('\n## Paths\n', 1)[1].split('\n## ', 1)[0]
        found = re.findall(r'^\| [^|]+ \| `([^`]+)` \|$', paths, re.M)
        self.assertIn('references/decision-model.md', found)
        for rel in found:
            with self.subTest(path=rel):
                self.assertTrue((SKILLS / 'autopilot-design' / rel).exists(), rel)


class OrchestratorDocs(unittest.TestCase):
    """The chat starts the flow and only watches it; the conductor does the work (Story 14)."""

    text, section = RecoveryDocs.text, RecoveryDocs.section
    SECTIONS = ('## Start the Flow', '## Keep the Base Checkout Clean', '## Safety',
                '## The Conductor', '## Watch the Flow', '## Relay a Question',
                '## The Design-Review Question', '## The Decision Model', '## Change Requests',
                '## Recover the Flow', '## The Wake Path', '## Expired Login',
                '## After an Account Change', '## Inline Mode', '## End the Flow',
                '## Stop the Flow', '## Reattach')
    REMOVED = ('## Start a Worker', '### The Story Worker Agent', '### Route the Worker',
               '## Restart a Worker', '## The Handoff', '## Parallel Stories')

    def headings(self):
        return [line for line in self.text('orchestrator.md').splitlines()
                if line.startswith('#') and not line.startswith('# ')]

    def test_the_sections_are_there_in_order_and_the_worker_sections_are_gone(self):
        self.assertEqual(self.headings(), list(self.SECTIONS))
        for heading in self.REMOVED:
            with self.subTest(heading=heading):
                self.assertNotIn(f'\n{heading}\n', self.text('orchestrator.md'))

    def test_the_chat_starts_the_flow_and_watches_flow_next(self):
        intro = ' '.join(self.text('orchestrator.md').split('\n## ', 1)[0].split())
        for words in ('It starts the flow and then only watches it',
                      'The chat starts no subagent for the flow',
                      # the settled answer of Q28
                      '`flow recover` reports a lost session and a dead conductor, and the '
                      'watchdog starts the conductor again'):
            with self.subTest(words=words):
                self.assertIn(words, intro)
        start = self.section('orchestrator.md', '## Start the Flow')
        self.assertIn('records the result once and starts the conductor', start)
        self.assertIn('The conductor checks the plan and continues from the explanation', start)
        self.assertIn('Run `AP flow next --flow <flow>` in the background',
                      self.section('orchestrator.md', '## Watch the Flow'))
        self.assertIn('The chat has one role: the watcher',
                      self.section('orchestrator.md', '## Inline Mode'))
        self.assertNotIn('both roles', self.text('orchestrator.md'))

    def test_the_decision_model_runs_with_no_chat(self):
        from autopilot_driver import decidejob, decideroute
        body = self.section('orchestrator.md', '## The Decision Model')
        for words in ('headless `claude -p` (Claude Code) or `codex exec` (Codex), not a subagent',
                      'A host with no subagents uses the same CLI of the executor',
                      'The driver starts it, never the chat',
                      'The driver routes each start with agrouter',
                      'The model still runs, so do nothing else'):
            with self.subTest(words=words):
                self.assertIn(words, body)
        for event in sorted(decidejob.EVENTS):
            with self.subTest(event=event):
                self.assertIn(f'`{event}`', body)
        line = decideroute.warning_line(
            {'flow': '<flow>', 'ref': '<flow>.d<N>', 'event': '<event>'}, '<class>')
        self.assertIn(line, body)

    def test_the_chat_records_a_change_request(self):
        from autopilot_driver import changes
        body = self.section('orchestrator.md', '## Change Requests')
        self.assertIn('AP change add --flow <flow> [--step <id>] --text "<the request of the user>"',
                      body)
        lines = changes.update_lines('<flow>', [
            {'id': 'c<N>', 'story': '<id>', 'state': 'recorded'},
            {'id': 'c<N>', 'story': '<id>', 'state': 'applied', 'task': '<n>'},
            {'id': 'c<N>', 'story': '<id>', 'state': 'refused', 'reason': '<reason class>'}])
        self.assertEqual(len(lines), 3)
        for line in lines:
            with self.subTest(line=line):
                self.assertIn(f'| `{line}` |', body)
        self.assertIn('"Mid-Run Requests" in `control.md`', body)
        self.assertIn('| `• Change ...`, `✓ Change ...`, `✗ Change ...` | Post it as one line',
                      self.section('orchestrator.md', '## Watch the Flow'))

    def test_the_skill_runs_the_flow_on_the_driver(self):
        skill = (SKILLS / 'autopilot/SKILL.md').read_text(encoding='utf-8')
        front = skill.split('---', 2)[1]
        self.assertIn('the conductor of the driver does every step with no subagent', front)
        self.assertNotIn('worker', front)
        body = skill.split('---', 2)[2]
        for heading in ('## Step 3 — SIMPLE Path', '## Step 4 — COMPLEX Path'):
            with self.subTest(step=heading):
                part = self.section('../SKILL.md', heading)
                self.assertIn('The conductor', part)
                self.assertNotIn('worker', part)
        self.assertIn('a change of the plan goes to `AP change add`',
                      self.section('../SKILL.md', '## Step 5 — Watch and Relay'))
        self.assertIn('start no subagent for it', ' '.join(body.split()))


class WorkerFilesGone(unittest.TestCase):
    """The worker brief, the story worker agent and its test are gone (Story 14); each rule that a
    chat or the driver still needs is in the doc that owns it."""

    GONE = ('autopilot/skills/autopilot/references/worker.md', 'autopilot/agents/story-worker.md',
            'tests/test_autopilot_story_worker.py')
    HOST_FILES = {'AGENTS.md', 'CLAUDE.md', 'README.md', 'SKILL.md'}
    text, section = RecoveryDocs.text, RecoveryDocs.section

    def test_the_three_files_are_gone(self):
        for rel in self.GONE:
            with self.subTest(path=rel):
                self.assertFalse((ROOT / rel).exists())

    def test_each_reference_that_a_skill_names_exists(self):
        names = {path.name for path in SKILLS.glob('*/references/*.md')}
        skills = sorted(SKILLS.glob('*/SKILL.md'))
        self.assertEqual(len(skills), 5)
        for skill in skills:
            text = skill.read_text(encoding='utf-8')
            for rel in SKILL_PATH_RE.findall(text):  # a path from the folder of the skill
                if 'references/' in rel:
                    with self.subTest(skill=skill.parent.name, path=rel):
                        self.assertTrue((skill.parent / rel).is_file(), rel)
            for name in re.findall(r'`([\w-]+\.md)`', text):  # a bare name of a reference
                if name not in self.HOST_FILES:
                    with self.subTest(skill=skill.parent.name, name=name):
                        self.assertIn(name, names)

    def test_the_plan_and_run_skills_have_no_worker_mode(self):
        for name in ('autopilot-plan', 'autopilot-run'):
            text = (SKILLS / name / 'SKILL.md').read_text(encoding='utf-8')
            with self.subTest(skill=name):
                self.assertNotIn('## Worker Mode', text)
                self.assertNotIn('--worker', text)
                self.assertNotIn('flow handoff', text)
                self.assertIn('(the inline mode of a flow)', ' '.join(text.split()))

    def test_the_run_skill_keeps_the_place_and_the_publish(self):
        rel = '../../autopilot-run/SKILL.md'
        place = self.section(rel, '### Where the Run Works')
        for words in ('`<parent>/workspaces/<repo>/<Summary>`', '`recommended: null`',
                      '`--branch <name>`', '`use_worktree = true`', '`AP flow cleanup`'):
            with self.subTest(words=words):
                self.assertIn(words, place)
        publish = self.section(rel, '### Publish')
        for words in ('`AP publish <session> --body-file <file>`', '`draft_reasons`',
                      '`--mode push`', '`--mode off`', '`--draft`',
                      '`AP flow publish-choice --flow <flow>`', 'run the same command again'):
            with self.subTest(words=words):
                self.assertIn(words, publish)
        self.assertIn('("Where the Run Works" below)', self.text(rel))

    def test_the_host_reference_names_no_story_agent(self):
        text = self.text('hosts.md')
        for words in ('autopilot:story-worker', 'cacheTtl', 'Handoff of a wait'):
            with self.subTest(words=words):
                self.assertNotIn(words, text)


class HostAndControlDocs(unittest.TestCase):
    """The host, control, revision, timer, review and report references name the decision model
    and the change requests, and no worker (Story 14)."""

    text, section = RecoveryDocs.text, RecoveryDocs.section

    def lines(self, name, heading):
        """The text under a heading with its lines (section() gives one line)."""
        body = self.text(name).partition(f'\n{heading}\n')[2]
        self.assertTrue(body, f'{name} has no {heading!r}')
        return re.split(rf'\n#{{1,{len(heading.split()[0])}}} ', body)[0]

    def test_the_docs_name_no_worker(self):
        for name in NO_WORKER_DOCS:
            text = self.text(name)
            for words in ('worker', 'Worker', 'handoff', 'Handoff', 'SendMessage', 'route-agent'):
                with self.subTest(doc=name, words=words):
                    self.assertNotIn(words, text)

    def test_the_decision_model_rows_of_hosts_md_have_a_fallback(self):
        body = self.section('hosts.md', '## The Decision Model')
        self.assertIn('`hostenv.HOSTS` table', body)
        self.assertIn('not a subagent', body)
        # each row has a fallback cell
        rows = list(fallback_rows(self.lines('hosts.md', '## The Decision Model')))
        self.assertEqual(len(rows), 3)
        claude = next(row for row in rows if row.startswith('Claude Code '))
        codex = next(row for row in rows if row.startswith('Codex '))
        none = next(row for row in rows if row.startswith('A host with no subagents '))
        for host in hostenv.HOSTS:  # the command of each row is the `headless` of the table
            if host.headless:
                row = claude if host.executor == 'claude' else codex
                with self.subTest(host=host.name):
                    self.assertIn(f"`{' '.join(host.headless)}`", row)
                    self.assertIn(f'`executor = {host.executor}`', row)
        self.assertIn('The same CLI of the executor: `claude -p` or `codex exec`', none)
        self.assertIn('The executor of the effective config selects the CLI, not the host of the '
                      'chat', body)

    def test_hosts_md_has_no_worker_row_and_the_chat_waits(self):
        text = self.text('hosts.md')
        for heading in ('## Long Waits of a Worker', '## Waits, Handoffs and Logins'):
            with self.subTest(gone=heading):
                self.assertNotIn(f'\n{heading}\n', text)
        row = next(line for line in text.splitlines() if line.startswith('| Subagents '))
        self.assertIn('A flow uses no subagent: its conductor runs each step', row)
        waits = self.section('hosts.md', '## Long Waits of the Chat')
        for words in ('`flow next`', 'Bash timeout 7200000 ms', 'poll the same process',
                      '60 when the limit is unknown'):
            with self.subTest(words=words):
                self.assertIn(words, waits)
        table = self.section('hosts.md', '## Waits and Logins')
        self.assertIn('| Start of a dead conductor ("Recover the Flow" in `orchestrator.md`) | '
                      'The watchdog starts it again. The chat starts no subagent |', table)
        self.assertIn('| Long waits | "Long Waits of the Chat" |', table)

    def test_control_md_sends_a_change_of_the_plan_to_a_change_request(self):
        body = ' '.join(self.section('control.md', '## Mid-Run Requests').split())
        self.assertIn('a change request (`AP change add`) is the first answer for "Fix X", '
                      '"Change task N", "skip task N" and "add a task"', body)
        self.assertIn('The manual path (stop after the task, edit the plan, resume) is only the '
                      'fallback: for a run with no flow, or when `change add` refuses and names '
                      'this section', body)
        table = self.lines('control.md', '## Mid-Run Requests')
        for ask in ('"Fix X", "change this code"', '"Change task N", "skip task N", "add a task"'):
            with self.subTest(ask=ask):
                row = table.split(f'\n| {ask} |', 1)[1].split('\n', 1)[0]
                self.assertTrue(row.lstrip().startswith('In a flow: `AP change add`'), row)
                self.assertIn('The fallback:', row)
        text = self.text('control.md')
        self.assertNotIn('\n## Flows With Workers\n', text)
        self.assertIn('| A change of the plan: stop, edit, resume | `AP change add --flow <flow>` '
                      '("Mid-Run Requests") |', self.section('control.md', '## A Flow'))

    def test_the_decision_model_revises_the_plan_with_the_rules_of_the_file(self):
        body = ' '.join(self.section('plan-revision.md', '## A Change Request in a Flow').split())
        for words in ('the decision model revises the plan for a change request at the safe point',
                      'The rules of this file stay the rules of the model',
                      '"Event `plan-change`" in `../../autopilot-design/references/'
                      'decision-model.md`',
                      'Never uncheck a checked box and never delete finished work',
                      'A change that loses finished work is refused'):
            with self.subTest(words=words):
                self.assertIn(words, body)
        self.assertTrue((SKILLS / 'autopilot-design/references/decision-model.md').is_file())
        self.assertIn('## Event `plan-change`', (SKILLS / 'autopilot-design/references/'
                                                 'decision-model.md').read_text(encoding='utf-8'))
        manual = ' '.join(self.section('plan-revision.md', '## Changing a Plan During a Run')
                          .split())
        self.assertIn('This manual path is the fallback', manual)

    def test_the_queue_timers_belong_to_the_conductor(self):
        body = ' '.join(self.section('response-times.md', '## The Queue Head Timer').split())
        self.assertIn('The queue timers belong to the conductor and the driver. The chat only '
                      'shows each question (`question shown`) and reads the reply', body)
        rows = self.section('response-times.md', '### Implement Without Asking')
        self.assertIn('| The conductor | A SIMPLE flow skips the explanation and the question', rows)
        self.assertIn('The flow waits for this answer.', self.text('response-times.md'))

    def test_the_review_questions_of_a_flow_go_to_the_conductor(self):
        body = ' '.join(self.section('reviews.md', '## Plan Review').split())
        for words in ('the conductor answers these questions with no chat',
                      'a decision model (the event `review-choice`)',
                      '`AP log --flow <flow> --kind decision --by user --text "rule: '
                      'skip-plan-review"`'):
            with self.subTest(words=words):
                self.assertIn(words, body)

    def test_the_report_lists_the_decision_model_starts(self):
        gather = ' '.join(self.section('report.md', '## Gather').split())
        self.assertNotIn('`subagents`', gather)
        self.assertIn('`decision_starts`, one entry for each start of a decision model', gather)
        for field in ('`model`', '`effort`', '`source`'):
            with self.subTest(field=field):
                self.assertIn(field, gather.split('`decision_starts`', 1)[1])
        layout = self.text('report.md').split('\n## Layout\n', 1)[1]
        part = layout.split('## Decision models\n', 1)[1].split('\n## ', 1)[0]
        self.assertIn('One row for each entry of `decision_starts`', part)
        self.assertIn('"None. No decision model started."', part)
        self.assertIn('## 1. Decided without you', layout)  # the list of the decisions stays


class DriverDocs(unittest.TestCase):
    """driver.md: the key is on by default, no flow has a worker, and the docs of the chat name
    the decision model and the change requests (Story 14)."""

    text, section = RecoveryDocs.text, RecoveryDocs.section
    # the texts of the old worker path and of the key off that driver.md no longer has
    GONE = ('internal switch', 'until Story 14', 'the key off', 'driver_steps = on', 'new-worker',
            'worker_silent', 'handed off', 'agent type', 'worker brief')

    def test_the_key_is_on_by_default_and_the_conductor_runs_each_flow(self):
        intro = ' '.join(self.text('driver.md').split('\n## ', 1)[0].split())
        for words in ('The top-level key `driver_steps` is on by default',
                      'the driver runs each flow itself, with no worker of the chat',
                      # the settled answer of Q28
                      '`flow recover` reports a lost session and a dead conductor, and the '
                      'watchdog starts the conductor again',
                      'A flow no longer has the `WORKER NEEDED` line or a worker restart'):
            with self.subTest(words=words):
                self.assertIn(words, intro)
        text = self.text('driver.md')
        for words in self.GONE:
            with self.subTest(gone=words):
                self.assertNotIn(words, text)
        stages = self.section('driver.md', '### The Story Stages')
        self.assertIn('`flow recover` reports a lost session and a dead conductor', stages)
        self.assertIn('No chat starts a worker for it', stages)
        self.assertIn('`20261211-autopilot-requeue-after-the-conductor-ended.md`', stages)
        self.assertTrue((ROOT / 'docs/backlog/20261211-autopilot-requeue-after-the-conductor-'
                         'ended.md').is_file())

    def test_flow_recover_gives_no_worker_item_for_a_flow_of_the_conductor(self):
        row = next(line for line in self.text('driver.md').splitlines()
                   if line.startswith('| `flow recover --flow ID'))
        for words in ('`its conductor runs it`', '`its conductor stopped`',
                      'reports a lost session and a dead conductor', 'Only the items of the chat '
                      'stay'):
            with self.subTest(words=words):
                self.assertIn(words, row)
                if words.startswith('`its'):
                    self.assertIn(words.strip('`'), (PACKAGE / 'recover.py').read_text(
                        encoding='utf-8'))
        for words in ('`new-worker`', '`brief`', 'handoff'):
            with self.subTest(gone=words):
                self.assertNotIn(words, row)

    def test_the_handoff_is_gone_and_the_ci_wait_belongs_to_the_conductor(self):
        text = self.text('driver.md')
        self.assertNotIn('\n## The Handoff\n', text)
        body = self.section('driver.md', '## The CI Wait')
        self.assertIn('The conductor reads the checks of the pull or merge request of a story', body)
        self.assertIn('`flow next` reads no checks', body)
        # the end stages and recovery.md still point to it
        self.assertIn('"The CI Wait"', self.section('driver.md', '### The End Stages'))
        self.assertIn('"The CI Wait" in `driver.md`', self.text('recovery.md'))

    def test_an_epic_does_not_start_with_no_request_tool(self):
        body = self.section('driver.md', '### The End Stages')
        for words in ('`design start` (`designstart.start_epic`) refuses a repository with no '
                      '`gh` or `glab`: the epic needs the request tool at its start',
                      'An epic does not start with no tool',
                      'the path with no CI wait and with no pull request runs only when the tool '
                      'goes away after the start of the epic'):
            with self.subTest(words=words):
                self.assertIn(words, body)
        # the decision of the story: the code keeps the refusal
        self.assertIn('publish_access(', (PACKAGE / 'designstart.py').read_text(encoding='utf-8'))

    def test_the_docs_name_the_decision_model_and_the_change_requests(self):
        for name in ('driver.md', 'hosts.md', 'orchestrator.md'):
            model = self.section(name, '## The Decision Model')
            for words in ('`claude -p`', '`codex exec`', 'Claude Code', 'Codex', 'no subagents',
                          'not a subagent'):
                with self.subTest(doc=name, model=words):
                    self.assertIn(words, model)
            change = self.section(name, '## Change Requests')
            for words in ('AP change add', 'safe point', 'recorded', 'applied', 'refused'):
                with self.subTest(doc=name, change=words):
                    self.assertIn(words, change)

    def test_the_commands_of_the_old_path_send_no_flow_to_them(self):
        rows = {line.split('`')[1].split(' --')[0]: line
                for line in self.text('driver.md').splitlines()
                if line.startswith(('| `flow claim', '| `flow release', '| `flow handoff',
                                    '| `route-agent'))}
        self.assertEqual(sorted(rows), ['flow claim', 'flow handoff', 'flow release',
                                        'route-agent'])
        for command, row in rows.items():
            with self.subTest(command=command):
                self.assertTrue('a flow needs no call' in row or 'No flow starts a subagent' in row,
                                row)


class BacklogLinks(unittest.TestCase):
    """Every relative link in the backlog points to a file."""
    BACKLOG = ROOT / 'docs/backlog'
    LINK_RE = re.compile(r'\]\(([^)#\s]+\.md)\)')

    def test_every_relative_link_in_the_backlog_resolves(self):
        for path in sorted(self.BACKLOG.glob('*.md')):
            for link in self.LINK_RE.findall(path.read_text(encoding='utf-8')):
                if link.startswith('http'):
                    continue
                with self.subTest(file=path.name, link=link):
                    target = path.parent / link
                    # the runner moves a finished plan to completed/ after the last test run
                    moved = target.parent / 'completed' / target.name
                    self.assertTrue(target.exists() or moved.exists())


if __name__ == '__main__':
    unittest.main()
