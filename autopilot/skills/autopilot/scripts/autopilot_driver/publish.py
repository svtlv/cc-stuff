"""Push the run branch and open its pull or merge request (publish); the pull request helpers."""
import json
import re
import shutil
from pathlib import Path

from . import common, journal
from .common import clean_line, die, emit, log_decision, read_json, read_jsonl, session_dir
from .events import current_run
from .patterns import SECTION_RE
from .uncommitted import changed_files, locate_plan, open_boxes, uncommitted_work
from .worktree import branch_owner, porcelain_paths
from .place import default_branch, pr_title, run_work
from .backlog import publish_backlog, same_path
from .flows import FlowError, load_flow, record_step, step_id, with_lease
from .gitlock import git_guard, publish_lock
from .remotes import git_remote, remote_host, remote_sha, repo_args, safe_url

TOOLS = {'github': 'gh', 'gitlab': 'glab'}
PUBLISH_STEPS = ('backlog', 'prepare', 'push', 'record-push', 'pull-request', 'record')


class BaseMismatch(ValueError):
    """An open pull request of the head branch goes into another base than the recorded one."""


class PrLookupError(RuntimeError):
    """The lookup of an open pull or merge request failed: whether one exists is not known."""


def open_pr_of(folder, host, branch, url):
    """The open pull or merge request of branch: {'url', 'base', 'draft'}, or None when the
    lookup worked and found none. PrLookupError when the lookup failed: then it is not known
    whether one exists, so no new request may be opened.

    Both hosts list the open requests of the head branch (GitLab: `mr view BRANCH` also matches
    closed and merged requests). A request from a fork with the same branch name does not count.
    """
    if host == 'github':
        argv = ['gh', 'pr', 'list', '--head', branch, '--state', 'open', '--json',
                'url,state,baseRefName,isDraft,isCrossRepository']
    else:
        argv = ['glab', 'mr', 'list', '--source-branch', branch, '--output', 'json']
    argv += repo_args(url, folder)
    # a notice of the tool on stderr must not break the JSON
    code, view = common.run_quiet(argv, cwd=folder, timeout=60, stderr=False)
    try:
        found = json.loads(view) if code == 0 else None
    except ValueError:
        found = None
    if not isinstance(found, list):
        raise PrLookupError(
            f'cannot look up the open pull request of {branch} ({argv[0]} exit {code}: '
            f"{((view or '').splitlines() or ['no list'])[-1][:200]}): check the network and "
            'the login of the tool, then run the same command again')
    for item in (m for m in found if isinstance(m, dict)):
        if host == 'github' and item.get('state') == 'OPEN' \
                and not item.get('isCrossRepository'):
            return {'url': item.get('url'), 'base': item.get('baseRefName'),
                    'draft': bool(item.get('isDraft'))}
        if host == 'gitlab' and item.get('state') == 'opened' \
                and item.get('source_project_id') == item.get('target_project_id'):
            return {'url': item.get('web_url'), 'base': item.get('target_branch'),
                    'draft': bool(item.get('draft') or item.get('work_in_progress'))}
    return None


def pr_tool(folder, url):
    """(host, None) when the request tool of the remote's host is installed; else (host, why)."""
    host = remote_host(url, folder)
    tool = TOOLS.get(host)
    if not tool or not shutil.which(tool):
        return host, (f'pushed only: install and log in to {tool} to open the pull request'
                      if tool else f'pushed only: no pull request support for {safe_url(url)}')
    return host, None


def reuse_pr(existing, branch, base, strict=False):
    """The result of an open request that is reused; strict: BaseMismatch for another base."""
    if strict and existing.get('base') != base:
        raise BaseMismatch(
            f"the open pull request {existing.get('url')} of {branch} goes into "
            f"{existing.get('base')}, not into {base}: change its base to {base} or close it")
    return {'url': existing['url'], 'created': False, 'base': existing.get('base'),
            **({'draft': True} if existing.get('draft') else {})}


