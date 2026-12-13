"""Autopilot 2 end to end: the driver commands in the order the orchestrator and its workers
run them, with the fake runner, temporary Git repositories, a bare remote and a fake gh.

One test process plays every role (inline mode): the orchestrator relays the head question
with `flow next`, `question shown` and `question answer`; a worker claims its stage, starts
runner sessions and watches them with `wait --worker`.
"""
import json
import os
from pathlib import Path
import shutil
import sys
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_ready  # noqa: E402
from test_autopilot import FAKE, python_tool  # noqa: E402
from test_autopilot_flows import DESIGN, DRIVER, git  # noqa: E402
from test_autopilot_steps import EPIC, PLAN, SMALL, EpicRepo  # noqa: E402

# the model CLIs the driver checks before a run: logged in, never the real ones
FAKE_MODEL_CLI = '''\
import json, sys
if '--version' in sys.argv:
    print('cli 0.169.0')
elif 'auth' in sys.argv:
    print(json.dumps({'loggedIn': True}))
else:
    print('No findings.')
'''
# the story that the first epic draft does not have yet
STORY_3 = ('### Story 3 — CoreAI wiring\n**Depends on:** 1, 2\n\n'
           '- **Done when:** the seeded setup runs through the new path.\n\n')
TERMINAL = ('done', 'failed', 'stopped')


class EndToEnd(EpicRepo):
    """The repository of EpicRepo (bare remote, fake gh) with the fake runner on the PATH.

    The fake runner commits its work (FAKE_MODE=commit), as the real runner does after each
    task, so publish has commits to push and design merge has a commit to merge.
    """

    def setUp(self):
        super().setUp()
        base = Path(self.tmp.name)
        fake = base / ('fake-cli.py' if os.name == 'nt' else 'fake-cli')
        fake.write_text(f'#!{sys.executable}\n' + FAKE, encoding='utf-8')
        fake.chmod(0o755)
        clis = base / 'model-clis'
        clis.mkdir()
        for name in ('claude', 'codex'):
            python_tool(clis / name, FAKE_MODEL_CLI)
        for var in ('TMUX', 'KITTY_LISTEN_ON', 'AUTOPILOT_WATCH_GAP_S', 'FAKE_FATAL'):
            self.env.pop(var, None)
        self.env.update(
            AUTOPILOT_CLI=str(fake), AUTOPILOT_BACKOFF='0', AUTOPILOT_NO_ROUTER='1',
            AUTOPILOT_LAUNCH_METHOD='popen',  # no test calls a real launchctl
            AUTOPILOT_SLEEP_GUARD='off',  # no test holds a real power assertion
            AUTOPILOT_LIMIT_MIN='1', AUTOPILOT_CODEX_LOGIN_OK='1', AUTOPILOT_TIMEOUTS='',
            AUTOPILOT_DRIVER_DIR=str(DRIVER.parent), FAKE_COUNTER=str(base / 'counter'),
            FAKE_MODE='commit', PATH=f"{clis}{os.pathsep}{self.env['PATH']}")
        # the default branch comes from the remote, whatever init.defaultBranch says
        git(self.repo, 'remote', 'set-head', 'origin', self.branch)
        self.started = []
        self.addCleanup(self.stop_sessions)

    # the worker role

    def launch(self, *args, cwd=None, env=None):
        """Start a runner session (plan, run or resume); the test stops it at the end."""
        out = self.ap(*args, cwd=cwd, env=env)
        self.assertIn('session', out, out)
        self.started.append(out['session'])
        return out

    def stop_sessions(self):
        for sid in self.started:
            self.ap('stop', sid, ok=False)

    def until(self, sid, status, since=0, worker=None):
        """Watch a session as its worker (wait --worker) until it reaches status."""
        deadline, rep = time.time() + 60, None
        watcher = ['--worker', worker] if worker else []
        while time.time() < deadline:
            rep = self.ap('wait', sid, '--timeout', '20', '--since', str(since), *watcher)
            if rep['status'] == status:
                return rep
            if rep['status'] in TERMINAL:
                break
            since = rep['seq']
        self.fail(f'{sid} never reached {status}: {rep}')

    def ask(self, flow, worker, sid, prompt, question, recommend, decision, reason='x'):
        """A worker sends the open prompt of its session to the queue."""
        return self.ap('question', 'add', '--flow', flow, '--from', worker, '--session', sid,
                       '--prompt', str(prompt['id']), '--question', question, '--recommend',
                       str(recommend), '--reason', reason, '--decision', decision)

    def story(self, flow, sid, env=None):
        """A story worker: claim, the story worktree from the epic, its plan, then the run."""
        worker = f'story-{sid}'
        self.ap('flow', 'claim', '--flow', flow, '--worker', worker, '--stage', 'run',
                '--step', sid)
        opened = self.ap('design', 'worktree', sid, '--flow', flow, '--worker', worker)
        wt = Path(opened['worktree'])
        plan = f'docs/plans/20261201-story-{sid}.md'
        (wt / plan).parent.mkdir(parents=True, exist_ok=True)
        (wt / plan).write_text(PLAN.replace('Crawler catalog', f'Story {sid}'), encoding='utf-8')
        run = self.launch('run', '--plan', plan, '--flow', flow, '--step', sid, cwd=wt,
                          env=env)
        self.assertEqual(run['step'], sid)
        return {'worker': worker, 'wt': wt, 'run': run['session'], 'opened': opened}

    def publish_and_merge(self, flow, sid, worker, wt, run):
        """The end of a story: its published commit merged into the epic, the claim ended."""
        pub = self.ap('publish', run, '--worker', worker, cwd=wt)
        self.assertEqual((pub['base'], pub['step'], pub['pushed']), (EPIC, sid, True))
        self.assertEqual(pub['published_sha'], self.remote_sha(pub['branch']))
        merged = self.ap('design', 'merge', sid, '--flow', flow, '--worker', worker)
        self.assertEqual((merged['state'], merged['merged']), ('done', True))
        self.ap('flow', 'release', '--flow', flow, '--worker', worker)
        return pub, merged

    # the orchestrator role

    def relay(self, flow, qid, *answer, env=None):
        """flow next returns the head question; show it, then answer it as the user."""
        out = self.ap('flow', 'next', '--flow', flow, '--timeout', '10', '--json', env=env)
        q = out['question']
        self.assertEqual((q['qid'], q['head']), (qid, True), out)
        self.assertTrue(self.ap('question', 'shown', qid, env=env)['shown'])
        return q, self.ap('question', 'answer', qid, *answer, '--by', 'user', env=env)

    def stored(self, flow, qid):
        """The question file of the queue (its deadline is not in the printed view)."""
        path = self.state / 'flows' / flow / 'questions' / f"{qid.rsplit('.', 1)[1]}.json"
        return json.loads(path.read_text(encoding='utf-8'))

    def session_meta(self, sid):
        path = self.state / 'sessions' / sid / 'session.json'
        return json.loads(path.read_text(encoding='utf-8'))


