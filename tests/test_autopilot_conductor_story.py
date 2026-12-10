"""conductstory: the story stages of the conductor (Story 11).

The classes start no process. They call `conductstory.advance` in this process over the fixture of
test_autopilot_conductor: a complex flow, a conductor object and `design start` as a fake that
queues the stories of the epic. The epic has three stories: A (1), B (2, needs A) and C (3).
`steps.open_step`, `plancmd.start_plan` and `runcmd.start_run` are fakes that write the session
folders by hand, as the real ones do through the supervisor. A plan session that shows a prompt is
a `Supervisor` object with a fake runner. `wake.deliver` refuses each call.
"""
import contextlib
import io
import os
from pathlib import Path
import re
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)
from autopilot_driver import (  # noqa: E402
    common, conductprompt, conductrec, conductstory, flows, plancmd, questions, runcmd, steps,
    supervisor, timing)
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


class StoryCase(conductor_tests.ConductCase):
    """The flow after `design start`: three queued stories, fake starts of the story stages."""

    def setUp(self):
        super().setUp()
        self.opens, self.plans, self.runs = [], [], []
        self.open_error = None
        self.sups = {}
        for target, name, value in ((steps, 'open_step', self.fake_open),
                                    (plancmd, 'start_plan', self.fake_plan),
                                    (runcmd, 'start_run', self.fake_run)):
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
                  no_context=False):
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
        run = self.to_run('1')  # the fixture makes wake.deliver raise
        self.end(run)
        self.advance()
        self.assertEqual(self.story('1')['stage'], 'ran')


class Restarts(StoryCase):
    """A kill between a start and the record write starts nothing twice."""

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

    def answer(self, q, option):
        questions.answer(q['qid'], choice=q['options'].index(option) + 1)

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


if __name__ == '__main__':
    unittest.main()
