"""Where the milestones of a project are read from and which plan copies bind to their packages (spec "Źródło i zakres projektu" and "Plany z
worktree").

Everything here only reads files: git is never run (no `git worktree list`), only `.git`, `commondir`, `HEAD` and the entries of
`<common dir>/worktrees/` are read, and `core.worktree` of the config of a common directory that is not named `.git`. A read error is never taken for absence: the source checkout then cannot be detected
(`Undetectable`), and a plan, a folder or a worktree that cannot be read is a `file-skipped` problem that blocks readiness. The back link
of a worktree is verified as for the tabs of the status page (`dashboard_worktrees`).

Messages written here name no absolute path and no directory: a problem carries the name of the worktree and whether it is excluded from
the page, so that `status` and the page can leave both out.
"""
from __future__ import annotations

import errno
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path

import yaml

from . import dashboard_listen, fsutil, pathfmt
from . import dashboard_worktrees as wt
from . import milestone_check as mc
from . import milestones as ms
from . import plan_closure
from . import protocol_tokens as tokens
from .common import _environment_secrets, _redact, decode_text, file_lines, read_yaml
from .delivery_mode import delivery_info

PLANS_PARTS = ('docs', 'plans')
PLANS_DIR = '/'.join(PLANS_PARTS)
WORKTREES_PATH = '.git/worktrees'     # the `path` of a problem about the list of worktrees or one of its entries
MANIFEST_PATH = '.github/.skillsync.yaml'
MAX_WORKTREES = 64                    # entries of one `worktrees/` list
MAX_PLANS = 1000                      # plans of one directory, the newest names
MAX_PLAN_BYTES = 512 * 1024
HEAD_BYTES = 8 * 1024                 # only the header of a plan is read; it has to end within these bytes
HEAD_MARGIN = 4096                    # characters masked beyond the header, so that a secret on its end is whole when it is masked
PLAN_STATUSES = ('draft', 'approved', 'in_progress', 'done', 'archived')
_GITDIR = re.compile(r'gitdir:\s*(.+)')
_CONFIG_SECTION = re.compile(r'\[\s*([A-Za-z0-9.-]+)(\s+"(?:\\.|[^"\\])*")?\s*\]\s*')
_CONFIG_ESCAPES = {'\\': '\\', '"': '"', 'n': '\n', 't': '\t', 'b': '\b'}
MAX_CONFIG_BYTES = 1024 * 1024
REFTABLE_HEAD = '.invalid'            # the branch `HEAD` names in a repository with the reftable format: the real one cannot be told
_HEADING = re.compile(rb'(?:\A|(?<=[\r\n]))## ')


class Undetectable(Exception):
    """The source checkout (or the git data of a directory) cannot be told; the message is the reason, without paths."""


# --------------------------------------------------------------------------- git files

def _stat(path, what: str):
    """`os.stat(path)`, None when nothing is there; any other error is `Undetectable`."""
    try:
        return os.stat(path)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as error:
        raise Undetectable(f'{what} cannot be read ({type(error).__name__})') from None


def _read_small(path, what: str, limit: int = 64 * 1024, follow: bool = True) -> str:
    try:
        flags = os.O_RDONLY | getattr(os, 'O_NONBLOCK', 0) | getattr(os, 'O_BINARY', 0)
        if not follow:
            if os.path.islink(path):
                raise Undetectable(f'{what} is a link')
            flags |= getattr(os, 'O_NOFOLLOW', 0)
        with os.fdopen(os.open(path, flags), 'rb') as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                raise Undetectable(f'{what} is not a regular file')
            return handle.read(limit).decode('utf-8', errors='surrogateescape')
    except (OSError, ValueError) as error:
        raise Undetectable(f'{what} cannot be read ({type(error).__name__})') from None


def _resolve(base: str, value: str) -> str:
    return os.path.normpath(value if fsutil.isabs(value) else os.path.join(base, value))


