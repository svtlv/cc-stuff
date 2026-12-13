"""`flow handoff`: a worker ends, and the driver waits in its place.

The record is `handoff` on the claim of the worker in flow.json:

    {session, seen: {session, seq}  or  question  or  ci, checks,
     next, stage, step, branch, folder, t}

A wait that is over already gets no record, and the worker goes on.

While a claim has one, its worker is not lapsed (`flows.lapsed_workers`) and no line asks for a
worker of its sessions. A new claim of the part ends it. `due` says when the chat needs a
worker again. The claim `driver` of the conductor (`conductrec.LABEL`) has no handoff: the
watchdog starts a lost conductor again, so no chat worker takes its place. It only reads:

    session    the newest session of its resume chain ended, is lost, did not start, printed
               no output (an event after `seen`) or asks a prompt that no queue question holds.
               A lost one counts only when no resume and no account switch explains the loss.
    question   it is not open any more. A question of a session prompt gets no handoff of its
               own: the queue sends that answer to the runner, so its worker hands off the session.
    ci         the checks of the pull request have a result (ciwait). `flow next` looks them
               up (`poll_checks`) and keeps the result in `checks`.

Layer: above `acctswitch`, below `flowwatch`.
"""
import contextlib
import os
from pathlib import Path

from . import acctswitch, ciwait, common, conductrec, guard, netwait, sessions
from .acctswitch import session_folder
from .common import one_line, read_json
from .flows import (
    DONE, FlowError, edit_flow, flow_questions, load_flow, renew_lease, require_flow, run_flow_command,
    step_id, story_label)
from .waiting import held_claims
from .watch import answer_pending, claimed, events_since

ENDED_FLOW = ('stopped', DONE)  # a flow in which the driver waits for nothing
NEXT_MAX = 500  # the --next text is a short note for the brief, not a document


def flow_metas(flow):
    """{session id: its session.json} of the sessions of a flow."""
    return {sid: meta for sid, meta in guard.session_metas().items() if meta.get('flow') == flow}


def step_ended(step):
    """True for a story with no work for a worker: merged, failed, or blocked with no merge
    conflicts."""
    state = step.get('state') or 'queued'
    return state in ('done', 'failed') or state == 'blocked' and not step.get('conflicts')


# --- when the chat needs a worker again

def due(flow, record, metas):
    """Why the handoff `record` needs a worker now, or None while the driver waits.

    metas: {id: session.json} of the sessions of the flow.
    """
    if record.get('question'):
        return question_due(flow, record['question'])
    if record.get('ci'):
        return ciwait.why(record)
    return session_due(flow, record, metas)


def question_due(flow, qid):
    q = next((q for q in flow_questions(flow) if q.get('qid') == qid), None)
    if q is None:
        return f'question {qid} is gone'
    answer = q.get('answer') or q.get('kept_answer')
    if q.get('state') == 'open' and not answer:
        return None
    if answer:
        return f"{qid} is answered by {answer.get('by')}: {one_line(answer.get('summary'))}"
    return f"question {qid} is {q.get('state')}"


def session_due(flow, record, metas):
    if record['session'] not in metas:
        return f"session {record['session']} is gone"
    sid = guard.newest(record['session'], metas)
    meta, sdir = metas[sid], session_folder(sid)
    st = read_json(sdir / 'state.json', {}) or {}
    if st.get('status') in sessions.ENDED:
        return f"session {sid} is {st['status']}"
    if not st.get('pid'):  # its supervisor registers soon
        if common.now() - (meta.get('created') or 0) < sessions.REGISTER_WAIT_S:
            return None
        return f'session {sid} did not start'
    if resuming(sid, meta):
        return None
    if sessions.session_lost(st):
        return None if acctswitch.explains_loss(flow, sdir) else f'session {sid} is lost'
    waiting = st.get('waiting')
    if waiting and not answer_pending(sdir, st) and not held(flow, sdir, meta, waiting):
        return f"session {sid} asks prompt {waiting.get('id')}, and no question holds it"
    seen = record.get('seen') or {}
    since = (seen.get('seq') or 0) if seen.get('session') == sid else 0
    stalls = [e for e in events_since(sdir, st, since) if e.get('kind') == 'stalled']
    if stalls:
        return f"session {sid} is stalled: no output for {stalls[-1].get('minutes')} min"
    return None


