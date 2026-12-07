"""`flow rebuild`: bring a COMPLEX flow back when the state folder and its mirror are lost.

The Git branches hold what a new record needs: the epic branch has the accepted design and the
merge commit of each finished story, and a story branch has its plan. Every check and every read
comes first, then the owner marks and the epic worktree, then one write of flow.json. So a run
that a kill stops changes nothing that the next run cannot do again.
"""
import re
import time
from pathlib import Path

from . import common
from .common import now
from .design import blob_hash, check_design, scan
from .designstart import ACCEPTED, parsed
from .epicmerge import committed_bytes, trailer_commit
from .flows import (
    FlowError, flow_file, load_flow, ready_steps, require_flow, run_flow_command, start_flow)
from .layout import DESIGNS_DIR, plans_dir
from .place import sibling_path
from .plancheck import CHECKBOX_RE, TASK_HEADER_RE
from .steps import (
    EPIC_PREFIX, copy_configs, design_slug, epic_lock, git, git_ok, is_ancestor, live_worktree,
    own_worktree, publish_access, step_names)
from .worktree import branch_owner, owner_key, porcelain_paths

PR_RE = re.compile(r' \((https?://[^()\s]+)\)$')  # the end of a merge subject of design merge


def main_checkout(cwd=None):
    """The root of the main checkout of the repository around cwd."""
    code, out = common.run_quiet(['git', 'worktree', 'list', '--porcelain'], cwd=cwd)
    first = out.splitlines()[0] if code == 0 and out else ''
    if not first.startswith('worktree '):
        raise FlowError('not inside a git repository: run flow rebuild in the repository')
    root = common.git_root(first[len('worktree '):])
    if not root:
        raise FlowError('the repository has no main checkout (it is bare)')
    return root


def live_owner(repo, branch, flow):
    """The other flow that owns branch and still has a record (and is not stopped), or None."""
    owner = branch_owner(repo, branch)
    if owner == flow or not owner or not common.FLOW_ID_RE.fullmatch(owner):
        return None
    info = load_flow(owner)
    return owner if info and info.get('state') != 'stopped' else None


def has_branch(repo, branch):
    return git(repo, 'rev-parse', '--verify', '-q', f'refs/heads/{branch}')[0] == 0


def find_epic(flow, repo, epic=None):
    """The epic branch of the flow: the named one, else the one with its owner mark."""
    if epic:
        if not epic.startswith(EPIC_PREFIX) or not has_branch(repo, epic):
            raise FlowError(f'{epic} is not a local {EPIC_PREFIX}<slug> branch (make it from the '
                            f'remote one: git branch {epic} <remote>/{epic})')
        found = [epic]
    else:
        listing = git_ok(repo, 'for-each-ref', '--format=%(refname)', f'refs/heads/{EPIC_PREFIX}')
        found = [b for b in (r[len('refs/heads/'):] for r in listing.splitlines())
                 if branch_owner(repo, b) == flow]
        if len(found) != 1:
            what = f"the branches {', '.join(found)} name" if found else 'no epic branch names'
            raise FlowError(f'{what} the flow {flow} as the owner: name the branch with '
                            f'--epic {EPIC_PREFIX}<slug>')
    other = live_owner(repo, found[0], flow)
    if other:
        raise FlowError(f'the branch {found[0]} belongs to the flow {other}: continue that flow '
                        f'(flow next --flow {other}), or stop it first (flow stop --flow {other})')
    return found[0]


def base_branch(repo, base=None):
    base = base or git(repo, 'branch', '--show-current')[1].strip()
    if not base or base.startswith(EPIC_PREFIX) or not has_branch(repo, base):
        raise FlowError(f"cannot take {base or 'a detached HEAD'} as the base branch: name the "
                        'branch that the epic goes into with --base B')
    return base


def find_design(repo, base, branch):
    """The path of the design that the epic branch adds or changes: the one with its slug."""
    slug = branch[len(EPIC_PREFIX):]
    listing = parsed(repo, 'diff', '--name-only', '--no-renames', '--diff-filter=AM', '-z',
                     f'refs/heads/{base}...refs/heads/{branch}', '--', DESIGNS_DIR)
    found = [p for p in listing.split('\0') if p.endswith('.md') and design_slug(p) == slug]
    if len(found) != 1:
        raise FlowError(f"{branch} changes {len(found)} design files with the slug {slug} in "
                        f'{DESIGNS_DIR}/ since {base}, not one: check the base branch (--base B)')
    return found[0]


