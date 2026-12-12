"""flow recover: the one action that continues each lost part of a flow after a kill.

A lost worker is a claim with no lease for the watch gap. A lost session is a fake one whose
supervisor pid is dead. Nothing here starts a runner, except the real operations that the tests
of FinishOp kill; those use the fixtures and the fake runner of test_autopilot_kill.
"""
import contextlib
import io
import json
import os
from pathlib import Path
import re
import shlex
import sys
import unittest
import unittest.mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'autopilot/skills/autopilot/scripts'
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)
from autopilot_driver import (  # noqa: E402
    account, acctswitch, chataccount, cli, common, conductrec, delivery, flows, handoff, journal,
    questions, recover, recovertext, timing, uncommitted)
import autopilot_ready  # noqa: E402
import test_autopilot_kill as kill  # noqa: E402  (a module import: its tests do not run twice)
import test_autopilot_resume as resumes  # noqa: E402
from test_autopilot_flows import DESIGN, git  # noqa: E402
from test_autopilot_flowwatch import FlowState, dead_pid  # noqa: E402
from test_autopilot_questions import default_policy  # noqa: E402
from test_autopilot_steps import SMALL  # noqa: E402

ACTIONS = ('finish-op', 'watch', 'resume', 'blocked', 'continue', 'new-worker')
PLAN = 'docs/plans/20261201-story.md'
OPEN_PLAN = '# Plan: story\n\n### Task 1: first\n- [ ] a\n\n### Task 2: second\n- [ ] b\n'
TICKED_PLAN = OPEN_PLAN.replace('- [ ] a', '- [x] a')


def files_of(folder):
    """Every file and folder below folder, with its bytes. The lock of the maintenance that Git
    starts in the background after a commit comes and goes by itself: it does not count."""
    return {str(p): p.read_bytes() if p.is_file() else None for p in sorted(folder.rglob('*'))
            if p.name != 'maintenance.lock'}


def ap_words(command):
    """The arguments of an AP command; they must be a command line that the driver takes."""
    name, *words = shlex.split(command)
    assert name == 'AP', command
    cli.build_parser().parse_args(words)
    return words


class Recover(FlowState):
    """A flow, its claims, its sessions (no supervisor) and its journals, in this process."""

    def setUp(self):
        super().setUp()
        default_policy(self)
        self.dead, self.n, self.gone = dead_pid(), 0, set()

    def simple(self):
        return flows.start_flow('simple', 'add caching', str(self.repo))['flow']

    def epic(self, *done, text=SMALL):
        """A complex flow with its epic branch recorded; the stories done are merged."""
        flow = self.design_flow(text)
        self.edit_flow_json(flow, stage='steps', epic={
            'branch': 'epic/digest', 'worktree': str(self.repo), 'base': self.branch})
        self.set_done(flow, *done)
        return flow

    def story(self, flow, sid, state, **fields):
        """Put a story in a state, with more fields of its record."""
        info = self.flow_json(flow)
        info['steps'][sid].update(state=state, **fields)
        self.edit_flow_json(flow, steps=info['steps'])

    def claim(self, flow, worker, stage, step=None, lost=True):
        flows.claim(flow, worker, stage, step)
        if lost:
            self.lose(flow, worker)

    def lose(self, flow, worker, quiet=common.WATCH_GAP_S + 60):
        """The worker is gone: its claim and its lease are older than the watch gap (or `quiet`
        seconds old)."""
        self.gone.add(worker)
        old = common.now() - quiet
        info = self.flow_json(flow)
        info['workers'][worker].update(claimed=old, renewed=old)
        self.edit_flow_json(flow, workers=info['workers'])
        lease = flows.lease_file(flow, worker)
        common.write_json(lease, dict(common.read_json(lease), t=old, pid=self.dead))

    def add_session(self, flow, kind='run', status='running', live=False, step=None, plan=None,
                    age=600, **meta):
        """A session of the flow that started age seconds ago; its name."""
        self.n += 1
        started = common.now() - age
        sdir = self.make_session(
            flow, f'20261201-1000{self.n:02d}-{kind}-{self.n:04x}', step=step, status=status,
            pid=None if live else self.dead, started=started, kind=kind, created=started,
            argv=['ralphex', PLAN], cli_args=[],
            **{'target': PLAN if kind == 'run' else 'add caching', **meta})
        if plan:
            self.change(sdir.name, 'state.json', plan_file=plan)
        return sdir.name

    def sdir(self, name):
        return self.state / 'sessions' / name

    def change(self, name, file, **fields):
        """Change fields of state.json or session.json of a session."""
        path = self.sdir(name) / file
        common.write_json(path, dict(common.read_json(path), **fields))

    def add_op(self, flow, kind, key=None, params=None, steps=('one', 'two'), done=('one',),
               data=None, session=None):
        """An operation that a kill stopped after its steps done; the path of its journal."""
        folder = journal.ops_dir(sdir=self.sdir(session)) if session \
            else journal.ops_dir(flow=flow)
        with journal.op_lock(folder, kind, key):
            j = journal.begin(folder, kind, key, params=params, steps=steps, data=data)
            for name in done:
                j.step(name, lambda: {})
        return folder / (f'{kind}-{key}.json' if key else f'{kind}.json')

    def ask(self, flow, sender, decision, **kw):
        text = kw.pop('question', 'What now?')
        if kw.get('kind') != 'draft':
            kw.setdefault('options', ['one', 'two'])
        kw.setdefault('recommend', 1)
        qid = questions.add(flow, sender, text, 'it is needed', decision, **kw)['qid']
        if sender in self.gone:
            self.lose(flow, sender)  # its question renewed its lease
        return qid

    def recover(self, flow):
        """recover.plan, with the rules that hold for every result."""
        before = files_of(self.state), files_of(self.repo)
        out = recover.plan(flow)
        text = recovertext.recover_text(out)
        self.assertEqual((files_of(self.state), files_of(self.repo)), before)  # it only reads
        json.dumps(out)
        parts = [i['step'] for i in out['items']
                 if not (i['worker'] == recover.ORCHESTRATOR and i['action'] == 'finish-op')]
        self.assertEqual(len(parts), len(set(parts)), 'a part of the flow has two items')
        self.assertEqual(bool(out['items']), out['why'] is None)
        for item in out['items']:
            self.assertIn(item['action'], ACTIONS)
            self.assertEqual(text.count(f"{item['action'].upper()} "), sum(
                i['action'] == item['action'] for i in out['items']), text)
            if item['action'] != 'blocked' and item['worker'] != recover.ORCHESTRATOR:
                self.assertIn(item['stage'], flows.STAGES)
            self.assertIn(f"stage {item['stage']}", item['brief']['text'])
            if item['action'] == 'blocked':
                self.assertIsNone(item['command'])
                self.assertTrue(item['user_step'])
                continue
            self.assertNotIn('\n', item['command'])
            self.assertIn(f"run: {item['command']}", item['brief']['text'])
            if item['command'].startswith('AP '):
                ap_words(item['command'])
            else:
                self.assertTrue(item['command'].startswith('git merge '), item['command'])
        return out

    def one(self, flow):
        """The only item of the flow."""
        items = self.recover(flow)['items']
        self.assertEqual(len(items), 1, items)
        return items[0]

    def none(self, flow):
        """The flow has nothing to recover; why."""
        out = self.recover(flow)
        self.assertEqual(out['items'], [])
        self.assertIn(f"nothing to recover: {out['why']}", recovertext.recover_text(out))
        return out['why']

    def check(self, item, **expected):
        self.assertEqual({k: item[k] for k in expected}, expected)


class Briefs(Recover):
    """No brief names a deleted reference or an agent of the plugin (Story 14): the brief of the
    old worker path keeps only its facts."""

    def test_each_role_gets_a_brief_with_no_agent_and_no_reference(self):
        story = self.epic()
        self.story(story, '2', 'failed')
        design = flows.start_flow('complex', 'build the digest platform', str(self.repo))['flow']
        for flow, worker, role in ((story, 'story-1', 'story 1'), (self.simple(), 'simple-1',
                                                                  'simple'),
                                   (design, 'design-1', 'design'),
                                   (self.epic('1', '2', '3'), 'final-1', 'final')):
            with self.subTest(role=role):
                item = self.one(flow)
                self.assertEqual((item['brief']['worker'], item['brief']['role']), (worker, role))
                self.assertNotIn('agent_type', item['brief'])
                self.assertEqual(item['brief']['text'].splitlines()[0],
                                 f'worker: {worker} (role: {role})')
                text = recovertext.recover_text(self.recover(flow))
                for words in ('agent type', 'autopilot:', 'references/'):
                    self.assertNotIn(words, text)


