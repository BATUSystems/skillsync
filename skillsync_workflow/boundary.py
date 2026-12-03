"""The write boundary of a project (CORE-2100-SEC K1, spec D1): the one place of the rule, used by `link`, `instructions`, `watch`, `pull`, `add`,
`import`, `skills remove` (and the state file of `push`).

* MANAGED DIRECTORIES (`MANAGED_DIRS`): one that exists (also as a dangling link) and whose real path leaves the real path of the project, or a
  `.github/skills` that resolves anywhere but to its own directory, BLOCKS the project before its first write (`blocked`, exit 2).
* TARGETS: every write and removal under the project path is checked right before the operation (`check`, `check_entry` and the helpers below):
  the real path of the target (a link is followed, also a dangling one; `os.path.realpath` resolves the parent too) must stay inside the real path
  of the project and outside its `.git`. A refusal prints one `[error]` line, marks the project as failed (exit 1) and raises `BoundaryError`,
  which `step()` and `project()` stop. Removing a link ENTRY (never its target) only needs the directory of the entry inside the project.
* Paths that are not under the project (layers, the composite cache, the state directories of the machine) are not checked at all.

Windows: a junction is a link here (`is_link`: a reparse point with a name-surrogate tag; when the tag is not known, the comparison of
`realpath` with `normcase` on both sides; both work on 3.11); a junction entry is removed with `os.rmdir`/`os.unlink`, never by entering its target.
The check narrows, but does not close, the window in which another process swaps a directory for a link between the check and the write (TOCTOU)."""
from __future__ import annotations

import errno
import os
import shutil
import stat
import sys
from pathlib import Path, PureWindowsPath

from .fsutil import isabs, rmtree_force
from .oserrors import own_error

MANAGED_DIRS = (".github", ".github/skills", ".github/instructions", ".claude", ".claude/skills", ".claude/agents", ".claude/hooks",
                ".claude/output-styles", ".codex", ".codex/agents", ".agents", ".agents/skills", ".cursor", ".cursor/rules", ".vscode")
OWN_DIRECTORY_ONLY = (".github/skills",)   # must resolve to its own directory (anything that link prunes there must be the project's)
_REPARSE_POINT = 0x400   # FILE_ATTRIBUTE_REPARSE_POINT
_NAME_SURROGATE = 0x20000000   # reparse tag bit of a name surrogate (IO_REPARSE_TAG_SYMLINK, IO_REPARSE_TAG_MOUNT_POINT = junction)


class BoundaryError(Exception):
    """A refused write or removal (exit 1). Deliberately neither `OSError` nor `ValueError`: the writers turn those into warnings or exit 2."""


def _plain(text: str) -> str:
    """Without the Windows extended-length prefix (`\\\\?\\`, `\\\\?\\UNC\\`), so that both sides of a comparison have the same form."""
    if text.startswith("\\\\?\\UNC\\"):
        return "\\\\" + text[8:]
    if text.startswith("\\\\?\\"):
        return text[4:]
    return text


def _real(path) -> str:
    """`normcase(realpath(abspath(path)))` without the `\\\\?\\` prefix; a path that cannot be resolved stays absolute (compared as it is)."""
    try:
        return os.path.normcase(_plain(os.path.realpath(os.path.abspath(path))))
    except (OSError, ValueError):
        return os.path.normcase(_plain(os.path.abspath(path)))


def _display(path) -> str:
    try:
        return _plain(os.path.realpath(os.path.abspath(path)))
    except (OSError, ValueError):
        return _plain(os.path.abspath(path))


def _within(path: str, root: str) -> bool:
    if path == root:
        return True
    return path.startswith(root if root.endswith(os.sep) else root + os.sep)


def is_link(path) -> bool:
    """True for a symlink or a junction (also a dangling one), never following it.

    Windows: only a reparse point whose tag is a name surrogate (symlink, mount point = junction) is a link; other reparse points (OneDrive
    `CLOUD_*` placeholders, dedup, ProjFS) are ordinary files and directories of the user. When the tag is not known (0), a reparse point is a link
    only when `realpath` leads elsewhere (both sides with `normcase`, without the `\\\\?\\` prefix; works on Python 3.11)."""
    try:
        info = os.lstat(path)
    except (OSError, ValueError):
        return False
    if stat.S_ISLNK(info.st_mode):
        return True
    if not getattr(info, "st_file_attributes", 0) & _REPARSE_POINT:
        return False
    tag = getattr(info, "st_reparse_tag", 0) or 0
    if tag:
        return bool(tag & _NAME_SURROGATE)
    entry = os.path.abspath(path)
    return _real(entry) != os.path.normcase(os.path.join(_real(os.path.dirname(entry)), os.path.basename(entry)))


def unsafe_relative(rel) -> bool:
    """A relative path (of the copy state) that is absolute, has a drive or a `..` component: it could point anywhere."""
    if not isinstance(rel, str):
        return True
    if rel == "":
        return False
    if isabs(rel) or PureWindowsPath(rel).drive or rel.startswith(("/", "\\")):
        return True
    return any(part == ".." for part in rel.replace("\\", "/").split("/"))


