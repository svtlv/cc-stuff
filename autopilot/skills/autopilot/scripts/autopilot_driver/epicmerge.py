"""`design merge`: merge the published commit of a story into the integration branch.

One journaled operation per story (kind merge, key the story id, in the flow's ops/ folder;
MERGE_STEPS): a kill at any point leaves a journal, and the same command continues at its
first open step with one merge commit, one table commit, one push and one history line. The
shared Git and file helpers come from steps; steps does not import this module.
"""
import subprocess
from pathlib import Path

from . import common, journal, timing
from .common import now, read_json
from .backlog import items_merged, mark_merged, readme_template, readme_text, story_items
from .cleanup import clean_story
from .design import parse_steps, render_steps, story_text
from .flows import (
    FlowError, add_history, edit_flow, free_dependents, ready_steps, require_flow,
    run_flow_command, set_step, step_id, with_lease)
from .gitlock import git_lock, publish_lock
from .publish import NO_TOOL
from .remotes import fetch_pushed, remote_sha
from .steps import (
    NAV, begin_op, commit_paths, git, git_ok, is_ancestor, push_branch, read_text,
    require_checkout, require_epic, require_step, tail)

MERGE_STEPS = ('begin', 'merge', 'table', 'push', 'done', 'cleanup')
TRAILER = 'autopilot-merge'  # the trailer of a table commit: autopilot-merge: <story id>


def last_run(flow, sid):
    """(session, status) of the newest run session of a story, or (None, None)."""
    common.on_sessions(flow)
    root = common.state_root() / 'sessions'
    found = []
    for d in (root.iterdir() if root.is_dir() else ()):
        meta = read_json(d / 'session.json', {}) or {}
        if meta.get('flow') == flow and meta.get('kind') == 'run' and \
                step_id(meta.get('step')) == sid:
            found.append((meta.get('created') or 0, d.name, d))
    if not found:
        return None, None
    _, name, d = max(found)
    return name, (read_json(d / 'state.json', {}) or {}).get('status')


def no_request(flow, step):
    """True when the story can merge with no pull request: its publish found no request tool for
    the host (`publish.NO_TOOL`), and the driver runs the steps of the flow (`driver_steps`). A
    request that was refused or closed is no such case: it can still be opened."""
    return step.get('pr_skipped') == NO_TOOL and timing.driver_steps(require_flow(flow)['repo'])


def check_run(flow, sid, step, state, wt, branch, retry=False):
    """FlowError unless the story has a finished, published run that is new to the epic.

    A retry of an interrupted merge takes a commit that the epic already has. `no_request` says
    which story needs no pull request.
    """
    if state not in ('running', 'merging') and not (state == 'blocked' and step.get('conflicts')):
        raise FlowError(f'story {sid} is {state}: design merge takes a story whose run ended '
                        'done and that was published')
    session, status = last_run(flow, sid)
    if not session:
        raise FlowError(f'story {sid} has no run session: run it in its worktree with run '
                        f'--plan P --flow {flow} --step {sid}')
    if status != 'done':
        raise FlowError(f"the last run of story {sid} ({session}) is {status or 'unknown'}, "
                        'not done: finish or resume it, then publish and merge')
    sha = step.get('published_sha')
    if not sha or not (step.get('pr') or no_request(flow, step)):
        raise FlowError(f'story {sid} has no pull request yet: run publish {session} --step '
                        f'{sid} first')
    # A run after the merge commit that adds nothing has nothing to publish: publish records
    # nothing for a branch without commits ahead of the epic.
    nothing_new = retry and is_ancestor(wt, sha, branch) \
        and is_ancestor(wt, f"refs/heads/{step.get('branch')}", branch)
    published = (step.get('published_session'), step.get('published_status'))
    if not nothing_new and published != (session, 'done'):
        raise FlowError(f'the published commit of story {sid} is not from the finished run '
                        f'{session}: run publish {session} --step {sid} first')
    if git(wt, 'cat-file', '-e', f'{sha}^{{commit}}')[0] != 0:
        raise FlowError(f'the published commit {sha[:12]} of story {sid} is not in the '
                        'repository: publish the story again')
    # with the steps of the driver, `take_remote` brings in a request that was merged on the host,
    # also one whose conflict the user resolved there: the commit that conflicted is merged now
    there = not retry and is_ancestor(wt, sha, branch)
    if there and not timing.driver_steps(require_flow(flow)['repo']):
        raise FlowError(f'the published commit {sha[:12]} of story {sid} is already in {branch}: '
                        'publish the new work of the story first')
    if state == 'blocked' and step.get('conflict_sha') == sha and not there:
        raise FlowError(f'story {sid} still has the commit that conflicted ({sha[:12]}): merge '
                        f'{branch} into the story branch, resolve the conflicts, publish again')


