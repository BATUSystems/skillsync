"""Kontrakty addytywnych pól smart-test: uncovered, test_only, direct_files, summary; selektor `workflow.testing.selector` (TESTSCOPE)."""
import contextlib
import io
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
from unittest import mock
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_skillsync_workflow import WorkflowFixture  # noqa: E402
from layers_helpers import needs_mode_enforcement, needs_os_symlinks, needs_posix  # noqa: E402
from tmp_paths import child, descend  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


class SmartSelectionFields(WorkflowFixture):
    def setUp(self):
        super().setUp()
        self.checks(self.check('core'))
        self.manifest['workflow']['testing'] = {'modules': [
            {'id': 'core', 'paths': ['core/**'], 'checks': ['core']}]}
        self.save()
        self.write('core/base.py', 'old')
        self.init_git()

    def test_uncovered_lists_unmapped_files_sorted(self):
        report = self.report('smart-test', '--files', 'zz.py', 'aa.py', 'core/base.py')
        self.assertTrue(report['fallback'])
        self.assertEqual(report['uncovered'], ['aa.py', 'zz.py'])

    def test_uncovered_empty_when_mapped(self):
        report = self.report('smart-test', '--files', 'core/base.py')
        self.assertEqual(report['uncovered'], [])
        self.assertFalse(report['fallback'])

    def test_no_new_keys_keeps_defaults(self):
        report = self.report('smart-test', '--files', 'core/base.py')
        self.assertIsNone(report['test_only'])
        self.assertEqual(report['direct_files'], [])
        self.assertNotIn('summary', report)
        self.assertEqual([c['id'] for c in report['checks']], ['core'])

    def test_test_only_true_with_direct_files(self):
        self.manifest['workflow']['testing']['test_paths'] = ['tests/**']
        self.manifest['workflow']['testing']['rules'] = [{'paths': ['tests/**'], 'checks': ['core']}]
        self.save()
        report = self.report('smart-test', '--files', 'tests/b.py', 'tests/a.py')
        self.assertIs(report['test_only'], True)
        self.assertEqual(report['direct_files'], ['tests/a.py', 'tests/b.py'])
        self.assertEqual([c['id'] for c in report['checks']], ['core'])

    def test_test_only_false_when_mixed_or_wide(self):
        self.manifest['workflow']['testing']['test_paths'] = ['tests/**']
        self.manifest['workflow']['testing']['rules'] = [{'paths': ['tests/**'], 'checks': ['core']}]
        self.save()
        mixed = self.report('smart-test', '--files', 'tests/a.py', 'core/base.py')
        self.assertIs(mixed['test_only'], False)
        self.assertEqual(mixed['direct_files'], [])
        self.manifest['workflow']['testing']['test_paths'] = ['tests/**', 'package.json']
        self.save()
        wide = self.report('smart-test', '--files', 'tests/a.py', 'package.json')
        self.assertIs(wide['test_only'], False)
        self.assertEqual(wide['direct_files'], [])

    def test_bad_test_paths_type_blocks(self):
        for bad in ('tests/**', [1], {'a': 'b'}):
            with self.subTest(bad=bad):
                self.manifest['workflow']['testing']['test_paths'] = bad
                self.save()
                report = self.report('smart-test', '--files', 'core/base.py', code=2)
                self.assertEqual(report['status'], 'BLOCKED')
                self.assertTrue(any('test_paths' in r.get('reason', '') for r in report['reasons']))

    def test_summary_after_run_pass(self):
        report = self.report('smart-test', '--files', 'core/base.py', '--run')
        self.assertEqual(report['status'], 'PASS')
        self.assertEqual(report['summary'], {'planned': 1, 'ran': 1, 'passed': 1, 'failed': 0,
                                             'blocked': 0, 'not_run': 0, 'tests_counted': 1})

    def test_summary_after_run_fail(self):
        self.checks({'id': 'core', 'kind': 'test',
                     'argv': [sys.executable, '-c', 'import sys; sys.exit(1)']})
        report = self.report('smart-test', '--files', 'core/base.py', '--run', code=1)
        self.assertEqual(report['status'], 'FAIL')
        summary = report['summary']
        self.assertEqual((summary['planned'], summary['ran'], summary['passed'], summary['failed']), (1, 1, 0, 1))
        self.assertIsNone(summary['tests_counted'])

    def test_tests_counted_known_sum(self):
        self.checks(self.check('core', output='3 passed'))
        report = self.report('smart-test', '--files', 'core/base.py', '--run')
        self.assertEqual(report['summary']['tests_counted'], 3)

    def test_tests_counted_unknown_is_none(self):
        self.checks({'id': 'core', 'kind': 'test', 'success_pattern': 'hello',
                     'argv': [sys.executable, '-c', 'print("hello")']})
        report = self.report('smart-test', '--files', 'core/base.py', '--run')
        self.assertEqual(report['status'], 'PASS')
        self.assertIsNone(report['summary']['tests_counted'])

    @needs_os_symlinks
    def test_summary_blocked_series_without_results(self):
        (self.root / '.skillsync').mkdir(exist_ok=True)
        (self.root / 'elsewhere').mkdir()
        (self.root / '.skillsync' / 'logs').symlink_to(self.root / 'elsewhere')
        report = self.report('smart-test', '--files', 'core/base.py', '--run', code=2)
        self.assertEqual(report['status'], 'BLOCKED')
        self.assertEqual(report['summary'], {'planned': 1, 'ran': 0, 'passed': 0, 'failed': 0,
                                             'blocked': 1, 'not_run': 0, 'tests_counted': None})

    def test_summary_not_run_after_interrupted_series(self):
        execution = {'status': 'BLOCKED', 'interrupted': True, 'results': [
            {'id': 'a', 'status': 'PASS', 'exit_code': 0, 'tests_run': 2},
            {'id': 'b', 'status': 'NOT_RUN', 'exit_code': None, 'tests_run': None}]}
        args = SimpleNamespace(path=str(self.root), library=None, base=None,
                               files=['core/base.py'], profile='quick', run=True, json=True)
        self.checks(self.check('core'), self.check('svc'))
        self.manifest['workflow']['testing']['modules'][0]['checks'] = ['core', 'svc']
        self.save()
        from skillsync_workflow import selection
        out = io.StringIO()
        with mock.patch.object(selection, 'run_validation', return_value=execution), \
                contextlib.redirect_stdout(out):
            selection.command(args)
        summary = json.loads(out.getvalue())['summary']
        self.assertEqual(summary, {'planned': 2, 'ran': 1, 'passed': 1, 'failed': 0,
                                   'blocked': 0, 'not_run': 1, 'tests_counted': 2})



