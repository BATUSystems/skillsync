"""Planning and evidence-bearing execution of configured quality checks."""
import codecs
import contextlib
import fnmatch
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import signal
import stat
import subprocess
import tempfile
import threading
import time
import tomllib
import traceback
import uuid
import sys
import yaml
from .common import add_project_arguments, changed_files, checked_out_links, emit, file_lines, matches, workflow_config, contained, normalize_files, read_yaml, strings, redact, expand_project_skills, require_layerset, read_project, WORKFLOW_SKILL, LEGACY_WORKFLOW_SKILL, load_yaml
from .project_context import load_layer_project
from .pathfmt import posix
from .protocol_tokens import RUN_LINE
from . import protocol_tokens
from . import plan_closure
from .fsutil import ensure_dir
from .selfcmd import self_argv
from . import layers as _layers
from . import filestate
from . import skill_frontmatter
from .ceremony import ceremony_info, validate_ceremony
from .escalation import validate_escalation
from .specs import specs_findings, specs_info
from . import tools_route
from . import claude_manifest
from . import linkage
from . import knowledge_budget
from . import knowledge_checks
from . import oserrors
from .delivery_mode import delivery_info, validate_delivery_mode
from .dashboard_listen import validate_dashboard
from .dispatch import validate_dispatch
from .status import MAX_PLAN_BYTES, PLAN_SUMMARY, git_blob_sha, plan_gate_violations, plan_header, SPEC_FULL, SPEC_LINE, _STATUS, is_spec_path, plan_summary, plan_text_needs_human, status_word, unknown_status_warning


def plan_validation(root, manifest, library, profile='quick', files=None, check_ids=None):
    config = workflow_config(root, manifest, library)
    checks = list(config.get('validation', {}).get('checks', []))
    legacy_warning = []
    if not checks and manifest.get('tests', {}).get('command'):
        command = manifest['tests']['command']
        build_only = bool(re.match(r'^\s*hugo(?:\s|$)', command))
        checks = [{'id': 'legacy-tests', 'command': command, 'kind': 'build' if build_only else 'test', 'required': True}]
        if build_only:
            legacy_warning.append('Legacy hugo command is build evidence, not executed tests')
    guards = config.get('guardrails', {})
    if guards.get('rules') or guards.get('checks'):
        if any(item.get('id') == 'project-guard' for item in checks):
            raise ValueError('project-guard is reserved for configured guardrails')
        # Own child process: the same layers explicitly in argv (`--layer id=root`, K3).
        argv = self_argv() + ['guard', str(root)] + _layers.layer_argv(library) + ['--run', '--json']
        if files is not None:
            argv += ['--files'] + list(files)
        checks.append({'id': 'project-guard', 'argv': argv, 'kind': 'lint',
                       'profiles': ['quick', 'final'], 'required': True, 'timeout': 60,
                       'resources': ['guard-wrapper:' + str(root)],
                       'success_pattern': '"status": "PASS"'})
    if not isinstance(checks, list):
        raise ValueError('validation.checks must be a list')
    selected, seen = [], set()
    for item in checks:
        if not isinstance(item, dict) or not isinstance(item.get('id'), str) or item['id'] in seen:
            raise ValueError('Validation checks require unique string ids')
        seen.add(item['id'])
        if check_ids is not None:
            if item['id'] not in check_ids:
                continue
        elif profile != 'all':
            if profile not in item.get('profiles', ['quick', 'final']):
                continue
            if files is not None and item.get('paths') and not any(matches(f, item['paths']) for f in files):
                continue
        check = dict(item)
        argv, command = check.get('argv'), check.get('command')
        if bool(argv) == bool(command):
            raise ValueError(f"Check {check['id']} requires exactly one of argv or command")
        if argv is not None and (not isinstance(argv, list) or not all(isinstance(x, str) for x in argv)):
            raise ValueError('argv must be a list of strings')
        if command is not None and not isinstance(command, str):
            raise ValueError('command must be a trusted manifest string')
        check['cwd'] = str(contained(root, check.get('cwd', '.')))
        check['timeout'] = float(check.get('timeout', 300))
        if not 0 < check['timeout'] <= 86400:
            raise ValueError('timeout must be between 0 and 86400 seconds')
        check.setdefault('required', True)
        selected.append(check)
    unknown = sorted(set(check_ids or []) - seen)
    warnings = legacy_warning + ([f'Unknown check ids: {unknown}'] if unknown else [])
    if not selected:
        warnings.append('No checks selected; no validation was performed')
    return {'status': 'BLOCKED' if unknown or not selected else 'NOT_RUN', 'checks': selected, 'warnings': warnings}


def _redact(text):
    return redact(text)


UNEXPECTED_TEXT_LIMIT = 500


def _unexpected_reason(error):
    """The reason of a check that ended with an exception nobody planned for (a bug of an observer, of the runner): the type, the redacted text and the place
    (file name and line of the innermost frame, no absolute path), so that the bug can be found without the stack trace."""
    frames = traceback.extract_tb(error.__traceback__)
    place = f' at {Path(frames[-1].filename).name}:{frames[-1].lineno}' if frames else ''
    try:
        text = ' '.join(str(error).split())[:UNEXPECTED_TEXT_LIMIT]   # one line, bounded: a dump of data in a `KeyError` must not swell the report
    except Exception:   # noqa: BLE001 - an exception whose `__str__` raises must not escape the clause that handles it (`finished` would be skipped again)
        text = '<unprintable>'
    return _redact(f'Unexpected error: {type(error).__name__}: {text}{place}')


_VSTEST_TOTAL = re.compile(r'^ {0,4}(?:Total tests|\S+ liczba test\S*) *: *(\d+) *$')   # `Total tests: 910` / `Łączna liczba testów: 910` (the Polish letters may be damaged by a code page: only the shape counts)
_VSTEST_LINES = (   # (key, `Label: N` of an indented result line of the summary): English, Polish; `Pominięte` and `Pominięto`
    ('passed', re.compile(r'^\s+(?:Passed|Zako\S+ pomy\S+) *: *(\d+) *$')),
    ('failed', re.compile(r'^\s+(?:Failed|Zako\S+ niepowodzeniem) *: *(\d+) *$')),
    ('skipped', re.compile(r'^\s+(?:Skipped|Pomini\S+) *: *(\d+) *$')),
)


def _vstest_summary(output):
    """The summary block of `vstest.console` (a line `Total tests: N` / `Łączna liczba testów: N` at the start of a line, then indented `Passed:`/`Failed:`/`Skipped:` lines, in English or
    Polish; the program OMITS the lines with zero, so a missing line is 0) as `{'total', 'passed', 'failed', 'skipped'}`; the LAST block of the output; `None` without the total line.
    Tolerates `\r`. Read only for the tool `vstest` (see `_test_counts`): the structure of other tools' output is not read this way."""
    lines = file_lines(output)
    for index in range(len(lines) - 1, -1, -1):
        head = _VSTEST_TOTAL.match(lines[index].rstrip('\r'))
        if head is None:
            continue
        block = {'total': int(head.group(1)), 'passed': 0, 'failed': 0, 'skipped': 0}
        for line in lines[index + 1:]:
            line = line.rstrip('\r')
            for key, pattern in _VSTEST_LINES:
                found = pattern.match(line)
                if found:
                    block[key] = int(found.group(1))
                    break
            else:
                if not re.match(r'^\s+\S[^:]*: *\S', line):   # another indented `Label: value` line (the time) does not end the block; anything else does
                    break
        return block
    return None


_CARGO_RESULT = re.compile(r'(?m)^test result: (?:\x1b\[[0-9;]*m)?(?:ok|FAILED)(?:\x1b\[[0-9;]*m)?\. (\d+) passed; (\d+) failed; (\d+) ignored')


def _cargo_totals(output):
    """`(passed, failed, ignored)` summed over every `test result: ok|FAILED. N passed; M failed; K ignored;` line of the output (cargo prints one per test
    binary and one for the doc-tests), or None without such a line. The shape of the output decides, not the name of the tool: `--format lines`, `cargo make test`
    and wrappers print the same lines. A line must start at the beginning of a line; a colour sequence around `ok`/`FAILED` is allowed."""
    found = _CARGO_RESULT.findall(output)
    if not found:
        return None
    return tuple(sum(int(row[i]) for row in found) for i in range(3))


_UNITTEST_RAN = re.compile(r'(?m)^Ran (\d+) tests?(?: in [\d.]+s[^\n]*)?[ \t]*\r?$')   # the whole line: a text of a `-v` line that starts with `Ran N tests` is no summary
_ANSI_SEQ = re.compile(r'\x1b\[[0-9;?]*[ -/]*[@-~]')   # Python 3.13+ colours the closing line (`OK`, `FAILED`, `skipped=N`) with a terminal or FORCE_COLOR
_UNITTEST_END = re.compile(r'(?m)^(?:OK|FAILED) \(([^)\n]*)\)')


def _unittest_totals(output):
    """`(ran, skipped)` of the unittest output, summed over every block (one `Ran N tests` line and one `OK (...)` / `FAILED (...)` line per module run: several modules run one after another
    in one command print several blocks), or None without a `Ran N tests` line at the start of a line. `skipped=N` counts only inside the closing line of a block, so a line of a `-v` run that
    names `skipped=` in its text does not count."""
    output = _ANSI_SEQ.sub('', output)
    ran = _UNITTEST_RAN.findall(output)
    if not ran:
        return None
    skipped = sum(int(n) for line in _UNITTEST_END.findall(output) for n in re.findall(r'skipped=(\d+)', line))
    return sum(int(n) for n in ran), skipped


def _test_counts(output, tool=None):
    run = skipped = None
    unittest_totals = _unittest_totals(output)
    if unittest_totals:
        run, skipped = unittest_totals[0] - unittest_totals[1], unittest_totals[1]
    passed = re.search(r'(\d+) passed', output)
    if passed:
        run = int(passed.group(1))
        skip = re.search(r'(\d+) skipped', output)
        skipped = int(skip.group(1)) if skip else 0
    total = re.search(r'Tests:\s+(\d+) passed,\s+(\d+) total', output)
    if total:
        run, skipped = int(total.group(1)), int(total.group(2)) - int(total.group(1))
    tap = re.search(r'(?m)^1\.\.(\d+)\s*$', output)
    if tap and not re.search(r'(?m)^ *Bail out!', output):   # a bailed-out run did not finish its plan: the plan is not the count of what ran
        skipped = len(re.findall(r'(?im)^ok\b.*#\s*skip', output))
        run = int(tap.group(1)) - skipped
    if re.search(r'(?i)no tests (?:ran|collected|found)|collected 0 items', output):
        run = 0
    dotnet = re.search(r'Passed:\s*(\d+).*?Skipped:\s*(\d+).*?Total:\s*(\d+)', output)
    if dotnet:
        run, skipped = int(dotnet.group(1)), int(dotnet.group(2))
    block = _vstest_summary(output) if tool == 'vstest' else None
    if block:
        run, skipped = block['passed'], block['skipped']
    from .testing.test_adapters import karma_line   # lazy: the shared reader of the Karma `Executed N of M` line (executed lines do not count the skipped ones)
    karma = karma_line.read_output(output)
    if karma:
        run, skipped = karma['executed'], karma['skipped']
    cargo = _cargo_totals(output)
    if cargo:   # the sum of every binary (the first `N passed` of the output is one binary only); `ran` counts what ran without the ignored ones, the failed ones included
        run, skipped = cargo[0] + cargo[1], cargo[2]
    return run, skipped


@contextlib.contextmanager
def _locks(resources):
    handles = []
    directory = Path(tempfile.gettempdir()) / 'skillsync-resource-locks'
    ensure_dir(directory, mode=0o700, parents=False)
    metadata = directory.lstat()
    if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISDIR(metadata.st_mode):
        raise ValueError('Resource lock directory must be a real directory')
    if hasattr(os, 'getuid') and metadata.st_uid != os.getuid():
        raise ValueError('Resource lock directory has different owner')
    if os.name != 'nt' and metadata.st_mode & 0o077:
        raise ValueError('Resource lock directory must be private')
    try:
        for resource in sorted(set(resources)):
            lock_path = directory / (hashlib.sha256(str(resource).encode()).hexdigest() + '.lock')
            if lock_path.is_symlink():
                raise ValueError('Resource lock symlink is forbidden')
            fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | getattr(os, 'O_NOFOLLOW', 0), 0o600)
            metadata = os.fstat(fd)
            if not stat.S_ISREG(metadata.st_mode) or (hasattr(os, 'getuid') and metadata.st_uid != os.getuid()):
                os.close(fd)
                raise ValueError('Resource lock must be an owned regular file')
            handle = os.fdopen(fd, 'a+')
            handles.append(handle)
            if os.name == 'nt':
                import msvcrt
                handle.seek(0); handle.write('0'); handle.flush(); handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        for handle in reversed(handles):
            handle.close()


def _terminate_tree(process, taskkill=None):
    if os.name == 'nt':
        cleanup = subprocess.run([taskkill, '/PID', str(process.pid), '/T', '/F'],
                                 capture_output=True, timeout=10)
        if cleanup.returncode and process.poll() is None:
            raise OSError('Windows process-tree termination failed')
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def _reap_after_termination(process, taskkill=None):
    cleanup_error = None
    try:
        _terminate_tree(process, taskkill)
    except BaseException as error:
        cleanup_error = error
    try:
        output = process.communicate(timeout=10)
    except (subprocess.TimeoutExpired, KeyboardInterrupt):
        if process.poll() is None:
            process.kill()
        for pipe in (process.stdout, process.stderr):
            if pipe:
                pipe.close()
        process.wait(timeout=10)
        raise OSError('Process-tree cleanup did not drain pipes') from None
    if cleanup_error is not None:
        raise cleanup_error
    return output


def _execute(check, on_line=None, on_partial=None):
    """Run a check; `(exit code, stdout + b'\\n' + stderr, timed out)`. With `on_line(stream, text)` (stream `out` or `err`) the output is read
    LINE BY LINE while the process runs (two reader threads) and the returned bytes are the same as without it."""
    taskkill = shutil.which('taskkill') if os.name == 'nt' else None
    if os.name == 'nt' and not taskkill:
        raise OSError('Windows requires taskkill for enforceable process-tree timeouts')
    process = subprocess.Popen(check.get('argv') or check['command'], cwd=check['cwd'],
        shell='command' in check, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        start_new_session=os.name != 'nt', env={**os.environ, **check['_env']} if check.get('_env') else None)   # internal key of `test-run` (not a manifest key)
    if on_line is not None:
        return _stream(process, check, on_line, taskkill, on_partial)
    try:
        stdout, stderr = process.communicate(timeout=check.get('timeout', 300))
    except subprocess.TimeoutExpired:
        stdout, stderr = _reap_after_termination(process, taskkill)
        return process.returncode, stdout + b'\n' + stderr, True
    except BaseException:
        _reap_after_termination(process, taskkill)
        raise
    return process.returncode, stdout + b'\n' + stderr, False


