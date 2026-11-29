"""Fikstury `check` dla milestone'ów: para zła/dobra na każdy kod, przykład „Postęp w wydaniach”, `blockedBy`, warunki `done`, graf.

Źródło oczekiwań: spec CORE-2100-MILESTONE (K2, K3, K6, K7, K8, K14, K16, K18, K19). Projekty leżą w
`tests/fixtures/milestone/scenarios/<nazwa>/<strona>/`; dane są zmyślone. Przypadki, których nie da się trzymać w repozytorium
(CRLF, zły UTF-8, dowiązania, limity), powstają w katalogu tymczasowym.

Kody `bad-config`, `tracker-drift` i `tracker-unverified` należą do odczytu trackera (faza F4) i nie mają tu fikstur.

Dowód zdolności do porażki: każda asercja negatywna ma bliźniaczy przypadek dodatni w tym samym teście albo w parze `bad`/`ok`
(brak kodu w `ok` obok jego obecności w `bad`; M99 gotowy obok niegotowych M90 i M91).
"""
import os
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from skillsync_workflow import milestone_check as mc  # noqa: E402
from skillsync_workflow import milestones as ms  # noqa: E402
from tmp_paths import descend  # noqa: E402

SCENARIOS = ROOT / 'tests' / 'fixtures' / 'milestone' / 'scenarios'

# listy kodów przepisane ze speca („CLI”)
ERRORS = """cycle unknown-dependency duplicate-id id-mismatch bad-header unknown-status bad-table package-cycle unknown-package
duplicate-entry unknown-decision package-dependency-dropped done-incomplete dependency-abandoned missing-release-plan bad-release-entry
unknown-release duplicate-release package-release-not-listed release-order released-incomplete bad-ticket bad-source file-skipped""".split()
WARNINGS = """no-opinion started-before-dependency milestone-unverified unknown-plan-link duplicate-plan-link source-changed
source-unverified untracked-files unassigned-release release-cancelled empty-slice release-dependency-order bad-config progress-mismatch
tracker-drift tracker-unverified worktree-skipped source-branch""".split()
TRACKER_PHASE = {'bad-config', 'tracker-drift', 'tracker-unverified'}
# zamknięta lista kodów `blockedBy` („Graf i gotowość”)
BLOCKERS = {'milestone-status', 'milestone-dependency', 'package-dependency', 'open-gate', 'has-plan', 'received', 'dropped', 'data-error'}


def m(number, name='demo'):
    return f'docs/milestones/M{number}-{name}.md'


PLAN_A, PLAN_B = 'docs/plans/plan-a.md', 'docs/plans/plan-b.md'
RELEASES = 'docs/releases.md'

# scenariusz -> (kod, dokładny zbiór kodów strony `bad`, pliki ze znaleziskiem tego kodu, milestone dotknięty błędem)
ERROR_SCENARIOS = {
    'cycle': ('cycle', {'cycle'}, {m(1), m(2)}, 'M1'),
    'unknown-dependency': ('unknown-dependency', {'unknown-dependency'}, {m(1)}, 'M1'),
    'duplicate-id': ('duplicate-id', {'duplicate-id'}, {m(1), m(1, 'other')}, 'M1'),
    'id-mismatch': ('id-mismatch', {'id-mismatch'}, {m(1)}, 'M1'),
    'bad-header': ('bad-header', {'bad-header'}, {m(1)}, 'M1'),
    'unknown-status': ('unknown-status', {'unknown-status'}, {m(1)}, 'M1'),
    'bad-table': ('bad-table', {'bad-table'}, {m(1)}, 'M1'),
    'bad-table-dependency': ('bad-table', {'bad-table'}, {m(1)}, 'M1'),
    'package-cycle': ('package-cycle', {'package-cycle'}, {m(1)}, 'M1'),
    'unknown-package-dependency': ('unknown-package', {'unknown-package'}, {m(1)}, 'M1'),
    'unknown-package-requirement': ('unknown-package', {'unknown-package'}, {m(1)}, 'M1'),
    'unknown-package-gate': ('unknown-package', {'unknown-package'}, {m(1)}, 'M1'),
    'duplicate-entry-package': ('duplicate-entry', {'duplicate-entry'}, {m(1)}, 'M1'),
    'duplicate-entry-requirement': ('duplicate-entry', {'duplicate-entry'}, {m(1)}, 'M1'),
    'duplicate-entry-gate': ('duplicate-entry', {'duplicate-entry'}, {m(1)}, 'M1'),
    'duplicate-entry-decision': ('duplicate-entry', {'duplicate-entry'}, {m(1)}, 'M1'),
    'unknown-decision-dropped': ('unknown-decision', {'unknown-decision'}, {m(1)}, 'M1'),
    'unknown-decision-out-of-scope': ('unknown-decision', {'unknown-decision'}, {m(1)}, 'M1'),
    'unknown-decision-gate': ('unknown-decision', {'unknown-decision'}, {m(1)}, 'M1'),
    # `Zamknięcie:` z nieistniejącym wpisem łamie też warunek `done`
    'unknown-decision-closure': ('unknown-decision', {'unknown-decision', 'done-incomplete'}, {m(1)}, 'M1'),
    'package-dependency-dropped': ('package-dependency-dropped', {'package-dependency-dropped'}, {m(1)}, 'M1'),
    'done-incomplete': ('done-incomplete', {'done-incomplete'}, {m(1)}, 'M1'),
    'dependency-abandoned': ('dependency-abandoned', {'dependency-abandoned'}, {m(2)}, 'M2'),
    'missing-release-plan': ('missing-release-plan', {'missing-release-plan'}, {m(1)}, 'M1'),
    'bad-release-entry': ('bad-release-entry', {'bad-release-entry'}, {RELEASES}, 'M1'),
    'unknown-release': ('unknown-release', {'unknown-release'}, {m(1)}, 'M1'),
    'duplicate-release': ('duplicate-release', {'duplicate-release'}, {RELEASES}, 'M1'),
    'package-release-not-listed': ('package-release-not-listed', {'package-release-not-listed'}, {m(1)}, 'M1'),
    'release-order': ('release-order', {'release-order'}, {m(1)}, 'M1'),
    'release-order-unassigned': ('release-order', {'release-order', 'unassigned-release'}, {m(1)}, 'M1'),
    'released-incomplete': ('released-incomplete', {'released-incomplete'}, {m(1)}, 'M1'),
    'bad-ticket': ('bad-ticket', {'bad-ticket'}, {m(1)}, 'M1'),
    'bad-source': ('bad-source', {'bad-source'}, {m(1)}, 'M1'),
}
# scenariusz -> (kod, pliki ze znaleziskiem)
WARNING_SCENARIOS = {
    'no-opinion': ('no-opinion', {m(1)}),
    'started-before-dependency': ('started-before-dependency', {m(2)}),
    'started-before-dependency-package': ('started-before-dependency', {m(1)}),
    'milestone-unverified': ('milestone-unverified', {PLAN_A}),
    'unknown-plan-link': ('unknown-plan-link', {PLAN_A}),
    'unknown-plan-link-milestone': ('unknown-plan-link', {PLAN_A}),
    'duplicate-plan-link': ('duplicate-plan-link', {PLAN_A, PLAN_B}),
    'source-changed': ('source-changed', {m(1)}),
    'source-unverified': ('source-unverified', {m(1)}),
    'unassigned-release': ('unassigned-release', {m(1)}),
    'release-cancelled': ('release-cancelled', {m(1)}),
    'empty-slice': ('empty-slice', {m(1)}),
    'release-dependency-order': ('release-dependency-order', {m(2)}),
    'progress-mismatch': ('progress-mismatch', {m(1)}),
}
# bez pary na dysku: strona `bad` powstaje w teście z kopii `ok`
RUNTIME_SCENARIOS = {'file-skipped', 'untracked-files'}
# kody od wywołującego (`CollectionProblem`: zbieranie planów i checkout źródłowy); bez plików na dysku, para w `CallerCodes`, z repozytoriami
# git w `test_skillsync_milestone_integration.py`
CALLER_CODES = {'worktree-skipped': '.git/worktrees/side', 'source-branch': '.github/.skillsync.yaml'}


