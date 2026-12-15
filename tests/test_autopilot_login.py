"""A login that stopped working pauses the run: no restart, one question, and the same step again."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'autopilot/skills/autopilot/scripts'
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import temp_home  # noqa: E402,F401  (a fresh HOME before the driver)
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)
from autopilot_driver import (  # noqa: E402
    common, events, flows, loginwait, questions, supervisor, timing)
from autopilot_driver.supervisor import login  # noqa: E402
import test_autopilot  # noqa: E402  (a module import: its test classes do not run twice)

FLOW = 'flow-20261208-100000-abcd'
A, B, C = ('20261208-100000-run-000a', '20261208-100000-run-000b', '20261208-100000-run-000c')
# the message of 2026-12-08 as the runner wraps it
WRAPPED = ('--- task iteration 1 ---\n'
           '[26-12-08 10:00:00] Failed to authenticate: this login\n'
           '[26-12-08 10:00:00] reached its time limit and cannot\n'
           '[26-12-08 10:00:00] be renewed\n'
           '[26-12-08 10:00:01] error: claude exited with code 1\n')
LOGGED_OUT = {'code': 1, 'loggedIn': False, 'loginExpiresAt': None}
# a CLI that answers its login status from a file; the answer names an account, like the real one
FAKE_CLI = '''
import json, sys
from pathlib import Path
found = json.loads(Path({status!r}).read_text(encoding='utf-8'))
with open({calls!r}, 'a', encoding='utf-8') as handle:
    handle.write(json.dumps(sys.argv[1:]) + '\\n')
if sys.argv[1:] == ['auth', 'status', '--json']:
    print(json.dumps({{'loggedIn': found['loggedIn'], 'loginExpiresAt': found['loginExpiresAt'],
                      'email': 'person@example.invalid', 'name': 'Person Name',
                      'orgName': 'Secret Org'}}))
elif sys.argv[1:] == ['login', 'status']:
    sys.stderr.write('Logged in using ChatGPT as person@example.invalid\\n')
else:
    sys.exit(64)
sys.exit(found['code'])
'''


class Killed(Exception):
    """The supervisor dies in the middle of its pause."""


class Detection(unittest.TestCase):
    def tool(self, text, default='claude'):
        return loginwait.failed_tool([line for line in text.splitlines() if line], default)

    def test_only_a_changed_status_that_is_good_says_that_the_login_works(self):
        out, good = {'logged_in': False, 'expires': None}, {'logged_in': True, 'expires': 200.0}
        old = {'logged_in': True, 'expires': 50.0}
        for first, found, renewed in [
                (out, good, True), (old, good, True), (good, dict(good, expires=300.0), True),
                (good, good, False), (out, out, False), (good, out, False),
                (None, good, False), (out, None, False), (out, old, False)]:
            with self.subTest(first=first, found=found):
                self.assertEqual(loginwait.renewed(first, found, 100.0), renewed)


class LoginCase(unittest.TestCase):
    """A temporary state folder, fake CLIs and a pause that goes on one poll at a time."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve()
        for name in ('bin', 'repo', 'claude-home'):
            (self.dir / name).mkdir()
        self.calls_file = self.dir / 'calls.jsonl'
        for tool in ('claude', 'codex'):
            test_autopilot.python_tool(self.dir / 'bin' / tool, FAKE_CLI.format(
                status=str(self.dir / f'{tool}.json'), calls=str(self.calls_file)))
        self.status('claude', LOGGED_OUT)
        self.status('codex', LOGGED_OUT)
        env = {'AUTOPILOT_STATE_DIR': str(self.dir / 'state'), 'AUTOPILOT_BACKOFF': '0',
               'AUTOPILOT_WAKE': 'off',
               'PATH': str(self.dir / 'bin') + os.pathsep + os.environ.get('PATH', '')}
        self.notes, self.actions, self.ticks, self.attempts, self.script = [], [], 0, [], {}
        case = self

        def attempt(sup):
            sid = sup.sdir.name
            case.attempts.append(sid)
            sup.state['attempt'] += 1
            sup.state['status'] = 'running'
            text, code, section = case.script[sid].pop(0)
            sup.buf = text
            if section:
                sup.state.update(section=section[0], phase=section[1])
            return code

        for patch in (
                mock.patch.dict(os.environ, env),
                mock.patch.object(supervisor.Supervisor, 'attempt', attempt),
                mock.patch.object(login, 'time', types.SimpleNamespace(sleep=self.tick)),
                mock.patch.object(login, 'CHECK_S', 3600),  # no status check unless a test asks
                mock.patch.object(login, 'wake_mode', lambda: 'type'),
                mock.patch.object(login, 'notify', lambda *a: self.notes.append(a))):
            patch.start()
            self.addCleanup(patch.stop)
        common.write_json(common.flow_dir(FLOW) / 'flow.json', {'flow': FLOW, 'state': 'running'})
        self.record = {'claude_config_dir': str(self.dir / 'claude-home'),
                       'codex_home': 'default', 'orca_profile': 'default'}

    def status(self, tool, found):
        (self.dir / f'{tool}.json').write_text(json.dumps(found), encoding='utf-8')

    def tick(self, _seconds):
        self.ticks += 1
        if self.ticks > 40:
            raise AssertionError('the pause does not end')
        if self.actions:
            self.actions.pop(0)()

    def folder(self, sid):
        return self.dir / 'state/sessions' / sid

    def session(self, sid=A, attempts=((WRAPPED, 1, None), ('', 0, None)), state=None, **meta):
        """The supervisor of a session whose attempts print and exit as listed."""
        self.script[sid] = list(attempts)
        common.make_dirs(self.folder(sid) / 'inbox')
        common.write_json(self.folder(sid) / 'session.json', {
            'flow': FLOW, 'kind': 'run', 'target': 'p.md', 'repo': str(self.dir / 'repo'),
            'argv': ['ralphex', 'p.md'], 'executor': 'claude', 'policy': timing.load_policy(),
            'max_restarts': 0, 'account': self.record, **meta})
        common.write_json(self.folder(sid) / 'state.json',
                          state or {'status': 'starting', 'seq': 0, 'events': []})
        return self.supervisor(sid)

    def supervisor(self, sid):
        sup = supervisor.Supervisor(self.folder(sid))
        self.addCleanup(sup.log.close)
        return sup

    def send(self, sid, **message):
        common.atomic_write(self.folder(sid) / 'inbox/1.json', json.dumps(message))

    def asked(self):
        return flows.flow_questions(FLOW)

    def open_question(self):
        found, = [q for q in self.asked() if q['state'] == 'open']
        return found

    def answer(self):
        questions.answer(self.open_question()['qid'], text='done')

    def kinds(self, sup):
        return [e['kind'] for e in sup.state['events']]

    def event(self, sup, kind):
        found, = [e for e in sup.state['events'] if e['kind'] == kind]
        return found

    def saved(self, sid):
        return common.read_json(self.folder(sid) / 'state.json')


