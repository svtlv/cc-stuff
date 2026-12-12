"""Story 4: the key `driver_steps` and the conductor record of a flow (`conductrec`).

Each test has its own temporary state folder, home and config files. No test starts a conductor,
a runner or a watchdog; the dead conductor is a short Python process that has exited.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
from autopilot_driver import (  # noqa: E402
    common, conductrec, flowdone, flows, mirror, recover, simplestory, timing)

FLOW = 'flow-20261210-040000-abcd'


def dead_pid():
    """The pid of a process that has exited."""
    proc = subprocess.Popen([sys.executable, '-c', 'pass'])
    proc.wait()
    return proc.pid


class TempCase(unittest.TestCase):
    """A temporary state folder, home, global config and repository folder."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='ap-conductrec-')).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.state, self.repo, self.home = (self.tmp / n for n in ('state', 'repo', 'home'))
        for folder in (self.state, self.repo, self.home):
            folder.mkdir()
        self.global_config = self.tmp / 'autopilot.config'
        env = mock.patch.dict(os.environ, {
            'AUTOPILOT_STATE_DIR': str(self.state), 'HOME': str(self.home),
            'USERPROFILE': str(self.home), 'AUTOPILOT_CONFIG': str(self.global_config),
            'AUTOPILOT_LAUNCH_METHOD': 'popen'})
        env.start()
        self.addCleanup(env.stop)
        root = mock.patch.object(common, 'git_root', side_effect=lambda *a: str(self.repo))
        root.start()
        self.addCleanup(root.stop)

    def make_flow(self, flow=FLOW, kind='complex', state='active', **fields):
        common.write_json(common.flow_dir(flow, create=True) / 'flow.json',
                          {'flow': flow, 'kind': kind, 'state': state, 'stage': 'design',
                           'repo': str(self.repo), **fields})
        return flow


class DriverSteps(TempCase):
    """timing.driver_steps: on by default (Story 14); only the value `off` turns it off."""

    def config(self, global_text=None, repo_text=None):
        for path, text in ((self.global_config, global_text),
                           (self.repo / '.autopilot/config', repo_text)):
            if text is None:
                if path.exists():
                    path.unlink()
            else:
                path.parent.mkdir(exist_ok=True)
                path.write_text(text, encoding='utf-8')

    def test_a_missing_key_or_file_turns_it_on(self):
        self.config()
        self.assertTrue(timing.driver_steps())
        self.config('[timeouts]\ndecide = 1h\n', '# driver_steps = off\n')
        self.assertTrue(timing.driver_steps())

    def test_the_key_on_turns_it_on(self):
        for value in ('on', 'ON', 'On'):
            with self.subTest(value=value):
                self.config(f'driver_steps = {value}\n')
                self.assertTrue(timing.driver_steps())
                self.config(None, f'driver_steps = {value}\n')
                self.assertTrue(timing.driver_steps())

    def test_only_the_value_off_turns_it_off(self):
        for value in ('off', 'OFF', 'Off', ' off '):
            with self.subTest(value=value):
                self.config(f'driver_steps = {value}\n')
                self.assertFalse(timing.driver_steps())
                self.config(None, f'driver_steps = {value}\n')
                self.assertFalse(timing.driver_steps())

    def test_a_junk_value_keeps_it_on(self):
        for value in ('yes', 'true', '1', '0', 'false', 'no', 'of', ''):
            with self.subTest(value=value):
                self.config(f'driver_steps = {value}\n')
                self.assertTrue(timing.driver_steps())

    def test_only_the_top_level_key_counts(self):
        self.config('[timeouts]\ndriver_steps = off\n')
        self.assertTrue(timing.driver_steps())
        self.config('driver_steps = off\n[timeouts]\ndecide = 1h\n')
        self.assertFalse(timing.driver_steps())

    def test_the_repository_value_wins_over_the_global_one(self):
        self.config('driver_steps = on\n', 'driver_steps = off\n')
        self.assertFalse(timing.driver_steps())
        self.config('driver_steps = off\n', 'driver_steps = on\n')
        self.assertTrue(timing.driver_steps())
        self.config('driver_steps = off\n', 'driver_steps = yes\n')
        self.assertTrue(timing.driver_steps())
        # a repository file with no key keeps the global value
        self.config('driver_steps = off\n', '[timeouts]\ndecide = 1h\n')
        self.assertFalse(timing.driver_steps())

    def test_the_repository_of_the_flow_counts_outside_its_folder(self):
        # the watchdog runs in its own folder: it gives the repository of the flow
        other = self.tmp / 'other'
        (other / '.autopilot').mkdir(parents=True)
        (other / '.autopilot/config').write_text('driver_steps = off\n', encoding='utf-8')
        self.config()
        self.assertTrue(timing.driver_steps())
        self.assertFalse(timing.driver_steps(str(other)))
        self.assertTrue(timing.driver_steps(str(self.repo)))


