"""Format and parser of the milestone files (`docs/milestones/M<n>-<slug>.md`) and of the release plan (`docs/releases.md`).

The content of these files is untrusted data: it is only read, never executed, nothing is read outside the project, links are skipped
and every secret is masked (`common.redact`) in the WHOLE text before any part of it is cut into lines or cells. The parser reports what
is wrong in ONE file (codes `file-skipped`, `bad-header`, `unknown-status`, `id-mismatch`, `bad-table`, `bad-ticket`, `bad-source`,
`duplicate-entry`, `bad-release-entry`, `duplicate-release`). Everything that needs several files or the FRD content (graph, readiness,
references between ids, releases of the packages, conditions of `done`, the sha of the FRD) is not decided here.

A broken value is never replaced by a harmless one without a finding: a reader that decides about readiness must treat every finding of a
milestone as "not ready", and a broken cell is left empty (`None`, `[]`) beside the finding.

The names of headers, sections, columns and values (Polish and English) come from `protocol_tokens.MILESTONE_TOKENS`.
"""
from __future__ import annotations

import datetime
import os
import re
import stat
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from . import protocol_tokens as tokens
from .common import file_lines, redact

MILESTONE_DIR = 'docs/milestones'
RELEASES_PATH = 'docs/releases.md'
MAX_FILES = 200
MAX_FILE_BYTES = 512 * 1024
# The total limit of `skillsync status`, `dashboard show` and the status page; the `milestone` commands pass no total limit.
STATUS_TOTAL_BYTES = 4 * 1024 * 1024
ORDER_HEAD_BYTES = 8 * 1024   # the status that decides the order of reading comes from the beginning of the file
# Every list after commas (`Depends on:`, `Releases:`, the `Depends on` cell of a package, the `Package` cell of the trace) has at most this
# many items, counted before the repetitions are removed and with the broken ones; the items after it are not read (`bad-header` for a header
# line, `bad-table` for a cell, one finding per line).
MAX_LIST_ITEMS = 50
# The tables `Packages` and `Owner gates` have at most this many rows (every line of the table after its separator, also a broken one).
MAX_TABLE_ROWS = 200

STATUSES = ('draft', 'planned', 'in_progress', 'done', 'abandoned')
CLOSED_STATUSES = ('done', 'abandoned')
RELEASE_STATUSES = ('planned', 'released', 'cancelled')
TICKET_PROVIDERS = ('github', 'jira', 'azure')
RECEIVED_WORD = 'done'   # no alias
BEFORE_CLOSURE = 'closure'   # `Gate.before` of a gate before the closing of the milestone


# --------------------------------------------------------------------------- data

@dataclass(frozen=True)
class Finding:
    code: str
    path: str                  # relative to the project, with `/`
    line: int | None
    message: str
    severity: str = 'error'

    def as_dict(self) -> dict:
        return {'code': self.code, 'severity': self.severity, 'path': self.path, 'line': self.line, 'message': self.message}


@dataclass
class Received:
    sha: str
    date: str


@dataclass
class Dropped:
    date: str
    decision: str              # `D<k>`


@dataclass
class Package:
    id: str
    line: int
    title: str = ''
    release: str | None = None          # as written; the default of a single listed release is not applied here
    depends_on: list = field(default_factory=list)
    file_area: str = ''
    risk: str = ''
    spec_plan: str = ''
    received: Received | None = None
    dropped: Dropped | None = None


@dataclass
class Requirement:
    id: str
    line: int
    packages: list = field(default_factory=list)
    out_of_scope: str | None = None     # decision `D<k>` of "out of scope"
    criterion: str = ''
    evidence: str = ''                  # '' when empty or a dash
    notes: str = ''


@dataclass
class Gate:
    id: str
    line: int
    title: str = ''
    before: str | None = None           # `P<k>`, BEFORE_CLOSURE or None (broken: there is a finding)
    result: str | None = None           # `D<k>` or None (open)


@dataclass
class Decision:
    id: str
    line: int
    when: str = ''
    question: str = ''
    choice: str = ''
    source: str = ''


@dataclass
class Opinion:
    date: str
    text: str
    line: int


@dataclass
class Section:
    line: int                  # line of the `## ` heading
    text: str                  # body without blank lines at both ends


@dataclass
class Source:
    kind: str                  # 'frd' or 'brief'
    line: int
    path: str | None = None    # relative path of the FRD with `/`; only a path that passed `source_path_problem`
    sha: str | None = None


@dataclass
class Ticket:
    key: str                   # the value as written, e.g. `jira:DEMO-1`
    provider: str
    params: dict               # the parameters of `tracker_http.invoke(provider, 'read', params)`
    line: int


@dataclass
class Closure:
    decision: str
    date: str
    line: int


@dataclass
class Milestone:
    path: str
    number: int | None
    parsed: bool = True        # False: the file was skipped (finding `file-skipped`), every other field is empty
    title: str = ''
    status: str | None = None  # one of STATUSES or None
    status_line: int | None = None
    depends_on: list = field(default_factory=list)
    depends_line: int | None = None
    releases: list = field(default_factory=list)
    releases_line: int | None = None
    closure: Closure | None = None
    source: Source | None = None
    ticket: Ticket | None = None
    estimate: str | None = None
    packages: list = field(default_factory=list)
    requirements: list = field(default_factory=list)
    gates: list = field(default_factory=list)
    decisions: list = field(default_factory=list)
    opinions: list = field(default_factory=list)
    sections: dict = field(default_factory=dict)   # key of MILESTONE_SECTIONS -> Section
    findings: list = field(default_factory=list)

    @property
    def id(self) -> str | None:
        return None if self.number is None else f'M{self.number}'


