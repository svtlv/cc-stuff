"""Push the run branch and open its pull or merge request (publish); the pull request helpers."""
import json
import os
import re
import secrets
import shutil
from pathlib import Path
from urllib.parse import unquote, urlsplit

from . import common
from .common import die, emit, log_decision, read_json, session_dir
from .worktree import branch_owner, porcelain_paths
from .place import default_branch, pr_title, run_work
from .backlog import publish_backlog, same_path
from .flows import FlowError, load_flow, record_step, step_id, with_lease
from .gitlock import publish_lock

TOOLS = {'github': 'gh', 'gitlab': 'glab'}


class BaseMismatch(ValueError):
    """An open pull request of the head branch goes into another base than the recorded one."""


def remote_host(url, folder=None):
    """'github', 'gitlab' or None, by the host name only, never by the project path.

    The real host of an SSH alias wins over the name in the URL.
    """
    names = (url_hostname(repo_url(url, folder)), url_hostname(url))
    return next((host for name in names for host in ('github', 'gitlab') if host in (name or '')),
                None)


def url_hostname(url):
    """The host name of a remote URL: https://, ssh:// or scp-like git@host:path."""
    url = (url or '').strip()
    if '://' in url:
        return urlsplit(url).hostname
    parts = scp_parts(url)
    return parts[1] if parts else None


def scp_parts(url):
    """(user, host, port, path) of a short SSH URL ([user@]host:path) as Git reads it, or None.

    Brackets hold an IPv6 address or host:port; the user can be inside or outside them.
    """
    found = re.match(r'^(?:([^@/\[\]]+)@)?\[([^\]/]+)\]:(.*)$', url)
    if found:
        user, host, path = found.groups()
        inner, _, host = host.rpartition('@')
        port = re.fullmatch(r'([^:]*):(\d+)', host)
        if port:
            host = port.group(1)
        return user or inner or None, host, port and port.group(2), path
    found = re.match(r'^(?:([^@/:]+)@)?([^:/]+):(.*)$', url)
    return (found.group(1), found.group(2), None, found.group(3)) if found else None


def safe_url(url):
    """url without user, password, token and query: for messages and logs.

    An insteadOf rule can put a credential into the URL that Git expands.
    """
    if '://' not in (url or ''):
        return url
    return re.sub(r'(?<=://)[^/?#]*@', '', url).split('?')[0].split('#')[0]


def git_ssh(folder=None):
    """The argv start of the ssh that Git uses in folder.

    The order of Git: GIT_SSH_COMMAND, core.sshCommand, GIT_SSH, ssh. The first two are shell
    commands, so a Git alias runs them in the same shell as Git does.
    """
    command = os.environ.get('GIT_SSH_COMMAND')
    if not command:
        code, out = common.run_quiet(['git', 'config', '--get', 'core.sshCommand'], cwd=folder)
        command = out if code == 0 else ''
    if command:
        return ['git', '-c', f'alias.autopilot-ssh=!{command}', 'autopilot-ssh']
    return [os.environ.get('GIT_SSH') or 'ssh']


def ssh_hostname(alias, user=None, port=None, folder=None):
    """The real host of an SSH host alias (~/.ssh/config), for the destination that Git uses.

    A `Match user` rule can give another host, so the user and the port go to ssh too.
    """
    argv = git_ssh(folder) + ['-G'] + (['-p', port] if port else [])
    code, out = common.run_quiet(argv + ['--', f'{user}@{alias}' if user else alias], cwd=folder)
    found = re.search(r'^hostname (\S+)$', out or '', re.M) if code == 0 else None
    host = found.group(1) if found else alias
    return {'ssh.github.com': 'github.com', 'altssh.gitlab.com': 'gitlab.com'}.get(host, host)


def ssh_url_parts(url):
    """(user, host, port, path) of an ssh:// URL as Git reads it.

    Git decodes the whole URL before it splits it, and it keeps the case of the host.
    """
    authority, _, path = unquote(url.split('://', 1)[1]).partition('/')
    user, _, host = authority.rpartition('@')
    port = re.search(r':(\d*)$', host)
    if port:
        host = host[:port.start()]
    return user or None, host.strip('[]'), port and port.group(1), path


def url_host(host):
    """host as a URL holds it: an IPv6 address goes in brackets."""
    return f'[{host}]' if ':' in host else host


def repo_url(url, folder=None):
    """The https URL of the repository of a remote URL, for --repo; None for a local path."""
    url = (url or '').strip()
    host = url_hostname(url)
    if not host or len(host) < 2 or host.startswith('-'):  # one letter: a Windows drive
        return None
    if '://' in url:
        parts = urlsplit(url)
        if parts.scheme in ('http', 'https'):
            host, path = parts.netloc.rsplit('@', 1)[-1], parts.path
        elif 'ssh' in parts.scheme:
            user, host, port, path = ssh_url_parts(url)
            host = url_host(ssh_hostname(host, user, port, folder))
        else:
            return None
    else:
        user, host, port, path = scp_parts(url)
        host = url_host(ssh_hostname(host, user, port, folder))
    path = path.strip('/').removesuffix('.git')
    return f'https://{host}/{path}' if '/' in path else None


