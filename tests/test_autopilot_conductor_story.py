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
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)
from autopilot_driver import (  # noqa: E402
    answers, common, conductend, conductfail, conductheal, conductprompt, conductrec, conductstory, control,
    decide, flows, flowtext, flowwatch, guard, handoff, journal, plancmd, questions, recover, runcmd,
    sessions, steps, supervisor, timing, waiting, wake, watchdogjob)
import test_autopilot_conductor as conductor_tests  # noqa: E402  (no test runs twice)
from test_autopilot_conductor_prompt import FakeProc, Killed  # noqa: E402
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


def link(path, target, case):
    """A symbolic link at path; the test is skipped where the host allows none (Windows)."""
    try:
        path.symlink_to(target)
    except (OSError, NotImplementedError):
        case.skipTest('no symbolic links here')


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


class Stages(StoryCase):
    """From the ready stories to the end of their runs, one stage for each pass."""

    def test_the_first_pass_opens_the_ready_stories_only(self):
        self.assertIsNone(self.advance())
        self.assertEqual(self.opens, ['1', '3'])
        self.assertEqual(self.states(), {'1': 'planning', '2': 'queued', '3': 'planning'})
        stories = self.record()['stories']
        self.assertEqual(sorted(stories), ['1', '3'])
        self.assertEqual({sid: s['stage'] for sid, s in stories.items()},
                         {'1': 'plan', '3': 'plan'})
        self.assertEqual(self.plans, [])

    def test_each_stage_records_its_step(self):
        self.advance()
        self.advance()
        self.assertEqual([(sid, wt) for sid, _, wt in self.plans],
                         [('1', self.worktree('1').resolve()), ('3', self.worktree('3').resolve())])
        a = self.story('1')
        self.assertEqual((a['stage'], a['plan_session']), ('plan', self.plans[0][1]))
        self.assertIsNone(self.advance())  # the plan sessions run: nothing changes
        self.assertEqual(len(self.plans), 2)
        self.end_plan('1')
        self.advance()
        a = self.story('1')
        self.assertEqual((a['stage'], a['plan_file']), ('run', PLAN_REL))
        self.assertEqual(self.story('3')['stage'], 'plan')
        self.advance()
        [(sid, plan, wt)] = self.runs
        self.assertEqual((sid, plan, wt), ('1', PLAN_REL, self.worktree('1').resolve()))
        run = self.story('1')['run_session']
        self.assertEqual(self.states()['1'], 'running')
        self.advance()
        self.assertEqual(self.story('1')['stage'], 'run')
        self.end(run)
        self.advance()
        self.assertEqual(self.story('1')['stage'], 'ran')
        self.assertEqual(self.states()['1'], 'running')  # the merge is Story 12
        self.advance()
        self.assertEqual((len(self.plans), len(self.runs)), (2, 1))
        notes = [e['text'] for e in self.flow_entries(kind='note', by='autopilot')]
        self.assertIn(f'the run {run} of story 1 is done: the story waits for its merge', notes)

    def test_b_starts_after_a_is_done_and_a_ends(self):
        run = self.to_run('1')
        self.end(run)
        self.advance()
        self.assertNotIn('2', self.record()['stories'])
        self.set_done(self.flow, '1')  # `design merge` (Story 12)
        self.advance()
        self.assertEqual(self.story('1')['stage'], 'ended')
        self.assertEqual(self.opens, ['1', '3', '2'])
        self.assertEqual((self.story('2')['stage'], self.states()['2']), ('plan', 'planning'))

    def test_a_failed_story_ends_its_stages_and_blocks_b(self):
        self.advance()
        flows.set_step(self.flow, '1', 'failed', reason='by hand')
        self.advance()
        self.assertEqual(self.story('1')['stage'], 'ended')
        self.assertEqual(self.states()['2'], 'blocked')
        self.assertNotIn('2', self.record()['stories'])
        self.assertEqual([sid for sid, _, _ in self.plans], ['3'])

    def test_a_quiet_flow_starts_nothing(self):
        self.edit_flow_json(self.flow, state='stopping')
        self.assertIsNone(self.advance())
        self.assertEqual((self.opens, self.record()['stories']), ([], {}))

    def test_wake_deliver_is_never_called(self):
        deliver = mock.Mock()  # a mock that records: a caught error would hide a call
        with mock.patch.object(wake, 'deliver', deliver):
            run = self.to_run('1')
            self.end(run, status='stopped')
            self.advance()  # a driver question of the story
            self.assertEqual(len(self.story_asks()), 1)
            self.end(run)
            self.answer(self.story_asks()[0], conductstory.RESUMED)
            self.advance()
            self.advance()
        self.assertEqual(self.story('1')['stage'], 'ran')
        deliver.assert_not_called()

    def test_a_story_queued_again_starts_with_a_new_plan_session(self):
        run = self.to_run('1')
        old = self.story('1')['plan_session']
        self.end(run)
        self.advance()
        flows.set_step(self.flow, '1', 'failed', reason='by hand')
        self.advance()
        self.assertEqual(self.story('1')['stage'], 'ended')
        flows.set_step(self.flow, '1', 'queued', reason='a retry of the user')
        self.advance()  # the worktree
        story = self.story('1')
        self.assertEqual((story['stage'], story['superseded'], story['run_session'],
                          story['plan_file']), ('plan', [old], None, None))
        self.assertEqual(self.opens.count('1'), 2)
        self.assertEqual(len(self.flow_entries(kind='note',
                                               text='the conductor starts story 1 again')), 1)
        self.advance()  # the old done plan session is superseded: a new one starts
        self.assertEqual([sid for sid, _, _ in self.plans].count('1'), 2)
        self.assertNotEqual(self.story('1')['plan_session'], old)
        self.assertEqual(self.story('1')['stage'], 'plan')

    def test_a_story_queued_again_from_planning_starts_with_a_new_plan_session(self):
        self.advance()  # the worktrees
        self.advance()  # the plan sessions
        old = self.story('1')['plan_session']
        flows.set_step(self.flow, '1', 'queued', reason='a retry of the user')
        self.advance()
        story = self.story('1')
        self.assertEqual((story['stage'], story['superseded'], story['plan_session']),
                         ('plan', [old], None))
        self.assertEqual(self.opens.count('1'), 2)
        self.advance()  # a new plan session, not the run of the old plan
        self.assertEqual([sid for sid, _, _ in self.plans].count('1'), 2)
        self.assertNotEqual(self.story('1')['plan_session'], old)
        self.assertEqual(self.runs, [])
        self.assertEqual(self.stops, [old])  # the launcher refuses a second active planner

    def test_a_story_queued_again_with_no_pass_in_its_end_state_starts_again(self):
        run = self.to_run('1')
        old = self.story('1')['plan_session']
        self.end(run)
        flows.set_step(self.flow, '1', 'failed', reason='by hand')
        flows.set_step(self.flow, '1', 'queued', reason='a retry of the user')
        self.advance()  # no pass saw `failed`: the record is in `run`
        story = self.story('1')
        self.assertEqual((story['stage'], story['superseded'], story['run_session']),
                         ('plan', [old], None))
        self.assertEqual(len(self.flow_entries(kind='note',
                                               text='the conductor starts story 1 again')), 1)
        self.assertEqual(len(self.runs), 1)


