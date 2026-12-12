"""The state `done` of a flow: what sets it, what opens the flow again, and what stays quiet.

Each test has its own temporary state folder. No test starts a watchdog or a runner, types into a
terminal or sends a notification; `gh` is a fake script.
"""
import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
from autopilot_driver import (  # noqa: E402
    common, conductrec, flowdone, flows, flowtext, flowwatch, hooks, qnudge, questions, recover,
    sessions, steps, wake, wakecmd, wakeplan, watchdog)
from autopilot_driver.supervisor import attention  # noqa: E402
import test_autopilot_flowcmd as flowcmds  # noqa: E402  (module imports: no test runs twice)
import test_autopilot_guard as guards  # noqa: E402
import test_autopilot_wake as wakes  # noqa: E402
import test_autopilot_watchdog as watchdogs  # noqa: E402
from test_autopilot_flows import git  # noqa: E402
from test_autopilot_flowwatch import Clocked, dead_pid, FlowState  # noqa: E402
from test_autopilot_steps import EpicRepo  # noqa: E402

SID = '20261201-100000-run-aaaa'
PR = 'https://github.com/o/r/pull/7'


def finish(flow):
    with flows.edit_flow(flow) as info:
        info['state'] = flows.DONE


def notes(flow):
    return [d['text'] for d in common.read_jsonl(common.flow_dir(flow) / 'decisions.jsonl')
            if d.get('kind') == 'note']


class Finished(unittest.TestCase):
    """flow_finished: the test of the watchdog."""

    SIMPLE = {'kind': 'simple', 'state': 'active', 'publish': {'pr': PR}}
    COMPLEX = {'kind': 'complex', 'state': 'active', 'epic': {'pr': PR},
               'steps': {'1': {'state': 'done'}, '2': {'state': 'failed'}}}

    def test_the_watchdog_uses_it(self):
        self.assertIs(watchdog.flow_finished, flowdone.flow_finished)

    def test_a_done_flow_is_finished_also_with_an_old_reopen(self):
        for kind in ('simple', 'complex', None):
            info = {'kind': kind, 'state': 'done', 'steps': {'1': {'state': 'running'}}}
            self.assertTrue(flowdone.flow_finished(info))
            self.assertTrue(flowdone.flow_finished(dict(info, reopened=1.0)))

    def test_an_older_flow_with_its_publish_is_finished_until_a_run_opens_it(self):
        for info in (self.SIMPLE, self.COMPLEX):
            with self.subTest(info['kind']):
                self.assertTrue(flowdone.flow_finished(info))
                self.assertFalse(flowdone.flow_finished(dict(info, reopened=1.0)))

    def test_the_draft_of_a_failed_run_is_no_end_of_a_simple_flow(self):
        draft = dict(self.SIMPLE, publish={'pr': PR, 'done': False})
        self.assertFalse(flowdone.flow_finished(draft))
        self.assertTrue(flowdone.flow_finished(dict(self.SIMPLE, publish={'pr': PR, 'done': True})))

    def test_an_early_draft_before_the_last_merge_is_no_end(self):
        early = dict(self.COMPLEX, epic={'pr': PR, 'published_at': 10.0},
                     steps={'1': {'state': 'done', 'merged_at': 20.0}, '2': {'state': 'failed'}})
        self.assertFalse(flowdone.flow_finished(early))
        late = dict(early, epic={'pr': PR, 'published_at': 30.0})
        self.assertTrue(flowdone.flow_finished(late))

    def test_a_draft_that_waited_for_a_story_that_failed_is_the_end(self):
        """The record of the real publish: `published_all` is False, and the story never merges."""
        epic = {'pr': PR, 'published_at': 30.0, 'published_all': False, 'published_waiting': ['2']}
        steps = {'1': {'state': 'done', 'merged_at': 20.0}, '2': {'state': 'failed'}}
        self.assertTrue(flowdone.flow_finished(dict(self.COMPLEX, epic=epic, steps=steps)))
        merged = dict(steps, **{'2': {'state': 'done', 'merged_at': 25.0}})
        self.assertFalse(flowdone.flow_finished(dict(self.COMPLEX, epic=epic, steps=merged)))
        old = dict(epic, published_waiting=None)
        self.assertFalse(flowdone.flow_finished(dict(self.COMPLEX, epic=old, steps=steps)))

    def test_a_flow_with_work_left_is_not_finished(self):
        work = dict(self.COMPLEX, steps={'1': {'state': 'queued'}})
        for info in (work, dict(self.COMPLEX, epic={}), dict(self.SIMPLE, publish=None), {}):
            self.assertFalse(flowdone.flow_finished(info), info)


