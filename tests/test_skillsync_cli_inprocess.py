"""180-K, CORE-2600-M0D: `tests/cli_inprocess` answers like the real `skillsync` wrapper and leaves the test process as it found it.

Parity: the same arguments give the same return code, stdout and stderr in this process and in a subprocess. `run_cli`: version, a BLOCKED answer, an
argparse error. `skillsync_cli`: a table of rows for every command that may run in process (`IN_PROCESS_COMMANDS`), each with the expected code and a
marker of the output; both modes get the same environment and standard input.
Isolation: cwd, environment, argv, sys.path, streams (also stdin), signal handlers, warning filters and modules loaded from outside the package are
restored, also after an exception and an interrupt.
Two calls in one process give the same answer as two subprocesses.
Pilot modules: every name of their `SUBPROCESS_ONLY` exists, and without the switch its calls go through the wrapper, the others stay here."""
import importlib
import json
import os
import signal
import subprocess
import sys
import tempfile
import types
import unittest
import warnings
from pathlib import Path
from unittest import mock

import cli_inprocess
from cli_inprocess import IN_PROCESS_COMMANDS, SUBPROCESS_SWITCH, run_cli, skillsync_cli
from tmp_paths import descend

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / 'skillsync'


def child(argv, cwd=None, env=None):
    return subprocess.run([sys.executable, str(CLI), *argv], capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=cwd,
                          env={**os.environ, 'COLUMNS': '80', **(env or {})}, timeout=60)


class Parity(unittest.TestCase):
    def same(self, argv, **kw):
        mine, theirs = run_cli(argv, **kw), child(argv, **kw)
        self.assertEqual((mine.returncode, mine.stdout, mine.stderr), (theirs.returncode, theirs.stdout, theirs.stderr))
        return mine

    def test_version(self):
        self.assertEqual(self.same(['--version']).returncode, 0)

    def test_an_argparse_error_is_exit_2_on_stderr(self):
        result = self.same(['no-such-command'])
        self.assertEqual(result.returncode, 2)
        self.assertIn('usage:', result.stderr)

    def test_a_blocked_answer_has_the_same_json_and_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self.same(['retro-scan', tmp, '--run-id', 'x', '--signals', '.skillsync/runs/x/in.json', '--json'], cwd=tmp)
        self.assertEqual(result.returncode, 2)

    def test_two_calls_in_one_process_equal_two_subprocesses(self):
        with tempfile.TemporaryDirectory() as tmp:
            argv = ['retro-scan', tmp, '--run-id', 'x', '--signals', 'nope.json', '--json']
            first, second = run_cli(argv, cwd=tmp), run_cli(argv, cwd=tmp)
            fresh = child(argv, cwd=tmp)
        self.assertEqual((first.returncode, first.stdout), (fresh.returncode, fresh.stdout))
        self.assertEqual((second.returncode, second.stdout), (fresh.returncode, fresh.stdout))


