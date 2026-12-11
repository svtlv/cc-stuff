"""Start the supervisor outside the host: the clean environment, the user job, the sleep guard
and the host-lifetime probe (Story 1 of the limit-recovery epic)."""
import argparse
import ast
import contextlib
import ctypes
import io
import itertools
import json
import os
from pathlib import Path, PurePosixPath
import plistlib
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / 'autopilot/skills/autopilot/scripts/autopilot.py'
sys.path.insert(0, str(DRIVER.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import temp_home  # noqa: E402,F401  (before the driver: no test reads the real home)
from autopilot_driver import (cli, common, control, hostenv, jobs, layout,  # noqa: E402
                              plancheck, probe, procinfo, sessions, sleepguard, supervisor, wake,
                              watch)
from test_autopilot_guard import own_sleep  # noqa: E402

# the session variables that an Orca chat, Claude Code and Codex set
SESSION_VARS = {
    'CLAUDECODE': '1',
    'CLAUDE_CODE_ENTRYPOINT': 'cli',
    'CLAUDE_CODE_SESSION_ID': 'sid',
    'CLAUDE_CODE_MESSAGING_TOKEN': 'secret-message-token',
    'ORCA_AGENT_SESSION_ID': 'orca-sid',
    'ORCA_AGENT_SESSION_SPAWN_TOKEN': 'secret-spawn-token',
    'ORCA_STRUCTURED_SESSION': '1',
    'CODEX_THREAD_ID': 'thread',
    'CODEX_SANDBOX': 'seatbelt',
    'CODEX_SANDBOX_NETWORK_DISABLED': '1',
    'GEMINI_CLI': '1',
    'OPENCODE': '1',
}
# account and provider values: not session variables, so the clean environment keeps them
ACCOUNT_VALUES = {
    'CLAUDE_CODE_OAUTH_TOKEN': 'secret-oauth-token',
    'CLAUDE_CODE_USE_BEDROCK': '1',
    'CLAUDE_CODE_USE_VERTEX': '1',
    'CLAUDE_CODE_USE_FOUNDRY': '1',
}
# values that must survive: the PATH, the config folders and an unrelated variable
KEPT_VALUES = {
    'PATH': '/usr/bin:/bin',
    'CLAUDE_CONFIG_DIR': '/home/u/.claude-work',
    'CODEX_HOME': '/home/u/.codex-work',
    'HOME': '/home/u',
    'SOME_OTHER_SETTING': 'keep-me',
}


class CleanEnvironment(unittest.TestCase):
    def test_no_host_variable_remains(self):
        env = hostenv.clean_env({**SESSION_VARS, **KEPT_VALUES})
        for name in SESSION_VARS:
            with self.subTest(name=name):
                self.assertNotIn(name, env)
        self.assertEqual(hostenv.host_vars_in(env), [])

    def test_the_path_the_config_folders_and_unrelated_values_stay(self):
        env = hostenv.clean_env({**SESSION_VARS, **KEPT_VALUES})
        self.assertEqual(env, KEPT_VALUES)

    def test_the_four_account_and_provider_values_stay(self):
        env = hostenv.clean_env({**SESSION_VARS, **ACCOUNT_VALUES, **KEPT_VALUES})
        for name, value in ACCOUNT_VALUES.items():
            with self.subTest(name=name):
                self.assertEqual(env[name], value)
        self.assertEqual(hostenv.host_vars_in(env), [])

    def test_user_settings_of_claude_code_stay(self):
        settings = {'CLAUDE_CODE_GIT_BASH_PATH': 'C:/Git/bash.exe', 'CLAUDE_CODE_SKIP_VERTEX_AUTH': '1',
                    'CLAUDE_CODE_SUBAGENT_MODEL': 'm', 'CLAUDE_CODE_MAX_OUTPUT_TOKENS': '9'}
        env = hostenv.clean_env({**SESSION_VARS, **settings})
        for name, value in settings.items():
            with self.subTest(name=name):
                self.assertEqual(env[name], value)
        self.assertEqual(hostenv.host_vars_in(env), [])

    def test_a_token_login_leaves_no_session_variable_and_names_the_kept_value(self):
        env = hostenv.clean_env({**SESSION_VARS, 'CLAUDE_CODE_OAUTH_TOKEN': 'tok'})
        self.assertEqual(hostenv.host_vars_in(env), [])
        self.assertEqual(hostenv.kept_account_vars(env), ['CLAUDE_CODE_OAUTH_TOKEN'])
        # the names only: no value reaches the list
        self.assertNotIn('tok', json.dumps(hostenv.kept_account_vars(env)))

    def test_kept_account_vars_is_empty_in_a_chat_that_sets_none(self):
        self.assertEqual(hostenv.kept_account_vars({**SESSION_VARS, **KEPT_VALUES}), [])

    def test_kept_account_vars_is_sorted_and_lists_only_the_set_ones(self):
        env = {'CLAUDE_CODE_USE_VERTEX': '1', 'CLAUDE_CODE_OAUTH_TOKEN': 't', 'PATH': 'x'}
        self.assertEqual(hostenv.kept_account_vars(env),
                         ['CLAUDE_CODE_OAUTH_TOKEN', 'CLAUDE_CODE_USE_VERTEX'])

    def test_host_vars_in_lists_the_session_variables_that_remain_sorted(self):
        env = {**SESSION_VARS, **ACCOUNT_VALUES, **KEPT_VALUES}
        self.assertEqual(hostenv.host_vars_in(env), sorted(SESSION_VARS))

    def test_the_input_mapping_is_not_changed(self):
        source = {**SESSION_VARS, **ACCOUNT_VALUES, **KEPT_VALUES}
        before = dict(source)
        env = hostenv.clean_env(source)
        self.assertEqual(source, before)
        env['ADDED'] = '1'
        self.assertNotIn('ADDED', source)

    def test_the_default_is_the_process_environment(self):
        with unittest.mock.patch.dict(os.environ, {**SESSION_VARS, 'KEEP_ME': '1'}, clear=True):
            env = hostenv.clean_env()
            self.assertEqual(hostenv.host_vars_in(), sorted(SESSION_VARS))
        self.assertEqual(hostenv.host_vars_in(env), [])
        self.assertEqual(env['KEEP_ME'], '1')
        self.assertIsNot(env, os.environ)

    def test_the_rules_by_name(self):
        for name in ('CLAUDECODE', 'CODEX_THREAD_ID', 'GEMINI_CLI', 'OPENCODE', 'ORCA_ANYTHING',
                     'CLAUDE_CODE_ANYTHING', 'CODEX_SANDBOX', 'CODEX_SANDBOX_NETWORK_DISABLED'):
            with self.subTest(removed=name):
                self.assertTrue(hostenv.is_host_var(name))
        for name in ('PATH', 'CLAUDE_CONFIG_DIR', 'CODEX_HOME', 'CLAUDE_API_KEY', 'ORCA',
                     'MY_ORCA_VALUE', 'CODEX_HOME_EXTRA', 'AUTOPILOT_SESSION',
                     *ACCOUNT_VALUES):
            with self.subTest(kept=name):
                self.assertFalse(hostenv.is_host_var(name))

    def test_common_has_no_second_copy_of_the_rules(self):
        self.assertFalse(hasattr(common, 'HOST_SESSION_VARS'))

    def test_host_detection_still_reads_the_launcher_environment(self):
        # detect_host runs before the cleaning: the clean copy no longer shows the host
        with unittest.mock.patch.dict(os.environ, {'CLAUDECODE': '1'}, clear=True):
            self.assertEqual(common.detect_host()['name'], 'claude-code')
            clean = hostenv.clean_env()
        self.assertNotIn('CLAUDECODE', clean)


class EnvFile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'supervisor.env'

    def test_it_returns_the_mapping_and_deletes_the_file(self):
        self.path.write_text(json.dumps({'PATH': '/bin', 'KEEP': '1'}))
        self.assertEqual(hostenv.load_env_file(self.path), {'PATH': '/bin', 'KEEP': '1'})
        self.assertFalse(self.path.exists())

    def test_a_missing_file_returns_none(self):
        self.assertIsNone(hostenv.load_env_file(self.path))

    def test_a_malformed_file_returns_none_and_is_deleted(self):
        self.path.write_text('{not json')
        self.assertIsNone(hostenv.load_env_file(self.path))
        self.assertFalse(self.path.exists())

    def test_a_file_that_is_not_a_mapping_returns_none_and_is_deleted(self):
        self.path.write_text('["PATH", "/bin"]')
        self.assertIsNone(hostenv.load_env_file(self.path))
        self.assertFalse(self.path.exists())

    def test_the_file_is_deleted_a_second_load_finds_nothing(self):
        self.path.write_text('{"A": "1"}')
        hostenv.load_env_file(str(self.path))
        self.assertIsNone(hostenv.load_env_file(str(self.path)))

    def test_every_value_is_a_string(self):
        self.path.write_text(json.dumps({'A': 1, 'B': None}))
        self.assertEqual(hostenv.load_env_file(self.path), {'A': '1', 'B': 'None'})


class RunnerEnvironment(unittest.TestCase):
    def test_the_runner_of_spawn_gets_no_host_variable(self):
        with tempfile.TemporaryDirectory() as tmp:
            sdir = Path(tmp)
            (sdir / 'session.json').write_text(json.dumps({
                'repo': tmp, 'argv': ['ralphex', 'plan.md']}))
            sup = supervisor.Supervisor(sdir)
            try:
                with unittest.mock.patch.dict(os.environ, {**SESSION_VARS, **KEPT_VALUES,
                                                           **ACCOUNT_VALUES}, clear=True), \
                        unittest.mock.patch.object(subprocess, 'Popen') as popen, \
                        unittest.mock.patch.object(threading, 'Thread'):
                    popen.return_value.pid = 4321  # spawn saves it
                    sup.spawn()
                env = popen.call_args.kwargs['env']
            finally:
                sup.remove_runner_folder()
                sup.log.close()
        self.assertEqual(hostenv.host_vars_in(env), [])
        for name in SESSION_VARS:
            with self.subTest(name=name):
                self.assertNotIn(name, env)
        for name, value in {**ACCOUNT_VALUES, 'CLAUDE_CONFIG_DIR': KEPT_VALUES['CLAUDE_CONFIG_DIR'],
                            'CODEX_HOME': KEPT_VALUES['CODEX_HOME'],
                            'SOME_OTHER_SETTING': 'keep-me'}.items():
            with self.subTest(kept=name):
                self.assertEqual(env[name], value)

    def test_spawn_adds_its_own_values_after_the_cleaning(self):
        with tempfile.TemporaryDirectory() as tmp:
            sdir = Path(tmp)
            (sdir / 'session.json').write_text(json.dumps({
                'repo': tmp, 'argv': ['ralphex', 'plan.md']}))
            sup = supervisor.Supervisor(sdir)
            try:
                with unittest.mock.patch.dict(os.environ, {**SESSION_VARS, 'PATH': '/usr/bin'},
                                              clear=True), \
                        unittest.mock.patch.object(subprocess, 'Popen') as popen, \
                        unittest.mock.patch.object(threading, 'Thread'):
                    popen.return_value.pid = 4321  # spawn saves it
                    sup.spawn()
                env = popen.call_args.kwargs['env']
                folder = sup.run_tmp
                self.assertTrue((folder / 'state').is_dir())
            finally:
                sup.remove_runner_folder()
                sup.log.close()
        self.assertFalse(folder.exists())
        self.assertNotIn('AUTOPILOT_SESSION', env)
        self.assertEqual(env['AUTOPILOT_STATE_DIR'], str(folder / 'state'))
        self.assertEqual(env['PATH'], str(folder / 'bin') + os.pathsep + '/usr/bin')
        self.assertEqual(env['AUTOPILOT_PYTHON'], sys.executable)
        self.assertEqual(env['NO_COLOR'], '1')
        self.assertEqual(hostenv.host_vars_in(env), [])


    def test_no_value_names_the_real_state_root_or_the_session_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'live-state'
            sdir = root / 'sessions' / 's1'
            sdir.mkdir(parents=True)
            (sdir / 'session.json').write_text(json.dumps({
                'repo': tmp, 'argv': ['ralphex', 'plan.md']}))
            sup = supervisor.Supervisor(sdir)
            try:
                with unittest.mock.patch.dict(os.environ, {
                        'PATH': '/usr/bin', 'AUTOPILOT_STATE_DIR': str(root),
                        'AUTOPILOT_SESSION': str(sdir),
                        'AUTOPILOT_MIRROR_FENCE': autopilot_fence.FENCE}, clear=True), \
                        unittest.mock.patch.object(subprocess, 'Popen') as popen, \
                        unittest.mock.patch.object(threading, 'Thread'):
                    popen.return_value.pid = 4321  # spawn saves it
                    sup.spawn()
                    first = sup.run_tmp
                    shutil.rmtree(first / 'bin')  # a cleaned temp folder: the next attempt
                    sup.spawn()                   # writes the shims again
                # the runner start, not a Git call of the state mirror
                env = [c.kwargs['env'] for c in popen.call_args_list
                       if 'AUTOPILOT_PYTHON' in (c.kwargs.get('env') or {})][-1]
                self.assertEqual(sup.run_tmp, first)
                shims = sorted(p.stem for p in (first / 'bin').iterdir())
                self.assertEqual(shims, ['autopilot-editor', 'fzf'])
                for name, value in env.items():
                    with self.subTest(name=name):
                        self.assertNotIn(str(root), value)
                self.assertFalse((sdir / 'bin').exists())
                # a driver command of a task reaches no real state mirror
                self.assertEqual(env['AUTOPILOT_MIRROR_FENCE'], str(first))
            finally:
                sup.remove_runner_folder()
                sup.log.close()

    def test_the_shims_work_without_the_session_variables(self):
        with tempfile.TemporaryDirectory(prefix='autopilot with spaces ') as tmp:
            sdir = Path(tmp) / "session's folder"
            sdir.mkdir()
            bindir = sessions.write_shims(sdir, Path(tmp) / 'run bin')
            env = {k: v for k, v in os.environ.items() if k != 'AUTOPILOT_SESSION'}
            env['AUTOPILOT_STATE_DIR'] = str(Path(tmp) / 'throwaway')
            suffix = '.cmd' if common.WINDOWS else ''
            res = subprocess.run([str(bindir / f'fzf{suffix}'), '--prompt', 'Pick one'],
                                 input='a\nb\n', capture_output=True, text=True, env=env,
                                 cwd=tmp, timeout=60)
            self.assertEqual(res.returncode, 1, res.stderr)
            self.assertEqual((sdir / 'fzf-question.txt').read_text(), 'Pick one')
            self.assertEqual((sdir / 'fzf-options.txt').read_text(), 'a\nb\n')
            (sdir / 'draft-edited.md').write_text('edited')
            target = Path(tmp) / 'draft.md'
            res = subprocess.run([str(bindir / f'autopilot-editor{suffix}'), str(target)],
                                 capture_output=True, text=True, env=env, cwd=tmp, timeout=60)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(target.read_text(), 'edited')


PLAN = ('# Plan\n\n## Context\n\nText.\n\n## Implementation Steps\n\n'
        '### Task 1: One\n\n- [ ] add a test\n')


class SafetyRules(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.plan = Path(tmp.name) / 'plan.md'

    def test_the_section_goes_above_the_first_task_once(self):
        for end in ('\n', '\r\n'):
            with self.subTest(end=repr(end)):
                self.plan.write_bytes(PLAN.replace('\n', end).encode())
                before = plancheck.check_plan(self.plan)
                self.assertTrue(layout.ensure_safety_rules(self.plan))
                self.assertFalse(layout.ensure_safety_rules(self.plan))
                text = self.plan.read_bytes().decode()
                self.assertEqual(text.count(layout.SAFETY_HEADING), 1)
                self.assertEqual(text.count('\n'), text.count(end))
                self.assertLess(text.index(layout.SAFETY_HEADING),
                                text.index('## Implementation Steps'))
                self.assertIn(f'## Implementation Steps{end}{end}### Task 1', text)
                for part in ('`mktemp -d`', 'a variable with a new name', 'one shell call',
                             'a flow file, the state mirror or the worktree of another story',
                             'Never run `rm` on this worktree, the state root or the mirror'):
                    self.assertIn(part, text)
                after = plancheck.check_plan(self.plan)
                for key in ('verdict', 'status', 'warnings', 'checkboxes', 'tasks'):
                    self.assertEqual(after[key], before[key], key)

    def test_a_task_header_in_a_code_block_is_no_task(self):
        self.plan.write_text('# Plan\n\n```\n### Task 9: sample\n```\n\n### Task 1: One\n')
        layout.ensure_safety_rules(self.plan)
        text = self.plan.read_text()
        self.assertLess(text.index('Task 9'), text.index(layout.SAFETY_HEADING))
        self.assertLess(text.index(layout.SAFETY_HEADING), text.index('### Task 1'))

    def test_a_plan_that_a_link_moved_out_of_the_root_gets_no_write(self):
        root, elsewhere = Path(self.plan.parent) / 'wt', Path(self.plan.parent) / 'elsewhere'
        (root / 'docs').mkdir(parents=True)
        elsewhere.mkdir()
        (elsewhere / 'plan.md').write_text(PLAN)
        try:
            (root / 'docs/plans').symlink_to(elsewhere)  # made after the check of the path
        except (OSError, NotImplementedError):
            self.skipTest('no symbolic links here')
        with self.assertRaises(ValueError):
            layout.ensure_safety_rules(root / 'docs/plans/plan.md', root)
        self.assertEqual((elsewhere / 'plan.md').read_text(), PLAN)
        inside = root / 'own.md'
        inside.write_text(PLAN)
        self.assertTrue(layout.ensure_safety_rules(inside, root))

    def test_a_plan_with_no_task_gets_it_at_the_end_and_a_missing_plan_nothing(self):
        self.assertFalse(layout.ensure_safety_rules(self.plan))
        self.assertFalse(self.plan.exists())
        self.plan.write_text('# Plan')
        self.assertTrue(layout.ensure_safety_rules(self.plan))
        self.assertTrue(self.plan.read_text().startswith(f'# Plan\n\n{layout.SAFETY_HEADING}\n'))

    def test_the_briefs_and_the_context_line_carry_the_rule(self):
        refs = common.SCRIPT.parents[1] / 'references'
        for name in ('orchestrator.md', 'worker.md'):
            with self.subTest(name=name):
                text = ' '.join((refs / name).read_text(encoding='utf-8').split())
                self.assertIn('`mktemp -d` folder in a new variable', text)
                self.assertIn('inside one shell call', text)
                self.assertIn("another story's worktree", text)
        line = layout.context_block({'context_files': [],
                                     'folders': {'backlog': {'path': 'docs/backlog'}}})
        self.assertIn('mktemp -d', line)
        self.assertIn('never deletes or writes the autopilot state folder', line)
        self.assertNotIn('\n', line)


CLEAN_ENV = {'PATH': '/usr/bin:/bin', 'CLAUDE_CODE_OAUTH_TOKEN': 'secret-oauth-token',
             'CLAUDE_CONFIG_DIR': '/home/u/.claude-work'}
SUPERVISE = ['/usr/bin/python3', '/plugin/autopilot.py', '_supervise']


class FakeTools:
    """A scripted `common.run_quiet`: the first word pair of argv picks the result."""

    def __init__(self, results=None):
        self.results = results or {}
        self.calls = []
        self.plist = None       # the plist at the moment `launchctl bootstrap` ran
        self.plist_mode = None
        self.env_files = {}     # path -> text of the env file when a command ran

    def __call__(self, argv, **kwargs):
        argv = [str(a) for a in argv]
        self.calls.append(argv)
        if argv[:2] == ['launchctl', 'bootstrap']:
            path = Path(argv[3])
            self.plist = plistlib.loads(path.read_bytes())
            self.plist_mode = path.stat().st_mode & 0o777
        for token in argv:
            if token.endswith(jobs.ENV_FILE) and Path(token).exists():
                self.env_files[token] = Path(token).read_text()
        for size in (3, 2):
            key = ' '.join(argv[:size])
            if key in self.results:
                return self.results[key]
        return 0, ''

    def argvs(self, *prefix):
        return [c for c in self.calls if c[:len(prefix)] == list(prefix)]


class LaunchBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.sdir = Path(self.tmp.name) / 'session-1'
        self.sdir.mkdir()
        self.repo = self.tmp.name
        self.log = self.sdir / 'supervisor.log'
        self.argv = [*SUPERVISE, str(self.sdir)]
        self.env_path = self.sdir / jobs.ENV_FILE
        self.plist_path = self.sdir / jobs.PLIST_FILE
        self.tools = FakeTools()
        for patch in (unittest.mock.patch.object(common, 'run_quiet', self.tools),
                      unittest.mock.patch.object(jobs, 'user_domain', return_value='gui/501'),
                      unittest.mock.patch.dict(os.environ, {jobs.LAUNCH_METHOD_ENV: ''})):
            patch.start()
            self.addCleanup(patch.stop)
        os.environ.pop(jobs.LAUNCH_METHOD_ENV, None)

    def launch(self, system, force=None, popen=None, which=None):
        """Run `launch_job` on a patched system; returns (job, the Popen mock)."""
        which = which if which is not None else (lambda name: f'/usr/bin/{name}')
        with unittest.mock.patch.object(jobs, 'system', return_value=system), \
                unittest.mock.patch.object(shutil, 'which', side_effect=which), \
                unittest.mock.patch.object(subprocess, 'Popen') as fake_popen:
            fake_popen.return_value.pid = 4242
            fake_popen.return_value.poll.return_value = None
            if popen is not None:
                fake_popen.side_effect = popen
            job = jobs.launch_job(self.argv, self.repo, self.log, self.sdir, CLEAN_ENV,
                                  force=force)
        return job, fake_popen

    def tail(self, method, label):
        return ['--launch-method', method, '--launch-label', label]


class MacLaunch(LaunchBase):
    def test_launchd_bootstraps_a_plist_and_deletes_it(self):
        job, popen = self.launch('darwin')
        self.assertEqual(job.method, 'launchd')
        self.assertTrue(job.label.startswith('autopilot-session-1-'))
        self.assertEqual(self.tools.calls[0][:3], ['launchctl', 'bootstrap', 'gui/501'])
        self.assertEqual(self.tools.calls[0][3], str(self.plist_path))
        self.assertFalse(self.plist_path.exists())
        popen.assert_not_called()
        self.assertEqual(job.attempts, [])

    def test_the_plist_content(self):
        job, _ = self.launch('darwin')
        plist = self.tools.plist
        self.assertEqual(plist['Label'], job.label)
        self.assertTrue(plist['AbandonProcessGroup'])
        self.assertTrue(plist['RunAtLoad'])
        self.assertNotIn('KeepAlive', plist)
        self.assertEqual(plist['WorkingDirectory'], self.repo)
        self.assertEqual(plist['StandardOutPath'], str(self.log))
        self.assertEqual(plist['StandardErrorPath'], str(self.log))
        self.assertEqual(plist['ProgramArguments'],
                         [*self.argv, '--env-file', str(self.env_path),
                          *self.tail('launchd', job.label)])

    def test_no_secret_value_reaches_the_plist_or_any_argv(self):
        self.launch('darwin')
        self.assertNotIn('secret-oauth-token', json.dumps(self.tools.plist))
        for call in self.tools.calls:
            self.assertNotIn('secret-oauth-token', ' '.join(call))

    @unittest.skipIf(os.name == 'nt', 'a mode 0600 file means nothing on Windows')
    def test_the_plist_and_the_env_file_are_private(self):
        self.launch('darwin')
        self.assertEqual(self.tools.plist_mode, 0o600)
        self.assertEqual(self.env_path.stat().st_mode & 0o777, 0o600)

    def test_the_env_file_holds_the_clean_environment(self):
        self.launch('darwin')
        self.assertEqual(json.loads(self.env_path.read_text()), CLEAN_ENV)

    def test_a_failed_bootstrap_falls_back_to_submit(self):
        self.tools.results['launchctl bootstrap'] = (5, 'Bootstrap failed: 5')
        job, popen = self.launch('darwin')
        self.assertEqual(job.method, 'launchctl-submit')
        submit = self.tools.argvs('launchctl', 'submit')[0]
        self.assertEqual(submit[:7], ['launchctl', 'submit', '-l', job.label, '-o',
                                      str(self.log), '-e'])
        self.assertEqual(submit[7:10], [str(self.log), '--', *self.argv[:1]])
        self.assertEqual(submit[9:], [*self.argv, '--env-file', str(self.env_path),
                                      *self.tail('launchctl-submit', job.label)])
        self.assertEqual([m for m, _ in job.attempts], ['launchd'])
        self.assertIn('Bootstrap failed', job.attempts[0][1])
        popen.assert_not_called()
        self.assertFalse(self.plist_path.exists())

    def test_a_timed_out_bootstrap_boots_the_job_out_before_the_fallback(self):
        # launchd may have accepted the job: the fallback must not start a second supervisor
        self.tools.results['launchctl bootstrap'] = (None, 'timed out after 15 seconds')
        job, _ = self.launch('darwin')
        self.assertEqual(job.method, 'launchctl-submit')
        label = self.tools.plist['Label']
        bootout = ['launchctl', 'bootout', f'gui/501/{label}']
        self.assertIn(bootout, self.tools.calls)
        self.assertLess(self.tools.calls.index(bootout),
                        self.tools.calls.index(self.tools.argvs('launchctl', 'submit')[0]))

    def test_the_env_file_is_rewritten_for_submit(self):
        self.tools.results['launchctl bootstrap'] = (5, 'no')
        self.launch('darwin')
        self.assertEqual(json.loads(self.env_path.read_text()), CLEAN_ENV)

    def test_both_manager_methods_failing_fall_back_to_popen(self):
        self.tools.results['launchctl bootstrap'] = (5, 'no')
        self.tools.results['launchctl submit'] = (1, 'no')
        job, popen = self.launch('darwin')
        self.assertEqual(job.method, 'popen')
        self.assertEqual([m for m, _ in job.attempts], ['launchd', 'launchctl-submit'])
        popen.assert_called_once()
        self.assertFalse(self.env_path.exists())
        self.assertFalse(self.plist_path.exists())
        # the half-made submit job is removed
        self.assertEqual(self.tools.argvs('launchctl', 'remove')[0][2], self.tools.argvs(
            'launchctl', 'submit')[0][3])

    def test_a_missing_launchctl_falls_back_to_popen(self):
        self.tools.results['launchctl bootstrap'] = (None, '[Errno 2] No such file')
        self.tools.results['launchctl submit'] = (None, '[Errno 2] No such file')
        job, _ = self.launch('darwin')
        self.assertEqual(job.method, 'popen')
        self.assertFalse(self.env_path.exists())

    def test_a_stale_env_file_is_replaced(self):
        self.env_path.write_text('old')
        self.launch('darwin')
        self.assertEqual(json.loads(self.env_path.read_text()), CLEAN_ENV)

    def test_stop_boots_the_job_out_and_deletes_the_env_file(self):
        job, _ = self.launch('darwin')
        self.tools.calls.clear()
        job.stop()
        self.assertEqual(self.tools.calls, [['launchctl', 'bootout', f'gui/501/{job.label}']])
        self.assertFalse(self.env_path.exists())

    def test_stop_of_a_submit_job_removes_it(self):
        self.tools.results['launchctl bootstrap'] = (5, 'no')
        job, _ = self.launch('darwin')
        self.tools.calls.clear()
        job.stop()
        self.assertEqual(self.tools.calls, [['launchctl', 'remove', job.label]])
        self.assertFalse(self.env_path.exists())


class LinuxLaunch(LaunchBase):
    def test_systemd_run_argv(self):
        job, popen = self.launch('linux')
        self.assertEqual(job.method, 'systemd-run')
        self.assertEqual(self.tools.calls[0], [
            'systemd-run', '--user', '--collect', f'--unit={job.label}',
            '--property=Type=exec', '--property=KillMode=process',
            f'--property=StandardOutput=append:{self.log}', '--', *self.argv,
            '--env-file', str(self.env_path), *self.tail('systemd-run', job.label)])
        popen.assert_not_called()
        self.assertEqual(json.loads(self.env_path.read_text()), CLEAN_ENV)

    def test_systemd_run_keeps_a_dollar_and_a_percent_literal(self):
        self.argv = [*SUPERVISE, '/state/${HOME}/s%h/session-1']
        self.log = PurePosixPath('/state/${HOME}/s%h/supervisor.log')  # also when run on Windows
        self.launch('linux')
        call = self.tools.calls[0]
        self.assertIn('/state/$${HOME}/s%%h/session-1', call)
        self.assertIn('--property=StandardOutput=append:/state/${HOME}/s%h/supervisor.log'
                      .replace('$', '$$').replace('%', '%%'), call)
        self.assertNotIn('/state/${HOME}/s%h/session-1', call)

    def test_no_secret_value_reaches_an_argv(self):
        self.launch('linux')
        for call in self.tools.calls:
            self.assertNotIn('secret-oauth-token', ' '.join(call))

    def test_a_failed_systemd_run_removes_the_env_file_and_the_unit_then_falls_back(self):
        self.tools.results['systemd-run --user'] = (1, 'Failed to connect to bus')
        job, popen = self.launch('linux')
        self.assertEqual(job.method, 'popen')
        self.assertEqual([m for m, _ in job.attempts], ['systemd-run'])
        self.assertIn('Failed to connect to bus', job.attempts[0][1])
        unit = self.tools.calls[0][3].split('=', 1)[1]
        self.assertIn(['systemctl', '--user', 'stop', unit], self.tools.calls)
        self.assertIn(['systemctl', '--user', 'reset-failed', unit], self.tools.calls)
        self.assertFalse(self.env_path.exists())
        popen.assert_called_once()

    def test_a_missing_systemd_run_falls_back_without_a_call(self):
        job, popen = self.launch('linux', which=lambda name: None)
        self.assertEqual(job.method, 'popen')
        self.assertEqual(self.tools.calls, [])
        self.assertEqual(job.attempts[0][0], 'systemd-run')
        self.assertFalse(self.env_path.exists())
        popen.assert_called_once()

    def test_stop_stops_the_unit_resets_it_and_deletes_the_env_file(self):
        job, _ = self.launch('linux')
        self.tools.calls.clear()
        job.stop()
        self.assertEqual(self.tools.calls, [['systemctl', '--user', 'stop', job.label],
                                            ['systemctl', '--user', 'reset-failed', job.label]])
        self.assertFalse(self.env_path.exists())


class WindowsLaunch(LaunchBase):
    def test_the_breakaway_flags_and_env_are_passed_directly(self):
        job, popen = self.launch('windows')
        self.assertEqual(job.method, 'job-breakaway')
        flags = (jobs.CREATE_NEW_PROCESS_GROUP | jobs.DETACHED_PROCESS
                 | jobs.CREATE_BREAKAWAY_FROM_JOB)
        self.assertEqual(popen.call_args.kwargs['creationflags'], flags)
        self.assertEqual(popen.call_args.kwargs['env'], CLEAN_ENV)
        self.assertEqual(popen.call_args.args[0],
                         [*self.argv, *self.tail('job-breakaway', '')])
        self.assertEqual(popen.call_args.kwargs['cwd'], self.repo)
        self.assertEqual(job.pid, 4242)

    def test_no_file_and_no_service_command(self):
        self.launch('windows')
        self.assertEqual(list(self.sdir.glob('supervisor.*')), [self.log])
        self.assertEqual(self.tools.calls, [])

    def test_a_job_that_forbids_a_breakaway_falls_back_to_the_plain_start(self):
        calls = []

        def popen(argv, **kwargs):
            calls.append(kwargs)
            if kwargs.get('creationflags', 0) & jobs.CREATE_BREAKAWAY_FROM_JOB:
                raise OSError('access denied')
            return unittest.mock.Mock(pid=77)

        plain = {'creationflags': 0x208}
        with unittest.mock.patch.object(common, 'detach_kwargs', return_value=plain):
            job, _ = self.launch('windows', popen=popen)
        self.assertEqual(job.method, 'popen')
        self.assertEqual([m for m, _ in job.attempts], ['job-breakaway'])
        self.assertIn('access denied', job.attempts[0][1])
        self.assertEqual(calls[1]['creationflags'], 0x208)
        self.assertEqual(calls[1]['env'], CLEAN_ENV)
        self.assertEqual(job.pid, 77)

    def test_force_popen_uses_the_plain_flags_at_once(self):
        with unittest.mock.patch.object(common, 'detach_kwargs',
                                        return_value={'creationflags': 0x208}):
            job, popen = self.launch('windows', force='popen')
        self.assertEqual(job.method, 'popen')
        popen.assert_called_once()
        self.assertEqual(popen.call_args.kwargs['creationflags'], 0x208)


class PopenMethod(LaunchBase):
    def test_popen_passes_env_directly_writes_no_file_and_names_its_method(self):
        job, popen = self.launch('other')
        self.assertEqual(job.method, 'popen')
        self.assertEqual(job.label, '')
        self.assertEqual(popen.call_args.args[0], [*self.argv, *self.tail('popen', '')])
        self.assertEqual(popen.call_args.kwargs['env'], CLEAN_ENV)
        self.assertEqual(popen.call_args.kwargs['cwd'], self.repo)
        self.assertEqual(popen.call_args.kwargs['stdin'], subprocess.DEVNULL)
        self.assertEqual(popen.call_args.kwargs['stderr'], subprocess.STDOUT)
        for key, value in common.detach_kwargs().items():
            self.assertEqual(popen.call_args.kwargs[key], value)
        self.assertFalse(self.env_path.exists())
        self.assertEqual(self.tools.calls, [])

    def test_force_popen_skips_the_manager_methods(self):
        job, popen = self.launch('darwin', force='popen')
        self.assertEqual(job.method, 'popen')
        self.assertEqual(self.tools.calls, [])
        popen.assert_called_once()
        self.assertEqual(job.attempts, [])

    def test_the_test_hook_forces_popen(self):
        with unittest.mock.patch.dict(os.environ, {jobs.LAUNCH_METHOD_ENV: 'popen'}):
            job, _ = self.launch('linux')
        self.assertEqual(job.method, 'popen')
        self.assertEqual(self.tools.calls, [])

    def test_the_output_goes_to_the_log_file(self):
        _, popen = self.launch('other')
        self.assertEqual(popen.call_args.kwargs['stdout'].name, str(self.log))

    def test_stop_kills_a_running_process_only(self):
        job, popen = self.launch('other')
        with unittest.mock.patch.object(common, 'kill_tree') as kill:
            job.stop()
            kill.assert_called_once_with(4242, graceful=False)
            kill.reset_mock()
            popen.return_value.poll.return_value = 0
            job.stop()
            kill.assert_not_called()
        self.assertEqual(self.tools.calls, [])

    def test_poll_and_pid_use_the_process(self):
        job, popen = self.launch('other')
        self.assertIsNone(job.poll())
        self.assertEqual(job.pid, 4242)
        popen.return_value.poll.return_value = 3
        self.assertEqual(job.poll(), 3)


class ManagerJobState(LaunchBase):
    """`poll()` of a manager job: the pid from state.json, else the manager."""

    def job(self, method):
        return jobs.Job(method, 'autopilot-x-1', self.sdir)

    def write_state(self, **state):
        (self.sdir / 'state.json').write_text(json.dumps(state))

    def test_the_pid_is_unknown_while_the_state_says_starting(self):
        self.write_state(status='starting')
        self.assertIsNone(self.job('launchd').pid)

    def test_the_pid_is_the_one_the_supervisor_wrote(self):
        self.write_state(status='running', pid=777)
        self.assertEqual(self.job('launchd').pid, 777)

    def test_a_missing_state_file_means_no_pid(self):
        self.assertIsNone(self.job('systemd-run').pid)

    def test_a_known_pid_is_checked_by_the_process_table(self):
        self.write_state(status='running', pid=777)
        with unittest.mock.patch.object(common, 'pid_alive', return_value=True):
            self.assertIsNone(self.job('launchd').poll())
        with unittest.mock.patch.object(common, 'pid_alive', return_value=False):
            self.assertEqual(self.job('launchd').poll(), 0)
        self.assertEqual(self.tools.calls, [])

    def test_launchd_asks_launchctl_print_while_the_pid_is_unknown(self):
        self.write_state(status='starting')
        self.tools.results['launchctl print'] = (0, 'state = running\n')
        self.assertIsNone(self.job('launchd').poll())
        self.assertEqual(self.tools.calls[-1], ['launchctl', 'print', 'gui/501/autopilot-x-1'])

    def test_a_loaded_job_that_has_ended_is_exited(self):
        self.write_state(status='starting')
        self.tools.results['launchctl print'] = (
            0, 'state = not running\n\tlast exit code = 78: EX_CONFIG\n')
        self.assertEqual(self.job('launchctl-submit').poll(), 0)

    def test_a_job_that_has_not_started_yet_is_alive(self):
        self.write_state(status='starting')
        self.tools.results['launchctl print'] = (
            0, 'state = not running\n\tlast exit code = (never exited)\n')
        self.assertIsNone(self.job('launchd').poll())

    def test_a_job_the_manager_does_not_know_is_exited(self):
        self.write_state(status='starting')
        self.tools.results['launchctl print'] = (113, 'Could not find service')
        self.assertEqual(self.job('launchd').poll(), 0)

    def test_systemd_states(self):
        self.write_state(status='starting')
        for out, alive in (('active', True), ('activating', True), ('failed', False),
                           ('inactive', False), ('unknown', False)):
            with self.subTest(state=out):
                self.tools.results['systemctl --user is-active'] = (0 if alive else 3, out)
                result = self.job('systemd-run').poll()
                self.assertEqual(result is None, alive)
        self.assertEqual(self.tools.calls[-1],
                         ['systemctl', '--user', 'is-active', 'autopilot-x-1'])

    def test_a_manager_that_cannot_answer_counts_the_job_as_alive(self):
        self.write_state(status='starting')
        self.tools.results['launchctl print'] = (None, 'timed out')
        self.tools.results['systemctl --user is-active'] = (None, 'timed out')
        self.assertIsNone(self.job('launchd').poll())
        self.assertIsNone(self.job('systemd-run').poll())


class ReleaseJob(LaunchBase):
    def test_launchd_boots_the_job_out(self):
        jobs.release_job('launchd', 'autopilot-x-1')
        self.assertEqual(self.tools.calls, [['launchctl', 'bootout', 'gui/501/autopilot-x-1']])

    def test_submit_removes_the_job(self):
        jobs.release_job('launchctl-submit', 'autopilot-x-1')
        self.assertEqual(self.tools.calls, [['launchctl', 'remove', 'autopilot-x-1']])

    def test_the_other_methods_run_nothing(self):
        for method in ('systemd-run', 'job-breakaway', 'popen', ''):
            with self.subTest(method=method):
                jobs.release_job(method, '')
        self.assertEqual(self.tools.calls, [])

    def test_a_failing_tool_never_raises(self):
        with unittest.mock.patch.object(common, 'run_quiet', side_effect=RuntimeError('boom')):
            jobs.release_job('launchd', 'autopilot-x-1')
            jobs.release_job('launchctl-submit', 'autopilot-x-1')


class StartWithoutEnvFile(LaunchBase):
    """A manager can start a job again after its env file is gone."""

    def test_a_missing_file_releases_the_job_and_exits_with_zero(self):
        with self.assertRaises(SystemExit) as raised:
            jobs.load_launch_env(self.env_path, 'launchctl-submit', 'autopilot-x-1')
        self.assertEqual(raised.exception.code, 0)
        self.assertEqual(self.tools.calls, [['launchctl', 'remove', 'autopilot-x-1']])

    def test_a_present_file_returns_the_environment_and_deletes_the_file(self):
        self.env_path.write_text(json.dumps(CLEAN_ENV))
        self.assertEqual(jobs.load_launch_env(self.env_path, 'launchd', 'autopilot-x-1'),
                         CLEAN_ENV)
        self.assertFalse(self.env_path.exists())
        self.assertEqual(self.tools.calls, [])


class FakeJob:
    """A job handle for `launch_supervisor`: `registers_after` polls it writes `running`."""

    def __init__(self, sdir, method='popen', manager=False, registers_after=None, exit_code=None,
                 attempts=None):
        self.sdir = Path(sdir)
        self.method = method
        self.label = ''
        # a manager job has no process: the launch asks the manager about once a second
        self.proc = None if manager else object()
        self.attempts = attempts or []
        self.registers_after = registers_after
        self.exit_code = exit_code
        self.polls = 0
        self.stopped = 0

    @property
    def pid(self):
        return 4242

    def poll(self):
        self.polls += 1
        if self.registers_after is not None and self.polls >= self.registers_after:
            common.write_json(self.sdir / 'state.json', {'status': 'running', 'pid': 4242})
        return self.exit_code

    def stop(self):
        self.stopped += 1


class LaunchSupervisor(unittest.TestCase):
    """`launch_supervisor` starts the supervisor through a job handle and waits for it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.sdir = Path(self.tmp.name) / 'sessions' / 's1'
        self.sdir.mkdir(parents=True)
        common.write_json(self.sdir / 'session.json', {'kind': 'plan', 'flow': None})
        common.write_json(self.sdir / 'state.json', {'status': 'starting', 'seq': 0, 'events': []})
        self.starts = []

    def launch(self, *jobs_made, flow=None, wait_s=None, plain_s=None):
        """Run `launch_supervisor` with `launch_job` giving `jobs_made` in turn."""
        queue = list(jobs_made)

        def launch_job(argv, cwd, log, sdir, env, force=None):
            self.starts.append({'argv': argv, 'cwd': cwd, 'log': log, 'env': env, 'force': force})
            return queue.pop(0)

        patches = [unittest.mock.patch.object(jobs, 'launch_job', launch_job),
                   unittest.mock.patch.object(sessions, 'die', side_effect=SystemExit),
                   unittest.mock.patch.object(sessions, 'REGISTER_WAIT_S',
                                              60 if wait_s is None else wait_s),
                   unittest.mock.patch.object(sessions, 'PLAIN_WAIT_S',
                                              5 if plain_s is None else plain_s)]
        with contextlib.ExitStack() as stack:
            mocks = [stack.enter_context(p) for p in patches]
            self.die = mocks[1]
            return sessions.launch_supervisor(self.sdir, self.tmp.name, flow)

    def error(self):
        return self.die.call_args[0][0]

    def decisions(self):
        path = self.sdir / 'decisions.jsonl'
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def test_the_job_starts_the_supervisor_with_the_clean_environment(self):
        job = FakeJob(self.sdir, registers_after=3)
        with unittest.mock.patch.dict(os.environ, {**SESSION_VARS, 'PATH': '/usr/bin'}):
            self.assertIs(self.launch(job), job)
        start = self.starts[0]
        self.assertEqual(start['argv'], [sys.executable, str(common.SCRIPT), '_supervise',
                                         str(self.sdir)])
        self.assertEqual((start['cwd'], start['log'], start['force']),
                         (self.tmp.name, self.sdir / 'supervisor.log', None))
        self.assertEqual(hostenv.host_vars_in(start['env']), [])
        self.assertEqual(start['env']['PATH'], '/usr/bin')

    def test_the_supervisor_gets_the_state_root_of_the_launcher(self):
        # the launcher can use the fallback root below .git: the supervisor must use the same
        root = Path(self.tmp.name) / 'fallback-root'
        env = {k: v for k, v in os.environ.items() if k != 'AUTOPILOT_STATE_DIR'}
        captured = {}
        with unittest.mock.patch.dict(os.environ, env, clear=True), \
                unittest.mock.patch.object(common, 'state_root', return_value=root), \
                unittest.mock.patch.object(jobs, 'launch_job',
                                           side_effect=lambda *a, **k: captured.update(env=a[4])):
            sessions.start_job(self.sdir, self.tmp.name)
        self.assertEqual(captured['env']['AUTOPILOT_STATE_DIR'], str(root))

    def test_it_waits_until_starting_ends(self):
        job = FakeJob(self.sdir, registers_after=4)
        self.launch(job)
        self.assertEqual(job.polls, 5)  # four waiting steps, then the check after the loop
        self.assertEqual(common.read_json(self.sdir / 'state.json')['status'], 'running')
        self.assertEqual(job.stopped, 0)

    def test_a_supervisor_that_exits_early_fails_the_launch(self):
        job = FakeJob(self.sdir, exit_code=1)  # the plain method: no second try
        with self.assertRaises(SystemExit):
            self.launch(job)
        self.assertIn('the supervisor exited before it started the runner', self.error())
        state = common.read_json(self.sdir / 'state.json')
        self.assertEqual((state['status'], state['last_error']), ('failed', self.error()))
        self.assertEqual(len(self.starts), 1)

    def test_a_job_that_never_registers_is_stopped_at_the_timeout_also_with_no_flow(self):
        job = FakeJob(self.sdir, method='launchd', manager=True)
        with self.assertRaises(SystemExit):
            self.launch(job, wait_s=0)
        self.assertEqual(job.stopped, 1)
        self.assertIn('did not start in 0s and was stopped', self.error())
        self.assertEqual(common.read_json(self.sdir / 'state.json')['status'], 'failed')

    def test_every_manager_method_waits_the_long_time(self):
        for method in jobs.MANAGER_METHODS:
            with self.subTest(method=method):
                common.write_json(self.sdir / 'state.json', {'status': 'starting'})
                job = FakeJob(self.sdir, method=method, manager=True)
                with self.assertRaises(SystemExit):
                    self.launch(job, wait_s=0, plain_s=999)  # a long plain wait would hang
                self.assertEqual(job.stopped, 1)

    def test_a_plain_job_with_a_pid_that_is_still_starting_is_not_stopped_with_no_flow(self):
        for method in ('popen', 'job-breakaway'):
            with self.subTest(method=method):
                common.write_json(self.sdir / 'state.json', {'status': 'starting'})
                job = FakeJob(self.sdir, method=method)
                self.assertIs(self.launch(job, plain_s=0), job)
                self.assertEqual(job.stopped, 0)

    def test_a_plain_job_is_stopped_at_the_timeout_in_a_flow(self):
        job = FakeJob(self.sdir)
        with unittest.mock.patch.object(sessions, 'load_flow', return_value={'flow': 'f'}), \
                unittest.mock.patch.object(sessions, 'launch_lock', contextlib.nullcontext), \
                unittest.mock.patch.object(sessions, 'launch_problem', return_value=None):
            with self.assertRaises(SystemExit):
                self.launch(job, flow='f', wait_s=0)
        self.assertEqual(job.stopped, 1)
        self.assertIn('did not start in 0s and was stopped', self.error())

    def test_a_dead_manager_job_is_stopped_then_the_launch_tries_popen_once(self):
        first = FakeJob(self.sdir, method='systemd-run', manager=True, exit_code=0)
        second = FakeJob(self.sdir, method='popen', registers_after=2)
        self.assertIs(self.launch(first, second), second)
        self.assertEqual(first.stopped, 1)  # no job and no env file stay
        self.assertEqual([s['force'] for s in self.starts], [None, 'popen'])
        note = self.decisions()[0]
        self.assertEqual((note['kind'], note['by']), ('note', 'autopilot'))
        self.assertIn('systemd-run job ended before it registered', note['text'])
        self.assertEqual(second.stopped, 0)

    def test_the_retry_happens_under_the_same_flow_lock(self):
        entered = []

        @contextlib.contextmanager
        def lock(flow):
            entered.append(flow)
            yield

        first = FakeJob(self.sdir, method='launchd', manager=True, exit_code=0)
        second = FakeJob(self.sdir, registers_after=1)
        with unittest.mock.patch.object(sessions, 'launch_lock', lock):
            self.launch(first, second, flow='f')
        self.assertEqual(entered, ['f'])
        self.assertEqual(len(self.starts), 2)

    def test_a_second_failure_is_the_real_failure(self):
        first = FakeJob(self.sdir, method='launchd', manager=True, exit_code=0)
        second = FakeJob(self.sdir, method='popen', exit_code=3)
        with self.assertRaises(SystemExit):
            self.launch(first, second)
        self.assertEqual(len(self.starts), 2)  # never a third try
        self.assertIn('the supervisor exited before it started the runner', self.error())

    def test_a_dead_plain_job_has_no_retry(self):
        job = FakeJob(self.sdir, method='popen', exit_code=1)
        with self.assertRaises(SystemExit):
            self.launch(job)
        self.assertEqual(len(self.starts), 1)

    def test_a_job_that_registered_and_then_died_is_not_retried(self):
        common.write_json(self.sdir / 'state.json', {'status': 'running', 'pid': 1})
        job = FakeJob(self.sdir, method='launchd', manager=True, exit_code=0)
        self.assertIs(self.launch(job), job)
        self.assertEqual((len(self.starts), job.stopped), (1, 0))

    def test_failed_manager_methods_leave_one_note(self):
        job = FakeJob(self.sdir, registers_after=1,
                      attempts=[('launchd', 'bootstrap failed'), ('launchctl-submit', 'no')])
        self.launch(job)
        note = self.decisions()[0]
        self.assertIn('popen method', note['text'])
        self.assertIn('launchd: bootstrap failed', note['reason'])
        self.assertIn('launchctl-submit: no', note['reason'])

    def test_no_note_when_the_first_method_worked(self):
        self.launch(FakeJob(self.sdir, registers_after=1))
        self.assertEqual(self.decisions(), [])


class StartResult(unittest.TestCase):
    """`launch_session` reports the method and the pid of the job."""

    def test_the_result_names_the_launch_method_and_the_pid(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / 'repo'
            repo.mkdir()
            subprocess.run(['git', 'init', '-q'], cwd=repo, check=True)
            job = FakeJob(Path(tmp), method='systemd-run', manager=True)
            usable = {'execution': {'usable': True}, 'code_review': {'tool': None, 'usable': True},
                      'codex_executor': {}}
            cwd = os.getcwd()
            self.addCleanup(os.chdir, cwd)
            os.chdir(repo)
            with unittest.mock.patch.dict(os.environ, {'AUTOPILOT_STATE_DIR': str(Path(tmp) / 's'),
                                                       'AUTOPILOT_CONFIG': '/none'}), \
                    unittest.mock.patch.object(sessions, 'require_tools', return_value='ralphex'), \
                    unittest.mock.patch.object(sessions, 'review_capability', return_value=usable), \
                    unittest.mock.patch.object(sessions, 'runner_has_plan_review',
                                               return_value=True), \
                    unittest.mock.patch.object(sessions, 'launch_supervisor', return_value=job):
                result = sessions.start_session('plan', 'x', [], 1, None, prompt='x',
                                                report=False)
            os.chdir(cwd)  # Windows cannot remove the current folder of a process
        self.assertEqual((result['launch_method'], result['supervisor_pid']),
                         ('systemd-run', 4242))


class FakeSupervisor:
    """The part of `Supervisor` that `cmd_supervise` touches."""
    made = []

    def __init__(self, sdir):
        self.sdir = Path(sdir)
        self.meta = common.read_json(self.sdir / 'session.json', {}) or {}
        self.state = {}
        self.switching = self.stop_requested = False
        self.calls = []
        self.fail = None
        self.events = []
        self.removed_after = None  # the calls before the runner folder was removed
        self.left_after = None  # the calls before the supervisor left the worktree folder
        FakeSupervisor.made.append(self)

    def register(self):
        return True

    def run(self):
        self.calls.append('run')
        if self.fail:
            raise self.fail

    def linger(self):
        self.calls.append('linger')

    def leave_worktree(self):
        self.left_after = list(self.calls)

    def event(self, kind, **data):
        self.events.append((kind, data))

    def remove_runner_folder(self):
        self.removed_after = list(self.calls)


class FakeGuard:
    """A `SleepGuard` that holds nothing and records its calls in `FakeGuard.calls`."""
    calls = []
    held = {'tool': 'fake', 'active': True, 'reason': None}

    def acquire(self):
        FakeGuard.calls.append('acquire')
        return self.describe()

    def release(self):
        FakeGuard.calls.append('release')

    def describe(self):
        return dict(FakeGuard.held)

    def problem(self):
        held = FakeGuard.held
        return None if held['active'] else dict(held)


class Supervise(unittest.TestCase):
    """`_supervise` with and without `--env-file`, and the record of how it started."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.sdir = Path(self.tmp.name) / 'sessions' / 's1'
        self.sdir.mkdir(parents=True)
        self.repo = Path(self.tmp.name) / 'repo'
        self.repo.mkdir()
        common.write_json(self.sdir / 'session.json', {'kind': 'run', 'repo': str(self.repo)})
        self.env_file = self.sdir / jobs.ENV_FILE
        FakeSupervisor.made = []
        FakeGuard.calls = []
        FakeGuard.held = {'tool': 'fake', 'active': True, 'reason': None}
        self.tools = FakeTools()
        self.chdir = unittest.mock.Mock()
        for patch in (unittest.mock.patch.object(supervisor, 'Supervisor', FakeSupervisor),
                      unittest.mock.patch.object(sleepguard, 'SleepGuard', FakeGuard),
                      unittest.mock.patch.object(common, 'run_quiet', self.tools),
                      unittest.mock.patch.object(jobs, 'user_domain', return_value='gui/501'),
                      unittest.mock.patch.object(os, 'chdir', self.chdir),
                      unittest.mock.patch.object(common, 'WINDOWS', False)):
            patch.start()
            self.addCleanup(patch.stop)

    def args(self, **kwargs):
        values = {'sdir': str(self.sdir), 'env_file': None, 'launch_method': 'popen',
                  'launch_label': ''}
        return argparse.Namespace(**{**values, **kwargs})

    def test_a_start_with_an_env_file_loads_deletes_and_re_executes_with_the_clean_environment(self):
        self.env_file.write_text(json.dumps(CLEAN_ENV))
        with unittest.mock.patch.object(os, 'execve') as execve:
            supervisor.cmd_supervise(self.args(env_file=str(self.env_file),
                                               launch_method='launchd', launch_label='autopilot-x-1'))
        self.assertFalse(self.env_file.exists())
        execve.assert_called_once_with(
            sys.executable,
            [sys.executable, str(common.SCRIPT), '_supervise', str(self.sdir),
             '--launch-method', 'launchd', '--launch-label', 'autopilot-x-1'], CLEAN_ENV)
        self.assertEqual(FakeSupervisor.made, [])  # the exec replaces this process
        self.assertEqual(self.tools.calls, [])  # the job lives on in the manager

    def test_the_re_executed_command_has_no_env_file(self):
        self.env_file.write_text(json.dumps(CLEAN_ENV))
        with unittest.mock.patch.object(os, 'execve') as execve:
            supervisor.cmd_supervise(self.args(env_file=str(self.env_file)))
        self.assertNotIn('--env-file', execve.call_args[0][1])

    def test_a_start_with_an_env_file_that_is_gone_releases_the_job_and_exits_with_zero(self):
        with unittest.mock.patch.object(os, 'execve') as execve:
            with self.assertRaises(SystemExit) as raised:
                supervisor.cmd_supervise(self.args(env_file=str(self.env_file),
                                                   launch_method='launchctl-submit',
                                                   launch_label='autopilot-x-1'))
        self.assertEqual(raised.exception.code, 0)
        execve.assert_not_called()
        self.assertEqual(FakeSupervisor.made, [])
        self.assertEqual(self.tools.calls, [['launchctl', 'remove', 'autopilot-x-1']])  # once

    def test_a_failed_exec_removes_the_job_and_raises(self):
        self.env_file.write_text(json.dumps(CLEAN_ENV))
        with unittest.mock.patch.object(os, 'execve', side_effect=OSError('no exec')):
            with self.assertRaises(OSError):
                supervisor.cmd_supervise(self.args(env_file=str(self.env_file),
                                                   launch_method='launchd', launch_label='l1'))
        self.assertEqual(self.tools.calls, [['launchctl', 'bootout', 'gui/501/l1']])

    def test_windows_applies_the_file_in_place_and_runs(self):
        self.env_file.write_text(json.dumps({'ONLY': 'this'}))
        with unittest.mock.patch.object(common, 'WINDOWS', True), \
                unittest.mock.patch.object(os, 'execve') as execve, \
                unittest.mock.patch.dict(os.environ, {'GONE': '1'}):
            supervisor.cmd_supervise(self.args(env_file=str(self.env_file)))
            self.assertEqual(dict(os.environ), {'ONLY': 'this'})
        execve.assert_not_called()  # Windows has no exec that keeps the pid
        self.assertEqual(FakeSupervisor.made[0].calls, ['run', 'linger'])

    def test_a_start_without_an_env_file_runs_in_the_repository(self):
        supervisor.cmd_supervise(self.args())
        self.chdir.assert_called_once_with(str(self.repo))
        self.assertEqual(FakeSupervisor.made[0].calls, ['run', 'linger'])

    def test_a_missing_repository_folder_does_not_stop_the_start(self):
        self.chdir.side_effect = OSError('gone')
        supervisor.cmd_supervise(self.args())
        self.assertEqual(FakeSupervisor.made[0].calls, ['run', 'linger'])

    def test_the_launch_record_holds_the_method_the_label_and_the_names_only(self):
        env = {**SESSION_VARS, 'CLAUDE_CODE_OAUTH_TOKEN': 'secret-oauth-token', 'PATH': '/usr/bin',
               'AUTOPILOT_STATE_DIR': self.tmp.name}  # without it, the live state folder
        with unittest.mock.patch.dict(os.environ, env, clear=True):
            supervisor.cmd_supervise(self.args(launch_method='launchd', launch_label='l1'))
        text = (self.sdir / 'session.json').read_text()
        launch = json.loads(text)['launch']
        self.assertEqual(launch['method'], 'launchd')
        self.assertEqual(launch['label'], 'l1')
        self.assertEqual(launch['kept_account_vars'], ['CLAUDE_CODE_OAUTH_TOKEN'])
        self.assertEqual(launch['host_vars'], sorted(SESSION_VARS))  # this process kept them
        self.assertNotIn('secret-oauth-token', text)
        self.assertNotIn('secret-spawn-token', text)

    def test_a_clean_process_records_an_empty_host_vars_list(self):
        env = {'PATH': '/usr/bin', 'AUTOPILOT_STATE_DIR': self.tmp.name}
        with unittest.mock.patch.dict(os.environ, env, clear=True):
            supervisor.cmd_supervise(self.args())
        launch = common.read_json(self.sdir / 'session.json')['launch']
        launch.pop('sleep_guard')  # the guard has its own tests below
        self.assertEqual(launch, {'method': 'popen', 'label': '', 'host_vars': [],
                                  'kept_account_vars': []})

    def test_the_record_is_written_before_the_run_and_survives_later_writes_of_the_meta(self):
        seen = {}
        original = FakeSupervisor.run

        def run(sup):
            seen['launch'] = common.read_json(sup.sdir / 'session.json').get('launch')
            sup.meta['executor'] = 'codex'  # the executor fallback writes the whole meta again
            common.write_json(sup.sdir / 'session.json', sup.meta)
            return original(sup)

        with unittest.mock.patch.object(FakeSupervisor, 'run', run):
            supervisor.cmd_supervise(self.args())
        self.assertEqual(seen['launch']['method'], 'popen')
        final = common.read_json(self.sdir / 'session.json')
        self.assertEqual((final['executor'], final['launch']['method']), ('codex', 'popen'))

    def test_the_default_method_is_popen_for_a_start_without_launch_options(self):
        supervisor.cmd_supervise(argparse.Namespace(sdir=str(self.sdir)))
        self.assertEqual(common.read_json(self.sdir / 'session.json')['launch']['method'], 'popen')

    def test_the_job_is_released_as_the_last_step(self):
        order = []
        with unittest.mock.patch.object(FakeSupervisor, 'run', lambda sup: order.append('run')), \
                unittest.mock.patch.object(FakeSupervisor, 'linger',
                                           lambda sup: order.append('linger')), \
                unittest.mock.patch.object(jobs, 'release_job',
                                           side_effect=lambda m, l: order.append(('release', m, l))):
            supervisor.cmd_supervise(self.args(launch_method='launchd', launch_label='l1'))
        self.assertEqual(order, ['run', 'linger', ('release', 'launchd', 'l1')])

    def test_a_second_supervisor_releases_its_job_and_leaves_the_session_alone(self):
        before = (self.sdir / 'session.json').read_bytes()
        with unittest.mock.patch.object(FakeSupervisor, 'register', return_value=False), \
                unittest.mock.patch.object(jobs, 'release_job') as release:
            supervisor.cmd_supervise(self.args(launch_method='launchd', launch_label='l2'))
        [sup] = FakeSupervisor.made
        self.assertEqual((sup.calls, sup.events, FakeGuard.calls), ([], [], []))
        self.assertEqual((self.sdir / 'session.json').read_bytes(), before)
        release.assert_called_once_with('launchd', 'l2')

    def test_the_job_is_released_also_after_a_crash(self):
        def run(sup):
            raise RuntimeError('boom')

        with unittest.mock.patch.object(FakeSupervisor, 'run', run), \
                unittest.mock.patch.object(jobs, 'release_job') as release:
            with self.assertRaises(RuntimeError):
                supervisor.cmd_supervise(self.args(launch_method='launchd', launch_label='l1'))
        release.assert_called_once_with('launchd', 'l1')
        kind, data = FakeSupervisor.made[0].events[0]
        self.assertEqual((kind, data['category']), ('failed', 'internal'))
        self.assertIsNotNone(FakeSupervisor.made[0].removed_after)  # no temp folder stays

    def test_the_job_is_released_when_the_supervisor_cannot_be_made(self):
        with unittest.mock.patch.object(supervisor, 'Supervisor', side_effect=KeyError('repo')), \
                unittest.mock.patch.object(jobs, 'release_job') as release:
            with self.assertRaises(KeyError):
                supervisor.cmd_supervise(self.args(launch_method='launchd', launch_label='l1'))
        release.assert_called_once_with('launchd', 'l1')

    def test_a_plain_method_runs_no_manager_command(self):
        supervisor.cmd_supervise(self.args())
        self.assertEqual(self.tools.calls, [])

    def test_the_guard_is_held_for_the_run_and_released_before_linger(self):
        order = []
        with unittest.mock.patch.object(FakeSupervisor, 'run', lambda sup: order.append('run')), \
                unittest.mock.patch.object(FakeSupervisor, 'linger',
                                           lambda sup: order.append('linger')), \
                unittest.mock.patch.object(FakeGuard, 'acquire',
                                           lambda guard: order.append('acquire')), \
                unittest.mock.patch.object(FakeGuard, 'release',
                                           lambda guard: order.append('release')):
            supervisor.cmd_supervise(self.args())
        self.assertEqual(order, ['acquire', 'run', 'release', 'linger'])

    def test_a_supervisor_that_stops_for_an_account_switch_does_not_linger(self):
        for stopped, calls in ((False, ['run']), (True, ['run', 'linger'])):  # a user stop wins
            with self.subTest(stopped=stopped):
                def run(sup, stopped=stopped):
                    sup.calls.append('run')
                    sup.switching, sup.stop_requested = True, stopped

                with unittest.mock.patch.object(FakeSupervisor, 'run', run):
                    supervisor.cmd_supervise(self.args())
                self.assertEqual(FakeSupervisor.made[-1].calls, calls)
                self.assertEqual(FakeGuard.calls[-1], 'release')

    def test_the_supervisor_leaves_the_worktree_after_the_run_and_before_linger(self):
        supervisor.cmd_supervise(self.args())
        self.assertEqual(FakeSupervisor.made[-1].left_after, ['run'])

    def test_the_guard_is_released_when_the_run_raises(self):
        def run(sup):
            raise RuntimeError('boom')

        with unittest.mock.patch.object(FakeSupervisor, 'run', run):
            with self.assertRaises(RuntimeError):
                supervisor.cmd_supervise(self.args())
        self.assertEqual(FakeGuard.calls, ['acquire', 'release'])

    def test_a_held_guard_is_recorded_without_an_event(self):
        supervisor.cmd_supervise(self.args())
        self.assertEqual(common.read_json(self.sdir / 'session.json')['launch']['sleep_guard'],
                         {'tool': 'fake', 'active': True, 'reason': None})
        self.assertEqual(FakeSupervisor.made[0].events, [])

    def test_a_guard_that_cannot_hold_gives_one_note_and_a_reason_for_doctor(self):
        FakeGuard.held = {'tool': 'caffeinate', 'active': False, 'reason': 'caffeinate is not installed'}
        supervisor.cmd_supervise(self.args())
        self.assertEqual(FakeSupervisor.made[0].events,
                         [('sleep-guard', {'tool': 'caffeinate', 'active': False,
                                           'reason': 'caffeinate is not installed'})])
        launch = common.read_json(self.sdir / 'session.json')['launch']
        self.assertEqual(launch['sleep_guard']['reason'], 'caffeinate is not installed')
        self.assertEqual(FakeSupervisor.made[0].calls, ['run', 'linger'])  # the run goes on

    def test_the_note_of_a_missing_guard_does_not_wake_the_chat(self):
        self.assertIn('sleep-guard', watch.WAIT_QUIET)

    def test_a_meta_without_a_launch_record_gets_no_guard_record(self):
        sup = FakeSupervisor(self.sdir)
        sup.meta = {'kind': 'run'}
        guard = supervisor.hold_sleep_guard(sup)
        self.assertIsInstance(guard, FakeGuard)
        self.assertNotIn('launch', common.read_json(self.sdir / 'session.json'))


class SupervisorCommandLine(unittest.TestCase):
    def test_the_parser_takes_the_launch_options(self):
        args = cli.build_parser().parse_args(
            ['_supervise', '/s', '--env-file', '/s/supervisor.env', '--launch-method', 'launchd',
             '--launch-label', 'autopilot-x'])
        self.assertEqual((args.sdir, args.env_file, args.launch_method, args.launch_label),
                         ('/s', '/s/supervisor.env', 'launchd', 'autopilot-x'))

    def test_the_old_form_still_parses_with_the_plain_method(self):
        args = cli.build_parser().parse_args(['_supervise', '/s'])
        self.assertEqual((args.env_file, args.launch_method, args.launch_label),
                         (None, 'popen', ''))


class ResumeAndStop(unittest.TestCase):
    def test_resume_extra_drops_the_old_launch_record(self):
        meta = {'kind': 'run', 'target': 'p.md', 'step': '2', 'design': 'd.md',
                'launch': {'method': 'launchd', 'label': 'l1', 'host_vars': [],
                           'kept_account_vars': []}}
        self.assertEqual(control.resume_extra(meta), {'step': '2', 'design': 'd.md'})

    def test_a_stop_removes_the_manager_job_of_a_killed_supervisor(self):
        with tempfile.TemporaryDirectory() as tmp:
            sdir = Path(tmp)
            common.write_json(sdir / 'session.json', {
                'launch': {'method': 'launchctl-submit', 'label': 'autopilot-x-1'}})
            common.write_json(sdir / 'state.json', {'status': 'running'})
            with unittest.mock.patch.object(jobs, 'release_job') as release:
                self.assertEqual(control.stop_session(sdir)['status'], 'stopped')
        release.assert_called_once_with('launchctl-submit', 'autopilot-x-1')

    def test_a_stop_ignores_a_launch_record_that_is_not_an_object(self):
        with tempfile.TemporaryDirectory() as tmp:
            sdir = Path(tmp)
            common.write_json(sdir / 'session.json', {'launch': 'bad'})
            common.write_json(sdir / 'state.json', {'status': 'running'})
            with unittest.mock.patch.object(jobs, 'release_job') as release:
                self.assertEqual(control.stop_session(sdir)['status'], 'stopped')
        release.assert_called_once_with(None, None)

    def stop_with(self, **state):
        """The kill_tree mock of one stop of a session with this state."""
        with tempfile.TemporaryDirectory() as tmp:
            sdir = Path(tmp)
            common.write_json(sdir / 'session.json', {})
            common.write_json(sdir / 'state.json', dict(state, status='running'))
            with unittest.mock.patch.object(common, 'kill_tree') as kill:
                self.assertEqual(control.stop_session(sdir)['status'], 'stopped')
        return kill

    def test_a_stop_never_signals_a_pid_that_another_process_has_now(self):
        old = 'the start of an earlier process'
        kill = self.stop_with(pid=os.getpid(), pid_token=old, child_pid=os.getpid(),
                              child_token=old)
        kill.assert_not_called()

    def test_a_stop_ends_the_runner_that_has_the_recorded_token(self):
        kill = self.stop_with(child_pid=os.getpid(), child_token=common.own_token())
        kill.assert_called_once_with(os.getpid())

    def test_a_stop_of_a_session_without_a_launch_record_runs_no_manager_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            sdir = Path(tmp)
            common.write_json(sdir / 'session.json', {})
            common.write_json(sdir / 'state.json', {'status': 'done'})
            tools = FakeTools()
            with unittest.mock.patch.object(common, 'run_quiet', tools):
                control.stop_session(sdir)
        self.assertEqual(tools.calls, [])


def kill_sites():
    """{module: [function]} of every function in the driver that can end a process."""
    names = {'kill_tree', 'kill_child', 'killpg', 'kill', 'terminate'}
    root = DRIVER.parent / 'autopilot_driver'
    found = {}
    for path in sorted(root.rglob('*.py')):
        tree = ast.parse(path.read_text(encoding='utf-8'))
        stack = []

        class Visitor(ast.NodeVisitor):
            def scope(self, node):
                stack.append(node.name)
                self.generic_visit(node)
                stack.pop()

            visit_ClassDef = visit_FunctionDef = visit_AsyncFunctionDef = scope

            def visit_Call(self, node):
                func = node.func
                name = func.attr if isinstance(func, ast.Attribute) else getattr(func, 'id', None)
                if name in names and stack:
                    found.setdefault(path.relative_to(root).as_posix(), set()).add('.'.join(stack))
                self.generic_visit(node)

        Visitor().visit(tree)
    return {k: sorted(v) for k, v in found.items()}


class RunnerSurvives(unittest.TestCase):
    """The runner stops only for a stop request, the stop-after-task point, an account switch, a
    restart path and a loss that it cannot survive (its worktree, or a state folder that cannot be
    written).

    A chat that ends, a limit episode, a change of owner and a wake must never stop it while the
    supervisor lives. A crash of the supervisor is not covered: it closes the runner pipes and
    the runner can die of SIGPIPE; Stories 4 and 8 recover from that.
    """

    # the audit of the call sites that can end a process (Story 1, Task 3). A new site must
    # be added here with a reason, so the next reader checks it against the rule above.
    SITES = {
        'acctswitch.py': ['stop_supervisor'],  # the account switch: a supervisor that stays, after the token check
        'common.py': ['kill_tree',            # the helper itself (os.killpg)
                      'pid_alive'],           # signal 0 only: it asks, it never stops
        'control.py': ['stop_here',            # the stop request of the user or the flow
                       'stop_orphan_runner'],  # `resume`: the runner of a lost session, after the identity check
        'jobs.py': ['Job.stop'],              # a launch that failed: the supervisor itself
        'probe.py': ['end_process'],          # `probe --stop`: the dummy beats, never a runner
        'proberesume.py': ['stop_run'],       # `probe codex-resume`: its own timed-out codex run
        'procinfo.py': ['run_child'],         # a short Git or PR command that timed out, never a runner
        'quota.py': ['stop_tree'],            # the cheap call of `quota-probe` that timed out, never a runner
        'sleepguard.py': ['end_helper'],      # the sleep helper of the supervisor, never the runner
        'supervisor/core.py': [
            'SupervisorCore.break_external_review',  # restart path: skip the external review
            'SupervisorCore.kill_child',             # the stop itself (os.killpg)
            'SupervisorCore.safe_point'],            # the stop-after-task point
        # the time limit of a decision model, and its stop, switch or loss; never a ralphex runner
        'supervisor/decision.py': ['DecisionMixin.run_decide'],
        'supervisor/prompts.py': ['PromptMixin.process_inbox',  # the stop message
                                  'PromptMixin.take_switch'],   # the account switch message
        'supervisor/survive.py': [
            'SurviveMixin.give_up_state',     # the state folder cannot be written again
            'SurviveMixin.give_up_worktree'],  # the worktree of the run is gone
        'toolcheck.py': ['stop_tree'],        # a check or test run that timed out, never a runner
        'watchdogjob.py': ['end_watchdog'],   # the watchdog itself, never a supervisor or a runner
    }

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.sdir = Path(self.tmp.name)
        self.sdir.joinpath('inbox').mkdir()
        self.write_meta(owner='chat-1')
        self.sup = supervisor.Supervisor(self.sdir)
        self.addCleanup(self.sup.log.close)
        self.sup.proc = types.SimpleNamespace(pid=999999, returncode=None, poll=lambda: None)
        self.sup.state.update({'status': 'running', 'waiting': {'id': 'p1', 'kind': 'question'}})
        self.sup.save()
        self.stopped = []
        real_kill = os.kill

        def kill(pid, sig):
            if sig == 0:
                return real_kill(pid, sig)
            self.stopped.append(('kill', pid, sig))

        for patch in (
                unittest.mock.patch.object(os, 'kill', kill),
                unittest.mock.patch.object(os, 'killpg',
                                           lambda *a: self.stopped.append(('killpg',) + a),
                                           create=True),  # Windows has no os.killpg
                unittest.mock.patch.object(common, 'kill_tree',
                                           lambda *a, **k: self.stopped.append(('kill_tree',) + a)),
                unittest.mock.patch.object(supervisor.Supervisor, 'kill_child',
                                           lambda sup: self.stopped.append(('kill_child',))),
                # the fence turns the wake off; here it runs, with no real notice or command
                unittest.mock.patch.dict(os.environ, {'AUTOPILOT_WAKE': 'type'}),
                unittest.mock.patch.object(wake, 'notify'),
                unittest.mock.patch.object(supervisor.attention, 'WAKE_AFTER_S', 0),
                unittest.mock.patch.object(common, 'run_quiet', return_value=(0, ''))):
            patch.start()
            self.addCleanup(patch.stop)

    def write_meta(self, **kwargs):
        common.write_json(self.sdir / 'session.json', {
            'repo': self.tmp.name, 'argv': ['ralphex', 'p.md'], 'kind': 'run', 'target': 'p.md',
            'executor': 'claude', 'flow': None,
            'tab': {'kind': 'tmux', 'handle': '%1', 'bin': '/usr/bin/tmux', 'socket': None},
            **kwargs})

    def wake(self):
        self.sup.wake_checked = 0
        self.sup.woke_at = 0
        self.sup.check_wake()

    def assert_runner_alive(self):
        self.assertEqual(self.stopped, [])
        self.assertIsNone(self.sup.proc.poll())

    def test_the_chat_that_started_the_run_ends(self):
        # nobody holds a watcher lease any more: the owner chat is gone
        common.write_json(self.sdir / 'watcher.json', {'pid': None, 'ended': 1})
        self.assertEqual(self.sup.needs_chat(), 'a question is waiting')
        self.wake()
        self.wake()
        self.assert_runner_alive()

    def test_a_limit_episode(self):
        self.sup.scan_limit('[26-01-01 10:00:02] rate limit detected: "You\'ve hit your limit" '
                            'in claude output, waiting 2s before retry...')
        self.assertIsNotNone(self.sup.state.get('limit'))
        self.sup.state['exit_code'] = 1
        with unittest.mock.patch.object(self.sup, 'sleep_interruptible', return_value=True):
            self.assertTrue(self.sup.wait_out_limit('limit hit'))
        self.assertEqual(self.sup.state['status'], 'restarting')
        self.assert_runner_alive()

    def test_a_change_of_owner(self):
        self.write_meta(owner='chat-2', tab={'kind': 'tmux', 'handle': '%9', 'bin': '/usr/bin/tmux',
                                             'socket': None})
        self.assertFalse(self.sup.superseded_in_flow())
        self.wake()
        self.assert_runner_alive()

    def test_a_wake(self):
        self.wake()
        self.assertEqual(self.sup.state['events'][-1]['kind'], 'wake')
        self.assert_runner_alive()

    def test_a_wake_by_notification(self):
        self.write_meta(tab=None)
        self.wake()
        wake.notify.assert_called_once()
        self.assert_runner_alive()

    def test_the_end_of_the_run_and_the_linger_of_the_supervisor(self):
        self.sup.state['status'] = 'done'
        with unittest.mock.patch.object(supervisor.attention, 'LINGER_S', 0):
            self.sup.linger()
        self.assert_runner_alive()

    def test_a_stop_request_does_stop_the_runner(self):
        # the control: the stub records a real stop, so the tests above prove something
        (self.sdir / 'inbox' / '1.json').write_text(json.dumps({'stop': True}))
        self.sup.process_inbox()
        self.assertEqual(self.stopped, [('kill_child',)])

    def test_the_stop_after_task_point_does_stop_the_runner(self):
        self.sup.state['stop_after'] = True
        self.sup.safe_point('task 1')
        self.assertEqual(self.stopped, [('kill_child',)])

    def test_the_audit_of_the_call_sites_that_can_end_a_process(self):
        self.assertEqual(kill_sites(), self.SITES)


def real_which(name):
    return f'/usr/bin/{name}'


class GuardBase(unittest.TestCase):
    """A `SleepGuard` on a patched system, with no real helper process and no real signal."""

    def setUp(self):
        self.popen = unittest.mock.patch.object(subprocess, 'Popen').start()
        self.proc = self.popen.return_value
        self.proc.pid = 7001
        self.proc.poll.return_value = None
        self.killpg = unittest.mock.patch.object(os, 'killpg', create=True).start()
        self.which = unittest.mock.patch.object(shutil, 'which', side_effect=real_which).start()
        self.system = unittest.mock.patch.object(jobs, 'system', return_value='linux').start()
        for patch in (unittest.mock.patch.object(sleepguard, 'GRACE_S', 0),
                      unittest.mock.patch.object(common, 'WINDOWS', False),
                      unittest.mock.patch.dict(os.environ, {})):
            patch.start()
        os.environ.pop(sleepguard.GUARD_ENV, None)
        self.addCleanup(unittest.mock.patch.stopall)

    def acquire(self, system, pid=4242):
        self.system.return_value = system
        guard = sleepguard.SleepGuard(pid)
        guard.acquire()
        self.addCleanup(guard.release)  # closes the file of the helper messages
        return guard


class SleepGuardCommands(GuardBase):
    def test_macos_holds_an_idle_assertion_for_the_supervisor_pid(self):
        guard = self.acquire('darwin')
        self.assertEqual(self.popen.call_args[0][0], ['caffeinate', '-i', '-w', '4242'])
        self.assertEqual(guard.describe(), {'tool': 'caffeinate', 'active': True, 'reason': None})

    def test_linux_takes_the_idle_lock_only_and_follows_the_supervisor_pid(self):
        guard = self.acquire('linux')
        argv = self.popen.call_args[0][0]
        self.assertEqual(argv, ['systemd-inhibit', '--what=idle', '--mode=block', '--who=autopilot',
                                '--why=Autopilot run in progress', 'tail', '--pid=4242', '-f',
                                '/dev/null'])
        self.assertIn('--what=idle', argv)
        self.assertNotIn('idle:sleep', ' '.join(argv))  # a `sleep` lock would block a user suspend
        self.assertEqual(guard.describe()['tool'], 'systemd-inhibit')
        self.assertTrue(guard.active)

    def test_the_helper_gets_its_own_session_and_no_pipe_to_the_supervisor(self):
        for system in ('darwin', 'linux'):
            with self.subTest(system=system):
                self.popen.reset_mock()
                self.acquire(system)
                kwargs = self.popen.call_args[1]
                self.assertTrue(kwargs['start_new_session'])  # a stop of the runner never reaches it
                self.assertEqual((kwargs['stdin'], kwargs['stdout']),
                                 (subprocess.DEVNULL, subprocess.DEVNULL))

    def test_the_default_pid_is_the_pid_of_the_supervisor(self):
        self.system.return_value = 'darwin'
        guard = sleepguard.SleepGuard()
        guard.acquire()
        self.addCleanup(guard.release)
        self.assertEqual(self.popen.call_args[0][0][-1], str(os.getpid()))

    def test_a_second_acquire_starts_no_second_helper(self):
        guard = self.acquire('darwin')
        guard.acquire()
        self.assertEqual(self.popen.call_count, 1)


class SleepGuardWindows(GuardBase):
    def setUp(self):
        super().setUp()
        self.state = unittest.mock.Mock(return_value=0x80000000)
        self.windll = types.SimpleNamespace(
            kernel32=types.SimpleNamespace(SetThreadExecutionState=self.state))
        unittest.mock.patch.object(ctypes, 'windll', self.windll, create=True).start()

    def flags(self):
        return [call[0][0] for call in self.state.call_args_list]

    def test_the_flags_are_set_on_acquire_and_cleared_on_release(self):
        guard = self.acquire('windows')
        self.assertEqual(self.flags(), [0x80000001])  # ES_CONTINUOUS | ES_SYSTEM_REQUIRED
        self.assertEqual(guard.describe(),
                         {'tool': 'SetThreadExecutionState', 'active': True, 'reason': None})
        guard.release()
        self.assertEqual(self.flags(), [0x80000001, 0x80000000])  # ES_CONTINUOUS alone
        self.assertFalse(guard.active)
        self.popen.assert_not_called()  # no helper process on Windows

    def test_the_call_takes_and_returns_a_dword(self):
        self.acquire('windows')
        self.assertEqual(self.state.argtypes, [ctypes.c_uint32])
        self.assertEqual(self.state.restype, ctypes.c_uint32)

    def test_a_zero_return_value_means_failure(self):
        self.state.return_value = 0
        guard = self.acquire('windows')
        self.assertFalse(guard.active)
        self.assertEqual(guard.reason, 'SetThreadExecutionState returned 0')
        guard.release()
        self.assertEqual(self.flags(), [0x80000001])  # nothing was set, so nothing is cleared

    def test_a_call_that_raises_gives_no_guard_and_no_error(self):
        self.state.side_effect = OSError('no kernel32')
        guard = self.acquire('windows')
        self.assertFalse(guard.active)
        self.assertIn('no kernel32', guard.reason)

    def test_release_twice_clears_the_flag_once(self):
        guard = self.acquire('windows')
        guard.release()
        guard.release()
        self.assertEqual(self.flags().count(0x80000000), 1)


class SleepGuardFailures(GuardBase):
    def test_a_missing_tool_gives_no_guard_and_a_reason(self):
        cases = (('darwin', {'caffeinate'}, 'caffeinate is not installed'),
                 ('linux', {'systemd-inhibit'}, 'systemd-inhibit is not installed'),
                 ('linux', {'tail'}, 'tail is not installed'))
        for system, missing, reason in cases:
            with self.subTest(system=system, missing=missing):
                self.popen.reset_mock()
                self.which.side_effect = lambda name, missing=missing: None if name in missing \
                    else real_which(name)
                guard = self.acquire(system)
                self.assertFalse(guard.active)
                self.assertEqual(guard.reason, reason)
                self.popen.assert_not_called()

    def test_a_system_without_a_guard_says_so(self):
        guard = self.acquire('other')
        self.assertEqual(guard.describe(), {'tool': None, 'active': False,
                                            'reason': 'no sleep guard for this system'})
        self.popen.assert_not_called()

    def test_a_start_that_raises_gives_no_guard_and_no_error(self):
        self.popen.side_effect = OSError('no fork')
        guard = self.acquire('darwin')
        self.assertFalse(guard.active)
        self.assertEqual(guard.reason, 'caffeinate did not start: no fork')
        self.assertIsNone(guard.errors)  # the message file is closed again

    def test_a_helper_that_exits_at_once_is_not_an_active_guard(self):
        def popen(argv, **kwargs):  # logind denies the lock
            kwargs['stderr'].write(b'Failed to inhibit: Access denied\n')
            kwargs['stderr'].flush()
            self.proc.poll.return_value = 1
            return self.proc

        self.popen.side_effect = popen
        guard = self.acquire('linux')
        self.assertFalse(guard.active)
        self.assertEqual(guard.reason,
                         'systemd-inhibit exited with code 1: Failed to inhibit: Access denied')
        self.assertEqual(guard.problem(), {'tool': 'systemd-inhibit', 'active': False,
                                           'reason': guard.reason})
        self.killpg.assert_not_called()  # an exited helper needs no signal

    def test_the_grace_time_passes_before_the_helper_is_asked(self):
        order = []
        self.proc.poll.side_effect = lambda: order.append('poll')
        with own_sleep(sleepguard, lambda s: order.append(('sleep', s))), \
                unittest.mock.patch.object(sleepguard, 'GRACE_S', 0.5):
            self.acquire('darwin')
        self.assertEqual(order[:2], [('sleep', 0.5), 'poll'])

    def test_a_choice_that_raises_never_stops_the_run(self):
        with unittest.mock.patch.object(sleepguard, 'choose', side_effect=RuntimeError('odd')):
            guard = self.acquire('darwin')
        self.assertFalse(guard.active)
        self.assertEqual(guard.reason, 'sleep guard failed: odd')

    def test_the_test_hook_starts_nothing_and_makes_no_note(self):
        with unittest.mock.patch.dict(os.environ, {sleepguard.GUARD_ENV: 'off'}):
            guard = self.acquire('darwin')
        self.popen.assert_not_called()
        self.assertFalse(guard.active)
        self.assertIsNone(guard.problem())


class SleepGuardRelease(GuardBase):
    def test_release_ends_the_group_of_the_helper(self):
        guard = self.acquire('linux')
        guard.release()
        self.killpg.assert_called_once_with(7001, signal.SIGTERM)
        self.assertFalse(guard.active)
        self.assertIsNone(guard.proc)
        self.assertIsNone(guard.errors)

    def test_release_twice_signals_once(self):
        guard = self.acquire('darwin')
        guard.release()
        guard.release()
        self.assertEqual(self.killpg.call_count, 1)

    def test_release_of_a_guard_that_never_held_does_nothing(self):
        sleepguard.SleepGuard(4242).release()
        self.killpg.assert_not_called()

    def test_a_helper_that_will_not_end_gets_a_kill(self):
        self.proc.wait.side_effect = [subprocess.TimeoutExpired('caffeinate', 2), None]
        self.acquire('darwin').release()
        self.assertEqual(self.killpg.call_args_list,
                         [unittest.mock.call(7001, signal.SIGTERM),
                          unittest.mock.call(7001, getattr(signal, 'SIGKILL', None))])

    def test_a_group_signal_that_fails_falls_back_to_the_process(self):
        self.killpg.side_effect = OSError('no group')
        self.acquire('darwin').release()
        self.proc.terminate.assert_called_once_with()

    def test_an_exited_helper_is_not_signalled(self):
        guard = self.acquire('darwin')
        self.proc.poll.return_value = 0
        guard.release()
        self.killpg.assert_not_called()

    def test_a_release_that_fails_never_raises(self):
        guard = self.acquire('darwin')
        self.proc.wait.side_effect = RuntimeError('odd')
        guard.release()
        self.assertFalse(guard.active)


class SleepGuardChoice(GuardBase):
    def test_the_tool_per_system_is_found_without_starting_anything(self):
        for system, tool in (('darwin', 'caffeinate'), ('linux', 'systemd-inhibit'),
                             ('windows', 'SetThreadExecutionState')):
            with self.subTest(system=system):
                self.system.return_value = system
                self.assertEqual(sleepguard.availability(),
                                 {'tool': tool, 'available': True, 'reason': None})
        self.popen.assert_not_called()

    def test_a_missing_tool_is_not_available(self):
        self.system.return_value = 'linux'
        self.which.side_effect = lambda name: None
        self.assertEqual(sleepguard.availability(),
                         {'tool': 'systemd-inhibit', 'available': False,
                          'reason': 'systemd-inhibit is not installed'})

    def test_an_unknown_system_has_no_tool(self):
        self.system.return_value = 'other'
        self.assertEqual(sleepguard.availability(),
                         {'tool': None, 'available': False,
                          'reason': 'no sleep guard for this system'})

    def test_a_problem_is_reported_only_for_a_guard_that_failed(self):
        guard = sleepguard.SleepGuard(1)
        self.assertIsNone(guard.problem())  # nothing was tried
        guard.tool, guard.reason = 'caffeinate', 'caffeinate is not installed'
        self.assertEqual(guard.problem(), {'tool': 'caffeinate', 'active': False,
                                           'reason': 'caffeinate is not installed'})
        guard.active = True
        self.assertIsNone(guard.problem())


class Helpers(unittest.TestCase):
    def test_labels_are_valid_and_unique_per_launch(self):
        first = jobs.make_label('/state/sessions/20261206-101800-ab12')
        second = jobs.make_label('/state/sessions/20261206-101800-ab12')
        self.assertNotEqual(first, second)
        self.assertRegex(first, r'^autopilot-20261206-101800-ab12-[0-9a-f]{6}$')
        self.assertRegex(jobs.make_label('/s/a b/we ird!'), r'^autopilot-we-ird-[0-9a-f]{6}$')

    def test_the_preferred_method_follows_the_tools_found(self):
        found = lambda name: f'/usr/bin/{name}'  # noqa: E731
        for kind, which, expected in (
                ('darwin', found, 'launchd'), ('darwin', lambda n: None, 'popen'),
                ('linux', found, 'systemd-run'), ('linux', lambda n: None, 'popen'),
                ('windows', found, 'job-breakaway'), ('other', found, 'popen')):
            with self.subTest(system=kind, expected=expected):
                with unittest.mock.patch.object(jobs, 'system', return_value=kind):
                    self.assertEqual(jobs.preferred_method(which), expected)

    def test_the_system_names(self):
        for windows, platform, expected in ((True, 'win32', 'windows'), (False, 'darwin', 'darwin'),
                                            (False, 'linux', 'linux'), (False, 'freebsd13', 'other')):
            with self.subTest(platform=platform), \
                    unittest.mock.patch.object(common, 'WINDOWS', windows), \
                    unittest.mock.patch.object(sys, 'platform', platform):
                self.assertEqual(jobs.system(), expected)

    def test_the_launchd_domain_names_the_user_of_the_gui_session(self):
        with unittest.mock.patch.object(os, 'getuid', return_value=501, create=True):
            self.assertEqual(jobs.user_domain(), 'gui/501')

    def test_every_method_name_is_listed(self):
        self.assertEqual(set(jobs.METHODS),
                         {'launchd', 'launchctl-submit', 'systemd-run', 'job-breakaway', 'popen'})
        self.assertTrue(set(jobs.MANAGER_METHODS) <= set(jobs.METHODS))

    def test_supervise_argv_adds_the_launch_options(self):
        self.assertEqual(jobs.supervise_argv(['a', 'b'], 'popen', ''),
                         ['a', 'b', '--launch-method', 'popen', '--launch-label', ''])
        self.assertEqual(jobs.supervise_argv(['a'], 'launchd', 'l', '/f'),
                         ['a', '--env-file', '/f', '--launch-method', 'launchd',
                          '--launch-label', 'l'])



class ProbeBase(unittest.TestCase):
    """The probe on a temporary state folder: no real dummy and no real signal."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = Path(self.tmp.name) / 'state'
        patch = unittest.mock.patch.dict(os.environ, {'AUTOPILOT_STATE_DIR': str(self.state)})
        patch.start()
        self.addCleanup(patch.stop)
        # the chat that runs the tests can set session variables: the probe tests need none
        for name in [n for n in os.environ if hostenv.is_host_var(n)]:
            os.environ.pop(name, None)
        os.environ.pop(jobs.LAUNCH_METHOD_ENV, None)

    def write_dummy(self, name, pid=1234, method='popen', label='', beat_age=2.0,
                    status='running', host_vars=(), record_pid=True):
        """Make the folder of one dummy; returns its entry for the record."""
        folder = probe.dummy_root() / name
        folder.mkdir(parents=True, exist_ok=True)
        common.write_json(folder / 'state.json', {'pid': pid, 'status': status,
                                                  'host_vars': list(host_vars)})
        if beat_age is not None:
            common.write_json(folder / 'beat.json', {'pid': pid, 'time': common.now() - beat_age})
        return {'dir': str(folder), 'pid': pid if record_pid else None, 'method': method,
                'label': label, 'started': common.now(), 'attempts': []}

    def write_record(self, dummies, chat=None):
        probe.probes_root().mkdir(parents=True, exist_ok=True)
        common.write_json(probe.record_path(), {'probe': probe.PROBE, 'started': common.now(),
                                                'chat': chat, 'dummies': dummies})

    def call(self, report=False, stop=False):
        """Run `probe host-lifetime`; returns (exit code, the JSON it printed)."""
        out, code = io.StringIO(), 0
        with contextlib.redirect_stdout(out):
            try:
                probe.cmd_probe(argparse.Namespace(name=probe.PROBE, report=report, stop=stop,
                                                    wrapper=None, source=None, target=None,
                                                    cli=None))
            except SystemExit as exc:
                code = exc.code
        return code, json.loads(out.getvalue())

    def command_of(self, folder_for=None):
        """A `process_command` for a pid that belongs to the probe (and to `folder_for`)."""
        return lambda pid: f'python autopilot.py {probe.BEAT_COMMAND} {folder_for}'


class RegisteringTools(FakeTools):
    """A `FakeTools` whose `systemd-run` also lets the dummy register its pid, as a beat does."""

    def __call__(self, argv, **kwargs):
        result = super().__call__(argv, **kwargs)
        argv = [str(a) for a in argv]
        if argv[:2] == ['systemd-run', '--user'] and result[0] == 0:
            folder = Path(argv[argv.index(probe.BEAT_COMMAND) + 1])
            common.write_json(folder / 'state.json', {'pid': 777, 'status': 'running'})
        return result


class ProbeStart(ProbeBase):
    def setUp(self):
        super().setUp()
        procinfo.own_token()  # it starts `ps` once for each process: not through the fake Popen

    def popen_pids(self):
        pids = iter(range(101, 200))
        return lambda *a, **k: types.SimpleNamespace(pid=next(pids), poll=lambda: None)

    def start(self, environ, system=None, tools=None):
        """Start the probe with `environ` as the whole environment; returns (code, out, Popen)."""
        env = {'AUTOPILOT_STATE_DIR': str(self.state), **environ}
        with unittest.mock.patch.dict(os.environ, env, clear=True), \
                unittest.mock.patch.object(subprocess, 'Popen') as popen, \
                unittest.mock.patch.object(shutil, 'which', side_effect=real_which), \
                unittest.mock.patch.object(common, 'run_quiet', tools or FakeTools()), \
                unittest.mock.patch.object(jobs, 'user_domain', return_value='gui/501'), \
                unittest.mock.patch.object(probe, 'REGISTER_WAIT_S', 0):
            popen.side_effect = self.popen_pids()
            if system:
                with unittest.mock.patch.object(jobs, 'system', return_value=system):
                    code, out = self.call()
            else:
                code, out = self.call()
        return code, out, popen

    def test_it_starts_three_dummies_with_the_expected_environments(self):
        environ = {**SESSION_VARS, 'PATH': '/usr/bin:/bin', jobs.LAUNCH_METHOD_ENV: 'popen'}
        code, out, popen = self.start(environ)
        self.assertEqual(code, 0)
        self.assertEqual(popen.call_count, 3)
        inherited, clean, job = (c.kwargs['env'] for c in popen.call_args_list)
        # only the dummy that inherits the environment sees the host variables
        self.assertEqual(hostenv.host_vars_in(inherited), sorted(SESSION_VARS))
        self.assertEqual(hostenv.host_vars_in(clean), [])
        self.assertEqual(hostenv.host_vars_in(job), [])
        for env in (inherited, clean, job):
            self.assertEqual(env['PATH'], '/usr/bin:/bin')
        for call, name in zip(popen.call_args_list, probe.NAMES):
            folder = str(self.state / 'probes' / probe.PROBE / name)
            self.assertEqual(call.args[0], [sys.executable, str(common.SCRIPT),
                                            probe.BEAT_COMMAND, folder, '--launch-method',
                                            'popen', '--launch-label', ''])
            for key, value in common.detach_kwargs().items():
                self.assertEqual(call.kwargs[key], value)
            self.assertTrue((self.state / 'probes' / probe.PROBE / name).is_dir())

    def test_it_prints_the_three_pids_and_the_next_step(self):
        environ = {jobs.LAUNCH_METHOD_ENV: 'popen'}
        code, out, _ = self.start(environ)
        self.assertEqual({n: d['pid'] for n, d in out['dummies'].items()},
                         {'inherited': 101, 'clean': 102, 'job': 103})
        self.assertIn('--report', out['next'])
        self.assertIn('switch the profile', out['next'])

    def test_the_record_keeps_dir_pid_method_label_start_time_and_the_chat(self):
        environ = {**SESSION_VARS, jobs.LAUNCH_METHOD_ENV: 'popen'}
        self.start(environ)
        record = probe.read_record()
        self.assertEqual(record['chat'], 'sid')
        self.assertEqual(list(record['dummies']), list(probe.NAMES))
        for name, pid in zip(probe.NAMES, (101, 102, 103)):
            entry = record['dummies'][name]
            self.assertEqual(entry['dir'], str(self.state / 'probes' / probe.PROBE / name))
            self.assertEqual((entry['pid'], entry['method'], entry['label']), (pid, 'popen', ''))
            self.assertAlmostEqual(entry['started'], record['started'])
        self.assertEqual(probe.record_path(), self.state / 'probes' / 'host-lifetime.json')

    def test_the_job_dummy_goes_through_the_manager_with_an_env_file(self):
        tools = RegisteringTools()
        environ = {**SESSION_VARS, 'PATH': '/usr/bin:/bin'}
        code, out, popen = self.start(environ, system='linux', tools=tools)
        self.assertEqual(popen.call_count, 2)  # the two plain dummies only
        run = tools.argvs('systemd-run', '--user')
        self.assertEqual(len(run), 1)
        folder = str(self.state / 'probes' / probe.PROBE / 'job')
        tail = run[0][run[0].index(probe.BEAT_COMMAND):]
        env_file = str(Path(folder) / jobs.ENV_FILE)
        self.assertEqual(tail[:2], [probe.BEAT_COMMAND, folder])
        self.assertEqual(tail[2], '--env-file')
        self.assertEqual(tail[3], env_file)
        self.assertEqual(tail[4], '--launch-method')
        self.assertEqual(tail[5], 'systemd-run')
        # the file holds the clean environment; no secret and no session variable is on argv
        sent = json.loads(tools.env_files[env_file])
        self.assertEqual(hostenv.host_vars_in(sent), [])
        self.assertEqual(sent['PATH'], '/usr/bin:/bin')
        for token in run[0]:
            self.assertNotIn('secret', token)
        if not common.WINDOWS:
            self.assertEqual(Path(env_file).stat().st_mode & 0o777, 0o600)
        entry = probe.read_record()['dummies']['job']
        self.assertEqual((entry['method'], entry['pid']), ('systemd-run', 777))
        self.assertTrue(entry['label'].startswith('autopilot-job-'))
        self.assertEqual(out['dummies']['job']['pid'], 777)

    def test_a_failed_manager_falls_back_and_the_start_says_so(self):
        tools = FakeTools({'systemd-run --user': (1, 'no user bus')})
        code, out, popen = self.start({}, system='linux', tools=tools)
        self.assertEqual(code, 0)
        self.assertEqual(popen.call_count, 3)
        self.assertEqual(out['dummies']['job']['method'], 'popen')
        self.assertEqual(len(out['dummies']['job']['fallback']), 1)
        self.assertIn('no user bus', out['dummies']['job']['fallback'][0])
        self.assertFalse((self.state / 'probes' / probe.PROBE / 'job' / jobs.ENV_FILE).exists())
        self.assertEqual(out['dummies']['clean']['fallback'], [])

    def test_a_job_that_has_not_registered_is_recorded_without_a_pid(self):
        code, out, _ = self.start({}, system='linux')
        self.assertIsNone(out['dummies']['job']['pid'])
        self.assertEqual(out['dummies']['job']['method'], 'systemd-run')

    def test_a_probe_that_still_runs_is_not_started_again(self):
        entry = self.write_dummy('inherited')
        self.write_record({'inherited': entry})
        with unittest.mock.patch.object(common, 'pid_alive', return_value=True), \
                unittest.mock.patch.object(probe, 'process_command',
                                           self.command_of(entry['dir'])):
            code, out, popen = self.start({jobs.LAUNCH_METHOD_ENV: 'popen'})
        self.assertEqual(code, 1)
        self.assertIn('a probe is running', out['error'])
        self.assertIn('--report', out['error'])
        popen.assert_not_called()

    def test_a_probe_of_a_reused_pid_does_not_block_a_new_start(self):
        entry = self.write_dummy('inherited')
        self.write_record({'inherited': entry})
        with unittest.mock.patch.object(common, 'pid_alive', return_value=True), \
                unittest.mock.patch.object(probe, 'process_command',
                                           return_value='/usr/bin/some-other-program'):
            code, out, popen = self.start({jobs.LAUNCH_METHOD_ENV: 'popen'})
        self.assertEqual(code, 0)
        self.assertEqual(popen.call_count, 3)

    def test_a_new_start_clears_the_folders_of_an_earlier_probe(self):
        entry = self.write_dummy('inherited', pid=999999)
        self.write_record({'inherited': entry})
        stale = Path(entry['dir']) / 'beat.json'
        self.assertTrue(stale.exists())
        code, out, _ = self.start({jobs.LAUNCH_METHOD_ENV: 'popen'})
        self.assertEqual(code, 0)
        self.assertFalse(stale.exists())

    def test_a_dummy_that_cannot_start_stops_the_others_and_leaves_no_record(self):
        env = {'AUTOPILOT_STATE_DIR': str(self.state), jobs.LAUNCH_METHOD_ENV: 'popen'}
        first = types.SimpleNamespace(pid=101, poll=lambda: None)
        with unittest.mock.patch.dict(os.environ, env, clear=True), \
                unittest.mock.patch.object(subprocess, 'Popen',
                                           side_effect=[first, OSError('no fork')]), \
                unittest.mock.patch.object(common, 'kill_tree') as kill:
            code, out = self.call()
        self.assertEqual(code, 1)
        self.assertIn('clean dummy', out['error'])
        self.assertIn('no fork', out['error'])
        kill.assert_called_once_with(101, graceful=False)
        self.assertFalse(probe.record_path().exists())

    def test_report_and_stop_together_are_refused(self):
        code, out = self.call(report=True, stop=True)
        self.assertEqual(code, 1)
        self.assertIn('not both', out['error'])


class ProbeReport(ProbeBase):
    def report(self, entries, chat=None, alive=True, command='probe', env_chat=None):
        """`--report` for `entries`; `command` is the command line of every pid."""
        self.write_record(entries, chat=chat)
        folders = {e['dir'] for e in entries.values()}
        if command == 'probe':
            lookup = lambda pid: next(  # noqa: E731
                f'python autopilot.py {probe.BEAT_COMMAND} {d}' for d in folders
                if str(pid) in d)
        else:
            lookup = lambda pid: command  # noqa: E731
        env = {'CLAUDE_CODE_SESSION_ID': env_chat} if env_chat else {}
        with unittest.mock.patch.object(common, 'pid_alive', return_value=alive), \
                unittest.mock.patch.object(probe, 'process_command', side_effect=lookup) as ps, \
                unittest.mock.patch.dict(os.environ, env):
            code, out = self.call(report=True)
        self.assertEqual(code, 0)
        return out, ps

    def test_a_live_beating_process_has_survived(self):
        entry = self.write_dummy('job-1234', pid=1234, method='launchd', label='autopilot-x',
                                 beat_age=3.0, host_vars=[])
        out, _ = self.report({'job': entry})
        facts = out['dummies']['job']
        self.assertTrue(facts['survived'])
        self.assertEqual((facts['method'], facts['pid'], facts['alive'], facts['identity']),
                         ('launchd', 1234, True, 'probe'))
        self.assertAlmostEqual(facts['beat_age_s'], 3.0, delta=1.5)
        self.assertEqual(facts['host_vars'], [])
        self.assertEqual(out['survived'], ['job'])

    def test_a_dead_pid_has_not_survived_and_is_never_looked_up(self):
        entry = self.write_dummy('inherited-1111', pid=1111)
        out, ps = self.report({'inherited': entry}, alive=False)
        facts = out['dummies']['inherited']
        self.assertFalse(facts['survived'])
        self.assertFalse(facts['alive'])
        self.assertIsNone(facts['identity'])
        self.assertEqual(out['survived'], [])
        ps.assert_not_called()

    def test_a_stale_beat_has_not_survived(self):
        entry = self.write_dummy('clean-2222', pid=2222, beat_age=probe.FRESH_S + 60)
        out, _ = self.report({'clean': entry})
        facts = out['dummies']['clean']
        self.assertTrue(facts['alive'])
        self.assertFalse(facts['survived'])
        self.assertGreater(facts['beat_age_s'], probe.FRESH_S)

    def test_a_dummy_that_never_beat_has_not_survived(self):
        entry = self.write_dummy('clean-2222', pid=2222, beat_age=None)
        out, _ = self.report({'clean': entry})
        self.assertIsNone(out['dummies']['clean']['beat_age_s'])
        self.assertFalse(out['dummies']['clean']['survived'])

    def test_a_dummy_that_marked_itself_ended_has_not_survived(self):
        entry = self.write_dummy('clean-2222', pid=2222, status='ended')
        out, _ = self.report({'clean': entry})
        self.assertEqual(out['dummies']['clean']['status'], 'ended')
        self.assertFalse(out['dummies']['clean']['survived'])

    def test_a_reused_pid_shows_as_pid_reused(self):
        entry = self.write_dummy('inherited-3333', pid=3333)
        out, _ = self.report({'inherited': entry}, command='/usr/sbin/cupsd -l')
        facts = out['dummies']['inherited']
        self.assertEqual(facts['identity'], 'pid reused')
        self.assertFalse(facts['survived'])

    def test_a_command_line_that_cannot_be_read_shows_as_identity_unknown(self):
        entry = self.write_dummy('inherited-3333', pid=3333)
        out, _ = self.report({'inherited': entry}, command=None)
        facts = out['dummies']['inherited']
        self.assertEqual(facts['identity'], 'identity unknown')
        self.assertFalse(facts['survived'])

    def test_a_job_without_a_recorded_pid_uses_the_pid_of_its_state_file(self):
        entry = self.write_dummy('job-4444', pid=4444, record_pid=False, method='systemd-run')
        out, _ = self.report({'job': entry})
        self.assertEqual(out['dummies']['job']['pid'], 4444)
        self.assertTrue(out['dummies']['job']['survived'])

    def test_each_dummy_shows_the_host_variables_it_saw(self):
        seen = self.write_dummy('inherited-5551', pid=5551, host_vars=['CLAUDECODE', 'ORCA_X'])
        clean = self.write_dummy('clean-5552', pid=5552, host_vars=[])
        out, _ = self.report({'inherited': seen, 'clean': clean})
        self.assertEqual(out['dummies']['inherited']['host_vars'], ['CLAUDECODE', 'ORCA_X'])
        self.assertEqual(out['dummies']['clean']['host_vars'], [])
        self.assertEqual(out['survived'], ['inherited', 'clean'])

    def test_the_report_says_when_the_chat_is_the_same(self):
        entry = self.write_dummy('job-1234')
        out, _ = self.report({'job': entry}, chat='chat-a', env_chat='chat-a')
        self.assertTrue(out['same_chat'])
        self.assertIn('has not ended', out['chat_note'])

    def test_the_report_says_when_the_chat_is_another_one(self):
        entry = self.write_dummy('job-1234')
        out, _ = self.report({'job': entry}, chat='chat-a', env_chat='chat-b')
        self.assertFalse(out['same_chat'])
        self.assertIn('has ended', out['chat_note'])

    def test_the_report_has_no_chat_to_compare_without_a_chat_id(self):
        entry = self.write_dummy('job-1234')
        out, _ = self.report({'job': entry}, chat=None, env_chat='chat-b')
        self.assertIsNone(out['same_chat'])
        out, _ = self.report({'job': entry}, chat='chat-a', env_chat=None)
        self.assertFalse(out['same_chat'])
        self.assertIn('no chat id', out['chat_note'])

    def test_a_report_without_a_start_is_an_error(self):
        code, out = self.call(report=True)
        self.assertEqual(code, 1)
        self.assertIn('no probe was started', out['error'])

    def test_a_damaged_record_counts_as_no_record(self):
        probe.probes_root().mkdir(parents=True)
        probe.record_path().write_text('{"dummies": 5}')
        code, out = self.call(report=True)
        self.assertEqual(code, 1)


class ProbeStop(ProbeBase):
    def setUp(self):
        super().setUp()
        self.alive = {}
        self.kills = []

        def kill(pid, sig):
            self.kills.append((pid, sig))
            if sig == signal.SIGTERM and pid in self.alive and not self.stubborn:
                self.alive[pid] = False
            if sig == signal.SIGKILL:
                self.alive[pid] = False

        self.stubborn = False
        self.release = unittest.mock.patch.object(jobs, 'release_job').start()
        self.addCleanup(unittest.mock.patch.stopall)
        if not common.WINDOWS:
            unittest.mock.patch.object(os, 'kill', side_effect=kill).start()
        unittest.mock.patch.object(common, 'pid_alive',
                                   side_effect=lambda pid: self.alive.get(pid, False)).start()

    def stop(self, command='probe'):
        folders = {int(p): e['dir'] for p, e in self.entries.items()}
        if command == 'probe':
            lookup = lambda pid: f'python autopilot.py {probe.BEAT_COMMAND} {folders[pid]}'  # noqa: E731
        else:
            lookup = lambda pid: command  # noqa: E731
        with unittest.mock.patch.object(probe, 'process_command', side_effect=lookup):
            return self.call(stop=True)

    def make(self, **dummies):
        """`make(inherited=(pid, method, label), ...)`: dummies that are alive."""
        self.entries = {}
        record = {}
        for name, (pid, method, label) in dummies.items():
            entry = self.write_dummy(f'{name}-{pid}', pid=pid, method=method, label=label)
            record[name] = entry
            self.entries[str(pid)] = entry
            self.alive[pid] = True
        self.write_record(record)

    @unittest.skipIf(common.WINDOWS, 'a POSIX signal')
    def test_it_ends_the_dummies_with_sigterm(self):
        self.make(inherited=(101, 'popen', ''), clean=(102, 'popen', ''),
                  job=(103, 'launchd', 'autopilot-job-ab12cd'))
        code, out = self.stop()
        self.assertEqual(code, 0)
        self.assertEqual(out['stopped'], ['inherited', 'clean', 'job'])
        self.assertEqual(out['skipped'], {})
        self.assertEqual(self.kills, [(101, signal.SIGTERM), (102, signal.SIGTERM),
                                      (103, signal.SIGTERM)])

    @unittest.skipIf(common.WINDOWS, 'a POSIX signal')
    def test_a_dummy_that_ignores_sigterm_gets_sigkill(self):
        self.make(clean=(102, 'popen', ''))
        self.stubborn = True
        with unittest.mock.patch.object(probe, 'STOP_WAIT_S', 0):
            code, out = self.stop()
        self.assertEqual(self.kills, [(102, signal.SIGTERM), (102, signal.SIGKILL)])
        self.assertEqual(out['stopped'], ['clean'])

    def test_on_windows_the_tree_is_killed(self):
        self.make(clean=(102, 'popen', ''))
        with unittest.mock.patch.object(common, 'WINDOWS', True), \
                unittest.mock.patch.object(common, 'kill_tree') as kill:
            code, out = self.stop()
        kill.assert_called_once_with(102)
        self.assertEqual(out['stopped'], ['clean'])

    def test_it_releases_the_job_of_a_manager_dummy_only(self):
        self.make(inherited=(101, 'popen', ''), job=(103, 'launchctl-submit', 'autopilot-job-x'))
        with unittest.mock.patch.object(probe, 'end_process'):
            self.stop()
        self.release.assert_called_once_with('launchctl-submit', 'autopilot-job-x')

    def test_it_releases_the_job_of_a_dummy_that_is_already_gone(self):
        self.make(job=(103, 'launchd', 'autopilot-job-x'))
        self.alive[103] = False
        code, out = self.stop()
        self.assertEqual(out['skipped'], {'job': 'not running'})
        self.assertEqual(out['stopped'], [])
        self.release.assert_called_once_with('launchd', 'autopilot-job-x')

    @unittest.skipIf(common.WINDOWS, 'a POSIX signal')
    def test_a_reused_pid_is_not_signalled(self):
        self.make(inherited=(101, 'popen', ''), clean=(102, 'popen', ''))
        code, out = self.stop(command='/usr/sbin/cupsd -l')
        self.assertEqual(out['stopped'], [])
        self.assertEqual(out['skipped'], {'inherited': 'pid reused', 'clean': 'pid reused'})
        self.assertEqual(self.kills, [])

    @unittest.skipIf(common.WINDOWS, 'a POSIX signal')
    def test_a_pid_with_an_unreadable_command_line_is_not_signalled(self):
        self.make(inherited=(101, 'popen', ''))
        code, out = self.stop(command=None)
        self.assertEqual(out['skipped'], {'inherited': 'identity unknown'})
        self.assertEqual(self.kills, [])

    @unittest.skipIf(common.WINDOWS, 'a POSIX signal')
    def test_only_the_dummy_that_still_belongs_to_the_probe_is_signalled(self):
        self.make(inherited=(101, 'popen', ''), clean=(102, 'popen', ''))
        folders = {101: self.entries['101']['dir'], 102: '/elsewhere/other'}
        lookup = lambda pid: f'python autopilot.py {probe.BEAT_COMMAND} {folders[pid]}'  # noqa: E731
        with unittest.mock.patch.object(probe, 'process_command', side_effect=lookup):
            code, out = self.call(stop=True)
        self.assertEqual(out['stopped'], ['inherited'])
        self.assertEqual(out['skipped'], {'clean': 'pid reused'})
        self.assertEqual(self.kills, [(101, signal.SIGTERM)])

    def test_it_stops_the_systemd_unit_of_a_job_that_has_not_recorded_its_pid(self):
        self.make(job=(103, 'systemd-run', 'autopilot-job-x'))
        self.alive[103] = False
        with unittest.mock.patch.object(common, 'run_quiet', return_value=(0, '')) as run:
            code, out = self.stop()
        self.assertEqual(out['skipped'], {'job': 'not running'})
        self.assertIn(unittest.mock.call(['systemctl', '--user', 'stop', 'autopilot-job-x']),
                      run.call_args_list)

    @unittest.skipIf(common.WINDOWS, 'a POSIX signal')
    def test_sigkill_checks_the_identity_again(self):
        self.make(clean=(102, 'popen', ''))
        self.stubborn = True
        folder = self.entries['102']['dir']
        answers = iter([f'python a.py {probe.BEAT_COMMAND} {folder}', '/usr/sbin/cupsd'])
        with unittest.mock.patch.object(probe, 'STOP_WAIT_S', 0), \
                unittest.mock.patch.object(probe, 'process_command',
                                           side_effect=lambda pid: next(answers)):
            code, out = self.call(stop=True)
        self.assertEqual(self.kills, [(102, signal.SIGTERM)])  # the pid changed owner

    def test_a_second_start_or_stop_waits_for_the_lock(self):
        with common.file_lock(probe.probes_root() / f'{probe.PROBE}.lock'):
            with unittest.mock.patch.object(common, 'LOCK_WAIT_S', 0.2):
                code, out = self.call(stop=True)
        self.assertEqual(code, 1)
        self.assertIn('still locked', out['error'])

    def test_it_deletes_an_env_file_that_the_job_never_loaded(self):
        self.make(job=(103, 'systemd-run', 'autopilot-job-x'))
        env_file = Path(self.entries['103']['dir']) / jobs.ENV_FILE
        env_file.write_text('{}')
        with unittest.mock.patch.object(probe, 'end_process'):
            self.stop()
        self.assertFalse(env_file.exists())

    def test_the_record_stays_and_shows_when_it_was_stopped(self):
        self.make(clean=(102, 'popen', ''))
        with unittest.mock.patch.object(probe, 'end_process'):
            self.stop()
        record = probe.read_record()
        self.assertIn('stopped', record)
        self.assertEqual(list(record['dummies']), ['clean'])

    def test_a_stop_without_a_start_is_an_error(self):
        code, out = self.call(stop=True)
        self.assertEqual(code, 1)
        self.assertIn('no probe was started', out['error'])


def end_the_beat():
    """End a beat of this process as its SIGTERM does. A beat with a short lifetime can end before
    its first pause on a busy machine (seen on Windows CI): such a test ends it itself."""
    signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)


class ProbeBeat(ProbeBase):
    def setUp(self):
        super().setUp()
        self.folder = Path(self.tmp.name) / 'dummy'
        self.release = unittest.mock.patch.object(jobs, 'release_job').start()
        self.addCleanup(unittest.mock.patch.stopall)
        for name, value in (('BEAT_S', 0.01), ('LIFETIME_S', 0.1), ('SLICE_S', 0.01)):
            unittest.mock.patch.object(probe, name, value).start()
        # the beat replaces os.environ: put it back when the test ends
        patch = unittest.mock.patch.dict(os.environ, {})
        patch.start()
        self.addCleanup(patch.stop)

    def args(self, env_file=None, method='popen', label=''):
        return argparse.Namespace(dir=str(self.folder), env_file=env_file,
                                  launch_method=method, launch_label=label)

    def test_the_beat_writes_its_pid_and_host_variables_to_state_json(self):
        seen = []
        real_sleep = time.sleep

        def spy(seconds):
            if not seen:  # the first pause of the loop: the run is under way
                seen.append(common.read_json(self.folder / 'state.json'))
                seen.append(common.read_json(self.folder / 'beat.json'))
                end_the_beat()
            real_sleep(0.005)

        with unittest.mock.patch.dict(os.environ, {'ORCA_X': '1', 'CLAUDECODE': '1'}), \
                unittest.mock.patch.object(probe, 'LIFETIME_S', 60), own_sleep(probe, spy):
            probe.cmd_probe_beat(self.args())
        state, beat = seen
        self.assertEqual(state['pid'], os.getpid())
        self.assertEqual(state['status'], 'running')
        self.assertEqual(state['host_vars'], ['CLAUDECODE', 'ORCA_X'])
        self.assertEqual(beat['pid'], os.getpid())
        self.assertAlmostEqual(beat['time'], common.now(), delta=5)

    def test_the_job_handle_reads_the_pid_of_the_beat(self):
        job = jobs.Job('systemd-run', 'autopilot-job-x', self.folder)
        self.assertIsNone(job.pid)
        seen = []
        real_sleep = time.sleep

        def spy(seconds):
            if not seen:
                seen.append(job.pid)
                end_the_beat()
            real_sleep(0.005)

        with unittest.mock.patch.object(probe, 'LIFETIME_S', 60), own_sleep(probe, spy):
            probe.cmd_probe_beat(self.args(method='systemd-run', label='autopilot-job-x'))
        self.assertEqual(seen[0], os.getpid())

    def test_the_beat_keeps_beating_until_its_lifetime_ends(self):
        # each read of the clock takes 0.01 s: a slow first write cannot use up the lifetime
        clock = itertools.count(1000)
        with unittest.mock.patch.object(common, 'now', lambda: next(clock) / 100):
            probe.cmd_probe_beat(self.args())
        beat = common.read_json(self.folder / 'beat.json')
        state = common.read_json(self.folder / 'state.json')
        self.assertEqual(beat['pid'], os.getpid())
        self.assertGreater(beat['time'], state['started'])
        self.assertEqual(state['status'], 'ended')
        self.assertGreaterEqual(state['ended'], state['started'] + 0.1)

    def test_the_beat_loads_the_env_file_deletes_it_and_replaces_the_environment(self):
        self.folder.mkdir()
        env_file = self.folder / jobs.ENV_FILE
        jobs.write_private(env_file, json.dumps({'PATH': '/x', 'ORCA_FROM_FILE': '1'}).encode())
        probe.cmd_probe_beat(self.args(env_file=str(env_file), method='launchd', label='lbl'))
        self.assertFalse(env_file.exists())
        self.assertEqual(os.environ.get('PATH'), '/x')
        self.assertEqual(common.read_json(self.folder / 'state.json')['host_vars'],
                         ['ORCA_FROM_FILE'])  # what the file held, not the old environment
        self.assertNotIn('CLAUDECODE', os.environ)

    def test_a_beat_without_an_env_file_keeps_the_environment_it_got(self):
        with unittest.mock.patch.dict(os.environ, {'ORCA_Y': '1'}):
            probe.cmd_probe_beat(self.args())
            self.assertEqual(os.environ['ORCA_Y'], '1')
        self.assertEqual(common.read_json(self.folder / 'state.json')['host_vars'], ['ORCA_Y'])

    def test_the_beat_releases_its_job_when_it_ends(self):
        probe.cmd_probe_beat(self.args(method='launchd', label='autopilot-job-x'))
        self.release.assert_called_once_with('launchd', 'autopilot-job-x')

    def test_the_state_says_ended_before_the_job_is_released(self):
        seen = []
        self.release.side_effect = lambda m, l: seen.append(
            common.read_json(self.folder / 'state.json')['status'])
        probe.cmd_probe_beat(self.args(method='launchd', label='x'))
        self.assertEqual(seen, ['ended'])

    def test_a_beat_that_a_signal_ends_marks_the_state_and_releases_the_job(self):
        sigterm = signal.SIGTERM
        before = signal.getsignal(sigterm)
        real_sleep = time.sleep
        fired = []

        def spy(seconds):
            if not fired:  # the signal arrives while the beat runs
                fired.append(signal.getsignal(sigterm))
                fired[0](sigterm, None)
            real_sleep(0.005)

        with unittest.mock.patch.object(probe, 'LIFETIME_S', 60), \
                own_sleep(probe, spy):
            probe.cmd_probe_beat(self.args(method='launchd', label='autopilot-job-x'))
        self.assertIsNot(fired[0], before)  # the beat had its own handler
        self.assertEqual(common.read_json(self.folder / 'state.json')['status'], 'ended')
        self.release.assert_called_once_with('launchd', 'autopilot-job-x')
        self.assertEqual(signal.getsignal(sigterm), before)  # the old handler is back

    def test_a_beat_ends_when_its_folder_is_removed(self):
        real_sleep = time.sleep

        def spy(seconds):
            shutil.rmtree(self.folder, ignore_errors=True)
            real_sleep(0.005)

        with unittest.mock.patch.object(probe, 'LIFETIME_S', 60), \
                own_sleep(probe, spy):
            probe.cmd_probe_beat(self.args(method='launchd', label='x'))
        self.release.assert_called_once_with('launchd', 'x')

    def test_a_start_without_its_env_file_releases_the_job_and_exits_with_zero(self):
        missing = self.folder / jobs.ENV_FILE
        with self.assertRaises(SystemExit) as caught:
            probe.cmd_probe_beat(self.args(env_file=str(missing), method='launchctl-submit',
                                           label='autopilot-job-x'))
        self.assertEqual(caught.exception.code, 0)
        self.release.assert_called_once_with('launchctl-submit', 'autopilot-job-x')
        self.assertFalse((self.folder / 'state.json').exists())


@unittest.skipIf(common.WINDOWS, 'SIGTERM ends a process hard on Windows')
class ProbeRealProcess(ProbeBase):
    """One real beat process: the start of the entry file, a beat, a signal and the end."""

    def wait_for(self, path, seconds=15):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if path.exists():
                return True
            time.sleep(0.05)
        return False

    def test_a_beat_process_beats_and_ends_on_sigterm(self):
        folder = Path(self.tmp.name) / 'real'
        env = dict(os.environ, AUTOPILOT_PROBE_BEAT_S='0.2', ORCA_REAL='1')
        proc = subprocess.Popen([sys.executable, str(DRIVER), probe.BEAT_COMMAND, str(folder),
                                 '--launch-method', 'popen', '--launch-label', ''], env=env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(proc.kill)
        self.assertTrue(self.wait_for(folder / 'beat.json'))
        state = common.read_json(folder / 'state.json')
        self.assertEqual((state['pid'], state['status']), (proc.pid, 'running'))
        self.assertEqual(state['host_vars'], ['ORCA_REAL'])
        command = probe.process_command(proc.pid)
        self.assertEqual(probe.identity(proc.pid, folder), 'probe', command)
        self.assertEqual(probe.identity(proc.pid, folder / 'other'), 'pid reused')
        proc.terminate()
        self.assertEqual(proc.wait(timeout=15), 0)
        self.assertEqual(common.read_json(folder / 'state.json')['status'], 'ended')

    def test_the_whole_probe_start_report_and_stop_with_real_processes(self):
        env = {'AUTOPILOT_STATE_DIR': str(self.state), jobs.LAUNCH_METHOD_ENV: 'popen',
               'AUTOPILOT_PROBE_BEAT_S': '0.2', 'ORCA_REAL': '1', 'CLAUDE_CODE_SESSION_ID': 'a'}

        def run(*flags, chat='a'):
            res = subprocess.run([sys.executable, str(DRIVER), 'probe', probe.PROBE, *flags],
                                 env={**os.environ, **env, 'CLAUDE_CODE_SESSION_ID': chat},
                                 capture_output=True, text=True, timeout=60)
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            return json.loads(res.stdout)

        started = run()
        self.addCleanup(lambda: run('--stop'))
        folder = self.state / 'probes' / probe.PROBE
        self.assertTrue(self.wait_for(folder / 'job' / 'beat.json'))
        for name in probe.NAMES:
            self.assertTrue(self.wait_for(folder / name / 'beat.json'), name)
        report = run('--report', chat='b')
        self.assertEqual(report['survived'], list(probe.NAMES))
        self.assertFalse(report['same_chat'])
        self.assertEqual(report['dummies']['inherited']['host_vars'],
                         ['CLAUDE_CODE_SESSION_ID', 'ORCA_REAL'])
        self.assertEqual(report['dummies']['clean']['host_vars'], [])
        self.assertEqual(report['dummies']['job']['host_vars'], [])
        pids = [d['pid'] for d in started['dummies'].values()]
        stopped = run('--stop')
        self.assertEqual(stopped['stopped'], list(probe.NAMES))
        end = time.monotonic() + 15
        while time.monotonic() < end and any(common.pid_alive(p) for p in pids):
            time.sleep(0.1)
        ended = run('--report', chat='b')
        self.assertEqual(ended['survived'], [])
        for facts in ended['dummies'].values():
            self.assertEqual(facts['status'], 'ended')


class PowerShellCommand(unittest.TestCase):
    ENV = {'PSModulePath': 'C:\\pwsh7', 'psmodulepath': 'C:\\lower', 'PATH': 'C:\\bin', 'KEEP': '1'}

    def build(self, pwsh):
        which = unittest.mock.patch.object(common.shutil, 'which',
                                           return_value='C:\\pwsh.exe' if pwsh else None)
        env = unittest.mock.patch.dict(os.environ, self.ENV, clear=True)
        with which as found, env:
            result = common.powershell_command('Get-Date')
        found.assert_called_once_with('pwsh')
        return result

    def test_pwsh_runs_the_script_and_the_environment_stays(self):
        argv, env = self.build(pwsh=True)
        self.assertEqual(argv, ['pwsh', '-NoProfile', '-NonInteractive', '-Command', 'Get-Date'])
        self.assertIsNone(env)

    def test_windows_powershell_runs_it_without_psmodulepath(self):
        argv, env = self.build(pwsh=False)
        self.assertEqual(argv,
                         ['powershell', '-NoProfile', '-NonInteractive', '-Command', 'Get-Date'])
        self.assertEqual(env, {'PATH': 'C:\\bin', 'KEEP': '1'})  # both key cases are gone

    def test_the_process_environment_is_not_changed(self):
        with unittest.mock.patch.object(common.shutil, 'which', return_value=None), \
                unittest.mock.patch.dict(os.environ, self.ENV, clear=True):
            before = dict(os.environ)  # on Windows the two key cases are one variable
            common.powershell_command('x')
            self.assertEqual(dict(os.environ), before)


class ProbeIdentity(unittest.TestCase):
    def ps(self, code=0, out='python autopilot.py _probe_beat /state/job\n'):
        return unittest.mock.patch.object(procinfo, 'read_output', return_value=(code, out))

    def test_the_posix_command_is_ps_for_the_pid(self):
        with unittest.mock.patch.object(procinfo, 'ON_WINDOWS', False), self.ps() as run:
            self.assertEqual(probe.process_command(4321),
                             'python autopilot.py _probe_beat /state/job')
        self.assertEqual(run.call_args.args[0], ['ps', '-p', '4321', '-ww', '-o', 'command='])

    def test_the_windows_command_is_a_win32_process_query(self):
        with unittest.mock.patch.object(procinfo, 'ON_WINDOWS', True), \
                unittest.mock.patch.object(procinfo.shutil, 'which', return_value=None), \
                self.ps() as run:
            probe.process_command(4321)
        argv = run.call_args.args[0]
        self.assertEqual(argv[0], 'powershell')
        self.assertNotIn('PSModulePath', run.call_args.kwargs['env'])
        self.assertIn('-NoProfile', argv)
        self.assertIn('Win32_Process', argv[-1])
        self.assertIn('ProcessId=4321', argv[-1])
        self.assertIn('.CommandLine', argv[-1])

    def test_the_windows_command_uses_pwsh_and_keeps_the_environment_when_it_exists(self):
        with unittest.mock.patch.object(procinfo, 'ON_WINDOWS', True), \
                unittest.mock.patch.object(procinfo.shutil, 'which', return_value='pwsh.exe'), \
                self.ps() as run:
            probe.process_command(4321)
        self.assertEqual(run.call_args.args[0][0], 'pwsh')
        self.assertIsNone(run.call_args.kwargs['env'])

    def test_the_posix_command_keeps_the_environment(self):
        with unittest.mock.patch.object(procinfo, 'ON_WINDOWS', False), self.ps() as run:
            probe.process_command(4321)
        self.assertIsNone(run.call_args.kwargs['env'])

    def test_an_unreadable_command_line_is_none(self):
        for code, out in ((1, ''), (1, 'x'), (0, ''), (0, '  \n'), (None, '')):
            with self.subTest(code=code, out=out), self.ps(code, out):
                self.assertIsNone(probe.process_command(55))

    def test_a_tool_that_cannot_run_gives_no_command_line(self):
        for error in (OSError('no ps'), subprocess.TimeoutExpired('ps', 15)):
            with self.subTest(error=error), \
                    unittest.mock.patch.object(subprocess, 'run', side_effect=error):
                self.assertIsNone(probe.process_command(55))

    def test_a_command_gets_its_environment_and_no_window(self):
        done = subprocess.CompletedProcess([], 0, stdout='out')
        for windows, flags in ((True, 0x08000000), (False, None)):
            with self.subTest(windows=windows), \
                    unittest.mock.patch.object(procinfo, 'ON_WINDOWS', windows), \
                    unittest.mock.patch.object(subprocess, 'run', return_value=done) as run:
                self.assertEqual(procinfo.read_output(['x'], env={'A': 'b'}), (0, 'out'))
                sent = run.call_args.kwargs
                self.assertEqual(sent['env'], {'A': 'b'})
                self.assertEqual(sent.get('creationflags'), flags)

    def test_the_output_is_stdout_only(self):
        self.assertEqual(procinfo.read_output([sys.executable, '-c', 'import sys; print("out"); '
                                               'print("err", file=sys.stderr); sys.exit(3)']),
                         (3, 'out\n'))

    def test_the_probe_asks_procinfo(self):
        with unittest.mock.patch.object(procinfo, 'process_command', return_value='x') as ask:
            self.assertEqual(probe.process_command(7), 'x')
        ask.assert_called_once_with(7)

    def test_a_bad_pid_is_none_and_starts_nothing(self):
        with self.ps() as run:
            for pid in (None, 0, -3, 'x', ''):
                with self.subTest(pid=pid):
                    self.assertIsNone(probe.process_command(pid))
        run.assert_not_called()

    def test_identity_needs_the_beat_command_and_the_folder(self):
        folder = '/state/probes/host-lifetime/job'
        cases = (
            (f'python autopilot.py _probe_beat {folder} --launch-method popen', 'probe'),
            (f'python autopilot.py _probe_beat {folder}', 'probe'),
            ('python "C:/p/autopilot.py" _probe_beat "' + folder + '"', 'probe'),  # Windows
            (f'python autopilot.py _probe_beat {folder}/', 'pid reused'),
            (f'python autopilot.py _probe_beat {folder}-other', 'pid reused'),  # a longer name
            (f'tail -f {folder}/_probe_beat.log', 'pid reused'),  # names the file only
            (f'tail -f _probe_beat {folder}', 'pid reused'),  # no script before the word
            ('python autopilot.py _probe_beat /state/probes/host-lifetime/clean', 'pid reused'),
            (f'python other.py {folder}', 'pid reused'),
            ('/usr/sbin/cupsd -l', 'pid reused'),
        )
        for command, expected in cases:
            with self.subTest(command=command), self.ps(0, command):
                self.assertEqual(probe.identity(77, folder), expected)

    def test_identity_is_unknown_when_the_command_cannot_be_read(self):
        with self.ps(1, ''):
            self.assertEqual(probe.identity(77, '/state/x'), 'identity unknown')


class ProbeCommandLine(unittest.TestCase):
    def parse(self, *argv):
        return cli.build_parser().parse_args(list(argv))

    def test_the_probe_command_takes_its_name_and_two_flags(self):
        args = self.parse('probe', 'host-lifetime')
        self.assertEqual((args.name, args.report, args.stop), ('host-lifetime', False, False))
        self.assertIs(args.fn, probe.cmd_probe)
        args = self.parse('probe', 'host-lifetime', '--report')
        self.assertTrue(args.report)
        args = self.parse('probe', 'host-lifetime', '--stop')
        self.assertTrue(args.stop)

    def test_an_unknown_probe_is_refused(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.parse('probe', 'something-else')

    def test_the_hidden_beat_takes_the_launch_options(self):
        args = self.parse('_probe_beat', '/d', '--env-file', '/f', '--launch-method', 'launchd',
                          '--launch-label', 'lbl')
        self.assertEqual((args.dir, args.env_file, args.launch_method, args.launch_label),
                         ('/d', '/f', 'launchd', 'lbl'))
        self.assertIs(args.fn, probe.cmd_probe_beat)
        plain = self.parse('_probe_beat', '/d')
        self.assertEqual((plain.env_file, plain.launch_method, plain.launch_label),
                         (None, 'popen', ''))

    def test_the_jobs_module_writes_the_options_the_beat_reads(self):
        # `launch_job` adds exactly these three options to the argv of the beat
        argv = jobs.supervise_argv(['py', 'ap.py', '_probe_beat', '/d'], 'systemd-run', 'lbl',
                                   '/d/supervisor.env')
        args = self.parse(*argv[2:])
        self.assertEqual((args.env_file, args.launch_method, args.launch_label),
                         ('/d/supervisor.env', 'systemd-run', 'lbl'))


if __name__ == '__main__':
    unittest.main()
