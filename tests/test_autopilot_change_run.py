"""Story 13: the change requests of a running run and of a plan that is ready (`changerun`), and
the resume of the run (`changeresume`).

Each class works over the fixture of test_autopilot_change_apply: a complex flow after `design
start` and a conductor object of this process. No supervisor, no runner and no model starts. The
run session is a folder that the test edits as the supervisor does, and the decision model is the
fake launch of test_autopilot_decision: the test edits the plan and writes `result.json`. The
worktree of each story is a real `git worktree` of the temporary repository. `control.stop_session`
is real for a stop after the task: it writes one message into the inbox. `control.resume_session` is
real too, with its journal. Only its launch is a fake (`RunCase.runner`): it writes the session
folder and notes the first open task of the plan, where a runner goes on. `Scenario` is the scenario
of "Done when" of Story 13 from the commands of the user to the update lines. A test with a real
conductor process is in test_autopilot_conductor_kill.
"""
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
from autopilot_driver import (  # noqa: E402
    changecheck, changerun, changes, common, conductrec, control, decide, flows, plancheck, questions,
    sessions, supervisor)
import test_autopilot_change_apply as apply_tests  # noqa: E402  (no test runs twice)
from test_autopilot_conductor_prompt import Killed  # noqa: E402
from test_autopilot_conductor_story import PLAN_REL  # noqa: E402
from test_autopilot_decision import died  # noqa: E402
from test_autopilot_flows import git  # noqa: E402

STOP_SESSION = control.stop_session  # the fixture replaces it with a fake

OPEN = '''# Plan: Catalog

## Overview
The catalog.

### Task 1: one

- [ ] a
- [ ] run the tests

### Task 2: two

- [ ] b
- [ ] run the tests

## Notes
- [ ] a person looks at it
'''
DONE = OPEN.replace('- [ ] a\n- [ ] run the tests', '- [x] a\n- [x] run the tests')
NEW_TASK = '### Task 2: a column\n\n- [ ] add the column\n- [ ] run the tests\n\n'
REVISED = DONE.replace('### Task 2: two\n', NEW_TASK + '### Task 3: two\n')
FILTER = REVISED.replace('- [ ] b\n', '- [ ] b with a filter\n')  # a second change, in Task 3
CHANGE = 'Add a column to the list'  # the text of RouteCase.add


