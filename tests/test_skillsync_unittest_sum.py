"""CORE-2110-UNITTEST-SUM: several modules run one after another in one command print several unittest blocks (`Ran N tests` and one `OK (...)` / `FAILED (...)`
line each). The readers of the summaries (`quality._test_counts`, `test_run._failure_count`, `test_run._hidden_failures`) sum the blocks instead of reading the first one only
(an earlier release recorded 22 and 2 tests of runs of 1203 and 418). Synthetic outputs; the replay of a whole run goes through the real recorder."""
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from skillsync_workflow import quality  # noqa: E402
from skillsync_workflow.testing import test_run  # noqa: E402


def block(ran, end='OK', verbose=()):
    lines = list(verbose) + ['', '-' * 70, f'Ran {ran} test{"" if ran == 1 else "s"} in 0.123s', '', end, '']
    return '\n'.join(lines)


class TheBlocksAreSummed(unittest.TestCase):
    def test_a_single_block_reads_as_before(self):
        for text, expected in ((block(4), (4, 0)), (block(1), (1, 0)), (block(2, 'OK (skipped=2)'), (0, 2)), (block(7, 'OK (skipped=3)'), (4, 3)),
                               (block(5, 'FAILED (failures=1, skipped=2)'), (3, 2)), ('Ran 0 tests\nOK', (0, 0))):
            with self.subTest(text=text):
                self.assertEqual(quality._test_counts(text), expected)

    def test_glued_blocks_without_skips(self):
        self.assertEqual(quality._test_counts(block(12) + block(30) + block(1)), (43, 0))

    def test_glued_blocks_with_skips_in_the_first_and_in_a_later_one(self):
        self.assertEqual(quality._test_counts(block(22, 'OK (skipped=18)') + block(1181) + block(5, 'OK (skipped=2)')), (1188, 20))

    def test_a_failed_block_among_the_others_counts_its_skips(self):
        self.assertEqual(quality._test_counts(block(10) + block(6, 'FAILED (failures=2, errors=1, skipped=1)') + block(4, 'OK (skipped=4)')), (15, 5))

    def test_the_text_of_a_verbose_line_is_not_a_summary(self):
        verbose = ["test_a (m.C.test_a) ... skipped 'skipped=7 on this system'", 'test_b (m.C.test_b) ... ok', 'Ran 99 tests are a docstring line ... ok']
        self.assertEqual(quality._test_counts(block(3, 'OK (skipped=1)', verbose)), (2, 1))
        self.assertEqual(quality._test_counts(block(3, 'OK', verbose) + block(2)), (5, 0))

    def test_the_two_runs_of_the_report_are_read_whole(self):
        # the shapes of the records: 30 modules and 17 modules, 1203 and 418 tests
        first = ''.join(block(n, 'OK (skipped=18)' if i == 0 else 'OK') for i, n in enumerate([22] + [41] * 28 + [32]))
        self.assertEqual(sum(int(n) for n in re.findall(r'Ran (\d+) test', first)), 22 + 41 * 28 + 32)
        run, skipped = quality._test_counts(first)
        self.assertEqual((run + skipped, skipped), (22 + 41 * 28 + 32, 18))

    def test_the_other_tools_are_read_as_before(self):
        self.assertEqual(quality._test_counts('3 passed, 1 skipped in 0.2s\n'), (3, 1))
        self.assertEqual(quality._unittest_totals('3 passed in 1s\n'), None)


class TheFailuresAreSummed(unittest.TestCase):
    def test_failure_count_sums_the_blocks(self):
        text = block(5, 'FAILED (failures=2, errors=1)') + block(3) + block(4, 'FAILED (failures=1)')
        self.assertEqual(test_run._failure_count(text), 4)

    def test_failure_count_of_a_single_block(self):
        self.assertEqual(test_run._failure_count('FAILED (failures=2, errors=1)\n'), 3)
        self.assertEqual(test_run._failure_count('3 failed, 5 passed in 2s\n'), 3)

    def test_a_verbose_line_with_failed_in_its_text_is_not_a_summary(self):
        self.assertEqual(test_run._failure_count("test_x (m.C) ... FAILED (failures=9 in a docstring)\n"), 0)

    def test_hidden_failures_sum_the_unittest_blocks(self):
        text = block(5, 'FAILED (failures=2)') + block(3) + block(4, 'FAILED (errors=1)')
        self.assertEqual(test_run._hidden_failures(text), 3)
        self.assertEqual(test_run._hidden_failures(block(5, 'FAILED (failures=2, errors=1)')), 3)
        self.assertEqual(test_run._hidden_failures(block(5)), 0)

    def test_hidden_failures_sum_the_pytest_summaries(self):
        text = '=== 2 failed, 5 passed in 1.0s ===\n=== 1 failed, 9 passed in 2.0s ===\n'
        self.assertEqual(test_run._hidden_failures(text), 3)
        self.assertEqual(test_run._hidden_failures('=== 4 passed in 1.0s ===\n'), 0)


if __name__ == '__main__':
    unittest.main()
