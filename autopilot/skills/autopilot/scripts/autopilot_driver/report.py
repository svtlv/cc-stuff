"""The final report of a flow: sessions, steps, router selections, limit waits and Git."""
import json
import time

from pathlib import Path

from . import chataccount, common, decideroute, switchreport
from .common import FLOW_ID_RE, die, emit, now, read_json, session_dir, state_root
from .ini import router_log_path
from .place import default_branch, run_work
from .events import model_how, model_label, model_setup, selection_model
from .hooks import iso_epoch
from .flows import flow_questions, load_flow
from .timing import NOT_ASKED
from .backlog import load_record, pending_path
from .layout import inside
from .publish import RESULT_RE
from .quotadisk import epoch
from .routerlog import KEPT_LOG, SELECTION_LINE_RE as ROUTER_LOG_LINE_RE, line_filter


# the fields of a route decision (AP route-agent) in the report's subagent list
ROUTE_KEYS = ('t', 'role', 'type', 'host', 'model', 'effort', 'source', 'reason')

# what the report shows for a model or an effort that the host chose (a start with the host default)
HOST_DEFAULT = 'host default'

# the fields of a flow question in the report
QUESTION_KEYS = ('qid', 'from', 'question', 'kind', 'decision', 'state', 'created_iso')


def session_steps(sdir, meta):
    """[(epoch, section, phase, task title or None)] of a session, from its event timeline.

    Events carry only the clock time: the date comes from the session start, plus a day each
    time the clock goes back."""
    events = common.read_jsonl(sdir / 'events.jsonl')
    created = meta.get('created') or 0
    day = time.mktime(time.localtime(created)[:3] + (0, 0, 0, 0, 0, -1))
    steps, last = [], None
    for e in events:
        try:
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
    path = sdir / KEPT_LOG
    if not path.is_file():
        path = router_log_path(meta.get('repo'))
        # a removed worktree took its own log with it: the log of the home checkout is not it
        if path and meta.get('removed') and inside(path, meta['repo']):
            path = None
    out = {'log': str(path) if path else None, 'found': False, 'selections': []}
    if not path or not path.exists():
        return out
    out['found'] = True
    start = (meta.get('created') or 0) - 5
    end = (st.get('ended') or now()) + 5
    mine = line_filter(sdir, path, start, end)  # a shared log: only this session's pids
    steps = session_steps(sdir, meta)
    try:
        setup = model_setup(meta['repo'], meta.get('cli_args'), meta.get('executor'),
                            meta.get('mode'))
    except Exception:  # never let the source label stop a report
        setup = None
    try:
        lines = path.read_text(encoding='utf-8', errors='replace').splitlines()
    except OSError:
        return out
    for line in lines:
        m = ROUTER_LOG_LINE_RE.match(line)
        at = iso_epoch(m.group(1)) if m else None
        if at is None or not start <= at <= end or not mine(int(m.group(2))):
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


def read_decisions(path, session):
    """The decision lines of a log; a `sending` line only marks an answer on its way to the
    runner (its `answer` line is the record), so it is left out."""
    return [{'session': session, **entry} for entry in common.read_jsonl(path)
            if entry.get('kind') != 'sending']


def clock(t):
    """A time in epoch seconds in the form of the decision log; None stays None."""
    return None if t is None else time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(t))


def limit_waits(decisions):
    """The waits for a usage limit, from the decisions of kind `wake`, oldest first:
    {reason, armed, fired, waited_min}, one for each armed wake-up. `fired` and `waited_min` are
    null for a wake-up that did not fire."""
    records = {}
    for d in decisions:
        armed, at = epoch(d.get('armed')), epoch(d.get('at'))
        if d.get('kind') != 'wake' or armed is None or at is None:
            continue
        record = records.setdefault((armed, at), {'armed': armed, 'at': at, 'fired': None})
        record['reason'] = d.get('reason')
        record['fired'] = epoch(d.get('fired')) or record['fired']
    found = sorted(records.values(), key=lambda r: r['armed'])
    return [{'reason': r['reason'], 'armed': clock(r['armed']), 'fired': clock(r['fired']),
             'waited_min': None if r['fired'] is None
             else max(0, round((r['fired'] - r['armed']) / 60))} for r in found]


