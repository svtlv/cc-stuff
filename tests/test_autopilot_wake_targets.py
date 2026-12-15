"""The wake targets of the owner chat: the typed line, `orca agent send`, the notification.

The `orca` command here is a fake script and no test types into a real terminal or sends a real
notification.
"""
import json
import os
from pathlib import Path
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
from test_autopilot import python_tool  # noqa: E402  (also the temporary home of the tests)
from autopilot_driver import common, doctor, wake  # noqa: E402
from test_autopilot_flowwatch import TAB  # noqa: E402


class FakeOrca:
    """A fake `orca` that records its arguments; it exits with `code`."""

    def __init__(self, folder, code=0):
        self.log = Path(folder) / 'orca.log'
        self.bin = str(python_tool(Path(folder) / 'orca', (
            'import json, sys\n'
            f'with open({str(self.log)!r}, "a", encoding="utf-8") as log:\n'
            '    log.write(json.dumps(sys.argv[1:]) + "\\n")\n'
            f'sys.stderr.write("no such chat")\nsys.exit({code})\n')))

    def calls(self):
        if not self.log.exists():
            return []
        return [json.loads(x) for x in self.log.read_text(encoding='utf-8').splitlines()]

    def record(self, chat='orca-chat'):
        return {'id': chat, 'bin': self.bin}


class KittyAndITerm(unittest.TestCase):
    """The tab of a kitty or iTerm window, and the command that types a line into it."""

    KITTY = {'kind': 'kitty', 'handle': '2', 'bin': '/bin/kitty', 'to': 'unix:/tmp/kitty'}
    ITERM = {'kind': 'iterm', 'handle': '4F-A1', 'bin': '/bin/osascript'}

    def own_tab(self, *tools, **env):
        """The tab of a terminal that sets env, on a computer with these tools."""
        unset = {var: '' for _, var, _ in wake.WAKE_TERMINALS}
        with mock.patch.dict(os.environ, {**unset, 'KITTY_LISTEN_ON': '', 'TMUX': '', **env}), \
                mock.patch.object(wake.shutil, 'which',
                                  lambda name: f'/bin/{name}' if name in tools else None):
            return wake.own_tab()

    def test_a_kitty_window_with_no_socket_is_no_tab(self):
        self.assertIsNone(self.own_tab('kitty', KITTY_WINDOW_ID='2'))
        # the search goes on: a variable of another terminal still counts
        self.assertEqual(self.own_tab('kitty', 'osascript', KITTY_WINDOW_ID='2',
                                      ITERM_SESSION_ID='w0t0p0:4F-A1'), self.ITERM)


class FallbackTarget(unittest.TestCase):
    """The `wake` key of `doctor`: no host is confirmed, and the target of this terminal."""

    def report(self, tab=None, agent=None, notice=None):
        with mock.patch.object(wake, 'own_tab', return_value=tab), \
                mock.patch.object(wake, 'own_agent', return_value=agent), \
                mock.patch.object(wake, 'notice_argv', return_value=notice), \
                mock.patch.object(common, 'run_quiet') as run:
            found = doctor.wake_report()
        run.assert_not_called()  # a check sends no line and no notification
        self.assertEqual(sorted(found), ['auto_continue', 'fallback', 'text'])
        self.assertEqual(found['auto_continue'], 'unconfirmed')
        self.assertIn('cannot confirm that this host continues a limited chat', found['text'])
        return found['fallback'], found['text']

    def test_a_tab_comes_before_the_orca_chat_and_the_notification(self):
        target, text = self.report(tab=TAB, agent={'id': 'a', 'bin': '/x/orca'}, notice=['n'])
        self.assertEqual(target, 'tab')
        self.assertIn('types a line into this tmux tab', text)


if __name__ == '__main__':
    unittest.main()
