"""Graf, gotowość, wycinki wydań, warunki `done`, sha FRD i kody `check` (`skillsync_workflow/milestone_check.py`). Dane zmyślone.

Dowód zdolności do porażki (mutacje, które muszą zaczerwienić testy):
- błąd zależności pośredniej nie przechodzi na zależny milestone -> `Readiness.test_error_of_an_indirect_dependency_blocks`;
- uszkodzony wiersz bramki daje paczkę gotową -> `Readiness.test_broken_gate_row_never_gives_a_ready_package`;
- wymaganie liczone w najwcześniejszym zamiast najpóźniejszym wydaniu -> `Slices.test_example_of_the_spec`;
- sha FRD bez wariantu CRLF->LF -> `Sources.test_crlf_variant_matches`;
- rekurencja w grafie -> `LargeGraphs`;
- kopie jednego planu liczone osobno -> `PlanCopies.test_copies_of_one_plan_are_one_plan`, `PlanCopies.test_link_warnings_count_plans`;
- status planu z pierwszej lepszej kopii -> `PlanCopies.test_status_of_the_plan`;
- `progress-mismatch` osobno dla każdego katalogu (iloczyn przy powtórzonym id) -> `PlanCopies.test_progress_names_one_directory_per_status`,
  `ManyCopies.test_progress_findings_do_not_grow_with_the_directories`;
- zgubiona flaga `excluded` uwagi o postępie -> `PlanCopies.test_progress_from_excluded_copies_only_stays_excluded`;
- `--plan` wyłączający po samej ścieżce -> `PlanCopies.test_own_plan_is_a_path_and_a_run`;
- `file-skipped` zebrany przez wywołującego nie blokuje -> `CollectionProblems.test_file_skipped_blocks_every_milestone`;
- kwadratowe przejścia (deduplikacja list parsera, skan wycinków, bramek, planu wydań) -> `ProjectAtTheLimits`.
"""
import os
import platform
import re
import shutil
import sys
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from skillsync_workflow import milestone_check as mc  # noqa: E402
from skillsync_workflow import milestones as ms  # noqa: E402
from tmp_paths import descend  # noqa: E402

FIXTURES = ROOT / 'tests' / 'fixtures' / 'milestone'
SHA = 'ab' * 20
RECEIVED = f'done {SHA} 2026-01-05'
DROPPED = 'dropped 2026-01-06 (D1)'
OPINION = '- 2026-01-02: "Fine." Effect: none.'
SPEC_ERRORS = """cycle unknown-dependency duplicate-id id-mismatch bad-header unknown-status bad-table package-cycle unknown-package
duplicate-entry unknown-decision package-dependency-dropped done-incomplete dependency-abandoned missing-release-plan bad-release-entry
unknown-release duplicate-release package-release-not-listed release-order released-incomplete bad-ticket bad-source file-skipped
too-many-findings""".split()
SPEC_WARNINGS = """no-opinion started-before-dependency milestone-unverified unknown-plan-link duplicate-plan-link source-changed
source-unverified untracked-files unassigned-release release-cancelled empty-slice release-dependency-order bad-config progress-mismatch
tracker-drift tracker-unverified worktree-skipped source-branch too-many-findings""".split()
PARSER_CODES = {'file-skipped', 'bad-header', 'unknown-status', 'id-mismatch', 'bad-table', 'bad-ticket', 'bad-source', 'duplicate-entry',
                'bad-release-entry', 'duplicate-release'}
LATER_PHASE_CODES = {'bad-config', 'tracker-drift', 'tracker-unverified'}   # F4
CAP_CODES = {'too-many-findings'}   # its own scenarios: `FindingsCap`


def table(title, columns, rows):
    head = f'## {title}\n\n| {" | ".join(columns)} |\n|{"---|" * len(columns)}\n'
    return head + ''.join(f'| {" | ".join(row)} |\n' for row in rows) + '\n'


def doc(number, status='planned', depends='-', releases=None, closure=None, source='brief', packages=(), requirements=(), gates=(),
        decisions=(), opinion=True, result=None):
    """A milestone file. `packages`: (id, release, depends, received); `requirements`: (id, packages, evidence); `gates`: (id, before,
    result); `decisions`: ids."""
    head = [f'# Milestone M{number}: Demo {number}', '', f'Status: {status}', f'Depends on: {depends}']
    if releases:
        head.append(f'Releases: {releases}')
    if closure:
        head.append(f'Closure: {closure}')
    head.append(f'Source: {source}')
    text = '\n'.join(head) + '\n\n'
    text += table('Packages', ('Id', 'Package', 'Release', 'Depends on', 'File area', 'Risk', 'Spec / plan', 'Received'),
                  [(identity, f'pkg {identity}', release, depends_on, 'a', 'low', '', received)
                   for identity, release, depends_on, received in packages])
    text += table('Requirements trace', ('Requirement', 'Package', 'Criterion', 'Test / evidence', 'Notes'),
                  [(identity, names, 'K1', evidence, '') for identity, names, evidence in requirements])
    text += table('Owner gates', ('Id', 'Gate', 'Before', 'Result'), [(identity, 'g', before, outcome) for identity, before, outcome in gates])
    if opinion:
        text += f'## Opinion\n\n{OPINION}\n\n'
    text += table('Decision log', ('Id', 'When', 'Question', 'Choice (verbatim)', 'Source'),
                  [(identity, '2026-01-01 10:00 +01:00', 'q', '"c"', 's') for identity in decisions])
    if result is not None:
        text += f'## Result\n\n{result}\n'
    return text


def releases_doc(*entries):
    return '# Releases\n\n' + ''.join(f'## Release {version}\n\nStatus: {status}\n\n' for version, status in entries)


def assert_time(test, elapsed, limit, what):
    """The spec measures the time thresholds on Linux: there they are asserted, elsewhere the time is only written down."""
    sys.stderr.write(f'\n[milestone timing] {what} {elapsed:.3f} s (limit {limit} s, {platform.system()})\n')
    if platform.system() == 'Linux':
        test.assertLess(elapsed, limit, what)


def codes(report, path=None):
    return sorted({finding.code for finding in report.findings if path is None or finding.path == path})


def blocker_codes(view):
    return [(blocker.code, blocker.ref) for blocker in view.blocked_by]


class Project(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='milestone-check-'))
        self.addCleanup(shutil.rmtree, self.root, True)

    def put(self, rel, content):
        path = descend(self.root, rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode('utf-8'))
        return path

    def files(self, *docs, releases=None):
        for text in docs:
            number = re.match(r'# Milestone M([0-9]+):', text).group(1)
            self.put(f'docs/milestones/M{number}-demo.md', text)
        if releases is not None:
            self.put('docs/releases.md', releases)

    def check(self, **kwargs):
        return mc.check_project(ms.parse_project(self.root), self.root, **kwargs)

    def state(self, report, identity):
        found = report.milestone(identity)
        self.assertEqual(len(found), 1, identity)
        return found[0]

    def package(self, report, identity, package):
        return next(view for view in self.state(report, identity).packages if view.package.id == package)


def path_of(number):
    return f'docs/milestones/M{number}-demo.md'


# --------------------------------------------------------------------------- codes

class CodeLists(unittest.TestCase):
    def test_lists_are_the_lists_of_the_spec(self):
        self.assertEqual(list(mc.ERROR_CODES), SPEC_ERRORS)
        self.assertEqual(list(mc.WARNING_CODES), SPEC_WARNINGS)
        self.assertEqual(mc.severity('cycle'), 'error')
        self.assertEqual(mc.severity('no-opinion'), 'warning')


class EveryCheckCode(Project):
    """One scenario per code that the check (not the parser) reports; together they must cover the whole list of the spec."""

    def scenario(self, code):
        plans, untracked, problems = (), None, ()
        if code in ('worktree-skipped', 'source-branch'):
            self.files(doc(1))
            problems = [mc.CollectionProblem(code, 'docs/plans', 'a message')]
        elif code == 'cycle':
            self.files(doc(1, depends='M2'), doc(2, depends='M1'))
        elif code == 'unknown-dependency':
            self.files(doc(1, depends='M9'))
        elif code == 'duplicate-id':
            self.files(doc(1))
            self.put('docs/milestones/M1-other.md', doc(1))
        elif code == 'package-cycle':
            self.files(doc(1, packages=[('P1', '', 'P2', ''), ('P2', '', 'P1', '')]))
        elif code == 'unknown-package':
            self.files(doc(1, packages=[('P1', '', 'P7', '')]))
        elif code == 'unknown-decision':
            self.files(doc(1, packages=[('P1', '', '', DROPPED)]))
        elif code == 'package-dependency-dropped':
            self.files(doc(1, packages=[('P1', '', '', DROPPED), ('P2', '', 'P1', '')], decisions=['D1']))
        elif code == 'done-incomplete':
            self.files(doc(1, status='done', packages=[('P1', '', '', '')], result='x', closure='D1 2026-01-09', decisions=['D1']))
        elif code == 'dependency-abandoned':
            self.files(doc(1, status='abandoned', result='why'), doc(2, depends='M1'))
        elif code == 'missing-release-plan':
            self.files(doc(1, releases='1.0'))
        elif code == 'unknown-release':
            self.files(doc(1, releases='1.0'), releases=releases_doc(('2.0', 'planned')))
        elif code == 'package-release-not-listed':
            self.files(doc(1, releases='1.0', packages=[('P1', '2.0', '', '')]), releases=releases_doc(('1.0', 'planned'), ('2.0', 'planned')))
        elif code == 'release-order':
            self.files(doc(1, releases='1.0, 2.0', packages=[('P1', '2.0', '', ''), ('P2', '1.0', 'P1', '')]),
                       releases=releases_doc(('1.0', 'planned'), ('2.0', 'planned')))
        elif code == 'released-incomplete':
            self.files(doc(1, status='in_progress', releases='1.0', packages=[('P1', '', '', '')]), releases=releases_doc(('1.0', 'released')))
        elif code == 'bad-source':
            self.put('outside/frd.md', 'x')
            self.files(doc(1, source=f'FRD docs/frd.md @ {SHA}'))
            try:
                os.symlink(self.root / 'outside', self.root / 'docs' / 'frd.md')
            except (OSError, NotImplementedError) as error:
                self.skipTest(f'dowiązania niedostępne ({type(error).__name__})')
            # the parser checks the path without the link; the link appears before the check reads the FRD
            project = ms.parse_project(self.root)
            for item in project.milestones:
                if item.source and item.source.kind == 'frd' and item.source.path is None:
                    item.source = ms.Source('frd', item.source.line, 'docs/frd.md', SHA)
            return mc.check_project(project, self.root)
        elif code == 'no-opinion':
            self.files(doc(1, opinion=False))
        elif code == 'started-before-dependency':
            self.files(doc(1), doc(2, status='in_progress', depends='M1'))
        elif code == 'milestone-unverified':
            plans = [mc.PlanLink('docs/plans/a.md', 'M1/P1', 'in_progress', 3)]
        elif code == 'unknown-plan-link':
            self.files(doc(1, packages=[('P1', '', '', '')]))
            plans = [mc.PlanLink('docs/plans/a.md', 'M1/P9', 'approved', 3)]
        elif code == 'duplicate-plan-link':
            self.files(doc(1, packages=[('P1', '', '', '')]))
            plans = [mc.PlanLink('docs/plans/a.md', 'M1/P1', 'approved', 3), mc.PlanLink('docs/plans/b.md', 'M1/P1', 'draft', 3)]
        elif code == 'source-changed':
            self.put('docs/frd.md', 'new text\n')
            self.files(doc(1, source=f'FRD docs/frd.md @ {SHA}'))
        elif code == 'source-unverified':
            self.files(doc(1, source=f'FRD docs/frd.md @ {SHA}'))
        elif code == 'untracked-files':
            self.files(doc(1))
            untracked = [path_of(1)]
        elif code == 'unassigned-release':
            self.files(doc(1, releases='1.0, 2.0', packages=[('P1', '', '', '')]), releases=releases_doc(('1.0', 'planned'), ('2.0', 'planned')))
        elif code == 'release-cancelled':
            self.files(doc(1, releases='1.0', packages=[('P1', '', '', '')]), releases=releases_doc(('1.0', 'cancelled')))
        elif code == 'empty-slice':
            self.files(doc(1, status='in_progress', releases='1.0, 2.0', packages=[('P1', '2.0', '', '')]),
                       releases=releases_doc(('1.0', 'released'), ('2.0', 'planned')))
        elif code == 'release-dependency-order':
            self.files(doc(1, releases='2.0', packages=[('P1', '', '', '')]), doc(2, depends='M1', releases='1.0', packages=[('P1', '', '', '')]),
                       releases=releases_doc(('1.0', 'planned'), ('2.0', 'planned')))
        elif code == 'progress-mismatch':
            self.files(doc(1, packages=[('P1', '', '', RECEIVED)]))
        else:
            raise AssertionError(f'no scenario for {code}')
        return self.check(plans=plans, untracked=untracked, problems=problems)

    def test_every_code_of_the_check(self):
        wanted = [code for code in SPEC_ERRORS + SPEC_WARNINGS if code not in PARSER_CODES | LATER_PHASE_CODES | CAP_CODES]
        for code in wanted:
            with self.subTest(code=code):
                self.tearDown_root()
                report = self.scenario(code)
                self.assertIn(code, codes(report))
                finding = next(finding for finding in report.findings if finding.code == code)
                self.assertEqual(finding.severity, mc.severity(code))
                if finding.severity == 'error':
                    self.assertEqual(report.status, 'FAIL')
                else:   # a scenario of a warning has no error: the warning alone keeps PASS
                    self.assertEqual([found.code for found in report.findings if found.severity == 'error'], [])
                    self.assertEqual(report.status, 'PASS')

    def tearDown_root(self):
        shutil.rmtree(self.root, True)
        self.root.mkdir()

    def test_parser_codes_reach_the_report(self):
        self.files(doc(1).replace('Status: planned', 'Status: later'))
        report = self.check()
        self.assertIn('unknown-status', codes(report))
        self.assertEqual(report.status, 'FAIL')


