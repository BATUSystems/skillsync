"""Shared helpers for layer, composite and leak guard tests (plan: TESTY, "Izolacja testów").

Every test of the layers feature should use `IsolatedTestCase` (or `isolated_environment`):
it redirects all places where Skillsync reads or writes machine state to a temporary
directory, so a test run never touches the real `~/.cache/skillsync`, `~/.local/share/skillsync`
or the machine config. `real_state_snapshot()` lets a control test prove it.

Usage:

    class MyTest(IsolatedTestCase):
        def test_x(self):
            repo = self.make_repo()
            commit_file(repo, 'a.md', 'text\\n', 'msg')

For both link modes (symlink and copy) use `LinkModesMixin.for_each_link_mode()`.
"""
import atexit
import contextlib
import functools
import json
import os
import re
import stat as stat_module
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import sys as _sys_tmp_paths  # noqa: E402
from pathlib import Path as _Path_tmp_paths  # noqa: E402
_sys_tmp_paths.path.insert(0, str(_Path_tmp_paths(__file__).resolve().parent))  # noqa: E402
from tmp_paths import child, descend  # noqa: E402
import yaml

REAL_HOME = Path.home()
def _real_state_dirs():
    """The data and cache directories of the real user on EVERY system (the same layouts as `layers.data_home`/`cache_home`, computed from
    the real home at import, before any test patches the environment): a test run on Linux, macOS or Windows must leave all of them alone."""
    dirs = [REAL_HOME / '.cache' / 'skillsync', REAL_HOME / '.local' / 'share' / 'skillsync',
            REAL_HOME / 'Library' / 'Caches' / 'skillsync', REAL_HOME / 'Library' / 'Application Support' / 'skillsync',
            REAL_HOME / 'AppData' / 'Local' / 'skillsync']
    if os.name == 'nt' and os.environ.get('LOCALAPPDATA'):   # the real LOCALAPPDATA of this Windows user (the cache lives below it)
        dirs.append(Path(os.environ['LOCALAPPDATA']) / 'skillsync')
    unique = []
    for directory in dirs:
        if directory not in unique:
            unique.append(directory)
    return tuple(unique)


# Directories that must stay untouched by tests (machine state of the real user).
REAL_STATE_DIRS = _real_state_dirs()


def home_env(base):
    """Environment that moves the machine state of EVERY system under `base`: `XDG_DATA_HOME` (Linux), `HOME` (macOS: `~/Library/...`),
    `LOCALAPPDATA`/`USERPROFILE` (Windows). `XDG_DATA_HOME` alone leaves the real home to the tests on macOS and Windows (state files of the
    server pile up there, and two runs at once see each other's)."""
    base = Path(base)
    return {"XDG_DATA_HOME": str(base / "xdg-data"), "XDG_CACHE_HOME": str(base / "xdg-cache"), "LOCALAPPDATA": str(base / "xdg-data"),
            "HOME": str(base / "home"), "USERPROFILE": str(base / "home")}


# Inherited by every process the test run starts (also by a server detached from its process tree): `_foreign_server`.
TEST_RUN_MARKER = 'SKILLSYNC_TEST_RUN'
os.environ.setdefault(TEST_RUN_MARKER, str(os.getpid()))


def _default_machine_config():
    """P2 (CORE-2400-LANG): a test process never reads the real machine config (`~/.config/skillsync/config.yaml`, which may hold
    `language: en`): unless the run sets `SKILLSYNC_CONFIG` itself, it points at a missing file in a temporary directory. The variable is
    inherited by every child process (the CLI, servers). Importing this module is the single bootstrap of the modules that use the helpers."""
    if os.environ.get('SKILLSYNC_CONFIG'):
        return
    directory = tempfile.TemporaryDirectory(prefix='skillsync-test-config-')
    atexit.register(directory.cleanup)
    os.environ['SKILLSYNC_CONFIG'] = str(Path(directory.name) / 'config.yaml')


_default_machine_config()


def _reads_process_owners():
    """True where the owner of a state file can be judged from `/proc` (Linux); elsewhere the guard leaves nothing out."""
    return sys.platform.startswith('linux')


# A state file of `dashboard serve`: `<16 hex of the served root>-<port>.json` in `dashboard/` of the data directory; the pins of a
# server are `dashboard/<server id>-pins/<tab id>.json`.
_SERVER_RECORD = re.compile(r'(?P<digest>[0-9a-f]{16})-[0-9]+\.json')
_SERVER_ID = re.compile(r'[0-9a-f]{16}')
_PIN = re.compile(r'(main|[0-9a-f]{12})\.json')
_PROC = Path('/proc')


