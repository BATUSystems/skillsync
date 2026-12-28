"""`skillsync plan-fresh [path] [--json]`: is the plan of the run as fresh as the data that already exist (read only, exit code 0).

Compares the plans `docs/plans/*.md` in `in_progress` with the newest line of `.skillsync/runs/<run-id>/checkpoints.md` and the open runs
of `agents.jsonl` (`agent-run`). Nothing is guessed from commits or from dependencies between steps; the parsers of the status page
(`checkpoint_log.ids_reported_done`, `ids_in_progress`, `parse_checkpoints`, `STEP_ID`) read the checkpoints, no new step grammar is made here.

Blocking findings (the Stop hook `check-closure.py` stops the turn once on them):
- `step-reported-unchecked`: the newest line has `zrobione: X ... <sha>` (an element that starts with the step id and holds a commit sha:
  7-40 hex characters with at least one letter a-f, on word boundaries) and the step X is `[ ]` in the plan. A `zrobione:` element without a
  sha is "reported, waits for the review" and does not count. The newest line forgets `zrobione:` with the next line that has none.
- `step-running-unmarked`: an open run of kind `run` of the log has `step: X` of the plan, and the `w toku:` segment of the newest line has
  neither X nor its phase (`F1` covers `F1.2`) or there is no `checkpoints.md`.
Informational, never blocking, one finding per plan and code (count + the first 3 fragments, masked by `redact`):
- `step-id-unparsed`: a check-box line of the step section whose lead looks like a step id but does not fit `STEP_ID` (`FT.1`, `1`, `**0.1**`);
  such a step does not exist for the status page and for this command. Counted even when the plan has no recognised step at all.
- `checkpoint-id-skipped`: an element of the `w toku:` / `zrobione:` lists of the newest line that the id reading skips (`no-step-id`, `later-id`).
- `checkpoint-id-unknown`: an id that leads an element of the newest line but is no step of any `in_progress` plan of the same run (abbreviations
  such as `K2` or `O113` fit the grammar and vanish silently); the ids are compared with the steps of ALL such plans of the run. A plan whose `Przebieg:` is `<id>.<package>` counts as another run (a limit).
- `checkpoint-line-unreadable`: lines of the newest `checkpoints.md` that the parser drops (count and line numbers, no content), at any age of the file; `doctor` repeats it, `readiness` does not.
- `idle-capacity`: at least two `[ ]` steps of the first phase that has open steps are not in `w toku:` and `resources` allows
at least one more sub-agent (the readiness of the steps is judged by the orchestrator: dependencies are not parsed).

The state of the log itself (never blocking, `step` is '', once per run id; not repeated by `doctor`). They need an `in_progress` plan with an
open `[ ]` step and evidence of activity (a checkpoint record `<run-id>.json`/`<run-id>.<n>.json` or a `checkpoints.md`) not older than 6 hours:
- `checkpoints-missing`: the run has a record, but no run directory (`<id>`, `<id>.<package>`) has a `checkpoints.md`.
- `checkpoints-unreadable`: a `checkpoints.md` exists and cannot be read (a link, not a regular file, `OSError`), or the newest one has
  unread lines and not a single entry (`RUN=` and headings alone are not that).
- `checkpoints-silent`: the file is readable, the newer of (file, record) is more than 35 minutes old (`plan_text.SILENCE_MIN`) and no run
  directory has an open `agent-run` younger than `resources.STALE_MINUTES`.
All three are silent while the session waits for a human, by the rule of the status page (`waiting.waiting_items`): `czeka:` in the newest
checkpoint line, `Status: ... czeka na` of the plan or its spec, open blocking questions to an expert. Record files of a package
(`<id>.<package>.json`) are not read.

Window: a line of `checkpoints.md` counts when the file is newer than the plan file (the orchestrator saw the state after the last edit
of the plan) and not older than 6 hours (the lines have only `HH:MM`, so the file time stands in for the date). The events of
`agents.jsonl` (ISO with a zone) obey the same two conditions. Ids outside the steps of the plan are ignored. Plans with letter-only ids
(`A`...`E`) stay invisible (the id grammar of the status page, `STEP_ID`). The plan and the run have to lie in the project the
orchestrator works in: a session in a worktree without `docs/plans` finds nothing (no plan, no findings), a limit, not an error.

The writing side of the same log for `checkpoint` lives here too (`append_note` of `--note`, `note_hint` without it): `runs` imports this
module lazily and reaches the parser of the status page through it. The report of `plan-fresh` does not use them.
"""
import json
import os
import re
import stat
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

