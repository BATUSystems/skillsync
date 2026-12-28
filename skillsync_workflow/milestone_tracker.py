"""The read of the tracker tickets of the milestones (`skillsync milestone tracker`) and its local cache.

Only `command(..., run=True)` uses the network, and only through the built-in drivers: `tracker_http.invoke(<provider>, 'read', params)` with
the provider from the closed list PROVIDERS (the shape of the `Ticket:` line) and the operation written here. No descriptor of a provider is
read: neither `.skillsync/providers/` of a project nor `workflow/trackers/*.yaml` of a layer (also `argv`). The final states are
`workflow.milestones.tracker.done_states` of the manifest of the SOURCE checkout, read directly (the defaults of the layers do not count).

The result is stored in `.skillsync/milestone-tracker.json` of the source checkout. `status`, the page and the other `milestone` commands
only read it (`read_views`). The file, the answers of the tracker and the messages of errors are untrusted data: every string is cleaned and
masked as a whole before it is cut, stored or shown; the credentials of the drivers are masked too, and a message of an error is never
repeated unless it is one of the fixed texts of the drivers.

Drift (computed by `--run`, stored, never recomputed by a reader): `received-not-final` (every package left after the dropped ones is
received and the state is not final) and `left-final` (the ticket went from a final state to another one; it stays until the state is final
again, also over failed reads). Without a list of final states there is no judgement (`drift: null`).
"""
from __future__ import annotations

import base64
import datetime
import os
import re
import unicodedata
from dataclasses import dataclass, field
from urllib.error import HTTPError, URLError

from . import milestone_check as mc
from . import milestone_source as msrc
from . import milestones as ms
from .common import _redact, cut_whole, masking_secrets
from .storage import read_json, state_path, write_json

SCHEMA = 1
CACHE_NAME = 'milestone-tracker.json'
CACHE_PATH = '.skillsync/' + CACHE_NAME
LOCK_NAME = 'milestone-tracker.lock'
LOCK_TIMEOUT = 10
PROVIDERS = ('github', 'jira', 'azure')
DONE_STATES_KEY = 'workflow.milestones.tracker.done_states'
DRIFT_REASONS = ('received-not-final', 'left-final')
TEXT_LIMIT = 200          # characters of a state or an error stored and shown
ENTRY_LIMIT = 2000        # entries of other milestones a rewrite of the cache keeps: ten times `milestones.MAX_FILES`
KEY_LIMIT = 600           # of a `Ticket:` value: an Azure one may hold two names of 200 characters
MASKED = '[REDACTED]'
CREDENTIAL_MIN = 4        # a shorter value is not a credential and would mask ordinary words
USER_MIN = 8              # `JIRA_USER` is a name: a short one (`demo`) stands in ordinary keys
CREDENTIAL_NAMES = ('GH_TOKEN', 'GITHUB_TOKEN', 'JIRA_TOKEN', 'JIRA_API_TOKEN', 'JIRA_USER', 'AZURE_DEVOPS_EXT_PAT')
# what a driver needs from the environment (shown by the plan, only the names): `A|B` = one of them, `A+B` = both
CONFIGURATION = {'github': ((), ('GH_TOKEN|GITHUB_TOKEN',)),
                 'jira': (('JIRA_URL', 'JIRA_TOKEN|JIRA_USER+JIRA_API_TOKEN'), ()),
                 'azure': (('AZURE_DEVOPS_EXT_PAT',), ())}
# the fixed texts of `tracker_http`: they hold no data of a request or an answer; any other message of an error is not repeated
DRIVER_MESSAGES = frozenset((
    'Invalid tracker path segment', 'Tracker endpoints require HTTPS without URL credentials', 'Tracker response exceeds size budget',
    'GitHub requires owner/repo and a numeric issue id', 'Configure a credential-free HTTPS JIRA_URL',
    'Configure Jira authentication in environment', 'Azure requires a numeric work item id',
    'Configure AZURE_DEVOPS_EXT_PAT in environment', 'Unsupported builtin tracker provider'))
_TIME = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:Z|[+-][0-9]{2}:[0-9]{2})')


# --------------------------------------------------------------------------- cleaning of untrusted text

