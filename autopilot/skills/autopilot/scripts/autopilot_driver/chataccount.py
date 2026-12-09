"""The account of the chat, and the pending account switch.

The user can change the account of the chat at any stage. So autopilot keeps the account record
(`account.current()`, never a token) that the chat runs under, and what the chat left.

The holder keeps this data. It is a flow (a flow id: the keys are in `flow.json`) or, for a session
with no flow, the folder of the first session of its resume chain (a `Path`: the keys are in
`chat-account.json`). `holder_of` gives the holder of a session. So each session of one chain has
the same holder, and a resume loses nothing.

- `chat_account`: the record of the chat. `chat_account_owner`: the id of that chat.
  `chat_account_at`: the time of the last change of the two.
- `chat_account_since`: `{claude, codex}`, the time when the chat came to the folder of that part.
  The first record has none, and a new login in the same folder changes none.
- `account_switch`: `{id, switched_at, to, from, sessions}`. `to` is the newest account of the
  chat. `from` collects each value that the chat left, as `{part, value, since, until}`: `value`
  holds the fields of the part (`account.PARTS`), `since` is the time when the chat came to its
  folder (None: from the start) and `until` the time when the chat left the value. `sessions` (and
  `settled`) is the result of the switch (`acctswitch` writes it), and each new switch starts with
  an empty one. It stays after the switch.

`observe` is the only writer of the first four keys and makes each `account_switch`, all in one
write under the lock of the holder. It writes only on a change, so a steady chat does no write.
The first observation records the account with no switch. An unknown login (`account_id`) is no
switch: it never replaces a known one of the same folder, and a login that becomes known is only
stored. The record of `session.json` is the account of the runner, so it is never read here.
Each switch gives one decision of kind `switch` in the log of the holder (`log_change`).

Who is the chat: only the owner chat records. For a flow it is the owner of `flow.json`; for a
chain it is the owner of the newest session. A host that gives no chat id is the chat of a holder
with no owner, and of no other one. A runner process (`AUTOPILOT_SESSION` is set) and any other
chat record nothing. These places observe:

- `flow start`, when it has a chat id.
- `flow next` (`flowwatch.flow_next`): that chat becomes the owner first, so the account of a new
  chat is recorded here. While it waits, it records only a new login in the same folders.
- `next` of a session with no flow, without `--worker` (`switchreport.SessionSwitch`): that chat
  becomes the owner first too.
- The hooks `session-start` and `prompt` (`hooks.cmd_hook`; `prompt` is the user-prompt-submit
  event of the host), for each flow and chain that the chat owns. The hook never writes on `stop`.

The new-chat rule: after a profile switch the new chat has a new id and is not the owner, so its
hooks record nothing. Until its `flow next`, `chat_account` is the account of the old chat, and a
`chat_account_owner` that differs from the chat id means "the stored account is stale".

Which parts of a session follow the chat (`following`): the one rule for the switch, which moves a
session, and for `resume`, which starts one again (`resume_account`). A part that does not follow
is a separate runner account and stays. A session that a switch started has the list of its parts
in `session.json` (`follows_chat`, from `follow_list`). So has a session that a chat resumes on
another account before the first switch is stored (`early_follows`).

Layer: this module imports `account`, `common` and `flows`. `acctswitch`, `control`, `flowcmd`,
`flowwatch`, `hooks`, `report`, `switchreport`, `wakeplan` and `watchdog` import it.
"""
import contextlib
import os
from pathlib import Path
import secrets
import time

from . import account, common
from .flows import ACTIVE_STATES, FlowError, edit_flow, load_flow

