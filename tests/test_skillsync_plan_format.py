"""CORE-2400-PLANNEW P1: reguły formatu planu F1–F6 (`skillsync_workflow/plan_format.py`).

`plan_violations(text, lang)` to czysta funkcja: tekst planu daje listę naruszeń `{rule, line, key, params, message}`.
Porównujemy trójki `(rule, klucz bez przedrostka, linia)`, żeby asercja pokazywała zarówno brak, jak i nadmiar zgłoszeń.
"""
import ast
import itertools
import os
import re
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from skillsync_workflow import i18n, plan_format, plan_phases, protocol_tokens  # noqa: E402
from skillsync_workflow.dashboard import core as dashboard

POLISH = re.compile('[ąćęłńóśźżĄĆĘŁŃÓŚŹŻ]')
PREFIX = 'plan.format.'

HEADER_PL = '# Plan: przykład\n\nStatus: draft\nPrzebieg: 2026-01-10-widget\n'
TABLE_PL = ('## Zakres kroków\n\n| Id | Krok | Rola | Pliki |\n|---|---|---|---|\n'
            '| P1 | Walidator | implementer | `a.py` |\n| P2 | Komendy | implementer | `b.py` |\n')
TESTS_PL = '## TESTY\n\nModuły: `plan_format`.\n'
VERSION_PL = '## Wersja i changelog\n\n2.4.0.\n'
PROGRESS_PL = '## Progress\n\n- [x] P1 Walidator — abc1234\n- [ ] P2 Komendy\n'
GOOD_PL = '\n'.join([HEADER_PL, TABLE_PL, TESTS_PL, VERSION_PL, PROGRESS_PL])

HEADER_EN = '# Plan: example\n\nStatus: draft\nRun: 2026-01-10-widget\n'
TABLE_EN = '## Steps of work\n\n| Id | Step | Role |\n|---|---|---|\n| P1 | Checker | implementer |\n'
TESTS_EN = '## TESTS\n\nModules: `plan_format`.\n'
VERSION_EN = '## Version and changelog\n\n2.4.0.\n'
PROGRESS_EN = '## Progress\n\n- [ ] P1 Checker\n'
GOOD_EN = '\n'.join([HEADER_EN, TABLE_EN, TESTS_EN, VERSION_EN, PROGRESS_EN])


def plan(header=HEADER_PL, table=TABLE_PL, tests=TESTS_PL, version=VERSION_PL, progress=PROGRESS_PL):
    return '\n'.join(part for part in (header, table, tests, version, progress) if part is not None)


def line_of(text, needle, occurrence=1):
    """Number (from 1) of the `occurrence`-th line that equals `needle`."""
    found = [number for number, line in enumerate(text.split('\n'), 1) if line == needle]
    return found[occurrence - 1]


class Case(unittest.TestCase):
    maxDiff = None

    def found(self, text, lang='pl'):
        return [(item['rule'], item['key'][len(PREFIX):], item['line']) for item in plan_format.plan_violations(text, lang)]

    def keys(self, text):
        return [key for _rule, key, _line in self.found(text)]

    def assertClean(self, text):
        self.assertEqual(self.found(text), [])


class GoodPlans(Case):
    def test_good_polish_and_english_plans_pass(self):
        for lang in ('pl', 'en'):
            for text in (GOOD_PL, GOOD_EN):
                with self.subTest(lang=lang, text=text[:30]):
                    self.assertEqual(plan_format.plan_violations(text, lang), [])

    def test_crlf_and_lone_cr_read_like_lf(self):
        for end in ('\r\n', '\r'):
            with self.subTest(end=repr(end)):
                self.assertClean(GOOD_PL.replace('\n', end))
                broken = plan(header=HEADER_PL.replace('Status: draft', 'Status: wip'), progress=PROGRESS_PL + '- [ ] bez id\n')
                self.assertEqual(self.found(broken.replace('\n', end)), self.found(broken))
                self.assertEqual(self.found(broken), [('F1', 'f1Word', 3), ('F4', 'f4Line', line_of(broken, '- [ ] bez id'))])

    def test_other_line_separators_do_not_cut_a_line(self):
        for code in (0x2028, 0x2029, 0x85, 0x0c, 0x0b):
            with self.subTest(code=hex(code)):
                char = chr(code)
                # cut at `char`, the tail would be a level 2 heading and a check-box line without an id
                hidden = plan(progress=PROGRESS_PL + f'opis{char}## Wynik{char}- [ ] bez id\n')
                self.assertClean(hidden)
                broken = hidden + '- [ ] naprawdę bez id\n'
                self.assertEqual(self.found(broken), [('F4', 'f4Line', line_of(broken, '- [ ] naprawdę bez id'))])


