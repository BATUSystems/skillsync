"""Checks and computations over the parsed milestones (`milestones.parse_project`): the graph of milestones, the readiness of milestones and
packages, the slices of releases, the conditions of `done`, the sha of the FRD and every error and warning code that needs more than one file.

Nothing here writes, runs git or uses the network. The only file read is the FRD named in `Source:` and only through
`milestones.read_project_file` (relative path inside the project, no link; its bytes never reach the output). The copies of the plans, the
problems met while collecting them, the files that git does not track and the cached reads of the tracker come from the caller (`plans`,
`problems`, `untracked`, `tracker`): `status` and the CLI collect them, this module only judges them.

One plan, many copies (spec, "Plany z worktree"): the copies with the same relative path and the same run line are one plan. A package has
`has-plan` while any copy that names it is not `archived`; the link warnings count plans, never copies.

Rule of readiness (spec, "Graf i gotowość"): an ERROR of `check` in a milestone or in any of its dependencies, also an indirect one, gives
`ready: false` to the milestone and all its packages, with the code in `blockedBy` (`data-error`). The graph is walked iteratively (no
recursion) and every pass is linear in the number of milestones, packages and edges; cycles are found with Tarjan's algorithm.
`progress-mismatch` does not grow with the number of plans or directories, also when an id is repeated across files: one finding per file,
package, plan status and check (the status of the milestone, the missing receipt).

Paths and messages of the findings are NOT masked here (the content was masked by the parser; the caller masks the whole output).
"""
from __future__ import annotations

import bisect
import hashlib
import itertools
import re
from dataclasses import dataclass, field

from . import milestones as ms
from . import protocol_tokens as tokens
from .common import file_lines
from .milestones import Finding

ERROR_CODES = (
    'cycle', 'unknown-dependency', 'duplicate-id', 'id-mismatch', 'bad-header', 'unknown-status', 'bad-table', 'package-cycle',
    'unknown-package', 'duplicate-entry', 'unknown-decision', 'package-dependency-dropped', 'done-incomplete', 'dependency-abandoned',
    'missing-release-plan', 'bad-release-entry', 'unknown-release', 'duplicate-release', 'package-release-not-listed', 'release-order',
    'released-incomplete', 'bad-ticket', 'bad-source', 'file-skipped', 'too-many-findings')
WARNING_CODES = (
    'no-opinion', 'started-before-dependency', 'milestone-unverified', 'unknown-plan-link', 'duplicate-plan-link', 'source-changed',
    'source-unverified', 'untracked-files', 'unassigned-release', 'release-cancelled', 'empty-slice', 'release-dependency-order',
    'bad-config', 'progress-mismatch', 'tracker-drift', 'tracker-unverified', 'worktree-skipped', 'source-branch', 'too-many-findings')
# the codes the caller of `check_project` may report in `problems`; `file-skipped` there blocks the readiness of every milestone
COLLECTION_CODES = ('file-skipped', 'worktree-skipped', 'source-branch', 'bad-config')
# `too-many-findings` is on both lists: an error when an error is among the findings it stands for, else a warning (its own severity).
TOO_MANY_FINDINGS = 'too-many-findings'
MAX_FINDINGS_PER_FILE = 50     # findings shown per file, in the order of the lines; then one `too-many-findings`
MAX_REASONS = 20               # reasons in `blockedBy` of one milestone or package; more gives `blockedByTruncated: true`
# Errors after which `milestone graph` cannot draw a correct graph (exit 1 of `graph`); the others are shown beside a drawn graph.
GRAPH_ERROR_CODES = ('cycle', 'duplicate-id')
BLOCKER_CODES = ('milestone-status', 'milestone-dependency', 'package-dependency', 'open-gate', 'has-plan', 'received', 'dropped',
                 'data-error')
SLICE_STATES = ('empty', 'open', 'complete')

FRD_MAX_BYTES = 16 * 1024 * 1024   # an FRD over this is not hashed: `source-unverified`
PLAN_ARCHIVED = 'archived'
_PLAN_ORDER = ('draft', 'approved', 'in_progress', 'done', PLAN_ARCHIVED)   # "the furthest status"; another or no status is before `draft`
_STARTED_PLAN = ('in_progress', 'done')
_OPEN_PLAN = ('draft', 'approved', 'in_progress')
# as in the header lines of a milestone: emphasis and backticks around the value are dropped; a note after the id does not unbind the plan
_PLAN_LINK = re.compile(r'(M[1-9][0-9]{0,8})/(P[1-9][0-9]{0,8})(?![0-9A-Za-z_/])')
_PLAN_LINK_NAME = 'Milestone:'


def severity(code: str) -> str:
    """The severity of a code; `too-many-findings` carries its own (this gives `warning` for it)."""
    return 'warning' if code in WARNING_CODES else 'error'


_DRIFT_TEXT = {'received-not-final': 'every package is received and the state is not final', 'left-final': 'the ticket left a final state'}


def drift_text(reasons) -> str:
    """The reasons of a drift of a ticket in words (the JSON of a milestone carries only `drift`)."""
    return '; '.join(_DRIFT_TEXT[reason] for reason in reasons if reason in _DRIFT_TEXT) or 'the stored read says drift'


def blob_sha(data: bytes) -> str:
    """`git hash-object` of bytes, without git."""
    return hashlib.sha1(b'blob %d\0' % len(data) + data).hexdigest()


# --------------------------------------------------------------------------- plan links

@dataclass(frozen=True)
class PlanLink:
    """One copy of a plan in one of the read directories. `status`: the `Status:` of this copy (`draft` ... `archived`) or None. The copies
    with the same `path` and the same `run` are one plan. A copy without a `Milestone:` line (`value` None) binds no package, but its status
    counts in the status of its plan."""
    path: str                    # relative to the project, with `/`
    value: str | None            # the value of the `Milestone:` line as written (after the masking of the caller)
    status: str | None = None
    line: int | None = None      # of the `Milestone:` line
    run: str | None = None       # the value of the `Przebieg:`/`Run:` line; None (or '') without the line
    worktree: str | None = None  # the name of the directory of the copy; None: the source checkout
    has_run_dir: bool = False    # that directory has `.skillsync/runs/<run>/`
    excluded: bool = False       # the worktree is excluded from the page: `status` and the page name neither it nor its paths

    @property
    def source(self) -> bool:
        return self.worktree is None

    @property
    def target(self) -> tuple[str, str] | None:
        """`(M<n>, P<k>)` at the start of the value (after `**`, `_` and backticks; a note may follow), or None for another shape."""
        match = _PLAN_LINK.match(ms.bare(self.value)) if self.value is not None else None
        return (match.group(1), match.group(2)) if match else None


