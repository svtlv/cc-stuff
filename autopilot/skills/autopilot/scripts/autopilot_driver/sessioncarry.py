"""The carry of the conversation files of a run to another account folder.

A CLI keeps each conversation in the folder of its account, so `--resume <id>` finds nothing
after a switch to another folder. This module selects the conversation files of the run folders
and copies them to the other folder. It copies conversation files only: no settings, no login
file and no `memory/`.

- Claude: `projects/<name>/<uuid>.jsonl`, `<uuid>/subagents/*` and `<uuid>/tool-results/*`.
- Codex: `sessions/*/*/*/rollout-*.jsonl` whose first line is `session_meta` of a run folder.

It never moves or deletes a file of a profile. It removes only its own temporary file. A file
that is already at the target stays, with one exception: an earlier copy of the carry that the
source only continued gets the longer source (`earlier_copy`). No symbolic link below a project
folder or below `sessions/` is followed.

A copy holds quota records of the old account. So each copy gets a carry mark before it appears
(`account.record_carried`), and the quota probe ignores its older records.

`resume` calls the carry as its journal step `carry` (`carry_step`), before the runner starts. It
logs the result in the old session and never stops a resume. A runner that still does not find a
session after a switch gets its lost line from the supervisor (`log_not_found`).
"""
import json
import os
import re
import shutil
import tempfile
from pathlib import Path

from . import account, capabilities, common, place
from .patterns import SESSION_GONE_RE
from .uncommitted import RESUME_LOST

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
OLDER_COPY = 'the new account keeps an older copy'

# of each CLI: its name, the field of the account record and its folder under the home folder
CLIS = {'claude': ('Claude', 'claude_config_dir', account.HOME_FOLDERS[0]),
        'codex': ('Codex', 'codex_home', account.HOME_FOLDERS[1])}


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
        long_name = os.path.normcase(name).startswith(starts)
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
                                 if not item.name.startswith(TEMP_PREFIX)  # left by a kill
                                 and changed(item, since, problems))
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
    """`kept`, or `older` when the file at the target holds less than the source.

    A link to nothing at the target raises OSError: the new account has no conversation there.
    """
    if os.path.samefile(source, target):
        return 'kept'
    return 'older' if os.path.getsize(source) > os.path.getsize(target) else 'kept'


def earlier_copy(source, target):
    """True when `target` is a copy that the carry made and `source` only continued.

    A carry can copy a conversation that another session of the folder still writes. Such a copy
    holds nothing that its source lacks, so the longer source can take its place.
    """
    if os.path.islink(target) or account.carried_at(target) is None \
            or not os.path.isfile(target) \
            or os.path.getsize(target) >= os.path.getsize(source):
        return False
    with open(source, 'rb') as new, open(target, 'rb') as old:
        return all(new.read(len(chunk)) == chunk
                   for chunk in iter(lambda: old.read(1 << 20), b''))


def publish(temp, target):
    """Give the temporary file its name with a call that cannot replace a file."""
    if common.WINDOWS:
        os.rename(temp, target)
    else:
        os.link(temp, target)


def copy_file(source, target):
    """Copy one file to a target that does not exist, or over an `earlier_copy`: `copied`,
    `kept` or `older`.

    The copy has mode 0600 and the time of the source. A kill leaves no half file at `target`,
    and no copy without its carry mark.
    """
    replace = os.path.lexists(target)
    if replace and not earlier_copy(source, target):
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
            (os.replace if replace else publish)(temp, target)
        except FileExistsError:
            return present(source, target)
        common.fsync_dir(target.parent)
        common.crash_point('resume.carry.file')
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


def moved_clis(old, new):
    """The CLIs whose account folder differs between two account records. A new login in the same
    folder moves no file, and a missing or damaged record makes no claim."""
    if account.fields_of(old) is None or account.fields_of(new) is None:
        return []
    return [cli for cli, (_name, field, _home) in CLIS.items() if old[field] != new[field]]


def account_folder(record, cli):
    """The folder of `cli` in an account record, as a path."""
    _name, field, home = CLIS[cli]
    return account.home_folder(record, field, home)


def run_folders(meta):
    """The folders in which the runner of a session (its session.json) can have worked.

    For a run, the worktree that the runner makes for the plan counts also when it is gone: the
    runner removes its own worktree when it ends.
    """
    folders = [meta['repo']]
    if meta.get('kind') == 'run':
        folders.append(place.run_work(meta)[1])
        folders.append(os.path.join(meta['repo'], '.ralphex', 'worktrees', place.plan_branch(meta)))
    return list(dict.fromkeys(folders))


def resumed_meta(sdir, meta):
    """The session.json of the session that the one in `sdir` resumes (its `meta`), or None."""
    if not meta.get('restore_from'):
        return None
    folder = sdir.parent / meta['restore_from']
    if not (folder / 'session.json').exists():
        common.on_missing(folder)  # a lost state folder: the mirror brings it back
    older = common.read_json(folder / 'session.json')
    return older if isinstance(older, dict) else None


