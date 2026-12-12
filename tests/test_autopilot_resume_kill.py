"""A supervisor killed at work, then AP resume, with real processes.

The fake runner of test_autopilot works under a real supervisor. The test kills the supervisor
(never the runner) during a task, a review round, a limit wait or a planning prompt. AP resume
must start the same runner command once, after the runner that is left behind is gone, and
must not repeat what autopilot did before the kill. Every test has its own temporary state folder
and signals only processes that it started.
"""
import json
import os
from pathlib import Path
import signal
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)
import autopilot_ready  # noqa: E402
from autopilot_driver import common, sessions  # noqa: E402
import test_autopilot  # noqa: E402  (a module import: its test classes do not run twice)
import test_autopilot_kill as kill  # noqa: E402

# each box is the gate of its task (FAKE_MODE=gates)
PLAN_TEXT = '# Plan: Catalog\n\n### Task 1: one\n\n- [ ] a\n\n### Task 2: two\n\n- [ ] b\n'
REVIEWS = ('claude review 1', 'claude review 2')
# Windows has no SIGKILL: there os.kill with SIGTERM ends the process at once, with no handler
SIGKILL = getattr(signal, 'SIGKILL', signal.SIGTERM)


class SupervisorKilled(kill.KillCase):
    """A repository, the fake runner, and what a kill and a resume do to their sessions."""

    MODE = 'gates'  # FAKE_MODE: what the fake runner does in a run
    WAIT_S, CLI_S = 60, 120  # the longest wait for a state, and for an autopilot command

    def setUp(self):
        super().setUp()
        self.repo, self.gates = self.dir / 'repo', self.dir / 'gates'
        tools = self.dir / 'bin'
        for folder in (self.gates, tools):
            folder.mkdir()
        for name in ('claude', 'codex'):
            test_autopilot.python_tool(tools / name, kill.MODEL_CLI)
        none = str(self.dir / 'none')
        self.env = {
            'AUTOPILOT_CLI': str(kill.executable(self.dir / 'runner', test_autopilot.FAKE)),
            'AUTOPILOT_DRIVER_DIR': str(kill.SCRIPTS), 'FAKE_MODE': self.MODE, 'FAKE_FATAL': None,
            'FAKE_STARTS': str(self.dir / 'starts.jsonl'), 'FAKE_GATES': str(self.gates),
            'FAKE_COUNTER': str(self.dir / 'counter'), 'AUTOPILOT_PROGRESS_S': '0.3',
            'AUTOPILOT_LIMIT_MIN': '1', 'AUTOPILOT_MAX_LIMIT_WAIT': '100000',
            'AUTOPILOT_NO_ROUTER': '1', 'AUTOPILOT_CODEX_LOGIN_OK': '1', 'AUTOPILOT_BACKOFF': '0',
            'AUTOPILOT_WAKE': 'off', 'AUTOPILOT_TIMEOUTS': '', 'PYTHONUTF8': '1',
            'RALPHEX_CONFIG_DIR': none, 'AGROUTER_CONFIG_DIR': none,
            'AUTOPILOT_CONFIG': str(self.dir / 'autopilot.config'),
            'TMUX': None, 'KITTY_LISTEN_ON': None,
            'PATH': autopilot_ready.tool_path(str(tools) + os.pathsep + os.environ['PATH'])}
        # the test runs the sessions of its flows itself: no conductor
        autopilot_ready.driver_off(self.env['AUTOPILOT_CONFIG'])
        kill.git_out(self.dir, 'init', '-q', '-b', 'master', str(self.repo))
        (self.repo / self.plan).parent.mkdir(parents=True)
        (self.repo / self.plan).write_text(PLAN_TEXT, encoding='utf-8')
        autopilot_ready.configs(self.repo)
        kill.git_out(self.repo, 'add', '.')
        kill.git_out(self.repo, 'commit', '-qm', 'init')
        kill.git_out(self.repo, 'checkout', '-qb', 'work')
        self.addCleanup(self.stop_all)

    def stop_all(self):
        """Stop the supervisors, then the runners, that this test left running. A process counts
        only with its start token: another program may have its pid now."""
        found = [self.st(folder) for folder in self.folders()]
        owned = [(st.get('pid'), st.get('pid_token')) for st in found]
        owned += [(st.get('child_pid'), st.get('child_token')) for st in found]
        owned += [(s['pid'], s['token']) for s in self.starts()]
        owned = [(pid, token) for pid, token in owned if token]
        for pid, token in owned:
            if not common.owner_gone(pid, token):
                kill.stop_pid(pid)
        self.wait(lambda: all(common.owner_gone(*p) for p in owned), 'every process ends')

    # what the test sees

    def wait(self, ready, what):
        kill.wait_until(self, ready, self.WAIT_S, what)

    def folders(self):
        """The folders of all sessions."""
        return sorted((self.state / 'sessions').glob('*'))

    @staticmethod
    def st(folder):
        return common.read_json(folder / 'state.json', {}) or {}

    @staticmethod
    def events(folder, *kinds):
        return [e for e in common.read_jsonl(folder / 'events.jsonl') if e['kind'] in kinds]

    def decisions(self, text, *folders):
        """The decisions that start with text, of these sessions (default: of all)."""
        return [d['text'] for folder in folders or self.folders()
                for d in common.read_jsonl(folder / 'decisions.jsonl')
                if (d.get('text') or '').startswith(text)]

    def starts(self):
        """What the fake runner recorded at each of its starts, in order."""
        path = Path(self.env['FAKE_STARTS'])
        lines = path.read_text(encoding='utf-8').split('\n')[:-1] if path.exists() else []
        return [json.loads(line) for line in lines]

    @staticmethod
    def gone(start):
        return common.owner_gone(start['pid'], start['token'])

    def commits(self):
        return kill.git_out(self.repo, 'log', '--reverse', '--format=%s').splitlines()

    # what the test does

    def cli(self, *args):
        """The result of an autopilot command that works."""
        res = kill.run_cli(list(args), self.state, cwd=self.repo, env=self.env,
                           timeout=self.CLI_S)
        self.assertEqual(res.returncode, 0, kill.explain(res))
        return json.loads(res.stdout.strip().splitlines()[-1])

    def start(self, *args):
        """The folder of the session that a command starts."""
        return self.state / 'sessions' / self.cli(*args)['session']

    def run_plan(self):
        return self.start('run', '--plan', self.plan)

    def open(self, *gates):
        """Let the runner end these steps."""
        for name in gates:
            (self.gates / name).touch()

    def at(self, folder, kind, **fields):
        """Wait until the session has an event of this kind with these fields and its state is
        saved (the event is logged first); the event."""
        def found():
            return next((e for e in self.events(folder, kind)
                         if all(e.get(k) == v for k, v in fields.items())), None)
        self.wait(found, f'the event {kind} {fields or ""}')
        event = found()
        self.wait(lambda: self.st(folder).get('last_seq', 0) >= event['seq'], 'the saved state')
        return event

    def at_task(self, folder, n):
        """Wait until task n runs and the supervisor has seen that it is open: a task that it
        never saw open is no news when it is done."""
        self.at(folder, 'task-start', task=n)
        saved = self.st(folder).get('updated')  # the next save comes after a look at the plan
        self.wait(lambda: self.st(folder).get('updated', saved) != saved,
                  'the supervisor reads the plan')

    def ends(self, folder, status):
        """The state of the session after its end."""
        self.wait(lambda: self.st(folder).get('status') in sessions.ENDED, 'the session ends')
        st = self.st(folder)
        self.assertEqual(st['status'], status, st.get('last_error'))
        return st

    def kill_supervisor(self, folder, runner_lives=True):
        """End the supervisor of a live session like SIGKILL. Its runner gets no signal: it lives
        on, or it ends because nobody reads its output."""
        st = self.st(folder)
        self.assertTrue(common.session_active(st), st)
        # the pid of the supervisor that this test started, not of a program that has it now
        self.assertFalse(common.owner_gone(st['pid'], st['pid_token']))
        os.kill(st['pid'], SIGKILL)
        self.wait(lambda: not common.pid_alive(st['pid']), 'the supervisor ends')
        self.assertTrue(sessions.session_lost(self.st(folder)))
        self.assertEqual(kill.state_problems(self.state), [])
        runner = self.starts()[-1]
        if runner_lives:
            self.assertFalse(self.gone(runner), 'the runner ended with its supervisor')
        else:
            self.wait(lambda: self.gone(runner), 'the runner ends')

    def resume(self, folder):
        """The folder of the session that resumes this one; its supervisor restored the state."""
        new = self.start('resume', folder.name)
        self.assertEqual(self.at(new, 'restored')['session'], folder.name)
        return new

    def runs_again(self, old, new, orphan):
        """The new session started the same runner command, after the old runner was gone.
        orphan: the old runner was still there, and the resume stopped it."""
        first = self.starts()[0]
        self.wait(lambda: self.gone(first), 'the old runner ends')
        self.wait(lambda: len(self.starts()) > 1, 'the new runner starts')
        second = self.starts()[1]
        self.assertEqual((second['argv'], second['cwd']), (first['argv'], first['cwd']))
        self.assertEqual(second['alive'], [])  # at its start no other runner lived
        old_meta, meta = (common.read_json(f / 'session.json') for f in (old, new))
        self.assertEqual((meta['argv'], meta['restore_from']), (old_meta['argv'], old.name))
        self.assertEqual(len(self.decisions('stopped the runner that the lost supervisor left')),
                         1 if orphan else 0)

    def prompt(self, folder):
        """The open prompt of a session."""
        self.wait(lambda: self.st(folder).get('status') == 'waiting', 'the prompt')
        return self.st(folder)['waiting']

    def asks_again(self, old, new):
        """The prompt of the new session is the one of the old session."""
        self.at(new, 'prompt-restored')
        self.assertEqual(self.events(new, 'prompt-dropped'), [])
        prompt, before = self.prompt(new), self.st(old)['waiting']
        for key in ('kind', 'question', 'options'):
            self.assertEqual(prompt[key], before[key])
        return prompt

    def started_twice(self, *chain):
        """At the end: two runner starts in all sessions, where each session resumed the one
        before it and restored its state once."""
        self.assertEqual(len(self.starts()), 2)
        self.assertEqual(self.folders(), sorted(chain))
        for old, new in zip(chain, chain[1:]):
            self.assertEqual(self.decisions('restored state of', new),
                             [f'restored state of {old.name}'])
            self.assertEqual(len(self.events(new, 'restored')), 1)
        self.assertEqual(kill.left_journals(self.state), [])


