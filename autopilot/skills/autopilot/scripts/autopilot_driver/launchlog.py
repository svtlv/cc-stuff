"""The decision log lines of a session launch (`sessions.launch_session`).

The new session folder gets one note for the account, one note for a plan with no review by another
model, each decision of the command (`new_command`, `resumed_command`, `resumematch` or
`decidelaunch`), and one decision for the files that a new worktree moved or kept.

Layer: below `sessions`.
"""
from pathlib import Path

from . import account
from .common import log_decision

NAMES_SHOWN = 8  # the file names that one line shows


def write(sdir, kind, cli, review_native, decisions, record, wt):
    """Write the launch lines into the decision log of sdir.

    cli: the runner path (None for a session that starts no runner); review_native: False for a
    runner with no plan review; decisions: (text, reason[, kind]) items; record: the account of
    the session; wt: the worktree record of the start ({} for none).
    """
    log_decision(sdir, kind='note', by='autopilot', text=f'account: {account.label(record)}',
                 reason='the supervisor and the runner run under this account')
    if kind == 'plan' and review_native is False:
        log_decision(sdir, kind='note', by='autopilot',
                     text='the runner has no plan review: the plan gets no review by another model',
                     reason=f'{Path(cli).name} is older than v1.7.0-windows.4; upgrade it with '
                            'autopilot-setup')
    for text, reason, *noted in decisions:
        log_decision(sdir, kind=noted[0] if noted else 'decision', by='autopilot', text=text,
                     reason=reason)
    if wt.get('moved'):
        more = len(wt['moved']) - NAMES_SHOWN
        names = ', '.join(wt['moved'][:NAMES_SHOWN]) + (f' (+{more} more)' if more > 0 else '')
        log_decision(sdir, kind='decision', by='autopilot',
                     text=f"moved {len(wt['moved'])} file(s) changed during the flow to "
                          f"{wt['path']}: {names}",
                     reason='the run works in a new worktree; the source checkout got these '
                            'files back as committed'
                            + (f"; restore problems: {'; '.join(wt['restore_problems'])}"
                               if wt.get('restore_problems') else ''))
    if wt.get('kept_here'):
        log_decision(sdir, kind='decision', by='autopilot',
                     text=f"copied but kept in the source checkout: "
                          f"{', '.join(wt['kept_here'][:NAMES_SHOWN])}",
                     reason='these files had changes before the flow started; only a copy moved')
