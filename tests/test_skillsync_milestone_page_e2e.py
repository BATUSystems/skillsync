"""CORE-2100 F5.4: the milestone view of the status page in a real browser (spec K9, K10, K13, K14, K20, K21, K23; mockup `milestone-page`).
Since CORE-2120-KOKPIT-PLANY the page navigates by the list of plans (`#wplans`: the permanent items „Milestone’y” and „Zakończone”, the plans, the folded
section „Inne worktree”; addresses `?p=<id>`, `?view=milestones`, `?view=done`; the old `?tab=<id>` is redirected) and not by a row of worktree tabs.
A plan of a served worktree names it in its `Katalog:` line (`plan_text(..., directory)`), so that choosing it opens the page of that worktree.

A real `skillsync dashboard serve` of a temporary git repository (main checkout with `docs/milestones`, `docs/releases.md` and plans; an
attached, an unattached and an excluded worktree), a headless Chrome of its own and node scenarios over CDP. Behaviour is observed in the
page, in the answers the browser received and in the files; the drivers are `tests/e2e/prototype/lib.mjs`, `tests/e2e/unified/common.mjs`,
`tests/e2e/unified/harness.py` and `tests/unified_helpers.py`.

Enabled like the other Chrome tests of the repository (skipped, with the reason, when something is missing):
- `SKILLSYNC_E2E_CHROME`   Chrome or Chromium binary (headless).
- node >= 22 (`SKILLSYNC_TEST_NODE` or `node` from PATH) and git.
- `SKILLSYNC_TEST_DASHBOARD_PORTS`  pool of the server and of the debugging port of the browser (never 9222).
- `SKILLSYNC_E2E_EVIDENCE` optional: results, answers of the server and screenshots are copied there.

    SKILLSYNC_E2E_CHROME=/usr/bin/google-chrome-stable python3 -m unittest tests.test_skillsync_milestone_page_e2e

Secrets are put together at run time. Processes are ended by their own PID.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
UNIFIED = HERE / "e2e" / "unified"
for _entry in (str(ROOT), str(HERE), str(UNIFIED)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

_PORTS = "SKILLSYNC_TEST_DASHBOARD_PORTS"
_had_ports = _PORTS in os.environ
import harness  # noqa: E402
if not _had_ports:   # the harness sets a default pool at import: it must not move the pool of the other modules of a discover run
    os.environ.pop(_PORTS, None)
from tmp_paths import descend  # noqa: E402
import unified_helpers  # noqa: E402
from unified_helpers import APPROVER, APPROVER_PASSWORD, CLI, PLAN, RUN_ID, UnifiedCase, free_port, port_pool, write  # noqa: E402

CHROME = os.environ.get("SKILLSYNC_E2E_CHROME")
NODE = os.environ.get("SKILLSYNC_TEST_NODE") or shutil.which("node")


def node_major(binary) -> int:
    if not binary:
        return 0
    try:
        out = subprocess.run([binary, "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20).stdout
        return int(re.match(r"v(\d+)", out.strip()).group(1))
    except (OSError, AttributeError, ValueError, subprocess.SubprocessError):
        return 0


EXAMPLE = HERE / "fixtures" / "milestone" / "example" / "docs"
ATTACHED, UNATTACHED, EXCLUDED = "katalog-widok", "tagi-proba", "tajny-eksport"
EXCLUDED_PLAN = "plan-kanarek-wykluczony"
EMAIL = "kanarek.opinia@example.com"
FOREIGN_PATH = "/srv/kanarek-dom/osoba/notatki-kanarek.md"
HOSTILE_HOST = "kanarek-zewnetrzny.invalid"
LONG_WORD = "dlugieslowobezspacji" * 8


def payload(name: str) -> str:
    """Text of a hostile file: runs `__pwn(name)` or loads from another host if it ever becomes HTML (no `|`: it stands in tables)."""
    return (f'HX-{name} <img src=x onerror="window.__pwn(\'{name}\')"><script>window.__pwn(\'{name}-s\')</script>'
            f' <img src="https://{HOSTILE_HOST}/{name}.png"> [odnosnik-{name}](javascript:window.__pwn(\'{name}-a\'))')


def secrets_of_the_run() -> dict:
    """Fake credentials, assembled here so that no scanner finds a literal."""
    return {"github": "ghp" + "_" + "Kn4r3k" * 6, "password": "".join(("Tajne", "Haslo", "Kanarek", "7391")),
            "excluded": "ghp" + "_" + "Wy1u5z" * 6}


def plan_text(title: str, ref: str | None, directory: str | None = None) -> str:
    """`directory`: the name of the worktree for the `Katalog:` line; with it the plan is linked to that worktree (state `linked`), so the list of plans
    opens the page of the worktree (without it the plan has no realisation and is read as a document)."""
    line = f"Milestone: {ref}\n" if ref else ""
    where = f"Katalog: worktree {directory}\n" if directory else ""
    return f"# Plan: {title}\n\nStatus: in_progress\n{where}{line}\n## Progress\n\n- [ ] S1 krok\n"


@unittest.skipUnless(CHROME and os.path.exists(CHROME or ""), "set SKILLSYNC_E2E_CHROME to a Chrome/Chromium binary")
@unittest.skipUnless(node_major(NODE) >= 22, "node >= 22 (global WebSocket) required: set SKILLSYNC_TEST_NODE")
@unittest.skipUnless(shutil.which("git"), "set up git: the project of the test is a git repository with worktrees")
class MilestonePageBrowserTests(UnifiedCase):
    """One project, one server and one Chrome per test."""

    ACCOUNTS = ((APPROVER, "approver", APPROVER_PASSWORD, "pseudonim-ap"),)

    # --- the project

    def git(self, *args: str, cwd: Path | None = None) -> None:
        env = dict(self.env, GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0")
        done = subprocess.run(["git", "-c", "user.name=Tester", "-c", "user.email=tester@example.com", "-c", "commit.gpgsign=false",
                               "-c", "core.hooksPath=" + os.devnull, *args], cwd=str(cwd or self.project), env=env, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=60, stdin=subprocess.DEVNULL)
        self.assertEqual(done.returncode, 0, f"git {args}: {done.stderr}")

    def build_project(self, root: Path, mode: str) -> None:
        """The base of every scenario: a real repository with one commit, a plan that can wait for CP; no milestone file yet."""
        root.mkdir()
        self.git("init", "-q", "-b", "main", cwd=root)
        write(root / ".gitignore", ".skillsync/\n")
        write(root / "README.md", "# projekt\n")
        self.git("add", ".gitignore", "README.md", cwd=root)
        self.git("commit", "-q", "-m", "start", cwd=root)
        fixtures = HERE / "fixtures" / "dashboard_server"
        for rel, source in ((PLAN, "plan.md"), ("docs/specs/demo-etap-1.md", "spec.md"),
                            (f".skillsync/runs/{RUN_ID}/checkpoints.md", "checkpoints.md")):
            body = (fixtures / source).read_text(encoding="utf-8")
            if rel == PLAN:   # the plan of the main directory: without `Katalog:` it is `none`, a page of a document; with it the list opens the page of the main checkout
                body = body.replace("Status: in_progress\n", "Status: in_progress\nKatalog: główny\n", 1)
                assert "Katalog: główny" in body
            write(descend(root, rel), body)
        self.set_delivery(root, mode)

    def worktree(self, name: str, ref: str | None, *, plan: str = "plan-paczki", title: str = "Widok szczegolow", attach: bool = False,
                 exclude: bool = False, link: bool = True) -> Path:
        path = descend(self.tmp, name)
        self.git("worktree", "add", "-q", "-b", f"feature/{name}", str(path))
        linked = name if attach and link and not exclude else None   # a served worktree names itself; the excluded one and the unattached one stay unlinked
        write(descend(path, f"docs/plans/{plan}.md"), plan_text(title, ref, linked))
        if attach:
            done = self.cli("dashboard", "attach", str(path))
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        if exclude:
            write(path / ".skillsync" / "no-dashboard", "")
        return path

    def milestone_files(self) -> None:
        shutil.copytree(EXAMPLE, self.project / "docs", dirs_exist_ok=True)

    def edit(self, rel: str, old: str, new: str) -> None:
        target = descend(self.project, rel)
        text = target.read_text(encoding="utf-8")
        self.assertIn(old, text, rel)
        write(target, text.replace(old, new, 1))

    def chain(self, last: int) -> None:
        """M5..M<last>, each after the one before (the first after M3): one more layer each."""
        for number in range(5, last + 1):
            before = 3 if number == 5 else number - 1
            write(descend(self.project, f"docs/milestones/M{number}-etap.md"),
                  f"# Milestone M{number}: Dalszy etap numer {number} o dluzszej nazwie\n\nStatus: planned\nZależy od: M{before}\nŹródło: opis\n\n"
                  "## Paczki\n\n| Id | Paczka | Wydanie | Zależy od | Obszar plików | Ryzyko | Spec / plan | Odbiór |\n|---|---|---|---|---|---|---|---|\n"
                  f"| P1 | Paczka {number} | | — | `x{number}/**` | low | | |\n")

    def rich_project(self) -> dict:
        """The files of the mockup in small: three worktrees (attached, unattached, excluded), hostile and secret texts, a tracker read."""
        secret = secrets_of_the_run()
        self.milestone_files()
        m2, m3 = "docs/milestones/M2-katalog.md", "docs/milestones/M3-raporty.md"
        self.edit(m2, "Źródło: opis", "Źródło: opis\nZgłoszenie: github:demo/repo#7")
        self.edit(m2, "| P4 | Eksport |", f"| P4 | Eksport {payload('paczka')} |")
        self.edit(m2, "| B1 | Wygląd eksportu |", f"| B1 | Wygląd eksportu {payload('bramka')} |")
        self.edit(m2, "- 2026-01-20: „Katalog w dwóch wydaniach.” Skutek: dwa wydania.",
                  "- 2026-01-20: „Katalog w dwóch wydaniach.” Skutek: dwa wydania.\n"
                  f"- 2026-02-07: „SASIAD-opinii pisze {EMAIL} o {FOREIGN_PATH} klucz token={secret['github']} oraz {payload('opinia')}” Skutek: x.")
        self.edit(m2, "| D1 | 2026-02-07 10:00 +01:00 | P5 potrzebna? | „nie teraz” | rozmowa |",
                  "| D1 | 2026-02-07 10:00 +01:00 | P5 potrzebna? | „nie teraz” | rozmowa |\n"
                  f"| D2 | 2026-02-18 13:05 +01:00 | SASIAD-dziennika password: {secret['password']} | „{payload('dziennik')} {LONG_WORD}” | rozmowa |")
        self.edit(m3, "# Milestone M3: Raporty", f"# Milestone M3: Raporty {payload('tytul')}")
        self.edit("docs/milestones/M1-fundament.md", "Źródło: opis", f"Źródło: opis\nZgłoszenie: {payload('zgloszenie')}")
        self.edit("docs/releases.md", "## Wydanie 2.2.0", f"SASIAD-wydan token: {secret['github']} {payload('wydanie')}\n\n## Wydanie 2.2.0")
        write(self.project / "docs" / "notatki.md", "# Notatki prywatne KANAREK-NOTATKI\n")
        write(self.project / ".skillsync" / "milestone-tracker.json", json.dumps({"schema": 1, "milestones": {"M2": {
            "key": "github:demo/repo#7", "state": f"HX-stan <img src=x onerror=\"window.__pwn('tracker')\"> password: {secret['password']}",
            "readAt": "2026-03-02T09:15:00+01:00", "drift": False}}}))
        paths = {
            "attached": self.worktree(ATTACHED, "M2/P3", attach=True),
            "unattached": self.worktree(UNATTACHED, "M2/P4", plan="plan-eksportu", title="Eksport token: " + secret["github"]),
            "excluded": self.worktree(EXCLUDED, "M4/P1", plan=EXCLUDED_PLAN, title="Tajny " + secret["excluded"], attach=True, link=False),
        }
        write(paths["excluded"] / ".skillsync" / "no-dashboard", "")
        # a copy of a milestone file in a worktree: only the source checkout is read (K20)
        write(descend(paths["attached"], "docs/milestones/M2-katalog.md"), "# Milestone M2: KOPIA-Z-WORKTREE\n\nStatus: done\n")
        self.session_waits_for("CP")
        return {**paths, "secrets": secret}

    # --- server and browser

    def start(self) -> object:
        """The project server (every attached worktree a tab). No `--layer` (with it `serve` is a `standalone` server of one tab): the layer comes
        from the config of the isolated machine. No `--prototype-port` (a flag of settings): the page port is chosen such that the automatic port
        of the prototypes (page + 2) stays in the pool."""
        pool = port_pool()
        for page in pool:
            if page + 2 in pool and all(self.is_free(port) for port in (page, page + 2)):
                break
        else:
            self.fail("no two free ports for the server in the pool")
        library = (ROOT / "library").as_posix()
        write(Path(self.env["SKILLSYNC_CONFIG"]), json.dumps({
            "layers": [{"id": "core", "kind": "core", "path": library, "source": library}], "layer_rules": [{"match": ["**"], "use": ["core"]}]}))
        with mock.patch.object(unified_helpers, "LAYER", []):
            self.server_ = self.serve(port=page)
        reply = self.server_.browser().status()
        self.proto_port = reply["prototype"]["port"]
        self.assertIn(self.proto_port, pool, "the origin of the prototypes stays in the leased pool")
        return self.server_

    @staticmethod
    def is_free(port: int) -> bool:
        with socket.socket() as probe:
            probe.settimeout(0.5)
            return probe.connect_ex(("127.0.0.1", port)) != 0

    def start_chrome(self) -> int:
        """Our own headless Chrome: a profile in the temporary directory and a debugging port of the pool; ended by the group of its PID."""
        profile = self.tmp / "chrome-profile"
        used = (self.server_.port, self.proto_port)
        port = free_port(skip=used)
        self.assertNotEqual(port, 9222)
        sandbox = ["--no-sandbox"] if os.environ.get("CI") == "true" else []
        extra = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
        env = dict(os.environ) if os.name == "nt" else dict(os.environ, TMPDIR=str(harness.BrowserCase.chrome_scratch(self)))
        with (self.tmp / "chrome.log").open("wb") as log:
            proc = subprocess.Popen(
                [CHROME, "--headless=new", *sandbox, f"--remote-debugging-port={port}", "--remote-debugging-address=127.0.0.1",
                 f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check", "--disable-extensions", "--disable-gpu",
                 "--disable-background-timer-throttling", "--disable-renderer-backgrounding", "--disable-backgrounding-occluded-windows",
                 "--disable-background-networking", "--window-size=1440,900", "about:blank"],
                stdout=log, stderr=log, stdin=subprocess.DEVNULL, env=env, **extra)
        self.addCleanup(harness.BrowserCase.stop_chrome, self, proc)
        # an explicit port writes no `DevToolsActivePort`: the line of OUR browser in its own log proves that it holds the port (a taken one has none)
        listening = f"DevTools listening on ws://127.0.0.1:{port}/"
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and proc.poll() is None:
            if listening in (self.tmp / "chrome.log").read_text(encoding="utf-8", errors="replace"):
                return port
            time.sleep(0.1)
        self.fail("Chrome did not start: " + (self.tmp / "chrome.log").read_text(encoding="utf-8", errors="replace")[-600:])

    def run_suite(self, suite: str, expected: tuple, **context) -> Path:
        """Runs one suite of the node script against the running server; asserts that exactly `expected` ran and passed."""
        chrome = self.start_chrome()
        work = self.tmp / "node"
        work.mkdir()
        urls = {"__LIB__": (HERE / "e2e" / "prototype" / "lib.mjs").as_uri(), "__COMMON__": (UNIFIED / "common.mjs").as_uri()}
        source = SCRIPT
        for mark, url in urls.items():
            source = source.replace(mark, url)
        script = write(work / "milestone_page.mjs", source)
        secrets_file = work / "secrets.json"
        descriptor = os.open(secrets_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump({"approver": APPROVER_PASSWORD}, handle)
        env_file = write(work / "env.json", json.dumps({
            "secrets": str(secrets_file), "accounts": {"approver": APPROVER}, "chromePort": chrome, "ports": [0, 0], "workdir": str(work),
            "shots": str(work / "shots"), "results": str(work / "results")}))
        context = {"suite": suite, "page": f"http://127.0.0.1:{self.server_.port}", "protoPort": self.proto_port,
                   "project": str(self.project), "python": sys.executable, "cli": str(CLI), "out": str(work), **context}
        evidence = os.environ.get("SKILLSYNC_E2E_EVIDENCE")
        try:
            done = subprocess.run([NODE, str(script)], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240,
                                  cwd=str(work), check=False, stdin=subprocess.DEVNULL,
                                  env=dict(self.env, SKILLSYNC_E2E_ENV=str(env_file), SKILLSYNC_UNIFIED_CTX=json.dumps(context)))
        finally:
            secrets_file.unlink(missing_ok=True)
            if evidence:
                shutil.copytree(work, descend(Path(evidence), suite), dirs_exist_ok=True, ignore=shutil.ignore_patterns("secrets.json"))
        self.assertEqual(done.returncode, 0, f"{suite}: rc={done.returncode}\n{done.stderr[-3000:]}")
        results = json.loads((done.stdout.strip().splitlines() or ["{}"])[-1])["ids"]
        harness.BrowserCase.assert_all_pass(self, results, expected)
        return work

    # --- the scenarios

    def test_view_with_several_tabs(self) -> None:
        made = self.rich_project()
        self.start()
        self.run_suite("view", ("MS-VIEW-1", "MS-VIEW-2", "MS-KBD-1", "MS-KBD-2", "MS-DOC-1", "MS-DOC-2", "MS-LINK-1", "MS-LINK-2",
                                "MS-XSS-1", "MS-CONSOLE"), attached=str(made["attached"]), unattached=str(made["unattached"]))
        self.assertEqual(self.rows(), [], "no scenario wrote a consent")

    def test_anonymous_and_signed_in_answers(self) -> None:
        made = self.rich_project()
        secret = made["secrets"]
        self.start()
        work = self.run_suite("answers", ("MS-ANON-1", "MS-ANON-2", "MS-SIGNED-1", "MS-EXT-1", "MS-EXT-0"))
        anonymous = json.loads((work / "net-anonymous.json").read_text(encoding="utf-8"))
        signed = json.loads((work / "net-signed.json").read_text(encoding="utf-8"))

        def texts(log: dict, docs: bool | None = None) -> str:
            """Bodies, events and page text of one reader; `docs`: only the document previews (True), everything else (False), all (None)."""
            parts = [row["body"] for row in log["responses"] if docs is None or ("/api/doc?" in row["url"]) is docs]
            if docs is not True:
                parts += log["events"] + log["dom"]
            if docs is not False:
                parts += log["docDom"]
            return "\n".join(parts)

        for log in (anonymous, signed):   # reach: the answers the assertions read are really there
            urls = " ".join(row["url"] for row in log["responses"])
            for route in ("/api/status", "/api/tabs", "/api/plans", "/api/doc?path=docs%2Freleases.md", "/api/doc?path=docs%2Fmilestones%2FM2-katalog.md"):
                self.assertIn(route, urls)
            for word in ("SASIAD-opinii", "SASIAD-dziennika", "SASIAD-wydan", UNATTACHED, "plan-eksportu", "[REDACTED]"):
                self.assertIn(word, texts(log), word)
        # K21: no secret in any answer of any reader, in the page text or in a stream
        for who, log in (("anonymous", anonymous), ("signed", signed)):
            for name, value in secret.items():
                self.assertNotIn(value, texts(log), f"{who}: the secret `{name}` is shown")
            # an excluded worktree is not named at all (status, tabs, hidden list, blockers, findings, documents)
            for value in (EXCLUDED, EXCLUDED_PLAN, str(made["excluded"])):
                self.assertNotIn(value, texts(log), f"{who}: the excluded worktree is named: {value}")
        # anonymous: no e-mail address and no absolute path outside the document previews (spec: a preview masks only secrets)
        outside = texts(anonymous, docs=False)
        for value in (EMAIL, FOREIGN_PATH, str(self.tmp), str(made["unattached"]), str(made["attached"])):
            self.assertNotIn(value, outside, f"anonymous: {value}")
        for value in (str(self.tmp), str(made["unattached"])):
            self.assertNotIn(value, texts(anonymous), f"anonymous, also in the previews: {value}")
        self.assertIn(EMAIL, texts(anonymous, docs=True), "control: the preview of the document shows the address (spec, Q15)")
        self.assertIn(FOREIGN_PATH, texts(anonymous, docs=True))
        # control: the signed-in reader gets what was taken from the anonymous one, so there was something to hide
        for value in (EMAIL, FOREIGN_PATH, str(self.project)):
            self.assertIn(value, texts(signed, docs=False), f"signed: {value}")
        self.assertEqual([row for row in anonymous["requests"] if row["method"] != "GET"], [], "the anonymous page writes nothing")

    def test_consent_is_out_of_reach_in_the_view(self) -> None:
        self.rich_project()
        self.start()
        self.run_suite("consent", ("MS-CONSENT-0", "MS-CONSENT-1", "MS-CONSENT-2"))
        self.assertEqual(self.rows(), [], "no consent was written")

    def test_live_refresh(self) -> None:
        self.milestone_files()
        self.edit("docs/milestones/M2-katalog.md", "Źródło: opis", "Źródło: opis\nZgłoszenie: github:demo/repo#7")
        unattached = self.worktree(UNATTACHED, "M2/P4", plan="plan-eksportu")
        self.start()
        self.run_suite("live", ("MS-LIVE-1", "MS-LIVE-2", "MS-LIVE-3", "MS-LIVE-4"),
                       plan=str(unattached / "docs" / "plans" / "plan-eksportu.md"))

    def test_single_tab_plan_list(self) -> None:
        self.milestone_files()
        self.start()
        self.run_suite("single", ("MS-ONE-1", "MS-ONE-2"))

    def test_single_tab_with_a_hidden_worktree(self) -> None:
        self.milestone_files()
        unattached = self.worktree(UNATTACHED, "M2/P4")
        self.start()
        self.run_suite("hidden", ("MS-ONE-3",), unattached=str(unattached))

    def test_a_tab_that_goes_while_its_page_is_shown(self) -> None:
        self.milestone_files()
        attached = self.worktree(ATTACHED, "M2/P3", attach=True)
        self.start()
        self.run_suite("gone", ("MS-GONE-1",), attached=str(attached))

    def test_a_tab_that_goes_under_the_milestone_view(self) -> None:
        self.milestone_files()
        attached = self.worktree(ATTACHED, "M2/P3", attach=True)
        self.start()
        self.run_suite("goneview", ("MS-GONE-2",), attached=str(attached))

    def test_project_without_milestones(self) -> None:
        self.start()
        self.run_suite("plain", ("MS-PLAIN-1",))

    def test_project_without_milestones_with_worktrees(self) -> None:
        self.worktree(ATTACHED, None, attach=True)
        self.worktree(UNATTACHED, None)
        self.start()
        self.run_suite("plaintabs", ("MS-PLAIN-2",))

    def test_themes_and_narrow_viewport(self) -> None:
        self.rich_project()
        self.chain(11)
        m2 = "docs/milestones/M2-katalog.md"
        self.edit(m2, "| P3 | Widok |", f"| P3 | Widok {LONG_WORD} |")
        # an ordinary ticket of the longest of the three shapes and an ordinary state of a tracker (the hostile ones are of the other tests)
        ticket = "azure:demo-organizacja/aplikacja-demo/12345"
        self.edit(m2, "github:demo/repo#7", ticket)
        write(self.project / ".skillsync" / "milestone-tracker.json", json.dumps({"schema": 1, "milestones": {"M2": {
            "key": ticket, "state": "Waiting for review", "readAt": "2026-03-02T09:15:00+01:00", "drift": True}}}))
        self.start()
        self.run_suite("layout", ("MS-LAYOUT-wide-light", "MS-LAYOUT-wide-dark", "MS-LAYOUT-narrow-light", "MS-LAYOUT-narrow-dark",
                                  "MS-THEME-1", "MS-KBD-3", "MS-KBD-4"))


SCRIPT = r"""
import { Suite, connect, errors, consoleVerdict } from '__LIB__';
import { ctx, J, sleep, newPage, loginPage, hits, domAudit } from '__COMMON__';
import { readFileSync, writeFileSync, mkdirSync } from 'node:fs';
import { spawnSync } from 'node:child_process';
import { dirname } from 'node:path';

