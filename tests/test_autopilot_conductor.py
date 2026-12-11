"""conductor: `flow conduct`, the conductor of a flow (Story 4; a simple flow: Story 15).

The classes start no process. They call `Conductor.step` in this process over the fixture of
test_autopilot_conductor_prompt: a design session as a `Supervisor` object with a fake runner, and
the fake decision launch with a fake `claude` on the program lookup. `designstart.start_epic` is a
fake that queues the stories of the epic (the real one pushes to a remote). They run alone too:
`python3 -m unittest tests.test_autopilot_conductor.<Class>`. The real conductor processes are in
test_autopilot_conductor_kill (INTEGRATION of scripts/run_tests.py).
"""
import ast
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import types
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)
from autopilot_driver import (  # noqa: E402
    common, conductlaunch, conductlease, conductor, conductprompt, conductrec, conductsimple,
    conductstory, decide, designsession, designstart, flowcmd, flows, flowtext, flowwatch, gate,
    journal, questions, sessions, timing, waiting, wake)
import test_autopilot_conductor_prompt as prompt_tests  # noqa: E402  (no test runs twice)
import test_autopilot_kill as kill  # noqa: E402  (a module import: its tests do not run twice)
from test_autopilot_conductor_prompt import CHOICE, SID  # noqa: E402
from test_autopilot_design import COMPLETE  # noqa: E402
from test_autopilot_flows import FlowRepo  # noqa: E402

PACKAGE = ROOT / 'autopilot/skills/autopilot/scripts/autopilot_driver'
DRIVER = ROOT / 'autopilot/skills/autopilot/scripts/autopilot.py'
EPIC = 'docs/designs/20261210-digest.md'
SID2 = '20261210-110000-plan-e2e2'
NOT_READY = COMPLETE.replace('## 2. Today', '## 2. Background')


def refuse(name):
    def call(*args, **kwargs):
        raise AssertionError(f'{name} must not run')
    return call


class ConductCase(prompt_tests.PromptCase):
    """A complex flow with its design session, and a conductor object of this process."""

    DRAFT = prompt_tests.Drafts.DRAFT
    draft_prompt = prompt_tests.Drafts.draft_prompt

    def setUp(self):
        super().setUp()
        self.started, self.creates = [], []
        for target, name, value in (
                (designstart, 'start_epic', self.fake_start),
                (designsession, 'start_create', self.fake_create),
                (flowcmd, 'stop_session', self.fake_stop_session),
                (wake, 'deliver', refuse('wake.deliver'))):  # no line for the owner chat
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        conductrec.update(self.flow, pid=os.getpid(), token=common.own_token(), state='running')
        self.conductor = conductor.Conductor(self.flow, 'test')
        self.addCleanup(self.conductor.leases.close)

    def fake_start(self, flow, design_file, cwd=None):
        """`design start`: it queues the stories of the epic, as the record step does."""
        self.started.append(design_file)
        flows.set_design(flow, Path(cwd) / design_file, cwd)
        return {'flow': flow}

    @staticmethod
    def fake_stop_session(sdir, after_task=False, by='user', reason=None):
        """`flow stop` stops the fake design session at once (no supervisor to wait for)."""
        st = common.read_json(Path(sdir) / 'state.json', {}) or {}
        common.write_json(Path(sdir) / 'state.json', dict(st, status='stopped'))
        return {'session': Path(sdir).name, 'stopped': True}

    def fake_create(self, flow, desc, cli_args=(), max_restarts=2, no_context=False,
                    report=False):
        """`designsession.start_create`: the next id of self.creates, a design session folder
        of the flow (a callable raises or prints first)."""
        nxt = self.creates.pop(0)
        if callable(nxt):
            return nxt()
        sdir = self.state / 'sessions' / nxt
        (sdir / 'inbox').mkdir(parents=True)
        common.write_json(sdir / 'session.json', {
            'kind': 'plan', 'mode': 'design', 'target': desc, 'repo': str(self.repo),
            'argv': ['ralphex'], 'flow': flow, 'queue_prompts': True, 'created': common.now()})
        common.write_json(sdir / 'state.json', {'status': 'running', 'pid': os.getpid(),
                                                'seq': 0, 'events': []})
        return nxt

    def step(self):
        return self.conductor.step()

    def epic(self, text=COMPLETE, rel=EPIC):
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
        return path

    def finish(self, rel=EPIC, result=True, status='done', sdir=None):
        """The design session ends; with result, its result line names rel."""
        sdir = sdir or self.sdir
        st = common.read_json(sdir / 'state.json', {}) or {}
        st.update(status=status, waiting=None, epic_file=rel)
        common.write_json(sdir / 'state.json', st)
        if result:
            common.append_jsonl(sdir / 'events.jsonl', {'seq': 900, 'kind': 'design-written',
                                                        'path': rel})

    def driver_asks(self):
        return [q for q in flows.flow_questions(self.flow) if q.get('from') == conductor.LABEL
                and q.get('kind') == 'choice' and q.get('decision') == conductor.ASK_KEY
                and q['question'].startswith(('The conductor', 'The design session'))]

    def reviews(self):
        return [q for q in flows.flow_questions(self.flow) if q.get('design_review')]

    def to_review(self):
        """Run the steps from a written epic to the open design-review question."""
        self.epic()
        self.finish()
        for _ in range(4):
            self.assertIsNone(self.step())
        [q] = self.reviews()
        return q

    def claim(self):
        return (flows.load_flow(self.flow).get('workers') or {}).get(conductor.LABEL) or {}


