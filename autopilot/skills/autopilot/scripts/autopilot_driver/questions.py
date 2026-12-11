"""The question queue of a flow: workers add questions, the orchestrator shows and answers them.

One file per question: <state>/flows/<flow>/questions/q<N>.json. The queue is FIFO: the oldest open
question is the head, and only the head has a running timer. The timer starts when the orchestrator
runs `question shown` after it showed the question, so no question expires before the user saw it
(`qnudge.unwatched` starts it when no chat watches). Every queue call holds the queue lock and
first checks the queue (sweep): a session question whose prompt is gone becomes stale, and a shown
head past its deadline takes its recommendation (by auto). With `[timeouts] decide = 0` an
implement question is not asked: it takes its recommendation at once. An answer goes through its
journal (delivery.py), so a kill never loses it and never delivers it twice. A question of a lost
session stays open until the resumed runner asks again (delivery.open_prompt_of); an answer in this
gap is kept, and the question is not the head any more.
"""
import os
import re
import sys
import time
from pathlib import Path

from . import common, delivery, qshow
from .common import DRAFT_ACTIONS, now, one_line, read_json, YESNO
from .timing import fmt_duration, load_policy, NOT_ASKED, parse_duration
from .watch import queue_lock
from .design import blob_hash, flow_design_rel
from .answers import answer_to, AnswerError, read_text_file
from .delivery import (
    find_session, flow_log, move_questions, OPEN, open_prompt_of, prompt_question, save, STALE)
from .qshow import never_expires, prompt_shape
from .flowdone import reopen
from .flows import (
    DONE, FlowError, flow_questions, load_flow, renew_lease, require_flow, run_flow_command,
    story_label, unanswered, with_lease)

KINDS = ('question', 'choice', 'yesno', 'draft')  # `text` comes only from a session prompt
NEEDS_RECOMMENDATION = ('choice', 'yesno', 'draft')
MISSING = 'give --choice N or --text'
QUEUE_WORDS = {  # what `question answer` says when the answer is missing: see answers.answer_to
    'draft': 'a draft takes --action accept|revise|edited|reject (or --choice 1-4)',
    'revise': 'revise needs --text with the revision text',
    'yesno': 'a yes/no question takes --choice 1 (yes) or 2 (no), or --text yes|no',
    'question': MISSING, 'choice': MISSING, 'text': MISSING,
}
QID_RE = re.compile(r'(?P<flow>[A-Za-z0-9][A-Za-z0-9._-]*)\.q(?P<n>[0-9]+)')
POLL_S = float(os.environ.get('AUTOPILOT_QUESTION_POLL_S', 1))  # `question wait` checks


class QuestionError(FlowError):
    """A queue command that cannot be done; the text says why and what to do."""


def parse_qid(qid):
    """(flow, number) of a question id `<flow>.q<N>`."""
    m = QID_RE.fullmatch(qid or '')
    if not m:
        raise QuestionError(f'bad question id {qid!r}: it looks like <flow>.q<N>')
    return m['flow'], int(m['n'])


def resolve(q, choice=None, action=None, text=None):
    """The answer {choice, action, text, summary} to q from the answer flags.

    The rule is answers.answer_to, as for a session prompt. The queue also takes a draft action
    as --choice 1-4 and a yes or no as --text. A choice by its number keeps the text that comes
    with it (`Revise the plan`: what must change); the summary stays the option.
    """
    kind, opts = q['kind'], q.get('options') or []
    if kind == 'draft' and choice is not None:
        if action is not None:
            raise QuestionError('give --choice or --action, not both')
        if not 1 <= choice <= len(DRAFT_ACTIONS):
            raise QuestionError('choice must be 1-4: accept, revise, edited, reject')
        action = DRAFT_ACTIONS[choice - 1]
    elif kind != 'draft' and action is not None:
        raise QuestionError(f'--action is only for a draft; this question is a {kind}')
    if kind == 'yesno' and choice is None:
        choice = {'yes': 1, 'y': 1, 'no': 2, 'n': 2}.get(one_line(text).lower())
    elif kind not in ('draft', 'yesno') and choice is not None and not opts:
        raise QuestionError('this question has no options: give --text')
    try:
        found = answer_to(kind, opts, QUEUE_WORDS, choice, action, text)
    except AnswerError as exc:
        raise QuestionError(str(exc)) from None
    return dict(found, text=one_line(text) or None) if kind == 'choice' and choice else found


