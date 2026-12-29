"""`skillsync milestone list|graph|show|check|tracker` and the milestone fields of `skillsync status` and `dashboard show`.

Everything here only reads, except `tracker --run` (`milestone_tracker`: the one command with the network and with a write, the cache of the
reads in `.skillsync/` of the source checkout). The milestone files, the release plan, the FRD and the list of untracked files come from the source checkout
(`milestone_source`: detected from `.git` files, or `--source`), the plans from the directories it names. The commands parse the whole
project (`milestones.parse_project` without a total limit: the limits of the number and the size of a file stay), judge it
(`milestone_check.check_project`, with the sha of the FRD) and print text or JSON. Each command asks git (`git ls-files`, local) which
milestone files it does not track (`untracked-files`), so `list`, `show` and `graph` carry the same findings as `check`. `status`,
`dashboard show` and the page use the total limits of 4 MiB and of 2000 reasons, name nothing of a worktree excluded from the page, read no
FRD, run no git, never ask the tracker (they only read the cache) and never fail because of the milestones (the caller guards the call).

Every output (text, `--json`, messages of errors, the fields of `status` and `dashboard show`) is masked by `mask`: the masking of
`common.redact`, per distinct string once (the output repeats the same codes and paths thousands of times; the result is equal to `redact`).
The content of the files was masked as a whole by the parser before it was cut; `mask` is the last layer and also covers the paths of the
findings (names of files).
"""
from __future__ import annotations

import dataclasses
import json
import os
import re
import subprocess
from pathlib import Path

import yaml

from . import milestone_check as mc
from . import milestone_source as msrc
from . import milestone_tracker as mt
from . import milestones as ms
from .common import _redact, _redact_html, _scope_memory, file_lines, is_html_field, masking_secrets, read_project, redact

SCHEMA = 1
STATUS_KEYS = ('milestoneSource', 'milestones', 'releases', 'milestoneFindings')   # additive keys of `status` and `dashboard show`, in this order
PAGE_MAX_REASONS = 2000    # reasons in all `packages[].blockedBy` of `status`, `dashboard show` and the page; the commands have no such limit
HEAD_MARGIN = msrc.HEAD_MARGIN
EXCLUDED_MESSAGE = 'the details are of a worktree excluded from the Cockpit; `skillsync milestone check` shows them'
_MILESTONE_ID = re.compile(r'M[1-9][0-9]{0,8}')
_LINK_NAME = 'Milestone:'
_GIT_REDIRECTS = ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE', 'GIT_COMMON_DIR')
GIT_TIMEOUT = 10


class InputError(ValueError):
    """A bad argument of a command: `BLOCKED`, exit 2."""


# --------------------------------------------------------------------------- masking

def mask(value):
    """`common.redact(value)`, computed once per distinct string (keys included; HTML fields as `redact` treats them). Inside
    `common.secrets_scope` the memory of the scope does that, shared with `redact`; it does not keep a subclass of `str`, which is masked at
    every occurrence. Outside the scope the memory is of this call."""
    secrets = masking_secrets()
    shared = _scope_memory(secrets) is not None
    memo: dict = {}

    def text(item):
        if shared:
            return _redact(item, secrets)
        hit = memo.get(item)
        if hit is None:
            hit = memo[item] = _redact(item, secrets)
        return hit

    def walk(item):
        if isinstance(item, str):
            return text(item)
        if isinstance(item, dict):
            return {walk(key): _redact_html(entry, secrets) if is_html_field(key, entry) else walk(entry) for key, entry in item.items()}
        if isinstance(item, list):
            return [walk(entry) for entry in item]
        if isinstance(item, tuple):
            return tuple(walk(entry) for entry in item)
        return item

    return walk(value)


# --------------------------------------------------------------------------- plan links

def plan_link(text: str, masked: bool = False) -> tuple[str, int] | None:
    """`(value, line)` of the `Milestone:` header line of a plan (`milestone_check.plan_link_line`), or None; the header is the one the
    collector of plans reads (`milestone_source.header_of_text`). Unless `masked`, the header with a margin is masked as a whole BEFORE it
    is cut into lines; a plan without the word in its header costs no masking."""
    head = msrc.header_of_text(text)
    if _LINK_NAME not in head:
        return None
    found = mc.plan_link_line(head if masked else redact(text[:len(head) + HEAD_MARGIN]))
    return found if found and found[1] <= len(file_lines(head)) else None   # nothing of the margin


