"""Watch a session: reports, events, watch status and the wait and next commands."""
import contextlib
import os
import time

from . import common, grouped, guard, watchdog
from .patterns import REVIEW_ALL, REVIEW_NONE
from .common import (
    clean_line, emit, now, one_line, read_json, read_jsonl, session_active, session_dir,
    write_json)
from .timing import clock
from .limits import limit_view
from .wake import host_session_id, own_tab
from .sessions import in_repo, session_lost
from .events import current_run, event_line, model_label
from .flows import flow_questions, load_flow, story_label, watcher_state, worker_lease


def report(sdir, st, since, with_routine=True):
    """The state of a session and its events after since (with_routine: also the routine ones)."""
    meta = read_json(sdir / 'session.json', {})
    log = sdir / 'output.log'
    activity = []
    if log.exists():
        with open(log, 'rb') as fh:
            offset = max(0, log.stat().st_size - 16000)
            fh.seek(offset)
            tail = fh.read().decode('utf-8', 'replace').splitlines()[1 if offset else 0:]
        activity = [clean_line(l)[:220] for l in tail if clean_line(l)
                    and not clean_line(l).startswith('=====')][-10:]
    alive = not common.owner_gone(st.get('pid'), st.get('pid_token'))
    status, waiting = st.get('status'), st.get('waiting')
    fresh = before_unsaved_prompt(st, events_since(sdir, st, since))
    shown = fresh if with_routine else [e for e in fresh if not grouped.routine(e)]
    if answer_pending(sdir, st):
        status, waiting = 'running', None
    if status in ('running', 'waiting', 'restarting', 'starting') and not alive:
        status = 'lost'
    # no time when nothing answers by itself: no safe answer was there at the deadline, or a
    # queue question holds the safety deadline
    timed = bool(waiting and waiting.get('deadline') and not waiting.get('needs_input')
                 and not (waiting.get('queue') and claimed(sdir, meta, waiting)))
    return {
        'session': sdir.name, 'kind': meta.get('kind'), 'target': meta.get('target'),
        'status': status, 'seq': max([st.get('seq', 0)] + [e.get('seq', 0) for e in fresh]),
        'new_events': [dict(e, line=event_line(e)) for e in shown],
        'updates': [event_line(e) for e in shown if event_line(e)],
        'phase': st.get('phase'), 'section': st.get('section'), 'tasks': st.get('tasks'),
        'waiting': waiting, 'plan_file': st.get('plan_file'), 'epic_file': st.get('epic_file'),
        'flow': meta.get('flow'),
        'auto_answer_in_s': max(0, int(waiting['deadline'] - now())) if timed else None,
        'auto_answer': (waiting or {}).get('policy_key'),
        'attempt': st.get('attempt'), 'restarts': len(st.get('restarts', [])),
        'last_error': st.get('last_error'), 'recent_errors': st.get('errors', [])[-3:],
        'elapsed_min': round((now() - st.get('started', now())) / 60, 1),
        'limit': limit_view(st.get('limit')),
        'model': st.get('model'), 'executor': meta.get('executor'),
        'activity': activity, 'log': str(log),
        'last_write': guard.last_write(sdir, st), **after_loss(sdir, st),
    }


def after_loss(sdir, st, everyone=None):
    """How the work of a lost session goes on; nothing is set for any other session.

    resumed_as      the session that goes on for it, also after its end
    resume          else the command that resumes it
    resume_problem  or why the user must look at it before a resume: its folder or its branch
    no_resume       or why it needs no resume: a stop, an end or a newer session
    needs_resume    the watchdog guards it, and no newer session, stop or end is in the way:
                    a chat that does not know it must hear about it

    everyone: {id: watchdog.Session} of the state root, from a caller that has many sessions.
    """
    out = {'resumed_as': None, 'resume': None, 'resume_problem': None, 'no_resume': None,
           'needs_resume': False}
    lost = session_lost(st)
    if not lost and not (st.get('last_error') or '').startswith('resumed as '):  # by resume
        return out
    everyone = watchdog.load_sessions() if everyone is None else everyone
    out['resumed_as'] = guard.resumed_as(sdir.name, {sid: s.meta for sid, s in everyone.items()},
                                         {sid for sid, s in everyone.items() if s.st.get('pid')})
    if not lost or out['resumed_as']:
        return out
    out['resume'] = f'AP resume {sdir.name}'
    s = everyone.get(sdir.name)
    if s and s.guard:
        with contextlib.suppress(Exception):  # a damaged record: the command stays
            reason = watchdog.not_allowed(s, everyone, watchdog.open_resume(s))
            if reason:
                out.update(resume=None, no_resume=reason)
                return out
            out['needs_resume'] = True
            problem = guard.folder_problem(s.meta, s.guard)
            if problem:
                out.update(resume=None, resume_problem=problem)
    return out


