"""180-K, CORE-2600-M0D: `tests/cli_inprocess` answers like the real `skillsync` wrapper and leaves the test process as it found it.

Parity: the same arguments give the same return code, stdout and stderr in this process and in a subprocess. `run_cli`: version, a BLOCKED answer, an
argparse error. `skillsync_cli`: a table of rows for every command that may run in process (`IN_PROCESS_COMMANDS`), each with the expected code and a
marker of the output; both modes get the same environment and standard input.
Isolation: cwd, environment, argv, sys.path, streams (also stdin), signal handlers, warning filters and modules loaded from outside the package are
restored, also after an exception and an interrupt.
Two calls in one process give the same answer as two subprocesses.
Added commands (`CAPTURED_COMMANDS`): two calls here and one subprocess give the same answer; output written to the descriptors is in the result,
a lone surrogate on a strict stdout fails alike, caches of `dashboard` see a changed file, memories of once-per-process warnings start empty.
Transport (`tracker_transport`): its patches are gone after every call, and both modes refuse and note a connection outside the loopback.
Pilot modules: every name of their `SUBPROCESS_ONLY` exists, and without the switch its calls go through the wrapper, the others stay here.
The tracker stub module: the same for its `SUBPROCESS_ONLY` (with the transport script in front of the wrapper) and for its `fifo` kind."""
import faulthandler
import http.client
import importlib
import inspect
import io
import json
import os
import re
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import types
import unittest
import warnings
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import cli_inprocess
import tracker_transport
from cli_inprocess import CAPTURED_COMMANDS, IN_PROCESS_COMMANDS, SUBPROCESS_SWITCH, run_cli, skillsync_cli
from tmp_paths import descend
import test_skillsync_milestone_check as milestone_files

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
        self.assertFalse('SKILLSYNC_PROBE' in os.environ, 'the probe is not left in the environment')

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