from . import agent_runs, checkpoint_log, common, doctext, plan_docs, plan_text, resources, waiting
from .boundary import is_link
from . import protocol_tokens as tokens
from .common import append_line
from .fsutil import ensure_dir

SCHEMA = 1
WINDOW_HOURS = 6
MAX_PLAN_BYTES = 512 * 1024
NOTE_HINT_AGE_S = 30 * 60   # `checkpoint` without `--note` says so when `checkpoints.md` is older than this
BLOCKING = ('step-reported-unchecked', 'step-running-unmarked')
STEP_ID_CODES = ('step-id-unparsed', 'checkpoint-id-skipped', 'checkpoint-id-unknown')
DOCTOR_CODES = STEP_ID_CODES + ('checkpoint-line-unreadable',)   # the non-blocking findings `doctor` repeats
# `checkpoints-missing`, `checkpoints-unreadable`, `checkpoints-silent` (see above) are for the reminder of the hook only, not in `DOCTOR_CODES`
# a commit sha inside an element of `zrobione:`: 7-40 hex characters, at least one letter a-f, word boundaries (a plain number is not a sha)
SHA_IN_TEXT = re.compile(r'(?<![0-9A-Za-z])(?=[0-9a-f]*[a-f])[0-9a-f]{7,40}(?![0-9A-Za-z])')


def append_note(path, note, step, status):
    """One `- HH:MM` line at the end of `checkpoints.md`, with the segments carried over from the last entry. Returns
    `(written, warnings)`; a failure here is a warning, the checkpoint record is still saved."""
    shown = f".skillsync/runs/{path.parent.name}/checkpoints.md"
    warnings = []
    if plan_text.unclosed_bracket_start(note) is not None:
        warnings.append("the note has a bracket that is never closed; the Cockpit then splits the line at every `;`")
    try:
        ensure_dir(path.parent)
        # `O_NOFOLLOW` and `O_NONBLOCK` do not exist on Windows; the kind of the file was checked before
        flags = (os.O_RDWR | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
                 | getattr(os, "O_BINARY", 0))
        fd = os.open(path, flags, 0o666)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise OSError("not a regular file")
            if os.read(fd, 2) in (b"\xff\xfe", b"\xfe\xff"):
                return False, warnings + [f"{shown} is UTF-16; the note was not written (save the file as UTF-8)"]
            tail, previous = b"", ""
            if info.st_size:
                os.lseek(fd, max(info.st_size - 4096, 0), os.SEEK_SET)
                tail = os.read(fd, 4096)
                if info.st_size > doctext.MAX_DOC_BYTES:
                    warnings.append(f"{shown} is longer than the Cockpit reads; nothing was carried over")
                else:
                    _start, items = checkpoint_log.parse_checkpoints(doctext.read_masked(path))
                    previous = items[-1]["text"] if items else ""
            carried = plan_text.carried_segments(previous, note, step if status == "PASS" else None)
            now = datetime.now().astimezone()
            eol = "\r\n" if b"\r\n" in tail else "\n"
            line = f"- {now:%H:%M} " + "; ".join([note.rstrip("; "), *carried]) + eol
            if not info.st_size:
                line = f"RUN={now.isoformat(timespec='seconds')}{eol}{line}"
            elif not tail.endswith((b"\n", b"\r")):
                line = eol + line
            append_line(fd, line.encode("utf-8", "replace"))   # the whole line or nothing: a part is cut off again
        finally:
            os.close(fd)
    except OSError as error:
        return False, warnings + [f"the note was not written to {shown} ({type(error).__name__}); the checkpoint record is saved"]
    return True, warnings


