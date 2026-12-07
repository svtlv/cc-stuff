"""Backlog items: docs/backlog/<YYYYMMDD>-<slug>.md files, the README navigation, the flow record."""
import re
import time
from pathlib import Path

from . import common
from .common import FLOW_ID_RE, die, emit, read_json, write_json
from .layout import BACKLOG_DIR, BACKLOG_HEADINGS, BACKLOG_README
from .worktree import dirty_snapshot, flow_baseline
from .flows import load_flow, step_id, with_lease

WORTH = tuple(BACKLOG_HEADINGS)  # yes, later, no: also the order of the README headings
PRIORITIES = ('P1', 'P2', 'P3')
# step states after which the items a step wrote will never reach the integration branch
LOST_STEP_STATES = ('failed', 'blocked', 'queued')
README = 'README.md'


def one_line(text):
    return ' '.join(str(text or '').split())


def same_path(a, b):
    return bool(a and b) and Path(a).resolve() == Path(b).resolve()


def front_matter(text):
    """({key: value} of the leading --- block, the lines after it)."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != '---':
        return {}, lines
    meta = {}
    for i, line in enumerate(lines[1:], 1):
        if line.strip() == '---':
            return meta, lines[i + 1:]
        key, sep, value = line.partition(':')
        if sep:
            meta[key.strip()] = value.strip()
    return {}, lines


def parse_item(path):
    """The front matter, the H1 title and the file name of a backlog item."""
    meta, body = front_matter(Path(path).read_text(encoding='utf-8'))
    title = next((line[2:].strip() for line in body if line.startswith('# ')), '')
    return {'file': f'{BACKLOG_DIR}/{Path(path).name}', 'title': title, **meta}


def repo_items(repo):
    """Every item of docs/backlog in repo: yes, then later, then no; oldest first."""
    folder = Path(repo) / BACKLOG_DIR
    items = [parse_item(p) for p in sorted(folder.glob('*.md')) if p.name != README] \
        if folder.is_dir() else []
    rank = {w: i for i, w in enumerate(WORTH)}
    return sorted(items, key=lambda i: (rank.get(i.get('worth'), len(WORTH)),
                                        i.get('added', ''), i['file']))


def find_key(repo, key):
    """The repo-relative file of the item with this finding_key, or None."""
    return next((i['file'] for i in repo_items(repo) if i.get('finding_key') == key), None)


def render_item(f):
    """The text of an item file from the checked fields of `backlog add`."""
    head = ['---', f"worth: {f['worth']}", f"added: {f['added']}"]
    if f.get('where'):
        head.append(f"where: {f['where']}")
    head += [f"finding_key: {f['finding_key']}", f"priority: {f['priority']}", '---']
    related = [r if r.startswith(('- ', '* ')) else f'- {r}' for r in f.get('related') or []]
    body = [f"# {f['title']}", '', '## Evidence', '', f['evidence'], '',
            '## Acceptance criteria', '', *[f'- [ ] {c}' for c in f['criteria']], '',
            '## Related work', '', *(related or ['- None recorded.'])]
    return '\n'.join(head + body) + '\n'


def readme_template():
    """The text of a new docs/backlog/README.md."""
    return BACKLOG_README.format(dir=BACKLOG_DIR, headings='\n\n'.join(BACKLOG_HEADINGS.values()))


def readme_text(raw, worth, title, name, priority):
    """raw with the link line of an item under the heading of its worth; None when a line
    links the file already.

    The heading is made when it is missing (before the headings of the next worth values,
    else at the end). All other text stays as it is.
    """
    if f']({name})' in raw:
        return None
    nl = '\r\n' if '\r\n' in raw else '\n'
    lines = raw.split(nl)
    if lines and lines[-1] == '':  # the text after the last newline
        lines.pop()
    safe = title.replace('[', '\\[').replace(']', '\\]')
    link = f'- [{safe}]({name}) ({priority}).'
    heading = BACKLOG_HEADINGS[worth]
    if heading in lines:
        start = lines.index(heading)
        end = next((i for i in range(start + 1, len(lines)) if re.match(r'#{1,2} ', lines[i])),
                   len(lines))
        last = end - 1
        while last > start and not lines[last].strip():
            last -= 1
        new = [link] if last > start else ['', link]  # after the last line of the section
        lines[last + 1:last + 1] = new
        after = last + 1 + len(new)
        if after < len(lines) and lines[after].strip():
            lines.insert(after, '')
    else:
        later = [BACKLOG_HEADINGS[w] for w in WORTH[WORTH.index(worth) + 1:]]
        at = next((i for i, line in enumerate(lines) if line in later), None)
        if at is None:
            while lines and not lines[-1].strip():
                lines.pop()
            lines += ['', heading, '', link]
        else:
            lines[at:at] = [heading, '', link, '']
    return nl.join(lines) + nl


def readme_add(repo, worth, title, name, priority):
    """Add the link line of an item to docs/backlog/README.md of repo (readme_text).

    'exists' when a line links the file already, else 'added'. The file is replaced
    atomically, so a kill leaves the old or the new text.
    """
    path = Path(repo) / BACKLOG_DIR / README
    raw = path.read_bytes().decode('utf-8') if path.is_file() else readme_template()
    text = readme_text(raw, worth, title, name, priority)
    if text is None:
        return 'exists'
    common.write_text_atomic(path, text)
    return 'added'


def record_path(flow):
    return common.flow_dir(flow) / 'backlog.json'


def load_record(flow):
    """The flow record {'items': {finding_key: entry}}; empty for no flow or a bad flow id."""
    if not flow or not FLOW_ID_RE.fullmatch(flow):
        return {'items': {}}
    record = read_json(record_path(flow), {}) or {}
    record.setdefault('items', {})
    return record


def flow_steps(flow):
    """(kind, {step id: step}) from the flow's flow.json; (None, {}) when there is none."""
    info = (load_flow(flow) or {}) if flow else {}
    steps = info.get('steps') or {}
    return info.get('kind'), {str(k): v for k, v in steps.items() if isinstance(v, dict)}