def plans_of(root):
    """Plany projektu z linią `Milestone:`, tak jak podaje je wywołujący `check_project`."""
    found = []
    for path in sorted((Path(root) / 'docs' / 'plans').glob('*.md')):
        text = path.read_text(encoding='utf-8')
        link = mc.plan_link_line(text)
        if link:
            status = re.search(r'^Status: (\S+)', text, re.MULTILINE)
            found.append(mc.PlanLink(path.relative_to(root).as_posix(), link[0], status.group(1) if status else None, link[1]))
    return found


def run(root, *, total_limit=None, **kwargs):
    kwargs.setdefault('plans', plans_of(root))
    return mc.check_project(ms.parse_project(root, total_limit=total_limit), root, **kwargs)


def codes(report):
    return {finding.code for finding in report.findings}


def pairs(view):
    return sorted((blocker.code, blocker.ref) for blocker in view.blocked_by)


def state(report, identity):
    found = report.milestone(identity)
    assert len(found) == 1, (identity, [item.path for item in found])
    return found[0]


def package(report, identity, name):
    found = [view for view in state(report, identity).packages if view.package.id == name]
    assert found, (identity, name)
    return found[0]


def line_of(path, fragment, occurrence=1):
    seen = 0
    for number, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
        if fragment in line:
            seen += 1
            if seen == occurrence:
                return number
    raise AssertionError(f'{fragment!r} x{occurrence} nie występuje w {path}')


def dependent(number, depends):
    """Poprawny milestone `planned` z jedną paczką; `depends`: `M<n>` albo `-`."""
    return f'''# Milestone M{number}: Zależny

Status: planned
Zależy od: {depends}
Źródło: opis

## Paczki

| Id | Paczka | Wydanie | Zależy od | Obszar plików | Ryzyko | Spec / plan | Odbiór |
|---|---|---|---|---|---|---|---|
| P1 | Paczka | | - | z/** | low | | |

## Śledzenie wymagań

| Wymaganie | Paczka | Kryterium | Test / dowód | Uwagi |
|---|---|---|---|---|

## Bramki właściciela

| Id | Bramka | Przed | Wynik |
|---|---|---|---|

## Opinia

- 2026-03-01: „Tak.” Skutek: brak.

## Dziennik decyzji

| Id | Kiedy | Pytanie | Wybór (dosłownie) | Źródło |
|---|---|---|---|---|
'''


class Temp(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix='milestone-fixtures-'))
        self.addCleanup(shutil.rmtree, self.base, True)
        self.copies = 0

    def copy(self, relative):
        self.copies += 1
        target = descend(self.base, f'copy-{self.copies}')
        shutil.copytree(descend(SCENARIOS, relative), target)
        return target

    def put(self, root, relative, content):
        path = descend(root, relative)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode('utf-8'))
        return path

    def edit(self, root, relative, old, new):
        path = descend(root, relative)
        text = path.read_text(encoding='utf-8')
        self.assertEqual(text.count(old), 1, f'{old!r} w {relative}')
        self.put(root, relative, text.replace(old, new))

    def symlink(self, target, link):
        try:
            os.symlink(target, link, target_is_directory=Path(target).is_dir())
        except (OSError, NotImplementedError) as error:
            self.skipTest(f'dowiązania niedostępne ({type(error).__name__})')


