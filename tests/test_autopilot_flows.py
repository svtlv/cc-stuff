"""Autopilot 2: flow state (flow.json), worker claims, step states and the shared state root."""
import json
import os
from pathlib import Path, PureWindowsPath
import re
import subprocess
import sys
import threading
import types
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / 'autopilot/skills/autopilot/scripts/autopilot.py'
sys.path.insert(0, str(DRIVER.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_ready  # noqa: E402
from autopilot_driver import changes, common, flows, layout, worktree  # noqa: E402
from autopilot_driver.supervisor.attention import AttentionMixin  # noqa: E402
from test_autopilot import prepare_worktree  # noqa: E402
from test_autopilot_design import COMPLETE  # noqa: E402
from test_autopilot_v2 import Repo  # noqa: E402

GIT_ID = {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t',
          'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@t'}
HOST_VARS = ('CLAUDE_CODE_SESSION_ID', 'CODEX_THREAD_ID', 'ORCA_TERMINAL_HANDLE', 'TMUX_PANE',
             'WEZTERM_PANE', 'KITTY_WINDOW_ID', 'ITERM_SESSION_ID')
DESIGN = 'docs/designs/20261201-digest.md'
# the steps of COMPLETE without dependencies: eight steps that may all start at once
FLAT = re.sub(r'\*\*Depends on:\*\* .*', '**Depends on:** none', COMPLETE)


def git(cwd, *args):
    return subprocess.run(['git', *args], cwd=cwd, check=True, capture_output=True,
                          text=True).stdout.strip()


class FlowRepo(Repo):
    """A committed repository; the driver state lives in a temporary state folder."""

    def setUp(self):
        super().setUp()
        self.state = Path(self.env['AUTOPILOT_STATE_DIR'])
        for var in HOST_VARS:
            self.env.pop(var, None)
        self.env.update(GIT_ID)
        ready = autopilot_ready.environment(os.environ['PATH'])
        self.env.update(ready)
        patcher = unittest.mock.patch.dict(os.environ, {
            'AUTOPILOT_STATE_DIR': str(self.state), **GIT_ID, **ready,
            'AGROUTER_CONFIG_DIR': self.env['AGROUTER_CONFIG_DIR'],
            'AUTOPILOT_CONFIG': self.env['AUTOPILOT_CONFIG']})
        patcher.start()
        self.addCleanup(patcher.stop)
        for var in HOST_VARS:
            os.environ.pop(var, None)  # patch.dict puts them back after the test
        self.write('README.md', 'readme\n')
        autopilot_ready.configs(self.repo)
        git(self.repo, 'add', '.')
        git(self.repo, 'commit', '-qm', 'init')
        self.branch = git(self.repo, 'branch', '--show-current')

    def ap(self, *args, cwd=None, env=None, ok=True):
        """Run the driver; the last JSON line (ok) or (return code, last JSON line)."""
        res = subprocess.run([sys.executable, str(DRIVER), *args], cwd=cwd or self.repo,
                             env=env or self.env, capture_output=True, text=True,
                             encoding='utf-8', timeout=60)
        lines = res.stdout.strip().splitlines()
        out = json.loads(lines[-1]) if lines else None
        if ok:
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
            return out
        return res.returncode, out

    def flow_json(self, flow):
        return json.loads((self.state / 'flows' / flow / 'flow.json').read_text(encoding='utf-8'))

    def edit_flow_json(self, flow, **changes):
        path = self.state / 'flows' / flow / 'flow.json'
        info = json.loads(path.read_text(encoding='utf-8'))
        info.update(changes)
        path.write_text(json.dumps(info), encoding='utf-8')

    def approve(self, flow, rel=DESIGN):
        """Record the epic file as approved (what a yes to the design-review question does)."""
        path = self.repo / rel
        return flows.accept_design(flow, {'path': layout.rel(self.repo, path),
                                          'blob': flows.blob_hash(path.read_bytes())}, 'user')

    def design_flow(self, text=COMPLETE, kind='complex'):
        """A flow with a design attached (what `design start` does in Task 8)."""
        path = self.write(DESIGN, text)
        flow = flows.start_flow(kind, 'build the digest platform', str(self.repo))['flow']
        flows.set_design(flow, path, str(self.repo))
        return flow

    def states(self, flow):
        return {sid: s['state'] for sid, s in self.flow_json(flow)['steps'].items()}

    def set_done(self, flow, *ids):
        """Mark steps done as `design merge` does (the command refuses done)."""
        info = self.flow_json(flow)
        for sid in ids:
            info['steps'][sid]['state'] = 'done'
        self.edit_flow_json(flow, steps=info['steps'])


class FlowFile(FlowRepo):

    def test_flow_start_writes_flow_json_and_prints_the_absolute_state_root(self):
        autopilot_ready.driver_off(self.env['AUTOPILOT_CONFIG'])  # no conductor: the file only
        self.write('wip.txt', 'before the flow\n')
        env = dict(self.env, CLAUDE_CODE_SESSION_ID='orchestrator-chat')
        out = self.ap('flow', 'start', '--kind', 'simple', '--task', ' add   caching ', env=env)
        flow = out['flow']
        self.assertRegex(flow, r'^flow-\d{8}-\d{6}-[0-9a-f]{4}$')
        self.assertEqual((out['kind'], out['stage'], out['base_branch'], out['baseline_files']),
                         ('simple', 'plan', self.branch, 1))
        self.assertEqual(out['state_root'], str(self.state))
        self.assertEqual(out['env'], f'AUTOPILOT_STATE_DIR={self.state}')
        self.assertEqual(Path(out['flow_dir']), self.state / 'flows' / flow)
        info = self.flow_json(flow)
        self.assertEqual(
            {k: info[k] for k in ('flow', 'kind', 'task', 'owner', 'repo', 'base_branch',
                                  'stage', 'design', 'steps', 'workers', 'restarts')},
            {'flow': flow, 'kind': 'simple', 'task': 'add caching', 'owner': 'orchestrator-chat',
             'repo': str(Path(out['repo'])), 'base_branch': self.branch, 'stage': 'plan',
             'design': None, 'steps': {}, 'workers': {}, 'restarts': {}})
        self.assertEqual(list(info['baseline']), ['wip.txt'])
        self.assertIn('tab', info)
        self.assertIn('created_iso', info)
        complex_flow = self.ap('flow', 'start', '--kind', 'complex', '--task', 'x', '--base', 'dev')
        self.assertEqual((complex_flow['stage'], complex_flow['base_branch']), ('design', 'dev'))

    def test_flow_start_refuses_bad_values(self):
        code, _ = self.ap('flow', 'start', '--kind', 'big', '--task', 'x', ok=False)
        self.assertEqual(code, 2)  # argparse: not a choice
        code, out = self.ap('flow', 'start', '--kind', 'simple', '--task', '   ', ok=False)
        self.assertEqual((code, out), (1, {'error': '--task is empty'}))
        outside = Path(self.tmp.name) / 'outside'
        outside.mkdir()
        code, out = self.ap('flow', 'start', '--kind', 'simple', '--task', 'x', cwd=outside,
                            ok=False)
        self.assertEqual((code, out), (1, {'error': 'not inside a git repository'}))
        with self.assertRaises(flows.FlowError):
            flows.start_flow('big', 'x', str(self.repo))
        flow = flows.start_flow('simple', 'x', str(self.repo))['flow']
        with self.assertRaisesRegex(flows.FlowError, 'exists already'):
            flows.start_flow('simple', 'x', str(self.repo), flow=flow)

    def test_unknown_flow(self):
        code, out = self.ap('flow', 'status', '--flow', 'flow-none', ok=False)
        self.assertEqual(code, 1)
        self.assertTrue(out['error'].startswith('unknown flow flow-none: it has no flow.json'))
        code, out = self.ap('flow', 'claim', '--flow', 'flow-none', '--worker', 'w',
                            '--stage', 'plan', ok=False)
        self.assertEqual(code, 1)
        # no folder or lock file for a flow that does not exist
        self.assertFalse((self.state / 'flows' / 'flow-none').exists())
        code, out = self.ap('flow', 'status', '--flow', '../x', ok=False)
        self.assertEqual(code, 1)
        with self.assertRaisesRegex(flows.FlowError, 'bad flow id'):
            flows.claim('../x', 'w', 'plan')

    def test_flow_writes_under_two_threads(self):
        flow = flows.start_flow('complex', 'x', str(self.repo))['flow']
        errors = []

        def worker(prefix):
            try:
                for i in range(15):
                    flows.claim(flow, f'{prefix}-{i}', 'design')
            except Exception as exc:  # pragma: no cover - shown by the assertion
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(p,)) for p in ('a', 'b')]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        info = self.flow_json(flow)
        # every claim was written: no thread lost the change of the other
        self.assertEqual(len(info['workers']), 30)
        # each new claim of the design stage replaced the one before it: 29 restarts
        self.assertEqual(info['restarts'], {'design:-': 29})
        self.assertEqual(sum(w['state'] == 'active' for w in info['workers'].values()), 1)
        self.assertFalse((self.state / 'flows' / flow / 'flow.lock').exists())


