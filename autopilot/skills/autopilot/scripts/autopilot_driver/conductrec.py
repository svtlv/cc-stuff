"""The conductor record of a flow (Story 4): `<flow folder>/conductor.json`.

The conductor (`AP flow conduct`) runs the design stage of a complex flow with no worker and no
chat. The record keeps each step that it did, so a conductor that starts again continues at the
same step and asks no answered prompt again:

    pid, token      the conductor process and its start token (a pid used again is not it)
    state           running | waiting | done | stopped (done and stopped: nothing restarts it)
    stage, step     where the conductor is (`design`, `design-review`) and its last step
    design_session  the design session of the flow that the conductor reads
    superseded      the design sessions that `Start the design again` replaced
    handled         prompt key: the decision ref or the question id of that prompt
    check, explain  the `design check` verdict and the path of `epic-explain.md`
    review_qid      the design-review question
    ask             the open driver question of the conductor: {qid, why, session}
    stop_reason     why the stop path ran (state `stopped`)
    updated         the time of the last write

The record is in the state mirror (`mirror.MIRRORED`). Each change reads it again under its own
lock and writes it with `write_json`.

Layer: it imports only `common` and `flows`. The caller gives the test of a finished flow
(`flowdone.flow_finished`) to `restart_due`, so this module stays below `flowdone`.
"""
import contextlib

from . import common, flows
from .common import now, read_json, write_json

RECORD = 'conductor.json'
LOCK = 'conductor-record.lock'  # the lock of a record change (`conductor.lock` is the process)
STATES = ('running', 'waiting', 'done', 'stopped')
FINAL = ('done', 'stopped')  # a record that no restart continues
DEFAULTS = {'pid': None, 'token': None, 'state': 'running', 'stage': None, 'step': None,
            'design_session': None, 'superseded': [], 'handled': {}, 'check': None,
            'explain': None, 'review_qid': None, 'ask': None, 'stop_reason': None,
            'updated': None}


def path(flow):
    return common.flow_dir(flow) / RECORD


def _filled(data):
    """data with each missing field at its default (a new list or map for each record)."""
    rec = {key: (list(value) if isinstance(value, list) else dict(value)
                 if isinstance(value, dict) else value) for key, value in DEFAULTS.items()}
    rec.update(data)
    return rec


def _folder(flow):
    """The folder of a known flow; a lost state folder comes back from the mirror first."""
    folder = common.flow_dir(flow)
    if not (folder / 'flow.json').is_file():
        common.on_missing(folder)
    return folder


def read(flow):
    """The record of the flow with each field, or None when the flow has no conductor record."""
    data = read_json(_folder(flow) / RECORD)
    return _filled(data) if isinstance(data, dict) else None


@contextlib.contextmanager
def edit(flow):
    """The record (a new one when it has none) for a change under its lock. It is written with
    `write_json` when the block ends with no error. FlowError: the flow is unknown."""
    folder = _folder(flow)
    if not (folder / 'flow.json').is_file():  # no lock file in the folder of an unknown flow
        raise flows.FlowError(f'unknown flow {flow}: it has no flow.json')
    with common.file_lock(folder / LOCK):
        data = read_json(folder / RECORD)
        rec = _filled(data if isinstance(data, dict) else {})
        yield rec
        if rec.get('state') not in STATES:
            raise ValueError(f"bad conductor state {rec.get('state')!r}: use {', '.join(STATES)}")
        rec['updated'] = now()
        write_json(folder / RECORD, rec)


def update(flow, **fields):
    """Set fields in the record of the flow; returns a copy of the record."""
    with edit(flow) as rec:
        rec.update(fields)
    return dict(rec)


def alive(rec):
    """True while the conductor of the record lives: its pid lives and has the same start token."""
    pid = (rec or {}).get('pid')
    return bool(pid) and not common.owner_gone(pid, rec.get('token'))


def restart_due(flow, finished, info=None):
    """True when the conductor of the flow must start again: an active complex flow that is not
    quiet and not finished, a record that is not `done` or `stopped`, and a dead conductor.

    finished: `flowdone.flow_finished` of the flow; info: its flow.json, when the caller has it.
    """
    if finished:
        return False
    info = info if info is not None else flows.load_flow(flow)
    if not isinstance(info, dict) or info.get('kind') != 'complex' \
            or info.get('state') in flows.QUIET_STATES:
        return False
    rec = read(flow)
    return rec is not None and rec.get('state') not in FINAL and not alive(rec)
