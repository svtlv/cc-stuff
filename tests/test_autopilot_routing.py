"""Story 16: `AP route-agent` picks the model and effort of a worker through agrouter.

Every test uses its own temporary state folder. No test calls the real agrouter, and none
changes the live state of the flow runner (`~/.local/state/autopilot`).
"""
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
import unittest.mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
from autopilot_driver import cli, common, routing  # noqa: E402

CLAUDE = [
    {'name': 'claude-opus-5-5', 'aliases': 'opus', 'efforts': ['low', 'high', 'max'], 'about': ''},
    {'name': 'claude-sonnet-5-5', 'aliases': 'sonnet', 'efforts': ['low', 'high'], 'about': ''},
    {'name': 'claude-haiku-5-5', 'aliases': 'haiku', 'efforts': ['low', 'medium'], 'about': ''},
    {'name': 'claude-fable-5-2', 'aliases': 'fable', 'efforts': ['low', 'high'], 'about': ''},
    {'name': 'best-model', 'aliases': 'best', 'efforts': ['low'], 'about': ''},
]
CODEX = [
    {'name': 'gpt-6.2-sol', 'aliases': '', 'efforts': ['low', 'high', 'ultra'], 'about': ''},
    {'name': 'gpt-6-luna', 'aliases': '', 'efforts': ['low', 'medium'], 'about': ''},
]
CATALOG = {'claude': CLAUDE, 'codex': CODEX}


def decision(cli_name='claude', model='claude-opus-5-5', effort='high', **extra):
    return json.dumps({'cli': cli_name, 'model': model, 'effort': effort, **extra})


class RouteCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='ap-routing-'))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.state = self.tmp / 'state'
        for patch in (
                unittest.mock.patch.dict(os.environ, {'AUTOPILOT_STATE_DIR': str(self.state),
                                                      'AGROUTER_CONFIG_DIR': str(self.tmp / 'ar'),
                                                      'RALPHEX_CONFIG_DIR': str(self.tmp / 'rx')}),
                unittest.mock.patch.object(common, 'git_root', return_value=str(self.tmp))):
            patch.start()
            self.addCleanup(patch.stop)
        self.catalog = unittest.mock.patch.object(routing, 'router_catalog',
                                                  side_effect=lambda repo: (CATALOG, []))
        self.catalog.start()
        self.addCleanup(self.catalog.stop)
        self.brief = self.tmp / 'brief.md'
        self.brief.write_text('plan the story\n', encoding='utf-8')
        self.runs = []

    def router(self, out='', code=0):
        """Patch the process run: record the argv, answer (code, out) or the given callable."""
        def fake(argv, timeout=15, cwd=None, env=None, stderr=True):
            self.runs.append({'argv': list(argv), 'timeout': timeout, 'cwd': cwd,
                              'stderr': stderr})
            return out(argv) if callable(out) else (code, out)
        patch = unittest.mock.patch.object(common, 'run_quiet', side_effect=fake)
        patch.start()
        self.addCleanup(patch.stop)

    def route(self, host='claude', role='planner', kind='plan', flow='f1', brief=None, extra=()):
        argv = ['route-agent', '--flow', flow, '--role', role, '--type', kind,
                '--brief-file', str(brief or self.brief), '--host', host, *extra]
        args = cli.build_parser().parse_args(argv)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            args.fn(args)
        return json.loads(out.getvalue().strip().splitlines()[-1])

    def log(self, flow='f1'):
        path = self.state / 'flows' / flow / 'decisions.jsonl'
        return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]


