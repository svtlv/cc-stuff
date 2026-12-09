"""A session of kind decide under a real supervisor, and a kill of that supervisor (Story 10).

A fake `claude` stands in for the decision model: it records each start and runs as its mode says.
A child process starts the session as `decide.start` will (`sessions.launch_reserved`), so the
supervisor is no child of the test. The supervisor and the model are real processes
(AUTOPILOT_LAUNCH_METHOD=popen). Each test has its own temporary state folder and signals only
processes that it started. CI runs this file (INTEGRATION in scripts/run_tests.py).
"""
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (no state mirror and no watchdog job in tests)
from autopilot_driver import common, decidejob, flows, sessions, watchdog  # noqa: E402
import test_autopilot_resume_kill as resume_kill  # noqa: E402  (its tests do not run twice)

kill = resume_kill.kill
DID = 'd1'
# the decision model: it records its start (FAKE_STARTS), prints a line, then runs as its mode
FAKE_MODEL = """import json, os, sys, time
sys.path.insert(0, os.environ['AUTOPILOT_DRIVER_DIR'])
from autopilot_driver import common
with open(os.environ['FAKE_STARTS'], 'a', encoding='utf-8') as fh:
    fh.write(json.dumps({'pid': os.getpid(), 'token': common.own_token(),
                         'argv': sys.argv[1:], 'cwd': os.getcwd(),
                         'state': os.environ.get('AUTOPILOT_STATE_DIR')}) + '\\n')
print('decision model output', flush=True)
mode = os.environ.get('FAKE_DECIDE_MODE', 'ok')
if mode == 'fail':
    sys.exit(3)
if mode == 'slow':
    end = time.time() + 300
    while not os.path.exists(os.environ['FAKE_DECIDE_GATE']) and time.time() < end:
        time.sleep(0.1)
"""
# a child that starts one decide session, as decide.start will: argv sid, flow, extra (JSON)
START = """import json, sys
sys.path.insert(0, sys.argv[1])
from autopilot_driver import sessions
sid, flow, extra = sys.argv[2], sys.argv[3] or None, json.loads(sys.argv[4])
print(json.dumps(sessions.launch_reserved(sid, 'decide', extra['decision'], [], 0, flow, extra)))
"""


class DecideKilled(resume_kill.SupervisorKilled):
    """A repository, the fake decision model, and the sessions that run it."""

    def setUp(self):
        super().setUp()
        tools = self.dir / 'model'
        tools.mkdir()
        self.model = kill.executable(tools / 'claude', FAKE_MODEL)
        self.gate = self.dir / 'decide-gate'
        self.env.update(FAKE_DECIDE_GATE=str(self.gate), FAKE_DECIDE_MODE='slow')

    def start_decide(self, mode='slow', timeout_s=300, flow=None):
        """The folder of a new decide session whose model runs in mode."""
        self.env['FAKE_DECIDE_MODE'] = mode
        sid = sessions.new_session_id('decide')
        job = self.state / 'flows' / (flow or 'no-flow') / 'decisions' / DID / 'job.md'
        extra = {'command': {'argv': [str(self.model), '-p', decidejob.prompt_for(job),
                                      '--add-dir', str(self.repo)],
                             'cli_args': [], 'executor': 'claude', 'runner_command': 'claude'},
                 'decision': DID, 'job': str(job), 'timeout_s': timeout_s}
        res = kill.run_process([sys.executable, '-c', START, str(kill.SCRIPTS), sid, flow or '',
                                json.dumps(extra)], self.state, cwd=self.repo, env=self.env,
                               timeout=self.CLI_S)
        self.assertEqual(res.returncode, 0, kill.explain(res))
        return self.state / 'sessions' / sid

    def model_runs(self, n):
        """Wait until the model started n times; the last start."""
        self.wait(lambda: len(self.starts()) >= n, f'start {n} of the model')
        return self.starts()[n - 1]

    def kinds(self, folder):
        return [e['kind'] for e in common.read_jsonl(folder / 'events.jsonl')]

    def git_state(self):
        """What a commit or a fetch changes: the head, every ref, and FETCH_HEAD."""
        return (kill.git_out(self.repo, 'rev-parse', 'HEAD'),
                kill.git_out(self.repo, 'for-each-ref', '--format=%(refname) %(objectname)'),
                (self.repo / '.git' / 'FETCH_HEAD').exists())

    def age(self, folder):
        """Make a session old enough for the watchdog."""
        meta = common.read_json(folder / 'session.json')
        common.write_json(folder / 'session.json',
                          dict(meta, created=meta['created'] - watchdog.START_GRACE_S))


