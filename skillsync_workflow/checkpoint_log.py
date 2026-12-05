"""Readers of `.skillsync/runs/<run-id>/checkpoints.md`: the entries of the log and the step ids of its `in progress` and `done` segments.

Kernel module (`re` and `common.file_lines` only): `test-run` reads the log without the status page. `dashboard` imports every name from
here, so `dashboard.<name>` is the same object."""
import re

from .common import file_lines

STEP_ID = r'[A-Z]{1,3}-?\d+[a-z]?(?:\.\d+[a-z]?)?'  # S1, S2a, A-1 and phase sub-steps F1.2
# `- HH:MM text`; also read: a date before the time, seconds, a zone after a dated time, and a line without the bullet from column 0.
CHECKPOINT_RE = re.compile(r'^(?:(?P<bullet>\s*[-*]\s+))?(?P<date>\d{4}-\d{2}-\d{2}[ T])?(?P<time>\d{1,2}:\d{2})'
                           r'(?::\d{2})?(?(date)(?:Z|[+-]\d{2}:?\d{2})?)\b\s*(?P<text>.*)$')
IN_PROGRESS_RE = re.compile(r'w\s+toku\s*:?\s*(?P<seg>.*)', re.IGNORECASE)   # a segment of `split_segments`: `;` inside brackets is part of it
DONE_RE = re.compile(r'(?<![\w])zrobion[eya]\s*:?\s*(?P<seg>.*)', re.IGNORECASE)
# English keywords: only at the start of a segment and with the colon (prose has "review done: 0", "plugin in progress:"); the Polish ones win everywhere.
IN_PROGRESS_EN_RE = re.compile(r'^\s*in\s+progress\s*:\s*(?P<seg>.*)', re.IGNORECASE)
DONE_EN_RE = re.compile(r'^\s*done\s*:\s*(?P<seg>.*)', re.IGNORECASE)
ID_LIST_RE = re.compile(rf'^\s*(?P<ids>{STEP_ID}(?:(?:\s*(?:[/+&‖]|\|\|)\s*|\s+(?:i|oraz)\s+){STEP_ID})*)(?![\w-])')
ID_FIND_RE = re.compile(rf'(?<![\w-]){STEP_ID}(?![\w-])')


_LOG_FENCE_RE = re.compile(r'`{3,}|~{3,}')   # at column 0 of a line of `checkpoints.md`


def _fence_open(line):
    """The fence (three or more backticks or tildes at column 0) that opens a block on this line, or None; a second triple of the same
    mark on the line makes it an inline span of a log, not a fence."""
    match = _LOG_FENCE_RE.match(line)
    if not match or match.group()[0] * 3 in line[match.end():]:
        return None
    return match.group()


def _fence_closing(line):
    """`(mark, length)` of a line that can close a fence (only one mark, no text after it), else `('', 0)`."""
    bare = line.rstrip()
    match = _LOG_FENCE_RE.match(bare)
    return (bare[0], len(bare)) if match and match.end() == len(bare) else ('', 0)


def _comment_end(lines, index):
    """The line with the `-->` of the HTML comment opened on line `index`, or None: another `<!--` or a fence before it means the
    comment was never closed."""
    for later in range(index, len(lines)):
        line = lines[later]
        if later > index and _fence_open(line):
            return None
        close, again = line.find('-->'), line.find('<!--', 4 if later == index else 0)
        if again != -1 and (close == -1 or again < close):
            return None
        if close != -1:
            return later
    return None


def _quoted_lines(lines):
    """Indexes of the lines inside a CLOSED code fence or HTML comment that opens at column 0 (pasted logs). A fence is closed only by
    the same mark, at least as long as the opening one, with no text after it. A block that is never closed hides nothing: otherwise one
    stray mark would drop the rest of the log without a word."""
    longest = {mark: [0] * (len(lines) + 1) for mark in '`~'}   # the longest closing run from a line on: an unclosed fence is not searched for
    for index in range(len(lines) - 1, -1, -1):
        found, length = _fence_closing(lines[index])
        for mark, runs_ahead in longest.items():
            runs_ahead[index] = max(runs_ahead[index + 1], length if mark == found else 0)
    quoted, index = set(), 0
    while index < len(lines):
        line, end = lines[index], None
        fence = _fence_open(line)
        if fence:
            if longest[fence[0]][index + 1] >= len(fence):
                end = next(later for later in range(index + 1, len(lines))
                           if _fence_closing(lines[later])[0] == fence[0] and _fence_closing(lines[later])[1] >= len(fence))
        elif line.startswith('<!--'):
            end = _comment_end(lines, index)
        if end is None:
            index += 1
        else:
            quoted.update(range(index, end + 1))
            index = end + 1
    return quoted