class FullPath(ConductCase):
    """From the task to the ready stories with no worker and no chat."""

    def test_the_first_pass_finds_the_design_session_and_holds_the_watch_lease(self):
        self.assertIsNone(self.step())
        rec = self.record()
        self.assertEqual((rec['design_session'], rec['stage'], rec['step']),
                         (SID, 'design', 'session'))
        self.assertEqual((self.claim()['stage'], self.claim()['state']), ('design', 'active'))
        lease = common.read_json(self.sdir / 'worker.json')
        self.assertEqual((lease['pid'], lease['worker']), (os.getpid(), 'driver'))
        self.assertIsNone(flowwatch.worker_quiet(self.flow, self.sdir,
                                                 common.read_json(self.sdir / 'state.json')))
        self.conductor.leases.end_all()
        self.assertIsNone(common.read_json(self.sdir / 'worker.json')['pid'])

    def test_a_task_reaches_the_ready_stories(self):
        self.assertIsNone(self.step())
        # a trivial prompt: the decision model answers, the flow log gets the ⏩ line
        self.ask()
        self.assertIsNone(self.step())
        [ref] = self.record()['handled'].values()
        self.model_answers(ref, 1, 'the repository already uses SQLite')
        self.assertIsNone(self.step())
        found = flowwatch.not_asked(common.flow_dir(self.flow))
        self.assertEqual([flowtext.skipped_line(d) for d in found],
                         ['⏩ Which store should the cache use? → SQLite '
                          '(trivial: the repository already uses SQLite)'])
        # a critical prompt: the model adds the queue question with a recommendation
        self.ask(dict(CHOICE, question='Which region should the data live in?'))
        self.assertIsNone(self.step())
        ref = [v for v in self.record()['handled'].values() if v != ref][0]
        qid = self.model_asks(ref)
        self.assertIsNone(self.step())
        q = next(q for q in flows.flow_questions(self.flow) if q['qid'] == qid)
        self.assertEqual((q['state'], q['recommend']['choice']), ('open', 1))
        questions.answer(qid, choice=1)
        self.sup.process_inbox()
        # the draft: a queue question with the design time
        self.ask(self.draft_prompt())
        self.assertIsNone(self.step())
        [draft] = [q for q in flows.flow_questions(self.flow) if q['kind'] == 'draft']
        self.assertEqual((draft['decision'], draft['timeout']), ('design', 3600))
        questions.answer(draft['qid'], action='accept')
        self.sup.process_inbox()
        # the result line, design check, the explanation and the design-review question
        q = self.to_review()
        self.assertEqual(q['details_file'],
                         str((common.flow_dir(self.flow) / 'epic-explain.md').resolve()))
        self.assertEqual((self.claim()['stage'], self.record()['state']),
                         ('design-review', 'waiting'))
        questions.answer(q['qid'], choice=1)
        self.assertIsNone(self.step())
        self.assertIsNone(self.step())  # design start, then the step `stories` (Story 11)
        self.assertEqual(self.started, [EPIC])
        rec = self.record()
        self.assertEqual((rec['state'], rec['stage'], rec['step']),
                         ('running', 'stories', 'stories'))
        self.assertEqual(self.claim()['state'], 'released')  # the design claim
        self.assertEqual(flows.ready_steps(flows.load_flow(self.flow)), ['1'])
        reviews = len(self.reviews())
        with mock.patch.object(conductstory, 'conduct', return_value={'stories': True}) as run:
            self.assertEqual(self.step(), {'stories': True})
        run.assert_called_once()
        # the record still holds the review question and the ready verdict: no review again
        self.assertEqual((self.started, len(self.reviews())), ([EPIC], reviews))
        self.assertEqual(self.claim()['state'], 'released')


class Review(ConductCase):
    """The design-review question and its answer."""

    def test_the_question_has_the_explanation_as_its_details(self):
        q = self.to_review()
        explain = common.flow_dir(self.flow) / 'epic-explain.md'
        self.assertTrue(explain.read_text(encoding='utf-8').strip())
        self.assertEqual(Path(q['details_file']), explain.resolve())
        self.assertEqual((q['kind'], q['decision'], q['recommend']['choice'], q['from']),
                         ('yesno', 'design', 1, 'driver'))
        self.assertEqual(q['design_review']['path'], EPIC)
        self.assertEqual(self.record()['review_qid'], q['qid'])

    def test_a_kill_after_the_question_add_asks_no_second_question(self):
        q = self.to_review()
        common.write_json(conductrec.path(self.flow), dict(self.record(), review_qid=None))
        self.assertIsNone(self.step())
        self.assertEqual(self.record()['review_qid'], q['qid'])
        self.assertEqual(len(self.reviews()), 1)

    def test_a_no_stops_the_flow(self):
        q = self.to_review()
        questions.answer(q['qid'], choice=2)
        out = self.step()
        self.assertEqual(out, {'flow': self.flow, 'conductor': 'stopped',
                               'reason': 'epic rejected'})
        rec = self.record()
        self.assertEqual((rec['state'], rec['stop_reason']), ('stopped', 'epic rejected'))
        self.assertIn(flows.load_flow(self.flow)['state'], flows.STOP_STATES)
        self.assertEqual(self.started, [])

    def test_with_no_chat_the_question_takes_its_recommendation_at_its_time(self):
        """Story 14: no chat watches the flow, so a pass starts the timer of the question, and the
        first pass after its deadline takes the yes. `design start` runs with no user answer."""
        clock = [common.now()]
        with mock.patch.object(questions, 'now', lambda: clock[0]):
            qid = self.to_review()['qid']
            self.assertIsNone(self.step())
            q = next(x for x in flows.flow_questions(self.flow) if x['qid'] == qid)
            self.assertEqual((q['shown_by'], q['deadline']), ('driver', clock[0] + 3600))
            clock[0] += 3599
            self.assertIsNone(self.step())
            self.assertEqual((self.started, self.record()['state']), ([], 'waiting'))
            clock[0] += 2
            self.assertIsNone(self.step())  # the sweep takes the yes
            self.assertIsNone(self.step())  # design start
        self.assertEqual(self.started, [EPIC])
        q = next(x for x in flows.flow_questions(self.flow) if x['qid'] == qid)
        self.assertEqual((q['answer']['by'], q['answer']['summary']), ('auto', 'yes'))

    def test_a_chat_that_watches_keeps_the_timer_of_the_question(self):
        common.write_json(common.flow_dir(self.flow) / 'watcher.json', {'pid': os.getpid()})
        qid = self.to_review()['qid']  # a live `flow next` shows each question itself
        self.assertIsNone(self.step())
        q = next(x for x in flows.flow_questions(self.flow) if x['qid'] == qid)
        self.assertEqual((q['shown'], q['deadline']), (None, None))

    def test_a_cancelled_question_stops_the_flow(self):
        q = self.to_review()
        questions.cancel(self.flow, 'a test', qid=q['qid'])
        self.assertEqual(self.step()['conductor'], 'stopped')
        self.assertEqual(self.record()['stop_reason'], 'epic rejected')

    def test_a_rejected_draft_stops_the_flow(self):
        self.ask(self.draft_prompt())
        self.assertIsNone(self.step())
        [draft] = flows.flow_questions(self.flow)
        questions.answer(draft['qid'], action='reject')
        self.assertEqual(self.step(), {'flow': self.flow, 'conductor': 'stopped',
                                       'reason': 'epic rejected'})


