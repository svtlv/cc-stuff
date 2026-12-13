"""The command line of autopilot.py keeps every v1 command, flag and its help text."""
import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / 'autopilot/skills/autopilot/scripts/autopilot.py'
sys.path.insert(0, str(DRIVER.parent))
from autopilot_driver import cli, wake  # noqa: E402

# every command of the 1.x parser with its flags and positional arguments (by name)
V1_COMMANDS = {
    'doctor': ['--json', '--latest', '--updates', '--skip-updates'],
    'plan': ['--desc', '--max-restarts', '--flow'],
    'plan-review': ['plan', '--max-restarts', '--flow'],
    'run': ['--plan', '--max-restarts', '--force', '--flow', '--new-worktree', '--worktree-path',
            '--branch'],
    'wait': ['session', '--timeout', '--since', '--any', '--catch-up'],
    'next': ['session', '--timeout', '--json', '--catch-up'],
    'watch-status': ['session'],
    'mark-reported': ['session'],
    'resume': ['session'],
    'hook': ['event'],
    'answer': ['session', '--choice', '--text', '--text-file', '--action', '--yes', '--no',
               '--by', '--reason'],
    'recommend': ['session', '--choice', '--text', '--text-file', '--action', '--yes', '--no',
                  '--reason'],
    'log': ['session', '--kind', '--text', '--reason', '--by', '--question', '--waited'],
    'skip-review': ['session', '--by', '--reason'],
    'extend': ['session', '--by', '--never'],
    'ask-timer': ['action', '--id', '--decision', '--seconds', '--max', '--by', '--never'],
    'policy': [],
    'timer': ['seconds'],
    'report': ['session', '--flow'],
    'stop': ['session', '--after-task', '--cancel', '--by', '--reason'],
    'publish': ['session', '--mode', '--base', '--title', '--body-file', '--draft'],
    'place': ['--plan', '--flow', '--branch', '--summary'],
    'list': ['--all'],
    'config-set': ['file', 'key', '--section', '--value', '--value-stdin', '--private',
                   '--comment'],
    'install-wrapper': ['--docs', '--doc-dirs', '--windows', '--force'],
    'config-init': ['dest', '--tool', '--merge', '--force'],
    'plan-rev': ['action', 'plan', '--by'],
    'check-plan': ['plan'],
    'config-summary': [],
    'config-unset': ['file', 'key', '--section'],
    'set-docs': ['--docs', '--doc-dirs', '--replace-wrapper'],
    'config-show': ['file'],
    'catalog': [],
    '_supervise': ['sdir'],
    '_shim': ['name', 'rest'],
}

# the commands and flags that the limit-recovery epic adds (Story 1): the launch options of the
# supervisor and the host-lifetime probe with its hidden beat process; (Story 14) the command that
# writes an old generated Codex wrapper again; (Story 7) the flags of the account-resume probe;
# (Story 10 of the ralphex design epic) the debug group of the decision model; (Story 13 of that
# epic) the group of the change requests
NEW_COMMANDS = {
    '_supervise': ['sdir', '--env-file', '--launch-method', '--launch-label'],
    'probe': ['name', '--report', '--stop', '--wrapper', '--from', '--to', '--cli'],
    '_probe_beat': ['dir', '--env-file', '--launch-method', '--launch-label'],
    'upgrade-wrapper': [],
    'decide': ['decide_cmd'],
    'change': ['change_cmd'],
}

