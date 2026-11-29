"""Format i parser plików milestone'ów i planu wydań (`skillsync_workflow/milestones.py`). Dane zmyślone.

Dowód zdolności do porażki (mutacje, które muszą zaczerwienić testy):
- wiersz poza tabelą pomijany po cichu -> `BrokenTables`;
- dowiązanie czytane -> `Links`;
- maskowanie po podziale na komórki albo brak maskowania -> `Masking`;
- kolejność czytania inna niż: plan wydań, niezamknięte, zamknięte, od najwyższego numeru -> `Limits`.
"""
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from skillsync_workflow import milestones as ms  # noqa: E402
from skillsync_workflow import protocol_tokens as pt  # noqa: E402
from tmp_paths import descend  # noqa: E402

SHA = 'a1' * 20
PATH = 'docs/milestones/M2-demo.md'

PL = f"""# Milestone M2: Demo katalogu

Status: in_progress
Zależy od: M1
Wydania: 2.1.0, 2.2.0
Źródło: FRD docs/frd/demo.md @ {SHA}
Zgłoszenie: jira:DEMO-1
Szacunek: 3 dni (pomiar: brak)

## Cel

Cel zmyślony.

## Zakres

- a

## Poza zakresem

- b

## Kryteria zamknięcia

- c

## Paczki

| Id | Paczka | Wydanie | Zależy od | Obszar plików | Ryzyko | Spec / plan | Odbiór |
|---|---|---|---|---|---|---|---|
| P1 | Format | 2.1.0 | — | `a/**` | low | docs/plans/x.md | done {SHA} 2026-01-02 |
| P2 | Graf \\| widok | 2.1.0 | P1 | b | high | | |
| P3 | Stare | | P1, P2 | c | low | — | porzucona 2026-01-03 (D2) |

## Śledzenie wymagań

| Wymaganie | Paczka | Kryterium | Test / dowód | Uwagi |
|---|---|---|---|---|
| W1 | P1, P2 | K1 | test_a | |
| W2 | poza zakresem (D1) | | — | później |
| W3 | | | | |

## Bramki właściciela

| Id | Bramka | Przed | Wynik |
|:--|:-:|--:|---|
| B1 | Wygląd | P2 | |
| B2 | Odbiór całości | zamknięcie | D1 |

## Opinia

- 2026-01-01: „Zróbmy to.” Skutek: start.
  dalszy ciąg
- 2026-01-04 12:00 +01:00: „Bez widoku.” Skutek: P3 porzucona.

## Dziennik decyzji

| Id | Kiedy | Pytanie | Wybór (dosłownie) | Źródło |
|---|---|---|---|---|
| D1 | 2026-01-01 10:00 +01:00 | Zakres? | „wąski” | rozmowa |
| D2 | 2026-01-03 10:00 +01:00 | P3? | „porzucamy” | okno wyboru |

## Reguły przebiegu

brak

## Ryzyka

- r

## Wynik
"""

EN = f"""# Milestone M2: Demo catalogue

Status: done
Depends on: -
Releases: v1.0
Closure: D1 2026-02-01
Source: brief
Ticket: github:demo-org/demo.repo#7

## Goal

x

## Packages

| Id | Package | Release | Depends on | File area | Risk | Spec / plan | Received |
|---|---|---|---|---|---|---|---|
| P1 | One | | | a | low | | done {SHA} 2026-01-02 |
| P2 | Two | v1.0 | P1 | b | low | | dropped 2026-01-03 (D1) |

## Requirements trace

| Requirement | Package | Criterion | Test / evidence | Notes |
|---|---|---|---|---|
| W1 | out of scope (D1) | | | |

## Owner gates

| Id | Gate | Before | Result |
|---|---|---|---|
| B1 | Final | closure | D1 |

## Opinion

### 2026-01-05
"Fine." Effect: none.

## Decision log

| Id | When | Question | Choice (verbatim) | Source |
|---|---|---|---|---|
| D1 | 2026-01-01 10:00 +01:00 | q | "c" | s |

## Result

Closed.
"""

RELEASES = """# Plan wydań

## Notatki

Status: nonsense

## Wydanie 2.1.0

Status: released
Data: 2026-03-01

Opis pierwszego.

```
## Wydanie 9.9.9
```

## Release v2.2

Status: planned
Date: 2026-04-01

## Release notes

tekst
"""


def minimal(number=1, status='planned', depends='-', extra=''):
    tables = ''.join(f'## {title}\n\n| {" | ".join(columns)} |\n|{"---|" * len(columns)}\n\n' for title, columns in (
        ('Packages', ('Id', 'Package', 'Release', 'Depends on', 'File area', 'Risk', 'Spec / plan', 'Received')),
        ('Requirements trace', ('Requirement', 'Package', 'Criterion', 'Test / evidence', 'Notes')),
        ('Owner gates', ('Id', 'Gate', 'Before', 'Result')),
        ('Decision log', ('Id', 'When', 'Question', 'Choice (verbatim)', 'Source'))))
    return f'# Milestone M{number}: t\n\nStatus: {status}\nDepends on: {depends}\nSource: brief\n{extra}\n{tables}'


def codes(item):
    return sorted({finding.code for finding in item.findings})


def parse(text, path=PATH):
    return ms.parse_milestone(text, path)


