"""The batch of change requests of a running run, or of a plan that is ready (Story 13).

The router (`changeapply.route`) gives these two paths to this module. One batch takes all open
changes of the story, so the run stops once. Each change gets its own decision and its own commit:

    to_run ──► stop after the task ──► `stopped` ──┐
               (phase stopping)                    │ phase revising, for each change in id order
    to_plan_ready (no run started yet) ────────────┤
                                                   ▼
        copy the plan ──► decision `plan-change` ──► check ──► commit of the plan path only
                                │ gave up              │ lost work, or a plan that fails
                                ▼                      ▼
                          the plan comes back from the copy, and the change is REFUSED

    all changes settled: a ready plan ends the batch, and a stopped run goes on to the phase
    committed: `changeresume` resumes it once and writes the last line of each change

Note: a pass does what it can and waits with no model. `conductor.json` keeps how far the batch is
(`conductrec.change`: `phase`, `session`, `done`, `refs`, `answered`), so a conductor that starts
again goes on at the same change.

A simple flow (Story 15) uses the same two paths for its one story. Its run has its own branch, so
the first path is the same. Before the run, the plan is in the checkout of the user, on the base
branch. So `to_plan_ready` makes no commit there (`Work.commits`): `simpledecide` starts the batch,
it ends in the phase committed, and `conductsimple` checks the plan and asks the implement question
again.

Rules:
- Each effect is found before it is made. The stop: the state, the inbox and the log of the session
  (`stop_sent`). The decision: its ref in `refs`, else the newest one of the same plan after `last`
  (all changes of a story share one subject, also the rounds of `Revise the plan` of a simple flow:
  `begin` puts the newest one into `last`). The commit: its message (`made_before`).
- A stop that somebody else queued is the stop of the user: no batch starts, and the conductor asks
  its `run-stopped` question. A run that the user stops at once, or after its task, ends the batch
  too. A change that ends a batch this way stays open for the run that the user resumes.
- The run ended first: `run-finished`. A run that fails belongs to `conductfail`, and the change
  goes to the run that replaces it.
- Somebody resumed or started the run in the middle of the revision (`changeresume.replaced_by`, and
  `run_started` for a ready plan): the copies are old, so the batch and its decision end
  (`start_over`, `abandon`). The run has the committed changes, and a new batch takes the others.
- A prompt of the runner gets its queue question here too (`conductprompt.ask_run`): the batch owns
  the story, so `conductstory` does not see it.
- Ticked work with no commit refuses the change (`uncommitted`) before any model starts: the commit
  of the plan would hide that work from the check of `resume`. No copy comes back then: one of an
  earlier stop would remove the ticks of the run.
- The copy of the plan (`copy_of`) is in the flow folder and in the state mirror. The conductor
  compares the revised plan with it (`changecheck.problem_of`). Each refusal puts the copy back;
  with no copy, the plan of the last commit comes back (`restore`).
- A batch that ends early (`abandon`, `start_over`) waits while its model may still run: that model
  could write over the plan that comes back. The next pass tries again.
- The model asked: its queue question waits, and the answer starts one more decision that applies
  it. A second question, no answer or the answer `Drop the change` refuses the change.
- `gave-up` cancels the driver question of the decision and refuses the change: the run goes on,
  and the user can ask for the change again. `unchanged` is `no-edit`, and a plan that fails its
  check is `plan-check`. A decision that a kill stopped before its model ran starts again.
- The task number of a change comes from the diff of the plan (`changecheck.changed_task`), never
  from a text.
- No step makes a fetch, a pull, a rebase or a merge.

Layer: it imports `changecheck`, `changeresume`, `changes`, `common`, `conductfail`, `conductheal`,
`conductprompt`, `conductrec`, `control`, `decide`, `decidejob`, `designmove`, `flows`, `guard`,
`simplestory`, `uncommitted`, `watch`, `watchdog` and `worktree`. `changeapply` imports it,
`simpledecide` for the decision of a revision and the start of a batch (`find_decision`, `start`,
`begin`, `run_started`), and `conductsimple` for its end (`release`).
"""
from pathlib import Path
from typing import NamedTuple

from . import (
    changecheck, changeresume, changes, common, conductfail, conductheal, conductprompt, conductrec,
    control, decide, decidejob, designmove, flows, guard, simplestory, uncommitted, watchdog,
    worktree)
from .changeresume import end_decisions, release
from .simplestory import name_of, SIMPLE_ID
from .watch import answer_pending