def plan_link_line(text: str) -> tuple[str, int] | None:
    """`(value, line)` of the `Milestone:` line in the header of a plan or spec (before the first `## `, outside code blocks), or None."""
    lines = file_lines(text)
    fenced = tokens.fenced_lines(lines)
    for index, line in enumerate(lines):
        if index in fenced:
            continue
        if line.startswith('## '):
            break
        if line.startswith(_PLAN_LINK_NAME):
            return line[len(_PLAN_LINK_NAME):].strip(), index + 1
    return None


@dataclass(frozen=True)
class CollectionProblem:
    """A problem the caller met while it collected the plans (or about the source checkout): one finding with a code of COLLECTION_CODES."""
    code: str
    path: str                    # relative to the project, with `/`
    message: str
    worktree: str | None = None  # the name of the directory; None: the source checkout
    excluded: bool = False       # as `PlanLink.excluded`
    line: int | None = None


# --------------------------------------------------------------------------- result data

@dataclass(frozen=True)
class PlanFinding(Finding):
    """A finding about a plan or the collection of the plans. `as_dict` adds `worktree` only for a directory other than the source.
    `excluded` is not output: the finding names (in `path`, `worktree` or `message`) something of a worktree excluded from the page."""
    worktree: str | None = None
    excluded: bool = False

    def as_dict(self) -> dict:
        found = super().as_dict()
        if self.worktree is not None:
            found['worktree'] = self.worktree
        return found


@dataclass(frozen=True)
class Blocker:
    code: str                  # one of BLOCKER_CODES
    ref: str | None            # `M<n>`, `P<k>`, `B<k>`, the status, the error code (`data-error`) or None
    path: str | None           # the file the reason is in (`has-plan`: the plan)
    worktree: str | None = None   # `has-plan`: the directory of the copy; None: the source checkout
    excluded: bool = False     # not output: `path` or `worktree` is of a worktree excluded from the page

    def as_dict(self) -> dict:
        found = {'code': self.code, 'ref': self.ref, 'path': self.path}
        if self.worktree is not None:
            found['worktree'] = self.worktree
        return found


@dataclass
class Slice:
    """The packages of one milestone assigned to one release (`version` None: the unassigned ones)."""
    version: str | None
    listed: bool = False       # the version is in the `Releases:` line of the milestone
    package_ids: list = field(default_factory=list)       # without the dropped packages
    requirement_ids: list = field(default_factory=list)   # without the requirements out of scope
    packages_done: int = 0
    requirements_covered: int = 0

    @property
    def packages_total(self) -> int:
        return len(self.package_ids)

    @property
    def requirements_total(self) -> int:
        return len(self.requirement_ids)

    @property
    def state(self) -> str:
        if not self.package_ids and not self.requirement_ids:
            return 'empty'
        if self.packages_done == self.packages_total and self.requirements_covered == self.requirements_total:
            return 'complete'
        return 'open'

    def counts(self) -> dict:
        return {'packages': {'done': self.packages_done, 'total': self.packages_total},
                'requirements': {'covered': self.requirements_covered, 'total': self.requirements_total}}

    def as_dict(self) -> dict:
        return {'version': self.version, 'state': self.state, **self.counts()}


@dataclass
class PackageState:
    package: ms.Package
    release: str | None        # effective: the cell, or the one listed release when the cell is empty; None = unassigned
    ready: bool = False
    blocked_by: list = field(default_factory=list)   # at most MAX_REASONS, in the fixed order of the spec
    truncated: bool = False    # more reasons than MAX_REASONS (`blockedByTruncated`)


@dataclass
class RequirementState:
    requirement: ms.Requirement
    release: str | None        # the slice it belongs to (None: unassigned or out of scope)
    covered: bool = False
    remaining: list = field(default_factory=list)   # ids of the packages left after the dropped ones


@dataclass
class MilestoneState:
    milestone: ms.Milestone
    ready: bool = False        # "ready to start": `planned`, every dependency `done`, no error here or in any dependency
    blocked_by: list = field(default_factory=list)   # at most MAX_REASONS, in the fixed order of the spec
    truncated: bool = False    # more reasons than MAX_REASONS (`blockedByTruncated`)
    errors: dict = field(default_factory=dict)      # error code -> path of the first file with it (own and of all dependencies)
    excluded_errors: frozenset = frozenset()        # codes of `errors` whose path is of a worktree excluded from the page
    packages: list = field(default_factory=list)    # PackageState, in the order of the table
    requirements: list = field(default_factory=list)
    slices: list = field(default_factory=list)      # listed releases in the order of the plan, other versions, then unassigned
    issues: list = field(default_factory=list)      # shown findings of the file of the milestone (at most 50 and `too-many-findings`)
    layer: int | None = None   # layer of the graph (0: no dependency); None: in or behind a cycle
    tracker: dict | None = None   # `{key, state, readAt, drift}` of the cached read; None without a ticket or without the reads
    _index: tuple = field(default=(None, None), repr=False, compare=False)   # (the slices list it was built from, version -> Slice)

    @property
    def id(self) -> str | None:
        return self.milestone.id

    @property
    def path(self) -> str:
        return self.milestone.path

    def total(self) -> Slice:
        whole = Slice(None)
        for part in self.slices:
            whole.package_ids += part.package_ids
            whole.requirement_ids += part.requirement_ids
            whole.packages_done += part.packages_done
            whole.requirements_covered += part.requirements_covered
        return whole

    def slice(self, version: str | None) -> Slice | None:
        """The slice of a version in constant time (an index rebuilt when `slices` is replaced or changes length)."""
        source, index = self._index
        if source is not self.slices or len(index) != len(self.slices):
            index = {}
            for part in self.slices:
                index.setdefault(part.version, part)
            self._index = (self.slices, index)
        return index.get(version)