def _credentials() -> list:
    """The credentials of the drivers and the forms they take in a request, the longest first."""
    values = {name: os.environ.get(name) or '' for name in CREDENTIAL_NAMES}
    found = {form for name, value in values.items() for form in (value, value.strip())   # a server may echo a value without its spaces
             if len(form) >= (USER_MIN if name == 'JIRA_USER' else CREDENTIAL_MIN)}
    pairs = [':' + values['AZURE_DEVOPS_EXT_PAT']] if values['AZURE_DEVOPS_EXT_PAT'] else []
    if values['JIRA_USER'] and values['JIRA_API_TOKEN']:
        pairs.append(values['JIRA_USER'] + ':' + values['JIRA_API_TOKEN'])
    found.update(base64.b64encode(pair.encode('utf-8', 'surrogateescape')).decode() for pair in pairs)
    return sorted(found, key=len, reverse=True)


def _clean(value, limit: int = TEXT_LIMIT, credentials: list | None = None) -> str | None:
    """One line of at most `limit` characters with no secret, or None for a value that is no text or is empty. The WHOLE text is masked
    before it is cut; characters that could split a secret (NUL, other controls, format characters) are dropped before the masking.
    The credentials and the environment secrets are masked in one pass of `redact` with both lists together (every occurrence found first,
    overlapping ones joined into one mask, a text with hidden characters read without them): replacing them one after another would let one
    of them hide the rest of another that overlaps it or holds it.
    `credentials`: the result of `_credentials()` of a caller that cleans many texts."""
    if not isinstance(value, str):
        return None
    text = ''.join(char for char in value if char in '\n\r\t' or unicodedata.category(char) not in ('Cc', 'Cf', 'Cs'))
    secrets = [*(_credentials() if credentials is None else credentials), *masking_secrets()]
    text = ''.join(' ' if unicodedata.category(char) in ('Cc', 'Zl', 'Zp') else char for char in _redact(text, secrets))
    return cut_whole(' '.join(text.split()), limit) or None


def _holds_secret(key: str) -> bool:
    """Whether a `Ticket:` value was masked by the parser or holds a credential: it is neither read nor stored."""
    return MASKED in key or any(secret in key for secret in _credentials())


# --------------------------------------------------------------------------- the final states

def _comparable(state: str) -> str:
    return unicodedata.normalize('NFC', state).strip().casefold()


def done_states(source) -> tuple[list | None, str | None]:
    """`(states, problem)` of `workflow.milestones.tracker.done_states` in the manifest of the source checkout: `(None, None)` without the
    key, `(None, message)` for a bad value (the warning `bad-config`). The layers are not read."""
    manifest = msrc.source_manifest(source)
    if manifest is None:
        return None, f'the manifest of the source checkout cannot be read: {DONE_STATES_KEY} is not used'
    node, name = manifest, ''
    for part in DONE_STATES_KEY.split('.'):
        if not isinstance(node, dict):
            return None, f'{name} must be a mapping: no drift is judged'
        if part not in node:
            return None, None
        node, name = node[part], f'{name}.{part}' if name else part
        if node is None and name != DONE_STATES_KEY:
            return None, None
    if not isinstance(node, list) or not node or not all(_clean(item) for item in node):   # text that stays after the cleaning
        return None, f'{DONE_STATES_KEY} must be a nonempty list of nonempty strings: no drift is judged'
    return [item.strip() for item in node], None


# --------------------------------------------------------------------------- the cache

def _time(value) -> str | None:
    return value if isinstance(value, str) and _TIME.fullmatch(value) else None


def _entry(raw, credentials: list) -> dict | None:
    """One entry of the cache with every field checked and every text cleaned; None for another shape."""
    if not isinstance(raw, dict):
        return None

    def clean(name, limit=TEXT_LIMIT):
        return _clean(raw.get(name), limit, credentials)

    key = clean('key', KEY_LIMIT)
    if key is None:
        return None
    state, read_at = clean('state'), _time(raw.get('readAt'))
    if state is None or read_at is None:
        state = read_at = None
    drift = raw.get('drift') if state is not None and isinstance(raw.get('drift'), bool) else None
    reasons = raw.get('driftReasons')
    reasons = [reason for reason in DRIFT_REASONS if drift and isinstance(reasons, list) and reason in reasons]
    return {'key': key, 'state': state, 'readAt': read_at, 'drift': drift, 'driftReasons': reasons,
            'error': clean('error'), 'attemptedAt': _time(raw.get('attemptedAt')),
            'lastState': clean('lastState'), 'lastReadAt': _time(raw.get('lastReadAt')),
            'previousState': clean('previousState'), 'previousReadAt': _time(raw.get('previousReadAt')),
            'leftFinal': raw.get('leftFinal') is True}


