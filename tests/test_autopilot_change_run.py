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
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
from autopilot_driver import (  # noqa: E402
    changeapply, changecheck, changeresume, changerun, changes, cli, common, conductor,
    conductprompt, conductrec, conductstory, control, decide, decidejob, designmove, flowcmd, flows,
    flowtext, flowwatch, journal, plancheck, plancmd, questions, recover, sessions, supervisor, timing,
    uncommitted, wake)
import test_autopilot_change_apply as apply_tests  # noqa: E402  (no test runs twice)
from test_autopilot_conductor_prompt import CHOICE, FakeProc, Killed  # noqa: E402
from test_autopilot_conductor_story import PLAN_REL  # noqa: E402
from test_autopilot_decision import died  # noqa: E402
from test_autopilot_flows import git  # noqa: E402
from test_autopilot_guard import own_sleep  # noqa: E402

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
NOTE = DONE.replace('- [ ] b\n', '- [ ] b\n\nNote: covers change request c1\n')
BROKEN = DONE.replace('### Task 2: two\n\n- [ ] b\n- [ ] run the tests\n', '### Task 2: two\n\n')
CHANGE = 'Add a column to the list'  # the text of RouteCase.add


def stop_at(point):
    """common.crash_point that stops the conductor at point, as a kill does."""
    def crash(name):
        if name == point:
            raise Killed(point)
    return mock.patch.object(common, 'crash_point', crash)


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

    def edit_meta(self, name, **fields):
        common.write_json(self.folder(name) / 'session.json', dict(self.meta(name), **fields))

    def fake_open(self, flow, sid):
        made = super().fake_open(flow, sid)
        wt = Path(made['worktree'])
        if not (wt / '.git').exists():
            git(self.repo, 'worktree', 'add', '-q', '-b', f'story/{sid}', str(wt))
        return made

    def fake_stop(self, sdir, after_task=False, **kwargs):
        return STOP_SESSION(sdir, after_task=True, **kwargs) if after_task \
            else super().fake_stop(sdir, **kwargs)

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

    def user_stop(self, name):
        """`AP stop` of a run that is stopped already. No process of this test has its pid."""
        sdir = self.folder(name)
        common.write_json(sdir / 'state.json', dict(common.read_json(sdir / 'state.json'), pid=None))
        STOP_SESSION(sdir, reason='not now')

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

    def model_gives_up(self, text=None):
        """Each start of the newest decision ends `gave-up`; the passes of the conductor."""
        for _ in range(decidejob.MAX_STARTS):
            self.model_ends('gave-up', text)
            self.passes()

    def model_asks(self, *options):
        """The model adds a critical question and ends `asked`; the question."""
        ref = decide.view(self.plan_decisions()[-1])['ref']
        q = questions.add(self.flow, f'decision-{ref}', 'Which list gets the column?',
                          'the change names no list', 'recovery', options=list(options),
                          kind='choice', recommend=1)
        self.model_ends('asked', qid=q['qid'])
        return q

    @contextlib.contextmanager
    def killed_after_start(self):
        """A kill right after the start of a decision, before its ref is in the record."""
        real = changerun.start

        def start(*args, **kwargs):
            real(*args, **kwargs)
            raise Killed
        with mock.patch.object(changerun, 'start', start), self.assertRaises(Killed):
            yield

    # git ----------------------------------------------------------------------------------------

    def subjects(self):
        return git(self.wt, 'log', '--format=%s').splitlines()

    def change_commits(self):
        return [s for s in self.subjects() if s.startswith('docs(plan): apply change request')]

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


class Stop(RunCase):
    """The first phase: the run stops after its task, once, and the batch owns the story."""

    def test_a_running_run_gets_one_stop_after_its_task(self):
        run = self.running()
        one, two = self.add('1'), self.add('1')
        self.passes()
        entry = self.entry()
        self.assertEqual((entry['phase'], entry['session'], entry['batch'], entry['done']),
                         ('stopping', run, [one, two], []))
        [message] = self.inbox_of(run)
        self.assertEqual(message, {'stop_after_task': True, 'by': 'autopilot', 'reason':
                                   f'the run stops for the change requests {one}, {two}'})
        self.assertEqual((self.line(one), self.line(two)), (('applying', None, None),) * 2)
        self.passes(2)  # the message waits in the inbox
        self.assertEqual(len(self.inbox_of(run)), 1)
        self.take_inbox(run)
        self.passes(2)  # the run goes on to the end of its task
        self.assertEqual((self.inbox_of(run), self.entry()['phase']), ([], 'stopping'))
        self.assertEqual(self.plan_decisions(), [])
        self.stops_after_task(run)
        self.passes()
        self.assertEqual(self.entry()['phase'], 'revising')
        self.passes(2)
        self.assertEqual((self.story_asks(), self.story('1')['ask']), ([], None))
        self.assertEqual(self.lines(), [(one, '1', 'applying', None), (two, '1', 'applying', None)])

    def test_a_kill_before_the_stop_sends_it_in_the_next_pass(self):
        run = self.running()
        self.add('1')
        with mock.patch.object(changerun, 'send_stop', side_effect=Killed), \
                self.assertRaises(Killed):
            self.step()
        self.assertEqual((self.entry()['phase'], self.inbox_of(run)), ('stopping', []))
        self.passes(2)
        self.assertEqual(len(self.inbox_of(run)), 1)

    def test_a_stop_that_another_command_blocks_is_sent_later(self):
        run = self.running()
        self.add('1')
        with mock.patch.object(control, 'stop_session', side_effect=flows.FlowError('busy')):
            self.passes(2)
        self.assertEqual((self.entry()['phase'], self.inbox_of(run)), ('stopping', []))
        self.passes()
        self.assertEqual(len(self.inbox_of(run)), 1)

    def test_a_stop_that_the_user_cancelled_is_not_sent_again(self):
        run = self.running()
        cid = self.add('1')
        self.passes()
        self.take_inbox(run)
        STOP_SESSION(self.state / 'sessions' / run, cancel=True)
        self.take_inbox(run)
        self.passes(2)
        self.assertEqual(self.inbox_of(run), [])
        self.end(run)
        self.passes()
        self.assertEqual(self.line(cid), ('refused', None, 'run-finished'))

    def test_a_stop_of_the_user_starts_no_batch(self):
        run = self.running()
        for taken in (False, True):
            with self.subTest(taken=taken):
                if taken:
                    self.take_inbox(run)
                else:
                    STOP_SESSION(self.state / 'sessions' / run, after_task=True)
                    self.add('1')
                self.passes(2)
                self.assertEqual((self.entry()['phase'], self.lines()), (None, []))
        self.stops_after_task(run)
        self.passes()
        self.assertEqual(self.story('1')['ask']['why'], 'run-stopped')

    def test_a_run_that_the_user_stops_at_once_waits_for_the_user(self):
        run = self.running()
        cid = self.add('1')
        self.passes()
        self.end(run, status='stopped')  # `AP stop`: no `stopped_after`
        self.passes(2)
        self.assertEqual(self.entry()['phase'], None)
        self.assertEqual(self.story('1')['ask']['why'], 'run-stopped')
        self.assertEqual((self.line(cid)[0], self.plan_decisions()), ('applying', []))
        new = self.resume(run, 'run')
        self.passes(2)  # the question is moot, then the run gets a new stop
        self.assertEqual((self.entry()['phase'], self.entry()['session']), ('stopping', new))
        self.assertEqual(len(self.inbox_of(new)), 1)

    def test_a_stop_of_the_user_after_the_stop_of_the_batch_wins(self):
        run = self.running()
        cid = self.add('1')
        self.passes()
        STOP_SESSION(self.state / 'sessions' / run, after_task=True)
        self.stops_after_task(run)
        self.passes(2)
        self.assertEqual((self.entry()['phase'], self.line(cid)[0]), (None, 'applying'))
        self.assertEqual((self.story('1')['ask']['why'], self.plan_decisions()),
                         ('run-stopped', []))
        new = self.resume(run, 'run')
        self.passes(2)
        self.assertEqual((self.entry()['phase'], self.entry()['session']), ('stopping', new))

    def test_a_run_that_ends_first_refuses_the_changes(self):
        run = self.running()
        one, two = self.add('1'), self.add()
        self.passes()
        self.end(run)
        self.passes(2)
        for cid in (one, two):
            self.assertEqual(self.line(cid), ('refused', None, 'run-finished'))
        self.assertEqual((self.entry()['phase'], self.story('1')['stage']), (None, 'ran'))

    def test_a_run_that_fails_goes_to_its_decision_and_the_change_to_the_next_run(self):
        run = self.running()
        cid = self.add('1')
        self.passes()
        self.end(run, status='failed', last_error='the runner exited with code 1')
        self.passes(2)
        self.assertEqual(self.entry()['phase'], None)
        self.assertEqual(len(self.story('1')['failed'][run]['refs']), 1)  # `run-failed`
        self.assertEqual(self.line(cid)[0], 'applying')
        new = self.resume(run, 'run')
        self.passes(2)
        self.assertEqual((self.entry()['phase'], self.entry()['session']), ('stopping', new))

    def test_a_run_that_the_watchdog_resumed_gets_the_stop_too(self):
        run = self.running()
        self.add('1')
        self.passes()
        self.take_inbox(run)
        new = self.resume(run, 'run')
        self.passes(2)
        self.assertEqual((self.entry()['session'], len(self.inbox_of(new))), (new, 1))

    def test_a_prompt_of_the_runner_gets_its_queue_question(self):
        run = self.running()
        self.add('1')
        self.passes()
        self.prompt(run, **CHOICE)
        self.passes(2)
        [q] = [q for q in flows.flow_questions(self.flow) if q.get('session') == run]
        self.assertEqual((q['decision'], q['state']), ('runtime', 'open'))
        self.assertEqual(self.entry()['phase'], 'stopping')