# --- TESTSCOPE: `workflow.testing.selector` (spec 2026-12-28-core-2120-testscope, point 1; K1, K3, K5, K7) ---

SELECTOR_FIXTURES = Path(__file__).resolve().parent / 'fixtures' / 'smart_selector'
FAKE_SELECTOR = SELECTOR_FIXTURES / 'fake_selector.py'
FAKE_RUNNER = SELECTOR_FIXTURES / 'fake_runner.py'
K5_GOLDEN = SELECTOR_FIXTURES / 'k5_golden.json'
MODULES = ('tests.test_a', 'tests.test_b')
LOG_NAME = re.compile(r'selector-\d{8}T\d{6}Z-[0-9a-f]{8}\.log')


def in_project(root, value):
    """A path from a report: absolute as given, relative under the project root."""
    path = Path(value)
    return path if path.is_absolute() else descend(root, value)


class SelectorFixture(WorkflowFixture):
    """A project with one test check `unit` (full form: the runner stand-in writing `full.json`), one rule `src/**`, `tests/**` -> `unit`
    and `testing.selector` narrowing `unit` (narrowed form: the runner writing `narrow.json`). The selector stand-in writes a marker on
    every start. Markers and records live outside the project, so they are no changes of it. The manifest is committed before the tests
    change anything (a changed manifest is a shared path and would make the plan a fallback)."""

    def setUp(self):
        super().setUp()
        self.marker = self.base / 'selector-marker.json'
        self.full_record = self.base / 'full.json'
        self.narrow_record = self.base / 'narrow.json'
        self.write('src/mod.py', 'old\n')
        self.write('tests/test_a.py', '')
        self.write('tests/test_b.py', '')
        self.configure()
        self.init_git()

    def selector_argv(self, mode='pass', modules=MODULES, extra=()):
        return [sys.executable, str(FAKE_SELECTOR), '--mode', mode, '--marker', str(self.marker), *extra,
                '--modules', *modules, '--base={base}', '--files-from', '{files_from}']

    def run_argv(self):
        return [sys.executable, str(FAKE_RUNNER), '--record', str(self.narrow_record)]

    def full_argv(self):
        return [sys.executable, str(FAKE_RUNNER), '--record', str(self.full_record)]

    def configure(self, mode='pass', modules=MODULES, extra=(), argv=None, unit=None, checks=(), rules=None, **selector):
        """`selector` overrides keys of the selector (None removes the key)."""
        unit_check = {'id': 'unit', 'kind': 'test', 'argv': self.full_argv(), 'timeout': 300, **(unit or {})}
        self.manifest['workflow']['validation'] = {'checks': [unit_check, *checks]}
        config = {'argv': argv or self.selector_argv(mode, modules, extra), 'narrows': 'unit',
                  'run_argv': self.run_argv(), 'run_timeout': 77, 'timeout': 5}
        config.update(selector)
        self.manifest['workflow']['testing'] = {
            'rules': rules if rules is not None else [{'paths': ['src/**', 'tests/**'], 'checks': ['unit']}],
            'selector': {key: value for key, value in config.items() if value is not None}}
        self.save()

    def smart(self, *args, files=('src/mod.py',), code=0):
        return self.report('smart-test', *(('--files', *files) if files else ()), *args, code=code)

    def forget_runs(self):
        for path in (self.marker, self.full_record, self.narrow_record):
            if path.exists():
                path.unlink()

    def unit_check(self, report):
        found = [check for check in report['checks'] if check['id'] == 'unit']
        self.assertEqual(len(found), 1, report['checks'])
        return found[0]

    def recorded(self, path):
        return json.loads(path.read_text(encoding='utf-8'))


