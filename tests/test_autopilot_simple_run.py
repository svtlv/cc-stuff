"""conductsimple: the stages `run` and `publish` of a SIMPLE flow, and its end (Story 15).

The classes start no process but Git and the fakes of `ssh` and `gh`. They call `Conductor.step` in
this process over a flow that started with a plan file, after the user chose a place. The run
command is the real one (`runcmd.start_simple_run`) and the new worktree is a real Git worktree.
Only `sessions.launch_session` is a fake for a run: it writes the session folder by hand, as the
supervisor does, and the test does the work of the runner (`work`) and ends the session. The publish
is the real one too, with the bare remote and the fake `gh` of test_autopilot_steps.

The cases with a real runner are in test_autopilot_conductor_simple_proc, and the kill of a real
conductor in its publish is in test_autopilot_simple_run_proc (INTEGRATION of scripts/run_tests.py).
"""
import argparse
import contextlib
import io
import os
from pathlib import Path
import socket
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402  (the state mirror and the watchdog are off in tests)
from autopilot_driver import (  # noqa: E402
    cli, common, conductend, conductfail, conductheal, conductpush, conductrec, conductsimple,
    conductstory, flowdone, flows, publish, questions, remotes, runcmd, sessions, simpleexplain, simplestory,
    supervisor, timing)
from autopilot_driver.place import implementation_place, plan_branch  # noqa: E402
import test_autopilot_simple_decide as decide_tests  # noqa: E402  (no test runs twice)
import test_autopilot_steps as step_tests  # noqa: E402
from test_autopilot_conductor_fail import REVIEW_LIMIT  # noqa: E402
from test_autopilot_conductor_prompt import CHOICE, FakeProc, Killed  # noqa: E402
from test_autopilot_conductor_simple import NO_TASKS, PLAN_REL, PLAN_TEXT  # noqa: E402
from test_autopilot_flows import git  # noqa: E402

REAL_RESERVED = sessions.launch_reserved  # before a fixture patches it
HERE, WORKTREE = 'Implement in a new branch', 'Implement in a new worktree'
ARCHIVED = 'docs/plans/completed/20261210-cache.md'
TASK_ROW = '| 1 | one | done |'  # in the text of the request: the runner did each box


def run_parser():
    parser = argparse.ArgumentParser()
    runcmd.add_parser(parser.add_subparsers(dest='cmd', required=True))
    return parser


