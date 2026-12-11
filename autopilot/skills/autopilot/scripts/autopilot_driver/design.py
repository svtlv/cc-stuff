"""Design (epic) files: the steps (stories), `design check`, dependency waves and the step table."""
import hashlib
import re
from pathlib import Path

from . import layout
from .common import emit, one_line
from .plancheck import scan

# at most this many steps plan, run or merge at the same time (rate limits; not a setting)
MAX_ACTIVE = 3
ACTIVE_STATES = ('planning', 'running', 'merging')
SCOPE_LIMIT = 2000  # characters of step scope in a plan description (Windows command lines)
TABLE_START = '<!-- autopilot:steps -->'
TABLE_END = '<!-- /autopilot:steps -->'
TABLE_HEAD = ('| Story | Title | Depends on | State | Plan | Branch | PR |',
              '|---|---|---|---|---|---|---|')

# `### Story 3 — Title` (new epics) or `### Step 6a — Title` (svtlv); em dash, en dash or hyphen
STEP_RE = re.compile(r'^###\s+(Story|Step)\s+(\d+[A-Za-z]?)\s*[\u2014\u2013-]\s*(\S.*?)\s*#*\s*$')
NEAR_STEP_RE = re.compile(r'(?i)^###\s+(?:story|step)\b')
HEADING_RE = re.compile(r'^(#{1,6})\s+(.*?)\s*#*\s*$')
FIELD_RE = re.compile(r'(?i)^\s*(?:[-*+]\s+)?\*\*(depends on|done when)(?::\*\*|\*\*\s*:)\s*(.*?)\s*$')
LIST_ITEM_RE = re.compile(r'^\s*(?:[-*+]|\d+[.)])\s+')
DEP_RE = re.compile(r'(?i)(?:(?:story|step)\s+)?(\d+[a-z]?)')
NONE_DEPS = ('none', 'nothing', 'n/a', '-', '\u2014', '\u2013')
STATUS_ROW_RE = re.compile(r'(?i)^\|\s*(?:\*\*)?status(?:\*\*)?\s*\|')
NOTE_RE = re.compile(r'^\*\*Note:\*\*')

# required sections: name, heading pattern (after any "1." or "§1" numbering)
SECTIONS = (
    ('Goal', r'goals?\b'),
    ('Non-goals', r'non[- ]?goals?\b'),
    ('Today', r'(?:today|current state)\b'),
    ('Target architecture', r'target architecture\b'),
    ('Implementation steps', r'implementation (?:steps|stories)\b'),
    ('Open questions', r'open questions\b'),
    ('Decision log', r'decision log\b'),
)


def headings(lines):
    """[(index, level, title)] of the Markdown headings outside code blocks."""
    out = []
    for number, line, fenced in scan(lines):
        m = None if fenced else HEADING_RE.match(line)
        if m and m.group(2):
            out.append((number - 1, len(m.group(1)), m.group(2)))
    return out


def plain_title(title):
    """A heading title without its numbering ("1.", "11.2", "§3") and bold marks, in lower case."""
    title = title.replace('**', '').strip()
    return re.sub(r'^(?:§\s*)?\d+(?:\.\d+)*\.?\s+', '', title).lower()


def parse_deps(raw):
    """(ids, error) of a Depends on value: "none" or ids separated by commas or "and"."""
    value = re.sub(r'\([^)]*\)', '', raw.replace('`', '')).strip().rstrip('.').strip()
    if value.lower() in NONE_DEPS:
        return [], None
    ids = []
    for part in re.split(r'(?i)\s*(?:,|;|&|\band\b)\s*', value):
        if not part:
            continue
        m = DEP_RE.fullmatch(part.strip())
        if not m:
            return None, part
        if m.group(1).lower() not in ids:
            ids.append(m.group(1).lower())
    return (ids, None) if ids else (None, value)


