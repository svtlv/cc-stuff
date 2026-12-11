"""Is the commit that the merge takes the newest one of the story branch (Story 12)?

`design merge` takes the published commit of `flow.json`. The checks belong to the head of the
request on the host. So `conductend` merges only when the three places have the same commit:

    the story worktree ──► the published commit ◄── the story branch on the remote
       `unpublished`          (flow.json)              `pushed_elsewhere`
                                                              │ a newer commit
                                                              ▼
                                  `fast_forward`: take it into the story worktree

Note: a story with another commit in one of the two places goes back to the stage `ran`. There
`conductend` publishes the newer commit and waits for its checks.

Rules:
- The user can push a fix from another clone while a question waits. Then the checks pass for
  that fix, and the published commit is still the one whose checks failed.
- `fast_forward` makes no commit and loses none. If it is not possible, the caller asks the user.
- A remote that Git cannot read counts as another commit: no merge follows.

Layer: it imports `common`, `conductprompt`, `flows`, `gitlock`, `readiness`, `remotes` and
`steps`. Its caller is `conductend`.
"""
import os

from . import common, conductprompt, flows, gitlock, readiness, remotes, steps


def unpublished(step):
    """True when the tip of the story branch is not the published commit. False when Git cannot
    tell."""
    wt = step.get('worktree')
    tip = readiness.branch_tip(wt, step.get('branch')) if wt and os.path.isdir(wt) else None
    return bool(tip) and tip != step.get('published_sha')


def remote_tip(flow, step):
    """The commit of the story branch on the remote of the epic: '' with no such branch (or no
    remote), None when Git cannot read it."""
    info = flows.load_flow(flow) or {}
    epic_data = info.get('epic') or {}
    folder = epic_data.get('worktree') or info.get('repo')  # the story worktree can be gone
    remote, _ = remotes.git_remote(folder, epic_data.get('remote'))
    return remotes.remote_sha(folder, remote, step.get('branch')) if remote else ''


def pushed_elsewhere(flow, step):
    """True when the story branch on the remote is not the published commit, or when Git cannot
    read it: the checks of the request can belong to another commit than the merge takes."""
    return remote_tip(flow, step) not in ('', step.get('published_sha'))


def fast_forward(flow, sid, step):
    """Take the commits that somebody pushed to the story branch from another place into the story
    worktree: None (also when there is nothing to take), or the problem. It is a fast-forward
    only, so it makes no commit and loses none."""
    wt, branch = step.get('worktree') or '.', step.get('branch')
    try:
        with gitlock.publish_lock(flow, sid):
            tip = remote_tip(flow, step)
            if tip in ('', step.get('published_sha')):
                return None
            if tip is None:
                return 'cannot read the story branch on the remote: check the network and the login'
            newer = f'the remote has the commit {tip[:12]} of {branch}, and the story worktree'
            if steps.git(wt, 'symbolic-ref', '-q', 'HEAD') != (0, f'refs/heads/{branch}'):
                return f'{newer} is not on this branch'
            recorded = (flows.load_flow(flow).get('epic') or {}).get('remote')
            steps.git(wt, 'fetch', remotes.git_remote(wt, recorded)[0], f'refs/heads/{branch}',
                      timeout=300)
            steps.git(wt, 'merge', '--ff-only', tip, timeout=300)
            if readiness.branch_tip(wt, branch) != tip:
                return f'{newer} cannot fast-forward to it: merge it there by hand'
    except (flows.FlowError, common.LockTimeout, OSError) as exc:
        return conductprompt.problem_of(exc, '')
    conductprompt.note(
        flow, f'the conductor took the commit {tip[:12]} of story {sid} from the remote',
        'somebody pushed it from another place')
    return None
