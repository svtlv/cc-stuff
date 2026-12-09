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
import threading
import types
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)
from autopilot_driver import (  # noqa: E402
    account, acctswitch, capabilities, chataccount, cli, common, control, flowcmd, flows,
    flowwatch, jobs, journal, questions, sessions, switchreport, uncommitted, watch)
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

    def session_lines(self, holder):
        return [(d['session'], d['outcome']) for d in self.lines(holder) if d.get('session')]

    def account_of(self, name):
        return Path(self.meta_of(name)['account']['claude_config_dir']).parent.name

    def files(self):
        """Every file of the state folder: a poll that writes nothing changes none."""
        return {str(path): (path.stat().st_mtime_ns, path.read_bytes())
                for path in self.state.rglob('*') if path.is_file()}

    def assert_quiet(self, holder, polls=2):
        before, calls = self.files(), (len(self.stops), len(self.resumes))
        for _ in range(polls):
            self.poll(holder)
        self.assertEqual(self.files(), before)
        self.assertEqual((len(self.stops), len(self.resumes)), calls)

    def ticked(self, text=LOST_WORK):
        return mock.patch.object(uncommitted, 'resume_lost', return_value=text)

    def manual_resume(self, flow, name='s1'):
        """AP resume of the user, then the next poll: the outcome is `moved`."""
        self.errors.clear()
        new = self.fake_resume(self.folder(name), self.profile('B'))['session']
        calls = list(self.resumes)
        self.poll(flow)
        value = chataccount.load_holder(flow)['account_switch']['sessions'][name]
        self.assertEqual((value['outcome'], value['new_session']), ('moved', new))
        self.assertTrue(self.settled(flow))
        self.assertEqual(self.resumes, calls)
        self.assert_quiet(flow)

    def assert_stays(self, holder, polls=2):
        """No session is stopped or resumed, and the switch is settled."""
        for _ in range(polls):
            self.poll(holder)
        self.assertEqual((self.stops, self.resumes), ([], []))
        self.assertTrue(self.settled(holder))


class WhichSessions(SwitchCase):
    """The sessions that a switch moves, and the ones that it leaves alone."""

    def test_a_session_of_the_chat_moves_once(self):
        flow = self.one('A', 'B')
        out = self.poll(flow)
        self.assertEqual((self.stops, self.resumes), (['s1'], ['s1']))
        self.assertEqual((self.account_of('s1-1'), self.outcomes(flow)), ('B', {'s1': 'moved'}))
        self.assertIsNone(out['busy'])
        self.assertEqual(out['sessions']['s1']['new_session'], 's1-1')
        self.assertTrue(out['settled'])
        self.assertEqual(list((self.state / 'flows' / flow / 'ops').glob('*.json')), [])
        self.assert_quiet(flow)

    def test_with_no_switch_nothing_happens(self):
        flow = self.make_flow()
        self.session('s1', self.profile('A'))
        for names in ((), ('A',)):
            self.switched(*names, holder=flow)
            self.assertIsNone(acctswitch.switch(flow))
            self.assertIsNone(acctswitch.detect(flow))
        self.assertIsNone(acctswitch.switch('flow-unknown'))
        self.assertIsNone(acctswitch.detect('flow-unknown'))
        self.assertEqual(self.stops, [])

    def test_a_separate_runner_account_stays(self):
        flow = self.make_flow()
        self.session('s1', self.profile('C'))
        self.switched('A', 'B', holder=flow)
        self.assert_stays(flow)

    def test_an_unknown_login_is_no_switch(self):
        flow = self.make_flow()
        old = self.profile('A', uuid=accounts.UUID_A)
        self.session('s1', old)
        self.observe(flow, old)
        self.observe(flow, dict(old, account_id=accounts.UNKNOWN), 100)
        self.assertIsNone(acctswitch.switch(flow))
        # the login of the session is not known: a new login of the chat claims nothing about it
        self.session('s1', dict(old, account_id=accounts.UNKNOWN))
        self.observe(flow, self.profile('A', uuid=accounts.UUID_B), 100)
        self.assert_stays(flow)

    def test_a_login_in_the_same_folder_moves_a_session_older_than_since(self):
        flow = self.make_flow()
        old = self.profile('A', uuid=accounts.UUID_A)
        self.session('s1', old, at=10)
        self.switched('Z', holder=flow)
        self.observe(flow, old, 1000)  # since: 1000
        new = self.profile('A', uuid=accounts.UUID_B)
        self.observe(flow, new, 1000)
        self.poll(flow)
        self.assertEqual((self.stops, self.resumes), (['s1'], ['s1']))
        self.assertEqual(self.meta_of('s1-1')['account'], new)
        self.assert_quiet(flow)

    def test_a_codex_change_moves_only_the_codex_part_of_sessions_that_use_codex(self):
        flow, a = self.make_flow(), self.profile('A', codex='cx-a')
        self.steps(**{str(n): {} for n in range(1, 5)})
        self.session('review', a, step='1')
        self.session('executor', a, step='2', executor='codex')
        self.session('claude', a, step='3', argv=['--external-review-tool=none'])
        self.session('mixed', self.profile('C', codex='cx-a'), step='4')
        self.observe(flow, a)
        self.observe(flow, self.profile('A', codex='cx-b'), 1000)
        self.poll(flow)
        self.assertEqual(sorted(self.stops), ['executor', 'mixed', 'review'])
        moved = {meta['restore_from']: meta['account'] for meta in map(
            self.meta_of, os.listdir(self.state / 'sessions')) if meta.get('restore_from')}
        self.assertEqual(moved, {'review': self.profile('A', codex='cx-b'),
                                 'executor': self.profile('A', codex='cx-b'),
                                 'mixed': self.profile('C', codex='cx-b')})
        self.assertTrue(self.settled(flow))

    def test_a_claude_change_moves_only_sessions_with_the_claude_executor(self):
        flow = self.one('A', 'B', executor='codex')
        self.assert_stays(flow)

    def test_a_codex_runner_that_kept_the_old_claude_folder_follows_the_codex_home(self):
        flow = self.make_flow()
        self.session('s1', self.profile('A', codex='cx-a'), executor='codex')
        self.observe(flow, self.profile('A', codex='cx-a'))
        self.observe(flow, self.profile('B', codex='cx-a'), 1000)
        self.assert_stays(flow)
        self.observe(flow, self.profile('B', codex='cx-b'), 1000)
        self.poll(flow)
        self.assertEqual(self.meta_of('s1-1')['account'], self.profile('A', codex='cx-b'))

    def test_a_session_that_ended_stays(self):
        flow = self.make_flow()
        for n, status in enumerate(sessions.ENDED):
            self.session(f's{n}', self.profile('A'), status=status, step=str(n))
        self.assert_stays(self.switched('A', 'B', holder=flow))

    def test_a_flow_that_stops_or_is_done_moves_nothing(self):
        for state in flows.QUIET_STATES:
            with self.subTest(state):
                flow = self.one('A', 'B')
                with flows.edit_flow(flow) as info:
                    info['state'] = state
                self.assert_quiet(flow)
                self.assertEqual(acctswitch.detect(flow)['moves'], [])

    def test_a_lost_session_that_is_current_moves_with_no_stop(self):
        flow = self.one('A', 'B', lost=True)
        self.poll(flow)
        self.assertEqual((self.stops, self.resumes), ([], ['s1']))
        self.assertEqual(self.outcomes(flow), {'s1': 'moved'})

    def test_a_lost_session_that_something_replaced_stays(self):
        a = self.profile('A')
        for case, step, newer in (
                ('run', {}, {'kind': 'run'}), ('plan', {}, {'kind': 'plan'}),
                ('done', {'state': 'done'}, None),
                ('skipped', {'state': 'failed'}, None),
                ('set-aside', {'state': 'blocked'}, None),
                ('again', {'history': [{'to': 'queued', 't': self.START + 50}]}, None)):
            with self.subTest(case):
                flow = self.one('A', 'B', flow=f'flow-{case}', session=case, lost=True, step='1')
                with flows.edit_flow(flow) as info:
                    info['steps'] = {'1': {'state': 'running', **step}}
                if newer:
                    self.session(f'{case}-new', a, at=20, status='done', step='1', flow=flow,
                                 **newer)
                self.assert_stays(flow)

    def test_a_lost_session_whose_story_goes_on_moves(self):
        for case, step in (
                ('started', {'history': [{'to': 'queued', 't': self.START + 5},
                                         {'to': 'merging', 't': self.START + 50}]}),
                ('conflict', {'state': 'blocked', 'conflicts': ['a.py']})):
            with self.subTest(case):
                flow = self.one('A', 'B', flow=f'flow-{case}', session=case, lost=True, step='1')
                with flows.edit_flow(flow) as info:
                    info['steps'] = {'1': {'state': 'running', **step}}
                self.poll(flow)
                self.assertEqual(self.outcomes(flow), {case: 'moved'})

    def test_a_long_limit_session_of_a_failed_story_is_still_named(self):
        flow = self.one('A', 'B', status='failed', step='1')
        self.set_state('s1', limit={'handled_by': 'agent'})
        self.steps(**{'1': {'state': 'failed'}})
        self.poll(flow)
        self.assertEqual((self.outcomes(flow), self.resumes), ({'s1': 'long-limit'}, []))

    def test_only_the_newest_session_of_a_story_and_kind_moves(self):
        flow, a = self.make_flow(), self.profile('A')
        self.steps(**{'1': {}, '2': {}})
        self.session('old', a, at=10, step='1')
        self.session('run', a, at=20, step='Story 1')
        self.session('plan', a, at=15, step='1', kind='plan')
        self.session('other', a, at=5, step='2')
        self.poll(self.switched('A', 'B', holder=flow))
        self.assertEqual(sorted(self.stops), ['other', 'plan', 'run'])

    def test_each_decision_model_moves_and_hides_no_other_session(self):
        flow, a = self.make_flow(), self.profile('A')
        self.session('plan', a, at=5, kind='plan', lost=True)  # a flow-level session: no step
        for n, name in enumerate(('d1', 'd2')):
            self.session(name, a, at=10 + n, kind='decide', target=f'{flow}.{name}',
                         decision=f'{flow}.{name}')
        self.poll(self.switched('A', 'B', holder=flow))
        self.assertEqual(sorted(self.stops), ['d1', 'd2'])
        self.assertEqual(sorted(self.resumes), ['d1', 'd2', 'plan'])

    def test_a_long_limit_session_is_named_and_not_moved(self):
        flow = self.one('A', 'B', status='failed')
        self.set_state('s1', limit={'handled_by': 'agent'})
        self.assert_stays(flow)
        self.assertEqual(self.session_lines(flow), [('s1', 'long-limit')])
        self.assertIn('AP resume s1', self.lines(flow)[-1]['text'])
        self.assertEqual([x['session'] for x in acctswitch.detect(flow)['long_limit']], ['s1'])
        self.assert_quiet(flow)

    def test_a_long_limit_session_of_another_account_is_not_named(self):
        flow = self.make_flow()
        self.session('s1', self.profile('C'), status='failed')
        self.set_state('s1', limit={'handled_by': 'agent'})
        self.assert_stays(self.switched('A', 'B', holder=flow))
        self.assertEqual(self.session_lines(flow), [])

    def test_a_session_of_another_flow_stays(self):
        self.session('other', self.profile('A'), flow='flow-other')
        self.assert_stays(self.switched('A', 'B'))

    def test_a_damaged_session_is_left_out(self):
        flow = self.one('A', 'B')
        self.put(self.folder('bad') / 'session.json', ['no', 'object'])
        self.put(self.folder('bare') / 'session.json', {'flow': flow})
        self.poll(flow)
        self.assertEqual(self.stops, ['s1'])