class Claims(FlowRepo):

    def test_claims_and_restart_counts_read_back_by_a_new_flow_status(self):
        autopilot_ready.driver_off(self.env['AUTOPILOT_CONFIG'])  # the claims of chat workers
        flow = self.ap('flow', 'start', '--kind', 'simple', '--task', 'x')['flow']
        first = self.ap('flow', 'claim', '--flow', flow, '--worker', 'w1', '--stage', 'plan')
        self.assertEqual((first['worker'], first['stage'], first['step'], first['state'],
                          first['restarts'], first['replaced']),
                         ('w1', 'plan', None, 'active', 0, []))
        again = self.ap('flow', 'claim', '--flow', flow, '--worker', 'w1', '--stage', 'plan')
        self.assertEqual((again['restarts'], again['replaced'], again['claimed']),
                         (0, [], first['claimed']))  # the same worker only renews its claim
        # the worker was lost: a new worker for the same stage is a restart
        second = self.ap('flow', 'claim', '--flow', flow, '--worker', 'w2', '--stage', 'plan')
        self.assertEqual((second['restarts'], second['replaced']), (1, ['w1']))
        third = self.ap('flow', 'claim', '--flow', flow, '--worker', 'w3', '--stage', 'plan')
        self.assertEqual((third['restarts'], third['replaced']), (2, ['w2']))
        self.ap('flow', 'claim', '--flow', flow, '--worker', 'w3', '--stage', 'run')
        released = self.ap('flow', 'release', '--flow', flow, '--worker', 'w3')
        self.assertEqual(released['state'], 'released')
        self.assertEqual(self.ap('flow', 'release', '--flow', flow, '--worker', 'w3')['state'],
                         'released')
        status = self.ap('flow', 'status', '--flow', flow)
        self.assertEqual(status['stage'], 'run')
        self.assertEqual([(c['worker'], c['stage'], c['state'], c['restarts'])
                          for c in status['claims']],
                         [('w1', 'plan', 'lost', 0), ('w2', 'plan', 'lost', 1),
                          ('w3', 'run', 'released', 0)])
        self.assertEqual((status['restarts'], status['active_claims']), ({'plan:-': 2}, []))
        # a released claim is no lost worker: the next claim of that stage is no restart
        fourth = self.ap('flow', 'claim', '--flow', flow, '--worker', 'w4', '--stage', 'run')
        self.assertEqual((fourth['restarts'], fourth['replaced']), (0, []))
        code, out = self.ap('flow', 'release', '--flow', flow, '--worker', 'nobody', ok=False)
        self.assertEqual((code, out['error']), (1, f'worker nobody has no claim in flow {flow}'))
        code, _ = self.ap('flow', 'claim', '--flow', flow, '--worker', 'w', '--stage', 'nap',
                          ok=False)
        self.assertEqual(code, 2)

    def test_step_claims_count_restarts_per_stage_and_step(self):
        flow = self.design_flow()
        one = flows.claim(flow, 'story-1', 'plan', 'Story 1')
        self.assertEqual((one['step'], self.flow_json(flow)['stage']), ('1', 'steps'))
        other = flows.claim(flow, 'story-2', 'plan', '2')  # another step: no restart
        self.assertEqual((other['restarts'], other['replaced']), (0, []))
        again = flows.claim(flow, 'story-1-r1', 'plan', '1')
        self.assertEqual((again['restarts'], again['replaced']), (1, ['story-1']))
        moved = flows.claim(flow, 'story-1-r1', 'run', '1')
        self.assertEqual((moved['restarts'], moved['replaced']), (0, []))
        self.assertEqual(self.flow_json(flow)['restarts'], {'plan:1': 1})
        with self.assertRaisesRegex(flows.FlowError, 'has no step 9; its steps: 1, 2, 3'):
            flows.claim(flow, 'w', 'plan', '9')
        with self.assertRaisesRegex(flows.FlowError, 'bad stage'):
            flows.claim(flow, 'w', 'nap')
        with self.assertRaisesRegex(flows.FlowError, 'worker is empty'):
            flows.claim(flow, ' ', 'plan')
        status = flows.status(flow)
        self.assertEqual(status['active_claims'], ['story-1-r1', 'story-2'])
        self.assertEqual(status['design']['path'], DESIGN)
        self.assertEqual(status['ready'], ['1'])


