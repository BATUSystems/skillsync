"""CORE-2100-MILESTONE F5a (K23, spec "Zakładki worktree dołączane jawnie"): consent safety and isolation of the tabs of the status page when a
worktree is attached explicitly, driven end to end through the real HTTP server and, in the last section, through the real CLI and a server
process. The proof of "nothing was recorded" is the content of the `approvals.jsonl` of every directory, not only the answer.

Repositories are plain files in a temporary tree (no test runs `git`); servers listen on the ports of the test slice
(`SKILLSYNC_TEST_DASHBOARD_PORTS`); the data home is private (`guard_real_state`, `home_env`). The commands and the marker of the command module
are covered by `test_skillsync_dashboard_attach_marker`; only what crosses the server is here."""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from skillsync_workflow import dashboard_http as srv  # noqa: E402
from skillsync_workflow import dashboard_worktrees as dw  # noqa: E402
from skillsync_workflow import prototype_server as proto_server  # noqa: E402
from tests import test_skillsync_dashboard_attach as att  # noqa: E402
from tests import test_skillsync_dashboard_observer as obs  # noqa: E402
from tests import test_skillsync_dashboard_worktrees as wtt  # noqa: E402
from tests.serve_start import stop_serve  # noqa: E402
from tests.test_skillsync_dashboard_server import APPROVER_LOGIN, SESSION_PW, SessionLogin, session_request  # noqa: E402
from tmp_paths import child, descend  # noqa: E402

MARKER = ".skillsync/dashboard-attach"
CONSENT_ROUTES = ("/api/approve", "/api/plan-status", "/api/feedback-approve")


def title_of(name: str) -> str:
    """A text that exists only in the files of the worktree `name`: finding it in an answer means the answer read that worktree."""
    return "Sentinel-" + name.upper() + "-Title"


def add_documents(wt: Path, name: str) -> None:
    """A finished plan (for History) and an open one, both with the title of the worktree."""
    wtt.write(descend(wt, f"docs/plans/2026-01-02-{name}-done.md"), f"# Plan: {title_of(name)}\n\nStatus: done\n")
    wtt.write(descend(wt, f"docs/plans/2026-01-03-{name}-open.md"), f"# Plan: {title_of(name)} open\n\nStatus: in_progress\n")


def give_offer(wt: Path, template: Path) -> None:
    """The run and the documents of the demo project, waiting for `CP`: the directory offers a consent once it is a tab."""
    for rel in (".skillsync", "docs"):
        shutil.copytree(template / rel, wt / rel, dirs_exist_ok=True)
    obs.wait_for_cp(wt)


def cp_body(status: dict) -> dict:
    """The body of the `CP` consent the page would send for this answer of `/api/status`."""
    offer = next(item for item in status["approvals"]["actions"] if item["kind"] == "cp" and item["state"] == "waiting")
    delivery = status["delivery"]
    return {"kind": "cp", "path": obs.RUN_ID, "sha": offer["sha"], "plan": obs.PLAN,
            **{key: delivery.get(key) for key in ("branch", "target", "mode", "base")}}


