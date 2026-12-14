"""`doctor`: entry statuses of journals (CORE-2500-KNOWPRUNE, P4: K8, K9 for `knowledge.journal`).

Contract (spec `docs/specs/2026-12-03-core-2500-knowprune.md`, "Kontrakty", "Dziennik" and "`doctor`"):
- only domain records with `journal: true` in the index are read;
- four entry formats: (1) a `## <id>` / `### <id>` heading with a `Status:` line below, (2) an `<a id="<id>"></a>` anchor with a `Status:`
  line below, (3) a table row of a column whose name starts with `Status` (identifier in the first column, an anchor before it skipped),
  (4) a `- <id> — … — <value>` list line, the value being the last part after ` — ` that is not just a link;
- the status is the first word without emphasis and strikethrough, any letter case; one closed list in Polish or English:
  `active | superseded:<id> | closed | withdrawn | open`; final: superseded, closed, withdrawn;
- warnings: a status outside the list, a final status still in a routed record, `superseded:` without an identifier or with one that is
  not in the file; one warning per kind and knowledge directory with the count and at most 5 items; the full list in
  `knowledge.journal` (always present); `status` and the exit code do not change.
Documented in `docs/cli.md`: items are shown as `file:line`, code blocks, HTML comments and the frontmatter hold no entries, an
unreadable or non-UTF-8 file is not judged by this check.

In the journals below `»` marks the line whose number the report must give; it is removed before the file is written. Every file is
written with `write_bytes`. Identifiers have a digit, so the tests do not depend on how an identifier without one is read."""
import re
import sys
import unicodedata
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from tests import tmp_paths  # noqa: E402
from tests.test_skillsync_doctor_knowledge import DOMAIN, LESSONS, KnowledgeDoctorCase  # noqa: E402
from skillsync_workflow import knowledge_budget, knowledge_checks  # noqa: E402

UNKNOWN = 'with a status outside the list'
FINAL = 'with a final status still in a routed record'
SUCCESSOR = 'without an identifier or with one that is not in the file'
KINDS = (UNKNOWN, FINAL, SUCCESSOR)

U, F, M = 'unknown_status', 'final_status', 'missing_successor'
HEAD = '---\ntags: [x]\n---\n'

# status value -> problems. `{ok}` is an identifier of an entry of the same file, `Z999` is nowhere else.
POLISH = (
    ('aktywne', ()), ('otwarte', ()),
    ('zamknięte', (F,)), ('wycofane', (F,)), ('zastąpione:{ok}', (F,)),
    ('zastąpione:Z999', (F, M)), ('zastąpione:', (F, M)), ('zastąpione', (F, M)),
    ('gotowe', (U,)),
)
ENGLISH = (
    ('active', ()), ('open', ()),
    ('closed', (F,)), ('withdrawn', (F,)), ('superseded:{ok}', (F,)),
    ('superseded:Z999', (F, M)), ('superseded:', (F, M)), ('superseded', (F, M)),
    ('done', (U,)),
)
PRESENT = 'Q900'


def build(text):
    """`(content, marked line numbers)` of a journal body written with `»` before the lines to be reported."""
    lines = (HEAD + text).split('\n')
    marked = [number for number, line in enumerate(lines, 1) if '»' in line]
    return '\n'.join(lines).replace('»', ''), marked


class JournalCase(KnowledgeDoctorCase):
    def journals(self, **files):
        """Domain records marked `journal: true`: name (without `.md`) -> body after the frontmatter."""
        self.domain(*[(f'{name}.md', build(text)[0], {'journal': True}) for name, text in files.items()])

    @staticmethod
    def problems(report, name=None):
        """`(line, problem)` of `knowledge.journal`, sorted; of one file when `name` is given."""
        return sorted((item['line'], item['problem']) for item in report['knowledge']['journal']
                      if name is None or item['path'] == f'docs/domain/{name}.md')

    def assert_journal(self, text, *problems):
        """`problems`: one tuple per marked line of `text`, in order."""
        content, marked = build(text)
        self.assertEqual(len(marked), len(problems), text)
        self.domain(('j.md', content, {'journal': True}))
        report = self.doctor()
        expected = sorted((line, problem) for line, found in zip(marked, problems) for problem in found)
        self.assertEqual(self.problems(report), expected, content)
        self.assertEqual({item['path'] for item in report['knowledge']['journal']} - {'docs/domain/j.md'}, set())
        return report


