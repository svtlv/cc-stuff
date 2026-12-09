"""What the commands say about an account switch: the `ACCOUNT CHANGED` text of the commands that
watch and of the hooks, the facts for `flow recover`, and the switches of the final report.

The source is the decision log of the holder: `chataccount` writes one line of kind `switch` for
each switch, and `acctswitch` one for each outcome of a session. A watch keeps how many of these
lines its chat has seen (`unseen` gives the others), so each one is reported once:

- `flow next`: the count is `switch_lines` of the flow cursor. `flowwatch` puts the switches into
  its report and prints `block_lines`. `LoginFile` tells it that the login can be a new one.
- `next` (`SessionSwitch`): a worker, and the chat of a flow session, get only the new id of a
  session that moved. The chat of a session with no flow has no `flow next`, so it gets the block
  here; the count is in `switch-seen.json` of the holder.

A new chat hears again about a switch that is not settled (`for_new_chat`).

The others keep no count. The hooks (`hook_line`) look at the count of the watch, so they are quiet
after its report. `flow recover` (`FlowSwitch`) reads the state of the switch itself.

Layer: above `acctswitch`, below `flowwatch`. `watch` is below `acctswitch`, so it cannot import
this module: `cli` gives `SessionSwitch` to `watch.cmd_next`.
"""
import os
from pathlib import Path

from . import account, acctswitch, chataccount, common, control, uncommitted
from .common import one_line
from .flows import lease_file, lease_time, story_label
from .wake import host_session_id

SEEN = 'switch-seen.json'  # {lines, chat, t}, in the folder of a holder with no flow


def switch_lines(folder):
    """The decisions of kind `switch` in the folder of a holder, oldest first."""
    return [line for line in common.read_jsonl(folder / 'decisions.jsonl')
            if line.get('kind') == 'switch' and line.get('switch')]


def unseen(lines, seen):
    """The switches that `lines` after the first `seen` ones are about, oldest first.

    Each one is {switch, first, t, old, new, stage, story, sessions}. `first`: no line of it was
    seen before. `sessions`: the newest outcome of each session in these lines.
    """
    known, found = {line['switch'] for line in lines[:seen]}, {}
    for line in lines[seen:]:
        outcomes = found.setdefault(line['switch'], {})
        if line.get('session'):
            outcomes[line['session']] = line
    out = []
    for switch, outcomes in found.items():
        head = next((x for x in lines if x['switch'] == switch and not x.get('session')), {})
        out.append({'switch': switch, 'first': switch not in known,
                    **{key: head.get(key) for key in ('t', 'old', 'new', 'stage', 'story')},
                    'sessions': [session_entry(line) for line in outcomes.values()]})
    return out


def session_entry(line):
    """The outcome line of one session, with its kind and its story."""
    meta = common.read_json(acctswitch.session_folder(line['session']) / 'session.json', {}) or {}
    return {**{key: line.get(key) for key in ('session', 'outcome', 'text', 'at', 'new_session')},
            'user_step': line.get('step'), 'kind': meta.get('kind'), 'step': meta.get('step')}


def for_new_chat(info, lines, seen):
    """How many lines count as seen for a new chat: while the newest switch is not settled, its
    lines come again."""
    latest = info.get('account_switch') or {}
    if not latest or latest.get('settled'):
        return seen
    return next((n for n, line in enumerate(lines[:seen]) if line['switch'] == latest.get('id')),
                seen)


def all_switches(holder):
    """Every switch of a holder with the newest outcome of each session, for the final report."""
    found = unseen(switch_lines(chataccount.folder_of(holder)), 0)
    return [{key: value for key, value in x.items() if key != 'first'} for x in found]


# --- the text

def head_line(x):
    """What changed, and where the work was. x: {old, new, stage, story}."""
    parts = [f"ACCOUNT CHANGED: {x['old'] or account.UNKNOWN} → {x['new'] or account.UNKNOWN}",
             x['stage'] and f"stage {x['stage']}", x['story'] and f"Story {x['story']}"]
    return ' · '.join(part for part in parts if part)


def block_lines(switches, flow=None, info=None):
    """The `ACCOUNT CHANGED` block of the switches of `unseen`. info: the story titles, as in
    flow.json."""
    lines = []
    for x in switches:
        lines.append(head_line(x))
        for entry in x['sessions']:
            lines += session_lines(entry, info)
    if lines and flow:
        lines.append(f'workers: run AP flow recover --flow {flow}')
    return lines


