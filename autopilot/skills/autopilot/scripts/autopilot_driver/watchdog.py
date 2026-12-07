"""The watchdog: it restarts the lost supervisors of one state root (Story 8).

It is a plain process. It calls no model and spends no tokens: a check reads files and runs Git.

`decide` selects what a check does with one session:

    restart          a lost session that is allowed, or a resume that a kill left open
    skip             nothing to do now, and why
    needs the user   a lost session that the watchdog must not touch: its folder or its branch
                     is gone, or the folder is on another branch
"""
import collections
import os

from . import common, guard
from .flows import load_flow, step_id, STOP_STATES
from .place import plan_branch
from .sessions import ENDED, session_lost

START_GRACE_S = 120  # a younger session starts now: it is not lost
WORK_LEFT = ('queued', 'planning', 'running', 'merging')  # a story with work left
# a story in one of these states restarts no session (`design merge` handles a merging story)
STORY_ENDS = ('done', 'failed', 'blocked', 'merging')

RESTART, SKIP, USER = 'restart', 'skip', 'needs the user'

Session = collections.namedtuple('Session', 'id dir meta st guard')
# work: the watchdog stays alive for this session
Decision = collections.namedtuple('Decision', 'action reason work')


def load_session(sdir):
    """The records of one session folder, or None for a folder with no session.json."""
    meta = common.read_json(sdir / 'session.json')
    if not isinstance(meta, dict):
        return None
    st = common.read_json(sdir / 'state.json')
    return Session(sdir.name, sdir, meta, st if isinstance(st, dict) else {}, guard.read(sdir))


def load_sessions():
    """{id: Session} of the state root, oldest name first."""
    root = common.state_root() / 'sessions'
    found = (load_session(d) for d in (sorted(root.iterdir()) if root.is_dir() else ()))
    return {s.id: s for s in found if s is not None}


def decide(s, everyone, t=None):
    """What a check does with session s; everyone: {id: Session} of the state root."""
    t = common.now() if t is None else t
    if s.guard is None:
        return Decision(SKIP, 'it has no guard record', False)
    status, resuming = s.st.get('status'), open_resume(s)
    # a resume marks the old session before its last step: only its own mark counts as open
    moved = bool(resuming) and status == 'stopped' \
        and s.st.get('last_error') == f'resumed as {resuming}'
    if status in ENDED and not moved:
        return Decision(SKIP, f'it is {status}', False)
    if common.session_active(s.st):
        return Decision(SKIP, 'it is live', True)
    if t - (s.meta.get('created') or 0) < START_GRACE_S:
        return Decision(SKIP, 'it starts now', True)
    lock = busy_lock(s)
    if lock:
        return Decision(SKIP, f'another command holds its {lock.name}', True)
    if not moved and not session_lost(s.st):
        return Decision(SKIP, 'no supervisor registered it', False)
    reason = not_allowed(s, everyone, resuming)
    if reason:
        return Decision(SKIP, reason, False)
    problem = folder_problem(s)
    if problem:
        return Decision(USER, problem, False)
    return Decision(RESTART, f'its resume as {resuming} is not finished' if resuming
                    else 'its supervisor is lost', True)


def open_resume(s):
    """The session id that the open resume journal of s reserved, or None."""
    record = common.read_json(s.dir / 'ops' / 'resume.json')
    data = record.get('data') if isinstance(record, dict) else None
    reserved = data.get('session') if isinstance(data, dict) else None
    return reserved if isinstance(reserved, str) else None


def busy_lock(s):
    """The lock of s that a live stop, resume or account switch holds, or None. A lock of a dead
    process, or of this thread, does not count."""
    for path in (s.dir / 'ops' / 'resume.lock', s.dir / guard.MOVE_LOCK):
        owner = common.lock_owner(path)
        if owner and path not in common.held_locks() \
                and not common.owner_gone(owner[1], owner[3]):
            return path
    return None


# --- the rules of an allowed session

