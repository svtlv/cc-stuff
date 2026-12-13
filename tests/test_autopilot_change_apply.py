"""Story 13: the router of the change requests (`changeapply`).

`Target` checks the pure function `target_of`. The other classes start no process: they call
`changeapply.route`, `conductstory.advance` and `Conductor.step` in this process over the fixture of
test_autopilot_conductor_story: a complex flow after `design start` with the stories 1, 2 (it needs
1) and 3, and fake starts of their stages. `StoryText` tests the path of a story that did not start
with the real `plancmd.start_plan`. `PlanSession` and `DesignSession` test the draft of a session
(a `Supervisor` object with a fake runner) with whole passes of the conductor. The paths of a ready
plan and of a running run are mocks here: only the choice of the path and the refusals are tested
(test_autopilot_change_run tests the batch of `changerun`).
"""
import contextlib
import io
from pathlib import Path
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
from autopilot_driver import (  # noqa: E402
    answers, changeapply, changes, common, conductheal, conductprompt, conductrec, conductstory,
    decide, flows, plancmd, questions, sessions, steps, supervisor, timing)
from autopilot_driver.changeapply import (  # noqa: E402
    PLAN_READY, PLAN_SESSION, REFUSED, RUN, TEXT, WAIT, Session, simple_target, target_of)
import test_autopilot_conductor_story as story_tests  # noqa: E402  (no test runs twice)
from test_autopilot_conductor_prompt import CHOICE, SID, FakeProc, Killed  # noqa: E402

PATHS = {TEXT: 'to_story_text', PLAN_SESSION: 'to_plan_session', PLAN_READY: 'to_plan_ready',
         RUN: 'to_run'}
START_PLAN = plancmd.start_plan  # the fixture replaces it with a fake


class Target(unittest.TestCase):
    """target_of: the path of one story from plain facts."""

    def check(self, path, *cases, reason=None):
        for case in cases:
            with self.subTest(case=case):
                self.assertEqual(target_of(*case), (path, reason))

    def test_the_flow_state_comes_first(self):
        self.check(REFUSED, ('stopping', 'done', 'ended'), ('stopping', 'queued', None),
                   ('stopping', 'running', 'run', Session('running')), reason='flow-stopping')
        self.check(WAIT, ('stopped', 'queued', None), ('done', 'done', 'ended'),
                   ('stopped', 'running', 'run', Session('running')))

    def test_a_merged_or_merging_story_is_refused(self):
        self.check(REFUSED, ('active', 'done', 'ended'), ('active', 'done', 'ran'),
                   ('active', 'done', None), reason='story-merged')
        self.check(REFUSED, ('active', 'merging', 'ran'), ('active', 'merging', 'run'),
                   reason='run-finished')

    def test_a_run_that_ended_is_refused(self):
        self.check(REFUSED, ('active', 'running', 'ran'), ('active', 'running', 'ended'),
                   ('active', 'running', 'ci'), ('active', 'running', 'merge'),  # Story 12
                   ('active', 'running', 'run', Session('done')), reason='run-finished')

    def test_a_story_that_did_not_start_gets_its_story_text(self):
        self.check(TEXT, ('active', 'queued', None), ('active', 'queued', 'worktree'),
                   ('active', 'planning', 'worktree'),
                   ('active', 'planning', 'plan', Session()),  # no plan session yet
                   # queued again: the old stage does not count
                   ('active', 'queued', 'ended'), ('active', 'queued', 'plan', Session('done')),
                   ('active', 'queued', 'run', Session('failed')), ('active', 'queued', 'ran'))

    def test_a_failed_or_blocked_story_waits_until_it_is_queued_again(self):
        self.check(WAIT, ('active', 'failed', 'ended'), ('active', 'blocked', 'ended'),
                   ('active', 'failed', 'run', Session('failed')), ('active', 'blocked', None))

    def test_a_plan_session_takes_a_change_only_at_its_prompt(self):
        self.check(PLAN_SESSION, ('active', 'planning', 'plan', Session('waiting', 'draft')),
                   ('active', 'planning', 'plan', Session('waiting', 'question')))
        self.check(WAIT, *(('active', 'planning', 'plan', Session(status)) for status in (
            'starting', 'running', 'restarting', 'waiting', 'failed', 'stopped')))

    def test_a_final_plan_with_no_run_gets_the_plan_ready_path(self):
        self.check(PLAN_READY, ('active', 'planning', 'plan', Session('done')),
                   ('active', 'planning', 'run', Session()))

    def test_only_a_running_run_gets_the_run_path(self):
        self.check(RUN, ('active', 'running', 'run', Session('running')))
        self.check(WAIT, *(('active', 'running', 'run', Session(status)) for status in (
            'starting', 'restarting', 'waiting', 'stopped', 'failed')),
            ('active', 'running', 'run', Session('waiting', 'question')))  # no safe point

    def test_an_open_driver_question_and_a_story_of_nobody_wait(self):
        self.check(WAIT, ('active', 'planning', 'plan', Session('done', asked=True)),
                   ('active', 'planning', 'plan', Session(asked=True)),
                   ('active', 'running', 'run', Session('stopped', asked=True)),
                   ('active', 'running', 'run', Session('running', asked=True)),
                   ('active', 'running', None))  # the conductor did not start it