def step_of(steps, repo, branch):
    """The id of the step whose worktree or branch this checkout is, or None."""
    for sid, step in steps.items():
        if same_path(step.get('worktree'), repo) or (branch and step.get('branch') == branch):
            return sid
    return None


def lost(entry, steps, repo, step):
    """True when a reserved item will never reach the integration branch from where it is.

    That is: its step failed, was blocked or queued again, the same step works in a new
    worktree now, or its file is gone. A merged item is never lost, and neither is a pending
    one: its text waits in the flow folder.
    """
    if entry.get('state') in ('merged', 'pending'):
        return False
    if same_path(entry.get('worktree'), repo):
        return not (Path(repo) / entry['file']).is_file()
    first = entry.get('step')
    if first is not None and step is not None and step_id(first) == step_id(step):
        return True
    if first is not None and steps.get(str(first), {}).get('state') in LOST_STEP_STATES:
        return True
    return not entry.get('worktree') or not (Path(entry['worktree']) / entry['file']).is_file()


def pending_path(flow, rel_file):
    """Where a pending item waits for the worktree of its flow: <flow folder>/backlog/<name>."""
    return common.flow_dir(flow) / 'backlog' / Path(rel_file).name


def runs_here(flow, repo):
    """True when the flow started a run in the checkout repo."""
    root = common.state_root() / 'sessions'
    for d in root.iterdir() if root.is_dir() else ():
        meta = read_json(d / 'session.json', {}) or {}
        if meta.get('flow') == flow and meta.get('kind') == 'run' \
                and same_path(meta.get('repo'), repo):
            return True
    return False


