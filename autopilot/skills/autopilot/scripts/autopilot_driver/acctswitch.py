"""Follow an account switch of the chat: stop each session on the old account, resume it on the new.

`chataccount.observe` records the switch in the holder (`account_switch`). This module finds the
sessions that it concerns and moves them. `detect` only reads. `switch` runs one pass:

    open moves of the journal ─► each ready session ─► outcomes ─► settled
                                      │ one move, under move.lock of the session
                                      └ stop-<session> ─► resume-<session>

Each poll runs a pass, so a pass that has nothing to do writes nothing. A pass reads the account
from the holder and never from its own environment: an old process still has the old account.

Which sessions move (`scan`): a part of the account (`claude`, `codex`) moves when it follows the
chat (`chataccount.following`), the session uses it (`capabilities.tools_used`) and it differs from
the newest account of the chat. Only the newest session of each story (or decision) and kind
counts, and nothing of a flow that stops. A session that ended stays as it is.

The outcome of each session, in `account_switch.sessions` as `{outcome, text, ...}`:

- `moved`: it continues as `new_session` on the new account.
- `blocked`: a resume would lose ticked work with no commit, so it is not stopped. `step` is what
  the user can do. Each pass tries again.
- `held`: the same, found only after the stop. The user does `step`, then `AP resume`.
- `failed`: it did not start again. No pass tries again before a new switch or an `AP resume`.
- `ended`: it ended by itself, or the user stopped it.
- `long-limit`: it failed on a long limit before. It is not moved, only named with `AP resume`.

`settled` is the time when no session was left. It goes away when one comes again: an old process
can still start a session on the old account.

The journal `account-switch.json` (in the ops/ folder of the holder) has the params `{switch}` and
two steps for each session. Its data `moves` is `{session: {parts, outcome}}`, stored before the
first side effect of a move; a move with no `outcome` is open. A kill leaves it open, and the next
pass completes it first, also when its session is not ready any more. The visible results are the
checks: the supervisor is gone, and a session with `restore_from` is there. A newer switch takes the
open moves over, and they end on the newest account. A busy lock is no outcome: the move stays open.

Who runs a pass: `flow next`, `next` of the owner chat or of a worker with a claim, and the watchdog.
Each other command can ask what a pass does with a session (`in_move`, `explains_loss`).

Layer: above `control`, below `flowcmd`.
"""
import collections
import contextlib
import io
import json
import os
from pathlib import Path
import time

from . import (
    account, capabilities, chataccount, common, control, jobs, journal, sessions, uncommitted)
from .flows import FlowError, QUIET_STATES, step_id

KIND = 'account-switch'
SWITCH_STEPS = ('stop', 'resume')  # of one move: the steps are stop-<session>, resume-<session>
MOVED, BLOCKED, HELD, FAILED = 'moved', 'blocked', 'held', 'failed'
ENDED, LONG_LIMIT = 'ended', 'long-limit'
NO_RETRY = (HELD, FAILED)      # until a new switch, or a resume of the user
LEFT = (BLOCKED, *NO_RETRY)    # the switch is not settled
STOP_WAIT_S = 45  # a supervisor stops its runner with three signals, 10 s for each
GONE_S = 10       # how long a killed supervisor may still be there

Found = collections.namedtuple('Found', 'ready starting long_limit')  # not registered: starting


# --- the sessions

class Session:
    """One session of a holder, as its files are now. scan sets parts: those that move."""

    def __init__(self, folder, meta):
        self.dir, self.name, self.meta, self.parts = folder, folder.name, meta, []
        self.st = common.read_json(folder / 'state.json', {}) or {}
        self.kind, self.step = meta.get('kind'), step_id(meta.get('step'))
        self.work = (self.step, meta.get('decision'))  # each decision model is its own work
        self.created, self.status = meta.get('created') or 0, self.st.get('status')

    @property
    def long_limit(self):
        return self.status == 'failed' and \
            (self.st.get('limit') or {}).get('handled_by') == 'agent'

    @property
    def starting(self):
        """Its launch runs now: no supervisor has registered yet."""
        return self.status == 'starting' and not self.st.get('pid') \
            and common.now() - self.created < sessions.REGISTER_WAIT_S

    @property
    def at(self):
        """The point of its work: the task, the review round, or its kind."""
        tasks, rounds = self.st.get('tasks') or {}, self.st.get('review_rounds')
        if self.st.get('phase') == 'implementing tasks' and tasks.get('current_task'):
            return tasks['current_task']
        if self.kind == 'plan' and rounds:
            return f'plan review round {rounds}'
        return self.st.get('section') or self.kind


