"""The setup commands and their parsers: `classifier`, `notifications`, `tools`, `setup-check`
and `config-changes`.

cli.build_parser calls add_parsers. No output of these commands holds a secret.
"""
import os
import shutil
import sys

from . import (account, classifier, common, configchanges, configwrite, findcli, gate, notify,
               sessions, setupcheck, templates, tools, userconfig)
from .ini import cli_config_paths, in_repository, ralphex_items, router_config_paths

ROUTER_FIX = ('install agrouter with the autopilot-setup skill (references/install.md), then run '
              'the same command again')
RUNNER_FIX = ('install ralphex.windows with the autopilot-setup skill (references/install.md), '
              'then run the same command again')


def refuse_repository(path):
    if in_repository(path):
        common.die(f'{path} is inside a Git repository, so autopilot does not write it: '
                   'edit the file by hand')


def fail(error, path, **fields):
    """A refusal that the skill can act on: ok false with an error name, exit code 1."""
    common.emit({'ok': False, 'error': error, 'path': str(path), **fields})
    sys.exit(1)


def write_provider(path, provider):
    """Select provider in the global router config path; True when the file changed. When the
    repository file selects it already, the global file gets only the key line."""
    refuse_repository(path)
    if userconfig.needs_template(path) and not shutil.which(common.ROUTER):
        fail('agrouter_missing', path, fix=ROUTER_FIX)
    own = classifier.state(common.git_root())['repo_provider']
    return userconfig.apply(path, classifier.provider_lines(provider, path, own), 'agrouter',
                            templates.router_template,
                            replace={('agrouter', 'classifier_provider')})


def cmd_classifier(args):
    path = router_config_paths(None)[0]
    try:
        changed = write_provider(path, args.provider) if args.provider else False
        state = classifier.state(common.git_root())
        section = classifier.section_of(args.provider or state['provider'])
        line = userconfig.line_of(userconfig.read_text(path), section, 'api_key')
    except (OSError, ValueError) as exc:  # the text names a file or one byte, never a value
        common.die(f'cannot read or write a router config ({path}, or .agrouter/config of '
                   f'the repository): {exc}')
    common.emit({'ok': True, 'path': str(path), 'exists': path.exists(), 'changed': changed,
                 'section': section, 'line': line,
                 'editor': userconfig.editor_command(path, line), **state})


def write_runner(path, wanted, replace=()):
    """Make the wanted lines active in the global runner config path; True when it changed."""
    if userconfig.needs_template(path) and not findcli.find_cli():
        fail('ralphex_missing', path, fix=RUNNER_FIX)
    return userconfig.apply(path, wanted, 'ralphex', templates.runner_template, replace=replace)


def prepare_channel(path, channel):
    """Add the empty value lines of channel; the fields that tell the user where to type."""
    keys = notify.prepare_keys(channel)
    changed = write_runner(path, [(None, key, '') for key in keys])
    if not common.WINDOWS:
        os.chmod(path, 0o600)  # the file now takes a secret
    text = userconfig.read_text(path)
    lines = {key: userconfig.line_of(text, None, key, ralphex_items) for key in keys}
    absent = notify.missing(notify.values(path), channel)
    return {'changed': changed, 'lines': lines,
            'editor': userconfig.editor_command(path, lines[(absent or keys)[0]])}


def switch_channel(path, repo, channel, on):
    """Put channel into notify_channels of the global file, or take it out."""
    if on:
        absent = notify.lacking(repo, channel)
        if absent:
            fail('missing_values', path, channel=channel, missing=absent)
    line = notify.switched(path, channel, on)
    return {'changed': bool(line) and write_runner(path, [line], replace={line[:2]})}


def test_channel(path, channel):
    """One test message with the values of the global file only: a repository chooses nothing."""
    data = notify.values(path)
    absent = notify.missing(data, channel)
    if absent:
        fail('missing_values', path, channel=channel, missing=absent)
    bad = notify.bad_values(data, channel)
    if bad:
        fail('bad_values', path, channel=channel, keys=bad)
    error = notify.send(data, channel)
    if error is not None:
        fail('send_failed', path, channel=channel, detail=error)
    return {'changed': False, 'sent': channel}


def cmd_notifications(args):
    path = cli_config_paths(None)[0]
    channel = args.prepare or args.on or args.off
    if channel:
        refuse_repository(path)
    try:
        repo = common.git_root()
        if args.prepare:
            done = prepare_channel(path, channel)
        elif args.test:
            done = test_channel(path, args.test)
        elif channel:
            done = switch_channel(path, repo, channel, bool(args.on))
        else:
            done = {'changed': False}
        state = notify.state(repo)
    except (OSError, ValueError) as exc:  # the text names a file or one byte, never a value
        common.die(f'cannot read or write a runner config ({path}, or .ralphex/config of '
                   f'the repository): {exc}')
    common.emit({'ok': True, 'path': str(path), 'exists': path.exists(), **done, **state})