class RecoverText(unittest.TestCase):
    """The exact text of a `flow recover` result, with every kind of item."""

    def item(self, action, story, stage, why, worker, **more):
        return {'action': action, 'story': story, 'stage': stage, 'why': why, 'worker': worker,
                'restarts': 0, 'worker_silent': False, 'worker_lives': False,
                'brief': {'text': f'worker: {worker}\nrun: AP next s1'}, **more}

    def test_every_line_of_each_item(self):
        out = {'flow': 'flow-1', 'kind': 'complex', 'stage': 'steps', 'why': None, 'items': [
            self.item('blocked', None, 'run', 'exact resume lost: x', 'design-1',
                      user_step='Do a.\nThen b.'),
            self.item('finish-op', None, 'plan', 'a kill stopped design-start', 'orchestrator',
                      command='AP design start d --flow flow-1'),
            self.item('new-worker', 'Story 2: Api', 'run', 'the story can start', 'story-2-r3',
                      restarts=3),
            self.item('continue', 'Story 3', 'merge', 'not merged', 'story-3',
                      worker_silent=True, worker_lives=True),
            self.item('watch', 'Story 4', 'run', 'no worker', 'story-4', worker_lives=True)],
            'notes': ['worker w has no work left: run AP flow release --flow flow-1 --worker w']}
        self.assertEqual(recovertext.recover_text(out).splitlines(), [
            'flow flow-1 · complex · stage steps · 5 to recover',
            '1. BLOCKED (run): exact resume lost: x',
            '   Do a.',
            '   Then b.',
            '2. FINISH-OP (plan): a kill stopped design-start',
            '   run here: AP design start d --flow flow-1',
            '3. NEW-WORKER Story 2: Api (run): the story can start',
            '   3 restarts: start no new worker, ask a recovery question first',
            '   start worker story-2-r3 with this brief:',
            '     worker: story-2-r3',
            '     run: AP next s1',
            '4. CONTINUE Story 3 (merge): not merged',
            '   worker story-3 was silent since the account change: send it this brief, or start '
            'it again under this label:',
            '     worker: story-3',
            '     run: AP next s1',
            '5. WATCH Story 4 (run): no worker',
            '   worker story-4 lives: send it this brief:',
            '     worker: story-4',
            '     run: AP next s1',
            'worker w has no work left: run AP flow release --flow flow-1 --worker w'])

    def test_a_flow_with_nothing_to_recover(self):
        out = {'flow': 'flow-1', 'kind': 'simple', 'stage': 'run', 'items': [],
               'why': 'it is stopped', 'notes': ['a note']}
        self.assertEqual(recovertext.recover_text(out),
                         'flow flow-1 · simple · stage run · nothing to recover: it is stopped\n'
                         'a note')


class RecoverCommand(Recover):
    """`AP flow recover` prints the text of the plan, or the plan with --json."""

    def command(self, *words, out=None):
        out = io.StringIO() if out is None else out
        with contextlib.redirect_stdout(out):
            cli.main(['flow', 'recover', *words])
        return out.getvalue()

    def test_the_text_and_the_json_of_a_flow(self):
        flow = self.simple()
        self.claim(flow, 'simple-1', 'run')
        self.add_session(flow, status='done')
        out = recover.plan(flow)
        self.assertEqual(self.command('--flow', flow), recovertext.recover_text(out) + '\n')
        self.assertEqual(json.loads(self.command('--flow', flow, '--json')),
                         json.loads(json.dumps(out)))

    def test_an_unknown_flow(self):
        out = io.StringIO()
        with self.assertRaises(SystemExit):
            self.command('--flow', 'flow-none', out=out)
        self.assertIn('flow-none', json.loads(out.getvalue())['error'])


class DesignStage(Recover):
    """The epic before its start: the drafts, the design review."""

    def setUp(self):
        super().setUp()
        self.flow = flows.start_flow('complex', 'build the digest platform',
                                     str(self.repo))['flow']

    def draft(self, action=None, **kw):
        qid = self.ask(self.flow, 'design-1', 'design', kind='draft', question='The draft?')
        if action:
            questions.answer(qid, action=action, by='user', **kw)
        return qid

    def test_a_lost_design_worker_with_draft_rounds(self):
        self.claim(self.flow, 'design-1', 'design')
        self.draft('revise', text='drop the billing')
        second = self.draft('revise', text='fewer stories')
        item = self.one(self.flow)
        self.check(item, action='new-worker', stage='design', step=None, worker='design-1-r1',
                   worker_lives=False, replaces=['design-1'], session=None,
                   command=f'AP flow claim --flow {self.flow} --worker design-1-r1 --stage design')
        brief = item['brief']
        self.assertEqual((brief['role'], brief['draft']['round'], brief['draft']['qid'],
                          brief['draft']['state'], brief['open_questions']),
                         ('design', 2, second, 'answered', []))
        self.assertIn('fewer stories', brief['draft']['answer'])
        self.assertRegex(brief['text'], rf'draft: round 2, {second}: answered \(.*fewer stories')
        self.assertIn('worker: design-1-r1 (role: design; in place of design-1)', brief['text'])
        self.assertIn('flow: ' + self.flow + ': build the digest platform', brief['text'])
        self.assertIn(f'env: AUTOPILOT_STATE_DIR={self.state}', brief['text'])

    def test_a_lost_conductor_gives_no_worker_and_the_key_off_the_old_item(self):
        """The claim `driver` of a conductor (Story 11): the watchdog starts it again."""
        self.claim(self.flow, 'driver', 'design')
        conductrec.update(self.flow, state='waiting', stage='design')
        with unittest.mock.patch.object(timing, 'driver_steps', return_value=True):
            out = self.recover(self.flow)
        self.assertEqual((out['items'], out['notes']), ([], []))
        self.assertIn('its conductor runs it', out['why'])
        with unittest.mock.patch.object(timing, 'driver_steps', return_value=False):
            item = self.one(self.flow)
        self.check(item, action='new-worker', stage='design', replaces=['driver'])

    def test_an_open_draft_keeps_its_question(self):
        self.claim(self.flow, 'design-1', 'design')
        self.draft('revise', text='fewer stories')
        second = self.draft()
        item = self.one(self.flow)
        self.check(item, action='new-worker', stage='design',
                   command=f'AP question wait {second} --worker design-1-r1')
        self.assertEqual((item['brief']['draft']['round'], item['brief']['draft']['state'],
                          item['brief']['open_questions']), (2, 'open', [second]))
        self.assertIn(f'first: AP flow claim --flow {self.flow} --worker design-1-r1 --stage '
                      'design', item['brief']['text'])

    def test_no_draft_yet(self):
        self.claim(self.flow, 'design-1', 'design')
        item = self.one(self.flow)
        self.check(item, action='new-worker', stage='design')
        self.assertIsNone(item['brief']['draft'])
        self.assertNotIn('draft: ', item['brief']['text'])

    def test_an_accepted_draft_goes_to_the_design_review(self):
        self.claim(self.flow, 'design-1', 'design')
        self.draft('revise', text='fewer stories')
        self.draft('accept')
        item = self.one(self.flow)
        self.check(item, action='new-worker', stage='design-review')
        self.assertIn('--stage design-review', item['command'])
        self.assertEqual(item['brief']['draft']['round'], 2)

    def test_an_accepted_epic_goes_to_its_start(self):
        self.claim(self.flow, 'design-1', 'design-review')
        self.draft('accept')
        self.write(DESIGN, SMALL)
        self.approve(self.flow)
        item = self.one(self.flow)
        self.check(item, action='new-worker', stage='plan', folder=str(self.repo),
                   command=f'AP design start {DESIGN} --flow {self.flow} --worker design-1-r1')
        self.assertEqual(item['brief']['done']['accepted_design'], DESIGN)
        self.assertIn(f'done: accepted epic {DESIGN}', item['brief']['text'])

    def test_the_design_review_question(self):
        self.claim(self.flow, 'design-1', 'design-review')
        self.draft('accept')
        self.write(DESIGN, SMALL)
        qid = self.ask(self.flow, 'design-1', 'design', options=None,
                       approve_design=str(self.repo / DESIGN))
        self.check(self.one(self.flow), stage='design-review',
                   command=f'AP question wait {qid} --worker design-1-r1')
        questions.answer(qid, choice=2, by='user')
        self.assertIn('did not approve the epic', self.none(self.flow))

    def test_a_design_review_that_approved_no_revision_is_asked_again(self):
        self.claim(self.flow, 'design-1', 'design-review')
        self.write(DESIGN, SMALL)
        qid = self.ask(self.flow, 'design-1', 'design', options=None,
                       approve_design=str(self.repo / DESIGN))
        with unittest.mock.patch.object(delivery, 'accept_design',
                                        side_effect=flows.FlowError('the flow is locked')):
            questions.answer(qid, choice=1, by='user')
        item = self.one(self.flow)
        self.check(item, action='new-worker', stage='design-review')
        self.assertEqual(item['why'], f'{qid} approved no revision (the flow is locked): ask the '
                                      'design-review question again')

    def test_a_claimed_design_review_is_not_drafted_again(self):
        self.claim(self.flow, 'design-1', 'design-review')
        self.check(self.one(self.flow), action='new-worker', stage='design-review')

    def test_a_rejected_draft_ends_the_flow(self):
        self.claim(self.flow, 'design-1', 'design')
        self.draft('reject')
        out = self.recover(self.flow)
        self.assertIn('rejected the epic draft: run AP flow stop', out['why'])
        self.assertEqual(out['notes'], ['worker design-1 has no work left: run AP flow release '
                                        f'--flow {self.flow} --worker design-1'])

    def test_a_live_worker_gets_the_command_and_one_in_a_wait_gets_nothing(self):
        self.claim(self.flow, 'design-1', 'design', lost=False)
        qid = self.draft()
        item = self.one(self.flow)
        self.check(item, action='continue', worker='design-1', worker_lives=True, replaces=[],
                   command=f'AP question wait {qid} --worker design-1')
        self.assertNotIn('first: ', item['brief']['text'])  # it has this claim
        self.assertIn('worker design-1 lives: send it this brief:',
                      recovertext.recover_text(self.recover(self.flow)))
        with flows.worker_lease(self.flow, 'design-1', 'question wait'):
            self.assertEqual(self.none(self.flow), 'no worker, session or operation is lost')

    def test_a_worker_whose_command_died_gets_the_command_again(self):
        self.claim(self.flow, 'design-1', 'design', lost=False)
        qid = self.draft()
        lease = flows.lease_file(self.flow, 'design-1')
        common.write_json(lease, dict(common.read_json(lease), holding='question wait',
                                      pid=self.dead, t=common.now()))
        self.check(self.one(self.flow), action='continue',
                   command=f'AP question wait {qid} --worker design-1')


