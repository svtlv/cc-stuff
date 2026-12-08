"""The flow watcher: `flow next` gives the orchestrator chat what needs it in one flow; `flow
list` finds the flows of a repository.

It holds the flow watcher lease (flows/<flow>/watcher.json) and blocks until the head of the
question queue is new (or is replayed to a new chat, or was reported but never shown), the
reminder time of the head comes, a session of the flow has notable news, a story changes its state, a session is lost or no
worker watches it, a claimed worker renews no lease for the watch gap, a worker logs an
implement decision that `decide = 0` made, the account of the chat changes, or the timeout ends.

The account of the chat: the start of the call records it; the wait records only a new login in
the same folders. Each poll runs the stored switch (acctswitch), also one that a hook recorded.

The flow cursor (flows/<flow>/seen.json) keeps what was reported: the head, the story states,
the closed questions, the problems and the counts of the `decide = 0` lines and the switch lines.
The update lines of each session continue after the chat's cursor of that session (its seen.json),
are tagged with the story and kind, and go to flows/<flow>/to-post.json for the Stop hook.
"""
import os
import time

from . import acctswitch, chataccount, common, qshow, switchreport, waiting
from .common import die, emit, now, read_json, session_active, write_json
from .timing import clock, NOT_ASKED
from .events import event_line
from .watch import (
    WAIT_QUIET, before_unsaved_prompt, events_since, lease_live, note_to_post, one_line,
    superseded)
from .wake import host_session_id, own_tab
from pathlib import Path

from .flows import (
    FlowError, edit_flow, flow_sessions, lapsed_workers, lease_file, load_flow, queue_summary,
    require_flow, run_flow_command, session_entry, step_id, story_label, unanswered,
    watcher_state)
from .flowcmd import settle_stop
from .questions import poll as poll_queue, unmark_reminder

POLL_S = float(os.environ.get('AUTOPILOT_FLOW_POLL_S', 1))
CURSOR = 'seen.json'  # the flow cursor, in the flow folder
LIVE = ('running', 'waiting', 'restarting', 'starting')


def flow_session_dirs(flow, cache):
    """The session folders of the flow, oldest first; the listing is read again only when the
    sessions folder changes (a new session)."""
    common.on_sessions(flow)
    root = common.state_root() / 'sessions'
    try:
        stamp = root.stat().st_mtime_ns
    except OSError:
        return []
    if cache.get('stamp') != stamp:
        found, complete = [], True
        for d in sorted(root.iterdir()):
            meta = read_json(d / 'session.json', {}) or {}
            if meta.get('flow') == flow:
                found.append((d, meta))
            elif not meta and d.is_dir():  # a new session writes session.json after its folder
                complete = False
        # a folder without session.json may still get one: read the listing again next time
        cache.update(stamp=stamp if complete else None, dirs=found)
    return cache['dirs']


def tag(meta, info=None, waiting_qid=None):
    """The tag of a session's update lines: its story ("Story 3: UserService") and kind.

    A story or session that waits for the user gets ` · waiting for you: <qid>`.
    """
    kind = meta.get('kind') or 'session'
    more = f' · waiting for you: {waiting_qid}' if waiting_qid else ''
    return (f"[{story_label(info, meta['step'])} · {kind}{more}]" if meta.get('step') is not None
            else f'[{kind}{more}]')


def worker_quiet(flow, d, st):
    """Seconds no worker watched the live session d (worker.json and the worker's lease), or
    None while a worker watches it or did so within the watch gap."""
    if not session_active(st):
        return None
    lease = read_json(d / 'worker.json', {}) or {}
    if lease_live(lease):
        return None
    last = lease.get('ended') or lease.get('started') or 0
    if lease.get('worker'):  # the worker is busy elsewhere (a question wait): its lease counts
        last = max(last, (read_json(lease_file(flow, lease['worker']), {}) or {}).get('t') or 0)
    last = last or st.get('started') or 0
    quiet = now() - last if last else None
    return quiet if quiet is not None and quiet > common.WATCH_GAP_S else None


def not_asked(folder):
    """The implement decisions that workers logged in the flow log because of `decide = 0`.

    A queue answer has a qid and comes as a closed question, so it is not one of them.
    """
    return [d for d in common.read_jsonl(folder / 'decisions.jsonl')
            if d.get('by') == 'auto' and d.get('reason') == NOT_ASKED and not d.get('qid')]


def restores(folder):
    """The restores from the state mirror (mirror.py) in the flow log."""
    return [d for d in common.read_jsonl(folder / 'decisions.jsonl') if d.get('restored')]


