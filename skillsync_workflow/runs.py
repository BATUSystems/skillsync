"""Local checkpoints and measured, offline tool benchmarks."""

import hashlib
import json
import math
import os
import shlex
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath
import re
import signal
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from fnmatch import fnmatchcase

from . import doc_open
from .common import load_yaml, read_project
from .boundary import is_link
from .project_context import load_layer_project
from . import plan_closure
from . import protocol_tokens as tokens
from . import layers as _layers
from .quality import _redact
from .selfcmd import self_argv
from .pathfmt import posix
from .fsutil import ensure_dir

STATUSES = ("PASS", "FAIL", "BLOCKED", "NOT_RUN")
MAX_RECORDS = 1000
MAX_METADATA = 2 * 1024 * 1024
MAX_NOTE = 2000
# One source of the owners of a fix: the owner of a failure record (`checkpoint --owner`, `OWNERS`) and of a proposal of the retrospective
# (`PROPOSAL_OWNERS`) differ only by `docs`, which a proposal may name and a failure record may not. A new owner is added here, once.
OWNERS = ("instruction", "skill", "hook", "route", "test", "tool")
PROPOSAL_OWNERS = OWNERS[:2] + ("docs",) + OWNERS[2:]
RETRO_QUALITY_SINCE = "2026-11-05"  # od tego dnia UTC (rekord `final`) brak retrospektywy jest liczony w `retro`
_RUN_ATTEMPT = re.compile(r"\.[0-9]+$")
# Nagłówek grupy faktów w `retro-facts*.md` (`retro-quality.md`, „Fakty”): bez liczby sygnałów z oceny oznacza, że były sygnały.
_RETRO_GROUP = re.compile(r"^## (?:correction|procedure|docs|question)[ \t]*$", re.MULTILINE)
# Nagłówek raportu oceny `retro-review*.md` z liczbą sygnałów (`retro-quality.md`, „Ocena”), w obu językach.
_RETRO_COUNT = re.compile(r"^[#* \t]*(?:" + "|".join(re.escape(text) for text in (tokens.TOKENS["retro_signals"].pl,
                          tokens.TOKENS["retro_signals"].en)) + r")[ \t]+([0-9]+)", re.MULTILINE)


def run_identity(run_id):
    """Tożsamość przebiegu: `run_id` bez końcowego `.<liczba>` (`x.2` to ten sam przebieg co `x`)."""
    return _RUN_ATTEMPT.sub("", run_id)


def _recorded_at(record):
    """`recorded_at` rekordu jako aware UTC albo None (brak, zły format, poza zakresem)."""
    try:
        moment = datetime.fromisoformat(record["recorded_at"])
        return moment.replace(tzinfo=timezone.utc) if moment.tzinfo is None else moment.astimezone(timezone.utc)
    except (KeyError, TypeError, ValueError, OverflowError, AttributeError):
        return None


def retrospective(records):
    """K9: (czas pierwszego rekordu `final` albo None, czy przed nim jest rekord `retro-quality` PASS).

    `records` to rekordy całej tożsamości (`<id>.json` i `<id>.N.json`). Używa tego miara `retro`
    (`coverage.retro.final_without_retro`: wymóg wyznacza PIERWSZY final); ostrzeżenie `checkpoint --final` ocenia retrospektywę przed
    zapisywanym rekordem (`retrospective_before`). Rekord bez poprawnego `recorded_at` nie liczy się."""
    finals = [moment for record in records if isinstance(record, dict) and record.get("final") is True
              for moment in [_recorded_at(record)] if moment is not None]
    if not finals:
        return None, False
    final_at = min(finals)
    return final_at, any(isinstance(record, dict) and record.get("step") == "retro-quality"
                         and record.get("status") == "PASS" and _recorded_at(record) is not None
                         and _recorded_at(record) < final_at for record in records)


def retrospective_before(records, moment):
    """Czy w `records` jest rekord `retro-quality` PASS z `recorded_at` wcześniejszym niż `moment` (rekord bez poprawnego `recorded_at` nie liczy się)."""
    return any(isinstance(record, dict) and record.get("step") == "retro-quality" and record.get("status") == "PASS"
               and _recorded_at(record) is not None and _recorded_at(record) < moment for record in records)


def _retro_warnings(path, run_id, records, moment):
    """Ostrzeżenia K9 dla zapisywanego rekordu `final` (zapisanego o `moment`): brak retrospektywy PASS przed TYM rekordem w tożsamości
    (z plikami siostrzanymi). Wcześniejszy `final` bez retrospektywy nie podtrzymuje ostrzeżenia, gdy retrospektywa powstała potem i przebieg
    zamknięto ponownie (`final-2`, `retro-quality.md`); miarę `coverage.retro.final_without_retro` nadal ustala pierwszy `final` (`retrospective`)."""
    identity = run_identity(run_id)
    pattern = re.compile(re.escape(identity) + r"(\.[0-9]+)?\.json")
    combined, unreadable = list(records), False
    try:
        names = sorted(os.listdir(path.parent))
    except OSError:
        names, unreadable = [], True
    for name in names:
        if name == path.name or not pattern.fullmatch(name):
            continue
        try:
            sibling = _read(path.parent / name)
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            unreadable = True
            continue
        if "benchmark" not in sibling:
            combined += sibling["checkpoints"]
    if retrospective_before(combined, moment):
        return []
    if unreadable:
        return ["retro-quality-unverified: could not read the sibling run file, so the missing retrospective "
                "is not certain"]
    return ["retro-quality-missing: run has no retro-quality PASS record before final"]


def _retro_text(path):
    """Treść zwykłego pliku retrospektywy; None dla braku, dowiązania, pliku za dużego, nieczytelnego i nie-zwykłego."""
    try:
        info = os.lstat(path)
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_METADATA:
            return None
        with open(path, encoding="utf-8-sig", errors="replace") as handle:
            return handle.read(MAX_METADATA)
    except OSError:
        return None


def _retro_had_signals(folder):
    """Czy retrospektywa w `folder` miała sygnały. Rozstrzyga pierwsze dostępne źródło: lista `signals` w `retro-signals.json`;
    liczba z nagłówka raportów `retro-review*.md` (`Retro: sygnały <s>`); nagłówek grupy w `retro-facts*.md`. Nic z tego: False."""
    try:
        listed = json.loads(_retro_text(folder / "retro-signals.json") or "")["signals"]
    except (ValueError, KeyError, TypeError, RecursionError):
        listed = None
    if isinstance(listed, list):
        return bool(listed)
    try:
        names = os.listdir(folder)
    except OSError:
        return False

    def texts(pattern):
        return [_retro_text(folder / name) or "" for name in names if fnmatchcase(name, pattern)]

    counts = [found.group(1).strip("0") for found in map(_RETRO_COUNT.search, texts("retro-review*.md")) if found]
    if counts:
        return any(counts)
    return any(_RETRO_GROUP.search(text) for text in texts("retro-facts*.md"))


def _retro_file_warnings(path, run_id):
    """K12: ostrzeżenie, gdy retrospektywa miała sygnały (`_retro_had_signals`), a w `.skillsync/runs/<run_id>/` brakuje
    `retro-signals.json` albo `retro-decisions.json`. Gdy nie da się tego rozstrzygnąć, ostrzeżenia nie ma. `path` to rekord
    przebiegu z `_store_path`; treść plików nie trafia do komunikatu."""
    folder = path.parent / run_id
    if os.path.islink(folder):
        return []
    missing = [name for name in ("retro-signals.json", "retro-decisions.json") if not os.path.isfile(folder / name)]
    if not missing or not _retro_had_signals(folder):
        return []
    return [f"retro-files-missing: the retrospective of this run had signals but .skillsync/runs/{run_id}/ has no "
            f"{' and no '.join(missing)}; write them as retro-quality.md describes"]