RECENT_FLOWS = 20  # the hooks look at the newest flows only: they run on every prompt
RECENT_SESSIONS = 40  # and at the newest sessions
CHAT_ACCOUNT = 'chat-account.json'  # the file of a chain, in the folder of its first session
# the move of one session, in its folder: {switch: the id, parts, target: the account record}
SWITCH_FILE = 'switch.json'
# held while a switch moves one session, in its folder: from the store of the move to the end of
# the resume. A stop of the session waits for it
MOVE_LOCK = 'move.lock'
LOG_WAIT_S = 5  # the longest wait for the lock of the switch lines
# a session that starts on a left account up to this long after the chat left it still follows:
# an old process launched it
LATE_LAUNCH_S = 120


def holder_of(sdir):
    """The holder of session folder `sdir`: its flow id, or the folder of the first session of its
    resume chain (`restore_from`) when no flow.json is there."""
    sdir = Path(os.path.abspath(sdir))
    meta = common.read_json(sdir / 'session.json', {}) or {}
    if load_flow(meta.get('flow')) is not None:
        return meta['flow']
    seen = set()
    while meta.get('restore_from') and sdir not in seen:
        seen.add(sdir)
        older = common.read_json(sdir.parent / meta['restore_from'] / 'session.json')
        if not isinstance(older, dict):
            break  # that session is gone: the chain starts here
        sdir, meta = sdir.parent / meta['restore_from'], older
    return sdir


def folder_of(holder):
    """The folder of a holder: its decision log and its ops/ folder are there."""
    return holder if isinstance(holder, Path) else common.flow_dir(holder)


def load_holder(holder):
    """The data of a holder: flow.json, or chat-account.json (empty before the first write). None
    when there is no such flow or session."""
    if not isinstance(holder, Path):
        return load_flow(holder)
    if not (holder / 'session.json').is_file():
        return None
    info = common.read_json(holder / CHAT_ACCOUNT)
    return info if isinstance(info, dict) else {}


@contextlib.contextmanager
def edit_holder(holder):
    """The data of a holder for a change under its lock; written when the block has no error."""
    if not isinstance(holder, Path):
        with edit_flow(holder) as info:
            yield info
        return
    if load_holder(holder) is None:  # no lock file in the folder of an unknown session
        raise FlowError(f'unknown session: {holder.name}')
    with common.file_lock(holder / 'chat-account.lock'):
        info = load_holder(holder) or {}
        yield info
        common.write_json(holder / CHAT_ACCOUNT, info)


def chain(sdir):
    """The resume chain that starts at session folder `sdir`, as (folder, session.json), oldest
    first. One session can be resumed more than once: every branch counts."""
    sdir = Path(os.path.abspath(sdir))
    resumes = {}  # session id: the sessions that resumed it
    for path in sdir.parent.glob('*/session.json'):
        meta = common.read_json(path)
        if isinstance(meta, dict) and meta.get('restore_from'):
            resumes.setdefault(meta['restore_from'], []).append((path.parent, meta))
    found, todo = [], [(sdir, common.read_json(sdir / 'session.json', {}) or {})]
    while todo:
        found.append(todo.pop())
        todo += resumes.pop(found[-1][0].name, ())
    return sorted(found, key=by_age)


def by_age(entry):
    """The sort key of (folder, session.json): the oldest session first."""
    return entry[1].get('created') or 0, entry[0].name


def owner_of(holder, info):
    """The id of the chat that owns a holder: the owner of the flow, or of the newest session of
    the chain that starts at the folder `holder`."""
    if not isinstance(holder, Path):
        return info.get('owner')
    return chain(holder)[-1][1].get('owner')


def owns(holder, info, chat):
    """True when `chat` owns the holder. A host with no chat id (None) owns one with no owner."""
    return (owner_of(holder, info) or None) == (chat or None)