class OpenConflict(FlowState):
    """A merge conflict is work left while the flow has a conductor that did not end."""

    def test_only_a_conductor_that_did_not_end_keeps_the_flow_open(self):
        info = dict(Finished.COMPLEX, flow='f1', steps={
            '1': {'state': 'done'}, '2': {'state': 'blocked', 'conflicts': ['a.py']}})
        common.write_json(flows.flow_file('f1'), info)
        self.assertTrue(flowdone.flow_finished(info))  # a chat flow: the old rule
        for state, finished in (('running', False), ('waiting', False), ('done', True),
                                ('stopped', True)):
            with self.subTest(state=state):
                conductrec.update('f1', state=state)
                self.assertIs(flowdone.flow_finished(info), finished)
        conductrec.update('f1', state='running')
        by_hand = dict(info, steps={'1': {'state': 'blocked'}})
        self.assertTrue(flowdone.flow_finished(by_hand))


class EpicPublished(unittest.TestCase):
    """epic_published: the pull request of the epic has the last merge."""

    def test_only_a_publish_after_the_last_merge_counts(self):
        steps_at = {'1': {'merged_at': 10.0}, '2': {'merged_at': 20.0}}
        for epic, found, result in (
                ({'pr': PR, 'published_at': 20.0}, steps_at, True),
                ({'pr': PR, 'published_at': 15.0}, steps_at, False),  # a draft before story 2
                ({'pr': PR}, steps_at, False), ({'published_at': 30.0}, steps_at, False),
                ({'pr': PR}, {'1': {}}, True),  # an older flow with no time of a merge
                ({'pr': PR}, None, True), (None, steps_at, False)):
            with self.subTest(epic=epic, steps=found):
                self.assertIs(flowdone.epic_published({'epic': epic, 'steps': found}), result)


class DesignPublish(EpicRepo):

    def test_it_sets_done_only_with_every_story_done_and_the_pull_request(self):
        flow, _ = self.start()
        self.set_done(flow, '1', '2')
        out = steps.publish_epic(flow)  # a draft
        self.assertEqual((out['flow_done'], out['not_done']), (False, ['3']))
        self.set_done(flow, '3')
        with mock.patch.dict(os.environ, {'FAKE_GH_CREATE_FAILS': '1'}):
            out = steps.publish_epic(flow)
        self.assertEqual((out['flow_done'], out['pr']), (False, None))
        self.assertEqual(self.flow_json(flow)['state'], 'active')
        out = steps.publish_epic(flow)
        self.assertEqual((out['flow_done'], out['draft']), (True, False))
        self.assertEqual(self.flow_json(flow)['state'], 'done')
        self.assertTrue(steps.publish_epic(flow)['flow_done'])  # a repeat
        self.assertEqual(notes(flow), ['the flow is done'])

    def test_a_live_session_or_a_stop_keeps_the_state(self):
        flow, _ = self.start()
        self.set_done(flow, '1', '2', '3')
        name = self.session(flow, '3', self.epic_wt(flow))
        path = self.state / 'sessions' / name / 'state.json'
        common.write_json(path, {'status': 'running', 'pid': os.getpid()})
        self.assertFalse(steps.publish_epic(flow)['flow_done'])
        self.assertEqual(self.flow_json(flow)['state'], 'active')
        common.write_json(path, {'status': 'done', 'pid': os.getpid()})  # it only lingers
        self.edit_flow_json(flow, state='stopping')
        self.assertFalse(steps.publish_epic(flow)['flow_done'])
        self.assertEqual(self.flow_json(flow)['state'], 'stopping')

    def test_a_watcher_that_waits_ends_when_the_last_story_publishes(self):
        flow, _ = self.start()
        self.set_done(flow, '1', '2', '3')
        flowwatch.flow_next(flow, 0)  # the news of the start
        polls = []

        def sleep(seconds):
            polls.append(seconds)
            self.assertEqual(len(polls), 1, 'the watcher waits on')
            steps.publish_epic(flow)
        shown = []
        with mock.patch.object(flowwatch, 'time', types.SimpleNamespace(sleep=sleep)):
            out = flowwatch.flow_next(flow, 6900, lambda report: shown.append(
                flowtext.flow_text(report)))
        self.assertEqual((len(polls), out['state'], out['heartbeat']), (1, 'done', False))
        lines = shown[0].splitlines()
        self.assertEqual([x for x in lines if 'FLOW' in x], [flowtext.FLOW_DONE])
        self.assertEqual(lines[-1], flowtext.FLOW_DONE)
        self.assertNotIn('again', shown[0])


