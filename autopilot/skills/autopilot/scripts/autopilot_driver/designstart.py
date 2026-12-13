"""`design start`: the epic branch and its worktree, with the design and the changes of the flow.

The flow files leave the source checkout: what the flow changed there goes into the one commit
of the epic branch, and the source checkout gets it back as in HEAD.
"""
import os
from pathlib import Path

from . import common, journal
from .backlog import mark_landed, write_pending
from .common import now
from .design import (
    blob_hash, check_design, design_problem, parse_steps, render_steps, story_text)
from .flows import (
    FlowError, edit_flow, ready_steps, require_flow, run_flow_command, set_design, with_lease)
from .gitlock import git_lock, require_launch
from .place import REPO_CONFIGS, copy_into_worktree, sibling_path
from .remotes import remote_sha
from .steps import (
    EPIC_PREFIX, begin_op, check_epic_branch, commit_on, copy_configs, design_slug, epic_lock,
    git, git_ok, live_worktree, own_worktree, publish_access, push_branch, write_text)
from .worktree import (
    bytes_state, dirty_snapshot, file_state, flow_baseline, restore_paths, session_changes,
    staged_paths, without_runner)

DESIGN_START_STEPS = ('branch', 'files', 'commit', 'restore', 'push', 'record')
ACCEPTED = 'accepted-design.md'  # in the flow folder: the bytes of the accepted revision
LISTS = ('moved', 'removed', 'kept', 'stayed')


def design_source(flow, info, design_file, cwd=None):
    """(rel, data) of the design: its path in the repository and the bytes to start with.

    The first start moves the file away from the source checkout. So a second start takes the
    saved accepted bytes when the file is gone or is back at its HEAD version there. In another
    checkout (the epic worktree) it takes them only for a file that differs in the story table:
    a committed revision with no approval is never replaced.
    """
    src = Path(design_file)
    given = src.is_absolute()
    src = (src if given else Path(cwd or Path.cwd()) / src).resolve()
    data = None
    if src.is_file():
        root = common.git_root(str(src.parent))
        data = src.read_bytes()  # one read: the bytes that were approved are the committed ones
    else:  # the folder can be gone too: resolve the path against the checkout of the flow
        root = Path(info['repo']).resolve()
        if root not in src.parents and not given:
            src = (root / design_file).resolve()
        root = str(root) if root in src.parents else None
    if root:
        rel = src.relative_to(Path(root).resolve()).as_posix()
        accepted = (info.get('accepted_design') or {}).get('blob')
        saved = common.flow_dir(flow) / ACCEPTED
        if accepted and (data is None or blob_hash(data) != accepted) and saved.is_file():
            kept = saved.read_bytes()
            if blob_hash(kept) == accepted and (
                    data is None or stands_for(root, info['repo'], rel, data, kept)):
                data = kept
    if not root or data is None:
        raise FlowError(f'the design must be a file inside the repository: {design_file}')
    return rel, data


def stands_for(root, repo, rel, data, kept):
    """True when the saved accepted bytes replace the file rel of the checkout root."""
    if Path(root).resolve() != Path(repo).resolve():
        text, saved = (b.decode('utf-8', errors='replace') for b in (data, kept))
        return story_text(text) == story_text(saved)
    return git(root, 'diff', '--quiet', 'HEAD', '--', rel)[0] == 0 \
        and git(root, 'cat-file', '-e', f'HEAD:{rel}')[0] == 0


def parsed(folder, *argv):
    """The output of a git command to parse: no warnings in it; FlowError when it fails."""
    code, out = common.run_quiet(['git', *argv], cwd=str(folder), timeout=60,
                                 stderr='on-failure')
    if code != 0:
        raise FlowError(f'git {argv[0]} failed in {folder}: {out.strip()[-300:]}')
    return out


def is_config(name):
    return name in REPO_CONFIGS or name.startswith('.ralphex/scripts/')


