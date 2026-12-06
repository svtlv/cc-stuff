"""The probe `AP probe codex-resume`: does a resume keep the Codex session (Story 14).

ralphex resumes a Codex session through `codex_command` as `exec <options> resume <id> -`. The
generated wrapper passes this to `agrouter exec codex`. The probe checks that with the real CLIs:

1. In a throw-away folder it runs `<wrapper> exec <options>` with a short prompt on stdin and
   reads `session id: <uuid>` from the stderr banner.
2. It runs `<wrapper> exec <options> resume <id> -` with a second prompt and reads the banner.
3. It prints one JSON result: both ids, `same_session`, the exit codes, and the model and effort
   of each run when the banner shows them.

Settled rules (Story 14):

- The probe is a check only. No other command reads its result, and it blocks no code.
- It needs `codex` and `agrouter` on `PATH` and a generated `codex_command` of the repository
  (or `--wrapper <path>`). A missing part stops it with one line and exit code 1.
- `--report` and `--stop` belong to `host-lifetime`: here they stop it with exit code 2.
- The options are `--skip-git-repo-check` (the folder is no repository) and
  `--sandbox read-only` (the probe writes nothing). `--json` is not passed: it hides the banner.
  The options stand before `resume`, as ralphex puts them.
- A refused argv, a missing banner, an exit code other than 0, a timeout or a resume that opens
  another session gives `ok: false`. A failed run also gives the stderr tail.

`AUTOPILOT_PROBE_CODEX_TIMEOUT_S` changes the time limit of one run. It is a test hook.

This module starts the CLIs. It imports `common` and `docsconfig`, and reads the config
through `ini`.
"""
import os
import re
import shutil
import signal
import subprocess
import tempfile
from pathlib import Path

from . import common, docsconfig
from .ini import cli_config_paths, merged

PROBE = 'codex-resume'
RUN_TIMEOUT_S = float(os.environ.get('AUTOPILOT_PROBE_CODEX_TIMEOUT_S', 300))
OPTIONS = ['--skip-git-repo-check', '--sandbox', 'read-only']
FIRST_PROMPT = 'Reply with the single word: ready\n'
SECOND_PROMPT = 'Reply with the single word: again\n'
TAIL_LINES = 12

SESSION_RE = re.compile(r'^\s*session id:\s*(\S+)', re.IGNORECASE | re.MULTILINE)
MODEL_RE = re.compile(r'^\s*model:\s*(.+?)\s*$', re.IGNORECASE | re.MULTILINE)
EFFORT_RE = re.compile(r'^\s*reasoning effort:\s*(.+?)\s*$', re.IGNORECASE | re.MULTILINE)


def tail(text):
    return '\n'.join((text or '').strip().splitlines()[-TAIL_LINES:])


def find_wrapper(wrapper_arg):
    """The wrapper path to probe: `--wrapper`, else the generated `codex_command` of the repo."""
    if wrapper_arg:
        path = Path(wrapper_arg).resolve()
        if not path.is_file():
            common.die(f'the wrapper {wrapper_arg} does not exist')
        return path
    repo = common.git_root()
    if not repo:
        common.die('not inside a git repository: pass --wrapper <path>')
    command = merged(cli_config_paths(repo)).get('', {}).get('codex_command')
    wrapper = docsconfig.parse_wrapper(repo, command)
    if not wrapper:
        common.die('no Codex wrapper is configured (codex_command): run /autopilot-setup, '
                   'or pass --wrapper <path>')
    if wrapper['style'] != 'autopilot':
        common.die(f"{wrapper['path']} is hand-written: pass --wrapper <path> to probe it "
                   'anyway')
    return (Path(repo) / wrapper['path']).resolve()


def run_wrapper(wrapper, argv, prompt, folder):
    """Run the wrapper with `argv` and `prompt` on stdin: (exit code, stdout, stderr).

    The wrapper starts agrouter and codex. On a timeout the whole process group stops, so no
    Codex session keeps running and no child holds the pipes open.
    """
    group = {} if common.WINDOWS else {'start_new_session': True}
    try:
        proc = subprocess.Popen(**common.command_kwargs([wrapper, *argv]), stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                encoding='utf-8', errors='replace', cwd=folder,
                                **common.NO_WINDOW, **group)
    except (OSError, subprocess.SubprocessError) as exc:
        return None, '', str(exc)
    try:
        out, err = proc.communicate(prompt, timeout=RUN_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        if common.WINDOWS:
            common.run_quiet(['taskkill', '/T', '/F', '/PID', str(proc.pid)])
        else:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        proc.communicate()
        return None, '', f'the run took more than {RUN_TIMEOUT_S:g} s'
    return proc.returncode, out, err


def read_banner(stderr):
    found = {}
    for name, regex in (('session_id', SESSION_RE), ('model', MODEL_RE), ('effort', EFFORT_RE)):
        match = regex.search(stderr or '')
        found[name] = match.group(1) if match else None
    return found


def step(wrapper, argv, prompt, folder):
    code, _out, err = run_wrapper(wrapper, argv, prompt, folder)
    banner = read_banner(err)
    problem = None
    if code is None:
        problem = err
    elif code != 0:
        problem = f'exit code {code}'
    elif not banner['session_id']:
        problem = 'no session id in the banner'
    return dict(banner, exit_code=code, error=problem, stderr_tail=tail(err) if problem else None)


def cmd_probe_codex_resume(args):
    """`probe codex-resume [--wrapper <path>]`."""
    if args.report or args.stop:
        common.die('--report and --stop belong to `probe host-lifetime`', 2)
    missing = [tool for tool in ('codex', 'agrouter') if not shutil.which(tool)]
    if missing:
        common.die(f'{" and ".join(missing)} not found on PATH: the probe needs the real '
                   'codex and agrouter')
    wrapper = find_wrapper(args.wrapper)
    with tempfile.TemporaryDirectory(prefix='autopilot-probe-codex-') as folder:
        first = step(wrapper, ['exec', *OPTIONS], FIRST_PROMPT, folder)
        second = None
        if not first['error']:
            second = step(wrapper, ['exec', *OPTIONS, 'resume', first['session_id'], '-'],
                          SECOND_PROMPT, folder)
    ran = bool(second) and not second['error']
    same = bool(ran and first['session_id'] == second['session_id'])
    result = {'probe': PROBE, 'ok': same, 'wrapper': str(wrapper), 'same_session': same,
              'first': first, 'resume': second}
    common.emit(result)
