"""The run of a plan of `dashboard.plans` (CORE-2120-KOKPIT-PLANY, review K7 M1): progress, checkpoints and tests read from the worktree that holds the run.

A plan of another repository (`readOnly`) has no page of its own, but its `Przebieg:` line names a run directory that a visible worktree of the server may hold.
`run_view` reads that directory (and nothing else): `<root>/.skillsync/runs/<run-id>` through `plan_docs.run_dir` (the run id must match the pattern of a run id, no link
on the way), the log `checkpoints.md` through `doc_open` (no link, secrets masked) and the event files of the tests through `dashboard.tests`. The `root` is the root
of a REGISTERED, visible tab (the caller takes it from the link of the plan); no path from a request or from the plan reaches the file system.

The answer is small and has no absolute path: `{id, start, lastReportAt, checkpoints[], checkpointsTotal, inProgress[], reported[], tests}`."""
from __future__ import annotations

from datetime import datetime, timezone

from .. import doc_open, plan_docs
from ..checkpoint_log import ids_in_progress, ids_reported_done, parse_checkpoints
from ..doctext import MAX_DOC_BYTES, read_masked
from ..plan_text import parse_progress
from . import tests as dashboard_tests

MAX_CHECKPOINTS = 40   # the newest entries of the log
MAX_SECTIONS = 30      # the steps with tests listed
MAX_IDS = 60


def _iso(moment):
    return datetime.fromtimestamp(moment or 0, timezone.utc).isoformat(timespec='seconds')


def _tests(root, run_id, phases):
    """A compact list of the tests of the run (the newest attempt of every step), or None without event files."""
    try:
        tests, _steps = dashboard_tests.build_tests(root, run_id, phases)
    except Exception:   # noqa: BLE001 - the tests never take the document down
        return None
    if not tests:
        return None
    sections = []
    for section in tests.get('sections', [])[:MAX_SECTIONS]:
        latest = section['attempts'][0]
        step = section.get('step') or {}
        sections.append({'step': step.get('id'), 'title': step.get('title'), 'state': section['state'], 'counts': dict(latest.get('counts') or {})})
    return {'failedTotal': tests.get('failedTotal', 0), 'runningTotal': tests.get('runningTotal', 0), 'sections': sections}


def run_view(root, run_id, plan_text):
    """The run `run_id` of the worktree `root` for the plan with the text `plan_text`, or None (no such run directory, a link, a run id of another shape)."""
    directory = plan_docs.run_dir(root, run_id)
    if directory is None:
        return None
    out = {'id': run_id, 'start': None, 'lastReportAt': None, 'checkpoints': [], 'checkpointsTotal': 0, 'inProgress': [], 'reported': []}
    log = directory / 'checkpoints.md'
    try:   # the file that is opened is the file that is read; a link, a gap, no regular file: no log
        with doc_open.open_doc(root, log) as doc:
            text, moment = read_masked(log, MAX_DOC_BYTES, root, doc), doc.info.st_mtime
    except OSError:
        text, moment = None, None
    if text is not None:
        start, items = parse_checkpoints(text)
        out['start'], out['lastReportAt'] = start, _iso(moment)
        out['checkpointsTotal'] = len(items)
        out['checkpoints'] = list(reversed(items))[:MAX_CHECKPOINTS]
        reported = []
        for item in items:
            reported += [sid for sid in ids_reported_done(item['text']) if sid not in reported]
        out['reported'] = reported[-MAX_IDS:]
        for item in reversed(items):
            ids = ids_in_progress(item['text'])
            if ids is not None:
                out['inProgress'] = ids[:MAX_IDS]
                break
    tests = _tests(root, run_id, parse_progress(plan_text))
    if tests is not None:
        out['tests'] = tests
    return out