@dataclass(frozen=True)
class Location:
    """The repository a directory is in. `top`: the directory with `.git`; `linked`: a linked worktree (its git directory has `commondir`)."""
    directory: str
    top: str
    git_dir: str
    common_dir: str
    linked: bool

    @property
    def relative(self) -> str:
        """The path of the directory under `top`, with `/`; '' for `top` itself."""
        found = os.path.relpath(self.directory, self.top)
        return '' if found == '.' else found.replace(os.sep, '/')


def locate(directory) -> Location | None:
    """The first `.git` at `directory` or above it, None without any; `Undetectable` when it is damaged or cannot be read."""
    start = current = os.path.realpath(os.fspath(directory))
    while True:
        dot_git = os.path.join(current, '.git')
        info = _stat(dot_git, '`.git`')
        if info is not None:
            break
        if os.path.islink(dot_git):
            raise Undetectable('`.git` is a link to nothing')
        parent = os.path.dirname(current)
        if parent == current:
            return None
        current = parent
    if stat.S_ISDIR(info.st_mode):
        return Location(start, current, dot_git, os.path.realpath(dot_git), False)
    match = _GITDIR.match(_read_small(dot_git, '`.git`').strip())
    if not match:
        raise Undetectable('`.git` has no `gitdir:` line')
    git_dir = _resolve(current, match.group(1).strip())
    target = _stat(git_dir, 'the git directory')
    if target is None or not stat.S_ISDIR(target.st_mode):
        raise Undetectable('the git directory named by `.git` is missing')
    commondir = os.path.join(git_dir, 'commondir')
    if _stat(commondir, '`commondir`') is None:
        if _stat(os.path.join(git_dir, 'gitdir'), '`gitdir` of the git directory') is not None:
            raise Undetectable('a worktree entry without `commondir`')
        return Location(start, current, git_dir, os.path.realpath(git_dir), False)   # a submodule or `--separate-git-dir`
    value = _read_small(commondir, '`commondir`').strip()
    if not value:
        raise Undetectable('`commondir` is empty')
    if '\0' in value:
        raise Undetectable('`commondir` has a NUL character')
    return Location(start, current, git_dir, os.path.realpath(_resolve(git_dir, value)), True)


def _is_bare(common: str) -> bool:
    """`bare = true` in the config of the common directory; a missing config is not bare, an unreadable one is `Undetectable`."""
    config = os.path.join(common, 'config')
    if _stat(config, 'the git config') is None:
        return False
    return bool(re.search(r'^\s*bare\s*=\s*true\s*$', _read_small(config, 'the git config', MAX_CONFIG_BYTES), re.IGNORECASE | re.MULTILINE))


def _config_value(raw: str) -> str | None:
    """A value of a git config line (quotes, escapes, comments), or None for one that is not whole."""
    kept, quoted, end, characters = [], False, 0, iter(raw)
    for char in characters:
        if char == '\\':
            char = _CONFIG_ESCAPES.get(next(characters, ''))
            if char is None:
                return None   # an unknown escape or a value continued on the next line
        elif char == '"':
            quoted, end = not quoted, len(kept)
            continue
        elif char in '#;' and not quoted:
            break
        elif char.isspace() and not quoted:
            kept.append(char)   # kept only when more of the value follows
            continue
        kept.append(char)
        end = len(kept)
    return None if quoted else ''.join(kept[:end])


def _core_worktree(text: str) -> str | None:
    """The last `core.worktree` of a git config (included files are not read), or None."""
    core, found = False, None
    for line in text.split('\n'):
        line = line.strip()
        if line.startswith('['):
            section = _CONFIG_SECTION.match(line)
            core = bool(section) and section.group(1).lower() == 'core' and section.group(2) is None
            line = line[section.end():] if section else ''
        key = re.match(r'worktree\s*=\s*', line, re.IGNORECASE) if core else None
        if key:
            found = _config_value(line[key.end():])
    return found