class RunCase(decide_tests.DecideCase):
    """A SIMPLE flow with the implement question, the real run command and a fake launch."""

    CLI_ARGS = []

    def setUp(self):
        super().setUp()
        self.runs, self.refusal, self.clock = [], None, common.now()
        for name, value in (('launch_reserved', self.reserved), ('launch_session', self.fake_run)):
            patcher = mock.patch.object(sessions, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.edit_flow_json(self.flow, cli_args=self.CLI_ARGS)

    # the fakes ----------------------------------------------------------------------------------

    def reserved(self, sid, kind, *args, **kw):
        return (REAL_RESERVED if kind == 'run' else self.launch)(sid, kind, *args, **kw)

    def fake_run(self, kind, target, cli_args, max_restarts, flow, extra, prompt, sid=None):
        """`sessions.launch_session` of a run: a session folder whose runner works."""
        self.runs.append({'target': target, 'cli_args': list(cli_args), 'cwd': os.getcwd(),
                          'kind': kind, 'restarts': max_restarts})
        if self.refusal:
            common.die(self.refusal)
        return self.write_run(sid or sessions.new_session_id(kind), target, os.getcwd(),
                              cli_args=list(cli_args), **(extra or {}))

    def write_run(self, name, target, repo, **meta):
        self.clock += 1  # each session is newer than the one before it
        sdir = self.make_session(
            self.flow, name, kind='run', target=target, created=self.clock,
            repo=repo, argv=['ralphex', *meta.get('cli_args', ()), target],
            start_branch=git(repo, 'branch', '--show-current'), policy=timing.load_policy(),
            **meta)
        return sessions.session_result(sdir, self.meta(name), common.read_json(sdir / 'state.json'))

    # helpers ------------------------------------------------------------------------------------

    def place(self, option):
        """The user takes this place; the next pass starts the run."""
        self.question()
        self.choose(option)
        self.steps(1)
        self.assertEqual(self.story()['stage'], 'run')

    def to_run(self, option=WORKTREE):
        """The run session in this place, and its folder."""
        self.place(option)
        self.steps(1)
        run = self.story()['run_session']
        return run, Path(self.meta(run)['repo'])

    def end_run(self, run, status='done', **fields):
        self.end_session(status, self.folder(run), **fields)

    def work(self, run, archive=True):
        """What the runner does: its branch, a commit, the plan in completed/; it ends done."""
        meta = self.meta(run)
        folder = Path(meta['repo'])
        if not meta.get('worktree'):
            git(folder, 'checkout', '-q', '-b', plan_branch(meta))
        (folder / 'cache.py').write_text('cache = {}\n', encoding='utf-8')
        self.write_plan(PLAN_TEXT.replace('- [ ]', '- [x]'), folder / PLAN_REL)
        if archive:
            (folder / ARCHIVED).parent.mkdir(parents=True, exist_ok=True)
            (folder / PLAN_REL).rename(folder / ARCHIVED)
        git(folder, 'add', '-A')
        git(folder, 'commit', '-qm', 'feat: add the cache')
        self.end_run(run)

    def replacement(self, old):
        """A new run of the same plan (no resume): the one that the limit rule starts."""
        meta, name = self.meta(old), sessions.new_session_id('run')
        self.write_run(name, meta['target'], meta['repo'],
                       **({'worktree': meta['worktree']} if meta.get('worktree') else {}))
        return name

    def resume(self, old):
        """`AP resume` of a run: a new session with `restore_from`."""
        meta, name = self.meta(old), sessions.new_session_id('run')
        self.write_run(name, meta['target'], meta['repo'], restore_from=old,
                       **({'worktree': meta['worktree']} if meta.get('worktree') else {}))
        return name

    def worktrees(self):
        """The folders of the Git worktrees beside the repository of the flow."""
        lines = git(self.repo, 'worktree', 'list', '--porcelain').splitlines()
        return [str(Path(line[9:])) for line in lines if line.startswith('worktree ')][1:]  # C:/x is C:\\x

    def assert_home(self):
        """The conductor is in the repository of the flow."""
        self.assertEqual(Path.cwd().resolve(), self.repo.resolve())

    def info(self):
        return flows.load_flow(self.flow)

    def done_notes(self):
        return self.flow_entries(kind='note', text='the flow is done')

    def assert_done(self, out):
        self.assertEqual((out['conductor'], self.record()['state'], self.info()['state']),
                         ('done', 'done', 'done'))
        self.assertEqual(len(self.done_notes()), 1)
        self.assertNotEqual(self.claim().get('state'), 'active')


class Tokens(decide_tests.DecideCase):
    """The argument tokens of `AP place` go through the parser of `AP run`."""

    def parsed(self, tokens):
        args = run_parser().parse_args(['run', '--plan', PLAN_REL, '--flow', self.flow, *tokens])
        return {k: v for k, v in vars(args).items() if k not in ('cmd', 'fn')}

    def test_each_token_gives_a_namespace_with_every_default(self):
        defaults = {'plan': PLAN_REL, 'flow': self.flow, 'max_restarts': 5, 'force': False,
                    'new_worktree': False, 'worktree_path': None, 'branch': None, 'step': None}
        self.assertEqual(self.parsed([]), defaults)
        place = implementation_place(self.repo, plan=self.repo / PLAN_REL, branch_name='my/cache')
        worktree, here = (o['run_args'] for o in place['options'])
        path = next(o['path'] for o in place['options'] if o['path'])
        self.assertEqual(worktree,
                         ['--new-worktree', '--branch', 'my/cache', '--worktree-path', path])
        self.assertEqual(self.parsed(worktree), {
            **defaults, 'new_worktree': True, 'branch': 'my/cache', 'worktree_path': path})
        self.assertEqual(self.parsed(here), {**defaults, 'branch': 'my/cache'})

    def test_the_run_command_gets_the_same_namespace(self):
        seen = []

        def cmd_run(args):
            seen.append(vars(args))
            common.emit({'session': 's-1'})
        with mock.patch.object(runcmd, 'cmd_run', cmd_run), \
                contextlib.redirect_stdout(io.StringIO()):
            out = runcmd.start_simple_run(self.flow, PLAN_REL, ['--branch', 'x'], ['--codex'])
        self.assertEqual(out, {'session': 's-1'})
        parsed = {k: v for k, v in seen[0].items() if k not in ('cmd', 'fn', 'cli_args')}
        self.assertEqual(parsed, self.parsed(['--branch', 'x']))
        self.assertEqual(seen[0]['cli_args'], ['--codex'])

    def test_an_unknown_token_is_a_refusal_and_no_end_of_the_process(self):
        with contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()), \
                self.assertRaisesRegex(flows.FlowError, 'refused its arguments'):
            runcmd.start_simple_run(self.flow, PLAN_REL, ['--no-such-flag'])


