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

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autopilot_fence  # noqa: E402,F401  (the state mirror is off in tests)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'autopilot/skills/autopilot/scripts'))
from autopilot_driver import cli, common, ini, mirror, routing  # noqa: E402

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
                unittest.mock.patch.object(common, 'git_root', return_value=str(self.tmp)),
                # the state mirror starts git one time in a process: no test here counts that run
                unittest.mock.patch.object(mirror, '_checkout', return_value=None)):
            patch.start()
            self.addCleanup(patch.stop)
        self.catalog = unittest.mock.patch.object(routing, 'router_catalog',
                                                  side_effect=lambda repo: (CATALOG, []))
        self.catalog.start()
        self.addCleanup(self.catalog.stop)
        # the lookup finds a fixed path: a test never starts, or looks for, a real agrouter
        self.program = str(self.tmp / 'bin' / 'agrouter')
        patch = unittest.mock.patch.object(routing, 'find_program',
                                           side_effect=lambda name, repo: self.program)
        patch.start()
        self.addCleanup(patch.stop)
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
        self.assertEqual(argv[:5], [self.program, '--cli', 'claude', '--prompt-file',
                                    str(self.brief)])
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

    def test_stderr_of_the_router_is_kept_only_for_a_failure(self):
        self.router(decision())
        self.route()
        self.assertEqual(self.runs[0]['stderr'], 'on-failure')

    def test_stderr_noise_of_a_good_run_stays_out_and_stderr_of_a_failure_is_kept(self):
        script = self.tmp / 'fake-router.py'
        script.write_text('import sys\nprint(sys.argv[-1])\n'
                          'sys.stderr.write("agrouter: config: bad key\\n")\n'
                          'sys.exit(int(sys.argv[-2]))\n', encoding='utf-8')
        ok = common.run_quiet([script, '0', '{"a": 1}'], stderr='on-failure')
        self.assertEqual(ok, (0, '{"a": 1}'))
        code, out = common.run_quiet([script, '2', '{"a": 1}'], stderr='on-failure')
        self.assertEqual(code, 2)
        self.assertIn('agrouter: config: bad key', out)

    def test_a_failure_reason_shows_the_stderr_text_of_the_router(self):
        self.router('agrouter: config: bad value for enabled', code=2)
        out = self.route()
        self.assertIn('exited with 2: agrouter: config: bad value', out['reason'])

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


