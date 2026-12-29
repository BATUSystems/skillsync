"""Zgodność workflow CI (ci.yml, release-smoke.yml) z kontraktami K9-K13 i skryptami w scripts/.

Bez sieci i bez GitHuba: tylko parsowanie YAML, `--help` skryptów i `bash -n`.
Funkcje `problems_*` zwracają listę błędów; testy mutacyjne dowodzą, że kontrola potrafi paść.
"""
import copy
import itertools
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import ci_plan  # noqa: E402  (the full matrix lives in the plan script: ci.yml takes the cells of the job from its output)
import sys as _sys_tmp_paths  # noqa: E402
from pathlib import Path as _Path_tmp_paths  # noqa: E402
_sys_tmp_paths.path.insert(0, str(_Path_tmp_paths(__file__).resolve().parent))  # noqa: E402
from tmp_paths import child  # noqa: E402
WORKFLOWS = ROOT / ".github" / "workflows"
HELP_SCRIPTS = ("check_skips.py", "check_wheel.py", "check_release.py", "ci_plan.py", "ci_shards.py", "ci_run_modules.py", "import_graph.py")
SCRIPT_RE = re.compile(r"((?:scripts|tests)/[\w.-]+\.(?:py|sh|ps1))\b(.*)")
GLOB_RE = re.compile(r"[\w./$-]*\*[\w.*-]*")
EXPR_RE = re.compile(r"\$\{\{.*?\}\}", re.S)