def _load(source):
    """The JSON of the cache file, or None without it. Windows refuses an open while a writer replaces the file: that is retried briefly."""
    def load():
        return read_json(state_path(source, CACHE_NAME))

    try:
        return load()
    except PermissionError:
        from .locks import retry_transient   # lazy: `status` rarely needs it
        return retry_transient(load)   # a refusal that lasts is raised again


def read_cache(source, wanted=frozenset(), *, others: bool = True) -> tuple[dict, str | None]:
    """`(entries by milestone id, problem)`: `({}, None)` without the file, `({}, message)` for a link, another kind of file, a file that
    cannot be read or has another shape. The entries of the `wanted` ids are checked and returned and, with `others` (a rewrite keeps the
    history of the other milestones), up to ENTRY_LIMIT further ones in the order of the file; the rest is not looked at."""
    try:
        data = _load(source)
        if data is None:
            return {}, None
        if not isinstance(data, dict) or data.get('schema') != SCHEMA or not isinstance(data.get('milestones'), dict):
            raise ValueError('unknown shape')
        entries, credentials, spare = {}, _credentials(), ENTRY_LIMIT if others else 0
        for identity, raw in data['milestones'].items():
            other = identity not in wanted
            if (other and spare <= 0) or not re.fullmatch(r'M[1-9][0-9]{0,8}', identity):
                continue
            spare -= other
            entry = _entry(raw, credentials)
            if entry is not None:
                entries[identity] = entry
        return entries, None
    except (OSError, ValueError, RecursionError) as error:
        return {}, f'{CACHE_PATH} cannot be read ({type(error).__name__}); it may be deleted'


@dataclass(frozen=True)
class TicketView:
    """The cached read of the ticket of one milestone. `row` is the field `tracker` of the milestone; its `state` None means unverified.
    `unverified` is the reason of the warning `tracker-unverified`: None with a state and for a ticket that was never read (work without the
    tracker gives no warning); `reasons` of DRIFT_REASONS."""
    row: dict
    unverified: str | None = None
    reasons: tuple = ()


@dataclass(frozen=True)
class Tracker:
    """What `milestone_check.check_project` takes: the views by the path of the milestone file."""
    views: dict = field(default_factory=dict)


def _repeated_ids(project) -> set:
    seen, repeated = set(), set()
    for item in project.milestones:
        (repeated if item.id in seen else seen).add(item.id)
    return repeated


def _view(item, entries: dict, problem: str | None, repeated: set) -> TicketView:
    key = _clean(item.ticket.key, KEY_LIMIT) or MASKED
    entry = entries.get(item.id)
    empty = {'key': key, 'state': None, 'readAt': None, 'drift': None}
    if entry is None and problem is None:
        return TicketView(empty)   # never read
    reason = None
    if item.id is None or item.id in repeated:
        reason = 'the milestone id is used by several files or is missing'
    elif problem:
        reason = problem
    elif entry['key'] != key:
        reason = 'the stored read is of another ticket'
    elif entry['state'] is None:
        reason = f"the last read failed: {entry['error'] or 'unknown error'}"
    if reason:
        return TicketView(empty, reason)
    return TicketView({'key': key, 'state': entry['state'], 'readAt': entry['readAt'], 'drift': entry['drift']},
                      None, tuple(entry['driftReasons']))


def read_views(source, project: ms.MilestoneProject) -> Tracker:
    """The cached reads of the milestones with a ticket. Reads only local files; a project without a ticket does not touch the cache."""
    items = [item for item in project.milestones if item.parsed and item.ticket is not None]
    if not items:
        return Tracker()
    entries, problem = read_cache(source, {item.id for item in items}, others=False)
    repeated = _repeated_ids(project)
    return Tracker({item.path: _view(item, entries, problem, repeated) for item in items})


def config_problems(source) -> list:
    """`[CollectionProblem('bad-config')]` for a bad `done_states` of the source, else []."""
    return _bad_config(done_states(source)[1])


def _bad_config(problem: str | None) -> list:
    return [mc.CollectionProblem('bad-config', msrc.MANIFEST_PATH, problem)] if problem else []


# --------------------------------------------------------------------------- the read

def _all_received(item) -> bool:
    packages = {}
    for package in item.packages:
        packages.setdefault(package.id, package)
    live = [package for package in packages.values() if package.dropped is None]
    return bool(live) and all(package.received is not None for package in live)


