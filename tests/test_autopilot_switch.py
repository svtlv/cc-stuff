"""Story 6: an account switch of the chat stops each session on the old account and resumes it on
the new one (acctswitch.py).

Most tests run in this process with a fake stop and a fake resume. Every test uses its own temporary
home and state folder. No test needs a login, a model CLI or an `ORCA_*` variable.
"""
import contextlib
import io
import itertools
import json
import os
from pathlib import Path
import sys
import types
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)
from autopilot_driver import (  # noqa: E402
    acctswitch, capabilities, chataccount, cli, common, control, flows, flowwatch, jobs,
    journal, questions, sessions, uncommitted, watch)
import test_autopilot_account as accounts  # noqa: E402  (modules: their tests do not run twice)
import test_autopilot_resume as resumes  # noqa: E402
from test_autopilot_flows import HOST_VARS  # noqa: E402

CHAIN = 'flow-with-no-json'  # the flow id of a session that has no flow.json
LOST_WORK = (uncommitted.RESUME_LOST + 'Task 1 has all its boxes ticked but no commit.\n'
             'Commit the ticked work: git -C x commit')


class Kill(BaseException):
    """The process ends here: no `except Exception` sees it."""


class SwitchCase(accounts.SwitchCase):
    """Sessions with no process: `live` holds the pids that run. The stop and the resume of a
    switch are fakes that change the state files as the real ones do."""

    def setUp(self):
        super().setUp()
        os.environ['RALPHEX_CONFIG_DIR'] = str(self.tmp_home / 'none')
        self.repo = self.tmp_home / 'repo'
        self.repo.mkdir()
        self.live, self.numbers = set(), itertools.count(9_000_001)
        self.stops, self.resumes = [], []  # the sessions, in order
        self.on_stop = self.on_resume = lambda name: None
        self.errors = {}                   # session: what its resume raises
        for patch in (
                mock.patch.object(common, 'owner_gone', lambda pid, token: pid not in self.live),
                mock.patch.object(common, 'fsync_file', lambda fh: fh.flush()),  # fast
                mock.patch.object(acctswitch, 'stop_supervisor', self.fake_stop),
                mock.patch.object(acctswitch, 'resume', self.fake_resume)):
            patch.start()
            self.addCleanup(patch.stop)

    # --- the fakes

    def fake_stop(self, sdir, message):
        self.stops.append(sdir.name)
        self.live.discard(self.state_of(sdir.name)['pid'])
        self.on_stop(sdir.name)
        return acctswitch.stopped(sdir)

    def fake_resume(self, sdir, target):
        self.resumes.append(sdir.name)
        if sdir.name in self.errors:
            raise self.errors[sdir.name]
        meta = self.meta_of(sdir.name)
        new, info = f'{sdir.name}-{len(self.resumes)}', chataccount.switch_data(sdir)
        follows = {'follows_chat': chataccount.follow_list(
            meta, target, info, capabilities.tools_used(meta))} if info else {}
        self.session(new, target, **{**meta, 'restore_from': sdir.name, 'created': self.clock,
                                     **follows})
        self.set_state(sdir.name, status='stopped')
        self.on_resume(sdir.name)
        return {'session': new}

    # --- the state

    @staticmethod
    def put(path, data):
        """Write a state file of a test: not through `common`, so it has no crash point."""
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding='utf-8')

    def folder(self, name):
        return self.state / 'sessions' / name

    def state_of(self, name):
        return common.read_json(self.folder(name) / 'state.json')

    def meta_of(self, name):
        return common.read_json(self.folder(name) / 'session.json')

    def set_state(self, name, **fields):
        self.put(self.folder(name) / 'state.json', {**(self.state_of(name) or {}), **fields})

    def session(self, name, record, at=10, status='running', lost=False, argv=(), **meta):
        """A session that started under `record`, `at` seconds after START; it runs."""
        pid = next(self.numbers)
        if not lost:
            self.live.add(pid)
        self.put(self.folder(name) / 'session.json', {
            'kind': 'run', 'target': 'docs/plans/p.md', 'repo': str(self.repo),
            'argv': ['ralphex', '--no-color', 'docs/plans/p.md', *argv], 'executor': 'claude',
            'flow': self.FLOW, 'owner': 'chat-1', 'created': self.START + at, **meta,
            'account': record})
        self.set_state(name, status=status, pid=pid, pid_token=f'start of {pid}', events=[])
        return self.folder(name)

    def steps(self, **steps):
        with flows.edit_flow(self.FLOW) as info:
            info['steps'] = {sid: {'title': sid, 'state': 'running', **step}
                             for sid, step in steps.items()}

    def switched(self, *names, holder=None):
        """The chat uses each of the profiles, a new one each 1000 s; the holder."""
        holder = holder or self.make_flow()
        for n, name in enumerate(names):
            self.assertTrue(self.observe(holder, self.profile(name), 1000 if n else 0))
        return holder

    def one(self, *names, flow=accounts.SwitchCase.FLOW, session='s1', **fields):
        """A flow with one session on the first profile, and then a switch to each other one. A
        test with more than one case gives each case its own flow."""
        self.clock = self.START
        self.make_flow(flow=flow)
        self.session(session, self.profile(names[0]), flow=flow, **fields)
        return self.switched(*names, holder=flow)

    def poll(self, holder, after=1):
        self.clock += after
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            result = acctswitch.switch(holder)
        self.assertEqual(out.getvalue(), '')
        return result

    def outcomes(self, holder):
        return {name: value['outcome'] for name, value in (
            chataccount.load_holder(holder)['account_switch'].get('sessions') or {}).items()}

    def settled(self, holder):
        return bool(chataccount.load_holder(holder)['account_switch'].get('settled'))

    def lines(self, holder):
        """The switch decisions of a holder."""
        folder = holder if isinstance(holder, Path) else self.state / 'flows' / holder
        return [d for d in common.read_jsonl(folder / 'decisions.jsonl') if d['kind'] == 'switch']

    def files(self):
        """Every file of the state folder: a poll that writes nothing changes none."""
        return {str(path): (path.stat().st_mtime_ns, path.read_bytes())
                for path in self.state.rglob('*') if path.is_file()}

    def ticked(self, text=LOST_WORK):
        return mock.patch.object(uncommitted, 'resume_lost', return_value=text)


