"""Autopilot 2: the report of a flow (decisions, design, stories, backlog, questions) and the
agrouter log lines of parallel sessions that share one log."""
import argparse
import contextlib
import io
import json
import os
import shutil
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
import autopilot_ready  # noqa: E402
from test_autopilot_flows import DESIGN, FlowRepo  # noqa: E402
from test_autopilot_steps import EPIC, EpicRepo  # noqa: E402
from autopilot_driver import (  # noqa: E402
    account, chataccount, common, epicmerge, flows, questions, report, routerlog, steps, supervisor,
    timing, wakeplan)

NEW_FIELDS = ('design', 'steps', 'backlog', 'questions')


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

    def test_a_simple_flow_report_is_v1_plus_empty_new_fields(self):
        flow = 'flow-20261201-100000-abcd'
        self.plan_session(flow)
        v1 = self.ap('report', '--flow', flow)  # a v1 flow: no flow.json
        flows.start_flow('simple', 'add caching', str(self.repo), flow=flow)
        v2 = self.ap('report', '--flow', flow)
        self.assertEqual((v2['design'], v2['steps'], v2['backlog'], v2['questions']),
                         (None, [], [], []))
        self.assertEqual({k: v for k, v in v2.items() if k not in NEW_FIELDS},
                         {k: v for k, v in v1.items() if k not in NEW_FIELDS})
        self.assertEqual(v2['git']['branch'], self.branch)
        self.assertEqual(len(v2['timeouts']), 1)

    def test_the_flow_decisions_and_questions_join_the_report(self):
        flow = flows.start_flow('simple', 'add caching', str(self.repo))['flow']
        self.plan_session(flow)
        fdir = self.state / 'flows' / flow
        # a triage question the user answered, and one the queue answered on its timeout
        q1 = questions.add(flow, 'orchestrator', 'One story or an epic?', 'size', 'triage',
                           options=['one story', 'an epic'], recommend=1)
        questions.answer(q1['qid'], choice=1, by='user')
        q2 = questions.add(flow, 'worker-1', 'Use Redis?', 'cache', 'triage', kind='yesno',
                           recommend=1)
        questions.shown(q2['qid'])
        with unittest.mock.patch.object(questions, 'now', return_value=time.time() + 7200):
            questions.list_questions(flow)
        common.log_decision(fdir, kind='recovery', by='orchestrator', worker='plan-1',
                            text='restarted the plan worker')
        out = self.ap('report', '--flow', flow)
        flow_rows = [d for d in out['decisions'] if d['session'] is None]
        self.assertEqual([(d['by'], d.get('kind')) for d in flow_rows],
                         [('user', 'answer'), ('auto', 'answer'), ('orchestrator', 'recovery')])
        self.assertEqual(sorted((t['session'] or 'flow', t['question']) for t in out['timeouts']),
                         [('20261201-100000-plan-0001', 'Accept the plan?'),
                          ('flow', 'Use Redis?')])
        self.assertIn(('orchestrator', 'restarted the plan worker'),
                      [(d['by'], d['chosen']) for d in out['without_user']])
        self.assertNotIn('user', [d['by'] for d in out['without_user']])
        self.assertEqual([(q['qid'], q['from'], q['state'], q['answer'], q['by'])
                          for q in out['questions']],
                         [(q1['qid'], 'orchestrator', 'answered', 'one story', 'user'),
                          (q2['qid'], 'worker-1', 'answered', 'yes', 'auto')])
        self.assertGreater(out['questions'][1]['waited_min'], 0)

    def route(self, fdir, role, type_, model, effort, source='agrouter'):
        common.log_decision(fdir, kind='route', by='rule' if source == 'rule' else 'agrouter',
                            role=role, type=type_, host='claude', model=model, effort=effort,
                            source=source, reason=None, session=None)

    def test_the_report_lists_the_routed_model_of_each_subagent(self):
        flow = flows.start_flow('simple', 'add caching', str(self.repo))['flow']
        self.plan_session(flow)
        fdir = self.state / 'flows' / flow
        self.route(fdir, 'planner', 'plan', 'opus', 'high')
        self.route(fdir, 'planner', 'plan', 'opus', 'high')
        self.route(fdir, 'watcher', 'watch', 'haiku', 'low', source='rule')
        common.log_decision(fdir, kind='recovery', by='orchestrator', worker='plan-1',
                            text='restarted the plan worker')
        out = self.ap('report', '--flow', flow)
        self.assertEqual([(s['role'], s['type'], s['model'], s['effort'], s['source'])
                          for s in out['subagents']],
                         [('planner', 'plan', 'opus', 'high', 'agrouter'),
                          ('planner', 'plan', 'opus', 'high', 'agrouter'),
                          ('watcher', 'watch', 'haiku', 'low', 'rule')])
        self.assertTrue(all('cached' not in s for s in out['subagents']))
        self.assertEqual({s['host'] for s in out['subagents']}, {'claude'})
        # a route entry is a subagent row, not a decision made without the user
        self.assertEqual([d['kind'] for d in out['without_user']], ['draft', 'recovery'])

    def test_route_entries_of_the_flow_log_have_no_session(self):
        flow = flows.start_flow('simple', 'add caching', str(self.repo))['flow']
        fdir = self.state / 'flows' / flow
        self.route(fdir, 'runner', 'run', 'sonnet', None)
        entries = report.read_decisions(fdir / 'decisions.jsonl', None)
        self.assertEqual([(e['session'], e['kind']) for e in entries], [(None, 'route')])
        out = self.ap('report', '--flow', flow)
        self.assertEqual(out['sessions'], [])
        self.assertEqual([(s['role'], s['model'], s['effort']) for s in out['subagents']],
                         [('runner', 'sonnet', None)])
        self.assertEqual(out['without_user'], [])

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

    def test_the_report_has_one_entry_for_each_account_switch(self):
        flow = flows.start_flow('simple', 'add caching', str(self.repo))['flow']
        name = self.plan_session(flow).name
        self.edit_flow_json(flow, owner='chat-1')
        common.log_decision(self.state / 'flows' / flow, kind='recovery', by='orchestrator',
                            text='restarted the plan worker')
        self.assertEqual(self.report(flow=flow)['switches'], [])
        first, second = self.observe(flow, 'a', 'b', 'c')
        for outcome, new in (('blocked', None), ('moved', 's2')):  # the newest outcome counts
            chataccount.log_switch(flow, first, session=name, outcome=outcome, text=outcome,
                                   at='Task 2: b', new_session=new)
        out = self.report(flow=flow)
        a, b = out['switches']
        self.assertEqual([(x['switch'], Path(x['old']).name, Path(x['new']).name, x['stage'])
                          for x in (a, b)],
                         [(first, 'a', 'b', 'plan'), (second, 'b', 'c', 'plan')])
        self.assertTrue(a['t'])
        self.assertEqual([(s['session'], s['outcome'], s['at'], s['new_session'], s['kind'])
                          for s in a['sessions']], [(name, 'moved', 'Task 2: b', 's2', 'plan')])
        self.assertEqual(b['sessions'], [])
        # a switch is no decision that was made without the user
        self.assertEqual([d['kind'] for d in out['without_user']], ['draft', 'recovery'])
        self.assertEqual(sum(d.get('kind') == 'switch' for d in out['decisions']), 4)
        self.assertEqual(self.report(session=name)['switches'], out['switches'])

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

    def test_the_report_names_the_pending_backlog_items_and_their_folder(self):
        flow = flows.start_flow('simple', 'add caching', str(self.repo))['flow']
        self.assertIsNone(self.ap('report', '--flow', flow)['backlog_pending'])
        evidence = Path(self.tmp.name) / 'evidence.md'
        evidence.write_text('Seen.\n', encoding='utf-8')
        item = self.ap('backlog', 'add', '--title', 'Clear the cache', '--slug', 'cache',
                       '--worth', 'yes', '--priority', 'P2', '--finding-key', 'cache',
                       '--evidence-file', str(evidence), '--criterion', 'Done', '--flow', flow)
        out = self.ap('report', '--flow', flow)
        self.assertEqual([(b['finding_key'], b['state']) for b in out['backlog']],
                         [('cache', 'pending')])
        self.assertEqual(out['backlog_pending'], {
            'folder': str(Path(item['path']).parent),
            'items': [{'finding_key': 'cache', 'title': 'Clear the cache', 'path': item['path']}]})

    def test_a_flow_without_runner_sessions_gives_a_report(self):
        flow = flows.start_flow('complex', 'build the digest platform', str(self.repo))['flow']
        q = questions.add(flow, 'orchestrator', 'One story or an epic?', 'size', 'triage',
                          options=['one story', 'an epic'], recommend=2)
        questions.answer(q['qid'], choice=2, by='user')
        out = self.ap('report', '--flow', flow)
        self.assertEqual((out['flow'], out['sessions'], out['design'], out['steps']),
                         (flow, [], None, []))
        self.assertEqual([x['answer'] for x in out['questions']], ['an epic'])
        self.assertEqual(out['git']['branch'], self.branch)
        self.assertEqual(out['git']['folder'], str(self.repo))
        # a flow id with neither a flow.json nor sessions is still unknown
        code, _ = self.ap('report', '--flow', 'flow-20261201-000000-ffff', ok=False)
        self.assertNotEqual(code, 0)


