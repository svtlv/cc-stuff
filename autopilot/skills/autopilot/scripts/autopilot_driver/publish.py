"""Push the run branch and open its pull or merge request (publish); the pull request helpers."""
import contextlib
import json
import re
import shutil
from pathlib import Path

from . import common, guard, journal, simplestory
from .common import die, emit, log_decision, read_json, session_dir
from .readiness import branch_tip, draft_reasons
from .worktree import branch_owner, porcelain_paths, without_runner
from .place import default_branch, pr_title, run_work
from .backlog import publish_backlog, same_path
from .flowdone import close_run
from .flows import FlowError, STOP_STATES, edit_flow, load_flow, record_step, step_id, with_lease
from .gitlock import git_guard, publish_lock
from .remotes import git_remote, remote_host, remote_sha, repo_args, safe_url

TOOLS = {'github': 'gh', 'gitlab': 'glab'}
# the result line that record() of push_run logs
RESULT_RE = re.compile(r'(Opened (draft )?|Updated )pull request|Pushed |Did not publish')
PUBLISH_STEPS = ('backlog', 'prepare', 'push', 'record-push', 'pull-request', 'record')
NO_PR = ('pr', 'pr_skipped')  # the story fields that a publish with no request removes
NO_TOOL = 'no-tool'  # the story field `pr_skipped`: no request tool for the host (no gh or glab)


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


def ended_publish(sdir):
    """What the last publish of a done run with no story gave, from the log of its session: {'pr',
    'pushed', 'skipped'}. None when there was none, or when the user must repeat it. Only a
    publish with a request is in flow.json too (`record_simple`)."""
    found = [d for d in common.read_jsonl(Path(sdir) / 'decisions.jsonl')
             if d.get('by') == 'autopilot' and RESULT_RE.match(d.get('text') or '')]
    return found[-1].get('published') if found else None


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


def record_simple(flow, **published):
    """Record the pull request of a simple flow in flow.json (`publish`): flow cleanup asks for
    its state. A complex flow and a flow without flow.json record nothing."""
    info = load_flow(flow)
    if info is None or info.get('kind') == 'complex':
        return
    try:
        with edit_flow(flow) as info:
            info['publish'] = published
    except (FlowError, common.LockTimeout) as exc:
        die(f'published, but could not record it in flow.json: {exc}')