class SimpleTarget(unittest.TestCase):
    """simple_target: the path of the one story of a simple flow."""

    def check(self, path, *cases, reason=None, given=False):
        for case in cases:
            with self.subTest(case=case):
                self.assertEqual(simple_target(*case, given=given), (path, reason))

    def test_the_end_of_the_flow_refuses(self):
        self.check(REFUSED, ('done', 'done', 'publish'), ('done', 'done', None),
                   reason='story-merged')
        self.check(REFUSED, ('stopping', 'queued', None), ('stopping', 'planning', 'decide'),
                   ('stopping', 'running', 'run', Session('running')), reason='flow-stopping')
        self.check(REFUSED, ('active', 'running', 'publish'),
                   ('active', 'running', 'run', Session('done')), reason='run-finished')
        self.check(REFUSED, ('stopped', 'running', 'run', Session('running')), reason='flow-stopping')

    def test_the_plan_stage(self):
        self.check(TEXT, ('active', 'planning', 'plan', Session()))
        self.check(PLAN_SESSION, ('active', 'planning', 'plan', Session('waiting', 'draft')))
        self.check(WAIT, ('active', 'planning', 'plan', Session('running')),
                   ('active', 'planning', 'plan', Session('done')),  # its plan check comes first
                   ('active', 'planning', 'plan', Session(asked=True)))

    def test_a_given_plan_has_no_text(self):
        self.check(WAIT, ('active', 'planning', 'plan', Session()), given=True)
        self.check(RUN, ('active', 'running', 'run', Session('running')), given=True)

    def test_a_ready_plan_waits_for_the_question_and_a_run_takes_the_change(self):
        self.check(WAIT, ('active', 'planning', 'explain'), ('active', 'planning', 'decide'),
                   ('active', 'planning', 'run', Session()),
                   *(('active', 'running', 'run', Session(status)) for status in (
                       'starting', 'waiting', 'stopped', 'failed')))
        self.check(RUN, ('active', 'running', 'run', Session('running')))

    def test_a_batch_goes_on_at_the_implement_question_and_in_the_run(self):
        for stage, state, held in (('explain', 'planning', True), ('decide', 'planning', True),
                                   ('run', 'running', True), ('publish', 'running', False)):
            with self.subTest(stage=stage):
                self.assertEqual(changeapply.holds('active', state, stage), held)
                self.assertFalse(changeapply.holds('stopping', state, stage))


class RouteCase(story_tests.StoryCase):
    """The three stories, driver_steps on, and the changes of a user."""

    def setUp(self):
        super().setUp()
        key = mock.patch.object(timing, 'driver_steps', return_value=True)
        key.start()
        self.addCleanup(key.stop)

    def add(self, story=None):
        return changes.add(self.flow, story, 'Add a column to the list')['id']

    def route(self):
        info = flows.load_flow(self.flow)
        self.assertFalse(changeapply.route(self.conductor, self.record(), info))

    def taken(self):
        """One pass with a mock of each path: [(path, story, change ids)]."""
        out, patches = [], []
        for path, name in PATHS.items():
            def take(conductor, info, sid, left, path=path):
                out.append((path, sid, [view['id'] for view in left]))
            patches.append(mock.patch.object(changeapply, name, take))
        for patch in patches:
            patch.start()
        try:
            self.route()
        finally:
            for patch in patches:
                patch.stop()
        return out

    def lines(self):
        """(id, story, state, reason class) of each line but the first one of a change."""
        return [(line['id'], line['story'], line['state'], line['reason'])
                for line in changes.lines(self.flow) if 'text' not in line]

    def log(self):
        return [(e['change'], e['story']) for e in self.flow_entries(kind='change')]

    def step_state(self, sid, state):
        """Set the state of a story by hand, as `design merge` does for `merging`."""
        steps = flows.load_flow(self.flow)['steps']
        steps[sid]['state'] = state
        self.edit_flow_json(self.flow, steps=steps)

    def prompt(self, name, **waiting):
        self.end(name, status='waiting')
        sdir = self.state / 'sessions' / name
        st = common.read_json(sdir / 'state.json')
        st['waiting'] = {'id': 7, 'kind': 'choice', 'question': 'Which one?',
                         'options': ['a', 'b'], **waiting}
        common.write_json(sdir / 'state.json', st)


class Refusals(RouteCase):
    """The lines of the rules 1 to 3: each one is written once."""

    def test_a_story_that_merged_after_the_add(self):
        cid = self.add('1')
        self.set_done(self.flow, '1')
        for _ in range(3):
            self.route()
        self.assertEqual(self.lines(), [(cid, '1', 'refused', 'story-merged')])
        self.assertEqual(self.log(), [(f'{self.flow}.{cid}', '1')])
        self.assertEqual(changes.view(self.flow, cid)['state'], 'refused')

    def test_a_merging_story_and_a_run_that_ended(self):
        one, three = self.add('1'), self.add('3')
        self.step_state('1', 'merging')
        self.step_state('3', 'running')
        conductrec.update_story(self.flow, '3', stage='ran')
        self.route()
        self.route()
        self.assertEqual(self.lines(), [(one, '1', 'refused', 'run-finished'),
                                        (three, '3', 'refused', 'run-finished')])

    def test_a_run_that_ended_before_the_conductor_saw_it(self):
        run = self.to_run('1')
        cid = self.add('1')
        self.end(run)
        self.route()
        self.assertEqual(self.lines(), [(cid, '1', 'refused', 'run-finished')])

    def test_a_stopping_flow_refuses_each_open_change_before_the_conductor_ends(self):
        conductrec.update(self.flow, step='stories')
        one, every = self.add('1'), self.add()
        self.step_state('3', 'done')
        self.edit_flow_json(self.flow, state='stopping')
        for _ in range(2):
            self.assertEqual(self.step()['conductor'], 'quiet')
        self.assertEqual(sorted(self.lines()), [
            (one, '1', 'refused', 'flow-stopping'), (every, '1', 'refused', 'flow-stopping'),
            (every, '2', 'refused', 'flow-stopping')])  # story 3 is merged: no line
        self.assertEqual(changes.pending(self.flow), [])

    def test_a_stopping_flow_with_no_story_refuses_the_change_of_the_flow(self):
        cid = self.add()
        self.edit_flow_json(self.flow, steps={}, state='stopping')
        self.route()
        self.route()
        self.assertEqual(self.lines(), [(cid, None, 'refused', 'flow-stopping')])

    def test_a_story_that_merges_in_the_last_pass_refuses_its_change(self):
        conductrec.update(self.flow, step='stories')
        cid, conduct = self.add('1'), conductstory.advance
        self.step_state('1', 'planning')
        self.step_state('2', 'failed')
        self.step_state('3', 'failed')

        def merge(*args):
            self.step_state('1', 'done')
            return conduct(*args)
        with mock.patch.object(conductstory, 'advance', merge):
            self.assertEqual(self.step()['conductor'], 'done')
        self.assertEqual(self.lines(), [(cid, '1', 'refused', 'story-merged')])

    def test_a_stopped_or_done_flow_applies_nothing(self):
        self.add('1')
        self.add()
        before = conductrec.path(self.flow).read_bytes()
        for state in ('stopped', 'done'):
            with self.subTest(state=state):
                self.edit_flow_json(self.flow, state=state)
                self.assertEqual(self.taken(), [])
                self.assertEqual((self.lines(), self.log()), ([], []))
        self.assertEqual(conductrec.path(self.flow).read_bytes(), before)

    def test_a_flow_with_no_flow_json_or_no_change_writes_nothing(self):
        before = conductrec.path(self.flow).read_bytes()
        self.route()
        changeapply.route(self.conductor, self.record(), None)
        self.assertEqual(conductrec.path(self.flow).read_bytes(), before)
        self.assertFalse((common.flow_dir(self.flow) / changes.RECORD).exists())


