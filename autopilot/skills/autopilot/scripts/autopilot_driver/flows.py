"""Flow state: <state>/flows/<flow>/flow.json, worker claims and leases, the step states of a
design, the flow watcher lease and the flows of a repository."""
import contextlib
import os
import re
import secrets
import threading
import time
from pathlib import Path

from . import common, layout
from .common import FLOW_ID_RE, die, emit, now, read_json, session_active, write_json
from .design import (
    ACTIVE_STATES, MAX_ACTIVE, blob_hash, check_design, design_problem, ready,
    step_brief)
from .wake import host_session_id, own_agent, own_tab
from .worktree import dirty_snapshot

KINDS = ('simple', 'complex')
PENDING = 'pending'  # a flow in triage: its kind comes with flow kind
STOP_STATES = ('stopping', 'stopped')
DONE = 'done'  # its work is finished (flowdone)
QUIET_STATES = (*STOP_STATES, DONE)  # a flow that nothing restarts, moves or wakes
STAGES = ('triage', 'design', 'design-review', 'plan', 'explain', 'decide', 'run', 'publish',
          'merge', 'report')
FIRST_STAGE = {'simple': 'plan', 'complex': 'design', PENDING: 'triage'}
STEP_STATES = ('queued', 'planning', 'running', 'merging', 'done', 'failed', 'blocked')
# the changes `design step` may make; `done` and `merging` belong to `design merge`
MOVES = {
    'queued': ('planning', 'failed', 'blocked'),
    'planning': ('queued', 'running', 'failed', 'blocked'),
    'running': ('failed', 'blocked'),
    'merging': ('failed', 'blocked'),
    'failed': ('queued',),
    'blocked': ('queued', 'failed'),
    'done': (),
}
SETTABLE = tuple(s for s in MOVES if s not in ('done', 'merging'))  # what `design step` sets
HISTORY = 50  # state changes kept per step
# the step fields that flow status shows
STATUS_STEP_KEYS = ('title', 'state', 'depends_on', 'blocked_by', 'reason', 'plan', 'session',
                    'pr', 'branch', 'worktree', 'published_sha', 'merged_sha', 'conflicts',
                    'worktree_removed')


class FlowError(ValueError):
    """A flow command that cannot be done; the text says why and what to do."""


def new_flow_id():
    return f"flow-{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}"


def flow_file(flow):
    return common.flow_dir(flow) / 'flow.json'


def load_flow(flow):
    """The flow.json of a flow, or None for no flow, a bad id or a flow without one (v1)."""
    if not flow or not FLOW_ID_RE.fullmatch(flow):
        return None
    path = flow_file(flow)
    if not path.exists():
        common.on_missing(path.parent)  # a lost state folder: the mirror brings it back
    info = read_json(path)
    return info if isinstance(info, dict) else None


def require_flow(flow):
    info = load_flow(flow)
    if info is None:
        raise FlowError(f'unknown flow {flow}: it has no flow.json; start it with flow start')
    return info


@contextlib.contextmanager
def edit_flow(flow):
    """flow.json of an existing flow for a change under the flow lock.

    Parallel workers write the same file, so every change reads it again under the lock
    (common.file_lock) and writes it back when the block ends without an error.
    """
    if not flow or not FLOW_ID_RE.fullmatch(flow):
        raise FlowError(f'bad flow id: {flow!r}')
    folder = common.flow_dir(flow)
    missing = f'unknown flow {flow}: it has no flow.json; start it with flow start'
    if not (folder / 'flow.json').is_file():
        common.on_missing(folder)
    if not (folder / 'flow.json').is_file():  # no lock file in the folder of an unknown flow
        raise FlowError(missing)
    with common.file_lock(folder / 'flow.lock'):
        info = read_json(folder / 'flow.json')
        if not isinstance(info, dict):
            raise FlowError(missing)
        yield info
        info['updated'] = now()
        write_json(folder / 'flow.json', info)


def abs_state_root():
    return Path(os.path.abspath(common.state_root()))