class SimplePublish(EpicRepo):
    """The publish of the run of a simple flow."""

    BRANCH = 'feature/cache'

    def run_of(self, status='done', kind='simple', commit=True):
        """(flow, worktree, session) of a run that ended with the status."""
        flow = flows.start_flow(kind, 'add the cache', str(self.repo))['flow']
        wt = Path(self.tmp.name).resolve() / f'wt-{flow}'
        branch = f'{self.BRANCH}-{flow[-4:]}'
        git(self.repo, 'worktree', 'add', '-q', '-b', branch, str(wt), self.branch)
        if commit:
            self.work(wt, {'cache.txt': 'c\n'}, 'the cache')
        name = self.session(flow, None, wt, status)
        path = self.state / 'sessions' / name / 'session.json'
        common.write_json(path, dict(
            common.read_json(path), step=None, design=None, source_repo=str(self.repo),
            worktree={'path': str(wt), 'branch': branch, 'base': self.branch}))
        return flow, wt, name

    def assert_done(self, flow, out):
        self.assertIs(out['flow_done'], True, out)
        self.assertEqual(self.flow_json(flow)['state'], 'done')

    def assert_open(self, flow, out):
        self.assertNotEqual(out.get('flow_done'), True, out)
        self.assertEqual(self.flow_json(flow)['state'], 'active')

    def test_each_way_to_publish_a_done_run_ends_the_flow(self):
        for mode, pushed in (('pr', True), ('push', True), ('off', False)):
            with self.subTest(mode):
                flow, wt, name = self.run_of()
                out = self.publish(name, wt, '--mode', mode)
                self.assertEqual((out['pushed'], bool(out['pr'])), (pushed, mode == 'pr'))
                self.assert_done(flow, out)
        self.assert_done(flow, self.publish(name, wt, '--mode', 'off'))  # a repeat
        self.assertEqual(notes(flow), ['the flow is done'])

    def test_no_new_commit_or_no_remote_ends_the_flow(self):
        flow, wt, name = self.run_of(commit=False)
        out = self.publish(name, wt)
        self.assertIn('has no commits ahead', out['skipped'])
        self.assert_done(flow, out)
        git(self.repo, 'remote', 'remove', 'origin')
        flow, wt, name = self.run_of()
        out = self.publish(name, wt)
        self.assertIn('no git remote', out['skipped'])
        self.assert_done(flow, out)

    def test_a_run_that_is_not_done_does_not(self):
        for status in ('failed', 'stopped'):
            with self.subTest(status):
                flow, wt, name = self.run_of(status)
                out = self.publish(name, wt)
                self.assertTrue(out['pr']['draft'])
                self.assert_open(flow, out)

    def test_a_failed_push_or_pull_request_does_not(self):
        flow, wt, name = self.run_of()
        hook = self.remote / 'hooks' / 'pre-receive'
        hook.parent.mkdir(exist_ok=True)
        hook.write_bytes(b'#!/bin/sh\nexit 1\n')
        hook.chmod(0o755)
        out = self.publish(name, wt)
        self.assertTrue(out['skipped'].startswith('git push failed'), out)
        self.assert_open(flow, out)
        hook.unlink()
        code, out = self.publish(name, wt, ok=False, env=dict(self.env, FAKE_GH_LOOKUP_FAILS='1'))
        self.assertEqual(code, 1)  # it stops with an error
        self.assert_open(flow, out)
        out = self.publish(name, wt, env=dict(self.env, FAKE_GH_CREATE_FAILS='1'))
        self.assertEqual((out['pushed'], out['pr']), (True, None))
        self.assert_open(flow, out)
        self.assert_done(flow, self.publish(name, wt))

    def test_a_publish_that_cannot_record_the_end_does_it_at_the_repeat(self):
        flow, wt, name = self.run_of()
        lock = common.flow_dir(flow) / 'flow.lock'
        with common.file_lock(lock):  # the end of the flow needs this lock
            code, out = self.publish(name, wt, '--mode', 'off', ok=False,
                                     env=dict(self.env, AUTOPILOT_LOCK_WAIT_S='1'))
        self.assertEqual(code, 1)
        self.assertIn('could not record it in flow.json', out['error'])
        self.assertEqual(self.flow_json(flow)['state'], 'active')
        self.assert_done(flow, self.publish(name, wt, '--mode', 'off'))

    def test_a_newer_run_that_appears_inside_the_lock_keeps_the_flow_open(self):
        flow, wt, name = self.run_of()
        self.assertFalse(flowdone.close_run(flow, unless=lambda: True))  # looked inside the lock
        self.assertEqual(self.flow_json(flow)['state'], 'active')
        self.assertTrue(flowdone.close_run(flow, unless=lambda: False))
        self.assertEqual(self.flow_json(flow)['state'], 'done')

    def test_only_a_simple_flow_ends(self):
        flow, wt, name = self.run_of(kind='complex')
        self.assert_open(flow, self.publish(name, wt, '--mode', 'off'))
        self.assertFalse(flowdone.close_run('flow-none'))  # a run with no flow.json
        self.assertFalse(flowdone.close_run(None))