class Revision(RunCase):
    """The second phase: one decision for each change, the check and the commit."""

    def test_a_new_task_is_checked_and_committed_with_only_the_plan(self):
        [cid] = self.revising()
        (self.wt / 'stray.txt').write_text('a file of the runner\n', encoding='utf-8')
        (self.wt / 'staged.txt').write_text('in the index\n', encoding='utf-8')
        git(self.wt, 'add', 'staged.txt')
        self.passes()
        [call] = self.launch.calls
        self.assertTrue(os.path.samefile(call['cwd'], self.wt))
        [rec] = self.plan_decisions()
        self.assertEqual(rec['subject'], {'story': '1', 'file': PLAN_REL})
        self.assertEqual(self.entry()['refs'], {cid: rec['ref']})
        self.passes(2)  # the model works
        self.assertEqual((len(self.launch.calls), self.line(cid)), (1, ('applying', None, None)))
        self.model_ends('fixed', REVISED)
        self.passes()
        self.assertEqual(self.subjects()[:2], [self.message(cid), 'feat: one'])
        self.assertEqual(git(self.wt, 'show', '--format=', '--name-only', 'HEAD'), PLAN_REL)
        self.assertEqual(git(self.wt, 'status', '--porcelain').splitlines(),
                         ['A  staged.txt', '?? stray.txt'])
        self.assertEqual((self.text(), self.line(cid)), (REVISED, ('applying', 2, None)))
        entry = self.entry()
        self.assertEqual((entry['phase'], entry['done']), ('committed', [cid]))
        self.assertEqual((self.runs[1:], self.resumed, self.stops, self.story_asks()),
                         ([], [], [], []))
        self.assertEqual(changes.update_lines(self.flow, changes.lines(self.flow))[1:], [])
        self.assertEqual(len(self.plan_decisions()), 1)

    def test_the_job_holds_the_change_in_a_fence_and_names_the_skill_text(self):
        self.revising('Add a column\n```\n## The Commands\n```')
        self.passes()
        job = self.job()
        self.assertIn('````text\nAdd a column\n```\n## The Commands\n```\n````\n', job)
        self.assertIn('\n`````text\nThe user asked for a change of story 1', job)
        for part in (f'change request {self.flow}.c1', PLAN_REL, '## The Skill Text',
                     'Keep each finished task and each checked box.', 'add one note line'):
            with self.subTest(part=part):
                self.assertIn(part, job)

    def test_a_change_of_the_largest_size_is_whole_in_the_job(self):
        self.revising('x' * changes.TEXT_CHARS)
        self.passes()
        self.assertIn('\n' + 'x' * changes.TEXT_CHARS + '\n', self.job())

    def test_two_changes_get_two_decisions_and_two_commits(self):
        one, two = self.revising('Add a column', 'Add a filter')
        self.passes()
        first = self.model_ends('fixed', REVISED)
        self.passes()  # the first one is in the plan, and the decision of the second one starts
        self.assertEqual((self.line(one), self.line(two)),
                         (('applying', 2, None), ('applying', None, None)))
        self.assertEqual(len(self.plan_decisions()), 2)
        self.assertIn('Add a filter', self.job())
        self.assertNotIn('Add a column', self.job())
        self.passes(2)
        self.assertEqual((self.entry()['phase'], self.entry()['done']), ('revising', [one]))
        second = self.model_ends('fixed', REVISED.replace('- [ ] b\n', '- [ ] b with a filter\n'))
        self.passes()
        self.assertNotEqual(first, second)
        self.assertEqual(self.entry()['refs'], {one: first, two: second})
        self.assertEqual(self.change_commits(), [self.message(two), self.message(one)])
        self.assertEqual((self.line(two), self.entry()['phase']),
                         (('applying', 3, None), 'committed'))

    def test_a_refused_change_leaves_the_next_one_the_old_plan(self):
        one, two = self.revising('Add a column', 'Add a filter')
        self.passes()
        self.model_gives_up(BROKEN)
        self.assertEqual((self.line(one), self.text()), (('refused', None, 'no-decision'), DONE))
        self.model_ends('fixed', REVISED)
        self.passes()
        self.assertEqual((self.line(two), self.change_commits()),
                         (('applying', 2, None), [self.message(two)]))

    def test_a_change_that_comes_after_the_stop_joins_the_batch(self):
        [one] = self.revising()
        self.passes()
        two = self.add('1')
        self.model_ends('fixed', REVISED)
        self.passes()
        self.assertEqual((self.entry()['batch'], self.entry()['phase']), ([one, two], 'revising'))
        self.assertEqual((self.line(two)[0], len(self.plan_decisions())), ('applying', 2))

    def test_gave_up_refuses_the_change_and_takes_its_driver_question_back(self):
        [cid] = self.revising()
        self.passes()
        self.model_gives_up(REVISED)  # it edited the plan before it gave up
        self.assert_refused(cid, 'no-decision')
        self.assertEqual(self.why(cid), f'decision {self.flow}.d1 gave up: gave-up')
        [q] = [q for q in flows.flow_questions(self.flow) if q.get('from') == decide.DRIVER]
        self.assertEqual(q['state'], 'cancelled')
        self.assertEqual(self.entry()['phase'], 'committed')  # the run goes on with the old plan

    def test_a_start_with_no_model_refuses_the_change(self):
        self.programs.clear()
        [cid] = self.revising()
        self.passes()
        self.assert_refused(cid, 'no-decision')
        self.assertIn('no-cli', self.why(cid))

    def test_a_finished_task_that_is_gone_or_open_again_is_lost_work(self):
        gone = DONE.replace('### Task 1: one\n\n- [x] a\n- [x] run the tests\n\n', '')
        for text in (gone, DONE.replace('- [x] a\n', '- [ ] a\n'),
                     DONE.replace('### Task 1: one', '### Task 1: first'),
                     REVISED.replace('- [x] a\n', '')):
            with self.subTest(text=text):
                self.assertNotEqual(text, DONE)
                self.assertEqual(changecheck.problem_of(DONE, text, None)[0], 'lost-work')
        [cid] = self.revising()
        self.passes()
        self.model_ends('fixed', gone)
        self.passes()
        self.assert_refused(cid, 'lost-work')
        self.assertIn('Task 1: one', self.why(cid))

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

    def test_a_checked_box_of_an_open_task_is_lost_work_too(self):
        half = DONE.replace('- [ ] b\n', '- [x] b\n')
        self.assertEqual(changecheck.problem_of(half, DONE, None)[0], 'lost-work')

    def test_a_task_that_only_one_runner_calls_finished_is_no_false_lost_work(self):
        # an older runner does not wait for an open box whose text shows a box: Task 2 is finished
        # for it, and for the current runner it is open
        old = DONE.replace('- [ ] b\n- [ ] run the tests\n',
                           '- [x] b\n- [ ] show `[ ]` in the list\n')
        new = old.replace('### Task 2: two\n', '### Task 2: two\n\n- [ ] a new step\n')
        self.assertEqual(next(plancheck.plan_boxes(old, True))[0], 'Task 1: one')
        self.write_and_check(old, new.replace('- [ ] a new step\n', '')
                             + '\n### Task 3: a column\n\n- [ ] add it\n- [ ] run the tests\n',
                             None)
        self.write_and_check(old, new, 'lost-work')  # the older runner did Task 2

    def write_and_check(self, old, new, reason):
        if not flows.load_flow(self.flow)['steps']['1'].get('worktree'):
            self.running()
        self.write_plan(new)
        work = changerun.Work(self.flow, '1', str(self.wt), PLAN_REL, True)
        self.assertEqual(changecheck.problem_of(old, new, work.path)[0], reason)

    def test_an_open_task_that_is_checked_with_no_note_is_lost_work(self):
        ticked = REVISED.replace('- [ ] b\n- [ ] run the tests', '- [x] b\n- [x] run the tests')
        note = DONE.replace('- [ ] b\n', 'Skipped: an old request, change request c0\n- [ ] b\n')
        for old, new in ((DONE, ticked), (DONE, DONE.replace('- [ ] b\n', '- [x] b\n')),
                         (note, note.replace('- [ ] b\n', '- [x] b\n'))):  # the note is older
            with self.subTest(new=new):
                self.assertEqual(changecheck.problem_of(old, new, None)[0], 'lost-work')
        [cid] = self.revising()
        self.passes()
        self.model_ends('fixed', ticked)
        self.passes()
        self.assert_refused(cid, 'lost-work')
        self.assertIn('`Skipped:` note', self.why(cid))

    def test_a_note_counts_only_for_its_own_task(self):
        ticked = DONE.replace('- [ ] b\n- [ ] run the tests\n', '- [x] b\n- [x] run the tests\n')
        note, three = 'Skipped: not wanted, change request c1\n', '\n### Task 3: c\n\n- [ ] c\n'
        both = DONE.replace('\n## Notes', three + '\n## Notes')
        skipped = both.replace('- [ ] b\n- [ ] run the tests\n',
                               f'- [x] b\n- [x] run the tests\n\n{note}')
        half = DONE.replace('- [ ] b\n', f'- [x] b\n\n{note}\n')
        for name, old, new, lost in (
                ('the notes of the plan', DONE, ticked + note, True),
                ('the overview', DONE, ticked.replace('The catalog.\n', note), True),
                ('a finished task', DONE, ticked.replace('- [x] a\n', f'- [x] a\n{note}'), True),
                ('one note, two tasks', both, skipped.replace('- [ ] c', '- [x] c'), True),
                ('its task', both, skipped, False),
                ('each task has the note', both,
                 skipped.replace('- [ ] c\n', f'- [x] c\n{note}'), False),
                ('an open task with a new title', half, half.replace('Task 2: two', 'Task 2: 2'),
                 False),
                ('its old note has a new title', half,
                 half.replace('Task 2: two', 'Task 2: 2')
                 .replace('- [ ] run the tests', '- [x] run all tests'), True)):
            with self.subTest(name):
                self.write_and_check(old, new, 'lost-work' if lost else None)

    def test_a_task_that_the_user_wants_no_more_is_skipped_with_a_note(self):
        [cid] = self.revising()
        self.passes()
        skipped = DONE.replace('- [ ] b\n- [ ] run the tests\n',
                               '- [x] b\n- [x] run the tests\n\nSkipped: not wanted, change '
                               'request c1\n')
        self.model_ends('fixed', skipped)
        self.passes(2)
        self.assertEqual((self.line(cid), self.change_commits()),
                         (('applied', 2, None), [self.message(cid)]))
        [run] = self.resumed  # no task is open: the runner goes on to its review
        self.assertIsNone(run['task'])

    def test_a_lost_copy_of_the_old_plan_brings_the_last_commit_back(self):
        [cid] = self.revising()
        self.passes()
        changerun.copy_of(self.work(), cid).unlink()
        self.model_ends('fixed', REVISED)
        self.passes()
        self.assert_refused(cid, 'lost-work')
        self.passes()
        [run] = self.resumed
        self.assertEqual(run['task'], 'Task 2: two')  # the refused change is in no run

    def test_a_lost_copy_after_the_commit_keeps_the_change(self):
        [cid] = self.revising()
        self.passes()
        self.model_ends('fixed', REVISED)
        with stop_at('change.committed'), self.assertRaises(Killed):
            self.step()
        changerun.copy_of(self.work(), cid).unlink()
        self.passes(2)
        self.assertEqual((self.line(cid), self.text()), (('applied', None, None), REVISED))

    def work(self):
        return changerun.Work(self.flow, '1', str(self.wt), PLAN_REL, True)

    def test_a_worktree_that_is_gone_refuses_the_change(self):
        [cid] = self.revising()
        with mock.patch.object(changerun, 'work_of', return_value=None):
            self.passes()
        self.assertEqual((self.line(cid), self.plan_decisions()),
                         (('refused', None, 'plan-check'), []))

    def test_a_commit_that_would_hold_more_than_the_plan_is_refused(self):
        [cid] = self.revising()
        self.passes()
        for paths in ((None, 'no git'), ([PLAN_REL, 'stray.txt'], '')):
            with self.subTest(paths=paths), self.assertRaises(flows.FlowError), \
                    mock.patch.object(changerun.worktree, 'staged_paths', return_value=paths):
                self.write_plan(REVISED)
                changerun.commit(self.work(), cid)
        self.model_ends('fixed', REVISED)
        with mock.patch.object(changerun.worktree, 'staged_paths', return_value=(None, 'no git')):
            self.passes()
        self.assert_refused(cid, 'uncommitted')

    def test_a_flow_that_stops_before_the_decision_starts_none(self):
        [cid] = self.revising()
        info = flows.load_flow(self.flow)  # the pass read an active flow
        self.edit_flow_json(self.flow, state='stopping')
        changeapply.route(self.conductor, self.record(), info)
        self.assertEqual((self.plan_decisions(), self.line(cid)[0]), ([], 'applying'))
        self.edit_flow_json(self.flow, state='active')
        with mock.patch.object(decide, 'start', return_value=None):  # it stops in the start
            self.passes()
        self.assertEqual((self.entry()['refs'], self.entry()['phase']), ({}, 'revising'))

    def test_a_plan_that_fails_its_check_is_refused(self):
        [cid] = self.revising()
        self.passes()
        self.model_ends('fixed', BROKEN)
        self.passes()
        self.assert_refused(cid, 'plan-check')

    def test_the_conductor_checks_the_plan_itself(self):
        [cid] = self.revising()
        self.passes()
        self.model_ends('fixed', REVISED)
        bad = {'verdict': 'redesign', 'problems': ['tasks without checkboxes never finish']}
        real, calls = plancheck.check_plan, []

        def check(path, *args):  # decidecheck asks first, then the conductor
            calls.append(path)
            return real(path, *args) if len(calls) == 1 else bad
        with mock.patch.object(plancheck, 'check_plan', check):
            self.passes()
        self.assert_refused(cid, 'plan-check')
        self.assertIn('never finish', self.why(cid))

    def test_a_change_that_needs_no_edit(self):
        [cid] = self.revising()
        self.passes()
        self.model_ends('fixed')
        self.passes()
        self.assert_refused(cid, 'no-edit')

    def test_only_new_line_ends_are_no_edit(self):
        crlf = DONE.replace('\n', '\r\n')
        self.assertEqual(changecheck.problem_of(DONE, crlf, None)[0], 'no-edit')

    def test_the_note_line_under_the_task_that_covers_the_change(self):
        [cid] = self.revising()
        self.passes()
        self.model_ends('fixed', NOTE)
        self.passes()
        self.assertEqual((self.line(cid), self.change_commits()),
                         (('applying', 2, None), [self.message(cid)]))

    def test_a_plan_that_the_model_removed_comes_back(self):
        [cid] = self.revising()
        self.passes()
        self.plan.unlink()
        self.model_ends('fixed')
        self.passes()
        self.assert_refused(cid, 'no-decision')

    def test_a_plan_that_is_gone_before_the_model_starts(self):
        [cid] = self.revising()
        self.plan.unlink()
        self.passes()
        self.assertEqual((self.line(cid), self.plan_decisions()),
                         (('refused', None, 'plan-check'), []))

    def test_ticked_work_with_no_commit_starts_no_model(self):
        [cid] = self.revising()
        ticked = DONE.replace('- [ ] b\n- [ ] run the tests', '- [x] b\n- [x] run the tests')
        self.write_plan(ticked)
        (self.wt / 'two.py').write_text('two = 2\n', encoding='utf-8')
        self.passes()
        self.assertEqual((self.line(cid), self.plan_decisions()),
                         (('refused', None, 'uncommitted'), []))
        self.assertEqual((self.text(), self.change_commits()), (ticked, []))  # nothing is hidden
        self.assertIn('Task 2: two', self.why(cid))

    def test_a_commit_that_git_refuses(self):
        [cid] = self.revising()
        self.passes()
        self.model_ends('fixed', REVISED)
        real = designmove.git

        def fail(folder, *argv, **kwargs):
            return (1, 'the hook failed\napi_key = abc123def') if argv[0] == 'commit' \
                else real(folder, *argv, **kwargs)
        with mock.patch.object(designmove, 'git', fail):
            self.passes()
        self.assert_refused(cid, 'uncommitted')
        self.assertEqual(self.why(cid), changecheck.HIDDEN)  # the output of the hook has a key

    def test_a_quiet_flow_starts_no_decision_and_puts_the_old_plan_back(self):
        [cid] = self.revising()
        self.passes()
        self.write_plan(BROKEN)  # a half edit of the model that `flow stop` ends
        self.edit_flow_json(self.flow, state='stopping')
        self.assertEqual(self.step()['conductor'], 'quiet')
        self.assert_refused(cid, 'flow-stopping')
        self.assertIsNone(self.entry()['phase'])

    def test_a_run_that_the_user_resumes_in_the_revision_keeps_its_work(self):
        one, two = self.revising('Add a column', 'Add a filter')
        self.passes()
        self.model_ends('fixed', REVISED)
        self.passes()  # change 1 is committed, and the model works on change 2
        self.assertEqual(self.line(one), ('applying', 2, None))
        new = self.resume(self.entry()['session'], 'run')
        ticked = REVISED.replace('- [ ] add the column\n- [ ] run the tests',
                                 '- [x] add the column\n- [x] run the tests')
        self.write_plan(ticked)
        self.model_ends('fixed', ticked + '\na late edit of the model\n')
        self.passes()
        self.assertEqual((self.line(one), self.line(two)),
                         (('applied', 2, None), ('applying', None, None)))
        self.assertEqual((self.entry()['phase'], self.entry()['batch']), (None, []))
        self.passes()
        self.assertEqual((self.entry()['phase'], self.entry()['session'], self.entry()['batch']),
                         ('stopping', new, [two]))
        self.assertEqual(len(self.inbox_of(new)), 1)
        self.write_plan(ticked)
        git(self.wt, 'commit', '-qam', 'feat: the column')
        self.stops_after_task(new)
        self.passes(2)
        self.assertEqual(len(self.plan_decisions()), 3)  # a new one, from the plan of this stop
        self.model_gives_up(BROKEN)
        self.assertEqual(self.line(two), ('refused', None, 'no-decision'))
        self.assertEqual(self.text(), ticked)
        self.assertEqual([line for line in self.lines() if line[0] == one],
                         [(one, '1', 'applying', None)] * 2 + [(one, '1', 'applied', None)])

    def test_an_old_copy_never_comes_back_over_the_work_of_a_resumed_run(self):
        ticked = DONE.replace('- [ ] b\n- [ ] run the tests', '- [x] b\n- [x] run the tests')
        for gone in (False, True):
            with self.subTest(gone=gone):
                if not gone:
                    [cid] = self.revising()
                    self.passes()
                    new = self.resume(self.entry()['session'], 'run')
                    self.passes(2)  # the old batch ends, and the run gets a new stop
                    self.write_plan(ticked)
                    (self.wt / 'two.py').write_text('two = 2\n', encoding='utf-8')
                    self.stops_after_task(new)
                    self.passes(2)
                    self.assertEqual(self.line(cid), ('refused', None, 'uncommitted'))
                    self.assertEqual(self.text(), ticked)
                else:  # the copy of the change is there, and the plan file is not
                    self.plan.unlink()
                    view = changes.view(self.flow, cid)
                    conductrec.update_change(self.flow, '1', refs={})
                    self.assertTrue(changerun.change_plan(self.work(), view))
                    self.assertFalse(self.plan.exists())

    def test_a_resume_of_the_user_ends_the_model_and_its_question(self):
        for hidden in (False, True):
            with self.subTest(hidden=hidden):
                if not hidden:
                    [cid] = self.revising()
                    self.passes()
                else:  # a kill came before the ref of the decision was in the record
                    self.stops_after_task(self.entry()['session'])
                    self.passes()
                    with self.killed_after_start():
                        self.step()
                old = decide.view(self.plan_decisions()[-1])
                q = questions.add(self.flow, f"decision-{old['ref']}", 'Which list?', 'it is open',
                                  'recovery', options=['a', 'b'], kind='choice', recommend=1)
                self.resume(self.entry()['session'], 'run')
                self.stops.clear()
                with mock.patch.object(control, 'stop_session',
                                       side_effect=flows.FlowError('busy')):
                    self.passes()
                self.assertEqual(self.entry()['phase'], 'revising')  # the model may still run
                self.passes()
                self.assertEqual((self.stops, self.entry()['phase']), ([old['session']], None))
                self.assertEqual(conductprompt.find_question(self.flow, q['qid'])['state'],
                                 'cancelled')
                self.assertEqual((self.entry()['refs'], self.entry()['last']), ({}, old['ref']))
                self.passes()  # the change is open, and the run gets a new stop
                self.assertEqual((self.entry()['phase'], self.line(cid)[0]),
                                 ('stopping', 'applying'))

    def test_a_flow_that_stopped_already_leaves_no_half_edit(self):
        [cid] = self.revising()
        self.passes()
        before = self.lines()
        self.write_plan(BROKEN)
        self.edit_flow_json(self.flow, state='stopped')
        self.assertEqual(self.step()['conductor'], 'quiet')
        self.assertEqual((self.text(), self.entry()['phase']), (DONE, None))
        self.assertEqual((self.lines(), self.line(cid)[0]), (before, 'applying'))  # no line

    def test_a_model_that_does_not_stop_keeps_the_batch(self):
        for name, fields in (('stopping', {}), ('stopped', {}), ('active', {'step': 'failed'})):
            with self.subTest(name):
                self.setUp()
                [cid] = self.revising()
                self.passes()
                session = decide.view(self.plan_decisions()[-1])['session']
                self.write_plan(BROKEN)
                if fields:
                    flows.set_step(self.flow, '1', fields['step'])
                self.edit_flow_json(self.flow, state=name)
                info, before = flows.load_flow(self.flow), self.lines()
                with mock.patch.object(control, 'stop_session',
                                       side_effect=flows.FlowError('busy')):
                    self.assertTrue(changeapply.route(self.conductor, self.record(), info))
                self.assertEqual((self.text(), self.entry()['phase'], self.lines()),
                                 (BROKEN, 'revising', before))  # the model can still write
                self.assertFalse(changeapply.route(self.conductor, self.record(), info))
                self.assertEqual((self.stops[-1], self.text(), self.entry()['phase']),
                                 (session, DONE, None))
                self.assertEqual(self.line(cid)[0], 'refused' if name == 'stopping' else 'applying')

    def test_a_quiet_flow_waits_for_the_model_that_stops(self):
        for path in ('the next pass', 'the stop path', 'the time is over'):
            with self.subTest(path):
                self.setUp()
                self.revising()
                self.passes()
                self.write_plan(BROKEN)
                tries, over = [], path == 'the time is over'

                def stop_old(*args):  # `flow stop` ended the session, and its runner still lives
                    tries.append(args)
                    return not over and len(tries) > 2
                sleeps, end = mock.Mock(), 0 if over else conductor.END_WAIT_S
                with mock.patch.object(changeresume.conductheal, 'stop_old', stop_old), \
                        own_sleep(conductor, sleeps), \
                        mock.patch.object(conductor, 'END_WAIT_S', end):
                    if path == 'the stop path':
                        self.assertEqual(self.conductor.stop('no')['conductor'], 'stopped')
                    else:
                        self.edit_flow_json(self.flow, state='stopping')
                        self.assertEqual(self.step()['conductor'], 'quiet')
                self.assertEqual((self.text(), self.entry()['phase']),
                                 (BROKEN, 'revising') if over else (DONE, None))
                self.assertEqual((len(tries), sleeps.call_count), (1, 0) if over else (3, 2))

    def test_the_conductor_does_not_end_before_the_model_of_a_batch(self):
        self.revising()
        self.passes()
        self.write_plan(BROKEN)
        for sid in flows.load_flow(self.flow)['steps']:
            flows.set_step(self.flow, sid, 'failed')
        with mock.patch.object(control, 'stop_session', side_effect=flows.FlowError('busy')):
            self.passes()
        self.assertEqual((self.record()['state'] == 'done', self.text()), (False, BROKEN))
        self.assertEqual(self.step()['conductor'], 'done')
        self.assertEqual((self.text(), self.entry()['phase']), (DONE, None))

    def test_a_flow_stop_after_a_kill_at_the_start_of_the_decision(self):
        for state in ('stopping', 'stopped'):
            with self.subTest(state):
                self.setUp()
                one, two = self.revising('Add a column', 'Add a filter')
                self.passes()
                self.model_ends('fixed', REVISED)
                with self.killed_after_start():  # change 1 is committed, change 2 starts
                    self.step()
                self.assertNotIn(two, self.entry()['refs'])
                self.write_plan(BROKEN)
                self.edit_flow_json(self.flow, state=state)
                self.assertEqual(self.step()['conductor'], 'quiet')
                self.assertEqual((self.text(), self.entry()['phase']), (REVISED, None))
                self.assertEqual(self.change_commits(), [self.message(one)])

    def test_a_change_of_a_batch_that_ended_gets_a_new_decision(self):
        for hidden in (False, True):
            with self.subTest(hidden=hidden):
                self.setUp()
                [cid] = self.revising()
                if hidden:
                    with self.killed_after_start():
                        self.step()
                else:
                    self.passes()
                self.model_ends('fixed', REVISED)  # nobody took it, and the old plan comes back
                old = self.plan_decisions()[-1]['ref']
                self.edit_flow_json(self.flow, state='stopped')
                self.step()
                self.assertEqual((self.text(), self.entry()['refs'], self.entry()['last']),
                                 (DONE, {}, old))
                self.edit_flow_json(self.flow, state='active')
                self.resume(self.story('1')['run_session'], 'run')
                self.passes(2)
                self.stops_after_task(self.entry()['session'])
                self.passes(2)
                self.assertEqual(len(self.plan_decisions()), 2)
                self.model_ends('fixed', REVISED)
                self.passes()
                self.assertEqual(self.line(cid), ('applying', 2, None))

    def test_the_stop_path_of_the_conductor_leaves_no_half_edit(self):
        self.revising()
        self.passes()
        session = decide.view(self.plan_decisions()[-1])['session']
        self.write_plan(BROKEN)
        self.assertEqual(self.conductor.stop('the user stopped it')['conductor'], 'stopped')
        self.assertEqual(changerun.conductheal.state_of(session)['status'], 'stopped')
        self.assertEqual((self.text(), self.entry()['phase']), (DONE, None))

    def test_a_flow_stop_after_a_resume_of_the_user_keeps_the_work_of_the_run(self):
        self.revising()
        self.passes()
        self.resume(self.entry()['session'], 'run')
        ticked = DONE.replace('- [ ] b\n', '- [x] b\n')
        self.write_plan(ticked)
        self.edit_flow_json(self.flow, state='stopping')
        self.step()
        self.assertEqual((self.text(), self.entry()['phase']), (ticked, None))

    def test_a_new_run_of_the_user_in_the_revision_keeps_its_work(self):
        one, two = self.revising('Add a column', 'Add a filter')
        self.passes()
        self.model_ends('fixed', REVISED)
        self.passes()  # change 1 is committed, and the model works on change 2
        new = self.start_by_hand()  # `AP run --step`: no `restore_from`
        ticked = REVISED.replace('- [ ] add the column\n', '- [x] add the column\n')
        self.write_plan(ticked)
        self.model_ends('gave-up', ticked)
        self.passes()
        self.assertEqual((self.text(), self.entry()['phase']), (ticked, None))
        self.assertEqual((self.line(one), self.line(two)),
                         (('applied', 2, None), ('applying', None, None)))
        self.assertEqual(self.story('1')['run_session'], new)
        self.passes()
        self.assertEqual((self.entry()['phase'], self.entry()['session'], self.entry()['batch']),
                         ('stopping', new, [two]))

    def test_a_flow_stop_after_a_new_run_of_the_user_keeps_its_work(self):
        self.revising()
        self.passes()
        self.start_by_hand()
        ticked = DONE.replace('- [ ] b\n', '- [x] b\n')
        self.write_plan(ticked)
        self.edit_flow_json(self.flow, state='stopping')
        self.step()
        self.assertEqual((self.text(), self.entry()['phase']), (ticked, None))

    def test_a_batch_that_ends_after_a_commit_keeps_the_new_plan(self):
        [cid] = self.revising()
        self.passes()
        self.model_ends('fixed', REVISED)
        with stop_at('change.committed'), self.assertRaises(Killed):
            self.step()
        self.edit_flow_json(self.flow, state='stopping')
        self.step()
        self.assertEqual((self.text(), self.change_commits()), (REVISED, [self.message(cid)]))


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

    def test_the_answer_goes_to_one_more_decision(self):
        cid, q = self.asked()
        self.answer(q, 'The user list')
        self.write_plan(BROKEN)  # an edit of the first model: it does not stay
        self.passes(2)
        self.assertEqual((len(self.plan_decisions()), self.text()), (2, DONE))
        job = self.job()
        for part in ('The last decision asked: Which list gets the column?',
                     'The answer: The user list', 'Apply this answer.', CHANGE):
            with self.subTest(part=part):
                self.assertIn(part, job)
        self.assertEqual(self.entry()['answered'],
                         {cid: ['Which list gets the column?', 'The user list']})
        ref = self.model_ends('fixed', REVISED)
        self.passes()
        self.assertEqual((self.line(cid), self.entry()['refs']),
                         (('applying', 2, None), {cid: ref}))
        self.assertEqual(self.change_commits(), [self.message(cid)])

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

    def test_the_answer_stays_for_the_next_stop_of_the_run(self):
        cid, q = self.asked()
        self.answer(q, 'The user list')
        self.passes()
        new = self.resume(self.entry()['session'], 'run')
        self.passes(2)
        self.stops_after_task(new)
        self.passes(2)
        self.assertEqual(len(self.plan_decisions()), 3)
        self.assertIn('The answer: The user list', self.job())
        self.model_ends('fixed', REVISED)
        self.passes()
        self.assertEqual(self.line(cid), ('applying', 2, None))

    def test_a_second_question_refuses_the_change(self):
        cid, q = self.asked()
        self.answer(q, 'The user list')
        self.passes()
        second = self.model_asks('Left', 'Right')
        self.passes()
        self.assert_refused(cid, 'no-decision')
        self.assertEqual(conductprompt.find_question(self.flow, second['qid'])['state'],
                         'cancelled')
        self.assertEqual(len(self.plan_decisions()), 2)

    def test_the_user_drops_the_change(self):
        cid, q = self.asked('The source list', changerun.DROP)
        self.answer(q, changerun.DROP)
        self.passes()
        self.assert_refused(cid, 'no-decision')
        self.assertIn('dropped', self.why(cid))
        self.assertEqual(len(self.plan_decisions()), 1)

    def test_a_question_with_no_answer_refuses_the_change(self):
        cid, q = self.asked()
        questions.cancel(self.flow, 'by hand', qid=q['qid'])
        self.passes()
        self.assert_refused(cid, 'no-decision')

    def test_a_kill_before_the_record_of_the_second_decision(self):
        cid, q = self.asked()
        self.answer(q, 'The user list')
        with self.killed_after_start():
            self.step()
        self.passes(2)
        self.assertEqual(len(self.plan_decisions()), 2)
        self.assertEqual(self.entry()['refs'], {cid: f'{self.flow}.d2'})
        self.assertIn(cid, self.entry()['answered'])


