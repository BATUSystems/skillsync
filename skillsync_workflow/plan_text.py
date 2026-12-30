"""Plan and spec text read without the file system: the header (`parse_header`, `doc_status`, the shared status line parser
`_status_fields`), the `## Progress` steps (`STEP_RE`, `parse_progress`, `plan_progress_lines`, `plan_step_gaps`), the notes of a
checkpoint (`carried_segments`, `report_warnings`) and the review round files. Moved in M3 (CORE-2110-M3) from `dashboard` (and the
status line parser from `status`) so that `workflow` reads plans without importing the status page; `dashboard` and `status`
import these names from here. One reader of a file is here: `spec_status_findings` reads the spec a plan binds with its `Spec:` line
(through `doctext.read_inside`, CORE-2120-SPEC-DRAFT-DOCTOR)."""
from __future__ import annotations

import re
from pathlib import Path

from . import doctext, i18n, plan_phases
from . import protocol_tokens as tokens
from .checkpoint_log import (DONE_EN_RE, DONE_RE, ID_FIND_RE, ID_LIST_RE, IN_PROGRESS_EN_RE, IN_PROGRESS_RE, STEP_ID, _first_segment_match,
                             _keyword_match, _lead_ids, split_top_level)
from .common import file_lines, redact
from .gitread import SHA_RE


# Tolerates older plan styles: `**Status:** done`, `Status: **done**`, `Status: `done``, `- Status:`, `> Status:`,
# YAML front matter `status: done`. Group 1 = raw value line (for statusText), group 2 = first word.
_STATUS = re.compile(r'^(?:[-*>][ \t]+)?(?:\*\*|__)?status(?:\*\*|__)?[ \t]*:[ \t]*(?:(?:\*\*|__)[ \t]*)?'   # one run of spaces, never two side by side
                     r'(?P<raw>[`*_]*(?P<word>in[ \t_-]+progress\b|[A-Za-z_]+)[^\n]*)', re.MULTILINE | re.IGNORECASE)

STATUS_TEXT_MAX = 80



def status_word(match):
    """The status word of a `_STATUS` match, lower case, as the plan statuses spell it: `in progress` and `in-progress` are `in_progress`."""
    return re.sub(r'[ \t-]+', '_', match.group('word').lower())



_STATUS_WINDOW_READ = 8192   # characters masked before the 4000-character window of `_status_fields` is cut (a secret on the cut is whole in this span)



def _status_fields(text, allowed, mask=redact):
    """Return (status, statusText) from the first status line; a word outside `allowed` gives `unknown`. `mask`: `redact`, or the same
    masking with the secrets of the environment read once (a caller with many texts)."""
    window = mask(text[:_STATUS_WINDOW_READ])[:4000]   # masked BEFORE the window is cut and before the markers are stripped (a secret that holds `*` or a backtick)
    match = _STATUS.search(window)
    status = status_word(match) if match else 'unknown'
    status_text = re.sub(r'[`*]', '', match.group('raw')).strip()[:STATUS_TEXT_MAX] if match else None
    return status if status in allowed else 'unknown', mask(status_text) if status_text else None



HEADER_BYTES = 16_000

SILENCE_MIN = 35  # progress report after every step or every 30 min; 35 min of silence on an in_progress plan = signal

STEP_RE = re.compile(rf'^\s*[-*]\s+\[(?P<mark>[ xX])\]\s+(?P<id>{STEP_ID})(?![\w-])\s*(?P<rest>.*)$')

HEADER_RE = re.compile(r'^(?P<key>[^\s:#|>*`-][^:|]{0,40}):\s+(?P<val>\S(?:.*\S)?)\s*$')   # linear: no lazy value before trailing spaces

# "The session waits for a human" in a checkpoint: segment `czeka: <what>` (segments are split by `;`, like
# "zrobione" / "w toku"). The newest checkpoint without `czeka:` clears the banner.
WAIT_RE = re.compile(r'^\s*(?:czeka|waiting)\s*:\s*(?P<seg>.+)', re.IGNORECASE)   # matched against one segment of `split_segments`