class WorkerFlow(EndToEnd):
    """EndToEnd on the old worker path: `driver_steps = off`, so no conductor starts and the test
    plays the orchestrator and its workers."""

    def setUp(self):
        super().setUp()
        autopilot_ready.driver_off(self.env['AUTOPILOT_CONFIG'])


class SimpleFlow(WorkerFlow):

    def test_simple_flow_from_the_plan_to_the_report(self):
        flow = self.ap('flow', 'start', '--kind', 'simple', '--task', 'add caching')['flow']
        claim = self.ap('flow', 'claim', '--flow', flow, '--worker', 'simple-1', '--stage', 'plan')
        self.assertEqual((claim['stage'], claim['restarts']), ('plan', 0))
        sid = self.launch('plan', '--desc', 'add caching', '--flow', flow)['session']
        # the planner asks: the worker sends the prompt to the queue, which owns its timer
        rep = self.until(sid, 'waiting', worker='simple-1')
        self.assertEqual(rep['waiting']['kind'], 'question')
        self.assertAlmostEqual(rep['waiting']['deadline'] - rep['waiting']['asked_at'], 1800,
                               delta=5)  # only the safety deadline
        q = self.ask(flow, 'simple-1', sid, rep['waiting'], 'Which cache backend?', 2,
                     'question', 'no new service')
        shown, got = self.relay(flow, q['qid'], '--choice', '2')
        self.assertEqual((shown['session'], shown['recommended']), (sid, 'In-memory, local'))
        self.assertEqual((got['state'], got['sent']), ('answered', True))
        # the plan draft goes the same way
        rep = self.until(sid, 'waiting', rep['seq'], worker='simple-1')
        self.assertEqual(rep['waiting']['kind'], 'draft')
        draft = self.ask(flow, 'simple-1', sid, rep['waiting'], 'Accept the plan draft?', 1,
                         'draft', 'it covers the task')
        self.relay(flow, draft['qid'], '--action', 'accept')
        self.until(sid, 'done', rep['seq'], worker='simple-1')
        log = (self.state / 'sessions' / sid / 'output.log').read_text(encoding='utf-8')
        self.assertIn('ANSWER: In-memory, local', log)
        plan = 'docs/plans/cache.md'
        self.assertTrue((self.repo / plan).is_file())
        # the decision to implement is the orchestrator's own question
        decide = self.ap('question', 'add', '--flow', flow, '--from', 'orchestrator', '--kind',
                         'yesno', '--question', 'Implement the plan now?', '--recommend', '1',
                         '--reason', 'the plan is small', '--decision', 'decide')
        self.relay(flow, decide['qid'], '--choice', '1')
        # run in a new worktree: the plan moves there with its own commit
        self.ap('flow', 'claim', '--flow', flow, '--worker', 'simple-1', '--stage', 'run')
        run = self.launch('run', '--plan', plan, '--flow', flow, '--new-worktree')['session']
        wt = self.session_meta(run)['worktree']
        self.assertFalse((self.repo / plan).exists())
        self.until(run, 'done', worker='simple-1')
        self.assertEqual(git(wt['path'], 'log', '-1', '--format=%s'), 'Task 1: cache')
        self.ap('flow', 'claim', '--flow', flow, '--worker', 'simple-1', '--stage', 'publish')
        pub = self.ap('publish', run, '--worker', 'simple-1')
        self.assertEqual((pub['branch'], pub['base'], pub['pushed'], pub['commits']),
                         (wt['branch'], self.branch, True, 2))
        self.assertEqual((pub['pr']['created'], pub['pr']['draft']), (True, False))
        self.assertEqual(self.remote_sha(wt['branch']), git(wt['path'], 'rev-parse', 'HEAD'))
        create = self.gh()[-1]
        self.assertEqual((create[:2], create[create.index('--base') + 1]),
                         (['pr', 'create'], self.branch))
        self.ap('flow', 'release', '--flow', flow, '--worker', 'simple-1')
        # the report: both sessions, the relayed questions, the published branch; no epic
        report = self.ap('report', '--flow', flow)
        self.assertEqual([s['session'] for s in report['sessions']], [sid, run])
        self.assertEqual([(x['decision'], x['answer'], x['by']) for x in report['questions']],
                         [('question', 'In-memory, local', 'user'), ('draft', 'accept', 'user'),
                          ('decide', 'yes', 'user')])
        self.assertEqual((report['design'], report['steps'], report['backlog']), (None, [], []))
        self.assertEqual((report['git']['branch'], report['git']['base']),
                         (wt['branch'], self.branch))
        self.assertEqual(report['git']['published'],
                         f"Opened pull request {pub['pr']['url']} ({wt['branch']} into "
                         f'{self.branch})')
        self.assertIn('planning never starts implementation by itself',
                      [d['reason'] for d in report['without_user']])
        status = self.ap('flow', 'status', '--flow', flow)
        self.assertEqual([(c['worker'], c['state']) for c in status['claims']],
                         [('simple-1', 'released')])