class StepStates(FlowRepo):

    def test_transitions(self):
        flow = self.design_flow()
        out = flows.set_step(flow, '1', 'planning', session='S1')
        self.assertEqual((out['step'], out['from'], out['state'], out['ready']),
                         ('1', 'queued', 'planning', []))
        out = flows.set_step(flow, 'Story 1', 'running', plan='docs/plans/one.md', session='S2')
        self.assertEqual((out['from'], out['state']), ('planning', 'running'))
        # the same state again only records new fields
        flows.set_step(flow, '1', 'running', pr='https://github.com/o/r/pull/4')
        step = self.flow_json(flow)['steps']['1']
        self.assertEqual((step['plan'], step['session'], step['pr']),
                         ('docs/plans/one.md', 'S2', 'https://github.com/o/r/pull/4'))
        self.assertEqual([(h['from'], h['to']) for h in step['history']],
                         [('queued', 'planning'), ('planning', 'running'),
                          ('running', 'running')])
        with self.assertRaisesRegex(flows.FlowError, 'cannot go from running to queued; from '
                                                     'running it can go to: failed, blocked'):
            flows.set_step(flow, '1', 'queued')
        with self.assertRaisesRegex(flows.FlowError, 'only design merge sets a step done'):
            flows.set_step(flow, '1', 'done')
        with self.assertRaisesRegex(flows.FlowError, 'only design merge sets a step merging'):
            flows.set_step(flow, '1', 'merging')
        with self.assertRaisesRegex(flows.FlowError, 'bad state'):
            flows.set_step(flow, '1', 'paused')
        with self.assertRaisesRegex(flows.FlowError, 'has no step 9'):
            flows.set_step(flow, '9', 'planning')
        flows.set_step(flow, '1', 'failed', reason='tests fail')
        with self.assertRaisesRegex(flows.FlowError, 'from failed it can go to: queued'):
            flows.set_step(flow, '1', 'running')
        self.set_done(flow, '2')
        with self.assertRaisesRegex(flows.FlowError, 'from done it can go to: none'):
            flows.set_step(flow, '2', 'queued')
        simple = flows.start_flow('simple', 'x', str(self.repo))['flow']
        with self.assertRaisesRegex(flows.FlowError, 'has no design steps'):
            flows.set_step(simple, '1', 'planning')

    def test_the_command_refuses_done_and_returns_ready(self):
        flow = self.design_flow()
        before = self.flow_json(flow)
        code, out = self.ap('design', 'step', '1', '--flow', flow, '--state', 'done', ok=False)
        self.assertEqual(code, 1)
        self.assertTrue(out['error'].startswith('only design merge sets a step done'), out)
        self.assertEqual(self.flow_json(flow)['steps'], before['steps'])
        out = self.ap('design', 'step', 'Story 1', '--flow', flow, '--state', 'planning',
                      '--session', 'S1')
        self.assertEqual((out['step'], out['state'], out['ready']), ('1', 'planning', []))
        self.set_done(flow, '1')
        out = self.ap('design', 'step', '2', '--flow', flow, '--state', 'planning')
        self.assertEqual(out['ready'], ['3', '4'])

    def test_planning_waits_for_every_dependency_and_a_free_slot(self):
        flow = self.design_flow()
        with self.assertRaisesRegex(flows.FlowError, r'step 2 waits for step\(s\) 1'):
            flows.set_step(flow, '2', 'planning')
        self.set_done(flow, '1', '2')
        with self.assertRaisesRegex(flows.FlowError, r'step 5 waits for step\(s\) 3, 4'):
            flows.set_step(flow, '5', 'planning')
        flat = self.design_flow(FLAT)
        for sid in ('1', '2', '3'):
            flows.set_step(flat, sid, 'planning')
        with self.assertRaisesRegex(flows.FlowError, r'3 steps are active \(1, 2, 3\): at most 3'):
            flows.set_step(flat, '4', 'planning')
        self.assertEqual(flows.status(flat)['ready'], [])
        flows.set_step(flat, '2', 'failed')
        self.assertEqual(flows.set_step(flat, '4', 'planning')['ready'], [])
        self.assertEqual(flows.set_step(flat, '4', 'queued')['ready'], ['4'])

    def test_a_failed_step_blocks_its_dependents_and_a_retry_frees_them(self):
        flow = self.design_flow()
        self.set_done(flow, '1')
        flows.set_step(flow, '3', 'planning')
        out = flows.set_step(flow, '3', 'failed', reason='tests fail')
        # 5 needs 3; 6a needs 5; 6b needs 6a; 7 needs 3 and 6a
        self.assertEqual((out['blocked'], out['ready']), (['5', '6a', '6b', '7'], ['2', '4']))
        self.assertEqual(self.states(flow), {'1': 'done', '2': 'queued', '3': 'failed',
                                             '4': 'queued', '5': 'blocked', '6a': 'blocked',
                                             '6b': 'blocked', '7': 'blocked'})
        steps = flows.status(flow)['steps']
        self.assertEqual((steps['5']['blocked_by'], steps['3']['reason']), (['3'], 'tests fail'))
        # a second failure blocks the same steps for a second reason
        flows.set_step(flow, '2', 'planning')
        out = flows.set_step(flow, '2', 'failed')
        self.assertEqual(out['blocked'], [])
        self.assertEqual(self.flow_json(flow)['steps']['5']['blocked_by'], ['3', '2'])
        out = flows.set_step(flow, '3', 'queued')
        self.assertEqual((out['unblocked'], out['ready']), ([], ['3', '4']))
        out = flows.set_step(flow, '2', 'queued')
        self.assertEqual((out['from'], out['unblocked'], out['ready']),
                         ('failed', ['5', '6a', '6b', '7'], ['2', '3', '4']))
        self.assertNotIn('blocked_by', self.flow_json(flow)['steps']['5'])

    def test_a_blocked_step_blocks_its_dependents_and_a_step_blocked_by_hand_stays(self):
        flow = self.design_flow()
        self.set_done(flow, '1', '2', '3', '4')
        flows.set_step(flow, '5', 'planning')
        flows.set_step(flow, '5', 'running')
        out = flows.set_step(flow, '5', 'blocked', reason='merge conflict')
        self.assertEqual(out['blocked'], ['6a', '6b', '7'])
        flows.set_step(flow, '7', 'blocked', reason='needs a decision')
        out = flows.set_step(flow, '5', 'queued')
        self.assertEqual(out['unblocked'], ['6a', '6b'])
        self.assertEqual(self.states(flow)['7'], 'blocked')
        self.assertEqual(flows.set_step(flow, '7', 'queued')['from'], 'blocked')
        # a blocked step can also be given up
        flows.set_step(flow, '5', 'blocked')
        self.assertEqual(flows.set_step(flow, '5', 'failed')['from'], 'blocked')

    def test_set_design_refuses_a_design_that_is_not_ready_and_keeps_states(self):
        flow = self.design_flow()
        bad = self.write('docs/designs/bad.md', '# Bad\n')
        with self.assertRaisesRegex(flows.FlowError, 'the design is not ready: '):
            flows.set_design(flow, bad, str(self.repo))
        flows.set_step(flow, '1', 'planning')
        flows.set_design(flow, self.repo / DESIGN, str(self.repo))
        info = self.flow_json(flow)
        self.assertEqual(info['steps']['1']['state'], 'planning')
        self.assertEqual(info['design']['title'], 'Digest platform — design')
        self.assertEqual(info['steps']['7']['depends_on'], ['3', '6a'])


