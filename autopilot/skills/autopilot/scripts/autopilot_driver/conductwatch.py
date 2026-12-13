"""The watchdog pass of the conductors (Story 4): a lost conductor of a flow starts again.

The conductor (`AP flow conduct`) runs the stages of a complex or simple flow with no worker and no
chat (`driver_steps = on`). When its process dies, the record `conductor.json` keeps its step.
Each watchdog check looks at each record:

    no work      the flow is pending or quiet, a complex flow is finished, the record is `done`,
                 `stopped` or `refused`, or `driver_steps` is off for its repository. A simple flow
                 that is published but not closed still has work (`simplestory.has_work`)
    live         a live conductor holds the record or its process lock: the watchdog stays alive
    restarted    a lost conductor: the detached start `conductlaunch.start(flow, 'watchdog')`
    retry        the start failed: the next check tries again
    refused      MAX_RESTARTS starts with no progress (`conductrec.count_restart`): no more starts

A start is detached and returns at once. It is not a timed child (`watchdog.child` cuts a child at
CHILD_TIMEOUT_S, and a conductor runs for hours). It makes no commit and no fetch, pull or change
of the base: the conductor continues at the step of its record.

The keys of a check result are `conductor <flow>`: the wake passes use the flow id.

Layer: it imports `common`, `conductlaunch`, `conductrec`, `flowdone`, `flows`, `guard`, `timing`
and `wake`. Only `watchdog` imports it.
"""
import contextlib

from . import common, conductlaunch, conductrec, flowdone, flows, guard, timing
from .wake import deliver, wake_mode

KEY = 'conductor'  # the key of a conductor in a check result: `conductor <flow>`
# the actions; the watchdog has the same words for a session
SKIP, RESTARTED, RETRY, REFUSED, ERROR = 'skip', 'restarted', 'retry', 'refused', 'error'
GIVE_UP = 'the watchdog restarts the conductor no more'


def key(flow):
    return f'{KEY} {flow}'


def record_flows():
    """The flows of the state root that have a conductor record, by name, and the flows that
    `flow start` made with the launch intent (`conduct` in flow.json) but stopped before the
    record."""
    root = common.state_root() / 'flows'
    names = {path.parent.name for path in root.glob(f'*/{conductrec.RECORD}')}
    for path in root.glob('*/flow.json'):
        if path.parent.name in names:
            continue
        info = common.read_json(path)  # a damaged file (a list, a number) has no intent
        if isinstance(info, dict) and info.get('conduct') is True:
            names.add(path.parent.name)
    return sorted(names)


def work_left(flow):
    """(flow.json, record) when the conductor of the flow has work left, live or not; else
    (flow.json, None)."""
    info = flows.load_flow(flow)
    if not isinstance(info, dict):
        return None, None
    if info.get('conduct') is True and info.get('kind') in flows.KINDS \
            and (info.get('state') or 'active') == 'active' and conductrec.read(flow) is None:
        conductrec.update(flow)  # `flow start` stopped before the record: the intent is kept
    rec = conductrec.pending(flow, flowdone.flow_finished(info), info)
    if rec is None or not timing.driver_steps(info.get('repo')):
        return info, None
    return info, rec


def check_flow(flow):
    """(action, reason, work) of the conductor of one flow, after it did what it decided."""
    info, rec = work_left(flow)
    if rec is None:
        return SKIP, 'its conductor has no work', False
    if conductrec.alive(rec) or conductrec.locked(flow):  # restart_due of this record
        return SKIP, 'its conductor is live', True
    if not conductrec.count_restart(flow):
        return give_up(flow, info)
    try:
        started = conductlaunch.start(flow, guard.WATCHDOG)
    except Exception as exc:  # the next check tries again
        return RETRY, f'its conductor did not start: {type(exc).__name__}: {exc}', True
    return RESTARTED, f"its conductor started again ({started.get('method')})", True


def give_up(flow, info):
    """MAX_RESTARTS starts with no progress: one line in the flow log and one wake line."""
    rec = conductrec.read(flow) or {}
    why = (f"{rec.get('refused') or GIVE_UP}. Read "
           f'{common.flow_dir(flow) / conductlaunch.FOLDER / conductlaunch.LOG}, then run AP flow '
           f'conduct --flow {flow}')
    common.log_decision(common.flow_dir(flow), kind='recovery', by='autopilot', text=GIVE_UP,
                        reason=why)
    if wake_mode() != 'off' and common.FLOW_ID_RE.fullmatch(flow):
        # fixed text and the flow id only: the chat reads the line as a message of the user.
        # Not `flow recover`: it gives no action for a flow that its conductor owns
        line = (f'autopilot: reattach to flow {flow} (its conductor stopped): run flow next '
                f'--flow {flow}, then post the missed updates')
        deliver(info, line, line)
    return REFUSED, why, False


def watch_pass():
    """One pass over the conductor records: {`conductor <flow>`: (action, reason, work)}."""
    out = {}
    for flow in record_flows():
        try:
            out[key(flow)] = check_flow(flow)
        except (Exception, SystemExit) as exc:  # a damaged record never stops the others
            out[key(flow)] = (ERROR, f'{type(exc).__name__}: {exc}', False)
    return out


def has_work(skip=()):
    """True when a conductor has work left, live or lost: the watchdog stays alive for its flow.
    It changes nothing but the missing record of a flow with the launch intent. skip: the keys whose last check failed."""
    for flow in record_flows():
        with contextlib.suppress(Exception, SystemExit):  # a damaged record is no work
            if key(flow) not in skip and work_left(flow)[1] is not None:
                return True
    return False