def session_folder(name):
    return common.state_root() / 'sessions' / name


def sessions_of(holder):
    """The sessions of a holder, oldest first."""
    if isinstance(holder, Path):
        found = chataccount.chain(holder)
    else:
        metas = [(path.parent, common.read_json(path))
                 for path in (common.state_root() / 'sessions').glob('*/session.json')]
        found = sorted([x for x in metas if isinstance(x[1], dict) and x[1].get('flow') == holder],
                       key=chataccount.by_age)
    return [Session(folder, meta) for folder, meta in found]


def moving(meta, info):
    """The parts of a session (its session.json) that the switch in `info` moves."""
    changed = account.switched(meta.get('account'), info['account_switch']['to'])
    follows = chataccount.following(meta, info) if changed else []
    used = capabilities.tools_used(meta) if follows else []
    return [part for part in changed if part in follows and part in used]


def stops(info):
    """True for a flow that stops, is stopped or is done: nothing of it moves."""
    return info.get('state') in QUIET_STATES


def scan(holder, info):
    """The sessions that the switch in `info` concerns now (Found). It only reads."""
    found = Found([], [], [])
    if stops(info):
        return found
    everyone = sessions_of(holder)
    newest = {s.work: s for s in everyone}
    of_kind = {(s.work, s.kind): s for s in everyone}
    for s in everyone:
        if of_kind[s.work, s.kind] is not s or s.status in sessions.ENDED and not s.long_limit:
            continue
        s.parts = moving(s.meta, info)
        if not s.parts:
            continue
        if not s.st.get('pid'):
            if s.starting:
                found.starting.append(s)
        elif not (s.long_limit or sessions.session_lost(s.st)):
            found.ready.append(s)
        elif newest[s.work] is s and not replaced(s, info):
            (found.long_limit if s.long_limit else found.ready).append(s)
    return found


def replaced(s, info):
    """True when the story of a lost session has no work for it: it is merged, the user skipped it
    (a long limit is still named), or it was queued again after the start of the session."""
    story = (info.get('steps') or {}).get(s.step) or {}
    state = story.get('state')
    skipped = state == 'failed' or state == 'blocked' and not story.get('conflicts')
    again = max((h.get('t') or 0 for h in story.get('history') or ()
                 if h.get('to') == 'queued'), default=0)
    return state == 'done' or skipped and not s.long_limit or s.created < again


def outcome_of(info, name):
    """The outcome of a session in the switch of `info`, or None."""
    return ((info['account_switch'].get('sessions') or {}).get(name) or {}).get('outcome')


def resumes_of(sdir):
    """The ids of the sessions that resumed a session, oldest first."""
    return [folder.name for folder, meta in chataccount.chain(sdir)
            if meta.get('restore_from') == sdir.name]


def resumed(sdir):
    """{session}: the newest session that resumed a session; None while there is none, or its
    resume is not finished."""
    made = resumes_of(sdir)
    return {'session': made[-1]} if made and not (sdir / 'ops' / 'resume.json').exists() else None


def stopped(sdir):
    """{pid}: the supervisor of a session is gone, or the session ended (it can linger after its
    end). None while it runs."""
    st = common.read_json(sdir / 'state.json', {}) or {}
    if st.get('status') in sessions.ENDED or \
            st.get('pid') and common.owner_gone(st['pid'], st.get('pid_token')):
        return {'pid': st.get('pid')}
    return None


def ops_file(holder, suffix):
    """The journal (`.json`) or the operation lock (`.lock`) of a holder."""
    return chataccount.folder_of(holder) / 'ops' / f'{KIND}{suffix}'


def lock_held(path):
    """True while a live process holds a lock file."""
    owner = common.lock_owner(path)
    return bool(owner) and not common.owner_gone(owner[1], owner[3])


