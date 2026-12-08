"""The wake record of a flow: when its chat must wake after a usage limit.

`flows/<flow>/wake.json` is the one record of that time:

    at       the wake time (epoch seconds): the reset of the limit plus MARGIN_S
    reset    the reset time of the limit that the wake-up is for
    reason   why it is armed, in one line
    by       who armed it: `chat` or `watchdog`
    armed    when it was armed
    account  the account of the chat at that time (no token)
    cli      the tool of the limit episode (claude or codex), or null
    session  the session of the limit episode, or null
    sends    the times at which the wake line was sent
    taken    when a chat took it, or null
    fired    when a fire ran, or null
    handled  the reset times that are settled

It is pending while it has a time, no chat took it and no fire ran. `arm` is a journaled
operation (kind `wake`), so a kill never loses or doubles an armed wake-up. Each change of the
record holds the lock of that operation (`lock`).

The wake pass of the watchdog (`watch_pass`) is the fallback for a chat that armed no host tool.
It calls no model:

    no record waits  arm one from the open limit episodes of the flow
    from `at` on     send the wake line, then RESENDS more times, RESEND_S apart
    flow stopped, finished or on another account of its chat: cancel the record

A reset that is settled (taken, fired, sent the last time or cancelled) goes to `handled`, so the
pass never arms it again. `has_work` tells the watchdog, with no change, that a pass has work.

Layer: this module imports `account`, `chataccount`, `common`, `flows`, `guard`, `journal`,
`quotadisk`, `wake` and `watchdogjob`. It never imports `watchdog`: the caller gives it the
sessions and the test of a finished flow.
"""
import contextlib
import time

from . import account, chataccount, common, flows, guard, journal, quotadisk, watchdogjob
from .quotadisk import epoch
from .wake import deliver, wake_mode

MARGIN_S = 2 * 60  # how long after the reset the chat wakes
RESEND_S = 30 * 60  # from one wake line to the next
RESENDS = 3  # the wake lines after the first one, while no chat takes the record
OLD_S = 24 * 3600  # the pass arms no reset that passed longer ago: an old flow that was left
STEPS = ('record', 'log')  # of the journaled operation `wake`
# before `at`, only these events of a run (and a waiting question) are worth a line to the chat
REAL_EVENTS = ('done', 'failed', 'stopped', 'stalled')
# the actions of the wake pass, for the watchdog log
WAIT, SENT, CANCELLED, ERROR = 'wait', 'wake', 'cancelled', 'error'


def wake_file(flow):
    return common.flow_dir(flow) / 'wake.json'


def read(flow):
    """The wake record of a flow, or None."""
    record = common.read_json(wake_file(flow))
    return record if isinstance(record, dict) else None


def write(flow, record):
    common.write_json(wake_file(flow), record)


@contextlib.contextmanager
def lock(flow):
    """Held for each change of the wake record. Yields the journal folder of the flow."""
    ops = journal.ops_dir(flow=flow)
    with journal.op_lock(ops, 'wake'):
        yield ops


def pending(record):
    """True while the wake-up still waits for a chat."""
    return bool(record) and epoch(record.get('at')) is not None \
        and not record.get('taken') and not record.get('fired')


def due(record, t=None):
    """True when a pending wake-up reached its time."""
    return pending(record) and (common.now() if t is None else t) >= record['at']


def handle(record, reset):
    """Add a settled reset time to the record."""
    handled = record.get('handled') or []
    if reset is not None and reset not in handled:
        record['handled'] = [*handled, reset]


def settled(record, reset, t):
    """True when a wake-up for `reset` is settled: it is in `handled`, or a later reset in there
    has passed, so the chat was woken after this one too."""
    handled = (record or {}).get('handled') or []
    return reset in handled or any(epoch(h) is not None and reset <= h <= t for h in handled)


def sends_left(record):
    """True while the watchdog still has a wake line to send for a pending record."""
    return pending(record) and len(record.get('sends') or []) <= RESENDS


def take(flow, started):
    """A chat whose watch started at `started` takes a due wake-up: the record when this call
    took it, else None. A watch that started before the wake time does not count, because it can
    be an old one of the limited chat."""
    if not due(read(flow), started):
        return None
    with lock(flow):
        record = read(flow)
        if not due(record, started):
            return None
        record['taken'] = common.now()
        handle(record, record.get('reset'))
        write(flow, record)
        return record