class Kills(RunCase):
    """A conductor that a kill stops finds its work again: one decision, one commit."""

    def finish(self, cid, decisions=1):
        """The rest of the batch: each effect is there once, and the story follows the new run."""
        self.passes(3)
        self.assertEqual(len(self.plan_decisions()), decisions)
        self.assertEqual(self.change_commits(), [self.message(cid)])
        self.assertEqual((self.line(cid), self.entry()['phase'], self.entry()['done']),
                         (('applied', 2, None), None, []))
        self.assertEqual([line[2] for line in self.lines()].count('applied'), 1)
        self.assertEqual(self.text(), REVISED)
        [new] = {call['sid'] for call in self.resumed}
        self.assertEqual(self.story('1')['run_session'], new)
        self.assertEqual(flows.load_flow(self.flow)['steps']['1']['session'], new)
        self.assertEqual((self.open_questions(), len(self.runs)), ([], 1))

    def test_a_kill_after_the_start_of_the_decision(self):
        [cid] = self.revising()
        with self.killed_after_start():
            self.step()
        self.assertEqual(self.entry()['refs'], {})
        self.write_plan(REVISED)  # the model works while no conductor lives
        self.passes()
        self.assertEqual(changerun.copy_of(changerun.Work(
            self.flow, '1', str(self.wt), PLAN_REL, True), cid).read_bytes(), DONE.encode())
        self.model_ends('fixed')
        self.finish(cid)

    def test_a_kill_after_the_decision_and_before_the_commit(self):
        [cid] = self.revising()
        self.passes()
        self.model_ends('fixed', REVISED)
        with stop_at('change.revised'), self.assertRaises(Killed):
            self.step()
        self.assertEqual(self.change_commits(), [])
        self.finish(cid)

    def test_a_kill_between_the_commit_and_the_record(self):
        [cid] = self.revising()
        self.passes()
        self.model_ends('fixed', REVISED)
        with stop_at('change.committed'), self.assertRaises(Killed):
            self.step()
        self.assertEqual((self.line(cid), self.entry()['done']), (('applying', None, None), []))
        self.finish(cid)

    def test_a_resume_of_the_user_after_a_kill_at_the_commit(self):
        [cid] = self.revising()
        self.passes()
        self.model_ends('fixed', REVISED)
        with stop_at('change.committed'), self.assertRaises(Killed):
            self.step()
        self.resume(self.entry()['session'], 'run')
        self.write_plan(REVISED.replace('- [ ] b\n', '- [x] b\n'))
        self.passes(2)
        self.assertEqual((self.line(cid), self.entry()['phase']), (('applied', 2, None), None))
        self.assertEqual((len(self.plan_decisions()), self.change_commits()),
                         (1, [self.message(cid)]))

    def test_a_kill_between_the_line_and_the_record(self):
        [cid] = self.revising()
        self.passes()
        self.model_ends('fixed', REVISED)
        with mock.patch.object(changerun, 'note', side_effect=Killed), self.assertRaises(Killed):
            self.step()
        self.assertEqual((self.line(cid), self.entry()['done']), (('applying', 2, None), []))
        self.finish(cid)
        self.assertEqual([line for line in self.lines() if line[2] == 'applying'],
                         [(cid, '1', 'applying', None)] * 2)  # the batch, then the task

    def test_a_decision_that_a_kill_stopped_before_its_model_starts_again(self):
        [cid] = self.revising()
        with mock.patch.object(decide, 'first_start', side_effect=Killed), \
                self.assertRaises(Killed):
            self.step()
        self.passes(2)
        self.assertEqual([rec['problem'] for rec in self.plan_decisions()], ['interrupted', None])
        self.model_ends('fixed', REVISED)
        self.finish(cid, decisions=2)