def _wait_quietly(process):
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()


def _stream(process, check, on_line, taskkill, on_partial=None):
    """Streaming half of `_execute`: one reader thread per pipe. Complete lines go to `on_line(stream, text)` under a lock; the UNFINISHED tail of
    the line (a tool prints `test_x ... ` when a test starts and `ok` when it ends) goes to `on_partial(stream, text)` each time it grows. The bytes
    kept for the result are the ones read, unchanged."""
    lock = threading.Lock()
    chunks = {'out': [], 'err': []}
    max_line = 64 * 1024

    def say(fn, *args):
        with lock:
            try:
                fn(*args)
            except Exception:   # an observer must never break the run
                pass

    def pump(pipe, name):
        decoder = codecs.getincrementaldecoder('utf-8')(errors='replace')
        tail = ''
        while True:
            data = pipe.read1(65536) if hasattr(pipe, 'read1') else pipe.read(1)
            if not data:
                break
            chunks[name].append(data)
            lines = (tail + decoder.decode(data)).split('\n')
            tail = lines.pop()
            for line in lines:
                say(on_line, name, line.rstrip('\r'))
            if len(tail) > max_line:   # a line without an end: handed over as it is, the tail starts again
                say(on_line, name, tail)
                tail = ''
            elif tail and on_partial is not None:
                say(on_partial, name, tail)
        rest = tail + decoder.decode(b'', final=True)
        if rest:
            say(on_line, name, rest.rstrip('\r'))
    threads = [threading.Thread(target=pump, args=(process.stdout, 'out'), daemon=True),
               threading.Thread(target=pump, args=(process.stderr, 'err'), daemon=True)]

    def finish():
        for thread in threads:
            if thread.ident is not None:   # a thread that never started cannot be joined (its pipe has no reader and is closed below)
                thread.join(timeout=10)
        for pipe, thread in ((process.stdout, threads[0]), (process.stderr, threads[1])):
            if pipe and not thread.is_alive():   # a child that detached itself may keep the pipe open: never close it under a blocked reader
                try:
                    pipe.close()
                except OSError:
                    pass
    try:
        for thread in threads:   # inside the `try`: a thread that cannot start (`RuntimeError: can't start new thread`) must not leave the child running
            thread.start()
        process.wait(timeout=check.get('timeout', 300))
        timed_out = False
    except subprocess.TimeoutExpired:
        timed_out = True
        try:
            _terminate_tree(process, taskkill)
        finally:
            _wait_quietly(process)
    except BaseException:
        try:
            _terminate_tree(process, taskkill)
        finally:
            _wait_quietly(process)
            finish()
        raise
    finish()
    return process.returncode, b''.join(chunks['out']) + b'\n' + b''.join(chunks['err']), timed_out


def log_directory(root, log_dir=None):
    root = Path(root).resolve()
    path = Path(log_dir) if log_dir is not None else Path('.skillsync/logs') / uuid.uuid4().hex
    if '..' in path.parts:
        raise ValueError('Log directory traversal forbidden')
    if path.is_absolute():
        try:
            path = path.relative_to(root)
        except ValueError:
            raise ValueError('Log directory must be inside project') from None
    current = root
    for part in path.parts:
        current /= part
        if current.is_symlink():
            raise ValueError('Log storage symlinks are forbidden')
    return contained(root, path)


def evidence_reason(kind, tests_run, tests_skipped, has_success_pattern=False, allow_skips=False):
    """Why a successful (exit 0) check of a tests kind is NOT evidence of tests, or None: no executed test, an unknown count, skipped tests
    without a disposition. The single rule of `run_validation` and `test-run` (180-A): `PASS` needs a known, positive number of executed tests."""
    if kind not in ('test', 'tests', 'integration', 'e2e'):
        return None
    if tests_run == 0:
        return 'Zero executed tests'
    if tests_run is None and not has_success_pattern:
        return 'Test count unknown; configure success_pattern for this runner'
    if tests_skipped and not allow_skips:
        return 'Skipped tests require explicit disposition'
    return None


def karma_unexecuted_reason(output):
    """Why a clean exit of Karma output is not evidence: specs that neither ran nor were skipped (`Executed 3 of 11 DISCONNECTED`), or None."""
    from .testing.test_adapters import karma_line
    totals = karma_line.read_output(output)
    if totals and totals['unexecuted'] > 0:
        return f"Karma executed {totals['executed']} of {totals['total']} specs"
    return None


def run_validation(root, checks, *, log_dir=None, observer=None):
    """Run the checks one after another. An optional `observer` (180-A) gets `started(check)`, `line(check, stream, text)` while a check runs and
    `finished(check, result, output)` after it; without it nothing changes (the output is read after the process ends)."""
    try:
        directory = log_directory(root, log_dir)
    except (OSError, ValueError) as error:
        return {'status': 'BLOCKED', 'results': [], 'reason': str(error)}
    results = []
    interrupted = False
    for check in checks:
        result = {'id': check['id'], 'status': 'BLOCKED', 'exit_code': None,
                  'required': check.get('required', True), 'tests_run': None, 'tests_skipped': None}
        start = time.monotonic()
        ran, output = False, None
        if interrupted:
            result.update(status='NOT_RUN', reason='Validation series interrupted; check not started', duration_seconds=0)
            results.append(result)
            continue
        missing = [key for key in check.get('requires_env', []) if not os.environ.get(key)]
        executables = check.get('requires_executables', check.get('executables', []))
        missing += [f'executable:{x}' for x in executables if not shutil.which(x)]
        if check.get('argv') and not shutil.which(check['argv'][0]):
            local = Path(check['cwd']) / check['argv'][0]
            if not local.is_file():
                missing.append('command executable')
        if missing:
            result['reason'] = f'Missing prerequisites: {", ".join(missing)}'
        elif not Path(check['cwd']).is_dir():
            result['reason'] = 'Missing working directory'
        else:
            try:
                with _locks(check.get('resources') or ['project:' + str(Path(root).resolve())]):
                    if observer is not None:
                        ran = True   # `finished` is called even when the run is interrupted or fails to start (output None), also during `started`
                        observer.started(check)
                    code, raw, timeout = _execute(check, (lambda stream, text: observer.line(check, stream, text)) if observer is not None else None,
                                                  (lambda stream, text: observer.partial(check, stream, text)) if observer is not None and hasattr(observer, 'partial') else None)
                output = raw.decode('utf-8', errors='replace')
                log_directory(root, directory)
                ensure_dir(directory, mode=0o700)
                log = directory / (hashlib.sha256(check['id'].encode()).hexdigest()[:12] + '.log')
                fd = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0), 0o600)
                with os.fdopen(fd, 'w', encoding='utf-8') as handle:
                    handle.write(_redact(output))
                result.update(exit_code=code, log=posix(log))
                from .testing.test_run import detect_tool   # lazy: `test_run` imports this module
                result['tests_run'], result['tests_skipped'] = _test_counts(output, detect_tool(check.get('argv') or check.get('command')))
                if timeout:
                    result['reason'] = 'Timeout; process group terminated'
                elif code != 0:
                    result.update(status='FAIL', reason='Nonzero exit code')
                elif check.get('success_pattern') and not re.search(check['success_pattern'], output):
                    result['reason'] = 'Required success evidence missing'
                elif check.get('kind', 'test') in ('test', 'tests', 'integration', 'e2e') and not check.get('success_pattern') and karma_unexecuted_reason(output):
                    result['reason'] = karma_unexecuted_reason(output)
                elif evidence_reason(check.get('kind', 'test'), result['tests_run'], result['tests_skipped'], bool(check.get('success_pattern')),
                                     check.get('allow_skips', False)):
                    result['reason'] = evidence_reason(check.get('kind', 'test'), result['tests_run'], result['tests_skipped'],
                                                       bool(check.get('success_pattern')), check.get('allow_skips', False))
                else:
                    result.update(status='PASS', reason='Check completed with required evidence')
            except KeyboardInterrupt:
                interrupted = True
                result['reason'] = 'Interrupted; process tree terminated and reaped; series stopped'
            except (OSError, ValueError, re.error) as error:
                result['reason'] = _redact(str(error))
            except Exception as error:   # noqa: BLE001 - an exception nobody planned for (e.g. in `observer.started`) ends THIS check as BLOCKED; `finished` below still runs and closes the record
                result['reason'] = _unexpected_reason(error)
                result['exit_code'] = None   # the command may have exited 0 before the failure: BLOCKED must not carry an exit code that reads as a pass
        result['duration_seconds'] = round(time.monotonic() - start, 6)
        if observer is not None and ran:
            try:
                observer.finished(check, result, output)
            except Exception:   # an observer must never change the result of the run (the exit code of a command)
                pass
        results.append(result)
    required = [r for r in results if r['required']]
    status = 'BLOCKED' if not required else ('FAIL' if any(r['status'] == 'FAIL' for r in required) else ('BLOCKED' if any(r['status'] != 'PASS' for r in required) else 'PASS'))
    return {'status': 'BLOCKED' if interrupted else status, 'results': results, 'interrupted': interrupted}


_LAYER_REFERENCE = re.compile(r'layer:([a-z0-9][a-z0-9-]*):(.*)', re.DOTALL)
SKILL_HOSTS = ('.github/skills', '.agents/skills', '.claude/skills')


def _owner_reference(layerset, name):
    """(Layer, relative path) of a layer reference: `layer:<id>:<path>` (an active layer) or the legacy
    `library:<path>` (= the core layer); None for a project path."""
    if name.startswith('library:'):
        layer = layerset.core
        if layer is None:
            raise ValueError(f'No active core layer for instruction path: {name}')
        return layer, name[len('library:'):]
    if name.startswith('layer:'):
        match = _LAYER_REFERENCE.fullmatch(name)
        if not match:
            raise ValueError(f'Invalid layer reference (expected layer:<id>:<path>): {name}')
        layer = layerset.get(match.group(1))
        if layer is None:
            raise ValueError(f'Layer {match.group(1)} of instruction path is not active for this project: {name}')
        return layer, match.group(2)
    return None


def _composite_matches(target, files):
    """True when the directory `target` holds exactly the files of `files` ({rel: (Layer, Path)}) and every
    entry resolves to its owner's file (a composite built by `link`, K4)."""
    present = set()
    for current, _dirs, names in os.walk(target):
        for name in names:
            present.add((Path(current) / name).relative_to(target).as_posix())
    if present != set(files):
        return False
    return all(os.path.realpath(target / rel) == os.path.realpath(path) for rel, (_layer, path) in files.items())


def skill_link_state(layerset, name, linked):
    """State of an installed skill symlink: `ok` (the skill directory of its only providing layer, or a
    composite of its layers in the cache, K4), `stale` (a composite of this skill that no longer matches
    the layers) or `foreign`."""
    target = Path(os.path.realpath(linked))
    try:
        files = layerset.skill_files(name)
    except _layers.LayerError:
        return 'foreign'
    owners = {layer.id for layer, _path in files.values()}
    providers = layerset.skill_providers(name)
    if len(owners) <= 1 and providers:
        owner = next((layer for layer, _path in files.values()), providers[-1])
        if target == Path(os.path.realpath(owner.root / 'skills' / name)):
            return 'ok'
    composed = Path(os.path.realpath(_layers.composed_root() / name))
    derived = Path(os.path.realpath(_layers.composed_root() / _layers.COMPOSED_DERIVED_DIR / name))   # composites of derived sets (C1)
    if target.parent in (composed, derived) and not target.name.endswith('.orphans'):
        return 'ok' if files and _composite_matches(target, files) else 'stale'
    return 'foreign'


def _installed_source(root, layerset, parts):
    """Layer file behind a path inside an installed skill symlink (`.github/skills/<n>/...`), or None.

    `ok` and `stale` links (a composite that no longer matches the layers; `doctor` reports it) map to
    the owner's file from `skill_files`; a file the layers do not have gives a path that does not exist
    in the last providing layer (a missing file, not an escape). Foreign links: None."""
    for prefix in SKILL_HOSTS:
        base = Path(prefix).parts
        if parts[:len(base)] == base and len(parts) > len(base):
            skill = parts[len(base)]
            installed = Path(root) / prefix / skill
            if not installed.is_symlink():
                return None
            state = skill_link_state(layerset, skill, installed)
            if state not in ('ok', 'stale'):
                return None
            rest = Path(*parts[len(base) + 1:]).as_posix() if len(parts) > len(base) + 1 else ''
            files = layerset.skill_files(skill)
            if rest in files:
                return files[rest][1]
            if state == 'ok':
                return contained(installed.resolve(), rest or '.')
            providers = layerset.skill_providers(skill)
            owner = providers[-1].root / 'skills' / skill if providers else installed.resolve()
            return contained(owner, rest or '.')
    return None


def source_path(root, library, name):
    """File of an instruction path: `layer:<id>:<path>` (a layer), `library:<path>` (the core layer),
    a path inside an installed skill symlink (the owning layer's file) or a project path."""
    if not isinstance(name, str) or not name:
        raise ValueError('Instruction path must be nonempty string')
    layerset = require_layerset(library, 'source_path')
    reference = _owner_reference(layerset, name)
    source = reference[1] if reference else name
    if not source or Path(source).is_absolute() or '..' in Path(source).parts or '\\' in source:
        raise ValueError(f'Instruction path escapes its owner: {name}')
    if reference:
        layer = reference[0]
        candidate = contained(layer.root, source)
        if not _layers._clean(layer.root / source, layer.root):
            raise ValueError(f'Instruction path is a symlink/junction in layer {layer.id}: {name}')
        return candidate
    found = _installed_source(root, layerset, Path(source).parts)
    return found if found is not None else contained(root, source)