class Run(RunCase):
    """The stage `run`."""

    CLI_ARGS = ['--codex', '--wait=1h']

    def test_the_run_in_a_new_worktree(self):
        run, folder = self.to_run()
        self.assertEqual([str(folder)], self.worktrees())
        self.assertEqual(self.runs, [{'target': PLAN_REL, 'cwd': str(folder), 'kind': 'run',
                                      'restarts': 5, 'cli_args': [
                                          '--codex', '--wait=1h', '--branch', 'feature/cache']}])
        self.assertTrue((folder / PLAN_REL).is_file())
        self.assertFalse((self.repo / PLAN_REL).exists())
        self.assertEqual(self.info()['run']['path'], str(folder))
        self.assert_home()
        self.assertEqual((self.claim()['stage'], self.claim()['state']), ('run', 'active'))
        self.assertEqual(self.lease(run)['pid'], os.getpid())
        self.assertIn(f'the conductor started the run {run} of the flow', self.notes())
        self.steps(2)  # the runner works: nothing changes
        self.assertEqual((len(self.runs), self.story()['run_session']), (1, run))
        self.assertEqual((self.record()['state'], self.asks()), ('waiting', []))

    def test_the_run_here(self):
        run, folder = self.to_run(HERE)
        self.assertEqual(folder.resolve(), self.repo.resolve())
        self.assertEqual((self.worktrees(), len(self.runs)), ([], 1))
        self.assertEqual(self.runs[0]['cli_args'],
                         ['--codex', '--wait=1h', '--branch', 'feature/cache'])
        self.assertEqual(self.meta(run)['start_branch'], 'master')
        self.assertNotIn('run', {k for k, v in self.info().items() if v})

    def test_a_done_run_goes_to_the_publish_once(self):
        run, _ = self.to_run()
        self.work(run)
        self.steps(2)  # `AUTOPILOT_END_STAGES=off` of the fence holds the publish
        self.assertEqual((self.story()['stage'], self.story()['published']), ('publish', None))
        self.assertEqual(self.claim()['stage'], 'publish')
        self.assertIsNone(self.lease(run)['pid'])
        self.assertIn(f'the run {run} of the flow is done: the conductor publishes it',
                      self.notes())
        self.assertEqual((len(self.runs), self.asks()), (1, []))

    def test_a_refused_run_asks_and_try_again_starts_it(self):
        self.refusal = 'session already active for this target: s-1'
        self.place(WORKTREE)
        self.steps(1)
        [q] = self.asks()
        self.assertEqual((q['question'], q['options']), (
            simplestory.ask_text('run-start', self.flow), ['Stop the flow', 'Try again']))
        [entry] = self.flow_entries(
            kind='note', text='the conductor could not start the run of the flow')
        self.assertIn('session already active', entry['reason'])
        self.assert_home()  # the command was in the new worktree when it stopped
        self.assertEqual(len(self.worktrees()), 1)
        self.refusal = None
        self.answer(q, 'Try again')
        self.steps(2)
        run = self.story()['run_session']
        self.assertEqual((len(self.worktrees()), len(self.runs)), (1, 2))  # the journal went on
        self.assertEqual(self.meta(run)['repo'], self.worktrees()[0])
        self.assert_home()

    def test_plan_again_after_a_refused_run_plans_in_the_flow_repository(self):
        self.refusal = 'no runner'
        self.place(WORKTREE)
        self.steps(1)
        conductrec.update_story(self.flow, simplestory.SIMPLE_ID, stage='plan',
                                              ask=None)
        self.given(NO_TASKS)
        self.steps(1)
        self.answer(self.asks()[-1], 'Plan again')
        self.steps(2)
        self.assertEqual([p['cwd'] for p in self.plans], [self.repo.resolve()])

    def test_a_kill_before_the_record_gives_no_second_run(self):
        for option in (HERE, WORKTREE):
            with self.subTest(option):
                self.place(option) if not self.runs else conductrec.update_story(
                    self.flow, simplestory.SIMPLE_ID, run_session=None)
                count = len(self.runs) or 1
                self.kill_on('run_session')
                with self.assertRaises(Killed):
                    self.step()
                self.new_conductor()
                self.steps(1)
                run = self.story()['run_session']
                self.assertEqual(len(self.runs), count)
                self.assertIn(f'the conductor follows the run {run} of the flow', self.notes())

    def test_a_kill_in_the_start_goes_on_with_the_same_worktree_and_session(self):
        self.place(WORKTREE)
        with mock.patch.object(sessions, 'launch_session', side_effect=Killed('launch')):
            with self.assertRaises(Killed):
                self.step()
        os.chdir(self.repo)  # the next process starts in the repository of the flow
        [folder] = self.worktrees()
        self.assertFalse((self.repo / PLAN_REL).exists())  # the plan is in the worktree now
        self.new_conductor()
        self.steps(1)
        self.assertEqual((self.worktrees(), len(self.runs)), ([folder], 1))
        self.assertEqual(self.meta(self.story()['run_session'])['repo'], folder)
        self.assertEqual(self.asks(), [])

    def test_other_runs_of_the_state_folder_are_not_the_run_of_the_flow(self):
        self.write_run('20261210-090000-run-aaaa', PLAN_REL, str(self.repo), step='1')
        self.make_session('flow-20261210-000000-abcd', '20261210-090100-run-bbbb', kind='run')
        run, _ = self.to_run()
        self.assertEqual((len(self.runs), self.meta(run)['target']), (1, PLAN_REL))
        self.assertNotIn(run, ('20261210-090000-run-aaaa', '20261210-090100-run-bbbb'))

    def test_a_prompt_of_the_run_goes_to_the_user(self):
        run, _ = self.to_run()
        sup = supervisor.Supervisor(self.folder(run))
        self.addCleanup(sup.log.close)
        sup.proc = FakeProc()
        sup.handle_prompt(dict(CHOICE))
        self.steps(2)
        [q] = [q for q in flows.flow_questions(self.flow) if q.get('session') == run]
        self.assertEqual((q['decision'], q['from'], q['recommend']['choice']),
                         ('runtime', 'driver', 1))
        self.assertIn(CHOICE['question'], q['question'])


