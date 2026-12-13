"""The guard record of a session: sessions/<id>/guard.json (Story 8).

Only a session with this record can get a restart from the watchdog. The session start writes
it. A check of the watchdog writes it for a live session that has none (an older session).

    follows_chat   the session started under the account of the chat that watches its flow
    branch         the branch of the session folder at the start; null for a detached HEAD
    branches       the branches that the checks saw in the run folder
    restarts       the watchdog restarts without progress, along the chain
    mark           the progress mark, along the chain
    counted        `restarts` has the restart of this session: a second try does not count again
    crashes        the restarts of this session that ended with no result
    refused        why the watchdog tries no restart of this session any more
    told           why this session needs the user: the chat got its line

A chain is the sessions that `restore_from` links: a resumed session copies `restarts` and `mark`
from its source. The four fields below `mark` are there only after a check wrote them.
"""
import contextlib
import os
import time
from pathlib import Path

from . import account, common
from .flows import load_flow
from .place import plan_branch

GUARD_FILE = 'guard.json'
# the lock of a session that a stop, a watchdog restart or an account switch holds
MOVE_LOCK = 'move.lock'
# `restart_by` of a session that no command of the user started: the watchdog, or the conductor
# after a batch of change requests (`changeresume`). `AP stop` of the old session follows it
WATCHDOG, CHANGES = 'watchdog', 'changes'
BUSY = 75  # EX_TEMPFAIL, the exit code of `resume --by watchdog`: try again at the next check


def read(sdir):
    """The guard record of a session folder, or None."""
    record = common.read_json(Path(sdir) / GUARD_FILE)
    return record if isinstance(record, dict) else None


def write(sdir, record):
    common.write_json(Path(sdir) / GUARD_FILE, record)


def new_record(sdir, meta):
    """The first guard record of a session, from its session.json meta."""
    source = meta.get('restore_from')
    kept = (read(Path(sdir).parent / source) if source else None) or {}
    chat = (load_flow(meta.get('flow')) or {}).get('chat_account')
    return {'follows_chat': account.same(meta.get('account'), chat),
            'branch': meta.get('start_branch'), 'branches': [],
            'restarts': kept.get('restarts') or 0, 'mark': kept.get('mark') or {}}


def start(sdir, meta):
    """Write the guard record of a session that starts now. No error leaves this function: a
    session with no record runs too, and the next check writes one while the session is live."""
    try:
        write(sdir, new_record(sdir, meta))
    except Exception as exc:
        with contextlib.suppress(Exception):
            common.log_decision(Path(sdir), kind='note', by='autopilot', text='no guard record',
                                reason=f'{type(exc).__name__}: {exc}')


def keep(sdir, meta):
    """The guard record of a live session, for a check: it makes a missing record and adds the
    branch of the run folder. It writes only a change."""
    old = read(sdir)
    record = dict(old) if old else new_record(sdir, meta)
    seen = record.get('branches') or []
    branch = current_branch(run_folder(meta))
    if branch and branch not in seen:
        record['branches'] = [*seen, branch]
    if record != old:
        write(sdir, record)
    return record


def write_time(sdir, st):
    """When the supervisor of a session wrote last, its state (st) or a line of the runner; 0 when
    nothing tells it."""
    t = st.get('updated') or 0
    with contextlib.suppress(OSError):
        t = max(t, (Path(sdir) / 'output.log').stat().st_mtime)
    return t


def last_write(sdir, st):
    """`write_time` as text, or None."""
    t = write_time(sdir, st)
    return time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(t)) if t else None


# --- the progress mark

def measure(sdir, meta, st):
    """What a session reached, as a mark: counts and lists of items.

    A phase is finished when a step of another phase follows it. A log line is no progress.
    """
    phases = [x.get('phase') for x in st.get('steps') or () if isinstance(x, dict)]
    found = {'phases': unique(a for a, b in zip(phases, phases[1:]) if a and a != b)}
    if meta.get('kind') == 'run':
        code, head = common.run_quiet(['git', 'rev-parse', 'HEAD'], cwd=run_folder(meta),
                                      stderr=False)
        return dict(found, done=(st.get('tasks') or {}).get('done') or 0,
                    commits=[head] if code == 0 else [])
    return dict(found, plan=int(bool(st.get('plan_file'))), rounds=st.get('review_rounds') or 0,
                revised=st.get('review_revised') or 0,
                answered=unique(d.get('question') for d in
                                common.read_jsonl(Path(sdir) / 'decisions.jsonl')
                                if d.get('kind') == 'answer'))


