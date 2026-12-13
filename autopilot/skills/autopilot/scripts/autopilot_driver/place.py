"""Where a run works: branch names, the default branch, worktree paths and setup."""
import re
import shutil
from pathlib import Path

from . import common
from .common import die, emit
from .ini import cli_config_paths, is_true, runner_settings
from .worktree import (
    dirty_snapshot, file_state, flow_baseline, porcelain_paths, restore_paths, session_changes,
    os_path, staged_paths, without_runner, worktree_of)


def plan_branch(meta):
    """The branch the runner makes for a plan: --branch, or the plan file name without its date."""
    argv = meta.get('argv') or []
    for i, arg in enumerate(argv):
        if arg == '--branch' and i + 1 < len(argv):
            return argv[i + 1]
        if arg.startswith('--branch='):
            return arg.split('=', 1)[1]
    name = Path(meta['target']).name
    name = name[:-3] if name.endswith('.md') else name
    return re.sub(r'^[\d-]+', '', name).lstrip('-') or name


def on_default_branch(repo, branch, cfg=None):
    cfg = cfg if cfg is not None else runner_settings(cli_config_paths(repo))
    default = (cfg.get('default_branch') or default_branch(repo) or '').removeprefix('origin/')
    return branch == default if default else branch in ('main', 'master')


def run_work(meta):
    """(branch, folder, base, base_why) of a run: where its commits are and what they fork from.

    From the default branch the runner makes the plan's branch (in place or in a worktree), so
    the base is the branch the run started on. On a feature branch it works on that branch; the
    base is then the branch it was created from (its reflog), else the default branch.
    """
    repo = meta['repo']
    start = meta.get('start_branch')
    default = default_branch(repo) or ''
    if meta.get('worktree'):
        wt = meta['worktree']
        return wt['branch'], wt['path'], wt['base'], f"the worktree was created from {wt['base']}"
    if start and not on_default_branch(repo, start):
        branch, base, why = start, None, None
        _, log = common.run_quiet(['git', 'reflog', 'show', '--format=%gs', f'refs/heads/{start}'], cwd=repo)
        created = re.findall(r'branch: Created from (\S+)', log or '')
        source = created[-1] if created else None
        if source and source not in ('HEAD', start) and \
                common.run_quiet(['git', 'rev-parse', '--verify', '-q', source], cwd=repo)[0] == 0:
            base, why = source.removeprefix('origin/'), f'{start} was created from {source}'
        if not base:
            base, why = default.removeprefix('origin/'), 'the default branch (the source of ' \
                f'{start} is not known)'
    else:
        branch = plan_branch(meta)
        base = (start or default).removeprefix('origin/')
        why = f'the run started on {base}'
    folder = repo
    _, listing = common.run_quiet(['git', 'worktree', 'list', '--porcelain'], cwd=repo)
    path = None
    for line in (listing or '').splitlines():
        if line.startswith('worktree '):
            path = line[9:]
        elif line == f'branch refs/heads/{branch}' and path:
            folder = path
    return branch, folder, base, why


def default_branch(repo):
    code, out = common.run_quiet(['git', 'symbolic-ref', '--short', 'refs/remotes/origin/HEAD'], cwd=repo)
    if code == 0 and out:
        return out
    for name in ('main', 'master'):
        if common.run_quiet(['git', 'rev-parse', '--verify', '-q', name], cwd=repo)[0] == 0:
            return name
    return None


GIT_OPERATIONS = {'rebase-merge': 'rebase', 'rebase-apply': 'rebase', 'MERGE_HEAD': 'merge',
                  'CHERRY_PICK_HEAD': 'cherry-pick', 'REVERT_HEAD': 'revert', 'BISECT_LOG': 'bisect'}