def link_target(value: str) -> str | None:
    """`"M<n>/P<k>"` the value binds to (`milestone_check.PlanLink.target`), or None for another shape."""
    target = mc.PlanLink('', value).target
    return f'{target[0]}/{target[1]}' if target else None


# --------------------------------------------------------------------------- evaluation

def untracked_paths(root: Path, project: ms.MilestoneProject) -> list | None:
    """Milestone files and the release plan that git does not track; None when it cannot be told (no git, no repository, an error)."""
    paths = [item.path for item in project.milestones if os.path.lexists(root / item.path)]
    if project.release_plan.exists:
        paths.append(ms.RELEASES_PATH)
    if not paths:
        return []
    env = {key: value for key, value in os.environ.items() if key not in _GIT_REDIRECTS}
    try:
        result = subprocess.run(['git', '--no-optional-locks', '-c', 'core.quotepath=false', '-c', 'core.fsmonitor=false', '-C', str(root),
                                 'ls-files', '-z', '--cached', '--', ms.MILESTONE_DIR, ms.RELEASES_PATH],
                                capture_output=True, timeout=GIT_TIMEOUT, check=False, env=env)
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    tracked = set(result.stdout.decode('utf-8', 'replace').split('\0'))
    return [path for path in paths if path not in tracked]


def collect(source: Path, session: Path, *, total_limit: int | None = None, session_links=None, plan: str | None = None,
            sources: bool = True, git: bool = False) -> mc.Report:
    """The report over the files of the source checkout `source` for the directory `session`. With the function on, the plans of the source,
    the session and the worktrees of both repositories are collected (`milestone_source.collect_plans`); without it no other directory is
    read and `session_links` (None: read the plans of the session here) are all there is. `plan`: the `--plan` of the session."""
    project = ms.parse_project(source, total_limit=total_limit)
    untracked = untracked_paths(source, project) if git else None
    problems: list = []
    if project.enabled:
        links, problems = msrc.collect_plans(source, session)
        problems += msrc.source_branch_problem(source)
    elif session_links is None:
        links = msrc.read_plans(session)
    else:
        links = session_links
    own = msrc.own_plan(session, plan) if plan is not None else None
    tracker = None
    if project.enabled:   # only local files: the manifest of the source and the cache of the reads
        tracker = mt.read_views(source, project)
        problems += mt.config_problems(source)
    return mc.check_project(project, source if sources else None, plans=links, own_plan=own, untracked=untracked, sources=sources,
                            problems=problems, tracker=tracker)


def finding_text(finding) -> str:
    """The line of a finding in the `findings` of `status`: `milestone[<code>] <path>[:<line>]: <message>`, then ` (worktree <name>)` for
    a finding of another directory; a finding of an excluded worktree has `(excluded worktree)` for a path it must not name."""
    if finding.path is None:
        place = '(excluded worktree)'
    else:
        place = finding.path + (f':{finding.line}' if finding.line else '')
    worktree = getattr(finding, 'worktree', None)
    return f'milestone[{finding.code}] {place}: {finding.message}' + (f' (worktree {worktree})' if worktree else '')


def _shown_findings(report: mc.Report) -> list:
    """The findings a project without the function still shows: only those about the links of its plans (K9)."""
    if report.enabled:
        return list(report.findings)
    return [finding for finding in report.findings if finding.code == 'milestone-unverified']


# --------------------------------------------------------------------------- `status` and the page

def _source_file(path: str) -> bool:
    return path == ms.RELEASES_PATH or path.startswith(ms.MILESTONE_DIR + '/')


def _hidden_finding(finding):
    """A finding that names something of a worktree excluded from the page: no worktree, no path (a file of the source stays: it is not of
    that worktree) and another message."""
    if not getattr(finding, 'excluded', False):
        return finding
    path = finding.path if _source_file(finding.path) else None
    return mc.PlanFinding(finding.code, path, finding.line if path else None, EXCLUDED_MESSAGE, finding.severity, None, True)


def _hidden_blockers(blockers: list) -> list:
    return [dataclasses.replace(blocker, path=None, worktree=None) if blocker.excluded else blocker for blocker in blockers]