# --------------------------------------------------------------------------- one pair per code

class CodePairs(unittest.TestCase):
    def test_every_code_of_the_spec_has_a_scenario(self):
        covered = {entry[0] for entry in ERROR_SCENARIOS.values()} | {entry[0] for entry in WARNING_SCENARIOS.values()}
        self.assertEqual(covered | RUNTIME_SCENARIOS | set(CALLER_CODES), set(ERRORS + WARNINGS) - TRACKER_PHASE)
        on_disk = {path.parent.name for path in SCENARIOS.glob('*/bad')}
        self.assertEqual(on_disk, set(ERROR_SCENARIOS) | set(WARNING_SCENARIOS))
        self.assertEqual({path.parent.name for path in SCENARIOS.glob('*/ok')}, on_disk | RUNTIME_SCENARIOS)

    def test_error_fixture_fails_with_its_code(self):
        for name, (code, expected, paths, _affected) in ERROR_SCENARIOS.items():
            with self.subTest(scenario=name):
                report = run(SCENARIOS / name / 'bad')
                self.assertEqual(codes(report), expected, [finding.as_dict() for finding in report.findings])
                self.assertEqual(report.status, 'FAIL')
                own = [finding for finding in report.findings if finding.code == code]
                self.assertEqual({finding.path for finding in own}, paths)
                self.assertEqual({finding.severity for finding in own}, {'error'})
                for row in mc.findings_dicts(own):
                    self.assertEqual(set(row), {'code', 'severity', 'path', 'line', 'message'})
                    self.assertTrue(row['message'])

    def test_twin_of_an_error_fixture_is_clean(self):
        for name in ERROR_SCENARIOS:
            with self.subTest(scenario=name):
                report = run(SCENARIOS / name / 'ok')
                self.assertEqual([finding.as_dict() for finding in report.findings], [])
                self.assertEqual(report.status, 'PASS')

    def test_warning_fixture_passes_with_its_code_and_blocks_nothing_by_data(self):
        for name, (code, paths) in WARNING_SCENARIOS.items():
            with self.subTest(scenario=name):
                report = run(SCENARIOS / name / 'bad')
                self.assertEqual(codes(report), {code}, [finding.as_dict() for finding in report.findings])
                self.assertEqual(report.status, 'PASS')
                self.assertEqual({finding.path for finding in report.findings}, paths)
                self.assertEqual({finding.severity for finding in report.findings}, {'warning'})
                reasons = {blocker.code for item in report.milestones for view in [item, *item.packages] for blocker in view.blocked_by}
                self.assertNotIn('data-error', reasons)
                self.assertLessEqual(reasons, BLOCKERS)

    def test_twin_of_a_warning_fixture_is_clean(self):
        for name in WARNING_SCENARIOS:
            with self.subTest(scenario=name):
                report = run(SCENARIOS / name / 'ok')
                self.assertEqual([finding.as_dict() for finding in report.findings], [])

    def test_untracked_files_pair(self):
        root = SCENARIOS / 'untracked-files' / 'ok'
        self.assertEqual(codes(run(root, untracked=[])), set())
        report = run(root, untracked=[m(1)])
        self.assertEqual([(finding.code, finding.severity, finding.path) for finding in report.findings],
                         [('untracked-files', 'warning', m(1))])
        self.assertEqual(report.status, 'PASS')
        self.assertTrue(state(report, 'M1').ready)

    def test_table_and_reference_errors_name_the_line(self):
        cases = (('bad-table', 'bad-table', '| B1 |', 1), ('bad-table-dependency', 'bad-table', '| P2 |', 1),
                 ('duplicate-entry-package', 'duplicate-entry', '| P1 |', 2), ('duplicate-entry-gate', 'duplicate-entry', '| B1 |', 2),
                 ('duplicate-entry-decision', 'duplicate-entry', '| D1 |', 2), ('duplicate-entry-requirement', 'duplicate-entry', '| W1 |', 2),
                 ('unknown-package-gate', 'unknown-package', '| B1 |', 1), ('unknown-decision-gate', 'unknown-decision', '| B1 |', 1),
                 ('package-dependency-dropped', 'package-dependency-dropped', '| P2 | Paczka', 1))
        for name, code, fragment, occurrence in cases:
            with self.subTest(scenario=name):
                root = SCENARIOS / name / 'bad'
                report = run(root)
                lines = [finding.line for finding in report.findings if finding.code == code]
                self.assertEqual(lines, [line_of(root / 'docs' / 'milestones' / 'M1-demo.md', fragment, occurrence)])


# --------------------------------------------------------------------------- codes of the caller

