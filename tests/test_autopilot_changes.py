"""Story 20: the record of the config templates, the cached tool versions, the changes after a
new version, the validity check of the user files, the changes in the gate, the write of one
change and the chat rules for the questions.

Every test uses temporary home, config and state folders and a PATH with placeholder programs.
The version runs, the login checks, the template reads and the config loads of the tools are
patched: no installed tool starts, and no test reads a real config.
"""
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)
from autopilot_driver import (  # noqa: E402
    cli, common, configchanges, configvalid, configwrite, gate, templaterecord, templates)

FIXTURES = ROOT / 'tests/fixtures'
EXE = '.cmd' if os.name == 'nt' else ''
VERSIONS = {'ralphex.windows': 'ralphex v1.7.0-windows.5', 'agrouter': 'agrouter v1.0.2',
            'codex': 'codex-cli 0.169.0', 'claude': '2.1.0 (Claude Code)', 'git': 'git 2.44.0'}
NEXT = {'ralphex.windows': 'ralphex v1.7.0-windows.6', 'agrouter': 'agrouter v1.1.0'}
SECRETS = ('sk-user-classifier-key', '110201543:AAH-user-token', 'model-of-the-user')
MANIFEST = configchanges.MANIFEST  # of the plugin, read before a test patches it
# the answers of a tool that loads its config, as the real tools give them
VALID = {
    'ralphex': ('ralphex v1.7.0-windows.5\n', 'error: must run from repository root (no .git '
                                              'directory found); run from the repo root\n'),
    'agrouter': ('{"cli":null,"reason":{"code":"classifier_no_key"}}\n',
                 'agrouter: classifier cannot decide between claude, codex\n'),
}


def runner_error(key, scope='local'):
    """The load error of ralphex; it can hold a value of the user."""
    return '', (f'error: load config: load values: parse {scope} config: invalid {key}: '
                f'strconv.ParseInt: parsing "{SECRETS[2]}": invalid syntax\n')


def fixture(name):
    return (FIXTURES / f'{name}.config').read_text(encoding='utf-8')


class ChangesCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='ap-changes-')).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.home, self.repo, self.bin = (self.tmp / n for n in ('home', 'repo', 'bin'))
        for folder in (self.home, self.repo, self.bin):
            folder.mkdir()
        env = mock.patch.dict(os.environ, {
            'HOME': str(self.home), 'USERPROFILE': str(self.home), 'PATH': str(self.bin),
            'PATHEXT': '.cmd;.exe',
            'AGROUTER_CONFIG_DIR': str(self.tmp / 'agrouter'),
            'RALPHEX_CONFIG_DIR': str(self.tmp / 'ralphex'),
            'AUTOPILOT_CONFIG': str(self.tmp / 'autopilot.config'),
            'AUTOPILOT_STATE_DIR': str(self.tmp / 'state')})
        env.start()
        self.addCleanup(env.stop)
        for name in ('AUTOPILOT_CLI', 'AUTOPILOT_CODEX_LOGIN_OK', 'AUTOPILOT_PLAN_REVIEW',
                     'CODEX_HOME', 'CODEX_SANDBOX_NETWORK_DISABLED'):
            os.environ.pop(name, None)  # patch.dict restores them
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.repo)
        self.versions = dict(VERSIONS)
        self.codes = {}        # tool: the exit code of its version run
        self.version_runs = []
        self.reads = []        # the tools whose template was read
        self.loads = []        # each config load of a tool, with the copies that it got
        self.verdicts = {}     # tool: (stdout, stderr) of its config load, or an exception
        self.template = {'ralphex': fixture('ralphex-template-old'),
                         'agrouter': fixture('agrouter-template-old'),
                         'autopilot': templates.autopilot_template()}
        for name in self.versions:
            self.program(name)
        self.manifest = self.tmp / 'plugin.json'
        self.autopilot_version('2.0.0')
        self.patch(configchanges, 'MANIFEST', new=self.manifest)
        self.patch(common, 'run_quiet', side_effect=self.run_tool)
        self.patch(configvalid, 'run_tool', side_effect=self.load_config)
        self.patch(templates, 'read_runner_template',
                   side_effect=lambda *a: self.read_template('ralphex'))
        self.patch(templates, 'read_router_template',
                   side_effect=lambda *a: self.read_template('agrouter'))
        self.patch(templates, 'autopilot_template',
                   side_effect=lambda: self.read_template('autopilot'))

    def patch(self, target, name, **kwargs):
        patch = mock.patch.object(target, name, **kwargs)
        self.addCleanup(patch.stop)
        return patch.start()

    def program(self, name, text=''):
        path = self.bin / f'{name}{EXE}'
        path.write_text(text, encoding='utf-8')
        path.chmod(0o755)
        return path

    def run_tool(self, argv, **kwargs):
        argv = [str(part) for part in argv]
        name = os.path.basename(argv[0])
        name = name[:-len(EXE)] if EXE and name.lower().endswith(EXE) else name
        if argv[1:] == ['--version']:
            self.version_runs.append(name)
            return self.codes.get(name, 0), self.versions[name]
        if argv[1:] == ['auth', 'status', '--json']:
            return 0, json.dumps({'loggedIn': True})
        return 0, ''

    def load_config(self, argv, folder, env):
        tool = 'ralphex' if 'ralphex' in os.path.basename(argv[0]) else 'agrouter'
        files = {'global': Path(env[configvalid.FOLDER_ENV[tool]]) / 'config',
                 'local': Path(folder) / configvalid.LOCAL_FILE[tool]}
        self.loads.append({'tool': tool, 'argv': argv, 'env': env, 'folder': Path(folder),
                           **{scope: f.read_text(encoding='utf-8') if f.exists() else None
                              for scope, f in files.items()}})
        verdict = self.verdicts.get(tool, VALID[tool])
        if callable(verdict):  # the answer depends on the copies that the tool got
            verdict = verdict(self.loads[-1])
        if isinstance(verdict, Exception):
            raise verdict
        return verdict

    def read_template(self, tool):
        self.reads.append(tool)
        text = self.template[tool]
        if isinstance(text, Exception):
            raise text
        return text

    def autopilot_version(self, version):
        self.manifest.write_text(json.dumps({'version': version}), encoding='utf-8')

    def upgrade(self, name, version, template=None):
        """A new version of one tool: another file, another version line, maybe a new template."""
        self.versions[name] = version
        self.program(name, version)
        if template is not None:
            self.template['ralphex' if name == 'ralphex.windows' else name] = template

    def upgrade_runner(self, template=None, version=NEXT['ralphex.windows']):
        self.upgrade('ralphex.windows', version, template or fixture('ralphex-template-new'))

    def ap(self, *argv):
        """(exit code, output) of one driver command; no output holds a value of the user."""
        args = cli.build_parser().parse_args(list(argv))
        out, code = io.StringIO(), 0
        with contextlib.redirect_stdout(out):
            try:
                args.fn(args)
            except SystemExit as exc:
                code = exc.code
        for secret in SECRETS:
            self.assertNotIn(secret, out.getvalue())
        return code, json.loads(out.getvalue())

    def changes(self, *answers):
        """The open changes of `config-changes`, after these answers."""
        flags = [part for answer in answers for part in ('--answer', answer)]
        code, out = self.ap('config-changes', *flags)
        self.assertEqual(code, 0, out)
        self.assertTrue(out['ok'])
        return out['changes']

    def slots(self, changes):
        return [(c['tool'], c['section'], c['key'], c['kind']) for c in changes]

    def record(self):
        return templaterecord.read()


NEW_NAME = ('ralphex', '', 'new_name', 'new')
DEFAULT = ('ralphex', '', 'iteration_delay_ms', 'default')
CHOICE = ('ralphex', '', 'external_review_tool', 'choice')


class Parsing(unittest.TestCase):
    def test_the_long_context_example_is_only_comment_text(self):
        parsed = templates.parse_template(fixture('agrouter-template'))
        typesafe = {k: v['value'] for k, v in parsed['classifier.typesafe']['keys'].items()}
        self.assertEqual((typesafe['request_tokens'], typesafe['bytes_per_token'],
                          typesafe['long_context']), ('30000', '3', 'false'))
        self.assertNotIn('timeout', typesafe)
        self.assertIn('timeout         = 120s', parsed['classifier.typesafe']['text'])
        self.assertEqual(parsed['agrouter']['keys']['timeout']['value'], '30s')
        self.assertEqual(parsed['classifier.openai']['keys']['request_tokens']['value'], '250000')


