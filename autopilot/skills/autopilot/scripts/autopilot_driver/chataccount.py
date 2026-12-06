"""The account of the chat that watches a flow: `chat_account` in flow.json.

Story 6 must tell a limit of the runner account from the quota of the chat account. So a flow
keeps the account record (`account.current()`: the two config folders and the Orca profile id,
never a token) of the chat that watches it, in three keys of flow.json:

- `chat_account`: the record of the chat.
- `chat_account_owner`: the id of the chat that the record belongs to.
- `chat_account_at`: the time of the last change of the record.

Two places write them, both through `record_chat`, and only when the record or the owner
changes (a steady chat does no write):

- `flow next` (`flowwatch.flow_next`) records the chat that watches. That chat is in charge, so
  its account is the chat account.
- The hooks `session-start` and `prompt` (`hooks.cmd_hook`; `prompt` is the user-prompt-submit
  event of the host) record the chat for each
  flow that it owns (`flows_of_chat`), so a profile switch inside the chat shows up. The hook
  never writes on `stop`.

The new-chat rule: the hook writes only for the owner chat. After a profile switch the new chat
has a new id and is not the owner, so its hooks record nothing. Only `flow next` records the
account of a new chat, because it makes that chat the owner. Until then `chat_account` is the
account of the old chat. Story 6 must not trust it for a new chat: it compares
`account.current()` of the running chat with `chat_account` only when `chat_account_owner`
equals the chat id, and it treats a different `chat_account_owner` as "the stored account is
stale".

Layer: this module imports `account`, `common` and `flows`. `flowwatch` and `hooks` import it.
"""
import os

from . import account, common
from .flows import FlowError, edit_flow, load_flow

RECENT_FLOWS = 20  # the hooks look at the newest flows only: they run on every prompt


def record_chat(flow, chat):
    """Write the account of `chat` into flow.json of `flow` when it differs from the stored one.

    True when the file was changed. A flow that does not exist, or a file that cannot be written,
    changes nothing and raises nothing: the record is advice, never a reason to stop a command.
    """
    if not chat:
        return False  # an unknown chat owns nothing: an ownerless record would match any other
    try:
        info = load_flow(flow)
        if info is None:
            return False
        record = account.current()
        if account.same(info.get('chat_account'), record) and \
                info.get('chat_account_owner') == chat:
            return False  # no needless write: the hooks call this on every prompt
        with edit_flow(flow) as fresh:
            fresh['chat_account'] = record
            fresh['chat_account_owner'] = chat
            fresh['chat_account_at'] = common.now()
        return True
    except (FlowError, OSError):
        return False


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
