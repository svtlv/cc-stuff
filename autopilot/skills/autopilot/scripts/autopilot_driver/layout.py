"""The docs layout of a repository (designs, plans, backlog, context files) and the layout command."""
from pathlib import Path

from . import common
from .common import die, emit
from .ini import cli_config_paths, runner_settings
from .plancheck import TASK_HEADER_RE, scan

DESIGNS_DIR = 'docs/designs'
DESIGNS_COMPLETED = f'{DESIGNS_DIR}/completed'  # the finished epics: design publish makes it
BACKLOG_DIR = 'docs/backlog'
ARCHITECTURE_DIR = 'docs/architecture'
DEFAULT_PLANS_DIR = 'docs/plans'
OPTIONAL_FOLDERS = ('architecture', 'designs_completed')  # never missing, never made by --create
ROOT_CONTEXT = ('CLAUDE.md', 'AGENTS.md')
# the section that every run adds to its plan: it holds no checkbox, so it is no task
SAFETY_HEADING = '## Safety rules for every task (autopilot)'
SAFETY_RULES = (
    'Run each test or smoke test with your own folder: make it with `mktemp -d`, keep it in a '
    'variable with a new name (for example `TMP_STATE`) and use it inside one shell call.',
    'Never delete or write the live autopilot state folder (`~/.local/state/autopilot`), a '
    'flow file, the state mirror or the worktree of another story.',
    'Never run `rm` on this worktree, the state root or the mirror, or on `AUTOPILOT_STATE_DIR` '
    'or another variable that the runner set.',
)
# the backlog README groups the item links under one heading per `worth` value
BACKLOG_HEADINGS = {
    'yes': '## Actionable (`worth: yes`)',
    'later': '## Later (`worth: later`)',
    'no': '## Not worth doing now (`worth: no`)',
}
BACKLOG_README = '''\
# Backlog navigation

Deferred work, one file per item: `{dir}/<YYYYMMDD>-<slug>.md`. The linked records hold the \
requirements and priority decisions. A fixed item is removed with `git rm` in the commit that \
fixes it.

{headings}
'''


def rel(repo, path):
    """path relative to the repository in POSIX form, or absolute when it is outside."""
    try:
        return Path(path).resolve().relative_to(Path(repo).resolve()).as_posix()
    except ValueError:
        return Path(path).resolve().as_posix()


def repo_relative(repo, path):
    """An absolute path inside the repository as a POSIX path relative to it. A relative path,
    and a path outside the repository, stay as they are (the runner prints both forms)."""
    if not path or not Path(path).is_absolute():
        return path
    for base, full in ((Path(repo), Path(path)), (Path(repo).resolve(), Path(path).resolve())):
        try:
            return full.relative_to(base).as_posix()
        except ValueError:
            continue
    return path


def plans_dir(repo):
    """(path relative to the repo, source) of the effective runner plans_dir."""
    value = runner_settings(cli_config_paths(repo)).get('plans_dir', '')
    if not value:
        return DEFAULT_PLANS_DIR, 'default'
    path = Path(value)
    return rel(repo, path if path.is_absolute() else Path(repo) / path), 'config'


def inside(child, parent):
    """True when child is parent or a folder below it."""
    child, parent = Path(child).resolve(), Path(parent).resolve()
    return child == parent or parent in child.parents


def detect_layout(repo):
    """The docs folders, the backlog README, the context files and what --create would make."""
    root = Path(repo)
    plans, source = plans_dir(repo)
    completed = f'{plans}/completed'
    folders = {
        'designs': DESIGNS_DIR, 'designs_completed': DESIGNS_COMPLETED, 'plans': plans,
        'completed': completed, 'backlog': BACKLOG_DIR, 'architecture': ARCHITECTURE_DIR,
    }
    out = {'repo': str(root), 'plans_dir_source': source, 'folders': {}, 'problems': []}
    for name, path in folders.items():
        out['folders'][name] = {'path': path, 'exists': (root / path).is_dir()}
    for name in OPTIONAL_FOLDERS:
        out['folders'][name]['optional'] = True
    readme = f'{BACKLOG_DIR}/README.md'
    out['files'] = {name: (root / name).is_file() for name in ROOT_CONTEXT + (readme,)}
    arch = root / ARCHITECTURE_DIR
    out['context_files'] = [name for name in ROOT_CONTEXT if (root / name).is_file()] + (
        sorted(rel(repo, p) for p in arch.glob('*.md') if p.is_file()) if arch.is_dir() else [])
    designs_ok = not inside(root / DESIGNS_DIR, root / plans)
    if not designs_ok:
        out['problems'].append(
            f'the plans folder {plans} holds {DESIGNS_DIR}: designs never go under the plans '
            f'folder; set plans_dir in .ralphex/config to a folder beside {DESIGNS_DIR} '
            f'(default {DEFAULT_PLANS_DIR})')
    # on that problem --create makes nothing at or below the designs folder
    out['missing'] = [path for name, path in folders.items()
                      if name not in OPTIONAL_FOLDERS and not out['folders'][name]['exists']
                      and (designs_ok or not inside(root / path, root / DESIGNS_DIR))]
    if not out['files'][readme]:
        out['missing'].append(readme)
    return out