def note_hint(root, run_id):
    """After a `checkpoint` without `--note`: one line on stderr when the log of the status page is missing, unread or old."""
    path = root / ".skillsync" / "runs" / run_id / "checkpoints.md"
    try:
        try:
            if is_link(path.parent):
                raise PermissionError("linked run directory")
            info = path.lstat()
        except (FileNotFoundError, NotADirectoryError):
            problem = "is missing"
        else:
            problem = None
            if not stat.S_ISREG(info.st_mode):
                problem = "is not readable"
            elif time.time() - info.st_mtime > NOTE_HINT_AGE_S:
                problem = "is older than 30 minutes"
            else:
                text = doctext.read_masked(path)
                if checkpoint_log.unread_checkpoint_lines(text) and not checkpoint_log.parse_checkpoints(text)[1]:
                    problem = "has no line the Cockpit reads"
    except OSError:
        problem = "is not readable (the run directory is a link)" if is_link(path.parent) else "is not readable"
    if problem:
        if problem == 'is missing':
            action = 'create it by hand, first line `RUN=<date -Iseconds>`, then a line `- HH:MM ...`'
        elif problem.startswith('is not readable'):
            action = 'make it a readable regular file'
        else:
            action = 'append a line `- HH:MM ...` to it by hand'
        print(f'skillsync: hint: .skillsync/runs/{run_id}/checkpoints.md {problem}; the checkpoint record is saved, do not repeat '
              f'the command: {action} (--note only together with a new step record)', file=sys.stderr)


def plan_steps(text):
    """`[{phase, id, done}]` of the section `## Progress` (older plans: `## Kroki`/`## Steps`, see `plan_text.plan_progress_lines`); `phase` is the `###` heading ('' without)."""
    steps = []
    for phase, line in plan_text.plan_progress_lines(text):
        match = plan_text.STEP_RE.match(line)
        if match:
            steps.append({'phase': phase, 'id': match.group('id'), 'done': match.group('mark') != ' '})
    return steps


def done_elements(text):
    """`[(ids, sha_present)]` of the elements of the `zrobione:` segment of a checkpoint text (the keyword rule of the status page:
    Polish in any segment first, then English at the start of a segment)."""
    reported = set(checkpoint_log.ids_reported_done(text))
    if not reported:
        return []
    segments = checkpoint_log.split_segments(text)
    match = None
    for pattern in (checkpoint_log.DONE_RE, checkpoint_log.DONE_EN_RE):
        match = next((found for found in (pattern.search(item) for item in segments) if found), None)
        if match:
            break
    if not match:
        return []
    found = []
    for element in checkpoint_log.split_top_level(match.group('seg')):
        lead = checkpoint_log.ID_LIST_RE.match(element)
        if not lead:
            continue
        ids = [item for item in checkpoint_log.ID_FIND_RE.findall(lead.group('ids')) if item in reported]
        if ids:
            found.append((ids, bool(SHA_IN_TEXT.search(element))))
    return found


def covers(marked, step):
    """Does the `w toku:` list cover the step: the same id, or a phase id (`F1` covers `F1.2`)."""
    return any(step == item or step.startswith(item + '.') for item in marked)


def _plans(root):
    directory = Path(root) / 'docs' / 'plans'
    if directory.is_symlink() or not directory.is_dir():
        return
    for path in sorted(directory.glob('*.md')):
        if path.is_symlink() or not path.is_file() or path.name.lower() == 'readme.md':
            continue
        try:
            if path.stat().st_size > MAX_PLAN_BYTES:
                continue
            yield path, path.read_text(encoding='utf-8'), path.stat().st_mtime
        except (OSError, UnicodeDecodeError):
            continue