class FlowChange(RouteCase):
    """A change of the flow goes to each story that is not merged, once."""

    def wanted(self):
        rec = self.record()
        return {sid: conductrec.change(rec, sid)['wanted'] for sid in ('1', '2', '3')}

    def test_it_skips_a_merged_story_and_reaches_the_others(self):
        self.set_done(self.flow, '1')
        cid = self.add()
        self.assertEqual(self.taken(), [(TEXT, '2', [cid]), (TEXT, '3', [cid])])
        self.assertEqual(self.wanted(), {'1': [], '2': [cid], '3': [cid]})
        self.assertEqual(self.lines(), [])
        before = conductrec.path(self.flow).read_bytes()
        self.taken()  # the map has it: no second write
        self.assertEqual(conductrec.path(self.flow).read_bytes(), before)

    def test_a_story_that_merges_before_it_got_the_change_is_refused(self):
        cid = self.add()
        self.taken()  # the map has it, and no story applied it yet
        changes.mark(self.flow, cid, 'applied', '2')
        changes.mark(self.flow, cid, 'applied', '3')
        self.set_done(self.flow, '1')
        self.assertEqual(self.taken(), [])
        self.assertEqual(self.lines()[2:], [(cid, '1', 'refused', 'story-merged')])
        self.assertEqual(changes.view(self.flow, cid)['state'], 'applied')

    def test_a_flow_with_no_story_left_refuses_it_as_a_whole(self):
        cid = self.add()
        for sid in ('1', '2', '3'):
            self.step_state(sid, 'done')
        self.route()
        self.route()
        self.assertEqual(self.lines(), [(cid, None, 'refused', 'story-merged')])

    def test_a_story_keeps_the_order_of_the_changes(self):
        ids = [self.add('3'), self.add(), self.add('3')]
        self.assertEqual(self.taken(), [(TEXT, '1', ids[1:2]), (TEXT, '2', ids[1:2]),
                                        (TEXT, '3', ids)])
        changes.mark(self.flow, ids[0], 'applied', '3')
        self.assertEqual(self.taken()[2], (TEXT, '3', ids[1:]))


class Kills(RouteCase):
    """A pass after a kill writes no second line and loses none."""

    def test_a_kill_between_the_flow_log_and_the_line(self):
        cid = self.add('1')
        self.set_done(self.flow, '1')
        with mock.patch.object(changes, 'mark', side_effect=Killed), self.assertRaises(Killed):
            self.route()
        self.assertEqual((self.lines(), len(self.log())), ([], 1))
        self.route()
        self.route()
        self.assertEqual(self.lines(), [(cid, '1', 'refused', 'story-merged')])
        self.assertEqual(len(self.log()), 1)

    def test_a_kill_between_the_lines_of_two_stories(self):
        cid = self.add()
        self.taken()  # the map has it, and no story applied it yet
        for sid in ('1', '2', '3'):
            self.step_state(sid, 'done')
        refuse, calls = changes.refuse, []

        def kill(flow, *args, **kwargs):
            if calls:
                raise Killed
            calls.append(args)
            refuse(flow, *args, **kwargs)
        with mock.patch.object(changes, 'refuse', kill), self.assertRaises(Killed):
            self.route()
        self.assertEqual([line[1] for line in self.lines()], ['1'])
        self.route()
        self.route()
        self.assertEqual(self.lines(), [(cid, sid, 'refused', 'story-merged')
                                        for sid in ('1', '2', '3')])

    def test_a_kill_between_the_stories_of_the_map(self):
        cid = self.add()
        update, calls = conductrec.update_change, []

        def kill(flow, sid, **fields):
            if calls:
                raise Killed
            calls.append(sid)
            return update(flow, sid, **fields)
        with mock.patch.object(conductrec, 'update_change', kill), self.assertRaises(Killed):
            self.route()
        self.assertEqual(self.taken(), [(TEXT, sid, [cid]) for sid in ('1', '2', '3')])
        rec = self.record()
        self.assertEqual([conductrec.change(rec, sid)['wanted'] for sid in ('1', '2', '3')],
                         [[cid]] * 3)


