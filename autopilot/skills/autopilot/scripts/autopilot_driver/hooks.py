"""The hooks of the chat. Stop: update lines the chat must post, runs and flows that need
attention. Prompt and session start: the account of the chat (and what a change of it needs), and
runs and flows that no chat watches."""
import json
import os
import sys
import time
from pathlib import Path

from . import account, acctswitch, chataccount, common, switchreport, watchdog
from .common import emit, now, read_json, SCRIPT, session_dir, state_root, write_json
from .sessions import in_repo
from .watch import (
    limit_line, recent_sessions, short_text, TO_POST, unreported_end, watch_status)
from .flows import FlowError, load_flow, step_id, watcher_state
from .flowwatch import CURSOR, flow_activity, flow_list

AP = f'python3 "{SCRIPT}"'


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
    """[(session or flow, lines)] that `next` or `flow next` gave this chat and its last
    message does not hold.

    Each check clears the list, so a missing line blocks the stop once, never in a loop."""
    if not chat:
        return []
    found = []
    root = state_root() / 'sessions'
    for d in sorted(root.iterdir(), reverse=True)[:40] if root.exists() else []:
        if (d / TO_POST).exists() and \
                (read_json(d / 'session.json', {}) or {}).get('owner') == chat:
            found.append((d.name, d))
    root = state_root() / 'flows'
    for d in sorted(root.iterdir(), reverse=True)[:40] if root.exists() else []:
        if (d / TO_POST).exists() and (load_flow(d.name) or {}).get('owner') == chat:
            found.append((f'flow {d.name}', d))
    out = []
    for name, d in found:
        pending = read_json(d / TO_POST, {}) or {}
        if not pending.get('lines'):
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
            out.append((name, missing))
    return out


def runs_needing_attention(cwd):
    """watch_status of this repo's runs that are live and unwatched, ended unseen, or lost."""
    try:
        os.chdir(cwd)
    except OSError:
        return []
    repo = common.git_root()
    if not repo:
        return []
    out, everyone = [], watchdog.load_sessions()
    for s in recent_sessions(everyone):
        # runs started before owners and watcher leases existed cannot tell who watches them
        if not in_repo(s.meta, repo) or 'owner' not in s.meta:
            continue
        w = watch_status(s.dir, everyone)
        if w['flow_watch']:
            continue  # the chat watches a flow with flow.json as a whole: flows_needing_attention
        if (w['alive'] and not w['watched']) or unreported_end(w):
            out.append(w)
    return out


def flows_needing_attention(cwd):
    """The flows of this repository (any of its worktrees) that no chat watches although they
    still run, or their sessions have updates the chat has not seen, or one of them is lost.

    `lost` and `resumed` are the watch_status of their lost sessions and of their live sessions
    that resumed another one.

    A flow in triage or design has no runner session yet: its claims and questions keep it
    active, so a new chat finds it here too.
    """
    try:
        os.chdir(cwd)
    except OSError:
        return []
    if not common.git_root():
        return []
    try:
        flows = flow_list(limit=40)[:20]
    except (FlowError, OSError):
        return []
    out, everyone = [], watchdog.load_sessions()
    for f in flows:
        if f['watched']:
            continue
        seen = [watch_status(state_root() / 'sessions' / sid, everyone) for sid in f['sessions']]
        unseen = sum(w['unseen_updates'] for w in seen if not w['reported'])
        lost = [w for w in seen if w['needs_resume'] and not w['reported']]
        if f['active'] or unseen or lost:
            out.append(dict(f, unseen_updates=unseen, lost=lost,
                            resumed=[w for w in seen if w['alive'] and w['resumed_from']]))
    return out


def describe_flow(f, chat):
    who = 'This chat started it' if f.get('owner') and f.get('owner') == chat \
        else 'Another chat started it'
    stories = f"; stories {f['stories']['done']}/{f['stories']['total']} done" \
        if f.get('stories') else ''
    lost = f.get('lost') or []
    why = '; '.join([*(f.get('why_active') or []),
                     *([f'{len(lost)} lost session(s)'] if lost else [])]) or 'it ended'
    text = (f"autopilot {f['kind']} flow {f['flow']} ({short_text(f['task'])}) is at stage "
            f"{f['stage']}{stories} ({why}); no chat is watching it; "
            f"{f.get('unseen_updates', 0)} update(s) not posted yet. {who}.")
    for w in [*lost, *(f.get('resumed') or [])]:
        story = f" of Story {step_id(w['step'])}" if w.get('step') is not None else ''
        text += (f" The {w['kind']} session {w['session']}{story} "
                 + (lost_state(w) if w['needs_resume'] else resumed_state(w)) + '.')
    if lost:
        first = 'Ask the user first, then' if any(w['resume_problem'] for w in lost) \
            else 'Resume first:'
        text += f" {first} run `{AP} flow recover --flow {f['flow']}` and do its action."
    return text