def load(name):
    with open(WORKFLOWS / name, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def triggers(wf):
    # PyYAML (YAML 1.1) parsuje klucz `on` jako True.
    return wf.get("on", wf.get(True))


def expand_matrix(matrix):
    """Rozwija strategy.matrix: iloczyn osi, exclude (podzbiór kluczy), include (dodanie kombinacji)."""
    axes = {k: v for k, v in matrix.items() if k not in ("include", "exclude")}
    combos = [dict(zip(axes, vals)) for vals in itertools.product(*axes.values())]
    for ex in matrix.get("exclude", []):
        combos = [c for c in combos if not all(c.get(k) == v for k, v in ex.items())]
    for inc in matrix.get("include", []):
        combos.append(dict(inc))
    return combos


def steps_of(job):
    return job.get("steps", [])


def effective_shell(job, step):
    if "shell" in step:
        return step["shell"]
    return (job.get("defaults", {}).get("run", {}) or {}).get("shell")


def is_fixed_ubuntu(job):
    ro = str(job.get("runs-on", ""))
    return ro.startswith("ubuntu-")


def bash_steps(job):
    """Kroki `run` wykonywane w bashu (jawnie albo domyślnie na stałym ubuntu)."""
    for step in steps_of(job):
        if "run" not in step:
            continue
        shell = effective_shell(job, step)
        if shell == "bash" or (shell is None and is_fixed_ubuntu(job)):
            yield step


def script_calls(wf):
    """(job, krok, ścieżka skryptu, reszta linii z argumentami) dla każdego wywołania."""
    calls = []
    for jname, job in wf["jobs"].items():
        for step in steps_of(job):
            run = step.get("run")
            if not run:
                continue
            # sklej kontynuacje linii
            text = re.sub(r"\\\n\s*", " ", run)
            for line in text.splitlines():
                for m in SCRIPT_RE.finditer(line):
                    calls.append((jname, step.get("name", "?"), m.group(1), m.group(2)))
    return calls


_help_cache = {}


def help_text(script):
    if script not in _help_cache:
        res = subprocess.run([sys.executable, str(ROOT / "scripts" / script), "--help"],
                             capture_output=True, text=True, cwd=ROOT, timeout=60)
        _help_cache[script] = res.stdout + res.stderr
    return _help_cache[script]


# ---- kontrole (listy błędów) -------------------------------------------------

def problems_job_names(ci, smoke):
    errs = []
    for name in ("plan", "test", "tests", "install-smoke", "e2e", "boundaries", "release-check", "leakcheck"):
        if name not in ci["jobs"]:
            errs.append(f"ci.yml: brak zadania {name}")
    tags = (triggers(smoke) or {}).get("push", {}).get("tags", [])
    if "v*" not in tags:
        errs.append(f"release-smoke.yml: wyzwalacz tagiem v* nieobecny ({tags})")
    return errs


# Time limits of the `test` jobs: Windows 75, macOS 60, Ubuntu 45 minutes (about 1.4-1.6 times the longest job of five runs); the job names stay.
# A cell is informational (CORE-2110-CI-MAC) when the plan says so: scripts/ci_plan.py `informational` (Windows, Python 3.14 and every macOS cell but 3.13 copy).
# The aggregate job `tests` relies on this exact expression (a failed cell reports success of its job).
TEST_CONTINUE_ON_ERROR = "${{ matrix.informational }}"
# A new push cancels the jobs of a pull request only; main, the nightly run and a manual start are never cancelled by a newer run.
CANCEL_IN_PROGRESS = "${{ github.event_name == 'pull_request' }}"
TEST_TIMEOUT = "${{ matrix.os == 'windows-latest' && 150 || matrix.os == 'macos-latest' && 90 || 90 }}"


def problems_matrix(ci, cells=None):
    """The `test` job takes its cells from the plan; `cells` = the full matrix of scripts/ci_plan.py (a mutation hook for the tests)."""
    errs = []
    job = ci["jobs"].get("test")
    if job is None:
        return ["brak zadania test"]
    if "plan" not in str(job.get("needs", "")):
        errs.append(f"test: needs {job.get('needs')} (plan expected)")
    matrix = job["strategy"]["matrix"]
    if "fromJSON(needs.plan.outputs.matrix)" not in "".join(str(matrix).split()):
        errs.append(f"matrix not taken from the plan output: {matrix}")
    cells = ci_plan.full_cells() if cells is None else cells
    if len(cells) != 13:
        errs.append(f"liczba kombinacji {len(cells)} != 13")
    if any(c[0] == "windows-latest" and c[2] == "symlink" for c in cells):
        errs.append("kombinacja windows x symlink nie jest wykluczona")
    keys = {(c[0], str(c[1]), c[2]) for c in cells}
    # The full matrix: every combination of Ubuntu, Windows in the copy mode without 3.14, and two macOS cells (CORE-2130-CI-MACOS: the runner limit).
    # Which of them block is decided by `informational` of the plan (the test below), not by this set.
    want = ({("ubuntu-latest", p, m) for p in ("3.11", "3.12", "3.13", "3.14") for m in ("symlink", "copy")}
            | {("windows-latest", p, "copy") for p in ("3.11", "3.12", "3.13")}
            | {("macos-latest", "3.13", "copy"), ("macos-latest", "3.12", "symlink")})
    if keys != want:
        errs.append(f"zbiór kombinacji różni się od oczekiwanego: brak {sorted(want - keys)}, nadmiar {sorted(keys - want)}")
    if not set(ci_plan.release_cells()) <= set(cells) or len(ci_plan.release_cells()) != 6:
        errs.append(f"release matrix: {ci_plan.release_cells()}")
    if set(ci_plan.SHARDS_BY_OS) != {"ubuntu-latest", "windows-latest", "macos-latest"} or ci_plan.SHARDS_BY_OS["macos-latest"] > 3:
        errs.append(f"shards per system: {ci_plan.SHARDS_BY_OS} (the macOS pool is about 5 jobs, a release has one macOS cell)")
    if job.get("timeout-minutes") != TEST_TIMEOUT:
        errs.append(f"timeout test: {job.get('timeout-minutes')}")
    if ci["jobs"].get("e2e", {}).get("timeout-minutes") != 60:
        errs.append("timeout e2e != 60")
    if job.get("continue-on-error") != TEST_CONTINUE_ON_ERROR:
        errs.append(f"test: continue-on-error {job.get('continue-on-error')!r}")
    conc = ci.get("concurrency") or {}
    if conc.get("cancel-in-progress") != CANCEL_IN_PROGRESS:
        errs.append(f"concurrency: cancel-in-progress {conc.get('cancel-in-progress')!r} (only pull requests may cancel)")
    if "github.event_name" not in str(conc.get("group", "")):
        errs.append("concurrency: the group must carry the event (a nightly run must not cancel the run of a push)")
    return errs


def problems_plan_and_aggregate(ci):
    """Security of the plan (read-only token, no credentials, PR text only through env) and the single required check `tests`."""
    errs = []
    if ci.get("permissions") != {"contents": "read"}:
        errs.append(f"permissions of the workflow: {ci.get('permissions')}")
    for jname, job in ci["jobs"].items():
        if "permissions" in job:
            errs.append(f"{jname}: the job widens the permissions")
        for step in steps_of(job):
            if str(step.get("uses", "")).startswith("actions/checkout") and step.get("with", {}).get("persist-credentials") is not False:
                errs.append(f"{jname}: checkout without persist-credentials: false")
            run = step.get("run", "")
            if re.search(r"\$\{\{\s*(github\.(event|head_ref|base_ref)|needs\.[\w-]+\.outputs)", run):
                errs.append(f"{jname}/{step.get('name')}: github.event/head_ref/outputs interpolated in a script (use env)")
    plan = ci["jobs"].get("plan", {})
    pcalls = [s.get("run", "") for s in steps_of(plan)]
    if not any("scripts/ci_plan.py" in r and "$GITHUB_OUTPUT" in r for r in pcalls):
        errs.append("plan: no scripts/ci_plan.py with --github-output")
    checkout = next((s for s in steps_of(plan) if str(s.get("uses", "")).startswith("actions/checkout")), {})
    if checkout.get("with", {}).get("fetch-depth") != 0:
        errs.append("plan: checkout needs fetch-depth: 0 (diff against the base)")
    penv = plan.get("env", {})
    for key, needle in (("HEAD_REF", "github.head_ref"), ("PR_LABELS", "labels"), ("BASE_SHA", "base.sha"), ("EVENT_NAME", "github.event_name")):
        if needle not in str(penv.get(key, "")):
            errs.append(f"plan: env {key} does not carry {needle}")
    agg = ci["jobs"].get("tests", {})
    if agg.get("name") != "tests":
        errs.append(f"aggregate job name: {agg.get('name')}")
    if set(agg.get("needs", [])) != {"plan", "test"}:
        errs.append(f"aggregate needs: {agg.get('needs')}")
    if "always()" not in str(agg.get("if", "")):
        errs.append("aggregate: `if: always()` missing (a skipped or failed job must not skip the check)")
    if "continue-on-error" in agg:
        errs.append("aggregate: must not be continue-on-error")
    script = " ".join(str(s.get("run", "")) for s in steps_of(agg))
    if "|| true" in script or "continue-on-error" in str(steps_of(agg)):
        errs.append("aggregate: the verdict must not be softened (|| true, continue-on-error)")
    if '"$PLAN_RESULT" = success' not in script or '"$TEST_RESULT" = success' not in script:
        errs.append("aggregate: does not require success of plan and test")
    return errs


def problems_script_calls(workflows):
    """workflows: dict nazwa -> sparsowany workflow."""
    errs = []
    for wname, wf in workflows.items():
        for jname, step, script, rest in script_calls(wf):
            path = ROOT / script
            if not path.is_file():
                errs.append(f"{wname}/{jname}/{step}: {script} nie istnieje")
                continue
            base = script.split("/")[-1]
            if script.startswith("scripts/") and base in HELP_SCRIPTS:
                helptxt = help_text(base)
                for flag in re.findall(r"(?<![\w-])(--[a-z][\w-]*)", rest):
                    if flag not in helptxt:
                        errs.append(f"{wname}/{jname}/{step}: flaga {flag} nieznana w --help {base}")
    return errs


def problems_shell(wf, wname):
    errs = []
    for jname, job in wf["jobs"].items():
        if is_fixed_ubuntu(job):
            continue
        for step in steps_of(job):
            run = step.get("run")
            if run and GLOB_RE.search(run) and effective_shell(job, step) not in ("bash", "pwsh"):
                errs.append(f"{wname}/{jname}/{step.get('name')}: wzorzec ścieżki bez shell: bash")
            if run and GLOB_RE.search(run) and effective_shell(job, step) == "pwsh":
                errs.append(f"{wname}/{jname}/{step.get('name')}: wzorzec ścieżki w pwsh")
    return errs


def dump(obj):
    return yaml.safe_dump(obj)


def problems_contracts(ci, smoke):
    errs = []
    test = ci["jobs"]["test"]
    text = dump(test)
    env = test.get("env", {})
    if "SKILLSYNC_NO_SYMLINK" not in env or "".join(str(env["SKILLSYNC_NO_SYMLINK"]).split()) \
            != "${{matrix.mode=='copy'&&'1'||''}}":
        errs.append("test: SKILLSYNC_NO_SYMLINK nie zależy od matrix.mode")
    lib = str(env.get("SKILLSYNC_TEST_LIBRARY", ""))
    if not lib.endswith("/library") or "github.workspace" not in lib:
        errs.append(f"test: SKILLSYNC_TEST_LIBRARY={lib}")
    if "SKILLSYNC_TEST_NODE" not in env:
        errs.append("test: brak SKILLSYNC_TEST_NODE")
    if "SKILLSYNC_E2E_CHROME" in text:
        errs.append("test: macierz nie może ustawiać SKILLSYNC_E2E_CHROME (K11)")
    for need in ("py_compile", "scripts/ci_run_modules.py", "scripts/ci_shards.py", "check_skips.py", "--partial", "uv pip install --system -e .",
                 "tests/k1_grep.py", "--durations 30", "sys.version_info >= (3, 12)"):   # durations: Python 3.12+ only (3.11 rejects the option)
        if need not in text:
            errs.append(f"test: brak {need}")
    unit = next((str(s.get("run", "")) for s in steps_of(test) if s.get("name") == "Unit tests"), "")
    if not any("scripts/ci_run_modules.py" in line and "$DURATIONS" in line and "$names" in line for line in unit.splitlines()):
        errs.append("test: the runner line must run the shard ($names) through scripts/ci_run_modules.py and carry $DURATIONS (the slowest tests in every log)")
    if "-m unittest" in unit:
        errs.append("test: `python -m unittest <names>` crashes on a SkipTest raised at import time; use scripts/ci_run_modules.py")
    unit_env = next((s.get("env", {}) for s in steps_of(test) if s.get("name") == "Unit tests"), {})
    if "github.workspace" not in str(unit_env.get("PYTHONPATH", "")) or "plan.outputs.modules" not in str(unit_env.get("PLAN_MODULES", "")):
        errs.append("test: Unit tests needs PYTHONPATH=<workspace>/tests (as `discover -s tests`) and PLAN_MODULES from the plan")
    uses = [s.get("uses", "") for s in steps_of(test)]
    for a in ("actions/setup-python", "astral-sh/setup-uv", "actions/setup-node"):
        if not any(u.startswith(a) for u in uses):
            errs.append(f"test: brak {a}")
    inst = dump(ci["jobs"]["install-smoke"])
    for need in ("check_wheel.py", "uv tool install", "uv tool uninstall", "install.ps1", "-ExecutionPolicy Bypass"):
        if need not in inst:
            errs.append(f"install-smoke: brak {need}")
    rel = dump(smoke["jobs"])
    if not re.search(r"check_release\.py\s+--tag", rel):
        errs.append("release-smoke: brak check_release.py --tag")
    if not re.search(r"uv tool install \"?git\+https://github\.com/", rel):
        errs.append("release-smoke: brak uv tool install git+https://github.com/")
    e2e = ci["jobs"]["e2e"]
    if e2e.get("runs-on") != "ubuntu-latest":
        errs.append(f"e2e: runs-on {e2e.get('runs-on')}")
    if "SKILLSYNC_E2E_CHROME" not in dump(e2e):
        errs.append("e2e: brak SKILLSYNC_E2E_CHROME")
    return errs


# ---- install.ps1: expected failures, the release tag, a running server (CORE-2101-PS1SMOKE) ----------------------------

DOCS_INSTALLATION = ROOT / "docs" / "installation.md"
# `$LASTEXITCODE -ne 2` / `-eq 3`: the step expects a non-zero exit code of a native command
EXPECTS_NONZERO_RE = re.compile(r"\$LASTEXITCODE\s+-(?:ne|eq)\s+[1-9]\d*\b")
PSNATIVE_OFF = "$PSNativeCommandUseErrorActionPreference = $false"
ISOLATION = ("$env:HOME =", "$env:USERPROFILE =", "$env:LOCALAPPDATA =", "$env:APPDATA =", "$env:UV_TOOL_DIR =", "$env:UV_TOOL_BIN_DIR =",
             "$env:SKILLSYNC_CONFIG =")


def pwsh_steps(job):
    for step in steps_of(job):
        if "run" in step and effective_shell(job, step) == "pwsh":
            yield step


def code_lines(run):
    """The lines of a PowerShell script without blank lines and comments."""
    return [line.strip() for line in run.splitlines() if line.strip() and not line.strip().startswith("#")]


def in_order(text, needles):
    """The first needle that is missing or comes before the one in front of it (None: all in this order)."""
    at = 0
    for needle in needles:
        found = text.find(needle, at)
        if found < 0:
            return needle
        at = found + len(needle)
    return None


def documented_one_liner(docs_text):
    """The one-liner of docs/installation.md with the repository and the tag as the step has them (`$env:REPOSITORY`, `$env:TAG`)."""
    lines = [line.strip() for line in docs_text.splitlines() if line.strip().startswith("powershell ") and "| iex" in line]
    if len(lines) != 1:
        return None
    return lines[0].replace("BATUSystems/skillsync/<tag>", "$env:REPOSITORY/$env:TAG")


def problems_pwsh_expected_failures(workflows):
    """K6: a pwsh step that expects a non-zero exit code ends with an explicit `exit 0` after its checks (the runner appends `exit $LASTEXITCODE`,
    so the expected code would fail the step after a passed check) and turns PSNativeCommandUseErrorActionPreference off (PowerShell 7.4+ throws
    on a non-zero native exit code under ErrorActionPreference Stop, before the check)."""
    errs = []
    for wname, wf in workflows.items():
        for jname, job in wf["jobs"].items():
            for step in steps_of(job):
                if "run" not in step or effective_shell(job, step) not in ("pwsh", "powershell"):   # the runner appends the exit to both
                    continue
                lines = code_lines(step["run"])
                code = "\n".join(lines)   # without comments: neither the expectation nor the switch counts there
                found = EXPECTS_NONZERO_RE.search(code)
                if not found:
                    continue
                where = f"{wname}/{jname}/{step.get('name')}"
                if lines[-1] != "exit 0":
                    errs.append(f"{where}: expects a non-zero exit code but does not end with `exit 0`")
                if PSNATIVE_OFF not in code[:found.start()]:
                    errs.append(f"{where}: expects a non-zero exit code but does not set {PSNATIVE_OFF} before the check")
    return errs


def problems_release_ps1(smoke, docs_text):
    """K1, K2, K5: release-smoke installs from the tag on Windows with the documented one-liner, then with the script block form and `--yes`."""
    job = smoke["jobs"]["release-smoke"]
    steps = steps_of(job)
    found = [s for s in steps if "install.ps1" in str(s.get("run", ""))]
    if len(found) != 1:
        return [f"release-smoke: {len(found)} steps run install.ps1 (one expected)"]
    step = found[0]
    errs = []
    run = step["run"]
    if step.get("if") != "runner.os == 'Windows'":
        errs.append(f"release-smoke install.ps1: if {step.get('if')!r}")
    if effective_shell(job, step) != "pwsh":
        errs.append("release-smoke install.ps1: shell is not pwsh")
    names = [s.get("name") for s in steps]
    if "Version equals the tag" not in names or steps.index(step) < names.index("Version equals the tag"):
        errs.append("release-smoke install.ps1: must follow `Install from the tag` and `Version equals the tag`")
    env = step.get("env") or {}
    if "github.repository" not in str(env.get("REPOSITORY", "")) or "github.ref_name" not in str(env.get("TAG", "")):
        errs.append("release-smoke install.ps1: REPOSITORY and TAG must come from the GitHub context through env")
    if "${{" in run:
        errs.append("release-smoke install.ps1: a GitHub expression interpolated in the script (use env)")
    if "SKILLSYNC_INSTALL_SPEC" in run:
        errs.append("release-smoke install.ps1: SKILLSYNC_INSTALL_SPEC would skip the install from the tag and its version check")
    one_liner = documented_one_liner(docs_text)
    if one_liner is None:
        return errs + ["docs/installation.md: not exactly one documented `powershell ... | iex` line"]
    lines = [line.strip() for line in run.splitlines()]
    if one_liner not in lines:
        errs.append(f"release-smoke install.ps1: the documented one-liner is missing (expected the line {one_liner!r})")
        return errs
    at = run.find(one_liner)
    before = run[:at]
    for needle in ISOLATION:
        if needle not in before:
            errs.append(f"release-smoke install.ps1: no {needle} before the one-liner (isolation)")
    missing = in_order(before, ("uv tool dir --bin", "uv tool uninstall skillsync", "$env:PATH =", "Get-Command skillsync", "$env:SKILLSYNC_NO_SETUP = '1'"))
    if missing:
        errs.append(f"release-smoke install.ps1: before the one-liner {missing!r} is missing or out of order "
                    "(the tool of the earlier step leaves PATH, install only)")
    missing = in_order(run[at:], (one_liner, "$LASTEXITCODE -ne 0", "--version", "-ne $expected", "Remove-Item Env:SKILLSYNC_NO_SETUP",
                                  "[scriptblock]::Create(", "--yes", "$LASTEXITCODE -ne 0", "layers check", "$LASTEXITCODE -ne 0"))
    if missing:
        errs.append(f"release-smoke install.ps1: after the one-liner {missing!r} is missing or out of order")
    code = code_lines(run)
    for call in (one_liner, "& ([scriptblock]::Create($s)) --yes"):
        nxt = code[code.index(call) + 1] if call in code and code.index(call) + 1 < len(code) else ""
        if not nxt.startswith("if ($LASTEXITCODE -ne 0)"):
            errs.append(f"release-smoke install.ps1: the exit code of {call!r} is not checked on the next line")
    if "$expected = 'skillsync ' + ($env:TAG -replace '^v', '')" not in before:
        errs.append("release-smoke install.ps1: the expected version is not taken from the tag")
    return errs


def problems_server_block(ci):
    """K3, K4: install-smoke on Windows starts a status page server, install.ps1 refuses the update (code 2), SKILLSYNC_INSTALL_STOP_SERVERS=1
    stops it; the server is stopped in `finally` also after a failure."""
    job = ci["jobs"]["install-smoke"]
    found = [s for s in steps_of(job) if "dashboard serve" in str(s.get("run", ""))]
    if len(found) != 1:
        return [f"install-smoke: {len(found)} steps start a status page server (one expected)"]
    step = found[0]
    errs = []
    run = step["run"]
    where = "install-smoke server block"
    if step.get("if") != "runner.os == 'Windows'" or effective_shell(job, step) != "pwsh":
        errs.append(f"{where}: must run only on Windows in pwsh")
    names = [s.get("name") for s in steps_of(job)]
    if "Uninstall the tool" not in names or steps_of(job).index(step) > names.index("Uninstall the tool"):
        errs.append(f"{where}: must come before `Uninstall the tool`")
    first_install = run.find("install.ps1")
    for needle in ISOLATION + ("$env:SKILLSYNC_INSTALL_SPEC = $wheel",):
        if needle not in run[:first_install]:
            errs.append(f"{where}: no {needle} before the first install.ps1 (isolation)")
    if "Get-Command skillsync" not in run[:first_install]:
        errs.append(f"{where}: no check that no skillsync of the earlier steps is on PATH")
    serve = next((line for line in code_lines(run) if "dashboard serve" in line), "")
    if not ("--detach" in serve and "--port" in serve and "$work" in serve):
        errs.append(f"{where}: `dashboard serve <temporary directory> --detach --port` expected, got {serve!r}")
    if "servers list --json" not in run or ".alive" not in run:
        errs.append(f"{where}: the live servers are not read from `servers list --json`")
    missing = in_order(run, ("try {", "install.ps1", "$LASTEXITCODE -ne 0", "dashboard serve", "(Get-LiveServers) -ne 1",
                             "$env:SKILLSYNC_NO_SETUP = '1'", "install.ps1", "$LASTEXITCODE -ne 2", "--version", "$LASTEXITCODE -ne 0",
                             "$env:SKILLSYNC_INSTALL_STOP_SERVERS = '1'", "install.ps1", "$LASTEXITCODE -ne 0", "(Get-LiveServers) -ne 0",
                             "} finally {", "servers stop --all"))
    if missing:
        errs.append(f"{where}: {missing!r} is missing or out of order")
    tail = run[run.rfind("} finally {"):] if "} finally {" in run else ""
    if "dashboard serve" in tail:
        errs.append(f"{where}: the server is started outside the try block")
    return errs


def problems_boundaries(ci):
    """The import graph job: a report only (not required), the artifact and the step summary also after a failure of the script."""
    job = ci["jobs"].get("boundaries", {})
    errs = []
    if "continue-on-error" in job or "continue-on-error" in str(steps_of(job)):
        errs.append("boundaries: a violation of the map must be visible (continue-on-error)")
    if "needs" in job:
        errs.append("boundaries: the report does not depend on other jobs")
    run = " ".join(str(s.get("run", "")) for s in steps_of(job))
    for need in ("scripts/import_graph.py", "--output", "--summary", "GITHUB_STEP_SUMMARY", 'exit "$rc"'):
        if need not in run:
            errs.append(f"boundaries: run lacks {need}")
    uploads = [s for s in steps_of(job) if str(s.get("uses", "")).startswith("actions/upload-artifact@")]
    if len(uploads) != 1:
        return errs + [f"boundaries: {len(uploads)} upload steps (one expected)"]
    if not re.fullmatch(r"[0-9a-f]{40}", uploads[0]["uses"].split("@", 1)[1]):
        errs.append("boundaries: upload-artifact is not pinned by sha")
    if uploads[0].get("if") != "always()" or uploads[0].get("with", {}).get("name") != "import-graph":
        errs.append("boundaries: the artifact `import-graph` must be uploaded with `if: always()`")
    return errs


def problems_uses(workflows):
    errs = []
    for wname, wf in workflows.items():
        for jname, job in wf["jobs"].items():
            for step in steps_of(job):
                u = step.get("uses")
                if not u:
                    continue
                if "@" not in u:
                    errs.append(f"{wname}/{jname}: {u} bez wersji")
                    continue
                ref = u.split("@", 1)[1]
                if not re.fullmatch(r"v\d+", ref) and not re.fullmatch(r"[0-9a-f]{40}", ref):
                    errs.append(f"{wname}/{jname}: {u} nie ma przypiętej wersji głównej")
    return errs


def problems_bash_syntax(workflows, bash):
    errs = []
    with tempfile.TemporaryDirectory() as tmp:
        for wname, wf in workflows.items():
            for jname, job in wf["jobs"].items():
                for i, step in enumerate(bash_steps(job)):
                    body = EXPR_RE.sub("X", step["run"])
                    f = child(Path(tmp), f"{wname}-{jname}-{i}.sh")
                    f.write_text(body, encoding="utf-8")
                    res = subprocess.run([bash, "-n", str(f)], capture_output=True, text=True)
                    if res.returncode != 0:
                        errs.append(f"{wname}/{jname}/{step.get('name')}: {res.stderr.strip()}")
    return errs


# ---- testy -------------------------------------------------------------------

class CiWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ci = load("ci.yml")
        cls.smoke = load("release-smoke.yml")
        cls.wfs = {"ci.yml": cls.ci, "release-smoke.yml": cls.smoke}

    def test_parse_and_on_key(self):
        self.assertIsInstance(self.ci, dict)
        self.assertIsInstance(self.smoke, dict)
        self.assertIn(True, self.ci, "klucz `on` ma się parsować jako True (YAML 1.1)")
        self.assertNotIn("on", self.ci)

    def test_job_names_and_tag_trigger(self):
        self.assertEqual(problems_job_names(self.ci, self.smoke), [])

    def test_matrix_and_limits(self):
        self.assertEqual(problems_matrix(self.ci), [])

    def test_plan_is_read_only_and_the_aggregate_job_is_the_required_check(self):
        self.assertEqual(problems_plan_and_aggregate(self.ci), [])

    def test_the_plan_triggers_cover_nightly_dispatch_and_labels(self):
        on = triggers(self.ci)
        self.assertIn("schedule", on)
        self.assertIn("workflow_dispatch", on)
        self.assertTrue({"labeled", "unlabeled", "synchronize"} <= set(on["pull_request"]["types"]))

    def test_script_calls_match_argparse(self):
        calls = script_calls(self.ci) + script_calls(self.smoke)
        found = {c[2].split("/")[-1] for c in calls}
        self.assertTrue({"check_skips.py", "check_wheel.py", "check_release.py"} <= found, found)
        self.assertEqual(problems_script_calls(self.wfs), [])

    def test_emitted_and_used_flags_exist(self):
        # twarde dowody na pomocy rzeczywistych skryptów
        for flag in ("--system", "--mode", "--emit", "--partial"):
            self.assertIn(flag, help_text("check_skips.py"))
        for flag in ("--tag", "--version"):
            self.assertIn(flag, help_text("check_release.py"))

    def test_path_patterns_have_bash(self):
        for name, wf in self.wfs.items():
            self.assertEqual(problems_shell(wf, name), [])

    def test_contracts_k9_k13(self):
        self.assertEqual(problems_contracts(self.ci, self.smoke), [])

    def test_the_boundaries_job_reports_and_uploads_the_graph(self):
        self.assertEqual(problems_boundaries(self.ci), [])

    def test_uses_pinned(self):
        self.assertEqual(problems_uses(self.wfs), [])

    @unittest.skipUnless(shutil.which("bash"), "brak bash w PATH: nie można uruchomić bash -n")
    def test_embedded_bash_syntax(self):
        self.assertEqual(problems_bash_syntax(self.wfs, shutil.which("bash")), [])

    def test_pwsh_steps_that_expect_a_failure_end_with_exit_0(self):
        self.assertEqual(problems_pwsh_expected_failures(self.wfs), [])
        # the rule is not empty: at least the foreign skillsync and the running server steps expect a non-zero code
        expecting = [s.get("name") for wf in self.wfs.values() for job in wf["jobs"].values() for s in pwsh_steps(job)
                     if EXPECTS_NONZERO_RE.search(s["run"])]
        self.assertGreaterEqual(len(expecting), 2, expecting)

    def test_release_smoke_installs_with_install_ps1_from_the_tag(self):
        self.assertEqual(problems_release_ps1(self.smoke, DOCS_INSTALLATION.read_text(encoding="utf-8")), [])

    def test_install_smoke_refuses_the_update_while_a_server_runs(self):
        self.assertEqual(problems_server_block(self.ci), [])

    def test_ui_verify_e2e_step_runs_chrome_without_the_sandbox_and_names_failed_tests(self):
        # Ubuntu 24.04 runners restrict unprivileged user namespaces, so Chrome with its sandbox does not start: the test step sets the test-only
        # variable (the product keeps the sandbox on) and, on a failure, prints the names of the failed tests (the tail of the log has none).
        step = next(s for job in self.ci["jobs"].values() for s in job.get("steps", []) if s.get("name") == "ui-verify E2E (Chrome)")
        self.assertEqual(step["env"].get("UI_VERIFY_NO_SANDBOX"), "1")
        self.assertIn("not ok", step["run"])
        self.assertIn("css_scope", step["run"])


class MutationTests(unittest.TestCase):
    """Dowód, że kontrole potrafią paść: mutacje kopii w pamięci."""

    @classmethod
    def setUpClass(cls):
        cls.ci = load("ci.yml")
        cls.smoke = load("release-smoke.yml")

    def mut(self):
        return copy.deepcopy(self.ci), copy.deepcopy(self.smoke)

    def test_the_full_matrix_has_thirteen_cells(self):
        self.assertEqual(len(ci_plan.full_cells()), 13)
        self.assertEqual(len(expand_matrix({"os": ["a", "b"], "mode": ["x"], "exclude": [{"os": "b"}], "include": [{"os": "c"}]})), 2)

    def test_the_informational_cells_come_from_the_plan_and_the_expression_is_exact(self):
        self.assertEqual(self.ci["jobs"]["test"]["continue-on-error"], TEST_CONTINUE_ON_ERROR)
        self.assertEqual({c for c in ci_plan.full_cells() if not ci_plan.informational(c) and c[0] != "ubuntu-latest"}, {("macos-latest", "3.13", "copy")})
        self.assertTrue(all(ci_plan.informational(c) for c in ci_plan.full_cells() if c[0] == "windows-latest" or c[1] == "3.14"))
        ci, _ = self.mut()
        ci["jobs"]["test"]["continue-on-error"] = "${{ matrix.os == 'windows-latest' || matrix.python == '3.14' }}"   # the old expression: macOS cells would block
        self.assertTrue(problems_matrix(ci))
        ci, _ = self.mut()
        ci["jobs"]["test"]["continue-on-error"] = False
        self.assertTrue(problems_matrix(ci))

    def test_drop_matrix_combination(self):
        ci, _ = self.mut()
        self.assertEqual(problems_matrix(ci, ci_plan.full_cells()), [])
        cells = [c for c in ci_plan.full_cells() if c != ("macos-latest", "3.12", "symlink")]
        self.assertEqual(len(cells), len(ci_plan.full_cells()) - 1)
        self.assertTrue(problems_matrix(ci, cells))

    def test_a_third_or_another_macos_cell_is_a_problem(self):
        ci, _ = self.mut()
        cells = ci_plan.full_cells()
        self.assertEqual(problems_matrix(ci, cells), [])
        self.assertTrue(problems_matrix(ci, cells + [("macos-latest", "3.11", "symlink")]))
        swapped = [("macos-latest", "3.12", "copy") if c == ("macos-latest", "3.12", "symlink") else c for c in cells]
        self.assertNotEqual(swapped, cells)
        self.assertEqual(len(swapped), len(cells))      # the same number of cells: only the set tells them apart
        self.assertTrue(any("zbiór kombinacji" in error for error in problems_matrix(ci, swapped)))

    def test_remove_windows_exclusion(self):
        ci, _ = self.mut()
        self.assertTrue(problems_matrix(ci, ci_plan.full_cells() + [("windows-latest", "3.11", "symlink")]))

    def test_matrix_not_taken_from_the_plan(self):
        ci, _ = self.mut()
        ci["jobs"]["test"]["strategy"]["matrix"] = {"os": ["ubuntu-latest"]}
        self.assertTrue(problems_matrix(ci))

    def test_plan_and_aggregate_mutations(self):
        ci, _ = self.mut()
        ci["jobs"]["tests"]["if"] = "success()"
        self.assertTrue(problems_plan_and_aggregate(ci))
        ci, _ = self.mut()
        ci["jobs"]["tests"]["needs"] = ["test"]
        self.assertTrue(problems_plan_and_aggregate(ci))
        ci, _ = self.mut()
        ci["jobs"]["plan"]["steps"][0]["with"]["persist-credentials"] = True
        self.assertTrue(problems_plan_and_aggregate(ci))
        ci, _ = self.mut()
        ci["jobs"]["plan"]["steps"][-1]["run"] += ' --head-ref "${{ github.head_ref }}"'
        self.assertTrue(problems_plan_and_aggregate(ci))
        ci, _ = self.mut()
        ci["permissions"] = {"contents": "write"}
        self.assertTrue(problems_plan_and_aggregate(ci))
        ci, _ = self.mut()
        ci["jobs"]["plan"]["steps"][0]["with"]["fetch-depth"] = 1
        self.assertTrue(problems_plan_and_aggregate(ci))
        ci, _ = self.mut()
        ci["jobs"]["tests"]["steps"][-1]["run"] += " || true"
        self.assertTrue(problems_plan_and_aggregate(ci))
        ci, _ = self.mut()
        ci["jobs"]["tests"]["steps"][-1]["continue-on-error"] = True
        self.assertTrue(problems_plan_and_aggregate(ci))

    def test_the_shard_is_not_run_with_python_m_unittest(self):
        ci, smoke = self.mut()
        step = next(s for s in ci["jobs"]["test"]["steps"] if s.get("name") == "Unit tests")
        step["run"] = step["run"].replace("scripts/ci_run_modules.py $DURATIONS $names", "-m unittest $names -v $DURATIONS")
        self.assertTrue(problems_contracts(ci, smoke))

    def test_continue_on_error_and_concurrency_are_pinned_exactly(self):
        ci, _ = self.mut()
        ci["jobs"]["test"]["continue-on-error"] = "${{ matrix.os == 'windows-latest' }}"      # 3.14 would block
        self.assertTrue(problems_matrix(ci))
        ci, _ = self.mut()
        ci["jobs"]["test"]["continue-on-error"] = True
        self.assertTrue(problems_matrix(ci))
        ci, _ = self.mut()
        ci["concurrency"]["cancel-in-progress"] = True       # a push to main would cancel the nightly run
        self.assertTrue(problems_matrix(ci))
        ci, _ = self.mut()
        ci["concurrency"]["group"] = "ci-${{ github.ref }}"
        self.assertTrue(problems_matrix(ci))

    def test_boundaries_mutations(self):
        def upload(job):
            return next(s for s in job["steps"] if str(s.get("uses", "")).startswith("actions/upload-artifact@"))

        for name, change in {
            "softened": lambda job: job.update({"continue-on-error": True}),
            "no always": lambda job: upload(job).pop("if"),
            "tag pin": lambda job: upload(job).update(uses="actions/upload-artifact@v7"),
            "no upload": lambda job: job["steps"].remove(upload(job)),
            "no summary": lambda job: job["steps"][-2].update(run=job["steps"][-2]["run"].replace("GITHUB_STEP_SUMMARY", "RUNNER_TEMP")),
        }.items():
            with self.subTest(name):
                ci, _ = self.mut()
                change(ci["jobs"]["boundaries"])
                self.assertTrue(problems_boundaries(ci))

    def test_rename_job(self):
        ci, smoke = self.mut()
        ci["jobs"]["install-smoke-x"] = ci["jobs"].pop("install-smoke")
        self.assertTrue(problems_job_names(ci, smoke))

    def test_tag_trigger_removed(self):
        ci, smoke = self.mut()
        key = True if True in smoke else "on"
        smoke[key]["push"]["tags"] = ["release-*"]
        self.assertTrue(problems_job_names(ci, smoke))

    def test_timeout_and_concurrency(self):
        ci, _ = self.mut()
        ci["jobs"]["test"]["timeout-minutes"] = 75
        self.assertTrue(problems_matrix(ci))
        ci, _ = self.mut()
        ci["jobs"]["test"]["timeout-minutes"] = 45
        self.assertTrue(problems_matrix(ci))
        ci, _ = self.mut()
        ci["jobs"]["test"]["timeout-minutes"] = "${{ matrix.os == 'windows-latest' && 75 || 45 }}"  # macOS back at 45
        self.assertTrue(problems_matrix(ci))
        ci, _ = self.mut()
        ci["jobs"]["test"]["timeout-minutes"] = "${{ matrix.os == 'windows-latest' && 60 || matrix.os == 'macos-latest' && 45 || 30 }}"  # the limits of 1.7.0
        self.assertTrue(problems_matrix(ci))
        ci, _ = self.mut()
        ci["concurrency"]["cancel-in-progress"] = False
        self.assertTrue(problems_matrix(ci))

    def test_nonexistent_flag(self):
        ci, smoke = self.mut()
        for step in ci["jobs"]["test"]["steps"]:
            if "check_skips.py" in step.get("run", "") and "--emit" not in step["run"]:
                step["run"] = step["run"].replace("$PARTIAL", "$PARTIAL --nieistniejaca-flaga")
        self.assertTrue(problems_script_calls({"ci.yml": ci, "release-smoke.yml": smoke}))

    def test_nonexistent_script(self):
        ci, smoke = self.mut()
        ci["jobs"]["release-check"]["steps"][-1]["run"] += "\npython scripts/brak_takiego.py"
        self.assertTrue(problems_script_calls({"ci.yml": ci}))

    def test_missing_bash_shell(self):
        ci, _ = self.mut()
        del ci["jobs"]["install-smoke"]["defaults"]
        self.assertTrue(problems_shell(ci, "ci.yml"))

    def test_contract_mutations(self):
        ci, smoke = self.mut()
        del ci["jobs"]["test"]["env"]["SKILLSYNC_NO_SYMLINK"]
        self.assertTrue(problems_contracts(ci, smoke))
        ci, smoke = self.mut()
        ci["jobs"]["e2e"]["runs-on"] = "windows-latest"
        self.assertTrue(problems_contracts(ci, smoke))
        ci, smoke = self.mut()
        smoke["jobs"]["release-smoke"]["steps"][3]["run"] = "python scripts/check_release.py"
        self.assertTrue(problems_contracts(ci, smoke))

    def test_unpinned_uses(self):
        ci, smoke = self.mut()
        ci["jobs"]["test"]["steps"][0]["uses"] = "actions/checkout@main"
        self.assertTrue(problems_uses({"ci.yml": ci}))

    def _step(self, wf, job, needle):
        return next(s for s in wf["jobs"][job]["steps"] if needle in str(s.get("run", "")))

    def test_pwsh_expected_failure_mutations(self):
        def drop_exit(step):
            step["run"] = step["run"].rstrip("\n").rsplit("\n", 1)[0] + "\n"
        mutations = {
            "foreign: no exit 0": ("install-smoke", "refuses a foreign", drop_exit),
            "server: no exit 0": ("install-smoke", "dashboard serve", drop_exit),
            "foreign: native errors throw": ("install-smoke", "refuses a foreign",
                                             lambda s: s.update(run=s["run"].replace(PSNATIVE_OFF, ""))),
            "server: native errors throw": ("install-smoke", "dashboard serve", lambda s: s.update(run=s["run"].replace(PSNATIVE_OFF, ""))),
            "exit 0 inside the try": ("install-smoke", "dashboard serve",
                                      lambda s: s.update(run=s["run"].replace("} finally {", "exit 0\n} finally {").rstrip("\n").rsplit("\n", 1)[0])),
            "the switch only in a comment": ("install-smoke", "dashboard serve",
                                             lambda s: s.update(run=s["run"].replace(PSNATIVE_OFF, "# " + PSNATIVE_OFF))),
            "Windows PowerShell without exit 0": ("install-smoke", "refuses a foreign",
                                                  lambda s: (drop_exit(s), s.update(shell="powershell"))),
            "a new expectation without exit 0": ("install-smoke", "without uv on PATH",
                                                 lambda s: s.update(run=s["run"] + "if ($LASTEXITCODE -ne 3) { throw 'x' }\n")),
        }
        for label, (job, needle, mutate) in mutations.items():
            with self.subTest(mutation=label):
                ci, smoke = self.mut()
                mutate(next(s for s in ci["jobs"][job]["steps"] if needle in str(s.get("name", "")) + str(s.get("run", ""))))
                self.assertTrue(problems_pwsh_expected_failures({"ci.yml": ci, "release-smoke.yml": smoke}))

    def test_release_ps1_mutations(self):
        docs = DOCS_INSTALLATION.read_text(encoding="utf-8")
        line = documented_one_liner(docs)
        self.assertIsNotNone(line)

        def sub(old, new):
            return lambda s: s.update(run=s["run"].replace(old, new))
        mutations = {
            "every system": lambda s: s.pop("if"),
            "bash": lambda s: s.update(shell="bash"),
            "interpolated tag": sub("$env:TAG/install.ps1 | iex", "${{ github.ref_name }}/install.ps1 | iex"),
            "no env": lambda s: s.pop("env"),
            "other one-liner": sub("exit (Get-Variable LASTEXITCODE -ValueOnly)", "exit $LASTEXITCODE"),
            "no NoProfile": sub("powershell -NoProfile -ExecutionPolicy", "powershell -ExecutionPolicy"),
            "local wheel": sub("$env:SKILLSYNC_NO_SETUP = '1'", "$env:SKILLSYNC_NO_SETUP = '1'\n$env:SKILLSYNC_INSTALL_SPEC = 'x.whl'"),
            "no uninstall": sub("uv tool uninstall skillsync", "uv --version"),
            "own HOME missing": sub("$env:USERPROFILE =", "$env:USERPROFILE_X ="),
            "setup in the one-liner": sub("$env:SKILLSYNC_NO_SETUP = '1'", "$env:SKILLSYNC_NO_SETUP = ''"),
            "no exit code check": sub("if ($LASTEXITCODE -ne 0) { throw \"the one-liner", "if ($false) { throw \"the one-liner"),
            "no version check": sub("-ne $expected", "-ne $actual"),
            "no script block form": sub("[scriptblock]::Create(", "[string]::Concat("),
            "no --yes": sub("--yes", "--org x"),
            "no layers check": sub("layers check", "layers list"),
        }
        for label, mutate in mutations.items():
            with self.subTest(mutation=label):
                _, smoke = self.mut()
                mutate(self._step(smoke, "release-smoke", "install.ps1"))
                self.assertTrue(problems_release_ps1(smoke, docs))
        with self.subTest(mutation="moved before the version check"):
            _, smoke = self.mut()
            steps = smoke["jobs"]["release-smoke"]["steps"]
            step = self._step(smoke, "release-smoke", "install.ps1")
            steps.insert(3, steps.pop(steps.index(step)))
            self.assertTrue(problems_release_ps1(smoke, docs))
        with self.subTest(mutation="the documented line changed"):
            _, smoke = self.mut()
            self.assertTrue(problems_release_ps1(smoke, docs.replace("| iex; exit (Get-Variable", "| iex; exit (Get-Variable -Name")))
        with self.subTest(mutation="no step"):
            _, smoke = self.mut()
            steps = smoke["jobs"]["release-smoke"]["steps"]
            steps.remove(self._step(smoke, "release-smoke", "install.ps1"))
            self.assertTrue(problems_release_ps1(smoke, docs))

    def test_server_block_mutations(self):
        def sub(old, new, count=-1):
            return lambda s: s.update(run=s["run"].replace(old, new, count))
        mutations = {
            "every system": lambda s: s.pop("if"),
            "no detach": sub("--detach", ""),
            "no port": sub("--port $port", ""),
            "no live server check": sub("(Get-LiveServers) -ne 1", "$false"),
            "expects 0 while a server runs": sub("$LASTEXITCODE -ne 2", "$LASTEXITCODE -ne 0"),
            "no --version after the refusal": sub("--version", "--help"),
            "no stop variable": sub("$env:SKILLSYNC_INSTALL_STOP_SERVERS = '1'", "$env:SKILLSYNC_INSTALL_STOP_SERVERS = ''"),
            "server left running": sub("(Get-LiveServers) -ne 0", "$false"),
            "no finally": sub("} finally {", "}\n& {"),
            "no stop in finally": sub("servers stop --all", "servers list"),
            "shared home": sub("$env:LOCALAPPDATA =", "$LOCALAPPDATA ="),
            "no wheel": sub("$env:SKILLSYNC_INSTALL_SPEC = $wheel", "$env:SKILLSYNC_INSTALL_SPEC = ''"),
            "no PATH check": sub("Get-Command skillsync", "Get-Command uv"),
            "no servers list": sub("servers list --json", "servers list"),
        }
        for label, mutate in mutations.items():
            with self.subTest(mutation=label):
                ci, _ = self.mut()
                mutate(self._step(ci, "install-smoke", "dashboard serve"))
                self.assertTrue(problems_server_block(ci))
        with self.subTest(mutation="after the uninstall"):
            ci, _ = self.mut()
            steps = ci["jobs"]["install-smoke"]["steps"]
            steps.append(steps.pop(steps.index(self._step(ci, "install-smoke", "dashboard serve"))))
            self.assertTrue(problems_server_block(ci))
        with self.subTest(mutation="no step"):
            ci, _ = self.mut()
            ci["jobs"]["install-smoke"]["steps"].remove(self._step(ci, "install-smoke", "dashboard serve"))
            self.assertTrue(problems_server_block(ci))

    @unittest.skipUnless(shutil.which("bash"), "brak bash w PATH")
    def test_bash_syntax_error_detected(self):
        ci, _ = self.mut()
        ci["jobs"]["leakcheck"]["steps"][-1]["run"] = "if [ -f x ]; then echo"
        self.assertTrue(problems_bash_syntax({"ci.yml": ci}, shutil.which("bash")))


class PrTextWorkflowTests(unittest.TestCase):
    """DEBT-142 A4 (D49): `pr-text.yml` scans the title and the description of a pull request with `leakcheck --text`."""

    @classmethod
    def setUpClass(cls):
        cls.wf = load("pr-text.yml")
        cls.job = cls.wf["jobs"]["pr-text"]

    def test_it_runs_on_edits_of_the_description_and_has_no_write_permissions(self):
        pull = triggers(self.wf)["pull_request"]
        self.assertTrue({"opened", "edited", "reopened", "synchronize"} <= set(pull["types"]), pull)
        self.assertEqual(self.wf["permissions"], {"contents": "read"})
        # `edited` also fires when the base branch changes; whatever starts it, the job has no secrets and no write token
        dump = yaml.safe_dump(self.wf)
        self.assertNotIn("secrets.", dump)
        self.assertNotIn("GITHUB_TOKEN", dump)
        self.assertNotIn("pull_request_target", dump)
        self.assertNotIn("permissions", self.job, "the job does not widen the workflow permissions")

    def test_the_text_reaches_the_script_only_through_environment_variables(self):
        env = self.job["env"]
        self.assertIn("github.event.pull_request.title", env["PR_TITLE"])
        self.assertIn("github.event.pull_request.body", env["PR_BODY"])
        for step in steps_of(self.job):
            run = step.get("run", "")
            self.assertNotIn("github.event", run, step)      # no interpolation of attacker-controlled text in a script
            self.assertNotIn("${{", run, step)

    def test_the_tool_and_the_additions_come_from_the_base_branch(self):
        checkout = next(step for step in steps_of(self.job) if str(step.get("uses", "")).startswith("actions/checkout"))
        self.assertIn("pull_request.base.sha", checkout["with"]["ref"])
        self.assertIs(checkout["with"]["persist-credentials"], False)
        script = " ".join(step.get("run", "") for step in steps_of(self.job))
        self.assertIn("leakcheck", script)
        self.assertIn("--text", script)
        self.assertIn("--no-config", script)
        self.assertIn(".leakguard/patterns.yaml", script)

    def test_it_runs_only_in_the_public_repository_and_does_not_start_the_test_matrix(self):
        self.assertIn("github.repository == 'BATUSystems/skillsync'", self.job["if"])
        self.assertNotIn("matrix", self.job.get("strategy", {}))
        self.assertLessEqual(self.job["timeout-minutes"], 15)

    def test_actions_are_pinned_like_in_the_other_workflows(self):
        self.assertEqual(problems_uses({"pr-text.yml": self.wf}), [])

    def test_the_script_is_valid_bash_and_the_command_flags_exist(self):
        script = "\n".join(step.get("run", "") for step in steps_of(self.job))
        bash = shutil.which("bash")
        if bash:
            self.assertEqual(subprocess.run([bash, "-n"], input=script, text=True, capture_output=True).returncode, 0)
        help_text = subprocess.run([sys.executable, str(ROOT / "skillsync"), "leakcheck", "--help"], capture_output=True,
                                   text=True).stdout
        for flag in ("--text", "--no-config", "--json"):                 # --target-patterns is a hidden flag (ci.yml uses it too)
            self.assertIn(flag, help_text)


class CrashDiagnosticsTests(unittest.TestCase):
    """A Python crash in the `test` jobs leaves evidence: a faulthandler traceback in the log and, on macOS, the system crash reports."""

    def test_crash_diagnostics_and_their_mutations(self):
        def problems(ci):
            job = ci["jobs"]["test"]
            steps = steps_of(job)
            unit = next(s for s in steps if s.get("name") == "Unit tests")
            errs = [] if (unit.get("env") or {}).get("PYTHONFAULTHANDLER") == "1" else ["PYTHONFAULTHANDLER"]
            uploads = [s for s in steps if str(s.get("uses", "")).startswith("actions/upload-artifact@")]
            if len(uploads) != 1:
                return errs + ["upload step count"]
            step, args = uploads[0], uploads[0].get("with") or {}
            if step["uses"] != "actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9":   # v7.0.2
                errs.append("pin")
            if step.get("if") != "failure() && runner.os == 'macOS'":
                errs.append("condition")
            if any("run" in s for s in steps[steps.index(step):]):
                errs.append("order: the upload follows every `run` step")
            if args.get("path") != "~/Library/Logs/DiagnosticReports":
                errs.append("path")
            # Unique within a run: one name per matrix combination and per attempt (a re-run keeps the earlier artifacts).
            for part in ("matrix.os", "matrix.python", "matrix.mode", "github.run_attempt"):
                if "${{ " + part + " }}" not in str(args.get("name")):
                    errs.append("name: " + part)
            if args.get("if-no-files-found") not in ("warn", "ignore"):
                errs.append("if-no-files-found")
            if not 1 <= args.get("retention-days", 0) <= 14:
                errs.append("retention-days")
            if ci.get("permissions") != {"contents": "read"} or "permissions" in job:
                errs.append("permissions")
            return errs

        ci = load("ci.yml")
        self.assertEqual(problems(ci), [])
        mutations = {
            "no variable": lambda steps, unit, upload: unit.pop("env"),
            "variable off": lambda steps, unit, upload: unit["env"].update(PYTHONFAULTHANDLER=""),
            "no upload": lambda steps, unit, upload: steps.remove(upload),
            "no condition": lambda steps, unit, upload: upload.pop("if"),
            "any system": lambda steps, unit, upload: upload.update({"if": "failure()"}),
            "success too": lambda steps, unit, upload: upload.update({"if": "always() && runner.os == 'macOS'"}),
            "either": lambda steps, unit, upload: upload.update({"if": "failure() || runner.os == 'macOS'"}),
            "tag pin": lambda steps, unit, upload: upload.update(uses="actions/upload-artifact@v7"),
            "other path": lambda steps, unit, upload: upload["with"].update(path="~/Library/Logs"),
            "shared name": lambda steps, unit, upload: upload["with"].update(name="crash-reports"),
            "no reports fail": lambda steps, unit, upload: upload["with"].update({"if-no-files-found": "error"}),
            "default retention": lambda steps, unit, upload: upload["with"].pop("retention-days"),
            "before the tests": lambda steps, unit, upload: steps.insert(0, steps.pop(steps.index(upload))),
        }
        for label, mutate in mutations.items():
            with self.subTest(mutation=label):
                changed = copy.deepcopy(ci)
                steps = changed["jobs"]["test"]["steps"]
                mutate(steps, next(s for s in steps if s.get("name") == "Unit tests"),
                       next(s for s in steps if str(s.get("uses", "")).startswith("actions/upload-artifact@")))
                self.assertTrue(problems(changed))


if __name__ == "__main__":
    unittest.main()