def observe(holder, current, chat, login_only=False):
    """Record that `chat` runs under the account `current` now; True when that changes the holder.

    A chat that is not the owner changes nothing. A holder that does not exist, or a file that
    cannot be written, raises nothing: the record is never a reason to stop a command.
    login_only: record a new login in the folders of the stored account, and no other folder. A
    process that waits long has the folders of its start, and the chat can have newer ones.
    """
    chat = chat or None
    if os.environ.get('AUTOPILOT_SESSION') or account.fields_of(current) is None:
        return False
    try:
        info = load_holder(holder)
        # no needless scan and no needless write: the hooks call this on every prompt
        if info is None or not note_account(dict(info), current, chat) or \
                not may_record(holder, info, current, chat, login_only):
            return False
        with edit_holder(holder) as fresh:
            if not may_record(holder, fresh, current, chat, login_only):
                raise FlowError('another chat or account is in charge now')  # no write
            if new_login(fresh, current):
                # before the switch is stored: after a kill the next observation writes both
                with contextlib.suppress(OSError):
                    account.record_login(current, common.now())
            before = fresh.get('account_switch')
            changed = note_account(fresh, current, chat)
    except (FlowError, OSError):
        return False
    if fresh.get('account_switch') != before:
        with contextlib.suppress(OSError):  # the next pass of the switch adds a line that is lost
            log_change(holder)
    return changed


def may_record(holder, info, current, chat, login_only):
    """True when `chat` owns the holder and, for login_only, has the folders of its account."""
    if login_only and account.fields_of(info.get('chat_account')) != account.fields_of(current):
        return False
    return owns(holder, info, chat)


def note_account(info, current, chat):
    """Put the account `current` of `chat` into the data of a holder, with the switch that it
    makes; False when nothing changes. It replaces values of `info` and never changes one."""
    old, record, now = info.get('chat_account'), dict(current), common.now()
    if account.fields_of(old) is not None and account.id_of(record) == account.UNKNOWN \
            and old['claude_config_dir'] == record['claude_config_dir']:
        record['account_id'] = account.id_of(old)  # a login that cannot be read is no new login
    if record == old and info.get('chat_account_owner') == chat:
        return False
    parts, switch = account.switched(old, record), info.get('account_switch') or {}
    if parts:
        since = dict(info.get('chat_account_since') or {})
        left = [{'part': part, 'value': account.part_of(old, part), 'since': since.get(part),
                 'until': now} for part in parts]
        info['account_switch'] = {
            'id': f"switch-{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}",
            'switched_at': now, 'to': record, 'from': [*(switch.get('from') or []), *left],
            'sessions': {}}
        for part in parts:
            folder = account.PARTS[part][0]
            if old[folder] != record[folder]:
                since[part] = now
        if since:
            info['chat_account_since'] = since
    elif switch:  # the same account, with a login that is known only now
        info['account_switch'] = dict(switch, to=record)
    info.update(chat_account=record, chat_account_owner=chat, chat_account_at=now)
    return True


def new_login(info, current):
    """True when the Claude folder of `current` had another login when the chat used it before."""
    left = [x.get('value') for x in (info.get('account_switch') or {}).get('from') or []
            if x.get('part') == 'claude']
    return any(isinstance(old, dict) and account.other_login(old, current)
               and old.get('claude_config_dir') == current['claude_config_dir']
               for old in [info.get('chat_account'), *left])


def has_switch(info):
    """True when the data of a holder has a usable account switch."""
    switch = (info or {}).get('account_switch')
    return isinstance(switch, dict) and account.fields_of(switch.get('to')) is not None


def pending(holder):
    """The data of a holder that has an account switch, else {}."""
    info = load_holder(holder)
    return info if has_switch(info) else {}


def switch_data(sdir):
    """The data of the holder of session folder `sdir` when it has an account switch, else {}."""
    return pending(holder_of(sdir))


def profiles(switch):
    """(old, new): the two accounts of a switch, each one as a short text."""
    old = dict(switch['to'])
    for left in switch.get('from') or []:
        if left.get('until') == switch.get('switched_at') and isinstance(left.get('value'), dict):
            old.update(left['value'])
    return account.describe(old), account.describe(switch['to'])