@dataclass
class Release:
    version: str
    line: int
    status: str | None = None
    date: str | None = None
    description: str = ''
    end: int | None = None     # the last line of its section (the line before the next `#`/`##` heading, or the last line of the file)


@dataclass
class ReleasePlan:
    path: str = RELEASES_PATH
    exists: bool = False       # something stands at the path (also a link or a skipped file)
    parsed: bool = False
    releases: list = field(default_factory=list)   # in the order of the file = order of the releases
    findings: list = field(default_factory=list)


@dataclass
class MilestoneProject:
    milestones: list = field(default_factory=list)   # by number, skipped files included (`parsed` False)
    release_plan: ReleasePlan = field(default_factory=ReleasePlan)
    findings: list = field(default_factory=list)     # of all files and directories
    enabled: bool = False                            # a `M<n>-*.md` file or a release heading exists


# --------------------------------------------------------------------------- safe reading

class SkipFile(Exception):
    """A file of the project that is not read; the message is the reason."""


_LINK_TAGS = tuple(getattr(stat, name) for name in ('IO_REPARSE_TAG_SYMLINK', 'IO_REPARSE_TAG_MOUNT_POINT') if hasattr(stat, name))


def _is_link(info) -> bool:
    """A symlink, or on Windows a junction (not a symlink for `lstat` before Python 3.12)."""
    if stat.S_ISLNK(info.st_mode):
        return True
    tag = getattr(info, 'st_reparse_tag', 0)
    return bool(tag) and tag in _LINK_TAGS


def _link_in_path(root: Path, parts) -> bool:
    """Whether a component of `root/parts...` is a link; the search ends at the first missing component."""
    current = root
    for part in parts:
        current = current / part
        try:
            info = os.lstat(current)
        except (OSError, ValueError):
            return False
        if _is_link(info):
            return True
    return False


def source_path_problem(root, relative: str) -> str | None:
    """Why `relative` (a path written in a file) may not be read: absolute, leaving the project or going through a link; None when allowed.
    A missing file is allowed. Nothing is opened. `root` None: only the shape of the path is checked."""
    if not relative:
        return 'empty path'
    if '\0' in relative:
        return 'the path has a NUL character'
    text = relative.replace('\\', '/')
    parts = [part for part in text.split('/') if part not in ('', '.')]
    # a drive in ANY component: on Windows joining `C:` after a directory leaves that directory
    if text.startswith(('/', '~')) or any(re.match(r'[A-Za-z]:', part) for part in parts):
        return 'the path must be relative to the project'
    if not parts:
        return 'the path does not name a file'
    # Windows drops trailing dots and spaces of a component, so `.. ` would act like `..` there
    if any(part == '..' or (part.startswith('..') and not part.rstrip(' .')) for part in parts):
        return 'the path leaves the project'
    if root is not None and _link_in_path(Path(root), parts):
        return 'the path goes through a link'
    return None


def read_project_file(root, relative: str, limit: int = MAX_FILE_BYTES) -> bytes:
    """Raw bytes of a regular file inside the project; SkipFile for a bad path, a link, another kind of file, more than `limit` bytes or an
    unreadable file; FileNotFoundError when it is missing. The one reader of this module (also for the FRD named in `Source:`)."""
    problem = source_path_problem(root, relative)
    if problem:
        raise SkipFile(problem)
    path = Path(root).joinpath(*[part for part in relative.replace('\\', '/').split('/') if part not in ('', '.')])
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            raise SkipFile('not a regular file')
        # O_NOFOLLOW and O_NONBLOCK: a file swapped for a link or a pipe after the check is neither followed nor waited for
        flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0) | getattr(os, 'O_BINARY', 0)
        descriptor = os.open(path, flags)
        with os.fdopen(descriptor, 'rb') as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                raise SkipFile('not a regular file')
            data = handle.read(limit + 1)
    except FileNotFoundError:
        raise
    except OSError as error:
        raise SkipFile(f'unreadable ({type(error).__name__})') from None
    if len(data) > limit:
        raise SkipFile(f'over {limit // 1024} KiB')
    return data


def _decode(data: bytes) -> str:
    try:
        # NUL is dropped as in `common.decode_text`: a secret split by it must not be glued together after the masking
        return data.decode('utf-8-sig').replace('\x00', '')
    except UnicodeDecodeError:
        raise SkipFile('not valid UTF-8') from None


_HEADER_TOKENS = ('status', 'depends', 'releases', 'closure', 'source', 'ticket', 'estimate', 'date')


def _marker(line: str) -> str | None:
    """What the parser takes a line for: a table row, a heading, a code fence or a header line; None for other text."""
    stripped = line.lstrip()
    if stripped.startswith(('|', '```', '~~~')):
        return stripped[0]
    if line.startswith('#'):
        return line[:len(line) - len(line.lstrip('#'))]
    return next((name for key in _HEADER_TOKENS for name in tokens.milestone_names(key) if line.startswith(name)), None)


