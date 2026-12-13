"""The explanation, the implement question and its answers of a SIMPLE flow (Story 15).

`conductsimple` calls `explain` and `follow` for the two stages between the plan and the run. No
run starts before the user agrees: an answer, the timer of the question, or `[timeouts] decide = 0`.

    explain ──► plan-explain-<n>.md, the question `Implement the plan now?` ──► decide
       ▲                                                                          │
       │                 a place ──► the place goes into the record ──► run  ◄────┤
       │                 Stop here ──► the stop path                         ◄────┤
       │                 Revise the plan ──► what must change?               ◄────┘
       │                                          ▼
       └── plan check ◄── fixed ◄── decision `plan-change` ──► asked: the queue question
                                                          └──► gave up: the driver question

Note: each way back to `explain` gives a new round with a new explanation file and a new question.
With `decide = 0` there is no explanation and no question: the stage `decide` takes the recommended
place and writes one log line (`flow next` shows it as a `⏩` line).

Rules:
- The places go into the record (`places`, in the order of the options) before the question is
  added. So an answer means the place that the user saw, also when the checkout changed since.
- A kill can come between `questions.add` and the record write. `asked_before` finds the question
  by its sender, its text and its details file. The file has the number of the round, so a question
  of an older round never matches. A question that is there before the record has any place is of a
  plan that a new one replaced: the round gets the next number, so an old yes starts no run.
- `revise` in the record is the open round: the text of the user, the question for it (`ask`), the
  decision (`ref`), the one before it (`after`) and the answer that a follow-up applies. One write
  opens the round and counts it (`revisions`). A decision starts only when `ref` is empty, after a
  search for one that follows `after`, so a kill starts no second one.
- The revision uses the decision `plan-change` of `changerun`, in the flow repository: no run
  started, so the plan is there. The model asks at most one question. A second one, no answer or
  `Drop the change` ends the round with no change, and the user gets the implement question again.
  `gave-up` waits for the driver question of `decide`.
- The plan check runs again after each round. The callback `check` of `conductsimple` does it and
  closes the round in the same write.
- A change request of the user (`AP change add`, Story 13) comes before the question. `take_changes`
  starts the batch of `changerun` for the open ones, then `changeapply.route` goes on with it: one
  `plan-change` decision and one check for each change. A question that is still open ends first
  (`withdraw`), and the next one has a new number. An answer that came before that counts: the
  change then waits for the next question or the run. After the batch, `conductsimple` checks the
  plan.
- With no usable place there is nothing to recommend: the driver question `NO_PLACE` has no timer,
  and each answer that does not stop the flow looks for a place again.
- A driver question has fixed text with ids only, and no line goes to the owner chat from here.

Layer: it imports `changeresume`, `changerun`, `changes`, `common`, `conductprompt`, `conductrec`,
`conductstory`, `decide`, `epicexplain`, `flows`, `place`, `questions`, `simpleexplain`,
`simplestory`, `timing` and `worktree`. Only `conductsimple` imports it.
"""
from pathlib import Path

from . import (
    changeresume, changerun, changes, common, conductprompt, conductrec, conductstory, decide,
    epicexplain, flows, questions, simpleexplain, timing)
from .place import implementation_place
from .simplestory import SIMPLE_ID, step_of
from .worktree import flow_baseline

NO_PLACE = 'no-place'    # the driver question of a checkout that has no place for the run
REVISED = 'plan-revise'  # the driver question of a revised plan that the runner cannot use
ASKS = {  # why: (options, reason), as `conductstory.ASKS`
    NO_PLACE: ([conductstory.STOP_FLOW, conductstory.TRY_AGAIN],
               'the checkout of the flow has no place for a run now; the flow decision log has the '
               'reason. Correct it, then reply'),
    REVISED: ([conductstory.STOP_FLOW, conductstory.PLAN_AGAIN],
              'the driver never runs a plan that the runner cannot use; a new plan session '
              'starts again'),
}
CHANGE_QUESTION = 'Revision {} of the plan: what must change?'
CHANGE_REASON = ('you chose `Revise the plan`. A decision model puts your answer into the plan, '
                 'then you get a new explanation and the implement question again')
# the words of the user that stop the flow, in an answer with free text
STOPS = (*conductprompt.STOPS, simpleexplain.STOP.lower(), 'stop')
STOP_REASON = 'the user chose `Stop here`: no run started'
FIRST = 'the plan gets these change requests first: '  # then their ids
REVISION = {'text': None, 'ask': None, 'ref': None, 'after': None, 'answer': None}

note = conductprompt.note


def implements_unasked():
    """True with `[timeouts] decide = 0`: no explanation and no implement question. A value that
    nobody can read keeps the built-in time, so the question comes."""
    return timing.load_policy([])['decide']['timeout'] == 0