@dataclass
class ReleaseState:
    release: ms.Release
    milestones: list = field(default_factory=list)   # (MilestoneState, Slice) of the milestones with a slice in this release
    issues: list = field(default_factory=list)       # findings of its section of the plan and findings about this release


@dataclass
class Graph:
    layers: list = field(default_factory=list)   # [[M<n>, ...], ...]: layer 0 has no dependency; one layer can run in parallel
    edges: list = field(default_factory=list)    # (dependency, dependent), only between existing milestones
    cyclic: list = field(default_factory=list)   # ids in a cycle or depending on one: no layer


@dataclass
class Report:
    status: str                # 'PASS' or 'FAIL' (an error among ALL findings); a broken input is the caller's `BLOCKED`
    findings: list             # the shown findings: per file at most MAX_FINDINGS_PER_FILE in the order of the lines, then `too-many-findings`
    milestones: list           # MilestoneState, by number
    releases: list             # ReleaseState, in the order of the release plan
    graph: Graph
    enabled: bool = False
    all_findings: list = field(default_factory=list)   # every finding, sorted; status, exit codes and readiness come from this list

    def milestone(self, identity: str) -> list:
        """All states with the id (two when the id is used twice)."""
        return [state for state in self.milestones if state.id == identity]

    def graph_status(self) -> str:
        return 'FAIL' if any(finding.code in GRAPH_ERROR_CODES for finding in self.all_findings) else 'PASS'


# --------------------------------------------------------------------------- graph

def strongly_connected(count: int, edges: list) -> list:
    """Strongly connected components of the nodes `0..count-1` with successor lists `edges[node]` (iterative Tarjan, linear). A component
    comes after every component reachable from it, so with `edges` pointing at dependencies the dependencies come first."""
    index, low = [-1] * count, [0] * count
    on_stack, stack, found, counter = [False] * count, [], [], 0
    for start in range(count):
        if index[start] != -1:
            continue
        index[start] = low[start] = counter
        counter += 1
        stack.append(start)
        on_stack[start] = True
        work = [[start, 0]]
        while work:
            frame = work[-1]
            node, position = frame
            successors = edges[node]
            if position < len(successors):
                frame[1] += 1
                other = successors[position]
                if index[other] == -1:
                    index[other] = low[other] = counter
                    counter += 1
                    stack.append(other)
                    on_stack[other] = True
                    work.append([other, 0])
                elif on_stack[other] and index[other] < low[node]:
                    low[node] = index[other]
                continue
            work.pop()
            if work and low[node] < low[work[-1][0]]:
                low[work[-1][0]] = low[node]
            if low[node] == index[node]:
                component = []
                while True:
                    other = stack.pop()
                    on_stack[other] = False
                    component.append(other)
                    if other == node:
                        break
                found.append(component)
    return found


def _cyclic(components: list, edges: list) -> set:
    return {node for component in components for node in component
            if len(component) > 1 or component[0] in edges[component[0]]}


def _layers(identities: list, dependencies: dict) -> Graph:
    """Longest-path layers (Kahn) of the ids; `dependencies[id]` are ids of existing milestones."""
    dependents = {identity: [] for identity in identities}
    waiting = {identity: 0 for identity in identities}
    edges = []
    for identity in identities:
        for dependency in dependencies.get(identity, ()):
            dependents[dependency].append(identity)
            waiting[identity] += 1
            edges.append((dependency, identity))
    layer = {identity: 0 for identity in identities}
    queue = [identity for identity in identities if not waiting[identity]]
    done = []
    for identity in queue:   # the list grows while it is walked
        done.append(identity)
        for other in dependents[identity]:
            layer[other] = max(layer[other], layer[identity] + 1)
            waiting[other] -= 1
            if not waiting[other]:
                queue.append(other)
    placed = set(done)
    graph = Graph(edges=sorted(edges, key=lambda pair: (_number(pair[0]), _number(pair[1]))))
    for identity in identities:
        if identity in placed:
            while len(graph.layers) <= layer[identity]:
                graph.layers.append([])
            graph.layers[layer[identity]].append(identity)
        else:
            graph.cyclic.append(identity)
    for row in graph.layers:
        row.sort(key=_number)
    return graph


def _shown(names: list, limit: int = 10, total: int | None = None) -> str:
    """At most `limit` names: the message of each of N findings about the same N files stays short (no N*N output). `total`: how many there
    are when `names` holds only the first of them."""
    total = len(names) if total is None else total
    return ', '.join(names[:limit]) + (f', ... ({total} in all)' if total > limit else '')


def _number(identity: str) -> int:
    return int(identity[1:])


# --------------------------------------------------------------------------- helpers

def effective_release(milestone: ms.Milestone, package: ms.Package) -> str | None:
    """The release of a package: its cell; an empty cell is the one release of `Releases:` when the list has exactly one, else None."""
    if package.release is not None:
        return package.release
    return milestone.releases[0] if len(milestone.releases) == 1 else None


def _first_packages(milestone: ms.Milestone) -> dict:
    found = {}
    for package in milestone.packages:
        found.setdefault(package.id, package)
    return found


def _rank(order: dict, milestone: ms.Milestone):
    listed = {version: position for position, version in enumerate(milestone.releases)}

    def rank(version):
        if version in order:
            return (0, order[version], '')
        if version in listed:
            return (1, listed[version], '')
        return (2, 0, version)
    return rank


def _slices(milestone: ms.Milestone, order: dict) -> tuple[list, list]:
    packages = _first_packages(milestone)
    release = {identity: effective_release(milestone, package) for identity, package in packages.items()}
    rank = _rank(order, milestone)
    parts = {version: Slice(version, listed=True) for version in milestone.releases}

    def get(version):
        if version not in parts:
            parts[version] = Slice(version)
        return parts[version]

    for identity, package in packages.items():
        if package.dropped is not None:
            continue
        part = get(release[identity])
        part.package_ids.append(identity)
        part.packages_done += package.received is not None
    requirements = []
    for requirement in milestone.requirements:
        if requirement.out_of_scope:
            requirements.append(RequirementState(requirement, None))
            continue
        remaining = [identity for identity in requirement.packages if identity in packages and packages[identity].dropped is None]
        if not remaining or any(release[identity] is None for identity in remaining):
            version = None
        else:
            version = max((release[identity] for identity in remaining), key=rank)
        # a named package that does not exist is never received (`unknown-package` is reported beside)
        covered = (bool(requirement.evidence) and bool(remaining) and all(identity in packages for identity in requirement.packages)
                   and all(packages[identity].received is not None for identity in remaining))
        requirements.append(RequirementState(requirement, version, covered, remaining))
        part = get(version)
        part.requirement_ids.append(requirement.id)
        part.requirements_covered += covered
    ordered = sorted((part for version, part in parts.items() if version is not None), key=lambda part: rank(part.version))
    if None in parts:
        ordered.append(parts[None])
    return ordered, requirements