def parse_steps(text):
    """The steps of a design, in file order, and the problems of their headings and fields.

    Each step: id (lower case), keyword (Story or Step), title, line, depends_on (a list,
    or None when the line is missing or unreadable), done_when (None when missing) and
    scope (the rest of the step section).
    """
    lines = text.replace('\r\n', '\n').split('\n')
    steps, problems, step, field = [], [], None, None
    for number, line, fenced in scan(lines):
        if not fenced and re.match(r'^#{1,3}\s', line):
            field = None
            m = STEP_RE.match(line)
            if m:
                step = {'id': m.group(2).lower(), 'keyword': m.group(1), 'title': m.group(3),
                        'line': number, 'depends_on': None, 'done_when': None, 'scope': [],
                        'fields': {}}
                steps.append(step)
                continue
            step = None
            if NEAR_STEP_RE.match(line):
                problems.append(f'line {number}: "{line.strip()[:80]}" is not a step heading: '
                                'write "### Story <id> \u2014 <title>" (id: a number with an '
                                'optional letter, for example 6a)')
            continue
        if step is None:
            continue
        m = None if fenced else FIELD_RE.match(line)
        if m:
            name = m.group(1).lower()
            step['fields'][name] = step['fields'].get(name, 0) + 1
            field = name if name == 'done when' else None
            if name == 'done when':
                step['done_when'] = m.group(2) or None
            else:
                step['depends_raw'] = m.group(2)
            continue
        if field and not fenced and line.strip() and not LIST_ITEM_RE.match(line) \
                and not line.lstrip().startswith(('#', '**', '|')):
            step['done_when'] = f"{step['done_when'] or ''} {line.strip()}".strip()
            continue
        field = None
        step['scope'].append(line)
    for step in steps:
        label = f"{step['keyword']} {step['id']}"
        for name, count in step.pop('fields').items():
            if count > 1:
                problems.append(f'{label} has {count} **{name.capitalize()}:** lines: keep one')
        raw = step.pop('depends_raw', None)
        if raw is None or not raw.strip():
            problems.append(f'{label} has no **Depends on:** line: add "**Depends on:** none" '
                            'or the ids of the steps it needs, for example "**Depends on:** '
                            '2, 3" (take them from the graph in Implementation steps)')
        else:
            step['depends_on'], bad = parse_deps(raw)
            if bad is not None:
                problems.append(f'{label}: cannot read "{bad}" in "**Depends on:** {raw}": '
                                'write "none" or step ids separated by commas, for example '
                                '"2, 3"')
        if not step['done_when']:
            problems.append(f'{label} has no **Done when:** line: add one "**Done when:** '
                            '<a result someone can check>" line to the step')
        step['scope'] = '\n'.join(step['scope']).strip('\n')
    return steps, problems


def dependency_map(steps):
    """{id: [ids it depends on]} for the first step of each id, with only known ids."""
    first = {}
    for step in steps:
        first.setdefault(step['id'], step)
    return {sid: [d for d in (s['depends_on'] or []) if d in first] for sid, s in first.items()}


def waves(steps):
    """Topological layers of the steps: each layer needs only the layers before it.

    A missing or unknown dependency counts as none; the steps of a cycle (and the steps
    after them) are in no layer.
    """
    deps = dependency_map(steps)
    placed, layers = set(), []
    while True:
        layer = [sid for sid, need in deps.items()
                 if sid not in placed and all(d in placed for d in need)]
        if not layer:
            return layers
        layers.append(layer)
        placed.update(layer)


def cycles(steps):
    """Each dependency cycle once, as the ids in order: [a, b, a] means a needs b, b needs a."""
    deps = dependency_map(steps)
    found, seen, state, stack = [], set(), {}, []

    def visit(sid):
        state[sid] = 'open'
        stack.append(sid)
        for dep in deps[sid]:
            if state.get(dep) == 'open':
                loop = stack[stack.index(dep):] + [dep]
                if frozenset(loop) not in seen:
                    seen.add(frozenset(loop))
                    found.append(loop)
            elif dep not in state:
                visit(dep)
        stack.pop()
        state[sid] = 'closed'

    for sid in deps:
        if sid not in state:
            visit(sid)
    return found


def state_of(states, sid):
    """The state of one step: states maps an id to a state or to a dict with `state`."""
    value = (states or {}).get(sid, 'queued')
    return (value.get('state') or 'queued') if isinstance(value, dict) else value


