"""The wake-up of an idle flow: work is left in it, but nothing works on it and no chat watches it.

A chat can end because the network is off, its API fails or its window closes. With no live session,
nothing in the flow sees that. The watchdog does: `watch_pass` runs in each check, with no model
call.

    busy    a chat watches the flow, a session of it runs, a question waits for the user, a
            wake-up for a usage limit waits, or the user stopped the run of a simple flow. The
            10 minutes start again
    idle    after 10 minutes of awake time, with the network on, the chat gets one line. It gets
            RESENDS more, RESEND_S apart, until a chat watches the flow

The awake time is the sum of the normal gaps between two checks. A long gap is a sleep of the
machine: the 10 minutes start again. The record is `flows/<flow>/idle.json`:

    watch    the last watch before the record: a new watch makes it void
    checked  the last check that found the flow idle, or null
    awake    the awake seconds since the first such check
    sends    the times of the lines

A lingering supervisor sends lines for an ended run too. `flows/<flow>/woke.json` is the one mark of
the last line of both: `t`, and `session` (of a supervisor) or `by: idle`. An idle line comes
AFTER_SUPERVISOR_S after a line of a supervisor. After it, the supervisors send none for an ended
run until a chat watches the flow (`in_charge`).

`has_work` keeps the watchdog alive, with no change: also while the flow is busy, until its last
line.

Layer: above `wakeplan`, below `watchdog`, which gives it the sessions.
"""
import contextlib

from . import common, flows, guard, netwait, wakeplan
from .flowdone import flow_finished
from .quotadisk import epoch
from .wake import deliver, wake_mode

IDLE_S = 10 * 60  # the awake time with nobody there, before the first line
LONG_GAP_S = 5 * 60  # a longer time between two checks: the machine slept
RESEND_S, RESENDS = wakeplan.RESEND_S, wakeplan.RESENDS  # the lines after the first one
OLD_S = 24 * 3600  # a flow with no activity for longer was left: no line
AFTER_SUPERVISOR_S = 5 * 60  # the chat can still come after the line of a supervisor
IDLE = 'idle'  # `by` in the mark
SKIP = 'skip'  # with WAIT, SENT and ERROR of wakeplan: the actions, for the watchdog log


# --- the flow

def newest(*values):
    """The largest of the values that are a time, or 0."""
    return max((value for value in values if epoch(value)), default=0)


def last_watch(flow):
    """When the last `flow next` of a flow started or ended, or 0."""
    lease = common.read_json(common.flow_dir(flow) / 'watcher.json', {}) or {}
    return newest(lease.get('started'), lease.get('ended'))


def last_start(info, sessions):
    """The time of the newest claim or session start of a flow, or 0."""
    claims = (info.get('workers') or {}).values()
    return newest(*(c.get(key) for c in claims for key in ('claimed', 'renewed')),
                  *(s.meta.get('created') for s in sessions),
                  *(s.st.get('started') for s in sessions))


def last_activity(flow, info, sessions):
    """When somebody did something in a flow, as far as its files tell, or 0."""
    claims = (info.get('workers') or {}).values()
    return newest(info.get('created'), last_start(info, sessions), last_watch(flow),
                  *(c.get('ended') for c in claims),
                  *(guard.write_time(s.dir, s.st) for s in sessions))


def work_left(info, sessions):
    """True for an active flow that is not finished, and with no final report of all its work: a
    claim or a session start after the report is new work."""
    if (info.get('state') or 'active') != 'active' or flow_finished(info):
        return False
    reported = epoch(info.get('reported'))
    return reported is None or last_start(info, sessions) >= reported


def wanted(flow, info, sessions, t):
    """True for a flow that gets idle lines."""
    return work_left(info, sessions) and t - last_activity(flow, info, sessions) <= OLD_S


def newest_session(sessions):
    return max(sessions, key=lambda s: guard.age_key(s.id, s.meta), default=None)


def paused(info, sessions):
    """True for a simple flow whose newest session the user stopped, with no claim and no handoff
    after that: it waits for the user. The other stories of an epic go on."""
    last = newest_session(sessions)
    if info.get('kind') != 'simple' or last is None or last.st.get('status') != 'stopped':
        return False
    handoffs = [c.get('handoff') or {} for c in (info.get('workers') or {}).values()]
    return newest(last_start(info, sessions), *(h.get('t') for h in handoffs)) \
        <= newest(last.st.get('ended'))


def busy(flow, info, sessions):
    """Why the flow needs no idle line now, or None."""
    if flows.watcher_state(flow)['watched']:
        return 'a chat watches it'
    if any(common.session_active(s.st) for s in sessions):
        return 'a session of it runs'
    if flows.queue_summary(flow)['open']:
        return 'a question waits for the user'
    if wakeplan.sends_left(wakeplan.read(flow)):  # not `pending`: that is true after the last line
        return 'its limit wake-up waits'
    if paused(info, sessions):
        return 'the user stopped its run'
    return None


# --- the records