# --------------------------------------------------------------------------- graph

class GraphLayers(Project):
    def test_example_layers_and_parallel_milestones(self):
        report = mc.check_project(ms.parse_project(FIXTURES / 'example'), FIXTURES / 'example')
        self.assertEqual(report.status, 'PASS', [finding.as_dict() for finding in report.findings])
        self.assertEqual(report.graph.layers, [['M1', 'M4'], ['M2'], ['M3']])
        self.assertEqual(report.graph.edges, [('M1', 'M2'), ('M2', 'M3')])
        self.assertEqual(mc.graph_dict(report.graph)['edges'][0], {'from': 'M1', 'to': 'M2'})
        self.assertEqual(report.graph_status(), 'PASS')
        self.assertEqual([state.layer for state in report.milestones], [0, 1, 2, 0])

    def test_cycles(self):
        self.files(doc(1, depends='M1'), doc(2, depends='M3'), doc(3, depends='M4'), doc(4, depends='M2'), doc(5, depends='M4'), doc(6))
        report = self.check()
        cyclic = {finding.path for finding in report.findings if finding.code == 'cycle'}
        self.assertEqual(cyclic, {path_of(1), path_of(2), path_of(3), path_of(4)})
        self.assertEqual(report.graph.layers, [['M6']])
        self.assertEqual(report.graph.cyclic, ['M1', 'M2', 'M3', 'M4', 'M5'])
        self.assertEqual(report.graph_status(), 'FAIL')
        # behind a cycle: not ready, the code of the cycle in `blockedBy`
        self.assertIn(('data-error', 'cycle'), blocker_codes(self.state(report, 'M5')))
        self.assertTrue(self.state(report, 'M6').ready)

    def test_duplicate_id_covers_both_files_and_the_dependents(self):
        self.files(doc(1), doc(2, depends='M1'))
        self.put('docs/milestones/M1-again.md', doc(1))
        report = self.check()
        self.assertEqual({finding.path for finding in report.findings if finding.code == 'duplicate-id'},
                         {path_of(1), 'docs/milestones/M1-again.md'})
        self.assertEqual(len(report.milestone('M1')), 2)
        self.assertIn(('data-error', 'duplicate-id'), blocker_codes(self.state(report, 'M2')))
        self.assertEqual(report.graph_status(), 'FAIL')

    def test_package_cycle_and_self_dependency(self):
        self.files(doc(1, packages=[('P1', '', 'P1', ''), ('P2', '', 'P3', ''), ('P3', '', 'P2', ''), ('P4', '', '', '')]))
        report = self.check()
        lines = sorted(finding.message.split(':')[0] for finding in report.findings if finding.code == 'package-cycle')
        self.assertEqual(lines, ['P1', 'P2', 'P3'])
        self.assertFalse(self.package(report, 'M1', 'P4').ready)


def heavy_project(versions=12000, packages=4500, gates=4500, depends=28000, small=196):
    """`{path: text}` of a project within the limits of the commands (200 files, each under 512 KiB): a release plan with `versions` releases,
    M1 listing all of them, M2 with many packages and a gate before each, M3 with very long lists in cells, then `small` milestones, each
    depending on all earlier ones."""
    names = [f'1.{number}' for number in range(versions)]
    files = {'docs/releases.md': '# R\n' + ''.join(f'## Release {version}\nStatus: planned\n' for version in names)}

    def text(number, depends_on='-', releases=None, rows=(), requirements=(), gate_rows=()):
        return doc(number, depends=depends_on, releases=releases, packages=rows, requirements=requirements, gates=gate_rows)

    files[path_of(1)] = text(1, releases=', '.join(names),
                             rows=[(f'P{k}', names[k % versions], f'P{k - 1}' if k > 1 else '', '') for k in range(1, packages + 1)])
    files[path_of(2)] = text(2, rows=[(f'P{k}', '', '', '') for k in range(1, packages + 1)],
                             gate_rows=[(f'B{k}', f'P{k}', '') for k in range(1, gates + 1)])
    chain = ', '.join(f'P{k}' for k in range(1, depends + 1))
    files[path_of(3)] = text(3, rows=[('P1', '', chain, ''), ('P2', '', '', '')], requirements=[('W1', chain, 't')])
    for number in range(4, 4 + small):
        files[path_of(number)] = text(number, ', '.join(f'M{k}' for k in range(1, number)), ', '.join(names[:3]), rows=[('P1', '', '', '')],
                                      requirements=[('W1', 'P1', 't')])
    return files


class ProjectAtTheLimits(Project):
    """Lists far over the limits of the spec (12 000 releases, 28 000 dependencies) are cut without a cost that grows with them. On the
    station (Python 3.11) each part takes about 0.5 s here, while the quadratic versions took about 11 s (parser) and 10 s (check); the
    threshold of each part leaves a margin of about 10x. Asserted on Linux only."""
    THRESHOLD = 5.0

    def test_time_at_the_limits(self):
        files = heavy_project()
        self.assertEqual(len(files), 200)
        self.assertLess(max(len(text.encode('utf-8')) for text in files.values()), ms.MAX_FILE_BYTES)
        for rel, text in files.items():
            self.put(rel, text)
        started = time.monotonic()
        project = ms.parse_project(self.root)
        parsed = time.monotonic()
        report = mc.check_project(project, self.root)
        checked = time.monotonic()
        self.assertTrue(all(item.parsed for item in project.milestones))
        assert_time(self, parsed - started, self.THRESHOLD, 'parse_project, lists over the limits')
        assert_time(self, checked - parsed, self.THRESHOLD, 'check_project, lists over the limits')
        first = self.state(report, 'M1').milestone
        self.assertEqual(len(first.releases), ms.MAX_LIST_ITEMS)
        self.assertEqual(len(first.packages), ms.MAX_TABLE_ROWS)
        self.assertEqual(blocker_codes(self.package(report, 'M2', 'P7')), [('data-error', 'bad-table'), ('open-gate', 'B7')])
        self.assertEqual(len(self.state(report, 'M2').milestone.gates), ms.MAX_TABLE_ROWS)
        self.assertEqual(len(self.state(report, 'M3').packages[0].package.depends_on), ms.MAX_LIST_ITEMS)
        self.assertEqual(len(report.releases), 12000)   # the release plan has no limit of its own (only the size of the file)
        last = self.state(report, 'M199')
        self.assertEqual(last.milestone.depends_on, [f'M{k}' for k in range(1, 51)])
        self.assertIn(('data-error', 'bad-header'), blocker_codes(last))
        self.assertEqual(sorted({finding.code for finding in report.all_findings
                                 if finding.path == path_of(199) and finding.severity == 'error'}), ['bad-header'])

    def test_repeated_entries_of_long_lists_keep_the_first_order(self):
        self.files(doc(1, depends='M3, M2, M3', releases='2.0, 1.0, 2.0', packages=[('P1', '', 'P3, P2, P3', ''), ('P2', '', '', ''),
                                                                                  ('P3', '', '', '')],
                       requirements=[('W1', 'P2, P1, P2', 't')]), doc(2), doc(3))
        item = self.state(self.check(), 'M1').milestone
        self.assertEqual((item.depends_on, item.releases), (['M3', 'M2'], ['2.0', '1.0']))
        self.assertEqual((item.packages[0].depends_on, item.requirements[0].packages), (['P3', 'P2'], ['P2', 'P1']))