class Ended(RunCase):
    """A run that ended failed or stopped."""

    def test_a_failed_run_gets_one_decision_and_the_fixed_run_goes_on(self):
        run, _ = self.to_run()
        self.end_run(run, 'failed', last_error='the runner exited with code 1')
        self.steps(2)
        [ref] = conductfail.entry_of(self.story(), run)['refs']
        rec = self.decision(ref)
        self.assertEqual((rec['event'], rec['subject']),
                         ('run-failed', {'story': simplestory.SIMPLE_ID, 'session': run}))
        job = self.job(ref)
        self.assertIn(f'The run session {run} of the flow ended failed.', job)
        self.assertIn('the runner exited with code 1', job)
        new = self.resume(run)  # the model ran AP resume
        self.end(rec, result={'outcome': 'fixed', 'summary': 'resumed the run'})
        self.steps(1)
        self.assertEqual((self.story()['run_session'], self.story()['stage']), (new, 'run'))
        self.work(new)
        self.steps(1)
        self.assertEqual((self.story()['stage'], self.story()['run_session']), ('publish', new))
        self.assertEqual((len(self.launch.calls), self.asks()), (1, []))

    def test_the_limit_rule_starts_the_run_again_in_its_worktree(self):
        self.edit_flow_json(self.flow, cli_args=['--external-review-tool=codex', '--worktree'])
        run, folder = self.to_run()
        self.end_run(run, **REVIEW_LIMIT)
        common.log_decision(common.flow_dir(self.flow), kind='decision', by='user',
                            text='rule: skip-review')
        self.steps(1)
        new = self.story()['run_session']
        self.assertNotEqual(new, run)
        self.assertEqual((self.runs[1]['cwd'], self.worktrees()), (str(folder), [str(folder)]))
        self.assertEqual(self.runs[1]['cli_args'], [conductfail.NO_REVIEW])
        self.assertEqual((self.launch.calls, self.asks()), ([], []))
        self.assert_home()

    def test_a_newer_run_with_an_open_launch_is_finished_before_it_is_followed(self):
        run, _ = self.to_run()
        self.end_run(run, 'failed')
        new = self.replacement(run)
        with mock.patch.object(conductheal, 'finish_launch', return_value=None) as finish:
            self.steps(2)
        self.assertEqual(finish.call_args.args[2:4], (new, ()))
        self.assertEqual(self.story()['run_session'], new)

    def test_a_newer_run_whose_supervisor_never_registered_gets_its_launch_again(self):
        run, _ = self.to_run()
        self.end_run(run, 'failed')
        new = self.replacement(run)
        sdir = common.state_root() / 'sessions' / new
        common.write_json(sdir / 'state.json', {'status': 'failed', 'last_error': 'no job',
                                                'seq': 0, 'events': []})  # a failed launch
        launched = mock.Mock(return_value={'session': new})
        with mock.patch.object(sessions, 'launch_reserved', launched):
            self.steps(2)
        self.assertEqual(launched.call_args[0][:2], (new, 'run'))
        self.assertEqual(self.story()['run_session'], new)

    def test_a_newer_run_whose_launch_fails_asks_and_is_not_followed(self):
        run, _ = self.to_run()
        self.end_run(run, 'failed')
        self.replacement(run)
        with mock.patch.object(conductheal, 'finish_launch', return_value='no program'):
            self.steps(2)
        self.assertEqual(self.story()['run_session'], run)
        self.assertEqual(self.story()['ask']['why'], 'run-start')

    def open_resume(self):
        """A stopped run, and an `AP resume` of it that a kill stopped before its supervisor."""
        run, _ = self.to_run()
        self.end_run(run, 'stopped')
        new = self.resume(run)
        common.write_json(common.state_root() / 'sessions' / new / 'state.json',
                          {'status': 'starting', 'seq': 0, 'events': []})
        return run, new

    def test_try_again_finishes_the_launch_of_a_resume(self):
        run, new = self.open_resume()
        with mock.patch.object(conductheal, 'finish_launch', return_value='no program') as finish:
            self.steps(2)
            self.assertEqual((self.story()['run_session'], finish.call_count), (run, 1))
            [q] = self.asks()
            self.assertEqual(self.story()['ask']['why'], 'run-start')
            # the launch that failed saves this state
            common.write_json(common.state_root() / 'sessions' / new / 'state.json',
                              {'status': 'failed', 'last_error': 'no job', 'seq': 0, 'events': []})
            finish.return_value = None
            self.answer(q, 'Try again')
            self.steps(2)
            self.assertEqual(finish.call_args.args[2], new)
        self.assertGreater(finish.call_count, 1)
        self.assertEqual((self.story()['run_session'], self.launch.calls), (new, []))

    def test_a_resume_that_comes_in_the_middle_of_a_pass_is_checked_by_the_next_one(self):
        run, _ = self.to_run()
        self.end_run(run, 'stopped')
        real, made = conductheal.state_of, []

        def state_of(session):
            if not made:  # after the first lookup of the pass
                made.append(self.resume(run))
                common.write_json(common.state_root() / 'sessions' / made[0] / 'state.json',
                                  {'status': 'starting', 'seq': 0, 'events': []})
            return real(session)
        with mock.patch.object(conductstory, 'state_of', state_of), \
                mock.patch.object(conductheal, 'finish_launch', return_value='no program') as finish:
            self.steps(1)
        self.assertEqual(len(made), 1)
        self.assertEqual(self.story()['run_session'], run)  # no record hides the open start
        self.assertEqual((finish.call_args.args[2], self.story()['ask']['why']),
                         (made[0], 'run-start'))

    def test_a_kill_in_the_launch_of_a_resume_starts_it_again(self):
        run, new = self.open_resume()
        with mock.patch.object(conductheal, 'finish_launch', side_effect=Killed('launch')):
            with self.assertRaises(Killed):
                self.steps(1)
        self.assertEqual(self.story()['run_session'], run)  # no record hides the open start
        self.new_conductor()
        with mock.patch.object(conductheal, 'finish_launch', return_value=None) as finish:
            self.steps(1)
        self.assertEqual((finish.call_args.args[2], self.story()['run_session']), (new, new))

    def test_a_stopped_run_asks_and_the_resumed_run_goes_on(self):
        run, _ = self.to_run()
        self.end_run(run, 'stopped')
        self.steps(2)
        [q] = self.asks()
        self.assertEqual((q['question'], q['options']), (
            simplestory.ask_text('run-stopped', self.flow, run),
            ['Stop the flow', 'I resumed the run']))
        new = self.resume(run)
        self.answer(q, 'I resumed the run')
        self.steps(2)
        self.assertEqual((self.story()['run_session'], len(self.asks())), (new, 1))
        self.assertEqual(self.launch.calls, [])  # no model for a run that the user stopped

    def test_stop_the_flow_after_a_stopped_run(self):
        run, _ = self.to_run()
        self.end_run(run, 'stopped')
        self.steps(1)
        [q] = self.asks()
        self.answer(q, 'Stop the flow')
        self.assert_stopped(self.step(), f"the driver question {q['qid']}: Stop the flow")


