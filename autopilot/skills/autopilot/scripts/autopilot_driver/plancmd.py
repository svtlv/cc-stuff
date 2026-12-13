"""The plan commands: `plan` (also a story plan with --step) and `plan-review`.

The session launch comes from sessions, called through the module (sessions.start_session),
so one test patch reaches every caller. The conductor starts a story plan with start_plan in
this process.
"""
from pathlib import Path

from . import changes, common, sessions
from .common import die
from .flows import FlowError, step_description
from .layout import context_block, detect_layout


def plan_prompt(desc, repo, no_context=False):
    """(runner description, session extra): desc plus the context block, unless switched off."""
    if no_context or not repo:
        return desc, {'context': None}
    layout = detect_layout(repo)
    return f'{desc.rstrip()} {context_block(layout)}', {
        'context': {'files': layout['context_files'],
                    'backlog': layout['folders']['backlog']['path']}}


def start_plan(flow, sid, cli_args=(), max_restarts=2, report=False, desc=None,
               no_context=False, block=''):
    """Start the runner's plan creation (--plan) of story sid of flow, or of desc with no story
    (sid None): a session of kind plan. Returns the session id.

    With report=False (the conductor) it prints nothing; a refusal still ends with `die`
    (SystemExit), which the caller catches. The checks come in the order of `plan`: the
    refusal of the flow, the story description, then the setup gate. desc replaces the brief
    of the story. The runner also gets the changes that the story applied (`story_block`), and with
    no conductor at work the open ones too (`take_open`). A simple flow has no story here: its
    caller gives them (block). The target of the session does not hold them: it is an output, and
    the launcher and the watchdog compare it. The defaults are the ones of `plan`."""
    cli_args = list(cli_args)
    sessions.refuse_launch(flow)
    repo = common.git_root()
    step_extra = {}
    if sid is not None:
        if not flow:
            die('--step needs --flow: the step belongs to the design of a flow')
        try:
            brief, step_extra = step_description(flow, sid, repo)
        except FlowError as exc:
            die(str(exc))
        changes.take_open(flow, step_extra['step'])
        desc, block = desc or brief, changes.story_block(flow, step_extra['step'])
    if not desc:
        die('plan needs --desc, or --flow and --step for a story of a design')
    sessions.require_setup(flow, cli_args)
    text = f'{desc.rstrip()} {block}' if block else desc
    prompt, extra = plan_prompt(text, repo, no_context)
    result = sessions.start_session('plan', desc, cli_args, max_restarts, flow,
                                    extra={**step_extra, **extra}, prompt=prompt, report=report)
    return result['session']


def cmd_plan(args):
    start_plan(args.flow, getattr(args, 'step', None), args.cli_args, args.max_restarts,
               report=True, desc=args.desc, no_context=getattr(args, 'no_context', False))


def cmd_plan_review(args):
    """The runner's own review of an existing plan file (--plan-review), relayed like planning."""
    plan = Path(args.plan)
    if not plan.is_file():
        die(f'plan file not found: {plan}')
    sessions.require_setup(args.flow, args.cli_args)
    sessions.start_session('plan', args.plan, args.cli_args, args.max_restarts, args.flow,
                           extra={'mode': 'review'})