class AllAtOnce(Case):
    def test_empty_text_breaks_every_rule_in_order(self):
        self.assertEqual(self.found(''), [('F1', 'f1Missing', None), ('F2', 'f2Missing', None), ('F3', 'f3NoTable', None),
                                          ('F4', 'f4Missing', None), ('F5', 'f5Missing', None), ('F6', 'f6Missing', None)])

    def test_every_rule_is_reported_together_and_sorted_by_rule(self):
        text = '\n'.join(['# P', 'Status: in progress', 'Przebieg: a/b', '', '## Kroki', '| Id | Krok |', '|---|---|', '| P1 | [x] a |',
                          '', '## Progress', '- [ ] zrobić', '## TESTY', '', '## Wersja i changelog', ''])
        self.assertEqual(self.found(text), [('F1', 'f1Spelling', 2), ('F2', 'f2Invalid', 3), ('F3', 'f3State', 8), ('F4', 'f4NoSteps', 10),
                                            ('F4', 'f4Line', 11), ('F4', 'f4Heading', 12), ('F4', 'f4Heading', 14), ('F5', 'f5Empty', 12),
                                            ('F6', 'f6Empty', 14)])

    def test_item_shape(self):
        item = plan_format.plan_violations('', 'en')[0]
        self.assertEqual(sorted(item), ['key', 'line', 'message', 'params', 'rule'])
        self.assertEqual(item['message'], i18n.t('en', item['key'], **item['params']))


class Messages(Case):
    BROKEN = '\n'.join(['Status: wip', 'Przebieg: a b', '## K', '| Id | Krok |', '|---|---|', '| P1 | [ ] a |', '| P1 | b |', '## Progress',
                        '- [ ] x', '## Progress', '## Inne', '## TESTY', '## Wersja i changelog'])

    def messages(self, text, lang):
        return [item['message'] for item in plan_format.plan_violations(text, lang)]

    def test_both_languages_render_every_message_without_placeholders(self):
        for text in ('', self.BROKEN, plan(progress='## Progress\n')):
            polish, english = self.messages(text, 'pl'), self.messages(text, 'en')
            self.assertEqual(len(polish), len(english))
            for pl_text, en_text in zip(polish, english):
                self.assertNotRegex(pl_text, r'\{\w+\}')
                self.assertNotRegex(en_text, r'\{\w+\}')
                self.assertNotRegex(en_text, POLISH)
                self.assertNotEqual(pl_text, en_text)
                self.assertNotIn(PREFIX, pl_text)
                self.assertNotIn(PREFIX, en_text)

    def test_section_names_follow_the_language(self):
        missing = {item['rule']: item['message'] for item in plan_format.plan_violations('', 'en')}
        self.assertIn('Run:', missing['F2'])
        self.assertIn('## TESTS', missing['F5'])
        self.assertIn('## Version and changelog', missing['F6'])
        polish = {item['rule']: item['message'] for item in plan_format.plan_violations('', 'pl')}
        self.assertIn('Przebieg:', polish['F2'])
        self.assertIn('## TESTY', polish['F5'])
        self.assertIn('## Wersja i changelog', polish['F6'])

    def test_unsupported_language_is_polish(self):
        self.assertEqual(plan_format.plan_violations('', 'de'), plan_format.plan_violations('', 'pl'))
        self.assertEqual(plan_format.plan_violations(''), plan_format.plan_violations('', 'pl'))

    def test_messages_do_not_quote_the_status_word_or_the_run_id(self):
        text = plan(header='Status: zzsekretne\nPrzebieg: zz/tajne\n')
        for item in plan_format.plan_violations(text):
            self.assertNotIn('zzsekretne', item['message'])
            self.assertNotIn('zz/tajne', item['message'])

    def test_secrets_are_masked_in_one_call_for_the_whole_plan(self):
        secret = ''.join(['zq', 'Value', '0123456789'])
        rows = f'| {secret} | a | x | y |\n' * 4
        text = plan(table=TABLE_PL + rows, progress=PROGRESS_PL + f'## A {secret}\n## B\n', tests=f'## TESTY {secret}\n')
        with mock.patch.dict(os.environ, {'SKILLSYNC_PROBE_TOKEN': secret}), \
                mock.patch.object(plan_format, 'redact', wraps=plan_format.redact) as masking:
            items = plan_format.plan_violations(text)
        self.assertEqual(masking.call_count, 1)
        self.assertEqual([item['key'][len(PREFIX):] for item in items], ['f3Duplicate'] * 3 + ['f4Heading'] * 2 + ['f5Empty'])
        for item in items:
            self.assertNotIn(secret, item['message'] + str(item['params']))

    def test_text_from_the_plan_is_masked_and_cut(self):
        secret = ''.join(['zq', 'Value', '0123456789'])
        text = plan(table=TABLE_PL + f'| {secret} | a | x | y |\n| {secret} | b | x | y |\n', progress=PROGRESS_PL + f'## Notatki {secret}\n')
        with mock.patch.dict(os.environ, {'SKILLSYNC_PROBE_TOKEN': secret}):
            items = plan_format.plan_violations(text)
        self.assertEqual([item['key'][len(PREFIX):] for item in items], ['f3Duplicate', 'f4Heading'])
        for item in items:
            self.assertNotIn(secret, item['message'])
            self.assertNotIn(secret, str(item['params']))
        long = plan(progress=PROGRESS_PL + '## \x1b[31m' + 'słowo ' * 100 + '\n')
        message = plan_format.plan_violations(long)[0]['message']
        self.assertLess(len(message), 300)
        self.assertNotIn('\x1b', message)


