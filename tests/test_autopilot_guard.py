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
from autopilot_driver import (  # noqa: E402
    account, common, control, flowdone, flows, guard, hostenv, mirror, sessions, wake, watchdog)

T = 1_800_000_000.0  # the time of the check
GONE = 99_999_999  # no system gives a process this pid
FLOW = 'flow-1'
OLD, NEW, NEWER = '20270115-01-run-a', '20270115-02-run-b', '20270115-03-run-c'
LOST = {'status': 'running', 'pid': GONE, 'pid_token': 'its start'}
GIT_ID = ('-c', 'user.name=t', '-c', 'user.email=t@t')


# the variables that each kind of host gives to the commands of its chat
HOSTS = {'claude-code': {'CLAUDECODE': '1', 'CLAUDE_CODE_SESSION_ID': 'chat-1'},
         'codex': {'CODEX_THREAD_ID': 'chat-1', 'CODEX_SANDBOX_NETWORK_DISABLED': '1'},
         'unknown': {}}
HOST_VARS = sorted({name for values in HOSTS.values() for name in values})


@contextlib.contextmanager
def host_chat(name):
    """The environment of a chat in this host and in no other one."""
    with mock.patch.dict(os.environ):
        for var in (*HOST_VARS, *hostenv.host_vars_in()):
            os.environ.pop(var, None)
        os.environ.update(HOSTS[name])
        yield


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

    def own_repo(self):
        """A repository for a test that changes its branches."""
        self.repo = make_repo(self.dir / 'repo')
        return self.repo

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

    def assert_restart(self, sid=OLD, reason='its supervisor is lost'):
        self.assertEqual(self.decide(sid), (watchdog.RESTART, reason, True))

    def assert_skip(self, reason, sid=OLD, work=False):
        self.assertEqual(self.decide(sid), (watchdog.SKIP, reason, work))

    def assert_user(self, reason, sid=OLD):
        found = self.decide(sid)
        self.assertEqual((found.action, found.work), (watchdog.USER, False), found)
        self.assertIn(reason, found.reason)


class SkippedSessions(GuardCase):
    """What a check leaves alone before it looks at the rules."""

    def test_a_lost_guarded_session_gets_a_restart(self):
        self.session()
        self.assert_restart()

    def test_a_session_of_a_story_gets_a_restart(self):
        self.story()
        self.session(step='1')
        self.assert_restart()

    def test_an_old_session_with_no_guard_record_gets_none(self):
        self.session(record=False)
        self.assert_skip('it has no guard record')
        common.write_json(self.folder(OLD) / guard.GUARD_FILE, ['damaged'])
        self.assert_skip('it has no guard record')

    def test_a_session_that_ended_is_not_lost(self):
        for status in sessions.ENDED:
            with self.subTest(status=status):
                self.session(st=dict(LOST, status=status))
                self.assert_skip(f'it is {status}')

    def test_a_live_session_is_work(self):
        self.session(st=dict(LOST, pid=os.getpid(), pid_token=common.own_token()))
        self.assert_skip('it is live', work=True)

    def test_a_session_that_starts_now_is_not_lost(self):
        self.session(age=watchdog.START_GRACE_S - 1)
        self.assert_skip('it starts now', work=True)
        self.session(age=watchdog.START_GRACE_S)
        self.assert_restart()

    def test_a_session_that_no_supervisor_registered_is_not_lost(self):
        self.session(st={'status': 'starting'})
        self.assert_skip('no supervisor registered it')

    def test_a_live_stop_or_resume_holds_the_session(self):
        for name in ('move.lock', 'ops/resume.lock'):
            with self.subTest(lock=name):
                sdir = self.session()
                path = lock_by(sdir / name, os.getpid(), common.own_token())
                self.assert_skip(f'another command holds its {path.name}', work=True)
                path.unlink()
                self.assert_restart()

    def test_the_lock_of_a_dead_process_or_of_this_thread_does_not_count(self):
        sdir = self.session()
        lock_by(sdir / 'ops' / 'resume.lock', GONE, 'its start')
        with common.file_lock(sdir / guard.MOVE_LOCK):
            self.assert_restart()

    def test_a_folder_with_no_session_json_is_no_session(self):
        common.make_dirs(self.folder(OLD))
        self.assertEqual(watchdog.load_sessions(), {})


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

    def test_another_message_is_no_stop_request(self):
        sdir = self.session()
        self.post(sdir, {'stop_after_task': True}, {'stop_after_task': False}, {'send': '1'}, [])
        self.assert_restart()

    def test_a_stopped_flow(self):
        self.session()
        for state in flows.STOP_STATES:
            with self.subTest(state=state):
                self.flow(state=state)
                self.assert_skip(f'its flow is {state}')