class Resume(RunCase):
    """The last phases: the stopped run resumes once, and each change of its plan is applied."""

    def assert_stays_stopped(self, old, *lines):
        """No run resumed, the batch ended and the user gets the `run-stopped` question."""
        self.assertEqual(self.resumed, [])
        self.assertEqual((self.entry()['phase'], self.entry()['batch']), (None, []))
        self.assertEqual([line for line in self.lines() if line[2] in changes.FINAL], list(lines))
        [q] = self.open_questions()
        self.assertIn(f'The run {old} of story 1 of flow {self.flow} was stopped.', q['question'])
        self.assertEqual(self.story('1')['ask']['why'], 'run-stopped')

    def test_the_whole_path_from_the_change_to_the_resumed_run(self):
        old, here = self.running(), os.getcwd()
        cid = self.add('1')
        self.passes()  # the stop
        self.stops_after_task()
        self.passes(2)  # the decision
        self.model_ends('fixed', REVISED)
        self.passes()  # the commit
        head = git(self.wt, 'rev-parse', 'HEAD')
        self.assertEqual((self.resumed, self.line(cid)), ([], ('applying', 2, None)))
        self.passes()
        [run] = self.resumed
        self.assertEqual({key: run[key] for key in ('target', 'flow', 'step', 'from', 'task')},
                         {'target': PLAN_REL, 'flow': self.flow, 'step': '1', 'from': old,
                          'task': 'Task 2: a column'})  # the first open task
        self.assertTrue(os.path.samefile(run['cwd'], self.wt))
        self.assertEqual(os.getcwd(), here)  # the conductor process does not move
        self.assertEqual(uncommitted.finished_tasks(self.text()), ['Task 1: one'])
        self.assertEqual(git(self.wt, 'rev-parse', 'HEAD'), head)
        self.assertEqual(self.lines(), [(cid, '1', 'applying', None)] * 2
                         + [(cid, '1', 'applied', None)])
        self.assertEqual(self.line(cid), ('applied', 2, None))
        self.assertEqual(changes.view(self.flow, cid)['state'], 'applied')
        self.assertEqual(changes.update_lines(self.flow, changes.lines(self.flow))[1:],
                         [f'✓ Change {self.flow}.{cid} · Story 1 · applied · Task 2'])
        entry = self.entry()
        self.assertEqual((entry['phase'], entry['session'], entry['batch'], entry['done']),
                         (None, None, [], []))
        # the same pass follows the new run
        self.assertEqual(self.story('1')['run_session'], run['sid'])
        self.assertEqual(flows.load_flow(self.flow)['steps']['1']['session'], run['sid'])
        self.passes(3)
        self.assertEqual((len(self.resumed), self.open_questions(), self.inbox_of(run['sid'])),
                         (1, [], []))
        self.end(run['sid'])
        self.passes()
        self.assertEqual(self.story('1')['stage'], 'ran')

    def test_two_changes_get_one_resume(self):
        one, two = self.committed('Add a column', 'Add a filter')
        self.passes(2)
        self.assertEqual(len(self.resumed), 1)
        self.assertEqual((self.line(one), self.line(two)),
                         (('applied', 2, None), ('applied', 3, None)))

    def test_a_batch_with_only_refused_changes_resumes_its_run_too(self):
        [cid] = self.revising()
        self.passes()
        self.model_gives_up(BROKEN)
        self.passes(2)
        [run] = self.resumed
        self.assertEqual((run['task'], self.entry()['phase']), ('Task 2: two', None))
        self.assert_refused(cid, 'no-decision')

    def test_a_change_that_comes_after_the_commits_goes_to_the_next_batch(self):
        [one] = self.committed()
        two = self.add('1')
        self.passes()
        [run] = self.resumed
        self.assertEqual((self.line(one)[0], self.entry()['phase']), ('applied', None))
        self.passes()
        entry = self.entry()
        self.assertEqual((entry['phase'], entry['session'], entry['batch']),
                         ('stopping', run['sid'], [two]))

    def test_a_run_that_the_user_resumed_is_not_resumed_again(self):
        [cid] = self.committed()
        new = self.resume(self.entry()['session'], 'run')
        self.passes(2)
        self.assertEqual((self.resumed, self.line(cid)), ([], ('applied', 2, None)))
        self.assertEqual((self.story('1')['run_session'], self.entry()['phase']), (new, None))

    def test_a_new_run_of_the_user_takes_the_place_of_the_resume(self):
        for status in ('running', 'failed'):
            with self.subTest(status=status):
                self.setUp()
                [cid] = self.committed()
                new = self.start_by_hand()
                self.end(new, status=status)
                self.passes()
                self.assertEqual((self.resumed, self.line(cid)), ([], ('applied', 2, None)))
                self.assertEqual((self.story('1')['run_session'], self.entry()['phase']),
                                 (new, None))

    def test_a_run_that_the_user_stops_in_the_batch_is_not_resumed(self):
        [cid] = self.committed()
        old = self.entry()['session']
        self.user_stop(old)
        self.passes(2)
        self.assert_stays_stopped(old, (cid, '1', 'refused', 'resume-failed'))
        self.assertIn('the user stopped the run', self.why(cid))
        self.assertEqual((self.text(), self.change_commits()), (REVISED, [self.message(cid)]))

    # the same inputs ----------------------------------------------------------------------------

    def stop_by_old_id(self, old):
        """`AP stop` of the session that the user knows. No process of this test has a pid."""
        for folder in (self.state / 'sessions').iterdir():
            st = common.read_json(folder / 'state.json')
            common.write_json(folder / 'state.json', dict(st, pid=None))
        return STOP_SESSION(self.folder(old))

    def test_a_stop_of_the_old_session_stops_the_run_that_goes_on(self):
        self.committed()
        old = self.entry()['session']
        self.passes()
        [run] = self.resumed
        self.assertEqual(self.meta(run['sid'])['restart_by'], 'changes')
        queued = STOP_SESSION(self.folder(old), after_task=True)
        self.assertEqual(queued['session'], run['sid'])
        self.assertEqual([m['stop_after_task'] for m in self.inbox_of(run['sid'])], [True])
        with mock.patch.object(control, 'stop_here', return_value={}) as stop:
            self.stop_by_old_id(old)
        self.assertEqual([call.args[0].name for call in stop.call_args_list], [run['sid']])

    def test_a_stop_in_the_resume_stops_the_run_that_goes_on(self):
        self.committed()
        old, real = self.entry()['session'], self.runner

        def half(sid, *args, **kwargs):  # the supervisor of the new session has not registered
            made = real(sid, *args, **kwargs)
            common.write_json(self.folder(sid) / 'state.json', {'status': 'starting'})
            return made
        # the conductor would finish this start (`launched`); the test keeps it open
        with mock.patch.object(self, 'runner', half), \
                mock.patch.object(changerun.conductheal, 'finish_launch', return_value=None):
            self.passes()
        [run] = self.resumed
        self.assertEqual(self.stop_by_old_id(old)['session'], run['sid'])
        self.assertEqual(self.inbox_of(run['sid']), [{'stop': True}])  # it finds the stop

    def test_a_stop_of_the_first_session_reaches_the_run_of_a_second_batch(self):
        self.committed()
        first = self.entry()['session']
        self.passes()
        [run] = self.resumed
        self.add('1')
        self.passes()
        self.stops_after_task(run['sid'])
        self.assertEqual(self.stop_by_old_id(first)['session'], run['sid'])
        self.passes(3)
        self.assertEqual((len(self.resumed), self.entry()['phase']), (1, None))

    def test_a_stop_of_the_user_at_work_goes_before_the_resume(self):
        self.committed()
        old = self.entry()['session']
        with common.file_lock(self.folder(old) / 'ops' / 'resume.lock'), \
                mock.patch.object(common, 'LOCK_WAIT_S', 30):
            began = time.monotonic()
            self.passes()
            self.assertLess(time.monotonic() - began, 20)  # it does not wait for the lock
        self.user_stop(old)
        self.passes()
        self.assert_stays_stopped(old, *[line for line in self.lines() if line[2] == 'refused'])

    def inputs(self, session, work=None, **story):
        step = flows.load_flow(self.flow)['steps']['1']
        record = dict(self.story('1'), **story)
        work = work or changerun.work_of(self.flow, '1', step, record, True)
        return changeresume.changed_inputs(session, step, record, work)

    def test_each_input_of_the_stopped_run_is_compared(self):
        run = self.running()
        argv = ['ralphex', '--no-color', PLAN_REL, '--wait=900s']
        same = {'argv': argv, 'target': PLAN_REL, 'repo': str(self.wt), 'executor': 'claude',
                'runner_command': 'claude'}
        self.edit_meta(run, **same)
        self.assertIsNone(self.inputs(run))
        self.edit_meta(run, target=PLAN_REL.replace('20261210', '2026-12-10'))  # the other date
        self.assertIsNone(self.inputs(run))
        self.edit_meta(run, target=PLAN_REL, executor=None, runner_command=None)  # an old session
        self.assertIsNone(self.inputs(run))
        for text, fields in (
                ('the plan of the run is docs/plans/other.md, not ' + PLAN_REL,
                 {'target': 'docs/plans/other.md'}),
                ('the folder of the run is', {'repo': str(self.repo)}),
                ('the folder of the run is', {'repo': str(self.wt / 'gone')}),
                ('the executor changed', {'executor': 'codex'}),
                ('the executor changed', {'runner_command': 'agrouter'}),
                ('the record of the session is gone', {'argv': None})):
            with self.subTest(fields=fields):
                self.edit_meta(run, **dict(same, **fields))
                self.assertIn(text, self.inputs(run))
        self.edit_meta(run, **same)
        newer = self.resume(run, 'run')
        self.edit_meta(newer, **same)
        self.assertIsNone(self.inputs(newer))
        self.edit_meta(newer, argv=[*argv, '--api-key=abc123def'])
        problem = self.inputs(newer)
        self.assertIn('other flags', problem)
        self.assertNotIn('abc123def', problem)

    def test_a_story_with_no_plan_resumes_nothing(self):
        [cid] = self.committed()
        old = self.entry()['session']
        with mock.patch.object(changerun, 'work_of', return_value=None):
            self.passes()
        self.assert_stays_stopped(old, (cid, '1', 'refused', 'resume-failed'))

    def test_an_executor_that_the_config_changed_leaves_the_run_to_the_user(self):
        [cid] = self.committed()
        old, here = self.entry()['session'], os.getcwd()
        self.edit_meta(old, executor='claude', runner_command='claude')
        (self.wt / '.ralphex').mkdir(exist_ok=True)
        (self.wt / '.ralphex/config').write_text('executor = codex\n', encoding='utf-8')
        self.passes(2)
        self.assert_stays_stopped(old, (cid, '1', 'refused', 'resume-failed'))
        self.assertIn('the executor changed: before: executor claude, command claude; '
                      'now: executor codex', self.why(cid))
        # the plan keeps the change for the run that the user resumes
        self.assertEqual((self.text(), self.change_commits()), (REVISED, [self.message(cid)]))
        new = self.resume(old, 'run')
        self.passes(2)
        self.assertEqual((self.story('1')['run_session'], self.open_questions()), (new, []))
        self.assertEqual((self.line(cid), os.getcwd()), (('refused', None, 'resume-failed'), here))

    def test_a_config_that_nobody_can_read_stops_no_conductor(self):
        [cid] = self.committed()
        (self.wt / '.ralphex').mkdir(exist_ok=True)
        (self.wt / '.ralphex/config').write_bytes(b'\xff\xfe')
        self.passes()
        self.assert_stays_stopped(self.story('1')['run_session'],
                                  (cid, '1', 'refused', 'resume-failed'))

    # a resume that fails ------------------------------------------------------------------------

    def test_ticked_work_with_no_commit_refuses_the_resume(self):
        one, two = self.committed('Add a column', 'Add a filter')
        old = self.entry()['session']
        ticked = FILTER.replace('- [ ] add the column\n- [ ] run the tests',
                                '- [x] add the column\n- [x] run the tests')
        self.write_plan(ticked)
        (self.wt / 'column.py').write_text('column = 1\n', encoding='utf-8')
        self.passes(2)
        self.assert_stays_stopped(old, (one, '1', 'refused', 'uncommitted'),
                                  (two, '1', 'refused', 'uncommitted'))
        self.assertIn('Task 2: a column has all its boxes ticked but no commit', self.why(one))
        self.assertEqual((self.text(), (self.wt / 'column.py').exists()), (ticked, True))

    def test_a_launch_that_fails_refuses_the_change_once(self):
        [cid] = self.committed()
        old, here = self.entry()['session'], os.getcwd()
        self.failures.append(died('not installed: ralphex.windows'))
        self.passes(3)
        self.assert_stays_stopped(old, (cid, '1', 'refused', 'resume-failed'))
        self.assertIn(f'the plan has the change, but the run {old} did not resume: not installed: '
                      'ralphex.windows', self.why(cid))
        self.assertEqual(os.getcwd(), here)
        self.assertFalse(changeresume.half_resumed(old))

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

    def test_a_half_resume_whose_session_record_is_gone(self):
        [cid] = self.committed()
        old = self.entry()['session']
        common.write_json(self.folder(old) / 'ops/resume.json', {'kind': 'resume', 'done': {}})
        (self.folder(old) / 'session.json').unlink()
        self.passes()
        self.assertEqual((self.line(cid), self.resumed), (('refused', None, 'resume-failed'), []))

    def test_a_failed_resume_with_no_change_left_is_in_the_flow_log(self):
        self.revising()
        self.passes()
        self.model_gives_up(BROKEN)
        old = self.entry()['session']
        self.failures.append(died('no supervisor'))
        self.passes()
        [note] = self.flow_entries(
            text=f'the run {old} of story 1 did not resume after its change requests')
        self.assertEqual(note['reason'], 'no supervisor')
        self.assertEqual(self.story('1')['ask']['why'], 'run-stopped')

    def test_a_command_that_works_on_the_session_refuses_nothing(self):
        [cid] = self.committed()
        for busy in (common.LockTimeout('resume.lock'), journal.OrphanRunning('git runs')):
            with self.subTest(busy=busy), \
                    mock.patch.object(control, 'resume_session', side_effect=busy):
                self.passes()
                self.assertEqual((self.entry()['phase'], self.line(cid)[0]),
                                 ('resuming', 'applying'))
        self.assertEqual((self.resumed, self.open_questions()), ([], []))
        self.passes()
        self.assertEqual((len(self.resumed), self.line(cid)), (1, ('applied', 2, None)))

    def test_a_flow_that_stops_in_the_resume(self):
        [cid] = self.committed()

        def stops(*args, **kwargs):
            self.edit_flow_json(self.flow, state='stopping')
            raise died(f'flow {self.flow} is stopping')()
        with mock.patch.object(control, 'resume_session', stops):
            self.passes()
        self.assertEqual((self.line(cid)[0], self.entry()['phase']), ('applying', 'resuming'))
        self.step()
        self.assertEqual((self.line(cid), self.entry()['phase']),
                         (('refused', None, 'flow-stopping'), None))
        self.assertEqual(self.resumed, [])
        self.assertIn('the plan has the change already, and its commit stays', self.why(cid))
        self.assertEqual((self.text(), self.change_commits()), (REVISED, [self.message(cid)]))

    def test_a_done_flow_resumes_nothing(self):
        self.committed()
        before = self.lines()
        self.edit_flow_json(self.flow, state='done')
        self.step()
        step = flows.load_flow(self.flow)['steps']['1']
        self.assertFalse(changeresume.resume_run(  # the flow ended after the read of the pass
            self.flow, '1', step, self.story('1'), self.entry(), [], None))
        self.assertEqual((self.resumed, self.lines(), self.entry()['phase']),
                         ([], before, 'committed'))