def waits_for_worktree(flow, info, repo):
    """True when a new item of the flow must not be written into repo yet (it stays pending);
    die when it belongs to the worktree that the flow has already.

    Only the base checkout of a flow (`repo` in flow.json) is kept clean. A simple flow that
    runs in that checkout writes there after its run starts.
    """
    if not same_path(info.get('repo'), repo):
        return False
    if info.get('kind') != 'complex' and runs_here(flow, repo):
        return False
    for name, folder in (('epic', (info.get('epic') or {}).get('worktree')),
                         ('run', (info.get('run') or {}).get('path'))):
        if folder and Path(folder).is_dir() and not same_path(folder, repo):
            die(f'{repo} is the base checkout of flow {flow}: add the item in the {name} '
                f'worktree {folder} (run the same command there)')
    return True


def git_out(repo, *argv):
    code, out = common.run_quiet(['git', *argv], cwd=repo)
    return out if code == 0 else None


def add_item(repo, fields, flow=None, step=None):
    """Write one item in repo (or return the item that has its finding_key) and record it.

    With a flow, the check and the write happen under the flow's backlog lock, so the same
    finding_key from two worktrees of the flow gives one file. In a step worktree of a complex
    flow the README stays as it is: `design merge` updates it in the integration worktree.
    The same holds in the integration worktree itself: an uncommitted README there stops the
    next merge, so `design publish` adds the line.
    In the base checkout of a flow nothing is written (waits_for_worktree): the item waits in
    the flow folder as `pending`, or the add is refused.
    """
    repo = Path(repo).resolve()
    key = fields['finding_key']
    if flow:
        lock = common.flow_dir(flow, create=True) / 'backlog.lock'
    else:
        lock = Path(git_out(repo, 'rev-parse', '--absolute-git-dir') or repo / '.git') / \
            'autopilot-backlog.lock'
    with common.file_lock(lock):
        kind, steps = flow_steps(flow)
        branch = git_out(repo, 'rev-parse', '--abbrev-ref', 'HEAD')
        step = step_id(step) if step is not None else step_of(steps, repo, branch)
        record = load_record(flow) if flow else None
        entry = record['items'].get(key) if record else None
        out = {'flow': flow, 'step': step, 'finding_key': key, 'created': False,
               'recovered': False, 'readme': None}
        if entry and not lost(entry, steps, repo, step):
            where = f" (step {entry['step']})" if entry.get('step') is not None else ''
            held = pending_path(flow, entry['file']) if entry.get('state') == 'pending' \
                else Path(entry.get('worktree') or repo) / entry['file']
            return dict(out, file=entry['file'], worktree=entry.get('worktree'), path=str(held),
                        reason=f'the flow already has this finding_key{where}')
        existing = find_key(repo, key)
        if entry:  # the first copy is lost: this checkout gets the stored item
            text, rel_file, item = entry['text'], entry['file'], entry
        else:
            text = render_item(fields)
            rel_file, item = f"{BACKLOG_DIR}/{fields['name']}", fields
        pending = bool(flow) and not existing and waits_for_worktree(
            flow, load_flow(flow) or {}, repo)
        path = pending_path(flow, rel_file) if pending else repo / rel_file
        if pending:
            if (repo / rel_file).exists() or \
                    path.is_file() and path.read_bytes() != text.encode('utf-8'):
                die(f'{rel_file} already holds another item: choose another --slug')
            common.write_text_atomic(path, text)
        elif not existing:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                with open(path, 'x', encoding='utf-8', newline='') as fh:
                    fh.write(text)
            except FileExistsError:
                die(f'{rel_file} already holds another item: choose another --slug')
        if record is not None and (entry or not existing):
            new = {'file': existing or rel_file, 'title': item['title'], 'worth': item['worth'],
                   'priority': item['priority'], 'step': step,
                   'state': 'pending' if pending else 'written',
                   'worktree': None if pending else str(repo),
                   'branch': None if pending else branch, 'text': text,
                   'written': time.strftime('%Y-%m-%d %H:%M:%S')}
            if entry:
                new['moved_from'] = entry.get('moved_from', []) + [
                    {'step': entry.get('step'), 'worktree': entry.get('worktree')}]
            record['items'][key] = new
            write_json(record_path(flow), record)
        if existing:
            return dict(out, file=existing, worktree=str(repo), path=str(repo / existing),
                        recovered=bool(entry),
                        reason='this checkout already has an item with this finding_key')
        if pending:
            return dict(out, created=True, recovered=bool(entry), pending=True, file=rel_file,
                        path=str(path), worktree=None,
                        readme='skipped: pending until the flow has its worktree')
        if kind == 'complex' and step is not None:
            readme = 'skipped: a step worktree; design merge updates the navigation'
        elif kind == 'complex' and same_path(
                ((load_flow(flow) or {}).get('epic') or {}).get('worktree'), repo):
            readme = 'skipped: the epic worktree; design publish updates the navigation'
        else:
            readme = readme_add(repo, item['worth'], item['title'], Path(rel_file).name,
                                item['priority'])
        return dict(out, created=True, recovered=bool(entry), file=rel_file, path=str(path),
                    readme=readme)


