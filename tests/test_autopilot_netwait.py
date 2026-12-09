"""A lost network: the run waits, spends no restart and goes on at the same step."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'autopilot/skills/autopilot/scripts'
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)
from autopilot_driver import common, events, netwait, supervisor, timing  # noqa: E402
from autopilot_driver.supervisor import network, restore  # noqa: E402

A, B = '20261209-100000-run-000a', '20261209-100000-run-000b'
CLOCK = 2_000_000_000.0
MIN, HOUR = 60, 3600
# the end of a run on 2026-12-07, as the runner printed it (the URL is shorter)
CUT_OFF = ("--- task iteration 1 ---\n"
           "[26-12-07 18:30:03]   Wait for the full test suite\n"
           "[26-12-07 20:23:19] API Error: Can't reach the API server — check your\n"
           "[26-12-07 20:23:19] internet or DNS (ENOTFOUND)\n"
           '[WARN] notification failed for telegram notifications destination: Post "https://x"\n'
           "error: runner: task phase: claude execution: claude exited with error: command wait: "
           "exit status 1\n")
CODEX_ERROR = ('ERROR: stream disconnected before completion: error sending request for url '
               '(https://chatgpt.com/backend-api/codex/responses)')
EXIT = 'error: runner: task phase: claude execution: claude exited with error: exit status 1'
KILLED = '[26-12-07 10:00:00] ERROR: claude execution: signal: killed\n'


def clean(text):
    return [line for line in map(common.clean_line, text.splitlines()) if line]


class Detection(unittest.TestCase):
    def tool(self, *lines):
        return netwait.failed_tool(clean('\n'.join(lines)))

    def test_the_real_output_of_a_lost_network_matches(self):
        self.assertEqual(self.tool(CUT_OFF), 'claude')

    def test_the_wording_of_each_cli(self):
        for text, tool in [
                ("API Error: Can't reach the API server (ENOTFOUND)", 'claude'),
                ("API Error: Can’t reach the API server", 'claude'),
                ("Can't reach the API server — check your internet or DNS (EAI_AGAIN)", 'claude'),
                ('API Error: Unable to connect to API. Check your internet connection', 'claude'),
                ('ERROR: API Error: Connection refused — a firewall or proxy may be blocking it '
                 '(ECONNREFUSED)', 'claude'),
                (CODEX_ERROR, 'codex'),
                (CODEX_ERROR + ': client error (Connect): dns error', 'codex'),
                ('stderr: ' + CODEX_ERROR, 'codex'),
                ('ERROR: stream disconnected before completion: error sending request', 'codex')]:
            for after in ([], [EXIT], ["run 'claude --help' for more information", EXIT]):
                with self.subTest(text=text, after=after):
                    self.assertEqual(self.tool('some work', text, *after), tool)

    def test_a_wrapped_error_matches(self):
        for text in (CODEX_ERROR, 'API Error: Connection refused — a firewall or proxy may be '
                                  'blocking it (ECONNREFUSED)'):
            for width in (2, 3, 5):
                words = text.split()
                lines = [' '.join(words[i:i + width]) for i in range(0, len(words), width)]
                with self.subTest(lines=lines):
                    self.assertTrue(self.tool(*(f'[26-12-07 20:23:19] {line}' for line in lines),
                                              EXIT))

    def test_the_text_of_a_model_is_no_network_error(self):
        for lines in (
                ["The log says: API Error: Can't reach the API server (ENOTFOUND)"],
                ["- API Error: Can't reach the API server (ENOTFOUND)"],
                ["`API Error: Can't reach the API server (ENOTFOUND)`"],
                ["Can't reach the API server"],
                ['Unable to connect to API. Check your internet connection'],
                ["API Error: Can't reach the API server is the text to match."],
                ['Connection refused'],
                ["AssertionError: 'Unable to connect to API. Check your internet connection'"],
                ['stream disconnected before completion: error sending request'],
                ['dial tcp: lookup example.invalid: no such host'],
                ['requests.exceptions.ConnectionError: ENOTFOUND']):
            with self.subTest(lines=lines):
                self.assertIsNone(self.tool(*lines, EXIT))

    def test_an_error_that_the_cli_got_over_is_no_network_error(self):
        self.assertIsNone(self.tool(
            "[26-12-07 19:58:12] API Error: Can't reach the API server — check your",
            '[26-12-07 19:58:12] internet or DNS (ENOTFOUND)',
            '[26-12-07 20:37:16] The background run of the suite stopped at its 1-hour',
            KILLED))

    def test_only_the_last_lines_count(self):
        # each line after the error is one of the runner: only the distance counts
        for count, tool in ((netwait.LAST_LINES - 1, 'claude'), (netwait.LAST_LINES, None)):
            with self.subTest(count=count):
                self.assertEqual(self.tool("API Error: Can't reach the API server",
                                           *['[WARN] notification failed'] * count), tool)

    def test_a_certificate_or_proxy_login_error_is_no_network_error(self):
        for lines in (
                ['API Error: Unable to connect to API: SSL certificate has expired'],
                ['API Error: Unable to connect to API. Check your internet connection '
                 '(SELF_SIGNED_CERT_IN_CHAIN)'],
                ['API Error: Unable to connect to API. Check your internet connection '
                 '(UNABLE_TO_VERIFY_LEAF_SIGNATURE)'],
                [CODEX_ERROR + ': invalid peer certificate: UnknownIssuer'],
                [CODEX_ERROR, 'error: proxy authentication required'],
                [CODEX_ERROR + ': tunnel error: 407 Proxy Authentication Required']):
            with self.subTest(lines=lines):
                self.assertIsNone(self.tool(*lines, EXIT))
        # a notification of the runner says nothing about the CLI
        self.assertEqual(self.tool("API Error: Can't reach the API server",
                                   '[WARN] notification failed: x509: certificate', EXIT), 'claude')


class Check(unittest.TestCase):
    """The network check. Its only connections go to this machine."""

    def setUp(self):
        self.proxies, self.bypassed = {}, set()
        for patch in (mock.patch.dict(os.environ),
                      mock.patch.object(netwait.urllib.request, 'getproxies',
                                        lambda: dict(self.proxies)),
                      mock.patch.object(netwait.urllib.request, 'proxy_bypass',
                                        lambda host: host in self.bypassed)):
            patch.start()
            self.addCleanup(patch.stop)
        for name in ('AUTOPILOT_NET_CHECK', 'ANTHROPIC_BASE_URL', 'OPENAI_BASE_URL'):
            os.environ.pop(name, None)

    def where(self, tool):
        return netwait.target(netwait.api_url(tool))

    def test_the_fence_of_the_tests_opens_no_connection(self):
        with mock.patch.object(netwait, 'connects', side_effect=AssertionError('a connection')):
            for value, online in (('on', True), ('off', False)):
                os.environ['AUTOPILOT_NET_CHECK'] = value
                self.assertIs(netwait.online('https://example.invalid'), online)

    def test_with_no_value_the_real_check_runs(self):
        for found in (True, False):
            with mock.patch.object(netwait, 'connects', return_value=found) as connects:
                self.assertIs(netwait.online('https://example.invalid/pull/1'), found)
            connects.assert_called_once_with('example.invalid', 443)

    def test_the_api_host_then_the_base_url_then_the_proxy(self):
        self.assertEqual(self.where('claude'), ('api.anthropic.com', 443))
        self.assertEqual(self.where('codex'), ('api.openai.com', 443))
        os.environ.update(ANTHROPIC_BASE_URL='https://gateway.invalid:8443/v1',
                          OPENAI_BASE_URL='http://gateway.invalid')
        self.assertEqual(self.where('claude'), ('gateway.invalid', 8443))
        self.assertEqual(self.where('codex'), ('gateway.invalid', 80))
        self.proxies = {'https': 'http://user:secret@proxy.invalid:3128',
                        'http': 'plain.invalid:8080'}
        self.assertEqual(self.where('claude'), ('proxy.invalid', 3128))
        self.assertEqual(self.where('codex'), ('plain.invalid', 8080))

    def test_a_value_that_names_no_host_does_not_count(self):
        os.environ['ANTHROPIC_BASE_URL'] = 'https://gateway.invalid:port'
        self.assertEqual(self.where('claude'), ('api.anthropic.com', 443))
        self.proxies = {'https': 'http://proxy.invalid:port'}
        self.assertEqual(self.where('claude'), ('api.anthropic.com', 443))
        self.assertIs(netwait.online('https://'), False)

    def test_a_host_that_needs_no_proxy_gets_none(self):
        self.proxies = {'all': 'socks5://proxy.invalid'}
        self.assertEqual(self.where('claude'), ('proxy.invalid', 1080))
        self.bypassed = {'api.anthropic.com'}
        self.assertEqual(self.where('claude'), ('api.anthropic.com', 443))
        os.environ['OPENAI_BASE_URL'] = 'http://localhost:4000'
        self.assertEqual(self.where('codex'), ('localhost', 4000))

    def test_one_connection_with_no_data(self):
        server = socket.create_server(('127.0.0.1', 0))
        self.addCleanup(server.close)
        server.settimeout(20)
        got = []

        def serve():
            client, _ = server.accept()
            with client:
                client.settimeout(20)
                got.append(client.recv(100))

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        self.assertTrue(netwait.online(f'http://127.0.0.1:{server.getsockname()[1]}'))
        thread.join(20)
        self.assertEqual(got, [b''])

    def test_a_connection_that_fails_or_hangs_is_no_network(self):
        with mock.patch.object(netwait.socket, 'create_connection', side_effect=OSError):
            self.assertFalse(netwait.connects('example.invalid', 443))
        release = threading.Event()
        self.addCleanup(release.set)

        def hang(*_args):
            release.wait(20)
            raise OSError

        with mock.patch.object(netwait.socket, 'create_connection', hang), \
                mock.patch.object(netwait, 'CHECK_S', 0.05):
            self.assertFalse(netwait.connects('example.invalid', 443))


class WaitCase(unittest.TestCase):
    """A supervisor with scripted attempts, a fake clock and a fake network check."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve()
        self.clock = CLOCK
        self.online = []       # the next results of the check; then the last one again
        self.checked = []      # the URL of each check
        self.sleeps = []       # each pause
        self.machine = {}      # number of a pause: how much longer it took
        self.attempts = []     # (clock, argv) of each attempt
        self.script = []       # (output, exit code, action) of the next attempts
        self.end = 2000        # no pause after this number: the wait does not end
        for patch in (
                mock.patch.dict(os.environ, {'AUTOPILOT_STATE_DIR': str(self.dir / 'state'),
                                             'AUTOPILOT_BACKOFF': '0', 'AUTOPILOT_WAKE': 'off'}),
                mock.patch.object(network, 'now', lambda: self.clock),
                mock.patch.object(netwait, 'online', self.check),
                mock.patch.object(supervisor.Supervisor, 'attempt',
                                  lambda sup: self.attempt(sup))):
            patch.start()
            self.addCleanup(patch.stop)
        # an exited process: its handle stays open here, so Windows does not use the pid again
        self.gone = subprocess.Popen([sys.executable, '-c', 'pass'])
        self.gone.wait()

    def check(self, url):
        self.checked.append(url)
        return self.online.pop(0) if len(self.online) > 1 else self.online[0]

    def sleep(self, delay):
        self.sleeps.append(delay)
        if len(self.sleeps) > self.end:
            raise AssertionError('the wait does not end')
        self.clock += delay + self.machine.get(len(self.sleeps), 0)
        return True

    def attempt(self, sup):
        self.attempts.append((self.clock, list(sup.meta['argv'])))
        sup.state['attempt'] += 1
        sup.state['status'] = 'running'
        text, code, action = self.script.pop(0) if self.script else ('', 0, None)
        sup.buf = text
        if action:
            action(sup)
        return code

    def folder(self, sid):
        return self.dir / 'state/sessions' / sid

    def session(self, *script, sid=A, state=None, fake_sleep=True, **meta):
        """The supervisor of a session whose attempts print and exit as listed; then one is done."""
        self.script = [entry if isinstance(entry, tuple) else (entry, 1, None) for entry in script]
        common.make_dirs(self.folder(sid) / 'inbox')
        common.write_json(self.folder(sid) / 'session.json', {
            'kind': 'run', 'target': 'p.md', 'repo': str(self.dir), 'argv': ['ralphex', 'p.md'],
            'executor': 'claude', 'policy': timing.load_policy(), 'max_restarts': 0, **meta})
        common.write_json(self.folder(sid) / 'state.json',
                          state or {'status': 'starting', 'seq': 0, 'events': []})
        sup = supervisor.Supervisor(self.folder(sid))
        self.addCleanup(sup.log.close)
        if fake_sleep:
            sup.sleep_interruptible = self.sleep
        return sup

    def send(self, **message):
        common.atomic_write(self.folder(A) / 'inbox/1.json', json.dumps(message))

    def kinds(self, sup):
        return [e['kind'] for e in sup.state['events']]

    def event(self, sup, kind):
        found, = [e for e in sup.state['events'] if e['kind'] == kind]
        return found

    def saved(self):
        return common.read_json(self.folder(A) / 'state.json')


