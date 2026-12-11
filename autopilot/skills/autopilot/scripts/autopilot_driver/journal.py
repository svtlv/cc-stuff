"""Step journals: an operation that a kill stops at any point continues at its first open step
and repeats no finished side effect.

    with journal.op_lock(folder, 'merge', sid):
        j = journal.begin(folder, 'merge', sid, params={...}, steps=STEPS)
        j.step('merge', do=merge, check=merged)   # check: the effect is visible already
        ...
        j.finish()

A journal is <kind>[-<key>].json in an ops/ folder (ops_dir). Each step writes its marker after
its side effect, so a kill between the two leaves an open step whose check finds the effect.
A child that a step starts with common.run_quiet(label=...) can outlive a kill (an orphan git
or gh still at work): the journal stores its pid, and a rerun waits for it before the check.
The test-only crash points (AUTOPILOT_CRASH_AT) of an operation come from crash_points.
"""
import contextlib
import hashlib
import json
import re
import threading
import time
from pathlib import Path

from . import common

NAME_RE = re.compile(r'[a-z][a-z0-9-]*')        # an operation kind or a step name
KEY_RE = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]*')  # a story id, a question id, a hash
OPS_LOG = 'ops.jsonl'  # the replaced journals of a folder: their facts outlive the file
ORPHAN_WAIT_S = 300  # the longest wait for a child of a killed run (its own timeout is 120 s)


class JournalError(Exception):
    """A journal used against its rules (a step it does not declare, no operation lock)."""


class LockOrderError(JournalError):
    """An operation lock asked for inside git_lock or a story publish lock."""


class OrphanRunning(JournalError):
    """A child of a killed run of the operation still runs after ORPHAN_WAIT_S."""


class PendingOperation(JournalError):
    """An older run of the operation with other params has marked steps, and no reconcile."""

    def __init__(self, path, record):
        done = ', '.join(record.get('done') or {})
        super().__init__(f'{path} holds an unfinished run with other params (done: {done}): '
                         'settle it first, then start the new run')
        self.path, self.record = Path(path), record


_held = threading.local()  # the operation locks of this thread


def _ops_held():
    if not hasattr(_held, 'paths'):
        _held.paths = []
    return _held.paths


def _plain(value):
    """value as JSON gives it back (tuples become lists), so stored and new params compare."""
    return json.loads(json.dumps(value, sort_keys=True, ensure_ascii=False))