def _masking_damage(before: list[str], after: list[str]) -> bool:
    """Whether the masking changed the number of lines or what a line is taken for (a key at the end of a line masks the first word of the next)."""
    return len(before) != len(after) or any(old != new and _marker(old) != _marker(new) for old, new in zip(before, after))


class _Text:
    """Masked lines of one file with the lines of code blocks, and whether the masking kept the structure."""

    def __init__(self, text: str) -> None:
        text = text.replace('\x00', '')   # a secret split by NUL must not be glued together after the masking
        composed = text
        if not unicodedata.is_normalized('NFC', text):   # editors of macOS may write decomposed letters
            # masked in both forms: a secret may be known composed or decomposed, and it must be composed BEFORE the last masking
            composed = unicodedata.normalize('NFC', redact(text))
            text = unicodedata.normalize('NFC', text)
        masked = redact(composed)   # the whole text, before anything cuts it
        self.lines = file_lines(masked)
        self.damaged = masked != text and _masking_damage(file_lines(text), self.lines)
        self.fenced = tokens.fenced_lines(self.lines)
        start = tokens.unclosed_fence_start(self.lines)
        self.unclosed_fence_line = None if start is None else start + 1


# --------------------------------------------------------------------------- values

_DASHES = ('', '-', '–', '—')
_NUMBER = r'[1-9][0-9]{0,8}'
_PACKAGE_ID = re.compile('P' + _NUMBER)
_GATE_ID = re.compile('B' + _NUMBER)
_DECISION_ID = re.compile('D' + _NUMBER)
_MILESTONE_ID = re.compile('M' + _NUMBER)
_VERSION = re.compile(r'v?[0-9][^\s,|]{0,63}')
_DATE = r'[0-9]{4}-[0-9]{2}-[0-9]{2}(?:[T ][0-9]{2}:[0-9]{2}(?::[0-9]{2})?(?:[ ]?(?:Z|[+-][0-9]{2}(?::?[0-9]{2})?))?)?'
_TIME = re.compile(r'[T ]([0-9]{2}):([0-9]{2})(?::([0-9]{2}))?(?:[ ]?(?:Z|[+-]([0-9]{2})(?::?([0-9]{2}))?))?')
_SHA = r'[0-9a-fA-F]{40}'


def _words(key: str) -> str:
    """Case-insensitive alternative of both languages of a value token."""
    return tokens.ci(tokens.alternation(*tokens.milestone_bare(key)))


_RECEIVED = re.compile(tokens.ci(RECEIVED_WORD) + r'\s+(' + _SHA + r')\s+(' + _DATE + ')')
_DROPPED = re.compile(_words('dropped') + r'\s+(' + _DATE + r')\s*\(\s*(D' + _NUMBER + r')\s*\)')
_OUT_OF_SCOPE = re.compile(_words('out_of_scope') + r'\s*\(\s*(D' + _NUMBER + r')\s*\)')
_CLOSING = re.compile(_words('closing'))
_CLOSURE_VALUE = re.compile('(D' + _NUMBER + r')\s+(' + _DATE + ')')
_OPINION_START = re.compile(r'(?:[-*+][ \t]+|#{3,6}[ \t]+)?(?:\*\*)?(' + _DATE + r')(?![0-9])')


def _bare(value: str) -> str:
    """A cell or header value without surrounding backticks and emphasis marks."""
    return value.strip().strip('`*_ ').strip()


def _is_empty(value: str) -> bool:
    return _bare(value) in _DASHES


def _real_date(value: str) -> bool:
    """Whether a text of the shape `_DATE` names a real day and, when it has them, a real time and offset."""
    try:
        datetime.date.fromisoformat(value[:10])
    except ValueError:
        return False
    time = _TIME.fullmatch(value[10:])
    return time is None or all(part is None or int(part) <= top for part, top in zip(time.groups(), (23, 59, 59, 23, 59)))


def _frd_source(value: str) -> tuple[str, str] | None:
    """`(path, sha)` of `FRD <path> @ <sha40>`. String operations only: a pattern with several runs of spaces is not linear."""
    if not (value.startswith('FRD') and value[3:4].isspace()):
        return None
    head, at, tail = value[3:].rpartition('@')
    path, sha = head.strip().strip('`').strip(), tail.strip().strip('`')
    return (path, sha.lower()) if at and path and re.fullmatch(_SHA, sha) else None


def _unique(values: list) -> list:
    """The values without repetitions, first occurrence first (linear: lists in cells and header lines may be long)."""
    return list(dict.fromkeys(values))


def bare(value: str) -> str:
    """A value without surrounding backticks and emphasis marks, as the header lines and cells are read (also for `Milestone:` of a plan)."""
    return _bare(value)


def _items(value: str, overflow) -> list[str]:
    """At most MAX_LIST_ITEMS items of a list after commas; `overflow()` is called once when there are more (the rest is not split)."""
    parts = _bare(value).split(',', MAX_LIST_ITEMS)
    if len(parts) > MAX_LIST_ITEMS:
        overflow()
        parts = parts[:MAX_LIST_ITEMS]
    return [_bare(item) for item in parts]