WAIT_NONE = {'', '-', '—', 'nic', 'brak', 'nie', 'none', 'n/a', 'nothing', 'no'}

# "The session works until HH:MM" in a checkpoint: segment `eta: <operation> do HH:MM` (like `czeka:`, split by `;`).
ETA_RE = re.compile(r'^\s*eta\s*:\s*(?P<seg>.+)', re.IGNORECASE)

# "A stage is going on now": segment `trwa: <stage key>[, <key>…]` of a checkpoint (a segment of `split_segments`, like `czeka:`).
TRWA_RE = re.compile(r'^\s*(?:trwa|running|ongoing)\s*:\s*(?P<seg>.+)', re.IGNORECASE)

# Who the waiting item is addressed to: suffix `(kto: <role>[ <login>])` of a `czeka:` value.
# linear: a match starts at the first space of a run; neither the name nor the tail has two repeats that share the spaces
WHO_RE = re.compile(r'(?<!\s)\s*\(\s*(?:kto|who)\s*:(?P<who>[^()]*)\)\s*(?:\.\s*)?$', re.IGNORECASE)

SPEC_OPEN = {'draft', 'approved'}  # a spec that may not have a plan yet (act I)



class _AnyStatus:
    """`allowed` for `status._status_fields` that keeps every status word (the dashboard shows the word as written)."""

    def __contains__(self, item):
        return True



ANY_STATUS = _AnyStatus()



def clean_value(value):
    if value is None:
        return None
    return value.strip().strip('`*_ ').strip() or None



def first_token(value):
    value = clean_value(value)
    if not value:
        return None
    return value.split()[0].strip('`*_,;()') or None



def doc_status(text):
    """(status, statusText) of a plan/spec/document: the shared `status._status_fields` parser; no status line = (None, None)."""
    status, status_text = _status_fields(text, ANY_STATUS)
    return (None if status == 'unknown' else status), status_text



def _header_key(name):
    return name.rstrip(':').lower()



HEADER_ALIASES = {_header_key(tokens.names(key)[1]): _header_key(tokens.names(key)[0]) for key in ('prototype', 'handoff')}   # English header keys read as the Polish ones
HEADER_ALIASES[_header_key(tokens.names('run')[1])] = _header_key(tokens.names('run')[0])   # `Run: id (note)` reads like `Przebieg: id (note)`
for _key in ('card', 'release', 'directory', 'branch'):   # `Card:`, `Release:`, `Directory:`, `Branch:` read like `Karta:`, `Wydanie:`, `Katalog:`, `Gałąź:`
    HEADER_ALIASES[_header_key(tokens.names(_key)[1])] = _header_key(tokens.names(_key)[0])
HEADER_ALIASES['date'] = 'data'   # not in the token map yet



def parse_header(text):
    """Title (first `# `) and `Key: value` fields before the first `## ` (English keys `Prototype`, `Date`, `Handoff` are stored
    under the Polish names; the first line of a key wins; the run id is read by `protocol_tokens.RUN_LINE`: `Przebieg:` or `Run:`)."""
    title, fields, head = None, {}, []
    for line in file_lines(text):
        if line.startswith('## '):
            break
        head.append(line)
        if title is None and line.startswith('# '):
            title = line[2:].strip()
            continue
        match = HEADER_RE.match(line)
        if match:
            key = match.group('key').strip().lower()
            fields.setdefault(HEADER_ALIASES.get(key, key), match.group('val').strip())
    run = tokens.RUN_LINE.search('\n'.join(head))
    if run and run.group(1):
        # The first line of the key wins, as for every other header field: `RUN_LINE` only normalizes the same id (backticks) or fills a gap.
        first = fields.get('przebieg')
        if first is None or first.strip().strip('`') == run.group(1):
            fields['przebieg'] = run.group(1)
    return title, fields



