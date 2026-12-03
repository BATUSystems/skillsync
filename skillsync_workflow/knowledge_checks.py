"""Knowledge checks of `doctor` (CORE-2500-KNOWPRUNE): record sizes and budget exceptions, files missing from the index,
`paths` of the frontmatter different from the index, retired and superseded lessons, dead globs of the index `paths`.

Narrow entry `check_knowledge`: no import of `quality`, `cli` or the dashboard. Everything is read only and advisory: only
`warning` findings (one `info` when the glob check could not be done), never an exception for a missing or unreadable file.
Messages name record files, positions of exceptions and dead globs of an index, never the content of a record or another
configured value. Git is only read (`rev-parse`, `ls-files`, `check-ignore`). A glob is never an option or a pathspec of git
(paths for `check-ignore` go through stdin), but its constant segments that name existing directories or a repository next
to the base are part of the directory given to `git -C`.
"""
import os
from pathlib import Path, PurePosixPath, PureWindowsPath

import yaml

from . import knowledge_budget
from .common import matches
from .filestate import run_git

LISTED_ITEMS = 5
BOOTSTRAP_OWNER = 'workflow.knowledge.domain'
_PATH_ERRORS = (OSError, ValueError, RuntimeError)   # RuntimeError: a symlink loop in `resolve` (Python < 3.13)
GLOBS_OWNER = 'workflow.knowledge'
SHOWN_GLOB = 120
_WILDCARDS = frozenset('*?[')
_GITLINK = b'160000 '   # mode of a submodule in `ls-files --stage`
_READ_ONLY = ('--no-optional-locks', '-c', 'core.fsmonitor=false')   # `core.fsmonitor` of a repository may name a program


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


def _is_dir(path):
    try:
        return Path(path).is_dir()
    except _PATH_ERRORS:
        return False


def _plain(name):
    """True when a glob segment may name one directory entry: no wildcard, no `\\` (a UNC path on Windows), not `.` or `..`."""
    return name not in ('', '.', '..') and not _WILDCARDS & set(name) and '\\' not in name and '\0' not in name


def _constant(segments):
    """The constant beginning of a glob: the segments before the first wildcard."""
    parts = []
    for segment in segments:
        if _WILDCARDS & set(segment):
            break
        parts.append(segment)
    return parts


def _has_git(directory):
    """True when `directory` is the top of a repository (has `.git`); None when that cannot be seen (no permission)."""
    try:
        os.stat(Path(directory) / '.git')
    except PermissionError:
        return None
    except _PATH_ERRORS:
        return False
    return True


class _Git:
    """Read-only questions to git, each asked once. `run_git` drops the `GIT_*` variables naming another repository and has a
    time limit; no hook runs for these commands."""

    def __init__(self):
        self._tops = {}
        self._tracked = {}
        self._listings = {}

    def top(self, directory):
        """`(state, top)`: 'repo' with the top of the repository that contains `directory`, 'none' outside git, 'unknown'
        when git cannot tell (no git, a broken or foreign repository, no permission, time limit)."""
        if directory not in self._tops:
            done = run_git(directory, [*_READ_ONLY, 'rev-parse', '--show-toplevel'])
            found = ('unknown', None)
            if done is not None:
                code, out, err = done
                if code == 0:
                    found = ('repo', Path(out.rstrip(b'\r\n').decode('utf-8', 'surrogateescape')))
                elif 'not a git repository' in err.lower() and _has_git(directory) is False:
                    found = ('none', None)
            self._tops[directory] = found
        return self._tops[directory]

    def tracked(self, directory):
        """`(files, gitlinks)` of `git ls-files` below `directory`, relative to it; None when git does not answer.
        A gitlink (submodule) is among the files too, but git does not list what is inside it."""
        if directory not in self._tracked:
            done = run_git(directory, [*_READ_ONLY, 'ls-files', '--stage', '-z'])
            found = None
            if done is not None and done[0] == 0:
                entries = [(meta, name.decode('utf-8', 'surrogateescape'))
                           for meta, _tab, name in (item.partition(b'\t') for item in done[1].split(b'\0')) if name]
                found = ([name for _meta, name in entries],
                         [name for meta, name in entries if meta.startswith(_GITLINK)])
            self._tracked[directory] = found
        return self._tracked[directory]

    def listing(self, directory):
        """`(files, gitlinks, tops, failed)`, names relative to `directory`: of its repository, or outside git of the
        repositories that are its direct subdirectories (prefixed with their names). `tops`: the listed repositories.
        `failed`: the directories that could not be listed (also `directory` when there is no repository to ask)."""
        if directory not in self._listings:
            self._listings[directory] = self._listing(directory)
        return self._listings[directory]

    def _listing(self, directory):
        state, top = self.top(directory)
        if state == 'repo':
            found = self.tracked(directory)
            return ([], [], [], [directory]) if found is None else (*found, [top], [])
        if state == 'unknown':
            return [], [], [], [directory]
        try:
            children = sorted(Path(directory).iterdir())
        except _PATH_ERRORS:
            return [], [], [], [directory]
        files, gitlinks, tops, failed, repositories = [], [], [], [], 0
        for child in children:
            has_git = _has_git(child) if _is_dir(child) else False
            if has_git is False:
                continue
            repositories += 1
            state, top = self.top(child) if has_git else ('unknown', None)
            found = self.tracked(child) if state == 'repo' else None
            if found is None:
                failed.append(child)
                continue
            files.extend(f'{child.name}/{name}' for name in found[0])
            gitlinks.extend(f'{child.name}/{name}' for name in found[1])
            tops.append(top)
        return files, gitlinks, tops, failed if repositories else [directory]

    def ignored(self, directory, parts, is_directory):
        """True when git ignores `parts` (below `directory`) or one of their parents; None when git does not answer.
        One path per call through stdin: a path git refuses (beyond a symbolic link) then decides only for itself."""
        for count in range(1, len(parts) + 1):
            path = './' + '/'.join(parts[:count])   # `./`: never read as pathspec magic
            # a pattern `name/` matches a directory that does not exist only when asked with the slash
            for asked in (path, path + '/') if count < len(parts) or is_directory else (path,):
                try:
                    data = asked.encode('utf-8', 'surrogateescape') + b'\0'
                except UnicodeError:
                    return False
                done = run_git(directory, [*_READ_ONLY, 'check-ignore', '-z', '--stdin'], data=data)
                if done is None:
                    return None
                if done[0] == 0:
                    return True
        return False