ID_PATTERN = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}"


def _slug(value, field="id"):
    """`value` when it is a short identifier; the error names the `field` (`--step`, `--run-id`) and the pattern."""
    if not isinstance(value, str) or not re.fullmatch(ID_PATTERN, value):
        raise ValueError(f"{field}: must be a short identifier without path separators and spaces, "
                         f"pattern {ID_PATTERN} (got: {str(value)[:40]!r})")
    return value


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("Measurement must be a number")
    try:
        value = float(value)
    except OverflowError:
        raise ValueError("Measurement must be a finite non-negative number") from None
    if not math.isfinite(value) or value < 0:
        raise ValueError("Measurement must be a finite non-negative number")
    return value


def _hash_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _is_rooted(value):
    """True for a path that does not stay relative: absolute, POSIX-rooted (`/etc/x`) and, on Windows, rooted (`\\x`)
    or with a drive (`C:x`); `Path("/etc/x").is_absolute()` alone is False on Windows."""
    text = str(value)
    if PurePath(text).is_absolute() or PurePosixPath(text).is_absolute():   # PurePath: no instance of a foreign Path class
        return True
    return os.name == "nt" and bool(PureWindowsPath(text).anchor)


def _inside(root, value, existing=True):
    path = Path(value)
    if ".." in path.parts:
        raise ValueError("Path contains traversal")
    path = path if path.is_absolute() else root / path
    resolved = path.resolve()
    if not resolved.is_relative_to(root.resolve()):
        raise ValueError("Path escapes the project")
    if existing and not resolved.is_file():
        raise ValueError("File not found: " + str(value))
    return resolved


def fingerprint(root):
    """Hash HEAD, both diffs and nonignored untracked bytes; never follow links."""
    root = Path(root).resolve()
    def git(*argv, allow_empty=False):
        result = subprocess.run(["git", "-C", str(root), *argv], capture_output=True)
        if result.returncode and not allow_empty:
            raise ValueError("Fingerprint requires an available git repository")
        return result.stdout if not result.returncode else b""
    head = git("rev-parse", "HEAD", allow_empty=True).decode().strip() or None
    git("rev-parse", "--show-toplevel")
    digest = hashlib.sha256()
    for staged in (False, True):
        command = ["diff", "--binary", "--no-ext-diff", "--no-textconv"]
        if staged:
            command.append("--cached")
        command.extend(["--", ".", ":(exclude).skillsync/**"])
        digest.update(b"staged" if staged else b"worktree")
        digest.update(git(*command))
    names = git("ls-files", "--others", "--exclude-standard", "-z").split(b"\0")
    for raw in sorted(filter(None, names)):
        name = os.fsdecode(raw)
        if Path(name).parts[0] == ".skillsync":
            continue
        path = root / name
        digest.update(raw + b"\0")
        if path.is_symlink():
            digest.update(b"link\0" + os.fsencode(os.readlink(path)))
        elif not path.resolve().is_relative_to(root):
            raise ValueError("Git file escapes the project")
        elif path.is_file():
            digest.update(_hash_file(path).encode())
        else:
            raise ValueError("Cannot read the fingerprint file")
    return {"head": head, "digest": digest.hexdigest()}


def _store_path(root, run_id):
    path = root / ".skillsync" / "runs" / (_slug(run_id, "--run-id") + ".json")
    for parent in (root / ".skillsync", path.parent, path):
        if parent.is_symlink():
            raise ValueError("The run store must not be a link")
    return path


_OWNER_SHAPE = re.compile(r"[a-z][a-z0-9-]{0,31}")
_WARNED_OWNERS = set()


def _unknown_owner(name):
    """Odczyt rekordu z właścicielem, którego ta wersja nie zna (zapisanym przez nowszy generator): ostrzeżenie raz na proces, rekord zostaje."""
    if name not in _WARNED_OWNERS:
        _WARNED_OWNERS.add(name)
        print(f"skillsync: warning: run record has unknown owner {name!r} (written by a newer generator); owner is skipped", file=sys.stderr)


def _extra_fields(record, reading=False):
    """Opcjonalne pola R2 (final, cause_key, owner, denied, inherited); wspólne dla zapisu i odczytu.

    `reading`: odczyt pliku przebiegu toleruje właściciela o kształcie nazwy spoza `OWNERS` (nowszy generator może znać więcej właścicieli); zapis i
    `retro-decide` zostają ścisłe."""
    if "final" in record and (record["final"] is not True or record.get("status") != "PASS"):
        raise ValueError("The final marker is allowed only as true with status PASS")
    if "cause_key" in record:
        key = record["cause_key"]
        if not isinstance(key, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,47}", key):
            raise ValueError("Cause key must match [a-z0-9][a-z0-9-]{0,47}")
        # Długi segment bez myślnika wygląda jak token, nie jak klucz.
        if any(len(segment) >= 32 for segment in key.split("-")):
            raise ValueError("Cause key looks like a token")
    if "owner" in record:
        if reading and isinstance(record["owner"], str) and record["owner"] not in OWNERS and _OWNER_SHAPE.fullmatch(record["owner"]):
            _unknown_owner(record["owner"])
        elif not isinstance(record["owner"], str) or record["owner"] not in OWNERS:
            raise ValueError("Owner must be one of: " + ", ".join(OWNERS))
        if "cause_key" not in record:
            raise ValueError("Owner requires a cause key")
    for name in ("denied", "inherited"):
        if name in record:
            value = record[name]
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError("Field " + name + " must be a non-negative integer")


def _unique_pairs(pairs):
    keys = [key for key, _ in pairs]
    if len(keys) != len(set(keys)):
        raise ValueError("Duplicate key in the run file")
    return dict(pairs)