const MS = `document.getElementById('wmilestones')`;
const PL = `document.getElementById('wplans')`;
const shown = (el) => `(() => { const e = ${el}; return !!e && e.getClientRects().length > 0 && !e.closest('[hidden]'); })()`;
const key = (k) => `document.querySelector('#wmilestones [data-ms-focus=' + CSS.escape(${J(k)}) + ']')`;
const msText = (p) => p.evaluate(`${MS}.innerText.replace(/\\s+/g, ' ')`);
// The navigation of the page (CORE-2120-KOKPIT-PLANY): the list of plans on the left (`#wplans`), not a row of worktree tabs. `rows` are the plans, `pins` the permanent
// items „Milestone’y” and „Zakończone”, `other` the folded section „Inne worktree”; `app`, `ms`, `done`, `bind` say which panel is shown.
const navState = (p) => p.evaluate(`(() => { const root = ${PL}; const vis = (e) => !!e && e.getClientRects().length > 0 && !e.closest('[hidden]');
  const pin = (n) => { const b = root.querySelector('[data-pl-pin="' + n + '"]'); return vis(b) ? { active: b.getAttribute('aria-current') === 'true', text: b.textContent.replace(/\\s+/g, ' ').trim() } : null; };
  const other = root.querySelector('.pl-other');
  return { shown: vis(root), legacyBar: [...document.querySelectorAll('#wtabs [role=tab]')].some(vis),
    rows: [...root.querySelectorAll('.pl-row')].filter(vis).map((b) => ({ id: b.getAttribute('data-pl-id'), title: (b.querySelector('.pl-title') || b).textContent.trim(), selected: b.getAttribute('aria-current') === 'true' })),
    pins: { milestones: pin('milestones'), done: pin('done') },
    other: other && !other.hidden ? { open: other.open, count: (other.querySelector('summary .pl-gcount') || {}).textContent, rows: [...other.querySelectorAll('.pl-orow')].map((r) => ({ name: (r.querySelector('.strong') || r).textContent.trim(), text: r.textContent.replace(/\\s+/g, ' ').trim(), gone: !!r.querySelector('.chip.s-warn'), selected: r.classList.contains('is-sel') })) } : null,
    alerts: [...root.querySelectorAll('.wt-alert')].filter(vis).map((a) => ({ kind: a.classList.contains('wt-alert-error') ? 'error' : a.classList.contains('wt-alert-warn') ? 'warn' : 'info', text: a.textContent.replace(/\\s+/g, ' ').trim() })),
    search: location.search, app: !document.getElementById('app').hidden, ms: !document.getElementById('wmilestones').hidden, done: !document.getElementById('whistory').hidden,
    bind: !!document.getElementById('wbind') && !document.getElementById('wbind').hidden,
    focus: document.activeElement && (document.activeElement.getAttribute('data-pl-focus') || '') }; })()`);