def open_moves(holder):
    """The sessions whose move is open in the journal of a holder."""
    record = common.read_json(ops_file(holder, '.json'))
    moves = ((record.get('data') or {}).get('moves') or {}) if isinstance(record, dict) else {}
    return [name for name, move in moves.items() if not move.get('outcome')]


def in_move(holder, name):
    """True while a switch moves a session, also in another process: its move is open, its move
    lock is held, or a pass runs that comes to it soon."""
    if name in open_moves(holder) or lock_held(session_folder(name) / chataccount.MOVE_LOCK):
        return True
    info = chataccount.pending(holder) if lock_held(ops_file(holder, '.lock')) else {}
    return bool(info) and any(s.name == name and outcome_of(info, name) not in NO_RETRY
                              for s in scan(holder, info).ready)


def explains_loss(holder, sdir):
    """True when a session that looks lost is no news, because of a switch: it moves the session
    now, or it stopped the session and its own line says why there is no new one."""
    if in_move(holder, sdir.name):
        return True
    # only now: a move that ended between the look of the caller and this one shows here
    if (common.read_json(sdir / 'state.json', {}) or {}).get('status') in sessions.ENDED:
        return True
    info = chataccount.pending(holder)
    return bool(info) and outcome_of(info, sdir.name) in NO_RETRY


# --- detect

def detect(holder, current=None):
    """The switch of a holder and what it has to move now; None with no switch. It only reads.

    current: an account record. The result is then the one that its observation would give:
    `switch` is None for a switch that is not stored yet.
    """
    info = dict(chataccount.load_holder(holder) or {})
    known = (info.get('account_switch') or {}).get('id')
    if account.fields_of(current) is not None:
        chataccount.note_account(info, current, info.get('chat_account_owner'))
    if not chataccount.has_switch(info):
        return None
    latest, found = info['account_switch'], scan(holder, info)
    old, new = chataccount.profiles(latest)

    def entry(s):
        return {'session': s.name, 'kind': s.kind, 'step': s.step, 'at': s.at, 'parts': s.parts,
                'target': account.moved(s.meta['account'], latest['to'], s.parts)}
    moves = [entry(s) for s in found.ready if outcome_of(info, s.name) not in NO_RETRY]
    return {'switch': latest['id'] if latest['id'] == known else None, 'old': old, 'new': new,
            'point': dict(chataccount.point_of(holder, info), sessions=[
                {key: move[key] for key in ('session', 'step', 'at')} for move in moves]),
            'moves': moves, 'long_limit': [entry(s) for s in found.long_limit]}


# --- the two side effects of a move

def stop_supervisor(sdir, message):
    """Stop the supervisor of a session for a switch (`message`: the id, the parts and the new
    account) and wait until it is gone. It writes no end status, so the session can be resumed.

    A supervisor that stays is killed, only when its start token says that the process is still
    that supervisor. FlowError when it does not stop.
    """
    if not asked(sdir):
        common.atomic_write(sdir / 'inbox' / f'{time.time_ns()}.json',
                            json.dumps({'switch': message}))
    found = wait_stopped(sdir, STOP_WAIT_S)
    if not found:
        st = common.read_json(sdir / 'state.json', {}) or {}
        pid, token = st.get('pid'), st.get('pid_token')
        if token and common.process_token(pid) == token:
            common.kill_tree(pid, graceful=False)
            found = wait_stopped(sdir, GONE_S)
            if found:  # it could not remove its own job from the service manager
                launch = (common.read_json(sdir / 'session.json', {}) or {}).get('launch') or {}
                jobs.release_job(launch.get('method'), launch.get('label'))
    if not found:
        raise FlowError(f'the supervisor of session {sdir.name} (process {pid}) does not stop. '
                        f'Stop it, then run AP resume {sdir.name}')
    return found


def asked(sdir):
    """True when the supervisor of a session got the message of a switch, or will read it."""
    st = common.read_json(sdir / 'state.json', {}) or {}
    inbox = [common.read_json(path) for path in (sdir / 'inbox').glob('*.json')]
    return any(e.get('kind') == 'switch' for e in st.get('events') or ()) \
        or any(isinstance(message, dict) and 'switch' in message for message in inbox)