def parse_progress(text, lang='pl'):
    """`## Progress`: phases `### …` and steps `- [ ] ID Title` / `- [x] ID Title — sha`; code blocks are skipped."""
    phases, current, in_progress, in_fence = [], None, False, False
    for line in file_lines(text):
        if line.lstrip().startswith(('```', '~~~')):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if line.startswith('## '):
            if in_progress:
                break
            in_progress = line[3:].strip().lower().startswith('progress')
            continue
        if not in_progress:
            continue
        if line.startswith('### '):
            current = {'name': line[4:].strip(), 'steps': []}
            phases.append(current)
            continue
        match = STEP_RE.match(line)
        if not match:
            continue
        if current is None:
            current = {'name': i18n.t(lang, 'srv.phase.steps'), 'steps': []}
            phases.append(current)
        rest = match.group('rest').strip()
        title, note = rest, ''
        for sep in (' — ', ' -- ', ' – '):
            if sep in rest:
                title, note = rest.split(sep, 1)
                break
        token = note.strip().split()[0].strip(',;()') if note.strip() else ''
        is_test = plan_phases.has_test_mark(title)
        current['steps'].append({'id': match.group('id'), 'title': plan_phases.strip_test_mark(title) if is_test else title.strip(),
                                 'done': match.group('mark') != ' ', 'note': note.strip(), 'sha': token if SHA_RE.match(token) else None,
                                 **({'test': True} if is_test else {})})
    return [phase for phase in phases if phase['steps']]



def unclosed_bracket_start(text):
    """Index of the outermost opening bracket that is never closed, None when the brackets balance. Counts like `split_top_level`
    (any closing bracket closes the innermost open one, a closing bracket at depth 0 is ignored), so the answer is not None exactly
    when `split_segments` falls back to every `;`."""
    stack = []
    for index, char in enumerate(text):
        if char in '([{':
            stack.append(index)
        elif char in ')]}' and stack:
            stack.pop()
    return stack[0] if stack else None



PARSE_WARNING_FRAGMENT = 80

NO_ITEMS = {'', '-', '—', 'nic', 'brak', 'nie', 'żadne', 'żaden', 'none', 'no', 'n/a', 'nothing'}



def report_warnings(text):
    """Pieces of the `w toku` / `zrobione` lists of one checkpoint text that the id reading skips: `[{segment, segmentCode, fragment, reason}]`.
    `segmentCode` (`report`, `in-progress`, `done`) is the language-neutral name of `segment`; `segment` stays as it was (status contract).
    `no-step-id`: an element without a step id at its start; `later-id`: an element that starts with an id and names another one
    further on outside brackets (only the leading ids count). The skip stays (no guessing from descriptions); the warning makes it visible.
    `unbalanced-bracket` (segment `raport`): the text has an opening bracket that is never closed, so `split_segments` falls back to every `;`
    and a step id after such a `;` is lost without any other trace; the fragment starts at the element that holds the unclosed bracket."""
    found = []
    unbalanced = unclosed_bracket_start(text) is not None   # decided on the text as written
    text = redact(text)   # the WHOLE text is masked before anything is cut out of it: a key before the cut (`password: x (a; F1.2`) must still mask its value
    if unbalanced:
        opener = unclosed_bracket_start(text)   # the masking can remove brackets that were part of a secret: then the fragment starts at the beginning
        start = 0 if opener is None else max(text.rfind(sep, 0, opener) for sep in ';,:') + 1   # the element that holds the bracket
        found.append({'segment': 'raport', 'segmentCode': 'report', 'fragment': ' '.join(text[start:].split())[:PARSE_WARNING_FRAGMENT], 'reason': 'unbalanced-bracket'})
    for label, code, pattern, english in (('w toku', 'in-progress', IN_PROGRESS_RE, IN_PROGRESS_EN_RE), ('zrobione', 'done', DONE_RE, DONE_EN_RE)):
        match = _keyword_match(pattern, english, text)
        if not match:
            continue
        for item in split_top_level(match.group('seg')):
            piece = ' '.join(item.split())
            if piece.rstrip('.').lower() in NO_ITEMS:
                continue
            lead = ID_LIST_RE.match(item)
            if not lead:
                reason = 'no-step-id'
            elif ID_FIND_RE.search(_without_brackets(item[lead.end():])):
                reason = 'later-id'
            else:
                continue
            found.append({'segment': label, 'segmentCode': code, 'fragment': piece[:PARSE_WARNING_FRAGMENT], 'reason': reason})
    return found



