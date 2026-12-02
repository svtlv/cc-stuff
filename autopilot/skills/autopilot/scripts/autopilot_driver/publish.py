"""Push the run branch and open its pull or merge request (publish); the pull request helpers."""
import json
import re
import shutil
from pathlib import Path
from urllib.parse import urlsplit

from . import common
from .common import die, emit, log_decision, read_json, session_dir
from .worktree import porcelain_paths
from .place import default_branch, pr_title, run_work
from .backlog import publish_backlog, same_path
from .flows import FlowError, load_flow, record_step, step_id, with_lease

TOOLS = {'github': 'gh', 'gitlab': 'glab'}


class BaseMismatch(ValueError):
    """An open pull request of the head branch goes into another base than the recorded one."""


def remote_host(url):
    url = url or ''
    if 'github' in url:
        return 'github'
    if 'gitlab' in url:
        return 'gitlab'
    return None


def url_hostname(url):
    """The host name of a remote URL: https://, ssh:// or scp-like git@host:path."""
    url = (url or '').strip()
    if '://' in url:
        return urlsplit(url).hostname
    m = re.match(r'^(?:[^@/]+@)?([^:/]+):', url)
    return m.group(1) if m else None


def git_remote(folder):
    """(remote name, its URL): origin when it exists, else the first remote; (None, None)."""
    _, remotes = common.run_quiet(['git', 'remote'], cwd=folder)
    remotes = (remotes or '').split()
    remote = 'origin' if 'origin' in remotes else (remotes[0] if remotes else None)
    if not remote:
        return None, None
    _, url = common.run_quiet(['git', 'config', '--get', f'remote.{remote}.url'], cwd=folder)
    return remote, url


def remote_sha(folder, remote, branch):
    """The commit of branch on the remote, '' when the remote has no such branch, None on error."""
    code, out = common.run_quiet(['git', 'ls-remote', '--heads', remote, f'refs/heads/{branch}'],
                                 cwd=folder, timeout=60)
    if code != 0:
        return None
    return (out or '').split()[0] if (out or '').strip() else ''


def open_pr_of(folder, host, branch):
    """The open pull or merge request of branch: {'url', 'base'}, or None."""
    if host == 'github':
        argv = ['gh', 'pr', 'view', branch, '--json', 'url,state,baseRefName']
    else:
        argv = ['glab', 'mr', 'view', branch, '--output', 'json']
    code, view = common.run_quiet(argv, cwd=folder, timeout=60)
    try:
        found = json.loads(view) if code == 0 else None
    except ValueError:
        found = None
    if not isinstance(found, dict):
        return None
    if host == 'github' and found.get('state') == 'OPEN':
        return {'url': found.get('url'), 'base': found.get('baseRefName')}
    if host == 'gitlab' and found.get('state') == 'opened':
        return {'url': found.get('web_url'), 'base': found.get('target_branch')}
    return None