def _configured_checkout(common: str) -> str | None:
    """The main checkout `core.worktree` of the config of `common` names, when its `.git` is a file that points back at `common`."""
    try:
        text = _read_small(os.path.join(common, 'config'), 'the git config', MAX_CONFIG_BYTES + 1, follow=False)
        value = _core_worktree(text) if len(text) <= MAX_CONFIG_BYTES else None
        if not value:
            return None
        checkout = os.path.realpath(_resolve(common, value))
        match = _GITDIR.match(_read_small(os.path.join(checkout, '.git'), '`.git`', follow=False).strip())
        if not match or wt.normalize_key(_resolve(checkout, match.group(1).strip())) != wt.normalize_key(common):
            return None
    except (Undetectable, OSError, ValueError):
        return None
    return checkout


def _main_checkout(common: str, named: str | None) -> tuple[str | None, bool]:
    """`(main checkout, it cannot be located)` of a repository; `(None, False)` for a bare one. `named`: the top of the source or the session
    directory when it is not a linked worktree of this repository, the last resort for a common directory that is not named `.git`."""
    try:
        bare = _is_bare(common)
    except Undetectable:
        bare = False   # read it: more plans, never fewer
    if bare:
        return None, False
    parent = os.path.dirname(common)
    if os.path.basename(common) == '.git' and os.path.isdir(parent):
        return parent, False
    found = _configured_checkout(common) or named
    return found, found is None


def _verify_back_link(location: Location) -> None:
    """`Undetectable` unless the entry of a linked worktree and its directory name each other (as for the tabs of the status page)."""
    rejected: list = []
    try:
        checkout = wt._accept_worktree(location.common_dir, location.git_dir, os.path.basename(location.git_dir), rejected.append)
    except (OSError, ValueError) as error:
        raise Undetectable(f'the worktree entry cannot be read ({type(error).__name__})') from None
    if checkout is None or wt.normalize_key(checkout) != wt.normalize_key(location.top):
        reason = rejected[0].rsplit('(', 1)[-1].rstrip(')') if rejected else 'the entry names another directory'
        raise Undetectable(f'the worktree is not verified: {reason}')


def detect_source(directory) -> Path:
    """The source checkout of the directory a command is run for: the directory itself, or in a linked worktree the same relative path in
    the main checkout (the parent of the common directory `.git`). `Undetectable` for a bare repository, `--separate-git-dir`, a damaged
    entry, a missing back link or a read error: there is no fallback to the files of the worktree."""
    location = locate(directory)
    if location is None or not location.linked:
        return Path(os.path.realpath(os.fspath(directory)))
    common = location.common_dir
    if os.path.basename(common) != '.git':
        raise Undetectable('the common git directory is not named `.git` (a bare or separate repository, a submodule)')
    head = _stat(os.path.join(common, 'HEAD'), 'the `HEAD` of the repository')
    if head is None or not stat.S_ISREG(head.st_mode):
        raise Undetectable('the common git directory has no `HEAD`')
    if _is_bare(common):
        raise Undetectable('the repository is bare')
    _verify_back_link(location)
    source = os.path.normpath(os.path.join(os.path.dirname(common), location.relative))
    _stat(source, 'the directory in the main checkout')   # an error is not absence
    return Path(source)


def _head_branch(directory) -> tuple[bool, str | None]:
    """`(in a repository, the branch `HEAD` names)`; None for a detached HEAD, without a repository and for a `HEAD` that cannot be read or
    holds a name that is not printable."""
    try:
        location = locate(directory)
        if location is None:
            return False, None
        text = _read_small(os.path.join(location.git_dir, 'HEAD'), '`HEAD`', 4096).strip()
    except Undetectable:
        return True, None
    prefix = 'ref: refs/heads/'
    name = text[len(prefix):].strip() if text.startswith(prefix) else ''
    return True, name if name and ms._printable(name) else None


def branch_of(directory) -> tuple[bool, str | None]:
    """`(in a repository, branch)` of a checkout; the branch is None when `_head_branch` has none and with the reftable format."""
    repository, name = _head_branch(directory)
    return repository, None if name == REFTABLE_HEAD else name


def source_manifest(source) -> dict | None:
    """The manifest of the source checkout, read directly (no layers, no defaults): `{}` without the file, None when it cannot be read."""
    try:
        return read_yaml(Path(source) / MANIFEST_PATH)
    except (OSError, ValueError, yaml.YAMLError):
        return None


