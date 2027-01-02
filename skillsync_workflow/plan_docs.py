"""Plan, spec and run documents of a project on disk: listing (`list_plans`, `list_specs`, `choose_plan`), the run records
(`run_records`, `record_files`, `newest_record`), `resolve_doc` and the document caches. Moved in M3 (CORE-2110-M3) from
`dashboard` so that `workflow` lists plans without importing the status page; `dashboard` imports these names from here."""
from __future__ import annotations

import hashlib
import itertools
import os
from pathlib import Path
import re
import stat
import threading
import time

from . import doc_open
from .common import masking_secrets
from .doctext import MAX_DOC_BYTES, read_masked
from .plan_text import HEADER_BYTES, doc_status, first_token, parse_header, parse_progress
from .plan_worktree_link import header_values


DOC_DIRS = ('docs/specs', 'docs/plans', 'docs/design', 'docs/domain')

RUNS_DIR = '.skillsync/runs'

# Like the run pattern of quality.py: the first character is alphanumeric (no leading dot, so neither `.` nor `..` as a
# whole id) and `/` is not allowed; `..` inside an id (`a..b`) is not excluded. Use `fullmatch`/`run_dir`: `$` of `match`
# also accepts a trailing newline.
RUN_ID_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$')

RECORD_ATTEMPT_RE = re.compile(r'(?P<run>.+)\.[0-9]+')   # the stem of `<run-id>.<number>.json` (the records of a repeated run)

STATUS_RANK = {'in_progress': 0, 'approved': 1, 'draft': 2, 'done': 3}  # done: the last closed one (time for CP/READY)



def _posix_rel(root, path):
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return None



def is_allowed_rel(rel):
    """Allowlist of a relative path (no disk access)."""
    if not rel or '\x00' in rel or '\\' in rel or rel.startswith('/') or not rel.endswith('.md'):
        return False
    parts = rel.split('/')
    if any(part in ('', '.', '..') for part in parts):
        return False
    if re.fullmatch(r'\.skillsync/runs/[^/.][^/]*/[^/.][^/]*\.md', rel):
        return True
    if any(part.startswith('.') for part in parts):
        return False
    return any(rel.startswith(directory + '/') for directory in DOC_DIRS)



_RESOLVE_CACHE: dict = {}

_REPARSE_ATTRIBUTE = 0x400   # FILE_ATTRIBUTE_REPARSE_POINT: a junction or another reparse point on Windows



def _doc_chain(root_text, rel):
    """`(stamps, literal path)` of every entry from the filesystem anchor down to `rel` under `root_text`, read with `lstat` only; None when
    the answer for that path must not be kept: an entry that is a link or a reparse point, a missing one, a last one that is not a regular
    file, a file system without file identities, or a directory from the root down that changed less than `DOC_SETTLE_NS` ago.
    Entries above the root are part of it: one of them replaced by a link to the same directory changes the spelling of a fresh answer.
    The times of the directories from the root down are part of it: a rename that changes only the case of a name keeps every identity,
    and on Windows a fresh answer follows the new case (and the allowlist may refuse it)."""
    now = time.time_ns()
    base = Path(root_text)
    names = [*base.parts[1:], *rel.split('/')]
    root_at, current, stamps = len(base.parts) - 1, base.anchor, []
    for index in range(len(names) + 1):
        if index:
            current = os.path.join(current, names[index - 1])
        try:
            info = os.lstat(current)
        except (OSError, ValueError):
            return None
        mode, last = info.st_mode, index == len(names)
        if (stat.S_ISLNK(mode) or getattr(info, 'st_file_attributes', 0) & _REPARSE_ATTRIBUTE or not info.st_ino
                or not (stat.S_ISREG(mode) if last else stat.S_ISDIR(mode))):
            return None
        if last or index < root_at:
            stamps.append((info.st_dev, info.st_ino))
            continue
        if now - max(info.st_mtime_ns, info.st_ctime_ns) < DOC_SETTLE_NS:
            return None
        stamps.append((info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns))
    return tuple(stamps), current