class Served(obs.Stack):
    """A project server as `serve` builds it (`_prepare_registry`: discover, the start directory pinned), its HTTP socket with a signed-in
    approver, and its observer driven by `refresh`."""

    def setUp(self) -> None:
        super().setUp()
        self.template = obs.make_project(self.tmp / "template")
        self.made: list = []

    # --- layout
    def offering(self, name, *, attached=False) -> Path:
        """A worktree with a trace of work, documents of its own and a pending `CP`; attached through the command only when asked."""
        wt = self.live_worktree(name, trace=False)
        give_offer(wt, self.template)
        add_documents(wt, name)
        self.made.append(wt)
        if attached:
            self.command("attach", wt)
        return wt

    def command(self, action, path) -> None:
        done = self.cli_function(action, path)
        self.assertEqual(done, 0, f"{action} {path}")

    @staticmethod
    def cli_function(action, path) -> int:
        import contextlib
        import io
        from skillsync_workflow import dashboard_attach as command
        function = command.attach_command if action == "attach" else command.detach_command
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return function(SimpleNamespace(path=str(path), json=True, dashboard_action=action))

    def manifest(self, worktrees: str = "", root=None) -> None:
        text = "skills: [dashboard]\n" + (f"dashboard:\n  worktrees:\n    {worktrees}\n" if worktrees else "")
        wtt.write((root or self.main) / ".github" / ".skillsync.yaml", text)

    # --- the server
    def boot(self, start=None, *, serve=True):
        root = Path(start) if start else self.main
        self.project = dw.project_identity(str(root))
        self.board = self.new_board(root)
        self.registry, _state_root = srv._prepare_registry(self.board, SimpleNamespace(kind="project", project=self.project), None)
        self.observer = srv.Observer(self.registry, self.board.stop, project=self.project, root=self.board.root, manifest=None,
                                     clock=lambda: self.clock[0])
        self.addCleanup(self.registry.stop_all)
        self.addCleanup(self.drop_pins, self.registry.server_id)
        if serve:
            self.serve()
        self.refresh()
        return self.registry

    def refresh(self, times=1) -> None:
        for _ in range(times):
            self.observer.refresh()

    def expect(self, *paths) -> list:
        return sorted(["main", *(self.tab_of(path) for path in paths)])

    def tabs(self) -> list:
        return sorted(self.tab_ids_listed())

    # --- requests
    def raw(self, path, *, signed=False):
        headers = {"Cookie": self.session.pair} if signed else {}
        return self.http("GET", path, headers=headers)

    def read(self, path, *, signed=False) -> dict:
        code, raw = self.raw(path, signed=signed)
        self.assertEqual(code, 200, (path, raw[:300]))
        return json.loads(raw.decode("utf-8"))

    def offer(self, wt) -> dict:
        return cp_body(self.read(f"/api/status?tab={self.tab_of(wt)}"))

    def consent(self, wt_or_tab, body, route="/api/approve"):
        tab = wt_or_tab if isinstance(wt_or_tab, str) else self.tab_of(wt_or_tab)
        return self.post_json(tab, body, route=route)

    def rows(self) -> dict:
        """The lines of `approvals.jsonl` of every directory that has the demo run, the main checkout included."""
        return {path.name: len(obs._approvals_rows(path)) for path in [self.main, *self.made] if path.exists()}

    def nothing_recorded(self) -> None:
        self.assertEqual({name: count for name, count in self.rows().items() if count}, {}, "no consent was recorded anywhere")

    def assert_refused_everywhere(self, tab, body, status, code) -> None:
        """Every consent route that names `tab` answers `status`/`code` and records nothing."""
        before = self.rows()
        for route in CONSENT_ROUTES:
            answered, data = self.consent(tab, body, route=route)
            self.assertEqual((answered, data.get("code")), (status, code), (route, data))
        self.assertEqual(self.rows(), before, "a refusal records nothing")


# ================================================================================================ (1) a consent stays in its own tab

class ConsentStaysInItsTab(Served):
    """Spec: "Zgody, trasy z ?tab=, ochrona zapisu ... bez zmian i dotyczą widocznych zakładek"."""

    def test_the_offer_of_one_attached_tab_is_refused_in_the_other_tab_and_in_main(self) -> None:
        one, two = self.offering("one", attached=True), self.offering("two", attached=True)
        self.boot()
        self.assertEqual(self.tabs(), self.expect(one, two))
        body = self.offer(one)
        self.assertNotEqual(body["sha"], self.offer(two)["sha"], "control: the two tabs offer different heads")
        for foreign in (self.tab_of(two), "main"):
            code, data = self.consent(foreign, body)
            self.assertEqual(code, 409, (foreign, data))
        self.nothing_recorded()
        code, data = self.consent(one, body)
        self.assertEqual(code, 200, data)
        self.assertEqual(self.rows(), {"main": 0, "one": 1, "two": 0})

    def test_with_the_same_head_the_consent_goes_to_the_named_tab_only_never_to_the_unattached_twin(self) -> None:
        shown, hidden = self.offering("shown", attached=True), self.offering("hidden")
        wtt.write(self.common / "refs" / "heads" / "hidden", obs.sha_of("shown") + "\n")
        self.boot()
        self.assertEqual(self.tabs(), self.expect(shown))
        body = self.offer(shown)
        self.assert_refused_everywhere(self.tab_of(hidden), body, 404, "unknownTab")
        self.nothing_recorded()
        self.assertEqual(self.consent(shown, body)[0], 200)
        self.assertEqual(self.rows(), {"main": 0, "shown": 1, "hidden": 0})

    def test_control_the_other_consent_routes_of_a_visible_tab_are_judged_not_unknown(self) -> None:
        wt = self.offering("side", attached=True)
        self.boot()
        body = self.offer(wt)
        for route in CONSENT_ROUTES[1:]:
            code, data = self.consent(wt, body, route=route)
            self.assertNotIn(code, (200, 404, 410), (route, data))

    def test_a_consent_naming_a_never_attached_worktree_never_falls_back_to_the_main_tab(self) -> None:
        """Only the main tab is registered: a body that names a hidden worktree must not be taken for the default tab."""
        wt = self.offering("hidden")
        give_offer(self.main, self.template)
        self.boot()
        self.assertEqual(self.tabs(), ["main"])
        body = cp_body(self.read("/api/status"))
        self.assert_refused_everywhere(self.tab_of(wt), body, 404, "unknownTab")
        self.nothing_recorded()
        self.assertEqual(self.consent("main", body)[0], 200, "control: the same body is a consent of the main tab")
        self.assertEqual(self.rows(), {"main": 1, "hidden": 0})


