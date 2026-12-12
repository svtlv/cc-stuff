"""The commands of the change requests (Story 13) and their parsers: `change add`, `change list`
and `change show`.

cli.build_parser calls add_parsers; only cli imports this module. Each command prints one JSON
line. Only `change show` prints the text of a change. A wrong call prints one JSON error line with
no part of the text, writes nothing and ends with exit code 1. A change that is refused at once
(a merged story, a flow that stops) is a record, not an error: exit code 0.
"""
from . import changes, flows
from .answers import read_text_file


def add_parsers(sub):
    """Add the `change` group to the subcommands of the driver."""
    # a description and no help: a help line would change the top help (test_help_is_the_v1_help)
    group = sub.add_parser('change', description='ask for a change of a story or of the whole '
                                                 'flow (driver_steps = on): the conductor '
                                                 'applies it at the next safe point')
    cmds = group.add_subparsers(dest='change_cmd', required=True)
    s = cmds.add_parser('add', help='record a change request')
    s.add_argument('--flow', required=True)
    s.add_argument('--step', help='the story of the change (default: each story that is not '
                                  'merged; a simple flow has one story)')
    text = s.add_mutually_exclusive_group(required=True)
    text.add_argument('--text', help='what to change; no secret and no name of a secret key')
    text.add_argument('--text-file', metavar='FILE',
                      help='read --text from a file (no shell quoting)')
    s.set_defaults(fn=cmd_change_add)
    s = cmds.add_parser('list', help='the changes of a flow and their states, with no text')
    s.add_argument('--flow', required=True)
    s.set_defaults(fn=cmd_change_list)
    s = cmds.add_parser('show', help='one change with its text and the state of each story')
    s.add_argument('change', metavar='ID', help='the change id <flow>.c<N>')
    s.set_defaults(fn=cmd_change_show)


def cmd_change_add(args):
    read_text_file(args)  # first: a file that cannot be read records nothing
    flows.run_flow_command(lambda: changes.brief(changes.add(args.flow, args.step, args.text)))


def list_changes(flow):
    flows.require_flow(flow)
    return {'flow': flow, 'changes': [changes.brief(found) for found in changes.views(flow)]}


def cmd_change_list(args):
    flows.run_flow_command(list_changes, args.flow)


def cmd_change_show(args):
    flows.run_flow_command(lambda: changes.view(*changes.parse_ref(args.change)))