# `COLUMNS=100 python3 autopilot.py --help` of the 1.x driver (Python 3.9)
V1_HELP = '''\
usage: autopilot.py [-h]
                    {doctor,plan,plan-review,run,wait,next,watch-status,mark-reported,resume,hook,answer,recommend,log,skip-review,extend,ask-timer,policy,timer,report,stop,publish,place,list,config-set,install-wrapper,config-init,plan-rev,check-plan,config-summary,config-unset,set-docs,config-show,catalog,_supervise,_shim}
                    ...

Drive the plan-and-execute CLI for the autopilot skills.

The CLI (ralphex) asks questions through a terminal picker and runs for hours.
Agents call tools without a terminal and cannot hold a session open, so this
helper starts the CLI under a detached supervisor, keeps its stdin open,
detects prompts, accepts answers through an inbox, restarts failed runs and
reports progress as compact JSON.

Commands:
  doctor [--json] [--latest|--updates|--skip-updates]  tools, versions, updates, configs
  plan  --desc TEXT [-- ARGS]         start interactive plan creation (with its plan review)
  plan-review PLAN [-- ARGS]          start the runner's review of an existing plan file
  run   --plan PATH [-- ARGS]         start plan execution with auto-restart
  wait  SESSION [--timeout S]         block until an event or a heartbeat
  answer SESSION ...                  answer the prompt the session waits on
  stop  SESSION                       stop the session and its process tree
  list  [--all]                       sessions for this repository
  config-set FILE KEY [...]           set one INI key (secrets via stdin)
  config-show FILE                    print active INI lines, secrets redacted
  catalog                             models and efforts known to the router

positional arguments:
  {doctor,plan,plan-review,run,wait,next,watch-status,mark-reported,resume,hook,answer,recommend,log,skip-review,extend,ask-timer,policy,timer,report,stop,publish,place,list,config-set,install-wrapper,config-init,plan-rev,check-plan,config-summary,config-unset,set-docs,config-show,catalog,_supervise,_shim}

optional arguments:
  -h, --help            show this help message and exit
'''


def parser_commands(parser):
    """{command: [flags and positional names]} of a parser."""
    sub = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    return {name: [s for a in p._actions for s in (a.option_strings or [a.dest])]
            for name, p in sub.choices.items()}


def normal(text):
    """Help text without what changes by version or by new commands.

    That is the options heading (Python 3.10 renamed it), the command list and how the
    usage lines wrap.
    """
    text = re.sub(r'\{[a-z_,-]+\}', '{COMMANDS}', text.replace('optional arguments:', 'options:'))
    usage, rest = text.split('\n\n', 1)
    return ' '.join(usage.split()) + '\n\n' + rest


class CommandLine(unittest.TestCase):

    def run_driver(self, *argv, **kwargs):
        with tempfile.TemporaryDirectory() as elsewhere:  # any cwd works
            env = dict(os.environ, COLUMNS='100', NO_COLOR='1', PYTHON_COLORS='0',
                       AUTOPILOT_STATE_DIR=str(Path(elsewhere) / 'state'),
                       AUTOPILOT_CONFIG=str(Path(elsewhere) / 'no-config'))
            return subprocess.run([sys.executable, str(DRIVER), *argv], cwd=elsewhere, env=env,
                                  capture_output=True, text=True, **kwargs)

    def test_every_v1_command_and_flag_is_still_there(self):
        now = parser_commands(cli.build_parser())
        for name, flags in V1_COMMANDS.items():
            with self.subTest(command=name):
                self.assertIn(name, now)
                self.assertEqual([f for f in flags if f not in now[name]], [])

    def test_the_new_commands_and_flags_are_there(self):
        now = parser_commands(cli.build_parser())
        for name, flags in NEW_COMMANDS.items():
            with self.subTest(command=name):
                self.assertIn(name, now)
                self.assertEqual([f for f in flags if f not in now[name]], [])

    def test_help_is_the_v1_help(self):
        res = self.run_driver('--help')
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(normal(res.stdout), normal(V1_HELP))
        listed = re.search(r'\{([a-z_,-]+)\}', res.stdout).group(1).split(',')
        self.assertEqual([c for c in V1_COMMANDS if c not in listed], [])
        self.assertEqual([c for c in NEW_COMMANDS if c not in listed], [])

    def test_entry_file_runs_commands_from_any_folder(self):
        res = self.run_driver('policy')
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn('"policy"', res.stdout)
        self.assertEqual(self.run_driver('_shim', 'unknown').returncode, 2)
        res = self.run_driver('hook', 'session-start', input='{}')
        self.assertEqual((res.returncode, res.stderr), (0, ''))

    def test_entry_file_is_thin(self):
        text = DRIVER.read_text(encoding='utf-8')
        self.assertIn('from autopilot_driver.cli import main', text)
        self.assertIn('sys.exit(main(description=__doc__))', text)
        self.assertNotIn('def ', text)