KNOWLEDGE_SOURCES = {'lesson': ('lessons',), 'domain': ('entries',)}
# the list key of the other kind: in a lessons index `entries:` is never read, in a domain index `lessons:` (CORE-2810-LESSONKEY)
KNOWLEDGE_OTHER_KEY = {'lesson': 'entries', 'domain': 'lessons'}
_KNOWLEDGE_INDEX_NAMES = {'lesson': ('Lessons index', 'domain'), 'domain': ('Domain index', 'lessons')}


def knowledge_index_key_problems(root, library, manifest=None):
    """Project knowledge indexes holding the list key of the other kind (with or without their own key):
    `{'kind', 'directory', 'index', 'expected', 'found'}` with absolute `/` paths. The records under the other key are never read,
    so `doctor` reports an error and `route` a warning; the format does not change."""
    problems = []
    for kind, place in (('domain', 'domain'), ('lesson', 'lessons')):
        for directory, _ in knowledge_locations(root, manifest, library, place):
            index = contained(directory, 'index.yaml')
            if index.exists() and KNOWLEDGE_OTHER_KEY[kind] in read_yaml(index):
                problems.append({'kind': kind, 'directory': posix(directory), 'index': posix(index),
                                 'expected': KNOWLEDGE_SOURCES[kind][0], 'found': KNOWLEDGE_OTHER_KEY[kind]})
    return problems


def knowledge_index_key_error(problem):
    name, other = _KNOWLEDGE_INDEX_NAMES[problem['kind']]
    return (f"{name} lists its records under `{problem['expected']}:`, found `{problem['found']}:` (the key of the {other} index); "
            f"records under `{problem['found']}:` are not read, rename the key")


def knowledge_index_key_warning(problem):
    name, _ = _KNOWLEDGE_INDEX_NAMES[problem['kind']]
    return (f"{name} {problem['index']}: records under `{problem['found']}:` are not routed, the key is `{problem['expected']}:` "
            '(skillsync doctor reports it as an error)')


def _logical_path(project, setting):
    """Join and normalise without following symlinks, so a `docs` symlink keeps its logical parent."""
    return Path(os.path.normpath(project / setting))


MAX_KNOWLEDGE_DIRECTORIES = 8
KNOWLEDGE_LABELS = {'domain': ('domain', 'Domain knowledge'), 'lessons': ('lessons', 'Lessons')}


def _knowledge_setting(root, manifest, library, key):
    """Raw `workflow.knowledge.<key>` value (None when absent)."""
    return workflow_config(root, manifest or {}, library).get('knowledge', {}).get(key)


def _knowledge_elements(setting, key, default):
    """Elements of a knowledge setting: a string is a one-element list; absent = `default` (or None)."""
    if setting is None:
        return None if default is None else [default]
    if not isinstance(setting, list):
        return [setting]
    if not setting:
        raise ValueError(f'workflow.knowledge.{key} must not be an empty list')
    if len(setting) > MAX_KNOWLEDGE_DIRECTORIES:
        raise ValueError(f'workflow.knowledge.{key} must list at most {MAX_KNOWLEDGE_DIRECTORIES} directories')
    return list(setting)


def _absolute_anywhere(element):
    """One rule on every system: a leading `/` or `\\`, or a drive letter, makes a path absolute."""
    return element[0] in '/\\' or bool(PureWindowsPath(element).drive) or Path(element).is_absolute()


def _knowledge_directory(root, element, key, name, position):
    """Validate one setting element and return its logical directory.

    `position` is None for the plain string form (messages stay as before) and the element number for a list.
    """
    label = f'workflow.knowledge.{key}' if position is None else f'workflow.knowledge.{key}[{position}]'
    if not isinstance(element, str) or not element or _absolute_anywhere(element) or '\\' in element:
        raise ValueError(f'{label} must be a relative path')
    if Path(element).parts[-2:] != ('docs', name):
        raise ValueError(f'{label} must end with docs/{name}')
    project = Path(root).resolve()
    directory = _logical_path(project, element)
    if not directory.is_relative_to(project.parent):
        suffix = '' if position is None else f' ({label})'
        raise ValueError(f'{KNOWLEDGE_LABELS[key][1]} path escapes the project parent: {element}{suffix}')
    return directory


def _unique_directories(directories, key):
    """A directory may appear once, also through `..` or a symlink (compared logically and after `resolve`)."""
    seen = {}
    for position, directory in enumerate(directories):
        identities = {directory, directory.resolve()}
        for identity in identities:
            if identity in seen:
                raise ValueError(f'workflow.knowledge.{key}[{position}] repeats element {seen[identity]}: {directory}')
        seen.update({identity: position for identity in identities})


def knowledge_locations(root, manifest, library, kind):
    """Knowledge directories of a project as ordered `(directory, base)` pairs; `base` is the directory
    that contains `docs/`. `kind` is `domain` or `lessons`.

    `workflow.knowledge.domain` and `.lessons` are a string (`docs/domain`, or `../docs/domain` for separate
    backend/frontend projects) or a list of such paths (a product split across repositories; the order of
    the list is the order of the records). A list `domain` without `lessons` puts `docs/lessons` next to each
    domain directory.
    """
    key = name = kind
    setting = _knowledge_setting(root, manifest, library, key)
    default = f'docs/{name}' if kind == 'domain' else None
    elements = _knowledge_elements(setting, key, default)
    listed = isinstance(setting, list)
    if elements is None:  # lessons next to every domain directory
        found = []
        for directory, _ in knowledge_locations(root, manifest, library, 'domain'):
            sibling = directory.parent / 'lessons'
            if sibling not in found:
                found.append(sibling)
    else:
        found = [_knowledge_directory(root, element, key, name, position if listed else None)
                 for position, element in enumerate(elements)]
        _unique_directories(found, key)
    return [(directory, directory.parent.parent) for directory in found]


def knowledge_is_listed(root, manifest, library, kind):
    """True when the setting of `kind` uses the list form (a missing `lessons` follows `domain`)."""
    setting = _knowledge_setting(root, manifest, library, kind)
    if setting is None and kind == 'lessons':
        setting = _knowledge_setting(root, manifest, library, 'domain')
    return isinstance(setting, list)


def domain_location(root, manifest, library):
    """First knowledge domain directory and its base (thin wrapper over `knowledge_locations`)."""
    return knowledge_locations(root, manifest, library, 'domain')[0]


def lessons_location(root, manifest, library):
    """First project lessons directory (thin wrapper over `knowledge_locations`)."""
    return knowledge_locations(root, manifest, library, 'lessons')[0][0]


RECORD_PATH_LIMIT = 120


def _record_error(kind, position, index, record, problem):
    """`Invalid <kind> record #<position> (path: <path>) in <index>: <problem>`: the position in the list (from 1), the index file and the
    `path` of the record cut to `RECORD_PATH_LIMIT` characters (only when it is a text); no other value of the record is shown."""
    path = record.get('path') if isinstance(record, dict) else None
    shown = f' (path: {" ".join(path.split())[:RECORD_PATH_LIMIT]})' if isinstance(path, str) and path.strip() else ''
    return ValueError(f'Invalid {kind} record #{position}{shown} in {index}: {problem}')


def _validated_record(record, kind, position, index):
    if not isinstance(record, dict):
        raise _record_error(kind, position, index, record, 'record must be a mapping')
    for field in ('path', 'title'):
        if not isinstance(record.get(field), str):
            raise _record_error(kind, position, index, record, f'field {field} must be a string')
    for field in ('tags', 'paths'):
        try:
            strings(record.get(field, []), field)
        except ValueError:
            raise _record_error(kind, position, index, record, f'field {field} must be a list of nonempty strings') from None
    return record


def _layer_lessons(layerset, kind, key):
    """Lesson records of the layers: union of `workflow/lessons/index.yaml` + `index.d/` by `path` (K2);
    the lesson file per path from the layer that owns it (later wins)."""
    merged = require_layerset(layerset, 'knowledge_indexes').merged_file('workflow/lessons/index.yaml')
    last_source = {}
    for layer_id, index in merged.sources:
        data = read_yaml(index)
        if data.get('version', 1) != 1 or not isinstance(data.get(key, []), list):
            raise ValueError(f'Invalid {kind} index: {index}')
        last_source[layer_id] = index
    selected = []
    for position, record in enumerate(merged.data.get(key, []), 1):
        owner = merged.owners.get(f'lessons:{record.get("path")}') if isinstance(record, dict) else None
        index = last_source.get(owner) or (merged.sources[-1][1] if merged.sources else 'workflow/lessons/index.yaml')
        _validated_record(record, kind, position, index)
        rel = record['path']
        if Path(rel).is_absolute() or '..' in Path(rel).parts or '\\' in rel:
            raise ValueError(f'Path escapes project: {rel}')
        found = layerset.lesson_file(rel)
        if not found:
            raise ValueError(f'Missing indexed {kind}: workflow/lessons/{rel}')
        selected.append({**record, 'path': posix(found[1]), 'index': posix(index)})
    return selected


def knowledge_records(root, library, kind, manifest=None, layers=True):
    """`(record, base)` pairs in routing order: layer lessons, then the directories in the order of the setting
    (inside a directory the order of its `index.yaml`). `base` is the coordinate base of the record's `paths`
    (None = the project root); a directory without `index.yaml` is skipped (its repository may not be checked out).
    `layers=False` leaves out the layer lessons (`route` adds them itself to know the origin of a lesson)."""
    key = KNOWLEDGE_SOURCES[kind][0]
    place = 'domain' if kind == 'domain' else 'lessons'
    selected = []
    if kind == 'lesson' and layers:
        selected.extend((record, None) for record in _layer_lessons(library, kind, key))
    listed = knowledge_is_listed(root, manifest, library, place)
    for directory, base in knowledge_locations(root, manifest, library, place):
        index = contained(directory, 'index.yaml')
        if not index.exists():
            continue
        data = read_yaml(index)
        if data.get('version', 1) != 1 or not isinstance(data.get(key, []), list):
            raise ValueError(f'Invalid {kind} index: {index}')
        for position, record in enumerate(data.get(key, []), 1):
            _validated_record(record, kind, position, index)
            path = contained(directory, record['path'])
            if not path.is_file():
                raise ValueError(f'Missing indexed {kind}: {path}')
            selected.append(({**record, 'path': posix(path), 'index': posix(index)}, base if kind == 'domain' or listed else None))
    return selected


def knowledge_indexes(root, library, kind, manifest=None):
    return [record for record, _ in knowledge_records(root, library, kind, manifest)]


def lesson_indexes(root, library, manifest=None):
    return knowledge_indexes(root, library, 'lesson', manifest)


def domain_indexes(root, library, manifest=None):
    return knowledge_indexes(root, library, 'domain', manifest)


def uninstalled_skill(name, skills):
    """Skill name when `name` points into an installed-skills directory of a skill the project does not use."""
    parts = Path(name).parts if isinstance(name, str) else ()
    for prefix in ('.github/skills', '.agents/skills', '.claude/skills'):
        base = Path(prefix).parts
        if parts[:len(base)] == base and len(parts) > len(base) and parts[len(base)] not in skills:
            return parts[len(base)]
    return None


def knowledge_coordinates(project, base, files):
    """Project files (relative, `/`-separated) in the coordinates of a record owner: relative to its `base`,
    a file outside the base (sibling repository, base nested in the project) is prefixed with the project
    directory name; `base` None = project coordinates. Works on any `PurePath` flavour."""
    if base is None:
        return list(files)
    return [(project / f).relative_to(base).as_posix() if (project / f).is_relative_to(base)
            else f'{project.name}/{f}' for f in files]


def route(root, manifest, library, files, topics, tools_all=False, tools_history=False):
    files = normalize_files(root, files)
    config = workflow_config(root, manifest, library)
    selected = [rule for rule in config.get('routing', {}).get('rules', []) if
        any(matches(f, rule.get('paths', [])) for f in files) or set(topics) & set(rule.get('topics', []))]
    skills = expand_project_skills(manifest, library)
    skipped = []
    routed = []
    for rule in selected:
        kept = []
        for name in rule.get('instructions', []):
            skill = uninstalled_skill(name, skills)
            if skill:
                skipped.append({'instruction': name, 'reason': f'skill not installed: {skill}'})
            else:
                kept.append(name)
        routed.append({**rule, 'instructions': kept} if 'instructions' in rule else rule)
    selected = routed
    cache = {}

    def by_paths(record, base):
        if base not in cache:
            cache[base] = knowledge_coordinates(Path(root).resolve(), base, files)
        return any(matches(f, record.get('paths', [])) for f in cache[base])

    def relevant(record, base):
        return bool(set(topics) & set(record.get('tags', [])) or by_paths(record, base))
    # origin of a lesson passed explicitly: layer lessons first, then every lesson of `workflow.knowledge.lessons` (CORE-2500-KNOWPRUNE)
    lesson_records = ([(record, None, False) for record in _layer_lessons(library, 'lesson', KNOWLEDGE_SOURCES['lesson'][0])]
                      + [(record, base, True) for record, base in knowledge_records(root, library, 'lesson', manifest, layers=False)])
    candidates = [({**record, 'bytes': knowledge_budget.record_bytes(record['path'])}, not by_paths(record, base),
                   len(set(topics) & set(record.get('tags', []))), project)
                  for record, base, project in lesson_records if relevant(record, base)]
    budgets, _ = knowledge_budget.read_budgets(config)   # problems are reported by `doctor`, `route` stays silent
    lessons, omitted = knowledge_budget.prune_tag_lessons(candidates, budgets['tag_lessons'], budgets['tag_lessons_bytes'])
    domain = [{**record, 'bytes': knowledge_budget.record_bytes(record['path'])}
              for record, base in knowledge_records(root, library, 'domain', manifest)
              if record.get('load') == 'bootstrap' or 'domain' in topics or relevant(record, base)]
    key_warnings = [knowledge_index_key_warning(problem) for problem in
                    _layers.lessons_index_key_problems(require_layerset(library, 'route'))
                    + knowledge_index_key_problems(root, library, manifest)]
    return {'status': 'NOT_RUN', 'files': files, 'topics': topics, 'routes': selected, 'skipped': skipped,
            'lessons': lessons, 'domain': domain, 'size': knowledge_budget.size_summary(domain, lessons), 'lessons_omitted': omitted,
            'delivery': delivery_info(manifest),
            'ceremony': ceremony_info(manifest), 'specs': specs_info(root, manifest),
            **tools_route.tools_section(root, library, files, topics, everything=tools_all, history=tools_history),
            **linkage.report_fields(root, manifest, library),   # only when the skills of the manifest are not linked (CORE-1150-UNLINKED)
            **({'warnings': key_warnings} if key_warnings else {}),   # a knowledge index with the other kind's list key (CORE-2810-LESSONKEY)
            'note': 'Context selection only; instructions, lessons and domain records were not executed' + knowledge_budget.omitted_note(omitted)
                    + (f'. {len(key_warnings)} knowledge index(es) use the wrong list key, see warnings' if key_warnings else '')}