def implementation_place(repo, cfg=None, plan=None, baseline=None, branch_name=None,
                         summary=None, force_worktree=False):
    """Where the implementation run should work, and the recommended choice for this checkout.

    The runner can make a worktree only from the default branch, and a run on a feature branch
    works on that branch in place. So: on the default branch in the main checkout, recommend a
    new worktree (the main checkout stays free for more planning); inside a linked worktree or on
    a feature branch, recommend staying here. use_worktree = true has no per-run off switch, so it
    blocks every run that must stay here. force_worktree: the saved runner flags of the flow hold
    `--worktree`, so `run` makes a new worktree and the place `here` cannot be used.
    """
    cfg = cfg if cfg is not None else runner_settings(cli_config_paths(repo))

    def git(*argv):
        code, out = common.run_quiet(['git', *argv], cwd=repo)
        return out.strip() if code == 0 else None

    git_dir = Path(git('rev-parse', '--absolute-git-dir') or '.')
    common_dir = git('rev-parse', '--path-format=absolute', '--git-common-dir')
    linked = bool(common_dir) and git_dir.resolve() != Path(common_dir).resolve()
    branch = git('branch', '--show-current') or ''
    default = (cfg.get('default_branch') or default_branch(repo) or '').removeprefix('origin/')
    on_default = branch == default if default else branch in ('main', 'master')
    operation = next((name for marker, name in GIT_OPERATIONS.items()
                      if (git_dir / marker).exists()), None)
    plan_rel = None
    if plan:
        try:
            plan_rel = Path(plan).resolve().relative_to(Path(repo).resolve()).as_posix()
        except ValueError:
            plan_rel = None
    dirty = [path for path in without_runner(porcelain_paths(repo)) if path != plan_rel]
    use_worktree = is_true(cfg.get('use_worktree'))
    checkout = 'worktree' if linked else 'main checkout'
    here_text = (f'this worktree, branch {branch}' if linked and not on_default
                 else f'this checkout, branch {branch}' if not on_default
                 else f'a new branch in this {"worktree" if linked else "checkout"}')
    names = run_names(repo, plan, branch_name, summary) if plan else None
    new_path = names['path'] if names else str(sibling_path(repo, '<plan branch>'))
    name_args = ['--branch', names['branch']] if names and names['branch'] != names['slug'] else []
    worktree = {'option': 'worktree', 'usable': True, 'reason': None, 'path': new_path,
                'run_args': ['--new-worktree'] + name_args
                + (['--worktree-path', new_path] if names and names['custom'] else []),
                'text': f'a new worktree in {new_path} from {default or branch}'}
    if baseline is not None:
        changes = session_changes(repo, baseline)
        worktree.update(moves=changes['move'], keeps=changes['keep'])
    here = {'option': 'here', 'run_args': name_args if on_default else [], 'usable': True,
            'reason': None, 'text': here_text}
    if not branch:
        worktree.update(usable=False, reason='HEAD is detached')
        here.update(usable=False, reason='HEAD is detached: check out a branch first')
    elif not on_default:
        worktree.update(usable=False,
                        reason=f'the runner makes worktrees only from {default or "main/master"}; '
                               f'this {checkout} is on {branch}')
    if operation:
        worktree.update(usable=False, reason=f'a {operation} is in progress: finish or abort it')
        here.update(usable=False, reason=f'a {operation} is in progress: finish or abort it')
    if on_default and dirty and here['usable']:
        here.update(usable=False, reason='the runner refuses to branch with uncommitted files: '
                                         + ', '.join(dirty[:5]))
    if force_worktree:
        here.update(usable=False, reason='the runner flag --worktree of the flow asks for a new '
                                         'worktree: no run stays in this checkout')
    if use_worktree:
        # the runner would make its own worktree inside .ralphex/worktrees/, and fails on a branch
        reason = ('use_worktree = true makes the runner make its own worktree inside '
                  '.ralphex/worktrees/ (or fail on a feature branch): set use_worktree = false')
        worktree.update(usable=False, reason=reason)
        if not on_default and here['usable']:
            here.update(usable=False, reason=reason)
    if worktree['usable'] and (not linked or not here['usable']):
        recommended = 'worktree'
        moved = worktree.get('moves') or []
        others = [d for d in dirty if d not in moved]
        why = ('planned on the default branch: the run gets its own worktree and branch in '
               'workspaces/, and this checkout stays on ' + (default or branch)
               + (' with your other uncommitted files' if others and moved
                  else ' with your uncommitted files' if others else '')
               + (f'; the {len(moved)} file(s) changed during this flow move there, and this '
                  'checkout gets them back as committed' if moved else ''))
    elif here['usable']:
        recommended = 'here'
        why = (f'already in a worktree on {branch}: work stays in it' if linked and not on_default
               else f'already on the feature branch {branch}: work stays on it' if not on_default
               else 'this is already a separate worktree: a new branch here keeps it isolated')
    else:
        recommended = None
        why = here['reason'] or worktree['reason']
    return {'checkout': checkout, 'branch': branch or None, 'default_branch': default or None,
            'on_default': on_default, 'dirty': dirty, 'operation': operation,
            'use_worktree': use_worktree, 'recommended': recommended, 'why': why,
            'names': names,
            'options': [o for o in (worktree, here) if o['option'] == recommended]
            + [o for o in (worktree, here) if o['option'] != recommended]}


