"""The fix cycle of the end stages (Story 12): the decisions `ci-failed` and `merge-conflict`.

The end stages of a story call `handle` in each pass while the checks of its pull request failed,
or while a conflict stopped its merge:

    handle ──► is an attempt left in this cycle?
                  │ no ──► ask: the limit question of the story (`Stop the flow`, `Try again`)
                  │                                    `Try again` ──► renew: a new cycle
                  ▼ yes
         ┌──► one decision model ──┬─► fixed: FIXED, the driver checked the fix
         │                         ├─► asked: the queue question waits for its answer ──┐
         │                         ├─► gave-up: `Try the decision again` ───────────────┤
         │                         ├─► USER: only the user can change its checks        │
         │                         ├─► LATER: its checks have no result yet. The caller │
         │                         │      reads them again, and then: they failed ──────┤
         │                         └─► a wrong `fixed`: the checks fail again, no merge ┤
         └──────────────────────────── the next attempt ◄───────────────────────────────┘

Note: one attempt is one decision model. Each stop answer runs the stop path of the conductor. The
retry of `decide` for a lost result is inside one attempt and does not count. A fix that the driver
checked and found wrong is a used attempt: the next one starts with no question.

Rules:
- The story record keeps the cycle of each event in `fix` (`conductrec`): the decisions (`refs`),
  the attempts of the cycles before (`base`), the newest answer of the user (`answer`: [question,
  answer]; `answered`: a decision has it in its text) and `exhausted` (the limit question is due).
  The attempts of this cycle are the refs after `base`.
- The subject of an event never changes for a story (and its pull request). So a start looks first
  for a decision with an id above the last ref: a kill between a start and the record write starts
  nothing twice, and a new cycle never takes an old decision as its own.
- `renew` is `Try again` of the limit question. The caller runs it before it clears the question.
  It can run twice with the same effect.
- The flow budget (`decidejob.MAX_FLOW_STARTS`) also ends the cycle: the same limit question.
- A question with no answer (it was cancelled) gives the limit question: no answer can be applied.
- A quiet flow starts nothing, and no decision moves on in it.
- `Try the decision again` first checks the real state again: the checks can pass now (slow checks,
  a fix of the user). Then the cause is gone, and no model starts.
- A model repairs a failed check only. When the checks of a fix wait for a manual job, or the user
  closed the request (`decidecheck.NEEDS_USER`), no attempt starts: USER, and the caller asks.
- Slow checks and a lost network ask no question (`decidecheck.NOT_FINAL`): its timer would stop the
  flow after a good fix. LATER gives the checks back to the CI wait of the caller, in the same
  cycle. A CI record that is newer than the start of the model shows that the caller read them again.
- The user can end the cause: `gone` of the caller. The cycle asks it before each attempt and before
  the limit question, and never while a model runs or a question waits. A stop answer comes first.
- A story that needs no fix any more goes to `settled`: nobody answers the question of its open
  decision. The model of a merged story ends first. A story that a newer run, a requeue or an end
  with no merge took away stops its model: it would commit in the worktree of the new work.
- The event text holds the ids, the counts and the conflict files, for the model only. A driver
  question gets none of it. Nothing goes through `wake.deliver`.

Layer: it imports `conductheal`, `conductprompt`, `conductrec`, `decide`, `decidecheck`,
`decidejob`, `flows` and `questions`. Its caller is `conductend`, which gives its own question
function (`ask`).
"""
from . import (
    conductheal, conductprompt, conductrec, decide, decidecheck, decidejob, flows, questions)

CI, MERGE = 'ci-failed', 'merge-conflict'  # the events; also the `why` of their limit question
ATTEMPTS = 2                   # the decisions of one cycle
# the results of `handle` that are no stop
FIXED, WAIT, USER, LATER = 'fixed', 'wait', 'user', 'later'
ENTRY = {'refs': [], 'answered': False, 'answer': None, 'base': 0, 'exhausted': False}
LIVE = ('starting', 'running', 'lost')  # the states of a decision whose model can still work
MAX_FILES = 20                 # the conflict files that the event text names

note = conductprompt.note


def entry_of(story, event):
    """The cycle entry of the event in the story record, with each field (a new copy)."""
    data = ((story or {}).get('fix') or {}).get(event)
    entry = {**ENTRY, **(data if isinstance(data, dict) else {})}
    return dict(entry, refs=list(entry['refs']))


def save(flow, sid, event, **fields):
    """Set fields of the cycle entry of the event in the story record sid (read again under the
    record lock); the new entry."""
    with conductrec.edit(flow) as rec:
        if not isinstance(rec.get('stories'), dict):
            rec['stories'] = {}
        story = conductrec.story(rec, sid)
        story['fix'] = {**story['fix'], event: dict(entry_of(story, event), **fields)}
        rec['stories'][sid] = story
    return entry_of(story, event)


