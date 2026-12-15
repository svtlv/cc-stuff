"""The final check of setup: each part that new work needs, used one time.

It looks up and starts the commands that a run starts, in the environment of the launch. Each
item is {item, required, needed_for, ready, text, fix}: ready is True, False, or None when the
driver cannot check it, which never blocks. needed_for is 'epic' for advice that only an epic
needs, else None. A command that a repository file sets never starts, and no check
goes through a routing wrapper or `agrouter exec`: that can send a paid request. The Git remote
gets one push dry run, which changes nothing and cannot ask for a password. Only with
`routing` does the router make one paid decision (routecheck). No text holds a config value or
the output of a tool, but for the last error line of a failed `codex sandbox` check.
"""
import os
import re
import secrets
import shlex
from concurrent.futures import ThreadPoolExecutor

from . import capabilities, common, gate, remotes, routecheck, toolcheck, tools, updates
from .common import CLI_NAMES, ROUTER
from .findcli import find_cli
from .ini import merged, redact, router_config_paths, runner_settings

AGENTS = tools.AGENTS
LOGINS = {'claude': 'claude auth login', 'codex': 'codex login'}
SCRIPT_HEAD = 65536  # the part of a command of the user that is read for the router
PUSH_TIMEOUT_S = 15
# the options stop the local push hook and each push that the config adds
PUSH = ('push', '--dry-run', '--no-verify', '--no-signed', '--no-follow-tags',
        '--recurse-submodules=no', '--porcelain')
# no terminal prompt, askpass program or credential manager window; the answers are English
NO_PROMPT = {'GIT_TERMINAL_PROMPT': '0', 'GIT_ASKPASS': '', 'SSH_ASKPASS_REQUIRE': 'never',
             'GCM_INTERACTIVE': 'never', 'LC_ALL': 'C'}
SSH_NO_PROMPT = '-o BatchMode=yes -o ConnectTimeout=8'
# the answers of a login that works and cannot push
READ_ONLY = re.compile(
    r'returned error: 403|HTTP 403|Permission to \S+ denied|marked as read.only|'
    r'does not have write access|not allowed to (push|upload) code', re.I)
# (kind, the answers of Git or ssh) of a login that does not work
LOGIN_ERRORS = tuple((kind, re.compile(answers, re.I)) for kind, answers in (
    ('host_key', r'Host key verification failed|REMOTE HOST IDENTIFICATION HAS CHANGED|'
                 r'host key is not cached|Cannot confirm a host key'),
    ('ssh_key', r'Permission denied \((publickey|password|keyboard-interactive|gssapi)|'
                r'No supported authentication methods'),
    # `unable to get password`: Git with credential.interactive=false
    ('password', r'unable to get password from user|terminal prompts disabled|'
                 r'could not read (Username|Password)|user interaction has been disabled|'
                 r'Authentication failed|returned error: 401|HTTP 401|Invalid username or'),
    ('not_found', r"Repository not found|repository '[^']*' not found|"
                  r'project you were looking for could not be found'),
))


def row(name, ready, text, fix=None, required=True, needed_for=None):
    """One item of the report. needed_for: the kind of work that needs it (`epic`), else None."""
    return {'item': name, 'required': required, 'needed_for': needed_for, 'ready': ready,
            'text': text, 'fix': None if ready else fix}


def has_folder(command):
    return '/' in command or '\\' in command


def routing_script(path):
    """True when the file names the router: a start of it can send a paid request."""
    try:
        with open(path, 'rb') as fh:
            return ROUTER.encode() in fh.read(SCRIPT_HEAD)
    except OSError:
        return False