class LateLaunch(SwitchCase):

    def test_a_session_of_an_old_process_moves_on_the_next_poll(self):
        flow = self.switched('A', 'B')  # at 1000
        self.poll(flow)
        self.assertTrue(self.settled(flow))
        self.session('s1', self.profile('A'), at=1100)
        self.poll(flow)
        self.assertEqual((self.stops, self.resumes), (['s1'], ['s1']))
        self.assertTrue(self.settled(flow))

    def test_a_run_that_starts_on_a_left_account_later_stays(self):
        flow = self.switched('A', 'B')
        self.session('s1', self.profile('A'), at=1000 + chataccount.LATE_LAUNCH_S + 1)
        self.clock += 1000
        self.assert_stays(flow)
        self.observe(flow, self.profile('C'), 1000)  # also after one more switch
        self.assert_stays(flow)

    def test_a_run_that_starts_later_stays_also_with_two_known_logins(self):
        a = self.profile('A', uuid=accounts.UUID_A)
        flow = self.make_flow()
        self.observe(flow, a)
        self.observe(flow, self.profile('B', uuid=accounts.UUID_B), 1000)
        self.session('s1', a, at=1000 + chataccount.LATE_LAUNCH_S + 1)
        self.clock += 1000
        self.assert_stays(flow)

    def test_a_session_that_is_not_registered_waits_for_the_next_pass(self):
        flow = self.switched('A', 'B')
        self.poll(flow)
        self.session('s1', self.profile('A'), at=1001)
        pid = self.state_of('s1')['pid']
        self.set_state('s1', status='starting', pid=None)
        self.poll(flow)
        self.assertEqual(self.stops, [])
        self.assertFalse(self.settled(flow))
        self.assert_quiet(flow)
        self.set_state('s1', status='running', pid=pid)
        self.poll(flow)
        self.assertEqual(self.stops, ['s1'])
        self.assertTrue(self.settled(flow))

    def test_a_launch_that_never_registers_does_not_stay_open(self):
        flow = self.switched('A', 'B')
        self.session('s1', self.profile('A'), at=1001)
        self.set_state('s1', status='starting', pid=None)
        self.poll(flow)
        self.assertFalse(self.settled(flow))
        self.poll(flow, after=sessions.REGISTER_WAIT_S + 1)
        self.assertTrue(self.settled(flow))


class ManySwitches(SwitchCase):

    def test_three_sessions_give_one_stop_and_one_resume_step_each(self):
        flow, names = self.make_flow(), ['s1', 's2', 's3']
        self.steps(**{'1': {}, '2': {}, '3': {}})
        for n, name in enumerate(names, 1):
            self.session(name, self.profile('A'), step=str(n))
        self.switched('A', 'B', holder=flow)
        points = []
        with mock.patch.object(common, 'crash_point', points.append):
            self.poll(flow)
        for name in names:
            for step in acctswitch.SWITCH_STEPS:
                self.assertEqual(points.count(f'account-switch.{step}-{name}.done'), 1)
        self.assertEqual((self.stops, self.resumes), (names, names))
        self.assertEqual(points.count('account-switch.begin'), 3)  # one for each new move
        self.assertEqual(points.count('account-switch.end'), 1)

    def test_settled_switch_back_stops_nothing(self):
        flow = self.one('A', 'B')
        self.poll(flow)
        self.observe(flow, self.profile('A'), 1000)
        self.poll(flow)
        self.assertEqual((self.stops, self.resumes), (['s1', 's1-1'],) * 2)
        self.assertEqual(self.account_of('s1-1-2'), 'A')
        self.assertTrue(self.settled(flow))
        self.assert_quiet(flow)

    def test_a_switch_back_before_the_first_pass_moves_nothing(self):
        self.assert_stays(self.one('A', 'B', 'A'))

    def test_two_switches_before_the_first_pass_end_on_the_newest_account(self):
        flow = self.one('A', 'B', 'C')
        self.poll(flow)
        self.assertEqual((self.stops, self.account_of('s1-1')), (['s1'], 'C'))

    def test_a_newer_switch_after_the_stop_gives_one_resume_on_the_newest_account(self):
        flow = self.one('A', 'B')
        self.on_stop = lambda name: self.observe(flow, self.profile('C'), 10)
        self.poll(flow)
        self.assertEqual((self.stops, self.resumes), (['s1'], ['s1']))
        self.assertEqual((self.account_of('s1-1'), self.outcomes(flow)), ('C', {'s1': 'moved'}))
        self.assertEqual(common.read_json(self.folder('s1') / 'switch.json')['switch'],
                         chataccount.load_holder(flow)['account_switch']['id'])
        self.assert_quiet(flow)

    def test_a_switch_back_after_the_stop_resumes_on_the_old_account(self):
        flow = self.one('A', 'B')
        self.on_stop = lambda name: self.observe(flow, self.profile('A'), 10)
        self.poll(flow)
        self.assertEqual((self.stops, self.resumes), (['s1'], ['s1']))
        self.assertEqual(self.account_of('s1-1'), 'A')
        self.assert_quiet(flow)

    def test_a_newer_switch_of_the_other_part_after_the_stop_moves_both_parts(self):
        flow = self.make_flow()
        self.session('s1', self.profile('A', codex='cx-a'))
        self.observe(flow, self.profile('A', codex='cx-a'))
        self.observe(flow, self.profile('B', codex='cx-a'), 1000)
        self.on_stop = lambda name: self.observe(flow, self.profile('B', codex='cx-b'), 10)
        self.poll(flow)
        self.assertEqual(self.meta_of('s1-1')['account'], self.profile('B', codex='cx-b'))
        self.assertEqual(self.resumes, ['s1'])

    def test_an_older_pass_writes_no_outcome_into_a_newer_switch(self):
        flow = self.one('A', 'B')

        def newer(name):
            self.on_resume = lambda name: None
            self.observe(flow, self.profile('C'), 10)
        self.on_resume = newer  # the new session s1-1 is on B already
        self.poll(flow)
        self.assertEqual((self.stops, self.resumes), (['s1', 's1-1'],) * 2)
        self.assertEqual(self.outcomes(flow), {'s1-1': 'moved'})
        self.assertEqual(self.account_of('s1-1-2'), 'C')
        self.assert_quiet(flow)

    def test_a_kill_after_the_stop_and_a_newer_switch(self):
        for name, newest in (('other', 'C'), ('back', 'A')):
            with self.subTest(newest):
                self.stops.clear()
                self.resumes.clear()
                flow = self.one('A', 'B', flow=f'flow-{name}', session=name)
                with mock.patch.object(common, 'crash_point', self.kill_at(f'stop-{name}.done')), \
                        self.assertRaises(Kill):
                    self.poll(flow)  # no step is marked: the journal alone does not keep it
                self.observe(flow, self.profile(newest), 1000)
                self.poll(flow)
                self.assertEqual((self.stops, self.resumes), ([name], [name]))
                self.assertEqual(self.account_of(f'{name}-1'), newest)
                self.assert_quiet(flow)

    def test_a_kill_before_the_stop_and_a_switch_back_moves_nothing(self):
        flow = self.one('A', 'B')
        with mock.patch.object(common, 'crash_point', self.kill_at('stop-s1.before')), \
                self.assertRaises(Kill):
            self.poll(flow)
        self.observe(flow, self.profile('A'), 1000)
        self.assert_stays(flow)
        self.assertEqual(journal.open_ops(self.state / 'flows' / flow / 'ops'), [])

    @staticmethod
    def kill_at(point):
        def crash(name):
            if name == f'account-switch.{point}':
                raise Kill(name)
        return crash

    def test_a_busy_move_goes_on_in_the_journal_of_a_newer_switch(self):
        flow = self.make_flow()
        self.steps(**{'1': {}, '2': {}})
        self.session('s1', self.profile('A'), step='1')
        self.switched('A', 'B', holder=flow)
        self.errors['s1'] = common.LockTimeout('busy')
        self.assertEqual(self.poll(flow)['busy'], 'busy')
        self.session('s2', self.profile('B'), at=1500, step='2')
        self.observe(flow, self.profile('C'), 1000)
        self.assertEqual(self.poll(flow)['busy'], 'busy')
        self.assertEqual(self.account_of('s2-3'), 'C')
        record, = journal.open_ops(self.state / 'flows' / flow / 'ops')
        self.assertEqual(record['params'],
                         {'switch': chataccount.load_holder(flow)['account_switch']['id']})
        self.assertIsNone(record['data']['moves']['s1'].get('outcome'))
        del self.errors['s1']
        self.assertIsNone(self.poll(flow)['busy'])
        self.assertEqual((self.stops, self.account_of('s1-4')), (['s1', 's2'], 'C'))
        self.assertEqual(self.outcomes(flow), {'s1': 'moved', 's2': 'moved'})