def repo_args(url, folder=None):
    """--repo of the pushed remote: else gh and glab use their own default repository."""
    repo = repo_url(url, folder)
    return ['--repo', repo] if repo else []


def remote_url(folder, remote, push=True):
    """The URL that Git uses for remote, '' when there is none.

    `get-url` applies insteadOf, and for a push also pushurl and pushInsteadOf.
    """
    argv = ['git', 'remote', 'get-url'] + (['--push'] if push else []) + [remote]
    code, out = common.run_quiet(argv, cwd=folder)
    return out.splitlines()[0] if code == 0 and out else ''


def git_remote(folder, recorded=None):
    """(remote name, its push URL): origin when it exists, else the first remote; (None, None).

    recorded (the remote of an epic) wins over both: its URL is '' when it was removed.
    """
    remote = recorded
    if not remote:
        _, remotes = common.run_quiet(['git', 'remote'], cwd=folder)
        remotes = (remotes or '').split()
        remote = 'origin' if 'origin' in remotes else (remotes[0] if remotes else None)
    if not remote:
        return None, None
    return remote, remote_url(folder, remote)


def git_config_env(key, value):
    """The environment that adds one config entry to a Git command (Git 2.31 or newer)."""
    count = os.environ.get('GIT_CONFIG_COUNT') or ''
    n = int(count) if count.isdigit() else 0
    return {**os.environ, 'GIT_CONFIG_COUNT': str(n + 1), f'GIT_CONFIG_KEY_{n}': key,
            f'GIT_CONFIG_VALUE_{n}': value}


def remote_sha(folder, remote, branch):
    """The commit of branch where a push to remote goes: '' without such a branch, None on error."""
    push = remote_url(folder, remote)
    env, target = None, remote
    if push and push != remote_url(folder, remote, push=False):
        # push is expanded already, and an insteadOf rule can change it again. Git expands a
        # URL only one time, so give it a placeholder that expands to push. The random part
        # keeps other rules away from it. The rule goes in the environment: push can hold a
        # password, and `-c` shows it in the process list and splits at the first `=`.
        target = f'autopilot-push-{secrets.token_hex(8)}:'
        env = git_config_env(f'url.{push}.insteadOf', target)
    ref = f'refs/heads/{branch}'
    code, out = common.run_quiet(['git', 'ls-remote', '--heads', target, ref],
                                 cwd=folder, timeout=60, env=env, stderr=False)
    if code != 0:
        return None
    # the pattern of ls-remote matches the end of a name: refs/heads/x/refs/heads/<branch> too
    lines = (line.partition('\t') for line in out.splitlines())
    return next((sha for sha, _, name in lines if name == ref), '')


def open_pr_of(folder, host, branch, url):
    """The open pull or merge request of branch: {'url', 'base', 'draft'}, or None.

    GitLab: `mr view BRANCH` also matches closed and merged requests and then needs a number,
    so the open ones come from `mr list`.
    """
    if host == 'github':
        argv = ['gh', 'pr', 'view', branch, '--json', 'url,state,baseRefName,isDraft']
    else:
        argv = ['glab', 'mr', 'list', '--source-branch', branch, '--output', 'json']
    argv += repo_args(url, folder)
    # a notice of the tool on stderr must not break the JSON
    code, view = common.run_quiet(argv, cwd=folder, timeout=60, stderr=False)
    try:
        found = json.loads(view) if code == 0 else None
    except ValueError:
        found = None
    if host == 'gitlab':  # the open requests; a fork can use the same source branch name
        found = next((m for m in found if isinstance(m, dict)
                      and m.get('source_project_id') == m.get('target_project_id')),
                     None) if isinstance(found, list) else None
    if not isinstance(found, dict):
        return None
    if host == 'github' and found.get('state') == 'OPEN':
        return {'url': found.get('url'), 'base': found.get('baseRefName'),
                'draft': bool(found.get('isDraft'))}
    if host == 'gitlab' and found.get('state') == 'opened':
        return {'url': found.get('web_url'), 'base': found.get('target_branch'),
                'draft': bool(found.get('draft') or found.get('work_in_progress'))}
    return None


