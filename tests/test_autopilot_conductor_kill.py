"""The kill of a real conductor (Story 4, Task 5): a restart continues at the same step.

A real `AP flow conduct` process (`AUTOPILOT_LAUNCH_METHOD=popen`) runs the design stage of a
complex flow. The design session is a `Supervisor` object of this process with a fake runner
(`FakeProc`), so the test makes its prompts and its end. The fake `claude` on PATH is the decision
CLI: it writes a mark when a model starts, and no model may start here (a draft and the
design-review question need none; the unit test `Restart` of test_autopilot_conductor checks the
decision refs). The test kills the conductor after a handled prompt and after the review
question, and the real watchdog pass (`conductwatch.watch_pass`) starts it again. The class
`Processes` starts real `flow conduct` processes: a busy one, an idle one and the detached start
of `flow kind`.

Story 11: the classes `StoryKill` and `StoryEndRule` run the story stages in a real conductor
process. Its entry file is `STORY_ENTRY`, the real `flow conduct` with fake starts of the
worktree, the plan session and the run (the fake runner): each start writes the session folder
as the supervisor does. A plan session that shows a prompt is a `Supervisor` object of this
process with `FakeProc`. The watchdog pass starts the same entry again.

Story 12: the class `EndKill` switches the end stages on for its own conductors (it removes
`AUTOPILOT_END_STAGES`) and kills one in the CI wait of a story. The checks come from a fake `gh`,
and `design merge` is a fake of STORY_ENTRY. The kills in the publish, the merge and the epic
publish are the unit kills of test_autopilot_conductor_end (class `Kills`).

Story 13: the class `ChangeKill` kills the conductor at each step of one change request of a
running run. The story has a real `git worktree`. The decision model is a real session: a supervisor
and the fake `claude` `FAKE_REVISER`, which revises the plan.

It starts and kills real processes, so the file is in INTEGRATION of scripts/run_tests.py. CI runs
it; the plan of Story 4 runs it in CI only.
"""
import json
import os
from pathlib import Path
import sys
import textwrap
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'autopilot/skills/autopilot/scripts'
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)
from autopilot_driver import (  # noqa: E402
    changes, common, conductend, conductlaunch, conductor, conductrec, conductwatch, decide,
    flowcmd, flows, gate, jobs, questions, sessions, supervisor, timing)
from test_autopilot import python_tool  # noqa: E402
from test_autopilot_conductor_prompt import FakeProc, SID  # noqa: E402
from test_autopilot_conductor_story import PLAN_REL, PLAN_TEXT, STORIES  # noqa: E402
from test_autopilot_design import COMPLETE  # noqa: E402
from test_autopilot_flows import FlowRepo, git  # noqa: E402
from test_autopilot_handoff import FAKE_CHECKS, run_check  # noqa: E402  (the fake gh)

EPIC = 'docs/designs/20261210-digest.md'
WAIT_S = 60
FAKE_CLAUDE = textwrap.dedent('''\
    import json, os, sys
    if '--version' in sys.argv:
        print('cli 0.169.0')
    elif 'auth' in sys.argv:
        print(json.dumps({'loggedIn': True}))
    else:
        open(os.environ['FAKE_MODEL_MARK'], 'a').write(' '.join(sys.argv) + '\\n')
        sys.exit(1)
    ''')

# the decision model of a change request: it marks its start, waits for the gate of the test, adds
# a task to the plan and ends `fixed`
FAKE_REVISER = textwrap.dedent('''\
    import json, os, sys, time
    from pathlib import Path
    if '--version' in sys.argv:
        print('cli 0.169.0')
    elif 'auth' in sys.argv:
        print(json.dumps({'loggedIn': True}))
    else:
        with open(os.environ['FAKE_MODEL_MARK'], 'a', encoding='utf-8') as mark:
            mark.write(os.getcwd() + '\\n')
        end = time.time() + 120
        while not os.path.exists(os.environ['FAKE_MODEL_GATE']) and time.time() < end:
            time.sleep(0.1)
        plan = Path(os.environ['FAKE_MODEL_PLAN'])
        task = b'### Task 2: a column\\n\\n- [ ] add the column\\n\\n### Task 3: two'
        plan.write_bytes(plan.read_bytes().replace(b'### Task 2: two', task))
        out = Path(sys.argv[sys.argv.index('--add-dir') + 1]) / 'result.json'
        out.write_text(json.dumps({'outcome': 'fixed', 'summary': 'a new task'}),
                       encoding='utf-8')
    ''')


