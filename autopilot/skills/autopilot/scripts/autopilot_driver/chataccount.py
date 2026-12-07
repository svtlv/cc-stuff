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
  `settled`) is the result of the switch, and each new switch starts with an empty one. It stays
  after the switch.

`observe` is the only writer of the first four keys and makes each `account_switch`, all in one
write under the lock of the holder. It writes only on a change, so a steady chat does no write.
The first observation records the account with no switch. An unknown login (`account_id`) is no
switch: it never replaces a known one of the same folder, and a login that becomes known is only
stored. The record of `session.json` is the account of the runner, so it is never read here.

Who is the chat: only the owner chat records. For a flow it is the owner of `flow.json`; for a
chain it is the owner of the newest session. A process with no chat id, a runner process
(`AUTOPILOT_SESSION` is set) and any other chat record nothing. These places observe:

- `flow start`, when it has a chat id.
- `flow next` (`flowwatch.flow_next`): that chat becomes the owner first, so the account of a new
  chat is recorded here.
- The hooks `session-start` and `prompt` (`hooks.cmd_hook`; `prompt` is the user-prompt-submit
  event of the host), for each flow and chain that the chat owns. The hook never writes on `stop`.

The new-chat rule: after a profile switch the new chat has a new id and is not the owner, so its
hooks record nothing. Until its `flow next`, `chat_account` is the account of the old chat, and a
`chat_account_owner` that differs from the chat id means "the stored account is stale".

Layer: this module imports `account`, `common` and `flows`. `flowcmd`, `flowwatch` and `hooks`
import it.
"""
import contextlib
import os
from pathlib import Path
import secrets
import time

from . import account, common
from .flows import FlowError, edit_flow, load_flow

RECENT_FLOWS = 20  # the hooks look at the newest flows only: they run on every prompt
RECENT_SESSIONS = 40  # and at the newest sessions
CHAT_ACCOUNT = 'chat-account.json'  # the file of a chain, in the folder of its first session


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


def owner_of(holder, info):
    """The id of the chat that owns a holder: the owner of the flow, or of the newest session of
    the chain that starts at the folder `holder`."""
    if not isinstance(holder, Path):
        return info.get('owner')
    resumes = {}  # session id: the sessions that resumed it
    for path in holder.parent.glob('*/session.json'):
        meta = common.read_json(path)
        if isinstance(meta, dict) and meta.get('restore_from'):
            resumes.setdefault(meta['restore_from'], []).append((path.parent.name, meta))
    newest, todo = None, [(holder.name, common.read_json(holder / 'session.json', {}) or {})]
    while todo:  # one session can be resumed more than once: every branch counts
        name, meta = todo.pop()
        if newest is None or (meta.get('created') or 0, name) > newest[0]:
            newest = ((meta.get('created') or 0, name), meta)
        todo += resumes.pop(name, ())
    return newest[1].get('owner')


def observe(holder, current, chat):
    """Record that `chat` runs under the account `current` now; True when that changes the holder.

    A chat that is not the owner changes nothing. A holder that does not exist, or a file that
    cannot be written, raises nothing: the record is never a reason to stop a command.
    """
    if not chat or os.environ.get('AUTOPILOT_SESSION') or account.fields_of(current) is None:
        return False
    try:
        info = load_holder(holder)
        # no needless scan and no needless write: the hooks call this on every prompt
        if info is None or not note_account(dict(info), current, chat) or \
                owner_of(holder, info) != chat:
            return False
        with edit_holder(holder) as fresh:
            if owner_of(holder, fresh) != chat:
                raise FlowError('another chat is in charge now')  # no write
            if new_login(fresh, current):
                # before the switch is stored: after a kill the next observation writes both
                with contextlib.suppress(OSError):
                    account.record_login(current, common.now())
            return note_account(fresh, current, chat)
    except (FlowError, OSError):
        return False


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


def record_chat(holder, chat):
    """`observe` with the account of this process."""
    return observe(holder, account.current(), chat)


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