def source_info(source) -> dict:
    """`milestoneSource`: `{path, branch}` (not masked)."""
    return {'path': pathfmt.posix(source), 'branch': branch_of(source)[1]}


def source_branch_problem(source) -> list:
    """`[CollectionProblem('source-branch')]` when the manifest of the source has `delivery.base` and the source is on another branch, on a
    detached HEAD or its HEAD cannot be read, else []. A branch that cannot be determined (reftable) gives no warning."""
    base = delivery_info(source_manifest(source) or {}).get('base')
    if not base:
        return []
    repository, branch = _head_branch(source)
    if not repository or branch in (base, REFTABLE_HEAD):
        return []
    shown = f'on `{branch}`' if branch else 'on no branch (detached or unreadable HEAD)'
    return [mc.CollectionProblem('source-branch', MANIFEST_PATH, f'the source checkout is {shown}, not on delivery.base `{base}`')]


# --------------------------------------------------------------------------- the header of a plan

class _Unreadable(Exception):
    pass


def _header_end(chunk: bytes) -> int | None:
    """Offset of the first `## ` line outside code blocks, or None."""
    if b'```' not in chunk and b'~~~' not in chunk:
        match = _HEADING.search(chunk)
        return match.start() if match else None
    parts = chunk.splitlines(keepends=True)
    lines = [part.decode('utf-8', 'replace').rstrip('\r\n') for part in parts]
    fenced = tokens.fenced_lines(lines)
    offset = 0
    for index, (part, line) in enumerate(zip(parts, lines)):
        if index not in fenced and line.startswith('## '):
            return offset
        offset += len(part)
    return None


def header_of_text(text: str) -> str:
    """The header of a plan given as text, cut as the collector cuts a file: before the first `## ` line outside code blocks, within the
    first HEAD_BYTES (a header that does not end there is only those bytes)."""
    chunk = text[:HEAD_BYTES].encode('utf-8', 'replace')[:HEAD_BYTES]
    return chunk[:_header_end(chunk)].decode('utf-8', 'ignore')


def _run_line(text: str) -> str:
    """The value of the first `Przebieg:`/`Run:` line of the header of `text`; '' without it."""
    names = tokens.names('run')
    if not any(name in text for name in names):
        return ''
    lines = file_lines(text)
    fenced = tokens.fenced_lines(lines)
    for index, line in enumerate(lines):
        if index in fenced:
            continue
        if line.startswith('## '):
            break
        if line.startswith(names):
            name = next(name for name in names if line.startswith(name))
            return line[len(name):].strip().strip('`').strip()
    return ''


