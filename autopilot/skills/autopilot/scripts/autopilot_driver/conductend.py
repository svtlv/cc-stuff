"""The end of a story and of the epic in the conductor (Story 12): the end rule and the end stages.

`conductstory` calls this module for each story that its run finished, and after each pass. The
end stages need no worker, no chat and no model of their own:

    run done: `ran` ──► publish ──► `ci`: poll ──► `merge`: design merge ──► `done` in flow.json
                          │              │  │                  │                     │
      no request (no gh   │       failed │  │ other            │ conflict            ▼
      or glab): no wait   └─► `merge`    ▼  ▼                  ▼           close: the decision
                              `ci-failed`  question      `merge-conflict`  ended, the cleanup
                              decisions    `ci-other`    decisions         again ──► `ended`

    after the pass ──► all_ended ──► epic (the epic pull request) ──► finish: the record is `done`

Note: a pass does one step of each story. The next pass after a merge starts the stories that it
made ready (`flows.ready_steps` in `conductstory`). `epic` has no work yet.

Rules:
- A story of `flow.json` ended (`ended`) when it is `done`, `failed`, or `blocked` with no
  `conflicts`. A story that is `blocked` with `conflicts` (`conflicted`) waits for its
  `merge-conflict` decision: it keeps its stage, and the flow does not end.
- A `done` story in an end stage (`merged`) is not at its end yet: the model of `merge-conflict`
  merges the story itself, and its live session keeps the story worktree and the flow open. So
  `close` waits for the end of that decision, tries the cleanup once more and ends the stage.
- A kill at any point does nothing twice. `publish_run` and `merge_step` are journaled, and each
  pass reads `flow.json` again: a publish of the newest run that ended (`published`) is skipped,
  and a `done` story merges no more. The stage and the CI record change in one write.
- The merge takes the published commit. A branch with another commit (`unpublished`: a fix that was
  pushed by hand) goes back to `ran`: a publish, and the checks of that commit.
- A newer run of the story (the user resumed it, or started one) replaces the work: the story goes
  back to the stage `run`, and its open question is cancelled.
- A refused publish or merge, a CI result that is no pass and no failure, and the end of a fix cycle
  get one driver question of the story with fixed text and ids only (`ask`). `Try again` resets
  the cause first and clears the question after it. Each other answer runs the stop path.
- Nothing runs in a quiet or finished flow. Nothing goes through `wake.deliver`.
- `AUTOPILOT_END_STAGES=off` (test only) switches the end stages off, so a story stays in `ran`.
  `enabled` honours it for a state root in a temp folder only, as `AUTOPILOT_WATCHDOG`: the
  variable in the environment of a user never stops a real flow at `ran`.

Layer: it imports `ciwait`, `common`, `conductci`, `conductfix`, `conductprompt`, `conductrec`,
`decide`, `epicmerge`, `flowdone`, `flows`, `journal`, `publish`, `questions`, `readiness` and
`watchdogjob`. Only `conductstory` imports it.
"""
import argparse
import contextlib
import functools
import io
import json
import os
import sys

from . import (
    ciwait, common, conductci, conductfix, conductprompt, conductrec, decide, epicmerge, flowdone,
    flows, journal, publish, questions, readiness, watchdogjob)

SWITCH = 'AUTOPILOT_END_STAGES'  # test only: `off` switches the end stages off
STAGES = ('ran', 'ci', 'merge')  # the stages of a story after its run
STORIES_RAN = 'the stories ran'  # the note of the end rule
CI, MERGE = conductfix.CI, conductfix.MERGE  # the events, and the `why` of their limit question
STOP_FLOW, TRY_AGAIN = 'Stop the flow', 'Try again'
LOG = 'the flow decision log has the reason'
ASKS = {  # why: the reason of the driver question; the options are the same for each one
    'publish': f'the publish of the story did not end with a pull request to merge; {LOG}',
    'merge': f'design merge refused the story; {LOG}',
    'ci-other': 'the checks did not pass and did not fail, so no fix can start: look at the pull '
                'request first; `Try again` reads its checks again',
    CI: f'the limit of the fix attempts for the failed checks is reached; {LOG}',
    MERGE: f'the limit of the fix attempts for the merge conflict is reached; {LOG}',
}
WHYS = tuple(ASKS)  # the driver questions of this module (the field `why` of the question)
# what a refused publish or merge raises: `common.die`, a wrong state, a held lock or a lost folder
REFUSALS = (SystemExit, flows.FlowError, common.LockTimeout, journal.JournalError, OSError)