def _read(path, doc=None, writing=False):
    """The record file of a run. It is opened by `doc_open` (no link is followed, the file that was checked is the file that is read): a link is
    a `ValueError`, no file is the empty record. A file that disappears between the check and the open is the empty record for a reader and an
    `OSError` for a writer (`writing`: `checkpoint` under the lock must not overwrite records it could not read). `doc` is an open handle of the
    caller (its stat is the stamp of the cache of the page)."""
    if doc is None:
        if path.is_symlink():
            raise ValueError("Run must not be a symlink")
        try:
            mode = path.lstat().st_mode
        except FileNotFoundError:
            return {"schema_version": 1, "checkpoints": []}
        # Przed otwarciem: FIFO lub urządzenie zawiesiłoby odczyt.
        if not stat.S_ISREG(mode):
            raise ValueError("Run is not a regular file")
        try:
            doc = doc_open.open_doc(path.parent, path)
        except FileNotFoundError:
            if writing:
                raise
            return {"schema_version": 1, "checkpoints": []}
        except OSError as error:
            if path.is_symlink() or not path.is_file():
                raise ValueError("Run must not be a symlink or another kind of file") from None
            raise error
    with doc:
        if doc.info.st_size > MAX_METADATA:
            raise ValueError("Metadata limit exceeded")
        raw = doc.read(MAX_METADATA + 1)
    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs)
    except RecursionError:
        raise ValueError("Run is nested too deeply") from None
    if not isinstance(data, dict) or data.get("schema_version") != 1 or not isinstance(data.get("checkpoints"), list):
        raise ValueError("Unsupported run schema")
    if len(data["checkpoints"]) > MAX_RECORDS:
        raise ValueError("Record limit exceeded")
    for record in data["checkpoints"]:
        if not isinstance(record, dict):
            raise ValueError("Invalid checkpoint record")
        _slug(record.get("step"), "step (checkpoint record)")
        if record.get("status") not in STATUSES or not isinstance(record.get("next"), str):
            raise ValueError("Invalid status or next step")
        if len(record["next"]) > 2000 or not isinstance(record.get("recorded_at"), str):
            raise ValueError("Invalid checkpoint metadata")
        try:
            datetime.fromisoformat(record["recorded_at"])
        except ValueError:
            raise ValueError("Invalid checkpoint date") from None
        if not isinstance(record.get("provenance"), str):
            raise ValueError("Missing measurement source")
        if "sources_digest" in record and not re.fullmatch(r"[0-9a-f]{64}", str(record["sources_digest"])):
            raise ValueError("Invalid sources fingerprint")
        cause = record.get("cause")
        if cause is not None and (not isinstance(cause, str) or len(cause) > 500):
            raise ValueError("Invalid cause")
        attempt = record.get("attempt")
        if isinstance(attempt, bool) or not isinstance(attempt, int) or attempt < 1:
            raise ValueError("Invalid attempt number")
        for key in ("cost", "duration_seconds"):
            if key not in record:
                raise ValueError("Missing measurement field")
            if record[key] is not None:
                record[key] = _number(record[key])
        if "cost_unit" in record and not re.fullmatch(r"[A-Z]{3}", str(record["cost_unit"])):
            raise ValueError("Cost unit must be a three-letter currency code")
        _extra_fields(record, reading=True)
        state = record.get("fingerprint")
        if not isinstance(state, dict) or not re.fullmatch(r"[0-9a-f]{64}", str(state.get("digest", ""))):
            raise ValueError("Invalid fingerprint")
        if state.get("head") is not None and not re.fullmatch(r"[0-9a-f]{40,64}", str(state["head"])):
            raise ValueError("Invalid HEAD")
        evidence = record.get("evidence")
        if not isinstance(evidence, list) or (record["status"] == "PASS" and not evidence):
            raise ValueError("Invalid checkpoint evidence")
        for item in evidence:
            if not isinstance(item, dict) or not isinstance(item.get("path"), str):
                raise ValueError("Invalid evidence")
            if "\x00" in item["path"]:
                raise ValueError("Invalid evidence path")
            if _is_rooted(item["path"]) or ".." in Path(item["path"]).parts:
                raise ValueError("Invalid evidence path")
            if not re.fullmatch(r"[0-9a-f]{64}", str(item.get("sha256", ""))):
                raise ValueError("Invalid evidence hash")
    if "benchmark" in data:
        if data["checkpoints"]:
            raise ValueError("Benchmark file must not contain checkpoints")
        bench = data["benchmark"]
        if not isinstance(bench, dict) or not isinstance(bench.get("cases"), list):
            raise ValueError("Invalid benchmark record")
        for case in bench["cases"]:
            if not isinstance(case, dict) or case.get("status") not in STATUSES:
                raise ValueError("Invalid benchmark result")
            if "duration_seconds" in case:
                case["duration_seconds"] = _number(case["duration_seconds"])
    return data


def _payload(data):
    payload = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)
    if len(payload.encode()) > MAX_METADATA:
        raise ValueError("Metadata limit exceeded")
    return payload


def _write(path, data):
    payload = _payload(data)
    ensure_dir(path.parent)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(payload + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        from .locks import retry_transient   # Windows: the observer of `dashboard serve` may have the record open for an instant
        retry_transient(lambda: os.replace(temporary, path))
    finally:
        if temporary and temporary.exists():
            temporary.unlink()


def _emit(args, result):
    def clean(value):
        if isinstance(value, str):
            return _redact(value)
        if isinstance(value, dict):
            return {key: clean(item) for key, item in value.items()}
        if isinstance(value, list):
            return [clean(item) for item in value]
        return value
    result = clean(result)
    # Suma pomiarów poza zakresem float to błąd, nie `Infinity` (niepoprawny JSON) przy exit 0.
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    else:
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))


def _sources(root, layers=None, manifest_file=None):
    """Skrót źródeł instrukcji workflow projektu: pliki projektu i aktywnych warstw (`LayerSet`, K1).

    Dozwolone położenia: projekt, korzeń każdej aktywnej warstwy i pamięć kompozytów skilli (wpisy
    kompozytu to dowiązania do plików warstw). Pliki warstw czytane przez `layer_files` (bez dowiązań, D73)."""
    _, manifest, layerset = load_layer_project(root, layers, manifest_file=manifest_file)
    allowed = [Path(root).resolve()] + [Path(os.path.realpath(path)) for path in layerset.roots]
    composed = Path(os.path.realpath(_layers.composed_root()))

    def inside(path, composite=False):
        return any(path.is_relative_to(base) for base in allowed) or (composite and path.is_relative_to(composed))

    digest = hashlib.sha256()
    sources = [root / ".github/.skillsync.yaml", root / "AGENTS.md", root / "CLAUDE.md",
               root / ".github/copilot-instructions.md", root / ".codex/skillsync-instructions.md"]
    sources.extend(path for _layer, path in layerset.providers("codex.yaml"))  # each layer's own file, no links
    for layer in layerset.layers:
        for directory in ("workflow", "instructions", "agents"):
            sources.extend(layer.root / directory / rel for rel in _layers.layer_files(layer, directory)
                           if Path(rel).suffix in (".md", ".yaml", ".json", ".toml"))
        for skill in manifest.get("skills", []):
            if isinstance(skill, str) and re.fullmatch(r"[A-Za-z0-9_-]+", skill):
                sources.extend(layer.root / "skills" / skill / rel for rel in _layers.layer_files(layer, f"skills/{skill}")
                               if Path(rel).suffix in (".md", ".yaml", ".json"))
    # Installed adapters are the canonical expanded skill set (tags, wildcards, companions).
    for adapter in (".agents/skills", ".github/skills", ".claude/skills"):
        directory = root / adapter
        if directory.exists():
            for skill in directory.iterdir():
                actual = skill.resolve()
                if not inside(actual, composite=True):
                    raise ValueError("Installed skill escapes the project, layers or composite")
                if actual.is_dir():
                    sources.extend(p for p in actual.rglob("*") if p.is_file() and "__pycache__" not in p.parts)
    for source in sorted(set(sources)):
        digest.update(str(source).encode())
        if source.exists():
            resolved = source.resolve()
            if not inside(resolved):
                if resolved.is_relative_to(composed):
                    # Zwykły plik w kompozycie skilla (przed adopcją, K4): BLOCKED z instrukcją, plik zostaje.
                    raise ValueError(f"File {resolved} in the skill composite does not belong to any layer yet; "
                                     "run `skillsync link` (adoption into the owner layer) and retry")
                raise ValueError("Instruction source escapes the layers or project")
            digest.update(_hash_file(source).encode())
        else:
            digest.update(b"missing")
    return digest.hexdigest()


