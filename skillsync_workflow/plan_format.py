"""Format rules F1–F6 of a plan (`docs/plans/*.md`): a pure function from the text of a plan to the list of violations.

No I/O and no decision: what a violation blocks is the business of the caller. Headings and tables count outside code blocks; the header of
a plan is the part before its first `## ` heading, within the characters the tools read (`protocol_tokens.HEADER_LIMIT`). The readers
of the other tools are reused (`status.status_word`, `protocol_tokens.RUN_LINE`, `plan_phases` tables, `plan_text.STEP_RE` and
`parse_progress`), so a plan that passes is a plan they can read. `status` and `plan_text` are imported inside the functions (`status`
imports this module at its top); no module of the Cockpit package `dashboard` is imported here (`test_skillsync_plan_format` checks
the module level).
"""
import re

from . import i18n, plan_phases
from . import protocol_tokens as tokens
from .common import cut_whole, file_lines, redact
from .plan_closure import RUN_ID

KEY_PREFIX = 'plan.format.'
PROGRESS_HEADING = '## Progress'
VALUE_MAX = 60   # characters of a text of the plan (step id, section title) quoted in a message
_PLAN_TEXT = ('id', 'section', 'heading')   # parameters of a message that may hold text of the plan: masked and cut
_BACKTICKS = re.compile(r'`+')
_PLACEHOLDER = re.compile(r'<(?!!--|https?:)[^<>]*>')
_STATE = re.compile(r'\[[ xX]\]')
_LIST_MARK = re.compile(r'^\s*(?:>\s*)*(?:(?:[-*+]|\d+[.)])(?=\s|$)(?:\s+\[[ xX]?\](?=\s|$))?)?')
_FENCE_MARKS = ('```', '~~~')


def _code_spans(line):
    """`[(start, end)]` of the inline code spans of a line: a run of backticks and the next run of the same length (linear)."""
    runs = [match.span() for match in _BACKTICKS.finditer(line)]
    following, last = [None] * len(runs), {}
    for index in range(len(runs) - 1, -1, -1):
        length = runs[index][1] - runs[index][0]
        following[index] = last.get(length)
        last[length] = index
    spans, index = [], 0
    while index < len(runs):
        closing = following[index]
        if closing is None:   # a run without a pair is ordinary text
            index += 1
            continue
        spans.append((runs[index][0], runs[closing][1]))
        index = closing + 1
    return spans


def _without_code(line):
    kept, position = [], 0
    for start, end in _code_spans(line):
        kept.append(line[position:start])
        position = end
    kept.append(line[position:])
    return ''.join(kept)


def without_placeholders(line):
    """The line without its placeholder fragments `<…>` (outside inline code; an HTML comment and an `<http…>` address are none)."""
    masked, position = [], 0
    for start, end in _code_spans(line):
        masked += (line[position:start], '_' * (end - start))
        position = end
    masked = ''.join(masked) + line[position:]
    kept, position = [], 0
    for match in _PLACEHOLDER.finditer(masked):
        kept.append(line[position:match.start()])
        position = match.end()
    kept.append(line[position:])
    return ''.join(kept)


def _has_text(text):
    return any(char.isalnum() for char in text)


def _only_placeholder(text):
    """True for a cell or step title that is placeholder text: it has a placeholder and, besides the `[UI]`/`[T]` markers, no letter or digit
    outside it. An empty title is not placeholder text (the status page shows such a step by its id)."""
    rest = without_placeholders(text)
    return rest != text and not _has_text(rest.replace(plan_phases.UI_MARK, ' ').replace(plan_phases.TEST_MARK, ' '))


def _shortened(value):
    """A masked text of the plan for a message: one printable line, cut."""
    text = ' '.join(''.join(char if char.isprintable() else ' ' for char in value).split())
    cut = cut_whole(text, VALUE_MAX)
    return cut + '…' if len(cut) < len(text) else cut


def _mask_plan_text(found):
    """Masks the texts of the plan in the parameters of all violations with one `redact` call (it reads the environment each time)."""
    places = [(item['params'], name) for item in found for name in _PLAN_TEXT if name in item['params']]
    for (params, name), value in zip(places, redact([params[name] for params, name in places])):
        params[name] = _shortened(value)


