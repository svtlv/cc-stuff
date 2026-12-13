"""Story 20: `setup-check`, the final check of setup, and the environment that it shares with the
launch of a run.

Every test uses temporary home, config and state folders and a PATH with placeholder programs.
No test starts a supervisor, a tool, a login check or a network call.
"""
import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import types
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)
from autopilot_driver import (capabilities, cli, common, conductlaunch, control,  # noqa: E402
                              flowcmd, flows, gate, hostenv, ini, jobs, journal, remotes,
                              routecheck, runcmd,
                              plancmd, sessions, setupcheck, templates, toolcheck,
                              tools)
from test_autopilot_gate import EXE, GateCase, KEY, ROUTED, TOKEN, WRAPPER  # noqa: E402

FLOW = 'flow-20261207-120000-abcd'
OLD = '20261207-120000-plan-abcd'
NEWER = '20261207-130000-run-abcd'
REAL_PATH = os.environ.get('PATH', '')  # for the tests with the real Git
ROUTER_DEFAULTS = (ROOT / 'tests/fixtures/agrouter-template.config').read_text(encoding='utf-8')


def decision(skipped=(True, True, False), reason=None):
    """The verbose JSON of one agrouter decision: which of the three stages it skipped."""
    data = {'cli': 'claude', 'model': 'claude-fable-5-2', 'effort': 'low', 'confidence': {
        'stages': [{'level': level, 'choice': 'x', 'skipped': skip}
                   for level, skip in zip(('cli', 'model', 'effort'), skipped)]}}
    if reason:
        data['reason'] = {'code': reason, 'stage': 'effort', 'message': 'it failed'}
    return json.dumps(data, indent=2)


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
                   return_value={'execution': ok, 'code_review': ok, 'codex_executor': ok})
        self.patch(sessions, 'runner_has_plan_review', return_value=True)
        self.job = self.patch(jobs, 'launch_job')
        self.patch(sessions, 'launch_supervisor', side_effect=self.launch)
        # `flow start` starts the conductor (driver_steps is on by default): no process here
        self.patch(conductlaunch, 'start', side_effect=lambda flow, by: {
            'flow': flow, 'by': by, 'method': 'popen', 'pid': None})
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
        return self.call(plancmd.cmd_plan, desc='add caching', step=None, no_context=True,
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


LOGGED_IN = (0, json.dumps({'loggedIn': True}))
LOGGED_OUT = (1, json.dumps({'loggedIn': False}))
UNCHECKED = (1, 'cannot read the keychain')
ASSET = ROOT / 'autopilot/skills/autopilot-setup/assets/codex-agrouter.sh'


REAL_PROBE = toolcheck.probe


class FakeTools(GateCase):
    """No program starts: each version run and each login check gets a fake answer."""

    def setUp(self):
        super().setUp()
        for name in ('CODEX_HOME', 'CLAUDE_CONFIG_DIR', 'AUTOPILOT_CODEX_LOGIN_OK',
                     'CODEX_SANDBOX_NETWORK_DISABLED'):
            os.environ.pop(name, None)  # patch.dict restores them
        self.claude, self.codex_code, self.gh_code = LOGGED_IN, 0, 0
        self.probes = {}   # file name: (starts, versions)
        self.lines = {}    # file name: the line of `--version` (the default is one number)
        self.probed, self.runs = [], []
        self.push, self.pushes = (0, ''), []  # the answer of each dry run; (argv, env, folder)
        self.commit = 0    # the exit code of `git rev-parse HEAD`
        self.git_settings = {}  # key: value of `git config --get`
        self.remote = (None, None, None)
        self.defaults = ROUTER_DEFAULTS  # the template of the router
        self.router = (0, decision(), '')  # the answer of each router decision
        self.routes = []  # (argv, env, folder, the config of the folder)
        self.patch(common, 'git_root', side_effect=lambda *a: str(self.repo))
        self.template = self.patch(templates, 'read_router_template',
                                   side_effect=lambda *a: self.defaults)
        self.patch(routecheck, 'run_router', side_effect=self.route)
        self.patch(common, 'run_quiet', side_effect=self.run_tool)
        self.patch(toolcheck, 'probe', side_effect=self.probe)
        self.patch(tools, 'remote_of', side_effect=lambda repo: self.remote)
        self.patch(setupcheck, 'run_push', side_effect=self.dry_run)
        os.chdir(self.repo)

    def patch(self, target, name, **kwargs):
        patch = mock.patch.object(target, name, **kwargs)
        self.addCleanup(patch.stop)
        return patch.start()

    def dry_run(self, argv, env, folder):
        self.pushes.append((argv, env, folder))
        return self.push

    def route(self, argv, env, folder):
        config = (Path(folder) / '.agrouter/config').read_text(encoding='utf-8')
        self.routes.append((argv, env, folder, config))
        return self.router

    def probe(self, path, host, version_args=None, known=False, own=False):
        self.probed.append((str(path), version_args))
        return self.probes.get(tool_name(path), (True, ['9.9.9']))

    def run_tool(self, argv, **kwargs):
        argv = [str(part) for part in argv]
        self.runs.append((argv, kwargs.get('env')))
        if argv[1:] == ['--version']:
            return 0, self.lines.get(tool_name(argv[0]), '0.150.0')
        if argv[1:] == ['auth', 'status', '--json']:
            return self.claude
        if argv[1:] == ['login', 'status']:
            return self.codex_code, ''
        if argv[1:3] == ['auth', 'status']:  # gh or glab
            return self.gh_code, ''
        if argv[1:2] == ['rev-parse']:
            return self.commit, ''
        if argv[1:3] == ['config', '--get']:
            value = self.git_settings.get(argv[3])
            return (0, value) if value else (1, '')
        return 0, ''


def tool_name(path):
    """The name of a program file, without the ending that Windows needs."""
    name = os.path.basename(str(path))
    return os.path.splitext(name)[0] if name.lower().endswith(('.cmd', '.exe')) else name


class CheckCase(FakeTools):
    def check(self, *argv):
        """(report, {item: row}) of `setup-check`; no output holds a secret."""
        self.probed.clear()
        self.runs.clear()
        self.pushes.clear()
        self.routes.clear()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli.main(['setup-check', *argv])
        self.assertNotIn(KEY, out.getvalue())
        self.assertNotIn('telegram-secret', out.getvalue())
        report = json.loads(out.getvalue())
        for item in report['items']:
            self.assertEqual(sorted(item),
                             ['fix', 'item', 'needed_for', 'ready', 'required', 'text'])
            self.assertTrue(item['text'], item)
            self.assertIn(item['needed_for'], (None, 'epic'))
            self.assertIn(item['ready'], (True, False, None))
            if item['ready'] is False:
                self.assertTrue(item['fix'], item)
        self.assertEqual(report['ready'], not any(
            i['required'] and i['ready'] is False for i in report['items']))
        return report, {item['item']: item for item in report['items']}

    def state(self, items, name):
        return items[name]['required'], items[name]['ready']

    def started(self):
        """The names of the programs that a check started."""
        return sorted({tool_name(path) for path, _ in self.probed}
                      | {tool_name(argv[0]) for argv, _ in self.runs})

    def paths(self):
        return [path for path, _ in self.probed] + [argv[0] for argv, _ in self.runs]


class SetupCheckItems(CheckCase):
    def test_a_ready_repository_without_the_router(self):
        self.direct()
        report, items = self.check()
        self.assertTrue(report['ok'] and report['ready'])
        self.assertEqual(list(items), [
            'ralphex', 'epic_runner', 'git', 'python', 'agent:claude', 'agent:codex',
            'repo_configs', 'notification_settings', 'config_changes'])
        # the epic row is advice (required: False, needed_for: epic), so it is no part of this rule
        self.assertEqual({i['ready'] for i in items.values()
                          if i['required'] or not i['needed_for']}, {True})
        self.assertEqual(self.state(items, 'epic_runner'), (False, True))
        self.assertEqual(items['epic_runner']['needed_for'], 'epic')
        self.assertEqual(report['runner_path'], str(self.bin))
        self.assertEqual(self.state(items, 'agent:claude'), (True, True))
        self.assertEqual(self.state(items, 'agent:codex'), (False, True))  # the second CLI
        self.assertNotIn('agrouter', self.started())

    def test_a_routed_repository_checks_the_router_and_the_key(self):
        self.routed()
        report, items = self.check()
        self.assertTrue(report['ready'])
        self.assertEqual(self.state(items, 'agrouter'), (True, True))
        self.assertEqual(self.state(items, 'classifier_key'), (True, True))
        (self.tmp / 'agrouter/config').unlink()
        self.repo_config('.autopilot/config').unlink()
        self.global_ralphex(f'notify_channels = telegram\nnotify_telegram_token = {TOKEN}\n')
        report, items = self.check()
        self.assertFalse(report['ready'])
        for name in ('classifier_key', 'repo_config:.autopilot/config', 'notify:telegram'):
            self.assertEqual(self.state(items, name), (True, False), name)

    def test_a_tool_that_is_there_and_does_not_start(self):
        self.routed()
        for name, item in (('ralphex.windows', 'ralphex'), ('agrouter', 'agrouter'),
                           ('git', 'git')):
            with self.subTest(tool=name):
                self.probes = {name: (False, None)}
                report, items = self.check()
                self.assertFalse(report['ready'])
                self.assertEqual(self.state(items, item), (True, False))
                self.assertIn('does not start', items[item]['text'])
                self.probes = {name: (None, None)}  # a timeout does not block
                report, items = self.check()
                self.assertTrue(report['ready'])
                self.assertEqual(self.state(items, item), (True, None))

    def test_an_agent_that_does_not_start_has_no_login_check(self):
        self.direct()
        self.probes = {'claude': (False, None), 'codex': (False, None)}
        report, items = self.check()
        self.assertFalse(report['ready'])
        self.assertEqual(self.state(items, 'agent:claude'), (True, False))
        self.assertEqual(self.state(items, 'agent:codex'), (True, False))
        self.assertEqual([a for a, _ in self.runs if tool_name(a[0]) in ('claude', 'codex')], [])
        self.assertEqual({args for path, args in self.probed
                          if tool_name(path) in ('claude', 'codex')}, {'--version'})

    def test_a_tool_that_only_the_chat_path_has_names_its_folder(self):
        self.direct()
        session = self.home / '.claude/plugins/cache/market/tool/1.0/bin'
        self.remove('ralphex.windows', 'claude', 'codex')
        for name in ('ralphex.windows', 'claude', 'dotnet', 'gh'):
            self.program(session / name)
        os.environ['PATH'] = os.pathsep.join([str(self.bin), str(session)])
        self.remote = ('origin', 'github', 'github.com')
        entries = self.write(self.tmp / 'tools.json', json.dumps([{'command': 'dotnet'}]))
        report, items = self.check('--repo-tools', str(entries))
        self.assertEqual(report['runner_path'], str(self.bin))
        self.assertFalse(report['ready'])
        for name in ('ralphex', 'agent:claude', 'repo_tool:dotnet', 'gh'):
            with self.subTest(item=name):
                self.assertIs(items[name]['ready'], False)
                self.assertIn(str(session), items[name]['text'])
                self.assertIn(str(session), items[name]['fix'])
        self.assertEqual(self.paths(), [p for p in self.paths() if str(session) not in p])

    def test_the_tools_of_the_list(self):
        self.direct()
        self.program(self.bin / 'go')
        self.program(self.bin / 'make')
        self.program(self.repo / 'tools/build-tool')
        os.environ['PATH'] = os.pathsep.join([str(self.bin), str(self.repo / 'tools')])
        self.probes = {'go': (True, ['1.20.1']), 'make': (None, None)}
        entries = [{'command': 'go', 'version': '>=1.22'}, {'command': 'make'},
                   {'command': 'build-tool'}, {'command': './gradlew'}, {'command': 'dotnet'}]
        path = self.write(self.tmp / 'tools.json', json.dumps(entries))
        report, items = self.check('--repo-tools', str(path))
        self.assertEqual({name: i['ready'] for name, i in items.items()
                          if name.startswith('repo_tool:')},
                         {'repo_tool:go': False, 'repo_tool:make': None,
                          'repo_tool:build-tool': None, 'repo_tool:./gradlew': None,
                          'repo_tool:dotnet': False})
        self.assertNotIn('build-tool', self.started())
        self.probes['go'] = (True, ['1.23.0'])
        path.write_text(json.dumps(entries[:2]), encoding='utf-8')
        report, items = self.check('--repo-tools', str(path))
        self.assertTrue(report['ready'])
        self.assertIs(items['repo_tool:go']['ready'], True)

    def test_gh_is_optional(self):
        self.direct()
        self.remote = ('origin', 'github', 'github.com')
        for code, found, ready in ((0, True, True), (1, True, False), (0, False, False)):
            with self.subTest(code=code, found=found):
                self.gh_code = code
                if found:
                    self.program(self.bin / 'gh')
                else:
                    self.remove('gh')
                report, items = self.check()
                self.assertTrue(report['ready'])
                self.assertEqual(self.state(items, 'gh'), (False, ready))

    def test_the_logins_run_in_the_environment_of_a_run(self):
        self.direct()
        os.environ.update(CLAUDECODE='1', CLAUDE_CODE_SESSION_ID='chat')
        self.check()
        logins = [env for argv, env in self.runs if argv[-1] in ('--json', 'status')]
        self.assertEqual(len(logins), 2)
        for env in logins:
            self.assertEqual(env['PATH'], str(self.bin))
            self.assertNotIn('CLAUDECODE', env)
            self.assertNotIn('CLAUDE_CODE_SESSION_ID', env)


PASSWORD = "fatal: could not read Username for 'https://github.com': terminal prompts disabled"
DENIED = 'git@github.com: Permission denied (publickey).\nfatal: Could not read from remote'
# (answer of Git, a part of the fix)
REFUSED_LOGINS = (
    (PASSWORD, 'gh auth setup-git'),
    ('fatal: unable to get password from user', 'gh auth setup-git'),  # Git 2.47 or newer
    ('fatal: Cannot prompt because user interaction has been disabled.', 'gh auth setup-git'),
    ("remote: Invalid username or token.\nfatal: Authentication failed for 'x'", 'gh auth login'),
    ('fatal: unable to access: The requested URL returned error: 401', 'git push --dry-run origin'),
    (DENIED, 'ssh-add'),
    ('Host key verification failed.\nfatal: Could not read from remote', 'fingerprint'),
    ('ERROR: Repository not found.\nfatal: Could not read from remote', 'git remote -v'),
    ("remote: Repository not found.\nfatal: repository 'x' not found", 'git remote -v'),
)
READ_ONLY_ANSWERS = (
    'fatal: unable to access: The requested URL returned error: 403',
    'remote: Permission to owner/repo.git denied to someone.\nfatal: unable to access',
    'ERROR: Permission to owner/repo.git denied to deploy key',
    'ERROR: The key you are authenticating with has been marked as read only.',
    'remote: You are not allowed to push code to this project.',
    'remote: You are not allowed to upload code for this project.',
    'remote: This deploy key does not have write access to this project.',
)
UNKNOWN_ANSWERS = (
    (128, 'fatal: unable to access: Could not resolve host: github.com'),
    (128, 'ssh: connect to host github.com port 22: Operation timed out\n'
          'fatal: Could not read from remote repository.'),
    (1, 'something new'),
    (None, ''),  # a timeout
)


class EpicRunnerRow(CheckCase):
    """The row `epic_runner`: advice for an epic that never changes `ready`.

    The fence sets AUTOPILOT_DESIGN=1, so each test here removes it (the environment of a
    test is restored at its end).
    """

    def setUp(self):
        super().setUp()
        self.direct()
        os.environ.pop('AUTOPILOT_DESIGN', None)

    def runner(self, version):
        """The real probe keeps only the number of a version line (1.7.0 of v1.7.0-windows.8): the
        row must read the full line, which `--version` prints and the version record holds."""
        number = toolcheck.VERSION_RE.search(version)
        self.probes = {'ralphex.windows': (True, [number.group() if number else None])}
        self.lines = {'ralphex.windows': version}
        return self.check()

    def test_an_old_runner_opens_a_row_that_is_no_required_item(self):
        report, items = self.runner('ralphex v1.7.0-windows.6')
        row = items['epic_runner']
        self.assertEqual((row['required'], row['ready'], row['needed_for']), (False, False, 'epic'))
        self.assertIn('older than v1.7.0-windows.7', row['text'])
        self.assertIn('needed for an epic', row['text'])
        self.assertIn(gate.SETUP, row['fix'])
        self.assertTrue(report['ready'])  # the setup is ready for new work that is no epic
        self.assertEqual(self.state(items, 'ralphex'), (True, True))

    def test_a_runner_with_the_design_step_has_a_ready_row(self):
        for version in ('ralphex v1.7.0-windows.7', 'v1.7.0-windows.8', 'v1.8.0'):
            with self.subTest(version=version):
                report, items = self.runner(version)
                row = items['epic_runner']
                self.assertEqual((row['required'], row['ready'], row['needed_for'], row['fix']),
                                 (False, True, 'epic', None))
                self.assertIn('needed for an epic', row['text'])
                self.assertTrue(report['ready'])

    def test_an_unknown_version_and_no_runner_are_none(self):
        report, items = self.runner('dev build')
        self.assertIsNone(items['epic_runner']['ready'])
        self.assertIsNone(items['epic_runner']['fix'])
        self.assertIn('needed for an epic', items['epic_runner']['text'])
        self.assertTrue(report['ready'])
        self.probes = {}
        self.remove('ralphex.windows')
        report, items = self.check()
        self.assertEqual(self.state(items, 'ralphex'), (True, False))
        self.assertEqual(self.state(items, 'epic_runner'), (False, None))
        self.assertFalse(report['ready'])  # the missing runner, not the epic row

    def test_the_row_uses_the_probe_of_the_runner_and_starts_nothing_more(self):
        self.runner('ralphex v1.7.0-windows.6')
        runner = [args for path, args in self.probed if tool_name(path) == 'ralphex.windows']
        self.assertEqual(len(runner), 1)
        # the one run of `--version` is the one that read_again makes for the version record
        started = [argv for argv, _ in self.runs if tool_name(argv[0]) == 'ralphex.windows']
        self.assertEqual([argv[1:] for argv in started], [['--version']])

    def test_a_runner_that_is_there_but_does_not_start_has_no_version_to_judge(self):
        for starts in (False, None):
            with self.subTest(starts=starts):
                self.probes = {'ralphex.windows': (starts, None)}
                self.lines = {'ralphex.windows': 'ralphex v1.7.0-windows.6'}
                report, items = self.check()
                self.assertEqual(self.state(items, 'ralphex'), (True, starts))
                self.assertEqual(self.state(items, 'epic_runner'), (False, None))
                self.assertIsNone(items['epic_runner']['fix'])  # no advice to upgrade
                self.assertIs(report['ready'], starts is None)  # the `ralphex` row decides
                self.assertEqual([a for a, _ in self.runs
                                  if tool_name(a[0]) == 'ralphex.windows'], [])  # never started

    def test_the_override_decides_before_the_version(self):
        for override, version, expected in (('1', 'v1.7.0-windows.6', True),
                                            ('0', 'v1.7.0-windows.7', False)):
            with self.subTest(override=override), \
                    mock.patch.dict(os.environ, {'AUTOPILOT_DESIGN': override}):
                report, items = self.runner(version)
                self.assertEqual(self.state(items, 'epic_runner'), (False, expected))
                self.assertTrue(report['ready'])

    def test_only_the_epic_row_has_needed_for(self):
        report, items = self.runner('v1.7.0-windows.6')
        self.assertEqual([name for name, row in items.items() if row['needed_for']],
                         ['epic_runner'])


class PushCheck(CheckCase):
    def setUp(self):
        super().setUp()
        self.direct()
        self.program(self.bin / 'gh')
        self.remote = ('origin', 'github', 'github.com')

    def rows(self, items):
        return self.state(items, 'git_login'), self.state(items, 'git_push')

    def test_a_dry_run_that_passes(self):
        report, items = self.check()
        self.assertTrue(report['ready'])
        self.assertEqual(self.rows(items), ((True, True), (False, None)))
        self.assertIn('push access not verified', items['git_push']['text'])
        ((argv, _, folder),) = self.pushes
        self.assertEqual(tool_name(argv[0]), 'git')
        self.assertEqual(os.path.dirname(argv[0]), str(self.bin))
        self.assertEqual(argv[1:-1], [
            '-c', 'credential.interactive=false', 'push', '--dry-run', '--no-verify',
            '--no-signed', '--no-follow-tags', '--recurse-submodules=no', '--porcelain',
            'origin'])
        self.assertRegex(argv[-1], r'^HEAD:refs/heads/autopilot-setup-check-[0-9a-f]{8}$')
        self.assertEqual(folder, str(self.repo))

    def test_a_login_that_does_not_work_is_required(self):
        for answer, fix in REFUSED_LOGINS:
            with self.subTest(answer=answer):
                self.push = (128, answer)
                report, items = self.check()
                self.assertFalse(report['ready'])
                self.assertEqual(self.rows(items), ((True, False), (False, None)))
                self.assertIn(fix, items['git_login']['fix'])
                self.assertIn('origin', items['git_login']['text'])

    def test_the_fix_of_a_password_follows_the_host(self):
        self.push = (128, PASSWORD)
        for service, fix in (('gitlab', 'glab auth login'), (None, 'credential.helper')):
            with self.subTest(service=service):
                self.remote = ('origin', service, 'example.com')
                _, items = self.check()
                self.assertIn(fix, items['git_login']['fix'])

    def test_a_refused_push_right_is_optional(self):
        for answer in READ_ONLY_ANSWERS:
            with self.subTest(answer=answer):
                self.push = (128, answer)
                report, items = self.check()
                self.assertTrue(report['ready'])
                self.assertEqual(self.rows(items), ((True, True), (False, False)))

    def test_a_read_only_remote_names_the_epic_and_the_access(self):
        self.push = (128, READ_ONLY_ANSWERS[0])
        _, items = self.check()
        for part in ('commits local', 'design start', 'epic/<slug>'):
            self.assertIn(part, items['git_push']['text'])
        self.assertIn('write access', items['git_push']['fix'])

    def test_an_answer_that_shows_nothing_does_not_block(self):
        for answer in UNKNOWN_ANSWERS:
            with self.subTest(answer=answer):
                self.push = answer
                report, items = self.check()
                self.assertTrue(report['ready'])
                self.assertEqual(self.rows(items), ((True, None), (False, None)))

    def test_a_sandbox_with_no_network_cannot_check_the_login(self):
        os.environ['CODEX_SANDBOX_NETWORK_DISABLED'] = '1'
        self.push = (128, PASSWORD)
        _, items = self.check()
        self.assertEqual(self.rows(items), ((True, None), (False, None)))

    def test_no_remote_no_commit_or_no_git_skips_the_check(self):
        for case in ('remote', 'commit', 'git'):
            with self.subTest(missing=case):
                self.remote = (None, None, None) if case == 'remote' \
                    else ('origin', 'github', 'github.com')
                self.commit = 1 if case == 'commit' else 0
                if case == 'git':
                    self.remove('git')
                _, items = self.check()
                self.assertEqual([n for n in items if n.startswith('git_')], [])
                self.assertEqual(self.pushes, [])

    def test_no_source_can_ask_for_a_password(self):
        os.environ.update(GIT_ASKPASS='/opt/askpass', GIT_TERMINAL_PROMPT='1',
                          SSH_ASKPASS_REQUIRE='force', GCM_INTERACTIVE='always', CLAUDECODE='1')
        self.check()
        ((argv, env, _),) = self.pushes
        expected = {
            'GIT_TERMINAL_PROMPT': '0', 'GIT_ASKPASS': '', 'SSH_ASKPASS_REQUIRE': 'never',
            'GCM_INTERACTIVE': 'never', 'LC_ALL': 'C', 'PATH': str(self.bin),
            'GIT_SSH_COMMAND': 'ssh -o BatchMode=yes -o ConnectTimeout=8'}
        self.assertEqual({name: env[name] for name in expected}, expected)
        self.assertIn('credential.interactive=false', argv)
        self.assertNotIn('CLAUDECODE', env)  # the environment of a run

    def test_the_ssh_command_of_the_user_stays(self):
        options = '-o BatchMode=yes -o ConnectTimeout=8'
        tortoise = '"C:/Program Files/TortoiseGit/TortoisePlink.exe"'
        cases = (
            ({'GIT_SSH_COMMAND': 'ssh -i key'}, {}, f'ssh -i key {options}'),
            ({}, {'core.sshCommand': 'ssh -F cfg'}, f'ssh -F cfg {options}'),
            ({'GIT_SSH': '/opt/my tools/ssh'}, {}, f"'/opt/my tools/ssh' {options}"),
            ({'GIT_SSH': '/opt/putty/plink'}, {}, '/opt/putty/plink -batch'),
            ({'GIT_SSH_COMMAND': tortoise}, {}, f'{tortoise} -batch'),
            ({'GIT_SSH': '/opt/wrap'}, {'ssh.variant': 'plink'}, '/opt/wrap -batch'),
            ({'GIT_SSH': '/opt/wrap', 'GIT_SSH_VARIANT': 'simple'}, {}, '/opt/wrap'),
        )
        for environ, settings, command in cases:
            with self.subTest(command=command), mock.patch.dict(os.environ, environ):
                self.git_settings = settings
                self.check()
                self.assertEqual(self.pushes[0][1]['GIT_SSH_COMMAND'], command)

    def test_no_url_or_password_in_the_output(self):
        url = 'https://someone:hunter2@github.com/owner/repo.git'
        for answer in (f"fatal: Authentication failed for '{url}'",
                       f'remote: Permission to owner/repo.git denied.\nTo {url}',
                       f'fatal: unable to access {url}'):
            with self.subTest(answer=answer):
                self.push = (128, answer)
                report, _ = self.check()
                for part in ('hunter2', 'someone', 'owner/repo'):
                    self.assertNotIn(part, json.dumps(report))


class PushProcess(GateCase):
    """The process of the dry run, with a Python script in the place of Git."""

    def test_no_stdin_and_a_session_of_its_own(self):
        with mock.patch.object(subprocess, 'Popen') as popen:
            popen.return_value.wait.return_value = 0
            self.assertEqual(setupcheck.run_push(['git'], {}, str(self.repo)), (0, ''))
        kwargs = popen.call_args[1]
        self.assertIs(kwargs['stdin'], subprocess.DEVNULL)
        self.assertIs(kwargs['start_new_session'], not common.WINDOWS)
        popen.return_value.wait.assert_called_once_with(timeout=15)

    def test_a_program_that_cannot_start(self):
        missing = str(self.tmp / 'no-git')
        self.assertEqual(setupcheck.run_push([missing], {}, str(self.repo)), (None, ''))

    def test_a_timeout_ends_the_whole_tree(self):
        record = self.tmp / 'child.pid'
        script = ('import pathlib, subprocess, sys, time\n'
                  'sleep = [sys.executable, "-c", "import time; time.sleep(60)"]\n'
                  'pathlib.Path(sys.argv[1]).write_text(str(subprocess.Popen(sleep).pid))\n'
                  'time.sleep(60)\n')
        env = {**os.environ, 'PATH': REAL_PATH}
        with mock.patch.object(setupcheck, 'PUSH_TIMEOUT_S', 3):
            found = setupcheck.run_push([sys.executable, '-c', script, str(record)], env,
                                        str(self.repo))
        self.assertEqual(found, (None, ''))
        child = int(record.read_text())
        deadline = time.time() + 10
        while common.pid_alive(child) and time.time() < deadline:
            time.sleep(0.05)
        self.assertFalse(common.pid_alive(child))


@unittest.skipUnless(shutil.which('git'), 'needs Git')
class RealRemote(GateCase):
    """One real push dry run to a local bare repository."""

    def setUp(self):
        super().setUp()
        for name in [name for name in os.environ if name.startswith('GIT_')]:
            del os.environ[name]  # patch.dict restores them
        os.environ.update(PATH=REAL_PATH, GIT_CONFIG_NOSYSTEM='1',
                          GIT_CONFIG_GLOBAL=str(self.tmp / 'gitconfig'),
                          XDG_CONFIG_HOME=str(self.tmp / 'xdg'))
        self.bare = self.tmp / 'remote.git'
        self.git('init', '--quiet', '--bare', str(self.bare))
        self.git('init', '--quiet', str(self.repo))
        self.git('-C', str(self.repo), 'remote', 'add', 'origin', str(self.bare))

    def git(self, *argv):
        return subprocess.run(['git', *argv], check=True, capture_output=True, text=True).stdout

    def rows(self):
        repo = str(self.repo)
        host = tools.machine(repo, dict(os.environ))
        return {r['item']: (r['required'], r['ready'])
                for r in setupcheck.push_rows(repo, tools.remote_of(repo), host, False)}

    def test_the_login_is_ready_and_the_remote_does_not_change(self):
        self.assertEqual(self.rows(), {})  # no commit yet
        self.git('-C', str(self.repo), '-c', 'user.name=t', '-c', 'user.email=t@example.com',
                 'commit', '--quiet', '--allow-empty', '-m', 'one')
        self.assertEqual(self.rows(), {'git_login': (True, True), 'git_push': (False, None)})
        self.assertEqual(self.git('-C', str(self.bare), 'for-each-ref'), '')


class SetupCheckAgents(CheckCase):
    def agents(self, items):
        return {name: self.state(items, f'agent:{name}') for name in ('claude', 'codex')}

    def test_a_logged_out_claude_with_the_codex_fallback(self):
        self.direct()
        self.claude = LOGGED_OUT
        report, items = self.check()
        self.assertTrue(report['ready'])
        self.assertEqual(self.agents(items), {'claude': (False, False), 'codex': (True, True)})
        self.assertIn('runs use the Codex executor', items['agent:claude']['text'])
        self.assertEqual(items['agent:claude']['fix'], 'run: claude auth login')

    def test_with_no_usable_agent_both_are_required(self):
        self.claude = LOGGED_OUT
        for name, text, code in (('logged out', '', 1),
                                 ('blocked', 'codex_sandbox = read-only\n', 0)):
            with self.subTest(codex=name):
                self.direct(text)
                self.codex_code = code
                report, items = self.check()
                self.assertFalse(report['ready'])
                self.assertEqual(self.agents(items),
                                 {'claude': (True, False), 'codex': (True, False)})

    def test_a_state_that_the_driver_cannot_check_does_not_block(self):
        self.direct()
        self.codex_code = 1
        self.claude = UNCHECKED
        report, items = self.check()
        self.assertTrue(report['ready'])
        self.assertEqual(self.agents(items), {'claude': (True, None), 'codex': (False, False)})
        self.claude = LOGGED_OUT
        os.environ['CODEX_SANDBOX_NETWORK_DISABLED'] = '1'  # no network: nothing to tell
        report, items = self.check()
        self.assertTrue(report['ready'])
        self.assertEqual(self.agents(items)['claude'], (True, None))

    def test_the_codex_executor(self):
        self.direct('executor = codex\n')
        report, items = self.check()
        self.assertEqual(self.agents(items), {'claude': (False, True), 'codex': (True, True)})
        self.codex_code = 1
        report, items = self.check()
        self.assertFalse(report['ready'])
        self.assertEqual(self.agents(items), {'claude': (False, True), 'codex': (True, False)})
        self.assertEqual(items['agent:codex']['fix'], 'run: codex login')


    def test_an_agent_that_is_only_in_the_repository_never_starts(self):
        self.direct()
        self.remove('claude', 'codex')
        for name in ('claude', 'codex'):
            self.program(self.repo / 'bin' / name)
        os.environ['PATH'] = os.pathsep.join([str(self.repo / 'bin'), str(self.bin)])
        report, items = self.check()
        for name in ('claude', 'codex'):
            self.assertIsNone(items[f'agent:{name}']['ready'], name)
            self.assertIn('only inside the repository', items[f'agent:{name}']['text'])
        self.assertTrue(report['ready'])
        self.assertEqual([p for p in self.paths() if p.startswith(str(self.repo))], [])

    def test_an_executor_value_that_ralphex_refuses_still_gives_a_report(self):
        for value, executor in (('"codex"', 'codex'), ('foo', 'claude')):
            with self.subTest(value=value):
                self.direct(f'executor = {value}\n')
                report, items = self.check()
                self.assertTrue(report['ready'], report)
                self.assertIs(items[f'agent:{executor}']['required'], True)

    def test_outside_a_repository_no_repository_item_shows(self):
        self.set_key()
        self.patch(common, 'git_root', return_value=None)
        os.chdir(self.home)
        report, items = self.check()
        self.assertTrue(report['ready'], report)
        self.assertIn('agrouter', items)
        self.assertNotIn('repo_configs', items)
        self.assertNotIn('git_login', items)

    def test_an_old_python_blocks(self):
        self.direct()
        self.patch(tools, 'python_version', return_value='3.8.10')
        report, items = self.check()
        self.assertFalse(report['ready'])
        self.assertEqual((self.state(items, 'python'), items['python']['text']),
                         ((True, False), 'Python 3.8.10 is older than 3.9'))


class SelectedCommands(CheckCase):
    """The commands that the launcher selects count, not any copy on PATH."""

    def setUp(self):
        super().setUp()
        self.codex_code = 1  # no fallback: the executor alone decides
        self.own = self.tmp / 'own'

    def own_program(self, name):
        return self.program(self.own / name).as_posix()

    def test_the_runner_of_autopilot_cli(self):
        self.direct()
        broken = self.own_program('my-runner')
        for value, probe in (('/nowhere/my-runner', (True, ['1.0.0'])), (broken, (False, None))):
            with self.subTest(value=value):
                os.environ['AUTOPILOT_CLI'] = value
                self.probes = {'my-runner': probe}
                report, items = self.check()
                self.assertEqual(self.state(items, 'ralphex'), (True, False))
                self.assertNotIn('ralphex.windows', self.started())
        self.probes = {}
        self.assertTrue(self.check()[0]['ready'])
        self.assertIn('my-runner', self.started())

    def test_the_configured_executor_command(self):
        for name, key in (('claude', ''), ('codex', 'executor = codex\n')):
            for case in ('missing', 'broken', 'good'):
                with self.subTest(executor=name, case=case):
                    command = f'{(self.own / "my-agent").as_posix()}{EXE}'
                    self.global_ralphex(f'{name}_command = {command}\n')
                    self.direct(key)
                    if case != 'missing':
                        self.own_program('my-agent')
                    self.probes = {'my-agent': (case != 'broken', None)}
                    report, items = self.check()
                    ready = None if case == 'good' else False  # no login check of this command
                    self.assertEqual(self.state(items, f'agent:{name}'), (True, ready))
                    self.assertEqual(report['ready'], case == 'good')
                    (self.own / f'my-agent{EXE}').unlink(missing_ok=True)

    def test_a_command_of_the_user_that_refuses_the_version_argument_does_not_block(self):
        command = f'{(self.own / "my-agent").as_posix()}{EXE}'
        self.own_program('my-agent')
        self.global_ralphex(f'claude_command = {command}\n')
        self.direct()
        self.patch(toolcheck, 'probe', new=REAL_PROBE)  # only the version run is a fake
        for code, ready in ((1, None), (127, False)):
            with self.subTest(code=code):
                self.patch(toolcheck, 'run_version', new=lambda path, arg, host, code=code:
                           (code if tool_name(path) == 'my-agent' else 0, '9.9.9\n', ''))
                report, items = self.check()
                self.assertEqual(self.state(items, 'agent:claude'), (True, ready))
                self.assertEqual(report['ready'], ready is None)

    def test_no_command_of_a_repository_file_starts(self):
        self.program(self.repo / 'tools/my-agent')
        self.program(self.bin / 'my-agent')
        in_repo = f'tools/my-agent{EXE}'
        for text, item in ((f'claude_command = {in_repo}\n', 'agent:claude'),
                           ('claude_command = my-agent\n', 'agent:claude'),
                           ('claude_command: my-agent\n', 'agent:claude'),
                           (f'[DEFAULT]\nclaude_command = "{in_repo}"\n', 'agent:claude'),
                           (f'executor = codex\ncodex_command = {in_repo}\n', 'agent:codex'),
                           ('executor = codex\ncodex_command = my-agent\n', 'agent:codex')):
            with self.subTest(config=text):
                self.direct(text)
                report, items = self.check()
                self.assertEqual(self.state(items, item), (True, None))
                self.assertNotIn('my-agent', self.started())

    def test_a_flag_that_points_into_the_repository_starts_nothing(self):
        self.direct()
        self.program(self.repo / 'tools/my-agent')
        report, items = self.check('--', f'--claude-command=tools/my-agent{EXE}')
        self.assertEqual(self.state(items, 'agent:claude'), (True, None))
        self.assertNotIn('my-agent', self.started())

    def test_a_script_of_the_user_that_names_the_router_never_starts(self):
        script = self.write(self.own / 'routed.cmd', 'agrouter exec claude %*\n')
        script.chmod(0o755)
        self.global_ralphex(f'claude_command = {script.as_posix()}\n')
        self.direct()
        report, items = self.check()
        self.assertEqual(self.state(items, 'agent:claude'), (True, None))
        self.assertNotIn(script.as_posix(), self.paths())

    def test_a_secret_in_a_command_is_not_shown(self):
        self.global_ralphex(f'claude_command = no-claude --api-key={KEY}\n')
        self.direct()
        report, items = self.check()  # check() looks for the key
        self.assertEqual(self.state(items, 'agent:claude'), (True, False))

    def test_the_shipped_wrapper_never_starts(self):
        wrapper = self.write(self.repo / WRAPPER, ASSET.read_text(encoding='utf-8'))
        wrapper.chmod(0o755)
        for executor in ('claude', 'codex'):
            with self.subTest(executor=executor):
                self.routed(f'codex_command = {WRAPPER}\nexecutor = {executor}\n')
                self.codex_code = 0
                report, items = self.check()
                self.assertTrue(report['ready'], items)
                self.assertIs(items['agent:codex']['ready'], True)
                self.assertLessEqual({'agrouter', 'codex'}, set(self.started()))
                self.assertNotIn('codex-agrouter.sh', self.started())
                self.assertEqual([argv for argv, _ in self.runs if 'exec' in argv], [])
                self.assertNotIn('exec', [args for _, args in self.probed])

    @unittest.skipIf(os.name == 'nt', 'Windows has no mode for a program')
    def test_a_wrapper_that_cannot_start(self):
        self.write(self.repo / WRAPPER, ASSET.read_text(encoding='utf-8')).chmod(0o644)
        self.routed(f'codex_command = {WRAPPER}\nexecutor = codex\n')
        self.codex_code = 0
        report, items = self.check()
        self.assertEqual(self.state(items, 'agent:codex'), (True, False))
        self.assertIn('not executable', items['agent:codex']['text'])


class ConfigDirInTheRepository(CheckCase):
    def test_its_command_never_starts(self):
        self.direct()
        self.program(self.bin / 'my-agent')
        self.write(self.repo / 'ci/config', 'claude_command = my-agent\n')
        _, items = self.check('--', '--config-dir', 'ci')
        self.assertNotIn('my-agent', self.started())
        self.assertIsNone(items['agent:claude']['ready'])
        # the same file outside the repository is a file of the user: its command starts
        self.write(self.tmp / 'mine/config', 'claude_command = my-agent\n')
        self.check('--', '--config-dir', str(self.tmp / 'mine'))
        self.assertIn('my-agent', self.started())


class RunnerFlags(CheckCase):
    def test_codex_changes_the_commands_the_logins_and_the_router(self):
        self.routed()
        self.claude = LOGGED_OUT
        report, items = self.check()
        self.assertIn('agrouter', items)
        report, items = self.check('--', '--codex')
        self.assertTrue(report['ready'])
        self.assertEqual(self.state(items, 'agent:codex'), (True, True))
        self.assertEqual(self.state(items, 'agent:claude'), (False, False))
        self.assertNotIn('agrouter', items)  # claude_command starts nothing now
        self.assertNotIn('classifier_key', items)

    def test_config_dir_replaces_the_global_folder(self):
        self.direct()
        self.program(self.tmp / 'own/my-agent')
        other = self.tmp / 'other'
        agent = f'{(self.tmp / "own/my-agent").as_posix()}{EXE}'
        for form in (['--config-dir', str(other)], [f'--config-dir={other}']):
            with self.subTest(form=form[0]):
                self.write(other / 'config', ROUTED + 'notify_timeout_ms = soon\n')
                report, items = self.check('--', *form)
                self.assertIn('agrouter', items)
                self.assertIn('classifier_key', items)
                self.assertIn('notify:notify_timeout_ms', items)
                self.write(other / 'config', f'claude_command = {agent}\n')
                report, items = self.check('--', *form)
                self.assertEqual(self.state(items, 'agent:claude'), (True, None))
                self.assertIn('my-agent', self.started())
                self.assertEqual([a for a, _ in self.runs if a[1:3] == ['auth', 'status']], [])
        report, items = self.check()
        self.assertNotIn('agrouter', items)
        self.assertNotIn('my-agent', self.started())

    def test_claude_command_in_both_forms(self):
        self.direct()
        self.set_key()
        agent = f'{self.program(self.tmp / "own/my-agent").as_posix()}'
        for form in (lambda v: ['--claude-command', v], lambda v: [f'--claude-command={v}']):
            with self.subTest(form=form('x')):
                report, items = self.check('--', *form(agent))
                self.assertEqual(self.state(items, 'agent:claude'), (True, None))
                self.assertIn('my-agent', self.started())
                self.assertEqual([a for a, _ in self.runs if a[1:3] == ['auth', 'status']], [])
                report, items = self.check('--', *form('agrouter'))
                self.assertEqual(self.state(items, 'agrouter'), (True, True))
                self.assertEqual(self.state(items, 'classifier_key'), (True, True))
                self.assertEqual(self.state(items, 'agent:claude'), (True, True))

    def test_the_gate_reads_the_same_effective_config(self):
        self.direct()
        other = self.tmp / 'other'
        self.write(other / 'config', 'claude_command = no-such-claude\n')
        self.remove('codex')
        self.assertEqual(gate.required_items(str(self.repo)), [])
        for flags in (['--config-dir', str(other)], ['--claude-command=no-such-claude'],
                      ['--claude-command', 'no-such-claude']):
            with self.subTest(flags=flags[0]):
                found = gate.required_items(str(self.repo), cli_args=flags)
                self.assertEqual([i['item'] for i in found], ['agent'])


def debug_status(status):
    """The line of AGROUTER_DEBUG=1 for an error status, with the body of the answer."""
    return ('agrouter debug: eligible: 5 option(s) on claude\n'
            f'agrouter debug: classifier failed: effort stage: route request: classifier: HTTP '
            f'{status}: {{"detail": "stderr-marker classifier: HTTP 403"}}; running claude\n')


# (name, answer of the router, ready, parts of the text)
ROUTER_ANSWERS = (
    ('success', (0, decision(), 'agrouter debug: stderr-marker'), True, ('typesafe',)),
    ('401', (0, decision(reason='classifier_unauthorized'), debug_status(401)), False,
     ('refused', 'classifier_unauthorized', 'HTTP 401')),
    ('403', (0, decision(reason='classifier_api_error'), debug_status(403)), False,
     ('refused', 'classifier_api_error', 'HTTP 403')),
    ('no key', (0, decision(reason='classifier_no_key'), ''), False,
     ('no classifier API key', 'classifier_no_key')),
    ('config error', (2, '', 'agrouter: config: [agrouter] stderr-marker: unknown key\n'), False,
     ('error in its config',)),
    ('network', (0, decision(reason='classifier_transport_error'),
                 'agrouter debug: classifier failed: stderr-marker: dial tcp\n'), None,
     ('classifier_transport_error', 'not show that the key is refused')),
    ('classifier timeout', (0, decision(reason='classifier_timeout'), ''), None,
     ('classifier_timeout',)),
    ('service failure', (0, decision(reason='classifier_api_error'), debug_status(500)), None,
     ('HTTP 500',)),
    ('overload', (0, decision(reason='classifier_api_error'), debug_status(429)), None,
     ('HTTP 429',)),
    ('no answer in time', (None, '', ''), None, ('no router decision',)),
    ('another failure', (2, '', 'agrouter: stderr-marker\n'), None, ('no router decision',)),
    ('no JSON', (0, 'stderr-marker', ''), None, ('no router decision',)),
    ('no classifier request', (0, decision((True, True, True)), ''), None, ('asked the classifier '
                                                                         'nothing',)),
    ('two asked stages', (0, decision((True, False, False)), ''), None, ('no router decision',)),
    ('no stages', (0, '{"cli": "claude"}', ''), None, ('no router decision',)),
    ('odd reason code', (0, decision(reason='stderr-marker text'), ''), None,
     ('no router decision',)),
)


class RouterDecision(CheckCase):
    def setUp(self):
        super().setUp()
        self.routed()

    def decide(self, *argv):
        """(report, the router_decision row) of `setup-check --routing`."""
        report, items = self.check('--routing', *argv)
        self.assertNotIn('stderr-marker', json.dumps(report))
        return report, items.get('router_decision')

    def sent(self):
        """[(section, key, value)] of the config of the one run."""
        ((_, _, _, config),) = self.routes
        return list(ini.ini_active(config))

    def enabled(self, cli):
        """The models of cli that the config of the run leaves on, with the global config."""
        ((_, _, _, config),) = self.routes
        path = self.write(self.tmp / 'sent.config', config)
        settings = capabilities.router_settings(self.defaults, [self.tmp / 'agrouter/config', path])
        return [values for name, values in settings.items() if name.startswith('model.')
                and values.get('cli') == cli and not ini.is_false(values.get('enabled'))]

    def test_each_answer(self):
        for name, answer, ready, parts in ROUTER_ANSWERS:
            with self.subTest(name):
                self.router = answer
                report, row = self.decide()
                self.assertEqual((row['required'], row['ready']), (True, ready))
                self.assertIs(report['ready'], ready is not False)
                for part in parts:
                    self.assertIn(part, row['text'])
                self.assertEqual(len(self.routes), 1)

    def test_a_refused_key_names_where_the_key_comes_from(self):
        self.router = ROUTER_ANSWERS[1][1]
        _, row = self.decide()
        self.assertIn('[classifier.typesafe]', row['fix'])
        self.assertIn(str(self.tmp / 'agrouter/config'), row['fix'])
        os.environ['AGROUTER_CLASSIFIER_API_KEY'] = 'sk-env-secret'
        report, row = self.decide()
        self.assertIn('AGROUTER_CLASSIFIER_API_KEY', row['fix'])
        self.assertNotIn('sk-env-secret', json.dumps(report))
        self.assertEqual(self.routes[0][1]['AGROUTER_CLASSIFIER_API_KEY'], 'sk-env-secret')

    def test_a_router_config_that_cannot_be_read_gives_no_decision_and_no_value(self):
        (self.tmp / 'agrouter/config').write_bytes(
            b'[classifier.typesafe]\napi_key = sk-hidden-\xff\n')
        report, row = self.decide()
        self.assertEqual((row['ready'], row['text']),
                         (None, 'no router decision: autopilot cannot read or write a router '
                                'config'))
        self.assertNotIn('sk-hidden', json.dumps(report))
        self.assertEqual(self.routes, [])

    def test_without_the_flag_no_router_process_starts(self):
        report, items = self.check()
        self.assertNotIn('router_decision', items)
        self.assertEqual(self.routes, [])
        self.template.assert_not_called()
        # the one run of the router reads its version, which sends no request
        self.assertEqual([a[1:] for a, _ in self.runs if tool_name(a[0]) == 'agrouter'],
                         [['--version']])

    def test_no_decision_without_the_router_or_a_key(self):
        (self.tmp / 'agrouter/config').unlink()
        report, items = self.check('--routing')
        self.assertNotIn('router_decision', items)
        self.assertIs(items['classifier_key']['ready'], False)
        self.set_key()
        self.direct()
        _, items = self.check('--routing')
        self.assertNotIn('router_decision', items)
        self.assertEqual(self.routes, [])
        self.template.assert_not_called()

    def test_a_repository_config_with_a_key_or_an_unknown_provider_starts_no_router(self):
        cases = (
            ('[classifier.typesafe]\napi_key = sk-repo-secret\n', 'api_key'),
            ('[agrouter]\nclassifier_provider = mine\n', 'classifier_provider'),
            ('[print the stderr-marker]\nurl = x\napi_key = y\n', 'api_key'),
        )
        for config, keys in cases:
            with self.subTest(keys=keys):
                self.repo_config('.agrouter/config', config)
                report, row = self.decide()
                self.assertEqual((row['required'], row['ready']), (True, None))
                self.assertIn(f'sets {keys}, so', row['text'])
                self.assertIn('The key belongs in the user settings', row['text'])
                self.assertNotIn('sk-repo-secret', json.dumps(report))
                self.assertEqual(self.routes, [])
                self.template.assert_not_called()

    def test_the_check_asks_the_classifier_url_of_the_repository(self):
        self.repo_config('.agrouter/config',
                         '[classifier.typesafe]\nurl = https://example.test/v1#a\n'
                         '[classifier.openai]\nurl = https://other.test/v1\n')
        _, row = self.decide()
        self.assertIs(row['ready'], True)
        self.assertEqual([item for item in self.sent() if item[1] == 'url'],
                         [('classifier.typesafe', 'url', 'https://example.test/v1#a')])

    def test_a_repository_url_on_more_than_one_line_starts_no_router(self):
        self.repo_config('.agrouter/config',
                         '[classifier.typesafe]\nurl = """https://example.test\n[agrouter]"""\n')
        _, row = self.decide()
        self.assertIsNone(row['ready'])
        self.assertIn('cannot read or write a router config', row['text'])
        self.assertEqual(self.routes, [])

    def test_a_repository_config_that_cannot_be_read_starts_no_router(self):
        path = self.repo / '.agrouter/config'
        for case, data in (('not text', b'\xff\xfe[agrouter]\n'),
                           ('too large', b'#' * (ini.MAX_CONFIG_BYTES + 1))):
            with self.subTest(case):
                path.write_bytes(data)
                report, items = self.check('--routing')
                row = items['router_decision']
                self.assertEqual((row['required'], row['ready']), (True, None))
                self.assertIn('cannot read .agrouter/config', row['text'])
                self.assertIsNone(items['classifier_key']['ready'])
                self.assertEqual(self.routes, [])
                self.template.assert_not_called()

    def test_one_run_in_a_folder_of_its_own(self):
        report, row = self.decide()
        self.assertIs(row['ready'], True)
        ((argv, env, folder, _),) = self.routes
        self.assertEqual((tool_name(argv[0]), os.path.dirname(argv[0])),
                         ('agrouter', str(self.bin)))
        self.assertEqual(argv[1:], ['--cli', 'claude', '--verbose', '-p',
                                    'rename one local variable'])
        self.assertEqual((env['AGROUTER_DEBUG'], env['PATH']), ('1', report['runner_path']))
        self.assertFalse(os.path.exists(folder))
        self.assertNotIn(self.repo, Path(folder).resolve().parents)

    def test_the_config_leaves_one_model_with_two_or_more_efforts(self):
        self.decide()
        self.assertEqual(self.sent()[:2], [('agrouter', 'classifier_provider', 'typesafe'),
                                           ('agrouter', 'timeout', '10s')])
        self.assertEqual({(key, value) for _, key, value in self.sent()[2:]},
                         {('enabled', 'false')})
        (kept,) = self.enabled('claude')
        self.assertGreater(len(kept['efforts'].split(',')), 1)
        # a model of the global config with one effort, and the first model turned off
        self.write(self.tmp / 'agrouter/config', f'[classifier.typesafe]\napi_key = {KEY}\n'
                   f"[{'model.' + kept['name']}]\nenabled = false\n"
                   '[model.mine]\ncli = claude\nname = mine\nefforts = low\n')
        self.decide()
        self.assertIn(('model.mine', 'enabled', 'false'), self.sent())
        (other,) = self.enabled('claude')
        self.assertNotIn(other['name'], (kept['name'], 'mine'))

    def test_the_config_names_the_effective_provider(self):
        self.repo_config('.agrouter/config', '[agrouter]\nclassifier_provider = openai\n')
        self.write(self.tmp / 'agrouter/config', f'[classifier.openai]\napi_key = {KEY}\n')
        _, row = self.decide()
        self.assertIn('openai', row['text'])
        self.assertIn(('agrouter', 'classifier_provider', 'openai'), self.sent())

    def test_a_cli_that_can_work_is_asked_for(self):
        self.routed(self.wrapper())
        self.claude = LOGGED_OUT  # Codex takes over through the wrapper
        self.decide()
        self.assertEqual(self.routes[0][0][1:3], ['--cli', 'codex'])
        self.assertEqual(len(self.enabled('codex')), 1)
        self.claude = LOGGED_IN
        self.routed(self.wrapper() + 'executor = codex\n')
        self.decide()
        self.assertEqual(self.routes[0][0][1:3], ['--cli', 'codex'])

    def test_no_usable_model_starts_no_router(self):
        one_effort = '# [model.a]\n# cli = claude\n# efforts = low, low\n'
        disabled = '[cli.claude]\nenabled = false\n[cli.codex]\nenabled = false\n'
        for name, defaults, extra in (('one effort', one_effort, ''),
                                      ('disabled', ROUTER_DEFAULTS, disabled)):
            with self.subTest(name):
                self.defaults = defaults
                self.write(self.tmp / 'agrouter/config',
                           f'[classifier.typesafe]\napi_key = {KEY}\n{extra}')
                _, row = self.decide()
                self.assertIsNone(row['ready'])
                self.assertIn('two or more efforts', row['text'])
                self.assertEqual(self.routes, [])

    def test_no_template_or_no_router_starts_nothing(self):
        self.template.side_effect = templates.TemplateError('stderr-marker')
        _, row = self.decide()
        self.assertIsNone(row['ready'])
        self.assertIn('model list', row['text'])
        self.remove('agrouter')
        _, row = self.decide()
        self.assertIsNone(row['ready'])
        self.assertIn('does not find agrouter', row['text'])
        self.assertEqual(self.routes, [])

    def test_a_relative_config_folder_stays_the_one_of_a_run(self):
        os.environ['AGROUTER_CONFIG_DIR'] = os.path.join('..', 'agrouter')
        self.decide()
        self.assertEqual(self.routes[0][1]['AGROUTER_CONFIG_DIR'], str(self.tmp / 'agrouter'))

    def test_the_help_and_the_install_steps_describe_the_decision(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            cli.main(['setup-check', '--help'])
        shown = ' '.join(out.getvalue().split())
        for part in ('one paid router decision', 'again after an overload answer', 'short timeout'):
            self.assertIn(part, shown)
        install = (ROOT / 'autopilot/skills/autopilot-setup/references/install.md').read_text(
            encoding='utf-8')
        verifying = ' '.join(install.split('## Verifying', 1)[1].split())
        self.assertIn('A `reason` field in the JSON means that the routing failed, also with exit '
                      'code `0`', verifying)


class RouterProcess(GateCase):
    """The processes of the router check, with Python in the place of agrouter."""

    def run_python(self, script):
        env = {**os.environ, 'PATH': REAL_PATH}
        return routecheck.run_router([sys.executable, '-c', script], env, str(self.repo))

    def test_the_two_outputs_stay_apart(self):
        code, out, err = self.run_python(
            'import sys; print(sys.stdin.read() + "out"); print("err", file=sys.stderr)')
        self.assertEqual((code, out.strip(), err.strip()), (0, 'out', 'err'))

    def test_a_program_that_cannot_start_or_takes_too_long(self):
        missing = str(self.tmp / 'no-router')
        self.assertEqual(routecheck.run_router([missing], {}, str(self.repo)), (None, '', ''))
        with mock.patch.object(routecheck, 'PROCESS_TIMEOUT_S', 0.2):
            self.assertEqual(self.run_python('import time; time.sleep(30)'), (None, '', ''))

    def test_the_template_read_uses_the_given_router_with_no_key(self):
        env = {'PATH': str(self.bin), 'AGROUTER_CLASSIFIER_API_KEY': 'sk-env-secret'}
        seen = []

        def fake(args, **kwargs):
            seen.append((args, kwargs['env']))
            self.write(Path(kwargs['env']['AGROUTER_CONFIG_DIR']) / 'config', '# api_key = x\n')
            return types.SimpleNamespace(stdout='', stderr='')

        program = str(self.bin / f'agrouter{EXE}')
        with mock.patch.object(subprocess, 'run', side_effect=fake):
            self.assertEqual(templates.read_router_template(program, env), '# api_key =\n')
        ((args, used),) = seen
        self.assertEqual(args[0], program)
        self.assertNotIn('AGROUTER_CLASSIFIER_API_KEY', used)
        self.assertNotEqual(used['AGROUTER_CONFIG_DIR'], str(self.tmp / 'agrouter'))
        with mock.patch.object(subprocess, 'run',
                               return_value=types.SimpleNamespace(stdout='', stderr='')), \
                self.assertRaises(templates.TemplateError):
            templates.read_router_template(program, env)


class LaunchWithAnUncheckedLogin(FakeTools):
    """The whole launch path of `plan` and `run` up to the start of the supervisor."""

    def setUp(self):
        super().setUp()
        self.write(self.repo / 'p.md', '### Task 1: a\n- [ ] a\n')
        self.state = self.tmp / 'state'
        self.patch(flows, 'dirty_snapshot', return_value={})
        self.patch(sessions, 'dirty_snapshot', return_value={})
        self.patch(sessions, 'runner_has_plan_review', return_value=True)
        self.supervisor = self.patch(
            sessions, 'launch_supervisor',
            return_value=types.SimpleNamespace(pid=4242, method='popen'))
        self.patch(runcmd, 'plan_checks')
        self.patch(runcmd, 'place_check')

    def start(self):
        """{command: (error or None, session.json, notes)} of `plan` and `run`."""
        base = {'flow': None, 'cli_args': [], 'max_restarts': 1}
        commands = {
            'plan': (plancmd.cmd_plan,
                     {'desc': 'add caching', 'step': None, 'no_context': True, **base}),
            'run': (runcmd.cmd_run, {'plan': 'p.md', 'branch': None, 'worktree_path': None,
                                     'step': None, 'force': False, 'new_worktree': False,
                                     **base})}
        found = {}
        for name, (fn, args) in commands.items():
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                try:
                    fn(argparse.Namespace(**args))
                except SystemExit:
                    pass
            result = json.loads(out.getvalue().splitlines()[-1])
            if 'error' in result:
                found[name] = result['error'], None, []
                continue
            sdir = self.state / 'sessions' / result['session']
            notes = [d['text'] for d in common.read_jsonl(sdir / 'decisions.jsonl')
                     if d['kind'] == 'note' and 'not checked' in d['text']]
            meta = common.read_json(sdir / 'session.json')
            self.assertEqual(meta['kind'], 'run' if name == 'run' else 'plan')
            found[name] = None, meta, notes
            common.write_json(sdir / 'state.json', {'status': 'stopped'})
        return found

    def test_an_unchecked_claude_login_starts(self):
        self.claude = UNCHECKED
        for name, text, code in (('no fallback', '', 1),
                                 ('a blocked fallback', 'codex_sandbox = read-only\n', 0)):
            with self.subTest(name):
                self.direct(text)
                self.codex_code = code
                self.assertEqual(gate.required_items(str(self.repo)), [])
                for command, (error, meta, notes) in self.start().items():
                    self.assertIsNone(error, command)
                    self.assertEqual(meta['executor'], 'claude')
                    self.assertEqual(len(notes), 1, command)

    def test_a_usable_codex_fallback_still_takes_over(self):
        self.direct()
        self.claude = UNCHECKED
        for command, (error, meta, notes) in self.start().items():
            self.assertIsNone(error, command)
            self.assertEqual((meta['executor'], notes), ('codex', []))
            self.assertEqual(meta['executor_fallback_reason'], capabilities.CLAUDE_UNCHECKED)

    def test_a_logged_out_claude_still_refuses(self):
        self.claude = LOGGED_OUT
        for name, text, code in (('no fallback', '', 1),
                                 ('a blocked fallback', 'codex_sandbox = read-only\n', 0)):
            with self.subTest(name):
                self.direct(text)
                self.codex_code = code
                for command, (error, _, _) in self.start().items():
                    self.assertIn('claude is not logged in', error or '', command)
                self.supervisor.assert_not_called()

    def test_a_missing_configured_command_does_not_start_with_it(self):
        self.global_ralphex('claude_command = no-such-claude\n')
        self.direct()
        self.codex_code = 1  # a good claude on PATH is logged in and does not help
        for command, (error, _, _) in self.start().items():
            self.assertIn('claude_command is missing', error or '', command)
        self.supervisor.assert_not_called()
        self.codex_code = 0
        for command, (error, meta, _) in self.start().items():
            self.assertIsNone(error, command)
            self.assertEqual(meta['executor'], 'codex', command)


if __name__ == '__main__':
    unittest.main()
