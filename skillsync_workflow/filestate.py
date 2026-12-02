"""State of a generated file in git (Z4, Q3 A, L2 A): "to git" or "local".

A file the generator writes into a shared repository takes its language from the manifest key `language`; a file only one person sees takes
the language of the machine. Which of the two a file is, is decided here, once per project and before the first write:
- tracked (`git ls-files`), untracked and not ignored, or a state that git could not tell (an error, "dubious ownership", a time limit) mean
  TO GIT: the safe side is the manifest;
- ignored (`git check-ignore`) or a project outside git mean LOCAL.

One `git ls-files -z` and one `git check-ignore --stdin -z` per project (a second call only for a path nobody asked about in `prepare`).
The `.gitignore` entries the command is about to write count as already written (`planned`: `(directory of the .gitignore, entry)`), so the
first `link` on a fresh clone gives the same state as the second one, and so does `link --dry-run` (W9). This module imports nothing from `cli`.
"""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

TRACKED, UNTRACKED, IGNORED, OUTSIDE, UNKNOWN = 'tracked', 'untracked', 'ignored', 'outside', 'unknown'
TO_GIT = frozenset({TRACKED, UNTRACKED, UNKNOWN})
LOCAL = frozenset({IGNORED, OUTSIDE})
GIT_TIMEOUT = 15
PATHSPEC_CHUNK = 400


def run_git(project_dir, args, data=None, timeout=GIT_TIMEOUT):
    """`(returncode, stdout bytes, stderr text)`; None for a git that cannot be run or does not answer in time."""
    try:
        done = subprocess.run(['git', '-C', str(project_dir), *args], input=data, capture_output=True, timeout=timeout,
                              env={**os.environ, 'LC_ALL': 'C'})
    except (OSError, subprocess.SubprocessError):
        return None
    return done.returncode, done.stdout, done.stderr.decode('utf-8', 'replace')


def _entry_regex(entry):
    """Regex of a .gitignore line made of a name, `*`, `?` and an optional leading or trailing `/` (what the generator writes)."""
    parts = []
    for char in entry:
        parts.append('[^/]*' if char == '*' else '[^/]' if char == '?' else re.escape(char))
    return ''.join(parts)


def entry_matches(directory, entry, rel):
    """True when the line `entry` of the `.gitignore` in `directory` (posix, relative to the project, '' = the project) ignores `rel`.
    Only the shapes the generator writes: `name`, `*.ext`, `dir/name`, `dir/` (a directory and what is below it); no negation."""
    entry = entry.strip()
    if not entry or entry.startswith(('#', '!')):
        return False
    base = directory.strip('/')
    if base:
        if not rel.startswith(base + '/'):
            return False
        rel = rel[len(base) + 1:]
    only_dir = entry.endswith('/')
    entry = entry.rstrip('/')
    anchored = entry.startswith('/') or '/' in entry
    pattern = _entry_regex(entry.lstrip('/'))
    parts = rel.split('/')
    if anchored:
        candidates = ['/'.join(parts[:count]) for count in range(1, len(parts) + 1)]
    else:
        candidates = parts[:]
    last = len(parts)
    for index, candidate in enumerate(candidates, 1):
        if re.fullmatch(pattern, candidate) and (not only_dir or index < last):
            return True
    return False


class ProjectFileState:
    """The states of the generated files of one project. `planned` = `(directory, entry)` pairs the command is about to write to `.gitignore`
    files; `prepare(rels)` asks git once for all of them, `state(rel)` answers (a path nobody prepared costs one more `check-ignore`)."""

    def __init__(self, project_dir, planned=(), run=run_git):
        self.project_dir = Path(project_dir)
        self.planned = [(directory, entry) for directory, entry in planned]
        self._run = run
        self._states = {}

    def planned_ignored(self, rel):
        return any(entry_matches(directory, entry, rel) for directory, entry in self.planned)

    def prepare(self, rels):
        rels = [rel for rel in dict.fromkeys(rels) if rel not in self._states]
        if not rels:
            return
        tracked = set()
        for start in range(0, len(rels), PATHSPEC_CHUNK):   # one call up to PATHSPEC_CHUNK paths (a long command line is a problem on Windows)
            listed = self._run(self.project_dir, ['ls-files', '-z', '--', *[f':(literal){rel}' for rel in rels[start:start + PATHSPEC_CHUNK]]])
            if listed is None:
                self._states.update({rel: UNKNOWN for rel in rels})
                return
            code, out, err = listed
            if code != 0:
                # Only a plain "not a git repository" means outside git; any other error is "cannot tell" (the manifest decides).
                state = OUTSIDE if 'not a git repository' in err.lower() else UNKNOWN
                self._states.update({rel: state for rel in rels})
                return
            tracked.update(item.decode('utf-8', 'surrogateescape') for item in out.split(b'\0') if item)
        for path in list(tracked):   # a directory (a skill) is tracked when a file below it is
            parts = path.split('/')
            tracked.update('/'.join(parts[:count]) for count in range(1, len(parts)))
        pending = []
        for rel in rels:
            if rel in tracked:
                self._states[rel] = TRACKED
            elif self.planned_ignored(rel):
                self._states[rel] = IGNORED
            else:
                pending.append(rel)
        if not pending:
            return
        checked = self._run(self.project_dir, ['check-ignore', '--stdin', '-z'],
                            data=b''.join(rel.encode('utf-8', 'surrogateescape') + b'\0' for rel in pending))
        if checked is None or checked[0] not in (0, 1):
            self._states.update({rel: UNKNOWN for rel in pending})
            return
        ignored = {item.decode('utf-8', 'surrogateescape') for item in checked[1].split(b'\0') if item}
        self._states.update({rel: IGNORED if rel in ignored else UNTRACKED for rel in pending})

    def state(self, rel):
        if rel not in self._states:
            self.prepare([rel])
        return self._states[rel]

    def to_git(self, rel):
        return self.state(rel) in TO_GIT