class Project:
    """The boundary of one project: its lexical and real path and its `.git`."""

    def __init__(self, root):
        self.root = Path(root)
        self.lexical = os.path.normcase(os.path.abspath(root))
        self.real = _real(root)
        self.git = os.path.join(self.real, ".git")
        self.failed = False
        self.reported = set()

    def covers(self, path) -> bool:
        """True for a path written under the project (by its given path or by its real path)."""
        lexical = os.path.normcase(os.path.abspath(path))
        return _within(lexical, self.lexical) or _within(lexical, self.real)

    def reason(self, path, entry: bool = False):
        """None when `path` may be written (`entry`: the entry itself, a link not followed, may be created or removed), else the reason."""
        if not self.covers(path):
            return None
        if entry:
            absolute = os.path.abspath(path)
            real = os.path.join(_real(os.path.dirname(absolute)), os.path.normcase(os.path.basename(absolute)))
            shown = os.path.join(_display(os.path.dirname(absolute)), os.path.basename(absolute))
        else:
            real, shown = _real(path), _display(path)
        if not _within(real, self.real):
            return f"resolves outside the project ({shown})"
        if _within(real, self.git):
            return f"resolves into .git of the project ({shown})"
        return None


_STACK: list = []


class project:
    """`with boundary.project(root) as ctx:` activates the checks for `root`; a `BoundaryError` that reaches the end is stopped (`ctx.failed`)."""

    def __init__(self, root):
        self.ctx = Project(root)

    def __enter__(self) -> Project:
        _STACK.append(self.ctx)
        return self.ctx

    def __exit__(self, kind, value, traceback) -> bool:
        _STACK.remove(self.ctx)
        if kind is not None and issubclass(kind, BoundaryError):
            self.ctx.failed = True
            return True
        return False


class step:
    """`with boundary.step():` one operation of a project: a refusal inside it (already printed) does not stop the next operations."""

    def __enter__(self):
        return self

    def __exit__(self, kind, value, traceback) -> bool:
        return kind is not None and issubclass(kind, BoundaryError)


def current():
    return _STACK[-1] if _STACK else None


def _emit(message: str) -> None:
    print(message)
    sys.stdout.flush()


def fail(message: str) -> None:
    """A failure of the project without stopping the current operation (exit 1): printed once."""
    ctx = current()
    if ctx is not None:
        ctx.failed = True
        if message in ctx.reported:
            return
        ctx.reported.add(message)
    _emit(message)


def reject(message: str) -> None:
    """Refuse the current operation: `[error] <message>`, the project fails (exit 1), `BoundaryError` is raised."""
    fail(f"[error] {message}")
    raise BoundaryError(message)


def _refuse(path, action: str, reason: str) -> None:
    reject(f"{path}: {action} refused, the target {reason}; nothing {'removed' if action == 'removal' else 'written'} there "
           "(replace the link with a file or directory of the project)")


def check(path, action: str = "write") -> None:
    """Before a write (or a removal of a real file or directory) under the active project: refuse a target outside it or in its `.git`."""
    ctx = current()
    if ctx is None:
        return
    reason = ctx.reason(path)
    if reason:
        _refuse(path, action, reason)


def check_entry(path, action: str = "removal") -> None:
    """Before creating or removing the ENTRY `path` itself (a link is not followed): its directory must lie in the project, outside `.git`."""
    ctx = current()
    if ctx is None:
        return
    reason = ctx.reason(path, entry=True)
    if reason:
        _refuse(path, action, reason)


def refusal(root, path, entry: bool = False):
    """The reason (or None) without an active project, e.g. for a manifest that is only read."""
    return Project(root).reason(path, entry)


# ------------------------------------------------------------------ guarded operations


def holds(path, data: bytes) -> bool:
    """True when `path` itself (not a link) is a regular file with exactly these bytes."""
    try:
        info = os.lstat(path)
        if not stat.S_ISREG(info.st_mode) or info.st_size != len(data):
            return False
        return Path(path).read_bytes() == data
    except OSError:
        return False   # unreadable or missing: let the write say what is wrong


def write_text(path, content: str) -> None:
    """Text with LF line endings (`write_text_lf`) after `check`. A regular file that already holds the same bytes is not written again (its time
    stays, so a second `link` changes nothing); a link is written through as before."""
    check(path)
    if holds(path, content.encode("utf-8")):
        return
    with Path(path).open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(content)


def write_bytes(path, data: bytes) -> None:
    check(path)
    Path(path).write_bytes(data)


def link_target(path) -> Path:
    """The file a write to `path` lands in: the real path of a link (also a dangling one), else `path` itself. `check(path)` comes first: only the
    path under the project is known to be covered."""
    return Path(_plain(os.path.realpath(path))) if is_link(path) else Path(path)


