"""A supervisor that starts again for a lost session restores the state of the lost one."""
import contextlib
import functools
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'autopilot/skills/autopilot/scripts'
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)
from autopilot_driver import (  # noqa: E402
    common, control, events, patterns, sessions, supervisor, timing, watch)
from autopilot_driver.supervisor import limits, restore  # noqa: E402
import test_autopilot  # noqa: E402  (a module import: its test classes do not run twice)

OLD, NEW = '20261206-100000-run-0001', '20261206-110000-run-0002'
FLOW = 'flow-20261206-100000-abcd'
CHOICE = {'kind': 'choice', 'question': 'Pick a store', 'options': ['SQLite', 'Files'],
          'free_text': False}
CLOCK = 2_000_000_000.0  # later than every real time of a run


def restart(category='transient'):
    return {'t': '10:00:00', 'error': 'boom', 'category': category, 'exit_code': 1}


def limit(**fields):
    return {'since': CLOCK - 600, 'retries': 2, 'tool': 'claude', 'handled_by': 'autopilot',
            'next_retry_at': CLOCK + 300, **fields}


def both_ways(test):
    """Run test(self, start) for each way to start again after a session: start(state) gives the
    supervisor of a new session that resumes it, or of a second start in its own folder."""
    @functools.wraps(test)
    def run(self):
        for start in (self.resumed, self.same_folder):
            with self.subTest(start=start.__name__):
                test(self, start)
    return run


