"""The detached supervisor that runs the plan-and-execute CLI (_supervise).

The class is composed of mixins, one concern per module:

    core       state and events, launch, the runner process, the restart loop
    scan       the output reader, sections, plan review lines, model selections
    limits     rate-limit episodes
    prompts    prompts, the inbox, answers and deadlines
    progress   plan progress, task starts and ends, heartbeats, commits
    attention  waking the owner chat, lingering after the end
"""
from .attention import AttentionMixin
from .core import ResumeBlocked, SupervisorCore
from .limits import LimitMixin
from .progress import ProgressMixin
from .prompts import describe_prompt, fallback_answer, PromptMixin
from .scan import ScanMixin

__all__ = ['cmd_supervise', 'describe_prompt', 'fallback_answer', 'ResumeBlocked', 'Supervisor']


class Supervisor(SupervisorCore, ScanMixin, LimitMixin, PromptMixin, ProgressMixin,
                 AttentionMixin):
    """Keeps one runner process alive, relays its prompts and records its progress."""


def cmd_supervise(args):
    sup = Supervisor(args.sdir)
    if not sup.register():
        return  # another supervisor runs this session: this one leaves its files alone
    try:
        sup.run()
        sup.linger()
    except Exception as exc:  # report, never leave a silent dead session
        sup.state['status'] = 'failed'
        sup.event('failed', error=f'supervisor crashed: {exc!r}', category='internal',
                  reason='autopilot helper error')
        raise
