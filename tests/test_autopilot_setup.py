"""Story 20: the global config helpers, `AP classifier` and the setup state of `doctor`.

Every test uses temporary home, config and state folders. No test reads a real config, starts
agrouter or needs a key. The template is a copy of the agrouter v1.0.2 defaults.
"""
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
from autopilot_driver import cli, ini, setupcli, templates, userconfig  # noqa: E402
from test_autopilot_gate import DoctorCase, KEY as GATE_KEY, TOKEN  # noqa: E402

TEMPLATE = (ROOT / 'tests/fixtures/agrouter-template.config').read_text(encoding='utf-8')
KEY = 'sk-config-secret-123'
ENV_KEY = 'sk-env-secret-456'
PROVIDERS = ('typesafe', 'openai')
POSIX = os.name != 'nt'


def wanted(provider):
    """The active lines that `--provider` makes in a file with no active line."""
    return [('agrouter', 'classifier_provider', provider),
            (f'classifier.{provider}', 'api_key', '')]


def mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


class SetupCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='ap-setup-')).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.home, work = self.tmp / 'home', self.tmp / 'work'
        self.home.mkdir()
        work.mkdir()
        env = mock.patch.dict(os.environ, {
            'HOME': str(self.home), 'USERPROFILE': str(self.home),
            'AGROUTER_CONFIG_DIR': str(self.tmp / 'agrouter'),
            'RALPHEX_CONFIG_DIR': str(self.tmp / 'ralphex'),
            'AUTOPILOT_CONFIG': str(self.tmp / 'autopilot.config'),
            'AUTOPILOT_STATE_DIR': str(self.tmp / 'state')})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop('AGROUTER_CLASSIFIER_API_KEY', None)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(work)
        self.work = work
        patch = mock.patch.object(templates, 'router_template', return_value=TEMPLATE)
        self.template = patch.start()
        self.addCleanup(patch.stop)
        self.installed(True)
        self.path = self.tmp / 'agrouter' / 'config'

    def installed(self, yes):
        """Say whether agrouter is on PATH; every other lookup stays real."""
        real = shutil.which

        def which(name, *args, **kwargs):
            if name == 'agrouter':
                return 'agrouter' if yes else None
            return real(name, *args, **kwargs)
        patch = mock.patch.object(setupcli.shutil, 'which', which)
        patch.start()
        self.addCleanup(patch.stop)

    def ap(self, *argv):
        """(exit code, JSON output, raw output) of `AP classifier`."""
        args = cli.build_parser().parse_args(['classifier', *argv])
        out, code = io.StringIO(), 0
        with contextlib.redirect_stdout(out):
            try:
                args.fn(args)
            except SystemExit as exc:
                code = exc.code
        return code, json.loads(out.getvalue()), out.getvalue()

    def write(self, text, path=None, file_mode=None):
        path = path or self.path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode('utf-8'))
        if file_mode is not None:
            os.chmod(path, file_mode)
        return path

    def text(self, path=None):
        return (path or self.path).read_bytes().decode('utf-8')

    def active(self, path=None):
        return list(ini.ini_active(self.text(path)))

    def git_init(self, folder):
        folder.mkdir(parents=True, exist_ok=True)
        subprocess.run(['git', 'init', '-q'], cwd=folder, check=True)


