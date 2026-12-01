"""Push the run branch and open its pull or merge request (publish)."""
import json
import re
import shutil
from pathlib import Path

from . import common
from .common import die, emit, log_decision, read_json, session_dir
from .worktree import porcelain_paths
from .place import default_branch, pr_title, run_work
from .backlog import publish_backlog


def remote_host(url):
    url = url or ''
    if 'github' in url:
        return 'github'
    if 'gitlab' in url:
        return 'gitlab'
    return None


def cmd_publish(args):
    """Push the run's branch and open (or reuse) a pull request against its base branch."""
    sdir = session_dir(args.session)
    meta = read_json(sdir / 'session.json', {}) or {}
    st = read_json(sdir / 'state.json', {}) or {}
    if meta.get('kind') != 'run':
        die('publish takes a run session')
    mode = args.mode or 'pr'
    branch, folder, base, base_why = run_work(meta)
    if args.base:
        base, base_why = args.base, 'chosen with --base'
    out = {'branch': branch, 'folder': folder, 'base': base, 'base_why': base_why,
           'mode': mode, 'pushed': False, 'pr': None, 'skipped': None, 'backlog': None}

    def finish(skipped=None, **extra):
        out.update(extra, skipped=skipped)
        text = (f"Opened pull request {out['pr']['url']} ({branch} into {base})"
                if out['pr'] and out['pr'].get('created')
                else f"Updated pull request {out['pr']['url']}" if out['pr']
                else f'Pushed {branch} to {out.get("remote")}' if out['pushed']
                else f'Did not publish {branch}')
        log_decision(sdir, kind='decision', by='autopilot', text=text,
                     reason=skipped or (f'publish mode {mode}; base: {base_why}'))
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
    _, remotes = git('remote')
    remotes = (remotes or '').split()
    remote = 'origin' if 'origin' in remotes else (remotes[0] if remotes else None)
    out['remote'] = remote
    if not remote:
        return finish('the repository has no git remote')
    code, msg = git('push', '-u', remote, f'{branch}:{branch}', timeout=300)
    if code != 0:
        return finish('git push failed (never forced): ' + (msg or '').splitlines()[-1][:300])
    out['pushed'] = True
    if mode != 'pr':
        return finish()
    code, heads = git('ls-remote', '--heads', remote, base, timeout=60)
    if code == 0 and not (heads or '').strip():
        default = (default_branch(meta['repo']) or '').removeprefix('origin/')
        base, base_why = default, f'{out["base"]} is not on {remote}: the default branch'
        out.update(base=base, base_why=base_why)
    _, url = git('config', '--get', f'remote.{remote}.url')
    host = remote_host(url)
    title = args.title or pr_title(st.get('plan_file') or meta['target'], branch)
    draft = args.draft or st.get('status') != 'done'
    body = Path(args.body_file).read_text(encoding='utf-8') if args.body_file else \
        f'Implements `{Path(meta["target"]).name}` (autopilot run {sdir.name}).\n'
    if host == 'github' and shutil.which('gh'):
        code, view = common.run_quiet(['gh', 'pr', 'view', branch, '--json', 'url,state,baseRefName'],
                                      cwd=folder, timeout=60)
        try:
            existing = json.loads(view) if code == 0 else None
        except ValueError:
            existing = None
        if existing and existing.get('state') == 'OPEN':
            return finish(pr={'url': existing['url'], 'created': False,
                              'base': existing.get('baseRefName')})
        argv = ['gh', 'pr', 'create', '--base', base, '--head', branch, '--title', title,
                '--body', body] + (['--draft'] if draft else [])
    elif host == 'gitlab' and shutil.which('glab'):
        argv = ['glab', 'mr', 'create', '--source-branch', branch, '--target-branch', base,
                '--title', title, '--description', body, '--yes'] + (['--draft'] if draft else [])
    else:
        tool = {'github': 'gh', 'gitlab': 'glab'}.get(host)
        return finish(f'pushed only: install and log in to {tool} to open the pull request'
                      if tool else f'pushed only: no pull request support for {url}')
    code, msg = common.run_quiet(argv, cwd=folder, timeout=120)
    link = re.findall(r'https?://\S+', msg or '')
    if code != 0 or not link:
        return finish('pull request not created: ' + ((msg or '').splitlines() or ['?'])[-1][:300])
    return finish(pr={'url': link[-1], 'created': True, 'draft': draft, 'base': base})