def session_report(d, home=None):
    """(meta, entry) of a session; home: the checkout that stands in for a removed worktree."""
    meta, st = read_json(d / 'session.json', {}), read_json(d / 'state.json', {}) or {}
    home = meta.get('source_repo') or home
    if home and meta.get('repo') and not Path(meta['repo']).is_dir():
        # clean-up removed the worktree: read its configs here
        meta = dict(meta, repo=home, removed=True)
    return meta, {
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
        'log': str(d / 'output.log')}


def git_summary(repo, branch, base, folder, decisions):
    git = {'branch': branch, 'base': base, 'folder': folder}
    published = [d for d in decisions if d.get('by') == 'autopilot'
                 and RESULT_RE.match(d.get('text') or '')]
    if published:
        git['published'] = published[-1]['text']
    if base and branch and branch != base.split('/')[-1]:
        code, commits = common.run_quiet(['git', 'log', '--oneline', '--no-decorate',
                                          f'{base}..{branch}'], cwd=folder)
        if code != 0:  # flow cleanup deleted the branch: no error text as commits
            return git
        _, stat = common.run_quiet(['git', 'diff', '--stat', f'{base}...{branch}'], cwd=folder)
        git['commits'] = commits.splitlines()[:60]
        git['diffstat'] = stat.splitlines()[-25:]
    return git


def flow_git(info, repo, metas, decisions):
    """The Git summary: epic/<slug> against the base for a design, else the v1 summary."""
    epic = (info or {}).get('epic') or {}
    if epic.get('branch'):
        folder = epic.get('worktree') if epic.get('worktree') and \
            Path(epic['worktree']).is_dir() else repo
        git = git_summary(repo, epic['branch'], info.get('base_branch') or epic.get('base'),
                          folder, decisions)
        if epic.get('pr'):
            git['published'] = f"Opened pull request {epic['pr']}"
        return git
    runs = [m for m in metas if m.get('kind') == 'run' and m.get('repo')]
    removed = False
    if runs:
        branch, folder, base, _ = run_work(runs[-1])
        removed = not Path(folder).is_dir()
        folder = repo if removed else folder
    else:
        base = default_branch(repo)
        folder = repo
        _, branch = common.run_quiet(['git', 'branch', '--show-current'], cwd=repo)
    git = git_summary(repo, branch, base, folder, decisions)
    return dict(git, worktree_removed=True) if removed else git


def decision_starts(flow):
    """The routed starts of the decision models of the flow, in time order (`decideroute.start_rows`).
    A `null` model or effort is the host default: agrouter chose none ("host default")."""
    if not (flow and FLOW_ID_RE.fullmatch(flow)):
        return []
    return [{**row, 'model': row['model'] or HOST_DEFAULT, 'effort': row['effort'] or HOST_DEFAULT}
            for row in decideroute.start_rows(flow)]


def flow_parts(flow, info, sessions):
    """The v2 fields: design, steps, backlog items and relayed questions (empty for v1).

    backlog_pending names the items that never reached a branch, and their folder; None when
    there is none."""
    info = info or {}
    found, epic = info.get('design') or {}, info.get('epic') or {}
    design = {'path': found.get('path'), 'title': found.get('title'),
              'branch': epic.get('branch'), 'worktree': epic.get('worktree'),
              'base': info.get('base_branch') or epic.get('base'),
              'pr': epic.get('pr')} if found else None
    steps = [{'id': sid, 'title': st.get('title'), 'state': st.get('state'),
              'depends_on': st.get('depends_on') or [], 'plan': st.get('plan'),
              'branch': st.get('branch'), 'pr': st.get('pr'),
              'worktree_removed': bool(st.get('worktree_removed')),
              'reason': st.get('reason'),
              'sessions': [x['session'] for x in sessions if x['step'] == sid]}
             for sid, st in (info.get('steps') or {}).items()]
    valid = bool(flow and FLOW_ID_RE.fullmatch(flow))
    items = load_record(flow)['items'] if valid else {}
    backlog = [{'finding_key': key, **{k: e.get(k) for k in (
        'file', 'title', 'worth', 'priority', 'step', 'state')}}
        for key, e in sorted(items.items(), key=lambda x: x[1].get('written') or '')]
    waiting = [{'finding_key': b['finding_key'], 'title': b['title'],
                'path': str(pending_path(flow, b['file']))}
               for b in backlog if b['state'] == 'pending']
    pending = {'folder': str(common.flow_dir(flow) / 'backlog'), 'items': waiting} \
        if waiting else None
    questions = []
    for q in flow_questions(flow) if valid and info else []:
        a = q.get('answer') or {}
        questions.append({**{k: q.get(k) for k in QUESTION_KEYS},
                          'answer': a.get('summary'), 'by': a.get('by'),
                          'reason': a.get('reason') or q.get('stale_reason'),
                          'waited_min': a.get('waited_min')})
    return {'design': design, 'steps': steps, 'backlog': backlog,
            'backlog_pending': pending, 'questions': questions}