def quiet(conductor):
    return conductor.result('quiet', reason='the flow is quiet')


def asked_before(flow, text, details=None):
    """The id of the open or answered question of the driver with this text, or None. details: the
    details file that it must have (None: any)."""
    wanted = str(Path(details).resolve()) if details else None
    return next((q['qid'] for q in flows.flow_questions(flow)
                 if q.get('from') == epicexplain.SENDER and q.get('question') == text
                 and q.get('state') in ('open', 'answered')
                 and wanted in (None, q.get('details_file'))), None)


# the place ---------------------------------------------------------------------------------------

def find_place(flow, story, info):
    """Where the run can work now (`AP place`)."""
    return implementation_place(info['repo'], plan=Path(info['repo']) / story['plan_file'],
                                baseline=flow_baseline(flow),
                                force_worktree='--worktree' in (info.get('cli_args') or ()))


def kept(option, info):
    """What the record keeps of a place: the run starts with its `run_args`."""
    return {'option': option['option'], 'run_args': option['run_args'],
            'path': option.get('path'), 'text': simpleexplain.place_text(option, info)}


def no_place(conductor, found):
    """No place can hold the run: the driver question with no recommendation, so with no timer."""
    note(conductor.flow, 'no place can hold the run of the flow', found['why'])
    return conductstory.ask(conductor, SIMPLE_ID, NO_PLACE, asks=ASKS, recommend=None)


def wait_place(conductor, story):
    """Act on the answer to the driver question `NO_PLACE`. The user can also reply with free text
    (`I committed the files`): only a stop word stops the flow, each other answer looks for a place
    again."""
    flow, qid = conductor.flow, story['ask'].get('qid')
    q = conductprompt.find_question(flow, qid)
    if q is not None and flows.unanswered(q):
        return None
    answer = conductprompt.chosen(q)
    if stops(answer):
        return conductor.stop(f'the driver question {qid}: {answer}')
    conductrec.update_story(flow, SIMPLE_ID, ask=None)
    note(flow, 'the conductor looks for a place for the run again',
         f'the driver question {qid} has its answer', question=qid)
    return None


# the stage `explain` -----------------------------------------------------------------------------

def explain(conductor, story, info):
    """Write the explanation of this round and ask the implement question once."""
    flow, n, rel = conductor.flow, story['revisions'] + 1, story['plan_file']
    details = simpleexplain.explain_path(flow, n)
    qid = asked_before(flow, simpleexplain.QUESTION, details)
    if qid and not story['places']:  # a plan that a new one replaced had this round
        conductrec.update_story(flow, SIMPLE_ID, revisions=n)
        return None
    if qid is None:
        if take_changes(flow, story, info):
            return None
        if implements_unasked():  # the time changed after the plan check
            conductrec.update_story(flow, SIMPLE_ID, stage='decide')
            return None
        found = find_place(flow, story, info)
        args = simpleexplain.decide_question(flow, rel, details, found)
        if args is None:
            return no_place(conductor, found)
        simpleexplain.write_explain(flow, rel, n, found)
        conductrec.update_story(
            flow, SIMPLE_ID, explain=str(details),
            places=[kept(option, info) for option in simpleexplain.usable_places(found)])
        if decide.flow_quiet(flow):  # right before: questions.add reopens a done flow
            return quiet(conductor)
        qid = questions.add(**args)['qid']
    conductrec.update_story(flow, SIMPLE_ID, question=qid, stage='decide')
    note(flow, f'asked the implement question {qid}', f'the plan {rel} is ready and {details.name} '
         'explains it', question=qid)
    return None


# the stage `decide` ------------------------------------------------------------------------------

def follow(conductor, story, info, check):
    """The open revision, the place with no question (`decide = 0`), or the answer to the implement
    question. check(rel, done, why): the plan check of the plan rel, then the next round."""
    flow, qid = conductor.flow, story['question']
    if story['revise']:
        return revise(conductor, story, info, check)
    if not qid:
        return None if take_changes(flow, story, info) else take_place(conductor, story, info)
    q = conductprompt.find_question(flow, qid)
    left = plan_changes(flow, story, info)
    if q is not None and flows.unanswered(q):
        return withdraw(flow, qid, left) if left else None
    answer = conductprompt.chosen(q)
    if answer is None:  # cancelled, or its file is gone: nobody agreed to the run
        conductrec.update_story(flow, SIMPLE_ID, question=None, stage='explain',
                                revisions=story['revisions'] + (1 if left else 0))
        note(flow, f'the implement question {qid} ended with no answer',
             f'{FIRST}{ids_of(left)}' if left else 'the conductor asks again', question=qid)
        return None
    if answer == simpleexplain.REVISE:
        if run_by_hand(story, info, flow):
            return hand_run(flow, story, qid)
        open_revision(flow, story, info, (q.get('answer') or {}).get('text'))
        return None
    place = dict(zip(q.get('options') or (), story['places'])).get(answer)
    if place is None:
        return stop_here(conductor, story, qid)
    conductrec.update_story(flow, SIMPLE_ID, place=place, stage='run')
    note(flow, f"the plan {story['plan_file']} runs in {place['text']}",
         f'the answer to the implement question {qid}', question=qid)
    return None


