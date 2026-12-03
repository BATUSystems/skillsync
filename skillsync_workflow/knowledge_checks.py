"""Knowledge checks of `doctor` (CORE-2500-KNOWPRUNE): record sizes and budget exceptions, files missing from the index,
`paths` of the frontmatter different from the index, retired and superseded lessons.

Narrow entry `check_knowledge`: no import of `quality`, `cli` or the dashboard. Everything is read only and advisory: only
`warning` findings, never an exception for a missing or unreadable file. Messages name record files and positions of
exceptions, never the content of a record or a configured value.
"""
import os
from pathlib import Path, PurePosixPath, PureWindowsPath

import yaml

from . import knowledge_budget

LISTED_ITEMS = 5
BOOTSTRAP_OWNER = 'workflow.knowledge.domain'
_PATH_ERRORS = (OSError, ValueError, RuntimeError)   # RuntimeError: a symlink loop in `resolve` (Python < 3.13)


def _resolved(path):
    try:
        return Path(path).resolve()
    except _PATH_ERRORS:
        return None


def _identity(path):
    """Identity of a file on disk, so a different letter case on macOS or Windows is still the same file."""
    try:
        status = os.stat(path)
    except _PATH_ERRORS:
        return None
    return status.st_dev, status.st_ino


def _is_file(path):
    try:
        return Path(path).is_file()
    except _PATH_ERRORS:
        return False


def _printable(text):
    """A file name that is not UTF-8 (surrogates from `os.walk`) must not break the printing of the report."""
    return text.encode('utf-8', 'backslashreplace').decode('utf-8')


def _inside(target, directory):
    """Containment of a resolved path. Besides the text, the identity of the ancestors on disk counts: on a file system that
    ignores the letter case (macOS) another case of a directory name is the same directory."""
    if target.is_relative_to(directory):
        return True
    identity = _identity(directory)
    return identity is not None and any(_identity(path) == identity for path in (target, *target.parents))


def _relative_setting(value):
    """True for a non-empty relative path written with `/`."""
    return (isinstance(value, str) and bool(value) and '\\' not in value and not PurePosixPath(value).is_absolute()
            and not PureWindowsPath(value).drive)


class _Directory:
    def __init__(self, project, kind, directory):
        self.kind = kind
        self.logical = Path(directory)
        self.real = _resolved(directory) or self.logical
        self.project = project

    def logical_path(self, path):
        """Record path under the directory as the settings name it (a symlinked `docs` keeps its logical place)."""
        path = Path(path)
        return self.logical / path.relative_to(self.real) if path.is_relative_to(self.real) else path

    def shown(self, path):
        """Path of the report: relative to the project root with `/` (the form of `exceptions[].path`)."""
        try:
            return _printable(Path(os.path.relpath(path, self.project)).as_posix())
        except ValueError:   # another Windows drive
            return _printable(Path(path).as_posix())

    def short(self, path):
        """Name used in a message: relative to the knowledge directory."""
        path = Path(path)
        return _printable(path.relative_to(self.logical).as_posix() if path.is_relative_to(self.logical) else path.name)


def _listing(items):
    more = len(items) - LISTED_ITEMS
    return ', '.join(items[:LISTED_ITEMS]) + (f' (+{more} more)' if more > 0 else '')


def _owner(directories, kind, record):
    parent = Path(record['index']).parent
    of_kind = [directory for directory in directories if directory.kind == kind]
    return next((directory for directory in of_kind if directory.real == parent),
                next((directory for directory in of_kind if parent.is_relative_to(directory.real)), None))


def _exception_target(project, directories, setting):
    """Resolved file of `exceptions[].path`, or None when it does not lead into a configured knowledge directory."""
    if not _relative_setting(setting):
        return None
    target = _resolved(project / setting)
    if target is None or not any(_inside(target, directory.real) for directory in directories):
        return None
    return target