def recommendation(q, number, text):
    """The recommended answer of a new question; refused when it is no answer to q."""
    try:
        if q['kind'] == 'draft':
            action = None
            if number is None and text and text.strip().lower() in DRAFT_ACTIONS:
                action, text = text.strip().lower(), None
            rec = resolve(q, choice=number, action=action, text=text)
            if rec['action'] == 'edited':
                raise QuestionError('edited needs an edit by the user: recommend accept, '
                                    'revise (with --recommend-text) or reject')
            return rec
        if number is not None and text is not None:
            raise QuestionError('give --recommend N or --recommend-text T, not both')
        return resolve(q, choice=number, text=text)
    except QuestionError as exc:
        raise QuestionError(f'bad recommendation: {exc}') from None


def start_timer(q, seconds, remind=True):
    """Set the deadline of a shown head: seconds from now; none without a recommendation.

    The reminder comes `remind_before` seconds before the deadline; a policy key without one
    reminds when a third of the wait is left (a built-in default, no config key). A
    `remind_before` of 0 (`<key>.remind = never`) turns the reminder off.
    """
    q['deadline'] = None if never_expires(q) or seconds is None else now() + seconds
    before = q.get('remind_before')
    if before is None:  # no reminder in the policy: a third of the wait is left
        before = int(seconds / 3) if seconds else None
    q['remind_at'] = q['deadline'] - before if q['deadline'] and remind and before else None
    q['reminded'] = False


def mark_stale(q, why):
    delivery.mark_stale(q, why, now())


def settle(q, a, by, reason=None, waited=None):
    """Answer q with a through its answer journal (delivery.settle): send it to the session
    prompt (a session question), log it, approve the epic (the design-review question), save it.

    A session prompt that is not open any more makes the question stale; nothing is sent. A
    pending one keeps the answer. An answer that a kill stopped is delivered first, so the first
    answer wins.
    """
    delivery.settle(q, a, by, reason, waited, t=now())


def same_answer(q, by, choice=None, action=None, text=None):
    """True when q holds this answer by the same sender: the command ran again."""
    done = q.get('answer') or q.get('kept_answer') or {}
    try:
        a = resolve(q, choice, action, text)
    except QuestionError:
        return False
    return done.get('by') == by and all(done.get(k) == a[k] for k in a)


def cancel(flow, why=None, sender=None, qid=None):
    """Cancel the open questions of the flow (of one worker with sender, or one with qid): nothing
    is sent. A worker in `question wait` gets the state `cancelled`. Returns the cancelled ids.
    No why: only the ones that the end of the flow left (`sweep`), none of a run that opened it."""
    done = []
    with queue_lock(flow):
        for q in sweep(flow):
            mine = sender in (None, q['from']) and qid in (None, q['qid'])
            if why and mine and q['state'] == 'open':
                delivery.cancel_one(q, why, now())
                done.append(q['qid'])
    return done


def rebind(flow, old, new):
    """Move the open questions of session old to session new, which resumes it; their ids.

    The id, the timer and the shown state stay. The new runner has not asked its prompt yet:
    prompt_id is empty, rebound_from_prompt keeps the old id and rebound_prompt what it asked
    (delivery.move). A second call moves nothing. Nothing of a session that ended moves. The
    new runner may have asked before the move, so a second sweep binds it and sends a kept
    answer.
    """
    if load_flow(flow) is None:
        return []
    with queue_lock(flow):
        questions = sweep(flow)
        move_questions(questions, old, new)
        moved = [q['qid'] for q in questions if q['state'] == 'open' and q.get('session') == new]
        sweep(flow)
        return moved


def sweep(flow):
    """The questions of the flow after the checks of every queue call (hold the queue lock).

    First every answer that a kill stopped is delivered (its journal); then an open session
    question whose prompt is gone becomes stale, the kept answer of one whose prompt is there
    again is sent, a question that is not asked takes its recommendation (skip_asking), and so
    does a shown head past its deadline. A head that is not shown never expires.
    """
    questions = flow_questions(flow)
    info = load_flow(flow) or {}
    done, ends = info.get('state') == DONE, info.get('ends') or 0
    for q in questions:  # an older end counts also after a reopen: nobody acts on the answer
        if q['state'] == 'open' and (done or (q.get('flow_ends') or 0) < ends):
            delivery.cancel_one(q, 'the flow is done', now())
    if done:
        return questions
    stuck = delivery.resume_answers(flow, questions, now())  # answers that a kill stopped
    for q in questions:
        if q['state'] == 'open' and q.get('session') and q['qid'] not in stuck:
            state, _, why = open_prompt_of(q)
            kept = q.get('kept_answer')
            if state == STALE:
                mark_stale(q, why)
            elif state == OPEN and kept:
                settle(q, kept, kept['by'], kept['reason'], kept.get('waited_min'))
    skip_asking(questions, stuck)
    head = head_of(questions)
    if head and head['qid'] not in stuck and head.get('deadline') \
            and now() >= head['deadline']:
        waited = round((now() - (head.get('shown') or head['created'])) / 60, 1)
        settle(head, head['recommend'], 'auto',
               f'no reply in {round(waited)} min: took the recommended option. '
               + (head.get('reason') or ''), waited=waited)
    return questions


