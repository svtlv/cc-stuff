"""The prompts of the design session that the conductor runs (Story 4).

`handle(flow, sid, waiting, rec)` takes the open prompt of the design session `sid` and does the
one thing that its kind needs. The conductor record keeps what it did in `handled`, under the
key of the prompt (`handled_key`), so no prompt is asked twice, also after a kill:

    prompt                               the conductor                         handled value
    a review pick, a findings question   posts the Story 3 default at once     default
    the design draft                     adds a queue question (`design`)      the qid
    `Start the first story now?`         does nothing: the supervisor answers  -
    a login prompt                       does nothing: the user logs in        -
    each other prompt                    starts a decision (`design-prompt`)   the decision ref

A decision model answers a trivial prompt (`answered`: the conductor logs it with `trivial:
true`, and `flow next` shows a `⏩` line), adds the queue question of a critical one (`asked`:
nothing more to do) or gives up (`gave-up`: `decide` adds the driver question; `Try the decision
again` starts one new decision, `Stop the story` gives the caller the action `stop`).

While a decision runs, the prompt holds no safety deadline: the conductor posts the message of
`AP extend --never` (`hold`). Else the supervisor would answer it with the fallback after 3 x the
runtime wait, while the decision can run 1200 s per start with one retry.

Each step finds its earlier work first (the record, then the decisions of the prompt and the
answer in the inbox), so a kill between a start and the record write starts nothing twice.
`catch_up` advances the decisions of closed prompts: their outcome comes after the prompt closed.

A flow in `flows.QUIET_STATES` gets no model, no question and no answer. As the conductor exits
on such a flow, `unhold` gives a held prompt its safety deadline again: `flow stop --after-task`
keeps the design session alive, and no process follows its decision now.
"""
import hashlib
import json

from . import answers, common, conductrec, decide, flows, questions
from .patterns import START_STORY_Q
from .supervisor.prompts import fallback_answer
from .watch import answer_lock, answer_pending

EVENT = 'design-prompt'
SENDER = decide.DRIVER          # the sender of the draft question: the conductor is the driver
STOP, RETRY = decide.OPTIONS    # the answers of the driver question of a decision that gave up
DEFAULT = 'default'             # the handled value of a prompt that took the Story 3 default
DRAFT_QUESTION = 'Accept the epic draft?'
STOP_REASON = 'design decision stopped'
LOCK_WAIT_S = 5                 # a busy answer lock: the next pass tries again
UNHOLD_LOCK_S = 30              # `unhold` runs once, as the conductor exits: it waits longer
UNHOLD_S = 300                  # the safety deadline of a held prompt of a stopping flow
TEXT_CHARS = 300                # the characters of a question or an answer in a log line


def handled_key(sid, waiting):
    """The key of a prompt in `handled`: `<session id>:<prompt id>:<sha1 of the JSON of
    answers.prompt_key>`.

    `prompt_key` is a dict (no JSON map key), and two prompts with the same kind, text and options
    share it. The prompt id is the seq of its own event, so it is unique only in its session: a
    resumed design session has a new folder whose seq starts again, so the key names the session
    (sid: the session that shows the prompt, `guard.newest` of the design session)."""
    key = json.dumps(answers.prompt_key(waiting), sort_keys=True, ensure_ascii=False)
    return f"{sid}:{waiting.get('id')}:{hashlib.sha1(key.encode('utf-8')).hexdigest()}"


def kind_of(waiting):
    """What the prompt needs: `login`, `supervisor`, `default`, `draft` or `decision`. A review
    prompt with no default answer (none is known) goes to a decision model."""
    if waiting.get('login'):
        return 'login'
    if START_STORY_Q in (waiting.get('question') or ''):
        return 'supervisor'
    if waiting.get('review') and fallback_answer(waiting):
        return 'default'
    if waiting.get('kind') == 'draft':
        return 'draft'
    return 'decision'


def session_folder(sid):
    return common.state_root() / 'sessions' / str(sid)


def short(text):
    return common.one_line(text)[:TEXT_CHARS]


def remember(flow, rec, key, value):
    """Write value for key in `handled` of the record, and in rec (the caller's copy)."""
    with conductrec.edit(flow) as saved:
        saved['handled'][key] = value
    if isinstance(rec, dict):
        rec.setdefault('handled', {})[key] = value


