"""Małe helpery systemu plików i strumieni bez zależności od reszty pakietu (bezpieczne do importu z każdego modułu)."""
from __future__ import annotations

import os
import shutil
import stat
import sys
import time
import unicodedata
from pathlib import Path


def isabs(path) -> bool:
    """`os.path.isabs` with the meaning of Python <= 3.12 on Windows: a path rooted with `/` or `\\` but without a drive
    (`/a/b`, `\\a`) is absolute. Python 3.13 stopped taking it for absolute (`ntpath.isabs('/x')` is False), which silently
    changed every check that relied on it; a rooted path is still a path to the root of the current drive. POSIX: no change."""
    text = os.fspath(path)
    if os.path.isabs(text):
        return True
    return os.name == 'nt' and text[:1] in ('/', '\\')


def _is_dir(path) -> bool:
    try:
        return Path(path).is_dir()
    except OSError:   # Windows: `stat` of a directory that another process is creating at this moment may answer "access denied"
        return False


def ensure_dir(path, mode: int = 0o777, parents: bool = True, attempts: int = 6, delay: float = 0.02) -> Path:
    """`Path.mkdir(parents, exist_ok=True)` that survives a RACE for a directory shared by parallel steps (`test-run`, `checkpoint`, locks).

    POSIX answers the loser of the race with `FileExistsError`, which `exist_ok` swallows. Windows may answer `PermissionError` (WinError 5) while the
    winner is still creating the directory, and the `is_dir()` that `pathlib` asks next can fail the same way. Here an error is final only when
    the path is not a directory after a short wait: `PermissionError` is retried (`attempts` times, growing `delay`), any other error (a file in
    the way, a read-only parent that stays so) is raised at once."""
    path = Path(path)
    for number in range(1, attempts + 1):
        try:
            path.mkdir(mode=mode, parents=parents, exist_ok=True)
            return path
        except OSError as error:
            if _is_dir(path):
                return path
            if not isinstance(error, PermissionError) or number == attempts:
                raise
            time.sleep(delay * number)
    return path


def ensure_utf8_streams() -> None:
    """Przełącza stdout i stderr na UTF-8, gdy mają inne kodowanie (stdout `errors='replace'`, stderr `backslashreplace`).

    Windows z przekierowanym wyjściem (rura, zadanie bez konsoli, CI) daje strumień w cp1252, a komunikaty po polsku
    (np. `\\u0144`) kończą się `UnicodeEncodeError`. Strumień już UTF-8, bez `reconfigure` albo niedostępny zostaje bez zmian.
    """
    for stream, errors in ((sys.stdout, 'replace'), (sys.stderr, 'backslashreplace')):
        reconfigure = getattr(stream, 'reconfigure', None)
        if reconfigure is None:
            continue
        encoding = (getattr(stream, 'encoding', None) or '').lower().replace('-', '').replace('_', '')
        if encoding == 'utf8':
            continue
        try:
            reconfigure(encoding='utf-8', errors=errors)
        except (OSError, ValueError):
            pass


# Operacje `rmtree`, których nie naprawi zmiana uprawnień: wynik jest ten sam co bez helpera (błąd wraca albo jest połknięty).
_NOT_FIXABLE = (os.path.islink, os.lstat, os.open, os.scandir, os.listdir)


def _inside(path, root) -> bool:
    try:
        return root is not None and os.path.commonpath([os.path.abspath(path), os.path.abspath(root)]) == os.path.abspath(root)
    except ValueError:  # inne dyski (Windows)
        return False


