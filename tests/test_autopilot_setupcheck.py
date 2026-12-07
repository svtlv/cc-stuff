"""Story 20: the environment that a run gets, which the final setup check shares with the launch.

Every test uses temporary home, config and state folders and a PATH with placeholder programs.
No test starts a supervisor, a tool, a login check or a network call.
"""
import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import types
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from autopilot_driver import (capabilities, common, control, flowcmd, flows,  # noqa: E402
                              hostenv, jobs, journal, remotes, runcmd, sessions)
from test_autopilot_gate import GateCase  # noqa: E402

FLOW = 'flow-20261207-120000-abcd'
OLD = '20261207-120000-plan-abcd'
NEWER = '20261207-130000-run-abcd'


class EnvironmentCase(GateCase):
    """A chat PATH with one folder of each owner that ends with a session, among other folders."""

    def setUp(self):
        super().setUp()
        for name in ('CODEX_HOME', 'CLAUDE_CONFIG_DIR'):
            os.environ.pop(name, None)  # patch.dict restores them
        old = self.tmp / 'state/sessions/20261101-000000-run-0000'
        self.write(old / 'session.json', '{}')
        self.ended = [str(old / 'bin'),
                      str(self.home / '.codex/tmp/arg0/codex-arg0abc'),
                      str(self.home / '.claude/plugins/cache/market/plugin/1.0.0/bin')]
        self.stays = [str(self.bin), str(self.home / '.local/bin'), str(self.home / '.codex/bin'),
                      str(self.home / '.claude/local'), str(self.home / '.claude/plugins-own/bin'),
                      str(self.tmp / 'project/bin'), '', 'node_modules/.bin']
        # each ended folder stands before, between and after the others
        self.path = os.pathsep.join([self.ended[0], *self.stays[:3], self.ended[1],
                                     *self.stays[3:], self.ended[2]])
        self.kept = os.pathsep.join(self.stays)


