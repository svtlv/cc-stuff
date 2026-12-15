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
from autopilot_driver import cli, common, mirror, routing  # noqa: E402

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


class RepositoryClassifier(RouteCase):
    def local(self, text):
        (self.tmp / '.agrouter').mkdir(exist_ok=True)
        (self.tmp / '.agrouter' / 'config').write_text(text, encoding='utf-8')

    @unittest.skipIf(os.name == 'nt', 'no named pipes on Windows')
    def test_a_repository_config_that_is_a_pipe_gives_the_host_default_without_blocking(self):
        self.router(decision())
        (self.tmp / '.agrouter').mkdir()
        os.mkfifo(self.tmp / '.agrouter' / 'config')
        out = self.route()
        self.assertIsNone(out['model'])
        self.assertIn('not a regular file', out['reason'])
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


class Failures(RouteCase):
    def test_a_log_line_before_the_decision_is_skipped(self):
        self.router('note: starting\n' + decision(model='claude-haiku-5-5', effort='low'))
        self.assertEqual(self.route()['model'], 'haiku')


class NoCache(RouteCase):
    """Story 9: there is no route cache. Each call asks agrouter again."""

    def test_a_brief_in_a_folder_without_access_gives_the_host_default(self):
        self.router(decision())
        with unittest.mock.patch.object(Path, 'is_file', side_effect=PermissionError('denied')):
            out = self.route()
        self.assertEqual((out['model'], out['source']), (None, 'host-default'))
        self.assertIn('not readable', out['reason'])
        self.assertEqual(self.runs, [])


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

    @unittest.skipIf(os.name == 'nt', 'no named pipes on Windows')
    def test_a_repository_config_that_is_a_pipe_does_not_block_the_catalog(self):
        self.catalog.stop()
        self.addCleanup(self.catalog.start)
        (self.tmp / '.agrouter').mkdir()
        os.mkfifo(self.tmp / '.agrouter' / 'config')
        out = self.route(role='watcher', kind='watch')
        self.assertIsNone(out['model'])


class DecisionRoute(RouteCase):
    """Story 9: `route_decision`, the route of one decision model start."""

    def decide(self, kind='plan', host='claude', brief=None):
        return routing.route_decision(kind, str(brief or self.brief), host, str(self.tmp))

    def local(self, text):
        (self.tmp / '.agrouter').mkdir(exist_ok=True)
        (self.tmp / '.agrouter' / 'config').write_text(text, encoding='utf-8')

    def test_each_failed_agrouter_call_has_a_fail_class(self):
        for out, code in (('x', 1), ('', None), (common.TIMED_OUT, None), ('nope', 0),
                          (decision('codex', 'gpt-6.2-sol', 'low'), 0),
                          (decision(reason='bad'), 0), (decision(model=None), 0)):
            with self.subTest(out=out[:30], code=code):
                self.router(out, code=code)
                self.assertIn(self.decide()['fail'], ('timeout', 'error', 'no-decision'))


if __name__ == '__main__':
    unittest.main()