class Pause(LoginCase):
    def test_the_answer_of_the_user_resumes_the_run_and_no_restart_is_used(self):
        sup = self.session()  # max_restarts 0: one restart would end the run
        seen = []
        self.actions = [lambda: seen.append((self.saved(A), self.open_question())), self.answer]
        sup.run()
        (state, question), = seen
        self.assertEqual((state['status'], state['login']['tool'], state['login']['qid']),
                         ('restarting', 'claude', question['qid']))
        self.assertEqual(state['login']['first'], {'logged_in': False, 'expires': None})
        self.assertEqual((question['from'], question['recommend'], question['deadline']),
                         ('autopilot', None, None))
        self.assertIn('`claude auth login` with CLAUDE_CONFIG_DIR set to', question['question'])
        self.assertEqual(self.attempts, [A, A])
        self.assertEqual((sup.state['status'], sup.state['restarts']), ('done', []))
        self.assertNotIn('login', sup.state)
        self.assertEqual(self.kinds(sup), ['login', 'login-restored', 'done'])
        self.assertEqual(self.event(sup, 'login-restored')['how'], 'answer')
        self.assertEqual(self.asked()[0]['state'], 'answered')
        (title, text), = self.notes
        self.assertIn('claude auth login', text)
        self.assertIn(question['qid'], events.event_line(self.event(sup, 'login')))
        self.assertTrue(events.event_line(self.event(sup, 'login-restored')))

    def test_an_answer_that_cannot_be_read_is_no_status(self):
        meta = {'repo': str(self.dir / 'repo'), 'account': self.record}
        for result in ((None, ''), (0, 'no json'), (0, '{}'), (0, '[]')):
            with self.subTest(result=result), \
                    mock.patch.object(common, 'run_quiet', return_value=result):
                self.assertIsNone(loginwait.status('claude', meta))


class LostSupervisor(LoginCase):
    def setUp(self):
        super().setUp()
        # an exited process: its handle stays open here, so Windows does not use the pid again
        self.gone = subprocess.Popen([sys.executable, '-c', 'pass'])
        self.gone.wait()

    def kill_in_pause(self, **meta):
        """The state of a supervisor that died while its run was paused."""
        sup = self.session(attempts=[(WRAPPED, 1, None)], **meta)

        def die():
            raise Killed()

        self.actions = [die]
        with self.assertRaises(Killed):
            sup.run()
        state = dict(self.saved(A), pid=self.gone.pid)
        common.write_json(self.folder(A) / 'state.json', state)
        return state

    def restart(self, attempts=(('', 0, None),)):
        self.script[A] = list(attempts)
        return self.supervisor(A)

    def test_a_standalone_pause_asks_again(self):
        self.kill_in_pause(flow='flow-20261208-110000-none')
        sup = self.restart()
        self.assertNotIn('restored_prompt', sup.state)
        self.actions = [lambda: self.send(A, stop=True)]
        sup.run()
        self.assertEqual((sup.state['status'], sup.state['waiting'], self.attempts),
                         ('stopped', None, [A]))


if __name__ == '__main__':
    unittest.main()