class Wait(WaitCase):
    def test_network_errors_spend_no_restart_and_the_same_step_goes_on(self):
        self.online = [True]
        sup = self.session(*[CUT_OFF] * 4)  # max_restarts 0: one restart would end the run
        sup.run()
        self.assertEqual((sup.state['status'], sup.state['restarts']), ('done', []))
        self.assertEqual([argv for _, argv in self.attempts], [['ralphex', 'p.md']] * 5)
        self.assertEqual(self.kinds(sup), ['network', 'network-restored', 'done'])
        self.assertNotIn('network', sup.state)
        self.assertEqual(set(self.checked), {'https://api.anthropic.com'})

    def test_the_runner_starts_when_the_check_passes(self):
        self.online = [False] * 7 + [True]
        sup = self.session(CUT_OFF)
        sup.run()
        self.assertEqual(self.sleeps, [30, 60, 120, 240, 300, 300, 300, 300])
        self.assertEqual([at - CLOCK for at, _ in self.attempts], [0, sum(self.sleeps)])
        self.assertEqual(self.event(sup, 'network-restored')['minutes'],
                         round(sum(self.sleeps) / 60))

    def test_the_wait_record_is_saved(self):
        seen = []
        self.online = [True]
        sup = self.session(CUT_OFF, (CUT_OFF, 1, lambda sup: seen.append(self.saved())))
        sup.run()
        state, = seen
        self.assertEqual((state['status'], state['network']['since'], state['network']['tool']),
                         ('restarting', CLOCK, 'claude'))
        self.assertEqual(state['network']['started'], CLOCK + 30)

    def test_the_pauses_go_on_when_the_check_passes_and_the_cli_still_fails(self):
        self.online = [True]
        sup = self.session(*[CUT_OFF] * 6)
        sup.run()
        self.assertEqual(self.sleeps, [30, 60, 120, 240, 300, 300])

    def test_a_wrong_check_does_not_hold_the_run(self):
        self.online = [False]
        sup = self.session(CUT_OFF, CUT_OFF)
        sup.run()
        self.assertEqual(sup.state['status'], 'done')
        times = [at for at, _ in self.attempts]
        for earlier, later in zip(times, times[1:]):
            self.assertGreaterEqual(later - earlier, 30 * MIN)
            self.assertLess(later - earlier, 36 * MIN)

    def test_after_24_hours_the_run_failed(self):
        self.online = [False]
        sup = self.session(*[CUT_OFF] * 100)
        sup.run()
        self.assertEqual((sup.state['status'], sup.state['restarts']), ('failed', []))
        failed = self.event(sup, 'failed')
        self.assertEqual((failed['category'], failed['reason']),
                         ('network', 'no network for 24 hours'))
        self.assertEqual(self.kinds(sup), ['network', 'failed'])
        self.assertGreaterEqual(self.clock - CLOCK, 24 * HOUR)
        self.assertLess(self.clock - CLOCK, 24 * HOUR + 6 * MIN)
        self.assertIn('Run failed (network)', events.event_line(failed))

    def test_after_24_hours_the_run_failed_also_when_the_check_passes(self):
        self.online = [True]

        def work(sup):
            self.clock += HOUR

        sup = self.session(*[(CUT_OFF, 1, work)] * 100)
        sup.run()
        self.assertEqual(sup.state['status'], 'failed')
        self.assertEqual(self.event(sup, 'failed')['category'], 'network')
        self.assertLess(len(self.attempts), 30)

    def test_a_limit_wait_between_two_losses_is_no_part_of_the_24_hours(self):
        self.online = [True]

        def wait_for_a_limit(sup):
            sup.event('limit', tool='claude', wait_s=25 * HOUR)
            self.clock += 25 * HOUR  # no task, no commit and no new section in this time

        sup = self.session(CUT_OFF, (CUT_OFF, 1, wait_for_a_limit))
        sup.run()
        self.assertEqual(sup.state['status'], 'done')
        self.assertEqual(self.kinds(sup), ['network', 'network-restored', 'limit', 'network',
                                           'network-restored', 'done'])

    def test_a_sleep_of_the_machine_does_not_count(self):
        self.online = [False] * 6 + [True]
        self.machine = {4: 60 * HOUR}
        sup = self.session(CUT_OFF)
        sup.run()
        self.assertEqual(sup.state['status'], 'done')
        self.assertEqual(self.sleeps, [30, 60, 120, 240, 30, 60, 120])  # short pauses again
        self.assertEqual(len(self.attempts), 2)  # no try because of the sleep alone

    def test_the_error_of_the_session_is_fixed_text(self):
        self.online = [False]
        with mock.patch.object(network, 'LONGEST_WAIT_S', 60):
            sup = self.session(CUT_OFF + 'error: secret of person@example.invalid\n')
            sup.run()
        self.assertEqual(sup.state['last_error'],
                         'the claude CLI cannot reach its API: the network is off or blocked')
        for name in ('state.json', 'events.jsonl', 'decisions.jsonl'):
            self.assertNotIn('example.invalid',
                             (self.folder(A) / name).read_text(encoding='utf-8'))

    def test_a_codex_error_checks_the_codex_api_and_skips_no_review(self):
        self.online = [True]
        text = 'codex: no such file\n' + CODEX_ERROR + '\n' + EXIT + '\n'
        sup = self.session((text, 1, lambda sup: sup.state.update(
            section='codex iteration 1', phase='external review')))
        sup.run()
        self.assertEqual(self.checked, ['https://api.openai.com'])
        self.assertNotIn('skip_external', sup.state)
        self.assertEqual(self.event(sup, 'network')['tool'], 'codex')

    def test_a_network_error_does_not_count_for_the_same_error_three_times(self):
        self.online = [True]
        sup = self.session(KILLED, CUT_OFF, CUT_OFF, KILLED, max_restarts=5)
        sup.run()
        self.assertEqual(sup.state['status'], 'done')
        self.assertEqual([r['category'] for r in sup.state['restarts']], ['transient'] * 2)

    def test_every_other_error_keeps_its_rules(self):
        model = "The log says: API Error: Can't reach the API server (ENOTFOUND)\n" + KILLED
        certificate = ('API Error: Unable to connect to API: SSL certificate has expired\n' + EXIT)
        login = ('API Error: 401 · Please run /login\n' + CUT_OFF)
        for text, category in ((KILLED, 'transient'), (model, 'transient'),
                               (certificate, 'transient'),
                               ('error: unknown flag: --x\n', 'fatal'), (login, 'login')):
            with self.subTest(text=text[:50]):
                sup = self.session()
                sup.buf = text
                self.assertEqual(sup.classify()[0], category)

    def test_an_unknown_error_spends_its_restarts(self):
        self.online = [True]
        sup = self.session(*[KILLED] * 9, max_restarts=2)
        sup.run()
        self.assertEqual((sup.state['status'], len(self.attempts)), ('failed', 3))
        self.assertEqual(self.checked, [])