class F1Status(Case):
    def status(self, line):
        return self.found(plan(header=HEADER_PL.replace('Status: draft', line)))

    def test_every_plan_status_with_a_note_passes(self):
        for line in ('Status: draft', 'Status: approved', 'Status: in_progress', 'Status: done', 'Status: archived',
                     'Status: draft (czeka na GO implement)', 'Status: in_progress (blocked — powód)', 'Status: DONE',
                     '**Status:** done', 'Status: `draft`', '- Status: draft', 'status: draft'):
            with self.subTest(line=line):
                self.assertEqual(self.status(line), [])

    def test_unknown_word_is_a_violation_on_its_line(self):
        for line in ('Status: wip', 'Status: w toku', 'Status: implemented', 'Status: drafted', 'Status: szkic'):
            with self.subTest(line=line):
                self.assertEqual(self.status(line), [('F1', 'f1Word', 3)])

    def test_in_progress_written_with_a_space_or_a_dash_is_a_violation(self):
        for line in ('Status: in progress', 'Status: in-progress', 'Status: In  Progress', 'Status: in - progress (x)'):
            with self.subTest(line=line):
                self.assertEqual(self.status(line), [('F1', 'f1Spelling', 3)])

    def test_missing_status(self):
        for line in ('Data: 2026-01-10', 'Status:', 'Stan: draft'):
            with self.subTest(line=line):
                self.assertEqual(self.status(line), [('F1', 'f1Missing', None)])

    def test_status_after_the_first_section_is_not_the_header(self):
        text = plan(header='# P\nPrzebieg: x\n', table='## Opis\nStatus: draft\n\n' + TABLE_PL)
        self.assertEqual(self.found(text), [('F1', 'f1Missing', None)])

    def test_status_inside_a_code_block_does_not_count(self):
        text = plan(header='# P\n```\nStatus: draft\n```\nPrzebieg: x\n')
        self.assertEqual(self.found(text), [('F1', 'f1Missing', None)])

    def test_a_section_line_inside_a_code_block_does_not_end_the_header(self):
        self.assertClean(plan(header='# P\n```\n## przykład\n```\nStatus: draft\nPrzebieg: x\n'))

    def test_the_first_status_line_wins(self):
        self.assertEqual(self.found(plan(header='Status: wip\nStatus: draft\nPrzebieg: x\n')), [('F1', 'f1Word', 1)])
        self.assertClean(plan(header='Status: draft\nStatus: wip\nPrzebieg: x\n'))


class HeaderLimit(Case):
    """F1 i F2 widzą tyle nagłówka, ile narzędzia: pierwsze `HEADER_LIMIT` znaków, bez linii przeciętej limitem."""
    LINES = ('Status: draft', 'Przebieg: 2026-01-10-widget')
    KEYS = (('F1', 'f1Missing', None), ('F2', 'f2Missing', None))

    def padded(self, line, other, end, newline='\n'):
        """A plan whose header holds `other` first and `line` ending exactly `end` characters from the start of the text."""
        filler = end - len(other) - len(line) - 2 * len(newline)
        return newline.join([other, 'x' * filler, line, '', plan(header=None).replace('\n', newline)])

    def test_a_line_that_ends_at_the_limit_counts(self):
        limit = protocol_tokens.HEADER_LIMIT
        for line, other in (self.LINES, self.LINES[::-1]):
            for newline in ('\n', '\r\n', '\r'):
                with self.subTest(line=line, newline=repr(newline)):
                    text = self.padded(line, other, limit, newline)
                    self.assertEqual(text.index(line) + len(line), limit)
                    self.assertClean(text)

    def test_a_line_cut_by_the_limit_or_after_it_does_not_count(self):
        limit = protocol_tokens.HEADER_LIMIT
        for index, line in enumerate(self.LINES):
            for end in (limit + 1, limit + len(line) - 1, limit + 500):
                with self.subTest(line=line, end=end):
                    self.assertEqual(self.found(self.padded(line, self.LINES[1 - index], end)), [self.KEYS[index]])

    def test_a_line_whose_line_end_is_the_last_character_read_counts(self):
        limit = protocol_tokens.HEADER_LIMIT
        for index, line in enumerate(self.LINES):
            with self.subTest(line=line):
                text = self.padded(line, self.LINES[1 - index], limit - 1).replace(line + '\n\n', line + '\nzzz\n')
                self.assertEqual((text[limit - 1], text[limit]), ('\n', 'z'))
                self.assertClean(text)

    def test_a_cut_run_identifier_is_not_read_as_a_shorter_one(self):
        text = self.padded(self.LINES[1], self.LINES[0], protocol_tokens.HEADER_LIMIT + 3)
        self.assertNotIn('Przebieg', protocol_tokens.plan_header(text))
        self.assertEqual(self.keys(text), ['f2Missing'])

    def test_the_message_names_the_limit(self):
        for item in plan_format.plan_violations('', 'en')[:2]:
            self.assertIn(str(protocol_tokens.HEADER_LIMIT), item['message'])