class Isolation(unittest.TestCase):
    def snapshot(self):
        return (os.getcwd(), dict(os.environ), list(sys.argv), list(sys.path), sys.stdin, sys.stdout, sys.stderr,
                {n: signal.getsignal(n) for n in (signal.SIGINT, signal.SIGTERM)}, list(warnings.filters))

    def fake_main(self, function):
        """Replaces `cli.main` for the rest of the test."""
        import skillsync_workflow.cli as cli
        patcher = mock.patch.object(cli, 'main', function)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_everything_is_restored_after_a_call(self):
        before = self.snapshot()
        with tempfile.TemporaryDirectory() as tmp:
            run_cli(['--version'], cwd=tmp, env={'SKILLSYNC_PROBE': 'x'})
        self.assertEqual(self.snapshot(), before)
        self.assertNotIn('SKILLSYNC_PROBE', os.environ)

    def test_the_environment_of_the_call_is_the_parent_plus_the_given_keys(self):
        os.environ['SKILLSYNC_PARENT_KEY'] = 'p'
        self.addCleanup(os.environ.pop, 'SKILLSYNC_PARENT_KEY', None)
        seen = {}
        import skillsync_workflow.cli as cli
        original = cli.main
        cli.main = lambda: seen.update(parent=os.environ.get('SKILLSYNC_PARENT_KEY'), given=os.environ.get('SKILLSYNC_GIVEN_KEY'), argv=list(sys.argv))
        self.addCleanup(setattr, cli, 'main', original)
        run_cli(['a', 'b'], env={'SKILLSYNC_GIVEN_KEY': 'g'})
        self.assertEqual(seen, {'parent': 'p', 'given': 'g', 'argv': ['skillsync', 'a', 'b']})

    def test_a_failure_restores_the_process_and_is_a_traceback_on_stderr(self):
        import skillsync_workflow.cli as cli
        original = cli.main
        before = self.snapshot()

        def boom():
            os.chdir(tempfile.gettempdir())
            os.environ['SKILLSYNC_LEAK'] = '1'
            sys.path.insert(0, '/nonexistent')
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
            raise RuntimeError('boom')
        cli.main = boom
        self.addCleanup(setattr, cli, 'main', original)
        result = run_cli(['x'])
        self.assertEqual(result.returncode, 1)
        self.assertIn('Traceback', result.stderr)
        self.assertIn('RuntimeError: boom', result.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_system_exit_values(self):
        import skillsync_workflow.cli as cli
        original = cli.main
        self.addCleanup(setattr, cli, 'main', original)
        for raised, code, text in ((None, 0, ''), (3, 3, ''), ('message', 1, 'message')):
            def fail(raised=raised):
                raise SystemExit(raised)
            cli.main = fail
            result = run_cli(['x'])
            self.assertEqual((result.returncode, result.stderr.strip()), (code, text), raised)

    def test_a_module_imported_from_the_working_directory_does_not_stay(self):
        import skillsync_workflow.cli as cli
        original = cli.main
        self.addCleanup(setattr, cli, 'main', original)
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / 'cli_probe_module.py').write_text('VALUE = 1\n', encoding='utf-8')

            def load():
                sys.path.insert(0, tmp)
                import cli_probe_module   # noqa: F401
            cli.main = load
            run_cli(['x'], cwd=tmp)
        self.assertNotIn('cli_probe_module', sys.modules)


    def test_a_module_of_the_package_stays_even_when_the_working_directory_is_the_repository(self):
        names = ('skillsync_workflow.cli_probe_inner', 'skillsync_workflow_probe_neighbour')   # of the package; only the same beginning
        for name in names:
            self.addCleanup(sys.modules.pop, name, None)

        def load():
            for name in names:   # stand-ins for a first import: no second copy of a real module is made
                module = types.ModuleType(name)
                module.__file__ = str(ROOT / (name.replace('.', '/') + '.py'))
                sys.modules[name] = module
        self.fake_main(load)
        run_cli(['x'], cwd=ROOT)
        self.assertEqual([name in sys.modules for name in names], [True, False])

    def test_a_standard_library_module_imported_by_the_call_stays_loaded(self):
        import skillsync_workflow.cli as cli
        original = cli.main
        self.addCleanup(setattr, cli, 'main', original)
        sys.modules.pop('colorsys', None)

        def load():
            import colorsys   # noqa: F401
        cli.main = load
        run_cli(['x'])
        self.assertIn('colorsys', sys.modules)   # dropping it would give the next import a second copy

    def test_a_keyboard_interrupt_stops_the_run_and_restores_the_process(self):
        import skillsync_workflow.cli as cli
        original = cli.main
        before = self.snapshot()

        def interrupt():
            os.environ['SKILLSYNC_LEAK'] = '1'
            raise KeyboardInterrupt
        cli.main = interrupt
        self.addCleanup(setattr, cli, 'main', original)
        with self.assertRaises(KeyboardInterrupt):
            run_cli(['x'])
        self.assertEqual(self.snapshot(), before)

    def test_output_has_unix_line_ends_and_a_fixed_width(self):
        result = run_cli(['--help'])
        self.assertNotIn('\r', result.stdout)
        os.environ['COLUMNS'] = '200'
        self.addCleanup(os.environ.pop, 'COLUMNS', None)
        wide_terminal = run_cli(['--help'])
        self.assertEqual(wide_terminal.stdout, result.stdout)

    def test_the_package_stays_loaded(self):
        run_cli(['--version'])
        self.assertIn('skillsync_workflow.cli', sys.modules)

    def test_input_is_the_standard_input_of_the_call_as_text_and_bytes(self):
        seen = []
        before = self.snapshot()
        self.fake_main(lambda: seen.append(sys.stdin.read()))
        run_cli(['x'], input='zażółć\ngęślą 日本\n')
        self.fake_main(lambda: seen.append(sys.stdin.buffer.read()))
        run_cli(['x'], input='zażółć\n')
        run_cli(['x'])
        self.assertEqual(seen, ['zażółć\ngęślą 日本\n', 'zażółć\n'.encode('utf-8'), b''])
        self.assertEqual(self.snapshot(), before)

    def test_stdin_is_restored_after_an_exception_and_an_interrupt(self):
        original = sys.stdin
        self.addCleanup(setattr, sys, 'stdin', original)
        for error in (RuntimeError('boom'), SystemExit(4), KeyboardInterrupt()):
            def fail(error=error):
                sys.stdin.read()
                raise error
            self.fake_main(fail)
            try:
                run_cli(['x'], input='text')
            except KeyboardInterrupt:
                pass
            self.assertIs(sys.stdin, original, repr(error))

    def test_replace_env_gives_exactly_the_given_environment(self):
        seen = {}
        before = self.snapshot()
        self.fake_main(lambda: seen.update(os.environ))
        run_cli(['x'], env={'SKILLSYNC_ONLY_KEY': 'o'}, replace_env=True)
        self.assertEqual(seen, {'SKILLSYNC_ONLY_KEY': 'o'})
        self.assertEqual(self.snapshot(), before)

    def test_warnings_are_filtered_like_in_a_new_interpreter(self):
        def warn():
            warnings.warn('hidden-in-a-child', DeprecationWarning)
            warnings.warn('shown-in-a-child', UserWarning)
        self.fake_main(warn)
        with warnings.catch_warnings():
            warnings.simplefilter('always')   # what a test runner may set
            before = list(warnings.filters)
            result = run_cli(['x'])
            self.assertEqual(warnings.filters, before)
        self.assertIn('shown-in-a-child', result.stderr)
        self.assertNotIn('hidden-in-a-child', result.stderr)