def session_lines(entry, info=None):
    """What happened to one session, and the step of the user."""
    name, outcome, text = entry['session'], entry['outcome'], entry['text'] or ''
    place = [' · '.join(x for x in (story_label(info, entry['step']), entry['kind']) if x),
             entry['at'] if entry['at'] != entry['kind'] else None]
    head = f'- {outcome.upper()}' + (f" ({', '.join(x for x in place if x)}): " if any(place)
                                     else ': ')
    step = [f'  {line}' for line in (entry['user_step'] or text).splitlines()]
    if outcome == acctswitch.BLOCKED:  # it runs on, so an AP resume is not the way
        return [f'{head}session {name} still runs on the old account. Do this step, then it moves:',
                *(line for line in step if line.strip() != uncommitted.RESUME_AGAIN)]
    if outcome == acctswitch.HELD:
        return [f'{head}session {name} is stopped. Do this step, then run AP resume {name}:', *step]
    if outcome == acctswitch.FAILED:
        return [f'{head}session {name} did not start again: {text} · run AP resume {name}']
    return [head + text]


def hook_line(name, found, command, mine=True, watched=False):
    """The line of a hook about a switch, with the action: the hook itself moves nothing.

    name: the flow or session. found: the result of `acctswitch.detect`. command: what the chat
    runs to move the work. mine: this chat is the owner. watched: that command runs now.
    """
    moves = ', '.join(move['session'] for move in found['moves'])
    head = ' · '.join([head_line({**found, **found['point']}), name,
                       *([f'to move: {moves}'] if moves else [])])
    if watched:
        return f'{head}. The watch that runs now moves the work and reports it: start no other one.'
    todo = (f'Start `{command}` in the background' if mine else
            f'This chat did not start it: offer the user to continue it here with `{command}`')
    return (f'{head}. {todo}: it moves the work to the account of this chat. Do not wait for the '
            'reset of the old account.')


# --- flow next

class LoginFile:
    """The `.claude.json` of this process: a new `/login` in the same folder changes it."""

    def __init__(self):
        self.path = account.account_file(account.folder(
            os.environ.get(account.ENV_NAMES[0]), account.HOME_FOLDERS[0]))
        self.stamp = self.look()

    def look(self):
        try:
            found = os.stat(self.path)
        except OSError:
            return None
        return found.st_mtime_ns, found.st_size

    def changed(self):
        """True when the file changed since the last call. It does not read the file."""
        before, self.stamp = self.stamp, self.look()
        return self.stamp != before


# --- next

class SessionSwitch:
    """The account switch in one `next` call of session `sdir`; worker: the label of a worker."""

    def __init__(self, sdir, worker=None):
        self.sdir, self.worker = Path(os.path.abspath(sdir)), (worker or '').strip()
        self.holder = chataccount.holder_of(self.sdir)
        self.moving = False  # at the last poll
        # the chat of a session with no flow hears about the switch here
        self.tells_chat = isinstance(self.holder, Path) and not self.worker
        self.lines, self.news = [], []

    def taken(self):
        """The watch has just made its chat the owner of the session, and still holds its lock: the
        chat of a session with no flow records its account now."""
        if self.tells_chat:
            chataccount.record_chat(self.holder, host_session_id())

    def poll(self):
        """One poll of the watch: a pass of the stored switch, when this call may run one.

        True: there is something to report now. False: a switch moves the session, so nothing of
        it is news yet. None: the watch decides.
        """
        if self.may_run():
            acctswitch.switch(self.holder)
        self.moving = acctswitch.in_move(self.holder, self.sdir.name)
        if self.moving:
            return False
        if self.tells_chat:
            self.lines = switch_lines(self.holder)
            record = common.read_json(self.holder / SEEN, {}) or {}
            seen, chat = record.get('lines') or 0, host_session_id()
            if chat and record.get('chat') != chat:
                seen = for_new_chat(chataccount.pending(self.holder), self.lines, seen)
            self.news = unseen(self.lines, seen)
        return True if self.news else None

    def may_run(self):
        """True when there is a switch, and the chat owns the holder or the worker has a claim. The
        pass takes the account from the holder, so an old process can run it too."""
        info = chataccount.pending(self.holder)
        if not info or os.environ.get('AUTOPILOT_SESSION'):  # a runner never stops itself
            return False
        claim = (info.get('workers') or {}).get(self.worker) or {}
        if claim.get('state') == 'active':
            return True
        return chataccount.owns(self.holder, info, host_session_id())

    def add_to(self, out):
        """Put what the switch did into the report `out` of the watch (`account_changed`)."""
        if self.moving:  # the watch ended at its timeout
            out.update(status='switching', heartbeat=True)
            return
        name, newer = self.sdir.name, control.switched_to(self.sdir)
        lines = block_lines(self.news)
        if newer:
            record = (common.read_json(newer / 'session.json', {}) or {}).get('account')
            worker = f' --worker {self.worker}' if self.worker else ''
            again = f'AP next {newer.name}{worker} --catch-up'
            lines = lines or [f'ACCOUNT CHANGED: session {name} continues as {newer.name} on '
                              f'{account.describe(record)}']
            lines.append(f'next: run {again}')
        elif not lines and out['status'] == 'lost':
            lines = self.no_new_session()
        if lines:
            out.update(heartbeat=False, account_changed={
                'lines': lines, **({'new_session': newer.name, 'next': again} if newer else {})})
        if self.news:
            common.write_json(self.holder / SEEN, {
                'lines': len(self.lines), 'chat': host_session_id(), 't': common.now()})

    def no_new_session(self):
        """Why the switch that stopped this lost session did not start it again."""
        latest = (chataccount.pending(self.holder) or {}).get('account_switch') or {}
        value = (latest.get('sessions') or {}).get(self.sdir.name) or {}
        if value.get('outcome') not in acctswitch.NO_RETRY:
            return []
        old, new = chataccount.profiles(latest)
        return [f'ACCOUNT CHANGED: {old} → {new}',
                *session_lines(session_entry({**value, 'session': self.sdir.name}))]


