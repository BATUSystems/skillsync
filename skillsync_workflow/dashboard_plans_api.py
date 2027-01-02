"""The list of the plans of a whole Kokpit server (`GET /api/plans`, CORE-2120-KOKPIT-PLANY K4): the plans of every visible tab and the plans of the
repositories of `dashboard.plans`, each with the worktree it is realised in.

The module knows neither HTTP nor the registry of tabs: it gets the roots of the tabs (`TabRoot`), the linker's views of the visible and of the hidden
worktrees (`plan_worktree_link.entry_view`, `hidden_view`) and the files of the plan sources (`dashboard_plan_sources.read_plans`), and returns rows without a
single absolute path. Nothing is written anywhere; a plan of a plan source is read-only (`readOnly`).

Rules:
- one row per plan: the copies of a plan in several worktrees (the same relative path and the same blob sha) are one row (`copies`, as the history does);
  when the copies of one path differ, the row is the copy of the linked worktree, else the newest one;
- the id of a plan is `plan_worktree_link.plan_id` of (the source, the relative path): the source of the plans of the project is `PROJECT_SOURCE`, the source
  of a plan of `dashboard.plans` is its `Source.id`; a collision of two ids leaves the later plan out of the list;
- the link plan -> worktree is `plan_worktree_link.link_plan`; the time of the last write of the run (`Przebieg:`) in a worktree decides only among
  worktrees of one name; a plan of a plan source whose `Katalog:` says nothing is linked to the worktree that holds its run directory (reason `run`);
- the list is cut to `MAX_ROWS` rows (`truncated`), a tab to its `MAX_PER_TAB` newest plans."""
from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple

from . import dashboard_history, plan_docs
from . import protocol_tokens as tokens
from . import plan_worktree_link as link
from .common import redact
from .plan_text import doc_status, first_token, parse_header, parse_progress

SCHEMA = 1
PROJECT_SOURCE = 'project'
MAX_ROWS = 600
MAX_PER_TAB = 300
RUN_KEY = tokens.names('run')[0].rstrip(':').lower()   # the key of the run line in `parse_header` (the header keys are lower case)
MAX_RUN_FILES = 400   # files of a run directory looked at for the time of its last write


class TabRoot(NamedTuple):
    id: str
    name: str
    root: Path


# --- the stamp: what changes when the answer may change (stat only, no file is read)

def _info(path):
    try:
        info = os.lstat(path)
    except OSError:
        return None
    return info.st_mtime_ns, info.st_ctime_ns, info.st_size, info.st_ino


def _dir_stamp(directory):
    """The stamp of the `*.md` files of one directory (and of the directory itself), `None` when it cannot be listed."""
    found = []
    try:
        with os.scandir(directory) as entries:
            for entry in entries:
                if entry.name.endswith('.md'):
                    try:
                        info = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    found.append((entry.name, info.st_mtime_ns, info.st_ctime_ns, info.st_size, info.st_ino))
    except OSError:
        return None
    found.sort()
    return _info(directory), tuple(found)


def stamp(tabs, sources=()):
    """The stamp of the plan and spec files of the tabs and of the plan sources (and of the directories of the runs): equal stamps, equal answer. A write
    into an existing file of a run, or into a spec outside `docs/specs`, does not change the stamp: the caller adds a maximum age."""
    from . import dashboard_plan_sources
    parts = [(tab.id, str(tab.root), _dir_stamp(tab.root / 'docs' / 'plans'), _dir_stamp(tab.root / 'docs' / 'specs'), _info(tab.root / plan_docs.RUNS_DIR))
             for tab in tabs]   # `docs/specs`: GO plan changes the spec only, and `awaits` of a row follows it
    for source in sources:
        names, _cut = dashboard_plan_sources.list_names(source)
        base = os.path.join(source.path, *dashboard_plan_sources.PLANS_DIR)
        parts.append((source.id, tuple((name, _info(os.path.join(base, name))) for name in names)))
    return tuple(parts)


# --- the time of the last write of a run in a worktree

def run_time(root, run, listed=None):
    """Time of the last write of the run `run` in the worktree `root`: its directory, the files in it and its checkpoint records; None without any."""
    if not run:
        return None
    stamps = []
    directory = plan_docs.run_dir(root, run)
    if directory is not None:
        try:
            stamps.append(os.stat(directory).st_mtime)
            with os.scandir(directory) as entries:
                for count, entry in enumerate(entries):
                    if count >= MAX_RUN_FILES:
                        break
                    try:
                        stamps.append(entry.stat(follow_symlinks=False).st_mtime)
                    except OSError:
                        continue
        except OSError:
            pass
    newest = plan_docs.newest_record(plan_docs.run_records(root, run, listed))
    if newest is not None:
        stamps.append(newest)
    return max(stamps) if stamps else None


