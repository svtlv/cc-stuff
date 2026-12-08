"""Find the plan, and the tasks that the runner ticked but did not commit yet."""
import os
import re
import shlex
from pathlib import Path

from . import common
from .place import REPO_CONFIGS, plan_branch
from .plancheck import plan_boxes
from .worktree import flow_baseline, git_ignores, runner_dirs, without_runner

RESUME_LOST = 'exact resume lost: '  # then why; the user must do a step before a resume
RESUME_AGAIN = 'Then run AP resume again.'


def locate_plan(meta, target, archived=False):
    """The absolute path of the plan that the run ticks, or None.

    A worktree run ticks the copy inside its worktree, not the source checkout's plan,
    so that copy comes first. In each folder the plan under its other date prefix (see
    `other_date_name`) comes right after the plan, as the runner reads it.

    archived=True also looks in `completed/` next to the plan, where the runner moves it
    after all its phases, and returns (path, archived). The order is: the plan in the run
    worktree, its `completed/` copy, the plan in the repo, its `completed/` copy. So an
    unticked repo copy never hides the ticked archived copy. `archived` is true only for a
    `completed/` copy in the run folder: the run worktree, or the repo itself when no
    worktree exists (an in-place run and a story run). A `completed/` copy in the repo of a
    run that has a worktree can be from an older run, so it gives the text, not the signal.
    """
    if not target:
        return (None, False) if archived else None
    repo = Path(meta['repo'])
    rel = Path(target)
    if rel.is_absolute():
        try:
            rel = rel.resolve().relative_to(repo.resolve())
        except ValueError:
            rel = None
    wt = None
    if meta['kind'] == 'run':
        wt = repo / '.ralphex' / 'worktrees' / plan_branch(meta)
    if not archived:
        candidates = [repo / target]
        if rel is not None and wt is not None:
            candidates = [wt / rel] + candidates
        return next((c for p in candidates for c in with_other_date(p) if c.exists()), None)
    plan = rel if rel is not None else Path(target)
    done = plan.parent / 'completed' / plan.name
    has_wt = wt is not None and wt.is_dir()
    candidates = []
    if has_wt and rel is not None:
        candidates += [(wt / rel, False), (wt / done, True)]
    candidates += [(repo / target, False), (repo / done, not has_wt)]
    return next(((c, flag) for p, flag in candidates for c in with_other_date(p) if c.exists()),
                (None, False))


# the two date prefixes of a plan name (pkg/plan/altdate.go of the runner)
DASHED_DATE_RE = re.compile(r'(\d{4})-(\d{2})-(\d{2})-(.+\.md)', re.ASCII)
COMPACT_DATE_RE = re.compile(r'(\d{4})(\d{2})(\d{2})-(.+\.md)', re.ASCII)


def with_other_date(path):
    """[path], then path with its date prefix changed between YYYY-MM-DD and YYYYMMDD.

    A model can rename the plan so during a run, and the runner then follows that name.
    A name with no date prefix gives [path] only.
    """
    for pattern, other in ((DASHED_DATE_RE, '{}{}{}-{}'), (COMPACT_DATE_RE, '{}-{}-{}-{}')):
        m = pattern.fullmatch(path.name)
        if m:
            return [path, path.with_name(other.format(*m.groups()))]
    return [path]


def task_boxes(text, older=False):
    """{task heading: [ticked, total]} of the tasks that have boxes, in plan order."""
    counts = {}
    for task, ticked, _ in plan_boxes(text, older):
        if task is not None:
            count = counts.setdefault(task, [0, 0])
            count[0] += ticked
            count[1] += 1
    return counts


def finished_tasks(text, older=False):
    """Titles of the task sections whose boxes are all ticked, in plan order."""
    return [title for title, (ticked, total) in task_boxes(text, older).items()
            if ticked == total]


def newly_finished(text, committed):
    """Titles of the tasks that are finished in text but not in committed.

    The runner version is not known (see `open_boxes`). So a task counts when the current or
    the older rules show it newly finished: that runner skips the task.
    """
    found = []
    for older in (False, True):
        kept = set(finished_tasks(committed, older))
        found += [title for title in finished_tasks(text, older) if title not in kept]
    return list(dict.fromkeys(found))


def open_boxes(text):
    """Titles of the task sections that still have an open box.

    The publish does not know which runner version ran the plan. So a box is open when the
    current or the older rules show it open.
    """
    return list(dict.fromkeys(
        title for older in (False, True)
        for title, (ticked, total) in task_boxes(text, older).items() if ticked < total))


def changed_files(cwd):
    """(files, untracked, runner) of the work tree around cwd, from `git status --porcelain`.

    (None, None, None) when git cannot read the work tree.

    Version 2 of the format starts every entry with a letter, so the strip in
    `common.run_quiet` cannot eat the blank of a ` M path` entry. A rename lists both paths.
    `untracked` holds only the paths with no tracked change: after `git rm --cached` git lists
    the staged deletion and the untracked file under one path, and that path is tracked.
    `runner` holds the paths of the runner folders: the other two lists leave them out.
    It only reads: the index stays as it is, and a Git command of a live runner never waits.
    """
    code, out = common.run_quiet(['git', '--no-optional-locks', 'status', '--porcelain=v2', '-z',
                                  '--untracked-files=all'], cwd=cwd, stderr=False)
    if code != 0:
        return None, None, None
    files, untracked, tracked = [], [], set()
    parts = out.split('\0')
    i = 0
    while i < len(parts):
        entry = parts[i]
        i += 1
        kind = entry[:1]
        if kind == '?':
            path = entry[2:]
            untracked.append(path)
            files.append(path)
        elif kind in ('1', '2', 'u'):
            path = entry.split(' ', {'1': 8, '2': 9, 'u': 10}[kind])[-1]
            files.append(path)
            tracked.add(path)
            if kind == '2' and i < len(parts):  # the path before the rename follows
                files.append(parts[i])
                tracked.add(parts[i])
                i += 1
    files = list(dict.fromkeys(files))
    kept = without_runner(files)
    others = set(kept)
    return (kept, [p for p in without_runner(dict.fromkeys(untracked)) if p not in tracked],
            [p for p in files if p not in others])