def _note_text(note):
    """The note of `--note` as one masked line; BLOCKED when it is empty or over the limit."""
    if len(note) > MAX_NOTE:
        raise ValueError(f"--note exceeds the limit of {MAX_NOTE} characters")
    # NUL is dropped first: the readers drop it, so a secret split by it must not be glued together after the masking
    text = _redact(re.sub(r"[\r\n]+", " ", _redact(note.replace("\x00", "")))).strip()
    if not text.strip("; "):
        raise ValueError("--note is empty")
    return text


def _note_path(root, run_id):
    """`.skillsync/runs/<run-id>/checkpoints.md`; BLOCKED when the directory or the file is a link or of another kind."""
    path = root / ".skillsync" / "runs" / run_id / "checkpoints.md"
    for item, expected in ((path.parent, stat.S_ISDIR), (path, stat.S_ISREG)):
        try:
            mode = item.lstat().st_mode
        except (FileNotFoundError, NotADirectoryError):
            continue
        if is_link(item) or not expected(mode):   # a junction too: on Windows `lstat` calls it a directory
            raise ValueError(f"--note: {item.relative_to(root).as_posix()} is a link or not a "
                             f"{'directory' if expected is stat.S_ISDIR else 'regular file'}; nothing was written")
    return path


def _after_note(moment, path):
    """The time of the record written after the note: strictly after the time of the file, also with a coarse clock (a record wins over
    the lines only when it is newer than the file). A file far in the future is left alone."""
    try:
        written = path.stat().st_mtime
    except OSError:
        return moment
    if not 0 <= written - moment.timestamp() < 2:
        return moment
    return datetime.fromtimestamp(written, timezone.utc) + timedelta(milliseconds=1)


def checkpoint(args):
    root, _ = read_project(args.path, getattr(args, "manifest", None))
    path = _store_path(Path(root).resolve(), args.run_id)
    ensure_dir(path.parent)
    lock = path.with_suffix(".lock")
    try:
        lock.mkdir()
    except FileExistsError:
        raise ValueError("Run is locked by another write; after a crash check the lock owner") from None
    try:
        return _checkpoint_locked(args)
    finally:
        lock.rmdir()


def _announce_plan_closure(root, manifest, closure):
    """Komunikat (stderr) po zapisie linii zamknięcia: co zmieniono i czy plan trzeba zacommitować."""
    if closure["action"] == "none":
        return
    from .specs import specs_info
    verb = "added" if closure["action"] == "added" else "refreshed"
    local = specs_info(root, manifest)["tracked"] is False
    hint = "local plan (specs.tracked: false), the line will not reach git" if local else "commit it"
    print(_redact(f"skillsync: {verb} the {tokens.names('closure')[0]} line in {closure['path']}; {hint}"), file=sys.stderr)


def _stamp_plan_under_lock(root, run_id, head, day):
    """`stamp_plan_closure` pod blokadą zapisów planów (`.skillsync/locks/plan-status.lock`, wspólną z `plan …` i przyciskami strony).
    Zajęta albo niedostępna blokada to ostrzeżenie `plan-closure:`; rekord `final` i kod wyjścia zostają."""
    from .status import _lock_module, plan_status_lock   # lazy: only a closing record stamps a plan
    server = _lock_module()
    try:
        with plan_status_lock(root):
            return plan_closure.stamp_plan_closure(root, run_id, head, day)
    except server.LockUnavailable:
        reason = "the filesystem does not support locks (.skillsync/locks)"
    except server.LockTimeout:
        reason = "plans are being changed by another write (.skillsync/locks/plan-status.lock); repeat `--final`"
    except (OSError, ValueError) as error:
        reason = f"plan lock unavailable: {error}"
    return {"path": None, "action": "none"}, [f"plan-closure: {reason}; the `{tokens.names('closure')[0]}` line was not written"]


def _register_plan(root, args, data):
    """`checkpoint --plan PATH` (`--replace-plan`): puts the key `plan` into the run record held by the caller (written once, under the same lock).
    The file is only read (`test_gate.validate_plan_file`); a bad path or another path without `--replace-plan` is a refusal and nothing is written."""
    replace = getattr(args, "replace_plan", False)
    value = getattr(args, "plan", None)
    if value is None:
        if replace:
            raise ValueError("--replace-plan needs --plan")
        return
    from .testing import test_gate
    path, _text = test_gate.validate_plan_file(value, args.run_id)
    registered = test_gate.registered_plan(root, args.run_id, data)
    if registered == path.as_posix():
        return
    if registered is not None and not replace:
        raise ValueError(f"--plan: run {args.run_id} already has the plan {registered}; --replace-plan changes it")
    data["plan"] = {"path": path.as_posix(), "registered_at": datetime.now(timezone.utc).isoformat()}


def _spec_warnings(root, run_id, data):
    """At the closing: the spec of every plan of the run that is still `draft` (`spec-not-implemented`) or cannot be read (`spec-unreadable`);
    a plan registered outside the project has its spec below its own plan repository. Read only, never blocking (CORE-2120-SPEC-DRAFT-DOCTOR)."""
    from . import plan_text
    from .testing import test_gate
    warnings = []
    for name, text, path in test_gate.plan_files_for_run(root, run_id, data):
        external = name.startswith("external:")
        label = name if external else f"docs/plans/{name}"
        warnings += plan_text.spec_status_findings(Path(path).parent.parent.parent if external else root, label, text, closing=True)
    return warnings


def _external_closure_warnings(root, run_id, data, closure, warnings):
    """With a plan registered outside the project the closing says so instead of `no plan for run`; the file outside is never written."""
    from .testing import test_gate
    registered = test_gate.registered_plan(root, run_id, data)
    if registered is None or closure.get("path"):
        return warnings
    text = (f"plan-closure: the plan of run {run_id} lies outside the project ({Path(registered).name}); "
            f"the {tokens.names('closure')[0]} line was not written")
    return [text if warning.startswith("plan-closure: no plan for run") else warning for warning in warnings]