def program(command, host, repo, version_args=None, custom=False, never_start=False):
    """{path, found, repo_only, starts, version} of one command that a run starts.

    command: a name for the runner PATH, or a path. A file of the repository never starts, and
    neither does a command of the user (custom) that names the router.
    """
    if has_folder(command):  # the runner starts in the repository root
        full = os.path.join(repo or host.cwd, command)
        path = toolcheck.program_in(os.path.dirname(full), os.path.basename(full), host)
        repo_only = bool(path) and toolcheck.off_limits(os.path.realpath(path), host)
    else:
        path, repo_only = toolcheck.lookup(command, host)
    found = bool(path) or repo_only
    starts, versions = None, None
    if path and not (repo_only or never_start or (custom and routing_script(path))):
        starts, versions = toolcheck.probe(path, host, version_args, known=True, own=custom)
    return {'path': path, 'found': found, 'repo_only': repo_only, 'starts': starts,
            'version': versions[0] if versions else None}


def chat_folder(command, chat):
    """The folder of command when the PATH of this chat has it: a run does not get it."""
    path = toolcheck.lookup(command, chat)[0]
    return os.path.dirname(path) if path else None


def only_in_chat(label, folder):
    """(text, fix) of a tool that the chat has and a run does not."""
    return (f'{label} is only in {folder}, which ends with the chat session, so a run does not '
            'find it', f'install {label} in a folder that stays on PATH, not in {folder}')


def install_fix(key, host):
    command = tools.install_hint(key, host)[0]
    return f'run: {command}' if command else gate.SETUP


def tool_row(name, key, label, result, host, folder):
    """The row of the runner, the router or Git. folder: where only the chat has it."""
    if not result['found']:
        text, fix = only_in_chat(label, folder) if folder else \
            (f'{label} is not installed', install_fix(key, host))
        return row(name, False, text, fix)
    if result['starts'] is False:
        return row(name, False, f'{label} does not start', gate.SETUP)
    if result['starts'] is None:
        return row(name, None, f'{label} is there, but autopilot cannot check that it starts')
    version = f" ({result['version']})" if result['version'] else ''
    return row(name, True, f'{label} starts{version}')


def epic_row(found, version_text):
    """The row `epic_runner`: advice for an epic, never required, so `ready` ignores it.

    version_text is the full version line of the runner (`ralphex v1.7.0-windows.7`), not the
    number of the probe: that has no `-windows.N` end. It comes from the version record, so the
    row starts no process. No runner and an unknown version are None: the `ralphex` row says
    what is wrong. `flow kind` is the final
    check, and it refuses an epic with the item `epic_runner`.
    """
    ready = capabilities.design_supported(version_text) if found else None
    label = 'the plan runner has the design step that an epic needs'
    if ready is None:
        text = 'autopilot cannot check that the plan runner has the design step: needed for an epic'
    elif ready:
        text = f'{label}: needed for an epic'
    else:
        text = 'the plan runner is older than v1.7.0-windows.7 and has no design step: ' \
               'needed for an epic'
    return row('epic_runner', ready, text, f'upgrade it: {gate.SETUP}' if ready is False else None,
               required=False, needed_for='epic')


def runner_rows(env, host, repo):
    """The rows of the plan runner: `ralphex` and `epic_runner`, in this order."""
    command = find_cli(env)
    result = program(command, host, repo) if command else {'found': False}
    tools.read_again(result, env)
    # the record that read_again made: only a runner that started has one, and it starts nothing
    line = updates.tool_info(result['path'], env)['version'] if result.get('starts') else None
    other = None if result['found'] else find_cli()  # the runner that the chat finds
    folder = os.path.dirname(other) if other and os.path.isfile(other) else None
    return [tool_row('ralphex', CLI_NAMES[0], 'the plan runner (ralphex.windows)', result, host,
                     folder),
            epic_row(result['found'], line)]


def named_row(name, host, chat, repo):
    """The row of a tool that a run finds by its name: agrouter or git."""
    result = program(name, host, repo)
    if name == ROUTER:
        tools.read_again(result, host.env)
    folder = None if result['found'] else chat_folder(name, chat)
    return tool_row(name, name, name, result, host, folder)


