"""Calls of the `skillsync` entry point inside the test process (180-K): the same answer as `python skillsync <argv>` without paying for the start of an
interpreter and the import of the package on every call.

Two functions, both return a `subprocess.CompletedProcess` with `args == ['skillsync', *argv]` and text decoded as UTF-8 (`errors='replace'`):
- `skillsync_cli(argv, cwd=, env=, input=, timeout=, subprocess_only=False, stdout_errors='backslashreplace', transport=None)`: the helper for
  tests. In this process by default; through the wrapper `skillsync` with `sys.executable` when `subprocess_only=True` or the test process has
  `SKILLSYNC_TEST_CLI_SUBPROCESS=1` (the environment of the test process decides, not the `env` argument). `env` works like in `subprocess.run` in
  BOTH modes: None inherits `os.environ`, a mapping replaces the whole environment; on top of it both modes set `COLUMNS=80` and
  `PYTHONIOENCODING=utf-8:<stdout_errors>` (`CHILD_SETTINGS` by default; `'strict'` is what a child with `PYTHONIOENCODING=utf-8` does: a lone
  surrogate on stdout is an error). `transport` (`tracker_transport.Transport`): the call goes to a stub of the trackers, in this process by a
  context manager open only for the call, in a subprocess by the script `tracker_transport.py` in front of the wrapper; a Python without `ssl`
  always takes the subprocess. `timeout` (default `HANG_LIMIT_S`) applies to the subprocess (`subprocess.TimeoutExpired`); in process it is
  ignored and the `faulthandler` limit applies. In process only the commands of `IN_PROCESS_COMMANDS` run (a command with its subcommand, e.g.
  `milestone list` or `dashboard show`): another one is a `ValueError`, and so is `milestone tracker --run` without a `transport` (it would use
  the real network with the credentials of the environment), also when the switch would send it to a subprocess. A new entry needs a row in the
  parity test of `tests/test_skillsync_cli_inprocess.py` and a review of the module state its modules keep between calls.
- `run_cli(argv, cwd=, env=, input=, replace_env=False, like_child=False, stdout_errors='backslashreplace', transport=None)`: the in-process runner
  without the list. Here `env` is added to `os.environ` (`replace_env=True`: it is the whole environment, used as given). It has the one refusal
  of its own: `milestone tracker --run` without a `transport` is a `ValueError` here too.

`like_child=True` (`skillsync_cli` sets it for `CAPTURED_COMMANDS`, the commands beyond the pilot):
- the descriptors 1 and 2 of the process go to files for the call; what was written there directly (a child process that does not capture, `os.write`,
  C code) is appended to stdout and stderr of the result, after the text of `sys.stdout` and `sys.stderr` (the order between the two is lost);
- the once-per-process memories of warnings (`ONCE_PER_PROCESS`) are empty for the call, as in a new interpreter, and get their content back.
  A module that is not loaded is not imported for that.

What `run_cli` isolates, and restores after every call, even when the command fails or is interrupted:
- the working directory (`os.chdir`), the whole of `os.environ`, `sys.argv`, `sys.path`, `sys.stdin` (`input` as UTF-8, also through `sys.stdin.buffer`;
  empty without `input`), `sys.stdout`, `sys.stderr`, the handlers of SIGINT/SIGTERM (and SIGBREAK on Windows; main thread only);
- the patches of `transport`, and with `like_child` the descriptors and the memories above;
- the warning filters: during the call they are those of a new interpreter (`unittest` shows warnings that a child process hides);
- modules that the call imported from outside the package (a module loaded from the working directory must not stay for the next test); modules of
  `skillsync_workflow` stay loaded: that is the whole gain.
`SystemExit` gives the return code (`None` -> 0, an `int`, any other value is printed to stderr and gives 1 like the interpreter does); any other
exception is printed as a traceback to the captured stderr and gives 1, so the assertions on a `Traceback` in stderr keep their meaning (the frames
are not those of a child).

Not isolated: the package keeps module state in some places, reviewed for the commands of `IN_PROCESS_COMMANDS`:
- `dashboard`: `_RESOLVE_CACHE`, `_PLAN_CACHE`, `_SPEC_CACHE`, `_RECORD_CACHE`, `_DOC_CACHE` stay between calls. An entry is given again only while
  the stamps of `stat` are the same (plans, specs and documents also: the same secrets of the environment), and only a file older than
  `DOC_SETTLE_NS` is kept. A hit does not read the file, so what only a read does (the warning of `runs` about an unknown owner) is not repeated;
- `dashboard_worktrees._cache`: digests by the stamps of a file older than `_SETTLE_NS`;
- `dashboard_tests`: `_CACHE` holds the states of the attempt files, read on from the last offset (from the start when a file was replaced or
  shortened); `_TOUCHED` is cleared by every call that reads them;
- `dashboard_history`: `_cache`, and `_changes` with a time to live, are used by the server and by a change of the status of a plan; none of the
  listed commands does either;
- `runs._WARNED_OWNERS`, `security.winacl._warned`: the memories of `ONCE_PER_PROCESS`, see `like_child`;
- the rest are caches of pure values (`lru_cache` of `common`, `i18n`, `status`, `dashboard`), registries of locks and a context stack that unwinds
  itself. `cli.py` itself keeps state of `link`/`push` (`_WARNED_NO_SYMLINK` warns once per process, `_composed_lock`...), so check it before
  another command runs here.
Without `like_child` the standard descriptors are not redirected: a child process of the command that does not capture its output or get `input` uses
those of the test process. `tempfile` keeps the first temporary directory it has seen, whatever `TMPDIR` the call gives.
In process `PYTHONWARNINGS` and `-W` do not apply: the warning filters are always the default ones.
NOT for tests that need a process boundary: a command that can hang (a FIFO, a lock) needs a timeout that only a subprocess gives; signals sent to the
command, the exit code of the interpreter itself, tests of the entry point (`skillsync`, `python -m skillsync_workflow`) and code planted in a project
(it would run inside the test process) stay subprocesses."""
import contextlib
import faulthandler
import io
import os
import signal
import subprocess
import sys
import tempfile
import threading
import traceback
import warnings
from pathlib import Path

