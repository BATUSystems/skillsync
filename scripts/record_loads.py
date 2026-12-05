#!/usr/bin/env python3
"""Record which `skillsync_workflow` modules every test module really loads, and merge the recordings into the map for `merge_modules.py`.

    python scripts/record_loads.py run --repo . --out /path/to/rec [--shard 1/2] [--timeout 900] [test modules...]
    python scripts/record_loads.py merge --repo . --output tests/runtime-map.json /path/to/rec-linux /path/to/rec-windows

`run` builds a venv under `--out` (`system_site_packages`; dependencies such as `yaml` come from the interpreter that runs this script) with a
`.pth` hook: a `sys.meta_path` finder that writes down every import of `skillsync_workflow.*`, one file per process under
`<out>/trace/<test module>/` (processes sharing a file tear its lines). The venv's script directory is put first on PATH, so a subprocess that
starts `python` by name is recorded too. Each module runs as `python -m unittest tests.<name>` (cwd = checkout, PYTHONPATH = checkout/tests,
the rest of the environment is inherited), output in `<out>/logs/<name>.log`, a result per module in `<out>/results.jsonl`, commit and system in
`<out>/run.json`. A second run into the same directory skips the modules that have a result (resume) and is refused on another commit or system.
Default modules: every `tests/test_skillsync*.py`; `--shard i/n` takes every n-th one starting at the i-th. One run per `--out` at a time.

`merge` unions the loads of the recordings. A test module gets an entry only when every recorded system has a result for it and no input
ended it with a code other than 0 or a timeout; shards of one system are several inputs. Not seen by the recording: another interpreter
(a copy, a wheel, `-S`), a file loaded by path (`spec_from_file_location`, a script run directly).

The checkout must have no uncommitted Python file (the map describes a commit) and `--out` must lie outside it.
Exit codes: 0 = written (a failing test module does not change it), 2 = unusable input. Standard library only."""
import argparse
import ast
import datetime
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import sysconfig
import time
import venv
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import merge_modules  # noqa: E402

PACKAGE = 'skillsync_workflow'
TEST_PREFIX = 'test_skillsync'
DEPENDENCIES = ('yaml',)
FORMAT_VERSION = 1
DEFAULT_TIMEOUT = 900
LOADED_NAME = re.compile(PACKAGE + r'(\.[A-Za-z_][A-Za-z0-9_]*)+')
HOOK_NAME = '_skillsync_record_hook'
PROBE = '_probe'
# The hook runs in every Python process of the venv. It binds the os functions at start (a test may patch them), imports nothing new,
# reads the label once (a process left behind keeps the label of the module that started it) and never raises.
HOOK = '''\
import os
import sys

_TRACE = {trace!r}
_LABEL = {label!r}


def _install():
    opener, writer, closer, getpid, urandom, join = os.open, os.write, os.close, os.getpid, os.urandom, os.path.join
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, 'O_BINARY', 0)
    try:
        with open(_LABEL, encoding='utf-8') as handle:
            label = handle.read().strip()
    except (OSError, ValueError):
        return
    if not label:
        return
    folder = join(_TRACE, label)
    state = {{'pid': None, 'path': None}}

    class Recorder:
        def find_spec(self, name, path=None, target=None):
            try:
                if name == {package!r} or name.startswith({package!r} + '.'):
                    pid = getpid()
                    if state['pid'] != pid:  # a forked child writes its own file
                        state['pid'], state['path'] = pid, join(folder, str(pid) + '-' + urandom(6).hex() + '.txt')
                    handle = opener(state['path'], flags, 0o644)
                    try:
                        writer(handle, (name + chr(10)).encode('utf-8'))
                    finally:
                        closer(handle)
            except BaseException:
                pass
            return None

    sys.meta_path.insert(0, Recorder())


try:
    _install()
except BaseException:
    pass
'''


class Unusable(RuntimeError):
    pass


def lf_sha(path):
    """SHA-256 of the file with CRLF read as LF: the same on a checkout of every system."""
    return hashlib.sha256(Path(path).read_bytes().replace(b'\r\n', b'\n')).hexdigest()


def system_name():
    return {'win32': 'windows', 'cygwin': 'windows'}.get(sys.platform, 'linux' if sys.platform.startswith('linux') else sys.platform)


