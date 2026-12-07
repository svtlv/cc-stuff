"""The final check of setup: each part that new work needs, used one time.

It looks up and starts the commands that a run starts, in the environment of the launch. Each
item is {item, required, ready, text, fix}: ready is True, False, or None when the driver cannot
check it, which never blocks. A command that a repository file sets never starts, and no check
goes through a routing wrapper or `agrouter exec`: that can send a paid request. No text holds a
config value or the output of a tool.
"""
import os
from concurrent.futures import ThreadPoolExecutor

from . import capabilities, common, gate, toolcheck, tools
from .common import CLI_NAMES, ROUTER
from .findcli import find_cli
from .ini import cli_config_paths, merged, redact, router_config_paths

AGENTS = tools.AGENTS
LOGINS = {'claude': 'claude auth login', 'codex': 'codex login'}
SCRIPT_HEAD = 65536  # the part of a command of the user that is read for the router


def row(name, ready, text, fix=None, required=True):
    return {'item': name, 'required': required, 'ready': ready, 'text': text,
            'fix': None if ready else fix}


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
        starts, versions = toolcheck.probe(path, host, version_args, known=True)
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


def runner_row(env, host, repo):
    command = find_cli(env)
    result = program(command, host, repo) if command else {'found': False}
    other = None if result['found'] else find_cli()  # the runner that the chat finds
    folder = os.path.dirname(other) if other and os.path.isfile(other) else None
    return tool_row('ralphex', CLI_NAMES[0], 'the plan runner (ralphex.windows)', result, host,
                    folder)


def named_row(name, host, chat, repo):
    """The row of a tool that a run finds by its name: agrouter or git."""
    result = program(name, host, repo)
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
    """True when the repository file chooses the command: its text is untrusted."""
    if key == 'claude_command' and gate.flag_value(cli_args, '--claude-command') is not None:
        return False
    return bool(repo) and key in merged(cli_config_paths(repo)[1:]).get('', {})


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
    routed = capabilities.codex_routed(repo or host.cwd, cfg) if name == 'codex' \
        else ROUTER in cfg.get('claude_command', '')
    status = capabilities.codex_status if name == 'codex' else capabilities.claude_status
    ok, why = status(merged(router_config_paths(repo)) if routed else None, path=result['path'],
                     env=env)
    state = capabilities.agent_state({'usable': ok, 'reason': why}, offline)
    if why in (capabilities.CLAUDE_LOGGED_OUT, capabilities.CODEX_LOGGED_OUT):
        return state, f'run: {LOGINS[name]}'
    return state, gate.SETUP


def agent_rows(repo, cfg, executor, checks, cli_args, env):
    """The rows of claude and codex.

    The executor is required. When Claude cannot work, the Codex fallback is; when neither can,
    both are, and one of the two is sufficient. checks: {name: (state, fix)} of agent_check.
    """
    folder = repo or os.getcwd()

    def judged(name, run_by=None, **options):
        checked = checks[name][0]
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
    rows = []
    for name in AGENTS:
        ready, why = states[name]
        text = f'{name} is installed and logged in' if ready else why
        if ready is False and name == executor and executor not in needed:
            text = f'{why}: runs use the Codex executor'
        fix = (checks[name][1] or gate.SETUP) if ready is False else None
        rows.append(row(f'agent:{name}', ready, text, fix, name in needed))
    return rows


def local_rows(repo, cfg, routed, cli_args, env):
    """The items of the gate that need only files: the key, the configs and the notifications."""
    groups = []
    if routed:
        groups.append(('classifier_key', 'the classifier API key is set',
                       gate.key_items(repo, routed, env)))
    if repo:
        groups.append(('repo_configs', 'the repository configs are there',
                       gate.config_items(repo, cfg)))
    groups.append(('notification_settings', 'no notification setting stops a run',
                   gate.notification_items(repo, cli_args)))
    rows = []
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


def report(repo, env, entries=(), cli_args=()):
    """{ready, runner_path, items} of the fast checks.

    env: the environment of the launch (sessions.launch_env). entries: the tool list of the
    chat. cli_args: the runner flags of the request. ready is False only when a required item
    is False.
    """
    host, chat = tools.machine(repo, env), tools.machine(repo, os.environ)
    cfg = gate.effective_config(repo, cli_args)
    cfg['executor'] = executor = cfg.get('executor') or 'claude'
    routed = gate.router_needed(repo, cfg)
    offline = common.detect_host()['network_disabled']
    remote = tools.remote_of(repo)
    with ThreadPoolExecutor(max_workers=8) as pool:
        runner = pool.submit(runner_row, env, host, repo)
        named = [pool.submit(named_row, name, host, chat, repo)
                 for name in ([ROUTER] if routed else []) + ['git']]
        agents = {name: pool.submit(agent_check, name, repo, cfg, cli_args, env, host, chat,
                                    offline) for name in AGENTS}
        wanted = [pool.submit(repository_row, entry, host, chat) for entry in entries]
        hosted = [pool.submit(host_cli_row, remote, env, host, chat)] \
            if remote[1] in tools.HOST_CLIS else []
    checks = {name: job.result() for name, job in agents.items()}
    items = [runner.result(), *(job.result() for job in named), python_row(),
             *agent_rows(repo, cfg, executor, checks, cli_args, env),
             *local_rows(repo, cfg, routed, cli_args, env),
             *(job.result() for job in wanted + hosted)]
    return {'ready': not any(i['required'] and i['ready'] is False for i in items),
            'runner_path': env.get('PATH', ''), 'items': items}