class LateLaunch(SwitchCase):

    def test_a_launch_that_never_registers_does_not_stay_open(self):
        flow = self.switched('A', 'B')
        self.session('s1', self.profile('A'), at=1001)
        self.set_state('s1', status='starting', pid=None)
        self.poll(flow)
        self.assertFalse(self.settled(flow))
        self.poll(flow, after=sessions.REGISTER_WAIT_S + 1)
        self.assertTrue(self.settled(flow))


class ManySwitches(SwitchCase):

    @staticmethod
    def kill_at(point):
        def crash(name):
            if name == f'account-switch.{point}':
                raise Kill(name)
        return crash


class Detect(SwitchCase):

    def test_a_switch_that_is_not_stored_yet(self):
        flow = self.one('A')
        before = self.files()
        found = acctswitch.detect(flow, self.profile('B'))
        self.assertIsNone(found['switch'])
        self.assertEqual([m['session'] for m in found['moves']], ['s1'])
        self.assertEqual((found['old'], found['new']), ('A', 'B'))
        for same in (self.profile('A'), None, {}):
            self.assertIsNone(acctswitch.detect(flow, same))
        self.assertEqual(self.files(), before)


class Refused(SwitchCase):
    """blocked, held, failed and ended."""

    def stop_flow_now(self, flow):
        with flows.edit_flow(flow) as info:
            info['state'] = 'stopping'

    def test_a_flow_stop_after_the_resume_leaves_the_move_as_it_is(self):
        flow = self.one('A', 'B')
        with mock.patch.object(common, 'crash_point', ManySwitches.kill_at('resume-s1.done')), \
                self.assertRaises(Kill):
            self.poll(flow)
        self.stop_flow_now(flow)
        self.poll(flow)
        self.assertEqual((self.resumes, self.outcomes(flow)), (['s1'], {'s1': 'moved'}))
        self.assertEqual(journal.open_ops(self.state / 'flows' / flow / 'ops'), [])