class ResumeKills(RunCase):
    """A conductor that a kill stops in the resume: one run, one line for each change."""

    def killed_at(self, point):
        ids = self.committed()
        with stop_at(point), self.assertRaises(Killed):
            self.step()
        self.assertEqual(self.entry()['phase'], 'resuming')
        return ids[0]

    def finish(self, cid):
        """The next passes: one session resumed the run, and the change is applied once."""
        Kills.finish(self, cid)
        made = [name for name in sorted(p.name for p in (self.state / 'sessions').iterdir())
                if self.meta(name).get('kind') == 'run' and self.meta(name).get('restore_from')]
        self.assertEqual(len(made), 1)

    def test_a_kill_before_the_launch(self):
        cid = self.killed_at('resume.launch.before')
        self.assertEqual(self.resumed, [])
        self.finish(cid)

    def test_a_kill_before_the_supervisor_of_the_new_session_registered(self):
        [cid] = self.committed()
        old, real = self.entry()['session'], self.runner

        def half(sid, *args, **kwargs):
            real(sid, *args, **kwargs)
            common.write_json(self.folder(sid) / 'state.json', {'status': 'starting'})
            raise Killed
        with mock.patch.object(self, 'runner', half), self.assertRaises(Killed):
            self.step()
        self.assertTrue(changeresume.half_resumed(old))  # a newer session, and no run
        self.passes()
        self.assertEqual(len(self.resumed), 2)  # the second launch ends the first one
        self.finish(cid)

    def test_a_kill_after_the_launch(self):
        cid = self.killed_at('resume.launch.done')
        self.assertEqual(len(self.resumed), 1)
        self.finish(cid)
        self.assertEqual(len(self.resumed), 1)

    def test_a_kill_after_the_resume(self):
        cid = self.killed_at('change.resumed')
        self.assertEqual(self.line(cid)[0], 'applying')
        self.finish(cid)
        self.assertEqual(len(self.resumed), 1)

    def test_a_kill_between_the_lines_of_two_changes(self):
        one, two = self.committed('Add a column', 'Add a filter')
        real = changes.mark

        def mark(flow, cid, *args, **kwargs):
            if cid == two:
                raise Killed
            real(flow, cid, *args, **kwargs)
        with mock.patch.object(changes, 'mark', mark), self.assertRaises(Killed):
            self.step()
        self.assertEqual((self.line(one)[0], self.line(two)[0]), ('applied', 'applying'))
        self.passes(2)
        self.assertEqual([line for line in self.lines() if line[2] == 'applied'],
                         [(one, '1', 'applied', None), (two, '1', 'applied', None)])
        self.assertEqual((len(self.resumed), self.entry()['phase']), (1, None))

    def test_a_kill_after_the_last_line(self):
        [cid] = self.committed()
        with mock.patch.object(changeresume, 'release', side_effect=Killed), \
                self.assertRaises(Killed):
            self.step()
        self.assertEqual((self.line(cid)[0], self.entry()['phase']), ('applied', 'resuming'))
        self.finish(cid)
        self.assertEqual(len(self.resumed), 1)

    def test_a_resumed_run_that_failed_while_no_conductor_lived(self):
        cid = self.killed_at('change.resumed')
        [run] = self.resumed
        self.end(run['sid'], status='failed', last_error='the runner exited with code 1')
        self.passes(2)
        self.assertEqual((len(self.resumed), self.line(cid)), (1, ('applied', 2, None)))
        self.assertIn(run['sid'], self.story('1')['failed'])  # its own `run-failed` decision

    def test_a_merge_after_the_resume_does_not_refuse_the_change(self):
        cid = self.killed_at('change.resumed')
        late = self.add('1')
        self.step_state('1', 'done')  # the user merged the story by hand
        self.passes(2)
        self.assertEqual((self.line(cid), self.line(late)),
                         (('applied', 2, None), ('refused', None, 'story-merged')))
        self.assertEqual((self.entry()['phase'], len(self.resumed)), (None, 1))


