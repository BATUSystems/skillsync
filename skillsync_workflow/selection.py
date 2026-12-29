"""Conservative test selection from repository changes and declared dependencies."""
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path

from .common import emit, masking_secrets, matches, project_file, redact, workflow_config
from .project_context import load_layer_project
from .layers import add_layer_argument
from .fsutil import ensure_dir
from .pathfmt import posix
from .quality import _terminate_tree, _wait_quietly, log_directory, plan_validation, run_validation


SHARED_PATHS = [
    "package.json", "*lock*", "pyproject.toml", "requirements*.txt", "setup.cfg",
    "setup.py", "pytest.ini", "tox.ini", "tsconfig*.json", "Makefile",
    ".github/.skillsync.yaml", ".skillsync.yaml", ".github/workflows/**",
]


def _git(root, *args):
    if args and args[0] == "diff":
        args = (args[0], "--no-ext-diff", "--no-textconv", *args[1:])
    result = subprocess.run(["git", "-C", str(root), *args], capture_output=True, timeout=15)
    if result.returncode:
        raise ValueError("Git cannot determine changes: " + " ".join(args))
    return result.stdout


def _paths(data):
    return [p.decode("utf-8", "surrogateescape") for p in data.split(b"\0") if p]


def _local_changes(root, base=None):
    git_root = Path(_git(root, "rev-parse", "--show-toplevel").decode().strip()).resolve()
    if git_root != root.resolve():
        raise ValueError("The project must point to the Git repository root")
    if base:
        revision = _git(root, "rev-parse", "--verify", base + "^{commit}").decode().strip()
        commands = [("diff", "--name-only", "-z", "--no-renames", revision, "--")]
    else:
        revision = "local"
        commands = [("diff", "--name-only", "-z", "--no-renames", "--"),
                    ("diff", "--cached", "--name-only", "-z", "--no-renames", "--")]
    files = set()
    for command in commands:
        files.update(_paths(_git(root, *command)))
    files.update(_paths(_git(root, "ls-files", "--others", "--exclude-standard", "-z")))
    files = sorted(p for p in files if p != ".skillsync" and not p.startswith(".skillsync/"))
    return files, revision


def _normal_files(root, files):
    normalized = []
    for name in files:
        candidate = Path(name)
        if candidate.is_absolute():
            try:
                candidate = candidate.relative_to(root)
            except ValueError as exc:
                raise ValueError("Changed file outside the project") from exc
        if ".." in candidate.parts:
            raise ValueError("Changed file outside the project")
        try:
            project_file(root, candidate)   # the same rule as every list of files: a link that lies in the project is a file of the project
        except ValueError as exc:
            raise ValueError("Changed file outside the project through a link") from exc
        name = candidate.as_posix().removeprefix("./")
        if name and name != ".skillsync" and not name.startswith(".skillsync/"):
            normalized.append(name)
    return sorted(set(normalized))


def _modules(testing):
    modules = testing.get("modules", [])
    if isinstance(modules, dict):
        modules = [dict(value, id=name) for name, value in modules.items()]
    if not isinstance(modules, list):
        raise ValueError("testing.modules must be a list or a mapping")
    mapping = {}
    for module in modules:
        if not isinstance(module, dict) or not isinstance(module.get("id"), str):
            raise ValueError("Every module requires an id")
        if module["id"] in mapping:
            raise ValueError("Duplicate module id")
        for key in ("paths", "checks", "depends_on"):
            value = module.get(key, [])
            if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
                raise ValueError("Module requires a list " + key)
        mapping[module["id"]] = module
    for module in mapping.values():
        if set(module.get("depends_on", [])) - mapping.keys():
            raise ValueError("Unknown module dependency " + module["id"])
    return mapping