def used(entry):
    """The attempts of this cycle so far."""
    return len(entry['refs']) - entry['base']


def renew(flow, sid, event):
    """`Try again` of the limit question: a new cycle of ATTEMPTS decisions. The refs stay, so the
    new cycle takes no old decision; the answer of the user stays for its first text."""
    entry = entry_of(conductrec.story(conductrec.read(flow), sid), event)
    return save(flow, sid, event, base=len(entry['refs']), exhausted=False)


def settled(flow, sid, story, why, stop=False):
    """Follow the newest decision of each event to its end and cancel its open question (why): no
    fix is needed any more. False while a decision model runs. A decision that a kill left with no
    ref in the record counts too. stop: stop a model that still runs; then False only when the
    stop failed (the next call tries again), and a check of its fix is not waited for."""
    done = True
    url = (story['ci'] or {}).get('url')
    for event, subject in ((CI, {'story': sid, 'pr': url}), (MERGE, {'story': sid})):
        last = (entry_of(story, event)['refs'] or [None])[-1]
        ref = conductprompt.newest_decision(
            flow, event, subject, after=last and decide.parse_ref(last)[1]) or last
        if ref is None:
            continue
        view = decide.advance(ref)
        if stop and view.get('state') in LIVE \
                and conductheal.stop_old(flow, sid, view['session'], why):
            view = decide.advance(ref)
        if view.get('state') != 'settled':
            done = done and stop and view.get('state') not in LIVE  # `checking`: no model runs
            continue
        qid = view.get('qid' if view.get('outcome') == 'asked' else 'driver_question')
        q = conductprompt.find_question(flow, qid)
        if q is not None and flows.unanswered(q):
            questions.cancel(flow, why, qid=q['qid'])
    return done


def event_text(event, flow, sid, facts, attempt, answer=None):
    """The event text of the job of one attempt. facts: `session` (the published run), then `pr`
    and `checks` ({failed, total}) for CI, or `branch`, `worktree` (of the integration branch) and
    `conflicts` for MERGE. answer: [question, answer] of the user for this attempt."""
    short = conductprompt.short
    lines = [f'This is fix attempt {attempt} of {ATTEMPTS} for story {sid} of flow {flow}.']
    if event == CI:
        checks = facts.get('checks') or {}
        count = f" ({checks['failed']} of {checks.get('total')} checks)" \
            if checks.get('failed') else ''
        lines += [f"The checks of its pull request {facts['pr']} failed{count}.",
                  'Find the cause, fix it in the worktree of the story, run the tests and commit.']
    else:
        files = facts.get('conflicts') or []
        lines += [f"The merge of the story into {facts['branch']} stopped on a conflict. The "
                  f'conflict files ({len(files)}):', *(f'- {short(f)}' for f in files[:MAX_FILES])]
        if len(files) > MAX_FILES:
            lines.append(f'- and {len(files) - MAX_FILES} more')
        lines.append(f"Merge {facts['branch']} into the story branch in the worktree of the story, "
                     'resolve each file, run the tests and commit.')
    lines.append(f"Publish the new commit: AP publish {facts['session']} --step {sid}.")
    if event == MERGE:
        lines.append(f"Then go to {facts['worktree']} and merge the story: AP design merge {sid} "
                     f'--flow {flow}.')
    if answer:
        question, chosen = (short(t) for t in answer)
        lines += [f'The last decision asked: {question}', f'The answer: {chosen}',
                  'Apply this answer.']
    return '\n'.join(lines)


def handle(conductor, sid, story, event, subject, text, ask, gone=None):
    """One step of the fix cycle of the event of story sid. subject: the subject of its decisions;
    text(attempt, answer): the event text of the next one; ask(event): the limit question of the
    story; gone(): True when the user ended the cause, so no attempt is necessary. FIXED (the driver
    checked the fix, or the cause is gone), WAIT, USER (the checks of the fix need the user), LATER
    (they have no result yet), or the result of the stop path."""
    flow = conductor.flow
    entry = entry_of(story, event)
    if decide.flow_quiet(flow):
        return WAIT

    def attempt(**fields):
        if gone and gone():
            return FIXED
        return begin(flow, sid, event, subject, text, ask, dict(entry, **fields))

    if entry['exhausted']:  # the limit question was not asked yet: a kill came first
        return ask(event) or WAIT
    if not used(entry):  # a new cycle: the outcome of the old one does not count
        return attempt()
    view = decide.advance(entry['refs'][-1])
    if view.get('state') != 'settled':
        return WAIT
    if view.get('outcome') == 'fixed':
        return FIXED
    if view.get('outcome') == 'asked':
        return asked(conductor, sid, event, entry, view, ask, attempt)
    if view.get('problem') in decidecheck.NOT_FINAL:
        return attempt() if read_after(story, view) else LATER
    return gave_up(conductor, event, view, attempt)


