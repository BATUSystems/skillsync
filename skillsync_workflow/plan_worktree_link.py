"""Powiązanie plan -> worktree z samych plików (bez `git`) oraz id planu na liście planów Kokpitu (CORE-2120-KOKPIT-PLANY, krok K2).

Moduł jest liściem: czysta logika na danych (słownikach i prostych obiektach), bez dostępu do dysku, bez importu ze `status.py`
(lekka ścieżka hooka startu sesji, `tests/test_skillsync_import_budget.py`). Wejście wyznacza wywołujący (rejestr zakładek:
`dashboard_worktrees.Registry`), wynik zawiera wyłącznie nazwy i krótkie kody powodów: żadnych ścieżek bezwzględnych.

Reguły (Q4/Q5 specu):
- wiązanie po nazwie katalogu (basename) z linii `Katalog:`/`Directory:`; `Katalog: główny` to główny checkout;
- placeholder (`worktree (nazwa po GO plan…)`), pusta wartość albo brak linii dają `none`;
- nazwa nieznana rejestrowi: `none` (`not-found`); nazwa ukrytego worktree: `linked-hidden` z powodem rejestru;
- kilka worktree o tej samej nazwie: najpierw zawężenie gałęzią (`Gałąź:`/`Branch:`, źródło opcjonalne) i kopiami planu, potem
  najnowszy zapis przebiegu (`chosenNewest`); bez rozstrzygnięcia `ambiguous`.
Wartości nagłówka są wolnym tekstem: każda jest redagowana, przycinana i walidowana, zanim trafi do wyniku."""
from __future__ import annotations

import hashlib
import re

from . import protocol_tokens as tokens
from .common import redact

ID_LENGTH = 12
MAX_NAME = 80
MAX_BRANCH = 100
MAX_CARD = 32
MAX_RAW = 200   # the longest value of a header line that is looked at at all

STATES = ('linked', 'none', 'ambiguous', 'linked-hidden')
HIDDEN_REASONS = ('unattached', 'inactive', 'limit', 'trace')   # `dashboard_worktrees.Registry.hidden_reasons`

NAME_RE = re.compile(r'^\w[\w.\-]{0,%d}$' % (MAX_NAME - 1))
BRANCH_RE = re.compile(r'^\w[\w./+@#\-]{0,%d}$' % (MAX_BRANCH - 1))
CARD_RE = re.compile(r'^[A-Za-z][A-Za-z0-9_\-]{0,%d}$' % (MAX_CARD - 1))
VERSION_RE = re.compile(r'(?<![\w.])v?(\d{1,4}\.\d{1,4}(?:\.\d{1,4})?(?:-[0-9A-Za-z.]{1,20})?)(?![\w.])')
_CONTROL = re.compile(r'[\x00-\x1f\x7f]')
_WRAP = '`*_\'"'
_PLACEHOLDER_WORDS = frozenset({'tbd', 'tba', 'todo', 'none', 'n/a', 'name', '-', '?'})
_PLACEHOLDER_LEAD = ('(', '[', '{', '<', '…', '...')


# --- values of the header lines

def _clean(raw, limit=MAX_RAW):
    """`raw` as one short line of text: masked secrets, no control characters, trimmed; '' for anything but text."""
    if not isinstance(raw, str):
        return ''
    text = _CONTROL.sub(' ', redact(raw[:4 * limit]))
    return ' '.join(text.split())[:limit].strip()


def card_value(raw):
    """The alias of a card (`Card-2`) from the `Karta:` line: its first word when it is a plain alias, else None."""
    words = _clean(raw).split()
    word = words[0].strip(_WRAP + ',;:.') if words else ''
    return word if CARD_RE.fullmatch(word) else None


def release_value(raw):
    """The version (`2.12.0`, without a leading `v`) from the `Wydanie:` line: the first version in its first words, else None."""
    found = VERSION_RE.search(_clean(raw, 80))
    return found.group(1) if found else None


def branch_value(raw):
    """The branch name from the `Gałąź:` line: its first word when it is a plain branch name (no path, drive, `..`), else None."""
    words = _clean(raw).split()
    word = words[0].strip(_WRAP + ',;') if words else ''
    if not word or '..' in word or word.endswith(('/', '.lock')) or not BRANCH_RE.fullmatch(word):
        return None
    return word