def limits_project(files=200, packages=200, depends=50):
    """The fixture of the spec ("Strategia testów"): `files` milestones of `packages` packages each, every milestone depending on the 50
    milestones before it (none `done`), every package on the 50 packages before it (none received), a gate before each package and a data
    error (`bad-header` of `Source:`) in every file."""
    found = {}
    for number in range(1, files + 1):
        rows = [(f'P{k}', '', ', '.join(f'P{j}' for j in range(max(1, k - depends), k)), '') for k in range(1, packages + 1)]
        found[path_of(number)] = doc(number, depends=', '.join(f'M{k}' for k in range(max(1, number - depends), number)) or '-',
                                     source='elsewhere', packages=rows, gates=[(f'B{k}', f'P{k}', '') for k in range(1, packages + 1)],
                                     requirements=[(f'W{k}', ', '.join(f'P{j}' for j in range(max(1, k - depends + 1), k + 1)), 't')
                                                   for k in range(1, packages + 1)])
    return found


class SpecLimitsFixture(Project):
    """200 files x 200 packages, 50 unready dependencies in the header and in the cells, a data error in every file. Each package carries
    20 reasons and `blockedByTruncated`; the reasons are made lazily, so their number (counted on `Blocker`) grows with the packages, not
    with packages x dependencies. On the station (Python 3.11): parse 5.9 s (21 MiB, the commands have no total limit), check 1.4 s.
    Times are asserted on Linux only."""

    def test_reasons_are_cut_and_the_cost_does_not_grow_with_the_dependencies(self):
        files = limits_project()
        sizes = [len(text.encode('utf-8')) for text in files.values()]
        self.assertEqual(len(files), ms.MAX_FILES)
        self.assertLess(max(sizes), ms.MAX_FILE_BYTES)
        for rel, text in files.items():
            self.put(rel, text)
        made = [0]

        class Counted(mc.Blocker):
            # the generated `__init__` of a dataclass ignores a `__post_init__` added by a subclass, so count in `__init__`
            def __init__(self, *args, **kwargs):
                made[0] += 1
                super().__init__(*args, **kwargs)

        started = time.monotonic()
        project = ms.parse_project(self.root)
        parsed = time.monotonic()
        with unittest.mock.patch.object(mc, 'Blocker', Counted):
            report = mc.check_project(project, self.root)
        checked = time.monotonic()
        rows = [mc.milestone_dict(state) for state in report.milestones]
        assert_time(self, parsed - started, 30.0, 'parse_project, 200 x 200 packages')
        assert_time(self, checked - parsed, 10.0, 'check_project, 200 x 200 packages')
        self.assertTrue(all(item.parsed for item in project.milestones))
        packages = [package for row in rows for package in row['packages']]
        self.assertEqual(len(packages), 200 * 200)
        self.assertFalse(any(package['ready'] for package in packages))
        self.assertTrue(all(len(package['blockedBy']) <= mc.MAX_REASONS for package in packages))
        # from M21 on a milestone alone gives 1 data error and at least 20 unfinished dependencies: every package of it is cut
        late = [package for row in rows[20:] for package in row['packages']]
        self.assertTrue(all(len(package['blockedBy']) == mc.MAX_REASONS and package.get('blockedByTruncated') is True for package in late))
        self.assertTrue(all(row.get('blockedByTruncated') is True for row in rows[20:]))
        self.assertNotIn('blockedByTruncated', rows[0]['packages'][0])   # M1/P1: data error and open gate only
        last = self.package(report, 'M200', 'P200')
        self.assertEqual(blocker_codes(last)[:2], [('data-error', 'bad-header'), ('milestone-dependency', 'M150')])
        # without the lazy cut every package would make about 50 + 50 + 1 reasons (4 million); with it at most 21 per package
        self.assertGreater(made[0], 0)
        self.assertLess(made[0], 200 * 200 * (mc.MAX_REASONS + 2))
        self.assertEqual(len(report.findings), 200)   # one data error per file, nothing to cut
        self.assertEqual(report.status, 'FAIL')


class FindingsCap(Project):
    """At most 50 findings per file in the order of the lines, then one `too-many-findings`; status and readiness from all findings."""

    def unknown(self, count):
        return [(f'W{k}', 'P9', 't') for k in range(1, count + 1)]

    def test_fifty_and_fifty_one(self):
        for count, shown in ((50, 50), (51, 51)):
            with self.subTest(count=count):
                self.files(doc(1, requirements=self.unknown(count)))
                report = self.check()
                mine = [finding for finding in report.findings if finding.path == path_of(1)]
                self.assertEqual(len(mine), shown)
                self.assertEqual(len(report.all_findings), count)
                if count > 50:
                    self.assertEqual((mine[-1].code, mine[-1].severity, mine[-1].line), ('too-many-findings', 'error', None))
                    self.assertIn('1 more', mine[-1].message)
                    self.assertEqual([finding.line for finding in mine[:-1]], sorted(finding.line for finding in mine[:-1]))
                else:
                    self.assertNotIn('too-many-findings', codes(report))
                self.assertEqual(report.status, 'FAIL')

    def test_only_warnings_left_out(self):
        self.files(doc(1, status='draft', packages=[(f'P{k}', '', '', RECEIVED) for k in range(1, 53)]))
        report = self.check()
        marker = report.findings[-1]
        self.assertEqual((marker.code, marker.severity), ('too-many-findings', 'warning'))
        self.assertIn('2 more', marker.message)
        self.assertEqual(report.status, 'PASS')
        self.assertIn('too-many-findings', [issue['code'] for issue in mc.milestone_dict(self.state(report, 'M1'))['issues']])

    def test_a_hidden_error_still_fails_and_blocks(self):
        # 52 warnings on the status line come first; the error on a later line is not shown
        self.files(doc(1, status='draft', packages=[(f'P{k}', '', '', RECEIVED) for k in range(1, 53)], requirements=[('W1', 'P99', 't')]),
                   doc(2, depends='M1', packages=[('P1', '', '', '')]))
        report = self.check()
        self.assertNotIn('unknown-package', [finding.code for finding in report.findings])
        self.assertIn('unknown-package', [finding.code for finding in report.all_findings])
        marker = [finding for finding in report.findings if finding.code == 'too-many-findings']
        self.assertEqual([finding.severity for finding in marker], ['error'])
        self.assertEqual(report.status, 'FAIL')
        self.assertIn(('data-error', 'unknown-package'), blocker_codes(self.package(report, 'M2', 'P1')))
        self.assertNotIn(('data-error', 'too-many-findings'), blocker_codes(self.package(report, 'M2', 'P1')))

    def test_graph_status_uses_all_findings(self):
        self.files(doc(1, depends='M2', status='draft', packages=[(f'P{k}', '', '', RECEIVED) for k in range(1, 60)]), doc(2, depends='M1'))
        report = self.check()
        self.assertEqual(report.graph_status(), 'FAIL')

    def test_cap_is_per_file_and_keeps_files_apart(self):
        self.files(doc(1, requirements=self.unknown(60)), doc(2, requirements=self.unknown(3)))
        report = self.check()
        self.assertEqual(len([finding for finding in report.findings if finding.path == path_of(1)]), 51)
        self.assertEqual(len([finding for finding in report.findings if finding.path == path_of(2)]), 3)
        self.assertEqual(len(self.state(report, 'M1').issues), 51)


class Reasons(Project):
    """At most 20 reasons in the fixed order; `blockedByTruncated` only when cut; the plan of `--plan` takes no place."""

    def chain(self, count, received=''):
        return [(f'P{k}', '', '', received) for k in range(1, count + 1)]

    def test_twenty_and_twenty_one_package_reasons(self):
        for count, truncated in ((20, False), (21, True)):
            with self.subTest(count=count):
                deps = ', '.join(f'P{k}' for k in range(1, count + 1))
                self.files(doc(1, packages=self.chain(count) + [('P99', '', deps, '')]))
                report = self.check()
                view = self.package(report, 'M1', 'P99')
                self.assertEqual(len(view.blocked_by), 20)
                self.assertEqual(view.truncated, truncated)
                row = mc.package_dict(view)
                self.assertEqual('blockedByTruncated' in row, truncated)
                if truncated:
                    self.assertIs(row['blockedByTruncated'], True)
                self.assertFalse(view.ready)

    def test_data_error_stays_first(self):
        deps = ', '.join(f'P{k}' for k in range(1, 21))
        self.files(doc(1, source='elsewhere', packages=self.chain(20) + [('P99', '', deps, '')]))
        view = self.package(self.check(), 'M1', 'P99')
        self.assertEqual(blocker_codes(view)[0], ('data-error', 'bad-header'))
        self.assertEqual(len(view.blocked_by), 20)
        self.assertTrue(view.truncated)

    def test_milestone_reasons(self):
        for count, truncated in ((20, False), (21, True)):
            with self.subTest(count=count):
                self.files(*[doc(k) for k in range(2, count + 2)], doc(1, depends=', '.join(f'M{k}' for k in range(2, count + 2))))
                report = self.check()
                state = self.state(report, 'M1')
                self.assertEqual(len(state.blocked_by), 20)
                self.assertEqual(state.truncated, truncated)
                self.assertEqual('blockedByTruncated' in mc.milestone_dict(state), truncated)
                self.assertEqual(state.blocked_by[0], mc.Blocker('milestone-dependency', 'M2', path_of(2)))

    def test_fixed_order(self):
        self.files(doc(9), doc(1, status='draft', depends='M9', source='elsewhere',
                           packages=[('P1', '', '', ''), ('P2', '', 'P1', RECEIVED)], gates=[('B1', 'P2', '')]))
        plans = [mc.PlanLink('docs/plans/b.md', 'M1/P2', 'approved', 3), mc.PlanLink('docs/plans/a.md', 'M1/P2', 'approved', 3)]
        view = self.package(self.check(plans=plans), 'M1', 'P2')
        self.assertEqual(blocker_codes(view), [
            ('data-error', 'bad-header'), ('milestone-status', 'draft'), ('milestone-dependency', 'M9'), ('package-dependency', 'P1'),
            ('open-gate', 'B1'), ('has-plan', 'P2'), ('has-plan', 'P2'), ('received', 'P2')])
        self.assertEqual([blocker.path for blocker in view.blocked_by if blocker.code == 'has-plan'], ['docs/plans/a.md', 'docs/plans/b.md'])

    def test_own_plan_takes_no_place(self):
        deps = ', '.join(f'P{k}' for k in range(1, 21))
        self.files(doc(1, packages=self.chain(20) + [('P99', '', deps, '')]))
        own = [mc.PlanLink('docs/plans/own.md', 'M1/P99', 'in_progress', 3)]
        view = self.package(self.check(plans=own, own_plan='docs/plans/own.md'), 'M1', 'P99')
        self.assertEqual((len(view.blocked_by), view.truncated), (20, False))
        other = own + [mc.PlanLink('docs/plans/other.md', 'M1/P99', 'approved', 3)]
        view = self.package(self.check(plans=other, own_plan='docs/plans/own.md'), 'M1', 'P99')
        self.assertEqual((len(view.blocked_by), view.truncated), (20, True))

    def test_reasons_are_made_lazily(self):
        # one milestone without dependencies: 200 packages, each depending on the 50 before it (none received) and with an open gate
        rows = [(f'P{k}', '', ', '.join(f'P{j}' for j in range(max(1, k - 50), k)), '') for k in range(1, 201)]
        self.files(doc(1, packages=rows, gates=[(f'B{k}', f'P{k}', '') for k in range(1, 201)]))
        project = ms.parse_project(self.root)
        made = [0]

        class Counted(mc.Blocker):
            # the generated `__init__` of a dataclass ignores a `__post_init__` added by a subclass, so count in `__init__`
            def __init__(self, *args, **kwargs):
                made[0] += 1
                super().__init__(*args, **kwargs)

        with unittest.mock.patch.object(mc, 'Blocker', Counted):
            report = mc.check_project(project, self.root)
        self.assertEqual(sum(view.truncated for view in self.state(report, 'M1').packages), 200 - 21 + 1)
        # at most 21 reasons are made per package (a full list would be up to 51 for most of them)
        self.assertGreater(made[0], 180 * mc.MAX_REASONS)   # 180 packages are cut: each made its 21 reasons
        self.assertLessEqual(made[0], 200 * (mc.MAX_REASONS + 1))

    def test_ready_needs_no_reason(self):
        self.files(doc(1, packages=[('P1', '', '', '')]))
        view = self.package(self.check(), 'M1', 'P1')
        self.assertEqual((view.ready, view.blocked_by, view.truncated), (True, [], False))
        self.assertNotIn('blockedByTruncated', mc.package_dict(view))