class NewAndTemplateFiles(SetupCase):
    def check_new_file(self, provider, out):
        self.assertTrue(out['ok'])
        self.assertTrue(out['changed'])
        self.assertEqual(self.active(), wanted(provider))
        # activated in place: the template with no line added
        lines, template = self.text().splitlines(), TEMPLATE.splitlines()
        self.assertEqual(len(lines), len(template))
        changed = [new for new, old in zip(lines, template) if new != old]
        self.assertEqual(sorted(changed), sorted([
            '[agrouter]', f'classifier_provider = {provider}', f'[classifier.{provider}]',
            'api_key =']))
        self.assertEqual(out['section'], f'classifier.{provider}')
        self.assertEqual(lines[out['line'] - 1], 'api_key =')

    def test_a_missing_file_gets_the_commented_template_with_the_provider_lines(self):
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                shutil.rmtree(self.path.parent, ignore_errors=True)
                code, out, _ = self.ap('--provider', provider)
                self.assertEqual(code, 0)
                self.assertEqual(out['path'], str(self.path))
                self.check_new_file(provider, out)
                if POSIX:
                    self.assertEqual(mode(self.path), 0o600)
                    self.assertEqual(mode(self.path.parent), 0o700)

    def test_an_empty_file_is_filled_and_gets_mode_0600(self):
        for provider in PROVIDERS:
            for content in ('', '\n  \n'):
                with self.subTest(provider=provider, content=content):
                    self.write(content, file_mode=0o644)
                    code, out, _ = self.ap('--provider', provider)
                    self.assertEqual(code, 0)
                    self.check_new_file(provider, out)
                    if POSIX:
                        self.assertEqual(mode(self.path), 0o600)

    def test_a_commented_template_is_activated_in_place(self):
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                self.write(TEMPLATE, file_mode=0o600)
                code, out, _ = self.ap('--provider', provider)
                self.assertEqual(code, 0)
                self.check_new_file(provider, out)
                self.template.assert_not_called()
                if POSIX:
                    self.assertEqual(mode(self.path), 0o600)

    def test_the_default_path_is_in_the_home_folder(self):
        del os.environ['AGROUTER_CONFIG_DIR']
        path = self.home / '.config' / 'agrouter' / 'config'
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                shutil.rmtree(path.parent, ignore_errors=True)
                code, out, _ = self.ap('--provider', provider)
                self.assertEqual((code, out['path']), (0, str(path)))
                self.assertEqual(self.active(path), wanted(provider))
                if POSIX:
                    self.assertEqual(mode(path), 0o600)
                    self.assertEqual(mode(path.parent), 0o700)
        self.assertFalse(self.path.exists())

    def test_a_commented_old_key_stays_in_the_template(self):
        self.write(TEMPLATE.replace('# api_key =\n', f'# api_key = {KEY}\n', 1))
        code, _, raw = self.ap('--provider', 'typesafe')
        self.assertEqual(code, 0)
        self.assertIn(f'# api_key = {KEY}\napi_key =\n', self.text())
        self.assertEqual(self.active(), wanted('typesafe'))
        self.assertNotIn(KEY, raw)


class FilesWithContent(SetupCase):
    CONTENT = ('# my router\r\n'
               '[cli.codex]\r\n'
               'enabled = false\r\n'
               '; keep me\n'
               '[model.claude-opus-5-5]\n'
               'enabled = false')  # no newline at the end

    def test_active_content_keeps_every_line(self):
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                self.write(self.CONTENT, file_mode=0o640)
                code, out, _ = self.ap('--provider', provider)
                self.assertEqual(code, 0)
                new = self.text()
                self.assertTrue(new.startswith(self.CONTENT + '\r\n'), repr(new))
                self.assertEqual(self.active()[2:], wanted(provider))
                self.assertEqual(new.split('\n')[out['line'] - 1].strip(), 'api_key =')
                self.template.assert_not_called()
                if POSIX:
                    self.assertEqual(mode(self.path), 0o640)

    def test_a_missing_line_goes_into_its_active_section(self):
        self.write('[agrouter]\ntimeout = 60s\n# note\n[cli.codex]\nenabled = false\n'
                   f'[classifier.openai]\napi_key = {KEY}\n')
        code, out, _ = self.ap('--provider', 'openai')
        self.assertEqual(code, 0)
        self.assertEqual(self.text(), '[agrouter]\ntimeout = 60s\nclassifier_provider = openai\n'
                                      '# note\n[cli.codex]\nenabled = false\n'
                                      f'[classifier.openai]\napi_key = {KEY}\n')
        self.assertEqual(out['line'], 8)
        self.assertTrue(out['key_set'])

    def test_a_template_with_active_lines_only_gets_new_lines(self):
        self.write(TEMPLATE + '[cli.codex]\nenabled = false\n')
        code, _, _ = self.ap('--provider', 'typesafe')
        self.assertEqual(code, 0)
        self.assertTrue(self.text().startswith(TEMPLATE + '[cli.codex]\nenabled = false\n'))
        self.assertEqual(self.active()[1:], wanted('typesafe'))

    def test_a_new_section_does_not_join_a_continued_value(self):
        self.write('[agrouter]\nrouting_policy = cheap \\\n')
        code, _, _ = self.ap('--provider', 'typesafe')
        self.assertEqual(code, 0)
        self.assertEqual(self.active(), [('agrouter', 'routing_policy', 'cheap '),
                                         *wanted('typesafe')])

    def test_a_provider_change_keeps_the_old_key(self):
        before = ('[agrouter]\nclassifier_provider = typesafe\n'
                  f'[classifier.typesafe]\napi_key = {KEY}\n')
        self.write(before)
        code, out, raw = self.ap('--provider', 'openai')
        self.assertEqual(code, 0)
        self.assertEqual(self.text(), before.replace('= typesafe', '= openai')
                         + '\n[classifier.openai]\napi_key =\n')
        self.assertEqual((out['provider'], out['key_set']), ('openai', False))
        self.assertNotIn(KEY, raw)
        # and back: the old key is there again
        code, out, raw = self.ap('--provider', 'typesafe')
        self.assertEqual((code, out['provider'], out['key_set']), (0, 'typesafe', True))
        self.assertIn(f'api_key = {KEY}\n', self.text())
        self.assertNotIn(KEY, raw)

    def test_a_second_run_changes_nothing(self):
        for start in (None, TEMPLATE, self.CONTENT):
            for provider in PROVIDERS:
                with self.subTest(start=(start or 'missing')[:20], provider=provider):
                    shutil.rmtree(self.path.parent, ignore_errors=True)
                    if start:
                        self.write(start)
                    self.ap('--provider', provider)
                    first = self.path.read_bytes()
                    code, out, _ = self.ap('--provider', provider)
                    self.assertEqual((code, out['changed']), (0, False))
                    self.assertEqual(self.path.read_bytes(), first)