# --- the watchdog

def cmd_watchdog_move(args):
    """One pass of the switch that concerns a session. Hidden: the watchdog runs it as a child."""
    holder = chataccount.holder_of(common.session_dir(args.session))
    common.emit(acctswitch.switch(holder) or {'switch': None})


# --- flow recover

class FlowSwitch:
    """The account switch of a flow, from its flow.json `info`. It only reads. It has nothing for a
    flow with no switch, or for one that stops.

    moves: the sessions that the next pass moves, or that a pass moves now.
    blocked: {session: why it cannot move, then the step of the user}. It still can run.
    """

    def __init__(self, flow, info):
        self.flow, self.latest, self.moves, self.blocked = flow, {}, [], {}
        if not chataccount.has_switch(info) or acctswitch.stops(info):
            return
        self.latest, self.moves = info['account_switch'], acctswitch.open_moves(flow)
        for s in acctswitch.scan(flow, info).ready:
            if s.name in self.moves or self.outcome(s.name) in acctswitch.NO_RETRY:
                continue
            step = uncommitted.resume_lost(s.meta, s.kind)
            if step:
                self.blocked[s.name] = (
                    f'the account changed, but session {s.name} cannot move: ' + step.replace(
                        uncommitted.RESUME_AGAIN, 'Then run AP flow recover again.'))
            else:
                self.moves.append(s.name)

    def outcome(self, name):
        """The outcome of a session in the newest switch, or None."""
        return ((self.latest.get('sessions') or {}).get(name) or {}).get('outcome')

    def due(self, ops):
        """Why the chat must run a pass now, or None. ops: the open journals of the flow."""
        ops = [op for op in ops if op['kind'] == acctswitch.KIND]
        if not self.latest or not (ops or self.moves) or any(op.get('error') for op in ops) \
                or acctswitch.lock_held(acctswitch.ops_file(self.flow, '.lock')):
            return None
        old, new = chataccount.profiles(self.latest)
        what = f"move {', '.join(self.moves)}" if self.moves else 'finish the switch'
        return f'the account changed ({old} → {new}): {what}, then run AP flow recover again'

    def why_stopped(self, name):
        """Why a session that the switch stopped did not start again; None for another session."""
        outcome = self.outcome(name)
        if outcome not in acctswitch.NO_RETRY:
            return None
        why = f'the account changed, and session {name} did not start again'
        return f"{why}: {one_line(self.latest['sessions'][name].get('text'))}" \
            if outcome == acctswitch.FAILED else why

    def silent(self, claim):
        """True for a claim whose worker gave no sign of life since the switch and runs no command:
        its subagent can be gone with the old account."""
        lease = common.read_json(lease_file(self.flow, claim['worker']), {}) or {}
        runs = lease.get('holding') and common.pid_alive(lease.get('pid'))
        return not runs and lease_time(self.flow, claim) < (self.latest.get('switched_at') or 0)