class LargeGraphs(unittest.TestCase):
    """No recursion and linear time: long chains and big cycles built in memory."""

    def project(self, count, depends):
        items = []
        for number in range(1, count + 1):
            item = ms.Milestone(f'docs/milestones/M{number}-x.md', number, status='planned', depends_on=depends(number), depends_line=4)
            item.packages = [ms.Package('P1', 10, depends_on=[]), ms.Package('P2', 11, depends_on=['P1'])]
            item.sections = {'opinion': ms.Section(20, OPINION)}
            item.opinions = [ms.Opinion('2026-01-02', 'x', 21)]
            items.append(item)
        return ms.MilestoneProject(milestones=items, enabled=True)

    def test_long_chain(self):
        count = 20000
        started = time.monotonic()
        report = mc.check_project(self.project(count, lambda number: [f'M{number - 1}'] if number > 1 else []))
        assert_time(self, time.monotonic() - started, 20.0, 'check_project, chain of 20 000')
        self.assertEqual(len(report.graph.layers), count)
        self.assertTrue(report.milestones[0].ready)
        self.assertFalse(report.milestones[-1].ready)

    def test_one_big_cycle_and_a_broken_root(self):
        count = 20000
        report = mc.check_project(self.project(count, lambda number: [f'M{number % count + 1}']))
        self.assertEqual(len([finding for finding in report.findings if finding.code == 'cycle']), count)
        self.assertEqual(report.graph.layers, [])
        project = self.project(count, lambda number: [f'M{number - 1}'] if number > 1 else ['M0'])
        report = mc.check_project(project)
        self.assertEqual(report.milestones[-1].errors, {'unknown-dependency': 'docs/milestones/M1-x.md'})

    def test_strongly_connected_is_iterative(self):
        count = 50000
        edges = [[(node + 1) % count] for node in range(count)]
        self.assertEqual([len(component) for component in mc.strongly_connected(count, edges)], [count])


# --------------------------------------------------------------------------- readiness

class Readiness(Project):
    def example(self, **kwargs):
        return mc.check_project(ms.parse_project(FIXTURES / 'example'), FIXTURES / 'example', **kwargs)

    def test_reasons_of_the_example(self):
        report = self.example(plans=[mc.PlanLink('docs/plans/e.md', 'M2/P3', 'in_progress', 5)])
        self.assertTrue(self.state(report, 'M4').ready)
        self.assertEqual(blocker_codes(self.state(report, 'M3')), [('milestone-dependency', 'M2')])
        self.assertEqual(blocker_codes(self.state(report, 'M2')), [('milestone-status', 'in_progress')])
        self.assertEqual(blocker_codes(self.package(report, 'M2', 'P1')), [('received', 'P1')])
        self.assertEqual(blocker_codes(self.package(report, 'M2', 'P3')), [('has-plan', 'P3')])
        self.assertEqual(self.package(report, 'M2', 'P3').blocked_by[0].path, 'docs/plans/e.md')
        self.assertEqual(blocker_codes(self.package(report, 'M2', 'P4')), [('package-dependency', 'P3'), ('open-gate', 'B1')])
        self.assertEqual(blocker_codes(self.package(report, 'M2', 'P5')), [('dropped', 'P5')])
        self.assertEqual(blocker_codes(self.package(report, 'M1', 'P1')), [('milestone-status', 'done'), ('received', 'P1')])
        self.assertEqual(blocker_codes(self.package(report, 'M3', 'P1')), [('milestone-dependency', 'M2')])

    def test_emphasised_or_annotated_link_still_binds_the_plan(self):
        for value in ('**M2/P3**', 'M2/P3 (widok)'):
            with self.subTest(value=value):
                report = self.example(plans=[mc.PlanLink('docs/plans/e.md', value, 'in_progress', 5)])
                self.assertEqual(blocker_codes(self.package(report, 'M2', 'P3')), [('has-plan', 'P3')])
                self.assertNotIn('unknown-plan-link', codes(report))

    def test_own_plan_removes_only_its_has_plan(self):
        plans = [mc.PlanLink('docs/plans/e.md', 'M2/P3', 'in_progress', 5)]
        report = self.example(plans=plans, own_plan='./docs/plans/e.md')
        self.assertTrue(self.package(report, 'M2', 'P3').ready)
        report = self.example(plans=plans + [mc.PlanLink('docs/plans/f.md', 'M2/P3', 'approved', 5)], own_plan='docs/plans/e.md')
        self.assertEqual(blocker_codes(self.package(report, 'M2', 'P3')), [('has-plan', 'P3')])
        self.assertIn('duplicate-plan-link', codes(report))

    def test_archived_plan_is_not_visible(self):
        report = self.example(plans=[mc.PlanLink('docs/plans/e.md', 'M2/P3', 'archived', 5)])
        self.assertTrue(self.package(report, 'M2', 'P3').ready)

    def test_broken_gate_row_never_gives_a_ready_package(self):
        self.files(doc(1, packages=[('P1', '', '', '')], gates=[('B1', 'P1', 'later')]))
        report = self.check()
        view = self.package(report, 'M1', 'P1')
        self.assertFalse(view.ready)
        self.assertIn(('data-error', 'bad-table'), blocker_codes(view))
        self.put(path_of(1), doc(1, packages=[('P1', '', '', '')], gates=[('B1', 'soon', '')]))
        view = self.package(self.check(), 'M1', 'P1')
        self.assertFalse(view.ready)
        self.assertIn(('data-error', 'bad-table'), blocker_codes(view))

    def test_broken_dependency_row_never_gives_a_ready_package(self):
        self.files(doc(1, packages=[('P1', '', '', ''), ('P2', '', 'P1, later', '')]))
        report = self.check()
        view = self.package(report, 'M1', 'P2')
        self.assertFalse(view.ready)
        self.assertIn(('data-error', 'bad-table'), blocker_codes(view))
        self.files(doc(1, packages=[('P1', '', '', '')]), doc(2, depends='M1, later', packages=[('P1', '', '', '')]))
        self.assertFalse(self.package(self.check(), 'M2', 'P1').ready)

    def test_error_of_an_indirect_dependency_blocks(self):
        broken = doc(1, status='done', result='r', closure='D1 2026-01-09', decisions=['D1']).replace('Source: brief', 'Source: elsewhere')
        self.files(broken, doc(2, status='done', depends='M1', result='r', closure='D1 2026-01-09', decisions=['D1']),
                   doc(3, depends='M2', packages=[('P1', '', '', '')]), doc(4, packages=[('P1', '', '', '')]))
        report = self.check()
        third = self.state(report, 'M3')
        self.assertFalse(third.ready)
        self.assertEqual(blocker_codes(third), [('data-error', 'bad-header')])
        self.assertEqual(third.blocked_by[0].path, path_of(1))
        self.assertIn(('data-error', 'bad-header'), blocker_codes(self.package(report, 'M3', 'P1')))
        self.assertTrue(self.state(report, 'M4').ready)

    def test_skipped_dependency_file_is_not_done(self):
        self.files(doc(2, depends='M1', packages=[('P1', '', '', '')]))
        self.put(path_of(1), b'\xff\xfe broken')
        report = self.check()
        second = self.state(report, 'M2')
        self.assertIn(('data-error', 'file-skipped'), blocker_codes(second))
        self.assertIn(('milestone-dependency', 'M1'), blocker_codes(second))
        self.assertFalse(self.package(report, 'M2', 'P1').ready)
        self.assertFalse(self.state(report, 'M1').ready)

    def test_skipped_by_the_total_limit(self):
        done = doc(1, status='done', result='r', closure='D1 2026-01-09', decisions=['D1']) + ('\n' + 'x' * 100) * 50
        self.files(done, doc(2, depends='M1', packages=[('P1', '', '', '')]))
        full = mc.check_project(ms.parse_project(self.root), self.root)
        self.assertTrue(self.package(full, 'M2', 'P1').ready)
        limited = mc.check_project(ms.parse_project(self.root, total_limit=3000), self.root)
        self.assertFalse(self.package(limited, 'M2', 'P1').ready)
        self.assertIn(('data-error', 'file-skipped'), blocker_codes(self.package(limited, 'M2', 'P1')))

    def test_release_plan_errors_cover_only_milestones_with_releases(self):
        self.files(doc(1, releases='1.0', packages=[('P1', '', '', '')]), doc(2, packages=[('P1', '', '', '')]),
                   releases='# R\n\n## Release 1.0\n\nStatus: someday\n')
        report = self.check()
        self.assertIn(('data-error', 'bad-release-entry'), blocker_codes(self.package(report, 'M1', 'P1')))
        self.assertTrue(self.package(report, 'M2', 'P1').ready)

    def test_open_gate_before_closure_does_not_stop_packages(self):
        self.files(doc(1, packages=[('P1', '', '', '')], gates=[('B1', 'closure', '')]))
        self.assertTrue(self.package(self.check(), 'M1', 'P1').ready)

    def test_status_of_the_milestone(self):
        for status, ready in (('draft', False), ('planned', True), ('in_progress', True), ('abandoned', False)):
            with self.subTest(status=status):
                self.files(doc(1, status=status, packages=[('P1', '', '', '')], result='why'))
                report = self.check()
                self.assertEqual(self.package(report, 'M1', 'P1').ready, ready)
                self.assertEqual(self.state(report, 'M1').ready, status == 'planned')

    def test_warnings_do_not_block(self):
        self.files(doc(1, opinion=False, packages=[('P1', '', '', '')]))
        report = self.check(untracked=[path_of(1)])
        self.assertEqual(report.status, 'PASS')
        self.assertEqual(codes(report), ['no-opinion', 'untracked-files'])
        self.assertTrue(self.package(report, 'M1', 'P1').ready)


