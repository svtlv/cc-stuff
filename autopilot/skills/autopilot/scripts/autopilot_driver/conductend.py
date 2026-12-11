"""The end of a story and of the epic in the conductor (Story 12): the end rule and the end stages.

`conductstory` calls this module for each story that its run finished, and after each pass. The
end stages need no worker, no chat and no model of their own:

    run done: `ran` ──► publish ──► `ci`: poll ──► `merge`: design merge ──► `done` in flow.json
                          │              │  │                  │                     │
      no request (no gh   │       failed │  │ other            │ conflict            ▼
      or glab): no wait   └─► `merge`    ▼  ▼                  ▼           close: the decision
                              `ci-failed`  question      `merge-conflict`  ended, the cleanup
                              decisions    `ci-other`    decisions         again ──► `ended`

    after the pass ──► all_ended ──► epic: design publish ──► flow `done` ──► finish: record `done`
                                      │        │
                                      │        └─ refused, no request, or a live session: question
                                      └─ a story failed or is blocked: no request, finish

Note: a pass does one step of each story. The next pass after a merge starts the stories that it
made ready (`conductstory`). `epic` runs when each story ended.

Rules:
- A story ended (`ended`) when it is `done`, `failed`, or `blocked` with no `conflicts`. One with
  `conflicts` (`conflicted`) waits for its `merge-conflict` decision.
- A `done` story in an end stage (`merged`) is not at its end yet: the model of `merge-conflict`
  merged it, and its live session keeps the worktree open. So `close` waits for the end of that
  decision, tries the cleanup once more and ends the stage.
- A kill never does a step twice: `publish_run` and `merge_step` are journaled, each pass reads
  `flow.json` again, and a `done` story merges no more. Stage and CI record: one write.
- The merge takes the published commit. A story with another one (a hand-pushed fix), or with a
  publish that did not end (`conductpush.behind`), goes back to `ran`: a publish, its checks.
- The checks belong to the commit and request of the CI record (`sha`, `url`; for a fix, those its
  decision read). `design merge` refuses another one: `recheck` waits for new checks. A failure of
  an older commit needs no fix (`conductci.stale`).
- A conflict that the user merged on the host (`in_epic`): `design merge` ends it, no fix model.
- A newer run of the story replaces the work: the story goes back to the stage `run`. It, a requeue
  and an end with no merge stop the fix model and cancel the open question (`release`).
- With no network, a refused publish or merge asks nothing: a later pass tries it again. Else it, a
  CI result that is no pass and no failure, and the end of a fix cycle get one driver question
  (`ask`, fixed text and ids only). `Try again` resets the cause first and clears the question
  after it. Each other answer runs the stop path.
- The epic step (`epic`) marks the flow `reopened` (`flowdone.keep_open`), then publishes once:
  `flowdone.epic_published` finds an earlier publish of all merges, so only the end of the flow
  is left (`closed`). A live session keeps the flow open, and each pass tries the end again. Its
  question is in the record field `epic` ({pr, ask}), not in `ask`.
- Nothing runs in a quiet or finished flow, and nothing goes through `wake.deliver`.
- `AUTOPILOT_END_STAGES=off` (test only) keeps a story in `ran`. `enabled` honours it for a state
  root in a temp folder only: the variable of a user never stops a real flow.

Layer: it imports `ciwait`, `common`, `conductci`, `conductfix`, `conductpr`, `conductprompt`,
`conductpush`, `conductrec`, `decide`, `epicmerge`, `flowdone`, `flows`, `questions`, `steps` and
`watchdogjob`. Only `conductstory` imports it.
"""
import functools
import os

from . import (
    ciwait, common, conductci, conductfix, conductpr, conductprompt, conductpush, conductrec,
    decide, epicmerge, flowdone, flows, questions, steps, watchdogjob)

