"""`design merge`: merge the published commit of a story into the integration branch.

The shared Git and file helpers come from steps; steps does not import this module.
"""
from pathlib import Path

from . import common
from .common import now, read_json
from .backlog import land_items
from .design import parse_steps, render_steps
from .flows import (
    FlowError, add_history, edit_flow, free_dependents, ready_steps, require_flow,
    run_flow_command, set_step, step_id, with_lease)
from .gitlock import git_lock, publish_lock
from .steps import (
    NAV, commit_paths, git, is_ancestor, push_branch, read_text, require_checkout, require_epic,
    require_step, tail, write_text)


def last_run(flow, sid):
    """(session, status) of the newest run session of a story, or (None, None)."""
    root = common.state_root() / 'sessions'
    found = []
    for d in (root.iterdir() if root.is_dir() else ()):
        meta = read_json(d / 'session.json', {}) or {}
        if meta.get('flow') == flow and meta.get('kind') == 'run' and \
                step_id(meta.get('step')) == sid:
            found.append((meta.get('created') or 0, d.name, d))
    if not found:
        return None, None
    _, name, d = max(found)
    return name, (read_json(d / 'state.json', {}) or {}).get('status')


def check_run(flow, sid, step, state, wt, branch, retry=False):
    """FlowError unless the story has a finished, published run that is new to the epic.

    A retry of an interrupted merge takes a commit that the epic already has.
    """
    if state not in ('running', 'merging') and not (state == 'blocked' and step.get('conflicts')):
        raise FlowError(f'story {sid} is {state}: design merge takes a story whose run ended '
                        'done and that was published')
    session, status = last_run(flow, sid)
    if not session:
        raise FlowError(f'story {sid} has no run session: run it in its worktree with run '
                        f'--plan P --flow {flow} --step {sid}')
    if status != 'done':
        raise FlowError(f"the last run of story {sid} ({session}) is {status or 'unknown'}, "
                        'not done: finish or resume it, then publish and merge')
    sha = step.get('published_sha')
    if not step.get('pr') or not sha:
        raise FlowError(f'story {sid} has no pull request yet: run publish {session} --step '
                        f'{sid} first')
    # A run after the merge commit that adds nothing has nothing to publish: publish records
    # nothing for a branch without commits ahead of the epic.
    nothing_new = retry and is_ancestor(wt, sha, branch) \
        and is_ancestor(wt, f"refs/heads/{step.get('branch')}", branch)
    published = (step.get('published_session'), step.get('published_status'))
    if not nothing_new and published != (session, 'done'):
        raise FlowError(f'the published commit of story {sid} is not from the finished run '
                        f'{session}: run publish {session} --step {sid} first')
    if git(wt, 'cat-file', '-e', f'{sha}^{{commit}}')[0] != 0:
        raise FlowError(f'the published commit {sha[:12]} of story {sid} is not in the '
                        'repository: publish the story again')
    if not retry and is_ancestor(wt, sha, branch):
        raise FlowError(f'the published commit {sha[:12]} of story {sid} is already in {branch}: '
                        'publish the new work of the story first')
    if state == 'blocked' and step.get('conflict_sha') == sha:
        raise FlowError(f'story {sid} still has the commit that conflicted ({sha[:12]}): merge '
                        f'{branch} into the story branch, resolve the conflicts, publish again')


def begin_merge(flow, sid, state, sha):
    """Store `merging` with the published commit before Git changes anything."""
    with edit_flow(flow) as info:
        step = require_step(info, sid)
        if (step.get('state') or 'queued') != state:
            raise FlowError(f"story {sid} changed to {step.get('state')} meanwhile: try again")
        step.update(state='merging', merging_sha=sha)
        add_history(step, state, 'merging', 'design merge')


def abort_leftover(wt):
    """Abort a merge that an interrupted design merge left in the integration worktree."""
    if git(wt, 'rev-parse', '-q', '--verify', 'MERGE_HEAD')[0] == 0:
        git(wt, 'merge', '--abort')


def merge_commit(wt, sha, message):
    """Merge sha with --no-ff: None, or the conflicting files (the merge is aborted then)."""
    code, out = git(wt, 'merge', '--no-ff', '--no-edit', '-m', message, sha, timeout=300)
    if code == 0:
        return None
    _, names = git(wt, 'diff', '--name-only', '--diff-filter=U')
    conflicts = [n for n in (names or '').splitlines() if n.strip()]
    git(wt, 'merge', '--abort')
    if not conflicts:
        raise FlowError(f'git merge of {sha[:12]} failed in {wt}: {tail(out)}')
    return conflicts