import tracker_transport

PACKAGE = 'skillsync_workflow'
WRAPPER = Path(__file__).resolve().parents[1] / 'skillsync'
PILOT_COMMANDS = (('leakcheck',), ('attribution',), ('resources',), ('leakguard',))
# commands that run `like_child` (see the module docstring); `dashboard serve` and `tracker` (it runs the commands of descriptors) stay out
CAPTURED_COMMANDS = (('milestone', 'tracker'), ('milestone', 'list'), ('milestone', 'show'), ('milestone', 'graph'), ('milestone', 'check'),
                     ('status',), ('dashboard', 'show'))
IN_PROCESS_COMMANDS = PILOT_COMMANDS + CAPTURED_COMMANDS   # closed list: see the module docstring before adding one
ONCE_PER_PROCESS = (('skillsync_workflow.runs', '_WARNED_OWNERS'), ('skillsync_workflow.security.winacl', '_warned'))   # sets of the warnings already printed
SUBPROCESS_SWITCH = 'SKILLSYNC_TEST_CLI_SUBPROCESS'
# set on top of the environment of every `skillsync_cli` call, in both modes; the second one makes the pipes of a child UTF-8 on every system
CHILD_SETTINGS = {'COLUMNS': '80', 'PYTHONIOENCODING': 'utf-8:backslashreplace'}
HANG_LIMIT_S = 120   # a call that does not return stops the whole run with the traceback of the stuck thread (instead of waiting for the limit of the CI job)
_SIGNALS = [getattr(signal, name) for name in ('SIGINT', 'SIGTERM', 'SIGBREAK') if hasattr(signal, name)]


class _Stream(io.TextIOWrapper):
    """A UTF-8 text stream over bytes that `ensure_utf8_streams` may reconfigure, like the real standard streams of a child process."""

    def __init__(self, errors='backslashreplace'):
        # the text stream of a child on Windows turns every LF into CRLF before it encodes (even into a pipe), so an encoding error names the position
        # after that; `text()` undoes it, as `_decode` does for a child
        super().__init__(io.BytesIO(), encoding='utf-8', errors=errors, newline=os.linesep, write_through=True)
        self._crlf = os.linesep == '\r\n'

    def text(self):
        self.flush()
        return _decode(self.buffer.getvalue(), windows=self._crlf)


def _restore_modules(before, roots):
    """Drops the modules that the call imported from `roots` (the working directory and the paths it put on `sys.path`). The standard library, the
    installed packages and the package itself stay loaded: dropping `http.server` would give the next import a second copy of it."""
    for name in list(sys.modules):
        if name in before or name == PACKAGE or name.startswith(PACKAGE + '.'):
            continue
        origin = getattr(sys.modules[name], '__file__', None)
        if origin and any(os.path.abspath(origin).startswith(root + os.sep) for root in roots):
            del sys.modules[name]