def fire(flow):
    """The first fire of a wake-up takes it: the record when this call fired it, else None. Each
    reset of the open limit episodes that has passed is settled with it."""
    with lock(flow):
        record = read(flow)
        if not record or record.get('fired') or epoch(record.get('at')) is None:
            return None
        t = common.now()
        record.update(fired=t, taken=record.get('taken') or t)
        handle(record, record.get('reset'))
        for _session, limit in episodes(flow):
            reset = epoch(limit.get('resets_at'))
            if reset is not None and reset <= t:
                handle(record, reset)
        write(flow, record)
        return record


# the limit episode of a wake-up ---------------------------------------------------------------

def episodes(flow):
    """[(session id, limit episode)] of the sessions of a flow that are not done, oldest first."""
    root = common.state_root() / 'sessions'
    found = []
    for s in flows.flow_sessions(flow):
        if s['status'] == 'done':
            continue
        limit = (common.read_json(root / s['session'] / 'state.json') or {}).get('limit')
        if isinstance(limit, dict):
            found.append((s['session'], limit))
    return found


def episode_for(found, at):
    """The episode that a wake-up at `at` is for: of the resets up to `at` the last one, else the
    newest episode; of equal ones the newer session. (None, {}) with no episode."""
    def reset(item):
        return epoch(item[1].get('resets_at'))

    reached = [item for item in found if reset(item) is not None and reset(item) <= at]
    if reached:
        return max(reversed(reached), key=reset)
    if found:
        return max(reversed(found), key=lambda item: epoch(item[1].get('since')) or 0)
    return None, {}


# arm ------------------------------------------------------------------------------------------

def new_record(info, at, reason, by, found):
    """The record of a wake-up at `at`; found: (session id, episode) of the limit that it is for."""
    session, episode = found
    reset = epoch(episode.get('resets_at'))
    tool = episode.get('tool')
    # the watchdog is not the chat: with no record of the chat, its account stays unknown
    chat = info.get('chat_account') or (account.current() if by == 'chat' else None)
    return {'at': at, 'reset': reset if reset is not None and reset <= at else at - MARGIN_S,
            'reason': reason, 'by': by, 'armed': common.now(), 'account': chat,
            'cli': tool if tool in account.PARTS else None, 'session': session,
            'sends': [], 'taken': None, 'fired': None, 'handled': []}


def logged(flow, record):
    """True when the decision log has the line of this armed record, else None."""
    return any(d.get('kind') == 'wake' and d.get('at') == record['at']
               and d.get('armed') == record['armed']
               for d in common.read_jsonl(common.flow_dir(flow) / 'decisions.jsonl')) or None


def log_armed(flow, record):
    """The decision of an armed wake-up: one line for each armed record."""
    if not logged(flow, record):
        clock = time.strftime('%Y-%m-%d %H:%M', time.localtime(record['at']))
        common.log_decision(
            common.flow_dir(flow), kind='wake',
            by='agent' if record['by'] == 'chat' else 'autopilot',
            text=f'armed the wake-up of the chat for {clock}', reason=record['reason'],
            at=record['at'], armed=record['armed'],
            op=journal.op_id('wake', None, {'at': record['at']}))
    return True


def store(flow, record):
    """Write a new record; the settled resets of the one before stay."""
    before = read(flow) or {}
    if before.get('at') and before.get('armed'):
        log_armed(flow, before)  # a run that a kill stopped can leave it with no line
    write(flow, {**record, 'handled': before.get('handled') or []})
    return True


def stored(flow, record):
    found = read(flow) or {}
    return (found.get('at'), found.get('armed')) == (record['at'], record['armed']) or None