def _checkpoint_lines(text):
    """`(number, line, match, quoted)` of the lines of `checkpoints.md`. In a quoted block (`_quoted_lines`) only the documented
    `- HH:MM` shape is still an entry, and nothing is reported as unread. A dated line or a line without the bullet starts an entry
    only from column 0."""
    lines = file_lines(text)
    inside = _quoted_lines(lines)
    for index, line in enumerate(lines):
        quoted, match = index in inside, CHECKPOINT_RE.match(line)
        if match and (match.group('date') or not match.group('bullet')) and (quoted or line[:1] in (' ', '\t')):
            match = None
        yield index + 1, line, match, quoted


def parse_checkpoints(text):
    """`RUN=<iso>` and `- HH:MM text` lines (indented lines continue the previous one; the other shapes: `_checkpoint_lines`)."""
    run_start, items = None, []
    for _number, line, match, _quoted in _checkpoint_lines(text):
        stripped = line.strip()
        if stripped.startswith('RUN='):
            run_start = stripped[4:].strip()
            continue
        if match:
            hours, minutes = match.group('time').split(':')
            body = match.group('text').strip()
            if match.group('date') or not match.group('bullet'):
                body = body.lstrip('\u2014\u2013').lstrip()   # `09:15 — text`: the dash only separates; the documented shape stays as it was
            items.append({'time': f'{int(hours):02d}:{minutes}', 'text': body})   # contract: HH:MM
        elif items and stripped and line[:1] in (' ', '\t'):
            items[-1]['text'] += ' ' + stripped
    return run_start, items


def unread_checkpoint_lines(text):
    """Numbers (from 1) of the lines of `checkpoints.md` that `parse_checkpoints` drops: neither an entry, `RUN=`, a continuation of an
    entry, a heading nor quoted text. Their content is nowhere on the status page, so somebody has to say it."""
    unread, started = [], False
    for number, line, match, quoted in _checkpoint_lines(text):
        if match:
            started = True
        elif line.strip() and not quoted and not line.startswith(('RUN=', '#')) and not (started and line[:1] in (' ', '\t')):
            unread.append(number)
    return unread


def split_segments(text):
    """Segments of a checkpoint text: `;` ends a segment only outside brackets (`(`, `[`, `{`), so `w toku: F1.1 (a; b), F1.3`
    stays one segment. A line whose brackets do not balance (an unclosed `(` would swallow the rest of the line) is split at
    every `;`, as before the brackets were honoured."""
    parts = split_top_level(text, ';', balanced=True)
    return parts if parts is not None else text.split(';')


def _first_segment_match(pattern, text):
    for segment in split_segments(text):
        match = pattern.search(segment)
        if match:
            return match
    return None


def _keyword_match(polish, english, text):
    """The Polish keyword in any segment first (as before the English ones existed), else the English one at the start of a segment."""
    return _first_segment_match(polish, text) or _first_segment_match(english, text)


def split_top_level(segment, sep=',', balanced=False):
    parts, depth, buf = [], 0, []
    for char in segment:
        if char in '([{':
            depth += 1
        elif char in ')]}' and depth:
            depth -= 1
        if char == sep and depth == 0:
            parts.append(''.join(buf))
            buf = []
        else:
            buf.append(char)
    parts.append(''.join(buf))
    return None if balanced and depth else parts


def _lead_ids(segment):
    ids = []
    for item in split_top_level(segment):
        lead = ID_LIST_RE.match(item)
        if lead:
            for sid in ID_FIND_RE.findall(lead.group('ids')):
                if sid not in ids:
                    ids.append(sid)
    return ids


def ids_reported_done(text):
    """Ids after "zrobione" (up to `;`): a visual hint only, it does not change the percentage."""
    match = _keyword_match(DONE_RE, DONE_EN_RE, text)
    return _lead_ids(match.group('seg')) if match else []


def ids_in_progress(text):
    """Step ids after "w toku" up to the next `;`, only items that start with an id; None when the phrase is absent."""
    match = _keyword_match(IN_PROGRESS_RE, IN_PROGRESS_EN_RE, text)
    return _lead_ids(match.group('seg')) if match else None