def _for_the_page(report: mc.Report) -> None:
    """The report as `status` and the page show it: excluded worktrees are not named and `packages[].blockedBy` holds at most
    PAGE_MAX_REASONS reasons in all, in the order of the output; `ready` does not change."""
    room = PAGE_MAX_REASONS
    for state in report.milestones:
        state.blocked_by = _hidden_blockers(state.blocked_by)
        for view in state.packages:
            if len(view.blocked_by) > room:
                view.blocked_by, view.truncated = view.blocked_by[:room], True
            room -= len(view.blocked_by)
            view.blocked_by = _hidden_blockers(view.blocked_by)


def _unverified(session: Path, links: list, reason) -> tuple[dict, list]:
    """The source checkout cannot be detected: one `milestone-unverified` when the session has milestone files, a release plan or a plan
    with the `Milestone:` line, else nothing."""
    if links:
        first = min(links, key=lambda link: (link.path, link.line or 0))
        path, line = first.path, first.line
    else:
        path, line = msrc.milestone_files(session), None
        if path is None:
            return {}, []
    finding = mc.PlanFinding('milestone-unverified', path, line,
                             f'the source checkout cannot be detected ({reason}): readiness is not verified', 'warning')
    return {'milestoneFindings': mc.findings_dicts([finding])}, [finding]


def page_fields(root: Path, links) -> tuple[dict, list]:
    """(fields, findings) of `status` and `dashboard show` for the session directory `root` with the plan links of its own plans: `{}` when
    the function is off and no plan has a `Milestone:` line (K9); `milestoneSource` and `milestoneFindings` for a plan with the line when
    the source has no files; one `milestone-unverified` when the source cannot be detected. Not masked (the caller masks)."""
    links = list(links)
    session = Path(os.path.realpath(root))
    try:
        source = msrc.detect_source(session)
    except msrc.Undetectable as reason:
        return _unverified(session, links, reason)
    if not links and not _may_be_enabled(source):
        return {}, []
    report = collect(source, session, total_limit=ms.STATUS_TOTAL_BYTES, session_links=links, sources=False)
    if not report.enabled and not links:
        return {}, []
    _for_the_page(report)
    findings = [_hidden_finding(finding) for finding in _shown_findings(report)]
    fields: dict = {'milestoneSource': msrc.source_info(source)}
    if report.enabled:
        fields['milestones'] = [mc.milestone_dict(state) for state in report.milestones]
        fields['releases'] = [mc.release_dict(view) for view in report.releases]
    fields['milestoneFindings'] = mc.findings_dicts(findings)
    return fields, findings


def _may_be_enabled(source: Path) -> bool:
    """A cheap look (two `lstat`) whether the source may have the function on; False skips the parser. An error other than absence is True."""
    for relative in (ms.RELEASES_PATH, ms.MILESTONE_DIR):
        try:
            os.lstat(source / relative)
            return True
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError:
            return True
    return False


def status_fields(root: Path, links) -> tuple[dict, list]:
    """(fields, lines for `findings`) of `skillsync status`."""
    fields, findings = page_fields(root, links)
    return fields, [finding_text(finding) for finding in findings]


def dashboard_fields(root: Path, rows) -> dict:
    """The fields of `dashboard show` from the plan rows of `dashboard.list_plans` (internal `milestoneLine`)."""
    links = [mc.PlanLink(row['path'], row['milestoneLine'][0], row.get('status'), row['milestoneLine'][1])
             for row in rows if row.get('milestoneLine')]
    return page_fields(root, links)[0]


# --------------------------------------------------------------------------- JSON of the commands

def _graph_failed(report: mc.Report) -> bool:
    """`graph` gives FAIL only for errors after which the graph cannot be drawn right: a cycle, a repeated id, a skipped milestone file
    (its dependencies are unknown, so its place in the layers is a guess)."""
    return any(finding.code in mc.GRAPH_ERROR_CODES
               or (finding.code == 'file-skipped' and (finding.path + '/').startswith(ms.MILESTONE_DIR + '/'))
               for finding in report.all_findings)   # the complete list: the 50 shown findings per file may leave the cycle out


def _list_row(state) -> dict:
    row = mc.milestone_dict(state)
    row['layer'] = state.layer
    return row


def list_report(report: mc.Report, release: str | None = None) -> dict:
    rows, releases = [], [mc.release_dict(view) for view in report.releases]
    if release is None:
        rows = [_list_row(state) for state in report.milestones]
    else:
        known = any(view.release.version == release for view in report.releases)
        for state in report.milestones:
            part = state.slice(release)
            if part is None:
                continue
            known = True
            row = _list_row(state)
            row['progress'] = part.counts()
            row['releases'] = [part.as_dict()]
            rows.append(row)
        if not known:
            raise InputError(f'unknown release {release}: neither the release plan nor a milestone names it')
        releases = [row for row in releases if row['version'] == release]
    return {'schema': SCHEMA, 'status': 'PASS', 'findings': mc.findings_dicts(report.findings), 'milestones': rows, 'releases': releases}