def create_pr(folder, host, url, branch, base, title, body, draft):
    """Open a new pull or merge request of branch into base: (pr, skipped reason)."""
    if host == 'github':
        argv = ['gh', 'pr', 'create', '--base', base, '--head', branch, '--title', title,
                '--body', body] + (['--draft'] if draft else [])
    else:
        argv = ['glab', 'mr', 'create', '--source-branch', branch, '--target-branch', base,
                '--title', title, '--description', body, '--yes'] + (['--draft'] if draft else [])
    argv += repo_args(url, folder)
    # a labelled child: a kill leaves it at work, and the rerun of a journal waits for it
    code, msg = common.run_quiet(argv, cwd=folder, timeout=120, label='pr-create')
    link = re.findall(r'https?://\S+', msg or '')
    if code != 0 or not link:
        return None, 'pull request not created: ' + ((msg or '').splitlines() or ['?'])[-1][:300]
    return {'url': link[-1], 'created': True, 'draft': draft, 'base': base}, None


def open_pr(folder, url, branch, base, title, body, draft, strict=False):
    """Open (or reuse) the pull request of branch into base: (pr, skipped reason).

    The open request of branch is looked up first on both hosts (PrLookupError when that
    fails). strict (the PRs of a design) raises BaseMismatch when it goes into another base.
    """
    host, why = pr_tool(folder, url)
    if why:
        return None, why
    existing = open_pr_of(folder, host, branch, url)
    if existing:
        return reuse_pr(existing, branch, base, strict), None
    return create_pr(folder, host, url, branch, base, title, body, draft)


def mark_ready(folder, host, url):
    """Take the open request at url out of draft: None, or why it stays a draft."""
    # the URL names the repository too; glab takes only the number, so the repository is apart
    argv = ['gh', 'pr', 'ready', url] if host == 'github' else \
        ['glab', 'mr', 'update', url.rstrip('/').rsplit('/', 1)[-1], '--ready',
         '--repo', url.split('/-/')[0]]
    code, msg = common.run_quiet(argv, cwd=folder, timeout=60)
    if code == 0:
        return None
    return 'the pull request stays a draft: ' + ((msg or '').splitlines() or ['?'])[-1][:300]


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
    """
    if {'--tasks-only', '-t'} & set(meta.get('argv') or []):
        return True, 'the reviews were skipped (--tasks-only)'
    sections = [e for e in current_run(read_jsonl(sdir / 'events.jsonl')) if e.get('kind') == 'section']
    if st.get('phase') == 'finalizing' or any(e.get('phase') == 'finalizing' for e in sections):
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
        if SECTION_RE.match(line):
            tail = []
        else:
            tail.append(line)
    if 'all phases completed successfully' in tail:
        return True, 'the runner printed that all phases completed'
    phase = st.get('phase') or next((e.get('phase') for e in reversed(sections) if e.get('phase')), None)
    return False, f'the reviews did not finish (stopped in {phase})' if phase \
        else 'the reviews did not finish (no phase was seen)'


def draft_reasons(meta, st, sdir, folder, branch):
    """The reasons of the run why the pull request is a draft: a list, empty when it is ready.

    A `done` run is ready. A `stopped` run is ready when its plan has no open box, every task
    has its commit, no tracked file of the run folder is changed and the reviews finished or
    were skipped. A check that cannot read its facts is a reason too. Another status is a
    draft. `--draft` is the option of one call, so the caller adds it.
    """
    status = st.get('status') or 'unknown'
    if status == 'done':
        return []
    if status != 'stopped':
        return [f'the run is {status}']
    # the runner removes a worktree of its own (use_worktree = true) when it exits
    if common.run_quiet(['git', 'branch', '--show-current'], cwd=folder, stderr=False)[1] != branch:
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
        files, untracked = changed_files(folder)
        if files is None:
            reasons.append('cannot read the changed files of the run folder')
        else:
            tracked = [f for f in files if f not in set(untracked)]
            if tracked:
                reasons.append(f'uncommitted changes: {names(tracked)}')
    finished, detail = reviews_state(sdir, meta, st, archived)
    if not finished:
        reasons.append(detail)
    return reasons


def story_target(meta, args):
    """(flow, step id, step, epic branch) of a story run, or None for a run without a step.

    A run session of a story (its `step` in session.json) or `--step` makes publish a story
    publish: the base is the recorded integration branch, never another branch.
    """
    sid = step_id(getattr(args, 'step', None))
    if meta.get('step') is not None:
        if sid is not None and sid != step_id(meta['step']):
            die(f"the session belongs to story {meta['step']}, not to story {sid}")
        sid = step_id(meta['step'])
    if sid is None:
        return None
    flow = meta.get('flow')
    info = load_flow(flow)
    if info is None:
        die(f'flow {flow} has no flow.json: a story publish needs the flow of its design')
    step = (info.get('steps') or {}).get(sid)
    if step is None:
        die(f'flow {flow} has no story {sid}')
    if step.get('state') == 'done':
        die(f'story {sid} is done (merged): nothing more to publish; put new work into another '
            'story or a new flow')
    epic = (info.get('epic') or {}).get('branch')
    if not epic:
        die(f'flow {flow} has no integration branch: run design start first')
    if branch_owner(info['repo'], epic) != flow:
        die(f'the branch {epic} is not the one that flow {flow} made (it was deleted, or made '
            'again): start a new flow for the remaining work')
    if args.base and args.base != epic:
        die(f'story {sid} goes into the integration branch {epic}, not into {args.base}')
    if (args.mode or 'pr') != 'pr':
        die(f'story {sid} needs a pull request into {epic}: design merge merges only a '
            'published story, so --mode push or off is for a single plan only')
    return flow, sid, step, epic


def cmd_publish(args):
    """publish RUN_SESSION; with --worker it renews that worker's lease while it pushes."""
    meta = read_json(session_dir(args.session) / 'session.json', {}) or {}
    with with_lease(args, meta.get('flow'), 'publish'):
        publish_run(args)


