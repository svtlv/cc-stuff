"""Plan checks and plan revisions (check-plan, plan-rev)."""
import hashlib
import re
import time
from collections import Counter
from pathlib import Path

from . import common
from .common import die, emit, state_root
from .ini import cli_config_paths, runner_settings


# the runner's own plan grammar (pkg/plan/parse.go)
TASK_HEADER_RE = re.compile(r'^###\s+(?:Task|Iteration)\s+([^:]+?):\s*(.*)$')
CHECKBOX_RE = re.compile(r'^\s*-\s+\[([ xX])\]\s*(.*)$')
# an opener has any indent: a fence under "10." or a nested bullet sits 4+ spaces deep
FENCE_RE = re.compile(r'^([ \t]*)(`{3,}|~{3,})')
# a closer has no info string (fenceClosePattern): an inner ```python does not end a block
FENCE_CLOSE_RE = re.compile(r'^([ \t]*)(`{3,}|~{3,})[ \t]*\r?$')
# a heading of level 1 or 2 ends a task section (sectionHeaderPattern of pkg/plan/parse.go)
SECTION_END_RE = re.compile(r'^#{1,2}(?:[ \t]|$)')
# headings that look like tasks but do not match the runner's format
NEAR_TASK_RE = re.compile(r'(?i)^#{1,6}\s*(?:task|iteration|step|phase|stage|milestone|'
                          r'задача|этап|шаг)\s*[\w.]+\s*[:.)-]?')
TEST_WORDS_RE = re.compile(r'(?i)\b(test|tests|testing|spec|lint|verify|validation|pytest|'
                           r'go test|npm test|dotnet test|cargo test)\b')


def indent_width(prefix):
    """The width of a leading whitespace run; a tab counts as 4 columns."""
    return len(prefix) + 3 * prefix.count('\t')


def opens_fence(line):
    """(marker, indent) of a line that opens a code block, or None."""
    m = FENCE_RE.match(line)
    return (m.group(2), indent_width(m.group(1))) if m else None


def closes_fence(line, fence):
    """True when line ends the code block of fence, the (marker, indent) of its opener. A
    closer indented more than 3 beyond the opener is content of the block."""
    m = FENCE_CLOSE_RE.match(line)
    marker, indent = fence
    return bool(m) and m.group(2)[0] == marker[0] and len(m.group(2)) >= len(marker) \
        and indent_width(m.group(1)) <= indent + 3


# The rules of a runner older than v1.7.0-windows.6 (pkg/plan/parse.go of that release).
# Its only fence lines have at most 3 spaces of indent. A `##` line, and after the title a `#`
# line, ends a task also with no blank after the marks. An open box whose text shows a box
# describes the format: it does not keep its task open.
SHORT_FENCE_RE = re.compile(r' {0,3}[`~]')
OLD_SECTION_END_RE = re.compile(r'#{1,2}(?!#)')
FORMAT_BOX_RE = re.compile(r'\[\s*[ xX]?\s*\]', re.ASCII)


def plan_boxes(text, older=False):
    """(task, ticked, text) of every box of the plan, read as the runner reads it.

    A box in a fenced code block is not a box. task is the heading of its task section, or
    None before the first task and after a level 1 or 2 heading. Another `###` heading is a
    part of its task. older reads the plan as an older runner does.
    """
    task, titled, fence = None, False, None
    section_end = OLD_SECTION_END_RE if older else SECTION_END_RE
    for line in text.splitlines():
        marks = not older or SHORT_FENCE_RE.match(line)
        if fence:
            if marks and closes_fence(line, fence):
                fence = None
        elif marks and opens_fence(line):
            fence = opens_fence(line)
        elif not titled and re.match(r'#\s+', line):
            titled = True
        elif TASK_HEADER_RE.match(line):
            task = line[3:].strip()
        elif section_end.match(line) and (titled or line.startswith('##')):
            task = None
        else:
            box = CHECKBOX_RE.match(line)
            if box:
                ticked = box.group(1) != ' '
                if ticked or not (older and FORMAT_BOX_RE.search(box.group(2))):
                    yield task, ticked, box.group(2).strip()


def older_differences(text):
    """(skipped, extra): the (task, box) of the open task boxes that only one runner waits for.

    skipped: only the current runner. An older one can finish the plan and leave the box open.
    extra: only an older runner. It can try to do an example in a code block.
    """
    def waited(older):
        return Counter((task, box) for task, ticked, box in plan_boxes(text, older)
                       if task is not None and not ticked)
    current, old = waited(False), waited(True)
    return list((current - old).elements()), list((old - current).elements())