note = conductprompt.note


def ask_text(why, flow, sid, result=None):
    """The fixed text of a driver question of a story: ids and the result class only."""
    text = {
        'publish': f'The conductor of flow {flow} could not publish story {sid}.',
        'merge': f'The conductor of flow {flow} could not merge story {sid}.',
        'ci-other': f'The checks of the pull request of story {sid} of flow {flow} ended with the '
                    f'result `{result}`.',
        CI: f'The checks of the pull request of story {sid} of flow {flow} failed, and no fix '
            'attempt is left.',
        MERGE: f'The merge of story {sid} of flow {flow} has a conflict, and no fix attempt is '
               'left.'}[why]
    return f'{text} Stop the flow, or try again?'


# the end rule --------------------------------------------------------------------------------

def conflicted(step):
    """True for a story of flow.json that a merge conflict blocked: its `merge-conflict` decision
    can still merge it."""
    return step.get('state') == 'blocked' and bool(step.get('conflicts'))


def ended(step):
    """True for a story of flow.json that needs no stage any more: done, failed, or blocked with
    no merge conflict."""
    return step.get('state') in ('done', 'failed', 'blocked') and not conflicted(step)


def merged(story, step):
    """True for a story that is done in flow.json while its record is still in an end stage:
    `close` ends it."""
    return step.get('state') == 'done' and story['stage'] in STAGES and enabled()


def all_ended(info, rec=None):
    """True when every story of the flow ended in flow.json and none waits for `close`. rec: the
    conductor record. A finished flow has no pass over its stories, so it waits for none."""
    found = (info or {}).get('steps') or {}
    if not found or not all(ended(step) for step in found.values()):
        return False
    return flowdone.flow_finished(info) or not any(
        merged(conductrec.story(rec, sid), step) for sid, step in found.items())


def end_stage(flow, sid, story, step):
    """True when the story ended in flow.json; its stage becomes `ended` (once, with a note). A
    story that `close` ends is False."""
    if not ended(step) or merged(story, step):
        return False
    mark_ended(flow, sid, story, step)
    return True


def mark_ended(flow, sid, story, step):
    if story['stage'] != 'ended':
        conductrec.update_story(flow, sid, stage='ended')
        note(flow, f"story {sid} is {step['state']}: the conductor ends its stages",
             'the state of the story in flow.json')


def finish(conductor, info):
    """The end rule: every story ended, so the record is `done` and the process ends. The stage
    of each story that ended after the read of the pass becomes `ended` first. The note comes
    next: a kill before the record write writes it no second time."""
    flow = conductor.flow
    stories = (conductrec.read(flow) or {}).get('stories') or {}
    for sid, step in sorted(((info or {}).get('steps') or {}).items()):
        if sid in stories and ended(step):
            mark_ended(flow, sid, conductrec.story({'stories': stories}, sid), step)
    if not conductprompt.logged(flow, kind='note', text=STORIES_RAN):
        note(flow, STORIES_RAN, 'every story is done, failed or blocked in flow.json')
    conductrec.update(flow, state='done', step='done')
    conductor.leases.end_all()
    conductor.leases.release()
    return conductor.result('done')


# the end stages ------------------------------------------------------------------------------

def enabled(root=None):
    """False only when the test-only switch is `off` and the state root lies in a temp folder."""
    return os.environ.get(SWITCH) != 'off' \
        or not watchdogjob.in_temp(root if root is not None else common.state_root())


def owns(story):
    """True when `visit` runs the story: it has a driver question of this module, or it has no
    question and its run is over. A question of another module stays with that module."""
    if not enabled():
        return False
    asked = story['ask']
    return asked.get('why') in WHYS if asked else story['stage'] in STAGES


