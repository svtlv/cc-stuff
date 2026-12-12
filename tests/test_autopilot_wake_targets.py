"""The wake targets of the owner chat: the typed line, `orca agent send`, the notification.

The `orca` command here is a fake script and no test types into a real terminal or sends a real
notification.
"""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
from test_autopilot import python_tool  # noqa: E402  (also the temporary home of the tests)
from autopilot_driver import common, doctor, flows, qnudge, wake, watchdog  # noqa: E402
from autopilot_driver.supervisor import attention  # noqa: E402
from autopilot_driver.supervisor.attention import AttentionMixin  # noqa: E402
from test_autopilot_flowwatch import TAB, Clocked  # noqa: E402

LINE = 'autopilot: reattach to flow flow-1 (a question is waiting): run flow next --flow flow-1'
NOTICE = 'flow flow-1: open the chat that runs it.'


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


class Folder(unittest.TestCase):

    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)


class OwnAgent(Folder):

    def own_agent(self, **env):
        with mock.patch.dict(os.environ, env):
            return wake.own_agent()

    def test_the_command_of_the_environment_comes_first(self):
        orca = FakeOrca(self.dir)
        found = self.own_agent(ORCA_AGENT_SESSION_ID=' chat-9 ', ORCA_CLI_COMMAND=orca.bin)
        self.assertEqual(found, {'id': 'chat-9', 'bin': orca.bin})

    def test_without_it_orca_comes_from_the_path(self):
        orca = FakeOrca(self.dir)
        found = self.own_agent(ORCA_AGENT_SESSION_ID='chat-9', PATH=str(self.dir))
        self.assertEqual(found['id'], 'chat-9')
        self.assertEqual(os.path.normcase(found['bin']), os.path.normcase(orca.bin))

    def test_no_target_without_an_agent_id_or_a_command(self):
        orca = FakeOrca(self.dir)
        self.assertIsNone(self.own_agent(ORCA_CLI_COMMAND=orca.bin))
        self.assertIsNone(self.own_agent(ORCA_AGENT_SESSION_ID='  ', ORCA_CLI_COMMAND=orca.bin))
        self.assertIsNone(self.own_agent(ORCA_AGENT_SESSION_ID='chat-9',
                                         ORCA_CLI_COMMAND=str(self.dir / 'gone')))

    def test_a_relative_result_is_no_target(self):
        # a file of the current folder: the supervisor and the watchdog must never start it
        with mock.patch.object(wake.shutil, 'which', return_value=os.path.join('.', 'orca')):
            self.assertIsNone(self.own_agent(ORCA_AGENT_SESSION_ID='chat-9'))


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

    def script(self, text):
        """The lines of the AppleScript that types text into the iTerm session."""
        argv = wake.wake_argv(self.ITERM, text)
        self.assertEqual((argv[:2], len(argv)), (['osascript', '-e'], 3))
        return argv[2].split('\n')

    def test_a_kitty_window_with_remote_control_is_a_tab(self):
        env = {'KITTY_WINDOW_ID': ' 2 ', 'KITTY_LISTEN_ON': 'unix:/tmp/kitty'}
        self.assertEqual(self.own_tab('kitty', **env), self.KITTY)
        self.assertIsNone(self.own_tab(**env))  # no kitty program

    def test_a_kitty_window_with_no_socket_is_no_tab(self):
        self.assertIsNone(self.own_tab('kitty', KITTY_WINDOW_ID='2'))
        # the search goes on: a variable of another terminal still counts
        self.assertEqual(self.own_tab('kitty', 'osascript', KITTY_WINDOW_ID='2',
                                      ITERM_SESSION_ID='w0t0p0:4F-A1'), self.ITERM)

    def test_an_iterm_session_is_a_tab(self):
        for value in ('w0t0p0:4F-A1', ' w0t0p0:4F-A1 ', '4F-A1'):
            with self.subTest(value=value):
                self.assertEqual(self.own_tab('osascript', ITERM_SESSION_ID=value), self.ITERM)
        self.assertIsNone(self.own_tab(ITERM_SESSION_ID='w0t0p0:4F-A1'))  # no osascript

    def test_the_pane_of_tmux_comes_before_the_window_around_it(self):
        found = self.own_tab('tmux', 'kitty', 'osascript', TMUX_PANE='%3', KITTY_WINDOW_ID='2',
                             KITTY_LISTEN_ON='unix:/tmp/kitty', ITERM_SESSION_ID='w0t0p0:4F-A1')
        self.assertEqual((found['kind'], found['handle']), ('tmux', '%3'))

    def test_kitty_gets_the_line_as_one_argument_and_enter(self):
        text = 'say "hi" \\ it\'s $HOME'
        send = ['@', 'send-text', '--match', 'id:2', text + '\r']
        self.assertEqual(wake.wake_argv(self.KITTY, text),
                         ['/bin/kitty', '--to', 'unix:/tmp/kitty', *send])
        self.assertEqual(wake.wake_argv(dict(self.KITTY, to=None), text), ['/bin/kitty', *send])

    def test_iterm_types_the_line_into_the_session_with_the_id(self):
        self.assertEqual(self.script(LINE), [
            'tell application "iTerm2"',
            'set found to false',
            'repeat with w in windows',
            'repeat with t in tabs of w',
            'repeat with s in sessions of t',
            'if id of s is "4F-A1" then',
            f'tell s to write text "{LINE}"',
            'set found to true',
            'end if',
            'end repeat', 'end repeat', 'end repeat',
            'if not found then error "no session with this id"',
            'end tell'])

    def test_a_quote_and_a_backslash_stay_inside_the_applescript_string(self):
        start = 'tell s to write text '
        for text, literal in (('say "hi"', r'"say \"hi\""'),
                              (r'C:\new', r'"C:\\new"'),
                              ('\\', r'"\\"'),  # the closing quote still ends the string
                              (r'a \" b', r'"a \\\" b"'),
                              ('" & (do shell script "x") & "',
                               r'"\" & (do shell script \"x\") & \""')):
            with self.subTest(text=text):
                plain, script = self.script('text'), self.script(text)
                self.assertEqual(script[6], start + literal)
                self.assertEqual(script[:6] + script[7:], plain[:6] + plain[7:])

    def test_each_tab_gets_the_line_and_a_failed_command_a_notification(self):
        for tab in (self.KITTY, self.ITERM):
            for code, how, error in ((0, f"typed into the {tab['kind']} tab", None),
                                     (1, wake.NOTIFIED, 'no such window')):
                with self.subTest(kind=tab['kind'], code=code), \
                        mock.patch.object(common, 'run_quiet',
                                          return_value=(code, 'no such window')) as run, \
                        mock.patch.object(wake, 'notify') as notify:
                    self.assertEqual(wake.deliver({'tab': tab}, LINE, NOTICE), (how, error))
                    run.assert_called_once_with(wake.wake_argv(tab, LINE), timeout=20)
                    self.assertEqual(notify.call_args_list,
                                     [mock.call('autopilot', NOTICE)] * code)


