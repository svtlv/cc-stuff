"""The guard record of a session: sessions/<id>/guard.json (Story 8).

Only a session with this record can get a restart from the watchdog. The session start writes
it. A check of the watchdog writes it for a live session that has none (an older session).

    follows_chat   the session started under the account of the chat that watches its flow
    branch         the branch of the session folder at the start; null for a detached HEAD
    branches       the branches that the checks saw in the run folder
    restarts       the watchdog restarts without progress, along the chain
    mark           the progress mark, along the chain

A chain is the sessions that `restore_from` links: a resumed session copies `restarts` and `mark`
from its source.
"""
import contextlib
from pathlib import Path

from . import account, common
from .flows import load_flow
from .place import plan_branch

GUARD_FILE = 'guard.json'
# the lock of a session that a stop, a watchdog restart or an account switch holds
MOVE_LOCK = 'move.lock'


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
    with contextlib.suppress(Exception):
        write(sdir, new_record(sdir, meta))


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


def age_key(session, meta):
    """The sort key of sessions by their start: the newest one is the largest."""
    return (meta or {}).get('created') or 0, session


def newest(session, metas=None):
    """The newest session of the chain of session: session itself when nothing resumes it."""
    metas = session_metas() if metas is None else metas
    return max(chain(session, metas), key=lambda sid: age_key(sid, metas.get(sid)))