def renewed(story):
    """The end-stage fields of a story whose work starts again: no CI record, and a new cycle of
    each event. The old decision refs stay, so the new cycle never takes an old decision as its
    own."""
    fix = {event: {'refs': list(entry.get('refs') or ()), 'base': len(entry.get('refs') or ())}
           for event, entry in story['fix'].items()}
    return {'ci': None, 'fix': fix}


def visit(conductor, sid, step, story, rec, info):
    """One step of a story that `owns` names; None, or the result of the stop path. It reads
    flow.json again: a publish or a merge of another story in this pass can take minutes."""
    flow = conductor.flow
    info = flows.load_flow(flow) or info
    step = (info.get('steps') or {}).get(sid) or step
    if decide.flow_quiet(flow) or flowdone.flow_finished(info):
        return None
    if merged(story, step):
        return close(flow, sid, step, story)
    if ended(step) or follow_run(flow, sid, story):
        return None  # the next pass ends its stages, or follows the newer run
    if story['ask']:
        return wait_ask(conductor, sid, story)
    stage = {'ran': publish_stage, 'ci': ci_stage, 'merge': merge_stage}[story['stage']]
    return stage(conductor, sid, step, story, info)


def follow_run(flow, sid, story):
    """True when a newer run of the story replaced the one of the record (`design merge` takes the
    newest run only): the story goes back to the stage `run` with it, with no question and with
    new end-stage fields."""
    newest = epicmerge.last_run(flow, sid)[0]
    if newest in (None, story['run_session']):
        return False
    why = f'the run {newest} replaced the work of story {sid}'
    conductfix.settled(flow, sid, story, why)
    drop_ask(flow, story, why)
    conductrec.update_story(flow, sid, stage='run', run_session=newest, ask=None,
                            **renewed(story))
    note(flow, f'the conductor follows the run {newest} of story {sid}',
         f"it started after the run {story['run_session']}")
    return True


def step_of(flow, sid):
    """The story of flow.json now."""
    return ((flows.load_flow(flow) or {}).get('steps') or {}).get(sid) or {}


def open_op(flow, kind, sid):
    """True while the journal of this operation of the story is open: a kill stopped it."""
    return any(str(rec.get('key')) == sid
               for rec in journal.open_ops(journal.ops_dir(flow=flow), kind))


# the publish ---------------------------------------------------------------------------------

def publish_story(flow, sid, session, wt):
    """`AP publish <session> --step <sid>` in the story worktree: (its JSON result, the problem or
    None)."""
    args = argparse.Namespace(session=session, step=sid, base=None, mode=None, title=None,
                              body_file=None, draft=False)
    out, result, problem = io.StringIO(), {}, None
    try:
        with contextlib.redirect_stdout(out), decide.in_folder(wt or '.'):
            publish.publish_run(args)
    except REFUSALS as exc:
        problem = conductprompt.problem_of(exc, out.getvalue())
    sys.stdout.write(out.getvalue())
    if problem is None:
        result = json.loads(out.getvalue().strip().splitlines()[-1])
    return result, problem


def published(flow, sid, step, session):
    """True when the last publish of the story ended, for this done run: with a request, or with
    no request tool for the host (`publish.NO_TOOL`). `publish` records the pushed commit before
    it looks for the request, so `published_sha` alone does not show an end."""
    return (step.get('published_session'), step.get('published_status')) == (session, 'done') \
        and bool(step.get('published_sha')) \
        and bool(step.get('pr') or step.get('pr_skipped') == publish.NO_TOOL) \
        and not open_op(flow, 'publish', sid)


def unpublished(step):
    """True when the tip of the story branch is not the published commit. False when Git cannot
    tell."""
    wt = step.get('worktree')
    tip = readiness.branch_tip(wt, step.get('branch')) if wt and os.path.isdir(wt) else None
    return bool(tip) and tip != step.get('published_sha')