def python_row():
    """The interpreter of this process starts the supervisor, so nothing else starts."""
    found = tools.python_check()
    return row('python', found['fits'],
               f"Python {found['version']}" if found['fits'] else
               f"Python {found['version']} is older than {found['wanted'][2:]}",
               'update Python to the latest stable version')


def from_repository(repo, cli_args, key):
    """True when a file of the repository chooses the command: its text is untrusted. The file
    of a `--config-dir` inside the repository is one too."""
    if not repo or (key == 'claude_command'
                    and gate.flag_value(cli_args, '--claude-command') is not None):
        return False
    shared, own = gate.config_paths(repo, cli_args)
    files = [own]
    if gate.flag_value(cli_args, '--config-dir') \
            and toolcheck.inside(os.path.realpath(shared), repo):
        files.append(shared)
    return key in runner_settings(files)


def router_files(repo):
    """The router settings of a run, or None when a file cannot be read: the classifier_key
    item says that."""
    try:
        return merged(router_config_paths(repo))
    except (OSError, ValueError):
        return None


def agent_check(name, repo, cfg, cli_args, env, host, chat, offline):
    """((True | False | None, reason), fix) of the agent CLI or the command that takes its place:
    it is there, it starts and it is logged in."""
    custom = capabilities.custom_command(repo or host.cwd, cfg, name)
    key = f'{name}_command'
    command = cfg[key].strip() if custom else name  # behind the router: the CLI by its name
    shown = redact(key, command) if custom else name
    result = program(command, host, repo, '--version', custom,
                     never_start=custom and from_repository(repo, cli_args, key))
    if not result['found']:
        if custom:
            return (False, f'{key} is missing or not executable ({shown})'), gate.SETUP
        folder = chat_folder(name, chat)
        if folder:
            text, fix = only_in_chat(name, folder)
            return (False, text), fix
        return (False, f'{name} is not installed'), install_fix(name, host)
    if result['starts'] is False:
        return (False, f'{shown} does not start'), gate.SETUP
    if custom:
        return (None, f'autopilot cannot check the login of {key}'), None
    if result['repo_only']:
        return (None, f'{name} is only inside the repository, so autopilot does not start it'), None
    if name == 'codex':
        tools.read_again(result, env)  # the login check then reads the version from the cache
    routed = capabilities.codex_routed(repo or host.cwd, cfg) if name == 'codex' \
        else ROUTER in cfg.get('claude_command', '')
    status = capabilities.codex_status if name == 'codex' else capabilities.claude_status
    ok, why = status(router_files(repo) if routed else None, path=result['path'], env=env)
    state = capabilities.agent_state({'usable': ok, 'reason': why}, offline)
    if why in (capabilities.CLAUDE_LOGGED_OUT, capabilities.CODEX_LOGGED_OUT):
        return state, f'run: {LOGINS[name]}'
    return state, gate.SETUP


def sandbox_check(repo, cfg, env, host):
    """{'review' | 'work': failed sandbox check or None} of the codex that a run starts.

    {} when there is no such file, or when a command of the user takes its place.
    """
    if capabilities.custom_command(repo or host.cwd, cfg, 'codex'):
        return {}
    path = toolcheck.lookup('codex', host)[0]  # never a file of the repository
    if not path:
        return {}
    return {use: capabilities.sandbox_failure(mode, env, path)
            for use, mode in zip(('review', 'work'), capabilities.sandbox_modes(cfg))}