class Sessions(RouteCase):
    """The route of a story with a plan or a run session: the files of the session decide."""

    def path(self):
        """The path of the one change of story 1 in this pass, or None for a wait."""
        taken = [path for path, sid, _ in self.taken() if sid == '1']
        self.assertEqual(self.lines(), [])
        return taken[0] if taken else None

    def test_the_plan_stage(self):
        self.add('1')
        self.advance()  # the worktrees: no plan session yet
        self.assertEqual(self.path(), TEXT)
        self.advance()  # the plan sessions
        self.assertIsNone(self.path())
        plan = self.story('1')['plan_session']
        self.prompt(plan, kind='draft')
        self.assertEqual(self.path(), PLAN_SESSION)
        common.write_json(self.state / 'sessions' / plan / 'answered.json', {'prompt_id': 7})
        self.assertIsNone(self.path())  # its answer is on the way
        for waiting, path in (({'id': 8}, PLAN_SESSION),
                              ({'id': 9, 'review': {'kind': 'pick'}}, PLAN_SESSION),
                              ({'id': 10, 'login': True}, None)):
            with self.subTest(waiting=waiting):
                self.prompt(plan, **waiting)
                self.assertEqual(self.path(), path)
        self.end_plan('1')
        self.assertEqual(self.path(), PLAN_READY)
        self.advance()  # the plan check: the stage `run` with no run
        self.assertEqual((self.story('1')['stage'], self.path()), ('run', PLAN_READY))

    def test_a_plan_session_that_a_kill_left_out_of_the_record_started(self):
        self.add('1')
        self.advance()
        self.advance()
        conductrec.update_story(self.flow, '1', plan_session=None)
        self.assertIsNone(self.path())

    def test_the_run_stage(self):
        run = self.to_run('1')
        self.add('1')
        self.assertEqual(self.path(), RUN)
        self.prompt(run)
        self.assertIsNone(self.path())
        self.end(run, status='failed')  # conductfail owns it
        self.assertIsNone(self.path())
        self.resume(run, 'run')  # the newest session of the chain counts
        self.assertEqual(self.path(), RUN)

    def test_a_ready_plan_whose_session_is_in_flow_json_is_no_run(self):
        self.add('1')
        self.advance()
        self.advance()
        self.end_plan('1')
        self.advance()  # the plan check
        # `AP resume` of a plan session writes the new session into the story of flow.json
        flows.record_step(self.flow, '1', session=self.story('1')['plan_session'])
        self.assertEqual((self.states()['1'], self.path()), ('planning', PLAN_READY))

    def test_a_run_that_the_user_stopped_waits_for_the_resume(self):
        run = self.to_run('1')
        self.add('1')
        self.end(run, status='stopped')
        self.assertIsNone(self.path())
        self.advance()
        self.assertEqual(self.story('1')['ask']['why'], 'run-stopped')
        self.resume(run, 'run')
        self.assertIsNone(self.path())  # its question is still open
        self.advance()
        self.assertIsNone(self.story('1')['ask'])
        self.assertEqual(self.path(), RUN)

    def test_a_run_that_is_not_in_the_story_record_yet_started(self):
        self.to_run('1')
        self.add('1')
        conductrec.update_story(self.flow, '1', run_session=None)
        self.assertEqual(self.path(), RUN)  # flow.json names it
        with mock.patch.object(conductheal, 'open_run_journal', return_value={'key': '1'}):
            self.assertIsNone(self.path())  # its start goes on

    def test_a_failed_story_gets_the_change_when_it_is_queued_again(self):
        self.add('1')
        self.advance()
        flows.set_step(self.flow, '1', 'failed', reason='by hand')
        self.assertIsNone(self.path())
        self.advance()
        self.assertEqual((self.story('1')['stage'], self.path()), ('ended', None))
        flows.set_step(self.flow, '1', 'queued', reason='a retry of the user')
        self.assertEqual(self.path(), TEXT)