class SelectorStates(SelectorFixture):
    """The table of states of `selector` (point 1) and K7."""

    def test_control_the_stand_in_leaves_its_marker_and_its_stderr(self):
        # the observations of the negative checks can fail: one start leaves the marker (K7) and the stderr mark (log, not report)
        argv = [arg.replace('{files_from}', 'none').replace('{base}', 'abc') for arg in self.selector_argv('stderr')]
        result = subprocess.run(argv, capture_output=True, text=True, timeout=30, cwd=self.root)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['status'], 'PASS')
        self.assertIn('--base=abc', self.recorded(self.marker)['argv'])
        self.assertIn('STDERR-MARK-7f3a', result.stderr)
        self.assertNotIn('STDERR-MARK-7f3a', result.stdout)

    def test_without_run_the_plan_is_not_run_and_the_selector_never_starts(self):
        report = self.smart()
        self.assertEqual(report['status'], 'NOT_RUN')
        self.assertEqual(report['selector']['status'], 'NOT_RUN')
        self.assertEqual(report['selector']['narrows'], 'unit')
        unit = self.unit_check(report)
        self.assertIs(unit['narrowed'], False)
        self.assertEqual(unit['argv'], self.full_argv())   # the full form stays in the plan
        self.assertFalse(self.marker.exists(), 'smart-test without --run started the selector (K7)')

    def test_run_narrows_the_check_to_the_selected_modules(self):
        report = self.smart('--run')
        self.assertEqual(report['status'], 'PASS', report)
        self.assertTrue(self.marker.exists(), 'the selector did not run')   # the positive side of K7: the marker works
        selector = report['selector']
        self.assertEqual(selector['status'], 'PASS')
        self.assertEqual([module['name'] for module in selector['modules']], list(MODULES))
        for module in selector['modules']:
            self.assertTrue(module['reasons'], module)
        unit = self.unit_check(report)
        self.assertIs(unit['narrowed'], True)
        self.assertEqual(unit['argv'], self.run_argv() + ['test_a', 'test_b'])   # run_argv + names without the `tests.` prefix
        self.assertEqual(unit['timeout'], 77)   # run_timeout
        self.assertEqual(unit['kind'], 'test')
        self.assertEqual(self.recorded(self.narrow_record)['names'], ['test_a', 'test_b'])
        self.assertFalse(self.full_record.exists(), 'the full check ran beside the narrowed one')

    def test_the_narrowed_check_keeps_the_other_fields(self):
        self.configure(unit={'resources': ['fixture-db'], 'allow_skips': True})
        report = self.smart('--run')
        unit = self.unit_check(report)
        self.assertIs(unit['narrowed'], True)
        self.assertEqual((unit['id'], unit['resources'], unit['allow_skips']), ('unit', ['fixture-db'], True))

    def test_run_timeout_defaults_to_the_timeout_of_the_narrowed_check(self):
        self.configure(run_timeout=None, unit={'timeout': 42})
        unit = self.unit_check(self.smart('--run'))
        self.assertIs(unit['narrowed'], True)
        self.assertEqual(unit['timeout'], 42)

    def test_inactive_on_a_fallback_plan_wins_over_not_run(self):
        report = self.smart(files=('unmapped.txt', 'src/mod.py'))
        self.assertTrue(report['fallback'])
        self.assertEqual((report['selector']['status'], report['selector']['reason']), ('INACTIVE', 'fallback-plan'))
        self.assertIs(self.unit_check(report)['narrowed'], False)
        self.assertFalse(self.marker.exists())

    def test_inactive_on_a_fallback_plan_is_not_started_with_run(self):
        report = self.smart('--run', files=('unmapped.txt', 'src/mod.py'))
        self.assertEqual((report['selector']['status'], report['selector']['reason']), ('INACTIVE', 'fallback-plan'))
        self.assertFalse(self.marker.exists(), 'an inactive selector was started')
        self.assertIs(self.unit_check(report)['narrowed'], False)
        self.assertTrue(self.full_record.exists())

    def test_profile_final_has_no_selector_by_default(self):
        report = self.smart('--run', '--profile', 'final')
        self.assertEqual((report['selector']['status'], report['selector']['reason']), ('INACTIVE', 'profile'))
        self.assertFalse(self.marker.exists())
        unit = self.unit_check(report)
        self.assertIs(unit['narrowed'], False)
        self.assertEqual(unit['argv'], self.full_argv())
        self.assertTrue(self.full_record.exists())

    def test_profile_final_listed_in_profiles_is_active(self):
        self.configure(profiles=['quick', 'final'])
        report = self.smart('--profile', 'final')
        self.assertEqual(report['selector']['status'], 'NOT_RUN')

    def test_inactive_when_the_narrowed_check_is_not_planned(self):
        other = {'id': 'other', 'kind': 'test', 'argv': [sys.executable, '-c', "print('Ran 1 test in 0.01s'); print('OK')"]}
        self.configure(checks=[other], rules=[{'paths': ['src/**'], 'checks': ['other']}])
        report = self.smart('--run')
        self.assertEqual((report['selector']['status'], report['selector']['reason']), ('INACTIVE', 'not-planned'))
        self.assertEqual([check['id'] for check in report['checks']], ['other'])
        self.assertFalse(self.marker.exists())

    def test_without_the_key_there_is_no_selector_field(self):
        del self.manifest['workflow']['testing']['selector']
        self.save()
        for args in ((), ('--run',)):
            with self.subTest(args=args):
                report = self.smart(*args)
                self.assertNotIn('selector', report)
                self.assertTrue(all('narrowed' not in check for check in report['checks']), report['checks'])

    def test_an_unknown_narrowed_check_blocks_smart_test(self):
        self.configure(narrows='ghost')
        report = self.smart(code=2)
        self.assertEqual(report['status'], 'BLOCKED')
        self.assertTrue('ghost' in json.dumps(report['reasons']) or 'narrows' in json.dumps(report['reasons']), report['reasons'])
        self.assertFalse(self.marker.exists())

    def test_a_wrongly_typed_selector_blocks_smart_test(self):
        self.configure(timeout=0)
        report = self.smart(code=2)
        self.assertEqual(report['status'], 'BLOCKED')
        self.assertIn('selector', json.dumps(report['reasons']))


