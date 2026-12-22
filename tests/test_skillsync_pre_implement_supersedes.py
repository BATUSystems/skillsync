"""CORE-2110-PREIMPL-SUPERSEDE P1: the line `Zastępuje:`/`Supersedes:` of a `pre-implement*.md` report takes the named report out of the worst verdict.
K1 (a READY report that supersedes a NEEDS_CHANGES one clears the warning), K2 (no line: as before), K3 (ignored targets), K4 (cycles, chains),
K5 (a superseding report still warns), K6 (both languages, markdown marks)."""
import os
import unittest

from tests import test_skillsync_pre_implement as base
from tests.layers_helpers import needs_os_symlinks  # noqa: E402
from skillsync_workflow.status import unsuperseded_reports

RISKY = base.RISKY


def rows(*items):
    return [(name, verdict, list(targets)) for name, verdict, targets in items]


def counted(*items):
    return [name for name, _, _ in unsuperseded_reports(rows(*items))]


class TheRules(unittest.TestCase):
    def test_without_lines_every_report_counts(self):
        self.assertEqual(counted(('a', 'READY', []), ('b', 'BLOCKED', [])), ['a', 'b'])

    def test_a_named_report_does_not_count(self):
        self.assertEqual(counted(('a', 'NEEDS_CHANGES', []), ('b', 'READY', ['a'])), ['b'])

    def test_a_chain_leaves_the_first_only(self):
        self.assertEqual(counted(('a', 'READY', ['b']), ('b', 'READY', ['c']), ('c', 'BLOCKED', [])), ['a'])

    def test_one_line_per_report_and_several_lines(self):
        self.assertEqual(counted(('a', 'BLOCKED', []), ('b', 'NEEDS_CHANGES', []), ('c', 'READY', ['a', 'b'])), ['c'])

    def test_a_report_that_names_itself_or_a_missing_one_changes_nothing(self):
        self.assertEqual(counted(('a', 'READY', ['a', 'missing'])), ['a'])

    def test_a_cycle_of_two_is_ignored(self):
        self.assertEqual(counted(('a', 'READY', ['b']), ('b', 'BLOCKED', ['a'])), ['a', 'b'])

    def test_a_cycle_of_three_is_ignored(self):
        self.assertEqual(counted(('a', 'READY', ['b']), ('b', 'READY', ['c']), ('c', 'BLOCKED', ['a'])), ['a', 'b', 'c'])

    def test_an_edge_into_a_cycle_still_counts(self):
        self.assertEqual(counted(('a', 'READY', ['b']), ('b', 'READY', ['a']), ('c', 'READY', ['a'])), ['b', 'c'])

    def test_the_list_is_never_empty_for_graphs_of_several_nodes(self):
        import itertools
        names = ['a', 'b', 'c', 'd']
        pairs = [(x, y) for x in names for y in names]
        for mask in range(0, 1 << len(pairs), 997):   # a spread of graphs, cycles and self-loops among them
            edges = {name: [y for (x, y), bit in zip(pairs, itertools.count()) if x == name and mask >> bit & 1] for name in names}
            self.assertTrue(unsuperseded_reports(rows(*[(name, 'READY', edges[name]) for name in names])), edges)

    def test_a_report_that_supersedes_stays_in(self):
        self.assertEqual(counted(('a', 'BLOCKED', []), ('b', 'NEEDS_CHANGES', ['a'])), ['b'])


