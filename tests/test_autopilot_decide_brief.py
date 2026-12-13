"""Story 9: the brief that routes the start of a decision model (`decidebrief`).

Every test uses its own temporary repository, worktree and state folder (`FlowRepo`). No test
starts a model, a process or agrouter: `compose` only reads the flow, the epic, the plan and the
change requests, and builds one text.
"""
import hashlib
from pathlib import Path
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)
from autopilot_driver import (  # noqa: E402
    changes, common, conductrec, decidebrief, decidejob, design, designstart, flows)
from test_autopilot_design import COMPLETE  # noqa: E402
from test_autopilot_flows import FlowRepo  # noqa: E402

EPIC = 'docs/designs/20261210-digest.md'
PLAN = 'docs/plans/20261210-story.md'
TASKS = ('# Plan: Catalog\n\n### Task 1: one\n\n- [x] a\n- [x] b\n\n### Task 2: two\n\n'
         '- [x] c\n- [ ] d\n\n### Task 3: three\n\n- [ ] e\n')
LABELS = ('Event', 'Ids', 'Event text', 'Story section', 'Flow task', 'Stage', 'Done',
          changes.BLOCK)


def blocks(text):
    """The labelled lines of a brief: label -> the text after `label: `."""
    found = {}
    for row in text.splitlines()[1:]:
        label, _, rest = row.partition(': ')
        assert label in LABELS, f'a line with no known label: {row[:60]!r}'
        found[label] = rest
    return found


class BriefCase(FlowRepo):
    """A complex flow with three stories, the epic file, a worktree with a plan, and a conductor."""

    def setUp(self):
        super().setUp()
        self.flow = flows.start_flow('complex', 'Build the digest platform',
                                     str(self.repo))['flow']
        self.epic = self.write(EPIC, COMPLETE)
        self.wt = Path(self.tmp.name) / 'wt-2'
        (self.wt / 'docs/plans').mkdir(parents=True)
        (self.wt / PLAN).write_text(TASKS, encoding='utf-8')
        self.edit(design={'path': EPIC, 'file': str(self.epic), 'title': 'Digest'},
                  steps={'1': {'state': 'done', 'title': 'Crawler catalog'},
                         '2': {'state': 'running', 'title': 'Digest setups',
                               'worktree': str(self.wt)},
                         '3': {'state': 'queued', 'title': 'User service'}})
        conductrec.update(self.flow, stage='stories', step='stories')
        conductrec.update_story(self.flow, '2', stage='run', plan_file=PLAN)

    def edit(self, **fields):
        info = flows.load_flow(self.flow)
        info.update(fields)
        common.write_json(flows.flow_file(self.flow), info)

    def rec(self, event='run-failed', story='2', **subject):
        subject = {'story': story, 'session': 's-run-2', **subject} if story else subject
        return {'flow': self.flow, 'ref': f'{self.flow}.d1', 'event': event, 'story': story,
                'subject': subject, 'folder': str(self.repo)}

    def compose(self, text='the run failed: boom', **kw):
        return decidebrief.compose(self.rec(**kw), flows.load_flow(self.flow), text)

    def brief(self, text='the run failed: boom', **kw):
        return blocks(self.compose(text, **kw)[0])

    def change(self, cid, story, text, target='story', state='recorded'):
        changes._append(self.flow, cid, story, target, state, text=text)