def _checkpoint_locked(args):
    root, manifest = read_project(args.path, getattr(args, "manifest", None))
    root = Path(root).resolve()
    path = _store_path(root, args.run_id)
    data = _read(path, writing=True)
    if "benchmark" in data:
        raise ValueError("Benchmark file does not accept checkpoints")
    if len(data["checkpoints"]) >= MAX_RECORDS:
        raise ValueError("Checkpoint limit exceeded")
    _register_plan(root, args, data)
    evidence = []
    for name in args.evidence or []:
        try:
            item = _inside(root, name)
        except ValueError as error:
            reason = str(error) if name in str(error) else f"{error}: {name}"
            raise ValueError(f"{reason} (--evidence expects a file path in the project, not a description)") from None
        evidence.append({"path": item.relative_to(root).as_posix(), "sha256": _hash_file(item)})
    if args.status == "PASS" and not evidence:
        raise ValueError("PASS requires a file with real evidence; a declaration alone is not enough")
    if args.status == "PASS":   # the gate of the test steps (180-A): a `[T]` step needs the events file of a passing `skillsync test-run`
        from .testing import test_gate
        step_id = _slug(args.step, "--step")
        if step_id in test_gate.test_steps_of_run(root, args.run_id, data) and not getattr(args, "no_tests", None):
            problem = test_gate.evidence_problem(root, args.run_id, step_id, [item["path"] for item in evidence])
            if problem:
                raise ValueError(problem)
    if len(args.next) > 2000 or len(args.cause or "") > 500:
        raise ValueError("Description exceeds the metadata limit")
    note = getattr(args, "note", None)
    note_path = None
    if note is not None:
        note = _note_text(note)
        note_path = _note_path(root, args.run_id)
    record = {"step": _slug(args.step, "--step"), "status": args.status, "evidence": evidence,
              "next": _redact(args.next), "fingerprint": fingerprint(root), "sources_digest": _sources(root, getattr(args, "layers", None), getattr(args, "manifest", None)),
              "recorded_at": datetime.now(timezone.utc).isoformat(),
              "duration_seconds": None if args.duration is None else _number(args.duration),
              "cost": None if args.cost is None else _number(args.cost),
              "cost_unit": getattr(args, "cost_unit", "USD"),
              "attempt": args.attempt, "cause": _redact(args.cause) if args.cause else None,
              "provenance": "operator-recorded; evidence content is not automatically validated"}
    # Pola opcjonalne tylko, gdy podane; brak flagi = brak pola.
    if getattr(args, "no_tests", None):   # the waiver of the gate of a test step: a decision for a human at the closing (`needsHuman: tests`, `doctor`)
        record["no_tests"] = _redact(args.no_tests)[:500]
    for name in ("denied", "inherited", "cause_key", "owner"):
        if getattr(args, name, None) is not None:
            record[name] = getattr(args, name)
    if getattr(args, "final", False):
        record["final"] = True
    _extra_fields(record)
    if args.attempt < 1:
        raise ValueError("Attempt number must be positive")
    if not re.fullmatch(r"[A-Z]{3}", record["cost_unit"]):
        raise ValueError("Cost unit must be a three-letter currency code")
    data.update({"run_id": args.run_id, "project": posix(root)})
    data["checkpoints"].append(record)
    written = False
    if note is not None:
        # every check first (the size of the record file too), then the line, then the time of the record: it is newer than the log
        record["recorded_at"] = "9999-12-31T23:59:59.999999+00:00"   # the longest form, only for the size check
        _payload(data)
        from . import plan_fresh   # lazy: it reads the log with the parser of the status page, a heavy import
        written, note_warnings = plan_fresh.append_note(note_path, note, record["step"], record["status"])
        moment = datetime.now(timezone.utc)
        record["recorded_at"] = (_after_note(moment, note_path) if written else moment).isoformat()
        for item in evidence if written else ():   # evidence that is the log itself: the hash of the file with the new line
            target = root / item["path"]
            try:
                if os.path.samefile(target, note_path):
                    item["sha256"] = _hash_file(target)
            except OSError:
                pass
        for warning in note_warnings:
            print(f"skillsync: warning: {warning}", file=sys.stderr)
    try:
        warnings = _write_warnings(data["checkpoints"], record["step"], record.get("final") is True)
        if args.status == "PASS":   # said at every PASS (the closing included): without a plan the gate above checked nothing
            from .testing import test_gate
            reason = test_gate.unapplied_reason(root, args.run_id, data)
            warnings += [reason] if reason else []
            ambiguous = test_gate.ambiguity_reason(root, args.run_id, data)
            warnings += [ambiguous] if ambiguous else []
        if record.get("final") is True:
            warnings += _retro_warnings(path, args.run_id, data["checkpoints"], _recorded_at(record) or datetime.now(timezone.utc))
            warnings += _retro_file_warnings(path, args.run_id)
            from .testing import test_gate   # a test step closed without a run: not blocking, but said at the closing of the run
            warnings += [reason for _plan, reason in test_gate.plan_findings(root, only_run=args.run_id, record=data)]
            warnings += _spec_warnings(root, args.run_id, data)
        _write(path, data)
    except Exception:
        if written:
            print(f"skillsync: warning: the line was appended to .skillsync/runs/{args.run_id}/checkpoints.md but the checkpoint "
                  "record was not saved", file=sys.stderr)
        raise
    result = {"status": args.status, "checkpoint": posix(path), "record": record}
    if record.get("final") is True:   # po zapisie rekordu: `fingerprint` opisuje stan sprzed zmiany planu, a błąd planu niczego nie cofa
        closure, closure_warnings = _stamp_plan_under_lock(root, args.run_id, record["fingerprint"]["head"], record["recorded_at"][:10])
        result["planClosure"] = closure
        warnings += _external_closure_warnings(root, args.run_id, data, closure, closure_warnings)
        _announce_plan_closure(root, manifest, closure)
    if warnings:
        result["warnings"] = warnings
    _emit(args, result)
    if note is None and not record.get("final"):
        from . import plan_fresh   # lazy, as above
        plan_fresh.note_hint(root, args.run_id)
    return 0


def resume(args):
    root, _ = read_project(args.path, getattr(args, "manifest", None))
    root = Path(root).resolve()
    data = _read(_store_path(root, args.run_id))
    if not data["checkpoints"]:
        raise ValueError("No checkpoint to resume")
    last = data["checkpoints"][-1]
    stale = []
    if last["fingerprint"] != fingerprint(root):
        stale.append("HEAD or the staged/unstaged/untracked project state changed")
    if last.get("sources_digest") != _sources(root, getattr(args, "layers", None), getattr(args, "manifest", None)):
        stale.append("Workflow configuration or instruction sources changed")
    for item in last["evidence"]:
        try:
            actual = _hash_file(_inside(root, item["path"]))
        except (ValueError, OSError):
            actual = None
        if actual != item["sha256"]:
            stale.append("Evidence changed or unavailable: " + item["path"])
    incomplete = last["status"] != "PASS"
    reasons = list(stale)
    if incomplete:
        reasons.append("Previous step was not passed: " + last["status"])
    result = {"run_id": args.run_id, "status": "BLOCKED" if stale or incomplete else "PASS",
              "previous_status": last["status"],
              "stale": bool(stale), "reasons": reasons, "step": last["step"],
              "next": "Run the missing verification and save a new checkpoint. " + last["next"] if stale or incomplete else last["next"]}
    _emit(args, result)
    return 2 if stale or incomplete else 0


def _label(record):
    """Etykieta przyczyny rekordu: tekst po strip, a gdy pusty, klucz; inaczej None."""
    cause = record.get("cause")
    if isinstance(cause, str) and cause.strip():
        return cause.strip()
    key = record.get("cause_key")
    return key if isinstance(key, str) and key else None


def _is_problem(record, repeat):
    """Rekord problemu: FAIL/BLOCKED/NOT_RUN, powtórzenie kroku albo attempt > 1 (wspólne dla klas i `retro`)."""
    return repeat or record["status"] in ("FAIL", "BLOCKED", "NOT_RUN") or record["attempt"] > 1


def read_run_records(root, run_id):
    """Public read of the records of one run (`.skillsync/runs/<run-id>.json`), in the order they were written.

    Same refusals as `checkpoint` and `resume` (a link or a non-regular file is a `ValueError`); no file is an empty list."""
    return _read(_store_path(Path(root).resolve(), run_id))["checkpoints"]


def step_failures(records, step):
    """Failure counters of one step of a run, with the same notion of a problem as `_classify_run` (`_is_problem`).

    Returns `{"records", "failures", "cause_key", "last_status", "passed"}`: `failures` counts the problem records of the step
    (a record that is not the first record of the step counts as a repeat), `cause_key` is the key of the last problem record
    that has one, `passed` says that the step has a PASS record."""
    result = {"records": 0, "failures": 0, "cause_key": None, "last_status": None, "passed": False}
    for record in records:
        if record["step"] != step:
            continue
        repeat = result["records"] > 0
        result["records"] += 1
        result["last_status"] = record["status"]
        result["passed"] = result["passed"] or record["status"] == "PASS"
        if _is_problem(record, repeat):
            result["failures"] += 1
            key = record.get("cause_key")
            if isinstance(key, str) and key:
                result["cause_key"] = key
    return result


