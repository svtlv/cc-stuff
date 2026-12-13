"""A kill of the real conductor of a SIMPLE flow in each stage (Story 15): nothing starts twice.

One flow goes from its task to its pull request. The test kills the conductor in each stage
(`AUTOPILOT_LAUNCH_METHOD=popen`: the test keeps the `Popen` handle and waits for the process), and
the real watchdog pass (`conductwatch.watch_pass`, so `check_flow`) starts the next one:

    stage     the kill comes                                         the next conductor finds
    plan      the plan session started, it is not in the record      the plan session
    plan      while the planner works                                the plan session
    explain   the question is in the queue, not in the record        the question
    decide    while the question waits for the user                  the question and its answer
    run       the run started, it is not in the record               the run
    run       while the runner works                                 the run
    publish   the pull request is open, not in flow.json             the open request on the host
    publish   the request is in flow.json, the flow is not closed    the published flow

Note: five of these points are too short for a kill from outside. There the conductor runs ENTRY:
the real `flow conduct`, which waits at the point of FAKE_HOLD_AT. The runner waits for a gate file
of the test, so the plan session and the run live during their kills.

The conductor, the sessions and the fake runner come from test_autopilot_conductor_simple_proc. The
bare remote and the fake `gh` are the ones of test_autopilot_steps. The kills at the steps of a
change request are in test_autopilot_conductor_kill and test_autopilot_simple_changes.

It starts real processes and kills them, so the file is in INTEGRATION of scripts/run_tests.py. CI
runs it.
"""
import contextlib
import os
from pathlib import Path
import sys
import textwrap
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)
from autopilot_driver import (  # noqa: E402
    common, conductlaunch, conductrec, conductwatch, flows, questions, simpleexplain)
import test_autopilot_conductor_kill as conductors  # noqa: E402  (no test runs twice)
import test_autopilot_conductor_simple_proc as simple_proc  # noqa: E402
import test_autopilot_kill as kill  # noqa: E402
import test_autopilot_steps as step_tests  # noqa: E402
from test_autopilot_flows import git  # noqa: E402

BRANCH = 'feature/cache'
# before the code of the runner: each start writes its kind, then it waits for the gate of the kind
GATE = textwrap.dedent('''\
    import os, sys, time
    if '--version' not in sys.argv:
        kind = 'plan' if '--plan' in sys.argv else 'run'
        with open(os.environ['FAKE_STARTS'], 'a', encoding='utf-8') as out:
            out.write(kind + '\\n')
        end = time.time() + 300
        while not os.path.exists(os.path.join(os.environ['FAKE_GATES'], kind)) \\
                and time.time() < end:
            time.sleep(0.05)
    ''')
# the real conductor, which waits at one point (FAKE_HOLD_AT) until the test kills it. A field of
# the story record is the point before its write: the session or the question exists already
ENTRY = textwrap.dedent('''\
    import os, sys, time
    from pathlib import Path
    sys.path.insert(0, {scripts!r})
    from autopilot_driver import cli, conductrec, publish
    point, update_story = os.environ['FAKE_HOLD_AT'], conductrec.update_story


    def hold(*args, **kwargs):
        Path(os.environ['FAKE_HOLD_MARK'], point).touch()
        time.sleep(600)


    def update(flow, sid, **fields):
        if fields.get(point):
            hold()
        return update_story(flow, sid, **fields)


    if point == 'opened':  # the host has the request, and flow.json does not
        publish.record_simple = hold
    elif point == 'recorded':  # flow.json has the request, and the flow is not closed
        publish.close_run = hold
    else:
        conductrec.update_story = update
    cli.main()
    ''')