class NoEpic(ConductCase):
    """Open question 7: the conductor never guesses the epic file."""

    def test_no_result_line_gives_the_driver_question_and_no_guessed_file(self):
        self.epic()  # a file is there, but the session printed no result line
        self.finish(result=False)
        self.assertIsNone(self.step())
        [q] = self.driver_asks()
        self.assertEqual(q['question'], f'The design session {SID} of flow {self.flow} ended '
                                        'with no epic file to check. Stop the flow, or start '
                                        'the design again?')
        self.assertEqual((q['options'], q['recommend']['choice']),
                         (['Stop the flow', 'Start the design again'], 1))
        rec = self.record()
        self.assertEqual((rec['check'], rec['state'], rec['ask']['qid']),
                         (None, 'waiting', q['qid']))
        self.assertEqual(self.reviews(), [])
        self.assertIsNone(self.step())  # it waits: no second question
        self.assertEqual(len(self.driver_asks()), 1)

    def test_a_missing_file_gives_the_driver_question(self):
        self.finish()
        self.assertIsNone(self.step())
        self.assertEqual(len(self.driver_asks()), 1)

    def test_a_long_usage_limit_asks_no_question_and_waits_for_the_resume(self):
        self.finish(result=False, status='failed')
        st = common.read_json(self.sdir / 'state.json')
        common.write_json(self.sdir / 'state.json',
                          dict(st, limit={'handled_by': 'agent', 'resets_at': common.now() + 9e4}))
        for _ in range(2):
            self.assertIsNone(self.step())
        self.assertEqual((self.driver_asks(), self.record()['ask']), ([], None))
        notes = [e for e in common.read_jsonl(common.flow_dir(self.flow) / 'decisions.jsonl')
                 if 'waits for a long usage limit' in (e.get('text') or '')]
        self.assertEqual(len(notes), 1)
        self.finish(result=False, status='failed')  # a failure that is no limit: lost design
        st = common.read_json(self.sdir / 'state.json')
        common.write_json(self.sdir / 'state.json', dict(st, limit=None))
        self.assertIsNone(self.step())
        self.assertEqual(len(self.driver_asks()), 1)

    def test_a_kill_after_the_question_add_reuses_the_open_question(self):
        self.finish(result=False)
        self.step()
        common.write_json(conductrec.path(self.flow), dict(self.record(), ask=None,
                                                           state='running'))
        self.assertIsNone(self.step())
        self.assertEqual(len(self.driver_asks()), 1)

    def test_start_the_design_again_skips_the_superseded_session(self):
        self.finish(result=False)
        self.step()
        [q] = self.driver_asks()
        questions.answer(q['qid'], choice=2)
        self.assertIsNone(self.step())
        rec = self.record()
        self.assertEqual((rec['superseded'], rec['design_session'], rec['ask'], rec['handled']),
                         ([SID], None, None, {}))
        self.creates.append(SID2)
        self.assertIsNone(self.step())
        self.assertEqual(self.record()['design_session'], SID2)
        self.assertIsNone(self.step())
        self.assertEqual(self.creates, [])  # one start only
        # a restart with a cleared record finds the new session and starts none
        common.write_json(conductrec.path(self.flow), dict(self.record(), design_session=None))
        self.assertIsNone(self.step())
        self.assertEqual(self.record()['design_session'], SID2)

    def test_stop_the_flow_runs_the_stop_path(self):
        self.finish(result=False)
        self.step()
        [q] = self.driver_asks()
        questions.answer(q['qid'], choice=1)
        out = self.step()
        self.assertEqual(out['conductor'], 'stopped')
        self.assertIn(q['qid'], out['reason'])
        self.assertIn(flows.load_flow(self.flow)['state'], flows.STOP_STATES)


class StartFlags(ConductCase):
    """The conductor starts the design session with the runner flags of the request."""

    def test_the_flags_of_flow_start_reach_the_design_session(self):
        conductrec.update(self.flow, superseded=[SID])  # no design session to find
        with flows.edit_flow(self.flow) as info:
            info['cli_args'] = ['--codex', '--config-dir', 'cfg']
        seen = []
        self.creates.append(SID2)
        real = self.fake_create

        def create(flow, desc, cli_args=(), *rest, **kwargs):
            seen.append(list(cli_args))
            return real(flow, desc, cli_args, *rest, **kwargs)
        with mock.patch.object(designsession, 'start_create', create), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertIsNone(self.step())
        self.assertEqual(seen, [['--codex', '--config-dir', 'cfg']])


class StartFailure(ConductCase):
    """A SystemExit of start_create gives one driver question, not a crash loop."""

    def setUp(self):
        super().setUp()
        conductrec.update(self.flow, superseded=[SID])  # no design session to find

    def fail(self):
        print(json.dumps({'error': 'runner not found: ralphex'}))
        raise SystemExit(1)

    def test_a_system_exit_gives_the_driver_question(self):
        self.creates.append(self.fail)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertIsNone(self.step())
        [q] = self.driver_asks()
        self.assertEqual(q['question'], f'The conductor of flow {self.flow} could not start '
                                        'the design session. Stop the flow, or try again?')
        self.assertEqual(q['options'], ['Stop the flow', 'Try again'])
        entries = self.flow_entries(text='the conductor could not start the design session')
        self.assertEqual(entries[0]['reason'], 'runner not found: ralphex')
        self.assertIsNone(self.step())  # it waits for the answer: no second start
        self.assertEqual(len(self.driver_asks()), 1)

    def test_try_again_starts_the_session_again(self):
        self.creates += [self.fail, SID2]
        with contextlib.redirect_stdout(io.StringIO()):
            self.step()
        [q] = self.driver_asks()
        questions.answer(q['qid'], choice=2)
        self.assertIsNone(self.step())
        self.assertIsNone(self.record()['ask'])
        self.assertIsNone(self.step())
        self.assertEqual(self.record()['design_session'], SID2)


class Format(ConductCase):
    """A not-ready epic goes to a `design-format` decision model."""

    def to_decision(self):
        self.epic(NOT_READY)
        self.finish()
        self.assertIsNone(self.step())  # the result line: the step check
        self.assertIsNone(self.step())  # design check: not ready, a decision starts
        ref = self.record()['check']['decision']
        view = self.decision(ref)
        self.assertEqual((view['event'], view['subject']),
                         ('design-format', {'file': EPIC, 'session': SID}))
        return ref

    def test_a_not_ready_epic_runs_design_format_then_goes_on(self):
        ref = self.to_decision()
        self.assertIsNone(self.step())  # the model runs
        self.assertEqual(self.record()['check']['decision'], ref)
        self.epic()  # the model fixes the format
        self.end(self.decision(ref), result={'outcome': 'fixed', 'summary': 'fixed a heading'})
        self.assertIsNone(self.step())
        self.assertEqual((self.record()['step'], self.record()['check']['verdict']),
                         ('explain', 'ready'))
        self.assertIsNone(self.step())
        self.assertEqual(len(self.reviews()), 1)
        self.assertEqual(len(self.launch.calls), 1)

    def test_a_kill_after_the_start_finds_the_decision(self):
        ref = self.to_decision()
        rec = self.record()
        common.write_json(conductrec.path(self.flow),
                          dict(rec, check=dict(rec['check'], decision=None)))
        self.assertIsNone(self.step())
        self.assertEqual(self.record()['check']['decision'], ref)
        self.assertEqual(len(self.launch.calls), 1)

    def test_a_gave_up_decision_waits_and_try_again_starts_one_more(self):
        ref = self.to_decision()
        qid = self.model_gives_up(ref)
        self.assertIsNone(self.step())  # it waits for the driver question
        questions.answer(qid, choice=2)
        self.assertIsNone(self.step())
        new = self.record()['check']['decision']
        self.assertNotEqual(new, ref)
        self.assertEqual(self.decision(new)['event'], 'design-format')
        self.assertIsNone(self.step())
        self.assertEqual(self.record()['check']['decision'], new)  # no third decision

    def test_stop_the_story_runs_the_stop_path(self):
        ref = self.to_decision()
        qid = self.model_gives_up(ref)
        questions.answer(qid, choice=1)
        self.assertEqual(self.step(), {'flow': self.flow, 'conductor': 'stopped',
                                       'reason': 'design decision stopped'})

    def test_the_answer_to_the_model_question_goes_into_the_next_decision(self):
        """An answer that is not by the user is not in the user rules of the job: the event
        text of the next decision carries it."""
        ref = self.to_decision()
        q = questions.add(self.flow, f'decision-{ref}', 'Merge stories 2 and 3?',
                          'a change of the story list', 'recovery', kind='choice',
                          options=['Merge them', 'Keep them'], recommend=1)
        self.end(self.decision(ref), result={'outcome': 'asked', 'qid': q['qid'],
                                             'summary': 'a design-level problem'})
        self.assertIsNone(self.step())  # the question waits
        self.assertEqual(self.record()['check']['decision'], ref)
        questions.answer(q['qid'], choice=1, by='agent')
        self.assertIsNone(self.step())
        new = self.record()['check']['decision']
        self.assertNotEqual(new, ref)
        job = Path(decide.read_record(*decide.parse_ref(new))['job']).read_text(encoding='utf-8')
        self.assertIn('The last decision asked: Merge stories 2 and 3?', job)
        self.assertIn('The answer: Merge them', job)