def tail_run(path, top):
    """The current run at the end of events.jsonl, back to seq top + 1 or earlier.

    The read starts small and grows until it holds that place or the whole log, so a long
    last line costs about its own size and not a read of the full log at each poll.
    """
    size = path.stat().st_size if path.exists() else 0
    tail = 16384
    while True:
        run = current_run(read_jsonl(path, tail=tail))
        if tail >= size or (run and run[0].get('seq', 0) <= top + 1):
            return run
        tail *= 4


def events_since(sdir, st, since):
    """Events after since: from state (the last 40), or the full timeline when older.

    The supervisor logs an event before it saves the state, so the end of events.jsonl can
    hold an event that a kill left out of the state: it is added too."""
    recent = st.get('events', [])
    path = sdir / 'events.jsonl'
    if recent and recent[0]['seq'] <= since + 1:
        top = max(since, recent[-1]['seq'])
        later = [e for e in tail_run(path, top) if e.get('seq', 0) > top]
        return [e for e in recent if e['seq'] > since] + later
    out = [e for e in current_run(read_jsonl(path)) if e.get('seq', 0) > since]
    return out or [e for e in recent if e['seq'] > since]


def before_unsaved_prompt(st, events):
    """The events up to the first prompt that st does not hold yet.

    Its event can reach events.jsonl before the state is saved. A report of st cannot show that
    prompt, so its cursor must not pass it: the next watch would never wake for it.
    """
    held = (st.get('waiting') or {}).get('id')
    for i, e in enumerate(events):
        if e.get('kind') == 'waiting' and e.get('seq', 0) > st.get('seq', 0) \
                and (e.get('prompt') or {}).get('id') != held:
            return events[:i]
    return events


WATCH_GAP_S = common.WATCH_GAP_S  # a chat restarts its watch within this time


def short_text(text, limit=80):
    """The first line of a long text (a task description can be kilobytes), cut to limit."""
    first = (str(text or '').strip().splitlines() or [''])[0].strip()
    return first if len(first) <= limit else first[:limit - 3].rstrip() + '...'


def lease_live(lease):
    return bool(lease.get('pid')) and common.pid_alive(lease.get('pid'))


def watch_status(sdir, everyone=None):
    """Who watches a run, how much the chat has not seen yet, and how a lost one goes on (everyone:
    see after_loss).

    A session of a flow with flow.json is watched by the flow's chat through `flow next`: only
    the flow watcher lease counts, and the owner is the flow's owner. A worker lease
    (worker.json, from `next --worker`) is shown as `worker_watched` and never counts as a chat.
    """
    meta = read_json(sdir / 'session.json', {}) or {}
    st = read_json(sdir / 'state.json', {}) or {}
    seen = (read_json(sdir / 'seen.json', {}) or {}).get('seq', 0)
    alive = session_active(st)
    unseen = [e for e in events_since(sdir, st, seen) if event_line(e)]
    tasks = st.get('tasks') or {}
    info = load_flow(meta.get('flow')) if meta.get('flow') else None
    if info is not None:
        lease = watcher_state(meta['flow'])
        watched, between, owner = lease['watched'], lease['between_watches'], info.get('owner')
    else:
        watcher = read_json(sdir / 'watcher.json', {}) or {}
        watched, owner = lease_live(watcher), meta.get('owner')
        between = not watcher.get('pid') and now() - (watcher.get('ended') or 0) \
            < common.WATCH_GAP_S
    worker = read_json(sdir / 'worker.json', {}) or {}
    source = meta.get('restore_from')
    return {'session': sdir.name, 'kind': meta.get('kind'), 'target': meta.get('target'),
            'flow': meta.get('flow'), 'step': meta.get('step'), 'flow_watch': info is not None,
            'status': st.get('status') if alive or st.get('status') in
            ('done', 'failed', 'stopped') else 'lost',
            'alive': alive, 'owner': owner, 'watched': watched, 'between_watches': between,
            'worker': worker.get('worker'), 'worker_watched': lease_live(worker),
            'seen': seen, 'seq': st.get('seq', 0), 'unseen_updates': len(unseen),
            'waiting': bool(st.get('waiting')), 'tasks': tasks,
            'last_write': guard.last_write(sdir, st), 'limit': limit_view(st.get('limit')),
            'resumed_from': {'session': source, 'last_write': guard.last_write(
                sdir.parent / source, read_json(sdir.parent / source / 'state.json', {}) or {})}
            if source else None, **after_loss(sdir, st, everyone),
            'reported': bool((read_json(sdir / 'reported.json', {}) or {}).get('t'))}


