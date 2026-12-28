"""CORE-2100 F5: the project item „Milestone'y” of the status page.

- `Server`: the documents of the milestones (`docs/milestones/*.md` and exactly `docs/releases.md`; any other file right in `docs/` stays refused, also through a
  link), their group in the document browser only in the source checkout, the watcher over the files of the source, the cache of the milestone fields (computed
  once per change of the watched files, not per request), the anonymous view of the header of the source, and a project without milestone files (no change).
- `View` (node, the shadow DOM of the renderer tests): `createMilestoneView` draws the graph in layers, the ready packages, the open gates, the releases, the
  findings and one milestone (packages with their reasons, gates, journal, opinions, tracker) from the fields of the status; a link to a worktree tab only for a
  registered tab; data only as text; PL and EN (every `ui.ms.*` key reached in English, no Polish character there).
- `ProjectItem` (node): the tab bar draws the project item between the worktree tabs and the History, labels its own panel and keeps the keys of the tablist.

    python3 -m unittest tests.test_skillsync_milestone_page
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from skillsync_workflow.dashboard import core as engine  # noqa: E402
from skillsync_workflow.dashboard import http as srv  # noqa: E402
from skillsync_workflow import milestone_cli  # noqa: E402
from tests.test_skillsync_dashboard_renderer import NODE_MAJOR, fixture_files, ms  # noqa: E402
from tests.test_skillsync_dashboard_renderer_i18n import HEAD, PAGE_MS_KEYS, POLISH, run_node, ui_catalog  # noqa: E402
from tests.test_skillsync_milestone_check import SPEC_ERRORS, SPEC_WARNINGS  # noqa: E402

EXAMPLE = ROOT / "tests" / "fixtures" / "milestone" / "example"
SKIP = unittest.skipUnless(NODE_MAJOR >= 18, "set SKILLSYNC_TEST_NODE (or have node on PATH), node >= 18")
TAB_MAIN, TAB_WT = "main", "3fa9c1d20b7e"
CREATE_KEYS = PAGE_MS_KEYS   # drawn by the page of a tab (`create`), not by the view: `PageOfATab` and `DocumentList` here, the English run of the renderer i18n test


def project(base: Path, with_milestones: bool = True) -> Path:
    root = base / "proj"
    (root / "docs" / "plans").mkdir(parents=True)
    if with_milestones:
        shutil.copytree(EXAMPLE / "docs", root / "docs", dirs_exist_ok=True)
    (root / "docs" / "plans" / "2026-01-01-plan.md").write_text("# Plan: Widok\n\nStatus: in_progress\nMilestone: M2/P3\n\n## Progress\n\n- [ ] S1 krok\n",
                                                                  encoding="utf-8")
    return root


class ServerCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="ms-page-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.root = project(self.tmp)
        self.board = srv.Board(self.root, prototype_port=1)
        self.board.prototype_acceptance = lambda slug: None


class Documents(ServerCase):
    def test_the_milestone_files_and_the_release_plan_are_documents_and_nothing_else_right_in_docs(self) -> None:
        (self.root / "docs" / "other.md").write_text("# Inny\n", encoding="utf-8")
        (self.root / "docs" / "milestones" / "deeper").mkdir()
        (self.root / "docs" / "milestones" / "deeper" / "M9-x.md").write_text("# Milestone M9: x\n", encoding="utf-8")
        self.assertEqual(self.board.doc("docs/releases.md")["title"], "Plan wydań")
        self.assertEqual(self.board.doc("docs/milestones/M2-katalog.md")["title"], "Milestone M2: Katalog")
        for refused in ("docs/other.md", "docs/milestones/deeper/M9-x.md", "docs/releases.md/x.md", "docs/RELEASES.md", "docs/../docs/other.md", "/docs/releases.md"):
            with self.subTest(refused=refused):
                self.assertIsNone(self.board.doc(refused))

    def test_the_release_plan_has_no_status_in_the_group_and_a_milestone_keeps_its_own(self) -> None:
        """The `Status:` lines of `docs/releases.md` belong to single releases: the list draws no chip for the whole release plan."""
        text = (self.root / "docs" / "releases.md").read_text(encoding="utf-8")
        self.assertIsNotNone(engine.doc_status(text)[0], "control: the file has a `Status:` line a header reader finds")
        for attempt in ("first", "cached"):
            with self.subTest(attempt=attempt):
                group = next(group for group in self.board.status()["docs"] if group["key"] == "milestones")
                items = {item["path"]: item["status"] for item in group["items"]}
                self.assertIsNone(items["docs/releases.md"])
                self.assertEqual(items["docs/milestones/M1-fundament.md"], "done")
                fields = milestone_cli.dashboard_fields(self.root, [])
                self.assertIsNone(engine.milestone_group(self.root, fields)["items"][0]["status"])
        self.assertIsNone(self.board.doc("docs/releases.md")["status"], "the preview draws no chip either")
        self.assertEqual(self.board.doc("docs/milestones/M1-fundament.md")["status"], "done", "control: a milestone keeps its own")

    @unittest.skipUnless(hasattr(os, "symlink"), "no symbolic links")
    def test_a_release_plan_that_is_a_link_to_another_file_of_docs_is_refused(self) -> None:
        (self.root / "docs" / "other.md").write_text("# Inny\n", encoding="utf-8")
        (self.root / "docs" / "releases.md").unlink()
        try:
            os.symlink(self.root / "docs" / "other.md", self.root / "docs" / "releases.md")
        except OSError as error:
            self.skipTest(f"no symbolic link here: {error}")
        self.assertIsNone(self.board.doc("docs/releases.md"))

    def test_without_the_function_no_document_of_the_milestones_opens(self) -> None:
        """A hand-written `docs/releases.md` (no release heading) and `docs/milestones/README.md` switch nothing on: 404 as before CORE-2100."""
        bare = project(self.tmp / "other", with_milestones=False)
        (bare / "docs" / "releases.md").write_text("# Wydania\n\nNotatki zespołu.\n", encoding="utf-8")
        (bare / "docs" / "milestones").mkdir()
        (bare / "docs" / "milestones" / "README.md").write_text("# Milestone'y\n", encoding="utf-8")
        board = srv.Board(bare, prototype_port=1)
        board.prototype_acceptance = lambda slug: None
        self.assertNotIn("milestones", board.status(), "control: the function is off")
        for rel in ("docs/releases.md", "docs/milestones/README.md"):
            with self.subTest(rel=rel):
                self.assertIsNone(board.doc(rel))

    def test_only_the_documents_of_the_group_open(self) -> None:
        (self.root / "docs" / "milestones" / "README.md").write_text("# Opis katalogu\n", encoding="utf-8")
        (self.root / "docs" / "milestones" / "notatki.md").write_text("# Notatki\n", encoding="utf-8")
        listed = {item["path"] for group in self.board.status()["docs"] if group["key"] == "milestones" for item in group["items"]}
        self.assertNotIn("docs/milestones/README.md", listed, "control")
        for rel in ("docs/milestones/README.md", "docs/milestones/notatki.md"):
            with self.subTest(rel=rel):
                self.assertIsNone(self.board.doc(rel))

    def test_the_paths_of_the_milestones_are_no_plan_spec_or_link(self) -> None:
        """The allowlist of the other documents is the one of 2.2.x: `docs/releases.md` is not a spec, a link of a document or a target of a plan link."""
        for rel in ("docs/releases.md", "docs/milestones/M2-katalog.md"):
            with self.subTest(rel=rel):
                self.assertFalse(engine.is_allowed_rel(rel))
                self.assertIsNone(engine.resolve_doc(self.root, rel))
        html = srv.render_markdown("[wydania](../releases.md) [M2](../milestones/M2-katalog.md) [plan](2026-01-01-plan.md)", "docs/plans/2026-01-01-plan.md")
        self.assertNotIn('data-doc="docs/releases.md"', html)
        self.assertNotIn('data-doc="docs/milestones/M2-katalog.md"', html)
        self.assertIn('data-doc="docs/plans/2026-01-01-plan.md"', html, "control: a link to a plan stays")
        plan = self.root / "docs" / "plans" / "2026-01-01-plan.md"
        plan.write_text(plan.read_text(encoding="utf-8").replace("Status: in_progress\n", "Status: in_progress\nSpec: docs/releases.md\n", 1), encoding="utf-8")
        data = self.board.status("docs/plans/2026-01-01-plan.md")
        self.assertFalse((data.get("spec") or {}).get("exists"), "a spec line naming the release plan resolves to nothing")

    @unittest.skipUnless(hasattr(os, "symlink"), "no symbolic links")
    def test_a_plan_that_is_a_link_to_the_release_plan_is_no_plan_and_no_document(self) -> None:
        link = self.root / "docs" / "plans" / "2026-02-01-wydania.md"
        try:
            os.symlink(self.root / "docs" / "releases.md", link)
            os.symlink(self.root / "docs" / "milestones" / "M2-katalog.md", self.root / "docs" / "plans" / "2026-02-02-m2.md")
        except OSError as error:
            self.skipTest(f"no symbolic link here: {error}")
        self.board.version += 1
        data = self.board.status()
        self.assertEqual([row["path"] for row in data["plans"]], ["docs/plans/2026-01-01-plan.md"])
        for rel in ("docs/plans/2026-02-01-wydania.md", "docs/plans/2026-02-02-m2.md"):
            with self.subTest(rel=rel):
                self.assertIsNone(self.board.doc(rel))
        self.assertEqual(self.board.doc("docs/releases.md")["title"], "Plan wydań", "control: the file itself opens")

    @unittest.skipUnless(hasattr(os, "symlink"), "no symbolic links")
    def test_a_milestone_document_that_is_a_link_is_refused(self) -> None:
        target = self.root / "docs" / "milestones" / "M4-pomoc.md"
        moved = self.root / "docs" / "plans" / "2026-01-02-pomoc.md"
        target.rename(moved)
        try:
            os.symlink(moved, target)
        except OSError as error:
            self.skipTest(f"no symbolic link here: {error}")
        self.board.version += 1
        self.assertIsNone(self.board.doc("docs/milestones/M4-pomoc.md"))

    def test_the_group_lists_the_release_plan_then_the_milestones_and_only_in_the_source(self) -> None:
        groups = {group["key"]: group for group in self.board.status()["docs"]}
        self.assertEqual([item["path"] for item in groups["milestones"]["items"]],
                         ["docs/releases.md", "docs/milestones/M1-fundament.md", "docs/milestones/M2-katalog.md", "docs/milestones/M3-raporty.md",
                          "docs/milestones/M4-pomoc.md"])
        self.assertEqual(groups["milestones"]["label"], "Milestone’y")
        fields = milestone_cli.dashboard_fields(self.root, [])
        self.assertIsNone(engine.milestone_group(self.tmp, fields), "a directory that is not the source checkout gets no group")
        self.assertEqual(engine.milestone_group(self.root, fields, "en")["label"], "Milestones")

    def test_a_project_without_milestone_files_sees_no_change(self) -> None:
        bare = project(self.tmp / "other", with_milestones=False)
        (bare / "docs" / "plans" / "2026-01-01-plan.md").write_text("# Plan: Widok\n\nStatus: in_progress\n\n## Progress\n\n- [ ] S1 krok\n", encoding="utf-8")
        board = srv.Board(bare, prototype_port=1)
        board.prototype_acceptance = lambda slug: None
        data = board.status()
        self.assertEqual([key for key in data if key in milestone_cli.STATUS_KEYS], [])
        self.assertNotIn("milestones", [group["key"] for group in data["docs"]])
        self.assertEqual(board._milestone_paths()[4:], [], "no folder of a worktree is watched without milestone files")
        with mock.patch.object(srv.Board, "_milestone_paths", lambda self: []):
            plain = board.signature()
        self.assertEqual(board.signature(), plain, "the signature of the watcher is the one of 2.1.x: the paths of the source do not exist")


GIT_ENV = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")} | {
    "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "demo", "GIT_AUTHOR_EMAIL": "demo@example.invalid",
    "GIT_COMMITTER_NAME": "demo", "GIT_COMMITTER_EMAIL": "demo@example.invalid"}


@unittest.skipUnless(shutil.which("git"), "no git")
class WorktreeTab(unittest.TestCase):
    """The copy of the files in a linked worktree is never a document: only the tab of the source checkout serves them."""

    def git(self, cwd: Path, *args: str) -> None:
        subprocess.run(["git", "-c", "commit.gpgsign=false", *args], cwd=cwd, check=True, capture_output=True, env=GIT_ENV, timeout=60)

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="ms-wt-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.source = project(self.tmp)
        self.git(self.source, "init", "-q", "-b", "main")
        self.git(self.source, "add", "-A")
        self.git(self.source, "commit", "-q", "-m", "demo")   # the milestone files are committed: the worktree has its own copies
        self.worktree = self.tmp / "side"
        self.git(self.source, "worktree", "add", "-q", "-b", "side", str(self.worktree))

    def test_the_worktree_tab_serves_no_copy_and_the_source_tab_serves_the_files(self) -> None:
        self.assertTrue((self.worktree / "docs" / "releases.md").is_file(), "control: the worktree has a copy")
        side, main = srv.Board(self.worktree, prototype_port=1), srv.Board(self.source, prototype_port=1)
        for board in (side, main):
            board.prototype_acceptance = lambda slug: None
        self.assertIn("milestones", side.status(), "control: the worktree tab shows the data of the source")
        self.assertNotIn("milestones", [group["key"] for group in side.status()["docs"]])
        for rel in ("docs/releases.md", "docs/milestones/M2-katalog.md"):
            with self.subTest(rel=rel):
                self.assertIsNone(side.doc(rel))
                self.assertIsNotNone(main.doc(rel))

    def plan_in_worktree(self) -> Path:
        plan = self.worktree / "docs" / "plans" / "2026-03-01-widok.md"
        plan.write_text("# Plan: Widok\n\nStatus: in_progress\nMilestone: M2/P4\n\n## Progress\n\n- [ ] S1 krok\n", encoding="utf-8")
        return plan

    @staticmethod
    def later(path: Path) -> None:
        os.utime(path, ns=(time.time_ns() + 2_000_000_000,) * 2)

    def test_a_new_exclusion_marker_of_a_worktree_gives_new_fields(self) -> None:
        """The fields name the worktree of a plan; `.skillsync/no-dashboard` there is watched, so the cached fields are made again without its name."""
        self.plan_in_worktree()
        board = srv.Board(self.source, prototype_port=1)
        board.prototype_acceptance = lambda slug: None
        board._sig = board.signature()
        named = json.dumps(board.status().get("milestones"), ensure_ascii=False)
        self.assertIn('"worktree": "side"', named, "control: the plan of the worktree is named")
        self.assertFalse(board.check_once(), "control: nothing changed")
        marker = self.worktree / ".skillsync" / "no-dashboard"
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text("", encoding="utf-8")
        self.assertTrue(board.check_once(), "the marker of the worktree is watched")
        self.assertNotIn('"side"', json.dumps(board.status().get("milestones"), ensure_ascii=False))

    def test_a_change_of_any_plan_the_parser_reads_is_seen(self) -> None:
        """More than 200 plans in a worktree: a change of the oldest name (the parser reads up to 1000) changes the signature."""
        folder = self.worktree / "docs" / "plans"
        for number in range(250):
            (folder / f"2025-01-01-{number:03d}.md").write_text("# Plan: stary\n\nStatus: done\n", encoding="utf-8")
        board = srv.Board(self.source, prototype_port=1)
        board._sig = board.signature()
        oldest = folder / "2025-01-01-000.md"
        oldest.write_text("# Plan: stary\n\nStatus: done\nMilestone: M2/P4\n", encoding="utf-8")
        self.later(oldest)
        self.assertTrue(board.check_once())

    def test_the_tabs_of_one_source_share_one_stat_pass(self) -> None:
        side, main = srv.Board(self.worktree, prototype_port=1), srv.Board(self.source, prototype_port=1)
        calls = []
        real = srv.Board._milestone_files

        def counted(board):
            calls.append(board)
            return real(board)

        srv._MS_SIGS.clear()   # the boards were just made (each makes its first signature): start from no shared pass
        with mock.patch.object(srv.Board, "_milestone_files", counted):
            first, second = main.signature(), side.signature()
            self.assertEqual(calls, [main], "the second tab takes the pass of the first")
            main.signature()
            self.assertEqual(calls, [main, main], "a tab makes its own signature again")
        self.assertEqual([part for part in first if part[0] == "\x00milestones"], [part for part in second if part[0] == "\x00milestones"])

    def test_a_repository_that_cannot_be_read_does_not_stop_the_watcher(self) -> None:
        from skillsync_workflow import milestone_source as msrc

        board = srv.Board(self.source, prototype_port=1)
        board._ms_watch = None   # the list the board made when it was created
        real, calls = msrc.locate, []

        def damaged_later(directory):   # `detect_source` reads `.git` first; the list of worktrees is read after it (a race with a damaged `.git`)
            calls.append(directory)
            if len(calls) > 1:
                raise msrc.Undetectable("damaged")
            return real(directory)

        with mock.patch.object(msrc, "locate", damaged_later):
            source, checkouts = board._milestone_watch()
            self.assertEqual((source, checkouts), (self.source, [(self.source, "")]), "the source alone, no worktree")
            board.signature()   # does not raise


class WatcherAndCache(ServerCase):
    def test_the_watcher_covers_the_files_of_the_source_and_the_cache_of_the_tracker(self) -> None:
        watched = {str(path) for path in self.board.watched_paths()}
        for rel in ("docs/milestones", "docs/milestones/M2-katalog.md", "docs/releases.md", ".skillsync/milestone-tracker.json", ".github/.skillsync.yaml"):
            self.assertIn(str(self.root / rel), watched, rel)
        self.assertFalse(self.board.check_once(), "control: nothing changed")
        target = self.root / "docs" / "milestones" / "M3-raporty.md"
        target.write_text(target.read_text(encoding="utf-8").replace("Raporty", "Raporty nowe", 1), encoding="utf-8")
        os.utime(target, ns=(time.time_ns() + 2_000_000_000,) * 2)
        self.assertTrue(self.board.check_once())

    def test_the_fields_are_computed_once_per_change_and_a_change_computes_them_again(self) -> None:
        calls = []
        real = engine._milestone_fields

        def counted(root, plans):
            calls.append(root)
            return real(root, plans)

        with mock.patch.object(engine, "_milestone_fields", counted):
            first = self.board.status()
            first["milestones"][0]["title"] = "changed by a reader"   # an answer is a copy: the cache is not changed through it
            second = self.board.status()
            self.assertEqual(len(calls), 1)
            self.assertEqual(second["milestones"][0]["title"], "Fundament")
            self.board.version += 1   # the watcher saw a change
            self.board.status()
            self.assertEqual(len(calls), 2)

    def test_the_document_route_takes_the_fields_from_the_same_cache(self) -> None:
        calls = []
        real = engine._milestone_fields

        def counted(root, plans):
            calls.append(root)
            return real(root, plans)

        with mock.patch.object(engine, "_milestone_fields", counted):
            self.board.status()
            self.assertEqual(self.board.doc("docs/releases.md")["title"], "Plan wydań")
            self.assertIsNone(self.board.doc("docs/milestones/README.md"))
            self.assertEqual(len(calls), 1, "the documents of the milestones are checked against the cached fields")


class AnonymousHeader(ServerCase):
    def test_the_source_is_named_by_its_directory_and_the_milestone_keys_stay(self) -> None:
        data = engine.finalize_show(self.board.status())
        shown = srv.public_status(data, srv.proto_engine.Pseudonyms([]), [str(self.root)])
        self.assertEqual(shown["milestoneSource"]["path"], "proj")
        for key in ("milestones", "releases", "milestoneFindings"):
            self.assertIn(key, shown)
        self.assertNotIn(str(self.tmp), json.dumps(shown, ensure_ascii=False))


# ------------------------------------------------------------------------------------------------------------------------------ the view
VIEW_TAIL = r"""
(async () => {
  const out = { runs: {}, violations, used: [] };
  const used = new Set();
  const cat = input.catalogs[input.lang];
  const form = (v, n) => {
    if (typeof v === 'string' || !v) return v;
    if (input.lang === 'en') return n === 1 ? v.one : v.other;
    const d = n % 10, h = n % 100;
    return n === 1 ? v.one : d >= 2 && d <= 4 && !(h >= 12 && h <= 14) ? v.few : v.many;
  };
  const t = (key, params, n) => {
    used.add(key);
    const v = form(cat[key], n);
    const all = Object.assign(n === undefined ? {} : { n }, params || {});
    return (typeof v === 'string' ? v : key).replace(/\{(\w+)\}/g, (w, k) => (Object.prototype.hasOwnProperty.call(all, k) ? String(all[k]) : w));
  };
  const doc = makeDoc();
  const mk = (model) => {
    const root = doc.createElement('div'); doc.root = root;
    const calls = { tab: [], doc: [], opened: 0 };
    const view = R.createMilestoneView(root, { t, onOpenTab: (id) => calls.tab.push(id), onOpenDoc: (p) => calls.doc.push(p), onOpened: () => { calls.opened++; } });
    view.update(model);
    return { root, view, calls };
  };
  const btn = (root, key) => root.querySelectorAll('[data-ms-focus]').__asArray().find((b) => b.getAttribute('data-ms-focus') === key) || null;
  const rows = (root) => root.querySelectorAll('.ms-table tbody tr').__asArray().map((tr) => tr.querySelectorAll('td').__asArray().map(text));
  const tags = (root) => { const s = new Set(); walk(root, (n) => { if (n instanceof E) s.add(n.localName); }); return [...s].sort(); };
  const all = [];
  const keep = (root) => { all.push(text(root)); return text(root); };

  const m = mk(input.model);
  out.runs.overview = { text: keep(m.root), layers: m.root.querySelectorAll('.ms-layer h3').__asArray().map(text),
    cards: m.root.querySelectorAll('.ms-layer').__asArray().map((s) => s.querySelectorAll('.ms-card .ms-card-title').__asArray().map(text)),
    ready: m.root.querySelectorAll('.ms-summary .ms-panel')[0].querySelectorAll('li').__asArray().map(text),
    gates: m.root.querySelectorAll('.ms-summary .ms-panel')[1].querySelectorAll('li').__asArray().map(text),
    views: m.root.querySelectorAll('.ms-views .ms-view').__asArray().map((b) => ({ text: text(b), current: b.getAttribute('aria-current') })),
    bars: m.root.querySelectorAll('[role="progressbar"]').__asArray().slice(0, 2).map((b) => ({ label: b.getAttribute('aria-label'), now: b.getAttribute('aria-valuenow'),
      width: b.querySelector('.ms-fill').style.width })),
    source: text(m.root.querySelector('.ms-source')) };
  btn(m.root, 'view:releases').click();
  out.runs.releases = { text: keep(m.root), titles: m.root.querySelectorAll('.ms-release .ms-card-title').__asArray().map(text), rows: rows(m.root) };
  btn(m.root, 'view:findings').click();
  out.runs.findings = { text: keep(m.root), rows: rows(m.root) };
  btn(m.root, 'view:graph').click();
  btn(m.root, 'open:M2').click();
  out.runs.detail = { text: keep(m.root), focused: doc.focused ? doc.focused.getAttribute('id') : null, rows: rows(m.root),
    tabButtons: m.root.querySelectorAll('[data-ms-focus]').__asArray().map((b) => b.getAttribute('data-ms-focus')).filter((k) => k.startsWith('tab:')) };
  const tabButton = m.root.querySelectorAll('[data-ms-focus]').__asArray().find((b) => b.getAttribute('data-ms-focus').startsWith('tab:'));
  if (tabButton) tabButton.click();
  btn(m.root, 'doc:docs/milestones/M2-katalog.md').click();
  btn(m.root, 'part:journal').click();
  out.runs.journal = { text: keep(m.root), rows: rows(m.root) };
  btn(m.root, 'back').click();
  out.runs.back = { focused: doc.focused ? doc.focused.getAttribute('data-ms-focus') : null, overview: Boolean(m.root.querySelector('.ms-layers')) };
  out.runs.calls = m.calls;
  // the same model: nothing is drawn again (the focus stays on what had it)
  const before = m.root.querySelector('.ms-layers');
  m.view.update(input.model);
  out.runs.sameModelKeepsNodes = m.root.querySelector('.ms-layers') === before;
  // the columns of the graph: a named region the keyboard reaches; a new drawing and the way back keep its horizontal position
  const region = () => m.root.querySelector('.ms-layers');
  out.runs.region = { role: region().getAttribute('role'), label: region().getAttribute('aria-label'), tabindex: region().getAttribute('tabindex'),
    children: region().querySelectorAll('.ms-layer').__asArray().length };
  region().scrollLeft = 120;
  const old = region();
  m.view.update(Object.assign({}, input.model, { tabs: [] }));
  out.runs.region.redrawn = { fresh: region() !== old, left: region().scrollLeft };
  region().scrollLeft = 80;
  btn(m.root, 'open:M2').click();
  btn(m.root, 'back').click();
  out.runs.region.back = region().scrollLeft;
  // a link from a plan opens its milestone once
  const f = mk(Object.assign({}, input.model, { focus: { milestone: 'M3', package: 'P1' } }));
  out.runs.focus = { title: text(f.root.querySelector('#ms-detail-title')), opened: f.calls.opened };
  // without a tab of the main directory: no document button, the page says why
  const nd = mk(Object.assign({}, input.model, { docs: false }));
  btn(nd.root, 'open:M2').click();
  out.runs.noDocs = { buttons: nd.root.querySelectorAll('[data-ms-focus]').__asArray().filter((b) => b.getAttribute('data-ms-focus').startsWith('doc:')).length, text: keep(nd.root) };
  // more states of the main model, then the other models: each a list of clicks (`data-ms-focus` keys), the text and the tags after every one
  const states = Object.assign({ main: input.model }, input.extra);
  for (const [name, steps] of Object.entries(input.steps)) {
    const x = mk(states[name.split('/')[0]]);
    const run = out.runs[name] = { text: keep(x.root), tags: tags(x.root), after: [] };
    for (const key of steps) {
      const b = btn(x.root, key);
      if (!b) { run.after.push({ key, missing: true }); continue; }
      b.click();
      run.after.push({ key, text: keep(x.root), tags: tags(x.root), rows: rows(x.root) });
    }
  }
  out.used = [...used].sort();
  out.allText = all.join('\n');
  process.stdout.write(JSON.stringify(out));
})().catch((e) => { process.stdout.write(JSON.stringify({ fatal: String(e && e.stack || e) })); });
"""


def view_model() -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        root = project(Path(tmp))
        fields = milestone_cli.dashboard_fields(root, [])
    m2 = next(row for row in fields["milestones"] if row["id"] == "M2")
    for package in m2["packages"]:   # the plans of the worktrees (the example has none): a registered tab, a worktree without a tab, an excluded one, the source
        if package["id"] == "P3":
            package.update(ready=False, blockedBy=[{"code": "has-plan", "ref": "P3", "path": "docs/plans/e.md", "worktree": "katalog-widok"}])
        if package["id"] == "P4":
            package["blockedBy"] += [{"code": "has-plan", "ref": "P4", "path": "docs/plans/f.md", "worktree": "tagi-proba"},
                                     {"code": "has-plan", "ref": "P4", "path": None}, {"code": "has-plan", "ref": "P4", "path": "docs/plans/g.md"}]
    m2["tracker"] = {"key": "jira:DEMO-2", "state": "In Progress", "readAt": "2026-03-02T09:15:00+01:00", "drift": False}
    m4 = next(row for row in fields["milestones"] if row["id"] == "M4")
    m4["tracker"] = {"key": "jira:DEMO-4", "state": None, "readAt": None, "drift": None}
    m1 = next(row for row in fields["milestones"] if row["id"] == "M1")
    m1["tracker"] = {"key": "jira:DEMO-1", "state": "In Review", "readAt": "2026-03-02T09:15:00+01:00", "drift": True}
    m3 = next(row for row in fields["milestones"] if row["id"] == "M3")
    m3["tracker"] = {"key": "jira:DEMO-3", "state": "Open", "readAt": "2026-03-02T09:15:00+01:00", "drift": None}
    findings = [{"code": "source-branch", "severity": "warning", "path": ".github/.skillsync.yaml", "line": None, "message": "the source checkout is on `x`"},
                {"code": "file-skipped", "severity": "error", "path": "docs/plans/demo-export.md", "line": None, "message": "file skipped: a link", "worktree": "katalog-widok"},
                {"code": "file-skipped", "severity": "error", "path": None, "line": None, "message": milestone_cli.EXCLUDED_MESSAGE},
                # the same code and line in a milestone without a slice of 2.0.0: not the alert of that release (the issues of `releases[]` have no path)
                {"code": "released-incomplete", "severity": "error", "path": "docs/milestones/M4-pomoc.md", "line": 5, "message": "release 2.2.0 decoy"},
                {"code": "released-incomplete", "severity": "error", "path": "docs/milestones/M1-fundament.md", "line": 5, "message": "release 2.0.0 is released"}]
    fields["releases"][0]["issues"] = [{"code": "released-incomplete", "severity": "error", "line": 5}]
    m1["issues"] = [{"code": "released-incomplete", "severity": "error", "line": 5}]
    m3["blockedBy"].append({"code": "data-error", "ref": "released-incomplete", "path": "docs/milestones/M1-fundament.md"})
    return {"lang": "pl", "source": {"path": "/srv/demo/proj", "branch": "main"}, "milestones": fields["milestones"], "releases": fields["releases"],
            "findings": findings, "tabs": [{"id": TAB_MAIN, "name": "proj"}, {"id": TAB_WT, "name": "katalog-widok"}], "docs": True, "focus": None}


def extra_models(base: dict) -> dict:
    hostile = json.loads(json.dumps(base))
    evil = "<img src=x onerror=alert(1)>`code`<script>x</script>"
    row = hostile["milestones"][1]
    row["title"] = evil
    row["decisions"][0]["choice"] = evil
    row["opinions"][0]["text"] = evil
    row["packages"][0]["title"] = evil
    hostile["source"] = {"path": evil, "branch": evil}
    hostile["findings"] = [{"code": evil, "severity": "error", "path": evil, "line": 1, "message": evil}]
    truncated = {"lang": base["lang"], "source": {"path": "/srv/x", "branch": None}, "releases": [], "findings": [], "tabs": [], "docs": False, "focus": None,
                 "milestones": [{"id": "M8", "path": "docs/milestones/M8-x.md", "title": "Migracja", "status": "planned", "dependsOn": [], "ready": False, "blockedBy": [],
                                 "progress": {"packages": {"done": 0, "total": 3}, "requirements": {"covered": 0, "total": 0}}, "releases": [], "gates": [], "decisions": [],
                                 "opinions": [], "tracker": None, "issues": [], "packages": [
                                     {"id": "P22", "title": "a", "release": None, "received": None, "ready": False, "blockedByTruncated": True,
                                      "blockedBy": [{"code": "package-dependency", "ref": f"P{i}", "path": "docs/milestones/M8-x.md"} for i in range(1, 21)]},
                                     {"id": "P23", "title": "b", "release": None, "received": None, "ready": False, "blockedByTruncated": True,
                                      "blockedBy": [{"code": "package-dependency", "ref": "P22", "path": "docs/milestones/M8-x.md"}]},
                                     {"id": "P24", "title": "c", "release": None, "received": None, "ready": False, "blockedByTruncated": True, "blockedBy": []},
                                     {"id": "P25", "title": "d", "release": "3.0.0", "received": None, "ready": True, "blockedBy": []}]},
                                {"id": "M7", "path": "docs/milestones/M7-x.md", "title": "Szkic", "status": "draft", "dependsOn": ["M8"], "ready": False,
                                 "blockedBy": [{"code": "milestone-status", "ref": "draft", "path": "docs/milestones/M7-x.md"},
                                               {"code": "milestone-dependency", "ref": "M8", "path": "docs/milestones/M8-x.md"}],
                                 "progress": {"packages": {"done": 0, "total": 0}, "requirements": {"covered": 0, "total": 0}}, "packages": [], "releases": [],
                                 "gates": [], "decisions": [], "opinions": [], "tracker": None, "issues": []},
                                {"id": "M9", "path": "docs/milestones/M9-x.md", "title": None, "status": None, "dependsOn": ["M9"], "ready": False,
                                 "blockedBy": [{"code": "data-error", "ref": "cycle", "path": "docs/milestones/M9-x.md"}], "progress": {}, "packages": [], "releases": [],
                                 "gates": [], "decisions": [], "opinions": [], "tracker": None, "issues": []}]}
    empty = {"lang": base["lang"], "source": {"path": "/srv/x", "branch": None}, "milestones": [], "findings": [], "tabs": [], "docs": False, "focus": None,
             "releases": [{"version": "1.0.0", "status": "cancelled", "date": None, "milestones": [], "issues": []}]}
    blocked = {**truncated, "milestones": [row for row in truncated["milestones"] if row["id"] in ("M7", "M9")],
               "findings": [{"code": "file-skipped", "severity": "error", "path": "docs/milestones/M9-x.md", "line": None, "message": "file skipped: over 512 KiB"}]}
    return {"hostile": hostile, "truncated": truncated, "empty": empty, "blocked": blocked}


STEPS = {
    "main/m1": ["open:M1", "part:journal"],
    "main/m3": ["open:M3", "part:journal"],
    "hostile": ["view:releases", "view:findings", "view:graph", "open:M2", "part:journal"],
    "truncated": ["view:releases", "view:findings", "view:graph", "open:M8", "back", "open:M7", "part:journal"],
    "empty": ["view:releases"],
    "main/m4": ["open:M4", "part:journal"],
    "blocked": [],
}


SPEC_CODES = sorted(set(SPEC_ERRORS) | set(SPEC_WARNINGS))
STATUS_KEYS = {"draft": "draft", "planned": "planned", "in_progress": "inProgress", "done": "done", "abandoned": "abandoned"}


def code_key(code: str) -> str:
    """The catalog key of a finding code, written here independently of the renderer: `unknown-dependency` -> `ui.ms.code.unknownDependency`."""
    first, *rest = code.split("-")
    return "ui.ms.code." + first + "".join(word.capitalize() for word in rest)


WORDS_TAIL = r"""
(async () => {
  const used = new Set();
  const t = (key) => { used.add(key); return typeof input.catalog[key] === 'string' ? input.catalog[key] : key; };
  const doc = makeDoc();
  const root = doc.createElement('div'); doc.root = root;
  R.createMilestoneView(root, { t }).update(input.model);
  const graph = text(root);
  root.querySelectorAll('[data-ms-focus]').__asArray().find((b) => b.getAttribute('data-ms-focus') === 'view:findings').click();
  const rows = root.querySelectorAll('.ms-table tbody tr').__asArray().map((tr) => tr.querySelectorAll('td').__asArray().map(text));
  process.stdout.write(JSON.stringify({ graph, rows, findings: text(root), used: [...used].sort() }));
})().catch((e) => { process.stdout.write(JSON.stringify({ fatal: String(e && e.stack || e) })); });
"""


def words_run(lang: str) -> dict:
    """The graph with one milestone of every status, then the findings view with one finding of every code of the spec."""
    findings = [{"code": code, "severity": "error", "path": f"docs/milestones/{code}.md", "line": 1, "message": ""} for code in SPEC_CODES]
    findings.append({"code": "not-a-code", "severity": "warning", "path": None, "line": None, "message": ""})
    milestones = [{"id": f"M{number}", "path": f"docs/milestones/M{number}-x.md", "title": "x", "status": status, "dependsOn": [], "ready": False, "blockedBy": [],
                   "progress": {}, "packages": [], "releases": [], "gates": [], "decisions": [], "opinions": [], "tracker": None, "issues": []}
                  for number, status in enumerate(STATUS_KEYS, 1)]
    model = {"lang": lang, "source": {"path": "/srv/x", "branch": "main"}, "milestones": milestones, "releases": [], "findings": findings, "tabs": [], "docs": False,
             "focus": None}
    return run_node(HEAD + WORDS_TAIL, {"model": model, "catalog": ui_catalog(lang)})


@SKIP
class Words(unittest.TestCase):
    """The words of the files that are written with `-` or `_` reach their camelCase catalog keys: no raw key and no missing text on the page."""

    def test_every_finding_code_of_the_spec_shows_its_text_in_both_languages(self) -> None:
        renderer = (ROOT / "library/skills/dashboard/assets/dashboard-render.js").read_text(encoding="utf-8")
        known = re.findall(r'"([a-z-]+)"', re.search(r"const MS_KNOWN = \[(.*?)\];", renderer, re.S).group(1))
        self.assertEqual(sorted(known), SPEC_CODES, "control: the renderer knows exactly the codes of the spec (`SPEC_ERRORS`, `SPEC_WARNINGS`)")
        for lang in ("pl", "en"):
            run = words_run(lang)
            cells = {row[1]: row[4] for row in run["rows"] if len(row) == 5}
            catalog = ui_catalog(lang)
            for code in SPEC_CODES:
                with self.subTest(lang=lang, code=code):
                    self.assertEqual(cells[code], catalog[code_key(code)])
            self.assertEqual(cells["not-a-code"], "", "an unknown code: only the code, no description and no key")
            self.assertNotIn("ui.ms.code.", run["findings"])

    def test_every_status_shows_its_word_in_both_languages(self) -> None:
        for lang in ("pl", "en"):
            out = words_run(lang)
            for status, key in STATUS_KEYS.items():
                with self.subTest(lang=lang, status=status):
                    self.assertIn(f"ui.ms.status.{key}", out["used"])
                    self.assertIn(ui_catalog(lang)[f"ui.ms.status.{key}"], out["graph"])
            self.assertNotIn("ui.ms.status.", out["graph"])


def view_run(lang: str) -> dict:
    model = view_model()
    model["lang"] = lang
    return run_node(HEAD + VIEW_TAIL, {"lang": lang, "model": model, "extra": extra_models(model), "steps": STEPS,
                                       "catalogs": {"pl": ui_catalog("pl"), "en": ui_catalog("en")}})


@SKIP
class View(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pl = view_run("pl")
        cls.en = view_run("en")

    def test_no_html_sink_is_touched(self):
        self.assertEqual(self.pl["violations"], [])
        self.assertEqual(self.en["violations"], [])

    def test_the_graph_is_drawn_in_layers_with_the_dependencies_in_words(self):
        o = self.pl["runs"]["overview"]
        self.assertEqual(o["layers"], ["Warstwa 1 · bez zależności · M1, M4 mogą iść równolegle", "Warstwa 2 · po warstwie 1", "Warstwa 3 · po warstwie 2"])
        self.assertEqual(o["cards"], [["M1 · Fundament", "M4 · Help"], ["M2 · Katalog"], ["M3 · Raporty"]])
        self.assertIn("ZależyodM1(zakończony)BlokujeM3Wydania2.1.0,2.2.0", o["text"].replace(" ", ""))
        self.assertIn("M1: rozjazd", o["text"].replace("jira:DEMO-1", "M1"))
        self.assertIn("jira:DEMO-4: niezweryfikowane", o["text"])
        self.assertEqual(o["views"][0], {"text": "Graf milestone’ów 4", "current": "page"})
        self.assertEqual(o["bars"][0], {"label": "Paczki: 1 z 1", "now": "1", "width": "100%"})
        self.assertEqual(o["source"], "Źródło: /srv/demo/proj gałąź main")

    def test_the_columns_of_the_graph_are_a_named_region_for_the_keyboard_and_keep_their_position(self):
        region = self.pl["runs"]["region"]
        self.assertEqual((region["role"], region["label"], region["tabindex"], region["children"]), ("region", "Warstwy grafu milestone’ów", "0", 3))
        self.assertEqual(region["redrawn"], {"fresh": True, "left": 120})
        self.assertEqual(region["back"], 80)
        self.assertEqual(self.en["runs"]["region"]["label"], "Layers of the milestone graph")
        self.assertIn("kolumny to warstwy grafu.", self.pl["runs"]["overview"]["text"])
        self.assertIn("the columns are the layers of the graph.", self.en["runs"]["overview"]["text"])

    def test_ready_to_start_and_the_open_gates(self):
        o = self.pl["runs"]["overview"]
        self.assertEqual(o["ready"], ["milestone M4 · Help · wszystkie zależności zakończone", "paczka M4/P1 · Pages · nieprzypisane"])
        self.assertEqual(o["gates"], ["B1 M2: Wygląd eksportu · przed paczką P4", "B2 M2: Odbiór całości · przed zamknięciem"])

    def test_the_releases_in_the_order_of_the_file_and_the_unassigned_slices(self):
        r = self.pl["runs"]["releases"]
        self.assertEqual(r["titles"], ["Wydanie 2.0.0", "Wydanie 2.1.0", "Wydanie 2.2.0", "Nieprzypisane do wydania"])
        self.assertIn("Wydanie oznaczone jako wydane, a wycinek nie jest kompletny.", r["text"])
        self.assertIn("data wydania 2026-01-10", r["text"])
        self.assertIn("planowane na 2026-03-10", r["text"])
        self.assertIn("docs/milestones/M1-fundament.md:5", r["text"], "the alert of 2.0.0 is the finding of its milestone")
        self.assertIn("release 2.0.0 is released", r["text"])
        self.assertNotIn("decoy", r["text"], "a finding of a file outside the release is not its alert")

    def test_the_findings_with_the_worktree_column_and_the_effect_on_readiness(self):
        rows = self.pl["runs"]["findings"]["rows"]
        self.assertEqual(rows[1][:4], ["błąd", "file-skipped", "docs/plans/demo-export.md", "katalog-widok"])
        self.assertEqual(rows[2][2:4], ["bez ścieżki", "nie podano"])
        self.assertEqual(rows[3][3], "źródło")
        self.assertIn("Nie wszystkie plany dało się odczytać", self.pl["runs"]["findings"]["text"])
        self.assertEqual(rows[-1][0], "M3 · Raporty")
        self.assertIn("released-incomplete · z M1", rows[-1][3])

    def test_a_milestone_shows_its_packages_with_the_reasons_and_a_link_only_to_a_registered_tab(self):
        d = self.pl["runs"]["detail"]
        self.assertEqual(d["focused"], "ms-detail-title")
        rows = {row[0]: row for row in d["rows"] if row and row[0].startswith("P")}
        self.assertEqual(rows["P1"][3], "odebrana")
        self.assertIn("odbiór bbbbbbbb · 2026-02-01", rows["P1"][4])
        self.assertEqual(rows["P3"][3], "ma plan")
        self.assertIn("worktree katalog-widok: otwórz zakładkę", rows["P3"][4])
        self.assertIn("worktree tagi-proba (bez zakładki)", rows["P4"][4])
        self.assertIn("ma plan (bez nazwy worktree i ścieżki)", rows["P4"][4])
        self.assertIn("w checkoucie źródłowym", rows["P4"][4])
        self.assertIn("otwarta bramka B1: Wygląd eksportu", rows["P4"][4])
        self.assertEqual(rows["P5"][3], "porzucona")
        self.assertEqual(d["tabButtons"], [f"tab:{TAB_WT}:P3"])
        self.assertEqual(self.pl["runs"]["calls"]["tab"], [TAB_WT])
        self.assertEqual(self.pl["runs"]["calls"]["doc"], ["docs/milestones/M2-katalog.md"])
        self.assertIn("Bramka to pytanie zadane zawczasu. Nie jest zgodą", d["text"])

    def test_the_journal_newest_first_the_opinions_and_the_tracker(self):
        j = self.pl["runs"]["journal"]
        self.assertEqual(j["rows"][0][:2], ["D1", "2026-02-07 10:00 +01:00"])
        self.assertIn("„Katalog w dwóch wydaniach.”", j["text"])
        self.assertIn("KluczJira:DEMO-2".lower(), j["text"].replace(" ", "").lower())
        self.assertIn("zgodny", j["text"])
        self.assertIn("skillsync milestone tracker . M2 --run", j["text"])

    def test_back_keeps_the_keyboard_on_the_milestone_and_the_same_model_draws_nothing(self):
        self.assertEqual(self.pl["runs"]["back"], {"focused": "open:M2", "overview": True})
        self.assertTrue(self.pl["runs"]["sameModelKeepsNodes"])
        self.assertEqual(self.pl["runs"]["focus"], {"title": "M3 · Raporty", "opened": 1})

    def test_without_the_main_tab_there_is_no_document_button(self):
        self.assertEqual(self.pl["runs"]["noDocs"]["buttons"], 0)
        self.assertIn("Bez podglądu dokumentów: ten serwer nie ma zakładki katalogu głównego.", self.pl["runs"]["noDocs"]["text"])

    def test_the_states_without_milestones_truncated_reasons_and_an_unreadable_file(self):
        self.assertIn("Nie ma jeszcze milestone’ów", self.pl["runs"]["empty"]["text"])
        self.assertIn("Plan wydań ma 1 wydanie", self.pl["runs"]["empty"]["text"])
        self.assertIn("Żaden milestone nie ma wycinka w tym wydaniu.", self.pl["runs"]["empty"]["after"][0]["text"])
        truncated = self.pl["runs"]["truncated"]
        self.assertEqual([step.get("missing") for step in truncated["after"]], [None] * len(STEPS["truncated"]))
        self.assertIn("niegotowy: milestone: szkic; czeka na M8", truncated["text"])
        self.assertIn("paczka M8/P25 · d · wydanie 3.0.0", truncated["text"])
        rows = {row[0]: row[4] for row in truncated["after"][3]["rows"]}
        self.assertTrue(rows["P22"].endswith("Lista przycięta."))
        self.assertIn("Lista częściowa", rows["P23"])
        self.assertIn("skillsync milestone show . M8", rows["P24"])
        self.assertIn("Bez warstwy", truncated["text"])
        self.assertIn("M9 · (plik pominięty)", truncated["text"])
        self.assertIn("gałąź: brak", truncated["text"])
        self.assertIn("Brak uwag.", truncated["after"][1]["text"])
        self.assertIn("Milestone nie ma paczek.", truncated["after"][5]["text"])
        self.assertIn("Milestone nie ma linii „Zgłoszenie:”", truncated["after"][6]["text"])

    def test_a_gate_with_a_result_a_drifting_ticket_and_one_without_done_states(self):
        m1 = self.pl["runs"]["main/m1"]["after"]
        self.assertIn("rozstrzygnięta D2", m1[0]["text"])
        self.assertIn("milestone: zakończony", m1[0]["text"])
        self.assertIn("rozjazd", m1[1]["text"])
        self.assertIn("bez oceny (manifest nie ma done_states)", self.pl["runs"]["main/m3"]["after"][1]["text"])
        self.assertIn("StanzodczytuniezweryfikowaneOdczytanonigdyOcenaniezweryfikowane", self.pl["runs"]["main/m4"]["after"][1]["text"].replace(" ", ""))
        self.assertIn("Nic nie jest teraz gotowe do startu.", self.pl["runs"]["blocked"]["text"])
        self.assertIn("Błąd file-skipped: pominięty 1 plik", self.pl["runs"]["blocked"]["text"])
        self.assertIn("docs/milestones/M9-x.md: file skipped: over 512 KiB", self.pl["runs"]["blocked"]["text"])

    def test_data_of_the_files_is_only_text(self):
        hostile = self.pl["runs"]["hostile"]
        self.assertEqual([step.get("missing") for step in hostile["after"]], [None] * len(STEPS["hostile"]))
        for step in [hostile] + hostile["after"]:
            self.assertFalse({"img", "script"} & set(step["tags"]), step.get("key"))
            self.assertIn("<img src=x onerror=alert(1)>", step["text"], step.get("key"))
        self.assertIn("Reszta strony działa.", hostile["after"][1]["text"])

    def test_english_has_no_polish_character_and_reaches_every_key(self):
        keys = {key for key in ui_catalog("en") if key.startswith("ui.ms.")}
        self.assertEqual(keys, {key for key in ui_catalog("pl") if key.startswith("ui.ms.")})
        for key in keys:
            value = ui_catalog("en")[key]
            for text in (value.values() if isinstance(value, dict) else [value]):
                self.assertIsNone(POLISH.search(text), key)
            pl = ui_catalog("pl")[key]
            params = lambda v: sorted(set(re.findall(r"\{\w+\}", " ".join(v.values()) if isinstance(v, dict) else v)))
            self.assertEqual(params(pl), params(value), key)
        dynamic = {key for key in self.en["used"] if key.endswith(".")}
        reached = set(self.en["used"]) - dynamic
        codes = {code_key(code) for code in re.findall(r'"([a-z-]+)"', re.search(r"const MS_KNOWN = \[(.*?)\];", (ROOT / "library/skills/dashboard/assets/dashboard-render.js").read_text(encoding="utf-8"), re.S).group(1))}
        # the code descriptions are reached through one dynamic key each: every code of the list has one, and the list is the closed list of the spec
        self.assertEqual(sorted(codes - keys), [])
        missing = sorted(keys - reached - CREATE_KEYS - codes - {k for k in keys if k.startswith(("ui.ms.status.", "ui.ms.slice.", "ui.ms.relStatus."))})
        self.assertEqual(missing, [], "keys of the view that no run draws (add a state to the model of the test)")
        self.assertIn("Milestone graph", self.en["allText"])
        self.assertIsNone(POLISH.search(self.en["runs"]["overview"]["source"]))


class Columns(unittest.TestCase):
    """The style of the graph as in the accepted mockup `docs/prototypes/milestone-page` (static: no browser here)."""

    def rules(self) -> str:
        return (ROOT / "library/skills/dashboard/assets/app.css").read_text(encoding="utf-8")

    def rule(self, selector: str, text: str) -> str:
        found = re.search(r"^\s*" + re.escape(selector) + r" \{([^}]*)\}", text, re.M)
        self.assertIsNotNone(found, selector)
        return found.group(1)

    def test_the_layers_are_columns_and_only_their_region_scrolls_sideways(self):
        layers = self.rule(".ms-layers", self.rules())
        for part in ("display: grid", "grid-auto-flow: column", "grid-auto-columns: minmax(15rem, calc((100% - 1.75rem) / 3))", "overflow-x: auto", "min-width: 0"):
            self.assertIn(part, layers)
        self.assertIn("flex-direction: column", self.rule(".ms-layer", self.rules()))
        self.assertIn("grid-template-columns: minmax(0, 1fr)", self.rule(".ms-cards", self.rules()))
        self.assertIn(".ms-layers:focus-visible", self.rules())

    def test_a_narrow_view_stacks_the_layers(self):
        block = re.search(r"@container ms \(max-width: 900px\) \{(.*?)\n\}", self.rules(), re.S)
        self.assertIsNotNone(block)
        for part in ("grid-auto-flow: row", "grid-template-columns: minmax(0, 1fr)", "overflow-x: visible"):
            self.assertIn(part, self.rule(".ms-layers", block.group(1)))


DOCS_TAIL = r"""
(async () => {
  const out = { runs: {}, violations };
  for (const [name, json] of Object.entries(input.states)) {
    const m = mount(json, { now: input.now, preview: true });
    const nav = m.root.querySelector('#docList');
    out.runs[name] = { groups: nav.querySelectorAll('details').__asArray().map((d) => ({ key: d.getAttribute('data-doc-group'),
      hints: d.querySelectorAll('.doc-hint').__asArray().map(text), summary: text(d.querySelector('summary')) })), hints: m.root.querySelectorAll('.doc-hint').__asArray().length };
    m.board.destroy();
  }
  process.stdout.write(JSON.stringify(out));
})().catch((e) => { process.stdout.write(JSON.stringify({ fatal: String(e && e.stack || e) })); });
"""


@SKIP
class DocumentList(unittest.TestCase):
    def test_the_sentence_about_other_files_in_docs_stands_under_the_milestone_documents_only(self):
        sentences = {"pl": "Inne pliki wprost w docs/ nie są dostępne.", "en": "Other files directly in docs/ are not available."}
        base = fixture_files()["plan-in-progress"]
        item = {"path": "docs/releases.md", "title": "Releases", "status": None, "mtime": "2026-01-11T10:00:00+00:00"}
        states = {"without": json.loads(json.dumps(base))}
        for lang in sentences:
            data = json.loads(json.dumps(base))
            data.update(lang=lang, texts=ui_catalog(lang))
            data["docs"] = data["docs"] + [{"key": "milestones", "label": "Milestones", "items": [item]}]
            states[lang] = data
        runs = run_node(HEAD + DOCS_TAIL, {"states": states, "now": ms(base["generatedAt"])})["runs"]
        self.assertEqual(runs["without"]["hints"], 0)
        for lang, sentence in sentences.items():
            with self.subTest(lang=lang):
                self.assertEqual(runs[lang]["hints"], 1)
                self.assertEqual({g["key"]: g["hints"] for g in runs[lang]["groups"] if g["hints"]}, {"milestones": [sentence]})
                self.assertEqual(runs[lang]["groups"][-1]["summary"], "Milestones (1)", "the sentence is not counted as a document")
                self.assertEqual(sentence, ui_catalog(lang)["ui.ms.docsOther"], "the key `ui.ms.docsOther` of `CREATE_KEYS`")


PLAN_TAIL = r"""
(async () => {
  const out = { runs: {}, violations, used: [] };
  for (const [name, json] of Object.entries(input.states)) {
    const used = new Set();
    if (json.texts) json.texts = new Proxy(json.texts, { get(target, key) { if (typeof key === 'string') used.add(key); return target[key]; } });
    const opened = [];
    const m = mount(json, { now: input.now, actions: name.endsWith('/link') ? { openMilestone: (ref) => opened.push(ref) } : {} });
    const warn = m.root.querySelector('#msWarn');
    const link = m.root.querySelector('#meta .ms-plan-link');
    const chip = m.root.querySelector('#meta .ms-plan-chip');
    out.runs[name] = { hidden: warn.hidden, alerts: warn.querySelectorAll('.ms-alert').__asArray().map((a) => ({ cls: a.getAttribute('class'),
        title: text(a.querySelector('.ms-alert-title')), text: text(a) })),
      link: link ? { text: text(link), ref: link.getAttribute('data-ms-ref'), tag: link.localName } : null,
      chip: chip ? { text: text(chip), tag: chip.localName, buttons: chip.querySelectorAll('button').length } : null,
      meta: text(m.root.querySelector('#meta')) };
    if (link) link.click();
    out.runs[name].opened = opened;
    out.runs[name].used = [...used].sort();
    m.board.destroy();
  }
  process.stdout.write(JSON.stringify(out));
})().catch((e) => { process.stdout.write(JSON.stringify({ fatal: String(e && e.stack || e) })); });
"""

UNVERIFIED = {"code": "milestone-unverified", "severity": "warning", "path": "docs/plans/2026-01-10-demo-feature.md", "line": 4,
              "message": "the plan names `M2/P3`, the source checkout cannot be detected"}
UNKNOWN = {"code": "unknown-plan-link", "severity": "error", "path": "docs/plans/2026-01-10-demo-feature.md", "line": 4, "message": "no package `M2/P3`"}


def plan_states(lang: str) -> dict:
    """The page of a tab (`create`) with a plan that names a package: without the milestone view (unverified findings, a chip only), with it (a link)."""
    base = fixture_files()["plan-in-progress"]
    states = {}

    def state(name, **extra):
        data = json.loads(json.dumps(base))
        data.update(lang=lang)
        if lang != "pl":
            data["texts"] = ui_catalog(lang)
        data["plans"][0]["milestone"] = "M2/P3"
        data.update(extra)
        states[name] = data

    state("unverified", milestoneFindings=[UNVERIFIED, UNKNOWN])
    state("unverified/link", milestoneFindings=[UNVERIFIED])   # an action to open the view, but no `milestones`: still a chip
    state("view/link", milestones=[], releases=[], milestoneFindings=[UNVERIFIED])   # the view is on: the link, and the findings are in the view
    state("view", milestones=[], releases=[])   # no action to open the view (an older host): a chip
    return states


@SKIP
class PageOfATab(unittest.TestCase):
    """`plans[].milestone` and `milestoneFindings` on the page of a tab (the main renderer `create`), PL and EN."""

    TEXTS = {"pl": {"unverified": "Plan wskazuje paczkę, a gotowości nie sprawdzono.", "finding": "Uwaga o milestone’ach", "chip": "Milestone: M2/P3",
                    "link": "paczka M2/P3: pokaż w „Milestone’ach”"},
             "en": {}}

    @classmethod
    def setUpClass(cls):
        cls.runs = {lang: run_node(HEAD + PLAN_TAIL, {"states": plan_states(lang), "now": ms(fixture_files()["plan-in-progress"]["generatedAt"])})
                    for lang in ("pl", "en")}
        en = ui_catalog("en")
        cls.TEXTS["en"] = {"unverified": en["ui.ms.unverifiedTitle"], "finding": en["ui.ms.findingTitle"], "chip": en["ui.ms.planChip"].replace("{ref}", "M2/P3"),
                           "link": en["ui.ms.planLink"].replace("{ref}", "M2/P3")}

    def test_the_findings_without_the_view_are_said_with_their_place(self):
        for lang, out in self.runs.items():
            with self.subTest(lang=lang):
                self.assertEqual(out["violations"], [])
                run = out["runs"]["unverified"]
                self.assertFalse(run["hidden"])
                self.assertEqual([alert["title"] for alert in run["alerts"]], [self.TEXTS[lang]["unverified"], self.TEXTS[lang]["finding"]])
                self.assertEqual([alert["cls"] for alert in run["alerts"]], ["ms-alert ms-alert-warn", "ms-alert ms-alert-bad"])
                for alert, finding in zip(run["alerts"], (UNVERIFIED, UNKNOWN)):
                    self.assertIn(f"{finding['code']} · docs/plans/2026-01-10-demo-feature.md:4", alert["text"])
                    self.assertIn(finding["message"], alert["text"])
                if lang == "en":
                    self.assertIsNone(POLISH.search(" ".join(alert["title"] for alert in run["alerts"])))

    def test_without_the_view_the_package_is_a_chip_without_a_link(self):
        for lang, out in self.runs.items():
            for name in ("unverified", "unverified/link", "view"):
                with self.subTest(lang=lang, state=name):
                    run = out["runs"][name]
                    self.assertEqual(run["chip"], {"text": self.TEXTS[lang]["chip"], "tag": "span", "buttons": 0})
                    self.assertIsNone(run["link"])
                    self.assertEqual(run["opened"], [])

    def test_with_the_view_the_package_is_a_link_into_it_and_the_findings_stay_there(self):
        for lang, out in self.runs.items():
            with self.subTest(lang=lang):
                run = out["runs"]["view/link"]
                self.assertEqual(run["link"], {"text": self.TEXTS[lang]["link"], "ref": "M2/P3", "tag": "button"})
                self.assertIsNone(run["chip"])
                self.assertEqual(run["opened"], ["M2/P3"])
                self.assertTrue(run["hidden"], "with `milestones` the findings are in the view, not over the page")
                self.assertEqual(run["alerts"], [])

    def test_the_keys_of_the_page_of_a_tab_are_drawn(self):
        """`CREATE_KEYS` are the keys of `ui.ms.*` that the page of a tab draws (not the view): every one is drawn here or by `DocumentList`."""
        used = set().union(*(run["used"] for run in self.runs["en"]["runs"].values()))
        self.assertEqual(sorted(CREATE_KEYS - used), ["ui.ms.docsOther"], "the sentence under the group is drawn by `DocumentList`")
        self.assertEqual(sorted(key for key in used if key.startswith("ui.ms.")), sorted(CREATE_KEYS - {"ui.ms.docsOther"}))


# ------------------------------------------------------------------------------------------------------------------------------ the tab bar
BAR_TAIL = r"""
(async () => {
  const out = { runs: {}, violations };
  const cat = input.catalogs[input.lang];
  const t = (key) => (typeof cat[key] === 'string' ? cat[key] : key);
  const doc = makeDoc();
  const root = doc.createElement('div'); doc.root = root;
  const panel = doc.createElement('div'), project = doc.createElement('div'), archive = doc.createElement('div');
  const picked = [];
  const bar = R.createTabBar(root, { t, panelId: 'app', panel, archivePanelId: 'whistory', archivePanel: archive, projectPanelId: 'wmilestones', projectPanel: project,
    onSelect: (id) => picked.push(id) });
  const tabs = () => root.querySelectorAll('[role="tab"]').__asArray().map((b) => ({ id: b.getAttribute('data-wt-tab'), text: text(b), selected: b.getAttribute('aria-selected'),
    tabindex: b.getAttribute('tabindex'), controls: b.getAttribute('aria-controls') }));
  const base = { tabs: [{ id: 'main', name: 'proj', sub: 'main', active: true }], project: { active: false }, archive: null, hidden: null, lang: input.lang, alerts: [] };
  bar.update(base);
  out.runs.lone = { tabs: tabs(), sep: root.querySelectorAll('.wt-sep').length, panel: panel.getAttribute('aria-labelledby'), project: project.getAttribute('aria-labelledby') };
  bar.update(Object.assign({}, base, { tabs: [{ id: 'main', name: 'proj', sub: 'main', active: true }, { id: '3fa9c1d20b7e', name: 'wt', sub: 'feature/x', active: false }],
    project: { active: true }, archive: { count: 2, active: false } }));
  out.runs.multi = { tabs: tabs(), sep: root.querySelectorAll('.wt-sep').length, panel: panel.getAttribute('aria-labelledby'), project: project.getAttribute('aria-labelledby'),
    archive: archive.getAttribute('aria-labelledby') };
  const active = root.querySelector('#wt-tab-milestones');
  active.dispatchEvent(new Ev('keydown', { key: 'ArrowRight', target: active }));
  active.dispatchEvent(new Ev('keydown', { key: 'ArrowLeft', target: active }));
  active.click();
  out.runs.picked = picked;
  bar.update(Object.assign({}, base, { project: null }));
  out.runs.without = { tabs: tabs(), sep: root.querySelectorAll('.wt-sep').length };
  process.stdout.write(JSON.stringify(out));
})().catch((e) => { process.stdout.write(JSON.stringify({ fatal: String(e && e.stack || e) })); });
"""


@SKIP
class ProjectItem(unittest.TestCase):
    def run_bar(self, lang):
        return run_node(HEAD + BAR_TAIL, {"lang": lang, "catalogs": {"pl": ui_catalog("pl"), "en": ui_catalog("en")}})

    def test_the_project_item_stands_between_the_tabs_and_the_history_and_labels_its_own_panel(self):
        out = self.run_bar("pl")
        self.assertEqual(out["violations"], [])
        runs = out["runs"]
        self.assertEqual([tab["id"] for tab in runs["lone"]["tabs"]], ["main", "milestones"])
        self.assertEqual(runs["lone"]["tabs"][1], {"id": "milestones", "text": "Milestone’y", "selected": "false", "tabindex": "-1", "controls": "wmilestones"})
        self.assertEqual(runs["lone"]["sep"], 1)
        self.assertEqual((runs["lone"]["panel"], runs["lone"]["project"]), ("wt-tab-main", None))
        self.assertEqual([tab["id"] for tab in runs["multi"]["tabs"]], ["main", "3fa9c1d20b7e", "milestones", "history"])
        self.assertEqual([tab["selected"] for tab in runs["multi"]["tabs"]], ["false", "false", "true", "false"], "only the project item is selected")
        self.assertEqual((runs["multi"]["panel"], runs["multi"]["project"], runs["multi"]["archive"]), (None, "wt-tab-milestones", None))
        self.assertEqual(runs["multi"]["sep"], 1)
        self.assertEqual(runs["picked"], ["history", "3fa9c1d20b7e", "milestones"])
        self.assertEqual([tab["id"] for tab in runs["without"]["tabs"]], ["main"])
        self.assertEqual(runs["without"]["sep"], 0)

    def test_english_label(self):
        runs = self.run_bar("en")["runs"]
        self.assertEqual(runs["lone"]["tabs"][1]["text"], "Milestones")


if __name__ == "__main__":
    unittest.main()