def write_pending(flow, folder, source=None):
    """Write the pending items of the flow and their README lines into folder.

    (items, paths): items is {finding_key: file} of what folder has now, paths the files to
    commit. It records nothing (mark_written does), so a rerun after a kill gives the same
    result. An item whose file name holds another text stays pending. source (design start):
    also the items without a story that were written into that checkout; a file that folder
    has already, with their finding_key, stays as it is.
    """
    folder = Path(folder)
    items, paths = {}, []
    if load_flow(flow) is None:
        return items, paths
    with common.file_lock(common.flow_dir(flow, create=True) / 'backlog.lock'):
        for key, entry in load_record(flow)['items'].items():
            pending = entry.get('state') == 'pending'
            if not pending and not (entry.get('state') != 'merged' and entry.get('step') is None
                                    and entry.get('file')
                                    and same_path(entry.get('worktree'), source)):
                continue
            path, raw = folder / entry['file'], entry['text'].encode('utf-8')
            if not path.is_file():
                other = find_key(folder, key)
                if other:
                    items[key] = other
                    continue
                common.write_text_atomic(path, entry['text'])
            elif path.read_bytes() != raw and \
                    (pending or parse_item(path).get('finding_key') != key):
                continue
            readme_add(folder, entry['worth'], entry['title'], path.name, entry['priority'])
            items[key] = entry['file']
            paths.append(entry['file'])
    if paths:
        paths.append(f'{BACKLOG_DIR}/{README}')
    return items, paths


def update_items(flow, keys, wanted, fields):
    """Under the backlog lock: update each item of keys that wanted(entry) takes with
    fields(key). Writes the flow record only when an item changed."""
    with common.file_lock(common.flow_dir(flow, create=True) / 'backlog.lock'):
        record = load_record(flow)
        changed = [key for key in keys if key in record['items'] and wanted(record['items'][key])]
        for key in changed:
            record['items'][key].update(fields(key))
        if changed:
            write_json(record_path(flow), record)


def not_merged(entry):
    return entry.get('state') != 'merged'


def mark_written(flow, items, folder, branch):
    """Record the pending items of items ({finding_key: file}) as written in folder."""
    if items:
        update_items(flow, items, lambda e: e.get('state') == 'pending',
                     lambda key: {'state': 'written', 'file': items[key], 'worktree': str(folder),
                                  'branch': branch})


def mark_landed(flow, items, folder, branch):
    """Record the items of items ({finding_key: file}) as merged: the commit of design start
    in folder holds them."""
    if items:
        update_items(flow, items, not_merged,
                     lambda key: {'state': 'merged', 'file': items[key], 'worktree': str(folder),
                                  'branch': branch,
                                  'merged': time.strftime('%Y-%m-%d %H:%M:%S')})