class CallerCodes(unittest.TestCase):
    """`worktree-skipped` i `source-branch` to ostrzeżenia: PASS i gotowość bez zmian („Plany z worktree”, „Źródło i zakres projektu”).
    Kontrola: ta sama droga z `file-skipped` blokuje."""

    def test_they_are_warnings_that_block_nothing(self):
        root = SCENARIOS / 'unknown-decision-gate' / 'ok'
        for code, path in CALLER_CODES.items():
            with self.subTest(code=code):
                report = run(root, problems=[mc.CollectionProblem(code, path, 'zmyślony powód')])
                self.assertEqual([(finding.code, finding.severity, finding.path) for finding in report.findings], [(code, 'warning', path)])
                self.assertEqual(report.status, 'PASS')
                self.assertTrue(package(report, 'M1', 'P1').ready)
        report = run(root, problems=[mc.CollectionProblem('file-skipped', 'docs/plans', 'zmyślony powód')])
        self.assertEqual(report.status, 'FAIL')
        self.assertFalse(package(report, 'M1', 'P1').ready)


# --------------------------------------------------------------------------- K19: errors never give readiness

class ErrorsBlock(Temp):
    def chain(self, name, side, affected):
        root = self.copy(f'{name}/{side}')
        self.put(root, m(90, 'next'), dependent(90, affected))
        self.put(root, m(91, 'after'), dependent(91, 'M90'))
        self.put(root, m(99, 'free'), dependent(99, '-'))
        return run(root)

    def test_every_error_blocks_the_milestone_and_everything_behind_it(self):
        for name, (code, _expected, _paths, affected) in ERROR_SCENARIOS.items():
            with self.subTest(scenario=name):
                report = self.chain(name, 'bad', affected)
                for identity in (affected, 'M90', 'M91'):
                    for item in report.milestone(identity):
                        self.assertFalse(item.ready, identity)
                        self.assertIn(('data-error', code), pairs(item), identity)
                        for view in item.packages:
                            self.assertFalse(view.ready, (identity, view.package.id))
                            self.assertIn(('data-error', code), pairs(view), (identity, view.package.id))
                self.assertIn(('milestone-dependency', 'M90'), pairs(package(report, 'M91', 'P1')))
                self.assertTrue(state(report, 'M99').ready)
                self.assertTrue(package(report, 'M99', 'P1').ready)

    def test_twin_gives_no_data_error_behind_it(self):
        for name, (_code, _expected, _paths, affected) in ERROR_SCENARIOS.items():
            with self.subTest(scenario=name):
                report = self.chain(name, 'ok', affected)
                for item in report.milestones:
                    for view in [item, *item.packages]:
                        self.assertNotIn('data-error', {blocker.code for blocker in view.blocked_by}, item.path)
                self.assertTrue(package(report, 'M99', 'P1').ready)

    def test_error_of_the_release_plan_reaches_a_milestone_without_releases_only_through_a_dependency(self):
        for name in ('bad-release-entry', 'duplicate-release'):
            with self.subTest(scenario=name):
                report = self.chain(name, 'bad', 'M1')
                self.assertIn(('data-error', name), pairs(package(report, 'M91', 'P1')))
                self.assertEqual(pairs(package(report, 'M99', 'P1')), [])


# --------------------------------------------------------------------------- skipped files and limits

class Skipped(Temp):
    def assert_dependency_blocks(self, report):
        item = state(report, 'M2')
        self.assertFalse(item.ready)
        self.assertEqual(pairs(item), [('data-error', 'file-skipped'), ('milestone-dependency', 'M1')])
        self.assertEqual(pairs(package(report, 'M2', 'P1')), [('data-error', 'file-skipped'), ('milestone-dependency', 'M1')])
        self.assertIn('file-skipped', codes(report))
        self.assertEqual(report.status, 'FAIL')

    def project(self):
        root = self.copy('file-skipped/ok')
        self.put(root, m(2, 'next'), dependent(2, 'M1'))
        return root

    def done(self, padding=0):
        text = descend(SCENARIOS, 'unknown-decision-closure/ok/docs/milestones/M1-demo.md').read_text(encoding='utf-8')
        return text + ('\n' + 'x' * 1023) * padding + '\n'

    def test_readable_twin(self):
        root = self.project()
        report = run(root)
        self.assertEqual(codes(report), set())
        self.assertEqual(pairs(state(report, 'M2')), [('milestone-dependency', 'M1')])
        self.put(root, m(1), self.done())
        self.assertTrue(package(run(root), 'M2', 'P1').ready)

    def test_not_utf8(self):
        root = self.project()
        self.put(root, m(1), self.done().encode('utf-8') + b'\xb9\n')
        self.assert_dependency_blocks(run(root))

    def test_over_the_limit_of_one_file(self):
        root = self.project()
        self.put(root, m(1), self.done(padding=520))
        self.assert_dependency_blocks(run(root))

    def test_link(self):
        root = self.project()
        self.put(root, 'elsewhere/M1-demo.md', self.done())
        (root / 'docs' / 'milestones' / 'M1-demo.md').unlink()
        self.symlink(root / 'elsewhere' / 'M1-demo.md', root / 'docs' / 'milestones' / 'M1-demo.md')
        self.assert_dependency_blocks(run(root))

    def test_over_the_limit_of_200_files(self):
        root = self.copy('file-skipped/ok')
        self.put(root, m(1), self.done())
        for number in range(2, 200):
            self.put(root, m(number, 'filler'), dependent(number, '-'))
        self.put(root, m(200, 'last'), dependent(200, 'M1'))
        self.assertTrue(package(run(root), 'M200', 'P1').ready)   # 200 files fit
        self.put(root, m(201, 'one-more'), dependent(201, '-'))
        report = run(root)
        self.assertIn(('data-error', 'file-skipped'), pairs(package(report, 'M200', 'P1')))
        self.assertTrue(package(report, 'M201', 'P1').ready)

    def test_total_limit_of_4_mib_applies_to_status_only(self):
        self.assertEqual(ms.STATUS_TOTAL_BYTES, 4 * 1024 * 1024)
        root = self.copy('file-skipped/ok')
        self.put(root, m(1), self.done(padding=200))
        for number in range(2, 10):
            self.put(root, m(number, 'big'), dependent(number, '-') + ('\n' + 'x' * 1023) * 500)
        self.put(root, m(10, 'next'), dependent(10, 'M1'))
        # komendy: bez łącznego limitu
        self.assertTrue(package(run(root), 'M10', 'P1').ready)
        # status i strona: zamknięta zależność czytana na końcu wypada, więc zależny nie jest gotowy
        report = run(root, total_limit=ms.STATUS_TOTAL_BYTES)
        self.assertEqual([finding.path for finding in report.findings if finding.code == 'file-skipped'], [m(1)])
        self.assertIn(('data-error', 'file-skipped'), pairs(package(report, 'M10', 'P1')))
        self.assertFalse(state(report, 'M10').ready)
        self.assertTrue(package(report, 'M9', 'P1').ready)


