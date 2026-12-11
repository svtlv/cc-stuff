"""The explanation of an epic for the design-review question (Story 4): `epic-explain.md`.

The file is `<flow folder>/epic-explain.md`.

Open question 18 (who writes the explanation of the epic): the driver writes it, with the compact
built-in report of "Finding explain-summarize" in `hosts.md` and no model start. The user can ask
the chat for `explain-summarize` after.

The file has the goal in two sentences (from the `Goal` section of the epic), a summary, the story
table (story, title, depends on, done when), the waves of `design check`, an ASCII graph with its
**Note:**, the open questions per story and the decisions made without the user. A missing
section of the epic gives a short fixed line in its place, so the file is never empty. The fixed
text is in ASD-STE100 style; the text from the epic stays as the epic has it.

Layer: it imports only `design`, `common` and `flows`.
"""
import re
from pathlib import Path

from . import common, design, flows
from .common import one_line, read_json, read_jsonl

FILE = 'epic-explain.md'
QUESTION = 'Start the stories of this epic?'
REASON = ('The epic passed design check. Read the explanation file before the answer. '
          'A yes starts the first stories.')
SENDER = 'driver'
GOAL_SENTENCES = 2
GOAL_LIMIT = 400  # characters of one goal sentence
TITLE_LIMIT = 60  # characters of a story title in the graph
CELL_LIMIT = 300  # characters of one cell of a table
# decision lines that are no choice (the same filter as the final report)
NOT_CHOICES = ('note', 'route', 'switch', 'wake', 'sending')
SENTENCE_RE = re.compile(r'(?<=[.!?])\s+(?=[A-Z`*\[(0-9"])')
BY_RE = re.compile(r'(?i)^(?:decided\s+)?by$')
WHY_RE = re.compile(r'(?i)^(?:why|reason)$')


def resolve_epic(flow, epic_path, info=None):
    """The epic as a Path: a relative path is in the repository of the flow."""
    path = Path(epic_path)
    if path.is_absolute():
        return path
    info = info if info is not None else (flows.load_flow(flow) or {})
    return Path(info.get('repo') or '.') / path


def short(text, limit):
    text = one_line(text)
    return text if len(text) <= limit else text[:limit - 3].rstrip() + '...'


def cell(text, limit=CELL_LIMIT):
    """A table cell: one line, no bare pipe, a dash for no text."""
    return design.cell(short(text, limit)) or '—'


def goal_text(lines):
    """The first sentences of the Goal section, or None."""
    return first_sentences(design.section_body(lines, dict(design.SECTIONS)['Goal']))


def first_sentences(body):
    """The first sentences of a section body (its paragraph lines before a sub-heading), or None.

    Lists, tables and code blocks are left out: they are no sentences."""
    words = []
    for _number, line, fenced in design.scan(body):
        if fenced or line.lstrip().startswith(('|', '```', '~~~')) \
                or design.LIST_ITEM_RE.match(line):
            continue
        if line.lstrip().startswith('#'):
            break
        words.append(line.strip())
    sentences = [s for s in SENTENCE_RE.split(one_line(' '.join(words))) if s]
    return ' '.join(short(s, GOAL_LIMIT) for s in sentences[:GOAL_SENTENCES]) or None


def section_line(lines, pattern):
    """The line number (from 1) of the first heading whose plain title matches, or None."""
    return next((index + 1 for index, _level, title in design.headings(lines)
                 if re.match(pattern, design.plain_title(title))), None)


def link(rel, line, label):
    return f'[{label}]({rel}:{line})' if line else label


def deps_text(step):
    deps = step['depends_on']
    if deps is None:
        return 'unknown'
    return ', '.join(deps) or 'none'


def story_rows(steps, rel):
    rows = ['| Story | Title | Depends on | Done when |', '|---|---|---|---|']
    for step in steps:
        rows.append('| ' + ' | '.join([
            link(rel, step['line'], cell(step['id'])), cell(step['title']),
            cell(deps_text(step)), cell(step['done_when'] or 'not given')]) + ' |')
    return rows


