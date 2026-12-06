"""Config files that a user owns: an atomic write that keeps a link, the mode and the ACLs.

A state file uses common.atomic_write: it is durable, and the driver owns its access rules.
"""
import errno
import os
import shutil
import threading
import time
from pathlib import Path

from . import common


def replace_file(tmp, path):
    """Move tmp over path. Windows readers and virus scanners can briefly hold the old file."""
    for attempt in range(10):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if not common.WINDOWS or attempt == 9:
                raise
            time.sleep(0.02)


def copy_access(src, dst):
    """Give dst the access rules of src: the mode and, where the OS shows them, the POSIX ACLs.

    A new file in a folder with a default ACL gets entries that src may not have, so the ACL
    names are copied and the extra ones are removed. A failure other than "no ACL support"
    is raised: the write fails and the old file stays, so access is never widened. An ACL
    that the OS keeps out of the extended attributes (macOS, Windows) is not copied.
    """
    if hasattr(os, 'listxattr'):
        old = {n for n in os.listxattr(src) if n.startswith('system.posix_acl_')}
        new = {n for n in os.listxattr(dst) if n.startswith('system.posix_acl_')}
        try:
            for name in new - old:
                os.removexattr(dst, name)
            for name in old:
                os.setxattr(dst, name, os.getxattr(src, name))
        except OSError as exc:
            if exc.errno not in (errno.ENOTSUP, errno.ENODATA, errno.ENOSYS):
                raise
    shutil.copymode(src, dst)


def write_atomic(path, data, newline=None):
    """Write str or bytes to path through a temporary file, so a failed write keeps the old file.

    A symbolic link at path stays a link: the file it points to is replaced. The temporary file
    is created owner-only and gets the mode and the ACLs of the old file (see copy_access). A new
    file gets the default mode. newline='' stops the platform line-end translation of a str. When the write
    fails, the temporary file is removed and path is as it was before the call.
    """
    path = Path(os.path.realpath(path))
    tmp = path.with_name(f'.{path.name}.{os.getpid()}.{threading.get_ident()}.tmp')
    existed = path.exists()
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0),
                     0o600 if existed else 0o666)
        if isinstance(data, str):
            handle = os.fdopen(fd, 'w', encoding='utf-8', newline=newline)
        else:
            handle = os.fdopen(fd, 'wb')
        with handle:
            handle.write(data)
        if existed:
            copy_access(path, tmp)
        replace_file(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