def point_of(holder, info):
    """{stage, story}: where the work of a holder is. `story`: the ids of the active stories."""
    if isinstance(holder, Path):
        return {'stage': chain(holder)[-1][1].get('kind'), 'story': None}
    active = [sid for sid, step in (info.get('steps') or {}).items()
              if (step or {}).get('state') in ACTIVE_STATES]
    return {'stage': info.get('stage'), 'story': ', '.join(active) or None}


def log_change(holder):
    """One decision for the newest switch of a holder: the two accounts, the stage, the story."""
    info = pending(holder)
    if info:
        switch = info['account_switch']
        old, new = profiles(switch)
        log_switch(holder, switch['id'], text=f'ACCOUNT CHANGED: {old} → {new}',
                   reason='the account of the chat changed', old=old, new=new,
                   switched_at=switch.get('switched_at'), **point_of(holder, info))


def log_switch(holder, switch, session=None, **entry):
    """Append a decision of kind `switch` to the log of a holder: about the switch `switch`
    itself, or about one `session` of it. A line about a session that says the same as its last
    one (outcome, new session and text), or a second line about the switch, is left out. So a
    repeated call after a kill, or of two processes, logs once."""
    folder = folder_of(holder)
    same = ('outcome', 'new_session', 'text') if session else ()

    def logged():
        lines = [d for d in common.read_jsonl(folder / 'decisions.jsonl')
                 if (d.get('kind'), d.get('switch'), d.get('session')) == ('switch', switch, session)]
        return bool(lines) and all(lines[-1].get(key) == entry.get(key) for key in same)
    if logged():  # no lock file at each poll
        return
    with common.file_lock(folder / 'switch-log.lock', wait=LOG_WAIT_S):
        if not logged():
            common.log_decision(folder, kind='switch', by='autopilot', switch=switch,
                                **({'session': session} if session else {}), **entry)


def holds(record, part, value):
    """True when the part of a good account record has `value`: the same folder and no other
    login."""
    folder = account.PARTS[part][0]
    return isinstance(value, dict) and value.get(folder) == record[folder] \
        and not account.other_login(record, value)


def following(meta, info):
    """The parts of a session (its session.json) that follow the chat; `info` has a switch.

    - A session that a switch started: the parts of its `follows_chat`.
    - Else a part with a value that the chat left, or has now, when the session started while the
      chat was there: not before `since` (None: from the start) and not more than `LATE_LAUNCH_S`
      after `until`. Else another process chose that account: a separate runner account.
    - A new login in the same folder: that folder has no other login any more, so a session with
      the old one follows, whenever it started.
    """
    record, switch = meta.get('account'), info['account_switch']
    if account.fields_of(record) is None:
        return []
    to, since = switch['to'], info.get('chat_account_since') or {}
    values = [*(switch.get('from') or []),
              *({'part': part, 'value': account.part_of(to, part), 'since': since.get(part)}
                for part in account.PARTS)]
    listed, created, out = meta.get('follows_chat'), meta.get('created') or 0, []
    for part in account.PARTS:
        mine = [x for x in values if x.get('part') == part and holds(record, part, x.get('value'))]
        if isinstance(listed, list):
            follows = part in listed
        else:
            follows = any((x.get('since') is None or created >= x['since'])
                          and (x.get('until') is None or created <= x['until'] + LATE_LAUNCH_S)
                          for x in mine)
        login = part == 'claude' and bool(mine) and account.other_login(record, to) \
            and record['claude_config_dir'] == to['claude_config_dir']
        if follows or login:
            out.append(part)
    return out


def resume_account(sdir, meta, info):
    """The account record that session `sdir` starts again under, from the switch in `info`
    (`switch_data`); None with no switch.

    The target of its half-done move when that is of the newest switch, else its own account with
    the newest one of the chat for each part that follows the chat.
    """
    if not info:
        return None
    switch, move = info['account_switch'], common.read_json(Path(sdir) / SWITCH_FILE)
    if isinstance(move, dict) and move.get('switch') == switch.get('id') \
            and account.fields_of(move.get('target')) is not None:
        return move['target']
    return account.moved(meta.get('account'), switch['to'], following(meta, info))