def new_chat(old, cursor, owner):
    """True when this watch starts the lease of a new chat (a replacement chat).

    With chat ids it compares the chat with the chat the cursor reported to. A host without
    them counts a lease that ended more than the watch gap ago (or none) as a new chat.
    """
    if owner and cursor.get('chat'):
        return owner != cursor['chat']
    if lease_live(old):
        return False
    return not old.get('ended') or now() - old['ended'] > common.WATCH_GAP_S


class FlowWatch:
    """One `flow next` call: the checks of each poll and the report they make."""

    def __init__(self, flow):
        self.flow = flow
        self.folder = common.flow_dir(flow)
        self.cursor = read_json(self.folder / CURSOR, {}) or {}
        self.cache = {}
        self.first = True  # the first check of this call

    def check(self, replay):
        """What needs the chat now: a dict of findings (empty: nothing yet)."""
        flow, cur, found = self.flow, self.cursor, {}
        settle_stop(flow)  # a stopping flow ends its finished claims, then becomes stopped
        info = load_flow(flow) or {}
        state = info.get('state') or 'active'
        if state != (cur.get('state') or 'active'):
            found['flow_state'] = {'from': cur.get('state') or 'active', 'to': state}
        skipped = not_asked(self.folder)
        if skipped[cur.get('not_asked') or 0:]:
            found['not_asked'] = skipped[cur.get('not_asked') or 0:]
        switch_lines = switchreport.switch_lines(self.folder)
        switches = switchreport.unseen(switch_lines, cur.get('switch_lines') or 0)
        if switches:
            found['switches'] = switches
        restored = restores(self.folder)
        if restored[cur.get('restored') or 0:]:
            found['restored'] = restored[cur.get('restored') or 0:]
        questions, head, due = poll_queue(flow)
        if head:
            new = head['qid'] != cur.get('head')
            # a new switch: the user can be in a new chat, or away from the open question
            replay = replay or any(x['first'] for x in switches)
            # a head that an earlier call reported but the chat never marked shown comes again
            unshown = self.first and not new and not head['shown']
            if new or replay or due or unshown:
                found['question'] = dict(
                    head, replay=bool(replay) and not new, reminder=due, not_shown=unshown,
                    text=qshow.plain_form(head, head['default_in_s']))
        self.first = False
        closed = set(cur.get('closed') or [])
        news = [q for q in questions if q['state'] != 'open' and q['qid'] not in closed and (
            q['state'] == 'stale' or (q.get('answer') or {}).get('by') == 'auto')]
        if news:
            found['closed'] = news
        old_steps = cur.get('steps')
        steps = {sid: s.get('state') for sid, s in (info.get('steps') or {}).items()}
        if old_steps is not None and steps != old_steps:
            # a story that appears queued (design start) is no change of state
            changed = [{'step': sid, 'from': old_steps.get(sid), 'to': state,
                        'title': (info['steps'][sid] or {}).get('title'),
                        'reason': (info['steps'][sid] or {}).get('reason')}
                       for sid, state in steps.items() if old_steps.get(sid) != state
                       and not (sid not in old_steps and state == 'queued')]
            if changed:
                found['steps'] = changed
        lost, unwatched, sessions, quiet_sessions = [], [], [], set()
        for d, meta in flow_session_dirs(flow, self.cache):
            st = read_json(d / 'state.json', {}) or {}
            seen = (read_json(d / 'seen.json', {}) or {}).get('seq', 0)
            fresh = before_unsaved_prompt(st, events_since(d, st, seen))
            sessions.append((d, meta, st, fresh))
            if st.get('status') in LIVE and st.get('status') != 'starting' \
                    and common.owner_gone(st.get('pid'), st.get('pid_token')):
                if d.name not in (cur.get('lost') or []) \
                        and not acctswitch.explains_loss(flow, d):
                    lost.append({'session': d.name, 'kind': meta.get('kind'),
                                 'step': meta.get('step'), 'status': st.get('status'),
                                 'last_error': st.get('last_error'),
                                 'log': str(d / 'output.log')})
                continue
            quiet = worker_quiet(flow, d, st)
            if quiet is not None:
                quiet_sessions.add(d.name)
            if quiet is not None and d.name not in (cur.get('unwatched') or {}):
                unwatched.append({'session': d.name, 'kind': meta.get('kind'),
                                  'step': meta.get('step'), 'quiet_s': int(quiet),
                                  'worker': (read_json(d / 'worker.json', {}) or {}).get('worker')})
        if any(e['kind'] not in WAIT_QUIET for _, _, _, fresh in sessions for e in fresh):
            found['news'] = True
        if lost:
            found['lost'] = lost
        if unwatched:
            found['unwatched'] = unwatched
        lapsed = [w for w in lapsed_workers(flow, info)
                  if (cur.get('lapsed') or {}).get(w['worker']) != w['since']]
        if lapsed:
            found['lapsed'] = lapsed
        self.last = {'info': info, 'questions': questions, 'head': head, 'steps': steps,
                     'state': state, 'not_asked': len(skipped), 'restored': len(restored),
                     'switch_lines': len(switch_lines),
                     'sessions': sessions, 'quiet_sessions': quiet_sessions}
        return found

    def report(self, found):
        """The report of found plus the update lines of every session; moves the cursors."""
        last, cur = self.last, self.cursor
        workers, waiting_sessions = waiting.waiting_map(
            self.flow, [q for q in last['questions'] if unanswered(q)])
        stories = waiting.waiting_stories(last['info'], workers)
        updates = [f"⏩ {d.get('text')} ({NOT_ASKED})" for d in found.get('not_asked') or []]
        updates += [f"♻ {d.get('text')}" for d in found.get('restored') or []]
        for d, meta, st, fresh in last['sessions']:
            step = step_id(meta.get('step'))
            label = tag(meta, last['info'],
                        waiting_sessions.get(d.name) or (stories.get(step) if step else None))
            lines = [f'{label} {line}' for line in (event_line(e) for e in fresh) if line]
            updates += lines
            if fresh:
                # past every event shown here, also one that the state does not hold yet
                write_json(d / 'seen.json', {'seq': max(
                    [st.get('seq', 0)] + [e.get('seq', 0) for e in fresh]), 't': now()})
        info, steps = last['info'], last['info'].get('steps') or {}
        states = [s.get('state') for s in steps.values()]
        active = {sid: s.get('state') for sid, s in steps.items()
                  if s.get('state') in ('planning', 'running', 'merging', 'blocked', 'failed')}
        questions = last['questions']
        head = last['head']
        out = {'flow': self.flow, 'kind': info.get('kind'), 'stage': info.get('stage'),
               'state': last['state'], 'flow_state': found.get('flow_state'),
               'task': info.get('task'), 'switches': found.get('switches') or [],
               'epic': (info.get('design') or {}).get('title'),
               'stories': {'done': states.count('done'), 'total': len(states),
                           'active': active} if steps else None,
               'open_questions': sum(unanswered(q) for q in questions),
               'waiting_for_you': [{'worker': w, 'qid': qid} for w, qid in workers.items()],
               'updates': updates, 'question': found.get('question'),
               'closed': [{'qid': q['qid'], 'state': q['state'], 'question': q['question'],
                           'answer': q.get('answer'), 'stale_reason': q.get('stale_reason'),
                           'accept_error': q.get('accept_error')}
                          for q in found.get('closed') or []],
               'steps_changed': found.get('steps') or [], 'lost': found.get('lost') or [],
               'unwatched': found.get('unwatched') or [], 'lapsed': found.get('lapsed') or [],
               'titles': {sid: st.get('title') for sid, st in steps.items()}}
        out['heartbeat'] = not (updates or any(out[k] for k in (
            'question', 'closed', 'steps_changed', 'lost', 'unwatched', 'lapsed', 'flow_state',
            'switches')))
        # the cursor: what this chat has now; problems that went away may be reported again
        lapsed_now = {w['worker']: w['since'] for w in lapsed_workers(self.flow, info)}
        reported_lapsed = dict(cur.get('lapsed') or {}, **{w['worker']: w['since']
                                                          for w in out['lapsed']})
        cur.update(
            head=head['qid'] if head else None, steps=last['steps'], state=last['state'],
            # every closed id: the records stay, so a dropped id is news again at each call
            closed=sorted(q['qid'] for q in questions if q['state'] != 'open'),
            lost=sorted(set(cur.get('lost') or []) | {x['session'] for x in out['lost']}),
            not_asked=last['not_asked'], restored=last['restored'],
            switch_lines=last['switch_lines'],
            unwatched={sid: t for sid, t in dict(
                cur.get('unwatched') or {},
                **{x['session']: now() for x in out['unwatched']}).items()
                if sid in last['quiet_sessions']},
            lapsed={k: v for k, v in reported_lapsed.items() if lapsed_now.get(k) == v},
            t=now())
        write_json(self.folder / CURSOR, cur)
        note_to_post(self.folder, updates)
        return out


