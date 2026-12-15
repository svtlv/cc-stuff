"""The prompts of the design session and of a story plan session that the conductor runs.

`handle(flow, sid, waiting, rec, kind)` takes the open prompt of the session `sid` and does the
one thing that its kind needs. kind is `DESIGN` (Story 4: the design session) or `PLAN` (Story
11: the plan session of a story). The conductor record keeps what it did in `handled`, under the
key of the prompt (`handled_key`), so no prompt is asked twice, also after a kill:

    prompt                       DESIGN                     PLAN                     handled
    a review pick, a findings    posts the Story 3 default  a rule of the user       default,
    question                     at once                    (conductrules), else a   rule or
                                                            `review-choice` decision the ref
    document review              decision `design-prompt`   decision `plan-prompt`   ref or qid
    the draft, a change request  nothing: `changeapply.revise_draft` answers it      change
    of the user is open
    `Start the first story now?` nothing: the supervisor answers                     -
    `Continue with plan ...?`
    a login prompt               nothing: the user logs in                           -
    each other prompt            decision `design-prompt`   decision `plan-prompt`   the ref

The rules of the user answer a plan review prompt with no model. A document review uses the
queue when no review file is available or the decision gives up.

A prompt of a story run session goes to `ask_run`: one queue question (policy key `runtime`)
with the safe answer as its recommendation, no model.

A decision model answers a trivial prompt (`answered`: the conductor logs it with `trivial:
true`, and `flow next` shows a `⏩` line), adds the queue question of a critical one (`asked`:
nothing more to do) or gives up (`gave-up`: `decide` adds the driver question; `Try the decision
again` starts one new decision, `Stop the story` gives the caller the action `stop`).

While a decision runs, the prompt holds no safety deadline: the conductor posts the message of
`AP extend --never` (`hold`). Else the supervisor would answer it with the fallback after 3 x the
runtime wait, while the decision can run 1200 s per start with one retry.

A draft that has an open change request of the user (`draft_changes`) gets no queue question: the
router answers it `revise` in this pass or in the next one. The job of a question prompt names
the open changes (`event_text`), and they stay open.

Each step finds its earlier work first (the record, then the decisions of the prompt and the
answer in the inbox), so a kill between a start and the record write starts nothing twice.
`catch_up` advances the decisions of closed prompts of one kind: their outcome comes after the
prompt closed. The prompt that still waits in its session is not closed: the story stages run
more than one plan session at a time.

A flow in `flows.QUIET_STATES` gets no model, no question and no answer. As the conductor exits
on such a flow, `unhold` gives a held prompt its safety deadline again: `flow stop --after-task`
keeps the session alive, and no process follows its decision now.

The conductor modules (`conductor`, `conductstory`, `conductfail`) share the helpers of this
module: `note`, `error_of`, `problem_of` and `driver_question` (the driver question of the
conductor, asked once: an open one with the same text is reused).

Layer: it imports `answers`, `capabilities`, `changes`, `common`, `conductrec`, `conductrules`,
`decide`, `flows`, `gate`, `patterns`, `questions`, `simplestory`, `supervisor/` and `watch`.
"""
import contextlib
import hashlib
import json
from typing import NamedTuple, Optional

from . import (
    answers, capabilities, changes, common, conductrec, conductrules, decide, decidejob, flows, gate,
    questions, simplestory)
from .patterns import PLAN_CONTINUE_Q, START_STORY_Q
from .supervisor.prompts import fallback_answer
from .watch import answer_lock, answer_pending


class Kind(NamedTuple):
    """What the prompt handler needs to know of the kind of a session."""
    name: str                    # the noun of the session in a log line: `design` or `plan`
    event: str                   # the decision event of a question prompt
    review_event: Optional[str]  # None: a review prompt takes the Story 3 default; else the
    #                              rules of the user, then a decision of this event
    draft_question: str          # the queue question of the draft
    draft_key: str               # the policy key of the draft question
    draft_reason: str            # its reason
    stop_reason: str             # the reason of the action `stop`


DESIGN = Kind('design', 'design-prompt', None, *decidejob.DRAFT_REVIEWS['design-prompt'],
              'the design session drafted the epic; the design check runs on the written file',
              'design decision stopped')