class RealRunner(WaitCase):
    """The wait with a real attempt: the output reader, the classification and a second start."""

    def test_the_output_of_a_real_runner_starts_the_wait_and_the_next_start_ends_it(self):
        self.online = [True]
        mark, runner = self.dir / 'ran', self.dir / 'runner.py'
        runner.write_text(
            'import sys\nfrom pathlib import Path\n'
            f'mark = Path({str(mark)!r})\n'
            'if not mark.exists():\n'
            '    mark.touch()\n'
            f'    sys.stdout.buffer.write({CUT_OFF!r}.encode())\n'
            '    sys.exit(1)\n', encoding='utf-8')
        mock.patch.stopall()
        for patch in (
                mock.patch.dict(os.environ, {'AUTOPILOT_STATE_DIR': str(self.dir / 'state'),
                                             'AUTOPILOT_WAKE': 'off'}),
                mock.patch.object(netwait, 'online', self.check)):
            patch.start()
            self.addCleanup(patch.stop)
        sup = self.session(argv=[sys.executable, str(runner)])
        self.addCleanup(sup.remove_runner_folder)
        sup.run()
        self.assertEqual((sup.state['status'], sup.state['restarts'], sup.state['attempt']),
                         ('done', [], 2))
        self.assertEqual([k for k in self.kinds(sup) if k.startswith('network')],
                         ['network', 'network-restored'])