class DesignStartFailure(ConductCase):
    """A failed `design start` gives one driver question; an epic that changed after the yes
    gets a new design-review question instead."""

    def accepted(self):
        q = self.to_review()
        questions.answer(q['qid'], choice=1)
        self.assertIsNone(self.step())
        self.assertEqual(self.record()['step'], 'start')
        return q

    def failing(self):
        def fail(flow, design_file, cwd=None):
            print(json.dumps({'error': 'push refused'}))
            raise SystemExit(1)
        return mock.patch.object(designstart, 'start_epic', fail)

    def design_start_asks(self):
        return [q for q in self.driver_asks() if 'could not run design start' in q['question']]

    def fail_once(self):
        self.accepted()
        with self.failing(), contextlib.redirect_stdout(io.StringIO()):
            self.assertIsNone(self.step())
        [q] = self.design_start_asks()
        return q

    def test_a_failed_design_start_gives_one_driver_question(self):
        q = self.fail_once()
        self.assertEqual(q['options'], ['Stop the flow', 'Try again'])
        self.assertEqual(self.flow_entries(text='design start failed')[0]['reason'],
                         'push refused')
        rec = self.record()
        self.assertEqual((rec['step'], rec['state'], rec['ask']['why']),
                         ('start', 'waiting', 'design-start'))
        self.assertIsNone(self.step())  # it waits for the answer: no second start
        self.assertEqual((len(self.design_start_asks()), self.started), (1, []))

    def test_try_again_runs_design_start_once_more(self):
        q = self.fail_once()
        questions.answer(q['qid'], choice=2)
        self.assertIsNone(self.step())
        self.assertIsNone(self.record()['ask'])
        self.assertIsNone(self.step())
        self.assertEqual(self.record()['step'], 'stories')
        self.assertEqual(self.started, [EPIC])

    def test_stop_the_flow_runs_the_stop_path(self):
        q = self.fail_once()
        questions.answer(q['qid'], choice=1)
        self.assertEqual(self.step()['conductor'], 'stopped')
        self.assertEqual(self.record()['state'], 'stopped')

    def test_an_epic_that_changed_after_the_yes_gets_a_new_review_question(self):
        old = self.accepted()
        self.epic(COMPLETE + '\nA late fix of a typo.\n')

        def refuse_changed(flow, design_file, cwd=None):
            raise flows.FlowError('the epic changed after its approval')
        with mock.patch.object(designstart, 'start_epic', refuse_changed):
            self.assertIsNone(self.step())
        rec = self.record()
        self.assertEqual((rec['step'], rec['review_qid'], rec['explain'], rec['state']),
                         ('check', None, None, 'running'))
        self.assertEqual(self.design_start_asks(), [])
        for _ in range(3):
            self.assertIsNone(self.step())
        new = [q for q in self.reviews() if q['qid'] != old['qid']]
        self.assertEqual(len(new), 1)
        self.assertEqual(self.record()['review_qid'], new[0]['qid'])


class StopOrder(ConductCase):
    """The stop path: the record `stopped`, the claim released, then `flow stop`."""

    def test_flow_stop_runs_after_the_record_and_the_release(self):
        self.step()
        self.assertEqual(self.claim()['state'], 'active')
        calls = []

        def stop_flow(flow, after_task=False, by='user', reason=None):
            if self.claim().get('state') == 'active':
                raise AssertionError('the driver claim is still active')
            self.assertEqual(self.record()['state'], 'stopped')
            calls.append((flow, by, reason))
        with mock.patch.object(flowcmd, 'stop_flow', stop_flow):
            out = self.conductor.stop('epic rejected')
        self.assertEqual(out['conductor'], 'stopped')
        self.assertEqual(calls, [(self.flow, 'autopilot', 'epic rejected')])
        self.assertIsNone(common.read_json(self.sdir / 'worker.json')['pid'])

    def test_a_kill_before_flow_stop_leaves_a_stopped_record(self):
        self.step()
        with mock.patch.object(flowcmd, 'stop_flow', side_effect=prompt_tests.Killed):
            with self.assertRaises(prompt_tests.Killed):
                self.conductor.stop('epic rejected')
        self.assertEqual(self.record()['state'], 'stopped')
        self.assertFalse(conductrec.restart_due(self.flow, False))
        self.assertEqual(self.record()['stop_reason'], 'epic rejected')
        self.assertEqual(flows.load_flow(self.flow)['state'], 'active')  # flow stop finishes it

    def test_a_quiet_flow_ends_the_conductor(self):
        flowcmd.stop_flow(self.flow, by='user')
        self.assertEqual(self.step()['conductor'], 'quiet')

    def test_a_stop_after_the_task_gives_a_held_prompt_its_deadline_again(self):
        """`flow stop --after-task` keeps the design session alive, and the conductor exits:
        the prompt that it held for a decision must not wait for ever."""
        self.assertIsNone(self.step())
        w = self.ask()
        self.assertIsNone(self.step())  # a decision starts and holds the prompt
        self.sup.process_inbox()
        self.assertIsNone(self.waiting()['deadline'])
        with mock.patch.object(flowcmd, 'stop_session',
                               lambda sdir, **kw: {'session': Path(sdir).name}):
            flowcmd.stop_flow(self.flow, after_task=True, by='user')
        self.assertEqual(self.step()['conductor'], 'quiet')
        self.assertEqual([m for m in self.inbox() if 'extend' in m],
                         [{'extend': conductprompt.UNHOLD_S, 'prompt_id': w['id'],
                           'by': 'autopilot'}])
        self.sup.process_inbox()
        self.assertIsNotNone(self.waiting()['deadline'])
        self.assertEqual(len(self.flow_entries(kind='note', prompt=w['id'])), 1)
        self.assertEqual(self.step()['conductor'], 'quiet')  # the deadline is there: no more
        self.assertFalse([m for m in self.inbox() if 'extend' in m])


