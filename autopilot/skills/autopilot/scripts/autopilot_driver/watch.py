"""Watch a session: reports, events, watch status and the wait and next commands."""
import json
import os
import time

from . import common
from .patterns import REVIEW_ALL, REVIEW_NONE
from .common import (
    clean_line, emit, now, read_json, session_active, session_dir, state_root, write_json)
from .timing import clock
from .limits import limit_view
from .wake import host_session_id, own_tab
from .sessions import in_repo
from .events import event_line, model_label


def report(sdir, st, since):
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
    alive = common.pid_alive(st.get('pid'))
    status, waiting = st.get('status'), st.get('waiting')
    fresh = events_since(sdir, st, since)
    if answer_pending(sdir, st):
        status, waiting = 'running', None
    if status in ('running', 'waiting', 'restarting', 'starting') and not alive:
        status = 'lost'
    return {
        'session': sdir.name, 'kind': meta.get('kind'), 'target': meta.get('target'),
        'status': status, 'seq': st.get('seq', 0),
        'new_events': [dict(e, line=event_line(e)) for e in fresh],
        'updates': [event_line(e) for e in fresh if event_line(e)],
        'phase': st.get('phase'), 'section': st.get('section'), 'tasks': st.get('tasks'),
        'waiting': waiting, 'plan_file': st.get('plan_file'), 'flow': meta.get('flow'),
        'auto_answer_in_s': max(0, int(waiting['deadline'] - now()))
        if waiting and waiting.get('deadline') else None,
        'auto_answer': (waiting or {}).get('policy_key'),
        'attempt': st.get('attempt'), 'restarts': len(st.get('restarts', [])),
        'last_error': st.get('last_error'), 'recent_errors': st.get('errors', [])[-3:],
        'elapsed_min': round((now() - st.get('started', now())) / 60, 1),
        'limit': limit_view(st.get('limit')),
        'model': st.get('model'), 'executor': meta.get('executor'),
        'activity': activity, 'log': str(log),
    }


def events_since(sdir, st, since):
    """Events after since: from state (the last 40), or the full timeline when older."""
    recent = st.get('events', [])
    if not recent or recent[0]['seq'] <= since + 1:
        return [e for e in recent if e['seq'] > since]
    out = []
    path = sdir / 'events.jsonl'
    if path.exists():
        for line in path.read_text(encoding='utf-8').splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get('seq', 0) > since:
                out.append(e)
    # a restart of the supervisor starts seq again: keep only the current run of numbers
    seqs = [e['seq'] for e in out]
    if seqs and seqs != sorted(seqs):
        cut = max(i for i in range(1, len(seqs)) if seqs[i] < seqs[i - 1])
        out = out[cut:]
    return out or [e for e in recent if e['seq'] > since]


WATCH_GAP_S = float(os.environ.get('AUTOPILOT_WATCH_GAP_S', 180))  # a chat restarts its watch


def short_text(text, limit=80):
    """The first line of a long text (a task description can be kilobytes), cut to limit."""
    first = (str(text or '').strip().splitlines() or [''])[0].strip()
    return first if len(first) <= limit else first[:limit - 3].rstrip() + '...'


def watch_status(sdir):
    """Who watches a run, and how much the chat has not seen yet."""
    meta = read_json(sdir / 'session.json', {}) or {}
    st = read_json(sdir / 'state.json', {}) or {}
    watcher = read_json(sdir / 'watcher.json', {}) or {}
    seen = (read_json(sdir / 'seen.json', {}) or {}).get('seq', 0)
    alive = session_active(st)
    unseen = [e for e in events_since(sdir, st, seen) if event_line(e)]
    tasks = st.get('tasks') or {}
    return {'session': sdir.name, 'kind': meta.get('kind'), 'target': meta.get('target'),
            'flow': meta.get('flow'), 'status': st.get('status') if alive or st.get('status') in
            ('done', 'failed', 'stopped') else 'lost',
            'alive': alive, 'owner': meta.get('owner'),
            'watched': bool(watcher.get('pid')) and common.pid_alive(watcher.get('pid')),
            'between_watches': not watcher.get('pid') and now() - (watcher.get('ended') or 0)
            < WATCH_GAP_S,
            'seen': seen, 'seq': st.get('seq', 0), 'unseen_updates': len(unseen),
            'waiting': bool(st.get('waiting')), 'tasks': tasks,
            'reported': bool((read_json(sdir / 'reported.json', {}) or {}).get('t'))}


