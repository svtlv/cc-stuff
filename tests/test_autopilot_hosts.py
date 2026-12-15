"""Autopilot works in each agent host and in any terminal, with no Orca (Story 18).

The main flows (the hooks, the watch, a question, the wake-up at a limit reset and the recovery) run
with a Claude Code chat, a Codex chat and a chat in an unknown host with no hooks. They also run
with an invented host, which is one more row of `hostenv.HOSTS` and no other code.

Everything runs in this process, with a clock that the test moves. No test starts a runner, a
watchdog or a model, types into a real terminal or sends a real notification.
"""
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
from autopilot_driver import (  # noqa: E402
    common, flows, flowtext, hooks, hostenv, quota, wake, wakecmd, wakeplan, watchdog)
from test_autopilot_qnudge import NudgeBase  # noqa: E402
from test_autopilot_recover import Recover  # noqa: E402

START = 1_800_000_000.0
# the words of one host: no text of the driver that each host gets may need them
HOST_TOOLS = r'SendMessage|AskUserQuestion|PushNotification|Cron(Create|Delete)|run_in_background'


class HostCase(NudgeBase, Recover):
    """A flow that the chat of one host started in a plain terminal: no tab, no Orca."""

    HOST = None   # the name in `doctor`
    ENV = {}      # the variables that the host sets in the first chat
    OTHER = {}    # the variables that the second chat has in place of these
    CHAT = SECOND = None  # the ids of the two chats

    def setUp(self):
        super().setUp()
        self.addCleanup(os.chdir, os.getcwd())  # a hook changes the folder
        shutil.rmtree(common.flow_dir(self.flow))  # the flow of the base class
        self.clock = START
        for name in hostenv.host_vars_in():
            del os.environ[name]  # the base class puts the environment back
        os.environ.update(self.ENV)
        for patcher in (mock.patch.object(wakeplan.watchdogjob, 'session_start'),
                        mock.patch.object(wakeplan, 'wake_mode', lambda: 'type')):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.flow = flows.start_flow('simple', 'add caching', str(self.repo))['flow']

    def hook(self, event, chat):
        """What the plugin hook says to this chat, or None."""
        data, out = json.dumps({'session_id': chat, 'cwd': str(self.repo)}), io.StringIO()
        with mock.patch.object(sys, 'stdin', io.StringIO(data)), \
                mock.patch.object(hooks, 'time'), contextlib.redirect_stdout(out):
            hooks.cmd_hook(types.SimpleNamespace(event=event))
        return json.loads(out.getvalue()) if out.getvalue().strip() else None

    def owner(self):
        info = self.flow_json(self.flow)
        return info['owner'], info['tab'], info['agent']

    def runner(self, **more):
        """A live run of the flow with one update that no chat has seen."""
        return self.make_session(
            self.flow, '20261201-100000-run-aaaa', source_repo=common.git_root(self.repo),
            events=[{'seq': 1, 'kind': 'commit', 'commit': 'abc123', 'subject': 'add a cache'}],
            **more)


class MainFlows:
    """The main flows. Each host gets the same results."""

    def limit(self):
        """A run that ended on a usage limit; the reset time."""
        reset = int(self.clock) + 3600
        sdir = self.make_session(self.flow, '20261201-100000-run-aaaa', status='failed',
                                 started=self.clock)
        st = common.read_json(sdir / 'state.json')
        st['limit'] = {'tool': 'claude', 'since': self.clock, 'resets_at': reset,
                       'handled_by': 'agent'}
        common.write_json(sdir / 'state.json', st)
        return reset

    def wake_up(self):
        """The chat arms the wake-up of its limit. The watchdog checks before the wake time and at
        it; how the chat got its line."""
        reset = self.limit()
        at = reset + wakeplan.MARGIN_S
        command = f'AP flow wake --flow {self.flow} --at {wakeplan.local_iso(at)}'
        text = flowtext.flow_text(self.next())
        self.assertIn(f'run {command}, then set the wake tool of your host', text)
        self.assertNotRegex(text, HOST_TOOLS)
        self.assertTrue(wakecmd.arm(self.flow, command.split()[-1])['pending'])
        self.assertEqual(watchdog.check(reset - 60)[self.flow].action, wakeplan.WAIT)
        self.assertEqual((self.notices, self.typed), ([], []))
        self.clock = at
        found = watchdog.check(at)[self.flow]
        self.assertEqual(found.action, wakeplan.SENT)
        return found.reason

    def test_the_watchdog_wakes_the_chat_at_the_reset(self):
        self.assertIn(wake.NOTIFIED, self.wake_up())
        self.assertEqual((len(self.notices), self.typed), (1, []))
        answer = {'status': 'free', 'cli': 'claude', 'resets_at': None, 'source': 'test',
                  'error': None}
        with mock.patch.object(quota, 'probe', return_value=answer):
            out = wakecmd.fire(self.flow)  # the chat that comes back
        self.assertTrue(out['fired'])
        self.assertEqual(out['recover']['flow'], self.flow)
        self.assertNotRegex(wakecmd.fire_text(out), HOST_TOOLS)
        self.assertEqual(self.owner(), (self.CHAT, None, None))
        self.clock += wakeplan.RESEND_S
        watchdog.check(self.clock)
        self.assertEqual(len(self.notices), 1)  # no more lines for a chat that came back


class HookFlows(MainFlows):
    """A host with the plugin hooks: the hook of a chat gives the same id as its environment."""

    def test_the_hooks_keep_the_chat_in_charge(self):
        self.runner(owner=self.CHAT)
        out = self.hook('stop', self.CHAT)
        self.assertEqual(out['decision'], 'block')
        self.assertIn(f'flow next --flow {self.flow}', out['reason'])
        self.assertIn('This chat started it.', out['reason'])
        self.assertIsNone(self.hook('stop', self.SECOND))  # the flow of another chat
        for event, name in (('prompt', 'UserPromptSubmit'), ('session-start', 'SessionStart')):
            with self.subTest(event=event):
                found = self.hook(event, self.SECOND)['hookSpecificOutput']
                self.assertEqual(found['hookEventName'], name)
                self.assertIn(f'flow {self.flow} (add caching)', found['additionalContext'])
                self.assertIn('Another chat started it.', found['additionalContext'])
        common.write_json(common.flow_dir(self.flow) / 'watcher.json', {'pid': os.getpid()})
        self.assertIsNone(self.hook('stop', self.CHAT))  # it watches
        self.assertIsNone(self.hook('prompt', self.SECOND))


class UnknownHost(MainFlows, HostCase):
    """A host that autopilot does not know: no chat id and no hooks."""

    HOST = 'unknown'


if __name__ == '__main__':
    unittest.main()
