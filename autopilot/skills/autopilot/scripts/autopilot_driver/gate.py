"""The setup gate: the items without which new work cannot start, and the setup case.

It only reads files and looks up commands, so it is quick: it starts no login or template
process. Only `epic_items` reads a runner version, and only for an epic. It reads the version
record: `tool_info` starts `--version` only when the record is missing. A caller that has run
such checks gives their results
(tool rows and login states) as arguments, and the config changes come from the record of the
last detection.
Each open item is {item, text, fix}. A text names a file, a key or a tool, never a value. The
reason of a failed Codex sandbox check is its last error line.
"""
import os
import shutil
import sys
from pathlib import Path

from . import classifier, common, configchanges, notify
from .capabilities import (base_command, CLAUDE_LOGGED_OUT, CODEX_LOGGED_OUT, codex_routed,
                           executor_of, executor_state, runner_has_design)
from .common import CLI_NAMES, ROUTER
from .findcli import find_cli
from .ini import (cli_config_paths, ini_active, is_secret_key, read_config, redact,
                  router_config_paths, runner_settings, unquote)
from .templates import CONFIG_DEST, config_state

PYTHON_MIN = (3, 9)
SETUP = 'run the autopilot-setup skill'
# how an optional config change reads
CHANGED = {'new': 'has a new setting', 'default': 'has another built-in value for',
           'choice': 'describes in a new way'}
# what makes a value of a notification setting readable for ralphex again
NOTIFY_FIXES = {
    'notify_timeout_ms': 'set a whole number of 0 or more',
    'notify_smtp_port': 'set a port number',
    'notify_smtp_starttls': 'set true or false',
    'notify_on_error': 'set true or false',
    'notify_on_complete': 'set true or false',
}


def flag_value(cli_args, flag):
    """The value of a runner flag in both of its forms (the last one counts), or None."""
    value = None
    for i, arg in enumerate(cli_args):
        if arg.startswith(flag + '='):
            value = arg[len(flag) + 1:]
        elif arg == flag and i + 1 < len(cli_args):
            value = cli_args[i + 1]
    return value


def config_paths(repo, cli_args=()):
    """The runner config files of a request: `--config-dir` replaces the global folder."""
    paths = cli_config_paths(repo)
    folder = flag_value(cli_args, '--config-dir')
    if folder:  # the runner starts in the repository root
        paths[0] = Path(repo or os.getcwd(), os.path.expanduser(folder), 'config')
    return paths


def effective_config(repo, cli_args=()):
    """The runner settings that a run with these flags uses: the flags over the repository file
    over the global file. `executor` is `codex` with `--codex`."""
    cfg = runner_settings(config_paths(repo, cli_args))
    for flag, key in (('--claude-command', 'claude_command'), ('--claude-args', 'claude_args')):
        value = flag_value(cli_args, flag)
        if value is not None:
            cfg[key] = value
    if cfg.get('executor'):
        cfg['executor'] = executor_of(cfg)
    if '--codex' in cli_args:
        cfg['executor'] = 'codex'
    return cfg


def routes_through_router(repo, cfg):
    # the Codex executor never starts claude_command
    claude = '' if cfg.get('executor') == 'codex' else cfg.get('claude_command', '')
    return ROUTER in claude + cfg.get('codex_command', '') or codex_routed(repo, cfg)


def router_needed(repo, cfg=None):
    """False only for a repository whose own runner config does not use agrouter.

    cfg: the effective runner settings, else the two config files. repo is None outside a
    repository.
    """
    paths = cli_config_paths(repo)
    if not repo or not paths[-1].exists():
        return True
    return routes_through_router(repo, runner_settings(paths) if cfg is None else cfg)


def repo_config_states(repo, cfg):
    """{path: missing|partial|full} for the configs this repository needs."""
    routed = routes_through_router(repo, cfg)
    return {path: config_state(Path(repo) / path, tool) for tool, path in CONFIG_DEST.items()
            if tool != 'agrouter' or routed}


def item(name, text, fix):
    return {'item': name, 'text': text, 'fix': fix}


def line(entry):
    """An open item as one line of text."""
    return f"{entry['text']}: {entry['fix']}"


def tool_items(routed):
    items = []
    runner = find_cli()  # AUTOPILOT_CLI comes back also when no such file exists
    if not runner or not (shutil.which(runner) or Path(runner).is_file()):
        items.append(item('ralphex', 'the plan runner (ralphex.windows) is not installed', SETUP))
    if routed and not shutil.which(ROUTER):
        items.append(item('agrouter', 'the model router (agrouter) is not installed', SETUP))
    if not shutil.which('git'):
        items.append(item('git', 'Git is not installed', SETUP))
    if sys.version_info[:2] < PYTHON_MIN:
        items.append(item('python', 'Python is older than {}.{}'.format(*PYTHON_MIN),
                          'update Python to the latest stable version'))
    return items