def arm(flow, at, reason, by='chat'):
    """Arm the wake-up of a flow at `at` (epoch seconds): (record, True) when this call armed it,
    (record, False) when the record has this time already. A stopped flow arms none."""
    info = flows.require_flow(flow)
    if info.get('state') in flows.STOP_STATES:
        raise flows.FlowError(f"flow {flow} is {info['state']}: it arms no wake-up")
    with lock(flow) as ops:
        record = read(flow)
        # an open journal is a run that a kill stopped: it goes on below
        changed = not record or record.get('at') != at or (ops / 'wake.json').exists()
        if changed:
            record = commit(flow, ops, new_record(info, at, reason, by,
                                                  episode_for(episodes(flow), at)))
    if pending(record):  # a pending wake-up needs the watchdog, also on a repeat
        watchdogjob.session_start(common.flow_dir(flow))
    return record, changed


def commit(flow, ops, record):
    """The journaled write of a new record, under `lock`; the record as it is now."""
    j = journal.begin(ops, 'wake', params={'at': record['at']}, steps=STEPS,
                      reconcile=lambda old: None,  # store settles an older run
                      data={'record': record})
    fresh = j.data['record']
    j.step('record', do=lambda: store(flow, fresh), check=lambda: stored(flow, fresh))
    j.step('log', do=lambda: log_armed(flow, fresh), check=lambda: logged(flow, fresh))
    j.finish()
    return read(flow)


# the wake pass of the watchdog ------------------------------------------------------------------
# `sessions` are the sessions of the state root, each with `id`, `dir`, `meta` and `st`

def open_episodes(sessions):
    """[(session, episode)] of the open limit episodes among the sessions of one flow.

    Only the newest session of a step counts: a later one carries its work on. A session that is
    done or stopped has no open limit, and a failed one only when it handed a long limit over."""
    newest = {}
    for s in sorted(sessions, key=lambda s: guard.age_key(s.id, s.meta)):
        step = s.meta.get('step')
        newest[None if step is None else flows.step_id(step)] = s
    found = []
    for s in newest.values():
        limit, status = s.st.get('limit'), s.st.get('status')
        if isinstance(limit, dict) and status not in ('done', 'stopped') \
                and (status != 'failed' or limit.get('handled_by') == 'agent'):
            found.append((s, limit))
    return found


def disk_reset(meta, limit, t):
    """The reset time that the CLI of an episode recorded on disk, or None. No call is made."""
    tool = limit.get('tool') if limit.get('tool') in account.PARTS else meta.get('executor')
    with contextlib.suppress(Exception):  # a damaged record of another program is no answer
        answer = quotadisk.disk_step([], limit.get('account') or meta.get('account'),
                                     tool if tool in account.PARTS else 'claude', t)
        if answer and answer['status'] == 'limited':
            return epoch(answer.get('resets_at'))
    return None


def next_wake(record, sessions, t):
    """(reset, session id, episode) that the pass arms now, or None.

    Of the unsettled resets that have passed (in the last OLD_S) it takes the last one, which
    covers the others, else the first one to come. A limit that its session leaves for another
    account counts no more."""
    found = []
    for s, limit in open_episodes(sessions):
        target = chataccount.resume_account(s.dir, s.meta, chataccount.switch_data(s.dir))
        if account.leaves_limit(limit, s.meta.get('account'), target):
            continue
        reset = epoch(limit.get('resets_at'))
        if reset is None:
            reset = disk_reset(s.meta, limit, t)
        if reset is not None and t - reset <= OLD_S and not settled(record, reset, t):
            found.append((reset, s.id, limit))
    passed = [x for x in found if x[0] <= t]
    if passed:
        return max(passed, key=lambda x: x[0])
    return min(found, key=lambda x: x[0]) if found else None


def cancel_reason(info, record, finished):
    """Why a pending wake-up wakes nobody any more, or None."""
    if info.get('state') in flows.STOP_STATES:
        return f"its flow is {info['state']}"
    if finished(info):
        return 'its flow is finished'
    if account.switched(record.get('account'), info.get('chat_account')):
        return 'the account of its chat changed'
    return None


def auto_arm(flow, info, sessions, t):
    """Arm a record from the open limit episodes, unless one still waits to be sent."""
    record = read(flow)
    if sends_left(record) or not next_wake(record, sessions, t):  # no lock file for nothing
        return
    with lock(flow) as ops:
        record = read(flow)  # again: the chat can have armed one
        found = None if sends_left(record) else next_wake(record, sessions, t)
        if found:
            reset, session, limit = found
            commit(flow, ops, new_record(info, reset + MARGIN_S, 'usage limit (no wake-up of '
                                         'the chat)', 'watchdog',
                                         (session, dict(limit, resets_at=reset))))