def resolve_doc(root, rel):
    """An allowlisted `*.md` file under the project; resists `..`, absolute paths and symlinks leading outside.

    An answer is kept per (root, rel) and given again only while `_doc_chain` reads the same: the root is spelled as its own real path, no
    entry on the way is a link, and every entry is the one seen then. Anything else, and every refusal, is resolved at each call."""
    if not rel or not is_allowed_rel(rel):
        return None
    key = (str(Path(root)), rel)
    with _PLAN_CACHE_LOCK:
        hit = _RESOLVE_CACHE.get(key)
    if hit is not None:
        chain = _doc_chain(*key)
        if chain is not None and chain[0] == hit[0]:
            return hit[1]
    root_real = Path(root).resolve()
    # read BEFORE the resolution: a change during it leaves the stamps of the old state, so the next call resolves again
    chain = _doc_chain(*key) if str(root_real) == key[0] else None
    try:
        target = (root_real / rel).resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    real_rel = _posix_rel(root_real, target)
    if real_rel is None or not is_allowed_rel(real_rel) or not target.is_file():
        return None
    if chain is not None and str(target) == chain[1]:
        _cache_put(_RESOLVE_CACHE, key, (chain[0], target), DOC_CACHE_MAX)
    return target



def _mtime(path):
    """`st_mtime` of a regular file, from an open handle; a link or anything but a regular file is None (its target's time does not count)."""
    try:
        info = doc_open.doc_stat(path.parent, path)
    except (TypeError, AttributeError):
        return None
    return info.st_mtime if info is not None else None



PLAN_CACHE_MAX = 4096   # one entry per plan/spec path (16 tabs x ~250 files fit); at the limit the oldest quarter goes, never the whole cache

_PLAN_CACHE: dict = {}

_SPEC_CACHE: dict = {}

_RECORD_CACHE: dict = {}

_PLAN_CACHE_LOCK = threading.Lock()



