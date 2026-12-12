"""The items of `flow recover` that the chat does itself.

`recover.plan` gives each function the part of the chat: a `recover.Part` of the flow that
`by_chat` made, so the command of each item runs in the chat and needs no worker.

    switch_item     the account switch: a call of the chat moves the sessions that are left
    queue_item      the queue answers that a kill stopped
    wake_item       a `flow wake` that a kill stopped
    decision_items  each lost decision model (a session of kind decide): `AP resume <session>`.
                    A decision model that ended gets no item: the driver reads its result

Layer: below `recover`, which imports it; it never imports `recover`.
"""
from .sessions import session_lost


def items(data, chat):
    """The items of the chat, in this order: the switch, the queue, the wake-up, then the lost
    decision models."""
    found = [switch_item(data, chat), queue_item(data, chat), wake_item(data, chat),
             *decision_items(data, chat)]
    return [x for x in found if isinstance(x, dict)]


def queue_item(data, chat):
    """The item of the queue answers that a kill stopped: any call of the queue delivers them."""
    stopped = [op for op in data.ops if op['kind'] == 'answer' and not op['running']]
    if not stopped:
        return None
    bad = next((op for op in stopped if op.get('error')), None)
    if bad:
        return chat.finish(bad)
    return chat.item('finish-op', data.info.get('stage'), 'a kill stopped the answer of '
                     f"{', '.join(op['key'] for op in stopped)}", f'AP question list --flow {data.flow}')


def switch_item(data, chat):
    """The item of the account switch: a call of the chat moves the sessions that are left."""
    why = data.switch.due(data.ops)
    if not why:
        return None
    return chat.item('finish-op', data.info.get('stage'), why,
                     f'AP flow next --flow {data.flow} --timeout 0')


def wake_item(data, chat):
    """The item of a `flow wake` that a kill stopped: the chat runs the same command again."""
    op = next((op for op in data.ops if op['kind'] == 'wake' and not op['running']
               and not op.get('error')), None)
    if not op:
        return None
    return chat.item('finish-op', data.info.get('stage'), 'a kill stopped the record of a wake-up',
                     f"AP flow wake --flow {data.flow} --at {(op.get('params') or {}).get('at')}")


def decision_items(data, chat):
    """The item of each lost decision model (data.decisions): the chat resumes it once."""
    return [chat.item('resume', data.info.get('stage'),
                      f"decision model {s['session']} is lost (its supervisor is gone)",
                      f"AP resume {s['session']}", session=s['session'])
            for s in data.decisions if session_lost(s['st'])]