class StoryText(RouteCase):
    """The path TEXT: the text that `plan` gets holds the changes of a story that did not start."""

    def setUp(self):
        super().setUp()
        self.prompts = []  # (story, the text of the runner) of each start of a plan session
        for target, name, value in ((plancmd, 'start_plan', START_PLAN),
                                    (sessions, 'require_setup', mock.Mock()),
                                    (sessions, 'start_session', self.start_session)):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.design = self.repo / story_tests.EPIC
        self.before = self.design.read_bytes()
        conductrec.update(self.flow, step='stories')

    def start_session(self, kind, target, cli_args, max_restarts, flow, extra, prompt, report):
        sid = extra['step']
        self.prompts.append((sid, prompt))
        self.assertNotIn(changes.BLOCK, target)
        return {'session': self.session(self.new_id(kind, sid), kind, sid, Path.cwd())}

    def brief(self, sid):
        return flows.step_description(self.flow, sid)[0]

    def block(self, *ids):
        texts = ' '.join(f'({cid}) Add a column to the list' for cid in ids)
        return f'Changes asked by the user: {texts}'

    def passes(self, count=2):
        """Passes of the conductor; each one reads its files again."""
        for _ in range(count):
            self.assertIsNone(self.step())

    def test_a_change_of_a_queued_story(self):
        cid = self.add('1')
        self.passes(3)
        self.assertEqual(sorted(self.prompts), [('1', f'{self.brief("1")} {self.block(cid)}'),
                                                ('3', self.brief('3'))])  # no change: as before
        self.assertEqual(self.lines(), [(cid, '1', 'applied', None)])
        found = changes.view(self.flow, cid)
        self.assertEqual((found['state'], found['task']), ('applied', None))
        self.assertEqual(self.design.read_bytes(), self.before)

    def test_a_change_of_the_flow_reaches_also_a_story_that_starts_later(self):
        cid = self.add()
        self.passes()
        self.assertEqual(sorted(sid for sid, _ in self.prompts), ['1', '3'])
        self.assertEqual(sorted(self.lines()), [(cid, sid, 'applied', None)
                                                for sid in ('1', '2', '3')])
        later = self.add('2')  # story 2 waits for story 1
        self.set_done(self.flow, '1')
        self.passes()
        self.assertEqual(dict(self.prompts), {
            '1': f'{self.brief("1")} {self.block(cid)}', '3': f'{self.brief("3")} {self.block(cid)}',
            '2': f'{self.brief("2")} {self.block(cid, later)}'})
        self.assertEqual(len(self.lines()), 4)
        self.assertEqual(self.design.read_bytes(), self.before)

    def test_a_change_in_the_worktree_stage(self):
        self.passes(1)  # the worktrees are open, and no plan session started
        cid = self.add('1')
        self.passes(1)
        self.assertEqual(dict(self.prompts)['1'], f'{self.brief("1")} {self.block(cid)}')

    def test_a_change_after_the_start_of_the_plan_is_not_applied_here(self):
        self.passes()
        cid = self.add('1')
        self.passes()
        self.assertEqual((self.lines(), len(self.prompts)), ([], 2))
        self.assertEqual(changes.view(self.flow, cid)['state'], 'recorded')

    def test_a_kill_between_the_line_and_the_plan_loses_no_change(self):
        one, two = self.add('1'), self.add('1')
        mark, calls = changes.mark, []

        def kill(*args, **kwargs):
            if calls:
                raise Killed
            calls.append(args)
            mark(*args, **kwargs)
        with mock.patch.object(changes, 'mark', kill), self.assertRaises(Killed):
            self.step()
        self.assertEqual(self.lines(), [(one, '1', 'applied', None)])
        self.passes(1)
        with mock.patch.object(sessions, 'start_session', side_effect=Killed), \
                self.assertRaises(Killed):
            self.step()
        self.passes()
        self.assertEqual(self.lines(), [(one, '1', 'applied', None), (two, '1', 'applied', None)])
        self.assertEqual([text for sid, text in self.prompts if sid == '1'],
                         [f'{self.brief("1")} {self.block(one, two)}'])

    def test_a_second_try_after_a_failed_start_gives_the_same_text(self):
        cid = self.add('1')
        self.passes(1)
        with mock.patch.object(sessions, 'start_session', side_effect=OSError('no disk')), \
                contextlib.redirect_stdout(io.StringIO()):
            self.passes(1)
        self.assertEqual(self.prompts, [])
        for q in self.story_asks():
            self.answer(q, 'Try again')
        self.passes(3)
        self.assertEqual(dict(self.prompts)['1'], f'{self.brief("1")} {self.block(cid)}')
        self.assertEqual(self.lines(), [(cid, '1', 'applied', None)])

    def queued_again(self, state):
        """A change that waits while the story is `state`, and the new plan after the queue."""
        first = self.add('3')
        self.passes()
        flows.set_step(self.flow, '3', state, reason='by hand')
        self.passes(1)
        cid = self.add('3')
        self.passes()
        self.assertEqual(self.lines(), [(first, '3', 'applied', None)])  # it waits for the queue
        flows.set_step(self.flow, '3', 'queued', reason='a retry of the user')
        self.passes(3)
        self.assertEqual(self.lines()[1:], [(cid, '3', 'applied', None)])
        # the new plan knows nothing of the old one: it gets the first change again
        self.assertEqual([text for sid, text in self.prompts if sid == '3'],
                         [f'{self.brief("3")} {self.block(first)}',
                          f'{self.brief("3")} {self.block(first, cid)}'])

    def test_a_failed_story_that_is_queued_again(self):
        self.queued_again('failed')

    def test_a_blocked_story_that_is_queued_again(self):
        self.queued_again('blocked')

    def test_a_story_that_is_queued_again_after_the_conductor_ended(self):
        self.passes()
        cid = self.add('1')
        for sid in ('1', '3'):
            flows.set_step(self.flow, sid, 'failed', reason='by hand')
        flows.set_step(self.flow, '2', 'blocked', reason='it needs story 1')
        self.assertEqual(self.step()['conductor'], 'done')
        self.assertEqual(self.lines(), [])  # no conductor, and the story can come back
        flows.set_step(self.flow, '1', 'queued', reason='a retry of the user')
        made = steps.open_step(self.flow, '1')
        with decide.in_folder(made['worktree']):
            plancmd.start_plan(self.flow, '1')  # `AP plan --step 1` of the user
        self.assertEqual(self.prompts[-1], ('1', f'{self.brief("1")} {self.block(cid)}'))
        self.assertEqual(self.lines(), [(cid, '1', 'applied', None)])

    def test_a_plan_by_hand_takes_no_change_from_a_conductor_at_work(self):
        self.passes()
        cid = self.add('1')
        changes.take_open(self.flow, '1')
        self.assertEqual((self.lines(), changes.view(self.flow, cid)['state']), ([], 'recorded'))

    def test_a_change_that_the_old_plan_got_as_a_task_is_in_the_new_plan(self):
        self.passes()
        cid = self.add('1')
        changes.mark(self.flow, cid, 'applied', '1', task=3)  # as the path of a running run does
        flows.set_step(self.flow, '1', 'failed', reason='by hand')
        self.passes(1)
        flows.set_step(self.flow, '1', 'queued', reason='a retry of the user')
        self.passes(3)
        self.assertEqual([text for sid, text in self.prompts if sid == '1'],
                         [self.brief('1'), f'{self.brief("1")} {self.block(cid)}'])

    def test_a_plan_session_that_the_conductor_adopts_got_the_old_text(self):
        made = steps.open_step(self.flow, '1')  # a chat worker started it before the conductor
        old = self.session(self.new_id('plan', '1'), 'plan', '1', made['worktree'])
        self.step_state('1', 'queued')
        cid = self.add('1')
        self.passes(3)
        self.assertEqual(self.story('1')['plan_session'], old)
        self.assertEqual([sid for sid, _ in self.prompts], ['3'])
        self.assertEqual(self.lines(), [])  # the path of the plan session applies it
        self.assertEqual(changes.view(self.flow, cid)['state'], 'recorded')