class SessionFolders(EnvironmentCase):
    def test_each_session_folder_leaves_and_the_others_keep_their_order(self):
        self.assertEqual(hostenv.without_session_folders(self.path, {}), self.kept)
        self.assertEqual(hostenv.without_session_folders(self.path), self.kept)  # os.environ

    def test_the_config_folders_of_each_environment_count(self):
        codex = str(self.tmp / 'cx/tmp/one')
        claude = str(self.tmp / 'cc/plugins/two/bin')
        path = os.pathsep.join([codex, str(self.bin), claude])
        chat, runner = {'CODEX_HOME': str(self.tmp / 'cx')}, {
            'CLAUDE_CONFIG_DIR': str(self.tmp / 'cc')}
        self.assertEqual(hostenv.without_session_folders(path, chat, runner), str(self.bin))
        self.assertEqual(hostenv.without_session_folders(path, {}), path)

    def test_a_linked_config_folder_counts(self):
        real, link = self.tmp / 'real-codex', self.tmp / 'link-codex'
        (real / 'tmp/one').mkdir(parents=True)
        try:
            os.symlink(real, link, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest('this system cannot make a link')
        path = os.pathsep.join([str(real / 'tmp/one'), str(link / 'tmp/one'), str(self.bin)])
        self.assertEqual(hostenv.without_session_folders(path, {'CODEX_HOME': str(link)}),
                         str(self.bin))

    def test_the_clean_environment_keeps_path(self):
        self.assertEqual(hostenv.clean_env({'PATH': self.path})['PATH'], self.path)

    def test_the_launch_environment_applies_the_rule_only_for_a_marked_session(self):
        os.environ['PATH'] = self.path
        record = {'claude_config_dir': 'default', 'codex_home': 'default',
                  'orca_profile': 'default'}
        on, off = sessions.launch_env(record, True), sessions.launch_env(record, False)
        self.assertEqual((on['PATH'], off['PATH']), (self.kept, self.path))
        self.assertEqual(on['AUTOPILOT_STATE_DIR'], str(self.tmp / 'state'))
        self.assertEqual(os.environ['PATH'], self.path)  # the chat keeps its own


class PathMark(EnvironmentCase):
    """The mark in flow.json and session.json, and the PATH of the job that the launch starts.
    The launch is the real one up to the service manager."""

    def setUp(self):
        super().setUp()
        self.direct()
        self.write(self.repo / 'p.md', '### Task 1: a\n- [ ] a\n')
        os.chdir(self.repo)
        os.environ['PATH'] = self.path
        self.state = self.tmp / 'state'
        ok = {'usable': True, 'fallback': None, 'reason': None, 'tool': 'claude'}
        self.patch(common, 'git_root', return_value=str(self.repo))
        self.patch(common, 'run_quiet', return_value=(0, ''))  # no Git process
        self.patch(flows, 'dirty_snapshot', return_value={})
        self.patch(sessions, 'dirty_snapshot', return_value={})
        self.patch(sessions, 'require_tools', return_value='/fake/ralphex')
        self.patch(sessions, 'review_capability',
                   return_value={'execution': ok, 'code_review': ok})
        self.patch(sessions, 'runner_has_plan_review', return_value=True)
        self.job = self.patch(jobs, 'launch_job')
        self.patch(sessions, 'launch_supervisor', side_effect=self.launch)
        self.patch(runcmd, 'plan_checks')
        self.patch(runcmd, 'place_check')
        self.patch(runcmd, 'flow_baseline', return_value=None)
        self.patch(runcmd, 'worktree_plan', return_value={'target': 'p.md', 'plan_rel': 'p.md'})
        self.move = self.patch(runcmd, 'move_to_worktree',
                               return_value={'path': str(self.repo)})
        self.patch(control, 'check_resume')
        self.patch(control, 'check_work')

    def patch(self, target, name, **kwargs):
        patch = mock.patch.object(target, name, **kwargs)
        self.addCleanup(patch.stop)
        return patch.start()

    def launch(self, sdir, repo, flow):
        sessions.start_job(sdir, repo)
        return types.SimpleNamespace(pid=4242, method='popen')

    def call(self, fn, **args):
        """(the last JSON line of a command, the session.json and the PATH of its launch)."""
        self.job.reset_mock()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            fn(argparse.Namespace(**args))
        os.chdir(self.repo)  # run --new-worktree changes the folder
        result = json.loads(out.getvalue().splitlines()[-1])
        if not self.job.called:
            return result, None, None
        sdir = Path(self.job.call_args[0][3])
        return result, common.read_json(sdir / 'session.json'), self.job.call_args[0][4]['PATH']

    def plan(self, flow=None):
        return self.call(sessions.cmd_plan, desc='add caching', step=None, no_context=True,
                         flow=flow, cli_args=[], max_restarts=1)

    def run_plan(self, flow=None, new_worktree=False):
        return self.call(runcmd.cmd_run, plan='p.md', branch=None, worktree_path=None, step=None,
                         force=False, new_worktree=new_worktree, flow=flow, cli_args=[],
                         max_restarts=1)

    def old_session(self, sid=OLD, **meta):
        """An ended session; with no path_rule it is one of an older version."""
        sdir = self.state / 'sessions' / sid
        common.write_json(sdir / 'session.json', {
            'flow': FLOW, 'kind': 'plan', 'target': 'add caching', 'repo': str(self.repo),
            'argv': ['/fake/ralphex', '--plan', 'add caching'], 'cli_args': [],
            'executor': 'claude', 'created': 1, **meta})
        common.write_json(sdir / 'state.json', {'status': 'stopped'})
        return sdir

    def stop_last(self):
        """End the session of the last job, so that its target can start again; its folder."""
        sdir = self.state / 'sessions' / meta_id(self.job)
        common.write_json(sdir / 'state.json', {'status': 'stopped'})
        return sdir

    def flow_file(self, **info):
        common.write_json(self.state / 'flows' / FLOW / 'flow.json', {
            'flow': FLOW, 'kind': 'simple', 'state': 'active', 'steps': {}, **info})

    def assertRule(self, meta, path, on):
        self.assertIs(meta['path_rule'], on)
        self.assertEqual(path, self.kept if on else self.path)

    def test_flow_start_records_the_mark(self):
        out, _, _ = self.call(flowcmd.cmd_flow_start, task='add caching', plan=None,
                              kind='simple', base=None)
        self.assertIs(flows.load_flow(out['flow'])['path_rule'], True)
        _, meta, path = self.plan(out['flow'])
        self.assertRule(meta, path, True)

    def test_new_work_with_no_flow_has_the_rule(self):
        for name, start in (('plan', self.plan), ('run', self.run_plan)):
            with self.subTest(name):
                _, meta, path = start()
                self.assertRule(meta, path, True)

    def test_a_session_of_a_flow_takes_the_mark_of_the_flow(self):
        for info, on in (({}, False), ({'path_rule': False}, False), ({'path_rule': True}, True)):
            with self.subTest(info=info):
                self.flow_file(**info)
                _, meta, path = self.run_plan(FLOW)
                self.assertRule(meta, path, on)
                self.stop_last()

    def test_a_standalone_flow_takes_the_mark_of_its_newest_session(self):
        self.old_session(created=1, path_rule=True)
        self.old_session(NEWER, created=2)
        _, meta, path = self.run_plan(FLOW)
        self.assertRule(meta, path, False)
        self.old_session(NEWER, created=common.now() + 60, path_rule=True)
        self.old_session(created=2)
        _, meta, path = self.plan(FLOW)
        self.assertRule(meta, path, True)

    def test_a_resume_keeps_the_mark_of_its_source(self):
        # the watchdog, the limit recovery and the chat all resume through this command
        for marked in ({}, {'path_rule': True}):
            on = bool(marked)
            with self.subTest(on=on):
                sdir = self.old_session(f'2026120{int(on)}-000000-plan-abcd', **marked)
                _, meta, path = self.call(control.cmd_resume, session=str(sdir))
                self.assertEqual(meta['restore_from'], sdir.name)
                self.assertRule(meta, path, on)
                # the flow got a mark in the meantime: the resume of the new session does not care
                self.flow_file(path_rule=not on)
                _, again, path = self.call(control.cmd_resume, session=str(self.stop_last()))
                self.assertRule(again, path, on)

    def test_a_launch_that_a_kill_stopped_keeps_the_mark_of_its_session(self):
        for marked in ({}, {'path_rule': True}):
            on = bool(marked)
            with self.subTest(on=on):
                sdir = self.old_session(f'2026120{int(on)}-000000-run-abcd', **marked)
                self.job.reset_mock()
                sessions.finish_launch(sdir, common.read_json(sdir / 'session.json'), None)
                self.assertEqual(self.job.call_args[0][4]['PATH'], self.kept if on else self.path)

    def test_a_continued_new_worktree_journal_keeps_its_mark(self):
        for on in (True, False):
            with self.subTest(on=on):
                # the first run stops after its journal began
                self.move.side_effect = journal.OrphanRunning('worktree add still runs')
                with self.assertRaises(SystemExit):
                    self.run_plan(new_worktree=True)
                (record,) = self.state.glob('ops/new-worktree-*.json')
                data = common.read_json(record)
                self.assertIs(data['data']['path_rule'], True)
                if not on:  # a journal that an older version began
                    del data['data']['path_rule']
                    common.write_json(record, data)
                self.move.side_effect = None
                _, meta, path = self.run_plan(new_worktree=True)
                self.assertRule(meta, path, on)


def meta_id(job):
    """The session id of the last job."""
    return Path(job.call_args[0][3]).name


class LoginChecks(GateCase):
    """The login checks look up and start the tools of the environment that they get."""

    def setUp(self):
        super().setUp()
        for name in ('CODEX_HOME', 'AUTOPILOT_CODEX_LOGIN_OK'):
            os.environ.pop(name, None)
        self.runner = self.tmp / 'runner'
        self.files = {name: str(self.program(self.runner / name)) for name in ('claude', 'codex')}
        self.env = {'PATH': str(self.runner), 'CODEX_HOME': str(self.tmp / 'codex-home')}
        self.runs = []
        patch = mock.patch.object(common, 'run_quiet', side_effect=self.run_tool)
        patch.start()
        self.addCleanup(patch.stop)

    def run_tool(self, argv, **kwargs):
        self.runs.append((argv, kwargs.get('env')))
        return 0, '0.150.0' if argv[1] == '--version' else json.dumps({'loggedIn': True})

    def assertRan(self, name, *commands):
        self.assertEqual([os.path.normcase(argv[0]) for argv, _ in self.runs],
                         [os.path.normcase(self.files[name])] * len(commands))
        self.assertEqual([(argv[1:], env) for argv, env in self.runs],
                         [(command, self.env) for command in commands])
        self.runs.clear()

    def test_the_checks_use_the_given_environment(self):
        self.assertEqual(capabilities.claude_status(env=self.env), (True, None))
        self.assertRan('claude', ['auth', 'status', '--json'])
        self.assertEqual(capabilities.codex_status(env=self.env), (True, None))
        self.assertRan('codex', ['--version'], ['login', 'status'])

    def test_a_tool_that_only_the_chat_path_has_is_not_installed(self):
        empty = {'PATH': str(self.tmp / 'empty')}
        self.assertEqual(capabilities.claude_status(env=empty),
                         (False, 'claude is not installed'))
        self.assertEqual(capabilities.codex_status(env=empty), (False, 'codex is not installed'))
        self.assertEqual(capabilities.codex_status(env={}), (False, 'codex is not installed'))
        self.assertEqual(self.runs, [])

    def test_the_codex_provider_comes_from_the_given_codex_home(self):
        self.write(self.tmp / 'codex-home/config.toml', 'model_provider = "gateway"\n')
        self.assertEqual(capabilities.codex_custom_provider(self.env), 'gateway')
        self.assertIsNone(capabilities.codex_custom_provider())
        self.assertEqual(capabilities.codex_status(env=self.env), (True, None))
        self.assertRan('codex', ['--version'])  # a custom provider: no OpenAI login check


class SshChoice(unittest.TestCase):
    def choice(self, environ, configured=''):
        answer = (0, configured) if configured else (1, '')
        with mock.patch.object(common, 'run_quiet', return_value=answer) as run:
            found = remotes.ssh_choice(environ, 'repo')
        return found, run

    def test_the_order_of_git(self):
        every = {'GIT_SSH_COMMAND': 'ssh -i key', 'GIT_SSH': '/opt/plink'}
        found, run = self.choice(every, 'ssh -v')
        self.assertEqual(found, ('ssh -i key', True))
        run.assert_not_called()
        found, run = self.choice({'GIT_SSH': '/opt/plink'}, 'ssh -v')
        self.assertEqual(found, ('ssh -v', True))
        self.assertEqual(run.call_args[1], {'cwd': 'repo', 'env': {'GIT_SSH': '/opt/plink'}})
        self.assertEqual(self.choice({'GIT_SSH': '/opt/plink'})[0], ('/opt/plink', False))
        self.assertEqual(self.choice({})[0], ('ssh', False))

    def test_git_ssh_uses_the_environment_of_the_process(self):
        with mock.patch.dict(os.environ, {'GIT_SSH_COMMAND': 'ssh -i key'}):
            self.assertEqual(remotes.git_ssh(),
                             ['git', '-c', 'alias.autopilot-ssh=!ssh -i key', 'autopilot-ssh'])


if __name__ == '__main__':
    unittest.main()