def open_pr(folder, url, branch, base, title, body, draft, strict=False):
    """Open (or reuse) the pull request of branch into base: (pr, skipped reason).

    strict (the PRs of a design): look up an open request on GitLab too, and raise
    BaseMismatch when an open request of branch goes into another base.
    """
    host = remote_host(url)
    tool = TOOLS.get(host)
    if not tool or not shutil.which(tool):
        return None, (f'pushed only: install and log in to {tool} to open the pull request'
                      if tool else f'pushed only: no pull request support for {url}')
    if host == 'github' or strict:
        existing = open_pr_of(folder, host, branch)
        if existing and strict and existing.get('base') != base:
            raise BaseMismatch(
                f"the open pull request {existing.get('url')} of {branch} goes into "
                f"{existing.get('base')}, not into {base}: change its base to {base} or close it")
        if existing:
            return {'url': existing['url'], 'created': False, 'base': existing.get('base')}, None
    if host == 'github':
        argv = ['gh', 'pr', 'create', '--base', base, '--head', branch, '--title', title,
                '--body', body] + (['--draft'] if draft else [])
    else:
        argv = ['glab', 'mr', 'create', '--source-branch', branch, '--target-branch', base,
                '--title', title, '--description', body, '--yes'] + (['--draft'] if draft else [])
    code, msg = common.run_quiet(argv, cwd=folder, timeout=120)
    link = re.findall(r'https?://\S+', msg or '')
    if code != 0 or not link:
        return None, 'pull request not created: ' + ((msg or '').splitlines() or ['?'])[-1][:300]
    return {'url': link[-1], 'created': True, 'draft': draft, 'base': base}, None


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
    epic = (info.get('epic') or {}).get('branch')
    if not epic:
        die(f'flow {flow} has no integration branch: run design start first')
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
    """Push the run's branch and open (or reuse) a pull request against its base branch."""
    sdir = session_dir(args.session)
    meta = read_json(sdir / 'session.json', {}) or {}
    st = read_json(sdir / 'state.json', {}) or {}
    if meta.get('kind') != 'run':
        die('publish takes a run session')
    story = story_target(meta, args)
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

    def finish(skipped=None, **extra):
        out.update(extra, skipped=skipped)
        text = (f"Opened pull request {out['pr']['url']} ({branch} into {base})"
                if out['pr'] and out['pr'].get('created')
                else f"Updated pull request {out['pr']['url']}" if out['pr']
                else f'Pushed {branch} to {out.get("remote")}' if out['pushed']
                else f'Did not publish {branch}')
        log_decision(sdir, kind='decision', by='autopilot', text=text,
                     reason=skipped or (f'publish mode {mode}; base: {base_why}'))
        if story and out['pushed']:
            try:
                record_step(story[0], story[1], published_sha=out.get('published_sha'),
                            pr=(out['pr'] or {}).get('url'), session=sdir.name,
                            published=common.now())
            except (FlowError, common.LockTimeout) as exc:
                die(f'published, but could not record it in flow.json: {exc}')
        emit(out)

    def git(*argv, timeout=60):
        return common.run_quiet(['git', *argv], cwd=folder, timeout=timeout)

    if mode == 'off':
        return finish('publish --mode off: the user asked to keep the branch local')
    if common.run_quiet(['git', 'rev-parse', '--verify', '-q', f'refs/heads/{branch}'],
                        cwd=meta['repo'])[0] != 0:
        return finish(f'the run made no branch {branch}')
    if branch == base:
        return finish(f'the run worked on {base} itself: nothing to compare')
    out['backlog'] = publish_backlog(meta, branch, folder)
    if out['backlog']:
        done = out['backlog']
        log_decision(sdir, kind='decision', by='autopilot',
                     text=(f"committed {len(done['files'])} backlog file(s) on {branch}: "
                           f"{done['message']}") if done['commit'] else
                     f"did not commit {len(done['files'])} backlog file(s): {done['error']}",
                     reason='publish commits the backlog files of the flow before the push')
    _, ahead = git('rev-list', '--count', f'{base}..{branch}')
    out['commits'] = int(ahead) if (ahead or '').isdigit() else None
    if not out['commits']:
        return finish(f'{branch} has no commits ahead of {base}')
    out['uncommitted'] = porcelain_paths(folder)
    remote, url = git_remote(folder)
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
    _, local = git('rev-parse', f'refs/heads/{branch}')
    code, msg = git('push', '-u', remote, f'{branch}:{branch}', timeout=300)
    if code != 0:
        return finish('git push failed (never forced): ' + (msg or '').splitlines()[-1][:300])
    out['pushed'] = True
    if story:  # the commit on the remote now: design merge merges exactly this one
        out['published_sha'] = remote_sha(folder, remote, branch) or local
    if mode != 'pr':
        return finish()
    if not story:
        code, heads = git('ls-remote', '--heads', remote, base, timeout=60)
        if code == 0 and not (heads or '').strip():
            default = (default_branch(meta['repo']) or '').removeprefix('origin/')
            base, base_why = default, f'{out["base"]} is not on {remote}: the default branch'
            out.update(base=base, base_why=base_why)
    title = args.title or pr_title(st.get('plan_file') or meta['target'], branch)
    draft = args.draft or st.get('status') != 'done'
    if args.body_file:
        body = Path(args.body_file).read_text(encoding='utf-8')
    elif story:
        body = (f"Story {story[1]} of the epic `{meta.get('design') or 'design'}`: "
                f'implements `{Path(meta["target"]).name}` (autopilot run {sdir.name}).\n')
    else:
        body = f'Implements `{Path(meta["target"]).name}` (autopilot run {sdir.name}).\n'
    try:
        pr, skipped = open_pr(folder, url, branch, base, title, body, draft, strict=bool(story))
    except BaseMismatch as exc:  # only a story (strict) checks the base of an open request
        try:
            record_step(story[0], story[1], published_sha=out.get('published_sha'),
                        session=sdir.name)
        except (FlowError, common.LockTimeout):
            pass  # the base mismatch is the error to show
        die(str(exc))
    return finish(skipped, pr=pr)