class DraftTests:
    """The draft of a session gets the open changes as `revise` feedback, in place of the question
    to the user. The tests of both kinds of session; a class sets `sup`, `name` and `STORY`."""

    STORY = None     # the story of the changes and of their lines (None: the flow)
    QUESTION = None  # the queue question of the draft

    def ask(self, prompt):
        self.sup.handle_prompt(dict(prompt))
        return self.waiting()

    def waiting(self):
        return common.read_json(self.sup.sdir / 'state.json').get('waiting')

    def draft(self, text='# Draft'):
        """The runner shows a draft with this text."""
        (self.sup.sdir / 'draft.md').write_text(text, encoding='utf-8')
        return self.ask({'kind': 'draft', 'question': 'Accept this draft?',
                         'actions': ['accept', 'revise', 'edited', 'reject'],
                         'draft_file': str(self.sup.sdir / 'draft.md'), 'problems_file': None})

    def sends(self):
        found = [common.read_json(p) for p in sorted((self.sup.sdir / 'inbox').glob('*.json'))]
        return [m for m in found if 'send' in m]

    def got(self):
        """Each text that the runner got."""
        return [call[0][0].decode() for call in self.sup.proc.stdin.write.call_args_list]

    def passes(self, count=1):
        for _ in range(count):
            self.assertIsNone(self.step())

    def drafts(self):
        return [q for q in flows.flow_questions(self.flow) if q['kind'] == 'draft']

    def change_lines(self):
        return [(line['id'], line['story'], line['state'], line['task'])
                for line in changes.lines(self.flow) if 'text' not in line]

    def new(self, text='Add a column to the list'):
        return changes.add(self.flow, self.STORY, text)['id']

    def applied(self, *ids):
        return [(cid, self.STORY, 'applied', None) for cid in ids]

    def feedback(self, *ids, text='Add a column to the list'):
        return '2\nChanges asked by the user: ' + ' '.join(f'({c}) {text}' for c in ids) + '\n'

    def test_the_draft_gets_the_changes_once_and_the_next_one_goes_to_the_user(self):
        one, two = self.new('Add a column:\n- name\n- date'), self.new('Sort the list')
        w = self.draft()
        self.passes(3)  # the answer waits in the inbox: no second one
        [message] = self.sends()
        self.assertEqual((message['send'], message['by'], message['prompt_id']), (
            f'2\nChanges asked by the user: ({one}) Add a column: - name - date ({two}) Sort the '
            'list\n', 'autopilot', w['id']))
        for field in ('summary', 'reason'):  # they are outputs: ids only
            self.assertIn(f'{one}, {two}', message[field])
            self.assertNotIn('column', message[field])
        self.assertEqual(self.record()['handled'][conductprompt.handled_key(self.name, w)],
                         changeapply.CHANGE)
        self.assertEqual((self.drafts(), self.change_lines()), ([], []))  # not with the runner yet
        self.sup.process_inbox()
        self.assertEqual(self.got(), [message['send']])
        self.passes(2)
        self.assertEqual(self.change_lines(), self.applied(one, two))
        self.assertEqual(changes.pending(self.flow, self.STORY), [])
        w = self.draft('# Draft 2')
        self.passes(2)
        [q] = self.drafts()
        self.assertEqual((q['question'], q['session'], q['prompt_id'], q['state']),
                         (self.QUESTION, self.name, w['id'], 'open'))
        self.assertEqual((self.sends(), len(self.change_lines())), ([], 2))

    def test_a_draft_that_the_user_was_asked_about_is_not_changed(self):
        self.draft()
        self.passes()
        [q] = self.drafts()
        cid = self.new()
        self.passes(2)
        conductrec.update(self.flow, handled={})  # a kill before the record write: it is found
        self.passes(2)
        self.assertEqual((self.sends(), self.change_lines()), ([], []))
        self.assertEqual([x['qid'] for x in self.drafts()], [q['qid']])
        questions.answer(q['qid'], action='revise', text='Use less text')
        self.passes()
        self.sup.process_inbox()
        self.passes()
        self.assertEqual((self.got(), self.change_lines()), (['2\nUse less text\n'], []))
        self.draft('# Draft 2')  # the next draft has no question yet
        self.passes()
        self.assertEqual([m['send'] for m in self.sends()], [self.feedback(cid)])
        self.assertEqual(len(self.drafts()), 1)

    def test_a_kill_after_the_post_gives_no_second_answer(self):
        cid = self.new()
        self.draft()
        with mock.patch.object(conductprompt, 'remember', side_effect=Killed), \
                self.assertRaises(Killed):
            self.step()
        self.passes(2)
        self.assertEqual(len(self.sends()), 1)
        self.sup.process_inbox()
        with mock.patch.object(changes, 'mark', side_effect=Killed), self.assertRaises(Killed):
            self.step()
        self.assertEqual(self.change_lines(), [])
        self.draft('# Draft 2')  # it comes before the restart: the receipt proves the first answer
        self.passes(2)
        self.assertEqual((self.got(), self.sends()), ([self.feedback(cid)], []))
        self.assertEqual(self.change_lines(), self.applied(cid))
        self.assertEqual(len(self.drafts()), 1)

    def test_an_answer_that_no_runner_got_loses_no_change(self):
        cid = self.new()
        w = self.draft()
        self.passes()
        answers.post_answer(self.sup.sdir, w, '1\n', 'accept', 'user')  # a race: this one wins
        mine, other = sorted((self.sup.sdir / 'inbox').glob('*.json'))
        mine.rename(other.with_name('9' * 20 + '.json'))
        self.sup.process_inbox()
        self.passes()
        self.assertEqual((self.got(), self.change_lines()), (['1\n'], []))
        self.draft('# Draft 2')
        self.passes()
        self.sup.process_inbox()
        self.passes()
        self.assertEqual((self.got()[1:], self.change_lines()),
                         ([self.feedback(cid)], self.applied(cid)))

    def test_a_busy_prompt_waits_for_the_next_pass_and_asks_nobody(self):
        cid = self.new()
        self.draft()
        with mock.patch.object(changeapply, 'answer_lock', side_effect=common.LockTimeout('x')):
            self.passes(2)
        self.assertEqual((self.sends(), self.drafts(), self.change_lines()), ([], [], []))
        self.passes()
        self.assertEqual([m['send'] for m in self.sends()], [self.feedback(cid)])

    def test_changes_that_do_not_fit_in_one_answer_go_to_the_next_draft(self):
        text = 'x' * 3000
        ids = [self.new(text) for _ in range(2)]
        for n, cid in enumerate(ids):
            self.draft(f'# Draft {n}')
            self.passes()
            self.sup.process_inbox()
            self.passes()
            self.assertEqual(self.got()[n:], [self.feedback(cid, text=text)])  # no cut
        self.assertEqual(self.change_lines(), self.applied(*ids))

    def test_a_question_prompt_leaves_the_change_open(self):
        cid = self.new()
        self.ask(CHOICE)
        self.passes(2)
        [folder] = [d for d in decide.decisions_dir(self.flow).iterdir()
                    if decide.ID_RE.fullmatch(d.name)]
        self.assertIn(f'Changes asked by the user: ({cid}) Add a column to the list',
                      (folder / 'job.md').read_text(encoding='utf-8'))
        self.assertEqual((self.sends(), self.change_lines()), ([], []))
        self.assertEqual(changes.view(self.flow, cid)['state'], 'recorded')