class StateRoot(FlowRepo):
    """Every worktree of a repository and every process of a flow use one state folder."""

    def linked_worktree(self):
        wt = Path(self.tmp.name) / 'wt'
        git(self.repo, 'worktree', 'add', '-q', '-b', 'feature-x', str(wt))
        return wt

    def test_a_relative_state_dir_gives_one_root_in_the_main_folder_and_a_linked_worktree(self):
        wt = self.linked_worktree()
        (self.repo / 'sub').mkdir()
        env = dict(self.env, AUTOPILOT_STATE_DIR='rel-state')
        autopilot_ready.driver_off(self.env['AUTOPILOT_CONFIG'])  # no conductor: the root only
        out = self.ap('flow', 'start', '--kind', 'complex', '--task', 'x', env=env)
        root = (self.repo / 'rel-state').resolve()
        self.assertEqual(Path(out['state_root']).resolve(), root)
        self.assertTrue(Path(out['state_root']).is_absolute())
        self.assertEqual(out['env'], f"AUTOPILOT_STATE_DIR={out['state_root']}")
        for cwd in (wt, self.repo / 'sub'):
            with self.subTest(cwd=cwd.name):
                status = self.ap('flow', 'status', '--flow', out['flow'], cwd=cwd, env=env)
                self.assertEqual(Path(status['state_root']).resolve(), root)
        # the absolute value that flow start prints works from anywhere
        elsewhere = Path(self.tmp.name) / 'elsewhere'
        elsewhere.mkdir()
        status = self.ap('flow', 'status', '--flow', out['flow'], cwd=elsewhere,
                         env=dict(self.env, AUTOPILOT_STATE_DIR=out['state_root']))
        self.assertEqual(status['flow'], out['flow'])

    def test_a_relative_state_dir_is_resolved_once_in_the_process(self):
        wt = self.linked_worktree()
        cwd = os.getcwd()
        self.addCleanup(os.chdir, cwd)
        os.chdir(wt)
        os.environ['AUTOPILOT_STATE_DIR'] = 'rel-state'
        first = common.state_root()
        self.assertEqual(first.resolve(), (self.repo / 'rel-state').resolve())
        # written back as an absolute path: a later chdir (run --new-worktree) and the
        # child processes keep the same folder
        self.assertEqual(os.environ['AUTOPILOT_STATE_DIR'], str(first))
        os.chdir(Path(self.tmp.name))
        self.assertEqual(common.state_root(), first)

    def test_the_fallback_is_the_common_git_folder_in_the_main_folder_and_a_worktree(self):
        wt = self.linked_worktree()
        (self.repo / 'sub').mkdir()
        cwd = os.getcwd()
        self.addCleanup(os.chdir, cwd)
        os.environ.pop('AUTOPILOT_STATE_DIR')
        roots = {}
        with unittest.mock.patch.object(common, 'writable', return_value=False):
            for folder in (self.repo, self.repo / 'sub', wt):
                os.chdir(folder)
                roots[folder.name] = common.state_root()
        expected = (self.repo / '.git' / 'autopilot').resolve()
        self.assertEqual({k: v.resolve() for k, v in roots.items()},
                         dict.fromkeys(('repo', 'sub', 'wt'), expected))
        self.assertEqual(common.git_common_dir(str(wt)), (self.repo / '.git').resolve())
        self.assertIsNone(common.git_common_dir(self.tmp.name))


