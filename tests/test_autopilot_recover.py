"""flow recover: the one action that continues each lost part of a flow after a kill.

A lost worker is a claim with no lease for the watch gap. A lost session is a fake one whose
supervisor pid is dead. Nothing here starts a runner, except the real operations that the tests
of FinishOp kill; those use the fixtures and the fake runner of test_autopilot_kill.
"""
import json
from pathlib import Path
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
    account, acctswitch, chataccount, cli, common, conductrec, flows, journal, questions,
    recover, recovertext, timing)
from test_autopilot_flows import git  # noqa: E402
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


class Triage(Recover):

    def test_one_story(self):
        flow = flows.start_flow(None, 'add caching', str(self.repo))['flow']
        qid = self.ask(flow, 'orchestrator', 'triage', options=['one story', 'an epic'])
        questions.answer(qid, choice=1, by='user')
        self.assertIn('--kind simple', self.one(flow)['command'])


class Journals(Recover):
    """An operation that a kill stopped: one item, with the command that finishes it."""

    def setUp(self):
        super().setUp()
        self.flow = self.epic()
        self.story(self.flow, '2', 'failed')
        self.story(self.flow, '1', 'running', worktree=str(self.repo), branch='story-1')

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

    def commit(self):
        git(self.repo, 'add', '.')
        git(self.repo, 'commit', '-qm', 'task 1')

    def test_a_switch_that_is_settled_or_of_a_stopping_flow_gives_no_item(self):
        s = self.of_chat(self.flow, 'b', live=True)
        self.switch(self.flow, 'a', 'b')
        self.check(self.one(self.flow), action='watch', session=s)
        self.change(s, 'session.json', account=self.record('a'))
        self.is_switch(self.one(self.flow), s)
        self.edit_flow_json(self.flow, state='stopping')
        self.check(self.one(self.flow), action='watch', session=s)


if __name__ == '__main__':
    unittest.main()
