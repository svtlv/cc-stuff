"""The detached supervisor that runs the plan-and-execute CLI (_supervise).

The class is composed of mixins, one concern per module:

    core       state and events, launch, the runner process, the restart loop
    scan       the output reader, sections, plan and design review lines, model selections
    limits     rate-limit episodes
    login      the pause of a login that stopped working
    network    the wait of a run whose CLI lost its network
    prompts    prompts, the inbox, answers and deadlines
    progress   plan progress, task starts and ends, heartbeats, commits
    attention  waking the owner chat, lingering after the end
    survive    a lost state folder or worktree under a live run
    restore    the state that a new supervisor takes over from a lost one (a base of core)
    decision   the one attempt of a decision model (a session of kind decide)
"""
import os
from pathlib import Path

from .. import common, decidelaunch, hostenv, jobs, sleepguard
from .attention import AttentionMixin
from .core import ResumeBlocked, SupervisorCore
from .decision import DecisionMixin
from .limits import LimitMixin
from .login import LoginMixin
from .network import NetworkMixin
from .progress import ProgressMixin
from .prompts import describe_prompt, fallback_answer, PromptMixin
from .scan import ScanMixin
from .survive import SurviveMixin

__all__ = ['cmd_supervise', 'describe_prompt', 'fallback_answer', 'ResumeBlocked', 'Supervisor']


class Supervisor(SupervisorCore, ScanMixin, LimitMixin, LoginMixin, NetworkMixin, PromptMixin,
                 ProgressMixin, AttentionMixin, SurviveMixin, DecisionMixin):
    """Keeps one runner process alive, relays its prompts and records its progress."""


def enter_clean_environment(args, method, label):
    """Load the clean environment of a manager start and re-execute with it.

    Returns True when this process must go on and run. A start with `--env-file` loads and
    deletes the file, then replaces itself (POSIX; the pid stays). When the file is gone, a
    manager started the job again after the first run: `load_launch_env` removes that job and
    exits with 0. Windows passes `env=` to the process directly, so it never gets a file; it
    has no `exec` that keeps the pid, so it applies the environment in place.
    """
    env_file = getattr(args, 'env_file', None)
    if env_file is None:
        return True
    env = jobs.load_launch_env(env_file, method, label)
    if common.WINDOWS:
        os.environ.clear()
        os.environ.update(env)
        return True
    jobs.reexec_supervisor(args.sdir, method, label, env)
    return False  # exec does not return; only a patched exec gets here


def enter_repo(sdir):
    """Work in the repository of the session: a manager job starts in another folder."""
    repo = (common.read_json(Path(sdir) / 'session.json', {}) or {}).get('repo')
    if repo:
        try:
            os.chdir(repo)
        except OSError:
            pass  # the runner start reports a repository that is gone


def record_launch(sup, method, label):
    """Write how this supervisor started into session.json: the proof of a clean environment.

    The supervisor makes the write, so the launcher and the supervisor never write the file at
    the same time. An empty `host_vars` list means no session variable of the host remains.
    """
    sup.meta['launch'] = {'method': method, 'label': label,
                          'host_vars': hostenv.host_vars_in(),
                          'kept_account_vars': hostenv.kept_account_vars()}
    common.write_json(sup.sdir / 'session.json', sup.meta)


def hold_sleep_guard(sup):
    """Ask the system not to sleep on its own while the run is active. Never raises.

    A guard that cannot hold is not an error: the event log gets one note with the reason, and
    `session.json` keeps `launch.sleep_guard` for `doctor`.
    """
    guard = sleepguard.SleepGuard()
    guard.acquire()
    if isinstance(sup.meta.get('launch'), dict):  # before the event: it saves state.json
        sup.meta['launch']['sleep_guard'] = guard.describe()
        common.write_json(sup.sdir / 'session.json', sup.meta)
    problem = guard.problem()
    if problem:
        sup.event('sleep-guard', **problem)
    return guard


def cmd_supervise(args):
    method = getattr(args, 'launch_method', None) or 'popen'
    label = getattr(args, 'launch_label', None) or ''
    try:
        proceed = enter_clean_environment(args, method, label)
    except Exception:  # an exec that failed: the job must not stay in the manager
        jobs.release_job(method, label)
        raise
    if not proceed:
        return
    try:
        enter_repo(args.sdir)
        sup = Supervisor(args.sdir)
        if not sup.register():
            return  # another supervisor runs this session: this one leaves its files alone
        try:
            record_launch(sup, method, label)
            guard = hold_sleep_guard(sup)
            try:
                sup.run()
            finally:
                guard.release()  # before linger(): a finished run needs no assertion
                sup.leave_worktree()  # the worktree can be removed while linger waits
            # after an account switch a new supervisor takes over: this one must exit at once.
            # A decision model wakes no chat, so its supervisor never lingers
            if (not sup.switching or sup.stop_requested) and not decidelaunch.is_decide(sup.meta):
                sup.linger()
        except Exception as exc:  # report, never leave a silent dead session
            sup.state['status'] = 'failed'
            sup.event('failed', error=f'supervisor crashed: {exc!r}', category='internal',
                      reason='autopilot helper error')
            raise
        finally:
            sup.remove_runner_folder()
    finally:
        jobs.release_job(method, label)  # the last step, also after a crash