def _too_many(report, code: str, number, what: str):
    return lambda: report(code, number, f'{what} has more than {MAX_LIST_ITEMS} items; the items after the {MAX_LIST_ITEMS}th are not read')


_UNPRINTABLE = ('Cc', 'Cf', 'Cs', 'Zl', 'Zp')   # controls, format characters, surrogates, line and paragraph separators


def _printable(text: str) -> bool:
    return not any(unicodedata.category(char) in _UNPRINTABLE for char in text)


def _azure_segment(text: str) -> bool:
    return 0 < len(text) <= 200 and text == text.strip() and text != '.' and '..' not in text and _printable(text)


def parse_ticket(value: str) -> tuple[str, dict] | None:
    """`(provider, params)` of a `Ticket:` value of one of the three shapes, or None. The parameters are those of `tracker_http.invoke`.
    An Azure organisation or project may hold any printable character but `/`; a driver may still refuse such a name when it reads."""
    provider, colon, rest = value.partition(':')
    if not colon:
        return None
    if provider == 'jira':
        if re.fullmatch(r'[A-Z][A-Z0-9_]{0,49}-' + _NUMBER, rest):
            return provider, {'id': rest}
    elif provider == 'github':
        match = re.fullmatch(r'([A-Za-z0-9][A-Za-z0-9-]{0,38})/([A-Za-z0-9][A-Za-z0-9_.-]{0,99})#(' + _NUMBER + ')', rest)
        if match and '..' not in match.group(2):
            return provider, {'repo': f'{match.group(1)}/{match.group(2)}', 'id': match.group(3)}
    elif provider == 'azure':
        parts = rest.split('/')
        if len(parts) == 3 and _azure_segment(parts[0]) and _azure_segment(parts[1]) and re.fullmatch(_NUMBER, parts[2]):
            return provider, {'organization': parts[0], 'project': parts[1], 'id': parts[2]}
    return None


# --------------------------------------------------------------------------- tables

_CELL_SPLIT = re.compile(r'(?<!\\)\|')
_SEPARATOR_CELL = re.compile(r':?-+:?')
_INLINE_CODE = re.compile(r'`[^`]*`')


def _cells(line: str) -> list[str]:
    body = line.strip()[1:]
    if body.endswith('|') and not body.endswith('\\|'):
        body = body[:-1]
    return [cell.strip().replace('\\|', '|') for cell in _CELL_SPLIT.split(body)]


def _read_table(text: _Text, start: int, end: int, columns: tuple[str, ...], report, max_rows: int | None = None) -> list[tuple[int, dict]]:
    """Rows `(line number, {column key: cell})` of the one table of the lines `start..end`. Everything that could be a lost row is `bad-table`.
    `max_rows`: rows (every line of the table after the separator) after it are not read, with one `bad-table`."""
    state, header, rows, counted = 'before', None, [], 0
    for index in range(start, end):
        number, line = index + 1, text.lines[index]
        stripped = line.strip()
        if index in text.fenced:
            if state != 'before':
                state = 'after'
            continue
        if state == 'before':
            if stripped.startswith('|'):
                state = 'separator'
                header = _header_keys(_cells(line), columns)
                if header is None:
                    report('bad-table', number, 'the columns of the table must be exactly: ' + ', '.join(
                        tokens.milestone_names(key)[0] for key in columns))
                width = len(_cells(line))
            elif '|' in _INLINE_CODE.sub('', stripped):
                report('bad-table', number, 'a table row must start with `|`')
        elif state == 'separator':
            cells = _cells(line) if stripped.startswith('|') else []
            if len(cells) == width and all(_SEPARATOR_CELL.fullmatch(cell) for cell in cells):
                state = 'rows'
            else:
                report('bad-table', number, 'the header of the table has no separator row with the same number of cells')
                state = 'after'
        elif state == 'rows':
            if not stripped.startswith('|'):
                state = 'after'
                if stripped:
                    report('bad-table', number, 'a line right after the table is not a table row')
                continue
            counted += 1
            if max_rows is not None and counted > max_rows:
                if counted == max_rows + 1:
                    report('bad-table', number, f'the table has more than {max_rows} rows; the rows after the {max_rows}th are not read')
                continue
            cells = _cells(line)
            if not any(cells):
                continue
            if len(cells) != width:
                report('bad-table', number, f'the row has {len(cells)} cells, the table has {width} columns')
            elif header is not None:
                rows.append((number, {key: cells[position] for key, position in header.items()}))
        elif stripped.startswith('|') or '|' in _INLINE_CODE.sub('', stripped):
            report('bad-table', number, 'a row outside the one table of the section')
    if state == 'before':
        report('bad-table', start, 'the section has no table')
    elif state == 'separator':
        report('bad-table', end, 'the table has no separator row')
    return rows


def _header_keys(cells: list[str], columns: tuple[str, ...]) -> dict | None:
    found = {}
    for position, cell in enumerate(cells):
        name = _bare(cell)
        key = next((key for key in columns if name in tokens.milestone_bare(key)), None)
        if key is None or key in found:
            return None
        found[key] = position
    return found if len(found) == len(columns) else None