def start_flow(kind, task, repo, base_branch=None, flow=None, plan=None, record=None,
               path_rule=False):
    """Make the flow folder and its flow.json; the dirty files of repo become the baseline.

    No kind (or `pending`) starts the flow in triage: the triage question gets a flow id for
    the queue, and flow kind records the result. plan: the input plan file, for flow recover.
    record holds more fields of flow.json (flow rebuild): one write, so no other command sees
    the flow without them. path_rule: the PATH mark of its new sessions.
    """
    kind = kind or PENDING
    if kind not in KINDS + (PENDING,):
        raise FlowError(f'bad kind {kind!r}: use simple or complex')
    flow = flow or new_flow_id()
    folder = common.flow_dir(flow, create=True)
    if not base_branch:
        code, out = common.run_quiet(['git', 'branch', '--show-current'], cwd=repo)
        base_branch = out if code == 0 and out else None
    root = abs_state_root()
    info = {'flow': flow, 'kind': kind, 'task': task, 'owner': host_session_id(),
            'tab': own_tab(), 'agent': own_agent(), 'repo': str(repo), 'base_branch': base_branch,
            'created': now(), 'created_iso': time.strftime('%Y-%m-%dT%H:%M:%S'),
            'state_root': str(root), 'stage': FIRST_STAGE[kind], 'state': 'active',
            'design': None, 'steps': {}, 'path_rule': path_rule,
            'workers': {}, 'restarts': {}, 'baseline': dirty_snapshot(repo),
            'git_dir': str(common.git_common_dir(repo) or '') or None, 'plan': plan and str(plan),
            **(record or {})}
    with common.file_lock(folder / 'flow.lock'):
        if (folder / 'flow.json').exists():
            raise FlowError(f'flow {flow} exists already')
        write_json(folder / 'flow.json', info)
    return info


def step_id(step):
    """A step id as the design parser writes it: "Story 6A" and "6A" give "6a"."""
    if step is None:
        return None
    text = str(step).strip().lower()
    for word in ('story ', 'step '):
        if text.startswith(word):
            text = text[len(word):].strip()
    return text


def story_label(info, step):
    """How the user-facing text names a story: "Story 3: UserService" (or "Story 3")."""
    if step is None:
        return None
    sid = step_id(step)
    title = (((info or {}).get('steps') or {}).get(sid) or {}).get('title')
    return f'Story {sid}: {title}' if title else f'Story {sid}'


def launch_problem(flow, info=None):
    """Why the flow starts no runner now (a pending or stopped flow), or None.

    start_session calls it for every runner launch (plan, plan-review, run, resume), and
    design start and design worktree call it too.
    """
    info = info if info is not None else load_flow(flow)
    if not info:
        return None
    if info.get('kind') == PENDING:
        return (f'flow {flow} waits for triage: record the result first with flow kind --flow '
                f'{flow} --kind simple|complex')
    if info.get('state') in STOP_STATES:
        return f"flow {flow} is {info['state']} (flow stop): it starts no new runner"
    return None


def accept_design(flow, revision, by, qid=None):
    """Record the design revision the user approved (design-review question): path and blob."""
    with edit_flow(flow) as info:
        if info.get('kind') != 'complex':
            raise FlowError(f"flow {flow} is {info.get('kind')}: only a complex flow has an epic")
        info['accepted_design'] = {'path': revision['path'], 'blob': revision['blob'], 'by': by,
                                   'qid': qid, 't': now(),
                                   't_iso': time.strftime('%Y-%m-%dT%H:%M:%S')}
        info['stage'] = 'design-review' if info.get('stage') in ('design', 'design-review') \
            else info.get('stage')
        return dict(info['accepted_design'])


def claim_key(stage, step):
    return f"{stage}:{step if step is not None else '-'}"