def logged(flow, **match):
    """True when the flow log has an entry with each key of match."""
    return any(all(entry.get(k) == v for k, v in match.items())
               for entry in common.read_jsonl(common.flow_dir(flow) / 'decisions.jsonl'))


def prompt_state(sdir, waiting):
    """`open`, `pending` (an answer sits in the inbox) or `closed` for the prompt in the session
    now. Hold the answer lock."""
    st = common.read_json(sdir / 'state.json', {}) or {}
    now_waiting = st.get('waiting') or {}
    if st.get('status') != 'waiting' or now_waiting.get('id') != waiting.get('id'):
        return 'closed', now_waiting
    return ('pending' if answer_pending(sdir, st) else 'open'), now_waiting


def hold(sid, waiting):
    """Switch the safety deadline of the open prompt off while its decision runs: the message of
    `AP extend --never`, once. True when it is posted now."""
    sdir = session_folder(sid)
    try:
        with answer_lock(sdir, wait=LOCK_WAIT_S):
            state, now_waiting = prompt_state(sdir, waiting)
            if state != 'open' or now_waiting.get('deadline') is None \
                    or answers.extend_pending(sdir, now_waiting.get('id')):
                return False
            answers.post_extend(sdir, now_waiting, None, by='autopilot')
            return True
    except common.LockTimeout:
        return False  # the next pass holds it


def unhold(flow, sid, rec):
    """Give the open prompt of the design session sid a safety deadline again when the conductor
    held it for a decision (`hold`): the message of `AP extend` with UNHOLD_S. The conductor of a
    quiet flow follows no decision, and `flow stop --after-task` keeps the session alive: else
    the prompt waits for ever and the flow stays `stopping`. The supervisor answers it with the
    fallback when no answer comes first. True when it is posted now."""
    sdir = session_folder(sid)
    st = common.read_json(sdir / 'state.json', {}) or {}
    waiting = st.get('waiting') or {}
    ref = ((rec or {}).get('handled') or {}).get(handled_key(sid, waiting))
    if st.get('status') != 'waiting' or not decide.REF_RE.fullmatch(str(ref)):
        return False
    try:
        with answer_lock(sdir, wait=UNHOLD_LOCK_S):
            state, now_waiting = prompt_state(sdir, waiting)
            if state != 'open' or now_waiting.get('deadline') is not None \
                    or answers.extend_pending(sdir, now_waiting.get('id')):
                return False
            answers.post_extend(sdir, now_waiting, UNHOLD_S, by='autopilot')
    except common.LockTimeout:
        return False  # the conductor exits now: the prompt keeps no deadline
    common.log_decision(common.flow_dir(flow), kind='note', by='autopilot', session=sid,
                        prompt=waiting.get('id'), decision=ref,
                        text=f"the prompt {waiting.get('id')} of the design session {sid} has a "
                             f'safety deadline again ({UNHOLD_S // 60} min)',
                        reason='the flow is stopping: the conductor follows no decision now')
    return True


def handle(flow, sid, waiting, rec):
    """Handle the open prompt `waiting` of the design session sid; a dict says what it did
    (`did`: quiet, login, supervisor, default, draft, closed, busy, handled, decision, answered,
    asked, gave-up, retry or stop). `stop` asks the caller to run the conductor stop path."""
    if decide.flow_quiet(flow):
        return {'did': 'quiet'}
    key = handled_key(sid, waiting)
    value = ((rec or {}).get('handled') or {}).get(key)
    kind = kind_of(waiting)
    if kind in ('login', 'supervisor'):
        return {'did': kind, 'key': key}
    if kind == 'decision':
        return decision(flow, sid, waiting, rec, key, value)
    if value:
        return {'did': 'handled', 'key': key, 'value': value}
    if kind == 'default':
        return take_default(flow, sid, waiting, rec, key)
    return ask_draft(flow, sid, waiting, rec, key)


def take_default(flow, sid, waiting, rec, key):
    """Answer a review pick or a findings question with its Story 3 default at once."""
    send, summary, reason = fallback_answer(waiting)
    sdir = session_folder(sid)
    try:
        with answer_lock(sdir, wait=LOCK_WAIT_S):
            state, _ = prompt_state(sdir, waiting)
            if state == 'open':
                answers.post_answer(sdir, waiting, send, summary, 'autopilot', reason)
    except common.LockTimeout:
        return {'did': 'busy', 'key': key}
    if state == 'closed':  # answered before: by this pass before a kill, or by another one
        return {'did': 'closed', 'key': key}
    entry = {'session': sid, 'prompt': waiting.get('id'), 'kind': 'decision', 'by': 'autopilot'}
    if not logged(flow, **entry):
        common.log_decision(common.flow_dir(flow), text=short(
            f'{answers.describe_prompt(waiting)} → {summary}'), reason=reason, **entry)
    remember(flow, rec, key, DEFAULT)
    return {'did': 'default', 'key': key, 'answer': summary}


