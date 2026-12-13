"""The end of a flow: its state `done`, and the mark that its final report was posted.

    active ──► done     design publish (every story is done and the pull request exists), the
                        publish of the done run of a simple flow, or `flow done`
    done   ──► active   a new runner launch or a new question (`reopen`)

A `done` flow needs no chat: `flow next` ends with `FLOW done`, the hooks ask for no watcher, and
nothing restarts a session or wakes the chat. No flow becomes done while one of its sessions is
live. A runner launch opens the flow under the same lock, so the one that comes last wins.

`flow_finished` is the wider test of the watchdog: also an older flow, with a publish record and
no `done`, gets no restart and no wake-up. `reopened` in flow.json, the time of the launch that
opened the flow again, turns that older rule off: the record is of the work before. A merge
conflict that a conductor still handles (`conflict_open`) is work left too.

The end and the record of the conductor (`end_record`) share the flow lock with `reopen`: a run whose
launch began while a simple flow was open keeps its conductor, whichever comes last.

Layer: it imports only `common`, `conductrec` and `flows`.
"""
from . import common, conductrec
from .common import die, emit, log_decision, now, session_dir, write_json
from .flows import (
    DONE, edit_flow, flow_file, flow_sessions, FlowError, load_flow, queue_summary, QUIET_STATES,
    run_flow_command, STOP_STATES)

WORK_LEFT = ('queued', 'planning', 'running', 'merging')  # a story with work left


def conflicted(step):
    """True for a story of flow.json that a merge conflict blocked: a fix can still merge it."""
    return step.get('state') == 'blocked' and bool(step.get('conflicts'))


def conflict_open(info):
    """True when a story has a merge conflict and the flow has a conductor that did not end: its
    `merge-conflict` decision goes on. A flow with no conductor keeps its rule: `blocked` ends."""
    if not any(conflicted(step) for step in (info.get('steps') or {}).values()):
        return False
    rec = conductrec.read(info['flow'])
    return rec is not None and rec.get('state') not in conductrec.FINAL


def flow_finished(info):
    """True for a flow that needs no restart and no wake-up: it is done, or an older one with a
    publish. A complex flow needs a pull request that has every merge (`epic_published`) and no
    story with work left: an early draft of the request is no end, so a conductor that died before
    the last publish still restarts. A simple flow needs the publish record of a done run (`done` is
    false for the draft of a failed or stopped run: it is no end)."""
    if info.get('state') == DONE:
        return True
    if info.get('reopened'):
        return False
    if info.get('kind') == 'complex':
        return epic_published(info) and all(
            (story.get('state') or 'queued') not in WORK_LEFT
            for story in (info.get('steps') or {}).values()) and not conflict_open(info)
    saved = info.get('publish')
    return info.get('kind') == 'simple' and bool(saved) and publish_done(saved)


def publish_done(saved):
    """True when the publish record of a simple flow (`publish` of flow.json) is of a done run. A
    record of an older version has no `done`: its run session says (a missing one counts as done)."""
    if saved.get('done') is not None:
        return bool(saved['done'])
    session = saved.get('session')
    if not session:
        return True
    status = (common.read_json(common.state_root() / 'sessions' / str(session) / 'state.json', {})
              or {}).get('status')
    return status in (None, 'done')


def live_sessions(flow):
    return [s['session'] for s in flow_sessions(flow) if s['alive']]


def close(info, why, by='autopilot'):
    """Make the flow of `info` done, inside an edit_flow block: None, or why it stays as it is."""
    if info.get('state') in STOP_STATES:
        return f"it is {info['state']} (flow stop)"
    live = live_sessions(info['flow'])
    if live:
        return f"it has a live session ({', '.join(live)})"
    if info.get('state') != DONE:
        # ends: `questions.sweep` cancels each open question that was asked before this end
        info.update(state=DONE, done_at=now(), ends=(info.get('ends') or 0) + 1)
        note(info['flow'], 'the flow is done', why, by)
    return None


def epic_published(info):
    """True when the pull request of the epic has every merge: its last publish came after the last
    merge. The request of an earlier publish can be a draft that misses the later stories, also when
    a merge came before the save of the request (`published_all`: every story was done when the
    publish held git_lock). A draft that waited for stories (`published_waiting`) is the end when
    none of them is done now: a failed or blocked story ends the flow. A record with no such field
    is judged by its times."""
    epic = info.get('epic') or {}
    steps = info.get('steps') or {}
    merged = max((s.get('merged_at') or 0 for s in steps.values()), default=0)
    if epic.get('published_all') is False and (
            epic.get('published_waiting') is None
            or any((steps.get(sid) or {}).get('state') == 'done'
                   for sid in epic['published_waiting'])):
        return False
    return bool(epic.get('pr')) and (epic.get('published_at') or 0) >= merged


