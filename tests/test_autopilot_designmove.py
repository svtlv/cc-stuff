"""Autopilot: `design publish` moves the design of a finished epic to docs/designs/completed/."""
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

from test_autopilot_flows import DESIGN, git  # noqa: E402
from test_autopilot_steps import EPIC, SMALL, EpicRepo, Interrupted  # noqa: E402
from autopilot_driver import (  # noqa: E402
    common, designmove, designstart, epicmerge, flows, rebuild, report, steps)

DONE = 'docs/designs/completed/20261201-digest.md'
README = 'docs/designs/README.md'
PLAN = 'docs/plans/completed/20261101-old.md'
ITEM = 'docs/backlog/20261101-cache.md'
NAV = 'docs/backlog/README.md'
OTHER = 'docs/notes.md'
MESSAGE = 'docs(epic): move the finished epic to docs/designs/completed/'
LINKED = {
    README: '# Designs\n\n- [Digest](20261201-digest.md)\n',
    PLAN: '# Plan\n\nStory 1 of `docs/designs/20261201-digest.md`, see '
          '[the epic](../../designs/20261201-digest.md#4-data).\n',
    ITEM: '---\nwhere: docs/designs/20261201-digest.md:28\n---\n\n'
          '- [Story 1](../designs/20261201-digest.md)\n',
}
CORRECTED = {
    README: '# Designs\n\n- [Digest](completed/20261201-digest.md)\n',
    PLAN: '# Plan\n\nStory 1 of `docs/designs/completed/20261201-digest.md`, see '
          '[the epic](../../designs/completed/20261201-digest.md#4-data).\n',
    ITEM: '---\nwhere: docs/designs/completed/20261201-digest.md:28\n---\n\n'
          '- [Story 1](../designs/completed/20261201-digest.md)\n',
}
# files that name the epic and stay: another folder, another file type, a URL
KEPT = {
    OTHER: '[the epic](designs/20261201-digest.md)\n',
    'docs/plans/run.txt': 'docs/designs/20261201-digest.md\n',
    NAV: '# Backlog\n\nhttps://github.com/o/r/blob/1a2b/docs/designs/20261201-digest.md\n',
}
EPIC_LINKS = ('\nSee [the designs](README.md), [the plan](../plans/completed/20261101-old.md) and '
              '[this part](20261201-digest.md#4-data).\n')


def stop_at(point):
    """common.crash_point that stops the publish at point, as a kill does."""
    def crash(name):
        if name == point:
            raise Interrupted(point)
    return mock.patch.object(common, 'crash_point', crash)