def merge_commits(repo, base, branch):
    """The first-parent commits of the epic that its base does not have, oldest first, as
    (sha, parents, time, subject). A merge of an earlier epic is in the base, so not here."""
    out = git_ok(repo, 'log', '--first-parent', '--reverse', '--format=%H%x1f%P%x1f%ct%x1f%s',
                 f'refs/heads/{base}..refs/heads/{branch}')
    return [(sha, parents.split(), int(t), subject)
            for sha, parents, t, subject in (line.split('\x1f', 3) for line in out.splitlines())]


def ticked(text):
    """True when a task section of the plan has a ticked box."""
    in_task = False
    for _, line, fenced in scan(text.replace('\r\n', '\n').split('\n')):
        if fenced:
            continue
        if re.match(r'^#{1,3}\s', line):
            in_task = bool(TASK_HEADER_RE.match(line))
            continue
        box = CHECKBOX_RE.match(line)
        if in_task and box and box.group(1) != ' ':
            return True
    return False


def story_plan(repo, epic, branch, wt):
    """(plan path or None, True when a plan has ticked boxes) of a story branch.

    Only the plans of the story count: those that the branch adds or changes since its fork from
    the epic, and the uncommitted ones of its worktree. docs/plans/completed/ is below the plans
    folder, so it counts too.
    """
    plans = plans_dir(repo)[0]
    if Path(plans).is_absolute():
        return None, False
    fork = git_ok(repo, 'merge-base', f'refs/heads/{epic}', f'refs/heads/{branch}')
    listing = parsed(repo, 'diff', '--name-only', '--no-renames', '--diff-filter=AM', '-z', fork,
                     f'refs/heads/{branch}', '--', plans)
    texts = {p: None for p in listing.split('\0') if p.endswith('.md')}
    if wt:
        for name in porcelain_paths(wt):
            if name.startswith(f'{plans}/') and name.endswith('.md') and (Path(wt) / name).is_file():
                texts[name] = (Path(wt) / name).read_bytes()
    for name, data in texts.items():
        data = committed_bytes(repo, name, f'refs/heads/{branch}') if data is None else data
        if data is not None and ticked(data.decode('utf-8', errors='replace')):
            return name, True
    return next(iter(texts), None), False


def story_record(flow, repo, stub, sid, commits, notes):
    """The step record of one story, from its merge commit or its branch."""
    step = dict(stub['steps'][sid], state='queued')
    branch = step_names(stub, sid)[0]
    epic = stub['epic']['branch']
    wt = live_worktree(repo, branch) if has_branch(repo, branch) else None
    merged = next((c for c in reversed(commits)
                   if len(c[1]) > 1 and c[3].startswith(f'Merge story {sid}:')), None)
    other = live_owner(repo, branch, flow) if has_branch(repo, branch) else None
    if merged:
        sha, parents, when, subject = merged
        pr = PR_RE.search(subject)
        step.update(state='done', published_sha=parents[1], merged_at=when,
                    merged_sha=trailer_commit(stub['epic']['worktree'], sha, sid) or sha,
                    **({'pr': pr.group(1)} if pr else {}))
        if other:  # the branch name is used again: it is not the work of this story
            step['worktree_removed'] = True
            return step
        step['branch'] = branch
        step.update({'worktree': wt} if wt else {'worktree_removed': True})
        return step
    if not has_branch(repo, branch):
        return step
    # a branch of this epic starts from it, so it has the first commit of the epic
    if other or not is_ancestor(repo, commits[0][0], branch):
        notes.append(f'story {sid} stays queued: the branch {branch} is not of this epic')
        return step
    plan, started = story_plan(repo, epic, branch, wt)
    step.update(state='running' if started else 'planning', branch=branch, base=epic,
                forked_from=git_ok(repo, 'merge-base', f'refs/heads/{epic}',
                                   f'refs/heads/{branch}'),
                **({'plan': plan} if plan else {}), **({'worktree': wt} if wt else {}))
    if not wt:
        notes.append(f'story {sid} has no worktree of {branch}')
    return step