def create_layout(repo):
    """Make the missing folders (.gitkeep in empty ones) and the backlog README skeleton.

    It never makes an optional folder (docs/architecture is written by people) and never makes
    the designs folder inside the plans folder.
    """
    root = Path(repo)
    before = detect_layout(repo)
    created = []
    for path in before['missing']:
        if path.endswith('README.md'):
            continue
        (root / path).mkdir(parents=True, exist_ok=True)
        created.append(path)
    readme = root / BACKLOG_DIR / 'README.md'
    if not readme.exists():
        readme.parent.mkdir(parents=True, exist_ok=True)
        readme.write_text(BACKLOG_README.format(
            dir=BACKLOG_DIR, headings='\n\n'.join(BACKLOG_HEADINGS.values())), encoding='utf-8')
        created.append(f'{BACKLOG_DIR}/README.md')
    for name, info in before['folders'].items():
        folder = root / info['path']
        if name not in OPTIONAL_FOLDERS and folder.is_dir() and not any(folder.iterdir()):
            (folder / '.gitkeep').write_text('', encoding='utf-8')
            created.append(f"{info['path']}/.gitkeep")
    return dict(detect_layout(repo), created=created)


def lacks_safety_rules(plan):
    """True when the plan file has no safety section."""
    plan = Path(plan)
    if not plan.is_file():
        return False
    lines = plan.read_bytes().decode('utf-8', 'surrogateescape').splitlines()
    return not any(line.rstrip() == SAFETY_HEADING for line in lines)


def ensure_safety_rules(plan, root=None):
    """Put the safety section into the plan, before its first task, once. True when it did.

    root: a folder that the plan must stay in (a story run: its worktree). The plan is resolved
    first and written at its real path, so a link that leads out of root (a link made after the
    plan was checked) never gets a write: ValueError.

    A `##` heading right above the first task (`## Implementation Steps`) stays with its
    tasks: the section goes above it. The line ends of the file stay as they are.
    """
    plan = Path(plan)
    if root is not None:
        plan = plan.resolve()
        plan.relative_to(Path(root).resolve())  # ValueError: outside the folder
    if not lacks_safety_rules(plan):
        return False
    lines = plan.read_bytes().decode('utf-8', 'surrogateescape').splitlines(keepends=True)
    end = '\r\n' if lines and lines[0].endswith('\r\n') else '\n'
    at = next((number - 1 for number, line, fenced in scan(lines)
               if not fenced and TASK_HEADER_RE.match(line.rstrip('\r\n'))), len(lines))
    above = at - 1
    while above >= 0 and not lines[above].strip():
        above -= 1
    if at < len(lines) and above >= 0 and lines[above].startswith('## '):
        at = above
    head = ''.join(lines[:at])
    if head and not head.endswith('\n'):
        head += end
    if head and not head.endswith(end + end):
        head += end
    section = end.join([SAFETY_HEADING, '', *(f'- {rule}' for rule in SAFETY_RULES)]) + end
    tail = ''.join(lines[at:])
    text = head + section + (end + tail if tail else '')
    common.write_text_atomic(plan, text.encode('utf-8', 'surrogateescape'))
    return True


def context_block(layout):
    """The text `plan` adds to the description: context files and the side-finding rule."""
    parts = ['Autopilot context:']
    if layout['context_files']:
        parts.append('before planning, read ' + ', '.join(layout['context_files']) + '.')
    parts.append('Side findings: fix a small issue inside the scope of this plan now; record '
                 f"any other real issue as a backlog item in {layout['folders']['backlog']['path']}/ "
                 '(one file per item) and do not fix it in this plan.')
    parts.append('Give the plan this rule for every task: a test uses its own new folder from '
                 'mktemp -d and never deletes or writes the autopilot state folder, a flow file '
                 'or another worktree.')
    return ' '.join(parts)


def cmd_layout(args):
    repo = common.git_root()
    if not repo:
        die('not inside a git repository')
    emit(create_layout(repo) if args.create else detect_layout(repo))
