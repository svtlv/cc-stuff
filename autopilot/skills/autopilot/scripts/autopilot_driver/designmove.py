"""The design of a finished epic: `design publish` moves it to docs/designs/completed/.

    take_back ──► git mv ──► links ──► one commit ──► flow.json ──► push

There is no journal: HEAD of the integration worktree shows how far an earlier publish came.

| HEAD has the design in | An earlier publish | This publish |
|---|---|---|
| docs/designs/ | made no commit | takes the changes of a stopped move back, then moves |
| docs/designs/completed/ | made the commit | makes no commit, and records the new path |

A design in another folder stays there. Layer: it is below `steps`, which calls it.
"""
import os
import posixpath
import re
from pathlib import Path

from . import common
from .flows import FlowError, edit_flow
from .layout import BACKLOG_DIR, DESIGNS_COMPLETED, DESIGNS_DIR, plans_dir
from .worktree import restore_paths, staged_paths, without_runner

# test-only: before the commit, and between it and the record
MOVE_POINTS = ('design-publish.moving', 'design-publish.moved')
PATH_CHARS = r'[\w./:%@+~-]'
# the start of a Markdown link, of a link definition or of an HTML link, then its path
LINK = re.compile(r'(\]\(\s*<?|^ {0,3}\[[^\]\n]+\]:[ \t]*<?|\b(?:href|src)=["\'])'
                  r'([^\s()<>"\'#?]+)', re.M)


def git(folder, *argv, timeout=60):
    """(exit code, output): an output to parse has no warnings in it."""
    return common.run_quiet(['git', *argv], cwd=str(folder), timeout=timeout,
                            stderr='on-failure')


def git_ok(folder, *argv, timeout=60):
    code, out = git(folder, *argv, timeout=timeout)
    if code != 0:
        raise FlowError(f'git {argv[0]} failed in {folder}: {out.strip()[-300:]}')
    return out


# --- the links

def relative(path, folder):
    return posixpath.relpath('/' + path, '/' + folder)


def relink(text, path, old, new):
    """The text of the file path with each mention of the file old changed to new: a path from
    the repository root, or one from the folder of the file. A URL stays as it is."""
    folder = posixpath.dirname(path)

    def change(m):
        found = m.group()
        if found.lstrip('/') == old:
            return found.replace(old, new)
        if posixpath.normpath(posixpath.join(folder, found)) == old:
            return ('./' if found.startswith('./') else '') + relative(new, folder)
        return found

    name = re.escape(posixpath.basename(old))
    # the first lookbehind starts a match only at the start of a path: no slow search
    return re.sub(rf'(?<!{PATH_CHARS}){PATH_CHARS}*{name}(?![\w/-]|\.\w)', change, text)


def rebase(text, wt, old, new):
    """The text of the design old for its new place: a relative link to a file or folder of the
    worktree still finds it."""
    def change(m):
        path = posixpath.normpath(posixpath.join(posixpath.dirname(old), m[2]))
        # os.path.exists, not Path.exists: a very long `data:` link is no error
        if path.startswith('/') or path != old and not os.path.exists(Path(wt) / path):
            return m.group()
        return m[1] + relative(new if path == old else path, posixpath.dirname(new)) + (
            '/' if m[2].endswith('/') else '')

    return relink(LINK.sub(change, text), new, old, new)


def linking_files(wt, old, new):
    """The Markdown files of HEAD that name the design: the designs README, the plans and the
    backlog."""
    plans = plans_dir(wt)[0]
    folders = [f'{DESIGNS_DIR}/README.md', BACKLOG_DIR]
    folders += [] if Path(plans).is_absolute() else [plans]  # outside the repository
    code, out = git(wt, 'grep', '--no-color', '-lzF', '-e', posixpath.basename(old), 'HEAD', '--',
                    *folders)
    if code not in (0, 1):  # 1: no file
        raise FlowError(f'git grep failed in {wt}: {out.strip()[-300:]}')
    found = [p[len('HEAD:'):] for p in out.split('\0') if p]
    return [p for p in without_runner(found) if p.endswith('.md') and p not in (old, new)
            and (Path(wt) / p).is_file() and not (Path(wt) / p).is_symlink()]


def changed_texts(wt, old, new, read):
    """{path: text} of the files that the move writes; read gives the text of a path today."""
    out = {new: rebase(read(old), wt, old, new)}
    for path in linking_files(wt, old, new):
        text = read(path)
        linked = relink(text, path, old, new)
        if linked != text:
            out[path] = linked
    return out


# --- the files