class StreamNewlines(unittest.TestCase):
    '''The stream of a call in this process turns LF into CRLF before it encodes on Windows, as the text stream of a child does: an encoding
    error names a position in the text after that.'''

    def written(self, linesep, text):
        with mock.patch.object(os, 'linesep', linesep):
            stream = cli_inprocess._Stream()
        stream.write(text)
        stream.flush()
        return stream, stream.buffer.getvalue()

    def test_windows_turns_every_lf_into_crlf_and_the_text_gives_it_back(self):
        stream, raw = self.written('\r\n', 'a\nb\n')
        self.assertEqual((raw, stream.text()), (b'a\r\nb\r\n', 'a\nb\n'))

    def test_a_posix_stream_keeps_lf(self):
        stream, raw = self.written('\n', 'a\nb\n')
        self.assertEqual((raw, stream.text()), (b'a\nb\n', 'a\nb\n'))

    def test_the_position_of_an_encoding_error_counts_the_crlf(self):
        with mock.patch.object(os, 'linesep', '\r\n'):
            stream = cli_inprocess._Stream(errors='strict')
        with self.assertRaises(UnicodeEncodeError) as caught:
            stream.write('a\nb\n\ud800')
        self.assertEqual(caught.exception.start, 6)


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
        for argv in (['doctor'], ['link', '--dry-run'], ['--version'], ['--help'], [], ['dashboard', 'serve'], ['dashboard', 'metrics', '.', 'r'],
                     ['dashboard'], ['dashboard', '--help'], ['tracker', '.', '--operation', 'read', '--run'], ['tracker', '--help'], ['milestone'],
                     ['milestone', '--help'], ['approvals', 'wait', '.'], ['leakcheck-other'], ['statusx']):
            with mock.patch.object(cli_inprocess, 'run_cli') as inside, self.assertRaises(ValueError, msg=argv):
                skillsync_cli(argv)
            self.assertEqual(inside.call_count, 0, argv)

    def test_a_read_of_the_trackers_without_a_transport_is_refused(self):
        for switch in ('', '1'):   # the switch must not turn the refusal into a call over the real network
            os.environ[SUBPROCESS_SWITCH] = switch
            for flag in ('--run', '--ru', '--r'):   # `argparse` accepts the abbreviations
                argv = ['milestone', 'tracker', '.', flag]
                with mock.patch.object(cli_inprocess, 'run_cli') as inside, mock.patch.object(cli_inprocess.subprocess, 'run') as child_run, \
                        self.assertRaises(ValueError, msg=(switch, flag)):
                    skillsync_cli(argv)
                self.assertEqual((inside.call_count, child_run.call_count), (0, 0), (switch, flag))

    def test_a_direct_run_cli_read_of_the_trackers_without_a_transport_is_refused(self):
        import skillsync_workflow.cli as cli
        for flag in ('--run', '--ru', '--r'):
            for replace_env in (False, True):
                with mock.patch.object(cli, 'main') as main, self.assertRaises(ValueError, msg=(flag, replace_env)):
                    run_cli(['milestone', 'tracker', '.', flag], env={'GH_TOKEN': 'stub' + 'direct'}, replace_env=replace_env)
                self.assertEqual(main.call_count, 0, (flag, replace_env))

    def test_a_read_of_the_trackers_with_a_transport_or_without_run_is_accepted(self):
        transport = tracker_transport.Transport(1, 'log')
        with mock.patch.object(tracker_transport, 'IN_PROCESS_POSSIBLE', True):
            for argv, kw in ((['milestone', 'tracker', '.', '--run'], {'transport': transport}), (['milestone', 'tracker', '.'], {}),
                             (['milestone', 'tracker', '.', '--json', '--'], {})):
                _, child_run, inside = self.watch(argv, **kw)
                self.assertEqual((child_run.call_count, inside.call_count), (0, 1), argv)
                self.assertEqual(inside.call_args.kwargs['transport'], kw.get('transport'))
        _, child_run, _ = self.watch(['milestone', 'tracker', '.', '--run'], subprocess_only=True)   # asked for in so many words
        self.assertEqual(child_run.call_args.args[0][:2], [sys.executable, str(cli_inprocess.WRAPPER)])

    def test_a_subprocess_with_a_transport_starts_the_transport_script_in_front_of_the_wrapper(self):
        transport = tracker_transport.Transport(4321, Path('log'), 2)
        for possible, kw in ((True, {'subprocess_only': True}), (False, {})):   # False: a Python without `ssl`
            with mock.patch.object(tracker_transport, 'IN_PROCESS_POSSIBLE', possible):
                _, child_run, inside = self.watch(['status', 'p'], transport=transport, **kw)
            self.assertEqual((child_run.call_count, inside.call_count), (1, 0), possible)
            self.assertEqual(child_run.call_args.args[0], [sys.executable, tracker_transport.SCRIPT, str(cli_inprocess.WRAPPER), 'status', 'p'])
            env = child_run.call_args.kwargs['env']
            self.assertEqual((env['STUB_PORT'], env['STUB_CONNECTIONS'], env['STUB_TIMEOUT']), ('4321', 'log', '2'))

    def test_only_the_added_commands_run_like_a_child_and_both_modes_get_the_asked_stdout(self):
        for argv, expected in ((['leakcheck'], False), (['leakguard', 'patterns'], False), (['status'], True), (['dashboard', 'show'], True)):
            _, _, inside = self.watch(argv)
            self.assertEqual((inside.call_args.kwargs['like_child'], inside.call_args.kwargs['stdout_errors']), (expected, 'backslashreplace'), argv)
        _, _, inside = self.watch(['status'], stdout_errors='strict')
        self.assertEqual((inside.call_args.kwargs['stdout_errors'], inside.call_args.kwargs['env']['PYTHONIOENCODING']), ('strict', 'utf-8:strict'))
        _, child_run, _ = self.watch(['status'], stdout_errors='strict', subprocess_only=True)
        self.assertEqual(child_run.call_args.kwargs['env']['PYTHONIOENCODING'], 'utf-8:strict')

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
        self.assertEqual(IN_PROCESS_COMMANDS, (('leakcheck',), ('attribution',), ('resources',), ('leakguard',), ('milestone', 'tracker'),
                                               ('milestone', 'list'), ('milestone', 'show'), ('milestone', 'graph'), ('milestone', 'check'),
                                               ('status',), ('dashboard', 'show')))
        self.assertEqual(CAPTURED_COMMANDS, IN_PROCESS_COMMANDS[4:])
        for command in IN_PROCESS_COMMANDS:
            with self.subTest(command):
                self.same([*command, '--help'], 0, 'stdout', f'usage: skillsync {" ".join(command)}')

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