class RuleFinished(GuardCase):
    """Rule 5: the flow is not finished. Rule 6: the story has not ended."""

    def test_a_complex_flow_with_its_pull_request_and_no_work_left(self):
        self.session()
        self.flow(epic={'pr': 'https://x/1'}, steps={'1': {'state': 'done'},
                                                     '2': {'state': 'failed'},
                                                     '3': {'state': 'blocked'}})
        self.assert_skip('its flow is finished')

    def test_a_draft_pull_request_with_work_left_is_not_the_end(self):
        self.session()
        for state in (*flowdone.WORK_LEFT, None):
            with self.subTest(state=state):
                self.flow(epic={'pr': 'https://x/1'}, steps={'1': {'state': 'done'},
                                                             '2': {'state': state}})
                self.assert_restart()

    def test_a_complex_flow_with_no_pull_request(self):
        self.session()
        self.flow(epic={'branch': 'epic/x'}, steps={'1': {'state': 'done'}})
        self.assert_restart()

    def test_a_simple_flow_ends_with_its_publish_record(self):
        self.session()
        self.flow(kind='simple')
        self.assert_restart()
        self.flow(kind='simple', publish={'pr': 'https://x/1'})
        self.assert_skip('its flow is finished')

    def test_a_story_that_ended_or_merges(self):
        self.session(step='1')
        for state in ('done', 'failed', 'blocked', 'merging'):
            with self.subTest(state=state):
                self.story(state)
                self.assert_skip(f'its story 1 is {state}')

    def test_a_story_that_its_flow_does_not_have(self):
        self.session(step='7')
        self.story()
        self.assert_skip('its flow has no story 7')


class RuleNewest(GuardCase):
    """Rule 3: no session resumes it. Rule 7: it is the newest one of its work."""

    def test_a_session_that_a_newer_one_resumes(self):
        self.session()
        for st in (LOST, {'status': 'failed'}, {'status': 'done'}):
            with self.subTest(st=st):
                self.session(NEW, age=1800, st=st, restore_from=OLD)
                self.assert_skip(f'{NEW} resumes it')

    def test_a_story_that_was_queued_again(self):
        self.session(step='1', age=3600)
        self.story('planning', history=[{'to': 'queued', 't': T - 3000},
                                        {'to': 'planning', 't': T - 2900}])
        self.assert_skip('its story 1 was queued again later')
        self.session(NEW, step='1', age=2000)
        self.assert_restart(NEW)

    def test_the_newest_session_of_a_story_and_kind(self):
        self.story()
        self.session(step='1')
        self.session(NEW, age=1800, step='1', target='docs/plans/other.md')
        self.assert_skip(f'{NEW} is newer')
        self.assert_restart(NEW)

    def test_a_session_of_other_work_does_not_count(self):
        self.story()
        self.session(step='Story 1')
        for name, meta in {'flow': {'flow': 'flow-2', 'step': '1'}, 'story': {'step': '2'},
                           'no story': {}, 'kind': {'step': '1', 'kind': 'plan'}}.items():
            with self.subTest(other=name):
                self.session(NEW, age=1800, **meta)
                self.assert_restart()

    def test_with_no_story_the_target_counts_too(self):
        self.flow()  # a real flow: a session of another flow is other work
        self.session()
        self.session(NEW, age=1800, target='docs/plans/other.md')
        self.assert_restart()
        self.assert_restart(NEW)
        self.session(NEWER, age=900)
        self.assert_skip(f'{NEWER} is newer')
        self.session(NEWER, age=900, flow='flow-2')
        self.assert_restart()
        self.session(NEWER, age=900, kind='plan')
        self.assert_restart()

    def test_a_run_replaces_the_planning_before_it(self):
        for step in ({'step': '1'}, {}):
            with self.subTest(**step):
                self.story()
                self.session(kind='plan', target='Add a catalog', **step)
                self.session(NEW, age=1800, **step)
                self.assert_skip(f'{NEW} is newer')
                self.assert_restart(NEW)