class SelectorFallback(SelectorFixture):
    """The 9 codes of the full run (point 1, K3): the selector status FALLBACK, the code, the full check executed."""

    def assert_fallback(self, code, started=True, **config):
        self.forget_runs()
        self.configure(**config)
        report = self.smart('--run')
        self.assertEqual(report['status'], 'PASS', report)
        selector = report['selector']
        self.assertEqual((selector['status'], selector['fallback_reason']), ('FALLBACK', code), selector)
        unit = self.unit_check(report)
        self.assertIs(unit['narrowed'], False)
        self.assertEqual(unit['argv'], self.full_argv())
        self.assertTrue(self.full_record.exists(), 'the full check did not run')
        self.assertFalse(self.narrow_record.exists(), 'a narrowed check ran on a fallback')
        if started:
            self.assertTrue(self.marker.exists(), 'the selector stand-in did not start')
        return report

    def test_exit_code_other_than_zero(self):
        self.assert_fallback('exit', mode='exit')   # stdout is a valid PASS: only the exit code makes the fallback

    def test_exit_when_the_program_is_missing(self):
        self.assert_fallback('exit', started=False, argv=[str(self.base / 'no-such-selector')])

    @needs_posix
    def test_exit_when_the_program_cannot_be_executed(self):
        script = self.base / 'not-executable.py'
        script.write_text('print(1)\n', encoding='utf-8')
        os.chmod(script, 0o644)
        self.assert_fallback('exit', started=False, argv=[str(script)])

    @needs_mode_enforcement
    def test_exit_when_the_files_from_file_cannot_be_created(self):
        cache = self.root / '.skillsync' / 'cache' / 'smart-test'
        cache.mkdir(parents=True)
        os.chmod(cache, 0o500)
        self.addCleanup(os.chmod, cache, 0o700)
        self.assert_fallback('exit', started=False)

    def test_timeout(self):
        pid_file = self.base / 'selector-child.pid'
        began = time.monotonic()
        self.assert_fallback('timeout', mode='sleep', extra=('--pid-file', str(pid_file)), timeout=2)
        # killing only the selector leaves its child on the pipes: with the 2 s limit a reader thread then waits 10 s more (12 s at least)
        self.assertLess(time.monotonic() - began, 11, 'the selector limit did not stop the whole tree of a sleeping selector')
        self.assertTrue(pid_file.exists(), 'the selector stand-in did not start its child')
        files_from = self.recorded(self.marker)['files_from']
        self.assertTrue(files_from)
        self.assertFalse(Path(files_from).exists(), 'the {files_from} file outlived a timeout')
        if Path('/proc').is_dir():   # the limit ends the whole tree (Linux: /proc)
            pid = int(pid_file.read_text(encoding='utf-8'))
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                try:
                    state = Path(f'/proc/{pid}/stat').read_text().split(') ', 1)[1].split()[0]
                except FileNotFoundError:
                    break
                if state == 'Z':
                    break
                time.sleep(.05)
            else:
                os.kill(pid, 9)
                self.fail(f'the selector limit left the child {pid} alive')

    def test_invalid_output(self):
        self.assert_fallback('invalid-output', mode='garbage')

    def test_invalid_output_over_one_mebibyte(self):
        self.assert_fallback('invalid-output', mode='big')   # the JSON at the end is valid: only the limit makes it invalid

    def test_status_other_than_pass(self):
        self.assert_fallback('not-pass', mode='notpass')

    def test_uncertain(self):
        self.assert_fallback('uncertain', mode='uncertain')

    def test_empty_list(self):
        self.assert_fallback('empty', mode='empty')

    def test_invalid_name(self):
        for name in ('tests.sub.test_a', 'test_a', 'tests.1bad', 'tests.test-a', 'tests.test_a;x'):
            with self.subTest(name=name):
                self.assert_fallback('invalid-name', modules=(name,))

    def test_duplicate(self):
        self.assert_fallback('duplicate', modules=('tests.test_a', 'tests.test_a'))

    def test_missing_file(self):
        self.assert_fallback('missing-file', modules=('tests.test_a', 'tests.test_missing'))

    def test_module_files_are_looked_up_from_the_cwd_of_the_narrowed_check(self):
        self.write('sub/tests/test_c.py', '')
        self.configure(modules=('tests.test_c',), unit={'cwd': 'sub'})
        report = self.smart('--run')
        self.assertEqual(report['selector']['status'], 'PASS', report['selector'])
        self.assertEqual(self.recorded(self.narrow_record)['names'], ['test_c'])
        self.forget_runs()
        self.configure(modules=('tests.test_a',), unit={'cwd': 'sub'})   # tests/test_a.py is in the root, not in sub/
        self.assertEqual(self.smart('--run')['selector']['fallback_reason'], 'missing-file')