class Restarts(StoryCase):
    """A kill between a start and the record write starts nothing twice."""

    def test_an_ended_old_plan_session_is_not_stopped_when_the_story_is_queued_again(self):
        run = self.to_run('1')
        self.end(run)
        self.advance()
        flows.set_step(self.flow, '1', 'failed', reason='by hand')
        self.advance()
        flows.set_step(self.flow, '1', 'queued', reason='a retry of the user')
        self.advance()
        self.assertEqual(self.stops, [])

    def test_a_plan_session_that_no_supervisor_registered_gets_its_supervisor(self):
        self.advance()  # the worktrees
        orphan = self.session(self.new_id('plan', '1'), 'plan', '1', self.worktree('1'))
        common.write_json(self.state / 'sessions' / orphan / 'state.json',
                          {'status': 'starting', 'seq': 0, 'events': []})  # a kill: no pid
        launches = []

        def launch(sid, kind, target, cli_args, max_restarts, flow=None, extra=None,
                   prompt=None):
            launches.append((sid, kind, Path.cwd().resolve()))
            common.write_json(self.state / 'sessions' / sid / 'state.json',
                              {'status': 'running', 'pid': os.getpid(), 'seq': 0, 'events': []})
        with mock.patch.object(sessions, 'launch_reserved', launch):
            self.advance()
            self.advance()
        self.assertEqual(launches, [(orphan, 'plan', self.worktree('1').resolve())])
        self.assertEqual(self.story('1')['plan_session'], orphan)
        self.assertEqual([sid for sid, _, _ in self.plans], ['3'])  # no second plan of story 1

    def test_a_plan_file_outside_the_worktree_never_runs(self):
        self.advance()
        self.advance()
        outside = Path(self.tmp.name) / 'outside.md'
        outside.write_text(PLAN_TEXT, encoding='utf-8')
        self.end(self.story('1')['plan_session'], plan_file=str(outside))
        self.advance()
        self.assertEqual((self.story('1')['stage'], self.runs), ('plan', []))
        [entry] = self.flow_entries(kind='note', text='the plan of story 1 fails plan check')
        self.assertEqual(entry['reason'], 'plan check: no plan file')
        self.assertEqual(len(self.story_asks()), 1)

    def test_a_plan_file_with_dots_that_leaves_the_worktree_is_refused(self):
        self.assertIsNone(conductheal.inside(self.tmp.name, '../outside.md'))
        self.assertIsNone(conductheal.inside(self.tmp.name, '/etc/passwd'))
        self.assertEqual(conductheal.inside(self.tmp.name, 'docs/../docs/plans/a.md'),
                         'docs/plans/a.md')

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

    def test_a_link_loop_in_the_plan_path_is_refused(self):
        wt = Path(self.tmp.name) / 'loop'
        wt.mkdir()
        link(wt / 'a', wt / 'b', self)
        link(wt / 'b', wt / 'a', self)
        self.assertIsNone(conductheal.inside(wt, 'a/plan.md'))

    def test_an_open_journal_of_a_replacement_run_is_finished_for_the_recorded_run(self):
        run = self.to_run('1')
        replacement = self.new_id('run', '1')
        common.write_json(self.state / 'sessions' / run / 'state.json', {
            'status': 'failed', 'seq': 0, 'events': []})
        path = journal.ops_dir(flow=self.flow) / 'run-step-1.json'
        common.write_json(path, {'kind': 'run-step', 'key': '1', 'started': 1, 'done': {},
                                 'data': {'cli_args': [conductfail.NO_REVIEW]}})
        calls = []

        def finish(flow, sid, plan, cli_args=(), max_restarts=5):
            calls.append(list(cli_args))
            path.unlink()
            self.session(replacement, 'run', sid, os.getcwd(), target=plan)
            return {'session': replacement, 'step': sid, 'resumed': True}
        with mock.patch.object(runcmd, 'start_run', finish):
            self.advance()
        story = self.story('1')
        self.assertEqual((calls, story['run_session'], story['limit_rule']),
                         ([[conductfail.NO_REVIEW]], replacement, replacement))

    def test_a_plan_path_that_left_the_worktree_since_the_check_starts_no_run(self):
        self.advance()
        self.advance()
        self.end_plan('1')
        self.advance()  # the plan check
        outside = Path(self.tmp.name) / 'elsewhere'
        outside.mkdir()
        wt = self.worktree('1')
        (wt / 'docs/plans').rename(wt / 'docs/old')
        link(wt / 'docs/plans', outside, self)  # the saved path now leaves the worktree
        self.advance()
        self.assertEqual((self.runs, len(self.story_asks())), ([], 1))

    def test_a_plan_session_that_the_record_never_named_is_stopped_when_the_story_is_queued_again(
            self):
        self.advance()  # the worktrees
        self.advance()  # the plan sessions
        old = self.story('1')['plan_session']
        conductrec.update_story(self.flow, '1', plan_session=None)  # a kill before the record
        flows.set_step(self.flow, '1', 'queued', reason='a retry of the user')
        self.advance()
        self.assertEqual(self.stops, [old])
        self.assertIn(old, self.story('1')['superseded'])
        self.advance()
        self.assertNotEqual(self.story('1')['plan_session'], old)  # a new planner, not the old

    def test_an_open_run_journal_of_a_story_queued_again_is_ended_with_its_run(self):
        run = self.to_run('1')
        conductrec.update_story(self.flow, '1', run_session=None)  # a kill before the record
        path = journal.ops_dir(flow=self.flow) / 'run-step-1.json'
        common.write_json(path, {'kind': 'run-step', 'key': '1', 'started': 1,
                                 'params': {'plan': PLAN_REL}, 'data': {},
                                 'done': {'reserve': {'data': {'session': run}}}})
        flows.set_step(self.flow, '1', 'failed', reason='the run failed')
        flows.set_step(self.flow, '1', 'queued', reason='a retry of the user')
        self.advance()
        self.assertIn(run, self.stops)
        self.assertFalse(path.exists())  # the new plan never takes the old run back

    def test_a_plan_file_that_nobody_can_read_asks_one_question_and_the_conductor_goes_on(self):
        self.advance()
        self.advance()
        self.end_plan('1')
        with mock.patch.object(conductstory.plancheck, 'check_plan',
                               side_effect=PermissionError('denied')):
            self.advance()
        self.assertEqual((self.story('1')['stage'], len(self.story_asks())), ('plan', 1))

    def test_an_open_journal_with_a_session_finishes_with_its_own_plan_after_a_path_change(self):
        run = self.to_run('1')
        conductrec.update_story(self.flow, '1', run_session=None)
        path = journal.ops_dir(flow=self.flow) / 'run-step-1.json'
        common.write_json(path, {'kind': 'run-step', 'key': '1', 'started': 1,
                                 'params': {'plan': PLAN_REL}, 'data': {},
                                 'done': {'launch': {'data': {}}}})
        outside = Path(self.tmp.name) / 'elsewhere'
        outside.mkdir()
        wt = self.worktree('1')
        (wt / 'docs/plans').rename(wt / 'docs/old')
        link(wt / 'docs/plans', outside, self)  # the saved path now leaves the worktree
        calls = []

        def finish(flow, sid, plan, cli_args=(), max_restarts=5):
            calls.append(plan)
            path.unlink()
            return {'session': run, 'step': sid, 'resumed': True}
        with mock.patch.object(runcmd, 'start_run', finish):
            self.advance()
        self.assertEqual((calls, self.story('1')['run_session'], self.story_asks()),
                         ([PLAN_REL], run, []))

    def test_a_run_that_no_record_names_and_no_journal_holds_is_stopped_when_requeued(self):
        run = self.to_run('1')
        conductrec.update_story(self.flow, '1', run_session=None)  # a kill after the journal ended
        flows.set_step(self.flow, '1', 'failed', reason='by hand')
        flows.set_step(self.flow, '1', 'queued', reason='a retry of the user')
        self.advance()
        self.assertIn(run, self.stops)
        self.assertIsNone(self.story('1')['run_session'])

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

    def test_a_session_that_a_supervisor_may_still_register_is_not_replaced_yet(self):
        old, sdir = self.requeue_old_plan({'status': 'starting'})  # no pid yet, started now
        self.advance()
        self.assertEqual((self.stops, self.story('1')['plan_session']), ([], old))
        meta = common.read_json(sdir / 'session.json')
        common.write_json(sdir / 'session.json',
                          dict(meta, created=common.now() - sessions.REGISTER_WAIT_S - 1))
        self.advance()  # the wait is over: the stop leaves its mark for a late supervisor
        self.assertEqual(self.stops, [old])
        self.assertEqual([common.read_json(p) for p in (sdir / 'inbox').iterdir()],
                         [{'stop': True}])
        self.assertIsNone(self.story('1')['plan_session'])

    def test_a_runner_that_outlives_its_supervisor_is_stopped_when_requeued(self):
        child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        dead = subprocess.Popen([sys.executable, '-c', 'pass'])
        dead.wait()
        old, _ = self.requeue_old_plan({'status': 'running', 'pid': dead.pid,
                                        'child_pid': child.pid})
        self.advance()
        self.assertEqual(self.stops, [old])

    def test_a_run_whose_supervisor_died_but_whose_runner_lives_is_stopped_when_requeued(self):
        child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        dead = subprocess.Popen([sys.executable, '-c', 'pass'])
        dead.wait()
        run = self.to_run('1')
        self.end(run, status='running', pid=dead.pid, child_pid=child.pid)
        conductrec.update_story(self.flow, '1', run_session=None)  # a kill before the record
        flows.set_step(self.flow, '1', 'failed', reason='by hand')
        flows.set_step(self.flow, '1', 'queued', reason='a retry of the user')
        self.advance()
        self.assertIn(run, self.stops)

    def test_a_session_that_a_dead_supervisor_left_while_it_started_a_runner_is_not_stopped(self):
        dead = subprocess.Popen([sys.executable, '-c', 'pass'])
        dead.wait()
        old, _ = self.requeue_old_plan({'status': 'running', 'pid': dead.pid, 'spawning': True,
                                        'child_pid': None})
        with mock.patch.object(control, 'refuse_unrecorded_runner',
                               side_effect=flows.FlowError('a runner runs')) as refuse:
            self.advance()
        refuse.assert_called_once()
        self.assertEqual((self.stops, self.story('1')['plan_session']), ([], old))
        self.advance()  # no such runner now: the stop goes on
        self.assertEqual(self.stops, [old])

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

    def test_a_supervisor_that_dies_during_the_stop_leaves_no_confirmed_stop(self):
        dead = subprocess.Popen([sys.executable, '-c', 'pass'])
        dead.wait()
        old, sdir = self.requeue_old_plan({'status': 'running', 'pid': os.getpid(),
                                           'child_pid': None})

        def die_while_it_spawns(folder, **kwargs):
            self.fake_stop(folder, **kwargs)
            st = common.read_json(Path(folder) / 'state.json')
            common.write_json(Path(folder) / 'state.json',
                              dict(st, pid=dead.pid, spawning=True))
        with mock.patch.object(control, 'stop_session', side_effect=die_while_it_spawns), \
                mock.patch.object(control, 'refuse_unrecorded_runner',
                                  side_effect=flows.FlowError('a runner runs')):
            self.advance()
        self.assertEqual((self.stops, self.story('1')['plan_session']), ([old], old))

    def test_a_session_that_replaces_the_old_one_during_the_stop_is_checked_too(self):
        child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        old, _ = self.requeue_old_plan({'status': 'running', 'pid': os.getpid(),
                                        'child_pid': None})
        newer = self.session(self.new_id('plan', '1'), 'plan', '1', self.worktree('1'),
                             restore_from=old)

        def switch(folder, **kwargs):
            self.fake_stop(folder, **kwargs)  # the stop of the old session ended it
            self.end(newer, child_pid=child.pid)  # the replacement runs a child
            return {'ok': True, 'session': newer, 'status': 'stopped'}
        with mock.patch.object(control, 'stop_session', side_effect=switch), \
                mock.patch.object(guard, 'newest', side_effect=lambda name, *a: name):
            self.advance()
        self.assertEqual(self.story('1')['plan_session'], old)  # no confirmed stop

    def test_a_runner_that_the_supervisor_saves_during_the_stop_leaves_no_confirmed_stop(self):
        child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        old, _ = self.requeue_old_plan({'status': 'running', 'pid': os.getpid(),
                                        'child_pid': None})

        def save_the_child(folder, **kwargs):
            self.fake_stop(folder, **kwargs)  # the stop read no child pid: it killed nothing
            st = common.read_json(Path(folder) / 'state.json')
            common.write_json(Path(folder) / 'state.json',
                              dict(st, child_pid=child.pid, spawning=False))
        with mock.patch.object(control, 'stop_session', side_effect=save_the_child):
            self.advance()
        self.assertEqual((self.stops, self.story('1')['plan_session']), ([old], old))

    def test_a_run_that_registers_after_the_scan_keeps_its_journal_and_is_stopped_next(self):
        self.to_run('1')
        conductrec.update_story(self.flow, '1', run_session=None)
        flows.set_step(self.flow, '1', 'failed', reason='by hand')
        flows.set_step(self.flow, '1', 'queued', reason='a retry of the user')
        late = self.session(self.new_id('run', '1'), 'run', '1', self.worktree('1'))
        path = journal.ops_dir(flow=self.flow) / 'run-step-1.json'
        common.write_json(path, {'kind': 'run-step', 'key': '1', 'started': 1, 'params': {},
                                 'data': {}, 'done': {'reserve': {'data': {'session': late}}}})
        scans = [[]]  # the scan came before the launch registered: it found no run
        with mock.patch.object(conductheal, 'old_runs', side_effect=lambda *a: scans[0]):
            self.advance()
        self.assertTrue(path.exists())  # the journal stays: it names a live run
        self.assertNotIn(late, self.stops)
        self.advance()  # the next pass finds the run through the journal and stops it
        self.assertIn(late, self.stops)

    def test_a_stopped_run_whose_runner_was_never_recorded_is_found_when_requeued(self):
        dead = subprocess.Popen([sys.executable, '-c', 'pass'])
        dead.wait()
        run = self.to_run('1')
        self.end(run, status='stopped', pid=dead.pid, spawning=True, child_pid=None)
        conductrec.update_story(self.flow, '1', run_session=None)  # a kill before the record
        flows.set_step(self.flow, '1', 'failed', reason='by hand')
        flows.set_step(self.flow, '1', 'queued', reason='a retry of the user')
        with mock.patch.object(control, 'refuse_unrecorded_runner',
                               side_effect=flows.FlowError('a runner runs')) as refuse:
            self.advance()
        refuse.assert_called()
        self.assertEqual(self.stops, [])  # the new work did not start with the old runner alive

    def test_a_plan_session_that_the_mirror_restores_is_stopped_when_requeued(self):
        self.advance()  # the worktrees
        self.advance()  # the plan sessions
        hidden = self.state / 'hidden'
        hidden.mkdir()
        extra = self.session(self.new_id('plan', '1'), 'plan', '1', self.worktree('1'))
        shutil.move(str(self.state / 'sessions' / extra), str(hidden / extra))

        def restore(flow):  # what `common.on_sessions` does for a lost session folder
            if (hidden / extra).exists():
                shutil.move(str(hidden / extra), str(self.state / 'sessions' / extra))
        flows.set_step(self.flow, '1', 'queued', reason='a retry of the user')
        with mock.patch.object(common, 'on_sessions', side_effect=restore):
            self.advance()
        self.assertIn(extra, self.stops)

    def test_the_open_question_of_a_story_queued_again_is_cancelled(self):
        self.end(self.to_run('1'), status='stopped')
        self.advance()
        self.advance()
        [q] = self.story_asks()
        flows.set_step(self.flow, '1', 'failed', reason='by hand')
        flows.set_step(self.flow, '1', 'queued', reason='a retry of the user')
        self.advance()
        self.assertIsNone(self.story('1')['ask'])
        [found] = [x for x in flows.flow_questions(self.flow) if x['qid'] == q['qid']]
        self.assertEqual(found['state'], 'cancelled')

    def test_an_old_session_that_cannot_be_stopped_keeps_its_id_for_the_next_pass(self):
        self.advance()  # the worktrees
        self.advance()  # the plan sessions
        old = self.story('1')['plan_session']
        flows.set_step(self.flow, '1', 'queued', reason='a retry of the user')
        with mock.patch.object(control, 'stop_session', side_effect=flows.FlowError('busy')):
            self.advance()
            self.advance()
        story = self.story('1')
        self.assertEqual((story['plan_session'], story['superseded']), (old, []))
        self.assertEqual(len(self.flow_entries(
            kind='note', text=f'the conductor could not stop the session {old} of story 1')), 1)
        self.advance()  # the stop works now
        self.assertEqual(self.stops, [old])
        self.assertIsNone(self.story('1')['plan_session'])

    def kill_on(self, field, value=None):
        """update_story raises Killed once, when it writes field (with value, when given)."""
        real = conductrec.update_story

        def update(flow, sid, **fields):
            if field in fields and value in (None, fields[field]) and not self.killed:
                self.killed = True
                raise Killed(field)
            return real(flow, sid, **fields)
        self.killed = False
        patcher = mock.patch.object(conductrec, 'update_story', update)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_kill_after_the_plan_start_starts_no_second_plan(self):
        self.advance()
        self.kill_on('plan_session')
        with self.assertRaises(Killed):
            self.advance()
        self.assertEqual([sid for sid, _, _ in self.plans], ['1'])
        self.assertIsNone(self.story('1')['plan_session'])
        self.advance()
        self.advance()
        self.assertEqual([sid for sid, _, _ in self.plans], ['1', '3'])
        self.assertEqual(self.story('1')['plan_session'], self.plans[0][1])

    def test_a_kill_after_the_run_start_starts_no_second_run(self):
        self.advance()
        self.advance()
        self.end_plan('1')
        self.advance()
        self.kill_on('run_session')
        with self.assertRaises(Killed):
            self.advance()
        self.assertEqual(len(self.runs), 1)
        self.advance()
        self.assertEqual(len(self.runs), 1)
        self.assertEqual(self.story('1')['run_session'],
                         flows.load_flow(self.flow)['steps']['1']['session'])

    def test_a_kill_after_the_worktree_opens_continues_with_the_plan(self):
        self.kill_on('stage', 'plan')
        with self.assertRaises(Killed):
            self.advance()
        self.assertEqual((self.opens, self.states()['1']), (['1'], 'planning'))
        self.advance()  # story 1: the open worktree; story 3: its worktree now
        self.assertEqual(self.opens, ['1', '3'])
        self.assertEqual(self.story('1')['stage'], 'plan')

    def test_a_new_conductor_object_continues_at_the_same_stage(self):
        run = self.to_run('1')
        self.conductor.leases.close()
        self.conductor = conductor_tests.conductor.Conductor(self.flow, 'watchdog')
        self.addCleanup(self.conductor.leases.close)
        self.advance()
        self.assertEqual((len(self.plans), len(self.runs)), (2, 1))
        self.assertEqual(self.story('1')['run_session'], run)


