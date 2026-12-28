"""`skillsync dashboard attach <dir>` and `detach <dir>` (CORE-2100-MILESTONE, K23): the marker `<dir>/.skillsync/dashboard-attach` that gives a
worktree a tab of the project status page (mode `attached` of `dashboard.worktrees.mode`).

Both commands can be repeated, need no server and write nothing but the marker (and the `.skillsync` directory it lives in). A repeated `attach` sets
the modification time of the marker to now and changes nothing else: that time counts as activity of the worktree. `attach` first checks
the back link of the worktree (R2) and the exclusion (R3); for the main checkout both are a PASS without a write. The marker is a regular file
(`lstat`) in a `.skillsync` that is no link; where the system has `dir_fd` the directory is opened with `O_NOFOLLOW` and the file is handled
relative to it (the time of a marker that became a link meanwhile is set on the link, never on its target; where the system cannot do that, it is a
check before the call). It is a convenience, not access control (as `.skillsync/no-dashboard`). Exit codes: 0 PASS, 2 BLOCKED with `code`:
`invalid_project`, `worktree_rejected`, `worktree_excluded`, `marker_unsafe`, `marker_failed`.
"""
from __future__ import annotations

import contextlib
import os
import stat
import time

from .. import dashboard_worktrees, i18n, oserrors
from . import token as dashboard_token

DIRECTORY, MARKER = dashboard_worktrees.ATTACH_MARKER


class Refused(Exception):
    """A command that ends BLOCKED: `code`, the key of the message and its parameters."""

    def __init__(self, code: str, key: str, **params):
        super().__init__(code)
        self.code, self.key, self.params = code, key, params


def _unsafe() -> Refused:
    return Refused("marker_unsafe", "srv.attach.unsafe")


def _by_descriptor() -> bool:
    return (hasattr(os, "O_DIRECTORY") and hasattr(os, "O_NOFOLLOW")
            and all(call in os.supports_dir_fd for call in (os.open, os.stat, os.unlink)))


def _utime_takes_no_follow() -> bool:
    return os.utime in os.supports_follow_symlinks


@contextlib.contextmanager
def _marker_place(directory: str):
    """`(path, keywords)` that name the marker inside the plain directory `directory`: relative to a descriptor of it (a swap of the directory for a link
    after the check cannot move the write elsewhere), or the full path where the system has no `dir_fd` (Windows)."""
    if not dashboard_worktrees.plain_dir(directory):
        raise _unsafe()
    if not _by_descriptor():
        yield os.path.join(directory, MARKER), {}
        return
    handle = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        yield MARKER, {"dir_fd": handle}
    finally:
        os.close(handle)


def _present(path: str, keywords: dict) -> os.stat_result | None:
    """The `lstat` of the marker when it is there as a regular file, None when nothing is there; anything else is refused."""
    try:
        info = os.stat(path, follow_symlinks=False, **keywords)
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode):
        raise _unsafe()
    return info


def _refresh(directory: str, path: str, keywords: dict, info: os.stat_result) -> None:
    """Set the modification time of the marker to now; the access time and the content stay. A caller who may write the marker but does not own it may
    not set a time of their choice: then both times are set to now. The marker is checked again afterwards: one swapped for a link is refused."""
    if keywords and os.utime not in os.supports_dir_fd:   # `utime` alone cannot go by the descriptor: by the full path, as without `dir_fd`
        target, extra = os.path.join(directory, MARKER), {}
    else:
        target, extra = path, dict(keywords)
    if _utime_takes_no_follow():
        extra["follow_symlinks"] = False
    try:
        os.utime(target, ns=(info.st_atime_ns, time.time_ns()), **extra)
    except PermissionError:
        os.utime(target, None, **extra)
    if _present(path, keywords) is None:
        raise FileNotFoundError(target)


def write_marker(root: str) -> bool:
    """Create the marker of the worktree `root`; False when it is there already (then only its modification time is set to now)."""
    directory = os.path.join(root, DIRECTORY)
    made = False
    with contextlib.suppress(FileExistsError):
        os.mkdir(directory)
        made = True
    try:
        return _create_marker(directory)
    except BaseException:
        if made:   # no empty directory of ours is left behind; `rmdir` takes away nothing that has content
            with contextlib.suppress(OSError):
                os.rmdir(directory)
        raise


def _create_marker(directory: str) -> bool:
    with _marker_place(directory) as (path, keywords):
        info = _present(path, keywords)
        if info is not None:
            try:
                _refresh(directory, path, keywords, info)
                return False
            except FileNotFoundError:
                pass   # removed meanwhile: made again
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        try:
            handle = os.open(path, flags, 0o644, **keywords)
        except FileExistsError:   # made meanwhile: fine when it is a regular file
            if _present(path, keywords):
                return False
            raise
        os.close(handle)
    return True


def remove_marker(root: str) -> bool:
    """Remove the marker of the directory `root`; False when there is none."""
    directory = os.path.join(root, DIRECTORY)
    if not os.path.lexists(directory):
        return False
    with _marker_place(directory) as (path, keywords):
        if not _present(path, keywords):
            return False
        try:
            os.unlink(path, **keywords)
        except FileNotFoundError:
            return False
    return True