def take_place(conductor, story, info):
    """`decide = 0`: the recommended place with no question, and one log line of it."""
    flow, rel, place = conductor.flow, story['plan_file'], story['place']
    if not implements_unasked():  # the time changed after the plan check: the question comes
        conductrec.update_story(flow, SIMPLE_ID, stage='explain', place=None)
        return None
    if not place:
        found = find_place(flow, story, info)
        if not found['recommended']:
            return no_place(conductor, found)
        place = kept(simpleexplain.usable_places(found)[0], info)
        conductrec.update_story(flow, SIMPLE_ID, place=place)  # first: a restart logs this place
    entry = {'kind': 'decision', 'by': 'auto', 'question': f'Implement {rel}?',
             'text': f"Implement {rel} → implement in {place['text']}", 'reason': timing.NOT_ASKED}
    if not conductprompt.logged(flow, **entry):
        common.log_decision(common.flow_dir(flow), **entry)
    conductrec.update_story(flow, SIMPLE_ID, stage='run')
    return None


def stops(answer):
    return (answer or '').strip().lower() in STOPS


def stop_here(conductor, story, qid):
    """The stop path before the run. The log names the plan and the command that runs it later."""
    rel = story['plan_file']
    note_once(conductor.flow, f'the plan {rel} stays where it is, with no run',
              f'to run it later: AP run --plan {rel}', question=qid)
    return conductor.stop(STOP_REASON)


def note_once(flow, text, reason, **extra):
    """A note that a kill before the next record write does not repeat."""
    if not conductprompt.logged(flow, kind='note', text=text):
        note(flow, text, reason, **extra)


# the change requests -----------------------------------------------------------------------------

def plan_changes(flow, story, info):
    """The open change requests that this plan gets before its run, oldest first. None of them when
    the user started a run by hand: they wait for a safe point of that run."""
    left = changes.pending(flow, SIMPLE_ID)
    return [] if left and changerun.run_started(flow, SIMPLE_ID, step_of(info, SIMPLE_ID), story) \
        else left


def ids_of(left):
    return ', '.join(view['id'] for view in left)


def take_changes(flow, story, info):
    """Start the batch of the open change requests (`changerun`), with no run to stop. True when it
    started: it owns the flow now (`changeapply.owns`)."""
    left = plan_changes(flow, story, info)
    if left:
        changerun.begin(flow, SIMPLE_ID, left, 'revising', None, work_of(flow, story, info))
        note(flow, f"the plan {story['plan_file']} gets change requests before its run",
             f'{FIRST}{ids_of(left)}')
    return bool(left)


def withdraw(flow, qid, left):
    """End the open implement question: it is about a plan with no change. The next pass reads what
    the question is then, since an answer of the user can come first."""
    changeresume.cancel_question(flow, qid, f'{FIRST}{ids_of(left)}')


# one round of `Revise the plan` ------------------------------------------------------------------

def work_of(flow, story, info):
    """The plan of the flow as `changerun` takes it: no run started, so it is in the repository."""
    return changerun.Work(flow, SIMPLE_ID, info['repo'], story['plan_file'], False)


def run_by_hand(story, info, flow):
    """True when the user started a run of the plan by hand: a model must not edit the plan then."""
    return changerun.run_started(flow, SIMPLE_ID, step_of(info, SIMPLE_ID), story)


def hand_run(flow, story, qid=None):
    """A run of the user works on the plan: the revision ends, and the conductor follows the run."""
    conductrec.update_story(flow, SIMPLE_ID, question=None, revise=None, stage='run')
    note(flow, f"the plan {story['plan_file']} has a run that the user started",
         'no model revises a plan that a run uses; the conductor follows the run',
         **({'question': qid} if qid else {}))
    return None


def open_revision(flow, story, info, text=None):
    """Close the implement question and open the next round, in one write. text: what must change;
    None: the user gets a question for it."""
    last = changerun.find_decision(work_of(flow, story, info), None)
    conductrec.update_story(flow, SIMPLE_ID, revisions=story['revisions'] + 1, question=None,
                            revise=dict(REVISION, text=text or None, after=last))


def save(flow, revision, **fields):
    conductrec.update_story(flow, SIMPLE_ID, revise=dict(revision, **fields))


