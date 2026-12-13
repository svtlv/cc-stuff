"""The ralphex session resume: the runner versions that have it, the settings that break it, and
the starts that cannot resume.

Such a runner keeps the agent session of a step, so a restarted run continues it when its inputs
are the same. Autopilot only reports what breaks the resume: nothing here blocks work. No text
here holds a config value, because a value can be a secret; a start line names the executor and
the file name of its command only.
"""
import os
from pathlib import Path

from .common import read_json, ROUTER, state_root, write_json
from .ini import is_true, PHASE_MODEL_KEYS


# the first ralphex.windows that resumes the session of an interrupted step after a restart
SESSION_RESUME_MIN = (1, 7, 0, 6)
SESSION_RESUME_RELEASE = 'v{}.{}.{}-windows.{}'.format(*SESSION_RESUME_MIN)

PHASE_KEYS = PHASE_MODEL_KEYS
PIN_NOTE = ('ralphex still sends a configured pin on a resume. It does not keep the model of the '
            'interrupted session. A resume runs on the model that the config and the router give '
            'at that time.')
# the decision lines of a start that cannot resume the interrupted session
EXECUTOR_CHANGED = 'session not resumable: executor changed'
RULES_ADDED = 'exact resume lost: the plan got the safety rules'
RULES_DECISION = (RULES_ADDED, 'the plan of the earlier run had no safety section, and a resume '
                  'needs the same plan content', 'recovery')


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


def note_rules(source, lacks):
    """True when a resume of session source gives the plan the safety rules. lacks: the plan
    has none now. session.json of source records it before the plan changes, because a kill
    after the change leaves no other trace of it."""
    path = state_root() / 'sessions' / source / 'session.json'
    meta = read_json(path)
    if lacks:
        meta['plan_got_rules'] = True
        write_json(path, meta)
    return bool(meta.get('plan_got_rules'))


def target_key(repo, target):
    """The target of a session in its folder repo: a plan file as one resolved path, because
    `run` stores the path as the user typed it; the text of a plan description as it is."""
    path = os.path.join(repo, target or '')
    return os.path.normcase(os.path.realpath(path)) if os.path.isfile(path) else target


def session_before(sessions, kind, repo, target, mode=None):
    """The session.json of the newest session of this kind, mode, folder and target that is not
    done, else None. sessions: the entries of list_sessions. A plan, a plan review and a design
    session of one text or file are different targets."""
    wanted = target_key(repo, target)
    root = state_root() / 'sessions'
    metas = (read_json(root / entry['session'] / 'session.json') for entry in sessions
             if entry['kind'] == kind and entry['status'] != 'done')
    found = [meta for meta in metas
             if meta and meta.get('repo') == repo and meta.get('mode') == mode
             and target_key(repo, meta.get('target')) == wanted]
    return max(found, key=lambda meta: meta.get('created') or 0, default=None)


def executor_change(before, executor, command):
    """The old and new values when the session before used another executor or command, else
    None. before: its session.json. command: the file name of the command of the executor. A
    session of an older version records no command, so only its executor counts."""
    old, old_command = before.get('executor'), before.get('runner_command')
    if (not old or old == executor) and (not old_command or old_command == command):
        return None
    was = f'executor {old}' + (f', command {old_command}' if old_command else '')
    return f'before: {was}; now: executor {executor}, command {command}'


def start_decisions(sessions, kind, repo, target, command, source=None, mode=None):
    """The decisions, as (text, reason, kind), of a start whose executor or command differ from
    the session before: the source of a `resume`, else the newest unfinished session of this
    kind, folder and target. sessions: the entries of list_sessions. command: the session.json
    keys of the new session."""
    before = read_json(state_root() / 'sessions' / source / 'session.json') if source \
        else session_before(sessions, kind, repo, target, mode)
    changed = before and executor_change(before, command['executor'], command['runner_command'])
    return [(EXECUTOR_CHANGED, changed, 'recovery')] if changed else []