def cmd_report(args):
    """Everything that happened in a flow (or one session), for the final report."""
    root = state_root() / 'sessions'
    if args.session:
        sdir = session_dir(args.session)
        flow = read_json(sdir / 'session.json', {}).get('flow')
    else:
        flow = args.flow
    info = load_flow(flow)  # first: a lost flow and its sessions come back from the mirror
    common.on_sessions(flow)
    dirs = sorted(d for d in root.iterdir() if (d / 'session.json').exists()
                  and read_json(d / 'session.json', {}).get('flow') == flow) \
        if flow and root.exists() else []
    if args.session and not dirs:
        dirs = [session_dir(args.session)]
    if not dirs and info is None:
        die(f'no sessions for flow {flow}')
    sessions, metas, decisions = [], [], []
    for d in dirs:
        meta, entry = session_report(d, (info or {}).get('repo'))
        metas.append(meta)
        sessions.append(entry)
        decisions.extend(read_decisions(d / 'decisions.jsonl', d.name))
    if info is not None:  # the decisions of the flow itself: triage, design, questions, notes
        decisions.extend(read_decisions(common.flow_dir(flow) / 'decisions.jsonl', None))
    decisions.sort(key=lambda e: e.get('t', ''))
    # every choice taken on a timeout, by the supervisor or by the agent, for its own section;
    # `decide = 0` asked nobody, so no timeout took that choice
    timeouts = [{'t': d.get('t'), 'session': d['session'], 'kind': d.get('prompt') or d.get('kind'),
                 'question': d.get('question'), 'chosen': d.get('answer') or d.get('text'),
                 'waited_min': d.get('waited_min'), 'recommended': d.get('recommended'),
                 'reason': d.get('reason')}
                for d in decisions if d.get('by') == 'auto' and d.get('reason') != NOT_ASKED]
    # every choice the user did not make: timeouts, agent and autopilot choices, recoveries
    without_user = [{'t': d.get('t'), 'session': d['session'], 'kind': d.get('prompt') or d.get('kind'),
                     'by': d.get('by'), 'question': d.get('question'),
                     'chosen': d.get('answer') or d.get('text'), 'reason': d.get('reason'),
                     'waited_min': d.get('waited_min'), 'recommended': d.get('recommended')}
                    for d in decisions if d.get('by', 'user') != 'user'
                    and d.get('kind') not in ('note', 'route', 'switch', 'wake')]
    # every switch of the account of the chat, once, from the log of each flow or resume chain
    holders = dict.fromkeys([*map(chataccount.holder_of, dirs), *([flow] if info else [])])
    switches = sorted((x for holder in holders for x in switchreport.all_switches(holder)),
                      key=lambda x: x['t'] or '')
    # the model and effort of every subagent that AP route-agent chose a start for
    subagents = [{k: d.get(k) for k in ROUTE_KEYS} for d in decisions if d.get('kind') == 'route']
    repo = next((m.get('repo') for m in reversed(metas) if m.get('repo')), None) or \
        (info or {}).get('repo')
    git = flow_git(info, repo, metas, decisions) if repo else {}
    linked = [{'session': d.name, 'step': m.get('step')} for d, m in zip(dirs, metas)]
    emit({'flow': flow, 'sessions': sessions, 'decisions': decisions, 'timeouts': timeouts,
          'without_user': without_user, 'switches': switches, 'subagents': subagents, 'git': git,
          'waits': limit_waits(decisions), 'decision_starts': decision_starts(flow),
          **flow_parts(flow, info, linked)})