# --------------------------------------------------------------------------- the check

def check_project(project: ms.MilestoneProject, root=None, *, plans=(), own_plan: str | tuple | None = None, untracked=None,
                  sources: bool = True, frd_limit: int = FRD_MAX_BYTES, problems=(), tracker=None) -> Report:
    """All checks and computations over a parsed project.

    `root`: the project directory, needed only for the sha of the FRD (`sources`); None skips that check. `plans`: `PlanLink` of every copy
    of the plans in the read directories (all statuses; a plan with only archived copies counts for nothing). `own_plan`: the identity
    `(relative path, run)` of the plan given by `--plan`, with the run line of the copy in the argument directory (the caller reads it; None
    when that directory has no such file); that plan gives no `has-plan`. A string is the identity of a plan without a run line. `untracked`:
    relative paths of milestone files and of the release plan that git does not track (only `check` collects them; None: not checked).
    `problems`: `CollectionProblem` of the caller; a `file-skipped` there blocks the readiness of every milestone and package. `tracker`:
    `milestone_tracker.Tracker`, the cached reads of the tickets (None: no tracker fields and no tracker warnings)."""
    found: list = []
    release_notes: dict = {}   # version -> findings about it

    def add(code, path, line, message, version=None):
        finding = Finding(code, path, line, message, severity(code))
        found.append(finding)
        if version is not None:
            release_notes.setdefault(version, []).append(finding)
        return finding

    items = project.milestones
    count = len(items)
    by_id: dict = {}
    for position, item in enumerate(items):
        if item.id is not None:
            by_id.setdefault(item.id, []).append(position)
    for identity, positions in by_id.items():
        if len(positions) > 1:
            names = _shown([items[position].path for position in positions])
            for position in positions:
                add('duplicate-id', items[position].path, None, f'{identity} is used by {len(positions)} files: {names}')

    # graph of milestones (edges to dependencies)
    edges = [[] for _ in range(count)]
    for position, item in enumerate(items):
        for dependency in item.depends_on:
            targets = by_id.get(dependency)
            if not targets:
                add('unknown-dependency', item.path, item.depends_line, f'the dependency {dependency} does not exist')
            else:
                edges[position].extend(targets)
    components = strongly_connected(count, edges)
    cyclic = _cyclic(components, edges)
    component_of = [0] * count
    for number, component in enumerate(components):
        for node in component:
            component_of[node] = number
        if any(node in cyclic for node in component):
            names = sorted({items[node].id for node in component if items[node].id}, key=_number)
            shown = _shown(names)
            for node in component:
                add('cycle', items[node].path, items[node].depends_line, f'the dependencies form a cycle: {shown}')

    plan = project.release_plan
    order: dict = {}
    if plan.parsed:
        for position, release in enumerate(plan.releases):
            order.setdefault(release.version, position)

    # per milestone
    states = []
    for position, item in enumerate(items):
        state = MilestoneState(item)
        states.append(state)
        if not item.parsed:
            continue
        _check_dependencies(item, [items[target] for target in edges[position]], add)
        _check_packages(item, add)
        _check_releases(item, plan, order, add)
        if item.status == 'done':
            _check_done(item, add)
        if item.status in ('planned', 'in_progress', 'done') and not item.opinions:
            add('no-opinion', item.path, item.sections['opinion'].line if 'opinion' in item.sections else None,
                f'{item.id}: no owner opinion is recorded (work may start; the opinion is not a gate)')
        state.slices, state.requirements = _slices(item, order)

    # the cached reads of the tickets: warnings only, readiness does not depend on the tracker
    for position, item in enumerate(items):
        view = tracker.views.get(item.path) if tracker is not None else None
        if view is None or item.ticket is None:
            continue
        states[position].tracker = view.row
        if view.unverified is not None:
            add('tracker-unverified', item.path, item.ticket.line, f'{item.id}: the ticket {view.row["key"]} is unverified: {view.unverified}')
        elif view.row['drift']:
            add('tracker-drift', item.path, item.ticket.line,
                f'{item.id}: the ticket {view.row["key"]} is `{view.row["state"]}`: {drift_text(view.reasons)}')

    # releases: walked from the slices of each milestone (linear); a repeated version counts once, as its first section
    for position, item in enumerate(items):
        if not item.parsed:
            continue
        for part in states[position].slices:
            if part.version not in order:
                continue
            release = plan.releases[order[part.version]]
            if release.status == 'released':
                if part.state == 'open':
                    add('released-incomplete', item.path, item.releases_line,
                        f'release {release.version} is `released`, but the slice of {item.id} is not complete', release.version)
                elif part.state == 'empty' and part.listed:
                    add('empty-slice', item.path, item.releases_line,
                        f'release {release.version} is `released` and {item.id} has nothing in it', release.version)
            elif release.status == 'cancelled' and part.packages_total:
                add('release-cancelled', item.path, item.releases_line,
                    f'release {release.version} is `cancelled`, but {item.id} still has packages in it', release.version)
    latest = []   # per milestone: (order, version) of its latest slice with work in a known release, or None
    for state in states:
        known = [(order[part.version], part.version) for part in state.slices if part.version in order and part.state != 'empty']
        latest.append(max(known) if known else None)
    for position, item in enumerate(items):
        known = [order[version] for version in item.releases if version in order]
        if not item.parsed or not known:
            continue
        earliest = min(known)
        for target in edges[position]:
            if latest[target] is not None and latest[target][0] > earliest:
                add('release-dependency-order', item.path, item.releases_line,
                    f'the dependency {states[target].id} has work in the release {latest[target][1]}, later than the first release of {item.id}')

    # sources
    if sources and root is not None:
        read: dict = {}   # one read and hash per FRD path in one call (many milestones may name the same file)
        for item in items:
            if item.parsed and item.source is not None and item.source.kind == 'frd' and item.source.path:
                _check_source(item, root, frd_limit, add, read)

    # plans
    def add_plan(code, path, line, message, worktree, excluded):
        found.append(PlanFinding(code, path, line, message, severity(code), worktree, excluded))

    blocked_everywhere = None   # the problem named by the `data-error` of every milestone: of the source first, an excluded one last
    for problem in dict.fromkeys(problems):   # a repeated problem is one finding
        if problem.code not in COLLECTION_CODES:
            raise ValueError(f'not a code of a collection problem: {problem.code}')
        add_plan(problem.code, problem.path, problem.line, problem.message, problem.worktree, problem.excluded)
        if problem.code == 'file-skipped' and (blocked_everywhere is None or _preference(problem) < _preference(blocked_everywhere)):
            blocked_everywhere = problem
    links, progress = _check_plans(project, items, by_id, plans, add_plan)
    _check_progress(items, progress, add, add_plan)

    for path in sorted(set(untracked or ())):
        add('untracked-files', path, None, 'git does not track this file (ignored or not added); the milestones must be tracked')

    findings = sorted(list(project.findings) + found, key=lambda finding: (
        finding.path, finding.line or 0, finding.code, finding.message, getattr(finding, 'worktree', None) or ''))

    # errors: own, of the release plan (for milestones with releases), then over the dependencies
    own_errors: dict = {}
    for finding in findings:
        if finding.severity == 'error' and finding.code != TOO_MANY_FINDINGS:   # the complete list: readiness never depends on the cap
            own_errors.setdefault(finding.path, {}).setdefault(finding.code, finding.path)
    plan_errors = own_errors.get(plan.path, {})
    totals: list = [None] * len(components)
    for number, component in enumerate(components):
        merged: dict = {}
        for node in component:
            for code, path in own_errors.get(items[node].path, {}).items():
                merged.setdefault(code, path)
            if items[node].releases:
                for code, path in plan_errors.items():
                    merged.setdefault(code, path)
        for node in component:
            for target in edges[node]:
                if component_of[target] != number:
                    for code, path in totals[component_of[target]].items():
                        merged.setdefault(code, path)
        totals[number] = merged

    shown = cap_findings(findings)
    issues_of: dict = {}
    for finding in shown:
        issues_of.setdefault(finding.path, []).append(finding)
    own = None
    if own_plan is not None:
        own_path, own_run = (own_plan, None) if isinstance(own_plan, str) else own_plan
        own = (_normal(own_path), own_run or None)
    for position, state in enumerate(states):
        state.errors = totals[component_of[position]]
        if blocked_everywhere is not None and 'file-skipped' not in state.errors:   # an error of the milestone itself names its own file
            state.errors = {**state.errors, 'file-skipped': blocked_everywhere.path}
            if blocked_everywhere.excluded:
                state.excluded_errors = frozenset(('file-skipped',))
        state.issues = issues_of.get(state.path, [])
        _readiness(state, [items[target] for target in edges[position]], links, own)

    identities = sorted(by_id, key=_number)
    graph = _layers(identities, {identity: sorted({items[target].id for position in by_id[identity] for target in edges[position]},
                                                 key=_number)
                                 for identity in identities})
    layer_of = {identity: number for number, row in enumerate(graph.layers) for identity in row}
    for state in states:
        state.layer = layer_of.get(state.id)

    # one row per version (a repeated section is `duplicate-release` and adds no row); milestones in the order of `states`
    views = {}
    for release in plan.releases if plan.parsed else ():
        views.setdefault(release.version, ReleaseState(release))
    for state in states:
        for part in state.slices:
            if part.version in views:
                views[part.version].milestones.append((state, part))
    starts = [release.line for release in plan.releases] if plan.parsed else []
    for finding in issues_of.get(plan.path, []):
        section = bisect.bisect_right(starts, finding.line) - 1 if finding.line is not None else -1
        # only inside the section of that release: a line after its end is in a section that is no release (e.g. `## Notes`)
        if section >= 0 and (plan.releases[section].end is None or finding.line <= plan.releases[section].end):
            views[plan.releases[section].version].issues.append(finding)
    visible = {id(finding) for finding in shown}
    for version, view in views.items():
        view.issues += [finding for finding in release_notes.get(version, []) if id(finding) in visible]
    releases = list(views.values())

    status = 'FAIL' if any(finding.severity == 'error' for finding in findings) else 'PASS'
    return Report(status, shown, states, releases, graph, project.enabled, findings)