def skip_asking(questions, stuck=()):
    """`decide = 0` (hold the queue lock): an implement question with a recommendation takes
    it at once, by auto, at any place in the queue.

    It reads the stored decision and timeout, so the next queue call finishes what a stopped
    `add` began. A question whose answer journal is stuck is left alone.
    """
    for q in questions:
        if (unanswered(q) and q['decision'] == 'decide' and q.get('timeout') == 0
                and q.get('recommend') and q['qid'] not in stuck):
            settle(q, q['recommend'], 'auto', NOT_ASKED)


def head_of(questions):
    return next((q for q in questions if unanswered(q)), None)


def require_unanswered(q):
    if not unanswered(q):
        done = q.get('answer') or q.get('kept_answer') or {}
        state = 'answered' if q['state'] == 'open' else q['state']  # its answer is kept
        raise QuestionError(f"question {q['qid']} is {state}" + (
            f" (by {done.get('by')}: {done.get('summary')})" if done else ''))


def pick(questions, qid):
    _, n = parse_qid(qid)
    q = next((q for q in questions if q['seq'] == n), None)
    if q is None:
        raise QuestionError(f'unknown question {qid}')
    return q


def view(q, questions):
    """The question as the commands print it: position in the queue, timer, answer."""
    open_ = [x['seq'] for x in questions if unanswered(x)]
    position = open_.index(q['seq']) + 1 if q['seq'] in open_ else None
    left = int(q['deadline'] - now()) if q.get('deadline') and not never_expires(q) else None
    return {'qid': q['qid'], 'flow': q['flow'], 'state': q['state'], 'from': q['from'],
            'kind': q['kind'], 'question': q['question'], 'options': q['options'],
            'recommended': (q.get('recommend') or {}).get('summary'), 'reason': q['reason'],
            'decision': q['decision'], 'details_file': q.get('details_file'),
            'session': q.get('session'), 'prompt_id': q.get('prompt_id'),
            'position': position, 'head': position == 1, 'shown': bool(q.get('shown')),
            'auto_answer_in_s': max(0, left) if left is not None else None,
            'default_in_s': qshow.default_in_s(q, now()),
            'never_expires': bool(never_expires(q)), 'remind_at': q.get('remind_at'),
            'answer': q.get('answer'), 'delivered': q.get('delivered'),
            'story': q.get('story'), 'design_review': q.get('design_review'),
            'accepted': q.get('accepted'), 'accept_error': q.get('accept_error'),
            **{k: q[k] for k in ('stale_reason', 'kept_answer') if q.get(k)}}


def design_review(flow, info, path, kind):
    """The {path, blob} a design-review question approves (question add --approve-design)."""
    if info.get('kind') != 'complex':
        raise QuestionError(f"flow {flow} is {info.get('kind')}: only a complex flow has an "
                            'epic to approve')
    if kind not in (None, 'yesno'):
        raise QuestionError('--approve-design asks a yes/no question: drop --kind or use yesno')
    path = Path(path)
    if not path.is_file():
        raise QuestionError(f'epic file not found: {path}')
    return {'path': flow_design_rel(path, info), 'blob': blob_hash(path.read_bytes())}


def question_story(info, sender, session_dir):
    """The story a question is about: the step of its session, else of the sender's claim."""
    step = (read_json(session_dir / 'session.json', {}) or {}).get('step') \
        if session_dir else None
    if step is None:
        step = ((info.get('workers') or {}).get(sender) or {}).get('step')
    return story_label(info, step)


