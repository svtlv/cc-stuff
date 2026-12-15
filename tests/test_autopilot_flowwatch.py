"""Autopilot 2: the flow watcher (flow next), worker leases, flow list and the wake paths."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import types
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / 'autopilot/skills/autopilot/scripts/autopilot.py'
sys.path.insert(0, str(DRIVER.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from autopilot_driver import (  # noqa: E402
    account, acctswitch, common, flows, flowwatch, hooks, questions, watch)
from autopilot_driver.timing import NOT_ASKED  # noqa: E402
from test_autopilot_flows import FlowRepo  # noqa: E402
from test_autopilot_questions import default_policy  # noqa: E402


TAB = {'kind': 'tmux', 'handle': '%1', 'bin': '/usr/bin/tmux', 'socket': None}


def dead_pid():
    """The pid of a process that has exited."""
    proc = subprocess.Popen([sys.executable, '-c', 'pass'])
    proc.wait()
    return proc.pid


class FlowState(FlowRepo):
    """A flow and fake runner sessions of it (no supervisor), in this process."""

    def make_session(self, flow, name, step=None, status='running', pid=None, events=(),
                     started=None, **meta):
        sdir = self.state / 'sessions' / name
        (sdir / 'inbox').mkdir(parents=True)
        common.write_json(sdir / 'session.json', {
            'kind': meta.pop('kind', 'run'), 'flow': flow, 'repo': str(self.repo),
            'target': 'docs/plans/x.md', 'owner': meta.pop('owner', None),
            'queue_prompts': True, **({'step': step} if step is not None else {}), **meta})
        events = list(events)
        common.write_json(sdir / 'state.json', {
            'status': status, 'pid': os.getpid() if pid is None else pid,
            'seq': events[-1]['seq'] if events else 0, 'events': events,
            'started': common.now() if started is None else started})
        return sdir

    def add_events(self, sdir, *events):
        st = common.read_json(sdir / 'state.json')
        st['events'] += list(events)
        st['seq'] = events[-1]['seq']
        common.write_json(sdir / 'state.json', st)


class Clocked(FlowState):
    """flow next with a clock the test moves: each poll of the watcher moves it by POLL_S."""

    def setUp(self):
        super().setUp()
        default_policy(self)
        self.clock = 1_000_000.0
        for mod in (questions, flowwatch, flows, watch):
            patcher = unittest.mock.patch.object(mod, 'now', lambda: self.clock)
            patcher.start()
            self.addCleanup(patcher.stop)
        for patcher in (
                unittest.mock.patch.object(flowwatch, 'time', types.SimpleNamespace(
                    sleep=self.tick)),
                unittest.mock.patch.object(common, 'now', lambda: self.clock)):
            patcher.start()
            self.addCleanup(patcher.stop)
        os.environ['CLAUDE_CODE_SESSION_ID'] = 'chat-1'
        self.flow = flows.start_flow('simple', 'add caching', str(self.repo))['flow']

    def tick(self, seconds):
        self.clock += seconds

    def next(self, timeout=3, flow=None):
        return flowwatch.flow_next(flow or self.flow, timeout)

    def add(self, question='Which store?', **kw):
        kw.setdefault('options', ['SQLite', 'Files'])
        kw.setdefault('recommend', 1)
        return questions.add(self.flow, kw.pop('sender', 'plan-1'), question, 'fewer services',
                             kw.pop('decision', 'choice'), **kw)['qid']


class FlowText(unittest.TestCase):
    """The exact text of a `flow next` report, with every kind of line."""

    def test_every_line_of_a_full_report(self):
        question = {
            'qid': 'flow-1.q5', 'from': 'plan-1', 'story': 'Story 2: Api', 'kind': 'question',
            'options': ['a', 'b'], 'never_expires': True, 'replay': True, 'reminder': True,
            'not_shown': True, 'shown': False, 'text': 'Which one?\n  1. a'}
        out = {
            'flow': 'flow-1', 'kind': 'complex', 'stage': 'steps', 'state': 'stopping',
            'epic': 'Digest', 'switches': [], 'question': question,
            'stories': {'done': 1, 'total': 3, 'active': {'2': 'running', '3': 'failed'}},
            'waiting_for_you': [{'worker': 'story-2', 'qid': 'flow-1.q1'}], 'open_questions': 3,
            'flow_state': {'from': 'active', 'to': 'stopping'},
            'updates': ['[Story 2: Api · run] task 1 done'],
            'steps_changed': [
                {'step': '3', 'from': 'running', 'to': 'failed', 'title': 'Web',
                 'reason': 'tests\n  fail'},
                {'step': '4', 'from': None, 'to': 'planning', 'title': None, 'reason': 'x'}],
            'closed': [
                {'qid': 'flow-1.q2', 'state': 'stale', 'question': 'Pick',
                 'stale_reason': 'the session ended'},
                {'qid': 'flow-1.q3', 'state': 'answered', 'question': 'Run it?',
                 'answer': {'reason': NOT_ASKED, 'summary': 'yes'}},
                {'qid': 'flow-1.q4', 'state': 'answered', 'question': 'Store?',
                 'answer': {'waited_min': 9.6, 'summary': 'SQLite'},
                 'accept_error': 'the file changed'}],
            'lost': [{'session': 's-lost', 'kind': 'run', 'step': '2', 'status': 'running',
                      'log': '/x/output.log'}],
            'unwatched': [{'session': 's-quiet', 'kind': 'plan', 'step': None, 'quiet_s': 300,
                           'worker': 'plan-1'}],
            'lapsed': [{'worker': 'story-3', 'stage': 'run', 'step': '3', 'quiet_s': 240}],
            'steps': {'2': {'title': 'Api'}, '3': {'title': 'Web'}}}
        self.assertEqual(flowwatch.flow_text(out).splitlines(), [
            'flow flow-1 · complex · stage steps · epic Digest · stopping · stories 1/3 done '
            '(2 running, 3 failed) · waiting for you: flow-1.q1 (worker story-2) · 2 more open '
            'question(s)',
            'FLOW active → stopping',
            '[Story 2: Api · run] task 1 done',
            'Story 3: Web: running → failed (tests fail)',
            'Story 4: new → planning',
            '• flow-1.q2 is stale, nothing sent: the session ended',
            f'⏩ Run it? → yes ({NOT_ASKED})',
            '⏱ flow-1.q4 no reply in 10 min: took "SQLite"',
            '! flow-1.q4: the epic was not accepted: the file changed',
            'LOST session s-lost (Story 2: Api · run): running but its supervisor exited · log: '
            '/x/output.log · run AP flow recover --flow flow-1',
            'NO WORKER session s-quiet (plan) (worker plan-1): no worker watched it for 5 min · '
            'run AP flow recover --flow flow-1',
            'QUIET WORKER story-3 (run, Story 3): no lease for 4 min · check it, then run AP flow '
            'recover --flow flow-1',
            'QUESTION flow-1.q5 (from plan-1, Story 2: Api, question) · REPLAY (shown to an '
            'earlier chat) · REPOST (no reply yet: show it again) · NOT SHOWN (reported before, '
            'never shown) · no auto-answer: waits for the user',
            'show: show it, then run AP question shown flow-1.q5 --nudge: it starts the timer '
            'and prints the final text to show',
            'notify: send a push notification (PushNotification, or the equal tool of your '
            'host); else run AP question shown flow-1.q5 --notify',
            'reply: AP question answer flow-1.q5 --reply "<the reply of the user>"',
            'answer: AP question answer flow-1.q5 --choice N | --text "..." --by user',
            'more time: AP question extend flow-1.q5 --by 30m | --never',
            'next: run AP flow next --flow flow-1 again',
            '----- text to show (a preview: the text of question shown has the final time) -----',
            'Which one?',
            '  1. a',
            '----- end of text -----'])


class FlowNext(Clocked):

    def test_a_replaced_flow_next_reports_nothing_and_keeps_its_findings(self):
        qid = self.add('Accept the epic?', kind='draft', options=None, decision='design')
        self.next()
        questions.shown(qid)
        folder = self.state / 'flows' / self.flow
        cursor = common.read_json(folder / 'seen.json')
        self.clock += 2700  # the reminder is due: the first check of the call finds it
        check = flowwatch.FlowWatch.check

        def replaced(watch_, replay):
            found = check(watch_, replay)
            common.write_json(folder / 'watcher.json', {'pid': 1})
            return found

        with unittest.mock.patch.object(flowwatch.FlowWatch, 'check', replaced):
            self.assertIsNone(self.next())
        self.assertEqual(common.read_json(folder / 'seen.json'), cursor)
        out = self.next()
        self.assertEqual((out['question']['qid'], out['question']['reminder']), (qid, True))


class AccountHook(Clocked):
    """The hooks `prompt` and `session-start` tell a chat that its account changed."""

    def setUp(self):
        super().setUp()
        self.addCleanup(os.chdir, os.getcwd())  # a hook changes the folder
        for name in ('switch', 'stop_supervisor', 'resume'):
            patcher = unittest.mock.patch.object(acctswitch, name)
            self.addCleanup(patcher.stop)
            setattr(self, name, patcher.start())
        self.ap_command = f'python3 "{common.SCRIPT}"'

    def tearDown(self):
        for call in (self.stop_supervisor, self.resume):  # a hook never moves a session
            call.assert_not_called()
        super().tearDown()

    def folder(self, name):
        return str(Path(self.tmp.name) / 'profiles' / name)

    def record(self, name):
        return account.current({'CLAUDE_CONFIG_DIR': self.folder(name)})

    def hook(self, name, event='prompt', chat='chat-1', **env):
        """What the hook of `chat` says under the account `name`."""
        data, out = json.dumps({'session_id': chat, 'cwd': str(self.repo)}), io.StringIO()
        env = dict(env, CLAUDE_CONFIG_DIR=self.folder(name))
        with unittest.mock.patch.object(sys, 'stdin', io.StringIO(data)), \
                unittest.mock.patch.dict(os.environ, env), contextlib.redirect_stdout(out):
            hooks.cmd_hook(types.SimpleNamespace(event=event))
        self.switch.assert_not_called()
        text = out.getvalue().strip()
        return json.loads(text)['hookSpecificOutput']['additionalContext'] if text else ''

    def changed(self, *args, **kw):
        """The sentences of the hook text about an account change."""
        text = self.hook(*args, **kw)
        return [f'ACCOUNT CHANGED: {x}' for x in text.split('ACCOUNT CHANGED: ')[1:]]

    def head(self, old, new, *more):
        names = (account.describe(self.record(x)) for x in (old, new))
        return ' · '.join([f"ACCOUNT CHANGED: {' → '.join(names)}", *more]) + '. '

    def files(self):
        return {str(path): (path.stat().st_mtime_ns, path.read_bytes())
                for path in self.state.rglob('*') if path.is_file()}

    def work(self):
        """The chat watched its flow under account a, and a worker has work."""
        self.hook('a')
        flows.claim(self.flow, 'plan-1', 'plan')

    def runner(self, name='20261201-100000-run-aaaa', flow=None, **kw):
        """A session that started under account a."""
        return self.make_session(flow or self.flow, name, account=self.record('a'),
                                 executor='claude', created=self.clock, argv=['ralphex'],
                                 source_repo=common.git_root(self.repo), **kw)

    def unwatched(self):
        """No chat watches the flow any more."""
        self.clock += common.WATCH_GAP_S + 1

    # --- another chat

    def test_another_chat_hears_of_a_stored_switch_only_while_a_session_must_move(self):
        self.work()
        self.hook('b')
        self.unwatched()
        self.assertEqual(self.changed('b', chat='chat-2'), [])
        self.clock -= common.WATCH_GAP_S
        self.runner()
        self.assertEqual(len(self.changed('b', chat='chat-2')), 1)


if __name__ == '__main__':
    unittest.main()