def publish_run(args):
    """Push the run's branch and open (or reuse) a pull request against its base branch.

    The operation lock comes first: flows/<flow>/ops/publish-<sid>.lock for a story (then its
    story publish lock), sessions/<id>/ops/publish.lock for a single run.
    """
    sdir = session_dir(args.session)
    meta = read_json(sdir / 'session.json', {}) or {}
    st = read_json(sdir / 'state.json', {}) or {}
    if meta.get('kind') != 'run':
        die('publish takes a run session')
    story = story_target(meta, args)
    ops = journal.ops_dir(flow=story[0]) if story else journal.ops_dir(sdir=sdir)
    try:
        with journal.op_lock(ops, 'publish', story[1] if story else None):
            if not story:
                return push_run(args, sdir, meta, st, None, ops)
            with publish_lock(story[0], story[1]):  # read all again: a merge can end meanwhile
                st = read_json(sdir / 'state.json', {}) or {}
                push_run(args, sdir, meta, st, story_target(meta, args), ops)
    except (common.LockTimeout, journal.JournalError) as exc:  # OrphanRunning of a step
        die(str(exc))


class PushFailed(Exception):
    """git push failed: the publish ends with the reason, and a new run starts again."""


def branch_tip(folder, branch):
    code, out = common.run_quiet(['git', 'rev-parse', '--verify', '-q', f'refs/heads/{branch}'],
                                 cwd=folder)
    return out if code == 0 and out else None


def backlog_commit(folder, branch, before):
    """The backlog commit that a publish made on top of before: the data of its backlog step
    ({'backlog', 'tip'}), or None when the branch has not exactly that one commit more."""
    if not before:
        return None
    code, out = common.run_quiet(['git', 'rev-list', '--parents', f'{before}..refs/heads/{branch}'],
                                 cwd=folder)
    lines = out.splitlines() if code == 0 and out else []
    if len(lines) != 1 or lines[0].split()[1:] != [before]:
        return None
    sha = lines[0].split()[0]
    _, subject = common.run_quiet(['git', 'log', '-1', '--format=%s', sha], cwd=folder)
    if not (subject or '').startswith('docs(backlog): '):
        return None
    _, files = common.run_quiet(['git', 'show', '--name-only', '--format=', sha], cwd=folder)
    return {'backlog': {'files': sorted((files or '').split('\n')) if files else [],
                        'commit': sha, 'message': subject}, 'tip': sha}