class PublishCase(RunCase, step_tests.EpicRepo):
    """The end stages are on, with a bare remote and a fake `gh`."""

    def setUp(self):
        super().setUp()
        patcher = mock.patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop(conductend.SWITCH)
        self.published = []
        self.real_publish = real = publish.publish_run

        def publish_run(args):
            self.published.append(args.session)
            return real(args)
        patcher = mock.patch.object(publish, 'publish_run', publish_run)
        patcher.start()
        self.addCleanup(patcher.stop)

    def ran(self, option=WORKTREE, archive=True):
        """The run ended done; the next pass publishes it."""
        run, _ = self.to_run(option)
        self.work(run, archive)
        self.steps(1)
        self.assertEqual(self.story()['stage'], 'publish')
        return run

    def by_hand(self, run):
        """The user runs `AP publish` of the run: the real command, in this process. It is not in
        `published`, which has the publishes of the conductor."""
        with mock.patch.object(publish, 'publish_run', self.real_publish), \
                contextlib.redirect_stdout(io.StringIO()):
            cli.main(['publish', run])

    def created(self):
        """The arguments of each `gh pr create`."""
        return [args for args in self.gh() if args[:2] == ['pr', 'create']]

    def no_gh(self):
        os.environ['PATH'] = autopilot_fence.path_without('gh', os.environ['PATH'])

    def lives(self, name='20261210-100000-plan-live'):
        """Another session of the flow that still runs."""
        self.make_session(self.flow, name, kind='plan', target='x', created=1)
        return self.folder(name)

    def result_lines(self, run):
        return [d for d in common.read_jsonl(self.folder(run) / 'decisions.jsonl')
                if 'published' in d]