def show_report(report: mc.Report, identity: str) -> dict:
    states = report.milestone(identity)
    if not states:
        raise InputError(f'unknown milestone {identity}')
    releases = []
    for view in report.releases:
        parts = [(state, part) for state, part in view.milestones if state.id == identity]
        if parts:
            row = mc.release_dict(view)
            row['milestones'] = [{'id': state.id, 'state': part.state, **part.counts()} for state, part in parts]
            releases.append(row)
    return {'schema': SCHEMA, 'status': 'PASS', 'findings': mc.findings_dicts(report.findings),
            'milestones': [mc.milestone_dict(state, detail=True) for state in states], 'releases': releases}


def graph_report(report: mc.Report) -> dict:
    graph = report.graph
    return {'schema': SCHEMA, 'status': 'FAIL' if _graph_failed(report) else 'PASS', 'findings': mc.findings_dicts(report.findings),
            'layers': [list(row) for row in graph.layers], 'edges': [{'from': first, 'to': second} for first, second in graph.edges]}


def check_report(report: mc.Report) -> dict:
    return {'schema': SCHEMA, 'status': report.status, 'findings': mc.findings_dicts(report.findings)}


def _with_source(data: dict, source: Path) -> dict:
    return {**data, 'milestoneSource': msrc.source_info(source)}


# --------------------------------------------------------------------------- text of the commands

def _dash(values) -> str:
    return ', '.join(values) if values else '-'


def _counts(counts: dict) -> str:
    return f"packages {counts['packages']['done']}/{counts['packages']['total']}, requirements {counts['requirements']['covered']}/{counts['requirements']['total']}"


def _worktree_note(item: dict) -> str:
    return f" (worktree {item['worktree']})" if item.get('worktree') else ''


def _blocker(item: dict) -> str:
    text = item['code'] + (f" {item['ref']}" if item.get('ref') else '')
    if item['code'] == 'has-plan' and item.get('path'):   # the plan to update or remove
        text += f" {item['path']}{_worktree_note(item)}"
    return text


def _blockers(items) -> str:
    return ', '.join(_blocker(item) for item in items) or '-'


def _finding_lines(findings) -> list:
    """As the lines of `finding_text`: `(excluded worktree)` for a path that must not be named, then the worktree."""
    lines = []
    for item in findings:
        place = item['path'] + (f":{item['line']}" if item['line'] else '') if item['path'] else '(excluded worktree)'
        lines.append(f"  {item['severity']} {item['code']} {place}: {item['message']}{_worktree_note(item)}")
    return lines


def _milestone_lines(row: dict, detail: bool = False) -> list:
    ready = 'yes' if row['ready'] else f"no ({_blockers(row['blockedBy'])})"
    lines = [f"{row['id'] or row['path']} [{row['status'] or 'unknown'}] {row['title']}".rstrip(),
             f"  depends on: {_dash(row['dependsOn'])}; ready to start: {ready}",
             f"  total: {_counts(row['progress'])}"]
    for part in row['releases']:
        lines.append(f"  release {part['version'] or 'unassigned'}: {part['state']}, {_counts(part)}")
    ready_packages = [package['id'] for package in row['packages'] if package['ready']]
    if not detail:
        lines.append(f"  ready packages: {_dash(ready_packages)}")
        for package in row['packages']:
            plans = [item for item in package['blockedBy'] if item['code'] == 'has-plan']
            if plans:
                lines.append(f"  {package['id']} not ready: {_blockers(plans)}")
        return lines
    for package in row['packages']:
        state = 'ready' if package['ready'] else f"not ready ({_blockers(package['blockedBy'])})"
        lines.append(f"  {package['id']} {package['title']} [release {package['release'] or 'unassigned'}]: {state}")
    for requirement in row.get('requirements', []):
        covered = 'out of scope' if requirement['outOfScope'] else ('covered' if requirement['covered'] else 'open')
        lines.append(f"  {requirement['id']} -> {_dash(requirement['packages'])}: {covered}")
    for gate in row['gates']:
        lines.append(f"  gate {gate['id']} before {gate['before'] or '?'}: {gate['result'] or 'open'} {gate['title']}".rstrip())
    for entry in row['decisions']:
        lines.append(f"  {entry['id']} {entry['when']}: {entry['question']} -> {entry['choice']}")
    for entry in row['opinions']:
        lines.append(f"  opinion {entry['date']}: {entry['text']}")
    return lines


