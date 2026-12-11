"""The brief that routes the start of a decision model (Story 9, open questions 11 and 12).

`compose` builds the text that agrouter reads to pick the model and the effort of one start. It
is made of the real work of the event, in the same blocks for every event:

    Event               kind, decision, flow
    Ids                 the subject of the event
    Event text          the text of the caller, in one line, cut to EVENT_CHARS
    Story section       the story text of the epic (`design.step_brief`), cut to STORY_CHARS;
                        the flow task for an event with no story, and for the virtual story of a
                        SIMPLE flow (`simplestory`) the flow task and the title of its plan
    Stage               the stage and step of the conductor, and the stage of the story
    Done                the state of each story, and the done and open tasks of its plan
    Changes asked ...   the change requests of the user (`changes.block`), newest first, at most
                        CHANGES_CHARS

The whole text has at most TOTAL_CHARS characters. It holds no time and no random value: the same
state gives the same text and the same sha, so a retry that finds the same brief can reuse a route
(`decideroute`). A secret in the event text or in the brief raises `BriefError('secret')`: the
caller routes nothing and stores nothing.

This module reads only. The caller writes the brief file. It reads the epic through
`flows.step_description` and `design.step_brief`, and the saved copy of the accepted epic
(`designstart.ACCEPTED`) when the file is gone; it writes no second reader and no second cut.
"""
import hashlib
import stat
from pathlib import Path

from . import (
    changes, common, conductrec, decidejob, design, designstart, flows, plancheck, simplestory)

TOTAL_CHARS = 8000   # the whole brief
EVENT_CHARS = 2000   # the event text
STORY_CHARS = 3000   # the story section, or the flow task
CHANGES_CHARS = 1500  # the block of the change requests
DONE_CHARS = 600     # the line of what is done
TITLE_CHARS = 200    # the plan title of a SIMPLE flow, a part of STORY_CHARS
ID_CHARS = 80        # one id of the subject
PLAN_BYTES = 1 << 20  # the part of a plan file that the count of its tasks reads
NO_TEXT = 'story text not available'
HEADER = 'Decision start brief'


class BriefError(ValueError):
    """A brief that is not built. `fail` is the fixed class of the route: `secret`."""

    def __init__(self, fail):
        super().__init__(fail)
        self.fail = fail


def line(text, limit):
    """text in one line, cut to limit characters."""
    return changes.cut(common.one_line(text), limit)


def ids_text(subject):
    """The ids of the subject, sorted by key: `pr=12; session=s1; story=3`."""
    return '; '.join(f'{key}={line(value, ID_CHARS)}'
                     for key, value in sorted((subject or {}).items())) or 'none'


def worktree_of(info, sid):
    """The worktree of the story (`simplestory.worktree_of`), when it is a folder, else None."""
    found = simplestory.worktree_of(info, sid) if sid else None
    return found if found and Path(found).is_dir() else None


def story_raw(flow, info, sid):
    """The story section as written: the epic file, else the copy of the accepted epic that the
    flow saved. A flow event with no story gets the flow task, and the virtual story the flow task
    with the title of its plan. None when there is no text."""
    if not sid:
        return info.get('task')
    if simplestory.is_virtual(info, sid):
        return task_and_title(info)
    try:
        return flows.step_description(flow, sid, worktree_of(info, sid) or info.get('repo'))[0]
    except flows.FlowError:  # a gone file, or an epic that has no such story
        return saved_story(flow, info, sid)


def story_lines(flow, info, sid):
    """The story section of an epic with its source lines (for the secret check), else the text
    of `story_raw`. The one-line brief of `story_raw` joins the lines, so a line that sets a key
    would no longer start a line."""
    if not sid:
        return info.get('task')
    if simplestory.is_virtual(info, sid):  # each one starts its own line
        return '\n'.join(filter(None, (info.get('task'), plan_title(info))))
    texts = []
    try:
        texts.append(flows.step_text(flow, sid, worktree_of(info, sid) or info.get('repo'))[0])
    except (flows.FlowError, OSError):
        pass
    saved = common.flow_dir(flow) / designstart.ACCEPTED
    try:  # also the saved copy: a story may read from it when the file changes or is gone
        texts.append(saved.read_text(encoding='utf-8', errors='replace'))
    except OSError:
        pass
    raws = [design.step_raw(text, sid) for text in texts]
    return '\n'.join(raw for raw in raws if raw) or story_raw(flow, info, sid)


def task_and_title(info):
    """The flow task of a SIMPLE flow, and the title of its plan: a long task is cut first."""
    title = line(plan_title(info), TITLE_CHARS)
    end = f' (plan: {title})' if title else ''
    return line(info.get('task'), STORY_CHARS - len(end)) + end


def plan_title(info):
    """The title of the plan of a SIMPLE flow: from the plan file, else from the story record; None
    when no plan is there yet."""
    found = simplestory.plan_path(info)
    parsed = read_plan(found.parent, found.name) if found else None
    return parsed and parsed[1] or simplestory.saved_story(info).get('title')


def saved_story(flow, info, sid):
    """The story text of the saved copy of the accepted epic, or None."""
    path = (info.get('design') or {}).get('path')
    saved = common.flow_dir(flow) / designstart.ACCEPTED
    if not path or not saved.is_file():
        return None
    try:
        return design.step_brief(saved.read_text(encoding='utf-8', errors='replace'), sid, path)
    except OSError:
        return None


