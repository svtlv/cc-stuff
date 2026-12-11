"""The end of the batch of change requests of a running run (Story 13): the one resume.

`changerun` stopped the run and brought its changes into the plan. `resume_run` goes on from there:

    phase committed ──► a newer run goes on already? ── yes ──────────────────────┐
                                   │ no                                           │
                                   ▼                                              │
                        the inputs of the story? ── no ──► REFUSED                │
                                   │ yes                   `resume-failed` ◄──┐   │
                                   ▼                                          │   │
    phase resuming ──► `control.resume_session` ── refused or failed ─────────┘   │
                                   │ ok                                           ▼
                                   └──────────────────► each change APPLIED with its task

Note: each way ends the batch (`release`). After it the stages of `conductstory` go on: they follow
the new run, or ask the `run-stopped` question for a run that is still stopped. A batch with no
change left (each one was refused) resumes its run too.

Rules:
- The resume is found before it is made: a newer run (`replaced_by`) means that the run goes on
  already, also one that the user resumed or started (`AP run --step`). An open journal of a resume
  (`half_resumed`) is no such proof: its supervisor may not run. `resume_session` finishes it with
  the same session, so there is one run.
- A stop of the user wins (`user_stopped`), also one that comes while the run is stopped for the
  batch: no resume then. The changes of the plan are `resume-failed`, and the user resumes the run.
  The resume waits for no lock: a stop that holds it goes first. The new session has `restart_by`
  (`guard.CHANGES`), so `AP stop` of the old one, the only one that the user knows, stops it.
- The resume starts the same command in the same folder for the same flow and story. Before it,
  `changed_inputs` compares the plan, the folder, the flags, the executor and its command. The plan
  content and HEAD changed on purpose. This costs no session resume: a stop after a task leaves no
  interrupted step. Nothing here makes a commit, a fetch, a pull, a rebase or a merge.
- `control.resume_session` changes the folder of the process, and the conductor does not move: the
  call runs in `decide.in_folder`.
- A batch that ends before its last step ends its decisions too (`end_decisions`): a model that goes
  on would edit the plan of a run at work, and the user would answer a question of nobody.
- A refusal keeps the commit of the change, because the plan has the task already: the run that the
  user resumes does it. Ticked work with no commit is `uncommitted`, each other one
  `resume-failed`. A busy lock or a flow that stops refuses nothing: the next pass looks again.

Layer: it imports `changecheck`, `changes`, `common`, `conductfail`, `conductheal`, `conductprompt`,
`conductrec`, `control`, `decide`, `flows`, `guard`, `journal`, `questions`, `resumematch`,
`sessions`, `simplestory` and `uncommitted`. `changerun` imports it, and `simpledecide` for
`cancel_question`.
"""
import contextlib
import io
import os
from pathlib import Path
import sys

from . import (
    changecheck, changes, common, conductfail, conductheal, conductprompt, conductrec, control,
    decide, flows, guard, journal, questions, resumematch, sessions, uncommitted)
from .simplestory import name_of

PHASES = ('committed', 'resuming')  # the phases of a batch that this module handles
# the resume did not start the run (ValueError: a runner config that nobody can read)
FAILED = (*conductheal.FAILED_STARTS, journal.JournalError, ValueError)
BUSY = (common.LockTimeout, journal.OrphanRunning)  # another command works on the same session
CRASH_POINTS = ('change.resumed',)  # test-only: the run resumed, and no line says so yet


def resume_run(flow, sid, step, story, entry, left, work):
    """One step of the phases `committed` and `resuming`. left: the open changes of the story.
    work: its plan (`changerun.Work`), or None when that is gone."""
    old = entry['session']
    if half_resumed(old) or not replaced_by(flow, sid, old):
        if decide.flow_quiet(flow):  # a start would open a `done` flow again
            return
        if not half_resumed(old) and user_stopped(old):
            refuse(flow, sid, entry, left, 'resume-failed', 'the user stopped the run')
            return
        conductrec.update_change(flow, sid, phase='resuming')
        try:
            reason, problem = start(old, step, story, work)
        except BUSY:
            return
        if reason and decide.flow_quiet(flow):  # a flow that stops refuses each start
            return
        if reason:
            refuse(flow, sid, entry, left, reason, problem)
            return
        common.crash_point('change.resumed')
    applied(flow, sid, entry, left)
    release(flow, sid)
    conductprompt.note(flow, f'the run {replaced_by(flow, sid, old)} of {name_of(sid)} goes on '
                             'after its change requests', f'it follows the run {old}')


def replaced_by(flow, sid, session):
    """The newest run that goes on for the stopped run session: one that resumes it, or a new run of
    the story (`AP run --step`, which has no `restore_from`). None when there is none."""
    newest = guard.newest(session)
    return conductfail.newer_run(flow, sid, session) or (newest if newest != session else None)


def user_stopped(session):
    """True when the last stop in the log of the session is not the one of a batch."""
    stops = [d for d in common.read_jsonl(conductprompt.session_folder(session) / 'decisions.jsonl')
             if str(d.get('text')).startswith(('stop after', 'stop:'))]
    return bool(stops) and stops[-1].get('by') != 'autopilot'