class FlowNext(Clocked):

    def text(self, timeout=6900):
        return flowtext.flow_text(self.next(timeout))

    def test_a_done_flow_ends_each_call_at_once(self):
        self.next()
        finish(self.flow)
        at = self.clock
        for _ in range(2):
            lines = self.text().splitlines()
            self.assertEqual(lines, [f'flow {self.flow} · simple · stage plan · done',
                                     flowtext.FLOW_DONE])
        self.assertEqual(self.clock, at)

    def test_it_reports_the_last_news_and_no_problem(self):
        self.next()
        self.add()
        flows.claim(self.flow, 'plan-1', 'plan')
        self.make_session(self.flow, SID, status='done', pid=dead_pid(), events=[
            {'seq': 1, 'kind': 'commit', 'commit': 'abc123', 'subject': 'add the cache'}])
        self.make_session(self.flow, '20261201-100001-run-bbbb', pid=dead_pid())  # lost
        self.clock += 3600  # the worker is quiet
        finish(self.flow)
        text = self.text()
        self.assertIn('add the cache', text)
        for mark in ('LOST', 'QUIET WORKER', 'NO WORKER', 'QUESTION', 'reply:', 'again'):
            self.assertNotIn(mark, text)
        self.assertEqual(text.count('FLOW'), 1)

    def test_an_open_question_wakes_no_chat(self):
        with mock.patch.object(qnudge, 'wake_mode', lambda: 'type'), \
                mock.patch.object(qnudge, 'deliver', return_value=(wake.NOTIFIED, None)) as send:
            self.assertEqual(qnudge.wake_chat(self.flow, 'q1'), wake.NOTIFIED)
            finish(self.flow)
            self.assertEqual(qnudge.wake_chat(self.flow, 'q1'), 'off')
        send.assert_called_once()

    def test_a_wait_for_a_wake_up_has_no_line(self):
        self.next()
        with mock.patch.object(wakeplan.watchdogjob, 'session_start'):
            wakeplan.arm(self.flow, self.clock - 60, 'usage limit')
        finish(self.flow)
        self.assertNotIn('WAKE', self.text())
        self.assertIsNone(wakeplan.read(self.flow)['taken'])

    def test_a_flow_that_a_run_opened_says_so_once(self):
        finish(self.flow)
        self.text()
        flowdone.reopen(self.flow)
        opened = 'FLOW opened again: a new runner started in it'
        self.assertIn(opened, self.text(3))
        text = self.text(3)
        self.assertNotIn(opened, text)
        self.assertIn('NO NEWS', text)