class NoFlow(SwitchCase):
    """A session with no flow.json: the holder is the first session of its resume chain."""

    def chain(self):
        return self.session('s1', self.profile('A'), flow=CHAIN)

    def test_a_session_with_no_flow_moves(self):
        holder = self.switched('A', 'B', holder=self.chain())
        self.poll(holder)
        self.assertEqual((self.stops, self.account_of('s1-1')), (['s1'], 'B'))
        self.assertEqual(self.session_lines(holder), [('s1', 'moved')])
        self.assert_quiet(holder)

    def test_second_switch_with_no_flow_is_not_lost(self):
        for name in ('C', 'A'):  # another account, and a switch back
            with self.subTest(name):
                self.stops.clear()
                self.resumes.clear()
                self.clock = self.START
                holder = self.session(f'x{name.lower()}', self.profile('A'), flow=CHAIN)
                self.switched('A', 'B', holder=holder)
                self.poll(holder)
                newest = self.folder(f'{holder.name}-1')
                self.assertEqual(chataccount.holder_of(newest), holder)
                # no command observed the new session yet
                self.assertTrue(self.observe(chataccount.holder_of(newest), self.profile(name), 10))
                self.poll(holder)
                self.assertEqual((self.stops, self.resumes), ([holder.name, newest.name],) * 2)
                self.assertEqual(self.account_of(f'{newest.name}-2'), name)
                self.assert_quiet(holder)

    def test_the_account_of_the_chat_is_observed_first(self):
        holder = self.switched('A', holder=self.chain())
        for chat, stops in (('chat-2', []), (None, []), ('chat-1', ['s1'])):
            acctswitch.switch(holder, self.profile('B'), chat)
            self.assertEqual(self.stops, stops)


class Journaled(SwitchCase):
    """A kill at any point repeats no stop and no resume."""

    def killed(self, flow, number):
        """One pass that ends at its crash point `number`; the points that it passed."""
        points = []

        def crash(name):
            points.append(name)
            if len(points) == number:
                raise Kill(name)
        with mock.patch.object(common, 'crash_point', crash), contextlib.suppress(Kill):
            self.poll(flow)
        return points

    def case(self, number):
        self.stops.clear()
        self.resumes.clear()
        name = f'k{number}'
        return self.one('A', 'B', flow=f'flow-{number}', session=name), name

    def test_a_kill_at_every_point_repeats_no_stop_and_no_resume(self):
        for number in itertools.count(1):
            flow, name = self.case(number)
            points = self.killed(flow, number)
            with self.subTest(point=f'{number}: {points[-1]}'):
                self.poll(flow)
                self.assertEqual((self.stops, self.resumes), ([name], [name]))
                self.assertEqual(self.outcomes(flow), {name: 'moved'})
                self.assertEqual(self.session_lines(flow), [(name, 'moved')])
                self.assertEqual(len(self.lines(flow)), 2)  # the switch, and the session
                self.assertEqual(journal.open_ops(self.state / 'flows' / flow / 'ops'), [])
                self.assertTrue(self.settled(flow))
                self.assert_quiet(flow)
            if len(points) < number:
                break  # the pass came to its end
        expected = journal.crash_points(
            'account-switch', [f'{step}-{name}' for step in acctswitch.SWITCH_STEPS])
        self.assertEqual(set(expected) - set(points), set())

    def test_a_kill_after_the_resume_and_before_its_marker(self):
        flow, name = self.case(1)
        with mock.patch.object(common, 'crash_point', ManySwitches.kill_at(f'resume-{name}.done')), \
                self.assertRaises(Kill):
            self.poll(flow)
        self.assertEqual(self.state_of(name)['status'], 'stopped')  # no session is ready
        self.assertEqual(acctswitch.detect(flow)['moves'], [])
        self.poll(flow)
        self.assertEqual((self.stops, self.resumes), ([name], [name]))
        self.assertEqual(self.outcomes(flow), {name: 'moved'})

    def test_a_kill_after_the_stop_message_and_before_the_exit_of_the_supervisor(self):
        def sent(sdir, message):
            common.write_json(sdir / 'inbox' / '1.json', {'switch': message})
            raise Kill
        for number, (case, account_name) in enumerate((
                ('poll', 'B'), ('switch back', 'A'), ('ticked', 'B'))):
            with self.subTest(case):
                flow, name = self.case(number)
                with mock.patch.object(acctswitch, 'stop_supervisor', sent), \
                        self.assertRaises(Kill):
                    self.poll(flow)
                self.assertIsNone(acctswitch.stopped(self.folder(name)))  # it obeys in a moment
                if case == 'switch back':
                    self.observe(flow, self.profile('A'), 10)
                with self.ticked() if case == 'ticked' else contextlib.nullcontext():
                    self.poll(flow)
                # the supervisor stops whatever comes, so the move goes on
                self.assertEqual((self.stops, self.resumes), ([name], [name]))
                self.assertEqual(self.outcomes(flow), {name: 'moved'})
                self.assertEqual(self.account_of(f'{name}-1'), account_name)

    def test_a_resume_that_a_kill_stopped_is_finished(self):
        flow, name = self.case(1)

        def unfinished(sdir):
            common.write_json(self.folder(name) / 'ops' / 'resume.json', {'kind': 'resume'})
            raise Kill
        self.on_resume = unfinished
        with self.assertRaises(Kill):
            self.poll(flow)
        self.on_resume = lambda sdir: (self.folder(name) / 'ops' / 'resume.json').unlink()
        with mock.patch.object(acctswitch, 'resume', side_effect=lambda sdir, target: (
                self.on_resume(sdir), {'session': f'{name}-1'})[1]) as again:
            self.poll(flow)
        again.assert_called_once()  # resume_session finishes its own journal
        self.assertEqual((self.stops, self.outcomes(flow)), ([name], {name: 'moved'}))

    def test_a_kill_after_a_refusal_tries_no_second_resume(self):
        flow, name = self.case(1)
        self.errors[name], real = flows.FlowError(LOST_WORK), acctswitch.edit_switch

        def then_killed(*args):
            real(*args)
            raise Kill
        with mock.patch.object(acctswitch, 'edit_switch', then_killed), self.assertRaises(Kill):
            self.poll(flow)
        self.poll(flow)
        self.assertEqual((self.stops, self.resumes), ([name], [name]))
        self.assertEqual((self.session_lines(flow), self.outcomes(flow)),
                         ([(name, 'held')], {name: 'held'}))
        self.assertEqual(journal.open_ops(self.state / 'flows' / flow / 'ops'), [])
        self.assert_quiet(flow)

    def test_a_lost_line_of_the_switch_comes_with_the_next_pass(self):
        with mock.patch.object(chataccount, 'log_change', side_effect=OSError('killed')):
            flow = self.switched('A', 'B')
        self.assertEqual(self.lines(flow), [])
        self.poll(flow)
        self.assertEqual(len(self.lines(flow)), 1)
        self.assert_quiet(flow)

    def test_a_damaged_journal_stops_no_command(self):
        flow, _ = self.case(1)
        path = journal.ops_dir(flow=flow) / 'account-switch.json'
        path.write_text('{', encoding='utf-8')
        self.assertIn('cannot be read', self.poll(flow)['busy'])
        self.assertEqual(self.stops, [])
        self.assertTrue(path.exists())

    def test_an_open_move_of_a_session_that_is_gone_ends(self):
        flow, name = self.case(1)
        self.errors[name] = common.LockTimeout('busy')
        self.poll(flow)
        for path in sorted(self.folder(name).rglob('*'), reverse=True):
            path.rmdir() if path.is_dir() else path.unlink()
        self.folder(name).rmdir()
        self.assertIsNone(self.poll(flow)['busy'])
        self.assertEqual(journal.open_ops(self.state / 'flows' / flow / 'ops'), [])
        self.assertEqual(self.outcomes(flow), {name: 'ended'})
        self.assertFalse(self.folder(name).exists())