class End(WaitCase):
    """What ends the wait, and what does not."""

    def test_a_stop_ends_the_wait_and_starts_no_runner(self):
        self.online = [True]
        sup = self.session((CUT_OFF, 1, lambda sup: self.send(stop=True)), fake_sleep=False)
        sup.run()
        self.assertEqual((sup.state['status'], len(self.attempts)), ('stopped', 1))
        self.assertEqual(self.kinds(sup), ['network', 'stopped'])
        self.assertEqual(self.checked, [])

    def test_a_switch_of_the_account_keeps_the_wait_for_the_next_supervisor(self):
        self.online = [True]
        other = {'claude_config_dir': str(self.dir / 'b'), 'codex_home': 'default',
                 'orca_profile': 'default'}
        switch = {'id': 'sw-1', 'parts': ['claude'], 'to': other}
        sup = self.session((CUT_OFF, 1, lambda sup: self.send(switch=switch)), fake_sleep=False)
        sup.run()
        self.assertEqual((self.saved()['status'], len(self.attempts)), ('restarting', 1))
        self.assertEqual(self.saved()['network']['since'], CLOCK)

    def test_progress_ends_the_record(self):
        self.online = [True]
        for n, kind in enumerate(network.PROGRESS):
            with self.subTest(kind=kind):
                sup = self.session(CUT_OFF, (KILLED, 1, lambda sup, kind=kind: sup.event(kind)),
                                   sid=f'{A}-{n}')
                sup.run()
                self.assertEqual(self.kinds(sup)[:3], ['network', 'network-restored', kind])
                self.assertNotIn('network', sup.state)

    def test_an_event_with_no_progress_keeps_the_record(self):
        self.online = [True]
        sup = self.session(CUT_OFF, (KILLED, 1, lambda sup: [
            sup.event(kind) for kind in ('started', 'task-start', 'error', 'section')]))
        sup.run()
        self.assertEqual(sup.state['status'], 'failed')
        self.assertEqual(sup.state['network']['since'], CLOCK)
        self.assertNotIn('network-restored', self.kinds(sup))

    def test_the_second_section_of_an_attempt_is_progress(self):
        self.online = [True]
        sup = self.session(CUT_OFF, (KILLED, 1, None))
        with mock.patch.object(sup, 'attempt', lambda: self.two_sections(sup)):
            sup.run()
        self.assertEqual(self.kinds(sup)[:4], ['network', 'section', 'network-restored',
                                               'section'])

    def two_sections(self, sup):
        if not self.attempts:
            return self.attempt(sup)
        self.attempts.append((self.clock, None))
        sup.buf = ''
        for line in ('--- task iteration 1 ---', '--- task iteration 2 ---'):
            sup.buf += f'{line}\n'
            sup.scan_line(line)
        sup.buf += KILLED
        return 1

    def test_a_ticked_box_makes_the_next_loss_a_new_one(self):
        self.online = [True]

        def tick(sup):
            sup.state['tasks'] = {'done': 3, 'total': 9}
            self.clock += 23 * HOUR

        since = []
        sup = self.session(
            (CUT_OFF, 1, lambda sup: sup.state.update(tasks={'done': 2, 'total': 9})),
            (CUT_OFF, 1, tick),
            (CUT_OFF, 1, lambda sup: since.append(sup.state['network']['since'])))
        sup.run()
        self.assertEqual(since, [CLOCK + 23 * HOUR + 30])
        self.assertEqual(self.kinds(sup), ['network', 'network-restored'] * 2 + ['done'])

    def test_the_update_lines(self):
        for tool in ('claude', 'codex'):
            line = events.event_line({'kind': 'network', 'tool': tool})
            self.assertTrue(line.startswith(f'⏸ The {tool} CLI cannot reach its API'))
            self.assertIn('goes on by itself', line)
        self.assertEqual(
            events.event_line({'kind': 'network-restored', 'tool': 'claude', 'minutes': 12}),
            '▶ The network is back after 12 min; the work continues.')


