"""Autopilot 2: triage (flow kind), the approved epic revision, flow stop, story names and the
inline loop of one chat that is orchestrator and worker at once."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import types
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / 'autopilot/skills/autopilot/scripts/autopilot.py'
sys.path.insert(0, str(DRIVER.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from autopilot_driver import (  # noqa: E402
    cli, common, conductlaunch, conductrec, conductwatch, designstart, flowcmd, flowdone, flows,
    gate, jobs, layout, questions, sessions, simplestory, supervisor)
import autopilot_ready  # noqa: E402
import test_autopilot  # noqa: E402  (a module import: its test classes do not run twice)
import test_autopilot_kill as kill  # noqa: E402  (a module import: its tests do not run twice)
from test_autopilot_flows import DESIGN  # noqa: E402
from test_autopilot_flowwatch import FlowState, dead_pid  # noqa: E402
from test_autopilot_questions import default_policy  # noqa: E402
from test_autopilot_steps import EpicRepo, SMALL  # noqa: E402


class Triage(FlowState):
    """The triage commands; no conductor starts (SimpleConductor tests the start)."""

    def setUp(self):
        super().setUp()
        autopilot_ready.driver_off(self.env['AUTOPILOT_CONFIG'])

    def test_a_flow_without_a_kind_waits_for_triage(self):
        out = self.ap('flow', 'start', '--task', 'build the digest platform')
        flow = out['flow']
        self.assertEqual((out['kind'], out['stage']), ('pending', 'triage'))
        # the triage question has a flow ID for the queue
        q = questions.add(flow, 'orchestrator', 'One story or an epic?', 'two parts',
                          'triage', options=['one story', 'an epic'], recommend=2)
        self.assertEqual(q['head'], True)
        wait = f'flow {flow} waits for triage: record the result first with flow kind'
        self.write('docs/plans/x.md', '# Plan: x\n\n### Task 1: a\n\n- [ ] a\n')
        for argv in (('plan', '--desc', 'x', '--flow', flow),
                     ('run', '--plan', 'docs/plans/x.md', '--flow', flow),
                     ('plan-review', 'docs/plans/x.md', '--flow', flow),
                     ('design', 'start', DESIGN, '--flow', flow)):
            with self.subTest(command=argv[0]):
                code, err = self.ap(*argv, ok=False)
                self.assertEqual(code, 1)
                self.assertIn(wait, err['error'])
        questions.answer(q['qid'], choice=2, by='user')
        kind = self.ap('flow', 'kind', '--flow', flow, '--kind', 'complex', '--reason', 'an epic')
        self.assertEqual(kind, {'flow': flow, 'kind': 'complex', 'stage': 'design'})
        info = self.flow_json(flow)
        self.assertEqual((info['kind'], info['stage'], info['triage']['reason']),
                         ('complex', 'design', 'an epic'))
        code, err = self.ap('flow', 'kind', '--flow', flow, '--kind', 'simple', ok=False)
        self.assertEqual(err['error'], f'flow {flow} is complex already: triage records its '
                                       'result once')
        notes = [json.loads(line).get('text') for line in (self.state / 'flows' / flow /
                 'decisions.jsonl').read_text(encoding='utf-8').splitlines()]
        self.assertIn('triage: an epic (complex)', notes)

    def test_a_flow_with_a_kind_skips_triage(self):
        out = self.ap('flow', 'start', '--kind', 'simple', '--task', 'add caching')
        self.assertEqual((out['kind'], out['stage']), ('simple', 'plan'))
        code, err = self.ap('flow', 'kind', '--flow', out['flow'], '--kind', 'complex', ok=False)
        self.assertIn('is simple already', err['error'])

    def test_a_flow_records_the_plan_file_that_it_starts_with(self):
        start = ('flow', 'start', '--kind', 'simple', '--task', 'add caching', '--plan')
        code, err = self.ap(*start, 'no-plan.md', ok=False)
        self.assertIn('no such file', err['error'])
        (self.repo / 'plan.md').write_text('# Plan: x\n', encoding='utf-8')
        out = self.ap(*start, 'plan.md')
        recorded = flows.load_flow(out['flow'])['plan']
        self.assertTrue(Path(recorded).samefile(self.repo / 'plan.md'), recorded)


# a fake runner: only its version line matters; the note pads the file, so each install has
# its own size (the version record is stale at a new size, with no help of a time stamp)
RUNNER = """import sys
if sys.argv[1:] == ['--version']:
    print('ralphex {version}')