def _retry_after_chmod(func, path, exc, ignore_errors: bool = False, root=None) -> None:
    """Callback `rmtree` (podpis `onerror` i `onexc`): zdejmuje ochronę zapisu i ponawia operację, która zawiodła.

    Windows odmawia usunięcia pliku z atrybutem tylko do odczytu (obiekty `.git`), a POSIX usunięcia wpisu z katalogu bez prawa
    zapisu. Poprawiamy tylko po `PermissionError`, nie idziemy za symlinkiem (jego cel zostaje nietknięty) i zmieniamy
    uprawnienia wyłącznie wewnątrz usuwanego drzewa `root` (katalog nadrzędny korzenia zostaje). Gdy ponowienie zawiedzie,
    błąd wraca (albo jest połknięty przy `ignore_errors`).
    """
    try:
        if func in _NOT_FIXABLE or not isinstance(exc, PermissionError):
            raise exc
        targets = []
        if os.path.lexists(path) and not os.path.islink(path) and (root is None or _inside(path, root)):
            targets.append(path)
        parent = os.path.dirname(path)
        if parent and root is not None and os.path.abspath(path) != os.path.abspath(root) and _inside(parent, root):
            targets.append(parent)
        for target in targets or [None]:
            if target is not None:
                try:
                    mode = os.stat(target).st_mode
                    os.chmod(target, mode | stat.S_IWRITE | (stat.S_IEXEC if stat.S_ISDIR(mode) else 0))
                except OSError:
                    pass
            try:
                func(path)
                return
            except OSError:
                continue
        func(path)
    except OSError:
        if not ignore_errors:
            raise


def rmtree_force(path, ignore_errors: bool = False) -> None:
    """`shutil.rmtree`, który usuwa też pliki i katalogi tylko do odczytu (klon git na Windows).

    `ignore_errors=True` zachowuje dawny kontrakt (brak wyjątków, także dla nieistniejącej ścieżki), ale najpierw próbuje
    wymusić usunięcie; bez niego błąd, którego nie da się obejść, jest zgłaszany jak w `shutil.rmtree`.
    """
    root = Path(path)

    def handler(func, failed, exc):
        _retry_after_chmod(func, failed, exc, ignore_errors, root)

    if sys.version_info >= (3, 12):
        shutil.rmtree(root, onexc=handler)
    else:
        shutil.rmtree(root, onerror=lambda func, failed, info: handler(func, failed, info[1]))


# --------------------------------------------------------------------------- path matching and links (moved from `layers`, CORE-2900-M2-LAYEREDGE)
# The leak guard (`security`) and the generator share them; `layers` keeps its old names as assignments of these objects.

def _darwin_key(text):
    """macOS (APFS/HFS+): case-insensitive and NFC/NFD-insensitive names."""
    return unicodedata.normalize('NFD', unicodedata.normalize('NFD', text).casefold())


def path_case_key(text, system=None):
    """A local path string for comparison, case-insensitive on Windows and macOS.

    One mapping: Windows = `normcase` (lower case) with `/` separators; macOS = Unicode NFD,
    `casefold`, NFD again (`normcase` keeps the case there; separators unchanged); Linux and
    others = unchanged (a `\\` stays part of a name). `system=None` = the host (`sys.platform`;
    the case step on Windows goes through `os.path.normcase`); an explicit `system`
    (`layer_rules`, `current_system()`) gives the result for that system without the host.
    Shared by `layer_rules` matching, `_path_key` (isolation keys), the D73 link ban in
    `leakguard_inputs` and the leakguard local-path comparisons (`remote_match`, `select_target`)."""
    if system is None:
        text = os.path.normcase(text)
        if sys.platform == 'win32':
            return text.replace('\\', '/')
        return _darwin_key(text) if sys.platform == 'darwin' else text
    if system == 'Windows':
        return text.replace('\\', '/').lower()
    return _darwin_key(text) if system == 'Darwin' else text


_REPARSE_POINT = 0x400  # FILE_ATTRIBUTE_REPARSE_POINT


def is_link(path):
    """True for a symlink, a junction or another reparse point (D73: not allowed in layers).

    POSIX: `os.lstat` + `S_ISLNK`; Windows also `st_file_attributes & FILE_ATTRIBUTE_REPARSE_POINT`
    and `os.path.isjunction` (Python 3.12+; absent on 3.11, where the attribute covers it)."""
    try:
        info = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & _REPARSE_POINT:
        return True
    isjunction = getattr(os.path, 'isjunction', None)
    return bool(isjunction and isjunction(path))


def clean_path(path, root):
    """True when no entry between `root` (exclusive) and `path` (inclusive) is a link."""
    path, root = Path(path), Path(root)
    try:
        parts = path.relative_to(root).parts
    except ValueError:
        return False
    current = root
    for part in parts:
        current = current / part
        if is_link(current):
            return False
    return True