class DesignSessions(Recover):
    """A lost session of the runner design step (mode design or design-review) is named so."""

    def setUp(self):
        super().setUp()
        self.flow = flows.start_flow('complex', 'build the digest platform',
                                     str(self.repo))['flow']

    def lost(self, mode, status='running', **meta):
        self.claim(self.flow, 'design-1', 'design')
        return self.add_session(self.flow, 'plan', status, mode=mode, **meta)

    def test_a_lost_design_create_session(self):
        s = self.lost('design')
        item = self.one(self.flow)
        self.check(item, action='resume', session=s, command=f'AP resume {s}', step=None)
        self.assertIn(f'design session {s} is lost (its supervisor is gone, status running)',
                      item['why'])
        self.assertIn(f'design session {s} is lost', item['brief']['text'])
        self.assertIn(f'AP resume {s}', recovertext.recover_text(recover.plan(self.flow)))

    def test_a_lost_design_review_session(self):
        s = self.lost('design-review', target='docs/designs/x.md')
        item = self.one(self.flow)
        self.check(item, action='resume', session=s, command=f'AP resume {s}')
        self.assertIn(f'design review session {s} is lost', item['why'])
        self.assertNotIn(f'design session {s}', item['why'])

    def test_a_plan_review_and_a_plan_session_keep_the_old_text(self):
        s = self.lost('review')
        self.assertIn(f'session {s} is lost', self.one(self.flow)['why'])
        self.assertNotIn('design', self.one(self.flow)['why'])

    def test_a_failed_design_session_is_named_and_resumes_the_same_way(self):
        s = self.lost('design', status='failed')
        self.change(s, 'state.json', last_error='boom')
        item = self.one(self.flow)
        self.check(item, action='resume', command=f'AP resume {s}')
        self.assertIn(f'design session {s} failed: boom', item['why'])

    def test_a_stopped_design_session_waits_for_the_user(self):
        s = self.lost('design-review', status='stopped')
        item = self.one(self.flow)
        self.check(item, action='blocked', command=None,
                   why=f'design review session {s} was stopped')
        self.assertIn(f'Run AP resume {s} only when the user wants', item['user_step'])

    def test_a_live_design_session_is_watched_by_the_flow_part(self):
        self.claim(self.flow, 'design-1', 'design', lost=False)
        s = self.add_session(self.flow, 'plan', live=True, mode='design')
        common.write_json(self.sdir(s) / 'worker.json', {'pid': os.getpid(), 'worker': 'design-1'})
        self.assertEqual(self.none(self.flow), 'no worker, session or operation is lost')

    def test_the_resume_makes_no_new_command(self):
        s = self.lost('design')
        before = common.read_json(self.sdir(s) / 'session.json')
        self.one(self.flow)
        self.assertEqual(common.read_json(self.sdir(s) / 'session.json'), before)

    def test_a_done_flow_gives_no_item(self):
        self.lost('design')
        self.edit_flow_json(self.flow, state='done')
        self.assertEqual(self.recover(self.flow)['items'], [])


class Triage(Recover):

    def test_the_chat_does_the_triage_itself(self):
        flow = flows.start_flow(None, 'build the digest platform', str(self.repo))['flow']
        self.assertIn('ask the triage question', self.none(flow))
        qid = self.ask(flow, 'orchestrator', 'triage', options=['one story', 'an epic'])
        self.assertIn(f'waits for the answer of {qid}', self.none(flow))
        questions.answer(qid, choice=2, by='user')
        item = self.one(flow)
        self.check(item, action='continue', stage='triage', worker='orchestrator',
                   worker_lives=True)
        self.assertTrue(item['command'].startswith(
            f'AP flow kind --flow {flow} --kind complex --reason '), item['command'])
        self.assertIn(f"run here: {item['command']}", recovertext.recover_text(self.recover(flow)))
        autopilot_ready.driver_off(self.env['AUTOPILOT_CONFIG'])  # no conductor: the command only
        self.assertEqual(self.ap(*ap_words(item['command']))['kind'], 'complex')

    def test_one_story(self):
        flow = flows.start_flow(None, 'add caching', str(self.repo))['flow']
        qid = self.ask(flow, 'orchestrator', 'triage', options=['one story', 'an epic'])
        questions.answer(qid, choice=1, by='user')
        self.assertIn('--kind simple', self.one(flow)['command'])


