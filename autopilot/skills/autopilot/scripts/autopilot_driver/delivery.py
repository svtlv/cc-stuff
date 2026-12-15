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

A prompt of a lost session is pending until the session that resumes it asks the same prompt
again (open_prompt_of). An answer in this gap is not sent: the question record keeps it
(kept_answer), and the sweep sends it through the journal when the prompt is open again.
"""
import contextlib
from pathlib import Path

from . import common, journal
from .common import log_decision, now, read_json, read_jsonl, write_json
from .answers import post_answer, prompt_key, to_runner
from .flows import accept_design, FlowError, load_flow, STOP_STATES
from .sessions import ENDED, session_lost
from .watch import answer_lock, answer_pending

ANSWER_STEPS = ('post', 'log', 'accept', 'save')
OPEN, PENDING, STALE = 'open', 'pending', 'stale'  # how the prompt of a session question stands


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
    """How the prompt of a session question stands: (state, session folder, detail).

    OPEN: the session waits on it (detail: the prompt). PENDING: it can come back, so an answer
    is kept: its session is lost (detail: the prompt), or the session that resumes it has asked
    nothing yet (detail: None). STALE: it is gone (folder: None, detail: why). A resumed session
    that asks the same prompt gives q the new prompt id; hold the queue lock for such a q. The
    end of a session closes its question, but flow stop cancels the questions itself.
    """
    sdir = find_session(q['session'])
    if sdir is None:
        return STALE, None, 'the session is gone'
    st = read_json(sdir / 'state.json', {}) or {}
    w = st.get('waiting') or {}
    if st.get('status') in ENDED:
        if (load_flow(q.get('flow')) or {}).get('state') in STOP_STATES:
            return PENDING, sdir, None  # flow stop cancels it
        return STALE, None, f"the session ended ({st['status']})"
    if q.get('rebound_from_prompt') is not None:
        if not w:
            return PENDING, sdir, None
        if prompt_key(w) != q.get('rebound_prompt'):
            return STALE, None, 'the resumed session asked another question'
        if not bind(q, w):
            return STALE, None, 'the edited draft of its answer is gone'
    if not w or w.get('id') != q['prompt_id']:
        return STALE, None, (f"the session now waits on prompt {w['id']}"
                             if w.get('id') is not None
                             else 'the session prompt was answered, dropped or ended')
    if session_lost(st):  # a resume asks it again
        return PENDING, sdir, w
    if answer_pending(sdir, st):
        return STALE, None, 'the session prompt was answered outside the queue'
    return OPEN, sdir, w


def edited_draft(q):
    """The draft of q as the user edited it, or None: it has no draft, or no edit."""
    try:
        text = Path(q['edited_file']).read_text(encoding='utf-8')
        return text if text != Path(q['draft_file']).read_text(encoding='utf-8') else None
    except (KeyError, TypeError, OSError, ValueError):  # no draft, or a file that is gone
        return None


def bind(q, w):
    """Give q the prompt w of the resumed session, which is the prompt it had before. The edit
    of a draft goes along; False when q has the answer `edited` and its edit is gone."""
    text = edited_draft(q)
    if text is None and (q.get('kept_answer') or {}).get('action') == 'edited':
        return False
    if text is not None and w.get('edited_file') and w['edited_file'] != q.get('edited_file'):
        common.write_text_atomic(Path(w['edited_file']), text)
    q.update(prompt_id=w['id'], draft_file=w.get('draft_file'), edited_file=w.get('edited_file'))
    for field in ('rebound_from_prompt', 'rebound_prompt'):
        q.pop(field, None)
    save(q)
    return True


def unsent(q):
    """True when the lost session of the answered question q never sent the answer: its saved
    state still waits on the prompt."""
    sent = q.get('delivered') or {}
    sdir = find_session(sent['session']) if sent.get('session') else None
    st = (read_json(sdir / 'state.json', {}) or {}) if sdir else {}
    w = st.get('waiting')
    return bool(w) and w.get('id') == sent.get('prompt_id') and session_lost(st)


def lineage(session):
    """session and every session that it resumes (restore_from), the newest first. A question
    can still be on an older one: its resume was killed before the rebind."""
    found = [session]
    while True:
        sdir = find_session(found[-1])
        source = (read_json(sdir / 'session.json', {}) or {}).get('restore_from') if sdir else None
        if not source or source in found:
            return found
        found.append(source)


def move(q, new):
    """Move question q of a lost session to session new, which resumes it (hold the queue lock).

    The id, the timer and the shown state stay. q has no prompt until the new runner asks the
    same one. An answer that the lost supervisor did not send any more is kept for it.
    """
    if q['state'] == 'answered' and unsent(q):
        q.update(state='open', kept_answer=q['answer'], answer=None, ended=None, remind_at=None)
        q.pop('delivered')
    if q['state'] != 'open':
        return
    state, _, w = open_prompt_of(q)
    if state == STALE:
        return  # the sweep marks it
    if w:
        q.update(rebound_from_prompt=w['id'], rebound_prompt=prompt_key(w))
    q.update(session=new, prompt_id=None)
    save(q)


def stale_note(q, why):
    flow_log(q, kind='note', by='autopilot', text=f"question {q['qid']} is stale: nothing sent",
             reason=why, question=q['question'])


def move_questions(questions, old, new):
    """Move the questions of session old, and of every session before it, to session new (hold
    the queue lock); True when one moved."""
    sources = lineage(old)
    of_old = [q for q in questions if q.get('session') in sources]
    for q in of_old:
        move(q, new)
    return any(q.get('session') == new for q in of_old)


def prompt_question(questions, session, w):
    """The question that the prompt w of the session has already, or None."""
    return next((q for q in questions if q['state'] in ('open', 'answered')
                 and q.get('session') == session and q.get('prompt_id') == w['id']), None)


def mark_stale(q, why, t=None):
    q.update(state='stale', stale_reason=why, ended=now() if t is None else t)
    save(q)
    stale_note(q, why)


def cancel_one(q, why, t):
    q.update(state='cancelled', stale_reason=why, ended=t)
    save(q)
    flow_log(q, kind='note', by='autopilot', text=f"question {q['qid']} cancelled",
             reason=why, question=q['question'])


def new_answer(q, a, by, reason, waited, t):
    """The answer that the journal stores; None when the answer ends here: the session prompt is
    gone (q is stale now), or it is pending (q keeps the answer)."""
    auto = {'waited_min': waited, 'recommended': True} if by == 'auto' else {}
    stored = {'qid': q['qid'], 'choice': a['choice'], 'action': a['action'], 'text': a['text'],
              'summary': a['summary'], 'by': by, 'reason': reason, 'auto': auto, 't': t}
    if q.get('session'):
        state, _, w = open_prompt_of(q)
        if state == STALE:
            mark_stale(q, w, t)
            return None
        if state == PENDING:
            if a['action'] == 'edited' and edited_draft(q) is None:
                raise FlowError(f"edit {q.get('edited_file')} first: it still matches the draft")
            keep(q, stored)
            kept_note(q, stored)
            return None
        stored['send'], sent = to_runner(w, a)
        stored['sent'] = sent[:200]
    return stored


def answer_record(stored):
    """The answer of a question record."""
    return {**{k: stored[k] for k in ('choice', 'action', 'text', 'summary', 'by', 'reason')},
            't': stored['t'], **stored['auto']}


def keep(q, stored):
    """Keep the answer of a pending question: it waits for the runner, not for the user."""
    q.update(kept_answer=answer_record(stored), remind_at=None)
    save(q)


def kept_note(q, stored):
    flow_log(q, kind='note', by='autopilot', question=q['question'],
             text=f"kept the answer of {q['qid']}: {stored['summary']}",
             reason='its session was lost: the answer goes out when the runner asks again')


def settle(q, a=None, by=None, reason=None, waited=None, t=None):
    """Answer q with a through its answer journal (hold the queue lock).

    An open journal of q wins: its stored answer is delivered, not a. Without a, only an open
    journal is continued. A session prompt that is not open any more makes a new answer stale:
    nothing is sent. A pending prompt: q keeps the answer. A cancelled q (the flow ended before the
    journal did) stays cancelled: its journal only closes. A journal that cannot be read raises
    FlowError and changes nothing.
    """
    t = now() if t is None else t
    ops = journal.ops_dir(flow=q['flow'])
    try:
        with journal.op_lock(ops, 'answer', q['qid']):
            stored = None
            if not (ops / f"answer-{q['qid']}.json").exists():
                if a is None:
                    return
                stored = new_answer(q, a, by, reason, waited, t)
                if stored is None:
                    return
            j = journal.begin(ops, 'answer', q['qid'], params={'qid': q['qid']},
                              steps=ANSWER_STEPS, data={'answer': stored} if stored else None)
            if q['state'] != 'cancelled':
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
    stale, kept = posted.get('stale'), posted.get('kept')
    if stale:
        j.step('log', lambda: stale_note(q, stale) or {'stale': True},
               check=lambda: logged(q, 'note', 'is stale'))
    elif kept:  # the session was lost before the answer reached it
        j.step('log', lambda: kept_note(q, stored) or {'kept': True},
               check=lambda: logged(q, 'note', 'kept the answer'))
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
        state, sdir, w = open_prompt_of(q)
        if state == OPEN:
            post_answer(sdir, w, stored['send'], stored['sent'], stored['by'], stored['reason'],
                        qid=q['qid'], **stored['auto'])
            return {'session': sdir.name, 'prompt_id': w.get('id'), 'sent': stored['sent']}
    # the supervisor took the message meanwhile, or the prompt is not there
    return posted_before(q, stored, inbox=False) or (
        {'kept': True} if state == PENDING else {'stale': w})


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
    if posted.get('kept'):
        keep(q, stored)
        return {'state': q['state']}
    if posted.get('stale'):
        q.update(state='stale', stale_reason=posted['stale'], ended=t)
    else:
        if q.get('session'):
            q['delivered'] = {k: posted.get(k) for k in ('session', 'prompt_id', 'sent')}
        q.update(state='answered', ended=stored['t'], answer=answer_record(stored))
        q.pop('kept_answer', None)
        if 'accepted' in accepted:
            q['accepted'] = accepted['accepted']
        elif 'error' in accepted:
            q['accept_error'] = accepted['error']
    save(q)
    return {'state': q['state']}