class FlowSessions(FlowRepo):

    def test_superseded_compares_only_sessions_of_the_same_step(self):
        root = self.state / 'sessions'

        def session(name, flow, step=None):
            (root / name).mkdir(parents=True)
            meta = {'flow': flow, **({'step': step} if step is not None else {})}
            (root / name / 'session.json').write_text(json.dumps(meta), encoding='utf-8')
            return types.SimpleNamespace(meta=meta, sdir=root / name)

        two = session('20261201-100000-plan-aaaa', 'f', '2')
        plain = session('20261201-100001-plan-bbbb', 'f')
        six = session('20261201-100002-run-cccc', 'f', '6A')
        session('20261201-100003-plan-dddd', 'f', '3')
        session('20261201-100004-run-eeee', 'other', '2')
        superseded = AttentionMixin.superseded_in_flow
        self.assertEqual([superseded(s) for s in (two, plain, six)], [False, False, False])
        session('20261201-100005-run-ffff', 'f', 2)  # the run of step 2 carries on
        session('20261201-100006-run-gggg', 'f', '6a')
        self.assertEqual([superseded(s) for s in (two, plain, six)], [True, False, True])
        session('20261201-100007-run-hhhh', 'f')  # a v1 resume of the session without a step
        self.assertTrue(superseded(plain))
        self.assertFalse(superseded(types.SimpleNamespace(meta={}, sdir=two.sdir)))

    def test_a_flow_session_takes_the_owner_and_tab_from_flow_json(self):
        flow = self.design_flow()
        tab = {'kind': 'tmux', 'handle': '%7', 'bin': '/usr/bin/tmux', 'socket': None}
        self.edit_flow_json(flow, owner='orchestrator-chat', tab=tab)
        meta, runner = self.start_plan(args=('--flow', flow, '--step', '3'),
                                       env_extra={'CLAUDE_CODE_SESSION_ID': 'worker-chat'})
        self.assertEqual((meta['owner'], meta['tab'], meta['flow']),
                         ('orchestrator-chat', tab, flow))
        self.assertEqual((meta['step'], meta['design']), ('3', DESIGN))
        # the description comes from the design step, then the context block
        prompt = runner[runner.index('--plan') + 1]
        self.assertTrue(prompt.startswith(
            f'Step 3 — User service, one story of the epic {DESIGN}: read its section '
            '"### Step 3"'), prompt)
        self.assertIn(' Done when: one login gives one user. Autopilot context: ', prompt)
        self.assertNotIn('\n', prompt)
        self.assertEqual(meta['target'], prompt.split(' Autopilot context: ')[0])
        # a flow without flow.json (v1) keeps the chat that starts the session
        meta, _ = self.start_plan(args=('--desc', 'add caching', '--flow', 'flow-v1'),
                                  env_extra={'CLAUDE_CODE_SESSION_ID': 'worker-chat'})
        self.assertEqual((meta['owner'], meta['tab'], meta.get('step')),
                         ('worker-chat', None, None))

    def test_a_flow_owner_that_is_unknown_keeps_the_chat_of_the_session(self):
        flow = self.design_flow()
        self.edit_flow_json(flow, owner=None, tab=None)
        meta, runner = self.start_plan(args=('--desc', 'my own words', '--flow', flow,
                                             '--step', '2'),
                                       env_extra={'CLAUDE_CODE_SESSION_ID': 'worker-chat'})
        self.assertEqual((meta['owner'], meta['step'], meta['target']),
                         ('worker-chat', '2', 'my own words'))
        self.assertTrue(runner[runner.index('--plan') + 1].startswith('my own words Autopilot'))

    def test_plan_step_gives_the_runner_the_changes_that_the_story_applied(self):
        flow = self.design_flow()
        before = (self.repo / DESIGN).read_bytes()
        old, runner = self.start_plan(args=('--flow', flow, '--step', '3'))
        brief, context = runner[runner.index('--plan') + 1].split(' Autopilot context: ')
        for n, (sid, text) in enumerate((('3', 'Add a zebra\ncolumn'), ('2', 'not for this one'),
                                         ('3', 'Sort the list')), 1):
            changes._append(flow, f'c{n}', sid, 'story', 'applied', text=text)
        meta, runner = self.start_plan(args=('--flow', flow, '--step', 'Story 3'))
        block = 'Changes asked by the user: (c1) Add a zebra column (c3) Sort the list'
        self.assertEqual(runner[runner.index('--plan') + 1],
                         f'{brief} {block} Autopilot context: {context}')
        # an output shows the target, and the launcher and the watchdog compare it
        self.assertEqual((meta['target'], old['target']), (brief, brief))
        _, runner = self.start_plan('--no-context', args=('--flow', flow, '--step', '3'))
        self.assertEqual(runner[runner.index('--plan') + 1], f'{brief} {block}')
        _, runner = self.start_plan(args=('--desc', 'my own words', '--flow', flow,
                                          '--step', '3'))
        self.assertEqual(runner[runner.index('--plan') + 1],
                         f'my own words {block} Autopilot context: {context}')
        self.assertEqual((self.repo / DESIGN).read_bytes(), before)

    def test_plan_step_needs_a_flow_with_a_design(self):
        code, out = self.ap('plan', '--step', '3', ok=False)
        self.assertEqual((code, out['error']),
                         (1, '--step needs --flow: the step belongs to the design of a flow'))
        code, out = self.ap('plan', ok=False)
        self.assertEqual((code, out['error']),
                         (1, 'plan needs --desc, or --flow and --step for a story of a design'))
        simple = flows.start_flow('simple', 'x', str(self.repo))['flow']
        code, out = self.ap('plan', '--flow', simple, '--step', '3', ok=False)
        self.assertEqual((code, out['error']),
                         (1, f'flow {simple} has no design: run design start first'))
        flow = self.design_flow()
        code, out = self.ap('plan', '--flow', flow, '--step', '9', ok=False)
        self.assertEqual((code, out['error']), (1, f'the design {DESIGN} has no step 9'))
        (self.repo / DESIGN).unlink()
        code, out = self.ap('plan', '--flow', flow, '--step', '3', ok=False)
        self.assertEqual((code, out['error']), (1, f'the design file is gone: {DESIGN}'))
        self.assertFalse((self.state / 'sessions').exists())


