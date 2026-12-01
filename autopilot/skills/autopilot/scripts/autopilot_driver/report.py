"""The final report of a flow: sessions, steps, router selections and Git."""
import json
import re
import time

from . import common
from .common import die, emit, now, read_json, session_dir, state_root
from .ini import router_log_path
from .place import default_branch, run_work
from .events import model_how, model_label, model_setup, selection_model
from .hooks import iso_epoch


ROUTER_LOG_LINE_RE = re.compile(r'^(\S+) pid=(\d+) agrouter: selection: (\{.*\})\s*$')


def session_steps(sdir, meta):
    """[(epoch, section, phase, task title or None)] of a session, from its event timeline.

    Events carry only the clock time: the date comes from the session start, plus a day each
    time the clock goes back."""
    path = sdir / 'events.jsonl'
    try:
        lines = path.read_text(encoding='utf-8').splitlines()
    except OSError:
        return []
    created = meta.get('created') or 0
    day = time.mktime(time.localtime(created)[:3] + (0, 0, 0, 0, 0, -1))
    steps, last = [], None
    for line in lines:
        try:
            e = json.loads(line)
            h, m, sec = (int(x) for x in e['t'].split(':'))
        except (ValueError, KeyError, AttributeError):
            continue
        clock = h * 3600 + m * 60 + sec
        if last is not None and clock < last:
            day += 86400
        last = clock
        if e.get('kind') == 'section':
            steps.append([day + clock, e.get('section'), e.get('phase'), None])
        elif e.get('kind') == 'task-start' and steps and steps[-1][3] is None:
            steps[-1][3] = e.get('title')
    return [tuple(x) for x in steps]


def router_selections(sdir, meta, st):
    """Every model choice agrouter logged during a session, matched to the step it ran in.

    agrouter writes each selection to <log_dir>/agrouter.log with a full UTC time, also for
    Codex and for a retry after a rate limit. This is the report's source for models,
    efforts and who chose them. {'log', 'found', 'selections': [...]}"""
    path = router_log_path(meta.get('repo'))
    out = {'log': str(path) if path else None, 'found': False, 'selections': []}
    if not path or not path.exists():
        return out
    out['found'] = True
    start = (meta.get('created') or 0) - 5
    end = (st.get('ended') or now()) + 5
    steps = session_steps(sdir, meta)
    try:
        setup = model_setup(meta['repo'], meta.get('cli_args'), meta.get('executor'))
    except Exception:  # never let the source label stop a report
        setup = None
    try:
        lines = path.read_text(encoding='utf-8', errors='replace').splitlines()
    except OSError:
        return out
    for line in lines:
        m = ROUTER_LOG_LINE_RE.match(line)
        at = iso_epoch(m.group(1)) if m else None
        if at is None or not start <= at <= end:
            continue
        try:
            sel = json.loads(m.group(3))
        except ValueError:
            continue
        step = next((x for x in reversed(steps) if x[0] <= at + 1), None)
        section, phase, title = (step[1], step[2], step[3]) if step else (None, None, None)
        model = selection_model(sel)
        how = model_how(model, setup, phase, section, True)
        out['selections'].append({
            't': time.strftime('%H:%M:%S', time.localtime(at)), 'section': section,
            'phase': phase, 'task': title, 'cli': model.get('cli'),
            'model': model_label(model, how), 'how': how, 'pid': int(m.group(2)),
            **({'fallback': model['fallback']} if model.get('fallback') else {})})
    return out