WORKTREE_PATH = '{parent}/workspaces/{repo}/{summary}'


def sibling_path(repo, branch, names=None):
    """Folder for a new worktree, in the workspaces layout: <parent>/workspaces/<repo>/<summary>.

    <parent> is the folder that holds the main checkout (also when repo is a linked worktree),
    <summary> is the plan title ("Add the cache" -> "Add-the-cache"); without one it is <Name>,
    the branch with a capital first letter ("add-cache" -> "Add-cache").
    """
    code, common_dir = common.run_quiet(
        ['git', 'rev-parse', '--path-format=absolute', '--git-common-dir'], cwd=repo)
    main = Path(common_dir).parent if code == 0 and common_dir and Path(common_dir).name == '.git' \
        else Path(repo)
    safe = re.sub(r'[^A-Za-z0-9._-]+', '-', branch).strip('-') or 'run'
    extra = {k: re.sub(r'[^A-Za-z0-9._-]+', '-', str(v)).strip('-')
             for k, v in (names or {}).items() if k in ('slug', 'type', 'summary') and v}
    name = safe[:1].upper() + safe[1:]
    extra.setdefault('slug', safe)
    extra.setdefault('type', 'feature')
    if not extra.get('summary'):
        extra['summary'] = name
    path = WORKTREE_PATH.format(parent=main.parent, repo=main.name, branch=safe, Name=name,
                                **extra)
    path = re.sub(r'-{2,}', '-', path).replace('/-', '/').replace('-/', '/')
    path = Path(path).expanduser()
    return path if path.is_absolute() else main / path


FIX_WORDS = re.compile(r'(?i)(?<![a-z])(fix|fixes|fixed|bug|bugs|bugfix|hotfix|regression|repair)(?![a-z])')


BRANCH_PATTERN = '{type}/{slug}'


def plan_heading(plan):
    """The plan's first heading without a "Plan:" prefix, or None."""
    try:
        for line in Path(plan).read_text(encoding='utf-8', errors='replace').splitlines():
            if line.startswith('# '):
                return re.sub(r'(?i)^(implementation\s+)?plan:\s*', '', line[2:]).strip() or None
    except OSError:
        pass
    return None


def change_type(*texts):
    """The change type of a plan: bugfix when its name or title names a fix, else feature."""
    return 'bugfix' if any(FIX_WORDS.search(t or '') for t in texts) else 'feature'


def run_names(repo, plan, branch=None, summary=None):
    """The branch and worktree folder for a run, after the naming convention.

    The default convention is {type}/{slug}: type is feature, or bugfix when the plan names a
    fix, and slug is the plan file name without its date (feature/user-service). A branch
    the user names in the chat wins over the convention.
    """
    slug = plan_branch({'argv': ['ralphex'], 'target': str(plan)})
    title = plan_heading(plan) if plan else None
    summary = summary or title or slug
    values = {'slug': slug, 'type': change_type(slug, title),
              'summary': re.sub(r'[^A-Za-z0-9._-]+', '-', summary).strip('-')}

    def clean(name):
        name = re.sub(r'[^A-Za-z0-9._/-]+', '-', name)
        return re.sub(r'-{2,}', '-', re.sub(r'/{2,}', '/', name)).strip('-/')

    if branch:
        name = clean(branch) or slug
    else:
        name = clean(BRANCH_PATTERN.format(**values)) or slug
    path = sibling_path(repo, name, values)
    return {'branch': name, 'path': str(path), 'slug': slug, 'type': values['type'],
            'summary': summary, 'custom': name != slug}


def pr_title(plan, branch):
    """The pull request title: the plan title, else the plan slug or the branch."""
    slug = plan_branch({'argv': ['ralphex'], 'target': str(plan)}) if plan else branch
    summary = (plan_heading(plan) if plan else None) or slug
    return summary.strip() or branch


REPO_CONFIGS = ('.ralphex/config', '.agrouter/config', '.autopilot/config')