PLAN = Kind('plan', 'plan-prompt', 'review-choice', *decidejob.DRAFT_REVIEWS['plan-prompt'],
            'the plan session of the story drafted its plan; the plan check runs on the '
            'written file', 'plan decision stopped')
SENDER = decide.DRIVER          # the sender of the draft question: the conductor is the driver
STOP, RETRY = decide.OPTIONS    # the answers of the driver question of a decision that gave up
STOPS = ('stop the story', 'stop the flow')  # the answers to a model question that stop the flow
DEFAULT = 'default'             # the handled value of a prompt that took the Story 3 default
RULE = 'rule'                   # the handled value of a prompt that a rule of the user answered
STOP_REASON = DESIGN.stop_reason
LOCK_WAIT_S = 5                 # a busy answer lock: the next pass tries again
UNHOLD_LOCK_S = 30              # `unhold` runs once, as the conductor exits: it waits longer
UNHOLD_S = 300                  # the safety deadline of a held prompt of a stopping flow
TEXT_CHARS = 300                # the characters of a question or an answer in a log line
ERROR_CHARS = 300               # the characters of the error of a failed start in a note
DRIVER_KEY = 'recovery'         # the decision key of a driver question of the conductor
CHANGES_NOTE = ('The driver gives these changes to the work after this prompt. Take an answer that '
                'fits them.')
RUN_REASON = ('the run of the story waits on a prompt of the runner; the conductor takes no '
              'decision on a run, and the recommendation is the safe answer')


def handled_key(sid, waiting):
    """The key of a prompt in `handled`: `<session id>:<prompt id>:<sha1 of the JSON of
    answers.prompt_key>`.

    `prompt_key` is a dict (no JSON map key), and two prompts with the same kind, text and options
    share it. The prompt id is the seq of its own event, so it is unique only in its session: a
    resumed design session has a new folder whose seq starts again, so the key names the session
    (sid: the session that shows the prompt, `guard.newest` of the design session)."""
    key = json.dumps(answers.prompt_key(waiting), sort_keys=True, ensure_ascii=False)
    return f"{sid}:{waiting.get('id')}:{hashlib.sha1(key.encode('utf-8')).hexdigest()}"


def kind_of(waiting, kind=DESIGN):
    """What the prompt needs: `login`, `supervisor`, `default`, `review`, `draft` or `decision`.
    A review prompt of the design kind with no default answer (none is known) goes to a decision
    model; each review prompt of the plan kind is a `review` (the rules, else a decision)."""
    if waiting.get('login'):
        return 'login'
    question = waiting.get('question') or ''
    if START_STORY_Q in question or PLAN_CONTINUE_Q in question:
        return 'supervisor'
    if waiting.get('review') and kind.review_event:
        return 'review'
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


def note(flow, text, reason=None, **extra):
    """A note of the conductor in the flow decision log."""
    common.log_decision(common.flow_dir(flow), kind='note', by='autopilot', text=text,
                        reason=reason, **extra)


def error_of(output):
    """The error text that `common.die` printed (its last JSON line), or the last line."""
    for line in reversed(output.strip().splitlines()):
        with contextlib.suppress(ValueError):
            data = json.loads(line)
            if isinstance(data, dict) and data.get('error'):
                return common.one_line(data['error'])[:ERROR_CHARS]
    lines = output.strip().splitlines()
    return common.one_line(lines[-1])[:ERROR_CHARS] if lines else 'no error text'


def problem_of(exc, output):
    """The problem of a failed start: the error that `common.die` printed (output), else the
    text of the exception."""
    return error_of(output) if isinstance(exc, SystemExit) \
        else common.one_line(exc)[:ERROR_CHARS] or type(exc).__name__


def driver_question(flow, text, options, reason, about='', recommend=1):
    """The qid of the open driver question of the conductor with this text, else of a new one
    (with a note; about ends its text). recommend: None for a question with no timer, which also
    takes free text. None in a quiet flow: questions.add reopens a done flow."""
    found = [q for q in flows.flow_questions(flow)
             if q.get('from') == conductrec.LABEL and q.get('question') == text
             and flows.unanswered(q)]
    if found:
        return found[0]['qid']
    if decide.flow_quiet(flow):
        return None
    qid = questions.add(flow, conductrec.LABEL, text, reason, DRIVER_KEY, options=options,
                        kind='choice' if recommend else 'question', recommend=recommend)['qid']
    note(flow, f'asked the driver question {qid}{about}', reason, question=qid)
    return qid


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