EVENT = 'plan-change'
COPIES = 'changes'  # <flow folder>/changes/<change id>/<story id>.md: the plan before the change
MESSAGE = 'docs(plan): apply change request {ref} to {name}'  # the name: `story 3`, `the flow`
DROP = 'Drop the change'  # an answer to the question of the model that refuses the change
STOP_REASON = 'the run stops for the change requests '  # then the ids of the batch
NO_MODEL_RAN = ('interrupted', 'quiet')  # a decision that ended before its model started
GAVE_UP = {'unchanged': 'no-edit', 'plan': 'plan-check'}  # problem of a decision: reason class
PLAN_GONE = 'the plan file of the story is gone'
# test-only: the plan is revised and has no commit yet; its commit is made and not recorded
CRASH_POINTS = ('change.revised', 'change.committed')

note = conductprompt.note


class Work(NamedTuple):
    """The plan that the changes of one story go into."""
    flow: str
    sid: str
    wt: str     # the worktree of the story
    rel: str    # the plan file, relative to wt
    run: bool   # a stopped run waits for this plan

    @property
    def path(self):
        return Path(self.wt) / self.rel

    @property
    def subject(self):
        return {'story': self.sid, 'file': self.rel}

    @property
    def commits(self):
        """False for the plan of a simple flow with no run yet: it is in the checkout of the user,
        on the base branch. The run commits it on its own branch."""
        return self.run or self.sid != SIMPLE_ID

    def ref(self, cid):
        return changes.ref_of(self.flow, cid)


def work_of(flow, sid, step, story, run):
    """The `Work` of the story, or None when it has no worktree or no plan in it. The runner follows
    a plan that a model gave the other date form, so the file can have that name. That name can be a
    link too, so it gets the check of the first one: no file of another folder is the plan. The run
    of a simple flow has the plan where `simplestory.plan_path` finds it. With no run, its plan
    stays the file of the story record, also one that the user gave from another folder."""
    wt, plan = step.get('worktree'), story['plan_file']
    if sid == SIMPLE_ID:
        if not run:
            return Work(flow, sid, wt, plan, False) if wt and plan else None
        plan = step.get('plan')
    rel = conductheal.inside(wt, plan) if wt and Path(wt).is_dir() else None
    if not rel:
        return None
    names = [conductheal.inside(wt, path.as_posix())
             for path in uncommitted.with_other_date(Path(rel))]
    found = next((name for name in names if name and (Path(wt) / name).is_file()), rel)
    return Work(flow, sid, wt, found, run)


# the paths of the router -----------------------------------------------------------------------

def to_run(conductor, info, sid, left):
    """RUN: one step of the batch of a running run. left: the open changes of the story, oldest
    first."""
    flow, step = conductor.flow, simplestory.step_of(info, sid)
    rec = conductrec.read(flow)
    entry, story = conductrec.change(rec, sid), conductrec.story(rec, sid)
    work = work_of(flow, sid, step, story, True)
    if entry['phase'] is None:
        stop_run(flow, sid, guard.newest(story['run_session'] or step['session']), left, work)
    elif entry['phase'] == 'stopping':
        wait_stop(flow, sid, left, entry, rec)
    elif entry['phase'] in changeresume.PHASES:
        changeresume.resume_run(flow, sid, step, story, entry, left, work)
    elif changeresume.replaced_by(flow, sid, entry['session']):
        start_over(work, flow, sid, entry, left)
    elif revise(work, flow, sid, left):
        conductrec.update_change(flow, sid, phase='committed')


def to_plan_ready(conductor, info, sid, left):
    """PLAN_READY: the plan is final and no run started, so there is no stop and no resume. The
    conductor starts the run after the batch. A simple flow asks its implement question again
    first: `conductsimple` ends the batch then."""
    flow, step = conductor.flow, simplestory.step_of(info, sid)
    rec = conductrec.read(flow)
    entry, story = conductrec.change(rec, sid), conductrec.story(rec, sid)
    if story['stage'] != 'run' and sid != SIMPLE_ID:
        return  # its plan check comes first, in this pass
    work = work_of(flow, sid, step, story, False)
    if entry['phase'] is None:
        begin(flow, sid, left, 'revising', None, work)
    elif run_started(flow, sid, step, story):  # by hand
        start_over(work, flow, sid, entry, left)
        return
    if not revise(work, flow, sid, left):
        return
    if sid == SIMPLE_ID:
        conductrec.update_change(flow, sid, phase='committed')
    else:
        release(flow, sid)