class KilledRun(SupervisorKilled):

    def test_during_a_task(self):
        old = self.run_plan()
        self.at_task(old, 1)
        self.open('a')
        self.at(old, 'task-done', task=1)
        self.at(old, 'task-start', task=2)
        self.kill_supervisor(old)
        new = self.resume(old)
        self.runs_again(old, new, orphan=True)
        self.at_task(new, 2)
        self.open('b')
        self.at(new, 'task-done', task=2)
        self.open(*REVIEWS)
        st = self.ends(new, 'done')
        self.started_twice(old, new)
        self.assertEqual(self.commits(), ['init', 'work: a', 'work: b'])
        # the new session neither starts nor reports the task that was done before the kill
        self.assertEqual([e['task'] for e in self.events(new, 'task-start', 'task-done')], [2, 2])
        self.assertTrue(self.events(new, 'task-start')[0]['continued'])
        self.assertEqual((st['attempt'], st['restarts']), (2, []))
        self.assertEqual({title: (entry['iterations'], entry['commit'].split(' ', 1)[1])
                          for title, entry in st['task_log'].items()},
                         {'Task 1: one': (1, 'work: a'), 'Task 2: two': (2, 'work: b')})

    def test_during_a_review_round(self):
        self.open('a', 'b')
        old = self.run_plan()
        self.at(old, 'phase-start', section=REVIEWS[0])
        self.kill_supervisor(old)
        new = self.resume(old)
        self.runs_again(old, new, orphan=True)
        self.at(new, 'phase-start', section=REVIEWS[0])
        self.open(*REVIEWS)
        st = self.ends(new, 'done')
        self.started_twice(old, new)
        self.assertEqual(self.commits(), ['init', 'work: a', 'work: b'])
        self.assertEqual(self.events(new, 'task-start', 'task-done', 'commit', 'restart'), [])
        # the steps of the report continue: the round that the kill stopped and its second start
        self.assertEqual([s['section'] for s in st['steps']],
                         ['task iteration 1', 'task iteration 2', REVIEWS[0], *REVIEWS])