class ComplexFlow(WorkerFlow):

    def test_complex_flow_with_parallel_stories_a_dependent_story_and_the_final_pr(self):
        self.write(DESIGN, SMALL)
        flow = self.ap('flow', 'start', '--kind', 'complex', '--task',
                       'build the digest platform')['flow']
        review = self.ap('question', 'add', '--flow', flow, '--from', 'orchestrator',
                         '--question', 'Start the stories of this epic?', '--approve-design',
                         DESIGN, '--recommend', '1', '--reason', 'the epic is ready',
                         '--decision', 'design')
        self.relay(flow, review['qid'], '--choice', '1')
        start = self.ap('design', 'start', DESIGN, '--flow', flow)
        self.assertEqual((start['epic'], start['ready'], start['pushed']), (EPIC, ['1', '2'], True))
        epic = Path(start['worktree'])
        # stories 1 and 2 have no dependency: both run at the same time in their own worktree
        one, two = self.story(flow, '1'), self.story(flow, '2')
        self.assertEqual(self.states(flow), {'1': 'running', '2': 'running', '3': 'queued'})
        self.assertNotEqual(one['wt'], two['wt'])
        for s in (one, two):
            self.assertEqual(s['opened']['forked_from'], git(epic, 'rev-parse', EPIC))
            self.until(s['run'], 'done', worker=s['worker'])
        for sid, s in (('1', one), ('2', two)):
            _, merged = self.publish_and_merge(flow, sid, s['worker'], s['wt'], s['run'])
        self.assertEqual(merged['ready'], ['3'])
        self.assertEqual(self.remote_sha(EPIC), git(epic, 'rev-parse', EPIC))
        # the orchestrator hears of both merges and of the runs of each story
        watch = self.ap('flow', 'next', '--flow', flow, '--timeout', '10', '--json')
        self.assertEqual(sorted((c['step'], c['to']) for c in watch['steps_changed']),
                         [('1', 'done'), ('2', 'done')])
        tags = {line.split(']')[0] + ']' for line in watch['updates']}
        self.assertTrue({'[Story 1: Crawler catalog · run]',
                         '[Story 2: Digest setups · run]'} <= tags, watch['updates'])
        # story 3 needs both: it starts from the merged head and has the work of both
        three = self.story(flow, '3')
        self.assertEqual(three['opened']['forked_from'], git(epic, 'rev-parse', EPIC))
        for name in ('src/20261201-story-1.py', 'src/20261201-story-2.py'):
            self.assertTrue((three['wt'] / name).is_file(), name)
        self.until(three['run'], 'done', worker='story-3')
        _, merged = self.publish_and_merge(flow, '3', 'story-3', three['wt'], three['run'])
        self.assertEqual(merged['ready'], [])
        # the final pull request of the epic into the base branch: no draft, every story is done
        body = Path(self.tmp.name) / 'epic-body.md'
        body.write_text('The digest platform, three stories.\n', encoding='utf-8')
        final = self.ap('design', 'publish', '--flow', flow, '--body-file', str(body))
        self.assertEqual((final['draft'], final['base']), (False, self.branch))
        create = self.gh()[-1]
        self.assertEqual((create[:2], create[create.index('--base') + 1],
                          create[create.index('--head') + 1]),
                         (['pr', 'create'], self.branch, EPIC))
        self.assertNotIn('--draft', create)
        # the report: the epic line, the story table and the Git summary of epic/<slug>
        report = self.ap('report', '--flow', flow)
        moved = f'docs/designs/completed/{Path(DESIGN).name}'  # the publish ends the epic
        self.assertEqual((report['design']['path'], report['design']['branch'],
                          report['design']['pr']), (moved, EPIC, final['pr']['url']))
        self.assertEqual([(s['id'], s['state'], s['sessions']) for s in report['steps']],
                         [('1', 'done', [one['run']]), ('2', 'done', [two['run']]),
                          ('3', 'done', [three['run']])])
        self.assertTrue(all(s['pr'] for s in report['steps']))
        self.assertEqual((report['git']['branch'], report['git']['base']), (EPIC, self.branch))
        self.assertEqual(report['git']['published'], f"Opened pull request {final['pr']['url']}")
        merges = [c for c in report['git']['commits'] if ' Merge story ' in c]
        self.assertEqual(len(merges), 3, report['git']['commits'])
        self.assertEqual([(q['decision'], q['by']) for q in report['questions']],
                         [('design', 'user')])

    def test_recovery_after_a_lost_worker_resumes_the_story_session(self):
        self.write(DESIGN, SMALL)
        flow = self.ap('flow', 'start', '--kind', 'complex', '--task',
                       'build the digest platform')['flow']
        self.approve(flow)
        self.ap('design', 'start', DESIGN, '--flow', flow)
        # the run of story 1 fails, and its worker is gone: it renews no lease any more
        first = self.story(flow, '1', env=dict(self.env, FAKE_FATAL='1'))
        self.until(first['run'], 'failed', worker='story-1')
        time.sleep(1.5)
        gap = dict(self.env, AUTOPILOT_WATCH_GAP_S='1')
        watch = self.ap('flow', 'next', '--flow', flow, '--timeout', '10', '--json', env=gap)
        self.assertEqual([(w['worker'], w['stage'], w['step']) for w in watch['lapsed']],
                         [('story-1', 'run', '1')])
        # the orchestrator starts a new worker: its claim replaces the lost one
        claim = self.ap('flow', 'claim', '--flow', flow, '--worker', 'story-1b', '--stage',
                        'run', '--step', '1')
        self.assertEqual((claim['replaced'], claim['restarts']), (['story-1'], 1))
        status = self.ap('flow', 'status', '--flow', flow)
        self.assertEqual(status['restarts'], {'run:1': 1})
        self.assertEqual({c['worker']: (c['state'], c['restarts']) for c in status['claims']},
                         {'story-1': ('lost', 0), 'story-1b': ('active', 1)})
        # the new worker resumes the failed story session: the replacement keeps its step
        resumed = self.launch('resume', first['run'])
        self.assertEqual(resumed['step'], '1')
        meta = self.session_meta(resumed['session'])
        self.assertEqual((meta['step'], meta['flow'], meta['design']), ('1', flow, DESIGN))
        self.assertEqual(Path(meta['repo']).resolve(), first['wt'].resolve())
        self.assertEqual(self.flow_json(flow)['steps']['1']['session'], resumed['session'])
        self.until(resumed['session'], 'done', worker='story-1b')
        self.publish_and_merge(flow, '1', 'story-1b', first['wt'], resumed['session'])
        report = self.ap('report', '--flow', flow)
        self.assertEqual(report['steps'][0]['sessions'], [first['run'], resumed['session']])
        self.assertEqual(report['steps'][0]['state'], 'done')


