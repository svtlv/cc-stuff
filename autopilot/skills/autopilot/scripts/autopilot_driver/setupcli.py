"""The setup commands and their parsers: `classifier`.

cli.build_parser calls add_parsers. No output of these commands holds a secret.
"""
import shutil
import sys

from . import classifier, common, templates, userconfig
from .ini import in_repository, router_config_paths

ROUTER_FIX = ('install agrouter with the autopilot-setup skill (references/install.md), then run '
              'the same command again')


def refuse_repository(path):
    if in_repository(path):
        common.die(f'{path} is inside a Git repository, so autopilot does not write it: '
                   'edit the file by hand')


def write_provider(path, provider):
    """Select provider in the global router config path; True when the file changed."""
    refuse_repository(path)
    if userconfig.needs_template(path) and not shutil.which(common.ROUTER):
        common.emit({'ok': False, 'error': 'agrouter_missing', 'path': str(path),
                     'fix': ROUTER_FIX})
        sys.exit(1)
    return userconfig.apply(path, classifier.provider_lines(provider), 'agrouter',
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


def add_parsers(sub):
    s = sub.add_parser('classifier', description=(
        'The classifier of agrouter in the global config: the provider, whether a key is set, '
        'and the line and command to edit it. It never prints a key.'))
    s.add_argument('--provider', choices=classifier.PROVIDERS,
                   help='select this provider and add its api_key line (without it: only read)')
    s.set_defaults(fn=cmd_classifier)