def cap_findings(findings: list, limit: int = MAX_FINDINGS_PER_FILE) -> list:
    """Per file at most `limit` findings in the given order (`findings` is sorted by path and line, so a file is one run), then one
    `too-many-findings` with the number left out; it is an error when an error is among them. Linear."""
    shown, path, number, omitted, error, excluded = [], None, 0, 0, False, True

    def flush():
        if omitted:
            message, weight = f'{omitted} more findings of this file are not shown', 'error' if error else 'warning'
            if excluded:   # every finding of the path is of an excluded worktree: so is the path in this one
                shown.append(PlanFinding(TOO_MANY_FINDINGS, path, None, message, weight, excluded=True))
            else:
                shown.append(Finding(TOO_MANY_FINDINGS, path, None, message, weight))

    for finding in findings:
        if finding.path != path:
            flush()
            path, number, omitted, error, excluded = finding.path, 0, 0, False, True
        number += 1
        excluded = excluded and getattr(finding, 'excluded', False)
        if number <= limit:
            shown.append(finding)
        else:
            omitted += 1
            error = error or finding.severity == 'error'
    flush()
    return shown


def _check_dependencies(item, targets, add) -> None:
    if item.status == 'abandoned':
        return
    for target in targets:
        if target.status == 'abandoned':
            add('dependency-abandoned', item.path, item.depends_line,
                f'the dependency {target.id} is abandoned: change the dependency (owner decision)')
    if item.status in ('in_progress', 'done') and any(target.status != 'done' for target in targets):
        waiting = sorted({target.id for target in targets if target.status != 'done'}, key=_number)
        add('started-before-dependency', item.path, item.status_line,
            f'{item.id} is `{item.status}` while {", ".join(waiting)} is not `done`')