class LimitWaits(FlowRepo):
    """The `waits` list of a report, from the wake-ups of the flow, on a fake clock."""

    T0 = 1_800_000_000

    def setUp(self):
        super().setUp()
        self.t = self.T0
        patcher = unittest.mock.patch.object(common, 'now', lambda: self.t)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.flow = flows.start_flow('simple', 'add caching', str(self.repo))['flow']

    def arm(self, minute, at, reason='usage limit', by='chat'):
        self.t = self.T0 + minute * 60
        return wakeplan.arm(self.flow, self.T0 + at, reason, by)[0]

    def fire(self, minute):
        self.t = self.T0 + minute * 60
        self.assertTrue(wakeplan.fire(self.flow))

    def report(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            report.cmd_report(argparse.Namespace(flow=self.flow, session=None))
        return json.loads(out.getvalue())

    def at(self, minute):
        return time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(self.T0 + minute * 60))

    def test_a_flow_with_no_wait_has_an_empty_list(self):
        self.assertEqual(self.report()['waits'], [])

    def test_a_fired_wake_up_gives_the_reason_the_times_and_the_minutes(self):
        self.arm(0, 18000, 'weekly limit of claude')
        self.fire(302)
        out = self.report()
        self.assertEqual(out['waits'], [{'reason': 'weekly limit of claude', 'armed': self.at(0),
                                         'fired': self.at(302), 'waited_min': 302}])
        # the arm and the fire are in the decision log, and no one of them is a choice
        self.assertEqual([d['kind'] for d in out['decisions']], ['wake', 'wake'])
        self.assertEqual((out['without_user'], out['timeouts']), ([], []))

    def test_a_wake_up_of_the_watchdog_is_no_decision_without_the_user(self):
        self.arm(0, 3600, 'usage limit (no wake-up of the chat)', by='watchdog')
        out = self.report()
        self.assertEqual(out['waits'], [{'reason': 'usage limit (no wake-up of the chat)',
                                         'armed': self.at(0), 'fired': None, 'waited_min': None}])
        self.assertEqual(out['without_user'], [])

    def test_a_wake_time_that_the_chat_arms_after_the_watchdog_is_one_wait(self):
        reason = 'usage limit (no wake-up of the chat)'
        self.arm(0, 3600, reason, by='watchdog')
        self.arm(10, 3600, 'usage limit')
        self.fire(61)
        self.assertEqual(self.report()['waits'], [{'reason': reason, 'armed': self.at(0),
                                                   'fired': self.at(61), 'waited_min': 61}])

    def test_a_wake_up_that_moved_after_a_fire_gives_two_waits(self):
        record = self.arm(0, 3600)
        self.t = self.T0 + 61 * 60  # the fire finds the quota still limited
        wakeplan.put_off(self.flow, record['armed'], self.T0 + 7200, (None, {}), 'still limited')
        self.fire(121)
        self.assertEqual(
            [(w['reason'], w['armed'], w['fired'], w['waited_min'])
             for w in self.report()['waits']],
            [('usage limit', self.at(0), self.at(61), 61),
             ('still limited', self.at(61), self.at(121), 60)])

    def test_another_wake_time_stays_a_wait_of_its_own(self):
        self.arm(0, 3600, 'five hour limit')
        self.arm(5, 18000, 'weekly limit')
        self.assertEqual([(w['reason'], w['fired']) for w in self.report()['waits']],
                         [('five hour limit', None), ('weekly limit', None)])