def scan(lines):
    """(number, line, in_fence) per line; a fence line itself counts as inside."""
    fence = None
    for number, line in enumerate(lines, 1):
        if fence:
            if closes_fence(line, fence):
                fence = None
            yield number, line, True
            continue
        fence = opens_fence(line)
        yield number, line, bool(fence)


def parse_plan(text):
    """(tasks, title, checkboxes outside a task, near task headers, has validation commands) of
    a plan text, as the runner reads it."""
    tasks, task, title = [], None, None
    stray, near, validation = [], [], False
    for number, line, fenced in scan(text.splitlines()):
        if fenced:
            continue
        hm = TASK_HEADER_RE.match(line)
        if hm:
            task = {'id': hm.group(1).strip(), 'title': hm.group(2).strip(), 'boxes': 0,
                    'done': 0, 'tests': False, 'line': number}
            tasks.append(task)
            continue
        is_title = title is None and bool(re.match(r'^#\s+', line))
        if is_title:
            title = line[1:].strip()
        if re.match(r'(?i)^##\s+validation commands', line):
            validation = True
        if task and not is_title and SECTION_END_RE.match(line) \
                and (title is not None or line.startswith('##')):
            task = None
        if NEAR_TASK_RE.match(line) and not hm:
            near.append({'line': number, 'text': line.strip()[:80]})
        cm = CHECKBOX_RE.match(line)
        if cm:
            if task:
                task['boxes'] += 1
                task['done'] += cm.group(1) != ' '
                task['tests'] = task['tests'] or bool(TEST_WORDS_RE.search(cm.group(2)))
            else:
                stray.append({'line': number, 'checked': cm.group(1) != ' ',
                              'text': cm.group(2)[:60]})
    return tasks, title, stray, near, validation


def check_plan(path, plans_dir='docs/plans'):
    """Can the runner execute this file well? Mirrors the runner's parser."""
    path = Path(path)
    if not path.is_file():
        return {'verdict': 'redesign', 'problems': [f'file not found: {path}'], 'warnings': [],
                'tasks': []}
    text = path.read_text(encoding='utf-8', errors='replace')
    tasks, title, stray, near, validation = parse_plan(text)
    problems, warnings = [], []
    skips, extras = older_differences(text)
    if skips:
        warnings.append(f'{len(skips)} open boxes that a runner before v1.7.0-windows.6 does not '
                        f'wait for ({skips[0][0]}: {skips[0][1][:60]}): it ends a task at a line '
                        'that starts with "#" or "##" and no blank, reads a code fence only with '
                        '0-3 spaces of indent, and ignores a box whose text shows a box')
    if extras:
        warnings.append(f'{len(extras)} open boxes that only a runner before v1.7.0-windows.6 '
                        f'waits for ({extras[0][0]}: {extras[0][1][:60]}): it reads a code fence '
                        'only with 0-3 spaces of indent, so it can read an example as work')
    if not tasks:
        if near:
            problems.append(f'{len(near)} task-like headings do not use the runner\'s format '
                            f'"### Task N: Title" (e.g. line {near[0]["line"]}: {near[0]["text"]})')
        else:
            problems.append('no "### Task N:" sections: this reads as a design or notes '
                            'document, not an executable plan')
    empty = [t for t in tasks if not t['boxes']]
    if empty:
        problems.append('tasks without checkboxes never finish: ' +
                        ', '.join(f"Task {t['id']}" for t in empty[:5]))
    unchecked_stray = [x for x in stray if not x['checked']]
    if unchecked_stray:
        warnings.append(f'{len(unchecked_stray)} unchecked checkboxes outside task sections '
                        f'(line {unchecked_stray[0]["line"]}) cause extra loop iterations')
    if tasks and near:
        warnings.append(f'{len(near)} headings look like tasks but are not "### Task N:" and '
                        f'will be skipped (line {near[0]["line"]}: {near[0]["text"]})')
    if tasks and not validation and not any(t['tests'] for t in tasks):
        warnings.append('no "## Validation Commands" section and no test steps: nothing '
                        'checks the work between tasks')
    untested = [t for t in tasks if t['boxes'] and not t['tests']]
    if tasks and validation is False and untested and len(untested) < len(tasks):
        warnings.append('tasks without a test step: ' +
                        ', '.join(f"Task {t['id']}" for t in untested[:5]))
    big = [t for t in tasks if t['boxes'] > 12]
    if big:
        warnings.append('very large tasks (more than 12 steps) are better split: ' +
                        ', '.join(f"Task {t['id']} ({t['boxes']})" for t in big[:5]))
    if len(tasks) > 20:
        warnings.append(f'{len(tasks)} tasks: consider splitting into several plans')
    ids = [t['id'] for t in tasks]
    dups = sorted({i for i in ids if ids.count(i) > 1})
    if dups:
        warnings.append('duplicate task numbers: ' + ', '.join(dups))
    total = sum(t['boxes'] for t in tasks)
    done = sum(t['done'] for t in tasks)
    status = ('complete' if total and done == total else
              'in progress' if done else 'not started')
    verdict = 'redesign' if problems else ('warnings' if warnings else 'ready')
    try:
        inside = path.resolve().is_relative_to((Path(common.git_root() or '.') / plans_dir).resolve())
    except (AttributeError, ValueError):
        inside = str(path.resolve()).startswith(str((Path(common.git_root() or '.') / plans_dir).resolve()))
    return {'verdict': verdict, 'status': status, 'title': title, 'problems': problems,
            'warnings': warnings, 'validation_commands': validation,
            'in_plans_dir': inside, 'checkboxes': {'total': total, 'done': done},
            'tasks': [{k: t[k] for k in ('id', 'title', 'boxes', 'done', 'tests')}
                      for t in tasks]}


