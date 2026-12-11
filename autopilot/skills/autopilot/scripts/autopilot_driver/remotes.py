"""The remote of a repository: its push URL and host, the repository URL that gh and glab
take, and the commit of a branch on it."""
import os
import re
import secrets
from urllib.parse import unquote, urlsplit

from . import common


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


def ssh_choice(environ, folder=None):
    """(command, shell) of the ssh that Git uses in folder with the environment environ.

    The order of Git: GIT_SSH_COMMAND, core.sshCommand, GIT_SSH, ssh. shell: command is a
    shell command line (the first two), else the name or path of a program.
    """
    command = environ.get('GIT_SSH_COMMAND')
    if not command:
        env = {} if environ is os.environ else {'env': dict(environ)}
        code, out = common.run_quiet(['git', 'config', '--get', 'core.sshCommand'], cwd=folder,
                                     **env)
        command = out if code == 0 else ''
    if command:
        return command, True
    return environ.get('GIT_SSH') or 'ssh', False


def git_ssh(folder=None):
    """The argv start of the ssh that Git uses in folder. A Git alias runs a shell command in
    the same shell as Git does."""
    command, shell = ssh_choice(os.environ, folder)
    if shell:
        return ['git', '-c', f'alias.autopilot-ssh=!{command}', 'autopilot-ssh']
    return [command]


def ssh_address(alias, user=None, port=None, folder=None):
    """(host, port) that ssh connects to for an SSH host alias (~/.ssh/config), for the
    destination that Git uses.

    A `Match user` rule can give another host, so the user and the port go to ssh too.
    """
    argv = git_ssh(folder) + ['-G'] + (['-p', port] if port else [])
    code, out = common.run_quiet(argv + ['--', f'{user}@{alias}' if user else alias], cwd=folder)
    said = dict(re.findall(r'^(hostname|port) (\S+)$', out or '', re.M)) if code == 0 else {}
    return said.get('hostname', alias), said.get('port') or port or '22'


def ssh_hostname(alias, user=None, port=None, folder=None):
    """The real host of an SSH host alias, as the web address of the host names it."""
    host, _ = ssh_address(alias, user, port, folder)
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


def connect_url(url, folder=None):
    """A URL with the scheme, host and port that Git connects to, for a network check; None for a
    remote with no network host. `repo_url` names the web address instead: always https, with no
    SSH port."""
    url = (url or '').strip()
    host = url_hostname(url)
    if not host or len(host) < 2 or host.startswith('-'):  # one letter: a Windows drive
        return None
    if '://' in url:
        parts = urlsplit(url)
        if parts.scheme in ('http', 'https'):
            return f"{parts.scheme}://{parts.netloc.rsplit('@', 1)[-1]}"
        if 'ssh' not in parts.scheme:
            return None
        user, host, port, _ = ssh_url_parts(url)
    else:
        user, host, port, _ = scp_parts(url)
    host, port = ssh_address(host, user, port, folder)
    return f'ssh://{url_host(host)}:{port}'


def repo_args(url, folder=None):
    """--repo of the pushed remote: else gh and glab use their own default repository."""
    repo = repo_url(url, folder)
    return ['--repo', repo] if repo else []


def view_argv(host, url, fields):
    """The command that reads the pull or merge request at url ('github' or 'gitlab').

    fields: what gh puts in its JSON; glab prints all of them. The URL names the repository; glab
    takes only the number, so the repository is apart.
    """
    if host == 'github':
        return ['gh', 'pr', 'view', url, '--json', fields]
    return ['glab', 'mr', 'view', url.rstrip('/').rsplit('/', 1)[-1], '--repo',
            url.split('/-/')[0], '--output', 'json']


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


def push_target(folder, remote):
    """(target, env) that name the place where a push to remote goes, for `ls-remote` and `fetch`.
    The target is the remote itself, or a placeholder that the environment expands to a push URL
    that differs from the fetch URL."""
    push = remote_url(folder, remote)
    env, target = None, remote
    if push and push != remote_url(folder, remote, push=False):
        # push is expanded already, and an insteadOf rule can change it again. Git expands a
        # URL only one time, so give it a placeholder that expands to push. The random part
        # keeps other rules away from it. The rule goes in the environment: push can hold a
        # password, and `-c` shows it in the process list and splits at the first `=`.
        target = f'autopilot-push-{secrets.token_hex(8)}:'
        env = git_config_env(f'url.{push}.insteadOf', target)
    return target, env


def fetch_pushed(folder, remote, branch, timeout=300):
    """`git fetch` of branch from the place where a push to remote goes: (code, output). A commit
    that `remote_sha` found there is not always at the fetch URL of the remote (`pushurl`)."""
    target, env = push_target(folder, remote)
    return common.run_quiet(['git', 'fetch', target, f'refs/heads/{branch}'], cwd=str(folder),
                            timeout=timeout, env=env)


def remote_sha(folder, remote, branch):
    """The commit of branch where a push to remote goes: '' without such a branch, None on error."""
    target, env = push_target(folder, remote)
    ref = f'refs/heads/{branch}'
    code, out = common.run_quiet(['git', 'ls-remote', '--heads', target, ref],
                                 cwd=folder, timeout=60, env=env, stderr=False)
    if code != 0:
        return None
    # the pattern of ls-remote matches the end of a name: refs/heads/x/refs/heads/<branch> too
    lines = (line.partition('\t') for line in out.splitlines())
    return next((sha for sha, _, name in lines if name == ref), '')