def watch_lock(folder):
    """Held while a `flow next` takes over the watch, and while it reports: one report each."""
    return common.file_lock(folder / 'watcher.lock')


def holds_watch(folder):
    """True while no newer `flow next` has taken over the watch of this process."""
    return (read_json(folder / 'watcher.json', {}) or {}).get('pid') == os.getpid()


def flow_next(flow, timeout):
    """Block until something in the flow needs the chat; the report, or None when superseded."""
    require_flow(flow)
    folder = common.flow_dir(flow)
    owner, tab = host_session_id(), own_tab()
    login = switchreport.LoginFile()  # before the account is read: a later login changes the file
    me = {'pid': os.getpid(), 'owner': owner, 'started': now()}
    with watch_lock(folder):
        watch = FlowWatch(flow)  # reads the cursor after the report of the older call
        old = read_json(folder / 'watcher.json', {}) or {}
        replay = new_chat(old, watch.cursor, owner)
        write_json(folder / 'watcher.json', me)  # a newer flow next replaces this one
        # still under the lock: an older call never writes its chat over that of a newer one
        info = require_flow(flow)
        if (owner and info.get('owner') != owner) or (tab and info.get('tab') != tab):
            with edit_flow(flow) as fresh:  # the chat that watches now is in charge, in its tab
                fresh['owner'] = owner or fresh.get('owner')
                fresh['tab'] = tab or fresh.get('tab')
        # outside the block above: a flow whose owner is already right still gets its record
        chataccount.record_chat(flow, owner)
    if replay:  # a new chat hears about every open problem again
        watch.cursor.update(chat=owner, lost=[], unwatched={}, lapsed={},
                            switch_lines=switchreport.for_new_chat(
                                load_flow(flow) or {}, switchreport.switch_lines(folder),
                                watch.cursor.get('switch_lines') or 0))
    end = now() + timeout
    while True:
        acctswitch.switch(flow)  # with the stored account: an old process does no harm
        found = watch.check(replay)
        if found or now() >= end:
            break
        if superseded(folder / 'watcher.json', me, folder / 'watcher.lock'):
            return None
        time.sleep(POLL_S)
        if login.changed():
            with watch_lock(folder):
                if holds_watch(folder):
                    chataccount.record_chat(flow, owner, login_only=True)
    with watch_lock(folder):
        if (read_json(folder / 'watcher.json') or me).get('pid') != os.getpid():
            if (found.get('question') or {}).get('reminder'):
                unmark_reminder(flow, found['question']['qid'])
            return None
        # the chat starts the next watch in a moment: the hooks must not call that gap unwatched
        write_json(folder / 'watcher.json', {'pid': None, 'owner': owner, 'ended': now()})
        return watch.report(found)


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