class Restart(ConductCase):
    """A conductor that starts again (a new object over the same record, by the watchdog)
    continues at the step of its record and repeats nothing (Task 5)."""

    def restart(self):
        self.conductor.leases.close()
        self.conductor = conductor.Conductor(self.flow, 'watchdog')
        self.addCleanup(self.conductor.leases.close)

    def test_the_same_session_and_the_same_decision_of_a_handled_prompt(self):
        self.assertIsNone(self.step())
        self.ask()
        self.assertIsNone(self.step())
        handled, refs = self.record()['handled'], self.decision_refs()
        self.restart()
        for _ in range(2):
            self.assertIsNone(self.step())
        self.assertEqual((self.record()['handled'], self.decision_refs()), (handled, refs))
        self.assertEqual(len(self.launch.calls), 1)
        self.assertEqual(self.record()['design_session'], SID)
        self.assertEqual(self.creates, [])  # no design session started

    def test_a_resumed_design_session_stays_the_design_session(self):
        self.assertIsNone(self.step())
        resumed = self.state / 'sessions' / SID2
        (resumed / 'inbox').mkdir(parents=True)
        meta = common.read_json(self.sdir / 'session.json')
        common.write_json(resumed / 'session.json', dict(meta, restore_from=SID,
                                                         created=common.now() + 1))
        common.write_json(resumed / 'state.json', {'status': 'running', 'pid': os.getpid(),
                                                   'seq': 0, 'events': []})
        self.restart()
        self.assertIsNone(self.step())
        self.assertEqual(self.record()['design_session'], SID)
        self.assertEqual(conductor.design_sessions(self.flow), [SID])
        lease = common.read_json(resumed / 'worker.json')
        self.assertEqual((lease['pid'], lease['worker']), (os.getpid(), 'driver'))

    def test_the_same_process_moves_the_watch_lease_to_a_resumed_session(self):
        self.assertIsNone(self.step())
        resumed = self.state / 'sessions' / SID2
        (resumed / 'inbox').mkdir(parents=True)
        meta = common.read_json(self.sdir / 'session.json')
        common.write_json(resumed / 'session.json', dict(meta, restore_from=SID,
                                                         created=common.now() + 1))
        common.write_json(resumed / 'state.json', {'status': 'running', 'pid': os.getpid(),
                                                   'seq': 0, 'events': []})
        self.assertIsNone(self.step())
        self.assertEqual(self.conductor.leases.watched, {SID2})
        self.assertIsNone(common.read_json(self.sdir / 'worker.json')['pid'])
        self.assertEqual(common.read_json(resumed / 'worker.json')['pid'], os.getpid())

    def test_the_review_question_is_not_asked_again(self):
        q = self.to_review()
        self.restart()
        for _ in range(2):
            self.assertIsNone(self.step())
        self.assertEqual([r['qid'] for r in self.reviews()], [q['qid']])
        rec = self.record()
        self.assertEqual((rec['review_qid'], rec['state']), (q['qid'], 'waiting'))
        self.assertEqual(self.started, [])

    def accepted(self):
        """The yes to the design-review question: the record is at the step `start`."""
        q = self.to_review()
        questions.answer(q['qid'], choice=1)
        self.assertIsNone(self.step())
        self.assertEqual(self.record()['step'], 'start')

    def started_epic(self):
        """What a design start that ran to its end left: the epic in flow.json, no journal."""
        self.fake_start(self.flow, EPIC, str(self.repo))
        with flows.edit_flow(self.flow) as info:
            info['epic'] = {'branch': 'epic/digest', 'path': EPIC}
        self.started.clear()

    def test_a_restart_after_the_end_of_design_start_runs_it_no_more(self):
        self.accepted()
        self.started_epic()  # a kill came before the record `done`
        self.restart()
        self.assertIsNone(self.step())
        self.assertEqual(self.started, [])
        self.assertEqual((self.record()['state'], self.record()['step']), ('running', 'stories'))

    def test_finished_reads_only_this_epic_in_the_repository(self):
        self.epic()
        self.started_epic()
        self.assertTrue(designstart.finished(self.flow, EPIC))
        self.assertTrue(designstart.finished(self.flow, str(self.repo / EPIC)))
        self.assertFalse(designstart.finished(self.flow, str(self.repo.parent / 'other.md')))
        self.assertFalse(designstart.finished(self.flow, 'docs/designs/other.md'))

    def test_an_open_design_start_journal_runs_design_start_again(self):
        self.accepted()
        self.started_epic()
        common.write_json(journal.ops_dir(flow=self.flow) / 'design-start.json',
                          {'kind': 'design-start', 'started': common.now()})
        self.restart()
        self.assertIsNone(self.step())
        self.assertEqual(self.record()['step'], 'stories')
        self.assertEqual(self.started, [EPIC])

    def test_a_restart_keeps_the_state_and_a_user_start_ends_a_refusal(self):
        conductrec.update(self.flow, state='waiting', refused='no progress', restarts=3)
        with mock.patch.object(conductor.Conductor, 'step', return_value={'ended': True}):
            self.assertEqual(conductor.Conductor(self.flow, 'watchdog').run(), {'ended': True})
            rec = self.record()
            self.assertEqual((rec['state'], rec['refused'], rec['pid']),
                             ('waiting', 'no progress', os.getpid()))
            conductor.Conductor(self.flow, 'user').run()
        rec = self.record()
        self.assertEqual((rec['state'], rec['refused'], rec['restarts']), ('waiting', None, 0))


