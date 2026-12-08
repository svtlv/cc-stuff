"""The carry of the conversation files of a run to another account folder.

A CLI keeps each conversation in the folder of its account, so `--resume <id>` finds nothing
after a switch to another folder. This module selects the conversation files of the run folders
and copies them to the other folder. It copies conversation files only: no settings, no login
file and no `memory/`.

- Claude: `projects/<name>/<uuid>.jsonl`, `<uuid>/subagents/*` and `<uuid>/tool-results/*`.
- Codex: `sessions/*/*/*/rollout-*.jsonl` whose first line is `session_meta` of a run folder.

It never moves, overwrites or deletes a file of a profile. It removes only its own temporary
file. A file that is already at the target stays. No symbolic link below a project folder or
below `sessions/` is followed.

A copy holds quota records of the old account. So each copy gets a carry mark before it appears
(`account.record_carried`), and the quota probe ignores its older records.
"""
import json
import os
import re
import shutil
import tempfile
from pathlib import Path

from . import account, common

# a longer project name is cut by Claude, which adds a hash of its own after these characters
NAME_LIMIT = 200
UUID = re.compile(r'[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}')
SIDE_FOLDERS = ('subagents', 'tool-results')
HEAD_BYTES = 4 * 1024 * 1024  # the most that is read to find the folder of a conversation
TEMP_PREFIX = '.ap-carry-'
# the parts of a relative path that make its base: links count only below it
BASE_PARTS = {'claude': 2, 'codex': 1}

NO_PROJECTS = 'no projects/ folder in the old Claude folder'
NO_SESSIONS = 'no sessions/ folder in the old Codex home'
UNKNOWN_ROLLOUT = 'unknown first line in a Codex rollout'
LINK_IN_TARGET = 'a link is in the way in the new account'


def project_name(path):
    """The name of the Claude project folder of a run folder."""
    return re.sub(r'[^A-Za-z0-9]', '-', path)


def folder_key(path):
    """One form of a folder path, so that two ways to the same folder compare equal."""
    return os.path.normcase(os.path.realpath(path))


def reason(action, name, error):
    return f'{action} {name}: {getattr(error, "strerror", None) or type(error).__name__}'


def entries(path, problems):
    """The entries of a folder that are no symbolic link, sorted by name."""
    try:
        with os.scandir(path) as found:
            return sorted((e for e in found if not e.is_symlink()), key=lambda e: e.name)
    except OSError as error:
        problems.append(reason('cannot read', Path(path).name, error))
        return []


def changed(entry, since, problems):
    """True for a regular file that changed at or after `since` (None: each file)."""
    try:
        return entry.is_file() and (since is None or entry.stat().st_mtime >= since)
    except OSError as error:
        problems.append(reason('cannot read', entry.name, error))
        return False


def recorded_cwd(path):
    """The first `cwd` that a Claude transcript records, or None."""
    left = HEAD_BYTES
    with open(path, 'rb') as handle:
        while left > 0:
            line = handle.readline(left)
            if not line:
                break
            left -= len(line)
            if b'"cwd"' not in line:
                continue
            try:
                value = json.loads(line).get('cwd')
            except (ValueError, AttributeError, RecursionError):
                continue
            if isinstance(value, str) and value:
                return value
    return None


def claude_files(root, folders, since=None):
    """(relative paths, problems): the conversation files of the run `folders` under `root`.

    The project name is lossy, so a conversation whose first recorded `cwd` is another folder is
    left out. A name over the limit matches by its start only, so it also needs that `cwd`.
    """
    projects = Path(root) / 'projects'
    if not projects.is_dir():
        return [], [NO_PROJECTS]
    names = {os.path.normcase(project_name(form)) for folder in folders
             for form in (os.path.abspath(folder), os.path.realpath(folder))}
    starts = tuple(name[:NAME_LIMIT] for name in names if len(name) > NAME_LIMIT)
    wanted = {folder_key(folder) for folder in folders}
    files, problems = [], []
    try:
        with os.scandir(projects) as found:
            matches = sorted(e.name for e in found if e.is_dir())
    except OSError as error:
        return [], [reason('cannot read', 'projects', error)]
    for name in matches:
        long_name = os.path.normcase(name).startswith(starts) if starts else False
        if not long_name and os.path.normcase(name) not in names:
            continue
        inside = {e.name: e for e in entries(projects / name, problems)}
        for file_name, entry in inside.items():
            uuid, extension = os.path.splitext(file_name)
            if extension != '.jsonl' or not UUID.fullmatch(uuid) \
                    or not changed(entry, since, problems):
                continue
            try:
                cwd = recorded_cwd(entry.path)
            except OSError as error:
                problems.append(reason('cannot read', file_name, error))
                continue
            if (cwd is None and long_name) or (cwd is not None and folder_key(cwd) not in wanted):
                continue
            base = Path('projects', name)
            files.append(base / file_name)
            side = inside.get(uuid)
            if side is None or not side.is_dir():
                continue
            for sub in entries(side.path, problems):
                if sub.name in SIDE_FOLDERS and sub.is_dir():
                    files.extend(base / uuid / sub.name / item.name
                                 for item in entries(sub.path, problems)
                                 if changed(item, since, problems))
    return files, problems


