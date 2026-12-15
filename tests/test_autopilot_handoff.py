"""`flow handoff`: a worker ends and the driver waits for its session, its question or the checks
of its pull request.

The sessions are fake ones (no supervisor): a live one has the pid of this process, a lost one a
dead pid. The clock of the driver moves only with the polls of `flow next` and with `sleep`. The
checks come from a fake `gh` and `glab` on PATH.
"""
import json
import os
from pathlib import Path
import sys
import time
import types
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)
import temp_home  # noqa: E402,F401  (a temporary HOME, before the driver)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
from autopilot_driver import (  # noqa: E402
    common, flows, flowwatch, handoff, questions, waiting, watch)
from test_autopilot import python_tool  # noqa: E402
from test_autopilot_recover import PLAN, SwitchedFlow  # noqa: E402

PROMPT = {'id': 5, 'kind': 'yesno', 'question': 'Continue?'}
NEXT = 'publish the run'
PR = 'https://github.com/o/r/pull/7'
MR = 'https://gitlab.com/o/r/-/merge_requests/7'
# a gh or glab that logs its call and prints the answer file; `error` makes it fail
FAKE_CHECKS = '''\
import json, os, sys
from pathlib import Path
with open(os.environ['FAKE_CI_CALLS'], 'a') as f:
    f.write(json.dumps([Path(sys.argv[0]).stem] + sys.argv[1:]) + '\\n')
answer = Path(os.environ['FAKE_CI_ANSWER']).read_text()
if answer == 'error':
    print('HTTP 401: bad token secret-token', file=sys.stderr)
    sys.exit(1)
print(answer)
'''


def run_check(conclusion='', status='COMPLETED'):
    """A check run of statusCheckRollup, as gh prints it."""
    return {'__typename': 'CheckRun', 'name': 'secret-check-name', 'status': status,
            'conclusion': conclusion}


class Handoffs(SwitchedFlow):
    """A flow, its claims and its fake sessions; `flow next` with a clock the test moves."""

    def setUp(self):
        super().setUp()
        self.clock = time.time()
        for module in (questions, flowwatch, flows, watch, common):
            patcher = unittest.mock.patch.object(module, 'now', lambda: self.clock)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = unittest.mock.patch.object(
            flowwatch, 'time', types.SimpleNamespace(sleep=self.sleep))
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ['CLAUDE_CODE_SESSION_ID'] = 'chat-1'

    def sleep(self, seconds):
        self.clock += seconds

    def next(self, flow, timeout=3):
        return flowwatch.flow_next(flow, timeout)

    def running(self, stage='run', worker='simple-1', step=None, flow=None, **kw):
        """(flow, session) of a worker that watches a live session of the stage."""
        flow = flow or self.simple()
        flows.claim(flow, worker, stage, step)
        kind = 'run' if stage == 'run' else 'plan'
        return flow, self.add_session(flow, kind=kind, live=True, step=step, **kw)

    def hand(self, flow, worker='simple-1', then=NEXT, **what):
        return handoff.record(flow, worker, then, **what)

    def handed(self, **kw):
        """(flow, session) of a worker that handed off its live session."""
        flow, sid = self.running(**kw)
        self.hand(flow, kw.get('worker', 'simple-1'), session=sid)
        return flow, sid

    def due(self, flow, worker='simple-1'):
        record = self.flow_json(flow)['workers'][worker]['handoff']
        return handoff.due(flow, record, handoff.flow_metas(flow))

    def prompt(self, sid, **more):
        """The runner of the session asks PROMPT."""
        self.change(sid, 'state.json', status='waiting', waiting=PROMPT, seq=PROMPT['id'], **more)

    def relay(self, flow, sid, worker='simple-1'):
        return questions.add(flow, worker, 'Continue?', 'it is needed', 'choice', recommend=1,
                             session=sid, prompt=PROMPT['id'])['qid']

    def needed(self, out):
        return [(n['worker'], n['why']) for n in out['needed']]


class QuestionHandoff(Handoffs):

    def decide(self):
        """(flow, qid) of a simple flow whose plan is done and whose decide question is open."""
        flow = self.simple()
        flows.claim(flow, 'simple-1', 'decide')
        self.add_session(flow, kind='plan', status='done', plan=PLAN)
        return flow, self.ask(flow, 'simple-1', 'decide', question='Implement the plan?',
                              options=['implement', 'stop'])

    def test_the_answer_asks_for_a_worker(self):
        flow, qid = self.decide()
        self.hand(flow, question=qid, then='start the run after a yes')
        self.next(flow)
        questions.answer(qid, choice=1, by='user')
        why = f'{qid} is answered by user: implement'
        self.assertEqual(self.needed(self.next(flow)), [('simple-1', why)])
        item = self.one(flow)
        self.check(item, action='new-worker', worker='simple-1', stage='run', restarts=0,
                   worker_lives=False, replaces=[], folder=str(self.repo))
        self.assertEqual(item['handoff']['due'], why)
        text = item['brief']['text']
        for line in (f'handoff: {why} · branch {self.branch}',
                     'next: start the run after a yes',
                     f'first: AP flow claim --flow {flow} --worker simple-1 --stage run'):
            self.assertIn(line, text)