class StageKill(simple_proc.SimpleCase, step_tests.EpicRepo):
    """A SIMPLE flow from a task, with a bare remote and a fake `gh` that keeps its requests."""

    def setUp(self):
        super().setUp()
        base = Path(self.tmp.name)
        kill.executable(base / 'ralphex-old', GATE + simple_proc.RUNNER)
        self.gates, self.marks = common.make_dirs(base / 'gates'), common.make_dirs(base / 'marks')
        self.starts_file, self.holder = base / 'starts', base / 'entry.py'
        self.holder.write_text(ENTRY.format(scripts=str(conductors.SCRIPTS)), encoding='utf-8')
        for patcher in (
                mock.patch.dict(os.environ, {
                    # a kill can leave a lock file: the next process takes it after this time, in
                    # place of 60 s. (AUTOPILOT_LOCK_STALE also changes the lock of the conductor,
                    # which a new one takes at once.)
                    'AUTOPILOT_LOCK_STALE_S': str(kill.STALE_S),
                    'FAKE_GATES': str(self.gates), 'FAKE_HOLD_MARK': str(self.marks),
                    'FAKE_STARTS': str(self.starts_file),
                    'FAKE_PR_STATE': str(base / 'prs.json')}),
                mock.patch.object(common, 'LOCK_STALE_S', kill.STALE_S)):  # of this process
            patcher.start()
            self.addCleanup(patcher.stop)

    # the kills ----------------------------------------------------------------------------------

    def starts(self):
        """The kind of each start of the runner."""
        return self.starts_file.read_text().splitlines() if self.starts_file.exists() else []

    @contextlib.contextmanager
    def held(self, point):
        """A conductor that starts in this block waits at the point."""
        self.entry = str(self.holder)
        with mock.patch.dict(os.environ, {'FAKE_HOLD_AT': point}):
            yield
        self.entry = None  # the next one is the real `autopilot.py`

    def kill_at(self, point):
        """Kill the conductor that waits at the point."""
        self.wait_for((self.marks / point).exists, f'the point {point}')
        self.kill()

    def lease(self, session):
        """The pid that holds the watch lease of the session."""
        path = self.state / 'sessions' / session / 'worker.json'
        return (common.read_json(path, {}) or {}).get('pid')

    def follows(self, field):
        """Wait until the live conductor watches the session of this field; the session."""
        session = self.wait_for(lambda: self.story()[field], field)
        self.wait_for(lambda: self.lease(session) == self.procs[-1].pid, f'lease of {session}')
        return session

    def asked(self):
        return self.flow_questions(question=simpleexplain.QUESTION)

    def sessions(self):
        return [s['kind'] for s in flows.flow_sessions(self.flow)]

    def creates(self):
        return [call for call in self.gh() if call[:2] == ['pr', 'create']]

    def notes(self, start):
        """The notes of the conductor in the flow log that start with this text."""
        return [e for e in common.read_jsonl(common.flow_dir(self.flow) / 'decisions.jsonl')
                if e.get('kind') == 'note' and (e.get('text') or '').startswith(start)]

    # --------------------------------------------------------------------------------------------

    def test_a_kill_in_each_stage_starts_nothing_twice(self):
        # plan: the session started, and the record does not have it
        with self.held('plan_session'):
            conductlaunch.start(self.flow, 'flow-kind')
        self.kill_at('plan_session')
        self.assertEqual((self.sessions(), self.story()['plan_session']), (['plan'], None))
        self.restart()
        # plan: the planner works
        plan = self.follows('plan_session')
        self.wait_for(self.starts, 'start of the planner')
        self.kill()
        self.assertEqual(self.story()['stage'], 'plan')
        with self.held('question'):
            self.restart()
        self.assertEqual(self.follows('plan_session'), plan)
        self.assertEqual((self.sessions(), self.starts()), (['plan'], ['plan']))
        # explain: the question is in the queue, and the record does not have it
        (self.gates / 'plan').touch()
        self.kill_at('question')
        [q] = self.asked()
        self.assertEqual((self.story()['stage'], self.story()['question']), ('explain', None))
        self.restart()
        self.wait_for(lambda: self.notes(f"asked the implement question {q['qid']}"),
                      'question in the record')
        # decide: the question waits for the user
        self.kill()
        self.assertEqual((self.story()['stage'], self.story()['question']), ('decide', q['qid']))
        with self.held('run_session'):
            self.restart()
        self.passes()
        self.assertEqual([found['qid'] for found in self.asked()], [q['qid']])
        self.assertEqual((self.sessions(), self.story()['stage']), (['plan'], 'decide'))
        # run: the run started, and the record does not have it
        questions.answer(q['qid'], choice=1)
        self.kill_at('run_session')
        self.assertEqual((self.sessions(), self.story()['run_session']), (['plan', 'run'], None))
        self.restart()
        # run: the runner works
        run = self.follows('run_session')
        self.wait_for(lambda: len(self.starts()) == 2, 'start of the run')
        self.kill()
        self.assertEqual(self.story()['stage'], 'run')
        with self.held('opened'):
            self.restart()
        self.assertEqual(self.follows('run_session'), run)
        self.assertEqual((self.sessions(), self.starts()), (['plan', 'run'], ['plan', 'run']))
        # publish: the host has the request, and flow.json does not
        (self.gates / 'run').touch()
        self.kill_at('opened')
        self.assertEqual((len(self.creates()), flows.load_flow(self.flow).get('publish')),
                         (1, None))
        with self.held('recorded'):
            self.restart()
        # publish: flow.json has the request, and the flow is not closed
        self.kill_at('recorded')
        info = flows.load_flow(self.flow)
        self.assertEqual((info['publish']['session'], self.story()['stage']), (run, 'publish'))
        self.assertNotEqual(info['state'], flows.DONE)
        self.restart()
        self.assertEqual(self.ended()['conductor'], 'done', self.output())
        self.assertEqual(len(self.procs), 9)  # one start and eight restarts
        self.assert_once(plan, q, run)

    def assert_once(self, plan, q, run):
        """One plan session, one question, one run and one publish, and the end of the flow."""
        info, story = flows.load_flow(self.flow), self.story()
        self.assertEqual((info['state'], self.record()['state'], len(self.done_notes())),
                         ('done', 'done', 1))
        self.assertEqual((story['plan_session'], story['question'], story['run_session']),
                         (plan, q['qid'], run))
        self.assertEqual((self.sessions(), self.starts(), len(self.runs())),
                         (['plan', 'run'], ['plan', 'run'], 1))
        self.assertEqual([found['qid'] for found in flows.flow_questions(self.flow)], [q['qid']])
        self.assertEqual((story['revisions'], simpleexplain.explain_path(self.flow, 2).exists()),
                         (0, False))
        # one request, and one result line of a publish in the log of the run
        self.assertEqual((len(self.creates()), info['publish']['session']), (1, run))
        [line] = [e for e in common.read_jsonl(self.state / 'sessions' / run / 'decisions.jsonl')
                  if 'published' in e]
        self.assertEqual(line['published'], {'pr': info['publish']['pr'], 'pushed': True,
                                             'skipped': None})
        self.assertEqual(self.remote_sha(BRANCH), git(self.repo, 'rev-parse', BRANCH))
        self.assertEqual(git(self.repo, 'log', '--format=%s', f'{self.branch}..{BRANCH}'
                             ).count('feat: add the cache'), 1)
        for text in (f"asked the implement question {q['qid']}",
                     f'the conductor started the plan session {plan}',
                     f'the conductor started the run {run} of the flow'):
            with self.subTest(note=text):
                self.assertEqual(len(self.notes(text)), 1)
        self.assertFalse(self.mark.exists(), 'no decision CLI starts')
        self.assertEqual(conductwatch.check_flow(self.flow)[0], conductwatch.SKIP)
        self.assertIn(self.record()['state'], conductrec.FINAL)


if __name__ == '__main__':
    unittest.main()