def _write_warnings(records, current, final):
    """Ostrzeżenia dla zapisu: zaliczony krok, który `_classify_run` uzna za niewyjaśniony. Rekord `--final` obejmuje wszystkie kroki."""
    _, steps = _classify_run(None, records)
    warnings = []
    for name, step in steps.items():
        if (not final and name != current) or not step["problem"] or step["last_status"] != "PASS" or step["explained"]:
            continue
        if step["reused"]:
            reason = "the PASS evidence is the same as at the failure"
            fix = "new evidence" if step["labels"] else "new evidence and --cause or --cause-key"
        else:
            reason = "problem without a cause"
            fix = "--cause or --cause-key"
        warnings.append(f"Step '{name}': {reason}, so a run finished this way will get the class unexplained; "
                        f"add a record of this step with {fix}")
    return warnings


def _classify_run(ident, records):
    """Klasyfikacja jednego przebiegu; zwraca (pozycja, kroki) dla `_classify` i `retro`.

    Krok: {"records", "problem", "labels", "explained", "last_status"}. Rekord problemu to FAIL/BLOCKED/NOT_RUN,
    powtórzenie kroku albo attempt > 1; przyczyna kroku wystarcza na poziomie kroku."""
    steps = {}
    repeated = failed = not_run = 0
    for record in records:
        step = steps.get(record["step"])
        repeat = step is not None
        if step is None:
            step = steps[record["step"]] = {"records": [], "problem": False, "labels": set(),
                                            "explained": False, "last_status": None, "reused": False,
                                            "_seen": set()}
        problem = _is_problem(record, repeat)
        repeated += repeat
        failed += record["status"] in ("FAIL", "BLOCKED")
        not_run += record["status"] == "NOT_RUN"
        # Końcowy PASS z dowodami bajtowo równymi dowodom wcześniejszych rekordów innych niż PASS nie dowodzi odzysku.
        step["reused"] = (record["status"] == "PASS" and bool(record["evidence"]) and
                          {item["sha256"] for item in record["evidence"]} <= step["_seen"])
        if problem and record["status"] != "PASS":
            step["_seen"].update(item["sha256"] for item in record["evidence"])
        step["records"].append(record)
        step["last_status"] = record["status"]
        if problem:
            step["problem"] = True
            label = _label(record)
            if label is not None:
                step["labels"].add(label)
    for step in steps.values():
        step["labels"] = sorted(step["labels"])
        step["explained"] = bool(step["labels"]) and not step["reused"]
        del step["_seen"]
    causes = sorted({label for step in steps.values() for label in step["labels"]})
    complete = bool(records) and all(record.get("duration_seconds") is not None for record in records)
    final = records[-1]["status"] if records else None
    problems = [step for step in steps.values() if step["problem"]]
    if not records:
        kind = "no_data"
    elif any(step["last_status"] != "PASS" for step in steps.values()) or records[-1].get("final") is not True:
        kind = "incomplete"
    elif any(not step["explained"] for step in problems):
        kind = "unexplained"
    else:
        kind = "recovery" if problems else "clean"
    item = {"id": ident, "class": kind, "steps": len(steps), "repeated_steps": repeated,
            "failed_records": failed, "not_run_records": not_run, "final_status": final,
            "duration_seconds": sum(r["duration_seconds"] for r in records) if complete else None,
            "causes": causes, "_cost": bool(records) and all(r.get("cost") is not None for r in records)}
    return item, steps


def _classify(runs, skipped, empty_dirs=(), symlinks=0, invalid_dirs=0):
    """Deterministic classification from recorded checkpoints only; no causal claims.

    `runs` to lista (id, dane przebiegu); `empty_dirs` to id katalogów bez przypisanego pliku (no_data)."""
    items = [_classify_run(ident, run["checkpoints"])[0] for ident, run in runs]
    items.extend(_classify_run(ident, [])[0] for ident in empty_dirs)
    clean = sorted(item["duration_seconds"] for item in items
                   if item["class"] == "clean" and item["duration_seconds"] is not None)
    baseline = None
    if clean:
        mid = len(clean) // 2
        baseline = clean[mid] if len(clean) % 2 else (clean[mid - 1] + clean[mid]) / 2
    ranking = {}
    for item in items:
        if item["class"] != "recovery":
            continue
        excess = None
        if baseline is not None and item["duration_seconds"] is not None:
            excess = max(0, item["duration_seconds"] - baseline) / len(item["causes"])
        for cause in item["causes"]:
            entry = ranking.setdefault(cause, {"cause": cause, "runs": 0, "runs_with_excess": 0,
                                                    "excess_seconds": None})
            entry["runs"] += 1
            if excess is not None:
                entry["runs_with_excess"] += 1
                entry["excess_seconds"] = (entry["excess_seconds"] or 0) + excess
    ordered = sorted(ranking.values(), key=lambda e: (e["excess_seconds"] is None,
                     -(e["excess_seconds"] or 0), -e["runs"], e["cause"]))
    coverage = {"runs": len(items),
                "with_complete_durations": sum(item["duration_seconds"] is not None for item in items),
                "with_cost": sum(item.pop("_cost") for item in items),
                "with_causes": sum(bool(item["causes"]) for item in items),
                "benchmark_runs_skipped": skipped,
                "no_data": sum(item["class"] == "no_data" for item in items),
                "symlinks_skipped": symlinks, "invalid_dirs": invalid_dirs}
    return {"runs": items, "baseline_seconds": baseline, "cause_ranking": ordered, "coverage": coverage,
            "notes": "Recorded measurements only; the classification does not determine causes or savings."}


def _run_id(path):
    """Id przebiegu z nazwy pliku; nazwa niezgodna z `_slug` nie trafia do wyjścia, tylko jej skrót."""
    try:
        return _slug(path.stem)
    except ValueError:
        return "invalid-name:" + hashlib.sha256(os.fsencode(path.name)).hexdigest()[:12]


def _scan_dirs(directory):
    """Katalogi magazynu: (poprawne nazwy posortowane, nazwy dowiązań, nazwy katalogów o złej nazwie).

    Pomija `*.json` i `*.lock`; dowiązania-katalogi nie są czytane."""
    names, symlinks, invalid = [], [], []
    for entry in sorted(directory.iterdir()):
        if entry.name.endswith((".json", ".lock")):
            continue
        if entry.is_symlink():
            symlinks.append(entry.name)
        elif entry.is_dir():
            try:
                names.append(_slug(entry.name))
            except ValueError:
                invalid.append(entry.name)
    return names, symlinks, invalid


def _owner_dir(stem, names):
    """Katalog o najdłuższej nazwie D, gdzie stem == D albo zaczyna się od `D.`; inaczej None."""
    matching = [name for name in names if stem == name or stem.startswith(name + ".")]
    return max(matching, key=len) if matching else None