def installed(name):
    """The state of the CLI name by a PATH lookup only: it starts nothing."""
    return (True, None) if shutil.which(name) else (False, f'{name} is not installed')


def agent_items(repo, cfg, executor, cli_args):
    """One item when no agent CLI can do the work: the executor, or the Codex fallback."""
    repo = repo or os.getcwd()  # a wrapper of the global config can have a relative path
    if executor == 'codex':
        works, problem = executor_state(repo, cfg, 'codex', installed('codex'))
        return [item('agent', f'the Codex executor cannot start: {problem}',
                     f'install Codex or correct the setting; {SETUP}')] if works is False else []
    if executor_state(repo, cfg, 'claude', installed('claude'))[0] is not False:
        return []
    works, problem = executor_state(repo, cfg, 'codex', installed('codex'), fallback=True,
                                    cli_args=cli_args)
    if works is not False:
        return []
    command = cfg.get('claude_command') or 'claude'
    if base_command(command) == ROUTER:
        command = 'claude'  # the router starts the CLI behind it
    name = redact('claude_command', base_command(command))
    return [item('agent', f'{name} is not installed, and Codex cannot take over: {problem}',
                 f'install Claude Code or Codex; {SETUP}')]


def agent_way(name, why):
    """What the user does for the CLI name that cannot work because of why."""
    label = {'claude': 'Claude Code', 'codex': 'Codex'}[name]
    if why == f'{name} is not installed':
        return f'install {label}'
    if why in (CLAUDE_LOGGED_OUT, CODEX_LOGGED_OUT, f'{name} is not logged in'):
        return f"log in with {'claude auth login' if name == 'claude' else 'codex login'}"
    if 'does not start' in why or 'is older than' in why:
        return f'reinstall or upgrade {label}'
    return 'correct the setting'  # the reason names it


def login_items(repo, cfg, executor, states, cli_args=(), repair=None):
    """The `agent` item when the logins leave no agent that can do the work.

    states: {'claude': (True | False | None, reason), 'codex': ...}; None never blocks. The
    codex state is the one of the work. repair: what repairs the Codex sandbox, when its failed
    check is why Codex cannot work.
    """
    repo = repo or os.getcwd()
    if executor == 'codex':
        works, why = executor_state(repo, cfg, 'codex', states['codex'])
        return [] if works is not False else [
            item('agent', f'the Codex executor cannot work: {why}',
                 f"{repair or agent_way('codex', why)}; {SETUP}")]
    works, why = executor_state(repo, cfg, 'claude', states['claude'])
    if works is not False:
        return []
    other, blocked = executor_state(repo, cfg, 'codex', states['codex'], fallback=True,
                                    cli_args=cli_args)
    if other is not False:
        return []
    # name no command of a CLI that is not installed: one agent can be the only one here
    ways = [agent_way('claude', why)]
    state, reason = states['codex']
    if repair:
        ways.append(repair)
    elif state is False and reason != 'codex is not installed':
        ways.append(agent_way('codex', reason))
    return [item('agent', f'{why}, and Codex cannot take over: {blocked}',
                 f"{', or '.join(ways)}; {SETUP}")]


def broken_tool_items(rows):
    """A needed autopilot tool that is there and does not start (rows of a full tool check)."""
    return [item('ralphex' if row['name'] == CLI_NAMES[0] else row['name'],
                 f"{row['command']} does not start", SETUP)
            for row in rows
            if row['group'] == 'autopilot' and row['needed'] and row['starts'] is False]


def repo_tool_items(rows):
    """The tools of the repository list that are missing, do not start or have a wrong version.

    A refused entry, a tool that is only inside the repository and a state that the driver
    cannot tell (None) never block.
    """
    items = []
    for row in rows:
        if row['group'] != 'repository' or row.get('error') or row['repo_only']:
            continue
        name = row['command']
        if not row['found']:
            text = f'{name} is not installed'
        elif row['starts'] is False:
            text = f'{name} does not start'
        elif row['fits'] is False:
            text = f"{name} {row['wanted']} is needed, found {row['version'] or 'no version'}"
        else:
            continue
        fix = f"run: {row['install']}" if row['install'] else \
            'install it with autopilot-setup, or correct the entry of the tool list'
        items.append(item(f'repo_tool:{name}', f'{text} (this repository needs it)', fix))
    return items