def run_started(flow, sid, step, story):
    """True when a run of this plan started, so the plan can have its ticks. The state of the story
    is not enough: a run starts before its mark `running`, and it can fail or merge after it."""
    return step.get('state') == 'running' \
        or bool(conductfail.newer_run(flow, sid, story['plan_session'] or ''))


def abandon(flow, sid, step, story, entry, left):
    """The batch ends before its last step (the flow or the story leaves its run): a change that is
    not in the plan yet leaves no half edit in it, and no model that goes on. Returns the changes
    that are still open. None: the old model may still run and write the plan, so nothing is put
    back, and the caller keeps the batch and tries again."""
    session, work = entry['session'], work_of(flow, sid, step, story, bool(entry['session']))
    hidden = find_decision(work, entry['last']) if work else None  # a kill left it out of `refs`
    if not end_decisions(flow, sid, open_decisions(work, entry, left)):
        return None
    # the changes go into the plan one by one, so only the first one that waits can be half done
    half = next((view['id'] for view in left if view['id'] not in entry['done']), None)
    begun = half is not None and bool(hidden or half in entry['refs']) \
        and not (work and made_before(work, half))
    if changeresume.replaced_by(flow, sid, session) if session \
            else run_started(flow, sid, step, story):
        # a run of the user works on the plan: the copy would remove its ticks
        left = changeresume.applied(flow, sid, entry, left)
    elif begun and work:
        restore(work, half)
    if begun:
        forget(work, flow, sid, entry, [half])
    return left


def forget(work, flow, sid, entry, ids):
    """The decisions of the changes ids ended with no result: a later batch starts new ones."""
    last = find_decision(work, None) if work else None  # also one that the record never had
    refs = {cid: ref for cid, ref in entry['refs'].items() if cid not in ids}
    conductrec.update_change(flow, sid, refs=refs, last=last or entry['last'])


# the batch ---------------------------------------------------------------------------------------

def begin(flow, sid, left, phase, session, work):
    """Start the batch of the changes left. Each decision of the plan that is there now is older
    than the batch, so it belongs to none of its changes (`last`)."""
    last = find_decision(work, None) if work else None
    conductrec.update_change(flow, sid, batch=[view['id'] for view in left], phase=phase,
                             session=session, done=[], **({'last': last} if last else {}))
    for view in left:
        mark_applying(flow, sid, view)


def open_decisions(work, entry, left):
    """The refs of the decisions of the changes that are not in the plan yet, also of one that a
    kill left out of the record."""
    refs = [entry['refs'].get(view['id']) for view in left if view['id'] not in entry['done']]
    hidden = find_decision(work, entry['last']) if work else None
    return [ref for ref in (*refs, hidden) if ref]


def start_over(work, flow, sid, entry, left):
    """A run that somebody else started or resumed in the middle of the revision works on the plan
    now, so the copies are old: one that comes back would remove its ticks. End the batch. The run
    has each change that is committed. A new batch takes each other one, from the plan of the next
    stop. While an old model may still run, the next pass tries again."""
    if not end_decisions(flow, sid, open_decisions(work, entry, left)):
        return
    waiting = []
    for view in left:
        cid = view['id']
        made = made_before(work, cid) if work else None
        if made or cid in entry['done']:
            task = (view['stories'].get(sid) or {}).get('task')
            changes.mark(flow, cid, 'applied', sid, task=task or made and task_in(work, cid, made))
        else:
            waiting.append(cid)
    forget(work, flow, sid, entry, waiting)
    release(flow, sid)


def mark_applying(flow, sid, view, task=None):
    """The line `applying` of the change for the story, once. With a task, the plan has it."""
    now = view['stories'].get(sid) or {}
    if (now.get('state'), now.get('task')) != ('applying', task):
        changes.mark(flow, view['id'], 'applying', sid, task=task)


# the stop of the run -----------------------------------------------------------------------------

def stop_run(flow, sid, session, left, work):
    """Start a batch: the run stops after its task. The record comes first, so a kill before the
    stop never leaves a stopped run that nobody owns."""
    sdir = conductprompt.session_folder(session)
    if conductheal.state_of(session).get('stop_after') or watchdog.stop_request(sdir):
        return  # the user stops this run: the changes wait for its resume
    begin(flow, sid, left, 'stopping', session, work)
    send_stop(flow, sid, session, stop_reason(conductrec.read(flow), sid))