# {note}
"""


class OldRunner(FlowState):
    """A fake runner that has no design step."""

    def setUp(self):
        super().setUp()
        folder = Path(self.tmp.name) / 'runner'
        folder.mkdir()
        self.runner = folder / 'ralphex-fake'
        self.installs = 0
        self.install('v1.7.0-windows.6')
        # the fence says that the runner has the design step; this test needs the real check
        self.env.pop('AUTOPILOT_DESIGN', None)
        self.env['AUTOPILOT_CLI'] = str(self.runner)
        # no conductor: the gate only (SimpleConductor turns the key on in the repository file,
        # which wins over this global one)
        autopilot_ready.driver_off(self.env['AUTOPILOT_CONFIG'])

    def install(self, version):
        """The fake runner prints this version; a new size makes the version record stale."""
        self.installs += 1
        self.runner = kill.executable(self.runner, RUNNER.format(version=version,
                                                                 note='x' * self.installs))

    def refusal(self, *argv, again='flow kind'):
        code, out = self.ap(*argv, ok=False)
        self.assertEqual(code, 1)
        self.assertIn('- the plan runner is older than v1.7.0-windows.7 and cannot write an epic: '
                      'upgrade it: run the autopilot-setup skill', out['error'])
        self.assertTrue(out['error'].endswith(f'\nrun {again} again after the upgrade'))
        return out['error']


class EpicGate(OldRunner):
    """flow kind and flow start refuse an epic when the runner has no design step."""

    def test_flow_kind_complex_is_refused_and_the_flow_stays_pending(self):
        flow = self.ap('flow', 'start', '--task', 'build the digest platform')['flow']
        self.refusal('flow', 'kind', '--flow', flow, '--kind', 'complex')
        info = self.flow_json(flow)
        self.assertEqual((info['kind'], info['stage']), ('pending', 'triage'))
        self.assertNotIn('triage', info)
        decisions = self.state / 'flows' / flow / 'decisions.jsonl'
        self.assertNotIn('triage', decisions.read_text(encoding='utf-8') if decisions.exists()
                         else '')
        self.install('v1.7.0-windows.7')  # the upgrade: the same command passes
        out = self.ap('flow', 'kind', '--flow', flow, '--kind', 'complex')
        self.assertEqual(out, {'flow': flow, 'kind': 'complex', 'stage': 'design'})
        self.assertEqual(self.flow_json(flow)['kind'], 'complex')

    def test_flow_kind_simple_needs_no_design_step(self):
        flow = self.ap('flow', 'start', '--task', 'add caching')['flow']
        out = self.ap('flow', 'kind', '--flow', flow, '--kind', 'simple')
        self.assertEqual((out['kind'], out['stage']), ('simple', 'plan'))

    def test_a_flow_that_is_not_pending_gets_the_already_recorded_error(self):
        flow = self.ap('flow', 'start', '--kind', 'simple', '--task', 'add caching')['flow']
        code, err = self.ap('flow', 'kind', '--flow', flow, '--kind', 'complex', ok=False)
        self.assertEqual(code, 1)
        self.assertEqual(err['error'], f'flow {flow} is simple already: triage records its '
                                       'result once')
        self.assertEqual(self.flow_json(flow)['kind'], 'simple')

    def test_an_unknown_flow_gets_the_unknown_flow_error(self):
        code, err = self.ap('flow', 'kind', '--flow', 'flow-20261207-120000-ffff', '--kind',
                            'complex', ok=False)
        self.assertEqual(code, 1)
        self.assertIn('unknown flow', err['error'])

    def test_flow_start_complex_is_refused_and_makes_no_flow(self):
        self.refusal('flow', 'start', '--kind', 'complex', '--task', 'build the digest platform',
                     again='flow start')
        self.assertEqual(list((self.state / 'flows').glob('*')), [])
        self.install('v1.7.0-windows.7')
        out = self.ap('flow', 'start', '--kind', 'complex', '--task', 'build the digest platform')
        self.assertEqual((out['kind'], out['stage']), ('complex', 'design'))

    def test_the_other_ways_to_start_still_work(self):
        simple = self.ap('flow', 'start', '--kind', 'simple', '--task', 'add caching')
        self.assertEqual((simple['kind'], simple['stage']), ('simple', 'plan'))
        pending = self.ap('flow', 'start', '--task', 'build the digest platform')
        self.assertEqual((pending['kind'], pending['stage']), ('pending', 'triage'))

    def test_a_runner_that_prints_no_version_never_blocks(self):
        self.runner = kill.executable(self.runner, 'print("ralphex dev build")\n')
        out = self.ap('flow', 'start', '--kind', 'complex', '--task', 'build the digest platform')
        self.assertEqual(out['kind'], 'complex')

    def test_a_missing_runner_is_a_matter_of_the_general_gate(self):
        self.env['AUTOPILOT_CLI'] = str(self.runner) + '-gone'
        code, err = self.ap('flow', 'start', '--kind', 'complex', '--task', 'x', ok=False)
        self.assertEqual(code, 1)
        self.assertIn('nothing starts', err['error'])
        self.assertNotIn('cannot write an epic', err['error'])


class SimpleConductor(OldRunner):
    """The conductor of a SIMPLE flow (Story 15). The commands run in this process, the launch is a
    fake, and the runner is too old for an epic."""

    def setUp(self):
        super().setUp()
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.repo)
        self.launched, self.gates = [], []
        patcher = unittest.mock.patch.dict(os.environ, {'AUTOPILOT_CLI': str(self.runner)})
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop('AUTOPILOT_DESIGN', None)  # patch.dict puts it back
        for target, name, value in (
                (conductlaunch, 'start', self.fake_start),
                (gate, 'require_ready', self.watched('require_ready', gate.require_ready)),
                (gate, 'epic_refusal', self.watched('epic_refusal', gate.epic_refusal))):
            patcher = unittest.mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.key('on')

    def key(self, value):
        self.write('.autopilot/config', f'driver_steps = {value}\n')

    def fake_start(self, flow, by):
        self.launched.append((flow, by))
        return {'flow': flow, 'by': by, 'method': 'popen', 'pid': 1}

    def watched(self, name, real):
        """The real function of `gate`, with its name in self.gates at each call."""
        def call(*args, **kwargs):
            self.gates.append(name)
            return real(*args, **kwargs)
        return call

    def run_here(self, *argv, code=0):
        """The last JSON line of a driver command in this process."""
        args, out, got = cli.build_parser().parse_args(argv), io.StringIO(), 0
        with contextlib.redirect_stdout(out):
            try:
                args.fn(args)
            except SystemExit as exc:
                got = exc.code
        self.assertEqual(got, code, out.getvalue())
        return json.loads(out.getvalue().strip().splitlines()[-1])

    def starts(self):
        """(name, command) of each way to start a flow with a task or a plan file."""
        (self.repo / 'plan.md').write_text('# Plan: x\n', encoding='utf-8')
        start = ('flow', 'start', '--kind', 'simple', '--task', 'add caching')
        return (('task', start), ('plan file', (*start, '--plan', 'plan.md')))

    def pending(self):
        flow = self.run_here('flow', 'start', '--task', 'add caching')['flow']
        self.gates.clear()
        return flow

    def test_flow_start_simple_starts_the_conductor(self):
        for name, argv in self.starts():
            with self.subTest(start=name):
                self.launched.clear()
                self.gates.clear()
                out = self.run_here(*argv)
                flow = out['flow']
                self.assertEqual(self.launched, [(flow, 'flow-start')])
                self.assertEqual((out['kind'], out['stage'], out['conductor']['by']),
                                 ('simple', 'plan', 'flow-start'))
                self.assertEqual(self.gates, ['require_ready'])
                rec, info = conductrec.read(flow), flows.load_flow(flow)
                self.assertEqual((rec['state'], rec['pid']), ('running', None))
                self.assertIs(conductrec.restart_due(flow, flowdone.flow_finished(info)), True)
                if name == 'task':
                    self.assertIsNone(info['plan'])
                else:  # the conductor reads the plan file in flow.json
                    self.assertTrue(Path(info['plan']).samefile(self.repo / 'plan.md'))
                [note] = [e for e in common.read_jsonl(common.flow_dir(flow) / 'decisions.jsonl')
                          if e.get('text') == 'started the conductor (popen)']
                self.assertEqual(note['reason'], simplestory.DRIVER_RUNS['simple'])

    def test_flow_kind_simple_starts_the_conductor(self):
        flow = self.pending()
        self.assertEqual(self.launched, [])  # a flow in triage has no conductor
        self.assertIsNone(conductrec.read(flow))
        out = self.run_here('flow', 'kind', '--flow', flow, '--kind', 'simple')
        self.assertEqual(self.launched, [(flow, 'flow-kind')])
        self.assertEqual((out['kind'], out['conductor']['by']), ('simple', 'flow-kind'))
        self.assertEqual(self.gates, [])
        self.assertIs(conductrec.owns(flow, False), True)

    def test_a_kind_call_after_a_stop_before_the_record_starts_the_conductor(self):
        flow = self.pending()
        self.run_here('flow', 'kind', '--flow', flow, '--kind', 'simple')
        (common.flow_dir(flow) / conductrec.RECORD).unlink()  # the stop came before the record
        self.launched.clear()
        out = self.run_here('flow', 'kind', '--flow', flow, '--kind', 'simple')
        self.assertEqual(self.launched, [(flow, 'flow-kind')])
        self.assertEqual((out['kind'], out['conductor']['by']), ('simple', 'flow-kind'))
        self.assertIsNotNone(conductrec.read(flow))
        self.run_here('flow', 'kind', '--flow', flow, '--kind', 'simple', code=1)  # a record: no retry
        self.run_here('flow', 'kind', '--flow', flow, '--kind', 'complex', code=1)  # another kind
        self.assertEqual(len(self.launched), 1)

    def test_the_watchdog_is_asked_for_before_the_flow_is_made(self):
        """A stop right after the one write of flow.json still finds a watchdog: it was asked
        for first, and it stays 30 minutes without work."""
        seen = []

        def asked(sdir):
            seen.append((Path(sdir).name, Path(sdir).exists()))
        with unittest.mock.patch.object(flowcmd.watchdogjob, 'session_start', side_effect=asked):
            self.run_here(*self.starts()[0][1])
        [flow] = [p.name for p in (self.state / 'flows').iterdir()]
        self.assertEqual(seen[0], (flow, False))  # the flow folder does not exist yet
        self.assertEqual(len(seen), 3)  # before the flow, after it, and in the conductor start

    def test_a_stop_after_the_flow_is_made_leaves_a_lost_conductor(self):
        """flow start --kind keeps the launch intent in its first write: a stop right after it
        leaves a flow that the watchdog gives a record and a conductor."""
        calls = []

        def second_call_stops(sdir):
            calls.append(sdir)
            if len(calls) == 2:
                raise KeyboardInterrupt
        with unittest.mock.patch.object(flowcmd.watchdogjob, 'session_start',
                                        side_effect=second_call_stops):
            with self.assertRaises(KeyboardInterrupt):
                self.run_here(*self.starts()[0][1])
        [flow] = [p.name for p in (self.state / 'flows').iterdir()]
        info = flows.load_flow(flow)
        self.assertIs(info['conduct'], True)  # the launch intent is in the first write
        self.assertEqual(self.launched, [])
        self.assertEqual(conductwatch.record_flows(), [flow])
        self.assertIsNotNone(conductwatch.work_left(flow)[1])
        self.assertIsNotNone(conductrec.read(flow))

    def test_a_stop_before_the_record_leaves_the_intent_for_the_watchdog(self):
        """The stop comes after the one write of flow.json and before conductor.json: the
        watchdog reads `conduct` and makes the record."""
        with unittest.mock.patch.object(flowcmd, 'note_conductor', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.run_here(*self.starts()[0][1])
        [flow] = [p.name for p in (self.state / 'flows').iterdir()]
        self.assertIsNone(conductrec.read(flow))
        self.assertEqual(conductwatch.record_flows(), [flow])
        self.assertIsNotNone(conductwatch.work_left(flow)[1])
        self.assertIsNotNone(conductrec.read(flow))

    def test_a_kind_call_on_a_flow_of_the_worker_path_starts_no_conductor(self):
        """A flow of autopilot 2.1.0 has a kind and no record, but its stories run: a retry
        must not start a second design beside them."""
        for field, value in (('steps', {'1': {'state': 'running'}}),
                             ('workers', {'w1': {'state': 'active'}})):
            with self.subTest(field=field):
                flow = self.pending()
                self.run_here('flow', 'kind', '--flow', flow, '--kind', 'simple')
                (common.flow_dir(flow) / conductrec.RECORD).unlink()
                with flows.edit_flow(flow) as info:
                    info[field] = value
                self.launched.clear()
                self.run_here('flow', 'kind', '--flow', flow, '--kind', 'simple', code=1)
                self.assertEqual(self.launched, [])
                self.assertIsNone(conductrec.read(flow))

    def test_the_key_off_starts_nothing(self):
        self.key('off')
        for name, argv in self.starts():
            with self.subTest(start=name):
                self.gates.clear()
                out = self.run_here(*argv)
                self.assertNotIn('conductor', out)
                self.assertIsNone(conductrec.read(out['flow']))
                self.assertEqual(self.gates, ['require_ready'])
        flow = self.pending()
        self.assertEqual(self.run_here('flow', 'kind', '--flow', flow, '--kind', 'simple'),
                         {'flow': flow, 'kind': 'simple', 'stage': 'plan'})
        self.assertIsNone(conductrec.read(flow))
        self.assertEqual((self.launched, self.gates), ([], []))

    def test_the_old_runner_is_refused_for_an_epic_only(self):
        flow = self.pending()
        before = sorted((self.state / 'flows').iterdir())
        for argv in (('flow', 'start', '--kind', 'complex', '--task', 'build the platform'),
                     ('flow', 'kind', '--flow', flow, '--kind', 'complex')):
            with self.subTest(command=argv[1]):
                out = self.run_here(*argv, code=1)
                self.assertIn('the plan runner is older than v1.7.0-windows.7', out['error'])
        self.assertEqual(sorted((self.state / 'flows').iterdir()), before)
        self.assertEqual(self.launched, [])
        self.run_here('flow', 'kind', '--flow', flow, '--kind', 'simple')
        self.assertEqual(self.launched, [(flow, 'flow-kind')])


class DesignApproval(EpicRepo):

    def test_design_start_takes_only_the_approved_revision(self):
        self.write(DESIGN, SMALL)
        flow = flows.start_flow('complex', 'build the digest platform', str(self.repo))['flow']
        simple = flows.start_flow('simple', 'x', str(self.repo))['flow']
        with self.assertRaisesRegex(questions.QuestionError, 'only a complex flow has an epic'):
            questions.add(simple, 'design-1', 'Start the stories?', 'ready', 'design',
                          recommend=1, approve_design=str(self.repo / DESIGN))
        with self.assertRaisesRegex(flows.FlowError, 'the epic has no accepted revision'):
            designstart.start_epic(flow, self.repo / DESIGN)
        ask = ('design-1', 'Start the stories of this epic?', 'the design is ready', 'design')
        first = questions.add(flow, *ask, recommend=1, approve_design=str(self.repo / DESIGN))
        self.assertEqual((first['kind'], first['options']), ('yesno', ['yes', 'no']))
        questions.answer(first['qid'], choice=2, by='user')  # no: nothing is accepted
        self.assertIsNone(self.flow_json(flow).get('accepted_design'))
        # the CLI form, answered yes: the blob hash of the file is the accepted revision
        q = self.ap('question', 'add', '--flow', flow, '--from', 'design-1', '--question',
                    'Start the stories of this epic?', '--approve-design', DESIGN,
                    '--recommend', '1', '--reason', 'revised', '--decision', 'design')
        blob = git(self.repo, 'hash-object', '--no-filters', DESIGN)
        self.assertEqual(q['design_review'], {'path': DESIGN, 'blob': blob})
        out = self.ap('question', 'answer', q['qid'], '--choice', '1', '--by', 'user')
        self.assertEqual((out['accepted']['path'], out['accepted']['blob'],
                          out['accepted']['by']), (DESIGN, blob, 'user'))
        self.assertEqual(self.ap('flow', 'status', '--flow', flow)['accepted_design']['blob'],
                         blob)
        # a change after the approval needs a new design-review question
        self.write(DESIGN, SMALL + '\nOne more line.\n')
        with self.assertRaisesRegex(flows.FlowError, 'changed after its approval'):
            designstart.start_epic(flow, self.repo / DESIGN)
        self.write(DESIGN, SMALL)  # the approved bytes again
        self.assertEqual(designstart.start_epic(flow, self.repo / DESIGN)['epic'], 'epic/digest')

    def test_an_approval_question_must_be_yes_or_no(self):
        self.write(DESIGN, SMALL)
        flow = flows.start_flow('complex', 'x', str(self.repo))['flow']
        with self.assertRaisesRegex(questions.QuestionError, 'asks a yes/no question'):
            questions.add(flow, 'design-1', 'Start?', 'ready', 'design', kind='draft',
                          recommend=1, approve_design=str(self.repo / DESIGN))
        with self.assertRaisesRegex(questions.QuestionError, 'epic file not found'):
            questions.add(flow, 'design-1', 'Start?', 'ready', 'design', recommend=1,
                          approve_design=str(self.repo / 'none.md'))
        # `decide = 0` answers a decide question unasked: it must never approve an epic
        with self.assertRaisesRegex(questions.QuestionError, 'takes --decision design'):
            questions.add(flow, 'design-1', 'Start?', 'ready', 'decide', recommend=1,
                          approve_design=str(self.repo / DESIGN))
        self.assertEqual(questions.list_questions(flow)['open'], 0)


def git(cwd, *args):
    return subprocess.run(['git', *args], cwd=cwd, check=True, capture_output=True,
                          text=True).stdout.strip()


class DesignReviewDetails(EpicRepo):
    """The design-review question warns when the epic has no usable explanation file."""

    def setUp(self):
        super().setUp()
        self.write(DESIGN, SMALL)
        self.flow = flows.start_flow('complex', 'build the digest platform',
                                     str(self.repo))['flow']

    def ask(self, **kw):
        return questions.add(self.flow, 'design-1', 'Start the stories of this epic?',
                             'the design is ready', 'design', recommend=1,
                             approve_design=str(self.repo / DESIGN), **kw)

    def test_a_missing_not_found_or_empty_details_file_warns_and_the_question_is_added(self):
        cases = [('missing', {}, 'it has no --details-file'),
                 ('not found', {'details_file': str(self.repo / 'none.md')}, 'was not found'),
                 ('a folder', {'details_file': str(self.repo)}, 'was not found'),
                 ('empty', {'details_file': str(self.write('empty.md', ''))}, 'is empty'),
                 ('blank', {'details_file': str(self.write('blank.md', ' \n\n'))}, 'is empty')]
        for name, kw, why in cases:
            with self.subTest(name):
                out = self.ask(**kw)
                self.assertIn('no explanation of the epic', out['warning'])
                self.assertIn(why, out['warning'])
                self.assertIn('Explain and summarize the epic first.', out['warning'])
                self.assertIsNone(out['details_file'])  # no unusable file is attached
                self.assertEqual((out['state'], out['kind']), ('open', 'yesno'))
        self.assertEqual(questions.list_questions(self.flow)['open'], len(cases))

    def test_a_file_with_text_does_not_warn(self):
        details = self.write('epic-explain.md', '# The epic\n\nIt adds the digest.\n')
        out = self.ask(details_file=str(details))
        self.assertNotIn('warning', out)
        self.assertEqual(out['details_file'], str(details.resolve()))

    def test_a_question_that_is_no_design_review_keeps_its_old_rules(self):
        out = questions.add(self.flow, 'design-1', 'Which store?', 'x', 'choice',
                            options=['SQLite', 'Files'], recommend=1)
        self.assertNotIn('warning', out)
        with self.assertRaisesRegex(questions.QuestionError, 'details file not found'):
            questions.add(self.flow, 'design-1', 'Which store?', 'x', 'choice',
                          options=['SQLite', 'Files'], recommend=1,
                          details_file=str(self.repo / 'none.md'))

    def test_the_command_prints_the_warning(self):
        args = ('question', 'add', '--flow', self.flow, '--from', 'design-1', '--question',
                'Start the stories of this epic?', '--approve-design', DESIGN,
                '--recommend', '1', '--reason', 'revised', '--decision', 'design')
        self.assertIn('no explanation of the epic', self.ap(*args)['warning'])
        details = self.write('epic-explain.md', 'The epic adds the digest.\n')
        out = self.ap(*args, '--details-file', str(details))
        self.assertNotIn('warning', out)
        self.assertEqual(out['details_file'], str(details.resolve()))


class DesignReviewFlow(EpicRepo):
    """A test flow end to end: the explanation of the epic reaches the user as the details file."""

    ASK = ('question', 'add', '--from', 'design-1', '--question',
           'Start the stories of this epic?', '--approve-design', DESIGN,
           '--recommend', '1', '--reason', 'revised', '--decision', 'design')

    def setUp(self):
        super().setUp()
        self.write(DESIGN, SMALL)
        autopilot_ready.driver_off(self.env['AUTOPILOT_CONFIG'])  # the design worker path
        self.flow = self.ap('flow', 'start', '--kind', 'complex', '--task',
                            'build the digest platform')['flow']
        # the flow folder holds the file that the "Explain the epic" step of the design worker writes
        self.flow_dir = self.state / 'flows' / self.flow

    def flow_next_text(self):
        res = subprocess.run([sys.executable, str(DRIVER), 'flow', 'next', '--flow', self.flow,
                              '--timeout', '1'], cwd=self.repo, env=self.env,
                             capture_output=True, text=True, encoding='utf-8', timeout=60)
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        return res.stdout

    def check_details(self, explain):
        self.assertTrue(explain.is_file() and explain.read_text(encoding='utf-8').strip())
        q = self.ap(*self.ASK, '--flow', self.flow, '--details-file', str(explain))
        self.assertNotIn('warning', q)
        listed = self.ap('question', 'list', '--flow', self.flow)['questions']
        self.assertEqual([item['details_file'] for item in listed if item['qid'] == q['qid']],
                         [str(explain.resolve())])
        self.assertIn(f'Details: {explain.resolve()}', self.flow_next_text().splitlines())

    def test_the_explanation_file_is_the_details_file_of_the_review_question(self):
        explain = self.flow_dir / 'epic-explain.md'
        explain.write_text('# The epic\n\nSummary first, then the details.\n', encoding='utf-8')
        self.check_details(explain)

    def test_the_fallback_report_is_the_details_file_too(self):
        explain = self.flow_dir / 'epic-explain.md'
        explain.write_text('Compact report\n\nGoal: the digest platform.\nStories: 1 and 2.\n',
                           encoding='utf-8')
        self.check_details(explain)

    def test_a_review_question_without_the_file_warns(self):
        q = self.ap(*self.ASK, '--flow', self.flow)
        self.assertIn('no explanation of the epic', q['warning'])
        self.assertIsNone(q['details_file'])
        self.assertNotIn('Details:', self.flow_next_text())


class StoppedFlow(FlowState):

    def test_a_stopped_flow_refuses_every_runner_launch(self):
        flow = self.design_flow(text=SMALL)
        run = self.make_session(flow, '20261201-100000-run-aaaa', status='stopped',
                                pid=dead_pid(), kind='run')
        out = self.ap('flow', 'stop', '--flow', flow, '--reason', 'the user said stop')
        # nothing runs and nobody claims: the flow is stopped at once
        self.assertEqual((out['state'], out['sessions'], out['cancelled']), ('stopped', [], []))
        stopped = f'flow {flow} is stopped (flow stop): it starts no new runner'
        self.write('docs/plans/x.md', '# Plan: x\n\n### Task 1: a\n\n- [ ] a\n')
        for argv in (('plan', '--desc', 'x', '--flow', flow),
                     ('plan', '--flow', flow, '--step', '1'),
                     ('plan-review', 'docs/plans/x.md', '--flow', flow),
                     ('run', '--plan', 'docs/plans/x.md', '--flow', flow),
                     ('resume', run.name),
                     ('design', 'worktree', '1', '--flow', flow)):
            with self.subTest(command=' '.join(argv[:2])):
                code, err = self.ap(*argv, ok=False)
                self.assertEqual(code, 1)
                self.assertEqual(err['error'], stopped)
        self.assertFalse((run / 'reported.json').exists())  # resume changed nothing
        code, err = self.ap('flow', 'stop', '--flow', flow, ok=False)
        self.assertEqual(err['error'], f'flow {flow} is stopped already')

    def test_a_flow_is_not_stopped_while_a_child_of_a_publish_still_runs(self):
        flow = self.design_flow(text=SMALL)
        run = self.make_session(flow, '20261201-100000-run-aaaa', kind='run')
        common.write_json(run / 'state.json', {'status': 'done', 'pid': dead_pid()})
        ops = run / 'ops'
        ops.mkdir()
        child = {'step': 'pull-request', 'label': 'pr-create', 'pid': os.getpid(),
                 'token': common.process_token(os.getpid())}
        common.write_json(ops / 'publish.json', {'kind': 'publish', 'children': [child]})
        self.assertEqual(flowcmd.stop_flow(flow)['state'], 'stopping')  # `gh` may open a request
        common.write_json(ops / 'publish.json', {'kind': 'publish', 'children': [
            dict(child, pid=dead_pid(), token=None)]})
        self.assertEqual(flowcmd.settle_stop(flow)['state'], 'stopped')

    def test_the_git_lock_of_a_killed_publish_keeps_the_flow_stopping(self):
        # a kill after the push ended and before the release of the lock: no child is left, and the
        # lock of the dead process is held until it is stale
        flow = self.design_flow(text=SMALL)
        lock = common.flow_dir(flow) / 'git.lock'

        def held(age):
            lock.write_text(json.dumps({'pid': dead_pid(), 'proc': None, 'thread': 1,
                                        'started': time.time() - age, 'id': 'x'}))
        held(0)
        self.assertEqual(flowcmd.stop_flow(flow)['state'], 'stopping')
        held(common.LOCK_STALE_S - 10)
        self.assertEqual(flowcmd.settle_stop(flow)['state'], 'stopping')
        held(common.LOCK_STALE_S + 1)
        self.assertEqual(flowcmd.settle_stop(flow)['state'], 'stopped')

    def test_a_new_publish_journal_keeps_the_running_child_of_the_one_it_replaces(self):
        from autopilot_driver import journal
        folder = Path(self.tmp.name) / 'ops'
        folder.mkdir()
        child = {'step': 'pull-request', 'label': 'pr-create', 'pid': os.getpid(),
                 'token': common.process_token(os.getpid())}
        with journal.op_lock(folder, 'publish', None):
            old = journal.begin(folder, 'publish', None, params={'mode': 'pr'}, steps=('a',))
            old.record['children'] = [child, dict(child, pid=dead_pid(), token=None)]
            old.save()
            new = journal.begin(folder, 'publish', None, params={'mode': 'push'}, steps=('a',))
        self.assertFalse(new.resumed)
        self.assertEqual(new.record['children'], [child])  # the dead one is dropped
        self.assertEqual(journal.running_children(folder), ['pr-create'])

    def test_a_stopped_simple_flow_refuses_its_open_changes_with_no_conductor(self):
        from autopilot_driver import changes, timing
        flow = flows.start_flow('simple', 'add the cache', str(self.repo))['flow']
        with unittest.mock.patch.object(timing, 'driver_steps', return_value=True):
            conductrec.update(flow)  # a conductor record: the conductor is at work (and dead now)
            changes.add(flow, None, 'also add a test')
        self.assertEqual(len(changes.pending(flow)), 1)
        self.assertEqual(flowcmd.stop_flow(flow)['state'], 'stopped')
        self.assertEqual(changes.pending(flow), [])  # the watchdog skips a stopped flow

    def test_a_change_that_comes_during_a_stop_never_stays_open(self):
        from autopilot_driver import changes, timing
        flow = flows.start_flow('simple', 'add the cache', str(self.repo))['flow']
        real, states = changes.check_text, []

        def stop_first(*args):  # `add` read the active flow already
            states.append(flowcmd.stop_flow(flow)['state'])
            return real(*args)
        with unittest.mock.patch.object(timing, 'driver_steps', return_value=True), \
                unittest.mock.patch.object(changes, 'check_text', stop_first):
            conductrec.update(flow)
            found = changes.add(flow, None, 'also add a test')
        self.assertEqual(states, ['stopped'])
        self.assertEqual((found['state'], found['reason']), ('refused', 'flow-stopping'))
        self.assertEqual(changes.pending(flow), [])

    def test_a_stop_waits_for_a_change_that_passed_its_check(self):
        from autopilot_driver import changes, timing
        flow = flows.start_flow('simple', 'add the cache', str(self.repo))['flow']
        real, held = changes._append, []

        def append(*args, **kwargs):
            held.append(common.flow_dir(flow) / 'flow.lock' in common.held_locks())
            return real(*args, **kwargs)
        with unittest.mock.patch.object(timing, 'driver_steps', return_value=True), \
                unittest.mock.patch.object(changes, '_append', append):
            conductrec.update(flow)
            changes.add(flow, None, 'also add a test')
        self.assertEqual(held, [True])  # `flow stop` writes its state under the same lock

    def test_a_stopping_flow_ends_each_claim_when_its_session_stops(self):
        flow = self.design_flow(text=SMALL)
        flows.claim(flow, 'design-1', 'design')
        flows.claim(flow, 'story-1', 'plan', step='1')
        live = self.make_session(flow, '20261201-100000-plan-aaaa', step='1', kind='plan')
        q1 = questions.add(flow, 'story-1', 'Which store?', 'fewer services', 'choice',
                           options=['SQLite', 'Files'], recommend=1)
        q2 = questions.add(flow, 'design-1', 'Which name?', 'short', 'question')
        with unittest.mock.patch.object(flowcmd, 'stop_session',
                                        lambda sdir, **kw: {'session': sdir.name,
                                                            'status': 'stop queued'}):
            out = flowcmd.stop_flow(flow, after_task=True)
        # the design worker has no runner: its claim and its question end now
        self.assertEqual((out['state'], out['stopped_claims'], out['cancelled']),
                         ('stopping', ['design-1'], [q2['qid']]))
        self.assertEqual(out['sessions'], [{'session': live.name, 'status': 'stop queued',
                                            'step': '1'}])
        self.assertEqual(questions.answer(q1['qid'], choice=2, by='user')['state'], 'answered')
        self.assertEqual(flowcmd.settle_stop(flow)['state'], 'stopping')  # the run still works
        common.write_json(live / 'state.json', {'status': 'stopped', 'pid': dead_pid()})
        self.assertEqual(flowcmd.settle_stop(flow),
                         {'ended_claims': ['story-1'], 'cancelled': [], 'state': 'stopped'})
        info = self.flow_json(flow)
        self.assertEqual({k: w['state'] for k, w in info['workers'].items()},
                         {'design-1': 'stopped', 'story-1': 'stopped'})
        self.assertEqual(info['state'], 'stopped')


def session_dir_of(argv):
    """The session folder of a `_supervise <sdir> --launch-method ...` command."""
    return Path(argv[argv.index('_supervise') + 1])


class RecoverCommand(FlowState):
    """The flow recover command (test_autopilot_recover has the choice of the action)."""

    def recover(self, *args, code=0):
        res = subprocess.run([sys.executable, str(DRIVER), 'flow', 'recover', *args],
                             cwd=self.repo, env=self.env, capture_output=True, text=True,
                             encoding='utf-8', timeout=60)
        self.assertEqual(res.returncode, code, res.stdout + res.stderr)
        return res.stdout

    def test_the_short_text_and_the_full_result(self):
        flow = flows.start_flow('simple', 'add caching', str(self.repo))['flow']
        lost = self.make_session(flow, '20261201-100000-plan-aaaa', kind='plan', pid=dead_pid(),
                                 created=common.now() - 600).name
        self.assertEqual(self.recover('--flow', flow).splitlines(), [
            f'flow {flow} · simple · stage plan · 1 to recover',
            f'1. RESUME (plan): session {lost} is lost (its supervisor is gone, status running)',
            '   start worker simple-1 with this brief:',
            '     worker: simple-1 (role: simple)',
            f'     flow: {flow}: add caching',
            f'     env: AUTOPILOT_STATE_DIR={self.state}',
            f"     safety: {' '.join(layout.SAFETY_RULES)}",
            f'     at: stage plan · session {lost}',
            f'     why: session {lost} is lost (its supervisor is gone, status running)',
            f'     first: AP flow claim --flow {flow} --worker simple-1 --stage plan',
            f'     run: AP resume {lost}'])
        out = json.loads(self.recover('--flow', flow, '--json'))
        self.assertEqual((out['flow'], out['kind'], out['stage'], out['state'], out['notes'],
                          out['why']), (flow, 'simple', 'plan', 'active', [], None))
        [item] = out['items']
        self.assertEqual((item['action'], item['session'], item['command']),
                         ('resume', lost, f'AP resume {lost}'))
        self.assertEqual((item['brief']['stage'], item['brief']['session'],
                          item['brief']['worker']), ('plan', lost, 'simple-1'))

    def test_it_changes_nothing(self):
        flow = flows.start_flow('simple', 'add caching', str(self.repo))['flow']
        self.make_session(flow, '20261201-100000-run-aaaa', pid=dead_pid())

        def files():
            return {p: p.read_bytes() for p in self.state.rglob('*') if p.is_file()}
        before = files()
        self.recover('--flow', flow)
        self.recover('--flow', flow, '--json')
        self.assertEqual(files(), before)

    def test_a_stopped_flow_and_an_unknown_one(self):
        flow = flows.start_flow('simple', 'add caching', str(self.repo))['flow']
        self.edit_flow_json(flow, state='stopped')
        self.assertEqual(self.recover('--flow', flow).strip(),
                         f'flow {flow} · simple · stage plan · nothing to recover: it is stopped')
        self.assertEqual(json.loads(self.recover('--flow', flow, '--json'))['items'], [])
        err = json.loads(self.recover('--flow', 'flow-none', code=1))
        self.assertTrue(err['error'].startswith('unknown flow flow-none'), err)
        self.assertFalse((self.state / 'flows' / 'flow-none').exists())


class LaunchCase(FlowState):
    """A simple flow (self.flow), and start_session with a fake supervisor process."""

    def setUp(self):
        super().setUp()
        self.flow = flows.start_flow('simple', 'add caching', str(self.repo))['flow']
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.repo)
        usable = {'execution': {'usable': True}, 'code_review': {'tool': None, 'usable': True},
                  'codex_executor': {}}
        for name, value in (('require_tools', 'ralphex'), ('review_capability', usable),
                            ('runner_has_plan_review', True)):
            patcher = unittest.mock.patch.object(sessions, name, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        # no test calls a real launchctl or systemd: the launch uses the plain start
        patcher = unittest.mock.patch.dict(os.environ, {jobs.LAUNCH_METHOD_ENV: 'popen'})
        patcher.start()
        self.addCleanup(patcher.stop)

    def fake_processes(self, popen):
        return unittest.mock.patch.object(jobs, 'subprocess', types.SimpleNamespace(
            Popen=popen, DEVNULL=subprocess.DEVNULL, STDOUT=subprocess.STDOUT))


class StopDuringALaunch(LaunchCase):
    """flow stop while start_session prepares or registers its runner."""

    def test_a_stop_before_the_launch_starts_no_runner(self):
        popen = unittest.mock.Mock()
        def stop_in_the_launch(flow):  # a step of the launch before the flow lock
            flowcmd.stop_flow(self.flow)
            return None, None

        with unittest.mock.patch.object(sessions, 'session_owner', stop_in_the_launch), \
                self.fake_processes(popen), \
                unittest.mock.patch.object(common, 'emit') as emit, \
                unittest.mock.patch.object(sessions, 'die', side_effect=SystemExit) as die:
            with self.assertRaises(SystemExit):
                sessions.start_session('plan', 'x', [], 1, self.flow, report=False)
        emit.assert_not_called()
        popen.assert_not_called()
        self.assertIn('is stopped (flow stop)', die.call_args[0][0])
        self.assertEqual(flows.flow_sessions(self.flow), [])

    def failed_launch(self, popen, flow):
        with self.fake_processes(popen), \
                unittest.mock.patch.object(common, 'emit') as emit, \
                unittest.mock.patch.object(sessions, 'die', side_effect=SystemExit) as die:
            with self.assertRaises(SystemExit):
                sessions.start_session('plan', 'x', [], 1, flow, report=False)
        emit.assert_not_called()
        return die.call_args[0][0]

    def test_a_supervisor_that_exits_before_it_registers_fails_the_launch(self):
        dirs = []

        def popen(argv, **kwargs):
            dirs.append(session_dir_of(argv))
            return types.SimpleNamespace(pid=dead_pid(), poll=lambda: 1)

        for flow in (self.flow, None):
            with self.subTest(flow=flow):
                error = self.failed_launch(popen, flow)
                self.assertIn('exited before it started the runner', error)
                state = common.read_json(dirs[-1] / 'state.json')
                self.assertEqual((state['status'], state['last_error']), ('failed', error))

    def test_a_supervisor_that_does_not_register_in_time_is_stopped(self):
        popen = unittest.mock.Mock(return_value=types.SimpleNamespace(pid=1, poll=lambda: None))
        with unittest.mock.patch.object(sessions, 'REGISTER_WAIT_S', 0), \
                unittest.mock.patch.object(common, 'kill_tree') as kill:
            error = self.failed_launch(popen, self.flow)
        kill.assert_called_once_with(1, graceful=False)
        self.assertIn('did not start in 0s and was stopped', error)
        self.assertEqual([s['status'] for s in flows.flow_sessions(self.flow)], ['failed'])

    def test_a_supervisor_that_registers_after_a_stop_starts_no_runner(self):
        sdir = self.state / 'sessions' / '20261201-100000-plan-0001'
        sdir.mkdir(parents=True)
        common.write_json(sdir / 'session.json', {
            'kind': 'plan', 'target': 'x', 'repo': str(self.repo), 'argv': ['ralphex'],
            'cli_args': [], 'flow': self.flow, 'executor': 'claude'})
        common.write_json(sdir / 'state.json', {'status': 'starting', 'seq': 0, 'events': []})
        # the launcher was interrupted: it holds no lock, and the stop finds no pid
        self.assertEqual(flowcmd.stop_flow(self.flow)['state'], 'stopped')
        sup = supervisor.Supervisor(sdir)
        self.addCleanup(sup.log.close)
        with unittest.mock.patch.object(sup, 'attempt') as attempt:
            sup.run()
        attempt.assert_not_called()
        state = common.read_json(sdir / 'state.json')
        self.assertEqual(state['status'], 'stopped')
        self.assertIn('is stopped (flow stop)', state['last_error'])

    def test_a_stop_during_the_launch_sees_the_session(self):
        found, seen = {}, []
        stopper = threading.Thread(target=lambda: found.update(flowcmd.stop_flow(self.flow)))

        def popen(argv, **kwargs):
            stopper.start()
            time.sleep(0.3)  # the stop now waits for the launch
            common.write_json(session_dir_of(argv) / 'state.json',
                              {'status': 'running', 'pid': os.getpid()})
            return types.SimpleNamespace(pid=os.getpid(), poll=lambda: None)

        def stop(sdir, **kwargs):
            seen.append(sdir.name)
            return {'session': sdir.name, 'status': 'stopped'}

        with self.fake_processes(popen), \
                unittest.mock.patch.object(flowcmd, 'stop_session', stop):
            result = sessions.start_session('plan', 'x', [], 1, self.flow, report=False)
            stopper.join(timeout=30)
        self.assertEqual(seen, [result['session']])
        self.assertEqual([s['session'] for s in found['sessions']], [result['session']])


class StoryNames(FlowState):

    def test_next_and_flow_next_name_the_story(self):
        flow = self.design_flow(text=SMALL)
        commit = {'seq': 1, 'kind': 'commit', 'commit': 'abc123', 'subject': 'add the cache'}
        sdir = self.make_session(flow, '20261201-100000-run-aaaa', step='2', events=[commit])
        res = subprocess.run([sys.executable, str(DRIVER), 'next', sdir.name, '--timeout', '1'],
                             cwd=self.repo, env=self.env, capture_output=True, text=True,
                             encoding='utf-8', timeout=60)
        lines = res.stdout.splitlines()
        self.assertIn(' · Story 2: Digest setups · run · ', lines[0])
        self.assertIn('[Story 2: Digest setups] • Commit abc123: add the cache', lines)
        common.write_json(sdir / 'seen.json', {'seq': 0})
        res = subprocess.run([sys.executable, str(DRIVER), 'flow', 'next', '--flow', flow,
                              '--timeout', '1'], cwd=self.repo,
                             env=dict(self.env, AUTOPILOT_HOLD_S='0'),  # no wait for a commit
                             capture_output=True, text=True, encoding='utf-8', timeout=60)
        self.assertIn('[Story 2: Digest setups · run] • Commit abc123: add the cache',
                      res.stdout.splitlines())
        # a question of a story worker names the story too
        flows.claim(flow, 'story-2', 'plan', step='2')
        q = questions.add(flow, 'story-2', 'Which store?', 'x', 'choice',
                          options=['SQLite', 'Files'], recommend=1)
        self.assertEqual(q['story'], 'Story 2: Digest setups')


class WithRunner(unittest.TestCase):
    """The fake runner: flow stop of live sessions, and the inline loop of one chat."""

    def setUp(self):
        test_autopilot.AutopilotDriver.setUp(self)
        default_policy(self)
        autopilot_ready.driver_off(self.env['AUTOPILOT_CONFIG'])  # the chat runs the sessions

    drive = test_autopilot.AutopilotDriver.drive
    wait = test_autopilot.AutopilotDriver.wait
    until = test_autopilot.AutopilotDriver.until
    milestone_env = test_autopilot.AutopilotDriver.milestone_env
    until_plan_seen = test_autopilot.AutopilotDriver.until_plan_seen

    def test_inline_loop_relays_its_own_question_without_question_wait(self):
        flow = self.drive('flow', 'start', '--kind', 'simple', '--task', 'add caching')['flow']
        self.drive('flow', 'claim', '--flow', flow, '--worker', 'inline', '--stage', 'plan')
        sid = self.drive('plan', '--desc', 'add caching', '--flow', flow)['session']
        rep = self.until(sid, 'waiting')
        # the worker role: the prompt is critical, so it goes to the queue
        q = self.drive('question', 'add', '--flow', flow, '--from', 'inline', '--session', sid,
                       '--prompt', str(rep['waiting']['id']), '--question',
                       'Which cache backend?', '--recommend', '2', '--reason', 'no new service',
                       '--decision', 'question')
        # the orchestrator role: flow next in a short chunk returns the head
        out = self.drive('flow', 'next', '--flow', flow, '--timeout', '5', '--json')
        self.assertEqual((out['question']['qid'], out['question']['head']), (q['qid'], True))
        self.assertTrue(self.drive('question', 'shown', q['qid'])['shown'])
        answered = self.drive('question', 'answer', q['qid'], '--choice', '2', '--by', 'user')
        self.assertTrue(answered['sent'])
        # the worker role again: the run continues with the answer
        rep = self.until(sid, 'waiting', rep['seq'])
        self.assertEqual(rep['waiting']['kind'], 'draft')
        sdir = Path(self.env['AUTOPILOT_STATE_DIR']) / 'sessions' / sid
        self.assertIn('ANSWER: In-memory, local',
                      (sdir / 'output.log').read_text(encoding='utf-8'))
        self.drive('stop', sid)

    def test_flow_stop_at_once_cancels_questions_and_stops_sessions(self):
        flow = self.drive('flow', 'start', '--kind', 'simple', '--task', 'add caching')['flow']
        self.drive('flow', 'claim', '--flow', flow, '--worker', 'simple-1', '--stage', 'plan')
        sid = self.drive('plan', '--desc', 'add caching', '--flow', flow)['session']
        rep = self.until(sid, 'waiting')
        q = self.drive('question', 'add', '--flow', flow, '--from', 'simple-1', '--session',
                       sid, '--prompt', str(rep['waiting']['id']), '--question',
                       'Which cache backend?', '--recommend', '2', '--reason', 'x',
                       '--decision', 'question')
        waiter = subprocess.Popen([sys.executable, str(DRIVER), 'question', 'wait', q['qid'],
                                   '--timeout', '60', '--worker', 'simple-1'],
                                  cwd=self.repo, env=self.env, stdout=subprocess.PIPE,
                                  text=True, encoding='utf-8')
        self.addCleanup(waiter.kill)
        out = self.drive('flow', 'stop', '--flow', flow)
        self.assertEqual((out['state'], out['cancelled'], out['stopped_claims']),
                         ('stopped', [q['qid']], ['simple-1']))
        self.assertEqual([(s['session'], s['status']) for s in out['sessions']],
                         [(sid, 'stopped')])
        got, _ = waiter.communicate(timeout=30)
        self.assertEqual(json.loads(got.strip().splitlines()[-1])['state'], 'cancelled')
        self.assertEqual(self.drive('wait', sid, '--timeout', '1')['status'], 'stopped')
        err = self.drive('plan', '--desc', 'again', '--flow', flow)
        self.assertEqual(err['error'], f'flow {flow} is stopped (flow stop): it starts no new '
                                       'runner')

    def test_flow_stop_after_the_task_keeps_the_queue_until_the_run_stops(self):
        gate = Path(self.tmp.name) / 'gate'  # task 1 ends only after the stop request
        env = dict(self.milestone_env(), FAKE_GATE=str(gate),
                   FAKE_GATE_2=str(gate.with_name('closed')),  # task 2 starts in no case
                   AUTOPILOT_PROGRESS_S='3')  # the supervisor sees the commit late
        flow = self.drive('flow', 'start', '--kind', 'simple', '--task', 'add caching',
                          env=env)['flow']
        self.drive('flow', 'claim', '--flow', flow, '--worker', 'simple-1', '--stage', 'run',
                   env=env)
        sid = self.drive('run', '--plan', 'p.md', '--flow', flow, env=env)['session']
        rep = self.wait(sid)
        while not any(u.startswith('▶ Task 1/2') for u in rep['updates']):
            rep = self.wait(sid, rep['seq'])
        q = self.drive('question', 'add', '--flow', flow, '--from', 'simple-1', '--question',
                       'Keep the old cache file?', '--option', 'keep', '--option', 'remove',
                       '--recommend', '1', '--reason', 'safe', '--decision', 'runtime', env=env)
        out = self.drive('flow', 'stop', '--flow', flow, '--after-task', env=env)
        self.assertEqual((out['state'], out['cancelled'], out['stopped_claims']),
                         ('stopping', [], []))
        self.assertEqual([(s['session'], s['status']) for s in out['sessions']],
                         [(sid, 'stop queued')])
        err = self.drive('plan', '--desc', 'more', '--flow', flow, env=env)
        self.assertEqual(err['error'], f'flow {flow} is stopping (flow stop): it starts no new '
                                       'runner')
        # the worker can still answer what its runner needs before the task boundary
        self.assertEqual(self.drive('question', 'answer', q['qid'], '--choice', '1', '--by',
                                    'user', env=env)['state'], 'answered')
        while not any(u.startswith('⏸') for u in rep['updates']):
            rep = self.wait(sid, rep['seq'])
        self.until_plan_seen(sid)
        gate.write_text('go')
        deadline = time.time() + 30
        while rep['status'] not in ('stopped', 'done', 'failed') and time.time() < deadline:
            rep = self.wait(sid, rep['seq'])
        self.assertEqual(rep['status'], 'stopped')
        self.assertIn('- [ ] c', (self.repo / 'p.md').read_text())  # task 2 never started
        status = self.drive('flow', 'status', '--flow', flow, env=env)
        self.assertEqual((status['state'], [c['state'] for c in status['claims']]),
                         ('stopped', ['stopped']))


if __name__ == '__main__':
    unittest.main()
