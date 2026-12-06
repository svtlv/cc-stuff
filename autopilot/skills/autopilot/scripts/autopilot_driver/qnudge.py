"""`question shown` with its notification, and the nudge that wakes an idle chat.

A chat that showed a question ends its turn. Claude Code wakes again by the completion notice
of its background `flow next`. A host without such a notice (Codex) has nothing that runs
while the turn is over, so `question shown --nudge` starts a detached timer process. It makes
no model call. It types one wake line into the tab of the flow's chat at the reminder time and
at the deadline (without a tab it shows a desktop notification). At the deadline it first
runs the queue sweep, so the recommended answer is taken even when the chat is idle.

This module imports `questions`, so `questions` cannot import it.
"""
import os
import subprocess
import sys
import time

from . import common, qshow, questions
from .common import now, read_json, write_json
from .flows import FlowError, flow_questions, load_flow, run_flow_command, watcher_state
from .wake import notify, wake_argv, wake_mode

POLL_S = float(os.environ.get('AUTOPILOT_NUDGE_POLL_S', 5))  # how often the nudge looks


def nudge_file(flow, qid):
    """The record of the nudge of a question: <flow folder>/nudges/<qid>.json (pid, shown)."""
    return common.flow_dir(flow) / 'nudges' / f'{qid}.json'


def record_of(flow, qid):
    """The raw record of a question of the flow, or None."""
    return next((q for q in flow_questions(flow) if q['qid'] == qid), None)


def launch(flow, qid):
    """Start the nudge of a shown open question: one for each question and timer.

    Returns `started`, `running` (the nudge of this timer lives) or `none` (nothing to nudge:
    the question is closed or not shown).
    """
    q = record_of(flow, qid)
    if q is None or q.get('state') != 'open' or not q.get('shown'):
        return 'none'
    path = nudge_file(flow, qid)
    with common.file_lock(path.with_suffix('.lock')):
        old = read_json(path, {}) or {}
        if old.get('shown') == q['shown'] and common.pid_alive(old.get('pid')):
            return 'running'
        with open(path.with_suffix('.log'), 'ab') as log:  # the nudge keeps its own handle
            proc = subprocess.Popen([sys.executable, str(common.SCRIPT), '_nudge', flow, qid],
                                    stdin=subprocess.DEVNULL, stdout=log,
                                    stderr=subprocess.STDOUT, **common.detach_kwargs())
        write_json(path, {'pid': proc.pid, 'shown': q['shown'], 'started': now()})
    return 'started'


def cmd_question_shown(args):
    """`question shown QID [--notify] [--nudge]`: the timer starts, then the notification
    (its status is `notified`) and the nudge (`nudge`: started, running or none)."""
    def show():
        out = questions.shown(args.qid)
        if args.notify:  # also for a question shown before: a reminder or a replay
            out['notified'] = notify(*qshow.notice(out))
        if args.nudge:
            out['nudge'] = launch(out['flow'], out['qid'])
        return out
    run_flow_command(show)


def chat_knows(flow, q):
    """True when the chat needs no wake line for q: a `flow next` watches, or it reported q."""
    if watcher_state(flow)['watched']:
        return True
    cursor = read_json(common.flow_dir(flow) / 'seen.json', {}) or {}
    return q['qid'] in (cursor.get('closed') or [])


def wake_chat(flow, qid):
    """Type the wake line into the tab of the flow's chat; a notification without a tab.

    Returns how it woke: typed, notification, or off (AUTOPILOT_WAKE=off, for tests).
    """
    if wake_mode() == 'off':
        return 'off'
    tab = (load_flow(flow) or {}).get('tab')
    text = f'autopilot: question {qid} waits: run AP flow next --flow {flow}'
    if tab:
        code, _ = common.run_quiet(wake_argv(tab, text), timeout=20)
        if code == 0:
            return 'typed'
    notify('autopilot', f'{flow}: question {qid} waits for you. Open the chat that runs it.')
    return 'notification'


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