def early_follows(sdir, meta, target, chat):
    """`follows_chat` of the session that `chat` resumes on the account `target` before the first
    switch of the holder is stored; None when the session needs no list.

    The chat can be on a new account while the holder still has the one that it left. The later
    observation sets `since` after the start of the new session, so with no list no further switch
    would move it. A command with no chat id chooses a separate runner account.
    """
    if not chat or os.environ.get('AUTOPILOT_SESSION'):
        return None
    info = load_holder(holder_of(sdir)) or {}
    known = info.get('chat_account')
    changed = account.switched(known, target)
    if has_switch(info) or not changed:
        return None
    followed = following(meta, {'account_switch': {'to': known}})
    if not set(followed) & set(changed):
        return None
    return [part for part in account.PARTS if part in followed or part not in changed]


def moved_parts(meta, target):
    """The parts that change when a session goes to the account `target`. A session with no
    record (an old one) takes the whole target."""
    if account.fields_of(meta.get('account')) is None:
        return list(account.PARTS)
    return account.switched(meta['account'], target)


def follow_list(meta, target, info, used):
    """`follows_chat` of the session that a switch starts for a session, on the account `target`.

    The parts of the source, the moved parts, and each other part that it uses (`used`) and that
    followed the chat, also one that this switch did not change.
    """
    parts = {*(meta.get('follows_chat') or ()), *moved_parts(meta, target),
             *(part for part in following(meta, info) if part in used)}
    return [part for part in account.PARTS if part in parts]


def record_chat(holder, chat, login_only=False):
    """`observe` with the account of this process."""
    return observe(holder, account.current(), chat, login_only)


def flows_of_chat(chat):
    """The ids of the flows that `chat` owns, among the newest `RECENT_FLOWS` flow folders.

    A light scan for the hooks: it lists the folders of `<state>/flows` with `os.scandir`, takes
    the newest by modification time and reads one small flow.json each. It builds no session
    index, no activity and no queue summary (that is `flow_list`). `flows_needing_attention`
    cannot do this job: it returns only flows that no chat watches. An empty `chat` or a missing
    folder gives an empty list.
    """
    if not chat:
        return []
    found = []
    try:
        with os.scandir(common.state_root() / 'flows') as entries:
            for entry in entries:
                try:
                    if entry.is_dir():
                        found.append((entry.stat().st_mtime, entry.name))
                except OSError:
                    continue
    except OSError:
        return []
    found.sort(reverse=True)
    out = []
    for _mtime, name in found[:RECENT_FLOWS]:
        info = load_flow(name)
        if info is not None and info.get('owner') == chat:
            out.append(name)
    return out


def chains_of_chat(chat):
    """The holders of the sessions with no flow that `chat` owns and that a switch can concern,
    among the newest `RECENT_SESSIONS` session folders. A light scan for the hooks.

    A session that ended does not move, so it is left out; one that failed on a long limit stays
    in: the user can resume it on the new account. `observe` checks the owner of the whole chain.
    """
    if not chat:
        return []
    try:
        names = sorted(os.listdir(common.state_root() / 'sessions'), reverse=True)
    except OSError:
        return []
    out = []
    for name in names[:RECENT_SESSIONS]:
        sdir = common.state_root() / 'sessions' / name
        if (common.read_json(sdir / 'session.json', {}) or {}).get('owner') != chat:
            continue
        st = common.read_json(sdir / 'state.json', {}) or {}
        if st.get('status') in ('done', 'stopped') or st.get('status') == 'failed' \
                and (st.get('limit') or {}).get('handled_by') != 'agent':
            continue
        holder = holder_of(sdir)
        if isinstance(holder, Path) and holder not in out:
            out.append(holder)
    return out
