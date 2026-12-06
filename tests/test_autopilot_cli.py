"""The command line of autopilot.py keeps every v1 command, flag and its help text."""
import argparse
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / 'autopilot/skills/autopilot/scripts/autopilot.py'
sys.path.insert(0, str(DRIVER.parent))
from autopilot_driver import cli  # noqa: E402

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
# supervisor and the host-lifetime probe with its hidden beat process
NEW_COMMANDS = {
    '_supervise': ['sdir', '--env-file', '--launch-method', '--launch-label'],
    'probe': ['name', '--report', '--stop'],
    '_probe_beat': ['dir', '--env-file', '--launch-method', '--launch-label'],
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


if __name__ == '__main__':
    unittest.main()