def worktree_plan(repo, plan, branch, path=None, baseline=None):
    """What run --new-worktree changes, computed once before anything changes (journal data).

    The runner's own --worktree puts it in .ralphex/worktrees/ inside the checkout; autopilot
    makes it in the workspaces layout instead (sibling_path) and runs the runner there on the
    new branch, which the runner then uses in place. An uncommitted plan and uncommitted
    repository configs are copied and committed on the new branch, so the run sees them.

    With the flow's baseline (the dirty files when the flow started), every file changed or
    created during the flow moves: it is copied (a deletion repeated) and committed in the new
    worktree, and this checkout gets it back as in HEAD. A file that had changes before the
    flow is copied but kept here. Without a baseline the source files stay. A worktree that
    has the branch already is reused as it is.
    """
    repo = Path(repo)
    _, base = common.run_quiet(['git', 'branch', '--show-current'], cwd=repo)
    rel = Path(plan).resolve().relative_to(repo.resolve()).as_posix()
    existing = worktree_of(repo, branch)
    if existing and Path(existing).resolve() != repo.resolve():
        return {'target': os_path(existing), 'base': base, 'plan_rel': rel, 'reused': True,
                'has_branch': True, 'dirty': {}, 'move': [], 'keep': [], 'wanted': []}
    if existing:
        die(f'{branch} is checked out in this folder: run here instead of in a new worktree')
    title = {'summary': plan_heading(plan)}
    target = Path(path) if path else sibling_path(repo, branch, title)
    n = 2
    while target.exists() and not path:
        target = Path(f'{sibling_path(repo, branch, title)}-{n}')
        n += 1
    if target.exists():
        die(f'{target} exists and is not a worktree of {branch}')
    has_branch = has_local_branch(repo, branch)
    move, keep = [], []
    if baseline is not None and not has_branch:
        changes = session_changes(repo, baseline)
        state, move, keep = changes['state'], changes['move'], changes['keep']
    else:
        state = dirty_snapshot(repo)
    wanted = [rel] + ([] if has_branch else [
        c for c in state if c in REPO_CONFIGS or c.startswith('.ralphex/scripts/')])
    wanted = list(dict.fromkeys(wanted + move + keep))
    return {'target': str(target), 'base': base, 'plan_rel': rel, 'reused': False,
            'has_branch': has_branch, 'dirty': {p: state[p] for p in wanted if p in state},
            'move': move, 'keep': keep, 'wanted': wanted}


def has_local_branch(repo, branch):
    return common.run_quiet(['git', 'rev-parse', '--verify', '-q', f'refs/heads/{branch}'],
                            cwd=repo)[0] == 0


WORKTREE_STEPS = ('worktree', 'copy', 'commit', 'restore')


