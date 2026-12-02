"""Design steps in Git: the integration branch epic/<slug>, step worktrees, merges, the final PR."""
import re
import shutil
from pathlib import Path

from . import common
from .common import now, read_json
from .backlog import README, land_items
from .design import check_design, parse_steps, render_steps
from .flows import (
    FlowError, add_history, design_problem, design_rel, edit_flow, free_dependents,
    launch_problem, ready_steps, record_step, require_flow, run_flow_command, set_design,
    set_step, step_id, with_lease)
from .layout import BACKLOG_DIR
from .place import REPO_CONFIGS, change_type, sibling_path
from .publish import (
    BaseMismatch, TOOLS, git_remote, open_pr, remote_host, remote_sha, url_hostname)
from .worktree import porcelain_paths, worktree_of

EPIC_PREFIX = 'epic/'
SLUG_LIMIT = 40  # characters of a story title in its branch name
NAV = f'{BACKLOG_DIR}/{README}'


def tail(text):
    return ((text or '').strip().splitlines() or ['?'])[-1][:300]


def git(cwd, *argv, timeout=60):
    return common.run_quiet(['git', *argv], cwd=str(cwd), timeout=timeout)


def git_ok(cwd, *argv, timeout=60, what=None):
    code, out = git(cwd, *argv, timeout=timeout)
    if code != 0:
        raise FlowError(f"{what or 'git ' + argv[0]} failed in {cwd}: {tail(out)}")
    return out


def slugify(text, limit=SLUG_LIMIT):
    return re.sub(r'[^a-z0-9]+', '-', str(text or '').lower()).strip('-')[:limit].rstrip('-')


def design_slug(rel):
    """The slug of a design file: docs/designs/20261201-digest.md gives digest."""
    stem = Path(rel).stem
    return slugify(re.sub(r'^[\d-]+', '', stem) or stem, limit=80) or 'epic'


def git_lock(flow):
    """One Git change of the integration branch at a time: worktrees, merges, the final PR."""
    return common.file_lock(common.flow_dir(flow, create=True) / 'git.lock')


def require_epic(info):
    epic = info.get('epic') or {}
    if not epic.get('branch') or not epic.get('worktree'):
        raise FlowError(f"flow {info.get('flow')} has no integration branch: run design start "
                        'first')
    return epic


def require_step(info, sid):
    step = (info.get('steps') or {}).get(sid)
    if step is None:
        raise FlowError(f"flow {info.get('flow')} has no story {sid}; its stories: "
                        f"{', '.join(info.get('steps') or {}) or 'none'}")
    return step


def is_ancestor(folder, sha, branch):
    return git(folder, 'merge-base', '--is-ancestor', sha, f'refs/heads/{branch}')[0] == 0


def publish_access(repo):
    """The remote and the signed-in pull request tool of repo; FlowError when one is missing.

    Every story merge needs a pull request, so a COMPLEX flow starts only with both.
    """
    remote, url = git_remote(repo)
    if not remote:
        raise FlowError('the repository has no git remote: every story goes through a pull '
                        'request; add one (git remote add origin <url>) and start again')
    host = remote_host(url)
    tool = TOOLS.get(host)
    if not tool:
        raise FlowError(f'no pull request support for {url}: autopilot opens pull requests '
                        'with gh (GitHub) or glab (GitLab)')
    if not shutil.which(tool):
        raise FlowError(f'{tool} is not installed: install it and log in ({tool} auth login), '
                        'because every story goes through a pull request')
    hostname = url_hostname(url)
    code, out = common.run_quiet([tool, 'auth', 'status'] +
                                 (['--hostname', hostname] if hostname else []), timeout=30)
    if code != 0:
        where = f' to {hostname}' if hostname else ''
        raise FlowError(f'{tool} is not logged in{where}: run "{tool} auth login" and start '
                        f'again ({tail(out)})')
    return {'remote': remote, 'url': url, 'host': host, 'tool': tool, 'hostname': hostname}