# --------------------------------------------------------------------------- slices of releases

class Slices(Project):
    def test_example_of_the_spec(self):
        report = mc.check_project(ms.parse_project(FIXTURES / 'example'), FIXTURES / 'example')
        second = self.state(report, 'M2')
        rows = {part.version: (part.state, part.packages_done, part.packages_total, part.requirements_covered, part.requirements_total)
                for part in second.slices}
        self.assertEqual(rows['2.1.0'], ('complete', 2, 2, 2, 2))
        self.assertEqual(rows['2.2.0'], ('open', 0, 2, 0, 2))
        # W5 has only the dropped P5: it is unassigned and needs a new package or a decision
        self.assertEqual(rows[None], ('open', 0, 0, 0, 1))
        self.assertEqual([part.version for part in second.slices], ['2.1.0', '2.2.0', None])
        self.assertEqual(second.total().counts(), {'packages': {'done': 2, 'total': 4}, 'requirements': {'covered': 2, 'total': 5}})
        third = {view.requirement.id: view for view in second.requirements}['W3']
        self.assertEqual((third.release, third.covered, third.remaining), ('2.2.0', False, ['P2', 'P3']))
        self.assertEqual(second.milestone.status, 'in_progress')

    def test_release_views(self):
        report = mc.check_project(ms.parse_project(FIXTURES / 'example'), FIXTURES / 'example')
        rows = [mc.release_dict(view) for view in report.releases]
        self.assertEqual([row['version'] for row in rows], ['2.0.0', '2.1.0', '2.2.0'])
        self.assertEqual(rows[1]['milestones'], [{'id': 'M2', 'state': 'complete', 'packages': {'done': 2, 'total': 2},
                                                  'requirements': {'covered': 2, 'total': 2}}])
        self.assertEqual([entry['id'] for entry in rows[2]['milestones']], ['M2', 'M3'])
        self.assertEqual(rows[0]['status'], 'released')
        self.assertEqual(rows[0]['date'], '2026-01-10')

    def test_one_listed_release_is_the_default(self):
        self.files(doc(1, releases='1.0', packages=[('P1', '', '', RECEIVED)], requirements=[('W1', 'P1', 't')]),
                   releases=releases_doc(('1.0', 'released')))
        report = self.check()
        self.assertEqual(self.package(report, 'M1', 'P1').release, '1.0')
        self.assertEqual([(part.version, part.state) for part in self.state(report, 'M1').slices], [('1.0', 'complete')])
        self.assertNotIn('released-incomplete', codes(report))

    def test_requirement_with_an_unassigned_package_is_unassigned(self):
        self.files(doc(1, releases='1.0, 2.0', packages=[('P1', '1.0', '', RECEIVED), ('P2', '', '', '')],
                       requirements=[('W1', 'P1, P2', 't'), ('W2', 'P1', 't'), ('W3', 'out of scope (D1)', '')], decisions=['D1']),
                   releases=releases_doc(('1.0', 'planned'), ('2.0', 'planned')))
        report = self.check()
        first = self.state(report, 'M1')
        rows = {part.version: (part.package_ids, part.requirement_ids, part.state) for part in first.slices}
        self.assertEqual(rows, {'1.0': (['P1'], ['W2'], 'complete'), '2.0': ([], [], 'empty'), None: (['P2'], ['W1'], 'open')})
        self.assertEqual(first.total().requirements_total, 2)   # out of scope is not counted
        self.assertIn('unassigned-release', codes(report))

    def test_requirement_naming_a_missing_package_is_not_covered(self):
        self.files(doc(1, status='in_progress', packages=[('P1', '', '', RECEIVED)], requirements=[('W1', 'P1, P9', 'test_a')]))
        report = self.check()
        view = self.state(report, 'M1').requirements[0]
        self.assertFalse(view.covered)
        self.assertEqual(view.remaining, ['P1'])
        self.assertEqual(self.state(report, 'M1').total().requirements_covered, 0)
        self.assertIn('unknown-package', codes(report))

    def test_abandoned_milestones_count_in_released_and_cancelled_releases(self):
        self.files(doc(1, status='abandoned', releases='1.0', packages=[('P1', '', '', '')], result='why'),
                   doc(2, status='abandoned', releases='2.0', packages=[('P1', '', '', '')], result='why'),
                   releases=releases_doc(('1.0', 'released'), ('2.0', 'cancelled')))
        report = self.check()
        self.assertIn('released-incomplete', codes(report, path_of(1)))
        self.assertIn('release-cancelled', codes(report, path_of(2)))
        self.assertEqual(mc.release_dict(report.releases[0])['issues'],
                         [{'code': 'released-incomplete', 'severity': 'error', 'line': 5}])

    def test_earlier_slice_complete_while_the_milestone_is_open(self):
        report = mc.check_project(ms.parse_project(FIXTURES / 'example'), FIXTURES / 'example')
        self.assertNotIn('released-incomplete', codes(report))
        self.assertEqual(self.state(report, 'M2').slice('2.1.0').state, 'complete')

    def test_released_with_an_open_slice(self):
        self.files(doc(1, status='in_progress', releases='1.0', packages=[('P1', '', '', RECEIVED)], requirements=[('W1', 'P1', '')]),
                   releases=releases_doc(('1.0', 'released')))
        report = self.check()
        self.assertIn('released-incomplete', codes(report))   # W1 has no evidence
        self.assertEqual([finding.code for finding in report.releases[0].issues], ['released-incomplete'])
        self.assertFalse(self.state(report, 'M1').packages[0].ready)

    def test_dropped_packages_leave_the_slices(self):
        self.files(doc(1, releases='1.0', packages=[('P1', '', '', DROPPED)], decisions=['D1']), releases=releases_doc(('1.0', 'cancelled')))
        report = self.check()
        self.assertEqual(self.state(report, 'M1').slices[0].state, 'empty')
        self.assertNotIn('release-cancelled', codes(report))

    def test_release_order(self):
        self.files(doc(1, releases='1.0, 2.0', packages=[('P1', '1.0', '', ''), ('P2', '2.0', 'P1', ''), ('P3', '1.0', 'P2', ''),
                                                         ('P4', '1.0', 'P5', ''), ('P5', '', '', '')]),
                   releases=releases_doc(('1.0', 'planned'), ('2.0', 'planned')))
        report = self.check()
        broken = sorted(finding.message.split(' ')[0] for finding in report.findings if finding.code == 'release-order')
        self.assertEqual(broken, ['P3', 'P4'])

    def test_order_is_the_order_of_the_file_not_of_the_numbers(self):
        self.files(doc(1, releases='10.0, 9.0', packages=[('P1', '10.0', '', ''), ('P2', '9.0', 'P1', '')]),
                   releases=releases_doc(('10.0', 'planned'), ('9.0', 'planned')))
        self.assertNotIn('release-order', codes(self.check()))


# --------------------------------------------------------------------------- done

class Done(Project):
    def closed(self, **changes):
        values = dict(status='done', closure='D2 2026-01-09', packages=[('P1', '', '', RECEIVED), ('P2', '', '', DROPPED)],
                      requirements=[('W1', 'P1', 'test_a'), ('W2', 'out of scope (D1)', '')], gates=[('B1', 'closure', 'D2')],
                      decisions=['D1', 'D2'], result='Done.')
        values.update(changes)
        self.files(doc(1, **values))
        return self.check()

    def incomplete(self, report):
        return sorted(finding.message for finding in report.findings if finding.code == 'done-incomplete')

    def test_complete_milestone_passes(self):
        report = self.closed()
        self.assertEqual(report.status, 'PASS', [finding.as_dict() for finding in report.findings])

    def test_each_condition(self):
        cases = {
            'requirement W1 has no test': dict(requirements=[('W1', 'P1', '')]),
            'requirement W1 has no package left': dict(requirements=[('W1', 'P2', 'test_a')]),
            'requirement W3 has no package left': dict(requirements=[('W1', 'P1', 't'), ('W3', '', '')]),
            'P1 is neither received nor dropped': dict(packages=[('P1', '', '', ''), ('P2', '', '', DROPPED)]),
            'gate B1 has no result': dict(gates=[('B1', 'closure', '')]),
            'the `## Result` section is empty': dict(result=''),
            'no `Closure:` line': dict(closure=None),
        }
        for expected, change in cases.items():
            with self.subTest(expected=expected):
                report = self.closed(**change)
                messages = self.incomplete(report)
                self.assertEqual(len(messages), 1, messages)
                self.assertIn(expected, messages[0])
                self.assertEqual(report.status, 'FAIL')

    def test_missing_result_section_and_unknown_closure_decision(self):
        report = self.closed(result=None)
        self.assertTrue(any('`## Result`' in message for message in self.incomplete(report)))
        report = self.closed(closure='D7 2026-01-09')
        self.assertIn('unknown-decision', codes(report))
        self.assertTrue(any('`Closure:`' in message for message in self.incomplete(report)))

    def test_changed_frd_after_done_is_only_a_warning(self):
        self.put('docs/frd/demo.md', 'changed later\n')
        report = self.closed(source=f'FRD docs/frd/demo.md @ {SHA}')
        self.assertEqual(codes(report), ['source-changed'])
        self.assertEqual(report.status, 'PASS')

    def test_closed_fixture_with_opinion_and_its_log_line(self):
        report = mc.check_project(ms.parse_project(FIXTURES / 'example'), FIXTURES / 'example')
        first = self.state(report, 'M1')
        self.assertEqual(first.issues, [])
        self.assertEqual(len(first.milestone.opinions), 1)
        self.assertIn('2026-01-02', first.milestone.decisions[0].source)


# --------------------------------------------------------------------------- FRD