def lost_state(w):
    """What the hooks say of a lost session (its watch_status)."""
    facts = [f"last write {w['last_write'] or 'unknown'}"]
    if w['limit']:
        facts.append(limit_line(w['limit']))
    if w['resume_problem']:
        facts.append(w['resume_problem'])
    return f"is lost, its supervisor is gone ({'; '.join(facts)})"


def resumed_state(w):
    """What the hooks say of a live session that resumed another one."""
    old = w['resumed_from']
    return f"goes on for session {old['session']} (last write {old['last_write'] or 'unknown'})"


def describe_run(w, chat):
    tasks = w.get('tasks') or {}
    where = f" · {tasks.get('done')}/{tasks.get('total')} steps, now {tasks['current_task']}" \
        if tasks.get('current_task') else ''
    who = 'This chat started it' if w.get('owner') and w.get('owner') == chat \
        else 'Another chat started it'
    more = ''
    if w['alive']:
        state = f"is {w['status']}{where}; no chat is watching it"
        if w['resumed_from']:
            state = f'{resumed_state(w)} and {state}'
    elif w['needs_resume']:
        state = lost_state(w)
        first = 'Ask the user first, then' if w['resume_problem'] else 'Resume it first:'
        more = (f" {first} run `{AP} resume {w['session']}` and start `{AP} next <the session that "
                'it returns>` in the background.')
    else:
        state = f"ended ({w['status']}) and its end was not reported yet"
    return (f"autopilot {w['kind']} session {w['session']} ({short_text(w['target'])}) {state}; "
            f"{w['unseen_updates']} update(s) not posted yet. {who}.{more}")


def record_chat_account(data, chat):
    """Keep the chat account of the flows and sessions of this chat right (chataccount.py has the
    rules); their holders. The chat of a runner (`AUTOPILOT_SESSION`) owns none of them.

    Fail open: any error is ignored. A steady chat does no write, only two light scans.
    """
    owned = []
    if not chat or os.environ.get('AUTOPILOT_SESSION'):
        return owned
    try:
        os.chdir(data.get('cwd') or os.getcwd())  # a relative state folder resolves from here
        for holder in chataccount.flows_of_chat(chat) + chataccount.chains_of_chat(chat):
            chataccount.record_chat(holder, chat)
            owned.append(holder)
    except Exception:  # noqa: BLE001 - a hook never blocks normal work
        pass
    return owned


def account_lines(owned, flows, runs, chat):
    """The `ACCOUNT CHANGED` lines of a prompt. A hook has only 15 s, so it moves nothing: each
    line names the command that does. Fail open, as record_chat_account.

    owned: the holders of this chat. flows, runs: what no chat watches. For one of another chat,
    the account of this chat is only compared with the stored one; nothing is written.
    """
    lines = []
    if os.environ.get('AUTOPILOT_SESSION'):  # the account of a runner is not the one of a chat
        return lines
    try:
        for holder in owned:
            lines.append(account_line(holder))
        others = [f['flow'] for f in flows if f.get('owner') != chat] + [
            chataccount.holder_of(state_root() / 'sessions' / w['session'])
            for w in runs if w.get('owner') != chat]
        for holder in dict.fromkeys(others):
            lines.append(account_line(holder, account.current()))
    except Exception:  # noqa: BLE001 - a hook never blocks normal work
        pass
    return [line for line in lines if line]


def account_line(holder, current=None):
    """The line about the account switch of a holder, or None when there is nothing to do.

    current: the account of this chat when it does not own the holder: then also a switch that
    nobody recorded yet counts. The owner gets a switch that its watch has not reported.
    """
    if current is None and not untold(holder):
        return None
    found = acctswitch.detect(holder, current)
    if not found:
        return None
    if isinstance(holder, Path):
        w = watch_status(chataccount.chain(holder)[-1][0])
        name, works, watched = f"session {w['session']}", w['alive'], w['watched']
        command = f"{AP} next {w['session']} --catch-up"
    else:
        info = load_flow(holder)
        works = not acctswitch.stops(info) and bool(flow_activity(holder, info))
        name, watched = f'flow {holder}', watcher_state(holder)['watched']
        command = f'{AP} flow next --flow {holder}'
    news = current is None or found['switch'] is None
    if not found['moves'] and not (news and (works or found['long_limit'])):
        return None
    return switchreport.hook_line(name, found, command, current is None, watched)