class F2Run(Case):
    def run_line(self, line):
        return self.found(plan(header=HEADER_PL.replace('Przebieg: 2026-01-10-widget', line)))

    def test_good_forms(self):
        for line in ('Przebieg: a', 'Run: 2026-01-10-widget', 'Przebieg: `A_b.c-1`', 'Przebieg: ' + 'a' * 80):
            with self.subTest(line=line):
                self.assertEqual(self.run_line(line), [])

    def test_invalid_identifier_with_its_line(self):
        for line in ('Przebieg:', 'Przebieg: a/b', 'Przebieg: -a', 'Przebieg: two words', 'Run: a b', 'Przebieg: ' + 'a' * 81, 'Przebieg: żółw'):
            with self.subTest(line=line):
                self.assertEqual(self.run_line(line), [('F2', 'f2Invalid', 4)])

    def test_missing(self):
        for line in ('Data: x', ' Przebieg: a', 'Przebiegi: a'):
            with self.subTest(line=line):
                self.assertEqual(self.run_line(line), [('F2', 'f2Missing', None)])

    def test_only_the_header_counts(self):
        for token in protocol_tokens.names('run'):
            with self.subTest(token=token):
                text = plan(header='Status: draft\n', table=f'## Opis\n{token} abc\n\n' + TABLE_PL)
                self.assertEqual(self.found(text), [('F2', 'f2Missing', None)])

    def test_a_line_in_a_code_block_does_not_count(self):
        self.assertEqual(self.found(plan(header='Status: draft\n~~~\nPrzebieg: abc\n~~~\n')), [('F2', 'f2Missing', None)])


def steps(header, *rows):
    sep = '|' + '---|' * (header.count('|') - 1)
    return '## Zakres\n\n' + '\n'.join([header, sep, *rows]) + '\n'


class F3Table(Case):
    def table(self, text):
        return self.found(plan(table=text))

    def no_table(self, text, line=False):
        found = self.table(text)
        self.assertEqual([(rule, key) for rule, key, _line in found], [('F3', 'f3NoTable')], found)
        return found[0][2]

    def test_column_names(self):
        self.assertEqual(self.table(steps('| Id | Krok |', '| P1 | a |')), [])
        self.assertEqual(self.table(steps('| Id | Faza |', '| P1 | a |')), [])
        self.assertEqual(self.table(steps('| Faza | Id |', '| a | P1 |')), [])
        for name in ('Step', 'Phase'):
            for extra in ('Risk', 'Role', 'Files', 'Ryzyko', 'Rola', 'Pliki'):
                with self.subTest(name=name, extra=extra):
                    self.assertEqual(self.table(steps(f'| Id | {name} | {extra} |', '| P1 | a | b |')), [])

    def test_tables_that_are_not_step_tables(self):
        for header in ('| Id | Step |', '| Id | Phase |', '| Id | Phase | Notes |', '| Id | Decyzja |', '| Nr | Krok |', '| id | krok |', '| Id | Kroki |'):
            with self.subTest(header=header):
                self.assertIsNone(self.no_table(steps(header, '| P1 |' + ' x |' * (header.count('|') - 2))))

    def test_missing_table(self):
        self.assertIsNone(self.no_table('## Zakres\n\nProza.\n'))
        self.assertIsNone(self.no_table(None))

    def test_table_without_a_counting_row_names_the_header_line(self):
        for rows in ((), ('| P1 | <tytuł kroku> |',), ('| P1 | **<tytuł>** [UI] |',), ('| <id> | Walidator |',), ('| **<opis id>** | Walidator |',),
                     ('|  | Walidator |',), ('| P1 | [T] <tytuł> |',)):
            with self.subTest(rows=rows):
                text = plan(table=steps('| Id | Krok |', *rows))
                self.assertEqual(self.found(text), [('F3', 'f3NoTable', line_of(text, '| Id | Krok |'))])

    def test_a_row_with_an_empty_title_counts(self):
        self.assertEqual(self.table(steps('| Id | Krok |', '| P1 |  |')), [])

    def test_one_counting_row_is_enough_next_to_placeholders(self):
        self.assertEqual(self.table(steps('| Id | Krok |', '| <id> | <tytuł> |', '| P1 | a |')), [])
        self.assertEqual(self.table(steps('| Id | Krok |', '| P1 | <tytuł> |') + '\n' + steps('| Id | Krok |', '| P2 | `x` |')), [])

    def test_repeated_placeholder_ids_are_not_duplicates(self):
        self.assertEqual(self.table(steps('| Id | Krok |', '| <id> | <a> |', '| <id> | <b> |', '| P1 | a |')), [])

    def test_a_table_in_a_code_block_does_not_count(self):
        self.assertIsNone(self.no_table('## Zakres\n\n```\n| Id | Krok |\n|---|---|\n| P1 | a |\n```\n'))
        self.assertEqual(self.table(TABLE_PL + '\n```\n| Id | Krok |\n|---|---|\n| P1 | [x] a |\n```\n'), [])

    def test_duplicated_id_in_one_table_and_across_tables(self):
        for second in ('| P1 | b |', '| P1 [UI] | b |', '| [T] P1 | b |'):
            with self.subTest(second=second):
                text = plan(table=steps('| Id | Krok |', '| P1 | a |', second))
                self.assertEqual(self.found(text), [('F3', 'f3Duplicate', line_of(text, second))])
                self.assertEqual(plan_format.plan_violations(text)[0]['params']['id'], 'P1')
        across = plan(table=steps('| Id | Krok |', '| P1 | a |') + '\n' + steps('| Id | Faza |', '| P1 | b |'))
        self.assertEqual(self.found(across), [('F3', 'f3Duplicate', line_of(across, '| P1 | b |'))])

    def test_an_id_repeated_outside_the_step_tables_is_fine(self):
        self.assertEqual(self.table(TABLE_PL + '\n| Id | Dowód |\n|---|---|\n| P1 | a |\n| P1 | [x] |\n'), [])

    def test_state_in_any_cell_of_a_step_table(self):
        for row in ('| P1 | [x] a |', '| P1 | [X] a |', '| P1 | a [ ] |', '| P1 [x] | a |', '| P1 | a | [ ] |'):
            with self.subTest(row=row):
                header = '| Id | Krok | Stan |' if row.count('|') == 4 else '| Id | Krok |'
                text = plan(table=steps(header, row))
                self.assertEqual(self.found(text), [('F3', 'f3State', line_of(text, row))])

    def test_state_in_inline_code_is_fine(self):
        for cell in ('`[x]` w kodzie', 'a ``[ ] i ` `` b', '``a ` [ ] b``', 'zob. `- [ ]` i `[X]`', 'a [UI]', 'tablica a[0]'):
            with self.subTest(cell=cell):
                self.assertEqual(self.table(steps('| Id | Krok |', f'| P1 | {cell} |')), [])

    def test_an_unpaired_backtick_hides_nothing(self):
        text = plan(table=steps('| Id | Krok |', '| P1 | ` [x] a |'))
        self.assertEqual(self.keys(text), ['f3State'])

    def test_both_table_violations_together(self):
        text = plan(table=steps('| Id | Krok |', '| P1 | [x] a |', '| P1 | b |'))
        self.assertEqual(self.keys(text), ['f3State', 'f3Duplicate'])

    def test_phase_recognition_of_ui_and_test_marks_is_unchanged(self):
        text = steps('| Id | Faza |', '| F1 [UI] | a [T] |')
        self.assertEqual(plan_phases.parse_table_phases(text), {'phases': [], 'ui_phases': [], 'test_phases': [], 'stray_ui': 1})
        text = steps('| Id | Phase | Role |', '| F1 [UI] | a | b |')
        self.assertEqual(plan_phases.parse_table_phases(text)['phases'], [])