def _is_this_process_or_descendant(pid):
    """True for the test process and its descendants (the PPID chain of `/proc`), and when the chain cannot be read. The chain ends at
    pid 1, which is not read: `hidepid` hides it from an ordinary user."""
    seen = set()
    while pid > 0 and pid not in seen:
        if pid == os.getpid():
            return True
        if pid == 1:
            return False
        seen.add(pid)
        try:
            # `<pid> (<name, may hold spaces and parentheses>) <state> <ppid> …`
            pid = int((_PROC / str(pid) / 'stat').read_bytes().rsplit(b')', 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            return True
    return False


def _outside_temporary(path):
    """True for an absolute path that provably lies outside the temporary directory."""
    try:
        return os.path.isabs(path) and not Path(path).resolve().is_relative_to(_TMP_ROOT)
    except (OSError, ValueError, TypeError, RuntimeError):   # RuntimeError: a loop of links before Python 3.13
        return False


def _foreign_server(path):
    """`(digests, server id or None)` when the server record `path` provably belongs to no part of a test run, else None. All three
    hold: its process lives and is neither the test nor a descendant, its environment is readable and carries no `TEST_RUN_MARKER`
    (a server detached from the tree of a test inherits it), and the served `root` lies outside the temporary directory. Anything
    undecidable is None. The digests name the logs and temporary files of the server: the one of the record and those of the
    worktrees of its tabs (a detached start names its log after the directory it was started in)."""
    try:
        record = json.loads(path.read_text(encoding='utf-8'))
        pid, root = record['pid'], record['root']
        if type(pid) is not int or pid <= 1 or not _outside_temporary(root):
            return None
        environment = (_PROC / str(pid) / 'environ').read_bytes()   # empty for a zombie
    except (OSError, ValueError, KeyError, TypeError):
        return None
    marker = TEST_RUN_MARKER.encode('ascii') + b'='
    if not environment or any(item.startswith(marker) for item in environment.split(b'\0')) or _is_this_process_or_descendant(pid):
        return None
    digests = {path.name[:16]}
    tabs = record.get('tabs')
    for tab in tabs if isinstance(tabs, list) else ():
        served = tab.get('path') if isinstance(tab, dict) else None
        if _outside_temporary(served):
            digests.add(_root_digest(served))
    server = record.get('serverId')
    return frozenset(digests), server if isinstance(server, str) and _SERVER_ID.fullmatch(server) else None


def _root_digest(root):
    """The name `dashboard serve` gives the state files of a served directory."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from skillsync_workflow.dashboard import token as dashboard_token
    return dashboard_token._digest(root)


def _is_foreign_pin(path):
    """True for a pin file that names a directory outside the temporary directory (a damaged or unreadable one is not)."""
    try:
        return _PIN.fullmatch(path.name) is not None and _outside_temporary(json.loads(path.read_text(encoding='utf-8'))['path'])
    except (OSError, ValueError, KeyError, TypeError):
        return False


class _StateSnapshot(dict):
    """A snapshot plus what belonged to a server outside the test run when it was taken: `foreign` maps the `(directory, relative
    path)` of its record to `(digests, server id)`, `pins` holds the `(directory, relative path)` of pin files that name a directory
    outside the temporary directory. Equality is the equality of the dictionaries."""

    def __init__(self):
        super().__init__()
        self.foreign = {}
        self.pins = set()


def _without_foreign_state(directory, old, new, before, after):
    """The relative paths of one watched directory whose change is the work of a server outside the test run: its record (it appears
    or is rewritten and is foreign now, or it disappears and was foreign before), the logs and temporary files named after what it
    serves, its pin directory, temporary pin files and pins of directories outside the temporary one, and then the metadata of the
    `dashboard` directory itself. `before` and `after` are the two snapshots (a plain dictionary leaves nothing out)."""
    records = [owned for snapshot in (before, after) for (scope, _), owned in getattr(snapshot, 'foreign', {}).items() if scope == directory]
    digests = {digest for owned, _ in records for digest in owned}
    pin_directories = {f'{server}-pins' for _, server in records if server}
    skipped = set()
    for relative in set(old) | set(new):
        if old.get(relative) == new.get(relative):
            continue
        parts = relative.split('/')
        if parts[0] != 'dashboard' or len(parts) not in (2, 3):
            continue
        name = parts[-1]
        taken = after if relative in new else before   # a file that is gone is judged by what it was
        if len(parts) == 3:
            if parts[1] in pin_directories and (name.startswith('.tmp-') or (directory, relative) in getattr(taken, 'pins', ())):
                skipped.add(relative)
        elif ((directory, relative) in getattr(taken, 'foreign', {}) or name in pin_directories
              or any(name.startswith((f'{digest}-detach-', f'.tmp-{digest}-')) for digest in digests)):
            skipped.add(relative)
    old_directory, new_directory = old.get('dashboard'), new.get('dashboard')
    if skipped and old_directory and new_directory and old_directory[0] == new_directory[0] == 'dir':
        skipped.add('dashboard')
    return skipped


def guard_real_state(case):
    """Proves at the end of `case` that nothing was written to the real state directories (`REAL_STATE_DIRS`): the control of
    `IsolatedTestCase`, for the test classes that build their own environment. On Linux the state of a `dashboard serve` that is no
    part of the test run is left out (`_foreign_server`); on macOS and Windows a real server of another session that starts or
    stops while the tests run still fails the guard: run the guarded tests there when no other server of this user changes state."""
    before = real_state_snapshot()
    case.addCleanup(lambda: assert_real_state_unchanged(case, before))

ISOLATED_VARS = ('HOME', 'USERPROFILE', 'XDG_CACHE_HOME', 'XDG_DATA_HOME', 'XDG_CONFIG_HOME',
                 'LOCALAPPDATA', 'APPDATA', 'ZDOTDIR', 'GIT_CONFIG_GLOBAL', 'GIT_CONFIG_NOSYSTEM', 'SKILLSYNC_CONFIG')
# Git variables that would leak the caller's identity into temporary repositories.
GIT_IDENTITY_VARS = ('GIT_AUTHOR_NAME', 'GIT_AUTHOR_EMAIL', 'GIT_AUTHOR_DATE', 'GIT_COMMITTER_NAME',
                     'GIT_COMMITTER_EMAIL', 'GIT_COMMITTER_DATE', 'GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE',
                     'EMAIL')


def isolated_paths(root):
    """Mapping of isolated variable -> value, all inside `root`."""
    root = Path(root)
    home = root / 'home'
    values = {
        'HOME': home,
        'USERPROFILE': home,
        'XDG_CACHE_HOME': root / 'xdg-cache',
        'XDG_DATA_HOME': root / 'xdg-data',
        'XDG_CONFIG_HOME': root / 'xdg-config',
        'LOCALAPPDATA': root / 'localappdata',
        'APPDATA': root / 'appdata',
        'ZDOTDIR': root / 'zdotdir',
        'GIT_CONFIG_GLOBAL': root / 'gitconfig-global',
        'SKILLSYNC_CONFIG': root / 'skillsync-config.yaml',
    }
    for key, value in values.items():
        if key not in ('GIT_CONFIG_GLOBAL', 'SKILLSYNC_CONFIG'):
            value.mkdir(parents=True, exist_ok=True)
    values['GIT_CONFIG_GLOBAL'].write_text('', encoding='utf-8')
    result = {key: str(value) for key, value in values.items()}
    result['GIT_CONFIG_NOSYSTEM'] = '1'
    result['SKILLSYNC_NO_COMPLETION'] = '1'   # shell completion is installed only by tests that ask for it (they set the variable themselves)
    return result


@contextlib.contextmanager
def isolated_environment(root, extra=None):
    """Patch os.environ so machine state lives under `root`; yields the applied mapping."""
    values = isolated_paths(root)
    values.update(extra or {})
    with mock.patch.dict(os.environ, values):
        for name in GIT_IDENTITY_VARS:
            os.environ.pop(name, None)
        yield values


def machine_data_dir(env=None):
    """Per-user data directory of the host platform inside an isolated machine (`layers.data_home()`).

    Linux honours `XDG_DATA_HOME`; macOS uses `~/Library/Application Support/skillsync` under the isolated
    `HOME`; Windows uses `LOCALAPPDATA`. Tests must not assume the Linux layout."""
    return _platform_dir('data_home', env)


def machine_cache_dir(env=None):
    """Per-user cache directory of the host platform inside an isolated machine (`layers.cache_home()`)."""
    return _platform_dir('cache_home', env)


def _platform_dir(function, env):
    sys.path.insert(0, str(ROOT))
    from skillsync_workflow import layers
    with mock.patch.dict(os.environ, dict(env or {})):
        return getattr(layers, function)()


def _refreshed_by_read_only_git(path, relative=None):
    """`FETCH_HEAD` and `.git/index` are touched by `git fetch`/`git status` of other processes (another session, the watch
    service) on the real layer clones: no write of the test under guard, so the snapshot leaves them out (DEBT-142 D67).
    The same holds for the transient lock files of git inside `.git` (`objects/maintenance.lock` of the automatic maintenance
    that `git fetch` starts, `gc.pid`, `*.lock` of refs and index): a process state that exists for moments, never a result
    of a write. A write under guard still changes a ref, an object, `HEAD` or a layer file, and those stay compared; a
    `*.lock` outside `.git` (a layer file) stays compared too."""
    if path.name == 'FETCH_HEAD' or (path.name == 'index' and path.parent.name == '.git'):
        return True
    parts = (relative if relative is not None else path).parts
    return '.git' in parts[:-1] and (path.name.endswith('.lock') or path.name == 'gc.pid')


def _linked_branches(git_dir):
    """Branches checked out in the linked worktrees of the repository with this `.git` directory."""
    branches = set()
    for head in git_dir.glob('worktrees/*/HEAD'):
        try:
            text = head.read_text(encoding='utf-8').strip()
        except (OSError, ValueError):
            continue
        if text.startswith('ref: refs/heads/'):
            branches.add(text[len('ref: refs/heads/'):])
    return branches


def _written_by_a_linked_worktree(directory, parts, is_dir, branches):
    """True for what the work of another session in a linked worktree of a watched clone writes into the `.git` of that clone
    (REALSTATE-GIT): `worktrees/`, `objects/`, the refs and logs of the branches checked out there, and directory entries. `HEAD`,
    `config`, `packed-refs`, `hooks/`, the refs and logs of every other branch and the layer files stay compared, so a commit, a
    new branch or a configuration change made in the clone by the test under guard is still seen. `branches` caches the checked
    out branches per `.git` directory for one snapshot.
    Limit: a worktree with a checked out branch removed or pruned, or left switched or detached at the second snapshot (a rebase still in
    progress too), or a worktree added for a branch that already existed, still fails the guard, and so does a change of `config`
    (`worktree add` with tracking, `push -u`). A switch and the switch back, or a rebase started and finished, between the snapshots is not
    seen as such, and neither is the removal of a worktree with a detached `HEAD`."""
    if '.git' not in parts[:-1]:
        return False
    at = parts.index('.git')
    inner = parts[at + 1:]
    if is_dir or inner[0] in ('worktrees', 'objects'):
        return True
    ref = inner[1:] if inner[0] == 'logs' else inner
    if len(ref) < 3 or ref[0] != 'refs' or ref[1] not in ('heads', 'remotes'):
        return False
    name = '/'.join(ref[2 if ref[1] == 'heads' else 3:])
    git_dir = directory.joinpath(*parts[:at + 1])
    if git_dir not in branches:
        branches[git_dir] = _linked_branches(git_dir)
    return name in branches[git_dir]


# The composite cache (`composed`, on Windows `cache/composed`) is rewritten by the `skillsync link` of ANY other session while a test
# runs: the mtime of the DIRECTORIES in it and the registry `.projects.json` change without a write of the test under guard. The
# snapshot therefore leaves out the metadata of those directories (a new or removed directory and every file stay visible) and compares
# the registry only for projects below the temporary directory (a test that links a REAL project there still fails the guard).
_COMPOSED_SCOPES = (('composed',), ('cache', 'composed'))
_COMPOSED_REGISTRY = '.projects.json'
_COMPOSED_LANG_REGISTRY = '.projects.lang.json'   # derived sets (C1): key `<project>#<layer ids>`
_COMPOSED_REGISTRIES = (_COMPOSED_REGISTRY, _COMPOSED_LANG_REGISTRY)
_TMP_ROOT = Path(tempfile.gettempdir()).resolve()   # once, at import: the cleanup of a test runs under a substituted environment


def _composed_parts(parts):
    """Parts after the composite cache directory when `parts` (relative to a state dir) is that directory or lies in it, else None."""
    for scope in _COMPOSED_SCOPES:
        if parts[:len(scope)] == scope:
            return parts[len(scope):]
    return None


def _registry_entries(path):
    """The registry entries (`{key: {skill: hash}}`) of projects below the temporary directory; a missing or damaged file is empty.
    The key of `.projects.lang.json` is `<project>#<layer ids>`: the project is the part before the last `#`."""
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    entries = {}
    derived = path.name == _COMPOSED_LANG_REGISTRY
    for key, value in (data.items() if isinstance(data, dict) else ()):
        project = key.rpartition('#')[0] if derived else key
        try:
            inside = bool(project) and Path(project).resolve().is_relative_to(_TMP_ROOT)
        except (OSError, ValueError):
            continue
        if inside:
            entries[key] = value
    return entries


def _link_target(path, stat):
    """The target of a symlink or a Windows junction (a reparse point), else None. The target is part of the entry because the size and the
    modification time of a replaced link can be identical (Windows keeps no size for a link, and its clock ticks in milliseconds)."""
    if stat_module.S_ISLNK(stat.st_mode) or getattr(stat, 'st_file_attributes', 0) & getattr(stat_module, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400):
        try:
            target = os.readlink(path)
        except (OSError, ValueError):
            return None
        return target[4:] if target.startswith('\\\\?\\') and not target.startswith('\\\\?\\UNC\\') else target   # Windows: no `\\?\` in the report
    return None


def real_state_snapshot():
    """Description of the real per-user state dirs: `{str(directory): None (absent) | {path relative to it: value}}`, without the
    files that read-only git commands of other processes refresh (`_refreshed_by_read_only_git`). A value is `(kind, size, mtime_ns)`, `('dir', None, None)` for a directory of the composite cache (metadata left out) or `('entry', json)` for a registry entry of a project below the temporary directory (the registry file itself is not listed);
    `real_state_difference` turns two snapshots into readable lines."""
    snapshot = _StateSnapshot()
    branches = {}
    for directory in REAL_STATE_DIRS:
        if not directory.exists():
            snapshot[str(directory)] = None
            continue
        entries = {}
        for path in sorted(directory.rglob('*')):
            relative = path.relative_to(directory)
            if _refreshed_by_read_only_git(path, relative):
                continue
            inside = _composed_parts(relative.parts)
            if inside is not None and len(inside) == 1 and any(inside[0].startswith(name + '.tmp-') for name in _COMPOSED_REGISTRIES):
                continue   # the temporary file (`.tmp-<pid>`) of the atomic write of a registry
            if inside is not None and len(inside) == 1 and inside[0] in _COMPOSED_REGISTRIES and path.is_file():
                for project, value in sorted(_registry_entries(path).items()):
                    entries[f'{relative.as_posix()}[{project}]'] = ('entry', json.dumps(value, sort_keys=True))
                continue
            try:
                stat = path.lstat()
            except OSError:
                continue
            link = _link_target(path, stat)
            is_dir = stat_module.S_ISDIR(stat.st_mode) and link is None
            if _written_by_a_linked_worktree(directory, relative.parts, is_dir, branches):
                continue
            if is_dir and relative.parts[-1] == '.git':
                entries[relative.as_posix()] = ('dir', 0, 0)   # the repository itself: its appearance counts, not its metadata
                continue
            if is_dir and inside is not None:
                entries[relative.as_posix()] = ('dir', None, None)   # metadata of the composite cache directories: see above
                continue
            kind = 'dir' if is_dir else 'file' if link is None else f'link -> {link}'
            if kind == 'file' and relative.parts[:1] == ('dashboard',) and _reads_process_owners():
                key = (str(directory), relative.as_posix())
                if len(relative.parts) == 2 and _SERVER_RECORD.fullmatch(path.name):
                    owned = _foreign_server(path)
                    if owned:
                        snapshot.foreign[key] = owned
                elif len(relative.parts) == 3 and relative.parts[1].endswith('-pins') and _is_foreign_pin(path):
                    snapshot.pins.add(key)
            entries[relative.as_posix()] = (kind, stat.st_size, stat.st_mtime_ns)
        snapshot[str(directory)] = entries
    return snapshot


STATE_DIFFERENCE_LIMIT = 10


def _describe_state_value(value):
    if value is None:
        return 'brak'
    kind, size, mtime = value if len(value) == 3 else (value[0], value[1], None)
    if kind == 'entry':
        return size
    if size is None:
        return kind
    return f'{kind} {size} B, mtime {mtime}'


def real_state_difference(before, after, limit=STATE_DIFFERENCE_LIMIT):
    """Lines `<path>: <before> -> <after>` for what differs between two `real_state_snapshot()` results (at most `limit`, then
    `i N innych`); an empty list means nothing the test could have written differs. A directory that appeared or disappeared is
    one line. The state of a server outside the test run is left out (`_without_foreign_state`, Linux only)."""
    lines = []
    for directory in sorted(set(before) | set(after)):
        old, new = before.get(directory), after.get(directory)
        if old is None and new is None:
            continue
        if old is None or new is None:
            lines.append(f'{directory}: {"brak" if old is None else "katalog"} -> {"brak" if new is None else "katalog"}')
            continue
        skipped = _without_foreign_state(directory, old, new, before, after)
        for relative in sorted((set(old) | set(new)) - skipped):
            if old.get(relative) != new.get(relative):
                lines.append(f'{directory}/{relative}: {_describe_state_value(old.get(relative))} -> '
                             f'{_describe_state_value(new.get(relative))}')
    if len(lines) > limit:
        lines = lines[:limit] + [f'i {len(lines) - limit} innych']
    return lines


def assert_real_state_unchanged(case, before):
    """Fails `case` with the changed paths (before -> after) when the real state dirs differ from the snapshot `before`."""
    lines = real_state_difference(before, real_state_snapshot())
    if lines:
        case.fail('test touched real Skillsync state dirs:\n' + '\n'.join(lines))


class IsolatedTestCase(unittest.TestCase):
    """Base class: isolated machine state plus a temporary working root (`self.root`)."""

    def setUp(self):
        super().setUp()
        self._real_state = real_state_snapshot()
        temp = tempfile.TemporaryDirectory(prefix='skillsync-test-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        stack = contextlib.ExitStack()
        self.env = stack.enter_context(isolated_environment(self.root / 'machine'))
        self.addCleanup(stack.close)
        self.work = self.root / 'work'
        self.work.mkdir()
        self.addCleanup(self._assert_real_state_untouched)

    def _assert_real_state_untouched(self):
        # Runs as a cleanup, i.e. after the test body and tearDown.
        assert_real_state_unchanged(self, self._real_state)

    def subprocess_env(self, **extra):
        env = dict(os.environ)
        env.update(extra)
        return env

    def make_repo(self, name='repo', email='dev@example.test', user='Dev Example'):
        """Create an empty git repository (branch `main`) with a local identity."""
        path = child(self.work, name)
        suffix = 1
        while path.exists():
            suffix += 1
            path = child(self.work, f'{name}-{suffix}')
        path.mkdir(parents=True)
        git(path, 'init', '-q', '-b', 'main')
        git(path, 'config', 'user.email', email)
        git(path, 'config', 'user.name', user)
        git(path, 'config', 'commit.gpgsign', 'false')
        return path


def git(cwd, *args, env=None, check=True, input=None):
    """Run git in `cwd` with the (isolated) process environment."""
    full = dict(os.environ)
    full.update(env or {})
    process = subprocess.run(['git', *args], cwd=str(cwd), capture_output=True, text=True, env=full,
                             check=False, input=input)
    if check and process.returncode:
        raise AssertionError(f'git {" ".join(args)} failed ({process.returncode}): {process.stderr}')
    return process


def write(path, text, executable=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8', newline='\n')
    if executable:
        path.chmod(0o755)
    return path


def commit_file(repo, rel, text, message, *, author=None, committer=None):
    """Write, stage and commit one file. `author`/`committer`: (name, email) or None."""
    write(Path(repo) / rel, text)
    git(repo, 'add', '--', rel)
    return commit(repo, message, author=author, committer=committer)


def commit(repo, message, *, author=None, committer=None, allow_empty=False):
    env = {}
    if author:
        env.update(GIT_AUTHOR_NAME=author[0], GIT_AUTHOR_EMAIL=author[1])
    if committer:
        env.update(GIT_COMMITTER_NAME=committer[0], GIT_COMMITTER_EMAIL=committer[1])
    args = ['commit', '-q', '--no-verify', '-m', message]
    if allow_empty:
        args.append('--allow-empty')
    git(repo, *args, env=env)
    return git(repo, 'rev-parse', 'HEAD').stdout.strip()


# ---------------------------------------------------------------- host capabilities (skip decorators)
# Every system-dependent test carries one of these, so a skip always has an explicit reason (K13). They probe the
# host, never the link mode: `SKILLSYNC_NO_SYMLINK=1` must not skip a test that only plants a hostile symlink.

def _os_can_symlink():
    """True when this host lets the test process create a directory symlink (probe in a throw-away directory)."""
    if not hasattr(os, 'symlink'):
        return False
    with tempfile.TemporaryDirectory(prefix='skillsync-oscap-') as tmp:
        try:
            (Path(tmp) / 't').mkdir()
            os.symlink(Path(tmp) / 't', Path(tmp) / 'l', target_is_directory=True)
            return True
        except (OSError, NotImplementedError):
            return False


try:
    import fcntl as _fcntl
except ImportError:  # Windows: msvcrt locking is checked by tests/windows, not here
    _fcntl = None

OS_CAN_SYMLINK = _os_can_symlink()
NO_SYMLINKS_REASON = 'OS cannot create symlinks (Windows without Developer Mode)'
NO_MODE_ENFORCEMENT = os.name != 'posix' or (hasattr(os, 'geteuid') and os.geteuid() == 0)
needs_os_symlinks = unittest.skipUnless(OS_CAN_SYMLINK, NO_SYMLINKS_REASON)
needs_posix = unittest.skipUnless(os.name == 'posix', 'POSIX only (file modes, signals, /proc)')
needs_sh = unittest.skipUnless(__import__('shutil').which('sh'), 'no `sh` on PATH')
needs_flock = unittest.skipUnless(_fcntl is not None, 'fcntl.flock unavailable (Windows uses msvcrt)')
needs_fifo = unittest.skipUnless(hasattr(os, 'mkfifo'), 'mkfifo unavailable (FIFO needs POSIX)')
needs_mode_enforcement = unittest.skipIf(NO_MODE_ENFORCEMENT, 'chmod does not block reading (root or non-POSIX)')
IS_WINDOWS = os.name == 'nt'


def skip_on_windows(mechanism):
    """Skip for a mechanism that Windows does not have (never for a defect): the reason names it, and the
    `windows-no-mechanism` category of `tests/skip-baseline.json` allows exactly these reasons."""
    return unittest.skipIf(IS_WINDOWS, f'Windows has no {mechanism}')


def skip_open_file(detail):
    """Skip for what Windows refuses on an open file (unlink, rename or replace while a handle is open)."""
    return unittest.skipIf(IS_WINDOWS, f'Windows nie pozwala usunąć ani podmienić otwartego pliku: {detail}')


def readlink_text(path):
    """`os.readlink` without the `\\\\?\\` prefix that Windows puts before an absolute target."""
    text = os.readlink(path)
    return text[4:] if text.startswith('\\\\?\\') else text


def require_os_symlinks(test):
    """For helpers that plant symlinks for many tests: skip the calling test with the shared reason."""
    if not OS_CAN_SYMLINK:
        test.skipTest(NO_SYMLINKS_REASON)


def require_fifo(test):
    if not hasattr(os, 'mkfifo'):
        test.skipTest('mkfifo unavailable (FIFO needs POSIX)')


# ---------------------------------------------------------------- link modes (symlink / copy)

LINK_MODES = ('symlink', 'copy')


@contextlib.contextmanager
def link_mode(mode):
    """Run a block with `SKILLSYNC_NO_SYMLINK` set (copy mode) or cleared (symlink mode)."""
    if mode not in LINK_MODES:
        raise ValueError(mode)
    patch = {'SKILLSYNC_NO_SYMLINK': '1'} if mode == 'copy' else {}
    with mock.patch.dict(os.environ, patch):
        if mode == 'symlink':
            os.environ.pop('SKILLSYNC_NO_SYMLINK', None)
        yield mode


class LinkModesMixin:
    """Mixin for `unittest.TestCase`: `for_each_link_mode()` yields subTests for both modes."""

    def for_each_link_mode(self):
        for mode in LINK_MODES:
            with self.subTest(link_mode=mode), link_mode(mode):
                yield mode


# ---------------------------------------------------------------- synthetic layers and machine config (step 2.1t)

ROOT = Path(__file__).resolve().parents[1]
SKILLSYNC = ROOT / 'skillsync'  # the wrapper; the CLI body is skillsync_workflow/cli.py
LAYER_KINDS = ('core', 'org', 'personal')


def generator_version():
    """Version the tests compare layers with (`__version__` of the generator under test)."""
    sys.path.insert(0, str(ROOT))
    from skillsync_workflow import __version__
    return __version__


def make_layer(root, layer_id, kind, files=None, *, version='1.0.0', core_min=None, requires=None,
               readme=True, changelog=True, meta=True, extra_meta=None):
    """Synthetic layer directory: `layer.yaml` (unless `meta=False`), README, CHANGELOG and `files` {rel: text}."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    if meta:
        data = {'schema': 1, 'id': layer_id, 'kind': kind}
        if version is not None:
            data['version'] = version
        data['core_min'] = core_min if core_min is not None else generator_version()
        if core_min is False:
            del data['core_min']
        if requires:
            data['requires'] = list(requires)
        data.update(extra_meta or {})
        write(root / 'layer.yaml', yaml.safe_dump(data, sort_keys=False))
    if readme:
        write(root / 'README.md', f'# {layer_id}\n')
    if changelog:
        write(root / 'CHANGELOG.md', '# Changelog\n')
    for rel, text in (files or {}).items():
        write(descend(root, rel), text)
    return root


def yaml_text(data):
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True)


class LayersCase(IsolatedTestCase):
    """Isolated machine plus helpers for synthetic layers, the machine config and the CLI."""

    @property
    def config_file(self):
        return Path(self.env['SKILLSYNC_CONFIG'])

    def layer_dir(self, layer_id, kind, files=None, **kwargs):
        return make_layer(child(self.work / 'layers', layer_id), layer_id, kind, files, **kwargs)

    def write_config(self, layers=(), rules=(), **extra):
        """Machine config. `layers`: [(id, kind, path[, extra entry keys])]; `rules`: [(match list, use list)]."""
        entries = []
        for item in layers:
            layer_id, kind, path = item[:3]
            entry = {'id': layer_id, 'kind': kind, 'path': str(path), 'source': str(path)}
            entry.update(item[3] if len(item) > 3 else {})
            entries.append(entry)
        data = {}
        if entries:
            data['layers'] = entries
        if rules:
            data['layer_rules'] = [{'match': list(match), 'use': list(use)} for match, use in rules]
        data.update(extra)
        self.config_file.write_text(yaml_text(data), encoding='utf-8')
        return self.config_file

    def project(self, rel, name=None):
        """Project directory with a manifest under `self.work/<rel>`."""
        path = descend(self.work, rel)
        manifest = {'project': {'name': name}} if name else {}
        write(path / '.github' / '.skillsync.yaml', yaml_text(manifest) if manifest else '')
        return path

    def cli(self, *args, cwd=None, env=None):
        full = dict(os.environ)
        full.update(env or {})
        return subprocess.run([sys.executable, str(SKILLSYNC), *args], capture_output=True, text=True,
                              cwd=str(cwd or self.work), env=full, timeout=300)

    def cli_json(self, *args, cwd=None, env=None):
        """(exit code, parsed JSON) of a command run with `--json`."""
        process = self.cli(*args, '--json', cwd=cwd, env=env)
        try:
            return process.returncode, json.loads(process.stdout)
        except ValueError:
            raise AssertionError(f'not JSON (exit {process.returncode}): {process.stdout!r} {process.stderr!r}')

    def set_git_identity(self, email):
        """User email in the isolated global git config (used by `git config user.email` of new checkouts)."""
        Path(self.env['GIT_CONFIG_GLOBAL']).write_text(f'[user]\n\temail = {email}\n\tname = Layer Tester\n',
                                                       encoding='utf-8')

    def source_repo(self, name, layer_id, kind, files=None, **kwargs):
        """Bare repo with one commit holding a synthetic layer; returns (bare path, work clone path)."""
        work = self.make_repo(f'{name}-src')
        make_layer(work, layer_id, kind, files, **kwargs)
        git(work, 'add', '-A')
        commit(work, 'initial layer')
        bare = child(self.work, f'{name}.git')
        git(self.work, 'clone', '-q', '--bare', str(work), str(bare))
        git(work, 'remote', 'add', 'origin', str(bare))
        git(work, 'fetch', '-q', 'origin')
        git(work, 'branch', '-u', 'origin/main')
        return bare, work

    def push_commit(self, work, rel, text, message='update'):
        """Commit a file in the source work clone and push it to its bare origin."""
        commit_file(work, rel, text, message)
        git(work, 'push', '-q', 'origin', 'HEAD:main')
        return git(work, 'rev-parse', 'HEAD').stdout.strip()

    def git_layer(self, layer_id, kind, files=None, identity_terms=None, **kwargs):
        """Layer directory that is also a git repository with one commit (a possible scan root)."""
        files = dict(files or {})
        if identity_terms is not None:
            files['leakguard/identity.yaml'] = yaml_text({'schema': 1, 'layer': layer_id, 'terms': identity_terms})
        path = self.layer_dir(layer_id, kind, files, **kwargs)
        git(path, 'init', '-q', '-b', 'main')
        git(path, 'config', 'user.email', 'dev@example.test')
        git(path, 'config', 'user.name', 'Dev')
        git(path, 'add', '-A')
        commit(path, 'init')
        return path


# ---------------------------------------------------------------- transitional config (steps 2.2a -> 2.2b)

def ensure_core_layer(library, *, layer_id='core'):
    """Turn a legacy-shaped test library directory into a valid `core` layer (adds `layer.yaml` only)."""
    library = Path(library)
    if not (library / 'layer.yaml').exists():
        make_layer(library, layer_id, 'core', readme=False, changelog=False)
    return library


def transitional_config(library, *, layer_id='core', legacy_key=True, writable=None, **extra):
    """Machine config dict: one core layer at `library` and a default rule `**`.

    `legacy_key=True` also writes the legacy `library:` key with the same path. Since 2.2b the `skillsync`
    script never reads it (K1); it is ignored by every module and only checks that a stale key is harmless. Tests of the `skillsync` script pass
    `legacy_key=False`. `writable` sets the layer's `writable` flag (core is read-only by default, K4)."""
    ensure_core_layer(library, layer_id=layer_id)
    entry = {'id': layer_id, 'kind': 'core', 'path': str(library), 'source': str(library)}
    if writable is not None:
        entry['writable'] = writable
    data = {'library': str(library)} if legacy_key else {}
    data.update({'layers': [entry], 'layer_rules': [{'match': ['**'], 'use': [layer_id]}]})
    data.update(extra)
    return data


def write_transitional_config(path, library, **extra):
    """`transitional_config` serialized to `path` (YAML)."""
    Path(path).write_text(yaml_text(transitional_config(library, **extra)), encoding='utf-8')
    return Path(path)


# ---------------------------------------------------------------- composition tests (step 2.2at)

def each_mode(method):
    """Run `method(self, mode)` once per link mode, each as a `subTest` (a failure in one mode does not hide the other)."""
    @functools.wraps(method)
    def wrapper(self):
        for mode in LINK_MODES:
            with self.subTest(link_mode=mode):
                method(self, mode)
    return wrapper


SKILL_TEXT = '---\nname: {0}\ndescription: {0} skill\n---\n{0} body\n'


def composed_root():
    """Cache directory of composites for the (isolated) environment of the running test."""
    sys.path.insert(0, str(ROOT))
    from skillsync_workflow import layers
    return layers.composed_root()


def tree_snapshot(root, *, mtimes=True):
    """{relative path: (kind, detail)} of a tree without following links.

    kind `link` -> readlink text, `file` -> (content, mtime_ns), `dir` -> None. Used for "nothing changed" proofs."""
    root = Path(root)
    result = {}
    if not (root.exists() or root.is_symlink()):
        return result
    for path in sorted(root.rglob('*')):
        rel = path.relative_to(root).as_posix()
        if path.is_symlink():
            result[rel] = ('link', os.readlink(path))
        elif path.is_dir():
            result[rel] = ('dir', None)
        else:
            stat = path.stat()
            result[rel] = ('file', (path.read_bytes(), stat.st_mtime_ns if mtimes else None))
    return result


class ComposeCase(LayersCase, LinkModesMixin):
    """Synthetic core/org/personal layers, a machine config using all three and `link` runs per mode.

    The link mode is selected per call (`mode='symlink'|'copy'`); every mode gets its own project, because a
    project that was linked with symlinks keeps them when `SKILLSYNC_NO_SYMLINK=1` is set later."""

    def setUp(self):
        super().setUp()
        self.layer_paths = {}

    def add_layers(self, core=None, org=None, personal=None, rules=True, **layer_kwargs):
        """Create the layers (`None` = layer absent) and write the config; `rules=True` -> one rule `**` using
        all created layers in core, org, personal order. Returns the dict id -> path."""
        specs = (('core', core), ('org', org), ('personal', personal))
        entries = []
        for layer_id, files in specs:
            if files is None:
                continue
            kwargs = dict(layer_kwargs.get(layer_id, {}))
            self.layer_paths[layer_id] = self.layer_dir(layer_id, layer_id, files, **kwargs)
            entries.append((layer_id, layer_id, self.layer_paths[layer_id]))
        use = [item[0] for item in entries]
        self.write_config(layers=entries, rules=[(['**'], use)] if rules else [])
        return self.layer_paths

    def new_project(self, name, skills=('feature',), **manifest_extra):
        """Project with a manifest (no Claude, no MCP: only the generic artefacts)."""
        path = child(self.work / 'projects', name)
        manifest = {'version': 1, 'skills': list(skills), 'instructions': {'merge': ['_base'], 'template': 'proj'},
                    'claude': False, 'mcp': False}
        manifest.update(manifest_extra)
        write(path / '.github' / '.skillsync.yaml', yaml_text(manifest))
        return path

    def link(self, project, *extra, mode='symlink', env=None):
        """`skillsync link <project>` in the given link mode; returns the CompletedProcess."""
        with link_mode(mode):
            return self.cli('link', str(project), *extra, env=env)

    def link_ok(self, project, *extra, mode='symlink'):
        process = self.link(project, *extra, mode=mode)
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        self.assertNotIn('Traceback', process.stderr)
        return process

    def skill_dir(self, project, name):
        return Path(project) / '.github' / 'skills' / name

    def composites(self, skill):
        """Names of the composite `<hash>` directories of a skill (without `.orphans`)."""
        base = composed_root() / skill
        if not base.is_dir():
            return []
        return sorted(item.name for item in base.iterdir() if item.is_dir() and not item.name.endswith('.orphans'))