class Decisions(SwitchCase):
    """The decision log of the holder."""

    def test_each_switch_is_logged_also_with_no_session(self):
        flow = self.make_flow()
        with flows.edit_flow(flow) as info:
            info['stage'] = 'triage'
        self.switched('A', 'B', holder=flow)
        self.assert_stays(flow)
        line, = self.lines(flow)
        stored = chataccount.load_holder(flow)['account_switch']
        self.assertEqual((line['switch'], line['switched_at'], line['by']),
                         (stored['id'], stored['switched_at'], 'autopilot'))
        self.assertEqual((line['old'], line['new'], line['stage'], line['story']),
                         ('A', 'B', 'triage', None))
        self.assertEqual(line['text'], 'ACCOUNT CHANGED: A → B')
        self.observe(flow, self.profile('A'), 100)
        self.assertEqual([d['text'] for d in self.lines(flow)][1:], ['ACCOUNT CHANGED: B → A'])

    def test_the_line_names_only_the_part_that_changed(self):
        flow = self.make_flow()
        for claude, codex in (('A', 'cx-a'), ('B', 'cx-a'), ('B', 'cx-b')):
            self.observe(flow, self.profile(claude, codex=codex), 100)
        home = {x: f', Codex home {self.tmp_home / x}' for x in ('cx-a', 'cx-b')}
        self.assertEqual([(d['old'], d['new']) for d in self.lines(flow)], [
            ('A' + home['cx-a'], 'B' + home['cx-a']), ('B' + home['cx-a'], 'B' + home['cx-b'])])

    def test_the_line_names_the_active_stories(self):
        flow = self.make_flow()
        self.steps(**{'1': {'state': 'done'}, '2': {}, '3': {'state': 'merging'}})
        self.switched('A', 'B', holder=flow)
        self.assertEqual(self.lines(flow)[0]['story'], '2, 3')

    def test_the_line_of_a_session_with_no_flow(self):
        holder = self.session('s1', self.profile('A'), flow=CHAIN, kind='plan')
        self.switched('A', 'B', holder=holder)
        self.assertEqual([(d['stage'], d['story']) for d in self.lines(holder)], [('plan', None)])

    def test_a_login_that_becomes_known_is_no_new_line(self):
        flow = self.switched('A', 'B')
        self.observe(flow, self.profile('B', uuid=accounts.UUID_B), 10)
        self.assertEqual(len(self.lines(flow)), 1)

    def test_the_line_of_a_move_names_both_sessions_and_the_point(self):
        for n, (fields, kind, at) in enumerate((
                ({'phase': 'implementing tasks', 'section': 'task iteration 3',
                  'tasks': {'current_task': 'Task 2: b'}}, 'run', 'Task 2: b'),
                ({'phase': 'code review', 'section': 'claude review 1',
                  'tasks': {'current_task': 'Task 2: b'}}, 'run', 'claude review 1'),
                ({'review_rounds': 2, 'section': 'x'}, 'plan', 'plan review round 2'),
                ({}, 'plan', 'plan'))):
            with self.subTest(at):
                name = f's{n}'
                flow = self.one('A', 'B', flow=f'flow-{n}', session=name, kind=kind)
                self.set_state(name, **fields)
                self.assertEqual(acctswitch.detect(flow)['point']['sessions'],
                                 [{'session': name, 'step': None, 'at': at}])
                self.poll(flow)
                line = self.lines(flow)[-1]
                self.assertEqual((line['session'], line['new_session'], line['at'],
                                  line['outcome']),
                                 (name, f'{name}-{len(self.resumes)}', at, 'moved'))

    def test_two_processes_log_one_line(self):
        flow = self.switched('A', 'B')
        real, calls = common.read_jsonl, []

        def other_process_first(path, *args):
            found = real(path, *args)
            calls.append(path)
            return found if len(calls) > 1 else []  # the check before the lock saw nothing
        with mock.patch.object(common, 'read_jsonl', other_process_first):
            chataccount.log_change(flow)
        self.assertEqual((len(calls), len(self.lines(flow))), (2, 1))


class Detect(SwitchCase):

    def test_a_stored_switch(self):
        flow = self.one('A', 'B', step='1')
        with flows.edit_flow(flow) as info:
            info.update(stage='steps', steps={'1': {'state': 'running'}})
        before = self.files()
        found = acctswitch.detect(flow)
        self.assertEqual(found['switch'], chataccount.load_holder(flow)['account_switch']['id'])
        self.assertEqual((found['old'], found['new']), ('A', 'B'))
        self.assertEqual((found['point']['stage'], found['point']['story']), ('steps', '1'))
        move, = found['moves']
        self.assertEqual((move['session'], move['step'], move['parts'], move['target']),
                         ('s1', '1', ['claude'], self.profile('B')))
        self.assertEqual(self.files(), before)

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

    def test_a_held_session_is_no_move(self):
        flow = self.one('A', 'B')
        self.errors['s1'] = flows.FlowError(LOST_WORK)
        self.poll(flow)
        self.assertEqual(self.outcomes(flow), {'s1': 'held'})
        self.assertEqual(acctswitch.detect(flow)['moves'], [])


class Refused(SwitchCase):
    """blocked, held, failed and ended."""

    def test_a_session_or_a_flow_that_ends_before_its_move_starts_is_left_alone(self):
        def stopping(flow):
            with flows.edit_flow(flow) as info:
                info['state'] = 'stopping'
        for case, change in (('stopping', stopping),
                             ('done', lambda flow: self.set_state('done', status='done'))):
            with self.subTest(case):
                flow, real = self.one('A', 'B', flow=f'flow-{case}', session=case), \
                    acctswitch.Pass.locked

                def locked(self_, name):
                    change(flow)  # after the scan
                    real(self_, name)
                with mock.patch.object(acctswitch.Pass, 'locked', locked):
                    self.poll(flow)
                self.assertEqual((self.stops, self.resumes, self.outcomes(flow)), ([], [], {}))

    def test_blocked_session_is_retried_on_every_poll(self):
        flow = self.one('A', 'B')
        with self.ticked() as look:
            for _ in range(3):
                self.poll(flow)
            self.assertEqual(look.call_count, 3)
        self.assertEqual((self.stops, self.resumes), ([], []))
        self.assertEqual(self.session_lines(flow), [('s1', 'blocked')])  # one report
        value = chataccount.load_holder(flow)['account_switch']['sessions']['s1']
        self.assertEqual((value['step'], self.lines(flow)[-1]['step']), (LOST_WORK, LOST_WORK))
        self.assertFalse(self.settled(flow))
        self.assertEqual(journal.open_ops(self.state / 'flows' / flow / 'ops'), [])
        self.poll(flow)  # the commit is there
        self.assertEqual((self.stops, self.outcomes(flow)), (['s1'], {'s1': 'moved'}))
        self.assertTrue(self.settled(flow))

    def test_the_files_of_a_blocked_session_change_with_no_new_line(self):
        flow = self.one('A', 'B')
        for n in range(3):
            with self.ticked(f'{LOST_WORK} {n}'):
                self.poll(flow)
        self.assertEqual(self.session_lines(flow), [('s1', 'blocked')])
        self.assertEqual(chataccount.load_holder(flow)['account_switch']['sessions']['s1']['step'],
                         f'{LOST_WORK} 2')

    def test_a_kill_before_the_stop_checks_the_work_again(self):
        flow = self.one('A', 'B')
        with mock.patch.object(common, 'crash_point', ManySwitches.kill_at('stop-s1.before')), \
                self.assertRaises(Kill):
            self.poll(flow)
        with self.ticked():
            self.poll(flow)
        self.assertEqual((self.stops, self.outcomes(flow)), ([], {'s1': 'blocked'}))
        self.assertEqual(journal.open_ops(self.state / 'flows' / flow / 'ops'), [])

    def test_a_blocked_session_that_ends_is_settled(self):
        flow = self.one('A', 'B')
        with self.ticked():
            self.poll(flow)
        self.set_state('s1', status='done')
        self.poll(flow)
        self.assertEqual((self.stops, self.outcomes(flow)), ([], {'s1': 'ended'}))
        self.assertTrue(self.settled(flow))

    def test_refused_after_stop_is_reported_once(self):
        flow = self.one('A', 'B')
        self.errors['s1'] = flows.FlowError(LOST_WORK)  # ticked between the check and the stop
        for _ in range(3):
            self.poll(flow)
        self.assertEqual((self.stops, self.resumes), (['s1'], ['s1']))
        self.assertEqual(self.session_lines(flow), [('s1', 'held')])
        self.assertEqual(self.lines(flow)[-1]['step'], LOST_WORK)
        self.assertFalse(self.settled(flow))
        self.assert_quiet(flow)
        # after the commit: AP resume takes the account of switch.json
        sdir = self.folder('s1')
        self.assertEqual(common.read_json(sdir / 'switch.json')['target'], self.profile('B'))
        self.assertEqual(chataccount.resume_account(sdir, self.meta_of('s1'),
                                                    chataccount.switch_data(sdir)),
                         self.profile('B'))
        self.manual_resume(flow)

    def test_a_manual_resume_turns_every_open_outcome_into_moved(self):
        for outcome, error in (('failed', flows.FlowError('no runner')), ('blocked', None)):
            with self.subTest(outcome):
                flow = self.one('A', 'B', flow=f'flow-{outcome}', session=outcome)
                if error:
                    self.errors[outcome] = error
                with self.ticked(None if error else LOST_WORK):
                    self.poll(flow)
                self.assertEqual(self.outcomes(flow), {outcome: outcome})
                self.manual_resume(flow, outcome)

    def test_a_manual_resume_that_is_not_finished_changes_nothing_yet(self):
        flow = self.one('A', 'B')
        self.errors['s1'] = flows.FlowError('no runner')
        self.poll(flow)
        self.errors.clear()
        self.fake_resume(self.folder('s1'), self.profile('B'))
        self.put(self.folder('s1') / 'ops' / 'resume.json', {})
        self.poll(flow)
        self.assertEqual(self.outcomes(flow), {'s1': 'failed'})
        (self.folder('s1') / 'ops' / 'resume.json').unlink()
        self.poll(flow)
        self.assertEqual(self.outcomes(flow), {'s1': 'moved'})

    def test_failed_resume_does_not_stop_other_moves(self):
        flow = self.make_flow()
        self.steps(**{str(n): {} for n in range(1, 5)})
        for n in range(1, 5):
            self.session(f's{n}', self.profile('A'), step=str(n))
        self.switched('A', 'B', holder=flow)
        self.errors.update(s1=OSError('no space left'), s2=flows.FlowError('not installed: ralphex'),
                           s3=journal.JournalError('resume.json cannot be read'))
        for _ in range(2):
            self.assertIn('resume.json', self.poll(flow)['busy'])
        self.assertEqual(self.stops, ['s1', 's2', 's3', 's4'])
        self.assertEqual([self.resumes.count(name) for name in ('s1', 's2', 's3', 's4')],
                         [1, 1, 2, 1])
        self.assertEqual(self.outcomes(flow), {'s1': 'failed', 's2': 'failed', 's4': 'moved'})
        texts = {d['session']: d['text'] for d in self.lines(flow) if d.get('session')}
        self.assertEqual((texts['s1'], texts['s2']), ('no space left', 'not installed: ralphex'))

    def test_a_new_switch_tries_a_failed_session_again(self):
        flow = self.one('A', 'B')
        self.errors['s1'] = flows.FlowError('no runner')
        self.poll(flow)
        self.errors.clear()
        self.observe(flow, self.profile('C'), 100)
        self.poll(flow)
        self.assertEqual((self.stops, self.resumes), (['s1'], ['s1', 's1']))
        self.assertEqual(self.outcomes(flow), {'s1': 'moved'})

    def test_a_supervisor_that_does_not_stop_is_failed(self):
        flow = self.one('A', 'B')
        with mock.patch.object(acctswitch, 'stop_supervisor',
                               side_effect=flows.FlowError('does not stop')) as stop:
            for _ in range(2):
                self.poll(flow)
        stop.assert_called_once()
        self.assertEqual((self.resumes, self.outcomes(flow)), ([], {'s1': 'failed'}))

    def test_a_source_that_ends_during_the_move_starts_nothing(self):
        for status in sessions.ENDED:  # also an AP stop of the user
            with self.subTest(status):
                flow = self.one('A', 'B', flow=f'flow-{status}', session=status)
                self.on_stop = lambda name: self.set_state(name, status=name)
                self.poll(flow)
                self.assertEqual((self.resumes, self.outcomes(flow)), ([], {status: 'ended'}))
                self.assertEqual(self.state_of(status)['status'], status)
                self.assertTrue(self.settled(flow))
                self.assert_quiet(flow)

    def stop_flow_now(self, flow):
        with flows.edit_flow(flow) as info:
            info['state'] = 'stopping'

    def test_a_flow_stop_during_the_move_starts_nothing(self):
        flow = self.one('A', 'B')
        self.on_stop = lambda name: self.stop_flow_now(flow)
        self.poll(flow)
        self.assertEqual((self.resumes, self.outcomes(flow)), ([], {'s1': 'ended'}))
        self.assertEqual(self.state_of('s1')['status'], 'stopped')  # no lost session is left
        self.assertEqual(journal.open_ops(self.state / 'flows' / flow / 'ops'), [])

    def test_a_flow_stop_after_the_resume_leaves_the_move_as_it_is(self):
        flow = self.one('A', 'B')
        with mock.patch.object(common, 'crash_point', ManySwitches.kill_at('resume-s1.done')), \
                self.assertRaises(Kill):
            self.poll(flow)
        self.stop_flow_now(flow)
        self.poll(flow)
        self.assertEqual((self.resumes, self.outcomes(flow)), (['s1'], {'s1': 'moved'}))
        self.assertEqual(journal.open_ops(self.state / 'flows' / flow / 'ops'), [])

    def test_a_flow_stop_during_the_resume_starts_nothing(self):
        flow = self.one('A', 'B')

        def refuse(sdir, target):
            self.stop_flow_now(flow)
            raise flows.FlowError('the flow is stopping')
        with mock.patch.object(acctswitch, 'resume', refuse):
            self.poll(flow)
        self.assertEqual(self.outcomes(flow), {'s1': 'ended'})
        self.assertEqual(self.state_of('s1')['status'], 'stopped')


