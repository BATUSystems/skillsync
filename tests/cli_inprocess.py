"""Calls of the `skillsync` entry point inside the test process (180-K): the same answer as `python skillsync <argv>` without paying for the start of an
interpreter and the import of the package on every call.

Two functions, both return a `subprocess.CompletedProcess` with `args == ['skillsync', *argv]` and text decoded as UTF-8 (`errors='replace'`):
- `skillsync_cli(argv, cwd=, env=, input=, timeout=, subprocess_only=False)`: the helper for tests. In this process by default; through the wrapper
  `skillsync` with `sys.executable` when `subprocess_only=True` or the test process has `SKILLSYNC_TEST_CLI_SUBPROCESS=1` (the environment of the test
  process decides, not the `env` argument). `env` works like in `subprocess.run` in BOTH modes: None inherits `os.environ`, a mapping replaces the whole
  environment; on top of it both modes set `COLUMNS=80` and `PYTHONIOENCODING=utf-8:backslashreplace` (`CHILD_SETTINGS`). `timeout` (default
  `HANG_LIMIT_S`) applies to the subprocess (`subprocess.TimeoutExpired`); in process it is ignored and the `faulthandler` limit applies. In process
  only the commands of `IN_PROCESS_COMMANDS` run: another one is a `ValueError`. A new entry needs a row in the parity test of
  `tests/test_skillsync_cli_inprocess.py` and a review of the module state its modules keep between calls.
- `run_cli(argv, cwd=, env=, input=, replace_env=False)`: the in-process runner without the list. Here `env` is added to `os.environ`
  (`replace_env=True`: it is the whole environment, used as given).

What `run_cli` isolates, and restores after every call, even when the command fails or is interrupted:
- the working directory (`os.chdir`), the whole of `os.environ`, `sys.argv`, `sys.path`, `sys.stdin` (`input` as UTF-8, also through `sys.stdin.buffer`;
  empty without `input`), `sys.stdout`, `sys.stderr`, the handlers of SIGINT/SIGTERM (and SIGBREAK on Windows; main thread only);
- the warning filters: during the call they are those of a new interpreter (`unittest` shows warnings that a child process hides);
- modules that the call imported from outside the package (a module loaded from the working directory must not stay for the next test); modules of
  `skillsync_workflow` stay loaded: that is the whole gain.
`SystemExit` gives the return code (`None` -> 0, an `int`, any other value is printed to stderr and gives 1 like the interpreter does); any other
exception is printed as a traceback to the captured stderr and gives 1, so the assertions on a `Traceback` in stderr keep their meaning.

Not isolated: the package keeps module state in some places. The modules run by `IN_PROCESS_COMMANDS` hold only caches of pure values and a context
stack that unwinds itself; `cli.py` itself keeps state of `link`/`push` (`_WARNED_NO_SYMLINK` warns once per process, `_composed_lock`...), so check it
before another command runs here. The standard descriptors are not redirected: a child process of the command that does not capture its output or get
`input` uses those of the test process. `tempfile` keeps the first temporary directory it has seen, whatever `TMPDIR` the call gives.
In process `PYTHONWARNINGS` and `-W` do not apply: the warning filters are always the default ones.
NOT for tests that need a process boundary: a command that can hang (a FIFO, a lock) needs a timeout that only a subprocess gives; signals sent to the
command, the exit code of the interpreter itself, and tests of the entry point (`skillsync`, `python -m skillsync_workflow`) stay subprocesses."""
import faulthandler
import io
import os
import signal
import subprocess
import sys
import threading
import traceback
import warnings
from pathlib import Path

PACKAGE = 'skillsync_workflow'
WRAPPER = Path(__file__).resolve().parents[1] / 'skillsync'
IN_PROCESS_COMMANDS = ('leakcheck', 'attribution', 'resources', 'leakguard')   # closed list: see the module docstring before adding one
SUBPROCESS_SWITCH = 'SKILLSYNC_TEST_CLI_SUBPROCESS'
# set on top of the environment of every `skillsync_cli` call, in both modes; the second one makes the pipes of a child UTF-8 on every system
CHILD_SETTINGS = {'COLUMNS': '80', 'PYTHONIOENCODING': 'utf-8:backslashreplace'}
HANG_LIMIT_S = 120   # a call that does not return stops the whole run with the traceback of the stuck thread (instead of waiting for the limit of the CI job)
_SIGNALS = [getattr(signal, name) for name in ('SIGINT', 'SIGTERM', 'SIGBREAK') if hasattr(signal, name)]


class _Stream(io.TextIOWrapper):
    """A UTF-8 text stream over bytes that `ensure_utf8_streams` may reconfigure, like the real standard streams of a child process."""

    def __init__(self):
        super().__init__(io.BytesIO(), encoding='utf-8', errors='backslashreplace', newline='\n', write_through=True)   # like a pipe: LF as written, no CRLF on Windows

    def text(self):
        self.flush()
        return self.buffer.getvalue().decode('utf-8', errors='replace')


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


def run_cli(argv, cwd=None, env=None, input=None, replace_env=False):
    """Runs `skillsync <argv...>` in this process; see the module docstring for what is isolated and what is not."""
    from skillsync_workflow import cli
    argv = [str(item) for item in argv]
    saved_cwd, saved_env, saved_argv, saved_path = os.getcwd(), dict(os.environ), list(sys.argv), list(sys.path)
    saved_streams = (sys.stdin, sys.stdout, sys.stderr)
    stdin = _stdin((input or '').encode('utf-8'))
    main_thread = threading.current_thread() is threading.main_thread()
    saved_handlers = {number: signal.getsignal(number) for number in _SIGNALS} if main_thread else {}
    modules_before = set(sys.modules)
    out, err = _Stream(), _Stream()
    code = 0
    faulthandler.dump_traceback_later(HANG_LIMIT_S, exit=True)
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
    return subprocess.CompletedProcess(['skillsync', *argv], code, out.text(), err.text())


def _decode(data, windows=None):
    """Output of a child as the command wrote it: on Windows its text streams turned every LF into CRLF, which is undone."""
    if os.name == 'nt' if windows is None else windows:
        data = data.replace(b'\r\n', b'\n')
    return data.decode('utf-8', errors='replace')


def skillsync_cli(argv, cwd=None, env=None, input=None, timeout=HANG_LIMIT_S, subprocess_only=False):
    """`skillsync <argv...>` in this process or, when asked, through the wrapper; see the module docstring."""
    argv = [str(item) for item in argv]
    full_env = {key: str(value) for key, value in (os.environ if env is None else env).items()}
    full_env.update(CHILD_SETTINGS)
    if subprocess_only or os.environ.get(SUBPROCESS_SWITCH) == '1':
        done = subprocess.run([sys.executable, str(WRAPPER), *argv], cwd=cwd, env=full_env, input=(input or '').encode('utf-8'),
                              capture_output=True, timeout=timeout)
        return subprocess.CompletedProcess(['skillsync', *argv], done.returncode, _decode(done.stdout), _decode(done.stderr))
    if not argv or argv[0] not in IN_PROCESS_COMMANDS:
        raise ValueError(f'Not checked to run in this process: {argv[:1]}; allowed: {", ".join(IN_PROCESS_COMMANDS)} (or subprocess_only=True)')
    return run_cli(argv, cwd=cwd, env=full_env, input=input, replace_env=True)