def flow_changes(flow, repo):
    """What the flow changed in the source checkout: {'move', 'keep', 'configs', 'dirty'}, or
    None for a flow with no baseline (only the design moves then).

    The repository configs and runner scripts are in no list: they stay, and copy_configs
    copies them.
    """
    baseline = flow_baseline(flow)
    if baseline is None:
        return None
    changes = session_changes(repo, baseline)
    move, keep = ([p for p in changes[k] if not is_config(p)] for k in ('move', 'keep'))
    return {'move': move, 'keep': keep,
            'configs': [p for p in changes['move'] + changes['keep'] if is_config(p)],
            'dirty': {p: changes['state'][p] for p in move + keep}}


def committed(folder, names):
    """{name: blob id} of the names that the HEAD of folder has."""
    out = {}
    for i in range(0, len(names), 100):
        listing = parsed(folder, 'ls-tree', '-z', 'HEAD', '--', *names[i:i + 100])
        for entry in listing.split('\0'):
            meta, sep, name = entry.partition('\t')
            if sep:
                out[name] = meta.split()[2]
    return out


def working_blob(repo, name):
    """The blob id that Git would store for the working file, or None when it is gone."""
    path = Path(repo) / name
    if path.is_symlink():
        return blob_hash(os.readlink(path).encode())
    return parsed(repo, 'hash-object', '--', name) if path.is_file() else None


def other_base(repo, wt, names):
    """The names that a copy into wt must not take: their committed version differs between the
    source checkout and the epic branch, and the epic version is not the working file."""
    mine, epic = committed(repo, names), committed(wt, names)
    return [p for p in names
            if mine.get(p) != epic.get(p) and epic.get(p) != working_blob(repo, p)]


def finished(flow, design_file):
    """True when `design start` of this epic ran to its end: flow.json has the epic branch with
    this path, and no design-start journal is open. The conductor (Story 4) runs `design start`
    again after a kill only when this is False; an open journal continues at its first open step.
    """
    info = require_flow(flow)
    epic = info.get('epic') or {}
    path = Path(design_file)
    if path.is_absolute():  # the path in the repository, as `design_source` gives it
        try:
            path = path.resolve().relative_to(Path(info.get('repo') or '.').resolve())
        except ValueError:
            return False
    if not epic.get('branch') or path.as_posix() != epic.get('path'):
        return False
    return not journal.open_ops(journal.ops_dir(flow=flow), 'design-start')


