"""Project status for IDE integrations (read-only: plans with progress, specs, FRD files, run checkpoints, claims, and `plan check`, the
format check of one plan) and the only write operations: `plan new`, which creates one plan file from a template and never overwrites,
`plan approve|archive|unarchive|abandon` and `spec approve`, which rewrite a single Status line, and `approvals record`, which appends one
consent entry to `.skillsync/runs/<run-id>/approvals.jsonl`."""
import functools
import hashlib
from datetime import date, datetime, timezone
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import sys
import tempfile
import time
import unicodedata
import yaml

from .common import WriteRefused, add_project_arguments, append_line, decode_text, file_lines, plan_section, read_project, redact, secrets_scope, write_all
from .delivery_mode import delivery_info
from . import boundary, oserrors
from . import i18n
from . import plan_format
from .plan_text import STATUS_TEXT_MAX, _STATUS, _STATUS_WINDOW_READ, _status_fields, status_word  # noqa: F401 (moved in M3; the readers of this module use these names)
from .plan_text import SPEC_FULL, SPEC_LINE, SPEC_STATUSES  # noqa: F401 (moved in CORE-2120-SPEC-DRAFT-DOCTOR; the readers of this module use these names)
from . import protocol_tokens as tokens
from . import plan_closure
from .layers import add_layer_argument
from .storage import read_json
from .pathfmt import posix

SCHEMA = 1
PLAN_STATUSES = ('draft', 'approved', 'in_progress', 'done', 'archived')
CLOSED_PLAN_STATUSES = ('done', 'archived')   # `status --open-plan` passes these by; `CLOSED` of the session start hook holds the same plan words
MAX_PLANS = 200
MAX_DOCS = 200
MAX_PLAN_BYTES = 512 * 1024
_TITLE = re.compile(r'^#\s+(\S(?:.*\S)?|[^\n])', re.MULTILINE)   # linear; a title of spaces only stays one space
_STEP = re.compile(r'^\s*-\s\[([ xX])\]\s+\S', re.MULTILINE)
# A checkbox line of the `## Progress` section of an `approved` plan (`finished_work`): every list marker, also in a quote; matched per line.
_ITEM_BOX = re.compile(r'^\s*(?:>\s*)*(?:[-*+]|\d+[.)])\s+\[([^\]\n]?)\](?=\s|$)')
_ACCEPTANCE_STEP = re.compile(r'^\s*-\s\[[ xX]\]\s+' + tokens.ACCEPTANCE_PATTERN, re.MULTILINE | re.IGNORECASE)
ACCEPTANCE_WORDS = {'pr': 'READY', 'direct': 'CP'}   # the closing consent word of a delivery mode: it is also the acceptance
PLAN_SUMMARY = tokens.names('summary')[0]
PLAN_SUMMARY_HEADINGS = tokens.names('summary')   # the heading in a Polish and in an English plan
SUMMARY_MAX_LINES = 40
SUMMARY_MAX_CHARS = 4000
_PR = re.compile(r'^PR:\s*#(\d+)\s*\(link:\s*(\S+?)\)\s*$', re.MULTILINE)
_TICKET = re.compile(r'^Ticket:\s*([A-Z][A-Z0-9_]+-\d+)\s*\(link:\s*(\S+?)\)\s*$', re.MULTILINE)
_SPEC_PLAN_LINE = re.compile(r'^Plan:.*$', re.MULTILINE)
_SPEC_PLAN_FULL = re.compile(r'^Plan:[ \t]*`?([^\s`]*)`?[ \t\r]*$')


