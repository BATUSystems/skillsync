"""TESTSCOPE K10: `skillsync test-run --selected` (spec 2026-12-28-core-2120-testscope, point 4, decision Q9a).

The project of `SelectorFixture` (`test_skillsync_smart_selection`): one test check `unit`, a rule `src/**`, `tests/**` -> `unit` and a selector
stand-in narrowing it. The step is `F1` of the run `R1`; the events of an attempt are `.skillsync/runs/R1/tests/F1/<n>.jsonl`. The reader of the
events keeps only the known fields of `start`, so `selection` is read from the raw first line of the attempt file.
"""
import json
import re
import subprocess
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_skillsync_smart_selection as smart  # noqa: E402  (a module, not its classes: the loader would run them twice)
import test_skillsync_import_budget as budget  # noqa: E402
from layers_helpers import needs_flock  # noqa: E402
from test_skillsync_workflow import CLI  # noqa: E402
from tmp_paths import child  # noqa: E402

import yaml  # noqa: E402

PASSING = "print('Ran 2 tests in 0.01s'); print('OK')"
LIMIT = 16 * 1024   # MAX_LINE of the events file


class SelectedBase(smart.SelectorFixture):
    def setUp(self):
        super().setUp()
        run = self.root / '.skillsync' / 'runs' / 'R1'
        run.mkdir(parents=True)
        (run / 'checkpoints.md').write_text('- 10:00 start; w toku: F1\n', encoding='utf-8')
        self.step_dir = run / 'tests' / 'F1'

    def change(self):
        self.write('src/mod.py', 'new\n')

    def reconfigure(self, **config):
        """The configuration committed, so a later local change is only `src/mod.py` (a changed manifest is a shared path)."""
        self.configure(**config)
        self.git('add', '-A', '.')
        self.git('commit', '-qm', 'reconfigure')

    def run_step(self, *args, timeout=60):
        return subprocess.run([sys.executable, str(CLI), 'test-run', str(self.root), '--run', 'R1', '--step', 'F1', *map(str, args)],
                              capture_output=True, text=True, timeout=timeout, cwd=self.root)

    def attempts(self):
        if not self.step_dir.is_dir():
            return []
        return sorted(path.name for path in self.step_dir.glob('*.jsonl'))

    def start_event(self, number=1):
        lines = child(self.step_dir, f'{number}.jsonl').read_text(encoding='utf-8').splitlines()
        self.assertLess(len(lines[0].encode('utf-8')), LIMIT)
        start = json.loads(lines[0])
        self.assertEqual(start.get('t'), 'start', start)
        return start

    def assert_blocked_without_events(self, result, hint=None):
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn('BLOCKED', result.stderr)
        self.assertNotIn('Traceback', result.stderr)
        self.assertEqual(self.attempts(), [], 'a BLOCKED --selected call left events')
        if hint:
            self.assertIn(hint, result.stderr)