def keep_open(flow, info):
    """Mark an active flow `reopened` before the publish of its epic: with its request and a live
    session it stays active, and `flow_finished` would call it finished, so no watchdog would
    restart a conductor that a kill stopped there. info: its flow.json, when the caller has it."""
    if info.get('reopened'):
        return
    with edit_flow(flow) as fresh:
        if fresh.get('state') not in QUIET_STATES and not fresh.get('reopened'):
            fresh['reopened'] = now()


def close_epic(info):
    """After a design publish, inside an edit_flow block: True when the epic is done now."""
    stories = (info.get('steps') or {}).values()
    if not (info.get('epic') or {}).get('pr') or any(s.get('state') != 'done' for s in stories):
        return False
    return close(info, 'every story is merged and the pull request is open') is None


def close_run(flow, why='its run is done and published', unless=None):
    """After the publish of a done run with no story: True when its simple flow is done now. False
    while a session of the flow is live, and in a stopped flow. unless(): called inside the flow
    lock; True keeps the flow open (a newer run saved its session after the caller looked)."""
    if (load_flow(flow) or {}).get('kind') != 'simple':
        return False
    with edit_flow(flow) as info:
        if unless is not None and unless():
            return False
        return close(info, why) is None


def end_record(flow):
    """The conductor record of a done flow becomes `done`: True. False when a launch opened the flow
    again: the conductor has work."""
    with common.file_lock(common.flow_dir(flow) / 'flow.lock'):
        if (load_flow(flow) or {}).get('state') != DONE:
            return False
        conductrec.update(flow, state='done', step='done')
        return True


def reopen(flow, why='a new runner starts in it', run=None):
    """New work: open a done or finished flow again. The caller holds the flow lock. run: the
    session.json of the run that starts. When its launch began before the end of a simple flow, the
    end did not see it, so the conductor gets its work back (the watchdog starts it). A run that the
    user starts after the end has no conductor. The record comes before the flow: after a kill between
    the two writes the flow is still done, so nothing starts, and the next launch does both again."""
    info = load_flow(flow)
    if not info:
        return
    t = now()
    # also in a flow that a question opened first: the run began before the end all the same
    if run and info.get('kind') == 'simple' and run.get('kind') == 'run' \
            and info.get('state') not in STOP_STATES \
            and (run.get('created') or t) <= (info.get('done_at') or 0) \
            and (conductrec.read(flow) or {}).get('state') == 'done':
        conductrec.update(flow, state='running', step=None)
        note(flow, 'the conductor goes on', 'a run started while the flow ended')
    if flow_finished(info):
        write_json(flow_file(flow), dict(info, state='active', reopened=t, updated=t))
        note(flow, 'the flow is open again', why)


def note(flow, text, reason, by='autopilot'):
    log_decision(common.flow_dir(flow), kind='note', by=by, text=text, reason=reason)


def done_by_hand(flow):
    """`flow done`."""
    with edit_flow(flow) as info:
        if queue_summary(flow)['open']:  # a done flow shows no question
            why = 'a question waits for the user'
        else:
            why = close(info, 'flow done', by='agent')
        if why:
            raise FlowError(f'flow {flow} cannot be done now: {why}')
    return {'flow': flow, 'state': DONE,
            'next': 'write the final report, if it is not written; start no new watcher'}


def mark_flow(flow):
    """`mark-reported --flow`: each session of the flow, and the time in flow.json. The flow of a
    run outside a flow has sessions and no flow.json."""
    known = load_flow(flow) is not None  # first: it brings a lost flow back with its sessions
    found = [s['session'] for s in flow_sessions(flow)]
    if not known and not found:
        raise FlowError(f'unknown flow: {flow}')
    for sid in found:
        mark_session(common.state_root() / 'sessions' / sid)
    if known:
        with edit_flow(flow) as info:
            info['reported'] = now()
    return {'ok': True, 'flow': flow, 'sessions': found}


def mark_session(sdir):
    write_json(sdir / 'reported.json', {'t': now()})


def cmd_flow_done(args):
    run_flow_command(done_by_hand, args.flow)


def cmd_mark_reported(args):
    if bool(args.session) == bool(args.flow):
        die('give a session or --flow ID')
    if args.flow:
        run_flow_command(mark_flow, args.flow)
        return
    mark_session(session_dir(args.session))
    emit({'ok': True})


def add_parsers(sub, flow):
    """Add `mark-reported` to the commands, and `done` to the subcommands of `flow`."""
    s = sub.add_parser('mark-reported')
    s.add_argument('session', nargs='?')
    s.add_argument('--flow', help='every session of this flow')
    s.set_defaults(fn=cmd_mark_reported)
    s = flow.add_parser('done', help='the work of the flow is finished: its watcher ends, and '
                                     'nothing wakes its chat')
    s.add_argument('--flow', required=True)
    s.set_defaults(fn=cmd_flow_done)