def wave_rows(steps, waves):
    titles = {s['id']: s['title'] for s in steps}
    rows = ['| Wave | Stories | Starts after |', '|---|---|---|']
    for number, layer in enumerate(waves, 1):
        after = 'the start of the epic' if number == 1 else f'wave {number - 1} is merged'
        rows.append(f'| {number} | ' + cell(', '.join(
            f'{sid} ({short(titles.get(sid), TITLE_LIMIT)})' for sid in layer)) + f' | {after} |')
    placed = {sid for layer in waves for sid in layer}
    left = [s['id'] for s in steps if s['id'] not in placed]
    if left:
        rows.append('| none | ' + cell(', '.join(dict.fromkeys(left)))
                    + ' | never: a dependency cycle stops them |')
    return rows


def graph_lines(steps, waves):
    """One line per story, by wave: the story and, after the arrow, the stories it needs."""
    first = {}
    for step in steps:
        first.setdefault(step['id'], step)
    order = [(f'wave {n}', sid) for n, layer in enumerate(waves, 1) for sid in layer]
    placed = {sid for _, sid in order}
    order += [('no wave', sid) for sid in first if sid not in placed]
    width = max(len(name) for name, _ in order)
    out, last = [], None
    for name, sid in order:
        step = first[sid]
        label = (name if name != last else '').ljust(width)
        last = name
        head = f"{label}  ── [{sid}] {short(step['title'], TITLE_LIMIT)}"
        deps = step['depends_on'] or []
        out.append(head + (f"  ◀── {', '.join(deps)}" if deps else ''))
    return out


def question_rows(text, steps):
    rows = []
    for step in steps:
        for q in design.step_questions(text, step['id']):
            words = next((v for k, v in q.items() if re.match(r'(?i)question', k)), None)
            if words is None:
                words = '; '.join(f'{k}: {v}' for k, v in q.items()
                                  if not re.search(r'(?i)\b(?:step|story)\b', k))
            number = next((v for k, v in q.items() if k.strip() in ('#', 'No', 'No.')), '')
            rows.append('| ' + ' | '.join([cell(step['id']), cell(number), cell(words)]) + ' |')
    return (['| Story | # | Question |', '|---|---|---|'] + rows) if rows else []


def epic_decisions(lines):
    """The rows of the Decision log of the epic that the user did not decide.

    Each row is (decision, by, why); why is None when the table has no Why column."""
    out = []
    body = design.section_body(lines, dict(design.SECTIONS)['Decision log'])
    for header, rows in design.tables(body):
        by = next((i for i, h in enumerate(header) if BY_RE.match(h.strip())), None)
        if by is None:
            continue
        why = next((i for i, h in enumerate(header) if WHY_RE.match(h.strip())), None)
        for cells in rows:
            who = cells[by].strip().lower() if by < len(cells) else ''
            if cells and cells[0] and who and who != 'user':
                out.append((cells[0], cells[by],
                            cells[why] if why is not None and why < len(cells) else None))
    return out


def flow_decisions(flow):
    """The choices of the flow and its design sessions that the user did not make."""
    return logged_choices(flow, lambda meta: meta.get('mode') in ('design', 'design-review'))


def logged_choices(flow, wanted, skip=NOT_CHOICES):
    """(time, what, by, why) of each line that is not of the user, oldest first, in the decision
    log of the flow and of each of its sessions whose session.json passes `wanted`.

    skip: the kinds of a line that is no choice. A note shows its text, as the question that it
    can name is only its subject."""
    logs = [common.flow_dir(flow) / 'decisions.jsonl']
    for entry in flows.flow_sessions(flow):
        sdir = common.state_root() / 'sessions' / entry['session']
        if wanted(read_json(sdir / 'session.json', {}) or {}):
            logs.append(sdir / 'decisions.jsonl')
    out = []
    for path in logs:
        for d in read_jsonl(path):
            if d.get('by', 'user') == 'user' or d.get('kind') in skip:
                continue
            asked = d.get('question') if d.get('kind') != 'note' else None
            chosen = d.get('answer') if asked else None
            out.append((d.get('t') or '', ' → '.join(x for x in (asked or d.get('text'), chosen) if x)
                        or d.get('kind') or 'a decision', d.get('by'), d.get('reason')))
    return sorted(out, key=lambda x: x[0])


def choice_row(what, by, why, *more):
    """One row of a decision table; more: the cells after the reason."""
    return '| ' + ' | '.join([cell(what), cell(by), cell(why or 'no reason given'), *more]) + ' |'