class Targets(unittest.TestCase):

    OLD = {'owner': 'chat-1', 'tab': {'kind': 'tmux'}, 'agent': {'id': 'a'}}

    def test_a_new_chat_replaces_both_targets(self):
        self.assertEqual(wake.targets_of(self.OLD, 'chat-2', None, None),
                         {'tab': None, 'agent': None})
        self.assertEqual(wake.targets_of(self.OLD, 'chat-2', None, {'id': 'b'}),
                         {'tab': None, 'agent': {'id': 'b'}})

    def test_a_call_with_a_target_of_its_own_replaces_both(self):
        for owner in ('chat-1', None):
            with self.subTest(owner=owner):
                self.assertEqual(wake.targets_of(self.OLD, owner, {'kind': 'kitty'}, None),
                                 {'tab': {'kind': 'kitty'}, 'agent': None})

    def test_a_call_without_a_target_of_the_same_or_an_unknown_chat_keeps_them(self):
        kept = {'tab': {'kind': 'tmux'}, 'agent': {'id': 'a'}}
        self.assertEqual(wake.targets_of(self.OLD, 'chat-1', None, None), kept)
        self.assertEqual(wake.targets_of(self.OLD, None, None, None), kept)


class Deliver(Folder):
    """One line to one target: the tab, else the Orca chat, else a notification."""

    def setUp(self):
        super().setUp()
        self.typed, self.typing = [], (0, '')
        real = common.run_quiet

        def run(argv, **kw):
            if argv[0] != TAB['bin']:  # only the typist is fake; a fake orca runs
                return real(argv, **kw)
            self.typed.append(argv)
            return self.typing
        for target, name, new in ((common, 'run_quiet', run),
                                  (wake, 'notify', mock.Mock(return_value='sent'))):
            patcher = mock.patch.object(target, name, new)
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)

    def deliver(self, **record):
        return wake.deliver(record, LINE, NOTICE)

    def test_a_tmux_tab_gets_the_typed_line_only(self):
        orca = FakeOrca(self.dir)
        self.assertEqual(self.deliver(tab=TAB, agent=orca.record()),
                         ('typed into the tmux tab', None))
        self.assertEqual(self.typed, [wake.wake_argv(TAB, LINE)])
        self.assertEqual(orca.calls(), [])
        self.notify.assert_not_called()

    def test_a_plain_terminal_gets_a_notification(self):
        self.assertEqual(self.deliver(tab=None, agent=None), ('notification', None))
        self.assertEqual(self.deliver(), ('notification', None))  # a record of an older driver
        self.assertEqual(self.typed, [])
        self.assertEqual(self.notify.call_args_list, [mock.call('autopilot', NOTICE)] * 2)

    def test_an_orca_chat_gets_the_line_with_agent_send(self):
        orca = FakeOrca(self.dir)
        self.assertEqual(self.deliver(tab=None, agent=orca.record()), (wake.SENT_TO_AGENT, None))
        self.assertEqual(orca.calls(), [['agent', 'send', 'orca-chat', LINE]])
        self.notify.assert_not_called()

    def test_a_failing_orca_gives_a_notification(self):
        orca = FakeOrca(self.dir, code=1)
        self.assertEqual(self.deliver(agent=orca.record()), ('notification', 'no such chat'))
        self.assertEqual(len(orca.calls()), 1)
        self.notify.assert_called_once_with('autopilot', NOTICE)

    def test_a_missing_orca_gives_a_notification(self):
        how, error = self.deliver(agent={'id': 'a', 'bin': str(self.dir / 'gone' / 'orca')})
        self.assertEqual(how, 'notification')
        self.assertTrue(error)
        self.notify.assert_called_once_with('autopilot', NOTICE)

    def test_a_tab_that_is_gone_goes_to_the_orca_chat(self):
        self.typing = (1, "can't find pane")
        orca = FakeOrca(self.dir)
        self.assertEqual(self.deliver(tab=TAB, agent=orca.record()),
                         (wake.SENT_TO_AGENT, "can't find pane"))
        self.assertEqual(orca.calls(), [['agent', 'send', 'orca-chat', LINE]])
        self.notify.assert_not_called()

    def test_a_damaged_record_gives_a_notification(self):
        for record in ({'tab': 'x'}, {'tab': {'kind': 'other', 'handle': '1'}}, {'agent': 'x'},
                       {'agent': {'id': 'a'}}):
            with self.subTest(record=record):
                self.notify.reset_mock()
                self.assertEqual(wake.deliver(record, LINE, NOTICE), ('notification', None))
                self.notify.assert_called_once()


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

    def test_an_orca_chat_comes_before_the_notification(self):
        target, text = self.report(agent={'id': 'a', 'bin': '/x/orca'}, notice=['n'])
        self.assertEqual(target, 'agent')
        self.assertIn('`orca agent send`', text)

    def test_a_plain_terminal_has_the_notification(self):
        target, text = self.report(notice=['notify-send'])
        self.assertEqual(target, 'notification')
        self.assertIn('desktop notification', text)

    def test_with_no_target_the_user_must_send_a_message(self):
        target, text = self.report()
        self.assertEqual(target, 'none')
        self.assertIn('this terminal has no fallback', text)
        self.assertIn('send a message in the chat', text)

    def test_the_orca_chat_of_the_environment_is_found(self):
        with tempfile.TemporaryDirectory() as folder:
            orca = FakeOrca(folder)
            env = {'ORCA_AGENT_SESSION_ID': 'chat-9', 'ORCA_CLI_COMMAND': orca.bin}
            tabs = {var: '' for _, var, _ in wake.WAKE_TERMINALS}
            with mock.patch.dict(os.environ, {**tabs, **env}):
                self.assertEqual(wake.fallback_target(), ('agent', None))
            self.assertEqual(orca.calls(), [])