def _tail(data: dict) -> list:
    lines = []
    if data['findings']:
        lines.append('findings:')
        lines += _finding_lines(data['findings'])
    errors = sum(1 for item in data['findings'] if item['severity'] == 'error')
    lines.append(f"status: {data['status']} ({errors} errors, {len(data['findings']) - errors} warnings)")
    return lines


def render_text(action: str, data: dict) -> str:
    if data['status'] == 'BLOCKED' and 'tickets' not in data:
        return f"status: BLOCKED ({data['reason']})"
    lines: list = []
    source = data.get('milestoneSource')
    if source:
        lines.append(f"source: {source['path']} (branch {source['branch'] or '-'})")
    if action == 'tracker':
        lines += mt.render_lines(data)
        if data['findings']:
            lines += ['findings:'] + _finding_lines(data['findings'])
        note = data.get('reason') or ('nothing was read or stored; --run reads and stores' if data['status'] == 'NOT_RUN' else 'stored')
        return '\n'.join(lines + [f"status: {data['status']} ({note})"])
    if action in ('list', 'show'):
        for row in data['milestones']:
            lines += _milestone_lines(row, detail=action == 'show')
        for row in data['releases']:
            inner = ', '.join(f"{item['id']} {item['state']}" for item in row['milestones']) or '-'
            lines.append(f"release {row['version']} [{row['status'] or 'unknown'}]{' ' + row['date'] if row['date'] else ''}: {inner}")
    elif action == 'graph':
        for number, layer in enumerate(data['layers']):
            lines.append(f"layer {number}{' (parallel)' if len(layer) > 1 else ''}: {', '.join(layer)}")
        for edge in data['edges']:
            lines.append(f"{edge['from']} -> {edge['to']}")
    return '\n'.join(lines + _tail(data))


# --------------------------------------------------------------------------- commands

def _blocked(reason: str) -> dict:
    return {'schema': SCHEMA, 'status': 'BLOCKED', 'reason': ' '.join(str(reason).split())[:500]}


def _own_plan(value: str | None) -> str | None:
    if value is None:
        return None
    problem = ms.source_path_problem(None, value)
    if problem:
        raise InputError(f'--plan: {problem}')
    return value


def _source_of(session: Path, given: str | None) -> Path:
    """The source checkout of a command: `--source` taken as given (it must have `docs/milestones/` or the release plan), else detected."""
    if given is None:
        try:
            return msrc.detect_source(session)
        except msrc.Undetectable as reason:
            raise InputError(f'the source checkout cannot be detected: {reason}; name it with --source <directory>') from None
    source = Path(given).expanduser()
    if not given or not source.is_dir():
        raise InputError(f'--source: not a directory: {given}')
    source = source.resolve()
    if not (source / ms.MILESTONE_DIR).is_dir() and not os.path.lexists(source / ms.RELEASES_PATH):
        raise InputError(f'--source: the directory has neither {ms.MILESTONE_DIR}/ nor {ms.RELEASES_PATH}: {given}')
    return source


def run(action: str, path, *, identity: str | None = None, plan: str | None = None, release: str | None = None,
        source: str | None = None, execute: bool = False) -> dict:
    """The report of one command (not masked); `BLOCKED` for a bad input."""
    try:
        if identity is not None and not _MILESTONE_ID.fullmatch(identity):
            raise InputError(f'the milestone id must be M<n> (n from 1, no leading zero): {identity}')
        own = _own_plan(plan)
        root, _manifest = read_project(path)
        session = Path(root).resolve()
        origin = _source_of(session, source)
        if action == 'tracker':   # no git and no plans: the files of the source, and with `--run` the tracker
            return _with_source(mt.command(origin, identity, run=execute), origin)
        report = collect(origin, session, plan=own, sources=True, git=True)
        if action == 'list':
            return _with_source(list_report(report, release), origin)
        if action == 'show':
            return _with_source(show_report(report, identity), origin)
        if action == 'graph':
            return _with_source(graph_report(report), origin)
        return _with_source(check_report(report), origin)
    except (InputError, OSError, ValueError, TypeError, KeyError, yaml.YAMLError) as error:
        return _blocked(redact(str(error)))


