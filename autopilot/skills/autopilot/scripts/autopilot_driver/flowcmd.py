"""The flow commands: flow start, kind, status, claim, release, stop and cleanup; design check
and step.

`flow kind` records the triage result of a pending flow once. With `driver_steps = on` a flow
that gets its kind (`flow kind`, `flow start --kind simple|complex`) gets its conductor (Stories 4
and 15), started detached through `conductlaunch`. `flow stop` stops a whole flow: the flow becomes
`stopping`, so start_session refuses every new runner launch of it; the runner sessions stop (at
once, or after their current task) and the flow becomes `stopped` when no claim, no runner session
and no Git command of it is left (settle_stop).
"""
import argparse
from pathlib import Path
import time

from . import common
from .common import die, log_decision, now, one_line
from . import (
    changeapply, changes, chataccount, conductlaunch, conductrec, design, gate, journal, questions,
    simplestory, timing, waiting, watchdogjob)
from .cleanup import clean_flow
from .control import stop_session
from .flows import (
    edit_flow, FIRST_STAGE, flow_sessions, FlowError, KINDS, load_flow, new_flow_id, PENDING,
    release, run_flow_command, set_step, start_flow, step_id, with_lease, claim)
from .gitlock import idle_git_lock


def flow_note(flow, text, reason=None, by='autopilot'):
    log_decision(common.flow_dir(flow), kind='note', by=by, text=text, reason=reason)


def set_kind(flow, kind, reason=None):
    """Record the triage result of a pending flow (once): simple (one story) or complex (an epic)."""
    if kind not in KINDS:
        raise FlowError(f"bad kind {kind!r}: use {' or '.join(KINDS)}")
    if interrupted_start(flow, kind):  # a retry after a stop between the kind and the record
        conductor = start_conductor(flow, kind, 'flow-kind')
        out = {'flow': flow, 'kind': kind, 'stage': FIRST_STAGE[kind]}
        return dict(out, conductor=conductor) if conductor else out
    if kind == 'complex' and (load_flow(flow) or {}).get('kind') == PENDING:
        # only a pending flow gets the upgrade error: any other flow gets "already recorded"
        # below. The check runs before the flow lock, as it can start the version process
        refusal = gate.epic_refusal()
        if refusal:
            raise FlowError(refusal)
    with edit_flow(flow) as info:
        if info.get('kind') != PENDING:
            raise FlowError(f"flow {flow} is {info.get('kind')} already: triage records its "
                            'result once')
        info.update(kind=kind, stage=FIRST_STAGE[kind],
                    triage={'kind': kind, 'reason': reason, 't': now(),
                            't_iso': time.strftime('%Y-%m-%dT%H:%M:%S')})
    flow_note(flow, 'triage: ' + ('one story (simple)' if kind == 'simple' else 'an epic (complex)'),
              reason)
    out = {'flow': flow, 'kind': kind, 'stage': FIRST_STAGE[kind]}
    conductor = start_conductor(flow, kind, 'flow-kind')
    return dict(out, conductor=conductor) if conductor else out


def interrupted_start(flow, kind):
    """True for an active flow that has this kind already but no conductor record, with
    `driver_steps` on: the first `flow kind` stopped between its two writes (the kind, then the
    record). The watchdog looks only at flows with a record, so the same call starts the
    conductor now (it is a retry and it changes no kind). A flow of the worker path (autopilot
    2.1.0) has the kind too and no record, but it has stories, claims or sessions: the retry
    starts no conductor there, as a second design would run beside the stories of the first."""
    info = load_flow(flow) or {}
    return (info.get('kind') == kind and kind in KINDS and (info.get('state') or 'active') == 'active'
            and timing.driver_steps(info.get('repo')) and conductrec.read(flow) is None
            and not info.get('steps') and not info.get('workers') and not flow_sessions(flow))


def note_conductor(flow, kind):
    """Write the record `conductor.json` of a flow that gets a conductor (a simple or complex kind
    with `driver_steps` on); no change for a pending flow or the key off. start_conductor calls
    it again: the write is the same."""
    if kind in KINDS and timing.driver_steps((load_flow(flow) or {}).get('repo')):
        conductrec.update(flow)


def start_conductor(flow, kind, by):
    """Start the conductor of a simple or complex flow when `driver_steps` is on in the repository
    of the flow (Stories 4 and 15); its start result, or None (a pending flow or the key off: no
    start and no change).

    The record `conductor.json` and the watchdog come first: a launch that fails, or a process
    that dies before its first record write, is a lost conductor that the watchdog starts again
    (`conductwatch`). So a failed launch is a flow log line and the key `error`, not a failed
    command: the kind of the flow is recorded already."""
    if kind not in KINDS or not timing.driver_steps((load_flow(flow) or {}).get('repo')):
        return None
    note_conductor(flow, kind)
    watchdogjob.session_start(common.flow_dir(flow))
    try:
        started = conductlaunch.start(flow, by)
    except Exception as exc:  # the watchdog starts it on its next check
        problem = f'{type(exc).__name__}: {one_line(exc)}'
        flow_note(flow, 'the conductor did not start: the watchdog starts it again', problem)
        return {'flow': flow, 'by': by, 'method': None, 'pid': None, 'error': problem}
    flow_note(flow, f"started the conductor ({started['method']})", simplestory.DRIVER_RUNS[kind])
    return started


