"""The `flow recover` command and its plain text (`recover_text`): a block of lines for each item
of `recover.plan`, which finds what to do.
"""
from .common import die, emit
from .flows import FlowError
from .recover import ORCHESTRATOR, plan

MAX_RESTARTS = 3  # then the chat asks the user before it starts one more worker


def recover_text(out):
    """The result as short plain text: a block of lines for each item."""
    head = f"flow {out['flow']} · {out['kind']} · stage {out['stage']}"
    if not out['items']:
        return '\n'.join([f"{head} · nothing to recover: {out['why']}", *out['notes']])
    lines = [f"{head} · {len(out['items'])} to recover"]
    for n, i in enumerate(out['items'], 1):
        lines.append(f"{n}. {i['action'].upper()} {i['story'] + ' ' if i['story'] else ''}"
                     f"({i['stage']}): {i['why']}")
        if i['action'] == 'blocked':
            lines += [f'   {line}' for line in i['user_step'].splitlines()]
            continue
        if i['worker'] == ORCHESTRATOR:
            lines.append(f"   run here: {i['command']}")
            continue
        if i['restarts'] >= MAX_RESTARTS:
            lines.append(f"   {i['restarts']} restarts: start no new worker, ask a recovery "
                         'question first')
        lines.append(f"   worker {i['worker']} was silent since the account change: send it this "
                     'brief, or start it again under this label:' if i['worker_silent']
                     else f"   worker {i['worker']} lives: send it this brief:"
                     if i['worker_lives'] else f"   start worker {i['worker']} with this brief:")
        lines += [f'     {line}' for line in i['brief']['text'].splitlines()]
    return '\n'.join(lines + out['notes'])


def cmd_flow_recover(args):
    """flow recover: one action for each lost worker, session and operation of a flow."""
    try:
        out = plan(args.flow)
    except FlowError as exc:
        die(str(exc))
    if args.json:
        emit(out)
        return
    print(recover_text(out))