class SelectorSubstitutions(SelectorFixture):
    """`{base}`, `{files_from}` and the log of stderr (point 1)."""

    def test_base_is_substituted_inside_its_element(self):
        self.write('src/mod.py', 'new\n')
        head = self.git('rev-parse', 'HEAD')
        report = self.smart('--run', '--base', 'HEAD', files=())
        self.assertEqual(report['selector']['status'], 'PASS', report['selector'])
        argv = self.recorded(self.marker)['argv']
        self.assertIn('--base=' + head, argv)   # the full sha after rev-parse, inside the element

    def test_without_base_the_element_with_base_is_dropped(self):
        self.write('src/mod.py', 'new\n')
        report = self.smart('--run', files=())
        self.assertEqual(report['selector']['status'], 'PASS', report['selector'])
        argv = self.recorded(self.marker)['argv']
        self.assertEqual([item for item in argv if item.startswith('--base') or '{base}' in item], [], argv)
        self.assertIn('--files-from', argv)   # only the element with {base} goes, its neighbours stay

    def test_files_from_lists_the_changed_files_and_is_removed(self):
        report = self.smart('--run', files=('src/mod.py', 'tests/test_a.py'))
        self.assertEqual(report['selector']['status'], 'PASS', report['selector'])
        marker = self.recorded(self.marker)
        self.assertEqual(sorted(marker['files_from_content'].splitlines()), ['src/mod.py', 'tests/test_a.py'])
        files_from = Path(marker['files_from'])
        self.assertEqual(files_from.parent.resolve(), (self.root / '.skillsync' / 'cache' / 'smart-test').resolve())
        self.assertFalse(files_from.exists(), 'the {files_from} file was not removed after the run')
        self.assertNotIn('{files_from}', marker['argv'])

    def test_stderr_goes_to_a_redacted_log_never_to_the_report(self):
        self.configure(mode='stderr')
        result = self.cli('smart-test', '--files', 'src/mod.py', '--run')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report['selector']['status'], 'PASS', report['selector'])
        self.assertNotIn('STDERR-MARK-7f3a', result.stdout)
        log = in_project(self.root, report['selector']['log'])
        self.assertRegex(log.name, LOG_NAME)
        self.assertEqual(log.resolve().parents[1], (self.root / '.skillsync' / 'logs').resolve())   # the log dir of this validation run
        text = log.read_text(encoding='utf-8')
        self.assertIn('STDERR-MARK-7f3a', text)
        self.assertNotIn('Abcdefgh' + '123', text)
        self.assertNotIn('ghp_' + 'A1b2C3d4', text)