class Runs(DecideKilled):
    """One attempt under a real supervisor, to each end."""

    def test_the_model_ends_done_and_the_list_shows_kind_decide(self):
        folder = self.start_decide('ok')
        st = self.ends(folder, 'done')
        kinds = self.kinds(folder)
        self.assertEqual([k for k in kinds if k.startswith('decision-')],
                         ['decision-start', 'decision-end'])
        self.assertFalse({'started', 'done', 'failed', 'wake'} & set(kinds), kinds)
        self.assertNotIn('lingering', st)
        start = self.model_runs(1)
        self.assertEqual(Path(start['state']).resolve(), self.state.resolve())
        self.assertEqual(Path(start['cwd']).resolve(), self.repo.resolve())
        self.assertIn('decision model output',
                      (folder / 'output.log').read_text(encoding='utf-8'))
        listed = self.cli('list')['sessions']
        self.assertEqual([(s['session'], s['kind'], s['status']) for s in listed],
                         [(folder.name, 'decide', 'done')])

    def test_a_failing_model_ends_failed_with_fixed_text(self):
        folder = self.start_decide('fail')
        self.assertEqual(self.ends(folder, 'failed')['last_error'], 'exit code 3')
        self.assertNotIn('decision model output', json.dumps(self.st(folder)))

    def test_a_slow_model_hits_the_time_limit(self):
        folder = self.start_decide('slow', timeout_s=2)
        self.assertEqual(self.ends(folder, 'failed')['last_error'], 'timeout')
        self.wait(lambda: self.gone(self.model_runs(1)), 'the model ends')

    def test_flow_stop_stops_a_live_decide_session(self):
        flow = flows.start_flow('simple', 'a decision', str(self.repo))['flow']
        folder = self.start_decide('slow', flow=flow)
        self.at(folder, 'decision-start')
        self.model_runs(1)
        self.cli('flow', 'stop', '--flow', flow)
        self.ends(folder, 'stopped')
        self.wait(lambda: self.gone(self.model_runs(1)), 'the model ends')
        self.assertEqual(len(self.starts()), 1)


class Killed(DecideKilled):
    """A kill of the supervisor: one restart with the same argv, no commit and no fetch."""

    def test_resume_starts_the_same_argv_once(self):
        folder = self.start_decide('slow')
        self.at(folder, 'decision-start')
        first = self.model_runs(1)
        before = self.git_state()
        self.kill_supervisor(folder)  # the model lives on
        new = self.state / 'sessions' / self.cli('resume', folder.name)['session']
        self.wait(lambda: self.gone(first), 'the old model ends')
        second = self.model_runs(2)
        self.assertEqual((second['argv'], second['cwd']), (first['argv'], first['cwd']))
        old_meta, meta = (common.read_json(f / 'session.json') for f in (folder, new))
        self.assertEqual((meta['kind'], meta['argv'], meta['restore_from'], meta['wake']),
                         ('decide', old_meta['argv'], folder.name, 'off'))
        self.assertNotIn('step', meta)
        self.assertEqual(
            len(self.decisions('stopped the runner that the lost supervisor left', folder)), 1)
        self.assertEqual(self.git_state(), before)
        self.gate.touch()
        self.ends(new, 'done')
        self.assertEqual(len(self.starts()), 2)
        self.assertEqual(self.git_state(), before)  # no commit and no fetch

    def test_the_watchdog_restarts_a_lost_decision_model_once(self):
        folder = self.start_decide('slow')
        self.at(folder, 'decision-start')
        self.model_runs(1)
        self.kill_supervisor(folder)
        self.age(folder)
        self.assertEqual(self.cli('watchdog', 'run', '--once'), {'ended': watchdog.ONCE})
        [new] = [f for f in self.folders() if f != folder]
        meta = common.read_json(new / 'session.json')
        self.assertEqual((meta['restore_from'], meta['restart_by']), (folder.name, 'watchdog'))
        self.at(new, 'decision-start')
        self.model_runs(2)
        self.kill_supervisor(new)
        self.age(new)
        self.assertEqual(self.cli('watchdog', 'run', '--once'), {'ended': watchdog.ONCE})
        self.assertEqual(self.folders(), sorted([folder, new]))  # no second restart
        everyone = watchdog.load_sessions()
        self.assertEqual(watchdog.decide(everyone[new.name], everyone, common.now()),
                         (watchdog.SKIP, 'a decision model restarts once', False))
        self.assertEqual(len(self.starts()), 2)


if __name__ == '__main__':
    unittest.main()
