"""The three tool groups of setup: autopilot, agents and publishing, and this repository.

The first two groups are fixed here. The third group is the list of the chat: the driver has no
language list and finds no tool from a file name. toolcheck.py does every check, so a file of
the repository never starts.
"""
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

from . import capabilities, common, gate, remotes, toolcheck, updates
from .common import CLI_NAMES, detect_host, ROUTER

MAX_ENTRIES = 40
PYTHON_MIN = '>={}.{}'.format(*gate.PYTHON_MIN)
CODEX_MIN = '>=0.130.0'  # the oldest Codex that the runner can use
LOGIN_TIMEOUT_S = 20
AGENTS = ('claude', 'codex')
# the package managers of each system; the first one that PATH has is used
MANAGERS = {'darwin': ('brew',), 'win32': ('winget',),
            'linux': ('apt-get', 'dnf', 'pacman', 'zypper', 'apk', 'brew')}
# ralphex.windows and agrouter install as install.md says (never `go install`)
NATIVE = {CLI_NAMES[0]: ('svtlv/ralphex', 'windows'), ROUTER: ('svtlv/agrouter', 'master')}
PACKAGE_FILES = {'apt-get': ('deb', 'apt'), 'dnf': ('rpm', 'dnf')}
# system: (the package manager that the command needs, or None; the command)
AGENT_INSTALL = {
    'claude': {'darwin': ('brew', 'brew install --cask claude-code'),
               'win32': ('winget', 'winget install Anthropic.ClaudeCode'),
               'linux': (None, 'curl -fsSL https://claude.ai/install.sh | bash')},
    'codex': {'darwin': ('brew', 'brew install --cask codex'),
              'win32': ('winget', 'winget install OpenAI.Codex'),
              'linux': (None, 'npm install -g @openai/codex')},
}
# (the usual package name, the package managers with another name)
PACKAGES = {
    'git': ('git', {'winget': 'Git.Git'}),
    'python': ('python3', {'pacman': 'python', 'winget': 'Python.Python.3.13'}),
    'gh': ('gh', {'pacman': 'github-cli', 'apk': 'github-cli', 'winget': 'GitHub.cli'}),
    'glab': ('glab', {'winget': 'GLab.GLab'}),
}
LINKS = {
    CLI_NAMES[0]: 'https://github.com/svtlv/ralphex/releases',
    ROUTER: 'https://github.com/svtlv/agrouter/releases',
    'git': 'https://git-scm.com/downloads',
    'python': 'https://www.python.org/downloads/',
    'claude': 'https://code.claude.com/docs/en/setup',
    'codex': 'https://github.com/openai/codex',
    'gh': 'https://cli.github.com',
    'glab': 'https://gitlab.com/gitlab-org/cli',
}
HOST_CLIS = {'github': ('gh', 'pull requests on GitHub'),
             'gitlab': ('glab', 'merge requests on GitLab')}


def read_list(name):
    """The entries of a tool list: a JSON list from the file name, or from stdin for `-`.

    ValueError or OSError when the driver cannot use the list. toolcheck refuses a bad entry.
    """
    data = sys.stdin.buffer.read() if name == '-' else Path(name).read_bytes()
    entries = json.loads(data.decode('utf-8-sig'))
    if not isinstance(entries, list):
        raise ValueError('it is not a JSON list')
    if len(entries) > MAX_ENTRIES:
        raise ValueError(f'it has {len(entries)} entries; the limit is {MAX_ENTRIES}')
    return entries


def machine(repo, env, system=None):
    """The toolcheck.Host of this process, with the package manager that its PATH has."""
    endings = tuple(e for e in env.get('PATHEXT', '').split(';') if e)
    host = toolcheck.Host(
        system=system or sys.platform, folders=env.get('PATH', '').split(os.pathsep), env=dict(env),
        home=str(Path.home()), cwd=os.getcwd(), repo=repo,
        pathext=endings or toolcheck.PATHEXT)
    names = MANAGERS.get(host.system, MANAGERS['linux'])
    return replace(host, manager=next(
        (name for name in names if toolcheck.lookup(name, host)[0]), None))


