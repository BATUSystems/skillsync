"""Tracked Claude roles `link` did not create (K18, K9d), read without the `cli` module (so `quality` can use it without an import cycle).
`doctor` warns about their language and never advises `git rm --cached` for them.

`link` leaves a role `.claude/agents/<role>.md` alone when it is a regular file the generator did not create (`place` with `owned=False`: no entry
in `.github/.skillsync-state.json`, no link). In copy mode an entry alone is not enough: it stays when a hand written file replaces the copy (a
`git pull` overwrites an ignored file silently), so the file counts as created by `link` only while it still has the recorded content. Such a role,
tracked in the shared repository, is what a team wrote by hand or committed from an earlier `link`; a fresh clone has no state, so its roles look
foreign too (W11). The language of its text is whatever the author committed: `link` does not
change it, whatever the machine or the manifest key says.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from . import filestate

STATE_FILE = Path('.github') / '.skillsync-state.json'   # the same file as `cli.STATE_FILE`
ROLE_KEY = 'claude-agent'


def _state(root):
    """The copy state of the project (`{}` when absent or unreadable)."""
    try:
        data = json.loads((Path(root) / STATE_FILE).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _content_hash(path):
    """`cli.tree_hash` of a single file (CRLF/LF-insensitive for text); None when it cannot be read."""
    try:
        data = Path(path).read_bytes()
    except OSError:
        return None
    if b'\0' not in data[:8000]:
        data = data.replace(b'\r\n', b'\n')
    return hashlib.sha256(data).hexdigest()


def _created_by_link(state, role, path) -> bool:
    """True when the file `path` is still the copy of the role the state records: its content equals the legacy hash or the per-file `base`.
    A changed copy or an unknown base (`base: null`) is not proof, so such a file is never advised to be untracked."""
    key = f'{ROLE_KEY}:{role}.md'
    recorded = state.get(key)
    if not isinstance(recorded, str):
        files = state.get('files')
        entry = files.get(key) if isinstance(files, dict) else None
        recorded = entry.get('base') if isinstance(entry, dict) else None
    return isinstance(recorded, str) and recorded == _content_hash(path)


def foreign_tracked_roles(root, roles) -> list[str]:
    """Paths (posix, relative to `root`) of the tracked roles `.claude/agents/<role>.md` that `link` did not create: a regular file (not a link) that
    git tracks and that is not the copy the state records. One `git ls-files` call; [] outside git or when git cannot tell."""
    root = Path(root)
    found = []
    rels = {}
    for role in roles:
        rel = f'.claude/agents/{role}.md'
        path = root / rel
        if path.is_file() and not path.is_symlink():
            rels[role] = rel
    if not rels:
        return found
    state = _state(root)
    tracked = filestate.ProjectFileState(root)
    tracked.prepare(list(rels.values()))
    for role, rel in rels.items():
        if tracked.state(rel) == filestate.TRACKED and not _created_by_link(state, role, root / rel):
            found.append(rel)
    return found