def begin_merge(flow, sid, state, sha):
    """Store `merging` with the published commit before Git changes anything."""
    with edit_flow(flow) as info:
        step = require_step(info, sid)
        if (step.get('state') or 'queued') != state:
            raise FlowError(f"story {sid} changed to {step.get('state')} meanwhile: try again")
        step.update(state='merging', merging_sha=sha)
        add_history(step, state, 'merging', 'design merge')


def abort_leftover(wt):
    """Abort a merge that an interrupted design merge left in the integration worktree."""
    if git(wt, 'rev-parse', '-q', '--verify', 'MERGE_HEAD')[0] == 0:
        git(wt, 'merge', '--abort')


def take_remote(flow, sid):
    """Fast-forward the integration worktree to its branch on the remote, before a new merge of
    story sid. FlowError when it cannot.

    The user can merge the request of a story on the host. Then the remote has a commit that this
    worktree does not have, and each later push would be refused. Only with the steps of the driver
    (`driver_steps`), and never for a merge that a kill stopped: it goes on with its own commits.
    """
    info = require_flow(flow)
    state = require_step(info, sid).get('state')
    if not timing.driver_steps(info['repo']) or state in ('merging', 'done'):
        return
    epic = require_epic(info)
    wt, branch, remote = epic['worktree'], epic['branch'], epic['remote']
    tip = remote_sha(wt, remote, branch)
    if tip is None:
        raise FlowError(f'cannot read the branches of {remote}: check the network and the login, '
                        'then merge again')
    if not tip or is_ancestor(wt, tip, branch):
        return
    require_checkout(wt, branch)
    abort_leftover(wt)
    fetch_pushed(wt, remote, branch)  # from where `remote_sha` read the tip
    code, out = git(wt, 'merge', '--ff-only', tip, timeout=300)
    if code != 0:
        raise FlowError(f'{remote} has the commit {tip[:12]} of {branch}, and {wt} cannot '
                        f'fast-forward to it: merge it there by hand, then merge again '
                        f'({tail(out)})')
    common.log_decision(
        common.flow_dir(flow), kind='note', by='autopilot',
        text=f'design merge took the commit {tip[:12]} of {branch} from {remote}',
        reason='somebody merged or pushed it there')


def merge_commit(wt, sha, message):
    """Merge sha with --no-ff: None, or the conflicting files (the merge is aborted then)."""
    code, out = git(wt, 'merge', '--no-ff', '--no-edit', '-m', message, sha, timeout=300)
    if code == 0:
        return None
    _, names = git(wt, 'diff', '--name-only', '--diff-filter=U')
    conflicts = [n for n in (names or '').splitlines() if n.strip()]
    git(wt, 'merge', '--abort')
    if not conflicts:
        raise FlowError(f'git merge of {sha[:12]} failed in {wt}: {tail(out)}')
    return conflicts


def committed(wt, rel):
    """The text of rel in HEAD of wt, or None when HEAD has no such file.

    The verified baseline of a rewrite: a killed write can leave the working file torn.
    """
    data = committed_bytes(wt, rel)
    return None if data is None else data.decode('utf-8', errors='replace')


def committed_bytes(wt, rel, ref='HEAD'):
    """The bytes of rel in ref as Git stores them (run_quiet would strip the last newline), or
    None when ref has no such file."""
    if git(wt, 'cat-file', '-e', f'{ref}:{rel}')[0] != 0:
        return None
    try:
        res = subprocess.run(['git', 'cat-file', 'blob', f'{ref}:{rel}'], cwd=str(wt),
                             capture_output=True, timeout=60, stdin=subprocess.DEVNULL,
                             **common.NO_WINDOW)
    except (OSError, subprocess.SubprocessError) as exc:
        raise FlowError(f'cannot read {rel} of {ref} in {wt}: {exc}')
    if res.returncode != 0:
        raise FlowError(f'cannot read {rel} of {ref} in {wt}: '
                        f"{tail(res.stderr.decode('utf-8', errors='replace'))}")
    return res.stdout