class Resumes(StoryCase):
    """A resume makes a new session with `restore_from`: the conductor follows it."""

    def test_a_resumed_plan_session_is_followed_and_recorded(self):
        self.advance()
        self.advance()
        old = self.story('1')['plan_session']
        self.end(old, status='failed')
        new = self.resume(old, 'plan')
        self.advance()
        self.assertEqual(self.story('1')['plan_session'], new)
        self.assertEqual(self.story_asks(), [])
        path = self.worktree('1') / PLAN_REL
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(PLAN_TEXT, encoding='utf-8')
        self.end(new, plan_file=PLAN_REL)
        self.advance()
        self.assertEqual(self.story('1')['stage'], 'run')
        self.assertEqual(len(self.plans), 2)  # no second plan of story 1

    def test_a_resumed_run_session_is_followed_and_recorded(self):
        old = self.to_run('1')
        self.end(old, status='failed')
        new = self.resume(old, 'run')
        self.advance()
        self.assertEqual(self.story('1')['run_session'], new)
        self.end(new)
        self.advance()
        self.assertEqual(self.story('1')['stage'], 'ran')
        self.assertEqual(len(self.runs), 1)

    def test_a_plan_session_with_a_long_limit_gets_no_question(self):
        self.advance()
        self.advance()
        sid = self.story('1')['plan_session']
        self.end(sid, status='failed', limit={'handled_by': 'agent', 'tool': 'claude'})
        self.advance()
        self.advance()
        self.assertEqual(self.story_asks(), [])
        self.assertEqual(len(self.flow_entries(kind='note', session=sid, limit=True)), 1)