def _run_directories(root, run_id):
    """Run directories of the plan: `<id>` and `<id>.<package>` (the rule of `check-closure.py`), no symlinks."""
    base = Path(root) / '.skillsync' / 'runs'
    if Path(root, '.skillsync').is_symlink() or base.is_symlink() or not base.is_dir():
        return []
    return [item for item in sorted(base.iterdir())
            if (item.name == run_id or item.name.startswith(run_id + '.')) and item.is_dir() and not item.is_symlink()]


def _run_logs(directories):
    """`[(text, mtime, directory name)]` of the `checkpoints.md` of the directories that have one. `text` None: it exists and cannot be read
    (a link, not a regular file, `OSError`); `mtime` is None when even its `lstat` fails."""
    logs = []
    for directory in directories:
        path = directory / 'checkpoints.md'
        text = stamp = None
        try:
            info = path.lstat()
            stamp = info.st_mtime
            if stat.S_ISREG(info.st_mode):
                text = doctext.read_text(path)
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError:
            pass
        logs.append((text, stamp, directory.name))
    return logs


def _newest_checkpoints(logs):
    """`(text, mtime, directory name)` of the readable log of `_run_logs` with the newest mtime, or three times None."""
    return max((item for item in logs if item[0] is not None), key=lambda item: item[1], default=(None, None, None))


def _log_name(directory_name):
    """The path of a log for a `detail`: the name of the run directory comes from the disk, so only the characters of a run id stay."""
    return f".skillsync/runs/{re.sub(r'[^A-Za-z0-9_.-]', '?', directory_name)[:80]}/checkpoints.md"


def _has_live_run(directories, now):
    """Is there an open `agent-run` that is not abandoned (younger than `resources.STALE_MINUTES`)."""
    for directory in directories:
        try:
            opened = agent_runs.open_runs(agent_runs.read_events(directory))
        except (OSError, ValueError):
            continue
        for item in opened.values():
            started = common.parse_iso(item.get('t')) if isinstance(item.get('t'), str) else None
            if started is not None and now - started.timestamp() <= resources.STALE_MINUTES * 60:
                return True
    return False


def _log_state(directories, logs, records, now):
    """`(code, detail, extra fields)` of the log of one run (see the module description), or None. The detail quotes no line of the log."""
    recorded = plan_docs.newest_record(records)
    stamps = [stamp for stamp in [recorded, *(item[1] for item in logs)] if stamp is not None]
    if not stamps or now - max(stamps) > WINDOW_HOURS * 3600:
        return None
    age = now - max(stamps)
    if not logs:
        return ('checkpoints-missing', f'the run has a checkpoint record ({max(int(age // 60), 0)} min ago) but no checkpoints.md; '
                'create .skillsync/runs/<id>/checkpoints.md, first line `RUN=<date -Iseconds>`, then a line `- HH:MM ...` '
                '(`checkpoint --note` only together with a step record)', {})
    broken = next((name for text, _stamp, name in logs if text is None), None)
    if broken is not None:
        return ('checkpoints-unreadable', f'{_log_name(broken)} cannot be read (a link, not a regular file or no access); '
                'make it a readable regular file', {})
    text, _stamp, name = _newest_checkpoints(logs)
    unread = checkpoint_log.unread_checkpoint_lines(text)
    if unread and not checkpoint_log.parse_checkpoints(text)[1]:
        return ('checkpoints-unreadable', f'{_log_name(name)} has {len(unread)} unread line(s) and no entry; '
                'write `- HH:MM done: …; in progress: …`', {'count': len(unread)})
    if age > plan_text.SILENCE_MIN * 60 and not _has_live_run(directories, now):
        return ('checkpoints-silent', f'no report of the run for {int(age // 60)} min (checkpoints.md and checkpoint records) and no open '
                f'sub-agent run; append a line `- HH:MM ...` to {_log_name(name)} (`checkpoint --note` only together with a step record)', {})
    return None