def stop_reason(rec, sid):
    return STOP_REASON + ', '.join(conductrec.change(rec, sid)['batch'])


def send_stop(flow, sid, session, reason):
    try:
        control.stop_session(conductprompt.session_folder(session), after_task=True,
                             by='autopilot', reason=reason)
    except conductheal.FAILED_STARTS:
        return  # it ended, or another command moves it: the next pass looks again
    note(flow, f'the run {session} of {name_of(sid)} stops after its task', reason)


def stop_sent(session, st, reason):
    """True when the stop of this batch is queued in the session, or when the session took it. So a
    stop that the user cancelled after that is not sent again."""
    sdir = conductprompt.session_folder(session)
    return bool(st.get('stop_after')) or watchdog.stop_request(sdir) or any(
        (d.get('by'), d.get('reason')) == ('autopilot', reason)
        for d in common.read_jsonl(sdir / 'decisions.jsonl'))


def wait_stop(flow, sid, left, entry, rec):
    """Follow the run to its stop."""
    session = guard.newest(entry['session'])
    if session != entry['session']:  # the watchdog or the user resumed it
        conductrec.update_change(flow, sid, session=session)
    st = conductheal.state_of(session)
    status = st.get('status')
    if status == 'stopped' and st.get('stopped_after') and not changeresume.user_stopped(session):
        conductrec.update_change(flow, sid, phase='revising')
        note(flow, f'the run {session} of {name_of(sid)} stopped after its task',
             'its plan gets the change requests now')
        return
    if status in ('stopped', 'failed'):  # the user stopped it, or `conductfail` owns it
        release(flow, sid)
        return
    if status == 'done':
        for view in left:
            changes.refuse(flow, view['id'], 'run-finished',
                           'the run ended before it came to the stop after its task', story=sid)
        release(flow, sid)
        return
    if status == 'waiting' and not answer_pending(conductprompt.session_folder(session), st):
        conductprompt.ask_run(flow, session, st.get('waiting') or {}, rec)
    reason = stop_reason(rec, sid)
    if not stop_sent(session, st, reason):
        send_stop(flow, sid, session, reason)


# the revision of the plan ------------------------------------------------------------------------

def revise(work, flow, sid, left):
    """Bring each open change into the plan, in id order. True when no change waits any more. A
    change that came after the stop joins the batch."""
    entry = conductrec.change(conductrec.read(flow), sid)
    late = [view for view in left if view['id'] not in entry['batch']]
    if late:
        conductrec.update_change(flow, sid, batch=entry['batch'] + [v['id'] for v in late])
        for view in late:
            mark_applying(flow, sid, view)
    for view in left:
        if view['id'] in entry['done']:
            continue
        if work is None:
            changes.refuse(flow, view['id'], 'plan-check', PLAN_GONE, story=sid)
        elif not change_plan(work, view):
            return False
    return True


def change_plan(work, view):
    """One step of the change view: True when it is in the plan or refused, False when it waits for
    its decision, for an answer of the user or for an active flow."""
    flow, cid = work.flow, view['id']
    if decide.flow_quiet(flow):
        return False
    entry = conductrec.change(conductrec.read(flow), work.sid)
    ref = entry['refs'].get(cid)
    if ref is None:
        ref = find_decision(work, entry['last'])
        if ref is None:
            if not work.path.is_file():
                return refuse(work, cid, 'plan-check', PLAN_GONE, back=False)
            lost = uncommitted.uncommitted_work(work.path) if work.commits else None
            if lost:
                return refuse(work, cid, 'uncommitted', ', '.join(lost['tasks'])
                              + ' has all its boxes ticked but no commit', back=False)
            # a decision that a kill hid is found above, so no model changed this plan yet
            common.atomic_write(copy_of(work, cid), work.path.read_bytes())
            ref = start(work, view, entry['answered'].get(cid))
        if ref is None:
            return False  # the flow is quiet now
        conductrec.update_change(flow, work.sid, refs=dict(entry['refs'], **{cid: ref}), last=ref)
    found = decide.advance(ref)
    if found.get('state') != 'settled':
        return False
    if found.get('outcome') == 'asked':
        return asked(work, view, entry, found)
    if found.get('outcome') == 'gave-up':
        return gave_up(work, view, entry, found)
    return take(work, view)


