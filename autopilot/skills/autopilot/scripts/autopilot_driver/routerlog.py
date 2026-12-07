"""Which agrouter log lines belong to a session when parallel sessions share one log.

agrouter writes `<UTC time> pid=<N> agrouter: selection: {...}` to <log_dir>/agrouter.log.
With an absolute log_dir in the global config, the parallel sessions of a flow write the same
file. Each supervisor records the pids of its runner process tree in router-pids.json; when
another session that uses the same log overlaps in time, a session keeps only the lines of
its own pids. A line that no session can claim goes to none.
"""
import re
from pathlib import Path

from . import common
from .common import now, read_json, state_root, write_json
from .ini import router_log_path

PIDS_FILE = 'router-pids.json'
KEPT_LOG = 'router-kept.log'  # the log of a worktree that the clean-up removed
MAX_PIDS = 5000  # pids kept per session
SELECTION_LINE_RE = re.compile(r'^(\S+) pid=(\d+) agrouter: selection: (\{.*\})\s*$')
LINE_PID_RE = re.compile(r'\bpid=(\d+) agrouter: selection: ')
WINDOWS_PROCESSES = ('Get-CimInstance Win32_Process | ForEach-Object '
                     '{ "$($_.ProcessId) $($_.ParentProcessId)" }')


def process_table():
    """{pid: parent pid} of every process, or {} when the table cannot be read."""
    if common.WINDOWS:
        argv, env = common.powershell_command(WINDOWS_PROCESSES)
    else:
        argv, env = ['ps', '-A', '-o', 'pid=,ppid='], None
    code, out = common.run_quiet(argv, timeout=20, env=env)
    if code != 0:
        return {}
    table = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            table[int(parts[0])] = int(parts[1])
    return table


def process_tree(root):
    """root and every process under it, from one read of the process table."""
    if not root:
        return set()
    table = process_table()
    children = {}
    for pid, parent in table.items():
        if pid != parent:
            children.setdefault(parent, []).append(pid)
    found, todo = set(), [int(root)]
    while todo:
        pid = todo.pop()
        if pid in found:
            continue
        found.add(pid)
        todo.extend(children.get(pid, []))
    return found if table else set()


def read_pids(sdir):
    data = read_json(Path(sdir) / PIDS_FILE, {}) or {}
    return {p for p in data.get('pids', []) if isinstance(p, int)}


def record_pids(sdir, root):
    """Add the pids of the process tree under root to the session's router-pids.json."""
    known = read_pids(sdir)
    found = process_tree(root) - known
    if found:
        known |= found
        write_json(Path(sdir) / PIDS_FILE, {'pids': sorted(known)[-MAX_PIDS:],
                                            'updated': now()})
    return known


def same_file(a, b):
    try:
        return Path(a).resolve() == Path(b).resolve()
    except OSError:
        return str(a) == str(b)


def session_window(meta, st):
    """(start, end) epochs of a session, with a margin for the log clock."""
    return (meta.get('created') or 0) - 5, ((st or {}).get('ended') or now()) + 5


def sharing_sessions(sdir, path, start, end):
    """The other sessions that log to the same agrouter log and overlap [start, end]."""
    root = state_root() / 'sessions'
    if not path or not root.is_dir():
        return []
    own, logs, out = Path(sdir).name, {}, []
    for d in sorted(root.iterdir()):
        if d.name == own or not (d / 'session.json').is_file():
            continue
        meta = read_json(d / 'session.json', {}) or {}
        repo = meta.get('repo')
        if not repo:
            continue
        if repo not in logs:
            try:
                logs[repo] = router_log_path(repo)
            except Exception:  # an unreadable config of another session never stops a report
                logs[repo] = None
        if not logs[repo] or not same_file(logs[repo], path):
            continue
        other_start, other_end = session_window(meta, read_json(d / 'state.json', {}))
        if other_start <= end and other_end >= start:
            out.append(d.name)
    return out


def line_filter(sdir, path, start, end):
    """A test pid -> True for the log lines of this session.

    Without another session on the same log in this time, every line belongs to the session
    (the v1 rule). With one, only the lines of the pids the session recorded do.
    """
    if not sharing_sessions(sdir, path, start, end):
        return lambda pid: True
    own = read_pids(sdir)
    return lambda pid: pid is not None and pid in own


def line_pid(line):
    m = LINE_PID_RE.search(line)
    return int(m.group(1)) if m else None