_TABLES = {
    'packages': ('col_id', 'col_package', 'col_release', 'col_depends', 'col_files', 'col_risk', 'col_spec_plan', 'col_received'),
    'trace': ('col_requirement', 'col_package', 'col_criterion', 'col_evidence', 'col_notes'),
    'gates': ('col_id', 'col_gate', 'col_before', 'col_result'),
    'decisions': ('col_id', 'col_when', 'col_question', 'col_choice', 'col_source'),
}


def _row_id(cells: dict, pattern: re.Pattern, seen: set, number: int, report) -> str | None:
    value = _bare(cells['col_id'])
    if not pattern.fullmatch(value):
        report('bad-table', number, f'the id must be `{pattern.pattern[0]}<k>`')
        return None
    if value in seen:
        report('duplicate-entry', number, f'{value} is used twice')
    seen.add(value)
    return value


def _package_rows(rows, report) -> list[Package]:
    found, seen = [], set()
    for number, cells in rows:
        identity = _row_id(cells, _PACKAGE_ID, seen, number, report)
        if identity is None:
            continue
        item = Package(identity, number, title=cells['col_package'], file_area=cells['col_files'], risk=cells['col_risk'],
                       spec_plan=cells['col_spec_plan'])
        if not _is_empty(cells['col_release']):
            value = _bare(cells['col_release'])
            if _VERSION.fullmatch(value):
                item.release = value
            else:
                report('bad-table', number, f'{identity}: a package belongs to one release (one version or empty)')
        if not _is_empty(cells['col_depends']):
            for value in _items(cells['col_depends'], _too_many(report, 'bad-table', number, f'the dependencies of {identity}')):
                if _PACKAGE_ID.fullmatch(value):
                    item.depends_on.append(value)
                else:
                    report('bad-table', number, f'{identity}: dependencies are a list of `P<k>` of the same milestone')
            item.depends_on = _unique(item.depends_on)
        if not _is_empty(cells['col_received']):
            value = _bare(cells['col_received'])
            received, dropped = _RECEIVED.fullmatch(value), _DROPPED.fullmatch(value)
            if received and _real_date(received.group(2)):
                item.received = Received(received.group(1).lower(), received.group(2))
            elif dropped and _real_date(dropped.group(1)):
                item.dropped = Dropped(dropped.group(1), dropped.group(2))
            else:
                report('bad-table', number, f'{identity}: expected empty, `done <sha40> <date>` or `dropped <date> (D<k>)`')
        found.append(item)
    return found


def _requirement_rows(rows, report) -> list[Requirement]:
    found, seen = [], set()
    for number, cells in rows:
        identity = _bare(cells['col_requirement'])
        if identity in _DASHES:
            report('bad-table', number, 'a requirement row without a requirement')
            continue
        if identity in seen:
            report('duplicate-entry', number, f'requirement {identity} is listed twice')
        seen.add(identity)
        item = Requirement(identity, number, criterion=cells['col_criterion'], notes=cells['col_notes'],
                           evidence='' if _is_empty(cells['col_evidence']) else cells['col_evidence'])
        if not _is_empty(cells['col_package']):
            outside = _OUT_OF_SCOPE.fullmatch(_bare(cells['col_package']))
            if outside:
                item.out_of_scope = outside.group(1)
            else:
                for value in _items(cells['col_package'], _too_many(report, 'bad-table', number, f'the packages of {identity}')):
                    if _PACKAGE_ID.fullmatch(value):
                        item.packages.append(value)
                    else:
                        report('bad-table', number, f'{identity}: expected a list of `P<k>` or `out of scope (D<k>)`')
                item.packages = _unique(item.packages)
        found.append(item)
    return found


def _gate_rows(rows, report) -> list[Gate]:
    found, seen = [], set()
    for number, cells in rows:
        identity = _row_id(cells, _GATE_ID, seen, number, report)
        if identity is None:
            continue
        item = Gate(identity, number, title=cells['col_gate'])
        before = _bare(cells['col_before'])
        if _PACKAGE_ID.fullmatch(before):
            item.before = before
        elif _CLOSING.fullmatch(before):
            item.before = BEFORE_CLOSURE
        else:
            report('bad-table', number, f'{identity}: `Before` must be `P<k>` or `closure`')
        if not _is_empty(cells['col_result']):
            result = _bare(cells['col_result'])
            if _DECISION_ID.fullmatch(result):
                item.result = result
            else:
                report('bad-table', number, f'{identity}: the result must be empty or `D<k>`')
        found.append(item)
    return found


def _decision_rows(rows, report) -> list[Decision]:
    found, seen = [], set()
    for number, cells in rows:
        identity = _row_id(cells, _DECISION_ID, seen, number, report)
        if identity is not None:
            found.append(Decision(identity, number, when=cells['col_when'], question=cells['col_question'], choice=cells['col_choice'],
                                  source=cells['col_source']))
    return found


_LIMITED_TABLES = ('packages', 'gates')   # `trace` and `decisions` have no row limit (the log only grows; its cost is linear in the file)
_ROW_PARSERS = {'packages': ('packages', _package_rows), 'trace': ('requirements', _requirement_rows), 'gates': ('gates', _gate_rows),
                'decisions': ('decisions', _decision_rows)}


# --------------------------------------------------------------------------- milestone

