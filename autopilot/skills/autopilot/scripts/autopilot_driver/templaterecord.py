"""The record `config-templates.json` in the autopilot state folder, its lock and the cached tool
versions.

The record holds what the driver saw last of each config template (key names, built-in values,
comment text), the open changes, the answers, the version line of each tool file and, for each
repository, the last validity check of its config files (version, file times and sizes, the keys
that are not valid). It never holds a value of the user, a secret or the text of a tool error. A
sandbox that moves the state folder into .git gives that repository its own record.
"""
import contextlib
import json
import os

from . import common

NAME = 'config-templates.json'
LOCK_WAIT_S = 30  # a writer holds the lock only for one read and one write


def record_path():
    return common.state_root() / NAME


def read():
    data = common.read_json(record_path(), {})
    return data if isinstance(data, dict) else {}


@contextlib.contextmanager
def update():
    """Yield the record under its lock, and write it when the block changed it.

    The lock is not reentrant: the block reads no tool version (keep_version takes the lock too).
    """
    path = record_path()
    with common.file_lock(path.with_name(f'{NAME}.lock'), wait=LOCK_WAIT_S):
        data = read()
        before = json.dumps(data, sort_keys=True)
        yield data
        if json.dumps(data, sort_keys=True) != before:
            common.write_json(path, data)


def file_stamp(program):
    """What shows that a tool file is another one: where its links end, its size and its times.
    None when the file cannot be read.

    The change time counts too: a package manager can keep the modification time.
    """
    try:
        found = os.stat(program)
    except OSError:
        return None
    return [os.path.realpath(program), found.st_size, found.st_mtime_ns, found.st_ctime_ns]


def tool_key(program):
    return os.path.normcase(os.path.abspath(program))


def cached_version(program, stamp):
    """The version line of the tool file program, or None when the file changed since it."""
    entry = (read().get('versions') or {}).get(tool_key(program))
    return entry.get('version') if entry and entry.get('file') == stamp else None


def keep_version(program, stamp, version):
    # a state folder that cannot be written only costs a version run of the next command
    with contextlib.suppress(OSError):  # also LockTimeout
        with update() as data:
            data.setdefault('versions', {})[tool_key(program)] = {'file': stamp, 'version': version}