# --- parsing the plan of a plan source

def parse_source_plan(file):
    """The row of one plan file of a plan source (`dashboard_plan_sources.read_document`/`read_plans` row), shaped as the rows of `plan_docs.list_plans`."""
    text = redact(file['text'])
    head = plan_docs._header_prefix(text)
    title, fields = parse_header(head)
    steps = [step for phase in parse_progress(text) for step in phase['steps']]
    links = link.header_values(fields)
    rel = file['path']
    row = {'path': rel, 'title': title or os.path.splitext(os.path.basename(rel))[0], 'status': doc_status(head)[0],
           'spec': first_token(fields.get('spec')), 'run': first_token(fields.get(RUN_KEY)), 'mtime': file.get('mtime') or 0}
    milestone = plan_docs._milestone_line(head)
    if milestone is not None and milestone[2]:
        row['milestone'] = milestone[2]
    for key in ('card', 'release'):
        if links[key]:
            row[key] = links[key]
    if steps:
        row['steps'] = {'done': sum(1 for step in steps if step['done']), 'total': len(steps)}
    for key in ('directory', 'branch'):
        if links[key]:
            row[key + 'Line'] = links[key]
    return row


# --- the link of one plan

def _worktree(found):
    """The `worktree` object of a row: `{id, name, branch, state, reason}` and `candidates` (names) only when there are some."""
    out = {'id': found['id'], 'name': found['name'], 'branch': found['branch'], 'state': found['state'], 'reason': found['reason']}
    if found['candidates']:
        out['candidates'] = list(found['candidates'])
    return out


class _Linker:
    def __init__(self, tabs, entries, hidden):
        self.tabs = {tab.id: tab for tab in tabs}
        self.entries = list(entries)
        self.hidden = list(hidden)
        self._times: dict = {}
        self._listed: dict = {}

    def run_time(self, tab_id, run):
        key = (tab_id, run)
        if key not in self._times:
            tab = self.tabs.get(tab_id)
            if tab is None:
                self._times[key] = None
            else:
                if tab_id not in self._listed:
                    self._listed[tab_id] = plan_docs.record_files(tab.root)
                self._times[key] = run_time(tab.root, run, self._listed[tab_id])
        return self._times[key]

    def entries_for(self, row):
        """The entries with the time of the run of the plan, only for the worktrees whose name the plan names more than once (the time decides only there)."""
        parsed = link.parse_directory(row.get('directoryLine'))
        run = row.get('run')
        if parsed['kind'] != 'name' or not run:
            return self.entries
        same = [item for item in self.entries if item['name'].casefold() == parsed['name'].casefold()]
        if len(same) < 2:
            return self.entries
        return [dict(item, run_time=self.run_time(item['id'], run)) if item in same else item for item in self.entries]

    def link(self, row, holders=None):
        return link.link_plan(row.get('directoryLine'), row.get('branchLine'), self.entries_for(row), self.hidden, holders)

    def link_by_run(self, row):
        """A plan of a plan source that names no worktree: the worktree that holds the run directory of its `Przebieg:` (the newest one)."""
        run = row.get('run')
        if not run:
            return None
        held = []
        for item in self.entries:
            tab = self.tabs.get(item['id'])
            if tab is not None and plan_docs.run_dir(tab.root, run) is not None:
                held.append(dict(item, run_time=self.run_time(item['id'], run)))
        if not held:
            return None
        latest = max((item['run_time'] for item in held if item['run_time'] is not None), default=None)
        newest = [item for item in held if item['run_time'] == latest] if latest is not None else held
        chosen = newest[0] if len(newest) == 1 or latest is None and len(held) == 1 else None
        if chosen is None:
            return {'state': 'ambiguous', 'reason': 'tie', 'id': None, 'name': None, 'branch': None, 'candidates': [item['name'] for item in held]}
        return {'state': 'linked', 'reason': 'run', 'id': chosen['id'], 'name': chosen['name'], 'branch': chosen['branch'],
                'candidates': [item['name'] for item in held] if len(held) > 1 else []}


# --- the list

def _iso(moment):
    return datetime.fromtimestamp(moment or 0, timezone.utc).isoformat(timespec='seconds')


def _public_row(item, ident, worktree, readonly):
    row = item['row']
    out = {'id': ident, 'path': row['path'], 'title': row['title'], 'status': row['status'], 'spec': row.get('spec'), 'run': row.get('run')}
    for key in ('milestone', 'card', 'release', 'steps', 'awaits'):   # additive fields of the row: present only when set
        if row.get(key):
            out[key] = row[key]
    if not readonly:
        out['copies'] = item.get('copies', 1)
        out['tab'] = item['tab']
        out['copyTabs'] = list(item.get('copyTabs') or [item['tab']])   # the tabs that hold a copy of the plan (the page opens it as a board only where one exists)
    else:
        out['readOnly'] = True
    if item.get('sha'):
        out['sha'] = item['sha']
    out['mtime'] = _iso(row.get('mtime'))
    out['worktree'] = worktree
    return out


