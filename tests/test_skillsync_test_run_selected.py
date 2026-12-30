"""TESTSCOPE K10: `skillsync test-run --selected` (spec 2026-12-28-core-2120-testscope, point 4, decision Q9a).

The project of `SelectorFixture` (`test_skillsync_smart_selection`): one test check `unit`, a rule `src/**`, `tests/**` -> `unit` and a selector
stand-in narrowing it. The step is `F1` of the run `R1`; the events of an attempt are `.skillsync/runs/R1/tests/F1/<n>.jsonl`. The reader of the
events keeps only the known fields of `start`, so `selection` is read from the raw first line of the attempt file.
"""
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_skillsync_smart_selection as smart  # noqa: E402  (a module, not its classes: the loader would run them twice)
import test_skillsync_import_budget as budget  # noqa: E402
from layers_helpers import needs_flock, needs_os_symlinks, needs_posix  # noqa: E402
from test_skillsync_workflow import CLI  # noqa: E402
from tmp_paths import child  # noqa: E402

import yaml  # noqa: E402

PASSING = "print('Ran 2 tests in 0.01s'); print('OK')"
LIMIT = 16 * 1024   # MAX_LINE of the events file


def alive(pid):
    """Is the process running (a zombie is not)."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:
        return Path(f'/proc/{pid}/stat').read_text().split(') ', 1)[1].split()[0] != 'Z'
    except OSError:
        return not Path('/proc').is_dir()


def end_group_of(pid):
    try:
        group = os.getpgid(pid)
        if group != os.getpgrp():
            os.killpg(group, signal.SIGKILL)
    except ProcessLookupError:
        pass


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
        self.assert_blocked_without_events(self.run_step('--selected'), hint='exactly one test check in the plan, found 0')

    def test_a_plan_with_two_test_checks_is_blocked(self):
        second = {'id': 'unit2', 'kind': 'test', 'argv': [sys.executable, '-c', PASSING]}
        self.reconfigure(checks=[second], rules=[{'paths': ['src/**', 'tests/**'], 'checks': ['unit', 'unit2']}])
        self.change()
        self.assert_blocked_without_events(self.run_step('--selected'), hint='exactly one test check in the plan, found 2 (unit, unit2)')

    def test_a_layer_error_is_blocked(self):
        config = yaml.safe_load(self.machine_config.read_text(encoding='utf-8'))
        config['layer_rules'] = [{'match': ['/nonexistent-skillsync-fixture/**'], 'use': ['core']}]   # no rule for the project
        self.machine_config.write_text(yaml.safe_dump(config, sort_keys=False), encoding='utf-8')
        self.change()
        self.assert_blocked_without_events(self.run_step('--selected'), hint='layer_rules')
        self.assertFalse(self.marker.exists())

    def test_a_configuration_error_of_testing_is_blocked(self):
        for change, hint in (({'timeout': 0}, 'testing.selector.timeout'), ({'narrows': 'ghost'}, 'ghost')):
            with self.subTest(change=change):
                self.reconfigure(**change)
                self.change()
                self.assert_blocked_without_events(self.run_step('--selected'), hint=hint)
                self.assertFalse(self.marker.exists())
                self.write('src/mod.py', 'old\n')

    def test_an_env_of_the_check_that_is_no_mapping_of_strings_is_blocked(self):
        self.reconfigure(unit={'_env': {'FIXTURE_FLAG': 5}})
        self.change()
        self.assert_blocked_without_events(self.run_step('--selected'), hint='_env')


    def test_an_empty_base_is_blocked(self):
        self.change()   # local changes exist: without the check an empty --base would narrow by them alone
        for base in ('', '   '):
            with self.subTest(base=base):
                self.assert_blocked_without_events(self.run_step('--selected', '--base', base), hint='--base is empty')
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
        self.assertNotIn('test_a', self.start_event(1)['command'])   # also not as arguments of the recorded command
        self.assertEqual([(item['name'], item['reasons']) for item in json.loads(text)['modules']], [(name, ['changed']) for name in smart.MODULES])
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

    def test_a_committed_step_is_selected_with_base_and_an_explicit_layer(self):
        before = self.git('rev-parse', 'HEAD')
        self.change()
        self.git('add', '-A', '.')
        self.git('commit', '-qm', 'the step')
        result = self.run_step('--selected', '--base', before, '--layer', f'core={self.library}')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIs(self.start_event(1)['selection']['narrowed'], True)
        self.assertIn('--base=' + before, self.recorded(self.marker)['argv'])

    def test_the_layer_of_the_flag_replaces_the_configured_one(self):
        other = self.base / 'other-library'
        shutil.copytree(self.library, other)
        (other / 'workflow').mkdir(exist_ok=True)
        (other / 'workflow' / 'defaults.yaml').write_text(yaml.safe_dump({'testing': {'wide_paths': ['src/**']}}), encoding='utf-8')
        self.change()
        result = self.run_step('--selected')   # control: the configured layer knows no wide path, the run is narrowed
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIs(self.start_event(1)['selection']['narrowed'], True)
        result = self.run_step('--selected', '--layer', f'core={other}')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.start_event(2)['selection']['fallback_reason'], 'inactive')
        self.assertIn('fallback-plan', result.stderr)

    def test_the_manifest_of_the_flag_replaces_the_one_of_the_project(self):
        inside = (self.root / '.github' / '.skillsync.yaml').read_text(encoding='utf-8')
        manifest = yaml.safe_load(inside)
        argv = manifest['workflow']['testing']['selector']['argv']
        argv.remove('tests.test_a')
        outside = self.base / 'outside-manifest.yaml'
        outside.write_text(yaml.safe_dump(manifest), encoding='utf-8')
        self.change()
        result = self.run_step('--selected', '--manifest', outside)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.recorded(self.narrow_record)['names'], ['test_b'])

    def test_an_edit_during_the_selection_is_warned_about(self):
        warning = 'files changed while the tests were being selected'
        self.change()
        result = self.run_step('--selected')   # control: an untouched tree gives no warning
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn(warning, result.stderr)
        script = self.base / 'editing-selector.py'
        answer = {'status': 'PASS', 'modules': [{'name': 'tests.test_a', 'reasons': ['changed']}], 'uncertain': False}
        script.write_text("import pathlib\npathlib.Path('src/late.py').write_text('late\\n', encoding='utf-8')\n"
                          f"print({json.dumps(answer)!r})\n", encoding='utf-8')
        self.write('src/mod.py', 'old\n')
        self.reconfigure(argv=[sys.executable, str(script)])
        self.change()
        result = self.run_step('--selected')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue((self.root / 'src' / 'late.py').is_file(), 'the selector stand-in did not edit the tree')
        self.assertIn(warning, result.stderr)

    def test_a_check_with_a_shell_command_runs_through_the_shell(self):
        script = self.base / 'shell-check.py'
        script.write_text(PASSING + '\n', encoding='utf-8')
        command = f'"{sys.executable}" "{script}" && echo through-the-shell'
        del self.manifest['workflow']['testing']['selector']
        check = self.manifest['workflow']['validation']['checks'][0]
        del check['argv']
        check['command'] = command
        self.save()
        self.git('add', '-A', '.')
        self.git('commit', '-qm', 'a shell check')
        self.change()
        result = self.run_step('--selected')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('through-the-shell', result.stdout)
        self.assertEqual(self.start_event(1)['command'], command)
        self.assertIn('no selector configured', result.stderr)

    @needs_posix
    def test_sigterm_during_the_selector_ends_its_tree_and_blocks(self):
        pid_file = self.base / 'selector-child.pid'
        self.reconfigure(mode='sleep', extra=('--pid-file', str(pid_file)), timeout=60)
        self.change()
        process = subprocess.Popen([sys.executable, str(CLI), 'test-run', str(self.root), '--run', 'R1', '--step', 'F1', '--selected'],
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=self.root)
        self.addCleanup(process.kill)
        deadline = time.monotonic() + 30
        while not (pid_file.is_file() and pid_file.read_text(encoding='utf-8')):
            self.assertLess(time.monotonic(), deadline, 'the selector stand-in did not start')
            self.assertIsNone(process.poll(), 'test-run ended before the signal')
            time.sleep(.05)
        sleeper = int(pid_file.read_text(encoding='utf-8'))
        self.addCleanup(end_group_of, sleeper)   # a failing test must not leave the stand-in running
        process.send_signal(signal.SIGTERM)
        _out, err = process.communicate(timeout=30)
        self.assertEqual(process.returncode, 2, err)
        self.assertIn('BLOCKED: interrupted before the tests started', err)
        self.assertEqual(self.attempts(), [])
        deadline = time.monotonic() + 5
        while alive(sleeper):
            self.assertLess(time.monotonic(), deadline, f'the child {sleeper} of the selector is still alive')
            time.sleep(.05)

    def test_the_narrowed_run_takes_env_from_the_narrowed_check(self):
        seen = self.base / 'env.txt'
        script = ("import os, pathlib, sys; pathlib.Path(sys.argv[1]).write_text(os.environ.get('FIXTURE_FLAG', 'unset'), encoding='utf-8'); "
                  "print('Ran 2 tests in 0.01s'); print('OK')")
        self.reconfigure(run_argv=[sys.executable, '-c', script, str(seen)], unit={'_env': {'FIXTURE_FLAG': 'from-the-check'}})
        self.change()
        result = self.run_step('--selected')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(seen.read_text(encoding='utf-8'), 'from-the-check')

    def test_missing_prerequisites_of_the_narrowed_check_stop_the_run(self):
        for unit in ({'requires_env': ['TESTSCOPE_FIXTURE_UNSET']}, {'requires_executables': ['no-such-program-testscope']}):
            with self.subTest(unit=unit):
                self.reconfigure(unit=unit)
                self.change()
                result = self.run_step('--selected')
                self.assertEqual(result.returncode, 127, result.stdout + result.stderr)
                self.assertIn('Missing prerequisites', result.stderr)
                self.assertFalse(self.narrow_record.exists())
                self.assertFalse(self.full_record.exists())
                self.assertEqual(self.attempts(), [])
                self.write('src/mod.py', 'old\n')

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

    def test_the_resources_of_the_narrowed_check_are_locked_too(self):
        resource = 'testscope-' + self.base.name   # unique: the directory of the locks is shared by every run on the machine
        self.reconfigure(run_argv=self.run_argv() + ['--lock-resource', resource], unit={'resources': [resource]})
        self.change()
        result = self.run_step('--selected')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.recorded(self.narrow_record)['lock'], 'locked')


class Skips(SelectedBase):
    """`allow_skips` of the recorder: the flag, or `allow_skips: true` of the narrowed check; `start` names the source."""

    SKIPPING = "print('Ran 2 tests in 0.01s'); print('OK (skipped=1)')"

    def run_skipping(self, *args, **unit):
        self.reconfigure(mode='exit', unit={'argv': [sys.executable, '-c', self.SKIPPING], **unit})
        self.change()
        return self.run_step('--selected', *args)

    def test_skips_without_permission_are_blocked(self):
        result = self.run_skipping()
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        start = self.start_event(1)
        self.assertNotIn('allowSkips', start)
        self.assertNotIn('allowSkipsSource', start)

    def test_the_check_or_the_flag_allows_skips(self):
        for number, (args, unit, source) in enumerate((((), {'allow_skips': True}, 'config'), (('--allow-skips',), {}, 'cli')), 1):
            with self.subTest(source=source):
                result = self.run_skipping(*args, **unit)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                start = self.start_event(number)
                self.assertIs(start['allowSkips'], True)
                self.assertEqual(start['allowSkipsSource'], source)
                self.write('src/mod.py', 'old\n')


class Full(SelectedBase):
    def assert_full_selection(self, selection, reason):
        self.assertIs(selection['narrowed'], False)
        self.assertEqual(selection['fallback_reason'], reason)
        self.assertIsNone(selection['count'])
        self.assertIsNone(selection['digest'])
        self.assertIsNone(selection['list'])
        self.assertEqual(sorted(p.name for p in self.step_dir.glob('*.selection.json')), [])

    def test_a_failing_selector_gives_a_full_run_under_the_limit_of_test_run(self):
        # the check has a limit of 1 s, the full command sleeps 2.5 s: only the limit of test-run (60 s) lets it pass
        self.reconfigure(mode='exit', timeout=5, unit={'timeout': 1, 'argv': self.full_argv() + ['--sleep', '2.5']})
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

    def test_a_fallback_plan_runs_in_full_as_inactive_without_starting_the_selector(self):
        self.change()
        self.write('unmapped.txt', 'new\n')
        result = self.run_step('--selected')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(self.marker.exists())
        self.assertTrue(self.full_record.exists())
        self.assert_full_selection(self.start_event(1)['selection'], 'inactive')

    @needs_os_symlinks
    def test_a_linked_cache_directory_gives_a_full_run_and_nothing_is_written_through_it(self):
        outside = self.base / 'outside-cache'
        outside.mkdir()
        cache = self.root / '.skillsync' / 'cache'
        cache.mkdir(parents=True)
        (cache / 'smart-test').symlink_to(outside, target_is_directory=True)
        self.change()
        result = self.run_step('--selected')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(self.marker.exists(), 'the selector started without its {files_from} file')
        self.assertTrue(self.full_record.exists())
        self.assert_full_selection(self.start_event(1)['selection'], 'exit')
        self.assertEqual(list(outside.iterdir()), [])


class ImportBudget(unittest.TestCase):
    def test_help_of_test_run_does_not_load_the_selection_module(self):
        loaded = budget.loaded_modules(['test-run', '--help'])
        self.assertIn('skillsync_workflow.testing.test_run', loaded)   # the probe sees the modules of the command
        self.assertNotIn('skillsync_workflow.selection', loaded)


if __name__ == '__main__':
    unittest.main()