class AgrouterCall(RouteCase):
    def test_the_argv_has_the_host_the_brief_and_one_doc_flag_each(self):
        cfg = self.tmp / 'rx'
        cfg.mkdir()
        (cfg / 'config').write_text(
            'claude_command = agrouter\nclaude_args = exec claude --doc=docs/a.md --doc=docs/b.md'
            ' -- --foo\n', encoding='utf-8')
        self.router(decision())
        self.route()
        argv = self.runs[0]['argv']
        self.assertEqual(argv[:5], ['agrouter', '--cli', 'claude', '--prompt-file', str(self.brief)])
        self.assertEqual(argv[5:], ['--doc=docs/a.md', '--doc=docs/b.md'])

    def test_no_docs_when_claude_does_not_run_through_the_router(self):
        cfg = self.tmp / 'rx'
        cfg.mkdir()
        (cfg / 'config').write_text('claude_command = claude\nclaude_args = --doc=docs/a.md\n',
                                    encoding='utf-8')
        self.router(decision())
        self.route()
        self.assertEqual(self.runs[0]['argv'][5:], [])

    def test_the_call_has_a_20_second_timeout_and_runs_in_the_repository(self):
        self.router(decision())
        self.route()
        self.assertEqual(self.runs[0]['timeout'], 20)
        self.assertEqual(self.runs[0]['cwd'], str(self.tmp))

    def test_stderr_of_the_router_stays_out_of_the_decision_text(self):
        self.router(decision())
        self.route()
        self.assertIs(self.runs[0]['stderr'], False)

    def test_a_relative_brief_path_reaches_the_router_as_an_absolute_path(self):
        self.router(decision())
        old = os.getcwd()
        os.chdir(self.tmp)
        self.addCleanup(os.chdir, old)
        self.route(brief='brief.md')
        self.assertEqual(self.runs[0]['argv'][4], str(Path('brief.md').absolute()))

    def test_the_codex_host_asks_for_codex(self):
        self.router(decision('codex', 'gpt-6.2-sol', 'high'))
        out = self.route(host='codex')
        self.assertEqual(self.runs[0]['argv'][1:3], ['--cli', 'codex'])
        self.assertEqual((out['model'], out['effort']), ('gpt-6.2-sol', 'high'))


class ClaudeMapping(RouteCase):
    def test_real_full_ids_map_to_the_family_word(self):
        for index, (full, word) in enumerate([
                ('claude-opus-5-5', 'opus'), ('claude-sonnet-5-5', 'sonnet'),
                ('claude-haiku-5-5', 'haiku'), ('claude-fable-5-2', 'fable')]):
            with self.subTest(model=full):
                self.router(decision(model=full, effort='low'))
                out = self.route(role=f'r{chr(97 + index)}')
                self.assertEqual((out['model'], out['effort'], out['source']),
                                 (word, 'low', 'agrouter'))

    def test_a_bare_alias_and_an_uppercase_id_map(self):
        self.router(decision(model='Haiku', effort='low'))
        self.assertEqual(self.route(role='a')['model'], 'haiku')
        self.router(decision(model='CLAUDE-SONNET-5-5', effort='low'))
        self.assertEqual(self.route(role='b')['model'], 'sonnet')

    def test_a_catalog_alias_without_a_family_word_uses_the_entry_family(self):
        CLAUDE[4].update(name='best-claude-opus-5-5', aliases='best')
        self.addCleanup(CLAUDE[4].update, name='best-model', aliases='best')
        self.router(decision(model='best', effort='low'))
        out = self.route()
        self.assertEqual((out['model'], out['effort']), ('opus', 'low'))

    def test_a_value_with_no_family_word_gives_the_host_default(self):
        self.router(decision(model='mystery-9'))
        out = self.route()
        self.assertEqual((out['model'], out['effort'], out['source']), (None, None, 'host-default'))
        self.assertIn('no model family', out['reason'])

    def test_a_value_with_two_family_words_gives_the_host_default(self):
        self.router(decision(model='claude-opus-sonnet-5'))
        self.assertIsNone(self.route()['model'])

    def test_an_unknown_effort_is_dropped_and_the_model_stays(self):
        self.router(decision(model='claude-haiku-5-5', effort='ultra'))
        out = self.route()
        self.assertEqual((out['model'], out['effort']), ('haiku', None))

    def test_an_effort_the_catalog_lists_for_that_model_passes(self):
        self.router(decision(model='claude-opus-5-5', effort='max'))
        self.assertEqual(self.route()['effort'], 'max')
        self.router(decision(model='claude-sonnet-5-5', effort='max'))
        self.assertIsNone(self.route(role='other')['effort'])

    def test_effective_fields_take_precedence_over_the_top_level(self):
        self.router(decision(model='claude-opus-5-5', effort='high', effective={
            'model': {'value': 'claude-haiku-5-5', 'source': 'router'},
            'effort': {'value': 'medium', 'source': 'router'}}))
        out = self.route()
        self.assertEqual((out['model'], out['effort']), ('haiku', 'medium'))

    def test_a_null_effective_value_falls_back_to_the_top_level(self):
        self.router(decision(model='claude-opus-5-5', effort='high', effective={
            'model': {'value': None}, 'effort': 'oops'}))
        out = self.route()
        self.assertEqual((out['model'], out['effort']), ('opus', 'high'))

    def test_a_decision_with_no_model_gives_the_host_default(self):
        self.router(json.dumps({'cli': 'claude', 'effort': 'low'}))
        out = self.route()
        self.assertEqual((out['model'], out['reason']), (None, 'the decision has no model'))