class Claims(Handoffs):

    def test_flow_status_shows_the_wait(self):
        flow, sid = self.handed()
        claim = waiting.status_view(flow)['claims'][0]
        self.assertEqual((claim['activity'], claim['handoff']['session']), ('handed off', sid))
        self.prompt(sid)
        qid = self.relay(flow, sid)
        claim = waiting.status_view(flow)['claims'][0]
        self.assertEqual(claim['activity'], f'waiting for you: {qid}')


class EndsThatWait(Handoffs):
    """An end that must not just start the run again."""

    def test_a_long_limit_is_blocked_until_its_reset(self):
        flow, sid = self.handed()
        self.change(sid, 'state.json', status='failed',
                    limit={'tool': 'claude', 'handled_by': 'agent',
                           'resets_at': self.clock + 90000})
        item = self.one(flow)
        self.check(item, action='blocked', command=None)
        self.assertIn(f'session {sid} hit a usage limit that resets at', item['why'])
        self.assertIn('Ask the user first', item['user_step'])
        self.sleep(90001)
        self.check(self.one(flow), action='resume', command=f'AP resume {sid}')


class Checks(Handoffs):
    """`flow handoff --ci` with a fake gh and glab on PATH."""

    def setUp(self):
        super().setUp()
        base = Path(self.tmp.name)
        fakebin = base / 'ci-bin'
        fakebin.mkdir()
        for tool in ('gh', 'glab'):
            python_tool(fakebin / tool, FAKE_CHECKS)
        self.calls_file, self.answer_file = base / 'ci-calls.jsonl', base / 'ci-answer'
        patcher = unittest.mock.patch.dict(os.environ, {
            'PATH': f"{fakebin}{os.pathsep}{os.environ['PATH']}",
            'FAKE_CI_CALLS': str(self.calls_file), 'FAKE_CI_ANSWER': str(self.answer_file)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.github('OPEN', run_check(status='IN_PROGRESS'))

    def github(self, state, *rows):
        self.answer_file.write_text(json.dumps({'state': state, 'statusCheckRollup': list(rows)}))

    def gitlab(self, state, pipeline=None):
        self.answer_file.write_text(json.dumps(
            {'state': state, 'head_pipeline': pipeline and {'status': pipeline}}))

    def calls(self):
        """The command lines that the fake tools got."""
        if not self.calls_file.exists():
            return []
        return [json.loads(line) for line in self.calls_file.read_text().splitlines()]

    def wait_ci(self, url=PR, worker='simple-1', step=None, flow=None):
        """The flow of a worker that handed off the checks of url after its publish."""
        flow = flow or self.simple()
        flows.claim(flow, worker, 'publish', step)
        self.hand(flow, worker, ci=url, then='report the checks')
        return flow

    def look(self, flow, after=61):
        """One poll of the checks `after` seconds from now; why a worker is needed, or None."""
        self.sleep(after)
        handoff.poll_checks(flow)
        return self.due(flow)

    def published(self, flow, step=None):
        """A done run whose pull request is published; its session."""
        sid = self.add_session(flow, status='done', plan=PLAN, step=step)
        common.log_decision(self.sdir(sid), kind='decision', by='autopilot',
                            text=f'Opened pull request {PR} (feature into master)')
        return sid


class CheckRecovery(Checks):

    def test_a_published_simple_flow_gets_a_worker_for_the_result(self):
        flow = self.simple()
        self.published(flow)
        self.assertIn('it is finished', self.none(flow))
        self.wait_ci(flow=flow)
        self.assertEqual(self.none(flow), 'no worker, session or operation is lost')
        self.github('OPEN', run_check('FAILURE'))
        why = f'the checks of {PR} failed (1 of 1)'
        self.assertEqual(self.look(flow), why)
        item = self.one(flow)
        self.check(item, action='new-worker', worker='simple-1', stage='publish', restarts=0,
                   why=why, folder=str(self.repo),
                   command=f'AP flow claim --flow {flow} --worker simple-1 --stage publish')
        for line in (f'handoff: {why} · branch {self.branch}', 'next: report the checks'):
            self.assertIn(line, item['brief']['text'])


if __name__ == '__main__':
    unittest.main()