# The entry of a story conductor: the real `flow conduct` with fake starts (the fake runner). Each
# start writes the session folder as the supervisor does; the test makes the prompts and the end.
STORY_ENTRY = textwrap.dedent('''\
    import os, sys
    from pathlib import Path
    sys.path.insert(0, {scripts!r})
    from autopilot_driver import (
        cli, common, epicmerge, flows, plancmd, runcmd, sessions, steps, timing)


    def session(kind, sid, name=None, **meta):
        root = common.make_dirs(common.state_root() / 'sessions')
        name = name or f'20261210-13{{len(list(root.iterdir())) + 1:02d}}00-{{kind}}-s{{sid}}'
        sdir = common.make_dirs(root / name / 'inbox').parent
        common.write_json(sdir / 'session.json', {{
            'kind': kind, 'target': f'story {{sid}}', 'repo': os.getcwd(), 'argv': ['ralphex'],
            'flow': meta.pop('flow'), 'step': sid, 'queue_prompts': True,
            'policy': timing.load_policy(), 'created': common.now(), **meta}})
        common.write_json(sdir / 'state.json', {{
            'status': 'running', 'pid': int(os.environ['FAKE_SESSION_PID']), 'seq': 0,
            'events': []}})
        return name


    def open_step(flow, sid):
        wt = common.make_dirs(Path(os.environ['FAKE_WORKTREES']) / sid)
        flows.set_step(flow, sid, 'planning', reason='design worktree: the story starts')
        flows.record_step(flow, sid, worktree=str(wt), branch=f'story/{{sid}}')
        return {{'flow': flow, 'step': sid, 'worktree': str(wt), 'reused': False}}


    def start_plan(flow, sid, cli_args=(), max_restarts=2, report=False, desc=None,
                   no_context=False, block=''):
        return session('plan', sid, flow=flow)


    def start_run(flow, sid, plan, cli_args=(), max_restarts=5):
        name = session('run', sid, flow=flow, target=plan)
        flows.set_step(flow, sid, 'running', plan=plan, session=name)
        return {{'session': name, 'step': sid}}


    def merge_step(flow, sid, expect=None, expect_pr=None):  # only the end stages call it
        with flows.edit_flow(flow) as info:
            info['steps'][sid].update(state='done', merged_at=common.now(), cleaned=True)
            flows.free_dependents(info['steps'], sid)
        return {{'merged': True, 'state': 'done', 'ready': []}}


    def launch_reserved(sid, kind, target, cli_args, max_restarts, flow=None, extra=None,
                        prompt=None):
        if kind != 'run':  # a decision model: its supervisor and its fake CLI are real
            return launch(sid, kind, target, cli_args, max_restarts, flow, extra, prompt)
        session('run', extra['step'], sid, flow=flow, target=target,
                restore_from=extra['restore_from'])  # `AP resume` of a run
        return {{'session': sid}}


    launch, sessions.launch_reserved = sessions.launch_reserved, launch_reserved
    steps.open_step, plancmd.start_plan, runcmd.start_run = open_step, start_plan, start_run
    epicmerge.merge_step = merge_step
    sys.exit(cli.main())
    ''')


class ProcCase(FlowRepo):
    """A complex flow with `driver_steps = on` and real conductor processes. `entry`: the entry
    file of each conductor start (None: the real `autopilot.py`)."""

    entry = None

    def setUp(self):
        super().setUp()
        base = Path(self.tmp.name)
        fakebin = common.make_dirs(base / 'fake-bin')
        python_tool(fakebin / 'claude', FAKE_CLAUDE)
        self.mark = base / 'model-started'
        extra = {'AUTOPILOT_LAUNCH_METHOD': 'popen', 'AUTOPILOT_CONDUCT_POLL_S': '0.1',
                 'FAKE_MODEL_MARK': str(self.mark),
                 'PATH': str(fakebin) + os.pathsep + os.environ['PATH']}
        self.env.update(extra)
        patcher = mock.patch.dict(os.environ, extra)  # conductlaunch takes this environment
        patcher.start()
        self.addCleanup(patcher.stop)
        Path(self.env['AUTOPILOT_CONFIG']).write_text('driver_steps = on\n', encoding='utf-8')
        self.flow = flows.start_flow('complex', 'add a design step', str(self.repo))['flow']
        self.procs = []
        real = conductlaunch.jobs.launch_job

        def launch_job(argv, *args, **kwargs):  # keep the handle: the test kills and reaps it
            if self.entry is not None:
                argv = [self.entry if a == str(common.SCRIPT) else a for a in argv]
            job = real(argv, *args, **kwargs)
            self.procs.append(job.proc)
            return job
        patcher = mock.patch.object(conductlaunch.jobs, 'launch_job', launch_job)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.end_all)

    # the processes ----------------------------------------------------------------------------

    def end_all(self):
        for proc in self.procs:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=30)

    def kill(self):
        """Kill the newest conductor (no clean end: its lease, lock and watch stay)."""
        proc = self.procs[-1]
        proc.kill()
        proc.wait(timeout=30)

    def output(self):
        log = common.flow_dir(self.flow) / conductlaunch.FOLDER / conductlaunch.LOG
        return log.read_text(encoding='utf-8', errors='replace') if log.is_file() else ''

    def wait_for(self, test, what, alive=True):
        end = time.monotonic() + WAIT_S
        while time.monotonic() < end:
            # before the test: a conductor can make the value and end between the two
            ended = alive and self.procs and self.procs[-1].poll() is not None
            value = test()
            if value:
                return value
            if ended:
                self.fail(f'the conductor ended before {what}:\n{self.output()}')
            time.sleep(0.1)
        self.fail(f'no {what} in {WAIT_S} s:\n{self.output()}')

    def started(self):
        """A conductor process that wrote its pid into the record."""
        pid = self.procs[-1].pid
        self.wait_for(lambda: (conductrec.read(self.flow) or {}).get('pid') == pid,
                      'record of the new conductor')
        return pid

    def passes(self, n=10):
        """Give the live conductor n more poll passes (0.1 s each)."""
        time.sleep(n * 0.1)
        self.assertIsNone(self.procs[-1].poll(), self.output())

    def restart(self):
        """The real watchdog pass starts the lost conductor again."""
        before = len(self.procs)
        found = conductwatch.watch_pass()[conductwatch.key(self.flow)]
        self.assertEqual(found[0], conductwatch.RESTARTED, found)
        self.assertEqual(len(self.procs), before + 1)
        return self.started()

    def last_line(self):
        return json.loads(self.output().strip().splitlines()[-1])

    # the flow -----------------------------------------------------------------------------------

    def record(self):
        return conductrec.read(self.flow) or {}

    def flow_questions(self, **match):
        return [q for q in flows.flow_questions(self.flow)
                if all(q.get(k) == v for k, v in match.items())]