class F4Progress(Case):
    def progress(self, text):
        return self.found(plan(progress=text))

    def test_missing_and_near_misses(self):
        for head in ('Proza', '## progress', '## Progress (stary)', '### Progress', '##  Progress', '## Postęp'):
            with self.subTest(head=head):
                found = self.progress(head + '\n\n- [ ] P1 a\n')
                self.assertEqual(found, [('F4', 'f4Missing', None)])
        self.assertEqual(self.progress(None), [('F4', 'f4Missing', None)])

    def test_trailing_spaces_are_fine(self):
        self.assertEqual(self.progress('## Progress  \n\n- [ ] P1 a\n'), [])

    def test_heading_in_a_code_block_does_not_count(self):
        self.assertEqual(self.progress('```markdown\n## Progress\n- [ ] P1 a\n```\n'), [('F4', 'f4Missing', None)])
        self.assertClean(plan(version=VERSION_PL + '\n```markdown\n## Progress\n- [ ] bez id\n```\n'))

    def test_two_headings(self):
        text = plan(progress='## Progress\n- [ ] P1 a\n## Progress\n- [ ] P2 b\n')
        self.assertEqual(self.found(text), [('F4', 'f4Count', line_of(text, '## Progress', 2))])

    def test_lines_of_every_progress_section_are_checked(self):
        text = plan(progress='## Progress\n- [ ] P1 a\n## Progress\n- [ ] zrobić\n')
        self.assertEqual(self.keys(text), ['f4Count', 'f4Line'])

    def test_no_steps(self):
        for body in ('', 'Proza.\n', 'Pole puste (`- [ ]`) = do zrobienia.\n', '```\n- [ ] P1 a\n```\n', '- punkt\n', '- [link](x)\n',
                     '- [ ] P1 <tytuł>\n', '- [ ] P1 [T] <tytuł> — <sha>\n', '- [x] P1 **<tytuł>** [UI]\n'):
            with self.subTest(body=body):
                text = plan(progress='## Progress\n' + body)
                self.assertEqual(self.found(text), [('F4', 'f4NoSteps', line_of(text, '## Progress'))])

    def test_steps_with_an_id_and_no_title_count(self):
        self.assertEqual(self.progress('## Progress\n- [x] S1\n- [ ] S2 [T]\n'), [])

    def test_one_counting_step_is_enough(self):
        self.assertEqual(self.progress('## Progress\n- [ ] P1 <tytuł>\n- [x] P2 b\n'), [])

    def test_accepted_forms(self):
        self.assertEqual(self.progress('## Progress\nopis\n### Faza 1\n- [x] F0.1 akt I\n* [ ] P1 a — x\n  - [X] S2a b\n- [ ] A-1 c\n'), [])

    def test_check_box_lines_the_page_does_not_read(self):
        for line in ('- [ ] zrobić testy', '- [ ] <id> <tytuł>', '+ [ ] P1 a', '1. [ ] P1 a', '> - [ ] P1 a', '- [] P1 a', '- [~] P1 a',
                     '- [ ] **P1** a', '- [ ] FT.1 a', '  - [ ] podpunkt'):
            with self.subTest(line=line):
                text = plan(progress=PROGRESS_PL + line + '\n')
                self.assertEqual(self.found(text), [('F4', 'f4Line', line_of(text, line))])

    def test_every_f4_violation_is_reported_at_once(self):
        self.assertEqual(self.keys(plan(progress='## Progress\n- [ ] a\n- [ ] b\n')), ['f4NoSteps', 'f4Line', 'f4Line'])
        everything = plan(progress='## Progress\n- [ ] a\n## Progress\n## Wynik\n')
        self.assertEqual(self.keys(everything), ['f4Count', 'f4NoSteps', 'f4Line', 'f4Heading'])

    def test_check_boxes_outside_progress_are_not_checked(self):
        self.assertClean(plan(tests=TESTS_PL + '\n- [ ] dowolny punkt\n'))

    def test_level_two_heading_after_progress(self):
        text = plan(progress=PROGRESS_PL + '\n## Wynik\n- [ ] poza sekcją\n')
        self.assertEqual(self.found(text), [('F4', 'f4Heading', line_of(text, '## Wynik'))])
        self.assertEqual(plan_format.plan_violations(text)[0]['params']['section'], 'Wynik')

    def test_every_later_heading_is_reported(self):
        self.assertEqual(self.keys(plan(progress=PROGRESS_PL + '## A\n## B\n')), ['f4Heading', 'f4Heading'])

    def test_lower_headings_and_headings_in_code_after_progress_are_fine(self):
        self.assertEqual(self.progress(PROGRESS_PL + '### Faza 2\n#### Notatka\n```\n## Wynik\n```\n# Tytuł\n'), [])