class RuleFolder(GuardCase):
    """Rules 8 and 9: the folder and its branches. A failure needs the user."""

    def test_the_folder_is_gone(self):
        self.session(repo=str(self.dir / 'nowhere'))
        self.assert_user('nowhere is gone')
        self.session(repo=None)
        self.assert_user('is gone')

    def test_a_branch_that_a_check_saw_is_gone(self):
        self.session(record={'branches': ['work', self.branch]})
        self.assert_user(f'its branch {self.branch} is gone')

    def test_the_folder_is_on_another_branch(self):
        self.session(record={'branch': 'feature', 'branches': []})
        self.assert_user(f'is on work, not on feature or {self.branch}')
        self.session(kind='plan', record={'branch': 'feature', 'branches': []})
        self.assert_user('is on work, not on feature')

    def test_the_plan_branch_is_right_for_a_run_only(self):
        git(self.own_repo(), 'checkout', '-q', '-b', self.branch)
        self.session()
        self.assert_restart()
        self.session(kind='plan')
        self.assert_user(f'is on {self.branch}, not on work')

    def test_a_detached_head(self):
        git(self.own_repo(), 'checkout', '-q', '--detach')
        self.session()
        self.assert_user('is on no branch, not on work')
        self.session(record={'branch': None, 'branches': []})
        self.assert_restart()

    def test_a_folder_that_git_cannot_read(self):
        self.session(repo=str(common.make_dirs(self.dir / 'plain')), record={'branches': []})
        self.assert_user('Git cannot read its folder')

    def test_a_worktree_run_does_not_need_the_branch_of_the_source_checkout(self):
        worktree = self.own_repo() / '.ralphex' / 'worktrees' / self.branch
        git(self.repo, 'worktree', 'add', '-q', '-b', self.branch, str(worktree))
        git(self.repo, 'checkout', '-q', '-b', 'other')
        self.session(argv=['ralphex', '--worktree', self.plan],
                     record={'branches': ['work', self.branch]})
        self.assert_restart()
        git(worktree, 'checkout', '-q', '-b', 'topic')
        self.assert_user(f'is on topic, not on work or {self.branch}')
        git(self.repo, 'worktree', 'remove', '--force', str(worktree))
        self.assert_user('is on other')  # no worktree: the session folder counts

    def test_the_rules_before_it_come_first(self):
        self.session(repo=str(self.dir / 'nowhere'), step='1')
        self.story('done')  # the clean-up of a merged story removes its folder
        self.assert_skip('its story 1 is done')


