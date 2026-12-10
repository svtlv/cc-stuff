"""The failed runs of the story stages (Story 11): the `run-failed` decision and the limit rule.

`conductstory` calls `handle` for the run session of a story that ended `failed` and that no
newer run of the story replaced (`newer_run`). Each failed session gets this, once:

    failed run ──► a long limit in the external review, and `rule: skip-review` in the log?
        │              yes: the run of the same plan starts again with
        │                   --external-review-tool=none (`limit_rule` names the new run)
        ▼ no
    decision `run-failed` ──► fixed:   the model resumed the run (AP resume): the conductor
        │                              follows the newer run
        │                 ├─► asked:   the queue question waits; its answer starts one follow-up
        │                 │            decision that holds the answer (a stop answer: stop path)
        │                 └─► gave-up: its driver question: `Try the decision again` starts one
        │                              more, `Stop the story` runs the stop path
        ▼
    no start left: the flow budget is spent, or the retry or the follow-up is used. One driver
    question of the story (`Stop the flow`, `Try again`); `Try again` allows one more start

Note: the conductor takes no decision on a failed run itself. Only the rule of the user restarts
a run with no model; each other case goes to a decision model or to the user.

Rules:
- The story record keeps each failed session in `failed` (`conductrec`): its decision refs, the
  follow-up of an answer (`answered`, `answer`), the retries (`retried`) and the `Try again` of
  the driver question (`grant`). Each start looks for its decision first (a decision of the same
  subject after the last ref), so a kill between a start and the record write starts nothing
  twice.
- An ended session keeps no `skip_external` (`supervisor/restore.py`: the state of a lost
  supervisor only), so a resume would run the external review again. So the limit rule starts the
  run again with the flag, once: a run that the rule started gets `run-failed` when it fails.
- A long limit of another kind also gets `run-failed`: in this mode no chat resumes the run at
  the reset ("Long Limits" in `limits.md`), so the conductor would wait for ever.
- `catch_up` advances the decision of each failed session that a newer run replaced (a resume
  of the user or of the model): its outcome is logged, and its open question (`asked`, or the
  driver question of `gave-up`) is cancelled, since no one acts on its answer now.
- A driver question has fixed text with ids only. Nothing goes through `wake.deliver`.

Layer: it imports `common`, `conductprompt`, `conductrec`, `conductrules`, `decide`,
`decidejob`, `flows`, `guard` and `questions`. Only `conductstory` imports it.
"""
from . import (
    common, conductprompt, conductrec, conductrules, decide, decidejob, flows, guard, questions)

EVENT = 'run-failed'
WHY = 'run-failed'             # the driver question of a story with no decision start left
NO_REVIEW = '--external-review-tool=none'
REVIEW_PHASE = 'external review'
STOPS = ('stop the story', 'stop the flow')  # the answers that run the stop path
STOP_REASON = 'run-failed decision stopped'
ENTRY = {'refs': [], 'answered': False, 'answer': None, 'retried': 0, 'grant': False}
TEXT_CHARS = 300


def note(flow, text, reason=None, **extra):
    common.log_decision(common.flow_dir(flow), kind='note', by='autopilot', text=text,
                        reason=reason, **extra)


def entry_of(story, session):
    """The failed entry of the run session in the story record, with each field (a new copy)."""
    data = ((story or {}).get('failed') or {}).get(session)
    out = {key: list(value) if isinstance(value, list) else value for key, value in ENTRY.items()}
    out.update(data if isinstance(data, dict) else {})
    return out


def save(flow, sid, session, **fields):
    """Set fields of the failed entry of session in the story record sid (read again under the
    record lock); the new entry."""
    with conductrec.edit(flow) as rec:
        if not isinstance(rec.get('stories'), dict):
            rec['stories'] = {}
        story = conductrec.story(rec, sid)
        story['failed'][session] = dict(entry_of(story, session), **fields)
        rec['stories'][sid] = story
    return entry_of(story, session)


def grant(story, session):
    """The `failed` map of the story after `Try again` of its driver question: one more start."""
    failed = dict(story.get('failed') or {})
    failed[session] = dict(entry_of(story, session), grant=True)
    return failed


def long_limit(st):
    """True for a run that handed a long usage limit to the agent (`limit.handled_by = agent`)."""
    return st.get('status') == 'failed' and (st.get('limit') or {}).get('handled_by') == 'agent'


def newer_run(flow, sid, session, metas=None):
    """The newest run session of story sid that started after session (a resume, or a new run of
    the story), or None: `decidecheck.newer_run` checks the same for `fixed`."""
    metas = guard.session_metas() if metas is None else metas
    oldest = guard.age_key(session, metas.get(session))
    found = [name for name, meta in metas.items()
             if meta.get('flow') == flow and meta.get('kind') == 'run'
             and str(meta.get('step')) == str(sid) and guard.age_key(name, meta) > oldest]
    return max(found, key=lambda name: guard.age_key(name, metas[name])) if found else None


def event_text(sid, session, st, answer=None):
    """The event text of a `run-failed` job: the ids, the last error, the limit and the answer of
    the user that the follow-up applies."""
    lines = [f'The run session {session} of story {sid} ended failed.']
    error = common.one_line(st.get('last_error'))[:TEXT_CHARS]
    if error:
        lines.append(f'Its last error: {error}')
    if long_limit(st):
        where = 'external review' if st.get('phase') == REVIEW_PHASE else 'run'
        resets = common.one_line((st.get('limit') or {}).get('resets'))[:TEXT_CHARS]
        lines += [f'It stopped on a long usage limit in the {where} (resets: '
                  f"{resets or 'unknown'}). No chat resumes it at the reset in this mode.",
                  'Ask the user, with the recommendation `resume after the reset`. Never wait in '
                  'the model.']
    lines.append(f'Read its log (AP watch-status {session}). Resume it with AP resume {session} '
                 'when that fixes it, else ask the user one critical question. Never change the '
                 'plan or the code on your own.')
    if answer:
        question, chosen = (common.one_line(t)[:TEXT_CHARS] for t in answer)
        lines += [f'The last decision asked: {question}', f'The answer: {chosen}',
                  'Apply this answer: AP resume, or the fix that it names.']
    return '\n'.join(lines)


