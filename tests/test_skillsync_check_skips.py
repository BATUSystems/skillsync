"""K13: `scripts/check_skips.py` judges the skipped tests of a `unittest -v` run against `tests/skip-baseline.json`.

Contract: a skip outside the baseline is a FAIL (exit 1); a `null` baseline key is a warning (exit 0); unusable input
(bad JSON, unknown key, no results, skip count differing from the summary) is exit 2, never a silent pass.
"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / 'scripts' / 'check_skips.py'
REAL_BASELINE = ROOT / 'tests' / 'skip-baseline.json'

SYMLINKS = 'symlinks unavailable (Windows without Developer Mode)'
CHROME = 'set SKILLSYNC_E2E_CHROME to a Chrome/Chromium binary'
CATEGORIES = {'needs-symlinks': ['symlinks unavailable'], 'e2e-chrome': ['SKILLSYNC_E2E_CHROME']}
A = 'test_skillsync_a.Alpha.test_one'
B = 'test_skillsync_a.Alpha.test_two'
E2E = 'test_skillsync_prototype_e2e.PrototypeE2ETests.test_d23'


def verbose_line(test_id, outcome):
    name = test_id.rsplit('.', 1)[1]
    return f'{name} ({test_id}) ... {outcome}'


def run_log(*lines, skipped=None, ran=7):
    """A `unittest -v` log; `skipped` defaults to the number of `skipped '...'` lines."""
    count = sum('skipped \'' in line or 'skipped "' in line for line in lines) if skipped is None else skipped
    summary = 'OK' if not count else f'OK (skipped={count})'
    return '\n'.join([*lines, '', '-' * 70, f'Ran {ran} tests in 0.100s', '', summary, ''])


class CheckSkipsBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='skillsync-checkskips-'))
        self.addCleanup(__import__('shutil').rmtree, self.tmp, ignore_errors=True)

    def baseline(self, entries, key='linux/copy', **extra):
        data = {'schema_version': 1, 'categories': CATEGORIES, 'baselines': {key: entries, **extra}}
        path = self.tmp / 'baseline.json'
        path.write_text(json.dumps(data), encoding='utf-8')
        return path

    def check(self, log, baseline, *args, stdin=False):
        command = [sys.executable, str(SCRIPT), '--baseline', str(baseline), '--system', 'linux', '--mode', 'copy', *args]
        if stdin:
            return subprocess.run(command + ['-'], input=log, capture_output=True, text=True, timeout=30)
        path = self.tmp / 'run.log'
        path.write_text(log, encoding='utf-8')
        return subprocess.run(command + [str(path)], capture_output=True, text=True, timeout=30)


GIT = 'git >= 2.48 is needed for --relative-paths (found 2.47.1)'


class EnvironmentCategoryTests(CheckSkipsBase):
    """A category that depends on the machine (a tool older than needed) is allowed on every key, with no entry; everything else is judged as before."""

    def baseline_with_environment(self, entries, environment=('needs-git',), key='linux/copy'):
        data = {'schema_version': 1, 'categories': {**CATEGORIES, 'needs-git': ['git >= 2.48']}, 'environment_categories': list(environment),
                'baselines': {key: entries}}
        path = self.tmp / 'baseline-env.json'
        path.write_text(json.dumps(data), encoding='utf-8')
        return path

    def test_a_skip_of_an_environment_category_passes_without_an_entry(self):
        log = run_log(verbose_line(A, f"skipped '{GIT}'"))
        result = self.check(log, self.baseline_with_environment([]))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('environment category', result.stdout)

    def test_the_same_skip_without_the_category_declared_as_environment_fails(self):
        log = run_log(verbose_line(A, f"skipped '{GIT}'"))
        result = self.check(log, self.baseline_with_environment([], environment=()))
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)

    def test_another_skip_is_still_judged_beside_an_environment_one(self):
        log = run_log(verbose_line(A, f"skipped '{GIT}'"), verbose_line(B, f"skipped '{SYMLINKS}'"))
        result = self.check(log, self.baseline_with_environment([]))
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(f'+ {B}', result.stdout)
        self.assertNotIn(f'+ {A}', result.stdout)

    def test_an_environment_category_that_is_not_a_category_is_unusable_input(self):
        log = run_log(verbose_line(A, 'ok'))
        result = self.check(log, self.baseline_with_environment([], environment=('no-such-category',)))
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)

    def test_the_real_baseline_declares_the_git_category_as_environment(self):
        data = json.loads(REAL_BASELINE.read_text(encoding='utf-8'))
        self.assertIn('needs-git-2-48', data['environment_categories'])
        self.assertIn('needs-git-2-48', data['categories'])


class VerdictTests(CheckSkipsBase):
    def test_a_skip_listed_in_the_baseline_passes(self):
        log = run_log(verbose_line(A, 'ok'), verbose_line(B, f"skipped '{SYMLINKS}'"))
        result = self.check(log, self.baseline([{'id': B, 'category': 'needs-symlinks'}]))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('every skip is in the baseline', result.stdout)

    def test_a_skip_outside_the_baseline_fails_and_is_named(self):
        log = run_log(verbose_line(A, f"skipped '{SYMLINKS}'"), verbose_line(B, f"skipped '{SYMLINKS}'"))
        result = self.check(log, self.baseline([{'id': B, 'category': 'needs-symlinks'}]))
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(f'+ {A}', result.stdout)
        self.assertNotIn(f'+ {B}', result.stdout)

    def test_the_durations_section_of_the_log_changes_no_verdict(self):
        """CI prints the 30 slowest tests (`--durations 30`, Python 3.12+) before the summary: those lines look like `1.234s  test_x (mod.Class.test_x)`
        and must neither count as results nor hide a skip (the same verdict and the same count with and without the section)."""
        durations = ['Slowest test durations', '-' * 70, f'1.234s     {B.rsplit(".", 1)[1]} ({B})', f'0.500s     {A.rsplit(".", 1)[1]} ({A})', '']
        for lines, baseline, code in (((verbose_line(A, 'ok'), verbose_line(B, f"skipped '{SYMLINKS}'")), [{'id': B, 'category': 'needs-symlinks'}], 0),
                                      ((verbose_line(A, f"skipped '{SYMLINKS}'"), verbose_line(B, 'ok')), [{'id': B, 'category': 'needs-symlinks'}], 1)):
            plain = run_log(*lines)
            with_section = plain.replace('\n' + '-' * 70 + '\nRan', '\n' + '\n'.join(durations) + '-' * 70 + '\nRan', 1)
            self.assertIn('Slowest test durations', with_section)
            first = self.check(plain, self.baseline(baseline))
            second = self.check(with_section, self.baseline(baseline))
            self.assertEqual((first.returncode, second.returncode), (code, code), second.stdout + second.stderr)
            self.assertEqual(first.stdout, second.stdout)

    def test_an_empty_baseline_means_no_skip_is_allowed(self):
        log = run_log(verbose_line(A, f"skipped '{SYMLINKS}'"))
        self.assertEqual(self.check(log, self.baseline([])).returncode, 1)

    def test_a_run_without_skips_passes_with_any_baseline(self):
        log = run_log(verbose_line(A, 'ok'))
        self.assertEqual(self.check(log, self.baseline([])).returncode, 0)

    def test_an_allowed_test_skipped_for_another_reason_fails(self):
        log = run_log(verbose_line(A, f"skipped '{CHROME}'"))
        result = self.check(log, self.baseline([{'id': A, 'category': 'needs-symlinks'}]))
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn('another reason', result.stdout)
        self.assertIn(CHROME, result.stdout)

    def test_a_baseline_entry_that_did_not_skip_is_only_information(self):
        log = run_log(verbose_line(A, 'ok'))
        result = self.check(log, self.baseline([{'id': B, 'category': 'needs-symlinks'}]))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('not skipped in this run', result.stdout)

    def test_the_log_may_come_from_stdin(self):
        log = run_log(verbose_line(A, f"skipped '{SYMLINKS}'"))
        self.assertEqual(self.check(log, self.baseline([]), stdin=True).returncode, 1)
        self.assertEqual(self.check(log, self.baseline([{'id': A, 'category': 'needs-symlinks'}]), stdin=True).returncode, 0)


class PartialRunTests(CheckSkipsBase):
    """A shard or a selected set of modules (CI): entries of the baseline that are not met are no failure; a new skip still is."""

    def test_a_partial_log_without_most_baseline_entries_passes_and_counts_them(self):
        log = run_log(verbose_line(A, 'ok'))
        baseline = self.baseline([{'id': B, 'category': 'needs-symlinks'}, {'id': CHROME_ID, 'category': 'e2e-chrome'}])
        for args in ((), ('--partial',)):
            result = self.check(log, baseline, *args)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        partial = self.check(log, baseline, '--partial')
        self.assertIn('partial run: 2 baseline entries not met', partial.stdout)
        self.assertNotIn(f'- {B}', partial.stdout)

    def test_a_new_skip_fails_in_a_partial_run(self):
        log = run_log(verbose_line(A, f"skipped '{SYMLINKS}'"))
        result = self.check(log, self.baseline([{'id': B, 'category': 'needs-symlinks'}]), '--partial')
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(f'+ {A}', result.stdout)

    def test_a_skip_for_another_reason_fails_in_a_partial_run(self):
        log = run_log(verbose_line(B, f"skipped '{CHROME}'"))
        result = self.check(log, self.baseline([{'id': B, 'category': 'needs-symlinks'}]), '--partial')
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)

    def test_a_log_without_a_summary_is_still_unusable_in_a_partial_run(self):
        result = self.check('test_a (x.Y) ... ok\n', self.baseline([]), '--partial')
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)


CHROME_ID = 'test_skillsync_c.Gamma.test_chrome'


class NullBaselineTests(CheckSkipsBase):
    def test_a_null_key_warns_and_exits_zero_even_with_skips(self):
        log = run_log(verbose_line(A, f"skipped '{SYMLINKS}'"))
        result = self.check(log, self.baseline(None))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('[warn]', result.stdout)
        self.assertIn('NOT enforced', result.stdout)
        self.assertIn(A, result.stdout)

    def test_only_the_selected_key_decides(self):
        log = run_log(verbose_line(A, f"skipped '{SYMLINKS}'"))
        baseline = self.baseline([], key='linux/copy', **{'ubuntu-latest/copy': None})
        self.assertEqual(self.check(log, baseline).returncode, 1)                           # measured key: enforced
        result = self.check(log, baseline, '--system', 'ubuntu-latest')                      # null key: warning only
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_a_key_that_is_absent_is_not_the_same_as_null(self):
        log = run_log(verbose_line(A, 'ok'))
        result = self.check(log, self.baseline([]), '--system', 'windows-latest')
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn('no baseline key "windows-latest/copy"', result.stderr)


class UnusableInputTests(CheckSkipsBase):
    def test_a_baseline_that_is_not_json_is_an_error(self):
        path = self.tmp / 'bad.json'
        path.write_text('{ "baselines": ', encoding='utf-8')
        result = self.check(run_log(verbose_line(A, 'ok')), path)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn('not JSON', result.stderr)

    def test_a_baseline_without_the_baselines_object_is_an_error(self):
        path = self.tmp / 'shape.json'
        path.write_text(json.dumps({'linux/copy': []}), encoding='utf-8')
        self.assertEqual(self.check(run_log(verbose_line(A, 'ok')), path).returncode, 2)

    def test_a_missing_baseline_file_is_an_error(self):
        result = self.check(run_log(verbose_line(A, 'ok')), self.tmp / 'missing.json')
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)

    def test_an_entry_without_a_category_is_an_error(self):
        result = self.check(run_log(verbose_line(A, 'ok')), self.baseline([{'id': A}]))
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)

    def test_a_duplicated_id_in_the_baseline_is_an_error(self):
        entry = {'id': A, 'category': 'needs-symlinks'}
        self.assertEqual(self.check(run_log(verbose_line(A, 'ok')), self.baseline([entry, entry])).returncode, 2)

    def test_zero_collected_tests_is_not_a_pass(self):
        result = self.check('Ran 0 tests in 0.000s\n\nNO TESTS RAN\n', self.baseline([]))
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn('zero collected tests', result.stderr)

    def test_a_log_without_any_unittest_output_is_an_error(self):
        self.assertEqual(self.check('hello\n', self.baseline([])).returncode, 2)

    def test_a_skip_count_that_differs_from_the_summary_is_an_error(self):
        log = run_log(verbose_line(A, f"skipped '{SYMLINKS}'"), skipped=2)
        result = self.check(log, self.baseline([{'id': A, 'category': 'needs-symlinks'}]))
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn('skipped=2', result.stderr)

    def test_a_log_cut_before_the_summary_is_an_error(self):
        log = verbose_line(A, f"skipped '{SYMLINKS}'") + '\n----\nRan 3 tests in 0.1s\n'
        self.assertEqual(self.check(log, self.baseline([])).returncode, 2)


class LogFormatTests(CheckSkipsBase):
    def test_a_docstring_test_prints_its_result_on_the_next_line(self):
        log = run_log(f'test_d23 ({E2E})', f"Scenarios of d23.mjs ... skipped '{CHROME}'")
        result = self.check(log, self.baseline([{'id': E2E, 'category': 'e2e-chrome'}]))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        outside = self.check(log, self.baseline([]))
        self.assertEqual(outside.returncode, 1)
        self.assertIn(f'+ {E2E}', outside.stdout)

    def test_stderr_noise_between_the_name_and_the_result_is_tolerated(self):
        log = run_log(f'test_one ({A}) ... [warn] something on stderr', f"skipped '{SYMLINKS}'")
        result = self.check(log, self.baseline([{'id': A, 'category': 'needs-symlinks'}]))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.check(log, self.baseline([])).returncode, 1)

    def test_the_tests_package_prefix_is_ignored(self):
        log = run_log(verbose_line('tests.' + A, f"skipped '{SYMLINKS}'"))
        self.assertEqual(self.check(log, self.baseline([{'id': A, 'category': 'needs-symlinks'}])).returncode, 0)

    def test_a_test_name_containing_skipped_is_not_a_skip(self):
        log = run_log(verbose_line('test_skillsync_a.Alpha.test_x_is_skipped_quietly', 'ok'))
        self.assertEqual(self.check(log, self.baseline([])).returncode, 0)

    def test_setupclass_skip_is_its_own_entry_not_the_previous_test(self):
        log = run_log(verbose_line(A, 'ok'), f"setUpClass (test_skillsync_a.Beta) ... skipped '{SYMLINKS}'")
        key = 'setUpClass:test_skillsync_a.Beta'
        listed = self.check(log, self.baseline([{'id': key, 'category': 'needs-symlinks'}]))
        self.assertEqual(listed.returncode, 0, listed.stdout + listed.stderr)
        outside = self.check(log, self.baseline([{'id': A, 'category': 'needs-symlinks'}]))
        self.assertEqual(outside.returncode, 1, outside.stdout + outside.stderr)
        self.assertIn(f'+ {key}', outside.stdout)
        self.assertNotIn(f'+ {A}', outside.stdout)

    def test_setupmodule_skip_is_its_own_entry(self):
        log = run_log(verbose_line(A, 'ok'), f"setUpModule (test_skillsync_b) ... skipped '{SYMLINKS}'")
        result = self.check(log, self.baseline([]))
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn('+ setUpModule:test_skillsync_b', result.stdout)

    def test_a_reason_with_an_apostrophe_is_printed_by_unittest_in_double_quotes(self):
        reason = "environment doesn't allow it"
        log = run_log(verbose_line(A, f'skipped "{reason}"'), f'test_d23 ({E2E})', f'Scenarios ... skipped "{reason}"')
        baseline = self.baseline([{'id': A, 'category': 'x'}, {'id': E2E, 'category': 'x'}])
        data = json.loads(baseline.read_text())
        data['categories'] = {'x': ["doesn't"]}
        baseline.write_text(json.dumps(data), encoding='utf-8')
        result = self.check(log, baseline)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.check(log, self.baseline([])).returncode, 1)

    def test_emit_prints_the_entries_of_the_run_with_their_category(self):
        log = run_log(verbose_line(B, f"skipped '{SYMLINKS}'"), f'test_d23 ({E2E})', f"Scenarios ... skipped '{CHROME}'")
        result = self.check(log, self.baseline([]), '--emit')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout), [{'id': B, 'category': 'needs-symlinks'},
                                                     {'id': E2E, 'category': 'e2e-chrome'}])


class RealBaselineTests(unittest.TestCase):
    """The committed baseline is usable by the script and keeps the agreed shape."""

    def setUp(self):
        self.data = json.loads(REAL_BASELINE.read_text(encoding='utf-8'))

    def test_every_runner_has_both_link_modes(self):
        for system in ('linux', 'ubuntu-latest', 'windows-latest', 'macos-latest'):
            for mode in ('symlink', 'copy'):
                self.assertIn(f'{system}/{mode}', self.data['baselines'])

    def test_unmeasured_runners_are_null_and_the_measured_ones_are_lists(self):
        # macOS: measured from the CI runs of main v1.3.0 (MAC-141); Ubuntu runner: measured from the CI logs of 8 jobs (DEBT-150-D); Windows copy mode: measured on the release 1.4.1 branch (WIN-141)
        measured = ('linux/', 'ubuntu-latest/', 'macos-latest/', 'macos-uv/', 'windows-latest/copy')
        for key, entries in self.data['baselines'].items():
            if key.startswith(measured):
                self.assertIsInstance(entries, list, key)
            else:
                self.assertIsNone(entries, key)

    def test_the_macos_baseline_is_the_same_in_both_link_modes_and_has_no_unclassified_entry(self):
        symlink, copy = (self.data['baselines'][f'macos-latest/{mode}'] for mode in ('symlink', 'copy'))
        self.assertEqual(symlink, copy)
        self.assertEqual([e for e in symlink if e['category'] == 'unclassified'], [])
        self.assertGreaterEqual(len(symlink), 30)

    def test_the_local_macos_layout_is_the_ci_baseline_plus_only_the_tzset_skips(self):
        """The interpreters of uv have no `time.tzset` (the CI runners' Python has it): `macos-uv` = `macos-latest` + the tests that skip for that reason."""
        for mode in ('symlink', 'copy'):
            ci = {e['id']: e for e in self.data['baselines'][f'macos-latest/{mode}']}
            local = {e['id']: e for e in self.data['baselines'][f'macos-uv/{mode}']}
            self.assertTrue(set(ci) <= set(local), mode)
            extra = [local[i] for i in sorted(set(local) - set(ci))]
            self.assertTrue(extra, mode)
            self.assertTrue({e['category'] for e in extra} <= {'no-tzset', 'windows-no-mechanism'}, mode)
            self.assertTrue(all(any(word in e['id'] for word in ('e2e_env_cleanup', 'answerline_time', 'writing_release')) for e in extra), mode)   # only the tests that need a zone
            for i in ci:
                self.assertEqual(local[i], ci[i], (mode, i))
        self.assertEqual(self.data['baselines']['macos-uv/symlink'], self.data['baselines']['macos-uv/copy'])

    def test_every_entry_has_a_known_category(self):
        for key, entries in self.data['baselines'].items():
            for entry in entries or []:
                self.assertIn(entry['category'], self.data['categories'], (key, entry))

    MILESTONE_E2E = 'test_skillsync_milestone_page_e2e'

    def test_every_chrome_e2e_script_is_allowed(self):
        for mode in ('symlink', 'copy'):
            chrome = [e['id'] for e in self.data['baselines'][f'linux/{mode}'] if e['category'] == 'e2e-chrome']
            prototype = [i for i in chrome if not i.startswith(self.MILESTONE_E2E + '.')]
            scripts = sorted(p.stem.replace('-', '_') for p in (Path(__file__).parent / 'e2e' / 'prototype').glob('*.mjs') if p.name != 'lib.mjs')
            self.assertEqual(sorted(i.rsplit('.test_', 1)[1] for i in prototype), scripts, mode)
            self.assertTrue(all(i.startswith('test_skillsync_prototype_e2e.') for i in prototype), mode)

    def test_every_milestone_page_e2e_test_is_allowed_on_every_measured_key(self):
        """The Chrome tests of the milestone view skip without SKILLSYNC_E2E_CHROME on every runner; the `e2e` job runs them."""
        import ast
        tree = ast.parse((Path(__file__).parent / f'{self.MILESTONE_E2E}.py').read_text(encoding='utf-8'))
        tests = sorted(f'{self.MILESTONE_E2E}.{node.name}.{item.name}' for node in tree.body if isinstance(node, ast.ClassDef)
                       for item in node.body if isinstance(item, ast.FunctionDef) and item.name.startswith('test_'))
        self.assertEqual(len(tests), 11)
        for key, entries in self.data['baselines'].items():
            if entries is None:
                continue
            listed = sorted(e['id'] for e in entries if e['id'].startswith(self.MILESTONE_E2E + '.'))
            self.assertEqual(listed, tests, key)
            self.assertTrue(all(e['category'] == 'e2e-chrome' for e in entries if e['id'] in tests), key)

    def test_the_copy_baseline_is_the_symlink_one_plus_only_mode_dependent_skips(self):
        symlink = {e['id'] for e in self.data['baselines']['linux/symlink']}
        copy = {e['id']: e['category'] for e in self.data['baselines']['linux/copy']}
        self.assertLessEqual(symlink, set(copy))
        # copy may add only mode-dependent skips (none at all is the ideal state after 5.1)
        self.assertLessEqual({copy[i] for i in set(copy) - symlink}, {'needs-symlinks'})


class SeveralRunsInOneLogTests(CheckSkipsBase):
    """Logs of several runs glued into one file: every run is checked on its own and the report sums them; a bad run is never covered by a good one."""

    def glued(self, *logs):
        return ''.join(logs)

    def test_the_skips_of_two_runs_are_judged_together(self):
        log = self.glued(run_log(verbose_line(A, f"skipped '{SYMLINKS}'"), ran=3), run_log(verbose_line(B, f"skipped '{SYMLINKS}'"), ran=4))
        allowed = [{'id': A, 'category': 'needs-symlinks'}, {'id': B, 'category': 'needs-symlinks'}]
        result = self.check(log, self.baseline(allowed))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('2 skipped of 7 tests in 2 runs', result.stdout)

    def test_a_skip_of_an_earlier_run_outside_the_baseline_fails(self):
        log = self.glued(run_log(verbose_line(A, f"skipped '{SYMLINKS}'")), run_log(verbose_line(B, 'ok')))
        result = self.check(log, self.baseline([]))
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(f'+ {A}', result.stdout)

    def test_counts_that_cancel_out_across_runs_are_unusable_input(self):
        log = self.glued(run_log(verbose_line(A, f"skipped '{SYMLINKS}'"), skipped=2), run_log(verbose_line(B, f"skipped '{SYMLINKS}'"), skipped=0))
        result = self.check(log, self.baseline([]))
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn('run 1 of 2', result.stderr)

    def test_a_run_that_collected_nothing_is_unusable_input(self):
        log = self.glued(run_log(verbose_line(A, 'ok')), run_log(ran=0))
        result = self.check(log, self.baseline([]))
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn('run 2 of 2', result.stderr)

    def test_an_interrupted_run_after_a_complete_one_is_unusable_input(self):
        complete = run_log(verbose_line(A, 'ok'))
        for tail in (verbose_line(B, 'ok') + '\n', 'Ran 3 tests in 0.100s\n'):
            with self.subTest(tail=tail):
                result = self.check(self.glued(complete, tail), self.baseline([]))
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn('after the last complete run', result.stderr)

    def test_an_empty_run_before_a_complete_one_is_unusable_input(self):
        empty = '\n'.join(['', '-' * 70, 'Ran 0 tests in 0.000s', '', 'NO TESTS RAN', ''])   # the summary of Python 3.12.1+
        result = self.check(self.glued(empty, run_log(verbose_line(A, 'ok'))), self.baseline([]))
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn('run 1 of 2', result.stderr)

    def test_a_run_cut_before_its_summary_is_not_swallowed_by_the_next_one(self):
        cut = '\n'.join([verbose_line(A, 'ok'), '', '-' * 70, 'Ran 3 tests in 0.100s', ''])
        result = self.check(self.glued(cut, run_log(verbose_line(B, 'ok'))), self.baseline([]))
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn('no OK/FAILED summary', result.stderr)

    def test_a_skip_line_without_its_test_after_the_last_run_is_unusable_input(self):
        for tail in (f"skipped '{SYMLINKS}'\n", f"cut off name) ... skipped '{SYMLINKS}'\n"):
            with self.subTest(tail=tail):
                result = self.check(run_log(verbose_line(A, 'ok')) + tail, self.baseline([]))
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)

    def test_other_output_after_the_summary_changes_nothing(self):
        log = run_log(verbose_line(A, 'ok')) + 'OK to remove the temporary directory\nWarning: something\n'
        result = self.check(log, self.baseline([]))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('0 skipped of 7 tests\n', result.stdout)


if __name__ == '__main__':
    unittest.main()