def claim(flow, worker, stage, step=None):
    """Record that worker works on stage (and step) of the flow, before any runner starts.

    An active claim of another worker for the same step belongs to a lost worker when it has
    the same stage or its lease lapsed: it becomes `lost` and the restart count of this stage
    and step goes up by one. A claim of the same worker for the same stage and step renews it.

    A new claim ends each handoff of the step: the record of its own claim goes, and another
    claim with one becomes `released` and counts no restart, because its worker ended on purpose.
    """
    if stage not in STAGES:
        raise FlowError(f"bad stage {stage!r}: use {', '.join(STAGES)}")
    if not worker or not worker.strip():
        raise FlowError('--worker is empty')
    worker, step = worker.strip(), step_id(step)
    with edit_flow(flow) as info:
        steps = info.get('steps') or {}
        if step is not None and steps and step not in steps:
            raise FlowError(f"flow {flow} has no step {step}; its steps: {', '.join(steps)}")
        workers = info.setdefault('workers', {})
        restarts = info.setdefault('restarts', {})
        key = claim_key(stage, step)
        replaced, handed, gone = [], [], {w['worker'] for w in lapsed_workers(flow, info)}
        for label, other in workers.items():
            if label == worker or other.get('state') != 'active' or other.get('step') != step:
                continue
            if other.get('handoff'):
                other.update(state='released', ended=now(), replaced_by=worker)
                handed.append(label)
            elif other.get('stage') == stage or label in gone:
                other.update(state='lost', ended=now(), replaced_by=worker)
                replaced.append(label)
        if replaced:
            restarts[key] = restarts.get(key, 0) + 1
        mine = workers.get(worker) or {}
        if mine.get('state') == 'active' and (mine.get('stage'), mine.get('step')) == (stage, step):
            mine['renewed'] = now()
            mine.pop('handoff', None)
        else:
            mine = {'worker': worker, 'stage': stage, 'step': step, 'claimed': now(),
                    'claimed_iso': time.strftime('%Y-%m-%dT%H:%M:%S'), 'state': 'active'}
        mine['restarts'] = restarts.get(key, 0)
        workers[worker] = mine
        info['stage'] = 'steps' if step is not None else stage
    renew_lease(flow, worker, 'flow claim')
    return dict(mine, flow=flow, replaced=replaced + handed)


def release(flow, worker):
    """End the claim of worker (it finished its stage); a second release changes nothing."""
    with edit_flow(flow) as info:
        mine = (info.get('workers') or {}).get(worker)
        if not mine:
            raise FlowError(f'worker {worker} has no claim in flow {flow}')
        if mine.get('state') == 'active':
            mine.update(state='released', ended=now())
        return dict(mine, flow=flow)


def step_list(info):
    """The steps of flow.json in design order, as the design functions take them."""
    return [{'id': sid, 'depends_on': s.get('depends_on') or []}
            for sid, s in (info.get('steps') or {}).items()]


def ready_steps(info):
    return ready(step_list(info), info.get('steps') or {})


def set_design(flow, path, repo=None):
    """Attach a design to the flow: its path, title and steps (new steps are queued).

    Refuses a design that `design check` does not call ready. `design start` calls it.
    """
    result = check_design(path)
    if result['verdict'] != 'ready':
        raise FlowError('the design is not ready: ' + '; '.join(result['problems']))
    path = Path(path).resolve()
    rel = layout.rel(repo, path) if repo else path.as_posix()
    with edit_flow(flow) as info:
        old = info.get('steps') or {}
        info['design'] = {'path': rel, 'file': str(path), 'title': result['title']}
        info['steps'] = {s['id']: dict(old.get(s['id']) or {'state': 'queued'},
                                       title=s['title'], depends_on=s['depends_on'])
                         for s in result['steps']}
        return info


def dependents(info, sid):
    """Every step that needs sid, directly or through other steps, in design order."""
    found, todo = set(), [sid]
    while todo:
        cur = todo.pop()
        for other in step_list(info):
            if cur in other['depends_on'] and other['id'] not in found:
                found.add(other['id'])
                todo.append(other['id'])
    return [s['id'] for s in step_list(info) if s['id'] in found]


def add_history(step, old, new, reason=None):
    """Append one state change to the history of a step (the last HISTORY changes stay)."""
    step.setdefault('history', []).append(
        {'from': old, 'to': new, 't': now(), **({'reason': reason} if reason else {})})
    step['history'] = step['history'][-HISTORY:]