class OnDisk(base.PreImplementFixture):
    def setUp(self):
        super().setUp()
        self.doc('docs/specs/s.md', RISKY)
        self.plan_with()

    def test_ready_that_supersedes_clears_the_warning(self):
        self.report_file('R-1', 'pre-implement.md', 'Werdykt: NEEDS_CHANGES\n')
        self.report_file('R-1', 'pre-implement-2.md', 'Werdykt: READY\nZastępuje: pre-implement.md\n')
        pre = self.pre()
        self.assertEqual((pre['verdict'], pre['report'], pre['warning']), ('READY', '.skillsync/runs/R-1/pre-implement-2.md', None))

    def test_without_the_line_the_old_report_still_warns(self):
        self.report_file('R-1', 'pre-implement.md', 'Werdykt: NEEDS_CHANGES\n')
        self.report_file('R-1', 'pre-implement-2.md', 'Werdykt: READY\n')
        self.assertEqual(self.pre()['verdict'], 'NEEDS_CHANGES')
        self.assertIn('NEEDS_CHANGES', self.pre()['warning'])

    def test_both_languages_and_markdown_marks(self):
        for line in ('Zastępuje: pre-implement.md', 'Supersedes: pre-implement.md', '**Zastępuje:** pre-implement.md', '**Supersedes:** `pre-implement.md`',
                     '_Zastępuje:_ pre-implement.md'):
            with self.subTest(line=line):
                self.report_file('R-1', 'pre-implement.md', 'Werdykt: BLOCKED\n')
                self.report_file('R-1', 'pre-implement-2.md', f'Verdict: READY\n\n{line}\n')
                self.assertEqual(self.pre()['verdict'], 'READY')

    def test_a_superseding_report_with_needs_changes_still_warns(self):
        self.report_file('R-1', 'pre-implement.md', 'Werdykt: BLOCKED\n')
        self.report_file('R-1', 'pre-implement-2.md', 'Werdykt: NEEDS_CHANGES\nZastępuje: pre-implement.md\n')
        pre = self.pre()
        self.assertEqual((pre['verdict'], pre['report']), ('NEEDS_CHANGES', '.skillsync/runs/R-1/pre-implement-2.md'))
        self.assertIsNotNone(pre['warning'])

    def test_ignored_targets(self):
        self.report_file('R-1', 'pre-implement.md', 'Werdykt: NEEDS_CHANGES\n')
        for target in ('../R-2/pre-implement.md', 'sub/pre-implement.md', 'sub\\pre-implement.md', 'readiness.md', 'pre-implement', 'pre-implement-x.md',
                       'pre-implement..md', 'pre-implement.md extra', ''):
            with self.subTest(target=target):
                self.report_file('R-1', 'pre-implement-2.md', f'Werdykt: READY\nZastępuje: {target}\n')
                self.assertEqual(self.pre()['verdict'], 'NEEDS_CHANGES')

    def test_a_real_report_with_an_odd_name_is_not_a_target(self):
        self.report_file('R-1', 'pre-implement..md', 'Werdykt: NEEDS_CHANGES\n')
        self.report_file('R-1', 'pre-implement-2.md', 'Werdykt: READY\nZastępuje: pre-implement..md\n')
        self.assertEqual(self.pre()['verdict'], 'NEEDS_CHANGES')

    def test_the_twentieth_non_empty_line_is_read_and_the_twenty_first_is_not(self):
        for place, expected in ((20, 'READY'), (21, 'NEEDS_CHANGES')):
            with self.subTest(place=place):
                self.report_file('R-1', 'pre-implement.md', 'Werdykt: NEEDS_CHANGES\n')
                lines = ['Werdykt: READY'] + [f'linia {i}\n\n' for i in range(place - 2)] + ['Zastępuje: pre-implement.md']
                self.report_file('R-1', 'pre-implement-2.md', '\n'.join(lines) + '\n')
                self.assertEqual(self.pre()['verdict'], expected)

    def test_a_target_without_a_valid_verdict_is_ignored(self):
        self.report_file('R-1', 'pre-implement.md', 'bez werdyktu\n')
        self.report_file('R-1', 'pre-implement-2.md', 'Werdykt: READY\nZastępuje: pre-implement.md\n')
        self.assertEqual(self.pre()['verdict'], 'READY')   # the target is no report at all, nothing to take out

    def test_the_line_after_the_first_twenty_lines_is_not_read(self):
        self.report_file('R-1', 'pre-implement.md', 'Werdykt: NEEDS_CHANGES\n')
        body = 'Werdykt: READY\n' + ''.join(f'linia {i}\n' for i in range(25)) + 'Zastępuje: pre-implement.md\n'
        self.report_file('R-1', 'pre-implement-2.md', body)
        self.assertEqual(self.pre()['verdict'], 'NEEDS_CHANGES')

    def test_a_cycle_does_not_clear_the_warning(self):
        self.report_file('R-1', 'pre-implement.md', 'Werdykt: NEEDS_CHANGES\nZastępuje: pre-implement-2.md\n')
        self.report_file('R-1', 'pre-implement-2.md', 'Werdykt: READY\nZastępuje: pre-implement.md\n')
        self.assertEqual(self.pre()['verdict'], 'NEEDS_CHANGES')

    def test_the_line_of_the_first_row_is_the_verdict_not_a_target(self):
        self.report_file('R-1', 'pre-implement.md', 'Zastępuje: pre-implement-2.md\nWerdykt: NEEDS_CHANGES\n')   # no verdict on the first line: not a report
        self.report_file('R-1', 'pre-implement-2.md', 'Werdykt: READY\n')
        self.assertEqual(self.pre()['verdict'], 'READY')

    def test_the_json_fields_are_the_same_as_before(self):
        self.report_file('R-1', 'pre-implement.md', 'Werdykt: NEEDS_CHANGES\n')
        self.report_file('R-1', 'pre-implement-2.md', 'Werdykt: READY\nZastępuje: pre-implement.md\n')
        self.assertEqual(sorted(self.pre()), ['report', 'required', 'run', 'sections', 'verdict', 'warning'])

    @needs_os_symlinks
    def test_a_symlinked_target_does_not_count_as_a_report(self):
        outside = self.base / 'out.md'
        outside.write_text('Werdykt: NEEDS_CHANGES\n')
        run = self.root / '.skillsync/runs/R-1'
        run.mkdir(parents=True, exist_ok=True)
        os.symlink(outside, run / 'pre-implement.md')
        self.report_file('R-1', 'pre-implement-2.md', 'Werdykt: READY\nZastępuje: pre-implement.md\n')
        self.assertEqual(self.pre()['verdict'], 'READY')


class TheWarningSaysHowToClearIt(unittest.TestCase):
    def test_both_languages_name_the_line_and_the_old_report(self):
        from skillsync_workflow import i18n
        pl = i18n.t('pl', 'srv.status.preVerdict', verdict='NEEDS_CHANGES', report='r/pre-implement.md')
        en = i18n.t('en', 'srv.status.preVerdict', verdict='NEEDS_CHANGES', report='r/pre-implement.md')
        self.assertIn('Zastępuje:', pl)
        self.assertIn('Supersedes:', en)
        for text in (pl, en):
            self.assertIn('r/pre-implement.md', text)
            self.assertNotIn('<', text)
            self.assertNotIn('>', text)


if __name__ == '__main__':
    unittest.main()