class Blocks(BriefCase):
    def test_each_block_of_a_story_event(self):
        text, sha = self.compose()
        self.assertEqual(text.splitlines()[0], decidebrief.HEADER)
        found = blocks(text)
        self.assertEqual(found['Event'], f'run-failed (decision {self.flow}.d1, flow {self.flow})')
        self.assertEqual(found['Ids'], 'session=s-run-2; story=2')
        self.assertEqual(found['Event text'], 'the run failed: boom')
        self.assertEqual(found['Story section'], flows.step_description(
            self.flow, '2', str(self.wt))[0])
        self.assertIn('Story 2 — Digest setups', found['Story section'])
        self.assertEqual(found['Stage'], 'flow stage stories, step stories, story 2 stage run')
        self.assertEqual(found['Done'], 'stories 1 done, 2 running, 3 queued; plan of story 2: '
                                        '1 of 3 tasks done, 2 open')
        self.assertEqual(found[changes.BLOCK], 'none')
        self.assertNotIn('Flow task', found)
        self.assertEqual(len(sha), 64)

    def test_each_block_of_a_design_event(self):
        """No story: the flow task is the text, and the stage is the one of the conductor."""
        conductrec.update(self.flow, stage='design', step='session')
        found = self.brief('the design asks a question', event='design-prompt', story=None,
                           session='s-design', prompt='p1')
        self.assertEqual(found['Event'], f'design-prompt (decision {self.flow}.d1, '
                                         f'flow {self.flow})')
        self.assertEqual(found['Ids'], 'prompt=p1; session=s-design')
        self.assertEqual(found['Flow task'], 'Build the digest platform')
        self.assertNotIn('Story section', found)
        self.assertEqual(found['Stage'], 'flow stage design, step session')
        self.assertEqual(found['Done'], 'stories 1 done, 2 running, 3 queued')  # no plan part

    def test_a_flow_with_no_conductor_and_no_stories(self):
        flow = flows.start_flow('simple', 'Add caching', str(self.repo))['flow']
        rec = {'flow': flow, 'ref': f'{flow}.d1', 'event': 'plan-prompt', 'story': None,
               'subject': {'session': 's1', 'prompt': 'p'}}
        found = blocks(decidebrief.compose(rec, flows.load_flow(flow), 'a prompt')[0])
        self.assertEqual(found['Stage'], 'flow stage plan')  # the stage of flow.json
        self.assertEqual(found['Done'], 'no stories')
        self.assertEqual(found['Flow task'], 'Add caching')

    def test_an_event_with_no_text_and_no_task(self):
        flow = flows.start_flow('simple', '', str(self.repo))['flow']
        rec = {'flow': flow, 'ref': f'{flow}.d1', 'event': 'plan-prompt', 'story': None,
               'subject': {}}
        found = blocks(decidebrief.compose(rec, flows.load_flow(flow), '')[0])
        self.assertEqual((found['Event text'], found['Flow task'], found['Ids']),
                         ('none', decidebrief.NO_TEXT, 'none'))

    def test_the_event_text_is_one_line_and_cut(self):
        text = 'line one\nline two\n' + 'x' * 5000
        found = self.brief(text)
        self.assertTrue(found['Event text'].startswith('line one line two xxxx'))
        self.assertEqual(len(found['Event text']), decidebrief.EVENT_CHARS)
        self.assertTrue(found['Event text'].endswith(changes.CUT))

    def test_an_id_is_one_line_and_cut(self):
        found = self.brief(file='a\nb ' + 'y' * 300)
        self.assertEqual(found['Ids'].count('\n'), 0)
        self.assertIn('file=a b yyy', found['Ids'])
        ids = dict(item.split('=', 1) for item in found['Ids'].split('; '))
        self.assertEqual(len(ids['file']), decidebrief.ID_CHARS)

    def test_the_whole_brief_stays_under_its_limit(self):
        many = {str(n): {'state': 'queued'} for n in range(300)}
        self.edit(steps=dict(many, **{'2': {'state': 'running', 'worktree': str(self.wt)}}))
        for n in range(1, 8):
            self.change(f'c{n}', '2', f'change {n} ' + 'z' * 3000)
        text, _ = self.compose('e' * 9000, file='f' * 500, pr='9' * 500)
        found = blocks(text)
        self.assertLessEqual(len(text), decidebrief.TOTAL_CHARS)
        self.assertLessEqual(len(found['Done']), decidebrief.DONE_CHARS)
        self.assertLessEqual(len(found[changes.BLOCK]) + len(changes.BLOCK) + 2,
                             decidebrief.CHANGES_CHARS)
        self.assertEqual(len(found['Event text']), decidebrief.EVENT_CHARS)

    def test_a_secret_free_brief_holds_no_time_and_is_the_same_twice(self):
        first, second = self.compose(), self.compose()
        self.assertEqual(first, second)
        self.assertNotEqual(first[1], self.compose('another text')[1])
        self.assertNotEqual(first[1], self.compose(story='3')[1])
        self.change('c1', '2', 'Add a column')
        self.assertNotEqual(first[1], self.compose()[1])  # a new change gives a new sha

    def test_the_sha_is_the_sha256_of_the_text(self):
        text, sha = self.compose()
        self.assertEqual(sha, hashlib.sha256(text.encode('utf-8')).hexdigest())