class Usage(SelectedBase):
    def test_control_a_plain_command_writes_events(self):
        # the positive side of `assert_blocked_without_events`: the same observation sees the events of a run
        result = self.run_step('--', sys.executable, '-c', PASSING)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.attempts(), ['1.jsonl'])

    def test_selected_with_a_command_is_blocked(self):
        self.change()
        self.assert_blocked_without_events(self.run_step('--selected', '--', sys.executable, '-c', PASSING))
        self.assertFalse(self.marker.exists())

    def test_selected_with_import_is_blocked(self):
        events = self.base / 'events.jsonl'
        events.write_text('', encoding='utf-8')
        self.change()
        self.assert_blocked_without_events(self.run_step('--selected', '--import', events, '--source-sha', 'abc1234'))

    def test_base_without_selected_is_blocked(self):
        self.assert_blocked_without_events(self.run_step('--base', 'HEAD', '--', sys.executable, '-c', PASSING))

    def test_layer_without_selected_is_blocked(self):
        self.assert_blocked_without_events(self.run_step('--layer', f'core={self.library}', '--', sys.executable, '-c', PASSING))

    def test_help_names_the_flag(self):
        result = subprocess.run([sys.executable, str(CLI), 'test-run', '--help'], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        for flag in ('--selected', '--base', '--layer'):
            self.assertIn(flag, result.stdout)


class Plan(SelectedBase):
    def test_no_changes_and_no_base_is_blocked_with_a_hint(self):
        self.assert_blocked_without_events(self.run_step('--selected'), hint='--base')
        self.assertFalse(self.marker.exists())

    def test_a_plan_without_a_test_check_is_blocked(self):
        self.reconfigure(unit={'kind': 'lint'})
        self.change()
        self.assert_blocked_without_events(self.run_step('--selected'))

    def test_a_plan_with_two_test_checks_is_blocked(self):
        second = {'id': 'unit2', 'kind': 'test', 'argv': [sys.executable, '-c', PASSING]}
        self.reconfigure(checks=[second], rules=[{'paths': ['src/**', 'tests/**'], 'checks': ['unit', 'unit2']}])
        self.change()
        self.assert_blocked_without_events(self.run_step('--selected'))

    def test_a_layer_error_is_blocked(self):
        config = yaml.safe_load(self.machine_config.read_text(encoding='utf-8'))
        config['layer_rules'] = [{'match': ['/nonexistent-skillsync-fixture/**'], 'use': ['core']}]   # no rule for the project
        self.machine_config.write_text(yaml.safe_dump(config, sort_keys=False), encoding='utf-8')
        self.change()
        self.assert_blocked_without_events(self.run_step('--selected'))
        self.assertFalse(self.marker.exists())


class Narrowed(SelectedBase):
    def test_the_narrowed_check_runs_as_the_command_of_the_step(self):
        self.change()
        result = self.run_step('--selected')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(self.marker.exists(), 'the selector did not run')
        self.assertEqual(self.recorded(self.narrow_record)['names'], ['test_a', 'test_b'])
        self.assertFalse(self.full_record.exists())
        selection = self.start_event(1)['selection']
        self.assertIs(selection['narrowed'], True)
        self.assertEqual(selection['count'], 2)
        self.assertIsNone(selection['fallback_reason'])
        self.assertRegex(selection['digest'], r'^[0-9a-f]{64}$')
        listing = smart.in_project(self.root, selection['list'])
        self.assertEqual(listing.resolve(), child(self.step_dir, '1.selection.json').resolve())
        text = listing.read_text(encoding='utf-8')
        for name in smart.MODULES:
            self.assertIn(name, text)
        self.assertNotIn('tests.test_a', json.dumps(self.start_event(1)))   # the names are in the list file, not in the event
        log = smart.in_project(self.root, selection['log'])
        self.assertEqual(log.resolve().parent, self.step_dir.resolve())
        self.assertRegex(log.name, smart.LOG_NAME)

    def test_the_narrowed_check_takes_cwd_from_the_narrowed_check(self):
        self.write('sub/tests/test_c.py', '')
        self.reconfigure(modules=('tests.test_c',), unit={'cwd': 'sub'})
        self.change()
        result = self.run_step('--selected')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        record = self.recorded(self.narrow_record)
        self.assertEqual(record['names'], ['test_c'])
        self.assertEqual(Path(record['cwd']).resolve(), (self.root / 'sub').resolve())

    def test_the_narrowed_run_obeys_the_limit_of_test_run(self):
        self.reconfigure(run_argv=self.run_argv() + ['--sleep', '30'])   # run_timeout 77 and the check timeout 300 are longer than --timeout
        self.change()
        began = time.monotonic()
        result = self.run_step('--selected', '--timeout', '3')
        self.assertEqual(result.returncode, 124, result.stdout + result.stderr)
        self.assertLess(time.monotonic() - began, 25)
        self.assertIs(self.start_event(1)['selection']['narrowed'], True)

    def test_two_attempts_in_a_row_have_their_own_list_files(self):
        self.change()
        for number in (1, 2):   # no subTest: a failing first attempt stops here, the check below speaks only of the second one
            result = self.run_step('--selected')
            self.assertEqual(result.returncode, 0, f'attempt {number}: ' + result.stdout + result.stderr)
            listing = smart.in_project(self.root, self.start_event(number)['selection']['list'])
            self.assertEqual(listing.resolve(), child(self.step_dir, f'{number}.selection.json').resolve())
            self.assertTrue(listing.is_file())
        self.assertTrue(child(self.step_dir, '1.selection.json').is_file(), 'the second attempt replaced the list of the first')


@needs_flock
class StepLock(SelectedBase):
    """The lock of the step (`test-run:<root>:<step>`, a resource of `quality._locks`) is held while the narrowed command runs."""

    def resource(self, step='F1'):
        return 'test-run:' + str(self.root.resolve()) + ':' + step

    def test_control_the_probe_sees_the_lock_of_a_plain_command(self):
        # the probe can say both: the lock of this step is held, the lock of another step is free
        for step, expected in (('F1', 'locked'), ('F9', 'free')):
            with self.subTest(step=step):
                result = self.run_step('--', *self.run_argv(), '--lock-resource', self.resource(step))
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.recorded(self.narrow_record)['lock'], expected)

    def test_the_narrowed_command_runs_under_the_lock_of_the_step(self):
        self.reconfigure(run_argv=self.run_argv() + ['--lock-resource', self.resource()])
        self.change()
        result = self.run_step('--selected')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        record = self.recorded(self.narrow_record)
        self.assertEqual(record['names'], ['test_a', 'test_b'])
        self.assertEqual(record['lock'], 'locked')