def land_items(flow, folder, steps=None):
    """Bring the backlog items of the flow that no story merge brings into the integration
    worktree folder and its README (design publish).

    That is every item that is not merged yet: an item without a step, or of a step that is
    done, failed, blocked or queued; the stored text is written when its file is missing.
    Each landed item becomes `merged` in the flow record. Returns the landed items:
    finding_key, file, written, readme.
    """
    folder = Path(folder)
    landed = []
    with common.file_lock(common.flow_dir(flow, create=True) / 'backlog.lock'):
        record = load_record(flow)
        for key, entry in record['items'].items():
            if entry.get('state') == 'merged' or not entry.get('file'):
                continue
            path, owner = folder / entry['file'], entry.get('step')
            written = False
            if not path.is_file():
                state = (steps or {}).get(str(owner), {}).get('state')
                if owner is not None and state not in ('done',) + LOST_STEP_STATES:
                    continue  # an active step: its merge brings the item
                path.parent.mkdir(parents=True, exist_ok=True)
                with open(path, 'w', encoding='utf-8', newline='') as fh:
                    fh.write(entry['text'])
                written = True
            elif entry.get('state') == 'pending' and parse_item(path).get('finding_key') != key:
                continue  # the name holds another item: this one stays pending, not lost
            readme = readme_add(folder, entry['worth'], entry['title'], Path(entry['file']).name,
                                entry['priority'])
            entry.update(state='merged', merged=time.strftime('%Y-%m-%d %H:%M:%S'),
                         **({'written_by': 'design publish'} if written else {}))
            landed.append({'finding_key': key, 'file': entry['file'], 'written': written,
                           'readme': readme})
        if landed:
            write_json(record_path(flow), record)
    return landed


def story_items(flow, folder, step):
    """The items of a story that its merge brought into folder and that are not merged yet:
    finding_key, file, title, worth, priority (design merge stores them in its journal)."""
    with common.file_lock(common.flow_dir(flow, create=True) / 'backlog.lock'):
        record = load_record(flow)
    return [{'finding_key': key, **{k: entry.get(k) for k in (
                'file', 'title', 'worth', 'priority')}}
            for key, entry in record['items'].items()
            if entry.get('state') != 'merged' and entry.get('file')
            and entry.get('step') is not None and str(entry['step']) == str(step)
            and (Path(folder) / entry['file']).is_file()]


def items_merged(flow, keys):
    """True when the flow record has every item of keys merged (or no longer has it)."""
    items = load_record(flow)['items']
    return all((items.get(key) or {}).get('state', 'merged') == 'merged' for key in keys)


def mark_merged(flow, keys):
    """Set the items of keys `merged` in the flow record; an item merged already stays."""
    update_items(flow, keys, not_merged,
                 lambda key: {'state': 'merged', 'merged': time.strftime('%Y-%m-%d %H:%M:%S')})


def check_fields(args):
    """The fields of `backlog add` checked and normalized; die on a bad value."""
    worth = (args.worth or '').strip().lower()
    if worth not in WORTH:
        die(f'bad --worth {args.worth!r}: use yes, no or later')
    priority = (args.priority or '').strip().upper()
    if priority not in PRIORITIES:
        die(f'bad --priority {args.priority!r}: use P1, P2 or P3')
    slug = re.sub(r'[^a-z0-9]+', '-', (args.slug or '').lower()).strip('-')
    slug = re.sub(r'^\d{8}-', '', slug)
    title, key = one_line(args.title), one_line(args.finding_key)
    criteria = [one_line(c) for c in args.criterion or [] if one_line(c)]
    for name, value in (('--slug', slug), ('--title', title), ('--finding-key', key),
                        ('--criterion', criteria)):
        if not value:
            die(f'{name} is empty')
    try:
        evidence = Path(args.evidence_file).read_text(encoding='utf-8').strip()
    except OSError as exc:
        die(f'cannot read --evidence-file: {exc}')
    if not evidence:
        die('--evidence-file is empty')
    return {'title': title, 'slug': slug, 'worth': worth, 'priority': priority,
            'finding_key': key, 'where': one_line(args.where), 'evidence': evidence,
            'criteria': criteria, 'related': [one_line(r) for r in args.related or [] if one_line(r)],
            'added': time.strftime('%Y-%m-%d'), 'name': f"{time.strftime('%Y%m%d')}-{slug}.md"}