def start_epic(flow, design_file, cwd=None):
    """`design start`: the integration branch epic/<slug> and its worktree, with the design.

    The first start takes every change of the flow in the source checkout (flow_changes): it
    copies the files, writes the story table and the backlog items, makes one commit and gives
    the source checkout those files back as in HEAD. A later start (flow.json has the epic)
    commits and pushes only the design. The branch is pushed and every story is queued. One
    journaled operation (kind design-start in the flow's ops/ folder, params the accepted
    revision, DESIGN_START_STEPS) under its operation lock, then git_lock: a rerun after a
    kill continues at the first open step and commits and pushes once. The record step (the
    epic in flow.json) is the marker that the epic started.
    """
    info = require_flow(flow)
    require_launch(flow, info)
    if info.get('kind') != 'complex':
        raise FlowError(f"flow {flow} is {info.get('kind')}: design start needs a complex flow")
    rel, data = design_source(flow, info, design_file, cwd)
    check = check_design(rel, data)
    if check['verdict'] != 'ready':
        raise FlowError('the design is not ready: ' + '; '.join(check['problems']))
    repo = Path(info['repo'])
    problem = design_problem(info, rel, data)
    if problem:  # the user approves one revision of the epic: that revision starts
        raise FlowError(problem)
    access = publish_access(repo, (info.get('epic') or {}).get('remote'))
    base = info.get('base_branch')
    if not base or git(repo, 'rev-parse', '--verify', '-q', f'refs/heads/{base}')[0] != 0:
        raise FlowError(f'the base branch {base} of the flow is not a local branch: start the '
                        'flow on the branch the epic goes into (flow start --base B)')
    slug = design_slug(rel)
    branch, title = EPIC_PREFIX + slug, check['title'] or slug
    message, remote = f'docs(design): add the epic {title}', access['remote']
    ops = journal.ops_dir(flow=flow)
    with journal.op_lock(ops, 'design-start'), git_lock(flow):
        require_launch(flow)
        info = require_flow(flow)
        first = not (info.get('epic') or {}).get('branch')
        j = begin_op(ops, 'design-start', params={'design': rel, 'blob': blob_hash(data)},
                     steps=DESIGN_START_STEPS,
                     data={'reused': bool(live_worktree(repo, branch)), 'first': first,
                           'changes': flow_changes(flow, repo) if first else None},
                     reconcile=lambda old: settle_start(flow, old))
        changes = j.data.get('changes') or {'move': [], 'keep': [], 'configs': [], 'dirty': {}}

        def make_branch():
            with epic_lock(repo):
                check_epic_branch(flow, repo, remote, branch)
                require_launch(flow)  # a stop can come during the network check
                target = sibling_path(str(repo), branch, {'summary': title})
                return {'worktree': own_worktree(flow, repo, branch, target, base)[0]}

        wt = Path(j.step('branch', make_branch)['worktree'])
        files = j.step('files', lambda: write_files(flow, j, repo, wt, rel, data, changes, info))

        def commit():
            j.store(commit_from=git(wt, 'rev-parse', 'HEAD')[1])  # the check finds the commit
            return {'commit': commit_files(wt, files, message)}

        made = j.step('commit', commit,
                      check=lambda: commit_on(wt, j.data.get('commit_from'), message))

        def restore():
            # only after the commit holds them; a file that changed after its copy stays
            dirty = dirty_snapshot(repo)
            taken = [p for p in changes['move'] if p in files['states']]
            changed = [p for p in taken if p in dirty and dirty[p] != files['states'][p]]
            back = [p for p in taken if p not in changed]
            problems = restore_paths(repo, back) if back else []
            mark_landed(flow, files['items'], wt, branch)
            return {'back': back, 'changed': changed, 'problems': problems}

        restored = j.step('restore', restore)
        lists = result_lists(changes, files, restored)

        def push():
            require_launch(flow)
            j.store(pushing=True)  # a rerun that finds the branch there knows it pushed it
            return {'pushed': push_branch(wt, remote, branch)}

        def on_remote():
            there = remote_sha(wt, remote, branch)
            if there is None:  # unclear: never push again blindly
                raise FlowError(f'cannot read the branches of {remote}: check the network and '
                                'the login, then start again')
            local = git_ok(wt, 'rev-parse', f'refs/heads/{branch}')
            return {'pushed': bool(j.data.get('pushing'))} if there == local else None

        pushed = j.step('push', push, check=on_remote)['pushed']

        def record():
            log_lists(flow, j.op_id, branch, lists)
            set_design(flow, wt / rel, wt)
            with edit_flow(flow) as now_info:
                epic = now_info.get('epic') or {'started': now()}
                epic.update(branch=branch, slug=slug, worktree=str(wt), base=base, path=rel,
                            remote=remote, host=access['host'], title=title)
                now_info['epic'], now_info['stage'] = epic, 'steps'
            return {}

        j.step('record', record)
        resumed = j.resumed
        j.finish()
    info = require_flow(flow)
    return {'flow': flow, 'epic': branch, 'worktree': str(wt), 'base': base, 'design': rel,
            'reused': j.data['reused'], 'commit': made['commit'], 'pushed': pushed,
            'configs': files['configs'], **lists,
            **({'restore_problems': restored['problems']} if restored['problems'] else {}),
            'steps': {k: s.get('state') for k, s in info['steps'].items()},
            'ready': ready_steps(info), **({'resumed': True} if resumed else {})}