def unique(items):
    return list(dict.fromkeys(x for x in items if x))


def advance(mark, found):
    """(mark with what was found, True for progress). The mark keeps the largest counts and all
    earlier items, so a repeated phase or question is no progress."""
    new, progress = dict(mark), False
    for name, value in found.items():
        if isinstance(value, list):
            new[name] = unique([*(mark.get(name) or []), *value])
            progress |= len(new[name]) > len(mark.get(name) or [])
        else:
            new[name] = max(mark.get(name) or 0, value)
            progress |= value > (mark.get(name) or 0)
    return new, progress


# --- the folder of the runner

def run_folder(meta):
    """Where the runner works: the worktree that a `--worktree` run made, else the session
    folder."""
    repo = Path(meta['repo'])
    if meta.get('kind') == 'run':
        worktree = repo / '.ralphex' / 'worktrees' / plan_branch(meta)
        if worktree.is_dir():
            return worktree
    return repo


def current_branch(folder):
    """The branch of a checkout, '' for a detached HEAD, None when Git cannot read it."""
    code, out = common.run_quiet(['git', 'branch', '--show-current'], cwd=folder, stderr=False)
    return out if code == 0 else None


def branch_exists(folder, branch):
    return common.run_quiet(['git', 'rev-parse', '--verify', '-q', f'refs/heads/{branch}'],
                            cwd=folder)[0] == 0


def folder_problem(meta, record):
    """Why the user must look at the folder of a session first, or None: its folder or a branch
    of its guard record is gone, or the run folder is on another branch."""
    repo = meta.get('repo') or ''
    if not os.path.isdir(repo):
        return f'its folder {repo} is gone'
    folder = run_folder(meta)
    for branch in record.get('branches') or ():
        if not branch_exists(folder, branch):
            return f'its branch {branch} is gone'
    wanted = [record.get('branch') or '']  # '' is a detached HEAD
    if meta.get('kind') == 'run':
        wanted.append(plan_branch(meta))
    found = current_branch(folder)
    if found is None:
        return f'Git cannot read its folder {folder}'
    if found not in wanted:
        return (f"its folder {folder} is on {found or 'no branch'}, not on "
                + ' or '.join(dict.fromkeys(b or 'no branch' for b in wanted)))
    return None


# --- the chain

def session_metas():
    """{session id: its session.json} of the state folder."""
    root = common.state_root() / 'sessions'
    found = {d.name: common.read_json(d / 'session.json')
             for d in (sorted(root.iterdir()) if root.is_dir() else ())}
    return {sid: meta for sid, meta in found.items() if isinstance(meta, dict)}


def chain(session, metas):
    """The ids of session and of each session that resumes it, also through other sessions."""
    found, todo = set(), [session]
    while todo:
        sid = todo.pop()
        if sid not in found:
            found.add(sid)
            todo += [other for other, meta in metas.items() if meta.get('restore_from') == sid]
    return found


def resumed_as(session, metas, registered):
    """The newest session that resumes session, also through others, and whose supervisor
    registered; None when there is none. A start that a kill stopped does not count."""
    found = [sid for sid in chain(session, metas) if sid != session and sid in registered]
    return max(found, key=lambda sid: age_key(sid, metas[sid]), default=None)


def age_key(session, meta):
    """The sort key of sessions by their start: the newest one is the largest."""
    created = (meta or {}).get('created')
    return created if isinstance(created, (int, float)) else 0, session


def newest(session, metas=None):
    """The newest session of the chain of session: session itself when nothing resumes it."""
    metas = session_metas() if metas is None else metas
    return max(chain(session, metas), key=lambda sid: age_key(sid, metas.get(sid)))