# ================================================================================================ (2) a client that holds the old tab

class OldTab(Served):
    def setUp(self) -> None:
        super().setUp()
        self.wt = self.offering("side", attached=True)
        self.other = self.offering("other", attached=True)
        self.boot()
        self.tab = self.tab_of(self.wt)
        self.body = self.offer(self.wt)

    def assert_gone(self) -> None:
        self.assertEqual(self.tabs(), self.expect(self.other))
        self.assert_refused_everywhere(self.tab, self.body, 410, "tabGone")
        self.nothing_recorded()
        self.assertEqual(self.sse(self.tab).status, 404, "no stream for a tab that is gone")
        for path in (f"/api/status?tab={self.tab}", f"/api/doc?tab={self.tab}&path={obs.PLAN}", f"/api/tests?tab={self.tab}&run=x"):
            for signed in (False, True):
                code, raw = self.raw(path, signed=signed)
                self.assertEqual((code, json.loads(raw)["code"]), (404, "unknownTab"), (path, signed))
        self.assertEqual(self.consent(self.other, self.offer(self.other))[0], 200, "the neighbour still takes its consent")

    def test_detach_keeps_the_tab_for_one_refresh_then_every_consent_route_answers_410(self) -> None:
        stream = self.sse(self.tab)
        self.assertEqual(stream.status, 200)
        self.command("detach", self.wt)
        self.refresh()
        self.assertEqual(self.tabs(), self.expect(self.wt, self.other), "no flicker: one refresh does not remove a tab")
        self.refresh()
        self.assertTrue(stream.ended(), "the stream of the removed tab ends")
        self.assert_gone()

    def test_a_second_attach_brings_the_tab_back_and_it_takes_the_consent_again(self) -> None:
        self.command("detach", self.wt)
        self.refresh(2)
        self.assertEqual(self.consent(self.wt, self.body)[0], 410)
        self.command("attach", self.wt)
        self.refresh()
        self.assertEqual(self.tabs(), self.expect(self.wt, self.other))
        code, data = self.consent(self.wt, self.offer(self.wt))
        self.assertEqual(code, 200, data)
        self.assertEqual(self.rows(), {"main": 0, "side": 1, "other": 0})

    def test_after_a_restart_the_detached_tab_is_unknown_and_records_nothing(self) -> None:
        self.command("detach", self.wt)
        self.registry.stop_all()
        shutil.rmtree(self.tmp / "session")   # the accounts of the second server are made anew
        self.boot()
        self.assert_refused_everywhere(self.tab, self.body, 404, "unknownTab")
        self.nothing_recorded()

    def test_a_marker_swapped_for_a_link_to_a_regular_file_removes_the_tab(self) -> None:
        target = wtt.write(self.tmp / "borrowed-marker", "")
        (self.wt / MARKER).unlink()
        self.symlink(target, self.wt / MARKER)
        self.refresh(2)
        self.assert_gone()

    def test_a_skillsync_directory_swapped_for_a_link_removes_the_tab(self) -> None:
        moved = self.tmp / "moved-skillsync"
        os.rename(self.wt / ".skillsync", moved)
        self.symlink(moved, self.wt / ".skillsync")
        self.assertTrue((self.wt / MARKER).is_file(), "control: the marker is reachable through the link")
        self.refresh(2)
        self.assert_gone()

    def test_an_attached_tab_that_goes_inactive_takes_no_consent(self) -> None:
        old = time.time() - 30 * 86400
        for sub in (".skillsync", "docs"):
            for path in (self.wt / sub).rglob("*"):
                if path.is_file():
                    os.utime(path, (old, old))
        self.refresh(2)
        self.assertEqual({item["name"]: item["reason"] for item in self.read("/api/tabs")["hidden"]}, {"side": "inactive"})
        self.assert_gone()

    def test_an_exclusion_of_an_attached_tab_refuses_the_write_at_once_and_answers_unknown_after_removal(self) -> None:
        wtt.write(self.wt / ".skillsync" / "no-dashboard", "")
        code, data = self.consent(self.wt, self.body)
        self.assertEqual((code, data.get("code")), (409, "tabChanged"), data)
        self.nothing_recorded()
        self.refresh(2)
        self.assert_refused_everywhere(self.tab, self.body, 404, "unknownTab")
        self.assertEqual(self.read("/api/tabs")["hidden"], [], "an excluded worktree is not listed, though attached")
        self.assertTrue((self.wt / MARKER).is_file())


# ================================================================================================ (3) pins