def _cache_key(root, files, revision, config, profile):
    digest = hashlib.sha256()
    digest.update(json.dumps(config, sort_keys=True, ensure_ascii=True).encode())
    digest.update(str(root).encode())
    digest.update(revision.encode())
    digest.update(profile.encode())
    try:
        digest.update(_git(root, "rev-parse", "HEAD"))
        digest.update(_git(root, "diff", "--binary", "HEAD", "--", ".", ":(exclude).skillsync"))
        digest.update(b"index:")
        digest.update(_git(root, "diff", "--cached", "--binary", "HEAD", "--", ".", ":(exclude).skillsync"))
        digest.update(b"working:")
        digest.update(_git(root, "diff", "--binary", "--", ".", ":(exclude).skillsync"))
    except ValueError:
        digest.update(b"no-head")
    dirty_files = set(files)
    try:
        dirty_files.update(_paths(_git(root, "ls-files", "--others", "--exclude-standard", "-z")))
    except ValueError:
        pass
    for name in sorted(dirty_files):
        if name == ".skillsync" or name.startswith(".skillsync/"):
            continue
        digest.update(name.encode("utf-8", "surrogateescape"))
        path = root / name
        try:
            path.parent.resolve().relative_to(root)
        except ValueError as exc:
            raise ValueError("Cache cannot read a file outside the project") from exc
        if path.is_symlink():
            digest.update(b"symlink:")
            digest.update(str(path.readlink()).encode())
        elif path.is_file():
            with path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(65536), b""):
                    digest.update(chunk)
        else:
            digest.update(b"deleted")
    return digest.hexdigest()


def _cache_path(root, key):
    destination = Path(root) / ".skillsync" / "cache" / "smart-test" / (key + ".json")
    relative = destination.relative_to(root)
    current = Path(root)
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            raise ValueError("Cache cannot write through a link: " + str(current))
    return destination


# --- `workflow.testing.selector`: an external command narrows one test check to a list of `tests.*` modules ---

SELECTOR_FALLBACK_CODES = ("exit", "timeout", "invalid-output", "not-pass", "uncertain", "empty",
                           "invalid-name", "duplicate", "missing-file")
SELECTOR_STDOUT_LIMIT = 1024 * 1024   # more stdout = `invalid-output`
SELECTOR_STDERR_LIMIT = 256 * 1024    # the rest of stderr is cut off with a marker
_STDERR_SAFE_TAIL = 1024   # at least this many masked characters go before the marker of a cut stderr (more for a longer secret)
SELECTOR_TIMEOUT = 180
SELECTOR_MODULE = re.compile(r"tests\.[A-Za-z_][A-Za-z0-9_]*")
_STDERR_CUT = (f"\n[skillsync: selector stderr truncated (over {SELECTOR_STDERR_LIMIT} bytes, or not complete: "
               "time limit or a pipe still held)]\n")


def _selector_field(narrows, status, **values):
    field = {"status": status, "reason": None, "narrows": narrows, "modules": None, "fallback_reason": None, "log": None}
    field.update(values)
    return field


def selector_state(report, testing, full_plan, profile):
    """The `selector` field of a plan without execution (table of states, point 1 of the spec): nothing without the key; BLOCKED (ValueError) when
    `narrows` is not a configured check with `argv`; INACTIVE before NOT_RUN. The check `narrows` in the plan gets `narrowed: false`."""
    selector = testing.get("selector")
    if selector is None:
        return None
    narrows = selector["narrows"]
    configured = {check["id"]: check for check in full_plan.get("checks", [])}
    if narrows not in configured:
        raise ValueError(f"testing.selector.narrows: unknown check {narrows}")
    if not configured[narrows].get("argv"):
        raise ValueError(f"testing.selector.narrows: check {narrows} requires argv")
    planned = [check for check in report["checks"] if check.get("id") == narrows]
    for check in planned:
        check["narrowed"] = False
    if report["fallback"]:
        field = _selector_field(narrows, "INACTIVE", reason="fallback-plan")
    elif profile not in selector.get("profiles", ["quick"]):
        field = _selector_field(narrows, "INACTIVE", reason="profile")
    elif not planned:
        field = _selector_field(narrows, "INACTIVE", reason="not-planned")
    else:
        field = _selector_field(narrows, "NOT_RUN", note="Without --run the check stays full; with --run the selector narrows it")
    report["selector"] = field
    return field


def _selector_cache_dir(root):
    """`.skillsync/cache/smart-test` of the project, created, with no link on the way (the rule of `_cache_path`)."""
    directory = _cache_path(root, "selector").parent
    ensure_dir(directory)
    current = Path(root)
    for part in directory.relative_to(root).parts:
        current = current / part
        if current.is_symlink():
            raise ValueError("Cache cannot write through a link: " + str(current))
    return directory


