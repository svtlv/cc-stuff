"""The safe check of one tool: does it exist, does it start, does its version fit.

The entry of a tool comes from the text of a repository, which is untrusted. So:

- A command is a bare name, and the version argument comes from a fixed list.
- The check has its own lookup in the absolute PATH folders. It never starts a file of the
  repository or of the current folder, also not through a link.
- A tool starts with no shell, in a new empty folder, with no input and a short timeout.

The module reads the machine from a `Host`, so each caller (and each test) names it.
"""
import contextlib
import os
import re
import shutil
import signal
import subprocess
import tempfile
from dataclasses import dataclass
from typing import Mapping, Optional, Sequence

from . import common

TIMEOUT_S = 5
READ_LIMIT = 65536  # the part of each output that the check reads
VERSION_ARGS = ('--version', '-version', 'version', '-V', '--list-sdks', '--list-runtimes')
TRIED_ARGS = VERSION_ARGS[:3]  # in this order, for an entry with no version_args
LIST_ARGS = ('--list-sdks', '--list-runtimes')  # one installed version on each line
CANNOT_START = (126, 127)  # a shell wrapper: the program is not there or cannot run
LOADER_ERROR = 0xC0000000  # Windows: an exit code from here on is a loader error or a crash
PATHEXT = ('.COM', '.EXE', '.BAT', '.CMD')
COMMAND_RE = re.compile(r'[A-Za-z0-9._+][A-Za-z0-9._+-]*')
# no space, /, : or shell sign: the name goes into a command line
PACKAGE_RE = re.compile(r'[A-Za-z0-9](?:[A-Za-z0-9._+@-]*[A-Za-z0-9._+@])?')
LOOSE_DOT_RE = re.compile(r'(?<![0-9])\.|\.(?![0-9])')
VERSION_RE = re.compile(r'(?<![0-9.])[0-9]+(?:\.[0-9]+)+')
WANTED_RE = re.compile(r'(?:(>=|==)\s*([0-9]+(?:\.[0-9]+)*)|([0-9]+(?:\.[0-9]+)*)(?:\.x)?)')
INSTALL = {
    'brew': 'brew install {}',
    'apt-get': 'sudo apt-get install -y {}',
    'dnf': 'sudo dnf install -y {}',
    'pacman': 'sudo pacman -S --noconfirm {}',
    'zypper': 'sudo zypper install -y {}',
    'apk': 'sudo apk add {}',
    'winget': 'winget install --id {} -e',
}
FIELDS = ('command', 'version', 'version_args', 'source', 'why', 'package')


@dataclass(frozen=True)
class Host:
    """The machine of a check."""

    system: str                 # sys.platform: win32, darwin, linux
    folders: Sequence[str]      # the PATH folders, in their order
    env: Mapping[str, str]      # the environment of a version run
    home: str
    cwd: str
    repo: Optional[str] = None
    manager: Optional[str] = None   # a key of INSTALL
    pathext: Sequence[str] = PATHEXT  # Windows: the endings of a program


def refusal(entry):
    """Why the entry is not safe to check, or None."""
    if not isinstance(entry, dict) or not entry.get('command'):
        return 'the entry needs an object with a command'
    for name in FIELDS:
        if entry.get(name) is not None and not isinstance(entry[name], str):
            return f'{name}: use a text'
    command, package = entry['command'], entry.get('package')
    if not COMMAND_RE.fullmatch(command) or not command.strip('.'):
        return 'command: use a bare name of letters, digits and ._+-, with no leading -'
    if entry.get('version_args') and entry['version_args'] not in VERSION_ARGS:
        return f"version_args: use one of {', '.join(VERSION_ARGS)}"
    if package and (not PACKAGE_RE.fullmatch(package)
                    or package.lower().endswith(('.deb', '.rpm'))):
        return ('package: use a package name with no space, /, : or shell sign, no leading or '
                'trailing -, and no .deb or .rpm file')
    return None


def same(path, other):
    try:
        return os.path.samefile(path, other)
    except OSError:
        return False