class SelectorConfigValidation(unittest.TestCase):
    """`validate_workflow` checks only the types of `testing.selector` (point 1, walidacja konfiguracji); the existence of `narrows` is
    left to smart-test and test-run, so `route`, `doctor` and `validate` are not blocked by it."""

    VALID = {'argv': ['python3', 'sel.py'], 'narrows': 'unit', 'run_argv': ['python3', 'run.py'],
             'run_timeout': 1800, 'profiles': ['quick'], 'timeout': 180}

    def validate(self, selector):
        from skillsync_workflow.common import validate_workflow
        validate_workflow({'testing': {'selector': selector}})

    def test_valid_selectors_pass(self):
        for change in ({}, {'timeout': 1}, {'timeout': 3600}, {'run_timeout': 1}, {'run_timeout': 3600},
                       {'profiles': ['final']}, {'profiles': ['quick', 'final']}, {'narrows': 'ghost-check.1'}):
            with self.subTest(change=change):
                self.validate({**self.VALID, **change})

    def test_selector_must_be_a_mapping(self):
        for bad in ('python3 sel.py', ['python3'], 5, True):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError) as caught:
                    self.validate(bad)
                self.assertIn('selector', str(caught.exception))

    def test_wrong_types_are_rejected(self):
        cases = [('narrows', ''), ('narrows', 5), ('narrows', 'bad id'), ('narrows', '-x'),
                 ('argv', []), ('argv', 'python3 sel.py'), ('argv', ['python3', 1]),
                 ('run_argv', []), ('run_argv', 'python3 run.py'), ('run_argv', [None]),
                 ('profiles', ['all']), ('profiles', 'quick'), ('profiles', ['quick', 'dev']),
                 ('timeout', 0), ('timeout', 3601), ('timeout', -1), ('timeout', True), ('timeout', '10'),
                 ('run_timeout', 0), ('run_timeout', 3601), ('run_timeout', False), ('run_timeout', '10')]
        for key, value in cases:
            with self.subTest(key=key, value=value):
                with self.assertRaises(ValueError) as caught:
                    self.validate({**self.VALID, key: value})
                self.assertIn('selector', str(caught.exception))

    def test_command_is_rejected(self):
        with self.assertRaises(ValueError) as caught:
            self.validate({**self.VALID, 'command': 'python3 sel.py'})
        self.assertIn('selector', str(caught.exception))