def _tree_hash(path):
    digest = hashlib.sha256()
    for file in sorted(item for item in Path(path).rglob('*') if item.is_file()):
        relative = file.relative_to(path)
        if '.git' in relative.parts:
            continue
        data = file.read_bytes()
        if b'\0' not in data[:8000]:
            data = data.replace(b'\r\n', b'\n')
        digest.update(relative.as_posix().encode() + b'\0')
        digest.update(data + b'\0')
    return digest.hexdigest()


INSTRUCTION_FILES = ['CLAUDE.md', 'AGENTS.md', '.github/copilot-instructions.md']
AGENTS_BEGIN, AGENTS_END = '<!-- SKILLSYNC:CODEX-BEGIN -->', '<!-- SKILLSYNC:CODEX-END -->'
CODEX_NOTE_BEGIN = '<!-- SKILLSYNC:CODEX-NOTE-BEGIN -->'


CLAUDE_MD_HEADER = '# CLAUDE.md\n\nThis file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.\n\n'


def generated_claude_import(root):
    """Generated CLAUDE.md (skillsync header) that only imports AGENTS.md. A handwritten `@AGENTS.md` is not ours."""
    path = Path(root) / 'CLAUDE.md'
    if not path.is_file() or path.is_symlink():
        return False
    text = path.read_text(encoding='utf-8')
    return text.startswith(CLAUDE_MD_HEADER) and text[len(CLAUDE_MD_HEADER):].strip() == '@AGENTS.md'


def claude_imports_agents(root):
    """`agents` entrypoint mode, inferred from artifacts: the generated import, or the Codex note that only the
    `agents` block carries (also with `claude: false`)."""
    path = Path(root) / 'AGENTS.md'
    note = path.is_file() and CODEX_NOTE_BEGIN in path.read_text(encoding='utf-8')
    return generated_claude_import(root) or note


def agents_block_body(root):
    """Instruction body of the skillsync block in AGENTS.md (without the Codex note), '' when missing or malformed."""
    path = Path(root) / 'AGENTS.md'
    text = path.read_text(encoding='utf-8') if path.is_file() else ''
    if text.count(AGENTS_BEGIN) != 1 or text.count(AGENTS_END) != 1:
        return ''
    return text.split(AGENTS_BEGIN, 1)[1].split(AGENTS_END, 1)[0].split(CODEX_NOTE_BEGIN, 1)[0].strip()


INSTRUCTION_PATH_EXTENSIONS = ('md', 'yaml', 'yml', 'json', 'py', 'sh', 'ps1', 'toml', 'ts', 'cs', 'html')
INSTRUCTION_WARNING_LIMIT = 30


def _outside_fences(text):
    """Drop fenced code blocks (also indented, ``` or ~~~) line by line."""
    kept, fence = [], None
    for line in file_lines(text):
        marker = re.match(r'\s*(`{3,}|~{3,})', line)
        if fence:
            if marker and marker.group(1)[0] == fence[0] and len(marker.group(1)) >= len(fence) and not line.strip().strip(fence[0]):
                fence = None
        elif marker:
            fence = marker.group(1)
        else:
            kept.append(line)
    return '\n'.join(kept)


def instruction_ignores(config):
    """Return (path globs, skill globs, error) from workflow.doctor.ignore_instruction_drift."""
    entries = config.get('doctor', {}).get('ignore_instruction_drift', [])
    if not isinstance(entries, list) or len(entries) > 50:
        return [], [], 'workflow.doctor.ignore_instruction_drift must be a list of at most 50 strings'
    paths, skill_globs = [], []
    for entry in entries:
        if not isinstance(entry, str) or not entry.strip() or len(entry) > 200:
            return [], [], 'workflow.doctor.ignore_instruction_drift entries must be non-empty strings of at most 200 characters'
        if entry.startswith('skill:'):
            skill_globs.append(entry[6:])
        else:
            paths.append(entry[5:] if entry.startswith('path:') else entry)
    return paths, skill_globs, None


def instruction_drift(root, library, skills, ignore_paths=(), ignore_skills=()):
    """Warnings about paths and skills named in generated instructions that do not exist (in the project
    or in any active layer)."""
    layerset = require_layerset(library, 'instruction_drift')
    root = Path(root)
    layer_roots = list(layerset.roots)
    bases = [layer / base for layer in layer_roots for base in ('', 'skills', 'skills/workflow', 'skills/workflow/references')]
    installed = set(skills)
    missing, skill_problems = {}, {}
    for name in INSTRUCTION_FILES:
        path = root / name
        try:
            if not path.is_file() or not path.resolve().is_relative_to(root.resolve()):
                continue
            text = _outside_fences(path.read_text(encoding='utf-8'))
        except (OSError, UnicodeDecodeError):
            continue
        candidates = [(item.split('#', 1)[0], True) for item in re.findall(r'\]\(([^)\s]+)\)', text)]
        for token in re.findall(r'`([^`\n]+)`', text):
            if re.fullmatch(r'[\w./-]+', token):
                candidates.append((token, False))
        skill_names = re.findall(r'(?i)\bskill(?:a|u|e|i|em)?\s+`([A-Za-z0-9][\w.-]*)`', text)
        for candidate, is_link in candidates:
            if not candidate or re.match(r'[a-z][a-z0-9+.-]*:', candidate, re.I) or candidate.startswith(('/', '#')):
                continue
            link = re.search(r'skills/([A-Za-z0-9][\w.-]*)/SKILL\.md$', candidate)
            if link:
                skill_names.append(link.group(1))
                continue
            relative = candidate[2:] if candidate.startswith('./') else candidate
            if '..' in relative.split('/') or re.search(r'[<>{}*$~\s]', relative) or relative.startswith(('.skillsync/', '.claude/', '.agents/', '.codex/')):
                continue
            if relative.rsplit('.', 1)[-1] not in INSTRUCTION_PATH_EXTENSIONS and not (is_link and relative.endswith('/')):
                continue
            if not is_link:
                first = relative.split('/')[0]
                if '/' not in relative or relative.endswith('/') or not any((base / first).is_dir() for base in [root] + layer_roots):
                    continue
            if any(fnmatch.fnmatchcase(candidate, glob) for glob in ignore_paths):
                continue
            known = [root / relative, path.parent / relative] + [base / relative for base in bases]
            if not any(item.exists() for item in known):
                missing.setdefault(candidate, []).append(name)
        for skill in skill_names:
            if any(fnmatch.fnmatchcase(skill, glob) for glob in ignore_skills):
                continue
            if '..' in skill or not layerset.providers(f'skills/{skill}/SKILL.md'):
                skill_problems.setdefault(f'Skill named in instructions is not in the library: {skill}', [])
            elif skill not in installed:
                skill_problems.setdefault(f'Skill named in instructions is not installed in the project: {skill}', [])
    messages = [f'Missing path referenced in instructions: {candidate} ({", ".join(dict.fromkeys(files))})'
                for candidate, files in missing.items()] + list(skill_problems)
    if len(messages) > INSTRUCTION_WARNING_LIMIT:
        extra = len(messages) - INSTRUCTION_WARNING_LIMIT
        messages = messages[:INSTRUCTION_WARNING_LIMIT] + [f'… and {extra} more']
    return messages


_PLAN_RUN = RUN_LINE   # `Przebieg:` (PL) albo `Run:` (EN, tylko w nagłówku); `.search`/`.group(1)`, tolerancja `\r` (plan z końcami linii Windows)
_PLAN_DAY = re.compile(r'^(\d{4}-\d{2}-\d{2})-')
_RUN_ID = plan_closure.RUN_ID
RUN_LINE_FROM = '2026-11-01'


def _closure_run_state(root, head):
    """The run of a plan to close, for the closure finding: no `Przebieg:` line, an invalid id, a missing run directory,
    a run without a `final` record or a run that already has one."""
    line = _PLAN_RUN.search(head)
    if not line:
        return 'no `Przebieg:` line'
    run_id = line.group(1)
    if not _RUN_ID.fullmatch(run_id):
        return 'invalid run id in the `Przebieg:` line'
    if plan_closure.has_final_record(root, run_id):
        return f'run `{run_id}` has a `final` record'
    directory = Path(root) / '.skillsync' / 'runs' / run_id
    if directory.is_symlink() or not directory.is_dir():
        return f'run `{run_id}` does not exist'
    return f'run `{run_id}` has no `final` record'


SUMMARY_MISSING = f'the plan has no `## {PLAN_SUMMARY}` (or `## Summary for humans`) section or it is empty (what changes, what is not done, risks, decisions to make)'


def plan_summary_missing(text):
    """True when a plan being prepared (`draft`, `approved`) has no (or an empty) `## Streszczenie dla człowieka`; older plans
    (`in_progress`, `done`, `archived`) are not asked for it."""
    status = _STATUS.search(text[:4000])
    word = status_word(status) if status else ''
    return word in ('draft', 'approved') and plan_summary(text) is None


def plan_summary_findings(root):
    """Paths of the plans in `docs/plans` that miss the human summary (see `plan_summary_missing`). Read only."""
    directory = Path(root) / 'docs' / 'plans'
    if directory.is_symlink() or not directory.is_dir():
        return []
    found = []
    for path in sorted(directory.glob('*.md')):
        if path.is_symlink() or not path.is_file() or path.name.lower() == 'readme.md':
            continue
        try:
            if path.stat().st_size > MAX_PLAN_BYTES:
                continue
            text = path.read_text(encoding='utf-8')
        except (OSError, UnicodeDecodeError):
            continue
        if plan_summary_missing(text):
            found.append(f'docs/plans/{path.name}')
    return found


_CLOSURE_TOKEN = protocol_tokens.names('closure')[0]
BAD_CLOSURE_LINE = (f'Invalid `{_CLOSURE_TOKEN}` line (expected `{_CLOSURE_TOKEN} final <YYYY-MM-DD> <40 hex sha>`); '
                    'it does not close the plan')
STALE_CLOSURE_LINE = (f'Stale `{_CLOSURE_TOKEN}` line in a plan that is still in_progress; remove it or close the run again '
                      '(`skillsync checkpoint --final`)')
CLOSED_NOT_DONE = (f'All Progress steps are checked and the `{_CLOSURE_TOKEN}` line is present but the plan is still in_progress; '
                   'set `Status: done` (spec implemented); if the plan was reopened, remove the old line and close the run again')
WAITING_FOR_PR = (f'All Progress steps are checked and the `{_CLOSURE_TOKEN}` line is present; the plan is waiting for the pull request '
                  '(`Ticket:` without `PR:`): after the pull request add the `PR:` line and set `Status: done` (spec implemented)')


def plan_closure_findings(root, agentflow=False):
    """Ostrzeżenia o niezamkniętych planach: `done` bez zamknięcia przebiegu (ocena: `plan_closure.closure_verdict`),
    `in_progress` ze wszystkimi krokami `Progress` odhaczonymi albo z linią zamknięcia, `approved` ze skończoną pracą
    (`status.finished_work`) i linia zamknięcia o złym kształcie: [(ścieżka, powód)]. Tylko odczyt."""
    from . import plan_text   # CORE-2120-SPEC-DRAFT-DOCTOR: a `done` plan whose spec is not `implemented` (lazy, as below)
    directory = Path(root) / 'docs' / 'plans'
    if directory.is_symlink() or not directory.is_dir():
        from .testing import test_gate   # no plans in the project, but a run may have one registered outside it (`checkpoint --plan`)
        return test_gate.plan_findings(root) + _registered_spec_findings(root)
    found = []
    for path in sorted(directory.glob('*.md')):
        if path.is_symlink() or not path.is_file() or path.name.lower() == 'readme.md':
            continue
        try:
            if path.stat().st_size > MAX_PLAN_BYTES:
                continue
            text = path.read_text(encoding='utf-8')
        except (OSError, UnicodeDecodeError):
            continue
        head = text[:4000]
        status = _STATUS.search(head)
        word = status_word(status) if status else ''
        label = f'docs/plans/{path.name}'
        if word == 'done':
            found += [(label, reason) for reason in plan_text.spec_status_findings(root, label, text)]
        closing = protocol_tokens.closure_line(text)
        waiting = plan_text_needs_human(word, text) if word in ('in_progress', 'approved') else []
        if word == 'approved' and not waiting:   # open or act-only steps: an `approved` plan gets no remark, with a closure line or not
            continue
        if word in ('done', 'in_progress', 'approved') and not closing and protocol_tokens.closure_line_present(text):
            found.append((label, BAD_CLOSURE_LINE))
        if word in ('in_progress', 'approved') and closing:   # empty `waiting`: open steps, the only case of a stale line
            reason = {('closure',): CLOSED_NOT_DONE, ('pull_request',): WAITING_FOR_PR}.get(tuple(waiting), STALE_CLOSURE_LINE)
            found.append((label, reason.replace('still in_progress', f'still {word}')))
            continue
        if waiting == ['closure']:
            found.append((label, f'All Progress steps are checked but the plan is still {word}'
                                 f' ({_closure_run_state(root, head)}); close it: Result section, '
                                 '`retro-quality`, `skillsync checkpoint --final`, Status done (spec implemented), '
                                 'or uncheck the unfinished step'))
            continue
        if word != 'done':
            continue
        line = _PLAN_RUN.search(head)
        day = _PLAN_DAY.match(path.name)
        if not line:
            if agentflow and day and day.group(1) >= RUN_LINE_FROM:
                found.append((label, 'Plan is done but has no `Przebieg:` line; add the run id and close the run'))
            continue
        run_id = line.group(1)
        if not _RUN_ID.fullmatch(run_id):
            found.append((label, 'Invalid run id in the `Przebieg:` line'))
            continue
        state = plan_closure.closure_verdict(root, text)['state']
        # `foreign` stays silent: `.skillsync/runs` is outside git, a run of another machine or checkout leaves no trace here and this session cannot close it
        if state == 'open' or state == 'bad-line' and plan_closure.run_evidence(root, run_id) == 'open':
            found.append((label, f'Plan is done but run `{run_id}` has no `final` record; '
                                 'close it with `skillsync checkpoint --final` and run `skillsync retro`'))
    from .testing import test_gate   # 180-A: a test step ([T]) checked without a passing `test-run`
    found += test_gate.plan_findings(root)
    from . import plan_fresh   # CORE-1150: a plan that is stale against the checkpoints and the log of runs (hosts without hooks see it here)
    found += plan_fresh.plan_findings(root)
    return found + _registered_spec_findings(root)


