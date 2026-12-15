"""conductstory: the story stages of the conductor (Story 11).

The classes start no process. They call `conductstory.advance` in this process over the fixture of
test_autopilot_conductor: a complex flow, a conductor object and `design start` as a fake that
queues the stories of the epic. The epic has three stories: A (1), B (2, needs A) and C (3).
`steps.open_step`, `plancmd.start_plan` and `runcmd.start_run` are fakes that write the session
folders by hand, as the real ones do through the supervisor. A plan session that shows a prompt is
a `Supervisor` object with a fake runner. `wake.deliver` refuses each call. `Scenario` is the
scenario of "Done when" of Story 11 from end to end.
"""
import contextlib
import io
import os
from pathlib import Path
import re
import subprocess
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)
from autopilot_driver import (  # noqa: E402
    common, conductrec, conductstory, control, flows, journal, plancmd, questions, runcmd,
    steps, timing)
import test_autopilot_conductor as conductor_tests  # noqa: E402  (no test runs twice)
from test_autopilot_conductor_prompt import Killed  # noqa: E402
from test_autopilot_design import COMPLETE  # noqa: E402

EPIC = conductor_tests.EPIC
# A (1) and C (3) have no dependency; B (2) needs A
STORIES = re.sub(r'### Story 1 .*?(?=## 5\.)', '''### Story 1 — Crawler catalog
**Depends on:** none

- **Done when:** the crawler reads its channels from the database.

### Story 2 — Digest setups
**Depends on:** 1

- **Done when:** the seeded setup holds every current source.

### Story 3 — User service
**Depends on:** none

- **Done when:** one login gives one user.

''', COMPLETE, flags=re.S)
PLAN_REL = 'docs/plans/20261210-story.md'
PLAN_TEXT = '# Plan: Catalog\n\n### Task 1: one\n\n- [ ] a\n\n### Task 2: two\n\n- [ ] b\n'
NO_TASKS = '# Notes\n\nno tasks here\n'


class StoryCase(conductor_tests.ConductCase):
    """The flow after `design start`: three queued stories, fake starts of the story stages."""

    def setUp(self):
        super().setUp()
        self.opens, self.plans, self.runs, self.stops = [], [], [], []
        self.open_error = None
        self.sups = {}
        # a fake session has the pid of this process: a real stop would kill the test
        for target, name, value in ((steps, 'open_step', self.fake_open),
                                    (plancmd, 'start_plan', self.fake_plan),
                                    (runcmd, 'start_run', self.fake_run),
                                    (control, 'stop_session', self.fake_stop)):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.epic(STORIES)
        self.fake_start(self.flow, EPIC, str(self.repo))
        self.started.clear()
        self.count = 0

    # the fakes of the starts --------------------------------------------------------------------

    def new_id(self, kind, sid):
        self.count += 1
        return f'20261210-12{self.count:02d}00-{kind}-s{sid}n{self.count}'

    def session(self, name, kind, sid, repo, **meta):
        sdir = self.state / 'sessions' / name
        (sdir / 'inbox').mkdir(parents=True)
        common.write_json(sdir / 'session.json', {
            'kind': kind, 'target': f'story {sid}', 'repo': str(repo), 'argv': ['ralphex'],
            'flow': self.flow, 'step': sid, 'queue_prompts': True,
            'policy': timing.load_policy(), 'created': common.now(), **meta})
        common.write_json(sdir / 'state.json', {'status': 'running', 'pid': os.getpid(),
                                                'seq': 0, 'events': []})
        return name

    def fake_open(self, flow, sid):
        """`design worktree`: the story goes to planning and gets a worktree folder."""
        self.opens.append(sid)
        if self.open_error:
            raise self.open_error
        wt = Path(self.tmp.name) / 'wt' / sid
        wt.mkdir(parents=True, exist_ok=True)
        flows.set_step(flow, sid, 'planning', reason='design worktree: the story starts')
        flows.record_step(flow, sid, worktree=str(wt), branch=f'story/{sid}')
        return {'flow': flow, 'step': sid, 'worktree': str(wt), 'reused': False}

    def fake_plan(self, flow, sid, cli_args=(), max_restarts=2, report=False, desc=None,
                  no_context=False, block=''):
        """`plancmd.start_plan`: a plan session of the story in the folder of the call."""
        self.assertFalse(report)
        name = self.session(self.new_id('plan', sid), 'plan', sid, os.getcwd())
        self.plans.append((sid, name, Path.cwd().resolve()))
        return name

    def fake_run(self, flow, sid, plan, cli_args=(), max_restarts=5):
        """`runcmd.start_run`: a run session, and the story `running` with it."""
        name = self.session(self.new_id('run', sid), 'run', sid, os.getcwd(), target=plan)
        self.runs.append((sid, plan, Path.cwd().resolve()))
        flows.set_step(flow, sid, 'running', plan=plan, session=name)
        return {'session': name, 'step': sid}

    def fake_stop(self, sdir, after_task=False, cancel=False, by='user', reason=None):
        """`control.stop_session`: the session ends `stopped`; the call is recorded."""
        self.stops.append(Path(sdir).name)
        st = common.read_json(Path(sdir) / 'state.json')
        # the real stop kills the runner child that it reads
        common.write_json(Path(sdir) / 'state.json',
                          dict(st, status='stopped', child_pid=None, child_token=None))
        return {'ok': True, 'session': Path(sdir).name, 'status': 'stopped'}

    # helpers ------------------------------------------------------------------------------------

    def advance(self):
        info = flows.load_flow(self.flow)
        return conductstory.advance(self.conductor, self.record(), info)

    def story(self, sid):
        return conductrec.story(self.record(), sid)

    def states(self):
        return {sid: s.get('state') for sid, s in flows.load_flow(self.flow)['steps'].items()}

    def worktree(self, sid):
        return Path(flows.load_flow(self.flow)['steps'][sid]['worktree'])

    def end(self, name, status='done', **fields):
        sdir = self.state / 'sessions' / name
        st = common.read_json(sdir / 'state.json')
        st.update(status=status, waiting=None, **fields)
        common.write_json(sdir / 'state.json', st)

    def end_plan(self, sid, text=PLAN_TEXT, rel=PLAN_REL):
        """The plan session of story sid writes its plan file and ends done."""
        path = self.worktree(sid) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
        self.end(self.story(sid)['plan_session'], plan_file=rel)

    def resume(self, old, kind):
        """`AP resume` of old: a new session with `restore_from`."""
        meta = common.read_json(self.state / 'sessions' / old / 'session.json')
        name = self.new_id(kind, meta['step'])
        self.session(name, kind, meta['step'], meta['repo'], restore_from=old)
        return name

    def to_run(self, sid='1'):
        """Advance story sid (and the others) to the start of its run."""
        self.advance()  # the worktrees
        self.advance()  # the plan sessions
        self.end_plan(sid)
        self.advance()  # the plan check
        self.advance()  # the run
        return self.story(sid)['run_session']

    def story_asks(self):
        return [q for q in flows.flow_questions(self.flow) if q.get('from') == 'driver'
                and q.get('decision') == conductstory.ASK_KEY and ' story ' in q['question']]

    def answer(self, q, option):
        questions.answer(q['qid'], choice=q['options'].index(option) + 1)