def digest(*parts):
    """A short stable hash of JSON-able parts (an operation id, the key of a journal)."""
    raw = json.dumps(parts, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()[:16]


def op_id(kind, key=None, params=None):
    """The id of one operation: equal kind, key and params give the same id in every run, so a
    visible result that carries it (a decision line, a flow record) is found after the journal."""
    return digest(kind, key, _plain(params))


def _name(kind, key=None):
    if not NAME_RE.fullmatch(kind or ''):
        raise JournalError(f'bad operation kind: {kind!r}')
    if key is None:
        return kind
    if not KEY_RE.fullmatch(str(key)):
        raise JournalError(f'bad operation key: {key!r}')
    return f'{kind}-{key}'


def ops_dir(flow=None, sdir=None):
    """The journal folder: flows/<flow>/ops/, sessions/<id>/ops/, else <state>/ops/."""
    if flow and sdir:
        raise JournalError('ops_dir takes a flow or a session folder, not both')
    if flow:
        base = common.flow_dir(flow)
    else:
        base = Path(sdir) if sdir else common.state_root()
    return common.make_dirs(base / 'ops')


def crash_points(kind, steps):
    """Every crash point of an operation, in the order a full run passes them."""
    middle = [f'{kind}.{step}.{when}' for step in steps for when in ('before', 'done')]
    return [f'{kind}.begin', *middle, f'{kind}.end', f'{kind}.closed']


@contextlib.contextmanager
def op_lock(folder, kind, key=None, wait=None):
    """Hold <kind>[-<key>].lock, beside the journal, from its first lookup until finish.

    The lock order: the operation lock first, git_lock second, the story publish lock inside
    them. An operation lock asked for inside one of the other two raises LockOrderError.
    """
    name = _name(kind, key)
    mine = _ops_held()
    inner = [p for p in common.held_locks() if p not in mine
             and (p.name == 'git.lock' or p.name.startswith('publish-'))]
    if inner:
        raise LockOrderError(f'take the operation lock {name}.lock before {inner[0]}')
    path = Path(folder) / f'{name}.lock'
    with common.file_lock(path, wait=wait):
        mine.append(path)
        try:
            yield path
        finally:
            mine.remove(path)


@contextlib.contextmanager
def adopted(folder, kind, key, guard):
    """Use the journal <kind>[-<key>] of another run without its operation lock, while this
    thread holds guard: a lock that every run of the operation holds for each lookup and change
    of its journal (git_lock for design merge). A live holder of the operation lock waits for
    guard, then finds the journal settled. A kill leaves no lock of its own here.
    """
    path = Path(folder) / f'{_name(kind, key)}.lock'
    if Path(guard) not in common.held_locks():
        raise JournalError(f'hold {guard} to use {path.stem}.json without its operation lock')
    mine = _ops_held()
    mine.append(path)
    try:
        yield path
    finally:
        mine.remove(path)


def begin(folder, kind, key=None, params=None, steps=(), reconcile=None, data=None,
          resume=None):
    """Open the journal <kind>[-<key>].json, or resume it when its params are equal.

    An older journal with other params and no marked step is replaced and the replacement is
    logged as superseded. One with marked steps is first given to reconcile(old journal), which
    settles every recorded effect (rolls the run forward, or logs it, so no fact is lost);
    without reconcile PendingOperation is raised and nothing changes. data: values stored at
    the start; a resumed run keeps the stored ones (the first run wins). resume(old journal):
    False when a state that is data, not a param, changed since the older run (a branch tip),
    so the older journal is treated like one with other params. Hold op_lock first.
    """
    folder = Path(folder)
    name = _name(kind, key)
    steps = tuple(steps)
    for step in steps:
        if not NAME_RE.fullmatch(step):
            raise JournalError(f'bad step name of {kind}: {step!r}')
    if len(set(steps)) != len(steps):
        raise JournalError(f'{kind} declares a step twice: {steps}')
    if folder / f'{name}.lock' not in _ops_held():
        raise JournalError(f'hold op_lock({kind!r}, {key!r}) before journal.begin')
    path = folder / f'{name}.json'
    params = _plain(params)
    old = common.read_json(path)
    if old is None and path.exists() or old is not None and not isinstance(old, dict):
        raise JournalError(f'{path} cannot be read: it is kept for a manual check')
    superseded = None
    if old is not None:
        if old.get('params') == params and (
                resume is None or resume(Journal(path, old, resumed=True))):
            journal = Journal(path, old, resumed=True)
            if old.get('steps') != list(steps):
                old['steps'] = list(steps)
                journal.save()
            common.crash_point(f'{kind}.begin')
            return journal
        done = list(old.get('done') or {})
        if done:
            if reconcile is None:
                raise PendingOperation(path, old)
            reconcile(Journal(path, old, resumed=True))
        superseded = {'op_id': old.get('op_id'), 'params': old.get('params'), 'done': done,
                      'reconciled': bool(done)}
        common.append_jsonl(folder / OPS_LOG, {
            't': time.strftime('%Y-%m-%d %H:%M:%S'), 'event': 'superseded', 'journal': name,
            'by': op_id(kind, key, params), **superseded})
    record = {'kind': kind, 'key': key, 'op_id': op_id(kind, key, params), 'params': params,
              'steps': list(steps), 'started': time.time(),
              'done': {}, 'data': _plain(data or {})}
    if superseded:
        record['superseded'] = superseded
        # an orphan git or gh of the older journal still works for the remote: the new journal
        # keeps its pid, so wait_orphans and `flow stop` find it
        left = [c for c in old.get('children') or ()
                if isinstance(c, dict) and not common.owner_gone(c.get('pid'), c.get('token'))]
        if left:
            record['children'] = left
    journal = Journal(path, record, resumed=False)
    journal.save()
    common.crash_point(f'{kind}.begin')
    return journal


class Journal:
    """One open operation: its params, its step markers and its stored data."""

    def __init__(self, path, record, resumed):
        self.path = Path(path)
        self.record = record
        self.resumed = resumed  # True: it continues an older run that a kill stopped
        self.closed = False

    kind = property(lambda self: self.record['kind'])
    key = property(lambda self: self.record.get('key'))
    params = property(lambda self: self.record.get('params'))
    op_id = property(lambda self: self.record.get('op_id'))
    steps = property(lambda self: tuple(self.record.get('steps') or ()))
    data = property(lambda self: self.record.setdefault('data', {}))

    @property
    def marked(self):
        """The names of the marked steps, in the order they were marked."""
        return list(self.record.get('done') or {})

    def mark(self, name):
        """The marker of a step ({'data', 't', 'how'}), or None while it is open."""
        return (self.record.get('done') or {}).get(name)

    def save(self):
        common.write_json(self.path, self.record)

    def store(self, **values):
        """Keep values in the journal (durably), for the steps of a resumed run."""
        self._usable()
        self.data.update(_plain(values))
        self.save()

    def _usable(self):
        if self.closed:
            raise JournalError(f'{self.path.name} is finished')

    def step(self, name, do, check=None):
        """Run one step once: the stored data when it is marked; else check() data (the effect is
        there: how 'found') or do() data (how 'ran'), then the marker.

        check returns None or False while the effect is missing. A check that cannot decide (a
        lookup error) raises, and do does not run after an unclear check.
        """
        self._usable()
        if name not in self.steps:
            raise JournalError(f'{self.kind} declares no step {name!r}: {self.steps}')
        mark = self.mark(name)
        if mark is not None:
            return mark.get('data')
        common.crash_point(f'{self.kind}.{name}.before')
        self.wait_orphans()
        found = check() if check else None
        if found is None or found is False:
            data, how = self._watched(name, do), 'ran'
        else:
            data, how = found, 'found'
        data = _plain(data)
        common.crash_point(f'{self.kind}.{name}.done')
        self.record.setdefault('done', {})[name] = {
            'data': data, 't': time.strftime('%Y-%m-%d %H:%M:%S'), 'how': how}
        self.record.pop('children', None)
        self.save()
        return data

    def _watched(self, name, do):
        """do(), while each labelled child it starts is stored (pid and start token) before
        the child can work: a rerun after a kill finds it with wait_orphans."""
        def note(label, pid):
            self.record.setdefault('children', []).append(
                {'step': name, 'label': label, 'pid': pid, 'token': common.process_token(pid)})
            self.save()

        common.CHILD_WATCH.append(note)
        try:
            return do()
        finally:
            common.CHILD_WATCH.remove(note)

    def wait_orphans(self):
        """Wait until every child that an older run started (stored by _watched) has ended,
        then forget them: an orphan git or gh may still finish the side effect of its step, so
        the check comes after it. A pid that now belongs to another process does not count.
        Raises OrphanRunning after ORPHAN_WAIT_S seconds."""
        children = self.record.get('children') or []
        deadline = time.monotonic() + ORPHAN_WAIT_S
        for child in children:
            if common.owner_gone(child.get('pid'), child.get('token')):
                continue
            while common.pid_alive(child['pid']):
                if time.monotonic() >= deadline:
                    raise OrphanRunning(
                        f"{child['label']} (pid {child['pid']}) of a stopped {self.kind} still "
                        f"runs: wait until it ends, then run the same command again")
                time.sleep(0.1)
        if children:
            self.record.pop('children')
            self.save()

    def finish(self):
        """The operation ended: delete the journal durably. A visible result carries op_id, so a
        rerun after the delete (crash point .closed) finds it and logs nothing twice."""
        self._usable()
        common.crash_point(f'{self.kind}.end')
        common.on_removed(self.path)  # first the mirror: a finished journal never comes back
        with contextlib.suppress(FileNotFoundError):
            self.path.unlink()
        common.fsync_dir(self.path.parent)
        self.closed = True
        common.crash_point(f'{self.kind}.closed')


def running_children(folder):
    """The labels of the children (an orphan git or gh) that a journal of folder stores and that
    still run: a killed command can leave one at work, with no lock held. folder may not exist."""
    return [child.get('label') or '?'
            for record in open_ops(folder) for child in record.get('children') or ()
            if isinstance(child, dict) and not common.owner_gone(child.get('pid'), child.get('token'))]


def open_ops(folder, kind=None):
    """The unfinished journals in folder (of one kind), oldest first: their records with path.

    An unreadable journal is listed with its path and 'error' whatever the kind, never left out.
    """
    out = []
    for path in sorted(Path(folder).glob('*.json')):
        if path.name.startswith('.'):
            continue
        record = common.read_json(path)
        if not isinstance(record, dict):
            record = {'error': 'unreadable journal'}
        elif kind and record.get('kind') != kind:
            continue
        out.append({**record, 'path': str(path)})
    return sorted(out, key=lambda r: r.get('started') or 0)