class Restored(WaitCase):
    """The wait of a lost supervisor goes on in the next one. No process is killed here."""

    RECORD = {'tool': 'claude', 'since': CLOCK - HOUR, 'slept': 0, 'pauses': 2, 'done': None,
              'started': None}

    def lost(self, **state):
        return {'status': 'restarting', 'pid': self.gone.pid, 'seq': 4, 'last_seq': 4,
                'events': [], 'attempt': 3, 'restarts': [], 'network': dict(self.RECORD), **state}

    def same_folder(self):
        return self.session(state=self.lost())

    def resumed(self):
        self.session(state=self.lost())
        return self.session(sid=B, restore_from=A)

    def test_the_wait_goes_on_with_its_start_time(self):
        for start in (self.resumed, self.same_folder):
            with self.subTest(start=start.__name__):
                self.attempts, self.sleeps, self.clock = [], [], CLOCK
                self.online = [False, False, True]
                sup = start()
                self.assertEqual(sup.state['network']['since'], CLOCK - HOUR)
                sup.run()
                self.assertEqual(self.sleeps, [120, 240])
                self.assertEqual(len(self.attempts), 1)
                self.assertEqual((sup.state['status'], sup.state['restarts']), ('done', []))
                self.assertEqual(self.kinds(sup), ['restored', 'network-restored', 'done'])
                self.assertEqual(self.event(sup, 'restored')['kept'], ['the network wait'])
                self.assertEqual(self.event(sup, 'network-restored')['minutes'], 66)

    def test_a_network_that_is_back_starts_the_runner_at_once(self):
        self.online = [True]
        sup = self.session(state=self.lost())
        sup.run()
        self.assertEqual((self.sleeps, len(self.attempts)), ([], 1))
        self.assertEqual(self.event(sup, 'network-restored')['minutes'], 60)

    def test_the_24_hours_go_on(self):
        self.online = [False]
        self.end = 10
        state = self.lost()
        state['network']['since'] = CLOCK - 24 * HOUR + 60
        sup = self.session(state=state)
        sup.run()
        self.assertEqual((sup.state['status'], self.attempts), ('failed', []))
        self.assertEqual(self.event(sup, 'failed')['category'], 'network')

    def test_a_session_that_ended_gives_no_wait(self):
        self.online = [False]
        for status in ('failed', 'stopped', 'done'):
            with self.subTest(status=status):
                sup = self.session(state=self.lost(status=status))
                self.assertNotIn('network', sup.state)
        self.session(state=self.lost(status='failed'))
        sup = self.session(sid=B, restore_from=A)
        self.assertNotIn('network', sup.state)
        self.assertIn('network', restore.ENDED_KEYS)


if __name__ == '__main__':
    unittest.main()