def ready(steps, states):
    """Queued steps whose dependencies are all `done`, in file order, while slots are free.

    At most MAX_ACTIVE steps are active (planning, running or merging) at a time. A step
    without a state is queued.
    """
    deps = dependency_map(steps)
    active = sum(1 for sid in deps if state_of(states, sid) in ACTIVE_STATES)
    out = []
    for step in steps:
        sid = step['id']
        if sid in out or state_of(states, sid) != 'queued' or step['depends_on'] is None:
            continue
        if len(deps[sid]) < len(step['depends_on']):  # an unknown dependency never ends
            continue
        if all(state_of(states, dep) == 'done' for dep in deps[sid]):
            out.append(sid)
    return out[:max(0, MAX_ACTIVE - active)]


def section_problems(lines):
    """The missing required sections, with a fix hint each."""
    problems, heads = [], headings(lines)
    first_h2 = next((i for i, level, _ in heads if level == 2), len(lines))
    if not any(STATUS_ROW_RE.match(line) for line in lines[:first_h2]):
        problems.append('missing the status table: add a "| | |" table under the title with '
                        'a "| Status | ... |" row')
    for name, pattern in SECTIONS:
        found = [(i, level) for i, level, title in heads
                 if re.match(pattern, plain_title(title))]
        if not found:
            problems.append(f'missing section: {name} (add a "## {name}" heading)')
            continue
        if name != 'Implementation steps':
            continue
        start, level = found[0]
        end = next((i for i, lvl, _ in heads if i > start and lvl <= level), len(lines))
        body = lines[start + 1:end]
        fence = next((n for n, line, fenced in scan(body) if fenced), None)
        if fence is None:
            problems.append('Implementation steps has no graph: draw the step dependencies '
                            'in a code block')
        elif not any(NOTE_RE.match(line) for line in body[fence:]):
            problems.append('Implementation steps has no **Note:** under the graph: add one '
                            '"**Note:** ..." line that explains the graph in plain words')
    return problems


def title_of(lines):
    m = next((HEADING_RE.match(line) for _, line, fenced in scan(lines)
              if not fenced and re.match(r'^#\s', line)), None)
    return m.group(2) if m else None


def check_design(path, data=None):
    """Can autopilot run this design: its sections, steps and dependencies.

    data are the bytes of the file when the caller read them already.
    """
    path = Path(path)
    if data is None and not path.is_file():
        return {'verdict': 'redesign', 'title': None, 'problems': [f'file not found: {path}'],
                'steps': [], 'waves': []}
    data = path.read_bytes() if data is None else data
    text = data.decode('utf-8', errors='replace')
    lines = text.replace('\r\n', '\n').split('\n')
    steps, step_problems = parse_steps(text)
    problems = section_problems(lines) + step_problems
    if not steps:
        problems.append('no steps: add one "### Story <id> \u2014 <title>" section per step '
                        'under Implementation steps')
    lines_of = {}
    for step in steps:
        lines_of.setdefault(step['id'], []).append(step['line'])
    for sid, at in lines_of.items():
        if len(at) > 1:
            problems.append(f'duplicate step id {sid} (lines {", ".join(map(str, at))}): give '
                            'each step its own id')
    for step in steps:
        for dep in step['depends_on'] or []:
            if dep not in lines_of:
                problems.append(f"{step['keyword']} {step['id']} depends on {dep}, which is "
                                'not a step of this design')
    for loop in cycles(steps):
        pairs = ', '.join(f'{a} needs {b}' for a, b in zip(loop, loop[1:]))
        problems.append(f'dependency cycle: {pairs}: remove one of these dependencies')
    return {'verdict': 'redesign' if problems else 'ready', 'title': title_of(lines),
            'problems': problems,
            'steps': [{k: s[k] for k in ('id', 'title', 'depends_on', 'done_when', 'line')}
                      for s in steps],
            'waves': waves(steps)}


def blob_hash(data):
    """The Git blob hash of a file's bytes (what `git hash-object` gives without filters)."""
    return hashlib.sha1(b'blob %d\0' % len(data) + data).hexdigest()


def flow_design_rel(path, info):
    """The path of a design file in the repository of a flow (layout.rel). After design start
    the epic file lives in the epic worktree: it has the same path there."""
    root = (info.get('epic') or {}).get('worktree')
    if not root or Path(root).resolve() not in Path(path).resolve().parents:
        root = info['repo']
    return layout.rel(root, path)


