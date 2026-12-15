"""scripts/run_tests.py with a small folder of fake test files."""
import contextlib
from collections import Counter
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import run_tests  # noqa: E402

# each fake test leaves one file: its name, process, temporary folder, start and end
RECORDED = '''
import json, os, tempfile, time, unittest
from pathlib import Path

class Recorded(unittest.TestCase):
    SECONDS = 0

    def run(self, result=None):
        start = time.time()
        time.sleep(self.SECONDS)
        super().run(result)
        path = Path(__file__).with_name(f'{self.id()}-{os.getpid()}.ran')
        path.write_text(json.dumps({'id': self.id(), 'pid': os.getpid(), 'start': start,
                                    'end': time.time(), 'temp': tempfile.gettempdir()}))
'''
ALPHA = '''
import unittest
from recorded import Recorded

class Alone(Recorded):
    def test_one(self):
        pass

    def test_two(self):
        pass

class Slow(Recorded):
    SECONDS = 0.5

    def test_three(self):
        pass
'''
BETA = '''
import unittest
from recorded import Recorded

class Beta(Recorded):
    def test_four(self):
        print('the output of a good file')

    @unittest.skip('no such tool')
    def test_five(self):
        pass

class Last(Recorded):
    def test_six(self):
        pass
'''
BAD = '''
import unittest

class Bad(unittest.TestCase):
    def test_bad(self):
        self.fail('the reason of the failure')
'''
DEAD = '''
import os, unittest

class Dead(unittest.TestCase):
    def test_dead(self):
        print('the last words', flush=True)
        os._exit(0)
'''
RETRY = '''
from pathlib import Path
from recorded import Recorded

class Retry(Recorded):
    def fail_until(self, previous_attempts):
        records = Path(__file__).parent.glob(f'{self.id()}-*.ran')
        self.assertGreaterEqual(len(list(records)), previous_attempts)

    def test_pass(self):
        pass

    def test_one_retry(self):
        self.fail_until(1)

    def test_two_retries(self):
        with self.subTest(part='setup'):
            self.fail_until(2)
'''
ALONE = ('test_alpha.Alone', 'test_beta.Last', 'test_other.Gone')


class RunTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve()

    def write(self, **files):
        for name, text in files.items():
            (self.dir / f'{name}.py').write_text(textwrap.dedent(text), encoding='utf-8')

    def write_good(self):
        self.write(recorded=RECORDED, test_alpha=ALPHA, test_beta=BETA)

    def call(self, *args, alone=()):
        """(exit code, output) of the script for the fake folder."""
        out = io.StringIO()
        with mock.patch.object(run_tests, 'ALONE', alone), contextlib.redirect_stdout(out):
            code = run_tests.main(['--tests', str(self.dir), '--jobs', '2', *args])
        return code, out.getvalue()

    def ran(self):
        """The record of each test run, in the order of their starts."""
        found = [json.loads(p.read_text(encoding='utf-8')) for p in self.dir.glob('*.ran')]
        return sorted(found, key=lambda r: r['start'])

    def assert_alone_last(self):
        """Each test ran one time, and those of the ALONE classes after all others."""
        ran = self.ran()
        ids = [r['id'] for r in ran]
        self.assertEqual(sorted(ids[:3]), ['test_alpha.Slow.test_three',
                                           'test_beta.Beta.test_five',
                                           'test_beta.Beta.test_four'])
        self.assertEqual(ids[3:], ['test_alpha.Alone.test_one', 'test_alpha.Alone.test_two',
                                   'test_beta.Last.test_six'])
        for before, after in zip(ran[2:], ran[3:]):
            self.assertLessEqual(before['end'], after['start'])
        self.assertLessEqual(max(r['end'] for r in ran[:3]), ran[3]['start'])

    def test_the_counts_and_the_skips_are_those_of_unittest(self):
        self.write_good()
        code, out = self.call()
        self.assertEqual(code, 0, out)
        self.assertRegex(out, r'(?m)^ok +test_alpha\.py +3 tests +0 skipped +\d+\.\d s$')
        self.assertRegex(out, r'(?m)^ok +test_beta\.py +3 tests +1 skipped +\d+\.\d s$')
        self.assertIn('Ran 6 tests in 2 files (unit): 1 skipped, 0 failed runs', out)
        self.assertIn('  skipped test_beta.Beta.test_five: no such tool\n', out)
        self.assertNotIn('the output of a good file', out)
        res = subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', str(self.dir)],
                             capture_output=True, text=True, timeout=60)
        self.assertIn('Ran 6 tests', res.stderr)
        self.assertIn('OK (skipped=1)', res.stderr)

    def test_each_file_has_its_own_process_and_temporary_folder(self):
        self.write_good()
        self.call()
        where = {}
        for r in self.ran():
            where.setdefault(r['id'].split('.')[0], set()).add((r['pid'], r['temp']))
        [(_, alpha)], [(_, beta)] = where['test_alpha'], where['test_beta']
        self.assertEqual(len({alpha, beta, tempfile.gettempdir()}), 3)
        for folder in (alpha, beta):
            self.assertFalse(Path(folder).exists())

    def test_a_failed_file_shows_its_log(self):
        self.write(recorded=RECORDED, test_bad=BAD, test_beta=BETA, test_broken='import nowhere_x')
        code, out = self.call()
        self.assertEqual(code, 1)
        self.assertRegex(out, r'(?m)^FAILED +test_bad\.py +1 tests')
        self.assertIn('AssertionError: the reason of the failure', out)
        self.assertIn("No module named 'nowhere_x'", out)  # a file that cannot be loaded
        self.assertNotIn('the output of a good file', out)
        self.assertIn('Ran 5 tests in 3 files (unit): 1 skipped, 2 failed runs', out)
        self.assertEqual(sorted(re.findall(r'(?m)^  FAILED  (.*)$', out)),
                         ['test_bad.py', 'test_broken.py'])

    def test_a_child_with_no_summary_is_a_failure(self):
        self.write(test_dead=DEAD)  # its exit code is 0
        code, out = self.call()
        self.assertEqual(code, 1)
        self.assertIn('the last words', out)
        self.assertIn('test_dead.py: the process wrote no summary (exit code 0)', out)

    def test_each_retry_runs_only_tests_that_still_fail(self):
        self.write(recorded=RECORDED, test_retry=RETRY, test_beta=BETA)
        code, out = self.call('--retries', '2')
        self.assertEqual(code, 0, out)
        counts = Counter(record['id'] for record in self.ran())
        self.assertEqual(counts, {'test_retry.Retry.test_pass': 1,
                                  'test_retry.Retry.test_one_retry': 2,
                                  'test_retry.Retry.test_two_retries': 3,
                                  'test_beta.Beta.test_four': 1, 'test_beta.Beta.test_five': 1,
                                  'test_beta.Last.test_six': 1})
        self.assertRegex(out, r'(?m)^FAILED +test_retry\.py \(attempt 2 of 3\) +2 tests')
        self.assertRegex(out, r'(?m)^ok +test_retry\.py \(attempt 3 of 3\) +1 tests')
        self.assertIn('1 skipped, 0 failed runs', out)

    def test_a_failure_after_two_retries_fails_the_run(self):
        self.write(recorded=RECORDED, test_retry=RETRY.replace('self.fail_until(2)', 'self.fail_until(3)'))
        code, out = self.call('--retries', '2', '--by-class', alone=('test_retry.Retry',))
        self.assertEqual(code, 1, out)
        ran = self.ran()
        self.assertEqual(sum(r['id'].endswith('.test_two_retries') for r in ran), 3)
        self.assertEqual(len({r['temp'] for r in ran}), 3)
        self.assertRegex(out, r'(?m)^FAILED +test_retry\.Retry \(alone\) \(attempt 3 of 3\) +1 tests')
        self.assertIn('  FAILED  test_retry.Retry (alone)\n', out)

    def test_a_child_without_a_summary_retries_only_its_job(self):
        self.write(recorded=RECORDED, test_beta=BETA, test_dead=DEAD)
        code, out = self.call('--retries', '2')
        self.assertEqual(code, 1, out)
        self.assertEqual(len(self.ran()), 3)
        self.assertEqual(out.count('the process wrote no summary'), 3)
        self.assertIn('  FAILED  test_dead.py\n', out)

    def test_an_import_error_retries_the_file_instead_of_a_synthetic_test(self):
        self.write(recorded=RECORDED, test_import=textwrap.dedent('''
            from pathlib import Path
            marker = Path(__file__).with_suffix('.marker')
            if not marker.exists():
                marker.touch()
                raise ImportError('try again')
        ''') + BETA)
        code, out = self.call('--retries', '2')
        self.assertEqual(code, 0, out)
        self.assertIn('ImportError: try again', out)
        self.assertRegex(out, r'(?m)^ok +test_import\.py \(attempt 2 of 3\) +3 tests')
        self.assertEqual(len(self.ran()), 3)

    def test_a_file_that_hangs_shows_its_log(self):
        self.write(test_dead=DEAD.replace('os._exit(0)', 'import time; time.sleep(60)'))
        with mock.patch.object(run_tests, 'LIMIT_S', 3):
            code, out = self.call()
        self.assertEqual(code, 1)
        self.assertIn('the last words', out)
        self.assertIn('wrote no summary (exit code none, it ran longer than 3 s)', out)

    def test_the_alone_classes_run_last_and_each_test_one_time(self):
        self.write_good()
        code, out = self.call(alone=ALONE)
        self.assertEqual(code, 0, out)
        self.assert_alone_last()
        self.assertIn('Ran 6 tests in 2 files (unit): 1 skipped, 0 failed runs', out)
        self.assertRegex(out, r'(?m)^ok +test_alpha\.Alone \(alone\) +2 tests')

    def test_an_alone_class_that_its_file_does_not_have_is_a_failure(self):
        self.write_good()
        code, out = self.call(alone=('test_alpha.Renamed',))
        self.assertEqual(code, 1)
        self.assertIn('no test of test_alpha.py is in: test_alpha.Renamed', out)

    def test_by_class_gives_each_class_its_own_process(self):
        self.write_good()
        code, out = self.call('--by-class', alone=ALONE)
        self.assertEqual(code, 0, out)
        self.assert_alone_last()
        self.assertEqual(len({r['temp'] for r in self.ran()}), 4)  # one for each class
        self.assertIn('Ran 6 tests in 2 files (unit): 1 skipped, 0 failed runs', out)

    def test_by_class_reports_a_file_that_has_no_classes_to_run(self):
        self.write(test_bad=BAD, test_broken='import nowhere_x', test_exit='import os\nos._exit(0)')
        code, out = self.call('--by-class')
        self.assertEqual(code, 1)
        self.assertEqual(sorted(re.findall(r'(?m)^  FAILED  (.*)$', out)),
                         ['test_bad.py Bad', 'test_broken.py', 'test_exit.py'])

    def test_the_parts_together_run_each_test_one_time(self):
        self.write_good()
        for part in '123':
            code, out = self.call('--shard', f'{part}/3', alone=ALONE[:2])
            self.assertEqual(code, 0, out)
            self.assertIn(f'(unit part {part}/3)', out)
        self.assertEqual(Counter(r['id'].rsplit('.', 1)[1] for r in self.ran()),
                         dict.fromkeys(('test_one', 'test_two', 'test_three', 'test_four',
                                        'test_five', 'test_six'), 1))

    def test_the_processes_of_a_split_file_share_its_tests_also_in_a_part(self):
        self.write_good()
        with mock.patch.object(run_tests, 'SPLIT', {'test_alpha': 2}):
            for part in '12':
                code, out = self.call('--shard', f'{part}/2')
                self.assertEqual(code, 0, out)
                self.assertIn('test_alpha.py (2 of 2)', out)
        self.assertEqual(Counter(r['id'].rsplit('.', 1)[1] for r in self.ran()),
                         dict.fromkeys(('test_one', 'test_two', 'test_three', 'test_four',
                                        'test_five', 'test_six'), 1))

    def test_a_retry_in_a_part_runs_the_tests_that_failed(self):
        self.write(recorded=RECORDED, test_retry=RETRY)
        for part in '12':
            code, out = self.call('--retries', '2', '--shard', f'{part}/2')
            self.assertEqual(code, 0, out)
        self.assertEqual(Counter(r['id'].rsplit('.', 1)[1] for r in self.ran()),
                         {'test_pass': 1, 'test_one_retry': 2, 'test_two_retries': 3})

    def test_a_part_that_does_not_exist_is_refused(self):
        for text in ('0/3', '4/3', '1', 'a/b'):
            with self.subTest(text=text), self.assertRaises(SystemExit), \
                    contextlib.redirect_stderr(io.StringIO()):
                self.call('--shard', text)

    def test_a_folder_with_no_test_files_is_a_failure(self):
        self.assertEqual(self.call()[0], 1)

    def test_ci_and_the_repository_rules_name_the_script(self):
        workflow = (ROOT / '.github/workflows/tests.yml').read_text(encoding='utf-8')
        self.assertIn('run: python scripts/run_tests.py --all --retries 2 --shard ${{ matrix.part }}\n',
                      workflow)
        windows = re.findall(r'\{os: windows-latest, part: (\d+)/(\d+)\}', workflow)
        self.assertEqual(windows, [(str(n), str(len(windows))) for n in range(1, len(windows) + 1)])
        rules = (ROOT / 'AGENTS.md').read_text(encoding='utf-8')
        body = rules.split('\n## Running the Tests\n', 1)[1].split('\n## ', 1)[0]
        for text in ('python3 scripts/run_tests.py ', 'the CI command', '--integration', '--all', '`ALONE`',
                     'python3 -m unittest discover -s tests'):
            with self.subTest(text=text):
                self.assertIn(text, body)
        with contextlib.redirect_stdout(io.StringIO()) as out, self.assertRaises(SystemExit):
            run_tests.main(['--help'])
        flags = set(re.findall(r'(?<![\w-])--[a-z][a-z-]*', body))
        self.assertLessEqual({'--by-class', '--integration', '--all'}, flags)
        self.assertLessEqual(flags, set(re.findall(r'--[a-z][a-z-]*', out.getvalue())))

    def test_each_alone_class_of_this_repository_exists(self):
        self.assertIn('test_run_tests.RunTests', run_tests.ALONE)
        for name in run_tests.ALONE:
            with self.subTest(name=name):
                module, cls = name.split('.')
                text = (ROOT / 'tests' / f'{module}.py').read_text(encoding='utf-8')
                self.assertRegex(text, rf'(?m)^class {cls}\(')

    def test_each_integration_name_is_a_test_file(self):
        self.assertEqual(len(set(run_tests.INTEGRATION)), len(run_tests.INTEGRATION))
        for name in (*run_tests.INTEGRATION, *run_tests.SPLIT):
            with self.subTest(name=name):
                self.assertTrue((ROOT / 'tests' / f'{name}.py').is_file())

    def write_sets(self):
        self.write(recorded=RECORDED, test_alpha=ALPHA, test_beta=BETA, test_bad=BAD)

    def files_of(self, out):
        return sorted(re.findall(r'(?m)^(?:ok|FAILED) +(test_\w+)\.py ', out))

    def test_the_plain_run_has_no_integration_file(self):
        self.write_sets()
        with mock.patch.object(run_tests, 'INTEGRATION', ('test_alpha',)):
            code, out = self.call()
        self.assertEqual(self.files_of(out), ['test_bad', 'test_beta'])
        self.assertIn('files (unit):', out)

    def test_integration_runs_only_the_integration_files(self):
        self.write_sets()
        with mock.patch.object(run_tests, 'INTEGRATION', ('test_alpha', 'test_beta')):
            code, out = self.call('--integration')
        self.assertEqual(code, 0, out)
        self.assertEqual(self.files_of(out), ['test_alpha', 'test_beta'])
        self.assertIn('in 2 files (integration):', out)

    def test_all_runs_every_file(self):
        self.write_sets()
        with mock.patch.object(run_tests, 'INTEGRATION', ('test_alpha',)):
            code, out = self.call('--all')
        self.assertEqual(self.files_of(out), ['test_alpha', 'test_bad', 'test_beta'])
        self.assertIn('in 3 files (all):', out)

    def test_the_flags_integration_and_all_together_are_refused(self):
        with contextlib.redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit):
            run_tests.main(['--integration', '--all'])
        self.assertIn('not allowed with', err.getvalue())

    def test_the_other_options_work_in_each_mode(self):
        self.write_good()
        with mock.patch.object(run_tests, 'INTEGRATION', ('test_alpha',)):
            for flag, count in (('--integration', 3), ('--all', 6)):
                with self.subTest(flag=flag):
                    code, out = self.call(flag, '--by-class', alone=ALONE)
                    self.assertEqual(code, 0, out)
                    self.assertIn(f'Ran {count} tests', out)


if __name__ == '__main__':
    unittest.main()
