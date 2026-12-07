"""Story 20: the record of the config templates, the cached tool versions and the changes after a
new version.

Every test uses temporary home, config and state folders and a PATH with placeholder programs.
The version runs, the login checks and the template reads are patched: no installed tool starts,
and no test reads a real config.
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
from autopilot_driver import (capabilities, cli, common, configchanges, doctor,  # noqa: E402
                              templaterecord, templates, toolcheck, tools, updates)

FIXTURES = ROOT / 'tests/fixtures'
EXE = '.cmd' if os.name == 'nt' else ''
VERSIONS = {'ralphex.windows': 'ralphex v1.7.0-windows.5', 'agrouter': 'agrouter v1.0.2',
            'codex': 'codex-cli 0.169.0', 'claude': '2.1.0 (Claude Code)', 'git': 'git 2.44.0'}
NEXT = {'ralphex.windows': 'ralphex v1.7.0-windows.6', 'agrouter': 'agrouter v1.1.0'}
SECRETS = ('sk-user-classifier-key', '110201543:AAH-user-token', 'model-of-the-user')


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
        self.template = {'ralphex': fixture('ralphex-template-old'),
                         'agrouter': fixture('agrouter-template-old'),
                         'autopilot': templates.autopilot_template()}
        for name in self.versions:
            self.program(name)
        self.manifest = self.tmp / 'plugin.json'
        self.autopilot_version('2.0.0')
        self.patch(configchanges, 'MANIFEST', new=self.manifest)
        self.patch(common, 'run_quiet', side_effect=self.run_tool)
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


if __name__ == '__main__':
    unittest.main()