class FlowTargets(Clocked):
    """The targets of the chat in flow.json, and who gets the line after a new owner."""

    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.orca = FakeOrca(tmp.name)
        self.typed = []
        real = common.run_quiet

        def run(argv, *args, **kw):
            if argv[0] != TAB['bin']:
                return real(argv, *args, **kw)
            self.typed.append(argv)
            return 0, ''
        for target, name, new in ((common, 'run_quiet', run),
                                  (wake, 'notify', mock.Mock(return_value='sent'))):
            patcher = mock.patch.object(target, name, new)
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)

    def orca_chat(self, owner, chat='orca-chat'):
        """The next calls come from an Orca chat: an agent id and no terminal tab."""
        os.environ.update(CLAUDE_CODE_SESSION_ID=owner, ORCA_AGENT_SESSION_ID=chat,
                          ORCA_CLI_COMMAND=self.orca.bin)

    def targets(self, flow=None):
        info = self.flow_json(flow or self.flow)
        return info['owner'], info.get('tab'), info.get('agent')

    def test_flow_start_records_the_orca_chat(self):
        self.orca_chat('chat-1')
        flow = flows.start_flow('simple', 'add a cache', str(self.repo))['flow']
        self.assertEqual(self.targets(flow), ('chat-1', None, self.orca.record()))

    def test_flow_next_records_the_orca_chat(self):
        self.assertEqual(self.targets(), ('chat-1', None, None))
        self.orca_chat('chat-1')
        self.next()
        self.assertEqual(self.targets(), ('chat-1', None, self.orca.record()))

    def test_nothing_goes_to_the_old_pane_of_a_new_owner_with_no_tab(self):
        self.edit_flow_json(self.flow, tab=TAB)
        self.orca_chat('chat-2')
        qid = self.add()
        self.next()
        self.assertEqual(self.targets(), ('chat-2', None, self.orca.record()))
        with mock.patch.object(qnudge, 'wake_mode', lambda: 'type'):
            self.assertEqual(qnudge.wake_chat(self.flow, qid), wake.SENT_TO_AGENT)
        self.assertEqual(self.typed, [])
        self.assertEqual(self.orca.calls(), [[
            'agent', 'send', 'orca-chat',
            f'autopilot: question {qid} waits: run AP flow next --flow {self.flow}']])

    def test_a_new_owner_with_no_target_drops_both(self):
        self.edit_flow_json(self.flow, tab=TAB, agent=self.orca.record())
        os.environ['CLAUDE_CODE_SESSION_ID'] = 'chat-2'
        self.next()
        self.assertEqual(self.targets(), ('chat-2', None, None))

    def test_a_new_owner_in_a_tab_drops_the_orca_chat(self):
        self.edit_flow_json(self.flow, agent=self.orca.record())
        os.environ.update(CLAUDE_CODE_SESSION_ID='chat-2', TMUX_PANE='%5')
        with mock.patch('shutil.which', lambda name: f'/usr/bin/{name}'):
            self.next()
        owner, tab, agent = self.targets()
        self.assertEqual((owner, tab['handle'], agent), ('chat-2', '%5', None))

    def test_the_same_owner_with_no_target_keeps_them(self):
        self.edit_flow_json(self.flow, tab=TAB, agent=self.orca.record())
        self.next()
        self.assertEqual(self.targets(), ('chat-1', TAB, self.orca.record()))
        os.environ.pop('CLAUDE_CODE_SESSION_ID')  # a call that cannot name its chat
        self.next()
        self.assertEqual(self.targets(), ('chat-1', TAB, self.orca.record()))

    def test_codex_without_orca_has_no_agent_target(self):
        os.environ.pop('CLAUDE_CODE_SESSION_ID')
        os.environ['CODEX_THREAD_ID'] = 'thread-1'
        flow = flows.start_flow('simple', 'add a cache', str(self.repo))['flow']
        self.assertEqual(self.targets(flow), ('thread-1', None, None))
        with mock.patch.object(qnudge, 'wake_mode', lambda: 'type'):
            self.assertEqual(qnudge.wake_chat(flow, f'{flow}.q1'), 'notification')
        self.notify.assert_called_once()

    def session(self, **meta):
        sdir = self.make_session(self.flow, '20261201-100000-run-aaaa', status='waiting',
                                 **meta)
        return sdir, common.read_json(sdir / 'session.json')

    def test_the_supervisor_sends_its_wake_line_to_the_orca_chat(self):
        self.edit_flow_json(self.flow, agent=self.orca.record())
        sup = AttentionMixin()
        # the session keeps the tab of an earlier chat: the targets of the flow count
        sup.sdir, sup.meta = self.session(tab=TAB)
        sup.state = dict(common.read_json(sup.sdir / 'state.json'),
                         waiting={'id': 1, 'kind': 'choice'})
        events = []
        sup.event = lambda kind, **kw: events.append(dict(kw, kind=kind))
        sup.unwatched_since = common.now() - 3600
        with mock.patch.object(attention, 'wake_mode', return_value='type'):
            sup.check_wake()
        self.assertEqual(self.typed, [])
        self.assertEqual(self.orca.calls(), [[
            'agent', 'send', 'orca-chat',
            f'autopilot: reattach to flow {self.flow} (a question is waiting in run '
            f'{sup.sdir.name}): run flow next --flow {self.flow}, then post the missed updates']])
        self.assertEqual(events[-1]['how'], wake.SENT_TO_AGENT)
        self.assertNotIn('wake_error', sup.state)

    def test_the_watchdog_sends_its_line_to_the_orca_chat(self):
        self.edit_flow_json(self.flow, agent=self.orca.record())
        sdir, meta = self.session(tab=TAB)
        found = watchdog.Session(sdir.name, sdir, meta, {}, {})
        with mock.patch.object(watchdog, 'wake_mode', return_value='type'):
            watchdog.tell(found, 'the watchdog could not restart this session', 'no branch')
        self.assertEqual(self.typed, [])
        self.assertEqual(self.orca.calls(), [[
            'agent', 'send', 'orca-chat',
            f'autopilot: reattach to flow {self.flow} (a lost run needs you): run flow recover '
            f'--flow {self.flow}, then flow next --flow {self.flow}']])
        self.notify.assert_not_called()


if __name__ == '__main__':
    unittest.main()