def parse_directory(raw):
    """`{kind: 'main'|'name'|'none', name, reason}` of the `Katalog:` line. `none` carries `no-directory` (empty value) or `placeholder`
    (a description in parentheses, a word like `tbd`, a value that is not a directory name); a path keeps only its last segment."""
    text = _clean(raw)
    if not text:
        return {'kind': 'none', 'name': None, 'reason': 'no-directory'}
    words = text.split()
    first = words[0].strip(_WRAP + ',;:.')
    if first.casefold() in {name.casefold() for name in tokens.names('directory_main')}:
        return {'kind': 'main', 'name': None, 'reason': None}
    if first.casefold() == 'worktree':
        words = words[1:]
    if not words:
        return {'kind': 'none', 'name': None, 'reason': 'placeholder'}
    word = words[0].strip(_WRAP)
    if not word or word.startswith(_PLACEHOLDER_LEAD):
        return {'kind': 'none', 'name': None, 'reason': 'placeholder'}
    if '/' in word or '\\' in word:
        word = re.split(r'[\\/]+', word.rstrip('\\/'))[-1]
    word = word.strip(_WRAP + ',;:')
    if not word or word.casefold() in _PLACEHOLDER_WORDS or not NAME_RE.fullmatch(word) or set(word) <= {'.'}:
        return {'kind': 'none', 'name': None, 'reason': 'placeholder'}
    return {'kind': 'name', 'name': word, 'reason': None}


# --- registry input

def _field(source, *names):
    for name in names:
        value = source.get(name) if isinstance(source, dict) else getattr(source, name, None)
        if value is not None:
            return value
    return None


def _basename(value):
    text = _clean(value if isinstance(value, str) else '', MAX_NAME * 2)
    return re.split(r'[\\/]+', text.rstrip('\\/'))[-1][:MAX_NAME] if text else ''


def entry_view(entry, run_time=None):
    """The linker's view of a registry entry: `{id, name, branch, main, run_time}`; the path of the entry is never taken.
    `run_time`: time of the last write of the run record of the plan in that worktree (None: no record there)."""
    ident = _field(entry, 'id')
    kind = _field(entry, 'kind')
    explicit = _field(entry, 'run_time', 'runTime')
    return {'id': ident if isinstance(ident, str) and len(ident) <= ID_LENGTH else None,
            'name': _basename(_field(entry, 'name')),
            'branch': branch_value(_field(entry, 'branch') or ''),
            'main': bool(_field(entry, 'main')) or kind == 'main' or ident == 'main',
            'run_time': run_time if run_time is not None else explicit}


def hidden_view(entry, reason):
    """The linker's view of a hidden worktree: `{id, name, branch, reason}`; an unknown reason is `hidden`."""
    view = entry_view(entry)
    view['reason'] = reason if reason in HIDDEN_REASONS else 'hidden'
    return view


def hidden_views(registry):
    """`hidden_view` of every `registry.hidden` entry (`dashboard_worktrees.Registry`) with its reason from `hidden_reasons`."""
    reasons = getattr(registry, 'hidden_reasons', {}) or {}
    return [hidden_view(entry, reasons.get(_field(entry, 'id'))) for entry in getattr(registry, 'hidden', ())]


# --- the link

def _result(state, reason, chosen=None, candidates=(), newest=False):
    names = [item['name'] for item in candidates if item.get('name')]
    return {'state': state, 'reason': reason, 'id': chosen.get('id') if chosen else None,
            'name': chosen['name'] if chosen else None, 'branch': chosen.get('branch') if chosen else None,
            'candidates': names, 'chosenNewest': bool(newest)}


def _same_name(items, name):
    exact = [item for item in items if item['name'] == name]
    return exact or [item for item in items if item['name'].casefold() == name.casefold()]


def _times(items):
    return [item['run_time'] for item in items if isinstance(item.get('run_time'), (int, float)) and not isinstance(item.get('run_time'), bool)]


