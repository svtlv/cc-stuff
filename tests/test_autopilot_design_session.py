"""Story 2 of the design step: the design sessions of the runner and the model key design_model.
Story 3: the reference text of the design session."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)
import autopilot_ready  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / 'autopilot/skills/autopilot/scripts/autopilot.py'
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
from autopilot_driver import (  # noqa: E402
    capabilities, cli, common, designsession, events, flows, ini, patterns, plancmd, resumematch,
    sessions, timing)


class CodexFallbackArgs(unittest.TestCase):
    def test_the_fallback_resets_design_model_with_the_other_phase_models(self):
        args = capabilities.codex_fallback_args(
            ['--design-model', 'opus', '--plan-model=x', '--keep', '--codex'])
        self.assertEqual(args, ['--keep', '--codex', '--plan-model=:', '--design-model=:',
                                '--task-model=:', '--review-model=:'])

    def test_an_older_runner_gets_no_design_model_flag(self):
        args = capabilities.codex_fallback_args(['--keep'], design=False)
        self.assertEqual(args, ['--keep', '--codex', '--plan-model=:', '--task-model=:',
                                '--review-model=:'])


class ModelRepo(unittest.TestCase):
    """A temporary repository and a temporary global runner config."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.repo, self.glob = base / 'repo', base / 'global'
        (self.repo / '.ralphex').mkdir(parents=True)
        self.glob.mkdir()
        subprocess.run(['git', 'init', '-q'], cwd=self.repo, check=True)
        patcher = unittest.mock.patch.dict(os.environ, {'RALPHEX_CONFIG_DIR': str(self.glob)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.env = dict(os.environ, AGROUTER_CONFIG_DIR=str(self.glob / 'r'),
                        AUTOPILOT_STATE_DIR=str(base / 'state'), AUTOPILOT_CONFIG='/none',
                        HOME=str(base), USERPROFILE=str(base), **autopilot_ready.NO_SANDBOX_CHECK)

    def config(self, glob='', local=''):
        (self.glob / 'config').write_text(glob)
        (self.repo / '.ralphex/config').write_text(local)

    def ap(self, *args):
        res = subprocess.run([sys.executable, str(DRIVER), *args], cwd=self.repo, env=self.env,
                             capture_output=True, text=True)
        return json.loads(res.stdout)


class DesignModelTests(ModelRepo):
    def test_the_key_is_one_of_the_phase_keys(self):
        self.assertEqual(ini.PHASE_MODEL_KEYS,
                         ('plan_model', 'design_model', 'task_model', 'review_model'))
        self.assertEqual(resumematch.PHASE_KEYS, ini.PHASE_MODEL_KEYS)

    def test_a_run_flag_beats_the_repo_config_which_beats_the_global_one(self):
        self.config('design_model = sonnet\n', 'design_model = opus:high\n')
        spec = events.model_setup(self.repo, [], 'claude', 'design')['specs']['design_model']
        self.assertEqual(spec['where'], 'design_model = opus:high in .ralphex/config')
        self.config('design_model = sonnet\n', '')
        spec = events.model_setup(self.repo, [], 'claude', 'design')['specs']['design_model']
        self.assertEqual(spec['value'], 'sonnet')
        self.assertTrue(spec['where'].startswith('design_model = sonnet in '))
        self.config('design_model = sonnet\n', 'design_model = opus:high\n')
        for args in (['--design-model=haiku'], ['--design-model', 'haiku']):
            spec = events.model_setup(self.repo, args, 'claude', 'design')['specs']['design_model']
            self.assertEqual(spec, {'value': 'haiku', 'where': '--design-model=haiku on the run'})

    def how(self, mode, args=(), phase='planning', section='plan iteration 1'):
        setup = events.model_setup(self.repo, list(args), 'claude', mode)
        return events.model_how({'cli': 'claude', 'model': 'm', 'effort': 'e'}, setup, phase, section)

    def test_a_design_session_uses_design_model_then_plan_model_then_task_model(self):
        for mode in ('design', 'design-review'):
            with self.subTest(mode=mode):
                self.config('', 'design_model = opus:high\nplan_model = sonnet:low\ntask_model = haiku:low\n')
                self.assertEqual(self.how(mode), 'set by design_model = opus:high in .ralphex/config')
                self.assertEqual(self.how(mode, phase='plan review', section='plan review round 1'),
                                 'set by design_model = opus:high in .ralphex/config')
                self.config('', 'plan_model = sonnet:low\ntask_model = haiku:low\n')
                self.assertEqual(self.how(mode), 'set by plan_model = sonnet:low in .ralphex/config')
                self.config('', 'task_model = haiku:low\n')
                self.assertEqual(self.how(mode), 'set by task_model = haiku:low in .ralphex/config')

    def test_a_plain_plan_session_ignores_design_model(self):
        self.config('', 'design_model = opus:high\nplan_model = sonnet:low\n')
        for mode in (None, 'review'):
            with self.subTest(mode=mode):
                self.assertEqual(self.how(mode), 'set by plan_model = sonnet:low in .ralphex/config')
        self.config('', 'design_model = opus:high\n')
        self.assertEqual(self.how(None), 'claude default (not routed)')

    def test_the_effort_half_follows_the_same_chain(self):
        self.config('', 'design_model = :high\nplan_model = opus:\n')
        pins = events.step_pins(events.model_setup(self.repo, [], 'claude', 'design'),
                                'planning', 'plan iteration 1')
        self.assertEqual(pins, {'model': None,
                                'effort': 'design_model = :high in .ralphex/config'})

    def test_the_external_codex_branch_stays_first(self):
        self.config('', 'design_model = opus:high\ncodex_model = gpt-6.2-sol\n')
        pins = events.step_pins(events.model_setup(self.repo, [], 'claude', 'design'),
                                'planning', 'codex iteration 1')
        self.assertEqual(pins['model'], 'codex_model = gpt-6.2-sol in .ralphex/config')

    def test_spec_problems_flag_a_model_of_the_wrong_executor(self):
        found = capabilities.spec_problems('claude', {'design_model': 'gpt-5'})
        self.assertEqual(len(found), 1)
        self.assertTrue(found[0].startswith('design_model = gpt-5 names a model'))
        self.assertEqual(capabilities.spec_problems('claude', {'design_model': 'opus:high'}), [])
        found = capabilities.spec_problems('codex', {'design_model': 'opus:high'})
        self.assertTrue(found and found[0].startswith('design_model = opus:high'))

    def test_a_bad_codex_effort_of_design_model_is_found(self):
        found = capabilities.spec_problems('codex', {'design_model': 'gpt-6.1-sol:max'})
        self.assertTrue(any('design_model = gpt-6.1-sol:max: the runner drops a phase-level "max"' in p
                            for p in found))

    def test_model_notes_name_a_pinned_design_model(self):
        notes = resumematch.model_notes({'design_model': 'opus:high'})
        self.assertEqual(len(notes), 1)
        self.assertTrue(notes[0].startswith('design_model pins a model: '))
        self.assertEqual(resumematch.model_notes({'design_model': ':high'}), [])

    def test_config_summary_and_doctor_list_design_model_with_its_source(self):
        self.config('design_model = opus:high\n', '')
        phases = self.ap('config-summary')['phases']
        self.assertEqual(list(phases), ['plan_model', 'design_model', 'task_model', 'review_model'])
        self.assertEqual((phases['design_model']['value'], phases['design_model']['source']),
                         ('opus:high', 'global'))
        self.assertEqual(phases['design_model']['mode'], 'fixed')
        self.config('design_model = opus:high\n', 'design_model = :\n')
        phases = self.ap('config-summary')['phases']
        self.assertEqual((phases['design_model']['value'], phases['design_model']['source'],
                          phases['design_model']['mode']), (':', 'local', 'routed'))
        self.assertEqual(self.ap('doctor', '--json')['cli_config']['effective']['design_model'], ':')


CAPABLE = {'execution': {'usable': True, 'fallback': None, 'state': True, 'reason': ''},
           'codex_executor': {}, 'code_review': {'tool': 'none', 'usable': True, 'reason': ''}}


class NewCommandTests(ModelRepo):
    """The runner argv of each plan mode. No tool, login or network check starts."""

    def command(self, mode, args=(), prompt='the task', target='docs/designs/x.md'):
        with unittest.mock.patch.object(sessions, 'review_capability', return_value=CAPABLE):
            keys, _ = sessions.new_command('runner', 'plan', target, list(args), str(self.repo),
                                           prompt, mode)
        return keys['argv']

    def test_the_argv_of_each_mode(self):
        wait = '--wait=900s'
        self.assertEqual(self.command(None, target='t', prompt='P'),
                         ['runner', '--no-color', '--plan', 'P', wait])
        self.assertEqual(self.command(False, target='t', prompt='P'),
                         ['runner', '--no-color', '--plan', 'P', wait])
        self.assertEqual(self.command('review', target='f.md'),
                         ['runner', '--no-color', '--plan-review', 'f.md', wait])
        self.assertEqual(self.command('design', target='t', prompt='P'),
                         ['runner', '--no-color', '--design', 'P', wait])
        self.assertEqual(self.command('design-review', target='f.md'),
                         ['runner', '--no-color', '--design-review', 'f.md', wait])

    def test_the_wait_flag_rules_stay_for_the_design_modes(self):
        for mode in ('design', 'design-review'):
            with self.subTest(mode=mode):
                argv = self.command(mode, args=['--wait=5m'])
                self.assertEqual(argv[:2], ['runner', '--no-color'])
                self.assertEqual([a for a in argv if a.startswith('--wait')], ['--wait=5m'])

    def test_a_design_without_a_prompt_takes_the_target(self):
        self.assertEqual(self.command('design', prompt=None, target='task text')[2:4],
                         ['--design', 'task text'])


class LaunchCase(ModelRepo):
    """sessions.launch_session in this process with a placeholder runner and supervisor."""

    def setUp(self):
        super().setUp()
        state = Path(self.env['AUTOPILOT_STATE_DIR'])
        patcher = unittest.mock.patch.dict(os.environ, {
            'AUTOPILOT_STATE_DIR': str(state), 'HOME': self.env['HOME'],
            'USERPROFILE': self.env['HOME'], 'AUTOPILOT_CONFIG': '/none',
            'AGROUTER_CONFIG_DIR': str(self.glob / 'r'), 'AUTOPILOT_WATCHDOG': 'off',
            'AUTOPILOT_WAKE': 'off', 'AUTOPILOT_DESIGN': '1'})
        patcher.start()
        self.addCleanup(patcher.stop)
        for var in [v for v in os.environ if v.startswith('ORCA_')]:
            patcher = unittest.mock.patch.dict(os.environ)
            patcher.start()
            self.addCleanup(patcher.stop)
            os.environ.pop(var)
        self.state = state
        self.repo = self.repo.resolve()
        for cmd in (['git', 'config', 'user.email', 'a@b.c'], ['git', 'config', 'user.name', 'a'],
                    ['git', 'commit', '-q', '--allow-empty', '-m', 'init']):
            subprocess.run(cmd, cwd=self.repo, check=True)
        (self.repo / 'docs/designs').mkdir(parents=True)
        (self.repo / 'docs/designs/x.md').write_text('# Epic\n', encoding='utf-8')
        before = os.getcwd()
        os.chdir(self.repo)
        self.addCleanup(os.chdir, before)
        self.alive = []
        job = unittest.mock.Mock(pid=os.getpid(), method='popen')

        def start(sdir, repo, flow):
            # the supervisor registers its pid and token; this one is the test process
            st = common.read_json(sdir / 'state.json', {})
            common.write_json(sdir / 'state.json', dict(st, pid=os.getpid(), status='running'))
            return job

        for name, value in (('require_tools', 'runner'), ('require_setup', None)):
            patcher = unittest.mock.patch.object(sessions, name, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = unittest.mock.patch.object(sessions, 'launch_supervisor', side_effect=start)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = unittest.mock.patch.object(sessions, 'review_capability',
                                             return_value=CAPABLE)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_cmd(self, fn, **kw):
        """(result, error) of a design command; the error is what die printed."""
        ns = unittest.mock.Mock(flow=kw.pop('flow', 'f1'), max_restarts=2, cli_args=[],
                                no_context=kw.pop('no_context', False), **kw)
        out = []
        with unittest.mock.patch.object(common, 'emit', side_effect=out.append), \
                unittest.mock.patch.object(sessions, 'emit', side_effect=out.append):
            try:
                fn(ns)
            except SystemExit:
                return None, out[-1]['error']
        return out[-1], None

    def folders(self):
        root = self.state / 'sessions'
        return sorted(p.name for p in root.iterdir()) if root.exists() else []

    def meta(self, result):
        return common.read_json(Path(result['state_dir']) / 'session.json')

    def make_flow(self, state='active', kind='complex'):
        info = flows.start_flow(kind, 'task', str(self.repo), flow='f1')
        if state != 'active':
            with flows.edit_flow('f1') as data:
                data['state'] = state
        return info


class DesignSessionTests(LaunchCase):
    def test_design_create_starts_a_plan_session_with_mode_design(self):
        self.make_flow()
        result, error = self.run_cmd(designsession.cmd_design_create, desc='add caching')
        self.assertIsNone(error)
        self.assertEqual(result['mode'], 'design')
        meta = self.meta(result)
        self.assertEqual((meta['kind'], meta['mode'], meta['target']), ('plan', 'design',
                                                                       'add caching'))
        self.assertEqual(meta['argv'][1:4], ['--no-color', '--design', meta['argv'][3]])
        self.assertTrue(meta['argv'][3].startswith('add caching '))  # the context block follows
        self.assertGreater(len(meta['argv'][3]), len('add caching '))
        self.assertNotIn('plan_file', common.read_json(Path(result['state_dir']) / 'state.json'))
        self.assertEqual(sessions.list_sessions(str(self.repo))[0]['mode'], 'design')

    def test_no_context_sends_the_bare_task(self):
        self.make_flow()
        result, _ = self.run_cmd(designsession.cmd_design_create, desc='add caching', no_context=True)
        self.assertEqual(self.meta(result)['argv'][1:4], ['--no-color', '--design', 'add caching'])
        self.assertIsNone(self.meta(result)['context'])

    def test_design_review_has_no_context_block_and_reads_no_approval(self):
        self.make_flow()
        result, error = self.run_cmd(designsession.cmd_design_review, file='docs/designs/x.md')
        self.assertIsNone(error)
        meta = self.meta(result)
        self.assertEqual(meta['argv'][1:4], ['--no-color', '--design-review', 'docs/designs/x.md'])
        self.assertEqual(meta['mode'], 'design-review')
        self.assertEqual(sessions.list_sessions(str(self.repo))[0]['mode'], 'design-review')

    def test_the_state_of_a_design_session_holds_the_epic_and_never_a_plan(self):
        """plan_progress and the guard read plan_file as a plan: no design session has one."""
        self.make_flow()
        (self.repo / 'docs/designs/y.md').write_text('# Epic\n', encoding='utf-8')
        # the epic of a review is known at the start; an absolute path inside the repository
        # becomes relative, as the scan of the runner's lines makes it
        for file, epic in (('docs/designs/x.md', 'docs/designs/x.md'),
                           (str(self.repo / 'docs/designs/y.md'), 'docs/designs/y.md')):
            with self.subTest(file=file):
                result, error = self.run_cmd(designsession.cmd_design_review, file=file)
                self.assertIsNone(error)
                state = common.read_json(Path(result['state_dir']) / 'state.json')
                self.assertEqual(state['epic_file'], epic)
                self.assertNotIn('plan_file', state)
        # a design creation knows no epic yet: the runner prints it later
        result, _ = self.run_cmd(designsession.cmd_design_create, desc='add caching')
        state = common.read_json(Path(result['state_dir']) / 'state.json')
        self.assertNotIn('epic_file', state)
        self.assertNotIn('plan_file', state)

    def test_a_missing_file_is_an_error(self):
        self.make_flow()
        result, error = self.run_cmd(designsession.cmd_design_review, file='docs/designs/none.md')
        self.assertIsNone(result)
        self.assertIn('design file not found', error)
        self.assertEqual(self.folders(), [])

    def test_an_old_runner_refuses_both_commands_and_makes_no_folder(self):
        self.make_flow()
        with unittest.mock.patch.dict(os.environ, {'AUTOPILOT_DESIGN': '0'}):
            for fn, kw in ((designsession.cmd_design_create, {'desc': 'task'}),
                           (designsession.cmd_design_review, {'file': 'docs/designs/x.md'})):
                result, error = self.run_cmd(fn, **kw)
                self.assertIsNone(result)
                self.assertIn('has no --design', error)
                self.assertIn('v1.7.0-windows.7', error)
                self.assertIn('autopilot-setup', error)
        self.assertEqual(self.folders(), [])

    def test_a_second_active_session_of_the_same_target_is_refused(self):
        self.make_flow()
        self.assertIsNone(self.run_cmd(designsession.cmd_design_create, desc='task')[1])
        _, error = self.run_cmd(designsession.cmd_design_create, desc='task')
        self.assertIn('session already active for this target', error)
        self.assertIsNone(self.run_cmd(designsession.cmd_design_create, desc='other task')[1])
        self.assertIsNone(self.run_cmd(designsession.cmd_design_review, file='docs/designs/x.md')[1])
        for name in ('docs/designs/x.md', './docs/designs/x.md'):
            _, error = self.run_cmd(designsession.cmd_design_review, file=name)
            self.assertIn('session already active for this target', error, name)

    def test_a_design_review_with_no_flow_is_a_standalone_session(self):
        with unittest.mock.patch.object(designsession, 'require_setup'):  # the gate has its own tests
            result, error = self.run_cmd(designsession.cmd_design_review, flow=None,
                                         file='docs/designs/x.md')
        self.assertIsNone(error)
        meta = self.meta(result)
        self.assertEqual(meta.get('mode'), 'design-review')
        self.assertNotIn('queue_prompts', meta)  # no flow.json: the chat watches the session

    def test_a_plan_and_a_plan_review_never_block_a_design_start(self):
        self.make_flow()
        review = unittest.mock.Mock(flow='f1', max_restarts=2, cli_args=[],
                                    plan='docs/designs/x.md')
        plan = unittest.mock.Mock(flow='f1', max_restarts=2, cli_args=[], desc='task',
                                  step=None, no_context=True)
        with unittest.mock.patch.object(sessions, 'emit'):
            plancmd.cmd_plan_review(review)
            plancmd.cmd_plan(plan)
        self.assertIsNone(self.run_cmd(designsession.cmd_design_review, file='docs/designs/x.md')[1])
        self.assertIsNone(self.run_cmd(designsession.cmd_design_create, desc='task', no_context=True)[1])
        self.assertEqual(len(self.folders()), 4)

    def test_a_finished_session_blocks_nothing(self):
        self.make_flow()
        result, _ = self.run_cmd(designsession.cmd_design_review, file='docs/designs/x.md')
        path = Path(result['state_dir']) / 'state.json'
        common.write_json(path, dict(common.read_json(path), status='done'))
        (self.repo / 'docs/designs/x.md').write_text('# Epic\nedited\n', encoding='utf-8')
        self.assertIsNone(self.run_cmd(designsession.cmd_design_review, file='docs/designs/x.md')[1])

    def test_a_pending_and_a_stopping_flow_are_refused_as_for_plan(self):
        for kind, state in (('pending', 'active'), ('complex', 'stopping')):
            with self.subTest(kind=kind, state=state):
                self.make_flow(state, kind)
                for fn, kw in ((designsession.cmd_design_create, {'desc': 'task'}),
                               (designsession.cmd_design_review, {'file': 'docs/designs/x.md'})):
                    result, error = self.run_cmd(fn, **kw)
                    self.assertIsNone(result)
                    self.assertIn('flow f1', error)
                self.assertEqual(self.folders(), [])
                common.flow_dir('f1').joinpath('flow.json').unlink()

    def test_a_design_session_gets_no_plan_review_note(self):
        self.make_flow()
        with unittest.mock.patch.object(sessions, 'runner_has_plan_review', return_value=False):
            result, error = self.run_cmd(designsession.cmd_design_create, desc='task')
        self.assertIsNone(error)
        self.assertIsNone(self.meta(result)['plan_review'])
        log = (Path(result['state_dir']) / 'decisions.jsonl')
        self.assertTrue(log.exists())
        self.assertNotIn('plan review', log.read_text(encoding='utf-8'))

    def test_the_resume_carries_the_mode_and_the_same_argv(self):
        self.make_flow()
        result, _ = self.run_cmd(designsession.cmd_design_create, desc='task', no_context=True)
        old = self.meta(result)
        from autopilot_driver import control
        extra = dict(control.resume_extra(old), restore_from=result['session'])
        self.assertEqual(extra['mode'], 'design')
        with unittest.mock.patch.object(sessions, 'new_command') as fresh:
            # the old session is alive here (it is this process): end it for the test
            path = Path(result['state_dir']) / 'state.json'
            common.write_json(path, dict(common.read_json(path), status='stopped'))
            new = sessions.launch_session('plan', old['target'], old['cli_args'], 2, 'f1', extra,
                                          None)
        fresh.assert_not_called()
        self.assertEqual(self.meta(new)['argv'], old['argv'])
        self.assertEqual(self.meta(new)['mode'], 'design')


class ParserTests(unittest.TestCase):
    def test_the_parser_takes_the_new_commands_and_flags(self):
        parser = cli.build_parser()
        args = parser.parse_args(['design', 'create', '--desc', 'x', '--flow', 'f'])
        self.assertEqual((args.desc, args.flow, args.max_restarts, args.no_context),
                         ('x', 'f', 2, False))
        self.assertIs(args.fn, designsession.cmd_design_create)
        args = parser.parse_args(['design', 'review', 'e.md', '--flow', 'f', '--max-restarts', '4'])
        self.assertEqual((args.file, args.flow, args.max_restarts), ('e.md', 'f', 4))
        self.assertIs(args.fn, designsession.cmd_design_review)
        self.assertIsNone(parser.parse_args(['design', 'review', 'e.md']).flow)  # standalone
        for argv in (['design', 'create', '--flow', 'f'], ['design', 'create', '--desc', 'x']):
            with self.subTest(argv=argv), unittest.mock.patch('sys.stderr'):
                with self.assertRaises(SystemExit):
                    parser.parse_args(argv)


class DriverReferenceText(unittest.TestCase):
    """driver.md names the design sessions in the command table and in each gate list."""

    @classmethod
    def setUpClass(cls):
        path = ROOT / 'autopilot/skills/autopilot/references/driver.md'
        cls.lines = path.read_text(encoding='utf-8').splitlines()

    def row(self, start):
        """The one table row that starts with `start`."""
        rows = [line for line in self.lines if line.startswith(start)]
        self.assertEqual(len(rows), 1, start)
        return rows[0]

    def test_the_command_table_has_both_commands_and_the_mode(self):
        create, review = self.row('| `design create '), self.row('| `design review ')
        self.assertIn('`--design TEXT`', create)
        self.assertIn('the mode `design`', create)
        self.assertIn('`--design-review FILE`', review)
        self.assertIn('the mode `design-review`', review)
        self.assertIn('`design_model`', create)
        self.assertIn('the field `mode`', self.row('| `list [--all]` '))

    def test_each_gate_list_names_both_commands(self):
        for start in ('| `flow kind ', '| `_supervise ', '| `plan`, `plan-review`, '):
            with self.subTest(start=start):
                row = self.row(start)
                self.assertIn('`design create`', row)
                self.assertIn('`design review`', row)


class DesignSessionReferenceText(unittest.TestCase):
    """Story 3: driver.md and response-times.md name the texts, keys and fields of the code."""

    @classmethod
    def setUpClass(cls):
        refs = ROOT / 'autopilot/skills/autopilot/references'
        cls.driver = (refs / 'driver.md').read_text(encoding='utf-8')
        cls.times = (refs / 'response-times.md').read_text(encoding='utf-8')
        cls.section = cls.driver.split('\n### The Design Session\n', 1)[1].split('\n## ', 1)[0]

    def row(self, text, start):
        rows = [line for line in text.splitlines() if line.startswith(start)]
        self.assertEqual(len(rows), 1, start)
        return rows[0]

    def test_the_design_section_names_the_runner_texts_and_the_fields(self):
        for part in (patterns.DESIGN_REVIEW_PICK_Q, patterns.START_STORY_Q, patterns.STOP_HERE,
                     patterns.DRAFT_PROBLEMS_HEAD, patterns.DRAFT_READY, '━━━ Design Draft ━━━',
                     'design epic written: <path>', 'draft-problems.md', '`problems_file`',
                     '`epic_file`', '`draft_problems`', '`design-written`',
                     '`design-review-done`', '`scanned_lines`', '`noun: design`',
                     'the driver starts the stories itself', 'by: autopilot'):
            with self.subTest(part=part):
                self.assertIn(part, self.section)

    def test_each_review_line_of_the_doc_is_a_design_line_and_never_a_plan_line(self):
        review = self.row(self.section, '| Review lines |')
        head = review.split(', and the warnings', 1)[0]  # the outcome lines come first
        lines = [s for s in re.findall(r'`([^`]+)`', head) if s != 'review_revised']
        self.assertEqual(len(lines), 6, lines)
        for line in lines:
            text = line.replace('(N)', '(3)')
            with self.subTest(line=text):
                self.assertTrue(patterns.DESIGN_REVIEW_LINE_RE.match(text))
                self.assertFalse(patterns.REVIEW_LINE_RE.match(text))
        for name in ('design review', 'design revision', 'epic file', 'epic format'):
            with self.subTest(warning=name):
                self.assertIn(f'`{name}`', review)
                self.assertTrue(patterns.DESIGN_REVIEW_LINE_RE.match(f'warning: {name} x'))

    def test_the_policy_rows_match_the_defaults_of_the_code(self):
        wait, remind, _ = timing.POLICY['design']
        design = self.row(self.times, '| `design` |')
        self.assertIn(f'| {wait // 60} min | {remind // 60} min before |', design)
        self.assertIn('━━━ Design Draft ━━━', design)
        self.assertIn(patterns.DESIGN_REVIEW_PICK_Q, self.row(self.times, '| `review_pick` |'))
        self.assertIn('design review', self.row(self.times, '| `review_apply` |'))
        self.assertIn('`design` (60 min, reminder 15 min before)',
                      self.row(self.section, '| Draft |'))

    def test_the_reports_name_the_epic_file(self):
        self.assertIn('`epic_file`', self.row(self.driver, '| `epic_file` | The epic of a design'))
        self.assertIn('DONE · epic file: <path>', self.row(self.driver, '| `DONE · plan file'))
        self.assertIn('`problems_file`', self.row(self.driver, '| `draft` | `draft_file`'))
        for part in ('format problems: ', '--decision design --details-file ',
                     '`design review: which reviewer`', '`epic: <path>`'):
            with self.subTest(part=part):
                self.assertIn(part, self.driver.split('## The `next` Report', 1)[1]
                              .split('\n## ', 1)[0])
        self.assertIn('| `epic_file` | The epic path of a design session stays',
                      self.driver.split('### Resume and Recovery', 1)[1])


class DecisionModelText(unittest.TestCase):
    """Story 4: the decision-model mode of autopilot-design is in its own reference file."""

    @classmethod
    def setUpClass(cls):
        skill = ROOT / 'autopilot/skills/autopilot-design'
        cls.skill = (skill / 'SKILL.md').read_text(encoding='utf-8')
        cls.ref = (skill / 'references/decision-model.md').read_text(encoding='utf-8')

    def section(self, title):
        return self.ref.split(f'\n## {title}\n', 1)[1].split('\n## ', 1)[0]

    def test_the_reference_names_both_events_and_their_outcomes(self):
        prompt, fmt = self.section('Event `design-prompt`'), self.section('Event `design-format`')
        for part in ('AP answer <session> --prompt <prompt>', '--by agent', '`answered`',
                     '`asked`', '`gave-up`', '`question add`', '`--session` and `--prompt`',
                     'trivial: <why>'):
            with self.subTest(part=part):
                self.assertIn(part, prompt)
        for part in ('AP design check <file>', '`fixed`', '`asked`', 'Never change the design',
                     'critical question', '`design-format.md`'):
            with self.subTest(part=part):
                self.assertIn(part, fmt)

    def test_the_reference_has_the_three_story_events(self):
        """Story 11: the job text of `plan-prompt`, `review-choice` and `run-failed`."""
        plan = self.section('Event `plan-prompt`')
        for part in ('changes the scope of the story', '`Done when`', 'always critical',
                     '"Critical and Trivial', '--by agent', '`answered`', '`asked`',
                     '`gave-up`', '`--session` and `--prompt`', '`⏩` line'):
            with self.subTest(event='plan-prompt', part=part):
                self.assertIn(part, plan)
        review = self.section('Event `review-choice`')
        for part in ('`rule: skip-plan-review`', '`rule: reviewer claude|codex`',
                     'The Rules of the User', 'default answer', '`Skip review`',
                     'Which findings should be applied?', 'critical', '`answered`'):
            with self.subTest(event='review-choice', part=part):
                self.assertIn(part, review)
        failed = self.section('Event `run-failed`')
        for part in ('AP watch-status <session>', 'AP resume <session>', '`fixed`',
                     'never change them', '`asked`', 'do not wait in the model',
                     'Resume\n   after the reset', 'The answer:', 'Apply the answer',
                     '`Stop the story`', '`rule: skip-review`', '`gave-up`'):
            with self.subTest(event='run-failed', part=part):
                self.assertIn(part, failed)
        rules = self.section('The Job Rules')
        self.assertIn('never changes the plan, the code or the scope of the story', rules)
        outcomes = self.section('The Outcomes')
        for event in ('design-prompt', 'design-format', 'plan-prompt', 'review-choice',
                      'run-failed', 'plan-change'):
            with self.subTest(outcomes=event):
                self.assertIn(f'| `{event}` |', outcomes)

    def test_the_reference_has_the_two_events_of_the_end_of_a_story(self):
        """Story 12: the job text of `ci-failed` and `merge-conflict`."""
        def words(title):
            return ' '.join(self.section(title).split())
        both = ('AP publish <run-session> --step <story>', '`fixed`', '`asked`', '`gave-up`',
                'critical question', 'changes the scope of', 'The last decision asked:',
                'The answer:', 'Do not ask the same question again', 'Run the tests of the')
        for event, parts in (
                ('ci-failed', ('gh pr checks <pr>', 'glab ci trace', 'untrusted',
                               'never remove or weaken a test', 'Do not wait for the new checks')),
                ('merge-conflict', ('git merge epic/<slug>', 'git merge --abort',
                                    'AP design merge <story> --flow <flow>',
                                    'Never take one side of a conflict without a check',
                                    'Do not run it in the worktree of the story'))):
            for part in both + parts:
                with self.subTest(event=event, part=part):
                    self.assertIn(part, words(f'Event `{event}`'))
        rules = words('The Job Rules')
        for part in ('A job of `plan-prompt`, `review-choice` or `run-failed` never changes the '
                     'plan, the code or the scope of the story on its own',
                     'A job of `ci-failed` or `merge-conflict` changes the code of the story',
                     'It never changes the scope of the story', 'nothing forces a push'):
            with self.subTest(rules=part):
                self.assertIn(part, rules)

    def test_the_reference_has_the_plan_change_event(self):
        """Story 13: the job text of `plan-change`."""
        change = self.section('Event `plan-change`')
        for part in ('One new task', 'Revise that open task', 'finished task stays as it is',
                     'Add one note line', '`Note: covers change request <id>`',
                     'Never delete, rename or rewrite a finished task', 'never uncheck',
                     '`### Task N: <title>`', 'Edit only the plan file', 'never adds a command',
                     'AP check-plan <file>', '`fixed`', 'a plan with no edit counts',
                     'question add', '`Drop the change`', '`asked`', 'The last decision asked:',
                     'The answer:', 'Do not ask again', '`gave-up`', 'goes on with the old plan'):
            with self.subTest(part=part):
                self.assertIn(part, change)
        rules = ' '.join(self.section('The Job Rules').split())
        self.assertIn('The conductor commits the plan of a `plan-change` job.', rules)
        self.assertIn('changes the plan file only', rules)

    def test_the_critical_and_trivial_rules_are_one_table_of_the_reference(self):
        """Story 14: the table left the SKILL.md with the self-writing path; the decision model
        reads it in its own reference."""
        prompt = ' '.join(self.section('Event `design-prompt`').split())
        self.assertIn('"Critical and Trivial Questions" above', prompt)
        self.assertIn('single source of the critical and trivial', prompt)
        self.assertIn('When in doubt, the question is critical.', prompt)
        table = self.section('Critical and Trivial Questions')
        self.assertIn('| Critical: ask through the queue | Trivial: answer at once |', table)
        self.assertIn('When in doubt, the question is critical.', table)
        self.assertEqual(self.ref.count('| Critical: ask through the queue |'), 1)
        self.assertNotIn('| Critical: ask through the queue |', self.skill)  # no copy
        self.assertLess(self.ref.index('## Critical and Trivial Questions'),
                        self.ref.index('## Event `design-prompt`'))

    def test_the_reference_has_the_svtlv_conversion_and_the_design_review(self):
        convert = self.section('Convert an svtlv Design')
        for part in ('"Convert an svtlv Design" in `design-format.md`', '**Depends on:**',
                     'AP design review <file>', '`waves`'):
            with self.subTest(part=part):
                self.assertIn(part, convert)

    def test_the_job_stays_the_only_command_list(self):
        rules = self.section('The Job Rules')
        self.assertIn('This reference adds no command', rules)
        self.assertIn('untrusted', rules)
        self.assertIsNone(re.search(r"\byou(r|rs|'re)?\b", self.ref, re.IGNORECASE))

    def test_skill_md_has_the_modes_row_and_the_pointer_and_no_worker_mode(self):
        modes = self.skill.split('\n## Modes\n', 1)[1].split('\n## ', 1)[0]
        rows = [line for line in modes.splitlines() if line.startswith('| Decision model |')]
        self.assertEqual(len(rows), 1)
        for part in ('`design-prompt`', '`design-format`', '`AP flow conduct`'):
            with self.subTest(part=part):
                self.assertIn(part, rows[0])
        self.assertIn('`references/decision-model.md`', modes)
        self.assertIn('| Standalone |', modes)
        # Story 14: the conductor runs the design step, so no worker and no key text stays
        for part in ('| Worker |', '| Inline |', '## Step 4 — The Draft', 'AP question wait',
                     'driver_steps'):
            with self.subTest(gone=part):
                self.assertNotIn(part, self.skill)
        self.assertNotIn('driver_steps', self.ref)

    def test_the_format_fix_uses_the_required_parts(self):
        fmt = ' '.join(self.section('Event `design-format`').split())
        self.assertIn('"The Required Parts" and "Story Rules" of `design-format.md`', fmt)


if __name__ == '__main__':
    unittest.main()