def cmd_check_plan(args):
    plans_dir = runner_settings(cli_config_paths(common.git_root())).get('plans_dir', 'docs/plans')
    emit(dict(check_plan(args.plan, plans_dir), plan=args.plan))


def plan_store(plan):
    """Revision folder of one plan file, keyed by its absolute path."""
    key = hashlib.sha1(str(Path(plan).resolve()).encode()).hexdigest()[:12]
    return common.make_dirs(state_root() / 'plans' / f'{Path(plan).stem[:40]}-{key}')


def cmd_plan_rev(args):
    """Snapshot a plan before a revision, diff against it, or retire a superseded plan."""
    import difflib
    plan = Path(args.plan)
    if not plan.is_file():
        die(f'plan file not found: {plan}')
    folder = plan_store(plan)
    revs = sorted(folder.glob('rev-*.md'), key=lambda p: int(p.stem[4:]))
    if args.action == 'snapshot':
        dest = folder / f'rev-{len(revs) + 1}.md'
        common.atomic_write(dest, plan.read_bytes())
        emit({'ok': True, 'revision': len(revs) + 1, 'snapshot': str(dest)})
        return
    if args.action == 'diff':
        if not revs:
            die('no snapshot: run plan-rev snapshot before changing the plan')
        before = revs[-1].read_text(encoding='utf-8').splitlines()
        after = plan.read_text(encoding='utf-8').splitlines()
        diff = list(difflib.unified_diff(before, after, f'{plan} (before)', f'{plan} (after)',
                                         lineterm='', n=1))
        check = check_plan(plan)
        old = check_plan(revs[-1])
        lost = old['checkboxes']['done'] - check['checkboxes']['done']
        emit({'revision': len(revs), 'changed': bool(diff), 'diff': '\n'.join(diff),
              'added': sum(1 for l in diff if l.startswith('+') and not l.startswith('+++')),
              'removed': sum(1 for l in diff if l.startswith('-') and not l.startswith('---')),
              'tasks_before': len(old['tasks']), 'tasks_after': len(check['tasks']),
              'checked_boxes_lost': max(0, lost), 'check': {k: check[k] for k in (
                  'verdict', 'status', 'problems', 'warnings')}})
        return
    # supersede: the plan was replaced by a re-planned file; keep it as a backup, out of plans_dir
    if not args.by or not Path(args.by).is_file():
        die('supersede needs --by <new plan file>')
    backup = folder / f'superseded-{time.strftime("%Y%m%d-%H%M%S")}.md'
    common.atomic_write(backup, plan.read_bytes())
    # the retired plan becomes the new file's "before": plan-rev diff <new> shows the round
    new_folder = plan_store(args.by)
    new_revs = list(new_folder.glob('rev-*.md'))
    carried = new_folder / f'rev-{len(new_revs) + 1}.md'
    common.atomic_write(carried, plan.read_bytes())
    code, out = common.run_quiet(['git', 'ls-files', '--error-unmatch', str(plan)])
    if code == 0:
        common.run_quiet(['git', 'rm', '-q', str(plan)])
        how = 'git rm (restore it from git history or the backup)'
    else:
        plan.unlink()
        how = 'removed (it was not committed; the backup keeps it)'
    emit({'ok': True, 'superseded': str(plan), 'by': args.by, 'backup': str(backup), 'how': how,
          'diff_with': f'plan-rev diff {args.by}', 'snapshot': str(carried)})