def _with_awaits_of_the_opened_copy(group, found_link, copy_rows):
    """The group of identical copies of a plan keeps the row of its first tab, but `awaits` depends on the spec beside each copy: the row gets
    `awaits` of the copy in the tab the page opens (`found_link['id']`, when that tab holds a copy), else of the first tab, as before."""
    tab = found_link.get('id') if found_link.get('id') in group['copyTabs'] else group['tab']
    source = copy_rows.get((tab, group['rel'])) or group['row']
    if source.get('awaits') == group['row'].get('awaits'):
        return group
    row = {key: value for key, value in group['row'].items() if key != 'awaits'}
    if source.get('awaits'):
        row['awaits'] = source['awaits']
    return dict(group, row=row)


def collect(tabs, entries, hidden, files=(), *, limit=MAX_ROWS, per_tab=MAX_PER_TAB):
    """`{schema, truncated, count, items[], links, index}`: `items` are the rows of `/api/plans`; `links` is `{(tab id, relative path): worktree}` for the plans
    of the tabs (the link of every copy, for `plans[]` of `/api/status`); `index` is `{plan id: {tab, rel, source, worktree, copyTabs}}` (private: the page asks by id).
    `tabs`: `TabRoot` (the default tab first); `entries`, `hidden`: views of the linker; `files`: rows of `dashboard_plan_sources.read_plans`."""
    tabs = list(tabs)
    linker = _Linker(tabs, entries, hidden)
    cut = False
    mark = plan_docs._secrets_mark()
    found = []
    for tab in tabs:
        try:
            rows = plan_docs.list_plans(tab.root)
        except OSError:
            continue
        if len(rows) > per_tab:
            rows, cut = rows[-per_tab:], True   # the names are dated: the newest are last
        for row in rows:
            record = dashboard_history._record(tab.root / row['path'], mark, tab.root)
            found.append({'tab': tab.id, 'rel': row['path'], 'sha': record[0] if record else None, 'row': row})
    names = {tab.id: tab.name for tab in tabs}
    copy_rows = {(item['tab'], item['rel']): item['row'] for item in found}   # `awaits` of each copy: it depends on the spec beside that copy
    by_rel: dict = {}
    for group in link.dedupe_copies(found):
        by_rel.setdefault(group['rel'], []).append(group)
    listed, links = [], {}
    for rel, groups in by_rel.items():
        chosen = []
        for group in groups:
            holders = [names[tab] for tab in group['copyTabs'] if tab in names]
            found_link = linker.link(group['row'], holders)
            for tab in group['copyTabs']:
                links[(tab, rel)] = _worktree(found_link)
            chosen.append((group, found_link))
        primary = next((pair for pair in chosen if pair[1]['id'] in pair[0]['copyTabs']), None)
        primary = primary or max(chosen, key=lambda pair: pair[0]['row'].get('mtime') or 0)
        listed.append((PROJECT_SOURCE, _with_awaits_of_the_opened_copy(primary[0], primary[1], copy_rows), primary[1], False))
    for file in files:
        row = parse_source_plan(file)
        item = {'tab': None, 'rel': row['path'], 'sha': file.get('sha'), 'row': row}
        found_link = linker.link(row)
        if found_link['state'] == 'none':
            found_link = linker.link_by_run(row) or found_link
        listed.append((file['source'], item, found_link, True))
    ids = link.assign_ids([(source, item['rel']) for source, item, _link, _ro in listed])
    rows = []
    for source, item, found_link, readonly in listed:
        ident = ids.get((source, item['rel']))
        if ident is not None:
            rows.append((item, ident, source, found_link, readonly))
    rows.sort(key=lambda entry: (os.path.basename(entry[0]['rel']), entry[2]), reverse=True)
    if len(rows) > limit:
        rows, cut = rows[:limit], True
    items, index = [], {}
    for item, ident, source, found_link, readonly in rows:
        worktree = _worktree(found_link)
        items.append(_public_row(item, ident, worktree, readonly))
        index[ident] = {'tab': item['tab'], 'rel': item['rel'], 'source': source if readonly else None, 'worktree': worktree, 'copyTabs': None if readonly else list(item.get('copyTabs') or [item['tab']])}
    return {'schema': SCHEMA, 'truncated': cut, 'count': len(items), 'items': items, 'links': links, 'index': index}
