"""Story 9 end to end.

A story that meets a supervisor kill, a watchdog kill, a usage limit, the end of its chat and an
account switch ends as a story that meets none of them. These tests use real processes: the driver
commands in the order of the orchestrator and its workers, the fake runner of test_autopilot
(FAKE_MODE=gates), the bare remote and the fake gh of test_autopilot_e2e, a fake `orca` as the
wake target of each chat and two fake Claude accounts.

A quiet run of many hours gives the chat only a few returns. That test runs `flow next`, the
watchdog and the wake line of the supervisor in this process, on a clock that it moves.

No test types into a terminal, sends a notification, calls a model or starts a user job.
"""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)

from test_autopilot import python_tool  # noqa: E402  (also the temporary home of the tests)
from test_autopilot_e2e import WorkerFlow  # noqa: E402
from test_autopilot_flows import DESIGN, DRIVER, git  # noqa: E402
from test_autopilot_flowwatch import Clocked  # noqa: E402
from test_autopilot_steps import EPIC, SMALL  # noqa: E402
from test_autopilot_wake_targets import FakeOrca  # noqa: E402
import test_autopilot_account as accounts  # noqa: E402  (modules: their tests do not run twice)
import test_autopilot_kill as kill  # noqa: E402
from autopilot_driver import (  # noqa: E402
    account, common, flows, flowwatch, handoff, hostenv, quota, sessions, wake, wakecmd, wakeplan,
    watchdog)
from autopilot_driver.supervisor import attention  # noqa: E402

PLAN = 'docs/plans/20261201-story-1.md'
# each box is the gate of its task (FAKE_MODE=gates)
PLAN_TEXT = '# Plan: Crawler catalog\n\n### Task 1: one\n\n- [ ] a\n\n### Task 2: two\n\n- [ ] b\n'
REVIEWS = ('claude review 1', 'claude review 2')
RESET_S = 3600  # how far away the reset of the usage limit is
# Windows has no SIGKILL: there os.kill with SIGTERM ends the process at once, with no handler
SIGKILL = getattr(signal, 'SIGKILL', signal.SIGTERM)
# what the story leaves behind, with or without a loss
END_STATE = {
    'stories': {'1': 'done', '2': 'queued', '3': 'queued'},
    'story_pushes': 1,
    'pull_requests': 1,
    'merges': ['Merge story 1: Crawler catalog (https://github.com/o/r/pull/11)'],
    'work': ['work: a', 'work: b'],
    'claims': {'story-1': 'released'},
    'open_journals': [],
}