class BusyLocks(SwitchCase):

    def test_a_busy_operation_lock_gives_busy(self):
        flow = self.one('A', 'B')
        with common.file_lock(journal.ops_dir(flow=flow) / 'account-switch.lock'):
            out = self.poll(flow)
        self.assertIn('account-switch.lock', out['busy'])
        self.assertEqual((self.stops, out['sessions']), ([], {}))
        self.assertIsNone(self.poll(flow)['busy'])
        self.assertEqual(self.stops, ['s1'])

    def test_a_stop_of_the_session_makes_the_move_wait(self):
        flow = self.make_flow()
        self.steps(**{'1': {}, '2': {}})
        self.session('s1', self.profile('A'), step='1')
        self.session('s2', self.profile('A'), step='2')
        self.switched('A', 'B', holder=flow)
        with common.file_lock(self.folder('s1') / chataccount.MOVE_LOCK):
            self.assertIn('move.lock', self.poll(flow)['busy'])
        self.assertEqual(self.stops, ['s2'])  # the other session moves
        self.assertFalse(self.settled(flow))
        self.set_state('s1', status='stopped')
        self.poll(flow)
        self.assertEqual(self.stops, ['s2'])
        self.assertTrue(self.settled(flow))

    def test_the_move_lock_is_held_until_the_end_of_the_resume(self):
        flow, held = self.one('A', 'B'), []

        def look(name):
            held.append((self.folder(name) / chataccount.MOVE_LOCK).exists())
        self.on_stop = self.on_resume = look
        self.poll(flow)
        self.assertEqual(held, [True, True])
        self.assertFalse((self.folder('s1') / chataccount.MOVE_LOCK).exists())

    def test_a_busy_lock_inside_the_resume_is_no_outcome(self):
        flow = self.one('A', 'B')
        self.errors['s1'] = common.LockTimeout('questions.lock is still locked')
        for _ in range(2):
            out = self.poll(flow)
            self.assertIn('questions.lock', out['busy'])
            self.assertEqual((out['sessions'], out['settled']), ({}, None))
        del self.errors['s1']
        self.poll(flow)
        self.assertEqual((self.stops, self.outcomes(flow)), (['s1'], {'s1': 'moved'}))

    def test_a_busy_flow_lock_at_the_outcome_keeps_the_move_open(self):
        flow = self.one('A', 'B')
        with mock.patch.object(acctswitch, 'edit_switch', side_effect=common.LockTimeout('busy')):
            self.assertEqual(self.poll(flow)['busy'], 'busy')
        self.poll(flow)
        self.assertEqual((self.stops, self.resumes), (['s1'], ['s1']))
        self.assertEqual((self.session_lines(flow), self.outcomes(flow)),
                         ([('s1', 'moved')], {'s1': 'moved'}))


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

    def test_the_supervisor_gets_one_message_and_stops(self):
        real = acctswitch.asked

        def then_gone(sdir):
            self.live.clear()
            return real(sdir)
        message = {'id': 'switch-1', 'parts': ['claude'], 'to': self.profile('B')}
        with mock.patch.object(acctswitch, 'asked', then_gone):
            self.assertEqual(self.stop(self.sdir, message), {'pid': self.pid})
        self.assertEqual(self.inbox(), [{'switch': message}])
        self.assertEqual((self.killed, self.released), ([], []))

    def test_a_supervisor_that_was_asked_gets_no_second_message(self):
        common.write_json(self.sdir / 'inbox' / '1.json', {'switch': {'id': 'switch-1'}})
        self.put(self.sdir / 'inbox' / '2.json', ['no', 'object'])
        with mock.patch.object(common, 'process_token', return_value=f'start of {self.pid}'):
            self.stop(self.sdir, {'id': 'switch-1'})
        self.assertEqual(len(self.inbox()), 2)
        # it read the message already: its event says so
        (self.sdir / 'inbox' / '1.json').unlink()
        self.set_state('s1', events=[{'kind': 'switch', 'switch': 'switch-1'}])
        self.assertTrue(acctswitch.asked(self.sdir))
        self.set_state('s1', events=[{'kind': 'started'}])
        self.assertFalse(acctswitch.asked(self.sdir))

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

    def test_a_session_that_ended_is_stopped_while_its_supervisor_lingers(self):
        self.assertIsNone(acctswitch.stopped(self.sdir))
        self.set_state('s1', status='done')
        self.assertEqual(self.stop(self.sdir, {}), {'pid': self.pid})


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

    def test_a_stop_waits_for_the_move_and_stops_the_new_session(self):
        flow, results = self.make_flow(), []
        self.switched('A', 'B', holder=flow)
        stop = threading.Thread(target=lambda: results.append(control.stop_session(self.sdir)))

        def moving(name):  # the stop comes while the runner of the old session stops
            stop.start()
            stop.join(timeout=0.3)
            self.assertTrue(stop.is_alive())
        self.on_stop = moving
        self.poll(flow)
        stop.join(timeout=20)
        self.assertEqual([r['session'] for r in results], ['s1-1'])
        self.assertEqual(self.state_of('s1-1')['status'], 'stopped')
        self.assert_quiet(flow)

    def test_a_stop_of_a_moved_session_stops_the_newest_one(self):
        flow = self.switched('A', 'B')
        self.poll(flow)
        self.observe(flow, self.profile('C'), 10)
        self.poll(flow)
        self.assertEqual(control.stop_session(self.sdir)['session'], 's1-1-2')
        self.assertEqual(self.state_of('s1-1-2')['status'], 'stopped')

    def test_a_queued_stop_goes_to_the_newest_session_too(self):
        flow = self.switched('A', 'B')
        self.poll(flow)
        out = control.stop_session(self.sdir, after_task=True)
        self.assertEqual((out['session'], out['status']), ('s1-1', 'stop queued'))
        message, = (self.folder('s1-1') / 'inbox').glob('*.json')
        self.assertTrue(common.read_json(message)['stop_after_task'])

    def test_a_stop_waits_until_the_new_supervisor_registers(self):
        self.switched('A', 'B')
        self.poll(self.FLOW)
        pid = self.state_of('s1-1')['pid']
        self.set_state('s1-1', status='starting', pid=None)
        timer = threading.Timer(0.3, lambda: self.set_state('s1-1', status='running', pid=pid))
        timer.start()
        self.assertEqual(control.stop_session(self.sdir)['status'], 'stopped')
        timer.join()
        self.assertEqual(self.state_of('s1-1')['status'], 'stopped')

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

    def test_a_move_that_does_not_end_is_an_error(self):
        with common.file_lock(self.sdir / chataccount.MOVE_LOCK), \
                mock.patch.object(common, 'LOCK_WAIT_S', 0.1), \
                self.assertRaisesRegex(flows.FlowError, 'another command moves session s1 now'):
            control.stop_session(self.sdir)

    def test_flow_stop_stops_a_session_that_moves(self):
        flow = self.switched('A', 'B')
        results = []
        with mock.patch.object(flowcmd, 'settle_stop', return_value={}), \
                mock.patch.object(flowcmd.questions, 'cancel', return_value=[]):
            stop = threading.Thread(target=lambda: results.append(flowcmd.stop_flow(flow)))

            def resumed(name):  # the flow stop still sees the old session as a live one
                self.set_state(name, status='running')
                self.live.add(self.state_of(name)['pid'])
                stop.start()
                stop.join(timeout=0.3)
                self.live.discard(self.state_of(name)['pid'])
                self.set_state(name, status='stopped')
            self.on_resume = resumed
            self.poll(flow)
            stop.join(timeout=20)
        self.assertEqual({s['session'] for s in results[0]['sessions']}, {'s1-1'})
        self.assertEqual(self.state_of('s1-1')['status'], 'stopped')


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

    def claims(self, **states):
        with flows.edit_flow(self.FLOW) as info:
            info['workers'] = {label.replace('_', '-'): {'state': state, 'claimed': self.clock}
                               for label, state in states.items()}