# --------------------------------------------------------------------------- FRD

class Frd(Temp):
    def test_crlf_checkout_of_the_frd_matches_the_sha_of_git(self):
        root = self.copy('source-changed/ok')
        path = descend(root, 'docs/frd/demo.md')
        original = path.read_bytes().replace(b'\r\n', b'\n')
        path.write_bytes(original.replace(b'\n', b'\r\n'))
        self.assertEqual(codes(run(root)), set())
        path.write_bytes(original.replace(b'\n', b'\r\n') + b'W3\r\n')
        self.assertEqual(codes(run(root)), {'source-changed'})

    def test_only_the_raw_bytes_and_the_lf_variant_count(self):
        root = self.copy('source-changed/ok')
        path = descend(root, 'docs/frd/demo.md')
        original = path.read_bytes()
        crlf_sha = mc.blob_sha(original.replace(b'\n', b'\r\n'))
        self.edit(root, m(1), mc.blob_sha(original), crlf_sha)
        self.assertEqual(codes(run(root)), {'source-changed'})   # LF file, sha of CRLF
        path.write_bytes(original.replace(b'\n', b'\r\n'))
        self.assertEqual(codes(run(root)), set())                # the raw bytes

    def test_missing_frd_is_never_a_match_and_does_not_block(self):
        report = run(SCENARIOS / 'source-unverified' / 'bad')
        self.assertEqual(codes(report), {'source-unverified'})
        self.assertTrue(package(report, 'M1', 'P1').ready)

    def test_linked_directory_leading_outside_the_project(self):
        root = self.copy('source-changed/ok')
        outside = descend(self.base, 'outside')
        shutil.move(str(root / 'docs' / 'frd'), str(outside))
        self.symlink(outside, root / 'docs' / 'frd')
        report = run(root)
        self.assertEqual(codes(report), {'bad-source'})   # the sha would match: the file must not be read
        self.assertIn(('data-error', 'bad-source'), pairs(package(report, 'M1', 'P1')))


# --------------------------------------------------------------------------- K14: the example of the spec

def counted(state_name, done, total, covered, requirements):
    return {'state': state_name, 'packages': {'done': done, 'total': total}, 'requirements': {'covered': covered, 'total': requirements}}


