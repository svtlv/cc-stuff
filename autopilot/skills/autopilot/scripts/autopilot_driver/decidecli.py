"""The debug commands of the decision model (Story 10) and their parsers: `decide start`,
`decide wait` and `decide show`.

cli.build_parser calls add_parsers; only cli imports this module. The rest of the driver calls
`decide.start` and `decide.advance` itself. Each command prints one JSON line. The event text
comes from a file (`--text-file`), never from the command line, and it goes into the job file
only: no output holds it. A wrong call prints one JSON error line and ends with exit code 1.
"""
import time

from . import common, decide, decidejob
from .answers import read_text_file

WAIT_S = 240     # the default time limit of `decide wait`, as `AP wait`
POLL_S = 2       # the time between two advance calls of `decide wait`
SUBJECT_HELP = (
    ('story', 'the story of the event'),
    ('session', 'the subject session (its prompt, its run, its repository)'),
    ('prompt', 'the id of the open prompt of --session'),
    ('file', 'the epic (design-format) or the plan (plan-change)'),
    ('pr', 'the URL of the pull request (ci-failed)'),
)
BRIEF = ('session', 'state', 'outcome', 'problem', 'driver_question')


def add_parsers(sub):
    """Add the `decide` group to the subcommands of the driver."""
    # a description and no help: a help line would change the top help (test_help_is_the_v1_help)
    group = sub.add_parser('decide', description='debug the decision model of a flow event: '
                                                 'start one, wait for it, show its record')
    cmds = group.add_subparsers(dest='decide_cmd', required=True)
    s = cmds.add_parser('start', help='start a decision model for one event of a flow')
    s.add_argument('--flow', required=True)
    s.add_argument('--event', required=True, metavar='KIND',
                   help='the event kind: ' + ', '.join(decidejob.EVENTS))
    s.add_argument('--text-file', required=True, metavar='FILE',
                   help='the event text; it goes into the job file only')
    for key, text in SUBJECT_HELP:
        s.add_argument(f'--{key}', help=text)
    s.add_argument('--timeout', type=int, metavar='S',
                   help=f'the time limit of each start (default {decidejob.START_TIMEOUT_S})')
    s.set_defaults(fn=cmd_decide_start)
    s = cmds.add_parser('wait', help='move a decision on until it is settled or the time ends')
    s.add_argument('decision', metavar='ID', help='the decision id <flow>.d<N>')
    s.add_argument('--timeout', type=int, default=WAIT_S, metavar='S')
    s.set_defaults(fn=cmd_decide_wait)
    s = cmds.add_parser('show', help='print the record of a decision; it changes nothing')
    s.add_argument('decision', metavar='ID', help='the decision id <flow>.d<N>')
    s.set_defaults(fn=cmd_decide_show)


def refused(exc):
    """A wrong call: one JSON error line, exit code 1."""
    common.die(str(exc))


def record(ref):
    """The record of a decision as it is now, with the session of its newest start."""
    flow, did = decide.parse_ref(ref)
    return decide.view(decide.read_record(flow, did))


def cmd_decide_start(args):
    read_text_file(args)  # first: a file that cannot be read starts nothing
    subject = {key: getattr(args, key) for key, _ in SUBJECT_HELP}
    try:
        rec = decide.start(args.flow, args.event, args.text, subject, args.timeout)
    except decide.DecisionError as exc:
        refused(exc)
    if rec is None:
        common.emit({'decision': None, 'session': None, 'state': None,
                     'note': f'the flow {args.flow} is stopping, stopped or done: no model'})
        return
    common.emit({'decision': rec['ref'], **{key: rec.get(key) for key in BRIEF}})


def advance_once(ref):
    """One advance; a busy lock (another caller advances it now) gives the record only."""
    try:
        return decide.advance(ref)
    except common.LockTimeout:
        return record(ref)


def cmd_decide_wait(args):
    end = time.monotonic() + max(0, args.timeout)
    try:
        rec = advance_once(args.decision)
        while rec.get('state') != 'settled' and time.monotonic() < end:
            time.sleep(min(POLL_S, max(0.0, end - time.monotonic())))
            rec = advance_once(args.decision)
    except decide.DecisionError as exc:
        refused(exc)
    common.emit(dict(rec, timed_out=rec.get('state') != 'settled'))


def cmd_decide_show(args):
    try:
        rec = record(args.decision)
    except decide.DecisionError as exc:
        refused(exc)
    common.emit(rec)