class FormatTests(JournalCase):
    """Every status in every format and language. The entry `Q900` is the successor that exists."""

    def run_matrix(self, prologue, entry):
        for language, statuses in (('pl', POLISH), ('en', ENGLISH)):
            with self.subTest(language=language):
                text = prologue + ''.join(entry(number, value.format(ok=PRESENT)) for number, (value, _) in enumerate(statuses, 1))
                self.assert_journal(text, *[found for _, found in statuses])

    def test_heading_with_a_status_line(self):
        for level in ('##', '###'):
            with self.subTest(level=level):
                self.run_matrix(f'# Journal\n\n{level} {PRESENT} base\n\nStatus: active\n\n',
                                lambda n, value: f'{level} Q{n} — title\n\nSome prose first.\n»Status: {value}\n\n')

    def test_anchor_with_a_status_line(self):
        # the anchor id needs no digit: it is named by the format itself
        self.run_matrix(f'<a id="{PRESENT}"></a>\nStatus: active\n\n',
                        lambda n, value: f'<a id="entry-{n}"></a>\nSome prose.\n»Status: {value}\n\n')

    def test_table_row(self):
        for header in ('Status', 'Status (2026)', '**status** wpisu'):
            with self.subTest(header=header):
                self.run_matrix(f'| ID | Opis | {header} | Data |\n|----|------|:------:|------|\n| {PRESENT} | base | active | x |\n',
                                lambda n, value: f'»| Q{n} | text | {value} | 2026-01-01 |\n')

    def test_list_line(self):
        self.run_matrix(f'- {PRESENT} — base — active\n', lambda n, value: f'»- Q{n} — description — {value}\n')

    def test_all_formats_in_one_file_and_an_identifier_of_another_format_is_present(self):
        self.assert_journal(
            '## D-1 first\n»Status: superseded:D-4\n\n'
            '<a id="d-2"></a>\n»Status: superseded:D-1\n\n'
            '| ID | Status |\n|---|---|\n»| <a id="x-3"></a> D-3 | superseded:d-2 |\n\n'
            '»- D-4 — something — superseded:D-3\n',
            (F,), (F,), (F,), (F,))

    def test_table_without_outer_pipes_and_with_an_anchor_before_the_identifier(self):
        self.assert_journal('ID | Status\n---|---\n»T1 | bogus\n»<a id="t2"></a>T2 | closed\nT3 | open\n', (U,), (F,))


D = 'duplicate_id'
DUPLICATE = 'with an identifier already used in the file'


class DuplicateIdTests(JournalCase):
    """Two branches gave the same number to two entries (O452): every later entry with an identifier already used in the file is
    reported at its status line, any letter case, in every format; another format (an index table over the sections) and another
    file do not share identifiers."""

    def test_every_format(self):
        for text in ('## O452 first\nStatus: active\n\n## O452 second\n»Status: active\n',
                     '<a id="o-1"></a>\nStatus: active\n\n<a id="o-1"></a>\n»Status: open\n',
                     '| ID | Status |\n|---|---|\n| O452 | active |\n»| o452 | open |\n',
                     '- O452 — one — active\n»- O452 — two — open\n'):
            with self.subTest(text=text):
                self.assert_journal(text, (D,))

    def test_with_another_problem(self):
        self.assert_journal('- O452 — first — active\n»- O452 — again — closed\n', (D, F))

    def test_an_index_table_over_the_sections_is_not_a_duplicate(self):
        self.assert_journal('| ID | Status |\n|---|---|\n| O1 | active |\n| O2 | open |\n\n## O1 first\nStatus: active\n\n'
                            '## O2 second\nStatus: open\n\n- O1 — summary — active\n')

    def test_a_third_entry_is_reported_too_and_distinct_identifiers_are_not(self):
        self.assert_journal('- O1 — a — active\n- O2 — b — active\n»- O1 — c — active\n»- O1 — d — active\n', (D,), (D,))

    def test_two_files_do_not_share_identifiers_and_the_warning_names_the_line(self):
        self.journals(a='## O452 one\nStatus: active\n', b='## O452 two\nStatus: active\n\n## O452 three\nStatus: open\n')
        report = self.doctor()
        self.assertEqual(self.problems(report, 'a'), [])
        self.assertEqual(self.problems(report, 'b'), [(8, D)])
        found = self.one(report, DUPLICATE)
        self.assertIn('b.md:8', found['reason'])