def _violation(rule, line, name, **params):
    return {'rule': rule, 'line': line, 'key': KEY_PREFIX + name, 'params': params}


def _status_rule(header):
    from .status import PLAN_STATUSES, _STATUS, status_word
    statuses = ', '.join(PLAN_STATUSES)
    match = _STATUS.search(header)
    if not match:
        return [_violation('F1', None, 'f1Missing', statuses=statuses, limit=tokens.HEADER_LIMIT)]
    line = header.count('\n', 0, match.start()) + 1
    if status_word(match) not in PLAN_STATUSES:
        return [_violation('F1', line, 'f1Word', statuses=statuses)]
    if status_word(match) != match.group('word').lower():   # `in progress`, `in-progress`: other tools do not all read them
        return [_violation('F1', line, 'f1Spelling')]
    return []


def _run_rule(header, index):
    token = tokens.names('run')[index]
    match = tokens.RUN_LINE.search(header)
    if match:
        if RUN_ID.fullmatch(match.group(1)):
            return []
    else:   # a line that starts with the token and does not have the shape of a run line
        match = re.search('^' + tokens.token_alternation('run'), header, re.MULTILINE)
        if not match:
            return [_violation('F2', None, 'f2Missing', token=token, limit=tokens.HEADER_LIMIT)]
    return [_violation('F2', header.count('\n', 0, match.start()) + 1, 'f2Invalid', token=token)]


def _table_rule(text, index):
    names = tuple(zip(tokens.bare_names('step'), tokens.bare_names('phase')))   # ((Krok, Faza), (Step, Phase))
    found, seen, first_line, filled = [], set(), None, False
    for table in plan_phases.iter_tables(text):
        columns = plan_phases.step_columns(table[0][2], *names)
        if columns is None:
            continue
        first_line = first_line or table[0][0]
        for line, cells, step_id, id_cell, title in plan_phases.step_rows(table, columns):
            if any(_STATE.search(_without_code(cell)) for cell in cells):
                found.append(_violation('F3', line, 'f3State', id=step_id or '—'))
            if not step_id or _only_placeholder(id_cell):
                continue
            if step_id in seen:
                found.append(_violation('F3', line, 'f3Duplicate', id=step_id))
            seen.add(step_id)
            filled = filled or not _only_placeholder(title)
    if not filled:
        found.append(_violation('F3', first_line, 'f3NoTable', step=names[index][0]))
    return found


def _page_difference(steps, page, heading_line):
    """None when the status page reads the steps of the section (`[(line number, id, done)]`), else the line where its reading differs."""
    for index, (number, step_id, done) in enumerate(steps):
        if index >= len(page) or (page[index]['id'], page[index]['done']) != (step_id, done):
            return number
    return heading_line if len(page) > len(steps) else None


def _read_by_the_known_limit(lines, sections, exact_start, page):
    """The limit of F4: an earlier heading that the page takes for the Progress section (it starts with `progress`) holds the steps the page
    shows. The rule of F4 names no such heading, so it is not reported."""
    from .plan_text import STEP_RE
    for start, body in sections:
        if start >= exact_start:
            return False
        if lines[start][3:].strip().lower().startswith('progress'):
            shown = [(step.group('id'), step.group('mark') != ' ') for _number, line, fenced in body if not fenced
                     for step in (STEP_RE.match(line),) if step]
            return shown == [(step['id'], step['done']) for step in page]
    return False