class OpenResume(GuardCase):
    """A resume that a kill left open: the check finishes it."""

    def setUp(self):
        super().setUp()
        for name in ('check_resume', 'check_work', 'stop_orphan_runner'):
            patcher = mock.patch.object(control, name, return_value=None)
            patcher.start()
            self.addCleanup(patcher.stop)

    def launch(self, st, **meta):
        """launch_reserved that makes only the files of the new session."""
        def start(sid, kind, target, cli_args, max_restarts, flow=None, extra=None):
            self.reserved = sid
            self.session(sid, age=1800, st=st, **{**(extra or {}), **meta})
            return sessions.launched(sid)
        return mock.patch.object(sessions, 'launch_reserved', side_effect=start)

    def resume(self, st=LOST, kill_at=None):
        """AP resume OLD in this process; kill_at: the crash point that stops it."""
        def crash(name):
            if name == kill_at:
                raise Killed(name)
        sdir = self.folder(OLD)
        with self.launch(st), mock.patch.object(common, 'crash_point', crash):
            if not kill_at:
                return control.resume_session(sdir, common.read_json(sdir / 'session.json'))
            with self.assertRaises(Killed):
                control.resume_session(sdir, common.read_json(sdir / 'session.json'))

    def unfinished(self):
        return f'its resume as {self.reserved} is not finished'

    def test_a_kill_after_the_launch(self):
        for step in ({'step': '1'}, {}):
            for point in ('resume.launch.done', 'resume.rebind.done', 'resume.record-step.before'):
                with self.subTest(point=point, **step):
                    self.state = self.dir / f'{point}-{len(step)}'  # a new state folder
                    with mock.patch.dict(os.environ, {'AUTOPILOT_STATE_DIR': str(self.state)}):
                        self.story()
                        self.session(cli_args=[], **step)
                        self.resume(kill_at=point)
                        self.assert_restart(reason=self.unfinished())
                        self.assert_restart(self.reserved)  # it is lost too, and the newest one
                        self.session(NEWER, age=900, restore_from=self.reserved, **step)
                        self.assert_restart(reason=self.unfinished())  # a resume of the resume
                        self.resume()
                        self.assert_skip('it is stopped')

    def test_the_old_session_that_the_resume_marked_as_stopped(self):
        self.story()
        self.session(step='1')
        self.resume(dict(LOST, pid=os.getpid(), pid_token=common.own_token()),
                    'resume.record-step.before')
        st = common.read_json(self.folder(OLD) / 'state.json')
        self.assertEqual((st['status'], st['last_error']),
                         ('stopped', f'resumed as {self.reserved}'))
        self.assert_restart(reason=self.unfinished())
        self.assert_skip('it is live', self.reserved, work=True)

    def test_a_kill_before_the_launch(self):
        self.session()
        self.resume(kill_at='resume.launch.before')
        found = self.decide()
        self.assertEqual(found.action, watchdog.RESTART)
        self.assertRegex(found.reason, 'its resume as .* is not finished')

    def test_a_session_that_the_user_stopped_or_that_failed_stays(self):
        self.session()
        self.resume(kill_at='resume.rebind.done')
        for status, error in (('stopped', 'stopped by user'), ('failed', 'no more tries'),
                              ('stopped', f'resumed as {NEW}')):
            with self.subTest(error=error):
                common.write_json(self.folder(OLD) / 'state.json',
                                  dict(LOST, status=status, last_error=error))
                self.assert_skip(f'it is {status}')

    def test_another_newer_session_still_counts(self):
        self.session()
        self.resume(kill_at='resume.launch.done')
        self.session(NEWER, age=900)
        self.assert_skip(f'{NEWER} is newer')

    def test_a_stop_and_the_other_rules_still_count(self):
        sdir = self.session()
        self.resume(kill_at='resume.launch.done')
        common.write_json(sdir / 'inbox' / '1.json', {'stop': True})
        self.assert_skip('its inbox holds a stop request')

    def test_a_damaged_journal_is_no_exception(self):
        sdir = self.session()
        for record in ([], {'data': []}, {'data': {'session': 7}}):
            with self.subTest(record=record):
                common.write_json(sdir / 'ops' / 'resume.json', record)
                self.assert_restart()


class OutsideAFlow(GuardCase):
    """Each start with no flow has a flow id of its own, and that flow has no flow.json."""

    def test_a_newer_run_of_the_same_plan_replaces_the_lost_one(self):
        self.session(flow='flow-a')
        self.session(NEW, age=60, st={'status': 'done'}, flow='flow-b')
        self.assert_skip(f'{NEW} is newer')

    def test_other_work_replaces_nothing(self):
        self.session(flow='flow-a')
        for name, meta in (('target', {'target': 'docs/plans/other.md'}), ('kind', {'kind': 'plan'}),
                           ('folder', {'repo': str(self.dir)})):
            with self.subTest(name):
                self.session(NEW, age=60, st={'status': 'done'}, flow='flow-b', **meta)
                self.assert_restart()

    def test_a_flow_with_a_record_keeps_its_own_sessions(self):
        self.flow()
        self.session()
        self.session(NEW, age=60, st={'status': 'done'}, flow='flow-b')
        self.assert_restart()

    def test_a_damaged_start_time_of_one_session_harms_no_other_one(self):
        self.session(flow='flow-a')
        self.session(NEW, st={'status': 'done'}, flow='flow-b', created='damaged')
        self.assert_restart()