def transport_targets():
    return (socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo, http.client.HTTPConnection.connect,
            http.client.HTTPSConnection.connect if tracker_transport.IN_PROCESS_POSSIBLE else None)


def outside_the_loopback():
    '''Every way out that the transport watches, towards addresses that must not be reached (documentation range, `.invalid`).'''
    def connect(method):
        with socket.socket() as sock:
            sock.settimeout(1)   # a transport that lets it through must fail the test, not hang it
            getattr(sock, method)(('192.0.2.1', 9))

    for label, call in (('connect', lambda: connect('connect')), ('connect_ex', lambda: connect('connect_ex')),
                        ('getaddrinfo', lambda: socket.getaddrinfo('lookup.example.invalid', 80)),
                        ('create_connection', lambda: socket.create_connection((b'bytes.example.invalid', 80), 1))):
        try:
            call()
            print(label, 'went out')
        except OSError as error:
            print(label, error)


class Patched(unittest.TestCase):
    '''A test that replaces `cli.main` and keeps the switch of the subprocesses off.'''

    def setUp(self):
        patcher = mock.patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop(SUBPROCESS_SWITCH, None)
        tmp = tempfile.TemporaryDirectory(prefix='cli-added-')
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def fake_main(self, function):
        import skillsync_workflow.cli as cli
        patcher = mock.patch.object(cli, 'main', function)
        patcher.start()
        self.addCleanup(patcher.stop)


@unittest.skipUnless(tracker_transport.IN_PROCESS_POSSIBLE, 'a Python without ssl runs the transport only in a subprocess')
class TransportInProcess(Patched):
    def transport(self):
        return tracker_transport.Transport(9, self.root / 'connections.jsonl', 1)

    def rows(self, log):
        return [json.loads(line) for line in log.read_text(encoding='utf-8').splitlines()]

    def test_the_patched_names_are_the_same_objects_after_every_way_out_of_a_call(self):
        before, own = transport_targets(), sorted(socket.socket.__dict__)
        for error in (None, RuntimeError('boom'), SystemExit(3), KeyboardInterrupt()):
            seen = []

            def main(error=error):
                seen.append(transport_targets())
                if error is not None:
                    raise error
            self.fake_main(main)
            try:
                skillsync_cli(['milestone', 'tracker', '.', '--run'], transport=self.transport())
            except KeyboardInterrupt:
                self.assertIsInstance(error, KeyboardInterrupt)
            self.assertEqual([old is new for old, new in zip(before, seen[0])], [False] * 5, repr(error))   # they were replaced
            self.assertEqual([old is new for old, new in zip(before, transport_targets())], [True] * 5, repr(error))
            self.assertEqual(sorted(socket.socket.__dict__), own, repr(error))   # inherited names are not left on the subclass

    def test_a_connection_outside_the_loopback_is_refused_and_noted_as_in_a_subprocess(self):
        inside_log, outside_log = self.root / 'inside.jsonl', self.root / 'outside.jsonl'
        self.fake_main(outside_the_loopback)
        inside = skillsync_cli(['status'], transport=tracker_transport.Transport(9, inside_log, 1))
        probe = self.root / 'probe.py'
        probe.write_text(f'import socket\n\n\n{inspect.getsource(outside_the_loopback)}\n\noutside_the_loopback()\n', encoding='utf-8')
        outside = subprocess.run([sys.executable, tracker_transport.SCRIPT, str(probe)], capture_output=True, timeout=60,
                                 env={**os.environ, **tracker_transport.Transport(9, outside_log, 1).environ()})
        self.assertEqual(outside.returncode, 0, outside.stderr)
        expected = ''.join(f'{label} refused by the test\n' for label in ('connect', 'connect_ex', 'getaddrinfo', 'create_connection'))
        self.assertEqual((inside.returncode, inside.stdout), (0, expected), inside.stderr)
        self.assertEqual(cli_inprocess._decode(outside.stdout), expected)
        noted = [['refused', host, None, None] for host in ('192.0.2.1', '192.0.2.1', 'lookup.example.invalid', 'bytes.example.invalid')]
        self.assertEqual(self.rows(inside_log), noted)
        self.assertEqual(self.rows(outside_log), noted)