def move_to_worktree(step, repo, branch, data, guard, extra=None):
    """The Git steps of run --new-worktree (WORKTREE_STEPS) on a worktree_plan.

    step(name, do, check) runs each step once: Journal.step, so a kill between two steps
    continues at the first open one. guard() is the lock of each Git change.
    Each step is safe to run again: the copy overwrites what differs, the commit check finds
    the commit, the restore takes the stored list (this checkout no longer shows the moves).
    extra(target) writes more files into a new worktree for the same commit and returns
    (items, paths); items comes back as `pending` in the result. It must be safe to run again.
    The copy stores the content of each file: the restore keeps a file that has other changes
    by then (made after a kill), because the commit does not hold them.
    """
    repo, target, rel = Path(repo), Path(data['target']), data['plan_rel']

    def at_target():
        found = worktree_of(repo, branch)
        if found and Path(found).resolve() == target.resolve():
            return {'path': os_path(found)}
        if found:
            die(f'{branch} is checked out in {found}, not in {target}')
        return None

    def add():
        if target.exists():
            die(f'{target} exists and is not a worktree of {branch}')
        # the live check: a killed run may have made the branch already
        argv = ['git', 'worktree', 'add', str(target), branch] \
            if has_local_branch(repo, branch) else \
            ['git', 'worktree', 'add', '-b', branch, str(target), data['base']]
        with guard():  # a labelled child: a kill leaves it at work, and a rerun waits for it
            code, out = common.run_quiet(argv, cwd=repo, timeout=120, label='worktree-add')
        if code != 0:
            die(f'git worktree add failed: {out[-300:]}')
        return {'path': str(target)}

    step('worktree', add, check=at_target)

    def copy():
        copied, removed = copy_into_worktree(repo, target, data)
        items, written = extra(target) if extra and not data['reused'] else ({}, [])
        copied = list(dict.fromkeys(copied + written))
        return {'copied': copied, 'removed': removed, 'plan_rel': rel, 'pending': items,
                'moved': [p for p in data['move'] if p in copied or p in removed],
                'states': {p: file_state(target / p) for p in copied + removed},
                'kept_here': [p for p in data['keep'] if p in copied]}

    files = step('copy', copy)
    paths = files['copied'] + files['removed']
    extra = [p for p in paths if p != rel and p not in REPO_CONFIGS
             and not p.startswith('.ralphex/scripts/')]
    msg = f'add plan and flow changes: {branch}' if extra else f'add plan: {branch}'

    def commit():
        if not paths:
            return {'commit': None}
        with guard():
            if files['copied']:
                code, out = common.run_quiet(['git', 'add', '--', *files['copied']], cwd=target)
                if code != 0:
                    die(f'could not stage {", ".join(files["copied"][:5])} in {target}: '
                        f'{out[-300:]}')
            # only these paths: the index of a worktree that is there can hold other files
            staged, error = staged_paths(target, paths)
            if staged is None:
                die(f'could not read the staged files in {target}: {error[-300:]}')
            if not staged:
                return {'commit': None}
            code, out = common.run_quiet(['git', 'commit', '--only', '-m', msg, '--', *staged],
                                         cwd=target, timeout=60)
            if code != 0:
                die(f'could not commit the plan in {target}: {out[-300:]}')
        return {'commit': common.run_quiet(['git', 'rev-parse', 'HEAD'], cwd=target)[1]}

    def committed():
        """The commit is there: the copied paths are clean and the branch is ahead of its base."""
        if not paths or set(porcelain_paths(target)) & set(paths):
            return None
        code, out = common.run_quiet(['git', 'rev-list', '--count', f"{data['base']}..HEAD"],
                                     cwd=target)
        if code != 0 or not out.isdigit():
            die(f'cannot check the plan commit in {target}: {out[-300:]}')
        if int(out) == 0:
            return None
        return {'commit': common.run_quiet(['git', 'rev-parse', 'HEAD'], cwd=target)[1]}

    step('commit', commit, check=committed)

    def restore():
        # only after the commit holds them: give this checkout its files back as in HEAD
        with guard():
            same = [p for p in files['moved'] if file_state(repo / p) == files['states'][p]]
            dirty = dirty_snapshot(repo) if len(same) < len(files['moved']) else {}
            problems = restore_paths(repo, same) if same else []
            return {'problems': problems + [f'{p}: changed after the copy, so it stays here'
                                            for p in files['moved']
                                            if p not in same and p in dirty]}

    restored = step('restore', restore)
    return {'path': str(target), 'branch': branch, 'base': data['base'], 'plan': str(target / rel),
            'reused': data['reused'], 'copied': files['copied'], 'removed': files['removed'],
            'moved': files['moved'], 'kept_here': files['kept_here'],
            'restore_problems': restored['problems'], 'pending': files.get('pending') or {}}


def copy_into_worktree(repo, target, data):
    """(copied, removed): the wanted files copied to the new worktree, the deletions repeated.

    Safe to run again after a kill: a file is copied when it is dirty here or missing from
    the worktree's HEAD (not when the worktree has it: an earlier copy may have made it), and
    only a file that differs is written again. A file of the runner folders is never taken.
    """
    dirty = data['dirty']
    copied, removed = [], []
    for name in without_runner(data['wanted']):
        src, dst = repo / name, target / name
        if name in dirty and dirty[name] is None and not src.exists():
            # deleted during the flow: delete it on the new branch too
            if common.run_quiet(['git', 'rm', '-q', '--ignore-unmatch', '--', name],
                                cwd=target)[0] == 0:
                removed.append(name)
        elif (src.is_file() or src.is_symlink()) and (
                name in dirty or common.run_quiet(['git', 'cat-file', '-e', f'HEAD:{name}'],
                                                  cwd=target)[0] != 0):
            if file_state(dst) != file_state(src) or dst.is_symlink() != src.is_symlink():
                dst.parent.mkdir(parents=True, exist_ok=True)
                if dst.is_symlink() or dst.exists():
                    dst.unlink()
                shutil.copy2(src, dst, follow_symlinks=False)
            copied.append(name)
    return copied, removed


def cmd_place(args):
    repo = common.git_root()
    if not repo:
        die('not inside a git repository')
    emit(implementation_place(repo, plan=args.plan, baseline=flow_baseline(args.flow),
                              branch_name=args.branch, summary=args.summary))
