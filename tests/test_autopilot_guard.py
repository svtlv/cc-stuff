"""The guard record of a session (guard.py) and the sessions that the watchdog may restart
(watchdog.decide). Nothing starts here: each session is a set of files in a temporary folder."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror and the watchdog are off in tests)
from autopilot_driver import common, control, guard, watchdog  # noqa: E402

T = 1_800_000_000.0  # the time of the check
GONE = 99_999_999  # no system gives a process this pid
FLOW = 'flow-1'
OLD, NEW, NEWER = '20270115-01-run-a', '20270115-02-run-b', '20270115-03-run-c'
LOST = {'status': 'running', 'pid': GONE, 'pid_token': 'its start'}
GIT_ID = ('-c', 'user.name=t', '-c', 'user.email=t@t')


class Killed(BaseException):
    """The in-process stand-in of a kill at a crash point: no except clause catches it."""


def own_sleep(module, sleep):
    """Replace time.sleep in this module only: subprocess calls time.sleep too."""
    return mock.patch.object(module, 'time', mock.Mock(wraps=time, sleep=sleep))


def git(cwd, *args):
    subprocess.run(['git', *GIT_ID, *args], cwd=cwd, check=True, capture_output=True)


def make_repo(path):
    """A repository on the branch `work`, which is no default branch."""
    git(path.parent, 'init', '-q', '-b', 'master', str(path))
    git(path, 'commit', '-q', '--allow-empty', '-m', 'init')
    git(path, 'checkout', '-q', '-b', 'work')
    return path


def temp_folder(case):
    """A temporary folder that goes at the end of the test or class; the current folder comes
    back first, because Windows cannot remove it."""
    tmp = tempfile.TemporaryDirectory()
    cleanup = case.addClassCleanup if isinstance(case, type) else case.addCleanup
    cleanup(tmp.cleanup)
    cleanup(os.chdir, os.getcwd())
    return Path(tmp.name).resolve()


def lock_by(path, pid, proc):
    """A lock file that the process pid holds."""
    common.write_json(path, {'pid': pid, 'proc': proc, 'started': 1.0})
    return path


class GuardCase(unittest.TestCase):
    """A state folder and a plan path for each test, and one repository, on the branch `work`, for
    the class."""

    @classmethod
    def setUpClass(cls):
        cls.shared = make_repo(temp_folder(cls) / 'repo')

    def setUp(self):
        self.dir = temp_folder(self)
        self.branch = f'catalog-{self.dir.name}'  # the branch that the runner makes for the plan
        self.plan = f'docs/plans/20261206-{self.branch}.md'
        self.repo = self.shared
        self.state = self.dir / 'state'
        patcher = mock.patch.dict(os.environ, {'AUTOPILOT_STATE_DIR': str(self.state)})
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop('AUTOPILOT_LOCK_STALE', None)  # patch.dict puts it back

    def folder(self, sid):
        return self.state / 'sessions' / sid

    def session(self, sid=OLD, age=3600, st=LOST, record=None, **meta):
        """A session of the plan self.plan, age seconds old: lost and guarded, unless st or record
        (the fields of its guard record, or False for none) say something else."""
        sdir = common.make_dirs(self.folder(sid) / 'inbox').parent
        common.write_json(sdir / 'state.json', dict(st))
        if record is not False:
            guard.write(sdir, {'follows_chat': False, 'branch': 'work', 'branches': ['work'],
                               'restarts': 0, 'mark': {}, **(record or {})})
        common.write_json(sdir / 'session.json', {
            'kind': 'run', 'target': self.plan, 'repo': str(self.repo),
            'argv': ['ralphex', self.plan], 'flow': FLOW, 'start_branch': 'work',
            'created': T - age, **meta})
        return sdir

    def flow(self, kind='complex', **info):
        common.write_json(self.state / 'flows' / FLOW / 'flow.json',
                          {'flow': FLOW, 'kind': kind, 'state': 'active', **info})

    def story(self, state='running', **fields):
        """The flow with one story, 1."""
        self.flow(steps={'1': {'title': 'Catalog', 'state': state, 'depends_on': [], **fields}})

    def decide(self, sid=OLD):
        everyone = watchdog.load_sessions()
        return watchdog.decide(everyone[sid], everyone, T)

    def assert_skip(self, reason, sid=OLD, work=False):
        self.assertEqual(self.decide(sid), (watchdog.SKIP, reason, work))


class RuleStop(GuardCase):
    """Rule 2: no unread stop request. Rule 4: the flow is not stopped."""

    def post(self, sdir, *messages):
        for n, msg in enumerate(messages):
            common.write_json(sdir / 'inbox' / f'{n}.json', msg)

    def test_an_unread_stop_request(self):
        for messages in ([{'stop': True}], [{'stop_after_task': True}],
                         [{'stop': True}, {'stop_after_task': False}]):
            with self.subTest(messages=messages):
                self.post(self.session(), *messages)
                self.assert_skip('its inbox holds a stop request')


class GuardRecord(GuardCase):
    META = {'kind': 'run', 'flow': FLOW, 'start_branch': 'work'}

    def meta(self, **more):
        return {**self.META, 'target': self.plan, 'repo': str(self.repo), **more}

    def test_no_error_leaves_the_session_start(self):
        with mock.patch.object(guard, 'write', side_effect=OSError('disk full')):
            guard.start(self.folder(OLD), self.meta())
        [line] = common.read_jsonl(self.folder(OLD) / 'decisions.jsonl')
        self.assertEqual((line['text'], line['reason']), ('no guard record', 'OSError: disk full'))
        with mock.patch.object(guard, 'load_flow', side_effect=ValueError('damaged')):
            guard.start(self.folder(OLD), self.meta())
        self.assertIsNone(guard.read(self.folder(OLD)))


class StopLock(GuardCase):
    """stop holds the move lock of the session, so the check and a stop never meet."""

    def test_the_command_gives_the_error(self):
        sdir, out = self.session(), io.StringIO()
        lock_by(sdir / guard.MOVE_LOCK, os.getpid(), common.own_token())
        args = types.SimpleNamespace(session=OLD, after_task=False, cancel=False, by='user',
                                     reason=None)
        with mock.patch.object(common, 'LOCK_WAIT_S', 0.1), contextlib.redirect_stdout(out), \
                self.assertRaises(SystemExit):
            control.cmd_stop(args)
        self.assertIn(f'moves session {OLD} now', json.loads(out.getvalue())['error'])


if __name__ == '__main__':
    unittest.main()