def replace_file(path, temporary, data: bytes) -> None:
    """Atomic write of `path`: the new content goes into `temporary` (created exclusively, in the directory of the target, with the permissions of the
    original) and `os.replace` puts it in place, so an interruption leaves the original as it was. A link at `path` stays and its target is replaced.
    The link, the temporary file and the target are all checked. On a failure the temporary file of this call is removed."""
    from .prototype_server import retry_transient   # lazy: the module is large
    check(path)
    target = link_target(path)
    check(temporary)
    check(target)
    try:
        mode = stat.S_IMODE(os.stat(target).st_mode)
    except FileNotFoundError:
        mode = None
    if mode is not None and not os.access(target, os.W_OK):   # a rename would go over a file the user made read-only
        raise own_error(errno.EACCES, "the file is read-only", str(target))
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    descriptor = os.open(temporary, flags, 0o666 if mode is None else 0o600)   # never wider than the original, also before `chmod`
    done = False
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if mode is not None:
            os.chmod(temporary, mode)
        retry_transient(lambda: os.replace(temporary, target))   # Windows refuses for an instant while another process has the file open
        done = True
    finally:
        if not done:
            try:
                os.chmod(temporary, 0o600)   # Windows does not remove a read-only file
                os.unlink(temporary)
            except OSError:
                pass


def make_dirs(path) -> None:
    """`mkdir(parents=True, exist_ok=True)` after `check` (the real path of a missing directory is resolved through its existing parents)."""
    check(path)
    Path(path).mkdir(parents=True, exist_ok=True)


def copy_file(source, dest, executable: bool = False) -> None:
    """Content and mode of `source` into `dest` (writes THROUGH a link at `dest`) after `check` of `dest`; `executable` adds the x bits. A
    directory at `dest` and a `dest` that is the source itself (also through a link) are refused. The times of the source are NOT copied: a refreshed copy with the size and the time of the previous one
    looks unchanged to `git status` (the stat cache of the index), so the new content could stay unnoticed. A file with the same bytes is
    not rewritten (and the mode is set only when it differs), so a second `link` changes nothing."""
    check(dest)
    if os.path.isdir(dest):
        reject(f"{dest}: write refused, a directory stands where the file goes; nothing written there (move or delete it)")
    if os.path.exists(dest) and os.path.samefile(source, dest):   # a chmod through such a link would change the file of the layer
        reject(f"{dest}: write refused, it is the same file as the source {source}; nothing written there (remove the link)")
    if not (os.path.isfile(dest) and Path(source).read_bytes() == Path(dest).read_bytes()):   # same bytes: no write, the time stays
        shutil.copyfile(source, dest)
    mode = stat.S_IMODE(os.stat(source).st_mode) | (0o111 if executable else 0)
    if stat.S_IMODE(os.stat(dest).st_mode) != mode:
        os.chmod(dest, mode)


def install_file(source, dest, executable: bool = False) -> None:
    """The directory of `dest` and the copy of `source`, both checked."""
    make_dirs(Path(dest).parent)
    copy_file(source, dest, executable)


def remove_entry_link(path) -> None:
    """Remove the link or junction `path` itself, never its target."""
    check_entry(path)
    try:
        os.unlink(path)
    except OSError:
        if os.name != "nt":
            raise
        os.rmdir(path)   # a junction (or a directory symlink) on Windows: removes the entry, not the target


def remove(path) -> None:
    """Remove `path`: a link (also a junction, also dangling) as an entry; a file or a directory tree after `check` (`rmtree` unlinks the links
    inside a tree without following them)."""
    path = Path(path)
    if is_link(path):
        remove_entry_link(path)
    elif path.is_file():
        check(path, "removal")
        path.unlink()
    elif path.is_dir():
        check(path, "removal")
        rmtree_force(path)


def remove_empty_dir(path) -> bool:
    """`rmdir` of an empty directory after `check`; False when it is not empty (or cannot be removed)."""
    check(path, "removal")
    try:
        os.rmdir(path)
    except OSError:
        return False
    return True


# ------------------------------------------------------------------ D1.1: managed directories


def blocked(project_dir) -> list:
    """[(rel, target)] of the managed directories that block `project_dir`: a directory (also a dangling link) whose real path leaves the real path
    of the project, and a `.github/skills` that does not resolve to its own directory. A child of a reported directory is not reported again."""
    root = Path(project_dir)
    root_real = _real(root)
    found = []
    for rel in MANAGED_DIRS:
        if any(rel.startswith(parent + "/") for parent, _target in found):
            continue
        path = root.joinpath(*rel.split("/"))
        if not os.path.lexists(path):
            continue
        real = _real(path)
        if rel in OWN_DIRECTORY_ONLY:
            own = os.path.join(_real(path.parent), os.path.normcase(path.name))
            if real != own:
                found.append((rel, _display(path)))
        elif not _within(real, root_real):
            found.append((rel, _display(path)))
    return found


def blocked_messages(project_dir) -> list:
    """The `[blocked]` lines of `blocked` (empty: the project may be written)."""
    lines = []
    for rel, target in blocked(project_dir):
        if rel in OWN_DIRECTORY_ONLY:
            why = f"{rel} is a link or junction to {target}; it must be a directory of its own"
        else:
            why = f"{rel} resolves outside the project ({target})"
        lines.append(f"[blocked] {project_dir}: {why}; nothing written or removed in this project - replace the link with a directory "
                     "(or move the project), then run `skillsync link` again")
    return lines