class PinnedAndDetached(Served):
    """Spec: "dashboard serve w worktree działa jak dotąd: przypina zakładkę do końca życia serwera i nie zapisuje znacznika"."""

    def test_a_pinned_tab_that_is_detached_still_takes_its_consent_and_no_other(self) -> None:
        started, other = self.offering("started", attached=True), self.offering("other")
        self.boot(started)
        self.command("detach", started)
        self.refresh(3)
        self.assertEqual(self.tabs(), self.expect(started))
        body = self.offer(started)
        self.assert_refused_everywhere(self.tab_of(other), body, 404, "unknownTab")
        code, data = self.consent(started, body)
        self.assertEqual(code, 200, data)
        self.assertEqual(self.rows(), {"main": 0, "started": 1, "other": 0})
        self.assertFalse((started / MARKER).exists())

    def test_exclusion_wins_over_the_pin_and_the_attach_marker_for_the_write(self) -> None:
        started = self.offering("started", attached=True)
        self.boot(started)
        body = self.offer(started)
        wtt.write(started / ".skillsync" / "no-dashboard", "")
        code, data = self.consent(started, body)
        self.assertEqual((code, data.get("code")), (409, "tabChanged"), data)
        self.nothing_recorded()


# ================================================================================================ (4) the mode of the main manifest at runtime

class ModeSwitch(Served):
    """Spec: "dashboard.worktrees.mode: auto w manifeście głównego katalogu przywraca zachowanie 2.1.x ...; domyślnie attached"."""

    def setUp(self) -> None:
        super().setUp()
        self.traced = self.offering("traced")

    def test_auto_to_attached_withdraws_the_tab_and_the_consent_and_auto_gives_both_back(self) -> None:
        self.manifest("mode: auto")
        self.boot()
        self.assertEqual(self.tabs(), self.expect(self.traced))
        body = self.offer(self.traced)
        self.manifest("mode: attached")
        self.refresh(2)
        self.assertEqual(self.tabs(), ["main"])
        self.assert_refused_everywhere(self.tab_of(self.traced), body, 410, "tabGone")
        self.nothing_recorded()
        self.manifest("mode: auto")
        self.refresh()
        self.assertEqual(self.tabs(), self.expect(self.traced))
        code, data = self.consent(self.traced, self.offer(self.traced))
        self.assertEqual(code, 200, data)
        self.assertFalse((self.traced / MARKER).exists(), "the mode writes no marker")

    def test_removing_the_key_means_attached(self) -> None:
        self.manifest("mode: auto")
        self.boot()
        body = self.offer(self.traced)
        self.manifest()
        self.refresh(2)
        self.assertEqual(self.consent(self.traced, body)[0], 410)
        self.nothing_recorded()

    def test_a_mode_that_cannot_be_read_refuses_the_write_until_it_is_repaired(self) -> None:
        self.command("attach", self.traced)
        self.boot()
        body = self.offer(self.traced)
        for bad in ("mode: manual", "mode: [auto]", "mode: true"):
            with self.subTest(bad=bad):
                self.manifest(bad)
                code, data = self.consent(self.traced, body)
                self.assertEqual((code, data.get("code")), (409, "tabChanged"), data)
                self.refresh(3)
                self.assertEqual(self.tabs(), self.expect(self.traced), "an unreadable section changes no tab")
                self.nothing_recorded()
        self.manifest("mode: attached")
        self.assertEqual(self.consent(self.traced, body)[0], 200)

    def test_the_manifest_of_a_worktree_cannot_switch_the_mode_even_when_the_server_starts_there(self) -> None:
        starter = self.offering("starter")
        self.manifest("mode: auto", root=starter)
        self.manifest("mode: auto", root=self.traced)
        self.boot(starter)
        self.refresh(2)
        self.assertEqual(self.tabs(), self.expect(starter), "only the pinned start directory: the main manifest says attached")
        self.assertEqual({item["name"]: item["reason"] for item in self.read("/api/tabs")["hidden"]}, {"traced": "unattached"})
        self.manifest("mode: auto")
        self.refresh()
        self.assertEqual(self.tabs(), self.expect(starter, self.traced), "control: the main manifest does switch it")


# ================================================================================================ (5) nothing of a hidden worktree is shown