class ProgressExample(Temp):
    LANGUAGES = (('pl', 'demo'), ('en', 'catalogue'))

    def test_the_table_of_the_spec(self):
        for language, name in self.LANGUAGES:
            with self.subTest(language=language):
                report = run(SCENARIOS / 'progress-example' / language)
                self.assertEqual([finding.as_dict() for finding in report.findings], [])
                row = mc.milestone_dict(state(report, 'M2'))
                self.assertEqual(row['path'], m(2, name))
                self.assertEqual(row['status'], 'in_progress')
                self.assertEqual(row['releases'], [{'version': '2.1.0', **counted('complete', 2, 2, 2, 2)},
                                                   {'version': '2.2.0', **counted('open', 0, 2, 0, 2)}])
                self.assertEqual(row['progress'], {'packages': {'done': 2, 'total': 4}, 'requirements': {'covered': 2, 'total': 4}})
                self.assertEqual([(entry['id'], entry['release']) for entry in row['packages']],
                                 [('P1', '2.1.0'), ('P2', '2.1.0'), ('P3', '2.2.0'), ('P4', '2.2.0')])

    def test_release_rows_and_dependent_milestone(self):
        for language, _name in self.LANGUAGES:
            with self.subTest(language=language):
                report = run(SCENARIOS / 'progress-example' / language)
                rows = [mc.release_dict(view) for view in report.releases]
                self.assertEqual([(row['version'], row['status'], row['date']) for row in rows],
                                 [('2.1.0', 'released', None if language == 'pl' else '2026-03-10'),
                                  ('2.2.0', 'planned', None if language == 'pl' else '2026-04-10')])
                self.assertEqual(rows[0]['milestones'], [{'id': 'M2', **counted('complete', 2, 2, 2, 2)}])
                self.assertEqual(rows[1]['milestones'],
                                 [{'id': 'M2', **counted('open', 0, 2, 0, 2)}, {'id': 'M3', **counted('open', 0, 1, 0, 0)}])
                # M3 depends on the whole M2: the released slice 2.1.0 does not start it
                self.assertFalse(state(report, 'M3').ready)
                self.assertEqual(pairs(state(report, 'M3')), [('milestone-dependency', 'M2')])
                self.assertEqual(pairs(package(report, 'M3', 'P1')), [('milestone-dependency', 'M2')])
                self.assertEqual([(blocker.code, blocker.path) for blocker in package(report, 'M2', 'P3').blocked_by], [('has-plan', PLAN_A)])
                self.assertEqual(pairs(package(report, 'M2', 'P4')), [('package-dependency', 'P3')])

    def test_the_second_release_progresses_and_the_status_stays(self):
        root = self.copy('progress-example/en')
        path = m(2, 'catalogue')
        received = 'done ' + 'c' * 40 + ' 2026-03-20'
        self.edit(root, path, '`c/**` | medium | | |', f'`c/**` | medium | | {received} |')
        row = mc.milestone_dict(state(run(root), 'M2'))
        self.assertEqual(row['releases'], [{'version': '2.1.0', **counted('complete', 2, 2, 2, 2)},
                                           {'version': '2.2.0', **counted('open', 1, 2, 1, 2)}])
        self.assertEqual(row['progress'], {'packages': {'done': 3, 'total': 4}, 'requirements': {'covered': 3, 'total': 4}})
        self.edit(root, path, '`d/**` | low | | |', f'`d/**` | low | | {received} |')
        report = run(root, plans=[])
        row = mc.milestone_dict(state(report, 'M2'))
        self.assertEqual(row['releases'][1], {'version': '2.2.0', **counted('complete', 2, 2, 2, 2)})
        self.assertEqual(row['status'], 'in_progress')
        self.assertEqual(pairs(state(report, 'M3')), [('milestone-dependency', 'M2')])

    def test_2_2_0_cannot_be_released_while_open(self):
        for language, name in self.LANGUAGES:
            with self.subTest(language=language):
                root = self.copy(f'progress-example/{language}')
                text = descend(root, RELEASES).read_text(encoding='utf-8')
                self.put(root, RELEASES, text.replace('Status: planned', 'Status: released'))
                report = run(root)
                self.assertEqual({finding.path for finding in report.findings if finding.code == 'released-incomplete'},
                                 {m(2, name), m(3, 'demo' if language == 'pl' else 'reports')})
                self.assertEqual(report.status, 'FAIL')

    def test_dropped_package_moves_its_requirement_to_the_earlier_slice(self):
        root = self.copy('progress-example/en')
        path = m(2, 'catalogue')
        self.edit(root, path, '`c/**` | medium | | |', '`c/**` | medium | | dropped 2026-03-20 (D1) |')
        report = run(root, plans=[])
        row = mc.milestone_dict(state(report, 'M2'))
        self.assertEqual(row['releases'], [{'version': '2.1.0', **counted('complete', 2, 2, 3, 3)},
                                           {'version': '2.2.0', **counted('open', 0, 1, 0, 1)}])
        self.assertEqual(row['progress'], {'packages': {'done': 2, 'total': 3}, 'requirements': {'covered': 3, 'total': 4}})
        self.assertIn('package-dependency-dropped', codes(report))   # P4 still depends on the dropped P3

    def test_dependent_with_an_earlier_release_gets_the_order_warning(self):
        root = self.copy('progress-example/en')
        self.edit(root, m(3, 'reports'), 'Releases: 2.2.0', 'Releases: 2.1.0')
        self.edit(root, m(3, 'reports'), '| Report | | -', '| Report | 2.1.0 | -')
        edited = run(root)
        found = [finding for finding in edited.findings if finding.code == 'release-dependency-order']
        self.assertEqual([(finding.path, finding.severity) for finding in found], [(m(3, 'reports'), 'warning')])

    def test_opinion_is_verbatim_and_has_one_line_in_the_log(self):
        for language, _name in self.LANGUAGES:
            with self.subTest(language=language):
                row = mc.milestone_dict(state(run(SCENARIOS / 'progress-example' / language), 'M2'))
                self.assertEqual(len(row['opinions']), 1)
                self.assertEqual(row['opinions'][0]['date'], '2026-03-01')
                self.assertIn('„Katalog w dwóch wydaniach.” Skutek: dwa wydania.' if language == 'pl'
                              else '"Two releases." Effect: two releases.', row['opinions'][0]['text'])
                linked = [entry for entry in row['decisions'] if '2026-03-01' in entry['source']]
                self.assertEqual([entry['id'] for entry in linked], ['D1'])

    def test_english_headers_and_sections_are_read(self):
        item = state(run(SCENARIOS / 'progress-example' / 'en'), 'M2').milestone
        self.assertEqual((item.ticket.provider, item.estimate, item.source.kind), ('github', '3 days, from a similar change', 'brief'))
        self.assertEqual(set(item.sections), {'goal', 'scope', 'out_of_scope', 'closing_criteria', 'packages', 'trace', 'gates', 'opinion',
                                              'decisions', 'run_rules', 'risks', 'result'})


# --------------------------------------------------------------------------- JSON shapes of the spec