def find_decision(work, last):
    """The ref of the newest `plan-change` decision of the plan after the decision last, or None.
    Each change of a story has the same subject, so an older one belongs to another change."""
    return conductprompt.newest_decision(work.flow, EVENT, work.subject,
                                         decide.parse_ref(last)[1] if last else None)


def start(work, view, answer=None):
    """Start the decision of the change in the worktree of the story: its ref, or None when the
    flow is quiet. answer: (question, answer of the user) of the decision before it."""
    with decide.in_folder(work.wt):
        found = decide.start(work.flow, EVENT, event_text(work, view, answer), work.subject)
    if found is None:
        return None
    note(work.flow, f"decision {found['ref']} brings the change {work.ref(view['id'])} into the "
                    f'plan of {name_of(work.sid)}', 'a change request of the user',
         decision=found['ref'])
    return found['ref']


def event_text(work, view, answer=None):
    """The event text of the job: the ids, what to do and the change of the user in a fence. The
    change text has at most `changes.TEXT_CHARS` characters, so the job keeps all of it."""
    mark = decidejob.fence(view['text'])
    lines = [f"The user asked for a change of {name_of(work.sid)} (change request "
             f"{work.ref(view['id'])}). Its plan is {work.rel}.",
             'The run of the story is stopped after a task. It goes on with this plan.' if work.run
             else 'No run of the story started yet.',
             'Revise only this plan file: add a new task, or revise an open task. Keep each '
             'finished task and each checked box.',
             'When a task covers the change already, add one note line under that task and change '
             'no box.',
             'The change that the user wants in the plan:', f'{mark}text', view['text'], mark]
    if answer:
        question, chosen = map(conductprompt.short, answer)
        lines += [f'The last decision asked: {question}', f'The answer: {chosen}',
                  'Apply this answer.']
    return '\n'.join(lines)


def start_again(work, view, entry, old, answer=None):
    """Find or start the decision that follows the decision old; False: the change waits for it.
    Its model starts with the plan as it was before the change. The ref and the answer come into the
    record in one write: a change with an answer there had its question."""
    cid, answers = view['id'], dict(entry['answered'])
    if answer:
        answers[cid] = list(answer)
    ref = find_decision(work, old['ref'])
    if ref is None:
        restore(work, cid)
        ref = start(work, view, answer)
    if ref is not None:
        conductrec.update_change(work.flow, work.sid, refs=dict(entry['refs'], **{cid: ref}),
                                 last=ref, answered=answers)
    return False


def asked(work, view, entry, found):
    """The model asked the user: wait for the answer, then one more decision applies it."""
    cid, qid = view['id'], found.get('qid')
    if cid in entry['answered']:
        drop_question(work, cid, qid)
        return refuse(work, cid, 'no-decision', f"decision {found['ref']} asked a second question")
    q = conductprompt.find_question(work.flow, qid)
    if q is not None and flows.unanswered(q):
        return False
    answer = conductprompt.chosen(q)
    if not answer or answer.strip().lower() == DROP.lower():
        return refuse(work, cid, 'no-decision', f'the user dropped the change ({qid})' if answer
                      else f'the question {qid} of the decision got no answer')
    return start_again(work, view, entry, found, (q.get('question') or '', answer))


def gave_up(work, view, entry, found):
    """The decision gave up. Nobody acts on its driver question: the change is refused, and the
    story goes on with the plan that it had."""
    cid, problem = view['id'], found.get('problem')
    drop_question(work, cid, found.get('driver_question'))
    if problem in NO_MODEL_RAN:
        return start_again(work, view, entry, found, entry['answered'].get(cid))
    reason = GAVE_UP.get(problem, 'no-decision')
    if reason == 'no-edit' and not work.path.is_file():
        reason = 'no-decision'  # the model removed the plan: the check calls this `unchanged` too
    return refuse(work, cid, reason, f"decision {found['ref']} gave up: {problem}")


def drop_question(work, cid, qid):
    changeresume.cancel_question(work.flow, qid, f'the change {work.ref(cid)} is settled')


