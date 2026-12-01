"""The Stop hook: update lines the chat must post, runs that need attention."""
import json
import os
import sys
import time

from . import common
from .common import emit, now, read_json, SCRIPT, session_dir, state_root, write_json
from .sessions import in_repo
from .watch import short_text, TO_POST, watch_status


def squash(text):
    return ' '.join(str(text or '').split())


def iso_epoch(text):
    """'2026-11-26T15:31:46.501Z' as an epoch, or None."""
    from datetime import datetime
    try:
        return datetime.fromisoformat(str(text).replace('Z', '+00:00')).timestamp()
    except (TypeError, ValueError):
        return None


def last_message(data, since):
    """The chat's last message of this turn, whitespace squashed; None when unknown.

    Only the last message stays in the chat history: the hosts fold text written between
    tool calls into the step view. Claude Code and Codex give it as last_assistant_message;
    else it is the text after the last tool call in the Claude Code transcript (JSONL, tool
    output in "user" entries, so only what the agent wrote counts).
    """
    if data.get('last_assistant_message') is not None:
        return squash(data['last_assistant_message'])
    path = data.get('transcript_path')
    if not path:
        return None
    try:
        with open(path, 'rb') as fh:
            fh.seek(max(0, os.path.getsize(path) - 4 * 1024 * 1024))
            raw = fh.read().decode('utf-8', 'replace')
    except OSError:
        return None
    texts, known = [], False
    for line in raw.splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if not isinstance(e, dict) or e.get('type') != 'assistant':
            continue
        known = True
        at = iso_epoch(e.get('timestamp'))
        if at is not None and at < since - 5:
            continue
        content = (e.get('message') or {}).get('content')
        for c in [{'type': 'text', 'text': content}] if isinstance(content, str) else \
                content if isinstance(content, list) else []:
            if not isinstance(c, dict):
                continue
            if c.get('type') == 'tool_use':
                texts = []  # text before a tool call is folded away
            elif c.get('type') == 'text':
                texts.append(c.get('text') or '')
    return squash('\n'.join(texts)) if known else None


def unposted_updates(data, chat):
    """[(session, lines)] that `next` gave this chat and its last message does not hold.

    Each check clears the list, so a missing line blocks the stop once, never in a loop."""
    root = state_root() / 'sessions'
    if not chat or not root.exists():
        return []
    out = []
    for d in sorted(root.iterdir(), reverse=True)[:40]:
        pending = read_json(d / TO_POST, {}) or {}
        if not pending.get('lines') or \
                (read_json(d / 'session.json', {}) or {}).get('owner') != chat:
            continue
        text = last_message(data, pending.get('t') or 0)
        if text is None:
            continue  # this host gives no way to see the chat: fail open
        try:
            (d / TO_POST).unlink()
        except OSError:
            pass
        missing = [line for line in pending['lines'] if squash(line) not in text]
        if missing:
            out.append((d.name, missing))
    return out


def runs_needing_attention(cwd):
    """watch_status of this repo's runs that are live and unwatched, or ended unseen."""
    try:
        os.chdir(cwd)
    except OSError:
        return []
    repo = common.git_root()
    root = state_root() / 'sessions'
    if not repo or not root.exists():
        return []
    out = []
    for d in sorted(root.iterdir(), reverse=True)[:40]:
        meta = read_json(d / 'session.json', {}) or {}
        # runs started before owners and watcher leases existed cannot tell who watches them
        if not in_repo(meta, repo) or 'owner' not in meta:
            continue
        w = watch_status(d)
        if (w['alive'] and not w['watched']) or (
                not w['alive'] and w['unseen_updates'] and not w['reported']):
            out.append(w)
    return out


def describe_run(w, chat):
    tasks = w.get('tasks') or {}
    where = f" · {tasks.get('done')}/{tasks.get('total')} steps, now {tasks['current_task']}" \
        if tasks.get('current_task') else ''
    who = 'This chat started it' if w.get('owner') and w.get('owner') == chat \
        else 'Another chat started it'
    state = (f"is {w['status']}{where}; no chat is watching it" if w['alive']
             else f"ended ({w['status']}) and its end was not reported yet")
    return (f"autopilot {w['kind']} session {w['session']} ({short_text(w['target'])}) {state}; "
            f"{w['unseen_updates']} update(s) not posted yet. {who}.")


def cmd_hook(args):
    """Plugin hooks: tell a chat about runs nobody watches; keep the owner chat watching.

    Fails open: any problem means no output, so a hook never blocks normal work.
    """
    try:
        data = json.loads(sys.stdin.read() or '{}')
    except ValueError:
        data = {}
    chat = data.get('session_id')
    if args.event == 'stop' and not data.get('stop_hook_active'):
        missing = unposted_updates(data, chat)
        if missing:
            body = '\n'.join(line for _, lines in missing for line in lines)
            print(json.dumps({'decision': 'block', 'reason': (
                f"autopilot: `next` gave this chat update lines for {', '.join(s for s, _ in missing)} "
                'that are not in the last message of the turn, so they are not in the chat history. '
                'Write them now as the last message, as is, in one `text` code block, with '
                'their model, effort and how, and no tool call after it (monitoring.md, '
                '"Update Formats"):\n' + body)}))
            return
    runs = runs_needing_attention(data.get('cwd') or os.getcwd())
    if not runs:
        return
    ap = f'python3 "{SCRIPT}"'
    if args.event == 'stop':
        if data.get('stop_hook_active'):
            return
        mine = [w for w in runs if w.get('owner') and w['owner'] == chat]
        if mine:
            time.sleep(2)  # a wait started in the background a moment ago may not have its lease yet
            mine = [w for w in mine if not watch_status(state_root() / 'sessions' / w['session'])
                    ['watched'] or not w['alive']]
        if not mine:
            return
        w = mine[0]
        todo = (f"start `{ap} next {w['session']} --catch-up` in the background (Bash timeout 7200000 ms) "
                'and post its updates') if w['alive'] else \
            (f"run `{ap} next {w['session']} --catch-up`, post its updates and the final report, "
             f"then `{ap} mark-reported {w['session']}`")
        print(json.dumps({'decision': 'block',
                          'reason': describe_run(w, chat) + f' Before ending the turn, {todo} '
                          '(autopilot-run skill, "Staying in Charge").'}))
        return
    # a live run between two watches of its chat is watched: say nothing about it
    runs = [w for w in runs if not (w['alive'] and w.get('between_watches'))]
    if not runs:
        return
    lines = [describe_run(w, chat) for w in runs]
    lines.append(f'To take charge here, follow "Staying in Charge" in the autopilot-run skill: '
                 f'`{ap} next <session> --catch-up` posts what was missed. Answer the user first; '
                 'in a chat that did not start the run, offer this instead of doing it.')
    print(json.dumps({'hookSpecificOutput': {
        'hookEventName': 'SessionStart' if args.event == 'session-start' else 'UserPromptSubmit',
        'additionalContext': ' '.join(lines)}}))


def cmd_mark_reported(args):
    write_json(session_dir(args.session) / 'reported.json', {'t': now()})
    emit({'ok': True})