class Full(SelectedBase):
    def assert_full_selection(self, selection, reason):
        self.assertIs(selection['narrowed'], False)
        self.assertEqual(selection['fallback_reason'], reason)
        self.assertIsNone(selection['count'])
        self.assertIsNone(selection['digest'])
        self.assertIsNone(selection['list'])
        self.assertEqual(sorted(p.name for p in self.step_dir.glob('*.selection.json')), [])

    def test_a_failing_selector_gives_a_full_run_under_the_limit_of_test_run(self):
        # the check and the selector have a limit of 1 s, the full command sleeps 2.5 s: only the limit of test-run (60 s) lets it pass
        self.reconfigure(mode='exit', timeout=1, unit={'timeout': 1, 'argv': self.full_argv() + ['--sleep', '2.5']})
        self.change()
        result = self.run_step('--selected', '--timeout', '60')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(self.marker.exists(), 'the selector did not run')
        self.assertTrue(self.full_record.exists(), 'the full command did not run')
        self.assertFalse(self.narrow_record.exists())
        selection = self.start_event(1)['selection']
        self.assert_full_selection(selection, 'exit')
        self.assertTrue(smart.in_project(self.root, selection['log']).is_file())

    def test_without_the_key_the_full_check_runs_as_inactive(self):
        del self.manifest['workflow']['testing']['selector']
        self.save()
        self.git('add', '-A', '.')
        self.git('commit', '-qm', 'no selector')
        self.change()
        result = self.run_step('--selected')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(self.marker.exists())
        self.assertTrue(self.full_record.exists())
        self.assert_full_selection(self.start_event(1)['selection'], 'inactive')


class ImportBudget(unittest.TestCase):
    def test_help_of_test_run_does_not_load_the_selection_module(self):
        loaded = budget.loaded_modules(['test-run', '--help'])
        self.assertIn('skillsync_workflow.testing.test_run', loaded)   # the probe sees the modules of the command
        self.assertNotIn('skillsync_workflow.selection', loaded)


if __name__ == '__main__':
    unittest.main()
