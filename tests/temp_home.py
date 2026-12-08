"""A temporary home folder for the tests: import this module before the driver.

`account.current()` reads the `.claude.json` of the home folder, and the driver reads its config
there too. A test must never read the real login or the real config of the developer. So the import
of this module gives the test process, and each process that it starts, a fresh `HOME`.

`AUTOPILOT_TEST_HOME` holds the folder. A child process that imports this module again sees that it
already runs in the temporary home and does nothing.

The `.gitconfig` of the new home turns the automatic maintenance of Git off. Git runs it in the
background after a commit, and its lock files appear in a test that compares all files.
"""
import atexit
import os
import shutil
import tempfile
from pathlib import Path

MARK = 'AUTOPILOT_TEST_HOME'
# variables that lead away from the home folder, or name the runner session that runs the tests
REMOVED = ('CLAUDE_CONFIG_DIR', 'CODEX_HOME', 'AUTOPILOT_SESSION')
GIT_CONFIG = '[maintenance]\n\tauto = false\n[gc]\n\tauto = 0\n'


def remove(path, pid):
    """Delete the folder that this module made, only in the process that made it."""
    if os.getpid() == pid:
        shutil.rmtree(path, ignore_errors=True)


def use(environ=os.environ):
    """Move `environ` to a fresh home folder. The folder, or None when it already has one."""
    if environ.get(MARK) and environ[MARK] == environ.get('HOME'):
        return None
    path = tempfile.mkdtemp(prefix='ap-home-')
    atexit.register(remove, path, os.getpid())
    (Path(path) / '.gitconfig').write_text(GIT_CONFIG, encoding='utf-8')
    for name in ('HOME', 'USERPROFILE', MARK):
        environ[name] = path
    for name in REMOVED:
        environ.pop(name, None)
    return path


use()