class Publish(PublishCase):
    """The stage `publish`: one publish, then the end of the flow."""

    def assert_one_request(self, run, branch='feature/cache'):
        [create] = self.created()
        opts = dict(zip(create[2::2], create[3::2]))
        self.assertEqual((opts['--head'], opts['--base'], opts['--title']),
                         (branch, 'master', 'Add the cache'))
        self.assertEqual(opts['--body'].strip(), Path(
            common.flow_dir(self.flow) / simpleexplain.BODY).read_text(encoding='utf-8').strip())
        self.assertEqual(self.remote_sha(branch), git(self.repo, 'rev-parse', branch))
        self.assertEqual(self.published, [run])
        return opts['--body']

    def test_the_publish_ends_the_flow_with_no_second_close(self):
        run = self.ran()
        # `publish` has its own name of close_run: only a second close comes here
        with mock.patch.object(flowdone, 'close_run', side_effect=AssertionError('closed twice')):
            out = self.step()
        self.assert_done(out)
        body = self.assert_one_request(run)
        self.assertIn(TASK_ROW, body)  # the plan of completed/ in the run worktree
        self.assertEqual(self.done_notes()[0]['reason'], 'its run is done and published')
        url = self.info()['publish']['pr']
        self.assertEqual(self.story()['published'], {'pr': url, 'pushed': True, 'skipped': None})
        self.assertEqual([e['reason'] for e in self.flow_entries(
            kind='note', text=f'the publish of the run {run} of the flow ended')], [url])
        self.assertIsNone((self.info().get('workers') or {}).get('driver', {}).get('pid'))
        self.assertEqual(self.step()['conductor'], 'quiet')  # a conductor that starts again
        self.assertEqual(len(self.published), 1)

    def test_a_run_here_is_published_from_its_branch(self):
        run = self.ran(HERE)
        self.assert_done(self.step())
        self.assert_one_request(run)

    def test_the_text_has_a_plan_that_the_runner_did_not_archive(self):
        run = self.ran(archive=False)
        self.assert_done(self.step())
        self.assertIn(TASK_ROW, self.assert_one_request(run))

    def test_a_title_in_the_record_wins_over_a_plan_that_is_gone(self):
        run, folder = self.to_run()
        self.work(run)
        (folder / ARCHIVED).unlink()
        git(folder, 'commit', '-qam', 'chore: drop the plan')
        self.steps(1)
        self.assert_done(self.step())
        self.assert_one_request(run)

    def test_no_gh_still_ends_the_flow(self):
        run = self.ran()
        self.no_gh()
        self.assert_done(self.step())
        self.assertIsNone(self.info().get('publish'))
        given = self.story()['published']
        self.assertEqual((given['pr'], given['pushed']), (None, True))
        self.assertTrue(given['skipped'])
        self.assertEqual((self.asks(), self.published), ([], [run]))
        self.assertEqual(self.remote_sha('feature/cache'),
                         git(self.repo, 'rev-parse', 'feature/cache'))

    def test_push_only_is_kept_and_ends_the_flow(self):
        self.edit_flow_json(self.flow, publish_choice={'mode': 'push', 'draft': False})
        self.ran()
        self.assert_done(self.step())
        self.assertEqual((self.created(), self.info().get('publish')), ([], None))
        self.assertEqual(self.story()['published'], {'pr': None, 'pushed': True, 'skipped': None})
        self.assertEqual(self.info()['publish_choice']['mode'], 'push')

    def test_a_draft_choice_gives_a_draft(self):
        self.edit_flow_json(self.flow, publish_choice={'mode': 'pr', 'draft': True})
        self.ran()
        self.assert_done(self.step())
        self.assertIn('--draft', self.created()[0])

    def test_a_publish_by_the_hand_of_the_user_is_not_done_again(self):
        run = self.ran()
        live = self.lives()
        self.by_hand(run)
        self.assertNotEqual(self.info()['state'], 'done')
        self.steps(1)
        self.assertEqual((self.published, len(self.created())), ([], 1))
        self.end_session(sdir=live)
        self.assert_done(self.step())

    def test_the_publish_of_an_older_run_is_no_end_while_a_newer_run_exists(self):
        self.ran()
        info = dict(self.info(), publish={'pr': 'https://example.invalid/pr/1', 'session': 'old'})
        with mock.patch.object(conductfail, 'newer_run', return_value=None):
            self.assertTrue(conductsimple.finished(self.flow, info))
        with mock.patch.object(conductfail, 'newer_run', return_value='newer'):
            self.assertFalse(conductsimple.finished(self.flow, info))

    def test_a_publish_by_hand_of_an_older_run_ends_nothing_while_a_newer_run_exists(self):
        run = self.ran()
        self.resume(run)  # a newer run: its result has no record yet
        self.by_hand(run)
        self.assertNotEqual(self.info()['state'], 'done')
        self.assertIs(self.info()['publish']['done'], False)
        self.assertFalse(flowdone.flow_finished(self.info()))
        self.assertIn('--draft', self.created()[0])  # the commits of the newer run are unchecked

    def test_a_record_of_an_older_version_is_judged_by_its_run(self):
        run = self.ran()
        saved = {'pr': 'https://example.invalid/pr/1', 'session': run}
        self.assertTrue(flowdone.publish_done(saved))  # the run ended done
        sdir = common.state_root() / 'sessions' / run
        common.write_json(sdir / 'state.json', dict(common.read_json(sdir / 'state.json', {}),
                                                    status='failed'))
        self.assertFalse(flowdone.publish_done(saved))
        self.assertTrue(flowdone.publish_done(dict(saved, done=True)))

    def test_a_publish_by_hand_that_ends_the_flow_cancels_its_questions(self):
        run = self.ran()
        q = questions.add(self.flow, conductrec.LABEL, 'Publish again?', 'a refused publish',
                          'recovery', options=['Stop the flow', 'Try again'], recommend=1)
        with mock.patch.object(cli, 'cmd_publish',
                               lambda args: self.edit_flow_json(self.flow, state='done')):
            cli.cmd_publish_flow(argparse.Namespace(session=run))
        self.assertEqual([x['state'] for x in flows.flow_questions(self.flow)
                          if x['qid'] == q['qid']], ['cancelled'])

    def test_a_stop_before_the_remote_write_makes_the_publish_refuse(self):
        run = self.ran()
        self.edit_flow_json(self.flow, state='stopping')  # `flow stop` came after the pass began
        out, problem = conductpush.publish_story(self.flow, None, run, self.info()['run']['path'])
        self.assertIn('flow stop', problem)
        self.assertEqual((out, self.created()), ({}, []))
        self.assertFalse(self.info().get('publish'))

    def test_the_switch_of_the_tests_holds_the_publish(self):
        self.ran()
        with mock.patch.dict(os.environ, {conductend.SWITCH: 'off'}):
            self.steps(2)
        self.assertEqual((self.story()['stage'], self.published), ('publish', []))

    def test_the_publish_stage_finishes_the_launch_of_a_newer_run_first(self):
        run = self.ran()
        new = self.resume(run)
        sdir = common.state_root() / 'sessions' / new
        common.write_json(sdir / 'state.json', {'status': 'failed', 'last_error': 'no job',
                                                'seq': 0, 'events': []})  # a failed launch
        with mock.patch.object(conductheal, 'finish_launch', return_value='no program'):
            self.steps(1)
        self.assertEqual(self.story()['run_session'], run)
        self.assertEqual(self.story()['ask']['why'], 'run-start')

    def test_a_newer_run_of_the_flow_is_followed_first(self):
        run = self.ran()
        new = self.resume(run)
        self.steps(2)
        self.assertEqual((self.story()['stage'], self.story()['run_session']), ('run', new))
        self.assertEqual(self.published, [])
        self.end_run(new)
        self.steps(1)
        self.assert_done(self.step())
        self.assertEqual(self.published, [new])


