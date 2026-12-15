"""Story 13: the router of the change requests (`changeapply`).

`Target` checks the pure function `target_of`. The other classes start no process: they call
`changeapply.route`, `conductstory.advance` and `Conductor.step` in this process over the fixture of
test_autopilot_conductor_story: a complex flow after `design start` with the stories 1, 2 (it needs
1) and 3, and fake starts of their stages. `StoryText` tests the path of a story that did not start
with the real `plancmd.start_plan`. `PlanSession` and `DesignSession` test the draft of a session
(a `Supervisor` object with a fake runner) with whole passes of the conductor. The paths of a ready
plan and of a running run are mocks here: only the choice of the path and the refusals are tested
(test_autopilot_change_run tests the batch of `changerun`).
"""
from pathlib import Path
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
from autopilot_driver import (  # noqa: E402
    changes, common, conductprompt, conductrec, flows, plancmd, questions, supervisor, timing)
from autopilot_driver.changeapply import REFUSED, Session, simple_target, target_of  # noqa: E402
import test_autopilot_conductor_story as story_tests  # noqa: E402  (no test runs twice)
from test_autopilot_conductor_prompt import SID, FakeProc, Killed  # noqa: E402

START_PLAN = plancmd.start_plan  # the fixture replaces it with a fake


class Target(unittest.TestCase):
    """target_of: the path of one story from plain facts."""

    def check(self, path, *cases, reason=None):
        for case in cases:
            with self.subTest(case=case):
                self.assertEqual(target_of(*case), (path, reason))

    def test_a_merged_or_merging_story_is_refused(self):
        self.check(REFUSED, ('active', 'done', 'ended'), ('active', 'done', 'ran'),
                   ('active', 'done', None), reason='story-merged')
        self.check(REFUSED, ('active', 'merging', 'ran'), ('active', 'merging', 'run'),
                   reason='run-finished')


class SimpleTarget(unittest.TestCase):
    """simple_target: the path of the one story of a simple flow."""

    def check(self, path, *cases, reason=None, given=False):
        for case in cases:
            with self.subTest(case=case):
                self.assertEqual(simple_target(*case, given=given), (path, reason))

    def test_the_end_of_the_flow_refuses(self):
        self.check(REFUSED, ('done', 'done', 'publish'), ('done', 'done', None),
                   reason='story-merged')
        self.check(REFUSED, ('stopping', 'queued', None), ('stopping', 'planning', 'decide'),
                   ('stopping', 'running', 'run', Session('running')), reason='flow-stopping')
        self.check(REFUSED, ('active', 'running', 'publish'),
                   ('active', 'running', 'run', Session('done')), reason='run-finished')
        self.check(REFUSED, ('stopped', 'running', 'run', Session('running')), reason='flow-stopping')


class RouteCase(story_tests.StoryCase):
    """The three stories, driver_steps on, and the changes of a user."""

    def setUp(self):
        super().setUp()
        key = mock.patch.object(timing, 'driver_steps', return_value=True)
        key.start()
        self.addCleanup(key.stop)

    def add(self, story=None):
        return changes.add(self.flow, story, 'Add a column to the list')['id']

    def lines(self):
        """(id, story, state, reason class) of each line but the first one of a change."""
        return [(line['id'], line['story'], line['state'], line['reason'])
                for line in changes.lines(self.flow) if 'text' not in line]

    def log(self):
        return [(e['change'], e['story']) for e in self.flow_entries(kind='change')]

    def prompt(self, name, **waiting):
        self.end(name, status='waiting')
        sdir = self.state / 'sessions' / name
        st = common.read_json(sdir / 'state.json')
        st['waiting'] = {'id': 7, 'kind': 'choice', 'question': 'Which one?',
                         'options': ['a', 'b'], **waiting}
        common.write_json(sdir / 'state.json', st)