def inside(path, folder):
    """True when path (with its links followed) is folder or is below it. The files on disk
    decide, so the letter case of a name does not matter."""
    while not same(path, folder):
        parent = os.path.dirname(path)
        if parent == path:
            return False
        path = parent
    return True


def off_limits(path, host):
    """True when path (with its links followed) is in the repository or the current folder."""
    if host.repo and inside(path, host.repo):
        return True
    # the current folder is the home folder or above it: only a file directly in it
    if inside(os.path.realpath(host.home), host.cwd):
        return same(os.path.dirname(path), host.cwd)
    return inside(path, host.cwd)


def absolute(folder):
    # Windows: `\tools` has no drive, so it depends on the current folder
    return os.path.isabs(folder) and (not common.WINDOWS or bool(os.path.splitdrive(folder)[0]))


def file_names(command, host):
    if host.system != 'win32':
        return [command]
    endings = list(host.pathext) or list(PATHEXT)
    if os.path.splitext(command)[1].lower() in [e.lower() for e in endings]:
        return [command]
    return [command + ending for ending in endings]


def program_in(folder, command, host):
    """The file of command that folder holds and that the system can start, or None."""
    for name in file_names(command, host):
        path = os.path.join(folder, name)
        if os.path.isfile(path) and (host.system == 'win32' or os.access(path, os.X_OK)):
            return path
    return None


def held_back(folder, name, host):
    """True when the entry name of folder belongs to the repository or the current folder. The
    links of the folder count; the link of the entry itself does not."""
    return off_limits(os.path.join(os.path.realpath(folder), name), host)


def lookup(command, host):
    """(path, repo_only) of command.

    path is the program that the check can start, or None. repo_only: the command is only in the
    repository or the current folder, or its file links there. Such a file never starts.
    """
    seen = False
    for folder in filter(absolute, host.folders):
        path = program_in(folder, command, host)
        if not path:
            continue
        if held_back(folder, os.path.basename(path), host):
            seen = True
            continue
        linked = off_limits(os.path.realpath(path), host)
        return (None if linked else path), linked
    # a relative PATH folder, and on Windows the current folder: a shell finds a program there
    others = [os.path.join(base, folder) for folder in host.folders
              if folder and not absolute(folder)
              for base in (host.cwd, host.repo) if base]
    if host.system == 'win32':
        others.append(host.cwd)
    for folder in others:
        path = program_in(folder, command, host)
        seen = seen or bool(path and held_back(folder, os.path.basename(path), host))
    return None, seen


def child_env(host):
    """The environment of a version run. Its PATH has no folder that the lookup skips, so a
    script such as `#!/usr/bin/env node` cannot reach a file of the repository."""
    env = {k: v for k, v in host.env.items()
           if not (host.system == 'win32' and k.upper() == 'PATH')}
    env['PATH'] = os.pathsep.join(
        f for f in host.folders if absolute(f) and not held_back(f, 'any-program', host))
    return env


def stop_tree(proc):
    """End a run that took too long, with the processes that it started."""
    if common.WINDOWS:
        common.kill_tree(proc.pid)
        proc.kill()
    else:  # the run has a session of its own, so its group holds the whole tree
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGKILL)
    proc.wait()


def read(fh):
    fh.seek(0)
    return fh.read(READ_LIMIT).decode('utf-8', 'replace')


def run_bounded(argv, env, folder, timeout, merge=False):
    """(exit code, stdout, stderr) of argv with no shell and no input; merge: stderr goes into
    stdout. The code is None after a timeout, which ends the whole process tree. An OSError says
    that the program cannot start.
    """
    # files, not pipes: a process that stays behind (an ssh master) cannot hold the check
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(
            argv, shell=False, cwd=folder, env=env, stdin=subprocess.DEVNULL, stdout=out,
            stderr=subprocess.STDOUT if merge else err, start_new_session=not common.WINDOWS,
            **common.NO_WINDOW)
        try:
            code = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            stop_tree(proc)
            return None, '', ''
        return code, read(out), read(err)


