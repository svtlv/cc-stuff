"""conductfail: the failed runs of the story stages (Story 11).

The classes start no process. They call `conductstory.advance` in this process over the fixture of
test_autopilot_conductor_story: a complex flow after `design start`, fake starts of the story
stages, and the fake decision launch with a fake `claude` on the program lookup (the test writes
the end and the result.json of each decision model by hand). `wake.deliver` refuses each call.
"""
import json
from pathlib import Path
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)
from autopilot_driver import (  # noqa: E402
    common, conductfail, conductrec, conductstory, decide, decidejob, flows, questions,
    simplestory)
import test_autopilot_conductor_story as story_tests  # noqa: E402  (no test runs twice)

REVIEW_LIMIT = {'status': 'failed', 'phase': 'external review',
                'limit': {'handled_by': 'agent', 'tool': 'codex', 'resets': 'Jan 2, 09:00'}}


class FailCase(story_tests.StoryCase):
    """A story whose run ended failed, and the fake decision model."""

    def fail_run(self, sid='1', **fields):
        """Advance story sid to its run, then the run ends failed."""
        run = self.to_run(sid)
        fields = fields or {'status': 'failed'}
        self.end(run, **dict(fields, last_error='the runner exited with code 1'))
        return run

    def entry(self, session, sid='1'):
        return conductfail.entry_of(self.story(sid), session)

    def refs(self, session, sid='1'):
        return self.entry(session, sid)['refs']

    def run_failed(self):
        root = decide.decisions_dir(self.flow)
        found = [common.read_json(d / 'decision.json') for d in sorted(root.iterdir())
                 if decide.ID_RE.fullmatch(d.name)] if root.is_dir() else []
        return [rec for rec in found if rec.get('event') == conductfail.EVENT]

    def model_ends(self, ref, result):
        """The decision model of ref ends with result (its result.json)."""
        view = self.decision(ref)
        sdir = self.folder(view['session'])
        common.write_json(sdir / 'state.json',
                          dict(common.read_json(sdir / 'state.json'), status='done'))
        decide.result_file(self.flow, view['id']).write_text(json.dumps(result),
                                                             encoding='utf-8')

    def model_asks(self, ref, options=('Resume after the reset', 'Stop the story')):
        """The model adds a critical question with a recommendation and ends `asked`."""
        q = questions.add(self.flow, f'decision-{ref}', 'Resume the run of story 1 at the reset?',
                          'the reset is far away', 'recovery', options=list(options),
                          kind='choice', recommend=1)
        self.model_ends(ref, {'outcome': 'asked', 'qid': q['qid'], 'summary': 'ask the user'})
        return q

    def model_gives_up(self, ref):
        """Each start of the decision ends `gave-up`: decide retries once, then it settles with
        its driver question."""
        for _ in range(decidejob.MAX_STARTS):
            if self.decision(ref)['state'] == 'settled':
                break
            self.model_ends(ref, {'outcome': 'gave-up', 'summary': 'no fix found'})
            decide.advance(ref)
        view = self.decision(ref)
        self.assertEqual((view['state'], view['outcome']), ('settled', 'gave-up'))
        return view['driver_question']

    def choose(self, qid, option):
        q = next(q for q in flows.flow_questions(self.flow) if q['qid'] == qid)
        questions.answer(qid, choice=q['options'].index(option) + 1)


class Decisions(FailCase):
    """A failed run gets one `run-failed` decision; its outcome decides what comes next."""

    def test_a_new_run_of_the_story_is_followed_too(self):
        run = self.fail_run()
        new = self.session(self.new_id('run', '1'), 'run', '1', self.worktree('1'))
        self.advance()
        self.assertEqual(self.story('1')['run_session'], new)
        self.assertEqual(self.run_failed(), [])


class SimpleFlow(FailCase):
    """Story 15: the failed run of a SIMPLE flow, whose sessions have no `step`."""

    SID = simplestory.SIMPLE_ID

    def setUp(self):
        super().setUp()
        with flows.edit_flow(self.flow) as info:
            info.update(kind='simple', steps={}, design=None)
        self.run_id = self.session(self.new_id('run', None), 'run', None, self.repo)
        conductrec.update_story(self.flow, self.SID, stage='run', run_session=self.run_id)

    def handle(self):
        """`conductfail.handle` for the failed run, as a stage of the flow calls it."""
        def refuse(*args):
            raise AssertionError(f'no question and no new run: {args}')
        return conductfail.handle(self.conductor, self.SID, self.story(self.SID), self.run_id,
                                  conductstory.state_of(self.run_id), refuse, refuse)

    def test_a_failed_run_gets_one_decision_and_its_resume_is_found(self):
        self.end(self.run_id, status='failed', last_error='the runner exited with code 1')
        self.session(self.new_id('run', '1'), 'run', '1', self.repo)  # a run of another kind
        self.assertIsNone(conductfail.newer_run(self.flow, self.SID, self.run_id))
        self.assertIsNone(self.handle())
        self.assertIsNone(self.handle())
        [ref] = self.refs(self.run_id, self.SID)
        rec = self.decision(ref)
        self.assertEqual((rec['event'], rec['subject'], rec['folder']), (
            conductfail.EVENT, {'story': self.SID, 'session': self.run_id},
            str(self.repo.resolve())))
        self.assertEqual(len(self.run_failed()), 1)
        new = self.resume(self.run_id, 'run')  # the model ran AP resume
        self.assertEqual(conductfail.newer_run(self.flow, self.SID, self.run_id), new)
        self.model_ends(ref, {'outcome': 'fixed', 'summary': 'resumed the run'})
        self.assertIsNone(self.handle())
        self.assertEqual((self.decision(ref)['state'], self.decision(ref)['outcome']),
                         ('settled', 'fixed'))


class Asked(FailCase):
    """`asked`: the queue question waits; its answer starts one follow-up decision."""

    def asked(self):
        """The decision of the failed run asks the user; the conductor sees its outcome."""
        run = self.fail_run()
        self.advance()
        [ref] = self.refs(run)
        q = self.model_asks(ref)
        self.advance()
        self.assertEqual(self.decision(ref)['outcome'], 'asked')
        return run, ref, q

    def test_a_kill_before_the_record_write_finds_the_follow_up(self):
        run, ref, q = self.asked()
        self.choose(q['qid'], 'Resume after the reset')
        real = conductfail.save
        with mock.patch.object(conductfail, 'save', side_effect=story_tests.Killed('save')):
            with self.assertRaises(story_tests.Killed):
                self.advance()
        with mock.patch.object(conductfail, 'save', real):
            self.advance()
        self.assertEqual((len(self.refs(run)), len(self.run_failed())), (2, 2))


class LimitRule(FailCase):
    """A long limit in the external review: `rule: skip-review` starts the run again with no
    external review; with no rule, or for a limit of another kind, `run-failed`."""

    def rule(self, text='rule: skip-review'):
        common.log_decision(common.flow_dir(self.flow), kind='decision', by='user', text=text)

    def test_a_failed_restart_gives_the_run_start_question(self):
        self.fail_run(**REVIEW_LIMIT)
        self.rule()

        def refuse(*args, **kwargs):
            common.die('the setup gate refuses the run')
        with mock.patch.object(story_tests.runcmd, 'start_run', refuse), \
                story_tests.contextlib.redirect_stdout(story_tests.io.StringIO()):
            self.advance()
        [q] = self.story_asks()
        self.assertIn('could not start the run of story 1', q['question'])
        self.assertIsNone(self.story('1')['limit_rule'])


if __name__ == '__main__':
    unittest.main()