def untracked_configs(source):
    """The repository configs (and runner scripts) of source that Git does not track."""
    source = Path(source)
    names = [n for n in REPO_CONFIGS if (source / n).is_file()]
    scripts = source / '.ralphex' / 'scripts'
    if scripts.is_dir():
        names += sorted(p.relative_to(source).as_posix() for p in scripts.rglob('*')
                        if p.is_file())
    return [n for n in names if git(source, 'ls-files', '--error-unmatch', '--', n)[0] != 0]


def copy_configs(source, target):
    """Copy the untracked configs of source into the worktree target (no commit)."""
    copied = []
    for name in untracked_configs(source):
        src, dst = Path(source) / name, Path(target) / name
        if dst.is_file() and dst.read_bytes() == src.read_bytes():
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        copied.append(name)
    return copied


def add_worktree(repo, branch, target, start):
    """(path, reused): the worktree of branch, or a new one (a new branch from start)."""
    existing = worktree_of(str(repo), branch)
    if existing and Path(existing).is_dir():
        return existing, True
    if existing:  # the folder was deleted by hand: forget it and make the worktree again
        git(repo, 'worktree', 'prune')
    has = git(repo, 'rev-parse', '--verify', '-q', f'refs/heads/{branch}')[0] == 0
    path, n = Path(target), 2
    while path.exists():
        path = Path(f'{target}-{n}')
        n += 1
    argv = ['worktree', 'add', str(path), branch] if has else \
        ['worktree', 'add', '-b', branch, str(path), start]
    git_ok(repo, *argv, timeout=120, what='git worktree add')
    return str(path), False


def commit_paths(folder, paths, message):
    """Commit the paths that have changes in folder; the new commit, or None when none changed."""
    dirty = set(porcelain_paths(str(folder)))
    paths = [p for p in dict.fromkeys(paths) if p in dirty]
    if not paths:
        return None
    git_ok(folder, 'add', '--', *paths)
    git_ok(folder, 'commit', '-q', '--only', '-m', message, '--', *paths, timeout=120,
           what='git commit')
    return git(folder, 'rev-parse', 'HEAD')[1]


def push_branch(folder, remote, branch):
    """Push branch when the remote does not have its commit; True when it pushed. Never forced."""
    local = git_ok(folder, 'rev-parse', f'refs/heads/{branch}')
    if remote_sha(folder, remote, branch) == local:
        return False
    code, out = git(folder, 'push', '-u', remote, f'{branch}:{branch}', timeout=300)
    if code != 0:
        raise FlowError(f'git push of {branch} failed (never forced): {tail(out)}')
    return True


def read_text(path):
    return Path(path).read_bytes().decode('utf-8', errors='replace')


def write_text(path, text):
    with open(path, 'w', encoding='utf-8', newline='') as fh:
        fh.write(text)