def agent_rows(repo, cfg, executor, checks, cli_args, env, sandbox=None):
    """The rows of claude and codex.

    The executor is required. When Claude cannot work, the Codex fallback is; when neither can,
    both are, and one of the two is sufficient. checks: {name: (state, fix)} of agent_check.
    sandbox: the result of sandbox_check: a failed one makes Codex not ready for that use.
    """
    folder = repo or os.getcwd()
    sandbox = sandbox or {}

    def judged(name, run_by=None, **options):
        checked = checks[name][0]
        failed = sandbox.get('work') if name == 'codex' else None
        if failed and checked[0] is not False:
            checked = False, failed['reason']
        state = (run_by or capabilities.executor_state)(folder, cfg, name, checked, env=env,
                                                        **options)
        # a command of the user that does not start: the state only knows that it is there
        return checked if state[0] is None and checked[0] is False else state

    other = 'codex' if executor == 'claude' else 'claude'
    states = {executor: judged(executor)}
    needed = {executor}
    if executor == 'claude' and states[executor][0] is not True:
        states[other] = judged(other, fallback=True, cli_args=cli_args)
        if states[executor][0] is False:
            needed = {other} if states[other][0] is not False else set(AGENTS)
    else:  # the second CLI only reviews
        states[other] = judged(other, capabilities.command_state)
    review = sandbox.get('review')
    if review and 'codex' not in needed and states['codex'][0] is not False:
        states['codex'] = False, review['reason']
    repairs = {f['reason']: capabilities.sandbox_advice(f) for f in sandbox.values() if f}
    rows = []
    for name in AGENTS:
        ready, why = states[name]
        text = f'{name} is installed and logged in' if ready else why
        if ready is False and name == executor and executor not in needed:
            text = f'{why}: runs use the Codex executor'
        fix = (repairs.get(why) or checks[name][1] or gate.SETUP) if ready is False else None
        rows.append(row(f'agent:{name}', ready, text, fix, name in needed))
    return rows


def local_rows(repo, cfg, routed, cli_args, env):
    """The items of the gate that need only files: the key, the place of the classifier settings,
    the configs, the notifications and the config changes."""
    groups, rows = [], []
    if routed:
        try:
            groups.append(('classifier_key', 'the classifier API key is set',
                           gate.key_items(repo, routed, env)))
        except (OSError, ValueError):  # the text of the error can hold a value
            rows.append(row('classifier_key', None, 'autopilot cannot read a router config, so '
                                                    'it cannot check the classifier API key'))
    if repo and routed:
        try:
            groups.append(('router_place', 'the classifier address and key are not in the '
                                           'repository config',
                           gate.router_place_items(repo, routed)))
        except (OSError, ValueError):
            rows.append(row('router_place', None, 'autopilot cannot read .agrouter/config of this '
                                                  'repository, so it cannot check its settings'))
    if repo:
        groups.append(('repo_configs', 'the repository configs are there',
                       gate.config_items(repo, cfg)))
    groups.append(('notification_settings', 'no notification setting stops a run',
                   gate.notification_items(repo, cli_args)))
    groups.append(('config_changes', 'no config file has a removed or invalid setting',
                   gate.change_items(repo, routed, cli_args)[0]))
    for name, good, items in groups:
        rows += [row(i['item'], False, i['text'], i['fix']) for i in items] \
            or [row(name, True, good)]
    return rows


def repository_row(entry, host, chat):
    """One tool of the list of the chat."""
    tool = tools.repository_row(entry, host, True)
    command = tool['command']
    name = f'repo_tool:{command}'
    if tool.get('error'):
        return row(name, None, f"the entry of the tool list is refused: {tool['error']}",
                   'correct the entry and check again')
    if tool['repo_only']:
        return row(name, None, f'{command} is only inside the repository, so autopilot does not '
                               'start it')
    folder = None if tool['found'] else chat_folder(command, chat)
    if folder:
        return row(name, False, *only_in_chat(command, folder))
    for found in gate.repo_tool_items([tool]):
        return row(name, False, found['text'], found['fix'])
    if tool['starts'] is None:
        return row(name, None, f'autopilot cannot check that {command} starts',
                   'set version_args in the entry and check again')
    if tool['wanted'] and tool['fits'] is None:
        return row(name, None, f"autopilot cannot compare {command} with {tool['wanted']}")
    version = f" ({tool['version']})" if tool['version'] else ''
    return row(name, True, f'{command} starts{version}')