def _failure(error: Exception) -> str:
    """The reason of a failed read without any text of the server, of a header or of an address."""
    summary = getattr(error, 'summary', None)   # `tracker_http.TrackerError`: the driver gives the reason in the same words
    if isinstance(summary, str):
        return summary
    if isinstance(error, HTTPError):
        return f'HTTP {int(error.code)}'
    if isinstance(error, TimeoutError) or (isinstance(error, URLError) and isinstance(error.reason, TimeoutError)):
        return 'timed out'
    if isinstance(error, URLError):
        return f'network error ({type(error.reason).__name__})'
    if isinstance(error, ValueError) and str(error) in DRIVER_MESSAGES:
        return f'the driver refused: {error}'
    return f'the read failed ({type(error).__name__})'


def _read(provider: str, params: dict) -> tuple[str | None, str | None]:
    """`(state, error)` of one ticket: the one call of a driver in this module, always the operation `read`."""
    from . import tracker_http   # only a run touches the network code
    if provider not in PROVIDERS:
        return None, 'unsupported provider'
    try:
        answer = tracker_http.invoke(provider, 'read', dict(params))
        state = answer.get('state') if isinstance(answer, dict) else None
        if not isinstance(state, str):
            return None, 'the answer has no state'
        state = state.strip()
    except Exception as error:   # noqa: BLE001 - any failure of a read is `unverified`, never a crash with the text of the error
        return None, _failure(error)
    return (state, None) if _clean(state) else (None, 'the answer has no state')


def _updated(old: dict | None, key: str, state: str | None, error: str | None, now: str, received: bool, final: list | None) -> dict:
    """The new entry of a ticket from the old one (of the same key, else a fresh history) and this read."""
    old = old if old is not None and old['key'] == key else {}
    entry = {'key': key, 'state': None, 'readAt': None, 'drift': None, 'driftReasons': [], 'error': error, 'attemptedAt': now,
             'lastState': old.get('lastState'), 'lastReadAt': old.get('lastReadAt'),
             'previousState': old.get('previousState'), 'previousReadAt': old.get('previousReadAt'),
             'leftFinal': old.get('leftFinal', False)}
    if state is None:
        return entry
    shown = _clean(state)
    entry.update(state=shown, readAt=now, lastState=shown, lastReadAt=now,
                 previousState=old.get('lastState'), previousReadAt=old.get('lastReadAt'))
    if final is None:
        return entry
    # both sides in the stored form: `lastState` of an earlier read was cleaned, so the names of the list and this state are cleaned too
    states = {_comparable(_clean(item) or '') for item in final}
    is_final = _comparable(shown) in states
    was_final = old.get('lastState') is not None and _comparable(old['lastState']) in states
    entry['leftFinal'] = not is_final and (entry['leftFinal'] or was_final)
    reasons = []
    if received and not is_final:
        reasons.append('received-not-final')
    if entry['leftFinal']:
        reasons.append('left-final')
    entry.update(drift=bool(reasons), driftReasons=reasons)
    return entry


def _now() -> str:
    return datetime.datetime.now().astimezone().replace(microsecond=0).isoformat()


def _configuration(provider: str) -> dict:
    required, optional = CONFIGURATION[provider]

    def present(rule):
        return any(all(os.environ.get(name) for name in choice.split('+')) for choice in rule.split('|'))

    return {'required': list(required), 'optional': list(optional), 'missing': [rule for rule in required if not present(rule)]}


def _store(source, updates: list, final: list | None) -> dict:
    """Merges the reads into the cache under its lock and returns the stored entries by milestone id. ValueError or OSError: nothing is
    written."""
    from .locks import FileLock, LockTimeout, retry_transient
    path = state_path(source, CACHE_NAME, create=True)
    try:
        with FileLock(str(state_path(source, LOCK_NAME, create=True)), LOCK_TIMEOUT, 0o600, unlink=True):
            entries, problem = read_cache(source, {item.id for item, _state, _error in updates})
            if problem:
                raise ValueError(problem)
            now, stored = _now(), {}
            for item, state, error in updates:
                key = _clean(item.ticket.key, KEY_LIMIT)
                stored[item.id] = entries[item.id] = _updated(entries.get(item.id), key, state, error, now, _all_received(item), final)
            retry_transient(lambda: write_json(path, {'schema': SCHEMA, 'milestones': entries}))
    except LockTimeout:
        raise ValueError(f'{CACHE_PATH} is locked by another writer or cannot be locked') from None
    return stored