def _exceptions(project, directories, records, budgets):
    """`(limits, problems)`: the own limit per record file identity and the positions of the faulty exceptions by problem."""
    sizes = {}
    for _kind, record, _directory in records:
        sizes[_identity(record['path'])] = knowledge_budget.record_bytes(record['path'])
    sizes.pop(None, None)
    limits = {}
    problems = {'without a reason': [], 'pointing outside the knowledge directories': [],
                'not pointing to an indexed record': [], 'no longer needed (the record fits the record limit)': []}
    for number, item in enumerate(budgets['exceptions'], 1):
        position = f"#{item.get('position', number)}"
        if not item['reason'].strip():
            problems['without a reason'].append(position)
        target = _exception_target(project, directories, item['path'])
        if target is None:
            problems['pointing outside the knowledge directories'].append(position)
            continue
        identity = _identity(target)
        if identity not in sizes:
            problems['not pointing to an indexed record'].append(position)
            continue
        limits[identity] = item['bytes']
        size = sizes[identity]
        if size is not None and size <= min(budgets['record_bytes'] or item['bytes'], item['bytes']):
            problems['no longer needed (the record fits the record limit)'].append(position)
    return limits, problems


def _oversized(records, limits, record_limit):
    """Records over their limit; a `record_bytes` of 0 disables the general limit."""
    found, seen = [], set()
    for _kind, record, directory in records:
        identity = _identity(record['path'])
        limit = limits.get(identity, record_limit or None)
        size = knowledge_budget.record_bytes(record['path'])
        if identity in seen or limit is None or size is None or size <= limit:
            continue
        seen.add(identity)
        path = directory.logical_path(record['path'])
        found.append((directory, path, {'path': directory.shown(path), 'scope': 'record', 'bytes': size, 'limit': limit}))
    return found


def _moved_stub(directories, directory, path):
    """A stub left after a move: frontmatter `moved_to` names another existing file in a knowledge directory or in a
    `docs/archive/`, relative to the directory with `docs/` or to the directory of the stub."""
    value = (_frontmatter(path) or {}).get('moved_to')
    if not _relative_setting(value):
        return False
    boundaries = [item.real for item in directories]
    boundaries += [_resolved(item.logical.parent.parent / 'docs' / 'archive') for item in directories]
    for start in (directory.logical.parent.parent, path.parent):
        target = _resolved(start / value)
        if (target is not None and any(boundary is not None and _inside(target, boundary) for boundary in boundaries)
                and _is_file(target) and _identity(target) != _identity(path)):
            return True
    return False


def _unlisted(directories, records):
    listed = {_identity(record['path']) for _kind, record, _directory in records}
    found = []
    for directory in directories:
        names = []
        for base, _folders, files in os.walk(directory.logical):
            names.extend(Path(base) / name for name in files
                         if name.lower().endswith('.md') and name.lower() != 'readme.md')
        for path in sorted(names, key=lambda item: item.as_posix()):
            identity = _identity(path)
            if identity is not None and identity not in listed and _is_file(path) \
                    and not _moved_stub(directories, directory, path):
                found.append((directory, path, {'path': directory.shown(path)}))
    return found


def _frontmatter(path):
    """Frontmatter mapping of a record; None when absent, unreadable or invalid (`doctor` reports those on its own)."""
    try:
        content = Path(path).read_text(encoding='utf-8')
        if not content.startswith('---\n'):
            return None
        metadata = yaml.safe_load(content.split('---', 2)[1])
    except (OSError, ValueError, TypeError, IndexError, RecursionError, yaml.YAMLError):
        return None
    return metadata if isinstance(metadata, dict) else None


def _same_paths(declared, indexed):
    return (isinstance(declared, list) and all(isinstance(item, str) for item in declared)
            and sorted(declared) == sorted(indexed))


def _frontmatter_paths(records):
    found, seen = [], set()
    for _kind, record, directory in records:
        metadata = _frontmatter(record['path'])
        if metadata is None or 'paths' not in metadata or record['path'] in seen:
            continue
        if 'paths' in record and _same_paths(metadata['paths'], record['paths']):
            continue
        seen.add(record['path'])
        path = directory.logical_path(record['path'])
        found.append((directory, path, {'path': directory.shown(path)}))
    return found


def _superseding_exists(directory, value):
    """`superseded_by` written like `path` of the same index, or as `docs/archive/...` relative to the directory with `docs/`."""
    if not _relative_setting(value):
        return False
    base = directory.logical.parent.parent
    for start, boundary in ((directory.logical, directory.real), (base, _resolved(base / 'docs' / 'archive'))):
        target = _resolved(start / value)
        if target is not None and boundary is not None and _inside(target, boundary) and _is_file(target):
            return True
    return False