def decision_rows(lines, flow):
    rows = [choice_row(what, by, why, 'the epic') for what, by, why in epic_decisions(lines)]
    rows += [choice_row(what, by, why, 'the flow') for _t, what, by, why in flow_decisions(flow)]
    return (['| Decision | By | Why | Logged in |', '|---|---|---|---|'] + rows) if rows else []


def render(flow, path, rel, data):
    """The text of the explanation of the epic file path (bytes data)."""
    text = data.decode('utf-8', errors='replace')
    lines = text.replace('\r\n', '\n').split('\n')
    check = design.check_design(path, data)
    steps, _problems = design.parse_steps(text)
    title = check['title'] or Path(rel).stem
    goal = goal_text(lines)
    goal_line = section_line(lines, dict(design.SECTIONS)['Goal'])
    steps_line = section_line(lines, dict(design.SECTIONS)['Implementation steps'])
    questions = question_rows(text, steps)
    decisions = decision_rows(lines, flow)
    waves = check['waves']
    verdict = ('ready' if check['verdict'] == 'ready'
               else f"{check['verdict']} ({len(check['problems'])} problems)")
    out = [f'# {one_line(title)}', '',
           goal or (f'The epic {rel} has no Goal section. '
                    'Read the epic file for its purpose.'), '',
           '## Summary', '',
           f"- **{link(rel, goal_line, 'Goal')}**, " + (
               'the first two sentences of this file.' if goal else 'not found in the epic.'),
           f"- **{link(rel, steps_line, f'{len(steps)} stories')}**, in {len(waves)} waves. "
           f'At most {design.MAX_ACTIVE} stories run at the same time.',
           f"- **Design check: {verdict}**." + (
               '' if check['verdict'] == 'ready' else ' The driver fixes the format first.'),
           f'- **{len(questions[2:])} open questions**, settled in the plans of their stories.',
           f'- **{len(decisions[2:])} decisions made without the user**, in the last part.',
           '', '## Explanation', '', '### The Stories', '']
    out += story_rows(steps, rel) if steps else ['The epic has no stories.']
    out += ['', '### The Waves', '']
    out += wave_rows(steps, waves) if steps else ['No waves: the epic has no stories.']
    out += ['', '### The Graph', '']
    if steps:
        out += ['```'] + graph_lines(steps, waves) + ['```', '',
                '**Note:** each line is one story, in the order of its wave. The arrow points '
                'to the stories that the story needs. A story starts when these stories are '
                'merged. The stories of one wave run in parallel, at most '
                f'{design.MAX_ACTIVE} at the same time.']
    else:
        out += ['No graph: the epic has no stories.']
    out += ['', '### Open Questions per Story', '']
    out += questions or ['No open question names a story.']
    out += ['', '### Decisions Made Without the User', '']
    out += decisions or ['No decision was made without the user.']
    out += ['', f'The epic file: `{rel}`.', '']
    return '\n'.join(out)


def write_explain(flow, epic_path):
    """Write `<flow folder>/epic-explain.md` for the epic file; returns its path as text.

    epic_path is absolute or relative to the repository of the flow. The file is written with
    `common.atomic_write`: a kill leaves the old file or the new one, never a part. A missing or
    unreadable epic still gives a short file that says so.
    """
    info = flows.load_flow(flow) or {}
    path = resolve_epic(flow, epic_path, info)
    rel = design.flow_design_rel(path, info) if info.get('repo') else Path(path).as_posix()
    try:
        data = path.read_bytes()
    except OSError as exc:
        text = (f'# The epic {rel}\n\nThe driver cannot read the epic file: '
                f'{one_line(exc.strerror or exc)}. Read the epic file before the answer.\n')
    else:
        text = render(flow, path, rel, data)
    target = common.flow_dir(flow, create=True) / FILE
    common.atomic_write(target, text)
    return str(target)


def design_question(flow, epic_rel, details):
    """The keyword arguments of `questions.add` for the design-review question of the epic.

    It is the same question as `question add --approve-design <epic> --details-file <details>
    --decision design --recommend 1` (yes). A relative epic path is in the repository of the flow.
    """
    return {'flow': flow, 'sender': SENDER, 'question': QUESTION, 'reason': REASON,
            'decision': 'design', 'recommend': 1, 'details_file': str(details),
            'approve_design': str(resolve_epic(flow, epic_rel))}