def publish_stage(conductor, sid, step, story, info):
    """The stage `ran`: publish the run once, then wait for its checks, or merge when there is
    nothing to wait for."""
    flow, session = conductor.flow, story['run_session']
    if not published(flow, sid, step, session) or unpublished(step):
        out, problem = publish_story(flow, sid, session, step.get('worktree'))
        step = step_of(flow, sid)
        if not problem and not published(flow, sid, step, session):
            problem = common.one_line(out.get('skipped')) or 'the publish recorded no request'
        if problem:
            return refused(conductor, sid, 'publish', problem)
        note(flow, f'the conductor published story {sid}', step.get('pr') or out.get('skipped'))
    why = conductci.no_wait(step.get('pr'), step.get('worktree'))
    if why:
        conductrec.update_story(flow, sid, stage='merge')
        note(flow, f'story {sid} goes on with no CI wait', why)
    else:
        conductrec.update_story(flow, sid, stage='ci', ci=conductci.new(step['pr']))
        note(flow, f'the conductor waits for the checks of story {sid}', step['pr'])
    return None


# the checks ----------------------------------------------------------------------------------

def ci_stage(conductor, sid, step, story, info):
    """The stage `ci`: at most one lookup in a pass, then the result of the checks."""
    flow = conductor.flow
    if step.get('pr'):  # a later publish can have a new request: it gets its own wait
        story = conductci.begin(flow, sid, step['pr'])
    url = story['ci']['url']
    result = conductci.poll(flow, sid, story, step.get('worktree'))
    if result is None:
        return None
    if result in ciwait.MERGEABLE:
        return to_merge(flow, sid, step, story, f'the result of its checks: {result}')
    if result != 'failed':
        return ask(conductor, sid, 'ci-other', result)
    story = conductrec.story(conductrec.read(flow), sid)  # with the count of the failed checks
    out = fix(conductor, sid, story, CI, {'session': story['run_session'], 'pr': url,
                                          'checks': story['ci'].get('checks')})
    if out != conductfix.FIXED:
        return out
    # the failed result belongs to the old commit: a new CI record goes into the same write as the
    # stage, so a kill never leaves the stage `ci` with a fix that counts for later checks
    step = step_of(flow, sid)
    return to_merge(flow, sid, step, story, 'its checks pass after the fix',
                    ci=conductci.new(step.get('pr') or url))


def to_merge(flow, sid, step, story, why, **fields):
    """The stage `merge` after the checks (fields: more record fields of the same write). A branch
    with a commit that no publish recorded goes back to `ran`: its checks must pass first."""
    if unpublished(step):
        conductrec.update_story(flow, sid, stage='ran', **renewed(story))
        note(flow, f'story {sid} has a commit that is not published: the conductor publishes it',
             'the merge takes the published commit, so its checks must run first')
        return None
    conductrec.update_story(flow, sid, stage='merge', **fields)
    note(flow, f'story {sid} can merge', why)
    return None


def fix(conductor, sid, story, event, facts):
    """One step of the fix cycle of the event (`conductfix.handle`): FIXED, None while it waits, or
    the result of the stop path."""
    subject = {'story': sid, **({'pr': facts['pr']} if event == CI else {})}
    out = conductfix.handle(
        conductor, sid, story, event, subject,
        functools.partial(conductfix.event_text, event, conductor.flow, sid, facts),
        functools.partial(ask, conductor, sid))
    return None if out == conductfix.WAIT else out


# the merge -----------------------------------------------------------------------------------

def merge_story(flow, sid):
    """`AP design merge <sid>`, outside the story worktree that its cleanup removes: (its result,
    the problem or None). A `done` story gets only its cleanup again."""
    try:
        return epicmerge.merge_step(flow, sid), None
    except REFUSALS as exc:
        return {}, conductprompt.problem_of(exc, '')