def take(work, view):
    """The model revised the plan: check it, commit it and write the line of the change. True: the
    change is settled."""
    flow, cid = work.flow, view['id']
    copy, made = copy_of(work, cid), made_before(work, cid)
    if made is None:
        if not copy.is_file():
            return refuse(work, cid, 'lost-work', f'the copy {copy} of the old plan is gone, so '
                          'nothing shows that each finished task is still there'
                          + (': the plan of the last commit is back' if work.commits else ''))
        reason, why = changecheck.problem_of(text_of(copy), text_of(work.path), work.path)
        if reason:
            return refuse(work, cid, reason, why)
        common.crash_point('change.revised')
        try:
            made = commit(work, cid) if work.commits else None
        except flows.FlowError as exc:
            designmove.git(work.wt, 'reset', '-q', '--', work.rel)  # out of the index again
            return refuse(work, cid, 'uncommitted', str(exc))
        common.crash_point('change.committed')
    task = task_in(work, cid, made)
    if work.run:  # `applied` comes with the resume of the run
        mark_applying(flow, work.sid, view, task)
    else:
        changes.mark(flow, cid, 'applied', work.sid, task=task)
    note(flow, f'the plan of {name_of(work.sid)} has the change {work.ref(cid)}'
               + (f': commit {made[:12]}' if made else ''), 'a change request of the user')
    entry = conductrec.change(conductrec.read(flow), work.sid)
    conductrec.update_change(flow, work.sid, done=entry['done'] + [cid])
    return True


def refuse(work, cid, reason, why, back=True):
    """Put the old plan back and refuse the change for the story; True: it is settled. back=False:
    no model saw this plan, and a copy that is there is of an earlier stop of the run. The reason can
    have a heading of the plan or the output of a commit hook, so it is checked for a secret."""
    if back:
        restore(work, cid)
    changes.refuse(work.flow, cid, reason,
                   conductprompt.short(changecheck.safe_reason(why, work.wt)), story=work.sid)
    return True


# the copy of the plan ----------------------------------------------------------------------------

def copy_of(work, cid):
    """The plan as it was before the change."""
    return common.flow_dir(work.flow) / COPIES / cid / f'{work.sid}.md'


def restore(work, cid):
    """Write the copy back when the plan differs from it. The copy is gone: the plan of the last
    commit, because nobody checked the edit of the model. A plan in the checkout of the user stays
    as it is then: the last commit may not have the work of the user."""
    copy = copy_of(work, cid)
    if not copy.is_file():
        if work.commits:
            designmove.git(work.wt, 'checkout', '-q', 'HEAD', '--', work.rel)
        return
    data = copy.read_bytes()
    if not work.path.is_file() or work.path.read_bytes() != data:
        common.atomic_write(work.path, data)


def text_of(path):
    return path.read_bytes().decode('utf-8', 'replace')


def task_in(work, cid, made):
    """The task number of the change: the copy of the old plan against the plan of its commit
    (made), or against the plan now when it has no commit."""
    copy = copy_of(work, cid)
    if not made:
        return changecheck.changed_task(text_of(copy), text_of(work.path))
    code, new = designmove.git(work.wt, 'show', f'{made}:{work.rel}')
    return changecheck.changed_task(text_of(copy), new) if code == 0 and copy.is_file() else None


# the commit --------------------------------------------------------------------------------------

def message_of(work, cid):
    """The fixed commit message. It has the flow and the story: a merged story brings its commits
    to the branch of a later one."""
    return MESSAGE.format(ref=work.ref(cid), name=name_of(work.sid))


def made_before(work, cid):
    """The commit of this change on the branch of the story, or None."""
    if not work.commits:
        return None
    message = message_of(work, cid)
    code, out = designmove.git(work.wt, 'log', '--format=%H%x09%s', '--fixed-strings',
                               f'--grep={message}', 'HEAD', '--', work.rel)
    found = [line.partition('\t') for line in out.splitlines()] if code == 0 else []
    return next((sha for sha, _, subject in found if subject == message), None)


def commit(work, cid):
    """Commit the plan path only; the commit. FlowError when Git refuses. The caller looks for the
    commit of the change first (`made_before`)."""
    designmove.git_ok(work.wt, 'add', '--', work.rel)
    staged, error = worktree.staged_paths(work.wt, [work.rel])
    if staged is None:
        raise flows.FlowError(f'git diff failed in {work.wt}: {error.strip()}')
    if staged:  # else HEAD has this plan: the model made a commit, which its job forbids
        if worktree.without_runner(staged) != [work.rel]:
            raise flows.FlowError(f'the commit would not hold the plan {work.rel} only')
        designmove.git_ok(work.wt, 'commit', '-q', '--only', '-m', message_of(work, cid), '--',
                          work.rel, timeout=120)
    return designmove.git_ok(work.wt, 'rev-parse', 'HEAD')