class PlanSession(DraftTests, RouteCase):
    """The path PLAN_SESSION: the plan session of story 1."""

    STORY, QUESTION = '1', 'Accept the plan draft?'

    def setUp(self):
        super().setUp()
        conductrec.update(self.flow, step='stories')
        self.passes(2)  # the worktrees and the plan sessions
        self.name = self.story('1')['plan_session']
        self.sup = self.supervisor(self.name)

    def supervisor(self, name):
        sup = supervisor.Supervisor(self.state / 'sessions' / name)
        self.addCleanup(sup.log.close)
        sup.proc = FakeProc()
        sup.save()
        return sup

    def test_a_change_of_the_flow_is_applied_for_this_story_only(self):
        cid = changes.add(self.flow, None, 'Add a column to the list')['id']
        self.draft()
        self.passes()
        self.sup.process_inbox()
        self.passes()
        self.assertEqual(self.got(), [self.feedback(cid)])
        self.assertEqual(sorted(self.change_lines()), [
            (cid, '1', 'applied', None), (cid, '2', 'applied', None)])  # 2: its story text
        self.assertEqual(changes.view(self.flow, cid)['state'], 'applying')  # story 3 plans

    def test_a_change_of_another_story_does_not_touch_the_draft(self):
        changes.add(self.flow, '3', 'Add a column to the list')
        self.draft()
        self.passes()
        self.assertEqual((self.sends(), len(self.drafts())), ([], 1))

    def test_an_accepted_draft_leaves_the_change_to_the_ready_plan(self):
        self.draft()
        self.passes()
        cid = self.new()
        questions.answer(self.drafts()[0]['qid'], action='accept')
        self.sup.process_inbox()
        self.end_plan('1')
        self.assertEqual([t for t in self.taken() if t[1] == '1'], [(PLAN_READY, '1', [cid])])
        self.assertEqual(self.change_lines(), [])

    def test_a_kill_before_the_line_and_a_plan_that_ended_apply_it_once(self):
        cid = self.new()
        self.draft()
        self.passes()
        self.sup.process_inbox()  # no conductor lives now, and the plan goes on to its end
        self.end_plan('1')
        self.assertEqual([t for t in self.taken() if t[1] == '1'], [])  # no second path
        self.assertEqual(self.change_lines(), self.applied(cid))

    def test_a_resumed_session_gets_the_change_only_when_the_old_one_did_not(self):
        for delivered in (True, False):
            with self.subTest(delivered=delivered):
                cid, old = self.new(), self.name
                self.draft()
                self.passes()
                if delivered:
                    self.sup.process_inbox()
                self.end(old, status='stopped')
                self.name = self.resume(old, 'plan')
                self.sup = self.supervisor(self.name)
                self.draft()
                self.passes()
                self.assertEqual(len(self.sends()), 0 if delivered else 1)
                self.assertEqual(self.change_lines()[-1:] == self.applied(cid), delivered)
                if delivered:  # the user answers the draft of the resumed session
                    questions.answer(self.drafts()[-1]['qid'], action='revise', text='Shorter')
                    self.sup.process_inbox()
                    continue
                self.sup.process_inbox()  # the receipt is in the log of the resumed session
                self.passes()
                self.assertEqual((self.got(), self.change_lines()[-1:]),
                                 ([self.feedback(cid)], self.applied(cid)))
                asked = len(self.drafts())
                self.draft('# The next draft')
                self.passes()
                self.assertEqual((len(self.sends()), len(self.drafts())), (0, asked + 1))

    def test_a_stopping_flow_posts_no_answer(self):
        self.new()
        w = self.draft()
        self.edit_flow_json(self.flow, state='stopping')
        self.assertFalse(changeapply.revise_draft(self.flow, self.name, w, self.record(),
                                                  conductprompt.PLAN))
        self.assertEqual(self.sends(), [])