class Record(TempCase):
    """read, edit, update and alive."""

    def test_a_flow_with_no_record_reads_none(self):
        self.make_flow()
        self.assertIsNone(conductrec.read(FLOW))
        self.assertFalse((common.flow_dir(FLOW) / conductrec.RECORD).exists())

    def test_the_record_round_trip_keeps_each_field(self):
        self.make_flow()
        fields = {'pid': 123, 'token': 'tok', 'state': 'waiting', 'stage': 'design-review',
                  'step': 'review-question', 'design_session': 's1', 'superseded': ['s0'],
                  'handled': {'7:ab12': 'd-1', '9:cd34': 'q-2'}, 'check': 'ready',
                  'explain': 'epic-explain.md', 'review_qid': 'q-3'}
        out = conductrec.update(FLOW, **fields)
        rec = conductrec.read(FLOW)
        self.assertEqual(rec, out)
        for key, value in fields.items():
            self.assertEqual(rec[key], value, key)
        self.assertTrue(rec['updated'])
        raw = json.loads((common.flow_dir(FLOW) / conductrec.RECORD).read_text(encoding='utf-8'))
        self.assertEqual(set(raw), set(conductrec.DEFAULTS))

    def test_a_new_record_has_each_field_at_its_default(self):
        self.make_flow()
        rec = conductrec.update(FLOW, design_session='s1')
        self.assertEqual((rec['state'], rec['handled'], rec['superseded'], rec['review_qid']),
                         ('running', {}, [], None))
        rec['handled']['x'] = 'y'  # a copy: the defaults stay empty
        self.assertEqual(conductrec.DEFAULTS['handled'], {})
        self.assertEqual(conductrec.read(FLOW)['handled'], {})

    def test_an_edit_keeps_the_other_fields(self):
        self.make_flow()
        conductrec.update(FLOW, design_session='s1', handled={'1:a': 'd-1'})
        with conductrec.edit(FLOW) as rec:
            rec['superseded'].append(rec['design_session'])
            rec.update(design_session=None, handled={})
        rec = conductrec.read(FLOW)
        self.assertEqual((rec['design_session'], rec['superseded'], rec['handled']),
                         (None, ['s1'], {}))

    def test_an_error_in_the_block_writes_nothing(self):
        self.make_flow()
        conductrec.update(FLOW, step='one')
        with self.assertRaises(RuntimeError):
            with conductrec.edit(FLOW) as rec:
                rec['step'] = 'two'
                raise RuntimeError('stop')
        self.assertEqual(conductrec.read(FLOW)['step'], 'one')

    def test_a_bad_state_is_refused(self):
        self.make_flow()
        with self.assertRaises(ValueError):
            conductrec.update(FLOW, state='paused')
        self.assertIsNone(conductrec.read(FLOW))

    def test_an_unknown_flow_has_no_record_and_gets_no_lock_file(self):
        with self.assertRaises(flows.FlowError):
            conductrec.update(FLOW, step='one')
        self.assertIsNone(conductrec.read(FLOW))
        self.assertFalse(common.flow_dir(FLOW).exists())

    def test_parallel_updates_lose_no_handled_prompt(self):
        self.make_flow()

        def add(n):
            with conductrec.edit(FLOW) as rec:
                rec['handled'][f'{n}:k'] = f'd-{n}'

        threads = [threading.Thread(target=add, args=(n,)) for n in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(len(conductrec.read(FLOW)['handled']), 8)

    def test_alive_needs_a_live_pid_with_the_same_start_token(self):
        self.assertFalse(conductrec.alive(None))
        self.assertFalse(conductrec.alive({'pid': None}))
        self.assertFalse(conductrec.alive({'pid': dead_pid(), 'token': None}))
        self.assertTrue(conductrec.alive({'pid': os.getpid(), 'token': common.own_token()}))
        self.assertTrue(conductrec.alive({'pid': os.getpid(), 'token': None}))
        if common.own_token():  # a pid used again by another process is not the conductor
            self.assertFalse(conductrec.alive({'pid': os.getpid(), 'token': 'another start'}))


class RestartDue(TempCase):
    """restart_due: the test of the watchdog pass (Task 5)."""

    def setUp(self):
        super().setUp()
        self.make_flow()
        self.dead = dead_pid()

    def record(self, state, pid=None):
        conductrec.update(FLOW, state=state, pid=self.dead if pid is None else pid,
                          token=None)

    def test_a_dead_conductor_of_an_open_record_is_due(self):
        for state in ('running', 'waiting'):
            with self.subTest(state=state):
                self.record(state)
                self.assertTrue(conductrec.restart_due(FLOW, False))
                self.assertTrue(conductrec.restart_due(FLOW, False, flows.load_flow(FLOW)))

    def test_a_done_or_stopped_record_is_not_due(self):
        for state in conductrec.FINAL:
            with self.subTest(state=state):
                self.record(state)
                self.assertFalse(conductrec.restart_due(FLOW, False))

    def test_a_live_conductor_is_not_due(self):
        conductrec.update(FLOW, state='running', pid=os.getpid(), token=common.own_token())
        self.assertFalse(conductrec.restart_due(FLOW, False))

    def test_a_finished_flow_is_not_due(self):
        self.record('running')
        self.assertTrue(conductrec.restart_due(FLOW, False))
        self.assertFalse(conductrec.restart_due(FLOW, True))

    def test_a_quiet_flow_is_not_due(self):
        self.record('waiting')
        for state in flows.QUIET_STATES:
            with self.subTest(state=state):
                self.make_flow(state=state)
                self.assertFalse(conductrec.restart_due(FLOW, False))

    def test_a_pending_flow_or_a_flow_with_no_record_is_not_due(self):
        for kind in flows.KINDS:
            with self.subTest(kind=kind):
                self.make_flow(kind=kind)
                self.assertFalse(conductrec.restart_due(FLOW, False))  # no record
        self.record('running')
        self.make_flow(kind=flows.PENDING)
        self.assertFalse(conductrec.restart_due(FLOW, False))
        self.assertFalse(conductrec.restart_due('flow-unknown', False))


class Pending(TempCase):
    """pending, locked and the restart budget of the watchdog (Task 5)."""

    def setUp(self):
        super().setUp()
        self.make_flow()
        self.dead = dead_pid()

    record = RestartDue.record

    def test_pending_holds_for_a_live_or_a_dead_conductor(self):
        self.record('waiting')
        self.assertEqual(conductrec.pending(FLOW, False)['state'], 'waiting')
        conductrec.update(FLOW, pid=os.getpid(), token=common.own_token())
        self.assertIsNotNone(conductrec.pending(FLOW, False))
        self.assertFalse(conductrec.restart_due(FLOW, False))
        self.assertIsNone(conductrec.pending(FLOW, True))

    def test_a_refused_record_has_no_work(self):
        self.record('running')
        conductrec.update(FLOW, refused='no progress')
        self.assertIsNone(conductrec.pending(FLOW, False))
        self.assertFalse(conductrec.restart_due(FLOW, False))

    def test_a_done_record_stays_done_when_a_failed_story_is_queued_again(self):
        """No conductor starts again for it. An active flow gives the story to the chat worker
        path (`flow recover`), and a finished one (`flow done` by hand) stays finished."""
        for state, items in (('active', [('new-worker', '2', 'plan')]), ('done', [])):
            with self.subTest(flow=state), \
                    mock.patch.object(timing, 'driver_steps', return_value=True):
                self.make_flow(epic={'branch': 'epic/x', 'worktree': str(self.repo)}, steps={
                    '1': {'state': 'done'}, '2': {'state': 'failed', 'depends_on': ['1']}})
                self.record('waiting')
                self.assertTrue(conductrec.owns(FLOW, False))
                conductrec.update(FLOW, state='done', step='done')  # the end rule: each ended
                with flows.edit_flow(FLOW) as info:
                    info['state'] = state
                flows.set_step(FLOW, '2', 'queued', reason='by hand')
                info = flows.load_flow(FLOW)
                finished = flowdone.flow_finished(info)
                self.assertEqual((info['state'], info['steps']['2']['state'], finished),
                                 (state, 'queued', state == 'done'))
                self.assertIsNone(conductrec.pending(FLOW, finished))
                self.assertIs(conductrec.owns(FLOW, finished), False)
                self.assertFalse(conductrec.restart_due(FLOW, finished))
                self.assertEqual([(i['action'], i['step'], i['stage'])
                                  for i in recover.plan(FLOW)['items']], items)

    def test_a_live_holder_of_the_process_lock_is_not_due(self):
        self.record('running')  # a new process that did not write its pid yet
        self.assertFalse(conductrec.locked(FLOW))
        with common.file_lock(common.flow_dir(FLOW) / conductrec.PROCESS_LOCK):
            self.assertTrue(conductrec.locked(FLOW))
            self.assertFalse(conductrec.restart_due(FLOW, False))
        self.assertTrue(conductrec.restart_due(FLOW, False))

    def test_three_starts_with_no_progress_give_refused(self):
        self.record('running')
        for n in range(1, conductrec.MAX_RESTARTS + 1):
            self.assertTrue(conductrec.count_restart(FLOW))
            self.assertEqual(conductrec.read(FLOW)['restarts'], n)
            conductrec.update(FLOW, pid=self.dead, token=None)  # no step field changes
        self.assertFalse(conductrec.count_restart(FLOW))
        rec = conductrec.read(FLOW)
        self.assertIn('3 times with no progress', rec['refused'])
        self.assertEqual(rec['restarts'], conductrec.MAX_RESTARTS)
        self.assertFalse(conductrec.restart_due(FLOW, False))

    def test_progress_starts_the_count_again(self):
        self.record('running')
        for _ in range(conductrec.MAX_RESTARTS):
            self.assertTrue(conductrec.count_restart(FLOW))
        conductrec.update(FLOW, step='check')  # the last start made progress
        self.assertTrue(conductrec.count_restart(FLOW))
        self.assertEqual(conductrec.read(FLOW)['restarts'], 1)
        self.assertIsNone(conductrec.read(FLOW)['refused'])


class SimpleFlow(TempCase):
    """A SIMPLE flow (Story 15): its conductor has work until the flow is closed."""

    record = RestartDue.record

    def setUp(self):
        super().setUp()
        self.dead = dead_pid()
        self.global_config.write_text('driver_steps = on\n', encoding='utf-8')

    def simple(self, **fields):
        """The simple flow with these fields; (its flow.json, whether it is finished)."""
        self.make_flow(kind='simple', **fields)
        info = flows.load_flow(FLOW)
        return info, flowdone.flow_finished(info)

    def record_of_a_flow(self):
        self.simple()
        self.record('running')

    def work(self, info, finished):
        """(pending, owns, restart_due) of the flow; the same with and with no given flow.json."""
        found = [(conductrec.pending(FLOW, finished, given) is not None,
                  conductrec.owns(FLOW, finished, given),
                  conductrec.restart_due(FLOW, finished, given)) for given in (info, None)]
        self.assertEqual(found[0], found[1])
        return found[0]

    def test_an_active_simple_flow_is_work_of_its_conductor(self):
        info, finished = self.simple()
        self.assertEqual(self.work(info, finished), (False, False, False))  # no record
        self.record('running')
        self.assertEqual(self.work(info, finished), (True, True, True))
        conductrec.update(FLOW, pid=os.getpid(), token=common.own_token())
        self.assertEqual(self.work(info, finished), (True, True, False))

    def test_a_published_flow_that_is_not_closed_is_still_work(self):
        """A kill between the publish record and the close of the flow (Story 15)."""
        self.record_of_a_flow()
        info, finished = self.simple(publish={'pr': 'https://example.invalid/pr/1'})
        self.assertIs(finished, True)
        self.assertEqual(self.work(info, finished), (True, True, True))

    def test_a_quiet_flow_is_no_work_also_with_a_publish(self):
        self.record_of_a_flow()
        for state in flows.QUIET_STATES:
            for publish in (None, {'pr': 'https://example.invalid/pr/1'}):
                with self.subTest(state=state, publish=publish):
                    self.assertEqual(self.work(*self.simple(state=state, publish=publish)),
                                     (False, False, False))

    def test_a_final_or_refused_record_and_the_key_off(self):
        self.record_of_a_flow()
        info, finished = self.simple()
        for state in conductrec.FINAL:
            with self.subTest(state=state):
                self.record(state)
                self.assertEqual(self.work(info, finished), (False, False, False))
        self.record('running')
        conductrec.update(FLOW, refused='no progress')  # no chat worker takes its place
        self.assertEqual(self.work(info, finished), (False, True, False))
        conductrec.update(FLOW, refused=None)
        self.global_config.write_text('driver_steps = off\n', encoding='utf-8')
        self.assertIs(conductrec.owns(FLOW, finished, info), False)

    def test_a_finished_complex_flow_is_no_work(self):
        self.make_flow()
        self.record('running')
        self.assertEqual(self.work(flows.load_flow(FLOW), True), (False, False, False))

    def test_the_kind_test_and_the_reason_of_an_idle_flow(self):
        for info, simple, reason in (
                (None, False, 'unknown flow'), ({'kind': 'simple'}, True, None),
                ({'kind': 'complex'}, False, None),
                ({'kind': flows.PENDING}, False, 'the flow is pending, not simple or complex'),
                ({'kind': 'simple', 'state': 'stopping'}, True, 'the flow is stopping')):
            with self.subTest(info=info):
                self.assertIs(simplestory.is_simple(info), simple)
                self.assertEqual(simplestory.idle_reason(info), reason)
        self.global_config.write_text('driver_steps = off\n', encoding='utf-8')
        self.assertEqual(simplestory.idle_reason({'kind': 'simple'}), 'driver_steps is off')


class VirtualStory(TempCase):
    """The helpers of `simplestory` that take a story of an epic or the one of a SIMPLE flow."""

    PLAN = 'docs/plans/20261211-cache.md'

    def setUp(self):
        super().setUp()
        self.wt = self.tmp / 'run-worktree'
        self.make_flow(kind='simple', steps={})

    def info(self, **fields):
        """The flow.json of the simple flow with these fields."""
        self.make_flow(kind='simple', steps={}, **fields)
        return flows.load_flow(FLOW)

    def with_run(self, **fields):
        self.wt.mkdir(exist_ok=True)
        return self.info(run={'path': str(self.wt), 'branch': 'cache', 'base': 'master'}, **fields)

    @staticmethod
    def put(folder, rel):
        path = Path(folder) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('# Plan\n', encoding='utf-8')
        return path

    def test_the_worktree_of_the_story(self):
        info = self.info()
        self.assertEqual(simplestory.worktree_of(info, 'simple'), str(self.repo))
        info = self.with_run()
        self.assertEqual(simplestory.worktree_of(info, 'simple'), str(self.wt))
        self.wt.rmdir()  # flow cleanup removed it
        self.assertEqual(simplestory.worktree_of(info, 'simple'), str(self.repo))
        for sid in (None, '1'):
            self.assertIsNone(simplestory.worktree_of(info, sid))

    def test_a_story_of_an_epic_stays_as_it_was(self):
        step = {'state': 'running', 'worktree': '/wt/2', 'plan': 'p.md'}
        info = {'flow': FLOW, 'kind': 'complex', 'repo': str(self.repo), 'steps': {'2': step}}
        for sid in ('2', 2):
            self.assertIs(simplestory.step_of(info, sid), step)
            self.assertEqual(simplestory.worktree_of(info, sid), '/wt/2')
        for sid in ('9', 'simple', None):
            self.assertEqual(simplestory.step_of(info, sid), {})
            self.assertIsNone(simplestory.worktree_of(info, sid))
        self.assertEqual(simplestory.step_of(None, '2'), {})

    def test_the_session_of_a_story(self):
        for meta, sid, wanted in (({'step': '2'}, '2', True), ({'step': '2'}, '3', False),
                                  ({'step': None}, '2', False), ({}, '2', False),
                                  ({}, 'simple', True), ({'step': None}, 'simple', True),
                                  ({'step': '2'}, 'simple', False)):
            with self.subTest(meta=meta, sid=sid):
                self.assertIs(simplestory.of_story(meta, sid), wanted)

    def test_the_stories_of_a_flow_and_the_story_of_a_session(self):
        simple, epic = self.info(), {'kind': 'complex', 'steps': {'2': {}, '10': {}}}
        for info, ids in ((simple, ['simple']), (epic, ['2', '10']),
                          (dict(epic, steps={}), []), ({'kind': 'pending'}, []), (None, [])):
            with self.subTest(info=info):
                self.assertEqual(simplestory.story_ids(info), ids)
        for info, meta, sid in ((simple, {}, 'simple'), (simple, {'step': None}, 'simple'),
                                (epic, {'step': 2}, '2'), (epic, {'step': None}, None),
                                (None, {}, None)):
            with self.subTest(info=info, meta=meta):
                self.assertEqual(simplestory.story_of(info, meta), sid)

    def test_the_view_follows_the_flow(self):
        def view(**fields):
            found = simplestory.step_of(self.info(**fields), 'simple')
            return found['state'], found['session'], found['pr']
        self.assertEqual(view(), ('queued', None, None))  # the conductor made no pass yet
        conductrec.update_story(FLOW, 'simple', stage='plan', plan_session='p1')
        self.assertEqual(view(), ('planning', None, None))
        conductrec.update_story(FLOW, 'simple', stage='run', run_session='r1', title='Cache')
        self.assertEqual(view(), ('running', 'r1', None))
        published = {'pr': 'https://example.invalid/pr/1', 'session': 'r1'}
        self.assertEqual(view(publish=published), ('running', 'r1', published['pr']))
        self.assertEqual(view(publish=published, state='done'), ('done', 'r1', published['pr']))

    def test_the_view_has_the_plan_the_title_and_the_folder(self):
        conductrec.update_story(FLOW, 'simple', stage='run', plan_file=self.PLAN, title='Cache')
        plan = self.put(self.repo, self.PLAN)
        found = simplestory.view(self.info())
        self.assertEqual((found['title'], found['plan'], found['worktree']),
                         ('Cache', str(plan), str(self.repo)))
        plan.unlink()
        self.assertIsNone(simplestory.view(self.info())['plan'])

    def test_the_order_of_the_places_of_the_plan(self):
        """The worst place first: each better one wins when its file comes."""
        conductrec.update_story(FLOW, 'simple', stage='run', plan_file=self.PLAN)
        info, done = self.with_run(), 'docs/plans/completed/20261211-cache.md'
        self.assertIsNone(simplestory.plan_path(info))
        # an old copy in the repository never hides the plan that the run ticked
        for folder, rel in ((self.repo, done), (self.repo, self.PLAN), (self.wt, done),
                            (self.wt, self.PLAN)):
            path = self.put(folder, rel)
            with self.subTest(path=path):
                self.assertEqual(simplestory.plan_path(info), path)

    def test_the_file_that_the_flow_started_with(self):
        given = self.put(self.repo, self.PLAN)
        info = self.info(plan=str(given))  # flow start writes the absolute path
        self.assertEqual(simplestory.plan_path(info), given)
        moved = self.put(self.wt, self.PLAN)  # the run moved it into its worktree
        given.unlink()
        self.assertEqual(simplestory.plan_path(self.with_run(plan=str(given))), moved)
        # `Plan again` made another plan: the story record has it
        other = self.put(self.repo, 'docs/plans/20261211-other.md')
        conductrec.update_story(FLOW, 'simple', plan_file='docs/plans/20261211-other.md')
        self.assertEqual(simplestory.plan_path(self.info(plan=str(given))), other)

    def test_a_given_plan_outside_the_repository(self):
        given = self.put(self.tmp / 'notes', 'plan.md')
        info = self.with_run(plan=str(given))
        self.assertEqual(simplestory.plan_path(info), given)
        given.unlink()
        self.assertIsNone(simplestory.plan_path(info))
        archived = self.put(self.tmp / 'notes', 'completed/plan.md')
        self.assertEqual(simplestory.plan_path(info), archived)

    def test_a_plan_with_the_other_date_form(self):
        conductrec.update_story(FLOW, 'simple', plan_file=self.PLAN)
        path = self.put(self.repo, 'docs/plans/completed/2026-12-11-cache.md')
        self.assertEqual(simplestory.plan_path(self.info()), path)

    def test_a_path_out_of_the_folder_is_no_plan(self):
        outside = self.put(self.tmp / 'notes', 'plan.md')
        conductrec.update_story(FLOW, 'simple', plan_file='../notes/plan.md')
        self.assertIsNone(simplestory.plan_path(self.info()))
        conductrec.update_story(FLOW, 'simple', plan_file='docs')  # a folder
        (self.repo / 'docs').mkdir()
        self.assertIsNone(simplestory.plan_path(self.info()))
        link = self.repo / 'docs/plan.md'
        try:
            link.symlink_to(outside)
        except (OSError, NotImplementedError):
            self.skipTest('no symbolic links here')
        conductrec.update_story(FLOW, 'simple', plan_file='docs/plan.md')
        self.assertIsNone(simplestory.plan_path(self.info()))

    def test_a_damaged_record_is_no_story(self):
        for data in ([], {'stories': None}, {'stories': []}, {'stories': {'simple': 'x'}}):
            with self.subTest(data=data):
                common.write_json(conductrec.path(FLOW), data)
                self.assertEqual(simplestory.saved_story(self.info()), {})
        self.assertEqual(simplestory.saved_story({'kind': 'simple'}), {})


class StoryRecord(TempCase):
    """The story map of the record (Story 11): story and update_story."""

    def setUp(self):
        super().setUp()
        self.make_flow()

    def test_a_story_with_no_record_has_each_field_at_its_default(self):
        for rec in (None, {}, {'stories': None}, conductrec.update(FLOW, step='one')):
            with self.subTest(rec=rec):
                self.assertEqual(conductrec.story(rec, 'A'), conductrec.STORY_DEFAULTS)
        story = conductrec.story(None, 'A')
        story['failed']['s1'] = {'refs': ['d1'], 'answered': False}
        story['superseded'].append('s0')  # a copy: the defaults stay empty
        story['fix']['ci-failed'] = {'refs': ['d1']}
        self.assertEqual([conductrec.STORY_DEFAULTS[k] for k in ('failed', 'superseded', 'fix')],
                         [{}, [], {}])

    def test_the_fields_of_the_end_stages_have_defaults_in_an_older_record(self):
        rec = conductrec.update(FLOW, stories={'A': {'stage': 'ran', 'run_session': 'r1'}})
        story = conductrec.story(rec, 'A')
        self.assertEqual((story['stage'], story['ci'], story['fix']), ('ran', None, {}))
        self.assertIsNone(rec['epic'])
        data = common.read_json(conductrec.path(FLOW))
        del data['epic']
        common.write_json(conductrec.path(FLOW), data)
        self.assertIsNone(conductrec.read(FLOW)['epic'])

    def test_the_fields_and_the_stages_of_a_simple_flow(self):
        """Story 15: the own fields have defaults in an older record, and each own stage is taken."""
        rec = conductrec.update(FLOW, stories={'simple': {'stage': 'plan'}})
        story = conductrec.story(rec, 'simple')
        self.assertEqual({key: story[key] for key in ('title', 'goal', 'place', 'explain',
                                                      'question', 'revisions', 'published')},
                         {'title': None, 'goal': None, 'place': None, 'explain': None,
                          'question': None, 'revisions': 0, 'published': None})
        for stage in ('plan', 'explain', 'decide', 'run', 'publish'):
            self.assertEqual(conductrec.update_story(FLOW, 'simple', stage=stage)['stage'], stage)
        self.assertEqual(conductrec.STORY_DEFAULTS['stage'], 'worktree')  # an epic story: as before

    def test_update_story_keeps_each_field_and_the_other_stories(self):
        conductrec.update(FLOW, step='stories', design_session='d1')
        out = conductrec.update_story(FLOW, 'A', stage='plan', plan_session='p1')
        self.assertEqual((out['stage'], out['plan_session'], out['run_session']),
                         ('plan', 'p1', None))
        conductrec.update_story(FLOW, 'C', stage='worktree')
        conductrec.update_story(FLOW, 'A', stage='run', run_session='r1', plan_file='p.md',
                                failed={'r0': {'refs': ['d-3'], 'answered': True}})
        rec = conductrec.read(FLOW)
        self.assertEqual((rec['step'], rec['design_session']), ('stories', 'd1'))
        self.assertEqual(sorted(rec['stories']), ['A', 'C'])
        a = conductrec.story(rec, 'A')
        self.assertEqual((a['stage'], a['plan_session'], a['run_session'], a['plan_file']),
                         ('run', 'p1', 'r1', 'p.md'))
        self.assertEqual(a['failed'], {'r0': {'refs': ['d-3'], 'answered': True}})
        self.assertEqual(set(rec['stories']['A']), set(conductrec.STORY_DEFAULTS))
        self.assertEqual(conductrec.story(rec, 'C')['stage'], 'worktree')

    def test_each_story_stage_is_taken_and_a_bad_one_is_refused(self):
        for stage in conductrec.STORY_STAGES:
            self.assertEqual(conductrec.update_story(FLOW, 'A', stage=stage)['stage'], stage)
        with self.assertRaises(ValueError):
            conductrec.update_story(FLOW, 'A', stage='merged')
        self.assertEqual(conductrec.story(conductrec.read(FLOW), 'A')['stage'], 'ended')

    def test_a_bad_stories_value_is_replaced(self):
        conductrec.update(FLOW, stories=None)
        conductrec.update_story(FLOW, 'A', stage='plan')
        self.assertEqual(conductrec.story(conductrec.read(FLOW), 'A')['stage'], 'plan')

    def test_parallel_story_updates_lose_no_story(self):
        threads = [threading.Thread(target=conductrec.update_story, args=(FLOW, f'S{n}'),
                                    kwargs={'stage': 'plan', 'plan_session': f'p{n}'})
                   for n in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(len(conductrec.read(FLOW)['stories']), 8)

    def test_a_story_change_is_progress_for_the_restart_budget(self):
        self.assertIn('stories', conductrec.PROGRESS)
        conductrec.update(FLOW, state='running', pid=dead_pid(), token=None)
        for _ in range(conductrec.MAX_RESTARTS):
            self.assertTrue(conductrec.count_restart(FLOW))
        conductrec.update_story(FLOW, 'A', stage='run', run_session='r1')
        self.assertTrue(conductrec.count_restart(FLOW))
        self.assertEqual(conductrec.read(FLOW)['restarts'], 1)
        before = conductrec.progress_mark(conductrec.read(FLOW))
        conductrec.update_story(FLOW, 'A', stage='ran')
        self.assertNotEqual(conductrec.progress_mark(conductrec.read(FLOW)), before)
        before = conductrec.progress_mark(conductrec.read(FLOW))
        conductrec.update(FLOW, epic={'pr': None, 'ask': {'qid': 'q-1', 'why': 'epic-publish'}})
        self.assertNotEqual(conductrec.progress_mark(conductrec.read(FLOW)), before)


class ChangeProgress(TempCase):
    """The change map of the record (Story 13): change and update_change."""

    def setUp(self):
        super().setUp()
        self.make_flow()

    def test_a_story_with_no_change_has_each_field_at_its_default(self):
        for rec in (None, {}, {'changes': None}, conductrec.update(FLOW, step='stories')):
            with self.subTest(rec=rec):
                self.assertEqual(conductrec.change(rec, '1'), conductrec.CHANGE_DEFAULTS)
        entry = conductrec.change(None, '1')
        entry['wanted'].append('c1')  # a copy: the defaults stay empty
        entry['refs']['c1'] = 'ref'
        self.assertEqual((conductrec.CHANGE_DEFAULTS['wanted'],
                          conductrec.CHANGE_DEFAULTS['refs']), ([], {}))

    def test_update_change_keeps_each_other_field_and_story(self):
        conductrec.update_story(FLOW, '1', stage='run', run_session='r1')
        conductrec.update_change(FLOW, '1', wanted=['c1', 'c2'], refs={'c1': 'flow.d1'})
        conductrec.update_change(FLOW, '2', wanted=['c2'])
        out = conductrec.update_change(FLOW, '1', batch=['c1'], phase='stopping', session='r1')
        self.assertEqual(out, {'wanted': ['c1', 'c2'], 'batch': ['c1'], 'phase': 'stopping',
                               'session': 'r1', 'done': [], 'refs': {'c1': 'flow.d1'},
                               'last': None, 'answered': {}})
        rec = conductrec.read(FLOW)
        self.assertEqual(rec['changes']['1'], out)
        self.assertEqual(conductrec.change(rec, '2')['wanted'], ['c2'])
        self.assertEqual(conductrec.story(rec, '1')['run_session'], 'r1')

    def test_a_bad_phase_is_refused_and_a_bad_map_is_replaced(self):
        conductrec.update(FLOW, changes=None)
        for phase in (*conductrec.CHANGE_PHASES, None):
            self.assertEqual(conductrec.update_change(FLOW, '1', phase=phase)['phase'], phase)
        with self.assertRaises(ValueError):
            conductrec.update_change(FLOW, '1', phase='merged')
        self.assertIsNone(conductrec.change(conductrec.read(FLOW), '1')['phase'])

    def test_a_change_is_progress_for_the_restart_budget(self):
        self.assertIn('changes', conductrec.PROGRESS)
        before = conductrec.progress_mark(conductrec.update(FLOW, step='stories'))
        conductrec.update_change(FLOW, '1', wanted=['c1'])
        self.assertNotEqual(conductrec.progress_mark(conductrec.read(FLOW)), before)


class Mirrored(unittest.TestCase):
    def test_the_mirror_lists_the_record(self):
        self.assertIn(conductrec.RECORD, mirror.MIRRORED['flows'][1])
        self.assertFalse(conductrec.LOCK in mirror.MIRRORED['flows'][1])
        self.assertTrue(conductrec.LOCK.endswith('.lock'))  # a lock is never mirrored


if __name__ == '__main__':
    unittest.main()