class Detection(ChangesCase):
    def test_a_failed_template_read_changes_nothing(self):
        self.changes()
        before = templaterecord.record_path().read_bytes()
        for failure in (templates.TemplateError('--dump-defaults failed'), OSError('gone'),
                        'no key line in this text\n'):
            with self.subTest(failure=failure):
                self.upgrade_runner()
                self.template['ralphex'] = failure
                self.assertEqual(self.changes(), [])
                self.assertEqual(self.record()['templates'],
                                 json.loads(before)['templates'])
        self.template['ralphex'] = fixture('ralphex-template-new')
        self.assertEqual(self.slots(self.changes()), [CHOICE, DEFAULT, NEW_NAME])

    def test_a_copy_of_the_skill_folders_alone_gives_the_same_version(self):
        version = json.loads(MANIFEST.read_text(encoding='utf-8'))['version']
        with mock.patch.object(configchanges, 'MANIFEST', ROOT / 'no-plugin/plugin.json'):
            self.assertEqual(configchanges.autopilot_version(), version)
            with mock.patch.object(configchanges, 'SKILL', ROOT / 'no-plugin/SKILL.md'):
                self.assertIsNone(configchanges.autopilot_version())


class Record(ChangesCase):
    def test_a_secret_in_a_template_is_not_recorded(self):
        self.template['agrouter'] = '# [classifier.typesafe]\n# api_key = sk-in-a-template\n'
        self.changes()
        self.assertNotIn('sk-in-a-template',
                         templaterecord.record_path().read_text(encoding='utf-8'))

    def test_an_unknown_id_stores_nothing(self):
        self.changes()
        self.upgrade_runner()
        known = self.changes()[0]['id']
        code, out = self.ap('config-changes', '--answer', f'{known}=keep',
                            '--answer', 'ralphex::none:new:00000000=keep')
        self.assertEqual((code, out['ok'], out['error'], out['ids']),
                         (1, False, 'unknown_change', ['ralphex::none:new:00000000']))
        self.assertEqual(len(self.changes()), 3)
        self.assertNotIn('answers', self.record())


BAD_DELAY = ('ralphex', '', 'iteration_delay_ms', 'invalid')