def epic_texts(flow, sid, wt, items):
    """{path: text} of the table commit, built from HEAD, never from the working files: the
    design with the story done, and (with items) the README with the link of each item."""
    info = require_flow(flow)
    rel = info['design']['path']
    raw = committed(wt, rel)
    if raw is None:
        raise FlowError(f'{rel} is not committed in {wt}: run design start again')
    states = {k: dict(v) for k, v in info['steps'].items()}
    states[sid]['state'] = 'done'
    texts = {rel: render_steps(raw, parse_steps(raw)[0], states)}
    if items:
        text = committed(wt, NAV)
        text = readme_template() if text is None else text
        for item in items:
            text = readme_text(text, item['worth'], item['title'], Path(item['file']).name,
                               item['priority']) or text
        texts[NAV] = text
    return texts


def require_no_revision(flow, sid, wt):
    """FlowError when the design in wt has an edit with no commit: the table commit writes over
    the file, so a revision that waits for its approval would be lost.

    An edit of the story table only is output, and the start of the new text is a torn write.
    """
    rel = require_flow(flow)['design']['path']
    path = Path(wt) / rel
    if not path.is_file():
        return
    work, head = read_text(path), committed(wt, rel)
    new = epic_texts(flow, sid, wt, [])[rel]
    if new.startswith(work) or story_text(work) == story_text(head):
        return
    raise FlowError(f'{rel} has changes with no commit in {wt}: get the revision approved and '
                    'run design start, or restore the file, then merge again')


def update_epic_files(flow, sid, wt, items):
    """Render the story table with sid done and add the README links of its backlog items.

    Each file is replaced atomically with a text built from HEAD (epic_texts), so a retry
    after a kill writes the same text. Returns the paths to commit (only the changed ones are
    committed).
    """
    require_no_revision(flow, sid, wt)
    texts = epic_texts(flow, sid, wt, items)
    for rel, text in texts.items():
        path = Path(wt) / rel
        if not path.is_file() or read_text(path) != text:
            common.write_text_atomic(path, text)
    return list(texts) + [i['file'] for i in items]


def table_message(sid):
    return f'docs(epic): story {sid} done\n\n{TRAILER}: {sid}'


def trailer_commit(wt, since, sid):
    """The table commit of sid after the commit since on the first-parent line, or None."""
    out = git_ok(wt, 'log', '--first-parent', '--format=%H%x1f%B%x1e', f'{since}..HEAD',
                 what='git log')
    for part in out.split('\x1e'):
        sha, _, body = part.strip().partition('\x1f')
        if f'{TRAILER}: {sid}' in body.splitlines():
            return sha
    return None


def merge_point(wt, sha, branch):
    """The merge commit of sha on the first-parent line of branch, or None (it came in another
    way)."""
    out = git_ok(wt, 'log', '--first-parent', '--format=%H %P', f'{sha}..refs/heads/{branch}',
                 what='git log')
    return next((line.split()[0] for line in out.splitlines() if sha in line.split()[2:]), None)


def finish_merge(flow, sid, wt):
    """Set the story done (after the push) and queue the stories its conflict blocked."""
    head = git(wt, 'rev-parse', 'HEAD')[1]
    with edit_flow(flow) as info:
        step = require_step(info, sid)
        old = step.get('state')
        step.update(state='done', merged_sha=head, merged_at=now())
        for key in ('merging_sha', 'manual_block', 'conflicts', 'conflict_sha'):
            step.pop(key, None)
        add_history(step, old, 'done', 'design merge')
        return {'merged_sha': head, 'unblocked': free_dependents(info['steps'], sid)}


class CommitChanged(FlowError):
    """The published commit or request of the story is not the one that the caller expected."""


def merge_step(flow, sid, expect=None, expect_pr=None):
    """`design merge`: merge the published commit of a story into epic/<slug>; one at a time.

    expect, expect_pr: the commit and the pull request whose checks passed (the conductor). Under
    the publish lock, another published commit or request raises CommitChanged, and nothing
    changes: a publish after the checks cannot pass them.

    The order is: check the run, store `merging` (begin), merge (--no-ff, the published
    commit, not the local step head), render the table and the README and commit them
    (table), push, set `done` (done). Each step is journaled (merge-<sid>.json, params the
    story and the published commit), so a rerun after a kill continues at the first open step
    and makes no second merge commit, table commit, push or history line. A retry checks the
    run again (it can be resumed meanwhile). A conflict aborts the merge and blocks the story
    with the conflicting files. After `done`, cleanup removes the story worktree and branches
    (cleanup.clean_story); a second merge of a done story tries that again. Locks: the operation lock, git_lock, the story publish lock (a
    publish of the story in progress ends first). Before it, every other story's unfinished
    merge is rolled forward (settle_pending), and the new commits of the remote branch come in
    (take_remote).
    """
    sid = step_id(sid)
    require_step(require_flow(flow), sid)  # only a known story names a lock file
    ops = journal.ops_dir(flow=flow)
    with journal.op_lock(ops, 'merge', sid), git_lock(flow) as held:
        require_step(require_flow(flow), sid)
        settled = settle_pending(flow, sid, ops, held)
        take_remote(flow, sid)
        with publish_lock(flow, sid):
            out = merge_locked(flow, sid, ops, expect, expect_pr)
    return dict(out, settled=settled) if settled else out