const selected = (s) => (s.rows.find((r) => r.selected) || {}).id;
const ADDRESS_P = /^\?p=[0-9a-f]{12}$/;   // the address of a plan (`?p=<id>`); the views are `?view=done` and `?view=milestones`
// The tabs and the plans of the server as the page got them: the plan of a tab is the row of `/api/plans` whose `tab` is the id of that tab.
const tabsApi = (p) => p.evaluate(`fetch('/api/tabs').then((r) => r.json()).then((d) => d.tabs)`);
const tabId = async (p, name) => { const t = (await tabsApi(p)).find((x) => x.name === name); if (!t) throw new Error('brak zakładki ' + name); return t.id; };
const planOfTab = async (p, name) => {
  const id = await tabId(p, name);
  const plans = await p.evaluate(`fetch('/api/plans').then((r) => r.json()).then((d) => d.items)`);
  const item = plans.find((x) => x.tab === id);
  if (!item) throw new Error('brak planu zakładki ' + name + ': ' + J(plans.map((x) => [x.title, x.tab])));
  return item.id;
};
const rowEl = (id) => `${PL}.querySelector('.pl-row[data-pl-id="${id}"]')`;
const pinEl = (name) => `${PL}.querySelector('[data-pl-pin="${name}"]')`;
// Choosing a plan of the list (a click on its row): waits until the row is the selected one.
const choosePlan = async (p, id) => { await must(p, `!!${rowEl(id)}`, 'wiersz planu', 15000); await p.domClick(rowEl(id), 'plan ' + id); await must(p, `${rowEl(id)}.getAttribute('aria-current') === 'true'`, 'zaznaczony plan', 15000); };
const planOf = async (p, name) => { const id = await planOfTab(p, name); await choosePlan(p, id); await sleep(800); return id; };
const must = async (p, expr, what, timeout = 10000) => { const r = await p.waitFor(expr, timeout); if (!r.ok) throw new Error('nie doczekano: ' + what); return r; };
async function open(p, path = '/') {
  await p.go(ctx.page + path, 700);
  await must(p, `!!document.querySelector('#app nav.side .tabs [role=tab]') && !!${pinEl('done')}`, 'widok strony i lista planów');
  await sleep(500);
}
async function openView(p, path = '/?view=milestones') {
  await open(p, path);
  await must(p, `${shown(MS)} && !!${MS}.querySelector('.ms-layers, .ms-empty')`, 'widok milestone');
}
const click = async (p, k) => { await must(p, `!!${key(k)}`, k, 6000); await p.domClick(key(k), k); await sleep(200); };
// Tab until the focused element satisfies `expr` (a function body of `el`); returns false when it never does.
async function tabTo(p, expr, max = 120, shift = false) {
  for (let i = 0; i < max; i++) {
    await p.key('Tab', { shift });
    if (await p.evaluate(`(() => { const el = document.activeElement; return !!el && (${expr}); })()`)) return true;
  }
  return false;
}
const focusedKey = (p) => p.evaluate(`document.activeElement && (document.activeElement.getAttribute('data-ms-focus') || document.activeElement.id || '')`);
const STYLE = `(el) => { const s = getComputedStyle(el); return { outline: s.outlineStyle !== 'none' && parseFloat(s.outlineWidth) > 0 ? s.outlineStyle + ' ' + s.outlineWidth + ' ' + s.outlineColor : 'none', shadow: s.boxShadow, border: s.borderColor + s.borderWidth, bg: s.backgroundColor }; }`;
// The indicator of the focused element: its style with the focus against the style of the same element after the focus has left it.
async function focusIndicator(p) {
  const during = await p.evaluate(`(() => { window.__prev = document.activeElement; return (${STYLE})(window.__prev); })()`);
  await p.key('Tab');
  const after = await p.evaluate(`window.__prev.isConnected && document.activeElement !== window.__prev ? (${STYLE})(window.__prev) : null`);
  await p.key('Tab', { shift: true });
  const back = await p.evaluate(`document.activeElement === window.__prev`);
  return { visible: !!after && (during.outline !== after.outline || during.shadow !== after.shadow), during, after, back };
}
// Everything the browser asked for and got: bodies, events of the stream, text of the page.
function record(p) {
  const log = { requests: [], responses: [], events: [], dom: [], docDom: [] }; const urls = new Map(); const waiting = [];
  p.listeners.push((m) => {
    if (m.method === 'Network.requestWillBeSent') { urls.set(m.params.requestId, m.params.request.url); log.requests.push({ method: m.params.request.method, url: m.params.request.url }); }
    if (m.method === 'Network.loadingFinished') {
      const url = urls.get(m.params.requestId);
      if (url) waiting.push(p.send('Network.getResponseBody', { requestId: m.params.requestId }).then((r) => log.responses.push({ url, body: r.base64Encoded ? Buffer.from(r.body, 'base64').toString('utf8') : r.body }), () => log.responses.push({ url, body: '', missing: true })));
    }
    if (m.method === 'Network.eventSourceMessageReceived') log.events.push(m.params.data);
  });
  log.settle = async () => { await sleep(500); await Promise.all(waiting); };
  return log;
}
const html = (p) => p.evaluate(`document.documentElement.outerHTML`);
const posts = (list) => list.filter((r) => r.method !== 'GET');
const external = (urls) => urls.filter((u) => !(u.startsWith(ctx.page + '/') || u.startsWith(`http://127.0.0.1:${ctx.protoPort}/`) || u.startsWith('data:') || u === 'about:blank'));
const cli = (...args) => { const r = spawnSync(ctx.python, [ctx.cli, ...args], { encoding: 'utf8', timeout: 60000 }); if (r.status !== 0) throw new Error('cli ' + args.join(' ') + ': ' + r.stdout + r.stderr); };
// the list of the worktrees without a tab comes with the first refresh of the server's list and the next poll of the page: they stand in the section „Inne worktree”
const hiddenListed = (p, name = 'tagi-proba') => must(p, `[...${PL}.querySelectorAll('.pl-orow')].some((r) => r.textContent.includes(${J(name)}))`, 'worktree w sekcji „Inne worktree”', 20000);
const openOthers = async (p) => { await p.domClick(`${PL}.querySelector('.pl-other summary')`, 'Inne worktree'); await sleep(300); };
const cardsText = (p) => p.evaluate(`[...${MS}.querySelectorAll('.ms-layer')].map((s) => ({ head: s.querySelector('h3').textContent, cards: [...s.querySelectorAll('.ms-card .ms-card-title')].map((e) => e.textContent) }))`);
const rowOf = (p, id) => p.evaluate(`(() => { const r = [...${MS}.querySelectorAll('.ms-table tbody tr')].find((tr) => tr.cells[0].textContent.trim() === ${J(id)}); return r ? r.innerText.replace(/\\s+/g, ' ') : null; })()`);