class DesignSession(DraftTests, story_tests.conductor_tests.ConductCase):
    """The design session of the flow: the stories do not exist yet."""

    QUESTION, name = 'Accept the epic draft?', SID

    def setUp(self):
        super().setUp()
        key = mock.patch.object(timing, 'driver_steps', return_value=True)
        key.start()
        self.addCleanup(key.stop)

    def new_design(self):
        """The design session ends with no file, and the user starts the design again."""
        self.finish(result=False)
        self.passes()
        [q] = self.driver_asks()
        questions.answer(q['qid'], choice=q['options'].index('Start the design again') + 1)

    def test_a_change_after_the_accepted_draft_goes_to_each_story(self):
        self.draft()
        self.passes()
        questions.answer(self.drafts()[0]['qid'], action='accept')
        self.sup.process_inbox()
        cid = self.new()
        q = self.to_review()
        questions.answer(q['qid'], choice=1)
        self.passes(2)  # design start
        self.assertEqual((self.got(), self.change_lines()), (['1\n'], []))
        with mock.patch.object(conductstory, 'conduct', return_value=None):
            self.passes()
        steps_now = flows.load_flow(self.flow)['steps']
        self.assertEqual(self.change_lines(), [(cid, sid, 'applied', None) for sid in steps_now])
        for sid in steps_now:
            self.assertIn(f'({cid})', changes.story_block(self.flow, sid))

    def test_a_change_that_the_design_session_got_is_in_no_story_text(self):
        cid = self.new()
        self.draft()
        self.passes()
        self.sup.process_inbox()
        q = self.to_review()
        self.assertEqual(self.change_lines(), self.applied(cid))
        questions.answer(q['qid'], choice=1)
        self.passes(2)
        with mock.patch.object(conductstory, 'conduct', return_value=None):
            self.passes()
        self.assertEqual(self.change_lines(), self.applied(cid))
        self.assertEqual(changes.story_block(self.flow, '1'), '')  # the epic has it

    def test_a_new_design_session_gets_the_changes_of_the_old_one(self):
        cid = self.new()
        self.draft()
        self.passes()
        self.sup.process_inbox()
        self.passes()
        self.assertEqual(self.change_lines(), self.applied(cid))
        self.new_design()
        edit = conductrec.edit
        with mock.patch.object(conductrec, 'edit', side_effect=Killed), \
                self.assertRaises(Killed):
            self.step()
        self.assertIs(conductrec.edit, edit)
        self.passes()  # a kill between the two writes opens it once
        self.assertEqual(self.change_lines(), [*self.applied(cid), (cid, None, 'recorded', None)])
        self.name = '20261210-110000-plan-e2e2'
        self.creates.append(self.name)
        self.passes(2)
        self.assertEqual(self.change_lines()[2:], [])  # the receipt of the old one does not count
        self.sup = supervisor.Supervisor(self.state / 'sessions' / self.name)
        self.addCleanup(self.sup.log.close)
        self.sup.proc = FakeProc()
        self.draft()
        self.passes()
        self.sup.process_inbox()
        self.passes()
        self.assertEqual((self.got(), self.change_lines()[2:]),
                         ([self.feedback(cid)], self.applied(cid)))


class Owned(RouteCase):
    """A batch of changes owns its story: the stages of the story wait."""

    def batch(self, **fields):
        """The run of story 1, stopped by a batch that is in progress."""
        run = self.to_run('1')
        cid = self.add('1')
        conductrec.update_change(self.flow, '1', wanted=[cid], batch=[cid], phase='stopping',
                                 session=run, **fields)
        self.end(run, status='stopped')
        return cid

    def test_an_owned_story_gets_no_run_stopped_question(self):
        cid = self.batch()
        self.assertTrue(changeapply.owns(self.flow, '1'))
        self.assertFalse(changeapply.owns(self.flow, '3'))
        self.advance()
        self.assertEqual((self.story_asks(), self.story('1')['ask']), ([], None))
        self.assertEqual(self.taken(), [(RUN, '1', [cid])])  # the batch goes on
        conductrec.update_change(self.flow, '1', phase=None)
        self.advance()
        self.assertEqual(self.story('1')['ask']['why'], 'run-stopped')

    def test_a_batch_with_no_stopped_run_goes_on_at_the_ready_plan(self):
        cid = self.batch()
        conductrec.update_change(self.flow, '1', phase='revising', session=None)
        self.assertEqual(self.taken(), [(PLAN_READY, '1', [cid])])

    def test_a_story_that_is_queued_again_ends_its_batch(self):
        cid = self.batch(done=['c9'], refs={'c9': 'ref'})
        self.step_state('1', 'queued')
        self.assertEqual(self.taken(), [(TEXT, '1', [cid])])
        entry = conductrec.change(self.record(), '1')
        self.assertEqual((entry['phase'], entry['batch'], entry['session'], entry['done']),
                         (None, [], None, []))
        # the next decision of the same plan must not take an old one
        self.assertEqual((entry['wanted'], entry['refs']), ([cid], {'c9': 'ref'}))
        self.assertIsNone(self.advance())
        self.assertEqual(self.opens.count('1'), 2)  # its stages start again
        self.assertEqual(self.story('1')['run_session'], None)

    def test_a_merge_or_a_flow_stop_ends_the_batch_and_refuses_its_change(self):
        for sid_state, flow_state, reason in (('done', 'active', 'story-merged'),
                                              ('running', 'stopping', 'flow-stopping')):
            with self.subTest(reason=reason):
                conductrec.update_change(self.flow, '3', phase=None)
                cid = self.add('3')
                conductrec.update_story(self.flow, '3', stage='run', run_session='gone')
                conductrec.update_change(self.flow, '3', batch=[cid], phase='revising',
                                         session='gone')
                self.step_state('3', sid_state)
                self.edit_flow_json(self.flow, state=flow_state)
                self.route()
                self.assertFalse(changeapply.owns(self.flow, '3'))
                self.assertEqual(self.lines()[-1], (cid, '3', 'refused', reason))
                self.step_state('3', 'running')


class Wiring(RouteCase):
    """The place of the router in the pass of the conductor."""

    def test_the_router_runs_before_the_stages_of_the_stories(self):
        conductrec.update(self.flow, step='stories')
        calls = mock.Mock()
        calls.conduct.return_value = None
        with mock.patch.object(changeapply, 'route', calls.route), \
                mock.patch.object(conductstory, 'conduct', calls.conduct):
            self.assertIsNone(self.step())
        self.assertEqual([call[0] for call in calls.mock_calls], ['route', 'conduct'])
        self.assertIs(calls.route.call_args[0][0], self.conductor)

    def test_the_design_stage_routes_nothing(self):
        conductrec.update(self.flow, step='session')
        with mock.patch.object(changeapply, 'route') as route:
            self.step()
        route.assert_not_called()

    def test_a_plan_session_with_no_draft_leaves_the_change_recorded(self):
        conductrec.update(self.flow, step='stories')
        for _ in range(2):
            self.assertIsNone(self.step())  # the stories go on to their plan sessions
        cid = self.add('1')
        for _ in range(2):
            self.assertIsNone(self.step())
        self.assertEqual(sorted(sid for sid, _, _ in self.plans), ['1', '3'])
        self.assertEqual((self.lines(), changes.view(self.flow, cid)['state']), ([], 'recorded'))
        self.assertEqual(flows.flow_questions(self.flow), [])


if __name__ == '__main__':
    unittest.main()