class F4Page(Case):
    """F4 nie daje PASS, gdy strona statusu (`dashboard.parse_progress`) czyta inne kroki niż sekcja `## Progress`."""

    @staticmethod
    def page(text):
        return [step['id'] for phase in dashboard.parse_progress(text) for step in phase['steps']]

    def test_an_earlier_heading_that_starts_with_progress_hides_the_steps(self):
        for head in ('## Progress notes', '## progress (stary)', '## PROGRESS', '##  Progress'):
            with self.subTest(head=head):
                text = plan(version=VERSION_PL + f'\n{head}\nproza\n')
                self.assertEqual(self.page(text), [])
                self.assertEqual(self.found(text), [('F4', 'f4NoSteps', line_of(text, '## Progress'))])

    def test_fences_that_only_the_page_reads_hide_all_steps(self):
        for before in ('```x``` tekst', '~~~\n```\n~~~', chr(0xa0) + '```'):
            with self.subTest(before=before):
                text = plan(version=VERSION_PL + '\n' + before + '\n')
                self.assertEqual(self.page(text), [])
                self.assertEqual(self.found(text), [('F4', 'f4NoSteps', line_of(text, '## Progress'))])

    def test_a_step_the_page_does_not_see(self):
        for between in ('```x``` tekst', '~~~\n```\n~~~'):
            with self.subTest(between=between):
                text = plan(progress=f'## Progress\n- [ ] P1 a\n{between}\n- [ ] P2 b\n')
                self.assertEqual(self.page(text), ['P1'])
                self.assertEqual(self.found(text), [('F4', 'f4Page', line_of(text, '- [ ] P2 b'))])
                item = plan_format.plan_violations(text, 'en')[0]
                self.assertEqual(item['params'], {'seen': 1, 'count': 2})

    def test_a_step_only_the_page_sees(self):
        example = '~~~\n```\n- [ ] X9 przykład\n```\n~~~\n'
        text = plan(progress='## Progress\n- [ ] P1 a\n' + example + '- [ ] P2 b\n')
        self.assertEqual(self.page(text), ['P1', 'X9', 'P2'])
        self.assertEqual(self.found(text), [('F4', 'f4Page', line_of(text, '- [ ] P2 b'))])
        text = plan(progress='## Progress\n- [ ] P1 a\n' + example)
        self.assertEqual(self.found(text), [('F4', 'f4Page', line_of(text, '## Progress'))])

    def test_another_state_of_a_step_is_another_step(self):
        text = plan(progress='## Progress\n~~~\n```\n- [x] P1 a\n```\n~~~\n```x``` y\n- [ ] P1 a\n')
        self.assertEqual(self.page(text), ['P1'])   # the page shows the example from the code block, done, instead of the open step
        self.assertEqual(self.found(text), [('F4', 'f4Page', line_of(text, '- [ ] P1 a'))])

    def test_limitation_check_boxes_under_an_earlier_progress_heading_pass(self):
        """Ograniczenie według speca: strona pokazuje kroki spod `## Progress notes`, a F4 tego nie zgłasza (potrzebna zmiana reguły)."""
        text = plan(version=VERSION_PL + '\n## Progress notes\n- [ ] N1 notatka\n')
        self.assertEqual(self.page(text), ['N1'])
        self.assertClean(text)

    def test_an_empty_section_stays_a_violation_under_an_earlier_progress_heading(self):
        for body in ('proza\n', '- [ ] P1 <tytuł>\n', '- [ ] P1 <tytuł> — abc1234\n'):
            with self.subTest(body=body):
                text = plan(version=VERSION_PL + '\n## Progress notes\n- [ ] N1 notatka\n', progress='## Progress\n' + body)
                self.assertEqual(self.keys(text), ['f4NoSteps'])

    def test_a_page_that_sees_only_placeholder_steps_sees_no_steps(self):
        text = plan(progress='## Progress\n- [ ] P0 <tytuł>\n```x``` y\n- [ ] P1 a\n')
        self.assertEqual(self.page(text), ['P0'])
        self.assertEqual(self.keys(text), ['f4NoSteps'])

    def test_the_limit_covers_only_the_steps_of_the_earlier_heading(self):
        notes = '\n## Progress notes\n- [ ] N1 n\n~~~\n```\n- [ ] N2 e\n```\n~~~\n'
        text = plan(version=VERSION_PL + notes)
        self.assertEqual(self.page(text), ['N1', 'N2'])
        self.assertEqual(self.keys(text), ['f4Page'])

    @staticmethod
    def section(text):
        '''The steps of `## Progress` outside code blocks, as the rules read a plan (`protocol_tokens.fenced_lines`).'''
        lines = text.split('\n')
        fenced = protocol_tokens.fenced_lines(lines)
        found, inside = [], False
        for number, line in enumerate(lines):
            if number in fenced:
                continue
            if line.startswith('## '):
                inside = line == '## Progress'
            elif inside and dashboard.STEP_RE.match(line):
                found.append(dashboard.STEP_RE.match(line).group('id'))
        return found

    def test_an_unclosed_code_block_hides_the_rest_from_both_readings(self):
        text = plan(progress='## Progress\n- [x] P1 a\n```\n- [ ] P2 b\n')
        self.assertEqual((self.page(text), self.section(text)), (['P1'], ['P1']))
        self.assertClean(text)

    def test_a_plan_that_passes_shows_the_same_steps_on_the_page(self):
        fragments = ('', 'proza', '```x``` tekst', '```', '~~~', '~~~\n```\n~~~', '~~~\n```\n- [ ] X9 e\n```\n~~~', '```\n- [ ] X9 e\n```',
                     '````\n```\n````', '    ```', chr(0xa0) + '```', '## Progress notes', '## progress stary\nproza', '```x``` a\n```x``` b')
        passed = failed = complete = 0
        for before, between, after in itertools.product(fragments, repeat=3):
            if after.startswith('## '):
                continue
            text = plan(version=VERSION_PL + '\n' + before + '\n', progress=f'## Progress\n- [x] P1 a\n{between}\n- [ ] P2 b\n{after}\n')
            if plan_format.plan_violations(text):
                failed += 1
                continue
            passed += 1
            self.assertEqual(self.page(text), self.section(text), (before, between, after))
            complete += self.section(text) == ['P1', 'P2']
        self.assertGreater(complete, 50)
        self.assertGreater(failed, 500)