class Hooks(FlowState):
    """The hooks and the flow list, in this process."""

    def setUp(self):
        super().setUp()
        self.addCleanup(os.chdir, os.getcwd())  # a hook changes the folder
        with mock.patch.dict(os.environ, {'CLAUDE_CODE_SESSION_ID': 'chat-1'}):
            self.flow = flows.start_flow('simple', 'add caching', str(self.repo))['flow']
        flows.claim(self.flow, 'run-1', 'run')
        self.make_session(self.flow, SID, owner='chat-1', status='done', pid=dead_pid(), events=[
            {'seq': 1, 'kind': 'commit', 'commit': 'abc', 'subject': 'add x'}])
        self.make_session(self.flow, '20261201-100001-run-bbbb', owner='chat-1', pid=dead_pid())

    def hook(self, event):
        data = io.StringIO(json.dumps({'session_id': 'chat-1', 'cwd': str(self.repo)}))
        out = io.StringIO()
        with mock.patch.object(sys, 'stdin', data), contextlib.redirect_stdout(out):
            hooks.cmd_hook(argparse.Namespace(event=event))
        return out.getvalue().strip()

    def test_they_ask_for_no_watcher_of_a_done_flow(self):
        for event in ('stop', 'prompt', 'session-start'):
            self.assertIn(self.flow, self.hook(event), event)
        finish(self.flow)
        for event in ('stop', 'prompt', 'session-start'):
            self.assertEqual(self.hook(event), '', event)

    def test_the_active_list_has_no_done_flow(self):
        [found] = flowwatch.flow_list(str(self.repo), active_only=True)
        self.assertEqual((found['flow'], found['state']), (self.flow, 'active'))
        finish(self.flow)
        self.assertEqual(flowwatch.flow_list(str(self.repo), active_only=True), [])
        [found] = flowwatch.flow_list(str(self.repo))
        self.assertEqual((found['state'], found['why_active']), ('done', []))


class FlowDone(FlowState):
    """`flow done` and `mark-reported --flow`."""

    def setUp(self):
        super().setUp()
        self.flow = flows.start_flow('simple', 'add caching', str(self.repo))['flow']

    def refused(self, reason):
        with self.assertRaisesRegex(flows.FlowError, reason):
            flowdone.done_by_hand(self.flow)
        self.assertNotEqual(self.flow_json(self.flow)['state'], 'done')

    def reported(self):
        return sorted(p.parent.name for p in self.state.glob('sessions/*/reported.json'))

    def test_the_command(self):
        out = self.ap('flow', 'done', '--flow', self.flow)
        self.assertEqual((out['flow'], out['state']), (self.flow, 'done'))
        self.assertEqual(self.flow_json(self.flow)['state'], 'done')
        flowdone.done_by_hand(self.flow)  # a repeat changes nothing
        self.assertEqual(notes(self.flow), ['the flow is done'])
        code, err = self.ap('flow', 'done', '--flow', 'flow-none', ok=False)
        self.assertEqual(code, 1)
        self.assertIn('unknown flow', err['error'])

    def test_a_live_session_is_a_reason_to_refuse(self):
        sdir = self.make_session(self.flow, SID)
        self.refused(f'has a live session .{SID}')
        common.write_json(sdir / 'state.json', {'status': 'done', 'pid': os.getpid()})
        self.assertEqual(flowdone.done_by_hand(self.flow)['state'], 'done')

    def ask(self):
        return questions.add(self.flow, 'plan', 'Which store?', 'the plan needs it', 'design',
                             options=['a', 'b'], recommend=1)

    def test_an_unanswered_question_is_a_reason_to_refuse(self):
        self.ask()
        self.refused('a question waits for the user')

    def test_a_new_question_opens_a_done_flow(self):
        flowdone.done_by_hand(self.flow)
        self.ask()
        self.assertEqual(self.flow_json(self.flow)['state'], 'active')
        self.assertEqual(notes(self.flow), ['the flow is done', 'the flow is open again'])

    def test_a_stop_is_a_reason_to_refuse(self):
        for state in flows.STOP_STATES:
            self.edit_flow_json(self.flow, state=state)
            self.refused(f'it is {state}')

    def test_mark_reported_marks_each_session_of_the_flow(self):
        other = flows.start_flow('simple', 'other', str(self.repo))['flow']
        self.make_session(other, '20261201-100009-run-cccc')
        names = [SID, '20261201-100001-run-bbbb']
        for name in names:
            self.make_session(self.flow, name, status='done')
        out = self.ap('mark-reported', '--flow', self.flow)
        self.assertEqual((out['ok'], out['sessions']), (True, names))
        self.assertEqual(self.reported(), names)
        self.assertTrue(self.flow_json(self.flow)['reported'])

    def test_mark_reported_works_with_no_session_and_with_no_flow_file(self):
        self.assertEqual(flowdone.mark_flow(self.flow)['sessions'], [])
        self.assertTrue(self.flow_json(self.flow)['reported'])
        self.make_session('flow-run-only', SID, status='done')
        self.assertEqual(flowdone.mark_flow('flow-run-only')['sessions'], [SID])
        self.assertEqual(self.reported(), [SID])
        self.assertFalse((self.state / 'flows' / 'flow-run-only').exists())
        with self.assertRaisesRegex(flows.FlowError, 'unknown flow'):
            flowdone.mark_flow('flow-none')

    def test_mark_reported_of_one_session(self):
        self.make_session(self.flow, SID, status='done')
        self.make_session(self.flow, '20261201-100001-run-bbbb', status='done')
        self.assertEqual(self.ap('mark-reported', SID), {'ok': True})
        self.assertEqual(self.reported(), [SID])
        self.assertNotIn('reported', self.flow_json(self.flow))
        for argv in ((), (SID, '--flow', self.flow)):
            code, err = self.ap('mark-reported', *argv, ok=False)
            self.assertEqual((code, err['error']), (1, 'give a session or --flow ID'))