def exit_code(data: dict) -> int:
    return {'PASS': 0, 'NOT_RUN': 0, 'FAIL': 1}.get(data.get('status'), 2)


def _cmd(args):
    data = mask(run(args.milestone_action, args.path, identity=getattr(args, 'milestone', None), plan=getattr(args, 'plan', None),
                    release=getattr(args, 'release', None), source=args.source, execute=getattr(args, 'run', False)))
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print(redact(render_text(args.milestone_action, data)))
    return exit_code(data)


def register(subparsers):
    parser = subparsers.add_parser(
        'milestone', help='Read milestones (docs/milestones/M<n>-slug.md) and the release plan (docs/releases.md): list, graph, show, check, tracker',
        description='Read the milestone files and the release plan of a project: list them with progress and readiness, draw the graph, '
                    'show one milestone, check the files or read the state of the tracker tickets. Read-only, nothing is written and no '
                    'network is used, except `tracker --run`: it reads the tickets (never writes to a tracker) and stores the result in '
                    '.skillsync/ of the source checkout.')
    actions = parser.add_subparsers(dest='milestone_action', required=True)

    def common(sub, path_required=False):
        if path_required:
            sub.add_argument('path', help='Project directory')
        else:
            sub.add_argument('path', nargs='?', default='.', help='Project directory (default: .)')
        sub.add_argument('--source', metavar='SOURCE_DIR',
                         help='source checkout with docs/milestones/ and docs/releases.md, taken as given (default: detected from the project '
                              'directory; a linked worktree reads its main checkout)')
        sub.add_argument('--json', action='store_true', help='Print JSON (schema 1) instead of text')

    listing = actions.add_parser('list', help='List milestones: status, dependencies, releases, progress of the whole and of each release, readiness',
                                 description='List the milestones with their status, dependencies, releases, progress of the whole and of each '
                                             'release slice and the readiness of milestones and packages. Data errors are shown, the exit code stays 0.')
    common(listing)
    listing.add_argument('--release', metavar='VERSION', help='only the milestones with a slice in this release; progress counts that slice')
    listing.set_defaults(func=_cmd)

    graph = actions.add_parser('graph', help='Topological layers and edges of the milestones (order of start; one layer can run in parallel)',
                               description='Print the topological layers and the dependency edges of the milestones. Exit 1 only for errors '
                                           'that make the graph wrong: a cycle, a repeated id or a skipped milestone file.')
    common(graph)
    graph.set_defaults(func=_cmd)

    show = actions.add_parser('show', help='Show one milestone with its packages, requirements, gates, decision log and opinions',
                              description='Show one milestone with its packages and their readiness, the requirements trace, owner gates, '
                                          'decision log and opinions. Data errors are shown, the exit code stays 0.')
    common(show, path_required=True)
    show.add_argument('milestone', metavar='M<n>', help='milestone id, e.g. M2')
    show.add_argument('--plan', metavar='PLAN_FILE',
                      help='plan of the calling session relative to the project (docs/plans/<file>.md): it gives no has-plan reason')
    show.set_defaults(func=_cmd)

    check = actions.add_parser('check', help='Check the milestone files and the release plan: errors (exit 1) and warnings',
                               description='Check the milestone files and the release plan: every error gives FAIL (exit 1), warnings are allowed. '
                                           'Also reports milestone files that git does not track.')
    common(check)
    check.set_defaults(func=_cmd)

    tracker = actions.add_parser('tracker', help='Plan (default) or run (--run) a read of the tickets named in the `Ticket:` lines of the milestones',
                                 description='Without --run: the tickets that would be read and the environment variables their built-in drivers '
                                             '(GitHub, Jira, Azure) need; no network, nothing written (status NOT_RUN). With --run: read the state '
                                             'of each ticket with your credentials (read only) and store it in .skillsync/milestone-tracker.json of '
                                             'the source checkout, with the drift against workflow.milestones.tracker.done_states of its manifest. '
                                             'A ticket that cannot be read is stored as unverified and the command is BLOCKED (exit 2). Check the '
                                             'targets of the plan before --run.')
    common(tracker, path_required=True)
    tracker.add_argument('milestone', nargs='?', metavar='M<n>', help='only this milestone (default: every milestone with a ticket)')
    tracker.add_argument('--run', action='store_true', help='read the tickets and store the result (default: only the plan)')
    tracker.set_defaults(func=_cmd)
