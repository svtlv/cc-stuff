"""The end of a story and of the epic in the conductor (Story 12): the end rule and the end stages.

`conductstory` calls this module for each story that its run finished, and after each pass:

    visit of a story ──► end_stage: the story ended in flow.json? ──► stage `ended`
         │ no
         ▼
    owns: the stage is `ran`, `ci` or `merge`, or a question of this module waits ──► visit
         │ no
         ▼
    the stages of conductstory (worktree, plan, run)

    after the pass ──► all_ended ──► epic (the epic pull request) ──► finish: the record is `done`

Note: the first flow runs for each story, the second one once for each pass. `visit` and `epic`
have no work yet: a story in `ran` waits for its merge by hand.

Rules:
- A story of `flow.json` ended (`ended`) when it is `done`, `failed`, or `blocked` with no
  `conflicts`. A story that is `blocked` with `conflicts` (`conflicted`) waits for its
  `merge-conflict` decision: it keeps its stage, and the flow does not end.
- `AUTOPILOT_END_STAGES=off` (test only) switches the end stages off, so a story stays in `ran`.
  `enabled` honours it for a state root in a temp folder only, as `AUTOPILOT_WATCHDOG`: the
  variable in the environment of a user never stops a real flow at `ran`.

Layer: it imports `common`, `conductprompt`, `conductrec` and `watchdogjob`. Only `conductstory`
imports it.
"""
import os

from . import common, conductprompt, conductrec, watchdogjob

SWITCH = 'AUTOPILOT_END_STAGES'  # test only: `off` switches the end stages off
STAGES = ('ran', 'ci', 'merge')  # the stages of a story after its run
# the driver questions of the end stages (the field `why` of the question of a story)
WHYS = ('publish', 'merge', 'ci-other', 'ci-failed', 'merge-conflict')
STORIES_RAN = 'the stories ran'  # the note of the end rule

note = conductprompt.note


# the end rule --------------------------------------------------------------------------------

def conflicted(step):
    """True for a story of flow.json that a merge conflict blocked: its `merge-conflict` decision
    can still merge it."""
    return step.get('state') == 'blocked' and bool(step.get('conflicts'))


def ended(step):
    """True for a story of flow.json that needs no stage any more: done, failed, or blocked with
    no merge conflict."""
    return step.get('state') in ('done', 'failed', 'blocked') and not conflicted(step)


def all_ended(info):
    """True when every story of the flow ended in flow.json."""
    found = (info or {}).get('steps') or {}
    return bool(found) and all(ended(step) for step in found.values())


def end_stage(flow, sid, story, step):
    """True when the story ended in flow.json; its stage becomes `ended` (once, with a note)."""
    if not ended(step):
        return False
    if story['stage'] != 'ended':
        conductrec.update_story(flow, sid, stage='ended')
        note(flow, f"story {sid} is {step['state']}: the conductor ends its stages",
             'the state of the story in flow.json')
    return True


def finish(conductor, info):
    """The end rule: every story ended, so the record is `done` and the process ends. The stage
    of each story that ended after the read of the pass becomes `ended` first. The note comes
    next: a kill before the record write writes it no second time."""
    flow = conductor.flow
    stories = (conductrec.read(flow) or {}).get('stories') or {}
    for sid, step in sorted(((info or {}).get('steps') or {}).items()):
        if sid in stories:
            end_stage(flow, sid, conductrec.story({'stories': stories}, sid), step)
    if not conductprompt.logged(flow, kind='note', text=STORIES_RAN):
        note(flow, STORIES_RAN, 'every story is done, failed or blocked in flow.json')
    conductrec.update(flow, state='done', step='done')
    conductor.leases.end_all()
    conductor.leases.release()
    return conductor.result('done')


# the end stages ------------------------------------------------------------------------------

def enabled(root=None):
    """False only when the test-only switch is `off` and the state root lies in a temp folder."""
    return os.environ.get(SWITCH) != 'off' \
        or not watchdogjob.in_temp(root if root is not None else common.state_root())


def owns(story):
    """True when `visit` runs the story: it has a driver question of this module, or it has no
    question and its run is over. A question of another module stays with that module."""
    if not enabled():
        return False
    asked = story['ask']
    return asked.get('why') in WHYS if asked else story['stage'] in STAGES


def renewed(story):
    """The end-stage fields of a story that is queued again: no CI record, and a new cycle of each
    event. The old decision refs stay, so the new cycle never takes an old decision as its own."""
    fix = {event: {'refs': list(entry.get('refs') or ()), 'base': len(entry.get('refs') or ())}
           for event, entry in story['fix'].items()}
    return {'ci': None, 'fix': fix}


def visit(conductor, sid, step, story, rec, info):
    """One step of a story that `owns` names; None, or the result of the stop path. No end stage
    has work yet: the story waits for its merge."""
    return None


def epic(conductor, info):
    """The end of the epic when every story ended: True when the record can be `done`, else the
    result of the pass (None: a question waits). No epic step has work yet."""
    return True