class NothingOfAHiddenWorktree(Served):
    """Spec: "Niedołączone worktree nie mają zakładki; są wymienione pod „pokaż wszystkie” z powodem unattached (bez ścieżki)", "Wykluczenie
    wygrywa z dołączeniem", "Historia jak dotąd czyta zakładki serwera, więc zakończone plany niedołączonych worktree się w niej nie pojawiają"."""

    def setUp(self) -> None:
        super().setUp()
        self.shown = self.offering("zqshown", attached=True)
        self.loose = self.offering("zqloose")
        self.marked = self.offering("zqmarked", attached=True)
        wtt.write(self.marked / ".skillsync" / "no-dashboard", "")
        self.listed_out = self.offering("zqlisted", attached=True)
        self.manifest("exclude: [" + json.dumps(str(self.listed_out)) + "]")
        self.boot()

    def paths(self) -> list:
        hidden = (self.loose, self.marked, self.listed_out)
        return [form for wt in hidden for form in (str(wt), wt.as_posix(), json.dumps(str(wt))[1:-1])]

    def routes(self) -> list:
        out = ["/api/status", "/api/status?tab=main", f"/api/status?tab={self.tab_of(self.shown)}", "/api/tabs", "/api/history", "/api/descriptions",
               "/healthz"]
        for wt in (self.loose, self.marked, self.listed_out):
            tab, name = self.tab_of(wt), wt.name
            out += [f"/api/status?tab={tab}", f"/api/doc?tab={tab}&path=docs/plans/2026-01-02-{name}-done.md",
                    f"/api/doc?path=docs/plans/2026-01-02-{name}-done.md", f"/api/tests?tab={tab}&run={obs.RUN_ID}"]
        return out

    def test_no_answer_carries_a_path_or_a_document_of_a_hidden_worktree(self) -> None:
        listed = self.raw("/api/tabs", signed=True)[1].decode("utf-8")
        self.assertIn(self.shown.as_posix(), listed, "control: a signed-in answer carries the path of a visible tab, in the form searched for")
        self.assertIn(title_of("zqshown"), self.raw(f"/api/status?tab={self.tab_of(self.shown)}")[1].decode("utf-8"),
                      "control: the status of a visible tab carries the title of its documents")
        for signed in (False, True):
            for route in self.routes():
                with self.subTest(route=route, signed=signed):
                    code, raw = self.raw(route, signed=signed)
                    text = raw.decode("utf-8")
                    for secret in self.paths() + [title_of(wt.name) for wt in (self.loose, self.marked, self.listed_out)]:
                        self.assertNotIn(secret, text, (code, route))
                    for name in ("zqmarked", "zqlisted"):
                        if "tab=" not in route and "path=" not in route:
                            self.assertNotIn(name, text, "an excluded worktree is not named at all")

    def test_a_hidden_worktree_has_no_tab_in_any_route_and_the_answers_do_not_tell_them_apart(self) -> None:
        unknown = self.raw("/api/status?tab=" + "0" * 12)
        self.assertEqual(unknown[0], 404)
        self.assertEqual(self.sse(self.tab_of(self.shown)).status, 200, "control: a visible tab has a stream")
        for wt in (self.loose, self.marked, self.listed_out):
            tab = self.tab_of(wt)
            self.assertEqual(self.raw(f"/api/status?tab={tab}"), unknown, wt.name)
            self.assertEqual(self.sse(tab).status, 404, wt.name)   # the status only: a stream that were opened would never end
            self.assert_refused_everywhere(tab, self.offer(self.shown), 404, "unknownTab")
        self.nothing_recorded()
        self.assertEqual(sorted(item["id"] for item in self.registry.tabs_state()), self.expect(self.shown), "the state files list the visible tabs")

    def test_the_hidden_list_names_the_unattached_one_only_without_path_id_or_token(self) -> None:
        for signed in (False, True):
            answer = self.read("/api/tabs", signed=signed)
            self.assertEqual([(item["name"], item["reason"]) for item in answer["hidden"]], [("zqloose", "unattached")], signed)
            self.assertEqual(set(answer["hidden"][0]), {"name", "lastActivity", "reason"}, signed)
            self.assertEqual(sorted(tab["id"] for tab in answer["tabs"]), self.expect(self.shown))
            self.assertNotIn("token", json.dumps(answer).lower().replace("tokenrequired", ""))

    def test_history_has_the_plans_of_the_visible_tabs_only_and_follows_attach_and_detach(self) -> None:
        def titles(signed):
            answer = self.read("/api/history", signed=signed)
            return " ".join(item["title"] for item in answer["items"]), sorted(tab["id"] for tab in answer["tabs"])

        for signed in (False, True):
            text, tabs = titles(signed)
            self.assertIn(title_of("zqshown"), text, "control: a finished plan of an attached worktree is in History")
            self.assertEqual(tabs, self.expect(self.shown))
            for name in ("zqloose", "zqmarked", "zqlisted"):
                self.assertNotIn(title_of(name), text, signed)
        self.command("attach", self.loose)
        self.refresh()
        self.assertIn(title_of("zqloose"), titles(False)[0], "control: attaching is what brings the plan in")
        self.assertIn(title_of("zqloose"), json.dumps(self.read(f"/api/status?tab={self.tab_of(self.loose)}")))
        self.command("detach", self.loose)
        self.refresh(2)
        for signed in (False, True):
            text, tabs = titles(signed)
            self.assertNotIn(title_of("zqloose"), text, signed)
            self.assertEqual(tabs, self.expect(self.shown))

    def test_a_finished_plan_merged_into_the_main_checkout_names_no_hidden_copy(self) -> None:
        name = "2026-01-02-zqloose-done.md"
        wtt.write(descend(self.main, f"docs/plans/{name}"), descend(self.loose, f"docs/plans/{name}").read_text(encoding="utf-8"))
        answer = self.read("/api/history", signed=True)
        found = [item for item in answer["items"] if item["path"].endswith(name)]
        self.assertEqual([item["tab"] for item in found], ["main"])
        self.assertNotIn(self.tab_of(self.loose), json.dumps(found))