class GuardRecord(GuardCase):
    META = {'kind': 'run', 'flow': FLOW, 'start_branch': 'work'}

    def meta(self, **more):
        return {**self.META, 'target': self.plan, 'repo': str(self.repo), **more}

    def test_a_first_record(self):
        sdir = self.folder(OLD)
        guard.start(sdir, self.meta())
        self.assertEqual(guard.read(sdir), {'follows_chat': False, 'branch': 'work',
                                            'branches': [], 'restarts': 0, 'mark': {}})

    def test_a_resumed_session_copies_the_count_and_the_mark(self):
        mark = {'done': 3, 'phases': ['review']}
        self.session(record={'restarts': 2, 'mark': mark, 'branch': 'feature',
                             'branches': ['feature'], 'follows_chat': True})
        guard.start(self.folder(NEW), self.meta(restore_from=OLD))
        self.assertEqual(guard.read(self.folder(NEW)),
                         {'follows_chat': False, 'branch': 'work', 'branches': [],
                          'restarts': 2, 'mark': mark})

    def test_a_source_with_no_record_gives_a_new_count(self):
        self.session(record=False)
        guard.start(self.folder(NEW), self.meta(restore_from=OLD))
        found = guard.read(self.folder(NEW))
        self.assertEqual((found['restarts'], found['mark']), (0, {}))

    def test_it_follows_the_chat_only_under_the_account_of_the_chat(self):
        chat = account.current({})
        other = account.current({'CLAUDE_CONFIG_DIR': str(self.dir / 'other')})
        for mine, recorded, expected in ((chat, chat, True), (other, chat, False),
                                         (chat, None, False), (None, None, False)):
            with self.subTest(mine=mine, recorded=recorded):
                self.flow(chat_account=recorded)
                record = guard.new_record(self.folder(OLD), self.meta(account=mine))
                self.assertIs(record['follows_chat'], expected)

    def test_no_error_leaves_the_session_start(self):
        with mock.patch.object(guard, 'write', side_effect=OSError('disk full')):
            guard.start(self.folder(OLD), self.meta())
        [line] = common.read_jsonl(self.folder(OLD) / 'decisions.jsonl')
        self.assertEqual((line['text'], line['reason']), ('no guard record', 'OSError: disk full'))
        with mock.patch.object(guard, 'load_flow', side_effect=ValueError('damaged')):
            guard.start(self.folder(OLD), self.meta())
        self.assertIsNone(guard.read(self.folder(OLD)))

    def test_a_check_guards_a_live_session_and_adds_its_branch(self):
        sdir = self.folder(OLD)
        record = guard.keep(sdir, self.meta(start_branch='master'))
        self.assertEqual((record['branch'], record['branches']), ('master', ['work']))
        self.assertEqual(guard.read(sdir), record)
        with mock.patch.object(guard, 'write') as write:
            self.assertEqual(guard.keep(sdir, self.meta()), record)
            write.assert_not_called()  # nothing changed
            with mock.patch.object(guard, 'current_branch', side_effect=[self.branch, '', None]):
                kept = [guard.keep(sdir, self.meta())['branches'] for _ in range(3)]
        self.assertEqual(kept, [['work', self.branch], ['work'], ['work']])
        self.assertEqual(write.call_count, 1)

    def test_a_check_keeps_the_count(self):
        sdir = self.session(record={'restarts': 2, 'mark': {'done': 1}, 'branches': []})
        record = guard.keep(sdir, self.meta())
        self.assertEqual((record['restarts'], record['mark'], record['branches']),
                         (2, {'done': 1}, ['work']))

    def test_the_mirror_holds_the_record(self):
        self.assertIsNotNone(mirror._locate(self.folder(OLD) / guard.GUARD_FILE))
        self.assertIsNone(mirror._locate(self.folder(OLD) / guard.MOVE_LOCK))

    def test_the_newest_session_of_a_chain(self):
        self.session()
        self.assertEqual(guard.newest(OLD), OLD)
        self.session('b-resumed-first', age=1800, restore_from=OLD)
        self.session('a-resumed-later', age=900, restore_from=OLD)
        self.session('c-resumes-the-first', age=600, restore_from='b-resumed-first')
        self.session('other', age=1)
        self.assertEqual(guard.newest(OLD), 'c-resumes-the-first')
        self.assertEqual(guard.newest('a-resumed-later'), 'a-resumed-later')
        self.assertEqual(guard.newest('unknown'), 'unknown')

    def test_a_damaged_chain_ends(self):
        metas = {'a': {'restore_from': 'b'}, 'b': {'restore_from': 'a'}}
        self.assertEqual(guard.chain('a', metas), {'a', 'b'})