PLAN_SECTION_RE = re.compile(r'^##\s+(?P<name>Progress|Kroki|Steps)\b', re.IGNORECASE)   # the section of the step lines of a plan (older plans: `Kroki`/`Steps`)

PLAN_CHECKBOX_RE = re.compile(r'^\s*[-*]\s+\[(?P<mark>[ xX])\]\s+(?P<rest>\S.*)$')

STEP_GAP_FRAGMENT = 80

_LOOKS_DOTTED_RE = re.compile(r'^(?P<letters>[A-Za-z]{1,3})[._](?P<digits>\d+[a-z]?(?:\.\d+[a-z]?)?)$')

_LOOKS_LOWER_RE = re.compile(r'^(?P<letters>[a-z]{1,3})-?(?P<digits>\d+[a-z]?(?:\.\d+[a-z]?)?)$')

STEP_ID_GRAMMAR = 'a step id is 1-3 capital letters, an optional `-` and digits, with an optional `.sub-step` (`S1`, `A-2`, `F1.2`)'



def plan_progress_lines(text):
    """`[(phase, line)]` of the lines of the step section of a plan outside code fences: the first `## Progress` that has a check box,
    else the first `## Kroki`/`## Steps` (older plans; a table of steps under that heading may precede `## Progress`), else the first
    `## Progress`. `phase` is the text of the last `###` heading ('' before the first). The one reader of the section for `plan-fresh`
    and the step id warnings (the status page has its own loop, `parse_progress`, which reads `## Progress` only)."""
    sections, current, fence = [], None, False   # sections: `(is_progress, [(phase, line)])` in the order of the plan
    phase = ''
    for line in file_lines(text):
        if line.lstrip().startswith(('```', '~~~')):
            fence = not fence
            continue
        if fence:
            continue
        if line.startswith('## '):
            match = PLAN_SECTION_RE.match(line)
            current, phase = None, ''
            if match:
                current = []
                sections.append((match.group('name').lower() == 'progress', current))
            continue
        if current is None:
            continue
        if line.startswith('### '):
            phase = line[4:].strip()
            continue
        current.append((phase, line))
    progress = [lines for is_progress, lines in sections if is_progress]
    older = [lines for is_progress, lines in sections if not is_progress]
    with_boxes = [lines for lines in progress if any(PLAN_CHECKBOX_RE.match(line) for _phase, line in lines)]
    return (with_boxes or older or progress or [[]])[0]



def step_id_hint(kind, token=''):
    """One English sentence with the correct way to write a step id (or a checkpoint element). `kind`: `dotted` (`FT.1`), `lower` (`ft1`),
    `grammar` (any other id-like start of a plan step line), `no-step-id` and `later-id` (elements of a checkpoint list)."""
    if kind == 'dotted':
        match = _LOOKS_DOTTED_RE.match(token)
        letters, digits = (match.group('letters').upper(), match.group('digits')) if match else ('FT', '1')
        return f'write `{token}` as `{letters}{digits}` or `{letters}-{digits}`: {STEP_ID_GRAMMAR}'
    if kind == 'lower':
        return f'write `{token}` in capital letters (`{token.upper()}`): {STEP_ID_GRAMMAR}'
    if kind == 'no-step-id':
        return 'start the element with a step id and put rounds and abbreviations in brackets: `F1.2 (R1)` or `F1.2 (round 1)`, `F1.2 (K2)`'
    if kind == 'later-id':
        return 'keep one step id at the start of the element and move the second id into brackets: `F1.2 (K2)`'
    return STEP_ID_GRAMMAR