def _retired(records):
    found = []
    for kind, record, directory in records:
        retired = record.get('retired') is True
        successor = record.get('superseded_by')
        if kind != 'lessons' or not (retired or successor is not None):
            continue
        path = directory.logical_path(record['path'])
        found.append((directory, path, {'path': directory.shown(path), 'retired': retired, 'superseded': successor is not None,
                                        'missing_target': successor is not None and not _superseding_exists(directory, successor)}))
    return found


def _per_directory(found, message, item=lambda directory, path, entry: directory.short(path)):
    """One warning per knowledge directory with the count and at most `LISTED_ITEMS` items."""
    groups = {}
    for directory, path, entry in found:
        groups.setdefault(directory.logical, []).append(item(directory, path, entry))
    return [('warning', _printable(str(logical)), message.format(count=len(items), items=_listing(items)))
            for logical, items in groups.items()]


def check_knowledge(root, directories, records, budgets, problems=()):
    """Knowledge checks of one project; returns `(findings, knowledge)`.

    `directories`: `(kind, directory)` of every configured knowledge directory, `kind` `domain` or `lessons`.
    `records`: `(kind, record)` of the indexed project records (no layer lessons), each with an absolute `path` and `index`.
    `budgets`, `problems`: the result of `knowledge_budget.read_budgets`.
    `findings`: `(level, path, reason)`; `knowledge`: the full lists of the report, each item with a `path` relative to `root`."""
    project = _resolved(root) or Path(root)
    owners = [_Directory(project, kind, directory) for kind, directory in directories]
    routed = [(kind, record, owner) for kind, record in records
              for owner in [_owner(owners, kind, record)] if owner is not None]
    findings = [('warning', knowledge_budget.BUDGETS_KEY, problem) for problem in problems]

    limits, faulty = _exceptions(project, owners, routed, budgets)
    findings += [('warning', knowledge_budget.BUDGETS_KEY,
                  f'{len(positions)} knowledge budget exception(s) {problem}: {_listing(positions)}')
                 for problem, positions in faulty.items() if positions]

    oversized = _oversized(routed, limits, budgets['record_bytes'])
    findings += _per_directory(
        oversized, '{count} record(s) over the size budget: {items}; split into current state and docs/archive/, '
        'or add an exception with a reason to ' + knowledge_budget.BUDGETS_KEY,
        lambda directory, path, entry: f"{directory.short(path)} ({entry['bytes']} > {entry['limit']} bytes)")
    oversized_entries = [entry for _directory, _path, entry in oversized]
    bootstrap = [Path(record['path']) for kind, record, _directory in routed
                 if kind == 'domain' and record.get('load') == 'bootstrap']
    total = sum(knowledge_budget.record_bytes(path) or 0 for path in bootstrap)
    limit = budgets['bootstrap_bytes']
    if limit and total > limit:
        shared = sorted({_printable(path.parent.as_posix()) for path in bootstrap})
        findings.append(('warning', BOOTSTRAP_OWNER, f'Bootstrap domain records total {total} bytes (over {limit}): '
                         + ', '.join(shared) + '; shorten the glossaries or drop a directory from the list'))
        oversized_entries.append({'path': BOOTSTRAP_OWNER, 'scope': 'bootstrap', 'bytes': total, 'limit': limit})

    unlisted = _unlisted(owners, routed)
    findings += _per_directory(unlisted, '{count} .md file(s) without an entry in index.yaml: {items}; '
                                         'add an entry or move the file to docs/archive/')
    differing = _frontmatter_paths(routed)
    findings += _per_directory(differing, '{count} record(s) with frontmatter `paths` different from index.yaml: {items}; '
                                          'the index is the source, remove or align `paths` in the frontmatter')
    retired = _retired(routed)
    findings += _per_directory(retired, '{count} lesson(s) marked `retired` or `superseded_by` are still routed: {items}; '
                                        'move the file to docs/archive/lessons/ and remove its index entry')
    findings += _per_directory([item for item in retired if item[2]['missing_target']],
                               '{count} lesson(s) with `superseded_by` pointing to a missing file: {items}')

    knowledge = {'oversized': oversized_entries}
    for key, found in (('unlisted', unlisted), ('frontmatter_paths', differing), ('retired', retired)):
        knowledge[key] = [entry for _directory, _path, entry in found]
    return findings, knowledge
