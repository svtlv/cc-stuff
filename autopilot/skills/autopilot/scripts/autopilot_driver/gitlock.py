"""The Git locks of a flow: design merge, story publishes and story run launches."""
import contextlib

from . import common
from .flows import FlowError, launch_problem, load_flow, step_id


def git_lock(flow, wait=None):
    """One Git change of the integration branch at a time: worktrees, merges, the final PR."""
    return common.file_lock(common.flow_dir(flow, create=True) / 'git.lock', wait=wait)


@contextlib.contextmanager
def idle_git_lock(flow):
    """git_lock without a wait: True while it is held here, False when a command holds it."""
    lock = git_lock(flow, wait=0)
    try:
        lock.__enter__()
    except common.LockTimeout:
        yield False
        return
    try:
        yield True
    finally:
        lock.__exit__(None, None, None)


def git_guard(flow):
    """The lock factory of a Git change of a single run or run --new-worktree: git_lock of a
    flow that has a flow.json, else no lock."""
    if flow and load_flow(flow) is not None:
        return lambda: git_lock(flow)
    return contextlib.nullcontext


def publish_lock(flow, step):
    """One publish or merge of a story at a time, so the recorded commit is the last pushed one.

    design merge takes it inside git_lock; a publish never takes git_lock.
    """
    return common.file_lock(common.flow_dir(flow, create=True) / f'publish-{step_id(step)}.lock')


def require_launch(flow, info=None):
    """FlowError for a pending or stopped flow.

    A command that changes Git calls it again while it holds git_lock: a `flow stop` can come
    during its network checks or its wait for the lock.
    """
    problem = launch_problem(flow, info)
    if problem:
        raise FlowError(problem)


@contextlib.contextmanager
def story_launch(flow, step):
    """Hold git_lock while the runner of a story starts; a merged story starts no run.

    So no run starts while design merge takes its story. A run that is no story of a flow
    (step None) takes no lock.
    """
    if step is None or load_flow(flow) is None:
        yield
        return
    with git_lock(flow):
        sid = step_id(step)
        if ((load_flow(flow) or {}).get('steps') or {}).get(sid, {}).get('state') == 'done':
            raise FlowError(f'story {sid} is done (merged): it starts no new run')
        yield
