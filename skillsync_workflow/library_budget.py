"""Size budgets of library files (CORE-LIBPRUNE): `budgets` in `layer.yaml`, classification and measurement of skill and role files.

Narrow module (no import of `layers`, `quality` or `cli`): `layers` parses the section with `parse_budgets` and reports with
`layer_budget`. Every budget is advisory: a bad value gives a problem text and the default, never an exception. Not to be confused
with the instruction budget (`workflow.context.budgets`), the knowledge budgets (`workflow.knowledge.budgets`) or the read limit of
`retro-scan` (`ScanBudget`).
"""
import os
from pathlib import Path, PurePosixPath

DEFAULT_BUDGETS = {'skill_bytes': 24576, 'reference_bytes': 32768, 'agent_bytes': 8192}
KIND_KEYS = {'skill': 'skill_bytes', 'reference': 'reference_bytes', 'agent': 'agent_bytes'}
SHOWN = 5   # items named in one finding; the rest is counted (the full list is the `budgets` field of `layers check`)


def _count(value):
    """Non-negative integer (bool is not a number)."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def parse_budgets(value):
    """`(section, problems)` of the `budgets` section of `layer.yaml`. Missing or `null` = defaults; a bad value or an unknown key
    gives a problem and the default of that key. `exceptions` are kept as written (`{path, bytes, reason, position}` or
    `{position, problem}`); `layer_budget` judges them against the files of the layer. Problems never quote the configured value."""
    section = {**DEFAULT_BUDGETS, 'exceptions': []}
    if value is None:
        return section, []
    if not isinstance(value, dict):
        return section, ['budgets must be a mapping; defaults used']
    problems = []
    for key in value:
        if key not in DEFAULT_BUDGETS and key != 'exceptions':
            problems.append(f'budgets: unknown key {key!s:.40} ignored (known: {", ".join([*DEFAULT_BUDGETS, "exceptions"])})')
    for key in DEFAULT_BUDGETS:
        item = value.get(key)
        if item is None:
            continue
        if _count(item):
            section[key] = item
        else:
            problems.append(f'budgets.{key} must be a non-negative integer of bytes; default used')
    exceptions = value.get('exceptions')
    if exceptions is not None:
        if isinstance(exceptions, list):
            section['exceptions'] = [_exception(item, position) for position, item in enumerate(exceptions, 1)]
        else:
            problems.append('budgets.exceptions must be a list; ignored')
    return section, problems


def _exception(item, position):
    if not (isinstance(item, dict) and isinstance(item.get('path'), str) and item['path'].strip() and _count(item.get('bytes'))):
        return {'position': position, 'problem': 'must be a mapping with a path and a non-negative integer bytes'}
    reason = item.get('reason')
    if not isinstance(reason, str) or not reason.strip():
        return {'position': position, 'problem': 'has no reason'}
    path = item['path'].strip().replace('\\', '/')
    pure = PurePosixPath(path)
    if pure.is_absolute() or (len(path) > 1 and path[1] == ':') or '..' in pure.parts:
        return {'position': position, 'problem': 'path must be relative to the layer, without ..'}
    return {'position': position, 'path': pure.as_posix(), 'bytes': item['bytes'], 'reason': reason}


def classify(rel):
    """Kind of a file relative to the layer root: `skill` (`skills/<n>/SKILL.md`), `reference` (another `.md` under `skills/<n>/`),
    `agent` (`agents/<n>.md`, first level only); None for anything else."""
    parts = PurePosixPath(rel).parts
    if not parts or not parts[-1].endswith('.md'):
        return None
    if parts[0] == 'skills' and len(parts) >= 3:
        return 'skill' if len(parts) == 3 and parts[2] == 'SKILL.md' else 'reference'
    if parts[0] == 'agents' and len(parts) == 2:
        return 'agent'
    return None


def file_bytes(path, limit):
    """Size after CRLF -> LF. The file is read only when its size on disk is above `limit` (CRLF -> LF only shrinks it); None when it
    cannot be read."""
    try:
        size = os.stat(path).st_size
        if limit and size <= limit:
            return size
        return len(Path(path).read_bytes().replace(b'\r\n', b'\n'))
    except (OSError, ValueError):
        return None


def layer_budget(root, files, section):
    """`(entries, problems)` for one layer. `files`: relative posix paths of the regular files of the layer (links skipped by the
    caller). `entries`: files above the limit of their kind `[{path, kind, bytes, limit, exception}]` (`limit` = the limit that
    applies, raised by an exception); `problems`: `{'over': [...], 'invalid': [...], 'unneeded': [...]}` texts."""
    section = section or {**DEFAULT_BUDGETS, 'exceptions': []}
    kinds = {rel: kind for rel in files for kind in [classify(rel)] if kind}
    invalid, unneeded, granted = [], [], {}
    for item in section.get('exceptions') or []:
        where = f'#{item["position"]}'
        if 'problem' in item:
            invalid.append(f'{where} {item["problem"]}')
        elif item['path'] not in kinds:
            invalid.append(f'{where} {item["path"]!s:.80} is not a skill or role file of the layer')
        elif item['path'] in granted:
            invalid.append(f'{where} {item["path"]!s:.80} has an earlier exception')
        else:
            granted[item['path']] = item
    entries, over = [], []
    for rel in sorted(kinds):
        limit = section.get(KIND_KEYS[kinds[rel]], DEFAULT_BUDGETS[KIND_KEYS[kinds[rel]]])
        exception = granted.get(rel)
        if not limit:   # the kind is off: nothing to read, an exception has nothing to raise
            if exception is not None:
                unneeded.append(f'{rel} (no limit)')
            continue
        size = file_bytes(Path(root) / rel, limit)
        if size is None:   # unreadable: other checks report it, the budget stays silent
            continue
        if size <= limit:
            if exception is not None:
                unneeded.append(f'{rel} ({size} B, limit {limit} B)')
            continue
        applied = max(limit, exception['bytes']) if exception else limit
        entries.append({'path': rel, 'kind': kinds[rel], 'bytes': size, 'limit': applied,
                        'exception': exception['bytes'] if exception else None})
        if size > applied:
            over.append(f'{rel} ({size} B > {applied} B)')
    return entries, {'over': over, 'invalid': invalid, 'unneeded': unneeded}


def listed(items, noun):
    """`N noun(s): a, b, c, d, e and M more`."""
    shown = ', '.join(items[:SHOWN])
    more = f' and {len(items) - SHOWN} more' if len(items) > SHOWN else ''
    return f'{len(items)} {noun}(s): {shown}{more}'