def _waits_for_human(root, plan, logs, expert):
    """Does the status page say that the session waits for a human (`waiting.waiting_items`)."""
    status, status_text = plan_text.doc_status(plan)   # M3: the parameter was `plan_text`, now the name of the module
    _title, fields = plan_text.parse_header(plan)
    spec = None
    path = plan_docs.resolve_doc(root, plan_text.first_token(fields.get('spec')))
    if path is not None:
        try:
            spec_status, spec_status_text = plan_text.doc_status(doctext.read_text(path, plan_text.HEADER_BYTES))
            spec = {'status': spec_status, 'statusText': spec_status_text}
        except OSError:
            pass
    text = _newest_checkpoints(logs)[0]
    items = checkpoint_log.parse_checkpoints(text)[1] if text is not None else []
    return bool(waiting.waiting_items({'checkpoints': items[-1:]}, spec, {'status': status, 'statusText': status_text}, None,
                                        expert=expert))


def _log_state_findings(root, open_plans, now):
    """At most one finding about the log per run id; `open_plans`: `{run id: [(label, plan text)]}` of the `in_progress` plans with an open step."""
    found, listed, expert = [], None, None
    for run_id, plans in open_plans.items():
        try:
            listed = listed or plan_docs.record_files(root)
            directories = _run_directories(root, run_id)
            logs = _run_logs(directories)
            state = _log_state(directories, logs, plan_docs.run_records(root, run_id, listed), now)
            if state is None:
                continue
            expert = expert if expert is not None else waiting.build_expert_questions(root)
            if any(_waits_for_human(root, text, logs, expert) for _label, text in plans):
                continue
        except Exception:   # noqa: BLE001 - this reminder never costs the other findings of `analyze`
            continue
        code, detail, extra = state
        found.append({'code': code, 'plan': plans[0][0], 'step': '', 'blocking': False, 'detail': detail, **extra})
    return found