class Sources(Project):
    def frd(self, content, sha):
        self.put('docs/frd/demo.md', content)
        self.files(doc(1, source=f'FRD docs/frd/demo.md @ {sha}'))
        return self.check()

    def test_same_sha(self):
        self.assertEqual(codes(self.frd(b'one\ntwo\n', mc.blob_sha(b'one\ntwo\n'))), [])

    def test_crlf_variant_matches(self):
        self.assertEqual(codes(self.frd(b'one\r\ntwo\r\n', mc.blob_sha(b'one\ntwo\n'))), [])
        self.assertEqual(codes(self.frd(b'one\r\ntwo\r\n', mc.blob_sha(b'one\r\ntwo\r\n'))), [])

    def test_message_does_not_tell_the_sha_of_the_file(self):
        report = self.frd(b'one\n', mc.blob_sha(b'two\n'))
        message = next(finding.message for finding in report.findings if finding.code == 'source-changed')
        self.assertNotIn(mc.blob_sha(b'one\n'), message)
        self.assertNotIn(mc.blob_sha(b'one\n')[:7], message)

    def test_one_read_per_path(self):
        self.put('docs/frd/demo.md', b'one\n')
        same, other = mc.blob_sha(b'one\n'), mc.blob_sha(b'one')
        self.files(*(doc(number, source=f'FRD docs/frd/demo.md @ {other if number == 3 else same}') for number in range(1, 6)))
        project = ms.parse_project(self.root)
        original = ms.read_project_file
        with unittest.mock.patch.object(ms, 'read_project_file', side_effect=original) as reader:
            report = mc.check_project(project, self.root)
        self.assertEqual(reader.call_count, 1)
        self.assertEqual({finding.path for finding in report.findings if finding.code == 'source-changed'}, {path_of(3)})

    def test_cache_key_keeps_the_case_of_the_path(self):
        self.put('docs/frd/A.md', b'upper\n')
        if (self.root / 'docs' / 'frd' / 'a.md').exists():
            self.skipTest('the file system ignores the case of names')
        self.put('docs/frd/a.md', b'lower\n')
        upper, lower = mc.blob_sha(b'upper\n'), mc.blob_sha(b'lower\n')
        self.files(doc(1, source=f'FRD docs/frd/A.md @ {upper}'), doc(2, source=f'FRD docs/frd/a.md @ {lower}'))
        self.assertEqual(codes(self.check()), [])

    def test_changed(self):
        report = self.frd(b'one\n', mc.blob_sha(b'two\n'))
        self.assertEqual(codes(report), ['source-changed'])
        self.assertTrue(self.state(report, 'M1').ready)

    def test_blob_sha_is_the_one_of_git(self):
        self.assertEqual(mc.blob_sha(b''), 'e69de29bb2d1d6434b8b29ae775ad8c2e48c5391')
        self.assertEqual(mc.blob_sha(b'hello\n'), 'ce013625030ba8dba906f756967f9e9ca394464a')

    def test_missing_is_unverified_never_equal(self):
        self.files(doc(1, source=f'FRD docs/frd/none.md @ {SHA}'))
        self.assertEqual(codes(self.check()), ['source-unverified'])

    def test_too_big_or_a_directory_is_unverified(self):
        self.put('docs/frd/demo.md', b'x' * 100)
        self.files(doc(1, source=f'FRD docs/frd/demo.md @ {SHA}'))
        self.assertEqual(codes(mc.check_project(ms.parse_project(self.root), self.root, frd_limit=10)), ['source-unverified'])
        (self.root / 'docs' / 'frd' / 'dir.md').mkdir()
        self.files(doc(1, source=f'FRD docs/frd/dir.md @ {SHA}'))
        self.assertEqual(codes(self.check()), ['source-unverified'])

    def test_bad_paths(self):
        for value in ('/etc/passwd', '../outside.md', 'docs/../../x.md', 'C:/x.md'):
            with self.subTest(value=value):
                self.files(doc(1, source=f'FRD {value} @ {SHA}'))
                report = self.check()
                self.assertEqual(codes(report), ['bad-source'])
                self.assertFalse(self.state(report, 'M1').ready)

    def test_link_is_bad_source_and_not_read(self):
        self.put('real/frd.md', 'secret content\n')
        (self.root / 'docs').mkdir(exist_ok=True)
        try:
            os.symlink(self.root / 'real' / 'frd.md', self.root / 'docs' / 'frd.md')
        except (OSError, NotImplementedError) as error:
            self.skipTest(f'dowiązania niedostępne ({type(error).__name__})')
        self.files(doc(1, source=f'FRD docs/frd.md @ {mc.blob_sha(b"secret content")}'))
        report = self.check()
        self.assertEqual(codes(report), ['bad-source'])
        self.assertNotIn('secret content', ' '.join(finding.message for finding in report.findings))

    def test_without_root_or_sources_nothing_is_read(self):
        self.files(doc(1, source=f'FRD docs/frd/none.md @ {SHA}'))
        project = ms.parse_project(self.root)
        self.assertEqual(codes(mc.check_project(project)), [])
        self.assertEqual(codes(mc.check_project(project, self.root, sources=False)), [])


# --------------------------------------------------------------------------- plans, progress, dependencies

class PlansAndProgress(Project):
    def test_plan_link_line(self):
        text = '# Plan\n\nStatus: approved\nMilestone: M2/P3\n\n## Kroki\n\nMilestone: M9/P9\n'
        self.assertEqual(mc.plan_link_line(text), ('M2/P3', 4))
        self.assertIsNone(mc.plan_link_line('# Plan\n\n```\nMilestone: M1/P1\n```\n'))
        self.assertIsNone(mc.plan_link_line('# Plan\n\n## A\nMilestone: M1/P1\n'))
        self.assertEqual(mc.PlanLink('p', '`M2/P3`').target, ('M2', 'P3'))
        self.assertIsNone(mc.PlanLink('p', 'M2').target)
        self.assertIsNone(mc.PlanLink('p', 'M02/P1').target)
        for value in ('**M2/P3**', '_M2/P3_', '`M2/P3` (widok)', 'M2/P3 (widok)', 'M2/P3 — widok', 'M2/P3, later'):
            self.assertEqual(mc.PlanLink('p', value).target, ('M2', 'P3'), value)
        for value in ('M2/P3x', 'M2/P3/P4', 'M2/P34x', 'see M2/P3'):
            self.assertNotEqual(mc.PlanLink('p', value).target, ('M2', 'P3'), value)

    def test_unknown_links(self):
        self.files(doc(1, packages=[('P1', '', '', '')]))
        report = self.check(plans=[mc.PlanLink('docs/plans/a.md', 'M2/P1', 'draft', 3), mc.PlanLink('docs/plans/b.md', 'M1', 'draft', 3),
                                   mc.PlanLink('docs/plans/c.md', 'M1/P1', 'archived', 3)])
        self.assertEqual(sorted(finding.path for finding in report.findings if finding.code == 'unknown-plan-link'),
                         ['docs/plans/a.md', 'docs/plans/b.md'])
        self.assertTrue(self.package(report, 'M1', 'P1').ready)

    def test_unverified_without_files(self):
        report = self.check(plans=[mc.PlanLink('docs/plans/a.md', 'M1/P1', 'in_progress', 3)])
        self.assertEqual(codes(report), ['milestone-unverified'])
        self.assertEqual(report.status, 'PASS')
        self.assertFalse(report.enabled)

    def test_progress_mismatch(self):
        self.files(doc(1, packages=[('P1', '', '', ''), ('P2', '', '', '')]),
                   doc(2, status='done', result='r', closure='D1 2026-01-09', decisions=['D1'], packages=[('P1', '', '', RECEIVED)]))
        report = self.check(plans=[mc.PlanLink('docs/plans/a.md', 'M1/P1', 'in_progress', 3),
                                   mc.PlanLink('docs/plans/b.md', 'M1/P2', 'done', 3),
                                   mc.PlanLink('docs/plans/c.md', 'M2/P1', 'approved', 3)])
        messages = sorted(finding.message for finding in report.findings if finding.code == 'progress-mismatch')
        self.assertEqual(len(messages), 4, messages)

    def test_abandoned_dependency_and_early_start(self):
        self.files(doc(1, status='abandoned', result='why'), doc(2, depends='M1', status='in_progress'), doc(3, status='abandoned', depends='M1',
                                                                                                          result='why'))
        report = self.check()
        self.assertEqual({finding.path for finding in report.findings if finding.code == 'dependency-abandoned'}, {path_of(2)})
        self.assertIn('started-before-dependency', codes(report, path_of(2)))

    def test_received_before_its_dependency(self):
        self.files(doc(1, status='in_progress', packages=[('P1', '', '', ''), ('P2', '', 'P1', RECEIVED)]))
        self.assertEqual(codes(self.check()), ['started-before-dependency'])

    def test_unknown_references(self):
        self.files(doc(1, packages=[('P1', '', 'P8', '')], requirements=[('W1', 'P9', 't'), ('W2', 'out of scope (D4)', '')],
                       gates=[('B1', 'P7', ''), ('B2', 'closure', 'D5')]))
        report = self.check()
        self.assertEqual(len([finding for finding in report.findings if finding.code == 'unknown-package']), 3)
        self.assertEqual(len([finding for finding in report.findings if finding.code == 'unknown-decision']), 2)


# --------------------------------------------------------------------------- JSON shapes

def copy_of(name='a', value='M1/P1', status='approved', run='r1', worktree=None, **kwargs):
    """A copy of the plan `docs/plans/<name>.md`."""
    return mc.PlanLink(f'docs/plans/{name}.md', value, status, 3, run=run, worktree=worktree, **kwargs)