SWITCH, STORIES_RAN = 'AUTOPILOT_END_STAGES', 'the stories ran'  # SWITCH: test only; `off`
STAGES = ('ran', 'ci', 'merge')  # the stages of a story after its run
CI, MERGE = conductfix.CI, conductfix.MERGE  # the events, and the `why` of their limit question
STOP_FLOW, TRY_AGAIN = 'Stop the flow', 'Try again'
LOG = 'the flow decision log has the reason'
ASKS = {  # why: the reason of the driver question; the options are the same for each one
    'publish': f'the publish of the story did not end with a pull request to merge; {LOG}',
    'merge': f'design merge refused the story; {LOG}',
    'ci-other': 'the checks did not pass and did not fail, so no fix can start: look at the pull '
                'request; `Try again` reads its checks again',
    CI: f'the limit of the fix attempts for the failed checks is reached; {LOG}',
    MERGE: f'the limit of the fix attempts for the merge conflict is reached; {LOG}',
}
WHYS = tuple(ASKS)  # the driver questions of a story (the field `why` of the question)
FINISH = 'Finish with no pull request'
EPIC_PUBLISH, EPIC_NO_PR = 'epic-publish', 'epic-no-pr'
EPIC_ASKS = {  # why: (options, reason) of the questions of the epic step; a timer takes the first
    EPIC_PUBLISH: ([STOP_FLOW, TRY_AGAIN], 'design publish was refused, or a session of the flow '
                   f'is still live; {LOG}'),
    EPIC_NO_PR: ([FINISH, TRY_AGAIN], 'the integration branch is pushed, and its pull request is '
                 f'not open; {LOG}'),
}
OFFLINE = 'offline'  # no question: the network is off, and the next pass publishes again
NO_EPIC_PR = 'the conductor opens no epic pull request'  # the note of an epic with a story left
NOT_DONE_YET = 'the flow cannot be done yet'  # the note of a refused `flow done`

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

conflicted = flowdone.conflicted  # its `merge-conflict` decision can still merge the story


def ended(step):
    """True for a story that needs no stage any more: done, failed, or blocked with no conflict."""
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
    """The stage `ended`, once. A story with no merge leaves no fix model and no question behind (a
    stop that fails holds no end: the flow log has a note)."""
    if story['stage'] != 'ended':
        why = f"story {sid} is {step['state']}"
        drop_ask(flow, story, why)
        if step['state'] != 'done':
            conductfix.settled(flow, sid, story, why, stop=True)
        conductrec.update_story(flow, sid, stage='ended', ask=None)
        note(flow, f"story {sid} is {step['state']}: the conductor ends its stages",
             'the state of the story in flow.json')


def finish(conductor, info):
    """The end rule: every story ended, so the record is `done` and the process ends. Each late
    story becomes `ended` first, then the note comes: a kill never writes the note twice."""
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


def release(flow, sid, story, why):
    """Story sid leaves its end stages with no merge: its fix model is stopped, and its open
    questions are cancelled. False when the model could not be stopped."""
    drop_ask(flow, story, why)
    return conductfix.settled(flow, sid, story, why, stop=True)


def follow_run(flow, sid, story):
    """True when a newer run of the story replaced the one of the record (`design merge` takes the
    newest run only): the story goes back to the stage `run` with it, with no question and with
    new end-stage fields. A fix model that cannot be stopped holds it until the next pass."""
    newest = epicmerge.last_run(flow, sid)[0]
    if newest in (None, story['run_session']):
        return False
    why = f'the run {newest} replaced the work of story {sid}'
    if not release(flow, sid, story, why):
        return True
    conductrec.update_story(flow, sid, stage='run', run_session=newest, ask=None,
                            **renewed(story))
    note(flow, f'the conductor follows the run {newest} of story {sid}',
         f"it started after the run {story['run_session']}")
    return True


def step_of(flow, sid):
    """The story of flow.json now."""
    return ((flows.load_flow(flow) or {}).get('steps') or {}).get(sid) or {}


# the publish ---------------------------------------------------------------------------------

def publish_stage(conductor, sid, step, story, info):
    """The stage `ran`: publish the run once, then wait for its checks, or merge when there is
    nothing to wait for."""
    flow, session = conductor.flow, story['run_session']
    if conductpush.published(flow, sid, step, session) and not conductpush.unpublished(step):
        problem = conductpush.fast_forward(flow, sid, step)
        if problem:
            return refused(conductor, sid, 'publish', problem)
    if not conductpush.published(flow, sid, step, session) or conductpush.unpublished(step):
        out, problem = conductpush.publish_story(flow, sid, session, step.get('worktree'))
        step = step_of(flow, sid)
        if not problem and not conductpush.published(flow, sid, step, session):
            problem = common.one_line(out.get('skipped')) or 'the publish recorded no request'
        if problem:
            return refused(conductor, sid, 'publish', problem)
        note(flow, f'the conductor published story {sid}', step.get('pr') or out.get('skipped'))
    why = conductci.no_wait(step.get('pr'), step.get('worktree'))
    if why:  # ci=None: no old request for the merge to compare
        conductrec.update_story(flow, sid, stage='merge', ci=None)
        note(flow, f'story {sid} goes on with no CI wait', why)
    else:
        conductrec.update_story(flow, sid, stage='ci',
                                ci=conductci.new(step['pr'], step.get('published_sha')))
        note(flow, f'the conductor waits for the checks of story {sid}', step['pr'])
    return None


