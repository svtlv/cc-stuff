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
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402  (before the driver: no real home, no Orca)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
from autopilot_driver import (  # noqa: E402
    common, flows, flowtext, flowwatch, hooks, hostenv, procinfo, questions, quota, recovertext,
    wake, wakecmd, wakeplan, watch, watchdog)
from test_autopilot import python_tool  # noqa: E402
from test_autopilot_flowwatch import TAB  # noqa: E402
from test_autopilot_qnudge import NudgeBase  # noqa: E402
from test_autopilot_recover import Recover  # noqa: E402

START = 1_800_000_000.0
# the words of one host: no text of the driver that each host gets may need them
HOST_TOOLS = r'SendMessage|AskUserQuestion|PushNotification|Cron(Create|Delete)|run_in_background'
GUEST = hostenv.Host('guest-host', markers=('GUEST_HOST',), session_id='GUEST_CHAT',
                     sandbox=('GUEST_SANDBOX',), no_network=('GUEST_OFFLINE',),
                     removed=('GUEST_TAB_*',))


class HostTable(unittest.TestCase):
    """What the driver reads from the variables of the host."""

    def facts(self, env):
        with mock.patch.dict(os.environ, env, clear=True):
            found = procinfo.detect_host()
            return (found['name'], found['sandboxed'], found['network_disabled'],
                    wake.host_session_id())

    def test_the_hosts_of_today(self):
        for env, expected in (
                ({}, ('unknown', False, False, None)),
                ({'CLAUDECODE': '1'}, ('claude-code', False, False, None)),
                ({'CLAUDE_CODE_SESSION_ID': 'a'}, ('claude-code', False, False, 'a')),
                ({'CODEX_THREAD_ID': 't'}, ('codex', False, False, 't')),
                ({'CODEX_SANDBOX': 'seatbelt'}, ('codex', True, False, None)),
                ({'CODEX_SANDBOX_NETWORK_DISABLED': '1'}, ('unknown', True, True, None)),
                ({'GEMINI_CLI': '1'}, ('gemini-cli', False, False, None)),
                ({'OPENCODE': '1'}, ('opencode', False, False, None)),
                # a host that another host started: the first one of the table
                ({'CODEX_THREAD_ID': 't', 'CLAUDECODE': '1'}, ('claude-code', False, False, 't')),
                ({'CODEX_THREAD_ID': 't', 'CLAUDE_CODE_SESSION_ID': 'a', 'CODEX_SANDBOX': 's'},
                 ('claude-code', True, False, 'a')),
                # a variable with no value is not set
                ({'CLAUDECODE': '', 'CLAUDE_CODE_SESSION_ID': '', 'CODEX_THREAD_ID': ''},
                 ('unknown', False, False, None)),
                # Orca is a terminal and no host
                ({'ORCA_AGENT_SESSION_ID': 'o', 'ORCA_TERMINAL_HANDLE': 'h'},
                 ('unknown', False, False, None))):
            with self.subTest(env=env):
                self.assertEqual(self.facts(env), expected)

    def test_a_new_row_is_a_new_host(self):
        env = {'GUEST_HOST': '1', 'GUEST_CHAT': 'guest-1', 'GUEST_TAB_COLOR': 'red', 'GUEST': 'x'}
        self.assertEqual(self.facts(env), ('unknown', False, False, None))
        self.assertEqual(hostenv.clean_env(env), env)
        with mock.patch.object(hostenv, 'HOSTS', (*hostenv.HOSTS, GUEST)):
            self.assertEqual(self.facts(env), ('guest-host', False, False, 'guest-1'))
            self.assertEqual(self.facts(dict(env, GUEST_SANDBOX='1')),
                             ('guest-host', True, False, 'guest-1'))
            self.assertEqual(self.facts(dict(env, GUEST_OFFLINE='1')),
                             ('guest-host', True, True, 'guest-1'))
            self.assertEqual(hostenv.clean_env(dict(env, GUEST_SANDBOX='1', GUEST_OFFLINE='1')),
                             {'GUEST': 'x'})  # no row names it
            self.assertEqual(hostenv.host_vars_in(env),
                             ['GUEST_CHAT', 'GUEST_HOST', 'GUEST_TAB_COLOR'])

    def test_a_host_with_no_chat_id_and_no_session_variables(self):
        row = hostenv.Host('small-host', markers=('SMALL_HOST',))  # the two necessary fields
        with mock.patch.object(hostenv, 'HOSTS', (*hostenv.HOSTS, row)):
            self.assertEqual(self.facts({'SMALL_HOST': '1'}), ('small-host', False, False, None))
            self.assertEqual(hostenv.clean_env({'SMALL_HOST': '1', 'PATH': 'p'}), {'PATH': 'p'})

    def test_each_row_has_its_own_name_and_a_marker(self):
        names = [host.name for host in hostenv.HOSTS]
        self.assertEqual(len(names), len(set(names)))
        self.assertNotIn('unknown', names)
        for host in hostenv.HOSTS:
            with self.subTest(host=host.name):
                self.assertTrue(host.markers)
                for field in (host.markers, host.sandbox, host.no_network, host.removed):
                    self.assertIsInstance(field, tuple)  # a text would count as its letters