def _split_header(chunk: bytes, whole: bool) -> tuple[bytes, bytes]:
    """`(header, chunk)` as UTF-8 bytes without NUL and byte order mark; `whole`: the chunk is the complete file. A header that does not end
    within the chunk makes the plan unreadable."""
    if chunk[:2] in (b'\xff\xfe', b'\xfe\xff'):   # UTF-16 as `common.decode_text` reads it (Windows PowerShell 5)
        try:
            chunk = decode_text(chunk if whole else chunk[:len(chunk) // 2 * 2], strict=whole).encode('utf-8', 'replace')
        except UnicodeDecodeError:
            raise _Unreadable('not valid text') from None
    else:
        chunk = chunk.replace(b'\x00', b'')
        if chunk.startswith(b'\xef\xbb\xbf'):
            chunk = chunk[3:]
    end = _header_end(chunk)
    if end is None:
        if not whole:
            raise _Unreadable(f'the header does not end within {HEAD_BYTES // 1024} KiB')
        end = len(chunk)
    return chunk[:end], chunk


class _Header:
    """What the checks need from one header; copies of a plan share one object. Everything but `raw_run` comes from the text masked as a
    whole BEFORE it is cut (once, when first needed)."""
    __slots__ = ('raw_run', 'value', 'line', '_input', '_text', '_run', '_status', '_secrets')

    def __init__(self, length: int, data: bytes, secrets: list) -> None:
        """`data`: the header (its first `length` bytes) and the margin after it, all that is masked."""
        try:
            header = data[:length].decode('utf-8')
        except UnicodeDecodeError:
            raise _Unreadable('not valid UTF-8') from None
        self.raw_run = _run_line(header)   # tells the plans apart and names the run directory; NEVER output
        self.value, self.line, self._input, self._secrets = None, None, data, secrets
        self._text = self._run = self._status = None
        if 'Milestone:' in header:
            found = mc.plan_link_line(self._masked())
            if found:
                self.value, self.line = found

    def _masked(self) -> str:
        if self._text is None:
            self._text = _redact(self._input.decode('utf-8', 'replace'), self._secrets)
        return self._text

    @property
    def run(self) -> str:
        if self._run is None:
            self._run = _run_line(self._masked()) if self.raw_run else ''
        return self._run

    @property
    def status(self) -> str:
        if self._status is None:
            from .status import _status_fields   # lazy: `status` imports the milestone modules
            # only the word of the closed list is used; the text is masked already and is not masked again
            self._status = _status_fields(header_of_text(self._masked()), PLAN_STATUSES, str)[0]
        return self._status


def _read_head(path: str) -> tuple[bytes, bool]:
    """`(the first HEAD_BYTES, whether that is the whole file)` of a regular file; `_Unreadable` otherwise."""
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0) | getattr(os, 'O_BINARY', 0)
    try:
        descriptor = os.open(path, flags)
        try:
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode):
                raise _Unreadable('not a regular file')
            if info.st_size > MAX_PLAN_BYTES:
                raise _Unreadable(f'over {MAX_PLAN_BYTES // 1024} KiB')
            wanted = min(info.st_size, HEAD_BYTES)
            chunk = os.read(descriptor, HEAD_BYTES)
            while len(chunk) < wanted:
                more = os.read(descriptor, HEAD_BYTES - len(chunk))
                if not more:
                    break
                chunk += more
        finally:
            os.close(descriptor)
    except OSError as error:
        if error.errno == errno.ELOOP:
            raise _Unreadable('a link') from None
        raise _Unreadable(f'unreadable ({type(error).__name__})') from None
    return chunk, info.st_size <= HEAD_BYTES


class _Memo(dict):
    """The headers of one collection; the secrets of the environment are read once for all of them (as `redact` reads them)."""

    def __init__(self) -> None:
        super().__init__()
        self.secrets = _environment_secrets()


def _header_of(path: str, memo: _Memo) -> _Header:
    chunk, whole = _read_head(path)
    header, chunk = _split_header(chunk, whole)
    key = (len(header), chunk[:len(header) + HEAD_MARGIN])   # all a `_Header` is made of
    found = memo.get(key)
    if found is None:
        found = memo[key] = _Header(*key, memo.secrets)
    return found


def _printable_name(name: str) -> str:
    if ms._printable(name):
        return name
    return ''.join(char if ms._printable(char) else char.encode('unicode_escape').decode('ascii') for char in name)


# --------------------------------------------------------------------------- directories

@dataclass(frozen=True)
class _Directory:
    """A project directory whose plans are read: `checkout` is the top of its checkout, `name` the `worktree` of its copies (None: the
    source)."""
    path: str
    checkout: str
    name: str | None
    excluded: bool = False