class SimpleFlow(Recover):
    """One story: plan, explain, decide, run, publish."""

    def setUp(self):
        super().setUp()
        self.flow = self.simple()
        self.write(PLAN, OPEN_PLAN)
        git(self.repo, 'add', '.')
        git(self.repo, 'commit', '-qm', 'add the plan')

    def planned(self, age=600):
        return self.add_session(self.flow, 'plan', 'done', plan=PLAN, age=age)

    def test_no_session_yet(self):
        self.claim(self.flow, 'plan-1', 'plan')
        self.check(self.one(self.flow), action='new-worker', stage='plan', worker='plan-1-r1',
                   folder=str(self.repo), command=f"AP plan --desc 'add caching' --flow {self.flow}")

    def test_a_lost_planning_session_and_its_lost_worker_are_one_item(self):
        self.claim(self.flow, 'plan-1', 'plan')
        s = self.add_session(self.flow, 'plan')
        item = self.one(self.flow)
        self.check(item, action='resume', stage='plan', session=s, command=f'AP resume {s}',
                   worker='plan-1-r1', worker_lives=False, replaces=['plan-1'])
        self.assertIn('is lost (its supervisor is gone, status running)', item['why'])
        self.assertEqual((item['brief']['session'], item['brief']['role']), (s, 'simple'))

    def test_a_conductor_owns_the_flow_until_it_is_closed(self):
        """The claim `driver` of the conductor of a SIMPLE flow (Story 15): no chat worker."""
        self.claim(self.flow, 'driver', 'plan')
        self.add_session(self.flow, 'plan')  # a lost session of the flow: the conductor has it
        conductrec.update(self.flow, state='running', stage='plan')
        on = unittest.mock.patch.object(timing, 'driver_steps', return_value=True)
        for fields in ({}, {'publish': {'pr': 'https://example.invalid/pr/1'}}):
            with self.subTest(fields=fields), on:
                self.edit_flow_json(self.flow, **fields)
                out = self.recover(self.flow)
                self.assertEqual((out['items'], out['notes']), ([], []))
                self.assertIn('its conductor runs it', out['why'])
        with on:
            conductrec.update(self.flow, refused='no progress')
            self.assertIn('its conductor stopped (no progress)', self.none(self.flow))
            self.edit_flow_json(self.flow, state='done')
            self.assertEqual(self.none(self.flow), 'it is done')

    def test_the_key_off_or_a_stopped_record_gives_the_old_item(self):
        self.claim(self.flow, 'driver', 'plan')
        conductrec.update(self.flow, state='running', stage='plan')
        with unittest.mock.patch.object(timing, 'driver_steps', return_value=False):
            self.check(self.one(self.flow), action='new-worker', stage='plan',
                       replaces=['driver'])
        conductrec.update(self.flow, state='stopped')
        with unittest.mock.patch.object(timing, 'driver_steps', return_value=True):
            self.check(self.one(self.flow), action='new-worker', stage='plan',
                       replaces=['driver'])

    def test_the_claim_of_the_conductor_needs_no_handoff_worker(self):
        for label, needed in (('driver', []), ('simple-1', ['simple-1'])):
            with self.subTest(label=label):
                flow = self.simple()
                flows.claim(flow, label, 'plan')
                info = self.flow_json(flow)
                info['workers'][label]['handoff'] = {'question': 'q-gone', 'next': 'go on'}
                self.assertEqual([h['worker'] for h in handoff.needed(flow, info, {})], needed)

    def test_a_lost_planning_session_with_a_question(self):
        self.claim(self.flow, 'plan-1', 'plan')
        s = self.add_session(self.flow, 'plan', 'waiting')
        self.change(s, 'state.json', waiting={'id': 'p1', 'kind': 'question',
                                              'question': 'Which store?',
                                              'options': ['SQLite', 'Files']})
        qid = self.ask(self.flow, 'plan-1', 'choice', options=None, session=s, prompt='p1',
                       question='Which store?')
        item = self.one(self.flow)
        self.check(item, action='resume', command=f'AP resume {s}')
        self.assertEqual(item['brief']['open_questions'], [qid])
        self.assertIn(f'open questions: {qid}', item['brief']['text'])

    def test_a_lost_run(self):
        self.claim(self.flow, 'simple-1', 'run')
        self.planned()
        s = self.add_session(self.flow, age=300)
        item = self.one(self.flow)
        self.check(item, action='resume', stage='run', session=s, command=f'AP resume {s}',
                   worker='simple-1-r1')
        self.assertEqual(item['brief']['done']['plan'], PLAN)

    def test_a_run_that_the_user_stopped_waits_for_the_user(self):
        s = self.add_session(self.flow, status='stopped')
        item = self.one(self.flow)
        self.check(item, action='blocked', command=None, why=f'session {s} was stopped')
        self.assertIn(f'Run AP resume {s} only when the user wants', item['user_step'])

    def test_a_failed_run(self):
        s = self.add_session(self.flow, status='failed', age=300)
        self.change(s, 'state.json', last_error='no\nmodel')
        item = self.one(self.flow)
        self.check(item, action='resume', worker='simple-1', replaces=[], command=f'AP resume {s}')
        self.assertIn('failed: no model', item['why'])

    def test_a_lost_run_with_ticked_work_and_no_commit_is_blocked(self):
        self.claim(self.flow, 'simple-1', 'run')
        s = self.add_session(self.flow)
        self.write(PLAN, TICKED_PLAN)
        self.write('cache.py', 'print(1)\n')
        head = git(self.repo, 'rev-parse', 'HEAD')
        item = self.one(self.flow)
        self.check(item, action='blocked', stage='run', session=s, command=None)
        self.assertTrue(item['why'].startswith('exact resume lost: Task 1: first'), item['why'])
        self.assertIn('Commit the ticked work: git -C ', item['user_step'])
        self.assertIn('Changed files in ', item['user_step'])
        self.assertEqual(git(self.repo, 'rev-parse', 'HEAD'), head)  # autopilot makes no commit
        text = recovertext.recover_text(self.recover(self.flow))
        self.assertIn('BLOCKED ', text)
        self.assertIn('exact resume lost: Task 1: first', text)
        self.assertIn('   Commit the ticked work: git -C ', text)
        self.assertNotIn('start worker', text)
        # the user does the step: the resume is possible
        git(self.repo, 'add', '.')
        git(self.repo, 'commit', '-qm', 'task 1')
        self.check(self.one(self.flow), action='resume', command=f'AP resume {s}')

    def test_a_lost_planning_session_is_never_blocked_by_ticked_work(self):
        s = self.add_session(self.flow, 'plan', target=PLAN)
        self.write(PLAN, TICKED_PLAN)
        self.write('cache.py', 'print(1)\n')
        self.check(self.one(self.flow), action='resume', command=f'AP resume {s}')

    def test_a_session_whose_folder_is_gone_is_blocked(self):
        gone = str(Path(self.tmp.name) / 'gone')
        name = self.add_session(self.flow)
        self.change(name, 'session.json', repo=gone)
        item = self.one(self.flow)
        self.check(item, action='blocked', session=name)
        self.assertEqual(item['why'], f'exact resume lost: the folder {gone} of the session is '
                                      'gone')
        self.assertIn('git worktree add', item['user_step'])

    def test_a_live_session_with_a_quiet_worker(self):
        self.claim(self.flow, 'simple-1', 'run')
        s = self.add_session(self.flow, live=True)
        self.check(self.one(self.flow), action='watch', stage='run', session=s,
                   worker='simple-1-r1', replaces=['simple-1'],
                   command=f'AP next {s} --worker simple-1-r1 --catch-up')
        # the worker lives but does not watch its session
        flows.renew_lease(self.flow, 'simple-1', 'next')
        self.check(self.one(self.flow), action='watch', worker='simple-1', worker_lives=True,
                   command=f'AP next {s} --worker simple-1 --catch-up')
        common.write_json(self.sdir(s) / 'worker.json', {'pid': os.getpid(), 'worker': 'simple-1',
                                                         'started': common.now()})
        self.assertEqual(self.none(self.flow), 'no worker, session or operation is lost')

    def test_a_worker_that_watched_a_moment_ago_goes_on(self):
        self.claim(self.flow, 'simple-1', 'run', lost=False)
        s = self.add_session(self.flow, live=True)
        common.write_json(self.sdir(s) / 'worker.json', {
            'pid': None, 'worker': 'simple-1', 'ended': common.now() - 5})
        self.none(self.flow)

    def test_a_session_that_starts_now_is_no_lost_one(self):
        self.claim(self.flow, 'simple-1', 'run', lost=False)
        s = self.add_session(self.flow, status='starting', age=1)
        self.change(s, 'state.json', pid=None)
        items = self.recover(self.flow)['items']
        self.assertFalse([i for i in items if i['action'] == 'resume'], items)
        self.change(s, 'session.json', created=common.now() - 3600)
        self.check(self.one(self.flow), action='resume', command=f'AP resume {s}')

    def test_the_old_session_of_a_resume_is_not_resumed_again(self):
        old = self.add_session(self.flow)
        new = self.add_session(self.flow, live=True, age=300, restore_from=old)
        self.check(self.one(self.flow), action='watch', session=new)
        self.change(new, 'state.json', pid=self.dead)
        self.check(self.one(self.flow), action='resume', command=f'AP resume {new}')

    def test_a_published_run_that_failed_or_was_stopped_ends_the_flow(self):
        for status in ('failed', 'stopped'):
            with self.subTest(status=status):
                self.flow = self.simple()
                s = self.add_session(self.flow, status=status)
                self.check(self.one(self.flow), action={  # not published yet
                    'failed': 'resume', 'stopped': 'blocked'}[status])
                common.log_decision(self.sdir(s), kind='decision', by='autopilot',
                                    text='Opened pull request https://github.com/o/r/pull/1')
                self.assertIn('it is finished: Opened pull request', self.none(self.flow))

    def test_a_published_run_that_is_lost_is_resumed(self):
        s = self.add_session(self.flow)
        common.log_decision(self.sdir(s), kind='decision', by='autopilot',
                            text='Pushed work to origin')
        self.check(self.one(self.flow), action='resume', command=f'AP resume {s}')

    def test_the_plan_file_of_the_flow_start_is_the_plan(self):
        plan = self.repo / PLAN
        flow = flows.start_flow('simple', 'story', str(self.repo), plan=plan)['flow']
        item = self.one(flow)
        self.check(item, action='new-worker', stage='explain')
        self.assertEqual(shlex.split(item['command']),
                         ['AP', 'place', '--plan', str(plan), '--flow', flow])

    def test_the_reserved_session_of_an_operation_does_not_make_it_outdated(self):
        folder = journal.ops_dir(flow=self.flow)
        params = {'plan': PLAN, 'branch': 'work', 'repo': str(self.repo)}
        mine = '20261201-100001-run-0001'  # the name that add_session gives first
        with journal.op_lock(folder, 'new-worktree'):
            j = journal.begin(folder, 'new-worktree', params=params, steps=('reserve', 'launch'))
            j.step('reserve', lambda: {'session': mine})
        self.assertEqual(self.add_session(self.flow, live=True, age=-60), mine)
        self.check(self.one(self.flow), action='finish-op')
        self.add_session(self.flow, live=True, age=-120)  # another one carries on the work
        self.assertEqual(self.recover(self.flow)['items'], [])  # the old journal is outdated

    def test_the_stages_after_a_plan(self):
        self.claim(self.flow, 'simple-1', 'plan')
        self.planned()
        self.check(self.one(self.flow), action='new-worker', stage='explain',
                   folder=str(self.repo), command=f'AP place --plan {PLAN} --flow {self.flow}')
        qid = self.ask(self.flow, 'simple-1', 'decide', options=['Implement here', 'Stop here'])
        item = self.one(self.flow)
        self.check(item, stage='decide', command=f'AP question wait {qid} --worker simple-1-r1')
        self.assertEqual(item['brief']['open_questions'], [qid])
        questions.answer(qid, choice=1, by='user')
        item = self.one(self.flow)
        self.check(item, stage='run', command=f'AP run --plan {PLAN} --flow {self.flow}')
        self.assertIn('Implement here', item['why'])
        self.assertIn(f'AP place --plan {PLAN} --flow {self.flow}', item['brief']['text'])
        self.assertIn('run_args', item['brief']['text'])

    def test_the_answers_stop_and_revise_of_the_decide_question(self):
        self.claim(self.flow, 'simple-1', 'decide')
        self.planned()
        qid = self.ask(self.flow, 'simple-1', 'decide', options=['Revise the plan', 'Stop here'])
        questions.answer(qid, choice=1, by='user')
        self.check(self.one(self.flow), action='new-worker', stage='plan')
        qid = self.ask(self.flow, 'simple-1', 'decide', options=['Implement', 'Stop here'])
        questions.answer(qid, choice=2, by='user')
        self.assertIn(f'the user stopped it after the plan {PLAN}', self.none(self.flow))

    def test_a_flow_that_started_with_a_plan(self):
        self.claim(self.flow, 'simple-1', 'run')
        self.check(self.one(self.flow), action='new-worker', stage='run',
                   command=f"AP run --plan '<plan file>' --flow {self.flow}")

    def test_a_done_run_is_published_and_a_published_one_is_finished(self):
        self.claim(self.flow, 'simple-1', 'run')
        self.planned()
        s = self.add_session(self.flow, status='done', age=300)
        self.check(self.one(self.flow), action='new-worker', stage='publish',
                   command=f'AP publish {s} --worker simple-1-r1')
        common.log_decision(self.sdir(s), kind='note', by='autopilot',
                            text='Opened pull request https://github.com/o/r/pull/7')
        out = self.recover(self.flow)
        self.assertEqual((out['items'], out['why']), (
            [], 'it is finished: Opened pull request https://github.com/o/r/pull/7'))
        self.assertIn('worker simple-1 has no work left', out['notes'][0])

    def test_the_claim_of_the_next_stage_replaces_the_lost_claim(self):
        self.claim(self.flow, 'simple-1', 'run')
        self.add_session(self.flow, status='done')
        self.check(self.one(self.flow), stage='publish', replaces=['simple-1'])
        out = flows.claim(self.flow, 'simple-1-r1', 'publish')
        self.assertEqual((out['replaced'], out['restarts']), (['simple-1'], 1))
        self.assertEqual(self.flow_json(self.flow)['workers']['simple-1']['state'], 'lost')

    def test_a_released_worker_is_not_replaced_but_a_new_one_starts(self):
        self.claim(self.flow, 'simple-1', 'run', lost=False)
        flows.release(self.flow, 'simple-1')
        s = self.add_session(self.flow, status='done')
        self.check(self.one(self.flow), action='new-worker', worker='simple-1-r1', replaces=[],
                   command=f'AP publish {s} --worker simple-1-r1')


class StoppedOrFinished(Recover):

    def test_a_stopped_flow(self):
        flow = self.simple()
        self.claim(flow, 'simple-1', 'run')
        self.add_session(flow)
        self.add_op(flow, 'new-worktree', 'abc')
        self.edit_flow_json(flow, state='stopped')
        self.assertEqual(self.none(flow), 'it is stopped')
        self.assertEqual(recovertext.recover_text(recover.plan(flow)),
                         f'flow {flow} · simple · stage run · nothing to recover: it is stopped')

    def test_a_stopping_flow_keeps_only_its_live_runner(self):
        flow = self.simple()
        s = self.add_session(flow)
        self.edit_flow_json(flow, state='stopping')
        self.assertEqual(self.none(flow), 'it is stopping')
        self.change(s, 'state.json', pid=os.getpid())
        self.check(self.one(flow), action='watch', session=s)

    def test_a_finished_epic(self):
        flow = self.epic('1', '2', '3')
        self.claim(flow, 'final-1', 'report')
        info = self.flow_json(flow)
        self.edit_flow_json(flow, epic=dict(info['epic'], pr='https://github.com/o/r/pull/9',
                                            published_at=common.now()))
        out = self.recover(flow)
        self.assertEqual((out['items'], out['why']), ([], 'it is finished: every story is merged, '
                                                          'the pull request is '
                                                          'https://github.com/o/r/pull/9'))

    def test_nothing_is_lost(self):
        flow = self.simple()
        self.claim(flow, 'simple-1', 'plan', lost=False)
        s = self.add_session(flow, 'plan', live=True)
        common.write_json(self.sdir(s) / 'worker.json', {'pid': os.getpid(), 'worker': 'simple-1'})
        self.assertEqual(self.none(flow), 'no worker, session or operation is lost')

    def test_an_unknown_flow(self):
        with self.assertRaisesRegex(flows.FlowError, 'unknown flow flow-none'):
            recover.plan('flow-none')