def update_epic_files(flow, sid, wt):
    """Render the story table with sid done and add the README links of its backlog items.

    Returns the paths to commit (only the changed ones are committed).
    """
    info = require_flow(flow)
    rel = info['design']['path']
    path = Path(wt) / rel
    raw = read_text(path)
    states = {k: dict(v) for k, v in info['steps'].items()}
    states[sid]['state'] = 'done'
    text = render_steps(raw, parse_steps(raw)[0], states)
    if text != raw:
        write_text(path, text)
    landed = land_items(flow, wt, step=sid)
    return [rel, NAV] + [i['file'] for i in landed]


def finish_merge(flow, sid, wt, result):
    """Set the story done (after the push) and queue the stories its conflict blocked."""
    head = git(wt, 'rev-parse', 'HEAD')[1]
    with edit_flow(flow) as info:
        step = require_step(info, sid)
        old = step.get('state')
        step.update(state='done', merged_sha=head, merged_at=now())
        for key in ('merging_sha', 'manual_block', 'conflicts', 'conflict_sha'):
            step.pop(key, None)
        add_history(step, old, 'done', 'design merge')
        freed = free_dependents(info['steps'], sid)
        return dict(result, state='done', merged_sha=head, unblocked=freed,
                    ready=ready_steps(info))


def merge_step(flow, sid):
    """`design merge`: merge the published commit of a story into epic/<slug>; one at a time.

    The order is: check the run, store `merging`, merge (--no-ff, the published commit, not
    the local step head), render the table and the README, commit, push, set `done`. A retry
    after an interruption checks the run again (it can be resumed meanwhile) and skips each
    part that is already done, so it never makes a second merge commit. A conflict aborts the
    merge and blocks the story with the conflicting files. A publish of the story that is in
    progress ends first.
    """
    sid = step_id(sid)
    with git_lock(flow):
        require_step(require_flow(flow), sid)  # only a known story names a lock file
        with publish_lock(flow, sid):
            return merge_locked(flow, sid)


def merge_locked(flow, sid):
    """merge_step while it holds the Git lock and the publish lock of the story."""
    info = require_flow(flow)
    epic = require_epic(info)
    step = require_step(info, sid)
    state = step.get('state') or 'queued'
    wt, branch = epic['worktree'], epic['branch']
    result = {'flow': flow, 'step': sid, 'epic': branch, 'merged': True}
    if state == 'done':
        return dict(result, state='done', already=True, merged_sha=step.get('merged_sha'),
                    ready=ready_steps(info))
    sha = step.get('published_sha')
    require_checkout(wt, branch)  # before the abort: another branch has its own merge
    abort_leftover(wt)
    retry = state == 'merging' and bool(sha) and step.get('merging_sha') == sha
    check_run(flow, sid, step, state, wt, branch, retry)
    if not retry:
        begin_merge(flow, sid, state, sha)
    result.update(published_sha=sha, retry=retry, merge_commit=None)
    if not is_ancestor(wt, sha, branch):
        pr = f" ({step['pr']})" if step.get('pr') else ''
        conflicts = merge_commit(wt, sha, f"Merge story {sid}: {step.get('title')}{pr}")
        if conflicts is not None:
            out = set_step(flow, sid, 'blocked', reason='merge conflict in '
                           f"{branch}: {', '.join(conflicts[:5])}",
                           extra={'conflicts': conflicts, 'conflict_sha': sha})
            return dict(result, merged=False, state='blocked', conflicts=conflicts,
                        blocked=out['blocked'], ready=out['ready'])
        result['merge_commit'] = git(wt, 'rev-parse', 'HEAD')[1]
    paths = update_epic_files(flow, sid, wt)
    result['table_commit'] = commit_paths(wt, paths, f'docs(epic): story {sid} done')
    result['pushed'] = push_branch(wt, epic['remote'], branch)
    return finish_merge(flow, sid, wt, result)


def cmd_design_merge(args):
    with with_lease(args, args.flow, 'design merge'):
        run_flow_command(merge_step, args.flow, args.step)
