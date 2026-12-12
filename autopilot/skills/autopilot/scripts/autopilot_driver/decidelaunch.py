"""The launch rules of a session of kind `decide`: a decision model (Story 10).

A decision model is a headless `claude -p` or `codex exec`. Its supervisor starts it once
(`supervisor/decision.py`). It runs no ralphex runner, so the ralphex parts of a launch, of a
resume and of the watchdog do not apply to it:

    command       the argv and its keys for `sessions.launch_session`, in place of
                  `sessions.ralphex_command`: from `extra['command']` at a start, else from the
                  session.json of `restore_from` (a resume or a watchdog restart). A decision
                  model whose program is gone is an error: ralphex never replaces it. A resume
                  makes the result folder `OUT_DIR` again (a restore from the mirror brings
                  back files only)
    prepare       the extra of the session: no `command` key, no `step` key (a decide session is
                  not the session of a story step), and `wake` `off` (the session sends no line
                  of its own; the one `⚠` line of a failed route comes from `decideroute`)
    resume_skips  a resume skips the checks of a story run (`uncommitted.resume_lost`,
                  `control.check_work`, `control.record_session`)
    orphan_view   the meta that the orphan check of a resume compares with a process: its target
                  is the job file, which the prompt names as one word

The meta of a decide session also holds `decision` (the decision ref `<flow>.d<N>`, which is the
target too), `job` (the path of `job.md` that the prompt names), `story` (or None) and
`timeout_s`.

Layer: below `sessions`, `control`, `watchdog`, `flowwatch`, `recover` and `supervisor`. It
imports neither `sessions` nor `watchdog`.
"""
import os
from pathlib import Path
import shutil

from . import common

KIND = 'decide'
# the keys of session.json that the command gives
COMMAND_KEYS = ('argv', 'cli_args', 'executor', 'runner_command', 'policy')
DROPPED = ('command', 'step')  # the extra keys that a decide session never records
OUT_DIR = 'out'  # the folder of a decision, beside its job.md, that the model may write


def is_decide(meta_or_kind):
    """True for a session meta, or a kind, of a decision model."""
    kind = meta_or_kind.get('kind') if isinstance(meta_or_kind, dict) else meta_or_kind
    return kind == KIND


def command(kind, extra, cli_args):
    """(command, decisions) of a decide session, or None for any other kind.

    A start gives the command in extra['command']. A resume has no such key: its command is the
    one of the session.json of restore_from, also its executor and runner_command.
    """
    if not is_decide(kind):
        return None
    extra = extra or {}
    if extra.get('command') is not None:
        return keys_of(extra['command'], cli_args, 'the decision model has no command'), []
    source = extra.get('restore_from')
    if not source:
        common.die('the decision model has no command')
    old = common.read_json(common.state_root() / 'sessions' / str(source) / 'session.json')
    found = keys_of(old, cli_args, f'cannot resume {source}: the state folder '
                                   f'{common.state_root()} has no decision model command of it')
    program = found['argv'][0]
    if not (os.path.exists(program) or shutil.which(program)):
        common.die(f'cannot resume {source}: its decision model {program} is gone')
    make_out_dir(old.get('job'))
    return found, []


def make_out_dir(job):
    """Make the result folder beside the job file of a decision (its `--add-dir`), when the job
    file is in the state folder."""
    if not isinstance(job, str) or not job:
        return
    folder = Path(os.path.abspath(job)).parent
    root = Path(os.path.abspath(common.state_root()))
    if root in folder.parents:
        common.make_dirs(folder / OUT_DIR)


def keys_of(record, cli_args, problem):
    """The COMMAND_KEYS of a record; the command ends with problem when it has no argv."""
    argv = record.get('argv') if isinstance(record, dict) else None
    if not (isinstance(argv, list) and argv and all(isinstance(a, str) and a for a in argv)):
        common.die(problem)
    found = {k: record[k] for k in COMMAND_KEYS if record.get(k) is not None}
    found.update(argv=list(argv), cli_args=list(record.get('cli_args') or cli_args or ()))
    return found


def prepare(extra):
    """The extra of a decide session: no command and no step, and no line for the owner chat
    from the session itself (a failed route sends its line from the driver, `decideroute`)."""
    out = {k: v for k, v in (extra or {}).items() if k not in DROPPED}
    out['wake'] = 'off'
    return out


def resume_skips(meta):
    """True when a resume skips the checks of a story run: a decide session has no work folder
    to check and no story step to record."""
    return is_decide(meta)


def orphan_view(meta):
    """The meta that `control.stop_orphan_runner` compares with a process command line.

    The target of a decide session (the decision id) is no word of its argv, but the path of
    its job file is. A meta with no job path stays as it is: the check then refuses the resume
    while such a process runs, and stops nothing.
    """
    if not is_decide(meta) or not meta.get('job'):
        return meta
    return dict(meta, target=str(meta['job']))
