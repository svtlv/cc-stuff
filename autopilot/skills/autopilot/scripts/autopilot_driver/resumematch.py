"""The ralphex session resume: the runner versions that have it, and the settings that break it.

Such a runner keeps the agent session of a step, so a restarted run continues it when its inputs
are the same. Autopilot only reports a setting that breaks the resume: nothing here blocks work.
No text here holds a config value, because a value can be a secret.
"""
from pathlib import Path

from .common import ROUTER
from .ini import is_true


# the first ralphex.windows that resumes the session of an interrupted step after a restart
SESSION_RESUME_MIN = (1, 7, 0, 6)
SESSION_RESUME_RELEASE = 'v{}.{}.{}-windows.{}'.format(*SESSION_RESUME_MIN)

PHASE_KEYS = ('plan_model', 'task_model', 'review_model')
PIN_NOTE = ('ralphex still sends a configured pin on a resume. It does not keep the model of the '
            'interrupted session. A resume runs on the model that the config and the router give '
            'at that time.')


def session_resume(version):
    """'yes' or 'no': a restarted runner of this version resumes the interrupted session.

    version: the runner version as a tuple, or None when it cannot be read ('unknown').
    """
    if version is None:
        return 'unknown'
    return 'yes' if tuple(version) >= SESSION_RESUME_MIN else 'no'


def claude_warnings(cfg, command):
    """The warnings about the Claude command. command: the base name of claude_command, empty
    for the built-in claude."""
    args = (cfg.get('claude_args') or '').split()
    found = []
    if command not in ('', 'claude', ROUTER):
        found.append(f'claude_command is not claude or {ROUTER}: ralphex then starts a new session '
                     'on each restart and repeats the interrupted step')
    if command == ROUTER and (args[:2] != ['exec', 'claude'] or '--' not in args):
        found.append(f'claude_args for {ROUTER} must start with "exec claude" and have "--" before '
                     'the claude flags: else a restart cannot resume the session (see '
                     'config-recipes.md)')
    if '--no-session-persistence' in args:
        found.append('claude_args has --no-session-persistence: Claude then keeps no session, so a '
                     'restart repeats the interrupted step')
    return found


def setting_warnings(repo, cfg, executor, command):
    """The warnings about the runner settings that break the resume.

    cfg: the effective runner settings. executor: 'claude' or 'codex'. command: the base name of
    claude_command.
    """
    found = claude_warnings(cfg, command) if executor == 'claude' else []
    if is_true(cfg.get('use_worktree')):
        found.append('use_worktree is true: autopilot cannot restart such a run when its branch '
                     'holds the plan, so the interrupted session is not resumed: set '
                     'use_worktree = false')
    folder = Path(repo) / '.ralphex'
    if folder.is_dir() and not (folder / '.gitignore').exists():
        found.append('.ralphex/.gitignore is missing, so Git can take the session files of '
                     '.ralphex/progress/: ralphex writes the file on its next run (the file '
                     'ignores itself, so a new clone or worktree has none before that run)')
    return found


def model_notes(cfg):
    """One note for each phase key that pins a model (`opus`, `opus:high`; not `:` or `:high`)."""
    return [f'{key} pins a model: {PIN_NOTE}' for key in PHASE_KEYS
            if (cfg.get(key) or '').partition(':')[0].strip()]
