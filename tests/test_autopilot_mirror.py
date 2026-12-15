"""The state mirror in the Git folder: what it copies, how a lost state folder comes back and
how the test fence keeps it away from every other repository.

Each test makes its own temporary repository and state folder and sets the fence to the folder
that holds them. It deletes only those.
"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)
import autopilot_ready  # noqa: E402

import test_autopilot  # noqa: E402  (the fake runner; a name import would run its tests)
from test_autopilot_flows import DRIVER, FlowRepo, git  # noqa: E402
from test_autopilot_steps import EPIC, PLAN, EpicRepo  # noqa: E402
sys.path.insert(0, str(DRIVER.parent))
from autopilot_driver import (  # noqa: E402
    common, flows, mirror, rebuild, supervisor, watch, worktree)


def rename_folder(folder, target):
    """os.rename of a folder that a running driver reads: Windows refuses it while the driver has
    a file in it open, so try again for a short time."""
    end = time.monotonic() + 5
    while True:
        try:
            return os.rename(folder, target)
        except PermissionError:
            if os.name != 'nt' or time.monotonic() > end:
                raise
            time.sleep(0.01)


class MirrorRepo(FlowRepo):
    """FlowRepo with the mirror on: the fence is the temporary folder of the test, and the
    in-process calls work from the temporary repository."""

    def setUp(self):
        super().setUp()
        self.fence = Path(self.tmp.name).resolve()
        self.env['AUTOPILOT_MIRROR_FENCE'] = str(self.fence)
        patcher = unittest.mock.patch.dict(os.environ,
                                           {'AUTOPILOT_MIRROR_FENCE': str(self.fence)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.repo)
        self.mirror = self.repo.resolve() / '.git' / mirror.MIRROR_DIR
        # no conductor: the tests read the mirror only (a repository file `on` wins over it)
        autopilot_ready.driver_off(self.env['AUTOPILOT_CONFIG'])

    def lose_state(self):
        self.assertIn(self.fence, self.state.resolve().parents)  # the test's own folder
        shutil.rmtree(self.state)

    def new_flow(self):
        return self.ap('flow', 'start', '--kind', 'simple', '--task', 'build it')['flow']

    def new_session(self, flow, sid='20260101-000000-run-abcd'):
        sdir = self.state / 'sessions' / sid
        common.write_json(sdir / 'state.json', {'status': 'done', 'seq': 0, 'events': []})
        common.log_decision(sdir, kind='note', by='autopilot', text='before session.json')
        common.write_json(sdir / 'session.json', {'kind': 'run', 'flow': flow,
                                                  'repo': str(self.repo)})
        return sdir


class Restore(MirrorRepo):
    def recoveries(self, flow):
        return [d for d in common.read_jsonl(self.state / 'flows' / flow / 'decisions.jsonl')
                if d.get('kind') == 'recovery']

    def test_a_folder_that_goes_before_the_lock_file_is_made_comes_back(self):
        path = self.fence / 'lock' / 'questions.lock'

        def lose():  # file_lock reads its token after it made the folder
            path.parent.rmdir()
            return 'token'
        with unittest.mock.patch.object(common, 'own_token', lose), common.file_lock(path, wait=0):
            self.assertTrue(path.is_file())
        with unittest.mock.patch.object(common, 'make_dirs'), \
                self.assertRaises(FileNotFoundError):  # it cannot come back
            with common.file_lock(self.fence / 'gone' / 'x.lock', wait=0):
                pass

    def test_a_watch_lease_that_is_gone_is_written_again(self):
        path = self.fence / 'lease' / 'watcher.json'
        me = {'pid': os.getpid()}
        self.assertFalse(watch.superseded(path, me, path.with_suffix('.lock')))
        self.assertEqual(common.read_json(path), me)
        for other in (1, None):  # a newer watch, running or ended
            common.write_json(path, {'pid': other})
            self.assertTrue(watch.superseded(path, me, path.with_suffix('.lock')))


class LossCheck(MirrorRepo):
    """The loss check on a supervisor with no live runner: it runs on every system."""

    def supervisor(self, repo=None, flow=True):
        self.flow = self.new_flow() if flow else None
        sdir = self.new_session(self.flow)
        if repo:
            common.write_json(sdir / 'session.json', {'kind': 'run', 'flow': self.flow,
                                                      'repo': str(repo)})
        sup = supervisor.Supervisor(sdir)
        self.addCleanup(lambda: sup.log.close())
        self.addCleanup(sup.remove_runner_folder)
        sup.state['status'] = 'running'
        sup.event('started', attempt=1)
        sup.start_watch()
        return sup

    def lose_records(self, sup, mirror_too=False):
        flow_json = self.state / 'flows' / self.flow / 'flow.json'
        for path in (sup.sdir / 'session.json', flow_json):
            self.assertIn(self.fence, path.resolve().parents)  # the test's own folder
            path.unlink()
        if mirror_too:
            self.assertIn(self.fence, self.mirror.parents)
            shutil.rmtree(self.mirror)

    def recoveries(self, folder):
        return [d['text'] for d in common.read_jsonl(folder / 'decisions.jsonl')
                if d.get('kind') == 'recovery']

    def test_a_state_folder_that_cannot_be_written_stops_the_runner(self):
        sup = self.supervisor()
        self.lose_records(sup)
        with unittest.mock.patch.object(common, 'make_dirs',
                                        side_effect=PermissionError('read-only')), \
                unittest.mock.patch.object(sup, 'kill_child') as kill, \
                unittest.mock.patch.object(sys, 'stderr'):
            self.assertTrue(sup.check_loss(force=True))
        kill.assert_called_once_with()
        self.assertEqual(sup.state['status'], 'failed')
        self.assertIn('cannot be written', sup.state['last_error'])
        with unittest.mock.patch.object(sup, 'save') as save:
            sup.linger()
        save.assert_not_called()


@unittest.skipIf(os.name == 'nt', 'Windows refuses to delete a folder that a live run holds')
class LiveLoss(unittest.TestCase):
    """A real supervisor and a fake runner that waits for the test, then the folders go."""

    drive = test_autopilot.AutopilotDriver.drive

    def setUp(self):
        test_autopilot.AutopilotDriver.setUp(self)
        self.fence = Path(self.tmp.name).resolve()
        self.state = self.fence / 'state'
        self.mirror = self.repo.resolve() / '.git' / mirror.MIRROR_DIR
        self.gate = self.fence / 'gate'
        self.env.update(AUTOPILOT_MIRROR_FENCE=str(self.fence), FAKE_MODE='gated',
                        FAKE_GATE=str(self.gate), AUTOPILOT_PROGRESS_S='0.3',
                        GIT_AUTHOR_NAME='t', GIT_AUTHOR_EMAIL='t@example.com',
                        GIT_COMMITTER_NAME='t', GIT_COMMITTER_EMAIL='t@example.com')
        self.addCleanup(self.gate.touch)  # no fake runner stays behind a failed test
        # the test runs the session of the flow itself: no conductor
        autopilot_ready.driver_off(self.env['AUTOPILOT_CONFIG'])
        (self.repo / 'p.md').write_text('# Plan\n### Task 1: one\n- [ ] a\n', encoding='utf-8')
        for args in (['add', '-A'], ['commit', '-qm', 'init']):
            subprocess.run(['git', *args], cwd=self.repo, env=self.env, check=True)

    def wait_for(self, what, check):
        end = time.time() + 40
        while time.time() < end:
            if check():
                return
            time.sleep(0.1)
        self.fail(f'timed out: {what}')

    def run_state(self, sid):
        return common.read_json(self.state / 'sessions' / sid / 'state.json', {}) or {}

    def kinds(self, sid):
        return [e['kind'] for e in self.run_state(sid).get('events', [])]

    def start(self, *args):
        flow = self.drive('flow', 'start', '--kind', 'simple', '--task', 'build it')['flow']
        sid = self.drive('run', '--plan', 'p.md', '--flow', flow, *args)['session']
        self.wait_for('the first step', lambda: 'section' in self.kinds(sid))
        # a box that is ticked before the first look at the plan is not a task of this run
        self.wait_for('the first look at the plan', lambda: self.run_state(sid).get('tasks'))
        return flow, sid

    def delete(self, folder):
        """Move the folder away in one step, then delete it: the supervisor writes meanwhile."""
        self.assertIn(self.fence, folder.resolve().parents)  # the test's own folder
        trash = self.fence / f'trash-{folder.name}'
        rename_folder(folder, trash)
        shutil.rmtree(trash)

    def finish(self, sid):
        self.gate.touch()
        self.wait_for('the end', lambda: self.run_state(sid).get('status') in
                      ('done', 'failed', 'stopped'))
        return self.run_state(sid)

    def check_survived(self, flow, sid, source):
        sdir = self.state / 'sessions' / sid
        self.wait_for('the report', lambda: 'state-restored' in self.kinds(sid))
        state = self.finish(sid)
        self.assertEqual((state['status'], state['attempt']), ('done', 1))
        self.assertEqual(state['restarts'], [])
        self.assertEqual(list(state['task_log']), ['Task 1: one'])
        self.assertTrue(state['task_log']['Task 1: one'].get('commit'))
        [report] = [e for e in state['events'] if e['kind'] == 'state-restored']
        self.assertEqual(report['source'], source)
        self.assertEqual(common.read_json(sdir / 'session.json')['flow'], flow)
        self.assertIn('after the gate', (sdir / 'output.log').read_text(encoding='utf-8'))

    def test_a_deleted_state_root_comes_back_and_the_run_ends_done(self):
        flow, sid = self.start()
        self.delete(self.state)
        self.check_survived(flow, sid, 'mirror')
        self.assertTrue((self.state / 'flows' / flow / 'flow.json').is_file())

    def test_with_the_mirror_lost_too_the_supervisor_reports_and_goes_on(self):
        flow, sid = self.start()
        self.delete(self.mirror)
        self.delete(self.state)
        self.check_survived(flow, sid, 'memory')

    def test_a_removed_worktree_is_reported_and_not_restarted(self):
        tree = self.fence / 'run-tree'
        subprocess.run(['git', 'worktree', 'add', '-q', '-b', 'run', str(tree)], cwd=self.repo,
                       env=self.env, check=True)
        autopilot_ready.configs(tree)  # Git ignores them, as in the main checkout
        self.repo, main = tree, self.repo
        _, sid = self.start()
        self.repo = main
        self.delete(tree)
        self.wait_for('the end', lambda: self.run_state(sid).get('status') == 'failed')
        state = self.run_state(sid)
        self.assertIn('is gone', state['last_error'])
        self.assertEqual((state['attempt'], state['restarts']), (1, []))
        self.assertFalse(tree.exists())
        self.wait_for('the runner to stop', lambda: not common.pid_alive(state['child_pid']))


class Rebuild(EpicRepo):
    """flow rebuild with the state folder and the mirror lost: the mirror is off in this class,
    so the branches are all that is left."""

    TICKED = PLAN.replace('- [ ] add the table', '- [x] add the table')

    def lose_state(self):
        self.assertIn(Path(self.tmp.name).resolve(), self.state.resolve().parents)
        shutil.rmtree(self.state)

    def rebuild(self, flow, **kwargs):
        return rebuild.rebuild_flow(flow, cwd=str(self.repo), **kwargs)

    def recoveries(self, flow):
        path = self.state / 'flows' / flow / 'decisions.jsonl'
        return [d for d in common.read_jsonl(path) if d.get('rebuilt')]

    def test_the_epic_and_the_base_must_be_clear(self):
        flow, _ = self.start()
        self.lose_state()
        git(self.repo, 'config', '--unset', worktree.owner_key(EPIC))
        with self.assertRaisesRegex(flows.FlowError, '--epic'):
            self.rebuild(flow)
        with self.assertRaisesRegex(flows.FlowError, '--base'):
            self.rebuild(flow, epic=EPIC, base=EPIC)
        git(self.repo, 'checkout', '-q', '--detach')
        with self.assertRaisesRegex(flows.FlowError, '--base'):
            self.rebuild(flow, epic=EPIC)
        self.assertIsNone(worktree.branch_owner(self.repo, EPIC))
        out = self.ap('flow', 'rebuild', '--flow', flow, '--epic', EPIC, '--base', self.branch)
        self.assertEqual((out['source'], out['base']), ('branches', self.branch))
        self.assertEqual(worktree.branch_owner(self.repo, EPIC), flow)


if __name__ == '__main__':
    unittest.main()
