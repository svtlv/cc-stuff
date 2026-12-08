"""`AP flow wake`: record the time at which the chat of a limited flow must wake (`--at`), and
fire that wake-up (`--fire`).

A fire does these steps:

1. Account check: the first step of `flow next` (the chat takes charge, the stored switch runs).
2. Quota probe, with the tool and the session of the wake record.
3. Still limited: move the wake-up to the new reset. Else (also with no answer of the probe):
   settle the record and print the `flow recover` plan.

A fire of a record that has fired writes nothing and prints the plan again, so a kill before the
output loses no plan.

Layer: only `waitcli` imports it. It imports `acctswitch`, `common`, `flows`, `flowtext`,
`flowwatch`, `quota`, `recover`, `recovertext`, `wake` and `wakeplan`.
"""
from datetime import datetime

from . import acctswitch, common, flows, flowwatch, quota, recover, wakeplan
from .flowtext import ASK_LONG
from .recovertext import recover_text
from .wake import host_session_id, own_agent, own_tab
from .wakeplan import local_iso

# the plausible range of --at: so a clock such as 1530 or a value in milliseconds is refused
MIN_AT = 1_000_000_000
MAX_AHEAD_S = 366 * 86400
REASON = 'usage limit'


def parse_time(text):
    """The epoch seconds of --at, or None for a bad text. It takes epoch seconds or ISO text; a
    time with no zone is local time."""
    text = (text or '').strip()
    try:
        value = float(text)
    except ValueError:
        if text.endswith(('Z', 'z')):  # Python 3.9 reads no `Z`
            text = text[:-1] + '+00:00'
        try:
            value = datetime.fromisoformat(text).timestamp()
        except (ValueError, OverflowError, OSError):
            return None
    return int(value) if MIN_AT <= value <= common.now() + MAX_AHEAD_S else None


def arm(flow, at, reason=None):
    """The output of `flow wake --at`."""
    when = parse_time(at)
    if when is None:
        raise flows.FlowError(f'--at: bad time {at!r}: give epoch seconds, or ISO text such as '
                              '2026-12-08T15:02:00+01:00')
    record, changed = wakeplan.arm(flow, when, ' '.join((reason or '').split()) or REASON)
    return {'flow': flow, 'changed': changed, 'pending': wakeplan.pending(record),
            'at': record['at'], 'at_iso': local_iso(record['at']), 'reset': record['reset'],
            'reason': record['reason'], 'cli': record['cli'], 'session': record['session']}


# the fire -------------------------------------------------------------------------------------

def nothing_to_fire(info, record):
    """Why a fire writes nothing and only prints the plan, or None."""
    if info.get('state') in flows.STOP_STATES:
        return f"the flow is {info['state']}"
    if not record:
        return 'no wake-up is armed'
    if record.get('fired'):
        return f"it fired at {local_iso(record['fired'])}"
    if not wakeplan.can_fire(record):
        return 'it was cancelled'
    return None


def check_account(flow):
    """The account check of a fire. True when the account of the chat changed."""
    def switch_id():
        return ((flows.load_flow(flow) or {}).get('account_switch') or {}).get('id')

    before = switch_id()
    with flowwatch.watch_lock(common.flow_dir(flow)):
        flowwatch.take_over(flow, host_session_id(), own_tab(), own_agent())
    acctswitch.switch(flow)
    return switch_id() != before


def still_limited(flow, record, answer):
    """Move the wake-up of a fire that found the quota limited: the values of the output, or None
    when another command changed the record in the meantime."""
    t, reset = common.now(), answer.get('resets_at')
    if reset and reset <= t:  # a past reset in the text of the call is no reset time
        reset = None
    if reset:
        at, reason = int(reset) + wakeplan.MARGIN_S, 'usage limit (still limited at the wake-up)'
    elif wakeplan.pending(record) and record['at'] > t:  # no reset time: the armed time stays
        at, reason = record['at'], record['reason']
    else:
        at, reason = int(t) + wakeplan.RETRY_S, 'usage limit (no reset time)'
    found = (record.get('session'), {'tool': record.get('cli'), 'resets_at': reset})
    current, _ = wakeplan.put_off(flow, record['armed'], at, found, reason)
    if not wakeplan.can_fire(current):
        return None
    return {'tool': answer.get('cli'), 'at_iso': local_iso(current['at']),
            'reset_iso': local_iso(reset) if reset else None,
            'long': bool(reset) and reset - t > wakeplan.LONG_S}


def fire(flow):
    """The result of `flow wake --fire`."""
    info, record = flows.require_flow(flow), wakeplan.read(flow)
    out = {'flow': flow, 'fired': False, 'why': nothing_to_fire(info, record), 'quota': None,
           'limited': None, 'account_changed': False, 'recover': None}
    if not out['why']:
        out['account_changed'] = check_account(flow)
        # with the values of the record: with none, the probe reads other tools and other flows
        answer = quota.probe(record.get('cli'), record.get('session'))
        out['quota'] = {k: answer.get(k)
                        for k in ('status', 'cli', 'resets_at', 'source', 'error')}
        if answer['status'] == 'limited':
            out['limited'] = still_limited(flow, record, answer)
        else:
            result = 'the quota is free' if answer['status'] == 'free' \
                else 'the quota probe gave no answer'
            out['fired'] = bool(wakeplan.fire(flow, record['armed'], result))
        if not out['fired'] and not out['limited']:
            out['why'] = 'another command changed the wake-up'
    if not out['limited']:
        out['recover'] = recover.plan(flow)
    return out


def fire_text(out):
    """The result of a fire as short plain text."""
    ap, flow, limit, answer = 'AP', out['flow'], out['limited'], out['quota'] or {}
    lines = []
    if out['account_changed']:
        lines.append('ACCOUNT CHANGED: the old reset time does not count · '
                     f'{ap} flow next --flow {flow} shows what moved')
    if limit:
        reset = f"resets at {limit['reset_iso']}" if limit['reset_iso'] else 'reset time unknown'
        lines.append(f"flow {flow} · still limited ({limit['tool']}): {reset} · wake-up at "
                     f"{limit['at_iso']}")
        if limit['long']:
            lines.append(f'LONG LIMIT: {ASK_LONG}')
        lines.append(f"next: set the wake tool of your host for {limit['at_iso']}, then run "
                     f'{ap} flow next --flow {flow}')
        return '\n'.join(lines)
    if not out['fired']:
        head = f"no wake-up fired: {out['why']}"
    elif answer['status'] == 'free':
        head = f"the wake-up fired · the quota is free ({answer['source']})"
    else:
        head = f"the wake-up fired · no quota answer ({answer['error']}), so continue"
    return '\n'.join([*lines, f'flow {flow} · {head}', recover_text(out['recover']),
                      f'next: do each item, then run {ap} flow next --flow {flow}'])


def cmd_flow_wake(args):
    if not args.fire:
        flows.run_flow_command(arm, args.flow, args.at, args.reason)
        return
    try:
        out = fire(args.flow)
    except (flows.FlowError, common.LockTimeout) as exc:
        common.die(str(exc))
    if args.json:
        common.emit(out)
    else:
        print(fire_text(out))