def _registered_spec_findings(root):
    """`spec-not-implemented`/`spec-unreadable` of the plans registered outside the project (`checkpoint --plan`, label `external:<file>`): the spec
    is read below the plan repository (the directory above its `docs/plans`), never below the project."""
    from . import plan_text
    from .testing import test_gate
    found = []
    for label, path, text in test_gate.registered_plans(root):
        found += [(label, reason) for reason in plan_text.spec_status_findings(path.parent.parent.parent, label, text)]
    return found


MANIFEST_PATH = '.github/.skillsync.yaml'
MACHINE_ONLY_KEYS = ('layers', 'layer_rules')


def _files_hash(files):
    """`_tree_hash` of the directory a per-file copy of `files` ({rel: (Layer, Path)}) gives."""
    digest = hashlib.sha256()
    for rel in sorted(files, key=lambda item: Path(item)):
        if '.git' in Path(rel).parts:
            continue
        data = Path(files[rel][1]).read_bytes()
        if b'\0' not in data[:8000]:
            data = data.replace(b'\r\n', b'\n')
        digest.update(Path(rel).as_posix().encode() + b'\0')
        digest.update(data + b'\0')
    return digest.hexdigest()


def _name_mismatch(root, name, layerset):
    """`project.name` vs the project path (K3) when the layers came from `--layer` (resolution by rule
    already reports `project-name-mismatch`)."""
    if layerset.origin == 'rule' or not isinstance(name, str) or not name.strip('/'):
        return False
    system = _layers.current_system()
    wanted = '/' + _layers._norm_text(name.strip('/'), system)
    project = Path(root).resolve()
    candidates = {project, _layers.main_worktree(project)} - {None}  # a linked worktree: its main repo too
    return not any(_layers.normalize_path(item, system).endswith(wanted) for item in candidates)


def layer_findings(root, manifest, layerset):
    """K3/K12 part of `doctor`: [(level, path, reason)].

    Manifest: `layers`/`layer_rules` = error (machine config only), the manifest library setting under
    `sync` = warning (ignored), `project.name` vs the project path = warning. Layers (`check_layers`
    without hooks and orphans): `blocked` (core_min, requires, missing version/core_min, invalid
    layer.yaml...; `link` refuses these) = error, other findings = warning (README/CHANGELOG, generator vs
    core version...), `info` (absent layer) omitted. Also errors: the codes listed in the loop below (attribution, lessons
    index key). Details: `skillsync layers check`."""
    found = []
    for key in MACHINE_ONLY_KEYS:
        if key in manifest:
            found.append(('error', MANIFEST_PATH, f'`{key}` is not a manifest key: layers and layer_rules live only in '
                                                  'the machine config (`skillsync layers use`); remove it'))
    sync = manifest.get('sync')
    if isinstance(sync, dict) and 'library' in sync:
        found.append(('warning', MANIFEST_PATH, 'Manifest `sync: {library: ...}` is ignored: layers come only from the '
                                                'machine config (`skillsync layers list`); remove the key'))
    project = manifest.get('project')
    name = project.get('name') if isinstance(project, dict) else None
    if _name_mismatch(root, name, layerset):
        found.append(('warning', MANIFEST_PATH, f'project.name {name!r} does not match the project path; layers are '
                                                'chosen by path only'))
    for item in _layers.check_layers(layerset, hooks=False, trust=True, orphans=False):
        severity = item.get('severity')
        if severity == 'info':
            continue
        if item.get('code') == 'project-name-mismatch':
            found.append(('warning', MANIFEST_PATH, item['message']))
            continue
        label = f'layer:{item["layer"]}' if item.get('layer') else 'layers'
        found.append(('error' if severity == 'blocked' or item.get('code') in ('attribution-text', 'attribution-data-invalid', 'lessons-index-key') else 'warning', label,
                      f'{item["message"]} (details: `skillsync layers check`)'))
    return found


GENERATED_PREFIXES = ('.github/skills/', '.claude/skills/', '.agents/skills/', '.claude/agents/', '.codex/', '.github/copilot-instructions.md',
                      'CLAUDE.md', 'AGENTS.md', '.mcp.json')   # what `link` writes; the manifest is not here (it may be tracked on purpose)


def tracked_generated_files(root):
    """Files that `link` generates, are listed in a `.gitignore` and are tracked in git anyway (one `git ls-files -ci` call); [] outside git."""
    try:
        process = subprocess.run(['git', '-C', str(root), 'ls-files', '-ci', '--exclude-standard', '-z'], capture_output=True, timeout=15, check=False)
    except (OSError, subprocess.SubprocessError):
        return []
    if process.returncode:
        return []
    return sorted(item for item in (os.fsdecode(raw) for raw in process.stdout.split(b'\0') if raw) if item.startswith(GENERATED_PREFIXES))


def untrack_message(root, tracked, per_line=8, max_lines=20):
    """The warning about tracked generated files with a command that can be pasted as it stands: `git -C <project>` (any directory), the full list of
    paths in lines of `per_line`, every path quoted; `CLAUDE.md` and `AGENTS.md` are named only as a condition (a project may track them on purpose).
    A tracked role `link` did not create (`rolestate.foreign_tracked_roles`, the roles of K18) is never in the command, whatever the language."""
    from . import rolestate
    names = [item[len('.claude/agents/'):-len('.md')] for item in tracked if item.startswith('.claude/agents/') and item.endswith('.md')]
    foreign = set(rolestate.foreign_tracked_roles(root, names))
    skipped = [item for item in tracked if item in foreign]
    tracked = [item for item in tracked if item not in foreign]
    note = ''
    if skipped:
        note = (f'Not listed for untracking, because `skillsync link` on this machine did not generate them or they changed since generated: '
                f'{", ".join(skipped)} (an untouched file of `link`, typically in a clone without the state, can be removed and `skillsync link` run; '
                f'leave a hand written or edited file: removing it loses its changes).')
    if not tracked:
        return f'{len(skipped)} file(s) listed in .gitignore are tracked in git. {note}'
    lines = []
    for start in range(0, min(len(tracked), per_line * max_lines), per_line):
        paths = ' '.join(_layers._quote_arg(item) for item in tracked[start:start + per_line])
        lines.append(f'git -C {_layers._quote_arg(str(root))} rm --cached -- {paths}')
    more = len(tracked) - per_line * max_lines
    text = (f'{len(tracked)} file(s) listed in .gitignore are tracked in git: `skillsync link` shows generated files as changed and a new worktree starts '
            f'with stale links. Untrack them (the files stay on disk):\n' + '\n'.join(lines))
    if more > 0:
        text += f'\n(and {more} more: run `skillsync doctor` again after these)'
    if any(item in ('CLAUDE.md', 'AGENTS.md') for item in tracked):
        text += '\nCLAUDE.md and AGENTS.md: untrack them only if `skillsync link` generates them for this project (a project may track them on purpose).'
    if note:
        text += '\n' + note
    return text


def other_skill_reference_resolves(layerset, skills, reference):
    """True for `../<other-skill>/<file>` when some layer provides `skills/<other-skill>/<file>`: installed skills are siblings,
    so such a link works even when the file lives in another layer than the skill that links it and the other skill is installed
    in the project (`skills`). Anything else (no `../<name>/` prefix, an empty, `.` or `..` segment after it, a skill that the project
    does not install) is not resolved here."""
    parts = reference.split('/')
    if len(parts) < 3 or parts[0] != '..' or parts[1] not in skills or any(part in ('', '.', '..') for part in parts[1:]):
        return False
    try:
        return layerset.resolve('skills/' + '/'.join(parts[1:])) is not None
    except (_layers.LayerError, ValueError):
        return False


def installed_entry_sets(root, manifest, layerset, rels):
    """`rel -> LayerSet` an installed skill entry is built from, as `link` chooses it (`cli.file_set`): an entry "to git" (tracked, or git could
    not tell) has the set of the rule shaped by the manifest key `language`, every other one the set of the machine."""
    key = manifest.get('language')
    shared = _layers.file_layerset(layerset, key if key in ('pl', 'en') else None)[0]
    if shared.ids == layerset.ids:
        return lambda rel: layerset   # the state cannot change the set, so git is not asked
    states = filestate.ProjectFileState(root)
    states.prepare(rels)
    return lambda rel: shared if states.state(rel) in (filestate.TRACKED, filestate.UNKNOWN) else layerset


def role_language_message(rel, skills_language, manifest_language):
    """K18: the warning about a tracked role `link` did not create, while the skills of the project are in `skills_language`."""
    text = (f"the role {rel} is tracked in git and `skillsync link` did not create it or it changed since generated, so `link` does not change it "
            f"and it keeps the language its author "
            f"wrote (the skills of this project are in '{skills_language}'); to have it in '{skills_language}', move it to a layer of your own and remove the file; "
            f"a role that `link` generated earlier (a clone has no state) and nobody edited only needs the file removed and `skillsync link` run; "
            f"removing an edited file loses its changes, so move them into the layer first")
    if manifest_language == 'pl':
        text += ("; the manifest language is 'pl': files shared in the repository have the language of the manifest, so the role stays in Polish "
                 "even after `link` takes it over")
    return text