class OpenAgain(flowcmds.LaunchCase):
    """A runner launch in a flow that ended."""

    def launch(self, flow):
        """The flow.json at the start of the supervisor process."""
        seen = []

        def popen(argv, **kwargs):
            seen.append(self.flow_json(flow))
            common.write_json(flowcmds.session_dir_of(argv) / 'state.json',
                              {'status': 'running', 'pid': os.getpid()})
            return types.SimpleNamespace(pid=os.getpid(), poll=lambda: None)
        with self.fake_processes(popen):
            sessions.start_session('plan', f'task of {flow}', [], 1, flow, report=False)
        self.assertEqual(self.flow_json(flow)['state'], 'active')
        return seen[0]

    def test_a_run_opens_a_done_flow_before_its_runner_starts(self):
        finish(self.flow)
        info = self.launch(self.flow)
        self.assertEqual(info['state'], 'active')
        self.assertTrue(info['reopened'])
        self.assertFalse(flowdone.flow_finished(info))
        self.assertEqual(notes(self.flow), ['the flow is open again'])
        with self.assertRaisesRegex(flows.FlowError, 'live session'):
            flowdone.done_by_hand(self.flow)

    def test_a_run_opens_an_older_flow_that_has_its_publish(self):
        for kind, record in (('simple', {'publish': {'pr': PR}}),
                             ('complex', {'epic': {'pr': PR}, 'steps': {'1': {'state': 'done'}}})):
            with self.subTest(kind):
                flow = flows.start_flow(kind, f'a {kind} task', str(self.repo))['flow']
                self.edit_flow_json(flow, **record)
                self.assertTrue(flowdone.flow_finished(self.flow_json(flow)))
                info = self.launch(flow)
                self.assertTrue(info['reopened'])
                self.assertFalse(flowdone.flow_finished(info))

    def test_a_run_in_a_flow_with_work_left_changes_nothing(self):
        self.assertNotIn('reopened', self.launch(self.flow))
        self.assertEqual(notes(self.flow), [])

    def test_a_launch_that_a_stop_refuses_opens_nothing(self):
        self.edit_flow_json(self.flow, state='stopped', publish={'pr': PR})
        popen = mock.Mock()
        with self.fake_processes(popen), contextlib.redirect_stdout(io.StringIO()), \
                self.assertRaises(SystemExit):
            sessions.start_session('plan', 'x', [], 1, self.flow, report=False)
        popen.assert_not_called()
        info = self.flow_json(self.flow)
        self.assertEqual((info['state'], info.get('reopened')), ('stopped', None))


