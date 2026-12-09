"""`extend SESSION`: more time for a session prompt, or for the queue question that holds it.

A prompt that an open or answered queue question holds (the rule of `watch.claimed`) takes no
timer of its own: the question has it. So `extend` moves the timer of the question, as
`question extend` does, and an answered question refuses with the error of `question extend`.
Any other prompt takes the inbox message of `answers.cmd_extend`.

This module imports `questions`, so `questions` cannot import it.
"""
from . import answers, common
from .common import read_json
from .delivery import prompt_question
from .flows import flow_questions, run_flow_command
from .questions import extend


def cmd_extend(args):
    """It never takes answer_lock for a held prompt: the queue lock inside `extend` decides,
    and the lock order is the queue lock first."""
    sdir = common.session_dir(args.session)
    flow = (read_json(sdir / 'session.json', {}) or {}).get('flow')
    if not flow:
        answers.cmd_extend(args)  # a session without a flow holds no queue question
        return
    w = answers.open_prompt(sdir, getattr(args, 'prompt', None), pending_ok=True)
    q = prompt_question(flow_questions(flow), sdir.name, w)
    if q is None:
        answers.cmd_extend(args)  # not held: its own checks and answer_lock
        return
    run_flow_command(extend, q['qid'], by=args.by, never=args.never)