class Stories(Recover):
    """The stories of a started epic."""

    def setUp(self):
        super().setUp()
        self.flow = self.epic()
        self.story(self.flow, '2', 'failed')  # story 3 needs 1 and 2: only story 1 has work

    def started(self, state='planning', **fields):
        self.story(self.flow, '1', state, worktree=str(self.repo), branch='story-1', **fields)

    def test_a_story_that_can_start(self):
        item = self.one(self.flow)
        self.check(item, action='new-worker', stage='plan', step='1', worker='story-1',
                   command=f'AP design worktree 1 --flow {self.flow} --worker story-1')
        self.assertIn('Crawler catalog', item['story'])
        self.assertEqual(item['brief']['role'], 'story 1')

    def test_a_lost_planning_session_and_its_lost_worker_are_one_item(self):
        self.started()
        self.claim(self.flow, 'story-1', 'plan', '1')
        s = self.add_session(self.flow, 'plan', step='1')
        item = self.one(self.flow)
        self.check(item, action='resume', stage='plan', step='1', session=s,
                   command=f'AP resume {s}', worker='story-1-r1', replaces=['story-1'])
        self.assertIn(f'first: AP flow claim --flow {self.flow} --worker story-1-r1 --stage plan '
                      '--step 1', item['brief']['text'])

    def test_a_lost_run(self):
        self.started('running', plan=PLAN)
        self.claim(self.flow, 'story-1', 'run', '1')
        s = self.add_session(self.flow, step='1')
        item = self.one(self.flow)
        self.check(item, action='resume', stage='run', session=s, command=f'AP resume {s}')
        self.assertEqual(item['brief']['done']['plan'], PLAN)

    def test_a_story_with_no_session(self):
        self.started()
        self.claim(self.flow, 'story-1', 'plan', '1')
        self.check(self.one(self.flow), stage='plan', folder=str(self.repo),
                   command=f'AP plan --flow {self.flow} --step 1')
        self.add_session(self.flow, 'plan', 'done', step='1', plan=PLAN)
        self.check(self.one(self.flow), stage='run', folder=str(self.repo),
                   command=f'AP run --plan {PLAN} --flow {self.flow} --step 1')

    def test_a_story_whose_worktree_is_gone_opens_it_again(self):
        self.story(self.flow, '1', 'planning', worktree=str(Path(self.tmp.name) / 'gone'))
        self.check(self.one(self.flow), stage='plan',
                   command=f'AP design worktree 1 --flow {self.flow} --worker story-1')

    def test_a_published_pull_request_goes_to_the_merge(self):
        self.claim(self.flow, 'story-1', 'publish', '1')
        s = self.add_session(self.flow, status='done', step='1')
        self.started('running', plan=PLAN, session=s)
        self.check(self.one(self.flow), stage='publish',
                   command=f'AP publish {s} --step 1 --worker story-1-r1')
        pr = 'https://github.com/o/r/pull/11'
        self.started('running', pr=pr, published_session=s, published_status='done')
        item = self.one(self.flow)
        self.check(item, action='new-worker', stage='merge',
                   command=f'AP design merge 1 --flow {self.flow} --worker story-1-r1')
        self.assertEqual(item['brief']['done']['pr'], pr)
        # a newer run of the story: its work is not published yet
        again = self.add_session(self.flow, status='done', step='1', age=60)
        self.check(self.one(self.flow), stage='publish',
                   command=f'AP publish {again} --step 1 --worker story-1-r1')

    def test_a_story_that_is_merging_with_no_journal_merges_again(self):
        self.add_session(self.flow, status='done', step='1')
        self.started('merging')
        self.check(self.one(self.flow), stage='merge',
                   command=f'AP design merge 1 --flow {self.flow} --worker story-1')

    def test_a_merged_story_goes_to_the_next_one(self):
        self.claim(self.flow, 'story-1', 'merge', '1')
        s = self.add_session(self.flow, status='done', step='1')
        self.started('done', pr='https://github.com/o/r/pull/11', session=s)
        self.assertEqual(self.recover(self.flow)['items'], [])  # nothing is left of story 1
        self.story(self.flow, '2', 'queued')
        out = self.recover(self.flow)
        [item] = out['items']
        self.check(item, action='new-worker', step='2', stage='plan',
                   command=f'AP design worktree 2 --flow {self.flow} --worker story-2')
        self.assertEqual(item['brief']['done']['merged'], ['1'])
        self.assertIn('merged stories 1', item['brief']['text'])
        self.assertEqual(out['notes'], ['worker story-1 has no work left: run AP flow release '
                                        f'--flow {self.flow} --worker story-1'])
        self.assertIn(out['notes'][0], recovertext.recover_text(out))

    def test_a_merged_story_with_a_lost_session_gives_nothing(self):
        self.add_session(self.flow, status='running', step='1')
        self.started('done')
        self.assertEqual(self.recover(self.flow)['items'], [])

    def test_the_last_merged_story_goes_to_the_final_pull_request(self):
        for sid in ('1', '2', '3'):
            self.story(self.flow, sid, 'done')
        item = self.one(self.flow)
        self.check(item, action='new-worker', step=None, stage='report', worker='final-1',
                   command=f'AP design publish --flow {self.flow} --worker final-1')
        self.assertEqual(item['brief']['done']['merged'], ['1', '2', '3'])

    def test_a_story_merged_after_the_final_pull_request_publishes_again(self):
        for sid in ('1', '2', '3'):
            self.story(self.flow, sid, 'done', merged_at=common.now())
        info = self.flow_json(self.flow)
        self.edit_flow_json(self.flow, epic=dict(info['epic'], pr='https://github.com/o/r/pull/9',
                                                 published_at=common.now() - 60))
        self.check(self.one(self.flow), stage='report',
                   command=f'AP design publish --flow {self.flow} --worker final-1')

    def test_a_merge_with_conflicts(self):
        self.started('blocked', conflicts=['a.txt', 'b.txt'], conflict_sha='c1',
                     published_sha='c1')
        item = self.one(self.flow)
        self.check(item, stage='merge', command='git merge epic/digest', folder=str(self.repo))
        self.assertIn('the merge has conflicts in a.txt, b.txt', item['why'])
        self.started('blocked', published_sha='c2')  # the resolved work is published
        self.check(self.one(self.flow), stage='merge',
                   command=f'AP design merge 1 --flow {self.flow} --worker story-1')

    def test_a_failed_or_blocked_story_waits_for_the_user(self):
        self.add_session(self.flow, status='failed', step='1')
        self.started('failed')
        self.assertIn('Story 1: Crawler catalog is failed', self.none(self.flow))
        self.started('blocked')
        self.assertIn('Story 1: Crawler catalog is blocked', self.none(self.flow))

    def test_the_session_of_an_older_try_is_not_resumed(self):
        self.add_session(self.flow, status='failed', step='1')
        self.started('planning', history=[{'from': 'failed', 'to': 'queued',
                                           't': common.now() - 60}])
        self.check(self.one(self.flow), action='new-worker', stage='plan',
                   command=f'AP plan --flow {self.flow} --step 1')

    def test_the_label_of_a_new_worker_is_free(self):
        self.started()
        for n, worker in enumerate(('story-1', 'story-1-r1', 'story-1-r2', 'story-1-r3')):
            self.assertEqual(self.one(self.flow)['worker'], worker)
            self.claim(self.flow, worker, 'plan', '1')
            self.assertEqual(self.one(self.flow)['restarts'], n)
        text = recovertext.recover_text(self.recover(self.flow))
        self.assertIn('3 restarts: start no new worker, ask a recovery question first', text)
        self.assertEqual(self.one(self.flow)['replaces'], ['story-1-r3'])

    def test_every_part_lost_at_once_gives_one_item_each(self):
        self.started('running', plan=PLAN)
        self.claim(self.flow, 'story-1', 'run', '1')
        first = self.add_session(self.flow, step='1')
        self.add_op(self.flow, 'run-step', '1', {'plan': PLAN}, data={'session': first})
        self.story(self.flow, '2', 'running', worktree=str(self.repo), plan=PLAN)
        self.claim(self.flow, 'story-2', 'run', '2', lost=False)  # two claims, both lost later
        self.claim(self.flow, 'story-2b', 'publish', '2')
        self.lose(self.flow, 'story-2')
        second = self.add_session(self.flow, step='2')
        self.add_op(self.flow, 'design-start', params={'design': DESIGN, 'blob': 'x'})
        qid = self.ask(self.flow, 'story-2b', 'choice')
        self.add_op(self.flow, 'answer', qid, {'qid': qid})
        items = self.recover(self.flow)['items']
        self.assertEqual([(i['step'], i['action'], i['worker']) for i in items], [
            (None, 'finish-op', 'orchestrator'), (None, 'finish-op', 'final-1'),
            ('1', 'finish-op', 'story-1-r1'), ('2', 'resume', 'story-2b-r1')])
        self.assertEqual(items[-1]['command'], f'AP resume {second}')
        self.assertEqual(items[-1]['replaces'], ['story-2', 'story-2b'])
        self.assertEqual(items[-1]['brief']['open_questions'], [qid])