def native_install(name, host):
    """(command, note) that installs ralphex.windows or agrouter."""
    repo, branch = NATIVE[name]
    scripts = f'https://raw.githubusercontent.com/{repo}/{branch}/scripts'
    if host.system == 'win32':
        return (f'irm {scripts}/install-windows.ps1 | iex',
                'run it in PowerShell: "Windows PowerShell Commands" in install.md')
    if host.system == 'darwin' and host.manager == 'brew':
        return (f'brew tap {repo} https://github.com/{repo}.git && brew install --cask {name}',
                None)
    if host.system != 'darwin' and host.manager in PACKAGE_FILES:
        kind, manager = PACKAGE_FILES[host.manager]
        return (f'sudo {manager} install ./<file>.{kind}',
                f'first download the .{kind} of the release: "Linux Packages" in install.md')
    return f'curl -fsSL {scripts}/install.sh | sh', None


def install_hint(key, host):
    """(command or None, note or None) that installs one tool of the first two groups."""
    if key in NATIVE:
        return native_install(key, host)
    if key in AGENT_INSTALL:
        manager, command = AGENT_INSTALL[key].get(host.system, AGENT_INSTALL[key]['linux'])
        return (command if manager in (None, host.manager) else None), None
    usual, others = PACKAGES[key]
    return toolcheck.install_command(others.get(host.manager, usual), host.manager), None


def row(group, key, result, host, why, source='autopilot', needed=True):
    """One tool of the report: the result of toolcheck with what setup says about it."""
    command, note = install_hint(key, host)
    return {**result, 'name': key, 'group': group, 'why': why, 'source': source,
            'needed': needed, 'login': None, 'install': command, 'note': note, 'link': LINKS[key]}


def check(command, host, full, wanted=None):
    """toolcheck of a tool whose version arguments the driver knows."""
    return toolcheck.check({'command': command, 'version': wanted}, host, known=True, run=full)


def runner_check(host, full):
    """The plan runner: AUTOPILOT_CLI first (as a launch), else ralphex.windows or ralphex."""
    override = host.env.get('AUTOPILOT_CLI')
    names = CLI_NAMES
    if override:
        folder, name = os.path.split(override)
        if folder:  # the runner starts in the repository root
            folder = os.path.abspath(os.path.join(host.repo or host.cwd, folder))
            only = replace(host, folders=[folder])
            # the version run keeps the usual PATH, for a script such as `#!/usr/bin/env bash`
            host = (replace(host, folders=[folder, *host.folders])
                    if toolcheck.lookup(name, only)[0] else only)
        names = (name,)
    for name in names:
        result = check(name, host, full)
        if result['found']:
            return result
    return check(names[0], host, full)


def python_version():
    return '.'.join(map(str, sys.version_info[:3]))


def python_check():
    """The Python of this process: it runs, so nothing starts."""
    version = python_version()
    return {'command': 'python', 'wanted': PYTHON_MIN, 'found': True, 'repo_only': False,
            'path': sys.executable, 'starts': True, 'version': version, 'versions': [version],
            'fits': bool(toolcheck.fitting(PYTHON_MIN, [version]))}


def runnable(result):
    """True when the file of the tool can start: found, outside the repository, not broken."""
    return bool(result['path']) and result['starts'] is not False


def agent_login(name, path):
    """True, False, or None when the driver cannot check the login."""
    if name == 'claude':
        ok, why = capabilities.claude_status(path=path)
        unchecked = why == capabilities.CLAUDE_UNCHECKED
    else:
        ok, why = capabilities.codex_status(path=path)
        unchecked = why != capabilities.CODEX_LOGGED_OUT  # for example: too old
    if ok:
        return True
    return None if unchecked or detect_host()['network_disabled'] else False


def cli_login(path, hostname, env=None):
    """The login of gh or glab for the host of the remote: True, False or None."""
    argv = [path, 'auth', 'status'] + (['--hostname', hostname] if hostname else [])
    # the output can name a token
    code, _ = common.run_quiet(argv, timeout=LOGIN_TIMEOUT_S, env=env)
    if code == 0:
        return True
    return None if code is None or detect_host()['network_disabled'] else False