def chain_start(sdir, meta):
    """The `created` time of the first session of the `restore_from` chain of `sdir`, or None."""
    seen = {sdir.name}
    while meta.get('restore_from') not in seen:
        older = resumed_meta(sdir, meta)
        if older is None:
            break  # no older session, or it is gone: the chain starts here
        sdir, meta = sdir.parent / meta['restore_from'], older
        seen.add(sdir.name)
    created = meta.get('created')
    return created if isinstance(created, (int, float)) else None


def lost_reasons(cli, result, executor):
    """Why the new account has not all of the conversation of `cli`, after the result of a carry.

    The review CLI often has no conversation yet, so only the CLI of the executor must have one.
    """
    reasons = list(result['problems'])
    if cli != executor:
        reasons = [why for why in reasons if why not in (NO_PROJECTS, NO_SESSIONS)]
    if result['older']:
        reasons.append(OLDER_COPY)
    elif cli == executor and not (reasons or result['copied'] or result['kept']):
        reasons.append(f'no {CLIS[cli][0]} session file of the run folder to copy')
    return reasons


def counts(cli, result):
    """The counts of one CLI as a short text, or None when no file is on the new account."""
    there = result['kept'] + result['older']
    if not result['copied'] and not there:
        return None
    return f"{CLIS[cli][0]} {result['copied']} copied, {there} already there"


def carry_session(sdir, meta, target):
    """Carry the conversation files of the session in `sdir` from its account to the account
    `target`, and log the result in its decision log. An error of the carry is a lost line.
    """
    old = meta.get('account')
    moved = moved_clis(old, target)
    if not moved:
        return
    done, lost = [], []
    try:
        clis = [cli for cli in capabilities.tools_used(meta) if cli in moved]
        folders, since = run_folders(meta), chain_start(sdir, meta)
    except Exception as error:
        clis = []
        lost.append(reason('cannot find', 'the run folders', error))
    executor = 'codex' if meta.get('executor') == 'codex' else 'claude'
    for cli in clis:
        try:
            result = carry(cli, account_folder(old, cli), account_folder(target, cli), folders,
                           since)
        except Exception as error:
            lost.append(reason('cannot carry', f'the {CLIS[cli][0]} files', error))
            continue
        done.append(counts(cli, result))
        lost.extend(lost_reasons(cli, result, executor))
    try:
        log_carry(sdir, target, [text for text in done if text], lost)
    except OSError:
        pass  # the log is never a reason to stop a resume


def log_carry(sdir, target, done, lost):
    """The carry line once for each target account, and each lost line once."""
    lines = common.read_jsonl(sdir / 'decisions.jsonl')
    key = account.key(target)
    if done and all(line.get('carried') != key for line in lines):
        common.log_decision(
            sdir, kind='recovery', by='autopilot', carried=key,
            text=f"carried the session files to the account {account.describe(target)}: "
                 f"{'; '.join(done)}",
            reason='the runner resumes the same conversation on the new account')
    log_lost(sdir, lines, lost)


def log_lost(sdir, lines, lost):
    """Each lost line that is not in `lines`, the decision log of `sdir`, once."""
    seen = {line.get('text') for line in lines}
    for why in dict.fromkeys(lost):
        text = f'{RESUME_LOST}session not on the new account ({why})'
        if text not in seen:
            effect = 'a conversation can miss the later work' if why == OLDER_COPY \
                else 'the resume goes on'
            common.log_decision(sdir, kind='recovery', by='autopilot', text=text,
                                reason=f'{effect}; no user step is needed')


def log_not_found(sdir, meta, line):
    """Log the lost line when the runner line `line` says that a CLI did not find its session,
    and the session in `sdir` resumes one that had another folder for that CLI.
    """
    found = SESSION_GONE_RE.match(line)
    if not found:
        return
    phase = found.group(1)
    cli = 'codex' if phase == 'codex' or meta.get('executor') == 'codex' else 'claude'
    try:
        older = resumed_meta(sdir, meta)
        if older and cli in moved_clis(older.get('account'), meta.get('account')):
            log_lost(sdir, common.read_jsonl(sdir / 'decisions.jsonl'),
                     [f'the runner did not find the previous {phase} session'])
    except OSError:
        pass  # the log is never a reason to stop the reader of the runner output


def carry_step(journal, sdir, meta, target):
    """The step `carry` of a `resume` journal.

    A newer account can replace the stored one until the new session exists. `Journal.step` returns
    the data of a marked step, so the carry runs again for another target. It is idempotent.
    """
    key = account.key(target)

    def do():
        carry_session(sdir, meta, target)
        return {'key': key}

    if journal.step('carry', do)['key'] != key:
        do()