def free_dependents(steps, sid):
    """Remove sid from the blockers of other steps; queue the ones nothing blocks any more.

    A step blocked by hand stays blocked. Returns the ids of the steps queued again.
    """
    freed = []
    for dep, other in steps.items():
        by = other.get('blocked_by') or []
        if sid in by:
            by.remove(sid)
            if not by:
                other.pop('blocked_by', None)
                if other.get('state') == 'blocked' and not other.get('manual_block'):
                    other['state'] = 'queued'
                    freed.append(dep)
    return freed


def record_step(flow, sid, drop=(), unless=None, **fields):
    """Record fields of a design step (not None), remove drop ones; unless(step) keeps it."""
    with edit_flow(flow) as info:
        step = (info.get('steps') or {}).get(step_id(sid))
        if step is None:
            raise FlowError(f'flow {flow} has no step {step_id(sid)}')
        if not (unless and unless(step)):
            step.update({k: v for k, v in fields.items() if v is not None})
        for name in drop:
            step.pop(name, None)
        return dict(step)


def set_step(flow, sid, state, reason=None, plan=None, session=None, pr=None, extra=None):
    """Change the state of one design step; returns the change and the ready steps.

    A failed or blocked step blocks every step that needs it; a retry (failed or blocked
    back to queued) frees them again. `planning` needs every dependency done and a free
    slot (at most MAX_ACTIVE active steps). extra holds more step fields to record. A value
    that is callable gets the step and returns the value, so it reads the step inside the lock.
    """
    if state == 'done':
        raise FlowError('only design merge sets a step done: it merges the step branch into '
                        'the integration branch first')
    if state == 'merging':
        raise FlowError('only design merge sets a step merging')
    if state not in MOVES:
        raise FlowError(f"bad state {state!r}: use {', '.join(SETTABLE)}")
    sid = step_id(sid)
    with edit_flow(flow) as info:
        steps = info.get('steps') or {}
        if not steps:
            raise FlowError(f'flow {flow} has no design steps: run design start first')
        step = steps.get(sid)
        if step is None:
            raise FlowError(f"flow {flow} has no step {sid}; its steps: {', '.join(steps)}")
        old = step.get('state') or 'queued'
        if state != old and state not in MOVES[old]:
            allowed = ', '.join(MOVES[old]) or 'none (final)'
            raise FlowError(f'step {sid} cannot go from {old} to {state}; from {old} it can go '
                            f'to: {allowed}')
        if state == 'planning' and old != 'planning':
            waiting = [d for d in step.get('depends_on') or []
                       if (steps.get(d) or {}).get('state') != 'done']
            if waiting:
                raise FlowError(f"step {sid} waits for step(s) {', '.join(waiting)}: a step "
                                'starts only after every dependency is merged (done)')
            active = [k for k, s in steps.items() if k != sid and s.get('state') in ACTIVE_STATES]
            if len(active) >= MAX_ACTIVE:
                raise FlowError(f"{len(active)} steps are active ({', '.join(active)}): at most "
                                f'{MAX_ACTIVE} steps plan, run or merge at the same time')
        step['state'] = state
        for name, value in (('reason', reason), ('plan', plan), ('session', session), ('pr', pr),
                            *(extra or {}).items()):
            value = value(step) if callable(value) else value
            if value is not None:
                step[name] = value
        if state == 'blocked':  # set by hand: a retry of a dependency does not free it
            step['manual_block'] = True
        add_history(step, old, state, reason)
        blocked, freed = [], []
        if state in ('failed', 'blocked'):
            for dep in dependents(info, sid):
                other = steps[dep]
                if other.get('state') in ('queued', 'blocked'):
                    by = other.setdefault('blocked_by', [])
                    if sid not in by:
                        by.append(sid)
                    if other.get('state') == 'queued':
                        other['state'] = 'blocked'
                        blocked.append(dep)
        elif state == 'queued':
            for key in ('manual_block', 'conflicts', 'conflict_sha'):  # of the old work
                step.pop(key, None)
            freed = free_dependents(steps, sid)
        return {'flow': flow, 'step': sid, 'state': state, 'from': old, 'blocked': blocked,
                'unblocked': freed, 'ready': ready_steps(info)}


