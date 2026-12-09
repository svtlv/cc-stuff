"""The parsers of the commands of a flow that wait for a later time: `flow wake` and
`flow handoff`."""
from .handoff import cmd_flow_handoff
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

    s = flow.add_parser('handoff', help='end a worker that waits: the driver waits for its '
                                        'session, question or CI checks, and flow next asks for '
                                        'a new one')
    s.add_argument('--flow', required=True)
    s.add_argument('--worker', required=True, help='the label of the claim that hands off')
    what = s.add_mutually_exclusive_group(required=True)
    what.add_argument('--session', help='wait for this runner session, also after a resume; also '
                                        'for a runner prompt that went to the queue')
    what.add_argument('--question', metavar='QID',
                      help='wait for this question (one with no session prompt)')
    what.add_argument('--ci', metavar='URL',
                      help='wait for the checks of this pull or merge request (gh or glab)')
    s.add_argument('--next', required=True, metavar='TEXT',
                   help='one line: what the next worker does')
    s.set_defaults(fn=cmd_flow_handoff)