class SectionCases:
    """Wspólne przypadki F5 i F6: `rule`, nagłówki obu języków i budowa planu z podmienioną sekcją."""
    rule = None
    heads = ()
    part = ''

    def section(self, text):
        return self.found(plan(**{self.part: text}))

    def expect(self, body, key, head=None):
        head = head or self.heads[0]
        text = plan(**{self.part: head + '\n' + body})
        self.assertEqual(self.found(text), [(self.rule, self.rule.lower() + key, line_of(text, head))], body)

    def test_heading_forms(self):
        for head in (self.heads[0], self.heads[1], self.heads[0].lower(), self.heads[0] + ' i zasoby', self.heads[1] + ' (draft)'):
            with self.subTest(head=head):
                self.assertEqual(self.section(head + '\n\ntreść\n'), [])

    def test_missing(self):
        for text in (None, 'proza\n', '#' + self.heads[0] + '\ntreść\n', '## Inne ' + self.heads[0][3:] + '\ntreść\n',
                     '```\n' + self.heads[0] + '\ntreść\n```\n'):
            with self.subTest(text=text):
                self.assertEqual(self.section(text), [(self.rule, self.rule.lower() + 'Missing', None)])

    def test_empty_bodies(self):
        for body in ('', '\n\n', '<opisz>\n', '- <komenda>\n* <druga>\n1. <trzecia>\n- [ ] <czwarta>\n- [x] <piąta>\n',
                     '| <a> | <b> |\n|---|:--:|\n| <c> |  |\n', '### <nazwa>\n\n#### <druga>\n', '###\n', '**<opisz>**: <więcej>.\n', '---\n> <cytat>\n',
                     '```bash\n```\n', '~~~\n\n~~~\n', '```\n<komenda>\n```\n', '```\n`<komenda>`\n<druga>\n```\n'):
            with self.subTest(body=body):
                self.expect(body, 'Empty')

    def test_filled_bodies(self):
        for body in ('x\n', '7\n', '`pytest -q`\n', '- <komenda> w katalogu repo\n', '```\npython -m unittest\n```\n', '```\npytest <plik>\n```\n',
                     '```\n<http://example.com>\n```\n', '### Jednostkowe\n- a\n', '### Jednostkowe\n\n#### E2E\n', '<http://example.com/plan>\n', '<https://example.com>\n', '<!-- komentarz -->\n', '`<komenda>`\n',
                     '| Komenda |\n|---|\n| <c> |\n', 'a < b\n'):
            with self.subTest(body=body):
                self.assertEqual(self.section(self.heads[0] + '\n' + body), [])

    def test_placeholder_holding_inline_code_is_still_a_placeholder(self):
        self.expect('<opisz `Cel` planu>\n', 'Empty')

    def test_body_ends_at_the_next_level_two_heading(self):
        text = plan(**{self.part: self.heads[0] + '\n<x>\n## Inne\ntreść\n'})
        self.assertEqual(self.found(text), [(self.rule, self.rule.lower() + 'Empty', line_of(text, self.heads[0]))])

    def test_a_heading_in_a_code_block_does_not_end_the_body(self):
        self.assertEqual(self.section(self.heads[0] + '\n```\n## w kodzie\n```\n'), [])

    def test_one_filled_section_of_two_is_enough(self):
        self.assertEqual(self.section(self.heads[0] + '\n<x>\n' + self.heads[1] + '\ny\n'), [])