class FlowBaseline(FlowRepo):

    def test_the_baseline_of_flow_start_moves_the_same_files_as_v1(self):
        self.write('wip.txt', 'before the flow\n')
        autopilot_ready.driver_off(self.env['AUTOPILOT_CONFIG'])  # no conductor: the file only
        flow = self.ap('flow', 'start', '--kind', 'simple', '--task', 'add caching')['flow']
        baseline = self.flow_json(flow)['baseline']
        self.assertEqual(list(baseline), ['wip.txt'])
        # flow.json wins over the sessions of the flow
        sdir = self.state / 'sessions' / '20261201-100000-plan-aaaa'
        sdir.mkdir(parents=True)
        (sdir / 'session.json').write_text(json.dumps({'flow': flow, 'baseline': {'x': 'h'}}))
        self.assertEqual(worktree.flow_baseline(flow), baseline)
        # changes made during the flow
        plan = self.write('docs/plans/20261201-add-cache.md', '### Task 1: a\n- [ ] a\n')
        self.write('src/new.py', 'print(1)\n')
        self.write('README.md', 'changed in the flow\n')
        out = self.ap('place', '--plan', str(plan), '--flow', flow)
        self.assertEqual(out['options'][0]['moves'],
                         ['README.md', 'docs/plans/20261201-add-cache.md', 'src/new.py'])
        wt = prepare_worktree(str(self.repo), plan, [], baseline=worktree.flow_baseline(flow))
        self.assertEqual(wt['moved'], ['README.md', 'docs/plans/20261201-add-cache.md',
                                       'src/new.py'])
        self.assertEqual(wt['kept_here'], [])
        self.assertFalse((Path(wt['path']) / 'wip.txt').exists())
        # the file that was dirty before the flow stays here, untouched
        self.assertEqual((self.repo / 'wip.txt').read_text(), 'before the flow\n')
        self.assertEqual(worktree.porcelain_paths(self.repo), ['wip.txt'])

    def test_a_flow_without_flow_json_reads_the_baseline_from_its_first_session(self):
        sdir = self.state / 'sessions' / '20261201-100000-plan-aaaa'
        sdir.mkdir(parents=True)
        (sdir / 'session.json').write_text(json.dumps({'flow': 'flow-v1', 'baseline': {'a': 'h'}}))
        self.assertEqual(worktree.flow_baseline('flow-v1'), {'a': 'h'})
        self.assertIsNone(worktree.flow_baseline('flow-none'))
        self.assertIsNone(worktree.flow_baseline('../bad id'))


class WorktreePath(unittest.TestCase):
    """Git lists a worktree as C:/x on Windows: the driver keeps one form of it."""

    def test_a_forward_slash_path_gets_the_form_of_windows(self):
        with unittest.mock.patch.object(worktree, 'Path', PureWindowsPath):
            self.assertEqual(worktree.os_path('C:/Users/me/ws/repo/Add-the-cache'),
                             'C:\\Users\\me\\ws\\repo\\Add-the-cache')

    def test_a_path_of_this_system_stays(self):
        here = str(Path(__file__).resolve().parent)
        self.assertEqual(worktree.os_path(here), here)


if __name__ == '__main__':
    unittest.main()