def unhold(flow, sid, rec, kind=DESIGN):
    """Give the open prompt of the session sid a safety deadline again when the conductor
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
                        text=f"the prompt {waiting.get('id')} of the {kind.name} session {sid} "
                             f'has a safety deadline again ({UNHOLD_S // 60} min)',
                        reason='the flow is stopping: the conductor follows no decision now')
    return True


def handle(flow, sid, waiting, rec, kind=DESIGN):
    """Handle the open prompt `waiting` of the session sid of this kind; a dict says what it did
    (`did`: quiet, login, supervisor, default, rule, draft, change, closed, busy, handled,
    decision, answered, asked, gave-up, retry or stop). `stop` asks the caller to run its stop
    path."""
    if decide.flow_quiet(flow):
        return {'did': 'quiet'}
    key = handled_key(sid, waiting)
    value = ((rec or {}).get('handled') or {}).get(key)
    what = kind_of(waiting, kind)
    if what in ('login', 'supervisor'):
        return {'did': what, 'key': key}
    if what == 'decision' or (what == 'draft' and decide.REF_RE.fullmatch(str(value))):
        return decision(flow, sid, waiting, rec, key, value, kind)
    if what == 'review' and value != RULE:
        return review(flow, sid, waiting, rec, key, value, kind)
    if value:
        return {'did': 'handled', 'key': key, 'value': value}
    if what == 'default':
        return take_answer(flow, sid, waiting, rec, key, fallback_answer(waiting), DEFAULT)
    if draft_changes(flow, sid, waiting, rec, kind):
        return {'did': 'change', 'key': key}
    if subject_of(sid, waiting).get('review') and not questions.prompt_question(
            flows.flow_questions(flow), sid, waiting):
        return decision(flow, sid, waiting, rec, key, None, kind)
    return ask_draft(flow, sid, waiting, rec, key, kind)


def review_tools(sid):
    """(executor, external review tool) of the plan session sid: the CLIs behind `Same agent`
    and `External reviewer` of its review pick."""
    meta = common.read_json(session_folder(sid) / 'session.json', {}) or {}
    cli_args = list(meta.get('argv') or [])[1:]
    tool = gate.flag_value(cli_args, '--external-review-tool') \
        or capabilities.review_tool(gate.effective_config(meta.get('repo'), cli_args))
    return meta.get('executor') or 'claude', tool


def review(flow, sid, waiting, rec, key, ref, kind):
    """A review pick or a findings question of a plan session: a rule of the user answers it
    with no model (logged `by autopilot` with the rule as the reason), else a decision of the
    event `review-choice` does. A decision that a kill left with no record goes on."""
    if ref is None and find_decision(flow, sid, waiting, kind=kind) is None:
        answer = conductrules.review_answer(flow, waiting, *review_tools(sid))
        if answer:
            return take_answer(flow, sid, waiting, rec, key, answer, RULE)
    return decision(flow, sid, waiting, rec, key, ref, kind)


def take_answer(flow, sid, waiting, rec, key, answer, value):
    """Post answer, (send, summary, reason), to the open prompt at once: the Story 3 default of
    a review pick or a findings question (value `default`), or the answer of a rule of the user
    (value `rule`). The log has it once, `by autopilot`; did is the value."""
    send, summary, reason = answer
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
    remember(flow, rec, key, value)
    return {'did': value, 'key': key, 'answer': summary}


def open_changes(flow, sid, kind=DESIGN):
    """The open change requests that the session sid can get, oldest first: of its story (of the
    virtual one for a session with no step in a simple flow), or for the design session the ones of
    the flow."""
    if kind is DESIGN:
        return [view for view in changes.pending(flow) if view['target'] == 'flow']
    meta = common.read_json(session_folder(sid) / 'session.json', {}) or {}
    story = simplestory.story_of(flows.load_flow(flow), meta)
    return changes.pending(flow, story) if story is not None else []


def draft_changes(flow, sid, waiting, rec, kind=DESIGN):
    """The open changes that this draft gets in place of its queue question. None for another
    prompt, a quiet flow and a draft that the user was asked about: that answer comes first."""
    if kind_of(waiting, kind) != 'draft' or decide.flow_quiet(flow) \
            or ((rec or {}).get('handled') or {}).get(handled_key(sid, waiting)) \
            or questions.prompt_question(flows.flow_questions(flow), sid, waiting):
        return []
    return open_changes(flow, sid, kind)


def ask_draft(flow, sid, waiting, rec, key, kind=DESIGN):
    """Add the queue question of the draft: the time of its policy key (`design` for an epic,
    `draft` for a story plan), the format problems as details (questions.add takes the problems
    file of the prompt), no model."""
    problems = waiting.get('problems_file')
    reason = kind.draft_reason + ('; the details list the format problems of the draft'
                                  if problems else '')
    if decide.flow_quiet(flow):  # right before: questions.add reopens a done flow
        return {'did': 'quiet', 'key': key}
    try:
        q = questions.add(flow, SENDER, kind.draft_question, reason, kind.draft_key,
                          kind='draft', recommend=1, session=sid, prompt=waiting.get('id'))
    except questions.QuestionError:  # the prompt closed before the add
        return {'did': 'closed', 'key': key}
    remember(flow, rec, key, q['qid'])
    return {'did': 'draft', 'key': key, 'qid': q['qid']}


def ask_run(flow, sid, waiting, rec):
    """Add the queue question of the open prompt of a run session (policy key `runtime`): the
    epic gives a run prompt no decision event, and the conductor takes no decision on it. The
    recommendation is the safe answer of the supervisor (`fallback_answer`: the first option,
    `no`, `accept`); a text prompt has none. A login prompt waits for the user. `handled` keeps
    the qid, and `questions.add` gives one question for each session prompt, also after a
    kill."""
    if decide.flow_quiet(flow):  # right before: questions.add reopens a done flow
        return {'did': 'quiet'}
    key = handled_key(sid, waiting)
    if waiting.get('login'):
        return {'did': 'login', 'key': key}
    value = ((rec or {}).get('handled') or {}).get(key)
    if value:
        return {'did': 'handled', 'key': key, 'value': value}
    recommend = (common.YESNO.index('no') + 1 if waiting.get('kind') == 'yesno' else 1) \
        if fallback_answer(waiting) else None
    try:
        q = questions.add(flow, SENDER, short(answers.describe_prompt(waiting))
                          or f'The run session {sid} waits on a prompt', RUN_REASON, 'runtime',
                          recommend=recommend, session=sid, prompt=waiting.get('id'))
    except questions.QuestionError:  # the prompt closed before the add
        return {'did': 'closed', 'key': key}
    remember(flow, rec, key, q['qid'])
    return {'did': 'asked', 'key': key, 'qid': q['qid']}


def subject_of(sid, waiting):
    subject = {'session': str(sid), 'prompt': str(waiting.get('id'))}
    if waiting.get('kind') == 'draft' and waiting.get('edited_file'):
        state = common.read_json(session_folder(sid) / 'state.json', {}) or {}
        if (state.get('repo_draft') or {}).get('path') == waiting['edited_file']:
            subject['review'] = 'draft'
    return subject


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


def event_of(waiting, kind=DESIGN):
    """The decision event of the prompt: `review-choice` for a review prompt of a plan session,
    else the event of the kind."""
    return kind.review_event if kind.review_event and waiting.get('review') else kind.event


def find_decision(flow, sid, waiting, after=None, kind=DESIGN):
    """The ref of the newest decision of this prompt (its event) with an id above after."""
    return newest_decision(flow, event_of(waiting, kind), subject_of(sid, waiting), after)


def event_text(sid, waiting, kind=DESIGN, left=()):
    """The event text of the job: the ids, the question, its options, the default of a review
    prompt and the open changes of the user (left) in one bounded line."""
    lines = [f"The {kind.name} session {sid} waits on its prompt {waiting.get('id')} "
             f"({waiting.get('kind')}).",
             f'Question: {answers.describe_prompt(waiting)}']
    options = waiting.get('options') or waiting.get('actions') or []
    lines += [f'{n}) {option}' for n, option in enumerate(options, start=1)]
    default = (waiting.get('review') or {}).get('default')
    if default:
        lines.append(f"The default answer: {default.get('answer')} ({default.get('reason')})")
    if waiting.get('kind') == 'draft':
        meta = common.read_json(session_folder(sid) / 'session.json', {}) or {}
        lines.append(f"Task: {meta.get('target') or ''}")
        for label, key in (('Review file', 'edited_file'), ('Runner copy', 'draft_file'),
                           ('Format problems', 'problems_file')):
            if waiting.get(key):
                lines.append(f'{label}: {json.dumps(waiting[key], ensure_ascii=False)}')
    if left:
        lines += [changes.block(left), CHANGES_NOTE]
    return '\n'.join(lines)


def start(flow, sid, waiting, kind=DESIGN):
    """Hold the prompt, then start a decision for it; its ref, or None for a quiet flow."""
    hold(sid, waiting)
    text = event_text(sid, waiting, kind, open_changes(flow, sid, kind))
    view = decide.start(flow, event_of(waiting, kind), text, subject_of(sid, waiting))
    return view['ref'] if view else None


def decision(flow, sid, waiting, rec, key, ref, kind=DESIGN):
    """The decision of a question prompt: find or start it, then follow it."""
    if ref is None:
        ref = find_decision(flow, sid, waiting, kind=kind) or start(flow, sid, waiting, kind)
        if ref is None:
            return {'did': 'quiet', 'key': key}
        remember(flow, rec, key, ref)
    return follow(flow, sid, waiting, rec, key, ref, kind)


def follow(flow, sid, waiting, rec, key, ref, kind=DESIGN):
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
        if waiting.get('kind') == 'draft':
            remember(flow, rec, key, view['qid'])
        return {'did': 'asked', 'key': key, 'ref': ref, 'qid': view.get('qid')}
    if waiting.get('kind') == 'draft':
        return ask_draft(flow, sid, waiting, rec, key, kind)
    return gave_up(flow, sid, waiting, rec, key, view, kind)


def find_question(flow, qid):
    """The question qid of the flow, or None."""
    return next((q for q in flows.flow_questions(flow) if q.get('qid') == qid), None) \
        if qid else None


def chosen(q):
    """The answer summary of an answered question, else None (open, cancelled, stale)."""
    if not q or q.get('state') != 'answered':
        return None
    return (q.get('answer') or {}).get('summary')


def gave_up(flow, sid, waiting, rec, key, view, kind=DESIGN):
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
                'reason': kind.stop_reason}
    newer = find_decision(flow, sid, waiting, after=view['id'], kind=kind)
    if newer is None:
        newer = start(flow, sid, waiting, kind)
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


def still_open(key):
    """True when the prompt of a handled key still waits in its session (the session id and the
    prompt id of the key)."""
    sid, _, rest = key.partition(':')
    st = common.read_json(session_folder(sid) / 'state.json', {}) or {}
    return st.get('status') == 'waiting' \
        and str((st.get('waiting') or {}).get('id')) == rest.partition(':')[0]


def catch_up(flow, rec, sid=None, waiting=None, kind=DESIGN):
    """Advance the decision of each handled prompt of this kind (its events) that is not open
    (`waiting` of the session sid, or a prompt that still waits in another session): log a
    trivial answer, and cancel the open driver question of a decision that gave up, since its
    prompt is closed. The results, one dict for each decision that changed."""
    if decide.flow_quiet(flow):
        return []
    skip = handled_key(sid, waiting) if waiting else None
    events = {kind.event, kind.review_event} - {None}
    done = []
    for key, ref in sorted(((rec or {}).get('handled') or {}).items()):
        if key == skip or not decide.REF_RE.fullmatch(str(ref)) or still_open(key) \
                or decide.read_record(*decide.parse_ref(ref)).get('event') not in events:
            continue
        view = decide.advance(ref)
        if view.get('state') != 'settled':
            continue
        if view.get('outcome') == 'answered' and not logged(flow, decision=ref, trivial=True):
            log_trivial(flow, view)
            done.append({'did': 'answered', 'key': key, 'ref': ref})
        elif view.get('outcome') == 'asked' and decidejob.draft_review(view['event'], view['subject']):
            remember(flow, rec, key, view['qid'])
        elif view.get('outcome') == 'gave-up':
            q = find_question(flow, view.get('driver_question'))
            if q is not None and flows.unanswered(q):
                questions.cancel(flow, 'the prompt of the decision is closed', qid=q['qid'])
                done.append({'did': 'cancelled', 'key': key, 'ref': ref, 'qid': q['qid']})
    return done