def _check_packages(item, add) -> None:
    packages = _first_packages(item)
    decisions = {decision.id for decision in item.decisions}
    identities = list(packages)
    position = {identity: number for number, identity in enumerate(identities)}
    edges = [[] for _ in identities]
    for package in item.packages:
        for dependency in package.depends_on:
            target = packages.get(dependency)
            if target is None:
                add('unknown-package', item.path, package.line, f'{package.id} depends on {dependency}, which is not in the table')
                continue
            if packages[package.id] is package:
                edges[position[package.id]].append(position[dependency])
            if target.dropped is not None and package.dropped is None:
                add('package-dependency-dropped', item.path, package.line,
                    f'{package.id} depends on the dropped {dependency}: change the dependency')
            if package.received is not None and target.received is None and target.dropped is None:
                add('started-before-dependency', item.path, package.line,
                    f'{package.id} is received while {dependency} it depends on is not')
        if package.dropped is not None and package.dropped.decision not in decisions:
            add('unknown-decision', item.path, package.line, f'{package.id}: the decision {package.dropped.decision} is not in the log')
    components = strongly_connected(len(identities), edges)
    for node in sorted(_cyclic(components, edges)):
        package = packages[identities[node]]
        add('package-cycle', item.path, package.line, f'{package.id}: the package dependencies form a cycle')
    for requirement in item.requirements:
        for identity in requirement.packages:
            if identity not in packages:
                add('unknown-package', item.path, requirement.line, f'requirement {requirement.id} names {identity}, which is not in the table')
        if requirement.out_of_scope and requirement.out_of_scope not in decisions:
            add('unknown-decision', item.path, requirement.line,
                f'requirement {requirement.id}: the decision {requirement.out_of_scope} is not in the log')
    for gate in item.gates:
        if gate.before not in (None, ms.BEFORE_CLOSURE) and gate.before not in packages:
            add('unknown-package', item.path, gate.line, f'{gate.id} is before {gate.before}, which is not in the table')
        if gate.result is not None and gate.result not in decisions:
            add('unknown-decision', item.path, gate.line, f'{gate.id}: the decision {gate.result} is not in the log')
    if item.closure is not None and item.closure.decision not in decisions:
        add('unknown-decision', item.path, item.closure.line, f'closure: the decision {item.closure.decision} is not in the log')


def _check_releases(item, plan, order, add) -> None:
    listed = item.releases
    if listed and not plan.exists:
        add('missing-release-plan', item.path, item.releases_line, f'{item.id} lists releases, but {plan.path} does not exist')
    if listed and plan.parsed:
        for version in listed:
            if version not in order:
                add('unknown-release', item.path, item.releases_line, f'release {version} is not in {plan.path}')
    packages = _first_packages(item)
    listed_set = set(listed)
    for package in item.packages:
        if package.release is not None and package.release not in listed_set:
            add('package-release-not-listed', item.path, package.line,
                f'{package.id}: release {package.release} is not in the `Releases:` line of {item.id}')
        if package.release is None and len(listed) > 1 and package.dropped is None:
            add('unassigned-release', item.path, package.line, f'{package.id} has no release while {item.id} lists several')
        mine = effective_release(item, package)
        if package.dropped is not None or mine is None or mine not in order:
            continue
        for dependency in package.depends_on:
            target = packages.get(dependency)
            if target is None or target.dropped is not None:
                continue
            theirs = effective_release(item, target)
            if theirs is None:
                add('release-order', item.path, package.line, f'{package.id} (release {mine}) depends on {dependency} without a release')
            elif theirs in order and order[theirs] > order[mine]:
                add('release-order', item.path, package.line,
                    f'{package.id} (release {mine}) depends on {dependency} of the later release {theirs}')


def _check_done(item, add) -> None:
    packages = _first_packages(item)
    decisions = {decision.id for decision in item.decisions}

    def incomplete(line, message):
        add('done-incomplete', item.path, line, f'{item.id} is `done`, but {message}')

    for requirement in item.requirements:
        if requirement.out_of_scope:
            continue
        remaining = [identity for identity in requirement.packages if identity in packages and packages[identity].dropped is None]
        if not remaining:
            incomplete(requirement.line, f'requirement {requirement.id} has no package left: add one or decide `out of scope`')
        elif not requirement.evidence:
            incomplete(requirement.line, f'requirement {requirement.id} has no test or evidence')
    for package in item.packages:
        if package.received is None and package.dropped is None:
            incomplete(package.line, f'{package.id} is neither received nor dropped')
    for gate in item.gates:
        if gate.result is None:
            incomplete(gate.line, f'gate {gate.id} has no result')
    result = item.sections.get('result')
    if result is None or not result.text:
        incomplete(result.line if result else None, 'the `## Result` section is empty')
    if item.closure is None or item.closure.decision not in decisions:
        incomplete(item.closure.line if item.closure else item.status_line,
                   'no `Closure:` line names an entry of the decision log')


def _read_source(root, path: str, limit: int) -> tuple:
    """`(code, message, shas)` of reading the FRD `path`: code None and the blob shas of the raw bytes and of the CRLF->LF variant, or the code
    of the finding (`bad-source`, `source-unverified`) with its message and no shas. The bytes are dropped here."""
    problem = ms.source_path_problem(root, path)
    if problem:
        return 'bad-source', f'FRD path refused: {problem}', ()
    try:
        data = ms.read_project_file(root, path, limit)
    except FileNotFoundError:
        return 'source-unverified', 'the FRD is not in this checkout: its sha is not verified', ()
    except ms.SkipFile as reason:
        if ms.source_path_problem(root, path):
            return 'bad-source', f'FRD path refused: {reason}', ()
        return 'source-unverified', f'the FRD is not read ({reason}): its sha is not verified', ()
    return None, '', (blob_sha(data), blob_sha(data.replace(b'\r\n', b'\n')))


