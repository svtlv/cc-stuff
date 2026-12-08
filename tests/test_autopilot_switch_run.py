"""Story 6, "Done when": an account switch of the chat, with real processes.

The fake runner of test_autopilot works under a real supervisor. Then the chat changes its account
and runs its next watch. That watch must stop the runner and start the same command once on the new
account, with no wait and no repeated step. test_autopilot_switch has the other cases, in process.

Every test has its own temporary state folder, home and accounts, and signals only processes that
it started. No test needs a login, a model CLI, an `orca` command or an `ORCA_*` variable.
"""
import json
import os
from pathlib import Path
import shutil
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)
from autopilot_driver import common, flowwatch, sessioncarry  # noqa: E402
import test_autopilot_account as accounts  # noqa: E402  (modules: their tests do not run twice)
import test_autopilot_resume_kill as resumes  # noqa: E402

PLAN, REVIEWS = resumes.PLAN, resumes.REVIEWS


class StoryDoneWhen(resumes.SupervisorKilled):
    """A flow whose chat runs under account A. Each test moves the chat to another account."""

    WAIT_S, CLI_S = 15, 30

    def setUp(self):
        super().setUp()
        folders = [f for f in self.env['PATH'].split(os.pathsep)
                   if f and not shutil.which('orca', path=f)]
        self.env.update({name: None for name in os.environ if name.startswith('ORCA_')},
                        PATH=os.pathsep.join(folders))
        if not shutil.which('git', path=self.env['PATH']):
            self.skipTest('git and orca are in one folder of the PATH')
        for name in 'abc':
            self.log_in(name, f'uuid-{name}')
        self.chat('a')
        self.start_flow()

    # what the user does

    def log_in(self, name, uuid):
        """The Claude folder of an account, with the login of the user `uuid`."""
        (self.dir / name).mkdir(exist_ok=True)
        (self.dir / name / '.claude.json').write_text(
            json.dumps({'oauthAccount': {'accountUuid': uuid}}), encoding='utf-8')

    def chat(self, account, chat='chat-1', codex='codex-a'):
        """The chat `chat` runs each next command, under the Claude folder of this account."""
        self.env.update(CLAUDE_CODE_SESSION_ID=chat, CLAUDE_CONFIG_DIR=str(self.dir / account),
                        CODEX_HOME=str(self.dir / codex))

    def conversation(self):
        """The conversation file of the runner, relative to a Claude folder."""
        return Path('projects', sessioncarry.project_name(str(self.repo)),
                    'aaaaaaaa-1111-4111-8111-aaaaaaaaaaaa.jsonl')

    def converse(self, account):
        """The runner has a conversation now, in the Claude folder of this account. The fake
        runner records at each next start whether its own Claude folder holds it."""
        path = self.dir / account / self.conversation()
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({'type': 'user', 'cwd': str(self.repo)}) + '\n',
                        encoding='utf-8')

    def start_flow(self):
        self.flow = self.cli('flow', 'start', '--kind', 'simple', '--task', 'add caching')['flow']

    def run_plan(self):
        return self.start('run', '--plan', PLAN, '--flow', self.flow)

    # what the test sees

    def watch(self):
        """What `flow next` reports now."""
        return self.cli('flow', 'next', '--flow', self.flow, '--timeout', '0', '--json')

    def outcomes(self, out, old, new):
        """The sessions of the one switch that a report has, by id. old, new: its two accounts."""
        [switch] = out['switches']
        for key, name in (('old', old), ('new', new)):  # the text also has the login
            self.assertTrue(switch[key].startswith(f'{self.dir / name} (login '), switch[key])
        self.assertIn(f"ACCOUNT CHANGED: {switch['old']} → {switch['new']}",
                      flowwatch.flow_text(out))
        self.assertEqual(out['lost'], [])
        return {entry['session']: entry for entry in switch['sessions']}

    def moved(self, entry):
        """The folder of the new session, for the entry of a session that moved."""
        self.assertEqual(entry['outcome'], 'moved', entry['text'])
        new = self.state / 'sessions' / entry['new_session']
        self.assertEqual(self.at(new, 'restored')['session'], entry['session'])
        return new

    def follows(self, old, at, to='b', codex='codex-a'):
        """The watch moves the session `old`, which is at this point, from account A to `to`, and a
        second watch has nothing more to do; the folder of the new session."""
        outcomes = self.outcomes(self.watch(), 'a', to)
        self.assertEqual(list(outcomes), [old.name])
        self.assertEqual(outcomes[old.name]['at'], at)
        new = self.moved(outcomes[old.name])
        self.runs_again(old, new, orphan=False)
        self.ran_under(self.starts()[0], 'a')
        self.ran_under(self.starts()[1], to, codex)
        self.assertEqual(len(self.events(old, 'switch')), 1)  # one stop
        self.assertEqual(self.watch()['switches'], [])
        return new

    def ran_under(self, start, account, codex='codex-a'):
        """A runner started with the folders of this account."""
        self.assertEqual(start['account'], {'CLAUDE_CONFIG_DIR': str(self.dir / account),
                                            'CODEX_HOME': str(self.dir / codex)})

    def stays(self, old):
        """The session is the only one, and its runner still runs."""
        self.assertEqual(self.folders(), [old])
        self.assertEqual(self.st(old)['status'], 'running')
        [start] = self.starts()
        self.assertFalse(self.gone(start))
        return start

    def quota(self, status, source):
        """The quota probe of the chat gives this answer, with no model call."""
        out = self.cli('quota-probe', '--cli', 'claude')
        self.assertEqual((out['status'], out['source'], out['model_call']),
                         (status, source, False))

    # --- the same runner command starts once on the new account

    def test_switch_during_task_restarts_same_argv_once(self):
        self.env['FAKE_CARRIED'] = str(self.conversation())
        old = self.run_plan()
        self.at_task(old, 1)
        self.open('a')
        self.at(old, 'task-done', task=1)
        self.at_task(old, 2)
        self.converse('a')
        self.chat('b', 'chat-2', codex='codex-b')
        new = self.follows(old, 'Task 2: two', codex='codex-b')
        # the conversation was on the new account before the runner started again
        self.assertEqual([start['carried'] for start in self.starts()], [False, True])
        self.at_task(new, 2)
        self.open('b')
        self.at(new, 'task-done', task=2)
        self.open(*REVIEWS)
        st = self.ends(new, 'done')
        self.started_twice(old, new)
        self.assertEqual(self.commits(), ['init', 'work: a', 'work: b'])
        # neither the task that was done before the switch nor a restart
        self.assertEqual([e['task'] for e in self.events(new, 'task-start', 'task-done')], [2, 2])
        self.assertEqual(st['restarts'], [])

    def test_switch_during_review_round_restarts_same_argv_once(self):
        self.open('a', 'b')
        old = self.run_plan()
        self.at(old, 'phase-start', section=REVIEWS[0])
        self.chat('b', 'chat-2')
        new = self.follows(old, REVIEWS[0])
        self.at(new, 'phase-start', section=REVIEWS[0])
        self.open(*REVIEWS)
        self.ends(new, 'done')
        self.started_twice(old, new)
        self.assertEqual(self.commits(), ['init', 'work: a', 'work: b'])
        self.assertEqual(self.events(new, 'task-start', 'task-done', 'commit', 'restart'), [])

    def test_switch_during_planning_restarts_same_argv_once(self):
        old = self.start('plan', '--desc', 'add caching')  # no flow: `next` follows the switch
        self.prompt(old)
        self.assertNotIn('account_changed', self.cli('next', old.name, '--timeout', '0', '--json'))
        self.chat('b', 'chat-2')
        changed = self.cli('next', old.name, '--timeout', '0', '--json')['account_changed']
        self.assertIn('ACCOUNT CHANGED', changed['lines'][0])
        new = self.state / 'sessions' / changed['new_session']
        self.assertEqual(changed['next'], f'AP next {new.name} --catch-up')
        self.runs_again(old, new, orphan=False)
        for start, account in zip(self.starts(), 'ab'):
            self.ran_under(start, account)
        prompt = self.asks_again(old, new)
        self.cli('answer', new.name, '--choice', '2', '--prompt', str(prompt['id']))
        self.wait(lambda: (self.st(new).get('waiting') or {}).get('kind') == 'draft', 'the draft')
        self.assertNotIn('account_changed', self.cli('next', new.name, '--timeout', '0', '--json'))
        self.started_twice(old, new)

    def test_switch_with_no_limit_moves_sessions(self):
        old = {'run': self.run_plan(),
               'plan': self.start('plan', '--desc', 'add caching', '--flow', self.flow)}
        self.at_task(old['run'], 1)
        self.prompt(old['plan'])
        before = self.starts()
        self.chat('b', 'chat-2')
        outcomes = self.outcomes(self.watch(), 'a', 'b')
        self.assertEqual(sorted(outcomes), sorted(folder.name for folder in old.values()))
        new = {kind: self.moved(outcomes[folder.name]) for kind, folder in old.items()}
        self.at_task(new['run'], 1)
        self.asks_again(old['plan'], new['plan'])
        self.assertEqual(self.folders(), sorted([*old.values(), *new.values()]))
        after = self.starts()[2:]
        self.assertEqual(sorted(s['argv'] for s in after), sorted(s['argv'] for s in before))
        for start in after:
            [first] = [s for s in before if s['argv'] == start['argv']]
            self.assertNotIn(first['pid'], start['alive'])
            self.ran_under(start, 'b')
        for folder in self.folders():
            self.assertEqual(self.events(folder, 'limit'), [])
        self.assertEqual(self.watch()['switches'], [])

    def test_limited_session_of_profile_a_resumes_from_watch_of_profile_b(self):
        self.env['FAKE_MODE'] = 'limit-long'  # the reset of A is ten hours away
        old = self.run_plan()
        self.wait(lambda: self.st(old).get('status') == 'restarting', 'the limit wait')
        self.assertGreater(self.st(old)['next_attempt_at'], common.now() + 30000)
        self.quota('limited', 'limit-episode')
        self.chat('b', 'chat-2')
        records = self.dir / 'b' / 'projects' / 'catalog' / 'chat.jsonl'
        records.parent.mkdir(parents=True)
        records.write_text(accounts.claude_line('allowed') + '\n', encoding='utf-8')
        self.quota('free', 'disk-record')
        new = self.follows(old, 'run')  # the runner of A never came to a task
        st = self.ends(new, 'done')
        self.started_twice(old, new)
        self.assertIsNone(st.get('limit'))
        self.assertEqual(self.events(new, 'limit', 'limit-retry', 'restart'), [])
        self.assertEqual(self.decisions('waiting ', new), [])

    def test_queue_question_keeps_deadline_across_switch(self):
        def question():
            [path] = (self.state / 'flows' / self.flow / 'questions').glob('q*.json')  # only one
            return common.read_json(path)

        old = self.start('plan', '--desc', 'add caching', '--flow', self.flow)
        qid = self.cli('question', 'add', '--flow', self.flow, '--from', 'worker-1',
                       '--question', 'Which cache backend?', '--recommend', '1',
                       '--reason', 'it is fast', '--decision', 'question',
                       '--session', old.name, '--prompt', str(self.prompt(old)['id']))['qid']
        self.assertFalse(self.watch()['question']['replay'])
        self.cli('question', 'shown', qid)
        asked = question()
        self.chat('b')  # the same chat: only the switch gives the question again
        out = self.watch()
        new = self.moved(self.outcomes(out, 'a', 'b')[old.name])
        self.assertEqual((out['question']['qid'], out['question']['replay']), (qid, True))
        self.assertIn(' · REPLAY ', flowwatch.flow_text(out))
        self.runs_again(old, new, orphan=False)
        prompt = self.asks_again(old, new)
        self.wait(lambda: question()['prompt_id'] == prompt['id'], 'the question has its prompt')
        q = question()
        self.assertEqual((q['qid'], q['state'], q['session']), (qid, 'open', new.name))
        self.assertIsNotNone(asked['deadline'])
        self.assertEqual((q['shown'], q['deadline']), (asked['shown'], asked['deadline']))
        self.cli('question', 'answer', qid, '--choice', '2', '--by', 'user')
        self.wait(lambda: (self.st(new).get('waiting') or {}).get('kind') == 'draft', 'the draft')
        self.started_twice(old, new)
        logs = [(f / 'output.log').read_text(encoding='utf-8') for f in (old, new)]
        self.assertEqual([log.count('ANSWER: In-memory, local') for log in logs], [0, 1])

    def test_login_in_same_folder_moves_sessions(self):
        old = self.run_plan()
        self.at_task(old, 1)
        self.log_in('a', 'uuid-of-another-user')
        new = self.follows(old, 'Task 1: one', to='a')
        ids = [common.read_json(f / 'session.json')['account']['account_id'] for f in (old, new)]
        self.assertEqual(len({*ids, 'unknown'}), 3)
        self.at_task(new, 1)
        self.started_twice(old, new)

    # --- no session moves

    def test_unknown_account_id_is_no_switch(self):
        login = self.dir / 'c' / '.claude.json'
        known = login.read_text(encoding='utf-8')
        login.unlink()
        self.chat('c')
        self.start_flow()  # the chat and the session start with an unknown login
        old = self.run_plan()
        self.at_task(old, 1)
        for text in (known, '{', '{}', known):
            login.write_text(text, encoding='utf-8')
            self.assertEqual(self.watch()['switches'], [], text)
        login.unlink()
        self.assertEqual(self.watch()['switches'], [])
        self.ran_under(self.stays(old), 'c')

    def test_separate_runner_account_does_not_move(self):
        self.chat('c')  # only the runner: the chat itself stays on account A
        old = self.run_plan()
        self.at_task(old, 1)
        self.chat('b', 'chat-2')
        self.assertEqual(self.outcomes(self.watch(), 'a', 'b'), {})
        self.assertEqual(self.watch()['switches'], [])
        self.ran_under(self.stays(old), 'c')


if __name__ == '__main__':
    unittest.main()
