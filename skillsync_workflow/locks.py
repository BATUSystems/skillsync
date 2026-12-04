"""File locks and the short retry of refused file operations on Windows (kernel).

Python 3.8+, standard library only, no imports from the rest of the package. The code between `# BEGIN SHARED prototype-server`
and `# END SHARED prototype-server` is also the generated block of `prototype_server.py` (its copy without the package cannot import
this module): edit it here and run `scripts/sync_proto_locks.py`; a test compares the two. The server needs every import of this
module among its own imports (the script checks it).

* `FileLock`: a `threading.Lock` per path in the process plus an exclusive system lock on the file (`fcntl.flock` on POSIX,
  `msvcrt.locking` on Windows); `LockTimeout` (HTTP 503) after the timeout, `LockUnavailable` at once on a file system without locks.
* `retry_transient`: on Windows a file another thread has open or is replacing is refused for an instant; the call is retried briefly.
* `PrototypeServerError`: the base of the errors with an HTTP status and a stable code (the name comes from the prototype server).
"""
import errno
import os
import stat
import threading
import time

try:  # POSIX
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None
try:  # Windows
    import msvcrt
except ImportError:
    msvcrt = None

# BEGIN SHARED prototype-server
LOCK_TIMEOUT = 5.0
TRANSIENT_RETRY_SECONDS = 0.5   # Windows: how long a refused open/rename/replace of a file another thread holds is retried


class PrototypeServerError(Exception):
    """Error with an HTTP status and a stable error code (`{"error": code}` in the API)."""

    def __init__(self, status, code, message='', details=None, headers=None):
        super().__init__(message or code)
        self.status = status
        self.code = code
        self.message = message
        self.details = details or {}
        self.headers = headers or {}


class LockTimeout(PrototypeServerError):
    def __init__(self, message='lock wait exceeded'):
        super().__init__(503, 'lock_timeout', message, headers={'Retry-After': '1'})


class LockUnavailable(LockTimeout):
    """The file system does not support the system lock (`flock`/`msvcrt.locking`: ENOTSUP, ENOLCK, ...): no point
    in waiting for the timeout. A `LockTimeout` for every handler that already maps lock failures to 503."""

    def __init__(self, message='file locks are not supported by this file system'):
        super().__init__(message)
        self.code = 'lock_unsupported'


# ── Locks ────────────────────────────────────────────────────────────────────

_PROCESS_LOCKS = {}
_PROCESS_LOCKS_GUARD = threading.Lock()


def _process_lock(path):
    key = os.path.normcase(os.path.abspath(path))
    with _PROCESS_LOCKS_GUARD:
        lock = _PROCESS_LOCKS.get(key)
        if lock is None:
            lock = _PROCESS_LOCKS[key] = threading.Lock()
        return lock


# `flock`/`LockFileEx` answers with these when the file system cannot lock at all (a network share, some FUSE drivers):
# retrying cannot help. ENOLCK is ambiguous (no lock manager yet, or no kernel lock records): it is retried for half of the
# timeout first. Contention (EAGAIN, EACCES, EDEADLK, ...) is anything else and is waited for.
_LOCK_UNSUPPORTED_ERRNOS = frozenset(
    code for code in (getattr(errno, name, None) for name in ('ENOTSUP', 'EOPNOTSUPP', 'ENOSYS')) if code is not None)
_LOCK_MAYBE_UNSUPPORTED_ERRNOS = frozenset(code for code in (getattr(errno, 'ENOLCK', None),) if code is not None)


def _try_lock_fd(fd):
    if fcntl is not None:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    elif msvcrt is not None:  # pragma: no cover - Windows
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)


def _unlock_fd(fd):
    if fcntl is not None:
        fcntl.flock(fd, fcntl.LOCK_UN)
    elif msvcrt is not None:  # pragma: no cover - Windows
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)


def _discard_fd(fd):
    """Release the system lock (if held) and close a descriptor that was never handed to a `FileLock` (best effort, never raises)."""
    try:
        try:
            _unlock_fd(fd)
        except OSError:
            pass
    finally:
        try:
            os.close(fd)   # a second interrupt during the unlock must not leave the descriptor open
        except OSError:
            pass


