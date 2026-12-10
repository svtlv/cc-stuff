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
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)
from autopilot_driver import (  # noqa: E402
    common, conductlaunch, conductor, conductrec, conductwatch, decide, flowcmd, flows, gate, jobs,
    questions, supervisor, timing)
from test_autopilot import python_tool  # noqa: E402
from test_autopilot_conductor_prompt import FakeProc, SID  # noqa: E402
from test_autopilot_design import COMPLETE  # noqa: E402
from test_autopilot_flows import FlowRepo  # noqa: E402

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


class KillCase(FlowRepo):
    """A complex flow with `driver_steps = on`, its design session and real conductors."""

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
        self.procs = []
        real = conductlaunch.jobs.launch_job

        def launch_job(*args, **kwargs):  # keep the handle: the test kills and reaps the process
            job = real(*args, **kwargs)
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
            value = test()
            if value:
                return value
            if alive and self.procs and self.procs[-1].poll() is not None:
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
        found = conductwatch.watch_pass()[conductwatch.key(self.flow)]
        self.assertEqual(found[0], conductwatch.RESTARTED, found)
        self.assertEqual(len(self.procs), 2)
        return self.started()

    # the flow -----------------------------------------------------------------------------------

    def record(self):
        return conductrec.read(self.flow) or {}

    def flow_questions(self, **match):
        return [q for q in flows.flow_questions(self.flow)
                if all(q.get(k) == v for k, v in match.items())]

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