def plain(text):
    """The text to compare: Git can change the line ends, and run_quiet cuts the last one."""
    return '\n'.join(text.splitlines()).strip()


def committed(wt, path):
    """The plain text of path in HEAD, or None."""
    code, out = git(wt, 'cat-file', 'blob', f'HEAD:{path}')
    return plain(out) if code == 0 else None


def working(wt, path):
    """The plain text of the file path, or None."""
    path = Path(wt) / path
    return plain(path.read_bytes().decode('utf-8', errors='replace')) if path.is_file() else None


def exact(wt, path):
    return (Path(wt) / path).read_bytes().decode('utf-8', errors='surrogateescape')


def in_head(wt, paths):
    return [p for p in git_ok(wt, 'ls-tree', '-z', '--name-only', 'HEAD', '--',
                              *paths).split('\0') if p]


def places(rel):
    """(old, new): the path of the design rel in docs/designs/ and in its completed folder, or
    None for a design in another folder."""
    folder, name = posixpath.split(rel or '')
    if folder not in (DESIGNS_DIR, DESIGNS_COMPLETED):
        return None
    return f'{DESIGNS_DIR}/{name}', f'{DESIGNS_COMPLETED}/{name}'


def take_back(wt, rel):
    """Give the files of a move that a kill stopped before its commit their HEAD state again.

    `design publish` calls it first: its backlog commit takes each changed backlog file. An edit
    that the move did not make stays.
    """
    found = places(rel)
    if not found:
        return
    old, new = found
    if (Path(wt) / old).is_file() and not (Path(wt) / new).is_file():
        return  # git mv is the first change of a move
    if old not in in_head(wt, found):
        return
    texts = changed_texts(wt, old, new, lambda path: committed(wt, path))
    mine = [p for p, text in texts.items() if working(wt, p) == plain(text)]
    if working(wt, new) == committed(wt, old):  # killed right after git mv
        mine.append(new)
    problems = restore_paths(wt, mine + ([] if (Path(wt) / old).is_file() else [old]))
    if problems:  # the backlog commit of the publish would take a half-moved file
        raise FlowError(f'cannot take back a stopped move in {wt}: {problems[0].strip()}')


def move(wt, old, new):
    """Move the design in one commit with its links; the commit. A file with an edit that has no
    commit is an error: the commit would take that edit."""
    edited = [p for p in (old, new, *linking_files(wt, old, new))
              if working(wt, p) != committed(wt, p)]
    if edited:
        raise FlowError(f"{', '.join(edited)} in {wt}: changes with no commit. The publish moves "
                        f'the finished epic to {DESIGNS_COMPLETED}/ and corrects its links. '
                        'Commit the changes or restore the files, then publish again')
    texts = changed_texts(wt, old, new, lambda path: exact(wt, path))
    common.make_dirs((Path(wt) / new).parent)
    git_ok(wt, 'mv', '-f', '--', old, new)
    for path, text in texts.items():
        common.atomic_write(Path(wt) / path, text.encode('utf-8', errors='surrogateescape'))
    common.crash_point('design-publish.moving')
    git_ok(wt, 'add', '--', *texts)
    staged, error = staged_paths(wt, [old, *texts])
    if staged is None:
        raise FlowError(f'git diff failed in {wt}: {error.strip()[-300:]}')
    git_ok(wt, 'commit', '-q', '--only', '-m',
           f'docs(epic): move the finished epic to {DESIGNS_COMPLETED}/', '--', *staged,
           timeout=120)
    return git_ok(wt, 'rev-parse', 'HEAD')


def record(flow, wt, path):
    """The new path in each record of the flow that names the design."""
    with edit_flow(flow) as info:
        info['design'].update(path=path, file=str((Path(wt) / path).resolve()))
        for key in ('epic', 'accepted_design'):
            if info.get(key):
                info[key]['path'] = path


def complete(flow, info):
    """Move the design of an epic with every story done, once: {'path': its path now, 'commit':
    the commit of this call or None}. The caller holds git_lock."""
    wt, rel = info['epic']['worktree'], info['design']['path']
    found = places(rel)
    there = in_head(wt, found) if found else []
    if not there:
        return {'path': rel, 'commit': None}
    old, new = found
    if rel == old and len(there) == 2:
        raise FlowError(f'{new} is already in {wt}: an earlier epic has the same file name, and '
                        'the move would replace it. Rename that file, commit, then publish again')
    commit = move(wt, old, new) if there == [old] else None
    common.crash_point('design-publish.moved')
    if rel != new:
        record(flow, wt, new)
    return {'path': new, 'commit': commit}