def _entry(root: str):
    """`(project, entry)` of the directory as a checkout of its git project (R2), `(project or None, None)` when it is none."""
    project = dashboard_worktrees.project_identity(root)
    if project is None:
        return None, None
    key = dashboard_worktrees.normalize_key(root)
    return project, next((item for item in dashboard_worktrees.list_entries(project) if dashboard_worktrees.normalize_key(item.path) == key), None)


def _exclusion(project) -> list:
    """`dashboard.worktrees.exclude` of the main manifest; no manifest at all = no list, an unreadable one or a bad section = ValueError."""
    main = project.main_path
    if main and os.path.isdir(main) and not os.path.isfile(os.path.join(main, ".github", ".skillsync.yaml")):
        return []
    return dashboard_token.worktree_settings(project, None, None)["exclude"]


def attach(root: str) -> tuple[str, bool, bool]:
    """`(message key, changed, main)` of `attach`; raises `Refused`."""
    project, entry = _entry(root)
    if entry is None:
        raise Refused("worktree_rejected", "srv.attach.notWorktree")
    if entry.kind == "main":
        return "srv.attach.main", False, True
    try:
        exclude = _exclusion(project)
    except ValueError as error:
        raise Refused("invalid_project", "srv.attach.invalid", reason=" ".join(str(error).split())[:300]) from None
    if dashboard_worktrees.is_excluded(entry.path, manifest_exclude=exclude, main_path=project.main_path):
        raise Refused("worktree_excluded", "srv.attach.excluded")
    changed = write_marker(entry.path)
    return ("srv.attach.attached" if changed else "srv.attach.already"), changed, False


def detach(root: str) -> tuple[str, bool, bool]:
    """`(message key, changed, main)` of `detach`: neither the back link nor the exclusion matters for taking a marker away. Without a marker, a
    directory that is no root of a checkout (no entry and no `.git` in it, e.g. a subdirectory of a worktree) is refused: "not attached" would
    read as a statement about the worktree around it."""
    _project, entry = _entry(root)
    if entry is not None and entry.kind == "main":
        return "srv.attach.main", False, True
    real = os.path.realpath(root)
    changed = remove_marker(real)
    if not changed and entry is None and not os.path.lexists(os.path.join(real, ".git")):
        raise Refused("worktree_rejected", "srv.attach.notRoot")
    return ("srv.attach.detached" if changed else "srv.attach.notAttached"), changed, False


def _language(root: str) -> str:
    """The language of the human lines (`i18n.effective_language`): the machine key, else the manifest of the project of `root` (its main
    checkout), else the default; also without a manifest that can be read. The JSON `reason` does not depend on it (`blocked_report`)."""
    from ..common import read_project
    project = dashboard_worktrees.project_identity(root)
    manifest = None
    for base in (project.main_path if project else None, root):
        if base:
            try:
                manifest = read_project(base)[1]
                break
            except Exception:  # noqa: BLE001 - the language of a message never decides the result
                continue
    return i18n.effective_language(manifest)[0]


def _command(args, operation) -> int:
    from ..common import emit
    root = os.path.expanduser(args.path)
    lang = i18n.effective_language()[0]   # until the project of the directory is known
    try:
        if not os.path.isdir(root):
            raise Refused("invalid_project", "srv.attach.noDirectory")
        lang = _language(root)
        key, changed, main = operation(root)
    except Refused as refusal:
        return dashboard_token.blocked_report(args, refusal.code, refusal.key, lang, **refusal.params)
    except (OSError, ValueError) as error:
        reason = " ".join(oserrors.describe(error).split())[:300]
        return dashboard_token.blocked_report(args, "marker_failed", "srv.attach.writeFailed", lang, reason=reason)
    if args.json:
        return emit({"schema": 1, "status": "PASS", "action": args.dashboard_action, "changed": changed, "main": main})
    print(i18n.t(lang, key))
    return 0


def attach_command(args) -> int:
    return _command(args, attach)


def detach_command(args) -> int:
    return _command(args, detach)


def register(actions) -> None:
    """Adds the actions `dashboard attach` and `dashboard detach`."""
    for name, func, summary, description in (
            ("attach", attach_command, "Attach a worktree to the Cockpit: its project server shows a tab for it",
             "Attach a worktree to the Cockpit of the project by writing the marker .skillsync/dashboard-attach in it, after the check of its git back "
             "link and of the exclusion. Nothing else is written and no server is needed; repeating it only sets the modification time of the "
             "marker to now, which counts as activity of the worktree. The main checkout always has a tab (nothing is written)."),
            ("detach", detach_command, "Detach a worktree from the Cockpit: remove its marker",
             "Remove the marker .skillsync/dashboard-attach of a worktree (give its root directory). Nothing else is changed and no server is needed; "
             "repeating it changes nothing. A tab pinned by `dashboard serve` in that directory stays for the life of the server.")):
        parser = actions.add_parser(name, help=summary, description=description)
        parser.add_argument("path", metavar="dir", help="directory of the worktree")
        parser.add_argument("--json", action="store_true", help="JSON {schema, status, action, changed, main} or BLOCKED {code, reason} (exit 2)")
        parser.set_defaults(func=func)
