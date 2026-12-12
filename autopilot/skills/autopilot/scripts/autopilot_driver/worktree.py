"""Git state of a checkout: changed files, snapshots, flow baselines, restores."""
import hashlib
import os
import subprocess
from pathlib import Path

from . import common
from .common import NO_WINDOW, read_json, state_root


def porcelain_paths(repo):
    """Changed and untracked paths as the runner counts them (git status -uall), unquoted."""
    try:
        out = subprocess.run(['git', 'status', '--porcelain', '-z', '--untracked-files=all'],
                             cwd=repo, capture_output=True, text=True, encoding='utf-8',
                             errors='replace', timeout=15, stdin=subprocess.DEVNULL,
                             **NO_WINDOW).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    entries, paths = out.split('\0'), []
    i = 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if len(entry) < 4:
            continue
        paths.append(entry[3:])
        if entry[0] in 'RC':
            i += 1  # -z puts a rename's source path in the next entry
    return paths


def file_state(path):
    """A short content hash of a file (a symlink: of its target); None when it does not exist."""
    try:
        if path.is_symlink():
            data = b'link:' + os.readlink(path).encode()
        elif path.is_file():
            data = path.read_bytes()
        else:
            return None
    except OSError:
        return None
    return bytes_state(data)


def bytes_state(data):
    """The file_state of a file with these bytes."""
    return hashlib.sha1(data).hexdigest()[:16]


def dirty_snapshot(repo):
    """{path: content hash, None when deleted} for every changed, added or untracked file.

    Renames count as a deletion plus a new file, so each side can be moved on its own.
    """
    try:
        out = subprocess.run(['git', 'status', '--porcelain', '-z', '--untracked-files=all',
                              '--no-renames'], cwd=repo, capture_output=True, text=True,
                             encoding='utf-8', errors='replace', timeout=15,
                             stdin=subprocess.DEVNULL,
                             **NO_WINDOW).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    snap = {}
    for entry in out.split('\0'):
        if len(entry) >= 4:
            snap[entry[3:]] = file_state(Path(repo) / entry[3:])
    return snap


def flow_baseline(flow):
    """The dirty files when the flow started, or None when unknown.

    `flow start` stores them in flow.json; a flow without one (v1) has them in its first session.
    """
    if not flow:
        return None
    if common.FLOW_ID_RE.fullmatch(flow):
        folder = state_root() / 'flows' / flow
        if not (folder / 'flow.json').exists():
            common.on_missing(folder)
        info = read_json(folder / 'flow.json', {}) or {}
        if isinstance(info.get('baseline'), dict):
            return info['baseline']
    root = state_root() / 'sessions'
    if not root.exists():
        return None
    for d in sorted(root.iterdir()):
        meta = read_json(d / 'session.json', {}) or {}
        if meta.get('flow') == flow and isinstance(meta.get('baseline'), dict):
            return meta['baseline']
    return None


# the run logs and session files of the runner
RUNNER_PROGRESS = '.ralphex/progress/'
# the folders of the runner: no move or commit takes them, also with no .ralphex/.gitignore.
# A resume of the runner finds its session there.
RUNNER_DIRS = (RUNNER_PROGRESS, '.ralphex/worktrees/')


def without_runner(paths):
    """The paths outside RUNNER_DIRS (repository paths as Git prints them), in their order."""
    return [p for p in paths if not p.startswith(RUNNER_DIRS)]


def runner_dirs(paths):
    """The folders of RUNNER_DIRS that hold one of the paths."""
    return [d for d in RUNNER_DIRS if any(p.startswith(d) for p in paths)]


def git_ignores(top, path):
    """True when an ignore rule of Git covers path of the work tree top, also with a tracked
    file there."""
    return common.run_quiet(['git', 'check-ignore', '-q', '--no-index', '--', path],
                            cwd=str(top))[0] == 0


def staged_paths(folder, paths):
    """(staged, None): the paths whose index entry in folder differs from HEAD, for a commit of
    only these. (None, the output of git) when git fails.

    No paths give no result: git would list the whole index for an empty list.
    """
    if not paths:
        return [], None
    code, out = common.run_quiet(
        ['git', 'diff', '--cached', '--name-only', '--no-renames', '-z', '--', *paths],
        cwd=str(folder), timeout=60, stderr='on-failure')
    if code != 0:
        return None, out
    return [p for p in out.split('\0') if p], None


def session_changes(repo, baseline):
    """What a move to a new worktree takes: {'move': [...], 'keep': [...]}.

    move: files changed or created since the flow started; they go to the worktree and this
    checkout gets them back as in HEAD. keep: files that had changes before the flow and changed
    again; they are copied, but stay here too, because the earlier changes are not the flow's.
    Files that only had changes before the flow are not touched, and RUNNER_DIRS never are.
    """
    now_ = dirty_snapshot(repo)
    names = without_runner(now_)
    move = sorted(p for p in names if p not in baseline)
    keep = sorted(p for p in names if p in baseline and baseline[p] != now_[p])
    return {'move': move, 'keep': keep, 'state': now_}


def worktree_of(repo, branch):
    """Path of an existing worktree that has branch checked out, or None."""
    _, listing = common.run_quiet(['git', 'worktree', 'list', '--porcelain'], cwd=repo)
    path = None
    for line in (listing or '').splitlines():
        if line.startswith('worktree '):
            path = line[9:]
        elif line == f'branch refs/heads/{branch}' and path:
            return path
    return None


def os_path(path):
    """path in the form of this system: Git lists C:/x on Windows, and a new worktree has C:\\x."""
    return str(Path(path))


def owner_key(branch):
    return f'branch.{branch}.autopilotflow'


def branch_owner(repo, branch):
    """The flow that made branch, or None. Git drops the entry when it deletes the branch."""
    code, out = common.run_quiet(['git', 'config', '--get', owner_key(branch)], cwd=str(repo))
    return out if code == 0 else None


def restore_paths(repo, paths):
    """Give paths back their HEAD state in repo: tracked ones checked out, new ones removed."""
    repo = Path(repo)
    tracked = [p for p in paths if common.run_quiet(['git', 'cat-file', '-e', f'HEAD:{p}'], cwd=repo)[0] == 0]
    new = [p for p in paths if p not in tracked]
    problems = []
    for i in range(0, len(tracked), 100):
        code, out = common.run_quiet(['git', 'checkout', 'HEAD', '--', *tracked[i:i + 100]], cwd=repo,
                                     timeout=60)
        if code != 0:
            problems.append(out[-200:])
    if new:
        # -f: also a file that changed after it was staged
        common.run_quiet(['git', 'rm', '-qf', '--cached', '--ignore-unmatch', '--', *new], cwd=repo)
    for p in new:
        f = repo / p
        try:
            if f.is_symlink() or f.is_file():
                f.unlink()
            parent = f.parent
            while parent != repo and parent.is_dir() and not any(parent.iterdir()):
                parent.rmdir()
                parent = parent.parent
        except OSError as exc:
            problems.append(f'{p}: {exc}')
    return problems
