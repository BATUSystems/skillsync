"""`skillsync milestone list|graph|show|check` and the milestone fields of `skillsync status` and `dashboard show`.

Everything here only reads. The commands parse the whole project (`milestones.parse_project` without a total limit: the limits of the number
and the size of a file stay), judge it (`milestone_check.check_project`, with the sha of the FRD) and print text or JSON. Each command asks git
(`git ls-files`, local) which milestone files it does not track (`untracked-files`), so `list`, `show` and `graph` carry the same findings as
`check`. `status`, `dashboard show` and the page use the total limit of 4 MiB, read no FRD, run no git and never fail because of the
milestones (the caller guards the call).

Every output (text, `--json`, messages of errors, the fields of `status` and `dashboard show`) is masked by `mask`: the masking of
`common.redact`, per distinct string once (the output repeats the same codes and paths thousands of times; the result is equal to `redact`).
The content of the files was masked as a whole by the parser before it was cut; `mask` is the last layer and also covers the paths of the
findings (names of files).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

import yaml

from . import milestone_check as mc
from . import milestones as ms
from .common import _environment_secrets, _redact, _redact_html, decode_text, is_html_field, read_project, redact

SCHEMA = 1
STATUS_KEYS = ('milestones', 'releases', 'milestoneFindings')   # additive keys of `status` and `dashboard show`, in this order
PLANS_DIR = 'docs/plans'
MAX_PLANS = 200            # as `status.MAX_PLANS`: the newest names
MAX_PLAN_BYTES = 512 * 1024
HEAD_MARGIN = 4096         # characters masked beyond the header of a plan, so that a secret on its end is whole when it is masked
PLAN_STATUSES = ('draft', 'approved', 'in_progress', 'done', 'archived')
_MILESTONE_ID = re.compile(r'M[1-9][0-9]{0,8}')
_LINK_NAME = 'Milestone:'
_GIT_REDIRECTS = ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE', 'GIT_COMMON_DIR')
GIT_TIMEOUT = 10


class InputError(ValueError):
    """A bad argument of a command: `BLOCKED`, exit 2."""


# --------------------------------------------------------------------------- masking

def mask(value):
    """`common.redact(value)`, computed once per distinct string (keys included; HTML fields as `redact` treats them)."""
    secrets = _environment_secrets()
    memo: dict = {}

    def text(item):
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
    """`(value, line)` of the `Milestone:` header line of a plan (`milestone_check.plan_link_line`), or None. Unless `masked`, the header
    with a margin is masked as a whole BEFORE it is cut into lines; a plan without the word in its header costs no masking."""
    end = -1 if text.startswith('## ') else text.find('\n## ')
    head = text[:end + 1] if end >= 0 else text
    if _LINK_NAME not in head:
        return None
    if not masked:
        head = redact(text[:len(head) + HEAD_MARGIN])
    return mc.plan_link_line(head)


def link_target(value: str) -> str | None:
    """`"M<n>/P<k>"` the value binds to (`milestone_check.PlanLink.target`), or None for another shape."""
    target = mc.PlanLink('', value).target
    return f'{target[0]}/{target[1]}' if target else None


def _plan_status(text: str) -> str:
    from .status import _status_fields   # lazy: the commands only
    return _status_fields(text, PLAN_STATUSES)[0]


def checkout_links(root: Path) -> list:
    """`PlanLink` of the plans of the checkout (`docs/plans/*.md`, no link, no README, the newest MAX_PLANS names, each up to MAX_PLAN_BYTES):
    the same plans `skillsync status` reads."""
    directory = root / PLANS_DIR
    if ms._link_in_path(root, PLANS_DIR.split('/')) or not directory.is_dir():
        return []
    links = []
    for path in sorted(directory.glob('*.md'), reverse=True)[:MAX_PLANS]:
        if path.is_symlink() or path.name.lower() == 'readme.md':
            continue
        try:
            if path.stat().st_size > MAX_PLAN_BYTES:
                continue
            text = decode_text(path.read_bytes(), strict=True)
        except (OSError, UnicodeDecodeError):
            continue
        found = plan_link(text)
        if found:
            links.append(mc.PlanLink(f'{PLANS_DIR}/{path.name}', found[0], _plan_status(text), found[1]))
    return links


# --------------------------------------------------------------------------- collection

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


def collect(root: Path, *, total_limit: int | None = None, plans=(), own_plan: str | None = None, sources: bool = True,
            git: bool = False) -> mc.Report:
    project = ms.parse_project(root, total_limit=total_limit)
    untracked = untracked_paths(root, project) if git else None
    return mc.check_project(project, root if sources else None, plans=plans, own_plan=own_plan, untracked=untracked, sources=sources)


def finding_text(finding) -> str:
    """The line of a finding in the `findings` of `status`: `milestone[<code>] <path>[:<line>]: <message>`."""
    place = finding.path + (f':{finding.line}' if finding.line else '')
    return f'milestone[{finding.code}] {place}: {finding.message}'


def _shown_findings(report: mc.Report) -> list:
    """The findings a checkout without the function enabled still shows: only those about the links of its plans (K9)."""
    if report.enabled:
        return list(report.findings)
    return [finding for finding in report.findings if finding.code == 'milestone-unverified']


def page_fields(root: Path, links) -> tuple[dict, list]:
    """(fields, findings) of `status` and `dashboard show`: `{}` when the function is off and no plan has a `Milestone:` line (K9);
    `milestoneFindings` alone for a plan with the line in a checkout without the files. Not masked (the caller masks)."""
    links = list(links)
    root = Path(root)
    if not links and not _may_be_enabled(root):
        return {}, []
    report = collect(root, total_limit=ms.STATUS_TOTAL_BYTES, plans=links, sources=False)
    if not report.enabled and not links:
        return {}, []
    findings = _shown_findings(report)
    fields: dict = {}
    if report.enabled:
        fields['milestones'] = [mc.milestone_dict(state) for state in report.milestones]
        fields['releases'] = [mc.release_dict(view) for view in report.releases]
    fields['milestoneFindings'] = mc.findings_dicts(findings)
    return fields, findings


def _may_be_enabled(root: Path) -> bool:
    """A cheap look (two `lstat`) whether the project may have the function on; False skips the parser."""
    return os.path.lexists(root / ms.RELEASES_PATH) or os.path.lexists(root / ms.MILESTONE_DIR)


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


# --------------------------------------------------------------------------- text of the commands

def _dash(values) -> str:
    return ', '.join(values) if values else '-'


def _counts(counts: dict) -> str:
    return f"packages {counts['packages']['done']}/{counts['packages']['total']}, requirements {counts['requirements']['covered']}/{counts['requirements']['total']}"


def _blockers(items) -> str:
    return ', '.join(item['code'] + (f" {item['ref']}" if item.get('ref') else '') for item in items) or '-'


def _finding_lines(findings) -> list:
    lines = []
    for item in findings:
        place = item['path'] + (f":{item['line']}" if item['line'] else '')
        lines.append(f"  {item['severity']} {item['code']} {place}: {item['message']}")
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
    if data['status'] == 'BLOCKED':
        return f"status: BLOCKED ({data['reason']})"
    lines: list = []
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


def run(action: str, path, *, identity: str | None = None, plan: str | None = None, release: str | None = None) -> dict:
    """The report of one command (not masked); `BLOCKED` for a bad input."""
    try:
        if identity is not None and not _MILESTONE_ID.fullmatch(identity):
            raise InputError(f'the milestone id must be M<n> (n from 1, no leading zero): {identity}')
        own = _own_plan(plan)
        root, _manifest = read_project(path)
        root = Path(root).resolve()
        report = collect(root, plans=checkout_links(root), own_plan=own, sources=True, git=True)
        if action == 'list':
            return list_report(report, release)
        if action == 'show':
            return show_report(report, identity)
        if action == 'graph':
            return graph_report(report)
        return check_report(report)
    except (InputError, OSError, ValueError, TypeError, KeyError, yaml.YAMLError) as error:
        return _blocked(redact(str(error)))


def exit_code(data: dict) -> int:
    return {'PASS': 0, 'FAIL': 1}.get(data.get('status'), 2)


def _cmd(args):
    data = mask(run(args.milestone_action, args.path, identity=getattr(args, 'milestone', None), plan=getattr(args, 'plan', None),
                    release=getattr(args, 'release', None)))
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print(redact(render_text(args.milestone_action, data)))
    return exit_code(data)


def register(subparsers):
    parser = subparsers.add_parser(
        'milestone', help='Read milestones (docs/milestones/M<n>-slug.md) and the release plan (docs/releases.md): list, graph, show, check',
        description='Read the milestone files and the release plan of a project: list them with progress and readiness, draw the graph, '
                    'show one milestone or check the files. Read-only; nothing is written and no network is used.')
    actions = parser.add_subparsers(dest='milestone_action', required=True)

    def common(sub, path_required=False):
        if path_required:
            sub.add_argument('path', help='Project directory')
        else:
            sub.add_argument('path', nargs='?', default='.', help='Project directory (default: .)')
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
