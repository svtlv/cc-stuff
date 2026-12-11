"""The detached start of the conductor of a flow (Story 4): `AP flow conduct --flow F --by B`.

The conductor runs for hours, outside the chat that started it. So `start` gives it to the
service manager of the user with the rules of `jobs.launch_job` (the same methods and fallbacks
as a supervisor), and it returns at once with no wait. `AUTOPILOT_LAUNCH_METHOD=popen` forces
the plain start (a test hook).

The folder `<flow folder>/conductor/` holds the output of the process (`conductor.log`) and, for
a manager start, the env file of `jobs.write_env_file` (mode 0600), which the conductor loads and
deletes. A second start of the same flow is harmless: the new process finds the lock of the live
one and exits at once (`conductor.cmd_flow_conduct`).

`flowcmd` (`flow kind` and `flow start` with the kind `simple` or `complex`) and the watchdog (a
lost conductor) call `start`. They must not import `conductor`, which imports `flowcmd` for the stop
path: this module keeps that import cycle away.

Layer: it imports only `common`, `hostenv` and `jobs`.
"""
import sys

from . import common, hostenv, jobs

FOLDER = 'conductor'
LOG = 'conductor.log'
BY = ('flow-kind', 'flow-start', 'watchdog', 'user')  # who starts a conductor


def folder(flow):
    """The folder of the conductor process of the flow (made when it is missing)."""
    return common.make_dirs(common.flow_dir(flow) / FOLDER)


def argv(flow, by):
    """The plain command of the conductor; `jobs.launch_job` adds the launch options."""
    return [sys.executable, str(common.SCRIPT), 'flow', 'conduct', '--flow', flow, '--by', by]


def start(flow, by):
    """Start the conductor of the flow, detached, and return at once.

    The result says how it started: {flow, by, method, pid (None while a manager job has not
    started the process), log}. The process gets the clean environment with the state folder of
    this command, so it reads the same flows."""
    sdir = folder(flow)
    env = dict(hostenv.clean_env(), AUTOPILOT_STATE_DIR=str(common.state_root()))
    job = jobs.launch_job(argv(flow, by), str(sdir), str(sdir / LOG), sdir, env)
    return {'flow': flow, 'by': by, 'method': job.method,
            'pid': job.proc.pid if job.proc is not None else None, 'log': str(sdir / LOG),
            **({'attempts': [list(a) for a in job.attempts]} if job.attempts else {})}