def read(flow):
    """The idle record of a flow since its last watch."""
    watch = last_watch(flow)
    record = common.read_json(common.flow_dir(flow) / 'idle.json')
    if isinstance(record, dict) and record.get('watch') == watch:
        return record
    return {'watch': watch, 'checked': None, 'awake': 0, 'sends': []}


def write(flow, record):
    common.write_json(common.flow_dir(flow) / 'idle.json', record)


def spent(record):
    """True after the last line."""
    return len(record['sends']) > RESENDS


def count(record, t):
    """Add the time since the last check to the awake time, or start it again."""
    gap = t - record['checked'] if record['checked'] else None
    normal = gap is not None and 0 <= gap <= LONG_GAP_S
    record.update(checked=t, awake=record['awake'] + gap if normal else 0)


def mark_file(flow):
    return common.flow_dir(flow) / 'woke.json'


def read_mark(flow):
    """The mark of the last line that a supervisor or the idle wake-up sent for a flow."""
    mark = common.read_json(mark_file(flow))
    return mark if isinstance(mark, dict) else {}


def in_charge(flow, started):
    """True when the idle lines, and no supervisor, wake the chat for an ended run of a flow: the
    last line was an idle one, and no chat watched the flow since. started: the start of the run.
    The idle lines of an earlier time know nothing of a later run."""
    mark = read_mark(flow)
    return mark.get('by') == IDLE and (mark.get('t') or 0) > newest(last_watch(flow), started)


# --- the pass of the watchdog
# `sessions` are the sessions of the state root, each with `id`, `dir`, `meta` and `st`

def online(sessions):
    """True when the network to the API of the newest session is on; with no session, to the API
    of Claude or of Codex."""
    last = newest_session(sessions)
    tool = last.meta.get('executor') if last else None
    tools = [tool] if tool in netwait.API_URLS else netwait.API_URLS
    return any(netwait.online(netwait.api_url(name)) for name in tools)


def hold(flow, record, sessions, t):
    """Why an idle flow gets no line now, or None."""
    sends, mark = record['sends'], read_mark(flow)
    if record['awake'] < IDLE_S:
        return f'for less than {IDLE_S // 60} min'
    if sends and t - sends[-1] < RESEND_S:
        return f'line {len(sends)} sent'
    if mark.get('by') != IDLE and t - (mark.get('t') or 0) < AFTER_SUPERVISOR_S:
        return 'a supervisor sent a line'
    return None if online(sessions) else 'the network is off'


def send_line(flow, info):
    """Bring the idle line to the chat of a flow. Fixed text and the flow id only: the chat reads
    the line as a message of the user."""
    return deliver(info, f'autopilot: reattach to flow {flow} (no chat watches it): run flow recover '
                         f'--flow {flow}, then flow next --flow {flow}',
                   f'flow {flow}: no chat watches it, and work is left. Open the chat that runs '
                   'it.')[0]


def pass_flow(flow, sessions, t):
    """The pass of one flow: (action, reason, work), or None for a flow that gets no line."""
    info = flows.load_flow(flow)
    if info is None or not wanted(flow, info, sessions, t):
        return None
    record = read(flow)
    if spent(record):
        return None
    why = busy(flow, info, sessions)
    if why:
        if record['checked']:
            write(flow, dict(record, checked=None, awake=0))
        return SKIP, why, True
    count(record, t)
    why = hold(flow, record, sessions, t)
    if why:
        write(flow, record)
        return wakeplan.WAIT, f'no chat watches it: {why}', True
    record['sends'] = [*record['sends'], t]
    write(flow, record)  # first: after a kill the line is not sent twice
    common.write_json(mark_file(flow), {'t': t, 'by': IDLE})
    return (wakeplan.SENT, f"idle line {len(record['sends'])} of {RESENDS + 1}: "
                           f'{send_line(flow, info)}', True)


def by_flow(sessions):
    """{flow id: its sessions} of each flow of the state root."""
    grouped = {path.parent.name: []
               for path in (common.state_root() / 'flows').glob('*/flow.json')}
    for s in sessions:
        flow = s.meta.get('flow')
        if isinstance(flow, str) and flow in grouped:
            grouped[flow].append(s)
    return grouped


def watch_pass(t, sessions):
    """One pass over all flows: {flow id: (action, reason, work)}."""
    out = {}
    if wake_mode() == 'off':
        return out
    for flow, mine in sorted(by_flow(sessions).items()):
        try:
            found = pass_flow(flow, mine, t)
        except (Exception, SystemExit) as exc:  # a damaged flow never stops the others
            found = (wakeplan.ERROR, f'{type(exc).__name__}: {exc}', False)
        if found:
            out[flow] = found
    return out


def has_work(t, sessions, skip=()):
    """True when a flow can get an idle line now or later; it changes nothing. skip: the flows whose
    last pass failed."""
    if wake_mode() == 'off':
        return False
    for flow, mine in by_flow(sessions).items():
        with contextlib.suppress(Exception, SystemExit):  # a damaged flow is no work
            info = flows.load_flow(flow)
            if flow not in skip and info and wanted(flow, info, mine, t) \
                    and not spent(read(flow)):
                return True
    return False
