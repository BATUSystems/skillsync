"""Plan directories of other repositories for the Kokpit (`dashboard.plans`, CORE-2120-KOKPIT-PLANY K3): the safe, read-only reader.

Which repositories count is decided by `dashboard_listen.plans_decision` (the manifest of the MAIN checkout AND the allowlist of the machine config). This module
only reads `<repository>/docs/plans/*.md` of the accepted ones and never leaves them:

- every directory from the allowed root down to `docs/plans` is checked with `lstat` (a symlink or a Windows junction / mount point is a refusal: `dashboard_worktrees.plain_dir`),
  the leaf of the root included;
- every file is opened by `doc_open.open_doc` (no link on the way, the swap of a file or a directory for a link between the check and the open is refused);
- a refused, vanished or oversized file is skipped (counted in `skipped`), never an exception and never a reason to read anything else;
- limits: `MAX_SOURCES`, `MAX_FILES` per source, `MAX_FILE_BYTES` per file, `MAX_TOTAL_BYTES` in all.

The result carries only a source id (a hash of the path) and the path relative to the repository (`docs/plans/<name>.md`); an absolute path never leaves this module."""
from __future__ import annotations

import hashlib
import os
import stat

from . import dashboard_listen, dashboard_worktrees, doc_open

MAX_SOURCES = dashboard_listen.MAX_PLAN_ENTRIES
MAX_FILES = dashboard_worktrees.MAX_FILES_PER_DIR
MAX_FILE_BYTES = dashboard_worktrees.MAX_FILE_BYTES
MAX_TOTAL_BYTES = 8 * 1024 * 1024
PLANS_DIR = ('docs', 'plans')
SUFFIX = '.md'


class Source:
    """One accepted repository. `id` is public; `path` and `root` (absolute) never leave the process."""
    __slots__ = ('id', 'path', 'root')

    def __init__(self, path, root):
        self.path, self.root = path, root
        self.id = 'p' + hashlib.sha256(os.path.normcase(path).encode('utf-8', 'surrogatepass')).hexdigest()[:10]

    def __repr__(self):
        return f'Source({self.id})'


def plan_sources(manifest, machine=None):
    """`(sources, problems)`: the accepted repositories of `dashboard.plans` (see `dashboard_listen.plans_decision`; `manifest` must be the main checkout's)."""
    entries, problems = dashboard_listen.plans_decision(manifest, machine)
    sources = [Source(path, root) for path, root in entries[:MAX_SOURCES]]
    return sources, list(problems)


def _chain(source, tail=()):
    """The directory of `source` plus `tail` when the root and every directory below it down to there is a plain directory (no link, no junction), else None."""
    current = source.root
    if not dashboard_worktrees.plain_dir(current):
        return None
    below = os.path.relpath(source.path, source.root)
    for name in ([] if below == os.curdir else below.split(os.sep)) + list(tail):
        current = os.path.join(current, name)
        if not dashboard_worktrees.plain_dir(current):
            return None
    return current


def _plain_file(info):
    return stat.S_ISREG(info.st_mode) and getattr(info, 'st_reparse_tag', 0) not in (dashboard_worktrees._LINK_TAGS or (None,))


def list_names(source):
    """`(names, truncated)`: the `*.md` files (plain, no links) of `docs/plans` of the source, sorted, at most `MAX_FILES`; `([], False)` when the directory is not usable."""
    plans = _chain(source, PLANS_DIR)
    if plans is None:
        return [], False
    names, truncated = [], False
    try:
        with os.scandir(plans) as entries:
            for entry in entries:
                if not entry.name.endswith(SUFFIX) or entry.is_symlink():
                    continue
                try:
                    if not _plain_file(entry.stat(follow_symlinks=False)):
                        continue
                except OSError:
                    continue
                if len(names) >= MAX_FILES * 2:   # a directory of thousands of files: stop collecting
                    truncated = True
                    break
                names.append(entry.name)
    except OSError:
        return [], False
    names.sort()
    if len(names) > MAX_FILES:
        names, truncated = names[:MAX_FILES], True
    return names, truncated


def read_document(source, rel):
    """`{source, path, text, sha, mtime, size}` of `rel` (exactly `docs/plans/<name>.md`) of the source; `OSError` for everything refused (a link, a missing or
    oversized file, another path). Never follows a link; `path` is relative, `sha` is the git blob sha of the whole file."""
    parts = tuple(rel.replace('\\', '/').split('/')) if isinstance(rel, str) else ()
    if len(parts) != 3 or parts[:2] != PLANS_DIR or not parts[2].endswith(SUFFIX) or parts[2] in ('.', '..') or '\0' in parts[2]:
        raise OSError('not a plan path of a plan source')
    base = _chain(source, PLANS_DIR)
    if base is None:
        raise OSError('the plan directory is not a plain directory')
    with doc_open.open_doc(source.path, os.path.join(source.path, *parts)) as doc:
        data = doc.read(MAX_FILE_BYTES + 1)
        if len(data) > MAX_FILE_BYTES:
            raise OSError('the file is too large')
        text = data.decode('utf-8')   # UnicodeDecodeError is a ValueError: the caller skips the file
        return {'source': source.id, 'path': '/'.join(parts), 'text': text, 'sha': doc.sha(), 'mtime': doc.info.st_mtime, 'size': len(data)}


def read_plans(sources):
    """`{files, truncated, skipped}` of all sources: `files` rows of `read_document`, `skipped` the count of files that were refused, vanished, oversized or over the
    total limit, `truncated` true when a limit cut the list. Reading only; never raises for a file."""
    files, skipped, truncated, total = [], 0, len(sources) > MAX_SOURCES, 0
    for source in list(sources)[:MAX_SOURCES]:
        names, cut = list_names(source)
        truncated = truncated or cut
        for name in names:
            try:
                row = read_document(source, '/'.join(PLANS_DIR + (name,)))
            except (OSError, ValueError):
                skipped += 1
                continue
            if total + row['size'] > MAX_TOTAL_BYTES:
                skipped, truncated = skipped + 1, True
                continue
            total += row['size']
            files.append(row)
    return {'files': files, 'truncated': truncated, 'skipped': skipped}