class TransportScript(unittest.TestCase):
    def test_importing_the_module_loads_neither_unittest_mock_nor_urllib_request(self):
        code = ('import sys; sys.path.insert(0, %r); import tracker_transport; '
                'print([name for name in ("unittest.mock", "urllib.request") if name in sys.modules])' % str(ROOT / 'tests'))
        done = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, done.stdout.strip()), (0, '[]'), done.stderr)


class LikeAChild(Patched):
    '''What the added commands get on top of the isolation of the pilot.'''

    def test_output_written_to_the_descriptors_is_part_of_the_result(self):
        def identity():
            return [(os.fstat(number).st_dev, os.fstat(number).st_ino) for number in (1, 2)]

        def write():
            print('stream-out')
            print('stream-err', file=sys.stderr)
            os.write(1, b'descriptor-out\n')
            os.write(2, b'descriptor-err\n')
            subprocess.run([sys.executable, '-c', 'import sys; print("child-out"); print("child-err", file=sys.stderr)'], check=True, timeout=60)

        before = identity()
        self.fake_main(write)
        done = skillsync_cli(['status'])
        self.assertEqual((done.returncode, done.stdout, done.stderr),
                         (0, 'stream-out\ndescriptor-out\nchild-out\n', 'stream-err\ndescriptor-err\nchild-err\n'))
        self.assertEqual(identity(), before)

        def fail():
            os.write(1, b'before-the-error\n')
            raise RuntimeError('boom')
        self.fake_main(fail)
        done = skillsync_cli(['status'])
        self.assertEqual((done.returncode, done.stdout), (1, 'before-the-error\n'))
        self.assertIn('RuntimeError: boom', done.stderr)
        self.assertEqual(identity(), before)

        def interrupt():
            raise KeyboardInterrupt
        self.fake_main(interrupt)
        with self.assertRaises(KeyboardInterrupt):
            skillsync_cli(['status'])
        self.assertEqual(identity(), before)

    def test_the_traceback_of_a_hang_goes_to_the_real_standard_error(self):
        real = os.fstat(2)
        seen = []

        def arm(timeout, **kw):
            seen.append((os.fstat(kw['file']).st_dev, os.fstat(kw['file']).st_ino))

        self.fake_main(lambda: None)
        with mock.patch.object(faulthandler, 'dump_traceback_later', arm), mock.patch.object(faulthandler, 'cancel_dump_traceback_later'):
            skillsync_cli(['status'])
        self.assertEqual(seen, [(real.st_dev, real.st_ino)])

    def test_a_lone_surrogate_fails_with_the_same_code_and_traceback_as_in_a_child(self):
        body = "print('before')\nprint('after-' + chr(0xd800))\n"
        self.fake_main(lambda: exec(body, {}))
        inside = skillsync_cli(['status'], stdout_errors='strict')
        outside = subprocess.run([sys.executable, '-c', body], capture_output=True, timeout=60,
                                 env={**os.environ, 'PYTHONIOENCODING': 'utf-8:strict'})
        outside_err = cli_inprocess._decode(outside.stderr)
        self.assertEqual((inside.returncode, inside.stdout), (outside.returncode, cli_inprocess._decode(outside.stdout)))
        self.assertEqual(inside.returncode, 1)
        for text in (inside.stderr, outside_err):
            self.assertIn('Traceback', text)
        # the frames differ (there is no interpreter around the call here): the exception is the same
        self.assertEqual(inside.stderr.splitlines()[-1], outside_err.splitlines()[-1])
        self.assertIn('UnicodeEncodeError', inside.stderr.splitlines()[-1])

    def test_the_memories_of_the_warnings_are_empty_for_a_call_and_come_back(self):
        run_cli(['status', '--help'])   # loads the modules without an import of them here
        memories = cli_inprocess._once_per_process_memories()
        self.assertEqual(sorted(memories), sorted(cli_inprocess.ONCE_PER_PROCESS))   # a renamed memory must not go unnoticed
        for memory in memories.values():
            self.assertIsInstance(memory, set)
            memory.add('seeded-by-the-test')
            self.addCleanup(memory.discard, 'seeded-by-the-test')
        before = {key: set(memory) for key, memory in memories.items()}
        seen = []

        def look():
            seen.append([len(memory) for memory in memories.values()])
            for memory in memories.values():
                memory.add('added-by-the-call')
        self.fake_main(look)
        skillsync_cli(['status'])
        self.assertEqual(seen, [[0, 0]])
        self.assertEqual({key: set(memory) for key, memory in memories.items()}, before)