def doctor(root, manifest, library):
    layerset = require_layerset(library, 'doctor')
    config = workflow_config(root, manifest, layerset)
    findings = []
    def finding(level, path, reason):
        findings.append({'level': level, 'path': posix(path), 'reason': reason})
    for level, path, reason in layer_findings(root, manifest, layerset):
        finding(level, path, reason)
    from . import i18n, translations   # the interface language of the manifest against the language of the layers (CORE-1130-I18N)
    manifest_language, language_warning = i18n.resolve_language(manifest)
    machine_path = layerset.config.path
    machine_warnings = i18n.machine_language(machine_path)[1]   # a bad key `language` of the machine config: a warning, the manifest decides (K3)
    language, language_source, _ = i18n.effective_language(manifest, config_path=machine_path)   # the machine key beats the manifest (K8)
    for message in machine_warnings:
        finding('warning', posix(machine_path), message)
    for message in ([language_warning] if language_warning else []) + [item['message'] for item in translations.language_findings(layerset, language, language_source)]:
        finding('warning', '.github/.skillsync.yaml', message)
    if manifest.get('language') is not None:   # an explicit key only (L2): without it the tracked files follow today's rules
        for item in translations.manifest_language_findings(layerset, manifest_language, language if language_source == 'machine' else None):
            finding('warning', '.github/.skillsync.yaml', item['message'])
    from . import supersedes   # a layer replacing local files of the project (CORE-1140-SUP-TOOLS): texts only, nothing from a layer is run
    for item in supersedes.doctor_findings(root, manifest, layerset):
        finding(item['level'], item['path'], item['reason'])
    from . import tools_check   # the tool index of the project against its files: warnings, nothing is run
    for _code, message in tools_check.project_findings(root):
        finding('warning', 'docs/tools/index.yaml', message)
    skills = expand_project_skills(manifest, library)
    agentflow = WORKFLOW_SKILL in skills or LEGACY_WORKFLOW_SKILL in skills
    declared = manifest.get('skills')
    if isinstance(declared, list) and LEGACY_WORKFLOW_SKILL in declared:
        finding('warning', '.github/.skillsync.yaml',
                f'Deprecated skill name `{LEGACY_WORKFLOW_SKILL}` in skills:; replace it with `{WORKFLOW_SKILL}` '
                f'(the old name still works as an alias)')
    if isinstance(declared, list) and 'go-jira' in declared:
        finding('warning', '.github/.skillsync.yaml',
                'Deprecated skill `go-jira` in skills: it was removed from the library; replace it with `acli` '
                '(the old name resolves to `acli` when the library has it)')
    roles = manifest.get('agents')
    if isinstance(roles, list) and 'Explore' in roles:
        finding('warning', '.github/.skillsync.yaml',
                'Renamed role `Explore` in agents: replace it with `explore` (the old name still works as an alias '
                'for one release); then run `skillsync link`')
    dispatch_errors, dispatch_warnings = validate_dispatch(manifest.get('dispatch'))
    for message in dispatch_errors:
        finding('error', '.github/.skillsync.yaml', message)
    for message in dispatch_warnings:
        finding('warning', '.github/.skillsync.yaml', message)
    delivery_errors, delivery_warnings = validate_delivery_mode(manifest)
    for message in delivery_errors:
        finding('error', '.github/.skillsync.yaml', message)
    for message in delivery_warnings:
        finding('warning', '.github/.skillsync.yaml', message)
    from .feedback import validate_feedback_manifest
    feedback_errors, feedback_warnings = validate_feedback_manifest(manifest)
    for message in feedback_errors:
        finding('error', '.github/.skillsync.yaml', message)
    for message in feedback_warnings:
        finding('warning', '.github/.skillsync.yaml', message)
    dashboard_errors, dashboard_warnings = validate_dashboard(manifest.get('dashboard'), 'dashboard', narrow_only=True)
    for message in dashboard_errors:
        finding('error', '.github/.skillsync.yaml', message)
    for message in dashboard_warnings:
        finding('warning', '.github/.skillsync.yaml', message)
    ceremony_errors, _ = validate_ceremony(manifest)
    for message in ceremony_errors:
        finding('error', '.github/.skillsync.yaml', message)
    escalation_errors, escalation_warnings = validate_escalation(manifest)   # `workflow.escalation` (CORE-2110-ESCALATE): a present key must be a non-empty list of valid rules
    for message in escalation_errors:
        finding('error', '.github/.skillsync.yaml', message)
    for message in escalation_warnings:
        finding('warning', '.github/.skillsync.yaml', message)
    from .limits import doctor_warnings   # soft limit of the sub-agents (CORE-2400-SMALL): the same texts as `skillsync resources`
    for message in doctor_warnings(manifest):
        finding('warning', '.github/.skillsync.yaml', message)
    for level, path, reason in specs_findings(root, manifest):
        finding(level, path, reason)
    from .backlog import link_problems as backlog_link_problems, validate_backlog   # lazy: only `doctor` reads it
    backlog_errors, backlog_warnings = validate_backlog(manifest)   # `workflow.backlog` (CORE-2110-BACKLOG-INTAKE): a present key is a mapping with a relative `.md` path
    for message in backlog_errors + backlog_link_problems(root, manifest):   # a link on the way to the file or to the progress file is refused as the reader refuses it
        finding('error', '.github/.skillsync.yaml', message)
    for message in backlog_warnings:
        finding('warning', '.github/.skillsync.yaml', message)
    for severity, message in claude_manifest.findings(manifest):
        finding(severity, '.github/.skillsync.yaml', message)
    prototype_errors, prototype_warnings = [], []
    if manifest.get('prototype') is not None:   # `validate_prototype(None, ...)` is ([], []); the prototype engine is a heavy import
        from .prototype import validate_prototype
        prototype_errors, prototype_warnings = validate_prototype(manifest.get('prototype'), root)
    for message in prototype_errors:
        finding('error', '.github/.skillsync.yaml', message)
    for message in prototype_warnings:
        finding('warning', '.github/.skillsync.yaml', message)
    # without a section only the default root counts (the prototype engine is a heavy import); `chat_doctor_findings` resolves the real root
    if not prototype_errors and (manifest.get('prototype') is not None or (Path(root) / 'docs' / 'prototypes').is_dir()):
        from .prototype import chat_doctor_findings   # the state of the acceptance by a word in the chat, old engine copies (CORE-2101-ACCEPTWORD)
        for level, message in chat_doctor_findings(root, manifest):
            finding(level, '.github/.skillsync.yaml', message)
    codex_defaults = layerset.merged_file('codex.yaml').data
    codex_local = manifest.get('codex') if isinstance(manifest.get('codex'), dict) else {}
    def enabled(engine, default):
        setting = manifest.get(engine, default)
        return setting is not False and (not isinstance(setting, dict) or setting.get('enabled', True))
    hosts = linkage.skill_hosts(manifest, layerset, skills)   # the same hosts and exclusions as `linkage_status` (CORE-1150-UNLINKED)
    for directory, line in linkage.summary(linkage.linkage_status(root, manifest, layerset)):   # one summary per host before the per-skill errors
        finding('error', directory, line)
    entry_set = installed_entry_sets(root, manifest, layerset, [f'{prefix}/{name}' for _host, prefix, excluded in hosts
                                                              for name in skills if name not in excluded])
    as_text = {}   # per host directory: the links that git wrote as files, one `git ls-files` for the host and only when needed
    for name in skills:
        found = layerset.resolve(f'skills/{name}/SKILL.md')
        if not found:
            finding('error', f'skills/{name}/SKILL.md', 'Missing skill'); continue
        path = found[1]
        content = path.read_text(encoding='utf-8')
        try:
            metadata = load_yaml(content.split('---', 2)[1]) if content.startswith('---\n') else {}
            if not isinstance(metadata, dict) or not metadata.get('name') or not metadata.get('description'):
                finding('error', path, 'Missing name/description frontmatter')
            elif len(str(metadata['description']).encode('utf-8')) > 200:
                finding('warning', path, 'Skill description longer than 200 bytes')
            for _klass, remark in skill_frontmatter.check(metadata):   # never an error (the skills of the org and personal layers are not ours)
                finding('warning', path, remark)
        except (yaml.YAMLError, IndexError):
            finding('error', path, 'Invalid skill frontmatter')
        for _host, prefix, excluded in hosts:
            if name in excluded:
                continue
            linked = Path(root) / prefix / name
            if prefix not in as_text and linked.exists() and not linked.is_symlink():
                as_text[prefix] = checked_out_links(Path(root) / prefix, [other for other in skills if other not in excluded])
            if not linked.exists():
                if linked.is_symlink():   # a link of another tree (a tracked link in a fresh worktree) or of a cleaned cache
                    finding('error', linked, f'Installed skill symlink points to a target that does not exist; run `skillsync link {_layers._quote_arg(str(root))}`')
                else:
                    finding('error', linked, f'Missing installed skill; run `skillsync link {_layers._quote_arg(str(root))}`')
            elif linked.is_symlink():
                state = skill_link_state(entry_set(f'{prefix}/{name}'), name, linked)
                if state == 'stale':
                    finding('error', linked, 'Installed skill symlink points to a stale composite; run `skillsync link`')
                elif state != 'ok':
                    finding('error', linked, 'Foreign installed skill symlink')
            elif name in as_text[prefix]:
                finding('error', linked, f'A regular file stands where the skill link should be: git tracks it as a link but did not recreate it (core.symlinks '
                                         f'is off, or links cannot be created); run `skillsync link {_layers._quote_arg(str(root))}`')
            elif not linked.is_dir() or any(item.is_symlink() for item in linked.rglob('*')):
                finding('error', linked, 'Invalid installed skill copy')
            elif _tree_hash(linked) != _files_hash(entry_set(f'{prefix}/{name}').skill_files(name)):
                finding('error', linked, 'Installed skill copy differs from source (a copy edited by hand, or made before a layer changed); '
                                         f'to replace it with the current one delete this directory and run `skillsync link {_layers._quote_arg(str(root))}` '
                                         '(changes made by hand in it are lost)')
    untranslated = translations.untranslated_skills(layerset, skills)   # Q8 A: the skills outside the translated set stay in Polish
    if untranslated:
        finding('info', 'skills', f"skills without a translation to '{translations.skill_language(layerset)}' stay in Polish: {', '.join(untranslated)}")
    from .catalog import catalog_findings
    for reason in catalog_findings(root, manifest, library, skills):
        finding('warning', '.github/.skillsync.yaml', reason)
    try:   # a remark only (`info`, never an error): a plan of act I whose run has no saved spec review
        from .status import review_gap_paths
        for plan_path in review_gap_paths(root):
            finding('info', plan_path, 'Spec without a saved review round (no spec-review report, ended spec round or record in its run): '
                                       'save the round with `skillsync review-round start|freeze --kind spec`')
    except Exception:   # noqa: BLE001 - an optional remark must never break `doctor`
        pass
    if agentflow:
        roles = manifest.get('agents', list(codex_defaults.get('agents', {})))
        strings(roles, 'agents')
        from .common import RENAMED_ROLE_ALIASES
        roles = list(dict.fromkeys(RENAMED_ROLE_ALIASES.get(role, role) for role in roles))  # link instaluje nową nazwę
        for role in roles:
            if Path(role).is_absolute() or '..' in Path(role).parts or '\\' in role:
                raise ValueError(f'Path escapes project: agents/{role}.md')
        domain_dirs = [directory for directory, _ in knowledge_locations(root, manifest, library, 'domain')]
        lesson_dirs = [directory for directory, _ in knowledge_locations(root, manifest, library, 'lessons')]
        listed = knowledge_is_listed(root, manifest, library, 'domain')
        for directory, text, hint in [(d, 'domain knowledge', 'create it when the first verified domain record is written') for d in domain_dirs] + \
                [(d, 'lessons', 'run `skillsync knowledge init` before the first lesson is written') for d in lesson_dirs]:
            if (directory / 'index.yaml').is_file():
                continue
            if listed or len(lesson_dirs) > 1:
                state = ('the directory exists' if directory.is_dir()
                         else 'the directory does not exist (is the repository that owns it checked out?)')
                finding('warning', str(directory / 'index.yaml'), f'Missing {text} index: {posix(directory)}; {state}; {hint}')
            else:
                finding('warning', str(directory / 'index.yaml'), f'Missing {text} index; {hint}')
        known = {directory.resolve() for directory in domain_dirs}
        for stray in sorted(Path(root).glob('*/docs/domain/index.yaml')) + sorted(Path(root).glob('*/*/docs/domain/index.yaml')):
            if 'node_modules' not in stray.parts and stray.parent.resolve() not in known:
                finding('warning', str(stray), 'Scattered domain knowledge; keep one shared location: ' + ', '.join(posix(d) for d in domain_dirs))
        if claude_manifest.enabled(manifest):
            role_frontmatters = []
            for role in roles:
                role_path = Path(root) / '.claude/agents' / f'{role}.md'
                source = layerset.resolve(f'agents/{role}.md')
                if source is not None:
                    role_frontmatters.append((role, skill_frontmatter.read_role_frontmatter(source[1])))
                if not role_path.is_file():
                    finding('error', role_path, 'Missing Claude role')
                elif role_path.is_symlink() and (source is None or role_path.resolve() != source[1].resolve()):
                    finding('error', role_path, 'Foreign Claude role symlink')
            skills_language = translations.skill_language(layerset)
            if skills_language == translations.DEFAULT_SKILL_LANGUAGE:   # the manifest key `en` makes the files "to git" English on any machine (K9d)
                key = manifest.get('language')
                file_set = _layers.file_layerset(layerset, key if key in ('pl', 'en') else None)[0]
                skills_language = translations.skill_language(file_set)
            if skills_language != translations.DEFAULT_SKILL_LANGUAGE:   # K18: a tracked role `link` did not create stays as its author wrote it
                from . import rolestate
                for rel in rolestate.foreign_tracked_roles(root, roles):
                    finding('warning', rel, role_language_message(rel, skills_language, manifest.get('language')))
            for remark in skill_frontmatter.agent_field_findings(role_frontmatters):   # one `info` per project: needs no `claude` process, never changes the exit code
                finding('info', '.claude/agents', remark)
            if not (Path(root) / 'CLAUDE.md').is_file():
                finding('error', 'CLAUDE.md', 'Missing enabled Claude instructions')
        if enabled('codex', agentflow):
            for role in roles:
                settings = {**codex_defaults.get('agents', {}).get(role, {}), **codex_local.get('agent_overrides', {}).get(role, {})}
                if not settings:
                    continue
                role_name = settings.get('name', '')
                if not isinstance(role_name, str) or not re.fullmatch(r'[a-z][a-z0-9_]*', role_name) or Path(role).name != role:
                    raise ValueError(f'Invalid Codex role name: {role} -> {role_name}')
                role_path = contained(root, Path('.codex/agents') / (role_name + '.toml'))
                if not role_path.is_file():
                    finding('error', role_path, 'Missing enabled Codex role')
            required = ['AGENTS.md'] if claude_imports_agents(root) else ['AGENTS.md', '.codex/skillsync-instructions.md']
            for instruction in required:
                if not (Path(root) / instruction).is_file():
                    finding('error', instruction, 'Missing enabled Codex entrypoint/instructions')
    if (Path(root) / 'AGENTS.md').is_symlink():
        finding('warning', 'AGENTS.md', 'Symlinked AGENTS.md: skillsync does not write its instructions block there')
    from .guardhook import doctor_findings as guard_findings
    for level, path, reason in guard_findings(root, manifest, skills):
        finding(level, path, reason)
    from .hooksync import doctor_findings as hook_findings, statusline_findings
    for level, path, reason in hook_findings(root, manifest, skills, layerset) + statusline_findings(root, manifest, layerset):
        finding(level, path, reason)
    if claude_manifest.output_styles(manifest):   # K6: an optional style is available (never a warning; nothing at all without the key)
        finding('info', '.claude/output-styles/karta.md', 'output style available: karta (select it with /output-style karta; optional)')
    from .testing import test_gate   # 180-A: unmasked test results in the run files, a reporter hint
    for path, reason in test_gate.doctor_findings(root):
        finding('warning', path, reason)
    tracked = tracked_generated_files(root)
    if tracked:
        finding('warning', '.gitignore', untrack_message(root, tracked))
    if generated_claude_import(root) and not agents_block_body(root):
        finding('error', 'AGENTS.md', 'CLAUDE.md imports @AGENTS.md, but AGENTS.md has no skillsync instructions block')
    for name in skills:
        found = layerset.resolve(f'skills/{name}/SKILL.md')
        if not found:
            continue
        path = found[1]
        content = path.read_text(encoding='utf-8')
        skill_dirs = [layer.root / 'skills' / name for layer in layerset.skill_providers(name)]
        for reference in re.findall(r'\]\(([^)#]+)(?:#[^)]*)?\)', content):
            if '://' in reference or reference.startswith('#') or ' ' in reference:
                continue
            if not any((directory / reference).exists() for directory in skill_dirs) and not other_skill_reference_resolves(layerset, skills, reference):
                finding('warning', path, f'Unresolved skill reference: {reference}')
        if name in (WORKFLOW_SKILL, LEGACY_WORKFLOW_SKILL, 'dispatch'):
            for engine in ['claude', 'codex']:
                setting = manifest.get(engine, True)
                engine_enabled = setting is not False and (not isinstance(setting, dict) or setting.get('enabled', True))
                adapter = f'skills/{name}/references/{engine}.md'
                if engine_enabled and not layerset.resolve(adapter):
                    finding('error', adapter, f'Missing enabled {name} adapter')
    knowledge_directories = [(place, directory) for place in ('domain', 'lessons')
                             for directory, _ in knowledge_locations(root, manifest, library, place)]
    glob_records = [(place, record, base) for place, source in (('domain', 'domain'), ('lessons', 'lesson'))
                    for record, base in knowledge_records(root, library, source, manifest, layers=False)]
    key_problems = knowledge_index_key_problems(root, library, manifest)
    for problem in key_problems:
        finding('error', problem['index'], knowledge_index_key_error(problem))
    knowledge_findings, knowledge_report = knowledge_checks.check_knowledge(
        root, knowledge_directories, [(place, record) for place, record, _ in glob_records], *knowledge_budget.read_budgets(config),
        glob_records=glob_records, coordinates=knowledge_coordinates,
        listed={place for place in ('domain', 'lessons') if knowledge_is_listed(root, manifest, library, place)},
        wrong_key=[problem['directory'] for problem in key_problems])
    for level, path, reason in knowledge_findings:
        finding(level, path, reason)
    for kind, records in [('Lesson', lesson_indexes(root, library, manifest)), ('Domain record', domain_indexes(root, library, manifest))]:
        for record in records:
            path = Path(record['path'])
            if kind == 'Domain record' and 'load' in record and record['load'] != 'bootstrap':
                finding('error', record['index'], f'Domain record load must be bootstrap or omitted: {path.name}')
            try:
                content = path.read_text(encoding='utf-8')
            except UnicodeDecodeError as error:   # a record saved in a code page: name the file, check the others
                finding('warning', path, f'{kind} is not valid UTF-8 (byte {error.start}); save the file as UTF-8')
                continue
            except OSError as error:   # no access: the error names the file, the other records are still checked
                finding('error', path, f'{kind} cannot be read ({oserrors.describe(error)})')
                continue
            if not content.startswith('---\n'):
                finding('error', path, f'{kind} requires YAML frontmatter')
                continue
            try:
                metadata = load_yaml(content.split('---', 2)[1])
                if not isinstance(metadata, dict):
                    finding('error', path, f'{kind} frontmatter must be a mapping')
                else:
                    strings(metadata.get('tags', []), f'{kind.lower()}.tags')
            except (yaml.YAMLError, IndexError, ValueError) as error:
                finding('error', path, str(error))
    for path in (Path(root) / '.codex/agents').glob('*.toml'):
        try:
            with path.open('rb') as handle:
                tomllib.load(handle)
        except (ValueError, OSError) as error:
            finding('error', path, str(error))
    context = config.get('context', {})
    budgets = dict(context.get('budgets', {}))
    if context.get('base_max_bytes'):
        budgets.setdefault('library:instructions/_base.md', context['base_max_bytes'])  # `library:` = core layer
    if context.get('max_bytes'):
        names = ['.github/copilot-instructions.md', 'CLAUDE.md', '.codex/skillsync-instructions.md']
        for name in names + (['AGENTS.md'] if claude_imports_agents(root) else []):
            budgets.setdefault(name, context['max_bytes'])
    if not isinstance(budgets, dict):
        raise ValueError('context.budgets must be a mapping of path to byte limit')
    sizes = []
    for name, maximum in budgets.items():
        path = source_path(root, library, name)
        if path.is_file():
            # AGENTS.md in `agents` mode: count the instruction body only (as CLAUDE.md did), not markers or the Codex note.
            agents_body = name == 'AGENTS.md' and claude_imports_agents(root)
            size = len(agents_block_body(root).encode('utf-8')) if agents_body else path.stat().st_size
            sizes.append({'path': posix(path), 'bytes': size, 'limit': int(maximum)})
            if size > int(maximum):
                finding('error', path, 'Instruction budget exceeded')
    for rule in config.get('routing', {}).get('rules', []):
        for name in rule.get('instructions', []):
            if uninstalled_skill(name, skills):
                continue  # route skips instructions of skills the project does not install
            path = source_path(root, library, name)
            if not path.is_file():
                finding('error', path, 'Missing routed instruction')
    for guide in config.get('guides', []):
        path = source_path(root, library, guide)
        if not path.is_file():
            finding('error', path, 'Missing guide')
    try:
        validation = plan_validation(root, manifest, library, profile='all')
        for warning in validation['warnings']:
            finding('warning', '.github/.skillsync.yaml', warning)
    except (ValueError, TypeError) as error:
        finding('error', '.github/.skillsync.yaml', str(error))
    for section, names in [('instructions', [manifest.get('instructions', {}).get('template')])]:
        for name in names:
            if not name:
                continue
            try:
                source = layerset.resolve(f'{section}/{name}.md')
            except ValueError:  # LayerError: path escapes the layer
                source = None
            if source is None:
                finding('error', name, 'Missing instruction source')
    if config.get('skill_profiles', {}).get('selected'):
        from .maintenance import profiles
        catalog = profiles(root, manifest, library)
        sizes.append({'path': 'skill catalog (names/descriptions)', 'bytes': catalog['bytes'], 'limit': catalog['limit']})
        if catalog['status'] != 'PASS':
            finding('error', 'workflow.skill_profiles', 'Skill catalog budget exceeded')
    ignore_paths, ignore_skills, ignore_error = instruction_ignores(config)
    if ignore_error:
        finding('error', '.github/.skillsync.yaml', ignore_error)
    for message in instruction_drift(root, library, skills, ignore_paths, ignore_skills):
        finding('warning', 'instructions', message)
    for plan_path, reason in plan_closure_findings(root, agentflow):
        finding('warning', plan_path, reason)
    for plan_path in plan_summary_findings(root):
        finding('warning', plan_path, SUMMARY_MISSING)
    from . import plan_fresh   # step ids the parser cannot read (CORE-1160-STEPID): its own loop, never through `plan_closure_findings`
    for plan_path, reason in plan_fresh.step_id_findings(root):
        finding('warning', plan_path, reason)
    for plan_path, reason in plan_format_findings(root):   # CORE-2400-PLANNEW: the same function as the gate of "GO implement"; a warning, never an error
        finding('warning', plan_path, reason)
    # the owner identity (CORE-NOPASS K7): only where its store exists beside the machine config; `identity` is a heavy import
    if os.path.lexists(os.path.join(os.path.dirname(os.path.abspath(machine_path)), 'identity')):
        from .dashboard import identity   # lazy: the one `compat` edge of the package map, quality -> identity (CORE-2110-M3 Q6)
        for level, path, reason in identity.identity_findings(language):
            finding(level, path, reason)
    from .dashboard_listen import team_requested   # the team identity (CORE-NOPASS B4): notes only for a project that asks for it in its manifest
    if team_requested(manifest):
        from .dashboard import identity   # the same lazy `compat` edge as above
        for level, path, reason in identity.team_findings(language, manifest, layerset, machine_path):
            finding(level, path, reason)
    return {'status': 'FAIL' if any(f['level'] == 'error' for f in findings) else 'PASS', 'findings': findings, 'budgets': sizes, 'knowledge': knowledge_report}


