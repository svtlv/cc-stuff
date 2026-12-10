"""Story 13: the router of the change requests (`changeapply`).

`Target` checks the pure function `target_of`. The other classes start no process: they call
`changeapply.route`, `conductstory.advance` and `Conductor.step` in this process over the fixture of
test_autopilot_conductor_story: a complex flow after `design start` with the stories 1, 2 (it needs
1) and 3, and fake starts of their stages. `StoryText` tests the path of a story that did not start
with the real `plancmd.start_plan`. The other paths of a change are stubs or mocks here: only the
choice of the path and the refusals are tested.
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
    changeapply, changes, common, conductheal, conductrec, conductstory, flows, plancmd, sessions,
    steps, timing)
from autopilot_driver.changeapply import (  # noqa: E402
    PLAN_READY, PLAN_SESSION, REFUSED, RUN, TEXT, WAIT, Session, target_of)
import test_autopilot_conductor_story as story_tests  # noqa: E402  (no test runs twice)
from test_autopilot_conductor_prompt import Killed  # noqa: E402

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
        self.assertIsNone(changeapply.route(self.conductor, self.record(), info))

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
    """The place of the router in the pass of the conductor, and the stubs."""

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

    def test_each_stub_leaves_the_change_recorded(self):
        conductrec.update(self.flow, step='stories')
        for _ in range(2):
            self.assertIsNone(self.step())  # the stories go on to their plan sessions
        cid = self.add('1')
        for _ in range(2):
            self.assertIsNone(self.step())
        self.assertEqual(sorted(sid for sid, _, _ in self.plans), ['1', '3'])
        self.assertEqual((self.lines(), changes.view(self.flow, cid)['state']), ([], 'recorded'))
        self.assertEqual(flows.flow_questions(self.flow), [])
        for path in (PLAN_SESSION, PLAN_READY, RUN):
            with self.subTest(path=path):
                self.assertIs(getattr(changeapply, PATHS[path])(self.conductor, {}, '1', []),
                              False)


if __name__ == '__main__':
    unittest.main()
