"""The docs layout of a repository (designs, plans, backlog, context files) and the layout command."""
from pathlib import Path

from . import common
from .common import die, emit
from .ini import cli_config_paths, merged

DESIGNS_DIR = 'docs/designs'
BACKLOG_DIR = 'docs/backlog'
ARCHITECTURE_DIR = 'docs/architecture'
DEFAULT_PLANS_DIR = 'docs/plans'
ROOT_CONTEXT = ('CLAUDE.md', 'AGENTS.md')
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


def plans_dir(repo):
    """(path relative to the repo, source) of the effective runner plans_dir."""
    value = merged(cli_config_paths(repo)).get('', {}).get('plans_dir', '').strip().strip('"\'')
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
        'designs': DESIGNS_DIR, 'plans': plans, 'completed': completed,
        'backlog': BACKLOG_DIR, 'architecture': ARCHITECTURE_DIR,
    }
    out = {'repo': str(root), 'plans_dir_source': source, 'folders': {}, 'problems': []}
    for name, path in folders.items():
        out['folders'][name] = {'path': path, 'exists': (root / path).is_dir()}
    out['folders']['architecture']['optional'] = True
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
                      if name != 'architecture' and not out['folders'][name]['exists']
                      and (designs_ok or not inside(root / path, root / DESIGNS_DIR))]
    if not out['files'][readme]:
        out['missing'].append(readme)
    return out


def create_layout(repo):
    """Make the missing folders (.gitkeep in empty ones) and the backlog README skeleton.

    It never makes docs/architecture (optional, written by people) and never makes the
    designs folder inside the plans folder.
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
        if name != 'architecture' and folder.is_dir() and not any(folder.iterdir()):
            (folder / '.gitkeep').write_text('', encoding='utf-8')
            created.append(f"{info['path']}/.gitkeep")
    return dict(detect_layout(repo), created=created)


def context_block(layout):
    """The text `plan` adds to the description: context files and the side-finding rule."""
    parts = ['Autopilot context:']
    if layout['context_files']:
        parts.append('before planning, read ' + ', '.join(layout['context_files']) + '.')
    parts.append('Side findings: fix a small issue inside the scope of this plan now; record '
                 f"any other real issue as a backlog item in {layout['folders']['backlog']['path']}/ "
                 '(one file per item) and do not fix it in this plan.')
    return ' '.join(parts)


def cmd_layout(args):
    repo = common.git_root()
    if not repo:
        die('not inside a git repository')
    emit(create_layout(repo) if args.create else detect_layout(repo))