class KillCase(ProcCase):
    """A complex flow with `driver_steps = on`, its design session and real conductors."""

    def setUp(self):
        super().setUp()
        self.sdir = self.state / 'sessions' / SID
        (self.sdir / 'inbox').mkdir(parents=True)
        common.write_json(self.sdir / 'session.json', {
            'kind': 'plan', 'mode': 'design', 'target': 'add a design step',
            'repo': str(self.repo), 'argv': ['ralphex'], 'flow': self.flow,
            'queue_prompts': True, 'policy': timing.load_policy(), 'created': common.now()})
        self.sup = supervisor.Supervisor(self.sdir)
        self.addCleanup(self.sup.log.close)
        self.sup.proc = FakeProc()
        self.sup.save()

    def design_sessions(self):
        return sorted(d.name for d in (self.state / 'sessions').iterdir()
                      if (common.read_json(d / 'session.json', {}) or {}).get('mode') == 'design')

    def draft(self):
        (self.sdir / 'draft.md').write_text('# Epic\n\nThe draft.\n', encoding='utf-8')
        self.sup.handle_prompt({'kind': 'draft', 'question': 'Accept this design?',
                                'actions': ['accept', 'revise', 'edited', 'reject'],
                                'draft_file': str(self.sdir / 'draft.md'),
                                'edited_file': str(self.sdir / 'draft.md'),
                                'problems_file': None})

    def finish(self):
        """The design session writes the epic and ends with its result line."""
        path = self.repo / EPIC
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(COMPLETE, encoding='utf-8')
        st = common.read_json(self.sdir / 'state.json', {}) or {}
        common.write_json(self.sdir / 'state.json', dict(st, status='done', waiting=None,
                                                         epic_file=EPIC))
        common.append_jsonl(self.sdir / 'events.jsonl', {'seq': 900, 'kind': 'design-written',
                                                         'path': EPIC})

    def assert_nothing_twice(self, drafts=1, reviews=0):
        self.assertEqual(len(self.flow_questions(kind='draft')), drafts)
        self.assertEqual(len([q for q in flows.flow_questions(self.flow)
                              if q.get('design_review')]), reviews)
        self.assertEqual(self.design_sessions(), [SID])
        root = decide.decisions_dir(self.flow)
        self.assertFalse(root.is_dir() and any(root.iterdir()), 'no decision model starts')
        self.assertFalse(self.mark.exists(), 'no decision CLI starts')
        self.assertIsNone((flows.load_flow(self.flow).get('epic') or {}).get('branch'),
                          'no design start')


class KillAndRestart(KillCase):

    def test_a_kill_after_a_handled_prompt_and_after_the_review_question(self):
        self.draft()
        conductlaunch.start(self.flow, 'flow-kind')
        self.started()
        # the draft is handled: one queue question, the key in `handled`
        [draft] = self.wait_for(lambda: self.flow_questions(kind='draft'), 'draft question')
        handled = self.wait_for(lambda: self.record().get('handled'), 'handled prompt')
        self.assertEqual(list(handled.values()), [draft['qid']])
        self.kill()
        self.assertFalse(conductrec.alive(self.record()))
        self.restart()
        self.passes()
        self.assert_nothing_twice()
        rec = self.record()
        self.assertEqual((rec['handled'], rec['design_session']), (handled, SID))
        lease = common.read_json(self.sdir / 'worker.json', {})
        self.assertEqual((lease.get('pid'), lease.get('worker')),
                         (self.procs[-1].pid, 'driver'))
        # the user accepts the draft; the session writes the epic: the review question comes
        questions.answer(draft['qid'], action='accept')
        self.sup.process_inbox()
        self.finish()
        [review] = self.wait_for(
            lambda: [q for q in flows.flow_questions(self.flow) if q.get('design_review')],
            'design-review question')
        self.wait_for(lambda: self.record().get('review_qid') == review['qid'], 'review record')
        self.kill()
        self.assertEqual(self.record()['state'], 'waiting')
        # the second restart: the record says `waiting` and its step changed, so it is due
        found = conductwatch.watch_pass()[conductwatch.key(self.flow)]
        self.assertEqual(found[0], conductwatch.RESTARTED, found)
        self.started()
        self.passes()
        self.assert_nothing_twice(reviews=1)
        rec = self.record()
        self.assertEqual((rec['review_qid'], rec['state'], rec['stage']),
                         (review['qid'], 'waiting', 'design-review'))
        claim = flows.load_flow(self.flow)['workers']['driver']
        self.assertEqual((claim['stage'], claim['state']), ('design-review', 'active'))
        # a no: the stop path ends the flow, and the conductor ends with `stopped`
        questions.answer(review['qid'], choice=2)
        proc = self.procs[-1]
        proc.wait(timeout=WAIT_S)
        last = json.loads(self.output().strip().splitlines()[-1])
        self.assertEqual((last['conductor'], last['reason']), ('stopped', 'epic rejected'))
        self.assertEqual(self.record()['state'], 'stopped')
        self.assertIn(flows.load_flow(self.flow)['state'], flows.STOP_STATES)
        self.assertEqual(conductwatch.watch_pass()[conductwatch.key(self.flow)][0],
                         conductwatch.SKIP)  # a stopped record starts nothing