def _stdin(data):
    """`sys.stdin` over `data`, like the pipe of a child process: universal newlines only on Windows."""
    return io.TextIOWrapper(io.BytesIO(data), encoding='utf-8', errors='backslashreplace', newline=None if os.name == 'nt' else '\n')


def _default_warning_filters():
    """The filters of a new interpreter (call inside `warnings.catch_warnings()`)."""
    warnings.resetwarnings()
    for category in (DeprecationWarning, PendingDeprecationWarning, ImportWarning, ResourceWarning):
        warnings.simplefilter('ignore', category)
    warnings.filterwarnings('default', category=DeprecationWarning, module='__main__')


def _flush_real_streams():
    for stream in (sys.__stdout__, sys.__stderr__):
        if stream is not None:
            with contextlib.suppress(OSError, ValueError):
                stream.flush()


@contextlib.contextmanager
def _descriptors():
    """The descriptors 1 and 2 of the process go to files for the block. Gives `(written, real_stderr)`: `written` holds the bytes of both after the
    block, `real_stderr` is a duplicate of the previous descriptor 2 (the traceback of a hang must not end in a file that is never read)."""
    written = [b'', b'']
    with tempfile.TemporaryFile() as out_file, tempfile.TemporaryFile() as err_file:
        _flush_real_streams()   # what the test runner has buffered is not output of the call
        saved = {number: os.dup(number) for number in (1, 2)}
        try:
            os.dup2(out_file.fileno(), 1)
            os.dup2(err_file.fileno(), 2)
            yield written, saved[2]
        finally:
            _flush_real_streams()
            for number, copy in saved.items():
                os.dup2(copy, number)
                os.close(copy)
            for index, handle in enumerate((out_file, err_file)):
                handle.seek(0)
                written[index] = handle.read()


def _once_per_process_memories():
    """`{(module, name): set}` of the `ONCE_PER_PROCESS` memories of the loaded modules."""
    return {(module, name): getattr(sys.modules[module], name) for module, name in ONCE_PER_PROCESS if module in sys.modules}


@contextlib.contextmanager
def _new_once_per_process_memories():
    saved = {}
    for key, memory in _once_per_process_memories().items():
        saved[key] = set(memory)
        memory.clear()
    try:
        yield
    finally:
        for key, memory in _once_per_process_memories().items():   # also of a module that the call imported
            memory.clear()
            memory.update(saved.get(key, ()))


def _refuse_a_read_without_a_transport(argv, transport):
    """`milestone tracker` with `--run`, also abbreviated as `argparse` accepts it (`--r`, `--ru`), never runs here over the real network."""
    reads = argv[:2] == ['milestone', 'tracker'] and any(len(item) > 2 and '--run'.startswith(item) for item in argv[2:])
    if reads and transport is None:
        raise ValueError('`milestone tracker --run` needs a test transport (transport=) or skillsync_cli(subprocess_only=True)')