class NoOrca(unittest.TestCase):
    """The fence of the tests: no test can find the Orca of the person who runs them."""

    def test_no_orca_variable_and_no_orca_command(self):
        self.assertEqual([name for name in os.environ if name.startswith('ORCA_')], [])
        self.assertIsNone(shutil.which('orca'))
        self.assertTrue(shutil.which('git'))
        self.assertIsNone(wake.own_agent())

    def test_the_other_programs_of_the_folder_of_orca_stay(self):
        with tempfile.TemporaryDirectory() as tmp:
            plain, alone, shared = (Path(tmp) / name for name in ('plain', 'alone', 'shared'))
            for folder, program in ((plain, 'tool'), (alone, 'orca'), (shared, 'orca'),
                                    (shared, 'helper')):
                folder.mkdir(exist_ok=True)
                python_tool(folder / program, 'print("it runs")\n')
            gone = str(Path(tmp) / 'gone')
            path = os.pathsep.join([gone, str(plain), str(alone), str(shared)])
            found = autopilot_fence.path_without('orca', path)
            self.assertIsNone(shutil.which('orca', path=found))
            folders = found.split(os.pathsep)
            self.assertEqual((folders[:2], len(folders)), ([gone, str(plain)], 3))
            run = subprocess.run([shutil.which('helper', path=found)], capture_output=True,
                                 text=True, timeout=60)
            self.assertEqual(run.stdout.strip(), 'it runs')
            self.assertTrue(shutil.which('orca', path=str(shared)))  # the real folder stays
            # with no `orca`, nothing changes
            self.assertEqual(autopilot_fence.path_without('orca', found), found)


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

    def second_chat(self):
        """The next commands run in another chat of the same host."""
        os.environ.update(self.OTHER)
        if not self.OTHER:  # with no chat id, a watch after the gap counts as a new chat
            self.clock += common.WATCH_GAP_S + 1

    def watch_in_tmux(self):
        """A watch in a tmux tab records the tab. The typist of the tests is a fake."""
        with mock.patch.dict(os.environ, TMUX_PANE=TAB['handle']), \
                mock.patch.object(wake.shutil, 'which', lambda name: f'/usr/bin/{name}'):
            self.next()

    def runner(self, **more):
        """A live run of the flow with one update that no chat has seen."""
        return self.make_session(
            self.flow, '20261201-100000-run-aaaa', source_repo=common.git_root(self.repo),
            events=[{'seq': 1, 'kind': 'commit', 'commit': 'abc123', 'subject': 'add a cache'}],
            **more)


