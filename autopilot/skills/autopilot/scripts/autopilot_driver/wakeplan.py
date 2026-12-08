"""The wake record of a flow: when its chat must wake after a usage limit.

`flows/<flow>/wake.json` is the one record of that time:

    at       the wake time (epoch seconds): the reset of the limit plus MARGIN_S
    reset    the reset time of the limit that the wake-up is for
    reason   why it is armed, in one line
    by       who armed it: `chat`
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

Layer: this module imports `account`, `common`, `flows`, `journal`, `quotadisk` and
`watchdogjob`.
"""
import contextlib
import time

from . import account, common, flows, journal, watchdogjob
from .quotadisk import epoch

MARGIN_S = 2 * 60  # how long after the reset the chat wakes
STEPS = ('record', 'log')  # of the journaled operation `wake`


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

def new_record(flow, info, at, reason, by):
    session, episode = episode_for(episodes(flow), at)
    reset = epoch(episode.get('resets_at'))
    tool = episode.get('tool')
    return {'at': at, 'reset': reset if reset is not None and reset <= at else at - MARGIN_S,
            'reason': reason, 'by': by, 'armed': common.now(),
            'account': info.get('chat_account') or account.current(),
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
            j = journal.begin(ops, 'wake', params={'at': at}, steps=STEPS,
                              reconcile=lambda old: None,  # store settles an older run
                              data={'record': new_record(flow, info, at, reason, by)})
            fresh = j.data['record']
            j.step('record', do=lambda: store(flow, fresh), check=lambda: stored(flow, fresh))
            j.step('log', do=lambda: log_armed(flow, fresh), check=lambda: logged(flow, fresh))
            j.finish()
            record = read(flow)
    if pending(record):  # a pending wake-up needs the watchdog, also on a repeat
        watchdogjob.session_start(common.flow_dir(flow))
    return record, changed