def log_rebuild(flow, info):
    """The one recovery decision of a rebuild; a run after a kill adds it when it is missing."""
    folder = common.flow_dir(flow)
    done = info.get('rebuilt')
    if not done or any(d.get('rebuilt') for d in common.read_jsonl(folder / 'decisions.jsonl')):
        return
    common.log_decision(folder, kind='recovery', by='autopilot', restored=True, rebuilt=True,
                        text=done['text'], reason=done['reason'])


def rebuild_flow(flow, epic=None, base=None, cwd=None):
    """`flow rebuild`: restore the flow from the mirror, else write it again from its branches."""
    if not common.FLOW_ID_RE.fullmatch(flow or ''):
        raise FlowError(f'bad flow id: {flow!r}')
    path = flow_file(flow)
    had = path.exists()
    info = load_flow(flow)  # a lost record comes back from the mirror here
    if info:
        log_rebuild(flow, info)
        return {'flow': flow, 'source': 'state' if had else 'mirror', 'rebuilt': False}
    if had:
        raise FlowError(f'{path} cannot be read: move it away, then run flow rebuild again')
    repo = main_checkout(cwd)
    with epic_lock(repo):
        return from_branches(flow, repo, epic, base)


def from_branches(flow, repo, epic, base):
    branch = find_epic(flow, repo, epic)
    base = base_branch(repo, base)
    rel = find_design(repo, base, branch)
    data = committed_bytes(repo, rel, f'refs/heads/{branch}')
    check = check_design(rel, data)
    if check['verdict'] != 'ready':
        raise FlowError(f'the design {rel} on {branch} is not ready: '
                        + '; '.join(check['problems']))
    access = publish_access(repo)
    slug = branch[len(EPIC_PREFIX):]
    title = check['title'] or slug
    wt = live_worktree(repo, branch)
    if wt and Path(wt).resolve() == Path(repo).resolve():
        raise FlowError(f'{branch} is checked out in the main checkout {repo}: switch it to '
                        f'{base}, then run flow rebuild again')
    new = not wt
    wt = own_worktree(flow, repo, branch, sibling_path(repo, branch, {'summary': title}), base)[0]
    if new:
        copy_configs(repo, wt)
    record = {'branch': branch, 'slug': slug, 'worktree': wt, 'base': base, 'path': rel,
              'remote': access['remote'], 'host': access['host'], 'title': title}
    stub = {'repo': repo, 'epic': record,
            'steps': {s['id']: {'title': s['title'], 'depends_on': s['depends_on']}
                      for s in check['steps']}}
    commits = merge_commits(repo, base, branch)
    notes = []
    found = {sid: story_record(flow, repo, stub, sid, commits, notes) for sid in stub['steps']}
    for step in found.values():
        if step.get('branch') and has_branch(repo, step['branch']):
            git_ok(repo, 'config', owner_key(step['branch']), flow)
    blob = blob_hash(data)
    states = ', '.join(f'{sid} {step["state"]}' for sid, step in found.items())
    rebuilt = {
        'text': f'rebuilt flow {flow} from the branches: {branch} into {base}, stories: {states}'
                + (f" ({'; '.join(notes)})" if notes else ''),
        'reason': 'the state folder and the mirror had no flow record. The accepted revision is '
                  f'now the committed epic blob {blob[:12]}: it holds the story table, so it '
                  'differs from the first approved blob'}
    common.atomic_write(common.flow_dir(flow, create=True) / ACCEPTED, data)
    start_flow('complex', f'rebuilt: {title}', repo, base_branch=base, flow=flow, record={
        'stage': 'steps', 'epic': dict(record, started=now()), 'steps': found,
        'design': {'path': rel, 'file': str((Path(wt) / rel).resolve()), 'title': check['title']},
        'accepted_design': {'path': rel, 'blob': blob, 'by': 'rebuild', 'qid': None, 't': now(),
                            't_iso': time.strftime('%Y-%m-%dT%H:%M:%S')},
        'rebuilt': rebuilt})
    info = require_flow(flow)
    log_rebuild(flow, info)
    return {'flow': flow, 'source': 'branches', 'rebuilt': True, 'epic': branch, 'base': base,
            'worktree': wt, 'design': rel,
            'steps': {sid: step['state'] for sid, step in info['steps'].items()},
            'ready': ready_steps(info), 'notes': notes}


def cmd_flow_rebuild(args):
    run_flow_command(rebuild_flow, args.flow, args.epic, args.base)