def design_problem(info, rel, data):
    """Why design start must not take these bytes of the file rel, or None."""
    accepted = info.get('accepted_design') or {}
    if not accepted.get('blob'):
        return ('the epic has no accepted revision: ask the design-review question (question '
                'add --approve-design FILE) and get it approved first')
    if accepted.get('path') != rel:
        return f"the accepted epic is {accepted.get('path')}, not {rel}"
    if blob_hash(data) != accepted['blob']:
        return (f'the epic {rel} changed after its approval: ask the design-review question '
                'again for this revision')
    return None


def cell(text):
    return str(text).replace('|', '\\|').replace('\n', ' ').strip()


def pr_cell(url):
    m = re.search(r'/(?:pull|merge_requests)/(\d+)', url or '')
    return f'[#{m.group(1)}]({url})' if m else cell(url or '\u2014')


def table_lines(steps, states=None):
    """The story table: one row per step, filled from the step states (dicts or strings)."""
    rows = list(TABLE_HEAD)
    for step in steps:
        info = (states or {}).get(step['id'])
        info = info if isinstance(info, dict) else {}
        deps = step['depends_on']
        rows.append('| ' + ' | '.join([
            cell(step['id']), cell(step['title']),
            '\u2014' if deps is None else (', '.join(deps) or 'none'),
            cell(state_of(states, step['id'])),
            f"`{cell(info['plan'])}`" if info.get('plan') else '\u2014',
            f"`{cell(info['branch'])}`" if info.get('branch') else '\u2014',
            pr_cell(info.get('pr')),
        ]) + ' |')
    return rows


def table_anchor(lines):
    """Where a new table goes: under the head table, else under the title, else at the top."""
    heads = headings(lines)
    title = next((i for i, level, _ in heads if level == 1), None)
    start = 0 if title is None else title + 1
    end = next((i for i, level, _ in heads if level == 2 and i > start), len(lines))
    tables, i = [], start
    while i < end:
        if lines[i].lstrip().startswith('|'):
            j = i
            while j < end and lines[j].lstrip().startswith('|'):
                j += 1
            tables.append((i, j))
            i = j
        else:
            i += 1
    status = [t for t in tables if any(STATUS_ROW_RE.match(l) for l in lines[t[0]:t[1]])]
    if status or tables:
        return (status or tables)[0][1]
    return start


def render_steps(text, steps, states=None):
    """The design text with the story table between the markers (added when missing).

    The table is output only: the steps are always read from the step sections.
    """
    nl = '\r\n' if '\r\n' in text else '\n'
    lines = text.replace('\r\n', '\n').split('\n')
    marks = [n - 1 for n, line, fenced in scan(lines)
             if not fenced and line.strip() in (TABLE_START, TABLE_END)]
    starts = [i for i in marks if lines[i].strip() == TABLE_START]
    ends = [i for i in marks if lines[i].strip() == TABLE_END]
    block = [TABLE_START, *table_lines(steps, states), TABLE_END]
    if starts and any(e > starts[0] for e in ends):
        end = next(e for e in ends if e > starts[0])
        lines[starts[0]:end + 1] = block
        return nl.join(lines)
    for i in reversed(marks):  # a single marker left over: drop it and add the full block
        del lines[i]
    at = table_anchor(lines)
    before = [''] if at > 0 and lines[at - 1].strip() else []
    after = [''] if at >= len(lines) or lines[at].strip() else []
    lines[at:at] = before + block + after
    return nl.join(lines)


def story_text(text):
    """The design text without what its story table says, with plain line ends: two texts with
    the same story_text differ only in that output."""
    text = text.replace('\r\n', '\n')
    return render_steps(text, parse_steps(text)[0])


def split_row(line):
    """The cells of one Markdown table row; an escaped pipe stays in its cell."""
    row = line.strip()
    row = row[1:] if row.startswith('|') else row
    row = row[:-1] if row.endswith('|') and not row.endswith('\\|') else row
    return [c.strip().replace('\\|', '|') for c in re.split(r'(?<!\\)\|', row)]