def _check_source(item, root, limit, add, read: dict) -> None:
    source = item.source
    key = _normal(source.path)
    if key not in read:
        read[key] = _read_source(root, source.path, limit)
    code, message, shas = read[key]
    if code is not None:
        add(code, item.path, source.line, message)
    elif source.sha not in shas:
        # the current sha is not shown: the path comes from the file, so the message would tell the hash of any file of the project
        add('source-changed', item.path, source.line, f'the FRD changed: its content no longer has the sha {source.sha} named in the milestone')


def _preference(copy) -> tuple:
    """Order of the copies (or problems) when one of them is named: the source, then a worktree shown on the page, then by name and path."""
    return (copy.worktree is not None, copy.excluded, copy.worktree or '', copy.path, copy.line or 0)


def _furthest(status) -> int:
    return _PLAN_ORDER.index(status) if status in _PLAN_ORDER else -1


def _status_copy(copies: list) -> PlanLink:
    """The copy that gives the status of a plan: of the directories with `.skillsync/runs/<run>/`, without such the source, without it any;
    among those the furthest status."""
    pool = ([copy for copy in copies if copy.run and copy.has_run_dir]
            or [copy for copy in copies if copy.source]
            or copies)
    return min(pool, key=lambda copy: (-_furthest(copy.status), _preference(copy)))


@dataclass(frozen=True)
class _Linked:
    """One plan bound to one package: its identity and the copy that is named (not archived, with the line of this package)."""
    path: str                  # normalized
    run: str | None
    copy: PlanLink


def _check_plans(project, items, by_id, plans, add) -> tuple[dict, dict]:
    """`(links, progress)`, both by `(M<n>, P<k>)` of an existing package. `links`: the plans with a copy that is not archived and names the
    package, as `_Linked` in the order of the reasons (path, run). `progress`: for each known status of those plans the one copy that gives
    it and is named (the first by `_preference`, so an excluded directory never replaces a shown one). The link findings are one per plan
    (and package), never one per copy. Linear but for the sorting."""
    copies_of: dict = {}   # identity -> its copies, all statuses
    for copy in plans:
        copies_of.setdefault((_normal(copy.path), copy.run or None), []).append(copy)
    package_ids: dict = {}   # milestone id -> ids of its packages (all files with that id)
    for identity, positions in by_id.items():
        package_ids[identity] = {package.id for position in positions for package in items[position].packages}

    def report(code, copy, message, excluded=False):
        add(code, copy.path, copy.line, message, copy.worktree, excluded or copy.excluded)

    links: dict = {}
    progress: dict = {}
    for (path, run), copies in sorted(copies_of.items(), key=lambda entry: (entry[0][0], entry[0][1] or '')):
        visible = [copy for copy in copies if copy.value is not None and copy.status != PLAN_ARCHIVED]
        if not visible:
            continue
        if not project.enabled:
            named = min(visible, key=_preference)
            report('milestone-unverified', named,
                   f'the plan names `{named.value}`, but this checkout has no milestone files: readiness is not verified')
            continue
        unknown = None
        targets: dict = {}   # package -> the named copy
        for copy in visible:
            target = copy.target
            if target is None or target[1] not in package_ids.get(target[0], ()):
                if unknown is None or _preference(copy) < _preference(unknown):
                    unknown = copy
            elif target not in targets or _preference(copy) < _preference(targets[target]):
                targets[target] = copy
        if unknown is not None:
            report('unknown-plan-link', unknown, f'the plan names `{unknown.value}`, which is no package of a milestone')
        if not targets:
            continue
        status = _status_copy(copies)
        for target, copy in targets.items():
            links.setdefault(target, []).append(_Linked(path, run, copy))
            givers = progress.setdefault(target, {})
            if status.status in _PLAN_ORDER and (status.status not in givers
                                                 or _preference(status) < _preference(givers[status.status])):
                givers[status.status] = status
    for target, group in links.items():   # in the order of (path, run): the plans were walked in it
        if len(group) < 2:
            continue
        paths: dict = {}
        for linked in group:
            paths[linked.path] = paths.get(linked.path, 0) + 1
        named = group[:10]   # as many as `_shown` writes
        names = _shown([linked.copy.path if paths[linked.path] == 1 else f'{linked.copy.path} (run {linked.run or "-"})'
                        for linked in named], total=len(group))
        hidden = any(linked.copy.excluded for linked in named)
        for linked in group:
            report('duplicate-plan-link', linked.copy, f'{target[0]}/{target[1]} is named by several plans: {names}', hidden)
    return links, progress


def _check_progress(items, progress, add, add_plan) -> None:
    for item in items:
        if not item.parsed or item.id is None:
            continue
        for package in _first_packages(item).values():
            givers = progress.get((item.id, package.id), {})   # status -> the named copy: at most one entry per status

            def mismatch(line, message, copy):
                add_plan('progress-mismatch', item.path, line, message, copy.worktree, copy.excluded)

            if item.status in ('draft', 'planned'):
                if package.received is not None:
                    add('progress-mismatch', item.path, item.status_line, f'{item.id} is `{item.status}`, but {package.id} is received')
                for status, copy in givers.items():
                    if status in _STARTED_PLAN:
                        mismatch(item.status_line, f'{item.id} is `{item.status}`, but the plan of {package.id} is `{status}`', copy)
            elif item.status in ms.CLOSED_STATUSES:
                for status, copy in givers.items():
                    if status in _OPEN_PLAN:
                        mismatch(item.status_line, f'{item.id} is `{item.status}`, but the plan of {package.id} is `{status}`', copy)
            if package.received is None and package.dropped is None and 'done' in givers:
                mismatch(package.line, f'the plan of {package.id} is `done`, but the package is not received', givers['done'])


def _normal(path: str | None) -> str | None:
    if path is None:
        return None
    parts = [part for part in path.replace('\\', '/').split('/') if part not in ('', '.')]
    return '/'.join(parts)


def _first_reasons(reasons) -> tuple[list, bool]:
    """At most MAX_REASONS reasons of a lazy iterable and whether there were more: the iterable is read up to the 21st reason, never further."""
    found = list(itertools.islice(reasons, MAX_REASONS + 1))
    return found[:MAX_REASONS], len(found) > MAX_REASONS