class RestoreCase(unittest.TestCase):
    """The folders of an old and a new session in a temporary state folder."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve()
        patcher = mock.patch.dict(os.environ, {'AUTOPILOT_STATE_DIR': str(self.dir),
                                               'AUTOPILOT_BACKOFF': '0'})
        patcher.start()
        self.addCleanup(patcher.stop)
        # an exited process: its handle stays open here, so Windows does not use the pid again
        self.gone = subprocess.Popen([sys.executable, '-c', 'pass'])
        self.gone.wait()
        self.cases = 0

    def folder(self, sid):
        return self.dir / f'case-{self.cases}' / 'sessions' / sid

    def write(self, sid, state=None, **meta):
        common.make_dirs(self.folder(sid) / 'inbox')
        common.write_json(self.folder(sid) / 'session.json', {
            'kind': 'run', 'target': 'docs/plans/x.md', 'repo': str(self.dir),
            'argv': ['ralphex', 'docs/plans/x.md'], 'policy': timing.load_policy(),
            'max_restarts': 5, **meta})
        common.write_json(self.folder(sid) / 'state.json',
                          {'status': 'starting', 'seq': 0, 'events': []} if state is None
                          else state)

    def lost(self, **state):
        return {'status': 'running', 'pid': self.gone.pid, 'seq': 4, 'last_seq': 4, 'events': [],
                'attempt': 1, 'restarts': [], **state}

    def start(self, sid=NEW):
        sup = supervisor.Supervisor(self.folder(sid))
        self.addCleanup(sup.log.close)
        return sup

    def resumed(self, old, **meta):
        """The supervisor of a new session that continues a session with the state old."""
        self.cases += 1  # new folders: nothing of another start in this test
        self.write(OLD, old, **meta)
        self.write(NEW, restore_from=OLD, **meta)
        return self.start()

    def same_folder(self, state, **meta):
        """The supervisor that starts again in the folder of a session with this state."""
        self.cases += 1
        self.write(NEW, state, **meta)
        return self.start()

    def kinds(self, sup):
        return [e['kind'] for e in sup.state['events']]

    def decisions(self, sup):
        return common.read_jsonl(sup.sdir / 'decisions.jsonl')

    @contextlib.contextmanager
    def steps(self, sup, codes=(0,)):
        """The order of sleeps and attempts of sup.run(); no sleep and no runner is real."""
        order, codes = [], iter(codes)

        def sleep(delay):
            order.append(('sleep', delay))
            return True

        def attempt():
            order.append(('attempt', sup.state['status']))
            sup.state['attempt'] += 1
            return next(codes)

        with mock.patch.object(sup, 'sleep_interruptible', sleep), \
                mock.patch.object(sup, 'attempt', attempt), \
                mock.patch.object(limits, 'now', lambda: CLOCK):
            yield order


class RestoredState(RestoreCase):

    STATE = {'restarts': [restart(), restart('limit')], 'attempt': 3, 'skip_external': True,
             'stop_after': True, 'review_rounds': 2, 'review_revised': 1,
             'review_reviewer': 'Same agent', 'task_log': {'Task 1': {'index': 1, 'models': []}},
             'steps': [{'section': 'task iteration 1'}], 'limit': limit()}

    @both_ways
    def test_every_key_of_a_lost_session_is_restored(self, start):
        self.assertEqual(sorted(self.STATE), sorted(restore.RESTORED_KEYS))
        for status in ('running', 'restarting', 'waiting', 'starting'):
            sup = start(self.lost(status=status, **self.STATE))
            with self.subTest(status=status):
                for key, value in self.STATE.items():
                    self.assertEqual(sup.state[key], value, key)
                self.assertEqual((sup.state['status'], sup.state['pid']),
                                 ('running', os.getpid()))

    def test_a_key_that_the_lost_session_does_not_have_stays_fresh(self):
        sup = self.resumed({'status': 'running', 'pid': self.gone.pid})
        self.assertEqual((sup.state['attempt'], sup.state['restarts'], sup.state['task_log']),
                         (0, [], {}))
        self.assertNotIn('limit', sup.state)
        self.assertNotIn('restored_prompt', sup.state)

    @both_ways
    def test_the_run_says_once_what_it_restored(self, start):
        sup = start(self.lost(**self.STATE))
        session = OLD if sup.meta.get('restore_from') else NEW
        with self.steps(sup):
            sup.run()
        [line] = [d for d in self.decisions(sup) if 'restored state' in d['text']]
        self.assertEqual((line['kind'], line['by'], line['text']),
                         ('recovery', 'autopilot', f'restored state of {session}'))
        [event] = [e for e in sup.state['events'] if e['kind'] == 'restored']
        self.assertEqual((event['session'], event['attempt']), (session, 3))
        self.assertEqual(event['kept'], ['2 restarts', 'the limit wait (next try in 5 min)',
                                         'the queued stop'])
        self.assertIn(f'The supervisor of {session} was lost', events.event_line(event))
        self.assertIn('the queued stop', events.event_line(event))

    def test_a_start_with_nothing_lost_says_nothing(self):
        self.write(NEW)
        sup = self.start()
        with self.steps(sup):
            sup.run()
        self.assertNotIn('restored', self.kinds(sup))
        self.assertEqual(self.decisions(sup), [])

    def test_nothing_is_written_before_the_supervisor_registers(self):
        self.write(OLD, self.lost(**self.STATE))
        self.write(NEW, restore_from=OLD)
        before = (self.folder(NEW) / 'state.json').read_bytes()
        sup = self.start()
        self.assertEqual((self.folder(NEW) / 'state.json').read_bytes(), before)
        self.assertFalse((self.folder(NEW) / 'events.jsonl').exists())
        self.assertFalse((self.folder(NEW) / 'decisions.jsonl').exists())
        self.assertTrue(sup.register())  # the pid and the restored state, in one write
        disk = common.read_json(self.folder(NEW) / 'state.json')
        self.assertEqual((disk['pid'], disk['limit'], disk['stop_after']),
                         (os.getpid(), self.STATE['limit'], True))
        self.assertEqual(common.read_json(self.folder(OLD) / 'state.json'),
                         self.lost(**self.STATE))  # the old session stays as it was

    @both_ways
    def test_the_restarts_and_the_attempt_continue(self, start):
        sup = start(self.lost(attempt=3, restarts=[restart()] * 2))
        sup.spawn = lambda: setattr(sup, 'proc', test_autopilot.FakeProc(rc=0))
        self.assertEqual(sup.attempt(), 0)
        self.assertEqual(sup.state['attempt'], 4)
        self.assertEqual(len(sup.state['restarts']), 2)

    @both_ways
    def test_a_lost_session_at_the_restart_limit_fails_at_the_next_error(self, start):
        sup = start(self.lost(restarts=[restart()] * 5))
        with self.steps(sup, codes=[1]) as order:
            sup.run()
        self.assertEqual([what for what, _ in order], ['attempt'])
        self.assertEqual(sup.state['status'], 'failed')
        self.assertIn('restart limit reached', sup.state['events'][-1]['reason'])

    @both_ways
    def test_a_restored_skip_reaches_the_runner_arguments(self, start):
        sup = start(self.lost(skip_external=True))
        with mock.patch('subprocess.Popen') as popen, \
                mock.patch.object(supervisor.core.threading, 'Thread'):
            popen.return_value.pid = 4321
            sup.spawn()
        self.assertIn('--external-review-tool=none', popen.call_args.kwargs['args'])

    def test_the_runner_pid_is_saved_before_anything_else_starts(self):
        sup = self.resumed(self.lost())
        saved = []

        def thread(**kwargs):
            saved.append(common.read_json(sup.sdir / 'state.json').get('child_pid'))
            return mock.Mock()
        with mock.patch('subprocess.Popen') as popen, \
                mock.patch.object(supervisor.core.threading, 'Thread', thread):
            popen.return_value.pid = 4321
            sup.spawn()
        self.assertEqual(saved, [4321])

    def test_the_newer_state_of_the_own_folder_counts_before_the_resumed_session(self):
        self.write(OLD, self.lost(attempt=2, stop_after=True))
        self.write(NEW, self.lost(attempt=6), restore_from=OLD)
        sup = self.start()
        self.assertEqual((sup.restored, sup.state['attempt']), (NEW, 6))
        self.assertNotIn('stop_after', sup.state)

    def test_an_ended_start_in_the_own_folder_takes_nothing_from_the_resumed_session(self):
        self.write(OLD, self.lost(attempt=2, stop_after=True))
        self.write(NEW, self.lost(status='stopped', attempt=6), restore_from=OLD)
        sup = self.start()
        self.assertIsNone(sup.restored)
        self.assertEqual(sup.state['attempt'], 0)
        self.assertNotIn('stop_after', sup.state)


class SessionLost(RestoreCase):

    def test_only_a_dead_supervisor_before_the_end_is_lost(self):
        me, token = os.getpid(), common.own_token()
        for st, expected in (
                (self.lost(), True),
                (self.lost(status='restarting'), True),
                (self.lost(status='done'), False),
                (self.lost(status='failed'), False),
                (self.lost(status='stopped'), False),
                ({'status': 'starting'}, False),                # no supervisor registered
                ({'status': 'running', 'pid': me}, False),      # it lives
                ({'status': 'running', 'pid': me, 'pid_token': token}, False),
                ({'status': 'running', 'pid': me, 'pid_token': 'another start'}, bool(token)),
                ({}, False)):
            with self.subTest(st=st):
                self.assertIs(sessions.session_lost(st), expected)

    def test_a_missing_old_session_restores_nothing(self):
        self.write(NEW, restore_from=OLD)
        self.assertIsNone(self.start().restored)


class RestoredLimit(RestoreCase):

    @both_ways
    def test_a_retry_time_in_the_future_waits_only_the_rest(self, start):
        sup = start(self.lost(status='restarting', limit=limit()))
        with self.steps(sup) as order:
            sup.run()
        self.assertEqual(order, [('sleep', 300.0), ('attempt', 'restarting')])
        self.assertEqual(sup.state['next_attempt_at'], CLOCK + 300)
        self.assertEqual(sup.state['limit'], limit())  # the same times and retries
        # no second episode: no limit event and no decision but the restore
        self.assertNotIn('limit', self.kinds(sup))
        self.assertEqual(len(self.decisions(sup)), 1)

    @both_ways
    def test_a_retry_time_in_the_past_starts_at_once(self, start):
        past = limit(next_retry_at=CLOCK - 1)
        sup = start(self.lost(status='restarting', limit=past))
        with self.steps(sup) as order:
            sup.run()
        self.assertEqual([what for what, _ in order], ['attempt'])
        self.assertEqual(sup.state['limit'], past)

    @both_ways
    def test_a_limit_of_the_runner_restores_only_the_record(self, start):
        mine = limit(handled_by='ralphex')
        sup = start(self.lost(limit=mine))
        with self.steps(sup) as order:
            sup.run()
        self.assertEqual([what for what, _ in order], ['attempt'])
        self.assertEqual(sup.state['limit'], mine)

    @both_ways
    def test_the_start_lines_of_the_new_runner_do_not_end_the_episode(self, start):
        sup = start(self.lost(limit=limit(handled_by='ralphex')))
        for line in ('starting ralphex loop: docs/plans/x.md', 'progress log: x.txt',
                     '--- task iteration 1 ---',
                     'rate limit detected: "hit your limit" in claude output, waiting 60s '
                     'before retry...'):
            sup.scan_line(line)
        self.assertEqual((sup.state['limit']['retries'], sup.state['limit']['since']),
                         (3, CLOCK - 600))
        self.assertEqual(self.kinds(sup), ['section', 'limit-retry'])
        self.assertEqual(self.decisions(sup), [])
        sup.scan_line('the work goes on')
        self.assertIsNone(sup.state['limit'])
        self.assertEqual(self.kinds(sup)[-1], 'limit-cleared')

    @both_ways
    def test_a_runner_that_works_again_ends_the_episode(self, start):
        sup = start(self.lost(limit=limit(handled_by='ralphex')))
        for line in ('progress log: x.txt', '--- task iteration 1 ---', 'the work goes on'):
            sup.scan_line(line)
        self.assertEqual(self.kinds(sup), ['section', 'limit-cleared'])

    @both_ways
    def test_a_runner_that_fails_at_its_start_did_not_fail_at_the_restored_limit(self, start):
        sup = start(self.lost(limit=limit(handled_by='ralphex')))
        sup.buf = 'progress log: x.txt\nerror: cannot open the log\n'
        self.assertEqual(sup.classify()[0], 'transient')
        sup.scan_line('progress log: x.txt')  # the next start: the old rule
        self.assertIsNone(sup.state['limit'])

    @both_ways
    def test_a_runner_that_fails_at_the_limit_again_waits_again(self, start):
        for line in ("ERROR: You've hit your limit", 'rate limit detected: "hit your limit" in '
                     'claude output, waiting 60s before retry...'):
            with self.subTest(line=line):
                sup = start(self.lost(limit=limit(handled_by='ralphex')))
                sup.scan_line('progress log: x.txt')
                sup.scan_line(line)
                sup.buf = 'it ended\n'
                self.assertEqual(sup.classify()[0], 'limit')

    @both_ways
    def test_a_limit_with_no_retry_time_starts_at_once(self, start):
        sup = start(self.lost(limit=limit(next_retry_at=None)))
        with self.steps(sup) as order:
            sup.run()
        self.assertEqual([what for what, _ in order], ['attempt'])

    @both_ways
    def test_a_stop_during_the_restored_wait_starts_no_runner(self, start):
        sup = start(self.lost(limit=limit(next_retry_at=common.now() + 3600)))
        common.write_json(sup.sdir / 'inbox' / '1.json', {'stop': True})
        with mock.patch.object(sup, 'attempt') as attempt:
            sup.run()
        attempt.assert_not_called()
        self.assertEqual(sup.state['status'], 'stopped')

    def test_the_rest_of_the_wait_survives_a_second_loss(self):
        sup = self.resumed(self.lost(limit=limit()))
        sup.register()
        third = '20261206-120000-run-0003'
        common.write_json(self.folder(NEW) / 'state.json', dict(
            common.read_json(self.folder(NEW) / 'state.json'), pid=self.gone.pid))
        self.write(third, restore_from=NEW)
        again = self.start(third)
        with self.steps(again) as order:
            again.run()
        self.assertEqual(order[0], ('sleep', 300.0))
        self.assertEqual(again.state['limit']['retries'], 2)


class RestoredStop(RestoreCase):

    @both_ways
    def test_the_queued_stop_stops_the_new_runner_at_the_next_safe_point(self, start):
        sup = start(self.lost(stop_after=True))

        def attempt():
            sup.safe_point('Task 2/5')
            return 1
        with mock.patch.object(sup, 'attempt', attempt):
            sup.run()
        self.assertEqual(sup.state['status'], 'stopped')
        self.assertEqual(sup.state['events'][-1]['after'], 'Task 2/5')
        self.assertNotIn('stop-queued', self.kinds(sup))  # queued once, by the user


class RestoredPrompt(RestoreCase):

    def lost_at(self, prompt, start=None, **meta):
        waiting = {**prompt, 'id': 3, 'asked_at': 1.0, 'deadline': None, 'policy_key': 'runtime'}
        sup = (start or self.resumed)(self.lost(status='waiting', waiting=waiting), **meta)
        sup.proc = test_autopilot.FakeProc(rc=None)
        return sup

    def of_kind(self, sup, kind):
        return [e for e in sup.state['events'] if e['kind'] == kind]

    @both_ways
    def test_the_open_prompt_is_kept_and_is_not_open_in_the_new_session(self, start):
        sup = self.lost_at(CHOICE, start)
        self.assertIsNone(sup.state['waiting'])
        self.assertEqual(sup.state['restored_prompt'], {
            'key': {'kind': 'choice', 'question': 'Pick a store',
                    'options': ['SQLite', 'Files']},
            'prompt_id': 3, 'qid': None})

    def test_the_id_of_its_queue_question_is_kept(self):
        folder = self.dir / 'flows' / FLOW
        common.write_json(folder / 'flow.json', {'flow': FLOW, 'state': 'active'})
        for n, session, prompt in ((1, OLD, 2), (2, 'another', 3), (3, OLD, 3), (4, OLD, 9)):
            common.write_json(folder / 'questions' / f'q{n}.json', {
                'qid': f'{FLOW}.q{n}', 'seq': n, 'session': session, 'prompt_id': prompt,
                'state': 'answered'})
        sup = self.lost_at(CHOICE, flow=FLOW)
        self.assertEqual(sup.state['restored_prompt']['qid'], f'{FLOW}.q3')
        sup.handle_prompt(dict(CHOICE))
        self.assertEqual(self.of_kind(sup, 'prompt-restored')[0]['qid'], f'{FLOW}.q3')

    @both_ways
    def test_the_same_prompt_again_is_restored_and_not_dropped(self, start):
        sup = self.lost_at(CHOICE, start)
        sup.spawn = lambda: None
        sup.proc = test_autopilot.FakeProc(rc=0)
        sup.attempt()  # it clears the prompts of the last process
        sup.handle_prompt(dict(CHOICE))
        [event] = self.of_kind(sup, 'prompt-restored')
        self.assertEqual((event['prompt_id'], event['old_prompt_id']),
                         (sup.state['waiting']['id'], 3))
        self.assertEqual(self.of_kind(sup, 'prompt-dropped'), [])
        self.assertNotIn('restored_prompt', sup.state)
        # the waiting event keeps the id of the prompt as its number
        self.assertEqual(self.of_kind(sup, 'waiting')[0]['seq'],
                         sup.state['waiting']['id'])
        sup.handle_prompt(dict(CHOICE))  # the next poll sees the same open prompt
        self.assertEqual(len(self.of_kind(sup, 'prompt-restored')), 1)
        self.assertIn('prompt-restored', watch.WAIT_QUIET)

    def test_another_prompt_drops_the_restored_one(self):
        for other in (dict(CHOICE, question='Pick a cache'),
                      dict(CHOICE, options=['SQLite', 'Files', 'Redis']),
                      {'kind': 'yesno', 'question': 'Pick a store'},
                      {'kind': 'text', 'prompt': 'Pick a store'}):
            with self.subTest(other=other):
                sup = self.lost_at(CHOICE)
                sup.handle_prompt(dict(other))
                [event] = self.of_kind(sup, 'prompt-dropped')
                self.assertEqual((event['prompt_id'], event['question']), (3, 'Pick a store'))
                self.assertEqual(self.of_kind(sup, 'prompt-restored'), [])
                self.assertNotIn('restored_prompt', sup.state)

    def test_a_draft_is_the_same_prompt_only_with_the_same_text(self):
        for text, kind in (('# Plan: cache\n', 'prompt-restored'),
                           ('# Plan: another\n', 'prompt-dropped')):
            with self.subTest(kind=kind):
                old, new = self.dir / 'old-draft.md', self.dir / 'new-draft.md'
                old.write_text('# Plan: cache\n', encoding='utf-8')
                new.write_text(text, encoding='utf-8')
                draft = {'kind': 'draft', 'question': 'Review the draft',
                         'actions': ['accept', 'revise', 'edited', 'reject']}
                sup = self.lost_at(dict(draft, draft_file=str(old), edited_file='a'), kind='plan')
                sup.handle_prompt(dict(draft, draft_file=str(new), edited_file='b'))
                self.assertEqual(len(self.of_kind(sup, kind)), 1)

    def test_the_findings_question_is_the_same_prompt_only_with_the_same_findings(self):
        ask = {'kind': 'question', 'question': patterns.REVIEW_APPLY_Q,
               'options': [patterns.REVIEW_ALL, patterns.REVIEW_NONE], 'free_text': True}
        one = {'n': 1, 'severity': 'MAJOR', 'text': 'Task 1 - no test step'}
        for found, kind in ((dict(one), 'prompt-restored'),
                            (dict(one, text='Task 2 - wrong path'), 'prompt-dropped')):
            with self.subTest(kind=kind):
                sup = self.lost_at(dict(ask, review={'step': 'apply', 'findings': [one]}),
                                   kind='plan')
                sup.state['review_findings'] = [found]
                sup.handle_prompt(dict(ask))
                self.assertEqual(len(self.of_kind(sup, kind)), 1)

    def test_a_reviewer_question_that_comes_again_counts_one_round(self):
        ask = {'kind': 'question', 'question': patterns.REVIEW_PICK_Q, 'free_text': True,
               'options': [patterns.REVIEW_EXTERNAL, patterns.REVIEW_SAME]}
        waiting = {**ask, 'id': 3, 'review': {'step': 'pick', 'round': 2}}
        sup = self.resumed(self.lost(status='waiting', waiting=waiting, review_rounds=2),
                           kind='plan')
        sup.proc = test_autopilot.FakeProc(rc=None)
        sup.handle_prompt(dict(ask))
        self.assertEqual(sup.state['waiting']['review']['round'], 2)
        self.assertEqual(sup.state['review_rounds'], 2)
        self.assertEqual(len(self.of_kind(sup, 'prompt-restored')), 1)

    def test_a_prompt_that_autopilot_answers_itself_keeps_the_restored_one(self):
        sup = self.lost_at(CHOICE, kind='plan')
        sup.handle_prompt({'kind': 'yesno', 'question': 'Continue with plan implementation?'})
        self.assertEqual(sup.state['restored_prompt']['prompt_id'], 3)

    def test_a_second_loss_before_the_prompt_keeps_the_first_prompt(self):
        sup = self.lost_at(CHOICE)
        sup.register()
        disk = common.read_json(self.folder(NEW) / 'state.json')
        common.write_json(self.folder(NEW) / 'state.json', dict(disk, pid=self.gone.pid))
        third = '20261206-120000-run-0003'
        self.write(third, restore_from=NEW)
        again = self.start(third)
        self.assertEqual(again.state['restored_prompt'], sup.state['restored_prompt'])
        self.assertIn('the open question', self.kept(again))

    def kept(self, sup):
        sup.report_restored()
        return sup.state['events'][-1]['kept']


    def test_a_broken_queue_does_not_stop_the_run(self):
        common.write_json(self.dir / 'flows' / FLOW / 'flow.json', {'flow': FLOW})
        sup = self.lost_at(CHOICE, flow=FLOW)
        for error in (KeyError('state'), common.LockTimeout('busy'), OSError('full')):
            with mock.patch.object(restore.questions, 'sweep', side_effect=error) as sweep:
                sup.settle_question()
            sweep.assert_called_once_with(FLOW)
        with mock.patch.object(restore.questions, 'sweep') as sweep:
            sup.handle_prompt(dict(CHOICE))  # the first prompt of the new runner
            sup.handle_prompt(dict(CHOICE, question='Pick a cache'))
        sweep.assert_called_once_with(FLOW)


class ExactResumeLost(RestoreCase):

    @both_ways
    def test_a_run_that_cannot_continue_at_its_step_says_why(self, start):
        sup = start(self.lost())
        why = 'cannot check out work in /repo/.ralphex/worktrees/work: in use'
        with mock.patch.object(sup, 'attempt', return_value=supervisor.ResumeBlocked(why)):
            sup.run()
        self.assertEqual((sup.state['status'], sup.state['last_error']), ('failed', why))
        self.assertEqual(self.decisions(sup)[-1]['text'], f'exact resume lost: {why}')


class NothingToRestore(RestoreCase):
    """A session that ended gives its next run no counters, no stop, no wait and no prompt."""

    ENDED = {'attempt': 4, 'restarts': [restart()] * 5, 'stop_after': True, 'limit': limit(),
             'stopped_after': 'Task 1/5', 'waiting': {**CHOICE, 'id': 3},
             'restored_prompt': {'key': CHOICE, 'prompt_id': 2, 'qid': None}}

    def assert_fresh(self, sup):
        self.assertIsNone(sup.restored)
        self.assertEqual((sup.state['attempt'], sup.state['restarts']), (0, []))
        for key in ('stop_after', 'stopped_after', 'limit', 'restored_prompt'):
            self.assertFalse(sup.state.get(key), key)

    @both_ways
    def test_an_ended_session_restores_nothing(self, start):
        for status in ('stopped', 'failed', 'done'):
            # also with a supervisor that still lives to wake the chat
            for pid in (self.gone.pid, os.getpid()):
                sup = start({**self.lost(status=status, **self.ENDED), 'pid': pid})
                with self.subTest(status=status, pid=pid):
                    self.assert_fresh(sup)

    @both_ways
    def test_a_session_stopped_after_a_task_runs_again(self, start):
        sup = start(self.lost(status='stopped', **self.ENDED))

        def attempt():
            sup.safe_point('Task 2/5')  # no queued stop: the runner goes on
            return 1 if sup.stop_requested else 0
        with mock.patch.object(sup, 'attempt', attempt), \
                mock.patch.object(sup, 'sleep_interruptible') as sleep:
            sup.run()
        sleep.assert_not_called()
        self.assertEqual(sup.state['status'], 'done')
        self.assertNotIn('restored', self.kinds(sup))

    @both_ways
    def test_a_session_failed_at_the_restart_limit_runs_again(self, start):
        sup = start(self.lost(status='failed', **self.ENDED))
        with self.steps(sup, codes=[1, 0]) as order:
            sup.run()
        self.assertEqual([what for what, _ in order], ['attempt', 'sleep', 'attempt'])
        self.assertEqual(sup.state['status'], 'done')
        self.assertEqual(len(sup.state['restarts']), 1)

    def test_a_live_old_supervisor_restores_nothing(self):
        sup = self.resumed({**self.lost(**self.ENDED), 'pid': os.getpid()})
        self.assert_fresh(sup)


class RecordedRunner(RestoreCase):
    """state.json names the runner as soon as it runs, so a resume can stop it after a kill."""

    def test_the_pid_is_saved_before_the_started_event_and_the_token_with_it(self):
        sup = self.same_folder({'status': 'starting', 'seq': 0, 'events': [],
                                'child_pid': 1, 'child_token': 'an earlier attempt'},
                               argv=[sys.executable, '-c', 'pass'])
        seen = []

        def crash_point(name):
            if name == 'proc.runner.started':
                seen.append(common.read_json(sup.sdir / 'state.json'))
                seen.append([e['kind'] for e in sup.state['events']])
        with mock.patch.object(common, 'crash_point', crash_point), \
                mock.patch.object(common, 'process_token', return_value='its start'):
            self.assertEqual(sup.attempt(), 0)
        for pipe in (sup.proc.stdin, sup.proc.stdout):
            pipe.close()
        saved, events_then = seen
        self.assertEqual((saved['child_pid'], saved['child_token']), (sup.proc.pid, None))
        self.assertNotIn('started', events_then)
        self.assertIn('started', self.kinds(sup))
        after = common.read_json(sup.sdir / 'state.json')
        self.assertEqual(after['child_pid'], sup.proc.pid)
        self.assertEqual(after['child_token'], 'its start')

    def test_the_resumed_session_is_no_key_of_the_next_resume(self):
        self.assertIn('restore_from', control.FIRST_START_KEYS)
        self.assertEqual(control.resume_extra({'kind': 'run', 'step': '1', 'restore_from': OLD}),
                         {'step': '1'})


if __name__ == '__main__':
    unittest.main()