def _write_selector_log(root, log_dir, stderr, truncated):
    directory = log_directory(root, log_dir)
    ensure_dir(directory, mode=0o700)
    log_directory(root, directory)   # again after creating it: no link may have appeared on the way
    name = "selector-{}-{}.log".format(time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()), secrets.token_hex(4))
    path = directory / name
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    text = redact(stderr.decode("utf-8", errors="replace"))
    if truncated:
        # A secret cut by the limit (or by a stopped writer) is not masked: only its beginning was read, at the END of the raw text.
        # Masking can lengthen that piece (a shorter secret or a `key=value` inside it becomes `[REDACTED]`): short pairs such as
        # `pat=x;` by about 2.5 times. The dropped tail (twice the longest secret, at least the floor) is a practical margin, not a
        # guarantee: the floor covers 2.5 times a secret of up to about 400 characters; a longer one stays covered unless masking more
        # than doubles it, which takes a value made mostly of such pairs. A strict bound (10 times) would cost most of a short log.
        tail = max([_STDERR_SAFE_TAIL, *(2 * len(secret) for secret in masking_secrets())])
        text = text[:-tail] if len(text) > tail else ""
    with os.fdopen(fd, "w", encoding="utf-8", errors="replace") as handle:
        handle.write(text)
        if truncated:
            handle.write(_STDERR_CUT)
    return path


def _run_selector(argv, cwd, timeout):
    """Run the selector as argv (no shell) with the process-tree limit of `quality._execute`. Each pipe keeps at most its limit (stdout 1 MiB,
    stderr 256 KiB) and is always drained; more output sets its overflow flag. stderr also counts as truncated when it may be incomplete:
    the time limit was hit, or its pipe is still held. Returns (exit code, stdout, stdout overflow, stderr, stderr truncated, timed out)."""
    taskkill = shutil.which("taskkill") if os.name == "nt" else None
    if os.name == "nt" and not taskkill:
        raise OSError("Windows requires taskkill for enforceable process-tree timeouts")
    process = subprocess.Popen(argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               start_new_session=os.name != "nt")
    kept = {"out": bytearray(), "err": bytearray()}
    over = {"out": False, "err": False}
    limits = {"out": SELECTOR_STDOUT_LIMIT, "err": SELECTOR_STDERR_LIMIT}

    def pump(pipe, name):
        while True:
            data = pipe.read1(65536) if hasattr(pipe, "read1") else pipe.read(65536)
            if not data:
                break
            room = limits[name] - len(kept[name])
            if len(data) > room:
                over[name] = True
            if room > 0:
                kept[name] += data[:room]

    threads = [threading.Thread(target=pump, args=(process.stdout, "out"), daemon=True),
               threading.Thread(target=pump, args=(process.stderr, "err"), daemon=True)]

    def finish():
        for thread in threads:
            if thread.ident is not None:
                thread.join(timeout=10)
        for pipe, thread in ((process.stdout, threads[0]), (process.stderr, threads[1])):
            if pipe and not thread.is_alive():   # never close a pipe under a blocked reader
                try:
                    pipe.close()
                except OSError:
                    pass
    try:
        for thread in threads:
            thread.start()
        process.wait(timeout=timeout)
        timed_out = False
    except subprocess.TimeoutExpired:
        timed_out = True
        try:
            _terminate_tree(process, taskkill)
        except (OSError, subprocess.SubprocessError):   # the limit was hit: the code stays `timeout` even when the cleanup fails
            pass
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
    if timed_out or threads[1].is_alive():   # read before the cleanup below: what was not read by now is missing from the log
        over["err"] = True
    if any(thread.is_alive() for thread in threads):   # a child that outlived the selector still holds a pipe: the output is not complete
        try:
            _terminate_tree(process, taskkill)
        except (OSError, subprocess.SubprocessError):
            pass
        over["out"] = True
    return process.returncode, bytes(kept["out"]), over["out"], bytes(kept["err"]), over["err"], timed_out