class StoryWithHosts(WorkerFlow):
    """Story 1 of an epic, with fake chats, fake accounts and a runner that the test leads."""

    def setUp(self):
        super().setUp()
        base = Path(self.tmp.name)
        self.gates, hosts = base / 'gates', base / 'hosts'
        self.gates.mkdir()
        hosts.mkdir()
        self.orca, self.starts_log = FakeOrca(hosts), base / 'starts.jsonl'
        for name in ('osascript', 'notify-send'):  # a notification of any process stays here
            python_tool(base / 'model-clis' / name, '')
        self.accounts = {name: base / f'claude-{name}' for name in 'ab'}
        for name, folder in self.accounts.items():
            folder.mkdir()
            (folder / '.claude.json').write_text(
                json.dumps({'oauthAccount': {'accountUuid': f'uuid-{name}'}}), encoding='utf-8')
        # no key of this computer; the wake lines are on, and each of their targets is a fake
        for var in (*hostenv.LOGIN_VARS, 'AUTOPILOT_WAKE'):
            self.env.pop(var, None)
        self.env.update(
            FAKE_MODE='gates', FAKE_GATES=str(self.gates), FAKE_STARTS=str(self.starts_log),
            CODEX_HOME=str(base / 'codex'), AUTOPILOT_PROGRESS_S='0.3',
            AUTOPILOT_MAX_LIMIT_WAIT='100000',
            AUTOPILOT_LOCK_STALE='0')  # the locks of a killed process are free at once
        # the remote keeps one line for each ref that a push changes (also on Windows: Git has sh)
        self.received = base / 'received'
        hook = self.remote / 'hooks' / 'post-receive'
        hook.parent.mkdir(exist_ok=True)
        hook.write_bytes(f'#!/bin/sh\ncat >> "{self.received.as_posix()}"\n'.encode('utf-8'))
        hook.chmod(0o755)
        self.addCleanup(self.end_processes)  # also what a failed test leaves

    def end_processes(self):
        """End the supervisors and the runners that this test started and that still live."""
        owned = [(s['pid'], s['token']) for s in self.starts()]
        for folder in (self.state / 'sessions').glob('*'):
            st = self.st(folder.name)
            owned.append((st.get('pid'), st.get('pid_token')))
        for pid, token in owned:
            if token and not common.owner_gone(pid, token):
                kill.stop_pid(pid)

    # the hosts

    def host(self, n, name):
        """The environment of chat n and of its workers: the account `name` and an Orca chat."""
        return dict(self.env, CLAUDE_CODE_SESSION_ID=f'chat-{n}', ORCA_AGENT_SESSION_ID=f'orca-{n}',
                    CLAUDE_CONFIG_DIR=str(self.accounts[name]), ORCA_CLI_COMMAND=self.orca.bin)

    def end_chat(self, flow, env):
        """The chat ends, and the watch that it ran in the background ends with it."""
        watch = subprocess.Popen(
            [sys.executable, str(DRIVER), 'flow', 'next', '--flow', flow, '--timeout', '600'],
            cwd=self.repo, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL)
        self.addCleanup(watch.wait)
        self.addCleanup(watch.kill)
        lease = self.state / 'flows' / flow / 'watcher.json'
        self.wait_for(lambda: (common.read_json(lease, {}) or {}).get('pid'), 'the watch')
        kill.stop_pid(common.read_json(lease)['pid'])
        watch.wait(timeout=30)

    def free_quota(self, name):
        """The CLI of an account has on disk that it is free: the quota probe needs no call."""
        records = self.accounts[name] / 'projects' / 'catalog' / 'chat.jsonl'
        records.parent.mkdir(parents=True)
        records.write_text(accounts.claude_line('allowed') + '\n', encoding='utf-8')

    # the orchestrator and its worker

    def start_story(self, env):
        """(flow, worktree, session): the epic, then the story worker. It claims, plans and runs,
        hands the wait over to the driver and ends."""
        self.write(DESIGN, SMALL)
        flow = self.ap('flow', 'start', '--kind', 'complex', '--task',
                       'build the digest platform', env=env)['flow']
        self.approve(flow)
        self.ap('design', 'start', DESIGN, '--flow', flow, env=env)
        self.ap('flow', 'claim', '--flow', flow, '--worker', 'story-1', '--stage', 'run',
                '--step', '1', env=env)
        wt = Path(self.ap('design', 'worktree', '1', '--flow', flow, '--worker', 'story-1',
                          env=env)['worktree'])
        self.story_branch = git(wt, 'branch', '--show-current')  # the merge removes the folder
        (wt / PLAN).parent.mkdir(parents=True, exist_ok=True)
        (wt / PLAN).write_text(PLAN_TEXT, encoding='utf-8')
        run = self.launch('run', '--plan', PLAN, '--flow', flow, '--step', '1', cwd=wt,
                          env=env)['session']
        self.ap('flow', 'handoff', '--flow', flow, '--worker', 'story-1', '--session', run,
                '--next', 'publish and merge story 1', env=env)
        return flow, wt, run

    @staticmethod
    def of_story(plan):
        """The items of story 1 in a recover plan: story 2 waits for its own worker."""
        return [item for item in plan['items'] if item['step'] == '1']

    def finish(self, flow, env, wt, run):
        """The run ended: `flow next` asks for a worker, and the new one publishes and merges."""
        self.wait_for(lambda: self.st(run).get('status') in sessions.ENDED, 'the run ends')
        self.assertEqual(self.st(run)['status'], 'done', self.st(run).get('last_error'))
        out = self.ap('flow', 'next', '--flow', flow, '--timeout', '30', '--json', env=env)
        self.assertEqual([(n['worker'], n['why']) for n in out['needed']],
                         [('story-1', f'session {run} is done')])
        self.assertEqual(out['lost'], [])
        self.assertEqual([(i['worker'], i['worker_lives']) for i in self.of_story(
            self.ap('flow', 'recover', '--flow', flow, '--json', env=env))], [('story-1', False)])
        self.ap('flow', 'claim', '--flow', flow, '--worker', 'story-1', '--stage', 'publish',
                '--step', '1', env=env)
        self.publish_and_merge(flow, '1', 'story-1', wt, run)

    # the kills and the watchdog

    def kill_supervisor(self, sid):
        """End the supervisor like SIGKILL. Its runner gets no signal and lives on."""
        st = self.st(sid)
        self.assertFalse(common.owner_gone(st['pid'], st['pid_token']))
        os.kill(st['pid'], SIGKILL)
        self.wait_for(lambda: common.owner_gone(st['pid'], st['pid_token']), 'the supervisor ends')
        runner = self.starts()[-1]
        self.assertFalse(common.owner_gone(runner['pid'], runner['token']))

    def watchdog(self, crash=None):
        """One check of a real watchdog process; with `crash` it is killed at that point."""
        env = dict(self.env, **({'AUTOPILOT_CRASH_AT': crash} if crash else {}))
        res = subprocess.run([sys.executable, str(DRIVER), 'watchdog', 'run', '--once'],
                             cwd=self.repo, env=env, capture_output=True, text=True, timeout=120)
        self.assertEqual(res.returncode, kill.KILLED if crash else 0, res.stdout + res.stderr)
        if not crash:  # it ran: no other watchdog held the lock
            self.assertEqual(json.loads(res.stdout), {'ended': watchdog.ONCE})

    def watchdog_at(self, t):
        """One check of the watchdog at the time t, in this process: only its clock is not real."""
        with mock.patch.dict(os.environ), mock.patch.object(wake, 'notify') as notify:
            os.environ.pop('AUTOPILOT_WAKE', None)
            found = watchdog.check(t)
        notify.assert_not_called()
        return found

    def make_older(self, sid):
        """The watchdog leaves a session that is younger than START_GRACE_S alone."""
        path = self.state / 'sessions' / sid / 'session.json'
        meta = common.read_json(path)
        common.write_json(path, dict(meta, created=meta['created'] - watchdog.START_GRACE_S))

    # the runner

    def open(self, *gates):
        """Let the runner end these steps."""
        for name in gates:
            (self.gates / name).touch()

    def hit_limit(self):
        """The runner ends at its next look as at a usage limit that resets in RESET_S."""
        new = self.gates / 'limit.new'
        new.write_text(str(RESET_S), encoding='utf-8')
        os.replace(new, self.gates / 'limit')  # whole: the runner reads it at any moment

    def starts(self):
        """What the fake runner recorded at each of its starts, in order."""
        if not self.starts_log.exists():
            return []
        text = self.starts_log.read_text(encoding='utf-8')
        return [json.loads(line) for line in text.split('\n')[:-1]]

    # what the test sees

    def wait_for(self, ready, what):
        kill.wait_until(self, ready, 60, what)

    def st(self, sid):
        return common.read_json(self.state / 'sessions' / sid / 'state.json', {}) or {}

    def at_task(self, sid, n):
        """Wait until the runner of the session is in task n."""
        log = self.state / 'sessions' / sid / 'events.jsonl'
        self.wait_for(lambda: any(e['kind'] == 'task-start' and e.get('task') == n
                                  for e in common.read_jsonl(log)), f'task {n} of {sid}')

    def resumed(self, sid):
        """The session that goes on with the work of sid."""
        def found():
            return [path.parent.name
                    for path in (self.state / 'sessions').glob('*/session.json')
                    if (common.read_json(path, {}) or {}).get('restore_from') == sid]
        self.wait_for(found, f'a resume of {sid}')
        [new] = found()
        self.started.append(new)
        return new

    def pushes(self, branch):
        """How often a push gave this branch of the remote a new head (a delete is none)."""
        updates = [line.split() for line in
                   self.received.read_text(encoding='utf-8').splitlines()]
        return sum(ref == f'refs/heads/{branch}' and set(new) != {'0'}
                   for _, new, ref in updates)

    def end_state(self, flow):
        """What the flow made, as the user sees it."""
        subjects = git(self.repo, 'log', '--reverse', '--format=%s', EPIC).splitlines()
        return {
            'stories': self.states(flow),
            'story_pushes': self.pushes(self.story_branch),
            'pull_requests': sum(call[:2] == ['pr', 'create'] for call in self.gh()),
            'merges': self.merges(flow),
            'work': [s for s in subjects if s.startswith('work: ')],
            'claims': {name: claim['state']
                       for name, claim in self.flow_json(flow)['workers'].items()},
            'open_journals': kill.left_journals(self.state),
        }


