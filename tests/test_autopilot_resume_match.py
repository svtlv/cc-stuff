"""Story 15: autopilot keeps every input of the ralphex session resume, and says when it cannot."""
import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import types
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
from test_autopilot import prepare_worktree  # noqa: E402
from test_autopilot_flows import DESIGN, GIT_ID, git  # noqa: E402
import test_autopilot_gate  # noqa: E402
import test_autopilot_steps  # noqa: E402
from test_autopilot_setup import RUNNER_TEMPLATE, flat, part, rows  # noqa: E402
from autopilot_driver import (  # noqa: E402
    capabilities, common, control, designstart, flows, ini, layout, place, publish, report,
    resumematch, sessions, steps, supervisor, templates, uncommitted, updates, worktree)
from autopilot_driver.supervisor import core  # noqa: E402

PLAN_REL = 'docs/plans/20261208-add-cache.md'
PLAN = '# Plan\n\n### Task 1: First\n\n- [ ] code\n'
SESSION = '.ralphex/progress/session-add-cache.json'
NESTED = '.ralphex/worktrees/add-cache/notes.txt'


def isolated_home(case, folder):
    """No user config of this machine for the test: no global Git ignore rule and no host config."""
    home = Path(folder) / 'home'
    patcher = unittest.mock.patch.dict(os.environ, {
        'HOME': str(home), 'USERPROFILE': str(home), 'XDG_CONFIG_HOME': str(home / '.config'),
        'CODEX_HOME': str(home / '.codex')})
    patcher.start()
    case.addCleanup(patcher.stop)


def once(name, do, check=None):
    """A step of move_to_worktree with no journal: do, unless the check finds the effect."""
    return (check() if check else None) or do()


