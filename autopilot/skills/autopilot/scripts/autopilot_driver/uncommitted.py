"""Find the plan, and the tasks that the runner ticked but did not commit yet."""
import os
import re
import shlex
from pathlib import Path

from . import common
from .place import REPO_CONFIGS, plan_branch
from .worktree import flow_baseline

TASK_RE = re.compile(r'^###\s+(.*)')
BOX_RE = re.compile(r'^\s*- \[([ xX])\]\s*(.*)')
RESUME_LOST = 'exact resume lost: '  # then why; the user must do a step before a resume


def locate_plan(meta, target):
    """The absolute path of the plan that the run ticks, or None.

    A worktree run ticks the copy inside its worktree, not the source checkout's plan,
    so that copy comes first.
    """
    if not target:
        return None
    repo = Path(meta['repo'])
    rel = Path(target)
    if rel.is_absolute():
        try:
            rel = rel.resolve().relative_to(repo.resolve())
        except ValueError:
            rel = None
    candidates = [repo / target]
    if rel is not None and meta['kind'] == 'run':
        candidates = [repo / '.ralphex' / 'worktrees' / plan_branch(meta) / rel] + candidates
    return next((c for c in candidates if c.exists()), None)


def finished_tasks(text):
    """Titles of the task sections whose boxes are all ticked, in plan order."""
    counts = {}  # title -> [ticked, total]
    task = None
    for line in text.splitlines():
        heading = TASK_RE.match(line)
        if heading:
            task = heading.group(1).strip()
        box = BOX_RE.match(line)
        if box and task is not None:
            count = counts.setdefault(task, [0, 0])
            count[1] += 1
            if box.group(1) != ' ':
                count[0] += 1
    return [title for title, (ticked, total) in counts.items() if total and ticked == total]


def changed_files(cwd):
    """(files, untracked) of the work tree around cwd, from `git status --porcelain`.

    Version 2 of the format starts every entry with a letter, so the strip in
    `common.run_quiet` cannot eat the blank of a ` M path` entry. A rename lists both paths.
    It only reads: the index stays as it is, and a Git command of a live runner never waits.
    """
    code, out = common.run_quiet(['git', '--no-optional-locks', 'status', '--porcelain=v2', '-z',
                                  '--untracked-files=all'], cwd=cwd, stderr=False)
    if code != 0:
        return [], []
    files, untracked = [], []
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
            if kind == '2' and i < len(parts):  # the path before the rename follows
                files.append(parts[i])
                i += 1
    return list(dict.fromkeys(files)), list(dict.fromkeys(untracked))


def uncommitted_work(plan_path):
    """The ticked work that the plan at HEAD does not hold, or None.

    A task counts when all its boxes are ticked in the plan on disk but not in the plan at
    HEAD. Every git call runs in the plan folder, so a run worktree and the repo both work.
    Returns {'tasks': [...], 'files': [...], 'untracked': [...], 'dir': <work tree top>}.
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
    ticked = finished_tasks(text)
    if not ticked:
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
    kept = set(finished_tasks(committed))
    tasks = [title for title in ticked if title not in kept]
    if not tasks:
        return None
    files, untracked = changed_files(where)
    if not files:
        return None
    return {'tasks': tasks, 'files': files, 'untracked': untracked, 'dir': top}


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
        return (f'{RESUME_LOST}the folder {repo} of the session is gone\nMake this folder '
                'again (git worktree add), then run AP flow recover again.')
    return resume_block(meta) if kind == 'run' else None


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
    spec = ''.join(' ' + shlex.quote(f':(exclude,literal){f}') for f in foreign)
    spec = f' -- .{spec}' if foreign else ''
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
        + f"git -C {where} add -A{spec} && git -C {where} commit{spec}",
        'Or discard only these files: ' + ' ; '.join(discard),
        'Check the files before a command: a file can also hold your own changes.',
        *(['Not in the commands, because they had changes before the flow or are copied '
           'configs (check each one yourself): ' + ', '.join(foreign)] if foreign else []),
        'Then run AP resume again.'])
