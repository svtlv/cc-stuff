"""The delivery of a queue answer, kill-safe: the journal flows/<flow>/ops/answer-<qid>.json.

The journal stores the resolved answer when it begins: a run that a kill stopped is continued
by the next queue call (question answer, poll or the deadline sweep) with that stored answer,
never with a new one. The first answer wins. Its steps, each checked before it runs:

    post    a session question: the inbox message answer-<qid>.json, then answered.json
            (check: the supervisor logged the qid, or the message and answered.json are there)
    log     a flow question: the answer line of the flow log (check: a line with the qid)
    accept  a design-review question answered yes: the accepted epic revision (check: the
            approval holds the qid)
    save    the question record: answered, with its delivered record

The supervisor logs a session answer when it sends it: the answer line with the qid is the
receipt (supervisor/prompts.py).
"""
import argparse
import contextlib
from pathlib import Path

from . import common, journal
from .common import log_decision, now, read_json, read_jsonl, write_json
from .answers import build_answer, post_answer
from .flows import accept_design, FlowError, load_flow
from .watch import answer_lock, answer_pending

ANSWER_STEPS = ('post', 'log', 'accept', 'save')


def save(q):
    write_json(common.flow_dir(q['flow']) / 'questions' / f"q{q['seq']}.json", q)


def flow_log(q, **entry):
    log_decision(common.flow_dir(q['flow']), qid=q['qid'], **entry)


def find_session(ref):
    """The folder of a runner session (id or path), or None."""
    path = Path(ref)
    if path.is_dir() and (path / 'session.json').is_file():
        return path
    path = common.state_root() / 'sessions' / str(ref)
    return path if (path / 'session.json').is_file() else None


def open_prompt_of(q):
    """(session folder, open prompt) of a session question, or (None, why it is stale)."""
    sdir = find_session(q['session'])
    if sdir is None:
        return None, 'the session is gone'
    st = read_json(sdir / 'state.json', {}) or {}
    w = st.get('waiting') or {}
    if not w or w.get('id') != q['prompt_id']:
        return None, (f"the session now waits on prompt {w['id']}" if w.get('id') is not None
                      else 'the session prompt was answered, dropped or ended')
    if answer_pending(sdir, st):
        return None, 'the session prompt was answered outside the queue'
    return sdir, w


def answer_args(q, a):
    """The answer flags of build_answer for answer a to q."""
    kind = q['kind']
    return argparse.Namespace(
        choice=a['choice'] if kind in ('choice', 'question') else None, text=a['text'],
        text_file=None, action=a['action'],
        yes=kind == 'yesno' and a['choice'] == 1, no=kind == 'yesno' and a['choice'] == 2)


def stale_note(q, why):
    flow_log(q, kind='note', by='autopilot', text=f"question {q['qid']} is stale: nothing sent",
             reason=why, question=q['question'])


def mark_stale(q, why, t=None):
    q.update(state='stale', stale_reason=why, ended=now() if t is None else t)
    save(q)
    stale_note(q, why)


def new_answer(q, a, by, reason, waited, t):
    """(the answer the journal stores, None), or (None, why) when the session prompt is gone."""
    auto = {'waited_min': waited, 'recommended': True} if by == 'auto' else {}
    stored = {'qid': q['qid'], 'choice': a['choice'], 'action': a['action'], 'text': a['text'],
              'summary': a['summary'], 'by': by, 'reason': reason, 'auto': auto, 't': t}
    if q.get('session'):
        sdir, w = open_prompt_of(q)
        if sdir is None:
            return None, w
        stored['send'], sent = build_answer(w, answer_args(q, a))
        stored['sent'] = sent[:200]
    return stored, None


def settle(q, a=None, by=None, reason=None, waited=None, t=None):
    """Answer q with a through its answer journal (hold the queue lock).

    An open journal of q wins: its stored answer is delivered, not a. Without a, only an open
    journal is continued. A session prompt that is not open any more makes a new answer stale:
    nothing is sent. A journal that cannot be read raises FlowError and changes nothing.
    """
    t = now() if t is None else t
    ops = journal.ops_dir(flow=q['flow'])
    try:
        with journal.op_lock(ops, 'answer', q['qid']):
            stored = None
            if not (ops / f"answer-{q['qid']}.json").exists():
                if a is None:
                    return
                stored, why = new_answer(q, a, by, reason, waited, t)
                if stored is None:
                    mark_stale(q, why, t)
                    return
            j = journal.begin(ops, 'answer', q['qid'], params={'qid': q['qid']},
                              steps=ANSWER_STEPS, data={'answer': stored} if stored else None)
            deliver(q, j, t)
            j.finish()
    except journal.JournalError as exc:
        raise FlowError(f"the answer of {q['qid']} cannot go on: {exc}") from None