def not_allowed(s, everyone, resuming=None):
    """Why the lost session s gets no restart (rules 2 to 7), or None.

    resuming: the session that its open resume journal reserved. That session, and each one
    that resumes it, does not count as newer: the restart finishes the journal.
    """
    if stop_request(s.dir):
        return 'its inbox holds a stop request'
    own = guard.chain(resuming, {sid: o.meta for sid, o in everyone.items()}) if resuming else ()
    others = [o for o in everyone.values() if o.id != s.id and o.id not in own]
    for o in others:
        if o.meta.get('restore_from') == s.id:
            return f'{o.id} resumes it'
    info = load_flow(s.meta.get('flow')) or {}
    if info.get('state') in STOP_STATES:
        return f"its flow is {info['state']}"
    if flow_finished(info):
        return 'its flow is finished'
    if info and s.meta.get('step') is not None:
        reason = story_ended(s, info)
        if reason:
            return reason
    mine = guard.age_key(s.id, s.meta)
    for o in others:
        if guard.age_key(o.id, o.meta) > mine and replaces(o, s):
            return f'{o.id} is newer'
    return None


def stop_request(sdir):
    """True when the inbox holds a stop that the supervisor did not read: at once, or after the
    task (with no later cancel)."""
    queued = False
    for path in sorted((sdir / 'inbox').glob('*.json')):
        msg = common.read_json(path)
        if not isinstance(msg, dict):
            continue
        if msg.get('stop'):
            return True
        if 'stop_after_task' in msg:
            queued = bool(msg['stop_after_task'])
    return queued


def flow_finished(info):
    """A complex flow needs its pull request and no story with work left, because that pull
    request can be a draft. A simple flow needs its publish record."""
    if info.get('kind') == 'complex':
        return bool((info.get('epic') or {}).get('pr')) and all(
            (story.get('state') or 'queued') not in WORK_LEFT
            for story in (info.get('steps') or {}).values())
    return info.get('kind') == 'simple' and bool(info.get('publish'))


def story_ended(s, info):
    """Why the story of s restarts no session, or None."""
    sid = step_id(s.meta['step'])
    story = (info.get('steps') or {}).get(sid)
    if story is None:
        return f'its flow has no story {sid}'
    if story.get('state') in STORY_ENDS:
        return f"its story {sid} is {story['state']}"
    queued = max((h.get('t') or 0 for h in story.get('history') or ()
                  if h.get('to') == 'queued'), default=0)
    if (s.meta.get('created') or 0) < queued:
        return f'its story {sid} was queued again later'
    return None


def replaces(o, s):
    """True when the newer session o does the work of s: the same flow, story and kind, and
    with no story the same target. A run also replaces the planning before it."""
    if o.meta.get('flow') != s.meta.get('flow') \
            or step_id(o.meta.get('step')) != step_id(s.meta.get('step')):
        return False
    kinds = (o.meta.get('kind'), s.meta.get('kind'))
    if kinds == ('run', 'plan'):
        return True
    return kinds[0] == kinds[1] and (s.meta.get('step') is not None
                                     or o.meta.get('target') == s.meta.get('target'))


def folder_problem(s):
    """Why the user must look at the folder of s first (rules 8 and 9), or None."""
    repo = s.meta.get('repo') or ''
    if not os.path.isdir(repo):
        return f'its folder {repo} is gone'
    folder = guard.run_folder(s.meta)
    for branch in s.guard.get('branches') or ():
        if not guard.branch_exists(folder, branch):
            return f'its branch {branch} is gone'
    wanted = [s.guard.get('branch') or '']  # '' is a detached HEAD
    if s.meta.get('kind') == 'run':
        wanted.append(plan_branch(s.meta))
    found = guard.current_branch(folder)
    if found is None:
        return f'Git cannot read its folder {folder}'
    if found not in wanted:
        return (f"its folder {folder} is on {found or 'no branch'}, not on "
                + ' or '.join(dict.fromkeys(b or 'no branch' for b in wanted)))
    return None