class DecisionRecords(FlowRepo):
    """Decision records written as the driver writes them (the base of the two classes below)."""

    def decision(self, flow, number, event, story, *starts):
        """A decision record with the given starts, written as the driver writes it."""
        folder = self.state / 'flows' / flow / 'decisions' / f'd{number}'
        common.write_json(folder / 'decision.json', {
            'id': f'd{number}', 'ref': f'{flow}.d{number}', 'flow': flow, 'event': event,
            'story': story, 'starts': list(starts)})

    def begun(self, at, source, model=None, effort=None, reason=None, reused=False):
        return {'session': f'20261201-10000{at}-decide-0001', 'time': 1000 + at, 'host': 'claude',
                'model': model, 'effort': effort, 'source': source, 'reason': reason,
                'reused': reused}

    def new_flow(self):
        return flows.start_flow('simple', 'add caching', str(self.repo))['flow']


class DecisionStarts(DecisionRecords):
    """The routed starts of the decision models in the report (`decision_starts`, Story 9)."""

    def test_a_routed_a_default_and_a_rule_start_are_three_rows_in_time_order(self):
        flow = self.new_flow()
        # the ids and the times do not run together: the rows follow the time
        self.decision(flow, 2, 'run-failed', '1',
                      self.begun(3, 'agrouter', 'opus', 'high', 'hard task'))
        self.decision(flow, 1, 'design-prompt', None,
                      self.begun(1, 'rule', reason='no router in the repository'))
        self.decision(flow, 3, 'ci-failed', '2',
                      self.begun(2, 'default', reason='the call timed out'),
                      {'session': None, 'time': 1005, 'end': 1005, 'problem': 'no-cli'})
        out = self.ap('report', '--flow', flow)
        rows = out['decision_starts']
        self.assertEqual([(r['decision'].rsplit('.', 1)[1], r['event'], r['story'], r['source'],
                           r['model'], r['effort']) for r in rows],
                         [('d1', 'design-prompt', None, 'rule', 'host default', 'host default'),
                          ('d3', 'ci-failed', '2', 'default', 'host default', 'host default'),
                          ('d2', 'run-failed', '1', 'agrouter', 'opus', 'high')])
        # the start with no route (`no-cli`) has no row
        self.assertEqual([r['time'] for r in rows], [1001, 1002, 1003])
        self.assertEqual(rows[1]['reason'], 'the call timed out')
        self.assertEqual({r['host'] for r in rows}, {'claude'})

    def test_a_model_of_the_router_stays_and_only_a_null_is_the_host_default(self):
        flow = self.new_flow()
        self.decision(flow, 1, 'review-choice', '1', self.begun(1, 'agrouter', 'sonnet', None))
        [row] = self.ap('report', '--flow', flow)['decision_starts']
        self.assertEqual((row['model'], row['effort']), ('sonnet', 'host default'))

    def test_a_retry_shows_that_it_reused_the_route(self):
        flow = self.new_flow()
        self.decision(flow, 1, 'ci-failed', '1', self.begun(1, 'agrouter', 'opus', 'high'),
                      self.begun(2, 'agrouter', 'opus', 'high', reused=True))
        out = self.ap('report', '--flow', flow)
        self.assertEqual([r['reused'] for r in out['decision_starts']], [False, True])

    def test_a_flow_with_no_decision_has_no_rows(self):
        flow = self.new_flow()
        self.assertEqual(self.ap('report', '--flow', flow)['decision_starts'], [])
        v1 = 'flow-20261201-100000-abcd'  # a v1 flow: sessions and no flow folder
        sdir = self.state / 'sessions' / '20261201-100000-plan-0001'
        sdir.mkdir(parents=True)
        common.write_json(sdir / 'session.json', {'kind': 'plan', 'repo': str(self.repo),
                                                  'flow': v1, 'created': time.time()})
        self.assertEqual(self.ap('report', '--flow', v1)['decision_starts'], [])
        self.assertEqual(self.ap('report', sdir.name)['decision_starts'], [])

    def test_a_damaged_decision_record_is_left_out(self):
        flow = self.new_flow()
        self.decision(flow, 1, 'ci-failed', '1', self.begun(1, 'agrouter', 'opus', 'high'))
        folder = self.state / 'flows' / flow / 'decisions'
        (folder / 'd2').mkdir()
        (folder / 'd2' / 'decision.json').write_text('{', encoding='utf-8')
        self.assertEqual(len(self.ap('report', '--flow', flow)['decision_starts']), 1)