class DraftTests:
    """The draft of a session gets the open changes as `revise` feedback, in place of the question
    to the user. The tests of both kinds of session; a class sets `sup`, `name` and `STORY`."""

    STORY = None     # the story of the changes and of their lines (None: the flow)
    QUESTION = None  # the queue question of the draft

    def ask(self, prompt):
        self.sup.handle_prompt(dict(prompt))
        return self.waiting()

    def waiting(self):
        return common.read_json(self.sup.sdir / 'state.json').get('waiting')

    def draft(self, text='# Draft'):
        """The runner shows a draft with this text."""
        (self.sup.sdir / 'draft.md').write_text(text, encoding='utf-8')
        return self.ask({'kind': 'draft', 'question': 'Accept this draft?',
                         'actions': ['accept', 'revise', 'edited', 'reject'],
                         'draft_file': str(self.sup.sdir / 'draft.md'), 'problems_file': None})

    def sends(self):
        found = [common.read_json(p) for p in sorted((self.sup.sdir / 'inbox').glob('*.json'))]
        return [m for m in found if 'send' in m]

    def got(self):
        """Each text that the runner got."""
        return [call[0][0].decode() for call in self.sup.proc.stdin.write.call_args_list]

    def passes(self, count=1):
        for _ in range(count):
            self.assertIsNone(self.step())

    def drafts(self):
        return [q for q in flows.flow_questions(self.flow) if q['kind'] == 'draft']

    def change_lines(self):
        return [(line['id'], line['story'], line['state'], line['task'])
                for line in changes.lines(self.flow) if 'text' not in line]

    def new(self, text='Add a column to the list'):
        return changes.add(self.flow, self.STORY, text)['id']

    def applied(self, *ids):
        return [(cid, self.STORY, 'applied', None) for cid in ids]

    def feedback(self, *ids, text='Add a column to the list'):
        return '2\nChanges asked by the user: ' + ' '.join(f'({c}) {text}' for c in ids) + '\n'

    def test_a_kill_after_the_post_gives_no_second_answer(self):
        cid = self.new()
        self.draft()
        with mock.patch.object(conductprompt, 'remember', side_effect=Killed), \
                self.assertRaises(Killed):
            self.step()
        self.passes(2)
        self.assertEqual(len(self.sends()), 1)
        self.sup.process_inbox()
        with mock.patch.object(changes, 'mark', side_effect=Killed), self.assertRaises(Killed):
            self.step()
        self.assertEqual(self.change_lines(), [])
        self.draft('# Draft 2')  # it comes before the restart: the receipt proves the first answer
        self.passes(2)
        self.assertEqual((self.got(), self.sends()), ([self.feedback(cid)], []))
        self.assertEqual(self.change_lines(), self.applied(cid))
        self.assertEqual(len(self.drafts()), 1)


class DesignSession(DraftTests, story_tests.conductor_tests.ConductCase):
    """The design session of the flow: the stories do not exist yet."""

    QUESTION, name = 'Accept the epic draft?', SID

    def setUp(self):
        super().setUp()
        key = mock.patch.object(timing, 'driver_steps', return_value=True)
        key.start()
        self.addCleanup(key.stop)

    def new_design(self):
        """The design session ends with no file, and the user starts the design again."""
        self.finish(result=False)
        self.passes()
        [q] = self.driver_asks()
        questions.answer(q['qid'], choice=q['options'].index('Start the design again') + 1)

    def test_a_new_design_session_gets_the_changes_of_the_old_one(self):
        cid = self.new()
        self.draft()
        self.passes()
        self.sup.process_inbox()
        self.passes()
        self.assertEqual(self.change_lines(), self.applied(cid))
        self.new_design()
        edit = conductrec.edit
        with mock.patch.object(conductrec, 'edit', side_effect=Killed), \
                self.assertRaises(Killed):
            self.step()
        self.assertIs(conductrec.edit, edit)
        self.passes()  # a kill between the two writes opens it once
        self.assertEqual(self.change_lines(), [*self.applied(cid), (cid, None, 'recorded', None)])
        self.name = '20261210-110000-plan-e2e2'
        self.creates.append(self.name)
        self.passes(2)
        self.assertEqual(self.change_lines()[2:], [])  # the receipt of the old one does not count
        self.sup = supervisor.Supervisor(self.state / 'sessions' / self.name)
        self.addCleanup(self.sup.log.close)
        self.sup.proc = FakeProc()
        self.draft()
        self.passes()
        self.sup.process_inbox()
        self.passes()
        self.assertEqual((self.got(), self.change_lines()[2:]),
                         ([self.feedback(cid)], self.applied(cid)))


if __name__ == '__main__':
    unittest.main()