def cmd_backlog_add(args):
    fields = check_fields(args)
    repo = common.git_root()
    if not repo:
        die('not inside a git repository')
    with with_lease(args, args.flow, 'backlog add'):
        try:
            emit(add_item(repo, fields, flow=args.flow, step=args.step))
        except common.LockTimeout as exc:
            die(str(exc))


def item_exists(flow, entry, epic):
    """True when the file of an item of the flow record is there. The clean-up removes the
    worktree of a merged story: its item is in the integration worktree epic then."""
    if entry.get('state') == 'pending':
        return pending_path(flow, entry['file']).is_file()
    folders = [entry.get('worktree'), epic if entry.get('state') == 'merged' else None]
    return any(f and (Path(f) / entry['file']).is_file() for f in folders)


def cmd_backlog_list(args):
    if args.flow:
        epic = ((load_flow(args.flow) or {}).get('epic') or {}).get('worktree')
        items = [{'finding_key': key, 'exists': item_exists(args.flow, e, epic),
                  **{k: e.get(k) for k in ('file', 'title', 'worth', 'priority', 'step', 'state',
                                           'worktree', 'branch')}}
                 for key, e in sorted(load_record(args.flow)['items'].items())]
    else:
        repo = common.git_root()
        if not repo:
            die('not inside a git repository')
        items = repo_items(repo)
    emit({'flow': args.flow, 'count': len(items), 'items': items})


def flow_files(flow, folder, baseline=None, whole=False):
    """The flow's uncommitted backlog files in folder (repo-relative), for the publish commit.

    A file counts when the flow record has it for this folder, when the folder is a worktree
    of the run (whole), or when it was not dirty at the start of the flow (baseline).
    """
    recorded = {e.get('file') for e in load_record(flow)['items'].values()
                if same_path(e.get('worktree'), folder)}
    return [p for p, state in sorted(dirty_snapshot(folder).items())
            if state is not None and p.startswith(BACKLOG_DIR + '/')
            and (p in recorded or whole or (baseline is not None and p not in baseline))]


def publish_backlog(meta, branch, folder):
    """Commit the flow's uncommitted backlog files on the run branch before the push.

    The pending items that are left are written into folder first, except for a story or a
    complex flow: `design publish` brings those to the epic branch.

    {'files', 'commit', 'message'} (with 'error' when the commit failed), or None when there
    is nothing to commit or the folder does not have the run branch checked out.
    """
    if git_out(folder, 'rev-parse', '--abbrev-ref', 'HEAD') != branch:
        return None
    flow = meta.get('flow')
    if flow and not meta.get('step') and (load_flow(flow) or {}).get('kind') != 'complex':
        mark_written(flow, write_pending(flow, folder)[0], folder, branch)
    whole = bool(meta.get('worktree')) or not same_path(folder, meta['repo'])
    paths = flow_files(flow, folder, flow_baseline(flow), whole)
    if not paths:
        return None
    items = [p for p in paths if Path(p).name != README]
    msg = f'docs(backlog): add {len(items)} item(s)' if items else \
        'docs(backlog): update the navigation'
    code, out = common.run_quiet(['git', 'add', '--', *paths], cwd=folder, timeout=60)
    if code == 0:
        code, out = common.run_quiet(['git', 'commit', '-q', '--only', '-m', msg, '--', *paths],
                                     cwd=folder, timeout=120)
    if code != 0:
        return {'files': paths, 'commit': None, 'message': msg,
                'error': ((out or '').splitlines() or ['git commit failed'])[-1][:300]}
    return {'files': paths, 'commit': git_out(folder, 'rev-parse', 'HEAD'), 'message': msg}
