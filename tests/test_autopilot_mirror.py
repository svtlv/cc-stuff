"""The state mirror in the Git folder: what it copies, how a lost state folder comes back and
how the test fence keeps it away from every other repository.

Each test makes its own temporary repository and state folder and sets the fence to the folder
that holds them. It deletes only those.
"""
import json
import os
from pathlib import Path
import shutil
import sys
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

from test_autopilot_flows import DRIVER, FlowRepo  # noqa: E402
sys.path.insert(0, str(DRIVER.parent))
from autopilot_driver import common, flows, journal, mirror, worktree  # noqa: E402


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

    def files(self, folder):
        return sorted(p.relative_to(folder).as_posix() for p in folder.rglob('*') if p.is_file())

    def texts(self, folder):
        return [d.get('text') for d in common.read_jsonl(folder / 'decisions.jsonl')]


class WhatIsMirrored(MirrorRepo):
    def test_the_records_of_a_flow_and_a_session_are_copied_without_locks_and_leases(self):
        flow = self.new_flow()  # one autopilot.py process writes the mirror
        mflow = self.mirror / 'flows' / flow
        self.assertEqual(json.loads((mflow / 'flow.json').read_text(encoding='utf-8')),
                         self.flow_json(flow))
        folder = self.state / 'flows' / flow
        for rel in ('questions/q1.json', 'backlog.json', 'seen.json', 'ops/toy.json',
                    'backlog/20260101-item.md'):
            common.write_json(folder / rel, {'n': 1})
        common.atomic_write(folder / 'accepted-design.md', b'# design\r\n')
        common.write_json(folder / 'watcher.json', {'pid': 1})
        common.write_json(folder / 'leases' / 'w.json', {'pid': 1})
        common.write_json(folder / 'ops' / 'toy.lock', {'pid': 1})
        common.log_decision(folder, kind='note', by='autopilot', text='one')
        sdir = self.new_session(flow)
        common.write_json(sdir / 'inbox' / '1.json', {'send': 'y'})
        self.assertEqual(self.files(mflow), [
            'accepted-design.md', 'backlog.json', 'backlog/20260101-item.md', 'decisions.jsonl',
            'flow.json', 'ops/toy.json', 'questions/q1.json', 'seen.json'])
        self.assertEqual((mflow / 'accepted-design.md').read_bytes(), b'# design\r\n')
        msession = self.mirror / 'sessions' / sdir.name
        # the files written before session.json come with it
        self.assertEqual(self.files(msession), ['decisions.jsonl', 'session.json', 'state.json'])
        self.assertEqual(self.texts(msession), ['before session.json'])

    def test_a_new_short_log_never_replaces_the_long_mirror_log(self):
        flow = self.new_flow()
        folder = self.state / 'flows' / flow
        for text in ('one', 'two'):
            common.log_decision(folder, kind='note', by='autopilot', text=text)
        (folder / 'decisions.jsonl').unlink()
        common.log_decision(folder, kind='note', by='autopilot', text='three')
        self.assertEqual(self.texts(self.mirror / 'flows' / flow), ['one', 'two', 'three'])

    def test_a_session_folder_that_the_driver_removes_leaves_the_mirror(self):
        sdir = self.new_session(self.new_flow())
        self.assertTrue((self.mirror / 'sessions' / sdir.name).is_dir())
        common.on_removed(sdir)
        shutil.rmtree(sdir)
        self.assertFalse((self.mirror / 'sessions' / sdir.name).exists())
        with self.assertRaises(SystemExit), unittest.mock.patch.object(common, 'emit'):
            common.session_dir(sdir.name)

    def test_a_mirror_error_never_fails_the_state_write(self):
        flow = self.new_flow()
        shutil.rmtree(self.mirror)
        self.mirror.write_text('a file where the mirror folder must be', encoding='utf-8')
        common.log_decision(self.state / 'flows' / flow, kind='note', by='autopilot', text='on')
        with flows.edit_flow(flow) as info:
            info['task'] = 'changed'
        self.assertEqual(self.flow_json(flow)['task'], 'changed')
        self.assertIn('on', self.texts(self.state / 'flows' / flow))

    def test_the_fence_blocks_a_git_folder_outside_it(self):
        elsewhere = self.fence / 'elsewhere'
        elsewhere.mkdir()
        self.env['AUTOPILOT_MIRROR_FENCE'] = str(elsewhere)
        flow = self.new_flow()
        self.assertFalse(self.mirror.exists())
        with unittest.mock.patch.dict(os.environ, {'AUTOPILOT_MIRROR_FENCE': str(elsewhere)}):
            common.log_decision(self.state / 'flows' / flow, kind='note', by='autopilot',
                                text='x')
        self.assertFalse(self.mirror.exists())

    def test_a_fenced_mirror_restores_nothing(self):
        flow = self.new_flow()
        self.lose_state()
        self.env['AUTOPILOT_MIRROR_FENCE'] = str(self.fence / 'elsewhere')
        code, out = self.ap('flow', 'status', '--flow', flow, ok=False)
        self.assertNotEqual(code, 0)
        self.assertIn('unknown flow', out['error'])
        self.assertFalse((self.state / 'flows' / flow / 'flow.json').exists())