# ================================================================================================ (6) forged markers and foreign directories

class ForgedMarker(Served):
    """Spec: "attach po sprawdzeniu powiązania zwrotnego i wykluczenia"; "Znacznik to zwykły plik (lstat), .skillsync nie może być dowiązaniem".
    A marker written by hand around the command must give no tab. Every case has an honest attached neighbour as the control."""

    def setUp(self) -> None:
        super().setUp()
        self.honest = self.offering("honest", attached=True)

    def forge(self, wt: Path) -> None:
        wtt.write(wt / ".skillsync" / "dashboard-attach", "")

    def assert_no_tab(self, wt: Path, *, listed=None) -> None:
        """`wt` has no tab at the start, after refreshes and for a consent; `listed`: its entry of `hidden[]` (None: it must not be there)."""
        body = self.offer(self.honest)
        for _ in range(3):
            self.assertEqual(self.tabs(), self.expect(self.honest))
            self.refresh()
        self.assert_refused_everywhere(self.tab_of(wt), body, 404, "unknownTab")
        self.nothing_recorded()
        reasons = {item["name"]: item["reason"] for item in self.read("/api/tabs", signed=True)["hidden"]}
        self.assertEqual(reasons.get(wt.name), listed, reasons)

    def test_a_marker_that_is_a_link_to_a_regular_file(self) -> None:
        wt = self.offering("forged")
        self.symlink(wtt.write(self.tmp / "real-file", ""), wt / MARKER)
        self.boot()
        self.assert_no_tab(wt, listed="unattached")
        (wt / MARKER).unlink()
        self.forge(wt)
        self.refresh()
        self.assertEqual(self.tabs(), self.expect(self.honest, wt), "control: a regular file in the same place does attach")

    def test_a_skillsync_directory_that_is_a_link_to_an_attached_one(self) -> None:
        wt = self.add_worktree("forged")
        self.symlink(self.honest / ".skillsync", wt / ".skillsync")
        self.assertTrue((wt / MARKER).is_file(), "control: the marker is reachable through the link")
        self.boot()
        self.assert_no_tab(wt, listed="unattached")

    def test_a_marker_that_is_a_directory(self) -> None:
        wt = self.offering("forged")
        (wt / MARKER).mkdir()
        self.boot()
        self.assert_no_tab(wt, listed="unattached")

    def test_a_marker_in_the_main_checkout_attaches_no_worktree(self) -> None:
        wt = self.offering("loose")
        self.forge(self.main)
        self.boot()
        self.assert_no_tab(wt, listed="unattached")

    def test_a_marker_in_an_excluded_worktree(self) -> None:
        wt = self.offering("forged")
        self.forge(wt)
        wtt.write(wt / ".skillsync" / "no-dashboard", "")
        self.boot()
        self.assert_no_tab(wt)

    def test_a_marker_in_a_worktree_whose_back_link_is_broken(self) -> None:
        other = self.offering("neighbour")
        breakers = {
            "no-pointer": lambda wt: (wt / ".git").unlink(),
            "pointer-to-neighbour": lambda wt: wtt.write(wt / ".git", f"gitdir: {self.entry_dir(other.name)}\n"),
            "pointer-to-nowhere": lambda wt: wtt.write(wt / ".git", f"gitdir: {self.tmp / 'nowhere'}\n"),
        }
        made = []
        for name, breaker in breakers.items():
            wt = self.offering(name)
            self.forge(wt)
            breaker(wt)
            made.append(wt)
        self.boot()
        for wt in made:
            with self.subTest(wt=wt.name):
                self.assert_no_tab(wt)

    def test_a_copy_of_an_attached_worktree_outside_the_list_of_git(self) -> None:
        copy = self.tmp / "copy-of-honest"
        shutil.copytree(self.honest, copy)
        self.made.append(copy)
        self.assertTrue((copy / MARKER).is_file(), "control: the marker was copied along")
        self.boot(serve=True)
        self.assert_no_tab(copy)