def link_plan(directory, branch, entries, hidden=(), holders=None):
    """Link of one plan: `{state, reason, id, name, branch, candidates, chosenNewest}`.
    `directory`, `branch`: raw values of the `Katalog:` and `Gałąź:` header lines (None when absent); `entries`: `entry_view` of every visible
    tab; `hidden`: `hidden_view` of the hidden worktrees; `holders`: optional names of the worktrees that hold a copy of the plan.
    `state`: `linked` (`reason`: `main`, `name`, `name+branch`, `name+copy`, `newest`), `none` (`no-directory`, `placeholder`, `not-found`,
    `no-main`), `ambiguous` (`name-collision`, `no-run-record`, `tie`), `linked-hidden` (`reason`: the reason of the registry).
    `candidates` are names only; `chosenNewest` says that the newest run record decided among `len(candidates)` worktrees."""
    parsed = parse_directory(directory)
    if parsed['kind'] == 'none':
        return _result('none', parsed['reason'])
    visible = [item for item in entries if item.get('name')]
    if parsed['kind'] == 'main':
        mains = [item for item in visible if item.get('main')]
        return _result('linked', 'main', mains[0]) if mains else _result('none', 'no-main')
    name = parsed['name']
    found = _same_name(visible, name)
    if not found:
        private = _same_name([item for item in hidden if item.get('name')], name)
        if not private:
            return _result('none', 'not-found')
        if len(private) > 1:
            return _result('ambiguous', 'name-collision', None, private)
        return _result('linked-hidden', private[0].get('reason') or 'hidden', private[0])
    if len(found) == 1:
        return _result('linked', 'name', found[0])
    wanted = branch_value(branch) if isinstance(branch, str) else None
    by_branch = [item for item in found if wanted and item.get('branch') == wanted]
    if len(by_branch) == 1:
        return _result('linked', 'name+branch', by_branch[0], found)
    pool = by_branch or found
    copies = {holder for holder in (holders or ()) if isinstance(holder, str)}
    held = [item for item in pool if item['name'] in copies] if copies else []
    if len(held) == 1:
        return _result('linked', 'name+copy', held[0], pool)
    pool = held or pool
    times = _times(pool)
    if not times:
        return _result('ambiguous', 'no-run-record', None, pool)
    latest = max(times)
    newest = [item for item in pool if item.get('run_time') == latest]
    if len(newest) != 1:
        return _result('ambiguous', 'tie', None, pool)
    return _result('linked', 'newest', newest[0], pool, newest=True)


def link_from_header(fields, entries, hidden=(), holders=None):
    """`link_plan` for the `fields` of `plan_text.parse_header` (keys are the Polish names: `katalog`, `gałąź`)."""
    fields = fields if isinstance(fields, dict) else {}
    return link_plan(fields.get(_key('directory')), fields.get(_key('branch')), entries, hidden, holders)


def _key(token):
    return tokens.names(token)[0].rstrip(':').lower()


def header_values(fields):
    """`{card, release, directory, branch}` of the `fields` of `parse_header`: validated values (None when a line is absent or not valid);
    `directory` and `branch` are the raw lines trimmed to a short text for the linker (it validates them itself)."""
    fields = fields if isinstance(fields, dict) else {}
    directory, branch = fields.get(_key('directory')), fields.get(_key('branch'))
    return {'card': card_value(fields.get(_key('card')) or ''), 'release': release_value(fields.get(_key('release')) or ''),
            'directory': _clean(directory) or None, 'branch': branch_value(branch or '')}


# --- the id of a plan and its copies

def plan_id(source, rel):
    """First 12 hex of sha256 of the pair (identifier of the source, relative path of the plan): never a part of a path of a file."""
    key = f'{source}\0{rel}'.encode('utf-8', 'surrogatepass')
    return hashlib.sha256(key).hexdigest()[:ID_LENGTH]


def assign_ids(pairs):
    """`{(source, rel): id}` for the pairs in the given order; a collision of the 12 hex leaves the later pair without an id (as the registry of
    tabs skips the later of two entries with one id): the caller does not list it."""
    ids, taken = {}, set()
    for pair in pairs:
        if pair in ids:
            continue
        ident = plan_id(*pair)
        if ident in taken:
            continue
        taken.add(ident)
        ids[pair] = ident
    return ids


def dedupe_copies(items):
    """Copies of one plan in several worktrees are one row: `items` are dicts with `tab` (id or name), `rel` (path relative to the root) and
    `sha` (blob of the content); the key is (`rel`, `sha`) as in `dashboard_history.collect`. The owner is the first item of the pair in the given
    order; the row is that item plus `copies` and `copyTabs` (every tab with the pair, in order). Plans with other content are other rows."""
    rows, order = {}, []
    for item in items:
        key = (item.get('rel'), item.get('sha'))
        row = rows.get(key)
        if row is None:
            rows[key] = row = dict(item, copies=1, copyTabs=[item.get('tab')])
            order.append(key)
        elif item.get('tab') not in row['copyTabs']:
            row['copyTabs'].append(item.get('tab'))
            row['copies'] = len(row['copyTabs'])
    return [rows[key] for key in order]