const suites = {};
const suite = (name, build) => { suites[name] = build; };

// ------------------------------------------------------------------------------------------------ several tabs
suite('view', (s) => {
  let page, net;
  s.setup(async () => { const c = await connect(); page = await newPage(c, 'view'); await loginPage(page, ctx.page, 'approver'); net = record(page); errors.length = 0; return { c }; });
  s.add('MS-VIEW-1', 'stałe pozycje „Milestone’y” i „Zakończone” nad listą planów (bez paska zakładek); wejście z listy: adres ?view=milestones, nagłówek źródła, warstwy, gotowe do startu, bramki', async () => {
    await open(page);
    const before = await navState(page);
    const titles = before.rows.map((r) => r.title);
    await page.domClick(pinEl('milestones'));
    await must(page, shown(`${MS}.querySelector('.ms-layers')`), 'graf');
    const after = await navState(page); const text = await msText(page); const layers = await cardsText(page);
    const ids = layers.map((l) => l.cards.map((c) => c.split(' ')[0]));
    const ok = before.shown && !before.legacyBar && !before.pins.milestones.active && !before.pins.done.active && before.rows.some((r) => r.title.includes('Widok szczegolow'))
      && !titles.some((t) => /Eksport|Tajny/.test(t)) && before.rows.filter((r) => r.selected).length === 1
      && after.pins.milestones.active && !after.pins.done.active && after.ms && !after.app && !after.bind && selected(after) === undefined
      && after.search === '?view=milestones' && /Źródło:.*proj gałąź main/.test(text)
      && J(ids) === J([['M1', 'M4'], ['M2'], ['M3']]) && text.includes('Gotowe do startu') && /Zależy od M1 \(/.test(text.replace('Zależy od:', 'Zależy od'))
      && text.includes('B1') && !text.includes('KOPIA-Z-WORKTREE') && !text.includes('source-branch');
    return { ok, titles, ids, search: after.search, pins: after.pins, text: text.slice(0, 700) };
  });
  s.add('MS-VIEW-2', 'wydania i wycinki, błędy, paczki z powodami, dziennik od najnowszego, tracker z czasem odczytu', async () => {
    await openView(page);
    await click(page, 'view:releases');
    const releases = await page.evaluate(`[...${MS}.querySelectorAll('.ms-release .ms-card-title')].map((e) => e.textContent)`);
    const releaseText = await msText(page);
    await click(page, 'view:findings');
    const findings = await msText(page);
    await click(page, 'view:graph'); await click(page, 'open:M2');
    const detail = await msText(page); const p1 = await rowOf(page, 'P1'), p3 = await rowOf(page, 'P3'), p4 = await rowOf(page, 'P4'), p5 = await rowOf(page, 'P5');
    await click(page, 'part:journal');
    const order = await page.evaluate(`[...${MS}.querySelector('.ms-table tbody').rows].map((r) => r.cells[0].textContent.trim())`);
    const journal = await msText(page);
    const ok = ['2.0.0', '2.1.0', '2.2.0'].every((v, i) => (releases[i] || '').includes(v)) && /Wydanie 2\.1\.0/.test(detail) && /Wydanie 2\.2\.0/.test(detail)
      && /odebran/i.test(p1) && /plan-paczki\.md/.test(p3) && /plan-eksportu\.md/.test(p4) && p4.includes('B1') && p4.includes('P3') && /porzucon/i.test(p5)
      && findings.includes('bad-ticket') && J(order) === J(['D2', 'D1']) && journal.includes('github:demo/repo#7') && /2\.03\.2026|02\.03\.2026|3\/2\/26/.test(journal);
    return { ok, releases, order, p1, p3, p4, p5, releaseText: releaseText.slice(0, 200), journalTail: journal.slice(-400) };
  });
  s.add('MS-KBD-1', 'klawiatura: lista planów (strzałki, Home, End tylko przenoszą fokus, Enter wybiera), wejście w „Milestone’y” i „Zakończone” z klawiatury, widoczny fokus', async () => {
    await open(page);
    const reached = await tabTo(page, `el.classList.contains('pl-row') && !!el.closest('#wplans')`, 40);
    const start = await navState(page);
    const first = await page.evaluate(`document.activeElement.getAttribute('data-pl-id')`);
    const ids = start.rows.map((r) => r.id);   // the order of the list: End goes to its last row, Home to its first (the selected plan is not always the first)
    const indicatorRow = await (async () => { const during = await page.evaluate(`(() => { window.__r = document.activeElement.getAttribute('data-pl-id'); return (${STYLE})(document.activeElement); })()`);
      await page.key('Tab'); const after = await page.evaluate(`(() => { const el = ${PL}.querySelector('.pl-row[data-pl-id=' + CSS.escape(window.__r) + ']'); return (${STYLE})(el); })()`); await page.key('Tab', { shift: true }); return { during, after }; })();
    const at = () => page.evaluate(`document.activeElement.getAttribute('data-pl-id')`);
    await page.key('End'); await sleep(300); const last = await at(); const afterEnd = await navState(page);
    await page.key('Home'); await sleep(300); const home = await at();
    await page.key('ArrowDown'); await sleep(300); const down = await at();
    await page.key('ArrowUp'); await sleep(300); const up = await at();
    // the arrows move the focus only: the plan on the page stays the one that was selected
    const unchanged = J(afterEnd.rows.map((r) => r.selected)) === J(start.rows.map((r) => r.selected)) && afterEnd.search === start.search && afterEnd.app;
    // Enter on the row of the plan of the attached worktree (linked by its `Katalog:` line) chooses it: the page of that worktree and the address `?p=<id>`
    const wtPlan = await planOfTab(page, ctx.attached.split(/[\\/]/).pop());
    await page.evaluate(`${rowEl(wtPlan)}.focus(); true`); await page.key('Enter'); await sleep(1500); const chosen = await navState(page);
    const toMs = await tabTo(page, `el.getAttribute('data-pl-pin') === 'milestones'`, 40, true);
    await page.key('Enter'); await sleep(900); const on = await navState(page); const pinFocus = await page.evaluate(`document.activeElement.getAttribute('data-pl-pin')`);
    const graph = await page.evaluate(shown(`${MS}.querySelector('.ms-layers')`));
    const toDone = await tabTo(page, `el.getAttribute('data-pl-pin') === 'done'`, 10);
    await page.key('Enter'); await sleep(1200); const done = await navState(page);
    await page.key('Enter'); await sleep(1200); const left = await navState(page);
    const ok = reached && start.rows.length >= 2 && first === selected(start) && last === ids[ids.length - 1] && home === ids[0] && down === ids[1] && up === ids[0] && last !== home && unchanged
      && selected(chosen) === wtPlan && chosen.app && !chosen.ms && !chosen.done && chosen.search === '?p=' + wtPlan
      && toMs && on.pins.milestones.active && on.ms && !on.app && pinFocus === 'milestones' && on.search === '?view=milestones' && graph
      && toDone && done.pins.done.active && done.done && !done.ms && done.search === '?view=done' && !done.pins.milestones.active
      && !left.pins.done.active && left.app && !left.ms && !left.done && (left.search === '' || ADDRESS_P.test(left.search))
      && (indicatorRow.during.outline !== indicatorRow.after.outline || indicatorRow.during.shadow !== indicatorRow.after.shadow);
    return { ok, reached, first, last, home, down, up, ids, unchanged, chosen: selected(chosen), wtPlan, search: [chosen.search, on.search, done.search, left.search], toMs, toDone, indicatorRow };
  });
  s.add('MS-KBD-2', 'klawiatura: widoki grafu, wydań i błędów, obszar grafu, otwarcie milestone, dziennik, powrót; każdy przystanek ma widoczny fokus', async () => {
    await openView(page);
    await tabTo(page, `el.getAttribute('data-pl-pin') === 'milestones'`, 40);
    const seen = []; const invisible = [];
    const to = async (k) => { const ok = await tabTo(page, `el.getAttribute('data-ms-focus') === ${J(k)}`, 80); if (!ok) throw new Error('klawiatura nie dochodzi do ' + k);
      const i = await focusIndicator(page); seen.push(k); if (!i.visible) invisible.push({ k, ...i }); if (!i.back) throw new Error('Shift+Tab nie wraca do ' + k); };
    const current = () => page.evaluate(`(() => { const b = ${MS}.querySelector('.ms-view[aria-current=page]'); return b && b.getAttribute('data-ms-focus'); })()`);
    const steps = {};
    await to('view:graph'); await to('view:releases'); await page.key('Enter'); steps.releases = [await current(), await focusedKey(page), (await msText(page)).includes('2.2.0')];
    await to('view:findings'); await page.key(' '); steps.findings = [await current(), await focusedKey(page), (await msText(page)).includes('bad-ticket')];
    await tabTo(page, `el.getAttribute('data-ms-focus') === 'view:graph'`, 40, true); await page.key('Enter'); steps.graph = [await current(), await focusedKey(page)];
    await to('layers');
    await to('open:M4');
    await tabTo(page, `el.getAttribute('data-ms-focus') === 'open:M2'`, 40); await page.key('Enter'); await sleep(300);
    steps.opened = [await focusedKey(page), (await msText(page)).includes('M2 · Katalog')];
    await to('part:journal'); await page.key('Enter'); steps.journal = [await current(), (await msText(page)).includes('Czy') || (await msText(page)).includes('P5 potrzebna?')];
    await tabTo(page, `el.getAttribute('data-ms-focus') === 'back'`, 40, true); await page.key('Enter'); await sleep(300);
    steps.back = [await focusedKey(page), await page.evaluate(shown(`${MS}.querySelector('.ms-layers')`))];
    const url = await page.evaluate('location.search');
    const ok = J(steps.releases) === J(['view:releases', 'view:releases', true]) && J(steps.findings) === J(['view:findings', 'view:findings', true])
      && J(steps.graph) === J(['view:graph', 'view:graph']) && J(steps.opened) === J(['ms-detail-title', true]) && J(steps.journal) === J(['part:journal', true])
      && J(steps.back) === J(['open:M2', true]) && url === '?view=milestones' && invisible.length === 0;
    return { ok, steps, seen, invisible, url };
  });
  s.add('MS-DOC-1', '„Dokument” (z widoku nad zakładką worktree) otwiera plik w katalogu głównym; grupa dokumentów ma plan wydań i milestone', async () => {
    await open(page);
    const mainPlan = await planOfTab(page, 'proj');
    await planOf(page, ctx.attached.split(/[\\/]/).pop()); await sleep(1500);
    await page.domClick(pinEl('milestones')); await sleep(600);
    await click(page, 'open:M2');
    await click(page, 'doc:docs/milestones/M2-katalog.md');
    await must(page, `${shown(`document.querySelector('#view-docs .md')`)} && /Milestone M2: Katalog/.test(document.querySelector('#view-docs .md').textContent)`, 'podgląd M2');
    const bar = await navState(page); const doc = await page.evaluate(`document.querySelector('#view-docs .md').innerText`);
    const list = await page.evaluate(`[...document.querySelectorAll('button.doc-item[data-doc]')].map((b) => b.getAttribute('data-doc'))`);
    await page.domClick(`[...document.querySelectorAll('button.doc-item[data-doc]')].find((b) => b.getAttribute('data-doc') === 'docs/releases.md')`);
    await must(page, `/Wydanie 2\\.2\\.0/.test((document.querySelector('#view-docs .md') || {}).textContent || '')`, 'podgląd planu wydań');
    const ok = selected(bar) === mainPlan && bar.app && !bar.ms && !bar.done && !/view=|tab=/.test(bar.search) && doc.includes('Katalog zmyślony') && !doc.includes('KOPIA-Z-WORKTREE') && list.includes('docs/releases.md')
      && list.includes('docs/milestones/M1-fundament.md') && !list.includes('docs/notatki.md');
    return { ok, selected: selected(bar), mainPlan, search: bar.search, list };
  });
  s.add('MS-DOC-2', 'inne docs/*.md: odmowa przez /api/doc (też obejściami) i przez adres strony; kontrola: plan wydań i milestone 200', async () => {
    await open(page);
    const paths = ['docs/releases.md', 'docs/milestones/M2-katalog.md', 'docs/notatki.md', 'docs/releases.md/../notatki.md', 'docs/milestones/../notatki.md', 'docs/./notatki.md', 'docs/specs/../notatki.md', '../proj/docs/notatki.md', 'docs/RELEASES.md', 'README.md'];
    const got = await page.evaluate(`Promise.all(${J(paths)}.map((x) => fetch('/api/doc?path=' + encodeURIComponent(x)).then(async (r) => [x, r.status, (await r.text()).includes('KANAREK-NOTATKI')])))`);
    await page.hash(encodeURIComponent('docs:docs/notatki.md')); await page.reload(2500);
    const leaked = (await html(page)).includes('KANAREK-NOTATKI');
    const ok = got.slice(0, 2).every((g) => g[1] === 200) && got.slice(2).every((g) => g[1] >= 400 && !g[2]) && !leaked;
    return { ok, got, leaked };
  });
  s.add('MS-LINK-1', 'zakładka worktree: plan ma tylko odnośnik do paczki; z klawiatury otwiera M2; „otwórz zakładkę” tylko dla zarejestrowanej', async () => {
    await open(page);
    const name = ctx.attached.split(/[\\/]/).pop(); const wtPlan = await planOf(page, name);
    const link = `[...document.querySelectorAll('#app button')].find((b) => b.textContent.includes('paczka M2/P3: pokaż w') && b.getClientRects().length)`;
    await must(page, `!!(${link})`, 'odnośnik planu');
    const onlyLink = await page.evaluate(`!document.querySelector('#app .ms-layers') && !document.querySelector('#app [data-ms-focus]')`);
    await sleep(500);
    const reached = await tabTo(page, `el === (${link})`, 80);
    await page.key('Enter'); await sleep(700);
    const bar = await navState(page); const focus = await focusedKey(page); const text = await msText(page);
    const p3 = await rowOf(page, 'P3'), p4 = await rowOf(page, 'P4');
    const buttons = await page.evaluate(`[...${MS}.querySelectorAll('[data-ms-focus^="tab:"]')].map((b) => b.textContent)`);
    const unattached = ctx.unattached.split(/[\\/]/).pop();
    await click(page, 'back'); await click(page, 'open:M4');
    const excludedRow = await rowOf(page, 'P1');
    await click(page, 'back'); await click(page, 'open:M2');
    const open1 = await tabTo(page, `(el.getAttribute('data-ms-focus') || '').startsWith('tab:')`, 80);
    await page.key('Enter'); await sleep(1500);
    const there = await navState(page);
    const ok = onlyLink && reached && bar.ms && bar.pins.milestones.active && focus === 'ms-detail-title' && text.includes('M2 · Katalog')
      && J(buttons) === J([name + ': otwórz zakładkę']) && p3.includes('otwórz zakładkę') && p4.includes(unattached) && p4.includes('(bez zakładki)')
      && excludedRow.includes('ma plan (bez nazwy worktree i ścieżki)') && open1 && selected(there) === wtPlan && there.app && !there.ms && !/view=|tab=/.test(there.search);
    return { ok, onlyLink, reached, focus, buttons, p3, p4, excludedRow, there };
  });
  s.add('MS-LINK-2', 'po dołączeniu drugiego worktree jego paczka dostaje odnośnik bez przeładowania; wykluczony nigdy', async () => {
    await openView(page); await click(page, 'open:M2');
    const before = await rowOf(page, 'P4');
    cli('dashboard', 'attach', ctx.unattached);
    await must(page, `[...${MS}.querySelectorAll('[data-ms-focus^="tab:"]')].length === 2`, 'drugi odnośnik', 30000);
    const after = await rowOf(page, 'P4'); const bar = await navState(page);
    const id = await tabId(page, ctx.unattached.split(/[\\/]/).pop());
    await page.domClick(`${MS}.querySelector('[data-ms-focus^="tab:${id}"]')`); await sleep(1200);
    const there = await navState(page); const plan = await planOfTab(page, ctx.unattached.split(/[\\/]/).pop());
    cli('dashboard', 'detach', ctx.unattached);
    return { ok: before.includes('(bez zakładki)') && after.includes('otwórz zakładkę') && selected(there) === plan && there.app && !there.ms && !J(bar).includes('tajny'), before, after, selected: selected(there), plan, id };
  });
  s.add('MS-XSS-1', 'wrogie tytuły, opinie, dziennik, bramki, zgłoszenia i stan trackera to tekst: nic się nie wykonuje, brak elementów i naruszeń', async () => {
    await openView(page);
    const seen = new Set(); const audits = []; const run = []; const violations = []; const injected = [];
    const check = async (where) => {
      const text = await page.evaluate('document.body.innerText'); for (const m of text.matchAll(/HX-([a-z]+)/g)) seen.add(m[1]);
      const bad = await domAudit(page); if (bad.length) audits.push({ where, bad: bad.slice(0, 3) });
      run.push(...await hits(page)); violations.push(...await page.evaluate('window.__violations || []'));
      const n = await page.evaluate(`document.querySelectorAll('#wmilestones img, #wmilestones script, #wmilestones a[href], #wmilestones iframe, #view-docs .md img, #view-docs .md script, #view-docs .md iframe, #view-docs .md a[href^="javascript" i]').length`);
      if (n) injected.push({ where, n });
    };
    await check('graf');
    for (const v of ['releases', 'findings', 'graph']) { await click(page, 'view:' + v); await check(v); }
    for (const id of ['M1', 'M2', 'M3']) { await click(page, 'open:' + id); await check(id); await click(page, 'part:journal'); await check(id + ' dziennik'); await click(page, 'back'); }
    await click(page, 'open:M2'); await click(page, 'doc:docs/milestones/M2-katalog.md');
    await must(page, `/HX-opinia/.test((document.querySelector('#view-docs .md') || {}).textContent || '')`, 'dokument M2'); await check('dokument M2');
    for (const doc of ['docs/releases.md', 'docs/milestones/M3-raporty.md', 'docs/milestones/M1-fundament.md']) {
      await page.domClick(`[...document.querySelectorAll('button.doc-item[data-doc]')].find((b) => b.getAttribute('data-doc') === ${J(doc)})`); await sleep(900); await check(doc);
    }
    await page.evaluate(`(() => { for (const a of document.querySelectorAll('#view-docs .md a')) a.click(); return true; })()`); await sleep(500); run.push(...await hits(page));
    const wanted = ['tytul', 'paczka', 'bramka', 'opinia', 'dziennik', 'stan', 'wydanie'];
    const missing = wanted.filter((w) => !seen.has(w));
    await page.evaluate(`window.__pwn('kontrola'); true`); const control = (await hits(page)).includes('kontrola');
    return { ok: missing.length === 0 && run.length === 0 && audits.length === 0 && violations.length === 0 && injected.length === 0 && control, seen: [...seen], missing, run, audits, violations, injected, control };
  });
  s.add('MS-CONSOLE', 'cały bieg bez wyjątków i błędów konsoli, bez żądań poza serwer', async () => {
    await net.settle();
    const v = consoleVerdict(); const out = external(net.requests.map((r) => r.url));
    return { ...v, ok: v.ok && out.length === 0 && net.requests.length > 20, outside: out.slice(0, 5), requests: net.requests.length };
  });
});

// ------------------------------------------------------------------------------------------------ answers of the server
async function sweep(p, log) {
  const grab = async () => { log.dom.push(await p.evaluate(`document.body.innerText + ' ' + [...document.querySelectorAll('[title],[aria-label]')].map((e) => (e.getAttribute('title') || '') + ' ' + (e.getAttribute('aria-label') || '')).join(' ')`)); };
  await open(p); await grab();
  await planOf(p, 'katalog-widok'); await sleep(1500); await grab();
  await hiddenListed(p); await openOthers(p); await grab();
  await p.domClick(pinEl('done')); await sleep(1500); await grab();   // „Zakończone”: the archive the list opens
  await openView(p); await grab();
  for (const v of ['releases', 'findings', 'graph']) { await click(p, 'view:' + v); await grab(); }
  for (const id of ['M1', 'M2', 'M3', 'M4']) { await click(p, 'open:' + id); await grab(); await click(p, 'part:journal'); await grab(); await click(p, 'back'); }
  await click(p, 'open:M2'); await click(p, 'doc:docs/milestones/M2-katalog.md');
  await must(p, `/SASIAD-opinii/.test((document.querySelector('#view-docs .md') || {}).textContent || '')`, 'dokument M2');
  log.docDom.push(await p.evaluate(`document.querySelector('#view-docs .md').innerText`));
  await p.domClick(`[...document.querySelectorAll('button.doc-item[data-doc]')].find((b) => b.getAttribute('data-doc') === 'docs/releases.md')`);
  await must(p, `/SASIAD-wydan/.test((document.querySelector('#view-docs .md') || {}).textContent || '')`, 'plan wydań');
  log.docDom.push(await p.evaluate(`document.querySelector('#view-docs .md').innerText`));
  await sleep(500);
}
const dump = (name, log) => writeFileSync(`${ctx.out}/net-${name}.json`, JSON.stringify({ requests: log.requests, responses: log.responses, events: log.events, dom: log.dom, docDom: log.docDom }));
suite('answers', (s) => {
  let c, anonLog, signedLog, anonPage;
  s.setup(async () => { c = await connect(); return { c }; });
  s.add('MS-ANON-1', 'bez logowania: pozycja projektu i widok jak dla planów (opinie, dziennik, wydania, dokumenty), bez kontrolek zgody', async () => {
    anonPage = await newPage(c, 'anon'); anonLog = record(anonPage); errors.length = 0;
    await sweep(anonPage, anonLog); await anonLog.settle(); dump('anonymous', anonLog);
    await openView(anonPage); const text = await msText(anonPage);
    const controls = await anonPage.evaluate(`[...document.querySelectorAll('button[data-approve], #wmilestones input, #wmilestones form, #wmilestones textarea, #wmilestones select')].filter((e) => e.getClientRects().length).length`);
    const state = await anonPage.evaluate(`fetch('/_api/v1/session').then((r) => r.json()).then((x) => !x.user)`);
    await click(anonPage, 'open:M2'); await click(anonPage, 'part:journal'); const journal = await msText(anonPage);
    return { ok: state && controls === 0 && /Źródło:\s*proj gałąź main/.test(text) && journal.includes('SASIAD-dziennika') && journal.includes('SASIAD-opinii') && journal.includes('github:demo/repo#7'), state, controls, text: text.slice(0, 200) };
  });
  s.add('MS-ANON-2', 'konsola widoku anonimowego bez wyjątków i błędów', async () => consoleVerdict());
  s.add('MS-SIGNED-1', 'kontrola: ten sam obchód po zalogowaniu', async () => {
    const p = await newPage(c, 'signed'); await loginPage(p, ctx.page, 'approver'); signedLog = record(p);
    await sweep(p, signedLog); await signedLog.settle(); dump('signed', signedLog);
    return { ok: signedLog.responses.length > 10, n: signedLog.responses.length };
  });
  s.add('MS-EXT-1', 'żadne żądanie nie idzie poza serwer strony', async () => {
    const urls = anonLog.requests.concat(signedLog.requests).map((r) => r.url); const out = external(urls);
    return { ok: urls.length > 40 && out.length === 0, out: out.slice(0, 5), n: urls.length };
  });
  s.add('MS-EXT-0', 'kontrola detektora: żądanie na inny host jest widziane', async () => {
    const p = await newPage(c, 'control', { bypassCSP: true }); const log = record(p); await p.go(ctx.page + '/', 800);
    await p.evaluate(`new Promise((ok) => { const i = new Image(); i.onerror = i.onload = () => ok(true); i.src = 'http://kanarek-zewnetrzny.invalid/kontrola.png'; document.body.appendChild(i); setTimeout(ok, 4000); })`);
    await sleep(500); const out = external(log.requests.map((r) => r.url));
    return { ok: out.length === 1, out };
  });
});

// ------------------------------------------------------------------------------------------------ consent
suite('consent', (s) => {
  let page, log;
  const consent = `[...document.querySelectorAll('button[data-approve]')]`;
  s.setup(async () => { const c = await connect(); page = await newPage(c, 'consent'); log = record(page); await loginPage(page, ctx.page, 'approver'); return { c }; });
  s.add('MS-CONSENT-0', 'kontrola: w zakładce czeka przycisk zgody, a zapis POST logowania jest widziany w rejestrze', async () => {
    await open(page);
    await must(page, `${consent}.some((b) => b.getClientRects().length > 0)`, 'przycisk CP', 15000);
    const login = posts(log.requests).map((r) => new URL(r.url).pathname);
    return { ok: login.includes('/_api/v1/login'), login };
  });
  s.add('MS-CONSENT-1', 'w widoku nie ma kontrolek zgody; klawiatura do nich nie dochodzi; żaden przycisk ani klawisz nie wysyła zapisu', async () => {
    await open(page); await page.domClick(pinEl('milestones')); await sleep(600);
    const from = log.requests.length;
    const visible = () => page.evaluate(`${consent}.filter((b) => b.getClientRects().length > 0).length + document.querySelectorAll('#wmilestones [data-approve]').length`);
    let max = await visible(); const reached = [];
    for (let i = 0; i < 90; i++) { await page.key('Tab'); const hit = await page.evaluate(`(() => { const a = document.activeElement; return a && a.closest && a.closest('#app') ? a.outerHTML.slice(0, 120) : null; })()`); if (hit) reached.push(hit); }
    const clicked = [];
    // The head of the view holds „Wyloguj” (the account of the session): it has to be there, and the sweep leaves it alone - it ends the session.
    const signOut = await page.evaluate(`[...${MS}.querySelectorAll('[data-session=logout]')].some((b) => b.getClientRects().length > 0)`);
    const all = () => page.evaluate(`[...${MS}.querySelectorAll('[data-ms-focus]:not([data-session=logout])')].map((b) => b.getAttribute('data-ms-focus')).filter((k) => !k.startsWith('doc:') && !k.startsWith('tab:') && k !== 'back')`);
    for (const view of ['view:graph', 'view:releases', 'view:findings']) {
      await click(page, view);
      for (const k of await all()) {
        if (k.startsWith('view:')) continue;
        if (!(await page.evaluate(`!!${key(k)}`))) continue;
        await page.domClick(key(k)); clicked.push(k); max = Math.max(max, await visible());
        if (await page.evaluate(`!!${key('back')}`)) { await page.domClick(key('part:journal')); await page.domClick(key('back')); await click(page, view); }
      }
    }
    await page.evaluate(`(() => { const a = document.activeElement; if (a && a.matches('[data-session=logout]')) a.blur(); return true; })()`);
    for (const k of ['Enter', 'Escape', '1', '2', '3', '4', '5', 'a', 'g', 'c', 'y', 'r']) await page.key(k);
    const dialog = await page.evaluate(`!!document.querySelector('dialog[open]')`);
    await sleep(1000);
    const writes = posts(log.requests.slice(from)).map((r) => r.method + ' ' + new URL(r.url).pathname);
    return { ok: signOut && max === 0 && reached.length === 0 && writes.length === 0 && !dialog && clicked.length >= 5, signOut, max, reached: reached.slice(0, 3), writes, dialog, clicked: clicked.length };
  });
  s.add('MS-CONSENT-2', 'okno zgody otwarte w zakładce nie zostaje nad widokiem po „wstecz”; nic nie jest zapisane', async () => {
    await open(page); await page.domClick(pinEl('milestones')); await sleep(500);
    await page.evaluate('history.back(); true'); await sleep(900);
    await must(page, `${consent}.some((b) => b.getClientRects().length > 0 && !b.disabled)`, 'przycisk CP po powrocie', 15000);
    const from = log.requests.length;
    await page.clickEl(`${consent}.find((b) => b.getClientRects().length > 0 && !b.disabled)`); await sleep(600);
    const armed = await page.evaluate(`({ dialog: !!document.querySelector('dialog[open]'), armed: !!document.querySelector('button[data-approve].is-armed') })`);
    await page.evaluate('history.forward(); true'); await sleep(900);
    const bar = await navState(page);
    const dialog = await page.evaluate(`!!document.querySelector('dialog[open]')`);
    await page.key('Enter'); await sleep(900);
    const writes = posts(log.requests.slice(from)).map((r) => new URL(r.url).pathname);
    return { ok: (armed.dialog || armed.armed) && bar.ms && !bar.app && !dialog && writes.length === 0, armed, ms: bar.ms, dialog, writes };
  });
});

// ------------------------------------------------------------------------------------------------ live refresh
suite('live', (s) => {
  let page;
  const LIMIT = 15000;   // the fields are cached for 30 s and a page of one tab asks again only on a change: sooner than that proves the watcher
  const edit = (path, from, to) => { const t = readFileSync(path, 'utf8'); if (!t.includes(from)) throw new Error('brak w pliku: ' + from); writeFileSync(path, t.replace(from, to)); };
  const alive = () => page.evaluate('window.__bezPrzeladowania === 7');
  const settle = async () => { await sleep(4000); };
  s.setup(async () => { const c = await connect(); page = await newPage(c, 'live'); await openView(page); await page.evaluate('window.__bezPrzeladowania = 7; true'); await settle(); return { c }; });
  s.add('MS-LIVE-1', 'zmiana planu w niedołączonym worktree', async () => {
    await click(page, 'open:M2'); const before = await rowOf(page, 'P4');
    edit(ctx.plan, 'Milestone: M2/P4', 'Milestone: M2/P3');
    const w = await page.waitFor(`[...${MS}.querySelectorAll('.ms-table tbody tr')].some((r) => r.cells[0].textContent.trim() === 'P3' && r.textContent.includes('tagi-proba'))`, LIMIT);
    return { ok: before.includes('tagi-proba') && w.ok && !(await rowOf(page, 'P4')).includes('tagi-proba') && await alive(), ms: w.ms, before };
  });
  s.add('MS-LIVE-2', 'zmiana pliku milestone', async () => {
    await settle();
    edit(ctx.project + '/docs/milestones/M2-katalog.md', '# Milestone M2: Katalog', '# Milestone M2: Katalog-po-zmianie');
    const w = await page.waitFor(`${MS}.textContent.includes('Katalog-po-zmianie')`, LIMIT);
    return { ok: w.ok && await alive(), ms: w.ms };
  });
  s.add('MS-LIVE-3', 'zmiana pamięci trackera', async () => {
    await settle();
    mkdirSync(ctx.project + '/.skillsync', { recursive: true });
    writeFileSync(ctx.project + '/.skillsync/milestone-tracker.json', JSON.stringify({ schema: 1, milestones: { M2: { key: 'github:demo/repo#7', state: 'Stan-po-odczycie', readAt: '2026-03-02T09:15:00+01:00', drift: false } } }));
    const w = await page.waitFor(`${MS}.textContent.includes('Stan-po-odczycie')`, LIMIT);
    return { ok: w.ok && await alive(), ms: w.ms };
  });
  s.add('MS-LIVE-4', 'zmiana planu wydań', async () => {
    await click(page, 'back'); await click(page, 'view:releases'); await settle();
    edit(ctx.project + '/docs/releases.md', '## Wydanie 2.2.0', '## Wydanie 2.9.0\n\nStatus: planned\n\n## Wydanie 2.2.0');
    const w = await page.waitFor(`[...${MS}.querySelectorAll('.ms-release .ms-card-title')].some((e) => e.textContent.includes('2.9.0'))`, LIMIT);
    return { ok: w.ok && await alive(), ms: w.ms };
  });
});

// ------------------------------------------------------------------------------------------------ one tab
suite('single', (s) => {
  let page;
  s.setup(async () => { const c = await connect(); page = await newPage(c, 'single'); errors.length = 0; return { c }; });
  s.add('MS-ONE-1', 'jedna zakładka: lista z jednym planem i pozycjami „Milestone’y” i „Zakończone”, bez paska zakładek; klawiatura (Enter wchodzi i wychodzi), wstecz i dalej', async () => {
    await open(page);
    const start = await navState(page);
    const reached = await tabTo(page, `el.getAttribute('data-pl-pin') === 'milestones' && !!el.closest('#wplans')`, 40);
    await page.key('Enter'); await sleep(900); const on = await navState(page);
    const graph = await page.evaluate(shown(`${MS}.querySelector('.ms-layers')`));
    await page.key('Enter'); await sleep(900); const off = await navState(page);
    await page.evaluate('history.back(); true'); await sleep(900); const back = await navState(page);
    await page.evaluate('history.forward(); true'); await sleep(900); const forward = await navState(page);
    const ok = start.shown && !start.legacyBar && start.rows.length === 1 && start.pins.milestones && start.pins.done && !(start.other && start.other.rows.length) && reached
      && on.pins.milestones.active && on.ms && !on.app && on.focus === 'pin:milestones' && on.search === '?view=milestones' && graph
      && !off.pins.milestones.active && off.app && !off.ms && (off.search === '' || ADDRESS_P.test(off.search)) && back.ms && back.pins.milestones.active && forward.app && !forward.ms;
    return { ok, start, on, off, back, forward };
  });
  s.add('MS-ONE-2', 'jedna zakładka: adres ?view=milestones, przeładowanie i otwarcie dokumentu wraca do planu; stary adres ?tab=milestones prowadzi do tego samego widoku', async () => {
    await openView(page); await page.reload(1500);
    await must(page, shown(`${MS}.querySelector('.ms-layers')`), 'widok po przeładowaniu');
    await click(page, 'open:M2'); await click(page, 'doc:docs/milestones/M2-katalog.md');
    await must(page, `/Milestone M2: Katalog/.test((document.querySelector('#view-docs .md') || {}).textContent || '') && !document.getElementById('app').hidden`, 'dokument');
    const bar = await navState(page);
    await open(page, '/?tab=milestones'); await must(page, shown(`${MS}.querySelector('.ms-layers, .ms-empty')`), 'widok po starym adresie');
    const legacy = await navState(page); const v = consoleVerdict();
    return { ok: bar.app && !bar.ms && !/view=|tab=/.test(bar.search) && !bar.pins.milestones.active && !!selected(bar) && legacy.ms && legacy.pins.milestones.active && legacy.search === '?view=milestones' && v.ok, bar, legacy, v };
  });
});
suite('hidden', (s) => {
  let page;
  s.setup(async () => { const c = await connect(); page = await newPage(c, 'hidden'); return { c }; });
  s.add('MS-ONE-3', 'jedna zakładka z ukrytym worktree: pozycja „Milestone’y” i sekcja „Inne worktree” (zwinięta, z powodem „niedołączony”, bez ścieżki), obsługa z klawiatury', async () => {
    await open(page); await hiddenListed(page); const start = await navState(page);
    const folded = !!start.other && !start.other.open && String(start.other.count) === '1';
    const reached = await tabTo(page, `el.getAttribute('data-pl-focus') === 'all'`, 60); await page.key('Enter'); await sleep(500);
    const opened = await navState(page);
    await page.domClick(pinEl('milestones')); await sleep(600);
    const on = await navState(page); const dom = await html(page);
    const row = opened.other && opened.other.rows.find((r) => r.name === 'tagi-proba');
    const ok = start.shown && !start.legacyBar && start.pins.milestones && folded && reached && opened.other.open && !!row && /niedołączony/.test(row.text)
      && on.ms && on.pins.milestones.active && !dom.includes(ctx.unattached);
    return { ok, start, opened, reached };
  });
});

// ------------------------------------------------------------------------------------------------ a tab that goes
// The page opens on the plan of the attached worktree by the OLD address `?tab=<id>` (it has to lead to the plan of that tab: `?p=<id>`).
async function goneSetup(page) {
  await open(page);
  const wt = await tabId(page, 'katalog-widok'), mainPlan = await planOfTab(page, 'proj'), wtPlan = await planOfTab(page, 'katalog-widok');
  await open(page, '/?tab=' + wt); await sleep(800);
  await must(page, `${rowEl(wtPlan)} && ${rowEl(wtPlan)}.getAttribute('aria-current') === 'true'`, 'plan zakładki ze starego adresu', 15000);
  const redirected = await navState(page);
  return { wt, mainPlan, wtPlan, redirected };
}
// The tab of the worktree goes (`dashboard detach`): the page names it in an alert and in „Inne worktree” and does not switch by itself.
const goneShown = (p) => must(p, `[...${PL}.querySelectorAll('.wt-alert')].some((a) => a.getClientRects().length > 0 && /katalog-widok/.test(a.textContent))`, 'alert o zniknięciu worktree', 60000);
suite('gone', (s) => {
  let page;
  s.setup(async () => { const c = await connect(); page = await newPage(c, 'gone'); return { c }; });
  s.add('MS-GONE-1', 'jedyna pozostała zakładka: zniknięcie worktree to alert i wiersz w „Inne worktree”, strona nie przełącza się sama; wybór planu z klawiatury, potem „Milestone’y”', async () => {
    const { mainPlan, wtPlan, redirected } = await goneSetup(page);
    const before = await navState(page);
    cli('dashboard', 'detach', ctx.attached);
    await goneShown(page);
    await sleep(6500);
    const ghost = await navState(page);
    const reached = await tabTo(page, `el.classList.contains('pl-row') && !!el.closest('#wplans')`, 60);
    await page.evaluate(`${rowEl(mainPlan)}.focus(); true`); await page.key('Enter'); await sleep(1800);
    const chosen = await navState(page);
    await tabTo(page, `el.getAttribute('data-pl-pin') === 'milestones'`, 40, true); await page.key('Enter'); await sleep(900);
    const on = await navState(page);
    const graph = await page.evaluate(shown(`${MS}.querySelector('.ms-layers')`));
    const goneRow = ghost.other && ghost.other.rows.find((r) => r.name === 'katalog-widok');
    const ok = redirected.search === '?p=' + wtPlan && selected(redirected) === wtPlan && before.pins.milestones && !before.alerts.some((a) => a.kind === 'error')
      && ghost.alerts.some((a) => a.kind === 'error' && /katalog-widok/.test(a.text)) && !!goneRow && goneRow.gone && ghost.app && !ghost.ms && !ghost.done && !ghost.rows.some((r) => r.id === wtPlan)
      && reached && selected(chosen) === mainPlan && !chosen.alerts.some((a) => a.kind === 'error') && !(chosen.other && chosen.other.rows.some((r) => r.gone))
      && on.pins.milestones.active && on.ms && graph && on.search === '?view=milestones';
    return { ok, redirected: redirected.search, before: before.rows, ghost, reached, chosen, on: on.search };
  });
});
suite('goneview', (s) => {
  let page;
  s.setup(async () => { const c = await connect(); page = await newPage(c, 'goneview'); return { c }; });
  s.add('MS-GONE-2', 'zakładka znika spod widoku „Milestone’y”: widok zostaje, alert i wiersz w „Inne worktree” są widoczne, a z klawiatury można wyjść do planu', async () => {
    const { mainPlan } = await goneSetup(page);
    await page.domClick(pinEl('milestones')); await sleep(800);
    const before = await navState(page);
    cli('dashboard', 'detach', ctx.attached);
    await goneShown(page);
    await sleep(1500);
    const ghost = await navState(page);
    // the pin and the shown panel agree: the milestones, or the page of the plan, never one of them with the pin of the other
    const consistent = ghost.ms ? ghost.pins.milestones.active && !ghost.app : ghost.app && !ghost.pins.milestones.active;
    const reached = await tabTo(page, `el.classList.contains('pl-row') && !!el.closest('#wplans')`, 60);
    await page.evaluate(`${rowEl(mainPlan)}.focus(); true`); await page.key('Enter'); await sleep(1800);
    const chosen = await navState(page);
    const ok = before.pins.milestones.active && before.ms && consistent && ghost.alerts.some((a) => a.kind === 'error') && reached && selected(chosen) === mainPlan && chosen.app && !chosen.ms
      && !chosen.alerts.some((a) => a.kind === 'error');
    return { ok, consistent, before: before.search, ghost, reached, chosen };
  });
});

// ------------------------------------------------------------------------------------------------ without milestones
async function plain(page) {
  const s = await navState(page);
  const status = await page.evaluate(`fetch('/api/status').then((r) => r.json()).then((d) => ['milestones', 'releases', 'milestoneFindings', 'milestoneSource'].filter((k) => k in d))`);
  const extra = await page.evaluate(`({ ms: !!document.querySelector('#wmilestones').children.length, warn: !!document.getElementById('msWarn') && document.getElementById('msWarn').getClientRects().length > 0, text: /Milestone|milestone/.test(document.body.innerText),
    group: [...document.querySelectorAll('button.doc-item[data-doc]')].some((b) => /milestones|releases\\.md/.test(b.getAttribute('data-doc'))) })`);
  return { s, status, extra, clean: status.length === 0 && !extra.ms && !extra.warn && !extra.text && !extra.group && !s.ms && s.app && !s.pins.milestones && !s.legacyBar };
}
suite('plain', (s) => {
  let page;
  s.setup(async () => { const c = await connect(); page = await newPage(c, 'plain'); errors.length = 0; return { c }; });
  s.add('MS-PLAIN-1', 'bez milestone i bez ukrytych worktree: lista z jednym planem, bez pozycji „Milestone’y”, bez pól; adresy ?view=milestones i ?tab=milestones wracają do widoku planu', async () => {
    await open(page); const a = await plain(page);
    await open(page, '/?view=milestones'); await sleep(1000); const b = await plain(page);
    await open(page, '/?tab=milestones'); await sleep(1000); const c = await plain(page);
    const v = consoleVerdict();
    const back = (x) => !/milestones/.test(x.s.search);
    return { ok: a.clean && a.s.shown && a.s.pins.done && a.s.rows.length === 1 && b.clean && back(b) && c.clean && back(c) && v.ok, a, b, c, v };
  });
});
suite('plaintabs', (s) => {
  let page;
  s.setup(async () => { const c = await connect(); page = await newPage(c, 'plaintabs'); errors.length = 0; return { c }; });
  s.add('MS-PLAIN-2', 'bez milestone, z worktree: lista dwóch planów, „Zakończone” i „Inne worktree” z niedołączonym worktree, bez pozycji „Milestone’y”', async () => {
    await open(page); await hiddenListed(page); const a = await plain(page);
    const titles = a.s.rows.map((r) => r.title);
    await open(page, '/?view=milestones'); await sleep(1200); const b = await plain(page);
    const v = consoleVerdict();
    return { ok: a.clean && a.s.rows.length === 2 && a.s.pins.done && a.s.other && a.s.other.count === '1' && a.s.other.rows.some((r) => r.name === 'tagi-proba') && b.clean && !/milestones/.test(b.s.search) && v.ok, titles, a, b, v };
  });
});

// ------------------------------------------------------------------------------------------------ themes and widths
const LAYOUT = `(() => {
  const root = document.getElementById('wmilestones'); const de = document.documentElement;
  const canvas = document.createElement('canvas'); canvas.width = canvas.height = 1; const g = canvas.getContext('2d', { willReadFrequently: true });
  const rgba = (c) => { g.clearRect(0, 0, 1, 1); g.fillStyle = c; g.fillRect(0, 0, 1, 1); const d = g.getImageData(0, 0, 1, 1).data; return [d[0], d[1], d[2], d[3] / 255]; };
  const over = (top, bottom) => [0, 1, 2].map((i) => top[i] * top[3] + bottom[i] * (1 - top[3])).concat(1);
  const background = (el) => { const stack = []; for (let e = el; e; e = e.parentElement) { const c = rgba(getComputedStyle(e).backgroundColor); if (c[3] > 0) stack.push(c); if (c[3] >= 1) break; }
    let out = [255, 255, 255, 1]; for (const c of stack.reverse()) out = over(c, out); return out; };
  const lum = (c) => { const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); }; return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2]); };
  const poor = []; const outside = []; let texts = 0;
  for (const el of root.querySelectorAll('*')) {
    const r = el.getBoundingClientRect(); const cs = getComputedStyle(el);
    if (!r.width || !r.height || cs.visibility === 'hidden') continue;
    if (!el.closest('.ms-layers') && (r.right > de.clientWidth + 1 || r.left < -1) && r.width > 1) outside.push((el.className || el.tagName) + ' ' + Math.round(r.left) + '..' + Math.round(r.right));
    if (![...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim())) continue;
    if (r.width <= 1 || el.closest('.sr-only')) continue;
    texts++;
    const bg = background(el); const fg = over(rgba(cs.color), bg); const a = lum(fg), b = lum(bg); const ratio = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
    const large = parseFloat(cs.fontSize) >= 24 || (parseFloat(cs.fontSize) >= 18.66 && Number(cs.fontWeight) >= 700);
    if (ratio < (large ? 3 : 4.5)) poor.push({ text: el.textContent.trim().slice(0, 40), cls: el.className, ratio: Math.round(ratio * 100) / 100, color: cs.color });
  }
  return { client: de.clientWidth, scroll: de.scrollWidth, bodyScroll: document.body.scrollWidth, texts, poor: poor.slice(0, 8), poorCount: poor.length, outside: outside.slice(0, 8), page: lum(background(document.body)) };
})()`;
const COLUMNS = `(() => { const r = document.querySelector('#wmilestones .ms-layers'); const boxes = [...r.querySelectorAll('.ms-layer')].map((e) => { const b = e.getBoundingClientRect(); return { x: Math.round(b.left), y: Math.round(b.top), w: Math.round(b.width) }; });
  return { boxes, scroll: r.scrollWidth, client: r.clientWidth }; })()`;
suite('layout', (s) => {
  let c; const pages = {};
  s.setup(async () => { c = await connect(); return { c }; });
  for (const [size, width] of [['wide', 1440], ['narrow', 375]]) for (const scheme of ['light', 'dark']) {
    s.add(`MS-LAYOUT-${size}-${scheme}`, `${width} px, motyw ${scheme}: kolumny albo stos warstw, bez poziomego przewijania strony, kontrast tekstu`, async () => {
      const page = await newPage(c, size + scheme); pages[size + scheme] = page;
      await page.media('prefers-color-scheme', scheme); await page.size(width, 900); errors.length = 0;
      await openView(page);
      const views = {}; const grab = async (name) => { await sleep(250); views[name] = await page.evaluate(LAYOUT); await page.shot(`${size}-${scheme}-${name}`); };
      await grab('graph'); const columns = await page.evaluate(COLUMNS);
      await click(page, 'view:releases'); await grab('releases');
      await click(page, 'view:findings'); await grab('findings');
      await click(page, 'view:graph'); await click(page, 'open:M2'); await grab('packages');
      await click(page, 'part:journal'); await grab('journal');
      const b = columns.boxes;
      const arranged = size === 'wide'
        ? b.length >= 8 && b.every((x, i) => i === 0 || (x.x > b[i - 1].x && Math.abs(x.y - b[0].y) <= 1)) && columns.scroll > columns.client
        : b.length >= 8 && b.every((x, i) => i === 0 || (Math.abs(x.x - b[0].x) <= 1 && x.y > b[i - 1].y)) && columns.scroll <= columns.client + 1;
      const bad = Object.entries(views).filter(([, v]) => v.scroll > v.client || v.poorCount > 0 || v.outside.length > 0 || v.texts < 10 || (scheme === 'dark' ? v.page > 0.2 : v.page < 0.7));
      return { ok: arranged && bad.length === 0, arranged, layers: b.length, region: [columns.scroll, columns.client], bad: Object.fromEntries(bad) };
    });
  }
  s.add('MS-THEME-1', 'klawisz motywu działa także w widoku; klawisze strony pod widokiem nie', async () => {
    const page = pages.widelight; await openView(page);
    const bg = () => page.evaluate(`getComputedStyle(document.body).backgroundColor`); const hash = () => page.evaluate('location.hash');
    const a = await bg(), h = await hash(); await page.key('t'); await sleep(400); const b = await bg();
    for (const k of ['1', '2', '3', '4']) await page.key(k);
    const bar = await navState(page); await page.key('t'); await sleep(400); const back = await bg();
    return { ok: a !== b && back === a && bar.ms && (await hash()) === h, a, b };
  });
  // the focused element against the viewport and, for a card of the graph, against the region of the columns
  const FOCUSED = `(() => { const el = document.activeElement; const r = el.getBoundingClientRect(); const region = el.closest('.ms-layers'); const box = region ? region.getBoundingClientRect() : null;
    return { key: el.getAttribute('data-ms-focus'), inViewport: r.bottom > 0 && r.top < innerHeight && r.right > 0 && r.left < innerWidth, inRegion: !box || (r.right > box.left + 1 && r.left < box.right - 1) }; })()`;
  // Tab to the card of `id` in the columns, open it with Enter, come back with Enter: where the focus is before and after.
  async function roundTrip(page, id) {
    const reached = await tabTo(page, `el.getAttribute('data-ms-focus') === 'open:${id}' && !!el.closest('.ms-layers')`, 120);
    const before = await page.evaluate(FOCUSED);
    await page.key('Enter'); await sleep(400);
    const title = await focusedKey(page);
    const back = await tabTo(page, `el.getAttribute('data-ms-focus') === 'back'`, 40, true); await page.key('Enter'); await sleep(600);
    return { reached, back, title, before, after: await page.evaluate(FOCUSED) };
  }
  const returned = (r, id) => r.reached && r.back && r.title === 'ms-detail-title' && r.before.inViewport && r.before.inRegion && r.after.key === 'open:' + id && r.after.inViewport && r.after.inRegion;
  s.add('MS-KBD-3', 'graf szerszy niż widok: obszar warstw przewija się strzałkami; daleka karta z klawiatury, po powrocie fokus i karta widoczne', async () => {
    const page = pages.widelight; await openView(page);
    await tabTo(page, `el.getAttribute('data-pl-pin') === 'milestones'`, 40);
    const reached = await tabTo(page, `el.getAttribute('data-ms-focus') === 'layers'`, 80);
    const left = () => page.evaluate(`${MS}.querySelector('.ms-layers').scrollLeft`);
    const a = await left(); for (let i = 0; i < 6; i++) await page.key('ArrowRight'); await sleep(900); const b = await left();
    const named = await page.evaluate(`(() => { const r = document.activeElement; return [r.getAttribute('role'), (r.getAttribute('aria-label') || '').length > 0]; })()`);
    const trip = await roundTrip(page, 'M11'); const scrolled = await left();
    return { ok: reached && a === 0 && b > 0 && named[0] === 'region' && named[1] && returned(trip, 'M11') && scrolled > 0, a, b, named, trip, scrolled };
  });
  s.add('MS-KBD-4', 'wąski widok: karta z dołu grafu z klawiatury, po powrocie ze szczegółów fokus jest na niej i na ekranie', async () => {
    const page = pages.narrowlight; await openView(page);
    await tabTo(page, `el.getAttribute('data-pl-pin') === 'milestones'`, 40);
    const trip = await roundTrip(page, 'M11');
    return { ok: returned(trip, 'M11'), trip };
  });
});

const s = new Suite(ctx.suite);
if (!suites[ctx.suite]) { console.error('unknown suite ' + ctx.suite); process.exit(2); }
suites[ctx.suite](s);
const teardown = async (x) => { if (x) await x.c.closeAll(); };
s.teardown(teardown);
await s.main();
"""


if __name__ == "__main__":
    unittest.main()