_SECTION_HEADING = re.compile(r'##[ \t](.*)')
_TITLE_LINE = re.compile(r'#[ \t]+Milestone[ \t]+M([0-9]+):(.*)')


def _opinions(text: _Text, start: int, end: int) -> list[Opinion]:
    """Entries of `## Opinion`: each begins at a line that starts (without indentation; also after a list marker, `###` or `**`) with a date
    and lasts to the next such line. Text before the first entry belongs to none."""
    found, body = [], []

    def close():
        if found:
            found[-1].text = '\n'.join(body).strip()

    for index in range(start, end):
        line = text.lines[index]
        match = None if index in text.fenced else _OPINION_START.match(line)
        if match and _real_date(match.group(1)[:10]):
            close()
            # an entry with an impossible time is still an entry; only its day is kept
            found.append(Opinion(match.group(1) if _real_date(match.group(1)) else match.group(1)[:10], '', index + 1))
            body = [line]
        elif found:
            body.append(line)
    close()
    return found


def _header(item: Milestone, text: _Text, end: int, root, report) -> None:
    keys = ('status', 'depends', 'releases', 'closure', 'source', 'ticket', 'estimate')
    values, title_seen = {}, False
    for index in range(end):
        if index in text.fenced:
            continue
        line = text.lines[index]
        if line.startswith('# ') and not title_seen:
            title_seen = True
            match = _TITLE_LINE.fullmatch(line)
            if not match or not match.group(2).strip():
                report('bad-header', index + 1, 'the title must be `# Milestone M<n>: <title>`')
                continue
            item.title = match.group(2).strip()
            if item.number is None or match.group(1) != str(item.number):
                report('id-mismatch', index + 1, 'the number of the title differs from the number in the file name')
            continue
        for key in keys:
            name = next((name for name in tokens.milestone_names(key) if line.startswith(name)), None)
            if name is None:
                continue
            if key in values:
                report('bad-header', index + 1, f'the header line `{name}` is repeated')
            else:
                values[key] = (index + 1, line[len(name):].strip())
            break
    if not title_seen:
        report('bad-header', None, 'the title `# Milestone M<n>: <title>` is missing')
    for key in ('status', 'depends', 'source'):
        if key not in values:
            report('bad-header', None, f'the header line `{tokens.milestone_names(key)[0]}` is missing')

    if 'status' in values:
        item.status_line, value = values['status']
        value = _bare(value)
        if value in STATUSES:
            item.status = value
        else:
            report('unknown-status', item.status_line, 'the status must be one of: ' + ', '.join(STATUSES))
    if 'depends' in values:
        item.depends_line, value = values['depends']
        if _bare(value) not in ('-', '–', '—'):
            for entry in _items(value, _too_many(report, 'bad-header', item.depends_line, 'the `Depends on:` line')):
                if _MILESTONE_ID.fullmatch(entry):
                    item.depends_on.append(entry)
                else:
                    report('bad-header', item.depends_line, 'dependencies are a list of `M<n>` or `-`')
            item.depends_on = _unique(item.depends_on)
    if 'releases' in values:
        item.releases_line, value = values['releases']
        if not _is_empty(value):
            for entry in _items(value, _too_many(report, 'bad-header', item.releases_line, 'the `Releases:` line')):
                if _VERSION.fullmatch(entry):
                    item.releases.append(entry)
                else:
                    report('bad-header', item.releases_line, 'releases are a list of versions or `-`')
            item.releases = _unique(item.releases)
    if 'closure' in values:
        number, value = values['closure']
        if not _is_empty(value):
            match = _CLOSURE_VALUE.fullmatch(_bare(value))
            if match and _real_date(match.group(2)):
                item.closure = Closure(match.group(1), match.group(2), number)
            else:
                report('bad-header', number, 'the closure line must be `D<k> <date>`')
    if 'source' in values:
        number, value = values['source']
        value = value.strip().strip('`').strip()
        frd = _frd_source(value)
        if value in tokens.milestone_bare('brief'):
            item.source = Source('brief', number)
        elif frd:
            path, sha = frd
            problem = source_path_problem(root, path)
            if problem:
                report('bad-source', number, f'FRD path refused: {problem}')
                item.source = Source('frd', number, None, sha)
            else:
                item.source = Source('frd', number, path.replace('\\', '/'), sha)
        else:
            report('bad-header', number, 'the source must be `FRD <relative path> @ <git hash-object>` or `brief`')
    if 'ticket' in values:
        number, value = values['ticket']
        if not _is_empty(value):
            value = value.strip().strip('`').strip()
            ticket = parse_ticket(value)
            if ticket:
                item.ticket = Ticket(value, ticket[0], ticket[1], number)
            else:
                report('bad-ticket', number, 'expected `jira:<KEY>`, `github:<owner>/<repo>#<number>` or `azure:<org>/<project>/<number>`')
    if 'estimate' in values:
        item.estimate = values['estimate'][1] or None


def _file_number(name: str) -> int | None:
    match = re.match(r'[Mm]([0-9]{1,9})(?![0-9])', name)
    return int(match.group(1)) if match else None


_FILE_NAME = re.compile('M' + _NUMBER + r'-[a-z0-9]+(?:-[a-z0-9]+)*\.md')
_CANDIDATE = re.compile(r'[Mm][0-9]+(?:[-_. ].*)?\.md', re.DOTALL)
_ENABLING = re.compile(r'M' + _NUMBER + r'-.*\.md', re.DOTALL)
_HEADS_PER_FILE = 5   # the status of at most `max_files` times this many files is read to order the reading