def recent_sessions(everyone):
    """The sessions that can need a chat, the newest first: the newest 40, and each older one
    that is guarded and lost."""
    newest = sorted(everyone.values(), key=lambda s: s.id, reverse=True)
    return newest[:40] + [s for s in newest[40:] if s.guard and session_lost(s.st)]


def unreported_end(w):
    """True for a session (its watch_status) that does not run and that the chat must hear about:
    its end was not seen, or it is lost and waits for a resume."""
    return not w['alive'] and not w['reported'] and bool(w['unseen_updates'] or w['needs_resume'])


def cmd_watch_status(args):
    """For the chat wake cron and a new chat: runs of this repo that need a chat's attention."""
    if args.session:
        emit({'sessions': [watch_status(session_dir(args.session))]})
        return
    repo, everyone = common.git_root(), watchdog.load_sessions()
    found = [watch_status(s.dir, everyone) for s in recent_sessions(everyone)
             if not repo or in_repo(s.meta, repo)]
    emit({'sessions': [w for w in found if w['alive'] or unreported_end(w)]})


def answer_pending(sdir, st):
    """True while an answer to the current prompt sits unprocessed in the inbox."""
    waiting = st.get('waiting') or {}
    sent = read_json(sdir / 'answered.json', {}) or {}
    return st.get('status') == 'waiting' and bool(waiting) and \
        sent.get('prompt_id') == waiting.get('id')


def queue_lock(flow, wait=None):
    """The lock of the question queue of a flow."""
    return common.file_lock(common.flow_dir(flow) / 'questions.lock', wait=wait)


def answer_lock(sdir, wait=None):
    """The lock of the open prompt of a session: every command that answers, recommends or
    extends checks the prompt and writes under it, and the deadline decides under it."""
    return common.file_lock(sdir / 'answer.lock', wait=wait)


def claimed(sdir, meta, waiting):
    """True while a question of the flow's queue claims this queued session prompt: it is open
    (the queue head timer decides) or answered (its answer is on the way). A stale or cancelled
    question claims nothing: the safety deadline of the prompt applies again."""
    flow = meta.get('flow')
    return bool(flow) and any(
        q.get('session') == sdir.name and q.get('prompt_id') == waiting.get('id')
        and q.get('state') in ('open', 'answered') for q in flow_questions(flow))


WAIT_QUIET = {'section', 'started', 'answered', 'auto-answer', 'waiting', 'limit-retry',
              'transient', 'extended', 'wake', 'sleep-guard', 'prompt-restored'}


def seen_file(worker):
    """The cursor of a watch: the chat's (seen.json) or the worker's (worker-seen.json)."""
    return 'worker-seen.json' if worker else 'seen.json'


def superseded(path, me, lock):
    """True when a newer watch holds the lease at path. A lease that is gone went with the
    state folder (leases are not mirrored): this watch writes it again and goes on."""
    held = read_json(path)
    if held is None:
        with common.file_lock(lock):
            held = read_json(path)
            if held is None:
                write_json(path, me)
                return False
    return held.get('pid') != me['pid']