def uncommitted_work(plan_path):
    """The ticked work that the plan at HEAD does not hold, or None.

    A task counts when all its boxes are ticked in the plan on disk but not in the plan at
    HEAD. Every git call runs in the plan folder, so a run worktree and the repo both work.
    Returns {'tasks': [...], 'files': [...], 'untracked': [...], 'runner': [...],
    'dir': <work tree top>}; see changed_files for the lists.
    """
    plan_path = Path(plan_path)
    where = plan_path.parent
    code, top = common.run_quiet(['git', 'rev-parse', '--show-toplevel'], cwd=where, stderr=False)
    if code != 0 or not top:
        return None
    try:
        text = plan_path.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return None
    if not newly_finished(text, ''):
        return None
    code, committed = common.run_quiet(['git', 'show', f'HEAD:./{plan_path.name}'], cwd=where,
                                       stderr=False)
    if code is None:
        return None
    if code != 0:
        # not tracked at HEAD: every finished task is new work, unless git ignores the plan
        if common.run_quiet(['git', 'check-ignore', '-q', '--', plan_path.name], cwd=where)[0] == 0:
            return None
        committed = ''
    tasks = newly_finished(text, committed)
    if not tasks:
        return None
    files, untracked, runner = changed_files(where)
    if not files:
        return None
    return {'tasks': tasks, 'files': files, 'untracked': untracked, 'runner': runner, 'dir': top}


def foreign_files(meta, plan, found):
    """The changed files that a commit or discard command must not take: they had changes
    before the flow started, or they are untracked configs that autopilot copied. The plan
    holds the ticks, so it is never one of them."""
    before = flow_baseline(meta.get('flow')) or meta.get('baseline') or {}
    configs = {f for f in found['untracked']
               if f in REPO_CONFIGS or f.startswith('.ralphex/scripts/')}
    own = os.path.relpath(Path(plan).resolve(), Path(found['dir']).resolve())
    return [f for f in found['files']
            if f != Path(own).as_posix() and (f in before or f in configs)]


def resume_lost(meta, kind):
    """The text for a user step that a resume of this session needs first, or None.

    Its folder is gone, or it is a run with ticked work that has no commit (only the runner of
    a run skips ticked work).
    """
    repo = meta.get('repo') or ''
    if not os.path.isdir(repo):
        return (f'{RESUME_LOST}the folder {repo} of the session is gone\nThe clean-up removes '
                'the worktree of merged work. If the work is not merged, make this folder again '
                '(git worktree add), then run AP flow recover again.')
    return resume_block(meta) if kind == 'run' else None


def exclude_spec(paths):
    """The pathspec part of a Git command that takes all but these paths; '' for no path."""
    spec = ''.join(' ' + shlex.quote(f':(exclude,literal){p}') for p in paths)
    return f' -- .{spec}' if paths else ''


def resume_block(meta):
    """The error text that stops `resume`, or None when no ticked work lacks its commit.

    `resume` starts the runner again, and the runner skips a task whose boxes are ticked.
    So ticked work without a commit would be lost for good. The text names the task, the
    files and the folder, and gives both ways out. It never advises a discard of the whole folder.
    The user does this step: a recovery never changes the run folder.
    """
    plan = locate_plan(meta, meta.get('target'))
    found = uncommitted_work(plan) if plan else None
    if not found:
        return None
    where = shlex.quote(found['dir'])
    foreign = foreign_files(meta, plan, found)
    work = [f for f in found['files'] if f not in foreign]
    untracked = set(found['untracked'])
    tracked = [f for f in work if f not in untracked]
    lost = [f for f in work if f in untracked]
    runner = runner_dirs(found['runner'])  # only the folders that Git shows
    # git add fails on an exclude of an ignored folder. Git shows such a folder when it holds a
    # tracked file, and the pathspec of the commit still leaves that file out.
    add_spec = exclude_spec(foreign + [d for d in runner if not git_ignores(found['dir'], d)])
    commit_spec = exclude_spec(foreign + runner)
    discard = []
    if tracked:
        discard.append(f"git -C {where} restore --staged --worktree -- "
                       + ' '.join(shlex.quote(f) for f in tracked))
    if lost:
        discard.append(f"git -C {where} clean -f -- " + ' '.join(shlex.quote(f) for f in lost))
    return '\n'.join([
        RESUME_LOST + ', '.join(found['tasks']) + ' has all its boxes ticked but no commit. '
        'The runner skips a task whose boxes are ticked, so this work would be lost.',
        'Changed files in ' + found['dir'] + ': ' + ', '.join(found['files']),
        'Commit the ticked work: '
        + f"git -C {where} add -A{add_spec} && git -C {where} commit{commit_spec}",
        'Or discard only these files: ' + ' ; '.join(discard),
        'Check the files before a command: a file can also hold your own changes.',
        *(['Not in the commands, because they had changes before the flow or are copied '
           'configs (check each one yourself): ' + ', '.join(foreign)] if foreign else []),
        RESUME_AGAIN])