def session_entry(d, meta):
    st = read_json(d / 'state.json', {}) or {}
    return {'session': d.name, 'kind': meta.get('kind'), 'step': meta.get('step'),
            'target': meta.get('target'), 'status': st.get('status'),
            'alive': session_active(st)}


def flow_sessions(flow):
    """The runner sessions of a flow, oldest first."""
    common.on_sessions(flow)
    root = common.state_root() / 'sessions'
    out = []
    if not flow or not root.exists():
        return out
    for d in sorted(root.iterdir()):
        meta = read_json(d / 'session.json', {}) or {}
        if meta.get('flow') == flow:
            out.append(session_entry(d, meta))
    return out


def flow_questions(flow):
    """The question records of the flow's queue (questions/q<N>.json), oldest first."""
    folder = common.flow_dir(flow) / 'questions'
    found = [read_json(p) for p in folder.glob('q*.json')] if folder.is_dir() else []
    return sorted((q for q in found if isinstance(q, dict) and isinstance(q.get('seq'), int)),
                  key=lambda q: q['seq'])


def unanswered(q):  # an open question that waits for the user: no answer is kept for it
    return q.get('state') == 'open' and not q.get('kept_answer')


def queue_summary(flow):
    """The unanswered questions of the flow and its head (the oldest of them)."""
    open_ = [q for q in flow_questions(flow) if unanswered(q)]
    head = open_[0] if open_ else None
    return {'open': len(open_), 'head': head['qid'] if head else None,
            'head_shown': bool(head and head.get('shown'))}


def status(flow):
    """What a new chat needs to carry on: the stage, the claims, the restarts and the steps."""
    info = require_flow(flow)
    workers = info.get('workers') or {}
    return {'flow': flow, 'kind': info.get('kind'), 'stage': info.get('stage'),
            'state': info.get('state') or 'active', 'task': info.get('task'),
            'repo': info.get('repo'), 'accepted_design': info.get('accepted_design'),
            'base_branch': info.get('base_branch'), 'owner': info.get('owner'),
            'state_root': str(abs_state_root()), 'design': info.get('design'),
            'claims': [{k: w.get(k) for k in ('worker', 'stage', 'step', 'state', 'restarts',
                                              'claimed_iso')} for w in workers.values()],
            'active_claims': sorted(k for k, w in workers.items() if w.get('state') == 'active'),
            'restarts': info.get('restarts') or {},
            'epic': info.get('epic'), 'run': info.get('run'), 'publish': info.get('publish'),
            'steps': {sid: {k: s.get(k) for k in STATUS_STEP_KEYS if s.get(k) not in (None, [])}
                      for sid, s in (info.get('steps') or {}).items()},
            'ready': ready_steps(info) if info.get('steps') else [],
            'baseline_files': len(info.get('baseline') or {}), 'questions': queue_summary(flow),
            'sessions': flow_sessions(flow)}


def step_text(flow, sid, repo=None):
    """(text of the design file, design record, step id) of a design step of the flow."""
    info = require_flow(flow)
    sid = step_id(sid)
    found = info.get('design') or {}
    if not found.get('path'):
        raise FlowError(f'flow {flow} has no design: run design start first')
    candidates = [Path(repo) / found['path']] if repo else []
    candidates.append(Path(found.get('file') or found['path']))
    path = next((p for p in candidates if p.is_file()), None)
    if path is None:
        raise FlowError(f"the design file is gone: {found['path']}")
    return path.read_text(encoding='utf-8', errors='replace'), found, sid


def step_description(flow, sid, repo=None):
    """(one-line plan description, session extra) of a design step of the flow."""
    text, found, sid = step_text(flow, sid, repo)
    brief = step_brief(text, sid, found['path'])
    if brief is None:
        raise FlowError(f"the design {found['path']} has no step {sid}")
    return brief, {'step': sid, 'design': found['path']}


def session_owner(flow):
    """(owner chat, tab) of the flow for a new session, or (None, None) without flow.json."""
    info = load_flow(flow) or {}
    return info.get('owner'), info.get('tab')