def release(flow, sid):
    """End the batch: the stages of the story go on (`changeapply.owns`). `last` stays, so the next
    decision of the same plan is not taken for one of these."""
    conductrec.update_change(flow, sid, batch=[], phase=None, session=None, done=[])


def end_decisions(flow, sid, refs):
    """Stop the model of each decision of refs and cancel its open questions: the batch ends, and
    nobody follows it any more. False when a model may still run: the caller tries again."""
    why = f'the change requests of {name_of(sid)} left its plan'
    for ref in refs:
        rec = decide.view(decide.read_record(*decide.parse_ref(ref)))
        if not conductheal.stop_old(flow, sid, rec['session'], why):
            return False
        questions.cancel(flow, why, sender=f'decision-{ref}')  # a question of the model
        cancel_question(flow, rec['driver_question'], why)
    return True


def cancel_question(flow, qid, why):
    q = conductprompt.find_question(flow, qid)
    if q is not None and flows.unanswered(q):
        questions.cancel(flow, why, qid=qid)


def in_plan(entry, left):
    """The changes of left that the batch committed."""
    return [view for view in left if view['id'] in entry['done']]


def applied(flow, sid, entry, left):
    """The run goes on with the new plan: each change in it is applied, with the task number that
    its `applying` line has. Returns the changes of left that are still open."""
    for view in in_plan(entry, left):
        changes.mark(flow, view['id'], 'applied', sid,
                     task=(view['stories'].get(sid) or {}).get('task'))
    return [view for view in left if view['id'] not in entry['done']]


def refuse(flow, sid, entry, left, reason, problem):
    """The run stays stopped: refuse each change of its plan and end the batch. The flow log gets
    the problem also when no change is left to refuse."""
    old = entry['session']
    conductprompt.note(flow, f'the run {old} of {name_of(sid)} did not resume after its change '
                             'requests', conductprompt.short(problem))
    for view in in_plan(entry, left):
        changes.refuse(flow, view['id'], reason, f'the plan has the change, but the run {old} did '
                       f'not resume: {conductprompt.short(problem)}', story=sid)
    release(flow, sid)


# the resume --------------------------------------------------------------------------------------

def meta_of(session):
    return common.read_json(conductprompt.session_folder(session) / 'session.json', {}) or {}


def half_resumed(session):
    """True while the journal of a resume of the session is open: a kill stopped the resume, or
    another command works on it."""
    return (conductprompt.session_folder(session) / 'ops' / 'resume.json').exists()


def start(session, step, story, work):
    """`AP resume` of the session in this process, after the check of its inputs. (None, None), or
    the reason class and the problem text of a run that stays stopped. An error of BUSY goes to the
    caller. The inputs of a half resume were checked before it began."""
    meta, out = meta_of(session), io.StringIO()
    try:
        problem = None if meta and half_resumed(session) \
            else changed_inputs(session, step, story, work)
        if problem:
            return 'resume-failed', problem
        with contextlib.redirect_stdout(out), decide.in_folder(os.getcwd()):
            control.resume_session(conductprompt.session_folder(session), meta,
                                   by=guard.CHANGES)
    except BUSY:
        raise
    except FAILED as exc:
        problem = conductprompt.problem_of(exc, out.getvalue())
        if changecheck.may_hold_secret(f'{out.getvalue()}\n{problem}', meta['repo']):
            # it can name a flag of the runner or a heading of the plan: not in the flow log, and not in conductor.log
            problem, out = f'AP resume {session} shows the error', io.StringIO()
        return 'uncommitted' if uncommitted.resume_block(meta) else 'resume-failed', problem
    finally:
        sys.stdout.write(out.getvalue())
    return None, None


def changed_inputs(session, step, story, work):
    """What differs between the stopped session and the run of the story, as one text, or None.

    The story gives the plan (work), the folder and the run (the flags are the ones of its
    command). The configs of now give the executor and its command: `AP resume` takes them from
    there. An older session records no executor, and then nothing says that it changed."""
    meta = meta_of(session)
    if not (meta.get('repo') and meta.get('argv') and meta.get('target')):
        return 'the record of the session is gone'
    if work is None:
        return 'the plan or the worktree of the story is gone'
    found, forms = [], uncommitted.with_other_date(Path(meta['target']))
    if work.rel not in [path.as_posix() for path in forms]:
        found.append(f"the plan of the run is {meta['target']}, not {work.rel}")
    if not (os.path.isdir(meta['repo']) and os.path.samefile(meta['repo'], work.wt)):
        found.append(f"the folder of the run is {meta['repo']}, not {work.wt}")
    run = meta_of(story['run_session'] or step.get('session') or session)
    if (run.get('argv') or [])[1:] != meta['argv'][1:]:  # a flag can be a secret: name none
        found.append('the run has other flags than the run of the story')
    changed = resumematch.executor_change(
        meta, *sessions.runner_of(meta['repo'], meta['argv']))
    if changed:
        found.append(f'the executor changed: {changed}')
    return '; '.join(found) or None