class StorySection(BriefCase):
    def story(self, **kw):
        return self.brief(**kw)['Story section']

    def test_the_epic_file_comes_first(self):
        saved = common.flow_dir(self.flow) / designstart.ACCEPTED
        saved.write_text(COMPLETE.replace('Digest setups', 'Saved setups'), encoding='utf-8')
        self.assertIn('Story 2 — Digest setups', self.story())

    def test_the_epic_file_of_the_repository_is_found_with_no_worktree(self):
        self.edit(steps={'2': {'state': 'running'}})
        self.assertEqual(self.story(), design.step_brief(COMPLETE, '2', EPIC))

    def test_the_saved_copy_stands_in_for_a_gone_file(self):
        self.epic.unlink()
        (common.flow_dir(self.flow) / designstart.ACCEPTED).write_text(
            COMPLETE.replace('Digest setups', 'Saved setups'), encoding='utf-8')
        self.assertEqual(self.story(), design.step_brief(
            COMPLETE.replace('Digest setups', 'Saved setups'), '2', EPIC))

    def test_no_file_gives_the_fixed_line(self):
        self.epic.unlink()
        self.assertEqual(self.story(), decidebrief.NO_TEXT)

    def test_a_saved_copy_with_no_such_story_gives_the_fixed_line(self):
        self.epic.unlink()
        (common.flow_dir(self.flow) / designstart.ACCEPTED).write_text(COMPLETE,
                                                                       encoding='utf-8')
        self.assertEqual(self.story(story='99'), decidebrief.NO_TEXT)

    def test_a_flow_with_no_design_gives_the_fixed_line(self):
        self.edit(design=None)
        self.assertEqual(self.story(), decidebrief.NO_TEXT)

    def test_a_long_story_is_one_line_and_cut(self):
        epic = COMPLETE.replace('the seeded setup holds every current source.',
                                'the seeded setup holds ' + 'every current source ' * 300)
        self.epic.write_text(epic, encoding='utf-8')
        found = self.story()
        self.assertEqual((len(found), found.count('\n')), (decidebrief.STORY_CHARS, 0))
        self.assertTrue(found.endswith(changes.CUT))


class PlanCount(BriefCase):
    def done(self):
        return self.brief()['Done']

    def test_a_task_is_done_when_each_box_is_ticked(self):
        self.assertTrue(self.done().endswith('plan of story 2: 1 of 3 tasks done, 2 open'))
        (self.wt / PLAN).write_text(TASKS.replace('- [ ]', '- [x]'), encoding='utf-8')
        self.assertTrue(self.done().endswith('plan of story 2: 3 of 3 tasks done, 0 open'))

    def test_the_story_has_no_plan_file_yet(self):
        conductrec.update_story(self.flow, '2', plan_file=None, stage='plan')
        self.assertEqual(self.done(), 'stories 1 done, 2 running, 3 queued')

    def test_a_missing_plan_and_a_plan_with_no_task(self):
        (self.wt / PLAN).write_text('# notes\n', encoding='utf-8')
        self.assertTrue(self.done().endswith('plan of story 2: 0 of 0 tasks done, 0 open'))
        (self.wt / PLAN).unlink()
        self.assertEqual(self.done(), 'stories 1 done, 2 running, 3 queued')

    def test_a_plan_outside_the_worktree_never_counts(self):
        out = Path(self.tmp.name) / 'outside.md'
        out.write_text(TASKS, encoding='utf-8')
        for rel in ('../outside.md', str(out)):
            with self.subTest(plan=rel):
                conductrec.update_story(self.flow, '2', plan_file=rel)
                self.assertEqual(self.done(), 'stories 1 done, 2 running, 3 queued')

    def test_a_link_out_of_the_worktree_never_counts(self):
        out = Path(self.tmp.name) / 'outside.md'
        out.write_text(TASKS, encoding='utf-8')
        link = self.wt / 'docs/plans/link.md'
        try:
            link.symlink_to(out)
        except (OSError, NotImplementedError):
            self.skipTest('no symbolic links here')
        conductrec.update_story(self.flow, '2', plan_file='docs/plans/link.md')
        self.assertEqual(self.done(), 'stories 1 done, 2 running, 3 queued')

    def test_a_folder_is_no_plan(self):
        conductrec.update_story(self.flow, '2', plan_file='docs/plans')
        self.assertEqual(self.done(), 'stories 1 done, 2 running, 3 queued')

    def test_the_count_reads_a_bounded_part(self):
        self.assertEqual(decidebrief.plan_tasks(str(self.wt), PLAN), (1, 2))
        with mock.patch.object(decidebrief, 'PLAN_BYTES', 36):  # the head ends before its first box
            counted = decidebrief.plan_tasks(str(self.wt), PLAN)
        self.assertEqual(counted, (0, 1))  # one task with no box: it is open

    def test_the_stage_of_a_story_with_no_record_is_left_out(self):
        found = self.brief(story='3')['Stage']
        self.assertEqual(found, 'flow stage stories, step stories')