def parse_milestone(content: str, path: str, root=None) -> Milestone:
    """One milestone from the text of the file `path` (relative to the project; the name gives the number). `root`: the project directory,
    needed to find links in the FRD path of `Source:`; without it only the shape of that path is checked."""
    name = path.rsplit('/', 1)[-1]
    item = Milestone(path, _file_number(name))

    def report(code, line, message):
        item.findings.append(Finding(code, path, line, message))

    if not _FILE_NAME.fullmatch(name):
        report('id-mismatch', None, 'the file name must be `M<n>-<slug>.md` (no leading zero; slug: a-z, 0-9, hyphens)')
    text = _Text(content)
    if text.damaged:
        report('bad-table', None, 'masking a secret changed the structure of the file; remove the secret')
    if text.unclosed_fence_line:
        report('bad-table', text.unclosed_fence_line, 'a code block is not closed: the rest of the file is not read')
    headings = []
    for index, line in enumerate(text.lines):
        match = None if index in text.fenced else _SECTION_HEADING.fullmatch(line)
        if match:
            headings.append((index, ' '.join(match.group(1).split())))
    _header(item, text, headings[0][0] if headings else len(text.lines), root, report)
    spans = {}
    for position, (index, title) in enumerate(headings):
        key = next((key for key in tokens.MILESTONE_SECTIONS
                    if title in tokens.milestone_names('section_' + key)), None)
        if key is None:
            continue
        end = headings[position + 1][0] if position + 1 < len(headings) else len(text.lines)
        if key in spans:
            report('bad-table' if key in _TABLES else 'bad-header', index + 1, f'the section `{title}` is repeated')
            continue
        spans[key] = (index + 1, end)
        item.sections[key] = Section(index + 1, '\n'.join(text.lines[index + 1:end]).strip('\n').strip())
    for key, columns in _TABLES.items():
        if key not in spans:
            report('bad-table', None, f'the section `## {tokens.milestone_names("section_" + key)[0]}` with its table is missing')
            continue
        attribute, parser = _ROW_PARSERS[key]
        limit = MAX_TABLE_ROWS if key in _LIMITED_TABLES else None
        setattr(item, attribute, parser(_read_table(text, *spans[key], columns, report, limit), report))
    if 'opinion' in spans:
        item.opinions = _opinions(text, *spans['opinion'])
    return item


# --------------------------------------------------------------------------- release plan

_RELEASE_HEADING = re.compile(r'##[ \t]+' + tokens.alternation(*tokens.milestone_names('release'))
                              + r'[ \t]+`?(v?[0-9][^\s,|`]{0,63})`?(.*)')


def parse_releases(content: str, path: str = RELEASES_PATH) -> ReleasePlan:
    """The release plan from its text. Only `## Release <version>` headings (a version begins with a digit or `v` and a digit) count."""
    plan = ReleasePlan(path, exists=True, parsed=True)
    text = _Text(content)

    def report(code, line, message):
        plan.findings.append(Finding(code, path, line, message))

    if text.damaged:
        report('bad-release-entry', None, 'masking a secret changed the structure of the file; remove the secret')
    current, body, versions = None, [], set()
    status_lines = 0

    def close(end):
        if current is None:
            return
        current.end = end
        current.description = '\n'.join(body).strip()
        if not status_lines:
            report('bad-release-entry', current.line, f'release {current.version}: the `Status:` line is missing')

    date_names = tokens.milestone_names('date')
    for index, line in enumerate(text.lines):
        number = index + 1
        if index in text.fenced:
            if current is not None:
                body.append(line)
            continue
        if re.match(r'##?(?:[ \t]|$)', line):
            close(index)
            current, body, status_lines = None, [], 0
            match = _RELEASE_HEADING.fullmatch(line.rstrip())
            if match:
                current = Release(match.group(1), number)
                if match.group(2).strip():
                    report('bad-release-entry', number, 'text after the version in a release heading')
                if current.version in versions:
                    report('duplicate-release', number, f'release {current.version} is listed twice')
                versions.add(current.version)
                plan.releases.append(current)
            continue
        if current is None:
            continue
        status_name = next((name for name in tokens.milestone_names('status') if line.startswith(name)), None)
        if status_name is not None:
            status_lines += 1
            value = _bare(line[len(status_name):])
            if status_lines > 1:
                current.status = None
                report('bad-release-entry', number, f'release {current.version}: the `Status:` line is repeated')
            elif value in RELEASE_STATUSES:
                current.status = value
            else:
                report('bad-release-entry', number, f'release {current.version}: the status must be one of: ' + ', '.join(RELEASE_STATUSES))
            continue
        name = next((name for name in date_names if line.startswith(name)), None)
        if name is not None and current.date is None:
            current.date = _bare(line[len(name):]) or None
            continue
        body.append(line)
    close(len(text.lines))
    if text.unclosed_fence_line:
        report('bad-release-entry', text.unclosed_fence_line, 'a code block is not closed: the rest of the file is not read')
    return plan


# --------------------------------------------------------------------------- project