class StatusLines(ConductCase):
    """`flow status` and `flow next` show the claim of the label `driver` like any claim."""

    def test_flow_status_shows_the_driver_claim_and_its_stage(self):
        self.assertIsNone(self.step())
        out = waiting.status_view(self.flow)
        [claim] = [c for c in out['claims'] if c['worker'] == 'driver']
        self.assertEqual((claim['stage'], claim['state'], claim['activity']),
                         ('design', 'active', 'working'))
        self.assertIn('driver', out['active_claims'])
        self.to_review()
        [claim] = [c for c in waiting.status_view(self.flow)['claims']
                   if c['worker'] == 'driver']
        self.assertEqual(claim['stage'], 'design-review')

    def test_a_live_conductor_gives_no_quiet_worker_line(self):
        self.assertIsNone(self.step())
        found = flowwatch.FlowWatch(self.flow).check(False)
        self.assertNotIn('lapsed', found)
        self.assertNotIn('unwatched', found)

    def lost(self):
        """The conductor died long ago: its lease, claim and watch lease are old."""
        self.assertIsNone(self.step())
        self.conductor.leases.watched.clear()  # a dead process ends no watch lease
        old = common.now() - 10 * common.WATCH_GAP_S
        common.write_json(flows.lease_file(self.flow, 'driver'),
                          {'worker': 'driver', 'pid': 99_999_999, 't': old, 'holding': True})
        with flows.edit_flow(self.flow) as info:
            info['workers']['driver'].update(claimed=old, renewed=old)
        common.write_json(self.sdir / 'worker.json', {
            'pid': 99_999_999, 'owner': None, 'since': 0, 'started': old, 'worker': 'driver'})

    def test_a_dead_conductor_gives_one_flow_recover_line(self):
        self.lost()
        found = flowwatch.FlowWatch(self.flow).check(False)
        self.assertEqual([(w['worker'], w['stage']) for w in found['lapsed']],
                         [('driver', 'design')])
        self.assertNotIn('unwatched', found)
        lines = flowtext.flow_text(dict(found, flow=self.flow)).splitlines()
        recover = [line for line in lines if 'flow recover' in line]
        self.assertEqual(len(recover), 1)
        self.assertTrue(recover[0].startswith('QUIET WORKER driver (design)'), recover)

    def test_a_released_conductor_claim_gives_the_no_worker_line_as_before(self):
        self.lost()
        flows.release(self.flow, 'driver')
        found = flowwatch.FlowWatch(self.flow).check(False)
        self.assertNotIn('lapsed', found)
        self.assertEqual([s['session'] for s in found['unwatched']], [SID])


class Leases(prompt_tests.PromptCase):
    """conductlease: the claim, its lease and the watch leases, moved out of conductor.py."""

    def setUp(self):
        super().setUp()
        self.leases = conductlease.Leases(self.flow, conductor.LABEL)
        self.addCleanup(self.leases.close)
        self.other = self.state / 'sessions' / SID2
        (self.other / 'inbox').mkdir(parents=True)

    def lease(self, sdir):
        return common.read_json(sdir / 'worker.json', {}) or {}

    def test_it_watches_a_set_and_end_all_ends_each_one(self):
        for sid in (SID, SID2):
            self.assertTrue(self.leases.watch(sid))
        self.assertEqual(self.leases.watched, {SID, SID2})
        for sdir in (self.sdir, self.other):
            self.assertEqual((self.lease(sdir)['pid'], self.lease(sdir)['worker']),
                             (os.getpid(), 'driver'))
        self.leases.end_all()
        self.assertEqual(self.leases.watched, set())
        for sdir in (self.sdir, self.other):
            self.assertEqual((self.lease(sdir)['pid'], self.lease(sdir)['worker']),
                             (None, 'driver'))

    def test_unwatch_ends_one_and_watch_set_ends_the_others(self):
        self.leases.watch(SID)
        self.leases.watch(SID2)
        self.leases.unwatch(SID2)
        self.assertEqual(self.leases.watched, {SID})
        self.assertIsNone(self.lease(self.other)['pid'])
        self.leases.watch_set([SID2])
        self.assertEqual(self.leases.watched, {SID2})
        self.assertIsNone(self.lease(self.sdir)['pid'])
        self.assertEqual(self.lease(self.other)['pid'], os.getpid())

    def test_a_lease_of_another_pid_is_not_cleared(self):
        self.leases.watch(SID)
        taken = {'pid': 99_999_999, 'owner': 'chat', 'since': 0, 'started': 1,
                 'worker': 'story-1'}
        common.write_json(self.sdir / 'worker.json', taken)  # a worker took the session over
        self.leases.end_all()
        self.assertEqual(self.lease(self.sdir), taken)
        self.assertEqual(self.leases.watched, set())

    def test_a_session_with_no_folder_gets_no_lease_and_no_folder(self):
        gone = '20261210-120000-plan-f3f3'
        self.assertFalse(self.leases.watch(gone))
        self.leases.unwatch(gone)
        self.assertFalse((self.state / 'sessions' / gone).exists())
        self.assertEqual(self.leases.watched, set())

    def test_the_claim_and_its_release(self):
        self.leases.hold('flow conduct')
        self.leases.claim('design')
        self.leases.claim('design')  # the same stage: no second claim
        claim = flows.load_flow(self.flow)['workers']['driver']
        self.assertEqual((claim['stage'], claim['state']), ('design', 'active'))
        self.assertEqual(self.leases.claimed, 'design')
        self.leases.release()
        self.leases.release()  # a second call changes nothing
        self.assertEqual(flows.load_flow(self.flow)['workers']['driver']['state'], 'released')
        self.assertIsNone(self.leases.claimed)