def _step_lead(rest):
    """The word a plan step line starts with: a bold span (`**Step 1**`) or the first token, stripped of markup."""
    bold = re.match(r'\*\*(?P<lead>[^*]+)\*\*', rest)
    lead = bold.group('lead') if bold else rest.split(None, 1)[0]
    return lead.strip('*`_:()[]., ')



def plan_step_gaps(text):
    """`[{token, fragment, hint}]`: check-box lines of the step section of a plan that the id reading (`STEP_RE`) skips, so the step is
    missing for the status page and for `plan-fresh`. Only lines whose lead (a bold span or the first token) holds a digit count: it is
    an attempt at a step id (`FT.1`, `1`, `0.1`, `**Step 1**`). Plain sentences (`- [ ] Write the tests`) and letter-only ids (`- [ ] A foo`)
    are never reported: they are lists of points, not steps. The fragment is masked by `redact` and cut to 80 characters."""
    found = []
    for _phase, line in plan_progress_lines(text):
        match = PLAN_CHECKBOX_RE.match(line)
        if not match or STEP_RE.match(line):
            continue
        token = _step_lead(match.group('rest'))
        if not token or not any(char.isdigit() for char in token):
            continue
        if _LOOKS_DOTTED_RE.match(token):
            kind = 'dotted'
        elif _LOOKS_LOWER_RE.match(token):
            kind = 'lower'
        else:
            kind = 'grammar'
        fragment = ' '.join(redact(line.strip()).split())[:STEP_GAP_FRAGMENT]
        found.append({'token': redact(token)[:STEP_GAP_FRAGMENT], 'fragment': fragment, 'hint': step_id_hint(kind, token)})
    return found



def _without_brackets(text):
    out, depth = [], 0
    for char in text:
        if char in '([{':
            depth += 1
        elif char in ')]}' and depth:
            depth -= 1
        elif not depth:
            out.append(char)
    return ''.join(out)



_CARRY_DONE_RE = re.compile(r'(?<![\w])(?:zrobion[eya]|done\s*:)', re.IGNORECASE)   # a word that must not go on to the next line

_DASHES = ('-', '–', '—')



def _without_done_brackets(value):
    """`value` (with balanced brackets) without the outermost bracket groups that name a done report."""
    out, depth, start, last = [], 0, 0, 0
    for index, char in enumerate(value):
        if char in '([{':
            if not depth:
                start = index
            depth += 1
        elif char in ')]}' and depth:
            depth -= 1
            if not depth and _CARRY_DONE_RE.search(value[start:index + 1]):
                out.append(value[last:start].rstrip())
                last = index + 1
    return ''.join(out) + value[last:]



def _carried_value(value):
    """The value of a segment that goes on to the next line; '' for the "nothing" values. A bracket that is never closed is cut off with
    what follows it (it would be copied from line to line). A done report is left out, so that it does not count again: the bracket that
    names it, else the rest of its comma element from the word on. The other elements and a `(kto: ...)` suffix stay."""
    opener = unclosed_bracket_start(value)
    cut = opener is not None
    if cut:
        value = value[:opener]
    if _CARRY_DONE_RE.search(value):
        who = WHO_RE.search(value)
        suffix = value[who.start():].strip() if who and not _CARRY_DONE_RE.search(who.group()) else ''
        value = _without_done_brackets(value[:who.start()] if suffix else value)
        kept = []
        for item in split_top_level(value):
            found = _CARRY_DONE_RE.search(item)
            if found:
                item = item[:found.start()]
                cut = True
            kept.append(item.strip())
        value = ', '.join(item for item in kept if item)
        value = ' '.join(part for part in (value, suffix) if part) if value else ''
    if cut:
        value = value.rstrip(' ,;:.([{-–—|‖/+&')
    value = value.strip()
    return '' if value.rstrip('.').lower() in NO_ITEMS | WAIT_NONE | {'–'} else value