def resuming(sid, meta):
    """True while a resume that made sid, or one of sid, runs now: its questions move then."""
    return any(acctswitch.lock_held(session_folder(name) / 'ops' / 'resume.lock')
               for name in (sid, meta.get('restore_from')) if name)


def held(flow, sdir, meta, waiting):
    """True when a queue question holds the prompt of a session: it claims it (`claimed`), or it
    moved here with a resume and waits for the runner to ask again."""
    return claimed(sdir, meta, waiting) or any(
        q.get('state') == 'open' and q.get('session') == sdir.name and not q.get('prompt_id')
        for q in flow_questions(flow))


def needed(flow, info, metas):
    """The handoffs that need a worker now: [{worker, stage, step, story, why, mark}].

    mark names this one need: the same mark is no news a second time. A story with no work left
    needs no worker.
    """
    out, steps = [], info.get('steps') or {}
    if info.get('state') in ENDED_FLOW:
        return out
    for label, claim in held_claims(info).items():
        step = step_id(claim.get('step'))
        if label == conductrec.LABEL or step_ended(steps.get(step) or {}):
            continue
        why = due(flow, claim['handoff'], metas)
        if why:
            out.append({'worker': label, 'stage': claim.get('stage'), 'step': step,
                        'story': story_label(info, step), 'why': why,
                        'mark': f"{claim['handoff'].get('t')} {why}"})
    return out


def poll_checks(flow):
    """Look up the checks of each CI handoff whose next lookup is due; `flow next` calls it at
    each poll.

    The lookup runs outside the flow lock. Its result goes only to the handoff that asked for
    it: a claim that came meanwhile ended that one. After a failed lookup, the network check to the
    host of the request tells whether it counts as an error.
    """
    info = load_flow(flow) or {}
    if info.get('state') in ENDED_FLOW:
        return
    repo, steps = info.get('repo'), info.get('steps') or {}
    for label, claim in held_claims(info).items():
        asked = claim['handoff']
        if not asked.get('ci') or step_ended(steps.get(step_id(claim.get('step'))) or {}) \
                or not ciwait.poll_due(asked, common.now()):
            continue
        seen = ciwait.look_up(asked['ci'], repo if repo and os.path.isdir(repo) else None)
        network = seen is not None or netwait.online(asked['ci'])
        with contextlib.suppress(FlowError, common.LockTimeout):  # the next poll asks again
            with edit_flow(flow) as fresh:
                mine = (fresh.get('workers') or {}).get(label) or {}
                record = mine.get('handoff') or {}
                if mine.get('state') == 'active' \
                        and (record.get('ci'), record.get('t')) == (asked['ci'], asked['t']):
                    record['checks'] = ciwait.advance(record, seen, common.now(), network)


def driver_waits(info, metas):
    """The sessions whose wait the driver took over: no line asks for a worker of them.

    They are the resume chain of each session of a handoff, and each session that a worker with a
    handoff watched last.
    """
    claims = held_claims(info)
    if not claims:
        return set()
    out = set()
    for claim in claims.values():
        sid = claim['handoff'].get('session')
        if sid in metas:
            out |= guard.chain(sid, metas)
    return out | {sid for sid in metas
                  if (read_json(session_folder(sid) / 'worker.json', {}) or {}).get('worker')
                  in claims}


# --- the record