class LostStateDecisionStarts(DecisionRecords):
    """The same report after the state folder is gone: the mirror brings the rows back."""

    def setUp(self):
        super().setUp()
        self.fence = Path(self.tmp.name).resolve()  # the folder of this test only
        self.env['AUTOPILOT_MIRROR_FENCE'] = str(self.fence)
        patcher = unittest.mock.patch.dict(os.environ,
                                           {'AUTOPILOT_MIRROR_FENCE': str(self.fence)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.repo)

    def test_a_lost_state_folder_comes_back_from_the_mirror_with_its_rows(self):
        autopilot_ready.driver_off(self.env['AUTOPILOT_CONFIG'])  # no conductor: the rows only
        flow = self.ap('flow', 'start', '--kind', 'simple', '--task', 'build it')['flow']
        self.decision(flow, 1, 'run-failed', '1', self.begun(1, 'agrouter', 'opus', 'high'))
        self.decision(flow, 2, 'ci-failed', '1', self.begun(2, 'default', reason='error'))
        before = self.ap('report', '--flow', flow)['decision_starts']
        self.assertEqual(len(before), 2)
        self.assertIn(self.fence, self.state.resolve().parents)  # delete only the test's folder
        shutil.rmtree(self.state)
        out = self.ap('report', '--flow', flow)  # the first command after the loss
        self.assertEqual(out['decision_starts'], before)


class ComplexFlowReport(EpicRepo):

    def test_a_complex_flow_report_has_the_epic_the_stories_and_the_backlog(self):
        flow, _ = self.start()
        wt1, s1 = self.story(flow, '1', {'a.txt': 'a\n'})
        self.backlog_add(flow, wt1, 'cache-ttl')
        self.publish(s1, wt1)
        wt2, s2 = self.story(flow, '2', {'b.txt': 'b\n'})
        epicmerge.merge_step(flow, '1')
        epicmerge.merge_step(flow, '2')
        final = steps.publish_epic(flow)
        out = self.ap('report', '--flow', flow)
        epic_wt = str(self.epic_wt(flow))
        self.assertEqual(out['design'], {
            'path': DESIGN, 'title': self.flow_json(flow)['design']['title'], 'branch': EPIC,
            'worktree': epic_wt, 'base': self.branch, 'pr': final['pr']['url']})
        rows_title = {s['id']: s['title'] for s in out['steps']}
        rows = {s['id']: (s['state'], s['branch'], bool(s['pr']), s['sessions'])
                for s in out['steps']}
        self.assertEqual(rows['1'], ('done', 'feature/digest-1-crawler-catalog', True, [s1]))
        self.assertEqual(rows['2'], ('done', 'feature/digest-2-digest-setups', True, [s2]))
        self.assertEqual(rows['3'], ('queued', None, False, []))
        self.assertEqual([(b['finding_key'], b['step'], b['title']) for b in out['backlog']],
                         [('cache-ttl', '1', 'Item cache-ttl')])
        # the Git summary is epic/<slug> against the base, not the last story branch
        self.assertEqual((out['git']['branch'], out['git']['base'], out['git']['folder']),
                         (EPIC, self.branch, epic_wt))
        subjects = [line.split(' ', 1)[1] for line in out['git']['commits']]
        for sid in ('1', '2'):
            pr = next(x['pr'] for x in out['steps'] if x['id'] == sid)
            self.assertIn(f"Merge story {sid}: {rows_title[sid]} ({pr})", subjects)
        self.assertIn('docs(design): add the epic ' + out['design']['title'], subjects)
        self.assertTrue(any('a.txt' in line for line in out['git']['diffstat']))
        self.assertTrue(any('b.txt' in line for line in out['git']['diffstat']))
        self.assertEqual(out['git']['published'], f"Opened pull request {final['pr']['url']}")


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

    def test_a_session_alone_on_the_log_keeps_every_line(self):
        # session b ended before a started: no overlap, so the v1 rule (the time window) holds
        b = self.session('b', [200], offset=-3000, ended=self.start - 2000)
        a = self.session('a', None)
        self.log.write_text(self.line(10, 100, 'model-a1') + self.line(20, 300, 'model-a2'))
        self.assertEqual(self.models(a), ['model-a1', 'model-a2'])
        self.assertEqual(routerlog.sharing_sessions(a, self.log, self.start, time.time()), [])
        self.assertEqual(self.models(b), [])

    def test_live_update_lines_show_only_the_sessions_own_model(self):
        for name, own, other in (('a', 100, 200), ('b', 200, 100)):
            with self.subTest(session=name):
                self.log.write_text('')
                shutil.rmtree(self.state / 'sessions', ignore_errors=True)
                a = self.session('a', [100], offset=3500)
                b = self.session('b', [200], offset=3500)
                sup = supervisor.Supervisor(a if name == 'a' else b)
                self.addCleanup(sup.log.close)
                sup.scan_line('--- claude review 0: all findings ---')
                with open(self.log, 'a') as fh:
                    fh.write(self.line(3590, own, f'model-{name}')
                             + self.line(3591, other, 'model-other')
                             + self.line(3592, 999, 'model-nobody'))
                sup.scan_line('agrouter: selection: ' + SEL % 'printed-model')
                phase = [e for e in sup.state['events'] if e['kind'] == 'phase-start'][-1]
                self.assertEqual((phase['model']['model'], phase['via']),
                                 (f'model-{name}', 'agrouter log'))


class ProcessTree(unittest.TestCase):

    def test_the_tree_under_a_pid_from_the_process_table(self):
        table = '  1     0\n 10     1\n 11    10\n 12    11\n 20     1\n 13    10\nbad line\n'
        with unittest.mock.patch.object(common, 'run_quiet', return_value=(0, table)):
            self.assertEqual(routerlog.process_tree(10), {10, 11, 12, 13})
        with unittest.mock.patch.object(common, 'run_quiet', return_value=(1, 'no ps')):
            self.assertEqual(routerlog.process_tree(10), set())
        self.assertEqual(routerlog.process_tree(None), set())

    def table_call(self, windows, pwsh):
        env = {'PSModulePath': 'C:\\pwsh7', 'psmodulepath': 'x', 'KEEP': '1'}
        with unittest.mock.patch.object(common, 'WINDOWS', windows), \
                unittest.mock.patch.object(common.shutil, 'which',
                                           return_value='pwsh' if pwsh else None), \
                unittest.mock.patch.dict(os.environ, env, clear=True), \
                unittest.mock.patch.object(common, 'run_quiet',
                                           return_value=(0, '5 1\n')) as run:
            self.assertEqual(routerlog.process_table(), {5: 1})
        return run.call_args.args[0], run.call_args.kwargs

    def test_the_windows_table_runs_in_powershell_7_when_it_exists(self):
        argv, kwargs = self.table_call(windows=True, pwsh=True)
        self.assertEqual(argv[:4], ['pwsh', '-NoProfile', '-NonInteractive', '-Command'])
        self.assertIn('Win32_Process', argv[-1])
        self.assertIsNone(kwargs['env'])

    def test_the_windows_table_drops_psmodulepath_for_windows_powershell(self):
        argv, kwargs = self.table_call(windows=True, pwsh=False)
        self.assertEqual(argv[:4], ['powershell', '-NoProfile', '-NonInteractive', '-Command'])
        self.assertEqual(kwargs['env'], {'KEEP': '1'})

    def test_the_posix_table_stays_ps(self):
        argv, kwargs = self.table_call(windows=False, pwsh=True)
        self.assertEqual(argv, ['ps', '-A', '-o', 'pid=,ppid='])
        self.assertIsNone(kwargs['env'])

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

    def test_the_supervisor_records_the_pids_of_its_runner_only_while_it_runs(self):
        sup = unittest.mock.Mock(spec=['proc', 'router_log', 'sdir'])
        sup.proc.poll.return_value = None
        sup.proc.pid = 42
        sup.router_log.return_value = Path('agrouter.log')
        with unittest.mock.patch.object(routerlog, 'record_pids') as record:
            supervisor.Supervisor.record_router_pids(sup)
            sup.proc.poll.return_value = 0
            supervisor.Supervisor.record_router_pids(sup)
            sup.proc.poll.return_value = None
            sup.router_log.return_value = None
            supervisor.Supervisor.record_router_pids(sup)
        record.assert_called_once_with(sup.sdir, 42)


if __name__ == '__main__':
    unittest.main()