def run_version(path, arg, host):
    """(exit code, stdout, stderr) of `path arg`; the code is None after a timeout.

    An OSError says that the program cannot start.
    """
    folder = tempfile.mkdtemp(prefix='ap-tool-')  # no project file changes the run
    try:
        return run_bounded([path, arg], child_env(host), folder, TIMEOUT_S)
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def installed(arg, out, err):
    """The versions in the output of arg: one for each line of a list, else the first one.

    None when the output has no version that the driver can read. An empty list is a list
    argument that names nothing.
    """
    if arg in LIST_ARGS:
        if not (out + err).strip():
            return []
        found = [VERSION_RE.search(line) for line in out.splitlines()]
        return [m.group() for m in found if m] or None
    match = VERSION_RE.search(out) or VERSION_RE.search(err)
    return [match.group()] if match else None


def probe(path, host, version_args=None, known=False, own=False):
    """(starts, versions) of the program path.

    starts: True, False, or None when the check cannot tell. known: ralphex, agrouter, Git,
    Python or an agent, whose version arguments the driver knows. own: a command of the user
    in place of an agent, whose arguments the driver does not know.
    """
    for arg in [version_args] if version_args else TRIED_ARGS:
        try:
            code, out, err = run_version(path, arg, host)
        except OSError:
            return False, None
        if code is None:
            return None, None
        if code == 0:
            return True, installed(arg, out, err)
        if code < 0 or code in CANNOT_START or (host.system == 'win32' and code >= LOADER_ERROR):
            return False, None
    # the tool runs and refuses the argument: for another tool the chat can name the right one
    return (False if (known or version_args) and not own else None), None


def number(version):
    return tuple(int(part) for part in version.split('.'))


def meets(version, sign, bound):
    """True when the version meets bound: `>=` is a minimum, `==` is exact, no sign a prefix."""
    got, want = number(version), number(bound)
    length = max(len(got), len(want))  # 8 and 8.0.0 are the same version
    got += (0,) * (length - len(got))
    if not sign:
        return got[:len(want)] == want
    want += (0,) * (length - len(want))
    return got >= want if sign == '>=' else got == want


def fitting(wanted, versions):
    """The versions that meet wanted, or None when the driver cannot tell."""
    match = WANTED_RE.fullmatch((wanted or '').strip())
    if not match or versions is None:
        return None
    sign, bound, prefix = match.groups()
    return [v for v in versions if meets(v, sign, bound or prefix)]


def install_command(package, manager):
    """The command that installs package, or None with no package name or no known manager.

    apt-get reads a name that no package has as a pattern when it holds a `.`. So it gets no
    command for a `.` that is not between two digits (as in python3.11).
    """
    if manager == 'apt-get' and package and LOOSE_DOT_RE.search(package):
        return None
    form = INSTALL.get(manager)
    return form.format(package) if package and form else None


def check(entry, host, known=False, run=True):
    """The state of one tool entry: {command, version, versions, found, starts, fits, ...}.

    A refused entry has an `error`; nothing starts and each state is None. With run False the
    check only looks up the file.
    """
    given = entry if isinstance(entry, dict) else {}
    result = {'command': given.get('command'), 'wanted': given.get('version'),
              'source': given.get('source'), 'why': given.get('why'), 'found': None,
              'repo_only': False, 'path': None, 'starts': None, 'version': None,
              'versions': [], 'fits': None, 'install': None}
    error = refusal(entry)
    if error:
        return {**result, 'error': error}
    path, repo_only = lookup(entry['command'], host)
    result.update(found=bool(path) or repo_only, repo_only=repo_only, path=path,
                  install=install_command(entry.get('package'), host.manager))
    if not path or not run:
        return result
    starts, versions = probe(path, host, entry.get('version_args'), known)
    fits = fitting(entry.get('version'), versions)
    best = fits or versions
    result.update(starts=starts, versions=versions or [],
                  version=max(best, key=number) if best else None,
                  fits=None if fits is None else bool(fits))
    return result
