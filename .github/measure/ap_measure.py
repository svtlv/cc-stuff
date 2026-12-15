"""TEMPORARY: record the time and the covered lines of each test, also in child processes."""
import json, os, sys, time
from pathlib import Path
try:
    CFG = json.loads(Path(__file__).with_name('ap_measure.json').read_text())
except OSError:
    CFG = None
if CFG:
    if CFG.get('nofsync'):
        os.fsync = lambda fd: None
    COV = None
    if CFG.get('cov'):
        import coverage
        COV = coverage.Coverage(config_file=CFG['rc'], data_file=CFG['out'] + '/all.cov', data_suffix=True,
                                context=os.environ.get('AP_TEST') or None)
        COV._warn_no_data = COV._warn_unimported_source = False
        COV.start()
        COV._auto_save = True
    if any(a.endswith('run_tests.py') for a in sys.orig_argv) and '--child' in sys.orig_argv:
        import unittest
        old, depth = unittest.TestCase.run, []
        def run(self, result=None):
            if depth:
                return old(self, result)
            depth.append(1)
            os.environ['AP_TEST'] = self.id()
            if COV:
                COV.switch_context(self.id())
            start = time.monotonic()
            try:
                return old(self, result)
            finally:
                depth.pop()
                os.environ.pop('AP_TEST', None)
                if COV:
                    COV.switch_context('')
                with open(f"{CFG['out']}/times-{os.getpid()}.jsonl", 'a') as fh:
                    fh.write(json.dumps([self.id(), round(time.monotonic() - start, 3)]) + '\n')
        unittest.TestCase.run = run