class KilledWithAQueuedStop(SupervisorKilled):
    """stop --after-task, then the kill: the new runner stops at the next safe point."""

    def queue_stop(self, folder):
        self.cli('stop', folder.name, '--after-task')
        self.at(folder, 'stop-queued')
        # the supervisor logs the decision last: a kill before that leaves no line
        self.wait(lambda: self.decisions('stop after the current', folder), 'the logged stop')
        self.assertTrue(self.st(folder)['stop_after'])

    def stopped(self, old, new, after):
        """The new session stopped once, after this step, for the stop that the old one queued."""
        st = self.ends(new, 'stopped')
        self.assertEqual(st['stopped_after'], after)
        [event] = self.events(new, 'stopped')
        self.assertEqual((event['after'], event.get('uncommitted')), (after, None))
        self.assertEqual(self.events(new, 'stop-queued'), [])
        self.assertEqual(len(self.decisions('stop after the current')), 1)
        self.wait(lambda: self.gone(self.starts()[-1]), 'the new runner ends')
        self.started_twice(old, new)

    def test_during_a_task(self):
        old = self.run_plan()
        self.at_task(old, 1)
        self.queue_stop(old)
        self.kill_supervisor(old)
        new = self.resume(old)
        self.runs_again(old, new, orphan=True)
        self.at_task(new, 1)
        self.assertTrue(self.st(new)['stop_after'])  # it does not stop before the task ends
        self.open('a')
        self.stopped(old, new, 'Task 1/2')
        self.assertEqual(self.commits(), ['init', 'work: a'])
        self.assertIn('- [ ] b', (self.repo / self.plan).read_text(encoding='utf-8'))

    def test_during_a_review_round(self):
        self.open('a', 'b')
        old = self.run_plan()
        self.at(old, 'phase-start', section=REVIEWS[0])
        self.queue_stop(old)
        self.kill_supervisor(old)
        new = self.resume(old)
        self.runs_again(old, new, orphan=True)
        self.at(new, 'phase-start', section=REVIEWS[0])
        self.open(REVIEWS[0])
        self.stopped(old, new, REVIEWS[0])
        self.assertEqual(self.commits(), ['init', 'work: a', 'work: b'])