class Journals(Recover):
    """An operation that a kill stopped: one item, with the command that finishes it."""

    def setUp(self):
        super().setUp()
        self.flow = self.epic()
        self.story(self.flow, '2', 'failed')
        self.story(self.flow, '1', 'running', worktree=str(self.repo), branch='story-1')

    def test_every_journal_kind_has_a_stage_and_a_command(self):
        doc = (ROOT / 'autopilot/skills/autopilot/references/driver.md').read_text(
            encoding='utf-8').split('### The Journaled Operations')[1].split('**Note:**')[0]
        rows = [row.split('|')[2].split('`')[1] for row in doc.splitlines()
                if row.startswith('| ') and '.json' in row]
        kinds = {re.sub(r'(-<.*>)?\.json$', '', name) for name in rows}
        self.assertEqual(kinds, set(recover.OPS))
        for kind in recover.OPS:
            for name in (kind, f'{kind}-1'):
                self.assertEqual(recover.JOURNAL_RE.fullmatch(name)[1], kind)

    def test_a_half_done_publish_and_its_session_are_one_item(self):
        s = self.add_session(self.flow, status='done', step='1')
        self.story(self.flow, '1', 'running', session=s)
        self.claim(self.flow, 'story-1', 'publish', '1')
        self.add_op(self.flow, 'publish', '1', {'branch': 'story-1', 'mode': 'pr',
                                                'base': 'epic/digest'})
        item = self.one(self.flow)
        self.check(item, action='finish-op', stage='publish', step='1', session=s,
                   command=f'AP publish {s} --step 1 --worker story-1-r1',
                   why='a kill stopped publish (done: one)')

    def test_the_command_of_each_operation_of_a_story(self):
        s = self.add_session(self.flow, status='done', step='1')
        w = '--worker story-1'
        for kind, params, stage, command, folder in (
                ('design-worktree', {'branch': 'story-1', 'base': 'epic/digest'}, 'plan',
                 f'AP design worktree 1 --flow {self.flow} {w}', None),
                ('run-step', {'plan': PLAN}, 'run',
                 f'AP run --plan {PLAN} --flow {self.flow} --step 1', str(self.repo)),
                ('publish', {'branch': 'story-1', 'mode': 'pr', 'base': 'epic/digest'}, 'publish',
                 f'AP publish {s} --step 1 {w}', None),
                ('merge', {}, 'merge', f'AP design merge 1 --flow {self.flow} {w}', None)):
            with self.subTest(kind):
                path = self.add_op(self.flow, kind, '1', params)
                self.check(self.one(self.flow), action='finish-op', stage=stage, command=command,
                           folder=folder)
                path.unlink()

    def test_a_stopped_design_start(self):
        flow = flows.start_flow('complex', 'x', str(self.repo))['flow']
        self.add_op(flow, 'design-start', params={'design': DESIGN, 'blob': 'x'})
        self.check(self.one(flow), action='finish-op', stage='plan', worker='design-1',
                   folder=str(self.repo),
                   command=f'AP design start {DESIGN} --flow {flow} --worker design-1')

    def test_a_stopped_run_in_a_new_worktree(self):
        flow = self.simple()
        params = {'repo': str(self.repo), 'plan': PLAN, 'branch': 'story', 'path': None}
        path = self.add_op(flow, 'new-worktree', 'abc', params)
        command = f'AP run --plan {PLAN} --flow {flow} --new-worktree --branch story'
        self.check(self.one(flow), action='finish-op', stage='run', folder=str(self.repo),
                   command=command)
        path.unlink()
        self.add_op(flow, 'new-worktree', 'abc', dict(params, path='/x/my tree'))
        self.assertEqual(self.one(flow)['command'], f"{command} --worktree-path '/x/my tree'")

    def test_a_stopped_publish_of_a_single_run(self):
        flow = self.simple()
        s = self.add_session(flow, status='done')
        path = self.add_op(flow, 'publish', params={'branch': 'x', 'mode': 'pr',
                                                    'base': 'master'}, session=s)
        command = f'AP publish {s} --base master --worker simple-1'
        self.check(self.one(flow), action='finish-op', stage='publish', command=command)
        path.unlink()
        self.add_op(flow, 'publish', params={'branch': 'x', 'mode': 'push', 'base': 'master'},
                    session=s)
        self.assertEqual(self.one(flow)['command'],
                         f'AP publish {s} --mode push --base master --worker simple-1')

    def test_a_stopped_resume_and_its_session_are_one_item(self):
        self.claim(self.flow, 'story-1', 'run', '1')
        s = self.add_session(self.flow, step='1')
        self.add_op(self.flow, 'resume', params={'session': s}, data={'session': 'new'},
                    session=s)
        self.check(self.one(self.flow), action='finish-op', stage='run', step='1',
                   command=f'AP resume {s}')

    def test_a_stopped_resume_whose_new_session_runs_is_one_item(self):
        s = self.add_session(self.flow, step='1')
        self.add_op(self.flow, 'resume', params={'session': s},
                    data={'session': '20261201-100002-run-0002'}, session=s)
        new = self.add_session(self.flow, step='1', live=True, age=-5, restore_from=s)
        self.check(self.one(self.flow), action='finish-op', command=f'AP resume {s}', session=new)

    def test_a_journal_that_newer_work_replaced_does_not_count(self):
        old = self.add_session(self.flow, status='done', step='1')
        self.add_op(self.flow, 'publish', '1', {'branch': 'story-1', 'mode': 'pr', 'base': 'e'})
        new = self.add_session(self.flow, step='1', age=-5)
        self.assertNotEqual(old, new)
        self.check(self.one(self.flow), action='resume', command=f'AP resume {new}')

    def test_a_started_run_that_is_not_marked_running_is_finished(self):
        self.story(self.flow, '1', 'planning')
        self.add_op(self.flow, 'run-step', '1', {'plan': PLAN})
        self.add_session(self.flow, step='1', live=True, age=-5)
        self.check(self.one(self.flow), action='finish-op', stage='run')

    def test_an_operation_that_runs_now_gives_no_item(self):
        self.claim(self.flow, 'story-1', 'merge', '1')
        self.add_op(self.flow, 'merge', '1')
        self.check(self.one(self.flow), action='finish-op')
        with journal.op_lock(journal.ops_dir(flow=self.flow), 'merge', '1'):
            self.none(self.flow)
        # the lock that a killed command left
        lock = journal.ops_dir(flow=self.flow) / 'merge-1.lock'
        lock.write_text(json.dumps({'pid': self.dead, 'started': 1}), encoding='utf-8')
        self.check(self.one(self.flow), action='finish-op', stage='merge')

    def test_a_stopped_answer_is_one_item_of_the_chat(self):
        self.story(self.flow, '1', 'done')
        qids = [self.ask(self.flow, 'story-1', 'choice') for _ in range(2)]
        for qid in qids:
            self.add_op(self.flow, 'answer', qid, {'qid': qid})
        item = self.one(self.flow)
        self.check(item, action='finish-op', worker='orchestrator', worker_lives=True,
                   command=f'AP question list --flow {self.flow}')
        self.assertIn(f"a kill stopped the answer of {', '.join(qids)}", item['why'])

    def test_an_unreadable_journal_is_blocked_and_kept(self):
        for name in ('merge-1.json', 'other.json', 'answer-q1.json', 'account-switch.json'):
            with self.subTest(name):
                path = journal.ops_dir(flow=self.flow) / name
                path.write_text('{', encoding='utf-8')
                [item] = [i for i in self.recover(self.flow)['items'] if i['action'] == 'blocked']
                self.assertEqual(item['why'], f'the journal {path} cannot be read')
                self.assertTrue(path.exists())
                path.unlink()


class SwitchedFlow(Recover):
    """A flow whose chat can change its account (the moves are in test_autopilot_switch.py)."""

    def record(self, name):
        """The account record of the Claude folder `name`."""
        return account.current({'CLAUDE_CONFIG_DIR': str(Path(self.tmp.name) / name)})

    def switch(self, flow, *names, ago=10):
        """The chat uses each of the accounts, the last one since `ago` seconds."""
        self.edit_flow_json(flow, owner='chat-1')
        now = common.now()
        for n, name in enumerate(names, 1):
            at = now - ago - 1000 * (len(names) - n)
            with unittest.mock.patch.object(common, 'now', return_value=at):
                self.assertTrue(chataccount.observe(flow, self.record(name), 'chat-1'))

    def of_chat(self, flow, name='a', **kw):
        """A session of the account `name` that started while the chat had its first account."""
        return self.add_session(flow, account=self.record(name), executor='claude', **kw)

    def outcome(self, flow, name, outcome, text):
        """The outcome of a session in the newest switch."""
        acctswitch.edit_switch(
            flow, self.flow_json(flow)['account_switch']['id'],
            lambda switch: switch.update(sessions={name: {'outcome': outcome, 'text': text}}))

    def is_switch(self, item, *moves):
        """The item is the one of the chat that moves these sessions."""
        self.check(item, action='finish-op', worker='orchestrator', worker_lives=True,
                   command=f"AP flow next --flow {item['brief']['flow']} --timeout 0")
        what = f"move {', '.join(moves)}" if moves else 'finish the switch'
        self.assertRegex(item['why'], rf'^the account changed \(.+ → .+\): {what}, then run AP '
                                      'flow recover again$')