class _Settings:
    """Exclusion from the status page for the worktrees of one repository (`.skillsync/no-dashboard` and `dashboard.worktrees.exclude` of
    the manifest of the main checkout). A manifest that cannot be read or has a bad `dashboard:` section excludes every worktree."""

    def __init__(self, common: str, relative: str, named: str | None = None) -> None:
        self.main, self.unlocated = _main_checkout(common, named)
        self.exclude: list = []
        self.closed = False
        if self.main is None:
            return
        for directory in dict.fromkeys((self.main, os.path.normpath(os.path.join(self.main, relative)))):
            manifest = source_manifest(directory)
            try:
                if manifest is None:
                    raise ValueError('unreadable manifest')
                _errors, warnings = dashboard_listen.validate_dashboard(manifest.get('dashboard'), 'dashboard (manifest)', narrow_only=True)
                if warnings:
                    raise ValueError('unknown key')
                self.exclude += dashboard_listen.worktree_settings(manifest)['exclude']
            except ValueError:
                self.closed = True

    def excluded(self, checkout: str, directory: str) -> bool:
        if self.main is not None and wt.normalize_key(checkout) == wt.normalize_key(self.main):
            return False   # the main checkout always has its tab
        if self.closed:
            return True
        for base in dict.fromkeys((checkout, directory)):
            try:
                if stat.S_ISREG(os.lstat(os.path.join(base, '.skillsync', 'no-dashboard')).st_mode):
                    return True
            except (FileNotFoundError, NotADirectoryError):
                pass
            except (OSError, ValueError):
                return True
        return wt.is_excluded(checkout, manifest_exclude=self.exclude, main_path=self.main)


class _Collection:
    def __init__(self, source: str) -> None:
        self.source_key = wt.normalize_key(source)
        self.directories: dict = {}   # normalized key of the project directory -> _Directory
        self.problems: list = []

    def problem(self, code, path, message, name=None, excluded=False):
        self.problems.append(mc.CollectionProblem(code, path, message, name, excluded))

    def add(self, path: str, checkout: str, settings: _Settings | None) -> None:
        path = os.path.normpath(path)
        key = wt.normalize_key(path)
        if key in self.directories:
            return
        if key == self.source_key:
            self.directories[key] = _Directory(path, checkout, None)
            return
        excluded = bool(settings and settings.excluded(checkout, path))
        self.directories[key] = _Directory(path, checkout, _printable_name(os.path.basename(os.path.realpath(checkout))), excluded)

    def repository(self, common: str, relative: str, settings: _Settings) -> None:
        """The main checkout (when there is one) and the worktrees of `<common>/worktrees/`."""
        def project(checkout):
            return os.path.join(checkout, relative) if relative else checkout

        if settings.main is not None:
            self.add(project(settings.main), settings.main, settings)
        base = os.path.join(common, 'worktrees')
        try:
            names = sorted(os.listdir(base), reverse=True)
        except FileNotFoundError:
            return
        except OSError as error:
            self.problem('file-skipped', WORKTREES_PATH, f'the list of worktrees cannot be read ({type(error).__name__})')
            return
        count = 0
        for name in names:
            entry = os.path.join(base, name)
            path = f'{WORKTREES_PATH}/{_printable_name(name)}'
            try:
                info = os.stat(entry)
            except FileNotFoundError:
                if os.path.islink(entry):
                    self.problem('file-skipped', path, 'worktree entry: a link to nothing', _printable_name(name), True)
                continue
            except OSError as error:
                self.problem('file-skipped', path, f'worktree entry cannot be read ({type(error).__name__})', _printable_name(name), True)
                continue
            if not stat.S_ISDIR(info.st_mode):
                continue
            count += 1
            if count > MAX_WORKTREES:
                self.problem('file-skipped', WORKTREES_PATH, f'over the limit of {MAX_WORKTREES} worktrees: the rest is not read')
                return
            self.entry(common, entry, name, path, project, settings)

    def entry(self, common, entry, name, path, project, settings) -> None:
        # until the directory of the entry is known its exclusion cannot be told, so it counts as excluded
        shown = _printable_name(name)
        try:
            value = _read_small(os.path.join(entry, 'gitdir'), '`gitdir` of the entry').strip()
            dot_git = _resolve(entry, value) if value else ''
        except (Undetectable, ValueError) as error:
            self.problem('file-skipped', path, f'worktree entry: {error}', shown, True)
            return
        if os.path.basename(dot_git) != '.git':
            self.problem('file-skipped', path, 'worktree entry: `gitdir` does not name a `.git` file', shown, True)
            return
        checkout = os.path.dirname(dot_git)
        shown = _printable_name(os.path.basename(checkout))
        try:
            os.lstat(checkout)
        except FileNotFoundError:
            excluded = settings.excluded(checkout, project(checkout))
            try:
                os.lstat(os.path.join(entry, 'locked'))
                locked = True
            except FileNotFoundError:
                locked = False
            except OSError:
                locked = True
            if locked:
                self.problem('file-skipped', path, 'the directory of a locked worktree is missing: its plans cannot be read', shown, excluded)
            else:
                self.problem('worktree-skipped', path, 'the directory of the worktree is missing: its plans are not read', shown, excluded)
            return
        except (OSError, ValueError) as error:
            self.problem('file-skipped', path, f'the directory of the worktree cannot be read ({type(error).__name__})', shown, True)
            return
        rejected: list = []
        try:
            verified = wt._accept_worktree(common, entry, name, rejected.append)
        except (OSError, ValueError) as error:
            verified = None
            rejected.append(f'({type(error).__name__})')
        if verified is None:
            reason = rejected[0].rsplit('(', 1)[-1].rstrip(')') if rejected else 'unknown'
            self.problem('file-skipped', path, f'the worktree cannot be verified: {reason}', shown,
                         settings.excluded(checkout, project(checkout)))
            return
        self.add(project(verified), verified, settings)

    # ----------------------------------------------------------------------- plans

    def plans(self, directory: _Directory, memo: _Memo, found: dict) -> None:
        """Appends `(directory, header)` of every plan of the directory to `found[(relative path, run as written)]`."""
        def skipped(path, reason):
            self.problem('file-skipped', path, f'file skipped: {reason}', directory.name, directory.excluded)

        relative = os.path.relpath(directory.path, directory.checkout)
        parts = ([] if relative == '.' else list(Path(relative).parts)) + list(PLANS_PARTS)
        if ms._link_in_path(Path(directory.checkout), parts):
            skipped(PLANS_DIR, 'the path goes through a link')
            return
        folder = os.path.join(directory.path, *PLANS_PARTS)
        try:
            with os.scandir(folder) as scan:
                entries = {item.name: 'a link' if item.is_symlink() else
                           'a directory, not a file' if item.is_dir(follow_symlinks=False) else None
                           for item in scan if item.name.endswith('.md') and item.name.lower() != 'readme.md'}
        except FileNotFoundError:
            return
        except OSError as error:
            skipped(PLANS_DIR, f'the folder is unreadable ({type(error).__name__})')
            return
        names = sorted(entries, reverse=True)
        if len(names) > MAX_PLANS:
            skipped(PLANS_DIR, f'over the limit of {MAX_PLANS} plans: the oldest names are not read')
            del names[MAX_PLANS:]
        prefix = folder + os.sep
        for name in names:
            path = f'{PLANS_DIR}/{name}'
            if not ms._printable(name):
                skipped(f'{PLANS_DIR}/{_printable_name(name)}', 'the name has control characters or is not valid UTF-8')
                continue
            if entries[name]:
                skipped(path, entries[name])
                continue
            try:
                header = _header_of(prefix + name, memo)
            except _Unreadable as reason:
                skipped(path, str(reason))
                continue
            found.setdefault((path, header.raw_run), []).append((directory, header))


