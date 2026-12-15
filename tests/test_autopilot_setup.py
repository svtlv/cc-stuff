"""Story 20: the global config helpers, `AP classifier`, the setup state of `doctor` and the
text of the setup skill.

Every test uses temporary home, config and state folders. No test reads a real config, starts
agrouter or needs a key. The template is a copy of the agrouter v1.0.2 defaults.
"""
import contextlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)
from autopilot_driver import cli, ini, setupcli, templates, userconfig  # noqa: E402
from test_autopilot_gate import DoctorCase, TOKEN  # noqa: E402

SETUP = ROOT / 'autopilot/skills/autopilot-setup'
TEMPLATE = (ROOT / 'tests/fixtures/agrouter-template.config').read_text(encoding='utf-8')
RUNNER_TEMPLATE = (ROOT / 'tests/fixtures/ralphex-template.config').read_text(encoding='utf-8')
KEY = 'sk-config-secret-123'
PROVIDERS = ('typesafe', 'openai')
POSIX = os.name != 'nt'


def wanted(provider):
    """The active lines that `--provider` makes in a file with no active line: those of the
    table of the epic. typesafe is the built-in provider, so it needs no classifier_provider."""
    chosen = [] if provider == 'typesafe' else [('agrouter', 'classifier_provider', provider)]
    return chosen + [(f'classifier.{provider}', 'api_key', '')]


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
                self.assertEqual(new.count('classifier_provider'), int(provider != 'typesafe'))
                self.assertEqual(new.split('\n')[out['line'] - 1].strip(), 'api_key =')
                self.template.assert_not_called()
                if POSIX:
                    self.assertEqual(mode(self.path), 0o640)


class ReadingAndOutput(SetupCase):
    def test_the_output_names_the_path_the_line_and_the_editor(self):
        code, out, _ = self.ap('--provider', 'typesafe')
        self.assertEqual(code, 0)
        self.assertEqual(out['path'], str(self.path))
        self.assertEqual(out['line'], userconfig.line_of(self.text(), 'classifier.typesafe',
                                                         'api_key'))
        self.assertEqual(out['editor'], userconfig.editor_command(self.path, out['line']))


class DoctorKey(DoctorCase):
    def test_config_summary_names_a_response_time_that_it_cannot_read(self):
        self.routed()
        self.repo_config('.autopilot/config', '[timeouts]\ndecide = 1 hour\n'
                                              'draft.remind = soon\nquestion = 5m\n')
        code, out = self.ap('config-summary')
        self.assertEqual(code, 0, out)
        for key in ('decide', 'draft.remind'):
            self.assertTrue(any(f'[timeouts] {key} cannot be read' in line
                                for line in out['issues']), out['issues'])
        self.assertEqual(out['response_times'], {'question': 300})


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


def part(name, heading=None):
    """A file of the setup skill, or the section of it whose heading starts so."""
    text = (SETUP / name).read_text(encoding='utf-8')
    if heading is None:
        return text
    body = re.split(rf'(?m)^(#+) {re.escape(heading)}.*$', text, maxsplit=1)
    if len(body) != 3:
        raise AssertionError(f'{name} has no heading {heading!r}')
    return re.split(rf'(?m)^#{{1,{len(body[1])}}} ', body[2], maxsplit=1)[0]


def flat(text):
    return re.sub(r'\s+', ' ', text)


def rows(text):
    """The cells of each table row."""
    return [[cell.strip() for cell in line.strip().strip('|').split('|')]
            for line in text.splitlines() if line.startswith('| ')]


class SkillText(unittest.TestCase):
    def has(self, text, *wanted):
        text = flat(text)
        for words in wanted:
            with self.subTest(words=words):
                self.assertIn(words, text)


def code(cell):
    """The names in backticks of one table cell."""
    return re.findall(r'`([^`]+)`', cell)


class NotificationText(SkillText):
    FILE = 'references/notifications.md'
    SET_UP = 'Set Up a Channel'

    def test_a_secret_goes_in_through_the_editor(self):
        self.has(part(self.FILE), 'only into the global ralphex config', 'setup never prints them')
        self.has(part(self.FILE, 'A Pasted Secret'), 'Never offer to paste it',
                 '--value-stdin --private', 'never print it')


class FinalCheckText(SkillText):
    FILE = 'references/final-check.md'
    FIX = 'Fix and Check Again'
    ROUTER = 'The Router Decision'

    def test_a_sandboxed_host_runs_the_check_with_the_network_and_the_credentials(self):
        self.has(part(self.FILE, 'Run the Check'), 'In a host with a command sandbox (Codex, for '
                 'example), run the check with access to the network and to the credentials of the '
                 'user')


if __name__ == '__main__':
    unittest.main()