class StatusWordTests(JournalCase):
    def test_first_word_without_emphasis_strikethrough_and_letter_case(self):
        values = (
            ('**zamknięte**', (F,)), ('_Closed_', (F,)), ('ZAMKNIĘTE', (F,)), ('`wycofane`', (F,)), ('Active', ()),
            ('**OTWARTE** od wczoraj', ()), ('active, then closed', ()), ('closed (was active)', (F,)),
            ('aktywne ~~zamknięte~~', ()), ('✅ closed', (F,)), ('<del></del> open', ()), ('in-progress', (U,)),
            ('active-ish', (U,)), ('SUPERSEDED:q900', (F,)), ('**superseded**:Q900', (F,)), ('superseded: Q900.', (F,)),
            ('zastąpione:[Q900](#q900)', (F,)),
        )
        text = '- Q900 — base — active\n' + ''.join(f'»- Q{n} — x — {value}\n' for n, (value, _) in enumerate(values, 1))
        self.assert_journal(text, *[found for _, found in values])

    def test_status_line_with_emphasis_and_as_a_list_item(self):
        self.assert_journal('## Q1\n»**Status:** closed\n\n## Q2\n»- Status: bogus\n\n## Q3\n»**Status**: wycofane\n', (F,), (U,), (F,))

    def test_decomposed_polish_letters(self):
        """A file saved with combining characters (macOS editors) has the same statuses."""
        text = unicodedata.normalize('NFD', '- Q1 — x — zamknięte\n- Q2 — x — zastąpione:Q1\n')
        self.assertNotIn('zamknięte', text)
        self.domain(('j.md', (HEAD + text).encode('utf-8'), {'journal': True}))
        self.assertEqual(self.problems(self.doctor()), [(4, F), (5, F)])

    def test_successor_must_be_in_this_file(self):
        """A reference `superseded:<id>` does not make its own identifier present; another file does not either."""
        self.journals(a='»- Q1 — x — superseded:Q7\n»- Q2 — x — superseded:Q7\n- Q3 — x — active\n', b='- Q7 — x — active\n')
        self.assertEqual(self.problems(self.doctor()), [(4, F), (4, M), (5, F), (5, M)])
        # control: the same identifier in the same file, as plain text or as a heading, is present
        for tail in ('Q7 is described in the archive.\n', '## Q7 — new\n'):
            with self.subTest(tail=tail):
                self.assert_journal('»- Q1 — x — superseded:Q7\n' + tail, (F,))

    def test_a_longer_identifier_is_not_the_identifier(self):
        self.assert_journal('- Q70 — x — active\n»- Q1 — x — superseded:Q7\n', (F, M))


class SuccessorTests(JournalCase):
    def test_a_word_after_the_colon_is_not_an_identifier(self):
        self.assert_journal('- Q900 — base — active\nThe word przez, by and later are in the text.\n'
                            '»- Q1 — x — zastąpione: przez Q99\n»- Q2 — x — superseded: by Q900\n'
                            '»- Q3 — x — superseded:later\n', (F, M), (F, M), (F, M))

    def test_an_anchor_without_a_digit_is_an_identifier(self):
        self.assert_journal('<a id="newer"></a>\nStatus: active\n\n»- Q1 — x — superseded:newer\n', (F,))


class CommentMarkTests(JournalCase):
    ENTRY = '»- Q1 — x — bogus\n'

    def test_a_comment_left_open_in_the_middle_of_a_line_is_text(self):
        for text in ('Text <!-- left open\n' + self.ENTRY,
                     'Text <!-- left open\n\n' + self.ENTRY + '\nlater -->\n',
                     'Text <!-- left open\n' + self.ENTRY + '<!-- a real one -->\n',
                     '<!-- closed --> text <!-- left open\n' + self.ENTRY,
                     'Open with ``x <!--`` as in\n' + self.ENTRY + 'close with -->\n',
                     'Open with `` ` <!-- `` as in\n' + self.ENTRY + 'close with -->\n'):
            with self.subTest(text=text):
                self.assert_journal(text, (U,))
        self.assert_journal('Text `<!--` and <!-- hidden --> more\n' + self.ENTRY, (U,))

    def test_real_comments_still_hide_entries(self):
        for text in ('Text <!-- a\n- Q2 — x — bogus\nb --> end\n',
                     '<!--\n\n- Q2 — x — bogus\n\n-->\n',
                     'Text `code` <!-- - Q2 — x — bogus -->\n'):
            with self.subTest(text=text):
                self.assert_journal(text + '\n' + self.ENTRY, (U,))
        # at the start of a line an open comment runs to the end, as in Markdown
        self.assert_journal(self.ENTRY + '<!--\n\n- Q2 — x — bogus\n', (U,))