class Modes(unittest.TestCase):
    """`skillsync_cli`: which mode runs, and that both get the same arguments."""

    def setUp(self):
        patcher = mock.patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop(SUBPROCESS_SWITCH, None)
        self.completed = subprocess.CompletedProcess([], 7, b'out\n', b'err\n')

    def watch(self, argv, **kw):
        """(result, mock of `subprocess.run`, mock of `run_cli`) of one call with both replaced."""
        with mock.patch.object(cli_inprocess.subprocess, 'run', return_value=self.completed) as child_run, \
                mock.patch.object(cli_inprocess, 'run_cli', return_value=self.completed) as inside:
            result = skillsync_cli(argv, **kw)
        return result, child_run, inside

    def test_the_default_is_this_process(self):
        _, child_run, inside = self.watch(['leakcheck', '--help'])
        self.assertEqual((child_run.call_count, inside.call_count), (0, 1))

    def test_subprocess_only_goes_through_the_wrapper_with_the_same_interpreter(self):
        result, child_run, inside = self.watch(['leakcheck', Path('p')], subprocess_only=True, input='ż', cwd='somewhere', timeout=5)
        self.assertEqual((child_run.call_count, inside.call_count), (1, 0))
        self.assertEqual(child_run.call_args.args[0], [sys.executable, str(ROOT / 'skillsync'), 'leakcheck', 'p'])
        kw = child_run.call_args.kwargs
        self.assertEqual((kw['input'], kw['cwd'], kw['timeout']), ('ż'.encode('utf-8'), 'somewhere', 5))
        self.assertEqual((result.args, result.returncode, result.stdout, result.stderr), (['skillsync', 'leakcheck', 'p'], 7, 'out\n', 'err\n'))

    def test_the_switch_forces_a_subprocess_and_only_the_value_1(self):
        for value, expected in (('1', (1, 0)), ('0', (0, 1)), ('', (0, 1))):
            os.environ[SUBPROCESS_SWITCH] = value
            _, child_run, inside = self.watch(['leakcheck'])
            self.assertEqual((child_run.call_count, inside.call_count), expected, repr(value))
        os.environ[SUBPROCESS_SWITCH] = '1'   # a replaced environment of the call does not turn the switch off
        _, child_run, inside = self.watch(['leakcheck'], env={})
        self.assertEqual((child_run.call_count, inside.call_count), (1, 0))

    def test_a_subprocess_without_input_has_an_empty_standard_input_and_a_limit(self):
        _, child_run, _ = self.watch(['leakcheck'], subprocess_only=True)
        self.assertEqual((child_run.call_args.kwargs['input'], child_run.call_args.kwargs['timeout']), (b'', cli_inprocess.HANG_LIMIT_S))

    def test_both_modes_get_the_same_environment(self):
        os.environ.update({'SKILLSYNC_PARENT_KEY': 'p', 'COLUMNS': '200', 'PYTHONIOENCODING': 'latin-1'})
        inherited = {**os.environ, **cli_inprocess.CHILD_SETTINGS}
        given = {'SKILLSYNC_GIVEN_KEY': 'g', 'COLUMNS': '200', 'SKILLSYNC_PATH_VALUE': Path('p')}
        replaced = {'SKILLSYNC_GIVEN_KEY': 'g', 'SKILLSYNC_PATH_VALUE': 'p', **cli_inprocess.CHILD_SETTINGS}
        import skillsync_workflow.cli as cli
        for env, expected in ((None, inherited), (given, replaced)):
            seen = {}
            with mock.patch.object(cli, 'main', lambda: seen.update(os.environ)):
                skillsync_cli(['leakcheck'], env=env)
            _, child_run, _ = self.watch(['leakcheck'], env=env, subprocess_only=True)
            passed = child_run.call_args.kwargs['env']
            self.assertEqual(passed, expected)
            # Windows: `os.environ` holds the names in upper case
            self.assertEqual({os.path.normcase(k).upper() if os.name == 'nt' else k: v for k, v in passed.items()}, seen)

    def test_a_command_outside_the_list_is_refused_in_process(self):
        for argv in (['doctor'], ['link', '--dry-run'], ['--version'], ['--help'], []):
            with mock.patch.object(cli_inprocess, 'run_cli') as inside, self.assertRaises(ValueError, msg=argv):
                skillsync_cli(argv)
            self.assertEqual(inside.call_count, 0, argv)

    def test_a_command_outside_the_list_may_run_as_a_subprocess(self):
        result = skillsync_cli(['--version'], subprocess_only=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('skillsync ', result.stdout)

    def test_a_subprocess_that_does_not_return_in_time_raises(self):
        with self.assertRaises(subprocess.TimeoutExpired):
            skillsync_cli(['leakcheck', '--help'], subprocess_only=True, timeout=0.001)

    def test_crlf_is_undone_only_on_windows(self):
        self.assertEqual(cli_inprocess._decode(b'a\r\nb\r\r\nc\rd\n', windows=True), 'a\nb\r\nc\rd\n')
        self.assertEqual(cli_inprocess._decode(b'a\r\nb\n', windows=False), 'a\r\nb\n')
        self.assertEqual(cli_inprocess._decode(b'\xff'), '\ufffd')


class Conformance(unittest.TestCase):
    """The same code, stdout and stderr in both modes for every command of `IN_PROCESS_COMMANDS`. All names are synthetic and composed at runtime."""

    TERM = 'Żół' + 'wik'

    def setUp(self):
        patcher = mock.patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop(SUBPROCESS_SWITCH, None)   # the first call of `same` must stay in this process
        tmp = tempfile.TemporaryDirectory(prefix='cli-parity-')
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.env = {**os.environ, 'HOME': str(self.root), 'USERPROFILE': str(self.root), 'SKILLSYNC_CONFIG': str(self.root / 'machine.yaml')}
        self.write('identity.yaml', json.dumps({'schema': 1, 'layer': 'other', 'terms': [{'term': self.TERM, 'kind': 'org'}]}, ensure_ascii=False))
        self.write('targets.json', json.dumps({'mine': {'scope': 'public', 'kind': 'core'}, 'other': {'scope': 'private'}}))
        self.write('clean.md', 'czysty opis: zażółć gęślą jaźń\n')
        self.write('foreign.md', 'klient %s\n' % self.TERM)
        self.write('broken.yaml', 'schema: [unclosed\n')
        self.inputs = ['--identity', 'identity.yaml', '--targets-json', 'targets.json', '--target', 'mine']

    def write(self, name, text):
        path = descend(self.root, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')

    def same(self, argv, code, stream, marker, input=None):
        real = subprocess.run
        spawned = []

        def spy(args, *a, **kw):
            if args[:2] == [sys.executable, str(cli_inprocess.WRAPPER)]:
                spawned.append(args)
            return real(args, *a, **kw)

        with mock.patch.object(subprocess, 'run', spy):
            inside = skillsync_cli(argv, cwd=self.root, env=self.env, input=input)
            self.assertEqual(spawned, [], 'the first call must stay in this process')
            outside = skillsync_cli(argv, cwd=self.root, env=self.env, input=input, subprocess_only=True)
            self.assertEqual(len(spawned), 1, 'the second call must be a subprocess')
        self.assertEqual((inside.args, inside.returncode, inside.stdout, inside.stderr),
                         (outside.args, outside.returncode, outside.stdout, outside.stderr))
        self.assertEqual(inside.returncode, code, inside.stdout + inside.stderr)
        self.assertIn(marker, getattr(inside, stream))
        return inside

    def rows(self, rows):
        for row in rows:
            with self.subTest(argv=row[0], input=row[4:]):
                self.same(*row)

    def test_every_command_of_the_list_is_registered(self):
        self.assertEqual(IN_PROCESS_COMMANDS, ('leakcheck', 'attribution', 'resources', 'leakguard'))
        for command in IN_PROCESS_COMMANDS:
            with self.subTest(command):
                self.same([command, '--help'], 0, 'stdout', f'usage: skillsync {command}')

    def test_leakcheck(self):
        self.rows([
            (['leakcheck', '--no-such-flag'], 2, 'stderr', 'unrecognized arguments'),
            (['leakcheck', '--text', 'foreign.md', *self.inputs], 1, 'stderr', 'identity-org'),
            (['leakcheck', '--text', 'clean.md', *self.inputs], 0, 'stdout', 'leakcheck: PASS'),
            (['leakcheck', '--text', 'żadnego-pliku.md', *self.inputs], 2, 'stderr', 'Not a file: żadnego-pliku.md'),
        ])

    def test_leakcheck_of_standard_input_with_non_ascii_text(self):
        argv = ['leakcheck', '--stdin', *self.inputs]
        self.rows([
            (argv, 1, 'stderr', '<stdin> 2:', 'zażółć 日本\nklient %s\n' % self.TERM),   # the term is found only if the bytes arrive as UTF-8
            (argv, 0, 'stdout', 'leakcheck: PASS', 'zażółć gęślą jaźń — 日本\n'),
            (argv, 2, 'stderr', 'The text is empty'),   # without `input` the standard input is empty
        ])

    def test_leakcheck_of_a_repository_with_git_as_a_child_process(self):
        for command in (['git', 'init', '-q'], ['git', 'add', 'foreign.md']):
            subprocess.run(command, cwd=self.root, env=self.env, check=True, capture_output=True, timeout=60)
        self.same(['leakcheck', '--staged', *self.inputs], 1, 'stderr', 'foreign.md')

    def test_attribution(self):
        settings = '.claude/settings.json'
        self.rows([
            (['attribution', '--no-such-flag'], 2, 'stderr', 'unrecognized arguments'),
            (['attribution', '--print-managed'], 0, 'stderr', 'managed settings file'),
            (['attribution'], 1, 'stdout', 'AI attribution on or unset'),
            (['attribution', '--user', '--dry-run'], 0, 'stdout', '[dry-run] Would update'),
        ])
        self.write(settings, json.dumps({'attribution': {'commit': '', 'pr': ''}}))
        self.same(['attribution'], 0, 'stdout', 'AI attribution off')
        self.write(settings, '{broken')
        self.same(['attribution'], 1, 'stdout', '[error]')

    def test_resources(self):
        self.rows([
            (['resources', '--max', '0'], 2, 'stderr', 'a number 1-'),
            (['resources', '--no-such-flag'], 2, 'stderr', 'unrecognized arguments'),
        ])

    def test_resources_report_apart_from_the_readings_of_the_machine(self):
        """Load and free memory change between two calls, so only the fields that come from the configuration are compared."""
        def report(config):
            """The fields of the report for this machine config, the same in both modes."""
            self.write('machine.yaml', config)
            reports = []
            for subprocess_only in (False, True):
                done = skillsync_cli(['resources', '--json'], cwd=self.root, env=self.env, subprocess_only=subprocess_only)
                self.assertEqual((done.returncode, done.stderr), (0, ''))
                data = json.loads(done.stdout)
                reports.append({key: data[key] for key in ('schema', 'running', 'max', 'writers', 'limitSource', 'warnings')})
            self.assertEqual(reports[0], reports[1])
            return reports[0]

        valid = report('limits: {subagents: 7}\n')
        self.assertEqual((valid['max'], valid['warnings']), (7, []))
        broken = report('limits: [unclosed\n')
        self.assertNotEqual(broken['max'], 7)
        self.assertTrue(broken['warnings'], broken)

    def test_leakguard(self):
        self.rows([
            (['leakguard', 'no-such-action'], 2, 'stderr', 'invalid choice'),
            (['leakguard', 'patterns', '--target-patterns', 'broken.yaml'], 2, 'stdout', '"status": "BLOCKED"'),
            (['leakguard', 'patterns'], 0, 'stdout', '"status": "PASS"'),
        ])


class PilotSubprocessOnly(unittest.TestCase):
    """`SUBPROCESS_ONLY` of a pilot module: its cases are run for real, with `subprocess.run` and `run_cli` observed."""

    def setUp(self):
        patcher = mock.patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop(SUBPROCESS_SWITCH, None)

    def modes(self, case_class, method, command):
        """(wrapper starts, in-process calls) of `command` made by one case."""
        real_run, spawned = subprocess.run, []

        def spy(args, *a, **kw):
            if list(args[:3]) == [sys.executable, str(cli_inprocess.WRAPPER), command]:
                spawned.append(args)
            return real_run(args, *a, **kw)

        result = unittest.TestResult()
        with mock.patch.object(subprocess, 'run', spy), mock.patch.object(cli_inprocess, 'run_cli', wraps=cli_inprocess.run_cli) as inside:
            unittest.TestSuite([case_class(method)]).run(result)
        self.assertEqual((result.testsRun, result.errors, result.failures, result.skipped), (1, [], [], []))
        return len(spawned), len([call for call in inside.call_args_list if call.args[0][0] == command])

    def check(self, module_name, command, in_process_case):
        module = importlib.import_module(module_name)
        self.assertTrue(module.SUBPROCESS_ONLY, 'at least one case of the command goes through the wrapper')
        for name in (*module.SUBPROCESS_ONLY, in_process_case):
            class_name, method = name.split('.')
            self.assertTrue(method.startswith('test_') and callable(getattr(getattr(module, class_name, None), method, None)), name)
        for name in module.SUBPROCESS_ONLY:
            with self.subTest(name):
                class_name, method = name.split('.')
                spawned, inside = self.modes(getattr(module, class_name), method, command)
                self.assertGreater(spawned, 0)
                self.assertEqual(inside, 0)
        self.assertNotIn(in_process_case, module.SUBPROCESS_ONLY)
        class_name, method = in_process_case.split('.')
        spawned, inside = self.modes(getattr(module, class_name), method, command)
        self.assertEqual(spawned, 0)
        self.assertGreater(inside, 0)

    def test_leakcheck_text(self):
        self.check('test_skillsync_leakcheck_text', 'leakcheck', 'TextCliTests.test_clean_file_passes_with_exit_0')

    def test_attribution(self):
        self.check('test_skillsync_attribution', 'attribution', 'UserCommandTests.test_print_managed_prints_the_object_only')

    def test_limits_config(self):
        self.check('test_skillsync_limits_config', 'resources', 'CommandLine.test_json_has_the_new_fields')


if __name__ == '__main__':
    unittest.main()