class _Globs:
    """Dead globs of one project. A glob is judged in the coordinates of its record: `base` (None = the project)."""

    def __init__(self, project, coordinates):
        self.project = project
        self.coordinates = coordinates
        self.git = _Git()
        self._files = {}
        self._siblings = {}
        self._verdicts = {}

    def files(self, base):
        """`(files, gitlinks, tops, failed)` of the coordinates of `base`: its repositories and the project files as `route`
        names them."""
        if base not in self._files:
            files, gitlinks, tops, failed = self.git.listing(self.project)
            if base is not None:
                below_files, below_gitlinks, below_tops, below_failed = self.git.listing(base)
                files = [*below_files, *self.coordinates(self.project, base, files)]
                gitlinks = [*below_gitlinks, *self.coordinates(self.project, base, gitlinks)]
                tops, failed = [*tops, *below_tops], [*failed, *below_failed]
            self._files[base] = (list(dict.fromkeys(files)), set(gitlinks), {_identity(top) for top in tops},
                                 list(dict.fromkeys(failed)))
        return self._files[base]

    def sibling(self, root, name):
        """The repository `name` lying next to `root`; None when there is none, False when that cannot be seen."""
        if not _plain(name):
            return None
        path = root.parent / name
        has_git = _has_git(path)
        if has_git is None:
            return False
        if not has_git or _identity(path) == _identity(root):
            return None
        return path

    def sibling_files(self, path):
        """`(files, gitlinks)` of the repository next to the base, prefixed with its name; None when git does not answer."""
        if path not in self._siblings:
            found = self.git.tracked(path) if self.git.top(path)[0] == 'repo' else None
            self._siblings[path] = None if found is None else tuple([f'{path.name}/{name}' for name in names] for names in found)
        return self._siblings[path]

    def _ignored(self, root, sibling, segments):
        """`(answer, directory asked)`: whether git ignores the constant beginning of the glob; answer None when git does
        not answer."""
        parts = _constant(segments)
        is_directory = len(parts) < len(segments)
        if parts and parts[-1] == '':   # `name/`
            parts, is_directory = parts[:-1], True
        if not parts or not all(_plain(part) for part in parts):
            return False, root
        first, inside = parts[0], self.git.top(root)[0] == 'repo'
        if _is_dir(root / first):
            directory, rest = (root, parts) if inside else (root / first, parts[1:])
        elif first == self.project.name and not self.project.is_relative_to(root):
            directory, rest = self.project, parts[1:]
        elif sibling:
            directory, rest = sibling, parts[1:]
        else:
            directory, rest = root, parts
        if not rest or self.git.top(directory)[0] != 'repo':
            return False, directory
        return self.git.ignored(directory, rest, is_directory), directory

    def _deepest_directory(self, root, segments):
        """The deepest existing directory below `root` named by the constant segments; None when the first names none."""
        found, path = None, root
        for segment in segments:
            if not _plain(segment) or not _is_dir(path / segment):
                break
            path = found = path / segment
        return found

    def judge(self, base, glob):
        """`(verdict, failed directories)`. Verdicts: 'alive', 'dead', 'skipped' (ignored beginning), 'hidden' (the files it
        names are in no listed repository: always unresolved), 'unresolved' (its repository may be missing; the caller
        decides whether that applies) or 'unknown' (git could not tell; only then with the directories)."""
        key = base, glob
        if key not in self._verdicts:
            self._verdicts[key] = self._judge(base, glob)
        return self._verdicts[key]

    def _judge(self, base, glob):
        root = base if base is not None else self.project
        files, gitlinks, tops, failed = self.files(base)
        if any(matches(name, [glob]) for name in files):
            return 'alive', []
        segments = glob.split('/')
        sibling = self.sibling(root, segments[0])
        if sibling:
            beside = self.sibling_files(sibling)
            if beside is None:
                return 'unknown', [sibling]
            if any(matches(name, [glob]) for name in beside[0]):
                return 'alive', []
            gitlinks = gitlinks | set(beside[1])
        parts = _constant(segments)
        if any('/'.join(parts[:count]) in gitlinks for count in range(1, len(parts) + 1)):
            return 'hidden', []
        if sibling is False:
            failed = [*failed, root.parent / segments[0]]
        if failed:
            return 'unknown', failed
        ignored, asked = self._ignored(root, sibling, segments)
        if ignored is None:
            return 'unknown', [asked]
        if ignored:
            return 'skipped', []
        directory = self._deepest_directory(root, segments)
        if directory is not None and self.git.top(root)[0] == 'none':
            state, top = self.git.top(directory)
            if state == 'unknown':
                return 'unknown', [directory]
            if state == 'none' or _identity(top) not in tops:
                return 'hidden', []
        exists = _plain(segments[0]) and _is_dir(root / segments[0])
        return ('dead' if sibling or exists else 'unresolved'), []

    def outside_project_repository(self, directory):
        """True when the knowledge directory is not in the repository of the project (or the project is in none)."""
        state, top = self.git.top(self.project)
        own_state, own_top = self.git.top(directory)
        return state != 'repo' or own_state != 'repo' or _identity(top) != _identity(own_top)