def named(out):
    """The story titles of a report as tag() takes them (a flow.json shape)."""
    return {'steps': {sid: {'title': t} for sid, t in (out.get('titles') or {}).items()}}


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
    if out.get('flow_state'):
        lines.append(f"FLOW {out['flow_state']['from']} → {out['flow_state']['to']}")
    lines += switchreport.block_lines(out.get('switches') or [], flow, named(out))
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
        lines.append(f"LOST session {s['session']} ({tag(s, named(out))[1:-1]}): "
                     f"{s['status']} but its supervisor exited · log: {s['log']} · {recover}")
    for s in out.get('unwatched') or []:
        who = f" (worker {s['worker']})" if s.get('worker') else ''
        lines.append(f"NO WORKER session {s['session']} ({tag(s, named(out))[1:-1]}){who}: "
                     f"no worker watched it for {round(s['quiet_s'] / 60)} min · {recover}")
    for w in out.get('lapsed') or []:
        where = w['stage'] + (f", Story {w['step']}" if w.get('step') is not None else '')
        lines.append(f"QUIET WORKER {w['worker']} ({where}): no lease for "
                     f"{round(w['quiet_s'] / 60)} min · check it, then {recover}")
    if out.get('question'):
        lines += question_lines(out['question'])
    if out.get('heartbeat'):
        lines.append(f'NO NEWS · run {ap} flow next --flow {flow} again')
    else:
        lines.append(f'next: run {ap} flow next --flow {flow} again')
    if out.get('question'):  # the form is the last block of the text
        lines += form_lines(out['question'])
    return '\n'.join(lines)