def analyze(root, now=None, allowed=None):
    """The `plan-fresh` report. `now` is a timestamp (injected by tests), `allowed` the free sub-agent places (injected; else `resources`)."""
    stamp = datetime.now().astimezone().timestamp() if now is None else now
    findings, idle, plans = [], {'allowed': None, 'steps': [], 'plan': None}, []
    limit = timedelta(hours=WINDOW_HOURS).total_seconds()
    entries, run_steps, open_plans = [], {}, {}
    for path, text, plan_mtime in _plans(root):
        status, _ = plan_text.doc_status(text)
        run = tokens.RUN_LINE.search(text[:4000])
        if status != 'in_progress' or not run or not agent_runs.RUN_ID_RE.fullmatch(run.group(1)):
            continue
        steps = plan_steps(text)
        entries.append((path, plan_mtime, run.group(1), steps, plan_text.plan_step_gaps(text)))
        if any(not item['done'] for item in steps):
            open_plans.setdefault(run.group(1), []).append((f'docs/plans/{path.name}', text))
        run_steps.setdefault(run.group(1), set()).update(item['id'] for item in steps)
    reported_runs = set()   # the findings about the newest checkpoint line belong to the run: they are given once, with the first plan of it
    checked_runs = set()
    for path, plan_mtime, run_id, steps, gaps in entries:
        by_id = {item['id']: item for item in steps}
        label = f'docs/plans/{path.name}'
        if gaps:
            findings.append(_aggregate('step-id-unparsed', label, [item['token'] for item in gaps], [item['fragment'] for item in gaps],
                                       _hints(item['hint'] for item in gaps), f'{len(gaps)} step line(s) of {label} have no recognised step id'))
        if not by_id and not gaps:
            continue
        directories = _run_directories(root, run_id)
        plans.append(label)

        def fresh(moment):
            return moment >= int(plan_mtime) and stamp - moment <= limit

        checkpoints, ck_mtime, _directory = _newest_checkpoints(_run_logs(directories))
        if checkpoints is not None and run_id not in checked_runs:   # any age: the page ignores these lines for as long as they are there
            checked_runs.add(run_id)
            unread = checkpoint_log.unread_checkpoint_lines(checkpoints)
            if unread:
                numbers = [f'line {number}' for number in unread]
                findings.append(_aggregate('checkpoint-line-unreadable', label, numbers, numbers,
                                           'write `- HH:MM done: …; in progress: …`',
                                           f'{len(unread)} line(s) of checkpoints.md of the run are not read'))
        newest = None
        if checkpoints is not None and fresh(ck_mtime):
            _, items = checkpoint_log.parse_checkpoints(checkpoints)
            newest = items[-1]['text'] if items else None
        if newest is not None and run_id not in reported_runs:
            reported_runs.add(run_id)   # a plan with no readable step at all still gets `checkpoint-id-skipped` (the retro case)
            findings.extend(_checkpoint_id_findings(label, newest, run_steps.get(run_id, set())))
        if not by_id:
            continue
        marked = (checkpoint_log.ids_in_progress(newest) or []) if newest is not None else []
        if newest is not None:
            seen = set()
            for ids, has_sha in done_elements(newest):
                for step in ids:
                    if has_sha and step in by_id and not by_id[step]['done'] and step not in seen:
                        seen.add(step)
                        findings.append({'code': 'step-reported-unchecked', 'plan': label, 'step': step, 'blocking': True,
                                         'detail': f'`zrobione:` with a commit sha in the newest checkpoint, but the step is `[ ]` in {label}'})
        for directory in directories:
            try:
                opened = agent_runs.open_runs(agent_runs.read_events(directory))
            except (OSError, ValueError):
                continue
            for agent, item in opened.items():
                started = common.parse_iso(item.get('t')) if isinstance(item.get('t'), str) else None
                step = item.get('step')
                if (item.get('kind') != 'run' or started is None or not isinstance(step, str) or step not in by_id or not fresh(started.timestamp())
                        or covers(marked, step)):
                    continue
                if any(f['code'] == 'step-running-unmarked' and f['step'] == step and f['plan'] == label for f in findings):
                    continue
                findings.append({'code': 'step-running-unmarked', 'plan': label, 'step': step, 'blocking': True, 'agent': agent,
                                 'detail': f'open run {agent} ({item.get("role")}) of the step {step} is not in `w toku:` of the newest checkpoint'})
        if idle['plan'] is None:
            opened_phase = next((item['phase'] for item in steps if not item['done']), None)
            if opened_phase is not None:
                candidates = [item['id'] for item in steps if item['phase'] == opened_phase and not item['done'] and not covers(marked, item['id'])]
                if len(candidates) >= 2:
                    free = allowed if allowed is not None else resources.collect(root, busy=None)['allowed']
                    if free >= 1:
                        idle = {'allowed': free, 'steps': candidates, 'plan': label}
                        findings.append({'code': 'idle-capacity', 'plan': label, 'step': ', '.join(candidates), 'blocking': False,
                                         'detail': f'free capacity: {free} sub-agents; check whether the steps {", ".join(candidates)} can run in parallel'})
    findings.extend(_log_state_findings(root, open_plans, stamp))
    return {'schema': SCHEMA, 'plans': plans, 'findings': findings, 'blocking': any(item['blocking'] for item in findings), 'idle': idle}


def _aggregate(code, label, tokens_, fragments, hint, head):
    """One non-blocking finding of a plan: a count and the first 3 fragments."""
    shown = '; '.join(fragments[:3]) + (f'; and {len(fragments) - 3} more' if len(fragments) > 3 else '')
    return {'code': code, 'plan': label, 'step': ', '.join(tokens_[:3]), 'blocking': False, 'count': len(fragments),
            'detail': f'{head}: {shown}; {hint}'}