def _shown_glob(glob):
    """A glob in a message: one line of printable text of a limited length."""
    text = ''.join(char if char.isprintable() else '?' for char in _printable(glob))
    return text if len(text) <= SHOWN_GLOB else text[:SHOWN_GLOB] + '...'


def _shown_directory(project, directory):
    """A directory in a message: relative to the project root with `/`, one line, also for a name that is not UTF-8."""
    try:
        text = Path(os.path.relpath(directory, project)).as_posix()
    except ValueError:   # another Windows drive
        text = Path(directory).as_posix()
    return _shown_glob(text)


def _dead_globs(project, owners, records, listed, coordinates):
    """`(dead, unresolved, unknown, failed)`: the first two as `(directory, path, entry)`, `unknown` the number of globs not
    checked, `failed` the directories because of which they were not."""
    globs = _Globs(project, coordinates)
    dead, unresolved, unknown, failed, seen = [], [], 0, {}, set()
    for kind, record, base in records:
        directory = _owner(owners, kind, record)
        if directory is None:
            continue
        path = directory.logical_path(record['path'])
        for glob in record.get('paths', []):
            if (path, glob) in seen:
                continue
            seen.add((path, glob))
            verdict, culprits = globs.judge(base, glob)
            failed.update(dict.fromkeys(culprits))
            if verdict == 'unresolved' and not (kind in listed or globs.outside_project_repository(directory.real)):
                verdict = 'dead'
            elif verdict == 'hidden':
                verdict = 'unresolved'
            if verdict == 'unknown':
                unknown += 1
            elif verdict in ('dead', 'unresolved'):
                entry = {'path': directory.shown(path), 'glob': _printable(glob)}
                (dead if verdict == 'dead' else unresolved).append((directory, path, entry))
    return dead, unresolved, unknown, sorted({_shown_directory(project, item) for item in failed})


def check_knowledge(root, directories, records, budgets, problems=(), glob_records=(), listed=(), coordinates=None):
    """Knowledge checks of one project; returns `(findings, knowledge)`.

    `directories`: `(kind, directory)` of every configured knowledge directory, `kind` `domain` or `lessons`.
    `records`: `(kind, record)` of the indexed project records (no layer lessons), each with an absolute `path` and `index`.
    `budgets`, `problems`: the result of `knowledge_budget.read_budgets`.
    `glob_records`: `(kind, record, base)` of the same records for the glob check, `base` the coordinate base of their `paths`
    (None = the project); `listed`: the kinds set with the list form; `coordinates(project, base, files)`: as in `route`.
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

    dead, unresolved, unknown, failed = _dead_globs(project, owners, glob_records, listed, coordinates)
    findings += _per_directory(dead, '{count} glob(s) in `paths` of index.yaml matching no file: {items}; fix or remove them',
                               lambda directory, path, entry: f"{directory.short(path)}: {_shown_glob(entry['glob'])}")
    if unknown:
        findings.append(('info', GLOBS_OWNER, f'Dead glob check skipped for {unknown} glob(s) of the knowledge indexes: git cannot '
                         f'list the files of {_listing(failed)} (git missing, no repository, or git failed or did not answer '
                         'in time)'))

    knowledge = {'oversized': oversized_entries}
    for key, found in (('unlisted', unlisted), ('frontmatter_paths', differing), ('retired', retired),
                       ('dead_globs', dead), ('unresolved_globs', unresolved)):
        knowledge[key] = [entry for _directory, _path, entry in found]
    return findings, knowledge