# the checks ----------------------------------------------------------------------------------

def ci_stage(conductor, sid, step, story, info):
    """The stage `ci`: at most one lookup in a pass, then the result of the checks."""
    flow = conductor.flow
    if step.get('pr'):  # a later publish can have a new request: it gets its own wait
        story = conductci.begin(flow, sid, step['pr'], step.get('published_sha'))
    url = story['ci']['url']
    result = conductci.poll(flow, sid, story, step.get('worktree'))
    if result is None:
        return None
    if result in ciwait.MERGEABLE:
        return to_merge(flow, sid, step, story, f'the result of its checks: {result}')
    if result != 'failed':
        return ask(conductor, sid, 'ci-other', result)
    if conductci.stale(story['ci'], step.get('published_sha')) and conductfix.idle(story):
        return recheck(flow, sid)  # the failure is of an older commit: no fix
    story = conductrec.story(conductrec.read(flow), sid)  # with the count of the failed checks
    out = fix(conductor, sid, story, CI, {'session': story['run_session'], 'pr': url,
                                          'checks': story['ci'].get('checks')})
    if out not in (conductfix.FIXED, conductfix.USER, conductfix.LATER):
        return out
    # a new CI record goes into the same write as the stage: a kill never leaves the stage `ci`
    # with a fix that counts for later checks. It has the commit and request that the check read
    step, (sha, pr) = step_of(flow, sid), conductfix.checked(flow, sid, story)
    ci = conductci.new(pr or step.get('pr') or url, sha)
    if out == conductfix.FIXED:
        return to_merge(flow, sid, step, story, 'its checks pass now', ci=ci)
    if out == conductfix.LATER:  # slow checks, or no network: the same cycle goes on
        conductrec.update_story(flow, sid, ci=ci)
        note(flow, f'the conductor waits for the checks of story {sid} again',
             'the checks of the fix have no result yet')
        return None
    # the checks of the fix need the user: the next read of them asks `ci-other`
    conductrec.update_story(flow, sid, **dict(renewed(story), ci=ci))
    return None


def to_merge(flow, sid, step, story, why, **fields):
    """The stage `merge` (fields: more fields of the same write), or `ran` for a story `behind`."""
    if conductpush.behind(flow, sid, step, story['run_session']):
        return publish_again(flow, sid, story)
    conductrec.update_story(flow, sid, stage='merge', **fields)
    note(flow, f'story {sid} can merge', why)
    return None


def publish_again(flow, sid, story):
    """Back to the stage `ran`, with new end-stage fields."""
    conductrec.update_story(flow, sid, stage='ran', **renewed(story))
    note(flow, f'story {sid} has a commit that is not published: the conductor publishes it',
         'the merge takes the published commit and its request, so its checks must run first')


def fix(conductor, sid, story, event, facts, gone=None):
    """One step of the fix cycle of the event (`conductfix.handle`): FIXED, USER, LATER, None while
    it waits, or the result of the stop path. gone: True when the user ended the cause."""
    subject = {'story': sid, **({'pr': facts['pr']} if event == CI else {})}
    out = conductfix.handle(
        conductor, sid, story, event, subject,
        functools.partial(conductfix.event_text, event, conductor.flow, sid, facts),
        functools.partial(ask, conductor, sid), gone)
    return None if out == conductfix.WAIT else out


# the merge -----------------------------------------------------------------------------------

def recheck(flow, sid):
    """A publish came after the checks: back to the stage `ci` for the new commit."""
    step, story = step_of(flow, sid), conductrec.story(conductrec.read(flow), sid)
    if not step.get('pr'):  # a publish that a kill stopped before its request ends first
        return publish_again(flow, sid, story)
    new = conductci.new(step['pr'], step.get('published_sha'))
    conductrec.update_story(flow, sid, stage='ci', **dict(renewed(story), ci=new))
    note(flow, f'story {sid} has a new commit: its checks start again', 'old checks do not count')


def merge_now(conductor, sid, ci=None):
    """`design merge` of the published commit: MERGE when it stopped on a conflict, else the result
    of the stage (a refusal asks). ci: the CI record whose commit and request passed its checks."""
    flow, ci = conductor.flow, ci or {}
    out, problem = conductpush.merge_story(flow, sid, ci.get('sha'), ci.get('url'))
    if out.get('changed'):
        return recheck(flow, sid)
    if problem:
        return refused(conductor, sid, 'merge', problem)
    if not out.get('merged'):
        note(flow, f'the merge of story {sid} stopped on a conflict',
             f"{len(out.get('conflicts') or ())} conflict file(s)")
        return MERGE
    ready = ', '.join(out.get('ready') or ())
    note(flow, f'the conductor merged story {sid}',
         f'the next pass starts the ready stories: {ready}' if ready else 'no other story is ready')
    return None  # the next pass closes it