class UserCase(ChangesCase):
    """A repository with config files of a user."""

    def setUp(self):
        super().setUp()
        self.here = self.repo
        self.patch(common, 'git_root', side_effect=lambda *a: str(self.here))

    def write(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
        return path

    def local(self, text, name='.ralphex/config'):
        return self.write(self.here / name, text)

    def glob(self, text, name='ralphex/config'):
        return self.write(self.tmp / name, text)

    def required(self, **kwargs):
        return [i for i in gate.required_items(str(self.here), **kwargs)
                if i['item'].startswith('config:')]


class UserFiles(UserCase):
    """The changes against the active lines of the global and repository files."""

    def test_the_config_dir_of_the_request_replaces_the_global_file(self):
        self.changes()
        self.glob('old_name = 1\n')
        self.upgrade_runner()
        self.changes()
        self.assertEqual(len(self.required()), 1)
        flags = ['--config-dir', str(self.tmp / 'elsewhere')]
        self.assertEqual(self.required(cli_args=flags), [])


class SafeCopy(UserCase):
    """What reaches the tool that loads the copy."""

    def test_no_command_no_channel_and_no_secret_reaches_the_copy(self):
        key, token, model = SECRETS
        self.glob(f'# api_key = {key}\nvcs_command = evil-vcs\nnotify_channels = telegram\n'
                  f'notify_telegram_token = {token}\nnotify_timeout_ms = 5\n'
                  f'plan_model = opus\n')
        self.local(f'"vcs_command" = evil-quoted\n[DEFAULT]\nvcs_command: evil-colon\n'
                   f'VCS_Command = evil-case\nnotify_slack_token = """\n{token}\n"""\n'
                   f'claude_args = exec claude --api-key={key}\n'
                   f'  password {key}\n')
        self.glob(f'[agrouter]\nlog_dir = /var/evil-log\nclassifier_provider = typesafe\n'
                  f'[classifier.typesafe]\napi_key = {key}\n', 'agrouter/config')
        self.local('claude_command = agrouter\n' + (self.repo / '.ralphex/config').read_text(
            encoding='utf-8'))
        os.environ['AGROUTER_CLASSIFIER_API_KEY'] = key
        os.environ['AGROUTER_DEBUG'] = '1'
        self.changes()
        runner, router = self.loads
        self.assertEqual((runner['tool'], router['tool']), ('ralphex', 'agrouter'))
        for load in self.loads:
            copy = f"{load['global']}\n{load['local']}"
            for text in (key, token, 'evil', 'notify_', 'log_dir', 'password'):
                self.assertNotIn(text, copy)
            for name in ('AGROUTER_CLASSIFIER_API_KEY', 'AGROUTER_DEBUG'):
                self.assertNotIn(name, load['env'])
            self.assertFalse(load['folder'].exists())  # removed after the load
            self.assertNotIn(self.repo, load['folder'].parents)
        self.assertIn('plan_model = opus', runner['global'])
        self.assertIn('claude_args = exec claude --api-key=<set>', runner['local'])
        self.assertIn('classifier_provider = typesafe', router['global'])
        self.assertEqual(runner['argv'][1:], [configvalid.MISSING_PLAN])


class Findings(unittest.TestCase):
    def test_the_errors_of_agrouter(self):
        found = configvalid.router_findings
        self.assertEqual(found(*VALID['agrouter']), [])
        self.assertEqual(found('{"cli":"claude","model":"x","effort":"low"}', ''), [])
        for line, expected in (
                ('[agrouter] nope (local /t/work/.agrouter/config): unknown key',
                 ('local', 'agrouter', 'nope')),
                ('[cli.claude] enabled = "zz" (global C:\\Users\\a (b)\\config): bad',
                 ('global', 'cli.claude', 'enabled')),
                ('[classifier.typesafe] bytes_per_token = -1: must be greater than zero',
                 (None, 'classifier.typesafe', 'bytes_per_token')),
                ('[classifier.typesafe]: request_tokens over the provider limit',
                 (None, 'classifier.typesafe', 'request_tokens'))):
            with self.subTest(line=line):
                self.assertEqual(found('', f'agrouter: config: {line}'), [expected])
        self.assertIsNone(found('', 'agrouter: config: parse global /t/config: line 1: key-value '
                                    'delimiter not found'))
        self.assertIsNone(found('', 'agrouter: unknown flag'))


class RealLoad(unittest.TestCase):
    """One load with a real child process: a Python file in the place of the tool."""

    def test_the_tool_reads_the_copy_in_its_folder(self):
        tmp = Path(tempfile.mkdtemp(prefix='ap-load-')).resolve()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        tool = tmp / 'tool.py'
        tool.write_text(
            'import os, pathlib, sys\n'
            'mine = pathlib.Path(os.environ["RALPHEX_CONFIG_DIR"], "config").read_text()\n'
            'local = pathlib.Path(".ralphex/config").read_text()\n'
            'bad = "delay = x" in local and "delay = 1" in mine\n'
            'print("error: load config: load values: parse local config: invalid delay: x"\n'
            '      if bad else "error: must run from repository root", file=sys.stderr)\n',
            encoding='utf-8')
        files = [tmp / 'global', tmp / 'repo']
        files[0].write_text('delay = 1\n', encoding='utf-8')
        files[1].write_text('delay = x\n', encoding='utf-8')
        self.assertEqual(configvalid.check('ralphex', str(tool), files),
                         [{'section': '', 'key': 'delay', 'file': str(files[1])}])
        files[1].write_text('delay = 2\n', encoding='utf-8')
        self.assertEqual(configvalid.check('ralphex', str(tool), files), [])
        with self.assertRaises(configvalid.NotRun):
            configvalid.check('ralphex', str(tmp / 'no-tool'), files)


def strict_runner(**bad):
    """A ralphex that refuses a line `<key> = <bad[key]>`, and names that key."""
    def load(copies):
        for scope in ('global', 'local'):
            for key, value in bad.items():
                if f'{key} = {value}' in (copies[scope] or '').splitlines():
                    return runner_error(key, scope)
        return VALID['ralphex']
    return load


class WriteCase(UserCase):
    """`config-changes --set`: the diff and the write of one change."""

    def after_upgrade(self, more=''):
        """The open changes after a new runner version; more adds lines to its template."""
        self.changes()
        self.upgrade_runner(fixture('ralphex-template-new') + more)
        return self.changes()

    def change(self, key, kind=None, changes=None):
        found, = [c for c in (self.changes() if changes is None else changes)
                  if c['key'] == key and kind in (None, c['kind'])]
        return found['id']

    def put(self, ident, scope, *flags):
        """The output of one accepted `--set`."""
        code, out = self.ap('config-changes', '--set', ident, '--scope', scope, *flags)
        self.assertEqual((code, out['ok']), (0, True), out)
        return out

    def refused(self, error, ident, scope, *flags):
        """The output of a `--set` that is refused: no user file changes."""
        before = self.files()
        code, out = self.ap('config-changes', '--set', ident, '--scope', scope, *flags,
                            '--write')
        self.assertEqual((code, out['ok'], out['error']), (1, False, error), out)
        self.assertEqual(self.files(), before)
        return out

    def files(self):
        """{path: bytes} of every config file of the user."""
        paths = [path for tool in configchanges.config_files(str(self.here)).values()
                 for path in tool]
        return {str(path): path.read_bytes() for path in paths if path.is_file()}


class Writes(WriteCase):
    def test_a_missing_global_file_comes_from_the_template(self):
        ident = self.change('new_name', changes=self.after_upgrade())
        mine = self.tmp / 'ralphex/config'
        out = self.put(ident, 'user', '--value', 'y', '--write')
        self.assertEqual((out['new_file'], out['diff']),
                         (True, ['- # new_name = x', '+ new_name = y']))
        text = mine.read_text(encoding='utf-8')
        self.assertIn('# iteration_delay_ms = 3000', text)
        self.assertEqual([line for line in text.splitlines()
                          if line and not line.startswith('#')], ['new_name = y'])
        if os.name != 'nt':
            self.assertEqual(mine.stat().st_mode & 0o777, 0o600)

    def test_the_diff_and_the_file_name_no_secret(self):
        self.changes()
        old = fixture('ralphex-template-old') + '# old_token = x\n# old_secret = x\n'
        self.upgrade_runner(old, 'ralphex v1.7.0-windows.6')
        self.changes()
        token, key = SECRETS[1], SECRETS[0]
        mine = self.glob(f'old_token = {token}\nold_secret = """\n{token}\n"""\n'
                         f'old_name = x --api-key={key}\n')
        self.upgrade_runner(fixture('ralphex-template-new')
                            + '# new_token = x\n# notify_slack_token =\n',
                            'ralphex v1.7.0-windows.7')
        changes = self.changes()
        out = self.put(self.change('old_token', changes=changes), 'user', '--rename', 'new_token')
        self.assertEqual(out['diff'], ['- old_token = <set>', '+ new_token = <set>'])
        out = self.put(self.change('old_secret', changes=changes), 'user', '--comment-out')
        self.assertEqual(out['diff'], ['- old_secret = <set>', '- <set>', '- <set>',
                                       '+ # old_secret = <set>', '+ # <set>', '+ # <set>'])
        out = self.put(self.change('old_name', changes=changes), 'user', '--rename', 'new_name')
        self.assertEqual(out['diff'], ['- old_name = x --api-key=<set>',
                                       '+ new_name = x --api-key=<set>'])
        with mock.patch.object(sys, 'stdin', io.StringIO(f'{token}\n')):
            out = self.put(self.change('notify_slack_token', changes=changes), 'user',
                           '--value-stdin', '--write')
        self.assertEqual(out['diff'], ['+ notify_slack_token = <set>'])
        self.assertIn(f'notify_slack_token = {token}\n', mine.read_text(encoding='utf-8'))

    def test_a_value_that_is_not_valid_or_not_checked_writes_nothing(self):
        self.local('iteration_delay_ms = x\n')
        self.verdicts['ralphex'] = strict_runner(iteration_delay_ms='x')
        ident = self.change('iteration_delay_ms')
        self.verdicts['ralphex'] = strict_runner(iteration_delay_ms='zz-refused')
        out = self.refused('invalid_value', ident, 'repo', '--value', 'zz-refused')
        self.assertEqual(out['key'], 'iteration_delay_ms')
        self.assertNotIn('zz-refused', json.dumps(out))
        for verdict in (('panic: boom', ''), configvalid.NotRun(), OSError('no space')):
            with self.subTest(verdict=verdict):
                self.verdicts['ralphex'] = verdict
                self.refused('not_checked', ident, 'repo', '--value', '5')
        self.assertEqual(self.slots(self.changes(f'{ident}=applied')), [BAD_DELAY])
        self.assertEqual(len(self.required()), 1)

    def test_a_rename_is_checked_for_the_new_key_too(self):
        self.changes()
        self.local('old_name = 1\nnew_other = 2\n')
        self.upgrade_runner(fixture('ralphex-template-new')
                            + '# new_token = x\n# notify_new = x\n# new_other = x\n')
        ident = self.change('old_name')
        for name in ('new_token', 'notify_new'):
            with self.subTest(name=name):
                self.assertEqual(self.refused('personal_value', ident, 'repo', '--rename',
                                              name)['key'], name)
        self.refused('already_set', ident, 'repo', '--rename', 'new_other')
        for name in ('plan_model', 'a\nb'):
            with self.subTest(name=name):
                self.refused('line_break' if '\n' in name else 'not_a_candidate', ident, 'repo',
                             '--rename', name)

    def test_the_other_refusals(self):
        self.changes()
        self.local('old_name = 1\n')
        self.glob('plan_model = opus\n')
        self.upgrade_runner()
        self.upgrade('agrouter', NEXT['agrouter'], fixture('agrouter-template-new'))
        self.local('claude_command = agrouter\nold_name = 1\n')
        changes = self.changes()
        removed = self.change('old_name', changes=changes)
        new = self.change('new_name', changes=changes)
        section, = [c['id'] for c in changes if c['key'] is None]
        out = self.refused('wrong_scope', removed, 'user', '--comment-out')
        self.assertEqual(out['file'], str(self.here / '.ralphex/config'))
        self.refused('removed_key', removed, 'repo', '--value', '2')
        self.refused('not_set', new, 'user', '--comment-out')
        efforts = self.change('efforts', changes=changes)
        self.refused('no_file', efforts, 'repo', '--value', 'low')
        (self.here / '.agrouter/config').mkdir(parents=True)  # no file that can be read
        self.refused('no_file', efforts, 'repo', '--comment-out')
        self.refused('no_key', section, 'user', '--value', 'x')
        self.refused('unknown_change', 'ralphex::none:new:00000000', 'user', '--value', 'x')
        self.here = None
        self.refused_outside(new)

    def refused_outside(self, ident):
        """`--scope repo` with no repository."""
        with mock.patch.object(configchanges, 'config_files',
                               return_value={'ralphex': [self.tmp / 'ralphex/config'],
                                             'agrouter': [self.tmp / 'agrouter/config'],
                                             'autopilot': [self.tmp / 'autopilot.config']}), \
                mock.patch.object(common, 'git_root', return_value=None):
            code, out = self.ap('config-changes', '--set', ident, '--scope', 'repo',
                                '--value', 'x')
        self.assertEqual((code, out['error']), (1, 'no_repository'))

    def test_a_response_time_is_checked_by_the_driver(self):
        mine = self.write(self.tmp / 'autopilot.config', '[timeouts]\ndecide = soon\n')
        ident = self.change('decide')
        self.refused('invalid_value', ident, 'user', '--value', 'later')
        out = self.put(ident, 'user', '--value', '2h', '--write')
        self.assertEqual((out['open'], mine.read_text(encoding='utf-8')),
                         (False, '[timeouts]\ndecide = 2h\n'))
        self.assertEqual(self.loads, [])


def section(path, heading=None):
    """A skill file, or its `## heading` section."""
    text = path.read_text(encoding='utf-8')
    if heading:
        text = text.split(f'\n## {heading}\n', 1)[1].split('\n## ', 1)[0]
    return text


class ShownLines(unittest.TestCase):
    def test_a_line_outside_a_setting_shows_no_secret(self):
        for line, wanted in (
                ('# notify_slack_token = xoxb-1', '# notify_slack_token = <set>'),
                ('; api_key: sk-1', '# api_key = <set>'),
                ('notify_slack_token xoxb-1', '<set>'),
                ('# run it with --api-key=sk-1', '# run it with --api-key=<set>'),
                ('# a note\u2028api_key = sk-1', '<set>'),
                ('# api_key =', '# api_key ='),
                ('[classifier.typesafe]', '[classifier.typesafe]')):
            with self.subTest(line=line):
                self.assertEqual(configwrite.public_line(line), wanted)
        self.assertEqual(configwrite.shown('ralphex', '# notify_slack_token = xoxb-1\n'),
                         ['# notify_slack_token = <set>', ''])

    def test_a_rename_replaces_a_quoted_key_and_keeps_the_rest(self):
        for line, tool, wanted in (('"old_name" = x\n', 'agrouter', 'new = x\n'),
                                   ('  `a=b` : x', 'ralphex', '  new : x'),
                                   ('<set>', 'ralphex', 'new = <set>')):
            with self.subTest(line=line):
                self.assertEqual(configwrite.renamed(line, 'new', tool), wanted)


if __name__ == '__main__':
    unittest.main()
