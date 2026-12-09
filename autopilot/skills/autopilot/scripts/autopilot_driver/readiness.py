"""Whether a run is finished enough for a ready pull request: the draft reasons of publish."""
from . import common
from .common import clean_line, read_jsonl
from .events import current_run
from .patterns import ATTEMPT_RE, SECTION_RE
from .uncommitted import changed_files, locate_plan, open_boxes, uncommitted_work


def branch_tip(folder, branch):
    code, out = common.run_quiet(['git', 'rev-parse', '--verify', '-q', f'refs/heads/{branch}'],
                                 cwd=folder)
    return out if code == 0 and out else None


def names(items):
    """At most 5 names, then "(+N more)"."""
    return ', '.join(items[:5]) + (f' (+{len(items) - 5} more)' if len(items) > 5 else '')


def reviews_state(sdir, meta, st, archived):
    """(finished, detail): whether the review phase of the run finished or was skipped.

    Skipped: `--tasks-only` or `-t` in the runner argv. Finished: ONE of (a) a `finalizing`
    section in the current run of events, (b) the runner archived the plan in the run folder
    (`archived`), (c) the whole line `all phases completed successfully` after the last
    section header of output.log. A `review-skipped` event alone is no finish: the Claude
    review after it must end too. detail names the last phase when the reviews did not finish.

    (a) and (c) read only the last attempt of the runner: a restart runs the reviews again.
    The `started` event and the attempt line of output.log mark its begin. The phase of
    state.json stays over a restart, so it counts only when the events have no `started`.
    """
    if {'--tasks-only', '-t'} & set(meta.get('argv') or []):
        return True, 'the reviews were skipped (--tasks-only)'
    events = current_run(read_jsonl(sdir / 'events.jsonl'))
    begin = max((i for i, e in enumerate(events) if e.get('kind') == 'started'), default=None)
    state_phase = st.get('phase') if begin is None else None
    sections = [e for e in events[begin or 0:] if e.get('kind') == 'section']
    if state_phase == 'finalizing' or any(e.get('phase') == 'finalizing' for e in sections):
        return True, 'the run reached the finalize step'
    if archived:
        return True, 'the runner archived the plan'
    try:
        lines = (sdir / 'output.log').read_text(encoding='utf-8', errors='replace').splitlines()
    except OSError:
        lines = []
    tail = []
    for line in lines:
        line = clean_line(line)
        if SECTION_RE.match(line) or ATTEMPT_RE.match(line):
            tail = []
        else:
            tail.append(line)
    if 'all phases completed successfully' in tail:
        return True, 'the runner printed that all phases completed'
    phase = state_phase or next((e.get('phase') for e in reversed(sections) if e.get('phase')), None)
    return False, f'the reviews did not finish (stopped in {phase})' if phase \
        else 'the reviews did not finish (no phase was seen)'


def draft_reasons(meta, st, sdir, folder, branch, tip=None):
    """The reasons of the run why the pull request is a draft: a list, empty when it is ready.

    A `done` run is ready. A `stopped` run is ready when its plan has no open box, every task
    has its commit, no tracked file of the run folder is changed and the reviews finished or
    were skipped. A check that cannot read its facts is a reason too. Another status is a
    draft. `--draft` is the option of one call, so the caller adds it. tip is the pushed commit:
    the checks read the live folder, so a branch off tip (or not checked out) is a reason too.
    """
    status = st.get('status') or 'unknown'
    if status == 'done':
        return []
    if status != 'stopped':
        return [f'the run is {status}']
    def checked_out():
        return common.run_quiet(['git', 'branch', '--show-current'], cwd=folder,
                                stderr=False)[1] == branch

    # the runner removes a worktree of its own (use_worktree = true) when it exits
    if not checked_out():
        return [f'cannot check the run: its folder does not have {branch} checked out']
    reasons = []
    plan, archived = locate_plan(meta, meta.get('target'), archived=True)
    found = None
    if plan is None:
        reasons.append('plan not found (also not in completed/)')
    else:
        try:
            todo = open_boxes(plan.read_text(encoding='utf-8', errors='replace'))
        except OSError:
            reasons.append('cannot read the plan')
        else:
            if todo:
                reasons.append(f'{len(todo)} open boxes ({names(todo)})')
            found = uncommitted_work(plan)
            if found:
                reasons.append(f"uncommitted work: {names(found['tasks'])} "
                               f"({names(found['files'])})")
    if not found:
        files, untracked, _ = changed_files(folder)
        if files is None:
            reasons.append('cannot read the changed files of the run folder')
        else:
            tracked = [f for f in files if f not in set(untracked)]
            if tracked:
                reasons.append(f'uncommitted changes: {names(tracked)}')
    finished, detail = reviews_state(sdir, meta, st, archived)
    if not finished:
        reasons.append(detail)
    if tip and (not checked_out() or branch_tip(folder, branch) != tip):
        reasons.append(f'{branch} changed during the publish: publish again')
    return reasons
