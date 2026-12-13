"""A ready setup for the tests that start new work.

The driver refuses new work while a required setup item is open (gate.require_ready). So a test
repository gets comment-only configs, which its first commit takes, and its PATH gets
a placeholder for each tool that the gate looks up. The placeholders are made once for each test
process and stand at the end of PATH: a tool that a test fakes itself wins. A routed test also
gets a placeholder router and a fake key. Nothing here skips the gate.
"""
import atexit
import json
import os
from pathlib import Path
import shutil
import tempfile

CONFIGS = {'.ralphex/config': '# ralphex configuration\n',
           '.autopilot/config': '# autopilot repository config\n'}
ROUTER_CONFIG = {'.agrouter/config': '# agrouter embedded defaults\n'}
LOGGED_IN = json.dumps({'loggedIn': True})
FAKE_KEY = 'sk-test-not-a-key'
# turns the Codex sandbox check off (as in the runner image, which has no sandbox): a test that
# keeps the PATH of this computer then never starts the sandbox of a real codex
NO_SANDBOX_CHECK = {'RALPHEX_DOCKER': '1'}
_made = {}


def _folder(*names):
    """A folder with a placeholder for each name; each prints a logged-in answer and exits 0."""
    if names not in _made:
        folder = Path(tempfile.mkdtemp(prefix='ap-ready-'))
        atexit.register(shutil.rmtree, folder, ignore_errors=True)
        for name in names:
            if os.name == 'nt':
                (folder / f'{name}.cmd').write_text(f'@echo {LOGGED_IN}\n', encoding='utf-8')
            else:
                (folder / name).write_text(f"#!/bin/sh\necho '{LOGGED_IN}'\n", encoding='utf-8')
                (folder / name).chmod(0o755)
        _made[names] = folder
    return str(_made[names])


def configs(repo, routed=False):
    """Write the repository configs that are missing; a test commits them with its first commit."""
    for name, text in {**CONFIGS, **(ROUTER_CONFIG if routed else {})}.items():
        path = Path(repo) / name
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding='utf-8')


def hidden(repo):
    """configs that Git ignores, with no Git process: for a test with no commit of its own,
    whose run needs a checkout with no other changes."""
    configs(repo)
    exclude = Path(repo) / '.git/info/exclude'
    exclude.parent.mkdir(parents=True, exist_ok=True)
    with exclude.open('a', encoding='utf-8', newline='\n') as out:
        out.write(''.join(f'/{name}\n' for name in CONFIGS))


def driver_off(config):
    """Add `driver_steps = off` to the autopilot config file `config` of a test (its
    AUTOPILOT_CONFIG or `<repo>/.autopilot/config`), so no conductor starts for a flow of the test.

    The driver runs the steps of a flow by default since Story 14, and `flow start --kind` or
    `flow kind` then starts a real conductor. Two kinds of test call this: a test of the old
    worker path, and a test in a subprocess that reads only the flow file and cannot fake the
    launch (an in-process test fakes `conductlaunch.start` instead)."""
    path = Path(config)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a', encoding='utf-8', newline='\n') as out:
        out.write('driver_steps = off\n')


def tool_path(path, routed=False):
    """path with a placeholder runner and claude (and the router of a routed test) at its end."""
    folders = [path, _folder('ralphex.windows', 'claude')]
    return os.pathsep.join(folders + ([_folder('agrouter')] if routed else []))


def environment(path, routed=False):
    """The variables of a ready setup beside the configs: PATH and, for a routed test, a key."""
    return {'PATH': tool_path(path, routed),
            **({'AGROUTER_CLASSIFIER_API_KEY': FAKE_KEY} if routed else {})}


def isolated(folder):
    """environment with no config of the user, for a test that sets none itself."""
    none = str(Path(folder) / 'no-user-config')
    return {**environment(os.environ['PATH']), 'RALPHEX_CONFIG_DIR': none,
            'AGROUTER_CONFIG_DIR': none, 'AUTOPILOT_CONFIG': none}