class Restarts(StoryCase):
    """A kill between a start and the record write starts nothing twice."""

    def test_an_open_run_journal_is_finished_before_the_run_is_adopted(self):
        run = self.to_run('1')
        conductrec.update_story(self.flow, '1', run_session=None)  # a kill before the record
        path = journal.ops_dir(flow=self.flow) / 'run-step-1.json'
        common.write_json(path, {'kind': 'run-step', 'key': '1', 'started': 1, 'done': {}})
        calls = []

        def finish(flow, sid, plan, cli_args=(), max_restarts=5):
            calls.append(sid)
            path.unlink()  # `run --step` finishes its journal and names the same run
            return {'session': run, 'step': sid, 'resumed': True}
        with mock.patch.object(runcmd, 'start_run', finish):
            self.advance()
        self.assertEqual((calls, path.exists(), self.story('1')['run_session']),
                         (['1'], False, run))

    def requeue_old_plan(self, state, **meta):
        """Story 1 is queued again while its old plan session has this state.json."""
        self.advance()  # the worktrees
        self.advance()  # the plan sessions
        old = self.story('1')['plan_session']
        sdir = self.state / 'sessions' / old
        common.write_json(sdir / 'state.json', dict(state, seq=0, events=[]))
        if meta:
            common.write_json(sdir / 'session.json',
                              dict(common.read_json(sdir / 'session.json'), **meta))
        flows.set_step(self.flow, '1', 'queued', reason='a retry of the user')
        return old, sdir

    def test_a_stopped_session_whose_runner_was_never_recorded_is_not_superseded(self):
        dead = subprocess.Popen([sys.executable, '-c', 'pass'])
        dead.wait()
        # an earlier stop ended the session and kept `spawning`: `unfinished` skips it
        old, _ = self.requeue_old_plan({'status': 'stopped', 'pid': dead.pid, 'spawning': True,
                                        'child_pid': None})
        with mock.patch.object(control, 'refuse_unrecorded_runner',
                               side_effect=flows.FlowError('a runner runs')) as refuse:
            self.advance()
        refuse.assert_called_once()
        self.assertEqual((self.stops, self.story('1')['plan_session']), ([], old))
        self.advance()  # no such runner now
        self.assertIsNone(self.story('1')['plan_session'])


class Questions(StoryCase):
    """A refused start or a plan that the runner cannot use: one driver question of the story."""

    def test_a_resume_with_no_answer_cancels_the_question_of_a_failed_plan_session(self):
        self.advance()
        self.advance()
        old = self.story('1')['plan_session']
        self.end(old, status='failed')
        self.advance()
        [q] = self.story_asks()
        new = self.resume(old, 'plan')
        self.advance()
        [q] = self.story_asks()
        self.assertEqual(q['state'], 'cancelled')
        self.advance()
        story = self.story('1')
        self.assertEqual((story['plan_session'], story['ask']), (new, None))
        self.assertEqual([sid for sid, _, _ in self.plans], ['1', '3'])  # no second plan

    def test_stop_the_flow_runs_the_stop_path(self):
        self.open_error = flows.FlowError('the epic branch epic/digest is gone')
        self.advance()
        [q, _] = self.story_asks()
        self.answer(q, 'Stop the flow')
        out = self.advance()
        self.assertEqual(out['conductor'], 'stopped')
        self.assertEqual(self.record()['state'], 'stopped')
        self.assertIn(flows.load_flow(self.flow)['state'], flows.STOP_STATES)

    def test_a_refused_plan_start_asks_once(self):
        self.advance()

        def refuse(*args, **kwargs):
            common.die('the flow is stopping')
        with mock.patch.object(plancmd, 'start_plan', refuse), \
                contextlib.redirect_stdout(io.StringIO()):
            self.advance()
            self.advance()
        texts = sorted(q['question'] for q in self.story_asks())
        self.assertEqual(texts, [
            f'The conductor of flow {self.flow} could not start the plan session of story '
            f'{sid}. Stop the flow, or try again?' for sid in ('1', '3')])
        [entry] = self.flow_entries(
            kind='note', text='the conductor could not start the plan session of story 1')
        self.assertEqual(entry['reason'], 'the flow is stopping')


if __name__ == '__main__':
    unittest.main()