def command(source, identity: str | None = None, run: bool = False) -> dict:
    """The report of `milestone tracker` (not masked as a whole; the caller masks it). Without `run`: the plan of the reads (`NOT_RUN`), no
    network, nothing written. With it: the reads, stored in the cache; `BLOCKED` when any ticket could not be read or the result could not
    be stored. ValueError for an unknown milestone."""
    project = ms.parse_project(source)
    chosen = [item for item in project.milestones if identity is None or item.id == identity]
    if identity is not None and not chosen:
        raise ValueError(f'unknown milestone {identity}')
    # files whose ticket cannot be told: skipped ones and a bad `Ticket:` line (never a silent success)
    paths = {item.path for item in chosen}
    unreadable = [finding for finding in project.findings
                  if (finding.code == 'bad-ticket' and finding.path in paths)
                  or (finding.code == 'file-skipped' and (finding.path in paths if identity is not None
                                                         else (finding.path + '/').startswith(ms.MILESTONE_DIR + '/')))]
    final, problem = done_states(source)
    findings = [finding.as_dict() for finding in unreadable] + [
        {'code': item.code, 'severity': mc.severity(item.code), 'path': item.path, 'line': item.line, 'message': item.message}
        for item in _bad_config(problem)]
    items = [item for item in chosen if item.parsed and item.ticket is not None]
    rows = [{'milestone': item.id, 'path': item.path, 'line': item.ticket.line, 'key': _clean(item.ticket.key, KEY_LIMIT),
             'provider': item.ticket.provider, 'params': {name: _clean(value) for name, value in item.ticket.params.items()},
             'configuration': _configuration(item.ticket.provider)} for item in items]
    report = {'schema': SCHEMA, 'status': 'NOT_RUN', 'run': run, 'doneStates': None if final is None else [_clean(item) for item in final],
              'tickets': rows, 'findings': findings}
    if not run:
        return report

    def blocked(reason):
        report.update(status='BLOCKED', reason=reason)
        return report

    cache_problem = read_cache(source, others=False)[1]
    if items and cache_problem:   # the history of the drift is in the file: it is not overwritten, and nothing is read
        return blocked(cache_problem)
    repeated = _repeated_ids(project)
    answers: dict = {}   # ticket key -> (state, error): one request per ticket
    updates, refused = [], {}
    for item in items:
        key = item.ticket.key
        if item.id is None or item.id in repeated:
            refused[item.path] = 'the milestone id is used by several files or is missing'
        elif _holds_secret(key) or _clean(key, KEY_LIMIT) is None:
            refused[item.path] = 'the `Ticket:` line holds a secret: it is not read'
        else:
            if key not in answers:
                answers[key] = _read(item.ticket.provider, item.ticket.params)
            updates.append((item, *answers[key]))
    stored: dict = {}
    if updates:
        try:
            stored = _store(source, updates, final)
        except (OSError, ValueError) as error:
            return blocked(f'the reads are not stored: {_clean(str(error)) or type(error).__name__}')
    failed = 0
    for row, item in zip(rows, items):
        entry = None if item.path in refused else stored[item.id]
        if entry is None or entry['state'] is None:
            failed += 1
        row.update({'state': entry and entry['state'], 'readAt': entry and entry['readAt'], 'drift': entry and entry['drift'],
                    'driftReasons': entry['driftReasons'] if entry else [], 'previousState': entry and entry['previousState'],
                    'error': refused.get(item.path) if entry is None else entry['error']})
    if failed or unreadable:
        return blocked(f'{failed + len(unreadable)} ticket(s) could not be read (unverified)')
    report['status'] = 'PASS'
    return report


# --------------------------------------------------------------------------- text

def render_lines(data: dict) -> list:
    """The text of the report of `command` without the source line and the status line."""
    final = data['doneStates']
    lines = ['final states: ' + (', '.join(final) if final else f'not configured ({DONE_STATES_KEY}): drift is not judged')]
    if not data['tickets']:
        lines.append('no milestone with a `Ticket:` line')
    for row in data['tickets']:
        head = f"{row['milestone'] or row['path']} {row['key']}"
        if not data['run']:
            needs = row['configuration']
            text = f"would read ({row['provider']})"
            if needs['required']:
                text += f"; needs {', '.join(needs['required'])}"
            if needs['optional']:
                text += f"; optional {', '.join(needs['optional'])}"
            if needs['missing']:
                text += f"; missing {', '.join(needs['missing'])}"
        elif 'state' not in row:
            text = 'not read'
        elif row['state'] is None:
            text = f"unverified ({row['error']})"
        else:
            text = f"{row['state']}, read {row['readAt']}"
            if row['drift']:
                text += f", drift: {mc.drift_text(row['driftReasons'])}"
            elif row['drift'] is None:
                text += ', drift not judged'
        lines.append(f'{head}: {text}')
    return lines