class F5Tests(SectionCases, Case):
    rule, part, heads = 'F5', 'tests', ('## TESTY', '## TESTS')


class F6Version(SectionCases, Case):
    rule, part, heads = 'F6', 'version', ('## Wersja i changelog', '## Version and changelog')

    def test_a_version_heading_without_changelog_does_not_count(self):
        self.assertEqual(self.section('## Wersja\n2.4.0\n'), [('F6', 'f6Missing', None)])


class Placeholder(unittest.TestCase):
    def test_strip(self):
        cases = {'a <b> c': 'a  c', '<!-- a -->': '<!-- a -->', '<http://x>': '<http://x>', '<httpd>': '', '`<a>` <b>': '`<a>` ',
                 '<a `b` c>d': 'd', 'x < y': 'x < y', '<…>': '', '<a<b>>': '<a>'}
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(plan_format.without_placeholders(text), expected)

    def test_many_unpaired_backticks_do_not_cost_quadratic_time(self):
        """Czas procesora (nie zegarowy), z dużym zapasem: liniowo to ułamek sekundy, parowanie kwadratowe to minuty."""
        runs = ''.join('`' * (n % 400 + 1) + ' ' for n in range(2000))
        text = plan(table=steps('| Id | Krok |', '| P1 | krok ' + runs + '` `` ' * 40000 + ' |'))
        start = time.process_time()
        self.assertEqual(plan_format.plan_violations(text), [])
        self.assertLess(time.process_time() - start, 30)


class FenceReadingDiffersInF3(Case):
    """Dokumentacja różnicy (bez zmiany zachowania): tabele czyta `plan_phases` (wcięcie od 4 spacji to nie płot; ```x``` otwiera blok),
    a nagłówki `protocol_tokens` (płot przy dowolnym wcięciu; ```x``` to tekst)."""

    def test_a_line_with_inline_triple_backticks_hides_the_tables_after_it(self):
        text = plan(table='```x``` tekst\n\n' + TABLE_PL)
        self.assertEqual(plan_phases.parse_table_phases(text)['phases'], [])
        found = self.keys(text)
        self.assertIn('f3NoTable', found)
        self.assertFalse([key for key in found if key.startswith(('f5', 'f6'))], found)   # the headings are still read

    def test_a_table_in_a_fence_indented_by_four_spaces_is_read(self):
        text = plan(table='    ```\n| Id | Krok |\n|---|---|\n| P1 | a |\n    ```\n')
        self.assertEqual(plan_phases.parse_table_phases(text)['phases'], ['P1'])
        self.assertNotIn('f3NoTable', self.keys(text))


class SharedSources(unittest.TestCase):
    def test_tokens(self):
        self.assertEqual(protocol_tokens.names('version_changelog'), ('Wersja i changelog', 'Version and changelog'))
        self.assertEqual(protocol_tokens.names('phase'), ('Faza', 'Phase'))

    def test_no_import_of_status_or_dashboard_at_module_level(self):
        """`status` i `dashboard` mogą importować ten moduł na górze pliku (P3): import w drugą stronę jest leniwy.

        Liczy się każda część ścieżki modułu (`from .dashboard.core import X`, `import skillsync_workflow.dashboard.http`), nie tylko pierwsza."""
        tree = ast.parse((ROOT / 'skillsync_workflow' / 'plan_format.py').read_text(encoding='utf-8'))
        for node in _module_level(tree.body):
            if isinstance(node, ast.ImportFrom):
                modules = [node.module or ''] + [f'{node.module}.{alias.name}' if node.module else alias.name for alias in node.names]
            elif isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            else:
                continue
            parts = {part for module in modules for part in module.split('.')}
            self.assertFalse(parts & {'status', 'dashboard', 'quality', 'dashboard_http'}, modules)



def _module_level(body):
    """The statements run at import: the module body and every `if`/`try`/`with`/loop block in it, not the bodies of functions and classes."""
    for node in body:
        yield node
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        for field in ('body', 'orelse', 'finalbody'):
            yield from _module_level(getattr(node, field, None) or [])
        for handler in getattr(node, 'handlers', None) or []:
            yield from _module_level(handler.body)
        for case in getattr(node, 'cases', None) or []:
            yield from _module_level(case.body)


class ModuleLevelWalkTests(unittest.TestCase):
    def test_imports_in_try_and_if_are_module_level_but_not_in_functions(self):
        tree = ast.parse('try:\n    import a\nexcept ImportError:\n    import b\nif X:\n    from c import d\nelse:\n    import e\n'
                         'with f:\n    import g\ndef h():\n    import i\nclass J:\n    import k\n')
        names = [alias.name for node in _module_level(tree.body) if isinstance(node, (ast.Import, ast.ImportFrom))
                 for alias in node.names]
        self.assertEqual(names, ['a', 'b', 'd', 'e', 'g'])


if __name__ == '__main__':
    unittest.main()