def _has_run_dir(directory: _Directory, run: str, shown: str, collection: _Collection) -> bool:
    """Whether the directory has `.skillsync/runs/<run>/`; a problem names the run as `shown` (masked)."""
    current = directory.path
    for part in ('.skillsync', 'runs', run):
        current = os.path.join(current, part)
        try:
            if not stat.S_ISDIR(os.lstat(current).st_mode):
                return False
        except (FileNotFoundError, NotADirectoryError):
            return False
        except (OSError, ValueError) as error:
            collection.problem('file-skipped', f'.skillsync/runs/{shown}', f'the run directory cannot be read ({type(error).__name__})',
                               directory.name, directory.excluded)
            return False
    return True


def _links(collection: _Collection) -> list:
    """`PlanLink` of every copy of the plans that name a package in at least one copy."""
    memo = _Memo()
    found: dict = {}
    for directory in collection.directories.values():
        collection.plans(directory, memo, found)
    links, runs = [], {}
    for (path, run), copies in found.items():
        if all(header.value is None for _directory, header in copies):
            continue
        valid = bool(plan_closure.RUN_ID.fullmatch(run))   # the value comes from a file: only a valid id becomes a path
        for directory, header in copies:
            has_run_dir = False
            if valid:
                key = (directory.path, run)
                if key not in runs:
                    runs[key] = _has_run_dir(directory, run, header.run, collection)
                has_run_dir = runs[key]
            links.append(mc.PlanLink(path, header.value, header.status, header.line, header.run or None, directory.name, has_run_dir,
                                     directory.excluded))
    return links


