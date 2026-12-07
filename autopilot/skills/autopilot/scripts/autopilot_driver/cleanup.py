"""Remove the worktree and the branches of merged work: a story, or the run of a simple flow.

Nothing goes that can hold work: a worktree with changes or untracked files, with a live
session of the flow or with this command inside it stays, and so does everything when the
remote branch has a commit that is not merged. The worktree goes without --force, then the
remote branch, then the local branch with -d. Each part is safe to run again, so a kill
between two of them is finished by the same command.
"""
import json
import os
from pathlib import Path

from . import common
from .backlog import same_path
from .flows import FlowError, edit_flow, flow_sessions, record_step, require_flow
from .gitlock import git_lock
from .ini import router_log_path
from .layout import inside
from .publish import pr_tool
from .remotes import git_remote, remote_sha
from .routerlog import KEPT_LOG
from .steps import git, is_ancestor, require_step, tail, untracked_configs
from .worktree import RUNNER_PROGRESS, branch_owner, porcelain_paths, worktree_of

SHOWN = 5  # paths named in a reason
CLEANUP_POINTS = ('cleanup.removed', 'cleanup.pushed')  # test-only


def untracked(folder, name):
    return git(folder, 'ls-files', '--error-unmatch', '--', name)[0] != 0


def config_copies(source, folder, dirty):
    """The dirty files of folder that are untracked copies of a config of source, byte for byte:
    copy_configs made them, and they are no work of the story."""
    configs = set(untracked_configs(source))
    found = []
    for name in dirty:
        copy, original = Path(folder) / name, Path(source) / name
        if name in configs and untracked(folder, name) and copy.is_file() and copy.read_bytes() == original.read_bytes():
            found.append(name)
    return found


def sessions_in(flow, folder):
    """(entry of flow_sessions, session folder, its repo) of each session that works in folder."""
    for s in flow_sessions(flow):
        sdir = common.state_root() / 'sessions' / s['session']
        repo = (common.read_json(sdir / 'session.json', {}) or {}).get('repo')
        if repo and inside(repo, folder):
            yield s, sdir, repo


def keep_router_logs(flow, folder):
    """Copy the router log that lies inside folder to each session that wrote it: the removal of
    the worktree deletes the ignored log, and the report reads the models from it."""
    for _, sdir, repo in sessions_in(flow, folder):
        log = router_log_path(repo)
        if log and log.is_file() and inside(log, folder):
            common.atomic_write(sdir / KEPT_LOG, log.read_bytes())


def folder_blockers(flow, repo, folder):
    """(reasons to keep the worktree folder, the files to delete before the removal: config
    copies and untracked runner logs)."""
    reasons = []
    alive = [s['session'] for s, _, _ in sessions_in(flow, folder) if s['alive']]
    if alive:
        reasons.append(f"a live session works in it ({', '.join(alive)})")
    try:
        here = os.getcwd()
    except OSError:
        here = None
    if here and inside(here, folder):
        reasons.append('this command runs inside it: run it from another folder')
    dirty = porcelain_paths(str(folder))
    copies = config_copies(repo, folder, dirty)
    # a repository with no ignore rule for the runner logs: they are no work of the story
    copies += [p for p in dirty if p.startswith(RUNNER_PROGRESS) and untracked(folder, p)]
    left = [p for p in dirty if p not in copies]
    if left:
        more = f' and {len(left) - SHOWN} more' if len(left) > SHOWN else ''
        reasons.append(f"it has changes or untracked files: {', '.join(left[:SHOWN])}{more}")
    return reasons, copies


def log_once(flow, kind, branch, text, reason):
    """One decision line of the clean-up of branch: a second try with the same result adds none."""
    folder = common.flow_dir(flow)
    if any(d.get('cleanup') == branch and d.get('text') == text
           for d in common.read_jsonl(folder / 'decisions.jsonl')):
        return
    common.log_decision(folder, kind=kind, by='autopilot', cleanup=branch, text=text,
                        reason=reason)