class PushFailed(Exception):
    """git push failed: the publish ends with the reason, and a new run starts again."""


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
                 reason='the branch tip, the publish options or the run changed after it stopped')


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
    journal when the tip is the one before or after its backlog commit. Another tip, or a story
    journal that recorded another run, makes a new run: settle_older logs the older one.
    """
    if not story and meta.get('flow'):  # what the user chose in the chat: flow publish-choice
        choice = (load_flow(meta['flow']) or {}).get('publish_choice') or {}
        args.mode = args.mode or choice.get('mode')
        args.draft = args.draft or bool(choice.get('draft'))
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
    j, local, reasons, no_tool = None, None, [], False
    newer = {}  # the cache of `replaced`

    def ends_flow(complete):
        """True for the publish of a done run with no story: it ends its simple flow (flowdone). A
        publish that the user must repeat (complete False) does not."""
        return complete and not story and st.get('status') == 'done' and not replaced()

    def replaced(fresh=False):
        """True when a newer run of the simple flow started after this one: the older run ends
        nothing (its record is no end), and the conductor follows the newer run. The answer is
        cached; fresh looks again (inside the flow lock of the close: a newer session with no
        supervisor yet is no live session)."""
        flow = meta.get('flow')
        if not flow or (newer.get('found') is not None and not fresh):
            return bool(newer.get('found'))
        metas = guard.session_metas()
        oldest = guard.age_key(sdir.name, metas.get(sdir.name))
        newer['found'] = any(
            m.get('flow') == flow and m.get('kind') == 'run' and simplestory.of_story(m, simplestory.SIMPLE_ID)
            and guard.age_key(n, m) > oldest for n, m in metas.items())
        return newer['found']

    def record(skipped, complete):
        """The flow record (again: prepare dropped the request) and the decision line, which
        carries op_id and the result: a rerun, also after the journal is gone, logs no second.
        `published` in the line of a done run tells that its publish ended (`ended_publish`)."""
        url = (out['pr'] or {}).get('url')
        if story and out['pushed']:
            try:  # no request now: an older one must not make the new commit mergeable
                record_step(story[0], story[1], published_sha=out.get('published_sha'), pr=url,
                            drop=('pr_skipped',) if url else ('pr',) if no_tool else NO_PR,
                            pr_skipped=NO_TOOL if no_tool else None, session=sdir.name,
                            published_session=sdir.name,
                            published_status=st.get('status') or 'unknown',
                            published=common.now())
            except (FlowError, common.LockTimeout) as exc:
                die(f'published, but could not record it in flow.json: {exc}')
        elif url:
            record_simple(meta.get('flow'), pr=url, branch=branch, base=base,
                          remote=out.get('remote'), session=sdir.name,
                          done=st.get('status') == 'done' and not replaced())  # a draft of a failed run ends nothing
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
                     **({'published': {'pr': url, 'pushed': out['pushed'], 'skipped': skipped}}
                        if ends_flow(complete) else {}),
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

    def end_flow(complete):
        if ends_flow(complete):
            try:
                out['flow_done'] = close_run(meta.get('flow'), unless=lambda: replaced(fresh=True))
            except (FlowError, common.LockTimeout) as exc:
                die(f'published, but could not record it in flow.json: {exc}')

    def finish(skipped=None, note=None, complete=True, **extra):
        # note shows as skipped, outside result_id: a rerun has none and must find the old line
        out.update(extra, skipped=skipped or note)
        if j is None:  # stopped before any change: nothing to journal
            record(skipped, complete)
            end_flow(complete)
            return emit(out)
        recorded = j.mark('record')
        j.step('record', lambda: record(skipped, complete))
        if recorded:  # stopped at the end: the request can be closed or replaced since then
            record(skipped, complete)
        end_flow(complete)  # before the journal ends: a rerun after a kill does it too
        resumed = j.resumed
        j.finish()
        emit(dict(out, resumed=True) if resumed else out)

    def git(*argv, timeout=60, label=None):
        return common.run_quiet(['git', *argv], cwd=folder, timeout=timeout, label=label)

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
    decided = [sdir.name, st.get('status'), st.get('ended')]  # the run that decides on a draft
    try:
        j = journal.begin(ops, 'publish', story[1] if story else None,
                          params={'branch': branch, 'mode': mode, 'base': base},
                          steps=PUBLISH_STEPS,
                          data={'tip': tip, 'asked': {'title': args.title, 'draft': args.draft,
                                                      'body': body}},
                          reconcile=lambda old: settle_older(sdir, old),
                          resume=lambda old: known_tip(old, folder, branch, tip) and (
                              not (story and old.mark('record'))
                              or old.data.get('decided') == decided))
    except journal.JournalError as exc:
        die(str(exc))
    # a rerun without these flags (the command of flow recover) keeps those of the first run
    asked = j.data.get('asked') or {}
    body = asked.get('body') if body is None else body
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
    out['uncommitted'] = without_runner(porcelain_paths(folder))
    if mode == 'pr':
        # Decided once per run, after the backlog commit, so a later commit of the user changes
        # neither the draft nor result_id. --draft is no reason of the run: it is added live.
        if j.data.get('decided') != decided:
            # A newer run of the flow can have moved the branch after the conductor chose this
            # run: its commits are not checked by this run, so the request stays a draft.
            j.store(reasons=draft_reasons(meta, st, sdir, folder, branch, local)
                    + (['a newer run of the flow started: its commits are not checked']
                       if replaced(fresh=True) else []),
                    decided=decided)
        drafted = args.draft or asked.get('draft')
        reasons = (['--draft was set'] if drafted else []) + j.data['reasons']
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
    refspec = f'{local}:refs/heads/{branch}'  # the checked commit, also when the branch advances

    def drop_pr():
        # The push can reach the remote and then stop at any point: from here, an older commit
        # must not be mergeable. The record step records the request again.
        try:
            record_step(story[0], story[1], drop=NO_PR)
        except (FlowError, common.LockTimeout) as exc:
            die(f'cannot record the publish in flow.json: {exc}')
        return {}

    j.step('prepare', drop_pr if story else dict)

    @contextlib.contextmanager
    def held():
        """The Git lock of a remote write of a run with no story. `guard_stop` (the conductor): a
        stopping or stopped flow writes nothing. `flow stop` ends only when no command holds the
        lock, so a write that passed this check ends before the flow is `stopped`."""
        with git_guard(None if story else meta.get('flow'))():
            if getattr(args, 'guard_stop', False) and not story and meta.get('flow') \
                    and (load_flow(meta['flow']) or {}).get('state') in STOP_STATES:
                die(f"flow {meta['flow']} is stopping or stopped (flow stop): no remote write")
            yield

    def push():
        with held():
            # a labelled child: a kill leaves it at work, and the journal stores its pid
            code, msg = git('push', '-u', remote, refspec, timeout=300, label='git-push')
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
        return finish(str(exc), complete=False)
    except common.LockTimeout as exc:
        die(str(exc))

    def record_push():
        git('branch', f'--set-upstream-to={remote}/{branch}', branch)  # -u needs a branch name
        if not story:
            return {}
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
    title = args.title or asked.get('title') \
        or pr_title(st.get('plan_file') or meta['target'], branch)
    draft = bool(reasons)
    if body is None and story:
        body = (f"Story {story[1]} of the epic `{meta.get('design') or 'design'}`: "
                f'implements `{Path(meta["target"]).name}` (autopilot run {sdir.name}).\n')
    elif body is None:
        body = f'Implements `{Path(meta["target"]).name}` (autopilot run {sdir.name}).\n'
    if draft:
        body = body.rstrip('\n') + '\n\nDraft because:\n' + ''.join(f'- {r}\n' for r in reasons)
    host, why = pr_tool(folder, url)
    no_tool = bool(why)

    def find_pr():
        """The open request of the branch, reused; one that an earlier run of this operation
        created (the journal holds its intent) counts as created by it."""
        existing = None if why else open_pr_of(folder, host, branch, url)
        if not existing:
            return None
        pr = reuse_pr(existing, branch, base, strict=bool(story))
        if j.data.get('pr_create'):
            pr = dict(pr, created=True, draft=bool(existing.get('draft')))
        return {'pr': pr, 'skipped': None}

    def create():
        if why:
            return {'pr': None, 'skipped': why}
        with held():
            j.store(pr_create=True)  # the intent: a rerun that finds the request knows it is ours
            pr, skipped = create_pr(folder, host, url, branch, base, title, body, draft)
        return {'pr': pr, 'skipped': skipped}

    stored = j.mark('pull-request') is not None
    try:
        made = j.step('pull-request', create, check=find_pr)
        if stored and made['pr'] and not why:  # it can be closed or have a new base by now
            first = made['pr']['url']
            made = find_pr() or {'pr': None,
                                 'skipped': f'{first} is not open any more: publish again'}
            if made['pr'] and made['pr']['url'] != first:
                made['pr']['created'] = False  # a replacement that this publish did not open
    except BaseMismatch as exc:  # only a story: an older record must not stay mergeable
        drop_pr()
        die(str(exc))
    except PrLookupError as exc:
        die(str(exc))
    pr, skipped, note = made['pr'], made['skipped'], None
    # after the step: a draft of an older run, also one that the journal stored, becomes ready
    if story and not draft and pr and pr.get('draft'):
        skipped = mark_ready(folder, host, pr['url'])
        pr = dict(pr, draft=bool(skipped))
    if reasons and pr and pr.get('created') and pr.get('draft'):
        note = 'opened as a draft: ' + '; '.join(reasons)
    return finish(skipped, note=note, complete=bool(pr or why), pr=pr)