def _hints(hints):
    """The distinct hints in order of appearance, the first two (a mix of spellings gets each of its kinds named)."""
    return ' / '.join(list(dict.fromkeys(hints))[:2])


def _checkpoint_id_findings(label, newest, plan_ids):
    """`checkpoint-id-skipped` and `checkpoint-id-unknown` of the newest checkpoint line (see the module description)."""
    found = []
    skipped = [item for item in plan_text.report_warnings(newest) if item['reason'] in ('no-step-id', 'later-id')]
    if skipped:
        found.append(_aggregate('checkpoint-id-skipped', label, [item['fragment'].split()[0] for item in skipped if item['fragment']],
                                [item['fragment'] for item in skipped], _hints(plan_text.step_id_hint(item['reason']) for item in skipped),
                                f'{len(skipped)} element(s) of the newest checkpoint have no readable step id'))
    reported = list(dict.fromkeys((checkpoint_log.ids_in_progress(newest) or []) + checkpoint_log.ids_reported_done(newest)))
    unknown = [item for item in reported if item not in plan_ids and not any(covers([item], step) for step in plan_ids)] if plan_ids else []   # no readable step in the plans: nothing to compare with
    if unknown:
        found.append(_aggregate('checkpoint-id-unknown', label, unknown, unknown,
                                'write abbreviations in brackets after the step id, e.g. `F1.2 (K2)`',
                                f'{len(unknown)} id(s) at the start of an element of the newest checkpoint are no step of the plans of the run'))
    return found


def step_id_findings(root):
    """`[(plan path, reason)]` of the non-blocking warnings of `DOCTOR_CODES`, for `doctor`. Read only; never raises (fail-open)."""
    try:
        return [(item['plan'], f"{item['code']} {item['step']}: {item['detail']}")
                for item in analyze(root, allowed=0)['findings'] if item['code'] in DOCTOR_CODES]
    except Exception:   # noqa: BLE001 - a diagnostic never breaks `doctor`
        return []


def render(report):
    if not report['findings']:
        return 'plan-fresh: no findings'
    return '\n'.join(f"{'BLOCK' if item['blocking'] else 'info '} {' '.join(filter(None, (item['code'], item['step'])))}: {item['detail']}"
                     for item in report['findings'])


def plan_findings(root):
    """`[(plan path, reason)]` of the BLOCKING findings, for `doctor`. Read only; never raises (fail-open)."""
    try:
        return [(item['plan'], f"{item['code']} {item['step']}: {item['detail']}; tick `[x]` with the sha after the review PASS, "
                               'move a step that waits for the review to `w toku: <step> (review)`, close the run with `agent-run end`')
                for item in analyze(root, allowed=0)['findings'] if item['blocking']]
    except Exception:   # noqa: BLE001 - a diagnostic never breaks `doctor`
        return []


def cmd_plan_fresh(args):
    try:
        report = analyze(resources.project_root(args.path))
    except (OSError, ValueError):
        report = {'schema': SCHEMA, 'plans': [], 'findings': [], 'blocking': False, 'idle': {'allowed': None, 'steps': [], 'plan': None}}
    print(json.dumps(report, ensure_ascii=False) if args.json else render(report))
    return 0


def register(subparsers):
    parser = subparsers.add_parser('plan-fresh', help='Is the in_progress plan as fresh as the checkpoints and the log of sub-agent runs; read only',
                                   description='Compare the in_progress plan with the checkpoints and the log of sub-agent runs and report findings: a step reported done but still unchecked, a running step not marked in progress, spare capacity. Read only.')
    parser.add_argument('path', nargs='?', default='.', help='project directory (default: .)')
    parser.add_argument('--json', action='store_true', help='print the report as JSON')
    parser.set_defaults(func=cmd_plan_fresh)