def _without_step(value, step):
    """A `w toku` list without exactly this step id (a phase or a sub-step of it stays); '' when no id is left."""
    kept = []
    for item in split_top_level(value):
        lead = ID_LIST_RE.match(item)
        ids = ID_FIND_RE.findall(lead.group('ids')) if lead else []
        if step not in ids:
            kept.append(item.strip())
            continue
        rest = [sid for sid in ids if sid != step]
        if rest:
            kept.append(' \u2016 '.join(rest) + item[lead.end():].rstrip())
    left = ', '.join(item for item in kept if item)
    return left if _lead_ids(left) else ''



def carried_segments(previous, note, passed_step=None):
    """Segments of the previous checkpoint text that a new line `note` takes over (`checkpoint --note`): `w toku:`, `czeka:`, `eta:` and
    `trwa:`, each only when the note has no segment of that kind. `w toku` goes on only with step ids or as `-`; of the others the values
    of "nothing" are not carried. `zrobione:` never is (`_carried_value`). With `passed_step` (a PASS record) exactly that id leaves the
    `w toku` list, which becomes `-` when no id is left; when the id was in that list, `eta:` is not carried either (the list changes, so
    the old term would become an estimate of the next step)."""
    carried = []
    others = (WAIT_RE, ETA_RE, TRWA_RE)
    in_progress = (IN_PROGRESS_RE, IN_PROGRESS_EN_RE)
    listed = _keyword_match(*in_progress, previous)
    if listed and not any(pattern.match(listed.string) for pattern in others) and passed_step in _lead_ids(_carried_value(listed.group('seg'))):
        others_carried = (WAIT_RE, TRWA_RE)
    else:
        others_carried = others
    for patterns in (in_progress, *((pattern,) for pattern in others_carried)):
        if any(_first_segment_match(pattern, note) for pattern in patterns):
            continue
        match = _keyword_match(*patterns, previous) if patterns is in_progress else _first_segment_match(patterns[0], previous)
        if not match or (patterns is in_progress and any(pattern.match(match.string) for pattern in others)):
            continue   # `w toku` inside a `czeka:` segment is a part of that segment
        head = match.group(0)[:match.start('seg') - match.start()].strip().rstrip(':').rstrip()
        value = _carried_value(match.group('seg'))
        if patterns is in_progress:
            if match.group('seg').strip().rstrip('.') in _DASHES:
                value = '-'
            elif not _lead_ids(value):
                continue   # prose such as "the push is in progress" is no list of steps
            elif passed_step in _lead_ids(value):
                value = _without_step(value, passed_step) or '-'
        elif not value:
            continue
        carried.append(f'{head}: {value}')
    return carried



_REVIEW_ROUND = {
    'spec': re.compile(r'spec-review(?:-[a-z0-9.]+)*-r?\d+\.md'),
    'plan': re.compile(r'plan-review(?:-[a-z0-9.]+)*-r?\d+\.md'),
    'code': re.compile(r'(?:code-review(?:-[a-z0-9.]+)*-r?\d+|final-review(?:-[a-z0-9.]+)*(?:-r?\d+)?)\.md'),
}

_DECISIONS = re.compile(r'(?:^|-)(?:decisions|decyzje)(?:-|\.|$)')



def review_rounds(names, kind):
    """Review rounds of `kind` (`spec`, `plan`, `code`): only a frozen report `<step>-N.md` (`.md`, a number at the end, optionally
    `rN`; legacy `final-review[-<word>...][-N].md` counts as code) is a round. A name with a `decisions`/`decyzje` segment
    anywhere, `.log`, `.json` and other files next to the report are not."""
    pattern = _REVIEW_ROUND[kind]
    return sum(1 for name in names if pattern.fullmatch(name) and not _DECISIONS.search(name))


