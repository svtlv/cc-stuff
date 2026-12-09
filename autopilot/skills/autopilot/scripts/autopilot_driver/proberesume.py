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
import threading
from pathlib import Path

from . import common, docsconfig
from .ini import cli_config_paths, runner_settings

PROBE = 'codex-resume'
RUN_TIMEOUT_S = float(os.environ.get('AUTOPILOT_PROBE_CODEX_TIMEOUT_S', 300))
OPTIONS = ['--skip-git-repo-check', '--sandbox', 'read-only']
FIRST_PROMPT = 'Reply with the single word: ready\n'
SECOND_PROMPT = 'Reply with the single word: again\n'
TAIL_LINES = 12
STOP_WAIT_S = 10  # time to collect the output of a run that was just stopped

# a Codex session id is a UUID: nothing else from stderr is ever passed on to a command line
UUID = r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}'
SESSION_RE = re.compile(r'^\s*session id:\s*(' + UUID + r')\s*$', re.IGNORECASE | re.MULTILINE)
# cmd.exe expands these even inside double quotes; the other syntax characters (& | < > ^) are
# literal inside the quotes that launch_kwargs puts around the path
CMD_EXPANDS = re.compile(r'[%!"]')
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
    command = runner_settings(cli_config_paths(repo)).get('codex_command')
    wrapper = docsconfig.parse_wrapper(repo, command)
    if not wrapper:
        common.die('no Codex wrapper is configured (codex_command): run the autopilot-setup '
                   'skill, or pass --wrapper <path>')
    if wrapper['style'] != 'autopilot':
        common.die(f"{wrapper['path']} is hand-written: pass --wrapper <path> to probe it "
                   'anyway')
    return (Path(repo) / wrapper['path']).resolve()


def launch_kwargs(wrapper, argv):
    """How the probe starts the wrapper: the file ralphex starts, not a helper behind it.

    On Windows a .cmd wrapper runs as the .cmd itself, so a .cmd that drops %* fails the probe.
    `common.command_kwargs` would start the generated .py companion and skip the .cmd.
    """
    if common.WINDOWS and Path(str(wrapper)).suffix.lower() in ('.cmd', '.bat'):
        if CMD_EXPANDS.search(str(wrapper)):
            raise OSError(f'the wrapper path {wrapper} holds a character that cmd.exe expands '
                          'inside quotes (% ! "): move the repository or pass another --wrapper')
        # shell=True gives one string to `cmd.exe /c "<string>"`. The path is always quoted, so a
        # character such as & stays part of the path. The other words are fixed and hold no syntax.
        return {'args': f'"{wrapper}" ' + subprocess.list2cmdline(list(map(str, argv))),
                'shell': True}
    return common.command_kwargs([wrapper, *argv])


def stop_run(proc):
    """Stop the run and its children, then collect what is left without waiting for ever."""
    if common.WINDOWS:
        common.run_quiet(['taskkill', '/T', '/F', '/PID', str(proc.pid)])
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    try:
        proc.kill()
    except OSError:
        pass
    try:
        proc.communicate(timeout=STOP_WAIT_S)
    except subprocess.TimeoutExpired:
        # a child that outlived the kill holds a pipe open: let go of the pipes. On Windows a
        # close can wait for a reader thread of communicate(), so it runs apart and is not awaited.
        def close_pipes():
            for pipe in (proc.stdin, proc.stdout, proc.stderr):
                try:
                    pipe and pipe.close()
                except (OSError, ValueError):
                    pass
        closer = threading.Thread(target=close_pipes, daemon=True)
        closer.start()
        closer.join(STOP_WAIT_S)


def run_wrapper(wrapper, argv, prompt, folder, env=None):
    """Run the wrapper with `argv` and `prompt` on stdin: (exit code, stdout, stderr).

    The wrapper starts agrouter and codex. On a timeout or an interrupt the whole process group
    stops, so no Codex session keeps running and no child holds the pipes open.
    `probe account-resume` starts a CLI the same way, with its own `env` (None: this one).
    """
    group = {} if common.WINDOWS else {'start_new_session': True}
    try:
        proc = subprocess.Popen(**launch_kwargs(wrapper, argv), stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                encoding='utf-8', errors='replace', cwd=folder, env=env,
                                **common.NO_WINDOW, **group)
    except (OSError, subprocess.SubprocessError) as exc:
        return None, '', str(exc)
    try:
        out, err = proc.communicate(prompt, timeout=RUN_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        stop_run(proc)
        return None, '', f'the run took more than {RUN_TIMEOUT_S:g} s'
    except BaseException:
        # Ctrl+C: the wrapper has its own process group, so the terminal does not stop it
        stop_run(proc)
        raise
    return proc.returncode, out, err


def copy_router_config(folder):
    """Give the throw-away folder the repository's `.agrouter/config`.

    agrouter reads its local config from the working folder. Without it the probe could use
    another classifier provider or key than a real run in the repository.
    """
    repo = common.git_root()
    source = Path(repo) / '.agrouter' / 'config' if repo else None
    if source and source.is_file():
        target = Path(folder) / '.agrouter'
        target.mkdir(exist_ok=True)
        shutil.copyfile(source, target / 'config')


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
        copy_router_config(folder)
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