def collect_plans(source, session) -> tuple[list, list]:
    """`(links, problems)` of the plans of the source checkout, the session directory, every linked worktree of both repositories and their
    main checkouts."""
    source, session = os.path.realpath(os.fspath(source)), os.path.realpath(os.fspath(session))
    collection = _Collection(source)
    collection.add(source, source, None)
    places = []   # (directory, location) of the source and the session whose repository may be read
    for directory in dict.fromkeys((source, session)):
        try:
            location = locate(directory)
            if location is None:
                continue
            if directory == source:
                # a source that is itself a worktree or a separate directory keeps its own checkout for the link check
                collection.directories[collection.source_key] = _Directory(source, location.top, None)
            if location.linked:
                _verify_back_link(location)   # an unverified worktree does not lend the repository its `commondir` names
        except Undetectable as reason:
            collection.problem('file-skipped', '.git', f'the git data cannot be read: {reason}; its worktrees are not read')
            continue
        places.append((directory, location))
    named = {wt.normalize_key(location.common_dir): location.top for _directory, location in places if not location.linked}
    repositories: dict = {}   # (common key, relative) -> _Settings
    unlocated: set = set()
    session_place = (session, None)   # (checkout, settings)
    for directory, location in places:
        common = wt.normalize_key(location.common_dir)
        key = (common, location.relative)
        if key not in repositories:
            settings = repositories[key] = _Settings(location.common_dir, location.relative, named.get(common))
            if settings.unlocated and common not in unlocated:
                unlocated.add(common)
                collection.problem('file-skipped', '.git', 'the main checkout of the repository cannot be located: its plans are not read')
            collection.repository(location.common_dir, location.relative, settings)
        if directory == session:
            session_place = (location.top, repositories[key])
    collection.add(session, *session_place)   # read even beyond the limit or with a broken entry
    return _links(collection), collection.problems


def read_plans(directory) -> list:
    """The links of the plans of one directory, as the source (a project whose function is off: no other directory is read)."""
    directory = os.path.realpath(os.fspath(directory))
    collection = _Collection(directory)
    collection.add(directory, directory, None)
    return _links(collection)


def own_plan(session, relative: str) -> tuple[str, str | None] | None:
    """The identity `(relative path, run)` of the plan `relative` in the directory `session` (`--plan`); None when that directory has no
    such readable file."""
    parts = [part for part in relative.replace('\\', '/').split('/') if part not in ('', '.')]
    root = Path(os.path.realpath(os.fspath(session)))
    if not parts or ms._link_in_path(root, parts):
        return None
    try:
        header = _header_of(os.path.join(root, *parts), _Memo())
    except _Unreadable:
        return None
    return '/'.join(parts), header.run or None


def milestone_files(directory) -> str | None:
    """The path of the files of the directory itself that enable the function (`docs/milestones` with a `M<n>-*.md` file, else the release
    plan with a release heading), or of what cannot be read there; None without such files. Used only when the source cannot be detected:
    nothing of these files is shown."""
    root = Path(directory)
    try:
        if any(ms._ENABLING.fullmatch(name) for name in os.listdir(root / ms.MILESTONE_DIR)):
            return ms.MILESTONE_DIR
    except (FileNotFoundError, NotADirectoryError):
        pass
    except OSError:
        return ms.MILESTONE_DIR
    try:
        if ms.parse_releases(ms._decode(ms.read_project_file(root, ms.RELEASES_PATH))).releases:
            return ms.RELEASES_PATH
    except FileNotFoundError:
        return None
    except ms.SkipFile:
        return ms.RELEASES_PATH
    return None