def _selector_modules(stdout, overflow, cwd):
    """(modules, fallback code) from the stdout of a selector that exited 0 in time; exactly one of them is None."""
    if overflow:
        return None, "invalid-output"
    try:
        result = json.loads(stdout.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):   # a deeply nested document is invalid output too
        return None, "invalid-output"
    if not isinstance(result, dict):
        return None, "invalid-output"
    if result.get("status") != "PASS":   # a selector that says it failed is `not-pass` whatever else it printed
        return None, "not-pass"
    if not isinstance(result.get("modules"), list) or not isinstance(result.get("uncertain"), bool):
        return None, "invalid-output"
    if result["uncertain"]:
        return None, "uncertain"
    if not result["modules"]:
        return None, "empty"
    modules, seen = [], set()
    for entry in result["modules"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
            return None, "invalid-output"
        reasons = entry.get("reasons", [])
        if not isinstance(reasons, list) or not all(isinstance(item, str) for item in reasons):
            return None, "invalid-output"
        try:
            for item in reasons:
                item.encode("utf-8")   # a lone surrogate (`"\\ud800"` in JSON) could not be printed in the report
        except UnicodeEncodeError:
            return None, "invalid-output"
        name = entry["name"]
        if not SELECTOR_MODULE.fullmatch(name):
            return None, "invalid-name"
        if name in seen:
            return None, "duplicate"
        seen.add(name)
        try:
            present = (Path(cwd) / "tests" / (name[len("tests."):] + ".py")).is_file()
        except OSError:   # e.g. a name longer than the file system allows
            present = False
        if not present:
            return None, "missing-file"
        modules.append({"name": name, "reasons": list(reasons)})
    return modules, None


def execute_selector(root, plan, manifest, library, *, log_dir=None):
    """Run the selector of a plan whose `selector.status` is NOT_RUN and return `(plan, selector)`: a copy of the plan whose check `narrows` is
    narrowed (`argv = run_argv + names`, `timeout = run_timeout`, `narrowed: true`, `module_count`) or stays full, and the field `selector`
    (`PASS` with `modules` or `FALLBACK` with one of `SELECTOR_FALLBACK_CODES`; also in `plan["selector"]`). Any other plan comes back unchanged
    with its own field (None without the key). `{base}` is `plan["base"]` after `rev-parse`; without it the elements holding `{base}` are dropped.
    stderr goes through `redact` into `selector-<UTC>-<8 hex>.log` in `log_dir` (default: a new `.skillsync/logs/<uuid>`), path in `selector.log`.
    A failure of the selector is a full run with a code, never BLOCKED and never an exception (KeyboardInterrupt excepted)."""
    root = Path(root).resolve()
    field = plan.get("selector")
    if not field or field.get("status") != "NOT_RUN" or plan.get("status") == "BLOCKED":
        return plan, field
    plan = dict(plan, checks=[dict(check) for check in plan["checks"]])
    narrows = field["narrows"]
    target = next((check for check in plan["checks"] if check.get("id") == narrows), None)
    field = _selector_field(narrows, "FALLBACK")
    plan["selector"] = field
    if target is None:   # a plan changed after `selector_state`: nothing to narrow, the plan runs as it is
        field.update(fallback_reason="exit", detail="The check to narrow is not in the plan")
        return plan, field
    target["narrowed"] = False
    files_from = None
    try:
        selector = workflow_config(root, manifest, library)["testing"]["selector"]
        argv = []
        sha = None
        if plan.get("base"):
            sha = _git(root, "rev-parse", "--verify", plan["base"] + "^{commit}").decode().strip()
        for item in selector["argv"]:
            if "{base}" in item:
                if sha is None:
                    continue
                item = item.replace("{base}", sha)
            if "{files_from}" in item:
                if files_from is None:
                    names = plan.get("files", [])
                    if any("\n" in name or "\r" in name for name in names):
                        raise ValueError("A changed path with a line break cannot go to {files_from}")
                    fd, files_from = tempfile.mkstemp(prefix="selector-files-", suffix=".txt", dir=_selector_cache_dir(root))
                    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                        handle.write("".join(name + "\n" for name in names))
                item = item.replace("{files_from}", files_from)
            argv.append(item)
        if not argv:
            raise ValueError("The selector argv is empty after substitution")
        code, stdout, overflow, stderr, cut, timed_out = _run_selector(argv, str(root), selector.get("timeout", SELECTOR_TIMEOUT))
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        field.update(fallback_reason="exit", detail=redact("Selector did not start: " + str(error)))
        return plan, field
    finally:
        if files_from is not None:
            try:
                os.unlink(files_from)
            except OSError:
                pass
    try:
        field["log"] = posix(_write_selector_log(root, log_dir, stderr, cut))
    except (OSError, ValueError) as error:
        field["log_error"] = redact(str(error))
    if timed_out:
        field.update(fallback_reason="timeout", detail="Selector timeout; process group terminated")
        return plan, field
    if code != 0:
        field.update(fallback_reason="exit", detail=f"Selector exit code {code}")
        return plan, field
    modules, reason = _selector_modules(stdout, overflow, target["cwd"])
    if reason:
        field["fallback_reason"] = reason
        return plan, field
    target["argv"] = list(selector["run_argv"]) + [module["name"][len("tests."):] for module in modules]
    target.pop("command", None)
    if "run_timeout" in selector:
        target["timeout"] = float(selector["run_timeout"])
    target.update(narrowed=True, module_count=len(modules))
    field.update(status="PASS", modules=modules)
    return plan, field


def plan_selection(root, manifest, library, *, base=None, files=None, profile="quick"):
    root = Path(root).resolve()
    report = {"status": "NOT_RUN", "files": [], "reasons": [], "checks": [],
              "fallback": False, "profile": profile, "base": base, "affected_modules": [],
              "uncovered": [], "test_only": None, "direct_files": []}
    try:
        config = workflow_config(root, manifest, library)
        if files is None:
            changed, revision = _local_changes(root, base)
        else:
            changed, revision = _normal_files(root, files), base or "explicit-files"
            if base:
                revision = _git(root, "rev-parse", "--verify", base + "^{commit}").decode().strip()
        report["files"] = changed
        testing = config.get("testing", {})
        if not isinstance(testing, dict):
            raise ValueError("workflow.testing must be a mapping")
        rules = testing.get("rules", [])
        if not isinstance(rules, list):
            raise ValueError("testing.rules must be a list")
        test_paths = testing.get("test_paths")
        if test_paths is not None and (not isinstance(test_paths, list)
                                       or any(not isinstance(item, str) for item in test_paths)):
            raise ValueError("testing.test_paths must be a list of strings")
        modules = _modules(testing)
        selected, affected = set(), set()
        for name in changed:
            if matches(name, SHARED_PATHS + testing.get("wide_paths", [])):
                report["fallback"] = True
                report["reasons"].append({"path": name, "reason": "shared-or-wide-path"})
            matched = False
            for rule in rules:
                if not isinstance(rule, dict) or not isinstance(rule.get("paths"), list) or not isinstance(rule.get("checks"), list):
                    raise ValueError("A test rule requires paths and checks")
                if matches(name, rule["paths"]):
                    selected.update(rule["checks"])
                    matched = bool(rule["checks"]) or matched
                    report["reasons"].append({"path": name, "reason": "rule", "checks": rule["checks"]})
            for identifier, module in modules.items():
                if matches(name, module.get("paths", [])):
                    affected.add(identifier)
                    matched = bool(module.get("checks")) or matched
            if not matched:
                report["fallback"] = True
                report["reasons"].append({"path": name, "reason": "unmapped-or-deleted-unknown"})
                report["uncovered"] = sorted({*report["uncovered"], name})
        if test_paths is not None:
            wide = any(item.get("reason") == "shared-or-wide-path" for item in report["reasons"])
            report["test_only"] = bool(changed) and not wide and all(matches(n, test_paths) for n in changed)
            if report["test_only"]:
                report["direct_files"] = sorted(changed)
        while True:
            expanded = affected | {name for name, module in modules.items()
                                   if affected.intersection(module.get("depends_on", []))}
            if expanded == affected:
                break
            affected = expanded
        report["affected_modules"] = sorted(affected)
        for identifier in sorted(affected):
            checks = modules[identifier].get("checks", [])
            if not checks:
                report["fallback"] = True
                report["reasons"].append({"module": identifier, "reason": "module-without-checks"})
            selected.update(checks)
        # Quality normalizes legacy tests.command as a test check as well.
        full_plan = plan_validation(root, manifest, library, profile="all")
        tests = [check for check in full_plan.get("checks", [])
                 if check.get("kind", "test") in ("test", "tests", "integration", "e2e")]
        available = {check["id"] for check in full_plan.get("checks", [])}
        if selected - available:
            report["fallback"] = True
            report["reasons"].append({"reason": "unknown-checks", "checks": sorted(selected - available)})
        if report["fallback"]:
            report["checks"] = tests
            report["warnings"] = full_plan.get("warnings", [])
        else:
            chosen_plan = plan_validation(root, manifest, library, profile=profile, check_ids=sorted(selected))
            report["checks"] = chosen_plan.get("checks", [])
            report["warnings"] = chosen_plan.get("warnings", [])
            if chosen_plan.get("status") == "BLOCKED":
                report["status"] = "BLOCKED"
            if report["checks"] and not any(check.get("kind", "test") in
                    ("test", "tests", "integration", "e2e") for check in report["checks"]):
                report["fallback"] = True
                report["checks"] = tests
                report["reasons"].append({"reason": "mapping-without-test-checks"})
        if not report["checks"]:
            report["status"] = "BLOCKED"
            report["reasons"].append({"reason": "no-usable-test-command" if changed else "no-changes-no-test-evidence"})
        if any(not check.get("argv") and not check.get("command") for check in report["checks"]):
            report["status"] = "BLOCKED"
            report["reasons"].append({"reason": "invalid-test-command"})
        selector_state(report, testing, full_plan, profile)
        report["cache_key"] = _cache_key(root, changed, revision, config, profile)
    except (ValueError, TypeError, KeyError, OSError, subprocess.TimeoutExpired) as exc:
        report["status"] = "BLOCKED"
        report["reasons"].append({"reason": str(exc)})
    return report


def command(args):
    # LayerError (no layer rule, legacy config) like a missing manifest: `skillsync: ...`, exit 2.
    root, manifest, library = load_layer_project(args.path, getattr(args, "layers", None))
    report = plan_selection(root, manifest, library, base=args.base, files=args.files, profile=args.profile)
    if report.get("cache_key"):
        # Persist selection plans, never execution outcomes. Recompute before use:
        # environment and command availability may change independently of Git.
        try:
            cache_file = _cache_path(root, report["cache_key"])
            ensure_dir(cache_file.parent)
            cache_file.write_text(
                json.dumps(report, ensure_ascii=True, indent=2, default=str) + "\n", encoding="utf-8")
        except ValueError as exc:
            report["status"] = "BLOCKED"
            report["reasons"].append({"reason": str(exc)})
        except OSError as exc:
            report.setdefault("warnings", []).append("Plan cache not written: " + str(exc))
    if args.run and report["status"] != "BLOCKED":
        if report.get("selector") is None:
            report["execution"] = run_validation(root, report["checks"])
        else:   # one log directory for the selector and the checks of this run
            log_dir = Path(".skillsync") / "logs" / uuid.uuid4().hex
            report, _selector = execute_selector(root, report, manifest, library, log_dir=log_dir)
            report["execution"] = run_validation(root, report["checks"], log_dir=log_dir)
        report["status"] = report["execution"]["status"]
        results = report["execution"].get("results", [])
        count = lambda status: sum(1 for item in results if item.get("status") == status)
        passed, failed, blocked = count("PASS"), count("FAIL"), count("BLOCKED")
        planned = len(report["checks"])
        executed = [item for item in results if item.get("exit_code") is not None]
        if not results:
            blocked = planned
        counts = [item.get("tests_run") for item in executed]
        known = bool(counts) and all(isinstance(n, int) and not isinstance(n, bool) for n in counts)
        report["summary"] = {
            "planned": planned, "ran": len(executed),
            "passed": passed, "failed": failed, "blocked": blocked,
            "not_run": 0 if not results else planned - passed - failed - blocked,
            "tests_counted": sum(counts) if known else None,
        }
    return emit(report, args.json)


def register(subparsers):
    parser = subparsers.add_parser(
        "smart-test", help="Conservative test selection plan",
        description="Plan a conservative selection of the project tests for the changed files. Without --run it "
                    "only prints the plan (status NOT_RUN or BLOCKED) and caches it under .skillsync/cache/smart-test/; with --run "
                    "it executes the selected checks and reports PASS, FAIL or BLOCKED. Any doubt widens the "
                    "selection to all tests of the profile.")
    parser.add_argument("path", nargs="?", default=".", help="Project directory (default: .)")
    add_layer_argument(parser)
    parser.add_argument("--base", help="Explicit base revision (default: the local changes)")
    parser.add_argument("--files", nargs="+", help="Explicit list of changed paths (default: detected from git)")
    parser.add_argument("--profile", choices=("quick", "final"), default="quick",
                        help="Validation profile of the checks to select (default: quick)")
    parser.add_argument("--run", action="store_true", help="Execute the selected checks instead of only planning them")
    parser.add_argument("--json", action="store_true", help="Print the result as JSON (the output is always JSON; the flag is accepted for symmetry)")
    parser.set_defaults(func=command)