class FlowNext(WatchCase):
    """`flow next` observes the account, runs the switch and reports it."""

    def start(self, **fields):
        """A flow with a session on profile A, which the chat watches under profile A."""
        flow = self.one('A', **fields)
        self.use('A')
        self.assertIn('NO NEWS', self.flow_next(flow))
        return flow

    def test_a_host_with_no_chat_id_switches_a_flow_with_no_owner(self):
        flow = self.one('A')
        with flows.edit_flow(flow) as info:
            info['owner'] = None
        self.use('A', chat=None)
        self.assertIn('NO NEWS', self.flow_next(flow))
        self.use('B', chat=None)
        text = self.flow_next(flow)
        self.assertIn('ACCOUNT CHANGED', text)
        self.assertIn('session s1 continues as s1-1 on B', text)
        self.assertEqual(self.stops, ['s1'])

    def test_the_start_observes_the_account_and_the_first_check_reports_the_move(self):
        flow = self.start(step='1')
        self.steps(**{'1': {'title': 'Catalog'}})
        self.set_state('s1', phase='implementing tasks', tasks={'current_task': 'Task 2: b'})
        self.use('B', chat='chat-2')
        text = self.flow_next(flow)
        self.assertEqual((self.stops, self.resumes, self.account_of('s1-1')),
                         (['s1'], ['s1'], 'B'))
        self.assertEqual(self.block(text), [
            'ACCOUNT CHANGED: A → B · Story 1',
            '- MOVED (Story 1: Catalog · run, Task 2: b): session s1 continues as s1-1 on B',
            f'workers: run AP flow recover --flow {flow}'])
        self.assertNotIn('LOST', text)
        self.assertFalse(self.report['heartbeat'])
        switch, = self.report['switches']
        self.assertTrue(switch['first'])
        self.assertEqual(switch['sessions'][0]['new_session'], 's1-1')
        self.assertIn('NO NEWS', self.flow_next(flow))  # the cursor has it
        self.assertEqual(self.report['switches'], [])

    def test_a_switch_that_a_hook_records_during_the_wait_runs_at_the_next_poll(self):
        flow = self.start()
        self.polls = [lambda: None, lambda: self.observe(flow, self.profile('B'))]
        text = self.flow_next(flow, 60)
        self.assertEqual((self.stops, self.polls), (['s1'], []))
        self.assertIn('session s1 continues as s1-1 on B', text)

    def test_a_busy_operation_lock_does_not_end_the_wait(self):
        flow = self.start()
        self.live.add(os.getpid())
        with common.file_lock(journal.ops_dir(flow=flow) / 'account-switch.lock'):
            self.use('B')
            text = self.flow_next(flow)
        self.assertEqual(self.block(text), ['ACCOUNT CHANGED: A → B',
                                            f'workers: run AP flow recover --flow {flow}'])
        self.assertEqual(self.stops, [])
        self.assertIn('session s1 continues as s1-1', self.flow_next(flow))
        self.assertFalse(self.report['switches'][0]['first'])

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

    def test_a_later_outcome_is_reported_once_and_alone(self):
        flow = self.start()
        self.use('B')
        with self.ticked():
            self.assertIn('- BLOCKED (run): session s1', self.flow_next(flow))
            self.assertIn('NO NEWS', self.flow_next(flow, 5))
        self.assertEqual(self.block(self.flow_next(flow)), [
            'ACCOUNT CHANGED: A → B', '- MOVED (run): session s1 continues as s1-1 on B',
            f'workers: run AP flow recover --flow {flow}'])
        self.assertFalse(self.report['switches'][0]['first'])

    def test_only_the_newest_outcome_of_a_session_is_in_the_block(self):
        flow = self.start()
        self.observe(flow, self.profile('B'))
        with self.ticked():
            self.poll(flow)
        self.poll(flow)
        self.assertEqual(self.session_lines(flow), [('s1', 'blocked'), ('s1', 'moved')])
        text = self.flow_next(flow)
        self.assertNotIn('BLOCKED', text)
        self.assertIn('- MOVED', text)

    def test_two_switches_give_two_blocks(self):
        flow = self.start()
        self.observe(flow, self.profile('B'), 10)
        self.observe(flow, self.profile('C'), 10)
        self.use('C')
        self.assertEqual(self.block(self.flow_next(flow)), [
            'ACCOUNT CHANGED: A → B', 'ACCOUNT CHANGED: B → C',
            '- MOVED (run): session s1 continues as s1-1 on C',
            f'workers: run AP flow recover --flow {flow}'])

    def test_a_new_chat_hears_again_about_a_switch_that_is_not_settled(self):
        flow = self.start()
        self.errors['s1'] = flows.FlowError(LOST_WORK)
        self.use('B')
        self.flow_next(flow)
        self.use('B', chat='chat-2')
        self.assertIn('- HELD (run): session s1', self.flow_next(flow))
        self.assertIn('NO NEWS', self.flow_next(flow))
        self.manual_resume(flow)  # settled, with a new line
        self.assertIn('- MOVED (run): session s1', self.flow_next(flow))
        self.use('B', chat='chat-3')
        self.assertNotIn('ACCOUNT CHANGED', self.flow_next(flow))

    def test_a_session_whose_folder_is_gone_has_no_place(self):
        entry = switchreport.session_entry({'session': 'gone', 'outcome': 'ended', 'text': 'x'})
        self.assertEqual(switchreport.session_lines(entry), ['- ENDED: x'])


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

    def test_a_new_login_is_a_switch(self):
        self.polls = [lambda: None, self.login]
        text = self.flow_next(self.flow, 60)
        new = self.profile('A')
        self.assertNotEqual(new, self.old)
        self.assertEqual((self.stored(), self.meta_of('s1-1')['account']), (new, new))
        self.assertIn(f'ACCOUNT CHANGED: A (login {accounts.id_for(accounts.UUID_A)}) → '
                      f'A (login {accounts.id_for(accounts.UUID_B)})', text)
        self.assertEqual(self.stops, ['s1'])

    def test_the_file_is_read_again_only_when_its_time_changes(self):
        reads, real = [], account.account_id_of

        def count(folder):
            reads.append(self.clock)
            return real(folder)
        start = self.clock
        self.polls = [lambda: None, lambda: self.login(accounts.UUID_A), lambda: None]
        with mock.patch.object(account, 'account_id_of', count):
            self.assertIn('NO NEWS', self.flow_next(self.flow, 5))
        self.assertEqual([at - start for at in reads], [0, 2 * flowwatch.POLL_S])

    def test_a_file_that_goes_and_comes_back_is_no_switch(self):
        self.polls = [self.file.unlink, lambda: self.login(accounts.UUID_A)]
        self.assertIn('NO NEWS', self.flow_next(self.flow, 5))
        self.assertEqual(self.stored(), self.old)

    def test_a_login_in_a_folder_that_the_chat_left_changes_nothing(self):
        def left():
            self.observe(self.flow, self.profile('B'))  # a hook of the chat
            self.login()
        self.polls = [left]
        self.flow_next(self.flow, 60)
        self.assertEqual(self.chat_account(self.flow), 'B')
        self.assertEqual(self.account_of('s1-1'), 'B')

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

    def test_another_codex_home_is_another_folder(self):
        record = self.profile('A', uuid=accounts.UUID_B, codex='cx-b')
        self.assertFalse(chataccount.observe(self.flow, record, 'chat-1', login_only=True))
        self.assertEqual(self.stored(), self.old)

    def test_a_call_that_lost_the_watch_records_no_login(self):
        def newer():
            self.put(self.state / 'flows' / self.flow / 'watcher.json', {'pid': 1})
            self.login()
        self.polls = [newer]
        self.assertIsNone(self.flow_next(self.flow, 60))
        self.assertEqual((self.stored(), self.stops), (self.old, []))

    def test_the_login_is_recorded_under_the_watch_lock(self):
        held, real = [], chataccount.record_chat

        def record(flow, chat, login_only=False):
            held.append((login_only, (self.state / 'flows' / flow / 'watcher.lock').exists()))
            return real(flow, chat, login_only)
        self.polls = [self.login]
        with mock.patch.object(chataccount, 'record_chat', record):
            self.flow_next(self.flow, 60)
        self.assertEqual(held, [(False, True), (True, True)])