class AnchorAndHeadingTests(JournalCase):
    def test_an_anchor_above_a_heading_without_a_digit(self):
        self.assert_journal('<a id="intro"></a>\n## Title\n»Status: bogus\n', (U,))
        self.assert_journal('## Title\nStatus: bogus\n')   # control: the anchor makes the entry

    def test_an_anchor_inside_a_heading_without_a_digit(self):
        self.assert_journal('## <a id="intro"></a> Title\nProse.\n»Status: closed\n', (F,))


class ListValueTests(JournalCase):
    def test_the_value_is_the_last_part_that_is_not_just_a_link(self):
        self.assert_journal(
            '»- Q1 — x — closed — [archive](../archive/q.md)\n'
            '»- Q2 — x — closed — [[Q9]] — <https://example.invalid/a>\n'
            '»- Q3 — x — closed — https://example.invalid/a\n'
            '»- Q4 — a — b — c — bogus\n'
            '- Q5 — closed — x — active\n'
            '»- Q6 — x — closed [why](#why)\n'
            '»- **[Q7](#q7)** — x — withdrawn\n',
            (F,), (F,), (F,), (U,), (F,), (F,))

    def test_lines_that_are_not_entries(self):
        """Positive control: the one entry line of the same file is reported."""
        self.assert_journal(
            '- plain item without a separator bogus\n'
            '- only two parts — bogus\n'
            '- Q1 — bogus\n'
            '- see the notes of the team — x — bogus\n'
            '- 2026-12-03 — meeting — bogus\n'
            '  - Q2 — nested — bogus\n'
            'Q3 — prose — bogus\n'
            '> - Q4 — quoted — bogus\n'
            '»- Q5 — control — bogus\n',
            (U,))


class BlockBoundaryTests(JournalCase):
    """Regressions: where a table ends, indented code blocks, struck text."""

    def test_a_table_ends_where_another_block_begins(self):
        table = '| ID | Status |\n|--|--|\n| Q1 | active |\n'
        self.assert_journal(table + '## Q2 a|b\n»Status: bogus\n', (U,))
        self.assert_journal(table + '»- D2 — a|b — bogus\n', (U,))

    def test_a_row_without_outer_pipes_still_belongs_to_the_table(self):
        self.assert_journal('ID | Status\n--|--\n»3 | bogus\n»Q4 | closed\n', (U,), (F,))

    def test_indented_code_blocks_hold_no_entries(self):
        self.assert_journal('## Q1\n\n    Status: bogus\n\n\tStatus: bogus\n»Status: closed\n', (F,))
        self.assert_journal('Text.\n\n    | ID | Status |\n    |--|--|\n    | Q1 | bogus |\n')

    def test_an_indented_line_continuing_a_paragraph_is_read(self):
        self.assert_journal('## Q1\nText\n    »Status: bogus\n', (U,))
        self.assert_journal('## Q1\n\n   »Status: bogus\n', (U,))

    def test_struck_text_is_left_out_when_something_remains(self):
        self.assert_journal('»- D1 — x — ~~aktywne~~ zamknięte\n## Q2\n»**Status:** ~~open~~ bogus\n'
                            '| ID | Status |\n|--|--|\n»| Q3 | <del>active</del> withdrawn |\n', (F,), (U,), (F,))
        self.assert_journal('- D1 — x — ~~zamknięte~~ aktywne\n## Q2\nStatus: ~~bogus~~ open\n')

    def test_a_wholly_struck_status_is_still_read(self):
        self.assert_journal('»- D1 — x — ~~zamknięte~~\n## Q2\n»Status: ~~bogus~~\n', (F,), (U,))
        self.assert_journal('- D1 — x — ~~aktywne~~\n| ID | Status |\n|--|--|\n| Q3 | ~~open~~ |\n')


