"""Find the plan, and the tasks that the runner ticked but did not commit yet."""
import re
import shlex
from pathlib import Path

from . import common
from .place import plan_branch
from .plancheck import CHECKBOX_RE, FENCE_RE, TASK_HEADER_RE

# a heading of level 1 or 2 ends a task section (sectionHeaderPattern of pkg/plan/parse.go)
SECTION_END_RE = re.compile(r'^#{1,2}(?:[ \t]|$)')


def locate_plan(meta, target, archived=False):
    """The absolute path of the plan that the run ticks, or None.

    A worktree run ticks the copy inside its worktree, not the source checkout's plan,
    so that copy comes first.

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
        return next((c for c in candidates if c.exists()), None)
    plan = rel if rel is not None else Path(target)
    done = plan.parent / 'completed' / plan.name
    has_wt = wt is not None and wt.is_dir()
    candidates = []
    if has_wt and rel is not None:
        candidates += [(wt / rel, False), (wt / done, True)]
    candidates += [(repo / target, False), (repo / done, not has_wt)]
    return next(((c, flag) for c, flag in candidates if c.exists()), (None, False))


def plan_boxes(text):
    """(task, ticked, text) of every box of the plan, read as the runner reads it.

    A box in a fenced code block is not a box. task is the heading of its task section, or
    None before the first task and after a level 1 or 2 heading. Another `###` heading is a
    part of its task.
    """
    task, titled, fence = None, False, None
    for line in text.splitlines():
        mark = FENCE_RE.match(line)
        if fence:
            if mark and mark.group(1)[0] == fence[0] and len(mark.group(1)) >= len(fence):
                fence = None
        elif mark:
            fence = mark.group(1)
        elif not titled and re.match(r'#\s+', line):
            titled = True
        elif TASK_HEADER_RE.match(line):
            task = line[3:].strip()
        elif SECTION_END_RE.match(line) and (titled or line.startswith('##')):
            task = None
        else:
            box = CHECKBOX_RE.match(line)
            if box:
                yield task, box.group(1) != ' ', box.group(2).strip()


def task_boxes(text):
    """{task heading: [ticked, total]} of the tasks that have boxes, in plan order."""
    counts = {}
    for task, ticked, _ in plan_boxes(text):
        if task is not None:
            count = counts.setdefault(task, [0, 0])
            count[0] += ticked
            count[1] += 1
    return counts


def finished_tasks(text):
    """Titles of the task sections whose boxes are all ticked, in plan order."""
    return [title for title, (ticked, total) in task_boxes(text).items() if ticked == total]


def open_boxes(text):
    """Titles of the task sections that still have an open box, in plan order."""
    return [title for title, (ticked, total) in task_boxes(text).items() if ticked < total]


def changed_files(cwd):
    """(files, untracked) of the work tree around cwd, from `git status --porcelain`.

    (None, None) when git cannot read the work tree.

    Version 2 of the format starts every entry with a letter, so the strip in
    `common.run_quiet` cannot eat the blank of a ` M path` entry. A rename lists both paths.
    """
    code, out = common.run_quiet(['git', 'status', '--porcelain=v2', '-z', '--untracked-files=all'],
                                 cwd=cwd, stderr=False)
    if code != 0:
        return None, None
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


def resume_block(meta):
    """The error text that stops `resume`, or None when no ticked work lacks its commit.

    `resume` starts the runner again, and the runner skips a task whose boxes are ticked.
    So ticked work without a commit would be lost for good. The text names the task, the
    files and the folder, and gives both ways out. It never advises a discard of the whole folder.
    """
    plan = locate_plan(meta, meta.get('target'))
    found = uncommitted_work(plan) if plan else None
    if not found:
        return None
    where = shlex.quote(found['dir'])
    untracked = set(found['untracked'])
    tracked = [f for f in found['files'] if f not in untracked]
    lost = [f for f in found['files'] if f in untracked]
    discard = []
    if tracked:
        discard.append(f"git -C {where} restore --staged --worktree -- "
                       + ' '.join(shlex.quote(f) for f in tracked))
    if lost:
        discard.append(f"git -C {where} clean -f -- " + ' '.join(shlex.quote(f) for f in lost))
    return '\n'.join([
        'resume refused: ' + ', '.join(found['tasks']) + ' has all its boxes ticked but no commit. '
        'The runner skips a task whose boxes are ticked, so this work would be lost.',
        'Changed files in ' + found['dir'] + ': ' + ', '.join(found['files']),
        'Commit it: ' + f"git -C {where} add -A && git -C {where} commit",
        'Or discard only these files: ' + ' ; '.join(discard),
        'Then run resume again.'])