def watch(sdir, cursor, timeout, any_event=False, worker=None, taken=None, until=None):
    """Block until something needs the agent; return the report, or None when superseded.

    cursor() gives (since, prompt_after). It runs under the watch lock, which also covers the
    report: a replaced watch reports nothing, and the newer one starts after an older report.

    A prompt wakes the agent only when its id is above prompt_after (None: any open prompt),
    so one prompt wakes the chat once; after that the watch goes on until a reminder, an
    auto-answer or another event arrives.

    With worker (a flow worker label) the watch holds the worker lease (worker.json) instead
    of the chat's watcher lease, keeps the owner and tab of the session, moves the worker's
    own cursor (worker-seen.json) and renews the worker's flow lease while it waits. A routine
    event (grouped) does not end its wait and is not in its report: the flow's chat gets it.
    With any_event it gets every event.

    taken() runs once, under the watch lock, after the chat became the owner of the session.
    until() runs at each poll, before the state is read: True ends the wait, False goes on
    whatever the state says, None leaves it to the state.
    """
    end = now() + timeout
    with_routine = any_event or not worker  # a worker leaves the routine events to the chat
    lease = 'worker.json' if worker else 'watcher.json'
    lock = (sdir / lease).with_suffix('.lock')
    tab = own_tab()
    # one watcher per run: a newer wait replaces an older one, which then exits quietly
    with common.file_lock(lock):
        since, prompt_after = cursor()
        me = {'pid': os.getpid(), 'owner': host_session_id(), 'since': since, 'started': now(),
              **({'worker': worker} if worker else {})}
        write_json(sdir / lease, me)
        meta = read_json(sdir / 'session.json', {}) or {}
        if not worker and meta and ((me['owner'] and meta.get('owner') != me['owner'])
                                    or (tab and meta.get('tab') != tab)):
            # the chat that watches now is the one in charge, in the tab it runs in; written
            # under the lock, so an older watch never writes over a newer one. A new chat with
            # no tab drops the old one: nothing goes to the pane of an earlier chat
            meta['owner'] = me['owner'] or meta.get('owner')
            meta['tab'] = tab
            write_json(sdir / 'session.json', meta)
        if taken:
            taken()
    with worker_lease(meta.get('flow'), worker, 'watch'):
        while True:
            if not (sdir / 'state.json').exists():
                common.on_missing(sdir)  # a lost state folder: the mirror brings it back
            report_now = until() if until else None
            st = read_json(sdir / 'state.json', {}) or {}
            fresh = [e for e in st.get('events', []) if e['seq'] > since]
            prompt = st.get('waiting') or {}
            new_prompt = st.get('status') == 'waiting' and not answer_pending(sdir, st) and (
                prompt_after is None or prompt.get('id', 0) > prompt_after)
            ended = st.get('status') in ('done', 'failed', 'stopped')
            if report_now is None:
                report_now = new_prompt or ended \
                    or common.owner_gone(st.get('pid'), st.get('pid_token')) \
                    and st.get('status') != 'starting' \
                    or any(e['kind'] not in WAIT_QUIET
                           and (with_routine or not grouped.routine(e))
                           for e in fresh) or any_event and fresh
            if report_now or now() >= end:
                break
            if superseded(sdir / lease, me, lock):
                return None
            time.sleep(1)
    with common.file_lock(lock):
        if (read_json(sdir / lease) or me).get('pid') != os.getpid():
            return None
        # keep when the watch ended: the chat starts the next one in a moment, and the hooks
        # must not call that normal gap "no chat is watching"
        write_json(sdir / lease, {'pid': None, 'owner': me['owner'], 'ended': now(),
                                  **({'worker': worker} if worker else {})})
        out = report(sdir, st, since, with_routine)
        if since <= out['seq']:  # it reported everything between since and seq
            write_json(sdir / seen_file(worker), {'seq': out['seq'], 't': now(),
                                                  **({'worker': worker} if worker else {})})
    out['heartbeat'] = not [e for e in out['new_events'] if e['kind'] not in WAIT_QUIET] \
        and not new_prompt and out['status'] not in ('done', 'failed', 'stopped', 'lost')
    return out


def cmd_wait(args):
    """Block until something needs the agent: a new prompt, a notable event, the end, or timeout."""
    sdir = session_dir(args.session)
    worker = getattr(args, 'worker', None)

    def cursor():
        since = args.since
        if args.catch_up:
            since = (read_json(sdir / seen_file(worker), {}) or {}).get('seq', 0)
        if since is None:
            since = (read_json(sdir / 'state.json', {}) or {}).get('seq', 0)
        return since, args.since

    out = watch(sdir, cursor, args.timeout, args.any, worker=worker)
    if out is None:
        emit({'session': sdir.name, 'superseded': True,
              'note': 'a newer wait watches this run; nothing to report'})
        return
    emit(out)


def limit_line(limit):
    """A rate-limit episode (limit_view) in one line."""
    return f"LIMIT {limit.get('tool') or ''} {limit.get('message') or ''}".strip() \
        + (f" · resets {clock(limit['resets_in_s'])}" if limit.get('resets_in_s') else '')


def loss_lines(out, worker=None):
    """The lines of `next` about a lost session (after_loss): the last write, and what to run."""
    def then(session):
        return f'AP next {session}' + (f' --worker {worker}' if worker else '')
    new, lines = out.get('resumed_as'), []
    if out.get('status') == 'lost':
        lines.append(f"last write: {out.get('last_write') or 'unknown'}")
    if new:
        lines.append(f'RESUMED as {new}: run {then(new)}')
    elif out.get('resume'):
        lines.append(f"resume: run {out['resume']} now, then {then('<the session that it returns>')}")
    elif out.get('resume_problem'):
        lines.append(f"no resume yet, the user must look first: {out['resume_problem']}")
    elif out.get('no_resume'):
        lines.append(f"no resume needed: {out['no_resume']}")
    return lines