class CodexMapping(RouteCase):
    def test_the_model_id_passes_as_it_is(self):
        self.router(decision('codex', 'gpt-9-new', 'low'))
        out = self.route(host='codex')
        self.assertEqual((out['model'], out['effort']), ('gpt-9-new', None))

    def test_an_effort_passes_when_the_catalog_lists_it(self):
        self.router(decision('codex', 'gpt-6.2-sol', 'ultra'))
        out = self.route(host='codex')
        self.assertEqual((out['model'], out['effort']), ('gpt-6.2-sol', 'ultra'))

    def test_a_decision_for_another_cli_gives_the_host_default(self):
        self.router(decision('claude', 'claude-opus-5-5'))
        out = self.route(host='codex')
        self.assertEqual((out['model'], out['source']), (None, 'host-default'))
        self.assertIn('not for codex', out['reason'])
        self.router(decision('codex', 'gpt-6.2-sol'))
        out = self.route(host='claude', role='other')
        self.assertIsNone(out['model'])


class Failures(RouteCase):
    def check_default(self, out, reason):
        self.assertEqual((out['model'], out['effort'], out['source']), (None, None, 'host-default'))
        self.assertIn(reason, out['reason'])

    def test_a_timeout_or_a_missing_tool(self):
        self.router(('boom: timed out after 20 seconds'), code=None)
        self.check_default(self.route(), 'agrouter did not run')

    def test_a_non_zero_exit_such_as_no_key(self):
        self.router('classifier_no_key: set a key', code=2)
        self.check_default(self.route(), 'agrouter exited with 2: classifier_no_key')

    def test_bad_json(self):
        self.router('not json at all')
        self.check_default(self.route(), 'no JSON decision')

    def test_json_that_is_not_an_object(self):
        self.router('[1, 2]')
        self.check_default(self.route(), 'no JSON decision')

    def test_a_log_line_before_the_decision_is_skipped(self):
        self.router('note: starting\n' + decision(model='claude-haiku-5-5', effort='low'))
        self.assertEqual(self.route()['model'], 'haiku')

    def test_a_missing_brief_gives_the_host_default_and_is_not_cached(self):
        self.router(decision())
        out = self.route(brief=self.tmp / 'nope.md')
        self.check_default(out, 'was not found')
        self.assertEqual(self.runs, [])
        self.assertFalse((self.state / 'flows' / 'f1' / 'routes.json').exists())

    def test_a_failure_is_cached_and_the_router_is_called_once(self):
        self.router('boom', code=1)
        first = self.route()
        second = self.route()
        self.assertEqual(len(self.runs), 1)
        self.assertFalse(first['cached'])
        self.assertTrue(second['cached'])
        self.assertEqual(second['reason'], first['reason'])

    def test_the_catalog_not_readable_leaves_the_effort_to_the_host(self):
        self.catalog.stop()
        self.addCleanup(self.catalog.start)
        with unittest.mock.patch.object(routing, 'router_catalog', side_effect=OSError('x')):
            self.router(decision(model='claude-haiku-5-5', effort='low'))
            out = self.route()
        self.assertEqual((out['model'], out['effort']), ('haiku', None))