class SwitchItem(SwitchedFlow):
    """The sessions that an account switch moves: one item of the chat, and no second one."""

    def setUp(self):
        super().setUp()
        self.flow = self.simple()
        self.write(PLAN, OPEN_PLAN)
        git(self.repo, 'add', '.')
        git(self.repo, 'commit', '-qm', 'add the plan')

    def op(self, *moves, **done):
        """The journal of a switch that a kill stopped, with these open moves."""
        return self.add_op(self.flow, 'account-switch', params={'switch': 'x'}, data={
            'moves': {**{name: {'parts': ['claude']} for name in moves}, **done}})

    def tick(self):
        self.write(PLAN, TICKED_PLAN)
        self.write('cache.py', 'print(1)\n')

    def commit(self):
        git(self.repo, 'add', '.')
        git(self.repo, 'commit', '-qm', 'task 1')

    def test_a_ready_session_is_one_item_of_the_chat(self):
        for name, live in (('live', True), ('lost', False)):
            with self.subTest(name):
                self.flow = self.simple()
                self.claim(self.flow, 'simple-1', 'run')
                s = self.of_chat(self.flow, live=live)
                self.switch(self.flow, 'a')
                self.assertIn(self.one(self.flow)['action'], ('watch', 'resume'))  # no switch yet
                self.switch(self.flow, 'b')
                item = self.one(self.flow)
                self.is_switch(item, s)
                self.assertIn(f"run here: {item['command']}",
                              recovertext.recover_text(self.recover(self.flow)))

    def test_the_command_moves_the_session_and_then_the_worker_goes_on(self):
        self.claim(self.flow, 'simple-1', 'run')
        s = self.of_chat(self.flow, live=True)
        self.switch(self.flow, 'a', 'b')
        words, made = ap_words(self.one(self.flow)['command']), []

        def stop(sdir, message):
            self.change(s, 'state.json', pid=self.dead)
            return acctswitch.stopped(sdir)

        def resume(sdir, target):
            made.append(self.add_session(self.flow, live=True, age=0, restore_from=s,
                                         account=target, executor='claude'))
            self.change(s, 'state.json', status='stopped')
            return {'session': made[0]}
        out = io.StringIO()
        with unittest.mock.patch.object(acctswitch, 'stop_supervisor', stop), \
                unittest.mock.patch.object(acctswitch, 'resume', resume), \
                contextlib.redirect_stdout(out):
            cli.main(words)
        self.assertIn('ACCOUNT CHANGED', out.getvalue())
        self.check(self.one(self.flow), action='continue', session=made[0], worker='simple-1',
                   command=f'AP next {made[0]} --worker simple-1 --catch-up')

    def test_stories_that_move_and_one_that_does_not(self):
        flow = self.epic()
        for sid in ('1', '2'):
            self.story(flow, sid, 'running', worktree=str(self.repo), plan=PLAN)
        first, second = self.of_chat(flow, step='1', live=True), self.of_chat(flow, step='2')
        other = self.of_chat(flow, 'c', step='3')  # a separate account
        self.story(flow, '3', 'running', worktree=str(self.repo), plan=PLAN)
        self.switch(flow, 'a', 'b')
        switch, third = self.recover(flow)['items']
        self.is_switch(switch, first, second)
        self.check(third, action='resume', step='3', command=f'AP resume {other}')

    def test_a_switch_that_is_settled_or_of_a_stopping_flow_gives_no_item(self):
        s = self.of_chat(self.flow, 'b', live=True)
        self.switch(self.flow, 'a', 'b')
        self.check(self.one(self.flow), action='watch', session=s)
        self.change(s, 'session.json', account=self.record('a'))
        self.is_switch(self.one(self.flow), s)
        self.edit_flow_json(self.flow, state='stopping')
        self.check(self.one(self.flow), action='watch', session=s)

    def test_an_open_journal_is_one_item(self):
        s = self.of_chat(self.flow)
        self.switch(self.flow, 'a', 'b')
        path = self.op(s)
        self.is_switch(self.one(self.flow), s)
        # the kill came in the resume: its own journal, and then also the new session
        self.add_op(self.flow, 'resume', params={'session': s}, data={'session': 'new'}, session=s)
        self.is_switch(self.one(self.flow), s)
        self.change(s, 'state.json', status='stopped')
        new = self.of_chat(self.flow, 'b', live=True, age=300, restore_from=s)
        self.is_switch(self.one(self.flow), s)
        # every move is done, only the end of the journal is missing
        path.unlink()
        (journal.ops_dir(sdir=self.sdir(s)) / 'resume.json').unlink()
        self.op(**{s: {'parts': ['claude'], 'outcome': 'moved'}})
        switch, watch = self.recover(self.flow)['items']
        self.is_switch(switch)
        self.check(watch, action='watch', session=new)

    def test_a_pass_that_runs_now_gives_no_item(self):
        s = self.of_chat(self.flow)
        self.switch(self.flow, 'a', 'b')
        with journal.op_lock(journal.ops_dir(flow=self.flow), 'account-switch'):
            self.none(self.flow)
        self.op(s)
        with journal.op_lock(journal.ops_dir(flow=self.flow), 'account-switch'):
            self.none(self.flow)
        self.is_switch(self.one(self.flow), s)

    def test_a_damaged_journal_is_the_only_item(self):
        s = self.of_chat(self.flow)
        self.switch(self.flow, 'a', 'b')
        path = journal.ops_dir(flow=self.flow) / 'account-switch.json'
        path.write_text('{', encoding='utf-8')
        self.check(self.one(self.flow), action='blocked',
                   why=f'the journal {path} cannot be read')
        path.unlink()
        path = journal.ops_dir(sdir=self.sdir(s)) / 'resume.json'
        path.write_text('{', encoding='utf-8')
        self.assertEqual([(i['action'], i['why']) for i in self.recover(self.flow)['items']][1:],
                         [('blocked', f'the journal {path} cannot be read')])

    def test_a_blocked_session_gives_the_step_of_the_user(self):
        for outcome in (None, 'blocked'):  # before and after the first pass
            with self.subTest(outcome=outcome):
                self.flow = self.simple()
                s = self.of_chat(self.flow, live=True)
                self.switch(self.flow, 'a', 'b')
                if outcome:
                    self.outcome(self.flow, s, outcome, 'exact resume lost: x')
                self.tick()
                item = self.one(self.flow)
                self.check(item, action='blocked', session=s, stage='run')
                self.assertTrue(item['why'].startswith(
                    f'the account changed, but session {s} cannot move: exact resume lost: Task 1: '
                    'first has all its boxes ticked but no commit.'), item['why'])
                self.assertIn('Commit the ticked work: git -C ', item['user_step'])
                # it still runs, so an AP resume is not the way
                self.assertNotIn(uncommitted.RESUME_AGAIN, item['user_step'])
                self.assertTrue(item['user_step'].endswith('Then run AP flow recover again.'))
                self.commit()
                self.is_switch(self.one(self.flow), s)
                git(self.repo, 'reset', '-q', '--hard', 'HEAD~1')

    def test_a_held_session_waits_for_the_commit_and_is_then_resumed(self):
        s = self.of_chat(self.flow)
        self.switch(self.flow, 'a', 'b')
        self.outcome(self.flow, s, 'held', 'exact resume lost: Task 1: first')
        self.tick()
        item = self.one(self.flow)
        self.check(item, action='blocked', session=s)
        self.assertIn('Commit the ticked work: git -C ', item['user_step'])
        self.commit()
        self.check(self.one(self.flow), action='resume', command=f'AP resume {s}',
                   why=f'the account changed, and session {s} did not start again')

    def test_a_failed_session_is_resumed_with_its_reason(self):
        s = self.of_chat(self.flow)
        self.switch(self.flow, 'a', 'b')
        self.outcome(self.flow, s, 'failed', 'claude is\nnot logged in')
        expected = {'action': 'resume', 'command': f'AP resume {s}', 'why': 'the account changed, '
                    f'and session {s} did not start again: claude is not logged in'}
        self.check(self.one(self.flow), **expected)
        self.change(s, 'state.json', pid=os.getpid())  # its supervisor does not stop
        self.check(self.one(self.flow), **expected)
        self.change(s, 'state.json', status='stopped')  # the user stopped it
        self.assertEqual(self.one(self.flow)['why'], f'session {s} was stopped')
        # the next switch tries it again
        self.change(s, 'state.json', status='running', pid=self.dead)
        self.switch(self.flow, 'c', ago=5)
        self.is_switch(self.one(self.flow), s)

    def test_a_source_that_a_newer_session_resumed_gives_no_item(self):
        for outcome in ('blocked', 'held', 'failed'):
            for status in ('stopped', 'running'):  # running: lost, before its end is marked
                with self.subTest(outcome=outcome, status=status):
                    self.flow = self.simple()
                    s = self.of_chat(self.flow, status=status)
                    self.switch(self.flow, 'a', 'b')
                    self.outcome(self.flow, s, outcome, 'x')
                    new = self.of_chat(self.flow, 'b', live=True, age=0, restore_from=s)
                    common.write_json(self.sdir(new) / 'worker.json', {'pid': os.getpid()})
                    self.tick()
                    self.none(self.flow)
                    self.commit()
                    self.none(self.flow)
                    git(self.repo, 'reset', '-q', '--hard', 'HEAD~1')

    def test_a_long_limit_session_is_resumed_by_the_user(self):
        s = self.of_chat(self.flow, status='failed')
        self.change(s, 'state.json', last_error='usage limit', limit={'handled_by': 'agent'})
        self.switch(self.flow, 'a', 'b')
        self.check(self.one(self.flow), action='resume', command=f'AP resume {s}')