class FileLock(object):
    """`threading.Lock` per path in this process plus an exclusive lock on `path`
    (`fcntl.flock` on POSIX, `msvcrt.locking` on Windows).  Waits up to `timeout`
    seconds in total, then raises `LockTimeout` (HTTP 503); a file system without
    system locks raises `LockUnavailable` at once.

    `unlink=True` removes the lock file on release (the approvals lock: a transient file next to the data, like the
    older O_EXCL lock); a holder may also set `lock.unlink = True` while it holds the lock (the orphan sweep of the
    questions store). That is safe because EVERY lock re-checks, after `flock`, that the path still names the inode it
    locked (a waiter that opened the old file just before it was unlinked retries on the new one); on Windows the
    file is removed after the handle is closed and a failure (someone else has it open) is harmless."""

    def __init__(self, path, timeout=LOCK_TIMEOUT, mode=0o666, unlink=False):
        self.path = os.path.abspath(path)
        self.timeout = timeout
        self.mode = mode
        self.unlink = unlink
        self._thread_lock = _process_lock(self.path)
        self._fd = None

    def _same_file(self, fd):
        try:
            held, named = os.fstat(fd), os.lstat(self.path)
        except OSError:
            return False
        return (held.st_ino, held.st_dev) == (named.st_ino, named.st_dev) and not stat.S_ISLNK(named.st_mode)

    def __enter__(self):
        deadline = time.monotonic() + self.timeout
        if not self._thread_lock.acquire(timeout=max(0.0, self.timeout)):
            raise LockTimeout()
        fd = None   # the descriptor opened here and not yet handed to `self._fd`: any exception (`KeyboardInterrupt` too) discards it
        try:
            flags = os.O_RDWR | os.O_CREAT | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_BINARY', 0)
            while True:
                # Windows: the file may be just being deleted by the holder that released it (unlink=True): the open is refused
                # (EACCES) for that instant. Retried within the lock timeout (at most TRANSIENT_RETRY_SECONDS); a refusal
                # that lasts (a real permission problem) is raised as before.
                fd = retry_transient(lambda: os.open(self.path, flags, self.mode),
                                     min(TRANSIENT_RETRY_SECONDS, max(0.0, deadline - time.monotonic())))
                while True:
                    try:
                        _try_lock_fd(fd)
                        break
                    except OSError as error:
                        if error.errno in _LOCK_UNSUPPORTED_ERRNOS or (
                                error.errno in _LOCK_MAYBE_UNSUPPORTED_ERRNOS
                                and time.monotonic() >= deadline - self.timeout / 2):
                            raise LockUnavailable()
                        if time.monotonic() >= deadline:
                            raise LockTimeout()
                        time.sleep(0.02)
                if os.name == 'nt' or self._same_file(fd):
                    break
                # the file was unlinked (and maybe recreated) under us: lock the one the path names now
                stale, fd = fd, None
                _discard_fd(stale)
                if time.monotonic() >= deadline:
                    raise LockTimeout()
            self._fd, fd = fd, None   # two plain assignments' worth of window: an interrupt exactly between them is practically unreachable (accepted)
        except BaseException:
            try:
                if fd is not None:
                    _discard_fd(fd)
            finally:
                self._thread_lock.release()   # a second interrupt during the cleanup must not leave the thread lock held
            raise
        return self

    def __exit__(self, *exc):
        try:
            if self._fd is not None:
                try:
                    if self.unlink and os.name != 'nt':
                        try:
                            os.unlink(self.path)  # still holding the lock: waiters re-check the inode
                        except OSError:
                            pass
                    _unlock_fd(self._fd)
                finally:
                    os.close(self._fd)
                    self._fd = None
                    if self.unlink and os.name == 'nt':  # pragma: no cover - Windows
                        try:
                            os.unlink(self.path)
                        except OSError:
                            pass
        finally:
            self._thread_lock.release()
        return False


# ── Transient refusals on Windows ────────────────────────────────────────────

_WINDOWS = os.name == 'nt'


def retry_transient(operation, seconds=None):
    """Run `operation()`; on Windows retry briefly while the system refuses a file that another thread has open or is replacing.

    Windows answers `open`, `rename` and `replace` on such a file with `PermissionError` (WinError 5 or 32) for the instant
    of the other thread's work, where POSIX hands over the old or the new file. The retry is short and bounded (about half a
    second, doubling pauses of 1 to 20 ms); a refusal that outlasts it (a real permission problem) is raised as before, and
    so is every other error. On other systems the operation runs once. It holds no lock of its own."""
    if not _WINDOWS:
        return operation()
    deadline = time.monotonic() + (TRANSIENT_RETRY_SECONDS if seconds is None else seconds)
    delay = 0.001
    while True:
        try:
            return operation()
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(delay)
            delay = min(delay * 2, 0.02)
# END SHARED prototype-server