def remove_work(flow, repo, branch, recorded, remote, merged, home, label):
    """Remove the worktree of branch (recorded: its folder in flow.json), the remote branch and
    the local branch of label. merged(tip) says whether the remote tip is merged; home is the
    checkout that `git branch -d` runs in.

    Returns {removed (the worktree is gone), done (nothing is left), worktree, branch,
    remote_branch, local_branch ('deleted', 'gone' or 'kept'), kept: [reasons]}. It never
    raises for a refusal: the reasons are in the result and in one decision line.
    """
    registered = worktree_of(str(repo), branch)
    folder = registered or recorded
    out = {'removed': False, 'done': False, 'worktree': folder, 'branch': branch,
           'remote_branch': 'kept', 'local_branch': 'kept', 'kept': []}
    reasons, copies, tip = [], [], None
    has_local = git(repo, 'rev-parse', '--verify', '-q', f'refs/heads/{branch}')[0] == 0
    if has_local and branch_owner(repo, branch) not in (flow, None):
        reasons.append(f'another flow owns the branch {branch}')
    if folder and Path(folder).is_dir():
        if same_path(folder, repo):
            reasons.append('it is the checkout of the flow')
        elif not registered:
            reasons.append(f'the folder does not have {branch} checked out')
        else:
            found, copies = folder_blockers(flow, repo, folder)
            reasons += found
    if remote:
        tip = remote_sha(repo, remote, branch)
        if tip is None:
            reasons.append(f'cannot read the branches of {remote}')
        elif tip and not merged(tip):
            reasons.append(f'the remote branch {remote}/{branch} has commits that are not merged '
                           f'({tip[:12]})')

    def keep():
        out['kept'] = reasons
        what = f'the worktree {folder} and the branch' if not out['removed'] else 'the branch'
        log_once(flow, 'recovery', branch, f"Kept {what} {branch} of {label}: "
                 f"{'; '.join(reasons)}", 'the clean-up removes nothing that can hold work; fix '
                 'the cause, then run the same command again')
        return out

    if reasons:
        return keep()
    if registered:
        keep_router_logs(flow, folder)
        for name in copies:  # git worktree remove refuses untracked files
            (Path(folder) / name).unlink()
        code, msg = git(repo, 'worktree', 'remove', registered, timeout=120)
        if code != 0:
            reasons.append(f'git worktree remove failed: {tail(msg)}')
            return keep()
    out['removed'] = True
    common.crash_point('cleanup.removed')
    if tip:
        # the lease: a branch that moved since the check stays
        code, msg = git(repo, 'push', f'--force-with-lease=refs/heads/{branch}:{tip}', remote,
                        '--delete', f'refs/heads/{branch}', timeout=300)
        if code != 0 and remote_sha(repo, remote, branch) != '':
            reasons.append(f'git push {remote} --delete {branch} failed: {tail(msg)}')
            return keep()
        out['remote_branch'] = 'deleted'
    else:
        out['remote_branch'] = 'gone'
    common.crash_point('cleanup.pushed')
    if not has_local:
        out.update(local_branch='gone', done=True)
        return out
    # without an upstream, -d asks only whether HEAD of home has the commits of the branch
    git(repo, 'branch', '--unset-upstream', branch)
    code, msg = git(home, 'branch', '-d', branch)
    if code == 0:
        out.update(local_branch='deleted', done=True)
        return out
    out['kept'] = [f'git branch -d refused: {tail(msg)}']
    log_once(flow, 'note', branch, f'Kept the local branch {branch} of {label}: git branch -d '
             'refused it', tail(msg))
    return out


