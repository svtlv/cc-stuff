"""Plan checks and plan revisions (check-plan, plan-rev)."""
import hashlib
import re
import time
from pathlib import Path

from . import common
from .common import die, emit, state_root
from .ini import cli_config_paths, merged


# the runner's own plan grammar (pkg/plan/parse.go)
TASK_HEADER_RE = re.compile(r'^###\s+(?:Task|Iteration)\s+([^:]+?):\s*(.*)$')
CHECKBOX_RE = re.compile(r'^\s*-\s+\[([ xX])\]\s*(.*)$')
FENCE_RE = re.compile(r'^ {0,3}(`{3,}|~{3,})')
# headings that look like tasks but do not match the runner's format
NEAR_TASK_RE = re.compile(r'(?i)^#{1,6}\s*(?:task|iteration|step|phase|stage|milestone|'
                          r'задача|этап|шаг)\s*[\w.]+\s*[:.)-]?')
TEST_WORDS_RE = re.compile(r'(?i)\b(test|tests|testing|spec|lint|verify|validation|pytest|'
                           r'go test|npm test|dotnet test|cargo test)\b')


def scan(lines):
    """(number, line, in_fence) per line; a fence line itself counts as inside."""
    fence = None
    for number, line in enumerate(lines, 1):
        m = FENCE_RE.match(line)
        if fence:
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence):
                fence = None
            yield number, line, True
            continue
        if m:
            fence = m.group(1)
            yield number, line, True
            continue
        yield number, line, False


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
        if re.match(r'^#\s+', line) and title is None:
            title = line[1:].strip()
        if re.match(r'(?i)^##\s+validation commands', line):
            validation = True
        is_h2 = line.startswith('##') and not line.startswith('###')
        is_h1 = line.startswith('#') and not line.startswith('##') and title is not None \
            and line[1:].strip() != title
        if task and (is_h2 or is_h1):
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
    tasks, title, stray, near, validation = parse_plan(
        path.read_text(encoding='utf-8', errors='replace'))
    problems, warnings = [], []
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
    plans_dir = merged(cli_config_paths(common.git_root())).get('', {}).get('plans_dir', 'docs/plans')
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