def run_cli(argv, cwd=None, env=None, input=None, replace_env=False, like_child=False, stdout_errors='backslashreplace', transport=None):
    """Runs `skillsync <argv...>` in this process; see the module docstring for what is isolated and what is not."""
    from skillsync_workflow import cli
    argv = [str(item) for item in argv]
    _refuse_a_read_without_a_transport(argv, transport)
    saved_cwd, saved_env, saved_argv, saved_path = os.getcwd(), dict(os.environ), list(sys.argv), list(sys.path)
    saved_streams = (sys.stdin, sys.stdout, sys.stderr)
    stdin = _stdin((input or '').encode('utf-8'))
    main_thread = threading.current_thread() is threading.main_thread()
    saved_handlers = {number: signal.getsignal(number) for number in _SIGNALS} if main_thread else {}
    modules_before = set(sys.modules)
    out, err = _Stream(stdout_errors), _Stream()
    code = 0
    capture = _descriptors() if like_child else contextlib.nullcontext(([b'', b''], None))
    with capture as (written, real_stderr):
        faulthandler.dump_traceback_later(HANG_LIMIT_S, exit=True, **({} if real_stderr is None else {'file': real_stderr}))
        try:
            if cwd is not None:
                os.chdir(cwd)
            # a child process of the test has no terminal: argparse wraps its text at 80 columns there, so it does here (a wide terminal must not change it)
            given = {key: str(value) for key, value in (env or {}).items()}
            base = {} if replace_env else {**{k: v for k, v in saved_env.items() if k != 'COLUMNS'}, 'COLUMNS': '80'}
            os.environ.clear()
            os.environ.update({**base, **given})
            sys.argv = ['skillsync', *argv]
            sys.stdin, sys.stdout, sys.stderr = stdin, out, err
            with transport.installed() if transport is not None else contextlib.nullcontext(), \
                    _new_once_per_process_memories() if like_child else contextlib.nullcontext():
                try:
                    with warnings.catch_warnings():
                        _default_warning_filters()
                        cli.ensure_utf8_streams()
                        result = cli.main()
                    code = 0 if result is None else result
                except SystemExit as exit_:
                    if exit_.code is None:
                        code = 0
                    elif isinstance(exit_.code, int):
                        code = exit_.code
                    else:
                        print(exit_.code, file=sys.stderr)
                        code = 1
                except KeyboardInterrupt:
                    raise   # a Ctrl+C stops the run of the tests, as it would stop a child (the state is restored below)
                except BaseException:   # the interpreter prints the traceback of an uncaught exception to stderr and exits with 1
                    traceback.print_exc(file=sys.stderr)
                    code = 1
        finally:
            faulthandler.cancel_dump_traceback_later()
            added = [os.path.abspath(entry) for entry in sys.path if entry and entry not in saved_path]
            sys.stdin, sys.stdout, sys.stderr = saved_streams
            sys.argv = saved_argv
            sys.path[:] = saved_path
            here = os.path.abspath(os.getcwd())
            os.chdir(saved_cwd)
            os.environ.clear()
            os.environ.update(saved_env)
            for number, handler in saved_handlers.items():
                signal.signal(number, handler)
            _restore_modules(modules_before, [here, *added])
    return subprocess.CompletedProcess(['skillsync', *argv], code, out.text() + _decode(written[0]), err.text() + _decode(written[1]))


def _decode(data, windows=None):
    """Output of a child as the command wrote it: on Windows its text streams turned every LF into CRLF, which is undone."""
    if os.name == 'nt' if windows is None else windows:
        data = data.replace(b'\r\n', b'\n')
    return data.decode('utf-8', errors='replace')


def _listed(argv):
    """The entry of `IN_PROCESS_COMMANDS` that `argv` starts with, or None."""
    return next((entry for entry in IN_PROCESS_COMMANDS if tuple(argv[:len(entry)]) == entry), None)


def skillsync_cli(argv, cwd=None, env=None, input=None, timeout=HANG_LIMIT_S, subprocess_only=False, stdout_errors='backslashreplace',
                  transport=None):
    """`skillsync <argv...>` in this process or, when asked, through the wrapper; see the module docstring."""
    argv = [str(item) for item in argv]
    full_env = {key: str(value) for key, value in (os.environ if env is None else env).items()}
    full_env.update(CHILD_SETTINGS)
    full_env['PYTHONIOENCODING'] = f'utf-8:{stdout_errors}'
    if not subprocess_only:   # before the switch: the same refusal in both runs of a suite
        _refuse_a_read_without_a_transport(argv, transport)
    in_child = subprocess_only or os.environ.get(SUBPROCESS_SWITCH) == '1'
    if in_child or (transport is not None and not tracker_transport.IN_PROCESS_POSSIBLE):
        front = []
        if transport is not None:
            front = [tracker_transport.SCRIPT]
            full_env.update(transport.environ())
        done = subprocess.run([sys.executable, *front, str(WRAPPER), *argv], cwd=cwd, env=full_env, input=(input or '').encode('utf-8'),
                              capture_output=True, timeout=timeout)
        return subprocess.CompletedProcess(['skillsync', *argv], done.returncode, _decode(done.stdout), _decode(done.stderr))
    entry = _listed(argv)
    if entry is None:
        allowed = ', '.join(' '.join(item) for item in IN_PROCESS_COMMANDS)
        raise ValueError(f'Not checked to run in this process: {argv[:2]}; allowed: {allowed} (or subprocess_only=True)')
    return run_cli(argv, cwd=cwd, env=full_env, input=input, replace_env=True, like_child=entry in CAPTURED_COMMANDS,
                   stdout_errors=stdout_errors, transport=transport)
