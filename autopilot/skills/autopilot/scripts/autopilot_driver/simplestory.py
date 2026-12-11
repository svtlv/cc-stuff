"""The virtual story of a SIMPLE flow (Story 15): one story, no epic.

With `driver_steps = on` the conductor (`AP flow conduct`) runs a SIMPLE flow too. It keeps the
flow as one story with the fixed id `SIMPLE_ID` in the `stories` of `conductor.json`. The `steps`
of `flow.json` stay empty: a path that reads them handles this id.

`has_work` is the rule of the conductor record (`conductrec`) for a flow that can have work:

    complex    active, and not finished (`flowdone.flow_finished`)
    simple     active, also with a `publish` in flow.json. `flow_finished` is true then, but a kill
               between that record and the close of the flow leaves the state `active`. So the
               watchdog still restarts the conductor, which closes the flow

Layer: it imports only `flows` and `timing`. `conductrec`, `conductor` and `flowcmd` import it, so
it imports none of them.
"""
from . import flows, timing

SIMPLE_ID = 'simple'  # the story id of a SIMPLE flow in conductor.json
# what the driver runs in a flow of each kind: the reason in a note of the flow log
DRIVER_RUNS = {
    'simple': 'driver_steps = on: the driver runs the plan, the run and the publish of the simple '
              'flow',
    'complex': 'driver_steps = on: the driver runs the design stage and the stories of the complex '
               'flow'}


def is_simple(info):
    """True for the flow.json of a SIMPLE flow."""
    return isinstance(info, dict) and info.get('kind') == 'simple'


def has_work(info, finished):
    """True when the flow of this flow.json can have work for a conductor.

    finished: `flowdone.flow_finished` of the flow. It counts only for a complex flow (see above).
    """
    if not isinstance(info, dict) or info.get('kind') not in flows.KINDS \
            or info.get('state') in flows.QUIET_STATES:
        return False
    return is_simple(info) or not finished


def idle_reason(info):
    """Why a flow needs no conductor by its kind, its state or the key, or None. It reads the key
    of the current folder: the conductor is in the repository of the flow then."""
    if info is None:
        return 'unknown flow'
    if info.get('kind') not in flows.KINDS:
        return f"the flow is {info.get('kind')}, not {' or '.join(flows.KINDS)}"
    if info.get('state') in flows.QUIET_STATES:
        return f"the flow is {info['state']}"
    return None if timing.driver_steps() else 'driver_steps is off'
