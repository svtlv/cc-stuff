"""The setup gate: the local items without which new work cannot start.

It only reads files and looks up commands, so it is quick: it starts no login, version or
template process. Each open item is {item, text, fix}. A text names a file or a key, never a
value.
"""
import os
import shutil
import sys
from pathlib import Path

from . import classifier, notify
from .capabilities import (base_command, codex_command_problem, codex_fallback_blocker,
                           codex_routed, command_found)
from .common import find_cli, ROUTER
from .ini import cli_config_paths, merged, redact, router_config_paths
from .templates import CONFIG_DEST, config_state

PYTHON_MIN = (3, 9)
SETUP = 'run the autopilot-setup skill'
# what makes a value of a notification setting readable for ralphex again
NOTIFY_FIXES = {
    'notify_timeout_ms': 'set a whole number of 0 or more',
    'notify_smtp_port': 'set a port number',
    'notify_smtp_starttls': 'set true or false',
    'notify_on_error': 'set true or false',
    'notify_on_complete': 'set true or false',
}


def routes_through_router(repo, cfg):
    return ROUTER in cfg.get('claude_command', '') + cfg.get('codex_command', '') or \
        codex_routed(repo, cfg)


def router_needed(repo, cfg=None):
    """False only for a repository whose own runner config does not use agrouter.

    cfg: the effective runner settings, else the two config files. repo is None outside a
    repository.
    """
    paths = cli_config_paths(repo)
    if not repo or not paths[-1].exists():
        return True
    return routes_through_router(repo, merged(paths).get('', {}) if cfg is None else cfg)


def repo_config_states(repo, cfg):
    """{path: missing|partial|full} for the configs this repository needs."""
    routed = routes_through_router(repo, cfg)
    return {path: config_state(Path(repo) / path, tool) for tool, path in CONFIG_DEST.items()
            if tool != 'agrouter' or routed}


def item(name, text, fix):
    return {'item': name, 'text': text, 'fix': fix}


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


def codex_problem(repo, cfg, cli_args=None):
    """Why Codex cannot do the work, or None. cli_args: Codex is the fallback of Claude."""
    problem = codex_command_problem(repo, cfg) if cli_args is None \
        else codex_fallback_blocker(repo, cfg, cli_args)
    if problem:
        return problem
    # the routing wrapper is only the command: the router then starts codex itself
    if codex_routed(repo, cfg) and not shutil.which('codex'):
        return 'codex is not installed'
    return None


def agent_items(repo, cfg, executor, cli_args):
    """One item when no agent CLI can do the work: the executor, or the Codex fallback."""
    repo = repo or os.getcwd()  # a wrapper of the global config can have a relative path
    if executor == 'codex':
        problem = codex_problem(repo, cfg)
        return [item('agent', f'the Codex executor cannot start: {problem}',
                     f'install Codex or correct the setting; {SETUP}')] if problem else []
    command = cfg.get('claude_command') or 'claude'
    if base_command(command) == ROUTER:
        command = 'claude'  # the router starts the CLI behind it
    if command_found(repo, command):
        return []
    problem = codex_problem(repo, cfg, cli_args)
    if not problem:
        return []
    name = redact('claude_command', base_command(command))
    return [item('agent', f'{name} is not installed, and Codex cannot take over: {problem}',
                 f'install Claude Code or Codex; {SETUP}')]


def key_items(repo, routed):
    if not routed:
        return []
    state = classifier.state(repo)
    if state['key_set']:
        return []
    section = classifier.section_of(state['provider'])
    return [item('classifier_key', f"the classifier API key of {state['provider']} is not set",
                 f'set api_key in [{section}] of {router_config_paths(repo)[0]}, or set '
                 f'{classifier.KEY_ENV}; with "No router" in autopilot-setup, no key is needed')]


def config_items(repo, cfg):
    """A partial config is advice, not an item: runs work with it."""
    if not repo:
        return []
    return [item(f'repo_config:{path}', f'this repository has no {path}',
                 'run autopilot-setup repo')
            for path, state in repo_config_states(repo, cfg).items() if state == 'missing']


def notification_items(repo):
    """The notification settings that stop every run of ralphex; names only, never a value.

    ralphex reads each file on its own, so a value that it cannot read stops it also when the
    other file replaces it. The channels count as ralphex merges the two files.
    """
    items = []
    for path in cli_config_paths(repo):
        items += [item(f'notify:{key}', f'ralphex cannot read {key} in {path}: every run stops',
                       f'{NOTIFY_FIXES[key]}, or comment the line out')
                  for key in notify.parse_errors(notify.values(path))]
    state = notify.state(repo)
    local = notify.CHANNELS_KEY in state['repo_overrides']
    switch = cli_config_paths(repo)[1 if local else 0]  # the file that turns the channels on
    for channel in state['on']:
        absent = ', '.join(state['channels'][channel]['missing'])
        if absent:
            items.append(item(f'notify:{channel}',
                              f'the {channel} notifications are on without {absent}: every run '
                              'stops', f'set {absent}, or turn {channel} off in {switch}'))
    if state['unknown']:
        names = ', '.join(state['unknown'])
        items.append(item('notify:unknown_channel',
                          f'{notify.CHANNELS_KEY} has an unknown channel ({names}): every run '
                          'stops', f'correct or remove the name in {switch}'))
    return items


def required_items(repo, executor=None, cli_args=()):
    """The open required items of the local checks; [] means that new work can start.

    executor: the one of this start, else `--codex` of cli_args, else the config. repo is None
    outside a repository.
    """
    cfg = merged(cli_config_paths(repo)).get('', {})
    executor = executor or ('codex' if '--codex' in cli_args else cfg.get('executor') or 'claude')
    routed = router_needed(repo, cfg)
    return (tool_items(routed) + agent_items(repo, cfg, executor, cli_args)
            + key_items(repo, routed) + config_items(repo, cfg) + notification_items(repo))