class SessionStart(GuardCase):
    """launch_session writes the guard record and the owner of a resumed session."""

    CHAT, TAB = 'chat-2', {'kind': 'tmux', 'handle': '%2'}

    def setUp(self):
        super().setUp()
        usable = {'execution': {'usable': True}, 'code_review': {'tool': None, 'usable': True},
                  'codex_executor': {'usable': True}}
        job = types.SimpleNamespace(pid=4242, method='popen')
        for name, value in (('require_tools', sys.executable), ('review_capability', usable),
                            ('runner_has_plan_review', True), ('launch_supervisor', job),
                            ('host_session_id', self.CHAT), ('own_tab', self.TAB)):
            patcher = mock.patch.object(sessions, name, return_value=value)
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)
        none = {'AUTOPILOT_CONFIG': str(self.dir / 'none'), 'RALPHEX_CONFIG_DIR': str(self.dir)}
        patcher = mock.patch.dict(os.environ, none)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.chdir(self.repo)

    def start(self, flow=FLOW, **extra):
        """(session.json, guard.json) of a new plan session."""
        sid = sessions.start_session('plan', 'Add a catalog', [], 1, flow, extra=extra,
                                     report=False)['session']
        return common.read_json(self.folder(sid) / 'session.json'), guard.read(self.folder(sid))

    def source(self, **meta):
        """The lost session that start(restore_from=OLD) resumes."""
        return self.session(kind='plan', target='Add a catalog', argv=[sys.executable], **meta)

    def no_chat(self):
        self.host_session_id.return_value = self.own_tab.return_value = None

    def test_a_new_session_has_a_guard_record(self):
        meta, record = self.start()
        self.assertEqual(record, {'follows_chat': False, 'branch': 'work', 'branches': [],
                                  'restarts': 0, 'mark': {}})
        self.assertEqual((meta['owner'], meta['tab']), (self.CHAT, self.TAB))

    def test_a_session_of_each_host_has_the_same_guard_record(self):
        self.host_session_id.side_effect = wake.host_session_id
        records = {}
        for name, owner in (('claude-code', 'chat-1'), ('codex', 'chat-1'), ('unknown', None)):
            with self.subTest(host=name), host_chat(name):
                meta, records[name] = self.start(flow=f'flow-{name}')
                self.assertEqual(meta['owner'], owner)
        self.assertEqual(records['codex'], records['claude-code'])
        self.assertEqual(records['unknown'], records['claude-code'])

    def test_a_session_under_the_account_of_the_chat_follows_it(self):
        self.flow(kind='simple', chat_account=account.current())
        self.assertTrue(self.start()[1]['follows_chat'])

    def test_a_resumed_session_copies_the_count_and_the_mark(self):
        self.source(record={'restarts': 2, 'mark': {'phases': ['x']}})
        meta, record = self.start(restore_from=OLD)
        self.assertEqual(meta['restore_from'], OLD)
        self.assertEqual((record['restarts'], record['mark']), (2, {'phases': ['x']}))

    def test_the_record_comes_before_session_json(self):
        real, there = guard.start, []

        def start(sdir, meta):
            there.append((sdir / 'session.json').exists())
            real(sdir, meta)
        with mock.patch.object(guard, 'start', start):
            self.start()
        self.assertEqual(there, [False])  # a kill between the two leaves no session

    def test_a_record_that_cannot_be_written_does_not_fail_the_start(self):
        with mock.patch.object(guard, 'write', side_effect=OSError('disk full')):
            meta, record = self.start()
        self.assertIsNone(record)
        self.assertEqual(meta['kind'], 'plan')
        self.launch_supervisor.assert_called_once()

    def test_a_resume_with_no_chat_keeps_the_owner_and_tab_of_its_source(self):
        self.no_chat()
        self.source(owner='chat-1', tab={'kind': 'tmux', 'handle': '%1'})
        meta, _ = self.start(restore_from=OLD)
        self.assertEqual((meta['owner'], meta['tab']),
                         ('chat-1', {'kind': 'tmux', 'handle': '%1'}))

    def test_a_plain_terminal_is_not_the_tab_of_a_chat(self):
        self.host_session_id.return_value = None
        self.source(owner='chat-1')
        meta, _ = self.start(restore_from=OLD)
        self.assertEqual((meta['owner'], meta['tab']), ('chat-1', None))

    def test_a_resume_by_a_chat_belongs_to_that_chat(self):
        self.source(owner='chat-1', tab={'kind': 'tmux', 'handle': '%1'})
        meta, _ = self.start(restore_from=OLD)
        self.assertEqual((meta['owner'], meta['tab']), (self.CHAT, self.TAB))

    def test_the_owner_of_the_flow_comes_first(self):
        self.no_chat()
        self.flow(kind='simple', owner='chat-3', tab={'kind': 'tmux', 'handle': '%3'})
        self.source(owner='chat-1', tab={'kind': 'tmux', 'handle': '%1'})
        meta, _ = self.start(restore_from=OLD)
        self.assertEqual((meta['owner'], meta['tab']),
                         ('chat-3', {'kind': 'tmux', 'handle': '%3'}))

    def test_a_new_session_with_no_chat_has_no_owner(self):
        self.no_chat()
        meta, _ = self.start()
        self.assertEqual((meta['owner'], meta['tab']), (None, None))