class StoryCase(ProcCase):
    """The flow after `design start`: stories A (1), B (2, needs A) and C (3) are queued, and
    the record is at the step `stories`. Each conductor runs STORY_ENTRY."""

    def setUp(self):
        super().setUp()
        base = Path(self.tmp.name)
        self.worktrees = base / 'wt'
        self.entry = str(base / 'story_conductor.py')
        Path(self.entry).write_text(STORY_ENTRY.format(scripts=str(SCRIPTS)), encoding='utf-8')
        extra = {'FAKE_WORKTREES': str(self.worktrees), 'FAKE_SESSION_PID': str(os.getpid())}
        self.env.update(extra)
        patcher = mock.patch.dict(os.environ, extra)
        patcher.start()
        self.addCleanup(patcher.stop)
        epic = self.repo / EPIC
        epic.parent.mkdir(parents=True, exist_ok=True)
        epic.write_text(STORIES, encoding='utf-8')
        flows.set_design(self.flow, epic, str(self.repo))  # `design start` queues the stories
        conductrec.update(self.flow, state='running', stage='stories', step='stories')
        self.sups = []

    # the stories --------------------------------------------------------------------------------

    def story(self, sid):
        return conductrec.story(self.record(), sid)

    def stories_at(self, stage, *sids):
        """The session field of stage (`plan` or `run`) of each story in sids, when each has
        one."""
        found = [self.story(sid)[f'{stage}_session'] for sid in sids]
        return found if all(found) else None

    def sessions(self, kind, sid):
        """The names of the sessions of kind of story sid."""
        metas = {d.name: common.read_json(d / 'session.json', {}) or {}
                 for d in (self.state / 'sessions').iterdir()}
        return sorted(name for name, meta in metas.items()
                      if meta.get('kind') == kind and meta.get('step') == sid)

    def end(self, name, **fields):
        """The session ends done (the fake runner wrote its result)."""
        sdir = self.state / 'sessions' / name
        st = common.read_json(sdir / 'state.json', {}) or {}
        common.write_json(sdir / 'state.json', dict(st, status='done', waiting=None, **fields))

    def end_plan(self, sid):
        """The plan session of story sid writes its plan file and ends done."""
        path = self.worktrees / sid / PLAN_REL
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(PLAN_TEXT, encoding='utf-8')
        self.end(self.story(sid)['plan_session'], plan_file=PLAN_REL)

    def merged(self, *sids):
        """`design merge` (Story 12) sets the stories done. The live conductor writes flow.json
        too, so the change is made under the flow lock."""
        with flows.edit_flow(self.flow) as info:
            for sid in sids:
                info['steps'][sid]['state'] = 'done'

    def draft(self, name):
        """The plan session shows its draft (a `Supervisor` object of this process)."""
        sdir = self.state / 'sessions' / name
        sup = supervisor.Supervisor(sdir)
        self.addCleanup(sup.log.close)
        sup.proc = FakeProc()
        sup.save()
        (sdir / 'draft.md').write_text('# Plan\n\nThe draft.\n', encoding='utf-8')
        sup.handle_prompt({'kind': 'draft', 'question': 'Accept this plan?',
                           'actions': ['accept', 'revise', 'edited', 'reject'],
                           'draft_file': str(sdir / 'draft.md'),
                           'edited_file': str(sdir / 'draft.md'), 'problems_file': None})
        return sup

    def lease(self, name):
        return common.read_json(self.state / 'sessions' / name / 'worker.json', {}) or {}

    def assert_one_start(self, *sids):
        """One plan session for each story in sids, at most one run, no decision model."""
        for sid in sids:
            with self.subTest(story=sid):
                self.assertEqual(len(self.sessions('plan', sid)), 1)
                self.assertLessEqual(len(self.sessions('run', sid)), 1)
        root = decide.decisions_dir(self.flow)
        self.assertFalse(root.is_dir() and any(root.iterdir()), 'no decision model starts')
        self.assertFalse(self.mark.exists(), 'no decision CLI starts')

    def claim(self):
        return (flows.load_flow(self.flow).get('workers') or {}).get(conductrec.LABEL) or {}