class NotAnEntryTests(JournalCase):
    CONTROL = '\n»- C1 — control — bogus\n'

    def only_control(self, text, *extra):
        self.assert_journal(text + self.CONTROL, *extra, (U,))

    def test_code_blocks(self):
        inside = '## Q1\nStatus: bogus\n<a id="q2"></a>\nStatus: closed\n| ID | Status |\n|---|---|\n| Q3 | bogus |\n- Q4 — x — bogus\n'
        for opening, closing in (('```', '```'), ('```markdown', '```'), ('~~~', '~~~'), ('````', '````'), ('  ```', '  ```'),
                                 ('- ```', '  ```'), ('````\n```', '```\n````'), ('~~~\n```', '~~~')):
            with self.subTest(opening=opening):
                self.only_control(f'{opening}\n{inside}{closing}\n')

    def test_unclosed_code_block_runs_to_the_end(self):
        self.assert_journal('»- C1 — control — bogus\n```\n- Q1 — x — bogus\n', (U,))

    def test_a_code_block_between_a_heading_and_its_status_line(self):
        self.assert_journal('## Q1\n```\nStatus: bogus\n```\n»Status: closed\n', (F,))

    def test_html_comments(self):
        for text in ('<!-- - Q1 — x — bogus -->\n', '<!--\n## Q1\nStatus: bogus\n| ID | Status |\n|---|---|\n| Q3 | bogus |\n-->\n',
                     '<!-- a\n- Q1 — x — bogus\nb --> text\n'):
            with self.subTest(text=text):
                self.only_control(text)
        # a comment mark written as code is text: the entries after it are read
        self.assert_journal('Comments start with `<!--` here.\n»- Q1 — x — bogus\n', (U,))

    def test_frontmatter(self):
        """The same list line is an entry in the body and not in the YAML of the head."""
        line = '- Q1 — x — bogus'
        content = f'---\ntags: [x]\nnotes:\n{line}\n---\n{line}\n'
        self.domain(('j.md', content, {'journal': True}))
        self.assertEqual(self.problems(self.doctor()), [(6, U)])

    def test_headings_and_status_lines_without_a_pair(self):
        self.assert_journal(
            'Status: bogus\n\n'                          # no entry above
            '## Q1\nonly prose, no status line\n\n'
            '## Q2\n»Status: bogus\n\n'                   # control
            '## Q3\n## 2 words of a next section\n',
            (U,))
        # a heading ends the entry: the `Status:` line of a later part of the document is not its status
        self.assert_journal('## Q1\n\n# Appendix\nStatus: bogus\n\n## Q2\n»Status: bogus\n', (U,))

    def test_tables_without_a_status_column_or_an_identifier(self):
        for table in ('| ID | State |\n|---|---|\n| Q1 | bogus |\n',
                      '| ID | Old status |\n|---|---|\n| Q1 | bogus |\n',
                      '| Status | Meaning |\n|---|---|\n| bogus | legend |\n',
                      '| ID | Status |\n| Q1 | bogus |\n',                        # no delimiter row: not a table
                      '| Name | Status |\n|---|---|\n| service | bogus |\n'):     # no identifier in the first column
            with self.subTest(table=table):
                self.only_control(table)

    def test_empty_table(self):
        self.only_control('| ID | Status |\n|---|---|\n')


class ScopeTests(JournalCase):
    BAD = HEAD + '## Q1\nStatus: bogus\n\n- Q2 — x — closed\n- Q3 — x — superseded:Z999\n'

    def test_only_domain_records_marked_journal_true(self):
        for flag in ({}, {'journal': False}, {'journal': 'true'}, {'journal': 'yes'}, {'journal': None}):
            with self.subTest(flag=flag):
                self.domain(('j.md', self.BAD, flag))
                report = self.doctor()
                self.assertEqual(report['knowledge']['journal'], [])
                self.none(report, *KINDS)
        # control: the same content with the mark gives all three warnings
        self.domain(('j.md', self.BAD, {'journal': True}))
        report = self.doctor()
        for needle in KINDS:
            self.one(report, needle)

    def test_lessons_marked_journal_are_not_read(self):
        self.lessons(('l.md', self.BAD, {'journal': True}))
        report = self.doctor()
        self.assertEqual(report['knowledge']['journal'], [])
        self.none(report, *KINDS)
        self.domain(('j.md', self.BAD, {'journal': True}))   # control
        self.assertEqual({item['path'] for item in self.doctor()['knowledge']['journal']}, {'docs/domain/j.md'})

    def test_unmarked_neighbour_is_untouched(self):
        self.domain(('j.md', self.BAD, {'journal': True}), ('plain.md', self.BAD, {}))
        report = self.doctor()
        self.assertEqual({item['path'] for item in report['knowledge']['journal']}, {'docs/domain/j.md'})
        for needle in KINDS:
            self.assertNotIn('plain.md', self.one(report, needle)['reason'])

    def test_archived_journal_without_an_entry_is_not_read(self):
        self.domain(('j.md', HEAD + '- Q1 — x — active\n', {'journal': True}))
        self.put('project/docs/archive/domain/old.md', self.BAD)
        self.assertEqual(self.doctor()['knowledge']['journal'], [])