def _progress_rule(text, lines, sections):
    from .plan_text import STEP_RE, parse_progress
    from .status import _ITEM_BOX
    exact = [section for section in sections if lines[section[0]].rstrip() == PROGRESS_HEADING]
    if not exact:
        return [_violation('F4', None, 'f4Missing')]
    heading_line = exact[0][0] + 1
    found = []
    if len(exact) > 1:
        found.append(_violation('F4', exact[1][0] + 1, 'f4Count', count=len(exact)))
    read, unread = [], []   # the steps of every `## Progress` section: `[(line number, id, done, title is filled)]`
    for index, (_start, body) in enumerate(exact):
        for number, line, fenced in body:
            if fenced:
                continue
            step = STEP_RE.match(line)
            if step:
                read.append((index, number, step.group('id'), step.group('mark') != ' ', not _only_placeholder(plan_phases.title_of(step.group('rest')))))
            elif _ITEM_BOX.match(line):
                unread.append(_violation('F4', number, 'f4Line'))
    page = [step for phase in parse_progress(text) for step in phase['steps']]   # what the status page shows
    if not (any(filled for *_rest, filled in read) and any(not _only_placeholder(step['title']) for step in page)):
        found.append(_violation('F4', heading_line, 'f4NoSteps'))
    elif not _read_by_the_known_limit(lines, sections, exact[0][0], page):
        first = [(number, step_id, done) for index, number, step_id, done, _filled in read if index == 0]
        differs = _page_difference(first, page, heading_line)
        if differs is not None:
            found.append(_violation('F4', differs, 'f4Page', seen=len(page), count=len(first)))
    found += unread
    found += [_violation('F4', start + 1, 'f4Heading', section=lines[start][3:])
              for start, _body in sections if start > exact[0][0] and lines[start].rstrip() != PROGRESS_HEADING]
    return found


def _is_content(line, fenced):
    if fenced:   # only inline code keeps `<…>` from being a placeholder, and backticks are literal here; the fence lines are no content
        return not line.lstrip().startswith(_FENCE_MARKS) and _has_text(_PLACEHOLDER.sub('', line))
    return _has_text(without_placeholders(_LIST_MARK.sub('', line, count=1)))


def _section_rule(lines, sections, rule, key, index):
    """F5/F6: a `## ` heading that starts with the name of the section (either language, any case) and has content up to the next `## `."""
    wanted = tuple(name.lower() for name in tokens.names(key))
    matching = [(start, body) for start, body in sections if ' '.join(lines[start][3:].split()).lower().startswith(wanted)]
    heading = tokens.names(key)[index]
    if not matching:
        return [_violation(rule, None, rule.lower() + 'Missing', heading=heading)]
    if any(_is_content(line, fenced) for _start, body in matching for _number, line, fenced in body):
        return []
    start = matching[0][0]
    return [_violation(rule, start + 1, rule.lower() + 'Empty', heading=lines[start][3:])]


def plan_violations(text, lang='pl'):
    """Every violation of F1–F6 in the text of a plan, in rule order: `{'rule', 'line' (from 1, or None), 'key', 'params', 'message'}`.
    `message` is the text of `key` in `lang` (an unsupported language gets Polish)."""
    lang = lang if lang in i18n.SUPPORTED_LANGUAGES else i18n.DEFAULT_LANGUAGE
    index = 1 if lang == 'en' else 0
    lines = file_lines(text)
    fenced = tokens.fenced_lines(lines)
    sections, body = [], None   # `(index of the `## ` line, [(line number, line, in a code block)])`
    first = len(lines)
    for number, line in enumerate(lines):
        if number not in fenced and line.startswith('## '):
            first = min(first, number)
            body = []
            sections.append((number, body))
        elif body is not None:
            body.append((number + 1, line, number in fenced))
    head = text[:tokens.HEADER_LIMIT]
    window = file_lines(head)   # the header as far as the tools read it: without the line that the limit cuts
    if text[tokens.HEADER_LIMIT:tokens.HEADER_LIMIT + 1] not in ('', '\r', '\n') and not head.endswith(('\r', '\n')):
        window = window[:-1]
    header = '\n'.join('' if number in fenced else line for number, line in enumerate(window[:first]))
    found = (_status_rule(header) + _run_rule(header, index) + _table_rule(text, index) + _progress_rule(text, lines, sections)
             + _section_rule(lines, sections, 'F5', 'tests', index) + _section_rule(lines, sections, 'F6', 'version_changelog', index))
    _mask_plan_text(found)
    for item in found:
        item['message'] = i18n.t(lang, item['key'], **item['params'])
    return found