class Links(unittest.TestCase):

    OLD, NEW = 'docs/designs/20261201-a.md', 'docs/designs/completed/20261201-a.md'

    def relink(self, text, path='docs/plans/p.md'):
        return designmove.relink(text, path, self.OLD, self.NEW)

    def test_a_path_from_the_root_or_from_the_folder_of_the_file(self):
        for path, text, want in (
                ('docs/plans/p.md', '`docs/designs/20261201-a.md`',
                 '`docs/designs/completed/20261201-a.md`'),
                ('docs/plans/p.md', 'where: docs/designs/20261201-a.md:280.',
                 'where: docs/designs/completed/20261201-a.md:280.'),
                ('docs/plans/p.md', '[a](/docs/designs/20261201-a.md)',
                 '[a](/docs/designs/completed/20261201-a.md)'),
                ('docs/plans/p.md', '[a](../designs/20261201-a.md#story-1 "t")',
                 '[a](../designs/completed/20261201-a.md#story-1 "t")'),
                ('docs/plans/completed/p.md', '[a]: <../../designs/20261201-a.md>',
                 '[a]: <../../designs/completed/20261201-a.md>'),
                ('docs/designs/README.md', '[20261201-a.md](./20261201-a.md)',
                 '[completed/20261201-a.md](./completed/20261201-a.md)'),
                ('plan.md', 'docs/designs/20261201-a.md', 'docs/designs/completed/20261201-a.md')):
            with self.subTest(text):
                done = self.relink(text, path)
                self.assertEqual(done, want)
                self.assertEqual(self.relink(done, path), want)  # a second time changes nothing

    def test_another_file_and_a_url_stay(self):
        for text in ('20261201-a.md', '../20261201-a.md', 'x/docs/designs/20261201-a.md',
                     'docs/designs/old-20261201-a.md', 'docs/designs/20261201-a.md.bak',
                     'docs/designs/20261201-a.mdx', 'docs/designs/20261201-aXmd',
                     'https://github.com/o/r/blob/master/docs/designs/20261201-a.md',
                     'HEAD:docs/designs/20261201-a.md'):
            with self.subTest(text):
                self.assertEqual(self.relink(text), text)

    def test_a_very_long_word_is_no_slow_search(self):
        word = 'A' * 300000
        self.assertEqual(self.relink(f'{word} docs/designs/20261201-a.md'),
                         f'{word} docs/designs/completed/20261201-a.md')

    def worktree(self):
        """A folder with the files that the links of the design name."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        wt = Path(tmp.name)
        for name in (README, NAV):
            (wt / name).parent.mkdir(parents=True, exist_ok=True)
            (wt / name).write_text('# x\n', encoding='utf-8')
        return wt

    def test_the_links_of_the_moved_design(self):
        wt = self.worktree()
        for text, want in (
                ('[d](README.md)', '[d](../README.md)'),
                ('[d](./README.md#x)', '[d](../README.md#x)'),
                ('[b](../backlog/README.md "t")', '[b](../../backlog/README.md "t")'),
                ('[b](<../backlog/>)', '[b](<../../backlog/>)'),
                ('[b]: ../backlog/README.md', '[b]: ../../backlog/README.md'),
                ('<a href="../backlog/README.md">', '<a href="../../backlog/README.md">'),
                ('[me](20261201-a.md#x) [me](../designs/20261201-a.md)',
                 '[me](20261201-a.md#x) [me](20261201-a.md)'),
                ('This is `docs/designs/20261201-a.md`.',
                 'This is `docs/designs/completed/20261201-a.md`.')):
            with self.subTest(text):
                self.assertEqual(designmove.rebase(text, wt, self.OLD, self.NEW), want)

    def test_what_is_no_link_to_a_file_stays(self):
        wt = self.worktree()
        for text in ('[x](#part)', '[x](https://x.org/README.md)', '[x](mailto:a@b.c)', '[x](/)',
                     '[x](no-such-file.md)', '[x](<path>)', '[Decision]: keep the cache',
                     f"![x](data:image/png;base64,{'A' * 5000})", 'a README.md'):
            with self.subTest(text[:40]):
                self.assertEqual(designmove.rebase(text, wt, self.OLD, self.NEW), text)

    def test_only_a_design_of_the_designs_folder_moves(self):
        for rel in (self.OLD, self.NEW):
            self.assertEqual(designmove.places(rel), (self.OLD, self.NEW))
        for rel in ('docs/epics/20261201-a.md', 'docs/designs/old/20261201-a.md', '20261201-a.md',
                    '/docs/designs/20261201-a.md', '', None):
            self.assertIsNone(designmove.places(rel), rel)


class DesignMove(EpicRepo):

    def finished(self):
        """A flow whose stories are all done, in a repository with links to its design."""
        for name, text in {**LINKED, **KEPT}.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(text.encode())
        git(self.repo, 'add', '.')
        git(self.repo, 'commit', '-qm', 'docs')
        git(self.repo, 'push', '-q', 'origin', self.branch)
        flow, out = self.start(SMALL + EPIC_LINKS)
        self.set_done(flow, '1', '2', '3')
        self.wt = Path(out['worktree'])
        self.before = git(self.wt, 'rev-parse', 'HEAD')
        return flow

    def text(self, name):
        return (self.wt / name).read_bytes().decode().replace('\r\n', '\n')

    def new_commits(self):
        return git(self.wt, 'log', '--format=%s', f'{self.before}..HEAD').splitlines()

    def check_moved(self, flow):
        """The end state: one commit, the design in the completed folder, the new path."""
        self.assertEqual(self.new_commits(), [MESSAGE])
        self.assertEqual(git(self.wt, 'status', '--porcelain', '--untracked-files=all'), '')
        self.assertEqual(self.remote_sha(EPIC), git(self.wt, 'rev-parse', 'HEAD'))
        self.assertFalse((self.wt / DESIGN).exists())
        for name, text in {**CORRECTED, **KEPT}.items():
            self.assertEqual(self.text(name), text, name)
        info = self.flow_json(flow)
        self.assertEqual(Path(info['design']['file']), (self.wt / DONE).resolve())
        for key in ('design', 'epic', 'accepted_design'):
            self.assertEqual(info[key]['path'], DONE, key)

    def check_not_moved(self, flow):
        self.assertTrue((self.wt / DESIGN).is_file())
        self.assertFalse((self.wt / DONE).exists())
        for name, text in {**LINKED, **KEPT}.items():
            self.assertEqual(self.text(name), text, name)
        self.assertEqual(self.flow_json(flow)['design']['path'], DESIGN)

    def test_the_publish_moves_the_design_and_corrects_the_links(self):
        flow = self.finished()
        epic = self.text(DESIGN)
        out = steps.publish_epic(flow)
        self.check_moved(flow)
        self.assertEqual(out['design'], {'path': DONE, 'commit': git(self.wt, 'rev-parse', 'HEAD')})
        self.assertEqual((out['pushed'], out['flow_done']), (True, True))
        self.assertEqual(self.text(DONE), epic.replace(EPIC_LINKS, EPIC_LINKS.replace(
            '(README.md)', '(../README.md)').replace('(../plans/', '(../../plans/')))
        changed = git(self.wt, 'show', '--format=', '--name-status', '-M50', 'HEAD').splitlines()
        self.assertEqual(sorted(line.split('\t')[1:] for line in changed),
                         sorted([[DESIGN, DONE], [README], [PLAN], [ITEM]]))
        create = self.gh()[-1]
        self.assertIn(f'Epic `{DONE}`', create[create.index('--body') + 1])

    def test_a_draft_publish_moves_nothing(self):
        flow = self.finished()
        stories = self.flow_json(flow)['steps']
        stories['3']['state'] = 'queued'
        self.edit_flow_json(flow, steps=stories)
        out = steps.publish_epic(flow)
        self.assertEqual((out['draft'], out['design']), (True, None))
        self.check_not_moved(flow)
        self.assertEqual(self.new_commits(), [])
        self.set_done(flow, '3')
        with mock.patch.dict(os.environ, {'FAKE_PR_BASE': self.branch, 'FAKE_PR_DRAFT': '1'}):
            steps.publish_epic(flow)  # the same request becomes ready
        self.check_moved(flow)

    def test_a_second_publish_makes_no_second_commit(self):
        flow = self.finished()
        steps.publish_epic(flow)
        again = steps.publish_epic(flow)
        self.assertEqual((again['design'], again['pushed']), ({'path': DONE, 'commit': None}, False))
        self.check_moved(flow)

    def test_a_stop_between_the_commit_and_the_record(self):
        flow = self.finished()
        with stop_at('design-publish.moved'), self.assertRaises(Interrupted):
            steps.publish_epic(flow)
        self.assertEqual(self.flow_json(flow)['design']['path'], DESIGN)
        self.assertEqual(steps.publish_epic(flow)['design'], {'path': DONE, 'commit': None})
        self.check_moved(flow)

    def test_a_stop_before_the_commit(self):
        flow = self.finished()
        with stop_at('design-publish.moving'), self.assertRaises(Interrupted):
            steps.publish_epic(flow)
        self.assertTrue((self.wt / DONE).is_file())
        self.assertEqual(self.text(ITEM), CORRECTED[ITEM])
        out = steps.publish_epic(flow)  # the backlog commit does not take the changed item
        self.assertEqual(out['backlog'], {'items': [], 'commit': None})
        self.check_moved(flow)

    def test_a_stop_at_the_first_changes(self):
        flow = self.finished()
        for how in ('git mv', 'a rename that the index does not have'):
            with self.subTest(how):
                (self.wt / DONE).parent.mkdir()
                if how == 'git mv':
                    git(self.wt, 'mv', DESIGN, DONE)
                else:
                    (self.wt / DESIGN).rename(self.wt / DONE)
                designmove.take_back(self.wt, DESIGN)
                self.check_not_moved(flow)
                self.assertEqual(git(self.wt, 'status', '--porcelain'), '')
        (self.wt / DONE).parent.mkdir()
        git(self.wt, 'mv', DESIGN, DONE)
        steps.publish_epic(flow)
        self.check_moved(flow)

    def test_a_stopped_move_is_taken_back_also_before_a_draft(self):
        flow = self.finished()
        with stop_at('design-publish.moving'), self.assertRaises(Interrupted):
            steps.publish_epic(flow)
        stories = self.flow_json(flow)['steps']
        self.edit_flow_json(flow, steps=dict(stories, **{'4': {'title': 'x', 'state': 'queued'}}))
        self.assertEqual(steps.publish_epic(flow)['backlog'], {'items': [], 'commit': None})
        self.check_not_moved(flow)
        self.assertEqual((self.new_commits(), git(self.wt, 'status', '--porcelain')), ([], ''))

    def test_a_refused_commit_is_tried_again(self):
        flow = self.finished()
        real = designmove.git_ok

        def refuse(folder, *argv, **kwargs):
            if argv[0] == 'commit':
                raise flows.FlowError('git commit failed: a hook refused it')
            return real(folder, *argv, **kwargs)

        with mock.patch.object(designmove, 'git_ok', refuse), \
                self.assertRaisesRegex(flows.FlowError, 'a hook refused it'):
            steps.publish_epic(flow)
        steps.publish_epic(flow)
        self.check_moved(flow)

    def test_an_edit_with_no_commit_stops_the_publish(self):
        flow = self.finished()
        for name in (DESIGN, PLAN):
            with self.subTest(name):
                text = self.text(name)
                (self.wt / name).write_text(text + '\nA new line.\n', encoding='utf-8')
                with self.assertRaisesRegex(flows.FlowError, f'{name} in .*: changes with no commit'):
                    steps.publish_epic(flow)
                self.assertEqual(self.text(name), text + '\nA new line.\n')
                self.assertEqual((self.new_commits(), (self.wt / DONE).exists()), ([], False))
                git(self.wt, 'checkout', '-q', '--', name)
        steps.publish_epic(flow)
        self.check_moved(flow)

    def test_the_take_back_keeps_an_edit_of_the_user(self):
        flow = self.finished()
        with stop_at('design-publish.moving'), self.assertRaises(Interrupted):
            steps.publish_epic(flow)
        (self.wt / DONE).write_text('my own text\n', encoding='utf-8')
        with self.assertRaisesRegex(flows.FlowError, f'{DONE} in .*: changes with no commit'):
            steps.publish_epic(flow)
        self.assertEqual(self.text(DONE), 'my own text\n')
        self.assertEqual(self.text(ITEM), LINKED[ITEM])

    def commit(self, files):
        for name, text in files.items():
            path = self.wt / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(text.encode())
        git(self.wt, 'add', '-f', '--', *files)
        git(self.wt, 'commit', '-qm', 'more files')
        self.before = git(self.wt, 'rev-parse', 'HEAD')

    def test_an_earlier_epic_with_the_same_name_is_not_replaced(self):
        flow = self.finished()
        self.commit({DONE: 'the earlier epic\n'})
        with self.assertRaisesRegex(flows.FlowError, f'{DONE} is already in .* same file name'):
            steps.publish_epic(flow)
        self.assertEqual(self.text(DONE), 'the earlier epic\n')
        self.assertTrue((self.wt / DESIGN).is_file())
        self.assertEqual(self.new_commits(), [])

    def test_the_plans_of_a_configured_folder_get_the_new_path(self):
        flow = self.finished()
        self.commit({'.ralphex/config': 'plans_dir = notes/plans\n',
                     'notes/plans/p.md': f'Story of `{DESIGN}`.\n'})
        steps.publish_epic(flow)
        self.assertEqual(self.text('notes/plans/p.md'), f'Story of `{DONE}`.\n')

    def test_a_take_back_that_fails_stops_the_publish(self):
        flow = self.finished()
        with stop_at('design-publish.moving'), self.assertRaises(Interrupted):
            steps.publish_epic(flow)
        with mock.patch.object(designmove, 'restore_paths', return_value=['index.lock exists']), \
                self.assertRaisesRegex(flows.FlowError, 'cannot take back .*index.lock exists'):
            steps.publish_epic(flow)
        self.assertEqual(self.new_commits(), [])

    def test_the_commit_takes_only_the_paths_of_the_move(self):
        flow = self.finished()
        progress = '.ralphex/progress/progress-x.md'
        for name in ('wip.txt', progress):
            path = self.wt / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f'see {DESIGN}\n', encoding='utf-8')
        git(self.wt, 'add', 'wip.txt')  # staged by somebody else
        steps.publish_epic(flow)
        self.assertEqual(git(self.wt, 'ls-tree', '-r', '--name-only', 'HEAD', '--', 'wip.txt',
                             progress), '')
        self.assertIn('A  wip.txt', git(self.wt, 'status', '--porcelain'))

    def test_the_readers_of_the_design_find_it(self):
        flow = self.finished()
        story_wt = Path(self.tmp.name) / 'story'
        git(self.repo, 'worktree', 'add', '-q', '-b', 'old-story', str(story_wt), EPIC)
        steps.publish_epic(flow)
        for folder in (self.wt, story_wt, None):  # a story worktree from before the move too
            brief, extra = flows.step_description(flow, '1', folder)
            self.assertIn(DONE, brief)
            self.assertEqual(extra, {'step': '1', 'design': DONE})
        self.assertEqual(flows.status(flow)['design']['path'], DONE)
        self.assertEqual(report.flow_parts(flow, self.flow_json(flow), [])['design']['path'], DONE)
        self.assertEqual(self.ap('flow', 'status', '--flow', flow)['epic']['path'], DONE)
        layout = self.ap('layout', cwd=self.wt)
        self.assertEqual(layout['folders']['designs_completed'],
                         {'path': 'docs/designs/completed', 'exists': True, 'optional': True})
        self.assertFalse(self.ap('layout')['folders']['designs_completed']['exists'])

    def test_a_new_story_after_the_move(self):
        flow = self.finished()
        steps.publish_epic(flow)
        path = self.wt / DONE  # the new revision of the epic has a fourth story
        path.write_text(self.text(DONE).replace('## 5.', '### Story 4 — Late work\n'
                        '**Depends on:** none\n\n- **Done when:** it works.\n\n## 5.', 1),
                        encoding='utf-8')
        blob = flows.blob_hash(path.read_bytes())
        # the old path is refused: it would make a second design file
        with self.assertRaisesRegex(flows.FlowError, f'accepted epic is {DONE}, not {DESIGN}'):
            designstart.start_epic(flow, self.repo / DESIGN)
        flows.accept_design(flow, {'path': DONE, 'blob': blob}, 'user')
        out = designstart.start_epic(flow, path)
        self.assertEqual((out['design'], out['steps']['4']), (DONE, 'queued'))
        self.assertTrue(steps.publish_epic(flow)['draft'])
        self.story(flow, '4', {'d.txt': 'd\n'})
        self.assertEqual(epicmerge.merge_step(flow, '4')['state'], 'done')
        self.assertIn('| 4 | Late work | none | done |', self.text(DONE))
        self.assertEqual(steps.publish_epic(flow)['design'], {'path': DONE, 'commit': None})
        self.assertFalse((self.wt / DESIGN).exists())

    def check_rebuild(self):
        flow = self.finished()
        with stop_at('design-publish.moved'), self.assertRaises(Interrupted):
            steps.publish_epic(flow)
        self.assertIn(Path(self.tmp.name).resolve(), self.state.resolve().parents)
        shutil.rmtree(self.state)
        out = rebuild.rebuild_flow(flow, cwd=str(self.repo))
        self.assertEqual((out['source'], out['design']), ('branches', DONE))
        self.set_done(flow, '1', '2', '3')
        self.assertEqual(steps.publish_epic(flow)['design'], {'path': DONE, 'commit': None})
        self.check_moved(flow)

    def test_a_lost_flow_record_comes_back_with_the_new_path(self):
        self.check_rebuild()

    def test_a_lost_flow_record_whose_base_branch_has_the_design(self):
        self.write(DESIGN, SMALL)  # finished() commits it
        self.check_rebuild()


if __name__ == '__main__':
    unittest.main()
