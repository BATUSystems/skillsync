"""Graf, gotowość, wycinki wydań, warunki `done`, sha FRD i kody `check` (`skillsync_workflow/milestone_check.py`). Dane zmyślone.

Dowód zdolności do porażki (mutacje, które muszą zaczerwienić testy):
- błąd zależności pośredniej nie przechodzi na zależny milestone -> `Readiness.test_error_of_an_indirect_dependency_blocks`;
- uszkodzony wiersz bramki daje paczkę gotową -> `Readiness.test_broken_gate_row_never_gives_a_ready_package`;
- wymaganie liczone w najwcześniejszym zamiast najpóźniejszym wydaniu -> `Slices.test_example_of_the_spec`;
- sha FRD bez wariantu CRLF->LF -> `Sources.test_crlf_variant_matches`;
- rekurencja w grafie -> `LargeGraphs`.
"""
import os
import re
import shutil
import sys
import tempfile
import time
import unittest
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
unknown-release duplicate-release package-release-not-listed release-order released-incomplete bad-ticket bad-source file-skipped""".split()
SPEC_WARNINGS = """no-opinion started-before-dependency milestone-unverified unknown-plan-link duplicate-plan-link source-changed
source-unverified untracked-files unassigned-release release-cancelled empty-slice release-dependency-order bad-config progress-mismatch
tracker-drift tracker-unverified""".split()
PARSER_CODES = {'file-skipped', 'bad-header', 'unknown-status', 'id-mismatch', 'bad-table', 'bad-ticket', 'bad-source', 'duplicate-entry',
                'bad-release-entry', 'duplicate-release'}
LATER_PHASE_CODES = {'bad-config', 'tracker-drift', 'tracker-unverified'}   # F4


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
        plans, untracked = (), None
        if code == 'cycle':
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
        return self.check(plans=plans, untracked=untracked)

    def test_every_code_of_the_check(self):
        wanted = [code for code in SPEC_ERRORS + SPEC_WARNINGS if code not in PARSER_CODES | LATER_PHASE_CODES]
        for code in wanted:
            with self.subTest(code=code):
                self.tearDown_root()
                report = self.scenario(code)
                self.assertIn(code, codes(report))
                finding = next(finding for finding in report.findings if finding.code == code)
                self.assertEqual(finding.severity, mc.severity(code))
                self.assertEqual(report.status, 'FAIL' if finding.severity == 'error' else report.status)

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
        self.assertLess(time.monotonic() - started, 20.0)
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