def add(flow, sender, question, reason, decision, options=None, kind=None, recommend=None,
        recommend_text=None, details_file=None, session=None, prompt=None, approve_design=None):
    """Add a question at the end of the flow's queue; returns its view (already answered when
    it is not asked: skip_asking). A session prompt has one question: when it has one already
    (of a lost session or worker), this is the view of it.

    With approve_design (an epic file) it is the design-review question: a yes records the
    file's revision as accepted (design start takes only that revision).
    """
    info = require_flow(flow)
    if info.get('state') == DONE:  # a done flow shows no question
        with common.file_lock(common.flow_dir(flow) / 'flow.lock'):
            reopen(flow, 'a new question comes in it')
        info = require_flow(flow)
    review = design_review(flow, info, approve_design, kind) if approve_design else None
    if review:
        if decision == 'decide':  # `decide = 0` answers it unasked: never approve an epic so
            raise QuestionError('--approve-design takes --decision design, not decide')
        kind = 'yesno'
    sender, question, reason = map(one_line, (sender, question, reason))
    for value, flag in ((sender, '--from'), (question, '--question'), (reason, '--reason')):
        if not value:
            raise QuestionError(f'{flag} is empty')
    rule = load_policy().get(decision)
    if not rule:
        raise QuestionError(f'unknown decision {decision!r}: use a key of the policy command')
    bound = None
    if session is not None or prompt is not None:
        if session is None or prompt is None:
            raise QuestionError('--session and --prompt go together: the session and the ID of '
                                'its open prompt (from next or wait)')
        sdir = find_session(session)
        if sdir is None:
            raise QuestionError(f'unknown session: {session}')
        if (read_json(sdir / 'session.json', {}) or {}).get('flow') != flow:
            raise QuestionError(f'session {sdir.name} is not a session of flow {flow}')
        state, sdir, w = open_prompt_of({'session': str(sdir), 'prompt_id': prompt})
        if state == STALE:
            raise QuestionError(f'session {session} has no open prompt {prompt}: {w}')
        if options:
            raise QuestionError('--option is for a question without --session: a session '
                                'question takes the options of its prompt')
        shape = prompt_shape(w)
        if kind and kind != shape[0]:
            raise QuestionError(f'the prompt is a {shape[0]}, not a {kind}')
        kind, opts = shape
        bound = (sdir.name, w)
        if not details_file and w.get('problems_file') and Path(w['problems_file']).is_file():
            details_file = w['problems_file']  # the format problems of a design draft
    else:
        opts = [one_line(o) for o in options or [] if one_line(o)]
        kind = kind or ('choice' if opts else 'question')
        fixed = {'yesno': YESNO, 'draft': DRAFT_ACTIONS}.get(kind)
        if fixed:
            if opts and [o.lower() for o in opts] != fixed:
                raise QuestionError(f"a {kind} question has the options {', '.join(fixed)}")
            opts = list(fixed)
        elif kind == 'choice' and len(opts) < 2:
            raise QuestionError('a choice needs two or more --option values')
    if kind not in KINDS + ('text',):
        raise QuestionError(f"bad kind {kind!r}: use {', '.join(KINDS)}")
    warning = qshow.details_warning(details_file) if review else None
    details = None
    if details_file and not warning:  # a design-review question is added without a usable file
        details = Path(details_file)
        if not details.is_file():
            raise QuestionError(f'details file not found: {details_file}')
        details = str(details.resolve())
    rec = None
    if recommend is not None or recommend_text is not None:
        rec = recommendation({'kind': kind, 'options': opts}, recommend, recommend_text)
    elif kind in NEEDS_RECOMMENDATION:
        raise QuestionError(f'a {kind} question needs a recommendation: --recommend N or '
                            '--recommend-text T')
    with queue_lock(flow):
        questions = sweep(flow)
        if bound:  # a resumed session can ask before resume moved its question (rebind)
            meta = read_json(find_session(bound[0]) / 'session.json', {}) or {}
            source = meta.get('restore_from')
            if source and move_questions(questions, source, bound[0]):
                questions = sweep(flow)  # binds the moved question to the prompt
        w = bound[1] if bound else {}
        q = prompt_question(questions, *bound) if bound else None
        if bound and q is None:  # the safety deadline can close the prompt before the lock
            state, _, why = open_prompt_of({'session': bound[0], 'prompt_id': prompt})
            if state == STALE:
                raise QuestionError(f'session {session} has no open prompt {prompt}: {why}')
        if q is None:
            n = max((x['seq'] for x in questions), default=0) + 1
            q = {'qid': f'{flow}.q{n}', 'flow': flow, 'seq': n, 'from': sender,
                 'question': question, 'kind': kind, 'options': opts, 'recommend': rec,
                 'reason': reason, 'decision': decision, 'timeout': rule['timeout'],
                 'remind_before': rule['remind_before'], 'details_file': details,
                 'session': bound[0] if bound else None, 'prompt_id': w.get('id'),
                 'draft_file': w.get('draft_file'), 'edited_file': w.get('edited_file'),
                 'state': 'open', 'created': now(), 'created_iso': time.strftime('%Y-%m-%dT%H:%M:%S'),
                 'shown': None, 'deadline': None, 'remind_at': None, 'reminded': False,
                 'never': False, 'extended_s': None, 'answer': None,
                 'story': question_story(info, sender, find_session(bound[0]) if bound else None),
                 'design_review': review, 'flow_ends': info.get('ends') or 0}  # see `sweep`
            questions.append(q)
        q['from'] = sender  # the worker that waits for the answer now
        save(q)
        skip_asking([q])
    renew_lease(flow, sender, 'question add')
    out = view(q, questions)
    return dict(out, warning=warning) if warning else out