class SelectorReviewRound1(SelectorFixture):
    """Fixes after review round 1 of F3: a secret cut by the stderr limit, `status` before the shape of the answer, a lone surrogate."""

    STDERR_LIMIT = 256 * 1024
    PASS_ANSWER = {'status': 'PASS', 'modules': [{'name': 'tests.test_a', 'reasons': ['changed']}], 'uncertain': False}

    def script(self, name, body):
        path = child(self.base, name)
        path.write_text(body, encoding='utf-8')
        return [sys.executable, str(path)]

    def secret_selector(self, before, layout):
        """A selector that writes `before` bytes of padding to stderr, then the secret of `SELECTOR_R1_TOKEN` and more padding."""
        return self.script(f'secret_{layout}_{before}.py', (
            'import json, os, sys\n'
            f'before, layout = {before}, {layout!r}\n'
            "unit = (b'y' * 63 + b'\\n') if layout == 'lines' else (b'y' * 63 + b' ')\n"
            'pad = (unit * (before // len(unit) + 1))[:before]\n'
            "secret = os.environ['SELECTOR_R1_TOKEN'].encode()\n"
            "sys.stderr.buffer.write(pad + secret + b'\\n' + b'z' * 4096)\n"
            'sys.stderr.flush()\n'
            f'print(json.dumps({self.PASS_ANSWER!r}))\n'))

    def test_a_secret_cut_by_the_stderr_limit_leaves_no_piece_in_the_log(self):
        secret = 'Qv7' + 'Lm4Xr' * 6 + 'Tz9'   # assembled at run time: no token literal in the repository
        with mock.patch.dict(os.environ, {'SELECTOR_R1_TOKEN': secret}):
            self.configure(argv=self.secret_selector(100, 'lines'))   # control: a whole secret early in stderr is masked
            control = in_project(self.root, self.smart('--run')['selector']['log']).read_text(encoding='utf-8')
            self.assertNotIn(secret[:8], control)
            self.assertIn('[REDACTED]', control)   # the log holds the stderr, so the line above could fail
            for layout in ('lines', 'one-line'):
                for offset in (4, 9, 20, len(secret) - 1):   # the secret starts `offset` bytes before the limit
                    with self.subTest(layout=layout, offset=offset):
                        self.forget_runs()
                        self.configure(argv=self.secret_selector(self.STDERR_LIMIT - offset, layout))
                        selector = self.smart('--run')['selector']
                        self.assertEqual(selector['status'], 'PASS', selector)
                        text = in_project(self.root, selector['log']).read_text(encoding='utf-8')
                        self.assertIn('truncated', text)
                        self.assertIn('y' * 63, text)   # the log is cut, not emptied
                        pieces = [secret[:size] for size in range(4, len(secret) + 1) if secret[:size] in text]
                        self.assertEqual(pieces, [], 'a piece of the secret cut by the limit stayed in the log')

    def log_text(self, selector):
        return in_project(self.root, selector['log']).read_text(encoding='utf-8')

    def assert_no_piece(self, text, secret):
        pieces = [size for size in range(4, len(secret) + 1) if secret[:size] in text]
        self.assertEqual(pieces[:5], [], 'a piece of a cut secret stayed in the log')

    def test_a_cut_secret_longer_than_the_tail_floor_leaves_no_piece(self):
        secret = 'Qv7' + 'Lm4Xr' * 600 + 'Tz9'   # about 3000 characters, over the floor of 1024
        with mock.patch.dict(os.environ, {'SELECTOR_R1_TOKEN': secret}):
            self.configure(argv=self.secret_selector(self.STDERR_LIMIT - (len(secret) - 1), 'lines'))
            selector = self.smart('--run')['selector']
            self.assertEqual(selector['status'], 'PASS', selector)
            text = self.log_text(selector)
            self.assertIn('truncated', text)
            self.assertIn('y' * 63, text)
            self.assert_no_piece(text, secret)

    def test_a_cut_secret_lengthened_by_masking_leaves_no_piece(self):
        short = 'Zq8' + 'wKp4n'   # a second secret repeated inside the long one: each copy grows from 8 to 10 characters when masked
        secret = 'Hd5' + 'Jr' + short * 120
        with mock.patch.dict(os.environ, {'SELECTOR_R1_TOKEN': secret, 'SELECTOR_R1_SHORT_TOKEN': short}):
            self.configure(argv=self.secret_selector(self.STDERR_LIMIT - (len(secret) - 1), 'lines'))
            selector = self.smart('--run')['selector']
            self.assertEqual(selector['status'], 'PASS', selector)
            text = self.log_text(selector)
            self.assertIn('y' * 63, text)
            self.assert_no_piece(text, secret)

    def test_stderr_over_the_limit_is_cut_with_a_marker(self):
        self.configure(argv=self.script('flood.py', (
            'import json, sys\n'
            f"sys.stderr.buffer.write((b'y' * 63 + b'\\n') * {2 * self.STDERR_LIMIT // 64})\n"
            'sys.stderr.flush()\n'
            f'print(json.dumps({self.PASS_ANSWER!r}))\n')))
        selector = self.smart('--run')['selector']
        self.assertEqual(selector['status'], 'PASS', selector)
        text = self.log_text(selector)
        self.assertIn('truncated', text)
        self.assertIn('y' * 63, text)
        self.assertLess(len(text), self.STDERR_LIMIT + 512)

    def test_valid_json_before_more_stdout_than_the_limit_is_invalid_output(self):
        self.configure(argv=self.script('tail.py', (
            'import json, sys\n'
            f'print(json.dumps({self.PASS_ANSWER!r}))\n'
            "sys.stdout.write(' ' * (1024 * 1024 + 4096))\n")))   # the kept part is valid JSON: only the overflow flag rejects it
        selector = self.smart('--run')['selector']
        self.assertEqual((selector['status'], selector['fallback_reason']), ('FALLBACK', 'invalid-output'), selector)
        self.assertTrue(self.full_record.exists(), 'the full check did not run')

    def partial_secret_body(self, secret):
        """Source lines writing padding and then a secret without its end to stderr, as a writer stopped half way does."""
        return ('import json, os, subprocess, sys, time\n'
                f"sys.stderr.buffer.write((b'y' * 63 + b'\\n') * 64 + {secret[:-1].encode()!r})\n"
                'sys.stderr.flush()\n')

    def test_stderr_of_a_selector_stopped_by_the_time_limit_is_treated_as_cut(self):
        secret = 'Qv7' + 'Lm4Xr' * 6 + 'Tz9'
        with mock.patch.dict(os.environ, {'SELECTOR_R1_TOKEN': secret}):
            # the script is a file of the fixture, outside the project and its log
            self.configure(argv=self.script('stopped.py', self.partial_secret_body(secret) + 'time.sleep(60)\n'), timeout=8)
            selector = self.smart('--run')['selector']
        self.assertEqual((selector['status'], selector['fallback_reason']), ('FALLBACK', 'timeout'), selector)
        text = self.log_text(selector)
        self.assertIn('truncated', text)
        self.assertIn('y' * 63, text)   # it did write before the limit
        self.assert_no_piece(text, secret)

    def test_stderr_held_by_a_child_of_the_selector_is_treated_as_cut(self):
        secret = 'Qv7' + 'Lm4Xr' * 6 + 'Tz9'
        pid_file = child(self.base, 'holder.pid')
        self.addCleanup(self.stop, pid_file)   # Windows: the tree of an exited selector cannot be ended
        body = self.partial_secret_body(secret) + (
            "holder = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], stdin=subprocess.DEVNULL,\n"
            f'                          stdout=subprocess.DEVNULL, cwd={tempfile.gettempdir()!r})\n'
            f"open({str(pid_file)!r}, 'w', encoding='utf-8').write(str(holder.pid))\n"
            f'print(json.dumps({self.PASS_ANSWER!r}))\n')
        with mock.patch.dict(os.environ, {'SELECTOR_R1_TOKEN': secret}):
            self.configure(argv=self.script('holding.py', body))
            selector = self.smart('--run')['selector']
        self.assertEqual((selector['status'], selector['fallback_reason']), ('FALLBACK', 'invalid-output'), selector)
        self.assertTrue(pid_file.exists(), 'the selector did not start its child')
        text = self.log_text(selector)
        self.assertIn('truncated', text)
        self.assertIn('y' * 63, text)
        self.assert_no_piece(text, secret)

    def stop(self, pid_file):
        if pid_file.exists():
            try:
                os.kill(int(pid_file.read_text(encoding='utf-8')), signal.SIGTERM)
            except OSError:   # already gone
                pass

    def test_a_failing_tree_cleanup_keeps_the_timeout(self):
        from skillsync_workflow import selection
        real = selection._terminate_tree

        def failing(process, taskkill=None):
            real(process, taskkill)
            raise subprocess.TimeoutExpired('taskkill', 10)   # what a hanging `taskkill` raises on Windows

        with mock.patch.object(selection, '_terminate_tree', failing):
            result = selection._run_selector([sys.executable, '-c', 'import time; time.sleep(60)'], self.root, 1)
        stderr_truncated, timed_out = result[4], result[5]
        self.assertEqual((stderr_truncated, timed_out), (True, True))

    def test_a_failed_status_without_modules_is_not_pass(self):
        self.configure(argv=self.script('blocked.py', "print('{\"status\": \"BLOCKED\"}')\n"))
        report = self.smart('--run')
        self.assertEqual((report['selector']['status'], report['selector']['fallback_reason']), ('FALLBACK', 'not-pass'))
        self.assertIs(self.unit_check(report)['narrowed'], False)
        self.assertTrue(self.full_record.exists(), 'the full check did not run')

    def test_a_lone_surrogate_in_reasons_is_invalid_output(self):
        answer = json.dumps(self.PASS_ANSWER).replace('"changed"', '"\\ud800"')
        self.configure(argv=self.script('surrogate.py', f'print({answer!r})\n'))
        report = self.smart('--run')
        self.assertEqual((report['selector']['status'], report['selector']['fallback_reason']), ('FALLBACK', 'invalid-output'))
        self.assertTrue(self.full_record.exists(), 'the full check did not run')

