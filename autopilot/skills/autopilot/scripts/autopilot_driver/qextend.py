"""`extend SESSION`: more time for a session prompt, or for the queue question that holds it.

A prompt that an open or answered queue question holds (the rule of `watch.claimed`) takes no
timer of its own: the question has it. So `extend` moves the timer of the question, as
`question extend` does, and an answered question refuses with the error of `question extend`.
Any other prompt takes the inbox message of `answers.cmd_extend`.

This module imports `questions`, so `questions` cannot import it.
"""
from . import answers, common
from .common import read_json
from .delivery import OPEN
from .flows import flow_questions, run_flow_command
from .questions import extend


def held_question(sdir, w):
    """The open or answered queue question that holds prompt w of session sdir, or None: a
    session without a flow holds nothing."""
    flow = (read_json(sdir / 'session.json', {}) or {}).get('flow')
    if not flow:
        return None
    return next((q for q in flow_questions(flow)
                 if q.get('session') == sdir.name and q.get('prompt_id') == w.get('id')
                 and q.get('state') in (OPEN, 'answered')), None)


def cmd_extend(args):
    """It never takes answer_lock for a held prompt: the queue lock inside `extend` decides,
    and the lock order is the queue lock first."""
    sdir = common.session_dir(args.session)
    if not (read_json(sdir / 'session.json', {}) or {}).get('flow'):
        answers.cmd_extend(args)
        return
    w = answers.open_prompt(sdir, getattr(args, 'prompt', None), pending_ok=True)
    q = held_question(sdir, w)
    if q is None:
        answers.cmd_extend(args)  # not held: its own checks and answer_lock
        return
    run_flow_command(extend, q['qid'], by=args.by, never=args.never)