class Cache(RouteCase):
    def test_a_cache_file_that_is_not_an_object_is_replaced_not_a_crash(self):
        flow = self.state / 'flows' / 'f1'
        flow.mkdir(parents=True)
        for text in ('[]', 'null', '"x"', '{broken'):
            (flow / 'routes.json').write_text(text, encoding='utf-8')
            self.runs.clear()
            self.router(decision(model='claude-sonnet-5-5', effort='high'))
            out = self.route()
            self.assertEqual((out['model'], out['cached']), ('sonnet', False), text)
            self.assertEqual(len(self.runs), 1)
            self.assertIn('claude|planner|plan',
                          json.loads((flow / 'routes.json').read_text(encoding='utf-8')))

    def test_a_busy_cache_gives_the_host_default_without_a_call_or_a_stored_route(self):
        self.router(decision())
        with unittest.mock.patch.object(common, 'file_lock', side_effect=common.LockTimeout('x')):
            out = self.route()
        self.assertEqual((out['model'], out['effort'], out['cached']), (None, None, False))
        self.assertIn('busy', out['reason'])
        self.assertEqual(self.runs, [])
        self.assertFalse((self.state / 'flows' / 'f1' / 'routes.json').exists())

    def test_a_second_worker_of_the_same_role_and_type_makes_no_new_call(self):
        self.router(decision(model='claude-sonnet-5-5', effort='high'))
        first = self.route()
        second = self.route()
        self.assertEqual(len(self.runs), 1)
        self.assertEqual((first['cached'], second['cached']), (False, True))
        self.assertEqual((second['model'], second['effort']), ('sonnet', 'high'))

    def test_another_role_type_host_or_flow_asks_again(self):
        self.router(decision(model='claude-sonnet-5-5', effort='high'))
        self.route()
        self.route(role='reviewer')
        self.route(kind='run')
        self.route(flow='f2')
        self.assertEqual(len(self.runs), 4)
        self.router(decision('codex', 'gpt-6.2-sol', 'low'))
        self.route(host='codex')
        self.assertEqual(len(self.runs), 5)

    def test_the_cache_file_holds_the_key_of_host_role_and_type(self):
        self.router(decision())
        self.route()
        routes = json.loads((self.state / 'flows' / 'f1' / 'routes.json').read_text())
        self.assertEqual(list(routes), ['claude|planner|plan'])


class WatchRule(RouteCase):
    def test_claude_gets_haiku_at_low_effort_and_no_call(self):
        self.router(decision())
        out = self.route(role='watcher', kind='watch')
        self.assertEqual(self.runs, [])
        self.assertEqual((out['model'], out['effort'], out['source']), ('haiku', 'low', 'rule'))

    def test_codex_gets_luna_at_low_effort_and_no_call(self):
        self.router(decision())
        out = self.route(host='codex', role='watcher', kind='watch')
        self.assertEqual(self.runs, [])
        self.assertEqual((out['model'], out['effort']), ('gpt-6-luna', 'low'))

    def test_a_watch_worker_needs_no_brief_file(self):
        out = self.route(role='watcher', kind='watch', brief=self.tmp / 'missing.md')
        self.assertEqual(out['model'], 'haiku')

    def test_a_disabled_model_gives_the_host_default(self):
        for host in ('claude', 'codex'):
            with self.subTest(host=host), unittest.mock.patch.object(
                    routing, 'router_catalog', side_effect=lambda repo: ({host: []}, [])):
                out = self.route(host=host, role='watcher', kind='watch')
                self.assertEqual((out['model'], out['effort'], out['source']),
                                 (None, None, 'rule'))
                self.assertIn('not enabled', out['reason'])

    def test_a_low_effort_the_catalog_does_not_list_is_dropped(self):
        catalog = {'claude': [{'name': 'claude-haiku-5-5', 'aliases': 'haiku',
                               'efforts': ['high'], 'about': ''}]}
        with unittest.mock.patch.object(routing, 'router_catalog',
                                        side_effect=lambda repo: (catalog, [])):
            out = self.route(role='watcher', kind='watch')
        self.assertEqual((out['model'], out['effort']), ('haiku', None))

    def test_a_watch_decision_is_logged_as_a_rule(self):
        self.route(role='watcher', kind='watch')
        self.assertEqual(self.log()[0]['by'], 'rule')