def tables(lines):
    """[(header cells, [row cells, ...])] of the Markdown tables outside code blocks."""
    found, block = [], []
    for _, line, fenced in list(scan(lines)) + [(0, '', False)]:
        if not fenced and line.lstrip().startswith('|'):
            block.append(split_row(line))
            continue
        if len(block) >= 2 and all(re.fullmatch(r':?-+:?', c) for c in block[1] if c):
            found.append((block[0], block[2:]))
        block = []
    return found


def section_body(lines, pattern):
    """The lines of the first section whose plain title matches pattern, to the next heading
    of the same or a higher level."""
    heads = headings(lines)
    for start, level, title in heads:
        if re.match(pattern, plain_title(title)):
            end = next((i for i, lvl, _ in heads if i > start and lvl <= level), len(lines))
            return lines[start + 1:end]
    return []


def step_questions(text, sid):
    """The rows of the Open questions tables that belong to step sid, as {header: cell}.

    A table with a Step (or Story) column gives the rows whose cell in it names the id
    ("6a", "Step 3", "1 / 6b"); a table without one gives the rows that mention
    "Step <id>" or "Story <id>".
    """
    sid = str(sid).lower()
    lines = text.replace('\r\n', '\n').split('\n')
    out = []
    for header, rows in tables(section_body(lines, dict(SECTIONS)['Open questions'])):
        col = next((i for i, h in enumerate(header) if re.search(r'(?i)\b(?:step|story)\b', h)),
                   None)
        for cells in rows:
            if col is not None:
                ids = re.findall(r'\b(\d+[a-z]?)\b', cells[col].lower()) if col < len(cells) else []
            else:
                ids = [m.lower() for c in cells for m in
                       re.findall(r'(?i)\b(?:step|story)\s+(\d+[a-z]?)\b', c)]
            if sid in ids:
                out.append({h or f'column {i + 1}': c
                            for i, (h, c) in enumerate(zip(header, cells)) if c})
    return out


def step_raw(text, sid):
    """The text of step sid as written, one source line each (not the one-line brief of
    `step_brief`); None for an unknown id. A check that reads one line at a time (the secret-line
    check) must read this text: the brief joins the lines, so a line that sets a key is then
    in the middle of a line."""
    steps, _ = parse_steps(text)
    step = next((s for s in steps if s['id'] == str(sid).lower()), None)
    if step is None:
        return None
    parts = [step['title'], step['scope'], step['done_when'] or '']
    for question in step_questions(text, step['id']):
        parts.extend(str(value) for pair in question.items() for value in pair)
    return '\n'.join(parts)


def step_brief(text, sid, design_path, limit=SCOPE_LIMIT):
    """The plan description of step sid of a design, in one line; None for an unknown id.

    It names the epic and the step, then gives the scope (cut at limit characters), the
    dependencies, the Done when line and the open questions assigned to the step. One line,
    because a newline never reaches a runner started through a .cmd file on Windows.
    """
    steps, _ = parse_steps(text)
    step = next((s for s in steps if s['id'] == str(sid).lower()), None)
    if step is None:
        return None
    label = f"{step['keyword']} {step['id']}"
    scope = one_line(step['scope'])
    if len(scope) > limit:
        scope = scope[:limit].rstrip() + ' ... (the rest is in the epic)'
    deps = step['depends_on']
    parts = [f"{label} — {one_line(step['title'])}, one story of the epic {design_path}: read "
             f'its section "### {label}" and the parts of the epic it names.']
    if scope:
        parts.append(f'Scope: {scope}')
    parts.append('Depends on: ' + (f"{', '.join(deps)} (merged before this story starts)."
                                   if deps else 'none.'))
    if step['done_when']:
        parts.append(f"Done when: {one_line(step['done_when']).rstrip('.')}.")
    questions = step_questions(text, step['id'])
    if questions:
        parts.append('Open questions assigned to this story (settle each one in the plan and '
                     'record the answer): ' + ' '.join(
                         f'({n}) ' + '; '.join(f'{one_line(k)}: {one_line(v)}' for k, v in q.items())
                         for n, q in enumerate(questions, 1)) + '.')
    return ' '.join(parts)


def cmd_design_check(args):
    emit(dict(check_design(args.file), design=args.file))