def write_files(flow, j, repo, wt, rel, data, changes, info):
    """The files step: copy the changes of the flow (also the deletions) into wt, write the
    design with its story table, then the backlog items with their README lines. Safe to run
    again before the commit.

    {'copied', 'removed', 'states' (what the copy took, by name), 'written', 'items', 'configs',
    'stayed'}.
    """
    common.atomic_write(common.flow_dir(flow) / ACCEPTED, data)
    listed = changes['move'] + changes['keep']
    stayed = j.data.get('other_base')
    if stayed is None:  # before the first copy: later the epic worktree is no longer its HEAD
        stayed = other_base(repo, wt, [p for p in listed if p != rel])
        j.store(other_base=stayed)
    wanted = [p for p in listed if p != rel and p not in stayed]
    copied, removed = copy_into_worktree(repo, wt, {'wanted': wanted, 'dirty': changes['dirty']})
    states = {p: file_state(wt / p) for p in copied}
    states.update({p: None for p in removed})
    text = data.decode('utf-8', errors='replace')
    steps, _ = parse_steps(text)
    (wt / rel).parent.mkdir(parents=True, exist_ok=True)
    write_text(wt / rel, render_steps(text, steps, info.get('steps') or {}))
    if rel in listed:
        copied.append(rel)
        states[rel] = bytes_state(data)  # an edit after the approval stays in the source
    items, written = write_pending(flow, wt, source=repo) if j.data.get('first') else ({}, [])
    configs = copy_configs(repo, wt)
    return {'copied': copied, 'removed': removed, 'states': states,
            'written': list(dict.fromkeys([rel] + written)), 'items': items, 'configs': configs,
            'stayed': [p for p in listed if p != rel and p not in states]}


def commit_files(wt, files, message):
    """The one commit of the files step in wt; None when nothing is staged.

    Only the copied and written files are added: git rm staged the deletions already, and
    git add of such a path fails. A file of the runner folders is never taken.
    """
    added = without_runner(dict.fromkeys(files['copied'] + files['written']))
    git_ok(wt, 'add', '--', *added)
    staged, error = staged_paths(wt, added + without_runner(files['removed']))
    if staged is None:
        raise FlowError(f'git diff failed in {wt}: {error.strip()[-300:]}')
    if not staged:
        return None
    git_ok(wt, 'commit', '-q', '--only', '-m', message, '--', *staged, timeout=120,
           what='git commit')
    return git(wt, 'rev-parse', 'HEAD')[1]


def result_lists(changes, files, restored):
    """What happened to each file of the source checkout: moved (the epic has it, the source is
    as in HEAD), removed (a deletion, repeated on the epic branch), kept (the epic has it and
    the source keeps it) and stayed (not taken)."""
    gone = set(files['removed'])
    return {'moved': [p for p in restored['back'] if p not in gone],
            'removed': files['removed'],
            'kept': sorted([p for p in changes['keep'] if p in files['states']]
                           + restored['changed']),
            'stayed': sorted(files['stayed'] + changes['configs'])}


def log_lists(flow, op_id, branch, lists):
    """One line in the flow log with the lists of the start; a rerun adds no second one."""
    folder = common.flow_dir(flow)
    if not any(lists.values()) or any(
            d.get('op_id') == op_id and 'stayed' in d
            for d in common.read_jsonl(folder / 'decisions.jsonl')):
        return
    text = '; '.join(f"{k}: {', '.join(lists[k])}" for k in LISTS if lists[k])
    common.log_decision(
        folder, kind='note', by='autopilot', op_id=op_id,
        text=f'design start took the changes of the flow to {branch} ({text})', **lists)


def settle_start(flow, old):
    """reconcile of design start: another accepted revision replaces a stopped start. The new
    run reuses its branch and worktree and commits, pushes and records the new revision; the
    flow log keeps what the stopped one did."""
    commit = ((old.mark('commit') or {}).get('data') or {}).get('commit')
    common.log_decision(
        common.flow_dir(flow), kind='decision', by='autopilot', op_id=old.op_id,
        superseded=old.marked,
        text=(f"A stopped design start of {(old.params or {}).get('design')} is replaced (done: "
              f"{', '.join(old.marked)})" + (f'; it committed {commit[:12]}' if commit else '')),
        reason='another revision of the epic was accepted after it stopped')


def cmd_design_start(args):
    with with_lease(args, args.flow, 'design start'):
        run_flow_command(start_epic, args.flow, args.file)