class StoryKill(StoryCase):

    def test_a_kill_in_the_plan_stage_and_in_the_run_stage(self):
        conductlaunch.start(self.flow, 'flow-kind')
        self.started()
        plan_a, plan_c = self.wait_for(lambda: self.stories_at('plan', '1', '3'),
                                       'plan sessions of A and C')
        self.assertNotIn('2', self.record()['stories'])  # B waits for A
        sup = self.draft(plan_a)
        [draft] = self.wait_for(lambda: self.flow_questions(kind='draft'), 'plan draft question')
        self.assertEqual((draft['question'], draft['session']), ('Accept the plan draft?', plan_a))
        handled = self.wait_for(lambda: self.record().get('handled'), 'handled prompt')
        # the kill in the plan stage: the restart starts no second plan session or question
        self.kill()
        self.restart()
        self.passes()
        self.assert_one_start('1', '3')
        self.assertEqual(len(self.flow_questions(kind='draft')), 1)
        rec = self.record()
        self.assertEqual(rec['handled'], handled)
        self.assertEqual([self.story(sid)['plan_session'] for sid in ('1', '3')], [plan_a, plan_c])
        self.assertEqual({sid: s['stage'] for sid, s in rec['stories'].items()},
                         {'1': 'plan', '3': 'plan'})
        self.assertEqual((self.claim()['stage'], self.claim()['state']), ('plan', 'active'))
        for name in (plan_a, plan_c):
            self.wait_for(lambda: self.lease(name).get('pid') == self.procs[-1].pid,
                          f'watch lease of {name}')
            self.assertEqual(self.lease(name).get('worker'), 'driver')
        # the user accepts the draft; the plan session writes the plan: the run starts
        questions.answer(draft['qid'], action='accept')
        sup.process_inbox()
        self.end_plan('1')
        [run_a] = self.wait_for(lambda: self.stories_at('run', '1'), 'run of A')
        self.wait_for(lambda: flows.load_flow(self.flow)['steps']['1'].get('state') == 'running',
                      'A running')
        # the kill in the run stage: the restart starts no second run
        self.kill()
        self.restart()
        self.passes()
        self.assert_one_start('1', '3')
        self.assertEqual(self.sessions('run', '1'), [run_a])
        self.assertEqual(self.sessions('run', '3'), [])
        a = self.story('1')
        self.assertEqual((a['stage'], a['run_session'], a['plan_file']), ('run', run_a, PLAN_REL))
        self.assertEqual(flows.load_flow(self.flow)['steps']['1']['session'], run_a)
        self.wait_for(lambda: self.lease(run_a).get('pid') == self.procs[-1].pid,
                      'watch lease of the run')
        self.assertEqual((self.claim()['stage'], self.claim()['state']), ('run', 'active'))
        # the run ends: A waits for its merge, and the record waits
        self.end(run_a)
        self.wait_for(lambda: self.story('1')['stage'] == 'ran', 'A ran')
        self.passes()
        self.assertEqual((self.record()['state'], self.record()['step']), ('waiting', 'stories'))
        self.assertEqual(len(self.procs), 3)