def ask_draft(flow, sid, waiting, rec, key):
    """Add the queue question of the design draft: the `design` time, the format problems as
    details (questions.add takes the problems file of the prompt), no model."""
    problems = waiting.get('problems_file')
    reason = ('the design session drafted the epic; the design check runs on the written file'
              + ('; the details list the format problems of the draft' if problems else ''))
    if decide.flow_quiet(flow):  # right before: questions.add reopens a done flow
        return {'did': 'quiet', 'key': key}
    try:
        q = questions.add(flow, SENDER, DRAFT_QUESTION, reason, 'design', kind='draft',
                          recommend=1, session=sid, prompt=waiting.get('id'))
    except questions.QuestionError:  # the prompt closed before the add
        return {'did': 'closed', 'key': key}
    remember(flow, rec, key, q['qid'])
    return {'did': 'draft', 'key': key, 'qid': q['qid']}


def subject_of(sid, waiting):
    return {'session': str(sid), 'prompt': str(waiting.get('id'))}


def number(did):
    found = decide.ID_RE.fullmatch(did or '')
    return int(found[1]) if found else 0


def newest_decision(flow, event, subject, after=None):
    """The ref of the newest decision of the flow with this event and subject and an id above
    after (a decision id `d<N>`), or None: a kill can come between a start and the record
    write."""
    root, best = decide.decisions_dir(flow), None
    for folder in sorted(root.iterdir()) if root.is_dir() else ():
        n = number(folder.name)
        if not n or n <= number(after):
            continue
        rec = common.read_json(folder / 'decision.json', {})
        if isinstance(rec, dict) and rec.get('event') == event \
                and rec.get('subject') == subject and (best is None or n > best[0]):
            best = (n, rec.get('ref'))
    return best[1] if best else None


def find_decision(flow, sid, waiting, after=None):
    """The ref of the newest `design-prompt` decision of this prompt with an id above after."""
    return newest_decision(flow, EVENT, subject_of(sid, waiting), after)


def event_text(sid, waiting):
    """The event text of the job: the ids, the question and its options."""
    lines = [f"The design session {sid} waits on its prompt {waiting.get('id')} "
             f"({waiting.get('kind')}).",
             f'Question: {answers.describe_prompt(waiting)}']
    options = waiting.get('options') or waiting.get('actions') or []
    lines += [f'{n}) {option}' for n, option in enumerate(options, start=1)]
    return '\n'.join(lines)


def start(flow, sid, waiting):
    """Hold the prompt, then start a decision for it; its ref, or None for a quiet flow."""
    hold(sid, waiting)
    view = decide.start(flow, EVENT, event_text(sid, waiting), subject_of(sid, waiting))
    return view['ref'] if view else None


def decision(flow, sid, waiting, rec, key, ref):
    """The decision of a question prompt: find or start it, then follow it."""
    if ref is None:
        ref = find_decision(flow, sid, waiting) or start(flow, sid, waiting)
        if ref is None:
            return {'did': 'quiet', 'key': key}
        remember(flow, rec, key, ref)
    return follow(flow, sid, waiting, rec, key, ref)


def follow(flow, sid, waiting, rec, key, ref):
    """Advance the decision of the open prompt one step and act on its outcome."""
    view = decide.advance(ref)
    if view.get('state') != 'settled':
        hold(sid, waiting)  # also after a retry of decide or a restart of the conductor
        return {'did': 'decision', 'key': key, 'ref': ref, 'state': view.get('state')}
    outcome = view.get('outcome')
    if outcome == 'answered':
        log_trivial(flow, view)
        return {'did': 'answered', 'key': key, 'ref': ref}
    if outcome == 'asked':
        return {'did': 'asked', 'key': key, 'ref': ref, 'qid': view.get('qid')}
    return gave_up(flow, sid, waiting, rec, key, view)