class GateCase(FlowRepo):
    """A repository as the current folder, and a start of the conductor that starts no process."""

    def setUp(self):
        super().setUp()
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.repo)
        self.launched = []
        patcher = mock.patch.object(conductlaunch, 'start',
                                    lambda flow, by: self.launched.append((flow, by))
                                    or {'flow': flow, 'by': by, 'method': 'popen', 'pid': 1})
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(gate, 'epic_refusal', return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def key(self, on):
        return mock.patch.object(timing, 'driver_steps', return_value=on)

    def pending(self):
        return flows.start_flow(None, 'add a design step', str(self.repo))['flow']


class Gate(GateCase):
    """When a conductor starts, and when it exits with no work."""

    def test_the_key_off_starts_no_conductor_and_the_status_is_as_before(self):
        flow = self.pending()
        with self.key(False):
            out = flowcmd.set_kind(flow, 'complex')
        self.assertEqual(out, {'flow': flow, 'kind': 'complex', 'stage': 'design'})
        self.assertEqual(self.launched, [])
        self.assertIsNone(conductrec.read(flow))
        self.assertEqual(flows.status(flow)['claims'], [])
        with self.key(False):
            self.assertEqual(conductor.conduct(flow), {'flow': flow, 'conductor': 'idle',
                                                       'reason': 'driver_steps is off'})

    def test_the_key_on_starts_the_conductor_from_flow_kind(self):
        flow = self.pending()
        with self.key(True):
            out = flowcmd.set_kind(flow, 'complex')
        self.assertEqual(self.launched, [(flow, 'flow-kind')])
        self.assertEqual(out['conductor']['by'], 'flow-kind')
        [note] = [e for e in common.read_jsonl(common.flow_dir(flow) / 'decisions.jsonl')
                  if e.get('text') == 'started the conductor (popen)']
        self.assertIn('the stories of the complex flow', note['reason'])

    def test_flow_start_kind_complex_starts_the_conductor(self):
        args = types.SimpleNamespace(task='add a design step', plan=None, kind='complex',
                                     base=None, cli_args=[])
        out = io.StringIO()
        with self.key(True), mock.patch.object(gate, 'require_ready'), \
                mock.patch.object(gate, 'require_epic'), contextlib.redirect_stdout(out):
            flowcmd.cmd_flow_start(args)
        result = json.loads(out.getvalue().strip().splitlines()[-1])
        self.assertEqual(self.launched, [(result['flow'], 'flow-start')])
        self.assertEqual(result['conductor']['by'], 'flow-start')

    def test_flow_start_keeps_the_runner_flags_for_the_conductor(self):
        args = types.SimpleNamespace(task='add a design step', plan=None, kind=None,
                                     base=None, cli_args=['--codex'])
        out = io.StringIO()
        with mock.patch.object(gate, 'require_ready') as ready, \
                contextlib.redirect_stdout(out):
            flowcmd.cmd_flow_start(args)
        flow = json.loads(out.getvalue().strip().splitlines()[-1])['flow']
        self.assertEqual(ready.call_args[0][1], ['--codex'])
        self.assertEqual(flows.load_flow(flow)['cli_args'], ['--codex'])

    def test_a_failed_launch_leaves_a_record_for_the_watchdog(self):
        flow = self.pending()
        with self.key(True), mock.patch.object(conductlaunch, 'start',
                                               side_effect=OSError('no systemd-run')):
            out = flowcmd.set_kind(flow, 'complex')
        self.assertEqual((out['kind'], out['conductor']['error']),
                         ('complex', 'OSError: no systemd-run'))
        rec = conductrec.read(flow)
        self.assertEqual((rec['state'], rec['pid']), ('running', None))
        self.assertTrue(conductrec.restart_due(flow, False))
        [entry] = [e for e in common.read_jsonl(common.flow_dir(flow) / 'decisions.jsonl')
                   if e.get('text', '').startswith('the conductor did not start')]
        self.assertEqual(entry['reason'], 'OSError: no systemd-run')

    def test_with_no_key_flow_kind_and_flow_start_start_the_conductor(self):
        # Story 14: the driver runs the steps by default; no config names the key
        self.assertFalse(Path(os.environ['AUTOPILOT_CONFIG']).exists())
        self.assertNotIn('driver_steps', (self.repo / '.autopilot/config').read_text(
            encoding='utf-8'))
        flow = self.pending()
        self.assertEqual(flowcmd.set_kind(flow, 'simple')['conductor']['by'], 'flow-kind')
        args = types.SimpleNamespace(task='add a design step', plan=None, kind='complex',
                                     base=None, cli_args=[])
        out = io.StringIO()
        with mock.patch.object(gate, 'require_ready'), mock.patch.object(gate, 'require_epic'), \
                contextlib.redirect_stdout(out):
            flowcmd.cmd_flow_start(args)
        started = json.loads(out.getvalue().strip().splitlines()[-1])['flow']
        self.assertEqual(self.launched, [(flow, 'flow-kind'), (started, 'flow-start')])

    def test_the_key_of_the_flow_repository_counts_in_another_folder(self):
        Path(os.environ['AUTOPILOT_CONFIG']).write_text('driver_steps = off\n', encoding='utf-8')
        common.make_dirs(self.repo / '.autopilot')
        (self.repo / '.autopilot' / 'config').write_text('driver_steps = on\n', encoding='utf-8')
        flow = self.pending()
        elsewhere = common.make_dirs(Path(self.tmp.name) / 'elsewhere')
        os.chdir(elsewhere)
        flowcmd.set_kind(flow, 'complex')
        self.assertEqual(self.launched, [(flow, 'flow-kind')])

    def test_conduct_is_idle_for_a_flow_with_no_work(self):
        pending = self.pending()
        stopped = flows.start_flow('complex', 'x', str(self.repo))['flow']
        with flows.edit_flow(stopped) as info:
            info['state'] = 'stopped'
        done = flows.start_flow('complex', 'x', str(self.repo))['flow']
        conductrec.update(done, state='done')
        with self.key(True):
            self.assertEqual(conductor.conduct(pending), {
                'flow': pending, 'conductor': 'idle',
                'reason': 'the flow is pending, not simple or complex'})
            self.assertEqual(conductor.conduct(stopped)['reason'], 'the flow is stopped')
            self.assertEqual(conductor.conduct(done)['reason'], 'the conductor record is done')
            self.assertEqual(conductor.conduct('flow-unknown')['reason'], 'unknown flow')
        self.assertIsNone(conductrec.read(pending))

    def test_a_second_conductor_exits_at_once(self):
        flow = flows.start_flow('complex', 'x', str(self.repo))['flow']
        with self.key(True), common.file_lock(common.flow_dir(flow) / conductor.LOCK), \
                mock.patch.object(conductor, 'Conductor', refuse('Conductor')):
            out = conductor.conduct(flow)
        self.assertEqual(out, {'flow': flow, 'conductor': 'busy',
                               'reason': 'another conductor runs this flow'})


class SimpleFlow(GateCase):
    """A SIMPLE flow (Story 15): the conductor gives each pass to `conductsimple`."""

    def setUp(self):
        super().setUp()
        self.flow = flows.start_flow('simple', 'add caching', str(self.repo))['flow']
        self.passes = []

    def passed(self, conductor_, rec, info):
        self.passes.append((conductor_.flow, rec['state'], info['kind']))

    def step(self):
        return conductor.Conductor(self.flow, 'test').step()

    def test_a_pass_goes_to_the_simple_stages(self):
        conductrec.update(self.flow, state='waiting', step='stories',
                          ask={'qid': 'q-1', 'why': 'start'})  # no stage of a complex flow runs
        with mock.patch.object(conductsimple, 'conduct', self.passed), \
                mock.patch.object(conductstory, 'conduct', refuse('conductstory.conduct')), \
                mock.patch.object(conductor.Conductor, 'wait_ask', refuse('wait_ask')), \
                mock.patch.object(conductor.Conductor, 'design', refuse('design')):
            self.assertIsNone(self.step())
        self.assertEqual(self.passes, [(self.flow, 'waiting', 'simple')])

    def test_a_final_record_or_a_quiet_flow_gives_no_pass(self):
        with mock.patch.object(conductsimple, 'conduct', refuse('conductsimple.conduct')):
            for state in conductrec.FINAL:
                with self.subTest(record=state):
                    conductrec.update(self.flow, state=state)
                    self.assertEqual(self.step(), {'flow': self.flow, 'conductor': state})
            conductrec.update(self.flow, state='running')
            for state in flows.QUIET_STATES:
                with self.subTest(flow=state):
                    self.edit_flow_json(self.flow, state=state)
                    self.assertEqual(self.step()['conductor'], 'quiet')

    def test_a_published_flow_that_is_not_closed_gets_its_pass(self):
        self.edit_flow_json(self.flow, publish={'pr': 'https://example.invalid/pr/1'})
        conductrec.update(self.flow, state='running')
        with mock.patch.object(conductsimple, 'conduct', self.passed):
            self.assertIsNone(self.step())
        self.assertEqual(len(self.passes), 1)

    def test_an_old_runner_runs_it_and_no_epic_gate_is_called(self):
        """The runner gate is for an epic only. The first pass starts the plan session with the
        real `plancmd.start_plan` (only its supervisor is a fake). The other functions of `gate`
        stay real: a plan and a run start call them."""
        real = conductsimple.conduct

        def one_pass(conductor_, rec, info):  # the next pass would wait for the planner
            self.assertIsNone(real(conductor_, rec, info))
            return conductor_.result('passed')
        runner = kill.executable(Path(self.tmp.name) / 'ralphex-old',
                                 "print('ralphex v1.7.0-windows.6')\n")
        fakebin = common.make_dirs(Path(self.tmp.name) / 'fake-bin')
        for name in ('claude', 'codex'):  # logged in, never the real ones
            kill.executable(fakebin / name, kill.MODEL_CLI)
        gates = [name for name in vars(gate) if name.startswith('epic_')] + ['require_epic']
        self.assertGreaterEqual(len(gates), 3)
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.dict(os.environ, {
                'AUTOPILOT_CLI': str(runner), 'AUTOPILOT_NO_ROUTER': '1',
                'PATHEXT': os.environ.get('PATHEXT', '') + os.pathsep + '.PY',
                'PATH': str(fakebin) + os.pathsep + os.environ['PATH']}))
            os.environ.pop('AUTOPILOT_DESIGN', None)  # the fence says that each runner is new
            self.assertTrue(gate.epic_items())  # the runner is too old for an epic
            for name in gates:
                stack.enter_context(mock.patch.object(gate, name, refuse(f'gate.{name}')))
            stack.enter_context(mock.patch.object(
                sessions, 'launch_supervisor',
                return_value=types.SimpleNamespace(pid=os.getpid(), method='popen')))
            stack.enter_context(mock.patch.object(conductsimple, 'conduct', one_pass))
            stack.enter_context(self.key(True))
            out = conductor.conduct(self.flow)
        self.assertEqual((out['flow'], out['conductor']), (self.flow, 'passed'))
        [session] = flows.flow_sessions(self.flow)
        meta = common.read_json(self.state / 'sessions' / session['session'] / 'session.json')
        self.assertEqual((meta['kind'], meta['target'], meta.get('step'), meta.get('mode')),
                         ('plan', 'add caching', None, None))
        self.assertEqual(conductrec.story(conductrec.read(self.flow), 'simple')['plan_session'],
                         session['session'])
        self.assertEqual(conductrec.read(self.flow)['pid'], os.getpid())
        [note] = [e for e in common.read_jsonl(common.flow_dir(self.flow) / 'decisions.jsonl')
                  if e.get('text') == 'the conductor started (by user)']
        self.assertIn('the publish of the simple flow', note['reason'])


