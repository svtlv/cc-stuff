"""`question shown` with its notification, and the nudge that wakes an idle chat.

A chat that showed a question ends its turn. Claude Code wakes again by the completion notice
of its background `flow next`. A host without such a notice (Codex) has nothing that runs
while the turn is over, so `question shown --nudge` starts a detached timer process. It makes
no model call. It sends one wake line to the flow's chat (wake.deliver) at the reminder time and
at the deadline. At the deadline it first runs the queue sweep, so the recommended answer is
taken even when the chat is idle.

A flow that no chat watches has nobody who runs `question shown` (Story 14). The conductor calls
`unwatched` on each pass: it starts the timer of the head, so the flow goes on with no chat.

This module imports `questions`, so `questions` cannot import it.
"""
import os
import subprocess
import sys
import time

from . import common, qshow, questions, timing
from .common import now, read_json, write_json
from .flows import DONE, FlowError, flow_questions, load_flow, run_flow_command, watcher_state
from .wake import deliver, notify, own_agent, own_tab, reach_chat, wake_mode
from .watch import queue_lock

POLL_S = float(os.environ.get('AUTOPILOT_NUDGE_POLL_S', 5))  # how often the nudge looks


def nudge_file(flow, qid):
    """The record of the nudge of a question: <flow folder>/nudges/<qid>.json (pid, shown)."""
    return common.flow_dir(flow) / 'nudges' / f'{qid}.json'


def record_of(flow, qid):
    """The raw record of a question of the flow, or None."""
    return next((q for q in flow_questions(flow) if q['qid'] == qid), None)


def launch(flow, qid):
    """Start the nudge of a shown open question: one for each question and timer.

    Returns `started`, `running` (the nudge of this timer lives), `failed` (the process did not
    start: the chat then waits on its own) or `none` (nothing to nudge: the question is closed
    or not shown).
    """
    q = record_of(flow, qid)
    if q is None or q.get('state') != 'open' or not q.get('shown'):
        return 'none'
    path = nudge_file(flow, qid)
    with common.file_lock(path.with_suffix('.lock')):
        old = read_json(path, {}) or {}
        if old.get('shown') == q['shown'] and common.pid_alive(old.get('pid')):
            return 'running'
        try:
            with open(path.with_suffix('.log'), 'ab') as log:  # the nudge keeps its own handle
                proc = subprocess.Popen([sys.executable, str(common.SCRIPT), '_nudge', flow, qid],
                                        stdin=subprocess.DEVNULL, stdout=log,
                                        stderr=subprocess.STDOUT, **common.detach_kwargs())
        except OSError:  # the form must still reach the chat: it shows the question itself
            return 'failed'
        write_json(path, {'pid': proc.pid, 'shown': q['shown'], 'started': now()})
    return 'started'


def cmd_question_shown(args):
    """`question shown QID [--notify] [--nudge]`: the timer starts, then the notification
    (its status is `notified`) and the nudge (`nudge`: started, running, failed or none)."""
    def show():
        out = questions.shown(args.qid)
        if args.notify:  # also for a question shown before: a reminder or a replay
            out['notified'] = notify(*qshow.notice(out))
        if args.nudge:
            out['nudge'] = launch(out['flow'], out['qid'])
        return out
    run_flow_command(show)


def unwatched(flow):
    """The timer of the head question of a flow that no chat watches; the conductor calls it on
    each pass of an active flow.

    A chat starts the timer of the head with `question shown`. With no live `flow next` and no
    watch that ended less than the watch gap ago, nobody does. Then this call runs the sweep (a
    shown head past its deadline takes its recommendation) and starts the timer of the head that
    is not shown (`shown_by: driver`) and sends one driver notification of it, so the user knows.
    A head with no recommendation gets the mark and the notification too, but no deadline: it
    waits for the user. A chat that comes later shows the same head with the time that is left.
    The notice is marked (`driver_notified`) only when a way went through: the desktop notification
    or the wake line of the chat. When both fail, the next pass sends it again.
    Returns the qid whose timer started now, else None. A busy queue lock: the next pass tries
    again.
    """
    watcher = watcher_state(flow)
    if watcher['watched'] or watcher['between_watches']:
        return None
    try:
        with queue_lock(flow, wait=0):
            listed = questions.sweep(flow)
            head = questions.head_of(listed)
            if head is None:
                return None
            if head.get('shown'):
                # a mark of an earlier pass that stopped before its notice: send it now
                if head.get('shown_by') != 'driver' or head.get('driver_notified'):
                    return None
            else:
                head['shown_by'] = 'driver'
                questions.show(head)
            shown = questions.view(head, listed)
    except common.LockTimeout:
        return None
    if wake_mode() != 'off':  # AUTOPILOT_WAKE=off: tests send no notification
        # no tool (Windows) or a failure: the wake line is one more way. When it fails too,
        # nothing is marked, so the next pass sends the notice again (the target may be back).
        if notify(*qshow.notice(shown)) != 'sent' and not reach_flow_chat(flow, shown['qid']):
            return shown['qid']
    mark_notified(flow, shown['qid'])
    return shown['qid']