def set_publish_choice(flow, mode, draft=False):
    """Record what the user chose in the chat for the publish of a single run: `publish` reads it
    from flow.json, so a worker that continues the flow after a kill keeps the choice."""
    with edit_flow(flow) as info:
        info['publish_choice'] = {'mode': mode, 'draft': draft}
    flow_note(flow, f'publish choice: mode {mode}' + (', draft' if draft else ''), by='user')
    return {'flow': flow, 'publish_choice': {'mode': mode, 'draft': draft}}


def live_steps(flow):
    """The story ids (None for a session without a story) of the live runner sessions."""
    return {step_id(s['step']) for s in flow_sessions(flow) if s['alive']}


def settle_stop(flow):
    """End what a `stopping` flow has finished: claims whose runner stopped, then the flow.

    A claim ends (`stopped`) when no live runner session of its story is left, and its open
    questions are cancelled. The flow becomes `stopped` when no active claim and no live
    session is left and no command holds git_lock (a design command that passed its stop
    check can still change Git); its last open questions are cancelled then. The change requests
    come first (`refuse_changes`): no later call looks at a `stopped` flow, so a batch whose model
    may still write the plan keeps the flow `stopping`. Returns what changed.
    """
    info = load_flow(flow)
    if not info or info.get('state') != 'stopping':
        return None
    owed = bool(live_steps(flow)) or refuse_changes(flow)
    ended = []
    with idle_git_lock(flow) as idle:
        live = live_steps(flow)
        with edit_flow(flow) as info:
            for label, w in (info.get('workers') or {}).items():
                if w.get('state') == 'active' and step_id(w.get('step')) not in live:
                    w.update(state='stopped', ended=now())
                    ended.append(label)
            left = [k for k, w in (info.get('workers') or {}).items()
                    if w.get('state') == 'active']
            # a killed publish can leave its `gh pr create` at work with no lock held (its journal
            # has the pid): the request would open in a stopped flow
            orphans = idle and not left and not live and any(
                journal.running_children(common.state_root() / 'sessions' / s['session'] / 'ops')
                for s in flow_sessions(flow))
            done = idle and not left and not live and not orphans and not owed
            if done:
                info['state'] = 'stopped'
                info.setdefault('stop', {})['stopped'] = now()
    cancelled = []
    for label in ended:
        cancelled += questions.cancel(flow, f'flow stop: worker {label} stopped', sender=label)
    if done:
        cancelled += questions.cancel(flow, 'flow stop: the flow stopped')
        flow_note(flow, 'the flow stopped', 'flow stop: no worker and no runner session is left')
    return {'ended_claims': ended, 'cancelled': cancelled,
            'state': 'stopped' if done else 'stopping'}


def open_batch(flow):
    """True while a batch of change requests of the flow is in progress."""
    rec = conductrec.read(flow)
    return any(conductrec.change(rec, sid)['phase'] is not None
               for sid in simplestory.story_ids(load_flow(flow)))


def refuse_changes(flow):
    """The open change requests of a flow that stops, also when no conductor is left for them (the
    watchdog skips such a flow). A batch at work: a live conductor ends it in its own pass, and with
    no live one the pass of the router runs here, so no half edit stays in the plan. Else a simple
    flow refuses its changes. True while a batch is not at its end: call it again."""
    info, rec = load_flow(flow), conductrec.read(flow)
    if open_batch(flow):
        if conductrec.alive(rec) or conductrec.locked(flow):
            return True
        try:
            return changeapply.route(argparse.Namespace(flow=flow), rec, info)  # it reads only `flow`
        except common.LockTimeout:
            return True
        except (FlowError, ValueError) as exc:  # a damaged record: it never blocks the stop of the flow
            flow_note(flow, 'the change requests of the flow could not end', one_line(exc))
            return False
    if not simplestory.is_simple(info):
        return False
    reason, why = changes.refusal(info, None)
    for view in changes.pending(flow):
        changes.refuse(flow, view['id'], reason or 'flow-stopping', why, story=simplestory.SIMPLE_ID)
    return False


