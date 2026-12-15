"""Autopilot 2: the report of a flow (decisions, design, stories, backlog, questions) and the
agrouter log lines of parallel sessions that share one log."""
import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_autopilot_flows import FlowRepo  # noqa: E402
from autopilot_driver import account, chataccount, common, report, routerlog, timing  # noqa: E402


class FlowReport(FlowRepo):
    """Report of a flow with sessions written straight into the state folder."""

    def plan_session(self, flow, name='20261201-100000-plan-0001', step=None):
        sdir = self.state / 'sessions' / name
        sdir.mkdir(parents=True)
        created = time.time() - 600
        common.write_json(sdir / 'session.json', {
            'kind': 'plan', 'target': 'add caching', 'repo': str(self.repo), 'flow': flow,
            'created': created, 'created_iso': '2026-12-01T10:00:00',
            **({'step': step} if step else {})})
        common.write_json(sdir / 'state.json', {'status': 'done', 'ended': created + 300,
                                                'attempt': 1, 'events': []})
        common.log_decision(sdir, kind='answer', by='auto', prompt='draft',
                            question='Accept the plan?', answer='accept', waited_min=15,
                            recommended=True, reason='no reply')
        return sdir

    def report(self, **args):
        """The report, made in this process."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            report.cmd_report(argparse.Namespace(**{'flow': None, 'session': None, **args}))
        return json.loads(out.getvalue())

    def observe(self, holder, *names):
        """The chat of a holder uses each of the Claude folders; the id of each switch."""
        ids = []
        for name in names:
            self.assertTrue(chataccount.observe(holder, account.current(
                {'CLAUDE_CONFIG_DIR': str(Path(self.tmp.name) / name)}), 'chat-1'))
            ids.append((chataccount.load_holder(holder).get('account_switch') or {}).get('id'))
        return ids[1:]

    def test_the_report_of_a_resumed_session_with_no_flow_has_the_switches_of_its_chain(self):
        root = self.plan_session(None)
        new = self.plan_session(None, '20261201-110000-plan-0002')
        common.write_json(new / 'session.json', dict(common.read_json(new / 'session.json'),
                                                     restore_from=root.name, owner='chat-1'))
        [switch] = self.observe(root, 'a', 'b')
        for sdir in (root, new):
            with self.subTest(sdir.name):
                out = self.report(session=sdir.name)
                self.assertEqual([x['session'] for x in out['sessions']], [sdir.name])
                self.assertEqual([x['switch'] for x in out['switches']], [switch])
                self.assertEqual([d['kind'] for d in out['without_user']], ['draft'])


SEL = '{"cli":"claude","model":"%s","effort":"high"}'


class SharedRouterLog(FlowRepo):
    """Two sessions in two worktrees log to one agrouter log (an absolute log_dir)."""

    def setUp(self):
        super().setUp()
        base = Path(self.tmp.name)
        glob = base / 'agrouter-global'
        glob.mkdir()
        self.log = base / 'shared-logs' / 'agrouter.log'
        self.log.parent.mkdir()
        (glob / 'config').write_text(f'[agrouter]\nlog_dir = {self.log.parent}\n')
        patcher = unittest.mock.patch.dict(os.environ, {
            'AGROUTER_CONFIG_DIR': str(glob), 'RALPHEX_CONFIG_DIR': str(base / 'none')})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.start = time.time() - 3600

    def session(self, name, pids, offset=0, ended=None, repo=None):
        sdir = self.state / 'sessions' / name
        (sdir / 'inbox').mkdir(parents=True)
        repo = repo or Path(self.tmp.name) / f'wt-{name}'
        repo.mkdir(exist_ok=True)
        common.write_json(sdir / 'session.json', {
            'kind': 'run', 'target': 'p.md', 'repo': str(repo), 'executor': 'claude',
            'argv': ['ralphex', 'p.md'], 'cli_args': [], 'created': self.start + offset,
            'policy': timing.load_policy()})
        common.write_json(sdir / 'state.json', {'status': 'running', 'events': [],
                                                **({'ended': ended} if ended else {})})
        if pids is not None:
            common.write_json(sdir / routerlog.PIDS_FILE, {'pids': pids})
        return sdir

    def line(self, at, pid, model):
        utc = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(self.start + at))
        return f'{utc} pid={pid} agrouter: selection: {SEL % model}\n'

    def models(self, sdir):
        meta = common.read_json(sdir / 'session.json')
        out = report.router_selections(sdir, meta, common.read_json(sdir / 'state.json'))
        return [x['model'].split(' ')[0] for x in out['selections']]

    def test_each_overlapping_session_reports_only_its_own_selections(self):
        a = self.session('a', [100, 101])
        b = self.session('b', [200], offset=60)
        self.log.write_text(self.line(10, 100, 'model-a1') + self.line(70, 200, 'model-b1')
                            + self.line(80, 300, 'model-nobody') + self.line(90, 101, 'model-a2'))
        self.assertEqual(self.models(a), ['model-a1', 'model-a2'])
        self.assertEqual(self.models(b), ['model-b1'])


class ProcessTree(unittest.TestCase):

    def test_the_tree_under_a_pid_from_the_process_table(self):
        table = '  1     0\n 10     1\n 11    10\n 12    11\n 20     1\n 13    10\nbad line\n'
        with unittest.mock.patch.object(common, 'run_quiet', return_value=(0, table)):
            self.assertEqual(routerlog.process_tree(10), {10, 11, 12, 13})
        with unittest.mock.patch.object(common, 'run_quiet', return_value=(1, 'no ps')):
            self.assertEqual(routerlog.process_tree(10), set())
        self.assertEqual(routerlog.process_tree(None), set())

    @unittest.skipIf(common.WINDOWS, 'the real process table check uses ps')
    def test_a_real_child_is_in_the_tree_and_recorded(self):
        child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        self.assertIn(child.pid, routerlog.process_tree(os.getpid()))
        with tempfile.TemporaryDirectory() as tmp:
            common.write_json(Path(tmp) / routerlog.PIDS_FILE, {'pids': [1]})
            pids = routerlog.record_pids(tmp, os.getpid())
            self.assertTrue({1, os.getpid(), child.pid} <= pids)
            self.assertEqual(routerlog.read_pids(tmp), pids)


if __name__ == '__main__':
    unittest.main()