def remote_of(repo):
    """(name, 'github' | 'gitlab' | None, host name) of the remote; three None without one."""
    name, url = remotes.git_remote(repo) if repo else (None, None)
    if not url:
        return None, None, None
    hostname = remotes.url_hostname(remotes.repo_url(url, repo)) or remotes.url_hostname(url)
    return name, remotes.remote_host(url, repo), hostname


def read_again(result, env=None):
    """Read the version of a tool that a check started into the cache again; result of that check.

    A file of the repository never starts, so none is read.
    """
    if result.get('starts'):
        updates.tool_info(result['path'], env, fresh=True)
    return result


def autopilot_group(host, full, routed):
    def tool(key, why, needed=True, result=None):
        result = result or check(key, host, full)
        return row('autopilot', key, result, host, why, needed=needed)

    return [
        lambda: tool(CLI_NAMES[0], 'the plan runner',
                     result=read_again(runner_check(host, full))),
        lambda: tool(ROUTER, 'the model router', needed=routed,
                     result=read_again(check(ROUTER, host, full))),
        lambda: tool('git', 'commits, branches and worktrees'),
        lambda: tool('python', 'the autopilot driver', result=python_check()),
    ]


def agent_row(name, host, full):
    result = check(name, host, full, CODEX_MIN if name == 'codex' else None)
    if name == 'codex':
        read_again(result)  # before the login check, which reads the version from the cache
    found = row('agents', name, result, host, 'coding agent', needed=False)
    if full and runnable(result):
        found['login'] = agent_login(name, result['path'])
    return found


def host_row(remote, host, full, env=None):
    name, kind, hostname = remote
    command, why = HOST_CLIS[kind]
    result = check(command, host, full)
    found = row('agents', command, result, host, why, source=f'git remote {name}', needed=False)
    if full and runnable(result):
        found['login'] = cli_login(result['path'], hostname, env)
    return found


def usable(tool):
    """An agent that can work: an unchecked state (None) never counts against it."""
    return runnable(tool) and tool['fits'] is not False and tool['login'] is not False


def needed_agents(agents, repo, cfg):
    """The agents that setup needs: the executor, or the Codex fallback of Claude. With no
    usable agent both are needed, and one of the two is sufficient."""
    if cfg.get('executor') == 'codex':
        return {'codex'}
    if usable(agents['claude']):
        return {'claude'}
    if not usable(agents['codex']):
        return set(AGENTS)
    blocked = capabilities.codex_fallback_blocker(repo or os.getcwd(), cfg)
    return {'claude'} if blocked else {'codex'}


def repository_row(entry, host, full):
    result = toolcheck.check(entry, host, run=full)
    return {**result, 'name': result['command'], 'group': 'repository', 'needed': True,
            'login': None, 'note': None, 'link': None}


def report(repo, entries=(), full=True, system=None, cfg=None):
    """{system, package_manager, repo, remote, tools} of the three groups.

    entries: the tool list of the chat; without one the repository group is empty. full runs
    each version and login check. Without it the driver only looks up each file and makes
    local Git calls. cfg: the effective runner settings, else the two config files.
    """
    host = machine(repo, os.environ, system)
    cfg = gate.effective_config(repo) if cfg is None else cfg
    remote = remote_of(repo)
    jobs = autopilot_group(host, full, gate.router_needed(repo, cfg))
    jobs += [lambda name=name: agent_row(name, host, full) for name in AGENTS]
    if remote[1] in HOST_CLIS:
        jobs.append(lambda: host_row(remote, host, full))
    jobs += [lambda entry=entry: repository_row(entry, host, full) for entry in entries]
    with ThreadPoolExecutor(max_workers=8) as pool:
        rows = list(pool.map(lambda job: job(), jobs))
    agents = {tool['command']: tool for tool in rows
              if tool['group'] == 'agents' and tool['command'] in AGENTS}
    for name in needed_agents(agents, repo, cfg):
        agents[name]['needed'] = True
    return {'system': host.system, 'package_manager': host.manager, 'repo': repo,
            'remote': remote[1], 'tools': rows}