def host_cli_row(remote, env, host, chat):
    """gh or glab of the remote: optional, a run pushes without it."""
    tool = tools.host_row(remote, host, True, env)
    name = tool['name']
    folder = None if tool['found'] else chat_folder(name, chat)
    if folder:
        return row(name, False, *only_in_chat(name, folder), required=False)
    for found in gate.host_cli_items([tool]):
        return row(name, False, found['text'], found['fix'], required=False)
    ready = True if tool['login'] else None
    return row(name, ready, f'{name} is logged in' if ready else
               f'autopilot cannot check the login of {name}', required=False)


def push_ssh(env, repo):
    """GIT_SSH_COMMAND of the dry run: the ssh of the user, with the options that stop a prompt."""
    command, shell = remotes.ssh_choice(env, repo)
    if not shell:
        command = shlex.quote(command)
    variant = env.get('GIT_SSH_VARIANT')
    if not variant:
        code, out = common.run_quiet(['git', 'config', '--get', 'ssh.variant'], cwd=repo, env=env,
                                     stderr=False)
        variant = out if code == 0 else ''
    variant = variant.lower()
    if variant in ('', 'auto'):  # as Git does: by the name of the program
        word = re.match(r'\s*("[^"]*"|\'[^\']*\'|\S*)', command).group(1).strip('"\'')
        variant = re.split(r'[\\/]', word)[-1].lower().removesuffix('.exe')
    if variant == 'simple':  # it takes no option
        return command
    plink = variant == 'putty' or variant.endswith('plink')
    return f"{command} {'-batch' if plink else SSH_NO_PROMPT}"


def run_push(argv, env, folder):
    """(exit code, output) of the push dry run; the code is None when it cannot start or takes
    too long. A timeout ends the whole process tree."""
    try:
        return toolcheck.run_bounded(argv, env, folder, PUSH_TIMEOUT_S, merge=True)[:2]
    except OSError:
        return None, ''


def push_state(code, output, offline):
    """'ready', 'read_only', a kind of LOGIN_ERRORS, or None when the answer shows nothing."""
    if code == 0:
        return 'ready'
    if code is None or offline:
        return None
    if READ_ONLY.search(output):
        return 'read_only'
    return next((kind for kind, answers in LOGIN_ERRORS if answers.search(output)), None)


def login_problem(kind, remote):
    """(text, fix) of a login of the remote that does not work."""
    name, service, _ = remote
    by_hand = f'`git push --dry-run {name} HEAD` one time in a terminal'
    if kind == 'ssh_key':
        return (f'SSH refuses the key for the remote {name}',
                'load the key into the SSH agent with `ssh-add <key file>`, and add its public '
                'key to your account')
    if kind == 'host_key':
        return (f'SSH does not accept the host key of the remote {name}',
                f'check the fingerprint of the server, then run {by_hand} and accept the key '
                '(for a changed key, first remove its old line from known_hosts)')
    if kind == 'not_found':
        return (f'the remote {name} reports no such repository, or this login has no access to it',
                'check the URL with `git remote -v`, and log in with an account that has access')
    helper = {
        'github': 'run `gh auth login`, then `gh auth setup-git`',
        'gitlab': 'run `glab auth login`, and keep the token in a Git credential helper',
    }.get(service, 'set up a credential helper (`git config --global credential.helper <name>`)')
    return (f'Git cannot log in to the remote {name} with no prompt',
            f'{helper}; then run {by_hand}')