class TrackerStub(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({'number': 7, 'title': 't', 'state': 'open', 'html_url': 'u'}).encode()
        self.send_response(200)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class AddedConformance(Patched):
    '''The same code, stdout and stderr for two calls in this process and one subprocess, for every command of `CAPTURED_COMMANDS`, on a synthetic
    project; only the values of `generatedAt` and `readAt` are replaced before the comparison.'''

    def setUp(self):
        super().setUp()
        for name in list(os.environ):
            if name.upper().startswith(('GH_', 'GITHUB_', 'JIRA_', 'AZURE_')) or name.lower().endswith('_proxy'):
                del os.environ[name]
        self.demo = self.root / 'demo'
        self.env = {**os.environ, 'HOME': str(self.root), 'USERPROFILE': str(self.root), 'SKILLSYNC_CONFIG': str(self.root / 'machine.yaml'),
                    'NO_PROXY': '*', 'GH_TOKEN': 'stub' + 'gh-' + 'parity'}
        self.manifest('demo')
        milestone = milestone_files.doc(1, status='in_progress', packages=[('P1', '', '', '')])
        self.write('docs/milestones/M1-demo.md', milestone.replace('Source: brief', 'Source: brief\nTicket: github:demo-org/demo-repo#7'))
        self.plan('Synthetic plan')
        self.spec('Synthetic spec')
        self.record('PASS')
        server = ThreadingHTTPServer(('127.0.0.1', 0), TrackerStub)
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 10)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.transport = tracker_transport.Transport(server.server_address[1], self.root / 'connections.jsonl', 10)

    def write(self, rel, text):
        path = descend(self.demo, rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
        return path

    def manifest(self, name):
        self.write('.github/.skillsync.yaml', f'project:\n  name: "{name}"\n')

    def plan(self, title):
        return self.write('docs/plans/a.md', f'# {title}\n\nStatus: in_progress\nSpec: docs/specs/a.md\nPrzebieg: r1\n\n## Progress\n\n- [ ] F1 step\n')

    def spec(self, title):
        return self.write('docs/specs/a.md', f'# {title}\n\nStatus: approved\n')

    def record(self, status, **more):
        row = {'step': 'F1', 'status': status, 'next': 'none', 'recorded_at': '2026-01-02T10:00:00+00:00', 'provenance': 'measured', 'attempt': 1,
               'cost': None, 'duration_seconds': None, 'fingerprint': {'digest': '0' * 64, 'head': None},
               'evidence': [{'path': 'docs/specs/a.md', 'sha256': '0' * 64}], **more}
        return self.write('.skillsync/runs/r1.json', json.dumps({'schema_version': 1, 'checkpoints': [row]}))

    def call(self, argv, **kw):
        # the transport where it can work in this process; without `ssl` it would send every command to a subprocess, and `--run` has no other way
        transport = self.transport if tracker_transport.IN_PROCESS_POSSIBLE or '--run' in argv else None
        return skillsync_cli(argv, cwd=self.root, env=self.env, stdout_errors='strict', transport=transport, **kw)

    @staticmethod
    def answer(done):
        def normal(text):
            return re.sub(r'("(?:generatedAt|readAt)": )"[^"]*"', r'\1"<time>"', text)
        return done.args, done.returncode, normal(done.stdout), normal(done.stderr)

    def same(self, argv, code, marker, before=lambda: None):
        '''Two calls here, then one subprocess, each after `before()`; gives the first answer.'''
        real, spawned = subprocess.run, []

        def spy(args, *a, **kw):
            if args[:1] == [sys.executable] and str(cli_inprocess.WRAPPER) in args[1:3]:   # with or without the transport script
                spawned.append(args)
            return real(args, *a, **kw)

        answers = []
        with mock.patch.object(subprocess, 'run', spy):
            for subprocess_only in (False, False, True):
                before()
                answers.append(self.call(argv, subprocess_only=subprocess_only))
                if not subprocess_only:
                    self.assertEqual(spawned, [], 'the first two calls must stay in this process')
        self.assertEqual(len(spawned), 1, 'the third call must be a subprocess')
        self.assertEqual(self.answer(answers[0]), self.answer(answers[2]))
        self.assertEqual(self.answer(answers[1]), self.answer(answers[2]))
        self.assertEqual(answers[0].returncode, code, answers[0].stdout + answers[0].stderr)
        self.assertIn(marker, answers[0].stdout + answers[0].stderr)
        return answers[0]

    def test_every_added_command(self):
        project = str(self.demo)
        rows = ((['milestone', 'tracker', project], 'would read (github)'), (['milestone', 'list', project], 'M1'),
                (['milestone', 'show', project, 'M1', '--json'], '"M1"'), (['milestone', 'graph', project], 'M1'),
                (['milestone', 'check', project, '--json'], '"status"'), (['status', project], '"Synthetic plan"'),
                (['dashboard', 'show', project], '"Synthetic spec"'))
        self.assertEqual({entry for argv, _ in rows for entry in CAPTURED_COMMANDS if tuple(argv[:len(entry)]) == entry}, set(CAPTURED_COMMANDS))
        for argv, marker in rows:
            with self.subTest(argv[:2]):
                self.same(argv, 0, marker)

    @unittest.skipUnless(tracker_transport.IN_PROCESS_POSSIBLE, 'a Python without ssl runs the transport only in a subprocess')
    def test_a_read_of_the_tracker_through_the_transport(self):
        cache = self.demo / '.skillsync' / 'milestone-tracker.json'
        done = self.same(['milestone', 'tracker', str(self.demo), '--run', '--json'], 0, '"PASS"',
                         before=lambda: cache.unlink(missing_ok=True))
        self.assertEqual(json.loads(done.stdout)['tickets'][0]['state'], 'open')
        rows = [json.loads(line) for line in self.transport.log.read_text(encoding='utf-8').splitlines()]
        self.assertEqual([row[:2] for row in rows], [['https', 'api.github.com']] * 3)

    def test_a_lone_surrogate_of_the_project_fails_in_both_modes(self):
        self.manifest('demo\\ud800')   # the YAML escape gives a lone surrogate
        argv = ['status', str(self.demo)]
        self.same(argv, 2, 'surrogates not allowed')
        lenient = skillsync_cli(argv, cwd=self.root, env=self.env)
        self.assertEqual(lenient.returncode, 0, lenient.stderr)   # why the stdout of the call must be as strict as the replaced subprocess

    def test_a_warning_printed_once_per_process_is_printed_by_every_call(self):
        from skillsync_workflow import plan_docs
        from skillsync_workflow.dashboard import core as dashboard
        self.record('PASS', owner='unknown-owner')
        with mock.patch.object(dashboard, 'DOC_SETTLE_NS', 10 ** 18), mock.patch.object(plan_docs, 'DOC_SETTLE_NS', 10 ** 18):   # never kept: every call reads the record
            self.same(['dashboard', 'show', str(self.demo)], 0, "unknown owner 'unknown-owner'")

    def test_a_file_changed_between_two_calls_is_read_again(self):
        from skillsync_workflow import dashboard_worktrees, plan_docs
        from skillsync_workflow.dashboard import core as dashboard
        argv = ['dashboard', 'show', str(self.demo)]
        paths = {str(self.demo / 'docs' / 'plans' / 'a.md'), str(self.demo / 'docs' / 'specs' / 'a.md'),
                 str(self.demo / '.skillsync' / 'runs' / 'r1.json')}
        real_put, stored = dashboard._cache_put, []

        def put(cache, key, value, limit=None):
            if key in paths:
                stored.append(key)
            real_put(cache, key, value, limit)

        settled = -10 ** 12   # every file counts as settled, also with a coarse clock of the file system
        with mock.patch.object(dashboard, 'DOC_SETTLE_NS', settled), mock.patch.object(plan_docs, 'DOC_SETTLE_NS', settled), mock.patch.object(dashboard_worktrees, '_SETTLE_NS', settled), \
                mock.patch.object(dashboard, '_cache_put', put), mock.patch.object(plan_docs, '_cache_put', put):
            first = self.call(argv)
            self.assertEqual((first.returncode, set(stored)), (0, paths), first.stderr)
            stored.clear()
            again = self.call(argv)
            self.assertEqual(stored, [], 'the second call must be answered from the caches, or the change below proves nothing')
            self.assertEqual(self.answer(again), self.answer(first))
            self.plan('Changed plan title')
            self.spec('Changed spec title')
            self.record('FAIL')
            changed = self.call(argv)
            self.assertEqual(set(stored), paths)
            fresh = self.call(argv, subprocess_only=True)
        self.assertIn('Changed plan title', changed.stdout)
        self.assertIn('Changed spec title', changed.stdout)
        self.assertNotIn('Synthetic plan', changed.stdout)
        self.assertEqual([json.loads(done.stdout)['progress']['reported'] for done in (first, changed)], [['F1'], []])   # the record
        self.assertEqual(self.answer(changed), self.answer(fresh))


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


@unittest.skipUnless(tracker_transport.IN_PROCESS_POSSIBLE, 'a Python without ssl runs the whole tracker stub module in subprocesses')
class TrackerStubModes(unittest.TestCase):
    """`SUBPROCESS_ONLY` of the tracker stub module, with the transport script and `run_cli` observed."""

    MODULE = 'test_skillsync_milestone_tracker_stub'
    IN_PROCESS_CASE = ('Requests', 'test_a_context_path_of_jira_is_kept')

    def setUp(self):
        patcher = mock.patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop(SUBPROCESS_SWITCH, None)
        self.module = importlib.import_module(self.MODULE)

    def observe(self, action, mark=lambda cwd: None):
        """`[(mode, stdout of the child is strict, mark(cwd))]` of every CLI call made by `action()`."""
        real_run, real_inside, calls = subprocess.run, cli_inprocess.run_cli, []
        start = [sys.executable, tracker_transport.SCRIPT, str(cli_inprocess.WRAPPER)]

        def spy(args, *a, **kw):
            if list(args[:3]) == start:
                calls.append(('child', kw['env']['PYTHONIOENCODING'] == 'utf-8:strict', mark(kw['cwd'])))
            return real_run(args, *a, **kw)

        def inside(argv, **kw):
            calls.append(('here', kw['stdout_errors'] == 'strict', mark(kw['cwd'])))
            return real_inside(argv, **kw)

        with mock.patch.object(subprocess, 'run', spy), mock.patch.object(cli_inprocess, 'run_cli', inside):
            action()
        return calls

    def run_case(self, class_name, method, mark=lambda cwd: None):
        result = unittest.TestResult()
        case = getattr(self.module, class_name)(method)
        with mock.patch.object(sys, 'stderr', io.StringIO()):   # one case of the module prints notes
            calls = self.observe(lambda: unittest.TestSuite([case]).run(result), mark)
        self.assertEqual((result.testsRun, result.errors, result.failures, result.skipped), (1, [], [], []))
        return calls

    def methods(self, class_name):
        return unittest.defaultTestLoader.getTestCaseNames(getattr(self.module, class_name))

    def test_the_list_names_the_cases_that_need_a_process(self):
        self.assertEqual(sorted(self.module.SUBPROCESS_ONLY), [
            'Boundaries.test_planted_adapters_and_layer_descriptors_are_not_executed',
            'Requests.test_run_sends_one_get_per_ticket_to_the_fixed_endpoint_with_its_own_credential_only',
            'Requests.test_text_output_of_a_run_and_exit_code_two_when_one_ticket_fails',
            'Secrets'])
        for name in (*self.module.SUBPROCESS_ONLY, '.'.join(self.IN_PROCESS_CASE)):
            class_name, _, method = name.partition('.')
            self.assertTrue(issubclass(getattr(self.module, class_name), self.module.Case), name)
            self.assertTrue(self.methods(class_name), name)
            if method:
                self.assertIn(method, self.methods(class_name))

    def test_the_single_cases_of_the_list_run_as_subprocesses(self):
        for name in self.module.SUBPROCESS_ONLY:
            if '.' in name:
                with self.subTest(name):
                    calls = self.run_case(*name.split('.'))
                    self.assertEqual({call[:2] for call in calls}, {('child', True)})

    def test_every_case_of_a_listed_class_runs_as_a_subprocess(self):
        # one real case of the class; for every case (they are slow) one call through the helper of the case
        calls = self.run_case('Secrets', 'test_a_token_with_a_space_around_it_echoed_without_it_is_masked')
        self.assertEqual({call[:2] for call in calls}, {('child', True)})
        methods = self.methods('Secrets')
        self.assertGreater(len(methods), 1)
        for method in methods:
            with self.subTest(method):
                case = self.module.Secrets(method)
                case.setUp()
                try:
                    calls = self.observe(lambda: case.skillsync('milestone', 'tracker', str(case.demo)))
                finally:
                    cleaned = case.doCleanups()   # outside `run()` an error of a cleanup is only in this answer
                self.assertTrue(cleaned, 'a cleanup of the case failed')
                self.assertEqual(calls, [('child', True, None)])

    def test_a_case_outside_the_list_stays_in_this_process(self):
        self.assertNotIn('.'.join(self.IN_PROCESS_CASE), self.module.SUBPROCESS_ONLY)
        self.assertNotIn(self.IN_PROCESS_CASE[0], self.module.SUBPROCESS_ONLY)
        calls = self.run_case(*self.IN_PROCESS_CASE)
        self.assertEqual({call[:2] for call in calls}, {('here', True)})

    def test_only_the_fifo_kind_of_the_hostile_cache_runs_as_a_subprocess(self):
        def is_fifo(cwd):
            try:
                return stat.S_ISFIFO(os.lstat(Path(cwd) / 'demo' / '.skillsync' / 'milestone-tracker.json').st_mode)
            except OSError:
                return False

        calls = self.run_case('HostileCache', 'test_a_cache_that_is_no_plain_readable_file_is_refused_and_left_alone', is_fifo)
        expected = {('here', True, False)} | ({('child', True, True)} if hasattr(os, 'mkfifo') else set())
        self.assertEqual(set(calls), expected)


if __name__ == '__main__':
    unittest.main()