def untold(holder):
    """True when a holder has a line about its account switch that its watch did not report."""
    if not chataccount.pending(holder):
        return False
    folder = chataccount.folder_of(holder)
    file, key = (switchreport.SEEN, 'lines') if isinstance(holder, Path) \
        else (CURSOR, 'switch_lines')
    seen = (read_json(folder / file, {}) or {}).get(key) or 0
    return len(switchreport.switch_lines(folder)) > seen


def cmd_hook(args):
    """Plugin hooks: tell a chat about runs nobody watches and about a change of its account; keep
    the owner chat watching.

    Fails open: any problem means no output, so a hook never blocks normal work.
    """
    try:
        data = json.loads(sys.stdin.read() or '{}')
    except ValueError:
        data = {}
    chat = data.get('session_id')
    owned = record_chat_account(data, chat) if args.event != 'stop' else []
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
    cwd = data.get('cwd') or os.getcwd()
    runs = runs_needing_attention(cwd)
    flows = flows_needing_attention(cwd)
    if args.event == 'stop':
        if data.get('stop_hook_active'):
            return
        mine = [w for w in runs if w.get('owner') and w['owner'] == chat]
        mine_flows = [f for f in flows if f.get('owner') and f['owner'] == chat]
        if mine or mine_flows:
            time.sleep(2)  # a wait started in the background a moment ago may not have its lease yet
            mine = [w for w in mine if not watch_status(state_root() / 'sessions' / w['session'])
                    ['watched'] or not w['alive']]
            mine_flows = [f for f in mine_flows if not watcher_state(f['flow'])['watched']]
        if mine_flows:
            f = mine_flows[0]
            print(json.dumps({'decision': 'block', 'reason': describe_flow(f, chat) + (
                f" Before ending the turn, start `{AP} flow next --flow {f['flow']}` in the "
                'background (Bash timeout 7200000 ms), post its updates and show its question '
                '(autopilot skill: the orchestrator watches its flow).')}))
            return
        if not mine:
            return
        w = mine[0]
        if w['alive']:
            todo = (f"start `{AP} next {w['session']} --catch-up` in the background (Bash timeout "
                    '7200000 ms) and post its updates')
        elif w['needs_resume']:
            todo = ('do this (Bash timeout 7200000 ms), or tell the user why it cannot go on, '
                    f"run `{AP} stop {w['session']}` so that the watchdog does not restart it, and "
                    f"run `{AP} mark-reported {w['session']}`")
        else:
            todo = (f"run `{AP} next {w['session']} --catch-up`, post its updates and the final "
                    f"report, then `{AP} mark-reported {w['session']}`")
        print(json.dumps({'decision': 'block',
                          'reason': describe_run(w, chat) + f' Before ending the turn, {todo} '
                          '(autopilot-run skill, "Staying in Charge").'}))
        return
    # a run between two watches of its chat is watched, also a lost one, which the last watch
    # reported: say nothing about it
    runs = [w for w in runs if not ((w['alive'] or w['needs_resume'])
                                    and w.get('between_watches'))]
    flows = [f for f in flows if not ((f['active'] or f['lost']) and f.get('between_watches'))]
    lines = account_lines(owned, flows, runs, chat) + [
        describe_flow(f, chat) for f in flows] + [describe_run(w, chat) for w in runs]
    if not lines:
        return
    if flows:
        lines.append(f'To take charge of a flow, start `{AP} flow next --flow <flow>` in the '
                     'background: it shows the open question again and posts what was missed. '
                     'Answer the user first; in a chat that did not start the flow, offer this '
                     'instead of doing it.')
    if runs:
        lines.append(f'To take charge here, follow "Staying in Charge" in the autopilot-run '
                     f'skill: `{AP} next <session> --catch-up` posts what was missed. Answer the '
                     'user first; in a chat that did not start the run, offer this instead of '
                     'doing it.')
    print(json.dumps({'hookSpecificOutput': {
        'hookEventName': 'SessionStart' if args.event == 'session-start' else 'UserPromptSubmit',
        'additionalContext': ' '.join(lines)}}))


def cmd_mark_reported(args):
    write_json(session_dir(args.session) / 'reported.json', {'t': now()})
    emit({'ok': True})
