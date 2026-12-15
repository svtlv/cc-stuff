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
import subprocess
import sys
import types
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)
from autopilot_driver import (  # noqa: E402
    capabilities, cli, common, conductlaunch, control, flows, gate, ini, jobs, routecheck,
    runcmd, plancmd, sessions, setupcheck, templates, toolcheck, tools)
from test_autopilot_gate import EXE, GateCase, KEY  # noqa: E402

FLOW = 'flow-20261207-120000-abcd'
OLD = '20261207-120000-plan-abcd'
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


def meta_id(job):
    """The session id of the last job."""
    return Path(job.call_args[0][3]).name


LOGGED_IN = (0, json.dumps({'loggedIn': True}))
LOGGED_OUT = (1, json.dumps({'loggedIn': False}))
UNCHECKED = (1, 'cannot read the keychain')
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


class PushCheck(CheckCase):
    def setUp(self):
        super().setUp()
        self.direct()
        self.program(self.bin / 'gh')
        self.remote = ('origin', 'github', 'github.com')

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


class SelectedCommands(CheckCase):
    """The commands that the launcher selects count, not any copy on PATH."""

    def setUp(self):
        super().setUp()
        self.codex_code = 1  # no fallback: the executor alone decides
        self.own = self.tmp / 'own'

    def own_program(self, name):
        return self.program(self.own / name).as_posix()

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

    def test_a_flag_that_points_into_the_repository_starts_nothing(self):
        self.direct()
        self.program(self.repo / 'tools/my-agent')
        report, items = self.check('--', f'--claude-command=tools/my-agent{EXE}')
        self.assertEqual(self.state(items, 'agent:claude'), (True, None))
        self.assertNotIn('my-agent', self.started())

    def test_a_secret_in_a_command_is_not_shown(self):
        self.global_ralphex(f'claude_command = no-claude --api-key={KEY}\n')
        self.direct()
        report, items = self.check()  # check() looks for the key
        self.assertEqual(self.state(items, 'agent:claude'), (True, False))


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

    def test_the_config_names_the_effective_provider(self):
        self.repo_config('.agrouter/config', '[agrouter]\nclassifier_provider = openai\n')
        self.write(self.tmp / 'agrouter/config', f'[classifier.openai]\napi_key = {KEY}\n')
        _, row = self.decide()
        self.assertIn('openai', row['text'])
        self.assertIn(('agrouter', 'classifier_provider', 'openai'), self.sent())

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


class RouterProcess(GateCase):
    """The processes of the router check, with Python in the place of agrouter."""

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


if __name__ == '__main__':
    unittest.main()