def host_cli_items(rows):
    """gh or glab of the remote when it is missing, broken or logged out. It is optional."""
    items = []
    for row in rows:
        name = row['name']
        if row['group'] != 'agents' or name in ('claude', 'codex'):
            continue
        if not row['found']:
            state = 'is not installed'
            fix = f"run: {row['install']}" if row['install'] else SETUP
        elif row['starts'] is False:
            state, fix = 'does not start', SETUP
        elif row['login'] is False:
            state, fix = 'is not logged in', f'run: {name} auth login'
        else:
            continue
        items.append(item(name, f'{name} {state}: autopilot can push, but it opens no pull '
                                'request', fix))
    return items


def others_can_read(path):
    try:
        return bool(os.stat(path).st_mode & 0o044)
    except OSError:
        return False


def readable_secret_files(repo):
    """The configs with a secret that other users of this computer can read; [] on Windows.

    These are a router config with a key and the global runner config with a notification
    secret.
    """
    if common.WINDOWS:
        return []
    found = [path for path in router_config_paths(repo) if others_can_read(path) and any(
        is_secret_key(key) and unquote(value).strip()
        for _, key, value in ini_active(read_config(path)))]
    runner = cli_config_paths(repo)[0]
    if others_can_read(runner) and any(
            value and is_secret_key(key) for key, value in notify.values(runner).items()):
        found.append(runner)
    return [str(path) for path in found]


def setup_case(required, configured, problems):
    """'new', 'problems' or 'ready'; the first match wins.

    configured: a runner config or the global router config exists. problems: there is
    something to fix that does not stop new work.
    """
    if not configured or any(entry['item'] == 'classifier_key' for entry in required):
        return 'new'
    return 'problems' if required or problems else 'ready'


def key_items(repo, routed, env=None):
    if not routed:
        return []
    state = classifier.state(repo, env)
    if state['key_set']:
        return []
    section = classifier.section_of(state['provider'])
    return [item('classifier_key', f"the classifier API key of {state['provider']} is not set",
                 f'set api_key in [{section}] of {router_config_paths(repo)[0]}, or set '
                 f'{classifier.KEY_ENV}; with "No router" in autopilot-setup, no key is needed')]


def router_place_items(repo, routed):
    """The classifier settings in the repository router config that belong in the config of the
    user: an address (`url`), a key (`api_key`) and an unknown provider.

    A run sends the key of the user to the address of the repository, and a decision model is
    not routed at all. A text names no section and no value of the repository file.
    """
    if not repo or not routed:
        return []
    found = classifier.repo_classifier_keys(repo)
    own, user = '.agrouter/config', router_config_paths(repo)[0]
    keys = {entry.rsplit(' ', 1)[-1] for entry in found}
    sections = [name for name in map(classifier.section_of, classifier.PROVIDERS)
                if f'[{name}] url' in found]
    unset = ' and '.join(f'`config-unset {own} url --section {name}`' for name in sections)
    fixes = {
        'url': (f'sets the classifier address `url`, which belongs in {user}',
                f"comment the line out{f' with {unset}' if unset else ''}: agrouter knows the "
                'addresses of typesafe and openai. Set another address in the same section of '
                f'{user}'),
        'api_key': (f'sets a classifier `api_key`, which belongs in {user}',
                    f'delete the line and set the key in the same section of {user}. Make a new '
                    'key when the file was committed'),
        'classifier_provider': ('names an unknown `classifier_provider`',
                                'set it to typesafe or openai'),
    }
    return [item(f'router_place:{key}', f'{own} of this repository {text}', f'{fix}; {SETUP}')
            for key, (text, fix) in fixes.items() if key in keys]


def config_items(repo, cfg):
    """A partial config is advice, not an item: runs work with it."""
    if not repo:
        return []
    return [item(f'repo_config:{path}', f'this repository has no {path}',
                 'run autopilot-setup repo')
            for path, state in repo_config_states(repo, cfg).items() if state == 'missing']