def clean_story(flow, sid):
    """The clean-up of a merged story (design merge): its worktree and branches. Records
    worktree_removed in the step, and cleaned when nothing is left."""
    info = require_flow(flow)
    step, epic, repo = require_step(info, sid), info.get('epic') or {}, info['repo']
    branch = step.get('branch')
    if not branch or step.get('cleaned'):
        return {'removed': bool(step.get('worktree_removed')), 'done': True, 'already': True,
                'branch': branch, 'kept': []}
    wt = epic.get('worktree')
    on_epic = bool(wt) and Path(wt).is_dir() and \
        git(wt, 'symbolic-ref', '-q', 'HEAD') == (0, f"refs/heads/{epic['branch']}")
    out = remove_work(flow, repo, branch, step.get('worktree'), epic.get('remote'),
                      lambda tip: is_ancestor(repo, tip, epic['branch']),
                      wt if on_epic else repo, f'story {sid}')
    if out['removed']:
        record_step(flow, sid, worktree_removed=True, cleaned=out['done'] or None)
    return out


def pr_state(repo, host, url):
    """(state: 'merged', 'open' or 'closed', head commit) of the pull request at url."""
    if host == 'github':
        argv = ['gh', 'pr', 'view', url, '--json', 'state,headRefOid']
    else:  # glab takes only the number, so the repository is apart
        argv = ['glab', 'mr', 'view', url.rstrip('/').rsplit('/', 1)[-1], '--repo',
                url.split('/-/')[0], '--output', 'json']
    code, view = common.run_quiet(argv, cwd=str(repo), timeout=60, stderr=False)
    try:
        found = json.loads(view) if code == 0 else None
    except ValueError:
        found = None
    if not isinstance(found, dict) or not found.get('state'):
        raise FlowError(f'cannot look up the pull request {url} ({argv[0]} exit {code}): check '
                        'the network and the login of the tool, then run the same command again')
    state = str(found['state']).lower()
    state = 'open' if state == 'opened' else state
    return state, found.get('headRefOid' if host == 'github' else 'sha')


def clean_flow(flow):
    """`flow cleanup`: remove the run worktree of a simple flow when its pull request is merged.

    A squash or rebase merge leaves no ancestor, so the remote branch also counts as merged
    when its tip is the head commit of the merged request.
    """
    info = require_flow(flow)
    if info.get('kind') == 'complex':
        raise FlowError(f'flow {flow} is complex: design merge removes the worktree of each story')
    run, published = info.get('run') or {}, info.get('publish') or {}
    branch = run.get('branch')
    if not branch:
        raise FlowError(f'flow {flow} has no run worktree: there is nothing to remove')
    if run.get('cleaned'):
        return {'flow': flow, 'removed': True, 'done': True, 'already': True, 'branch': branch,
                'kept': []}
    if not published.get('pr') or published.get('branch') != branch:
        raise FlowError(f'flow {flow} has no pull request of {branch}: publish the run first')
    repo, url = info['repo'], published['pr']
    with git_lock(flow):
        remote, remote_url = git_remote(repo, published.get('remote'))
        if not remote_url:
            raise FlowError(f'the remote {remote} of the pull request is gone: add it again')
        host, why = pr_tool(repo, remote_url)
        if why:
            raise FlowError(f'cannot ask for the state of {url}: {why}')
        state, head = pr_state(repo, host, url)
        if state != 'merged':
            return {'flow': flow, 'removed': False, 'done': False, 'branch': branch, 'pr': url,
                    'state': state, 'kept': [f'the pull request {url} is {state}, not merged']}
        base = published.get('base') or run.get('base')

        def merged(tip):
            return tip == head or any(
                git(repo, 'merge-base', '--is-ancestor', tip, ref)[0] == 0
                for ref in (f'refs/heads/{base}', f'refs/remotes/{remote}/{base}'))

        out = remove_work(flow, repo, branch, run.get('path'), remote, merged, repo,
                          'the run')
    if out['removed']:
        with edit_flow(flow) as info:
            info['run'].update(worktree_removed=True, **({'cleaned': True} if out['done'] else {}))
    return dict(out, flow=flow, pr=url, state=state)