def next_text(out, sdir, worker=None):
    """The `next` report as short plain text: one line per fact, the open prompt last.

    For a worker (`next --worker`) the "run again" line keeps --worker, and a prompt of a
    queue session also shows how to relay it to the flow's question queue.
    """
    sid = out['session']
    ap = 'AP'
    again = f'{ap} next {sid}' + (f' --worker {worker}' if worker else '')
    story = f" · {out['story']}" if out.get('story') else ''
    head = [f"session {sid}{story} · {out.get('kind')} · {out.get('status')}"]
    if out.get('section'):
        head.append(out['section'])
    tasks = out.get('tasks') or {}
    if tasks.get('total'):
        head.append(f"tasks {tasks.get('done')}/{tasks.get('total')}")
    model = out.get('model') or {}
    if model.get('model'):
        head.append(model_label(model))
    lines = [' · '.join(head)]
    lines += out.get('updates') or []
    limit = out.get('limit')
    if limit:
        lines.append(limit_line(limit))
    status = out.get('status')
    w = out.get('waiting')
    changed = out.get('account_changed') or {}
    lines += changed.get('lines') or []
    if changed.get('new_session'):  # the rest is about the old session
        return '\n'.join([*lines, f"seq {out.get('seq')}"])
    if out.get('heartbeat'):
        open_id = f" · prompt {w.get('id')} still open" if status == 'waiting' and w else ''
        lines += [f'NO NEWS{open_id} · run {again} again', f"seq {out.get('seq')}"]
        return '\n'.join(lines)
    if status == 'waiting' and w:
        rec = (read_json(sdir / 'recommend.json', {}) or {})
        rec = rec if rec.get('prompt_id') == w.get('id') else {}
        left = out.get('auto_answer_in_s')
        if w.get('needs_input') and not claimed(sdir, {'flow': out.get('flow')}, w):
            when = 'still needs input: no safe answer at the deadline'
        elif not w.get('queue'):
            when = (f'auto-answer at {clock(left)}' if left is not None
                    else 'no auto-answer: waits for the user')
        elif left is not None:
            when = f'safety answer at {clock(left)}, question add replaces it'
        else:  # a deadline with no time left to show: a queue question holds it
            when = ('in the question queue: its head timer decides' if w.get('deadline')
                    else 'no timer of its own: relay it with question add, or answer it')
        review = w.get('review') or {}
        noun = review.get('noun') or 'plan'  # a design review has the noun design (review_prompt)
        step = {'pick': f' · {noun} review: which reviewer',
                'apply': f' · {noun} review: which findings'}.get(review.get('step'), '')
        lines.append(f"PROMPT {w['kind']} (id {w.get('id')}){step} · {when}")
        if not w.get('queue'):  # a queue prompt takes its recommendation in question add
            lines.append('recommended: ' + (f"{rec['summary']} ({rec.get('reason') or ''})" if rec
                                            else f'none registered; run {ap} recommend {sid} '
                                                 f"--prompt {w.get('id')} first"))
        if review.get('default') and not rec:
            lines.append(f"default on no reply: {review['default']['answer']} "
                         f"({review['default']['reason']})")
        if review:
            target = (f"epic: {review.get('epic_file') or 'unknown'}" if noun == 'design'
                      else f"plan: {review.get('plan_file') or 'unknown'}")
            lines.append(f"{target} · round {review.get('round')}"
                         + (f" · reviewer: {review['reviewer']}" if review.get('reviewer') else ''))
        if w.get('question') and w['kind'] != 'draft':
            lines.append('question: ' + one_line(w['question']))
        if review.get('step') == 'apply':
            lines.append('findings:')
            lines += [f"  #{f['n']} {f['severity']}: {one_line(f['text'])}"
                      for f in review.get('findings') or []] or ['  (none read from the output)']
        if w.get('prompt'):
            lines.append('prompt: ' + one_line(w['prompt']))
        for i, opt in enumerate(w.get('options') or [], 1):
            lines.append(f'  {i}. {one_line(opt)}')
        reply = f"answer: {ap} answer {sid} --prompt {w.get('id')}"
        if w['kind'] == 'draft':
            if w.get('edited_file') or w.get('draft_file'):
                lines.append(f"draft: {w.get('edited_file') or w['draft_file']}")
            if w.get('problems_file'):  # the check problems of a design draft (scan_draft_problems)
                lines.append(f"format problems: {w['problems_file']}")
            lines.append(f'{reply} --action accept | --action revise --text "..." '
                         '| --action edited | --action reject')
        elif review.get('step') == 'apply':
            lines.append(f'{reply} --text "1,3" | --text "2-4" | '
                         f'--text "{REVIEW_ALL}" | --text "{REVIEW_NONE}"')
        elif w['kind'] in ('question', 'choice'):
            lines.append(f'{reply} --choice N'
                         + (' | --text "..."' if w.get('free_text') or w['kind'] == 'question' else ''))
        elif w['kind'] == 'yesno':
            lines.append(f'{reply} --yes | --no')
        else:
            lines.append(f'{reply} --text "..."')
        if w.get('queue') and out.get('flow'):
            numbered = w['kind'] in ('yesno', 'draft') or (w['kind'] != 'text' and w.get('options'))
            recommend = '--recommend N' if numbered else '--recommend-text "..."'
            details = f' --details-file "{w["problems_file"]}"' if w.get('problems_file') else ''
            lines.append(f"relay: {ap} question add --flow {out['flow']} --from "
                         f"{worker or '<worker>'} --session {sid} --prompt {w.get('id')} "
                         f'--question "..." {recommend} --reason "..." --decision '
                         f"{w.get('policy_key') or 'question'}{details}")
    elif status == 'done':
        lines.append('DONE' + (f" · plan file: {out['plan_file']}" if out.get('plan_file') else '')
                     + (f" · epic file: {out['epic_file']}" if out.get('epic_file') else ''))
    elif status in ('failed', 'lost', 'stopped'):
        lines.append(f'{status.upper()}' + (f": {out['last_error']}" if out.get('last_error') else ''))
        lines += [f'  error: {e}' for e in out.get('recent_errors') or []]
        lines.append(f"log: {out.get('log')}")
        lines += loss_lines(out, worker)
    lines.append(f"seq {out.get('seq')}")
    return '\n'.join(lines)