def revise(conductor, story, info, check):
    """One step of the open round."""
    flow, revision = conductor.flow, story['revise']
    if not revision['text']:
        return ask_change(conductor, story, check)
    if not revision['ref']:
        work = work_of(flow, story, info)
        if run_by_hand(story, info, flow):
            # a kill can come after the model started and before `ref` was saved: stop that model too
            lost = changerun.find_decision(work, revision['after'])
            if lost and not changeresume.end_decisions(flow, SIMPLE_ID, [lost]):
                return None  # the old model may still run: the next pass tries again
            return hand_run(flow, story)
        ref = changerun.find_decision(work, revision['after']) or changerun.start(
            work, {'id': f"r{story['revisions']}", 'text': revision['text']}, revision['answer'])
        if ref is None:
            return quiet(conductor)
        save(flow, revision, ref=ref)
        return None
    if run_by_hand(story, info, flow):  # a run came after the model started: it edits no more
        if not changeresume.end_decisions(flow, SIMPLE_ID, [revision['ref']]):
            return None  # the old model may still run: the next pass tries again
        return hand_run(flow, story)
    found = decide.advance(revision['ref'])
    if found.get('state') != 'settled':
        return None
    if found.get('outcome') == 'asked':
        return asked(conductor, story, check, found)
    if found.get('outcome') == 'gave-up':
        return gave_up(conductor, revision, found)
    rel = story['plan_file']
    return check(rel, f"the plan {rel} has its revision {story['revisions']}", REVISED)


def ask_change(conductor, story, check):
    """The user gave no text: ask what must change, once, and take the answer."""
    flow, n, revision = conductor.flow, story['revisions'], story['revise']
    qid = revision['ask']
    if not qid:
        text = CHANGE_QUESTION.format(n)
        qid = asked_before(flow, text)
        if qid is None:
            if decide.flow_quiet(flow):  # right before: questions.add reopens a done flow
                return quiet(conductor)
            details = simpleexplain.explain_path(flow, n)  # the explanation that the user saw
            qid = questions.add(flow, epicexplain.SENDER, text, CHANGE_REASON,
                                'decide', kind='question',
                                details_file=str(details) if details.is_file() else None)['qid']
        save(flow, revision, ask=qid)
        note(flow, f'asked the question {qid}: what must change in the plan', 'the answer `Revise '
             'the plan` came with no text', question=qid)
        return None
    q = conductprompt.find_question(flow, qid)
    if q is not None and flows.unanswered(q):
        return None
    text = conductprompt.chosen(q)
    if stops(text):
        return stop_here(conductor, story, qid)
    if not text:
        return no_change(conductor, story, check, f'the question {qid} ended with no answer')
    save(flow, revision, text=text)
    return None


def asked(conductor, story, check, found):
    """The model asked the user: wait for the answer, then one more decision applies it."""
    flow, revision = conductor.flow, story['revise']
    ref, qid = found['ref'], found.get('qid')
    if revision['answer']:
        why = f'decision {ref} asked a second question'
        changeresume.cancel_question(flow, qid, why)
        return no_change(conductor, story, check, why)
    q = conductprompt.find_question(flow, qid)
    if q is not None and flows.unanswered(q):
        return None
    answer = conductprompt.chosen(q)
    if stops(answer):
        return conductor.stop(f'the answer to the question {qid} of decision {ref}: {answer}')
    if not answer:
        return no_change(conductor, story, check, f'the question {qid} ended with no answer')
    if answer.strip().lower() == changerun.DROP.lower():
        return no_change(conductor, story, check, f'the answer to the question {qid}: {answer}')
    save(flow, revision, ref=None, after=ref, answer=[q.get('question') or '', answer])
    return None


def gave_up(conductor, revision, found):
    """The decision gave up: its driver question gives one more decision or the stop path."""
    flow, ref, qid = conductor.flow, found['ref'], found.get('driver_question')
    q = conductprompt.find_question(flow, qid)
    if q is not None and flows.unanswered(q):
        return None
    if conductprompt.chosen(q) != conductprompt.RETRY:
        return conductor.stop(conductprompt.PLAN.stop_reason)
    save(flow, revision, ref=None, after=ref)
    note(flow, f'a new decision replaces decision {ref}',
         f'the answer to the driver question {qid}: {conductprompt.RETRY}', decision=ref)
    return None


def no_change(conductor, story, check, why):
    """The round ends with no change that the user wants. A model can have changed the plan before
    its question, so the plan gets its check, and the user sees it as it is now."""
    rel = story['plan_file']
    note_once(conductor.flow, f"revision {story['revisions']} of the plan {rel} is dropped", why)
    return check(rel, f'the user gets the implement question for the plan {rel} again', REVISED)