def shown(qid):
    """The orchestrator showed the head question: its timer starts now (only once)."""
    flow, _ = parse_qid(qid)
    require_flow(flow)
    with queue_lock(flow):
        questions = sweep(flow)
        q = pick(questions, qid)
        require_unanswered(q)
        head = head_of(questions)
        if head['seq'] != q['seq']:
            raise QuestionError(f"{qid} is not the head of the queue: show {head['qid']} first "
                                '(one question at a time)')
        again = bool(q.get('shown'))
        if not again:
            show(q)
        v = view(q, questions)
        return dict(v, already_shown=again, text=qshow.plain_form(v, v['default_in_s']))


def show(q):
    """Mark q shown now and start its timer (hold the queue lock); `question extend` gives it."""
    q['shown'], custom = now(), q.get('extended_s') is not None
    start_timer(q, q['extended_s'] if custom else q['timeout'], remind=not custom)
    save(q)


def answer(qid, choice=None, action=None, text=None, by='user', reason=None):
    """Answer an open question (any position); a session question goes to its prompt."""
    flow, _ = parse_qid(qid)
    require_flow(flow)
    if by not in ('user', 'agent'):
        raise QuestionError('--by is user or agent')
    with queue_lock(flow):
        questions = sweep(flow)
        q = pick(questions, qid)
        warning = None
        if unanswered(q):
            a = resolve(q, choice, action, text)
            why = one_line(reason) or None if reason else None
            warning = qshow.unshown_warning(q, by)  # before settle: the state is still open
            settle(q, a, by, why)
            if warning and (q['state'] == 'answered' or q.get('kept_answer')):
                flow_log(q, kind='note', by=by, text=f'answered without showing {qid} to the '
                         'user', reason=why, question=q['question'])
            else:
                warning = None
        elif q['state'] in ('answered', 'open') and same_answer(q, by, choice, action, text):
            pass  # the same command again (after a kill): the answer stands, sent once
        elif q['state'] != 'stale':
            require_unanswered(q)
        out = dict(view(q, questions), sent=q['state'] == 'answered' and bool(
            q.get('delivered') or not q.get('session')))
        return dict(out, warning=warning) if warning else out


def answer_reply(qid, reply, by='user', reason=None):
    """Answer from a plain-text reply (see qshow.parse_reply); an unclear reply is refused.

    A refusal is {understood: false, reason, text}: the reason and the form again.
    """
    flow, _ = parse_qid(qid)
    require_flow(flow)
    with queue_lock(flow):
        questions = sweep(flow)
        q = pick(questions, qid)
    if not unanswered(q):  # answer gives the error, or the view (stale, or the same reply again)
        try:
            what, arg = qshow.parse_reply(q, reply)
        except qshow.ReplyError:
            what, arg = None, None
        return dict(answer(qid, **(arg if what == 'answer' else {'text': reply}), by=by),
                    understood=True)
    try:
        what, arg = qshow.parse_reply(q, reply)
        if what == 'answer':
            resolve(q, **arg)  # the rules of the kind check the answer first
    except (qshow.ReplyError, QuestionError) as exc:
        v = view(q, questions)
        return {'understood': False, 'reason': str(exc),
                'text': qshow.plain_form(v, v['default_in_s'])}
    if what == 'more':
        out = extend(qid, by=f'{qshow.MORE_MINUTES}m', never=arg)
        return dict(out, understood=True, text=qshow.plain_form(out, out['default_in_s']))
    return dict(answer(qid, **arg, by=by, reason=reason), understood=True)