class MainFlows:
    """The main flows. Each host gets the same results."""

    def test_the_host_and_its_chat(self):
        self.assertEqual(procinfo.detect_host()['name'], self.HOST)
        self.assertEqual(wake.host_session_id(), self.CHAT)
        self.assertEqual(self.owner(), (self.CHAT, None, None))
        self.assertEqual(set(self.ENV) & set(hostenv.clean_env()), set())

    def test_a_watch_posts_each_update_once(self):
        sdir = self.runner()
        with mock.patch.object(flowwatch.grouped, 'HOLD_S', 0):  # a commit does not wait
            out = self.next()
        self.assertEqual(out['updates'], ['[run] • Commit abc123: add a cache'])
        self.assertTrue(self.next()['heartbeat'])
        self.add_events(sdir, {'seq': 2, 'kind': 'done'})
        out = self.next()
        self.assertEqual(out['updates'], ['[run] ✓ Run finished. Writing the final report.'])
        self.assertTrue(flows.watcher_state(self.flow)['between_watches'])
        self.assertEqual(self.owner(), (self.CHAT, None, None))

    def test_a_question_comes_again_and_then_the_timer_answers_it(self):
        qid = self.add()
        self.assertEqual(self.next()['question']['qid'], qid)
        questions.shown(qid)  # the chat shows the form and ends its turn
        self.nudge(qid, stop_at=1)
        out = self.next()
        self.assertEqual((out['question']['qid'], out['question']['reminder']), (qid, True))
        self.nudge(qid)
        [question] = questions.list_questions(self.flow)['questions']
        self.assertEqual((question['state'], question['answer']['by']), ('answered', 'auto'))
        self.assertEqual([x['qid'] for x in self.next()['closed']], [qid])
        # one notification at the reminder, one at the deadline: a plain terminal has no tab
        self.assertEqual((len(self.notices), self.typed), (2, []))

    def test_a_reply_of_the_user_ends_a_question(self):
        qid = self.add()
        form = self.next()['question']['text']
        self.assertIn('Which store?', form)
        self.assertNotRegex(form, HOST_TOOLS)
        questions.shown(qid)
        questions.answer(qid, choice=2, by='user')
        self.nudge(qid)
        self.assertEqual((self.notices, self.typed), ([], []))

    def test_a_second_chat_gets_the_open_question_again(self):
        qid = self.add()
        self.next()
        questions.shown(qid)
        self.assertTrue(self.next()['heartbeat'])  # the first chat has it
        self.second_chat()
        question = self.next()['question'] or {}
        self.assertEqual((question.get('qid'), question.get('replay')), (qid, True))
        self.assertEqual(self.owner(), (self.SECOND, None, None))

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

    def test_the_watchdog_types_into_a_terminal_that_takes_the_line(self):
        self.watch_in_tmux()
        self.assertEqual(self.owner(), (self.CHAT, TAB, None))
        self.assertIn('typed into the tmux tab', self.wake_up())
        [(_, argv)] = self.typed
        self.assertIn(
            f'autopilot: wake flow {self.flow} (the reset time of its usage limit passed): run '
            f'flow wake --flow {self.flow} --fire, then flow next --flow {self.flow}', argv)
        self.assertEqual(self.notices, [])

    def test_a_lost_run_and_its_worker_are_recovered(self):
        flows.claim(self.flow, 'simple-1', 'run')
        self.lose(self.flow, 'simple-1')
        name = self.add_session(self.flow)
        out = self.next()
        self.assertEqual([x['session'] for x in out['lost']], [name])
        self.assertIn(f'AP flow recover --flow {self.flow}', flowtext.flow_text(out))
        item = self.one(self.flow)
        self.check(item, action='resume', stage='run', session=name, command=f'AP resume {name}',
                   worker='simple-1-r1', replaces=['simple-1'])
        self.assertNotRegex(recovertext.recover_text(self.recover(self.flow)), HOST_TOOLS)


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

    def test_the_hooks_follow_the_chat_that_takes_over(self):
        self.runner()
        self.second_chat()
        self.next()
        self.assertEqual(self.owner()[0], self.SECOND)
        self.assertIsNone(self.hook('stop', self.CHAT))
        self.assertEqual(self.hook('stop', self.SECOND)['decision'], 'block')


class ClaudeCodeChat(HookFlows, HostCase):
    HOST = 'claude-code'
    ENV = {'CLAUDECODE': '1', 'CLAUDE_CODE_SESSION_ID': 'claude-1'}
    OTHER = {'CLAUDE_CODE_SESSION_ID': 'claude-2'}
    CHAT, SECOND = 'claude-1', 'claude-2'


class CodexChat(HookFlows, HostCase):
    HOST = 'codex'
    ENV = {'CODEX_THREAD_ID': 'thread-1', 'CODEX_SANDBOX': 'seatbelt'}
    OTHER = {'CODEX_THREAD_ID': 'thread-2'}
    CHAT, SECOND = 'thread-1', 'thread-2'


class InventedHost(HookFlows, HostCase):
    """One more row in the table, and no other code change."""

    HOST = GUEST.name
    ENV = {'GUEST_HOST': '1', 'GUEST_CHAT': 'guest-1', 'GUEST_TAB_COLOR': 'red'}
    OTHER = {'GUEST_CHAT': 'guest-2'}
    CHAT, SECOND = 'guest-1', 'guest-2'

    def setUp(self):
        patcher = mock.patch.object(hostenv, 'HOSTS', (*hostenv.HOSTS, GUEST))
        patcher.start()
        self.addCleanup(patcher.stop)
        super().setUp()


class UnknownHost(MainFlows, HostCase):
    """A host that autopilot does not know: no chat id and no hooks."""

    HOST = 'unknown'

    def test_with_no_hooks_watch_status_finds_the_work(self):
        sdir = self.runner()
        os.chdir(self.repo)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            watch.cmd_watch_status(types.SimpleNamespace(session=None))  # a skill starts with it
        [found] = json.loads(out.getvalue())['sessions']
        self.assertEqual((found['session'], found['alive'], found['watched'],
                          found['unseen_updates']), (sdir.name, True, False, 1))

    def test_a_hook_that_gives_no_chat_id_blocks_nothing(self):
        self.runner()
        self.assertIsNone(self.hook('stop', None))
        text = self.hook('prompt', None)['hookSpecificOutput']['additionalContext']
        self.assertIn(f'flow {self.flow} (add caching)', text)


if __name__ == '__main__':
    unittest.main()