class EndKill(StoryCase):
    """The end stages are on in the conductors of this class. The run of story A is published
    already, so no conductor runs the real publish."""

    PR = 'https://github.com/o/r/pull/11'
    POLL_S = 0.3

    def setUp(self):
        super().setUp()
        base = Path(self.tmp.name)
        python_tool(base / 'fake-bin' / 'gh', FAKE_CHECKS)
        self.calls_file, self.answer_file = base / 'ci-calls.jsonl', base / 'ci-answer'
        # a patch of `ciwait` does not reach a conductor process: its environment does
        patcher = mock.patch.dict(os.environ, {
            'AUTOPILOT_CI_POLL_S': str(self.POLL_S), 'AUTOPILOT_CI_NONE_S': '0',
            'FAKE_CI_CALLS': str(self.calls_file), 'FAKE_CI_ANSWER': str(self.answer_file)})
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop(conductend.SWITCH)  # the patch of os.environ puts it back
        self.checks(status='IN_PROGRESS')

    def checks(self, conclusion='', status='COMPLETED'):
        """What the fake `gh` prints from now on. The replace is atomic: a lookup of the live
        conductor reads the old or the new answer, never a part."""
        common.atomic_write(self.answer_file, json.dumps(
            {'state': 'OPEN', 'statusCheckRollup': [run_check(conclusion, status)]}))

    def lookups(self):
        """The lookups so far: the fake `gh` appends one line for each."""
        return len(self.calls_file.read_text().splitlines()) if self.calls_file.exists() else 0

    def checked(self):
        """The CI record of story A after a lookup, else None."""
        ci = self.story('1')['ci'] or {}
        return ci if ci.get('checks') else None

    def notes(self, text):
        entries = common.read_jsonl(common.flow_dir(self.flow) / 'decisions.jsonl')
        return [e for e in entries if e.get('kind') == 'note' and e.get('text') == text]

    def to_ci(self):
        """A real conductor takes story A to its CI wait."""
        conductlaunch.start(self.flow, 'flow-kind')
        self.started()
        self.wait_for(lambda: self.stories_at('plan', '1'), 'plan session of A')
        self.end_plan('1')
        [run] = self.wait_for(lambda: self.stories_at('run', '1'), 'run of A')
        flows.record_step(self.flow, '1', pr=self.PR, published_sha='sha-1',
                          published_session=run, published_status='done')
        self.end(run)
        return run

    def test_a_kill_in_the_ci_wait_goes_on_with_the_same_wait(self):
        run = self.to_ci()
        self.wait_for(self.checked, 'first lookup')
        # no conductor writes the record while the test holds its lock: the kill leaves no lock
        # file of the dead process, and the record is the one that the next conductor finds
        with common.file_lock(common.flow_dir(self.flow) / conductrec.LOCK):
            before = self.checked()
            self.kill()
        self.assertEqual((self.story('1')['stage'], before['url']), ('ci', self.PR))
        self.assertEqual((before['checks']['result'], before['checks']['errors']), (None, 0))
        count = self.lookups()
        self.assertGreaterEqual(count, 1)
        self.restart()
        # a lookup that the kill stopped can still write its line: so two lines more, not one
        self.wait_for(lambda: self.lookups() >= count + 2, 'lookup after the restart')
        after = self.wait_for(
            lambda: self.checked()['checks']['polled'] > before['checks']['polled']
            and self.checked(), 'record of a lookup after the restart')
        self.assertEqual((after['t'], after['url'], after['checks']['result']),
                         (before['t'], self.PR, None))
        # the first lookup of the new conductor came when the next one of the old wait was due
        self.assertGreaterEqual(after['checks']['polled'] - before['checks']['polled'],
                                self.POLL_S)
        self.assertEqual(self.story('1')['stage'], 'ci')
        # the checks pass: the same wait ends, and the dependent story starts
        self.checks('SUCCESS')
        self.wait_for(lambda: self.story('1')['stage'] == 'ended', 'end of A')
        self.wait_for(lambda: self.stories_at('plan', '2'), 'plan session of B')
        story = self.story('1')
        self.assertEqual((story['ci']['t'], story['ci']['checks']['result']),
                         (before['t'], 'passed'))
        self.assertEqual((self.sessions('run', '1'), story['run_session']), ([run], run))
        for text, times in (('the conductor waits for the checks of story 1', 1),
                            ('the conductor published story 1', 0),
                            ('the conductor merged story 1', 1)):
            with self.subTest(note=text):
                self.assertEqual(len(self.notes(text)), times)
        self.assertEqual(self.flow_questions(), [])
        self.assertEqual(len(self.procs), 2)
        self.assert_one_start('1', '2', '3')


class StoryEndRule(StoryCase):

    def test_the_live_conductor_waits_until_each_story_ended(self):
        conductlaunch.start(self.flow, 'flow-kind')
        pid = self.started()
        self.wait_for(lambda: self.stories_at('plan', '1', '3'), 'plan sessions of A and C')
        self.end_plan('1')
        self.end_plan('3')
        runs = self.wait_for(lambda: self.stories_at('run', '1', '3'), 'runs of A and C')
        for name in runs:
            self.end(name)
        self.wait_for(lambda: [self.story(sid)['stage'] for sid in ('1', '3')] == ['ran', 'ran'],
                      'A and C ran')
        # A and C wait for their merge, B for A: the record waits, the process stays alive
        self.passes()
        rec = self.record()
        self.assertEqual((rec['state'], rec['step']), ('waiting', 'stories'))
        self.assertNotIn('2', rec['stories'])
        self.assertEqual(flows.load_flow(self.flow)['steps']['2']['state'], 'queued')
        self.merged('1', '3')
        # the same process starts B: its plan, then its run
        self.wait_for(lambda: self.stories_at('plan', '2'), 'plan session of B')
        self.end_plan('2')
        [run_b] = self.wait_for(lambda: self.stories_at('run', '2'), 'run of B')
        self.end(run_b)
        self.wait_for(lambda: self.story('2')['stage'] == 'ran', 'B ran')
        self.passes()
        self.assertEqual(self.record()['state'], 'waiting')  # B waits for its merge
        self.assertEqual(self.record()['pid'], pid)
        self.merged('2')
        proc = self.procs[-1]
        proc.wait(timeout=WAIT_S)
        last = self.last_line()
        self.assertEqual((last['flow'], last['conductor']), (self.flow, 'done'))
        rec = self.record()
        self.assertEqual((rec['state'], rec['step']), ('done', 'done'))
        self.assertEqual({sid: s['stage'] for sid, s in rec['stories'].items()},
                         {'1': 'ended', '2': 'ended', '3': 'ended'})
        self.assertEqual(len(self.procs), 1)
        self.assert_one_start('1', '2', '3')
        for sid in ('1', '2', '3'):
            self.assertEqual(len(self.sessions('run', sid)), 1)
        self.assertEqual(self.claim()['state'], 'released')
        self.assertEqual(conductwatch.watch_pass()[conductwatch.key(self.flow)][0],
                         conductwatch.SKIP)  # a done record starts nothing


