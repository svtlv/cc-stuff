"""Story 9: the brief that routes the start of a decision model (`decidebrief`).

Every test uses its own temporary repository, worktree and state folder (`FlowRepo`). No test
starts a model, a process or agrouter: `compose` only reads the flow, the epic, the plan and the
change requests, and builds one text.
"""
from pathlib import Path
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)
from autopilot_driver import (  # noqa: E402
    changes, common, conductrec, decidebrief, decidejob, designstart, flows)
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
    def test_a_secret_free_brief_holds_no_time_and_is_the_same_twice(self):
        first, second = self.compose(), self.compose()
        self.assertEqual(first, second)
        self.assertNotEqual(first[1], self.compose('another text')[1])
        self.assertNotEqual(first[1], self.compose(story='3')[1])
        self.change('c1', '2', 'Add a column')
        self.assertNotEqual(first[1], self.compose()[1])  # a new change gives a new sha


class StorySection(BriefCase):
    def story(self, **kw):
        return self.brief(**kw)['Story section']

    def test_a_saved_copy_with_no_such_story_gives_the_fixed_line(self):
        self.epic.unlink()
        (common.flow_dir(self.flow) / designstart.ACCEPTED).write_text(COMPLETE,
                                                                       encoding='utf-8')
        self.assertEqual(self.story(story='99'), decidebrief.NO_TEXT)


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

    def test_a_secret_in_the_task_or_in_the_title_fails(self):
        for task, title in (('api_key = s3cret-value', 'Cache'),
                            ('Add caching', 'api_key: s3cret-value')):
            with self.subTest(task=task):
                self.edit(task=task)
                conductrec.update_story(self.flow, 'simple', stage='run', title=title)
                with self.assertRaises(decidebrief.BriefError):
                    self.compose()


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