# a worker command renews its lease this often while it runs (well under the watch gap)
LEASE_RENEW_S = float(os.environ.get('AUTOPILOT_LEASE_RENEW_S', 30))
LABEL_RE = re.compile(r'[^A-Za-z0-9._-]+')


def lease_file(flow, worker):
    """The lease file of a worker: <state>/flows/<flow>/leases/<label>.json."""
    name = LABEL_RE.sub('-', str(worker).strip()).strip('-.') or 'worker'
    return common.flow_dir(flow) / 'leases' / f'{name}.json'


def _write_lease(flow, worker, command, holding):
    try:
        write_json(lease_file(flow, worker), {'worker': worker, 'pid': os.getpid(), 't': now(), 'command': command,
                          'holding': holding})
    except OSError:
        pass  # a lease is a hint for the flow watcher: it never fails a command


def renew_lease(flow, worker, command=None):
    """Record that worker of the flow is alive now (no flow.json or no worker: nothing)."""
    worker = (worker or '').strip()
    if worker and load_flow(flow) is not None:
        _write_lease(flow, worker, command, False)


@contextlib.contextmanager
def worker_lease(flow, worker, command):
    """Hold the lease of worker while the with block runs.

    The lease is renewed every LEASE_RENEW_S from a thread, so a command that waits long (a
    question wait, a push, a merge) never looks like a lost worker to `flow next`. Without a
    worker label or a flow.json it does nothing.
    """
    worker = (worker or '').strip()
    if not worker or load_flow(flow) is None:
        yield
        return
    stop = threading.Event()
    _write_lease(flow, worker, command, True)

    def beat():
        while not stop.wait(LEASE_RENEW_S):
            _write_lease(flow, worker, command, True)
    thread = threading.Thread(target=beat, daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join(timeout=5)
        _write_lease(flow, worker, command, False)


def lease_time(flow, claim_info):
    """The last sign of life of a claimed worker: its lease, else its claim time."""
    lease = read_json(lease_file(flow, claim_info['worker']), {}) or {}
    return max(lease.get('t') or 0, claim_info.get('claimed') or 0,
               claim_info.get('renewed') or 0)


def lapsed_workers(flow, info=None):
    """The active claims whose worker renewed no lease for longer than the watch gap.

    A claim with a handoff keeps its lease: the driver waits in place of its worker."""
    info = info or load_flow(flow) or {}
    out = []
    for label, w in (info.get('workers') or {}).items():
        if w.get('state') != 'active' or w.get('handoff'):
            continue
        quiet = now() - lease_time(flow, dict(w, worker=label))
        if quiet > common.WATCH_GAP_S:
            out.append({'worker': label, 'stage': w.get('stage'), 'step': w.get('step'),
                        'quiet_s': int(quiet), 'since': lease_time(flow, dict(w, worker=label))})
    return out


def watcher_state(flow):
    """The flow watcher lease (flows/<flow>/watcher.json): who watches and whether it is live.

    `watched`: a `flow next` process holds the lease now. `between_watches`: the last watch
    ended less than the watch gap ago, so its chat starts the next one in a moment.
    """
    w = read_json(common.flow_dir(flow) / 'watcher.json', {}) or {}
    # the process token: a pid that another process uses now is not the watch
    watched = bool(w.get('pid')) and not common.owner_gone(w.get('pid'), w.get('proc'))
    return {'watched': watched,
            'between_watches': not watched and not w.get('pid') and bool(w.get('ended'))
            and now() - w['ended'] < common.WATCH_GAP_S,
            'watcher_owner': w.get('owner')}


def run_flow_command(fn, *args, **kwargs):
    """Call fn and emit its result; a FlowError or a lock timeout ends the command with an error."""
    try:
        emit(fn(*args, **kwargs))
    except (FlowError, common.LockTimeout) as exc:
        die(str(exc))


def with_lease(args, flow, command):
    """worker_lease for the --worker label of args (no label: no lease).

    A label without a flow ends the command with an error: the lease belongs to a flow.
    """
    worker = getattr(args, 'worker', None)
    if worker and not flow:
        die(f'--worker {worker} needs a flow: give --flow ID (a worker lease belongs to a flow)')
    return worker_lease(flow, worker, command)