def start_epic(flow, design_file, cwd=None):
    """`design start`: the integration branch epic/<slug> and its worktree, with the design.

    The design is copied (with the story table) and committed alone; the untracked configs
    are copied, not committed. No other file of the checkout moves. The branch is pushed and
    every story is queued.
    """
    info = require_flow(flow)
    problem = launch_problem(flow, info)
    if problem:
        raise FlowError(problem)
    if info.get('kind') != 'complex':
        raise FlowError(f"flow {flow} is {info.get('kind')}: design start needs a complex flow")
    src = Path(design_file)
    src = (src if src.is_absolute() else Path(cwd or Path.cwd()) / src).resolve()
    root = common.git_root(str(src.parent)) if src.parent.is_dir() else None
    if not src.is_file() or not root:
        raise FlowError(f'the design must be a file inside the repository: {design_file}')
    rel = src.relative_to(Path(root)).as_posix()
    check = check_design(src)
    if check['verdict'] != 'ready':
        raise FlowError('the design is not ready: ' + '; '.join(check['problems']))
    problem = design_problem(info, design_rel(src, root), src)
    if problem:  # the user approves one revision of the epic: that revision starts
        raise FlowError(problem)
    repo = Path(info['repo'])
    access = publish_access(repo)
    base = info.get('base_branch')
    if not base or git(repo, 'rev-parse', '--verify', '-q', f'refs/heads/{base}')[0] != 0:
        raise FlowError(f'the base branch {base} of the flow is not a local branch: start the '
                        'flow on the branch the epic goes into (flow start --base B)')
    slug = design_slug(rel)
    branch, title = EPIC_PREFIX + slug, check['title'] or slug
    with git_lock(flow):
        target = sibling_path(str(repo), branch, {'summary': title})
        wt, reused = add_worktree(repo, branch, target, base)
        dst = Path(wt) / rel
        text = read_text(src)  # the approved revision, also on a second call
        steps, _ = parse_steps(text)
        dst.parent.mkdir(parents=True, exist_ok=True)
        write_text(dst, render_steps(text, steps, info.get('steps') or {}))
        configs = copy_configs(repo, wt)
        commit = commit_paths(wt, [rel], f'docs(design): add the epic {title}')
        pushed = push_branch(wt, access['remote'], branch)
    set_design(flow, dst, wt)
    with edit_flow(flow) as info:
        epic = info.get('epic') or {'started': now()}
        epic.update(branch=branch, slug=slug, worktree=str(wt), base=base, path=rel,
                    remote=access['remote'], host=access['host'], title=title)
        info['epic'], info['stage'] = epic, 'steps'
        return {'flow': flow, 'epic': branch, 'worktree': str(wt), 'base': base, 'design': rel,
                'reused': reused, 'commit': commit, 'pushed': pushed, 'configs': configs,
                'steps': {k: s.get('state') for k, s in info['steps'].items()},
                'ready': ready_steps(info)}


def step_names(info, sid):
    """(branch, worktree folder) of a story: {type}/<slug>-<id>-<title> in <Design-title>-<id>."""
    epic, step = info['epic'], info['steps'][sid]
    title = step.get('title') or f'story {sid}'
    branch = f"{change_type(title)}/{epic['slug']}-{sid}-{slugify(title) or 'story'}"
    return branch, sibling_path(info['repo'], branch, {'summary': f"{epic['title']}-{sid}"})


def open_step(flow, sid):
    """`design worktree`: reserve a story and its slot, then make its branch and worktree.

    The reservation (queued to planning) checks the dependencies and the slots under the
    flow lock. The branch starts from the current epic/<slug>. A failed create queues the
    story again. A story in planning gets its worktree again (reused when it exists).
    """
    sid = step_id(sid)
    info = require_flow(flow)
    problem = launch_problem(flow, info)
    if problem:
        raise FlowError(problem)
    epic = require_epic(info)
    state = require_step(info, sid).get('state') or 'queued'
    if state == 'queued':
        set_step(flow, sid, 'planning', reason='design worktree: the story starts')
    elif state != 'planning':
        raise FlowError(f'story {sid} is {state}: design worktree takes a queued story (queue '
                        f'a failed or blocked one again with design step {sid} --state queued)')
    try:
        with git_lock(flow):
            info = require_flow(flow)
            step = require_step(info, sid)
            branch, target = step_names(info, sid)
            branch = step.get('branch') or branch
            wt, reused = add_worktree(info['repo'], branch, step.get('worktree') or target,
                                      epic['branch'])
            configs = copy_configs(info['repo'], wt)
            head = git(wt, 'rev-parse', 'HEAD')[1]
    except Exception as exc:  # the slot is free again: the story waits for a new try
        set_step(flow, sid, 'queued', reason=f'design worktree failed: {exc}')
        raise
    record_step(flow, sid, branch=branch, worktree=wt, base=epic['branch'], forked_from=head)
    return {'flow': flow, 'step': sid, 'state': 'planning', 'branch': branch, 'worktree': wt,
            'base': epic['branch'], 'forked_from': head, 'reused': reused, 'configs': configs,
            'next': f'cd {wt} and plan the story there: plan --flow {flow} --step {sid}'}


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