def rollout_cwd(path):
    """The `cwd` of the `session_meta` first line of a rollout, '' for an empty file, else None."""
    with open(path, 'rb') as handle:
        line = handle.readline(HEAD_BYTES)
    if not line.strip():
        return ''
    try:
        record = json.loads(line)
        cwd = record['payload']['cwd'] if record['type'] == 'session_meta' else None
    except (ValueError, LookupError, TypeError, RecursionError):
        return None
    return cwd if isinstance(cwd, str) and cwd else None


def codex_files(root, folders, since=None):
    """(relative paths, problems): the rollouts of the run `folders` under `root`."""
    sessions = Path(root) / 'sessions'
    if not sessions.is_dir():
        return [], [NO_SESSIONS]
    wanted = {folder_key(folder) for folder in folders}
    files, problems = [], []
    days = [sessions]
    for _level in ('year', 'month', 'day'):
        days = [Path(e.path) for parent in days for e in entries(parent, problems) if e.is_dir()]
    for day in days:
        for entry in entries(day, problems):
            if not (entry.name.startswith('rollout-') and entry.name.endswith('.jsonl')
                    and changed(entry, since, problems)):
                continue
            try:
                cwd = rollout_cwd(entry.path)
            except OSError as error:
                problems.append(reason('cannot read', entry.name, error))
                continue
            if cwd is None:
                problems.append(UNKNOWN_ROLLOUT)
            elif cwd and folder_key(cwd) in wanted:
                files.append(Path(entry.path).relative_to(root))
    return files, problems


SELECTIONS = {'claude': claude_files, 'codex': codex_files}


def present(source, target):
    """`kept`, or `older` when the file at the target holds less than the source."""
    try:
        if os.path.samefile(source, target):
            return 'kept'
        return 'older' if os.path.getsize(source) > os.path.getsize(target) else 'kept'
    except FileNotFoundError:
        return 'kept'  # a link to nothing: it is not ours to replace


def publish(temp, target):
    """Give the temporary file its name with a call that cannot replace a file."""
    if common.WINDOWS:
        os.rename(temp, target)
    else:
        os.link(temp, target)


def copy_file(source, target):
    """Copy one file to a target that does not exist: `copied`, `kept` or `older`.

    The copy has mode 0600 and the time of the source. A kill leaves no half file at `target`,
    and no copy without its carry mark.
    """
    if os.path.lexists(target):
        return present(source, target)
    common.make_dirs(target.parent)
    handle, temp = tempfile.mkstemp(prefix=TEMP_PREFIX, suffix='.tmp', dir=str(target.parent))
    try:
        with open(handle, 'wb') as out, open(source, 'rb') as data:
            shutil.copyfileobj(data, out)
            common.fsync_file(out)
            times = os.fstat(data.fileno())
        os.utime(temp, ns=(times.st_atime_ns, times.st_mtime_ns))
        account.record_carried(target, common.now())
        try:
            publish(temp, target)
        except FileExistsError:
            return present(source, target)
        common.fsync_dir(target.parent)
        return 'copied'
    finally:
        try:
            os.unlink(temp)
        except FileNotFoundError:
            pass  # Windows: the rename took the temporary name away


def linked(root, relative, base_parts):
    """True when a folder of `relative` below its base is a symbolic link under `root`."""
    path = Path(root, *relative.parts[:base_parts])
    for part in relative.parts[base_parts:-1]:
        path = path / part
        if path.is_symlink():
            return True
    return False


def carry(cli, source, target, folders, since=None):
    """Copy the conversation files of `cli` (`claude`, `codex`) from `source` to `target`.

    `source` and `target` are the account folders, `folders` the run folders, `since` the epoch
    time before which a file did not change in this work. The result has the counts `copied`,
    `kept` and `older` and the list `problems`. A failed file does not stop the other files.
    """
    files, problems = SELECTIONS[cli](source, folders, since)
    result = {'copied': 0, 'kept': 0, 'older': 0, 'problems': problems}
    for relative in files:
        origin, goal = Path(source) / relative, Path(target) / relative
        try:
            if linked(target, relative, BASE_PARTS[cli]) \
                    and not (goal.exists() and os.path.samefile(origin, goal)):
                problems.append(LINK_IN_TARGET)
                continue
            result[copy_file(origin, goal)] += 1
        except OSError as error:
            problems.append(reason('cannot copy', relative.name, error))
    result['problems'] = list(dict.fromkeys(problems))
    return result