def cmd_watch_status(args):
    """For the watchdog and the hooks: runs of this repo that need a chat's attention."""
    if args.session:
        emit({'sessions': [watch_status(session_dir(args.session))]})
        return
    root = state_root() / 'sessions'
    repo = common.git_root()
    out = []
    if root.exists():
        for d in sorted(root.iterdir(), reverse=True)[:40]:
            meta = read_json(d / 'session.json', {}) or {}
            if not meta or (repo and not in_repo(meta, repo)):
                continue
            w = watch_status(d)
            # live runs, and ended ones whose end the chat has not seen or reported
            if w['alive'] or (w['unseen_updates'] and not w['reported']):
                out.append(w)
    emit({'sessions': out})


def answer_pending(sdir, st):
    """True while an answer to the current prompt sits unprocessed in the inbox."""
    waiting = st.get('waiting') or {}
    sent = read_json(sdir / 'answered.json', {}) or {}
    return st.get('status') == 'waiting' and bool(waiting) and \
        sent.get('prompt_id') == waiting.get('id')


WAIT_QUIET = {'section', 'started', 'answered', 'auto-answer', 'waiting', 'limit-retry',
              'transient', 'extended', 'wake'}


def watch(sdir, since, prompt_after, timeout, any_event=False):
    """Block until something needs the agent; return the report, or None when superseded.

    A prompt wakes the agent only when its id is above prompt_after (None: any open prompt),
    so one prompt wakes the chat once; after that the watch goes on until a reminder, an
    auto-answer or another event arrives.
    """
    end = now() + timeout
    # one watcher per run: a newer wait replaces an older one, which then exits quietly
    me = {'pid': os.getpid(), 'owner': host_session_id(), 'since': since, 'started': now()}
    write_json(sdir / 'watcher.json', me)
    meta = read_json(sdir / 'session.json', {}) or {}
    tab = own_tab()
    if meta and ((me['owner'] and meta.get('owner') != me['owner']) or (tab and meta.get('tab') != tab)):
        # the chat that watches now is the one in charge, in the tab it runs in
        meta['owner'] = me['owner'] or meta.get('owner')
        meta['tab'] = tab or meta.get('tab')
        write_json(sdir / 'session.json', meta)
    while True:
        st = read_json(sdir / 'state.json', {}) or {}
        fresh = [e for e in st.get('events', []) if e['seq'] > since]
        prompt = st.get('waiting') or {}
        new_prompt = st.get('status') == 'waiting' and not answer_pending(sdir, st) and (
            prompt_after is None or prompt.get('id', 0) > prompt_after)
        ended = st.get('status') in ('done', 'failed', 'stopped')
        if new_prompt or ended or not common.pid_alive(st.get('pid')) and st.get('status') != 'starting':
            break
        if any(e['kind'] not in WAIT_QUIET for e in fresh):
            break
        if any_event and fresh:
            break
        if now() >= end:
            break
        if (read_json(sdir / 'watcher.json', {}) or {}).get('pid') != os.getpid():
            return None
        time.sleep(1)
    if (read_json(sdir / 'watcher.json', {}) or {}).get('pid') == os.getpid():
        # keep when the watch ended: the chat starts the next one in a moment, and the hooks
        # must not call that normal gap "no chat is watching"
        write_json(sdir / 'watcher.json', {'pid': None, 'owner': me['owner'], 'ended': now()})
    out = report(sdir, st, since)
    if since <= out['seq']:  # it reported everything between since and seq
        write_json(sdir / 'seen.json', {'seq': out['seq'], 't': now()})
    out['heartbeat'] = not [e for e in out['new_events'] if e['kind'] not in WAIT_QUIET] \
        and not new_prompt and out['status'] not in ('done', 'failed', 'stopped', 'lost')
    return out


def cmd_wait(args):
    """Block until something needs the agent: a new prompt, a notable event, the end, or timeout."""
    sdir = session_dir(args.session)
    since = args.since
    if args.catch_up:
        since = (read_json(sdir / 'seen.json', {}) or {}).get('seq', 0)
    if since is None:
        since = (read_json(sdir / 'state.json', {}) or {}).get('seq', 0)
    out = watch(sdir, since, args.since, args.timeout, args.any)
    if out is None:
        emit({'session': sdir.name, 'superseded': True,
              'note': 'a newer wait watches this run; nothing to report'})
        return
    emit(out)


def one_line(text):
    return ' '.join((text or '').split())


