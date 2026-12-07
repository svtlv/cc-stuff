"""Autopilot 2: backlog items, the flow record, the lock file and the publish commit."""
import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / 'autopilot/skills/autopilot/scripts/autopilot.py'
sys.path.insert(0, str(DRIVER.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from autopilot_driver import backlog, common, flows, runcmd, sessions  # noqa: E402
import test_autopilot as v1  # noqa: E402  (not `import Publish`: its tests would run twice)

git = v1.git

IDENTITY = {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t', 'GIT_COMMITTER_NAME': 't',
            'GIT_COMMITTER_EMAIL': 't@t'}
TODAY, DAY = time.strftime('%Y-%m-%d'), time.strftime('%Y%m%d')


def write(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')
    return path


def backlog_state(env, flow):
    """The item states of the flow record."""
    path = Path(env['AUTOPILOT_STATE_DIR']) / 'flows' / flow / 'backlog.json'
    return [e['state'] for e in json.loads(path.read_text(encoding='utf-8'))['items'].values()]


class FileLock(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.lock = Path(self.tmp.name) / 'flow' / 'x.lock'

    def old_lock(self, pid, age=3600, **extra):
        write(self.lock, json.dumps({'pid': pid, 'started': time.time() - age, **extra}))
        return self.lock.read_text(encoding='utf-8')

    def test_two_threads_never_hold_the_lock_together(self):
        counter = Path(self.tmp.name) / 'counter.json'
        common.write_json(counter, {'n': 0, 'inside': 0, 'most': 0})

        def work():
            for _ in range(15):
                with common.file_lock(self.lock, wait=30):
                    data = common.read_json(counter)
                    data['inside'] += 1
                    data['most'] = max(data['most'], data['inside'])
                    common.write_json(counter, data)
                    time.sleep(0.002)
                    data = common.read_json(counter)
                    data.update(n=data['n'] + 1, inside=data['inside'] - 1)
                    common.write_json(counter, data)

        threads = [threading.Thread(target=work) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(common.read_json(counter), {'n': 30, 'inside': 0, 'most': 1})
        self.assertFalse(self.lock.exists())

    def test_the_lock_file_names_the_owner_and_goes_away_after_an_error(self):
        with self.assertRaises(ValueError):
            with common.file_lock(self.lock):
                owner = json.loads(self.lock.read_text(encoding='utf-8'))
                self.assertEqual(owner['pid'], os.getpid())
                self.assertLessEqual(abs(owner['started'] - time.time()), 5)
                raise ValueError('boom')
        self.assertFalse(self.lock.exists())

    def test_a_stale_lock_of_a_live_owner_is_never_taken_over(self):
        seen = self.old_lock(os.getpid())
        started = time.monotonic()
        with self.assertRaises(common.LockTimeout) as caught:
            with common.file_lock(self.lock, wait=0.3, stale=0.1):
                self.fail('took the lock of a live owner')
        self.assertGreaterEqual(time.monotonic() - started, 0.3)
        self.assertIn(f'pid {os.getpid()}', str(caught.exception))
        self.assertEqual(self.lock.read_text(encoding='utf-8'), seen)

    def test_a_stale_lock_of_an_exited_owner_is_taken_over(self):
        proc = subprocess.Popen([sys.executable, '-c', 'pass'])
        proc.wait()
        self.old_lock(proc.pid)
        with common.file_lock(self.lock, wait=5, stale=1):
            self.assertEqual(json.loads(self.lock.read_text(encoding='utf-8'))['pid'], os.getpid())
        self.assertFalse(self.lock.exists())
        self.assertFalse(self.lock.with_name('x.lock.takeover').exists())

    def test_a_young_lock_of_an_exited_owner_is_kept_until_the_stale_time(self):
        proc = subprocess.Popen([sys.executable, '-c', 'pass'])
        proc.wait()
        self.old_lock(proc.pid, age=0)
        with self.assertRaises(common.LockTimeout):
            with common.file_lock(self.lock, wait=0.2, stale=60):
                pass
        with common.file_lock(self.lock, wait=5, stale=0.05):
            pass

    def test_an_empty_lock_file_counts_from_its_change_time(self):
        write(self.lock, '')  # an owner that died before it wrote its pid
        with self.assertRaises(common.LockTimeout):
            with common.file_lock(self.lock, wait=0.2, stale=60):
                pass
        old = time.time() - 3600
        os.utime(self.lock, (old, old))
        with common.file_lock(self.lock, wait=5, stale=60):
            pass


class BacklogRepo(unittest.TestCase):
    """A git repository with one commit and a driver environment without global configs."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.repo = self.base / 'repo'
        self.repo.mkdir()
        git(self.repo, 'init', '-q', '-b', 'master')
        write(self.repo / 'README.md', 'x\n')
        git(self.repo, 'add', '.')
        git(self.repo, 'commit', '-qm', 'init')
        self.state = self.base / 'state'
        self.env = dict(os.environ, **IDENTITY, AUTOPILOT_STATE_DIR=str(self.state),
                        AUTOPILOT_CONFIG=str(self.base / 'none'),
                        RALPHEX_CONFIG_DIR=str(self.base / 'none'), PYTHONUTF8='1')
        self.evidence = write(self.base / 'evidence.md', 'The cache is never cleared.\n\n'
                              'Seen in review.\n')

    def drive(self, *args, cwd=None, code=0):
        res = subprocess.run([sys.executable, str(DRIVER), *args], cwd=cwd or self.repo,
                             env=self.env, capture_output=True, text=True, encoding='utf-8',
                             timeout=60)
        self.assertEqual(res.returncode, code, res.stderr + res.stdout)
        return json.loads(res.stdout.strip().splitlines()[-1]) if res.stdout.strip() else None

    def add(self, key='cache-clear', slug='cache-clear', worth='yes', priority='P2',
            title='Clear the cache', cwd=None, extra=(), code=0):
        return self.drive('backlog', 'add', '--title', title, '--slug', slug, '--worth', worth,
                          '--priority', priority, '--finding-key', key,
                          '--evidence-file', str(self.evidence), '--criterion', 'Cache cleared',
                          *extra, cwd=cwd, code=code)

    def items(self, folder=None):
        found = (Path(folder or self.repo) / 'docs/backlog').glob('*.md')
        return sorted(p.name for p in found if p.name != 'README.md')

    def readme(self, folder=None):
        return (Path(folder or self.repo) / 'docs/backlog/README.md').read_text(encoding='utf-8')

    def worktree(self, name, branch):
        path = self.base / name
        git(self.repo, 'worktree', 'add', '-q', '-b', branch, str(path))
        return path.resolve()

    def record(self, flow='f1'):
        return json.loads((self.state / 'flows' / flow / 'backlog.json').read_text(encoding='utf-8'))


class BacklogItems(BacklogRepo):

    def test_item_file_format(self):
        out = self.add(extra=['--where', 'src/cache.py:42', '--criterion', 'A test covers it',
                              '--related', 'PR #12 added the cache', '--related', '- Plan x'])
        self.assertEqual((out['created'], out['file'], out['readme']),
                         (True, f'docs/backlog/{DAY}-cache-clear.md', 'added'))
        self.assertEqual(Path(out['path']).read_text(encoding='utf-8'), f'''\
---
worth: yes
added: {TODAY}
where: src/cache.py:42
finding_key: cache-clear
priority: P2
---
# Clear the cache

## Evidence

The cache is never cleared.

Seen in review.

## Acceptance criteria

- [ ] Cache cleared
- [ ] A test covers it

## Related work

- PR #12 added the cache
- Plan x
''')
        item = backlog.parse_item(out['path'])
        self.assertEqual((item['title'], item['worth'], item['where'], item['priority']),
                         ('Clear the cache', 'yes', 'src/cache.py:42', 'P2'))

    def test_item_without_where_and_related_and_a_normalized_slug(self):
        out = self.add(slug=f'{DAY}-Cache Clear!', worth='LATER', priority='p3')
        self.assertEqual(out['file'], f'docs/backlog/{DAY}-cache-clear.md')
        text = Path(out['path']).read_text(encoding='utf-8')
        self.assertNotIn('where:', text)
        self.assertIn('worth: later\n', text)
        self.assertIn('priority: P3\n', text)
        self.assertTrue(text.endswith('## Related work\n\n- None recorded.\n'))

    def test_bad_values_are_refused_and_write_nothing(self):
        cases = [
            ({'worth': 'maybe'}, "bad --worth 'maybe'"),
            ({'priority': 'P4'}, "bad --priority 'P4'"),
            ({'slug': '!!!'}, '--slug is empty'),
            ({'title': '  '}, '--title is empty'),
        ]
        for kwargs, error in cases:
            with self.subTest(**kwargs):
                self.assertIn(error, self.add(code=1, **kwargs)['error'])
        write(self.evidence, ' \n')
        self.assertEqual(self.add(code=1)['error'], '--evidence-file is empty')
        self.evidence.unlink()
        self.assertIn('cannot read --evidence-file', self.add(code=1)['error'])
        self.assertFalse((self.repo / 'docs').exists())

    def test_a_second_item_with_the_same_key_returns_the_first(self):
        first = self.add()
        again = self.add(slug='other-name', title='Other title')
        self.assertEqual((again['created'], again['file']), (False, first['file']))
        self.assertIn('already has an item', again['reason'])
        self.assertEqual(self.items(), [f'{DAY}-cache-clear.md'])
        self.assertEqual(self.readme().count(']('), 1)

    def test_a_used_file_name_with_another_key_is_refused(self):
        self.add()
        out = self.add(key='other-key', code=1)
        self.assertIn('already holds another item: choose another --slug', out['error'])

    def test_list_orders_by_worth_then_age(self):
        self.add(key='k-no', slug='no-item', worth='no', title='No item')
        self.add(key='k-later', slug='later-item', worth='later', title='Later item')
        self.add(key='k-yes', slug='yes-item', worth='yes', title='Yes item')
        write(self.repo / 'docs/backlog/20200101-old-yes.md',
              '---\nworth: yes\nadded: 2020-01-01\nfinding_key: old\npriority: P1\n---\n# Old\n')
        listed = self.drive('backlog', 'list')
        self.assertEqual(listed['count'], 4)
        self.assertEqual([i['title'] for i in listed['items']],
                         ['Old', 'Yes item', 'Later item', 'No item'])
        self.assertEqual(listed['items'][0]['finding_key'], 'old')


class ReadmeNavigation(BacklogRepo):

    def test_a_missing_readme_is_made_with_the_headings(self):
        self.add()
        self.add(key='k2', slug='later-item', worth='later', title='Later [item]', priority='P3')
        self.assertEqual(self.readme(), backlog.BACKLOG_README.format(
            dir='docs/backlog', headings='\n\n'.join(backlog.BACKLOG_HEADINGS.values())).replace(
            '## Actionable (`worth: yes`)\n',
            f'## Actionable (`worth: yes`)\n\n- [Clear the cache]({DAY}-cache-clear.md) (P2).\n').replace(
            '## Later (`worth: later`)\n',
            f'## Later (`worth: later`)\n\n- [Later \\[item\\]]({DAY}-later-item.md) (P3).\n'))

    def test_the_link_goes_to_the_end_of_its_section_and_other_text_stays(self):
        before = ('# Backlog navigation\n\nIntro text.\n\n'
                  '## Feature steps (`worth: yes`)\n\n1. [One](a.md) (P2).\n   More about one.\n\n'
                  '## Actionable (`worth: yes`)\n\n- [Two](b.md) (P1).\n   Detail of two.\n'
                  '## Later (`worth: later`)\n\n- [Three](c.md) (P3).\n\n'
                  '## Existing plans\n\nFollow the design.\n')
        write(self.repo / 'docs/backlog/README.md', before)
        self.add()
        self.assertEqual(self.readme(), before.replace(
            '   Detail of two.\n',
            f'   Detail of two.\n- [Clear the cache]({DAY}-cache-clear.md) (P2).\n\n'))

    def test_missing_headings_are_made_in_worth_order(self):
        before = '# Backlog\n\nOwn text.\n\n## Existing plans\n\nFollow the design.\n\n'
        write(self.repo / 'docs/backlog/README.md', before)
        self.add(key='k-later', slug='later-item', worth='later', title='Later item')
        self.add(key='k-yes', slug='yes-item', worth='yes', title='Yes item')
        self.add(key='k-no', slug='no-item', worth='no', title='No item')
        self.assertEqual(self.readme(), (
            '# Backlog\n\nOwn text.\n\n## Existing plans\n\nFollow the design.\n\n'
            f'## Actionable (`worth: yes`)\n\n- [Yes item]({DAY}-yes-item.md) (P2).\n\n'
            f'## Later (`worth: later`)\n\n- [Later item]({DAY}-later-item.md) (P2).\n\n'
            f'## Not worth doing now (`worth: no`)\n\n- [No item]({DAY}-no-item.md) (P2).\n'))

    def test_an_existing_link_line_is_not_added_again(self):
        before = f'# Backlog\n\n## Later (`worth: later`)\n\n1. [Own words]({DAY}-x.md).\n'
        path = write(self.repo / 'docs/backlog/README.md', before)
        self.assertEqual(backlog.readme_add(self.repo, 'yes', 'X', f'{DAY}-x.md', 'P1'), 'exists')
        self.assertEqual(path.read_text(encoding='utf-8'), before)
        self.assertEqual(backlog.readme_add(self.repo, 'yes', 'Y', f'{DAY}-y.md', 'P1'), 'added')
        self.assertEqual(backlog.readme_add(self.repo, 'yes', 'Y', f'{DAY}-y.md', 'P1'), 'exists')
        self.assertEqual(path.read_text(encoding='utf-8').count(f'{DAY}-y.md'), 1)

    def test_windows_line_ends_are_kept(self):
        path = self.repo / 'docs/backlog/README.md'
        path.parent.mkdir(parents=True)
        path.write_bytes(b'# Backlog\r\n\r\n## Actionable (`worth: yes`)\r\n\r\n- [A](a.md) (P1).\r\n')
        backlog.readme_add(self.repo, 'yes', 'B', 'b.md', 'P2')
        self.assertEqual(path.read_bytes(), b'# Backlog\r\n\r\n## Actionable (`worth: yes`)\r\n\r\n'
                                            b'- [A](a.md) (P1).\r\n- [B](b.md) (P2).\r\n')


class FlowRecord(BacklogRepo):

    def flow_json(self, steps, kind='complex', flow='f1'):
        common.write_json(write(self.state / 'flows' / flow / 'flow.json', '{}'),
                          {'kind': kind, 'steps': steps})

    def test_the_record_holds_the_full_item(self):
        out = self.add(extra=['--flow', 'f1'])
        entry = self.record()['items']['cache-clear']
        self.assertEqual(entry['text'], Path(out['path']).read_text(encoding='utf-8'))
        self.assertEqual((entry['file'], entry['state'], entry['step'], entry['branch']),
                         (out['file'], 'written', None, 'master'))
        self.assertEqual(Path(entry['worktree']), self.repo.resolve())
        listed = self.drive('backlog', 'list', '--flow', 'f1')
        self.assertEqual((listed['count'], listed['items'][0]['exists']), (1, True))
        self.assertIn('bad flow id', self.add(extra=['--flow', '../x'], key='k2', code=1)['error'])

    def test_the_same_key_from_two_worktrees_of_a_flow_gives_one_file(self):
        other = self.worktree('wt', 'other')
        first = self.add(extra=['--flow', 'f1'])
        again = self.add(cwd=other, slug='other-slug', extra=['--flow', 'f1'])
        self.assertEqual((again['created'], again['file']), (False, first['file']))
        self.assertEqual(Path(again['worktree']), self.repo.resolve())
        self.assertIn('the flow already has this finding_key', again['reason'])
        self.assertEqual((self.items(), self.items(other)), ([f'{DAY}-cache-clear.md'], []))
        self.assertFalse((other / 'docs').exists())

    def test_parallel_adds_from_two_worktrees_give_one_file(self):
        folders = [self.worktree('wt1', 'one'), self.worktree('wt2', 'two')]
        results = []

        def run(folder):
            results.append(self.add(cwd=folder, extra=['--flow', 'f1']))

        threads = [threading.Thread(target=run, args=(f,)) for f in folders]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(r['created'] for r in results), [False, True])
        self.assertEqual(sum(len(self.items(f)) for f in folders), 1)

    def test_an_item_of_a_failed_step_is_written_again_from_the_record(self):
        wt2, wt3 = self.worktree('s2', 'feature/x-2-a'), self.worktree('s3', 'feature/x-3-b')
        steps = {'2': {'state': 'running', 'worktree': str(wt2), 'branch': 'feature/x-2-a'},
                 '3': {'state': 'running', 'worktree': str(wt3), 'branch': 'feature/x-3-b'}}
        self.flow_json(steps)
        first = self.add(cwd=wt2, extra=['--flow', 'f1'])
        self.assertEqual((first['step'], first['created']), ('2', True))
        self.assertTrue(first['readme'].startswith('skipped'))
        self.assertFalse((wt2 / 'docs/backlog/README.md').exists())
        stored = (wt2 / first['file']).read_text(encoding='utf-8')
        # step 2 still runs: step 3 gets the existing item
        same = self.add(cwd=wt3, slug='another', title='Another title', extra=['--flow', 'f1'])
        self.assertEqual((same['created'], same['reason']),
                         (False, 'the flow already has this finding_key (step 2)'))
        steps['2']['state'] = 'failed'
        self.flow_json(steps)
        again = self.add(cwd=wt3, slug='another', title='Another title', extra=['--flow', 'f1'])
        self.assertEqual((again['created'], again['recovered'], again['step'], again['file']),
                         (True, True, '3', first['file']))
        self.assertEqual((wt3 / again['file']).read_text(encoding='utf-8'), stored)
        entry = self.record()['items']['cache-clear']
        self.assertEqual((entry['step'], entry['branch'], Path(entry['worktree'])),
                         ('3', 'feature/x-3-b', wt3))
        self.assertEqual([m['step'] for m in entry['moved_from']], ['2'])
        # the step that failed gets no second copy now
        retry = self.add(cwd=wt2, extra=['--flow', 'f1', '--step', '9'])
        self.assertFalse(retry['created'])

    def test_the_same_step_in_a_new_worktree_gets_the_item(self):
        old, new = self.worktree('old', 'feature/x-2-a'), self.worktree('new', 'feature/x-2-b')
        self.flow_json({'2': {'state': 'running', 'worktree': str(old)}})
        self.add(cwd=old, extra=['--flow', 'f1'])
        self.flow_json({'2': {'state': 'running', 'worktree': str(new)}})
        again = self.add(cwd=new, extra=['--flow', 'f1'])
        self.assertEqual((again['created'], again['recovered'], again['step']), (True, True, '2'))

    def test_a_merged_item_is_never_written_again(self):
        wt3 = self.worktree('s3', 'feature/x-3-b')
        self.flow_json({'3': {'state': 'running', 'worktree': str(wt3)}})
        self.add(extra=['--flow', 'f1', '--step', '2'])
        record = self.record()
        record['items']['cache-clear']['state'] = 'merged'
        common.write_json(self.state / 'flows/f1/backlog.json', record)
        (self.repo / f'docs/backlog/{DAY}-cache-clear.md').unlink()
        self.assertFalse(self.add(cwd=wt3, extra=['--flow', 'f1'])['created'])

    def test_a_worktree_outside_the_steps_updates_the_readme(self):
        self.flow_json({'2': {'state': 'running', 'worktree': str(self.base / 'elsewhere')}})
        out = self.add(extra=['--flow', 'f1'])
        self.assertEqual((out['step'], out['readme']), (None, 'added'))


class BaseCheckout(BacklogRepo):
    """A flow keeps its items out of the checkout where it started."""

    def setUp(self):
        super().setUp()
        patcher = unittest.mock.patch.dict(os.environ, {
            k: self.env[k] for k in (*IDENTITY, 'AUTOPILOT_STATE_DIR', 'AUTOPILOT_CONFIG',
                                     'RALPHEX_CONFIG_DIR')})
        patcher.start()
        self.addCleanup(patcher.stop)

    def flow_json(self, kind='simple', **fields):
        common.write_json(self.state / 'flows/f1/flow.json',
                          {'flow': 'f1', 'kind': kind, 'repo': str(self.repo), 'steps': {},
                           **fields})

    def session(self, kind, repo):
        common.write_json(self.state / 'sessions' / f'20261201-100000-{kind}-0001/session.json',
                          {'kind': kind, 'flow': 'f1', 'repo': str(repo)})

    def output(self, folder, *argv):
        return subprocess.check_output(['git', *argv], cwd=folder, text=True).strip()

    def status(self, folder=None):
        return self.output(folder or self.repo, 'status', '--porcelain', '--untracked-files=all')

    def held(self):
        return self.state / 'flows/f1/backlog' / f'{DAY}-cache-clear.md'

    def test_an_item_waits_in_the_flow_folder_until_the_flow_has_its_worktree(self):
        self.flow_json(kind='pending')
        out = self.add(extra=['--flow', 'f1'])
        self.assertEqual((out['created'], out['pending'], out['worktree']), (True, True, None))
        self.assertTrue(out['readme'].startswith('skipped: pending'))
        self.assertEqual(Path(out['path']), self.held())
        self.assertIn('# Clear the cache', self.held().read_text(encoding='utf-8'))
        self.assertEqual(self.status(), '')
        entry = self.record()['items']['cache-clear']
        self.assertEqual((entry['state'], entry['worktree'], entry['branch']),
                         ('pending', None, None))
        listed = self.drive('backlog', 'list', '--flow', 'f1')['items']
        self.assertEqual((listed[0]['state'], listed[0]['exists']), ('pending', True))
        # a pending item is never lost: no second copy, also from another worktree
        other = self.worktree('wt', 'other')
        again = self.add(cwd=other, extra=['--flow', 'f1'])
        self.assertEqual((again['created'], Path(again['path'])), (False, self.held()))
        self.assertEqual(self.items(other), [])
        error = self.add(key='k2', extra=['--flow', 'f1'], code=1)['error']
        self.assertIn('choose another --slug', error)

    def test_the_base_checkout_is_refused_when_the_flow_has_its_worktree(self):
        for name, fields in (('epic', {'epic': {'worktree': str(self.base / 'epic-wt')}}),
                             ('run', {'run': {'path': str(self.base / 'run-wt')}})):
            with self.subTest(name):
                wt = self.worktree(f'{name}-wt', f'{name}/x')
                self.flow_json(**fields)
                error = self.add(key=name, slug=name, extra=['--flow', 'f1'], code=1)['error']
                self.assertIn(f'is the base checkout of flow f1: add the item in the {name} '
                              f'worktree {wt}', error)
                self.assertEqual(self.status(), '')
                self.assertFalse(self.state.joinpath('flows/f1/backlog.json').exists()
                                 and name in self.record()['items'])
                out = self.add(key=name, slug=name, cwd=wt, extra=['--flow', 'f1'])
                self.assertEqual((out['created'], out['readme']), (True, 'added'))
        # a worktree that is gone holds nothing: the item waits again
        self.flow_json(run={'path': str(self.base / 'removed')})
        self.assertTrue(self.add(extra=['--flow', 'f1'])['pending'])

    def test_the_epic_worktree_keeps_its_navigation_for_design_publish(self):
        wt = self.worktree('epic-wt', 'epic/x')
        self.flow_json(kind='complex', epic={'worktree': str(wt)})
        out = self.add(cwd=wt, extra=['--flow', 'f1'])
        self.assertTrue(out['readme'].startswith('skipped: the epic worktree'))
        self.assertEqual(self.status(wt), f"?? {out['file']}")  # a story merge is not blocked
        [landed] = backlog.land_items('f1', wt)
        self.assertEqual((landed['file'], landed['readme']), (out['file'], 'added'))

    def test_a_simple_flow_that_runs_here_writes_here(self):
        self.flow_json()
        self.session('plan', self.repo)  # a plan session is no run
        self.assertTrue(self.add(key='k0', slug='early', extra=['--flow', 'f1'])['pending'])
        self.session('run', self.repo)
        out = self.add(extra=['--flow', 'f1'])
        self.assertEqual((out['readme'], self.items()), ('added', [f'{DAY}-cache-clear.md']))
        self.flow_json(kind='complex')
        self.assertTrue(self.add(key='k2', slug='other', extra=['--flow', 'f1'])['pending'])

    def test_run_new_worktree_commits_the_pending_items(self):
        flow = flows.start_flow('simple', 'add caching', str(self.repo))['flow']
        plan = write(self.repo / 'docs/plans/20261116-add-cache.md', '### Task 1: a\n- [ ] a\n')
        item = self.add(extra=['--flow', flow])
        self.assertTrue(item['pending'])
        cwd = os.getcwd()
        self.addCleanup(os.chdir, cwd)
        os.chdir(self.repo)
        args = argparse.Namespace(plan=plan.relative_to(self.repo).as_posix(), cli_args=[],
                                  force=False, max_restarts=1, flow=flow, new_worktree=True,
                                  worktree_path=None)
        with unittest.mock.patch.object(sessions, 'require_tools'), \
                unittest.mock.patch.object(sessions, 'launch_reserved',
                                           return_value={'session': 'S1'}) as launch, \
                contextlib.redirect_stdout(io.StringIO()):
            runcmd.cmd_run(args)
        os.chdir(cwd)
        wt = launch.call_args.args[-1]['worktree']
        path = Path(wt['path'])
        self.assertEqual(wt['pending'], {'cache-clear': item['file']})
        self.assertEqual(self.output(path, 'rev-list', '--count', 'master..HEAD'), '1')
        committed = self.output(path, 'show', '--name-only', '--format=', 'HEAD').split()
        self.assertEqual(sorted(committed), sorted([
            'docs/plans/20261116-add-cache.md', 'docs/backlog/README.md', item['file']]))
        self.assertIn(Path(item['file']).name, self.readme(path))
        self.assertEqual((self.status(), self.status(path)), ('', ''))
        entry = json.loads((self.state / 'flows' / flow / 'backlog.json')
                           .read_text(encoding='utf-8'))['items']['cache-clear']
        self.assertEqual((entry['state'], Path(entry['worktree']), entry['branch']),
                         ('written', path, 'add-cache'))
        info = flows.load_flow(flow)
        self.assertEqual(info['run'], {'path': wt['path'], 'branch': 'add-cache', 'base': 'master'})
        error = self.add(key='k2', slug='later', extra=['--flow', flow], code=1)['error']
        self.assertIn(f"the run worktree {wt['path']}", error)

    def test_write_pending_is_safe_to_run_again_and_keeps_a_taken_name(self):
        self.flow_json()
        item = self.add(extra=['--flow', 'f1'])
        wt = self.worktree('wt', 'other')
        first = backlog.write_pending('f1', wt)
        self.assertEqual(first, ({'cache-clear': item['file']},
                                 [item['file'], 'docs/backlog/README.md']))
        self.assertEqual(backlog.write_pending('f1', wt), first)
        self.assertEqual(self.readme(wt).count(f'({DAY}-cache-clear.md)'), 1)
        write(wt / item['file'], 'another item\n')
        self.assertEqual(backlog.write_pending('f1', wt), ({}, []))
        self.assertEqual(self.record()['items']['cache-clear']['state'], 'pending')


class PublishBacklog(unittest.TestCase):
    """The backlog commit on the real Git and bare-remote fixture of the Publish tests."""
    setUp, session, work, publish = (v1.Publish.setUp, v1.Publish.session, v1.Publish.work,
                                     v1.Publish.publish)

    def add(self, cwd, key, flow):
        evidence = write(Path(self.tmp.name) / f'{key}.md', 'Evidence.\n')
        res = subprocess.run([sys.executable, str(DRIVER), 'backlog', 'add', '--title', key,
                              '--slug', key, '--worth', 'yes', '--priority', 'P2',
                              '--finding-key', key, '--evidence-file', str(evidence),
                              '--criterion', 'Done', '--flow', flow], cwd=cwd, env=self.env,
                             capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        return json.loads(res.stdout)

    def remote_head(self, branch):
        return subprocess.check_output(['git', 'ls-remote', str(self.remote),
                                        f'refs/heads/{branch}'], text=True).split()[0]

    def changed(self, folder, rev):
        return subprocess.check_output(['git', 'show', '--name-only', '--format=%s', rev],
                                       cwd=folder, text=True).split()

    def test_the_flow_backlog_files_reach_the_remote_in_one_commit(self):
        self.env.update(IDENTITY)
        folder = self.work('add-cache')
        sid = self.session('master')
        item = self.add(folder, 'cache-clear', 'f1')
        write(folder / 'notes.txt', 'not a backlog file\n')
        out = self.publish(sid)
        self.assertIsNone(out['skipped'], out)
        self.assertEqual(out['backlog']['files'], [item['file'], 'docs/backlog/README.md'])
        self.assertEqual(out['backlog']['message'], 'docs(backlog): add 1 item(s)')
        self.assertEqual(out['commits'], 2)
        self.assertEqual(self.remote_head('add-cache'), out['backlog']['commit'])
        self.assertEqual(self.changed(folder, out['backlog']['commit']),
                         ['docs(backlog):', 'add', '1', 'item(s)', item['file'],
                          'docs/backlog/README.md'])
        status = subprocess.check_output(['git', 'status', '--porcelain'], cwd=folder, text=True)
        self.assertEqual(status.strip(), '?? notes.txt')
        sdir = Path(self.env['AUTOPILOT_STATE_DIR']) / 'sessions' / sid
        self.assertIn('committed 2 backlog file(s) on add-cache',
                      (sdir / 'decisions.jsonl').read_text(encoding='utf-8'))

    def test_an_in_place_run_commits_only_the_files_of_the_flow(self):
        self.env.update(IDENTITY)
        self.work('add-cache', worktree=False)
        draft = write(self.repo / 'docs/backlog/user-draft.md', 'my own notes\n')
        sid = self.session('master')
        sdir = Path(self.env['AUTOPILOT_STATE_DIR']) / 'sessions' / sid
        meta = json.loads((sdir / 'session.json').read_text())
        meta['baseline'] = {'docs/backlog/user-draft.md': 'abc'}
        (sdir / 'session.json').write_text(json.dumps(meta))
        item = self.add(self.repo, 'cache-clear', meta['flow'])
        out = self.publish(sid)
        self.assertEqual(out['backlog']['files'], [item['file'], 'docs/backlog/README.md'])
        self.assertEqual(self.remote_head('add-cache'), out['backlog']['commit'])
        status = subprocess.check_output(['git', 'status', '--porcelain', '--untracked-files=all'],
                                         cwd=self.repo, text=True)
        self.assertEqual(status.strip(), '?? docs/backlog/user-draft.md')
        self.assertTrue(draft.exists())

    def pending(self, flow):
        """An item added in the base checkout before the run of the flow."""
        self.env.update(IDENTITY)
        state = Path(self.env['AUTOPILOT_STATE_DIR'])
        common.write_json(state / 'flows' / flow / 'flow.json',
                          {'flow': flow, 'kind': 'simple', 'repo': str(self.repo), 'steps': {},
                           'baseline': {}})
        item = self.add(self.repo, 'cache-clear', flow)
        self.assertTrue(item['pending'])
        return item

    def test_publish_writes_the_items_that_are_still_pending(self):
        for in_worktree in (True, False):
            with self.subTest(in_worktree=in_worktree):
                branch = 'add-cache' if in_worktree else 'add-index'
                item = self.pending(f'f{self.n + 1}')
                folder = self.work(branch, worktree=in_worktree)
                sid = self.session('master', plan=f'docs/plans/20261116-{branch}.md')
                out = self.publish(sid)
                self.assertEqual(out['backlog']['files'],
                                 [item['file'], 'docs/backlog/README.md'], out)
                self.assertEqual(self.remote_head(branch), out['backlog']['commit'])
                self.assertTrue((folder / item['file']).is_file())
                listed = backlog_state(self.env, f'f{self.n}')
                self.assertEqual(listed, ['written'])

    def test_publish_mode_off_keeps_the_item_pending(self):
        item = self.pending('f1')
        folder = self.work('add-cache')
        self.publish(self.session('master'), '--mode', 'off')
        self.assertFalse((folder / item['file']).exists())
        self.assertEqual(backlog_state(self.env, 'f1'), ['pending'])

    def test_a_run_without_backlog_files_has_no_backlog_commit(self):
        self.work('add-cache')
        out = self.publish(self.session('master'))
        self.assertEqual((out['backlog'], out['commits']), (None, 1))


if __name__ == '__main__':
    unittest.main()