class Refused(PublishCase):
    """A publish that did not end."""

    def test_a_refused_push_asks_and_try_again_publishes(self):
        run = self.ran()
        hook = self.reject_pushes()
        self.steps(2)
        [q] = self.asks()
        self.assertEqual((q['question'], q['options']), (
            simplestory.ask_text('publish', self.flow, run), ['Stop the flow', 'Try again']))
        [entry] = self.flow_entries(
            kind='note', text=f'the conductor could not publish the run {run} of the flow')
        self.assertIn('push', entry['reason'])
        self.assertEqual((self.story()['published'], len(self.published)), (None, 1))
        hook.unlink()
        self.answer(q, 'Try again')
        self.steps(1)
        self.assert_done(self.step())
        self.assertEqual(len(self.created()), 1)

    def test_stop_the_flow_keeps_the_run(self):
        self.ran()
        self.reject_pushes()
        self.steps(1)
        [q] = self.asks()
        self.answer(q, 'Stop the flow')
        self.assert_stopped(self.step(), f"the driver question {q['qid']}: Stop the flow")
        self.assertEqual(self.created(), [])

    def test_a_lost_network_asks_nothing_and_a_later_pass_publishes(self):
        self.ran()
        hook = self.reject_pushes()
        with mock.patch.object(conductpush, 'no_network', return_value=True) as check:
            self.steps(2)
        place, branch = check.call_args.args[1], check.call_args.args[2]
        self.assertEqual((Path(place[0]), place[1], branch),
                         (Path(self.worktrees()[0]), 'origin', 'master'))
        self.assertEqual((self.asks(), self.story()['published']), ([], None))
        hook.unlink()
        self.assert_done(self.step())

    def off(self, port, reads):
        """`conductsimple.offline` for a remote at a port of this computer; reads: Git reads it."""
        with mock.patch.object(remotes, 'git_remote', return_value=(
                'origin', f'ssh://git@127.0.0.1:{port}/o/r.git')), \
                mock.patch.object(remotes, 'remote_sha', return_value=reads), \
                mock.patch.dict(os.environ):
            os.environ.pop('AUTOPILOT_NET_CHECK')
            return conductsimple.offline(self.flow, 'publish of the run', 'git push failed')

    def test_offline_needs_an_address_with_no_answer_and_an_unreadable_remote(self):
        self.ran()
        with socket.socket() as bound:  # bound and not listening: each connection is refused
            bound.bind(('127.0.0.1', 0))
            port = bound.getsockname()[1]
            self.assertFalse(self.off(port, 'sha-1'))  # Git reads it: the refusal is real
            self.assertTrue(self.off(port, None))
            self.assertTrue(self.off(port, None))
        self.assertEqual(len(self.flow_entries(
            kind='note',
            text='the network is off: the conductor tries the publish of the run again')), 1)
        with socket.create_server(('127.0.0.1', 0)) as server:
            self.assertFalse(self.off(server.getsockname()[1], None))