def find_question(flow, qid):
    """The question qid of the flow, or None."""
    return next((q for q in flows.flow_questions(flow) if q.get('qid') == qid), None) \
        if qid else None


def chosen(q):
    """The answer summary of an answered question, else None (open, cancelled, stale)."""
    if not q or q.get('state') != 'answered':
        return None
    return (q.get('answer') or {}).get('summary')


def gave_up(flow, sid, waiting, rec, key, view):
    """A decision that gave up: wait for the answer to its driver question, then start one new
    decision (`Try the decision again`) or give the caller `stop` (`Stop the story`, or no
    driver question that can be answered). The new ref goes into the record in one write, so a
    restart never starts a third decision."""
    qid = view.get('driver_question')
    q = find_question(flow, qid)
    if q is not None and flows.unanswered(q):
        return {'did': 'gave-up', 'key': key, 'ref': view['ref'], 'qid': qid}
    if chosen(q) != RETRY:
        return {'did': 'stop', 'key': key, 'ref': view['ref'], 'qid': qid,
                'reason': STOP_REASON}
    newer = find_decision(flow, sid, waiting, after=view['id'])
    if newer is None:
        newer = start(flow, sid, waiting)
        if newer is None:
            return {'did': 'quiet', 'key': key}
        common.log_decision(
            common.flow_dir(flow), kind='note', by='autopilot', decision=newer,
            text=f"decision {newer} replaces decision {view['ref']}",
            reason=f'the answer to the driver question {qid}: {RETRY}')
    remember(flow, rec, key, newer)
    return {'did': 'retry', 'key': key, 'ref': newer, 'old': view['ref']}


def answer_of(sid, prompt_id):
    """(question, answer summary, reason) of a prompt from the timeline of its session: its
    `waiting` event and the first answer event after it. None for each one that is not there."""
    question = summary = reason = None
    asked = False
    for event in common.read_jsonl(session_folder(sid) / 'events.jsonl'):
        if not asked:
            prompt = event.get('prompt') or {}
            if event.get('kind') == 'waiting' and str(prompt.get('id')) == str(prompt_id):
                question, asked = answers.describe_prompt(prompt), True
        elif event.get('kind') in ('answered', 'auto-answered'):
            summary, reason = event.get('summary'), event.get('reason')
            break
    return question, summary, reason


def log_trivial(flow, view):
    """Log a prompt that the decision model answered, once: `kind decision`, `by agent`, the
    text `<question> → <answer summary>`, the reason `trivial: <why>` and `trivial: true`."""
    ref, subject = view['ref'], view.get('subject') or {}
    if logged(flow, decision=ref, trivial=True):
        return
    sid, prompt_id = subject.get('session'), subject.get('prompt')
    question, summary, why = answer_of(sid, prompt_id)
    question = short(question) or f'prompt {prompt_id} of session {sid}'
    summary = short(summary or view.get('summary')) or 'answered'
    why = short(why or view.get('summary')) or 'the decision model answered it'
    common.log_decision(common.flow_dir(flow), kind='decision', by='agent',
                        text=f'{question} → {summary}', reason=f'trivial: {why}', trivial=True,
                        decision=ref, session=sid, prompt=prompt_id)


def catch_up(flow, rec, sid=None, waiting=None):
    """Advance the decision of each handled prompt that is not the open one (`waiting` of the
    session sid): log a trivial answer, and cancel the open driver question of a decision that
    gave up, since its prompt is closed. The results, one dict for each decision that changed."""
    if decide.flow_quiet(flow):
        return []
    skip = handled_key(sid, waiting) if waiting else None
    done = []
    for key, ref in sorted(((rec or {}).get('handled') or {}).items()):
        if key == skip or not decide.REF_RE.fullmatch(str(ref)):
            continue
        view = decide.advance(ref)
        if view.get('state') != 'settled':
            continue
        if view.get('outcome') == 'answered' and not logged(flow, decision=ref, trivial=True):
            log_trivial(flow, view)
            done.append({'did': 'answered', 'key': key, 'ref': ref})
        elif view.get('outcome') == 'gave-up':
            q = find_question(flow, view.get('driver_question'))
            if q is not None and flows.unanswered(q):
                questions.cancel(flow, 'the prompt of the decision is closed', qid=q['qid'])
                done.append({'did': 'cancelled', 'key': key, 'ref': ref, 'qid': q['qid']})
    return done
