"""The checks of a plan that a decision model revised for a change request (Story 13).

`changerun` gives the copy of the old plan and the new text. `problem_of` refuses a plan that lost
work, or that the runner cannot use, and `changed_task` finds the task of the change in the diff.

Rules:
- A finished task that is gone or open again, or a checked box that is gone, is `lost-work`. So is
  an open box that the model checks: the runner would not do it. Only a new `Skipped:` note in the
  same task allows it, so a note of another task or of another part of the plan never hides work.
- Both box rules count (`uncommitted.finished_tasks`), since the runner version is not known.
- A box or a note that only moved, because its open task got another heading, is not new (`added`).
- The full reason of a refusal goes to the flow log, and it can name a heading of the plan or an
  error of Git. `safe_reason` keeps no text that can hold a secret.

Layer: it imports `decidecheck`, `decidejob`, `ini`, `plancheck` and `uncommitted`. `changerun` and
`changeresume` import it.
"""
from collections import Counter
import re

from . import decidecheck, decidejob, ini, plancheck, uncommitted

SKIPPED_RE = re.compile(r'\W*Skipped:')  # the note of a task that the user wants no more
HIDDEN = 'the full reason can hold a secret, so the flow log does not keep it'


def problem_of(old, new, path):
    """(reason class, full reason) that refuse the revised plan, or (None, None). old, new: the
    texts; path: the plan file."""
    if new.splitlines() == old.splitlines():  # only the line ends: Git can see no change then
        return 'no-edit', 'the plan is as it was'
    noted = {task for task, _ in added(notes(old), notes(new))}
    for older in (False, True):  # the runner version is not known
        kept = set(uncommitted.finished_tasks(new, older))
        lost = [task for task in uncommitted.finished_tasks(old, older) if task not in kept]
        if lost:
            return 'lost-work', f"finished tasks are gone or open again: {', '.join(lost)}"
        before, after = checked(old, older), checked(new, older)
        boxes = texts(before) - texts(after)
        if boxes:
            return 'lost-work', f'{sum(boxes.values())} checked boxes are gone or open again'
        ticked = sum(n for (task, _), n in added(before, after).items() if task not in noted)
        if ticked:
            return 'lost-work', f'{ticked} boxes are checked with no work and no new `Skipped:` ' \
                                'note in their task'
    found = plancheck.check_plan(path)
    if found['verdict'] not in decidecheck.PLAN_PASSES:
        return 'plan-check', 'the runner cannot use the plan: ' + '; '.join(found['problems'])
    return None, None


def checked(text, older):
    """How often each checked box is in each task of the plan: {(task, box): count}."""
    return Counter((task, box) for task, ticked, box in plancheck.plan_boxes(text, older)
                   if ticked and task is not None)


def notes(text):
    """How often each `Skipped:` note is in each task of the plan: {(task, note): count}."""
    return Counter((heading[3:].strip(), line.strip()) for _, heading, body in sections(text)
                   for line in body.splitlines() if SKIPPED_RE.match(line))


def texts(found):
    """The counts of `checked` or `notes` with no task: {text: count}."""
    out = Counter()
    for (_, text), n in found.items():
        out[text] += n
    return out


def added(old, new):
    """The entries of new that old does not have, with no text that only moved to a new heading."""
    fresh = texts(new) - texts(old)
    return Counter({key: n for key, n in (new - old).items() if key[1] in fresh})


def sections(text):
    """[(task id, heading, body)] of the tasks of the plan, in order."""
    out, body = [], None
    for _, line, fenced in plancheck.scan(text.splitlines()):
        head = None if fenced else plancheck.TASK_HEADER_RE.match(line)
        if head:
            body = []
            out.append((head.group(1).strip(), line.strip(), body))
        elif not fenced and plancheck.SECTION_END_RE.match(line):
            body = None
        elif body is not None:
            body.append(line.rstrip())
    return [(task, heading, '\n'.join(body).strip()) for task, heading, body in out]


def changed_task(old, new):
    """The number of the first task of the new plan that the old plan does not have in this form.
    None when the change is in no task, or when the task has no plain number (its id is a text of
    the model, and an update line shows it)."""
    before = {heading: body for _, heading, body in sections(old)}
    for task, heading, body in sections(new):
        if before.get(heading) != body:
            return int(task) if re.fullmatch('[0-9]{1,4}', task) else None
    return None


def may_hold_secret(text, repo):
    """True when the text has a secret, a known secret value of the runner configs of repo or the
    name of a secret key: a heading can have `<key>=<value>` in the middle of its line."""
    return ini.names_secret(text) or bool(decidejob.secret_in(text, decidejob.known_secrets(repo)))


def safe_reason(why, repo):
    """The full reason of a refusal as the flow log can keep it. Check the whole text: a cut one
    can end in the middle of a secret."""
    return HIDDEN if may_hold_secret(why, repo) else why