class OldProcesses(WatchCase):

    def test_old_processes_do_not_flip_back(self):
        flow = self.one('A')
        self.use('A')
        self.flow_next(flow)
        login = Path(self.profile_dir('A')) / '.claude.json'

        def switch():  # a new chat on profile B takes the flow over
            self.use('B', chat='chat-2')
            report, waiting = self.flow_next(flow), self.report
            self.assertIn('session s1 continues as s1-1 on B', report)
            self.assertEqual(waiting['lost'], [])
            self.use('A')  # the environment of the old process again
            accounts.write_login(login.parent, accounts.UUID_B)
        self.polls = [switch]
        self.assertIsNone(self.flow_next(flow, 60))  # the old flow next still waited
        self.assertEqual(self.polls, [])

        def unchanged():
            self.assertEqual((self.stops, self.resumes), (['s1'], ['s1']))
            self.assertEqual(self.chat_account(flow), 'B')
            self.assertEqual(flows.load_flow(flow)['owner'], 'chat-2')
            self.assertTrue(self.settled(flow))
        unchanged()
        self.claims(run_1='active')
        with flows.edit_flow(flow) as info:
            before = dict(info['account_switch'])
        for chat in ('chat-1', 'chat-2', None):  # an old worker of each chat
            self.use('A', chat)
            self.assertIn('NO NEWS', self.next('s1-1', '--worker', 'run-1', timeout=3))
            unchanged()
        self.use('A')
        self.assertIn('NO NEWS', self.next('s1-1', timeout=3))  # the old chat itself
        unchanged()
        self.assertEqual(chataccount.load_holder(flow)['account_switch'], before)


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

    def test_a_lost_session_of_another_account_is_reported(self):
        flow = self.make_flow()
        self.session('s1', self.profile('C'), lost=True)
        self.assertEqual(self.lost(self.switched('A', 'B', holder=flow)), ['s1'])

    def test_another_process_runs_the_pass(self):
        flow = self.pending()
        with common.file_lock(journal.ops_dir(flow=flow) / 'account-switch.lock'):
            self.assertEqual(self.lost(flow), [])
        self.live.discard(os.getpid())
        self.assertFalse(acctswitch.in_move(flow, 's1'))

    def test_another_process_holds_the_move_lock(self):
        flow = self.pending()
        with common.file_lock(self.folder('s1') / chataccount.MOVE_LOCK):
            self.assertEqual(self.lost(flow), [])
            self.live.discard(os.getpid())  # a kill left the lock
            self.assertFalse(acctswitch.lock_held(self.folder('s1') / chataccount.MOVE_LOCK))

    def test_an_open_move_waits_for_a_busy_lock(self):
        flow = self.pending()
        self.errors['s1'] = common.LockTimeout('busy')
        self.assertEqual(self.lost(flow), [])
        self.assertTrue(acctswitch.in_move(flow, 's1'))
        self.errors.clear()
        self.assertEqual(self.lost(flow), [])
        self.assertFalse(acctswitch.in_move(flow, 's1'))

    def test_a_move_that_ends_between_the_two_looks(self):
        flow = self.pending()
        self.assertFalse(acctswitch.explains_loss(flow, self.folder('s1')))
        self.poll(flow)
        self.assertTrue(acctswitch.explains_loss(flow, self.folder('s1')))

    def test_held_and_failed_sessions(self):
        for outcome, text in (('held', LOST_WORK), ('failed', 'no runner')):
            with self.subTest(outcome):
                flow = self.pending(flow=f'flow-{outcome}', session=outcome)
                self.errors[outcome] = flows.FlowError(text)
                self.assertEqual(self.lost(flow), [])
                self.assertEqual(self.outcomes(flow), {outcome: outcome})
                self.assertEqual(self.lost(flow), [])

    def test_a_damaged_journal_hides_nothing(self):
        flow = self.pending()
        for text in ('{', '[]', '{"data": null}'):
            (journal.ops_dir(flow=flow) / 'account-switch.json').write_text(text, encoding='utf-8')
            self.assertFalse(acctswitch.in_move(flow, 's1'))
        (journal.ops_dir(flow=flow) / 'account-switch.json').write_text('{', encoding='utf-8')
        self.assertEqual(self.lost(flow), ['s1'])


class Next(WatchCase):
    """`next` of a session of a flow: it observes nothing and runs the stored switch."""

    def open_move(self, flow):
        """The journal of another process that moves s1 now."""
        self.put(journal.ops_dir(flow=flow) / 'account-switch.json', {
            'kind': 'account-switch', 'key': None, 'steps': ['stop-s1', 'resume-s1'], 'done': {},
            'params': {'switch': chataccount.load_holder(flow)['account_switch']['id']},
            'data': {'moves': {'s1': {'parts': ['claude']}}}})

    def test_the_owner_chat_gets_the_command_of_the_new_session(self):
        self.one('A', 'B')
        self.use('A')
        text = self.next('s1')
        self.assertEqual(self.stops, ['s1'])
        self.assertIn('ACCOUNT CHANGED: session s1 continues as s1-1 on B\n'
                      'next: run AP next s1-1 --catch-up\n', text)
        self.assertNotIn('STOPPED', text)

    def test_a_worker_keeps_its_label_and_the_owner_of_the_session(self):
        flow = self.one('A', 'B')
        self.claims(run_1='active')
        self.use('A', chat='worker-chat')
        text = self.next('s1', '--worker', 'run-1')
        self.assertIn('next: run AP next s1-1 --worker run-1 --catch-up\n', text)
        for name in ('s1', 's1-1'):
            self.assertEqual(self.meta_of(name)['owner'], 'chat-1')
        self.assertEqual(self.chat_account(flow), 'B')
        self.assertEqual(flows.load_flow(flow)['owner'], 'chat-1')
        # the worker follows: the new session is live, and the old id names it again
        self.assertIn('NO NEWS · run AP next s1-1 --worker run-1 again',
                      self.next('s1-1', '--worker', 'run-1', '--catch-up'))
        self.assertIn('next: run AP next s1-1 --worker run-1', self.next('s1', '--worker', 'run-1'))

    def test_the_old_id_names_the_newest_session_after_two_switches(self):
        flow = self.one('A', 'B')
        self.poll(flow)
        self.observe(flow, self.profile('C'), 10)
        self.poll(flow)
        self.use('A')
        self.assertIn('session s1 continues as s1-1-2 on C', self.next('s1'))

    def test_the_json_report(self):
        self.one('A', 'B')
        self.use('A')
        out = json.loads(self.next('s1', '--json'))
        self.assertEqual((out['account_changed']['new_session'], out['account_changed']['next']),
                         ('s1-1', 'AP next s1-1 --catch-up'))
        self.assertFalse(out['heartbeat'])

    def test_a_call_that_may_not_run_the_switch_changes_nothing(self):
        self.one('A', 'B')
        self.claims(run_1='active', run_2='released', run_3='lost')
        for chat, *args in (('chat-9',), (None,), ('chat-9', '--worker', 'run-2'),
                            (None, '--worker', 'run-3'), ('chat-9', '--worker', 'run-4')):
            with self.subTest((chat, *args)):
                self.use('C', chat)
                self.assertIn('NO NEWS', self.next('s1', *args, timeout=2))
                self.assertEqual((self.stops, self.chat_account(self.FLOW)), ([], 'B'))
        self.use('C')
        os.environ['AUTOPILOT_SESSION'] = str(self.folder('s1'))  # a runner
        self.assertIn('NO NEWS', self.next('s1', '--worker', 'run-1'))
        self.assertEqual((self.stops, self.chat_account(self.FLOW)), ([], 'B'))
        self.assertEqual(flows.load_flow(self.FLOW)['owner'], 'chat-1')
        del os.environ['AUTOPILOT_SESSION']
        self.use('C', None)
        self.assertIn('continues as s1-1 on B', self.next('s1', '--worker', 'run-1'))

    def test_next_of_a_flow_session_observes_nothing(self):
        flow = self.one('A')
        self.claims(run_1='active')
        self.use('B')
        for args in ((), ('--worker', 'run-1')):
            self.assertIn('NO NEWS', self.next('s1', *args))
        self.assertEqual((self.chat_account(flow), self.stops), ('A', []))

    def test_a_switch_during_the_wait(self):
        flow = self.one('A')
        self.use('A')
        self.polls = [lambda: None, lambda: self.observe(flow, self.profile('B'))]
        self.assertIn('session s1 continues as s1-1 on B', self.next('s1', timeout=60))
        self.assertEqual(self.polls, [])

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

    def test_nothing_of_a_session_that_moves_is_news(self):
        flow = self.one('A', 'B')
        self.open_move(flow)
        self.set_state('s1', seq=1, events=[{'seq': 1, 'kind': 'switch', 'old': 'A', 'new': 'B'}])
        self.use('A', chat='chat-9')
        self.polls = [lambda: None, lambda: acctswitch.switch(flow)]
        text = self.next('s1', timeout=60)
        self.assertIn('↻ ACCOUNT CHANGED: A → B. This session stops', text)
        self.assertIn('session s1 continues as s1-1 on B', text)

    def test_a_lost_session_that_no_switch_concerns_is_lost(self):
        flow = self.make_flow()
        self.session('s1', self.profile('C'), lost=True)
        self.switched('A', 'B', holder=flow)
        self.use('A')
        text = self.next('s1')
        self.assertIn('LOST', text)
        self.assertNotIn('ACCOUNT CHANGED', text)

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

    def next_at_once(self, name):
        """The text of a `next` that can wait long and does not."""
        before = self.clock
        text = self.next(name, timeout=60)
        self.assertEqual(self.clock, before)
        return text

    def test_a_new_chat_on_a_new_account_is_a_switch(self):
        holder = self.start()
        self.use('B', chat='chat-2')
        text = self.next('s1')
        self.assertEqual((self.stops, self.account_of('s1-1')), (['s1'], 'B'))
        self.assertEqual(self.meta_of('s1')['owner'], 'chat-2')
        self.assertEqual(self.block(text), [
            'ACCOUNT CHANGED: A → B · stage run',
            '- MOVED (run): session s1 continues as s1-1 on B'])
        self.assertIn('next: run AP next s1-1 --catch-up\n', text)
        self.assertNotIn('flow recover', text)
        self.assertIn('NO NEWS', self.next('s1-1', '--catch-up'))
        self.assertTrue(self.settled(holder))

    def test_the_account_is_recorded_after_the_takeover_under_the_watch_lock(self):
        holder, seen = self.start(), []

        def record(found, chat):
            seen.append((found, chat, self.meta_of('s1')['owner'],
                         (self.folder('s1') / 'watcher.lock').exists()))
        self.use('B', chat='chat-2')
        with mock.patch.object(chataccount, 'record_chat', record):
            self.next('s1')
        self.assertEqual(seen, [(holder, 'chat-2', 'chat-2', True)])

    def test_a_call_with_no_chat_id_or_of_a_worker_changes_nothing(self):
        holder = self.start()
        for chat, *args in ((None,), (None, '--worker', 'run-1'), ('chat-2', '--worker', 'run-1'),
                            ('chat-1', '--worker', 'run-1')):
            with self.subTest((chat, *args)):
                self.use('B', chat)
                self.assertIn('NO NEWS', self.next('s1', *args))
                self.assertEqual((self.chat_account(holder), self.stops), ('A', []))
        self.observe(holder, self.profile('B'), 10)  # a hook: now there is a switch to run
        for chat, *args in ((None,), ('chat-2', '--worker', 'run-1')):
            self.use('B', chat)
            self.next('s1', *args)
        self.assertEqual(self.stops, [])

    def test_a_host_with_no_chat_id_switches_a_session_with_no_owner(self):
        holder = self.start(owner=None, chat=None)
        self.use('B', chat=None)
        self.assertIn('NO NEWS', self.next('s1', '--worker', 'run-1'))
        self.assertIn('- MOVED (run): session s1 continues as s1-1 on B', self.next('s1'))
        self.assertEqual((self.chat_account(holder), self.stops), ('B', ['s1']))

    def test_a_blocked_session_is_reported_once_and_moves_later(self):
        self.start()
        self.use('B')
        with self.ticked():
            self.assertIn('- BLOCKED (run): session s1 still runs', self.next_at_once('s1'))
            self.assertIn('NO NEWS', self.next('s1', timeout=3))
        self.assertIn('- MOVED (run): session s1 continues as s1-1 on B', self.next('s1'))

    def test_a_new_chat_hears_again_about_a_switch_that_is_not_settled(self):
        self.start()
        self.use('B')
        with self.ticked():
            self.next_at_once('s1')
            self.use('B', chat='chat-2')
            self.assertIn('- BLOCKED (run): session s1 still runs', self.next_at_once('s1'))
            self.assertIn('NO NEWS', self.next('s1', timeout=3))
        self.assertIn('- MOVED (run): session s1 continues as s1-1 on B', self.next('s1'))
        self.use('B', chat='chat-3')
        self.assertNotIn('ACCOUNT CHANGED', self.next('s1-1', '--catch-up'))

    def test_a_switch_that_moves_nothing_is_reported_once(self):
        self.session('s1', self.profile('C'), flow=CHAIN)
        self.use('A')
        self.next('s1')
        self.use('B')
        self.assertEqual(self.block(self.next_at_once('s1')),
                         ['ACCOUNT CHANGED: A → B · stage run'])
        self.assertIn('NO NEWS', self.next('s1'))
        self.assertEqual(self.stops, [])

    def test_a_long_limit_session_is_named(self):
        self.start()
        self.set_state('s1', status='failed', limit={'handled_by': 'agent'})
        self.use('B')
        text = self.next('s1')
        self.assertIn('- LONG-LIMIT (run): session s1 failed on a long limit', text)
        self.assertIn('run AP resume s1', text)
        self.assertIn('FAILED', text)

    def test_the_session_that_moved_is_followed_by_its_path_too(self):
        self.start()
        self.use('B')
        self.assertIn('AP next s1-1', self.next(str(self.folder('s1'))))