def record(flow, worker, text, session=None, question=None, ci=None):
    """`flow handoff`: store on the claim of worker what it waits for and what comes next."""
    info = require_flow(flow)
    if info.get('state') in ENDED_FLOW:
        raise FlowError(f"flow {flow} is {info['state']}: release the claim, there is nothing to "
                        'wait for')
    worker = (worker or '').strip()
    if worker == conductrec.LABEL:
        raise FlowError(f'the claim {worker} belongs to the conductor (AP flow conduct): it makes '
                        'no handoff')
    claim = active_claim(info, flow, worker)
    text = one_line(text)[:NEXT_MAX]
    if not text:
        raise FlowError('--next is empty: say in one line what the next worker does')
    step = step_id(claim.get('step'))
    if session:
        what, folder = session_target(flow, info, session, step, worker)
    elif ci is not None:
        what, folder = ci_target(info, ci, step)
    else:
        what, folder = question_target(flow, info, question, step)
    branch = guard.current_branch(folder) if folder and os.path.isdir(folder) else None
    new = {**what, 'next': text, 'stage': claim.get('stage'), 'step': step,
           'branch': branch or None, 'folder': str(folder) if folder else None, 't': common.now()}
    # a wait that is over already gets no record: `flow next` would ask for a second worker while
    # this one goes on
    over = due(flow, new, flow_metas(flow))
    with edit_flow(flow) as fresh:
        mine = active_claim(fresh, flow, worker)
        if over:
            mine.pop('handoff', None)
        else:
            mine['handoff'] = new
    renew_lease(flow, worker, 'flow handoff')
    return {'flow': flow, 'worker': worker, 'handoff': None if over else new, 'due': over,
            'then': 'do not end: the wait is over already, so go on' if over else
            'end this worker now: the driver waits, and flow next asks for a new worker'}


def active_claim(info, flow, worker):
    claim = (info.get('workers') or {}).get(worker)
    if not claim or claim.get('state') != 'active':
        raise FlowError(f'worker {worker} has no active claim in flow {flow}: run flow claim first')
    return claim


def session_target(flow, info, sid, step, worker):
    """(the record fields of a session handoff, the folder of its work)."""
    metas = flow_metas(flow)
    if sid not in metas:
        raise FlowError(f'flow {flow} has no session {sid}')
    of = step_id(metas[sid].get('step'))
    if of != step:
        raise FlowError(f"session {sid} belongs to {story_label(info, of) or 'the flow'}, but "
                        f"the claim of {worker} to {story_label(info, step) or 'the flow'}")
    newest = guard.newest(sid, metas)
    st = read_json(session_folder(newest) / 'state.json', {}) or {}
    return ({'session': sid, 'seen': {'session': newest, 'seq': st.get('seq') or 0}},
            guard.run_folder(metas[newest]))


def question_target(flow, info, qid, step):
    """(the record fields of a question handoff, the folder of its work)."""
    q = next((q for q in flow_questions(flow) if q.get('qid') == qid), None)
    if q is None:
        raise FlowError(f'flow {flow} has no question {qid}')
    if q.get('session'):
        raise FlowError(f"question {qid} holds a prompt of session {q['session']}, and the queue "
                        f"sends its answer to the runner: use --session {q['session']}")
    return {'question': qid}, work_folder(info, step)


def ci_target(info, url, step):
    """(the record fields of a CI handoff, the folder of its work)."""
    folder = work_folder(info, step)
    problem = ciwait.problem(url.strip(), folder)
    if problem:
        raise FlowError(problem)
    return {'ci': url.strip()}, folder


def work_folder(info, step):
    """The worktree of the story of step, else a checkout of the flow."""
    story = (info.get('steps') or {}).get(step) or {}
    return story.get('worktree') or checkout_of(info)


def checkout_of(info):
    """The checkout of this command when it is one of the repository of the flow, else the
    folder of the flow."""
    here = common.git_root()
    mine = here and info.get('git_dir') and common.git_common_dir(here) == Path(info['git_dir'])
    return here if mine else info.get('repo')


def cmd_flow_handoff(args):
    run_flow_command(record, args.flow, args.worker, args.next, args.session, args.question,
                     args.ci)
