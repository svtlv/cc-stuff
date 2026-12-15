"""The command line of autopilot.py keeps every v1 command, flag and its help text."""
import contextlib
import io
import json
from pathlib import Path
import sys
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / 'autopilot/skills/autopilot/scripts/autopilot.py'
sys.path.insert(0, str(DRIVER.parent))
from autopilot_driver import cli, wake  # noqa: E402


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


if __name__ == '__main__':
    unittest.main()