class SameEndState(StoryWithHosts):

    def test_a_story_with_no_loss(self):
        env = self.host(1, 'a')
        flow, wt, run = self.start_story(env)
        self.open('a', 'b', *REVIEWS)
        self.finish(flow, env, wt, run)
        self.assertEqual(self.end_state(flow), END_STATE)
        self.assertEqual(len(self.starts()), 1)
        self.assertEqual(self.orca.calls(), [])  # nothing had to wake the chat
        self.assertEqual(self.ap('report', '--flow', flow)['waits'], [])

    def test_a_story_that_meets_every_loss(self):
        first = self.host(1, 'a')
        flow, wt, run = self.start_story(first)
        self.at_task(run, 1)

        # loss 1: the supervisor is killed in task 1
        self.kill_supervisor(run)
        self.make_older(run)
        # loss 2: the watchdog is killed in the middle of the restart; the next one ends it
        self.watchdog(crash='watchdog.restart.decided')
        self.assertEqual(len(self.starts()), 1)
        self.watchdog()
        second = self.resumed(run)
        self.at_task(second, 1)
        self.assertEqual(len(self.starts()), 2)

        # loss 3: the account hits its usage limit in task 2
        self.open('a')
        self.at_task(second, 2)
        self.hit_limit()
        self.wait_for(lambda: self.st(second).get('status') == 'restarting', 'the limit wait')
        arm = self.ap('flow', 'next', '--flow', flow, '--timeout', '30', '--json',
                      env=first)['wake_to_arm']
        self.assertFalse(arm['long'])
        armed = self.ap('flow', 'wake', '--flow', flow, '--at', arm['at_iso'], env=first)
        self.assertTrue(armed['pending'])
        # loss 4: the chat ends
        self.end_chat(flow, first)
        self.assertTrue(common.session_active(self.st(second)))

        # at the reset plus the margin the watchdog wakes the chat, and restarts nothing
        found = self.watchdog_at(arm['at'])
        self.assertEqual(found[flow].action, wakeplan.SENT)
        self.assertNotIn(watchdog.RESTARTED, [d.action for d in found.values()])
        [call] = self.orca.calls()
        self.assertEqual(call[:3], ['agent', 'send', 'orca-1'])
        self.assertIn(f'run flow wake --flow {flow} --fire', call[3])
        self.assertEqual(len(self.starts()), 2)

        # loss 5: the user is on another account now, and their new chat fires the wake-up
        new_chat = self.host(2, 'b')
        self.free_quota('b')
        fired = self.ap('flow', 'wake', '--flow', flow, '--fire', '--json', env=new_chat)
        self.assertEqual((fired['fired'], fired['account_changed'], fired['quota']['status'],
                          fired['quota']['source']), (True, True, 'free', 'disk-record'))
        self.assertEqual(self.of_story(fired['recover']), [])  # the driver waits for the run
        third = self.resumed(second)
        self.at_task(third, 2)
        self.assertEqual(len(self.starts()), 3)

        self.open('b', *REVIEWS)
        self.finish(flow, new_chat, wt, third)
        self.assertEqual(self.end_state(flow), END_STATE)
        # one command, started again only after a loss, and never beside another runner
        starts = self.starts()
        self.assertEqual(len(starts), 3)
        for start in starts[1:]:
            self.assertEqual((start['argv'], start['cwd']), (starts[0]['argv'], starts[0]['cwd']))
        self.assertEqual([s['alive'] for s in starts], [[], [], []])
        self.assertEqual([Path(s['account']['CLAUDE_CONFIG_DIR']).name for s in starts],
                         ['claude-a', 'claude-a', 'claude-b'])
        [waited] = self.ap('report', '--flow', flow)['waits']
        self.assertIsNotNone(waited['fired'])