def sessions_by_flow(limit=200):
    """{flow: its sessions, oldest first} over the newest limit sessions: one scan for many flows."""
    root = common.state_root() / 'sessions'
    out = {}
    for d in sorted(root.iterdir(), reverse=True)[:limit] if root.exists() else []:
        meta = read_json(d / 'session.json', {}) or {}
        if meta.get('flow'):
            out.setdefault(meta['flow'], []).insert(0, session_entry(d, meta))
    return out


WORK_LEFT = ('queued', 'planning', 'running', 'merging')  # step states that need more work


def flow_activity(flow, info, sessions=None):
    """Why the flow still runs (empty: it ended or was left): claims, questions, sessions, steps."""
    why = []
    sessions = flow_sessions(flow) if sessions is None else sessions
    active = sorted(k for k, w in (info.get('workers') or {}).items() if w.get('state') == 'active')
    if active:
        why.append(f"active worker(s) {', '.join(active)}")
    queue = queue_summary(flow)
    if queue['open']:
        why.append(f"{queue['open']} open question(s)")
    live = [s['session'] for s in sessions if s['alive']]
    if live:
        why.append(f'{len(live)} live session(s)')
    left = [sid for sid, s in (info.get('steps') or {}).items() if s.get('state') in WORK_LEFT]
    if left and info.get('state') not in ('stopping', 'stopped'):  # a stop leaves stories as they are
        why.append(f"stories left: {', '.join(left)}")
    return why


def same_checkout(info, common_dir, cache):
    """True when the flow was started in the repository whose common Git folder is common_dir."""
    if info.get('git_dir'):
        return Path(info['git_dir']) == common_dir
    repo = info.get('repo')
    if repo not in cache:
        cache[repo] = common.git_common_dir(repo) if repo and Path(repo).is_dir() else None
    return cache[repo] == common_dir


def recent_folders(root, limit):
    """The flow folders of root, the last changed first (all of them without a limit)."""
    def changed(folder):
        try:
            return folder.stat().st_mtime
        except OSError:
            return 0
    folders = sorted(root.iterdir(), key=changed, reverse=True) if root.is_dir() else []
    return folders[:limit] if limit else folders


def flow_list(repo=None, active_only=False, limit=None):
    """The flows of a repository (the main checkout or any linked worktree), newest first.

    repo is a folder of the repository (default: the current folder); outside a repository
    every flow is listed. With active_only, only flows that still run. With limit, only the
    limit flow folders changed last are read (the hooks run on every prompt).
    """
    root = common.state_root() / 'flows'
    common_dir = common.git_common_dir(repo) if repo or common.git_root() else None
    if repo and common_dir is None:
        raise FlowError(f'not a git repository: {repo}')
    found, cache, index = [], {}, None
    for folder in recent_folders(root, limit):
        info = load_flow(folder.name)
        if info is None or (common_dir and not same_checkout(info, common_dir, cache)):
            continue
        index = sessions_by_flow() if index is None else index
        sessions = index.get(folder.name, [])
        why = flow_activity(folder.name, info, sessions)
        if active_only and not why:
            continue
        steps = info.get('steps') or {}
        queue = queue_summary(folder.name)
        found.append({
            'flow': folder.name, 'kind': info.get('kind'), 'stage': info.get('stage'),
            'task': info.get('task'), 'repo': info.get('repo'), 'owner': info.get('owner'),
            'created': info.get('created'), 'created_iso': info.get('created_iso'),
            'active': bool(why), 'why_active': why, **watcher_state(folder.name),
            'open_questions': queue['open'], 'head': queue['head'],
            'stories': {'done': sum(s.get('state') == 'done' for s in steps.values()),
                        'total': len(steps)} if steps else None,
            'sessions': [x['session'] for x in sessions],
            'next': f'flow next --flow {folder.name}'})
    found.sort(key=lambda f: f.get('created') or 0, reverse=True)
    return found


def cmd_flow_list(args):
    def listed():
        flows = flow_list(args.repo, args.active)
        return {'repo': args.repo or common.git_root(), 'active_only': bool(args.active),
                'count': len(flows), 'flows': flows}
    run_flow_command(listed)


def cmd_flow_next(args):
    """The one call of the orchestrator chat: block until the flow needs it, then print text."""
    try:
        out = flow_next(args.flow, args.timeout)
    except (FlowError, common.LockTimeout) as exc:
        die(str(exc))
    if out is None:
        print(f'flow {args.flow}: a newer watch took over; nothing to report')
        return
    if args.json:
        emit(out)
        return
    print(flow_text(out))
