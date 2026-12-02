"""Fragment of the 2.1.0 composite registry for the compatibility test (K20, CORE-2400-LANG F3a).

Frozen; do not update it when the generator changes (SOURCE.md). Each block between `# >>> v2.1.0 ...` and `# <<<` is a byte copy
of the given lines of `skillsync_workflow/cli.py` at tag v2.1.0; everything outside the blocks is glue (`glue:`). The test points
`COMPOSED_ROOT` at the composite cache to inspect and calls `update_composites` / `_update_registry` / `_read_registry` as 2.1.0 did.
"""
import hashlib
import json
import os
import shutil
import time
from pathlib import Path

COMPOSED_ROOT = None   # glue: set by the test, the directory `composed/` of 2.1.0's `_layers_module().composed_root()`


class LayerError(Exception):   # glue: `layers.LayerError(message, code)` raised by `acquire_composed_lock` on a timeout
    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


class _Layers:   # glue: the part of `skillsync_workflow.layers` the copied functions use
    LayerError = LayerError

    @staticmethod
    def composed_root(system=None):
        return Path(COMPOSED_ROOT)


def _layers_module():   # glue: in 2.1.0 a lazy import of `skillsync_workflow.layers`
    return _Layers


# >>> v2.1.0 skillsync_workflow/cli.py L72-L74 sha256=39db778e9f942d59bc1b8e596057916a526d7c535273cff63501b5ea4eecf99c
def write_text_lf(path: Path, content: str) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(content)
# <<<


# >>> v2.1.0 skillsync_workflow/cli.py L1961-L1966 sha256=45f26f855a3338b524ee4dc32d9385e5ccc1b0ed188afe4ad83cf0e61f54c328
COMPOSED_REGISTRY = ".projects.json"
COMPOSED_LOCK = ".lock"
LOCK_TIMEOUT_SECONDS = 60.0  # override: SKILLSYNC_LOCK_TIMEOUT
_composite_warned = False
_composed_lock = {"handle": None}
_layer_links_cache: dict = {}
# <<<


# >>> v2.1.0 skillsync_workflow/cli.py L1969-L2023 sha256=5daaa39586b8d52ab01b7700f899836c230547d4b015deaff346413e532b0685
def _lock_timeout() -> float:
    try:
        return max(0.0, float(os.environ.get("SKILLSYNC_LOCK_TIMEOUT") or LOCK_TIMEOUT_SECONDS))
    except ValueError:
        return LOCK_TIMEOUT_SECONDS


def acquire_composed_lock() -> None:
    """Exclusive inter-process lock of the composite cache (`<composed_root>/.lock`; `fcntl.flock` on
    POSIX, `msvcrt.locking` on Windows). Held by this process until `release_composed_lock`, so building
    composites, the registry and the collection of one `link` are atomic for other processes. A
    timeout raises LayerError `lock-timeout` (BLOCKED)."""
    if _composed_lock["handle"] is not None:
        return
    root = _layers_module().composed_root()
    root.mkdir(parents=True, exist_ok=True)
    handle = open(root / COMPOSED_LOCK, "a+b")
    deadline = time.monotonic() + _lock_timeout()
    while True:
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except OSError:
            if time.monotonic() >= deadline:
                handle.close()
                raise _layers_module().LayerError(
                    f"Composite cache {root} is locked by another skillsync process for more than "
                    f"{_lock_timeout():g}s; try again when it finishes (or raise SKILLSYNC_LOCK_TIMEOUT)",
                    "lock-timeout") from None
            time.sleep(0.05)
    _composed_lock["handle"] = handle


def release_composed_lock() -> None:
    handle = _composed_lock["handle"]
    if handle is None:
        return
    _composed_lock["handle"] = None
    try:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass
    handle.close()
# <<<


# >>> v2.1.0 skillsync_workflow/cli.py L2044-L2111 sha256=022cfffa8aa7671451f76ce83e8c7fb8af824166db5e58308128ba55acb178d3
_WINDOWS_PATHS = os.name == "nt"  # module constant instead of `os.name` in the function: the test seam for the Windows path forms


def _link_text(value: str) -> str:
    """Comparable symlink target (Windows may report `\\\\?\\` paths from `os.readlink`)."""
    if _WINDOWS_PATHS and value.startswith("\\\\?\\"):
        value = value[4:]
    return os.path.normcase(value)


def _composite_entries(directory: Path) -> tuple[dict, list, list]:
    """(symlinks {rel: target}, regular files [rel], linked directories [rel]) of a composite directory."""
    links, regular, linked_dirs = {}, [], []
    for current, dirs, files in os.walk(directory, followlinks=False):
        base = Path(current)
        for name in list(dirs):
            if (base / name).is_symlink():
                linked_dirs.append((base / name).relative_to(directory).as_posix())
                dirs.remove(name)
        for name in files:
            path = base / name
            rel = path.relative_to(directory).as_posix()
            if path.is_symlink():
                links[rel] = _link_text(os.readlink(path))
            else:
                regular.append(rel)
    return links, sorted(regular), sorted(linked_dirs)