class Project(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='milestone-'))
        self.addCleanup(shutil.rmtree, self.root, True)

    def put(self, rel, content):
        path = descend(self.root, rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode('utf-8'))
        return path

    def link(self, rel, target, directory=False):
        path = descend(self.root, rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.symlink(target, path, target_is_directory=directory)
        except (OSError, NotImplementedError) as error:
            self.skipTest(f'dowiązania niedostępne ({type(error).__name__})')


class PolishFile(unittest.TestCase):
    def setUp(self):
        self.item = parse(PL)

    def test_no_findings(self):
        self.assertEqual([f.as_dict() for f in self.item.findings], [])

    def test_header(self):
        item = self.item
        self.assertEqual((item.id, item.title, item.status, item.depends_on, item.releases),
                         ('M2', 'Demo katalogu', 'in_progress', ['M1'], ['2.1.0', '2.2.0']))
        self.assertEqual((item.source.kind, item.source.path, item.source.sha), ('frd', 'docs/frd/demo.md', SHA))
        self.assertEqual((item.ticket.key, item.ticket.provider, item.ticket.params), ('jira:DEMO-1', 'jira', {'id': 'DEMO-1'}))
        self.assertIsNone(item.closure)
        self.assertEqual(item.estimate, '3 dni (pomiar: brak)')
        self.assertEqual(item.status_line, 3)
        self.assertEqual(item.depends_line, 4)

    def test_packages(self):
        one, two, three = self.item.packages
        self.assertEqual((one.id, one.release, one.depends_on, one.received.sha, one.received.date),
                         ('P1', '2.1.0', [], SHA, '2026-01-02'))
        self.assertEqual((two.title, two.depends_on, two.received, two.dropped), ('Graf | widok', ['P1'], None, None))
        self.assertEqual((three.release, three.depends_on, three.dropped.date, three.dropped.decision),
                         (None, ['P1', 'P2'], '2026-01-03', 'D2'))
        self.assertEqual(PL.split('\n')[one.line - 1][:6], '| P1 |')

    def test_requirements_gates_decisions(self):
        w1, w2, w3 = self.item.requirements
        self.assertEqual((w1.packages, w1.evidence, w1.out_of_scope), (['P1', 'P2'], 'test_a', None))
        self.assertEqual((w2.packages, w2.evidence, w2.out_of_scope), ([], '', 'D1'))
        self.assertEqual((w3.packages, w3.evidence), ([], ''))
        self.assertEqual([(g.id, g.before, g.result) for g in self.item.gates], [('B1', 'P2', None), ('B2', 'closure', 'D1')])
        self.assertEqual([d.id for d in self.item.decisions], ['D1', 'D2'])
        self.assertEqual(self.item.decisions[0].choice, '„wąski”')

    def test_opinions_and_sections(self):
        first, second = self.item.opinions
        self.assertEqual(first.date, '2026-01-01')
        self.assertIn('dalszy ciąg', first.text)
        self.assertEqual(second.date, '2026-01-04 12:00 +01:00')
        self.assertEqual(set(self.item.sections), set(pt.MILESTONE_SECTIONS))
        self.assertEqual(self.item.sections['result'].text, '')
        self.assertEqual(self.item.sections['goal'].text, 'Cel zmyślony.')

    def test_line_ends_bom_and_decomposed_letters(self):
        for text in (PL.replace('\n', '\r\n'), unicodedata.normalize('NFD', PL)):
            item = parse(text)
            self.assertEqual((item.findings, len(item.packages), item.depends_on), ([], 3, ['M1']))


class EnglishFile(unittest.TestCase):
    def test_aliases(self):
        item = parse(EN)
        self.assertEqual([f.as_dict() for f in item.findings], [])
        self.assertEqual((item.status, item.depends_on, item.releases, item.source.kind), ('done', [], ['v1.0'], 'brief'))
        self.assertEqual((item.closure.decision, item.closure.date), ('D1', '2026-02-01'))
        self.assertEqual(item.ticket.params, {'repo': 'demo-org/demo.repo', 'id': '7'})
        self.assertEqual(item.packages[1].dropped.decision, 'D1')
        self.assertEqual(item.requirements[0].out_of_scope, 'D1')
        self.assertEqual(item.gates[0].before, 'closure')
        self.assertEqual(item.sections['result'].text, 'Closed.')
        self.assertEqual([o.date for o in item.opinions], ['2026-01-05'])

    def test_minimal_template_passes(self):
        item = parse(minimal(1), 'docs/milestones/M1-a-b.md')
        self.assertEqual(item.findings, [])
        self.assertEqual((item.packages, item.requirements, item.gates, item.decisions), ([], [], [], []))

    def test_opis_is_the_polish_brief(self):
        self.assertEqual(parse(minimal().replace('Source: brief', 'Źródło: opis'), 'docs/milestones/M1-a.md').source.kind, 'brief')


class Headers(unittest.TestCase):
    path = 'docs/milestones/M1-a.md'

    def broken(self, old, new, code='bad-header'):
        item = parse(minimal().replace(old, new, 1), self.path)
        self.assertIn(code, codes(item), (old, new))
        return item

    def test_title(self):
        self.broken('# Milestone M1: t', '# Plan', 'bad-header')
        self.broken('# Milestone M1: t\n', '', 'bad-header')
        self.broken('# Milestone M1: t', '# Milestone M2: t', 'id-mismatch')

    def test_file_names(self):
        for name in ('M01-a.md', 'M1-A.md', 'M1_a.md', 'm1-a.md', 'M1.md'):
            self.assertIn('id-mismatch', codes(parse(minimal(), 'docs/milestones/' + name)), name)

    def test_required_lines(self):
        for line in ('Status: planned\n', 'Depends on: -\n', 'Source: brief\n'):
            self.broken(line, '')

    def test_header_ends_at_the_first_section_and_skips_code(self):
        text = minimal().replace('Depends on: -\n', '```\nDepends on: M9\n```\n') + '\n## Risks\n\nDepends on: M8\n'
        item = parse(text, self.path)
        self.assertEqual((item.depends_on, codes(item)), ([], ['bad-header']))

    def test_broken_values(self):
        for old, new in (('Depends on: -', 'Depends on: M1 and M2'), ('Depends on: -', 'Depends on:'), ('Depends on: -', 'Depends on: M01'),
                         ('Source: brief', 'Source: FRD docs/a.md'), ('Source: brief', 'Source: something'),
                         ('Source: brief', 'Source: brief\nReleases: two words'), ('Source: brief', 'Source: brief\nClosure: yes'),
                         ('Source: brief', 'Source: brief\nClosure: D1 2026-13-01'),
                         ('Depends on: -', 'Depends on: -\nDepends on: M3')):
            self.broken(old, new)

    def test_a_valid_part_of_a_broken_dependency_list_is_kept(self):
        item = self.broken('Depends on: -', 'Depends on: M3, X, M3')
        self.assertEqual(item.depends_on, ['M3'])

    def test_unknown_status(self):
        item = self.broken('Status: planned', 'Status: started', 'unknown-status')
        self.assertIsNone(item.status)

    def test_dashes_mean_empty(self):
        for dash in ('-', '\u2013', '\u2014'):
            item = parse(minimal(depends=dash, extra=f'Releases: {dash}\nTicket: {dash}\n'), self.path)
            self.assertEqual((item.findings, item.depends_on, item.releases, item.ticket), ([], [], [], None))


class Tickets(unittest.TestCase):
    def test_accepted(self):
        self.assertEqual(ms.parse_ticket('azure:demo-org/Demo Project/12'),
                         ('azure', {'organization': 'demo-org', 'project': 'Demo Project', 'id': '12'}))
        self.assertEqual(ms.parse_ticket('jira:AB_2-10'), ('jira', {'id': 'AB_2-10'}))

    def test_azure_names_of_the_spec_shape(self):
        # spec: `azure:<organizacja>/<projekt>/<numer>` nie ogranicza znaków; odmowę sterownika zgłasza dopiero odczyt trackera
        for project in ('Zażółć gęślą', "R&D (demo)", "Ala's", 'Проект', 'a.b'):
            self.assertEqual(ms.parse_ticket(f'azure:demo-org/{project}/5'),
                             ('azure', {'organization': 'demo-org', 'project': project, 'id': '5'}), project)
            item = parse(minimal(extra=f'Ticket: azure:demo-org/{project}/5\n'), 'docs/milestones/M1-a.md')
            self.assertEqual((item.findings, item.ticket.params['project']), ([], project))

    def test_ascii_parameters_pass_the_driver_validation(self):
        from skillsync_workflow import tracker_http
        for value in ('jira:DEMO-1', 'github:a/b.c#1', 'azure:org/Proj x/3'):
            params = ms.parse_ticket(value)[1]
            for name, part in params.items():
                for piece in (part.split('/') if name == 'repo' else [part]):
                    tracker_http._segment(piece)

    def test_refused(self):
        for value in ('DEMO-1', 'jira:demo-1', 'jira:DEMO-0', 'jira:DEMO-1/../x', 'jira:DEMO-1?x', 'github:a/b', 'github:a/b#x',
                      'github:a/b/c#1', 'github:a/..#1', 'github:a/b..c#1', 'azure:o/p', 'azure:o/../1', 'azure:o/a..b/1', 'azure:o/./1',
                      'azure:o/ p/1', 'azure:o/p /1', 'azure:o /p/1', 'azure:o//1', 'azure:/p/1', 'azure:o/p/x/1', 'azure:o/p\x07/1',
                      'azure:o/p\u202e/1', 'azure:o/p\tq/1', 'azure:o/p/0',
                      'gitlab:a/b#1', 'GitHub:a/b#1', 'https://example.invalid/1', ''):
            self.assertIsNone(ms.parse_ticket(value), value)
        item = parse(minimal(extra='Ticket: jira:nope\n'), 'docs/milestones/M1-a.md')
        self.assertEqual((codes(item), item.ticket), (['bad-ticket'], None))


class Sources(Project):
    def source(self, path):
        return ms.parse_milestone(minimal().replace('Source: brief', f'Source: FRD {path} @ {SHA}'), 'docs/milestones/M1-a.md', self.root)

    def test_missing_file_is_allowed(self):
        item = self.source('`docs/frd/none.md`')
        self.assertEqual((item.findings, item.source.path), ([], 'docs/frd/none.md'))

    def test_outside_paths(self):
        for path in ('/etc/hosts', '\\\\host\\share', 'C:\\x.md', 'C:x.md', './C:x.md', 'docs/C:/x.md', 'docs\\D:x.md', '../x.md', 'docs/../../x.md', 'docs\\..\\x.md', '~/x.md', '.'):
            item = self.source(path)
            self.assertEqual((codes(item), item.source.path), (['bad-source'], None), path)
            self.assertEqual(item.source.sha, SHA)

    def test_links(self):
        outside = Path(tempfile.mkdtemp(prefix='milestone-out-'))
        self.addCleanup(shutil.rmtree, outside, True)
        (outside / 'frd.md').write_text('x\n', encoding='utf-8')
        self.link('docs/frd', str(outside), directory=True)
        self.link('docs/one.md', str(outside / 'frd.md'))
        for path in ('docs/frd/frd.md', 'docs/one.md'):
            self.assertEqual(codes(self.source(path)), ['bad-source'], path)
            with self.assertRaises(ms.SkipFile):
                ms.read_project_file(self.root, path)

    def test_reader(self):
        self.put('docs/frd/a.md', b'a\r\nb\r\n')
        self.assertEqual(ms.read_project_file(self.root, 'docs/frd/a.md'), b'a\r\nb\r\n')
        with self.assertRaises(ms.SkipFile):
            ms.read_project_file(self.root, 'docs/frd/a.md', limit=3)
        with self.assertRaises(ms.SkipFile):
            ms.read_project_file(self.root, 'docs/frd')
        with self.assertRaises(FileNotFoundError):
            ms.read_project_file(self.root, 'docs/frd/b.md')


class Details(unittest.TestCase):
    def test_a_nul_in_a_path_is_named(self):
        self.assertEqual(ms.source_path_problem(None, 'a\x00b'), 'the path has a NUL character')
        self.assertEqual(ms.source_path_problem(None, ''), 'empty path')

    def test_the_line_of_an_unclosed_block_is_its_opening_line(self):
        # a closed block right before the unclosed one: the opening line is not the first line of the run of code lines
        text = minimal() + '```\nx\n```\n```\ny\n'
        item = parse(text, 'docs/milestones/M1-a.md')
        number = len(text.split('\n')) - 2
        self.assertEqual(text.split('\n')[number - 1], '```')
        self.assertEqual([f.line for f in item.findings if 'not closed' in f.message], [number])

    def test_impossible_times(self):
        for stamp in ('2026-01-02 24:00', '2026-01-02T10:60', '2026-01-02 10:00:60', '2026-01-02 10:00 +24:00', '2026-01-02 10:00+01:75'):
            item = parse(PL.replace(f'done {SHA} 2026-01-02', f'done {SHA} {stamp}'))
            self.assertEqual((codes(item), item.packages[0].received), (['bad-table'], None), stamp)
        for stamp in ('2026-01-02 23:59:59 +14:00', '2026-01-02T00:00Z', '2026-01-02 10:00 -0330'):
            self.assertEqual(parse(PL.replace(f'done {SHA} 2026-01-02', f'done {SHA} {stamp}')).findings, [], stamp)
        item = parse(PL.replace('- 2026-01-04 12:00 +01:00:', '- 2026-01-04 25:00:'))
        self.assertEqual([o.date for o in item.opinions], ['2026-01-01', '2026-01-04'])


class BrokenTables(unittest.TestCase):
    """Nic, co mogłoby być zgubionym wierszem, nie znika bez błędu (K19)."""

    def assert_bad(self, old, new, line_of=None, code='bad-table'):
        self.assertIn(old, PL)
        text = PL.replace(old, new, 1)
        item = parse(text)
        found = [f for f in item.findings if f.code == code]
        self.assertTrue(found, (new, item.findings))
        if line_of:
            number = next(i for i, line in enumerate(text.split('\n'), 1) if line_of in line)
            self.assertIn(number, [f.line for f in found], (new, found))
        return item

    GATE = '| B1 | Wygląd | P2 | |'

    def test_rows(self):
        self.assert_bad(self.GATE, '| B1 | Wygląd | P2 |', 'B1 | Wygląd')
        self.assert_bad(self.GATE, 'B1 | Wygląd | P2 | |', 'B1 | Wygląd')
        self.assert_bad(self.GATE, 'B1 Wygląd przed P2', 'B1 Wygląd')
        self.assert_bad(self.GATE, '\n' + self.GATE, 'B2 | Odbiór')
        self.assert_bad(self.GATE, self.GATE + '\n\n```\nx\n```', 'B2 | Odbiór')
        self.assert_bad(self.GATE, '| X1 | Wygląd | P2 | |', 'X1')
        self.assert_bad(self.GATE, '| B1 | Wygląd | | |', 'B1 | Wygląd')
        self.assert_bad(self.GATE, '| B1 | Wygląd | P2, P3 | |', 'B1 | Wygląd')
        item = self.assert_bad(self.GATE, '| B1 | Wygląd | P2 | tak |', 'B1 | Wygląd')
        self.assertIsNone(item.gates[0].result)

    def test_package_values(self):
        row = '| P2 | Graf \\| widok | 2.1.0 | P1 | b | high | | |'
        for new in (row.replace('| P1 |', '| M1 |'), row.replace('| P1 |', '| P1; P3 |'), row.replace('2.1.0', '2.1.0, 2.2.0'),
                    row.replace('high | | |', 'high | | done 2026-01-01 |'), row.replace('high | | |', f'high | | done {SHA} 2026-02-30 |'),
                    row.replace('high | | |', 'high | | porzucona 2026-01-01 |')):
            item = self.assert_bad(row, new, 'Graf')
            self.assertIsNone(item.packages[1].received)

    def test_requirement_values(self):
        self.assert_bad('| W3 | | | | |', '| W3 | P1 i P2 | | | |', 'W3')
        self.assert_bad('| W3 | | | | |', '| | P1 | | x | |')

    def test_headers_and_sections(self):
        header = '| Id | Bramka | Przed | Wynik |'
        self.assert_bad(header, '| Id | Bramka | Kiedy | Wynik |', 'Kiedy | Wynik')
        self.assert_bad(header, '| Id | Bramka | Przed | Przed |')
        self.assert_bad('|:--|:-:|--:|---|\n', '')
        self.assert_bad('## Bramki właściciela', '## Bramki wlasciciela')
        self.assert_bad('## Opinia', '## Bramki właściciela')

    def test_section_without_a_table(self):
        text = minimal().replace('## Owner gates\n\n| Id | Gate | Before | Result |\n|---|---|---|---|\n', '## Owner gates\n\nnone\n')
        self.assertEqual(codes(parse(text, 'docs/milestones/M1-a.md')), ['bad-table'])

    def test_unclosed_code_block(self):
        item = self.assert_bad('## Bramki właściciela', '```\n## Bramki właściciela')
        self.assertEqual(item.gates, [])

    def test_duplicates(self):
        for old, new in (('| B2 |', '| B1 |'), ('| D2 | 2026', '| D1 | 2026'), ('| P3 | Stare', '| P1 | Stare'), ('| W3 |', '| W1 |')):
            self.assert_bad(old, new, code='duplicate-entry')

    def test_pipe_in_inline_code_of_a_note_is_no_row(self):
        item = parse(PL.replace(self.GATE + '\n| B2 | Odbiór całości | zamknięcie | D1 |\n',
                                self.GATE + '\n| B2 | Odbiór całości | zamknięcie | D1 |\n\nUwaga: `a|b`.\n'))
        self.assertEqual(item.findings, [])


class HostileInput(unittest.TestCase):
    def test_long_runs_of_spaces_are_read_in_linear_time(self):
        run = ' ' * 200_000
        text = minimal().replace('# Milestone M1: t', f'# Milestone M1: t{run}x').replace(
            'Source: brief', f'Source: FRD{run}x{run}y') + f'\n##{run}x{run}y\n\n- 2026-01-01{run}x\n'
        start = time.monotonic()
        item = parse(text, 'docs/milestones/M1-a.md')
        parse_plan = ms.parse_releases(f'## Release{run}1.0{run}x\n')
        elapsed = time.monotonic() - start
        sys.stderr.write(f'\n[milestone timing] long runs of spaces {elapsed:.3f} s ({platform.system()})\n')
        if platform.system() == 'Linux':   # the spec measures the thresholds on Linux; elsewhere the time is only written down
            self.assertLess(elapsed, 5.0)
        self.assertEqual(codes(item), ['bad-header'])
        self.assertEqual(len(parse_plan.releases), 1)

    def test_a_huge_number_does_not_raise(self):
        number = '9' * 6000
        item = parse(minimal().replace('Depends on: -', f'Depends on: M{number}'), f'docs/milestones/M{number}-a.md')
        self.assertEqual((item.number, item.depends_on), (None, []))


def with_rows(text, title, rows):
    """`text` with `rows` (lines) put right after the header and the separator of the table of the section `## <title>`."""
    start = text.index(f'## {title}\n\n') + len(f'## {title}\n\n')
    after = text.index('\n', text.index('\n', start) + 1) + 1
    return text[:after] + ''.join(rows) + text[after:]


class ListAndTableLimits(unittest.TestCase):
    """Spec, „Limity list i tabel”: 50 items per list (before the repetitions are removed, broken ones too), 200 rows of `Packages` and
    `Owner gates`; the excess is one `bad-header` (header line) or `bad-table` (cell, rows) and is not read."""

    def findings(self, item, code):
        return [finding for finding in item.findings if finding.code == code]

    def test_depends_on(self):
        for count, codes_seen in ((50, []), (51, ['bad-header'])):
            with self.subTest(count=count):
                item = parse(minimal(depends=', '.join(f'M{k}' for k in range(2, 2 + count))), 'docs/milestones/M1-a.md')
                self.assertEqual(codes(item), codes_seen)
                self.assertEqual(item.depends_on, [f'M{k}' for k in range(2, 52)])
                if codes_seen:
                    self.assertEqual([finding.line for finding in item.findings], [item.depends_line])

    def test_counted_before_removing_repetitions_and_with_broken_items(self):
        item = parse(minimal(depends=', '.join(['M2'] * 51)), 'docs/milestones/M1-a.md')
        self.assertEqual((codes(item), item.depends_on), (['bad-header'], ['M2']))
        item = parse(minimal(depends=', '.join(['x'] * 49 + ['M2', 'M3'])), 'docs/milestones/M1-a.md')
        overflow = [finding for finding in self.findings(item, 'bad-header') if 'more than' in finding.message]
        self.assertEqual(len(overflow), 1)
        self.assertEqual(item.depends_on, ['M2'])   # the 51st item (M3) is not read
        item = parse(minimal(depends=', '.join(['M2'] * 50)), 'docs/milestones/M1-a.md')
        self.assertEqual((codes(item), item.depends_on), ([], ['M2']))

    def test_releases(self):
        for count, codes_seen in ((50, []), (51, ['bad-header'])):
            with self.subTest(count=count):
                versions = ', '.join(f'1.{k}' for k in range(count))
                item = parse(minimal(extra=f'Releases: {versions}\n'), 'docs/milestones/M1-a.md')
                self.assertEqual(codes(item), codes_seen)
                self.assertEqual(len(item.releases), 50)

    def test_package_dependency_cell(self):
        for count, codes_seen in ((50, []), (51, ['bad-table'])):
            with self.subTest(count=count):
                cell = ', '.join(f'P{k}' for k in range(2, 2 + count))
                item = parse(with_rows(minimal(), 'Packages', [f'| P1 | a | | {cell} | f | low | | |\n']), 'docs/milestones/M1-a.md')
                self.assertEqual(codes(item), codes_seen)
                self.assertEqual(len(item.packages[0].depends_on), 50)
                self.assertEqual([finding.line for finding in item.findings], [item.packages[0].line] * len(codes_seen))

    def test_trace_package_cell(self):
        for count, codes_seen in ((50, []), (51, ['bad-table'])):
            with self.subTest(count=count):
                cell = ', '.join(f'P{k}' for k in range(1, 1 + count))
                item = parse(with_rows(minimal(), 'Requirements trace', [f'| W1 | {cell} | K | t | |\n']), 'docs/milestones/M1-a.md')
                self.assertEqual(codes(item), codes_seen)
                self.assertEqual(len(item.requirements[0].packages), 50)

    def test_packages_and_gates_tables(self):
        cases = (('Packages', lambda k: f'| P{k} | a | | | f | low | | |\n', 'packages'),
                 ('Owner gates', lambda k: f'| B{k} | g | closure | |\n', 'gates'))
        for title, row, attribute in cases:
            for count, codes_seen in ((200, []), (201, ['bad-table'])):
                with self.subTest(table=title, count=count):
                    item = parse(with_rows(minimal(), title, [row(k) for k in range(1, count + 1)]), 'docs/milestones/M1-a.md')
                    self.assertEqual(codes(item), codes_seen)
                    self.assertEqual(len(getattr(item, attribute)), 200)
                    if codes_seen:
                        self.assertEqual(len(item.findings), 1)

    def test_broken_and_blank_rows_count(self):
        rows = [f'| P{k} | a | | | f | low | | |\n' for k in range(1, 199)] + ['| broken |\n', '| | | | | | | | |\n', '| P300 | a | | | f | low | | |\n']
        item = parse(with_rows(minimal(), 'Packages', rows), 'docs/milestones/M1-a.md')
        limit = [finding for finding in item.findings if 'more than 200 rows' in finding.message]
        self.assertEqual(len(limit), 1)
        self.assertEqual(limit[0].line, item.packages[-1].line + 3)   # the 201st line of the table
        self.assertNotIn('P300', [package.id for package in item.packages])

    def test_trace_and_log_have_no_row_limit(self):
        text = with_rows(minimal(), 'Requirements trace', [f'| W{k} | | K | t | |\n' for k in range(1, 400)])
        text = with_rows(text, 'Decision log', [f'| D{k} | 2026-01-01 | q | c | s |\n' for k in range(1, 400)])
        item = parse(text, 'docs/milestones/M1-a.md')
        self.assertEqual((codes(item), len(item.requirements), len(item.decisions)), ([], 399, 399))

    def test_the_rest_of_a_long_list_is_not_split(self):
        cell = 'P1,' * 200_000
        start = time.monotonic()
        item = parse(with_rows(minimal(), 'Packages', [f'| P2 | a | | {cell} | f | low | | |\n']), 'docs/milestones/M1-a.md')
        elapsed = time.monotonic() - start
        sys.stderr.write(f'\n[milestone timing] list of 200 000 items {elapsed:.3f} s ({platform.system()})\n')
        if platform.system() == 'Linux':
            self.assertLess(elapsed, 5.0)
        self.assertEqual(item.packages[0].depends_on, ['P1'])
        self.assertEqual(codes(item), ['bad-table'])

    def test_bare_is_public(self):
        self.assertEqual(ms.bare(' `**M2/P3**` '), 'M2/P3')


class ReleaseSections(unittest.TestCase):
    def test_end_of_each_section(self):
        plan = ms.parse_releases('# R\n\n## Release 1.0\n\nStatus: planned\n\n## Notes\n\ntext\n\n## Release 2.0\n\nStatus: planned\n')
        self.assertEqual([(release.line, release.end) for release in plan.releases], [(3, 6), (11, 13)])


class Masking(unittest.TestCase):
    def test_secrets_never_reach_the_data(self):
        pair = 'pass' + 'word=' + 'Zmyslone123'
        value = 'env-' + 'secret-value-123'
        text = PL.replace('„Zróbmy to.”', f'„{pair} {value}”').replace('| P1 | Format |', f'| P1 | {value} |')
        with unittest.mock.patch.dict(os.environ, {'DEMO_TOKEN': value}):
            item = parse(text.replace('Demo katalogu', f'Demo {pair}'))
        shown = repr(item)
        self.assertNotIn('Zmyslone123', shown)
        self.assertNotIn(value, shown)
        self.assertIn('[REDACTED]', item.packages[0].title)

    def test_a_secret_written_decomposed_or_split_by_nul_is_masked(self):
        value = 'zażółć-' + 'sekret-123'
        pair = 'pass\x00' + 'word=' + 'Zmyslone123'
        decomposed = unicodedata.normalize('NFD', value)
        self.assertNotEqual(decomposed, value)
        for known, written in ((value, decomposed), (decomposed, decomposed), (value, value)):
            with unittest.mock.patch.dict(os.environ, {'DEMO_TOKEN': known}):
                item = parse(PL.replace('| P1 | Format |', f'| P1 | {written} |').replace('Demo katalogu', pair))
            self.assertEqual(item.packages[0].title, '[REDACTED]')
            self.assertNotIn('Zmyslone123', repr(item))

    def test_masking_that_takes_the_next_header_line_is_reported(self):
        text = minimal(extra='Estimate: token:\nReleases: 1.0\n')
        item = parse(text, 'docs/milestones/M1-a.md')
        self.assertEqual((codes(item), item.releases), (['bad-table'], []))
        plan = ms.parse_releases('## Release 1.0\nowner token:\nStatus: planned\n')
        self.assertIn('the structure', ' '.join(f.message for f in plan.findings))

    def test_a_secret_that_spans_lines_is_reported(self):
        secret = 'first-part\nsecond-part'
        with unittest.mock.patch.dict(os.environ, {'DEMO_TOKEN': secret}):
            item = parse(minimal() + f'\n## Risks\n\n{secret}\n', 'docs/milestones/M1-a.md')
        self.assertEqual(codes(item), ['bad-table'])

    def test_masking_inside_a_value_is_no_damage(self):
        item = parse(minimal(extra='Estimate: token: abc\n'), 'docs/milestones/M1-a.md')
        self.assertEqual((item.findings, item.estimate), ([], 'token: [REDACTED]'))

    def test_masking_that_eats_a_structural_line_is_reported(self):
        item = parse(minimal() + '\n## Risks\n\ntoken:\n## Result\n', 'docs/milestones/M1-a.md')
        self.assertIn('bad-table', codes(item))


class ReleasePlanFile(unittest.TestCase):
    def test_both_languages_and_order(self):
        plan = ms.parse_releases(RELEASES)
        self.assertEqual(plan.findings, [])
        self.assertEqual([(r.version, r.status, r.date) for r in plan.releases],
                         [('2.1.0', 'released', '2026-03-01'), ('v2.2', 'planned', '2026-04-01')])
        self.assertIn('Opis pierwszego.', plan.releases[0].description)
        self.assertEqual(RELEASES.split('\n')[plan.releases[1].line - 1], '## Release v2.2')

    def test_errors(self):
        for text, code in (('## Release 1.0\n', 'bad-release-entry'), ('## Release 1.0\nStatus: done\n', 'bad-release-entry'),
                           ('## Release 1.0\nStatus: planned\nStatus: released\n', 'bad-release-entry'),
                           ('## Release 1.0 (soon)\nStatus: planned\n', 'bad-release-entry'),
                           ('## Release 1.0\nStatus: planned\n## Wydanie 1.0\nStatus: planned\n', 'duplicate-release'),
                           ('## Release 1.0\nStatus: planned\n```\n## Release 2.0\n', 'bad-release-entry')):
            plan = ms.parse_releases(text)
            self.assertEqual({f.code for f in plan.findings}, {code}, text)


class Projects(Project):
    def test_empty_and_disabled(self):
        for step in (None, ('docs/milestones/README.md', 'x'), ('docs/releases.md', '# Wydania\n\n## Release notes\n'),
                     ('docs/milestones/notes.md', 'x')):
            if step:
                self.put(*step)
            project = ms.parse_project(self.root)
            self.assertEqual((project.enabled, project.milestones, project.findings), (False, [], []), step)

    def test_enabled_by_a_milestone_or_a_release(self):
        self.put('docs/releases.md', RELEASES)
        self.assertTrue(ms.parse_project(self.root).enabled)
        (self.root / 'docs' / 'releases.md').unlink()
        self.put('docs/milestones/M1-a.md', minimal(1))
        project = ms.parse_project(self.root)
        self.assertTrue(project.enabled)
        self.assertFalse(project.release_plan.exists)

    def test_whole_project(self):
        self.put('docs/releases.md', RELEASES)
        self.put('docs/milestones/M10-b.md', minimal(10))
        self.put('docs/milestones/M2-demo.md', PL)
        self.put('docs/milestones/M2-other.md', minimal(2, status='x'))
        project = ms.parse_project(self.root)
        self.assertEqual([(m.id, m.path.rsplit('/', 1)[1]) for m in project.milestones],
                         [('M2', 'M2-demo.md'), ('M2', 'M2-other.md'), ('M10', 'M10-b.md')])
        self.assertEqual([(f.code, f.path) for f in project.findings], [('unknown-status', 'docs/milestones/M2-other.md')])
        self.assertEqual(len(project.release_plan.releases), 2)

    def test_not_utf8_and_utf16(self):
        self.put('docs/milestones/M1-a.md', b'\xff\x00zle')
        self.put('docs/milestones/M2-a.md', minimal(2).encode('utf-16'))
        self.put('docs/milestones/M3-a.md', b'\xef\xbb\xbf' + minimal(3).encode('utf-8'))
        self.put('docs/releases.md', b'## Release 1.0\n\xc3\x28\n')
        project = ms.parse_project(self.root)
        self.assertEqual([(m.id, m.parsed) for m in project.milestones], [('M1', False), ('M2', False), ('M3', True)])
        self.assertEqual(project.milestones[2].findings, [])
        self.assertEqual(sorted(f.path for f in project.findings if f.code == 'file-skipped'),
                         ['docs/milestones/M1-a.md', 'docs/milestones/M2-a.md', 'docs/releases.md'])
        self.assertTrue(project.release_plan.exists)
        self.assertFalse(project.release_plan.parsed)

    def test_directory_with_a_milestone_name(self):
        descend(self.root, 'docs/milestones/M1-a.md').mkdir(parents=True)
        project = ms.parse_project(self.root)
        self.assertEqual([f.code for f in project.findings], ['file-skipped'])


class Links(Project):
    def setUp(self):
        super().setUp()
        self.outside = Path(tempfile.mkdtemp(prefix='milestone-out-'))
        self.addCleanup(shutil.rmtree, self.outside, True)
        (self.outside / 'M1-a.md').write_text(minimal(1).replace(': t\n', ': poza projektem\n'), encoding='utf-8')
        (self.outside / 'releases.md').write_text(RELEASES, encoding='utf-8')

    def test_linked_files(self):
        self.link('docs/milestones/M1-a.md', str(self.outside / 'M1-a.md'))
        self.link('docs/releases.md', str(self.outside / 'releases.md'))
        project = ms.parse_project(self.root)
        self.assertEqual([(m.parsed, m.title) for m in project.milestones], [(False, '')])
        self.assertEqual(project.release_plan.releases, [])
        self.assertEqual([f.code for f in project.findings], ['file-skipped', 'file-skipped'])
        self.assertTrue(project.enabled)

    def test_linked_directories(self):
        for rel in ('docs/milestones', 'docs'):
            self.link(rel, str(self.outside), directory=True)
            if rel == 'docs':
                (self.outside / 'milestones').mkdir()
                shutil.copy(self.outside / 'M1-a.md', self.outside / 'milestones' / 'M1-a.md')
            project = ms.parse_project(self.root)
            self.assertEqual(project.milestones, [], rel)
            self.assertIn(('file-skipped', 'docs/milestones'), [(f.code, f.path) for f in project.findings])
            self.assertNotIn('poza projektem', repr(project))
            self.assertEqual(project.release_plan.releases, [])
            shutil.rmtree(self.root / 'docs', ignore_errors=True)
            if os.path.islink(self.root / 'docs'):
                os.unlink(self.root / 'docs')


class SpecialFiles(Project):
    @unittest.skipUnless(hasattr(os, 'mkfifo'), 'mkfifo unavailable (a FIFO needs POSIX)')
    def test_a_pipe_does_not_hang_the_reading(self):
        self.put('docs/milestones/M2-a.md', minimal(2))
        os.mkfifo(descend(self.root, 'docs/milestones/M1-a.md'))
        os.mkfifo(descend(self.root, 'docs/releases.md'))
        # in its own process: a reader that opens the pipe would wait for a writer for ever
        script = ('import sys; sys.path.insert(0, sys.argv[1]); from skillsync_workflow import milestones as ms; '
                  'p = ms.parse_project(sys.argv[2]); print([(m.number, m.parsed) for m in p.milestones], [f.code for f in p.findings])')
        done = subprocess.run([sys.executable, '-c', script, str(ROOT), str(self.root)], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.strip(), "[(1, False), (2, True)] ['file-skipped', 'file-skipped']")

    @unittest.skipUnless(os.name == 'nt', 'junctions exist only on Windows')
    def test_a_junction_is_not_followed(self):
        outside = Path(tempfile.mkdtemp(prefix='milestone-out-'))
        self.addCleanup(shutil.rmtree, outside, True)
        (outside / 'M1-a.md').write_text(minimal(1), encoding='utf-8')
        (self.root / 'docs').mkdir()
        junction = self.root / 'docs' / 'milestones'
        done = subprocess.run(['cmd', '/c', 'mklink', '/J', str(junction), str(outside)], capture_output=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.addCleanup(os.rmdir, junction)   # removes the junction itself, before the directories are cleaned
        project = ms.parse_project(self.root)
        self.assertEqual((project.milestones, [(f.code, f.path) for f in project.findings]),
                         ([], [('file-skipped', 'docs/milestones')]))
        self.assertIsNotNone(ms.source_path_problem(self.root, 'docs/milestones/M1-a.md'))

    def test_a_linked_directory_is_not_listed(self):
        outside = Path(tempfile.mkdtemp(prefix='milestone-out-'))
        self.addCleanup(shutil.rmtree, outside, True)
        self.link('docs/milestones', str(outside), directory=True)
        with unittest.mock.patch.object(ms.os, 'listdir', side_effect=AssertionError('listed behind a link')):
            project = ms.parse_project(self.root)
        self.assertEqual((project.enabled, [(f.code, f.path) for f in project.findings]),
                         (True, [('file-skipped', 'docs/milestones')]))

    def test_a_linked_docs_directory_without_milestones_says_nothing(self):
        outside = Path(tempfile.mkdtemp(prefix='milestone-out-'))
        self.addCleanup(shutil.rmtree, outside, True)
        self.link('docs', str(outside), directory=True)
        project = ms.parse_project(self.root)
        self.assertEqual((project.enabled, project.findings), (False, []))

    def test_names_with_control_characters_are_skipped_and_escaped(self):
        names = ('M1-a\nb.md', 'M2-\x1b[31m.md', 'M3-a\u202e.md')
        for name in names:
            try:
                path = self.root / 'docs' / 'milestones'
                path.mkdir(parents=True, exist_ok=True)
                with open(os.path.join(path, name), 'w', encoding='utf-8') as handle:
                    handle.write(minimal(1))
            except (OSError, ValueError) as error:
                self.skipTest(f'the system refuses such names ({type(error).__name__})')
        project = ms.parse_project(self.root)
        self.assertEqual([(m.number, m.parsed) for m in project.milestones], [(1, False), (2, False), (3, False)])
        self.assertEqual([f.code for f in project.findings], ['file-skipped'] * 3)
        for finding in project.findings:
            self.assertTrue(finding.path.isprintable(), repr(finding.path))
        self.assertIn('docs/milestones/M1-a\\nb.md', [f.path for f in project.findings])


class Limits(Project):
    def fill(self):
        for number, status in ((1, 'done'), (2, 'planned'), (3, 'abandoned'), (4, 'draft'), (5, 'done'), (6, 'broken')):
            self.put(f'docs/milestones/M{number}-a.md', minimal(number, status=status))
        self.put('docs/releases.md', RELEASES)

    def read(self, **kwargs):
        project = ms.parse_project(self.root, **kwargs)
        return project, [m.number for m in project.milestones if m.parsed]

    def size(self, *numbers):
        return sum(descend(self.root, f'docs/milestones/M{n}-a.md').stat().st_size for n in numbers)

    def test_count_limit_follows_the_reading_order(self):
        self.fill()
        for count, expected in ((1, [6]), (3, [2, 4, 6]), (4, [2, 4, 5, 6]), (6, [1, 2, 3, 4, 5, 6])):
            self.assertEqual(self.read(max_files=count)[1], expected, count)
        project = self.read(max_files=3)[0]
        self.assertEqual(len(project.milestones), 6)
        self.assertEqual([f.code for f in project.findings if f.path.endswith('M5-a.md')], ['file-skipped'])

    def test_the_number_of_examined_files_is_bounded(self):
        for number in range(1, 26):
            self.put(f'docs/milestones/M{number}-a.md', minimal(number))
        with unittest.mock.patch.object(ms, '_order_status', wraps=ms._order_status) as heads:
            project, read = self.read(max_files=2)
        self.assertEqual(heads.call_count, 10)
        self.assertEqual(read, [24, 25])
        self.assertEqual((len(project.milestones), [f.code for f in project.findings]), (25, ['file-skipped'] * 23))

    def test_total_limit_reads_releases_then_open_then_closed(self):
        self.fill()
        releases = (self.root / 'docs' / 'releases.md').stat().st_size
        project, read = self.read(total_limit=releases + self.size(6, 4, 2, 5))
        self.assertEqual(read, [2, 4, 5, 6])
        self.assertEqual(len(project.release_plan.releases), 2)
        self.assertEqual(sorted(f.path for f in project.findings if f.code == 'file-skipped'),
                         ['docs/milestones/M1-a.md', 'docs/milestones/M3-a.md'])
        project, read = self.read(total_limit=releases - 1)
        self.assertEqual((read, project.release_plan.parsed), ([], False))
        self.assertEqual(len([f for f in project.findings if f.code == 'file-skipped']), 7)
        self.assertEqual(self.read()[1], [1, 2, 3, 4, 5, 6])

    def test_file_size(self):
        self.put('docs/milestones/M1-a.md', minimal(1) + 'x' * 600)
        self.put('docs/milestones/M2-a.md', minimal(2))
        self.assertEqual(self.read(max_file_bytes=(self.root / 'docs/milestones/M2-a.md').stat().st_size)[1], [2])
        self.put('docs/milestones/M1-a.md', minimal(1) + 'x' * ms.MAX_FILE_BYTES)
        self.assertEqual(self.read()[1], [2])

    def test_defaults(self):
        self.assertEqual((ms.MAX_FILES, ms.MAX_FILE_BYTES, ms.STATUS_TOTAL_BYTES), (200, 512 * 1024, 4 * 1024 * 1024))


class Tokens(unittest.TestCase):
    def test_pairs_of_the_spec(self):
        for key, pair in (('depends', ('Zależy od:', 'Depends on:')), ('col_received', ('Odbiór', 'Received')),
                          ('closing', ('zamknięcie', 'closure')), ('section_trace', ('Śledzenie wymagań', 'Requirements trace')),
                          ('date', ('Data:', 'Date:'))):
            self.assertEqual(pt.milestone_names(key), pair)
        self.assertEqual(pt.milestone_bare('depends'), ('Zależy od', 'Depends on'))
        self.assertEqual(len(pt.MILESTONE_SECTIONS), 12)


if __name__ == '__main__':
    unittest.main()