class RealResume(resumes.ResumeCase):
    """A switch with the real resume of a lost session; a job handle stands for the supervisor."""

    START = resumes.SwitchedAccount.START
    record = resumes.SwitchedAccount.record
    lost = resumes.SwitchedAccount.lost
    observed = resumes.SwitchedAccount.switch
    fake_job = resumes.SwitchedAccount.fake_job

    def switch_case(self):
        ctx = self.lost()
        self.observed(ctx, self.record('A'), self.record('B'))
        return ctx

    def poll(self, ctx):
        """One pass in this process, which prints nothing and keeps the folder."""
        out, here = io.StringIO(), os.getcwd()
        with self.in_case(ctx), self.fake_job() as env, contextlib.redirect_stdout(out), \
                mock.patch.object(common, 'LOCK_WAIT_S', 0.2):
            result = acctswitch.switch(ctx.flow)
            self.assertEqual(os.getcwd(), here)
        self.assertEqual(out.getvalue(), '')
        return result, env

    def assert_moved(self, ctx):
        result, _ = self.poll(ctx)
        self.assertIsNone(result['busy'])
        new, = self.new_sessions(ctx)
        value = result['sessions'][resumes.OLD]
        self.assertEqual((value['outcome'], value['new_session']), ('moved', new.name))
        meta = common.read_json(new / 'session.json')
        self.assertEqual((meta['account'], meta['argv']), (self.record('B'), ctx.argv))
        self.assertEqual(self.story(ctx)['session'], new.name)
        self.assertTrue(result['settled'])
        self.assertEqual(resumes.kill.left_journals(ctx.state), [])
        return meta

    def test_the_session_continues_on_the_new_account(self):
        meta = self.assert_moved(self.switch_case())
        self.assertEqual(meta['follows_chat'], ['claude', 'codex'])

    def test_a_busy_lock_is_no_failure_and_the_next_poll_completes_the_move(self):
        ctx = self.switch_case()
        flow = ctx.state / 'flows' / ctx.flow
        for lock in (ctx.old / 'ops' / 'resume.lock', flow / 'git.lock', flow / 'flow.lock',
                     flow / 'questions.lock'):  # flow.lock: inside the launch
            with self.subTest(lock.name):
                with common.file_lock(lock):
                    result, _ = self.poll(ctx)
                self.assertIn(lock.name, result['busy'])
                self.assertEqual((result['sessions'], result['settled']), ({}, None))
        self.assert_moved(ctx)

    def test_a_new_session_that_is_half_recorded_is_finished(self):
        ctx = self.switch_case()
        with mock.patch.object(control, 'record_step', side_effect=common.LockTimeout('busy')):
            result, _ = self.poll(ctx)
        self.assertIn('busy', result['busy'])
        self.assertEqual((result['sessions'], len(self.new_sessions(ctx))), ({}, 1))
        self.assert_moved(ctx)

    def test_a_refused_launch_gives_its_reason_and_the_user_resumes(self):
        ctx = self.switch_case()
        with mock.patch.object(sessions, 'require_tools',
                               side_effect=lambda *_: common.die('not installed: agrouter')):
            for _ in range(2):
                result, _ = self.poll(ctx)
        value = result['sessions'][resumes.OLD]
        self.assertEqual((value['outcome'], value['text']), ('failed', 'not installed: agrouter'))
        with self.fake_job():
            code, out = self.resume_here(ctx)
        self.assertEqual(code, 0, out)
        self.assert_moved(ctx)

    def test_a_launch_error_is_a_failure(self):
        ctx = self.switch_case()
        with mock.patch.object(sessions, 'start_job', side_effect=OSError('no more processes')):
            result, _ = self.poll(ctx)
        self.assertEqual(result['sessions'][resumes.OLD]['outcome'], 'failed')

    def test_a_damaged_resume_journal_is_a_failure_and_not_a_silent_wait(self):
        ctx = self.switch_case()
        path = journal.ops_dir(sdir=ctx.old) / 'resume.json'
        path.write_text('{', encoding='utf-8')
        result, _ = self.poll(ctx)
        value = result['sessions'][resumes.OLD]
        self.assertEqual((value['outcome'], result['busy']), ('failed', None))
        self.assertIn('cannot be read', value['text'])
        self.assertEqual(acctswitch.open_moves(ctx.flow), [])
        self.assertTrue(path.exists())

    def test_a_child_that_still_runs_is_no_failure(self):
        ctx = self.switch_case()
        with mock.patch.object(control, 'resume_session',
                               side_effect=journal.OrphanRunning('git still runs')):
            result, _ = self.poll(ctx)
        self.assertEqual((result['busy'], result['sessions']), ('git still runs', {}))
        self.assert_moved(ctx)

    def test_ticked_work_with_no_commit_is_held_until_the_commit(self):
        ctx = self.switch_case()
        (ctx.repo / self.plan).write_text('# Plan: Catalog\n\n### Task 1: a\n\n- [x] a\n',
                                          encoding='utf-8')
        result, _ = self.poll(ctx)
        value = result['sessions'][resumes.OLD]
        self.assertEqual(value['outcome'], 'held')
        self.assertIn('Commit the ticked work', value['step'])
        resumes.kill.git_out(ctx.repo, 'commit', '-qam', 'task 1')
        with self.fake_job():
            code, out = self.resume_here(ctx)
        self.assertEqual(code, 0, out)
        self.assert_moved(ctx)

    def test_the_folder_of_this_process_can_be_gone(self):
        ctx = self.switch_case()
        with mock.patch.object(control, 'resume_session', return_value={'session': 'x'}), \
                mock.patch.object(os, 'getcwd', side_effect=FileNotFoundError):
            self.assertEqual(acctswitch.resume(ctx.old, self.record('B')), {'session': 'x'})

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