class Questions(StoryCase):
    """A refused start or a plan that the runner cannot use: one driver question of the story."""

    def test_a_stopped_run_asks_and_follows_the_resume_of_the_user(self):
        run = self.to_run('1')
        self.end(run, status='stopped')
        self.advance()
        self.advance()
        [q] = self.story_asks()
        self.assertEqual(q['question'],
                         f'The run {run} of story 1 of flow {self.flow} was stopped. Resume it '
                         f'with AP resume {run}, or stop the flow?')
        self.assertEqual(q['options'], ['Stop the flow', 'I resumed the run'])
        new = self.resume(run, 'run')
        self.answer(q, 'I resumed the run')
        self.advance()
        self.advance()
        story = self.story('1')
        self.assertEqual((story['stage'], story['run_session'], story['ask']),
                         ('run', new, None))
        self.assertEqual(len(self.runs), 1)  # the conductor started no run of its own

    def test_a_resume_with_no_answer_cancels_the_question_of_a_stopped_run(self):
        run = self.to_run('1')
        self.end(run, status='stopped')
        self.advance()
        self.advance()
        [q] = self.story_asks()
        new = self.resume(run, 'run')  # the user resumes the run and does not answer
        self.assertIsNone(self.advance())
        [q] = self.story_asks()
        self.assertEqual(q['state'], 'cancelled')
        self.assertIsNone(self.story('1')['ask'])
        self.advance()
        story = self.story('1')
        self.assertEqual((story['stage'], story['run_session']), ('run', new))
        self.assertNotEqual(self.record()['state'], 'stopped')
        self.end(new)
        self.advance()
        self.assertEqual(self.story('1')['stage'], 'ran')
        self.assertEqual(len(self.runs), 1)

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

    def stopped_run_asked(self):
        """The run of story 1 ended stopped and its driver question is open: (run, question)."""
        run = self.to_run('1')
        self.end(run, status='stopped')
        self.advance()
        self.advance()
        [q] = self.story_asks()
        return run, q

    def assert_follows(self, new):
        """The conductor follows the resumed run new: no stop and no run of its own."""
        self.assertIsNone(self.advance())
        self.assertIsNone(self.story('1')['ask'])
        self.advance()
        story = self.story('1')
        self.assertEqual((story['stage'], story['run_session']), ('run', new))
        self.assertNotEqual(self.record()['state'], 'stopped')
        self.assertEqual(len(self.runs), 1)

    def test_a_kill_after_the_cancel_of_a_moot_question_follows_the_resume(self):
        run, q = self.stopped_run_asked()
        new = self.resume(run, 'run')
        # a kill between questions.cancel and the record write: the record still has the ask
        questions.cancel(self.flow, 'the session was replaced', qid=q['qid'])
        self.assertIsNotNone(self.story('1')['ask'])
        self.assert_follows(new)

    def test_a_resume_wins_over_the_timer_answer_stop_the_flow(self):
        run, q = self.stopped_run_asked()
        new = self.resume(run, 'run')
        # the sweep of the resume answers the question with its default first
        questions.answer(q['qid'], choice=q['options'].index('Stop the flow') + 1, by='agent')
        self.assert_follows(new)

    def test_a_cancelled_story_question_runs_the_stop_path(self):
        self.open_error = flows.FlowError('the epic branch epic/digest is gone')
        self.advance()
        [q, _] = self.story_asks()
        questions.cancel(self.flow, 'by hand', qid=q['qid'])
        self.assertEqual(self.advance()['conductor'], 'stopped')
        self.assertIn(f"the driver question {q['qid']}: no answer", self.record()['stop_reason'])

    def test_a_refused_run_start_asks_and_try_again_starts_it(self):
        self.advance()
        self.advance()
        self.end_plan('1')
        self.advance()

        def refuse(*args, **kwargs):
            common.die('the setup gate is open')
        with mock.patch.object(runcmd, 'start_run', refuse), \
                contextlib.redirect_stdout(io.StringIO()):
            self.advance()
            self.advance()
        [q] = self.story_asks()
        self.assertEqual(q['question'],
                         f'The conductor of flow {self.flow} could not start the run of story 1. '
                         'Stop the flow, or try again?')
        self.answer(q, 'Try again')
        self.advance()
        self.advance()
        self.assertEqual([sid for sid, _, _ in self.runs], ['1'])
        self.assertTrue(self.story('1')['run_session'])

    def test_a_done_plan_session_with_no_plan_file_asks(self):
        self.advance()
        self.advance()
        plan = self.story('1')['plan_session']
        self.end(plan)  # no plan_file in its state
        self.advance()
        [q] = self.story_asks()
        self.assertIn(f'The plan session {plan} of story 1', q['question'])
        [entry] = self.flow_entries(kind='note', text='the plan of story 1 fails plan check')
        self.assertEqual(entry['reason'], 'plan check: no plan file')

    def test_a_lost_worktree_goes_back_to_the_worktree_stage(self):
        self.advance()
        flows.record_step(self.flow, '1', drop=('worktree',))
        self.advance()
        self.assertEqual(self.story('1')['stage'], 'worktree')
        self.advance()
        self.assertEqual((self.opens.count('1'), self.story('1')['stage']), (2, 'plan'))

    def test_a_refused_worktree_gives_one_question_and_try_again(self):
        self.open_error = flows.FlowError('the epic branch epic/digest is gone')
        self.advance()
        self.advance()
        [q, _] = self.story_asks()  # story 3 fails the same way
        self.assertEqual(q['question'],
                         f'The conductor of flow {self.flow} could not open the worktree of '
                         'story 1. Stop the flow, or try again?')
        self.assertEqual(q['options'], ['Stop the flow', 'Try again'])
        self.assertEqual(self.story('1')['ask']['qid'], q['qid'])
        self.assertEqual(self.opens, ['1', '3'])  # the story waits: no second try
        self.open_error = None
        self.answer(q, 'Try again')
        self.advance()
        self.assertIsNone(self.story('1')['ask'])
        self.advance()
        self.assertEqual(self.opens, ['1', '3', '1'])
        self.assertEqual(self.story('1')['stage'], 'plan')

    def test_stop_the_flow_runs_the_stop_path(self):
        self.open_error = flows.FlowError('the epic branch epic/digest is gone')
        self.advance()
        [q, _] = self.story_asks()
        self.answer(q, 'Stop the flow')
        out = self.advance()
        self.assertEqual(out['conductor'], 'stopped')
        self.assertEqual(self.record()['state'], 'stopped')
        self.assertIn(flows.load_flow(self.flow)['state'], flows.STOP_STATES)

    def test_a_failed_plan_check_asks_and_plan_again_supersedes_the_session(self):
        self.advance()
        self.advance()
        old = self.story('1')['plan_session']
        self.end_plan('1', text=NO_TASKS)
        self.advance()
        [q] = self.story_asks()
        self.assertEqual(q['question'],
                         f'The plan session {old} of story 1 of flow {self.flow} ended with no '
                         'plan that the runner can use. Stop the flow, or plan again?')
        self.assertEqual(q['options'], ['Stop the flow', 'Plan again'])
        self.assertEqual(self.story('1')['stage'], 'plan')
        self.advance()
        self.assertEqual(len(self.story_asks()), 1)
        self.answer(q, 'Plan again')
        self.advance()
        story = self.story('1')
        self.assertEqual((story['plan_session'], story['superseded'], story['ask']),
                         (None, [old], None))
        self.advance()
        self.assertEqual([sid for sid, _, _ in self.plans], ['1', '3', '1'])
        self.assertNotEqual(self.story('1')['plan_session'], old)

    def test_a_superseded_plan_session_that_a_resume_continued_is_not_found_again(self):
        self.advance()
        self.advance()
        old = self.story('1')['plan_session']
        self.end(old, status='failed')
        new = self.resume(old, 'plan')
        self.end(new, status='stopped')
        self.advance()
        [q] = self.story_asks()
        self.assertIn(f'The plan session {new} of story 1', q['question'])
        self.answer(q, 'Plan again')
        self.advance()
        self.assertEqual(self.story('1')['superseded'], [new])  # its chain holds old
        self.advance()
        self.assertEqual([sid for sid, _, _ in self.plans], ['1', '3', '1'])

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


