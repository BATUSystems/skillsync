"""Knowledge budgets (CORE-2500-KNOWPRUNE): record size, `workflow.knowledge.budgets` and the cut of lessons matched only by a tag.

Narrow entry for `route` (and later `doctor`): no import of `quality`, `cli` or the dashboard. Every budget is advisory: a wrong
type gives a problem text and the default value, never an exception.
"""
from pathlib import Path

DEFAULT_BUDGETS = {'bootstrap_bytes': 24576, 'record_bytes': 12288, 'tag_lessons': 12, 'tag_lessons_bytes': 32768}
BUDGETS_KEY = 'workflow.knowledge.budgets'


def record_bytes(path):
    """Length of the file content after CRLF -> LF (the same on Linux, macOS and Windows); None when the file cannot be read."""
    try:
        return len(Path(path).read_bytes().replace(b'\r\n', b'\n'))
    except (OSError, ValueError):
        return None


def _count(value):
    """Non-negative integer (bool is not a number)."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _exceptions(value, problems):
    if value is None:
        return []
    if not isinstance(value, list):
        problems.append(f'{BUDGETS_KEY}.exceptions must be a list; default used')
        return []
    kept = []
    for position, item in enumerate(value, 1):
        reason = item.get('reason') if isinstance(item, dict) else None
        reason = '' if reason is None else reason   # `reason:` without a value is a missing reason: the limit still applies
        if (isinstance(item, dict) and isinstance(item.get('path'), str) and item['path'].strip() and _count(item.get('bytes'))
                and isinstance(reason, str)):
            kept.append({'path': item['path'], 'bytes': item['bytes'], 'reason': reason, 'position': position})
        else:
            problems.append(f'{BUDGETS_KEY}.exceptions #{position} must be a mapping with a path, a non-negative integer bytes '
                            'and a text reason; ignored')
    return kept


def read_budgets(config):
    """`(values, problems)` from the effective workflow settings. A missing key or `null` = default; a wrong type of a key gives
    a problem and the default of that key only; a wrong type of the whole `budgets` gives one problem and all defaults.
    Problems never quote the configured value."""
    values = {**DEFAULT_BUDGETS, 'exceptions': []}
    problems = []
    knowledge = config.get('knowledge') if isinstance(config, dict) else None
    budgets = knowledge.get('budgets') if isinstance(knowledge, dict) else None
    if budgets is None:
        return values, problems
    if not isinstance(budgets, dict):
        return values, [f'{BUDGETS_KEY} must be a mapping; defaults used']
    for key in DEFAULT_BUDGETS:
        value = budgets.get(key)
        if value is None:
            continue
        if _count(value):
            values[key] = value
        else:
            problems.append(f'{BUDGETS_KEY}.{key} must be a non-negative integer; default used')
    values['exceptions'] = _exceptions(budgets.get('exceptions'), problems)
    return values, problems


def prune_tag_lessons(candidates, tag_lessons, tag_lessons_bytes):
    """Cut of the lessons matched only by a tag. `candidates`: `(record, tag_only, topics_matched, from_project)` in the order of
    the routed list (each record with `bytes`, None = unreadable, counted as 0). Lessons matched by `paths` (`tag_only` False)
    always stay and use no limit. Ranking of the tag-only ones: more matched topics, then project lessons before layer lessons,
    then the later position. A lesson is taken while the taken count is below `tag_lessons` and the byte sum with it stays within
    `tag_lessons_bytes`; 0 disables a limit. Returns `(kept, omitted)`, both in the order of `candidates`; `omitted` items are
    `{path, title, bytes}`."""
    ranked = sorted((position for position, item in enumerate(candidates) if item[1]),
                    key=lambda position: (-candidates[position][2], 0 if candidates[position][3] else 1, -position))
    dropped = set()
    taken = total = 0
    for position in ranked:
        size = candidates[position][0].get('bytes') or 0
        if (tag_lessons and taken >= tag_lessons) or (tag_lessons_bytes and total + size > tag_lessons_bytes):
            dropped.add(position)
            continue
        taken += 1
        total += size
    kept = [item[0] for position, item in enumerate(candidates) if position not in dropped]
    omitted = [{'path': item[0].get('path'), 'title': item[0].get('title'), 'bytes': item[0].get('bytes')}
               for position, item in enumerate(candidates) if position in dropped]
    return kept, omitted


def size_summary(domain, lessons):
    """`size` of `route`: sums of `bytes` of the returned lists (unreadable records left out), `bootstrap` = the `load: bootstrap`
    part of `domain`, `total` = domain + lessons, `tokens_estimate` = total // 4 (rough)."""
    def total(records):
        return sum(record.get('bytes') or 0 for record in records)
    domain_bytes, lesson_bytes = total(domain), total(lessons)
    overall = domain_bytes + lesson_bytes
    return {'domain': domain_bytes, 'lessons': lesson_bytes,
            'bootstrap': total(record for record in domain if record.get('load') == 'bootstrap'),
            'total': overall, 'tokens_estimate': overall // 4}


def omitted_note(omitted):
    """Sentence for the `note` of `route` when tag-only lessons were cut; empty when nothing was cut."""
    if not omitted:
        return ''
    return (f'. {len(omitted)} lesson(s) matched only by a tag were omitted by the knowledge budget (listed in lessons_omitted);'
            f' set {BUDGETS_KEY}.tag_lessons and {BUDGETS_KEY}.tag_lessons_bytes to 0 to disable the limits')