def _orphan_target(orphans: Path, rel: str) -> Path:
    target = orphans / rel
    counter = 1
    while target.exists() or target.is_symlink():
        target = orphans / f"{rel}.{counter}"
        counter += 1
    return target


def _sweep_composite(directory: Path, expected: dict, owners: dict) -> None:
    """Make `directory` safe to (re)build or remove: wrong links go; a regular file (a new file or an
    editor's atomic save over a link) is never overwritten: unchanged copies of the owner's file are
    dropped, anything else moves to `<hash>.orphans/` with a warning (adoption to the owner: 2.2b)."""
    orphans = directory.with_name(directory.name + ".orphans")
    links, regular, linked_dirs = _composite_entries(directory)
    for rel in linked_dirs:
        (directory / rel).unlink()
    for rel, target in links.items():
        if expected.get(rel) != target:
            (directory / rel).unlink()
    for rel in regular:
        path = directory / rel
        owner = owners.get(rel)
        try:
            same = owner is not None and path.read_bytes() == Path(owner[1]).read_bytes()
        except OSError:
            same = False
        if same:
            path.unlink()
            continue
        target = _orphan_target(orphans, rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(path), str(target))
        hint = f" (owner layer: {owner[0].id})" if owner else ""
        print(f"[warn] Composite {directory.parent.name}: regular file {rel} moved to {target}{hint}; "
              "it was not adopted - move the change to the owning layer or delete it")
    for current, dirs, _files in sorted(os.walk(directory, followlinks=False), key=lambda item: -len(item[0])):
        if Path(current) != directory and not any(Path(current).iterdir()):
            Path(current).rmdir()
# <<<


# >>> v2.1.0 skillsync_workflow/cli.py L2208-L2215 sha256=fe349f0210fdabe1be4bbd14dc8a6d4916b9c0b48e737d17326d4ef19da0e8d9
def _registered_hashes(project_dir) -> dict:
    """{skill: hash} recorded for a project in the composite registry (empty without one)."""
    if project_dir is None:
        return {}
    registry = _layers_module().composed_root() / COMPOSED_REGISTRY
    if not registry.is_file():
        return {}
    return _read_registry(registry).get(str(Path(project_dir).resolve()), {})
# <<<


# >>> v2.1.0 skillsync_workflow/cli.py L2282-L2344 sha256=b74bd75249679220cb0a943f312fb0571a737d80956820235d08337e80250265
def _read_registry(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {key: value for key, value in data.items() if isinstance(value, dict)} if isinstance(data, dict) else {}


def update_composites(project_dir: Path, used: dict, dry_run: bool = False, collect: bool = True) -> None:
    """Record the composites of a project (`<cache>/composed/.projects.json`) and, after `link`
    (`collect`), remove every `<hash>` no recorded project uses; `.orphans` are never removed. Nothing is
    written to the cache when no composite is involved."""
    if dry_run:
        return
    root = _layers_module().composed_root()
    registry_path = root / COMPOSED_REGISTRY
    if not used and (not registry_path.exists() or str(project_dir.resolve()) not in _read_registry(registry_path)):
        # No composite and no registry entry: nothing to record or drop, so no lock (a foreign lock must
        # not turn a fully linked project into BLOCKED); unused hashes are collected by projects using the cache.
        return
    acquire_composed_lock()
    try:
        _update_registry(root, registry_path, project_dir, used, collect)
    finally:
        release_composed_lock()


def _update_registry(root: Path, registry_path: Path, project_dir: Path, used: dict, collect: bool) -> None:
    registry = _read_registry(registry_path)
    key = str(project_dir.resolve())
    if collect:
        if used:
            registry[key] = dict(sorted(used.items()))
        else:
            registry.pop(key, None)
    elif used:
        registry[key] = dict(sorted({**registry.get(key, {}), **used}.items()))
    registry = {path: value for path, value in sorted(registry.items()) if Path(path).is_dir()}
    if collect and root.is_dir():
        live = {}
        for value in registry.values():
            for skill, digest in value.items():
                live.setdefault(skill, set()).add(digest)
        for skill_dir in sorted(root.iterdir()):
            if skill_dir.name.startswith(".") or skill_dir.is_symlink() or not skill_dir.is_dir():
                continue
            for child in sorted(skill_dir.iterdir()):
                if child.is_symlink() or not child.is_dir() or child.name.endswith(".orphans"):
                    continue
                if child.name in live.get(skill_dir.name, ()):
                    continue
                _sweep_composite(child, {}, {})
                if not any(child.iterdir()):
                    child.rmdir()
            if not any(skill_dir.iterdir()):
                skill_dir.rmdir()
    text = json.dumps(registry, indent=2, sort_keys=True) + "\n"
    if registry_path.is_file() and registry_path.read_text(encoding="utf-8") == text:
        return
    root.mkdir(parents=True, exist_ok=True)
    temporary = registry_path.with_name(registry_path.name + f".tmp-{os.getpid()}")
    write_text_lf(temporary, text)
    os.replace(temporary, registry_path)
# <<<