class Shapes(unittest.TestCase):
    def test_rows_have_exactly_the_keys_of_the_spec(self):
        report = run(SCENARIOS / 'blockers' / 'pl')
        row = mc.milestone_dict(state(report, 'M3'))
        self.assertEqual(set(row), {'id', 'path', 'title', 'status', 'dependsOn', 'ready', 'blockedBy', 'progress', 'packages', 'releases',
                                    'gates', 'decisions', 'opinions', 'tracker', 'issues'})
        self.assertEqual(set(row['progress']), {'packages', 'requirements'})
        self.assertEqual(set(row['packages'][0]), {'id', 'title', 'release', 'received', 'ready', 'blockedBy'})
        self.assertEqual(set(row['gates'][0]), {'id', 'title', 'before', 'result'})
        self.assertEqual(set(row['decisions'][0]), {'id', 'when', 'question', 'choice', 'source'})
        self.assertEqual(set(row['opinions'][0]), {'date', 'text'})
        self.assertEqual(set(row['releases'][0]), {'version', 'state', 'packages', 'requirements'})
        self.assertEqual(set(row['packages'][2]['blockedBy'][0]), {'code', 'ref', 'path'})
        self.assertIsNone(row['releases'][0]['version'])
        self.assertIsNone(row['tracker'])
        warned = mc.milestone_dict(state(run(SCENARIOS / 'no-opinion' / 'bad'), 'M1'))
        self.assertEqual([set(issue) for issue in warned['issues']], [{'code', 'severity', 'line'}])

    def test_release_row_has_exactly_the_keys_of_the_spec(self):
        report = run(SCENARIOS / 'released-incomplete' / 'bad')
        row = mc.release_dict(report.releases[0])
        self.assertEqual(set(row), {'version', 'status', 'date', 'milestones', 'issues'})
        self.assertEqual(set(row['milestones'][0]), {'id', 'state', 'packages', 'requirements'})
        self.assertEqual([issue['code'] for issue in row['issues']], ['released-incomplete'])
        # spec, „`skillsync status` i strona statusu”: `issues: [{code, severity, line}]`
        self.assertEqual(set(row['issues'][0]), {'code', 'severity', 'line'})


# --------------------------------------------------------------------------- blockedBy

class BlockedBy(unittest.TestCase):
    def setUp(self):
        self.root = SCENARIOS / 'blockers' / 'pl'
        self.report = run(self.root)

    def test_direct_reasons_along_chains_of_milestones_and_packages(self):
        report = self.report
        self.assertEqual(report.status, 'PASS')
        self.assertEqual(pairs(state(report, 'M1')), [('milestone-status', 'in_progress')])
        self.assertTrue(package(report, 'M1', 'P1').ready)
        self.assertEqual(pairs(state(report, 'M2')), [('milestone-dependency', 'M1')])
        self.assertEqual(pairs(package(report, 'M2', 'P1')), [('milestone-dependency', 'M1')])
        # only the direct dependency is named, for the milestone and for a package
        self.assertEqual(pairs(state(report, 'M3')), [('milestone-dependency', 'M2')])
        self.assertEqual(pairs(package(report, 'M3', 'P1')), [('milestone-dependency', 'M2')])
        self.assertEqual(pairs(package(report, 'M3', 'P2')), [('milestone-dependency', 'M2'), ('package-dependency', 'P1')])
        self.assertEqual([blocker.code for blocker in state(report, 'M4').blocked_by], ['milestone-status'])
        self.assertEqual([blocker.code for blocker in package(report, 'M4', 'P1').blocked_by], ['milestone-status'])

    def test_all_reasons_of_one_package_at_once(self):
        view = package(self.report, 'M3', 'P3')
        self.assertEqual(sorted(blocker.code for blocker in view.blocked_by),
                         ['has-plan', 'milestone-dependency', 'open-gate', 'open-gate', 'package-dependency'])
        refs = {(blocker.code, blocker.ref) for blocker in view.blocked_by if blocker.code != 'has-plan'}
        self.assertEqual(refs, {('milestone-dependency', 'M2'), ('package-dependency', 'P2'), ('open-gate', 'B1'), ('open-gate', 'B3')})
        self.assertEqual([blocker.path for blocker in view.blocked_by if blocker.code == 'has-plan'], [PLAN_A])

    def test_own_plan_removes_only_has_plan(self):
        before = package(self.report, 'M3', 'P3').blocked_by
        after = package(run(self.root, own_plan=PLAN_A), 'M3', 'P3').blocked_by
        self.assertEqual(after, [blocker for blocker in before if blocker.code != 'has-plan'])
        other = package(run(self.root, own_plan=PLAN_B), 'M3', 'P3').blocked_by
        self.assertEqual(other, before)

    def test_dependencies_done_and_gates_answered_give_readiness(self):
        report = run(SCENARIOS / 'unknown-decision-gate' / 'ok')
        self.assertEqual(pairs(package(report, 'M1', 'P1')), [])
        self.assertTrue(package(report, 'M1', 'P1').ready)


# --------------------------------------------------------------------------- done, condition by condition

