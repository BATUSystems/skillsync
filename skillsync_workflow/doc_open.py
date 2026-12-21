"""The one reader of project documents for the Kokpit that never follows a link on the way (CORE-2800-PLAN-READ).

A path that was checked is not a file that is read: between `resolve_doc` and the `open` somebody can delete the file or put a link in its
place (or in the place of one of its directories), and the read then fails with an error or hands out a file from outside the project. This
module opens the file itself and answers only for the file it opened:

- Linux and macOS (`dir_fd`, `O_NOFOLLOW`, `O_DIRECTORY`): the root is opened, then every directory and the file are opened from the one
  before, each without following a link. The window is closed, also for a directory that is swapped for a link.
- Windows (no `dir_fd`): `lstat`, open, `fstat`, `realpath` equal to the path and `samestat` with the opened file, up to three attempts (a plain
  replacement of the file, `PermissionError` while an editor or git holds it). The window is narrowed, not closed: a junction or a link that is
  put in place between the check and the `open` needs three changes in a row to get through.

Every refusal is an `OSError`: a link, a directory, a FIFO or another kind of file, a missing file, a path outside the root or with `..`, a file
that is not the one that was checked. The handle (`Doc`) lives only for the time of the read; it is a context manager. The text is read from it
(`read`), and so is the git blob sha of the WHOLE file (`sha`, the one `status.git_blob_sha` gives, which `set_doc_status` compares), also when
only the beginning was read before; `read_at` and `tail` read from an offset and from the end of the same handle, and `doc_stat` gives the stat of a regular file without reading it. The root may be any directory (the git directory, the store of drafts), not only the project root. This module depends on nothing of the product, so `testing/test_gate.py` can import it without a cycle."""
import errno
import hashlib
import os
import stat
import time
import warnings
from pathlib import Path

CHUNK = 1 << 16
ATTEMPTS = 3   # the fallback only: a replaced file and a `PermissionError` are tried again this many times


_WALKS_WITH_DIR_FD = hasattr(os, 'O_NOFOLLOW') and hasattr(os, 'O_DIRECTORY') and os.open in os.supports_dir_fd   # settled once: a test that replaces `os.open` must not change it


def _by_descriptor():
    """Whether this system can walk a path with `dir_fd` and `O_NOFOLLOW` (Linux, macOS). A test forces the other branch by replacing this."""
    return _WALKS_WITH_DIR_FD


class _Changed(OSError):
    """The file that was opened is not the file at the path (it was replaced in the meantime)."""


def _refuse(code, text, path=None):
    return OSError(code, text, str(path) if path is not None else None)


def _parts(root, target):
    """`(real root, [names below it])` of `target`: the target may be spelled under the root as given or under its real path. Never resolved
    itself (a link on the way is the point), never with `..`."""
    root_real = Path(os.path.realpath(root))
    target = Path(target)
    if '..' in target.parts:   # the root is resolved (`realpath` above), so `..` in it is harmless; in the target it is a way out
        raise _refuse(errno.EACCES, 'path with `..`', target)
    for base in (Path(root), root_real):
        try:
            names = target.relative_to(base).parts
        except ValueError:
            continue
        if names:
            return root_real, list(names)
    raise _refuse(errno.EACCES, 'outside the project', target)


def _open_by_descriptor(root_real, names):
    close_on_exec = getattr(os, 'O_CLOEXEC', 0)
    descriptor = os.open(root_real, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | close_on_exec)
    try:
        for name in names[:-1]:
            following = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | close_on_exec, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = following
        leaf = os.open(names[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, 'O_NOCTTY', 0) | close_on_exec, dir_fd=descriptor)   # NONBLOCK: a FIFO does not wait
    finally:
        os.close(descriptor)
    try:
        info = os.fstat(leaf)
        if not stat.S_ISREG(info.st_mode):
            raise _refuse(errno.EINVAL, 'not a regular file', names[-1])
    except BaseException:
        os.close(leaf)
        raise
    return leaf, info


def _open_by_path(root_real, names):
    path = root_real.joinpath(*names)
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0) | getattr(os, 'O_NOCTTY', 0) | getattr(os, 'O_BINARY', 0)
    last = None
    for attempt in range(ATTEMPTS):
        try:
            if not stat.S_ISREG(os.lstat(path).st_mode):   # a link, a directory, a FIFO: no open at all
                raise _refuse(errno.EINVAL, 'not a regular file', path)
            descriptor = os.open(path, flags)
            try:
                info = os.fstat(descriptor)
                real = os.path.realpath(path)
                if not stat.S_ISREG(info.st_mode):
                    raise _refuse(errno.EINVAL, 'not a regular file', path)
                if os.path.normcase(real) != os.path.normcase(os.path.normpath(str(path))) or not os.path.samestat(info, os.stat(real)):
                    raise _Changed(errno.EAGAIN, 'the file is not the one at the path', str(path))
            except BaseException:
                os.close(descriptor)
                raise
            return descriptor, info
        except (_Changed, PermissionError) as error:
            last = error
            if attempt + 1 < ATTEMPTS:
                time.sleep(0.01 * (attempt + 1))
    raise _refuse(getattr(last, 'errno', None) or errno.EAGAIN, 'the file kept changing or was busy', path) from last