def stage_text(info, record, sid):
    """The stage and the step of the conductor, and the stage of the story. A flow with no
    conductor record has the stage of its flow.json."""
    stage = (record or {}).get('stage') or info.get('stage') or 'unknown'
    step = (record or {}).get('step')
    text = f'flow stage {stage}' + (f', step {step}' if step else '')
    if sid and sid in ((record or {}).get('stories') or {}):
        text += f", story {sid} stage {conductrec.story(record, sid)['stage']}"
    return text


def read_plan(worktree, rel):
    """What `plancheck.parse_plan` finds in the plan file `rel` of the worktree, or None when there
    is no plan inside the worktree (a link out of it never counts)."""
    if not worktree or not rel or not isinstance(rel, str):
        return None
    try:
        base = Path(worktree).resolve()
        full = (base / rel).resolve(strict=True)
        full.relative_to(base)
        if not stat.S_ISREG(full.stat().st_mode):
            return None
        with open(full, 'rb') as handle:
            raw = handle.read(PLAN_BYTES)
    except (OSError, ValueError, RuntimeError):  # RuntimeError: a link loop (Python 3.9 to 3.12)
        return None
    return plancheck.parse_plan(raw.decode('utf-8', errors='replace'))


def plan_tasks(worktree, rel):
    """(done, open) tasks of the plan file `rel` of the worktree, or None with no plan there
    (`read_plan`). A task is done when each box is ticked."""
    parsed = read_plan(worktree, rel)
    if parsed is None:
        return None
    done = sum(1 for task in parsed[0] if task['boxes'] and task['done'] == task['boxes'])
    return done, len(parsed[0]) - done


def story_tasks(info, record, sid):
    """`plan_tasks` of the plan of story sid: the plan file of its story record in its worktree, or
    for the virtual story the file where it is now (`simplestory.plan_path`)."""
    if simplestory.is_virtual(info, sid):
        found = simplestory.plan_path(info)
        return plan_tasks(found.parent, found.name) if found else None
    return plan_tasks(worktree_of(info, sid), conductrec.story(record, sid)['plan_file']) \
        if sid and record else None


def done_text(info, record, sid):
    """What is done: the state of each story, and the tasks of the plan of the event story."""
    steps = {sid: simplestory.step_of(info, sid)} if simplestory.is_virtual(info, sid) \
        else info.get('steps') or {}
    text = ', '.join(f"{key} {common.one_line((step or {}).get('state')) or 'unknown'}"
                     for key, step in steps.items())
    text = f'stories {text}' if text else 'no stories'
    counted = story_tasks(info, record, sid)
    if counted:
        done, left = counted
        text += f'; plan of story {sid}: {done} of {done + left} tasks done, {left} open'
    return line(text, DONE_CHARS)


def wanted(flow, sid):
    """The change requests for the brief: of the story and of the flow for a story event, of the
    flow only for a flow event. A refused change is left out, the newest comes first."""
    out = []
    for found in reversed(changes.views(flow)):
        mine = (found['stories'].get(sid) or {}).get('state') if sid else None
        if found['state'] == 'refused' or mine == 'refused':
            continue
        if found['target'] == 'flow' or (sid and sid in found['stories']):
            out.append(found)
    return out


def changes_text(flow, sid):
    return changes.block(wanted(flow, sid), CHANGES_CHARS) or f'{changes.BLOCK}: none'


def compose(rec, info, event_text):
    """(text, sha) of the brief of the decision `rec` of the flow `info` for the event text.

    BriefError('secret') when the event text or the brief holds a secret: nothing is stored.
    """
    flow, sid = rec['flow'], rec.get('story')
    record = conductrec.read(flow)
    known = sorted(set(decidejob.known_secrets(rec.get('folder')))
                   | set(decidejob.known_secrets(info.get('repo'))))
    story = story_raw(flow, info, sid)
    label = 'Story section' if sid and not simplestory.is_virtual(info, sid) else 'Flow task'
    # the lines of the raw texts first: the secret-line check reads one line at a time, and the
    # blocks below are in one line each (the story of an epic is one line already: `story_lines` has its source lines)
    raw = '\n'.join([decidejob.bounded(str(event_text or '')),
                     str(story_lines(flow, info, sid) or '')])  # the story: all of it
    if decidejob.secret_in(raw, known):
        raise BriefError('secret')
    text = '\n'.join([
        HEADER,
        f"Event: {rec['event']} (decision {rec['ref']}, flow {flow})",
        f"Ids: {ids_text(rec.get('subject'))}",
        f"Event text: {line(event_text, EVENT_CHARS) or 'none'}",
        f'{label}: {line(story, STORY_CHARS) or NO_TEXT}',
        f'Stage: {stage_text(info, record, sid)}',
        f'Done: {done_text(info, record, sid)}',
        changes_text(flow, sid)])
    text = changes.cut(text, TOTAL_CHARS)  # the caps above keep it under this: a last guard
    if decidejob.secret_in(text, known):
        raise BriefError('secret')
    return text, hashlib.sha256(text.encode('utf-8')).hexdigest()