def cmd_report(args):
    """Everything that happened in a flow (or one session), for the final report."""
    root = state_root() / 'sessions'
    if args.session:
        sdir = session_dir(args.session)
        flow = read_json(sdir / 'session.json', {}).get('flow')
    else:
        flow = args.flow
    dirs = sorted(d for d in root.iterdir() if (d / 'session.json').exists()
                  and read_json(d / 'session.json', {}).get('flow') == flow) \
        if flow and root.exists() else []
    if args.session and not dirs:
        dirs = [session_dir(args.session)]
    if not dirs:
        die(f'no sessions for flow {flow}')
    sessions, decisions, repo = [], [], None
    for d in dirs:
        meta, st = read_json(d / 'session.json', {}), read_json(d / 'state.json', {}) or {}
        repo = meta.get('repo')
        sessions.append({
            'session': d.name, 'kind': meta.get('kind'), 'target': meta.get('target'),
            'status': st.get('status'), 'plan_file': st.get('plan_file'),
            'started': meta.get('created_iso'),
            'minutes': round(((st.get('ended') or now()) - meta.get('created', now())) / 60, 1),
            'attempts': st.get('attempt'), 'tasks': st.get('tasks'),
            'executor': meta.get('executor'), 'models_used': st.get('models_used', {}),
            'task_log': st.get('task_log', {}), 'steps': st.get('steps', []),
            'router_fallbacks': st.get('router_fallbacks', []),
            'router_log': router_selections(d, meta, st),
            'restarts': st.get('restarts', []), 'last_error': st.get('last_error'),
            'errors': st.get('errors', []), 'phases': [
                e['section'] for e in st.get('events', []) if e['kind'] == 'section'],
            'log': str(d / 'output.log')})
        path = d / 'decisions.jsonl'
        if path.exists():
            for line in path.read_text(encoding='utf-8').splitlines():
                try:
                    decisions.append({'session': d.name, **json.loads(line)})
                except ValueError:
                    pass
    decisions.sort(key=lambda e: e.get('t', ''))
    # every choice taken on a timeout, by the supervisor or by the agent, for its own section
    timeouts = [{'t': d.get('t'), 'session': d['session'], 'kind': d.get('prompt') or d.get('kind'),
                 'question': d.get('question'), 'chosen': d.get('answer') or d.get('text'),
                 'waited_min': d.get('waited_min'), 'recommended': d.get('recommended'),
                 'reason': d.get('reason')}
                for d in decisions if d.get('by') == 'auto']
    # every choice the user did not make: timeouts, agent and autopilot choices, recoveries
    without_user = [{'t': d.get('t'), 'session': d['session'], 'kind': d.get('prompt') or d.get('kind'),
                     'by': d.get('by'), 'question': d.get('question'),
                     'chosen': d.get('answer') or d.get('text'), 'reason': d.get('reason'),
                     'waited_min': d.get('waited_min'), 'recommended': d.get('recommended')}
                    for d in decisions if d.get('by', 'user') != 'user' and d.get('kind') != 'note']
    git = {}
    runs = [read_json(d / 'session.json', {}) for d in dirs]
    runs = [m for m in runs if m.get('kind') == 'run' and m.get('repo')]
    if repo:
        if runs:
            branch, folder, base, _ = run_work(runs[-1])
        else:
            base = default_branch(repo)
            folder = repo
            _, branch = common.run_quiet(['git', 'branch', '--show-current'], cwd=repo)
        git = {'branch': branch, 'base': base, 'folder': folder}
        published = [d for d in decisions if d.get('by') == 'autopilot'
                     and re.match(r'(Opened|Updated) pull request|Pushed |Did not publish',
                                  d.get('text') or '')]
        if published:
            git['published'] = published[-1]['text']
        if base and branch and branch != base.split('/')[-1]:
            _, commits = common.run_quiet(['git', 'log', '--oneline', '--no-decorate',
                                           f'{base}..{branch}'], cwd=folder)
            _, stat = common.run_quiet(['git', 'diff', '--stat', f'{base}...{branch}'], cwd=folder)
            git['commits'] = commits.splitlines()[:60]
            git['diffstat'] = stat.splitlines()[-25:]
    emit({'flow': flow, 'sessions': sessions, 'decisions': decisions, 'timeouts': timeouts,
          'without_user': without_user, 'git': git})