def resume_answers(flow, questions, t):
    """Continue every answer journal of the flow that a kill left open, with its stored answer.

    Returns the question ids whose journal stays open (it cannot be read): such a question is
    never marked stale and never takes its recommendation.
    """
    folder = common.flow_dir(flow) / 'ops'
    if not folder.is_dir():
        return set()
    by_qid, stuck = {q['qid']: q for q in questions}, set()
    for record in journal.open_ops(folder, 'answer'):
        name = Path(record['path']).stem
        if not name.startswith('answer-'):
            continue  # an unreadable journal of another operation
        qid = record.get('key') or name[len('answer-'):]
        if qid in by_qid:
            try:
                settle(by_qid[qid], t=t)
            except FlowError:
                stuck.add(qid)
    return stuck


def deliver(q, j, t):
    """The steps of the answer journal j of q."""
    stored = j.data['answer']
    if q.get('session'):
        posted = j.step('post', lambda: post(q, stored), check=lambda: posted_before(q, stored))
    else:
        posted = j.step('post', lambda: {'session': None})
    stale = posted.get('stale')
    if stale:
        j.step('log', lambda: stale_note(q, stale) or {'stale': True},
               check=lambda: logged(q, 'note', 'is stale'))
    elif q.get('session'):  # the supervisor logs a session answer when it sends it
        j.step('log', lambda: {'by': 'supervisor'})
    else:
        j.step('log', lambda: log_answer(q, stored), check=lambda: logged(q, 'answer'))
    review = q.get('design_review')
    if review and stored['choice'] == 1 and not stale:  # yes to the design-review question
        accepted = j.step('accept', lambda: approve(q, review, stored),
                          check=lambda: approved(q, review))
    else:
        accepted = j.step('accept', lambda: {})
    j.step('save', lambda: save_answer(q, stored, posted, accepted, t))


def post(q, stored):
    """Put the stored answer in the session inbox once, under the name answer-<qid>.json."""
    folder = find_session(q['session'])
    with answer_lock(folder) if folder else contextlib.nullcontext():
        sdir, w = open_prompt_of(q)
        if sdir is not None:
            post_answer(sdir, w, stored['send'], stored['sent'], stored['by'], stored['reason'],
                        qid=q['qid'], **stored['auto'])
            return {'session': sdir.name, 'prompt_id': w.get('id'), 'sent': stored['sent']}
    # the supervisor took the message meanwhile, or the prompt is gone
    return posted_before(q, stored, inbox=False) or {'stale': w}


def posted_before(q, stored, inbox=True):
    """The delivered record when the answer reached the session: the supervisor logged the qid
    (the receipt, or the line it writes before it sends), or the inbox message and answered.json
    are written."""
    sdir = find_session(q['session'])
    if sdir is None:
        return None
    found = {'session': sdir.name, 'prompt_id': q['prompt_id'], 'sent': stored['sent']}
    if any(d.get('qid') == q['qid'] and d.get('kind') in ('answer', 'sending')
           for d in read_jsonl(sdir / 'decisions.jsonl')):
        return found
    if inbox and (sdir / 'inbox' / f"answer-{q['qid']}.json").is_file() and (
            read_json(sdir / 'answered.json', {}) or {}).get('prompt_id') == q['prompt_id']:
        return found
    return None


def log_answer(q, stored):
    flow_log(q, kind='answer', by=stored['by'], prompt=q['kind'], question=q['question'],
             options=q.get('options') or None, answer=stored['summary'], reason=stored['reason'],
             **stored['auto'])
    return {'logged': True}


def logged(q, kind, text=None):
    """{'logged': True} when the flow log has a line of this kind with the qid of q."""
    for d in read_jsonl(common.flow_dir(q['flow']) / 'decisions.jsonl'):
        if d.get('qid') == q['qid'] and d.get('kind') == kind and (
                text is None or text in (d.get('text') or '')):
            return {'logged': True}
    return None


def approve(q, review, stored):
    try:
        return {'accepted': accept_design(q['flow'], review, stored['by'], q['qid'])}
    except (FlowError, common.LockTimeout) as exc:
        return {'error': str(exc)}


def approved(q, review):
    """The approval of review by q, when the flow holds it already."""
    accepted = (load_flow(q['flow']) or {}).get('accepted_design') or {}
    if accepted.get('qid') == q['qid'] and accepted.get('blob') == review['blob'] \
            and accepted.get('path') == review['path']:
        return {'accepted': accepted}
    return None


def save_answer(q, stored, posted, accepted, t):
    if posted.get('stale'):
        q.update(state='stale', stale_reason=posted['stale'], ended=t)
    else:
        if q.get('session'):
            q['delivered'] = {k: posted.get(k) for k in ('session', 'prompt_id', 'sent')}
        q.update(state='answered', ended=stored['t'], answer={
            **{k: stored[k] for k in ('choice', 'action', 'text', 'summary', 'by', 'reason')},
            't': stored['t'], **stored['auto']})
        if 'accepted' in accepted:
            q['accepted'] = accepted['accepted']
        elif 'error' in accepted:
            q['accept_error'] = accepted['error']
    save(q)
    return {'state': q['state']}