def catch_up(flow, rec):
    """Advance the `run-failed` decision of each failed session that a newer run replaced, and
    cancel its open question. The qids that it cancelled."""
    if decide.flow_quiet(flow):
        return []
    done = []
    for sid in sorted(((rec or {}).get('stories') or {})):
        story = conductrec.story(rec, sid)
        for session in sorted(story['failed']):
            refs = entry_of(story, session)['refs']
            if not refs or story['stage'] == 'run' and story['run_session'] == session:
                continue  # no decision, or `handle` follows it
            view = decide.advance(refs[-1])
            if view.get('state') != 'settled':
                continue
            qid = view.get('qid') if view.get('outcome') == 'asked' \
                else view.get('driver_question')
            q = conductprompt.find_question(flow, qid)
            if q is not None and flows.unanswered(q):
                questions.cancel(flow, f'a newer run replaced the failed run {session}', qid=qid)
                done.append(qid)
    return done


def handle(conductor, sid, story, session, st, ask, restart):
    """The failed run session of story sid (`st`: its state). ask(why, session): the driver
    question of the story; restart(extra): start the run of the story again with the extra runner
    flags (its session id, or None). None to go on, else the result of the stop path."""
    flow = conductor.flow
    if long_limit(st) and st.get('phase') == REVIEW_PHASE and story['limit_rule'] != session \
            and conductrules.skip_review(flow):
        return limit_rule(flow, sid, session, restart)
    entry = entry_of(story, session)
    if not entry['refs']:
        return begin(flow, sid, session, st, entry, ask)
    view = decide.advance(entry['refs'][-1])
    if view.get('state') != 'settled' or view.get('outcome') == 'fixed':
        return None  # it runs; or the model resumed the run, and the conductor follows it
    if view.get('outcome') == 'asked':
        return asked(conductor, sid, session, st, entry, view, ask)
    return gave_up(conductor, sid, session, st, entry, view, ask)


def limit_rule(flow, sid, session, restart):
    """`rule: skip-review`: the run of the same plan starts again with no external review."""
    new = restart([NO_REVIEW])
    if new is None:
        return None  # the start failed: the driver question of the story waits
    conductrec.update_story(flow, sid, run_session=new, limit_rule=new)
    common.log_decision(
        common.flow_dir(flow), kind='decision', by='autopilot', session=new,
        text=f'the run {session} of story {sid} failed on a long usage limit in the external '
             f'review: the run {new} starts again with {NO_REVIEW}',
        reason='rule: skip-review (a rule of the user)')
    return None


def begin(flow, sid, session, st, entry, ask, after=None, **fields):
    """Find or start the next `run-failed` decision of the failed session and record its ref.
    after: the decision id that it follows. No start left in the flow budget: the driver
    question."""
    subject = {'story': sid, 'session': session}
    ref = conductprompt.newest_decision(flow, EVENT, subject, after)
    if ref is None:
        if decide.flow_starts(flow) >= decidejob.MAX_FLOW_STARTS:
            note(flow, f'no decision start is left for the failed run {session} of story {sid}',
                 f'the flow budget of {decidejob.MAX_FLOW_STARTS} decision starts is spent')
            return ask(WHY, session)
        view = decide.start(flow, EVENT, event_text(sid, session, st, fields.get('answer')
                                                    or entry['answer']), subject)
        if view is None:
            return None  # a quiet flow
        ref = view['ref']
        note(flow, f'decision {ref} handles the failed run {session} of story {sid}',
             'the run session ended failed', decision=ref)
    save(flow, sid, session, refs=entry['refs'] + [ref], **fields)
    return None


def asked(conductor, sid, session, st, entry, view, ask):
    """The model asked the user: wait for the answer, then start one follow-up decision that
    applies it (a stop answer runs the stop path)."""
    flow = conductor.flow
    q = conductprompt.find_question(flow, view.get('qid'))
    if q is not None and flows.unanswered(q):
        return None
    answer = conductprompt.chosen(q)
    if answer and answer.strip().lower() in STOPS:
        return conductor.stop(f"the answer to the question {q['qid']} of decision "
                              f"{view['ref']}: {answer}")
    if not entry['grant'] and (not answer or entry['answered']):
        return ask(WHY, session)  # no answer to apply, or the follow-up is used
    fields = {'answered': True, 'answer': [q.get('question') or '', answer]} if answer else {}
    return begin(flow, sid, session, st, entry, ask, after=view['id'], grant=False, **fields)


def gave_up(conductor, sid, session, st, entry, view, ask):
    """The decision gave up: wait for its driver question, then start one more decision (`Try
    the decision again`, once) or run the stop path."""
    flow = conductor.flow
    q = conductprompt.find_question(flow, view.get('driver_question'))
    if q is not None and flows.unanswered(q):
        return None
    if conductprompt.chosen(q) != conductprompt.RETRY:
        return conductor.stop(STOP_REASON)
    if entry['retried'] >= decidejob.MAX_STARTS - 1 and not entry['grant']:
        return ask(WHY, session)  # the retry is used
    return begin(flow, sid, session, st, entry, ask, after=view['id'],
                 retried=entry['retried'] + 1, grant=False)