class StopSupervisor(SwitchCase):
    """The real stop: the message, the wait and the last resort."""

    def setUp(self):
        self.stop = acctswitch.stop_supervisor  # before SwitchCase puts its fake there
        super().setUp()
        self.sdir = self.session('s1', self.profile('A'))
        self.pid = self.state_of('s1')['pid']
        self.killed, self.released = [], []
        for patch in (
                mock.patch.object(acctswitch, 'STOP_WAIT_S', 0.1),
                mock.patch.object(acctswitch, 'GONE_S', 0.1),
                mock.patch.object(common, 'kill_tree', lambda pid, graceful=True: (
                    self.killed.append(pid), self.live.discard(pid))),
                mock.patch.object(jobs, 'release_job', lambda *job: self.released.append(job))):
            patch.start()
            self.addCleanup(patch.stop)

    def inbox(self):
        return [common.read_json(path) for path in (self.sdir / 'inbox').glob('*.json')]

    def test_a_supervisor_that_stays_is_killed_only_when_its_token_matches(self):
        for token in ('another start', None):
            with self.subTest(token), mock.patch.object(common, 'process_token',
                                                        return_value=token), \
                    self.assertRaisesRegex(flows.FlowError, f'process {self.pid}.*AP resume s1'):
                self.stop(self.sdir, {})
        self.set_state('s1', pid_token=None)  # an old supervisor has no token
        with mock.patch.object(common, 'process_token', return_value=None), \
                self.assertRaises(flows.FlowError):
            self.stop(self.sdir, {})
        self.assertEqual((self.killed, self.released), ([], []))
        self.set_state('s1', pid_token='mine')
        common.write_json(self.sdir / 'session.json', {'launch': {'method': 'launchd',
                                                                  'label': 'l1'}})
        with mock.patch.object(common, 'process_token', return_value='mine'):
            self.assertEqual(self.stop(self.sdir, {}), {'pid': self.pid})
        self.assertEqual((self.killed, self.released), ([self.pid], [('launchd', 'l1')]))


class UserStop(SwitchCase):
    """AP stop of a session that an account switch moves."""

    def setUp(self):
        super().setUp()
        self.sdir = self.session('s1', self.profile('A'))
        self.live.add(os.getpid())  # it holds the locks: a stop takes over no lock of a live process
        for patch in (mock.patch.object(common, 'pid_alive', self.alive),
                      mock.patch.object(common, 'kill_tree', lambda *a, **kw: None),
                      mock.patch.object(jobs, 'release_job')):
            patch.start()
            self.addCleanup(patch.stop)

    def alive(self, pid):
        """A supervisor that gets a stop ends its session as stopped."""
        for path in (self.state / 'sessions').glob('*/inbox/*.json'):
            name = path.parent.parent.name
            if (common.read_json(path) or {}).get('stop') and self.state_of(name)['pid']:
                self.live.discard(self.state_of(name)['pid'])
                self.set_state(name, status='stopped')
        return pid in self.live

    def test_a_supervisor_that_registers_too_late_finds_the_stop(self):
        self.switched('A', 'B')
        self.poll(self.FLOW)
        self.set_state('s1-1', status='starting', pid=None)
        with mock.patch.object(sessions, 'REGISTER_WAIT_S', 0.2):
            out = control.stop_session(self.sdir)
        self.assertEqual((out['session'], out['status']), ('s1-1', 'stop queued'))
        message, = (self.folder('s1-1') / 'inbox').glob('*.json')
        self.assertEqual(common.read_json(message), {'stop': True})

    def test_a_session_that_only_the_user_resumed_is_stopped_itself(self):
        self.clock += 100
        self.fake_resume(self.sdir, self.profile('A'))
        self.assertEqual(chataccount.chain(self.sdir)[-1][0].name, 's1-1')
        self.assertEqual(control.stop_session(self.sdir)['session'], 's1')
        self.assertEqual(self.state_of('s1-1')['status'], 'running')