def extend(qid, by='30m', never=False):
    """More time for an open question from now (or from when it is shown), or no auto-answer."""
    flow, _ = parse_qid(qid)
    require_flow(flow)
    try:
        seconds = None if never else parse_duration(by)
    except ValueError as exc:
        raise QuestionError(f'{exc}: use 10m, 1h, 90s or never') from None
    with queue_lock(flow):
        questions = sweep(flow)
        q = pick(questions, qid)
        require_unanswered(q)
        if seconds is None:
            q.update(never=True, deadline=None, remind_at=None, reminded=False)
        else:
            q.update(never=False, extended_s=seconds)
            if q.get('shown'):
                start_timer(q, seconds, remind=False)
        save(q)
        flow_log(q, kind='note', by='user', text='more time to answer: ' + (
            fmt_duration(seconds) if seconds is not None else 'no auto-answer'),
            reason=q['question'])
        return view(q, questions)


def wait(qid, timeout=540):
    """Block until the question is answered, stale or cancelled, or timeout seconds pass."""
    flow, _ = parse_qid(qid)
    end = time.monotonic() + max(0, timeout)
    while True:
        require_flow(flow)  # a state folder lost during the wait comes back from the mirror
        with queue_lock(flow):
            questions = sweep(flow)
            q = pick(questions, qid)
        if q['state'] != 'open' or time.monotonic() >= end:
            return view(q, questions)
        time.sleep(POLL_S)


def poll(flow):
    """For `flow next`: (questions after the sweep, head view or None, reminder due now).

    A due reminder of a shown head is marked (`reminded`), so it is reported once.
    """
    with queue_lock(flow):
        questions = sweep(flow)
        head = head_of(questions)
        due = bool(head and head.get('remind_at') and not head.get('reminded')
                   and now() >= head['remind_at'])
        if due:
            head['reminded'] = True
            save(head)
    return questions, (view(head, questions) if head else None), due


def unmark_reminder(flow, qid):
    """A `flow next` that reports nothing gives its due reminder back to the next one."""
    with queue_lock(flow):
        q = pick(flow_questions(flow), qid)
        if q['state'] == 'open':
            q['reminded'] = False
            save(q)


def list_questions(flow):
    require_flow(flow)
    with queue_lock(flow):
        questions = sweep(flow)
    head = head_of(questions)
    views = [view(q, questions) for q in questions]
    return {'flow': flow, 'head': head['qid'] if head else None,
            'open': sum(unanswered(q) for q in questions), 'questions': views,
            'open_block': qshow.open_block(next(v for v in views if v['head'])) if head else None}


def cmd_question_add(args):
    run_flow_command(add, args.flow, args.sender, args.question, args.reason, args.decision,
                     options=args.option, kind=args.kind, recommend=args.recommend,
                     recommend_text=args.recommend_text, details_file=args.details_file,
                     session=args.session, prompt=args.prompt,
                     approve_design=getattr(args, 'approve_design', None))


def cmd_question_answer(args):
    read_text_file(args)
    if args.reply is None:
        if not args.by:
            common.die('give --by user|agent (or --reply TEXT: then --by is user)')
        run_flow_command(answer, args.qid, choice=args.choice, action=args.action,
                         text=args.text, by=args.by, reason=args.reason)
        return
    if args.choice is not None or args.action or args.text:
        common.die('--reply takes the whole answer: drop --choice, --action and --text')
    try:
        out = answer_reply(args.qid, args.reply, args.by or 'user', args.reason)
    except (FlowError, common.LockTimeout) as exc:
        common.die(str(exc))
    common.emit(out)
    if not out['understood']:
        sys.exit(2)  # the chat asks the user once more


def cmd_question_extend(args):
    run_flow_command(extend, args.qid, by=args.by, never=args.never)


def cmd_question_wait(args):
    m = QID_RE.fullmatch(args.qid or '')
    if not m:  # a bad id: the error of the queue, not of the lease
        run_flow_command(wait, args.qid, args.timeout)
        return
    with with_lease(args, m['flow'], 'question wait'):
        run_flow_command(wait, args.qid, args.timeout)


def cmd_question_list(args):
    run_flow_command(list_questions, args.flow)
