"""Which updates are routine, and how long `flow next` holds them.

A routine update (a task, a phase, a commit, a review round, a router note) needs nobody at once.
`flow next` holds it back until an important finding, or for HOLD_S, and then gives the held lines
together. The lines themselves are not stored: the session cursors stay where they are until the
lines are printed, so a kill loses none and the order stays.

A worker (`next --worker`) gets none of them, and no chat is woken for one of a flow session.
The start and the end of a decision model (`decision-start`, `decision-end`) are routine and have
no line: the driver reads the result of the model.
"""
import os

from .events import event_line

HOLD_S = float(os.environ.get('AUTOPILOT_HOLD_S', 1800))
ROUTINE = frozenset({
    'task-start', 'task-done', 'task-waiting', 'all-tasks-done', 'phase-start', 'commit',
    'plan-review', 'review-skip-queued', 'review-skipped', 'router-warning', 'router-fallback',
    'heartbeat', 'decision-start', 'decision-end'})


def routine(event):
    """True for a routine event; a plan review that warns is an important one."""
    kind = event.get('kind')
    return kind in ROUTINE and not (kind == 'plan-review' and event.get('warning'))


def holds(events):
    """True when events have a routine line for the chat."""
    return any(routine(e) and event_line(e) for e in events)