def detected_areas(root, config, files):
    defaults = {'api': ['**/api/**', '**/*schema*'], 'data': ['**/migrations/**'], 'security': ['**/*auth*', '**/*permission*'], 'ui': ['**/*.tsx', '**/*.vue']}
    patterns = config.get('readiness', {}).get('risk_paths', defaults)
    areas = [area for area, paths in patterns.items() if any(matches(f, paths) for f in files)]
    if any(matches(f, config.get('readiness', {}).get('contract_paths', [])) for f in files) and 'contracts' not in areas:
        areas.append('contracts')
    if any(matches(f, config.get('review', {}).get('ui_paths', [])) for f in files) and 'ui' not in areas:
        areas.append('ui')
    return areas


def plan_format_findings(root, lang='en'):
    """`[(path, reason)]` of the `draft` plans of `docs/plans` that break a format rule F1-F6 (`status.plan_gate_violations`, `only_draft`): one entry per
    violation, in `lang` (`doctor` is a JSON result: English, K19). Read only; a file that is too big, not UTF-8 or not a plain file is skipped."""
    directory = Path(root) / 'docs' / 'plans'
    if (Path(root) / 'docs').is_symlink() or directory.is_symlink() or not directory.is_dir():
        return []
    found = []
    for path in sorted(directory.glob('*.md')):
        if path.is_symlink() or not path.is_file() or path.name.lower() == 'readme.md':
            continue
        try:
            if path.stat().st_size > MAX_PLAN_BYTES:
                continue
            text = path.read_text(encoding='utf-8')
        except (OSError, UnicodeDecodeError):
            continue
        for item in plan_gate_violations(text, lang, only_draft=True):
            found.append((f'docs/plans/{path.name}', f'Plan format {item["rule"]}' + (f' (line {item["line"]})' if item['line'] else '') + f': {item["message"]}'))
    return found


def _read_spec(root, plan_text):
    """Read the spec bound by the `Spec:` line of the plan header. Returns (relative posix path or None, text, reasons)."""
    lines = SPEC_LINE.findall(plan_header(plan_text))
    if not lines:
        return None, '', []
    if len(lines) > 1:
        return None, '', ['Spec rejected: more than one Spec: line in plan']
    match = SPEC_FULL.match('Spec:' + lines[0])
    name = match.group(1) if match else ''
    if not name:
        return None, '', ['Spec rejected: Spec: line must be a single docs/specs/<file>.md path']
    if not is_spec_path(name):
        return None, '', [f'Spec rejected: expected docs/specs/<file>.md (not README.md), got {name}']
    root = Path(root)
    path = root / name
    try:
        for part in (root / 'docs', root / 'docs' / 'specs', path):
            if part.is_symlink():
                return None, '', [f'Spec rejected: symlink in path: {part.relative_to(root).as_posix()}']
        if not path.is_file():
            return None, '', [f'Spec rejected: not found: {name}']
        if path.stat().st_size > MAX_PLAN_BYTES:
            return None, '', [f'Spec rejected: over {MAX_PLAN_BYTES // 1024} KiB: {name}']
        return name, path.read_text(encoding='utf-8'), []
    except (OSError, UnicodeDecodeError) as exc:
        return None, '', [f'Spec rejected: cannot read {name}: {type(exc).__name__}']


def _section_state(text, section):
    """Classify a section in one text as 'missing', 'empty' or 'ok'."""
    pair = next((p for p in protocol_tokens.READINESS_PAIRS.values() if section.lower() in (p[0].lower(), p[1].lower())), None)
    needle = protocol_tokens.alternation(*pair) if pair else re.escape(section)
    header = re.search(r'(?im)^#{1,6}\s+[^\n]*' + needle + r'[^\n]*(?:\n|$)', text)
    if not header:
        return 'missing'
    body = re.split(r'(?m)^#{1,6}\s', text[header.end():], maxsplit=1)[0].strip()
    return 'empty' if not body or re.fullmatch(r'(?i)(TODO|TBD|none|n/a|[-—])\.?', body) else 'ok'


def _plan_path(root, plan):
    """The plan file inside the project; a plan of another tree (a worktree has its own project root) gets a message that names the cause."""
    try:
        return contained(root, plan)
    except ValueError:
        raise ValueError(f'The plan lies outside the project: {plan}; run the command from the directory of the tree that holds the plan') from None


def readiness(root, manifest, library, files, plan=None, risk=None):
    files = normalize_files(root, files)
    workflow = workflow_config(root, manifest, library)
    config = workflow.get('readiness', {})
    areas = detected_areas(root, workflow, files)
    risk = risk or ('high' if any(a in areas for a in ['security', 'data', 'contracts', 'api']) else 'medium' if areas else 'low')
    if risk not in ('low', 'medium', 'high'):
        raise ValueError('risk must be low, medium or high')
    issues, sections, spec, gate = [], [], None, None
    ui_phases, phase_info, gate_ui_waiting = [], {'phases': [], 'stray_ui': 0}, False
    if not files:
        issues.append('No changed files supplied or detected')
    required = list(config.get('required_sections', ['contracts', 'risks', 'evidence']))
    risk_sections = config.get('risk_sections', {})
    if risk == 'high' or areas:
        if isinstance(risk_sections, list):
            required.extend(risk_sections)
        else:
            for area in areas + [risk]:
                required.extend(risk_sections.get(area, []))
    if plan:
        path = _plan_path(root, plan)
        text = path.read_text(encoding='utf-8')
        spec, spec_text, reasons = _read_spec(root, text)
        issues.extend(reasons)
        if path.suffix == '.md' and path.name.lower() != 'readme.md' and path.parent == (Path(root).resolve() / 'docs' / 'plans'):   # CORE-2400-PLANNEW: the format gate of "GO implement"
            for item in plan_gate_violations(text, 'en'):   # a JSON result: English (K19)
                issues.append(f'Plan format {item["rule"]}' + (f' (line {item["line"]})' if item['line'] else '') + f': {item["message"]}')
        label = 'plan or spec' if spec else 'plan'
        for section in dict.fromkeys(required):
            states = [_section_state(text, section)] + ([_section_state(spec_text, section)] if spec else [])
            if 'ok' in states:
                sections.append(section)
            elif 'empty' in states:
                issues.append(f'Empty {label} section: {section}')
            else:
                issues.append(f'Missing {label} section: {section}')
        if re.search(r'(?i)\b(?:TODO|TBD)\b', text):
            issues.append('Unresolved TODO/TBD in plan')
        if spec and re.search(r'(?i)\b(?:TODO|TBD)\b', spec_text):
            issues.append('Unresolved TODO/TBD in spec')
        from . import prototype as prototype_module  # lazy: the gate lives with the prototype commands
        from .plan_phases import parse_plan_phases
        phase_info = parse_plan_phases(text)
        ui_phases = phase_info['ui_phases']
        if prototype_module.plan_has_gate_lines(text) or ui_phases:
            try:
                gate = prototype_module.prototype_gate(root, manifest, plan=plan)
            except (prototype_module.PrototypeError, ValueError, OSError) as error:
                gate = {'status': 'BLOCKED', 'error': 'gate_failed', 'reason': str(error)}
            if gate['status'] == 'FAIL' and ui_phases:
                gate_ui_waiting = True
            elif gate['status'] == 'FAIL':
                issues.extend(f'Prototype gate FAIL: {item["slug"]} {item["screen"] or "—"} ({item["reason"]})'
                              for item in gate['missing'])
            elif gate['status'] == 'BLOCKED':
                issues.append(f'Prototype gate BLOCKED: {gate.get("reason") or gate.get("error")}')
    elif risk != 'low' or areas:
        issues.append('Risky change requires a plan with contract, risk and evidence sections')
    evidence = [{'file': f, 'exists': (Path(root) / f).is_file()} for f in files]
    report = {'status': 'BLOCKED' if issues else 'PASS', 'risk': risk, 'risks': areas, 'areas': areas, 'issues': issues,
              'files': evidence, 'sections': sections, 'spec': spec, 'note': 'Structural readiness only; contract correctness requires human/agent review'}
    if gate is not None:
        report['prototypeGate'] = gate
    if ui_phases:
        report['uiPhases'] = ui_phases
        report['nonUiPhases'] = [item for item in phase_info['phases'] if item not in ui_phases]
        if gate_ui_waiting:
            report['uiPhasesWaiting'] = list(ui_phases)
    if plan:
        gate_warnings = []
        if phase_info['stray_ui']:
            gate_warnings.append(f'[UI] in a table row outside the table of plan steps ({phase_info["stray_ui"]}): '
                                 'the phase is not recognised as [UI]')
        if ui_phases and gate is not None and gate.get('bypassed'):
            gate_warnings.append('gate skipped by the owner')
        if plan_summary_missing(text):
            gate_warnings.append(SUMMARY_MISSING)
        status_warning = unknown_status_warning(text)
        if status_warning:
            gate_warnings.append(status_warning)
        from . import plan_text   # lazy, like prototype above
        step_gaps = plan_text.plan_step_gaps(text)
        if step_gaps:
            shown = '; '.join(item['fragment'] for item in step_gaps[:3]) + (f'; and {len(step_gaps) - 3} more' if len(step_gaps) > 3 else '')
            gate_warnings.append(f'{len(step_gaps)} step line(s) have no recognised step id: {shown}; {" / ".join(list(dict.fromkeys(item["hint"] for item in step_gaps))[:2])}')
        if gate_warnings:
            report['warnings'] = gate_warnings
    return report