class RealCatalog(RouteCase):
    def test_the_catalog_of_a_router_config_enables_and_disables_models(self):
        self.catalog.stop()
        self.addCleanup(self.catalog.start)
        glob = self.tmp / 'ar'
        glob.mkdir()
        (glob / 'config').write_text(
            '[model.claude-haiku-5-5]\ncli = claude\nname = claude-haiku-5-5\naliases = haiku\n'
            'efforts = low, medium\n', encoding='utf-8')
        out = self.route(role='watcher', kind='watch')
        self.assertEqual((out['model'], out['effort']), ('haiku', 'low'))
        (glob / 'config').write_text(
            '[model.claude-haiku-5-5]\ncli = claude\nname = claude-haiku-5-5\naliases = haiku\n'
            'enabled = false\n', encoding='utf-8')
        out = self.route(role='watcher', kind='watch')
        self.assertIsNone(out['model'])


class Validation(RouteCase):
    def parse(self, *argv):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            cli.build_parser().parse_args(['route-agent', '--flow', 'f', '--brief-file', 'b',
                                           '--host', 'claude', *argv])

    def test_a_type_outside_the_four_values_is_rejected(self):
        self.parse('--role', 'planner', '--type', 'design')

    def test_a_role_with_a_space_or_a_capital_is_rejected(self):
        for bad in ('story 3', 'Planner', '3', '', 'a_b'):
            with self.subTest(role=bad):
                self.parse('--role', bad, '--type', 'plan')

    def test_a_role_name_with_a_hyphen_is_accepted(self):
        args = cli.build_parser().parse_args([
            'route-agent', '--flow', 'f', '--brief-file', 'b', '--host', 'claude',
            '--role', 'plan-reviewer', '--type', 'review'])
        self.assertEqual((args.role, args.type), ('plan-reviewer', 'review'))

    def test_the_host_must_be_claude_or_codex(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            cli.build_parser().parse_args(['route-agent', '--flow', 'f', '--brief-file', 'b',
                                           '--host', 'gemini', '--role', 'a', '--type', 'plan'])


class FlowLog(RouteCase):
    def test_each_call_writes_one_route_line_in_the_flow_folder(self):
        self.router(decision(model='claude-haiku-5-5', effort='low'))
        self.route()
        self.route()
        self.route(role='watcher', kind='watch')
        lines = self.log()
        self.assertEqual(len(lines), 3)
        self.assertTrue(all(line['kind'] == 'route' for line in lines))
        first, second, watch = lines
        self.assertEqual((first['by'], first['source'], first['cached']), ('agrouter', 'agrouter', False))
        self.assertTrue(second['cached'])
        self.assertEqual((watch['by'], watch['source'], watch['role'], watch['type']),
                         ('rule', 'rule', 'watcher', 'watch'))
        self.assertEqual({k: first[k] for k in ('role', 'type', 'host', 'model', 'effort')},
                         {'role': 'planner', 'type': 'plan', 'host': 'claude', 'model': 'haiku',
                          'effort': 'low'})
        self.assertIn('reason', first)
        self.assertIsNone(first['session'])

    def test_no_session_folder_is_written(self):
        self.router(decision())
        self.route()
        self.assertFalse((self.state / 'sessions').exists())


if __name__ == '__main__':
    unittest.main()