def merge_stage(conductor, sid, step, story, info):
    """The stage `merge`: merge the published commit. A conflict goes to the fix cycle until its
    decision settles. A conflict that the user resolved and published, or merged on the host, merges
    with no decision. The story can be `behind`: a push while a question waits, or a publish of a
    fix that did not end."""
    flow, entry = conductor.flow, conductfix.entry_of(story, MERGE)
    on_host = functools.partial(conductpush.in_epic, flow, step.get('published_sha'))
    if not conductfix.used(entry) and not entry['exhausted']:  # no cycle is open
        hit = conflicted(step) and step.get('conflict_sha') == step.get('published_sha')
        there = hit and on_host()
        # a merge that a kill stopped (`merging`) goes on with its own commit
        if not there and step.get('state') != 'merging' \
                and conductpush.behind(flow, sid, step, story['run_session']):
            return publish_again(flow, sid, story)
        if there or not hit:
            out = merge_now(conductor, sid, None if conflicted(step) else story['ci'])
            if out != MERGE:
                return out
            step = step_of(flow, sid)
    epic = info.get('epic') or {}
    out = fix(conductor, sid, story, MERGE, {
        'session': story['run_session'], 'branch': epic.get('branch'),
        'worktree': epic.get('worktree'), 'conflicts': step.get('conflicts')}, on_host)
    if out == conductfix.FIXED:  # the model merged it: the next pass closes it. Else the epic on
        # the remote has the commit: the user merged it there, or `design merge` stopped after it
        out = merge_now(conductor, sid) if step_of(flow, sid).get('state') != 'done' else None
    return None if out == MERGE else out


def close(flow, sid, step, story):
    """The end of a merged story: its decision model ended, its open question is cancelled, and the
    cleanup gets one more try."""
    why = f'story {sid} is merged'
    if not conductfix.settled(flow, sid, story, why):
        return None  # the next pass looks again
    if not step.get('cleaned') or conductpush.open_op(flow, 'merge', sid):
        out, problem = conductpush.merge_story(flow, sid)
        kept = problem or '; '.join((out.get('cleanup') or {}).get('kept') or ())
        if kept:
            note(flow, f'the cleanup of story {sid} is not complete', kept)
    mark_ended(flow, sid, story, step)
    return None


# the driver questions of the end stages ------------------------------------------------------

def refused(conductor, sid, why, problem):
    """A refused publish or merge: its problem goes to the flow log, and the story asks. With no
    network it asks nothing, and the next pass tries again."""
    if conductpush.offline(conductor.flow, f'{why} of story {sid}', problem):
        return None
    note(conductor.flow, f'the conductor could not {why} story {sid}', problem)
    return ask(conductor, sid, why)


def ask(conductor, sid, why, result=None):
    """Ask the driver question `why` of the story once (an open one with the same text is reused).
    result: the class of `ci-other`."""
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
    """Act on the answer to the driver question of the story. `Try again` resets the cause first (a
    new fix cycle, a new read of the checks) and clears the question after it, so a kill between
    the two repeats the reset. Each other answer runs the stop path."""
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
        conductci.reset(flow, sid, step_of(flow, sid).get('published_sha'))
    conductrec.update_story(flow, sid, ask=None)
    note(flow, f"the answer to the driver question {asked.get('qid')} of story {sid}: {answer}",
         'the conductor goes on', question=asked.get('qid'))
    return None


# the end of the epic -------------------------------------------------------------------------

def epic_text(why, flow):
    """The fixed text of a driver question of the epic step."""
    if why == EPIC_PUBLISH:
        return (f'The conductor of flow {flow} could not publish the epic and finish the flow. '
                'Stop the flow, or try again?')
    return (f'The epic of flow {flow} has no pull request. Finish the flow with no pull request, '
            'or try again?')


