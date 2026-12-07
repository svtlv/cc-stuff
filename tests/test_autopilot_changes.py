"""Story 20: the record of the config templates, the cached tool versions, the changes after a
new version, the validity check of the user files and the changes in the gate.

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
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
from autopilot_driver import (capabilities, cli, common, configchanges, configvalid,  # noqa: E402
                              doctor, gate, templaterecord, templates, toolcheck, tools, updates)

FIXTURES = ROOT / 'tests/fixtures'
EXE = '.cmd' if os.name == 'nt' else ''
VERSIONS = {'ralphex.windows': 'ralphex v1.7.0-windows.5', 'agrouter': 'agrouter v1.0.2',
            'codex': 'codex-cli 0.169.0', 'claude': '2.1.0 (Claude Code)', 'git': 'git 2.44.0'}
NEXT = {'ralphex.windows': 'ralphex v1.7.0-windows.6', 'agrouter': 'agrouter v1.1.0'}
SECRETS = ('sk-user-classifier-key', '110201543:AAH-user-token', 'model-of-the-user')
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


def router_error(section, key, scope='local'):
    return '', (f'agrouter: config: [{section}] {key} = "{SECRETS[2]}" ({scope} /tmp/x/config): '
                'invalid\n')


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
        if isinstance(verdict, Exception):
            raise verdict
        return verdict

    def loaded(self):
        """The tools that loaded a config since the last call, in order."""
        found = [load['tool'] for load in self.loads]
        self.loads.clear()
        return found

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

    def test_active_and_commented_lines_count_and_prose_does_not(self):
        parsed = templates.parse_template(fixture('ralphex-template'))
        keys = parsed['']['keys']
        self.assertEqual(list(parsed), [''])
        self.assertEqual(keys['claude_command']['value'], 'claude')
        self.assertEqual((keys['plan_model']['value'], keys['pass_claude_md']['value']),
                         ('', 'false'))
        self.assertIn('claude_command: the command to run claude code',
                      keys['claude_command']['text'])
        self.assertNotIn('codex executor', keys['claude_command']['text'])
        router = templates.parse_template(fixture('agrouter-template'))
        for section in router.values():
            for key in section['keys']:
                self.assertEqual(key, key.lower())  # AGROUTER_DEBUG=1 is prose

    def test_a_divider_belongs_to_the_section_and_not_to_a_key(self):
        parsed = templates.parse_template(fixture('ralphex-template-old'))
        self.assertIn('timing', parsed['']['text'])
        self.assertEqual(parsed['']['keys']['iteration_delay_ms']['text'],
                         'iteration_delay_ms: delay between iterations in milliseconds')

    def test_the_autopilot_template_gives_its_response_times(self):
        parsed = templates.parse_template(templates.autopilot_template())
        self.assertEqual(parsed['timeouts']['keys']['decide']['value'], '1h')
        self.assertIn('draft.remind', parsed['timeouts']['keys'])


class Detection(ChangesCase):
    def test_no_record_takes_the_installed_version_and_asks_nothing(self):
        code, out = self.ap('config-changes')
        self.assertEqual((code, out['changes']), (0, []))
        self.assertEqual(out['versions'], {'ralphex': 'v1.7.0-windows.5', 'agrouter': 'v1.0.2',
                                           'autopilot': '2.0.0'})
        recorded = self.record()['templates']
        self.assertEqual({t: r['version'] for t, r in recorded.items()}, out['versions'])
        self.assertIn('old_name', recorded['ralphex']['template']['']['keys'])

    def test_a_new_setting_a_changed_text_and_a_changed_value_each_appear_one_time(self):
        self.changes()
        self.upgrade_runner()
        first = self.changes()
        self.assertEqual(self.slots(first), [CHOICE, DEFAULT, NEW_NAME])
        self.assertEqual(self.changes(), first)
        choice, default, new = first
        self.assertEqual((default['old_value'], default['new_value']), ('2000', '3000'))
        self.assertIn('available: codex, custom, none', choice['old_text'])
        self.assertIn('available: codex, claude, custom, none', choice['new_text'])
        self.assertEqual((new['old_value'], new['new_value']), (None, 'x'))
        self.assertIn('second spelling', new['new_text'])
        self.assertEqual(new['file'], str(self.tmp / 'ralphex/config'))
        self.assertEqual(new['version'], 'v1.7.0-windows.6')
        self.assertEqual(len({c['id'] for c in first}), 3)

    def test_an_answered_change_does_not_come_back(self):
        self.changes()
        self.upgrade_runner()
        choice, default, new = (c['id'] for c in self.changes())
        self.assertEqual(self.slots(self.changes(f'{choice}=keep', f'{default}=applied')),
                         [NEW_NAME])
        self.assertEqual(self.changes(f'{new}=keep'), [])
        self.assertEqual(self.changes(), [])
        self.assertEqual(self.record()['answers'],
                         {choice: 'keep', default: 'applied', new: 'keep'})
        # back to the old version and up again: the same changes are not asked twice
        self.upgrade_runner(fixture('ralphex-template-old'), VERSIONS['ralphex.windows'])
        self.changes()
        self.upgrade_runner()
        self.assertEqual(self.changes(), [])

    def test_the_same_version_gives_none_and_starts_no_process(self):
        self.changes()
        self.version_runs.clear()
        self.reads.clear()
        self.assertEqual(self.changes(), [])
        self.assertEqual((self.version_runs, self.reads), ([], []))

    def test_a_new_file_with_the_same_version_reads_no_template(self):
        self.changes()
        self.reads.clear()
        self.upgrade('ralphex.windows', VERSIONS['ralphex.windows'])
        self.assertEqual(self.changes(), [])
        self.assertEqual(self.reads, [])

    def test_a_second_upgrade_keeps_each_open_change(self):
        self.changes()
        self.upgrade_runner()
        first = {c['id'] for c in self.changes()}
        later = fixture('ralphex-template-new').replace(
            'iteration_delay_ms = 3000', 'iteration_delay_ms = 4000') + '\n# extra = 1\n'
        self.upgrade_runner(later, 'ralphex v1.7.0-windows.7')
        second = self.changes()
        self.assertEqual(self.slots(second),
                         [CHOICE, ('ralphex', '', 'extra', 'new'), DEFAULT, NEW_NAME])
        default = second[2]
        self.assertEqual((default['old_value'], default['new_value']), ('2000', '4000'))
        self.assertEqual(len(first & {c['id'] for c in second}), 2)  # not the new value

    def test_a_value_that_goes_back_closes_the_change(self):
        self.changes()
        self.upgrade_runner()
        self.changes()
        back = fixture('ralphex-template-new').replace('= 3000', '= 2000')
        self.upgrade_runner(back, 'ralphex v1.7.0-windows.7')
        self.assertEqual(self.slots(self.changes()), [CHOICE, NEW_NAME])

    def test_a_comment_that_is_only_wrapped_anew_is_no_change(self):
        self.changes()
        wrapped = fixture('ralphex-template-old').replace(
            'delay between iterations in', 'delay between\n# iterations in')
        self.upgrade_runner(wrapped)
        self.assertEqual(self.changes(), [])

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

    def test_a_version_that_cannot_be_read_changes_nothing(self):
        self.changes()
        self.upgrade_runner(version='Traceback: the program stopped')
        code, out = self.ap('config-changes')
        self.assertEqual((code, out['versions']['ralphex'], out['changes']), (0, None, []))
        self.assertEqual(self.record()['templates']['ralphex']['version'], 'v1.7.0-windows.5')

    def test_a_tool_that_is_not_installed_is_left_out(self):
        (self.bin / f'agrouter{EXE}').unlink()
        code, out = self.ap('config-changes')
        self.assertIsNone(out['versions']['agrouter'])
        self.assertNotIn('agrouter', self.record()['templates'])

    def test_a_key_that_left_goes_into_the_removed_list_until_it_comes_back(self):
        self.changes()
        self.upgrade_runner()
        self.assertNotIn('old_name', [c['key'] for c in self.changes()])
        removed = self.record()['templates']['ralphex']['removed']['']['old_name']
        self.assertEqual((removed['value'], removed['candidates'], removed['version']),
                         ('x', ['new_name'], 'v1.7.0-windows.6'))
        # a later version keeps the list
        self.upgrade_runner(version='ralphex v1.7.0-windows.7')
        self.changes()
        self.assertIn('old_name', self.record()['templates']['ralphex']['removed'][''])
        self.upgrade_runner(fixture('ralphex-template-old'), 'ralphex v1.7.0-windows.8')
        slots = self.slots(self.changes())
        self.assertIn(('ralphex', '', 'old_name', 'new'), slots)
        self.assertNotIn(NEW_NAME, slots)  # it left, so its open change is gone
        self.assertEqual(list(self.record()['templates']['ralphex']['removed']['']), ['new_name'])

    def test_a_section_text_and_a_new_section_of_the_router(self):
        self.changes()
        self.upgrade('agrouter', NEXT['agrouter'], fixture('agrouter-template-new'))
        self.assertEqual(self.slots(self.changes()), [
            ('agrouter', 'agrouter', None, 'choice'),
            ('agrouter', 'agrouter', 'timeout', 'default'),
            ('agrouter', 'model.claude-opus-5-5', 'efforts', 'new'),
            ('agrouter', 'model.claude-opus-5-5', 'enabled', 'new')])

    def test_autopilot_takes_its_version_from_the_manifest(self):
        self.changes()
        self.template['autopilot'] += '# later = 5m\n'
        self.assertEqual(self.changes(), [])  # the same version
        self.autopilot_version('2.1.0')
        self.assertEqual(self.slots(self.changes()), [('autopilot', 'timeouts', 'later', 'new')])

    def test_the_manifest_is_the_one_of_the_plugin(self):
        mock.patch.stopall()
        manifest = ROOT / 'autopilot/.claude-plugin/plugin.json'
        self.assertEqual(configchanges.MANIFEST, manifest)
        self.assertTrue(json.loads(manifest.read_text(encoding='utf-8'))['version'])


class Record(ChangesCase):
    def user_files(self):
        key, token, model = SECRETS
        for path, text in ((self.tmp / 'agrouter/config', f'[classifier.typesafe]\napi_key = {key}\n'),
                           (self.tmp / 'ralphex/config',
                            f'notify_telegram_token = {token}\ntask_model = {model}\n'),
                           (self.repo / '.ralphex/config', f'plan_model = {model}\n')):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding='utf-8')

    def test_the_record_holds_no_value_of_a_user_file(self):
        self.user_files()
        self.changes()
        self.upgrade_runner()
        self.changes(f"{self.changes()[0]['id']}=keep")
        text = templaterecord.record_path().read_text(encoding='utf-8')
        for secret in SECRETS:
            self.assertNotIn(secret, text)
        self.assertEqual(templaterecord.record_path(), self.tmp / 'state/config-templates.json')

    def test_the_record_of_the_long_context_example(self):
        self.template['agrouter'] = fixture('agrouter-template')
        self.changes()
        recorded = self.record()['templates']['agrouter']['template']
        typesafe = recorded['classifier.typesafe']['keys']
        self.assertEqual({k: typesafe[k]['value'] for k in
                          ('request_tokens', 'bytes_per_token', 'long_context')},
                         {'request_tokens': '30000', 'bytes_per_token': '3',
                          'long_context': 'false'})
        self.assertNotIn('timeout', typesafe)
        self.assertEqual(recorded['agrouter']['keys']['timeout']['value'], '30s')

    def test_a_secret_in_a_template_is_not_recorded(self):
        self.template['agrouter'] = '# [classifier.typesafe]\n# api_key = sk-in-a-template\n'
        self.changes()
        self.assertNotIn('sk-in-a-template',
                         templaterecord.record_path().read_text(encoding='utf-8'))

    def test_a_record_that_cannot_be_written_blocks_nothing(self):
        self.patch(common, 'write_json', side_effect=OSError('read only'))
        code, out = self.ap('config-changes')
        self.assertEqual((code, out['changes']), (0, []))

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

    def test_an_answer_can_come_again(self):
        self.changes()
        self.upgrade_runner()
        known = self.changes()[0]['id']
        self.changes(f'{known}=keep')
        self.assertEqual(len(self.changes(f'{known}=applied')), 2)
        self.assertEqual(self.record()['answers'], {known: 'applied'})

    def test_a_bad_answer_is_refused_before_any_change(self):
        for answer in ('no-sign', 'ralphex::x:new:1=maybe'):
            with self.subTest(answer=answer):
                code, out = self.ap('config-changes', '--answer', answer)
                self.assertEqual(code, 1)
                self.assertIn('--answer', out['error'])
        self.assertFalse(templaterecord.record_path().exists())


class VersionCache(ChangesCase):
    RUNNER, ROUTER, CODEX = 'ralphex.windows', 'agrouter', 'codex'

    def setUp(self):
        super().setUp()
        configs = {'.ralphex/config': '# ralphex configuration\nclaude_command = agrouter\n'
                                      'claude_args = exec claude\n',
                   '.autopilot/config': '# autopilot repository config\n'}
        for name, text in configs.items():
            (self.repo / name).parent.mkdir(exist_ok=True)
            (self.repo / name).write_text(text, encoding='utf-8')
        self.patch(common, 'git_root', side_effect=lambda *a: str(self.repo))
        self.patch(doctor, 'list_sessions', return_value=[])
        self.patch(tools, 'remote_of', return_value=(None, None, None))
        self.patch(toolcheck, 'probe', side_effect=lambda *a, **k: (True, ['9.9.9']))

    def doctor(self, *flags):
        """The report of `doctor`, with the tools whose version ran, sorted."""
        self.version_runs.clear()
        code, out = self.ap('doctor', '--json', *flags)
        self.assertEqual(code, 0, out)
        return out, sorted(self.version_runs)

    def test_a_second_doctor_starts_no_version_process(self):
        first, ran = self.doctor()
        self.assertEqual(ran, [self.ROUTER, self.CODEX, self.RUNNER])
        second, ran = self.doctor()
        self.assertEqual(ran, [])
        for report in (first, second):
            self.assertEqual(report['cli']['version'], VERSIONS[self.RUNNER])
            self.assertEqual(report['router']['version'], VERSIONS[self.ROUTER])
            self.assertTrue(report['cli']['plan_review'])
            self.assertTrue(report['reviews']['codex']['usable'])

    def test_a_changed_tool_file_starts_one_version_process_for_that_tool(self):
        self.doctor()
        self.upgrade(self.CODEX, 'codex-cli 0.100.0')
        report, ran = self.doctor()
        self.assertEqual(ran, [self.CODEX])
        self.assertEqual(report['reviews']['codex']['reason'], 'codex is older than 0.130.0')
        self.upgrade(self.RUNNER, NEXT[self.RUNNER])
        report, ran = self.doctor()
        self.assertEqual((ran, report['cli']['version']), ([self.RUNNER], NEXT[self.RUNNER]))

    def test_the_setup_commands_read_each_version_again(self):
        self.doctor()
        for name in (self.RUNNER, self.ROUTER, self.CODEX):
            self.versions[name] += ' again'  # the same file, as behind a version manager
        report, ran = self.doctor()
        self.assertEqual((ran, report['cli']['version']), ([], VERSIONS[self.RUNNER]))
        report, ran = self.doctor('--setup')
        self.assertEqual(ran, [self.ROUTER, self.CODEX, self.RUNNER])
        self.assertEqual(report['cli']['version'], VERSIONS[self.RUNNER] + ' again')
        self.assertEqual(report['router']['version'], VERSIONS[self.ROUTER] + ' again')
        self.assertEqual(self.doctor()[1], [])  # and the cache has them

    def test_tools_and_setup_check_update_the_cache(self):
        for command in ('tools', 'setup-check'):
            with self.subTest(command=command):
                self.doctor()
                for name in (self.RUNNER, self.ROUTER, self.CODEX):
                    self.versions[name] = f'{VERSIONS[name]} of {command}'
                self.version_runs.clear()
                code, out = self.ap(command)
                self.assertEqual(code, 0, out)
                self.assertEqual(sorted(n for n in self.version_runs
                                        if n in (self.RUNNER, self.ROUTER, self.CODEX)),
                                 [self.ROUTER, self.CODEX, self.RUNNER])
                report, ran = self.doctor()
                self.assertEqual(ran, [])
                self.assertEqual(report['cli']['version'], f'{VERSIONS[self.RUNNER]} of {command}')

    def test_setup_check_starts_no_router_for_a_repository_without_one(self):
        (self.repo / '.ralphex/config').write_text('# ralphex configuration\n', encoding='utf-8')
        self.version_runs.clear()
        code, out = self.ap('setup-check')
        self.assertEqual(code, 0, out)
        self.assertNotIn(self.ROUTER, self.version_runs)

    def test_a_failed_version_run_is_not_kept(self):
        self.codes[self.RUNNER] = 1
        program = str(self.bin / f'{self.RUNNER}{EXE}')
        for _ in range(2):
            self.assertEqual(updates.tool_info(program)['version'], VERSIONS[self.RUNNER])
        self.assertEqual(self.version_runs, [self.RUNNER] * 2)
        self.codes.clear()
        for _ in range(2):
            self.assertTrue(capabilities.runner_has_plan_review(program))
        self.assertEqual(self.version_runs, [self.RUNNER] * 3)

    def test_a_state_folder_that_cannot_be_written_only_runs_the_version_again(self):
        self.patch(common, 'write_json', side_effect=OSError('read only'))
        for _ in range(2):
            self.assertEqual(updates.tool_info(self.CODEX)['version'], VERSIONS[self.CODEX])
        self.assertEqual(self.version_runs, [self.CODEX] * 2)

OLD_NAME = ('ralphex', '', 'old_name', 'removed')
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

    def test_a_key_that_the_user_sets_gets_no_question_about_its_value(self):
        self.changes()
        self.upgrade_runner()
        self.assertEqual(self.slots(self.changes()), [CHOICE, DEFAULT, NEW_NAME])
        self.local('iteration_delay_ms = 5000\nexternal_review_tool = codex\n')
        mine = self.glob('new_name = y\n')
        self.assertEqual(self.slots(self.changes()), [CHOICE])  # a new choice stays
        mine.write_text('# new_name = y\n[other]\niteration_delay_ms = 1\n', encoding='utf-8')
        self.assertEqual(self.slots(self.changes()), [CHOICE, NEW_NAME])

    def test_a_removed_setting_is_required_one_time_for_each_file(self):
        self.changes()
        local = self.local(f'old_name = {SECRETS[2]}\n')
        self.assertEqual(self.changes(), [])  # the tool did not change
        self.upgrade_runner()
        first, = [c for c in self.changes() if c['kind'] == 'removed']
        self.assertEqual((self.slots([first]), first['file']), ([OLD_NAME], str(local)))
        self.assertEqual((first['old_value'], first['new_value'], first['candidates'],
                          first['version']), ('x', None, ['new_name'], 'v1.7.0-windows.6'))
        mine = self.glob('old_name = 2\n')
        both = [c for c in self.changes() if c['kind'] == 'removed']
        self.assertEqual(sorted(c['file'] for c in both), sorted([str(local), str(mine)]))
        self.assertEqual(len({c['id'] for c in both}), 2)
        self.assertEqual([i['item'] for i in self.required()],
                         [f"config:{c['id']}" for c in both])

    def test_keep_stays_for_that_file_only(self):
        self.changes()
        local = self.local('old_name = 1\n')
        self.upgrade_runner()
        kept, = [c for c in self.changes() if c['kind'] == 'removed']
        left = self.changes(f"{kept['id']}=keep")
        self.assertNotIn(OLD_NAME, self.slots(left))
        self.assertEqual(self.required(), [])
        self.assertNotIn(OLD_NAME, self.slots(self.changes()))  # asked one time
        # another repository, set up after the upgrade, and the global file are asked
        self.here = self.tmp / 'other'
        other = self.local('old_name = 1\n')
        mine = self.glob('old_name: 2\n')
        found = [c for c in self.changes() if c['kind'] == 'removed']
        self.assertEqual(sorted(c['file'] for c in found), sorted([str(other), str(mine)]))
        self.assertNotIn(kept['id'], [c['id'] for c in found])
        self.here = self.repo
        self.assertEqual(local, self.repo / '.ralphex/config')
        self.assertEqual([c['file'] for c in self.changes() if c['kind'] == 'removed'],
                         [str(mine)])

    def test_a_removed_line_closes_when_it_is_gone_and_not_by_applied_alone(self):
        self.changes()
        local = self.local('old_name = 1\n')
        self.upgrade_runner()
        ident = self.required()
        self.assertEqual(ident, [])  # no detection yet: the record is the old one
        change, = [c for c in self.changes() if c['kind'] == 'removed']
        self.assertIn(OLD_NAME, self.slots(self.changes(f"{change['id']}=applied")))
        local.write_text('# old_name = 1\n', encoding='utf-8')
        self.assertEqual(self.required(), [])
        self.assertNotIn(OLD_NAME, self.slots(self.changes(f"{change['id']}=applied")))

    def test_a_valid_setup_with_no_record_gets_no_question(self):
        self.local('plan_model = opus\n')
        self.glob('iteration_delay_ms = 5\n')
        self.assertEqual(self.changes(), [])
        self.assertEqual(self.loaded(), ['ralphex'])  # no router file has a setting
        self.assertEqual(self.required(), [])

    def test_a_proven_bad_value_is_required(self):
        local = self.local(f'iteration_delay_ms = {SECRETS[2]}\n')
        self.verdicts['ralphex'] = runner_error('iteration_delay_ms')
        change, = self.changes()
        self.assertEqual((self.slots([change]), change['file']), ([BAD_DELAY], str(local)))
        self.assertEqual((change['new_value'], change['version']), ('2000', 'v1.7.0-windows.5'))
        item, = self.required()
        self.assertEqual(item['item'], f"config:{change['id']}")
        self.assertIn(f'ralphex cannot read iteration_delay_ms in {local}', item['text'])
        self.assertNotIn(SECRETS[2], json.dumps(item))
        self.assertNotIn(SECRETS[2], templaterecord.record_path().read_text(encoding='utf-8'))

    def test_the_error_names_the_file_with_the_bad_value(self):
        mine = self.glob('iteration_delay_ms = x\n')
        local = self.local('iteration_delay_ms = 5\n')
        self.verdicts['ralphex'] = runner_error('iteration_delay_ms', 'global')
        change, = self.changes()
        self.assertEqual(change['file'], str(mine))
        mine.write_text('# gone\n', encoding='utf-8')
        local.write_text('iteration_delay_ms = x\n', encoding='utf-8')
        self.verdicts['ralphex'] = runner_error('iteration_delay_ms')
        change, = self.changes()
        self.assertEqual(change['file'], str(local))

    def test_an_answer_that_names_no_user_key_proves_nothing(self):
        self.local('plan_model = opus\n')
        broken = 'error: load config: load values: parse local config: parse config: key-value ' \
                 'delimiter not found: invalid plan_model'
        for number, verdict in enumerate((runner_error('wait_on_limit'), ('', broken),
                                          ('panic: runtime error', ''), ('', ''))):
            with self.subTest(verdict=verdict):
                self.verdicts['ralphex'] = verdict
                self.upgrade('ralphex.windows', f'ralphex v1.7.{number + 1}',
                             fixture('ralphex-template-old'))
                self.assertEqual(self.changes(), [])
                self.assertEqual(self.loaded(), ['ralphex'])
                self.assertEqual(self.required(), [])

    def test_the_check_runs_one_time_for_each_repository_and_version(self):
        self.local('plan_model = opus\n')
        self.changes()
        self.changes()
        self.assertEqual(self.loaded(), ['ralphex'])
        self.local('plan_model = sonnet\nother = 1\n')
        self.changes()
        self.assertEqual(self.loaded(), [])  # valid: no change of a file runs it again
        self.upgrade_runner()
        self.changes()
        self.assertEqual(self.loaded(), ['ralphex'])
        self.here = self.tmp / 'other'
        self.local('plan_model = opus\n')
        self.changes()
        self.assertEqual(self.loaded(), ['ralphex'])

    def test_it_runs_again_only_while_a_value_is_bad_and_a_file_changed(self):
        local = self.local('iteration_delay_ms = x\n')
        self.verdicts['ralphex'] = runner_error('iteration_delay_ms')
        self.changes()
        self.assertEqual(self.slots(self.changes()), [BAD_DELAY])
        self.assertEqual(self.loaded(), ['ralphex'])
        # an unknown answer and a tool that does not run keep the change open
        local.write_text('iteration_delay_ms = xx\n', encoding='utf-8')
        self.verdicts['ralphex'] = configvalid.NotRun()
        self.assertEqual(self.slots(self.changes()), [BAD_DELAY])
        self.assertEqual(self.slots(self.changes()), [BAD_DELAY])
        self.assertEqual(self.loaded(), ['ralphex'] * 2)  # nothing was recorded
        self.verdicts['ralphex'] = ('', '')
        self.assertEqual(self.slots(self.changes()), [BAD_DELAY])
        self.assertEqual(self.slots(self.changes()), [BAD_DELAY])
        self.assertEqual(self.loaded(), ['ralphex'])
        local.write_text('iteration_delay_ms = 7000\n', encoding='utf-8')
        del self.verdicts['ralphex']
        self.assertEqual(self.changes(), [])
        self.assertEqual(self.loaded(), ['ralphex'])
        self.assertEqual(self.required(), [])

    def test_a_check_that_names_another_key_closes_the_old_one(self):
        local = self.local('iteration_delay_ms = x\nwait_on_limit = y\n')
        self.verdicts['ralphex'] = runner_error('iteration_delay_ms')
        self.changes()
        local.write_text('iteration_delay_ms = 5\nwait_on_limit = y\n', encoding='utf-8')
        self.verdicts['ralphex'] = runner_error('wait_on_limit')
        self.assertEqual(self.slots(self.changes()), [('ralphex', '', 'wait_on_limit', 'invalid')])

    def test_a_line_that_is_gone_closes_a_bad_value_without_a_check(self):
        local = self.local('iteration_delay_ms = x\n')
        self.verdicts['ralphex'] = runner_error('iteration_delay_ms')
        self.changes()
        local.write_text('# iteration_delay_ms = x\n', encoding='utf-8')
        self.assertEqual(self.required(), [])
        self.assertEqual(self.changes(), [])

    def test_a_bad_value_cannot_be_kept_and_applied_alone_does_not_close_it(self):
        local = self.local('iteration_delay_ms = x\n')
        self.verdicts['ralphex'] = runner_error('iteration_delay_ms')
        change, = self.changes()
        code, out = self.ap('config-changes', '--answer', f"{change['id']}=keep")
        self.assertEqual((code, out['error'], out['ids']),
                         (1, 'answer_not_allowed', [change['id']]))
        self.assertEqual(self.slots(self.changes(f"{change['id']}=applied")), [BAD_DELAY])
        self.assertEqual(len(self.required()), 1)
        local.write_text('iteration_delay_ms = 5\n', encoding='utf-8')
        del self.verdicts['ralphex']
        self.assertEqual(self.changes(f"{change['id']}=applied"), [])

    def test_a_removed_key_with_a_bad_value_shows_only_as_invalid(self):
        self.changes()
        self.local('old_name = 1\n')
        self.upgrade_runner()
        self.verdicts['ralphex'] = runner_error('old_name')
        found = [c for c in self.changes() if c['key'] == 'old_name']
        self.assertEqual([c['kind'] for c in found], ['invalid'])
        self.assertEqual((found[0]['old_value'], found[0]['candidates']), ('x', ['new_name']))
        self.assertEqual(len(self.required()), 1)

    def test_a_router_value_is_checked_and_keeps_its_section(self):
        local = self.local(f'[agrouter]\ntimeout = {SECRETS[2]}\n', '.agrouter/config')
        self.verdicts['agrouter'] = router_error('agrouter', 'timeout')
        change, = self.changes()
        self.assertEqual(self.slots([change]), [('agrouter', 'agrouter', 'timeout', 'invalid')])
        self.assertEqual(change['file'], str(local))
        self.assertEqual(self.loads[0]['argv'][1:], ['--api-key=', '-p', 'config check'])
        item, = self.required()
        self.assertIn('[agrouter] timeout', item['text'])

    def test_a_repository_without_the_router_starts_no_router_for_the_changes(self):
        self.local('plan_model = opus\n')
        self.version_runs.clear()
        code, out = self.ap('config-changes')
        self.assertEqual((code, out['versions']['agrouter']), (0, None))
        self.assertNotIn('agrouter', self.version_runs + self.reads)

    def test_a_repository_without_the_router_has_no_router_check_or_change(self):
        self.changes()
        self.local('plan_model = opus\n')  # a direct runner config
        self.glob('[agrouter]\ntimeout = x\n', 'agrouter/config')
        self.verdicts['agrouter'] = router_error('agrouter', 'timeout', 'global')
        self.upgrade('agrouter', NEXT['agrouter'], fixture('agrouter-template-new'))
        self.assertEqual(self.changes(), [])
        self.assertEqual(self.loaded(), ['ralphex'])
        self.local('claude_command = agrouter\n')
        self.assertIn(('agrouter', 'agrouter', 'timeout', 'invalid'), self.slots(self.changes()))

    def test_a_response_time_that_the_driver_cannot_parse(self):
        mine = self.write(self.tmp / 'autopilot.config',
                          '[timeouts]\ndecide = soon\ndraft.remind = 5m\nother = soon\n')
        change, = self.changes()
        self.assertEqual(self.slots([change]), [('autopilot', 'timeouts', 'decide', 'invalid')])
        self.assertEqual((change['file'], change['new_value']), (str(mine), '1h'))
        self.assertEqual(len(self.required()), 1)
        self.assertEqual(self.loads, [])
        local = self.local('[timeouts]\ndecide = 2h\n', '.autopilot/config')
        self.assertEqual(self.changes(), [])  # the value that the driver reads is good
        local.write_text('[timeouts]\ndecide.remind = then\n', encoding='utf-8')
        self.assertEqual([c['key'] for c in self.changes()], ['decide', 'decide.remind'])
        mine.write_text('[timeouts]\ndecide = never\n', encoding='utf-8')
        local.write_text('', encoding='utf-8')
        self.assertEqual(self.changes(f"{change['id']}=applied"), [])

    def test_the_gate_starts_no_process_and_writes_nothing(self):
        self.local('old_name = 1\nplan_model = opus\n')
        refuse = AssertionError('the gate started a process')
        with mock.patch.object(subprocess, 'Popen', side_effect=refuse), \
                mock.patch.object(common, 'run_quiet', side_effect=refuse), \
                mock.patch.object(configvalid, 'run_tool', side_effect=refuse):
            self.assertEqual(self.required(), [])
        self.assertFalse(templaterecord.record_path().exists())
        self.changes()
        self.upgrade_runner()
        self.changes()
        before = templaterecord.record_path().read_bytes()
        with mock.patch.object(subprocess, 'Popen', side_effect=refuse), \
                mock.patch.object(common, 'run_quiet', side_effect=refuse), \
                mock.patch.object(configvalid, 'run_tool', side_effect=refuse):
            item, = self.required()
        self.assertIn('removed the setting old_name', item['text'])
        self.assertEqual(templaterecord.record_path().read_bytes(), before)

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

    def test_a_form_that_the_driver_cannot_remove_starts_no_ralphex(self):
        for text in ('claude_args = a \\\nvcs_command = evil\n',
                     'plan_model = a\rnotify_channels = telegram\n',
                     'plan_model = a\u2028"vcs_command" : evil\n'):
            with self.subTest(text=text):
                path = self.repo / '.ralphex/config'
                path.parent.mkdir(exist_ok=True)
                path.write_bytes(text.encode('utf-8'))
                self.assertEqual(self.changes(), [])
                self.assertEqual(self.loaded(), [])
        self.local('plan_model = a\n')  # nothing was recorded, so the good file is checked
        self.changes()
        self.assertEqual(self.loaded(), ['ralphex'])

    def test_files_with_nothing_to_load_start_nothing_until_a_setting_comes(self):
        local = self.local('# plan_model = opus\nnotify_channels =\n')
        self.changes()
        self.assertEqual(self.loaded(), [])
        local.write_text('plan_model = opus\n', encoding='utf-8')
        self.changes()
        self.assertEqual(self.loaded(), ['ralphex'])

    def test_a_config_that_is_no_file_starts_nothing(self):
        folder = self.repo / 'a-folder'
        folder.mkdir()
        files = [self.glob('plan_model = opus\n'), folder]
        with self.assertRaises(configvalid.NotRun):
            configvalid.check('ralphex', 'ralphex.windows', files)
        self.assertEqual(self.loaded(), [])


class Findings(unittest.TestCase):
    def test_the_errors_of_ralphex(self):
        found = configvalid.runner_findings
        self.assertEqual(found(*VALID['ralphex']), [])
        for line, expected in (
                ('parse global config: invalid executor "x": must be "" or "codex"',
                 ('global', '', 'executor')),
                ('parse local config: invalid wait_on_limit: time: invalid duration "x"',
                 ('local', '', 'wait_on_limit'))):
            with self.subTest(line=line):
                self.assertEqual(found('', f'error: load config: load values: {line}'),
                                 [expected])
        self.assertEqual(found('error: load config: load colors: parse local config: invalid '
                               'color_task: hex color must start with #', ''),
                         [('local', '', 'color_task')])
        self.assertIsNone(found('', 'error: load config: create config dir: permission denied'))
        self.assertIsNone(found('ralphex v1.7.0\n', ''))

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


class DoctorChanges(UserCase):
    """doctor runs the detection and puts the changes into the gate."""

    def setUp(self):
        super().setUp()
        self.local('# ralphex configuration\n')
        self.local('# autopilot repository config\n', '.autopilot/config')
        self.patch(doctor, 'list_sessions', return_value=[])
        self.patch(tools, 'remote_of', return_value=(None, None, None))
        self.patch(toolcheck, 'probe', side_effect=lambda *a, **k: (True, ['9.9.9']))

    def report(self):
        code, out = self.ap('doctor', '--json')
        self.assertEqual(code, 0, out)
        found = {kind: [i for i in out['setup_gate'][kind] if i['item'].startswith('config:')]
                 for kind in ('required', 'optional')}
        return out, found

    def test_optional_changes_keep_the_setup_ready(self):
        before, found = self.report()
        self.assertEqual(found, {'required': [], 'optional': []})
        self.assertEqual(before['setup_case'], 'ready', before['setup_gate'])
        self.upgrade_runner()
        after, found = self.report()  # doctor ran the detection
        self.assertEqual(found['required'], [])
        self.assertEqual([i['item'].split(':')[3:5] for i in found['optional']],
                         [['external_review_tool', 'choice'], ['iteration_delay_ms', 'default'],
                          ['new_name', 'new']])
        self.assertIn('v1.7.0-windows.6 has a new setting new_name', found['optional'][2]['text'])
        self.assertEqual(after['setup_case'], 'ready')
        self.assertTrue(after['setup_gate']['ready'])

    def check(self):
        """The config rows of `setup-check`."""
        code, out = self.ap('setup-check')
        self.assertEqual(code, 0, out)
        return {i['item'].split(':')[0]: i for i in out['items']
                if i['item'].startswith('config')}

    def test_setup_check_lists_the_recorded_changes_and_loads_no_config(self):
        self.assertTrue(self.check()['config_changes']['ready'])
        local = self.local('# ralphex configuration\niteration_delay_ms = x\n')
        self.upgrade_runner()
        self.verdicts['ralphex'] = runner_error('iteration_delay_ms')
        self.assertTrue(self.check()['config_changes']['ready'])  # nothing detected yet
        self.assertEqual(self.loaded(), [])
        self.report()
        row = self.check()['config']
        self.assertEqual((row['required'], row['ready']), (True, False))
        self.assertIn('ralphex cannot read iteration_delay_ms', row['text'])
        local.write_text('# ralphex configuration\niteration_delay_ms = 5\n', encoding='utf-8')
        del self.verdicts['ralphex']
        self.changes()  # it checks the corrected file again
        self.assertTrue(self.check()['config_changes']['ready'])

    def test_a_removed_setting_and_a_bad_value_are_required(self):
        self.report()
        self.local('# ralphex configuration\nold_name = 1\niteration_delay_ms = x\n')
        self.upgrade_runner()
        self.verdicts['ralphex'] = runner_error('iteration_delay_ms')
        out, found = self.report()
        self.assertEqual([i['item'].split(':')[3:5] for i in found['required']],
                         [['iteration_delay_ms', 'invalid'], ['old_name', 'removed']])
        self.assertEqual((out['setup_case'], out['setup_gate']['ready']), ('problems', False))
        with self.assertRaises(SystemExit), contextlib.redirect_stdout(io.StringIO()) as refusal:
            gate.require_ready(str(self.repo))
        self.assertIn('removed the setting old_name', refusal.getvalue())
        self.assertNotIn(SECRETS[2], refusal.getvalue())


if __name__ == '__main__':
    unittest.main()