class KilledInALimitWait(SupervisorKilled):
    """The runner ended at a limit that resets in ten hours: the supervisor waits for the reset."""

    MODE = 'limit-long'
    KEPT = ('next_retry_at', 'retries', 'since', 'handled_by', 'resets_at')

    def waits(self, folder):
        """The limit record of a session that waits for a reset."""
        self.wait(lambda: self.st(folder).get('status') == 'restarting', 'the limit wait')
        st = self.st(folder)
        self.assertEqual(st['limit']['handled_by'], 'autopilot')
        self.assertAlmostEqual(st['next_attempt_at'], st['limit']['next_retry_at'], delta=1)
        return {k: st['limit'][k] for k in self.KEPT}

    def test_during_the_wait(self):
        old = self.run_plan()
        limit = self.waits(old)
        self.assertGreater(limit['next_retry_at'], common.now() + 30000)
        self.kill_supervisor(old, runner_lives=False)
        second = self.resume(old)
        self.assertEqual(self.waits(second), limit)  # the same retry time, not a new wait
        self.assertEqual(len(self.starts()), 1)
        self.kill_supervisor(second, runner_lives=False)
        # the hours pass: the retry time of the lost session is near now
        st = self.st(second)
        st['limit']['next_retry_at'] = retry_at = common.now() + 3
        common.write_json(second / 'state.json', st)
        new = self.resume(second)
        self.runs_again(second, new, orphan=False)
        self.assertGreaterEqual(self.starts()[1]['at'], retry_at)
        st = self.ends(new, 'done')
        self.started_twice(old, second, new)
        self.assertEqual([r['category'] for r in st['restarts']], ['limit'])
        self.assertEqual([len(self.events(f, 'limit')) for f in (old, second, new)], [1, 0, 0])
        self.assertEqual([len(self.decisions('waiting ', f)) for f in (old, second, new)],
                         [1, 0, 0])


