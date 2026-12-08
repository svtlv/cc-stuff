"""A login that stopped working pauses the run: no restart, one question, and the same step again."""
import contextlib
import io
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
    cli, common, control, events, flows, loginwait, questions, supervisor, timing)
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
CODEX_ERROR = ('ERROR: codex: Your access token could not be refreshed. Please log out and sign '
               'in again.\n')
SECRETS = ('person@example.invalid', 'Person Name', 'Secret Org')
LOGGED_OUT = {'code': 1, 'loggedIn': False, 'loginExpiresAt': None}
LOGGED_IN = {'code': 0, 'loggedIn': True, 'loginExpiresAt': '2099-01-01T00:00:00.000Z'}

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

    def test_the_wrapped_message_matches(self):
        lines = [common.clean_line(line) for line in WRAPPED.splitlines()]
        self.assertEqual(loginwait.failed_tool(lines, 'claude'), 'claude')

    def test_the_wording_of_each_cli(self):
        for text, tool in [
                ('API Error: 401 · Please run /login', 'claude'),
                ('OAuth token has expired. Please obtain a new token', 'claude'),
                (CODEX_ERROR, 'codex'),
                ('401 Provided authentication token is expired', 'codex'),
                ('Please run `codex login` to continue', 'codex'),
                ('ERROR: claude execution: Not logged in', 'claude'),
                ('ERROR: codex: not logged in', 'codex'),
                ('Please run claude auth login', 'claude'),
                ('Invalid API key - Please run /login', 'claude'),
                ('Not logged in \u00b7 Please run /login', 'claude')]:
            with self.subTest(text=text):
                self.assertEqual(self.tool(text, default='codex' if tool == 'claude' else 'claude'),
                                 tool)

    def test_wording_with_no_name_is_of_the_tool_that_runs(self):
        for text in ('Not logged in', 'Failed to authenticate. API Error: 401 {"type":"error"}',
                     '[26-12-08 10:00:00] Failed to authenticate: API Error: 403'):
            text = common.clean_line(text)
            for tool in ('claude', 'codex'):
                with self.subTest(text=text, tool=tool):
                    self.assertEqual(self.tool(text, default=tool), tool)

    def test_the_output_of_a_task_is_no_login_error(self):
        for text in ('test_the_user_is_not_logged_in ... FAILED',
                     'assert response == "authentication failed"',
                     'the docs say: run claude auth login first',
                     'HTTP 401 unauthorized',
                     'invalid api key',
                     "AssertionError: 'Failed to authenticate: wrong password' != 'ok'",
                     'Failed to authenticate: bad password',
                     '- Please run /login to continue (README.md)',
                     'Not logged in users get a 302',
                     WRAPPED + 'next line\n' * loginwait.LAST_LINES):
            with self.subTest(text=text[:40]):
                self.assertIsNone(self.tool(text))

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

    def test_a_status_that_gets_good_resumes_the_run_and_cancels_the_question(self):
        sup = self.session()
        self.actions = [lambda: self.status('claude', LOGGED_IN)]
        with mock.patch.object(login, 'CHECK_S', 0):
            sup.run()
        self.assertEqual((sup.state['status'], self.attempts), ('done', [A, A]))
        self.assertEqual(self.event(sup, 'login-restored')['how'], 'status')
        self.assertEqual(self.asked()[0]['state'], 'cancelled')

    def test_a_status_that_is_good_at_the_start_resumes_nothing(self):
        self.status('claude', LOGGED_IN)
        sup = self.session()
        self.actions = [lambda: None] * 5 + [lambda: self.send(A, stop=True)]
        with mock.patch.object(login, 'CHECK_S', 0):
            sup.run()
        self.assertEqual((sup.state['status'], self.attempts), ('stopped', [A]))
        self.assertNotIn('login-restored', self.kinds(sup))
        self.assertEqual(self.asked()[0]['state'], 'cancelled')
        calls = self.calls_file.read_text(encoding='utf-8').splitlines()
        self.assertGreater(len(calls), 3)
        self.assertEqual({tuple(json.loads(c)) for c in calls}, {('auth', 'status', '--json')})

    def test_two_sessions_share_one_question(self):
        first, second = self.session(A), self.session(B)
        seen = []

        def start_second():
            second.run()
            seen.append(('after the second', self.open_question()['qid']))

        def check_both():
            seen.append(('both', len(self.asked()), self.saved(A)['login']['qid'],
                         self.saved(B)['login']['qid']))
            self.send(B, stop=True)

        self.actions = [start_second, check_both, self.answer]
        first.run()
        qid = self.asked()[0]['qid']
        self.assertEqual(seen, [('both', 1, qid, qid), ('after the second', qid)])
        self.assertEqual((first.state['status'], second.state['status']), ('done', 'stopped'))
        self.assertEqual(self.attempts, [A, B, A])

    def test_another_account_has_its_own_question(self):
        other = dict(self.record, claude_config_dir='default')
        first, second = self.session(A), self.session(B, account=other)
        self.actions = [second.run, lambda: self.send(B, stop=True), lambda: None]
        self.actions.append(lambda: questions.answer(self.asked()[0]['qid'], text='done'))
        first.run()
        self.assertEqual(len(self.asked()), 2)
        self.assertEqual([q['state'] for q in self.asked()], ['answered', 'cancelled'])

    def test_a_question_that_is_cancelled_comes_again(self):
        sup = self.session()
        self.actions = [lambda: questions.cancel(FLOW, 'by hand'), lambda: None, self.answer]
        sup.run()
        self.assertEqual([q['state'] for q in self.asked()], ['cancelled', 'answered'])
        self.assertEqual(sup.state['status'], 'done')

    def test_a_standalone_session_shows_its_own_untimed_prompt(self):
        sup = self.session(flow='flow-20261208-110000-none')
        seen = []

        def answer():
            seen.append(self.saved(A))
            with contextlib.redirect_stdout(io.StringIO()):
                cli.main(['answer', A, '--text', 'done'])

        self.actions = [answer]
        with mock.patch.object(sup, 'send') as to_runner:
            sup.run()
        to_runner.assert_not_called()  # no runner waits for this answer
        state, = seen
        self.assertEqual(state['status'], 'waiting')
        self.assertEqual((state['waiting']['login'], state['waiting']['deadline']), ('claude', None))
        self.assertIn('claude auth login', state['waiting']['prompt'])
        self.assertEqual((sup.state['status'], sup.state['waiting'], self.attempts),
                         ('done', None, [A, A]))
        self.assertEqual(sup.state['restarts'], [])
        self.assertEqual(self.asked(), [])
        self.assertIn('prompt', events.event_line(self.event(sup, 'login')))

    def test_a_codex_executor_waits_for_the_codex_login(self):
        sup = self.session(attempts=[(CODEX_ERROR, 1, ('codex iteration 1', 'external review')),
                                     ('', 0, None)], executor='codex')
        self.actions = [lambda: self.status('codex', {'code': 0, 'loggedIn': True,
                                                     'loginExpiresAt': None})]
        with mock.patch.object(login, 'CHECK_S', 0):
            sup.run()
        self.assertEqual((sup.state['status'], sup.state.get('skip_external')), ('done', None))
        self.assertEqual(self.event(sup, 'login')['tool'], 'codex')
        self.assertIn('`codex login`', self.event(sup, 'login')['command'])

    def test_a_codex_login_error_in_the_external_review_skips_the_review(self):
        for sid, text in zip((A, B, C), (CODEX_ERROR, 'ERROR: codex: not logged in\n',
                                         'Not logged in\n')):
            with self.subTest(text=text):
                sup = self.session(sid, [(text, 1, ('codex iteration 1', 'external review')),
                                         ('', 0, None)], max_restarts=5)
                sup.run()
                self.assertEqual((sup.state['status'], sup.state['skip_external']), ('done', True))
                self.assertEqual([r['category'] for r in sup.state['restarts']],
                                 ['review-skipped'])
                self.assertNotIn('login', self.kinds(sup))

    def test_a_claude_login_error_in_the_external_review_skips_nothing(self):
        section = ('claude evaluating codex findings', 'external review')
        for sid, text in ((A, WRAPPED), (B, 'Not logged in\n')):
            with self.subTest(text=text[:20]):
                sup = self.session(sid, [(text, 1, section), ('', 0, None)])
                self.actions = [self.answer]
                sup.run()
                self.assertEqual((sup.state['status'], sup.state.get('skip_external')),
                                 ('done', None))
                self.assertEqual(self.event(sup, 'login')['tool'], 'claude')

    def test_no_output_names_the_account(self):
        sup = self.session()
        self.actions = [lambda: self.status('claude', LOGGED_IN)]
        with mock.patch.object(login, 'CHECK_S', 0):
            sup.run()
        self.status('codex', {'code': 0, 'loggedIn': True, 'loginExpiresAt': None})
        meta = {'repo': str(self.dir / 'repo'), 'account': self.record}
        found = [loginwait.status(tool, meta) for tool in ('claude', 'codex')]
        self.assertEqual([sorted(f) for f in found], [['expires', 'logged_in']] * 2)
        written = [p.read_text(encoding='utf-8', errors='replace')
                   for p in (self.dir / 'state').rglob('*') if p.is_file()]
        lines = [events.event_line(e) or '' for e in sup.state['events']]
        everything = '\n'.join(written + lines + [str(n) for n in self.notes] + [str(found)])
        self.assertIn('claude auth login', everything)
        for secret in SECRETS:
            self.assertNotIn(secret, everything)

    def test_no_program_of_the_repository_checks_the_login(self):
        meta = {'repo': str(self.dir), 'account': self.record}  # the fake CLIs are inside it
        # no other folder: the lookup must not go on to a real program
        with mock.patch.dict(os.environ, {'PATH': str(self.dir / 'bin')}):
            self.assertIsNone(loginwait.status('claude', meta))
        self.assertFalse(self.calls_file.exists())

    def test_the_status_check_runs_under_the_account_of_the_session(self):
        record = dict(self.record, codex_home=str(self.dir / 'codex-home'))
        meta = {'repo': str(self.dir / 'repo'), 'account': record}
        seen = []

        def run(argv, **kw):
            seen.append((kw['env']['CLAUDE_CONFIG_DIR'], kw['env']['CODEX_HOME']))
            return 0, '{"loggedIn": true, "loginExpiresAt": null}'

        with mock.patch.object(common, 'run_quiet', run):
            for tool in ('claude', 'codex'):
                loginwait.status(tool, meta)
        self.assertEqual(seen, [(record['claude_config_dir'], record['codex_home'])] * 2)

    def test_an_answer_that_cannot_be_read_is_no_status(self):
        meta = {'repo': str(self.dir / 'repo'), 'account': self.record}
        for result in ((None, ''), (0, 'no json'), (0, '{}'), (0, '[]')):
            with self.subTest(result=result), \
                    mock.patch.object(common, 'run_quiet', return_value=result):
                self.assertIsNone(loginwait.status('claude', meta))

    def test_a_first_status_that_comes_late_is_the_one_to_compare_with(self):
        found = [None, {'logged_in': False, 'expires': None},
                 {'logged_in': True, 'expires': None}]
        sup = self.session()
        with mock.patch.object(loginwait, 'status', lambda tool, meta: found.pop(0)), \
                mock.patch.object(login, 'CHECK_S', 0):
            sup.run()
        self.assertEqual((sup.state['status'], self.attempts, found), ('done', [A, A], []))

    def test_a_run_that_cannot_go_on_leaves_the_pause_with_no_runner(self):
        sup = self.session()
        lost = []
        self.actions = [lambda: lost.append(True)]
        with mock.patch.object(sup, 'check_loss', lambda force=False: bool(lost)):
            sup.run()
        self.assertEqual((self.attempts, self.asked()[0]['state']), ([A], 'cancelled'))
        self.assertNotIn('login', sup.state)

    def test_a_question_that_cannot_be_added_gives_the_own_prompt(self):
        sup = self.session()
        seen = []

        def stop():
            seen.append(self.saved(A))
            self.send(A, stop=True)

        self.actions = [stop]
        with mock.patch.object(questions, 'add', side_effect=ValueError('no room')):
            sup.run()
        state, = seen
        self.assertEqual((state['status'], state['waiting']['login']), ('waiting', 'claude'))
        self.assertIn('no room', self.event(sup, 'error')['line'])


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

    def test_the_pause_goes_on_with_its_first_status(self):
        before = self.kill_in_pause()
        sup = self.restart()
        self.assertEqual(sup.state['login'], before['login'])
        self.actions = [lambda: None, lambda: self.status('claude', LOGGED_IN)]
        with mock.patch.object(login, 'CHECK_S', 0):
            sup.run()
        self.assertEqual((sup.state['status'], self.attempts), ('done', [A, A]))
        self.assertEqual(self.event(sup, 'login-restored')['how'], 'status')
        self.assertEqual(len(self.asked()), 1)

    def test_a_login_that_was_renewed_while_it_was_gone_resumes_the_run(self):
        self.kill_in_pause()
        self.status('claude', LOGGED_IN)
        sup = self.restart()
        with mock.patch.object(login, 'CHECK_S', 0):
            sup.run()
        self.assertEqual(self.attempts, [A, A])

    def test_an_answer_that_came_while_it_was_gone_resumes_the_run(self):
        self.kill_in_pause()
        self.answer()
        sup = self.restart()
        sup.run()
        self.assertEqual((sup.state['status'], self.attempts, len(self.asked())),
                         ('done', [A, A], 1))

    def test_a_standalone_pause_asks_again(self):
        self.kill_in_pause(flow='flow-20261208-110000-none')
        sup = self.restart()
        self.assertNotIn('restored_prompt', sup.state)
        self.actions = [lambda: self.send(A, stop=True)]
        sup.run()
        self.assertEqual((sup.state['status'], sup.state['waiting'], self.attempts),
                         ('stopped', None, [A]))

    def test_a_stop_of_the_lost_session_cancels_the_question(self):
        self.kill_in_pause()
        control.stop_session(self.folder(A))
        self.assertEqual((self.saved(A)['status'], self.asked()[0]['state']),
                         ('stopped', 'cancelled'))

    def test_a_resume_on_another_account_does_not_wait(self):
        self.kill_in_pause()
        other = dict(self.record, claude_config_dir='default')
        sup = self.session(C, attempts=[('', 0, None)], account=other, restore_from=A)
        self.assertNotIn('login', sup.state)
        sup.run()
        self.assertEqual(self.attempts, [A, C])
        self.assertEqual(self.asked()[0]['state'], 'cancelled')

    def test_a_lost_session_keeps_its_question_open(self):
        qid = self.kill_in_pause()['login']['qid']
        loginwait.release(FLOW, qid, B, 'the login works again')
        self.assertEqual(self.open_question()['qid'], qid)
        loginwait.release(FLOW, qid, A, 'its run is stopped')
        self.assertEqual(self.asked()[0]['state'], 'cancelled')


class AccountSwitch(LoginCase):
    def test_a_switch_ends_the_pause_with_no_runner(self):
        other = dict(self.record, claude_config_dir='default')
        sup = self.session()

        def switch():  # the login works again at the same moment: only the switch counts
            self.status('claude', LOGGED_IN)
            self.send(A, switch={'id': 'sw-1', 'parts': ['claude'], 'to': other})

        self.actions = [switch]
        with mock.patch.object(login, 'CHECK_S', 0):
            sup.run()
        self.assertTrue(sup.switching)
        self.assertEqual(self.attempts, [A])
        self.assertNotIn('login-restored', self.kinds(sup))
        self.assertIn('switch', self.kinds(sup))
        self.assertNotIn(sup.state['status'], ('done', 'failed', 'stopped'))
        self.assertNotIn('login', self.saved(A))
        self.assertEqual(self.asked()[0]['state'], 'cancelled')


if __name__ == '__main__':
    unittest.main()
