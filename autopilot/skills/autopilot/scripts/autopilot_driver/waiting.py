"""Which workers and sessions of a flow wait for the user.

An open question alone does not prove that its sender waits: the worker may have died or moved
on. A worker waits only when it holds a live `question wait` lease (flows.lease_file: `holding`,
the command `question wait` and a time newer than the watch gap), or when its claim has a handoff
(`flow handoff`: it ended on purpose, and the driver waits for it). A session waits when it is
alive and its prompt is bound to an open question.

`flow status` and `flow next` show the result as `waiting for you`. This module imports only
common and flows (it reads the queue with flows.flow_questions, not through questions), and
flows.py does not import it: there is no import cycle.
"""
from . import common
from .common import read_json
from .flows import flow_questions, lease_file, load_flow, status, step_id, unanswered

WAIT_COMMAND = 'question wait'


def lease_waits(flow, worker):
    """True when the lease of worker shows a `question wait` that is live now."""
    lease = read_json(lease_file(flow, worker), {})
    lease = lease if isinstance(lease, dict) else {}
    return bool(lease.get('holding')) and lease.get('command') == WAIT_COMMAND \
        and common.now() - (lease.get('t') or 0) < common.WATCH_GAP_S


def held_claims(info):
    """{worker: claim} of the active claims of a flow.json that have a handoff."""
    claims = (info or {}).get('workers') or {}
    return {label: dict(claim, worker=label) for label, claim in claims.items()
            if claim.get('state') == 'active' and claim.get('handoff')}


def session_waits(q):
    """True when the session of the question q is alive and still waits on its prompt."""
    st = read_json(common.state_root() / 'sessions' / str(q['session']) / 'state.json', {})
    st = st if isinstance(st, dict) else {}
    waiting = st.get('waiting')
    return common.session_active(st) and isinstance(waiting, dict) \
        and waiting.get('id') == q.get('prompt_id')


def open_questions(flow):
    """The unanswered question records of the flow, the head first."""
    return [q for q in flow_questions(flow) if unanswered(q)]


def waiting_map(flow, open_=None):
    """(workers, sessions): who waits for the user, and for which question.

    workers maps a worker label to the id of its open question (the head first); sessions maps
    a session name to the id of its open bound question. open_ is the open questions when the
    caller has them already.
    """
    open_ = open_questions(flow) if open_ is None else open_
    workers, sessions, checked = {}, {}, {}
    handed = held_claims(load_flow(flow)) if open_ else {}
    for q in open_:
        sender = q.get('from')
        if sender not in checked:
            checked[sender] = bool(sender) and (sender in handed or lease_waits(flow, sender))
        if checked[sender]:
            workers.setdefault(sender, q['qid'])
        if q.get('session') and q['session'] not in sessions and session_waits(q):
            sessions[q['session']] = q['qid']
    return workers, sessions


def waiting_stories(info, workers):
    """{story id: question id} of the stories whose worker waits (by the step of its claim)."""
    claims, found = (info or {}).get('workers') or {}, {}
    for label, qid in workers.items():
        step = (claims.get(label) or {}).get('step')
        if step is not None:
            found.setdefault(step_id(step), qid)
    return found


def status_view(flow):
    """flows.status plus who waits for the user.

    Each active claim gets `activity`: `waiting for you: <qid>`, `handed off` (also with its
    `handoff` record) or `working`. A worker with an open question but no live `question wait`
    lease and no handoff is `working` and has `question_open`. The top-level `waiting_for_you` lists the waiting workers and sessions; a waiting session
    entry has `waiting_for_you` too.
    """
    out = status(flow)
    open_ = open_questions(flow)
    workers, sessions = waiting_map(flow, open_)
    handed = held_claims(load_flow(flow))
    asked = {}
    for q in open_:
        asked.setdefault(q.get('from'), q['qid'])
    for claim in out['claims']:
        if claim.get('state') != 'active':
            continue
        label = claim['worker']
        if label in handed:
            claim['handoff'] = handed[label]['handoff']
        if label in workers:
            claim['activity'] = f'waiting for you: {workers[label]}'
            continue
        if label in handed:
            claim['activity'] = 'handed off'
            continue
        claim['activity'] = 'working'
        if label in asked:
            claim['question_open'] = asked[label]
    for entry in out['sessions']:
        if entry['session'] in sessions:
            entry['waiting_for_you'] = sessions[entry['session']]
    out['waiting_for_you'] = (
        [{'worker': w, 'qid': qid} for w, qid in workers.items()]
        + [{'session': s, 'qid': qid} for s, qid in sessions.items()])
    return out