def _order_status(root, relative: str) -> str | None:
    """The status in the first ORDER_HEAD_BYTES of a file, only to order the reading; None when it cannot be told."""
    try:
        if source_path_problem(root, relative):
            return None
        path = Path(root) / relative
        if not stat.S_ISREG(os.lstat(path).st_mode):
            return None
        flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0) | getattr(os, 'O_BINARY', 0)
        with os.fdopen(os.open(path, flags), 'rb') as handle:
            head = handle.read(ORDER_HEAD_BYTES)
    except (OSError, ValueError):
        return None
    lines = file_lines(head.decode('utf-8-sig', 'replace'))
    fenced = tokens.fenced_lines(lines)
    for index, line in enumerate(lines):
        if index in fenced:
            continue
        if line.startswith('## '):
            break
        name = next((name for name in tokens.milestone_names('status') if line.startswith(name)), None)
        if name is not None:
            value = _bare(line[len(name):])
            return value if value in STATUSES else None
    return None


def _skip(item, reason: str) -> None:
    item.parsed = False
    item.findings.append(Finding('file-skipped', item.path, None, f'file skipped: {reason}'))


def _candidates(directory: Path) -> list[str]:
    try:
        return sorted(name for name in os.listdir(directory) if _CANDIDATE.fullmatch(name))
    except (FileNotFoundError, NotADirectoryError):
        return []


def parse_project(root, *, total_limit: int | None = None, max_files: int = MAX_FILES,
                  max_file_bytes: int = MAX_FILE_BYTES) -> MilestoneProject:
    """Reads `docs/releases.md` and `docs/milestones/` of the project `root`. Never raises for the content of those files.

    Order of reading: the release plan, then the milestones that are not closed (also those without a readable status), then `done` and
    `abandoned`; in each group from the highest number (the status is read from at most `5 * max_files` files, those of the highest numbers).
    `max_files` and `total_limit` (bytes of all files read; None = no limit) cut that
    order: a file that does not fit is a `file-skipped` (a smaller file after it may still fit)."""
    root = Path(root)
    project = MilestoneProject()
    used = 0

    def fits(size: int) -> bool:
        nonlocal used
        if total_limit is not None and used + size > total_limit:
            return False
        used += size
        return True

    plan = project.release_plan
    try:
        os.lstat(root / RELEASES_PATH)
        plan.exists = True
    except (FileNotFoundError, NotADirectoryError):
        pass
    except OSError:
        plan.exists = True   # the reader below reports why
    if plan.exists:
        try:
            data = read_project_file(root, RELEASES_PATH, max_file_bytes)
            content = _decode(data)
            if not fits(len(data)):
                raise SkipFile('over the total limit')
            project.release_plan = plan = parse_releases(content)
        except FileNotFoundError:
            plan.exists = False
        except SkipFile as reason:
            plan.findings.append(Finding('file-skipped', RELEASES_PATH, None, f'file skipped: {reason}'))
    project.findings.extend(plan.findings)
    project.enabled = bool(plan.releases)

    directory = root / MILESTONE_DIR
    if _link_in_path(root, MILESTONE_DIR.split('/')):
        # checked before the listing: nothing behind a link is listed or read
        if os.path.lexists(directory):
            project.enabled = True
            project.findings.append(Finding('file-skipped', MILESTONE_DIR, None, 'directory skipped: the path goes through a link'))
        return project
    try:
        names = _candidates(directory)
    except OSError as error:
        project.findings.append(Finding('file-skipped', MILESTONE_DIR, None, f'directory skipped: unreadable ({type(error).__name__})'))
        return project
    project.enabled = project.enabled or any(_ENABLING.fullmatch(name) for name in names)

    queue, examined = [], 0
    for name in sorted(names, key=lambda name: (-(_file_number(name) or 0), name)):
        relative = f'{MILESTONE_DIR}/{name}'
        if not _printable(name):
            shown = ''.join(char if _printable(char) else char.encode('unicode_escape').decode('ascii') for char in relative)
            item = Milestone(shown, _file_number(name))
            _skip(item, 'the name has control characters or is not valid UTF-8')
            project.milestones.append(item)
            continue
        if examined < max_files * _HEADS_PER_FILE:
            group = 1 if _order_status(root, relative) in CLOSED_STATUSES else 0
        else:
            group = 2   # behind every examined file, so over the limit of files
        examined += 1
        queue.append((group, -(_file_number(name) or 0), name, relative))
    for position, (_group, _number, name, relative) in enumerate(sorted(queue)):
        item = Milestone(relative, _file_number(name))
        try:
            if position >= max_files:
                raise SkipFile(f'over the limit of {max_files} files')
            if '\\' in name:
                raise SkipFile('the name has a backslash')
            data = read_project_file(root, relative, max_file_bytes)
            content = _decode(data)
            if not fits(len(data)):
                raise SkipFile('over the total limit')
            item = parse_milestone(content, relative, root)
        except FileNotFoundError:
            _skip(item, 'the file disappeared while reading')
        except SkipFile as reason:
            _skip(item, str(reason))
        project.milestones.append(item)
    project.milestones.sort(key=lambda item: (item.number is None, item.number or 0, item.path))
    for item in project.milestones:
        project.findings.extend(item.findings)
    return project