K5_VARIABLE = frozenset({'cache_key', 'log', 'duration_seconds'})


def k5_normalize(value, root):
    """The report without the fields that differ per run (`cache_key` holds `str(root)`, times, log paths); the project root and the
    interpreter as placeholders."""
    if isinstance(value, dict):
        return {key: k5_normalize(item, root) for key, item in value.items() if key not in K5_VARIABLE}
    if isinstance(value, list):
        return [k5_normalize(item, root) for item in value]
    if isinstance(value, str):
        for real, placeholder in ((str(Path(root).resolve()), '<root>'), (str(root), '<root>'), (sys.executable, '<python>')):
            value = value.replace(real, placeholder)
    return value


class K5GoldenReport(WorkflowFixture):
    """K5: a project without `selector` gives the report of the base (`5367d207`), recorded in F1 into `fixtures/smart_selector/k5_golden.json`.
    The fixture is the one of `SmartSelectionFields` (check-stand-in `core`)."""

    def setUp(self):
        super().setUp()
        self.checks(self.check('core'))
        self.manifest['workflow']['testing'] = {'modules': [
            {'id': 'core', 'paths': ['core/**'], 'checks': ['core']}]}
        self.save()
        self.write('core/base.py', 'old')
        self.init_git()

    def scenarios(self):
        return {
            'plan': k5_normalize(self.report('smart-test', '--files', 'core/base.py'), self.root),
            'run': k5_normalize(self.report('smart-test', '--files', 'core/base.py', '--run'), self.root),
            'fallback-plan': k5_normalize(self.report('smart-test', '--files', 'zz.py', 'core/base.py'), self.root),
            **self.more_scenarios(),
        }

    def more_scenarios(self):
        """Scenarios added in F3c, recorded on the same base. They run in this order: each step changes the fixture for the next
        ones (a second commit, then another manifest)."""
        reports = {'fallback-run': self.report('smart-test', '--files', 'zz.py', 'core/base.py', '--run')}
        # A committed change: the local changes are empty, so only `--base` can find the file.
        self.write('core/base.py', 'new')
        self.git('add', 'core/base.py')
        self.git('commit', '-qm', 'change in core')
        reports['base-rev'] = self.report('smart-test', '--base', 'HEAD~1')
        # One check per profile. The base keeps both checks of a mapped module under `--profile final` (`check_ids` is not filtered
        # by profile); the golden report records that.
        self.checks(self.check('fast', profiles=['quick']), self.check('deep', profiles=['final']))
        self.manifest['workflow']['testing'] = {
            'test_paths': ['tests/**'],
            'rules': [{'paths': ['tests/**'], 'checks': ['fast']}],
            'modules': [{'id': 'core', 'paths': ['core/**'], 'checks': ['fast', 'deep']}]}
        self.save()
        reports['profile-final'] = self.report('smart-test', '--files', 'core/base.py', '--profile', 'final')
        reports['test-only'] = self.report('smart-test', '--files', 'tests/test_b.py', 'tests/test_a.py')
        return {name: k5_normalize(report, self.root) for name, report in reports.items()}

    def test_report_without_selector_equals_the_base(self):
        golden = json.loads(K5_GOLDEN.read_text(encoding='utf-8'))
        actual = self.scenarios()
        self.assertEqual(sorted(actual), sorted(golden))
        for name in golden:
            with self.subTest(scenario=name):
                self.assertEqual(actual[name], golden[name])


if __name__ == '__main__':
    unittest.main()