def known_tip(old, folder, branch, tip):
    """True when tip is the branch tip before or after the backlog step of the older run."""
    mark = old.mark('backlog')
    if mark:
        return tip == (mark.get('data') or {}).get('tip')
    return tip == old.data.get('tip') or \
        (backlog_commit(folder, branch, old.data.get('tip')) or {}).get('tip') == tip


def settle_older(sdir, old):
    """reconcile of a publish: log what an older run did before a new run replaces it (the tip
    or the options changed meanwhile). The new run pushes and reuses what is still needed."""
    data = {name: (old.mark(name) or {}).get('data') or {} for name in old.marked}
    pushed = data.get('push', {}).get('sha')
    url = (data.get('pull-request', {}).get('pr') or {}).get('url')
    log_decision(sdir, kind='decision', by='autopilot', op_id=old.op_id, superseded=old.marked,
                 text=(f"A stopped publish of {(old.params or {}).get('branch')} is replaced "
                       f"(done: {', '.join(old.marked)})"
                       + (f'; it pushed {pushed[:12]}' if pushed else '')
                       + (f'; its pull request: {url}' if url else '')),
                 reason='the branch tip or the publish options changed after it stopped')


def log_backlog(sdir, op_id, done, branch):
    """Log the backlog commit of a publish once: a rerun finds the line by its op_id and its
    commit (None when the commit failed)."""
    commit = done.get('commit')
    if any(d.get('op_id') == op_id and 'backlog' in d and d['backlog'] == commit
           for d in common.read_jsonl(sdir / 'decisions.jsonl')):
        return
    log_decision(sdir, kind='decision', by='autopilot', op_id=op_id, backlog=commit,
                 text=(f"committed {len(done['files'])} backlog file(s) on {branch}: "
                       f"{done['message']}") if commit else
                 f"did not commit {len(done['files'])} backlog file(s): {done['error']}",
                 reason='publish commits the backlog files of the flow before the push')