def _readiness(state: MilestoneState, targets: list, links: dict, own: tuple | None) -> None:
    """`ready` and `blocked_by` of the milestone and its packages. Reasons in the fixed order of the spec: `data-error` (by code),
    `milestone-status`, `milestone-dependency` (order of `Depends on:`, then path), `package-dependency` (order of the cell), `open-gate`
    (order of the table), `has-plan` (by path, then run; one per plan), `received`, `dropped`. They are produced lazily and read up to the 21st, so the work per package
    does not grow with the number of dependencies; `ready` is "no reason at all"."""
    item = state.milestone
    data = [Blocker('data-error', code, path, excluded=code in state.excluded_errors) for code, path in sorted(state.errors.items())]
    by_id: dict = {}
    for target in targets:
        by_id.setdefault(target.id, []).append(target)

    def waiting():
        for dependency in item.depends_on:
            found = by_id.get(dependency)
            if not found:
                yield Blocker('milestone-dependency', dependency, None)
                continue
            for target in sorted(found, key=lambda target: target.path) if len(found) > 1 else found:
                if target.status != 'done':
                    yield Blocker('milestone-dependency', dependency, target.path)

    def status_of(allowed):
        if item.status not in allowed:
            yield Blocker('milestone-status', item.status, item.path)

    state.blocked_by, state.truncated = _first_reasons(itertools.chain(data, status_of(('planned',)), waiting()))
    state.ready = not state.blocked_by
    if not item.parsed:
        return
    packages = _first_packages(item)
    # the reasons every package shares, read once and only as far as one package could need them
    common, common_more = _first_reasons(itertools.chain(data, status_of(('planned', 'in_progress')), waiting()))
    open_gates: dict = {}   # package id -> open gates before it, in the order of the table
    for gate in item.gates:
        if gate.result is None and gate.before not in (None, ms.BEFORE_CLOSURE):
            open_gates.setdefault(gate.before, []).append(gate)

    def own_reasons(package):
        for dependency in package.depends_on:
            target = packages.get(dependency)
            if target is None or target.received is None:
                yield Blocker('package-dependency', dependency, item.path)
        for gate in open_gates.get(package.id, ()):
            yield Blocker('open-gate', gate.id, item.path)
        for linked in links.get((item.id, package.id), ()):   # already in the order of the reasons
            if (linked.path, linked.run) != own:   # the plan of `--plan` gives no reason and takes no place
                yield Blocker('has-plan', package.id, linked.copy.path, linked.copy.worktree, linked.copy.excluded)
        if package.received is not None:
            yield Blocker('received', package.id, item.path)
        if package.dropped is not None:
            yield Blocker('dropped', package.id, item.path)

    for package in item.packages:
        view = PackageState(package, effective_release(item, package))
        if common_more:
            view.blocked_by, view.truncated = list(common), True
        else:
            view.blocked_by, view.truncated = _first_reasons(itertools.chain(common, own_reasons(package)))
        view.ready = not view.blocked_by
        state.packages.append(view)


# --------------------------------------------------------------------------- JSON shapes (the caller adds `schema`, `status` and masks)

def _issue(finding: Finding) -> dict:
    return {'code': finding.code, 'severity': finding.severity, 'line': finding.line}


def package_dict(view: PackageState, detail: bool = False) -> dict:
    package = view.package
    found = {'id': package.id, 'title': package.title, 'release': view.release,
             'received': None if package.received is None else {'sha': package.received.sha, 'date': package.received.date},
             'ready': view.ready, 'blockedBy': [blocker.as_dict() for blocker in view.blocked_by]}
    if view.truncated:
        found['blockedByTruncated'] = True
    if detail:
        found.update({'line': package.line, 'dependsOn': list(package.depends_on), 'fileArea': package.file_area, 'risk': package.risk,
                      'specPlan': package.spec_plan,
                      'dropped': None if package.dropped is None else {'date': package.dropped.date, 'decision': package.dropped.decision}})
    return found


def requirement_dict(view: RequirementState) -> dict:
    requirement = view.requirement
    return {'id': requirement.id, 'line': requirement.line, 'packages': list(requirement.packages), 'remaining': list(view.remaining),
            'outOfScope': requirement.out_of_scope, 'criterion': requirement.criterion, 'evidence': requirement.evidence,
            'notes': requirement.notes, 'release': view.release, 'covered': view.covered}


def milestone_dict(state: MilestoneState, detail: bool = False) -> dict:
    """The row of `milestones[]` (spec, "`skillsync status` i strona statusu"); `detail` (for `show`) adds requirements and lines."""
    item = state.milestone
    found = {
        'id': item.id, 'path': item.path, 'title': item.title, 'status': item.status, 'dependsOn': list(item.depends_on),
        'ready': state.ready, 'blockedBy': [blocker.as_dict() for blocker in state.blocked_by],
        **({'blockedByTruncated': True} if state.truncated else {}),
        'progress': state.total().counts(),
        'packages': [package_dict(view, detail) for view in state.packages],
        'releases': [part.as_dict() for part in state.slices],
        'gates': [{'id': gate.id, 'title': gate.title, 'before': gate.before, 'result': gate.result} for gate in item.gates],
        'decisions': [{'id': entry.id, 'when': entry.when, 'question': entry.question, 'choice': entry.choice, 'source': entry.source}
                      for entry in item.decisions],
        'opinions': [{'date': entry.date, 'text': entry.text} for entry in item.opinions],
        'tracker': None if state.tracker is None else dict(state.tracker),
        'issues': [_issue(finding) for finding in state.issues],
    }
    if detail:
        found['requirements'] = [requirement_dict(view) for view in state.requirements]
        found['listedReleases'] = list(item.releases)
        found['layer'] = state.layer
    return found


def release_dict(view: ReleaseState) -> dict:
    release = view.release
    return {'version': release.version, 'status': release.status, 'date': release.date,
            'milestones': [{'id': state.id, 'state': part.state, **part.counts()} for state, part in view.milestones],
            'issues': [_issue(finding) for finding in view.issues]}


def graph_dict(graph: Graph) -> dict:
    return {'layers': [list(row) for row in graph.layers], 'edges': [{'from': first, 'to': second} for first, second in graph.edges],
            'cyclic': list(graph.cyclic)}


def findings_dicts(findings) -> list:
    return [finding.as_dict() for finding in findings]