def open_pr(folder, url, branch, base, title, body, draft, strict=False):
    """Open (or reuse) the pull request of branch into base: (pr, skipped reason).

    strict (the PRs of a design): look up an open request on GitLab too, and raise
    BaseMismatch when an open request of branch goes into another base.
    """
    host = remote_host(url, folder)
    tool = TOOLS.get(host)
    if not tool or not shutil.which(tool):
        return None, (f'pushed only: install and log in to {tool} to open the pull request'
                      if tool else f'pushed only: no pull request support for {safe_url(url)}')
    if host == 'github' or strict:
        existing = open_pr_of(folder, host, branch, url)
        if existing and strict and existing.get('base') != base:
            raise BaseMismatch(
                f"the open pull request {existing.get('url')} of {branch} goes into "
                f"{existing.get('base')}, not into {base}: change its base to {base} or close it")
        if existing:
            return {'url': existing['url'], 'created': False, 'base': existing.get('base'),
                    **({'draft': True} if existing.get('draft') else {})}, None
    if host == 'github':
        argv = ['gh', 'pr', 'create', '--base', base, '--head', branch, '--title', title,
                '--body', body] + (['--draft'] if draft else [])
    else:
        argv = ['glab', 'mr', 'create', '--source-branch', branch, '--target-branch', base,
                '--title', title, '--description', body, '--yes'] + (['--draft'] if draft else [])
    argv += repo_args(url, folder)
    code, msg = common.run_quiet(argv, cwd=folder, timeout=120)
    link = re.findall(r'https?://\S+', msg or '')
    if code != 0 or not link:
        return None, 'pull request not created: ' + ((msg or '').splitlines() or ['?'])[-1][:300]
    return {'url': link[-1], 'created': True, 'draft': draft, 'base': base}, None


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
    """Push the run's branch and open (or reuse) a pull request against its base branch."""
    sdir = session_dir(args.session)
    meta = read_json(sdir / 'session.json', {}) or {}
    st = read_json(sdir / 'state.json', {}) or {}
    if meta.get('kind') != 'run':
        die('publish takes a run session')
    story = story_target(meta, args)
    if not story:
        return push_run(args, sdir, meta, st, None)
    try:
        with publish_lock(story[0], story[1]):  # read all again: a merge can end meanwhile
            st = read_json(sdir / 'state.json', {}) or {}
            push_run(args, sdir, meta, st, story_target(meta, args))
    except common.LockTimeout as exc:
        die(str(exc))


def push_run(args, sdir, meta, st, story):
    """The publish itself; a story holds its publish lock until the commit is recorded."""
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
            url = (out['pr'] or {}).get('url')
            try:  # no request now: an older one must not make the new commit mergeable
                record_step(story[0], story[1], drop=() if url else ('pr',),
                            published_sha=out.get('published_sha'), pr=url, session=sdir.name,
                            published_session=sdir.name,
                            published_status=st.get('status') or 'unknown',
                            published=common.now())
            except (FlowError, common.LockTimeout) as exc:
                die(f'published, but could not record it in flow.json: {exc}')
        emit(out)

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
    # a story goes to the remote of its epic, also when another remote was added later
    recorded = (load_flow(story[0])['epic'].get('remote')) if story else None
    remote, url = git_remote(folder, recorded)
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
    # a story pushes the commit that it records, also when the branch advances meanwhile
    refspec = f'{local}:refs/heads/{branch}' if story else f'{branch}:{branch}'
    if story:
        # The push can reach the remote and then stop at any point: from here, an older commit
        # must not be mergeable. finish records the request again.
        try:
            record_step(story[0], story[1], drop=('pr',))
        except (FlowError, common.LockTimeout) as exc:
            die(f'cannot record the publish in flow.json: {exc}')
    code, msg = git('push', '-u', remote, refspec, timeout=300)
    if code != 0:
        return finish('git push failed (never forced): ' + (msg or '').splitlines()[-1][:300])
    out['pushed'] = True
    if story:  # the commit this publish pushed, not a later push: design merge merges it
        out['published_sha'] = local
        git('branch', f'--set-upstream-to={remote}/{branch}', branch)  # -u needs a branch name
        try:  # kept also when the pull request step stops the publish
            record_step(story[0], story[1], published_sha=local, session=sdir.name)
        except (FlowError, common.LockTimeout) as exc:
            die(f'pushed, but could not record it in flow.json: {exc}')
    if mode != 'pr':
        return finish()
    if not story:
        if remote_sha(folder, remote, base) == '':
            default = (default_branch(meta['repo']) or '').removeprefix('origin/')
            base, base_why = default, f'{out["base"]} is not on {remote}: the default branch'
            out.update(base=base, base_why=base_why)
    title = args.title or pr_title(st.get('plan_file') or meta['target'], branch)
    draft = args.draft or st.get('status') != 'done'
    if body is None and story:
        body = (f"Story {story[1]} of the epic `{meta.get('design') or 'design'}`: "
                f'implements `{Path(meta["target"]).name}` (autopilot run {sdir.name}).\n')
    elif body is None:
        body = f'Implements `{Path(meta["target"]).name}` (autopilot run {sdir.name}).\n'
    try:
        pr, skipped = open_pr(folder, url, branch, base, title, body, draft, strict=bool(story))
    except BaseMismatch as exc:  # only a story (strict) checks the base of an open request
        die(str(exc))
    if story and pr and not draft and pr.get('draft'):  # reused: opened by an unfinished run
        skipped = mark_ready(folder, remote_host(url, folder), pr['url'])
        pr['draft'] = bool(skipped)
    return finish(skipped, pr=pr)