def wait_stopped(sdir, seconds):
    deadline = time.monotonic() + seconds
    while True:
        found = stopped(sdir)
        if found or time.monotonic() >= deadline:
            return found
        time.sleep(0.2)


def resume(sdir, target):
    """Resume a stopped session on the account `target`: {session}. It prints nothing and keeps
    the working folder.

    FlowError: the resume or the launch is refused. LockTimeout: a lock was busy, also after the
    new session started, so the resume is not finished.
    """
    out, here = io.StringIO(), None
    with contextlib.suppress(OSError):  # the folder of this process can be gone
        here = os.getcwd()
    try:
        with contextlib.redirect_stdout(out):
            result = control.resume_session(
                sdir, common.read_json(sdir / 'session.json', {}) or {}, target)
    except SystemExit:  # common.die printed why
        raise FlowError(printed_error(out.getvalue())) from None
    except journal.JournalError as exc:
        if isinstance(exc, journal.OrphanRunning):
            raise
        raise FlowError(str(exc)) from None  # a damaged journal: the next pass gets it again
    finally:
        if here:
            with contextlib.suppress(OSError):
                os.chdir(here)
    if (sdir / 'ops' / 'resume.json').exists():
        raise common.LockTimeout(result.get('step_error') or 'the resume is not finished')
    return {'session': result['session']}


def printed_error(text):
    """The error that a command printed as JSON before it ended."""
    for line in reversed(text.splitlines()):
        with contextlib.suppress(ValueError):
            found = json.loads(line)
            if isinstance(found, dict) and found.get('error'):
                return found['error']
    return 'the launch was refused'


# --- the operation

def switch(holder, current=None, chat=None):
    """One pass of the account switch of a holder: move each session that is ready.

    current: the account record of the chat `chat`, observed first; without it only the stored
    switch runs. Returns None with no switch, else {switch, busy, sessions, settled}. `busy` says
    why something waits for the next pass (a held lock), or is None.
    """
    if current is not None:
        chataccount.observe(holder, current, chat)
    info, busy = chataccount.pending(holder), None
    if not info:
        return None
    try:
        chataccount.log_change(holder)
        if has_work(holder, info):
            folder = journal.ops_dir(sdir=chataccount.folder_of(holder))
            with journal.op_lock(folder, KIND, wait=0):
                busy = Pass(holder, folder).run()
    except (common.LockTimeout, journal.JournalError) as exc:
        busy = str(exc)
    now = (chataccount.pending(holder) or info)['account_switch']
    return {'switch': now['id'], 'busy': busy, 'sessions': now.get('sessions') or {},
            'settled': now.get('settled')}


def has_work(holder, info):
    """False when a pass would do nothing: then it takes no lock. It only reads."""
    if ops_file(holder, '.json').exists():
        return True
    if stops(info):
        return False
    found = scan(holder, info)
    return not info['account_switch'].get('settled') or bool(found.ready or found.starting) \
        or any(outcome_of(info, s.name) is None for s in found.long_limit)


def edit_switch(holder, switch_id, change):
    """change(account_switch) under the lock of the holder, only while `switch_id` is the stored
    switch: an older pass never writes into a newer one."""
    with contextlib.suppress(FlowError):
        with chataccount.edit_holder(holder) as info:
            stored = dict(info.get('account_switch') or {})
            if stored.get('id') != switch_id:
                raise FlowError('a newer switch is stored')  # no write
            change(stored)
            info['account_switch'] = stored