class Notify(unittest.TestCase):
    """wake.notify returns a status; `notify` prints it and exits with 0 or 1."""

    def notify(self, platform='darwin', tools=('osascript', 'notify-send'), result=(0, ''),
               windows=False, title='autopilot', text='hello'):
        """(status, the argv of the tool, or None when no tool ran)."""
        with unittest.mock.patch.object(wake.sys, 'platform', platform), \
                unittest.mock.patch.object(wake.common, 'WINDOWS', windows), \
                unittest.mock.patch.object(wake.shutil, 'which',
                                           lambda name: f'/usr/bin/{name}' if name in tools else None), \
                unittest.mock.patch.object(wake.common, 'run_quiet', return_value=result) as run:
            status = wake.notify(title, text)
        return status, (run.call_args[0][0] if run.called else None)

    def test_macos_sends_and_passes_the_title_and_text_as_data(self):
        title, text = 'say "hi" \\ now', 'it\'s "quoted" \\ done'
        status, argv = self.notify(title=title, text=text)
        self.assertEqual(status, 'sent')
        self.assertEqual(argv[0], 'osascript')
        script = ' '.join(argv[:-2])
        for part in (title, text, 'quoted'):
            self.assertNotIn(part, script)  # nothing of the title or the text is script source
        self.assertEqual(argv[-2:], [text, title])  # argv items, unchanged
        self.assertEqual(argv[-3], '--')  # a text with a leading dash is no osascript option
        self.assertIn('on run argv', argv)

    def test_linux_uses_notify_send_with_argv_items(self):
        status, argv = self.notify(platform='linux', tools=('notify-send',), title='t', text='x')
        self.assertEqual((status, argv), ('sent', ['notify-send', '--', 't', 'x']))

    def test_no_tool_without_osascript_and_notify_send_and_on_windows(self):
        self.assertEqual(self.notify(tools=())[0], 'no-tool')
        self.assertEqual(self.notify(platform='linux', tools=())[0], 'no-tool')
        status, argv = self.notify(platform='win32', windows=True)
        self.assertEqual((status, argv), ('no-tool', None))  # notify-send is not used there

    def test_failed_when_the_tool_exits_non_zero_or_does_not_start(self):
        self.assertEqual(self.notify(result=(1, 'denied'))[0], 'failed')
        self.assertEqual(self.notify(result=(None, 'No such file'))[0], 'failed')

    def run_main(self, status):
        out = io.StringIO()
        with unittest.mock.patch.object(wake, 'notify', return_value=status) as notify, \
                contextlib.redirect_stdout(out):
            try:
                cli.main(['notify', '--text', 'Question q1 waits', '--title', 'T'])
                code = 0
            except SystemExit as exc:
                code = exc.code
        notify.assert_called_once_with('T', 'Question q1 waits')
        return code, json.loads(out.getvalue())

    def test_the_command_prints_the_status_and_exits_with_0_or_1(self):
        self.assertEqual(self.run_main('sent'), (0, {'sent': True, 'status': 'sent'}))
        self.assertEqual(self.run_main('no-tool'), (1, {'sent': False, 'status': 'no-tool'}))
        self.assertEqual(self.run_main('failed'), (1, {'sent': False, 'status': 'failed'}))

    def test_the_default_title_and_the_new_flags_are_in_the_parser(self):
        commands = parser_commands(cli.build_parser())
        self.assertEqual(sorted(f for f in commands['notify'] if f.startswith('--')),
                         ['--help', '--text', '--title'])
        self.assertIn('--text', commands['ask-timer'])
        args = cli.build_parser().parse_args(['notify', '--text', 'x'])
        self.assertEqual(args.title, 'autopilot')


if __name__ == '__main__':
    unittest.main()