class PlanCopies(Project):
    """One plan, many copies (spec, "Plany z worktree")."""

    def setUp(self):
        super().setUp()
        self.files(doc(1, packages=[('P1', '', '', ''), ('P2', '', '', '')]))

    def found(self, report, code):
        return [finding for finding in report.findings if finding.code == code]

    def reasons(self, report, package='P1'):
        return [blocker.as_dict() for blocker in self.package(report, 'M1', package).blocked_by]

    def reason(self, name='a', worktree=None, package='P1'):
        found = {'code': 'has-plan', 'ref': package, 'path': f'docs/plans/{name}.md'}
        return found if worktree is None else {**found, 'worktree': worktree}

    def test_source_is_the_directory_without_a_name(self):
        self.assertTrue(copy_of().source)
        self.assertFalse(copy_of(worktree='w1').source)

    def test_copies_of_one_plan_are_one_plan(self):
        for run in ('r1', None):
            with self.subTest(run=run):
                report = self.check(plans=[copy_of(run=run), copy_of(run=run, worktree='w1'), copy_of(run=run, worktree='w2')])
                self.assertEqual(codes(report), [])
                self.assertEqual(self.reasons(report), [self.reason()])
        self.assertEqual(codes(self.check(plans=[copy_of(run=''), copy_of(run=None, worktree='w1')])), [])

    def test_another_run_or_path_is_another_plan(self):
        for label, other in (('run', copy_of(run='r2', worktree='w1')), ('no run line', copy_of(run=None, worktree='w1')),
                             ('path', copy_of('b', worktree='w1'))):
            with self.subTest(label):
                report = self.check(plans=[copy_of(), other])
                found = self.found(report, 'duplicate-plan-link')
                self.assertEqual(len(found), 2)
                self.assertEqual(sorted(finding.as_dict().get('worktree', '-') for finding in found), ['-', 'w1'])
                self.assertEqual(len(self.reasons(report)), 2)
        # the message tells the two plans of one path apart and never names a worktree
        message = self.found(self.check(plans=[copy_of(), copy_of(run='r2', worktree='w1')]), 'duplicate-plan-link')[0].message
        self.assertIn('docs/plans/a.md (run r1), docs/plans/a.md (run r2)', message)
        self.assertNotIn('w1', message)

    def test_duplicates_count_plans_not_copies(self):
        plans = [copy_of(name, worktree=worktree) for name in ('a', 'b') for worktree in (None, 'w1', 'w2')]
        report = self.check(plans=plans)
        found = self.found(report, 'duplicate-plan-link')
        self.assertEqual([(finding.path, finding.worktree) for finding in found],
                         [('docs/plans/a.md', None), ('docs/plans/b.md', None)])
        self.assertIn('several plans: docs/plans/a.md, docs/plans/b.md', found[0].message)
        self.assertEqual(self.reasons(report), [self.reason('a'), self.reason('b')])

    def test_link_warnings_count_plans(self):
        plans = [copy_of(value='M1/P9'), copy_of(value='M1/P8', worktree='w1'), copy_of(value='M1/P9', worktree='w2')]
        report = self.check(plans=plans)
        self.assertEqual([(finding.path, finding.worktree) for finding in self.found(report, 'unknown-plan-link')],
                         [('docs/plans/a.md', None)])
        self.assertEqual(len(self.found(self.check(plans=plans + [copy_of(value='M1/P9', run='r2')]), 'unknown-plan-link')), 2)
        # only a worktree copy is wrong: the finding names it; the right copy still binds its package
        report = self.check(plans=[copy_of(), copy_of(value='M1/P9', worktree='w1')])
        self.assertEqual([finding.as_dict()['worktree'] for finding in self.found(report, 'unknown-plan-link')], ['w1'])
        self.assertEqual(self.reasons(report), [self.reason()])
        self.assertEqual(self.found(self.check(plans=[copy_of(value='M1/P9', status='archived')]), 'unknown-plan-link'), [])

    def test_unverified_is_one_finding_per_plan(self):
        shutil.rmtree(self.root / 'docs')
        report = self.check(plans=[copy_of(worktree='w2'), copy_of(worktree='w1'), copy_of(status='archived')])
        self.assertEqual([finding.as_dict().get('worktree') for finding in report.findings], ['w1'])
        self.assertEqual(codes(report), ['milestone-unverified'])
        self.assertEqual(len(self.check(plans=[copy_of(), copy_of(run='r2')]).findings), 2)

    def test_any_copy_that_is_not_archived_blocks_and_is_named(self):
        for status in ('draft', 'approved', 'in_progress', 'done', None, 'unknown'):
            with self.subTest(status=status):
                report = self.check(plans=[copy_of(status='archived'), copy_of(status=status, worktree='old')])
                self.assertEqual(self.reasons(report), [self.reason(worktree='old')])
        report = self.check(plans=[copy_of(status='archived'), copy_of(status='archived', worktree='old')])
        self.assertTrue(self.package(report, 'M1', 'P1').ready)
        # the source is named when its copy blocks: no `worktree` field
        report = self.check(plans=[copy_of(worktree='a-first'), copy_of()])
        self.assertEqual(self.reasons(report), [self.reason()])
        self.assertNotIn('worktree', self.reasons(report)[0])

    def test_copies_that_name_different_packages_block_both(self):
        report = self.check(plans=[copy_of(value='M1/P2'), copy_of(value='M1/P1', worktree='old')])
        self.assertEqual(self.reasons(report, 'P1'), [self.reason(worktree='old')])
        self.assertEqual(self.reasons(report, 'P2'), [self.reason(package='P2')])
        self.assertEqual(codes(report), [])

    def test_many_copies_take_one_place(self):
        plans = [copy_of(worktree=f'w{number:02}') for number in range(30)]
        view = self.package(self.check(plans=plans), 'M1', 'P1')
        self.assertEqual((len(view.blocked_by), view.truncated, view.blocked_by[0].worktree), (1, False, 'w00'))

    def progress(self, *plans):
        """`(status in the message, worktree)` of the `progress-mismatch` findings of a plan against the `planned` M1."""
        return [(re.search(r'is `([a-z_]+)`(?:, but the package|$)', finding.message).group(1), finding.worktree)
                for finding in self.found(self.check(plans=list(plans)), 'progress-mismatch')]

    def test_status_of_the_plan(self):
        started = [('in_progress', 'w1')]
        # without a run directory the source wins, whatever the worktrees say
        self.assertEqual(self.progress(copy_of(status='approved'), copy_of(status='in_progress', worktree='w1')), [])
        # the directory with the run wins over the source
        self.assertEqual(self.progress(copy_of(status='approved'),
                                       copy_of(status='in_progress', worktree='w1', has_run_dir=True)), started)
        self.assertEqual(self.progress(copy_of(status='in_progress'), copy_of(status='approved', worktree='w1', has_run_dir=True)), [])
        # several run directories: the furthest status of them, not of the others
        self.assertEqual(self.progress(copy_of(status='approved', has_run_dir=True),
                                       copy_of(status='in_progress', worktree='w1', has_run_dir=True),
                                       copy_of(status='done', worktree='w2')), started)
        # no run directory and no source: the furthest status
        self.assertEqual(self.progress(copy_of(status='approved', worktree='w0'), copy_of(status='in_progress', worktree='w1'),
                                       copy_of(status='draft', worktree='w2')), started)
        # `archived` is the furthest: no mismatch, though the older copy still blocks
        plans = [copy_of(status='archived', worktree='w1'), copy_of(status='in_progress', worktree='w2')]
        self.assertEqual(self.progress(*plans), [])
        self.assertEqual(self.reasons(self.check(plans=plans)), [self.reason(worktree='w2')])
        # a directory has no run directory without a run line
        self.assertEqual(self.progress(copy_of(status='approved', run=None),
                                       copy_of(status='in_progress', run=None, worktree='w1', has_run_dir=True)), [])

    def test_copy_without_the_line_gives_status_only(self):
        plans = [copy_of(status='approved'), copy_of(value=None, status='in_progress', worktree='w1', has_run_dir=True)]
        self.assertEqual(self.progress(*plans), [('in_progress', 'w1')])
        report = self.check(plans=[copy_of(value=None)])
        self.assertEqual(codes(report), [])
        self.assertTrue(self.package(report, 'M1', 'P1').ready)

    def test_progress_findings_are_not_repeated_and_name_the_worktree(self):
        report = self.check(plans=[copy_of(status='done', worktree=worktree) for worktree in ('w1', 'w2', 'w3')])
        found = [finding.as_dict() for finding in self.found(report, 'progress-mismatch')]
        self.assertEqual(len(found), 2, found)   # the status of the milestone and the missing receipt
        self.assertEqual({row['worktree'] for row in found}, {'w1'})
        # two plans with the same status in the same directory give the same two findings, not four
        self.assertEqual(len(self.found(self.check(plans=[copy_of(status='done'), copy_of('b', status='done')]), 'progress-mismatch')), 2)
        found = [finding.as_dict() for finding in self.found(self.check(plans=[copy_of(status='done')]), 'progress-mismatch')]
        self.assertEqual([list(row) for row in found], [['code', 'severity', 'path', 'line', 'message']] * 2)

    def named(self, plans):
        """`(status, worktree, excluded)` of every `progress-mismatch` finding against the `planned` M1, sorted."""
        found = self.found(self.check(plans=plans), 'progress-mismatch')
        return sorted(((re.search(r'is `([a-z_]+)`(?:, but the package|$)', finding.message).group(1), finding.worktree or '',
                        finding.excluded) for finding in found))

    def test_progress_names_one_directory_per_status(self):
        # plans of one status in several directories: the source, then a shown worktree, then by name
        hidden = copy_of('a', status='in_progress', worktree='a-hidden', excluded=True)
        shown = [copy_of('b', status='in_progress', worktree='z-shown'), copy_of('c', status='in_progress', worktree='m-shown')]
        for plans in ([hidden, *shown], [*reversed(shown), hidden]):
            self.assertEqual(self.named(plans), [('in_progress', 'm-shown', False)])
        self.assertEqual(self.named([hidden, *shown, copy_of('d', status='in_progress')]), [('in_progress', '', False)])

    def test_progress_from_excluded_copies_only_stays_excluded(self):
        plans = [copy_of('a', status='done', worktree='h2', excluded=True), copy_of('b', status='done', worktree='h1', excluded=True),
                 copy_of('c', status='in_progress', worktree='shown')]
        # `done` comes only from excluded directories (two findings), `in_progress` from a shown one
        self.assertEqual(self.named(plans), [('done', 'h1', True), ('done', 'h1', True), ('in_progress', 'shown', False)])

    def test_own_plan_is_a_path_and_a_run(self):
        plans = [copy_of(), copy_of(worktree='w1'), copy_of(worktree='w2', status='in_progress')]
        report = self.check(plans=plans, own_plan=('./docs/plans/a.md', 'r1'))
        self.assertTrue(self.package(report, 'M1', 'P1').ready)   # every copy of the own plan
        for own in (None, ('docs/plans/a.md', 'r2'), ('docs/plans/a.md', None), 'docs/plans/a.md', ('docs/plans/b.md', 'r1')):
            with self.subTest(own=own):
                self.assertEqual(self.reasons(self.check(plans=plans, own_plan=own)), [self.reason()])
        # the same path with another run stays a reason, named by its worktree
        report = self.check(plans=plans + [copy_of(run='r2', worktree='w3')], own_plan=('docs/plans/a.md', 'r1'))
        self.assertEqual(self.reasons(report), [self.reason(worktree='w3')])
        self.assertIn('duplicate-plan-link', codes(report))
        report = self.check(plans=[copy_of(run=None), copy_of(run=None, worktree='w1')], own_plan=('docs/plans/a.md', ''))
        self.assertTrue(self.package(report, 'M1', 'P1').ready)

    def test_excluded_worktree_is_marked_and_a_shown_copy_is_preferred(self):
        report = self.check(plans=[copy_of(worktree='a-hidden', excluded=True), copy_of(worktree='b-shown')])
        view = self.package(report, 'M1', 'P1')
        self.assertEqual([(blocker.worktree, blocker.excluded) for blocker in view.blocked_by], [('b-shown', False)])
        hidden = [copy_of(value='M1/P9', worktree='h', excluded=True), copy_of('b', status='done', worktree='h', excluded=True),
                  copy_of('c', worktree='shown')]
        report = self.check(plans=hidden)
        self.assertEqual([(blocker.worktree, blocker.excluded) for blocker in self.package(report, 'M1', 'P1').blocked_by],
                         [('h', True), ('shown', False)])
        self.assertNotIn('excluded', self.reasons(report)[0])
        self.assertTrue(self.found(report, 'unknown-plan-link')[0].excluded)
        self.assertTrue(all(finding.excluded for finding in self.found(report, 'progress-mismatch')))
        # the message of the shown plan names the path of the hidden one: both findings are marked
        self.assertEqual([finding.excluded for finding in self.found(report, 'duplicate-plan-link')], [True, True])
        self.assertTrue(all('excluded' not in finding.as_dict() for finding in report.findings))
        report = self.check(plans=[copy_of(worktree='s1'), copy_of('b', worktree='s2')])
        self.assertEqual([finding.excluded for finding in report.findings], [False, False])

    def test_findings_of_one_path_are_cut_at_fifty(self):
        for excluded in (True, False):
            with self.subTest(excluded=excluded):
                plans = [copy_of(value='M1/P9', run=f'r{number:02}', worktree=f'w{number:02}', excluded=excluded)
                         for number in range(52)]
                report = self.check(plans=plans)
                self.assertEqual((len(report.findings), len(report.all_findings)), (51, 52))
                marker = report.findings[-1]
                self.assertEqual((marker.code, marker.severity), ('too-many-findings', 'warning'))
                self.assertEqual(getattr(marker, 'excluded', False), excluded)