class KilledInALimitWaitOfTheRunner(SupervisorKilled):
    """The runner waits on the limit itself: the new runner does so again, in the same episode."""

    MODE = 'limit-wait'

    def test_during_the_wait(self):
        old = self.run_plan()
        self.at(old, 'limit')
        self.kill_supervisor(old, runner_lives=False)  # it ends at its next line of output
        limit = self.st(old)['limit']
        self.assertEqual(limit['handled_by'], 'ralphex')
        new = self.resume(old)
        self.runs_again(old, new, orphan=False)
        self.ends(new, 'done')
        self.started_twice(old, new)
        self.assertEqual(self.events(new, 'limit'), [])
        self.assertEqual(self.events(new, 'limit-retry')[0]['retries'], limit['retries'] + 1)
        self.assertEqual(len(self.events(new, 'limit-cleared')), 1)
        self.assertEqual([len(self.decisions('waiting on a claude rate limit', f))
                          for f in (old, new)], [1, 0])


class KilledAtAPrompt(SupervisorKilled):
    """A planning session that waits for an answer. The runner ends by itself: its input is gone."""

    def test_at_a_planning_question(self):
        flow = self.cli('flow', 'start', '--kind', 'simple', '--task', 'add caching')['flow']

        def ask(folder, prompt):
            """The worker sends the open prompt of the session to the question queue."""
            return self.cli('question', 'add', '--flow', flow, '--from', 'worker-1',
                            '--question', 'Which cache backend?', '--recommend', '1',
                            '--reason', 'it is fast', '--decision', 'question',
                            '--session', folder.name, '--prompt', str(prompt['id']))

        def question():
            [path] = (self.state / 'flows' / flow / 'questions').glob('q*.json')  # only one
            return common.read_json(path)

        old = self.start('plan', '--desc', 'add caching', '--flow', flow)
        qid = ask(old, self.prompt(old))['qid']
        self.cli('question', 'shown', qid)
        asked = question()
        self.kill_supervisor(old, runner_lives=False)
        new = self.resume(old)
        self.runs_again(old, new, orphan=False)
        prompt = self.asks_again(old, new)
        # the supervisor gives the question the new prompt: the user sees no second one
        self.wait(lambda: question()['prompt_id'] == prompt['id'], 'the question has its prompt')
        q = question()
        self.assertEqual((q['qid'], q['state'], q['session']), (qid, 'open', new.name))
        self.assertEqual((q['shown'], q['deadline']), (asked['shown'], asked['deadline']))
        self.assertEqual(ask(new, prompt)['qid'], qid)
        self.cli('question', 'answer', qid, '--choice', '2', '--by', 'user')
        self.at(new, 'answered')
        self.wait(lambda: (self.st(new).get('waiting') or {}).get('kind') == 'draft', 'the draft')
        self.assertEqual(question()['state'], 'answered')
        self.started_twice(old, new)
        logs = [(f / 'output.log').read_text(encoding='utf-8') for f in (old, new)]
        self.assertEqual([log.count('ANSWER: In-memory, local') for log in logs], [0, 1])

    def test_at_the_reviewer_question_of_a_plan_review(self):
        old = self.start('plan-review', self.plan)
        self.assertEqual(self.prompt(old)['review']['round'], 1)
        self.kill_supervisor(old, runner_lives=False)
        new = self.resume(old)
        self.runs_again(old, new, orphan=False)
        self.assertEqual(self.asks_again(old, new)['review']['round'], 1)  # not a second round
        self.cli('answer', new.name, '--choice', '3')  # skip the review
        st = self.ends(new, 'done')
        self.started_twice(old, new)
        self.assertEqual((st['plan_file'], st['review_rounds']), (self.plan, 1))


if __name__ == '__main__':
    unittest.main()