class RunCase(apply_tests.RouteCase):
    """Story 1 with a real worktree; the decision model and the runner are written by hand."""

    def setUp(self):
        super().setUp()
        # Git on Windows can write CRLF (core.autocrlf) when it brings a file back
        git(self.repo, 'config', 'core.autocrlf', 'false')
        conductrec.update(self.flow, step='stories')
        self.resumed, self.failures = [], []  # the resumed runs; the next launches that fail
        patcher = mock.patch.object(sessions, 'launch_reserved', self.launch_reserved)
        patcher.start()
        self.addCleanup(patcher.stop)

    def launch_reserved(self, sid, kind, *args, **kwargs):
        """The launch of a resumed run, or of a decision model (the fake of the fixture)."""
        return (self.runner if kind == 'run' else self.launch)(sid, kind, *args, **kwargs)

    def runner(self, sid, kind, target, cli_args, max_restarts, flow=None, extra=None,
               prompt=None):
        """A resumed run starts with the same command: it goes on at the first open task."""
        if self.failures:
            raise self.failures.pop(0)()
        source = self.meta(extra['restore_from'])
        todo = [task for task, ticked, _ in plancheck.plan_boxes(
            (Path.cwd() / target).read_text(encoding='utf-8')) if task and not ticked]
        self.resumed.append({'sid': sid, 'target': target, 'cwd': os.getcwd(), 'flow': flow,
                             'step': extra['step'], 'from': extra['restore_from'],
                             'task': todo[0] if todo else None})
        shutil.rmtree(self.folder(sid), ignore_errors=True)  # as launch_session does
        self.session(sid, kind, extra['step'], os.getcwd(), target=target, argv=source['argv'],
                     restore_from=extra['restore_from'],
                     **{key: extra[key] for key in ('restart_by',) if key in extra})
        return {'session': sid}

    # the story ----------------------------------------------------------------------------------

    @property
    def wt(self):
        return self.worktree('1')

    @property
    def plan(self):
        return self.wt / PLAN_REL

    def write_plan(self, text):
        self.plan.write_bytes(text.encode('utf-8'))

    def text(self):
        return self.plan.read_bytes().decode('utf-8')

    def running(self, text=DONE):
        """The run of story 1, at work after the commit of its first task; its session id."""
        self.to_run('1')
        self.write_plan(text)
        git(self.wt, 'add', '-A')
        git(self.wt, 'commit', '-qm', 'feat: one')
        return self.story('1')['run_session']

    def start_by_hand(self):
        """A run session of story 1 that the conductor did not start (`AP run --step`)."""
        with decide.in_folder(self.wt):
            return self.fake_run(self.flow, '1', PLAN_REL)['session']

    def stops_after_task(self, name=None, **fields):
        """The supervisor takes the stop from the inbox, and the run stops after its task."""
        name = name or self.story('1')['run_session']
        self.take_inbox(name)
        self.end(name, status='stopped', stopped_after='Task 1/2', **fields)

    def inbox_of(self, name):
        folder = self.state / 'sessions' / name / 'inbox'
        return [common.read_json(p) for p in sorted(folder.glob('*.json'))]

    def take_inbox(self, name):
        """The real supervisor code takes the messages: the state and the line of its log."""
        sup = supervisor.Supervisor(self.state / 'sessions' / name)
        try:
            sup.process_inbox()
            sup.save()
        finally:
            sup.log.close()

    # the conductor ------------------------------------------------------------------------------

    def passes(self, count=1):
        for _ in range(count):
            self.assertIsNone(self.step())

    def entry(self, sid='1'):
        return conductrec.change(self.record(), sid)

    def line(self, cid, sid='1'):
        """The newest state of the change for the story: (state, task, reason class)."""
        found = changes.view(self.flow, cid)['stories'][sid]
        return found['state'], found['task'], found['reason']

    def revising(self, *texts):
        """A batch with one change for each text (default: one) whose run stopped after its task:
        the ids. The next pass starts the first decision."""
        self.running()
        ids = [changes.add(self.flow, '1', text)['id'] for text in texts or (CHANGE,)]
        self.passes()
        self.stops_after_task()
        self.passes()
        self.assertEqual(self.entry()['phase'], 'revising')
        return ids

    # the decision model -------------------------------------------------------------------------

    def committed(self, *texts):
        """A batch whose changes (default: one) are all in the plan of the stopped run: the ids.
        The next pass resumes the run."""
        ids = self.revising(*texts)
        self.passes()
        for text in (REVISED, FILTER)[:len(ids)]:
            self.model_ends('fixed', text)
            self.passes()
        self.assertEqual((self.entry()['phase'], self.entry()['done']), ('committed', ids))
        return ids

    def plan_decisions(self):
        """The record of each `plan-change` decision, oldest first."""
        root = decide.decisions_dir(self.flow)
        found = [common.read_json(d / 'decision.json') for d in root.iterdir()
                 if decide.ID_RE.fullmatch(d.name)] if root.is_dir() else []
        return sorted((rec for rec in found if rec['event'] == changerun.EVENT),
                      key=lambda rec: int(rec['id'][1:]))

    def job(self, number=-1):
        return Path(self.plan_decisions()[number]['job']).read_text(encoding='utf-8')

    def model_ends(self, outcome='fixed', text=None, **result):
        """The model of the newest decision writes the plan text, then its result."""
        if text is not None:
            self.write_plan(text)
        rec = decide.view(self.plan_decisions()[-1])
        self.end_decision(rec, {'outcome': outcome, 'summary': 'the model ended', **result})
        return rec['ref']

    def end_decision(self, rec, result):
        sdir = self.folder(rec['session'])
        common.write_json(sdir / 'state.json',
                          dict(common.read_json(sdir / 'state.json'), status='done'))
        decide.result_file(self.flow, rec['id']).write_text(json.dumps(result), encoding='utf-8')

    def model_asks(self, *options):
        """The model adds a critical question and ends `asked`; the question."""
        ref = decide.view(self.plan_decisions()[-1])['ref']
        q = questions.add(self.flow, f'decision-{ref}', 'Which list gets the column?',
                          'the change names no list', 'recovery', options=list(options),
                          kind='choice', recommend=1)
        self.model_ends('asked', qid=q['qid'])
        return q

    # git ----------------------------------------------------------------------------------------

    def subjects(self):
        return git(self.wt, 'log', '--format=%s').splitlines()

    def message(self, cid, sid='1'):
        return f'docs(plan): apply change request {self.flow}.{cid} to story {sid}'

    def assert_refused(self, cid, reason, plan=DONE):
        """The change is refused once, the old plan is back and no commit has the change."""
        self.assertEqual(self.line(cid), ('refused', None, reason))
        self.assertEqual([line for line in self.lines() if line[0] == cid and line[2] == 'refused'],
                         [(cid, '1', 'refused', reason)])
        self.assertEqual(self.text(), plan)
        self.assertEqual(git(self.wt, 'diff', '--cached', '--name-only'), '')
        self.assertNotIn(self.message(cid), self.subjects())
        self.assertEqual(self.open_questions(), [])

    def open_questions(self):
        return [q for q in flows.flow_questions(self.flow) if flows.unanswered(q)]

    def why(self, cid):
        [entry] = self.flow_entries(kind='change', change=f'{self.flow}.{cid}')
        return entry['reason']

    def fake_open(self, flow, sid):
        made = super().fake_open(flow, sid)
        wt = Path(made['worktree'])
        if not (wt / '.git').exists():
            git(self.repo, 'worktree', 'add', '-q', '-b', f'story/{sid}', str(wt))
        return made

    def fake_stop(self, sdir, after_task=False, **kwargs):
        return STOP_SESSION(sdir, after_task=True, **kwargs) if after_task \
            else super().fake_stop(sdir, **kwargs)