class WatchCase(SwitchCase):
    """`flow next` and `next` in this process. Each poll moves the clock, and first runs the next
    call of `polls`: what another process does meanwhile."""

    def setUp(self):
        super().setUp()
        for name in HOST_VARS:
            os.environ.pop(name, None)  # the account SwitchCase puts the environment back
        self.polls = []
        fake_time = types.SimpleNamespace(sleep=self.tick)
        for patch in (*(mock.patch.object(module, 'now', lambda: self.clock)
                        for module in (flowwatch, flows, questions, watch)),
                      mock.patch.object(flowwatch, 'time', fake_time),
                      mock.patch.object(watch, 'time', fake_time)):
            patch.start()
            self.addCleanup(patch.stop)

    def tick(self, seconds):
        self.clock += seconds
        if self.polls:
            self.polls.pop(0)()

    def use(self, name, chat='chat-1'):
        """The environment of a command, some time later: the profile and the chat."""
        self.clock += 100
        os.environ['CLAUDE_CONFIG_DIR'] = self.profile_dir(name)
        os.environ.pop('CLAUDE_CODE_SESSION_ID', None)
        if chat:
            os.environ['CLAUDE_CODE_SESSION_ID'] = chat

    def flow_next(self, flow, timeout=0):
        self.report = flowwatch.flow_next(flow, timeout)
        return flowwatch.flow_text(self.report) if self.report else None

    def next(self, name, *args, timeout=0):
        """The text of `AP next`."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli.main(['next', name, '--timeout', str(timeout), *args])
        return out.getvalue()

    def block(self, text):
        """The lines of the ACCOUNT CHANGED block."""
        lines = text.splitlines()
        start = next(n for n, line in enumerate(lines) if line.startswith('ACCOUNT CHANGED'))
        end = next(n for n, line in enumerate(lines[start:], start)
                   if line.startswith(('workers: ', 'next: ', 'seq ')))
        return lines[start:end + lines[end].startswith('workers: ')]

    def chat_account(self, holder):
        return Path(chataccount.load_holder(holder)['chat_account']['claude_config_dir']) \
            .parent.name


class FlowNext(WatchCase):
    """`flow next` observes the account, runs the switch and reports it."""

    def start(self, **fields):
        """A flow with a session on profile A, which the chat watches under profile A."""
        flow = self.one('A', **fields)
        self.use('A')
        self.assertIn('NO NEWS', self.flow_next(flow))
        return flow

    def test_the_block_says_what_happened_to_each_session(self):
        flow = self.make_flow()
        names = [f's{n}' for n in range(1, 7)]
        self.steps(**{str(n): {'state': 'running'} for n in range(1, 7)})
        for n, name in enumerate(names, 1):
            self.session(name, self.profile('A'), at=n, step=str(n))
        self.set_state('s6', status='failed', limit={'handled_by': 'agent'})
        work = f'{LOST_WORK}\n{uncommitted.RESUME_AGAIN}'
        self.errors.update(s3=flows.FlowError(work), s4=OSError('no space left'))
        self.on_stop = lambda name: self.set_state(name, status='done') if name == 's5' else None
        self.switched('A', holder=flow)
        self.use('B')
        with mock.patch.object(uncommitted, 'resume_lost',
                               lambda meta, kind: work if meta['step'] == '2' else None):
            text = self.flow_next(flow)
        why, commit, again = work.splitlines()
        self.assertEqual(self.block(text), [
            'ACCOUNT CHANGED: A → B · Story 1, 2, 3, 4, 5, 6',
            '- MOVED (Story 1: 1 · run): session s1 continues as s1-1 on B',
            '- BLOCKED (Story 2: 2 · run): session s2 still runs on the old account. Do this '
            'step, then it moves:', f'  {why}', f'  {commit}',
            '- HELD (Story 3: 3 · run): session s3 is stopped. Do this step, then run AP resume '
            's3:', f'  {why}', f'  {commit}', f'  {again}',
            '- FAILED (Story 4: 4 · run): session s4 did not start again: no space left · run '
            'AP resume s4',
            '- ENDED (Story 5: 5 · run): session s5 does not go on: it is done',
            '- LONG-LIMIT (Story 6: 6 · run): session s6 failed on a long limit before the switch '
            'and is not moved: run AP resume s6',
            f'workers: run AP flow recover --flow {flow}'])
        self.assertNotIn('LOST', text)
        self.assertEqual(self.report['lost'], [])


class LoginDuringTheWait(WatchCase):
    """A waiting `flow next` sees a new `/login` in its own folder."""

    def setUp(self):
        super().setUp()
        self.flow = self.make_flow()
        self.old = self.profile('A', uuid=accounts.UUID_A)
        self.file = Path(self.profile_dir('A')) / '.claude.json'
        self.session('s1', self.old)
        self.use('A')
        self.flow_next(self.flow)

    def login(self, uuid=accounts.UUID_B, after=10):
        """A new login, with another file time also where the clock of the files is coarse."""
        accounts.write_login(self.file.parent, uuid)
        at = self.file.stat().st_mtime + after
        os.utime(self.file, (at, at))

    def stored(self):
        return chataccount.load_holder(self.flow)['chat_account']

    def test_a_hook_that_comes_just_before_the_write_wins(self):
        new, real, hook = self.profile('A', uuid=accounts.UUID_B), chataccount.edit_holder, []

        def hook_first(holder):
            if not hook:
                hook.append(True)
                self.observe(holder, self.profile('B'))
            return real(holder)
        with mock.patch.object(chataccount, 'edit_holder', hook_first):
            self.assertFalse(chataccount.observe(self.flow, new, 'chat-1', login_only=True))
        self.assertEqual(self.chat_account(self.flow), 'B')
        self.assertTrue(chataccount.observe(self.flow, new, 'chat-1'))  # any other observation

    def test_a_call_that_lost_the_watch_records_no_login(self):
        def newer():
            self.put(self.state / 'flows' / self.flow / 'watcher.json', {'pid': 1})
            self.login()
        self.polls = [newer]
        self.assertIsNone(self.flow_next(self.flow, 60))
        self.assertEqual((self.stored(), self.stops), (self.old, []))


class NoLostReport(WatchCase):
    """`flow next` gives no LOST line for a session that a switch deals with."""

    def lost(self, flow):
        self.use('B')
        self.flow_next(flow)
        return [s['session'] for s in self.report['lost']]

    def pending(self, **fields):
        """A lost session on the old account, and a switch that no pass has seen yet."""
        self.live.add(os.getpid())  # this process holds the locks of "another process"
        return self.one('A', 'B', lost=True, **fields)

    def test_an_open_move_waits_for_a_busy_lock(self):
        flow = self.pending()
        self.errors['s1'] = common.LockTimeout('busy')
        self.assertEqual(self.lost(flow), [])
        self.assertTrue(acctswitch.in_move(flow, 's1'))
        self.errors.clear()
        self.assertEqual(self.lost(flow), [])
        self.assertFalse(acctswitch.in_move(flow, 's1'))


class Next(WatchCase):
    """`next` of a session of a flow: it observes nothing and runs the stored switch."""

    def open_move(self, flow):
        """The journal of another process that moves s1 now."""
        self.put(journal.ops_dir(flow=flow) / 'account-switch.json', {
            'kind': 'account-switch', 'key': None, 'steps': ['stop-s1', 'resume-s1'], 'done': {},
            'params': {'switch': chataccount.load_holder(flow)['account_switch']['id']},
            'data': {'moves': {'s1': {'parts': ['claude']}}}})

    def test_the_json_report(self):
        self.one('A', 'B')
        self.use('A')
        out = json.loads(self.next('s1', '--json'))
        self.assertEqual((out['account_changed']['new_session'], out['account_changed']['next']),
                         ('s1-1', 'AP next s1-1 --catch-up'))
        self.assertFalse(out['heartbeat'])

    def test_a_session_that_another_process_moves_is_not_lost(self):
        flow = self.one('A', 'B', lost=True)
        self.open_move(flow)
        self.use('A', chat='chat-9')
        text = self.next('s1')  # at once
        self.assertIn('session s1 · run · switching\nNO NEWS · run AP next s1 again', text)
        self.polls = [lambda: None, lambda: acctswitch.switch(flow)]
        text = self.next('s1', timeout=60)
        self.assertIn('session s1 continues as s1-1 on B', text)
        self.assertNotIn('LOST', text)
        self.assertEqual((self.polls, self.resumes), ([], ['s1']))

    def test_a_held_session_names_the_step_of_the_user(self):
        self.one('A', 'B')
        self.errors['s1'] = flows.FlowError(LOST_WORK)
        self.use('A')
        for _ in range(2):
            text = self.next('s1')
            self.assertIn('ACCOUNT CHANGED: A → B\n- HELD (run): session s1 is stopped. Do this '
                          'step, then run AP resume s1:\n  exact resume lost: Task 1', text)
        self.assertEqual((self.stops, self.resumes), (['s1'], ['s1']))


class NextWithNoFlow(WatchCase):
    """`next` of a session with no flow.json: its chat has no `flow next`."""

    def start(self, chat='chat-1', **fields):
        holder = self.session('s1', self.profile('A'), flow=CHAIN, **fields)
        self.use('A', chat)
        self.assertIn('NO NEWS', self.next('s1'))
        self.assertEqual(self.chat_account(holder), 'A')
        return holder

    def test_the_account_is_recorded_after_the_takeover_under_the_watch_lock(self):
        holder, seen = self.start(), []

        def record(found, chat):
            seen.append((found, chat, self.meta_of('s1')['owner'],
                         (self.folder('s1') / 'watcher.lock').exists()))
        self.use('B', chat='chat-2')
        with mock.patch.object(chataccount, 'record_chat', record):
            self.next('s1')
        self.assertEqual(seen, [(holder, 'chat-2', 'chat-2', True)])


class RealResume(resumes.ResumeCase):
    """A switch with the real resume of a lost session; a job handle stands for the supervisor."""

    START = resumes.SwitchedAccount.START
    record = resumes.SwitchedAccount.record
    lost = resumes.SwitchedAccount.lost
    observed = resumes.SwitchedAccount.switch
    fake_job = resumes.SwitchedAccount.fake_job

    def poll(self, ctx):
        """One pass in this process, which prints nothing and keeps the folder."""
        out, here = io.StringIO(), os.getcwd()
        with self.in_case(ctx), self.fake_job() as env, contextlib.redirect_stdout(out), \
                mock.patch.object(common, 'LOCK_WAIT_S', 0.2):
            result = acctswitch.switch(ctx.flow)
            self.assertEqual(os.getcwd(), here)
        self.assertEqual(out.getvalue(), '')
        return result, env

    def test_the_error_that_a_command_printed(self):
        for text, expected in (('{"error": "a"}\n', 'a'), ('x\n{"error": "b"}\n[]\n', 'b'),
                               ('', 'the launch was refused'), ('{"ok": 1}', 'the launch was refused')):
            self.assertEqual(acctswitch.printed_error(text), expected)


class ReservedLaunch(unittest.TestCase):
    """A busy lock of a launch: the caller of a reserved launch gets it, a command ends."""

    def test_a_lock_timeout_reaches_only_the_caller_of_a_reserved_launch(self):
        with mock.patch.object(sessions, 'launch_session', side_effect=common.LockTimeout('busy')):
            with self.assertRaises(common.LockTimeout):
                sessions.launch_reserved('s1', 'run', 'p.md', [], 1)
            out = io.StringIO()
            with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
                sessions.start_session('run', 'p.md', [], 1)
            self.assertEqual(json.loads(out.getvalue()), {'error': 'busy'})


if __name__ == '__main__':
    unittest.main()