class Prompts(StoryCase):
    """The prompts of a plan session go to conductprompt with the kind PLAN."""

    def test_the_stop_action_of_a_plan_prompt_runs_the_stop_path(self):
        self.advance()
        self.advance()
        plan = self.story('1')['plan_session']
        sdir = self.state / 'sessions' / plan
        common.write_json(sdir / 'state.json', dict(
            common.read_json(sdir / 'state.json'), status='waiting',
            waiting={'id': 1, 'question': 'Which store?'}))
        handle = mock.Mock(return_value={'did': 'stop'})
        with mock.patch.object(conductprompt, 'handle', handle):
            out = self.advance()
        self.assertEqual(out['conductor'], 'stopped')
        self.assertEqual(self.record()['stop_reason'], conductprompt.PLAN.stop_reason)
        self.assertEqual(handle.call_args[0][1], plan)

    def test_a_draft_prompt_gets_the_plan_draft_question(self):
        self.advance()
        self.advance()
        name = self.story('1')['plan_session']
        sup = supervisor.Supervisor(self.state / 'sessions' / name)
        self.addCleanup(sup.log.close)
        sup.proc = FakeProc()
        sup.save()
        sdir = self.state / 'sessions' / name
        for file in ('draft.md', 'draft-edited.md'):
            (sdir / file).write_text('# Plan\n\nThe draft of the plan.\n', encoding='utf-8')
        sup.handle_prompt({'kind': 'draft', 'question': 'Accept this plan?',
                           'actions': ['accept', 'revise', 'edited', 'reject'],
                           'draft_file': str(sdir / 'draft.md'),
                           'edited_file': str(sdir / 'draft-edited.md'), 'problems_file': None})
        self.advance()
        [draft] = [q for q in flows.flow_questions(self.flow) if q['kind'] == 'draft']
        self.assertEqual((draft['question'], draft['decision'], draft['session']),
                         (conductprompt.PLAN.draft_question, 'draft', name))
        self.advance()
        self.assertEqual(len([q for q in flows.flow_questions(self.flow)
                              if q['kind'] == 'draft']), 1)


class RunPrompts(StoryCase):
    """A prompt of a run session gets one queue question with the safe answer recommended."""

    def prompt(self, prompt):
        name = self.to_run()
        sup = supervisor.Supervisor(self.state / 'sessions' / name)
        self.addCleanup(sup.log.close)
        sup.proc = FakeProc()
        sup.save()
        sup.handle_prompt(prompt)
        self.advance()
        return name, [q for q in flows.flow_questions(self.flow) if q.get('session') == name]

    def test_a_choice_prompt_gets_one_runtime_question_with_the_first_option(self):
        name, [q] = self.prompt({'kind': 'choice', 'question': 'Codex is limited. What now?',
                                 'options': ['Wait', 'Skip review']})
        self.assertEqual((q['decision'], q['from'], q['kind'], q['state']),
                         ('runtime', 'driver', 'choice', 'open'))
        self.assertEqual(q['recommend']['summary'], 'Wait')
        self.assertIn('Codex is limited', q['question'])
        self.assertEqual(self.record()['handled'][conductprompt.handled_key(
            name, common.read_json(self.state / 'sessions' / name / 'state.json')['waiting'])],
            q['qid'])
        self.advance()  # a second pass asks no second question
        self.assertEqual(len([x for x in flows.flow_questions(self.flow)
                              if x.get('session') == name]), 1)
        self.assertEqual(self.story('1')['stage'], 'run')

    def test_a_yesno_prompt_recommends_no(self):
        _, [q] = self.prompt({'kind': 'yesno', 'question': 'Push the branch?'})
        self.assertEqual((q['kind'], q['recommend']['summary']), ('yesno', 'no'))

    def test_a_text_prompt_gets_a_question_with_no_recommendation(self):
        _, [q] = self.prompt({'kind': 'text', 'question': 'Type the token name'})
        self.assertEqual((q['kind'], q['recommend']), ('text', None))

    def test_a_quiet_flow_asks_nothing(self):
        name = self.to_run()
        sdir = self.state / 'sessions' / name
        common.write_json(sdir / 'state.json', dict(
            common.read_json(sdir / 'state.json'), status='waiting',
            waiting={'id': 1, 'kind': 'yesno', 'question': 'Push?'}))
        with mock.patch.object(decide, 'flow_quiet', return_value=True):
            self.assertEqual(conductprompt.ask_run(
                self.flow, name, {'id': 1, 'kind': 'yesno'}, None), {'did': 'quiet'})
        self.assertEqual([q for q in flows.flow_questions(self.flow)
                          if q.get('session') == name], [])


class Conducted(StoryCase):
    """The step `stories` of `Conductor.step`: the end rule, the claim and the watch leases."""

    def setUp(self):
        super().setUp()
        conductrec.update(self.flow, stage='stories', step='stories', state='running')

    def step(self):
        return self.conductor.step()

    def lease(self, name):
        return common.read_json(self.state / 'sessions' / name / 'worker.json', {}) or {}

    def stories_ran(self):
        return self.flow_entries(kind='note', text=conductend.STORIES_RAN)

    def to_run_by_steps(self, sid='1'):
        """The passes of the conductor up to the run of story sid; its run session."""
        self.step()  # the worktrees
        self.step()  # the plan sessions
        self.end_plan(sid)
        self.step()  # the plan check
        self.step()  # the run
        return self.story(sid)['run_session']

    def test_the_end_rule_keeps_the_record_waiting_until_each_story_ended(self):
        run = self.to_run_by_steps('1')
        self.assertEqual(self.record()['state'], 'running')
        flows.set_step(self.flow, '3', 'failed', reason='by hand')
        self.end(run)
        self.assertIsNone(self.step())
        self.assertEqual((self.story('1')['stage'], self.story('3')['stage']), ('ran', 'ended'))
        self.assertIsNone(self.step())  # A waits for its merge, B for A: nothing moves
        rec = self.record()
        self.assertEqual((rec['state'], rec['step']), ('waiting', 'stories'))
        self.assertNotIn('2', rec['stories'])
        self.assertEqual(self.stories_ran(), [])
        self.set_done(self.flow, '1')  # `design merge` (Story 12)
        self.assertIsNone(self.step())
        self.assertEqual((self.story('2')['stage'], self.record()['state']), ('plan', 'running'))
        self.step()
        self.end_plan('2')
        self.step()
        self.step()
        self.end(self.story('2')['run_session'])
        self.assertIsNone(self.step())
        self.assertIsNone(self.step())
        self.assertEqual((self.story('2')['stage'], self.record()['state']), ('ran', 'waiting'))
        self.set_done(self.flow, '2')
        self.assertEqual(self.step(), {'flow': self.flow, 'conductor': 'done'})
        rec = self.record()
        self.assertEqual((rec['state'], rec['step']), ('done', 'done'))
        self.assertEqual(self.claim()['state'], 'released')
        self.assertEqual(self.step(), {'flow': self.flow, 'conductor': 'done'})
        self.assertEqual(len(self.stories_ran()), 1)
        self.assertEqual((len(self.plans), len(self.runs)), (3, 2))

    def test_a_merge_after_the_read_of_the_pass_still_ends_each_stage(self):
        run = self.to_run_by_steps('1')
        flows.set_step(self.flow, '3', 'failed', reason='by hand')
        flows.set_step(self.flow, '2', 'blocked', reason='by hand')
        self.end(run)
        self.step()
        self.step()
        self.assertEqual((self.story('1')['stage'], self.story('3')['stage']), ('ran', 'ended'))
        read = flows.load_flow(self.flow)  # the pass reads flow.json, then A merges
        self.set_done(self.flow, '1')
        out = conductstory.conduct(self.conductor, self.record(), read)
        self.assertEqual(out, {'flow': self.flow, 'conductor': 'done'})
        rec = self.record()
        self.assertEqual((rec['state'], {sid: s['stage'] for sid, s in rec['stories'].items()}),
                         ('done', {'1': 'ended', '3': 'ended'}))
        self.assertEqual(len(self.flow_entries(
            kind='note', text='story 1 is done: the conductor ends its stages')), 1)
        self.assertEqual(len(self.stories_ran()), 1)
        self.assertEqual(self.step(), {'flow': self.flow, 'conductor': 'done'})
        self.assertEqual(len(self.flow_entries(kind='note', text=conductend.STORIES_RAN)), 1)

    def test_the_claim_has_the_stage_plan_then_run(self):
        self.step()
        claim = self.claim()
        self.assertEqual((claim['stage'], claim['step'], claim['state']),
                         ('plan', None, 'active'))
        self.assertEqual(flows.load_flow(self.flow)['stage'], 'plan')
        self.to_run_by_steps('1')
        [claim] = [c for c in waiting.status_view(self.flow)['claims']
                   if c['worker'] == 'driver']
        self.assertEqual((claim['stage'], claim['state']), ('run', 'active'))
        self.assertEqual(flows.load_flow(self.flow)['stage'], 'run')

    def test_each_story_session_has_the_watch_lease_of_the_conductor(self):
        self.step()
        self.step()
        plans = [self.story(sid)['plan_session'] for sid in ('1', '3')]
        for name in plans:
            self.assertEqual((self.lease(name)['worker'], self.lease(name)['pid']),
                             ('driver', os.getpid()))
        self.end_plan('1')
        self.step()
        self.step()
        run = self.story('1')['run_session']
        self.assertEqual((self.lease(run)['worker'], self.lease(run)['pid']),
                         ('driver', os.getpid()))
        self.assertIsNone(self.lease(plans[0])['pid'])  # story 1 plans no more
        self.assertEqual(self.lease(plans[1])['pid'], os.getpid())
        self.end(run)
        self.step()
        self.assertIsNone(self.lease(run)['pid'])  # `ran`: the run ended
        self.assertEqual(self.conductor.leases.watched, {plans[1]})

    def test_a_quiet_flow_unholds_the_held_prompt_of_a_plan_session(self):
        self.step()
        self.step()
        with mock.patch.object(conductprompt, 'unhold') as unhold:
            self.edit_flow_json(self.flow, state='stopping')
            self.assertEqual(self.step()['conductor'], 'quiet')
        held = sorted(call.args[1] for call in unhold.call_args_list
                      if len(call.args) > 3 and call.args[3] is conductprompt.PLAN)
        self.assertEqual(held, sorted(self.story(sid)['plan_session'] for sid in ('1', '3')))


