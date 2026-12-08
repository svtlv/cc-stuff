"""The parsers of the commands of a flow that wait for a later time: `flow wake`."""
from .wakecmd import cmd_flow_wake


def add_parsers(flow):
    """Add the commands to the subcommands of `flow`."""
    s = flow.add_parser('wake', help='record when the chat of a limited flow must wake, or fire '
                                     'that wake-up')
    s.add_argument('--flow', required=True)
    what = s.add_mutually_exclusive_group(required=True)
    what.add_argument('--at', metavar='TIME',
                      help='the wake time (the limit reset plus 2 minutes): epoch seconds or ISO '
                           'text; the same time again changes nothing')
    what.add_argument('--fire', action='store_true',
                      help='the wake-up came: check the account and the quota, then record the '
                           'new reset or print the flow recover plan')
    s.add_argument('--reason', help='with --at: why, in one line (default: usage limit)')
    s.add_argument('--json', action='store_true', help='with --fire: print the result as JSON')
    s.set_defaults(fn=cmd_flow_wake)