def notification_items(repo, cli_args=()):
    """The notification settings that stop every run of ralphex; names only, never a value.

    ralphex reads each file on its own, so a value that it cannot read stops it also when the
    other file replaces it. The channels count as ralphex merges the two files.
    """
    paths = config_paths(repo, cli_args)
    datas = [notify.values(path) for path in paths]
    found = notify.stoppers(datas)
    local = len(datas) > 1 and notify.CHANNELS_KEY in notify.overrides(datas[1])
    switch = paths[1 if local else 0]  # the file that turns the channels on
    items = [item(f'notify:{key}', f'ralphex cannot read {key} in {paths[number]}: every run stops',
                  f'{NOTIFY_FIXES[key]}, or comment the line out')
             for kind, key, number in found if kind == 'parse']
    lacking = {}
    for kind, key, channel in found:
        if kind == 'missing':
            lacking.setdefault(channel, []).append(key)
    for channel, keys in lacking.items():
        absent = ', '.join(keys)
        items.append(item(f'notify:{channel}',
                          f'the {channel} notifications are on without {absent}: every run stops',
                          f'set {absent}, or turn {channel} off in {switch}'))
    names = ', '.join(name for kind, _, name in found if kind == 'unknown')
    if names:
        items.append(item('notify:unknown_channel',
                          f'{notify.CHANNELS_KEY} has an unknown channel ({names}): every run '
                          'stops', f'correct or remove the name in {switch}'))
    return items


def change_item(change):
    """The item of one open config change; its id is the one that `config-changes` takes."""
    name, tool, section = f"config:{change['id']}", change['tool'], change['section']
    key = change['key']
    key = f'[{section}] {key}' if section and key else key or f'section [{section}]'
    if change['kind'] == 'invalid':
        return item(name, f"{tool} cannot read {key} in {change['file']}: the value or the key is "
                          'not valid', 'correct the line or comment it out, then run the '
                                       'autopilot-setup skill, which checks it again')
    if change['kind'] == 'removed':
        return item(name, f"{tool} {change['version']} removed the setting {key}, and "
                          f"{change['file']} sets it",
                    'comment the line out, or keep it with config-changes --answer '
                    f"{change['id']}=keep; {SETUP}")
    return item(name, f"{tool} {change['version']} {CHANGED[change['kind']]} {key}",
                f'{SETUP}, or keep the built-in value')


def change_items(repo, routed, cli_args=()):
    """(required, optional) items of the open config changes. A removed setting that a user file
    sets and a value that is not valid are required. It starts no process and writes nothing."""
    files = configchanges.config_files(repo, config_paths(repo, cli_args))
    required, optional = [], []
    for change in configchanges.open_changes(repo, routed, files):
        bucket = required if change['kind'] in configchanges.REQUIRED else optional
        bucket.append(change_item(change))
    return required, optional


def required_items(repo, executor=None, cli_args=()):
    """The open required items of the local checks; [] means that new work can start.

    executor: the one of this start, else the one of the effective config of the runner flags
    cli_args. repo is None outside a repository.
    """
    cfg = effective_config(repo, cli_args)
    cfg['executor'] = executor = executor or cfg.get('executor') or 'claude'
    routed = router_needed(repo, cfg)
    return (tool_items(routed) + agent_items(repo, cfg, executor, cli_args)
            + key_items(repo, routed) + router_place_items(repo, routed)
            + config_items(repo, cfg)
            + notification_items(repo, cli_args) + change_items(repo, routed, cli_args)[0])


def require_ready(repo, cli_args=()):
    """End the command before new work when a required item is open: the error lists each one
    with its fix. Work that exists already (a flow, a resume, a continued journal) never
    comes here."""
    items = required_items(repo, cli_args=cli_args)
    if items:
        common.die('the setup is not complete, so nothing starts. Fix each item, then run the '
                   'command again:\n' + '\n'.join(f'- {line(entry)}' for entry in items))


def epic_items():
    """The items that only an epic needs: [] or the item `epic_runner`.

    The runner is the one of this process (find_cli), as `doctor` reports it. A missing runner
    (the general gate says that) and an unknown version never block. It is no part of
    `required_items`, so a SIMPLE flow and the timed offer of optional items ignore it.
    """
    runner = find_cli()
    if not runner or runner_has_design(runner) is not False:
        return []
    return [item('epic_runner', 'the plan runner is older than v1.7.0-windows.7 and cannot write '
                                'an epic', f'upgrade it: {SETUP}')]


def epic_refusal(command='flow kind'):
    """The refusal text of an epic: one line for each open item, then the next step (run command
    again); None when no item is open."""
    items = epic_items()
    if not items:
        return None
    return '\n'.join([f'- {line(entry)}' for entry in items]
                     + [f'run {command} again after the upgrade'])


def require_epic():
    """End `flow start` when the item of an epic is open: the error lists each item with its fix
    and says to run flow start again after the upgrade. `flow start` makes no flow before it."""
    refusal = epic_refusal('flow start')
    if refusal:
        common.die(refusal)