def _iso(value):
    return datetime.fromtimestamp(value, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _section_marks(text, heading):
    match = re.search(heading, text, re.MULTILINE)
    if not match:
        return []
    rest = text[match.end():]
    end = re.search(r'^##\s+\S', rest, re.MULTILINE)
    return _STEP.findall(rest[:end.start()] if end else rest)


def _progress(text):
    """Return {'total', 'done'} from the `## Progress` section; older plans without it fall back to a checklist
    in `## Kroki` / `## Steps`. None when neither section has checklist steps."""
    marks = (_section_marks(text, r'^##\s+Progress\s*$')
             or _section_marks(text, r'^##\s+(?:Kroki|Steps)\b[^\n]*$'))
    return {'total': len(marks), 'done': sum(1 for mark in marks if mark in 'xX')} if marks else None


@functools.lru_cache(maxsize=None)
def _act_step():
    """A Progress item (without `**`, trimmed) that describes act I or II of the pipeline, not the work of the plan. The step id is the
    grammar of the run log, kept in the kernel."""
    from .checkpoint_log import STEP_ID
    return re.compile(rf'^(?:(?:{STEP_ID})(?:[ \t]*[:.—–-])?[ \t]+)?(?i:akt|act)[ \t]+I{{1,2}}(?=$|[ \t]*[:(])|^A-I{{1,2}}(?=$|[ \t:(])')


def finished_work(text):
    """True when the work of a plan is checked off whatever its status says: outside code blocks `## Progress` (no `## Kroki`/`## Steps`
    fallback) has items, every box is `[x]`/`[X]` and at least one item is not an act step. An unclosed code block is never finished."""
    if tokens.unclosed_fence(text):
        return False
    outside = tokens.mask_fenced(text)
    heading = re.search(r'^##\s+Progress\s*$', outside, re.MULTILINE)
    if not heading:
        return False
    rest = outside[heading.end():]
    end = re.search(r'^##\s+\S', rest, re.MULTILINE)
    lines = file_lines(rest[:end.start()] if end else rest)
    items = [(match.group(1), line[match.end():]) for line in lines for match in (_ITEM_BOX.match(line),) if match]
    if not items or any(mark not in ('x', 'X') for mark, _title in items):
        return False
    return any(not _act_step().match(title.replace('**', '').strip()) for _mark, title in items)


def _message(error, limit):
    """Text of an error for a report: masked as a whole first, then whitespace is collapsed and the text cut."""
    return ' '.join(redact(oserrors.describe(error, paths=True)).split())[:limit]


def unknown_status_warning(text):
    """A warning (English text) when the plan has a `Status:` line whose word is not a plan status, else None. The word is read as written
    (`Status: w toku` is `unknown`, not a silent `w`); a plan without a `Status:` line is not warned about here (`unknown` stays as it is)."""
    window = redact(text[:_STATUS_WINDOW_READ])[:4000]
    match = _STATUS.search(window)
    if not match or status_word(match) in PLAN_STATUSES:
        return None
    shown = re.sub(r'[`*]', '', match.group('raw')).strip()[:STATUS_TEXT_MAX]
    return f'Unknown plan status {redact(shown)!r}: the status word must be one of {", ".join(PLAN_STATUSES)} (a note may follow it in parentheses)'


def _doc_shape(name, folder):
    """True when `name` is exactly `docs/<folder>/<file>.md`, without README.md."""
    parts = PurePosixPath(name).parts
    return (len(parts) == 3 and parts[:2] == ('docs', folder) and str(PurePosixPath(name)) == name and '\\' not in name
            and name.endswith('.md') and parts[2] != '.md' and parts[2].lower() != 'readme.md')


def is_spec_path(name):
    return _doc_shape(name, 'specs')


# Only the plan header binds the spec, so a `Spec:` line further down (a review summary in the result) is not a second
# `Spec:` line; the header is the one every plan token reader uses.
plan_header = tokens.plan_header


def _plan_spec(text):
    """Path from the only `Spec:` line of the plan header when it has the spec shape, otherwise None."""
    lines = SPEC_LINE.findall(plan_header(text))
    match = SPEC_FULL.match('Spec:' + lines[0]) if len(lines) == 1 else None
    return match.group(1) if match and is_spec_path(match.group(1)) else None


PRE_IMPLEMENT_VERDICTS = ('READY', 'NEEDS_CHANGES', 'BLOCKED')  # od najlepszego do najgorszego
_PRE_HEADING = re.compile(r'^(?P<hashes>#{1,6})[ \t]+(?P<title>(?:.*[^ \t\n])?)[ \t]*$', re.MULTILINE)   # linear
# Pusta treść: pierwsza niepusta linia (bez znaczników) to samo „nie dotyczy” (po nim koniec linii albo . - – — : , ;), samo
# TODO/TBD/n/a (po nim koniec linii, kropka albo dwukropek) albo same myślniki; „Todo-lista” i „Nie dotyczy starych” to treść.
_PRE_TAIL = '*_` \t\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029'   # what the end of a line may carry: markup and white space, also the separators that no longer cut a line
_PRE_EMPTY_BODY = re.compile(r'(?:(?:nie[ \t]+dotyczy|not[ \t]+applicable)(?:[ \t]*$|[ \t]*[.\-–—:,;])|(?:todo|tbd|n/a)(?:[ \t]*$|[ \t]*[.:])|[-–—]+[ \t]*$)',
                             re.IGNORECASE)
_PRE_VERDICT = re.compile(r'^[*_`]*' + tokens.token_alternation('verdict')
                          + r'[*_` \t]*(?P<word>READY|NEEDS_CHANGES|BLOCKED)[*_`. \t]*$')
PRE_REPORT_GLOB = 'pre-implement*.md'
_PRE_SUPERSEDES = re.compile(r'^[*_`]*' + tokens.token_alternation('supersedes') + r'[*_` \t]*(?P<name>[^\s*_`](?:[^\s]*[^\s*_`])?)[*_` \t]*$')
_PRE_REPORT_NAME = re.compile(r'pre-implement[^/\\\s]*\.md')
PRE_HEADER_LINES = 20   # the line `Zastępuje:` is looked for among the first non-empty lines of a report only
MAX_PRE_REPORT_BYTES = 256 * 1024


def _read_text_safe(path, limit=MAX_PLAN_BYTES, root=None):
    """Text of a regular file within `limit` bytes, otherwise None (never raises on I/O or decoding). Symlinks are refused,
    also in the directories between `root` (when given) and the file."""
    try:
        path = Path(path)
        chain = [path]
        if root is not None:
            relative = path.relative_to(root)
            chain = [Path(root).joinpath(*relative.parts[:i]) for i in range(1, len(relative.parts) + 1)]
        if any(item.is_symlink() for item in chain) or not path.is_file() or path.stat().st_size > limit:
            return None
        return decode_text(path.read_bytes(), strict=True)
    except (OSError, ValueError, UnicodeDecodeError):
        return None


def pre_implement_sections(spec_text):
    """Headings (any level) naming a risk (`tokens.risk_section_title`: Kontrakty/Migracja/Dane, Contracts/Migration/Data) whose body is not empty and not „nie dotyczy”/TODO/TBD/n/a/-.
    The body ends at the nearest heading of the same or a higher level (subsections belong to it)."""
    marks = list(_PRE_HEADING.finditer(spec_text))
    found = []
    for index, mark in enumerate(marks):
        title = mark.group('title').strip()
        if not tokens.risk_section_title(title):
            continue
        level = len(mark.group('hashes'))
        end = next((later.start() for later in marks[index + 1:] if len(later.group('hashes')) <= level), len(spec_text))
        body = spec_text[mark.end():end]
        lines = [re.sub(r'^[*_`>\s]+', '', line).rstrip(_PRE_TAIL) for line in file_lines(body)]
        lines = [line for line in lines if line.strip()]
        # a heading-only subsection (no text under it) does not make the section non-empty
        content = [line for line in lines if not _PRE_HEADING.match(line)]
        if content and not _PRE_EMPTY_BODY.match(content[0]):
            found.append(title)
    return found


def _natural_key(name):
    return [int(part) if part.isdigit() else part for part in re.split(r'(\d+)', name)]


def _pre_implement_rows(root, run_id):
    """[(name, verdict, targets)] of valid `pre-implement*.md` files directly in `.skillsync/runs/<run-id>/` (no symlinks), by name.
    `targets` are the names after `Zastępuje:`/`Supersedes:` among the first non-empty lines of the report (a name that cannot be a report is dropped)."""
    base = Path(root) / '.skillsync'
    directory = base / 'runs' / run_id
    try:
        if base.is_symlink() or (base / 'runs').is_symlink() or directory.is_symlink() or not directory.is_dir():
            return []
        names = sorted(path for path in directory.glob(PRE_REPORT_GLOB))
    except OSError:
        return []
    rows = []
    for path in names:
        text = _read_text_safe(path, MAX_PRE_REPORT_BYTES)
        lines = [line.strip() for line in file_lines(text or '') if line.strip()][:PRE_HEADER_LINES]
        match = _PRE_VERDICT.match(lines[0]) if lines else None
        if not match:
            continue
        targets = []
        for line in lines[1:]:
            found = _PRE_SUPERSEDES.match(line)
            name = found.group('name') if found else None
            if name and _PRE_REPORT_NAME.fullmatch(name) and '..' not in name and name not in targets:
                targets.append(name)
        rows.append((path.name, match.group('word'), targets))
    return rows


def _pre_implement_reports(root, run_id):
    """[(name, verdict)] of the valid reports (see `_pre_implement_rows`), superseded ones included. The state reads `_pre_implement_rows`; this form is kept for the tests of the verdict line."""
    return [(name, verdict) for name, verdict, _ in _pre_implement_rows(root, run_id)]


def unsuperseded_reports(rows):
    """The rows `(name, verdict, targets)` that still count: a report named by `Zastępuje:` of another one does not. Pure (no I/O).
    A target that is not among the rows and a report that names itself are ignored; so is every edge of a cycle (A names B and B names A, also a longer
    one): all reports of a cycle count as if there were no lines (fail-safe). A chain (A names B, B names C) leaves A only."""
    names = {name for name, _, _ in rows}
    edges = {name: [target for target in targets if target in names and target != name] for name, _, targets in rows}

    reach = {}   # the reports a report leads to, one walk per report (not one per edge)
    for start in edges:
        seen, stack = set(), list(edges[start])
        while stack:
            node = stack.pop()
            if node not in seen:
                seen.add(node)
                stack.extend(edges[node])
        reach[start] = seen
    replaced = {target for name, targets in edges.items() for target in targets if name not in reach[target]}   # an edge in a cycle: the target leads back
    return [row for row in rows if row[0] not in replaced]


def pre_implement_state(root, spec_rel, plan_text, status, lang='en'):
    """State of the `pre-implement` gate for a spec: {required, sections, run, report, verdict, warning}, or None when the
    spec file is unreadable. The warning (a string or None) is computed only for plans being prepared or in progress."""
    root = Path(root)
    spec_text = _read_text_safe(root / spec_rel, root=root)
    if spec_text is None:
        return None
    from .quality import _RUN_ID  # lazy: quality imports this module
    sections = pre_implement_sections(spec_text)
    required = bool(sections)
    run_match = tokens.RUN_LINE.search(plan_text) if plan_text else None
    run = run_match.group(1) if run_match and _RUN_ID.fullmatch(run_match.group(1)) else None
    reports = unsuperseded_reports(_pre_implement_rows(root, run)) if run else []
    worst = max(reports, key=lambda item: (PRE_IMPLEMENT_VERDICTS.index(item[1]), _natural_key(item[0]))) if reports else None
    report = f'.skillsync/runs/{run}/{worst[0]}' if worst else None
    verdict = worst[1] if worst else None
    warning = None
    if status in ('draft', 'approved', 'in_progress'):
        if verdict in ('NEEDS_CHANGES', 'BLOCKED'):
            warning = i18n.t(lang, 'srv.status.preVerdict', verdict=verdict, report=report)
        elif required and not reports:
            if run is None:
                warning = i18n.t(lang, 'srv.status.noPreNoRun', sections=', '.join(sections))
            else:
                warning = i18n.t(lang, 'srv.status.noPre', sections=', '.join(sections), run=run)
    return {'required': required, 'sections': sections, 'run': run, 'report': report, 'verdict': verdict, 'warning': warning}


def plan_summary(text):
    """The `## Streszczenie dla człowieka` section as plain text for the status page: heading markers removed, at most 40 lines and
    4000 characters (a cut one ends with `…`); None when the section is absent or empty."""
    body = plan_section(redact(text), tokens.names('summary'))   # the whole plan is masked before the section is taken, trimmed and cut
    if not body:
        return None
    lines, fence = [], None
    for line in file_lines(body):
        marker = re.match(r'^\s*(```+|~~~+)', line)
        if marker:
            fence = None if fence == marker.group(1)[0] else (fence or marker.group(1)[0])
        lines.append(line.rstrip() if fence or marker else re.sub(r'^\s*#{1,6}\s+', '', line).rstrip())   # a code block stays as written
    cut = len(lines) > SUMMARY_MAX_LINES
    result = '\n'.join(lines[:SUMMARY_MAX_LINES]).strip()
    if len(result) > SUMMARY_MAX_CHARS:
        result, cut = result[:SUMMARY_MAX_CHARS].rstrip(), True
    return redact(result + ('…' if cut else '')) or None


def has_acceptance_step(status, text):
    """A closed plan (`done`) whose `## Progress` has the human acceptance step (`Odbiór`)."""
    section = plan_section(text, 'Progress') if status == 'done' else None
    return bool(section) and bool(_ACCEPTANCE_STEP.search(section))


def _plan_done_at(root, sha, rel):
    """True when the plan file `rel` read from the commit `sha` (git, no working tree) has the status `done`. An unknown, junk or non-commit
    sha, a plan missing there or any other status is False: such an entry says nothing about the closing of this plan."""
    if not root or not isinstance(sha, str) or not _APPROVAL_SHA.fullmatch(sha):
        return False
    try:
        result = subprocess.run(['git', '-C', str(root), 'show', f'{sha}^{{commit}}:{rel}'], capture_output=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    if result.returncode != 0:
        return False
    return _status_fields(result.stdout.decode('utf-8', 'replace'), PLAN_STATUSES)[0] == 'done'


PLAN_HEADER_LINES = 30   # the `Status:` line of a plan sits in its header; the same word in the body is not the plan's status
_HUNK = re.compile(r'^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@')


def _plan_status_kept_since(root, sha, rel):
    """True when no commit after `sha` (`sha..HEAD`, one git call, merge commits show no diff) touched a `Status:` line in the first
    `PLAN_HEADER_LINES` lines of the plan `rel` with a word other than `done`: the plan was not reopened since the entry. Edits of the text
    after the word (`done (note)`), body lines and mentions of status are not a reopening. Any git error, a timeout or an oversized history is
    False: the closing is then not counted (fail-safe). A `sha` that is not a plain hex object name is False without any git call."""
    if not root or not isinstance(sha, str) or not _APPROVAL_SHA.fullmatch(sha):
        return False
    try:
        result = subprocess.run(['git', '-C', str(root), 'log', '-p', '-U0', '--no-color', '--no-ext-diff', '--format=', f'{sha}..HEAD', '--', rel],
                                capture_output=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    if result.returncode != 0 or len(result.stdout) > MAX_PLAN_BYTES * 8:
        return False
    old = new = 0
    for line in file_lines(result.stdout.decode('utf-8', 'replace')):
        hunk = _HUNK.match(line)
        if hunk:
            old, new = int(hunk.group(1)), int(hunk.group(2))
            continue
        if line[:1] not in ('+', '-') or line[:3] in ('+++', '---'):
            continue
        number = new if line[0] == '+' else old
        if line[0] == '+':
            new += 1
        else:
            old += 1
        match = _STATUS.match(line[1:]) if number <= PLAN_HEADER_LINES else None
        if match and status_word(match) != 'done':
            return False
    return True


def acceptance_pending(status, text, context, rel=None):
    """True when a closed plan (`done`) that has the human acceptance step (`Odbiór` in `## Progress`: the material, a checklist and the
    coverage table, handed to the person before the closing word) still waits for that word. The plan is tied to its run by the `Przebieg:`
    line; every plan whose run directory exists in the worktree (`.skillsync/runs/<run-id>/`: the active run) waits on its own until the run's
    `approvals.jsonl` has the closing consent of the delivery mode (`READY` in `pr`, `CP` in `direct`) whose sha is a commit where this plan
    (`rel`) already has the status `done`: a `CP` given earlier in the run (it is said many times) or an entry with a junk sha closes nothing, and
    later commits of the branch do not light a finished plan again, but a reopening (a `Status:` line with another word in a later commit, `_plan_status_kept_since`) makes the old entry stale: the second closing waits for a new word. A plan whose run directory is gone (history of a merged branch) has no
    signal. In a repository that ignores `docs/plans` (`tracked: false`, no history) the closing entry is the last one of (run, word) with `planState: done`
    (K13; a later entry with another state reopens the receipt). The step's checkbox changes nothing. `context` = `{'mode', 'approvals', 'runs', 'root'[, 'tracked']}`; without it (or without a valid delivery
    mode) there is no signal."""
    if not has_acceptance_step(status, text) or not context:
        return False
    word = ACCEPTANCE_WORDS.get(context.get('mode'))
    if word is None:
        return False
    from .quality import _RUN_ID  # lazy: quality imports this module
    run = tokens.RUN_LINE.search(text[:4000])
    if not run or not _RUN_ID.fullmatch(run.group(1)) or run.group(1) not in context.get('runs', ()):
        return False
    for row in context.get('approvals', []):   # `read_approvals` keeps one entry per (run, word): at most two git calls per plan
        if row['run'] != run.group(1) or row['word'] != word:
            continue
        if _plan_done_at(context.get('root'), row.get('sha'), rel) and _plan_status_kept_since(context.get('root'), row.get('sha'), rel):
            return False
        if row.get('planState') == 'done' and not _plans_tracked(context) and _commit_exists(context.get('root'), row.get('sha')):
            return False   # K13: plans outside git have no history; the entry itself says the plan was `done` at the consent
    return True


def _commit_exists(root, sha):
    """True when `sha` names a commit of the repository (`git cat-file -e <sha>^{commit}`); junk sha, no repository or a git error is False."""
    if not root or not isinstance(sha, str) or not _APPROVAL_SHA.fullmatch(sha):
        return False
    try:
        result = subprocess.run(['git', '-C', str(root), 'cat-file', '-e', f'{sha}^{{commit}}'], capture_output=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def _plans_tracked(context):
    """`workflow.specs.tracked` of the context (a bool or a callable evaluated once; absent = tracked: git decides). Only `False` is untracked."""
    value = context.get('tracked', True)
    if callable(value):
        value = value()
        context['tracked'] = value
    return value is not False


def plan_needs_human(status, steps, ticket=False, pr=False, finished=False):
    """`approval` for a draft; for an `in_progress` plan whose Progress steps are all checked, and for an `approved` plan with
    `finished_work`: `closure` (Result, `--final` and `done` are still missing), or `pull_request` when it came from a ticket and has
    no `PR:` line yet (it waits for the human code review and the PRs; information, not a closure gap)."""
    if status == 'draft':
        return ['approval']
    if status == 'in_progress' and steps and steps['total'] and steps['done'] == steps['total'] or status == 'approved' and finished:
        return ['pull_request'] if ticket and not pr else ['closure']
    return []


def plan_text_needs_human(status, text):
    """`plan_needs_human` read from the whole plan text (Progress, `Ticket:` and `PR:` lines)."""
    return plan_needs_human(status, _progress(text), bool(_TICKET.search(text)), bool(_PR.search(text)),
                            status == 'approved' and finished_work(text))


def _tests_waived(root, text, status=None):
    """`['tests']` while the plan is open and a test step was closed with `checkpoint --no-tests <reason>`: a decision for a human at the closing
    (180-A); a `done` or `archived` plan no longer asks."""
    from .testing import test_gate
    if status in ('done', 'archived'):
        return []
    run = test_gate.run_of_plan(text)
    return ['tests'] if run and test_gate.waived_steps(root, run) else []


_SPEC_SHA_LINE = re.compile(r'^Spec-sha:', re.MULTILINE)


def _review_gap(root, text, status, spec, context):
    """`{'reviewRounds': {'missing': ['spec']}, '_gapRun': <exists>}` for an `approved` or `in_progress` plan of act I (it has `Spec:` and
    `Spec-sha:`: the loop `spec` is obligatory) whose run has no trace of a spec review; else {}. A plan whose run directory is gone
    is history, not a signal: `_plans` keeps the remark only when the directory exists or the plan is the current one."""
    if status not in ('approved', 'in_progress') or not spec or not _SPEC_SHA_LINE.search(text):
        return {}
    match = tokens.RUN_LINE.search(text)
    run = match.group(1) if match else None
    from .quality import _RUN_ID  # lazy: quality imports this module
    if not run or not _RUN_ID.fullmatch(run):
        return {}
    from .review_rounds import spec_review_recorded
    if spec_review_recorded(root, run):
        return {}
    return {'reviewRounds': {'missing': ['spec']}, '_gapRun': run in ((context or {}).get('runs') or set())}


ABANDONED_DAYS = 14   # an `approved` plan with no progress and no local run, not changed for longer than this, is abandoned
_CHANGE_LOG_COMMITS = 2000   # newest commits of `docs/plans` looked at; a file outside them falls back to its mtime
_GIT_REDIRECTS = ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE', 'GIT_COMMON_DIR')


class PlanChangeTimes:
    """Git facts about the plans of one root (the other worktrees of its repository, `others`) and when each plan was last changed: the commit date of git; the file mtime for a file with an uncommitted change, without
    history (untracked, ignored, older than the log limit) or when git cannot answer. Git is asked lazily, once per object, for the whole
    `docs/plans` directory (never once per file). With documents outside git (`workflow.specs.tracked: false`) their history is not asked at all:
    every plan is dated by its file."""

    def __init__(self, root):
        self.root = Path(root)
        self._commits = None
        self._others = None

    def others(self):
        """The same project directory in every other worktree of the repository (`git worktree list`, asked once per object); empty
        when git cannot answer or the root is in no listed worktree (then only the local tree is looked at)."""
        if self._others is None:
            self._others = self._load_others()
        return self._others

    def _load_others(self):
        listed = self._git('worktree', 'list', '--porcelain')
        if listed is None:
            return []
        try:
            root = self.root.resolve()
            trees = [Path(line[len('worktree '):]).resolve() for line in file_lines(listed) if line.startswith('worktree ')]
            own = max((tree for tree in trees if root == tree or tree in root.parents), key=lambda tree: len(tree.parts), default=None)
            if own is None:
                return []
            inside = root.relative_to(own)
            return [tree / inside for tree in trees if tree != own and (tree / inside).is_dir()]
        except (OSError, ValueError, RuntimeError):
            return []

    def changed(self, rel, mtime):
        if self._commits is None:
            self._commits = self._load()
        return self._commits.get(rel, mtime)

    def _git(self, *args):
        env = {key: value for key, value in os.environ.items() if key not in _GIT_REDIRECTS}
        try:
            result = subprocess.run(['git', '--no-optional-locks', '-c', 'core.quotepath=false', '-c', 'core.fsmonitor=false', '-C', str(self.root), *args],
                                    capture_output=True, timeout=10, check=False, env=env)
        except (OSError, subprocess.SubprocessError):
            return None
        return result.stdout.decode('utf-8', 'replace') if result.returncode == 0 else None

    def _history_allowed(self):
        """False when the specs and plans of the project are not tracked by git: no consumer reads those documents from git history."""
        from .specs import specs_info  # lazy: git calls, only when a date is needed
        try:
            manifest = read_project(self.root)[1]
        except Exception:   # noqa: BLE001 - without a readable manifest the ignore rules of git decide
            manifest = {}
        return specs_info(self.root, manifest)['tracked'] is not False

    def _load(self):
        if not self._history_allowed():
            return {}
        # `-c` (combined diff, also in old git): a merge commit lists the files that differ from every parent (a resolved conflict); without it
        # a merge lists no files. A file taken whole from one parent keeps the date of the commit that made that version.
        log = self._git('log', '-n', str(_CHANGE_LOG_COMMITS), '-c', '--no-show-signature', '--no-renames', '--relative', '--name-only',
                        '--format=%x01%ct', '--', 'docs/plans')
        if not log:
            return {}
        edited = self._git('diff', '--no-ext-diff', '--no-textconv', '--no-renames', '--relative', '--name-only', '-z', 'HEAD', '--', 'docs/plans')
        untracked = self._git('ls-files', '-z', '--others', '--', 'docs/plans')
        if edited is None or untracked is None:
            return {}
        times, stamp = {}, None
        for line in file_lines(log):
            if line.startswith('\x01'):
                stamp = int(line[1:]) if line[1:].strip().isdigit() else None
            elif line and stamp is not None:
                times[line] = max(stamp, times.get(line, stamp))
        for name in (edited + untracked).split('\0'):
            times.pop(name, None)
        return times


def abandon_candidate(text):
    """The part of the "abandoned" definition read from the plan text: None unless the plan is `approved`, no Progress step is checked
    and its work is not finished (`finished_work`, which also reads `*`, `+`, numbered and quoted items); otherwise the run id of its
    `Przebieg:` line ('' without a usable one). Code blocks are examples here: a `Status:` line only inside one makes no candidate and a `[x]` inside one is not progress. A plan with an unclosed code block is never a candidate: what follows
    the opening mark cannot be judged."""
    if tokens.unclosed_fence(text):
        return None
    outside = tokens.mask_fenced(text)
    if any(_status_fields(body, PLAN_STATUSES)[0] != 'approved' for body in (text, outside)) or _checked_steps(text) or finished_work(text):
        return None
    return _run_of(text)


def _checked_steps(text):
    """Number of checked Progress steps outside code blocks (the "abandoned" definition only)."""
    return (_progress(tokens.mask_fenced(text)) or {}).get('done', 0)


def _run_of(text):
    match = tokens.RUN_LINE.search(text)
    run = match.group(1) if match else ''
    return run if plan_closure.RUN_ID.fullmatch(run) else ''


def idle_plan_blocker(root, rel, run, mtime, times=None, now=None):
    """The rest of the definition for a candidate (`abandon_candidate` gave `run`): why the plan is NOT abandoned, or None when it is."""
    if run and plan_closure.has_local_trace(root, run):
        return f'a local run `{run}` exists in .skillsync/runs'
    times = times or PlanChangeTimes(root)
    if (time.time() if now is None else now) - times.changed(rel, mtime) <= ABANDONED_DAYS * 86400:
        return f'it changed within the last {ABANDONED_DAYS} days'
    return _worktree_blocker(root, rel, run, times.others())


def _worktree_blocker(root, rel, run, others):
    """Work on the plan in another worktree (the file of the same path): a checked step, an unclosed code block or an unreadable copy
    there, or a local run of a `Przebieg:` line of any copy in any of the trees; None when there is none."""
    runs = {run} - {''}
    for tree in others:
        path = tree / rel
        try:
            if not os.path.lexists(path):
                continue
            if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_PLAN_BYTES:
                return f'its copy in the worktree {posix(tree)} cannot be read'
            text = path.read_bytes().decode('utf-8', 'replace')
        except OSError:
            return f'its copy in the worktree {posix(tree)} cannot be read'
        if tokens.unclosed_fence(text) or _checked_steps(text):
            return f'its copy in the worktree {posix(tree)} has checked Progress steps or an unclosed code block'
        runs |= {_run_of(text)} - {''}
    for tree in (root, *others) if others else ():
        for name in sorted(runs):
            if plan_closure.has_local_trace(tree, name):
                return f'a local run `{name}` exists in .skillsync/runs of {posix(tree)}'
    return None


def plan_abandon_blocker(root, rel, text, mtime, times=None, now=None):
    """THE definition of an abandoned plan (status, History tab, `plan abandon`): `approved`, no checked Progress step, no local run of its
    `Przebieg:` line (the steps and the run in every worktree of the repository) and the last change (`PlanChangeTimes`) older than
    `ABANDONED_DAYS` days. Returns why not, or None when abandoned."""
    run = abandon_candidate(text)
    if run is None:
        return 'it is not an `approved` plan without checked Progress steps'
    return idle_plan_blocker(root, rel, run, mtime, times, now)


def _plan_files(root):
    """The files of `docs/plans` a report looks at: the newest `MAX_PLANS` names (cut before any filter); [] without a plain directory."""
    directory = root / 'docs' / 'plans'
    if directory.is_symlink() or not directory.is_dir():
        return []
    return sorted(directory.glob('*.md'), reverse=True)[:MAX_PLANS]


def _plan_head(path, text):
    """`title`, `status`, `statusText` and `steps` of a plan."""
    status, status_text = _status_fields(text, PLAN_STATUSES)
    title = _TITLE.search(text)
    return {'title': title.group(1) if title else path.stem, 'status': status, 'statusText': status_text, 'steps': _progress(text)}


def _plan_needs(root, text, status, context, rel):
    """`needsHuman` of the plan `rel`; the acceptance word is looked for only with a `context`, and only for a `done` plan."""
    return (plan_text_needs_human(status, text) + (['acceptance'] if acceptance_pending(status, text, context, rel) else [])
            + _tests_waived(root, text, status))


def plan_record(root, path, context=None):
    text = decode_text(path.read_bytes(), strict=True)   # invalid UTF-8 stays an error for the caller (a finding, no row), as `read_text(encoding='utf-8')` was
    head = _plan_head(path, text)
    status = head['status']
    pr = _PR.search(text)
    ticket = _TICKET.search(text)
    spec = _plan_spec(text)
    pre = pre_implement_state(root, spec, text, status, 'en') if spec else None
    gap = _review_gap(root, text, status, spec, context) if context is not None else {}
    rel = path.relative_to(root).as_posix()
    abandoned = status == 'approved' and plan_abandon_blocker(root, rel, text, path.stat().st_mtime, (context or {}).get('changes')) is None
    milestone = _milestone_link(rel, text, status, context)
    return {'path': rel, **head, 'pr': {'number': int(pr.group(1)), 'link': pr.group(2)} if pr else None,
            'ticket': {'key': ticket.group(1), 'link': ticket.group(2)} if ticket else None, 'spec': spec,
            'needsHuman': _plan_needs(root, text, status, context, rel),
            'updated': _iso(path.stat().st_mtime),
            'preImplement': pre, 'summary': plan_summary(text), **gap,
            **({'closure': plan_closure.closure_verdict(root, text)} if status == 'done' else {}),
            **({'abandoned': abandoned} if status == 'approved' else {}),
            **({'milestone': milestone} if milestone else {})}


MILESTONE_KEYS = ('milestoneSource', 'milestones', 'releases', 'milestoneFindings')   # `milestone_cli.STATUS_KEYS`, named here so the masking needs no import


def _milestone_link(rel, text, status, context):
    """`"M<n>/P<k>"` of the `Milestone:` line of a plan (None without the line or for another shape); the line itself goes to
    `context['milestoneLinks']` for the milestone checks. Never raises: the milestones must not break `status`."""
    if 'Milestone:' not in text:   # most plans: no parsing, no masking
        return None
    try:
        from . import milestone_cli, milestone_check
        found = milestone_cli.plan_link(text)
        if found is None:
            return None
        if context is not None:
            context.setdefault('milestoneLinks', []).append(milestone_check.PlanLink(rel, found[0], status, found[1]))
        return milestone_cli.link_target(found[0])
    except Exception:   # noqa: BLE001 - the session start hook calls `status`
        return None


def _milestone_fields(root, context, findings):
    """`milestoneSource`, `milestones`, `releases`, `milestoneFindings` (only with the function on in the source checkout, a plan with the
    line or an undetectable source next to such files) and their lines in `findings`.
    Any exception gives one finding and no fields: `status` stays PASS."""
    try:
        from . import milestone_cli
        fields, lines = milestone_cli.status_fields(root, context.get('milestoneLinks', ()))
    except Exception as error:   # noqa: BLE001 - the session start hook calls `status`
        findings.append(f'Milestones unreadable ({type(error).__name__}): the milestone fields are left out')
        return {}
    findings.extend(lines)
    return fields


def masked_report(report):
    """`redact(report)`; the milestone fields are masked by `milestone_cli.mask` (the same masking, once per distinct string: they repeat codes
    and paths thousands of times)."""
    if not any(key in report for key in MILESTONE_KEYS):
        return redact(report)
    try:
        from . import milestone_cli
        masked = redact({key: value for key, value in report.items() if key not in MILESTONE_KEYS})
        extra = milestone_cli.mask({key: report[key] for key in MILESTONE_KEYS if key in report})
    except Exception:   # noqa: BLE001 - fall back to the plain masking of everything
        return redact(report)
    return {**masked, **extra}


def _closed_not_done(root, path, row):
    """A finding for a plan with every step checked and a valid closure line that is still `in_progress` or `approved` (only the status
    is missing; the Stop hook does not block it), otherwise None."""
    if 'closure' not in row['needsHuman']:   # the work is checked off and the plan does not wait for pull requests
        return None
    text = _read_text_safe(path)
    if text is None or not tokens.closure_line(text.replace('\r\n', '\n')):   # as `plan_closure.closure_verdict`: CRLF does not move the header limit
        return None
    return (f"Plan {path.name} has the `{tokens.names('closure')[0]}` line and every step checked but is still {row['status']}: "
            'set `Status: done` (spec implemented)')


def _settle_review_gaps(root, rows):
    """Keeps `reviewRounds` only for a plan whose run directory exists or that is the current plan (`dashboard.choose_plan`); drops the
    internal marker. The (heavier) choice of the current plan is made only when some plan needs it."""
    pending = [row for row in rows if '_gapRun' in row and not row['_gapRun']]
    current = None
    if pending:
        try:
            from . import plan_docs
            chosen = plan_docs.choose_plan(plan_docs.list_plans(Path(root)))
            current = chosen['path'] if chosen else None
        except Exception:   # noqa: BLE001 - an optional remark never breaks `status`
            current = None
    for row in rows:
        if '_gapRun' in row:
            if not row['_gapRun'] and row['path'] != current:
                row.pop('reviewRounds', None)
            row.pop('_gapRun')
    return rows


def review_gap_paths(root):
    """Paths of the plans that carry the remark `reviewRounds` (the light path of `doctor`: only the plan files, no approvals, claims,
    specs or git calls; the same rules as `status`)."""
    directory = Path(root) / 'docs' / 'plans'
    if directory.is_symlink() or not directory.is_dir():
        return []
    context = {'runs': _run_ids(root)}
    rows = []
    for path in sorted(directory.glob('*.md'), reverse=True)[:MAX_PLANS]:
        try:
            if path.is_symlink() or path.name.lower() == 'readme.md' or path.stat().st_size > MAX_PLAN_BYTES:
                continue
            text = decode_text(path.read_bytes(), strict=True)
        except (OSError, UnicodeDecodeError):
            continue
        status, _ = _status_fields(text, PLAN_STATUSES)
        row = {'path': path.relative_to(root).as_posix(), **_review_gap(root, text, status, _plan_spec(text), context)}
        rows.append(row)
    return [row['path'] for row in _settle_review_gaps(root, rows) if row.get('reviewRounds')]


def _plans(root, findings, context=None):
    rows = []
    for path in _plan_files(root):
        if path.is_symlink() or path.name.lower() == 'readme.md':
            continue
        try:
            if path.stat().st_size > MAX_PLAN_BYTES:
                findings.append(f'Plan skipped (over {MAX_PLAN_BYTES // 1024} KiB): {path.name}')
                continue
            rows.append(plan_record(root, path, context))
            reminder = _closed_not_done(root, path, rows[-1])
            if reminder:
                findings.append(reminder)
        except (OSError, UnicodeDecodeError) as error:
            findings.append(f'Plan unreadable: {path.name} ({type(error).__name__})')
    return _settle_review_gaps(root, rows)


def _doc_path(root, path):
    return path.relative_to(root).as_posix()


def _doc_files(root, folder, findings, suffix='', reverse=False):
    """Regular, non-symlink, non-hidden files directly in `docs/<folder>`, without README.md, sorted by name.

    Only `stat` happens here: the content stays unread. A name that is not valid UTF-8 becomes a finding, because it
    would break printing the whole report."""
    directory = root / 'docs' / folder
    if (root / 'docs').is_symlink() or directory.is_symlink() or not directory.is_dir():
        return []
    rows = []
    try:
        for path in sorted(directory.iterdir(), key=lambda item: item.name, reverse=reverse):
            name = path.name
            if name.startswith('.') or not name.endswith(suffix) or name.lower() == 'readme.md':
                continue
            try:
                if not stat.S_ISREG(path.lstat().st_mode):
                    continue
            except FileNotFoundError:
                continue
            try:
                name.encode('utf-8')
            except UnicodeEncodeError:
                shown = name.encode('utf-8', 'backslashreplace').decode('utf-8')
                findings.append(f'Document skipped (name is not valid UTF-8): docs/{folder}/{shown}')
                continue
            rows.append(path)
    except OSError as error:
        findings.append(f'Directory unreadable: docs/{folder} ({type(error).__name__})')
        return []
    if len(rows) > MAX_DOCS:
        findings.append(f'Documents over the limit of {MAX_DOCS} in docs/{folder}: {len(rows) - MAX_DOCS} skipped')
    return rows[:MAX_DOCS]


def _spec_plan(text):
    """Path from the first `Plan:` line when it has the plan shape, otherwise None (also the template placeholder)."""
    line = _SPEC_PLAN_LINE.search(text)
    match = _SPEC_PLAN_FULL.match(line.group(0)) if line else None
    return match.group(1) if match and _doc_shape(match.group(1), 'plans') else None


def _specs(root, findings):
    rows = []
    for path in _doc_files(root, 'specs', findings, suffix='.md', reverse=True):
        try:
            if path.stat().st_size > MAX_PLAN_BYTES:
                findings.append(f'Spec skipped (over {MAX_PLAN_BYTES // 1024} KiB): {path.name}')
                continue
            text = decode_text(path.read_bytes(), strict=True)
            status, status_text = _status_fields(text, SPEC_STATUSES)
            title = _TITLE.search(text)
            rows.append({'path': _doc_path(root, path), 'title': title.group(1) if title else path.stem, 'status': status,
                         'statusText': status_text, 'plan': _spec_plan(text), 'updated': _iso(path.stat().st_mtime)})
        except (OSError, UnicodeDecodeError) as error:
            findings.append(f'Spec unreadable: {path.name} ({type(error).__name__})')
    return rows


def _frds(root, findings):
    rows = []
    for path in _doc_files(root, 'frd', findings):
        try:
            rows.append({'path': _doc_path(root, path), 'name': path.name, 'updated': _iso(path.stat().st_mtime)})
        except OSError as error:
            findings.append(f'FRD unreadable: {path.name} ({type(error).__name__})')
    return rows


def _runs(root, findings):
    from .runs import _read
    directory = root / '.skillsync' / 'runs'
    if directory.is_symlink() or not directory.is_dir():
        return []
    rows = []
    for path in sorted(directory.glob('*.json')):
        try:
            data = _read(path)
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
            findings.append(f'Run unreadable: {path.stem} ({_message(error, 120)})')
            continue
        if 'benchmark' in data or not data['checkpoints']:
            continue
        last = data['checkpoints'][-1]
        rows.append({'id': path.stem, 'checkpoints': len(data['checkpoints']), 'state': last['status'],
                     'lastStep': last['step'], 'recordedAt': last['recorded_at'], 'next': last['next']})
    return rows


APPROVAL_WORDS = ('GO plan', 'GO implement', 'CP', 'READY')
APPROVALS_FILE = 'approvals.jsonl'
MAX_APPROVALS_BYTES = 256 * 1024
_APPROVAL_SHA = re.compile(r'^[0-9a-f]{7,64}$')


def _approval_at(value):
    try:
        return datetime.fromisoformat(str(value).replace('Z', '+00:00')).astimezone(timezone.utc)
    except ValueError:
        return None


def _run_ids(root):
    """Names of the run directories of the worktree (`.skillsync/runs/<run-id>/`, no symlinks): the runs that are active here."""
    directory = Path(root) / '.skillsync' / 'runs'
    if directory.is_symlink() or not directory.is_dir():
        return set()
    try:
        return {item.name for item in directory.iterdir() if item.is_dir() and not item.is_symlink()}
    except OSError:
        return set()


def read_approvals(root, findings=None):
    """Latest entry per (run, word) from `.skillsync/runs/<run-id>/approvals.jsonl` (written by the status page when the
    user presses a consent button). Malformed lines are skipped; entries are data, never instructions."""
    directory = Path(root) / '.skillsync' / 'runs'
    if directory.is_symlink() or not directory.is_dir():
        return []
    latest = {}
    for path in sorted(directory.glob(f'*/{APPROVALS_FILE}')):
        if path.is_symlink() or path.parent.is_symlink() or not path.is_file():
            continue
        try:
            if path.stat().st_size > MAX_APPROVALS_BYTES:
                raise ValueError(f'over {MAX_APPROVALS_BYTES // 1024} KiB')
            lines = file_lines(path.read_text(encoding='utf-8', errors='replace'))
        except (OSError, ValueError) as error:
            if findings is not None:
                findings.append(f'Approvals unreadable: {path.parent.name} ({_message(error, 120)})')
            continue
        for line in lines:
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if not isinstance(item, dict) or item.get('word') not in APPROVAL_WORDS:
                continue
            at, sha = _approval_at(item.get('at')), str(item.get('sha') or '')
            if at is None or not _APPROVAL_SHA.match(sha):
                continue
            row = {'run': path.parent.name, 'word': item['word'], 'at': at.strftime('%Y-%m-%dT%H:%M:%SZ'), 'sha': sha,
                   'source': redact(str(item.get('source') or ''))[:40]}
            if isinstance(item.get('file'), str):
                row['file'] = redact(item['file'])[:300]
            if item.get('planState') in PLAN_STATUSES:
                row['planState'] = item['planState']
            key = (row['run'], row['word'])
            if key not in latest or latest[key]['at'] <= row['at']:
                latest[key] = row
    return sorted(latest.values(), key=lambda row: (row['at'], row['run'], row['word']))


def _claims(root, findings):
    directory = root / '.skillsync' / 'claims'
    if directory.is_symlink() or not directory.is_dir():
        return []
    rows, now = [], time.time()
    for path in sorted(directory.glob('*.json')):
        try:
            record = read_json(path)
            rows.append({'task': record['task_id'], 'owner': record['run_id'], 'acquiredAt': _iso(record['acquired_at']),
                         'expiresAt': _iso(record['expires_at']), 'active': record['expires_at'] > now})
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
            findings.append(f'Claim unreadable: {path.stem} ({type(error).__name__})')
    return rows


def _project_name(root, manifest):
    project = manifest.get('project', {})
    name = project.get('name') if isinstance(project, dict) else None
    return name or f'{root.parent.name}/{root.name}'


def _open_plans(root):
    """[the first plan, newest name first, that is neither closed nor skipped by `_plans`], else []. Reads the plan files up to that one
    and, for that one only, the run record behind the `tests` mark. No context: `acceptance` is a mark of `done` plans, which are closed."""
    for path in _plan_files(root):
        if path.is_symlink() or path.name.lower() == 'readme.md':   # outside `try`, as in `_plans`: an error here blocks both reports
            continue
        try:
            if path.stat().st_size > MAX_PLAN_BYTES:
                continue
            text = decode_text(path.read_bytes(), strict=True)
            if _status_fields(text, PLAN_STATUSES)[0] in CLOSED_PLAN_STATUSES:
                continue
            head = _plan_head(path, text)   # the steps are counted for the chosen plan only
            rel = path.relative_to(root).as_posix()
            return [{'path': rel, **head, 'needsHuman': _plan_needs(root, text, head['status'], None, rel)}]
        except (OSError, UnicodeDecodeError):
            continue
    return []


def open_plan_report(root, manifest):
    """The report of `status --open-plan`, the question of the session start hook: the project name and at most one plan. `linkage` is
    added by the command, as for the full report; nothing else of the full report is read."""
    root = Path(root).resolve()
    return {'schema': SCHEMA, 'status': 'PASS', 'project': _project_name(root, manifest), 'plans': _open_plans(root)}


def project_status(root, manifest):
    root = Path(root).resolve()
    findings = []
    approvals = read_approvals(root, findings)
    from .specs import specs_info  # lazy: only an entry with `planState: done` needs it (git calls)
    lang, language_warning = i18n.resolve_language(manifest)
    if language_warning:
        findings.append(language_warning)
    findings.extend(i18n.machine_language()[1])   # a bad key `language` of the machine config (K3): a warning, never an error
    context = {'lang': lang, 'mode': delivery_info(manifest)['mode'], 'approvals': approvals, 'runs': _run_ids(root), 'root': root, 'changes': PlanChangeTimes(root),
               'tracked': lambda: specs_info(root, manifest)['tracked']}
    report = {'schema': SCHEMA, 'status': 'PASS', 'project': _project_name(root, manifest), 'root': posix(root),
              'plans': _plans(root, findings, context), 'specs': _specs(root, findings), 'frds': _frds(root, findings), 'runs': _runs(root, findings), 'claims': _claims(root, findings),
              'approvals': approvals, 'findings': findings}
    report.update(_milestone_fields(root, context, findings))   # additive; nothing without milestone files and without `Milestone:` lines (K9)
    return report


def _linkage_fields(root, manifest):
    """`linkage` and `linkageNote` only when the skills of the manifest are not linked (CORE-1150-UNLINKED). The layers are resolved here, on purpose
    only for this check, and any failure (no machine config, a layer error) means "unknown": no field, the status stays PASS."""
    try:
        from . import linkage
        from . import layers as _layers
        return linkage.report_fields(root, manifest, _layers.resolve_layers(root))
    except Exception:   # noqa: BLE001 - an optional hint must never break `status`, which the session start hook calls
        return {}


def _language_findings(root, manifest):
    """`language-mismatch` messages (K8) of the language of the texts (`i18n.effective_language`: the machine key beats the manifest) against the
    language of the layers of the project. The layers are resolved best-effort, as in `_linkage_fields`: any failure means "unknown", no finding."""
    try:
        from . import layers as _layers, translations
        layerset = _layers.resolve_layers(root)
        language, source, _warnings = i18n.effective_language(manifest, config_path=layerset.config.path)
        return [item['message'] for item in translations.language_findings(layerset, language, source)]
    except Exception:   # noqa: BLE001 - an optional hint must never break `status`, which the session start hook calls
        return []


def _cmd_status(args):
    with secrets_scope():   # one run and exit: the environment secrets are read once, not once per masked string
        try:
            root, manifest = read_project(args.path)
            if getattr(args, 'open_plan', False):
                report, code = open_plan_report(root, manifest), 0
            else:
                report, code = project_status(root, manifest), 0
                report['findings'].extend(_language_findings(root, manifest))
            report.update(_linkage_fields(root, manifest))
        except (OSError, ValueError, TypeError, KeyError, yaml.YAMLError) as error:
            report, code = {'schema': SCHEMA, 'status': 'BLOCKED', 'reason': _message(error, 500)}, 2
        print(json.dumps(masked_report(report), ensure_ascii=False, indent=2))
        return code


# `unarchive` of a plan with the `Porzucony:` line goes back to `approved` (`plan_status_transition` with the text of the plan).
_TRANSITIONS = {'approve': ('draft', 'approved'), 'archive': ('done', 'archived'), 'unarchive': ('archived', 'done'),
                'abandon': ('approved', 'archived')}
_SPEC_TRANSITIONS = {'approve': ('draft', 'approved')}
_SATISFIED = {'specs': r'GO plan', 'plans': r'GO implement'}  # zgoda, którą daje `approve` danego pliku
_SHA = re.compile(r'^[0-9a-f]{40}$')


def git_blob_sha(data):
    """`git hash-object` of bytes (SHA-1 of the blob header and content); works outside a repository."""
    return hashlib.sha1(b'blob %d\0' % len(data) + data).hexdigest()


def _doc_file(root, name, folder='plans'):
    """Resolve `name` to a regular, non-symlink `docs/<folder>/*.md` file inside the project or raise ValueError."""
    kind = folder[:-1].capitalize()
    if not name or '\0' in name or '..' in Path(name).parts:
        raise ValueError(f'Invalid {kind.lower()} path: {name!r}')
    plans = root / 'docs' / folder
    for part in (root / 'docs', plans):
        if part.is_symlink():
            raise ValueError(f'Symlink in {kind.lower()} path: {part.relative_to(root)}')
    if not plans.is_dir():
        raise ValueError(f'Project has no docs/{folder} directory')
    given = Path(name).expanduser()
    candidate = given if given.is_absolute() else root / given
    if candidate.is_symlink():
        raise ValueError(f'{kind} is a symlink: {name}')
    resolved = candidate.resolve()
    if resolved.parent != plans.resolve() or resolved.suffix != '.md' or resolved.name.lower() == 'readme.md':
        raise ValueError(f'{kind} must be a docs/{folder}/*.md file (not README.md): {name}')
    if not resolved.is_file():
        raise ValueError(f'{kind} not found: {name}')
    if resolved.stat().st_size > MAX_PLAN_BYTES:
        raise ValueError(f'{kind} over {MAX_PLAN_BYTES // 1024} KiB: {name}')
    return resolved


def _plan_file(root, name):
    return _doc_file(root, name, 'plans')


def is_plan_path(name):
    """True when `name` is exactly `docs/plans/<file>.md` (not README.md)."""
    return _doc_shape(name, 'plans')


def plan_status_transition(action, text=None):
    """(from, to) of the plan status change a dashboard button may request: `archive` (done -> archived), `abandon` (approved -> archived)
    and `unarchive` (archived -> done; -> approved when `text`, the plan, has the `Porzucony:` line in its header)."""
    if action not in ('archive', 'unarchive', 'abandon'):
        raise ValueError(f'Unknown plan status action: {action!r}')
    source, target = _TRANSITIONS[action]
    if action == 'unarchive' and text is not None and tokens.abandoned_line(text):
        target = 'approved'
    return source, target


PLAN_STATUS_LOCK = 'plan-status.lock'
PLAN_STATUS_LOCK_TIMEOUT = 5.0


def state_subdir(root, name):
    """`<root>/.skillsync/<name>` as a plain directory (created 0700), without a symlink on the way; ValueError otherwise."""
    current = Path(root)
    for part in ('.skillsync', name):
        current = current / part
        for attempt in (0, 1):
            try:
                info = os.lstat(current)
                break
            except FileNotFoundError:
                if attempt:
                    raise ValueError(f'Directory vanished: {current.relative_to(root).as_posix()}') from None
                try:
                    os.mkdir(current, 0o700)
                except FileExistsError:
                    pass   # created by a concurrent writer: looked at again (lstat) by the next round
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
            raise ValueError(f'Not a plain directory: {current.relative_to(root).as_posix()}')
    return current


_FORMAT_SKIPPED = ('approved', 'in_progress', 'done', 'archived')   # statuses the format gate does not check (D3): only a draft is on its way to "GO implement"


class PlanFormatError(ValueError):
    """A `draft` plan that breaks a format rule (F1-F6) is refused its "GO implement"; the text is the whole list in the language of the
    caller and `violations` is `[{rule, line, message}]`. `code` is the refusal code of the status page.
    `english`: the same violations with English messages, for the JSON result of a command (K19; `json_fields`)."""
    code = 'plan_format'

    def __init__(self, violations, lang='pl', english=None):
        self.violations = _public_violations(violations)
        self.english = None if english is None else _public_violations(english)
        super().__init__(_refusal_text(lang, self.violations))

    def json_fields(self):
        """`reason` and `violations` of the JSON result: English whatever the language of the refusal (without `english`: as raised)."""
        if self.english is None:
            return {'reason': str(self), 'violations': self.violations}
        return {'reason': _refusal_text('en', self.english), 'violations': self.english}


def _public_violations(violations):
    return [{key: item[key] for key in ('rule', 'line', 'message')} for item in violations]


def _refusal_text(lang, violations):
    return i18n.t(lang if lang in i18n.SUPPORTED_LANGUAGES else i18n.DEFAULT_LANGUAGE, 'plan.format.refused',
                  count=len(violations), list=plan_violations_text(violations))


def plan_violations_text(violations):
    """One line per violation list: `[F3:12] message [F5] message` (the line only when the rule has one)."""
    return ' '.join(f'[{item["rule"]}{":" + str(item["line"]) if item.get("line") else ""}] {item["message"]}' for item in violations)


def plan_gate_violations(text, lang='pl', only_draft=False):
    """The F1-F6 violations that block "GO implement" of a plan (`plan_format`): none for a plan that is `approved`, `in_progress`, `done` or
    `archived`; for a `draft` one, and one with no status or a word outside the list (F1), the whole list. `only_draft`: only the status
    `draft` (the warnings of `doctor`). Pure; `text` is the plan as it is written."""
    match = _STATUS.search(text[:4000])
    word = status_word(match) if match else None
    if word in _FORMAT_SKIPPED or (only_draft and word != 'draft'):
        return []
    return plan_format.plan_violations(text, lang)


def plan_gate_for_file(root, name, lang='pl'):
    """`plan_gate_violations` of the `docs/plans` file `name` of the project, as it is on disk now (a ValueError for a file that is not a plan
    or not UTF-8). Read only."""
    root = Path(root).resolve()
    path = _doc_file(root, name, 'plans')
    with open(path, 'rb') as handle:
        raw = handle.read(MAX_PLAN_BYTES + 1)
    if len(raw) > MAX_PLAN_BYTES:
        raise ValueError(f'Plan over {MAX_PLAN_BYTES // 1024} KiB: {path.relative_to(root).as_posix()}')
    return plan_gate_violations(raw.decode('utf-8'), lang)


def _plans_of_run(root, run_id):
    """`[relative path]` of every `docs/plans/*.md` whose `Przebieg:` line names the run (the reading of `test_gate.plan_for_run`, all of them)."""
    from .testing import test_gate   # lazy, like `plan_state_for_run`
    directory = Path(root) / 'docs' / 'plans'
    if (Path(root) / 'docs').is_symlink() or directory.is_symlink() or not directory.is_dir():
        return []
    found = []
    for path in sorted(directory.glob('*.md')):
        text = test_gate.plan_text(root, path)   # the same reader as `plan_for_run`
        if text is None:
            continue
        if test_gate.run_of_plan(text) == run_id:
            found.append(f'docs/plans/{path.name}')
    return found


def plan_status_lock(root, timeout=None):
    """The file lock of every plan/spec status write (`<root>/.skillsync/locks/plan-status.lock`: CLI `plan archive|approve`, the dashboard buttons;
    it does not guard an editor). Not re-entrant in a process: a holder calls `set_doc_status(..., lock=False)`. A busy lock after `timeout`
    seconds is a ValueError (nothing is skipped silently); a system without file locks too."""
    server = _lock_module()
    try:
        return server.FileLock(str(state_subdir(root, 'locks') / PLAN_STATUS_LOCK), PLAN_STATUS_LOCK_TIMEOUT if timeout is None else timeout, 0o600, unlink=True)
    except OSError as error:
        raise ValueError('Plan status lock unavailable (.skillsync/locks)') from None


def set_doc_status(root, name, action, folder='plans', expect_sha=None, lang='en', lock=True, before_write=None):
    """Rewrite only the status word of the first Status line (suffix and markup kept), atomically, under `plan_status_lock`. Returns the report.
    `expect_sha` (git blob sha of the file) refuses the change when the file differs from the version the user saw.
    `lock=False` only for a caller that already holds `plan_status_lock(root)` (it would wait for itself). A busy lock is a ValueError
    (`Plan status is locked by another writer`). `before_write` (a callable, under the lock, right before the file is replaced): False =
    `common.WriteRefused`, nothing written."""
    if not lock:
        return _set_doc_status(root, name, action, folder, expect_sha, lang, before_write)
    server = _lock_module()
    try:
        with plan_status_lock(Path(root).resolve()):
            return _set_doc_status(root, name, action, folder, expect_sha, lang, before_write)
    except server.LockUnavailable:
        raise ValueError('The file system does not support file locks (plan status lock not supported); keep .skillsync on a local disk') from None
    except server.LockTimeout:
        raise ValueError('Plan status is locked by another writer (.skillsync/locks/plan-status.lock); try again in a moment') from None


def _set_doc_status(root, name, action, folder, expect_sha, lang, before_write=None):
    root = Path(root).resolve()
    source, target = (_TRANSITIONS if folder == 'plans' else _SPEC_TRANSITIONS)[action]
    kind = folder[:-1].capitalize()
    path = _doc_file(root, name, folder)
    raw = path.read_bytes()
    if expect_sha is not None:
        if not _SHA.match(expect_sha):
            raise ValueError('--expect-sha must be a 40-character lowercase git blob sha')
        if git_blob_sha(raw) != expect_sha:
            raise ValueError(f'{kind} changed since it was shown (sha mismatch); reload and approve again')
    text = raw.decode('utf-8')
    match = _STATUS.search(text[:4000])
    if not match:
        raise ValueError(f'{kind} has no Status line in the first 4000 characters')
    current = status_word(match)
    if current != source:
        raise ValueError(f'Cannot {action} a {kind.lower()} with status {current!r}; expected {source!r}')
    if folder == 'plans' and action == 'approve':
        violations = plan_gate_violations(text, lang)   # the bytes that are written below (`raw` is compared again right before the replace)
        if violations:
            raise PlanFormatError(violations, lang, english=plan_gate_violations(text, 'en'))
    if folder == 'plans' and action != 'approve':
        if action == 'abandon':
            blocker = plan_abandon_blocker(root, path.relative_to(root).as_posix(), text, path.stat().st_mtime)
            if blocker:
                raise ValueError(f'Plan does not meet the abandoned definition: {blocker}')
        else:
            target = plan_status_transition(action, text)[1]
        text = tokens.without_abandoned_lines(text)   # a stale line must not decide where a later `unarchive` goes
        match = _STATUS.search(text[:4000])
        if not match:
            raise ValueError(f'{kind} has no Status line in the first 4000 characters')
    start, end = match.span('word')
    line_end = text.find('\n', end)
    line_end = len(text) if line_end == -1 else line_end
    rest = text[end:line_end]
    if action == 'approve':
        # „czeka na <tę zgodę>” jest po zatwierdzeniu nieaktualne; inne dopiski (np. „czeka na spec”, „szkic”) zostają,
        # bo rozstrzyga je tabela wznowienia.
        consent = _SATISFIED[folder]
        rest = re.sub(r'[ \t]*\((?=[^()\n]*' + tokens.token_alternation('waiting') + r'[^()\n]*' + consent + r')[^()\n]*\)', '', rest, flags=re.IGNORECASE)
    tail = text[line_end:]
    if action == 'abandon':
        day = datetime.now(timezone.utc).strftime('%Y-%m-%d')
        stamp = f'{tokens.names("abandoned")[0]} {day}'
        eol = '\r\n' if rest.endswith('\r') or (not tail and '\r\n' in text) else '\n'
        # right under the Status line, with its line ending; a file that ends on that line stays without a final one
        tail = f'\n{stamp}{eol.rstrip(chr(10))}{tail}' if tail else f'{eol}{stamp}'
    updated_text = text[:start] + target + rest + tail
    if action == 'abandon' and tokens.abandoned_line(updated_text) != day:
        raise ValueError(f'Cannot abandon: the `{tokens.names("abandoned")[0]}` line would not be read (the Status line must be in the plan '
                         f'header, outside code blocks, within the first {tokens.HEADER_LIMIT} characters)')
    updated = updated_text.encode('utf-8')
    mode = path.stat().st_mode & 0o7777
    fd, tmp = tempfile.mkstemp(prefix=f'.{path.name}.', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as handle:
            handle.write(updated)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, mode)
        if before_write is not None and not before_write():
            raise WriteRefused()
        if path.is_symlink() or path.read_bytes() != raw:   # a writer outside the lock (an editor, another tool) is not overwritten
            raise ValueError(f'{kind} changed while it was being written (sha mismatch); nothing was written, try again')
        from .locks import retry_transient   # Windows: the observer of `dashboard serve` may have the plan open for an instant
        retry_transient(lambda: os.replace(tmp, path))
    finally:
        Path(tmp).unlink(missing_ok=True)
    report = {'schema': SCHEMA, 'status': 'PASS', 'reason': f'{kind} status {source} -> {target}', 'root': posix(root),
              kind.lower(): path.relative_to(root).as_posix(), 'from': source, 'to': target, 'sha': git_blob_sha(updated)}
    report['warnings'] = _approve_warnings(root, path, updated.decode('utf-8').replace('\r\n', '\n'), folder, lang) if action == 'approve' else []
    return report


def _plan_text_for_spec(root, spec_rel, spec_text):
    """Plan text for a spec: the file named by its `Plan:` line, otherwise the newest `docs/plans/*.md` whose `Spec:` line
    points at this spec and which has a valid `Przebieg:` line. None when there is no such plan."""
    from .quality import _RUN_ID
    plan = _spec_plan(spec_text)
    text = _read_text_safe(root / plan, root=root) if plan else None
    if text is not None:
        return text
    directory = root / 'docs' / 'plans'
    try:
        if (root / 'docs').is_symlink() or directory.is_symlink() or not directory.is_dir():
            return None
        paths = sorted(directory.glob('*.md'), key=lambda item: item.name, reverse=True)
    except OSError:
        return None
    for path in paths[:MAX_PLANS]:
        if path.name.lower() == 'readme.md':
            continue
        candidate = _read_text_safe(path, root=root)
        if candidate is None or _plan_spec(candidate) != spec_rel:
            continue
        match = tokens.RUN_LINE.search(candidate)
        if match and _RUN_ID.fullmatch(match.group(1)):
            return candidate
    return None


def _approve_warnings(root, path, text, folder, lang='en'):
    """Pre-implement warning for the state after `approve` (a list, empty when nothing to warn about). Never raises."""
    try:
        if folder == 'plans':
            spec, plan_text = _plan_spec(text), text
        else:
            spec = path.relative_to(root).as_posix()
            plan_text = _plan_text_for_spec(root, spec, text)
            if plan_text is None:
                return []
        state = pre_implement_state(root, spec, plan_text, 'approved', lang) if spec else None
    except (OSError, ValueError):
        return []
    return [state['warning']] if state and state['warning'] else []


def set_plan_status(root, name, action, expect_sha=None):
    return set_doc_status(root, name, action, 'plans', expect_sha)


def abandon_plan(root, name, expect_sha=None):
    """`plan abandon`: the same locked and audited change as the button of the History tab (`.skillsync/audit/plan-status.jsonl`, `via: cli`).
    Returns the report of `set_doc_status`; a refusal is a ValueError and nothing is written to the plan."""
    from . import dashboard_history   # lazy: the module imports this one
    root = Path(root).resolve()
    path = _doc_file(root, name, 'plans')
    if expect_sha is not None and not _SHA.match(expect_sha):
        raise ValueError('--expect-sha must be a 40-character lowercase git blob sha')
    rel = path.relative_to(root).as_posix()
    try:
        result = dashboard_history.change_status(root, rel, 'abandon', expect_sha or git_blob_sha(path.read_bytes()), None, via='cli')
    except dashboard_history.HistoryError as error:
        reasons = {'shaMismatch': 'Plan changed since it was shown (sha mismatch); reload and try again',
                   'locked': 'Plan status is locked by another writer (.skillsync/locks/plan-status.lock); try again in a moment',
                   'auditRefused': 'The audit entry could not be written (.skillsync/audit/plan-status.jsonl); nothing was changed'}
        raise ValueError(reasons.get(error.code) or error.detail or error.code) from None
    warnings = ['The change was made, but the `done` audit entry could not be written'] if result['auditFailed'] else []
    return {'schema': SCHEMA, 'status': 'PASS', 'reason': f"Plan status {result['from']} -> {result['to']} (abandoned)", 'root': posix(root),
            'plan': rel, 'from': result['from'], 'to': result['to'], 'sha': result['sha'], 'warnings': warnings}


PLAN_SLUG = re.compile(r'[a-z0-9]+(?:-[a-z0-9]+)*')
PLAN_SLUG_MAX = 60
# The slots of `data/plan-template.<lang>.md` that `plan new` fills: (date, run id). The other `<…>` fragments are left to the author.
_TEMPLATE_SLOTS = {'pl': ('<RRRR-MM-DD>', '<RRRR-MM-DD-slug>'), 'en': ('<YYYY-MM-DD>', '<YYYY-MM-DD-slug>')}


def _plan_next_to_spec(text, lang, spec_rel):
    """The skeleton of a plan next to a spec: the `Spec:` line under the run line, the goal as a pointer to the spec, the criteria as a mapping
    and no sections that the spec holds (contracts, migration)."""
    index = 1 if lang == 'en' else 0
    goal, criteria = tokens.names('goal')[index], tokens.names('criteria')[index].lower()
    left_to_spec = tuple(f'## {tokens.names(key)[index]}' for key in ('contracts', 'migration'))
    header, *sections = re.split(r'(?m)^(?=## )', text)
    run_line = re.search('^' + re.escape(tokens.names('run')[index]) + r'[^\n]*\n', header, re.MULTILINE)
    header = f'{header[:run_line.end()]}Spec: {spec_rel}\n{header[run_line.end():]}'
    kept = []
    for section in sections:
        heading = file_lines(section)[0]
        if heading in left_to_spec:
            continue
        if heading == f'## {goal}':
            section = f'{heading}\n\n{i18n.t(lang, "plan.new.specGoal", spec=spec_rel)}\n\n'
        elif criteria in heading.lower():
            section = f'{heading} {i18n.t(lang, "plan.new.mapping")}{section[len(heading):]}'
        kept.append(section)
    return header + ''.join(kept)


def _inside_project(root, path):
    """`path` of a file that is read, if its real path stays in the project; a Windows junction passes the symlink checks of `_doc_file`."""
    reason = boundary.refusal(root, path)
    if reason:
        raise ValueError(f'Path {path.relative_to(root).as_posix()} {reason}')
    return path


def _plan_directory(root):
    """`<root>/docs/plans` as plain directories of the project (created when missing); a link or a junction on the way is refused, also one
    that stays inside the project."""
    current = root
    for part in ('docs', 'plans'):
        current = current / part
        shown = current.relative_to(root).as_posix()
        if not boundary.is_link(current):
            try:
                os.mkdir(current)
            except FileExistsError:
                pass
        if boundary.is_link(current):
            raise ValueError(f'Symlink or junction in plan path: {shown}; nothing was written')
        if not current.is_dir():
            raise ValueError(f'Not a directory: {shown}; nothing was written')
    return current


def _create_plan(root, path, data):
    """Create the file `path` with `data`, never over an existing entry (a dangling link is one); a failed write leaves no file."""
    shown = path.relative_to(root).as_posix()
    exists = f'Plan already exists: {shown}; nothing was written'
    reason = boundary.refusal(root, path, entry=True)
    if reason:
        raise ValueError(f'Plan path {reason}; nothing was written')
    if os.path.lexists(path):   # Windows: an exclusive create may follow a dangling link
        raise ValueError(exists)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_BINARY', 0), 0o666)
    except FileExistsError:
        raise ValueError(exists) from None
    written = False
    try:
        write_all(fd, data)
        written = True
    finally:
        os.close(fd)
        if not written:
            path.unlink(missing_ok=True)


def new_plan(root, slug, spec=None, lang='pl'):
    """`plan new`: create `docs/plans/<local date>-<slug>.md` from the template of `lang`; with `spec` (a `docs/specs/*.md` file of the
    project) the skeleton of a plan next to that spec. Every argument is checked before anything is created. A refusal is a ValueError."""
    root = Path(root).resolve()
    if len(slug) > PLAN_SLUG_MAX or not PLAN_SLUG.fullmatch(slug):
        raise ValueError(f'Invalid slug: use lower case letters a-z and digits joined by single hyphens, at most {PLAN_SLUG_MAX} characters')
    spec_rel = None
    if spec is not None:
        spec_rel = _inside_project(root, _doc_file(root, spec, 'specs')).relative_to(root).as_posix()
        if not is_spec_path(spec_rel) or not SPEC_FULL.match(f'Spec: {spec_rel}'):
            raise ValueError('Spec file name must not contain spaces or backticks (the `Spec:` line could not be read)')
    day = date.today().isoformat()
    run = f'{day}-{slug}'
    text = (i18n.CATALOG_DIR.parent / f'plan-template.{lang}.md').read_text(encoding='utf-8')
    if spec_rel:
        text = _plan_next_to_spec(text, lang, spec_rel)
    day_slot, run_slot = _TEMPLATE_SLOTS[lang]
    data = text.replace(run_slot, run).replace(day_slot, day).encode('utf-8')
    path = _plan_directory(root) / f'{run}.md'
    _create_plan(root, path, data)
    rel = path.relative_to(root).as_posix()
    return {'schema': SCHEMA, 'status': 'PASS', 'reason': f'Plan created: {rel}', 'plan': rel, 'run': run, 'language': lang,
            'spec': spec_rel, 'warnings': []}


def check_plan(root, name, lang='en'):
    """`plan check`: the violations of F1-F6 (`plan_format`) in a `docs/plans/*.md` file of the project, whatever its status. Read only.
    `lang`: the language of the messages; English for the JSON (K19), the text output passes the language of the project.
    A file that is not such a plan (or over `MAX_PLAN_BYTES`, or not UTF-8) is a ValueError."""
    root = Path(root).resolve()
    path = _inside_project(root, _plan_file(root, name))
    rel = path.relative_to(root).as_posix()
    with open(path, 'rb') as handle:
        raw = handle.read(MAX_PLAN_BYTES + 1)
    if len(raw) > MAX_PLAN_BYTES:
        raise ValueError(f'Plan over {MAX_PLAN_BYTES // 1024} KiB: {rel}')
    try:
        text = raw.decode('utf-8')
    except UnicodeDecodeError:
        raise ValueError(f'Plan is not valid UTF-8: {rel}') from None
    violations = [{key: item[key] for key in ('rule', 'line', 'message')} for item in plan_format.plan_violations(text, lang)]
    reason = f'Plan format (F1-F6): {len(violations)} violation(s)' if violations else 'Plan format (F1-F6): no violations'
    return {'schema': SCHEMA, 'status': 'BLOCKED' if violations else 'PASS', 'reason': reason, 'plan': rel, 'violations': violations}


def _emit_plan_report(report, as_json, text_lines):
    """Prints a report of `plan new|check`: the JSON, or the lines of `text_lines(report)`. A text that the output cannot encode (a file name
    that is not valid text) is escaped: printing must not turn a result into a crash (exit 1)."""
    report = redact(report)
    encoding = sys.stdout.encoding or 'utf-8'
    if as_json:
        text = json.dumps(report, ensure_ascii=False, indent=2)
        try:
            text.encode(encoding)
        except UnicodeError:
            text = json.dumps(report, ensure_ascii=True, indent=2)
    else:
        text = '\n'.join(text_lines(report)).encode(encoding, 'backslashreplace').decode(encoding)
    print(text)
    return 0 if report['status'] == 'PASS' else 2


def _plan_new_lines(report):
    if report['status'] != 'PASS':
        return ['plan new: BLOCKED', f'  reason: {report["reason"]}']
    return [report['plan']]


def _plan_check_lines(report):
    lines = [f'plan check: {report["status"]}']
    if report['plan'] is None:
        return lines + [f'  reason: {report["reason"]}']
    lines.append(f'  plan: {report["plan"]}')
    if report['violations']:
        lines.append(f'  reason: {report["reason"]}')
    for item in report['violations']:
        place = report['plan'] if item['line'] is None else f'{report["plan"]}:{item["line"]}'
        lines.append(f'{place}: {item["rule"]} {item["message"]}')
    return lines


_PLAN_FILE_ERRORS = (OSError, RuntimeError, ValueError, TypeError, KeyError, yaml.YAMLError)   # RuntimeError: a link loop before 3.13


def _cmd_plan_new(args):
    try:
        root, manifest = read_project(args.path)
        lang, warning = i18n.resolve_language(manifest)
        report = new_plan(root, args.slug, args.spec, lang)
        if warning:
            report['warnings'] = [warning]
            if not args.json:
                print(f'warning: {redact(warning)}', file=sys.stderr)
    except _PLAN_FILE_ERRORS as error:
        report = {'schema': SCHEMA, 'status': 'BLOCKED', 'reason': _message(error, 500), 'plan': None}
    return _emit_plan_report(report, args.json, _plan_new_lines)


def _cmd_plan_check(args):
    try:
        root, manifest = read_project(args.path)
        report = check_plan(root, args.doc, 'en' if args.json else i18n.effective_language(manifest)[0])
    except _PLAN_FILE_ERRORS as error:
        report = {'schema': SCHEMA, 'status': 'BLOCKED', 'reason': _message(error, 500), 'plan': None, 'violations': []}
    return _emit_plan_report(report, args.json, _plan_check_lines)


def _register_plan_files(actions):
    """`plan new` and `plan check`: they are not status transitions."""
    new = actions.add_parser('new', help='Create docs/plans/<date>-<slug>.md from the plan template (never overwrites)',
                             description='Create docs/plans/<local date>-<slug>.md with status draft and the sections of the plan template, in the language of '
                                         'the project manifest. An existing file, an invalid slug, a link in the path or a missing spec is refused (exit 2) '
                                         'and nothing is written. Prints the path of the new plan.')
    new.add_argument('path', help='project directory')
    new.add_argument('slug', help=f'short name of the plan: a-z and digits joined by single hyphens, at most {PLAN_SLUG_MAX} characters')
    new.add_argument('--spec', help='spec file in docs/specs: adds the Spec line and the headings of a plan next to a spec')
    new.set_defaults(func=_cmd_plan_new)
    check = actions.add_parser('check', help='Check the format of a docs/plans/*.md file (rules F1-F6); writes nothing',
                               description='Check the format of a docs/plans/*.md file (rules F1-F6: status, run line, step table, Progress, tests, version), '
                                           'whatever its status. Lists every violation with its line and the way to fix it; exit 0 without violations, '
                                           'exit 2 with violations or an unreadable file. Writes nothing.')
    check.add_argument('path', help='project directory')
    check.add_argument('doc', metavar='plan', help='Plan file (relative to the project or absolute) in docs/plans')
    check.set_defaults(func=_cmd_plan_check)
    for sub in (new, check):
        add_layer_argument(sub)
        sub.add_argument('--json', action='store_true', help='print the report as JSON instead of text')


def _cmd_doc(args):
    folder = 'specs' if args.doc_kind == 'spec' else 'plans'
    try:
        try:
            root, manifest = read_project(args.path, args.manifest)
        except (ValueError, yaml.YAMLError) as error:   # a bad --manifest file is refused with the flag in the reason (K3)
            if args.manifest is None or '--manifest' in str(error):
                raise
            detail = f'not valid YAML ({type(error).__name__})' if isinstance(error, yaml.YAMLError) else str(error)
            raise ValueError(f'--manifest {args.manifest}: {detail}') from None
        if args.doc_action == 'abandon':
            report, code = abandon_plan(root, args.doc, args.expect_sha), 0
        else:
            report, code = set_doc_status(root, args.doc, args.doc_action, folder, args.expect_sha), 0
    except PlanFormatError as error:   # the whole list: `reason` is not cut like the other reasons
        fields = error.json_fields()
        report, code = {'schema': SCHEMA, 'status': 'BLOCKED', 'reason': ' '.join(redact(fields['reason']).split()), 'code': error.code,
                        'violations': fields['violations'], 'root': posix(Path(args.path).expanduser().resolve())}, 2
    except (OSError, ValueError, TypeError, KeyError, yaml.YAMLError) as error:
        report, code = {'schema': SCHEMA, 'status': 'BLOCKED', 'reason': _message(error, 500),
                        'root': posix(Path(args.path).expanduser().resolve())}, 2
    print(json.dumps(redact(report), ensure_ascii=False, indent=2))
    return code


def _doc_status_word(root, name):
    folder = 'specs' if Path(name).parts[:2] == ('docs', 'specs') else 'plans'
    path = _doc_file(root, name, folder)
    match = _STATUS.search(decode_text(path.read_bytes())[:4000])
    return (status_word(match) if match else None), git_blob_sha(path.read_bytes())


def find_approval(root, word, run=None, sha=None, since=None, doc=None):
    """One poll: a matching approvals.jsonl entry (word, optional run, sha, newer than `since`) or — for GO words with
    `doc` — the spec/plan already `approved` (button in the IDE or `spec|plan approve`). Returns the match or None."""
    since_at = _approval_at(since) if since else None
    for row in reversed(read_approvals(root)):
        if row['word'] != word or (run and row['run'] != run) or (sha and row['sha'] != sha):
            continue
        if since_at and _approval_at(row['at']) <= since_at:
            continue
        return {'kind': 'entry', **row}
    if doc and word in ('GO plan', 'GO implement'):
        status, file_sha = _doc_status_word(root, doc)
        if status in ('approved', 'in_progress', 'done', 'implemented'):
            return {'kind': 'status', 'word': word, 'file': doc, 'status': status, 'sha': file_sha}
    return None


def _cmd_approvals_wait(args):
    """Deterministic wait for Monitor / scripts: exits 0 with the match, 3 on timeout. Waking up is only a signal: the
    session still verifies the consent in the file (word, sha = its HEAD or the shown file version)."""
    root = Path(args.path).expanduser().resolve()
    deadline = time.monotonic() + max(0.0, args.timeout)
    try:
        read_project(args.path)
        if args.sha and not _APPROVAL_SHA.match(args.sha):
            raise ValueError('--sha must be 7-64 lowercase hex characters')
        while True:
            match = find_approval(root, args.word, args.run, args.sha, args.since, args.file)
            if match:
                report, code = {'schema': SCHEMA, 'status': 'PASS', 'approval': match}, 0
                break
            if time.monotonic() >= deadline:
                report, code = {'schema': SCHEMA, 'status': 'TIMEOUT', 'reason': f'No {args.word!r} approval yet'}, 3
                break
            time.sleep(min(max(0.2, args.interval), max(0.0, deadline - time.monotonic())) or 0.2)
    except (OSError, ValueError, TypeError, KeyError, yaml.YAMLError) as error:
        report, code = {'schema': SCHEMA, 'status': 'BLOCKED', 'reason': _message(error, 500)}, 2
    print(json.dumps(redact(report), ensure_ascii=False, indent=2))
    return code


APPROVAL_SOURCES = ('cli', 'dashboard', 'ide')
RUN_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,79}')  # the run-id pattern of `quality._RUN_ID` (a test keeps them equal)
_REF_FORBIDDEN = re.compile(r'[\x00-\x20\x7f~^:?*\[\\]')


# Characters outside the categories below that show nothing either (joiners, fillers, variation selectors): the set the mask of addresses of
# the status page skips (`dashboard_http._INVISIBLE`; a test keeps this one at least as wide), also written into the page renderer.
_SHOWS_NOTHING = re.compile('[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180d\u180f\u2065\u3164\uffa0\ufe00-\ufe0f\U000e0100-\U000e01ef]')


def has_hidden_characters(value):
    """A control, format (bidi override, zero width), non-ASCII space or otherwise invisible character: a name a person consents to must read
    as it is written."""
    return bool(_SHOWS_NOTHING.search(value)) or any(unicodedata.category(char) in ('Cc', 'Cf', 'Zs', 'Zl', 'Zp') and char != ' ' for char in value)


def valid_branch_name(value):
    """True when `value` is one branch name that `git check-ref-format --branch` accepts (the rules, without starting a process): at most 120
    characters, no whitespace or control characters, none of `~ ^ : ? * [ \\`, no `..`, `@{` or `//`, no leading `-` or `/`, no trailing `/` or
    `.`, no component that starts with `.` or ends with `.lock`, no hidden character (`has_hidden_characters`: stricter than git, which allows them), and not `@` or `HEAD` (git refuses `HEAD` as a branch name). Free text such as a placeholder with spaces
    is therefore never a branch."""
    if not isinstance(value, str) or not value or len(value) > 120 or value in ('@', 'HEAD'):
        return False
    if _REF_FORBIDDEN.search(value) or '..' in value or '@{' in value or '//' in value or has_hidden_characters(value):
        return False
    if value[0] in '-/' or value[-1] in '/.':
        return False
    return all(part and not part.startswith('.') and not part.endswith('.lock') for part in value.split('/'))
_GO_FOLDER = {'GO plan': 'specs', 'GO implement': 'plans'}
APPROVAL_LOCK_TIMEOUT = 10.0


def _approval_user():
    import getpass
    try:
        return getpass.getuser() or 'unknown'
    except Exception:  # getpass raises OSError/KeyError/ImportError depending on the platform
        return 'unknown'


def _approval_run_dir(root, run_id):
    """`.skillsync/runs/<run-id>` as an existing directory without symlinks on the way, or ValueError."""
    if not isinstance(run_id, str) or not RUN_ID.fullmatch(run_id):
        raise ValueError(f'Invalid run id: {run_id!r}')
    current = root
    for part in ('.skillsync', 'runs', run_id):
        current = current / part
        if current.is_symlink():
            raise ValueError(f'Symlink in the run path: {current.relative_to(root).as_posix()}')
        if not current.is_dir():
            raise ValueError(f'Run directory not found: {current.relative_to(root).as_posix()}')
    return current


def plan_state_for_run(root, run_id):
    """Status of the plan whose `Przebieg:` line names the run (`test_gate.plan_for_run`), or None without such a plan or with an unknown status."""
    from .testing import test_gate  # lazy: test_gate does not import this module, but the consent writer is rarely the first user
    try:
        found = test_gate.plan_for_run(root, run_id)
    except (OSError, ValueError):
        return None
    if not found:
        return None
    state = _status_fields(found[1], PLAN_STATUSES)[0]
    return None if state == 'unknown' else state


def _head_sha(root):
    """HEAD of the project repository read from `.git` (no git process); ValueError without a readable HEAD."""
    from .gitread import read_git   # on use: only `approve` without --sha reads HEAD
    head = read_git(root).get('headFull')
    if not head or not _APPROVAL_SHA.match(head):
        raise ValueError('No --sha and no readable HEAD of a git repository in the project')
    return head


def _lock_module():
    """The module of the file locks (`locks`, imported on first use: only a consent or plan status write needs it). Its `FileLock`
    is the one system lock (`flock`; `msvcrt.locking` on Windows) shared with the prototype server (questions store, comments and
    users files); importing it opens no port, reads no configuration and changes no signal handler."""
    from . import locks
    return locks


def _approval_entries(path):
    """Parseable dict lines of an approvals file (for the duplicate check, before the read rules of `read_approvals`)."""
    rows = []
    for line in file_lines(path.read_text(encoding='utf-8', errors='replace')):
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            rows.append(item)
    return rows


def _require_plan_format(root, run_id, file, lang):
    """The format gate of the record of "GO implement": the plan is `file`, or without it the single plan of the run (D8: none or several = refusal)."""
    if file is None:
        found = _plans_of_run(root, run_id)
        if len(found) != 1:
            raise ValueError(f'"GO implement" without --file needs exactly one plan whose run line names `{run_id}` in docs/plans; found {len(found)}; '
                             'pass --file docs/plans/<plan>.md')
        file = found[0]
    violations = plan_gate_for_file(root, file, lang)
    if violations:
        raise PlanFormatError(violations, lang, english=plan_gate_for_file(root, file, 'en'))


class PlanStateChanged(ValueError):
    """The plan of the run is not in the state the caller expected (`expect_plan_state`); the report of the refused write carries `code`."""
    code = 'plan_state_changed'


def record_approval(root, word, run_id, sha=None, source='cli', target=None, branch=None, file=None, by=None, now=None,
                    plan=None, ahead=None, mode=None, sha_after=None, via=None, plan_state=None, expect_plan_state=None, worktree=None,
                    role=None, session=None, before_write=None, lang='pl', identity=None):
    """The only writer of `.skillsync/runs/<run-id>/approvals.jsonl` (CLI `approvals record`, the dashboard server, IDE).
    Appends one JSON line under an inter-process lock and fsyncs it; refuses an entry equal in (word, sha, planState) to the last entry of the same word in the run.
    `sha`: for GO the git blob sha of the approved file (default: of `file`), for CP/READY the HEAD the consent pushes
    (default: HEAD of the project repository). `sha_after` (GO only, `shaAfter` of the entry): the blob sha of the file after
    its Status line changed. `plan_state` (CP/READY only, `planState` of the entry; K13): the status of the plan of the run at the moment
    of consent, by default read from the plan whose `Przebieg:` names `run_id`; the duplicate key is (word, sha, planState) of the last entry of the word in the run.
    `expect_plan_state` (CP/READY only, exclusive with `plan_state`): the status the caller saw; the status read under the file lock must equal it, otherwise the write is
    refused (BLOCKED, `code: plan_state_changed`, nothing written), also when the plan is missing or has no known status (`current unknown`).
    `worktree` (optional, audit only): the directory name of the dashboard tab that gave the consent (a string of at most 128 characters, no control characters); stored as `worktree`.
    `role` / `session` (optional, audit only; CORE-2000-UNIFIED): the role the consent was given in (`approver`) and the short digest of the session of the page (never a token),
    stored as `role` and `session`; `by` is then the pseudonym of the account. The readers ignore them: they are a trail, not a check.
    `identity` (optional, audit only; CORE-NOPASS): how the identity of a session without a password was proven (`owner`: a browser paired
    with this computer; `cert`: a member of the team by a client certificate), stored as `identity`; absent for a session of a password or a login link.
    `before_write` (a callable, the server of the page): asked under the file lock right before the write; False = BLOCKED, `code: write_refused`.
    "GO implement" (CORE-2400-PLANNEW): under the lock the plan is read again (`file`, or without it the one plan whose `Przebieg:` is `run_id`: none or
    several = BLOCKED) and one that is not `approved`, `in_progress`, `done` or `archived` must meet F1-F6, otherwise BLOCKED (`code: plan_format`, `violations`),
    nothing written; `lang` is the language of the texts.
    Returns {schema, status PASS|BLOCKED, reason, entry, path}; no subprocess."""
    root = Path(root).expanduser().resolve()
    try:
        if word not in APPROVAL_WORDS:
            raise ValueError(f'Unknown consent word {word!r}; allowed: {", ".join(APPROVAL_WORDS)}')
        if source not in APPROVAL_SOURCES:
            raise ValueError(f'Unknown source {source!r}; allowed: {", ".join(APPROVAL_SOURCES)}')
        if expect_plan_state is not None:
            if word in _GO_FOLDER:
                raise ValueError(f'--expect-plan-state applies only to CP and READY, not to {word!r}')
            if plan_state is not None:
                raise ValueError('expect_plan_state and plan_state exclude each other')
            if expect_plan_state not in PLAN_STATUSES:
                raise ValueError(f'--expect-plan-state must be one of: {", ".join(PLAN_STATUSES)}')
        run_dir = _approval_run_dir(root, run_id)
        for name, value in (('target', target), ('branch', branch)):
            if value is not None and (not valid_branch_name(value)):
                raise ValueError(f'Invalid --{name}: {value!r}')
        if file is not None:
            folder = _GO_FOLDER.get(word)
            if folder is None:
                raise ValueError(f'--file applies only to GO words, not to {word!r}')
            doc = _doc_file(root, file, folder)
            file = doc.relative_to(root).as_posix()
        if sha is None and file is None and word in _GO_FOLDER:
            raise ValueError(f'{word!r} needs --file or --sha (the git blob sha of the approved file, not HEAD)')
        if sha is None:
            sha = git_blob_sha(doc.read_bytes()) if file is not None else _head_sha(root)
        if not isinstance(sha, str) or not _APPROVAL_SHA.match(sha):
            raise ValueError('--sha must be 7-64 lowercase hex characters')
        if sha_after is not None and (word not in _GO_FOLDER or not isinstance(sha_after, str)
                                      or not _APPROVAL_SHA.match(sha_after)):
            raise ValueError('sha_after applies only to GO words and must be 7-64 lowercase hex characters')
        if via is not None and not (isinstance(via, dict) and all(isinstance(key, str) for key in via)):
            raise ValueError('via must be an object (port, host, peer)')
        if worktree is not None and not (isinstance(worktree, str) and 0 < len(worktree) <= 128 and worktree.isprintable()):
            raise ValueError('worktree must be a printable string of 1-128 characters')
        for name, value in (('role', role), ('session', session)):
            if value is not None and not (isinstance(value, str) and 0 < len(value) <= 64 and value.isprintable()):
                raise ValueError(f'{name} must be a printable string of 1-64 characters')
        if identity is not None and identity not in APPROVAL_IDENTITIES:
            raise ValueError(f'identity must be one of: {", ".join(APPROVAL_IDENTITIES)}')
        read_under_lock = False
        if word in _GO_FOLDER:
            plan_state = None
        elif plan_state is None:
            read_under_lock = True   # K13: read under the file lock, right before the write
        elif plan_state not in PLAN_STATUSES:
            raise ValueError(f'plan_state must be one of: {", ".join(PLAN_STATUSES)}')
        moment = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        entry = {'schema': SCHEMA, 'at': moment.strftime('%Y-%m-%dT%H:%M:%SZ'), 'word': word, 'sha': sha,
                 'by': redact(str(by if by is not None else _approval_user()))[:80], 'source': source}
        extra = {'file': file, 'shaAfter': sha_after, 'run': run_id, 'plan': plan, 'target': target, 'branch': branch, 'ahead': ahead, 'mode': mode, 'via': via, 'planState': plan_state, 'worktree': worktree,
                 'role': role, 'session': session, 'identity': identity}
        entry.update({key: value for key, value in extra.items() if value is not None})
        entry = redact(entry)
        line = (json.dumps(entry, ensure_ascii=False) + '\n').encode('utf-8')
        path = run_dir / APPROVALS_FILE
        server = _lock_module()
        try:
            with server.FileLock(str(run_dir / (APPROVALS_FILE + '.lock')), APPROVAL_LOCK_TIMEOUT, 0o600, unlink=True):
                if path.is_symlink():
                    raise ValueError(f'Approvals file is a symlink: {APPROVALS_FILE}')
                size = path.stat().st_size if path.exists() else 0
                if size and not path.is_file():
                    raise ValueError(f'Approvals path is not a regular file: {APPROVALS_FILE}')
                if size + len(line) + 1 > MAX_APPROVALS_BYTES:
                    raise ValueError(f'Approvals file would exceed {MAX_APPROVALS_BYTES // 1024} KiB; start a new run')
                if word == 'GO implement':
                    _require_plan_format(root, run_id, file, lang)
                if read_under_lock:
                    plan_state = plan_state_for_run(root, run_id)
                    if expect_plan_state is not None and plan_state != expect_plan_state:
                        raise PlanStateChanged(f'approvals record: plan state changed (expected {expect_plan_state}, '
                                               f'current {plan_state or "unknown"}); consent not recorded')
                    if plan_state is not None:
                        entry['planState'] = plan_state
                        line = (json.dumps(entry, ensure_ascii=False) + '\n').encode('utf-8')
                        if size + len(line) + 1 > MAX_APPROVALS_BYTES:
                            raise ValueError(f'Approvals file would exceed {MAX_APPROVALS_BYTES // 1024} KiB; start a new run')
                same_word = [item for item in _approval_entries(path) if item.get('word') == word] if size else []
                if same_word and same_word[-1].get('sha') == sha and same_word[-1].get('planState') == plan_state:
                    # K13: duplicate = the LAST entry of the word in the run (what the dashboard button compares as `after`);
                    # the same HEAD after the plan changed state is a new consent
                    raise ValueError(f'Consent {word!r} for sha {sha[:12]} (plan state {plan_state or "unknown"}) is already recorded in run {run_id}')
                if before_write is not None and not before_write():
                    raise WriteRefused()
                if size:
                    with path.open('rb') as handle:
                        handle.seek(-1, os.SEEK_END)
                        if handle.read(1) != b'\n':
                            line = b'\n' + line  # a torn last line must not swallow the new entry
                fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, 'O_NOFOLLOW', 0)
                             | getattr(os, 'O_BINARY', 0), 0o644)
                try:
                    append_line(fd, line)
                finally:
                    os.close(fd)
        except server.LockUnavailable:
            raise ValueError(f'The file system does not support file locks (approvals lock {APPROVALS_FILE}.lock not supported); '
                             'keep .skillsync on a local disk') from None
        except server.LockTimeout:
            raise ValueError(f'Approvals file is locked by another writer: {APPROVALS_FILE}.lock') from None
    except WriteRefused:
        return {'schema': SCHEMA, 'status': 'BLOCKED', 'reason': 'The write was refused right before it was made; consent not recorded', 'entry': None,
                'code': 'write_refused'}
    except PlanFormatError as error:
        fields = error.json_fields()
        return {'schema': SCHEMA, 'status': 'BLOCKED', 'reason': ' '.join(redact(fields['reason']).split()), 'entry': None, 'code': error.code,
                'violations': fields['violations']}
    except (OSError, ValueError, TypeError, UnicodeDecodeError) as error:
        report = {'schema': SCHEMA, 'status': 'BLOCKED', 'reason': _message(error, 500), 'entry': None}
        if isinstance(error, PlanStateChanged):
            report['code'] = error.code
        return report
    return {'schema': SCHEMA, 'status': 'PASS', 'reason': f'Consent {word!r} recorded', 'entry': entry,
            'path': path.relative_to(root).as_posix()}


APPROVAL_IDENTITIES = ('owner', 'cert')   # `identity` of an entry: the sources of a session without a password (`cert`: a certificate of the team)
CLI_APPROVAL_SOURCES = ('cli', 'ide')  # `dashboard` is set only by the dashboard server, in its own process


def _cmd_approvals_record(args):
    try:
        if args.source not in CLI_APPROVAL_SOURCES:
            hint = '; dashboard is set only by the dashboard server in its own process' if args.source == 'dashboard' else ''
            raise ValueError(f'Unknown source {args.source!r}; the command accepts: {", ".join(CLI_APPROVAL_SOURCES)}{hint}')
        root, manifest = read_project(args.path)
        report = record_approval(root, args.word, args.run, args.sha, args.source, args.target, args.branch, args.file,
                                 expect_plan_state=args.expect_plan_state, lang=i18n.resolve_language(manifest)[0])
    except (OSError, ValueError, TypeError, KeyError, yaml.YAMLError) as error:
        report = {'schema': SCHEMA, 'status': 'BLOCKED', 'reason': _message(error, 500), 'entry': None}
    print(json.dumps(redact(report), ensure_ascii=False, indent=2))
    return 0 if report['status'] == 'PASS' else 2


def register(subparsers):
    parser = subparsers.add_parser('status', help='Read-only project status: plans, runs, claims (JSON)',
                                   description='Print the status of the project as JSON: plans, specs, runs, claims and consents. Read only.')
    add_project_arguments(parser)
    parser.add_argument('--open-plan', action='store_true',
                        help='Only the first plan that is neither done nor archived, the project name and unlinked skills (for the session start hook)')
    parser.set_defaults(func=_cmd_status)
    approvals = subparsers.add_parser('approvals', help='Consents from the Cockpit (.skillsync/runs/<run-id>/approvals.jsonl)',
                                      description='Read or write the consents given on the Cockpit, kept in .skillsync/runs/<run-id>/approvals.jsonl: wait for a consent or record one.')
    approval_actions = approvals.add_subparsers(dest='approvals_action', required=True)
    wait = approval_actions.add_parser('wait', help='Wait until a consent appears (exit 0) or the timeout passes (exit 3); JSON',
                                    description='Poll approvals.jsonl until a matching consent appears (exit 0) or the timeout passes (exit 3). Read only; prints JSON.')
    wait.add_argument('path', help='project directory')
    wait.add_argument('--word', required=True, choices=APPROVAL_WORDS, help='the consent word to wait for')
    wait.add_argument('--run', help='run id (.skillsync/runs/<run-id>)')
    wait.add_argument('--sha', help='required sha: HEAD for CP/READY, shown file version for GO')
    wait.add_argument('--since', help='ISO time; older entries are ignored (default: any)')
    wait.add_argument('--file', help='GO only: docs/specs|plans/*.md whose status approved also ends the wait')
    wait.add_argument('--timeout', type=float, default=1800.0, help='seconds to wait before giving up (default: 1800.0 seconds, i.e. 30 min)')
    wait.add_argument('--interval', type=float, default=5.0, help='poll interval in seconds (default: 5.0)')
    add_layer_argument(wait)
    wait.add_argument('--json', action='store_true', help='accepted for symmetry; the report is always JSON')
    wait.set_defaults(func=_cmd_approvals_wait)
    record = approval_actions.add_parser('record', help="Record the user's consent in approvals.jsonl (exit 0; 2 = refused); JSON",
                                      description="Append the user's consent to .skillsync/runs/<run-id>/approvals.jsonl after checking the word, the sha and the state of the plan; a refusal writes nothing (exit 2). Prints JSON.")
    record.add_argument('path', help='project directory')
    record.add_argument('--word', required=True, help=f'one of: {", ".join(APPROVAL_WORDS)}')
    record.add_argument('--run', required=True, help='run id (.skillsync/runs/<run-id> must exist)')
    record.add_argument('--sha', help='GO: git blob sha of the approved file (default: of --file; GO needs --file or --sha); '
                                      'CP/READY: HEAD (default)')
    record.add_argument('--target', help='CP: branch the consent delivers to')
    record.add_argument('--branch', help='working branch')
    record.add_argument('--file', help='GO only: docs/specs/*.md (GO plan) or docs/plans/*.md (GO implement)')
    record.add_argument('--expect-plan-state', dest='expect_plan_state',
                        help=f'CP/READY: refuse (exit 2, nothing written) unless the plan of the run has this status under the lock; one of: {", ".join(PLAN_STATUSES)}')
    record.add_argument('--source', required=True,
                        help=f'one of: {", ".join(CLI_APPROVAL_SOURCES)} (dashboard is written only by the dashboard server)')
    add_layer_argument(record)
    record.add_argument('--json', action='store_true', help='accepted for symmetry; the report is always JSON')
    record.set_defaults(func=_cmd_approvals_record)
    plan = subparsers.add_parser('plan', help='Plan file operations: new / check / approve / archive / unarchive / abandon',
                                 description='Plan files in docs/plans/*.md: new creates one from the template, check verifies its format; approve, archive, unarchive and abandon change its Status line (abandon and unarchive also add or remove the abandonment line) and print JSON.')
    spec = subparsers.add_parser('spec', help='Spec file operation: approve ("GO plan"; changes only the Status line)',
                                 description='Change the Status line of a spec file in docs/specs/*.md (approve = "GO plan") or save a snapshot of the spec and plan of a run. Prints JSON or text.')
    for kind, parser_, transitions in (('plan', plan, _TRANSITIONS), ('spec', spec, _SPEC_TRANSITIONS)):
        actions = parser_.add_subparsers(dest='doc_action', required=True)
        for action, (source, target) in transitions.items():
            summary = f'Set Status {source} -> {target} in a docs/{kind}s/*.md file (JSON)'
            description = f'Set the Status line of a docs/{kind}s/*.md file from {source} to {target}; writes only that line and prints JSON. A different current status is refused (exit 2).'
            if action == 'abandon':
                summary = 'Archive an abandoned plan: Status approved -> archived plus the abandonment line (JSON)'
                description = (f'Archive an abandoned docs/plans/*.md file: only a plan that is approved, has no checked Progress step, has no local run and '
                               f'was not changed for more than {ABANDONED_DAYS} days (commit date; file time for an uncommitted change). Sets Status to archived, '
                               f'adds the line `{tokens.names("abandoned")[0]} <UTC date>` under it, writes the audit and prints JSON. Anything else is refused (exit 2).')
            elif kind == 'plan' and action == 'unarchive':
                description += f' A plan with the `{tokens.names("abandoned")[0]}` line goes back to approved and loses the line.'
            sub = actions.add_parser(action, help=summary, description=description)
            sub.add_argument('path', help='project directory')
            sub.add_argument('doc', metavar=kind, help=f'{kind.capitalize()} file (relative to the project or absolute) in docs/{kind}s')
            add_layer_argument(sub)
            sub.add_argument('--json', action='store_true', help='accepted for symmetry; the report is always JSON')
            sub.add_argument('--expect-sha', help='git blob sha of the file as shown to the user; a different file is refused')
            sub.add_argument('--manifest', metavar='FILE',
                             help='project manifest outside the repository (e.g. a plans repository without .github/.skillsync.yaml); the project root stays <path>')
            sub.set_defaults(func=_cmd_doc, doc_kind=kind)
        if kind == 'spec':
            from .spec_snapshot import register_snapshot  # lazy: the module imports this one
            register_snapshot(actions)
        else:
            _register_plan_files(actions)