def stop_flow(flow, after_task=False, by='user', reason=None):
    """`flow stop`: no new runner launch; stop the runner sessions, at once or after their task.

    At once: the open questions are cancelled, every live session stops and every active
    claim becomes `stopped`. After the task: the questions and claims stay, so a worker can
    still answer what its runner needs to reach the task boundary; settle_stop ends each
    claim when its runner session stops.
    """
    with edit_flow(flow) as info:
        if info.get('state') == 'stopped':
            raise FlowError(f'flow {flow} is stopped already')
        info['state'] = 'stopping'
        info['stop'] = {'after_task': bool(after_task), 'by': by, 'reason': reason, 't': now()}
    flow_note(flow, 'flow stop' + (' after the current task' if after_task else ''),
              reason, by=by)
    sessions = []
    for s in flow_sessions(flow):
        if not s['alive']:
            continue
        sdir = common.state_root() / 'sessions' / s['session']
        try:
            sessions.append(dict(stop_session(sdir, after_task=after_task, by=by,
                                              reason=reason or 'flow stop'), step=s['step']))
        except FlowError as exc:
            sessions.append({'session': s['session'], 'step': s['step'], 'error': str(exc)})
    cancelled, stopped = [], []
    if not after_task:
        cancelled = questions.cancel(flow, 'flow stop: the flow stopped at once')
        with edit_flow(flow) as info:
            for label, w in (info.get('workers') or {}).items():
                if w.get('state') == 'active':
                    w.update(state='stopped', ended=now())
                    stopped.append(label)
    settled = settle_stop(flow) or {}
    return {'flow': flow, 'after_task': bool(after_task), 'sessions': sessions,
            'cancelled': cancelled + settled.get('cancelled', []),
            'stopped_claims': stopped + settled.get('ended_claims', []),
            'state': (load_flow(flow) or {}).get('state'),
            'next': 'the conductor stops its sessions; flow next reports when the flow is '
                    'stopped'}


def cmd_flow_start(args):
    repo = common.git_root()
    if not repo:
        die('not inside a git repository')
    task = one_line(args.task)
    if not task:
        die('--task is empty')
    plan = Path(args.plan).resolve() if args.plan else None
    if plan and not plan.is_file():
        die(f'--plan: no such file: {args.plan}')
    # a new flow is new work: before the first change, with the runner flags of the request
    cli_args = list(getattr(args, 'cli_args', ()))
    gate.require_ready(repo, cli_args)
    if args.kind == 'complex':  # before the flow is made: a refusal leaves no flow folder
        gate.require_epic()

    def start():
        # the runner flags of the request: the conductor starts the design session with them
        # `conduct` is the launch intent, in the one write of flow.json: a stop before the
        # record leaves a flow that the watchdog gives a record and a conductor (`conductwatch`)
        intent = {'conduct': True} if args.kind in KINDS and timing.driver_steps(repo) else {}
        flow = new_flow_id()
        if intent:  # the watchdog runs before the flow exists: a stop after the write is recovered
            watchdogjob.session_start(common.flow_dir(flow))
        info = start_flow(args.kind, task, repo, base_branch=args.base, plan=plan, flow=flow,
                          record={'cli_args': cli_args, **intent}, path_rule=True)
        note_conductor(info['flow'], info['kind'])
        # a switch before the first `flow next` is then a switch too
        if info['owner']:
            chataccount.record_chat(info['flow'], info['owner'])
        watchdogjob.session_start(common.flow_dir(info['flow']))  # it wakes an idle flow
        conductor = start_conductor(info['flow'], info['kind'], 'flow-start')
        return {'flow': info['flow'], 'kind': info['kind'], 'stage': info['stage'],
                'repo': info['repo'], 'base_branch': info['base_branch'],
                'state_root': info['state_root'],
                'flow_dir': str(common.flow_dir(info['flow'])),
                'baseline_files': len(info['baseline']),
                'env': f"AUTOPILOT_STATE_DIR={info['state_root']}",
                **({'conductor': conductor} if conductor else {})}
    run_flow_command(start)


def cmd_flow_kind(args):
    run_flow_command(set_kind, args.flow, args.kind, args.reason)


def cmd_flow_publish_choice(args):
    run_flow_command(set_publish_choice, args.flow, args.mode, args.draft)


def cmd_flow_status(args):
    def current():
        settle_stop(args.flow)
        return waiting.status_view(args.flow)
    run_flow_command(current)


def cmd_flow_cleanup(args):
    run_flow_command(clean_flow, args.flow)


def cmd_flow_stop(args):
    run_flow_command(stop_flow, args.flow, args.after_task, args.by, args.reason)


def cmd_flow_claim(args):
    run_flow_command(claim, args.flow, args.worker, args.stage, args.step)


def cmd_flow_release(args):
    run_flow_command(release, args.flow, args.worker)


def cmd_design_check(args):
    """design check FILE; with --worker it renews that worker's lease in --flow."""
    with with_lease(args, getattr(args, 'flow', None), 'design check'):
        design.cmd_design_check(args)


def cmd_design_step(args):
    with with_lease(args, args.flow, 'design step'):
        run_flow_command(set_step, args.flow, args.step, args.state, reason=args.reason,
                         plan=args.plan, session=args.session, pr=args.pr)