def _empty_dirs(directory, stems):
    """Katalogi bez przypisanego pliku: (id posortowane, liczba dowiązań, liczba katalogów o złej nazwie).

    Plik `<stem>.json` należy do katalogu o najdłuższej nazwie D, gdzie stem == D albo zaczyna się od `D.`."""
    names, symlinks, invalid = _scan_dirs(directory)
    owned = {_owner_dir(stem, names) for stem in stems}
    return [name for name in names if name not in owned], len(symlinks), len(invalid)


def metrics(args):
    root, _ = read_project(args.path)
    directory = _store_path(Path(root).resolve(), "metrics").parent
    runs, ids, stems = [], [], []
    if directory.exists() and not directory.is_dir():
        raise ValueError("The run store is not a directory")
    if directory.exists():
        for path in sorted(directory.glob("*.json")):
            if path.is_symlink():
                raise ValueError("Run is a symlink")
            runs.append(_read(path))
            ids.append(_run_id(path))
            stems.append(path.stem)
    all_runs = runs
    benchmarks = [run["benchmark"] for run in runs if "benchmark" in run]
    named = [(ident, run) for ident, run in zip(ids, runs) if "benchmark" not in run]
    runs = [run for run in runs if "benchmark" not in run]
    classified = None
    if getattr(args, "classify", False):
        owners = [stem for stem, run in zip(stems, all_runs) if "benchmark" not in run]
        extra = _empty_dirs(directory, owners) if directory.is_dir() else ([], 0, 0)
        classified = _classify(named, len(benchmarks), *extra)
    records = [record for run in runs for record in run["checkpoints"]]
    costs = [record["cost"] for record in records if record.get("cost") is not None]
    cost_totals = {}
    for record in records:
        if record.get("cost") is not None:
            unit = record.get("cost_unit", "unspecified")
            cost_totals[unit] = cost_totals.get(unit, 0) + record["cost"]
    durations = [record["duration_seconds"] for record in records
                 if record.get("duration_seconds") is not None]
    causes = {}
    repeat_steps = 0
    for run in runs:
        seen = set()
        for record in run["checkpoints"]:
            if record["step"] in seen:
                repeat_steps += 1
                cause = record.get("cause") or "unknown"
                causes[cause] = causes.get(cause, 0) + 1
            seen.add(record["step"])
    result = {"runs": len(runs), "checkpoints": len(records), "cost_known_total": cost_totals.get("USD", 0),
              "cost_known_total_unit": "USD", "cost_totals_by_unit": cost_totals,
              "offline_benchmark_runs": len(benchmarks),
              "offline_benchmark_case_seconds": sum(case.get("duration_seconds", 0)
                                                     for run in benchmarks for case in run["cases"]),
              "cost_unknown_count": len(records) - len(costs),
              "duration_known_seconds": sum(durations),
              "duration_unknown_count": len(records) - len(durations),
              "repeated_step_records": repeat_steps, "operator_reported_causes": causes,
              "interpretation": "Recorded measurements only; repeated steps do not establish causality or savings."}
    if classified is not None:
        result["classification"] = classified
    _emit(args, result)
    return 0


def _suite(path):
    import yaml
    path = Path(path)
    if path.stat().st_size > MAX_METADATA:
        raise ValueError("Suite exceeds the size limit")
    data = load_yaml(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("cases"), list) or not data["cases"]:
        raise ValueError("Suite requires a non-empty cases list")
    if len(data["cases"]) > 100:
        raise ValueError("Suite exceeds 100 cases")
    return data