class SimpleFlow(FlowRepo):
    """Story 15: the virtual story of a flow with no epic."""

    def setUp(self):
        super().setUp()
        self.flow = flows.start_flow('simple', 'Add caching', str(self.repo))['flow']
        conductrec.update(self.flow, stage='run', step='story')

    def edit(self, **fields):
        common.write_json(flows.flow_file(self.flow), dict(flows.load_flow(self.flow), **fields))

    def compose(self):
        rec = {'flow': self.flow, 'ref': f'{self.flow}.d1', 'event': 'run-failed',
               'story': 'simple', 'subject': {'story': 'simple', 'session': 's-run'},
               'folder': str(self.repo)}
        return decidebrief.compose(rec, flows.load_flow(self.flow), 'the run failed: boom')

    def brief(self):
        return blocks(self.compose()[0])

    def test_each_block_of_an_event_of_the_story(self):
        self.write(PLAN, TASKS)
        conductrec.update_story(self.flow, 'simple', stage='run', plan_file=PLAN,
                                run_session='s-run')
        found = self.brief()
        self.assertEqual(found['Ids'], 'session=s-run; story=simple')
        self.assertEqual(found['Flow task'], 'Add caching (plan: Plan: Catalog)')
        self.assertNotIn('Story section', found)
        self.assertEqual(found['Stage'], 'flow stage run, step story, story simple stage run')
        self.assertEqual(found['Done'], 'stories simple running; plan of story simple: '
                                        '1 of 3 tasks done, 2 open')
        self.assertEqual(self.compose(), self.compose())

    def test_a_story_with_no_plan_yet(self):
        conductrec.update_story(self.flow, 'simple', stage='plan')
        found = self.brief()
        self.assertEqual((found['Flow task'], found['Done']),
                         ('Add caching', 'stories simple planning'))

    def test_the_plan_is_found_in_the_run_worktree_and_in_completed(self):
        self.write(PLAN, TASKS)  # the checkout keeps a copy with no new tick
        wt = Path(self.tmp.name) / 'run-wt'
        self.edit(run={'path': str(wt), 'branch': 'b', 'base': 'master'})
        conductrec.update_story(self.flow, 'simple', stage='run', plan_file=PLAN,
                                run_session='s-run')
        ticked = TASKS.replace('- [ ] d', '- [x] d')
        for rel in ('docs/plans/completed/20261210-story.md', PLAN):
            with self.subTest(rel=rel):
                (wt / rel).parent.mkdir(parents=True, exist_ok=True)
                (wt / rel).write_text(ticked, encoding='utf-8')
                self.assertIn('2 of 3 tasks done, 1 open', self.brief()['Done'])
                ticked = ticked.replace('# Plan: Catalog', '# Plan: Newer')
        self.assertIn('(plan: Plan: Newer)', self.brief()['Flow task'])

    def test_the_saved_title_stands_in_for_a_gone_plan(self):
        conductrec.update_story(self.flow, 'simple', stage='publish', plan_file=PLAN,
                                title='Cache the catalog')
        self.assertEqual(self.brief()['Flow task'], 'Add caching (plan: Cache the catalog)')

    def test_a_long_task_keeps_the_title(self):
        self.edit(task='t' * 5000)
        conductrec.update_story(self.flow, 'simple', stage='run', title='Cache ' + 'x' * 500)
        found = self.brief()['Flow task']
        self.assertEqual(len(found), decidebrief.STORY_CHARS)
        self.assertIn(f'{changes.CUT} (plan: Cache xxx', found)

    def test_a_secret_in_the_task_or_in_the_title_fails(self):
        for task, title in (('api_key = s3cret-value', 'Cache'),
                            ('Add caching', 'api_key: s3cret-value')):
            with self.subTest(task=task):
                self.edit(task=task)
                conductrec.update_story(self.flow, 'simple', stage='run', title=title)
                with self.assertRaises(decidebrief.BriefError):
                    self.compose()


