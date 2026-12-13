"""The plain text of a `flow next` report (`flow_text`): one line per fact, the head question and
its commands, and the form of the question last. `tag` names the story and kind of a session.
`flowwatch` makes the report; nothing here reads or writes a state file.
"""
from . import switchreport
from .common import one_line
from .flows import DONE, story_label
from .timing import clock, NOT_ASKED

ASK_LONG = ('more than 6 h away: ask the user first, with the limit response time ("Long Limits" '
            'in references/limits.md)')
FLOW_DONE = 'FLOW done · write the final report, if it is not written · start no new watcher'


def tag(meta, info=None, waiting_qid=None):
    """The tag of a session's update lines: its story ("Story 3: UserService") and kind.

    info holds the story titles: flow.json, or a report (its `steps` has the same shape).
    A story or session that waits for the user gets ` · waiting for you: <qid>`.
    """
    kind = meta.get('kind') or 'session'
    more = f' · waiting for you: {waiting_qid}' if waiting_qid else ''
    return (f"[{story_label(info, meta['step'])} · {kind}{more}]" if meta.get('step') is not None
            else f'[{kind}{more}]')


def skipped_line(entry):
    """The `⏩` update line of a flow decision that nobody was asked: `decide = 0`, or a trivial
    prompt that a decision model answered for the conductor (its reason `trivial: <why>`)."""
    return f"⏩ {entry.get('text')} ({entry.get('reason') or NOT_ASKED})"


def answer_line(q):
    ap, qid = 'AP', q['qid']
    kind = q['kind']
    if kind == 'draft':
        how = ('--action accept | --action revise --text "..." | --action edited '
               '| --action reject')
    elif kind == 'yesno':
        how = '--choice 1 (yes) | --choice 2 (no)'
    elif kind in ('choice', 'question') and q.get('options'):
        how = '--choice N' + (' | --text "..."' if kind == 'question' else '')
    else:
        how = '--text "..."'
    return f'answer: {ap} question answer {qid} {how} --by user'


def question_lines(q):
    """The facts and the commands of a head question; the form comes last (form_lines)."""
    ap, qid = 'AP', q['qid']
    left = q.get('auto_answer_in_s')
    when = ('no auto-answer: waits for the user' if q.get('never_expires')
            else f'auto-answer at {clock(left)}' if left is not None
            else 'not shown yet: its timer starts at question shown')
    mark = ' · REPLAY (shown to an earlier chat)' if q.get('replay') else ''
    mark += ' · REPOST (no reply yet: show it again)' if q.get('reminder') else ''
    mark += ' · NOT SHOWN (reported before, never shown)' if q.get('not_shown') else ''
    about = f", {q['story']}" if q.get('story') else ''
    lines = [f"QUESTION {qid} (from {q['from']}{about}, {q['kind']}){mark} · {when}"]
    if q.get('shown'):
        lines.append(f'show: shown before, so its timer runs on; run {ap} question shown {qid} '
                     '--nudge, then show the text below again')
    else:
        lines.append(f'show: show it, then run {ap} question shown {qid} --nudge: it starts the '
                     'timer and prints the final text to show')
    lines.append(f'notify: send a push notification (PushNotification, or the equal tool of '
                 f'your host); else run {ap} question shown {qid} --notify')
    lines.append(f'reply: {ap} question answer {qid} --reply "<the reply of the user>"')
    lines.append(answer_line(q))
    lines.append(f"more time: {ap} question extend {qid} --by 30m | --never")
    return lines


def form_lines(q):
    """The plain-text form between two marker lines: the last block of the flow next text."""
    note = ('a preview: the text of question shown has the final time' if not q.get('shown')
            else 'show it as the last part of your message and write nothing after it')
    return [f'----- text to show ({note}) -----', q['text'], '----- end of text -----']


def place_of(w):
    """The stage of a worker line, with its story."""
    return w['stage'] + (f", Story {w['step']}" if w.get('step') is not None else '')