class ChangeKill(StoryCase):
    """One change request of the running run of story 1, and a kill at each step of its apply:

        kill                                       the restart finds
        SIGKILL while the run goes to its stop     the stop in the inbox
        SIGKILL while the decision model works     the decision, which goes on
        `change.revised`: no commit yet            the revised plan
        `change.committed`: not in the record      the commit
        `change.resumed`: no line says so yet      the resumed run

    Note: the last three are crash points, where the conductor process ends itself as a SIGKILL
    does. After each kill a real watchdog pass starts the next conductor. At the end there is one
    stop, one decision, one commit, one resumed run and one `applied` line.
    """

    DONE = PLAN_TEXT.replace('- [ ] a', '- [x] a')

    def setUp(self):
        super().setUp()
        base = Path(self.tmp.name)
        python_tool(base / 'fake-bin/claude', FAKE_REVISER)
        self.gate = base / 'model-gate'  # the decision model waits for it
        extra = {'FAKE_MODEL_GATE': str(self.gate), 'FAKE_MODEL_PLAN': PLAN_REL}
        self.env.update(extra)
        patcher = mock.patch.dict(os.environ, extra)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.wt = self.worktrees / '1'
        git(self.repo, 'worktree', 'add', '-q', '-b', 'story/1', str(self.wt))
        self.addCleanup(self.end_models)

    def end_models(self):
        """No supervisor of a decision model outlives the test, also when the test failed."""
        self.end_all()  # first: a live conductor can start one more model
        self.gate.touch()
        for name in self.decides():
            self.wait_for(lambda: self.supervisor_gone(name), f'end of {name}', alive=False)

    def supervisor_gone(self, name):
        st = common.read_json(self.state / 'sessions' / name / 'state.json', {}) or {}
        return st.get('status') in sessions.ENDED \
            and common.owner_gone(st.get('pid'), st.get('pid_token'))

    # the state ----------------------------------------------------------------------------------

    def decides(self):
        """The sessions of the decision models."""
        return sorted(d.name for d in (self.state / 'sessions').iterdir()
                      if (common.read_json(d / 'session.json', {}) or {}).get('kind') == 'decide')

    def models(self):
        """The folder of each start of the decision model."""
        return self.mark.read_text(encoding='utf-8').splitlines() if self.mark.is_file() else []

    def batch(self):
        return conductrec.change(self.record(), '1')

    def stops(self, run):
        """The stops in the inbox of the run."""
        found = [common.read_json(path) for path in
                 sorted((self.state / 'sessions' / run / 'inbox').glob('*.json'))]
        return [(m.get('stop_after_task'), m.get('by')) for m in found]

    def line_states(self):
        return [line['state'] for line in changes.lines(self.flow)]

    def commits(self):
        """The subjects of the commits that the change requests made, newest first."""
        return [s for s in git(self.wt, 'log', '--format=%s').splitlines()
                if s.startswith('docs(plan): ')]

    # the run ------------------------------------------------------------------------------------

    def running(self):
        """The run of story 1 made and committed its first task; its session."""
        conductlaunch.start(self.flow, 'flow-kind')
        self.started()
        self.wait_for(lambda: self.stories_at('plan', '1'), 'plan session of A')
        self.end_plan('1')
        [run] = self.wait_for(lambda: self.stories_at('run', '1'), 'run of A')
        (self.wt / PLAN_REL).write_bytes(self.DONE.encode('utf-8'))
        git(self.wt, 'add', '-A')
        git(self.wt, 'commit', '-qm', 'feat: one')
        return run

    def stops_after_task(self, run):
        """The supervisor of the run takes the stop. The state comes first, so no pass sees a run
        at work with no stop in its inbox."""
        sdir = self.state / 'sessions' / run
        common.write_json(sdir / 'state.json', dict(common.read_json(sdir / 'state.json'),
                                                    status='stopped', stopped_after='Task 1/2'))
        for path in (sdir / 'inbox').glob('*.json'):
            path.unlink()

    # the kills ----------------------------------------------------------------------------------

    def restart_until(self, point):
        """The watchdog starts the next conductor, which ends at the crash point; its process."""
        with mock.patch.dict(os.environ, {'AUTOPILOT_CRASH_AT': point}):
            self.restart()
        return self.procs[-1]

    def assert_crashed(self, proc):
        self.assertEqual(proc.wait(timeout=WAIT_S), 137, self.output())  # common.crash_point

    def test_a_change_is_applied_once_with_a_kill_at_each_step(self):
        run = self.running()
        cid = self.ap('change', 'add', '--flow', self.flow, '--step', '1', '--text',
                      'Add a column to the list')['id']
        # the run goes to the end of its task
        self.wait_for(lambda: self.stops(run), 'stop of the run')
        self.kill()
        self.assertEqual(self.batch()['phase'], 'stopping')
        self.restart()
        self.passes()
        self.assertEqual(self.stops(run), [(True, 'autopilot')])
        # the decision model works on the plan
        self.stops_after_task(run)
        self.wait_for(self.models, 'decision model')
        self.kill()
        self.assertEqual((self.batch()['phase'], self.commits()), ('revising', []))
        proc = self.restart_until('change.revised')
        self.passes()
        self.gate.touch()
        self.assert_crashed(proc)
        self.assertIn('### Task 2: a column', (self.wt / PLAN_REL).read_text(encoding='utf-8'))
        self.assertEqual(self.commits(), [])
        # the commit
        self.assert_crashed(self.restart_until('change.committed'))
        message = f'docs(plan): apply change request {self.flow}.{cid} to story 1'
        self.assertEqual((self.commits(), self.batch()['done']), ([message], []))
        self.assertEqual(self.sessions('run', '1'), [run])
        # the resume
        self.assert_crashed(self.restart_until('change.resumed'))
        self.assertEqual((self.batch()['phase'], self.batch()['done']), ('resuming', [cid]))
        self.assertEqual(len(self.sessions('run', '1')), 2)
        self.assertNotIn('applied', self.line_states())
        self.restart()
        self.wait_for(lambda: self.batch()['phase'] is None, 'end of the batch')
        self.passes()
        self.assert_applied_once(cid, run, message)
        self.assertEqual(len(self.procs), 6)

    def assert_applied_once(self, cid, run, message):
        view = changes.view(self.flow, cid)
        self.assertEqual((view['state'], view['task']), ('applied', 2))
        self.assertEqual(self.line_states(), ['recorded', 'applying', 'applying', 'applied'])
        [folder] = [d for d in decide.decisions_dir(self.flow).iterdir()
                    if decide.ID_RE.fullmatch(d.name)]
        rec = common.read_json(folder / 'decision.json')
        self.assertEqual((rec['event'], rec['outcome'], len(rec['starts'])),
                         ('plan-change', 'fixed', 1))
        self.assertEqual(len(self.decides()), 1)
        [model] = self.models()
        self.assertTrue(os.path.samefile(model, self.wt))
        self.assertEqual(self.commits(), [message])
        self.assertEqual(git(self.wt, 'status', '--porcelain'), '')
        [resumed] = [name for name in self.sessions('run', '1') if name != run]
        meta = common.read_json(self.state / 'sessions' / resumed / 'session.json')
        self.assertEqual((meta['restore_from'], meta['target']), (run, PLAN_REL))
        self.assertTrue(os.path.samefile(meta['repo'], self.wt))
        self.assertEqual(self.stops(resumed), [])
        self.assertEqual(self.story('1')['run_session'], resumed)  # the conductor follows it
        self.assertEqual(flows.load_flow(self.flow)['steps']['1']['session'], resumed)
        self.assertEqual(flows.flow_questions(self.flow), [])