class SilentWorker(SwitchedFlow):
    """A worker with no lease since the switch: it goes on under its own label."""

    def setUp(self):
        super().setUp()
        self.flow = flows.start_flow('complex', 'build the digest platform',
                                     str(self.repo))['flow']

    def design(self, quiet, ago=60):
        """A design worker that was quiet for `quiet` seconds, and a switch `ago` seconds back."""
        self.claim(self.flow, 'design-1', 'design', lost=False)
        self.lose(self.flow, 'design-1', quiet)
        self.switch(self.flow, 'a', 'b', ago=ago)

    def assert_silent(self, **expected):
        item = self.one(self.flow)
        self.check(item, action='continue', worker='design-1', worker_lives=True,
                   worker_silent=True, replaces=[], restarts=0, **expected)
        self.assertIn('worker design-1 was silent since the account change: send it this brief, '
                      'or start it again under this label:',
                      recovertext.recover_text(self.recover(self.flow)))
        self.assertIn('worker: design-1 (role: design)\n', item['brief']['text'])
        return item

    def test_a_switch_with_no_session_continues_the_old_workers(self):
        for name, quiet in (('a moment', 100), ('longer than the watch gap', 3600)):
            with self.subTest(name):
                self.flow = flows.start_flow('complex', 'x', str(self.repo))['flow']
                self.design(quiet)
                self.assertNotIn('first: ', self.assert_silent(stage='design')['brief']['text'])

    def test_each_worker_of_parallel_stories_continues(self):
        flow = self.epic()
        for sid in ('1', '2'):
            self.story(flow, sid, 'planning', worktree=str(self.repo))
            self.claim(flow, f'story-{sid}', 'plan', sid)
        self.switch(flow, 'a', 'b')
        self.assertEqual([(i['action'], i['step'], i['worker'], i['worker_silent'], i['command'])
                          for i in self.recover(flow)['items']],
                         [('continue', sid, f'story-{sid}', True,
                           f'AP plan --flow {flow} --step {sid}') for sid in ('1', '2')])

    def test_a_worker_that_ran_a_command_since_the_switch_is_not_silent(self):
        self.design(quiet=3600)
        flows.renew_lease(self.flow, 'design-1', 'question add')
        self.check(self.one(self.flow), action='continue', worker='design-1', worker_silent=False)
        # then it is lost for another reason
        self.lose(self.flow, 'design-1', common.WATCH_GAP_S + 60)
        self.switch_ago(common.WATCH_GAP_S + 120)
        self.check(self.one(self.flow), action='new-worker', worker='design-1-r1',
                   worker_silent=False, replaces=['design-1'])

    def switch_ago(self, seconds):
        switch = self.flow_json(self.flow)['account_switch']
        self.edit_flow_json(self.flow, account_switch=dict(
            switch, switched_at=common.now() - seconds))

    def test_a_worker_that_claimed_after_the_switch_is_not_silent(self):
        self.design(quiet=3600)
        flows.claim(self.flow, 'design-2', 'design')  # it replaces design-1
        self.check(self.one(self.flow), worker='design-2', worker_silent=False)

    def test_a_worker_that_runs_a_command_gets_nothing(self):
        self.claim(self.flow, 'design-1', 'design', lost=False)
        with flows.worker_lease(self.flow, 'design-1', 'question wait'):
            self.switch(self.flow, 'a', 'b', ago=-60)  # no lease since: it runs for longer
            self.none(self.flow)
        self.assert_silent()

    def test_a_worker_whose_command_died_is_silent(self):
        self.design(quiet=100)
        lease = flows.lease_file(self.flow, 'design-1')
        common.write_json(lease, dict(common.read_json(lease), holding=True))  # its pid is dead
        self.assert_silent()

    def test_a_worker_that_waits_for_an_answer_keeps_its_session(self):
        flow = self.simple()
        self.claim(flow, 'simple-1', 'run', lost=False)
        s = self.of_chat(flow, 'b', live=True)
        common.write_json(self.sdir(s) / 'worker.json', {
            'pid': None, 'worker': 'simple-1', 'ended': common.now() - 5})
        with flows.worker_lease(flow, 'simple-1', 'question wait'):
            self.switch(flow, 'a', 'b', ago=-60)
            self.none(flow)
        self.check(self.one(flow), action='continue', session=s, worker_silent=True)

    def test_the_new_session_of_a_silent_worker(self):
        flow = self.simple()
        self.claim(flow, 'simple-1', 'run', lost=False)
        self.lose(flow, 'simple-1', 100)
        self.switch(flow, 'a', 'b', ago=60)
        s = self.of_chat(flow, 'b', live=True, age=5)
        # no worker watched it for a moment only: that would be no news with no switch
        self.check(self.one(flow), action='continue', stage='run', worker='simple-1',
                   worker_silent=True, command=f'AP next {s} --worker simple-1 --catch-up')
        common.write_json(self.sdir(s) / 'worker.json', {'pid': os.getpid(), 'worker': 'simple-1'})
        self.none(flow)

    def test_a_lost_session_of_a_silent_worker_keeps_its_own_action(self):
        flow = self.simple()
        self.claim(flow, 'simple-1', 'run')
        s = self.of_chat(flow, 'c')
        self.switch(flow, 'a', 'b')
        self.check(self.one(flow), action='resume', worker='simple-1', worker_silent=True,
                   command=f'AP resume {s}')

    def test_a_silent_worker_with_no_work_left_is_released(self):
        flow = self.epic('1', '2', '3')
        self.claim(flow, 'story-1', 'merge', '1')
        self.switch(flow, 'a', 'b')
        self.assertEqual(self.recover(flow)['notes'], [
            f'worker story-1 has no work left: run AP flow release --flow {flow} --worker story-1'])

    def test_a_stopping_flow_keeps_the_watch_of_its_runner(self):
        flow = self.simple()
        self.claim(flow, 'simple-1', 'run')
        s = self.of_chat(flow, 'b', live=True)
        self.switch(flow, 'a', 'b')
        self.edit_flow_json(flow, state='stopping')
        self.check(self.one(flow), action='watch', session=s, worker_silent=False)


class SeparateRunner(resumes.ResumeCase):
    """The suggested `AP resume` of a lost runner that has its own account."""

    START = resumes.SwitchedAccount.START
    record = resumes.SwitchedAccount.record
    lost = resumes.SwitchedAccount.lost
    switch = resumes.SwitchedAccount.switch
    fake_job = resumes.SwitchedAccount.fake_job

    def test_the_suggested_resume_keeps_the_account_of_a_separate_runner(self):
        ctx = self.lost(record=self.record('C'))
        self.switch(ctx, self.record('A'), self.record('B'))
        with self.in_case(ctx):
            [item] = [i for i in recover.plan(ctx.flow)['items'] if i['step'] == '1']
        self.assertEqual((item['action'], item['command']), ('resume', f'AP resume {resumes.OLD}'))
        with self.in_case(ctx), self.fake_job() as env, \
                unittest.mock.patch.dict(os.environ, account.env_for(self.record('B'), {})), \
                contextlib.redirect_stdout(io.StringIO()):
            cli.main(ap_words(item['command']))
        [new] = self.new_sessions(ctx)
        self.assertEqual(common.read_json(new / 'session.json')['account'], self.record('C'))
        self.assertEqual(env['CLAUDE_CONFIG_DIR'], self.record('C')['claude_config_dir'])


class FinishOp(kill.KillCase):
    """A real command killed at a step: the command that flow recover gives finishes it."""

    def recover(self, ctx):
        res = kill.run_cli(['flow', 'recover', '--flow', ctx.flow, '--json'], ctx.state,
                           cwd=ctx.repo, env=ctx.env)
        self.assertEqual(res.returncode, 0, kill.explain(res))
        return json.loads(res.stdout)['items']

    def finish(self, ctx, killed, kind, **expected):
        """Run the finish-op command after the killed one; its result."""
        self.assertEqual(killed.returncode, kill.KILLED, kill.explain(killed))
        self.assertEqual([r['kind'] for r in kill.left_journals(ctx.state)], [kind])
        [item] = [i for i in self.recover(ctx) if i['action'] == 'finish-op']
        self.assertEqual({k: item[k] for k in expected}, expected)
        res = kill.run_cli(ap_words(item['command']), ctx.state, cwd=item['folder'] or ctx.repo,
                           env=ctx.env)
        self.assertEqual(res.returncode, 0, kill.explain(res))
        self.assertEqual(kill.left_journals(ctx.state), [])
        self.assertFalse([i for i in self.recover(ctx) if i['action'] == 'finish-op'])
        return json.loads(res.stdout.strip().splitlines()[-1])

    def test_the_operations_of_a_story(self):
        case = kill.StoryOperations('test_run_step')
        ctx = case.flow_fixture(self.dir / 'start')
        self.finish(ctx, case.start(ctx, 'design-start.push.done'), 'design-start', stage='plan')
        ctx = case.started_fixture(self.dir / 'open')
        self.finish(ctx, case.open(ctx, 'design-worktree.worktree.done'), 'design-worktree',
                    stage='plan', step='1')
        ctx = case.story_fixture(self.dir / 'run')
        self.addCleanup(case.cleanup, ctx)
        out = self.finish(ctx, case.run_step(ctx, 'run-step.launch.done'), 'run-step',
                          stage='run', step='1',
                          folder=case.info(ctx)['steps']['1']['worktree'])
        self.assertTrue(out['resumed'])
        self.assertEqual(len(list((ctx.state / 'sessions').iterdir())), 1)

    def test_a_run_in_a_new_worktree_keeps_its_runner_arguments(self):
        case = kill.RunNewWorktree('test_a_kill_at_every_point_ends_like_a_run_with_no_kill')
        ctx = case.fixture(self.dir / 'case')
        self.addCleanup(case.cleanup, ctx)
        args = ['run', '--plan', kill.PLAN_REL, '--new-worktree', '--flow', ctx.flow, '--',
                '--skip-finalize']
        killed = kill.run_cli(args, ctx.state, 'new-worktree.restore.done', cwd=ctx.repo,
                              env=ctx.env)
        out = self.finish(ctx, killed, 'new-worktree', stage='run', step=None)
        meta = common.read_json(ctx.state / 'sessions' / out['session'] / 'session.json')
        self.assertEqual(meta['cli_args'], ['--skip-finalize'])

    def test_a_publish_then_a_merge(self):
        case = kill.Publish('test_a_story_publish_on_github')
        ctx = case.story_fixture(self.dir / 'case')
        self.finish(ctx, case.command(ctx, 'publish.push.done'), 'publish', stage='publish',
                    step='1', session=ctx.session)
        # the pull request is open: the next stage is the merge, never publish again
        [item] = [i for i in self.recover(ctx) if i['step'] == '1']
        self.assertEqual((item['action'], item['stage']), ('new-worker', 'merge'))
        killed = kill.run_cli(ap_words(item['command']), ctx.state, 'merge.push.done',
                              cwd=ctx.repo, env=ctx.env)
        self.finish(ctx, killed, 'merge', stage='merge', step='1')
        # the story is merged: nothing of it is left, and story 2 can start
        self.assertEqual([(i['step'], i['action'], i['stage']) for i in self.recover(ctx)],
                         [('2', 'new-worker', 'plan')])


if __name__ == '__main__':
    unittest.main()