class EndRule(StoryCase):
    """`conductend`: which story ended, and which story it takes over from `conductstory`."""

    def setUp(self):
        super().setUp()
        conductrec.update(self.flow, stage='stories', step='stories', state='running')

    def end_stages_on(self):
        """The end stages run in this test, as with no test-only variable."""
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop(conductend.SWITCH)

    def ran(self, sid='1'):
        """Story sid with a done run: the stage `ran`."""
        self.end(self.to_run(sid))
        self.advance()
        self.assertEqual(self.story(sid)['stage'], 'ran')

    def test_a_story_that_a_conflict_blocked_has_not_ended(self):
        conflict = {'state': 'blocked', 'conflicts': ['a.py']}
        for step, ended, conflicted in (
                ({}, False, False), ({'state': 'queued'}, False, False),
                ({'state': 'running', 'conflicts': ['a.py']}, False, False),
                ({'state': 'merging'}, False, False), ({'state': 'done'}, True, False),
                ({'state': 'failed'}, True, False), ({'state': 'blocked'}, True, False),
                ({'state': 'blocked', 'conflicts': []}, True, False), (conflict, False, True)):
            with self.subTest(step=step):
                self.assertEqual((conductend.ended(step), conductend.conflicted(step)),
                                 (ended, conflicted))
        for info, ended in ((None, False), ({}, False), ({'steps': {}}, False),
                            ({'steps': {'1': {'state': 'done'}, '2': conflict}}, False),
                            ({'steps': {'1': {'state': 'done'}, '2': {'state': 'blocked'}}}, True)):
            with self.subTest(info=info):
                self.assertEqual(conductend.all_ended(info), ended)

    def test_a_conflicted_story_keeps_its_stage_and_the_flow_goes_on(self):
        self.ran()
        flows.set_step(self.flow, '3', 'failed', reason='by hand')
        flows.set_step(self.flow, '1', 'blocked', reason='the merge has conflicts',
                       extra={'conflicts': ['a.py']})
        self.assertEqual(self.states(), {'1': 'blocked', '2': 'blocked', '3': 'failed'})
        self.assertIsNone(self.conductor.step())
        self.assertIsNone(self.conductor.step())
        self.assertEqual((self.story('1')['stage'], self.story('3')['stage']), ('ran', 'ended'))
        self.assertEqual(self.record()['state'], 'waiting')
        flows.record_step(self.flow, '1', drop=('conflicts',))  # blocked by hand: it ended
        self.assertEqual(self.conductor.step(), {'flow': self.flow, 'conductor': 'done'})
        self.assertEqual(self.story('1')['stage'], 'ended')

    def test_the_switch_works_for_a_state_root_in_a_temp_folder_only(self):
        tmp = Path(self.tmp.name)
        with mock.patch.object(watchdogjob, 'temp_folders', return_value=[str(tmp / 'temp')]):
            self.assertFalse(conductend.enabled(tmp / 'temp' / 'state'))
            self.assertTrue(conductend.enabled(tmp / 'home' / 'state'))  # a user environment
            self.assertTrue(conductend.enabled())  # the state root of this test
            with mock.patch.dict(os.environ, {conductend.SWITCH: 'on'}):
                self.assertTrue(conductend.enabled(tmp / 'temp' / 'state'))
        self.assertFalse(conductend.enabled())
        self.end_stages_on()
        self.assertTrue(conductend.enabled())

    def test_it_owns_the_end_stages_and_its_own_questions(self):
        def story(stage, why=None):
            ask = {'qid': 'q-1', 'why': why, 'session': None} if why else None
            return dict(conductrec.story(None, '1'), stage=stage, ask=ask)
        self.assertFalse(set(conductend.WHYS) & set(conductstory.ASKS))
        self.assertTrue(set(conductend.STAGES) <= set(conductrec.STORY_STAGES))
        for stage in conductend.STAGES:
            self.assertFalse(conductend.owns(story(stage)))  # the switch is off
            self.assertFalse(conductend.owns(story(stage, 'merge')))
        self.end_stages_on()
        for stage in conductrec.STORY_STAGES:
            with self.subTest(stage=stage):
                self.assertEqual(conductend.owns(story(stage)), stage in conductend.STAGES)
                for why in conductstory.ASKS:
                    self.assertFalse(conductend.owns(story(stage, why)))
                for why in conductend.WHYS:
                    self.assertTrue(conductend.owns(story(stage, why)))

    def test_a_pass_hands_its_stories_over_before_the_question_of_the_story(self):
        self.ran()
        stop = {'flow': self.flow, 'conductor': 'stopped'}
        with mock.patch.object(conductend, 'visit', return_value=stop) as visit, \
                mock.patch.object(conductstory, 'wait_ask') as wait_ask:
            self.assertIsNone(self.advance())  # the switch is off: `ran` waits for a merge by hand
            visit.assert_not_called()
            self.end_stages_on()
            self.assertEqual(self.advance(), stop)
            self.assertEqual(visit.call_args.args[:2], (self.conductor, '1'))
            conductrec.update_story(self.flow, '1', stage='merge',
                                    ask={'qid': 'q-1', 'why': 'merge', 'session': None})
            self.assertEqual(self.advance(), stop)
            wait_ask.assert_not_called()
        self.assertEqual(self.story('1')['stage'], 'merge')

    def test_the_epic_step_holds_the_end_of_the_record(self):
        self.advance()
        for sid in ('1', '3'):
            flows.set_step(self.flow, sid, 'failed', reason='by hand')
        stop = {'flow': self.flow, 'conductor': 'stopped'}
        with mock.patch.object(conductend, 'epic', side_effect=[None, stop]) as epic:
            self.assertIsNone(self.conductor.step())  # its question waits
            self.assertEqual(self.record()['state'], 'running')
            self.assertEqual(self.conductor.step(), stop)
        self.assertEqual(epic.call_args.args[0], self.conductor)
        self.assertEqual(self.flow_entries(kind='note', text=conductend.STORIES_RAN), [])
        self.assertEqual(self.conductor.step(), {'flow': self.flow, 'conductor': 'done'})

    def test_a_story_queued_again_at_an_end_stage_starts_again_with_clean_fields(self):
        for stage in ('ci', 'merge'):
            self.assertTrue(conductstory.requeued({'state': 'queued'}, {'stage': stage}))
            self.assertFalse(conductstory.requeued({'state': 'running'}, {'stage': stage}))
        self.ran()
        refs = [decide.ref_of(self.flow, did) for did in ('d1', 'd2')]
        common.write_json(decide.folder(self.flow, 'd2') / 'decision.json', {
            'id': 'd2', 'ref': refs[1], 'flow': self.flow, 'event': 'ci-failed',
            'state': 'settled', 'outcome': 'gave-up'})
        fix = {'ci-failed': {'refs': refs, 'answered': True, 'answer': ['q', 'a'],
                             'base': 0, 'exhausted': True}}
        conductrec.update_story(self.flow, '1', stage='ci', fix=fix,
                                ci={'url': 'https://github.com/o/r/pull/1', 't': 1, 'checks': {}})
        old = self.story('1')['plan_session']
        flows.set_step(self.flow, '1', 'failed', reason='by hand')
        flows.set_step(self.flow, '1', 'queued', reason='by hand')  # no pass between the two
        self.advance()
        story = self.story('1')
        self.assertEqual((story['plan_session'], story['superseded'], story['ci']),
                         (None, [old], None))
        # the old decisions stay: the new cycle starts after them
        self.assertEqual(story['fix'], {'ci-failed': {'refs': refs, 'base': 2}})


