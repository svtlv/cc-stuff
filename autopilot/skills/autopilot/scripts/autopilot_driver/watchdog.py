"""The watchdog: it restarts the lost supervisors of one state root (Story 8).

It is a plain process. It calls no model and spends no tokens: a check reads files and runs Git.

`decide` selects what a check does with one session:

    restart          a lost session that is allowed, or a resume that a kill left open
    wait             a lost session whose usage limit has not reset
    skip             nothing to do now, and why
    needs the user   a lost session that the watchdog must not touch: its folder or its branch
                     is gone, or the folder is on another branch

`check` does it for all sessions, then the start of each lost conductor of a flow (`conductwatch`),
then the two wake passes of the flows: the wake-up of a chat after a usage limit (`wakeplan`), and
of a flow that no chat watches (`idlewake`). A restart is the
child `AP resume <session> --by watchdog`. It ends as one of these:

    restarted        another session goes on
    retry            a lock was busy, or the child crashed: the next check tries again
    refused          resume refused it, or it crashed too often: no more tries
    budget used      too many restarts with no progress: the session is `failed` now

`run` is the process: a check each CHECK_S, until IDLE_S passed without work. Its files are in
the folder watchdog/ of the state root (watchdogjob has the files of its start):

    run.lock         held while a watchdog runs: one for each state root
    state.json       the last check, for `AP watchdog status`
    watchdog.log     JSON lines: the start, the end, and each action of a check once
"""
import collections
import contextlib
import json
import os
import time
import traceback

from . import (
    account, chataccount, common, conductwatch, decidelaunch, guard, hostenv, idlewake, wakeplan,
    watchdogjob)
from .events import current_run
from .flowdone import flow_finished
from .flows import load_flow, QUIET_STATES, step_id, STOP_STATES
from .sessions import ENDED, launched, session_lost
from .wake import deliver, wake_mode

START_GRACE_S = 120  # a younger session starts now: it is not lost
LIMIT_MARGIN_S = 120  # how long after the reset of its usage limit a session gets a restart
MAX_RESTARTS = 3  # the restarts of a chain with no progress
MAX_CRASHES = 3  # the restarts of one session that end with no result
CHILD_TIMEOUT_S = 20 * 60  # longer than one lock wait of the child (common.LOCK_WAIT_S)
CHECK_S = 120  # from one check to the next
IDLE_S = 30 * 60  # the watchdog ends after this time without work
LOG_MAX = 1_000_000  # bytes: a longer watchdog.log becomes watchdog.log.1
# a story in one of these states restarts no session (`design merge` handles a merging story)
STORY_ENDS = ('done', 'failed', 'blocked', 'merging')

RESTART, WAIT, SKIP, USER = 'restart', 'wait', 'skip', 'needs the user'
RESTARTED, RETRY, REFUSED, SPENT = 'restarted', 'retry', 'refused', 'budget used'
ERROR = 'error'  # the check of this session failed
# why the watchdog ended
IDLE, ONCE, SECOND = 'no work', 'one check', 'another watchdog runs'
GONE = 'the state folder is gone'
LOCK_LOST = 'lock lost'  # no end: it takes the lock again

Session = collections.namedtuple('Session', 'id dir meta st guard')
# work: the watchdog stays alive for this session
Decision = collections.namedtuple('Decision', 'action reason work')


def load_sessions():
    """{id: Session} of the state root, oldest name first."""
    root, found = common.state_root() / 'sessions', {}
    for sid, meta in guard.session_metas().items():
        st = common.read_json(root / sid / 'state.json')
        found[sid] = Session(sid, root / sid, meta, st if isinstance(st, dict) else {},
                             guard.read(root / sid))
    return found


def decide(s, everyone, t):
    """What a check does with session s; everyone: {id: Session} of the state root."""
    if s.guard is None:
        return Decision(SKIP, 'it has no guard record', False)
    status, resuming = s.st.get('status'), open_resume(s)
    # a resume marks the old session before its last step; a kill before that leaves a start
    mark = status == 'stopped' and s.st.get('last_error') == f'resumed as {resuming}'
    moved = bool(resuming) and (mark or status in ENDED and half_started(resuming))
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
    if s.guard.get('refused'):
        return Decision(SKIP, f"its restart was refused: {s.guard['refused']}", False)
    if decidelaunch.is_decide(s.meta) and s.meta.get('restore_from'):
        return Decision(SKIP, 'a decision model restarts once', False)
    reason = not_allowed(s, everyone, resuming)
    if reason:
        return Decision(SKIP, reason, False)
    problem = guard.folder_problem(s.meta, s.guard)
    if problem:
        return Decision(USER, problem, False)
    # a decision model has no ralphex usage limit
    if not decidelaunch.is_decide(s.meta) and starts_runner(s) and t < limit_end(s):
        return Decision(WAIT, 'its usage limit has not reset', True)
    return Decision(RESTART, f'its resume as {resuming} is not finished' if resuming
                    else 'its supervisor is lost', True)