class PlanReady(RunCase):
    """A plan that is ready and no run: no stop, no resume, and the run starts after the batch."""

    def ready(self, story='1'):
        self.advance()  # the worktrees
        self.advance()  # the plan sessions
        self.end_plan('1')
        self.write_plan(OPEN)
        return self.add(story)

    def test_the_change_is_applied_before_the_run_starts(self):
        cid = self.ready()
        self.passes()  # the plan check comes first
        self.assertEqual((self.story('1')['stage'], self.lines()), ('run', []))
        self.passes(2)
        self.assertEqual((self.runs, self.entry()['phase'], self.entry()['session']),
                         ([], 'revising', None))
        self.assertIn('No run of the story started yet.', self.job())
        self.model_ends('fixed', OPEN.replace('- [ ] a\n', '- [ ] new\n- [ ] a\n'))
        self.passes(3)
        self.assertEqual(self.line(cid), ('applied', 1, None))
        self.assertEqual([line[2] for line in self.lines()], ['applying', 'applied'])
        self.assertEqual(git(self.wt, 'show', '--format=%s', '--name-only', 'HEAD').split('\n\n'),
                         [self.message(cid), PLAN_REL])
        self.assertEqual((self.entry()['phase'], self.entry()['batch']), (None, []))
        self.assertEqual([(sid, plan) for sid, plan, _ in self.runs], [('1', PLAN_REL)])
        run = self.story('1')['run_session']
        self.assertEqual((self.inbox_of(run), self.stops, len(self.plan_decisions())), ([], [], 1))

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

    def test_a_flow_stop_keeps_the_work_of_a_run_that_the_user_started(self):
        for state, story in (('stopping', None), ('stopped', None), ('active', 'failed')):
            with self.subTest(state, story=story):
                self.setUp()
                self.ready()
                self.passes(2)
                self.start_by_hand()
                ticked = OPEN.replace('- [ ] a\n', '- [x] a\n')
                self.write_plan(ticked)
                if story:
                    flows.set_step(self.flow, '1', story)
                self.edit_flow_json(self.flow, state=state)
                self.step()
                self.assertEqual((self.text(), self.entry()['phase']), (ticked, None))

    def test_a_run_that_is_not_marked_yet_keeps_its_work(self):
        self.ready()
        self.passes(2)
        with decide.in_folder(self.wt), mock.patch.object(flows, 'set_step'):
            self.fake_run(self.flow, '1', PLAN_REL)  # `run --step` before its mark `running`
        ticked = BROKEN.replace('- [ ] a\n', '- [x] a\n')
        self.model_ends('gave-up', ticked)
        self.passes()
        self.assertEqual((self.text(), self.entry()['phase']), (ticked, None))

    def test_a_flow_stop_with_no_run_puts_the_old_plan_back(self):
        self.ready()
        self.passes(2)
        self.write_plan(BROKEN)
        self.edit_flow_json(self.flow, state='stopping')
        self.step()
        self.assertEqual((self.text(), self.entry()['phase']), (OPEN, None))

    def test_a_flow_that_stopped_with_a_dead_conductor_puts_the_old_plan_back(self):
        self.ready()
        self.passes(2)
        self.write_plan(BROKEN)
        self.edit_flow_json(self.flow, state='stopped')
        conductrec.update(self.flow, pid=None)
        flowcmd.refuse_changes(self.flow)  # `flow stop`: no pass of a conductor comes
        self.assertEqual((self.text(), self.entry()['phase']), (OPEN, None))

    def test_a_refused_change_starts_the_run_with_the_old_plan(self):
        cid = self.ready()
        self.passes(2)
        self.model_gives_up(BROKEN)
        self.assertEqual(self.line(cid), ('refused', None, 'no-decision'))
        self.passes()
        self.assertEqual((len(self.runs), self.text()), (1, OPEN))

    def test_a_commit_that_git_refuses_leaves_a_plan_that_git_does_not_know(self):
        cid = self.ready()
        self.passes(2)
        self.model_ends('fixed', OPEN.replace('- [ ] a\n', '- [ ] a\n- [ ] new\n'))
        real = designmove.git

        def fail(folder, *argv, **kwargs):
            return (1, 'no') if argv[0] == 'commit' else real(folder, *argv, **kwargs)
        with mock.patch.object(designmove, 'git', fail):
            self.passes()
        self.assertEqual((self.line(cid), self.text()), (('refused', None, 'uncommitted'), OPEN))
        self.assertEqual(git(self.wt, 'ls-files', PLAN_REL), '')

    def test_a_kill_after_the_final_line_ends_the_batch(self):
        cid = self.ready()
        self.passes(2)
        self.model_ends('fixed', OPEN.replace('- [ ] a\n', '- [ ] a\n- [ ] new\n'))
        with mock.patch.object(changerun, 'note', side_effect=Killed), self.assertRaises(Killed):
            self.step()
        self.assertEqual((self.line(cid), self.entry()['phase']),
                         (('applied', 1, None), 'revising'))
        self.passes(2)
        self.assertEqual((self.entry()['phase'], len(self.runs)), (None, 1))
        self.assertEqual([line[2] for line in self.lines()], ['applying', 'applied'])
        self.assertEqual(self.change_commits(), [self.message(cid)])


