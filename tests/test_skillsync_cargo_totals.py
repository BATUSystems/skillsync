"""CORE-2110-CARGO-COUNTS C2: the reader of the summaries (`quality._test_counts`, `test_run._failure_count`) sums every `test result:` line of `cargo test`
(one per test binary and one for the doc-tests) instead of taking the first `N passed` of the output; the shape of the output decides, not the tool.
The commands are synthetic `python3 -c` scripts that print what cargo prints; the real CLI and recorder decide the status."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import adapter_replay as ar  # noqa: E402
from test_skillsync_test_run import Base  # noqa: E402

from skillsync_workflow import quality  # noqa: E402
from skillsync_workflow.testing import test_run  # noqa: E402


def result(passed, failed=0, ignored=0, ok=None):
    word = 'ok' if (failed == 0 if ok is None else ok) else 'FAILED'
    return f'test result: {word}. {passed} passed; {failed} failed; {ignored} ignored; 0 measured; 0 filtered out; finished in 0.00s'


def output(*rows):
    parts = []
    for index, row in enumerate(rows):
        parts += [f'     Running unittests src/bin{index}.rs', f'running {row[0]} tests', result(*row)]
    return '\n'.join(parts) + '\n'


class TheReaders(unittest.TestCase):
    def test_every_binary_counts_whatever_its_place(self):
        for rows, expected in (([(0,), (5,), (20,)], (25, 0)), ([(5,), (20,), (0,)], (25, 0)), ([(0,), (0,), (0,)], (0, 0)), ([(3, 0, 2), (4, 0, 1)], (7, 3))):
            with self.subTest(rows=rows):
                self.assertEqual(quality._test_counts(output(*rows)), expected)

    def test_a_failed_binary_counts_its_failures_as_run(self):
        text = output((3, 2, 1), (4,))
        self.assertEqual(quality._test_counts(text), (9, 1))   # 3 + 2 + 4 ran, 1 ignored
        self.assertEqual(test_run._failure_count(text), 2)

    def test_failures_of_a_later_binary_are_read_too(self):
        self.assertEqual(test_run._failure_count(output((5,), (1, 3))), 3)

    def test_a_colour_sequence_around_the_word_is_allowed(self):
        text = 'test result: \x1b[32mok\x1b[0m. 4 passed; 0 failed; 1 ignored; 0 measured\ntest result: \x1b[31mFAILED\x1b[0m. 1 passed; 2 failed; 0 ignored; 0 measured\n'
        self.assertEqual(quality._test_counts(text), (7, 1))

    def test_a_line_that_does_not_start_the_line_is_not_a_summary(self):
        for text in ('log: test result: ok. 9 passed; 0 failed; 0 ignored\n', '  test result: ok. 9 passed; 0 failed; 0 ignored\n'):
            self.assertIsNone(quality._cargo_totals(text))   # read by the general `N passed` as before, not as a cargo summary

    def test_the_other_tools_are_read_as_before(self):
        self.assertEqual(quality._test_counts('3 passed, 1 skipped in 0.2s\n'), (3, 1))
        self.assertEqual(quality._test_counts('Ran 4 tests in 0.1s\n\nOK\n'), (4, 0))
        self.assertEqual(test_run._failure_count('FAILED (failures=2, errors=1)\n'), 3)
        self.assertEqual(test_run._failure_count('3 failed, 5 passed in 2s\n'), 3)

    def test_no_cargo_line_means_none(self):
        self.assertIsNone(quality._cargo_totals('running 3 tests\nall fine\n'))


# Recorded workspaces (cargo / rustc 1.97.1): four binaries with 0+2+3+1 and 1+2+3+0 tests, and the same workspace with `-- -q` (no names of tests)
WORKSPACES = ('rust-workspace-first-empty.jsonl', 'rust-workspace-last-empty.jsonl', 'rust-workspace-quiet.jsonl')


def recorded(name):
    """`(command, text)` of a recorded run: every chunk in the order read, stdout and stderr merged (the cargo adapter does not depend on the stream)."""
    meta, chunks = ar.load(name)
    return meta['command'], ''.join(chunk['data'] for chunk in chunks)


def header(label, digest):
    return f'     Running tests/{label}.rs (/x/deps/{label}-{digest})\n'


class OneRuleForTheAdapterAndTheReader(unittest.TestCase):
    """The adapter (`rust.py` SUMMARY) and the reader of the output (`quality._CARGO_RESULT`) read the same `test result:` lines to the same sums."""

    def adapter_sums(self, text, argv=('cargo', 'test')):
        adapter = ar.replay('cargo-test', ar.chunks_from_text(text, size=13), argv=list(argv), tool='cargo', exit_code=0)[1]
        return tuple(sum(column) for column in zip(*adapter.summaries)) if adapter.summaries else None

    def test_the_recorded_workspaces(self):
        for name in WORKSPACES:
            with self.subTest(fixture=name):
                argv, text = recorded(name)
                self.assertEqual(quality._cargo_totals(text), (6, 0, 0))
                self.assertEqual(self.adapter_sums(text, argv), quality._cargo_totals(text))
                self.assertEqual(quality._test_counts(text), (6, 0))

    def test_failed_ignored_and_coloured_summaries(self):
        texts = (header('a', '0123456789abcdef') + 'test x ... ok\ntest y ... FAILED\ntest z ... ignored\n' + result(1, 1, 1) + '\n',
                 header('a', '0123456789abcdef') + 'test x ... ok\ntest result: \x1b[32mok\x1b[0m. 1 passed; 0 failed; 2 ignored; 0 measured; 0 filtered out\n'
                 + header('b', 'fedcba9876543210') + 'test result: \x1b[31mFAILED\x1b[0m. 3 passed; 4 failed; 0 ignored; 0 measured; 0 filtered out\n')
        for text in texts:
            with self.subTest(text=text[-60:]):
                self.assertIsNotNone(quality._cargo_totals(text))
                self.assertEqual(self.adapter_sums(text), quality._cargo_totals(text))


def script(text, code=0):
    return f"import sys; sys.stdout.write({text!r}); sys.exit({code})"


class Runs(Base):
    def run_text(self, text, code=0, *extra):
        done = self.run_cli('--step', 'F1.1', *extra, '--', sys.executable, '-c', script(text, code))
        return done, self.attempt(n=1)

    def test_the_first_binary_without_tests_does_not_give_zero(self):
        done, state = self.run_text(output((0,), (5,), (20,)))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual((state.end['status'], state.counts['total'], state.counts['passed']), ('PASS', 25, 25), state.end)

    def test_the_last_binary_without_tests_does_not_give_a_short_sum(self):
        done, state = self.run_text(output((5,), (20,), (0,)))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual((state.end['status'], state.counts['total']), ('PASS', 25))

    def test_a_failing_workspace_is_a_fail_with_the_summed_counters(self):
        done, state = self.run_text(output((0,), (3, 2, 0), (4,)), code=101)
        self.assertEqual(done.returncode, 101)   # the exit code of the command
        self.assertEqual((state.end['status'], state.counts['total'], state.counts['passed'], state.counts['failed']), ('FAIL', 9, 7, 2), state.end)

    def test_ignored_tests_are_skipped_ones(self):
        done, state = self.run_text(output((3, 0, 2)), 0, '--allow-skips')
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual((state.counts['total'], state.counts['skipped']), (5, 2))

    def test_the_lines_format_reads_the_same_output(self):
        done, state = self.run_text(output((0,), (5,)), 0, '--format', 'lines')
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(state.counts['total'], 5, state.end)

    def test_mixed_output_counts_the_cargo_summaries(self):
        # a script that runs pytest and then cargo test: the cargo summaries win over the first `N passed` (quality._test_counts)
        text = '==== 3 passed, 1 skipped in 0.20s ====\n' + output((0,), (5,))
        self.assertEqual(quality._test_counts(text), (5, 0))
        done, state = self.run_text(text)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual((state.end['status'], state.counts['total'], state.counts['skipped']), ('PASS', 5, 0), state.end)

    def test_coloured_summaries_through_the_cli(self):
        text = ('test result: \x1b[32mok\x1b[0m. 0 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out\n'
                'test result: \x1b[32mok\x1b[0m. 4 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out\n')
        done, state = self.run_text(text)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual((state.end['status'], state.counts['total'], state.counts['passed']), ('PASS', 4, 4), state.end)

    # CORE-2110-CARGO-COUNTS C4: the recorded workspaces through the real CLI and recorder, with the adapter named as for a script (`--format cargo-test`)
    def replay_run(self, n, name, *extra):
        _, text = recorded(name)
        done = self.run_cli('--step', 'F1.1', '--format', 'cargo-test', *extra, '--', sys.executable, '-c', script(text, 0))
        return done, self.attempt(n=n)

    def test_a_complete_recorded_workspace_is_counted_by_the_adapter(self):
        for n, name in enumerate(WORKSPACES[:2], 1):
            with self.subTest(fixture=name):
                done, state = self.replay_run(n, name)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                self.assertEqual((state.end['status'], state.end['source'], state.counts['total'], state.counts['passed']), ('PASS', 'adapter', 6, 6), state.end)

    def test_a_quiet_recorded_workspace_is_counted_by_the_summaries(self):
        done, state = self.replay_run(1, WORKSPACES[2])
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual((state.end['status'], state.end['source'], state.counts['total'], state.counts['passed']), ('PASS', 'regex', 6, 6), state.end)

    def test_three_binaries_with_one_label_and_one_test_name(self):
        # two crates with tests/integration.rs and a third binary of that label: the third `works` has no id of its own, so the stream is not
        # complete and the counters come from the summaries (3), not from the two ids the adapter could keep apart
        text = ''.join(header('integration', digest) + 'test works ... ok\n' + result(1) + '\n'
                       for digest in ('0123456789abcdef', 'fedcba9876543210', '00112233445566aa'))
        rec, adapter, _, complete = ar.replay('cargo-test', ar.chunks_from_text(text, size=9), argv=['cargo', 'test'], tool='cargo', exit_code=0)
        self.assertFalse(complete)
        self.assertEqual(adapter.summaries, [(1, 0, 0)] * 3)
        done, state = self.run_text(text, 0, '--format', 'cargo-test')
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual((state.end['status'], state.end['source'], state.counts['total']), ('PASS', 'regex', 3), state.end)

    # C2b: a failed binary behind exit code 0 (`cargo test || true`, a wrapper) is not a PASS on any path that reads the summaries
    HIDDEN = (('auto', ()), ('lines', ('--format', 'lines')), ('cargo-test quiet', ('--format', 'cargo-test')))

    def nth_run(self, n, text, *extra):   # one step, attempts 1, 2, 3 of the paths in order
        done = self.run_cli('--step', 'F1.1', *extra, '--', sys.executable, '-c', script(text, 0))
        return done, self.attempt(n=n)

    def test_a_failed_summary_behind_exit_0_blocks_on_every_summary_path(self):
        for n, (label, extra) in enumerate(self.HIDDEN, 1):
            with self.subTest(path=label):
                done, state = self.nth_run(n, output((0,), (3, 2, 0), (4,)), *extra)
                self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
                self.assertEqual((state.end['status'], state.counts['failed'], state.counts['passed']), ('BLOCKED', 2, 7), state.end)
                self.assertIn('the exit code is 0 but the output reports 2 failed tests', state.end['reason'])

    def test_a_clean_workspace_behind_exit_0_still_passes(self):
        for n, (label, extra) in enumerate(self.HIDDEN, 1):
            with self.subTest(path=label):
                done, state = self.nth_run(n, output((0,), (5,), (20,)), *extra)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                self.assertEqual((state.end['status'], state.counts['total'], state.counts['failed']), ('PASS', 25, 0), state.end)


if __name__ == '__main__':
    unittest.main()