def session_story(sdir):
    """The story of a session of a design ("Story 3: UserService"), or None."""
    meta = read_json(sdir / 'session.json', {}) or {}
    if meta.get('step') is None:
        return None
    return story_label(load_flow(meta.get('flow')), meta['step'])


def cmd_next(args, switch=None):
    """The one call the chat makes: block until the runner needs it, then print short text.

    It continues after the last event any watch reported (seen.json), so the chat never
    tracks --since. It returns on a prompt the chat has not seen, a notable event, the end,
    or after --timeout (default 115 min, under the 2 h limit of background commands).

    switch(sdir, worker): follows an account switch in this call (switchreport.SessionSwitch,
    which cli gives: this module cannot import it).
    """
    sdir = session_dir(args.session)
    worker = getattr(args, 'worker', None)
    follow = switch(sdir, worker) if switch else None

    def cursor():
        since = (read_json(sdir / seen_file(worker), {}) or {}).get('seq', 0)
        # reattaching (a new chat, after a limit): an open prompt an earlier chat saw counts too
        return since, None if args.catch_up else since

    out = watch(sdir, cursor, args.timeout, worker=worker, taken=follow and follow.taken,
                until=follow and follow.poll)
    if out is None:
        print(f'session {sdir.name}: a newer watch took over; nothing to report')
        return
    if follow:
        follow.add_to(out)
    if args.json:
        emit(out)
        return
    story = session_story(sdir)
    if story:  # the update lines of a story session name the story: "[Story 3: UserService]"
        out['story'] = story
        out['updates'] = [f'[{story}] {u}' for u in out.get('updates') or []]
    if not worker:  # update lines are for the chat: a worker posts nothing to the user
        note_to_post(sdir, out.get('updates'))
    print(next_text(out, sdir, worker))


TO_POST = 'to-post.json'  # update lines `next` gave the chat, until the Stop hook checks them


def note_to_post(sdir, updates):
    """Remember the update lines the chat must post; the Stop hook checks the chat has them."""
    lines = [u.split('\n')[0] for u in updates or [] if u]
    if not lines:
        return
    old = read_json(sdir / TO_POST, {}) or {}
    write_json(sdir / TO_POST, {'t': old.get('t') or now(),
                                'lines': ((old.get('lines') or []) + lines)[-40:]})
