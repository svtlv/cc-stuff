"""The plan runner that a launch selects."""
import os
import shutil

from .common import CLI_NAMES


def find_cli(env=None):
    """The runner: AUTOPILOT_CLI first, else ralphex.windows or ralphex on PATH; None without one.

    env: the environment of the lookup, else the one of this process. AUTOPILOT_CLI comes back
    as written also when no such program exists.
    """
    environ = os.environ if env is None else env

    def which(name):
        return shutil.which(name) if env is None else shutil.which(name, path=env.get('PATH', ''))

    override = environ.get('AUTOPILOT_CLI')
    if override:
        return which(override) or override
    return next(filter(None, map(which, CLI_NAMES)), None)