def checked(flow, sid, story):
    """(commit, request) that the newest `ci-failed` decision read before it checked the fix, or
    the published ones now when no decision has them (the cause went away). A publish after the
    check is no part of it: the merge refuses another commit or another request."""
    ref = (entry_of(story, CI)['refs'] or [None])[-1]
    try:
        rec = decide.read_record(*decide.parse_ref(ref)) if ref else {}
    except decide.DecisionError:
        rec = {}
    if rec.get('sha'):
        return rec['sha'], rec.get('checked_pr')
    step = ((flows.load_flow(flow) or {}).get('steps') or {}).get(sid) or {}
    return step.get('published_sha'), step.get('pr')


def keep_sha(view):
    """Put the commit and the request that a check of the retry read (`sha`, `checked_pr` of the
    view) into the saved decision: `checked` reads them there, so a publish after the check is no
    part of the checked fix."""
    flow, did = decide.parse_ref(view['ref'])
    with decide.record_lock(flow, did):
        rec = decide.read_record(flow, did)
        rec['sha'], rec['checked_pr'] = view.get('sha'), view.get('checked_pr')
        decide.save(rec)


def idle(story):
    """True when no fix attempt of the `ci-failed` cycle can be open: it has no attempt yet, or its
    limit is reached (the last decision is settled then)."""
    entry = entry_of(story, CI)
    return not used(entry) or entry['exhausted']


def read_after(story, view):
    """True when the CI record of the story is newer than the model of the decision: its result
    belongs to the fix."""
    return ((story['ci'] or {}).get('t') or 0) > decidecheck.started(view)


def begin(flow, sid, event, subject, text, ask, entry):
    """Find or start the next attempt and put its ref into the record; entry: the cycle with the
    changes of this step. No attempt or no decision start left: the limit question."""
    if used(entry) >= ATTEMPTS:
        return limit(flow, sid, event, entry, ask,
                     f'the {ATTEMPTS} fix attempts of this cycle are used')
    last = decide.parse_ref(entry['refs'][-1])[1] if entry['refs'] else None
    ref = conductprompt.newest_decision(flow, event, subject, after=last)
    if ref is None:
        if decide.flow_starts(flow) >= decidejob.MAX_FLOW_STARTS:
            return limit(flow, sid, event, entry, ask, 'the flow budget of '
                         f'{decidejob.MAX_FLOW_STARTS} decision starts is spent')
        number = used(entry) + 1
        view = decide.start(flow, event, text(number, entry['answer']), subject)
        if view is None:
            return WAIT  # a quiet flow
        ref = view['ref']
        note(flow, f'decision {ref} handles the event {event} of story {sid}',
             f'fix attempt {number} of {ATTEMPTS}', decision=ref)
    save(flow, sid, event, **dict(entry, refs=entry['refs'] + [ref],
                                  answered=bool(entry['answer'])))
    return WAIT


def limit(flow, sid, event, entry, ask, reason):
    """The end of the cycle: the record is `exhausted` first, so a kill before the question asks
    it in the next pass."""
    save(flow, sid, event, **dict(entry, exhausted=True))
    note(flow, f'no fix attempt is left for the event {event} of story {sid}', reason)
    return ask(event) or WAIT


def asked(conductor, sid, event, entry, view, ask, attempt):
    """The model asked the user: wait for the answer, then put it into the next attempt. A stop
    answer runs the stop path."""
    q = conductprompt.find_question(conductor.flow, view.get('qid'))
    if q is not None and flows.unanswered(q):
        return WAIT
    answer = conductprompt.chosen(q)
    if not answer:
        return limit(conductor.flow, sid, event, entry, ask,
                     f"the question {view.get('qid')} of decision {view['ref']} has no answer")
    if answer.strip().lower() in conductprompt.STOPS:
        return conductor.stop(f"the answer to the question {q['qid']} of decision "
                              f"{view['ref']}: {answer}")
    return attempt(answer=[q.get('question') or '', answer], answered=False)


def gave_up(conductor, event, view, attempt):
    """The decision gave up: wait for its driver question. `Try the decision again` is the next
    attempt, or FIXED when the cause is gone now; each other answer runs the stop path. A fix that
    the driver found wrong has no question: the next attempt starts. Checks that need the user now:
    USER."""
    if view.get('problem') in decidecheck.REFUTED:
        return attempt()
    if view.get('problem') in decidecheck.NEEDS_USER:
        return USER
    q = conductprompt.find_question(conductor.flow, view.get('driver_question'))
    if q is not None and flows.unanswered(q):
        return WAIT
    if conductprompt.chosen(q) != conductprompt.RETRY:
        return conductor.stop(f'{event} decision stopped')
    view = dict(view)
    fixed, problem = decidecheck.check(view, {'outcome': 'fixed'})
    if fixed:
        keep_sha(view)
        return FIXED
    return USER if problem in decidecheck.NEEDS_USER else attempt()