def merge_stage(conductor, sid, step, story, info):
    """The stage `merge`: merge the published commit. A conflict goes to the fix cycle until its
    decision settles. A conflict that the user resolved and published merges with no decision."""
    flow, entry = conductor.flow, conductfix.entry_of(story, MERGE)
    open_cycle = conductfix.used(entry) or entry['exhausted']
    if not open_cycle and not (
            conflicted(step) and step.get('conflict_sha') == step.get('published_sha')):
        out, problem = merge_story(flow, sid)
        if problem:
            return refused(conductor, sid, 'merge', problem)
        if out.get('merged'):
            ready = ', '.join(out.get('ready') or ())
            note(flow, f'the conductor merged story {sid}',
                 f'the next pass starts the ready stories: {ready}' if ready
                 else 'no other story is ready now')
            return None  # the next pass closes it
        step = step_of(flow, sid)
        note(flow, f'the merge of story {sid} stopped on a conflict',
             f"{len(step.get('conflicts') or ())} conflict file(s)")
    epic = info.get('epic') or {}
    out = fix(conductor, sid, story, MERGE, {
        'session': story['run_session'], 'branch': epic.get('branch'),
        'worktree': epic.get('worktree'), 'conflicts': step.get('conflicts')})
    return None if out == conductfix.FIXED else out  # the model merged it: the next pass closes it


def close(flow, sid, step, story):
    """The end of a merged story: its decision model ended, its open question is cancelled, and the
    cleanup gets one more try (a live session of the model kept the worktree)."""
    why = f'story {sid} is merged'
    if not conductfix.settled(flow, sid, story, why):
        return None  # the next pass looks again
    drop_ask(flow, story, why)
    if not step.get('cleaned') or open_op(flow, 'merge', sid):
        out, problem = merge_story(flow, sid)
        kept = problem or '; '.join((out.get('cleanup') or {}).get('kept') or ())
        if kept:
            note(flow, f'the cleanup of story {sid} is not complete', kept)
    if story['ask']:
        conductrec.update_story(flow, sid, ask=None)
    mark_ended(flow, sid, story, step)
    return None


# the driver questions of the end stages ------------------------------------------------------

def refused(conductor, sid, why, problem):
    """A refused publish or merge: its problem goes to the flow log, and the story asks."""
    note(conductor.flow, f'the conductor could not {why} story {sid}', problem)
    return ask(conductor, sid, why)


def ask(conductor, sid, why, result=None):
    """Ask the driver question `why` of the story once (an open one with the same text is reused);
    only this story waits for its answer. result: the class of `ci-other`."""
    flow = conductor.flow
    qid = conductprompt.driver_question(flow, ask_text(why, flow, sid, result),
                                        [STOP_FLOW, TRY_AGAIN], ASKS[why],
                                        about=f' of story {sid}')
    if qid is None:
        return conductor.result('quiet', reason='the flow is quiet')
    conductrec.update_story(flow, sid, ask={'qid': qid, 'why': why, 'session': None})
    return None


def drop_ask(flow, story, why):
    """Cancel the open driver question of the story: nobody needs its answer now."""
    q = conductprompt.find_question(flow, (story['ask'] or {}).get('qid'))
    if q is not None and flows.unanswered(q):
        questions.cancel(flow, why, qid=q['qid'])


def wait_ask(conductor, sid, story):
    """Act on the answer to the driver question of the story. `Try again` resets the cause first: a
    new fix cycle, a new read of the checks. The question clears after it, so a kill between the two
    repeats the same reset. Each other answer runs the stop path."""
    flow, asked = conductor.flow, story['ask']
    q = conductprompt.find_question(flow, asked.get('qid'))
    if q is not None and flows.unanswered(q):
        return None
    answer, why = conductprompt.chosen(q), asked.get('why')
    if answer != TRY_AGAIN:
        return conductor.stop(f"the driver question {asked.get('qid')}: {answer or 'no answer'}")
    if why in (CI, MERGE):
        conductfix.renew(flow, sid, why)
    if why in (CI, 'ci-other'):  # the user can have pushed a fix
        conductci.reset(flow, sid)
    conductrec.update_story(flow, sid, ask=None)
    note(flow, f"the answer to the driver question {asked.get('qid')} of story {sid}: {answer}",
         'the conductor goes on', question=asked.get('qid'))
    return None


# the end of the epic -------------------------------------------------------------------------

def epic(conductor, info):
    """The end of the epic when every story ended: True when the record can be `done`, else the
    result of the pass (None: a question waits). No epic step has work yet."""
    return True
