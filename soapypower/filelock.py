"""Advisory whole-file locks that work on macOS, Linux and Windows.

POSIX uses flock(2): shared or exclusive, inherited across fork/exec (the receiver lease relies on that).
Windows uses msvcrt.locking on the first byte: always exclusive, mandatory for that byte, released when
the handle closes. A lock that is already held raises BlockingIOError in non-blocking mode on both.
"""

import contextlib
import errno
import os
import time

try:  # POSIX
    import fcntl
except ImportError:  # Windows
    fcntl = None
    import msvcrt


def acquire(stream, exclusive=True, blocking=True):
    """Lock an open file object or descriptor."""
    fd = stream if isinstance(stream, int) else stream.fileno()
    if fcntl is not None:
        flags = (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | (0 if blocking else fcntl.LOCK_NB)
        fcntl.flock(fd, flags)
        return
    os.lseek(fd, 0, os.SEEK_SET)
    while True:
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            return
        except OSError as error:
            if error.errno not in (errno.EACCES, errno.EDEADLOCK):
                raise
            if not blocking:
                raise BlockingIOError(errno.EWOULDBLOCK, 'file is locked') from None
            time.sleep(0.05)


def release(stream):
    fd = stream if isinstance(stream, int) else stream.fileno()
    if fcntl is not None:
        fcntl.flock(fd, fcntl.LOCK_UN)
        return
    os.lseek(fd, 0, os.SEEK_SET)
    try:
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    except OSError:
        pass


def held(path):
    """True when another holder locks `path` (a missing file is not held)."""
    try:
        with open(path, 'rb') as stream:
            try:
                acquire(stream, exclusive=fcntl is None, blocking=False)
            except BlockingIOError:
                return True
            release(stream)
    except FileNotFoundError:
        return False
    return False


@contextlib.contextmanager
def locked(path, exclusive=True, blocking=True):
    """Create (if needed), lock and yield the open lock file; unlock on exit."""
    fd = os.open(path, os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_BINARY', 0), 0o600)
    with os.fdopen(fd, 'r+b') as stream:
        acquire(stream, exclusive, blocking)
        try:
            yield stream
        finally:
            release(stream)


def replace(source, destination, timeout=2.0):
    """os.replace; on Windows a reader holding the destination open makes it fail briefly, so retry (bounded)."""
    if os.name != 'nt':
        os.replace(source, destination)
        return
    deadline = time.monotonic() + timeout
    while True:
        try:
            os.replace(source, destination)
            return
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.01)


def read_text(path, timeout=2.0):
    """Path.read_text(encoding='utf-8'); on Windows a concurrent atomic replace briefly denies access, so retry."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            return _read_once(path)
        except PermissionError:
            if os.name != 'nt' or time.monotonic() >= deadline:
                raise
            time.sleep(0.01)


def _read_once(path):
    with open(path, encoding='utf-8') as stream:
        return stream.read()