class QuietRun(Clocked):
    """A run that waits HOURS for the reset of its usage limit. The runner retries, the watchdog
    checks and the supervisor looks for a chat to wake. No worker waits: the driver does."""

    HOURS = 5
    CHAT_TIMEOUT_S = 6900  # the default of `flow next`
    RETRY_S = 900  # the runner tries again this often

    def setUp(self):
        super().setUp()
        self.clock = float(int(self.clock) + 1_800_000_000)  # --at takes a real time
        self.lines, self.checks, self.retries = [], 0, 0
        self.next_check = self.next_retry = self.clock
        self.reset = int(self.clock) + self.HOURS * 3600

        def deliver(record, text, notice):
            self.lines.append((self.clock, text))
            return wake.NOTIFIED, None
        for target, name, new in (
                (flowwatch, 'POLL_S', 60), (attention, 'now', lambda: self.clock),
                (attention, 'deliver', deliver), (attention, 'wake_mode', lambda: 'type'),
                (wakeplan, 'deliver', deliver), (wakeplan, 'wake_mode', lambda: 'type'),
                (watchdog, 'deliver', deliver),  # no notification, also after a fault
                (wakeplan.watchdogjob, 'session_start', lambda folder: None),
                (quota, 'run_call', mock.Mock(side_effect=OSError('no model in a test')))):
            patcher = mock.patch.object(target, name, new)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.model_call = quota.run_call
        self.flow = flows.start_flow('simple', 'add caching', str(self.repo))['flow']
        self.run_dir = self.limited_run()
        flows.claim(self.flow, 'simple-1', 'run')
        handoff.record(self.flow, 'simple-1', 'publish the run', session=self.run_dir.name)
        self.supervisor = attention.AttentionMixin()
        self.supervisor.sdir = self.run_dir
        self.supervisor.event = lambda kind, **fields: None

    def limited_run(self):
        """A run that did a task and then hit the limit; its runner waits and retries."""
        name = '20261201-100000-run-aaaa'
        events = [{'seq': 1, 'kind': 'task-done', 't': '10:00:00', 'task': 1, 'tasks': 2},
                  {'seq': 2, 'kind': 'limit', 't': '10:00:01', 'tool': 'claude',
                   'pattern': "You've hit your limit", 'wait_s': self.RETRY_S}]
        sdir = self.make_session(self.flow, name, events=events, account=account.current())
        st = common.read_json(sdir / 'state.json')
        st['limit'] = {'tool': 'claude', 'since': self.clock, 'resets_at': self.reset,
                       'handled_by': 'ralphex', 'account': account.current()}
        common.write_json(sdir / 'state.json', st)
        return sdir

    def tick(self, seconds):
        """Time passes for every process of the flow."""
        super().tick(seconds)
        if self.clock >= self.next_retry and self.clock < self.reset:
            self.next_retry = self.clock + self.RETRY_S
            st = common.read_json(self.run_dir / 'state.json')
            self.retries += 1
            self.add_events(self.run_dir, {'seq': st['seq'] + 1, 'kind': 'limit-retry',
                                           't': '10:00:02', 'wait_s': self.RETRY_S})
        if self.clock >= self.next_check:
            self.next_check = self.clock + watchdog.CHECK_S
            self.checks += 1
            watchdog.check(self.clock)
        self.supervisor.meta = common.read_json(self.run_dir / 'session.json')
        self.supervisor.state = common.read_json(self.run_dir / 'state.json')
        self.supervisor.check_wake()

    def watch_and_arm(self):
        """The first watch of the chat reports the limit; the chat records its wake time."""
        out = self.next(self.CHAT_TIMEOUT_S)
        self.assertIsNotNone(out['wake_to_arm'], out)
        wakecmd.arm(self.flow, out['wake_to_arm']['at_iso'])
        return out

    def fire(self):
        """The wake-up fires: the limit episode answers the quota probe, so nothing calls a
        model."""
        fired = wakecmd.fire(self.flow)
        self.assertEqual((fired['fired'], fired['quota']['status'], fired['quota']['source']),
                         (True, 'free', 'limit-episode'))
        self.model_call.assert_not_called()
        self.assertGreater(self.checks, 100)
        self.assertGreaterEqual(self.retries, self.HOURS * 3600 // self.RETRY_S)

    def test_a_chat_that_watches_returns_only_a_few_times(self):
        at = self.reset + wakeplan.MARGIN_S
        returns = [(self.watch_and_arm(), self.clock)]  # (report, when it came)
        while not returns[-1][0]['wake_due'] and len(returns) < 10:
            returns.append((self.next(self.CHAT_TIMEOUT_S), self.clock))
        # the limit, a timeout of the watch each CHAT_TIMEOUT_S, then the wake-up
        self.assertEqual(len(returns), 2 + self.HOURS * 3600 // self.CHAT_TIMEOUT_S, returns)
        for out, _ in returns[1:-1]:
            self.assertTrue(out['heartbeat'], out)
        self.assertTrue(at <= returns[-1][1] < at + watchdog.CHECK_S, returns[-1][1] - at)
        for out, _ in returns:  # no worker is asked for, and none counts as silent
            self.assertEqual((out['needed'], out['lapsed'], out['unwatched'], out['lost']),
                             ([], [], [], []))
        # the watch took the wake-up, so at most one line went out, and none before its time
        self.assertLessEqual(len(self.lines), 1)
        self.assertEqual([t for t, _ in self.lines if t < at], [])
        self.fire()

    def test_a_chat_that_does_not_watch_gets_one_line_at_the_reset(self):
        at = self.reset + wakeplan.MARGIN_S
        self.watch_and_arm()  # then its turn ends, and it starts no further watch
        seq = common.read_json(self.run_dir / 'state.json')['seq']
        self.add_events(self.run_dir, {'seq': seq + 1, 'kind': 'limit', 't': '10:00:03',
                                       'tool': 'claude', 'pattern': "You've hit your limit"})
        self.tick(60)
        self.assertTrue(self.supervisor.needs_chat())  # with no wake-up it would send a line
        while self.clock < at + wakeplan.RESEND_S - watchdog.CHECK_S:
            self.tick(60)
        [(sent, text)] = self.lines
        self.assertTrue(at <= sent < at + watchdog.CHECK_S, sent - at)
        self.assertIn(f'run flow wake --flow {self.flow} --fire', text)
        self.fire()


if __name__ == '__main__':
    unittest.main()