class ReadingAndOutput(SetupCase):
    def test_the_read_form_reports_the_provider_and_where_it_comes_from(self):
        code, out, _ = self.ap()
        self.assertEqual(code, 0)
        self.assertEqual((out['provider'], out['provider_source'], out['repo_provider']),
                         ('typesafe', 'default', None))
        self.assertEqual((out['key_set'], out['key_source'], out['env_key_set']),
                         (False, None, False))
        self.assertEqual((out['exists'], out['changed'], out['line']), (False, False, None))
        self.assertFalse(self.path.parent.exists())
        self.write('[agrouter]\nclassifier_provider = openai\n'
                   f'[classifier.openai]\napi_key = "{KEY}"\n')
        code, out, _ = self.ap()
        self.assertEqual((out['provider'], out['provider_source'], out['repo_provider']),
                         ('openai', 'global', None))
        self.assertEqual((out['key_set'], out['key_source'], out['line']), (True, 'config', 4))
        self.git_init(self.work)
        self.write('[agrouter]\nclassifier_provider = typesafe\n',
                   path=self.work / '.agrouter' / 'config')
        code, out, _ = self.ap()
        self.assertEqual((out['provider'], out['provider_source'], out['repo_provider']),
                         ('typesafe', 'repository', 'typesafe'))
        self.assertEqual((out['key_set'], out['section']), (False, 'classifier.typesafe'))

    def test_an_empty_key_is_no_key(self):
        self.write('[classifier.typesafe]\napi_key = ""\n')
        _, out, _ = self.ap()
        self.assertEqual((out['key_set'], out['key_source']), (False, None))

    def test_no_output_holds_a_key(self):
        os.environ['AGROUTER_CLASSIFIER_API_KEY'] = ENV_KEY
        self.write(f'[classifier.typesafe]\napi_key = {KEY}\n'
                   f'[classifier.openai]\napi_key = {KEY}\n')
        for argv in ((), ('--provider', 'openai'), ('--provider', 'typesafe')):
            with self.subTest(argv=argv):
                code, out, raw = self.ap(*argv)
                self.assertEqual(code, 0)
                self.assertEqual((out['key_set'], out['key_source'], out['env_key_set']),
                                 (True, 'env', True))
                self.assertNotIn(KEY, raw)
                self.assertNotIn(ENV_KEY, raw)

    def test_a_file_that_is_not_utf_8_is_an_error_without_its_text(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_bytes(b'[classifier.typesafe]\napi_key = \xff' + KEY.encode())
        for argv in ((), ('--provider', 'typesafe')):
            with self.subTest(argv=argv):
                code, out, raw = self.ap(*argv)
                self.assertEqual(code, 1)
                self.assertIn(str(self.path), out['error'])
                self.assertNotIn(KEY, raw)

    def test_the_output_names_the_path_the_line_and_the_editor(self):
        code, out, _ = self.ap('--provider', 'typesafe')
        self.assertEqual(code, 0)
        self.assertEqual(out['path'], str(self.path))
        self.assertEqual(out['line'], userconfig.line_of(self.text(), 'classifier.typesafe',
                                                         'api_key'))
        self.assertEqual(out['editor'], userconfig.editor_command(self.path, out['line']))

    def test_the_editor_command_of_each_system(self):
        def only(*names):
            return lambda name: f'/usr/bin/{name}' if name in names else None
        path = '/home/u/.config/agrouter/config'
        spaced = '/Users/a b/.config/agrouter/config'
        cases = (
            ('linux', only('nano', 'vim', 'vi'), path, 7, f'nano +7 {path}'),
            ('linux', only('vim', 'vi'), path, 7, f'vim +7 {path}'),
            ('darwin', only('vi'), spaced, 12, f"vi +12 '{spaced}'"),
            ('darwin', only('nano'), path, None, f'nano {path}'),
            ('linux', only(), path, 7, None),
            ('win32', only(), r'C:\Users\a b\.config\agrouter\config', 7,
             r'notepad "C:\Users\a b\.config\agrouter\config"'),
        )
        for system, which, target, line, expected in cases:
            with self.subTest(system=system, expected=expected):
                self.assertEqual(userconfig.editor_command(target, line, system, which), expected)


class Refusals(SetupCase):
    def test_a_target_inside_a_repository_is_refused(self):
        repo = self.tmp / 'dotfiles'
        self.git_init(repo)
        os.environ['AGROUTER_CONFIG_DIR'] = str(repo / 'agrouter')
        target = repo / 'agrouter' / 'config'
        code, out, _ = self.ap('--provider', 'typesafe')
        self.assertEqual(code, 1)
        self.assertIn('edit the file by hand', out['error'])
        self.assertFalse(target.parent.exists())
        self.write('[agrouter]\n', path=target)
        code, _, _ = self.ap('--provider', 'openai')
        self.assertEqual((code, self.text(target)), (1, '[agrouter]\n'))
        self.assertEqual(self.ap()[0], 0)  # the read form works there

    def test_a_link_into_a_repository_is_refused(self):
        repo = self.tmp / 'dotfiles'
        self.git_init(repo)
        target = self.write('', path=repo / 'agrouter.config')
        self.path.parent.mkdir(parents=True)
        try:
            self.path.symlink_to(target)
        except (OSError, NotImplementedError):
            self.skipTest('this system cannot make a link')
        code, out, _ = self.ap('--provider', 'typesafe')
        self.assertEqual(code, 1)
        self.assertIn('Git repository', out['error'])
        self.assertEqual(self.text(target), '')

    def test_without_agrouter_a_missing_or_empty_file_stays(self):
        self.installed(False)
        for content in (None, '', '\n'):
            for provider in PROVIDERS:
                with self.subTest(content=content, provider=provider):
                    shutil.rmtree(self.path.parent, ignore_errors=True)
                    if content is not None:
                        self.write(content)
                    code, out, _ = self.ap('--provider', provider)
                    self.assertEqual(code, 1)
                    self.assertEqual((out['ok'], out['error'], out['path']),
                                     (False, 'agrouter_missing', str(self.path)))
                    self.assertIn('install agrouter', out['fix'])
                    if content is None:
                        self.assertFalse(self.path.parent.exists())
                    else:
                        self.assertEqual(self.text(), content)
        self.template.assert_not_called()

    def test_without_agrouter_the_read_form_works(self):
        self.installed(False)
        code, out, _ = self.ap()
        self.assertEqual((code, out['ok'], out['provider']), (0, True, 'typesafe'))
        # a file with content needs no template, so a write works too
        self.write('[agrouter]\ntimeout = 60s\n')
        self.assertEqual(self.ap('--provider', 'openai')[0], 0)


class DoctorKey(DoctorCase):
    def key_lines(self, report):
        return [line for line in report['setup_incomplete'] if 'API key' in line]

    def test_the_missing_key_is_listed_with_and_without_agrouter(self):
        self.routed()
        config = self.tmp / 'agrouter/config'
        config.unlink()
        for installed in (True, False):
            with self.subTest(installed=installed):
                if not installed:
                    self.remove('agrouter')
                report = self.report()
                line, = self.key_lines(report)
                self.assertIn('typesafe', line)
                self.assertIn(str(config), line)
                self.assertEqual(bool(report['missing_tools']), not installed)
                self.assertIn('classifier_key', self.required(report))
                self.assertEqual(report['setup_case'], 'new')
                self.assertEqual((report['router_config']['key_set'],
                                  report['router_config']['provider_source']),
                                 (False, 'repository'))

    def test_a_repository_without_the_router_needs_no_key_and_no_agrouter(self):
        self.direct()
        self.remove('agrouter')
        report = self.report()
        self.assertEqual((report['missing_tools'], self.key_lines(report), self.required(report)),
                         ([], [], []))
        self.assertEqual(report['setup_case'], 'ready')

    def test_config_summary_has_the_key_state_and_the_channel_names(self):
        self.routed()
        self.global_ralphex(f'notify_channels = telegram\nnotify_telegram_token = {TOKEN}\n')
        code, out = self.ap('config-summary')
        self.assertEqual(code, 0)
        self.assertEqual((out['classifier']['key_set'], out['classifier']['key_source']),
                         (True, 'config'))
        self.assertEqual(out['notifications'], ['telegram'])


@unittest.skipUnless(POSIX, 'Windows has no POSIX modes')
class ReadableSecrets(DoctorCase):
    def test_a_readable_key_file_and_a_readable_notification_secret_get_a_warning(self):
        self.routed()
        key_file = self.tmp / 'agrouter/config'
        runner = self.global_ralphex(f'notify_telegram_token = {TOKEN}\n')
        for path in (key_file, runner):
            path.chmod(0o644)
        report = self.report()
        self.assertEqual(report['readable_secret_files'], [str(key_file), str(runner)])
        self.assertEqual(len([w for w in report['warnings'] if 'chmod 600' in w]), 2)
        self.assertEqual((report['setup_case'], report['setup_gate']['ready']), ('problems', True))
        self.assertIn(f'secret_file:{runner}', self.optional(report))
        for path in (key_file, runner):
            path.chmod(0o600)
        report = self.report()
        self.assertEqual((report['readable_secret_files'], report['setup_case']), ([], 'ready'))

    def test_a_readable_file_with_no_secret_is_fine(self):
        self.direct()
        self.write(self.tmp / 'agrouter/config', '[classifier.typesafe]\napi_key =\n')
        self.global_ralphex('notify_telegram_chat = 12345\nnotify_smtp_password =\n')
        self.assertEqual(self.report()['readable_secret_files'], [])


class SetupCases(DoctorCase):
    def case(self, *flags):
        return self.report(*flags)['setup_case']

    def test_new(self):
        self.set_key()
        self.assertEqual(self.case(), 'problems')  # a global router config: not a new user
        (self.tmp / 'agrouter/config').unlink()
        self.assertEqual(self.case(), 'new')
        with mock.patch.dict(os.environ, {'AGROUTER_CLASSIFIER_API_KEY': GATE_KEY}):
            self.assertEqual(self.case(), 'new')  # no config at all
            self.global_ralphex('plan_model = opus\n')
            self.assertEqual(self.case(), 'problems')

    def test_problems(self):
        self.routed()
        for name, change in (
                ('a missing tool', lambda: self.remove('git')),
                ('a missing repository config',
                 lambda: (self.repo / '.autopilot/config').unlink()),
                ('a line of setup_incomplete',
                 lambda: self.write(self.repo / '.ralphex/config', 'claude_command = agrouter\n')),
                ('doc drift', lambda: self.routed(
                    'claude_args = exec claude --doc=gone.md -- --verbose\n'))):
            with self.subTest(problem=name):
                self.program(self.bin / 'git')
                self.routed()
                self.assertEqual(self.case(), 'ready')
                change()
                self.assertEqual(self.case(), 'problems')

    def test_ready(self):
        self.routed()
        report = self.report('--setup')
        self.assertEqual((report['setup_case'], report['setup_incomplete']), ('ready', []))
        self.assertEqual(self.optional(report), ['notifications'])
        self.assertIn('9.9.9', [row['version'] for row in report['tool_check']['tools']])


if __name__ == '__main__':
    unittest.main()