def push_run(args, sdir, meta, st, story, ops):
    """The publish itself: one journaled operation (kind publish, PUBLISH_STEPS) in ops.

    params are the branch, the mode and the base. The branch tip is data: a rerun continues the
    journal when the tip is the one before or after its backlog commit; any other tip makes a
    new run (settle_older logs what the older one did). A story holds its publish lock.
    """
    mode = args.mode or 'pr'
    branch, folder, base, base_why = run_work(meta)
    if story:
        base, base_why = story[3], f'the integration branch of the epic (story {story[1]})'
        if story[2].get('branch') and story[2]['branch'] != branch:
            die(f"story {story[1]} works on {story[2]['branch']}, but this run is on {branch}")
        if story[2].get('worktree') and not same_path(story[2]['worktree'], folder):
            folder = story[2]['worktree']
    elif args.base:
        base, base_why = args.base, 'chosen with --base'
    out = {'branch': branch, 'folder': folder, 'base': base, 'base_why': base_why,
           'mode': mode, 'pushed': False, 'pr': None, 'skipped': None, 'backlog': None}
    if story:
        out['step'] = story[1]
    j, local, reasons = None, None, []

    def record(skipped):
        """The flow record (again: prepare dropped the request) and the decision line, which
        carries op_id and the result: a rerun, also after the journal is gone, logs no second."""
        url = (out['pr'] or {}).get('url')
        if story and out['pushed']:
            try:  # no request now: an older one must not make the new commit mergeable
                record_step(story[0], story[1], drop=() if url else ('pr',),
                            published_sha=out.get('published_sha'), pr=url, session=sdir.name,
                            published_session=sdir.name,
                            published_status=st.get('status') or 'unknown',
                            published=common.now())
            except (FlowError, common.LockTimeout) as exc:
                die(f'published, but could not record it in flow.json: {exc}')
        draft = bool((out['pr'] or {}).get('draft'))  # the state of the request, not the decision
        because = '; '.join(reasons) if draft else ''
        text = (f"Opened {'draft ' if draft else ''}pull request {out['pr']['url']} "
                f"({branch} into {base})" + (f' as a draft because: {because}' if because else '')
                if out['pr'] and out['pr'].get('created')
                else f"Updated pull request {out['pr']['url']}"
                + (f' (a draft because: {because})' if because else '')
                if out['pr']
                else f'Pushed {branch} to {out.get("remote")}' if out['pushed']
                else f'Did not publish {branch}')
        if j and logged(skipped):
            return {'logged': 'found'}
        log_decision(sdir, kind='decision', by='autopilot', text=text,
                     reason=skipped or (f'publish mode {mode}; base: {base_why}'),
                     **({'op_id': j.op_id, 'result': result_id(skipped)} if j else {}))
        return {'logged': True}

    def result_id(skipped):
        return journal.digest(local if out['pushed'] else None, (out['pr'] or {}).get('url'),
                              st.get('status'), skipped, reasons)

    def logged(skipped):
        """True when the last result line of this operation is this result."""
        mine = [d for d in common.read_jsonl(sdir / 'decisions.jsonl')
                if d.get('op_id') == j.op_id and 'result' in d]
        return bool(mine) and mine[-1]['result'] == result_id(skipped)

    def finish(skipped=None, **extra):
        out.update(extra, skipped=skipped)
        if j is None:  # stopped before any change: nothing to journal
            record(skipped)
            return emit(out)
        j.step('record', lambda: record(skipped))
        resumed = j.resumed
        j.finish()
        emit(dict(out, resumed=True) if resumed else out)

    def git(*argv, timeout=60):
        return common.run_quiet(['git', *argv], cwd=folder, timeout=timeout)

    body = None
    if mode == 'pr' and args.body_file:  # before any change: a bad file stops the publish
        try:
            body = Path(args.body_file).read_text(encoding='utf-8')
        except (OSError, UnicodeError) as exc:
            die(f'cannot read --body-file: {exc}')
    if mode == 'off':
        return finish('publish --mode off: the user asked to keep the branch local')
    tip = branch_tip(meta['repo'], branch)
    if not tip:
        return finish(f'the run made no branch {branch}')
    if branch == base:
        return finish(f'the run worked on {base} itself: nothing to compare')
    try:
        j = journal.begin(ops, 'publish', story[1] if story else None,
                          params={'branch': branch, 'mode': mode, 'base': base},
                          steps=PUBLISH_STEPS, data={'tip': tip},
                          reconcile=lambda old: settle_older(sdir, old),
                          resume=lambda old: known_tip(old, folder, branch, tip))
    except journal.JournalError as exc:
        die(str(exc))
    done = j.step('backlog', lambda: {'backlog': publish_backlog(meta, branch, folder),
                                      'tip': branch_tip(folder, branch)},
                  check=lambda: backlog_commit(folder, branch, j.data.get('tip')))
    out['backlog'], local = done['backlog'], done['tip']
    if out['backlog']:
        log_backlog(sdir, j.op_id, out['backlog'], branch)
    _, ahead = git('rev-list', '--count', f'{base}..{local}')
    out['commits'] = int(ahead) if (ahead or '').isdigit() else None
    if not out['commits']:
        return finish(f'{branch} has no commits ahead of {base}')
    out['uncommitted'] = porcelain_paths(folder)
    if mode == 'pr':
        # Decided once per journal run, after the backlog commit: a rerun reads the stored list,
        # so a commit of the user between two runs changes neither the draft nor result_id.
        # The journal of a story can meet another run of the same tip: that run decides again.
        # --draft is the option of this call, so it is added live, not stored.
        decided = [sdir.name, st.get('status'), st.get('ended')]
        if j.data.get('decided') != decided:
            j.store(reasons=draft_reasons(meta, st, sdir, folder, branch), decided=decided)
        reasons = (['--draft was set'] if args.draft else []) + j.data['reasons']
        out['draft_reasons'] = reasons
    # a story goes to the remote of its epic, also when another remote was added later
    recorded_remote = (load_flow(story[0])['epic'].get('remote')) if story else None
    remote, url = git_remote(folder, recorded_remote)
    out['remote'] = remote
    if not remote:
        return finish('the repository has no git remote')
    base_sha = remote_sha(folder, remote, base) if story else 'unused'
    if base_sha is None:
        die(f'cannot read the branches of {remote}: check the network and the login, then '
            'publish again')
    if not base_sha:
        die(f'the integration branch {base} is not on {remote}: a story pull request goes '
            f'only into it; push it (git push -u {remote} {base}) and publish again')
    # a story pushes the commit that it records, also when the branch advances meanwhile
    refspec = f'{local}:refs/heads/{branch}' if story else f'{branch}:{branch}'

    def drop_pr():
        # The push can reach the remote and then stop at any point: from here, an older commit
        # must not be mergeable. The record step records the request again.
        try:
            record_step(story[0], story[1], drop=('pr',))
        except (FlowError, common.LockTimeout) as exc:
            die(f'cannot record the publish in flow.json: {exc}')
        return {}

    j.step('prepare', drop_pr if story else dict)

    def push():
        with git_guard(None if story else meta.get('flow'))():
            code, msg = git('push', '-u', remote, refspec, timeout=300)
        if code != 0:
            raise PushFailed('git push failed (never forced): ' + (msg or '').splitlines()[-1][:300])
        return {'sha': local}

    def on_remote():
        there = remote_sha(folder, remote, branch)
        if there is None:  # unclear: never push again blindly
            die(f'cannot read the branches of {remote}: check the network and the login, then '
                'publish again')
        return {'sha': local} if there == local else None

    try:
        j.step('push', push, check=on_remote)
    except PushFailed as exc:
        return finish(str(exc))
    except common.LockTimeout as exc:
        die(str(exc))

    def record_push():
        if not story:
            return {}
        git('branch', f'--set-upstream-to={remote}/{branch}', branch)  # -u needs a branch name
        try:  # kept also when the pull request step stops the publish
            record_step(story[0], story[1], published_sha=local, session=sdir.name)
        except (FlowError, common.LockTimeout) as exc:
            die(f'pushed, but could not record it in flow.json: {exc}')
        return {'published_sha': local}

    j.step('record-push', record_push)
    out['pushed'] = True
    if story:  # the commit this publish pushed, not a later push: design merge merges it
        out['published_sha'] = local
    if mode != 'pr':
        return finish()
    if not story:
        if remote_sha(folder, remote, base) == '':
            default = (default_branch(meta['repo']) or '').removeprefix('origin/')
            base, base_why = default, f'{out["base"]} is not on {remote}: the default branch'
            out.update(base=base, base_why=base_why)
    title = args.title or pr_title(st.get('plan_file') or meta['target'], branch)
    draft = bool(reasons)
    if body is None and story:
        body = (f"Story {story[1]} of the epic `{meta.get('design') or 'design'}`: "
                f'implements `{Path(meta["target"]).name}` (autopilot run {sdir.name}).\n')
    elif body is None:
        body = f'Implements `{Path(meta["target"]).name}` (autopilot run {sdir.name}).\n'
    if draft:
        body = body.rstrip('\n') + '\n\nDraft because:\n' + ''.join(f'- {r}\n' for r in reasons)
    host, why = pr_tool(folder, url)

    def find_pr():
        """The open request of the branch, reused; one that an earlier run of this operation
        created (the journal holds its intent) counts as created by it."""
        existing = None if why else open_pr_of(folder, host, branch, url)
        if not existing:
            return None
        pr, skipped = reuse_pr(existing, branch, base, strict=bool(story)), None
        if j.data.get('pr_create'):
            return {'pr': dict(pr, created=True, draft=bool(existing.get('draft'))),
                    'skipped': None}
        if story and not draft and pr.get('draft'):  # opened by an unfinished run
            skipped = mark_ready(folder, host, pr['url'])
            pr['draft'] = bool(skipped)
        return {'pr': pr, 'skipped': skipped}

    def create():
        if why:
            return {'pr': None, 'skipped': why}
        j.store(pr_create=True)  # the intent: a rerun that finds the request knows it is ours
        pr, skipped = create_pr(folder, host, url, branch, base, title, body, draft)
        return {'pr': pr, 'skipped': skipped}

    try:
        made = j.step('pull-request', create, check=find_pr)
    except (BaseMismatch, PrLookupError) as exc:
        die(str(exc))
    return finish(made['skipped'], pr=made['pr'])