# CORE-2120-SPEC-DRAFT-DOCTOR: the status of the spec a plan binds with its `Spec:` line (`doctor`, `checkpoint --final`). Read only.
# The `Spec:` line readers and the spec status words live here; `status` imports them (one definition for `doctor`, `status` and `quality`).
SPEC_LINE = re.compile(r'^Spec:(.*)$', re.MULTILINE)
SPEC_FULL = re.compile(r'^Spec:[ \t]*`?([^\s`]*)`?[ \t\r]*$')
SPEC_STATUSES = ('draft', 'approved', 'implemented', 'superseded')
_SPEC_CLOSED = ('implemented', 'superseded')
_SPEC_PAST_GO = ('approved', 'implemented', 'superseded')
SPEC_MAX_BYTES = 512 * 1024



def _spec_path_ok(name):
    """True for exactly `docs/specs/<file>.md` (not README.md): relative, `/` only, no `..`, nothing below another directory."""
    if not name or '\\' in name or ':' in name or name.startswith('/'):
        return False
    parts = name.split('/')
    return (len(parts) == 3 and parts[:2] == ['docs', 'specs'] and parts[2].endswith('.md') and parts[2] != '.md'
            and parts[2].lower() != 'readme.md')



def spec_status_findings(plan_root, label, text, closing=False):
    """Warnings (English strings) about the spec of one plan: `spec-not-implemented` for a `done` plan whose spec is neither `implemented` nor
    `superseded` (with `closing`: the closing of the run, whatever the plan status, for a spec still `draft`), `spec-unreadable` for a `Spec:` line
    that is not one `docs/specs/<file>.md` path or a spec that cannot be read or has no known status. A plan without a `Spec:` line gives nothing.
    `plan_root` is the directory above `docs/plans` of the plan (the project, or the plan repository of a plan registered outside it): the spec is
    read below it through `doctext.read_inside` (no link on the way, a byte limit); a rejected path is never read and never echoed."""
    lines = SPEC_LINE.findall(tokens.plan_header(text))
    if not lines:
        return []
    match = _STATUS.search(text[:4000])
    if not closing and (status_word(match) if match else '') != 'done':
        return []
    if len(lines) > 1:
        return [f'Plan {label} has more than one `Spec:` line, so its spec status is not checked (spec-unreadable)']
    value = SPEC_FULL.match('Spec:' + lines[0])
    name = value.group(1) if value else ''
    if not _spec_path_ok(name):
        return [f'Plan {label}: the `Spec:` line is not one docs/specs/<file>.md path, so its spec status is not checked (spec-unreadable)']
    try:
        data = doctext.read_inside(plan_root, Path(plan_root).joinpath(*name.split('/')), SPEC_MAX_BYTES + 1)
    except OSError:
        return [f'Plan {label}: spec {name} cannot be read (missing, not a regular file or a link on the way) (spec-unreadable)']
    if len(data) > SPEC_MAX_BYTES:
        return [f'Plan {label}: spec {name} is larger than {SPEC_MAX_BYTES} bytes, so its status is not checked (spec-unreadable)']
    word, _text = _status_fields(data.decode('utf-8', 'replace').replace('\r\n', '\n'), SPEC_STATUSES)
    if word not in SPEC_STATUSES:
        return [f'Plan {label}: spec {name} has no status line with a known spec status (spec-unreadable)']
    if closing:
        if word in _SPEC_PAST_GO:
            return []
        return [f'Plan {label}: spec {name} is still {word} (spec-not-implemented); GO plan sets `Status: approved` in the spec, '
                'closing the plan sets `Status: implemented`']
    if word in _SPEC_CLOSED:
        return []
    return [f'Plan {label} is done but its spec {name} is still {word} (spec-not-implemented); set `Status: implemented` in the spec']