class Doc:
    """An open regular file of the project. `info` is its `os.stat_result` (from the open handle), `name` the name of the file."""

    def __init__(self, descriptor, info, name):
        self._descriptor, self.info, self.name, self._whole = descriptor, info, name, None

    @property
    def closed(self):
        return self._descriptor is None

    def _rewind(self):
        if self._descriptor is None:
            raise ValueError('the document is closed')
        os.lseek(self._descriptor, 0, os.SEEK_SET)

    def _read_from(self, offset, limit):
        if self._descriptor is None:
            raise ValueError('the document is closed')
        if offset < 0 or limit < 0:
            raise ValueError('offset and limit must not be negative')
        os.lseek(self._descriptor, offset, os.SEEK_SET)
        chunks, count = [], 0
        while count < limit:
            chunk = os.read(self._descriptor, min(CHUNK, limit - count))
            if not chunk:
                break
            chunks.append(chunk)
            count += len(chunk)
        return b''.join(chunks)

    def read(self, limit):
        """The first `limit` bytes of the file (all of it when it is shorter), always from the beginning."""
        data = self._read_from(0, limit)
        if len(data) < limit and len(data) == self.info.st_size:   # the whole file, and it ended where the stat said
            self._whole = data
        return data

    def read_at(self, offset, limit):
        """Up to `limit` bytes from byte `offset` (`b''` at or after the end), from the same handle; does not change what `read` and `sha` answer."""
        return self._read_from(offset, limit)

    def tail(self, limit):
        """The last `limit` bytes of the file (all of it when it is shorter), by the size the handle reported."""
        return self._read_from(max(0, self.info.st_size - limit), limit)

    def sha(self):
        """The git blob sha of the whole file (SHA-1 of `blob <size>\\0` and the content), from this handle; None when the file does not have
        the size the stat said (it was changed while it was read)."""
        size = self.info.st_size
        if self._whole is not None:
            return hashlib.sha1(b'blob %d\0' % size + self._whole).hexdigest()
        self._rewind()
        digest = hashlib.sha1(b'blob %d\0' % size)
        count = 0
        while True:
            chunk = os.read(self._descriptor, CHUNK)
            if not chunk:
                break
            count += len(chunk)
            if count > size:
                return None
            digest.update(chunk)
        return digest.hexdigest() if count == size else None

    def close(self):
        if self._descriptor is not None:
            descriptor, self._descriptor = self._descriptor, None
            os.close(descriptor)

    def __del__(self):
        if getattr(self, '_descriptor', None) is not None:   # a path that forgot `close()` must not keep the descriptor for good (EMFILE on many documents)
            warnings.warn(f'doc_open.Doc of {getattr(self, "name", "?")} was not closed', ResourceWarning, stacklevel=2, source=self)
            self.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def open_doc(root, target):
    """`Doc` of the regular file `target` below `root`, or `OSError`. `target` is the path `resolve_doc` returned or a path as it lies under the
    root (the root may be spelled with or without a link in it); a link in any component of it is a refusal."""
    try:
        root_real, names = _parts(root, target)
        descriptor, info = (_open_by_descriptor if _by_descriptor() else _open_by_path)(root_real, names)
    except ValueError as error:   # a NUL in the path: still only `OSError` for the caller
        raise _refuse(errno.EINVAL, str(error), target) from None
    return Doc(descriptor, info, names[-1])


def _stat_by_descriptor(root_real, names):
    close_on_exec = getattr(os, 'O_CLOEXEC', 0)
    descriptor = os.open(root_real, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | close_on_exec)
    try:
        for name in names[:-1]:
            following = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | close_on_exec, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = following
        return os.stat(names[-1], dir_fd=descriptor, follow_symlinks=False)   # the leaf itself, never what a link points to; no open (a FIFO does not matter)
    finally:
        os.close(descriptor)


def doc_stat(root, target):
    """`os.stat_result` of the regular file `target` below `root` without opening it, or None for everything `open_doc` refuses (a link, a
    directory, a FIFO, a missing file, a path outside the root). The content is not read and no link on the way is followed (a directory
    swapped for a link is refused where `dir_fd` exists, as in `open_doc`; on Windows the answer is `lstat` of the path, which has the narrower
    guarantee of the fallback). A link is never `stat`-ed through: the time of its target does not count."""
    try:
        root_real, names = _parts(root, target)
        info = _stat_by_descriptor(root_real, names) if _by_descriptor() else os.lstat(root_real.joinpath(*names))
    except (OSError, ValueError):
        return None
    return info if stat.S_ISREG(info.st_mode) else None