class Supervisor(FlowState):
    """The line that a supervisor sends to the chat while no chat watches the flow."""

    def setUp(self):
        super().setUp()
        self.flow = flows.start_flow('complex', 'build it', str(self.repo))['flow']
        self.lines = []

        def deliver(record, text, notice):
            self.lines.append(text)
            return wake.NOTIFIED, None
        for name, new in (('wake_mode', lambda: 'type'), ('deliver', deliver)):
            patcher = mock.patch.object(attention, name, new)
            patcher.start()
            self.addCleanup(patcher.stop)

    def supervisor(self, status='done', **state):
        """The supervisor of a session that waits long enough for its line."""
        sup = attention.AttentionMixin()
        sup.sdir = self.make_session(self.flow, SID, step='1', owner='chat-1', status=status)
        sup.meta = common.read_json(sup.sdir / 'session.json')
        sup.state = dict(common.read_json(sup.sdir / 'state.json'), **state)
        sup.unwritable, sup.save, sup.event = False, lambda: None, lambda kind, **kw: None
        sup.unwatched_since = common.now() - 3600
        return sup

    def test_a_done_flow_gets_no_line(self):
        sup = self.supervisor('waiting', waiting={'id': 1, 'kind': 'choice'})
        self.assertEqual(sup.needs_chat(), 'a question is waiting')
        finish(self.flow)
        self.assertIsNone(sup.needs_chat())
        sup.check_wake()
        self.assertEqual(self.lines, [])

    def test_a_lingering_supervisor_ends_when_the_flow_is_done(self):
        sup, sleeps = self.supervisor(), []

        def sleep(seconds):
            sleeps.append(seconds)
            finish(self.flow)
        with mock.patch.object(attention, 'time', types.SimpleNamespace(sleep=sleep)):
            sup.linger()
            self.assertEqual((len(self.lines), len(sleeps)), (1, 1))  # the line of an active flow
            sup.wake_checked = sup.woke_at = 0
            sup.linger()
        self.assertEqual((len(self.lines), len(sleeps)), (1, 1))


class Watchdog(watchdogs.CheckCase):
    """The restart of a lost session."""

    FLOWS = (('simple', {'publish': {'pr': PR}}),
             ('complex', {'epic': {'pr': PR}, 'steps': {'1': {'state': 'done'}}}))

    def test_a_lost_session_of_a_done_flow_gets_none(self):
        for kind, _ in self.FLOWS:
            with self.subTest(kind):
                self.flow(kind, state='done')
                self.session()
                self.assert_check(watchdog.SKIP, 'its flow is finished', work=False)
        self.child.assert_not_called()

    def test_a_lost_session_of_a_reopened_flow_gets_one(self):
        for n, (kind, record) in enumerate(self.FLOWS):
            with self.subTest(kind):
                self.flow(kind, **record)
                sid = f'20270115-0{n}-run-{kind}'
                self.session(sid, target=f'docs/plans/{kind}.md')
                self.assert_check(watchdog.SKIP, 'its flow is finished', sid=sid, work=False)
                flowdone.reopen(guards.FLOW)
                self.assert_check(watchdog.RESTARTED, sid=sid)


class WakeUp(wakes.PassCase):
    """The wake-up at a limit reset."""

    def test_a_done_flow_cancels_it_and_arms_none(self):
        self.handed_over()
        wakeplan.arm(self.flow, self.at, 'usage limit')
        finish(self.flow)
        self.assertFalse(self.work(self.at))
        self.assertEqual(self.tick(self.at)[0], wakeplan.CANCELLED)
        self.assertEqual((self.sent, self.record()['at']), ([], None))
        with self.assertRaisesRegex(flows.FlowError, 'done'):
            wakeplan.arm(self.flow, self.at, 'usage limit')
        out = wakecmd.fire(self.flow)
        self.assertFalse(out['fired'])

    def test_the_limit_of_a_new_run_sends_the_line(self):
        for kind, record in Watchdog.FLOWS:
            for state in ('active', 'done'):
                with self.subTest(kind=kind, state=state):
                    self.sent.clear()
                    self.flow = flows.start_flow(kind, f'{kind} {state}', str(self.repo))['flow']
                    self.edit_flow_json(self.flow, state=state, **record)
                    self.limited(f's-{kind}-{state}', self.reset)
                    self.assertIsNone(self.tick(self.at))  # it is finished
                    flowdone.reopen(self.flow)
                    self.assertTrue(self.work(self.at))
                    self.assertEqual(self.tick(self.reset)[0], wakeplan.WAIT)
                    self.assertEqual(self.tick(self.at)[0], wakeplan.SENT)
                    [(line, _)] = self.sent
                    self.assertIn(f'wake flow {self.flow}', line)


class Recover(FlowState):

    def test_a_done_flow_has_nothing_to_recover(self):
        flow = flows.start_flow('simple', 'add caching', str(self.repo))['flow']
        flows.claim(flow, 'run-1', 'run')
        self.make_session(flow, SID, pid=dead_pid())
        self.assertTrue(recover.plan(flow)['items'])
        finish(flow)
        out = recover.plan(flow)
        self.assertEqual((out['items'], out['why']), ([], 'it is done'))


if __name__ == '__main__':
    unittest.main()