def wake_lines(out):
    """The line of a wake-up that reached its time, and of a limit that has none armed."""
    ap, flow, lines = 'AP', out['flow'], []
    due = out.get('wake_due')
    if due:
        lines.append(f"WAKE: the usage limit reset at {due['reset_iso']} · run {ap} flow wake "
                     f'--flow {flow} --fire')
    limit = out.get('wake_to_arm')
    if limit:
        head = f"({limit.get('tool') or 'model'}): resets at {limit['reset_iso']}"
        command = f"{ap} flow wake --flow {flow} --at {limit['at_iso']}"
        lines.append(f'LONG LIMIT {head}, {ASK_LONG} · to wait for the reset, run {command}'
                     if limit['long'] else
                     f'LIMIT {head} · before you go idle, run {command}, then set the wake tool '
                     'of your host for that time')
    return lines


def flow_text(out):
    """The `flow next` report as short plain text: one line per fact, the question last."""
    ap, flow = 'AP', out['flow']
    head = [f"flow {flow} · {out.get('kind')} · stage {out.get('stage')}"]
    if out.get('epic'):
        head.append(f"epic {out['epic']}")
    if (out.get('state') or 'active') != 'active':
        head.append(out['state'])
    stories = out.get('stories')
    if stories:
        active = ', '.join(f'{sid} {state}' for sid, state in stories['active'].items())
        head.append(f"stories {stories['done']}/{stories['total']} done"
                    + (f' ({active})' if active else ''))
    waiting_now = out.get('waiting_for_you') or []
    head += [f"waiting for you: {w['qid']} (worker {w['worker']})" for w in waiting_now]
    others = (out.get('open_questions') or 0) - len(waiting_now)
    if others > 0:
        head.append(f"{others} {'more ' if waiting_now else ''}open question(s)")
    lines = [' · '.join(head)]
    done, change = out.get('state') == DONE, out.get('flow_state')
    if change and not done:  # a done flow has its own last line
        lines.append('FLOW opened again: a new runner started in it' if change['from'] == DONE
                     else f"FLOW {change['from']} → {change['to']}")
    lines += switchreport.block_lines(out.get('switches') or [], flow, out)
    lines += out.get('updates') or []
    for c in out.get('steps_changed') or []:
        why = f" ({one_line(c['reason'])})" if c.get('reason') and c['to'] in (
            'failed', 'blocked') else ''
        name = f"Story {c['step']}" + (f": {c['title']}" if c.get('title') else '')
        lines.append(f"{name}: {c.get('from') or 'new'} → {c['to']}{why}")
    for q in out.get('closed') or []:
        a = q.get('answer') or {}
        if q['state'] != 'answered':
            lines.append(f"• {q['qid']} is stale, nothing sent: {q.get('stale_reason')}")
        elif a.get('reason') == NOT_ASKED:
            lines.append(f"⏩ {q['question']} → {a.get('summary')} ({NOT_ASKED})")
        else:
            lines.append(f"⏱ {q['qid']} no reply in {round(a.get('waited_min') or 0)} min: "
                         f"took \"{a.get('summary')}\"")
    for q in out.get('closed') or []:
        if q.get('accept_error'):
            lines.append(f"! {q['qid']}: the epic was not accepted: {q['accept_error']}")
    recover = f'run {ap} flow recover --flow {flow}'  # it gives the one action for each problem
    for s in out.get('lost') or []:
        lines.append(f"LOST session {s['session']} ({tag(s, out)[1:-1]}): "
                     f"{s['status']} but its supervisor exited · log: {s['log']} · {recover}")
    for s in out.get('unwatched') or []:
        who = f" (worker {s['worker']})" if s.get('worker') else ''
        lines.append(f"NO WORKER session {s['session']} ({tag(s, out)[1:-1]}){who}: "
                     f"no worker watched it for {round(s['quiet_s'] / 60)} min · {recover}")
    for w in out.get('lapsed') or []:
        lines.append(f"QUIET WORKER {w['worker']} ({place_of(w)}): no lease for "
                     f"{round(w['quiet_s'] / 60)} min · check it, then {recover}")
    for w in out.get('needed') or []:
        lines.append(f"WORKER NEEDED {w['worker']} ({place_of(w)}): {w['why']} · {recover}")
    lines += wake_lines(out)
    if out.get('question'):
        lines += question_lines(out['question'])
    if done:
        lines.append(FLOW_DONE)
    elif out.get('heartbeat'):
        lines.append(f'NO NEWS · run {ap} flow next --flow {flow} again')
    else:
        lines.append(f'next: run {ap} flow next --flow {flow} again')
    if out.get('question'):  # the form is the last block of the text
        lines += form_lines(out['question'])
    return '\n'.join(lines)