def step(flow, info, record, finished, t):
    """What the pass does with a pending record, under `lock`: (action, reason, work) and True
    when the wake line goes out now."""
    why = cancel_reason(info, record, finished)
    clock = time.strftime('%Y-%m-%d %H:%M', time.localtime(record['at']))
    if why:
        handle(record, record.get('reset'))
        record['at'] = None
        write(flow, record)
        return (CANCELLED, f'the wake-up of {clock}: {why}', False), False
    sends = record.get('sends') or []
    if t < record['at']:
        return (WAIT, f'wake-up at {clock}', True), False
    if sends and t - sends[-1] < RESEND_S:
        return (WAIT, f'no chat took the wake-up of {clock}: line {len(sends)} sent', True), False
    log_armed(flow, record)  # a command that a kill stopped can leave it with no line
    record['sends'] = [*sends, t]  # first: after a kill the line is not sent twice
    if not sends_left(record):
        handle(record, record.get('reset'))
    write(flow, record)
    return (SENT, f'wake line {len(sends) + 1} of {RESENDS + 1} for the wake-up of {clock}',
            True), True


def send_line(flow, info):
    """Bring the wake line to the chat of a flow. Fixed text and the flow id only: the chat
    reads the line as a message of the user."""
    return deliver(info, f'autopilot: wake flow {flow} (the reset time of its usage limit '
                         f'passed): run flow wake --flow {flow} --fire, then flow next --flow '
                         f'{flow}', f'flow {flow}: its usage limit reset. Open the chat that '
                         'runs it.')[0]


def pass_flow(flow, sessions, finished, t):
    """The wake pass of one flow: (action, reason, work), or None when there is nothing."""
    info = flows.load_flow(flow)
    if info is None:
        return None
    if info.get('state') not in flows.STOP_STATES and not finished(info):
        auto_arm(flow, info, sessions, t)
    if not sends_left(read(flow)):
        return None
    with lock(flow):
        record = read(flow)  # again: a chat can have taken it
        info = flows.load_flow(flow)
        if not sends_left(record) or info is None:
            return None
        found, send = step(flow, info, record, finished, t)
    if not send:
        return found
    action, reason, work = found
    return action, f'{reason}: {send_line(flow, info)}', work


def by_flow(sessions):
    """{flow id: its sessions} of each flow that has a wake record or a limit episode."""
    grouped = {path.parent.name: []
               for path in (common.state_root() / 'flows').glob('*/wake.json')}
    grouped.update((s.meta['flow'], []) for s in sessions
                   if isinstance(s.st.get('limit'), dict) and isinstance(s.meta.get('flow'), str))
    for s in sessions:
        if s.meta.get('flow') in grouped:
            grouped[s.meta['flow']].append(s)
    return grouped


def watch_pass(t, sessions, finished):
    """One wake pass over all flows: {flow id: (action, reason, work)}."""
    out = {}
    if wake_mode() == 'off':
        return out
    for flow, mine in sorted(by_flow(list(sessions)).items()):
        try:
            found = pass_flow(flow, mine, finished, t)
        except (Exception, SystemExit) as exc:  # a damaged flow never stops the others
            found = (ERROR, f'{type(exc).__name__}: {exc}', False)
        if found:
            out[flow] = found
    return out


def has_work(t, sessions, finished, skip=()):
    """True when a wake pass has a line to send now or later; it changes nothing. skip: the flows
    whose last pass failed."""
    if wake_mode() == 'off':
        return False
    for flow, mine in by_flow(list(sessions)).items():
        with contextlib.suppress(Exception, SystemExit):  # a damaged flow is no work
            info = flows.load_flow(flow)
            if flow in skip or info is None:
                continue
            record = read(flow)
            if sends_left(record) and not cancel_reason(info, record, finished):
                return True
            if not sends_left(record) and info.get('state') not in flows.STOP_STATES \
                    and not finished(info) and next_wake(record, mine, t):
                return True
    return False