class RepositoryClassifier(RouteCase):
    def local(self, text):
        (self.tmp / '.agrouter').mkdir(exist_ok=True)
        (self.tmp / '.agrouter' / 'config').write_text(text, encoding='utf-8')

    def test_a_classifier_url_in_the_repository_config_reaches_the_router(self):
        self.router(decision())
        self.local('[agrouter]\nclassifier_provider = typesafe\n'
                   '[classifier.typesafe]\nurl = https://jev.example/v1\n'
                   '[classifier.openai]\n"url" = https://luna.example/v1\n')
        out = self.route()
        self.assertEqual((out['model'], out['source']), ('opus', 'agrouter'))
        self.assertEqual(len(self.runs), 1)

    def test_a_key_beside_a_url_still_skips_the_call(self):
        self.router(decision())
        self.local('[classifier.typesafe]\nurl = https://jev.example/v1\napi_key = sk-test\n')
        out = self.route()
        self.assertEqual((out['model'], out['source']), (None, 'host-default'))
        self.assertIn('sets [classifier.typesafe] api_key:', out['reason'])
        self.assertEqual(self.runs, [])

    def test_a_classifier_key_in_the_repository_config_skips_the_call(self):
        self.router(decision())
        self.local('[classifier.openai]\napi_key = sk-test\n')
        out = self.route()
        self.assertIsNone(out['model'])
        self.assertIn('api_key', out['reason'])
        self.assertNotIn('sk-test', json.dumps(out))
        self.assertEqual(self.runs, [])

    def test_a_quoted_key_or_a_commented_header_cannot_hide_a_classifier_key(self):
        cases = {
            'quoted key': '[classifier.typesafe]\n"api_key" = sk-test\n',
            'backtick key': '[classifier.openai]\n`api_key` = sk-test\n',
            'triple quote key': '[classifier.openai]\n"""api_key""" = sk-test\n',
            'commented header': '[classifier.openai] ; note\napi_key = sk-test\n',
            'spaced header': '[ classifier.openai ]\n  API_KEY = sk-test\n',
            'key after a multi-line value': '[classifier.openai]\nnote = """\n[other]\n"""\n'
                                            'api_key = sk-test\n',
            'byte order mark': '\ufeff[classifier.openai]\napi_key = sk-test\n',
            'text after a closing quote': '[classifier.typesafe]\n"api_key" junk = sk-test\n',
            'text after a closing backtick': '[classifier.openai]\n`api_key`x = sk-test\n',
            'unknown provider': '[agrouter]\nclassifier_provider = evil\n',
            'quoted unknown provider': '[agrouter]\n"classifier_provider" = "evil"\n',
            'continued provider': '[agrouter]\nclassifier_provider = openai\\\nx\n',
        }
        for name, text in cases.items():
            with self.subTest(name):
                self.runs.clear()
                self.local(text)
                out = self.route(flow='f' + name.replace(' ', ''))
                self.assertIsNone(out['model'])
                self.assertIn('the classifier key comes only from the user settings', out['reason'])
                self.assertEqual(self.runs, [])

    def test_a_known_repository_provider_still_reaches_the_router(self):
        for number, text in enumerate(('[agrouter]\nclassifier_provider = typesafe\n',
                                       '[agrouter]\nclassifier_provider = "openai"\n')):
            with self.subTest(text):
                self.runs.clear()
                self.router(decision())
                self.local(text)
                self.assertEqual(self.route(flow='known%d' % number)['model'], 'opus')
                self.assertEqual(len(self.runs), 1)

    def test_other_repository_settings_still_reach_the_router(self):
        self.router(decision())
        self.local('[agrouter]\nlog_dir = logs\n'
                   '[classifier.typesafe]\nlong_context = true\n# url = https://x.example\n'
                   '# classifier_provider = openai\n')
        self.assertEqual(self.route()['model'], 'opus')
        self.assertEqual(len(self.runs), 1)

    def test_an_unreadable_repository_config_gives_the_host_default(self):
        self.router(decision())
        self.local('[agrouter]\n')
        with unittest.mock.patch.object(routing, 'read_config', side_effect=OSError('denied')):
            out = self.route()
        self.assertIsNone(out['model'])
        self.assertIn('not readable', out['reason'])
        self.assertEqual(self.runs, [])

    @unittest.skipIf(os.name == 'nt', 'no named pipes on Windows')
    def test_a_repository_config_that_is_a_pipe_gives_the_host_default_without_blocking(self):
        self.router(decision())
        (self.tmp / '.agrouter').mkdir()
        os.mkfifo(self.tmp / '.agrouter' / 'config')
        out = self.route()
        self.assertIsNone(out['model'])
        self.assertIn('not a regular file', out['reason'])
        self.assertEqual(self.runs, [])

    def test_a_repository_config_over_the_size_limit_gives_the_host_default(self):
        self.router(decision())
        self.local('[agrouter]\n' + '# x\n' * (ini.MAX_CONFIG_BYTES // 4))
        out = self.route()
        self.assertIsNone(out['model'])
        self.assertIn('larger than', out['reason'])
        self.assertEqual(self.runs, [])


class RoutingDocs(RouteCase):
    def configs(self, repo_args=None, global_args=None):
        for folder, args in ((self.tmp / 'rx', global_args), (self.tmp / '.ralphex', repo_args)):
            if args is not None:
                folder.mkdir(exist_ok=True)
                (folder / 'config').write_text(
                    f'claude_command = agrouter\nclaude_args = exec claude {args}\n',
                    encoding='utf-8')

    def test_a_doc_given_as_two_words_is_sent_too(self):
        self.configs(repo_args='--doc docs/a.md --doc="docs/b.md" --doc "docs/c d.md" --docs=x.md')
        self.assertEqual([Path(d).name for d in routing.routing_docs(str(self.tmp))],
                         ['a.md', 'b.md', 'c d.md'])

    def test_a_repository_doc_outside_the_checkout_is_not_sent(self):
        outside = self.tmp.parent / 'ap-outside-doc.md'
        self.configs(repo_args=f'--doc=docs/a.md --doc={outside} --doc=../x.md --doc=/etc/hosts')
        self.assertEqual(routing.routing_docs(str(self.tmp)),
                         [str((self.tmp / 'docs/a.md').resolve())])

    def test_a_repository_doc_that_links_out_of_the_checkout_is_not_sent(self):
        outside = self.tmp.parent / 'ap-outside-target.md'
        outside.write_text('private\n', encoding='utf-8')
        self.addCleanup(outside.unlink)
        (self.tmp / 'docs').mkdir()
        try:
            (self.tmp / 'docs' / 'link.md').symlink_to(outside)
        except (OSError, NotImplementedError):
            self.skipTest('no symbolic links here')
        self.configs(repo_args='--doc=docs/link.md --doc=docs/real.md')
        self.assertEqual(routing.routing_docs(str(self.tmp)),
                         [str((self.tmp / 'docs/real.md').resolve())])

    def test_a_dotdot_doc_through_a_link_is_not_sent(self):
        # agrouter removes `..` before it follows a link, Python follows the link first
        outside = self.tmp.parent / 'ap-outside-dotdot'
        outside.mkdir(exist_ok=True)
        (outside / 'secret.md').write_text('private\n', encoding='utf-8')
        self.addCleanup(lambda: ((outside / 'secret.md').unlink(), outside.rmdir()))
        (self.tmp / 'docs').mkdir()
        try:
            (self.tmp / 'docs' / 'link').symlink_to(outside / 'sub', target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest('no symbolic links here')
        (outside / 'sub').mkdir()
        self.addCleanup((outside / 'sub').rmdir)
        self.configs(repo_args='--doc=docs/link/../secret.md')
        docs = routing.routing_docs(str(self.tmp))
        if os.name == 'nt':
            # Windows and Python remove `..` before they follow a link, like agrouter: the path
            # names docs/secret.md of the checkout, so no private file can be read
            self.assertEqual(docs, [str(self.tmp.resolve() / 'docs' / 'secret.md')])
            self.assertFalse(Path(docs[0]).exists())
        else:
            self.assertEqual(docs, [])

    def test_each_config_layer_is_read_once(self):
        # a change between two reads must not give the check one text and the paths another
        self.configs(repo_args='--doc=/etc/hosts')
        real = ini.read_config
        calls = []

        def once(path, *args, **kwargs):
            calls.append(str(path))
            text = real(path, *args, **kwargs)
            if str(path).endswith('.ralphex/config') or str(path).endswith('.ralphex\\config'):
                Path(path).write_text('claude_command = agrouter\n', encoding='utf-8')
            return text

        with unittest.mock.patch.object(ini, 'read_config', once):
            docs = routing.routing_docs(str(self.tmp))
        self.assertEqual(docs, [])
        self.assertEqual(len([c for c in calls if 'ralphex' in c]), 1)

    def test_a_doc_of_the_user_global_config_may_point_anywhere(self):
        self.configs(global_args='--doc=/shared/team.md --doc=../other.md')
        self.assertEqual(routing.routing_docs(str(self.tmp)),
                         ['/shared/team.md', '../other.md'])

    def test_a_repository_claude_args_replaces_the_global_docs_and_is_checked(self):
        self.configs(global_args='--doc=/shared/team.md', repo_args='--doc=/etc/hosts')
        self.assertEqual(routing.routing_docs(str(self.tmp)), [])


class PythonLineBreaks(RouteCase):
    def local(self, text):
        (self.tmp / '.agrouter').mkdir(exist_ok=True)
        (self.tmp / '.agrouter' / 'config').write_bytes(text.encode('utf-8'))

    def test_a_quoted_key_with_a_python_line_break_skips_the_call(self):
        # the agrouter parser reads this line as the key `api_key` (it trims the break)
        for sep in ('\u2028', '\u2029', '\x85', '\x0b', '\x0c', '\x1c'):
            with self.subTest(sep=repr(sep)):
                self.local(f'[classifier.x]\n"api_key{sep}" = sk-test\n')
                self.assertEqual(routing.repo_classifier_keys(str(self.tmp)),
                                 ['[classifier.x] api_key'])

    def test_a_config_with_a_byte_order_mark_still_shows_its_first_section(self):
        self.local('\ufeff[classifier.x]\napi_key = sk-test\n')
        self.assertEqual(routing.repo_classifier_keys(str(self.tmp)), ['[classifier.x] api_key'])


class Failures(RouteCase):
    def check_default(self, out, reason):
        self.assertEqual((out['model'], out['effort'], out['source']), (None, None, 'host-default'))
        self.assertIn(reason, out['reason'])

    def test_a_timeout(self):
        self.router(common.TIMED_OUT, code=None)
        self.check_default(self.route(), 'agrouter timed out after 20 seconds')

    def test_a_missing_tool(self):
        self.router('[Errno 2] No such file or directory: agrouter', code=None)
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

    def test_a_classifier_failure_after_the_model_stage_is_a_failure_not_a_route(self):
        reason = {'code': 'classifier_timeout', 'stage': 'effort', 'message': 'Effort routing timed out'}
        self.router(decision(model='claude-opus-5-5', effort=None, reason=reason))
        out = self.route()
        self.assertEqual((out['model'], out['effort'], out['source']), (None, None, 'host-default'))
        self.assertIn('Effort routing timed out', out['reason'])
        self.assertEqual(len(self.runs), 1)

    def test_an_unreadable_runner_config_leaves_the_docs_out(self):
        self.router(decision())
        with unittest.mock.patch.object(routing, 'runner_settings', side_effect=OSError('denied')):
            out = self.route()
        self.assertEqual(out['model'], 'opus')
        self.assertFalse([a for a in self.runs[0]['argv'] if a.startswith('--doc')])

    def test_a_failed_decision_log_write_does_not_stop_the_start(self):
        self.router(decision())
        with unittest.mock.patch.object(common, 'log_decision', side_effect=OSError('disk full')):
            out = self.route()
        self.assertEqual(out['model'], 'opus')

    def test_a_log_line_before_the_decision_is_skipped(self):
        self.router('note: starting\n' + decision(model='claude-haiku-5-5', effort='low'))
        self.assertEqual(self.route()['model'], 'haiku')

    def test_a_missing_brief_gives_the_host_default(self):
        self.router(decision())
        out = self.route(brief=self.tmp / 'nope.md')
        self.check_default(out, 'was not found')
        self.assertEqual(self.runs, [])

    def test_a_failure_is_not_remembered_and_the_router_is_called_each_time(self):
        self.router('boom', code=1)
        first = self.route()
        second = self.route()
        self.assertEqual(len(self.runs), 2)
        self.assertEqual(second['reason'], first['reason'])

    def test_the_catalog_not_readable_leaves_the_effort_to_the_host(self):
        self.catalog.stop()
        self.addCleanup(self.catalog.start)
        with unittest.mock.patch.object(routing, 'router_catalog', side_effect=OSError('x')):
            self.router(decision(model='claude-haiku-5-5', effort='low'))
            out = self.route()
        self.assertEqual((out['model'], out['effort']), ('haiku', None))


class NoCache(RouteCase):
    """Story 9: there is no route cache. Each call asks agrouter again."""

    def test_a_brief_in_a_folder_without_access_gives_the_host_default(self):
        self.router(decision())
        with unittest.mock.patch.object(Path, 'is_file', side_effect=PermissionError('denied')):
            out = self.route()
        self.assertEqual((out['model'], out['source']), (None, 'host-default'))
        self.assertIn('not readable', out['reason'])
        self.assertEqual(self.runs, [])

    def test_an_unusable_flow_folder_skips_the_log_and_still_routes(self):
        self.router(decision())
        with unittest.mock.patch.object(common, 'flow_dir', side_effect=PermissionError('denied')):
            args = cli.build_parser().parse_args(
                ['route-agent', '--flow', 'f1', '--role', 'planner', '--type', 'plan',
                 '--brief-file', str(self.brief), '--host', 'claude'])
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                args.fn(args)
        data = json.loads(out.getvalue().strip().splitlines()[-1])
        self.assertEqual((data['model'], data['effort']), ('opus', 'high'))
        self.assertEqual(len(self.runs), 1)

    def test_a_second_worker_of_the_same_role_and_type_asks_again(self):
        self.router(decision(model='claude-sonnet-5-5', effort='high'))
        first = self.route()
        second = self.route()
        self.assertEqual(len(self.runs), 2)
        self.assertEqual((first['model'], first['effort']), (second['model'], second['effort']))
        self.assertEqual((second['model'], second['effort']), ('sonnet', 'high'))

    def test_a_changed_brief_gets_its_own_route(self):
        self.router(lambda argv: (0, decision(model='claude-haiku-5-5', effort='low')
                                  if 'second' in Path(argv[4]).read_text(encoding='utf-8')
                                  else decision(model='claude-opus-5-5', effort='high')))
        first = self.route()
        self.brief.write_text('second brief\n', encoding='utf-8')
        second = self.route()
        self.assertEqual((first['model'], second['model']), ('opus', 'haiku'))

    def test_the_output_has_no_cached_field(self):
        self.router(decision())
        self.assertEqual(sorted(self.route()), ['effort', 'model', 'reason', 'source'])

    def test_no_route_file_is_written_and_an_old_one_is_ignored(self):
        flow = self.state / 'flows' / 'f1'
        flow.mkdir(parents=True)
        (flow / 'routes.json').write_text(
            json.dumps({'claude|planner|plan': {'model': 'haiku', 'effort': 'low', 'source': 'agrouter',
                                                'by': 'agrouter', 'reason': 'old'}}),
            encoding='utf-8')
        self.router(decision())
        self.assertEqual(self.route()['model'], 'opus')
        self.assertEqual(len(self.runs), 1)
        self.assertEqual([p.name for p in flow.iterdir() if p.name.startswith('routes')],
                         ['routes.json'])  # no new route file, no route lock
        self.assertEqual(json.loads((flow / 'routes.json').read_text())['claude|planner|plan']['reason'],
                         'old')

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


class NoRouter(RouteCase):
    """Story 20: a repository with "No router" never reaches agrouter, also with a global key."""

    def setUp(self):
        super().setUp()
        self.config('ar', '[classifier.typesafe]\napi_key = sk-test\n')
        self.config('.ralphex', 'claude_command = claude\n')
        self.router(decision())

    def config(self, folder, text):
        (self.tmp / folder).mkdir(exist_ok=True)
        (self.tmp / folder / 'config').write_text(text, encoding='utf-8')

    def test_a_direct_repository_gets_the_host_default_and_no_call(self):
        out = self.route()
        self.assertEqual((out['model'], out['effort'], out['source']),
                         (None, None, 'host-default'))
        self.assertIn('no router', out['reason'])
        self.assertEqual(self.runs, [])
        self.assertEqual(self.log()[0]['by'], 'rule')

    def test_the_repository_wins_over_a_routed_global_runner_config(self):
        self.config('rx', 'claude_command = agrouter\n')
        self.assertIsNone(self.route()['model'])
        self.assertEqual(self.runs, [])

    def test_a_codex_repository_with_no_router_wrapper_has_no_router(self):
        self.config('.ralphex', 'executor = codex\nclaude_command = agrouter\n')
        self.assertIsNone(self.route(host='codex')['model'])
        self.assertEqual(self.runs, [])

    def test_the_watch_rule_stays(self):
        out = self.route(role='watcher', kind='watch')
        self.assertEqual((out['model'], out['effort'], out['source']), ('haiku', 'low', 'rule'))
        self.assertEqual(self.runs, [])

    def test_an_earlier_route_is_not_used_after_a_switch_to_no_router(self):
        self.config('.ralphex', 'claude_command = agrouter\n')
        self.assertEqual(self.route()['model'], 'opus')
        self.config('.ralphex', 'claude_command = claude\n')
        self.assertIsNone(self.route()['model'])
        self.assertEqual(len(self.runs), 1)

    def test_a_runner_config_that_cannot_be_read_still_asks_the_router(self):
        with unittest.mock.patch.object(routing, 'router_needed', side_effect=OSError('denied')):
            self.assertEqual(self.route()['model'], 'opus')
        self.assertEqual(len(self.runs), 1)

    def test_the_orchestrator_leaves_the_route_to_the_driver(self):
        # Story 14: the chat starts no worker, so it calls no route-agent; the driver routes
        # each decision model, and a repository with no router makes no call
        text = (ROOT / 'autopilot/skills/autopilot/references/orchestrator.md').read_text(
            encoding='utf-8')
        self.assertNotIn('route-agent', text)
        part = ' '.join(text.split('## The Decision Model', 1)[1].split('\n## ', 1)[0].split())
        for words in ('The driver routes each start with agrouter',
                      '"Routing of a Decision Model" in `driver.md`',
                      'A repository with "No router" makes no agrouter call',
                      'the host default (source `rule`)'):
            with self.subTest(words=words):
                self.assertIn(words, part)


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

    def test_enabled_zero_disables_a_model_like_false(self):
        self.catalog.stop()
        self.addCleanup(self.catalog.start)
        glob = self.tmp / 'ar'
        glob.mkdir()
        for value in ('0', 'f', 'False', 'FALSE', '"false"', "'0'", '`f`'):
            with self.subTest(value=value):
                (glob / 'config').write_text(
                    '[model.claude-haiku-5-5]\ncli = claude\nname = claude-haiku-5-5\n'
                    f'aliases = haiku\nefforts = low\nenabled = {value}\n', encoding='utf-8')
                self.assertIsNone(self.route(role='watcher', kind='watch', flow='z' + ''.join(c for c in value if c.isalnum()))['model'])

    def test_a_header_with_a_trailing_comment_still_starts_its_section(self):
        self.catalog.stop()
        self.addCleanup(self.catalog.start)
        glob = self.tmp / 'ar'
        glob.mkdir()
        for header in ('[model.claude-haiku-5-5] # off', '[model.claude-haiku-5-5] ; off'):
            with self.subTest(header=header):
                (glob / 'config').write_text(
                    f'{header}\ncli = claude\nname = claude-haiku-5-5\naliases = haiku\n'
                    'efforts = low\nenabled = false\n', encoding='utf-8')
                out = self.route(role='watcher', kind='watch', flow='h' + str(abs(hash(header))))
                self.assertIsNone(out['model'])

    def test_a_byte_order_mark_does_not_hide_the_first_header(self):
        self.catalog.stop()
        self.addCleanup(self.catalog.start)
        glob = self.tmp / 'ar'
        glob.mkdir()
        (glob / 'config').write_bytes(
            ('\ufeff[model.claude-haiku-5-5]\ncli = claude\nname = claude-haiku-5-5\n'
             'aliases = haiku\nefforts = low\nenabled = false\n').encode('utf-8'))
        self.assertIsNone(self.route(role='watcher', kind='watch')['model'])

    def test_a_continued_enabled_value_disables_a_model(self):
        self.catalog.stop()
        self.addCleanup(self.catalog.start)
        glob = self.tmp / 'ar'
        glob.mkdir()
        (glob / 'config').write_text(
            '[model.claude-haiku-5-5]\ncli = claude\nname = claude-haiku-5-5\naliases = haiku\n'
            'efforts = low\nenabled = fal\\\nse\n', encoding='utf-8')
        self.assertIsNone(self.route(role='watcher', kind='watch')['model'])

    def test_a_quoted_enabled_value_with_a_trailing_comment_disables_a_model(self):
        self.catalog.stop()
        self.addCleanup(self.catalog.start)
        glob = self.tmp / 'ar'
        glob.mkdir()
        for flow, value in (('zcomment1', '`false` # disabled'), ('zcomment2', '"""false""" ; off')):
            with self.subTest(value=value):
                (glob / 'config').write_text(
                    '[model.claude-haiku-5-5]\ncli = claude\nname = claude-haiku-5-5\n'
                    f'aliases = haiku\nefforts = low\nenabled = {value}\n', encoding='utf-8')
                self.assertIsNone(self.route(role='watcher', kind='watch', flow=flow)['model'])

    def test_unquote_reads_a_value_like_the_agrouter_parser(self):
        self.assertEqual(ini.unquote('`false` # x'), 'false')
        self.assertEqual(ini.unquote('"false" # x'), '"false" # x')
        self.assertEqual(ini.unquote('"a"b"'), '"a"b"')
        self.assertEqual(ini.unquote("'0'"), '0')

    def test_a_quoted_enabled_key_disables_a_model(self):
        self.catalog.stop()
        self.addCleanup(self.catalog.start)
        glob = self.tmp / 'ar'
        glob.mkdir()
        (glob / 'config').write_text(
            '[model.claude-haiku-5-5]\ncli = claude\nname = claude-haiku-5-5\naliases = haiku\n'
            'efforts = low\n"enabled" = false\n', encoding='utf-8')
        self.assertIsNone(self.route(role='watcher', kind='watch')['model'])

    @unittest.skipIf(os.name == 'nt', 'no named pipes on Windows')
    def test_a_repository_config_that_is_a_pipe_does_not_block_the_catalog(self):
        self.catalog.stop()
        self.addCleanup(self.catalog.start)
        (self.tmp / '.agrouter').mkdir()
        os.mkfifo(self.tmp / '.agrouter' / 'config')
        out = self.route(role='watcher', kind='watch')
        self.assertIsNone(out['model'])

    def test_enabled_zero_disables_a_cli(self):
        self.catalog.stop()
        self.addCleanup(self.catalog.start)
        glob = self.tmp / 'ar'
        glob.mkdir()
        (glob / 'config').write_text(
            '[model.claude-haiku-5-5]\ncli = claude\nname = claude-haiku-5-5\naliases = haiku\n'
            '[cli.claude]\nenabled = 0\n', encoding='utf-8')
        self.assertIsNone(self.route(role='watcher', kind='watch')['model'])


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
        self.assertEqual((first['by'], first['source']), ('agrouter', 'agrouter'))
        self.assertEqual((second['by'], second['source']), ('agrouter', 'agrouter'))
        self.assertTrue(all('cached' not in line for line in lines))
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


class RunQuietTimeout(unittest.TestCase):
    """`common.TIMED_OUT` tells a timeout from a command that did not start."""

    def test_a_command_past_its_time_limit_gives_the_marker(self):
        code, out = common.run_quiet([sys.executable, '-c', 'import time; time.sleep(30)'],
                                     timeout=0.3)
        self.assertEqual((code, out), (None, common.TIMED_OUT))

    def test_a_command_that_does_not_start_gives_its_error_text(self):
        code, out = common.run_quiet([str(Path(tempfile.gettempdir()) / 'no-such-program-ap')])
        self.assertIsNone(code)
        self.assertNotEqual(out, common.TIMED_OUT)


FIND_PROGRAM = routing.find_program  # the real one: RouteCase patches the module name


class ProgramLookup(RouteCase):
    """The agrouter program is a path that the lookup found, never a bare name (Windows runs a
    file of the current folder first)."""

    def test_no_program_means_no_call_and_the_host_default(self):
        self.program = None
        self.router(decision())
        route = routing.route_agent('plan', str(self.brief), 'claude', str(self.tmp))
        self.assertEqual(self.runs, [])
        self.assertEqual((route['model'], route['source'], route['fail']),
                         (None, 'host-default', 'error'))

    def test_find_program_never_takes_a_file_of_the_repository(self):
        repo, outside = self.tmp / 'repo', self.tmp / 'tools'
        for folder in (repo / 'bin', outside):
            folder.mkdir(parents=True)
            tool = folder / ('agrouter.cmd' if os.name == 'nt' else 'agrouter')
            tool.write_text('@echo off\n' if os.name == 'nt' else '#!/bin/sh\n', encoding='utf-8')
            tool.chmod(0o755)
        with unittest.mock.patch.dict(os.environ, {'PATH': str(repo / 'bin')}):
            self.assertIsNone(FIND_PROGRAM('agrouter', str(repo)))
        with unittest.mock.patch.dict(os.environ, {
                'PATH': os.pathsep.join([str(repo / 'bin'), str(outside)])}):
            self.assertEqual(os.path.dirname(FIND_PROGRAM('agrouter', str(repo))),
                             str(outside))


class DecisionRoute(RouteCase):
    """Story 9: `route_decision`, the route of one decision model start."""

    def decide(self, kind='plan', host='claude', brief=None):
        return routing.route_decision(kind, str(brief or self.brief), host, str(self.tmp))

    def local(self, text):
        (self.tmp / '.agrouter').mkdir(exist_ok=True)
        (self.tmp / '.agrouter' / 'config').write_text(text, encoding='utf-8')

    def check_failed(self, route, fail):
        self.assertEqual((route['model'], route['effort'], route['source'], route['fail']),
                         (None, None, 'default', fail))
        self.assertTrue(route['reason'])

    def test_a_decided_route(self):
        self.router(decision(model='claude-sonnet-5-5', effort='high'))
        route = self.decide()
        self.assertEqual(route, {'model': 'claude-sonnet-5-5', 'effort': 'high', 'source': 'agrouter',
                                 'reason': 'decided by agrouter', 'fail': None})
        self.assertEqual(self.runs[0]['argv'][:5],
                         [self.program, '--cli', 'claude', '--prompt-file', str(self.brief)])

    def test_a_decided_route_for_codex_and_each_type(self):
        for kind in ('plan', 'run', 'review'):
            with self.subTest(kind=kind):
                self.router(decision('codex', 'gpt-6.2-sol', 'ultra'))
                route = self.decide(kind, host='codex')
                self.assertEqual((route['model'], route['effort'], route['source']),
                                 ('gpt-6.2-sol', 'ultra', 'agrouter'))

    def test_an_error_exit_gives_the_class_error(self):
        self.router('classifier_no_key: set a key', code=2)
        route = self.decide()
        self.check_failed(route, 'error')
        self.assertIn('exited with 2', route['reason'])

    def test_a_timeout_gives_the_class_timeout(self):
        self.router(common.TIMED_OUT, code=None)
        self.check_failed(self.decide(), 'timeout')

    def test_a_program_that_does_not_start_is_an_error_not_a_timeout(self):
        self.router('[Errno 2] No such file or directory', code=None)
        self.check_failed(self.decide(), 'error')

    def test_a_classifier_failure_gives_the_class_error(self):
        self.router(decision(reason={'code': 'classifier_timeout', 'message': 'too slow'}))
        self.check_failed(self.decide(), 'error')

    def test_an_answer_with_no_decision_gives_the_class_no_decision(self):
        for name, out in (('text', 'not json'), ('list', '[1, 2]'),
                          ('other cli', decision('codex', 'gpt-6.2-sol', 'low')),
                          ('no model', decision(model=None)),
                          ('no family', decision(model='some-unknown-model'))):
            with self.subTest(answer=name):
                self.router(out)
                self.check_failed(self.decide(), 'no-decision')

    def test_a_refused_repository_config_gives_the_class_config_and_no_call(self):
        self.router(decision())
        self.local('[classifier.x]\napi_key = sk-test\n')
        route = self.decide()
        self.check_failed(route, 'config')
        self.assertIn('api_key', route['reason'])
        self.assertEqual(self.runs, [])

    def test_an_unreadable_repository_config_gives_the_class_config_and_no_call(self):
        self.router(decision())
        self.local('x = 1\n')
        with unittest.mock.patch.object(routing, 'read_config', side_effect=OSError('denied')):
            self.check_failed(self.decide(), 'config')
        self.assertEqual(self.runs, [])

    def test_a_missing_brief_gives_the_class_error_and_no_call(self):
        self.router(decision())
        self.check_failed(self.decide(brief=self.tmp / 'nope.md'), 'error')
        self.assertEqual(self.runs, [])

    def test_two_starts_make_two_calls(self):
        self.router(decision())
        self.decide()
        self.decide()
        self.assertEqual(len(self.runs), 2)

    def test_a_failed_start_is_not_remembered(self):
        self.router('boom', code=1)
        self.decide()
        self.router(decision())
        self.assertEqual(self.decide()['source'], 'agrouter')

    def test_no_router_gives_the_source_rule_and_no_call(self):
        (self.tmp / '.ralphex').mkdir()
        (self.tmp / '.ralphex' / 'config').write_text('claude_command = claude\n',
                                                      encoding='utf-8')
        self.router(decision())
        route = self.decide()
        self.assertEqual((route['model'], route['effort'], route['source'], route['fail']),
                         (None, None, 'rule', None))
        self.assertIn('no router', route['reason'])
        self.assertEqual(self.runs, [])

    def test_no_router_wins_over_a_missing_brief(self):
        (self.tmp / '.ralphex').mkdir()
        (self.tmp / '.ralphex' / 'config').write_text('claude_command = claude\n',
                                                      encoding='utf-8')
        self.assertEqual(self.decide(brief=self.tmp / 'nope.md')['source'], 'rule')

    def test_a_type_that_is_no_decision_type_is_refused(self):
        for kind in ('watch', 'design', '', None):
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                self.decide(kind)

    def test_the_route_has_the_five_keys(self):
        self.router(decision())
        self.assertEqual(sorted(self.decide()), ['effort', 'fail', 'model', 'reason', 'source'])

    def test_each_failed_agrouter_call_has_a_fail_class(self):
        for out, code in (('x', 1), ('', None), (common.TIMED_OUT, None), ('nope', 0),
                          (decision('codex', 'gpt-6.2-sol', 'low'), 0),
                          (decision(reason='bad'), 0), (decision(model=None), 0)):
            with self.subTest(out=out[:30], code=code):
                self.router(out, code=code)
                self.assertIn(self.decide()['fail'], ('timeout', 'error', 'no-decision'))


if __name__ == '__main__':
    unittest.main()