class AnotherProject(Served):
    """A marker in a worktree of ANOTHER project attaches nothing here."""

    def setUp(self) -> None:
        super().setUp()
        self.honest = self.offering("honest", attached=True)
        self.other_main = self.tmp / "other-project" / "main"
        common = self.other_main / ".git"
        wtt.write(common / "HEAD", "ref: refs/heads/main\n")
        wtt.write(common / "config", "[core]\n\trepositoryformatversion = 0\n")
        self.manifest(root=self.other_main)
        self.foreign = self.tmp / "other-project" / "foreign"
        self.foreign_entry = common / "worktrees" / "foreign"
        wtt.write(self.foreign_entry / "HEAD", "ref: refs/heads/foreign\n")
        wtt.write(self.foreign_entry / "commondir", "../..\n")
        wtt.write(self.foreign_entry / "gitdir", str(self.foreign / ".git") + "\n")
        wtt.write(self.foreign / ".git", f"gitdir: {self.foreign_entry}\n")
        give_offer(self.foreign, self.template)
        add_documents(self.foreign, "foreign")
        self.made.append(self.foreign)
        self.command("attach", self.foreign)

    def assert_foreign_is_absent(self) -> None:
        body = self.offer(self.honest)
        self.refresh(2)
        self.assertEqual(self.tabs(), self.expect(self.honest))
        for tab in (self.tab_of(self.foreign), dw.tab_id(str(self.foreign), str(self.other_main))):
            self.assert_refused_everywhere(tab, body, 404, "unknownTab")
        self.nothing_recorded()
        for signed in (False, True):
            for route in ("/api/status", "/api/tabs", "/api/history"):
                text = self.raw(route, signed=signed)[1].decode("utf-8")
                self.assertNotIn(title_of("foreign"), text, route)
                self.assertNotIn(self.foreign.as_posix(), text, route)
                self.assertNotIn('"foreign"', text, route)

    def test_the_attached_worktree_of_another_project_has_no_tab_here(self) -> None:
        self.assertEqual([entry.name for entry in dw.list_entries(self.project_of_other()) if entry.kind != "main"], ["foreign"],
                         "control: it is a sound attached worktree of its own project")
        self.assertTrue(dw.is_attached(str(self.foreign)))
        self.boot()
        self.assert_foreign_is_absent()

    def project_of_other(self):
        return dw.project_identity(str(self.other_main))

    def test_an_entry_of_this_project_that_names_the_foreign_directory_gives_no_tab(self) -> None:
        entry = self.entry_dir("stolen")
        wtt.write(entry / "HEAD", "ref: refs/heads/foreign\n")
        wtt.write(entry / "commondir", "../..\n")
        wtt.write(entry / "gitdir", str(self.foreign / ".git") + "\n")
        self.boot()
        self.assert_foreign_is_absent()

    def test_a_server_of_the_other_project_does_show_it(self) -> None:
        self.main = self.other_main
        self.boot()
        self.assertEqual(self.tabs(), self.expect(self.foreign), "control and isolation: its own project, and nothing of the first one")

    def test_the_command_through_a_link_to_an_excluded_worktree_is_still_refused(self) -> None:
        wt = self.offering("excluded")
        wtt.write(wt / ".skillsync" / "no-dashboard", "")
        alias = self.tmp / "alias-of-excluded"
        self.symlink(wt, alias)
        self.assertEqual(self.cli_function("attach", alias), 2)
        self.assertFalse((wt / MARKER).exists())


# ================================================================================================ (7) the real command line and server process