def reach_flow_chat(flow, qid):
    """True when the wake line of question qid reached the chat of the flow (tab or agent).
    It sends no notification: the caller tried one."""
    info = load_flow(flow) or {}
    if info.get('state') == DONE:
        return True  # nobody waits for a notice of a flow that is done
    how, _ = reach_chat(info, f'autopilot: question {qid} waits: run AP flow next --flow {flow}')
    return bool(how)


def mark_notified(flow, qid):
    """Record that the driver notice of a head went out (`driver_notified`), so a conductor
    that restarts after the timer mark but before the notice sends it, and no pass sends it twice.
    A busy lock or a question that left: no mark, and the next pass sends the notice again."""
    try:
        with queue_lock(flow):
            q = record_of(flow, qid)
            if q is not None and q.get('shown_by') == 'driver' and q.get('state') == 'open':
                q['driver_notified'] = now()
                questions.save(q)
    except common.LockTimeout:
        pass


def chat_knows(flow, q):
    """True when the chat needs no wake line for q: a `flow next` watches, or it reported q."""
    if watcher_state(flow)['watched']:
        return True
    cursor = read_json(common.flow_dir(flow) / 'seen.json', {}) or {}
    return q['qid'] in (cursor.get('closed') or [])


def wake_chat(flow, qid):
    """Send the wake line to the flow's chat (wake.deliver).

    Returns how it woke (see wake.deliver), or off (a done flow, or AUTOPILOT_WAKE=off in tests).
    """
    info = load_flow(flow) or {}
    if wake_mode() == 'off' or info.get('state') == DONE:
        return 'off'
    how, _ = deliver(info,
                     f'autopilot: question {qid} waits: run AP flow next --flow {flow}',
                     f'{flow}: question {qid} waits for you. Open the chat that runs it.')
    return how


def run(flow, qid):
    """The nudge process: wake the chat at the reminder time and at the deadline.

    It reads the question again at every look, so `question extend` moves its times. It ends
    when the question is not open. It never calls a model.
    """
    reminded = False
    while True:
        questions.list_questions(flow)  # the sweep: a shown head past its deadline is answered
        q = record_of(flow, qid)
        if q is None:
            return
        if q['state'] != 'open':
            if q['state'] == 'stale' or (q.get('answer') or {}).get('by') == 'auto':
                if not chat_knows(flow, q):  # the closed question is news for the chat
                    wake_chat(flow, qid)
            return
        due = q.get('remind_at')
        if due and not q.get('reminded') and not reminded and now() >= due \
                and not chat_knows(flow, q):
            reminded = True
            wake_chat(flow, qid)
        time.sleep(POLL_S)


def cmd_nudge(args):
    """`_nudge FLOW QID`: the detached process that `question shown --nudge` starts."""
    try:
        run(args.flow, args.qid)
    except (FlowError, common.LockTimeout) as exc:
        common.die(str(exc))


def timer_nudge_file(tid):
    """The record of the nudge of an ask-timer: <state root>/timers/<id>.nudge.json (pid)."""
    return timing.timer_path(tid).with_suffix('.nudge.json')


def launch_timer(tid):
    """Start the process that wakes this chat for ask-timer `tid`: started, running or failed."""
    rec = timer_nudge_file(tid)
    with common.file_lock(rec.with_suffix('.lock')):
        if common.pid_alive((read_json(rec, {}) or {}).get('pid')):
            return 'running'  # it reads the timer at every look, so a restart or extend is seen
        try:
            proc = subprocess.Popen([sys.executable, str(common.SCRIPT), '_timer_nudge', tid],
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, **common.detach_kwargs())
        except OSError:  # the timer still works: the chat waits on its own
            return 'failed'
        write_json(rec, {'pid': proc.pid, 'started': now()})
    return 'started'


def wake_timer(chat, tid, why):
    """Send the wake line of ask-timer `tid` to chat, its tab and agent (wake.deliver)."""
    if wake_mode() != 'off':
        deliver(chat, f'autopilot: timer {tid} {why}: run AP ask-timer wait --id {tid}',
                f'Timer {tid} {why}. Open the chat that asked the question.')


def run_timer(tid):
    """The nudge of an ask-timer: wake the chat at the reminder time and at the deadline.

    It reads the timer again at every look, so `ask-timer extend` moves its times. It ends
    when the timer is not pending or has no deadline. It never calls a model.
    """
    # the process runs in the environment of the chat that started it
    chat = {'tab': own_tab(), 'agent': own_agent()}
    begun, reminded_at = now(), None
    while True:
        t = read_json(timing.timer_path(tid), None)
        if t is None:
            if now() - begun > 60:
                return  # the start command never wrote the timer
        elif t.get('state') != 'pending' or t.get('deadline') is None:
            return
        else:
            remind_at = t['deadline'] - t['remind_before'] if t.get('remind_before') else None
            if remind_at and not t.get('reminded') and remind_at != reminded_at \
                    and now() >= remind_at:
                reminded_at = remind_at
                wake_timer(chat, tid, 'reminder')
            if now() >= t['deadline']:
                wake_timer(chat, tid, 'expired')
                return
        time.sleep(POLL_S)


def cmd_timer_nudged(args):
    """`ask-timer ...`: the timer command; `start --nudge` also starts the nudge."""
    timing.cmd_ask_timer(args, launch_timer)


def cmd_timer_nudge(args):
    """`_timer_nudge ID`: the detached process that `ask-timer start --nudge` starts."""
    run_timer(args.id)
