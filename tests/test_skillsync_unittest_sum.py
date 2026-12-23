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

    def test_a_windows_console_and_a_coloured_closing_line_are_read(self):
        crlf = 'Ran 4 tests in 0.1s\r\n\r\nOK (skipped=1)\r\n' + 'Ran 2 tests in 0.1s\r\n\r\nOK\r\n'
        self.assertEqual(quality._test_counts(crlf), (5, 1))
        coloured = 'Ran 3 tests in 0.1s\n\n\x1b[32mOK\x1b[0m (\x1b[33mskipped=1\x1b[0m)\nRan 2 tests in 0.1s\n\n\x1b[31mFAILED\x1b[0m (\x1b[31mfailures=1\x1b[0m, \x1b[33mskipped=2\x1b[0m)\n'
        self.assertEqual(quality._test_counts(coloured), (2, 3))
        self.assertEqual(test_run._failure_count(coloured), 1)

    def test_a_suffix_after_the_seconds_does_not_hide_the_block(self):
        self.assertEqual(quality._test_counts('Ran 4 tests in 0.1s (3.13)\nOK\n'), (4, 0))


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

    def test_expected_failures_are_no_failures_and_unexpected_successes_are(self):
        self.assertEqual(test_run._failure_count('FAILED (errors=1, expected failures=2)\n'), 1)
        self.assertEqual(test_run._hidden_failures(block(3, 'FAILED (errors=1, expected failures=2)')), 1)
        self.assertEqual(test_run._hidden_failures(block(3, 'FAILED (unexpected successes=1)') + block(2)), 1)
        self.assertEqual(test_run._hidden_failures(block(3, 'OK (expected failures=2)')), 0)

    def test_a_coloured_failed_line_is_read_by_the_hidden_failures_and_the_failure_count(self):
        text = block(3, '\x1b[31mFAILED\x1b[0m (\x1b[31mfailures=2\x1b[0m)')
        self.assertEqual(test_run._hidden_failures(text), 2)
        self.assertEqual(test_run._failure_count(text), 2)

    def test_two_tools_in_one_output_take_the_larger_count(self):
        text = block(5, 'FAILED (failures=2)') + '=== 3 failed, 5 passed in 1.0s ===\n'
        self.assertEqual(test_run._hidden_failures(text), 3)

    def test_a_repeated_summary_gives_a_larger_number_but_the_same_verdict(self):
        once = block(5, 'FAILED (failures=2)')
        self.assertEqual(test_run._hidden_failures(once + once), 4)
        self.assertGreater(test_run._hidden_failures(once), 0)


if __name__ == '__main__':
    unittest.main()
