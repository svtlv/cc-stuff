"""Is the commit that the merge takes the newest one of the story branch (Story 12)?

`design merge` takes the published commit of `flow.json`. The checks belong to the head of the
request on the host. So `conductend` merges only when the three places have the same commit:

    the story worktree ──► the published commit ◄── the story branch on the remote
       `unpublished`          (flow.json)              `pushed_elsewhere`
                                                              │ a newer commit
                                                              ▼
                                  `fast_forward`: take it into the story worktree

Note: a story with another commit in one of the two places (`newer`), or with a publish that did
not end (`published`), is `behind`: it goes back to the stage `ran`. There `conductend` publishes
the newest commit and waits for its checks. A commit that the epic on the remote already has
(`in_epic`) is no newer one.

Rules:
- The user can push a fix from another clone while a question waits. Then the checks pass for
  that fix, and the published commit is still the one whose checks failed.
- `fast_forward` makes no commit and loses none. If it is not possible, the caller asks the user.
- A remote that Git cannot read counts as another commit: no merge follows.
- A refusal with no network asks no question (`offline`): its timer would stop the flow of a user
  who is away. A later pass tries again.

`publish_story` runs the publish itself, and `merge_story` runs `design merge`. `conductsimple` uses
`publish_story` and `no_network` for the run of a SIMPLE flow, which has no story and no epic.

Layer: it imports `common`, `conductprompt`, `decide`, `epicmerge`, `flows`, `gitlock`, `journal`,
`netwait`, `publish`, `readiness`, `remotes` and `steps`. `conductend` and `conductsimple` import
it.
"""
import argparse
import contextlib
import io
import json
import os
import sys

from . import (
    common, conductprompt, decide, epicmerge, flows, gitlock, journal, netwait, publish, readiness,
    remotes, steps)

# what a refused publish or merge raises: `common.die`, a wrong state, a held lock or a lost folder
REFUSALS = (SystemExit, flows.FlowError, common.LockTimeout, journal.JournalError, OSError)


def open_op(flow, kind, sid):
    """True while the journal of this operation of the story is open: a kill stopped it."""
    return any(str(rec.get('key')) == sid
               for rec in journal.open_ops(journal.ops_dir(flow=flow), kind))


def published(flow, sid, step, session):
    """True when the last publish of the story ended, for this done run: with a request, or with
    no request tool for the host (`publish.NO_TOOL`). `publish` records the pushed commit before
    it looks for the request, so `published_sha` alone does not show an end."""
    return (step.get('published_session'), step.get('published_status')) == (session, 'done') \
        and bool(step.get('published_sha')) \
        and bool(step.get('pr') or step.get('pr_skipped') == publish.NO_TOOL) \
        and not open_op(flow, 'publish', sid)


def publish_story(flow, sid, session, wt, title=None, body_file=None):
    """`AP publish <session> --step <sid>` in the story worktree: (its JSON result, the problem or
    None). The run of a SIMPLE flow has no sid (None), and its own title and text."""
    args = argparse.Namespace(session=session, step=sid, base=None, mode=None, title=title,
                              body_file=body_file, draft=False, guard_stop=sid is None)
    out, result, problem = io.StringIO(), {}, None
    try:
        with contextlib.redirect_stdout(out), decide.in_folder(wt or '.'):
            publish.publish_run(args)
    except REFUSALS as exc:
        problem = conductprompt.problem_of(exc, out.getvalue())
    sys.stdout.write(out.getvalue())
    if problem is None:
        result = json.loads(out.getvalue().strip().splitlines()[-1])
    return result, problem


def merge_story(flow, sid, expect=None, expect_pr=None):
    """`AP design merge <sid>`, outside the story worktree that its cleanup removes: (its result,
    the problem or None). A `done` story gets only its cleanup again. expect, expect_pr: the checked
    commit and request; another published one gives {'changed': True}."""
    try:
        return epicmerge.merge_step(flow, sid, expect, expect_pr), None
    except epicmerge.CommitChanged:
        return {'changed': True}, None
    except REFUSALS as exc:
        return {}, conductprompt.problem_of(exc, '')