class StopLock(GuardCase):
    """stop holds the move lock of the session, so the check and a stop never meet."""

    def test_a_check_skips_a_session_in_a_stop(self):
        sdir, seen = self.session(), []

        def end(folder, why):
            owner = common.lock_owner(folder / guard.MOVE_LOCK)
            # the check is another process: this thread must not know that it holds the lock
            with mock.patch.object(common, 'held_locks', return_value=[]):
                seen.append((owner[1], self.decide()))
        with mock.patch.object(control, 'end_lost', end):
            self.assertEqual(control.stop_session(sdir)['status'], 'stopped')
        self.assertEqual(seen, [(os.getpid(), (
            watchdog.SKIP, 'another command holds its move.lock', True))])
        self.assertFalse((sdir / guard.MOVE_LOCK).exists())

    def test_a_stopped_session_gets_no_restart(self):
        control.stop_session(self.session())
        self.assert_skip('it is stopped')

    def test_the_lock_of_a_dead_process_does_not_stop_a_stop(self):
        sdir = self.session()
        common.write_json(sdir / guard.MOVE_LOCK, {'pid': GONE, 'proc': 'its start',
                                                   'started': common.now() - 0.1})
        with mock.patch.object(common, 'LOCK_WAIT_S', 2):
            self.assertEqual(control.stop_session(sdir)['status'], 'stopped')

    def test_a_live_restart_delays_the_stop(self):
        sdir = self.session()
        lock_by(sdir / guard.MOVE_LOCK, os.getpid(), common.own_token())
        with mock.patch.object(common, 'LOCK_WAIT_S', 0.1), \
                self.assertRaisesRegex(flows.FlowError, f'moves session {OLD} now'):
            control.stop_session(sdir)
        self.assertEqual(common.read_json(sdir / 'state.json'), LOST)  # nothing changed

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