class Scenario(RunCase):
    """"Done when" of Story 13 in one flow: the user asks for a change of each kind of target with
    `AP change add`, and reads the update lines of `flow next`.

        change  target                            its path
        c1      story 1: its run is at work       stop, decision, commit, resume: Task 2
        c2      story 3: a plan at its draft      `revise` feedback
        c3      story 2: queued, it needs 1       the text that `plan` gets
        c4      story 4: merged                   refused: story-merged
        c5      the flow                          1: Task 3, 2: the text, 3: the same feedback

    Note: c1 and c5 share one batch of story 1, so its run stops and resumes once. A new conductor
    object makes each pass, as after a kill and a restart by the watchdog. `wake.deliver` is a mock
    that raises, and the test also counts its calls.
    """

    MARKER = 'zebra'  # a word of each change text: no output but `change show` may hold it
    STORY_4 = ('### Story 4 — Landing page\n**Depends on:** none\n\n'
               '- **Done when:** the page shows one digest.\n\n')
    ACCEPT = ['accept', 'revise', 'edited', 'reject']

    def setUp(self):
        super().setUp()
        self.prompts = {}  # story: the text of each start of a plan session
        self.deliver = mock.Mock(side_effect=AssertionError('wake.deliver must not run'))
        for target, name, value in ((plancmd, 'start_plan', apply_tests.START_PLAN),
                                    (sessions, 'require_setup', mock.Mock()),
                                    (sessions, 'start_session', self.start_session),
                                    (wake, 'deliver', self.deliver)):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.design = self.repo / apply_tests.story_tests.EPIC
        self.before = self.design.read_bytes()
        self.set_done(self.flow, '4')

    def epic(self, text, **kwargs):
        return super().epic(text.replace('## 5.', self.STORY_4 + '## 5.', 1), **kwargs)

    def start_session(self, kind, target, cli_args, max_restarts, flow, extra, prompt, report):
        """The runner of a real `plancmd.start_plan`: a plan session of the story."""
        sid = extra['step']
        self.prompts.setdefault(sid, []).append(prompt)
        return {'session': self.session(self.new_id(kind, sid), kind, sid, os.getcwd())}

    def step(self):
        """One pass, then a kill. No reader of the flow asks for a chat worker."""
        out = super().step()
        self.conductor.leases.stack.close()  # the lease thread ends with the process
        self.conductor = conductor.Conductor(self.flow, 'watchdog')
        self.addCleanup(self.conductor.leases.close)
        self.assertEqual(recover.plan(self.flow)['items'], [])
        return out

    # the user -----------------------------------------------------------------------------------

    def ap(self, *args):
        """The JSON line of one `AP change` command."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli.main(['change', *args])
        [line] = out.getvalue().splitlines()
        return line

    def ask(self, what, *step):
        """`change add` with a text that has the marker: the id and the state of the change."""
        line = self.ap('add', '--flow', self.flow, *step, '--text', f'Add the {self.MARKER} {what}')
        self.assertNotIn(self.MARKER, line)
        found = json.loads(line)
        return found['id'], found['state']

    def news(self):
        """The update lines of the changes in one `flow next`. No output holds a change text."""
        out = flowwatch.flow_next(self.flow, 0)
        for text in (json.dumps(out), flowtext.flow_text(out)):
            self.assertNotIn(self.MARKER, text)
        for key in ('lost', 'unwatched', 'lapsed', 'needed'):
            self.assertEqual(out[key], [])
        return [line for line in out['updates'] if 'Change ' in line]

    def recorded(self, cid, name):
        return (f'• Change {self.flow}.{cid} · {name} · recorded: the driver applies it at the '
                'next safe point')

    def applied(self, cid, sid, task=''):
        return f'✓ Change {self.flow}.{cid} · Story {sid} · applied{task}'

    # the plan session of story 3 ----------------------------------------------------------------

    def draft(self, number):
        """The runner of story 3 shows its draft: the prompt."""
        path = self.sup.sdir / 'draft.md'
        path.write_text(f'# Draft {number}\n', encoding='utf-8')
        self.sup.handle_prompt({'kind': 'draft', 'question': 'Accept this plan?',
                                'actions': self.ACCEPT, 'draft_file': str(path),
                                'problems_file': None})
        return common.read_json(self.sup.sdir / 'state.json')['waiting']

    def got(self):
        """Each text that the runner of story 3 got."""
        return [call[0][0].decode() for call in self.sup.proc.stdin.write.call_args_list]

    # the scenario -------------------------------------------------------------------------------

    def test_each_target_gets_its_change_with_no_worker_and_no_chat(self):
        run = self.running()
        self.sup = supervisor.Supervisor(self.folder(self.story('3')['plan_session']))
        self.addCleanup(self.sup.log.close)
        self.sup.proc = FakeProc()
        self.sup.save()
        self.draft(1)
        self.assertEqual(self.states(), {'1': 'running', '2': 'queued', '3': 'planning',
                                         '4': 'done'})
        self.assertEqual(self.news(), [])
        self.assertEqual(
            [self.ask('column', '--step', '1'), self.ask('filter', '--step', '3'),
             self.ask('source', '--step', '2'), self.ask('page', '--step', '4'),
             self.ask('colour')],
            [('c1', 'recorded'), ('c2', 'recorded'), ('c3', 'recorded'), ('c4', 'refused'),
             ('c5', 'recorded')])
        self.assertEqual(self.news(), [
            self.recorded('c1', 'Story 1'), self.recorded('c2', 'Story 3'),
            self.recorded('c3', 'Story 2'),
            f'✗ Change {self.flow}.c4 · Story 4 · refused: story-merged',
            self.recorded('c5', 'flow')])
        self.safe_points(run)
        self.plan_of_the_run(run)
        self.next_stories()
        self.assertEqual(self.news(), [])
        self.assertEqual([self.states_of(cid) for cid in ('c1', 'c2', 'c3', 'c4', 'c5')], [
            ('applied', {'1': 'applied'}), ('applied', {'3': 'applied'}),
            ('applied', {'2': 'applied'}), ('refused', {'4': 'refused'}),
            ('applied', {'1': 'applied', '2': 'applied', '3': 'applied'})])  # 4 is merged
        self.assertNotIn(self.MARKER, self.ap('list', '--flow', self.flow))
        self.assertEqual(json.loads(self.ap('show', f'{self.flow}.c5'))['text'],
                         'Add the zebra colour')
        self.assertEqual(len([line for line in self.lines() if line[2] in changes.FINAL]), 6)
        self.assertEqual(self.design.read_bytes(), self.before)
        self.deliver.assert_not_called()

    def states_of(self, cid):
        found = changes.view(self.flow, cid)
        return found['state'], {sid: story['state'] for sid, story in found['stories'].items()}

    def safe_points(self, run):
        """Story 2 has its changes in its text, story 3 gets them at its draft, and the run of
        story 1 gets one stop after its task."""
        self.passes(2)
        self.assertEqual(self.news(), [self.applied('c3', 2), self.applied('c5', 2)])
        [message] = self.inbox_of(run)
        self.assertEqual((message['stop_after_task'], message['reason']),
                         (True, 'the run stops for the change requests c1, c5'))
        self.sup.process_inbox()
        self.assertEqual(self.got(), ['2\nChanges asked by the user: (c2) Add the zebra filter '
                                      '(c5) Add the zebra colour\n'])
        self.passes()
        self.assertEqual(self.news(), [self.applied('c2', 3), self.applied('c5', 3)])
        self.assertEqual(self.open_questions(), [])  # nobody asks the user about the first draft

    def plan_of_the_run(self, run):
        """The run of story 1 stops after its task, its plan gets both changes, each in its own
        commit, and the run goes on at the first open task."""
        self.stops_after_task(run)
        self.passes(2)
        for text in (REVISED, FILTER):
            self.model_ends('fixed', text)
            self.passes()
        self.assertEqual((self.resumed, self.news()), ([], []))  # the run has them only now
        self.passes()
        [new] = self.resumed
        self.assertEqual((new['from'], new['task']), (run, 'Task 2: a column'))
        self.assertEqual(self.news(), [self.applied('c1', 1, ' · Task 2'),
                                       self.applied('c5', 1, ' · Task 3')])
        self.assertEqual(self.text(), FILTER)
        self.assertEqual(uncommitted.finished_tasks(self.text()), ['Task 1: one'])
        self.assertEqual(self.change_commits(), [self.message('c5'), self.message('c1')])
        self.assertEqual([rec['subject'] for rec in self.plan_decisions()],
                         [{'story': '1', 'file': PLAN_REL}] * 2)
        self.assertEqual((self.story('1')['run_session'], self.story('1')['stage']),
                         (new['sid'], 'run'))

    def next_stories(self):
        """The next draft of story 3 goes to the user. Story 1 merges, and the plan of story 2
        starts with its changes."""
        self.draft(2)
        self.passes()
        [q] = self.open_questions()
        self.assertEqual((q['question'], q['kind']), ('Accept the plan draft?', 'draft'))
        self.assertEqual(len(self.got()), 1)
        self.end(self.story('1')['run_session'])
        self.passes()
        self.assertEqual((self.story('1')['stage'], '2' in self.prompts), ('ran', False))
        self.set_done(self.flow, '1')  # `design merge` (Story 12)
        self.passes(2)
        for sid, block in (
                ('1', ''), ('3', ''),  # their plans started before the changes
                ('2', ' Changes asked by the user: (c3) Add the zebra source (c5) Add the zebra '
                      'colour')):
            text = flows.step_description(self.flow, sid)[0] + block
            self.assertEqual(self.prompts[sid], [
                plancmd.plan_prompt(text, str(self.worktree(sid)))[0]])


class Parts(RunCase):
    """The small helpers: the task number and the commit that exists already."""

    def test_the_task_number_comes_from_the_diff(self):
        for number, new in (
                (2, REVISED), (2, NOTE), (None, DONE),
                (None, DONE.replace('The catalog.', 'The catalog of all sources.')),
                (None, DONE.replace('- [ ] a person', '- [ ] a user')),
                (None, DONE.replace('### Task 2: two', '### Task <b>x</b>: two')),
                (3, DONE.replace('## Notes', '### Task 3: new\n\n- [ ] test it\n\n## Notes')),
                (2, DONE.replace('- [ ] b\n', '- [ ] b\n\n```\n### Task 9: an example\n```\n'))):
            with self.subTest(number=number, new=new):
                self.assertEqual(changecheck.changed_task(DONE, new), number)

    def test_a_commit_of_another_story_or_flow_is_not_this_one(self):
        self.running()
        work = changerun.Work(self.flow, '1', str(self.wt), PLAN_REL, True)
        for number, message in enumerate((
                self.message('c1', '10'), self.message('c11'), 'x ' + self.message('c1'),
                self.message('c1').replace(self.flow, 'flow-of-an-earlier-epic'))):
            self.write_plan(f'{DONE}\nnote {number}\n')
            git(self.wt, 'commit', '-qam', message)
        self.assertIsNone(changerun.made_before(work, 'c1'))
        self.write_plan(REVISED)
        made = changerun.commit(work, 'c1')
        self.assertEqual((made, changerun.made_before(work, 'c1')),
                         (git(self.wt, 'rev-parse', 'HEAD'), made))

    def test_a_plan_that_the_model_committed_gets_no_empty_commit(self):
        self.running()
        self.write_plan(REVISED)
        git(self.wt, 'commit', '-qam', 'docs: the model did this')
        work = changerun.Work(self.flow, '1', str(self.wt), PLAN_REL, True)
        self.assertEqual(changerun.commit(work, 'c1'), git(self.wt, 'rev-parse', 'HEAD'))
        self.assertEqual(self.subjects()[0], 'docs: the model did this')

    def test_the_plan_with_the_other_date_form_is_the_plan(self):
        self.running()
        story, step = self.story('1'), flows.load_flow(self.flow)['steps']['1']
        self.assertEqual(changerun.work_of(self.flow, '1', step, story, True).rel, PLAN_REL)
        other = 'docs/plans/2026-12-10-story.md'
        self.plan.rename(self.wt / other)
        self.assertEqual(changerun.work_of(self.flow, '1', step, story, True).rel, other)
        (self.wt / other).unlink()
        self.assertEqual(changerun.work_of(self.flow, '1', step, story, True).rel, PLAN_REL)
        for gone in (dict(step, worktree=None), dict(step, worktree=str(self.wt / 'gone'))):
            self.assertIsNone(changerun.work_of(self.flow, '1', gone, story, True))

    def test_the_other_date_form_is_no_way_out_of_the_worktree(self):
        self.running()
        story, step = self.story('1'), flows.load_flow(self.flow)['steps']['1']
        other = 'docs/plans/2026-12-10-story.md'
        self.plan.rename(self.wt / other)
        real = changerun.conductheal.inside

        def inside(wt, rel):  # the other name is a link to a file of another folder
            return None if rel == other else real(wt, rel)
        with mock.patch.object(changerun.conductheal, 'inside', inside):
            work = changerun.work_of(self.flow, '1', step, story, True)
        self.assertEqual((work.rel, work.path.exists()), (PLAN_REL, False))

    def test_the_plan_of_a_simple_flow(self):
        self.running()
        wt, story = str(self.wt), conductrec.story({}, 'simple')
        story['plan_file'] = PLAN_REL
        step = {'worktree': wt, 'plan': None}
        ready = changerun.work_of(self.flow, 'simple', step, story, False)
        self.assertEqual((ready.rel, ready.commits), (PLAN_REL, False))  # in the user's checkout
        self.assertIsNone(changerun.work_of(self.flow, 'simple', step, story, True))  # it is gone
        archived = 'docs/plans/completed/20261210-x.md'
        step['plan'] = str(self.wt / archived)  # `simplestory.plan_path` found it there
        work = changerun.work_of(self.flow, 'simple', step, story, True)
        self.assertEqual((work.rel, work.commits), (archived, True))
        self.assertEqual(changerun.message_of(work, 'c1'),
                         f'docs(plan): apply change request {self.flow}.c1 to the flow')
        with mock.patch.object(designmove, 'git', side_effect=AssertionError('no Git call')):
            self.assertIsNone(changerun.made_before(ready, 'c1'))
            changerun.restore(ready, 'c1')  # no copy: the plan of the user stays
        epic = changerun.Work(self.flow, '1', wt, PLAN_REL, False)
        self.assertTrue(epic.commits)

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

    def test_the_paths_start_nothing_with_the_key_off_or_a_done_flow(self):
        self.running()
        cid = self.add('1')
        self.edit_flow_json(self.flow, state='done')
        self.step()
        self.assertEqual((self.lines(), self.plan_decisions(), self.resumed), ([], [], []))
        self.edit_flow_json(self.flow, state='active')
        with mock.patch.object(timing, 'driver_steps', return_value=False), \
                self.assertRaises(flows.FlowError):
            changes.add(self.flow, '1', CHANGE)
        self.assertEqual(changes.view(self.flow, cid)['state'], 'recorded')
        self.assertIs(changeapply.to_run, changerun.to_run)
        self.assertIs(changeapply.to_plan_ready, changerun.to_plan_ready)
        self.assertEqual(conductstory.USABLE, changecheck.decidecheck.PLAN_PASSES)


if __name__ == '__main__':
    unittest.main()