def epic(conductor, info):
    """The end of the epic when every story ended: True when the record can be `done`, else the
    result of the pass (None: a question waits)."""
    flow = conductor.flow
    if not enabled():
        return True
    info = flows.load_flow(flow) or info
    left = [sid for sid, step in (info.get('steps') or {}).items() if step.get('state') != 'done']
    if left:
        if not conductprompt.logged(flow, kind='note', text=NO_EPIC_PR):
            note(flow, NO_EPIC_PR, f"these stories are not done: {', '.join(sorted(left))}")
        return True
    if info.get('state') == flows.DONE:
        return True
    if info.get('state') in flows.STOP_STATES:
        return None  # the next pass ends the conductor
    flowdone.keep_open(flow, info)
    saved = (conductrec.read(flow) or {}).get('epic') or {}
    asked = saved.get('ask')
    if not asked and not flowdone.epic_published(info):
        why = open_request(flow, info)
        if why:
            return None if why == OFFLINE else ask_epic(conductor, why)
        info = flows.load_flow(flow) or info
    if flowdone.epic_published(info) and closed(flow, info, saved):
        return True
    if asked:
        return wait_epic(conductor, asked)
    note(flow, 'the epic is published, but its flow is not done',
         f"live sessions: {', '.join(live_sessions(flow)) or 'none'}")
    return ask_epic(conductor, EPIC_PUBLISH)


def live_sessions(flow):
    return [s['session'] for s in flows.flow_sessions(flow) if s['alive']]


def save_epic(flow, **fields):
    """Set fields of the record field `epic`: {pr, ask}."""
    with conductrec.edit(flow) as rec:
        rec.update(epic={'pr': None, 'ask': None, **(rec.get('epic') or {}), **fields},
                   state='running')


def open_request(flow, info):
    """`AP design publish` with the text of `conductpr`: None when the pull request is open, else
    the `why` of the question (OFFLINE: none). It is safe to run again after a kill."""
    try:
        out = steps.publish_epic(flow, body=conductpr.body(flow, info))
    except conductpush.REFUSALS as exc:
        problem = conductprompt.problem_of(exc, '')
        if conductpush.offline(flow, 'publish of the epic', problem):
            return OFFLINE
        note(flow, 'the conductor could not publish the epic', problem)
        return EPIC_PUBLISH
    pr, skipped = out.get('pr'), common.one_line(out.get('skipped'))
    if not pr:
        if conductpush.offline(flow, 'publish of the epic', skipped):
            return OFFLINE
        note(flow, 'the publish of the epic opened no pull request', skipped)
        return EPIC_NO_PR
    note(flow, 'the conductor published the epic pull request',
         f"{pr['url']}: {skipped}" if skipped else pr['url'])
    return None


def closed(flow, info, saved):
    """True when the published epic has a `done` flow: `design publish` closed it, or this call
    does, because its last live session ended. The open question of the epic step goes then.
    saved: the record field `epic`."""
    if saved.get('pr') != info['epic']['pr']:
        save_epic(flow, pr=info['epic']['pr'])
    if info.get('state') != flows.DONE:
        if live_sessions(flow):
            return False  # no write of flow.json in each pass
        with flows.edit_flow(flow) as fresh:
            if not flowdone.close_epic(fresh):
                return False
    if saved.get('ask'):
        drop_ask(flow, saved, 'the flow is done')
        save_epic(flow, ask=None)
    return True


def ask_epic(conductor, why):
    """Ask the driver question `why` of the epic step once; its id goes to the record."""
    flow, (options, reason) = conductor.flow, EPIC_ASKS[why]
    with flows.edit_flow(flow) as info:
        # an active flow with its request counts as finished: nothing would wake the chat for the
        # question, and no watchdog would start a lost conductor that waits for the answer
        if info.get('state') not in flows.QUIET_STATES and flowdone.flow_finished(info):
            info['reopened'] = common.now()
    qid = conductprompt.driver_question(flow, epic_text(why, flow), options, reason,
                                        about=' of the epic')
    if qid is None:
        return conductor.result('quiet', reason='the flow is quiet')
    save_epic(flow, ask={'qid': qid, 'why': why})
    return None


def wait_epic(conductor, asked):
    """Act on the answer to the question of the epic step. Each answer that is no option here runs
    the stop path."""
    flow, qid = conductor.flow, asked.get('qid')
    q = conductprompt.find_question(flow, qid)
    if q is not None and flows.unanswered(q):
        return None
    answer = conductprompt.chosen(q)
    if answer == FINISH:
        return finish_flow(flow)
    if answer != TRY_AGAIN:
        return conductor.stop(f"the driver question {qid}: {answer or 'no answer'}")
    save_epic(flow, ask=None)
    note(flow, f'the answer to the driver question {qid} of the epic: {answer}',
         'the conductor goes on', question=qid)
    return None


def finish_flow(flow):
    """`flow done` of the user's choice: True, or None while a live session or another open
    question keeps the flow open. The answer stays, so each pass tries it again."""
    try:
        flowdone.done_by_hand(flow)
    except flows.FlowError as exc:
        if not conductprompt.logged(flow, kind='note', text=NOT_DONE_YET):
            note(flow, NOT_DONE_YET, common.one_line(exc))
        return None
    return True