def _cache_put(cache, key, value, limit=None):
    """Store under the lock of `_PLAN_CACHE_LOCK`; a full cache drops its oldest quarter (insertion order) so a large project does not thrash."""
    limit = limit or PLAN_CACHE_MAX
    with _PLAN_CACHE_LOCK:
        if key not in cache and len(cache) >= limit:
            for old in list(itertools.islice(cache, max(1, limit // 4))):
                del cache[old]
        cache[key] = value



def _kept_stamp(stamp, now, info, mark=None):
    """The stamp to keep with a parsed file: `stamp` for a settled one (`DOC_SETTLE_NS`, the age at `now`, taken BEFORE `stat`) read with the
    secrets of `mark` still there, else None. An entry with None is never a hit; its content stays for `Board.waiting_signature`."""
    settled = now - max(info.st_mtime_ns, info.st_ctime_ns) >= DOC_SETTLE_NS
    return stamp if settled and (mark is None or _secrets_mark() == mark) else None



def _lstat_key(path):
    """`(gone, key)` of the file at `path` seen by `lstat` (a link is not followed): `gone` True when it cannot be stat'ed at all; `key` the tuple that
    a cached answer is checked with before any open, or None when the path may not be trusted by it (not a regular file, a link, an inode of 0 that
    some file systems give). A link or a junction put in place of the file is another type, inode or size, so it never keeps the old key."""
    try:
        info = os.lstat(path)
    except (OSError, ValueError):
        return True, None
    if not stat.S_ISREG(info.st_mode) or not info.st_ino:
        return False, None
    return False, (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns, stat.S_IFMT(info.st_mode))



def _lstat_matches(key, info):
    """Whether the key of `_lstat_key` taken BEFORE an open describes the file that was opened (`info` of the open file): when a file was replaced in
    between, the entry is kept without the pre-key and the next call opens again."""
    return key is not None and key[0] == info.st_dev and key[1] == info.st_ino and key[2] == info.st_size and key[3] == info.st_mtime_ns



def _with_pre(cache, key, hit, pre, info):
    """The entry `hit` found by the stamp of the open file, given the key of `lstat` when it had none (the first read saw the file change between the
    `lstat` and the open): the next call is then answered without an open."""
    if len(hit) > 2 and hit[2] is None and _lstat_matches(pre, info):
        _cache_put(cache, key, (*hit[:2], pre, *hit[3:]))
    return hit



def _prefiltered(cache, key, path, mark, *limits):
    """`(answer, pre)` before any open of a document read with a `root`: `answer` is the entry kept for `key` (stamp, content, pre-key, mtime) when the `lstat` key of `path` is the one
    stored with it (a settled entry read with the same secrets; the content was read through a handle that followed no link, and nothing is read
    again here), else None; `pre` the key for storing a new entry. `answer` False: the file is gone (its entry is dropped)."""
    gone, pre = _lstat_key(path)
    if gone:
        with _PLAN_CACHE_LOCK:
            cache.pop(key, None)
        return False, None
    if pre is None:
        return None, None
    with _PLAN_CACHE_LOCK:
        hit = cache.get(key)
    if hit is not None and hit[0] is not None and hit[0][1:] == (mark, *limits) and len(hit) > 2 and hit[2] == pre:
        return hit, pre
    return None, pre



def _open_for_read(path, target, root):
    """`(info, doc)` of a document for one read: with a `root` through `doc_open` (no link on the way is followed; `target` is the path that
    `resolve_doc` returned, `path` the one of the listing), the `os.stat_result` is that of the OPEN file and `doc` the handle the caller closes;
    without a `root` as before, a `stat` and no handle. `(None, None)` when the file cannot be opened: it is not a document any more."""
    try:
        if root is None:
            return os.stat(path), None
        doc = doc_open.open_doc(root, path if target is None else target)
    except OSError:
        return None, None
    return doc.info, doc



def _header_prefix(text):
    """The first `HEADER_BYTES` bytes of the (masked) text: what `read_masked(path, HEADER_BYTES)` gave, so a plan parsed from one whole read
    has the same title, status and `Milestone:` line as before."""
    return text if len(text) <= HEADER_BYTES // 4 else text[:HEADER_BYTES].encode('utf-8')[:HEADER_BYTES].decode('utf-8', 'ignore')



def _plan_content(path, mark=None, target=None, root=None):
    """(title, status, spec, run, complete, milestone, mtime) of a plan file, parsed once per key of `_doc_content` (path, `_doc_stamp`,
    environment secrets `mark`; a file written a moment ago is parsed at every call): `build_status` runs on every change of the project and
    on every poll, and a plan is read whole to count its steps. None when unreadable (also: a link, a FIFO, gone since it was checked).
    With a `root` the file is opened by `doc_open` and read once from that handle (the header is the prefix of the same text); a hit in the
    cache costs a stat only and closes the handle at once. `milestone`: `(value, line, "M<n>/P<k>" or None)` of its `Milestone:` header
    line, or None; new fields of the tuple go to its end (`dashboard_http.waiting_signature` reads the spec at index 2); `mtime` is the
    `st_mtime` of the same open file. After `mtime`: `links`, the validated lines of the header for the list of plans
    (`plan_worktree_link.header_values`: `card`, `release`, `directory`, `branch`), `steps`, `(done, total)` of the steps of `## Progress`,
    and `statusText`, the status line cut to `STATUS_TEXT_MAX` characters (`plan_text.doc_status`). Time-dependent parts (`activity`, `runAlive`) are never cached: they come from the run directory and the record files on every
    call."""
    now = time.time_ns()
    mark = _secrets_mark() if mark is None else mark
    key, pre = str(path), None
    if root is not None:
        answer, pre = _prefiltered(_PLAN_CACHE, key, path if target is None else target, mark)
        if answer is False:
            return None
        if answer is not None:
            return answer[1]
    info, doc = _open_for_read(path, target, root)
    if info is None:
        return None
    try:
        stamp = (_doc_stamp(info), mark)
        with _PLAN_CACHE_LOCK:
            hit = _PLAN_CACHE.get(key)
        if hit is not None and hit[0] == stamp:
            return _with_pre(_PLAN_CACHE, key, hit, pre, info)[1]
        try:
            text = read_masked(path if target is None else target, MAX_DOC_BYTES, root, doc)
        except OSError:
            return None
        head = _header_prefix(text)
        title, fields = parse_header(head)
        steps = [step for phase in parse_progress(text) for step in phase['steps']]
        content = (title, doc_status(head)[0], first_token(fields.get('spec')), first_token(fields.get('przebieg')),
                   bool(steps) and all(step['done'] for step in steps), _milestone_line(head), info.st_mtime,
                   header_values(fields), (sum(1 for step in steps if step['done']), len(steps)), doc_status(head)[1])
        _cache_put(_PLAN_CACHE, key, (_kept_stamp(stamp, now, info, mark), content, pre if _lstat_matches(pre, info) else None))
        return content
    finally:
        if doc is not None:
            doc.close()



def _milestone_line(text):
    """`(value, line, "M<n>/P<k>" or None)` of the `Milestone:` line in the (masked) header of a plan, or None; never raises."""
    if 'Milestone:' not in text:
        return None
    try:
        from . import milestone_cli
        found = milestone_cli.plan_link(text, masked=True)
        return None if found is None else (found[0], found[1], milestone_cli.link_target(found[0]))
    except Exception:   # noqa: BLE001 - a plan row never breaks the page
        return None



def plan_sketch(status_text):
    """True when the status line of a plan (`statusText`, cut to `STATUS_TEXT_MAX`) marks a sketch: the plan is still being written, so it
    neither waits for GO implement nor gets its consent button. Case does not matter."""
    text = (status_text or '').lower()
    return any(word in text for word in ('szkic', 'sketch', 'czeka na spec', 'waiting for spec'))



def plan_go_implement_signal(status_text):
    """True when the status line of a plan (`statusText`) says that it waits for GO implement, in Polish or English; case does not matter."""
    text = (status_text or '').lower()
    return any(phrase in text for phrase in ('czeka na go implement', 'waiting for go implement'))



def plan_awaits(status, status_text, spec_status):
    """The additive field `awaits` of a plan row: `"goImplement"` or None. `spec_status`: None when the plan has no `Spec:` line, `"missing"`
    when the line names no readable spec of the project, otherwise the status word of that spec. A `draft` plan that is no sketch waits for
    GO implement when its spec is `approved`; a plan without a `Spec:` line, when its status line says so. A plan whose spec line leads
    nowhere, or to a spec in another state, does not: the signal of the status line is not read then."""
    if status != 'draft' or plan_sketch(status_text):
        return None
    if spec_status is None:
        return 'goImplement' if plan_go_implement_signal(status_text) else None
    return 'goImplement' if spec_status == 'approved' else None



def _row_awaits(root, resolve, mark, status, status_text, spec):
    """`plan_awaits` for a row of `list_plans`: the status of the spec is read at every call through `_spec_header` (its own cache, checked
    by the stamp of the spec file), never kept with the plan in `_PLAN_CACHE`, so GO plan on the spec alone changes the label. Only a `draft`
    plan that is no sketch and has a `Spec:` line reads the spec."""
    if status != 'draft' or plan_sketch(status_text) or not spec:
        return plan_awaits(status, status_text, None if not spec else 'missing')
    resolved = resolve(root, spec)
    header = _spec_header(root / spec, mark, resolved, root) if resolved is not None else None
    # a spec without a status line is a spec in another state, never "no `Spec:` line" (None): the signal of the status line is not read then
    return plan_awaits(status, status_text, 'missing' if header is None else header[1] or 'unknown')



def list_plans(root, resolve=None):
    resolve = resolve or resolve_doc
    plans, listed = [], None   # `listed`: `record_files`, one listing a call and only when an incomplete open plan asks
    mark = _secrets_mark()
    for path in sorted((root / 'docs/plans').glob('*.md')):
        rel = _posix_rel(root, path)
        resolved = resolve(root, rel) if rel is not None else None
        if resolved is None:
            continue
        content = _plan_content(path, mark, resolved, root)
        if content is None:
            continue
        title, status, spec, run, complete, milestone, mtime, links, steps, status_text = content
        mtime = mtime or 0
        alive, activity = False, mtime
        directory = run_dir(root, run)
        if directory is not None:
            alive = True
            activity = max([activity] + [stamp for stamp in (_mtime(directory / name) for name in ('checkpoints.md', 'approvals.jsonl'))
                                         if stamp])
        if run and not complete and STATUS_RANK.get(status, STATUS_RANK['done']) < STATUS_RANK['done']:
            listed = listed or record_files(root)
            newest = newest_record(run_records(root, run, listed))
            if newest is not None:
                alive, activity = True, max(activity, newest)
        row = {'path': rel, 'title': title or path.stem, 'status': status,
               'spec': spec, 'run': run, 'mtime': mtime,
               'complete': complete, 'runAlive': alive, 'activity': activity}
        if milestone is not None:   # additive: only a plan with the `Milestone:` line
            if milestone[2]:
                row['milestone'] = milestone[2]
            row['milestoneLine'] = (milestone[0], milestone[1])
        for key in ('card', 'release'):   # additive: only a plan with a valid `Karta:`/`Wydanie:` line
            if links[key]:
                row[key] = links[key]
        if steps[1]:
            row['steps'] = {'done': steps[0], 'total': steps[1]}
        awaits = _row_awaits(root, resolve, mark, status, status_text, spec)
        if awaits is not None:   # additive: only a draft plan that waits for GO implement
            row['awaits'] = awaits
        for key in ('directory', 'branch'):   # for the link plan -> worktree (`plan_worktree_link.link_from_header`), not part of the contract
            if links[key]:
                row[key + 'Line'] = links[key]
        plans.append(row)
    return plans



def list_specs(root, resolve=None):
    resolve = resolve or resolve_doc
    specs, mark = [], _secrets_mark()
    for path in sorted((root / 'docs/specs').glob('*.md')):
        rel = _posix_rel(root, path)
        resolved = resolve(root, rel) if rel is not None else None
        if resolved is None:
            continue
        header = _spec_header(path, mark, resolved, root)
        if header is None:
            continue
        specs.append({'path': rel, 'title': header[0] or path.stem, 'status': header[1], 'mtime': header[2] or 0})
    return specs



def _spec_header(path, mark=None, target=None, root=None):
    """(title, status, mtime) of a spec header, parsed once per key like `_plan_content` (same reader, same arguments); None when unreadable."""
    now = time.time_ns()
    mark = _secrets_mark() if mark is None else mark
    key, pre = str(path), None
    if root is not None:
        answer, pre = _prefiltered(_SPEC_CACHE, key, path if target is None else target, mark)
        if answer is False:
            return None
        if answer is not None:
            return answer[1]
    info, doc = _open_for_read(path, target, root)
    if info is None:
        return None
    try:
        stamp = (_doc_stamp(info), mark)
        with _PLAN_CACHE_LOCK:
            hit = _SPEC_CACHE.get(key)
        if hit is not None and hit[0] == stamp:
            return _with_pre(_SPEC_CACHE, key, hit, pre, info)[1]
        try:
            text = read_masked(path if target is None else target, HEADER_BYTES, root, doc)
        except OSError:
            return None
        header = (parse_header(text)[0], doc_status(text)[0], info.st_mtime)
        _cache_put(_SPEC_CACHE, key, (_kept_stamp(stamp, now, info, mark), header, pre if _lstat_matches(pre, info) else None))
        return header
    finally:
        if doc is not None:
            doc.close()



def _plan_rank(plan):
    """`STATUS_RANK`, except an orphan: an `in_progress`/`approved` plan whose steps are all checked and whose run directory
    does not exist is finished work nobody closed, so it ranks like `done` and cannot hide a plan that is being worked on."""
    rank = STATUS_RANK[plan['status']]
    if plan['status'] in ('in_progress', 'approved') and plan.get('complete') and not plan.get('runAlive'):
        return STATUS_RANK['done']
    return rank



def choose_plan(plans):
    """The plan being worked on: lowest rank (`in_progress`, `approved`, `draft`, last `done`; an orphan counts as `done`),
    then a plan with an existing run first (its directory, or for an incomplete plan its records), then the freshest activity
    (run `checkpoints.md`/`approvals.jsonl`, the records of an incomplete plan, plan mtime), then the dated name and mtime (the run and the activity count only for the open ranks, never for `done` or an orphan)."""
    candidates = [plan for plan in plans if plan['status'] in STATUS_RANK]
    if not candidates:
        return None
    newest_first = sorted(candidates, key=lambda plan: (plan['path'], plan['mtime']), reverse=True)
    def key(plan):
        rank = _plan_rank(plan)
        if rank >= STATUS_RANK['done'] or not plan.get('runAlive'):
            return (rank, 1, 0)       # closed work and plans without a run keep the dated-name order
        return (rank, 0, -plan.get('activity', 0))
    return sorted(newest_first, key=key)[0]



def runs_root(root):
    """`.skillsync/runs` when it is a directory and neither it nor `.skillsync` is a symlink (the rule of `build_metrics`
    and `status.record_approval`); otherwise None, and the dashboard reads nothing from runs."""
    runs = root / RUNS_DIR
    if (root / '.skillsync').is_symlink() or runs.is_symlink() or not runs.is_dir():
        return None
    return runs



def run_dir(root, run_id):
    """`.skillsync/runs/<run-id>` as an existing directory with no symlink on the way, or None."""
    runs = runs_root(root)
    if runs is None or not isinstance(run_id, str) or not RUN_ID_RE.fullmatch(run_id):
        return None
    path = runs / run_id
    return path if path.is_dir() and not path.is_symlink() else None



def record_files(root):
    """`(runs, {run id: [file names]})` of the checkpoint record files `<run-id>.json` and `<run-id>.<number>.json` from ONE listing of
    `.skillsync/runs`; `(None, {})` without a safe directory (`runs_root`)."""
    runs = runs_root(root)
    if runs is None:
        return None, {}
    try:
        names = sorted(os.listdir(runs))
    except OSError:
        return runs, {}
    index = {}
    for name in names:
        if not name.endswith('.json'):
            continue
        stem = name[:-len('.json')]
        index.setdefault(stem, []).append(name)
        attempt = RECORD_ATTEMPT_RE.fullmatch(stem)
        if attempt:
            index.setdefault(attempt.group('run'), []).append(name)
    return runs, index



def _record_file(path):
    """`{step: (time, status)}`: the newest record of every step of one record file, read once per (path, `_doc_stamp`; a file written a
    moment ago at every call) and closed at once (on Windows an open file would block the `os.replace` of `checkpoint`). A symlink,
    anything but a regular file, a file over the limit, a damaged file and a benchmark file give {}; a record without a usable
    `recorded_at` is left out. The entry is looked up and stored with the stamp of `lstat` by the path, kept only when dev, inode, size and
    mtime of that `lstat` agree with the open handle: on Windows `st_ctime` by the name differs from the one of the handle."""
    now = time.time_ns()
    try:
        info = path.lstat()
    except OSError:
        return {}
    if not stat.S_ISREG(info.st_mode):
        return {}
    key, stamp = str(path), _doc_stamp(info)
    with _PLAN_CACHE_LOCK:
        hit = _RECORD_CACHE.get(key)
    if hit is not None and hit[0] == stamp:
        return hit[1]
    from . import runs as _runs  # lazy: the record reader is needed only for a project that has record files
    found = {}
    try:
        doc = doc_open.open_doc(path.parent, path)
    except OSError:
        return {}   # a link put in the place of the file, or the file is gone: nothing from it, nothing cached
    # the stamp of `lstat`, the one the next call looks up with, when it saw the file that is read; else no stamp and the next call reads again
    same = info.st_ino != 0 and _lstat_matches((info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns), doc.info)   # an inode of 0 is not trusted (`_lstat_key`)
    try:
        data = _runs._read(path, doc=doc)
        for record in [] if 'benchmark' in data else data['checkpoints']:
            moment = _runs._recorded_at(record)
            if moment is None:
                continue
            at, step = moment.timestamp(), record['step']
            if step not in found or at >= found[step][0]:
                found[step] = (at, record['status'])
    except OSError:
        return {}   # not cached: a file that cannot be read now is read again at the next call
    except (ValueError, KeyError, TypeError, RecursionError, OverflowError, AttributeError):
        found = {}
    _cache_put(_RECORD_CACHE, key, (_kept_stamp(stamp, now, doc.info) if same else None, found))
    return found



def run_records(root, run_id, listed=None):
    """`{step: (time, status)}` of the newest record of every step of the run, over all its record files; the run directory is not needed,
    but a symlinked one hides the records. A time from the future is cut to now. `listed`: a `record_files` result to reuse."""
    if not isinstance(run_id, str) or not RUN_ID_RE.fullmatch(run_id):
        return {}
    runs, index = listed or record_files(root)
    if runs is None or (runs / run_id).is_symlink():
        return {}
    latest = {}
    for name in index.get(run_id, ()):
        for step, found in _record_file(runs / name).items():
            if step not in latest or found[0] >= latest[step][0]:
                latest[step] = found
    now = time.time()
    return {step: (min(at, now), status) for step, (at, status) in latest.items()}



def newest_record(records):
    """The time of the newest record of `run_records`, or None."""
    return max((at for at, _status in records.values()), default=None)



DOC_CACHE_MAX = 16384   # one small entry per document file; above 16 tabs x ~300 documents, so a full server does not thrash

DOC_SETTLE_NS = 2_000_000_000   # a file written less than this ago is not kept: a second write in the same timestamp tick leaves `stat` unchanged



def _secrets_mark():
    """Digest of the environment secrets that `read_masked` masks with (in their order): a part of the key of `_doc_content`."""
    return hashlib.sha256('\0'.join(masking_secrets()).encode('utf-8', 'surrogatepass')).digest()



def _doc_stamp(info):
    return info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns, info.st_size