class DoneSteps(Temp):
    def test_conditions_one_after_another(self):
        root = self.copy('done-steps/pl')
        self.put(root, m(2, 'next'), dependent(2, 'M1'))
        sha = 'd' * 40
        # (fragment linii znaleziska albo None, stare, nowe)
        steps = (
            ('| W1 |', '| W1 | P1 | K1 |  |  |', '| W1 | P1 | K1 | test_a |  |'),
            ('| W2 |', '| W2 | P2 | K1 | test_b |  |', '| W2 | P2, P1 | K1 | test_b |  |'),
            ('| P3 |', '| P3 | Paczka P3 |  | — | a/** | low |  |  |', f'| P3 | Paczka P3 |  | — | a/** | low |  | done {sha} 2026-03-08 |'),
            ('| B1 |', '| B1 | Wygląd | zamknięcie |  |', '| B1 | Wygląd | zamknięcie | D2 |'),
            ('## Wynik', '## Wynik\n', '## Wynik\n\nGotowe.\n'),
            ('Status: done', 'Źródło: opis', 'Zamknięcie: D2 2026-03-09\nŹródło: opis'),
        )
        path = descend(root, m(1))
        for done_steps, (_fragment, old, new) in enumerate(steps):
            with self.subTest(fixed=done_steps):
                report = run(root)
                self.assertEqual(codes(report), {'done-incomplete'}, [finding.as_dict() for finding in report.findings])
                self.assertEqual(report.status, 'FAIL')
                expected = sorted(line_of(path, fragment) for fragment, _old, _new in steps[done_steps:])
                self.assertEqual(sorted(finding.line for finding in report.findings), expected)
                self.assertIn(('data-error', 'done-incomplete'), pairs(package(report, 'M2', 'P1')))
                self.edit(root, m(1), old, new)
        report = run(root)
        self.assertEqual([finding.as_dict() for finding in report.findings], [])
        self.assertTrue(package(report, 'M2', 'P1').ready)
        self.assertTrue(state(report, 'M2').ready)

    def test_conditions_apply_only_to_done(self):
        root = self.copy('done-steps/pl')
        self.assertIn('done-incomplete', codes(run(root)))
        self.edit(root, m(1), 'Status: done', 'Status: in_progress')
        self.assertNotIn('done-incomplete', codes(run(root)))

    def test_english_closed_milestone_and_each_broken_condition(self):
        self.assertEqual(codes(run(SCENARIOS / 'done-steps' / 'en')), set())
        changes = (
            ('| W1 | P1 | K1 | test_a | |', '| W1 | P1 | K1 | - | |'),
            ('| W1 | P1 | K1 | test_a | |', '| W1 | P2 | K1 | test_a | |'),
            ('`a/**` | low | | done abababababababababababababababababababab 2026-03-05 |', '`a/**` | low | | |'),
            ('| Final acceptance | closure | D2 |', '| Final acceptance | closure | |'),
            ('Delivered.\n', ''),
            ('Closure: D2 2026-03-09\n', ''),
        )
        for old, new in changes:
            with self.subTest(broken=(old, new)):
                root = self.copy('done-steps/en')
                self.edit(root, m(1), old, new)
                report = run(root)
                self.assertEqual([finding.code for finding in report.findings], ['done-incomplete'])
                self.assertEqual(report.status, 'FAIL')


# --------------------------------------------------------------------------- graph

class Graph(unittest.TestCase):
    def test_layers_parallel_branches_and_ready_to_start(self):
        report = run(SCENARIOS / 'graph' / 'pl')
        self.assertEqual(report.status, 'PASS')
        self.assertEqual(report.graph_status(), 'PASS')
        graph = mc.graph_dict(report.graph)
        self.assertEqual(graph['layers'], [['M1', 'M5'], ['M2', 'M3'], ['M4']])
        self.assertEqual(sorted((edge['from'], edge['to']) for edge in graph['edges']),
                         [('M1', 'M2'), ('M1', 'M3'), ('M2', 'M4'), ('M3', 'M4')])
        rows = {item.id: mc.milestone_dict(item) for item in report.milestones}
        self.assertEqual({identity: row['ready'] for identity, row in rows.items()},
                         {'M1': True, 'M2': False, 'M3': False, 'M4': False, 'M5': False})
        self.assertEqual((rows['M3']['status'], rows['M3']['dependsOn'], [part['version'] for part in rows['M3']['releases']]),
                         ('planned', ['M1'], ['1.0.0']))
        self.assertEqual(pairs(state(report, 'M4')), [('milestone-dependency', 'M2'), ('milestone-dependency', 'M3')])

    def test_cycle_behind_it_and_beside_it(self):
        report = run(SCENARIOS / 'graph' / 'cycle')
        self.assertEqual(report.graph_status(), 'FAIL')
        self.assertEqual(report.status, 'FAIL')
        self.assertEqual({finding.path for finding in report.findings if finding.code == 'cycle'}, {m(2), m(3), m(4)})
        placed = [identity for layer in report.graph.layers for identity in layer]
        self.assertEqual(placed, ['M1', 'M6'])
        for identity in ('M2', 'M3', 'M4', 'M5'):
            self.assertIn(('data-error', 'cycle'), pairs(package(report, identity, 'P1')), identity)
        self.assertTrue(state(report, 'M1').ready)
        self.assertEqual(pairs(state(report, 'M6')), [('milestone-dependency', 'M1')])


# --------------------------------------------------------------------------- releases and abandoned milestones

class AbandonedInReleases(Temp):
    """Spec, „Pojęcie wydania”: `released` wymaga kompletności KAŻDEGO należącego niepustego wycinka; `cancelled`, do którego należą
    nieporzucone paczki, daje ostrzeżenie. Spec nie wyłącza z tego milestone'ów `abandoned`."""

    def project(self, scenario, status):
        root = self.copy(f'{scenario}/bad')
        text = descend(root, m(1)).read_text(encoding='utf-8')
        text = re.sub(r'^Status: \S+$', f'Status: {status}', text, count=1, flags=re.MULTILINE)
        self.put(root, m(1), text.replace('## Wynik\n', '## Wynik\n\nPowód.\n'))
        return run(root)

    def test_released_with_an_incomplete_slice_of_an_abandoned_milestone(self):
        self.assertIn('released-incomplete', codes(self.project('released-incomplete', 'planned')))
        self.assertIn('released-incomplete', codes(self.project('released-incomplete', 'abandoned')))

    def test_cancelled_with_packages_of_an_abandoned_milestone(self):
        self.assertIn('release-cancelled', codes(self.project('release-cancelled', 'planned')))
        self.assertIn('release-cancelled', codes(self.project('release-cancelled', 'abandoned')))


if __name__ == '__main__':
    unittest.main()