class RunnerRepo(unittest.TestCase):
    """A repository on master with one commit and no .ralphex/.gitignore."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        isolated_home(self, self.tmp)
        none = str(self.tmp / 'no-config')
        patcher = unittest.mock.patch.dict(os.environ, {
            **GIT_ID, 'AGROUTER_CONFIG_DIR': none, 'RALPHEX_CONFIG_DIR': none,
            'AUTOPILOT_CONFIG': none, 'AUTOPILOT_STATE_DIR': str(self.tmp / 'state'),
            'GIT_CEILING_DIRECTORIES': str(self.tmp.parent)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.repo = self.tmp / 'repo'
        self.repo.mkdir()
        git(self.repo, 'init', '-q', '-b', 'master')
        self.commit('README.md', 'readme\n')

    def write(self, rel, text='x\n', root=None):
        path = (root or self.repo) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
        return path

    def commit(self, rel, text='x\n'):
        path = self.write(rel, text)
        git(self.repo, 'add', '--', rel)
        git(self.repo, 'commit', '-qm', f'add {rel}')
        return path

    def committed(self, folder=None):
        return git(folder or self.repo, 'show', '--name-only', '--format=', 'HEAD').splitlines()

    def status(self, folder=None):
        return git(folder or self.repo, 'status', '--porcelain',
                   '--untracked-files=all').splitlines()


class RunnerFiles(RunnerRepo):
    """No move or commit of the driver takes .ralphex/progress/ or .ralphex/worktrees/."""

    def test_run_new_worktree_neither_moves_nor_commits_them(self):
        baseline = worktree.dirty_snapshot(self.repo)
        plan = self.write(PLAN_REL, PLAN)
        self.write(SESSION, '{}\n')
        self.write(NESTED)
        found = place.implementation_place(str(self.repo), {}, plan, baseline)
        self.assertEqual(found['options'][0]['moves'], [PLAN_REL])
        out = prepare_worktree(str(self.repo), plan, [], baseline=baseline)
        folder = Path(out['path'])
        self.assertEqual((out['copied'], out['moved']), ([PLAN_REL], [PLAN_REL]))
        self.assertEqual(self.committed(folder), [PLAN_REL])
        self.assertFalse((folder / '.ralphex').exists())
        self.assertTrue((self.repo / SESSION).is_file())
        self.assertTrue((self.repo / NESTED).is_file())

    def test_they_do_not_make_this_checkout_dirty(self):
        self.write(SESSION, '{}\n')
        self.write(NESTED)
        found = place.implementation_place(str(self.repo), {})
        self.assertEqual(found['dirty'], [])
        self.assertTrue(next(o for o in found['options'] if o['option'] == 'here')['usable'])

    def test_the_copy_skips_them_in_a_stored_list(self):
        self.write(SESSION, '{}\n')
        self.write(NESTED)
        self.write('notes.txt')
        target = self.tmp / 'target'
        target.mkdir()
        data = {'wanted': [SESSION, NESTED, 'notes.txt'],
                'dirty': worktree.dirty_snapshot(self.repo)}
        self.assertEqual(place.copy_into_worktree(self.repo, target, data), (['notes.txt'], []))
        self.assertFalse((target / '.ralphex').exists())

    def worktree_with_the_branch(self):
        """The data of a run whose worktree is there already: a rerun after a kill."""
        plan = self.write(PLAN_REL, PLAN)
        target = self.tmp / 'wt'
        data = place.worktree_plan(self.repo, plan, 'add-cache', str(target))
        git(self.repo, 'worktree', 'add', '-q', '-b', 'add-cache', str(target), 'master')
        return target, data

    def move(self, data):
        return place.move_to_worktree(once, self.repo, 'add-cache', data, contextlib.nullcontext)

    def test_a_staged_runner_file_in_the_worktree_stays_out_of_the_commit(self):
        target, data = self.worktree_with_the_branch()
        self.write(SESSION, '{}\n', root=target)
        git(target, 'add', '--', SESSION)
        self.move(data)
        self.assertEqual(self.committed(target), [PLAN_REL])
        self.assertEqual(self.status(target), [f'A  {SESSION}'])

    def test_a_copy_with_the_committed_content_makes_no_commit(self):
        self.commit(PLAN_REL, PLAN)
        head = git(self.repo, 'rev-parse', 'HEAD')
        target = self.tmp / 'wt'
        data = {'target': str(target), 'base': 'master', 'plan_rel': PLAN_REL, 'reused': False,
                'dirty': {PLAN_REL: worktree.file_state(self.repo / PLAN_REL)}, 'move': [],
                'keep': [], 'wanted': [PLAN_REL]}
        self.assertEqual(self.move(data)['copied'], [PLAN_REL])
        self.assertEqual(git(target, 'rev-parse', 'HEAD'), head)

    def test_a_failed_list_of_the_staged_files_stops_the_move(self):
        _, data = self.worktree_with_the_branch()
        out = io.StringIO()
        with unittest.mock.patch.object(place, 'staged_paths', return_value=(None, 'boom')), \
                contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            self.move(data)
        self.assertIn('could not read the staged files', out.getvalue())

    def test_the_staged_list_of_no_paths_is_empty_and_a_git_error_is_reported(self):
        self.write('a.txt')
        git(self.repo, 'add', 'a.txt')
        self.assertEqual(worktree.staged_paths(self.repo, []), ([], None))
        self.assertEqual(worktree.staged_paths(self.repo, ['a.txt', 'README.md']),
                         (['a.txt'], None))
        plain = self.tmp / 'plain'
        plain.mkdir()
        staged, error = worktree.staged_paths(plain, ['a.txt'])
        self.assertIsNone(staged)
        self.assertTrue(error)

    def test_commit_files_of_design_start_skips_them(self):
        self.write('a.txt')
        self.write(SESSION, '{}\n')
        files = {'copied': ['a.txt', SESSION], 'written': [NESTED], 'removed': []}
        self.assertTrue(designstart.commit_files(self.repo, files, 'one file'))
        self.assertEqual(self.committed(), ['a.txt'])
        self.assertEqual(self.status(), [f'?? {SESSION}'])
        with unittest.mock.patch.object(designstart, 'staged_paths', return_value=(None, 'boom')):
            with self.assertRaisesRegex(flows.FlowError, 'git diff failed'):
                designstart.commit_files(self.repo, files, 'again')

    def test_commit_paths_skips_them(self):
        self.write('a.txt')
        self.write(SESSION, '{}\n')
        self.assertIsNone(steps.commit_paths(self.repo, [SESSION], 'only a runner file'))
        self.assertTrue(steps.commit_paths(self.repo, ['a.txt', SESSION], 'one file'))
        self.assertEqual(self.committed(), ['a.txt'])
        self.assertEqual(self.status(), [f'?? {SESSION}'])

    def test_changed_files_gives_them_apart(self):
        self.write('a.txt')
        self.write(SESSION, '{}\n')
        self.assertEqual(uncommitted.changed_files(self.repo), (['a.txt'], ['a.txt'], [SESSION]))

    def test_the_uncommitted_list_of_publish_leaves_them_out(self):
        git(self.repo, 'switch', '-q', '-c', 'add-cache')
        self.commit('a.txt')
        self.write(SESSION, '{}\n')
        self.write('left.txt')
        sdir = self.tmp / 'state/sessions/20261208-000000-run-0001'
        self.write('session.json', json.dumps({
            'kind': 'run', 'target': PLAN_REL, 'repo': str(self.repo), 'start_branch': 'master',
            'argv': ['ralphex', PLAN_REL], 'flow': None}), root=sdir)
        self.write('state.json', json.dumps({'status': 'done'}), root=sdir)
        args = argparse.Namespace(session=sdir.name, mode='push', base=None, title=None,
                                  body_file=None, draft=False, step=None, worker=None)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            publish.cmd_publish(args)  # no remote: it stops after it lists the files
        result = json.loads(out.getvalue().strip().splitlines()[-1])
        self.assertEqual(result['uncommitted'], ['left.txt'])


class ResumeHint(RunnerRepo):
    """The commit command that stops `resume` (resume_block) takes no runner file."""

    def setUp(self):
        super().setUp()
        self.commit(PLAN_REL, PLAN)
        self.write(PLAN_REL, PLAN.replace('- [ ]', '- [x]'))
        self.write('src/new.py', 'x = 1\n')
        self.write(SESSION, '{}\n')
        # a worktree of another plan: the run itself works in this checkout
        git(self.repo, 'worktree', 'add', '-q', '-b', 'other', '.ralphex/worktrees/other')

    def commit_with_the_hint(self):
        """Run the commit command of the hint with no shell; the command."""
        meta = {'kind': 'run', 'repo': str(self.repo), 'target': PLAN_REL, 'argv': []}
        text = uncommitted.resume_block(meta)
        command = next(line for line in text.splitlines()
                       if line.startswith('Commit the ticked work: ')).partition(': ')[2]
        for part in command.split(' && '):  # without a shell: cmd.exe has other quotes
            argv = shlex.split(part)[1:]
            if 'commit' in argv:
                at = argv.index('commit') + 1
                argv[at:at] = ['-m', 'task 1']
            git(self.repo, *argv)
        self.assertEqual(self.committed(), [PLAN_REL, 'src/new.py'])
        return command

    def test_it_excludes_both_folders_that_git_shows(self):
        git(self.repo, 'add', '--', SESSION)  # a runner file that is staged already
        command = self.commit_with_the_hint()
        self.assertIn(':(exclude,literal).ralphex/progress/', command)
        self.assertIn(':(exclude,literal).ralphex/worktrees/', command)
        self.assertEqual(self.status(), [f'A  {SESSION}', '?? .ralphex/worktrees/other/'])

    def test_it_does_not_name_a_folder_that_git_ignores(self):
        self.write('.git/info/exclude', '.ralphex/progress/\n')
        command = self.commit_with_the_hint()
        self.assertNotIn('.ralphex/progress', command)
        self.assertIn(':(exclude,literal).ralphex/worktrees/', command)

    def test_it_stays_as_it_is_when_git_ignores_both(self):
        self.write('.ralphex/.gitignore', '.gitignore\nprogress/\nworktrees/\n')
        command = self.commit_with_the_hint()
        self.assertNotIn('.ralphex', command)
        self.assertNotIn(' -- ', command)

    def test_a_tracked_file_of_an_ignored_folder_is_excluded_in_the_commit_only(self):
        # a runner file that was committed by mistake: Git shows it, but git add fails on an
        # exclude of its ignored folder
        git(self.repo, 'add', '--', SESSION)
        git(self.repo, 'commit', '-qm', 'runner file', '--', SESSION)
        self.write(SESSION, '{"changed": true}\n')
        self.write('.ralphex/.gitignore', '.gitignore\nprogress/\nworktrees/\n')
        add, commit = self.commit_with_the_hint().split(' && ')
        self.assertNotIn('.ralphex', add)
        self.assertIn(':(exclude,literal).ralphex/progress/', commit)
        self.assertEqual(git(self.repo, 'diff', 'HEAD', '--name-only'), SESSION)


class SessionResumeVersion(unittest.TestCase):
    def test_old_new_and_unknown_runner_versions(self):
        for line, want in (('ralphex v1.7.0-windows.5', 'no'), ('ralphex v1.7.0', 'no'),
                           ('ralphex v1.7.0-windows.6', 'yes'), ('ralphex v1.8.0', 'yes'),
                           ('ralphex (devel)', 'unknown'), (None, 'unknown')):
            with self.subTest(line=line):
                version = updates.runner_version(line)
                self.assertEqual(resumematch.session_resume(version), want)
        self.assertEqual(resumematch.SESSION_RESUME_RELEASE, 'v1.7.0-windows.6')


class ReviewResumeThroughAWrapper(unittest.TestCase):
    """A Codex review round through a wrapper of the repository."""

    OLD, NEW = (1, 7, 0, 5), (1, 7, 0, 6)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)

    def resumes(self, version, command, text=None, repo='own'):
        if text is not None:
            (self.repo / command).write_text(text, encoding='utf-8')
        return capabilities.review_resume(version, {'codex_command': command}, 'codex',
                                          str(self.repo) if repo == 'own' else repo)

    def test_a_wrapper_that_forwards_the_arguments_resumes(self):
        text = 'exec agrouter exec codex -- "$@"\n'
        self.assertEqual(self.resumes(self.NEW, 'wrap.sh', text), {'resumes': True, 'reason': None})
        self.assertIs(self.resumes(self.OLD, 'wrap.sh', text)['resumes'], False)

    def test_a_wrapper_that_drops_the_arguments_does_not(self):
        found = self.resumes(self.NEW, 'wrap.sh', 'exec agrouter exec codex --\n')
        self.assertIs(found['resumes'], False)
        self.assertIn('does not forward the resume arguments', found['reason'])

    def test_the_codex_cli_itself_and_a_command_with_no_file_are_not_read(self):
        (self.repo / 'bin').mkdir()
        # a binary of this name holds no "$@": it is Codex, not a wrapper
        self.assertIs(self.resumes(self.NEW, 'bin/codex', 'binary\n')['resumes'], True)
        self.assertIs(self.resumes(self.NEW, 'my-codex')['resumes'], True)
        self.assertIs(self.resumes(self.NEW, 'wrap.sh', 'codex\n', repo=None)['resumes'], True)


class ResumeSettings(RunnerRepo):
    """The runner settings that break the session resume, and the notes about model pins."""

    SAFE = {'claude_command': 'agrouter',
            'claude_args': 'exec claude --doc=CLAUDE.md -- --output-format stream-json'}

    def warnings(self, cfg, executor='claude'):
        command = capabilities.base_command(cfg.get('claude_command'))
        return resumematch.setting_warnings(str(self.repo), cfg, executor, command)

    def only(self, cfg, text):
        found = self.warnings(cfg)
        self.assertEqual(len(found), 1, found)
        self.assertIn(text, found[0])

    def test_safe_settings_give_no_warning(self):
        for cfg in ({}, self.SAFE, {'claude_command': 'C:\\bin\\claude.cmd'},
                    {'use_worktree': 'false'}):
            with self.subTest(cfg=cfg):
                self.assertEqual(self.warnings(cfg), [])

    def test_the_router_needs_exec_claude_and_the_separator(self):
        for args in ('exec claude --doc=CLAUDE.md', '--doc=CLAUDE.md -- --verbose',
                     'exec codex -- x', ''):
            with self.subTest(args=args):
                self.only(dict(self.SAFE, claude_args=args), 'must start with "exec claude"')

    def test_no_session_persistence(self):
        for cfg in ({'claude_args': '--no-session-persistence'},
                    dict(self.SAFE, claude_args=self.SAFE['claude_args']
                         + ' --no-session-persistence')):
            with self.subTest(cfg=cfg):
                self.only(cfg, '--no-session-persistence')

    def test_another_claude_command(self):
        self.only({'claude_command': '.ralphex/scripts/codex-as-claude.sh'},
                  'claude_command is not claude or agrouter')

    def test_the_codex_executor_reads_no_claude_setting(self):
        cfg = {'claude_command': 'my-claude', 'claude_args': '--no-session-persistence'}
        self.assertEqual(self.warnings(cfg, 'codex'), [])

    def test_use_worktree_with_each_true_value_of_ralphex(self):
        for value in ('true', 'TRUE', '1', 't', 'y', 'Yes', 'on', '"true"'):
            with self.subTest(value=value):
                self.assertTrue(ini.is_true(value))
                self.only({'use_worktree': value}, 'use_worktree is true')
                self.assertIs(place.implementation_place(
                    str(self.repo), {'use_worktree': value})['use_worktree'], True)
        for value in (None, '', 'false', '0', 'no', 'off', 'maybe'):
            with self.subTest(value=value):
                self.assertFalse(ini.is_true(value))

    def test_a_ralphex_folder_with_no_gitignore(self):
        self.write('.ralphex/config', '')
        self.only({}, '.ralphex/.gitignore is missing')
        self.assertIn('ralphex writes the file on its next run', self.warnings({})[0])
        self.write('.ralphex/.gitignore', 'progress/\n')
        self.assertEqual(self.warnings({}), [])

    def test_a_note_for_each_phase_key_that_pins_a_model(self):
        cfg = {'plan_model': 'opus', 'task_model': 'opus:high', 'review_model': ':high'}
        notes = resumematch.model_notes(cfg)
        self.assertEqual([note.split()[0] for note in notes], ['plan_model', 'task_model'])
        self.assertIn('ralphex still sends a configured pin on a resume.', notes[0])
        for spec in (None, '', ':', ':high'):
            with self.subTest(spec=spec):
                self.assertEqual(resumematch.model_notes({'task_model': spec}), [])

    def test_no_text_holds_a_config_value(self):
        secret = 'sk-value-of-a-secret'
        cfg = {'claude_command': f'/opt/{secret}', 'use_worktree': 'on', 'task_model': secret,
               'claude_args': f'--api-key={secret} --no-session-persistence'}
        routed = dict(cfg, claude_command='agrouter')
        found = self.warnings(cfg) + self.warnings(routed) + resumematch.model_notes(cfg)
        self.assertGreater(len(found), 4)
        self.assertNotIn(secret, ' '.join(found))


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

    def test_the_warnings_and_notes_do_not_change_the_gate(self):
        self.breaking()
        report = self.report()
        with unittest.mock.patch.object(resumematch, 'setting_warnings', return_value=[]), \
                unittest.mock.patch.object(resumematch, 'model_notes', return_value=[]), \
                unittest.mock.patch.object(resumematch, 'session_resume', return_value='yes'):
            without = self.report()
        self.assertEqual(without['notes'], [])
        self.assertLess(len(without['warnings']), len(report['warnings']))
        for key in ('setup_gate', 'setup_case', 'setup_incomplete'):
            with self.subTest(key=key):
                self.assertEqual(report[key], without[key])

    def test_a_new_runner_and_safe_settings_give_no_warning(self):
        self.RUNNER = 'ralphex v1.7.0-windows.6'
        self.routed('claude_args = exec claude -- --verbose\n')
        self.write(self.repo / '.ralphex/.gitignore', 'progress/\nworktrees/\n')
        report = self.report()
        self.assertEqual((report['cli']['session_resume'], report['warnings'], report['notes']),
                         ('yes', [], []))

    def test_an_unknown_version_and_no_runner(self):
        self.RUNNER = 'ralphex (devel)'
        self.direct()
        report = self.report()
        self.assertEqual(report['cli']['session_resume'], 'unknown')
        self.assertEqual([w for w in report['warnings'] if 'session resume' in w], [])
        self.remove('ralphex.windows')
        self.assertNotIn('session_resume', self.report()['cli'])


# the rows that "No Router" in repo-config.md takes from the recipe of the executor
DIRECT_ALSO = {'Claude': ('wait_on_limit', 'codex_sandbox', 'external_review_tool'),
               'Codex': ('wait_on_limit', 'codex_sandbox', 'executor', 'pass_claude_md',
                         'codex_timeout_ms')}
RUNNER_IGNORE = '.gitignore\nprogress/\nworktrees/\n'  # the file that ralphex writes


def recipe(executor, claude=None):
    """{key: value} of the key table of a recipe in config-recipes.md. A row whose value is a
    text (for example "leave unset") is left out. claude: the "as in the Claude recipe" values."""
    values = {}
    for row in rows(part('references/config-recipes.md', f'Recipe: {executor} Executor')):
        found = re.match(r'`([^`]*)`', row[1])
        for key in re.findall(r'`(\w+)`', row[0]):
            if found:
                values[key] = found.group(1)
            elif row[1] == '*(empty)*':
                values[key] = ''
            elif row[1] == 'as in the Claude recipe':
                values[key] = claude[key]
    return values


class RecipeConfigs(RunnerVersion):
    """The runner configs that setup writes from its recipes keep the session resume."""

    RUNNER = 'ralphex v1.7.0-windows.6'

    def setUp(self):
        super().setUp()
        self.patch(templates, 'runner_template', return_value=RUNNER_TEMPLATE)
        self.write(self.repo / 'README.md', 'readme\n')
        os.chdir(self.repo)

    def done(self, *argv):
        code, out = self.ap(*argv)
        self.assertEqual((code, out['ok']), (0, True), out)
        return out

    def routed_claude(self):
        values = recipe('Claude')
        values['claude_args'] = values['claude_args'].replace('--doc=<doc> ...', '--doc=README.md')
        return values

    def write_recipe(self, values):
        if values.get('codex_command', '').endswith('codex-agrouter.sh'):
            out = self.done('install-wrapper', '--docs', 'README.md')
            values = dict(values, codex_command=out['codex_command'])  # .cmd on Windows
        for key, value in values.items():
            self.done('config-set', '.ralphex/config', key, f'--value={value}')

    def check(self, pinned=()):
        # setup writes no .ralphex/.gitignore: ralphex does that on its next run
        self.assertEqual([w.split()[0] for w in self.report()['warnings']],
                         ['.ralphex/.gitignore'])
        self.write(self.repo / '.ralphex/.gitignore', RUNNER_IGNORE)
        report = self.report()
        self.assertEqual(report['warnings'], [])
        self.assertEqual([note.split()[0] for note in report['notes']], list(pinned))
        self.assertEqual(report['cli']['session_resume'], 'yes')
        self.assertEqual(report['cli']['review_resume'], {'resumes': True, 'reason': None})
        self.assertEqual(report['cli_config']['effective']['wait_on_limit'], '15m')

    def test_the_routed_claude_recipe(self):
        self.done('config-init', '--tool', 'ralphex')
        self.write_recipe(self.routed_claude())
        self.check()

    def test_the_routed_codex_recipe(self):
        self.done('config-init', '--tool', 'ralphex')
        self.write_recipe(recipe('Codex', claude=self.routed_claude()))
        self.assertEqual(self.report()['cli_config']['executor'], 'codex')
        self.check()

    def test_both_recipes_route_design_model(self):
        # the recipe row `:` adds no pin: check() expects no note, and doctor shows no problem
        for executor in ('Claude', 'Codex'):
            with self.subTest(executor=executor):
                values = recipe(executor, claude=self.routed_claude())
                self.assertEqual(values['design_model'], ':')
        self.done('config-init', '--tool', 'ralphex')
        self.write_recipe(recipe('Codex', claude=self.routed_claude()))
        cli_config = self.report()['cli_config']
        self.assertEqual(cli_config['effective']['design_model'], ':')
        self.assertEqual(cli_config['spec_problems'], [])
        self.check()

    def test_the_claude_recipe_writes_design_model(self):
        self.done('config-init', '--tool', 'ralphex')
        self.write_recipe(self.routed_claude())
        cli_config = self.report()['cli_config']
        self.assertEqual(cli_config['effective']['design_model'], ':')
        self.assertEqual(cli_config['spec_problems'], [])
        self.check()

    def direct_recipe(self, executor):
        block = part('references/repo-config.md', 'No Router').split('```')[1]
        for line in block.splitlines():
            if line.startswith('AP '):
                self.done(*shlex.split(line)[1:])
        values = recipe(executor, claude=self.routed_claude())
        self.write_recipe({key: values[key] for key in DIRECT_ALSO[executor]})
        # fixed models: a note for each key that the direct recipe pins (it writes no design_model:
        # without a pin the key falls back to plan_model), no warning
        self.check(pinned=[k for k in resumematch.PHASE_KEYS if k != 'design_model'])

    def test_no_router_with_claude(self):
        self.direct_recipe('Claude')

    def test_no_router_with_codex(self):
        self.direct_recipe('Codex')

    def test_set_docs_keeps_exec_claude_and_the_separator(self):
        self.done('config-init', '--tool', 'ralphex')
        values = self.routed_claude()
        self.write_recipe(values)
        self.write(self.repo / 'AGENTS.md', 'agents\n')
        out = self.done('set-docs', '--docs', 'AGENTS.md', 'README.md')
        head, _, tail = out['claude_args'].partition(' -- ')
        self.assertEqual(head, 'exec claude --doc=AGENTS.md --doc=README.md')
        self.assertEqual(tail, values['claude_args'].partition(' -- ')[2])
        self.check()


class SetupTexts(unittest.TestCase):
    """What the setup skill says about the session resume."""

    def has(self, text, *wanted):
        for words in wanted:
            with self.subTest(words=words):
                self.assertIn(words, flat(text))

    def test_the_table_of_the_settings_that_the_resume_needs(self):
        text = part('references/config-recipes.md', 'Settings for the Session Resume')
        self.has(text, resumematch.SESSION_RESUME_RELEASE, 'exec claude ... --',
                 '`AP install-wrapper`')
        self.assertEqual([row[0] for row in rows(text)][1:], [
            '`claude_command`, `claude_args`', '`codex_command`', '`use_worktree`',
            '`wait_on_limit`', '`.ralphex/.gitignore`'])

    def test_setup_shows_the_resume_before_and_after_it_writes(self):
        fields = ('`cli.session_resume`', '`warnings`', '`notes`')
        self.has(part('SKILL.md', 'Stage 4 '), 'Before and after it writes the files', *fields)
        self.has(part('references/repo-config.md', 'The Session Resume'),
                 'before the first write and after the last one', *fields)
        self.has(part('references/repo-config.md', 'Write the Files'),
                 'Show "The Session Resume" again')


class CommitTheConfigs(RunnerRepo):
    def test_the_commit_command_of_setup_works_with_the_files_of_the_tools(self):
        text = part('references/config-recipes.md', 'Committing')
        command = next(line for line in text.splitlines() if line.startswith('git add '))
        configs = ['.agrouter/config', '.autopilot/config', '.ralphex/config',
                   '.ralphex/scripts/codex-agrouter.sh']
        for rel in configs:
            self.write(rel)
        self.write('.ralphex/.gitignore', RUNNER_IGNORE)
        self.write('.agrouter/.gitignore', '.gitignore\nlogs/\n')  # agrouter writes this one
        git(self.repo, *shlex.split(command)[1:])  # it fails when it names an ignored file
        self.assertEqual(self.status(), [f'A  {rel}' for rel in configs])


class DesignStartRunnerFiles(test_autopilot_steps.EpicRepo):
    def setUp(self):
        super().setUp()
        isolated_home(self, self.tmp.name)

    def test_design_start_neither_moves_nor_commits_them(self):
        flow = flows.start_flow('complex', 'x', str(self.repo))['flow']
        self.write(DESIGN, test_autopilot_steps.SMALL)
        self.write(SESSION, '{}\n')
        self.write(NESTED, 'x\n')
        self.approve(flow)
        out = designstart.start_epic(flow, self.repo / DESIGN)
        wt = Path(out['worktree'])
        self.assertEqual(git(wt, 'show', '--name-only', '--format=', 'HEAD').splitlines(),
                         [DESIGN])
        self.assertEqual((out['moved'], out['kept'], out['stayed']), ([DESIGN], [], []))
        self.assertFalse((wt / '.ralphex/progress').exists())
        self.assertFalse((wt / '.ralphex/worktrees').exists())
        self.assertTrue((self.repo / SESSION).is_file())
        self.assertTrue((self.repo / NESTED).is_file())


class Starts(RunnerRepo):
    """Starts and resumes of a run in this process, with no supervisor and no runner."""

    def setUp(self):
        super().setUp()
        layout.ensure_safety_rules(self.write(PLAN_REL, PLAN))
        git(self.repo, 'add', '--', PLAN_REL)
        git(self.repo, 'commit', '-qm', 'add the plan')
        usable = {'execution': {'usable': True}, 'codex_executor': {},
                  'code_review': {'tool': None, 'usable': True}}
        job = types.SimpleNamespace(pid=None, method='popen')
        for name, value in (('require_tools', sys.executable), ('review_capability', usable),
                            ('launch_supervisor', job)):
            patcher = unittest.mock.patch.object(sessions, name, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.repo)

    def ended(self, sdir, status='stopped'):
        common.write_json(sdir / 'state.json', {'status': status, 'seq': 0, 'events': []})
        return sdir

    def run_plan(self, *cli_args, target=PLAN_REL, status='stopped'):
        result = sessions.start_session('run', target, list(cli_args), 5, report=False)
        return self.ended(Path(result['state_dir']), status)

    def resume(self, sdir):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            control.cmd_resume(argparse.Namespace(session=sdir.name))
        return self.ended(Path(json.loads(out.getvalue().splitlines()[-1])['state_dir']))

    def meta(self, sdir):
        return common.read_json(sdir / 'session.json')

    def lines(self, sdir, text='session not resumable: executor changed'):
        return [(d['kind'], d['reason'])
                for d in common.read_jsonl(sdir / 'decisions.jsonl') if d['text'] == text]


TO_CODEX = ('recovery',
            'before: executor claude, command claude; now: executor codex, command codex')


class StartsThatCannotResume(Starts):
    def test_a_new_run_with_codex_after_a_stopped_claude_run(self):
        first = self.run_plan()
        second = self.run_plan('--codex')
        self.assertEqual(self.lines(first), [])
        self.assertEqual(self.lines(second), [TO_CODEX])
        self.assertEqual(self.meta(second)['runner_command'], 'codex')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            report.cmd_report(argparse.Namespace(session=second.name, flow=None))
        self.assertIn(('recovery', resumematch.EXECUTOR_CHANGED, TO_CODEX[1]),
                      [(d['kind'], d['chosen'], d['reason'])
                       for d in json.loads(out.getvalue())['without_user']])

    def test_a_changed_command(self):
        self.run_plan()
        self.write('.ralphex/config',
                   'claude_command = /opt/tools/agrouter\nclaude_args = exec claude --\n')
        second = self.run_plan()
        self.assertEqual(self.lines(second), [(
            'recovery', 'before: executor claude, command claude; now: executor claude, '
                        'command agrouter')])

    def test_a_config_change_between_a_stop_and_a_resume(self):
        first = self.run_plan()
        self.write('.ralphex/config', 'executor = codex\n')
        second = self.resume(first)
        self.assertEqual(self.lines(second), [TO_CODEX])
        meta = self.meta(second)
        self.assertEqual((meta['executor'], meta['runner_command']), ('codex', 'codex'))
        self.assertEqual(meta['argv'], self.meta(first)['argv'])  # the old executor is not forced

    def test_the_same_start_and_a_finished_run_say_nothing(self):
        self.run_plan('--codex', status='done')  # a finished run leaves no session to resume
        self.assertEqual(self.lines(self.run_plan()), [])
        self.assertEqual(self.lines(self.run_plan()), [])

    def test_another_plan_says_nothing(self):
        self.run_plan()
        other = 'docs/plans/20261208-other.md'
        self.write(other, PLAN)
        self.assertEqual(self.lines(self.run_plan('--codex', target=other)), [])

    def test_a_dotted_path_of_an_earlier_session_matches_the_absolute_path(self):
        first = self.run_plan()
        common.write_json(first / 'session.json', dict(self.meta(first), target='./' + PLAN_REL))
        second = self.run_plan('--codex', target=str(self.repo / PLAN_REL))
        self.assertEqual(self.lines(second), [TO_CODEX])

    def test_a_resume_that_adds_the_safety_rules(self):
        rules = 'exact resume lost: the plan got the safety rules'
        self.write(PLAN_REL, PLAN)  # a plan of an earlier driver has no safety rules
        first = self.run_plan()
        self.assertEqual(self.lines(first, rules), [])  # a new run loses no session
        self.write(PLAN_REL, PLAN)
        second = self.resume(first)
        self.assertEqual([kind for kind, _ in self.lines(second, rules)], ['recovery'])
        third = self.resume(second)  # the plan has the rules, so this resume loses nothing
        self.assertEqual(self.lines(third, rules), [])

    def test_a_resume_that_a_kill_stops_after_the_plan_change_still_says_it(self):
        first = self.run_plan()
        self.write(PLAN_REL, PLAN)
        with unittest.mock.patch.object(sessions, 'session_owner', side_effect=KeyboardInterrupt), \
                self.assertRaises(KeyboardInterrupt):
            self.resume(first)
        self.assertFalse(layout.lacks_safety_rules(self.repo / PLAN_REL))
        second = self.resume(first)
        self.assertEqual([kind for kind, _ in self.lines(second, resumematch.RULES_ADDED)],
                         ['recovery'])
        third = self.resume(second)  # the new session did not take the record of its source
        self.assertEqual(self.lines(third, resumematch.RULES_ADDED), [])

    def test_a_resume_compares_with_its_source_and_not_with_the_newest_session(self):
        claude = self.run_plan()
        codex = self.run_plan('--codex')
        self.assertEqual(self.lines(self.resume(claude)), [])
        self.write('.ralphex/config', 'codex_command = /opt/tools/codex-routed\n')
        self.assertEqual(self.lines(self.resume(codex)), [(
            'recovery', 'before: executor codex, command codex; now: executor codex, '
                        'command codex-routed')])


class SupervisorSwitch(Starts):
    def switch(self, sdir):
        """The restart loop with a runner that loses Claude on its first attempt."""
        codes = [1, 0]

        def attempt(sup):
            sup.buf = 'ERROR: claude execution: not logged in\n'
            return codes.pop(0)

        with unittest.mock.patch.object(supervisor.Supervisor, 'attempt', attempt), \
                unittest.mock.patch.object(core, 'review_capability',
                                           return_value={'codex_executor': {'usable': True}}), \
                unittest.mock.patch.object(core, 'codex_fallback_blocker', return_value=None):
            sup = supervisor.Supervisor(sdir)
            self.addCleanup(sup.log.close)
            sup.run()
        return sup

    def test_it_says_it_and_records_the_codex_command(self):
        self.write('.ralphex/config', 'codex_command = /opt/tools/codex-routed\n')
        first = self.run_plan()
        self.assertEqual(self.meta(first)['runner_command'], 'claude')
        self.assertEqual(self.switch(first).state['status'], 'done')
        said = [('recovery', 'before: executor claude, command claude; now: executor codex, '
                             'command codex-routed')]
        self.assertEqual(self.lines(first), said)
        meta = self.meta(first)
        self.assertEqual((meta['executor'], meta['runner_command']), ('codex', 'codex-routed'))
        second = self.resume(self.ended(first))
        self.assertEqual(self.lines(second), [])
        self.assertEqual(self.meta(second)['runner_command'], 'codex-routed')


class PlainResume(Starts):
    def inputs(self):
        """What ralphex compares: the branch, HEAD, the base ref, the base commit and the plan."""
        return (git(self.repo, 'branch', '--show-current'), git(self.repo, 'rev-parse', 'HEAD'),
                git(self.repo, 'rev-parse', 'master'),
                git(self.repo, 'merge-base', 'master', 'HEAD'),
                (self.repo / PLAN_REL).read_bytes())

    def test_it_keeps_every_input_of_the_session(self):
        git(self.repo, 'switch', '-qc', 'add-cache')
        self.commit('cache.py')
        first = self.run_plan('--base-ref', 'master')
        base = git(self.repo, 'merge-base', 'master', 'HEAD')
        git(self.repo, 'switch', '-q', 'master')
        self.commit('base.py')  # the base branch moves on while the run waits
        git(self.repo, 'switch', '-q', 'add-cache')
        before = self.inputs()
        calls = []

        class Recorded(subprocess.Popen):
            def __init__(self, args, *rest, **kwargs):
                calls.append(args)
                super().__init__(args, *rest, **kwargs)

        codes, launches = [1, 0], []

        def attempt(sup):
            """A runner that crashes once, so the restart loop starts it again."""
            launches.append(sup.launch())
            sup.buf = 'ERROR: runner crashed\n'
            return codes.pop(0)

        with unittest.mock.patch.object(subprocess, 'Popen', Recorded), \
                unittest.mock.patch.object(supervisor.Supervisor, 'attempt', attempt), \
                unittest.mock.patch.dict(os.environ, {'AUTOPILOT_BACKOFF': '0'}):
            second = self.resume(first)
            sup = supervisor.Supervisor(second)
            self.addCleanup(sup.log.close)
            sup.run()
        old, new = self.meta(first), self.meta(second)
        self.assertEqual((new['argv'], new['repo']), (old['argv'], old['repo']))
        self.assertEqual(sup.state['status'], 'done')
        self.assertEqual(launches, [(old['repo'], old['argv'])] * 2)
        argv = old['argv']
        self.assertEqual(argv[argv.index('--base-ref') + 1], 'master')
        self.assertEqual(self.inputs(), before)
        self.assertEqual(git(self.repo, 'merge-base', 'master', 'HEAD'), base)
        self.assertEqual(self.lines(second), [])
        self.assertEqual(self.lines(second, resumematch.RULES_ADDED), [])
        words = {str(word) for args in calls
                 for word in (args.split() if isinstance(args, str) else args)}
        self.assertIn('rev-parse', words)  # the recorder saw the Git calls
        self.assertFalse(words & {'fetch', 'pull', 'rebase', 'merge'})


class WhatAStartCompares(unittest.TestCase):
    def test_a_session_with_no_runner_command_compares_the_executor_only(self):
        self.assertIsNone(resumematch.executor_change({'executor': 'claude'}, 'claude',
                                                      'agrouter'))
        self.assertIsNone(resumematch.executor_change({}, 'codex', 'codex'))
        self.assertEqual(resumematch.executor_change({'executor': 'claude'}, 'codex', 'codex'),
                         'before: executor claude; now: executor codex, command codex')

    def test_the_session_before_is_the_newest_of_this_kind_folder_and_target(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        repo, entries = str(ROOT), []
        for name, kind, folder, target, status, created in (
                # the newest one in the middle: the order of the entries must not decide
                ('first', 'run', repo, 'add caching', 'stopped', 1),
                ('second', 'run', repo, 'add caching', 'failed', 3),
                ('third', 'run', repo, 'add caching', 'stopped', 2),
                ('finished', 'run', repo, 'add caching', 'done', 9),
                ('planned', 'plan', repo, 'add caching', 'stopped', 9),
                # list_sessions of the source checkout also gives the run of a new worktree
                ('moved', 'run', repo + '-worktree', 'add caching', 'stopped', 9),
                ('logs', 'run', repo, 'add logs', 'stopped', 9)):
            sdir = Path(tmp.name) / 'sessions' / name
            sdir.mkdir(parents=True)
            (sdir / 'session.json').write_text(json.dumps(
                {'repo': folder, 'target': target, 'created': created}), encoding='utf-8')
            entries.append({'session': name, 'kind': kind, 'status': status})
        entries.append({'session': 'removed', 'kind': 'run', 'status': 'stopped'})
        with unittest.mock.patch.dict(os.environ, {'AUTOPILOT_STATE_DIR': tmp.name}):
            before = resumematch.session_before(entries, 'run', repo, 'add caching')
            self.assertEqual(before['created'], 3)
            self.assertIsNone(resumematch.session_before(entries, 'review', repo, 'add caching'))

    def test_the_session_before_keeps_the_modes_apart(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        repo, entries = str(ROOT), []
        for name, mode, created in (('plain', None, 1), ('review', 'review', 2),
                                    ('design', 'design', 3), ('check', 'design-review', 4)):
            sdir = Path(tmp.name) / 'sessions' / name
            sdir.mkdir(parents=True)
            (sdir / 'session.json').write_text(json.dumps(
                {'repo': repo, 'target': 'add caching', 'created': created,
                 **({'mode': mode} if mode else {})}), encoding='utf-8')
            entries.append({'session': name, 'kind': 'plan', 'status': 'stopped'})
        with unittest.mock.patch.dict(os.environ, {'AUTOPILOT_STATE_DIR': tmp.name}):
            for mode, name in ((None, 'plain'), ('review', 'review'), ('design', 'design'),
                               ('design-review', 'check')):
                before = resumematch.session_before(entries, 'plan', repo, 'add caching', mode)
                self.assertEqual(before['created'], {'plain': 1, 'review': 2, 'design': 3,
                                                     'check': 4}[name], mode)

    def test_the_text_of_a_plan_description_stays_as_it_is(self):
        for text in ('add caching', 'add caching ' + 'x' * 5000, None):
            self.assertEqual(resumematch.target_key(str(ROOT), text), text)

    def test_the_command_name_holds_no_secret(self):
        for secret in ('sk-very-secret', 'sk-very/secret'):
            cfg = {'claude_command': f'claude --api-key={secret}'}
            with unittest.mock.patch.object(sessions.gate, 'effective_config', return_value=cfg):
                self.assertEqual(sessions.runner_of('.', ['ralphex']),
                                 ('claude', 'claude --api-key=<set>'))


if __name__ == '__main__':
    unittest.main()