def checkout_commit(repo):
    """HEAD of a checkout whose Python files are all committed."""
    commit = merge_modules.git(repo, 'rev-parse', 'HEAD').strip()
    dirty = merge_modules.git(repo, 'status', '--porcelain', '--untracked-files=all', '--', ':(glob)**/*.py').strip()
    if dirty:
        raise Unusable('the checkout has uncommitted Python files: ' + ', '.join(line[3:] for line in dirty.splitlines()[:5]))
    return commit


def read_json(path):
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        raise Unusable(f'cannot read {path}: {error}')
    if not isinstance(value, dict):
        raise Unusable(f'{path} is not a JSON object')
    return value


def write_json(path, value):
    temporary = path.with_name(path.name + '.part')
    temporary.write_bytes((json.dumps(value, ensure_ascii=False, indent=1, sort_keys=True) + '\n').encode('utf-8'))
    os.replace(temporary, path)


def read_run(directory):
    run = read_json(directory / 'run.json')
    if not (isinstance(run.get('commit'), str) and isinstance(run.get('platform'), str) and isinstance(run.get('recordedAt'), str)
            and isinstance(run.get('modules'), list) and all(isinstance(name, str) for name in run['modules'])):
        raise Unusable(f'{directory / "run.json"} lacks commit, platform, recordedAt or modules')
    return run


def read_results(directory):
    """The result lines; a line torn by an interrupted run is dropped, so its module counts as not finished."""
    path = directory / 'results.jsonl'
    if not path.is_file():
        return []
    found = []
    for line in path.read_text(encoding='utf-8', errors='replace').split('\n'):
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict) and isinstance(item.get('module'), str):
            found.append(item)
    return found


def append_result(directory, item):
    path = directory / 'results.jsonl'
    data = path.read_bytes() if path.is_file() else b''
    start = b'' if not data or data.endswith(b'\n') else b'\n'  # do not glue to a torn line
    with path.open('ab') as handle:
        handle.write(start + (json.dumps(item, sort_keys=True) + '\n').encode('utf-8'))


def select_modules(repo, wanted, shard):
    existing = sorted(path.stem for path in (repo / 'tests').glob(TEST_PREFIX + '*.py'))
    if wanted:
        names = []
        for value in wanted:
            name = value.replace('\\', '/').rsplit('/', 1)[-1]
            name = name[:-3] if name.endswith('.py') else name.rsplit('.', 1)[-1]
            if name not in existing:
                raise Unusable(f'no test module {value} in tests/')
            names.append(name)
        names = sorted(set(names))
    else:
        names = existing
    if shard:
        match = re.fullmatch(r'([0-9]+)/([0-9]+)', shard)
        index, count = (int(match.group(1)), int(match.group(2))) if match else (0, 0)
        if not 1 <= index <= count:
            raise Unusable(f'--shard {shard}: expected i/n with 1 <= i <= n')
        names = names[index - 1::count]
    if not names:
        raise Unusable('no test modules to run')
    return names


def build_venv(out):
    """The venv with the hook; returns its interpreter and its script directory."""
    home = out / 'venv'
    try:
        venv.EnvBuilder(system_site_packages=True, clear=True, symlinks=os.name != 'nt', with_pip=False).create(home)
    except (OSError, subprocess.SubprocessError) as error:
        raise Unusable(f'cannot create the venv: {error}')
    scripts = home / ('Scripts' if os.name == 'nt' else 'bin')
    python = scripts / ('python.exe' if os.name == 'nt' else 'python')
    site = Path(probe(python, 'import sysconfig; print(sysconfig.get_paths()["purelib"])').strip())
    (site / (HOOK_NAME + '.py')).write_bytes(HOOK.format(trace=str(out / 'trace'), label=str(out / 'label'), package=PACKAGE).encode('utf-8'))
    lines = []
    if sys.prefix != sys.base_prefix:  # `system_site_packages` reaches the base installation, not the venv this script runs in
        lines = sorted({sysconfig.get_paths()[key] for key in ('purelib', 'platlib')})
    (site / (HOOK_NAME + '.pth')).write_bytes(('\n'.join(lines + ['import ' + HOOK_NAME]) + '\n').encode('utf-8'))
    return python, scripts