def push_rows(repo, remote, host, offline):
    """The login of the remote (required) and the push right (optional), from one push dry run.

    No row without a remote, a commit or a Git that a run finds. No text holds the output of
    Git: it can show a URL with a password.
    """
    name = remote[0]
    git = toolcheck.lookup('git', host)[0] if name else None
    if not git or common.run_quiet([git, 'rev-parse', '--verify', '--quiet', 'HEAD'], cwd=repo,
                                   env=host.env)[0] != 0:
        return []
    env = {**toolcheck.child_env(host), **NO_PROMPT, 'GIT_SSH_COMMAND': push_ssh(host.env, repo)}
    argv = [git, '-c', 'credential.interactive=false', *PUSH, name,
            f'HEAD:refs/heads/autopilot-setup-check-{secrets.token_hex(4)}']
    state = push_state(*run_push(argv, env, repo), offline)
    works = row('git_login', True, f'Git logs in to the remote {name} with no prompt')
    unknown = row('git_push', None, 'push access not verified: the server can still refuse a push',
                  required=False)
    if state == 'ready':
        return [works, unknown]
    if state == 'read_only':
        return [works, row(
            'git_push', False,
            f'this login cannot push to the remote {name} (read only): runs keep their commits '
            'local, and an epic stops at `design start`, which must push epic/<slug>',
            'get write access (the push right from the owner, or a key or token that can '
            'write), or use a fork that you can push to', required=False)]
    if state is None:
        return [row('git_login', None,
                    f'autopilot cannot check the login of the remote {name}: no network, no '
                    'answer in time or an unknown error'), unknown]
    return [row('git_login', False, *login_problem(state, remote)), unknown]


def router_rows(repo, env, host, executor, agents):
    """The item of the router decision, none with no key. agents: the agent rows; a CLI that can
    work is asked for first, the executor before the other one."""
    broken = {r['item'] for r in agents if r['ready'] is False}
    clis = sorted(AGENTS, key=lambda name: (f'agent:{name}' in broken, name != executor))
    found = routecheck.check(repo, env, host, clis)
    return [row('router_decision', *found)] if found else []


def report(repo, env, entries=(), cli_args=(), routing=False):
    """{ready, runner_path, items} of the checks.

    env: the environment of the launch (sessions.launch_env). entries: the tool list of the
    chat. cli_args: the runner flags of the request. routing: also one paid router decision,
    when the router is needed. ready is False only when a required item is False.
    """
    host, chat = tools.machine(repo, env), tools.machine(repo, os.environ)
    cfg = gate.effective_config(repo, cli_args)
    cfg['executor'] = executor = cfg.get('executor') or 'claude'
    routed = gate.router_needed(repo, cfg)
    offline = common.detect_host()['network_disabled']
    remote = tools.remote_of(repo)
    with ThreadPoolExecutor(max_workers=8) as pool:
        runner = pool.submit(runner_rows, env, host, repo)
        named = [pool.submit(named_row, name, host, chat, repo)
                 for name in ([ROUTER] if routed else []) + ['git']]
        agents = {name: pool.submit(agent_check, name, repo, cfg, cli_args, env, host, chat,
                                    offline) for name in AGENTS}
        wanted = [pool.submit(repository_row, entry, host, chat) for entry in entries]
        hosted = [pool.submit(host_cli_row, remote, env, host, chat)] \
            if remote[1] in tools.HOST_CLIS else []
        pushed = pool.submit(push_rows, repo, remote, host, offline)
        checks = {name: job.result() for name, job in agents.items()}
        # a codex that cannot work gets no sandbox check
        sandboxed = pool.submit(sandbox_check, repo, cfg, env, host) \
            if checks['codex'][0][0] is not False else None
    logins = agent_rows(repo, cfg, executor, checks, cli_args, env,
                        sandboxed.result() if sandboxed else None)
    items = [*runner.result(), *(job.result() for job in named), python_row(), *logins,
             *local_rows(repo, cfg, routed, cli_args, env),
             *(router_rows(repo, env, host, executor, logins) if routing and routed else []),
             *pushed.result(),
             *(job.result() for job in wanted + hosted)]
    return {'ready': not any(i['required'] and i['ready'] is False for i in items),
            'runner_path': env.get('PATH', ''), 'items': items}
