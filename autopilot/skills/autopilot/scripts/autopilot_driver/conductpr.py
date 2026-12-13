"""The text of the epic pull request (Story 12), with no model.

`conductend.epic` gives it to `steps.publish_epic` when every story is done:

    the title of the epic
    the goal: the first sentences of its `Goal` section   (no epic file: no goal)
    the story table: story, title, state, pull request, merged commit
    (autopilot design publish)

Rules:
- The epic file comes from the epic worktree: the integration branch has the text that the pull
  request publishes. A missing or unreadable file gives the title and the table only.
- The text is at most LIMIT characters. A long epic loses whole rows at the end of the table, and
  one line gives their count. The last line stays.

Layer: it imports `common` and `epicexplain`. `conductend` calls `body`, and `simpleexplain` uses
`fitted` for the pull request of a SIMPLE flow.
"""
from pathlib import Path

from . import common, epicexplain

LIMIT = 8000       # characters of the whole text
TITLE_LIMIT = 200  # characters of the title of the epic
SHA_CHARS = 12     # characters of a merged commit in the table
END = '(autopilot design publish)'  # the last line, as in the default text of `design publish`
HEAD = ('| Story | Title | State | Pull request | Merged commit |', '|---|---|---|---|---|')


def epic_lines(info):
    """The lines of the epic file in the epic worktree, or none when it cannot be read."""
    epic = info.get('epic') or {}
    rel = (info.get('design') or {}).get('path') or epic.get('path')
    if not (rel and epic.get('worktree')):
        return []
    try:
        data = (Path(epic['worktree']) / rel).read_bytes()
    except OSError:
        return []
    return data.decode('utf-8', errors='replace').replace('\r\n', '\n').split('\n')


def story_row(sid, step):
    cell = epicexplain.cell
    return '| ' + ' | '.join([
        cell(sid), cell(step.get('title')), cell(step.get('state') or 'queued'),
        cell(step.get('pr')), cell((step.get('merged_sha') or '')[:SHA_CHARS])]) + ' |'


def body(flow, info):
    """The text of the epic pull request of the flow; info: its flow.json."""
    title = common.one_line((info.get('epic') or {}).get('title')) or f'The epic of flow {flow}'
    goal = epicexplain.goal_text(epic_lines(info))
    head = [epicexplain.short(title, TITLE_LIMIT), '', *([goal, ''] if goal else []), *HEAD]
    rows = [story_row(sid, step) for sid, step in (info.get('steps') or {}).items()]
    return fitted(head, rows, 'More stories: {}. See the epic file.', END)


def fitted(head, rows, more, end):
    """The lines of head, the rows of its table and the line end as one text of at most LIMIT
    characters. A long table loses whole rows at its end; more: the line with their count ({})."""
    def text(count):
        left = len(rows) - count
        rest = ['', more.format(left)] if left else []
        return '\n'.join([*head, *rows[:count], *rest, '', end, ''])

    count = len(rows)
    while count and len(text(count)) > LIMIT:
        count -= 1
    return text(count)
