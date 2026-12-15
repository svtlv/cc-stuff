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
from autopilot_driver import common, netwait, supervisor, timing  # noqa: E402
from autopilot_driver.supervisor import network  # noqa: E402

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
KILLED = '[26-12-07 10:00:00] ERROR: claude execution: signal: killed\n'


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

    def test_a_value_that_names_no_host_does_not_count(self):
        os.environ['ANTHROPIC_BASE_URL'] = 'https://gateway.invalid:port'
        self.assertEqual(self.where('claude'), ('api.anthropic.com', 443))
        self.proxies = {'https': 'http://proxy.invalid:port'}
        self.assertEqual(self.where('claude'), ('api.anthropic.com', 443))
        self.assertIs(netwait.online('https://'), False)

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


class Wait(WaitCase):
    def test_a_network_error_does_not_count_for_the_same_error_three_times(self):
        self.online = [True]
        sup = self.session(KILLED, CUT_OFF, CUT_OFF, KILLED, max_restarts=5)
        sup.run()
        self.assertEqual(sup.state['status'], 'done')
        self.assertEqual([r['category'] for r in sup.state['restarts']], ['transient'] * 2)


class End(WaitCase):
    """What ends the wait, and what does not."""

    def test_a_stop_ends_the_wait_and_starts_no_runner(self):
        self.online = [True]
        sup = self.session((CUT_OFF, 1, lambda sup: self.send(stop=True)), fake_sleep=False)
        sup.run()
        self.assertEqual((sup.state['status'], len(self.attempts)), ('stopped', 1))
        self.assertEqual(self.kinds(sup), ['network', 'stopped'])
        self.assertEqual(self.checked, [])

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


class Restored(WaitCase):
    """The wait of a lost supervisor goes on in the next one. No process is killed here."""

    RECORD = {'tool': 'claude', 'since': CLOCK - HOUR, 'slept': 0, 'pauses': 2, 'done': None,
              'started': None}

    def lost(self, **state):
        return {'status': 'restarting', 'pid': self.gone.pid, 'seq': 4, 'last_seq': 4,
                'events': [], 'attempt': 3, 'restarts': [], 'network': dict(self.RECORD), **state}

    def test_the_24_hours_go_on(self):
        self.online = [False]
        self.end = 10
        state = self.lost()
        state['network']['since'] = CLOCK - 24 * HOUR + 60
        sup = self.session(state=state)
        sup.run()
        self.assertEqual((sup.state['status'], self.attempts), ('failed', []))
        self.assertEqual(self.event(sup, 'failed')['category'], 'network')


if __name__ == '__main__':
    unittest.main()