def settle_pending(flow, sid, ops, guard):
    """Roll the unfinished merge of every other story forward first, as its own design merge
    would, so the table of this merge never shows a story as merging that a kill stopped.

    git_lock (guard) is held for every lookup and change of a merge journal, so the journal
    of another story is adopted without its operation lock. A merge that cannot finish now
    is logged in the flow log and stays for its own design merge.
    """
    settled = []
    for record in journal.open_ops(ops, 'merge'):
        other = record.get('key')
        if record.get('error') or other is None or str(other) == sid:
            continue
        other = str(other)
        try:
            with journal.adopted(ops, 'merge', other, guard), publish_lock(flow, other):
                # only the commit of its journal: a newer publish has had no checks
                out = merge_locked(flow, other, ops, (record.get('params') or {}).get('sha'))
        except FlowError as exc:
            common.log_decision(
                common.flow_dir(flow), kind='decision', by='autopilot', op_id=record.get('op_id'),
                text=f'The unfinished design merge of story {other} cannot finish before the '
                     f'merge of story {sid}: {exc}',
                reason='a kill stopped it; design merge of that story continues it')
            settled.append({'step': other, 'error': str(exc)})
            continue
        settled.append({'step': other, 'state': out['state']})
    return settled


def settle_older(flow, sid, old):
    """reconcile of design merge: a new published commit replaces a stopped merge. The new
    run merges the new commit; the flow log keeps what the stopped one did."""
    made = ((old.mark('merge') or {}).get('data') or {}).get('merge_commit')
    common.log_decision(
        common.flow_dir(flow), kind='decision', by='autopilot', op_id=old.op_id,
        superseded=old.marked,
        text=(f"A stopped design merge of story {sid} ({str((old.params or {}).get('sha'))[:12]}) "
              f"is replaced (done: {', '.join(old.marked)})" +
              (f'; it made the merge commit {made[:12]}' if made else '')),
        reason='the story was published again after it stopped')