def readiness_markdown(report, plan=None, plan_sha=None, now=None, language='pl'):
    """Short Markdown form of a readiness report; the first line is `Readiness: PASS|BLOCKED`. The labels come from the catalog
    (`readiness.*`) in `language`; the tokens `Readiness:`, `Data:` and `Plan-sha:` (read by the status page) are the same in every language."""
    from . import i18n
    def label(key):
        return i18n.t(language, f'readiness.{key}')
    def heading(key):
        return f'## {label(key)}'
    def lines(items):
        return [f'- {item}' for item in items] or [f'- {label("none")}']
    now = now or time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
    out = [f'Readiness: {report["status"]}', f'Data: {now}']
    if plan_sha:
        out.append(f'Plan-sha: {plan_sha}')
    if report.get('reason'):
        out += ['', heading('reason'), '', ' '.join(str(report['reason']).split())[:500]]
    out += ['', heading('risk'), '', str(report.get('risk', label('unknown'))), '', heading('areas'), '', *lines(report.get('areas') or [])]
    if plan:
        out += ['', heading('plan'), '', str(plan)]
    out += ['', heading('issues'), '', *lines(report.get('issues') or []), '', heading('sections'), '', *lines(report.get('sections') or []),
            '', heading('files'), '',
            *lines(f'{item["file"]} ({label("fileExists") if item["exists"] else label("fileMissing")})' for item in report.get('files', [])),
            '', heading('note'), '', str(report.get('note', ''))]
    return redact('\n'.join(out) + '\n')


def _author_language(root):
    """The language of the machine of the author for the local file `readiness.md`: the machine config key, else the manifest of the
    project, else `pl` (`i18n.effective_language`). A manifest that cannot be read (the BLOCKED report of a broken project) counts as none."""
    from . import i18n
    try:
        manifest = read_project(root)[1]
    except (OSError, ValueError, TypeError, yaml.YAMLError):
        manifest = None
    return i18n.effective_language(manifest)[0]


def _plan_sha(root, plan):
    """Git blob sha of the plan file when it exists inside the project, otherwise None."""
    if not plan:
        return None
    try:
        path = _plan_path(root, plan)
        return git_blob_sha(path.read_bytes()) if path.is_file() else None
    except (OSError, ValueError):
        return None


def write_readiness_report(root, run_id, report, plan=None):
    """Write `.skillsync/runs/<run-id>/readiness.md` atomically; returns its project-relative path. Refuses symlinked
    `.skillsync`, `runs` or run directory and an id outside the run-id pattern."""
    if not isinstance(run_id, str) or not _RUN_ID.fullmatch(run_id):
        raise ValueError(f'Invalid run id: {run_id!r}')
    root = Path(root).resolve()
    base = root / '.skillsync'
    directory = base / 'runs' / run_id
    for part in (base, base / 'runs', directory):
        if part.is_symlink():
            raise ValueError(f'Symlink in run path: {part.relative_to(root).as_posix()}')
    ensure_dir(directory)
    for part in (base, base / 'runs', directory):
        if part.is_symlink() or not part.is_dir():
            raise ValueError(f'Run path is not a plain directory: {part.relative_to(root).as_posix()}')
    target = directory / 'readiness.md'
    if target.is_symlink():
        raise ValueError('readiness.md is a symlink')
    fd, tmp = tempfile.mkstemp(prefix='.readiness.', suffix='.tmp', dir=directory)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            handle.write(readiness_markdown(report, plan, _plan_sha(root, plan), language=_author_language(root)))
            handle.flush()
            os.fsync(handle.fileno())
        from .locks import retry_transient   # Windows: the status page may have the report open for an instant
        retry_transient(lambda: os.replace(tmp, target))
    finally:
        Path(tmp).unlink(missing_ok=True)
    return target.relative_to(root).as_posix()


# Profil `docs` roli `reviewer`: zmiana dotyka dokumentacji, skilli (pliki .md biblioteki), CHANGELOG albo notatek wydania.
# Nadpisanie: `workflow.review.docs_paths` i `workflow.review.docs_checklist` w manifeście.
DOCS_PATHS = ['docs/**', 'library/skills/**/*.md', 'CHANGELOG*', '**/CHANGELOG*', '**/release-notes*', '**/RELEASE-NOTES*',
              '**/RELEASE_NOTES*']
DOCS_CHECKLIST = [
    'Every promise in docs, CHANGELOG and notes has evidence (test, CI, screenshot) or is marked as unconfirmed.',
    'Instructions agree with the tools that check them (check_*, validators, doctor): check the described command on an example from a log or point to its test.',
    'Skills and documents do not contradict each other (e.g. ceremony and retro signals, paths, names of commands and flags).',
    'Current state only: no “formerly X”, old aliases or descriptions of the state before the change (history goes to CHANGELOG).',
    'No names of people, clients or events in the public core; the PR description and release notes pass skillsync leakcheck --text.',
]


# Profil `prototyp`: zmiana dotyka wyłącznie prototypu (`prototype.root` z manifestu, domyślnie `docs/prototypes`) albo profil jest wskazany
# jawnie (`--profile prototyp`). Lista rdzeniowa leży w `workflow/defaults.yaml` (`review.prototype`, warstwy DOPISUJĄ pozycje);
# kod nie ma jej kopii (brak klucza w bibliotece = brak pozycji prototypu). Nadpisanie ścieżek: `workflow.review.prototype_paths`.
PROTOTYPE_PATHS = ['docs/prototypes/**']
REVIEW_PROFILES = ('kod', 'docs', 'prototyp')
# Aliasy angielskie wartości `--profile` -> wartość kanoniczna (raport i logika używają polskiej).
REVIEW_PROFILE_ALIASES = {protocol_tokens.names('review_code')[1]: 'kod', protocol_tokens.names('review_prototype')[1]: 'prototyp'}
REVIEW_PROFILE_CHOICES = REVIEW_PROFILES + tuple(REVIEW_PROFILE_ALIASES)


def prototype_profile(manifest, config, files):
    """`prototype_files`: the changed files that live under the prototype root(s) (never empty when the change is a prototype one)."""
    paths = list(config.get('prototype_paths', PROTOTYPE_PATHS))
    prototype = manifest.get('prototype') if isinstance(manifest, dict) else None
    root = prototype.get('root') if isinstance(prototype, dict) else None
    if isinstance(root, str) and root.strip().strip('/') and '..' not in root and not root.startswith('/'):
        paths.append(root.strip().strip('/') + '/**')
    return [f for f in files if matches(f, paths)]


DOCS_CODE_SUFFIXES = ('.py', '.ts', '.js', '.mjs', '.cjs', '.ps1', '.sh', '.css', '.html',
                      '.sql', '.go', '.rs', '.java', '.cs', '.rb', '.php', '.tsx', '.jsx', '.vue')   # kod pod docs/ nie jest dokumentacją


def docs_profile(config, files):
    """`(profile, docs_files)`: `docs` gdy zmiana (niepusta) dotyka wyłącznie dokumentacji, inaczej `kod`."""
    paths = config.get('docs_paths', DOCS_PATHS)
    docs_files = [f for f in files if matches(f, paths) and not str(f).casefold().endswith(DOCS_CODE_SUFFIXES)]
    return ('docs' if files and len(docs_files) == len(files) else 'kod'), docs_files


def review(root, manifest, library, files, risk=None, profile=None):
    files = normalize_files(root, files)
    workflow = workflow_config(root, manifest, library)
    config = workflow.get('review', {})
    result = readiness(root, manifest, library, files, risk=risk)
    areas, risk = result['areas'], result['risk']
    checklist = list(config.get('core', ['Correctness and acceptance criteria', 'Regression evidence', 'Compatibility and error handling']))
    additions = config.get('risks', {})
    checklist.extend(additions.get(risk, []))
    for area in areas:
        checklist.extend(additions.get(area, []))
    checklist.extend(config.get('project', []))
    profile = REVIEW_PROFILE_ALIASES.get(profile, profile) if profile is not None else None
    if profile is not None and profile not in REVIEW_PROFILES:
        raise ValueError(f'Unknown review profile: {profile!r} (expected one of {", ".join(REVIEW_PROFILE_CHOICES)})')
    detected, docs_files = docs_profile(config, files)
    prototype_files = prototype_profile(manifest, config, files)
    if profile is None:
        profile = 'prototyp' if files and len(prototype_files) == len(files) else detected
    if profile == 'prototyp' or (profile != 'docs' and prototype_files):
        checklist.extend(config.get('prototype', []))
    if docs_files:
        checklist.extend(config.get('docs_checklist', DOCS_CHECKLIST))
    ui_evidence = config.get('ui_evidence', ['Critical UI path executed in browser', 'Error states verified', 'Keyboard accessibility verified']) if 'ui' in areas else []
    checklist.extend(ui_evidence)
    return {'status': 'NOT_RUN', 'risk': risk, 'risks': areas, 'areas': areas, 'profile': profile, 'docsFiles': docs_files, 'prototypeFiles': prototype_files,
            'checklist': checklist, 'ui_evidence': ui_evidence,
            'note': 'Review checklist only; independent review and UI evidence still required'}


def _cmd(args):
    try:
        root, manifest, library = load_layer_project(args.path, args.layers)
        files = getattr(args, 'files', None)
        if files is None and args.command in ('readiness', 'review'):
            files = changed_files(root, getattr(args, 'base', None))
        if files is not None:
            files = normalize_files(root, files)
        if args.command == 'validate':
            report = plan_validation(root, manifest, library, args.profile, files, args.check)
            if args.run and report['status'] != 'BLOCKED':
                report = run_validation(root, report['checks'])
        elif args.command == 'route':
            report = route(root, manifest, library, files or [], args.topics or [], args.tools_all, args.tools_history)
        elif args.command == 'doctor':
            report = doctor(root, manifest, library)
        elif args.command == 'readiness':
            run_id = getattr(args, 'run_id', None)
            if run_id is not None and not _RUN_ID.fullmatch(run_id):
                raise ValueError(f'Invalid run id: {run_id!r}')
            report = readiness(root, manifest, library, files, args.plan, args.risk)
            if run_id is not None:
                report['reportFile'] = write_readiness_report(root, run_id, report, args.plan)
        else:
            report = review(root, manifest, library, files, args.risk, getattr(args, 'profile', None))
    except (OSError, ValueError, TypeError, KeyError, yaml.YAMLError, subprocess.SubprocessError) as error:
        report = {'status': 'BLOCKED', 'reason': _redact(str(error))}
        run_id = getattr(args, 'run_id', None) if args.command == 'readiness' else None
        if run_id is not None and _RUN_ID.fullmatch(run_id):
            try:  # an error after a valid id must not leave a stale PASS file behind
                report['reportFile'] = write_readiness_report(args.path, run_id, report, getattr(args, 'plan', None))
            except (OSError, ValueError):
                pass
    return emit(report, args.json)


COMMAND_DESCRIPTIONS = {
    'route': 'Select the instructions, lessons and domain records that fit the given topics and files. '
             'Read-only: it prints a JSON report (status NOT_RUN) and writes nothing.',
    'doctor': 'Check the workflow configuration of the project: manifest, skill catalog budget, instruction drift, '
              'plan closure. Read-only: it prints a JSON report; status FAIL (exit 1) when any finding is an error.',
    'readiness': 'Assess whether the changed files are ready for implementation or review: risk areas, required '
                 'evidence and open issues. Read-only except --run-id, which writes .skillsync/runs/<run-id>/readiness.md. '
                 'Status PASS or BLOCKED.',
    'validate': 'Plan the validation checks of a profile (build, tests, lint) from the manifest. Without --run it '
                'only prints the plan (status NOT_RUN); with --run it executes the selected checks and reports '
                'PASS, FAIL or BLOCKED.',
    'review': 'Build the review checklist for the changed files: risk, profile and the evidence an independent '
              'reviewer must see. Read-only: it prints a JSON report (status NOT_RUN) and writes nothing.',
}


def register(subparsers):
    for name in ['route', 'doctor', 'readiness', 'validate', 'review']:
        parser = subparsers.add_parser(name, help=f'Workflow {name}', description=COMMAND_DESCRIPTIONS[name])
        add_project_arguments(parser)
        if name != 'doctor':
            if name == 'route':
                files_help = 'Changed or relevant project paths to route for (default: none)'
            elif name == 'validate':
                files_help = 'Changed project paths; a check that declares paths runs only when one of them matches (default: no path filtering)'
            else:
                files_help = 'Changed project paths to assess (default: the local changes of git, or those since --base)'
            parser.add_argument('--files', nargs='*', help=files_help)
        if name == 'route':
            parser.add_argument('--topics', '--topic', nargs='*',
                                help='Topics to route for, e.g. testing or release (default: none, routing by files only)')
            parser.add_argument('--tools-all', action='store_true', help='offer every tool of the index that is not superseded or removed, not only those that fit the topics or files')
            parser.add_argument('--tools-history', action='store_true', help='also list the tools that are superseded, removed or hidden by a higher layer (`tools_hidden`)')
        if name in ('readiness', 'review'):
            parser.add_argument('--base', help='Git revision to compare with when --files is not given (default: the local changes)')
            parser.add_argument('--risk', choices=['low', 'medium', 'high'],
                                help='Risk level to assume instead of the detected one (default: detected from the files)')
        if name == 'review':
            parser.add_argument('--profile', choices=list(REVIEW_PROFILE_CHOICES),
                                help='review profile (default: prototyp for a change inside the prototype root only, docs for documentation only, else kod)')
        if name == 'readiness':
            parser.add_argument('--plan', help='Plan file to check, relative to the project (default: none, no plan check)')
            parser.add_argument('--run-id', help='write .skillsync/runs/<run-id>/readiness.md (first line Readiness: PASS|BLOCKED)')
        if name == 'validate':
            parser.add_argument('--profile', default='quick', help='Validation profile of the checks to plan, e.g. quick or final; ignored with --check (default: quick)')
            parser.add_argument('--check', action='append', help='Run only the check with this id; repeatable (default: all checks of the profile)')
            parser.add_argument('--run', action='store_true', help='Execute the selected checks instead of only printing the plan')
        parser.set_defaults(func=_cmd)
