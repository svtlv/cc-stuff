"""`AP flow wake`: record the time at which the chat of a limited flow must wake (`--at`).

Layer: only `waitcli` imports it. It imports `common`, `flows` and `wakeplan`.
"""
from datetime import datetime

from . import common, flows, wakeplan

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


def local_iso(at):
    """`at` as local ISO text with its zone, for the wake tool of the host."""
    return datetime.fromtimestamp(at).astimezone().isoformat(timespec='seconds')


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


def cmd_flow_wake(args):
    flows.run_flow_command(arm, args.flow, args.at, args.reason)