class CollectionProblems(Project):
    def setUp(self):
        super().setUp()
        self.files(doc(1, packages=[('P1', '', '', '')]), doc(2, depends='M1', packages=[('P1', '', '', '')]), doc(3))

    def skipped(self, path='docs/plans/a.md', **kwargs):
        return mc.CollectionProblem('file-skipped', path, 'plan skipped: a link', **kwargs)

    def test_file_skipped_blocks_every_milestone(self):
        self.assertTrue(self.package(self.check(), 'M1', 'P1').ready)
        report = self.check(problems=[self.skipped(worktree='w1')])
        self.assertEqual(report.status, 'FAIL')
        self.assertEqual(report.graph_status(), 'PASS')
        for state in report.milestones:
            self.assertFalse(state.ready, state.id)
            self.assertIn({'code': 'data-error', 'ref': 'file-skipped', 'path': 'docs/plans/a.md'},
                          [blocker.as_dict() for blocker in state.blocked_by])
            for view in state.packages:
                self.assertFalse(view.ready)
                self.assertEqual(blocker_codes(view)[0], ('data-error', 'file-skipped'))
        self.assertEqual([finding.as_dict() for finding in report.findings],
                         [{'code': 'file-skipped', 'severity': 'error', 'path': 'docs/plans/a.md', 'line': None,
                           'message': 'plan skipped: a link', 'worktree': 'w1'}])

    def test_warnings_of_the_collection_do_not_block(self):
        report = self.check(problems=[mc.CollectionProblem('worktree-skipped', 'docs/plans', 'gone', worktree='w1'),
                                      mc.CollectionProblem('source-branch', '.github/.skillsync.yaml', 'other branch')])
        self.assertEqual(report.status, 'PASS')
        self.assertEqual(codes(report), ['source-branch', 'worktree-skipped'])
        self.assertEqual({finding.severity for finding in report.findings}, {'warning'})
        self.assertTrue(self.package(report, 'M1', 'P1').ready)
        self.assertEqual(['worktree' in finding.as_dict() for finding in report.findings], [False, True])

    def test_only_codes_of_the_collection(self):
        for code in ('cycle', 'has-plan', 'duplicate-plan-link'):
            with self.subTest(code=code), self.assertRaises(ValueError):
                self.check(problems=[mc.CollectionProblem(code, 'docs/plans', 'm')])

    def test_a_repeated_problem_is_one_finding(self):
        self.assertEqual(len(self.check(problems=[self.skipped(), self.skipped()]).findings), 1)
        self.assertEqual(len(self.check(problems=[self.skipped(), self.skipped(worktree='w1')]).findings), 2)

    def test_named_problem_and_excluded(self):
        hidden = self.skipped('docs/plans/a.md', worktree='h', excluded=True)
        report = self.check(problems=[hidden, self.skipped('docs/plans/z.md', worktree='shown')])
        blocker = self.package(report, 'M1', 'P1').blocked_by[0]
        self.assertEqual((blocker.path, blocker.excluded), ('docs/plans/z.md', False))
        report = self.check(problems=[hidden])
        blocker = self.package(report, 'M1', 'P1').blocked_by[0]
        self.assertEqual((blocker.path, blocker.excluded), ('docs/plans/a.md', True))
        self.assertTrue(report.findings[0].excluded)

    def test_the_file_skipped_of_a_milestone_keeps_its_path(self):
        self.put(path_of(3), b'\xff')
        report = self.check(problems=[self.skipped(excluded=True, worktree='h')])
        own = self.state(report, 'M3').blocked_by[0]
        self.assertEqual((own.ref, own.path, own.excluded), ('file-skipped', path_of(3), False))
        self.assertEqual(self.state(report, 'M1').blocked_by[0].path, 'docs/plans/a.md')


class ManyCopies(Project):
    """64 worktrees x 1000 plans: the cost grows with the number of copies, not with its square. Times are asserted on Linux only."""
    TREES, PLANS = 64, 1000

    def copies(self, own_run):
        return [mc.PlanLink(f'docs/plans/p{plan:04}.md', f'M1/P{plan % 200 + 1}', 'in_progress', 3,
                            run=f'r{plan}-{tree}' if own_run else f'r{plan}', worktree=f'w{tree:02}')
                for tree in range(self.TREES) for plan in range(self.PLANS)]

    def test_copies_of_the_same_plans_and_all_different_plans(self):
        self.files(doc(1, packages=[(f'P{k}', '', '', '') for k in range(1, 201)]))
        # milestones with one id (a data error): their packages share the plans
        for number in range(20):
            self.put(f'docs/milestones/M1-again{number}.md', Path(self.root, path_of(1)).read_text(encoding='utf-8'))
        project = ms.parse_project(self.root)
        for own_run, plans_per_package in ((False, 5), (True, 5 * 64)):
            with self.subTest(own_run=own_run):
                plans = self.copies(own_run)
                started = time.monotonic()
                report = mc.check_project(project, self.root, plans=plans)
                assert_time(self, time.monotonic() - started, 15.0, f'check_project, {len(plans)} copies, distinct={own_run}')
                found = [finding for finding in report.all_findings if finding.code == 'duplicate-plan-link']
                self.assertEqual(len(found), 200 * plans_per_package)
                self.assertLess(max(len(finding.message) for finding in found), 800)
                view = report.milestones[0].packages[0]
                self.assertEqual(sum(blocker.code == 'has-plan' for blocker in view.blocked_by), 5 if not own_run else 19)
                # progress findings: one per file and package (one status), whatever the number of plans and directories
                progress = [finding for finding in report.all_findings if finding.code == 'progress-mismatch']
                self.assertEqual(len(progress), 21 * 200)

    def test_progress_findings_do_not_grow_with_the_directories(self):
        """200 files with one id, plans of two statuses for every package in the source and 64 worktrees: per file and package one finding
        for `in_progress` and two for `done` (the status of the milestone, the missing receipt), not one set per directory."""
        files, packages = 200, 20
        text = doc(1, packages=[(f'P{k}', '', '', '') for k in range(1, packages + 1)])
        for number in range(files):
            self.put(f'docs/milestones/M1-copy{number:03}.md', text)
        trees = [None] + [f'w{tree:02}' for tree in range(64)]
        plans = [mc.PlanLink(f'docs/plans/{status}-{k}.md', f'M1/P{k}', status, 3, run=f'{status}-{k}-{tree}', worktree=tree)
                 for tree in reversed(trees) for status in ('in_progress', 'done') for k in range(1, packages + 1)]
        project = ms.parse_project(self.root)
        self.assertEqual(len(project.milestones), files)
        started = time.monotonic()
        report = mc.check_project(project, self.root, plans=plans)
        assert_time(self, time.monotonic() - started, 10.0, f'check_project, {files} files with one id, {len(trees)} directories')
        progress = [finding for finding in report.all_findings if finding.code == 'progress-mismatch']
        self.assertEqual(len(progress), files * packages * 3)
        self.assertEqual(len({(finding.path, finding.message) for finding in progress}), len(progress))
        self.assertEqual({finding.worktree for finding in progress}, {None})   # the source is the named directory


class ReleaseSectionIssues(Project):
    def test_finding_in_a_section_that_is_no_release_stays_out(self):
        self.files(doc(1, releases='1.0'), releases='# R\n\n## Release 1.0\n\nStatus: planned\n\n## Notes\n\n```\nopen\n')
        report = self.check()
        self.assertIn('bad-release-entry', codes(report))
        self.assertEqual(report.releases[0].issues, [])

    def test_finding_inside_the_section_is_kept(self):
        self.files(doc(1, releases='1.0'), releases='# R\n\n## Release 1.0\n\nStatus: someday\n')
        self.assertEqual([finding.code for finding in self.check().releases[0].issues], ['bad-release-entry'])


class RepeatedRelease(Project):
    def test_one_row_and_one_finding_per_version(self):
        self.files(doc(1, status='in_progress', releases='1.0', packages=[('P1', '', '', '')]),
                   releases='# R\n\n## Release 1.0\n\nStatus: released\n\n## Release 1.0\n\nStatus: released\n')
        report = self.check()
        self.assertEqual([view.release.version for view in report.releases], ['1.0'])
        self.assertEqual([finding.code for finding in report.findings].count('released-incomplete'), 1)
        self.assertEqual(sorted(finding.code for finding in report.releases[0].issues), ['duplicate-release', 'released-incomplete'])
        self.assertEqual(len(report.releases[0].milestones), 1)


class Shapes(Project):
    def test_milestone_row_has_the_keys_of_the_spec(self):
        report = mc.check_project(ms.parse_project(FIXTURES / 'example'), FIXTURES / 'example')
        row = mc.milestone_dict(self.state(report, 'M2'))
        self.assertEqual(list(row), ['id', 'path', 'title', 'status', 'dependsOn', 'ready', 'blockedBy', 'progress', 'packages', 'releases',
                                     'gates', 'decisions', 'opinions', 'tracker', 'issues'])
        self.assertEqual(list(row['packages'][0]), ['id', 'title', 'release', 'received', 'ready', 'blockedBy'])
        self.assertEqual(row['releases'][-1]['version'], None)
        self.assertEqual(list(row['blockedBy'][0]), ['code', 'ref', 'path'])
        detail = mc.milestone_dict(self.state(report, 'M2'), detail=True)
        self.assertEqual(detail['requirements'][2]['id'], 'W3')
        self.assertEqual(detail['packages'][4]['dropped'], {'date': '2026-02-07', 'decision': 'D1'})
        self.assertEqual(list(mc.findings_dicts([ms.Finding('cycle', 'p', None, 'm')])[0]), ['code', 'severity', 'path', 'line', 'message'])

    def test_skipped_file_row(self):
        self.put(path_of(1), b'\xff')
        report = self.check()
        row = mc.milestone_dict(report.milestones[0])
        self.assertFalse(row['ready'])
        self.assertEqual(row['packages'], [])
        self.assertIn({'code': 'data-error', 'ref': 'file-skipped', 'path': path_of(1)}, row['blockedBy'])


if __name__ == '__main__':
    unittest.main()