def check_run(flow, sid, step, state, wt, branch):
    """FlowError unless the story has a finished, published run that is new to the epic."""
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
    if git(wt, 'cat-file', '-e', f'{sha}^{{commit}}')[0] != 0:
        raise FlowError(f'the published commit {sha[:12]} of story {sid} is not in the '
                        'repository: publish the story again')
    if is_ancestor(wt, sha, branch):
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
    after an interruption skips each part that is already done, so it never makes a second
    merge commit. A conflict aborts the merge and blocks the story with the conflicting files.
    """
    sid = step_id(sid)
    with git_lock(flow):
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
        abort_leftover(wt)
        retry = state == 'merging' and bool(sha) and step.get('merging_sha') == sha
        if not retry:
            check_run(flow, sid, step, state, wt, branch)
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


def epic_body(info):
    """The default description of the final pull request: the epic and its story table."""
    epic = info['epic']
    rows = ['| Story | Title | State | PR |', '|---|---|---|---|']
    for sid, step in (info.get('steps') or {}).items():
        rows.append(f"| {sid} | {step.get('title') or ''} | {step.get('state') or 'queued'} | "
                    f"{step.get('pr') or '—'} |")
    return (f"Epic `{epic.get('path')}`: {epic.get('title')}.\n\n" + '\n'.join(rows) +
            '\n\n(autopilot design publish)\n')


def publish_epic(flow, body=None, title=None):
    """`design publish`: the final pull request from epic/<slug> into the flow's base branch.

    It is a draft while a story is not done. The stored backlog items of stories that did
    not merge are written and committed first. The base is the recorded one; it must be on
    the remote, and an open request of the branch must go into it.
    """
    with git_lock(flow):
        info = require_flow(flow)
        epic = require_epic(info)
        wt, branch, remote = epic['worktree'], epic['branch'], epic['remote']
        base = info.get('base_branch') or epic.get('base')
        landed = land_items(flow, wt, steps=info.get('steps') or {})
        # A failed commit leaves the landed items `merged` but untracked: a retry lands nothing
        # new, so it also takes every dirty file of the backlog folder.
        left = [p for p in porcelain_paths(str(wt)) if p.startswith(f'{BACKLOG_DIR}/')]
        files = [i['file'] for i in landed] + left
        written = [i for i in landed if i['written']] or [p for p in left if p != NAV]
        message = (f'docs(backlog): add {len(written)} item(s) of stories that did not merge'
                   if written else 'docs(backlog): update the navigation')
        backlog = commit_paths(wt, [NAV] + files, message)
        there = remote_sha(wt, remote, base)
        if there is None:
            raise FlowError(f'cannot read the branches of {remote}: check the network and the '
                            'login, then publish again')
        if not there:
            raise FlowError(f'the base branch {base} is not on {remote}: the final pull request '
                            f'goes only into it; push it (git push -u {remote} {base}) and '
                            'publish again')
        pushed = push_branch(wt, remote, branch)
        _, url = git_remote(wt)
        waiting = [k for k, s in info['steps'].items() if s.get('state') != 'done']
        try:
            pr, skipped = open_pr(wt, url, branch, base, title or epic.get('title') or branch,
                                  body or epic_body(info), bool(waiting), strict=True)
        except BaseMismatch as exc:
            raise FlowError(str(exc))
    with edit_flow(flow) as info:
        if pr:
            info['epic'].update(pr=pr['url'], published_at=now())
    return {'flow': flow, 'epic': branch, 'base': base, 'pushed': pushed, 'pr': pr,
            'skipped': skipped, 'draft': bool(waiting), 'not_done': waiting,
            'backlog': {'items': landed, 'commit': backlog}}


def cmd_design_start(args):
    with with_lease(args, args.flow, 'design start'):
        run_flow_command(start_epic, args.flow, args.file)


def cmd_design_worktree(args):
    with with_lease(args, args.flow, 'design worktree'):
        run_flow_command(open_step, args.flow, args.step)


def cmd_design_merge(args):
    with with_lease(args, args.flow, 'design merge'):
        run_flow_command(merge_step, args.flow, args.step)


def cmd_design_publish(args):
    try:
        body = Path(args.body_file).read_text(encoding='utf-8') if args.body_file else None
    except OSError as exc:
        common.die(f'cannot read --body-file: {exc}')
    with with_lease(args, args.flow, 'design publish'):
        run_flow_command(publish_epic, args.flow, body=body, title=args.title)