class ReportTests(JournalCase):
    def test_item_shape_and_message_positions(self):
        report = self.assert_journal('»- Q1 — x — bogus\n»- Q2 — x — closed\n»- Q3 — x — superseded\n', (U,), (F,), (F, M))
        for item in report['knowledge']['journal']:
            self.assertEqual(set(item), {'path', 'line', 'problem'})
            self.assertIs(type(item['line']), int)
        for needle, positions in ((UNKNOWN, ['j.md:4']), (FINAL, ['j.md:5', 'j.md:6']), (SUCCESSOR, ['j.md:6'])):
            finding = self.one(report, needle)
            self.assertTrue(finding['reason'].startswith(f'{len(positions)} '), finding)
            for line in (4, 5, 6):
                check = self.assertIn if f'j.md:{line}' in positions else self.assertNotIn
                check(f'j.md:{line}', finding['reason'], needle)
            self.assertTrue(finding['path'].replace('\\', '/').endswith('/docs/domain'), finding)

    def test_one_warning_per_kind_and_directory_with_at_most_five_items(self):
        seven = HEAD + ''.join(f'- Q{n} — x — bogus\n' for n in range(1, 8))   # lines 4..10
        five = HEAD + ''.join(f'- Q{n} — x — closed\n' for n in range(1, 6))
        self.index(DOMAIN, 'domain', [('j.md', seven, {'journal': True}), ('f.md', five, {'journal': True})])
        self.index('repo-a/docs/domain', 'domain', [('far.md', HEAD + '- Q1 — x — bogus\n', {'journal': True})])
        self.knowledge_setting(domain=['docs/domain', '../repo-a/docs/domain'])
        report = self.doctor()
        unknown = {Path(f['path']).parts[-3]: f['reason'] for f in self.found(report, UNKNOWN)}
        self.assertEqual(len(self.found(report, UNKNOWN)), 2, report['findings'])
        self.assertEqual(sorted(unknown), ['project', 'repo-a'])
        self.assertTrue(unknown['project'].startswith('7 '), unknown)
        self.assertEqual(re.findall(r'j\.md:(\d+)', unknown['project']), ['4', '5', '6', '7', '8'], unknown['project'])
        self.assertIn('+2 more', unknown['project'])
        self.assertTrue(unknown['repo-a'].startswith('1 '), unknown)
        final = self.one(report, FINAL)['reason']
        self.assertTrue(final.startswith('5 '), final)
        self.assertNotIn('more', final)
        # the report field is complete
        self.assertEqual(sorted((item['path'], item['line'], item['problem']) for item in report['knowledge']['journal']),
                         sorted([('docs/domain/j.md', n, U) for n in range(4, 11)]
                                + [('docs/domain/f.md', n, F) for n in range(4, 9)]
                                + [('../repo-a/docs/domain/far.md', 4, U)]))

    def test_messages_and_report_quote_no_content(self):
        secret = 'SENTINEL' + '-VALUE'
        self.journals(j=f'- Q1 — {secret}-text — {secret}\n## {secret}-1 title\nStatus: superseded:{secret}-2\n')
        report = self.doctor()
        for needle in KINDS:
            self.one(report, needle)   # control: every journal warning was produced
        text = '\n'.join(f['path'] + ' ' + f['reason'] for f in report['findings']) + str(report['knowledge'])
        self.assertNotIn(secret.casefold(), text.casefold())

    def test_field_is_present_and_empty_without_journal_problems(self):
        self.assertEqual(self.doctor()['knowledge']['journal'], [])
        self.journals(j='- Q1 — x — active\n## Q2\nStatus: otwarte\n')
        report = self.doctor()
        self.assertEqual(report['knowledge']['journal'], [])
        self.none(report, *KINDS)

    def test_status_and_exit_code_do_not_change(self):
        self.domain(('j.md', ScopeTests.BAD, {}))
        before = self.doctor(code=0)
        self.domain(('j.md', ScopeTests.BAD, {'journal': True}))
        after = self.doctor(code=0)   # `doctor` asserts PASS
        self.assertEqual(after['status'], before['status'])
        added = [f for f in after['findings'] if f not in before['findings']]
        self.assertEqual([f for f in before['findings'] if f not in after['findings']], [])
        self.assertEqual(sorted(needle for needle in KINDS for f in added if needle in f['reason']), sorted(KINDS))
        self.assertEqual(len(added), 3, added)
        self.assertEqual({f['level'] for f in added}, {'warning'})
        self.assertEqual({k: v for k, v in after['knowledge'].items() if k != 'journal'},
                         {k: v for k, v in before['knowledge'].items() if k != 'journal'})
        # an error of 2.4.0 still fails, with the journal list beside it
        self.domain(('j.md', ScopeTests.BAD, {'journal': True}), ('e.md', HEAD, {'load': 'always'}))
        self.assertEqual(self.doctor(code=1)['knowledge']['journal'], after['knowledge']['journal'])