def unpublished(step):
    """True when the tip of the story branch is not the published commit. False when Git cannot
    tell."""
    wt = step.get('worktree')
    tip = readiness.branch_tip(wt, step.get('branch')) if wt and os.path.isdir(wt) else None
    return bool(tip) and tip != step.get('published_sha')


def epic_remote(flow):
    """(folder, remote name, its push URL) of the remote of the epic."""
    info = flows.load_flow(flow) or {}
    epic_data = info.get('epic') or {}
    folder = epic_data.get('worktree') or info.get('repo')  # the story worktree can be gone
    return (folder, *remotes.git_remote(folder, epic_data.get('remote')))


def remote_tip(flow, step):
    """The commit of the story branch on the remote of the epic: '' with no such branch (or no
    remote), None when Git cannot read it."""
    folder, remote, _ = epic_remote(flow)
    return remotes.remote_sha(folder, remote, step.get('branch')) if remote else ''


def pushed_elsewhere(flow, step):
    """True when the story branch on the remote is not the published commit, or when Git cannot
    read it: the checks of the request can belong to another commit than the merge takes."""
    return remote_tip(flow, step) not in ('', step.get('published_sha'))


def in_epic(flow, tip):
    """True when the integration branch on the remote has the commit tip."""
    folder, remote, _ = epic_remote(flow)
    branch = ((flows.load_flow(flow) or {}).get('epic') or {}).get('branch')
    there = remotes.remote_sha(folder, remote, branch) if remote and branch else ''
    if not there:
        return False
    remotes.fetch_pushed(folder, remote, branch)
    return steps.git(folder, 'merge-base', '--is-ancestor', tip, there)[0] == 0


def newer(flow, step):
    """True when the story has another commit than the published one, here or on the remote, and
    the epic does not have it yet. The user can push a commit and merge the request on the host:
    then nothing is left to publish, and a new request would be refused."""
    tips = []
    if unpublished(step):
        tips.append(readiness.branch_tip(step['worktree'], step['branch']))
    if pushed_elsewhere(flow, step):
        tips.append(remote_tip(flow, step))
    return any(not tip or not in_epic(flow, tip) for tip in tips)


def behind(flow, sid, step, session):
    """True when the published commit of the story cannot merge yet: the story has a commit that no
    publish recorded, also one that is only on the remote, or its publish did not end (a kill or a
    time limit before its request). The story goes back to `ran`: its checks must pass first."""
    return not published(flow, sid, step, session) or newer(flow, step)


def offline(flow, what, problem):
    """`no_network` for the remote of the epic."""
    branch = ((flows.load_flow(flow) or {}).get('epic') or {}).get('branch')
    return no_network(flow, epic_remote(flow), branch, what, problem)


def no_network(flow, place, branch, what, problem):
    """True when the network to a remote is off: a refusal is no fault then, and a later pass tries
    what again. The flow log gets one note for each what, with the problem. place: the folder, the
    name of the remote and its push URL; branch: a branch that the remote has.

    Both signs are necessary: the address of the remote does not answer, and Git cannot read the
    remote. A host behind an SSH jump host does not answer, but Git reads it: its refusal is real.
    A remote with no host (a local folder) is never off."""
    folder, remote, url = place
    address = remotes.connect_url(url, folder)
    if not address or netwait.online(address):
        return False
    if remotes.remote_sha(folder, remote, branch) is not None:
        return False
    text = f'the network is off: the conductor tries the {what} again'
    if not conductprompt.logged(flow, kind='note', text=text):
        conductprompt.note(flow, text, f'it asks no question for a lost network: {problem}')
    return True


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
            remotes.fetch_pushed(wt, remotes.git_remote(wt, recorded)[0], branch)
            steps.git(wt, 'merge', '--ff-only', tip, timeout=300)
            if readiness.branch_tip(wt, branch) != tip:
                return f'{newer} cannot fast-forward to it: merge it there by hand'
    except (flows.FlowError, common.LockTimeout, OSError) as exc:
        return conductprompt.problem_of(exc, '')
    conductprompt.note(
        flow, f'the conductor took the commit {tip[:12]} of story {sid} from the remote',
        'somebody pushed it from another place')
    return None