def _terminate(proc, windows_backend=None):
    """Terminate the benchmark tree and reap its leader with bounded waits."""
    if os.name == "posix":
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    else:
        if not windows_backend:
            raise ValueError("No backend to terminate the process tree")
        try:
            subprocess.run([windows_backend, "/PID", str(proc.pid), "/T", "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            proc.kill()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            raise ValueError("Failed to terminate the benchmark process") from None


def benchmark(args):
    root, _ = read_project(args.path)
    suite = _suite(args.suite)
    planned = []
    ids = set()
    for case in suite["cases"]:
        if not isinstance(case, dict):
            raise ValueError("Case must be a map")
        ident = _slug(case.get("id"))
        if ident in ids:
            raise ValueError("Duplicate case identifier")
        ids.add(ident)
        argv = case.get("argv")
        if not isinstance(argv, list) or not argv or not all(isinstance(a, str) for a in argv):
            raise ValueError("Case requires an argv list without a shell")
        if not isinstance(case.get("cwd", "."), str):
            raise ValueError("cwd must be a text path")
        if not isinstance(case.get("expected_exit", 0), int) or not isinstance(case.get("expected_output", ""), str):
            raise ValueError("expected_exit must be a number, expected_output a string")
        timeout = _number(case.get("timeout", 30))
        if timeout <= 0 or timeout > 300:
            raise ValueError("Timeout must be within (0, 300]")
        fixture = case.get("fixture", {})
        if not isinstance(fixture, dict) or len(fixture) > 100:
            raise ValueError("Invalid fixture")
        for name, content in fixture.items():
            if not isinstance(name, str) or _is_rooted(name) or ".." in Path(name).parts:
                raise ValueError("Fixture escapes the isolated directory")
            if not isinstance(content, str) or len(content.encode()) > MAX_METADATA:
                raise ValueError("Invalid fixture content")
        planned.append((case, timeout))
    results = []
    for case, timeout in planned:
        result = {"id": case["id"], "status": "NOT_RUN"}
        if args.run:
            windows_backend = shutil.which("taskkill") if os.name == "nt" else None
            if os.name != "posix" and not windows_backend:
                result.update({"status": "BLOCKED", "reason": "Process-tree termination backend unavailable"})
                results.append(result)
                continue
            with tempfile.TemporaryDirectory(prefix="skillsync-benchmark-") as temporary:
                fixture_root = Path(temporary)
                self_cmd = self_argv()
                replacements = {"{project}": temporary, "{python}": sys.executable}
                def replace(value):
                    # `{python} {skillsync}` and a bare `{skillsync}` in text become the whole self command.
                    value = value.replace("{python} {skillsync}", shlex.join(self_cmd))
                    value = value.replace("{skillsync}", shlex.join(self_cmd))
                    for key, target in replacements.items():
                        value = value.replace(key, target)
                    return value
                def expand(items):
                    # List forms: the pair `{python}`, `{skillsync}` and a lone `{skillsync}` become argv elements.
                    out, index = [], 0
                    while index < len(items):
                        if items[index] == "{python}" and index + 1 < len(items) and items[index + 1] == "{skillsync}":
                            out += self_cmd
                            index += 2
                        elif items[index] == "{skillsync}":
                            out += self_cmd
                            index += 1
                        else:
                            out.append(replace(items[index]))
                            index += 1
                    return out
                for name, content in case.get("fixture", {}).items():
                    target = _inside(fixture_root, name, existing=False)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(content, encoding="utf-8", newline="")
                cwd = _inside(fixture_root, replace(case.get("cwd", ".")), existing=False)
                if not cwd.is_dir():
                    raise ValueError("benchmark cwd must exist in the fixture")
                argv = expand(case["argv"])
                started = time.monotonic()
                with tempfile.TemporaryFile() as output:
                    try:
                        proc = subprocess.Popen(argv, cwd=cwd, stdout=output, stderr=subprocess.STDOUT,
                                                start_new_session=(os.name == "posix"))
                    except OSError:
                        result.update({"status": "BLOCKED", "reason": "Executable unavailable",
                                       "duration_seconds": time.monotonic() - started})
                        results.append(result)
                        continue
                    timed_out = False
                    try:
                        proc.wait(timeout=timeout)
                    except subprocess.TimeoutExpired:
                        timed_out = True
                    finally:
                        # Covers timeout, cancellation and successful leaders with background children.
                        _terminate(proc, windows_backend)
                    output.seek(0)
                    raw = output.read(MAX_METADATA + 1)
                overflow = len(raw) > MAX_METADATA
                matches = case.get("expected_output", "") in raw.decode("utf-8", errors="replace")
                passed = not timed_out and not overflow and matches and proc.returncode == case.get("expected_exit", 0)
                result.update({"status": "BLOCKED" if timed_out else ("PASS" if passed else "FAIL"), "exit_code": proc.returncode,
                               "duration_seconds": time.monotonic() - started,
                               "timeout": timed_out, "output_overflow": overflow,
                               "output_sha256": hashlib.sha256(raw).hexdigest(), "output_matches": matches})
        results.append(result)
    result = {"kind": "offline-local-tool-benchmark", "model_scores": None,
              "status": "NOT_RUN" if not args.run else ("BLOCKED" if any(c["status"] == "BLOCKED" for c in results)
                         else ("PASS" if all(c["status"] == "PASS" for c in results) else "FAIL")),
              "suite_sha256": _hash_file(Path(args.suite)), "cases": results,
              "cost": None, "project": posix(root)}
    if args.run:
        path = _store_path(Path(root).resolve(), "benchmark-" + str(time.time_ns()))
        _write(path, {"schema_version": 1, "checkpoints": [], "benchmark": result})
    _emit(args, result)
    return 2 if result["status"] == "BLOCKED" else (1 if result["status"] == "FAIL" else 0)


COMMAND_DESCRIPTIONS = {
    "checkpoint": "Record the result of one plan step in .skillsync/runs/<run-id>.json together with the "
                  "fingerprint of the project and the sha256 of the evidence files. Prints the record as JSON "
                  "and exits 0 whatever the recorded status is; a PASS needs at least one --evidence file.",
    "resume": "Read the last checkpoint of a run and check that the project, the configuration sources and the "
              "evidence files are unchanged since. Read-only: status PASS, or BLOCKED (exit 2) when anything "
              "changed or the last step was not PASS.",
    "metrics": "Aggregate the recorded measurements of all runs of the project (checkpoints, cost, duration, "
               "repeated steps). Read-only. Note: with --classify the result contains the free text `cause` "
               "(runs[].causes, cause_ranking, operator_reported_causes) and does not mask `id`, so do not "
               "publish it; the ban on free text applies only to `retro`.",
    "benchmark": "Run the cases of a benchmark suite file (argv, expected exit code and output) in isolated "
                 "directories. Without --run it only plans the cases (status NOT_RUN); with --run it executes "
                 "them, reports PASS, FAIL or BLOCKED and stores the result under .skillsync/runs/.",
}


def register(subparsers):
    short = {"checkpoint": "Write a verified step record of a run", "resume": "Read the last record of a run and check that its evidence is current",
             "metrics": "Summarize the records of the runs of a project", "benchmark": "Plan or run the cases of a benchmark suite"}
    for name, handler in (("checkpoint", checkpoint), ("resume", resume),
                          ("metrics", metrics), ("benchmark", benchmark)):
        parser = subparsers.add_parser(name, help=short[name], description=COMMAND_DESCRIPTIONS[name])
        parser.add_argument("path", nargs="?", default=".", help="Project directory (default: .)")
        parser.add_argument("--json", action="store_true", help="Print the result as indented JSON (default: one line)")
        parser.set_defaults(func=handler)
        if name in ("checkpoint", "resume"):
            parser.add_argument("--run-id", required=True, help="Id of the run whose record is written or read (.skillsync/runs/<run-id>.json)")
            _layers.add_layer_argument(parser)  # layers of the source digest (`sources_digest`, K3)
            parser.add_argument("--manifest", metavar="FILE",
                                help="project manifest outside the repository (e.g. a public core without "
                                     ".github/.skillsync.yaml); the project root stays <path>")
        if name in ("metrics", "benchmark"):
            _layers.add_layer_argument(parser)  # accepted and ignored: the command does not read the library
        if name == "checkpoint":
            parser.add_argument("--step", required=True, help="Id of the plan step being recorded")
            parser.add_argument("--status", required=True, choices=STATUSES, help="Result of the step (PASS needs --evidence)")
            parser.add_argument("--evidence", nargs="+", action="extend", help="paths of evidence files inside the project (not a descriptive text)")
            parser.add_argument("--next", required=True, help="Next action to take (up to 2000 characters)")
            parser.add_argument("--note", metavar="TEXT", help="Also append the line `- HH:MM TEXT` to .skillsync/runs/<run-id>/checkpoints.md (the log of the "
                                "Cockpit; up to 2000 characters, secrets masked). The `in progress:`, `waiting:`, `eta:` and `running:` segments of the "
                                "last line (in either language) are carried over unless TEXT has its own; a PASS takes --step off the in-progress list; "
                                "a done report is never added")
            parser.add_argument("--no-tests", metavar="REASON", help="close a test step ([T]) WITHOUT a run of its tests; the reason is recorded and shown as a decision for a human")
            parser.add_argument("--plan", metavar="PATH", help="register the plan of this run that lies outside the project (a file `.../docs/plans/*.md` whose "
                                "`Przebieg:` line is --run-id, up to 512 KiB, not a link): the gate of the test steps ([T]) and the closing findings read it too. "
                                "The core only reads it; the same path again changes nothing")
            parser.add_argument("--replace-plan", action="store_true", help="with --plan: replace the plan registered earlier for this run")
            parser.add_argument("--duration", type=float, help="Duration of the step in seconds (default: not recorded)")
            parser.add_argument("--cost", type=float, help="Cost of the step in the --cost-unit currency (default: not recorded)")
            parser.add_argument("--cost-unit", default="USD", help="Three-letter cost currency (default USD)")
            parser.add_argument("--attempt", type=int, default=1, help="Attempt number of the step, at least 1 (default: %(default)s)")
            parser.add_argument("--cause", help="Cause of a repeated or failed attempt (up to 500 characters; default: none)")
            parser.add_argument("--denied", type=int, help="Denials in this record (an increment, >= 0; default: not recorded)")
            parser.add_argument("--inherited", type=int, help="Inherited items in this record (an increment, >= 0; default: not recorded)")
            parser.add_argument("--cause-key", help="Cause key: [a-z0-9][a-z0-9-]{0,47}")
            parser.add_argument("--owner", choices=OWNERS, help="Owner of the fix; requires --cause-key")
            parser.add_argument("--final", action="store_true", help="Mark the record as the final one of the run (PASS only). Also writes the closure line into the one plan whose "
                                 "`Przebieg:`/`Run:` line equals --run-id (it changes that tracked file; commit it); no such plan, two of them or a "
                                 "write error only add a warning and do not change the exit code")
        if name == "metrics":
            parser.add_argument("--classify", action="store_true",
                                help="Add a deterministic classification of the runs (clean/recovery/unexplained/"
                                     "incomplete/no_data); the result contains the free text `cause`, do not publish it")
        if name == "benchmark":
            parser.add_argument("--suite", required=True, help="YAML file of the suite: a non-empty list `cases` (up to 100)")
            parser.add_argument("--run", action="store_true", help="Execute the cases instead of only planning them")