class DecisionsBeforeAnyRunner(WorkerFlow):

    def test_triage_design_and_review_then_a_new_chat_takes_over_an_open_question(self):
        self.env['CLAUDE_CODE_SESSION_ID'] = 'chat-1'
        chat2 = dict(self.env, CLAUDE_CODE_SESSION_ID='chat-2')
        start = self.ap('flow', 'start', '--task', 'build the digest platform')
        flow, flow_dir = start['flow'], Path(start['flow_dir'])
        self.assertEqual((start['kind'], start['stage']), ('pending', 'triage'))
        # triage: one story or an epic, answered by the user
        triage = self.ap('question', 'add', '--flow', flow, '--from', 'orchestrator',
                         '--question', 'One story or an epic?', '--option', 'one story',
                         '--option', 'an epic', '--recommend', '2', '--reason',
                         'two parts that can run in parallel', '--decision', 'triage')
        _, got = self.relay(flow, triage['qid'], '--choice', '2')
        self.assertEqual(got['answer']['summary'], 'an epic')
        kind = self.ap('flow', 'kind', '--flow', flow, '--kind', 'complex', '--reason', 'an epic')
        self.assertEqual(kind['stage'], 'design')
        # the design worker: a critical question through the queue, a trivial one logged
        self.ap('flow', 'claim', '--flow', flow, '--worker', 'design-1', '--stage', 'design')
        q = self.ap('question', 'add', '--flow', flow, '--from', 'design-1', '--question',
                    'Which service owns the sources?', '--option', 'The crawler', '--option',
                    'A new catalog service', '--recommend', '1', '--reason', 'no new service',
                    '--decision', 'question')
        self.relay(flow, q['qid'], '--choice', '1')
        self.ap('log', '--flow', flow, '--kind', 'decision', '--by', 'agent', '--text',
                'story names → the service names', '--reason',
                'trivial: the codebase names them so')
        # draft 1 is revised, draft 2 is accepted; the epic file comes only after accept
        drafts = [flow_dir / 'epic-draft-1.md', flow_dir / 'epic-draft-2.md']
        texts = [SMALL.replace(STORY_3, ''), SMALL]
        self.assertNotEqual(texts[0], texts[1])
        answers = [('--action', 'revise', '--text', 'add a story that wires both into CoreAI'),
                   ('--action', 'accept')]
        for path, text, answer in zip(drafts, texts, answers):
            path.write_text(text, encoding='utf-8')
            check = self.ap('design', 'check', str(path), '--flow', flow, '--worker', 'design-1')
            self.assertEqual(check['verdict'], 'ready', check['problems'])
            d = self.ap('question', 'add', '--flow', flow, '--from', 'design-1', '--kind',
                        'draft', '--question', 'Accept the epic draft?', '--recommend', '1',
                        '--reason', 'it settles every critical question', '--decision',
                        'design', '--details-file', str(path))
            self.assertFalse((self.repo / DESIGN).exists())
            _, got = self.relay(flow, d['qid'], *answer)
            self.assertEqual(got['answer']['action'], answer[1])
        self.write(DESIGN, '')
        shutil.copyfile(drafts[1], self.repo / DESIGN)
        check = self.ap('design', 'check', DESIGN, '--flow', flow, '--worker', 'design-1')
        self.assertEqual([s['id'] for s in check['steps']], ['1', '2', '3'])
        self.ap('flow', 'release', '--flow', flow, '--worker', 'design-1')
        # the design review: a yes records the revision that design start takes
        review = self.ap('question', 'add', '--flow', flow, '--from', 'orchestrator',
                         '--question', 'Start the stories of this epic?', '--approve-design',
                         DESIGN, '--recommend', '1', '--reason', 'the epic is ready',
                         '--decision', 'design')
        _, got = self.relay(flow, review['qid'], '--choice', '1')
        self.assertEqual(got['accepted']['blob'],
                         git(self.repo, 'hash-object', '--no-filters', DESIGN))
        self.assertEqual(self.ap('design', 'start', DESIGN, '--flow', flow)['ready'], ['1', '2'])
        # story 1 plans; its planner asks, and the head question is shown to chat-1
        self.ap('flow', 'claim', '--flow', flow, '--worker', 'story-1', '--stage', 'plan',
                '--step', '1')
        wt = Path(self.ap('design', 'worktree', '1', '--flow', flow, '--worker',
                          'story-1')['worktree'])
        sid = self.launch('plan', '--flow', flow, '--step', '1', cwd=wt)['session']
        rep = self.until(sid, 'waiting', worker='story-1')
        q = self.ask(flow, 'story-1', sid, rep['waiting'], 'Which cache backend?', 2,
                     'question', 'no new service')
        self.assertEqual(q['story'], 'Story 1: Crawler catalog')
        out = self.ap('flow', 'next', '--flow', flow, '--timeout', '10', '--json')
        self.assertEqual((out['question']['qid'], out['question']['replay']), (q['qid'], False))
        self.ap('question', 'shown', q['qid'])
        deadline = self.stored(flow, q['qid'])['deadline']
        self.assertIsNotNone(deadline)
        # chat-1 is lost; chat-2 finds the flow and gets the same head with the same deadline
        listed = self.ap('flow', 'list', env=chat2)
        found = {f['flow']: f for f in listed['flows']}
        self.assertTrue(found[flow]['active'])
        self.assertEqual((found[flow]['head'], found[flow]['open_questions']), (q['qid'], 1))
        out = self.ap('flow', 'next', '--flow', flow, '--timeout', '10', '--json', env=chat2)
        head = out['question']
        self.assertEqual((head['qid'], head['replay'], head['shown']), (q['qid'], True, True))
        self.assertLessEqual(head['auto_answer_in_s'], 600)
        again = self.ap('question', 'shown', q['qid'], env=chat2)
        self.assertTrue(again['already_shown'])
        self.assertEqual(self.stored(flow, q['qid'])['deadline'], deadline)
        self.assertEqual(self.flow_json(flow)['owner'], 'chat-2')
        # the answer of chat-2 reaches the prompt of the story session
        got = self.ap('question', 'answer', q['qid'], '--choice', '2', '--by', 'user', env=chat2)
        self.assertEqual((got['state'], got['sent']), ('answered', True))
        rep = self.until(sid, 'waiting', rep['seq'], worker='story-1')
        self.assertEqual(rep['waiting']['kind'], 'draft')
        log = (self.state / 'sessions' / sid / 'output.log').read_text(encoding='utf-8')
        self.assertIn('ANSWER: In-memory, local', log)
        # the report has every decision made before the runner, with who made it
        report = self.ap('report', '--flow', flow)
        self.assertEqual([(x['decision'], x['by']) for x in report['questions']],
                         [('triage', 'user'), ('question', 'user'), ('design', 'user'),
                          ('design', 'user'), ('design', 'user'), ('question', 'user')])
        self.assertIn('story names → the service names',
                      [d.get('text') for d in report['decisions']])


if __name__ == '__main__':
    unittest.main()