class Pass:
    """One pass of the operation. Hold the operation lock."""

    def __init__(self, holder, folder):
        self.holder, self.folder = holder, folder
        self.journal = None  # the open journal, when there is one
        self.tried = set()   # the sessions of this pass: each one once
        self.busy = None     # why a move waits for the next pass

    def run(self):
        path = ops_file(self.holder, '.json')
        if path.exists():  # a kill or a busy lock left it
            record = common.read_json(path)
            record = record if isinstance(record, dict) else {}  # begin says that it is damaged
            self.begin(record.get('params'), (record.get('data') or {}).get('moves') or {})
            for name in self.open_moves():
                self.locked(name)
        while True:
            info = chataccount.pending(self.holder)  # again: a newer switch can come at any time
            name = next((s.name for s in scan(self.holder, info).ready if s.name not in self.tried
                         and outcome_of(info, s.name) not in NO_RETRY), None) if info else None
            if name is None:
                break
            self.locked(name)
        if self.journal and not self.open_moves():
            self.journal.finish()
            self.journal = None
        self.settle()
        return self.busy

    def info(self):
        """The data of the holder now: each step uses the newest switch."""
        found = chataccount.pending(self.holder)
        if not found:
            raise journal.JournalError(f'{self.holder} has no account switch any more')
        return found

    # --- the journal

    def moves(self):
        return (self.journal.data.get('moves') or {}) if self.journal else {}

    def open_moves(self):
        return [name for name, move in self.moves().items() if not move.get('outcome')]

    def begin(self, params, moves, new=()):
        """Open or continue the journal with the steps of `moves` and of the sessions `new`."""
        steps = [f'{step}-{name}' for name in [*moves, *new] for step in SWITCH_STEPS]
        # reconcile: run() tried each open move of an older switch before, and `moves` carries the
        # ones that are still open into the new journal. So nothing of it is lost
        self.journal = journal.begin(self.folder, KIND, params=params, steps=steps,
                                     reconcile=lambda older: None, data={'moves': moves})

    def add(self, name, info, parts):
        """Store a new move in the journal of the switch in `info`."""
        params = {'switch': info['account_switch']['id']}
        kept = {n: move for n, move in self.moves().items()
                if self.journal.params == params or not move.get('outcome')}
        self.begin(params, kept, [name])
        self.store(name, {'parts': parts})

    def store(self, name, move):
        self.journal.store(moves={**self.moves(), name: move})

    def drop(self, name):
        """Forget a move that did nothing yet, when the journal has it."""
        if name in self.moves():
            self.journal.store(moves={n: m for n, m in self.moves().items() if n != name})

    # --- one move

    def locked(self, name):
        """The move of a session under its move lock. A busy lock, here or inside the move, is no
        result: the next pass tries again, and the other sessions still move."""
        self.tried.add(name)
        try:
            if not (session_folder(name) / 'session.json').is_file():
                return self.close(name, ENDED, f'the folder of session {name} is gone')
            with common.file_lock(session_folder(name) / chataccount.MOVE_LOCK, wait=0):
                self.move(name)
        except (common.LockTimeout, journal.JournalError) as exc:
            self.busy = str(exc)

    def move(self, name):
        """Move one session, from its first open step."""
        info, s = self.info(), self.session(name)
        stored, known = name in self.moves(), outcome_of(info, name)
        if stored and known in NO_RETRY:  # a kill came after the outcome and before its mark
            return self.store(name, {**self.moves()[name], 'outcome': known})
        untouched = not stopped(s.dir) and not asked(s.dir)  # also after a kill
        if untouched or not stored:
            blocked = None
            if not stops(info) and s.status not in sessions.ENDED:
                s.parts = moving(s.meta, info)  # none: the chat came back to its account
                blocked = untouched and s.parts and uncommitted.resume_lost(s.meta, s.kind)
            if blocked:
                self.record(info, s, BLOCKED, blocked.partition('\n')[0], step=blocked)
            if blocked or not s.parts:
                return self.drop(name)
        if not stored:
            self.add(name, info, s.parts)
        try:
            aim = self.aim(s, info)
            self.journal.step(f'stop-{name}', check=lambda: stopped(s.dir),
                              do=lambda: stop_supervisor(s.dir, {
                                  'id': aim['switch'], 'parts': aim['parts'], 'to': aim['target']}))
            info, s = self.info(), self.session(name)
            why = self.ended(s, info)
            if why:
                return self.end(s, why, info)
            target = self.aim(s, info)['target']  # a newer switch can come while a runner stops
            new = self.journal.step(f'resume-{name}', check=lambda: resumed(s.dir),
                                    do=lambda: resume(s.dir, target))['session']
        except (common.LockTimeout, journal.JournalError):  # LockTimeout is an OSError too
            raise
        except (FlowError, OSError) as exc:
            return self.refused(s, info, str(exc))
        self.close(name, MOVED, f'session {name} continues as {new} on {account.describe(target)}',
                   info, new_session=new)

    def session(self, name):
        folder = session_folder(name)
        return Session(folder, common.read_json(folder / 'session.json', {}) or {})

    def aim(self, s, info):
        """Write where a session goes into its switch.json, from the newest switch: also an
        `AP resume` of the user takes it from there."""
        latest = info['account_switch']
        parts = {*self.moves()[s.name]['parts'], *moving(s.meta, info)}
        data = {'switch': latest['id'], 'parts': [p for p in account.PARTS if p in parts],
                'target': account.moved(s.meta.get('account'), latest['to'], parts)}
        if common.read_json(s.dir / chataccount.SWITCH_FILE) != data:
            common.write_json(s.dir / chataccount.SWITCH_FILE, data)
        return data

    def ended(self, s, info):
        """Why a stopped session must not start again, or None."""
        if resumed(s.dir):
            return None
        if stops(info):
            return f"the flow is {info['state']}"
        if s.status in sessions.ENDED and not resumes_of(s.dir):
            return f'it is {s.status}'
        return None

    def end(self, s, why, info):
        control.end_lost(s.dir, why)  # the switch stopped it: it is no lost session any more
        self.close(s.name, ENDED, f'session {s.name} does not go on: {why}', info)

    def refused(self, s, info, why):
        """The outcome of a session that did not start again."""
        latest = chataccount.pending(self.holder)
        if stops(latest):  # the launch saw a flow stop
            return self.end(s, f"the flow is {latest['state']}", info)
        if why.startswith(uncommitted.RESUME_LOST):
            return self.close(s.name, HELD, why.partition('\n')[0], info, step=why)
        return self.close(s.name, FAILED, why, info)

    # --- the outcomes

    def close(self, name, outcome, text, info=None, **more):
        """The end of a move: its outcome, then the mark in the journal."""
        self.record(info or self.info(), self.session(name), outcome, text, **more)
        if name in self.moves():
            self.store(name, {**self.moves()[name], 'outcome': outcome})

    def record(self, info, s, outcome, text, **more):
        """Log an outcome when it changes, and keep it in the switch that `info` holds. The line
        comes first: a kill between the two logs nothing twice and loses nothing."""
        switch_id = info['account_switch']['id']
        value = {'outcome': outcome, 'text': text, 'at': s.at, **more}
        if (self.info()['account_switch'].get('sessions') or {}).get(s.name) == value:
            return
        chataccount.log_switch(self.holder, switch_id, session=s.name, **value)

        def change(stored):
            stored['sessions'] = {**(stored.get('sessions') or {}), s.name: value}
        edit_switch(self.holder, switch_id, change)

    def settle(self):
        """The outcomes that changed with no move, then settled."""
        info = chataccount.pending(self.holder)
        if not info or stops(info):
            return
        found = scan(self.holder, info)
        ready = {s.name for s in found.ready}
        for name, value in (info['account_switch'].get('sessions') or {}).items():
            if value.get('outcome') not in LEFT:
                continue
            s = self.session(name)
            new = resumed(s.dir)
            if new:  # an AP resume of the user
                self.record(info, s, MOVED, f"session {name} continues as {new['session']}",
                            new_session=new['session'])
            elif name not in ready and not resumes_of(s.dir):
                self.record(info, s, ENDED, f'session {name} has nothing left to move')
        for s in found.long_limit:
            self.record(info, s, LONG_LIMIT, f'session {s.name} failed on a long limit before the '
                        f'switch and is not moved: run AP resume {s.name}')
        latest = self.info()['account_switch']
        if latest['id'] != info['account_switch']['id']:
            return  # the next pass settles the newer switch
        left = bool(self.open_moves() or found.ready or found.starting or any(
            value.get('outcome') in LEFT for value in (latest.get('sessions') or {}).values()))
        if left == bool(latest.get('settled')):
            edit_switch(self.holder, latest['id'], lambda stored: stored.pop('settled')
                        if left else stored.update(settled=common.now()))