def next_text(out, sdir):
    """The `next` report as short plain text: one line per fact, the open prompt last."""
    sid = out['session']
    ap = 'AP'
    head = [f"session {sid} · {out.get('kind')} · {out.get('status')}"]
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
        lines.append(f"LIMIT {limit.get('tool') or ''} {limit.get('message') or ''}".strip()
                     + (f" · resets {clock(limit['resets_in_s'])}" if limit.get('resets_in_s') else ''))
    status = out.get('status')
    w = out.get('waiting')
    if out.get('heartbeat'):
        open_id = f" · prompt {w.get('id')} still open" if status == 'waiting' and w else ''
        lines += [f'NO NEWS{open_id} · run {ap} next {sid} again', f"seq {out.get('seq')}"]
        return '\n'.join(lines)
    if status == 'waiting' and w:
        rec = (read_json(sdir / 'recommend.json', {}) or {})
        rec = rec if rec.get('prompt_id') == w.get('id') else {}
        left = out.get('auto_answer_in_s')
        when = (f"auto-answer at {clock(left)}" if left is not None else 'no auto-answer: waits for the user')
        review = w.get('review') or {}
        step = {'pick': ' · plan review: which reviewer',
                'apply': ' · plan review: which findings'}.get(review.get('step'), '')
        lines.append(f"PROMPT {w['kind']} (id {w.get('id')}){step} · {when}")
        lines.append('recommended: ' + (f"{rec['summary']} ({rec.get('reason') or ''})" if rec
                                        else f'none registered; run {ap} recommend first'))
        if review.get('default') and not rec:
            lines.append(f"default on no reply: {review['default']['answer']} "
                         f"({review['default']['reason']})")
        if review:
            lines.append(f"plan: {review.get('plan_file') or 'unknown'} · round {review.get('round')}"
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
        if w['kind'] == 'draft':
            lines.append(f"draft: {w.get('draft_file')}")
            lines.append(f"edit copy: {w.get('edited_file')}")
            lines.append(f'answer: {ap} answer {sid} --action accept | --action revise --text "..." '
                         '| --action edited | --action reject')
        elif review.get('step') == 'apply':
            lines.append(f'answer: {ap} answer {sid} --text "1,3" | --text "2-4" | '
                         f'--text "{REVIEW_ALL}" | --text "{REVIEW_NONE}"')
        elif w['kind'] in ('question', 'choice'):
            lines.append(f'answer: {ap} answer {sid} --choice N'
                         + (' | --text "..."' if w.get('free_text') or w['kind'] == 'question' else ''))
        elif w['kind'] == 'yesno':
            lines.append(f'answer: {ap} answer {sid} --yes | --no')
        else:
            lines.append(f'answer: {ap} answer {sid} --text "..."')
    elif status == 'done':
        lines.append('DONE' + (f" · plan file: {out['plan_file']}" if out.get('plan_file') else ''))
    elif status in ('failed', 'lost', 'stopped'):
        lines.append(f'{status.upper()}' + (f": {out['last_error']}" if out.get('last_error') else ''))
        lines += [f'  error: {e}' for e in out.get('recent_errors') or []]
        lines.append(f"log: {out.get('log')}")
    lines.append(f"seq {out.get('seq')}")
    return '\n'.join(lines)


def cmd_next(args):
    """The one call the chat makes: block until the runner needs it, then print short text.

    It continues after the last event any watch reported (seen.json), so the chat never
    tracks --since. It returns on a prompt the chat has not seen, a notable event, the end,
    or after --timeout (default 115 min, under the 2 h limit of background commands).
    """
    sdir = session_dir(args.session)
    since = (read_json(sdir / 'seen.json', {}) or {}).get('seq', 0)
    # reattaching (a new chat, after a limit): an open prompt that an earlier chat saw counts too
    out = watch(sdir, since, None if args.catch_up else since, args.timeout)
    if out is None:
        print(f'session {sdir.name}: a newer watch took over; nothing to report')
        return
    if args.json:
        emit(out)
        return
    note_to_post(sdir, out.get('updates'))
    print(next_text(out, sdir))


TO_POST = 'to-post.json'  # update lines `next` gave the chat, until the Stop hook checks them


def note_to_post(sdir, updates):
    """Remember the update lines the chat must post; the Stop hook checks the chat has them."""
    lines = [u.split('\n')[0] for u in updates or [] if u]
    if not lines:
        return
    old = read_json(sdir / TO_POST, {}) or {}
    write_json(sdir / TO_POST, {'t': old.get('t') or now(),
                                'lines': ((old.get('lines') or []) + lines)[-40:]})