class Processes(FlowRepo):
    """Real conductor processes (popen) of `flow conduct` and `flow kind`."""

    def setUp(self):
        super().setUp()
        self.env['AUTOPILOT_LAUNCH_METHOD'] = 'popen'
        patcher = mock.patch.dict(os.environ, {'AUTOPILOT_LAUNCH_METHOD': 'popen'})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.flow = flows.start_flow('complex', 'add a design step', str(self.repo))['flow']

    def key_on(self):
        Path(self.env['AUTOPILOT_CONFIG']).write_text('driver_steps = on\n', encoding='utf-8')

    def test_a_second_real_conductor_exits_at_once(self):
        self.key_on()
        with common.file_lock(common.flow_dir(self.flow) / conductor.LOCK):
            out = self.ap('flow', 'conduct', '--flow', self.flow)
        self.assertEqual(out, {'flow': self.flow, 'conductor': 'busy',
                               'reason': 'another conductor runs this flow'})

    def test_the_key_off_conductor_exits_with_no_work(self):
        # the key is on by default (Story 14): only the value off keeps the old worker path
        Path(self.env['AUTOPILOT_CONFIG']).write_text('driver_steps = off\n', encoding='utf-8')
        out = self.ap('flow', 'conduct', '--flow', self.flow)
        self.assertEqual((out['conductor'], out['reason']), ('idle', 'driver_steps is off'))
        self.assertIsNone(conductrec.read(self.flow))

    def test_flow_kind_starts_a_detached_conductor(self):
        self.key_on()
        flow = flows.start_flow(None, 'add a design step', str(self.repo))['flow']
        log = common.flow_dir(flow) / 'conductor' / 'conductor.log'
        procs, real = [], jobs.launch_job

        def launch_job(*args, **kwargs):  # keep the handle: the test reaps its child
            job = real(*args, **kwargs)
            procs.append(job.proc)
            return job
        self.addCleanup(lambda: [p.wait(timeout=WAIT_S) for p in procs if p is not None])
        # the test holds the lock: the detached conductor finds it and exits at once
        with common.file_lock(common.flow_dir(flow) / conductor.LOCK), \
                mock.patch.object(gate, 'epic_refusal', return_value=None), \
                mock.patch.object(jobs, 'launch_job', launch_job):
            self.addCleanup(os.chdir, os.getcwd())
            os.chdir(self.repo)
            out = flowcmd.set_kind(flow, 'complex')
            self.assertEqual((out['conductor']['by'], out['conductor']['method']),
                             ('flow-kind', 'popen'))
            deadline = time.monotonic() + WAIT_S
            while time.monotonic() < deadline and 'busy' not in (
                    log.read_text(encoding='utf-8') if log.is_file() else ''):
                time.sleep(0.2)
        last = json.loads(log.read_text(encoding='utf-8').strip().splitlines()[-1])
        self.assertEqual((last['flow'], last['conductor']), (flow, 'busy'))


if __name__ == '__main__':
    unittest.main()