class Readers(Conducted):
    """The readers of the claims start no chat worker for a part of a conducted flow."""

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(timing, 'driver_steps', return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def lost(self):
        """The conductor died long ago: its lease, its claim and its watch leases are old."""
        watched = sorted(self.conductor.leases.watched)
        self.conductor.leases.close()
        old = common.now() - 10 * common.WATCH_GAP_S
        common.write_json(flows.lease_file(self.flow, 'driver'),
                          {'worker': 'driver', 'pid': 99_999_999, 't': old, 'holding': True})
        with flows.edit_flow(self.flow) as info:
            info['workers']['driver'].update(claimed=old, renewed=old)
        for name in watched:
            common.write_json(self.state / 'sessions' / name / 'worker.json', {
                'pid': 99_999_999, 'owner': None, 'since': 0, 'started': old,
                'worker': 'driver'})

    def test_a_live_conductor_gives_no_worker_brief(self):
        self.to_run_by_steps('1')
        out = recover.plan(self.flow)
        self.assertEqual((out['items'], out['notes']), ([], []))
        self.assertIn('its conductor runs it', out['why'])
        found = flowwatch.FlowWatch(self.flow).check(False)
        for key in ('lapsed', 'unwatched', 'needed'):
            self.assertNotIn(key, found)

    def test_a_dead_conductor_in_the_run_stage_gives_no_worker_brief(self):
        self.to_run_by_steps('1')
        self.lost()
        out = recover.plan(self.flow)
        self.assertEqual((out['items'], out['notes']), ([], []))
        found = flowwatch.FlowWatch(self.flow).check(False)
        self.assertEqual([(w['worker'], w['stage']) for w in found['lapsed']], [('driver', 'run')])
        self.assertNotIn('unwatched', found)
        lines = flowtext.flow_text(dict(found, flow=self.flow)).splitlines()
        self.assertEqual([line for line in lines if line.startswith('QUIET WORKER')][0][:26],
                         'QUIET WORKER driver (run):')
        self.assertFalse([line for line in lines if line.startswith(('NO WORKER', 'WORKER N'))])

    def test_a_dead_conductor_in_the_plan_stage_gives_no_worker_brief(self):
        self.step()
        self.step()
        self.lost()
        out = recover.plan(self.flow)
        self.assertEqual((out['items'], out['notes']), ([], []))
        found = flowwatch.FlowWatch(self.flow).check(False)
        self.assertEqual([w['stage'] for w in found['lapsed']], ['plan'])

    def test_handoff_needed_skips_the_driver_claim_and_it_makes_no_handoff(self):
        self.step()
        with flows.edit_flow(self.flow) as info:
            info['workers']['driver']['handoff'] = {'question': 'q-1', 'next': 'go on',
                                                    'stage': 'plan', 't': common.now()}
        info = flows.load_flow(self.flow)
        self.assertEqual(handoff.needed(self.flow, info, handoff.flow_metas(self.flow)), [])
        with self.assertRaisesRegex(flows.FlowError, 'belongs to the conductor'):
            handoff.record(self.flow, 'driver', 'wait for the answer', question='q-1')

    def test_a_conductor_that_the_watchdog_gave_up_names_its_log(self):
        self.step()
        conductrec.update(self.flow, refused='no progress')
        out = recover.plan(self.flow)
        self.assertEqual(out['items'], [])
        self.assertIn('its conductor stopped (no progress)', out['why'])
        self.assertIn(f'AP flow conduct --flow {self.flow}', out['why'])

    def test_the_key_off_or_a_done_record_gives_the_worker_path_as_before(self):
        self.step()
        self.lost()
        with mock.patch.object(timing, 'driver_steps', return_value=False):
            items = recover.plan(self.flow)['items']
        self.assertTrue(items)
        self.assertIn('driver', [w for i in items for w in i['replaces']])
        conductrec.update(self.flow, state='done')
        self.assertEqual(recover.plan(self.flow)['items'], items)


class Scenario(StoryCase):
    """"Done when" of Story 11: with `driver_steps = on`, a fake runner and a fake decision model,
    the three stories go from the ready stories to the end of each run through `Conductor.step`,
    with no worker and no chat. A new conductor object makes each next pass (a kill and a restart
    by the watchdog after each step).

        passes  A (story 1)                C (story 3)                B (story 2, needs A)
        1-2     worktree, plan session     worktree, plan session     queued
        3-7     plan-prompt: answered,     plan-prompt: gave-up,      queued
                then asked                 Try the decision again
        8-9     plan check, run            plan check, run            queued
        10-16   ran: waits for its merge   failed; run-failed: fixed, queued
                                           asked, follow-up; ran
        17-24   merged (Story 12): ended   merged at the end: ended   worktree ... ran, ended

    Note: each row is a group of passes; a model step or an answer of the user comes between two
    passes, and the record is `done` after pass 24. `wake.deliver` is a mock that raises: the test
    also counts its calls, so a caller that catches the error still fails the test.
    """

    def setUp(self):
        super().setUp()
        conductrec.update(self.flow, stage='stories', step='stories', state='running')
        self.deliver = mock.Mock(side_effect=AssertionError('wake.deliver must not run'))
        for target, name, value in ((timing, 'driver_steps', mock.Mock(return_value=True)),
                                    (wake, 'deliver', self.deliver)):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    # the conductor ------------------------------------------------------------------------------

    def turn(self):
        """One pass of the conductor, then a kill: the watchdog starts a new conductor object,
        which continues at the step and the stages of the record (the counts of the starts at
        the end show that no restart starts a plan, a run or a decision twice). While the
        stories run, no reader of the flow asks for a chat worker."""
        out = self.conductor.step()
        self.conductor.leases.stack.close()  # the lease thread ends with the process
        self.conductor = conductor_tests.conductor.Conductor(self.flow, 'watchdog')
        self.addCleanup(self.conductor.leases.close)
        if out is None:
            self.assert_no_worker()
        return out

    def assert_no_worker(self):
        info = flows.load_flow(self.flow)
        self.assertEqual(set(info.get('workers') or {}), {'driver'})
        self.assertEqual(recover.plan(self.flow)['items'], [])
        found = flowwatch.FlowWatch(self.flow).check(False)
        for key in ('lapsed', 'unwatched', 'needed'):
            self.assertNotIn(key, found)

    def claim_stage(self):
        [claim] = [c for c in waiting.status_view(self.flow)['claims'] if c['worker'] == 'driver']
        self.assertEqual(claim['state'], 'active')
        return claim['stage']

    def stages(self):
        return {sid: s['stage'] for sid, s in self.record()['stories'].items()}

    # the plan sessions and the fake decision model ----------------------------------------------

    def plan_sup(self, sid):
        """The supervisor of the plan session of story sid, with a fake runner."""
        name = self.story(sid)['plan_session']
        if name not in self.sups:
            sup = supervisor.Supervisor(self.state / 'sessions' / name)
            self.addCleanup(sup.log.close)
            sup.proc = FakeProc()
            sup.save()
            self.sups[name] = sup
        return self.sups[name]

    def prompt_of(self, sid):
        name = self.story(sid)['plan_session']
        return common.read_json(self.state / 'sessions' / name / 'state.json').get('waiting')

    def prompt(self, sid, question, options):
        """The runner of the plan session of story sid asks question; the open prompt."""
        self.plan_sup(sid).handle_prompt({'kind': 'choice', 'question': question,
                                          'options': list(options), 'free_text': False})
        return self.prompt_of(sid)

    def ref_of(self, sid, prompt):
        key = conductprompt.handled_key(self.story(sid)['plan_session'], prompt)
        return self.record()['handled'][key]

    def model_ends(self, ref, result):
        """The newest start of the decision ref ends with result (its result.json)."""
        view = self.decision(ref)
        sdir = self.folder(view['session'])
        common.write_json(sdir / 'state.json',
                          dict(common.read_json(sdir / 'state.json'), status='done'))
        decide.result_file(self.flow, view['id']).write_text(json.dumps(result),
                                                             encoding='utf-8')

    def model_answers(self, sid, ref, choice, reason):
        """The model runs `AP answer --by agent` on the open prompt of story sid, the supervisor
        delivers it, and the model ends `answered`."""
        sup, w = self.plan_sup(sid), self.prompt_of(sid)
        send, summary = answers.to_runner(w, answers.answer_to(
            w['kind'], w.get('options') or [], answers.PROMPT_WORDS, choice))
        answers.post_answer(sup.sdir, w, send, summary, 'agent', reason)
        sup.process_inbox()
        self.model_ends(ref, {'outcome': 'answered', 'summary': 'the codebase settles it'})

    def model_asks(self, ref, question, **where):
        """The model adds a critical queue question with a recommendation and ends `asked`."""
        q = questions.add(self.flow, f'decision-{ref}', question, 'a real trade-off',
                          'recovery', recommend=1, **where)
        self.model_ends(ref, {'outcome': 'asked', 'qid': q['qid'], 'summary': 'ask the user'})
        return q['qid']

    def model_gives_up(self, ref):
        """Both starts of the decision end `gave-up`; its driver question."""
        for _ in range(decide.decidejob.MAX_STARTS):
            if self.decision(ref)['state'] == 'settled':
                break
            self.model_ends(ref, {'outcome': 'gave-up', 'summary': 'no answer found'})
            decide.advance(ref)
        view = self.decision(ref)
        self.assertEqual((view['state'], view['outcome']), ('settled', 'gave-up'))
        return view['driver_question']

    def question(self, qid):
        return next(q for q in flows.flow_questions(self.flow) if q['qid'] == qid)

    def choose(self, qid, option):
        questions.answer(qid, choice=self.question(qid)['options'].index(option) + 1)

    def skipped(self):
        return [flowtext.skipped_line(d)
                for d in flowwatch.not_asked(common.flow_dir(self.flow))]

    def followed(self, session):
        """The notes of `conductstory.follow`: the conductor read `guard.newest` of the chain
        (not only the newer run of `conductfail.newer_run`)."""
        return len([e for e in self.flow_entries(kind='note')
                    if e['text'].startswith(f'the conductor follows the session {session} ')])

    def failed_refs(self, sid, session):
        return conductfail.entry_of(self.story(sid), session)['refs']

    def events(self):
        root = decide.decisions_dir(self.flow)
        return [common.read_json(d / 'decision.json')['event'] for d in sorted(
            root.iterdir(), key=lambda d: conductprompt.number(d.name))
            if decide.ID_RE.fullmatch(d.name)]

    # the scenario -------------------------------------------------------------------------------

    def test_the_stories_run_to_their_end_with_no_worker_and_no_chat(self):
        self.assertIsNone(self.turn())  # the worktrees of the ready stories A and C
        self.assertEqual(self.opens, ['1', '3'])
        self.assertEqual(self.states(), {'1': 'planning', '2': 'queued', '3': 'planning'})
        self.assertIsNone(self.turn())  # the plan session of each one, in its worktree
        self.assertEqual([(sid, wt) for sid, _, wt in self.plans],
                         [('1', self.worktree('1').resolve()), ('3', self.worktree('3').resolve())])
        self.assertEqual(self.claim_stage(), 'plan')
        self.plan_prompts()
        self.runs_of_a_and_c()
        self.failed_run_of_c()
        self.b_after_the_merge_of_a()
        self.assertEqual(self.opens, ['1', '3', '2'])
        self.assertEqual([sid for sid, _, _ in self.plans], ['1', '3', '2'])
        self.assertEqual([sid for sid, _, _ in self.runs], ['1', '3', '2'])  # resumes: the model
        self.assertEqual(self.events(), ['plan-prompt'] * 4 + ['run-failed'] * 3)
        self.assertEqual(len(self.launch.calls), 8)  # the decision that gave up started twice
        self.assertEqual(self.stories_ran_notes(), 1)
        self.assertEqual(self.claim()['state'], 'released')
        self.deliver.assert_not_called()

    def plan_prompts(self):
        """The three outcomes of `plan-prompt`: answered and asked in the plan session of A,
        gave-up and `Try the decision again` in the plan session of C."""
        store = self.prompt('1', 'Which store should the cache use?', ['SQLite', 'Files'])
        login = self.prompt('3', 'Which login should the service use?', ['GitHub', 'Google'])
        self.assertIsNone(self.turn())  # one decision for each prompt
        first, hard = self.ref_of('1', store), self.ref_of('3', login)
        self.assertEqual([self.decision(ref)['event'] for ref in (first, hard)],
                         ['plan-prompt', 'plan-prompt'])
        # answered: the ⏩ line and the log entry
        self.model_answers('1', first, 1, 'the repository already uses SQLite')
        driver_q = self.model_gives_up(hard)
        self.assertIsNone(self.turn())
        self.assertEqual(self.skipped(), ['⏩ Which store should the cache use? → SQLite '
                                          '(trivial: the repository already uses SQLite)'])
        [entry] = self.flow_entries(trivial=True)
        self.assertEqual((entry['decision'], entry['session']),
                         (first, self.story('1')['plan_session']))
        # gave-up: the driver question
        q = self.question(driver_q)
        self.assertEqual((q['from'], q['options'], q['state']), ('driver', decide.OPTIONS, 'open'))
        self.assertIn('event plan-prompt', q['question'])
        # asked: the queue question with a recommendation
        region = self.prompt('1', 'Which region should the data live in?', ['EU', 'US'])
        self.assertIsNone(self.turn())
        asked = self.model_asks(self.ref_of('1', region), 'Which region should the data live in?',
                                session=self.story('1')['plan_session'], prompt=region['id'])
        self.choose(driver_q, conductprompt.RETRY)
        self.assertIsNone(self.turn())
        q = self.question(asked)
        self.assertEqual((q['state'], q['recommend']['summary'], q['session']),
                         ('open', 'EU', self.story('1')['plan_session']))
        retry = self.ref_of('3', login)
        self.assertNotEqual(retry, hard)
        self.assertEqual(self.decision(retry)['event'], 'plan-prompt')
        # the user answers the queue question; the second decision answers the prompt of C
        questions.answer(asked, choice=1)
        self.plan_sup('1').process_inbox()
        self.model_answers('3', retry, 2, 'the service already signs in with Google')
        self.assertIsNone(self.turn())
        self.assertEqual(self.skipped()[1:], ['⏩ Which login should the service use? → Google '
                                              '(trivial: the service already signs in with '
                                              'Google)'])
        self.assertEqual(len(self.flow_entries(trivial=True)), 2)  # none for the asked prompt
        self.assertEqual(self.stages(), {'1': 'plan', '3': 'plan'})

    def runs_of_a_and_c(self):
        """The plans pass `plan check`, the runs start in the worktrees, the run of A ends."""
        self.end_plan('1')
        self.end_plan('3')
        self.assertIsNone(self.turn())
        self.assertEqual(self.stages(), {'1': 'run', '3': 'run'})
        self.assertIsNone(self.turn())
        self.assertEqual(self.runs, [('1', PLAN_REL, self.worktree('1').resolve()),
                                     ('3', PLAN_REL, self.worktree('3').resolve())])
        self.assertEqual(self.claim_stage(), 'run')
        self.assertEqual(self.states(), {'1': 'running', '2': 'queued', '3': 'running'})

    def failed_run_of_c(self):
        """The run of C fails: `run-failed` resumes it (fixed); the resumed run fails, the
        decision asks, and the answer starts the follow-up decision, which resumes it again."""
        run_a, run_c = self.story('1')['run_session'], self.story('3')['run_session']
        self.end(run_a)
        self.end(run_c, status='failed', last_error='the runner exited with code 1')
        self.assertIsNone(self.turn())
        self.assertEqual(self.stages(), {'1': 'ran', '3': 'run'})
        [fixed] = self.failed_refs('3', run_c)
        self.assertEqual(self.decision(fixed)['subject'], {'story': '3', 'session': run_c})
        # fixed: the model resumes the run; the conductor follows it through guard.newest
        resumed = self.resume(run_c, 'run')
        self.model_ends(fixed, {'outcome': 'fixed', 'summary': 'resumed the run'})
        self.assertIsNone(self.turn())
        self.assertEqual((self.story('3')['run_session'], self.decision(fixed)['outcome']),
                         (resumed, 'fixed'))
        self.assertEqual(self.followed(resumed), 1)
        # the resumed run fails again: its own decision asks the user
        self.end(resumed, status='failed', last_error='the tests fail')
        self.assertIsNone(self.turn())
        [asks] = self.failed_refs('3', resumed)
        qid = self.model_asks(asks, 'Resume the run of story 3 again?',
                              options=['Resume the run', 'Stop the story'], kind='choice')
        self.assertIsNone(self.turn())
        self.assertEqual(self.failed_refs('3', resumed), [asks])  # the question waits
        self.choose(qid, 'Resume the run')
        self.assertIsNone(self.turn())
        [_, follow] = self.failed_refs('3', resumed)
        job = Path(self.decision(follow)['job']).read_text(encoding='utf-8')
        self.assertIn('The last decision asked: Resume the run of story 3 again?', job)
        self.assertIn('The answer: Resume the run', job)
        self.assertIn('Apply this answer', job)
        last = self.resume(resumed, 'run')  # the follow-up applies the answer
        self.model_ends(follow, {'outcome': 'fixed', 'summary': 'resumed the run'})
        self.assertIsNone(self.turn())
        self.assertEqual((self.story('3')['run_session'], self.followed(last)), (last, 1))
        self.end(last)
        self.assertIsNone(self.turn())
        self.assertEqual(self.stages(), {'1': 'ran', '3': 'ran'})

    def b_after_the_merge_of_a(self):
        """A waits for its merge and B for A: the record waits. The merge of A (Story 12) makes
        B ready, and B goes through the same path; the record is done when each story ended."""
        self.assertIsNone(self.turn())
        rec = self.record()
        self.assertEqual((rec['state'], rec['step'], self.states()['2']),
                         ('waiting', 'stories', 'queued'))
        self.assertEqual(self.stories_ran_notes(), 0)
        self.set_done(self.flow, '1')  # `design merge` (Story 12)
        self.assertIsNone(self.turn())
        self.assertEqual(self.stages(), {'1': 'ended', '2': 'plan', '3': 'ran'})
        self.assertIsNone(self.turn())  # the plan session of B
        self.end_plan('2')
        self.assertIsNone(self.turn())  # its plan check
        self.assertIsNone(self.turn())  # its run
        self.end(self.story('2')['run_session'])
        self.assertIsNone(self.turn())
        self.assertIsNone(self.turn())
        self.assertEqual((self.stages()['2'], self.record()['state']), ('ran', 'waiting'))
        self.set_done(self.flow, '2', '3')
        self.assertEqual(self.turn(), {'flow': self.flow, 'conductor': 'done'})
        rec = self.record()
        self.assertEqual((rec['state'], rec['step']), ('done', 'done'))
        self.assertEqual(self.stages(), {'1': 'ended', '2': 'ended', '3': 'ended'})
        self.assertEqual(self.conductor.step(), {'flow': self.flow, 'conductor': 'done'})

    def stories_ran_notes(self):
        return len(self.flow_entries(kind='note', text=conductend.STORIES_RAN))


if __name__ == '__main__':
    unittest.main()