def merge_locked(flow, sid, ops, expect=None, expect_pr=None):
    """merge_step while it holds the operation lock of the story (or adopts its journal under
    git_lock), git_lock and the publish lock of the story. expect, expect_pr: see merge_step."""
    info = require_flow(flow)
    epic = require_epic(info)
    step = require_step(info, sid)
    state = step.get('state') or 'queued'
    wt, branch = epic['worktree'], epic['branch']
    sha = step.get('published_sha')
    params = {'step': sid, 'sha': sha}
    result = {'flow': flow, 'step': sid, 'epic': branch, 'merged': True}
    pending = read_json(ops / f'merge-{sid}.json')
    # a journal of this commit whose story reached its end state (done, or blocked by its
    # conflict) is completed without the run checks: a kill came before its last marker
    resume = isinstance(pending, dict) and \
        pending.get('op_id') == journal.op_id('merge', sid, params)
    ended = state == 'done' or (state == 'blocked' and bool(sha) and
                                step.get('conflict_sha') == sha)
    if state == 'done' and not resume:
        return dict(result, state='done', already=True, merged_sha=step.get('merged_sha'),
                    ready=ready_steps(info), cleanup=clean_story(flow, sid))
    if (expect and sha != expect) or (expect_pr and step.get('pr') != expect_pr):
        # before any change: the caller starts its checks again
        raise CommitChanged(f'story {sid} has the published commit {str(sha)[:12]} and the '
                            f"request {step.get('pr')}, and the checks belong to "
                            f'{str(expect)[:12]} and {expect_pr}')
    require_checkout(wt, branch)  # before the abort: another branch has its own merge
    abort_leftover(wt)
    retry = state == 'merging' and bool(sha) and step.get('merging_sha') == sha
    if not (ended and resume):
        check_run(flow, sid, step, state, wt, branch, retry)
        require_no_revision(flow, sid, wt)  # before the merge: nothing is half done then
    j = begin_op(ops, 'merge', sid, params=params, steps=MERGE_STEPS,
                 reconcile=lambda old: settle_older(flow, sid, old))
    result.update(published_sha=sha, retry=retry)

    def story():
        return require_step(require_flow(flow), sid)

    def merging():
        now_step = story()
        return {} if now_step.get('state') == 'merging' and \
            now_step.get('merging_sha') == sha else None

    j.step('begin', lambda: begin_merge(flow, sid, state, sha) or {}, check=merging)

    def merge():
        pr = f" ({step['pr']})" if step.get('pr') else ''
        conflicts = merge_commit(wt, sha, f"Merge story {sid}: {step.get('title')}{pr}")
        if conflicts is not None:
            out = set_step(flow, sid, 'blocked', reason='merge conflict in '
                           f"{branch}: {', '.join(conflicts[:5])}",
                           extra={'conflicts': conflicts, 'conflict_sha': sha})
            return {'conflicts': conflicts, 'blocked': out['blocked']}
        head = git(wt, 'rev-parse', 'HEAD')[1]
        return {'merge_commit': head, 'head': head}

    def merged_already():
        if is_ancestor(wt, sha, branch):
            commit = merge_point(wt, sha, branch)
            return {'merge_commit': commit, 'head': commit or git(wt, 'rev-parse', 'HEAD')[1]}
        now_step = story()
        if now_step.get('state') == 'blocked' and now_step.get('conflict_sha') == sha:
            steps = require_flow(flow)['steps']
            return {'conflicts': now_step.get('conflicts') or [],
                    'blocked': [k for k, s in steps.items() if sid in (s.get('blocked_by') or [])]}
        return None

    merged = j.step('merge', merge, check=merged_already)
    if 'conflicts' in merged:
        resumed = j.resumed
        j.finish()
        return dict(result, merged=False, state='blocked', merge_commit=None,
                    conflicts=merged['conflicts'], blocked=merged['blocked'],
                    ready=ready_steps(require_flow(flow)),
                    **({'resumed': True} if resumed else {}))

    def table():
        if 'items' not in j.data:  # once: a retry finds the items merged in the record
            j.store(items=story_items(flow, wt, sid))
        items = j.data['items']
        paths = update_epic_files(flow, sid, wt, items)
        mark_merged(flow, [i['finding_key'] for i in items])
        return {'commit': commit_paths(wt, paths, table_message(sid))}

    def table_done():
        commit = trailer_commit(wt, merged['head'], sid)
        if commit:
            return {'commit': commit}
        items = j.data.get('items')
        if items is None:
            return None
        texts = epic_texts(flow, sid, wt, items)
        same = all(committed(wt, rel) == text for rel, text in texts.items())
        return {'commit': None} if same and \
            items_merged(flow, [i['finding_key'] for i in items]) else None

    made = j.step('table', table, check=table_done)

    def push():
        j.store(pushing=True)  # a rerun that finds the branch there knows it pushed it
        return {'pushed': push_branch(wt, epic['remote'], branch)}

    def on_remote():
        there = remote_sha(wt, epic['remote'], branch)
        if there is None:  # unclear: never push again blindly
            raise FlowError(f"cannot read the branches of {epic['remote']}: check the network "
                            'and the login, then merge again')
        local = git_ok(wt, 'rev-parse', f'refs/heads/{branch}')
        return {'pushed': bool(j.data.get('pushing'))} if there == local else None

    pushed = j.step('push', push, check=on_remote)['pushed']

    def done_already():
        now_step = story()
        return {'merged_sha': now_step.get('merged_sha')} if now_step.get('state') == 'done' \
            and now_step.get('published_sha') == sha else None

    done = j.step('done', lambda: finish_merge(flow, sid, wt), check=done_already)
    cleaned = j.step('cleanup', lambda: clean_story(flow, sid))
    resumed = j.resumed
    j.finish()
    return dict(result, merge_commit=merged.get('merge_commit'), table_commit=made['commit'],
                pushed=pushed, state='done', merged_sha=done['merged_sha'],
                unblocked=done.get('unblocked', []), ready=ready_steps(require_flow(flow)),
                cleanup=cleaned,
                **({'resumed': True} if resumed else {}))


def cmd_design_merge(args):
    with with_lease(args, args.flow, 'design merge'):
        run_flow_command(merge_step, args.flow, args.step)
