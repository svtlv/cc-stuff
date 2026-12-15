"""A supervisor that starts again for a lost session restores the state of the lost one. A
supervisor that stops for an account switch leaves that state behind."""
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
from autopilot_driver import common, sessions, supervisor, timing  # noqa: E402
from autopilot_driver.supervisor import limits, restore  # noqa: E402
import test_autopilot  # noqa: E402  (a module import: its test classes do not run twice)
from test_autopilot_guard import own_sleep  # noqa: E402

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


class RestoredLimit(RestoreCase):

    @both_ways
    def test_a_stop_in_the_inbox_starts_no_runner_and_keeps_an_answer(self, start):
        sup = start(self.lost())  # no wait: the first attempt would start the runner
        common.write_json(sup.sdir / 'inbox' / '1.json', {'stop': True})
        common.write_json(sup.sdir / 'inbox' / '2.json', {'send': 'y', 'prompt_id': 'p'})
        with mock.patch.object(sup, 'attempt') as attempt:
            sup.run()
        attempt.assert_not_called()
        self.assertEqual(sup.state['status'], 'stopped')
        # the answer stays, and the stop too: a second late supervisor finds it as well
        self.assertEqual(sorted(p.name for p in (sup.sdir / 'inbox').iterdir()),
                         ['1.json', '2.json'])


class RestoredPrompt(RestoreCase):

    def lost_at(self, prompt, start=None, **meta):
        waiting = {**prompt, 'id': 3, 'asked_at': 1.0, 'deadline': None, 'policy_key': 'runtime'}
        sup = (start or self.resumed)(self.lost(status='waiting', waiting=waiting), **meta)
        sup.proc = test_autopilot.FakeProc(rc=None)
        return sup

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


def record(claude='default', codex='default', login='unknown'):
    return {'claude_config_dir': claude, 'codex_home': codex, 'orca_profile': 'default',
            'account_id': login}


class Runner(test_autopilot.FakeProc):
    """A fake runner that works until kill_child; first() runs at the first look at it."""

    def __init__(self, first=None):
        super().__init__(rc=None)
        self.first = first

    def poll(self):
        first, self.first = self.first, None
        if first:
            first()
        return self.rc


class SwitchStop(RestoreCase):
    """The inbox message of an account switch: the runner stops, the session does not end."""

    SWITCH = {'switch': {'id': 'switch-1', 'parts': ['claude'], 'to': record('/b', login='bbb')}}

    def post(self, sup, name, message):
        common.write_json(sup.sdir / 'inbox' / f'{name}.json', message)

    def left(self, sup):
        return sorted(p.name for p in (sup.sdir / 'inbox').glob('*.json'))

    def run_it(self, sup, first=None, at_kill=None, code=-2):
        """sup.run() with one fake runner; how often it was stopped. No sleep is real."""
        kills = []

        def spawn():
            sup.proc = Runner(first)

        def kill_child():
            kills.append(sup.kind_at_kill)
            if sup.proc.rc is None:
                sup.proc.rc = code
                if at_kill:
                    at_kill()

        sup.kind_at_kill = None
        real_event = sup.event

        def event(kind, **data):
            sup.kind_at_kill = kind
            real_event(kind, **data)

        with mock.patch.object(sup, 'spawn', spawn), mock.patch.object(sup, 'event', event), \
                mock.patch.object(sup, 'kill_child', kill_child), \
                mock.patch.object(sup, 'check_wake') as self.wake, \
                mock.patch.object(supervisor.core, 'PROGRESS_S', 0), \
                own_sleep(supervisor.core, mock.Mock()):
            sup.run()
        return kills

    def assert_left(self, sup, status):
        """No end: the session reads as lost when the supervisor exits."""
        disk = common.read_json(sup.sdir / 'state.json')
        self.assertEqual(disk['status'], status)
        self.assertNotIn('ended', disk)
        self.assertEqual([k for k in self.kinds(sup) if k in sessions.ENDED], [])
        self.assertEqual(self.kinds(sup).count('switch'), 1)
        self.assertTrue(sessions.session_lost(dict(disk, pid=self.gone.pid, pid_token=None)))
        return disk

    def test_a_deadline_after_the_message_gives_no_answer(self):
        for switching, sent in ((True, False), (False, True)):  # the control: it answers
            with self.subTest(switching=switching):
                sup = self.same_folder(None)
                sup.proc = Runner()
                sup.handle_prompt(dict(CHOICE))
                sup.state['waiting'].update(deadline=1.0, remind_at=1.0)
                sup.switching = switching
                sup.check_deadline()
                self.assertIs(sup.proc.stdin.write.called, sent)
                self.assertIs('reminder' in self.kinds(sup), sent)
                self.assertEqual(self.left(sup), [])
                self.assertIs(sup.state['waiting'] is None, sent)

    def test_a_second_message_changes_nothing(self):
        sup = self.same_folder(None)

        def first():
            self.post(sup, '1', self.SWITCH)
            self.post(sup, '2', self.SWITCH)
        self.assertEqual(self.run_it(sup, first), ['switch'])
        self.assert_left(sup, 'running')


if __name__ == '__main__':
    unittest.main()