class RealCommandAndServer(att.Base):
    """`skillsync dashboard attach|detach|serve` as processes against a server process: the observer thread refreshes the list every 2 s."""

    def setUp(self) -> None:
        super().setUp()
        self.template = obs.make_project(self.tmp / "template")
        self.accounts(self.main)

    def accounts(self, root: Path) -> None:
        """The accounts of a server are those of the directory it is started in."""
        users_dir = root / ".skillsync" / "prototype"
        if (users_dir / "users.json").exists():
            return
        users_dir.mkdir(parents=True, exist_ok=True)
        users = proto_server.UsersFile(str(users_dir / "users.json"), iterations=1000)
        proto_server.add_user(users, APPROVER_LOGIN, roles=["approver"], password=SESSION_PW, via_prompt=True)

    def offering(self, name) -> Path:
        wt = self.worktree(name)
        give_offer(wt, self.template)
        add_documents(wt, name)
        wtt.write(child(self.common / "refs" / "heads", name), obs.sha_of(name) + "\n")
        return wt

    def begin(self, root=None) -> None:
        if root is not None:
            self.accounts(root)
        self.proc, self.read_port, self.approve_port = self.start_project(root)
        status, data, headers = session_request(self.approve_port, "POST", "/_api/v1/login", {"login": APPROVER_LOGIN, "password": SESSION_PW})
        self.assertEqual(status, 200, data)
        self.login = SessionLogin(self.approve_port, status, data, headers)

    def page(self, path, port=None):
        code, raw = att.get(port or self.read_port, path)
        return code, raw

    def listed(self) -> list:
        code, raw = self.page("/api/tabs")
        self.assertEqual(code, 200, raw)
        return sorted(tab["id"] for tab in json.loads(raw)["tabs"])

    def expect(self, *paths) -> list:
        return sorted(["main", *(self.tab_of(path) for path in paths)])

    def offer(self, wt) -> dict:
        code, raw = self.page(f"/api/status?tab={self.tab_of(wt)}", self.approve_port)
        self.assertEqual(code, 200, raw)
        return cp_body(json.loads(raw))

    def consent(self, wt, body):
        request = urllib.request.Request(f"http://127.0.0.1:{self.approve_port}/api/approve", method="POST",
                                         data=json.dumps({**body, "tab": self.tab_of(wt)}).encode("utf-8"), headers=self.login.headers(self.approve_port))
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            with error:
                return error.code, json.loads(error.read())

    def ok(self, *args) -> None:
        done = self.cli(*args)
        self.assertEqual(done.returncode, 0, (args, done.stdout, done.stderr))

    def assert_hidden_from_everything(self, wt) -> None:
        tab = self.tab_of(wt)
        for port in (self.read_port, self.approve_port):
            self.assertEqual(self.page(f"/api/status?tab={tab}", port)[0], 404)
            for route in ("/api/status", "/api/tabs", "/api/history"):
                text = self.page(route, port)[1]
                self.assertNotIn(title_of(wt.name), text, route)
                self.assertNotIn(wt.as_posix(), text, route)
                self.assertNotIn(tab, text, route)
        for record in self.records():
            self.assertNotIn(tab, [item["id"] for item in record["tabs"]], record["_file"])
            self.assertNotIn(wt.name, json.dumps(record["tabs"]))

    def test_attach_consent_detach_through_the_commands_and_the_running_server(self) -> None:
        wt, bystander = self.offering("side"), self.offering("bystander")
        self.begin()
        self.assert_hidden_from_everything(wt)
        self.ok("attach", str(wt))
        self.wait_for(lambda: self.listed() == self.expect(wt), "the attached tab", 20.0)
        self.assertIn(title_of("side"), self.page("/api/history")[1], "control: what the check below looks for does show for a visible tab")
        body = self.offer(wt)
        code, data = self.consent(bystander, body)
        self.assertEqual((code, data.get("code")), (404, "unknownTab"), data)
        code, data = self.consent(wt, body)
        self.assertEqual(code, 200, data)
        self.ok("detach", str(wt))
        self.wait_for(lambda: self.listed() == ["main"], "the detached tab leaves", 20.0)
        code, data = self.consent(wt, body)
        self.assertEqual((code, data.get("code")), (410, "tabGone"), data)
        self.assertEqual([len(obs._approvals_rows(root)) for root in (wt, bystander, self.main)], [1, 0, 0])
        self.assert_hidden_from_everything(wt)
        self.assert_hidden_from_everything(bystander)

    def test_serve_in_an_unattached_worktree_of_a_running_server_pins_it_for_the_life_of_that_server_only(self) -> None:
        wt, other = self.offering("pinned"), self.offering("other")
        self.begin()
        self.assertEqual(self.listed(), ["main"])
        self.ok("serve", str(wt))
        self.wait_for(lambda: self.listed() == self.expect(wt), "the pinned tab", 20.0)
        self.assertFalse((wt / MARKER).exists(), "`serve` writes no marker")
        self.ok("detach", str(wt))
        time.sleep(3 * srv.Observer.REGISTRY_INTERVAL)   # two refreshes would remove a tab that only a marker held
        self.assertEqual(self.listed(), self.expect(wt))
        self.assertEqual(self.consent(wt, self.offer(wt))[0], 200)
        self.assert_hidden_from_everything(other)
        stop_serve(self.proc)
        self.begin()
        self.assertEqual(self.listed(), ["main"], "the pin ends with the server")
        self.assert_hidden_from_everything(wt)

    def test_a_server_started_in_an_unattached_worktree_shows_it_and_no_other_unattached_one(self) -> None:
        wt, other = self.offering("starter"), self.offering("other")
        self.begin(wt)
        self.assertEqual(self.listed(), self.expect(wt))
        self.assertFalse((wt / MARKER).exists())
        body = self.offer(wt)
        code, data = self.consent(other, body)
        self.assertEqual((code, data.get("code")), (404, "unknownTab"), data)
        self.assertEqual(self.consent(wt, body)[0], 200)
        self.assertEqual([len(obs._approvals_rows(root)) for root in (wt, other, self.main)], [1, 0, 0])
        self.assert_hidden_from_everything(other)

    def test_serve_in_an_excluded_worktree_that_is_attached_adds_no_tab(self) -> None:
        wt = self.offering("excluded")
        wtt.attach(wt)
        wtt.write(wt / ".skillsync" / "no-dashboard", "")
        self.begin()
        done = self.cli("serve", str(wt), "--json")
        self.assertNotEqual(done.returncode, 0, done.stdout)
        self.assertIn("worktree_excluded", done.stdout + done.stderr)
        self.assert_hidden_from_everything(wt)


if __name__ == "__main__":
    unittest.main()