class Revision(RunCase):
    """The second phase: one decision for each change, the check and the commit."""

    def test_a_heading_with_a_secret_is_in_no_log(self):
        old = DONE.replace('Task 1: one', 'Task 1: use api_key=abc123def')
        [cid] = self.revising()
        self.write_plan(old)
        git(self.wt, 'commit', '-qam', 'docs: a heading')
        self.passes()
        self.model_ends('fixed', DONE)
        self.passes()
        self.assert_refused(cid, 'lost-work', old)
        self.assertEqual(self.why(cid), changecheck.HIDDEN)
        self.assertNotIn('abc123def', (self.state / 'flows' / self.flow / 'decisions.jsonl')
                         .read_text(encoding='utf-8'))

    def work(self):
        return changerun.Work(self.flow, '1', str(self.wt), PLAN_REL, True)


class Questions(RunCase):
    """The model asks the user: the answer starts one more decision."""

    def asked(self, *options):
        [cid] = self.revising()
        self.passes()
        q = self.model_asks(*options or ('The source list', 'The user list'))
        self.passes(2)
        self.assertEqual(self.line(cid)[0], 'applying')  # it waits for the answer
        self.assertEqual(len(self.plan_decisions()), 1)
        return cid, q

    def test_the_answer_stays_when_the_second_decision_has_no_model(self):
        cid, q = self.asked()
        self.answer(q, 'The user list')
        with mock.patch.object(decide, 'first_start', side_effect=Killed), \
                self.assertRaises(Killed):
            self.step()
        self.passes(2)
        self.assertEqual([rec['problem'] for rec in self.plan_decisions()],
                         [None, 'interrupted', None])
        self.assertIn('The answer: The user list', self.job())
        self.assertEqual(self.line(cid)[0], 'applying')


class Resume(RunCase):
    """The last phases: the stopped run resumes once, and each change of its plan is applied."""

    # the same inputs ----------------------------------------------------------------------------

    # a resume that fails ------------------------------------------------------------------------

    def test_an_error_of_the_resume_with_a_secret_is_not_kept(self):
        [cid] = self.committed()
        old = self.entry()['session']
        self.failures.append(died('resume refused: its command: ralphex --api-key=abc123def'))
        out = io.StringIO()  # conductor.log
        with contextlib.redirect_stdout(out):
            self.passes()
        self.assertNotIn('abc123def', out.getvalue())
        self.assertEqual(self.line(cid), ('refused', None, 'resume-failed'))
        self.assertIn(f'AP resume {old} shows the error', self.why(cid))
        self.assertNotIn('abc123def', json.dumps(self.flow_entries()))


class PlanReady(RunCase):
    """A plan that is ready and no run: no stop, no resume, and the run starts after the batch."""

    def ready(self, story='1'):
        self.advance()  # the worktrees
        self.advance()  # the plan sessions
        self.end_plan('1')
        self.write_plan(OPEN)
        return self.add(story)

    def test_a_run_that_the_user_starts_by_hand_ends_the_batch(self):
        cid = self.ready()
        self.passes(2)
        run = self.start_by_hand()
        ticked = OPEN.replace('- [ ] a\n', '- [x] a\n')
        self.write_plan(ticked)
        self.passes()
        self.assertEqual((self.entry()['phase'], self.line(cid)[0]), (None, 'applying'))
        self.passes(2)
        self.assertEqual((self.entry()['phase'], self.entry()['session']), ('stopping', run))
        self.assertEqual((len(self.inbox_of(run)), self.text()), (1, ticked))


class Parts(RunCase):
    """The small helpers: the task number and the commit that exists already."""

    def test_a_reason_that_can_hold_a_secret_is_not_kept(self):
        self.running()
        for text, kept in (
                ('the hook failed', True), ('run --api-key=abc123def', False),
                ('finished tasks are gone or open again: Task 1: set API_KEY=abc123def', False),
                ('the hook failed\npassword: abc123def', False),
                ('x' * 5000 + ' api_key=abc123def', False)):  # behind the cut of the log
            with self.subTest(text=text[:60]):
                self.assertEqual(changecheck.safe_reason(text, str(self.wt)),
                                 text if kept else changecheck.HIDDEN)


if __name__ == '__main__':
    unittest.main()