class Changes(BriefCase):
    def asked(self, **kw):
        return self.brief(**kw)[changes.BLOCK]

    def test_the_changes_of_the_story_and_of_the_flow_newest_first(self):
        self.change('c1', '2', 'Add a column to the list')
        self.change('c2', None, 'Use UTF-8 everywhere', target='flow')
        self.change('c3', '2', 'Rename the button')
        self.assertEqual(self.asked(), '(c3) Rename the button (c2) Use UTF-8 everywhere '
                                       '(c1) Add a column to the list')

    def test_a_change_of_another_story_is_left_out(self):
        self.change('c1', '3', 'Only for story three')
        self.change('c2', '2', 'For story two')
        self.assertEqual(self.asked(), '(c2) For story two')

    def test_a_flow_event_takes_the_flow_changes_only(self):
        self.change('c1', '2', 'Only for story two')
        self.change('c2', None, 'For the whole flow', target='flow')
        self.assertEqual(self.asked(event='design-prompt', story=None, session='s', prompt='p'),
                         '(c2) For the whole flow')

    def test_a_flow_change_names_a_story_with_its_own_line(self):
        self.change('c1', None, 'For the whole flow', target='flow')
        changes._append(self.flow, 'c1', '2', 'flow', 'applied', task=2)
        self.assertEqual(self.asked(), '(c1) For the whole flow')
        self.assertEqual(self.asked(story='3'), '(c1) For the whole flow')

    def test_a_refused_change_is_left_out(self):
        self.change('c1', '2', 'Refused at once', state='refused')
        self.change('c2', '2', 'Kept')
        self.assertEqual(self.asked(), '(c2) Kept')

    def test_a_flow_change_that_the_story_refused_is_left_out(self):
        self.change('c1', None, 'For the flow', target='flow')
        changes._append(self.flow, 'c1', '2', 'flow', 'refused', reason='story-merged')
        self.assertEqual(self.asked(), 'none')
        self.assertEqual(self.asked(story='3'), '(c1) For the flow')

    def test_an_applied_change_stays(self):
        self.change('c1', '2', 'Add a column')
        changes._append(self.flow, 'c1', '2', 'story', 'applied', task=3)
        self.assertEqual(self.asked(), '(c1) Add a column')

    def test_the_block_is_cut_and_each_change_keeps_a_share(self):
        for n in range(1, 5):
            self.change(f'c{n}', '2', f'change {n} ' + 'a ' * 2000)
        found = self.asked()
        self.assertLessEqual(len(f'{changes.BLOCK}: {found}'), decidebrief.CHANGES_CHARS)
        for n in range(1, 5):
            self.assertIn(f'(c{n}) change {n}', found)
        self.assertLess(found.index('(c4)'), found.index('(c1)'))

    def test_the_text_of_a_change_is_one_line(self):
        self.change('c1', '2', 'first line\nsecond line')
        self.assertEqual(self.asked(), '(c1) first line second line')


class Secrets(BriefCase):
    KNOWN = 'sk-user-classifier-key'

    def test_a_secret_line_in_the_event_text_fails_with_the_class_secret(self):
        for text in ('the run failed\napi_key = abcdef123456\nmore', 'x --api-key abcdef123456'):
            with self.subTest(text=text), self.assertRaises(decidebrief.BriefError) as ctx:
                self.compose(text)
            self.assertEqual(ctx.exception.fail, 'secret')

    def test_a_secret_line_in_the_flow_task_fails(self):
        # the brief shows the task in one line, so the check reads the raw lines of the task
        self.edit(task='plan it\napi_key = abcdef123456')
        with self.assertRaises(decidebrief.BriefError) as ctx:
            self.compose(story=None)
        self.assertEqual(ctx.exception.fail, 'secret')

    def test_a_masked_value_is_no_secret(self):
        self.compose('api_key = <set>')

    def test_a_known_secret_value_in_the_event_text(self):
        with mock.patch.object(decidejob, 'known_secrets', return_value=[self.KNOWN]), \
                self.assertRaises(decidebrief.BriefError) as ctx:
            self.compose(f'the log has {self.KNOWN} in it')
        self.assertEqual(ctx.exception.fail, 'secret')

    def test_a_known_secret_value_in_a_change(self):
        self.change('c1', '2', f'Use the key {self.KNOWN}')
        with mock.patch.object(decidejob, 'known_secrets', return_value=[self.KNOWN]), \
                self.assertRaises(decidebrief.BriefError):
            self.compose()

    def test_a_known_secret_value_in_the_story_text(self):
        self.epic.write_text(COMPLETE.replace('Digest setups', f'Setups {self.KNOWN}'),
                             encoding='utf-8')
        with mock.patch.object(decidejob, 'known_secrets', return_value=[self.KNOWN]), \
                self.assertRaises(decidebrief.BriefError):
            self.compose()

    def test_known_secrets_of_the_folder_and_of_the_repository_are_both_read(self):
        asked = []
        with mock.patch.object(decidejob, 'known_secrets',
                               side_effect=lambda repo: asked.append(repo) or []):
            self.compose()
        self.assertEqual(asked, [str(self.repo), str(self.repo)])

    def test_the_error_names_no_text(self):
        with self.assertRaises(decidebrief.BriefError) as ctx:
            self.compose('password: hunter2hunter2')
        self.assertEqual(str(ctx.exception), 'secret')
        self.assertNotIn('hunter2', repr(ctx.exception))


if __name__ == '__main__':
    unittest.main()