def probe(python, code, cwd=None):
    try:
        done = subprocess.run([str(python), '-c', code], cwd=cwd, env=dict(os.environ, PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1'),
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120)
    except (OSError, subprocess.SubprocessError) as error:
        raise Unusable(f'cannot start the venv interpreter: {error}')
    if done.returncode != 0:
        raise Unusable(f'the venv interpreter failed on `{code}`: {done.stderr.strip()[-300:]}')
    return done.stdout


def check_venv(python, repo, out):
    """The dependencies are importable and the hook really writes."""
    for name in DEPENDENCIES:
        try:
            probe(python, 'import ' + name)
        except Unusable as error:
            raise Unusable(f'`{name}` is not importable inside the venv; run this script with an interpreter that has it ({error})')
    folder = out / 'trace' / PROBE
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    (out / 'label').write_bytes(PROBE.encode('ascii'))
    probe(python, f'import {PACKAGE}', cwd=str(repo))
    recorded = any(folder.iterdir())
    shutil.rmtree(folder, ignore_errors=True)
    if not recorded:
        raise Unusable('the hook of the venv recorded nothing')


def kill_tree(process):
    if os.name == 'nt':
        subprocess.run(['taskkill', '/T', '/F', '/PID', str(process.pid)], capture_output=True)
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    process.kill()
    process.wait()


def run_module(python, repo, env, log, name, timeout):
    """`(return code or None, timed out)` of one test module."""
    with log.open('wb') as output:
        process = subprocess.Popen([str(python), '-m', 'unittest', 'tests.' + name], cwd=repo, env=env, stdin=subprocess.DEVNULL,
                                   stdout=output, stderr=subprocess.STDOUT, start_new_session=os.name != 'nt')
        try:
            return process.wait(timeout=timeout), False
        except subprocess.TimeoutExpired:
            kill_tree(process)
            return None, True
        except BaseException:  # an interrupted run leaves no processes behind
            kill_tree(process)
            raise


def run(args):
    repo, out = Path(args.repo).resolve(), Path(args.out).resolve()
    if out == repo or repo in out.parents:
        raise Unusable('--out must lie outside the checkout')
    commit = checkout_commit(repo)
    names = select_modules(repo, args.modules, args.shard)
    system = system_name()
    if (out / 'run.json').is_file():
        info = read_run(out)
        if info['commit'] != commit:
            raise Unusable(f'{out} holds a recording of commit {info["commit"][:10]}, the checkout is {commit[:10]}')
        if info['platform'] != system:
            raise Unusable(f'{out} holds a recording made on {info["platform"]}, this is {system}')
    elif out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise Unusable(f'{out} is not empty and holds no recording')
    else:
        info = {'commit': commit, 'platform': system, 'recordedAt': datetime.date.today().isoformat(), 'modules': []}
    info['modules'] = sorted(set(info['modules']) | {'tests.' + name for name in names})
    (out / 'logs').mkdir(parents=True, exist_ok=True)
    (out / 'trace').mkdir(exist_ok=True)
    write_json(out / 'run.json', info)
    done = {item['module'] for item in read_results(out)}
    pending = [name for name in names if 'tests.' + name not in done]
    print(f'record_loads: {len(pending)} modules to run, {len(names) - len(pending)} already finished', flush=True)
    if not pending:
        return 0
    status_before = merge_modules.git(repo, 'status', '--porcelain')
    python, scripts = build_venv(out)
    check_venv(python, repo, out)
    env = dict(os.environ, PYTHONPATH=str(repo / 'tests'), PYTHONDONTWRITEBYTECODE='1', PYTHONUTF8='1',
               PATH=str(scripts) + os.pathsep + os.environ.get('PATH', os.defpath))
    env.pop('PYTHONHOME', None)
    for position, name in enumerate(pending, 1):
        folder = out / 'trace' / name
        shutil.rmtree(folder, ignore_errors=True)  # what an interrupted attempt left
        folder.mkdir()
        (out / 'label').write_bytes(name.encode('utf-8'))
        started = time.monotonic()
        code, timed_out = run_module(python, repo, env, out / 'logs' / (name + '.log'), name, args.timeout)
        seconds = round(time.monotonic() - started, 1)
        append_result(out, {'module': 'tests.' + name, 'rc': code, 'timedOut': timed_out, 'seconds': seconds})
        print(f'[{position}/{len(pending)}] {name} {"TIMEOUT" if timed_out else f"rc={code}"} {seconds}s', flush=True)
    (out / 'label').write_bytes(b'')
    if merge_modules.git(repo, 'status', '--porcelain') != status_before:
        print('record_loads: WARNING: the tests changed the checkout, see `git status`', file=sys.stderr)
    return 0


def parse_trees(repo, modules):
    """`{dotted name: imported internal modules}` of every file that parses."""
    imports = {}
    for name, path in modules.items():
        try:
            tree = ast.parse((repo / path).read_text(encoding='utf-8-sig', errors='replace'), filename=path)
        except (SyntaxError, ValueError, OSError):
            continue
        imports[name] = merge_modules.imports_of(tree, name, modules, path.endswith('__init__.py'))[0]
    return imports


def is_product(path):
    return path.startswith(PACKAGE + '/')


def reached_helpers(start, imports, modules):
    """Files under tests/ (test modules themselves excluded) that `start` imports, directly or not."""
    seen, queue = {start}, [start]
    while queue:
        for target in imports.get(queue.pop(), ()):
            if target not in seen:
                seen.add(target)
                queue.append(target)
    paths = (modules[name] for name in seen if name != start)
    return sorted(path for path in paths if path.startswith('tests/') and not Path(path).name.startswith(TEST_PREFIX))


def build_map(repo, directories):
    commit = checkout_commit(repo)
    runs = []
    for directory in directories:
        info = read_run(directory)
        if not (directory / 'trace').is_dir():
            raise Unusable(f'{directory} has no trace/ directory')
        runs.append((directory, info, read_results(directory)))
    commits = sorted({info['commit'] for _, info, _ in runs})
    if len(commits) != 1:
        raise Unusable('the inputs were recorded on different commits: ' + ', '.join(value[:10] for value in commits))
    if commits[0] != commit:
        raise Unusable(f'the checkout is {commit[:10]}, the inputs were recorded on {commits[0][:10]}')
    systems = sorted({info['platform'] for _, info, _ in runs})

    passed, failed, loads = {}, set(), {}
    for directory, info, results in runs:
        finished = set()
        for item in results:
            module = item['module']
            finished.add(module)
            if item.get('rc') == 0 and not item.get('timedOut'):
                passed.setdefault(module, set()).add(info['platform'])
            else:
                failed.add(module)
        failed.update(set(info['modules']) - finished)
        for module in finished:
            for trace in sorted((directory / 'trace' / module.rsplit('.', 1)[-1]).glob('*.txt')):
                loads.setdefault(module, set()).update(trace.read_text(encoding='utf-8', errors='replace').split('\n'))

    modules = merge_modules.internal_modules(repo)
    imports = parse_trees(repo, modules)
    product = {name for name, path in modules.items() if is_product(path)}
    tests = {}
    for name, path in modules.items():
        if not (path.startswith('tests/') and Path(path).name.startswith(TEST_PREFIX)):
            continue
        if name in failed or name not in imports or passed.get(name, set()) != set(systems):
            continue
        helpers = reached_helpers(name, imports, modules)
        tests[name] = {'sha': lf_sha(repo / path), 'helpers': {helper: lf_sha(repo / helper) for helper in helpers},
                       'loads': sorted(value for value in loads.get(name, ()) if LOADED_NAME.fullmatch(value) and value in product)}
    edges = {name: sorted((imports.get(name, set()) & product) - {name}) for name in sorted(product)}
    return {'version': FORMAT_VERSION, 'recordedAt': max(info['recordedAt'] for _, info, _ in runs), 'commit': commit,
            'systems': systems, 'edges': edges, 'tests': tests}


def merge(args):
    repo = Path(args.repo).resolve()
    result = build_map(repo, [Path(value).resolve() for value in args.directories])
    output = Path(args.output).resolve()
    write_json(output, result)
    print(f"record_loads: {len(result['tests'])} test entries from {', '.join(result['systems'])} written")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description='Record and merge the modules each test module loads.')
    commands = parser.add_subparsers(dest='command', required=True)
    recorder = commands.add_parser('run', help='run test modules and record their imports')
    recorder.add_argument('--repo', default='.', help='checkout (default: current directory)')
    recorder.add_argument('--out', required=True, help='directory of the recording, outside the checkout')
    recorder.add_argument('--shard', help='i/n: every n-th module starting at the i-th')
    recorder.add_argument('--timeout', type=float, default=DEFAULT_TIMEOUT, help=f'seconds per module (default {DEFAULT_TIMEOUT})')
    recorder.add_argument('modules', nargs='*', help='test modules (default: all)')
    recorder.set_defaults(action=run)
    merger = commands.add_parser('merge', help='merge recordings into the map')
    merger.add_argument('--repo', default='.', help='checkout (default: current directory)')
    merger.add_argument('--output', required=True)
    merger.add_argument('directories', nargs='+')
    merger.set_defaults(action=merge)
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='replace', newline='\n')
    try:
        return args.action(args)
    except (Unusable, merge_modules.GitError, OSError) as error:
        print(f'record_loads: {error}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