class TheFence(unittest.TestCase):
    def test_every_autopilot_test_module_imports_it(self):
        for path in sorted(Path(__file__).resolve().parent.glob('test_autopilot*.py')):
            with self.subTest(module=path.name):
                self.assertIn('\nimport autopilot_fence', path.read_text(encoding='utf-8'))


class Restore(MirrorRepo):
    def lost_flow(self):
        flow = self.new_flow()
        self.ap('log', '--flow', flow, '--kind', 'note', '--text', 'one', '--by', 'agent')
        sdir = self.new_session(flow)
        before = self.flow_json(flow)
        self.lose_state()
        return flow, sdir, before

    def recoveries(self, flow):
        return [d for d in common.read_jsonl(self.state / 'flows' / flow / 'decisions.jsonl')
                if d.get('kind') == 'recovery']

    def test_flow_status_restores_the_flow_and_its_sessions(self):
        flow, sdir, before = self.lost_flow()
        out = self.ap('flow', 'status', '--flow', flow)
        self.assertEqual(out['task'], 'build it')
        self.assertEqual([s['session'] for s in out['sessions']], [sdir.name])
        self.assertEqual(self.flow_json(flow), before)
        self.assertEqual(self.texts(self.state / 'flows' / flow)[0], 'one')
        self.assertEqual(self.texts(sdir), ['before session.json'])
        self.ap('flow', 'status', '--flow', flow)
        self.assertEqual(len(self.recoveries(flow)), 1)

    def test_flow_next_posts_one_update_line_once(self):
        flow, _, _ = self.lost_flow()
        args = ('flow', 'next', '--flow', flow, '--timeout', '0', '--json')
        updates = self.ap(*args)['updates']
        self.assertEqual(len([u for u in updates if 'state mirror' in u]), 1, updates)
        self.assertEqual([u for u in self.ap(*args)['updates'] if 'state mirror' in u], [])

    def test_a_worker_command_on_a_session_restores_the_whole_flow(self):
        flow, sdir, _ = self.lost_flow()
        self.ap('log', sdir.name, '--kind', 'note', '--text', 'after', '--by', 'agent')
        self.assertEqual(self.texts(sdir), ['before session.json', 'after'])
        self.assertTrue((self.state / 'flows' / flow / 'flow.json').is_file())
        self.assertEqual(len(self.recoveries(flow)), 1)

    def test_a_worker_claim_restores_the_flow(self):
        flow, _, _ = self.lost_flow()
        self.ap('flow', 'claim', '--flow', flow, '--worker', 'w1', '--stage', 'plan')
        self.assertIn('w1', self.flow_json(flow)['workers'])

    def test_a_flow_json_that_is_lost_alone_comes_back_for_a_change_and_the_baseline(self):
        self.write('mine.txt', 'dirty before the flow')
        flow = flows.start_flow('complex', 'build', str(self.repo))['flow']
        with flows.edit_flow(flow) as info:
            info['steps'] = {'1': {'state': 'queued', 'title': 'one', 'depends_on': []}}
        path = self.state / 'flows' / flow / 'flow.json'
        path.unlink()
        self.assertEqual(flows.set_step(flow, '1', 'planning')['state'], 'planning')
        path.unlink()
        self.assertIn('mine.txt', worktree.flow_baseline(flow))
        self.assertEqual(self.flow_json(flow)['steps']['1']['state'], 'planning')

    def test_a_restore_keeps_the_files_that_are_there_and_the_longer_log(self):
        flow = self.new_flow()
        folder = self.state / 'flows' / flow
        common.write_json(folder / 'backlog.json', {'n': 'mirror'})
        for text in ('one', 'two'):
            common.log_decision(folder, kind='note', by='autopilot', text=text)
        (folder / 'flow.json').unlink()
        (folder / 'backlog.json').write_text('{"n": "newer"}', encoding='utf-8')
        (folder / 'decisions.jsonl').write_text('', encoding='utf-8')
        self.assertIsNotNone(flows.load_flow(flow))
        self.assertEqual(common.read_json(folder / 'backlog.json'), {'n': 'newer'})
        self.assertEqual(self.texts(folder)[:2], ['one', 'two'])

    def test_a_finished_journal_does_not_come_back(self):
        flow = self.new_flow()
        folder = journal.ops_dir(flow=flow)
        with journal.op_lock(folder, 'toy'):
            done = journal.begin(folder, 'toy', steps=('a',))
            done.step('a', lambda: 1)
            self.assertTrue((self.mirror / 'flows' / flow / 'ops' / 'toy.json').is_file())
            done.finish()
        with journal.op_lock(folder, 'open'):
            journal.begin(folder, 'open', steps=('a',))
        self.lose_state()
        self.ap('flow', 'status', '--flow', flow)
        self.assertEqual(sorted(p.name for p in folder.glob('*.json')), ['open.json'])


if __name__ == '__main__':
    unittest.main()