def open_resume(s):
    """The session id that the open resume journal of s reserved, or None."""
    record = common.read_json(s.dir / 'ops' / 'resume.json')
    data = record.get('data') if isinstance(record, dict) else None
    reserved = data.get('session') if isinstance(data, dict) else None
    return reserved if isinstance(reserved, str) else None


def half_started(reserved):
    """True when a kill stopped a resume after its session.json and before its supervisor."""
    return (common.state_root() / 'sessions' / reserved / 'session.json').is_file() \
        and not launched(reserved)


def starts_runner(s):
    """False when a restart only finishes a resume whose new session runs already."""
    reserved = open_resume(s)
    return not (reserved and launched(reserved))


def limit_end(s):
    """When a restart may start the runner of s: 0 for now, also when its chat changed the account
    and the restart takes it to one with no such limit."""
    limit = s.st.get('limit') or {}
    target = chataccount.resume_account(s.dir, s.meta, chataccount.switch_data(s.dir))
    if not limit.get('resets_at') or account.leaves_limit(limit, s.meta.get('account'), target):
        return 0
    return limit['resets_at'] + LIMIT_MARGIN_S


def busy_lock(s):
    """The lock of s that a live stop, resume or account switch holds, or None. A lock of a dead
    process, or of this thread, does not count."""
    for path in (s.dir / guard.MOVE_LOCK, s.dir / 'ops' / 'resume.lock'):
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
    with no story the same target. A run also replaces the planning before it. Outside a flow
    each start has a flow id of its own: there the same folder, kind and target count."""
    if o.meta.get('flow') != s.meta.get('flow'):
        return not (load_flow(o.meta.get('flow')) or load_flow(s.meta.get('flow'))) \
            and all(o.meta.get(key) == s.meta.get(key) for key in ('repo', 'kind', 'target'))
    if step_id(o.meta.get('step')) != step_id(s.meta.get('step')):
        return False
    kinds = (o.meta.get('kind'), s.meta.get('kind'))
    if kinds == ('run', 'plan'):
        return True
    return kinds[0] == kinds[1] and (s.meta.get('step') is not None
                                     or o.meta.get('target') == s.meta.get('target'))


# --- one check

def check(t=None):
    """One pass over all sessions and wake-ups: {session or flow id: Decision}, after it did what
    it decided."""
    watchdogjob.require_run_allowed(common.state_root())
    t = common.now() if t is None else t
    everyone, found = load_sessions(), {}
    if account_point(everyone):
        everyone = load_sessions()
    for s in everyone.values():
        try:
            found[s.id] = check_session(s, everyone, t)
        except (Exception, SystemExit) as exc:  # a damaged session never stops the others
            found[s.id] = Decision(ERROR, f'{type(exc).__name__}: {exc}', False)
    for name, outcome in conductwatch.watch_pass().items():
        found[name] = Decision(*outcome)
    for flow, outcome in wakeplan.watch_pass(t, everyone.values(), flow_finished).items():
        found[flow] = Decision(*outcome)
    for flow, outcome in idlewake.watch_pass(t, everyone.values()).items():
        found.setdefault(flow, Decision(*outcome))
    return found


def check_session(s, everyone, t):
    if common.session_active(s.st):
        try:
            guard.keep(s.dir, s.meta)
        except Exception as exc:  # a live session is work, with or without a record
            return Decision(ERROR, f'it is live, but its guard record failed: '
                                   f'{type(exc).__name__}: {exc}', True)
        return Decision(SKIP, 'it is live', True)
    found = decide(s, everyone, t)
    if found.action == RESTART:
        found = restart(s, t)
    if found.action == USER and not s.guard.get('told'):
        note(s, told=found.reason)  # first: an error after it never repeats the line
        tell(s, 'the watchdog did not restart this session: it needs the user', found.reason)
    return found


def account_point(everyone):
    """Move the live sessions whose chat changed its account, when no watch did it: one pass of
    the account switch, in a child, for each switch that is not settled. True when a pass ran.
    A lost session needs no pass: its restart takes the account of the switch."""
    holders = set()
    for s in everyone.values():
        with contextlib.suppress(Exception):  # a damaged session: the watch of the chat tells it
            if s.guard is None or not common.session_active(s.st):
                continue
            holder = chataccount.holder_of(s.dir)
            info = chataccount.pending(holder)
            if holder in holders or not info or info['account_switch'].get('settled') \
                    or info.get('state') in QUIET_STATES:
                continue
            env = child_env(s)
            if not login_problem(s, env):
                holders.add(holder)
                code, out = switch_child(s.id, env)
                if code != 0:
                    log(session=s.id, action='account switch',
                        reason=f'exit code {code}: {out[-300:]}')
    return bool(holders)


def restart(s, t):
    """Resume the lost session s, under its move lock from the decision to the end of the child.
    A stop takes the same lock, so no stop gets lost between the two."""
    try:
        with common.file_lock(s.dir / guard.MOVE_LOCK, wait=0, stale=0):
            everyone = load_sessions()  # again: a stop or a resume can have come first
            if s.id not in everyone:
                return Decision(SKIP, 'it is gone', False)
            found = decide(everyone[s.id], everyone, t)
            return resume(everyone[s.id], t) if found.action == RESTART else found
    except common.LockTimeout as exc:
        return Decision(SKIP, str(exc), True)


def resume(s, t):
    """Start the resume child of s, unless its account or its budget is in the way."""
    env = child_env(s)
    if starts_runner(s):
        problem = login_problem(s, env)
        if problem:
            return refuse(s, problem)
        # the one restart of a decision model is its budget: no count, no progress mark
        if not decidelaunch.is_decide(s.meta) and not count(s):
            return give_up(s, t)
    common.crash_point('watchdog.restart.decided')
    result = resume_child(s.id, env)
    common.crash_point('watchdog.restart.done')
    return settle(s, *result)


def login_problem(s, env):
    """Why a child with the environment env cannot run s under its login, or None."""
    launch = s.meta.get('launch')
    names = launch.get('kept_account_vars') if isinstance(launch, dict) else None
    wanted = [*(names or ()), *(s.meta.get('login_vars') or ())]
    missing = [name for name in dict.fromkeys(wanted) if name not in env]
    if missing:
        return 'the watchdog does not have a setting of its account: ' + ', '.join(missing)
    marks = s.meta.get('login_marks') or {}  # an older session records none
    other = [name for name, mark in hostenv.login_marks(env).items()
             if marks.get(name, mark) != mark]
    if other:
        return 'the watchdog has another value of a setting of its account: ' + ', '.join(other)
    return None


def child_env(s):
    """The environment of the resume child: the account of the chat when s followed it at its
    start, else the account of s. A watchdog with no job has the variables of the chat that
    started it: a login or provider variable that s did not have is not in the result."""
    chat = (load_flow(s.meta.get('flow')) or {}).get('chat_account') \
        if s.guard.get('follows_chat') else None
    env = hostenv.clean_env()
    had = s.meta.get('login_vars')
    if isinstance(had, list):  # an older session records none: its environment stays
        env = {k: v for k, v in env.items() if k not in hostenv.LOGIN_VARS or k in had}
    return dict(account.env_for(chat or s.meta.get('account'), env),
                AUTOPILOT_STATE_DIR=str(common.state_root()))


def resume_child(session, env):
    """(exit code, output) of the resume child."""
    return child(env, 'resume', session, '--by', guard.WATCHDOG)


def switch_child(session, env):
    """(exit code, output) of one pass of the account switch that concerns a session."""
    return child(env, 'watchdog', 'move', session)


def child(env, *args):
    """(exit code, output) of an AP command; the code is None after a timeout, which ends the
    child only and not its process tree. The child goes on when the watchdog is killed."""
    return common.run_quiet(
        [watchdogjob.console_python(), str(common.SCRIPT), *args], timeout=CHILD_TIMEOUT_S,
        cwd=str(common.state_root()), env=env, stderr='on-failure', label=args[0])


def settle(s, code, out):
    """What the result of the resume child means."""
    result = last_json(out)
    if code == guard.BUSY:
        return Decision(RETRY, result.get('busy') or result.get('step_error') or 'busy', True)
    if result.get('session') and not result.get('step_error'):
        return Decision(RESTARTED, f"it goes on as {result['session']}", True)
    if result.get('error'):
        return refuse(s, str(result['error']))
    crashes = (guard.read(s.dir).get('crashes') or 0) + 1
    note(s, crashes=crashes)
    why = f"its resume gave no result (exit code {code}): {(out.splitlines() or [''])[-1]}"
    if crashes >= MAX_CRASHES:
        return refuse(s, why)
    return Decision(RETRY, why, True)


def last_json(out):
    """The last JSON object of an output, {} for none."""
    for line in reversed(out.splitlines()):
        with contextlib.suppress(ValueError):
            found = json.loads(line)
            if isinstance(found, dict):
                return found
    return {}


# --- the budget, and what the user must know

def count(s):
    """Count the restart of s in its guard record, before the child starts; False when the
    budget of its chain is used. Progress since the last restart starts the count again."""
    if s.guard.get('counted'):
        return True  # a second try of the same restart
    mark, progress = guard.advance(s.guard.get('mark') or {},
                                   guard.measure(s.dir, s.meta, s.st))
    restarts = 0 if progress else s.guard.get('restarts') or 0
    if restarts >= MAX_RESTARTS:
        return False
    note(s, restarts=restarts + 1, mark=mark, counted=True)
    return True


def give_up(s, t):
    """The budget is used: s, the newest session of its chain, becomes `failed`."""
    why = (f'the watchdog restarted this work {MAX_RESTARTS} times with no progress. Read '
           f"{s.dir / 'output.log'}, then run AP resume {s.id}")
    # in the log only: a state with no event can still miss one that the supervisor logged
    logged = current_run(common.read_jsonl(s.dir / 'events.jsonl'))
    seq = max([s.st.get('seq') or 0] + [e.get('seq') or 0 for e in logged])
    common.append_jsonl(s.dir / 'events.jsonl', {
        'seq': seq + 1, 't': time.strftime('%H:%M:%S'), 'kind': 'failed', 'error': why,
        'category': 'watchdog'})
    # not `updated`: it stays the last write of the supervisor
    common.write_json(s.dir / 'state.json', dict(s.st, status='failed', last_error=why, ended=t))
    tell(s, 'the watchdog restarts this session no more', why)
    return Decision(SPENT, why, False)


def refuse(s, why):
    """No more restarts of s: the user, or a worker, must resume it."""
    why = why.partition('\n')[0][:300]
    note(s, refused=why)
    tell(s, 'the watchdog could not restart this session', why)
    return Decision(REFUSED, why, False)


def note(s, **fields):
    """Write fields into the guard record of s."""
    guard.write(s.dir, {**(guard.read(s.dir) or {}), **fields})


def tell(s, text, reason):
    """One line in the decision log of s, and one wake line in the chat."""
    common.log_decision(s.dir, kind='recovery', by='autopilot', text=text, reason=reason)
    if (s.meta.get('wake') or wake_mode()) == 'off':
        return
    flow = s.meta.get('flow') or ''
    if not common.FLOW_ID_RE.fullmatch(flow):
        flow = ''
    info = load_flow(flow)
    # fixed text and the flow id only: the chat reads the line as a message of the user
    what = f'flow recover --flow {flow}, then flow next --flow {flow}' if info else 'watch-status'
    line = f'autopilot: reattach to flow {flow} (a lost run needs you): run {what}'
    deliver(info or s.meta, line, line)


# --- the watchdog process

def home():
    """The folder of the watchdog in the state root."""
    return watchdogjob.home(common.state_root())


def run_lock():
    return watchdogjob.run_lock(common.state_root())


def run(once=False, clock=time.time, sleep=time.sleep):
    """The watchdog of this state root, or one check of it. Returns why it ended; a second one
    ends at once."""
    while True:
        try:
            with common.file_lock(run_lock(), wait=0, stale=0):
                ended, failed = watch(once, clock, sleep)
        except common.LockTimeout:
            return SECOND
        # a session that started before the release saw this watchdog and started none: look
        # again. A session that starts after it starts a watchdog.
        if ended == ONCE or ended == IDLE and not new_work(clock(), failed):
            log(text=f'ended: {ended}')
            return ended


def watch(once, clock, sleep):
    """The loop, under the run lock: (why it ended, the sessions whose last check failed)."""
    started = worked = clock()
    logged = {}  # session: what the log has about it
    log(text='started', pid=os.getpid())
    while True:
        t = clock()
        try:
            found = check(t)
        except Exception as exc:  # the state folder could not be read: the next check tries again
            found = {'': Decision(ERROR, f'{type(exc).__name__}: {exc}', False)}
        log_changes(found, logged)
        if any(d.work for d in found.values()):
            worked = t
        save(started, t, worked, found)
        failed = {sid for sid, d in found.items() if d.action == ERROR}
        if once:
            return ONCE, failed
        if t - worked >= IDLE_S:
            return IDLE, failed
        sleep(CHECK_S)
        owner = common.lock_owner(run_lock())
        if not owner or owner[1] != os.getpid():  # somebody emptied the state folder
            return LOCK_LOST, failed


def new_work(t, failed):
    """True when a check would find work now; it changes nothing. failed: the sessions and flows
    whose last check failed, which are no news."""
    everyone = load_sessions()
    for s in everyone.values():
        with contextlib.suppress(Exception, SystemExit):  # a damaged session is no work
            if s.id not in failed and (common.session_active(s.st)
                                       or decide(s, everyone, t).work):
                return True
    return conductwatch.has_work(failed) \
        or wakeplan.has_work(t, everyone.values(), flow_finished, failed) \
        or idlewake.has_work(t, everyone.values(), failed)


def save(started, t, worked, found):
    """state.json: the last check, with each session that it did not leave alone."""
    with contextlib.suppress(OSError):  # a full disk does not end the watchdog
        common.write_json(home() / 'state.json', {
            'started': started, 'last_check': t, 'last_work': worked,
            'sessions': {sid: {'action': d.action, 'reason': d.reason}
                         for sid, d in found.items() if d.work or d.action != SKIP}})


def log_changes(found, logged):
    """Log each action of a check that the log does not have yet."""
    for sid, d in found.items():
        if logged.get(sid) != (d.action, d.reason):
            logged[sid] = (d.action, d.reason)
            if d.action != SKIP:
                log(session=sid, action=d.action, reason=d.reason)


def log(**entry):
    """One line in watchdog.log: the watchdog can have no output stream (pythonw.exe). No error
    leaves this function."""
    path = home() / 'watchdog.log'
    with contextlib.suppress(Exception):
        if path.exists() and path.stat().st_size > LOG_MAX:
            os.replace(path, path.with_name(path.name + '.1'))
    with contextlib.suppress(Exception):
        common.append_jsonl(path, {'t': time.strftime('%Y-%m-%d %H:%M:%S'), **entry})


def status():
    """What `AP watchdog status` shows. It reads only."""
    root = common.state_root()
    owner = watchdogjob.owner(root)
    st = common.read_json(home() / 'state.json')
    st = st if isinstance(st, dict) else {}
    times = {name: time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(st[name]))
             if st.get(name) else None for name in ('started', 'last_check', 'last_work')}
    return {'running': bool(owner), 'pid': owner[0] if owner else None, **times,
            'sessions': st.get('sessions') or {}, 'job': watchdogjob.read_job(root),
            'start_error': watchdogjob.last_error(root), 'state_root': str(root),
            'log': str(home() / 'watchdog.log')}


def cmd_watchdog_run(args):
    """The watchdog process. Hidden: its job runs it, or AP watchdog ensure."""
    if args.root:
        os.environ['AUTOPILOT_STATE_DIR'] = args.root
    root = common.state_root()
    try:
        watchdogjob.require_run_allowed(root)
    except watchdogjob.Fenced as exc:
        common.die(str(exc))
    if args.root and not root.is_dir():
        watchdogjob.forget(root)
        common.emit({'ended': GONE})
        return
    watchdogjob.load_env(root)
    os.chdir(common.make_dirs(home()))  # it must not hold the folder that it was started in
    try:
        ended = run(args.once)
        if ended == IDLE:
            watchdogjob.idle_end(root)
    except Exception:
        log(text='ended with an error', error=traceback.format_exc())
        raise
    common.emit({'ended': ended})


def cmd_watchdog_status(args):
    common.emit(status())