class End(PublishCase):
    """The end of the flow when the publish could not close it."""

    def test_a_live_session_makes_the_pass_wait_and_the_next_one_ends_the_flow(self):
        run, live = self.ran(), self.lives()
        self.steps(3)
        self.assertEqual((self.published, self.info()['state']), ([run], 'active'))
        [entry] = self.flow_entries(kind='note', text=conductsimple.CLOSE_WAITS)
        self.assertIn(live.name, entry['reason'])
        self.assertEqual(self.record()['state'], 'waiting')
        self.end_session(sdir=live)
        self.assert_done(self.step())
        self.assertEqual(self.done_notes()[0]['reason'], 'its run is done and published')
        self.assertEqual((len(self.published), len(self.created())), (1, 1))

    def test_a_newer_run_with_no_supervisor_yet_keeps_the_flow_open(self):
        run, live = self.ran(), self.lives()
        self.steps(1)  # the publish ended, and a live session keeps the flow open
        self.end_session(sdir=live)
        started, real = [], flowdone.close_run

        def close_run(flow, *args, **kwargs):
            started.append(self.resume(run))  # it saved its session after the checks of the pass
            common.write_json(common.state_root() / 'sessions' / started[0] / 'state.json',
                              {'status': 'starting', 'seq': 0, 'events': []})  # no live session yet
            return real(flow, *args, **kwargs)
        with mock.patch.object(flowdone, 'close_run', close_run):
            self.steps(1)
        self.assertEqual((len(started), self.info()['state']), (1, 'active'))
        with mock.patch.object(conductheal, 'finish_launch', return_value=None):
            self.steps(1)
        self.assertEqual((self.story()['stage'], self.story()['run_session']), ('run', started[0]))

    def late_run(self, run):
        """A run whose launch began before the end and whose `session.json` came after its checks."""
        name = self.resume(run)
        with common.file_lock(common.flow_dir(self.flow) / 'flow.lock'):
            flowdone.reopen(self.flow, run=self.meta(name))  # as `launch_supervisor` does
        return name

    def test_a_run_that_opens_the_flow_before_the_record_ends_is_followed(self):
        self.clock -= 100  # each run of this test began before the end
        run, started, real = self.ran(), [], flowdone.end_record

        def end_record(flow):
            started.append(self.late_run(run))
            return real(flow)
        with mock.patch.object(flowdone, 'end_record', end_record):
            self.steps(1)
        self.assertNotIn(self.record()['state'], conductrec.FINAL)
        self.steps(1)
        self.assertEqual((self.story()['stage'], self.story()['run_session']), ('run', started[0]))

    def test_a_run_that_opens_the_flow_after_the_record_ended_gets_its_conductor_back(self):
        self.clock -= 100
        run = self.ran()
        self.assert_done(self.step())
        new = self.late_run(run)
        self.assertIsNotNone(conductrec.pending(self.flow, flowdone.flow_finished(self.info())))
        self.new_conductor()  # the watchdog starts it
        self.steps(1)
        self.assertEqual((self.story()['stage'], self.story()['run_session']), ('run', new))

    def test_a_question_that_opens_the_flow_first_keeps_the_conductor_for_the_run(self):
        self.clock -= 100
        run = self.ran()
        self.assert_done(self.step())
        with common.file_lock(common.flow_dir(self.flow) / 'flow.lock'):
            flowdone.reopen(self.flow, 'a new question comes in it')  # before the run saved its session
        self.assertEqual((self.info()['state'], self.record()['state']), ('active', 'done'))
        new = self.late_run(run)
        self.assertIsNotNone(conductrec.pending(self.flow, flowdone.flow_finished(self.info())))
        self.new_conductor()
        self.steps(1)
        self.assertEqual((self.story()['stage'], self.story()['run_session']), ('run', new))

    def test_a_kill_in_the_reopen_keeps_the_conductor_for_the_next_launch(self):
        self.clock -= 100
        run = self.ran()
        self.assert_done(self.step())
        for where, name in ((conductrec, 'update'), (flowdone, 'write_json')):  # in this order
            with mock.patch.object(where, name, side_effect=Killed(name)):
                with self.assertRaises(Killed):
                    self.late_run(run)
            self.assertEqual(self.info()['state'], 'done')  # nothing starts in a done flow
        self.late_run(run)
        self.assertEqual(self.info()['state'], 'active')
        self.assertIsNotNone(conductrec.pending(self.flow, flowdone.flow_finished(self.info())))

    def test_a_run_that_the_user_starts_after_the_end_has_no_conductor(self):
        run = self.ran()
        self.assert_done(self.step())
        meta = dict(self.meta(run), created=common.now() + 5)
        with common.file_lock(common.flow_dir(self.flow) / 'flow.lock'):
            flowdone.reopen(self.flow, run=meta)
        self.assertEqual((self.info()['state'], self.record()['state']), ('active', 'done'))

    def test_the_end_with_no_request_has_its_own_reason(self):
        run, live = self.ran(), self.lives()
        self.edit_flow_json(self.flow, publish_choice={'mode': 'push'})
        self.steps(2)
        self.end_session(sdir=live)
        self.assert_done(self.step())
        self.assertEqual(self.done_notes()[0]['reason'], conductsimple.NO_REQUEST)
        self.assertEqual(self.published, [run])

    def test_a_kill_between_the_request_and_the_close_gives_one_publish(self):
        self.ran()
        with mock.patch.object(publish, 'close_run', side_effect=Killed('close')):
            with self.assertRaises(Killed):
                self.step()
        self.assertEqual((self.info()['state'], bool(self.info()['publish'])), ('active', True))
        self.assertIsNone(self.story()['published'])
        self.new_conductor()
        self.assert_done(self.step())
        self.assertEqual((len(self.published), len(self.created())), (1, 1))

    def test_a_kill_before_the_record_of_a_push_gives_one_publish(self):
        self.edit_flow_json(self.flow, publish_choice={'mode': 'push'})
        run, live = self.ran(), self.lives()
        self.kill_on('published')
        with self.assertRaises(Killed):
            self.step()
        self.assertEqual(len(self.result_lines(run)), 1)
        self.new_conductor()
        self.steps(1)
        self.assertEqual(self.story()['published'], {'pr': None, 'pushed': True, 'skipped': None})
        self.end_session(sdir=live)
        self.assert_done(self.step())
        self.assertEqual(self.published, [run])

    def test_the_end_cancels_the_open_questions(self):
        self.ran()
        live = self.lives()
        self.steps(1)
        q = questions.add(self.flow, 'story-1', 'Which one?', 'x', 'runtime', options=['a', 'b'],
                          recommend=1)
        self.end_session(sdir=live)
        self.assert_done(self.step())
        self.assertEqual(self.state_of(q['qid']), 'cancelled')


class EndedPublish(unittest.TestCase):
    """`publish.ended_publish` reads the log of a session."""

    def test_only_the_last_result_line_counts(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertIsNone(publish.ended_publish(folder))
            given = {'pr': None, 'pushed': True, 'skipped': None}

            def log(text, **more):
                common.log_decision(Path(folder), kind='decision', by='autopilot', text=text,
                                    reason='x', **more)
            log('Pushed b to origin', published=given)
            log('committed 1 backlog file(s) on b: x')
            self.assertEqual(publish.ended_publish(folder), given)
            log('Did not publish b')  # the user must repeat this one
            self.assertIsNone(publish.ended_publish(folder))


if __name__ == '__main__':
    unittest.main()