class EncodingTests(JournalCase):
    TEXT = ('## Q1\nStatus: zamknięte\n\n| ID | Status |\n|---|---|\n| Q2 | bogus |\n\n```\n- Q3 — x — bogus\n```\n'
            '<!--\n- Q4 — x — bogus\n-->\n- Q5 — x — superseded:Q1\n<a id="q6"></a>\nStatus: open\n')

    def check_journal(self, *names):
        """`check_knowledge` in this process for domain records already written (or missing); `doctor` reads other fields first."""
        directory = self.root / 'docs' / 'domain'
        records = [('domain', {'path': str(tmp_paths.child(directory, name)), 'index': str(directory / 'index.yaml'), 'journal': True})
                   for name in names]
        findings, knowledge = knowledge_checks.check_knowledge(self.root, [('domain', directory)], records,
                                                               *knowledge_budget.read_budgets({}))
        return findings, knowledge['journal']

    def test_line_endings_give_the_same_report_through_doctor(self):
        results = []
        for newline in ('\n', '\r\n'):
            self.domain(('j.md', (HEAD + self.TEXT).replace('\n', newline).encode('utf-8'), {'journal': True}))
            results.append(self.problems(self.doctor()))
        self.assertEqual(results[0], [(5, F), (9, U), (17, F)])
        self.assertEqual(results[1], results[0])

    def test_bom_and_crlf(self):
        """Without a frontmatter the BOM stands right before the first heading."""
        for name, content in (('plain.md', '## Q1\nStatus: bogus\n'), ('head.md', HEAD + self.TEXT)):
            with self.subTest(name=name):
                self.put(f'{DOMAIN}/{name}', content)
                expected = self.check_journal(name)[1]
                self.assertTrue(expected)
                self.put(f'{DOMAIN}/{name}', b'\xef\xbb\xbf' + content.replace('\n', '\r\n').encode('utf-8'))
                self.assertEqual(self.check_journal(name)[1], expected)

    def test_unreadable_records_are_skipped_and_the_others_are_read(self):
        self.put(f'{DOMAIN}/good.md', '- Q1 — x — bogus\n')
        self.put(f'{DOMAIN}/latin.md', b'- Q1 \xe2\x80\x94 x \xe2\x80\x94 bogus\n\xff\xfe\n')
        tmp_paths.make_dir(self.root / 'docs' / 'domain', 'folder.md')
        _findings, journal = self.check_journal('latin.md', 'missing.md', 'folder.md', 'good.md')
        self.assertEqual(journal, [{'path': 'docs/domain/good.md', 'line': 1, 'problem': U}])

    def test_the_same_file_listed_twice_is_reported_once(self):
        self.put(f'{DOMAIN}/j.md', '- Q1 — x — bogus\n')
        self.assertEqual(len(self.check_journal('j.md', 'j.md')[1]), 1)

    def test_lessons_directory_is_not_a_journal_for_the_checker(self):
        self.put(f'{LESSONS}/l.md', '- Q1 — x — bogus\n')
        directory = self.root / 'docs' / 'lessons'
        record = {'path': str(directory / 'l.md'), 'index': str(directory / 'index.yaml'), 'journal': True}
        _findings, knowledge = knowledge_checks.check_knowledge(self.root, [('lessons', directory)], [('lessons', record)],
                                                                *knowledge_budget.read_budgets({}))
        self.assertEqual(knowledge['journal'], [])


if __name__ == '__main__':
    unittest.main()