def tool_list(name):
    """The entries of the tool list file name (`-`: stdin); none without a name."""
    try:
        return tools.read_list(name) if name else []
    except (OSError, ValueError) as exc:
        common.die(f'cannot read the tool list {name}: {exc}')


def cmd_tools(args):
    entries = tool_list(args.list)
    common.emit({'ok': True, **tools.report(common.git_root(), entries)})


def cmd_setup_check(args):
    entries = tool_list(args.repo_tools)
    # the environment of the launch of new work, so a check sees what a run gets
    env = sessions.launch_env(account.current(), path_rule=True)
    common.emit({'ok': True, **setupcheck.report(common.git_root(), env, entries,
                                                 getattr(args, 'cli_args', ()), args.routing)})


def cmd_config_changes(args):
    operation = args.value is not None or args.value_stdin or args.comment_out \
        or args.rename is not None
    if args.set is not None:
        if not (args.scope and operation):
            common.die('--set needs --scope and one of --value, --value-stdin, --comment-out or '
                       '--rename')
    elif args.scope or args.write or operation:
        common.die('--scope, --value, --value-stdin, --comment-out, --rename and --write need '
                   '--set <id>')
    repo = common.git_root()
    # a repository with no router needs no check and no change of agrouter
    run = configwrite.cmd_set if args.set is not None else configchanges.cmd_config_changes
    run(args, repo, gate.router_needed(repo, gate.effective_config(repo)))


def add_parsers(sub):
    s = sub.add_parser('classifier', description=(
        'The classifier of agrouter in the global config: the provider, whether a key is set, '
        'and the line and command to edit it. It never prints a key.'))
    s.add_argument('--provider', choices=classifier.PROVIDERS,
                   help='select this provider and add its api_key line (without it: only read)')
    s.set_defaults(fn=cmd_classifier)

    s = sub.add_parser('notifications', description=(
        'The notification channels of ralphex: which are on, which values are missing and which '
        'a repository overrides. It writes only the global config and never prints a value. '
        '--test sends one message. (`notify` sends a desktop notification.)'))
    action = s.add_mutually_exclusive_group()
    action.add_argument('--prepare', choices=notify.CHANNELS,
                        help='add the empty value lines of this channel, mode 0600')
    action.add_argument('--on', choices=notify.CHANNELS,
                        help='add this channel to notify_channels when no value is missing')
    action.add_argument('--off', choices=notify.CHANNELS,
                        help='take this channel out of notify_channels; its values stay')
    action.add_argument('--test', choices=notify.CHANNELS,
                        help='send one test message with the values of the global config')
    s.set_defaults(fn=cmd_notifications)

    s = sub.add_parser('tools', description=(
        'The tools of autopilot, the agents and this repository: found, starts, version, login '
        'and the install command. It installs nothing. Without --list it reports the system, '
        'the package manager and the first two groups.'))
    s.add_argument('--list', metavar='FILE|-', help=(
        'the repository tool list: a JSON list of {command, version, version_args, source, why, '
        'package}, from a file or from stdin'))
    s.set_defaults(fn=cmd_tools)

    s = sub.add_parser('setup-check', description=(
        'The final check of setup, in the environment of a run: the tools and the commands that '
        'a run starts, the agent logins, the setup items of the repository, one push dry run and '
        'the gh or glab login. Give the runner flags of the request after `--`. Without '
        '--routing it sends no paid request.'))
    s.add_argument('--repo-tools', metavar='FILE|-',
                   help='the tool list of this repository (JSON, as `tools --list`)')
    s.add_argument('--routing', action='store_true', help=(
        'also make one paid router decision with the classifier key, when the repository uses '
        'the router: agrouter can send the question again after an overload answer, until its '
        'short timeout'))
    s.set_defaults(fn=cmd_setup_check)

    s = sub.add_parser('config-changes', description=(
        'The settings that a new version of ralphex, agrouter or autopilot changed in its config '
        'template (new keys, other built-in values, other comment text), and the settings of the '
        'user files that are removed or not valid. The list shows no value of a user file. '
        '--answer answers a change, so it does not come back. --set shows the lines that one '
        'change would write, with no secret; it writes only with --write.'))
    what = s.add_mutually_exclusive_group()
    what.add_argument('--answer', action='append', metavar='ID=applied|keep',
                      help='remember the answer of one change; give it again for each change')
    what.add_argument('--set', metavar='ID', help='the change to put into a config file')
    s.add_argument('--scope', choices=configwrite.SCOPES,
                   help='with --set: the global file of the tool (user) or the repository file')
    how = s.add_mutually_exclusive_group()
    how.add_argument('--value', help='with --set: the value of the key')
    how.add_argument('--value-stdin', action='store_true',
                     help='with --set: read the value from stdin')
    how.add_argument('--comment-out', action='store_true',
                     help='with --set: comment the line out')
    how.add_argument('--rename', metavar='KEY',
                     help='with --set: give the line a new key from the candidates of the change')
    s.add_argument('--write', action='store_true',
                   help='with --set: write the file; without it, only show the lines')
    s.set_defaults(fn=cmd_config_changes)