class Imports(unittest.TestCase):
    """flowcmd and the watchdog start the conductor through conductlaunch: no import cycle."""

    @staticmethod
    def imports(name):
        tree = ast.parse((PACKAGE / f'{name}.py').read_text(encoding='utf-8'))
        found = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level == 1:
                found |= {node.module} if node.module else {a.name for a in node.names}
        return found

    def test_flowcmd_imports_conductlaunch_and_not_conductor(self):
        self.assertIn('conductlaunch', self.imports('flowcmd'))
        for name in ('flowcmd', 'watchdog', 'conductlaunch'):
            with self.subTest(module=name):
                self.assertNotIn('conductor', self.imports(name))
        self.assertEqual(self.imports('conductlaunch'), {'common', 'hostenv', 'jobs'})
        self.assertIn('flowcmd', self.imports('conductor'))

    def test_the_launch_returns_at_once(self):
        calls = []

        def launch_job(argv, cwd, log, sdir, env, force=None):
            calls.append(argv)
            return types.SimpleNamespace(method='popen', proc=types.SimpleNamespace(pid=7),
                                         attempts=[])
        with mock.patch.object(conductlaunch.jobs, 'launch_job', launch_job), \
                mock.patch.object(conductlaunch, 'folder', return_value=Path('/x/conductor')):
            out = conductlaunch.start('flow-20261210-000000-abcd', 'watchdog')
        self.assertEqual(calls[0][1:], [str(common.SCRIPT), 'flow', 'conduct', '--flow',
                                        'flow-20261210-000000-abcd', '--by', 'watchdog'])
        self.assertEqual((out['method'], out['pid']), ('popen', 7))


class ManagerStart(unittest.TestCase):
    """`flow conduct --env-file`: the start of a service manager loads the clean environment."""

    FLOW = 'flow-20261210-000000-abcd'

    def args(self):
        return types.SimpleNamespace(flow=self.FLOW, by='watchdog', env_file='/x/env',
                                     launch_method='systemd', launch_label='ap-conductor')

    def test_a_fresh_process_keeps_who_started_it(self):
        with mock.patch.object(conductor.jobs, 'load_launch_env', return_value={'A': '1'}), \
                mock.patch.object(common, 'WINDOWS', False), \
                mock.patch.object(conductor.os, 'execve',
                                  side_effect=SystemExit('exec')) as execve:
            with self.assertRaises(SystemExit):
                conductor.cmd_flow_conduct(self.args())
        exe, argv, env = execve.call_args[0]
        self.assertEqual(argv[2:], ['flow', 'conduct', '--flow', self.FLOW, '--by', 'watchdog',
                                    '--launch-method', 'systemd',
                                    '--launch-label', 'ap-conductor'])
        self.assertNotIn('--env-file', argv)
        self.assertEqual((exe, env), (sys.executable, {'A': '1'}))

    def test_windows_runs_in_this_process_and_releases_the_job(self):
        with mock.patch.object(conductor.jobs, 'load_launch_env', return_value={'AP_X': '1'}), \
                mock.patch.object(common, 'WINDOWS', True), \
                mock.patch.object(conductor.os, 'execve', refuse('os.execve')), \
                mock.patch.object(conductor, 'conduct',
                                  return_value={'conductor': 'idle'}) as conduct, \
                mock.patch.object(conductor.jobs, 'release_job') as release, \
                mock.patch.dict(os.environ), contextlib.redirect_stdout(io.StringIO()):
            conductor.cmd_flow_conduct(self.args())
            self.assertEqual(os.environ.get('AP_X'), '1')
        conduct.assert_called_once_with(self.FLOW, 'watchdog')
        release.assert_called_once_with('systemd', 'ap-conductor')


if __name__ == '__main__':
    unittest.main()
