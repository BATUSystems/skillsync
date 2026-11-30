"""CORE-2100-MILESTONE F5a (K23): `skillsync dashboard attach` and `detach` (the marker `.skillsync/dashboard-attach`) and the tabs of a project
server in the modes `attached` (default) and `auto`: start, refresh, restart, pin, limit and consents.

Repositories are plain files in a temporary tree (no test runs `git`); a server listens only on the ports of the test slice
(`SKILLSYNC_TEST_DASHBOARD_PORTS`). The stack of the observer tests drives the server (`Stack`)."""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from skillsync_workflow import dashboard_attach as attach_cmd  # noqa: E402
from skillsync_workflow import dashboard_http as srv  # noqa: E402
from skillsync_workflow import dashboard_worktrees as dw  # noqa: E402
from tests import test_skillsync_dashboard_observer as obs  # noqa: E402
from tests import test_skillsync_dashboard_worktrees as wtt  # noqa: E402
from tests.test_skillsync_dashboard_server import CLI  # noqa: E402

MARKER = ".skillsync/dashboard-attach"


def snapshot(root: Path) -> dict:
    """Every entry under `root`: relative path -> (kind, bytes or link target, mtime of a file). A change anywhere is a difference."""
    seen = {}
    for directory, dirs, files in os.walk(root):
        for name in dirs + files:
            path = Path(directory) / name
            key = path.relative_to(root).as_posix()
            if path.is_symlink():
                seen[key] = ("link", os.readlink(path))
            elif path.is_dir():
                seen[key] = ("dir",)
            else:
                seen[key] = ("file", path.read_bytes(), path.stat().st_mtime_ns)
    return seen


def run(action: str, path, *, as_json=True):
    """`(exit code, JSON or None, stdout, stderr)` of the command function with the arguments the parser would give it."""
    args = SimpleNamespace(path=str(path), json=as_json, dashboard_action=action)
    out, err = io.StringIO(), io.StringIO()
    function = attach_cmd.attach_command if action == "attach" else attach_cmd.detach_command
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = function(args)
    return code, json.loads(out.getvalue()) if as_json and out.getvalue().strip() else None, out.getvalue(), err.getvalue()


class Command(wtt.Layout):
    """The two commands on a repository of plain files. `CommandWithoutDirFd` runs the same tests on the branch of systems without `dir_fd` (Windows)."""

    def setUp(self) -> None:
        super().setUp()
        wtt.write(self.main / ".github" / ".skillsync.yaml", "skills: [dashboard]\n")
        self.wt = self.add_worktree("side")

    def passes(self, action, path, *, changed, main=False) -> None:
        code, answer, _out, err = run(action, path)
        self.assertEqual(code, 0, (answer, err))
        self.assertEqual(answer, {"schema": 1, "status": "PASS", "action": action, "changed": changed, "main": main})

    def blocked(self, action, path, expected) -> None:
        before = snapshot(self.tmp)
        code, answer, _out, err = run(action, path)
        self.assertEqual((code, answer and answer["status"], answer and answer["code"]), (2, "BLOCKED", expected), (answer, err))
        self.assertEqual(snapshot(self.tmp), before, "a refusal writes nothing")

    def test_attach_writes_the_marker_and_nothing_else(self) -> None:
        before = snapshot(self.tmp)
        self.passes("attach", self.wt, changed=True)
        after = snapshot(self.tmp)
        self.assertEqual(sorted(set(after) - set(before)), ["side/.skillsync", f"side/{MARKER}"])
        self.assertEqual({key: after[key] for key in before}, before)
        self.assertEqual((self.wt / MARKER).read_bytes(), b"")
        self.assertTrue(dw.is_attached(str(self.wt)))

    def test_attach_again_changes_nothing(self) -> None:
        self.passes("attach", self.wt, changed=True)
        os.utime(self.wt / MARKER, (1_000_000, 1_000_000))
        before = snapshot(self.tmp)
        self.passes("attach", self.wt, changed=False)
        self.assertEqual(snapshot(self.tmp), before)

    def test_detach_removes_only_the_marker_and_can_be_repeated(self) -> None:
        wtt.write(self.wt / ".skillsync" / "runs" / "r1" / "checkpoints.md", "x\n")
        before = snapshot(self.tmp)
        self.passes("attach", self.wt, changed=True)
        self.passes("detach", self.wt, changed=True)
        self.assertEqual(snapshot(self.tmp), before)
        self.passes("detach", self.wt, changed=False)
        self.assertEqual(snapshot(self.tmp), before)

    def test_detach_of_a_worktree_without_a_skillsync_directory_creates_nothing(self) -> None:
        before = snapshot(self.tmp)
        self.passes("detach", self.wt, changed=False)
        self.assertEqual(snapshot(self.tmp), before)

    def test_detach_in_a_subdirectory_never_says_that_the_worktree_was_not_attached(self) -> None:
        self.passes("attach", self.wt, changed=True)
        (self.wt / "sub" / "deeper").mkdir(parents=True)
        (self.main / "sub").mkdir()
        plain = self.tmp / "plain"
        (plain / ".skillsync").mkdir(parents=True)
        for path in (self.wt / "sub", self.wt / "sub" / "deeper", self.wt / ".skillsync", self.main / "sub", plain):
            with self.subTest(path=path.relative_to(self.tmp).as_posix()):
                self.blocked("detach", path, "worktree_rejected")
        self.assertTrue(dw.is_attached(str(self.wt)))
        _code, answer, _out, _err = run("detach", self.wt / "sub")
        self.assertIn("worktree", answer["reason"])

    def test_detach_of_a_worktree_root_with_a_broken_back_link_works_and_can_be_repeated(self) -> None:
        for name, pointer in (("stray", f"gitdir: {self.entry_dir('side')}\n"), ("dead", f"gitdir: {self.tmp / 'pruned'}\n")):
            with self.subTest(name=name):
                root = wtt.child(self.tmp, name)
                wtt.write(root / ".git", pointer)   # the entry names another directory, or is gone
                wtt.write(root / MARKER, "")
                self.passes("detach", root, changed=True)
                self.passes("detach", root, changed=False)

    def test_a_marker_is_removed_from_any_directory_that_really_has_one(self) -> None:
        for path in (self.wt / "sub", self.tmp / "plain"):
            with self.subTest(path=path.name):
                wtt.write(path / MARKER, "")
                self.passes("detach", path, changed=True)
                self.assertFalse((path / MARKER).exists())

    def test_a_failed_attach_removes_only_the_directory_it_created(self) -> None:
        real_open = os.open

        def refuse(path, flags, *args, **kwargs):
            if flags & os.O_CREAT and str(path).endswith("dashboard-attach"):
                raise PermissionError(13, "Permission denied")
            return real_open(path, flags, *args, **kwargs)

        by_descriptor = attach_cmd._by_descriptor()   # asked before `os.open` is replaced (it is looked up in `os.supports_dir_fd`)
        with mock.patch.object(attach_cmd, "_by_descriptor", return_value=by_descriptor), mock.patch.object(attach_cmd.os, "open", side_effect=refuse):
            self.blocked("attach", self.wt, "marker_failed")   # `blocked` compares the whole tree: no empty `.skillsync` is left
            self.assertFalse((self.wt / ".skillsync").exists())
            (self.wt / ".skillsync").mkdir()   # empty, but there before the call: it stays
            self.blocked("attach", self.wt, "marker_failed")
            self.assertTrue((self.wt / ".skillsync").is_dir())

    def test_the_main_checkout_passes_without_a_write(self) -> None:
        before = snapshot(self.tmp)
        self.passes("attach", self.main, changed=False, main=True)
        self.passes("detach", self.main, changed=False, main=True)
        self.assertEqual(snapshot(self.tmp), before)

    def test_a_marker_excluded_worktree_is_not_attached_but_can_be_detached(self) -> None:
        self.passes("attach", self.wt, changed=True)
        wtt.write(self.wt / ".skillsync" / "no-dashboard", "")
        self.blocked("attach", self.wt, "worktree_excluded")
        self.passes("detach", self.wt, changed=True)
        self.blocked("attach", self.wt, "worktree_excluded")

    def test_a_worktree_excluded_by_the_main_manifest_is_not_attached(self) -> None:
        wtt.write(self.main / ".github" / ".skillsync.yaml", f"dashboard:\n  worktrees:\n    exclude: ['{self.wt.as_posix()}']\n")
        self.blocked("attach", self.wt, "worktree_excluded")

    def test_the_manifest_of_the_worktree_does_not_decide(self) -> None:
        wtt.write(self.wt / ".github" / ".skillsync.yaml", f"dashboard:\n  worktrees:\n    exclude: ['{self.wt.as_posix()}']\n")
        self.passes("attach", self.wt, changed=True)

    def test_a_bad_section_of_the_main_manifest_blocks(self) -> None:
        for text in ("dashboard:\n  worktrees:\n    mode: manual\n", "dashboard:\n  worktrees:\n    unknown: 1\n", ": [\n"):
            with self.subTest(text=text):
                wtt.write(self.main / ".github" / ".skillsync.yaml", text)
                self.blocked("attach", self.wt, "invalid_project")

    def test_a_project_without_a_manifest_can_attach(self) -> None:
        shutil.rmtree(self.main / ".github")
        self.passes("attach", self.wt, changed=True)

    def test_the_mode_auto_does_not_stop_the_commands(self) -> None:
        wtt.write(self.main / ".github" / ".skillsync.yaml", "dashboard:\n  worktrees:\n    mode: auto\n")
        self.passes("attach", self.wt, changed=True)
        self.passes("detach", self.wt, changed=True)

    def test_directories_that_are_no_worktree_are_refused(self) -> None:
        plain = self.tmp / "plain"
        plain.mkdir()
        orphan = self.add_worktree("orphan", backlink=False)
        stray = self.tmp / "stray"
        wtt.write(stray / ".git", f"gitdir: {self.entry_dir('side')}\n")   # names the entry of another directory: no back link
        (self.wt / "sub").mkdir()
        for path in (plain, orphan, stray, self.wt / "sub"):
            with self.subTest(path=path.name):
                self.blocked("attach", path, "worktree_rejected")

    def test_a_missing_directory_or_a_file_is_refused(self) -> None:
        file = wtt.write(self.tmp / "file", "x")
        for path in (self.tmp / "nowhere", file):
            for action in ("attach", "detach"):
                with self.subTest(path=path.name, action=action):
                    self.blocked(action, path, "invalid_project")

    def test_a_linked_skillsync_directory_is_never_followed(self) -> None:
        elsewhere = self.tmp / "elsewhere"
        elsewhere.mkdir()
        self.symlink(elsewhere, self.wt / ".skillsync")
        self.blocked("attach", self.wt, "marker_unsafe")
        wtt.write(elsewhere / "dashboard-attach", "keep")
        self.blocked("detach", self.wt, "marker_unsafe")

    def test_a_dangling_skillsync_link_is_refused(self) -> None:
        self.symlink(self.tmp / "nowhere", self.wt / ".skillsync")
        self.blocked("attach", self.wt, "marker_unsafe")
        self.blocked("detach", self.wt, "marker_unsafe")

    def test_a_skillsync_file_is_refused(self) -> None:
        wtt.write(self.wt / ".skillsync", "x")
        self.blocked("attach", self.wt, "marker_unsafe")

    def test_a_linked_marker_is_never_followed_nor_removed(self) -> None:
        target = wtt.write(self.tmp / "target", "keep")
        (self.wt / ".skillsync").mkdir()
        self.symlink(target, self.wt / MARKER)
        self.blocked("attach", self.wt, "marker_unsafe")
        self.blocked("detach", self.wt, "marker_unsafe")

    def test_a_dangling_marker_link_creates_nothing(self) -> None:
        (self.wt / ".skillsync").mkdir()
        self.symlink(self.tmp / "created-through-the-link", self.wt / MARKER)
        self.blocked("attach", self.wt, "marker_unsafe")

    def test_a_marker_directory_is_refused(self) -> None:
        (self.wt / MARKER).mkdir(parents=True)
        self.blocked("attach", self.wt, "marker_unsafe")
        self.blocked("detach", self.wt, "marker_unsafe")

    def test_a_file_system_error_is_blocked_not_a_crash(self) -> None:
        with mock.patch.object(attach_cmd.os, "mkdir", side_effect=PermissionError(13, "Permission denied")):
            self.blocked("attach", self.wt, "marker_failed")

    def test_without_json_a_pass_is_one_line_and_a_refusal_goes_to_stderr(self) -> None:
        code, _answer, out, _err = run("attach", self.wt, as_json=False)
        self.assertEqual((code, len(out.strip().splitlines())), (0, 1))
        code, _answer, out, err = run("attach", self.tmp / "nowhere", as_json=False)
        self.assertEqual((code, out), (2, ""))
        self.assertTrue(err.startswith("invalid_project: "), err)

    def test_the_commands_of_the_cli(self) -> None:
        env = {**os.environ, "PYTHONIOENCODING": "utf-8"}

        def cli(*args):
            return subprocess.run([sys.executable, str(CLI), "dashboard", *args], cwd=str(self.tmp), env=env,
                                  capture_output=True, text=True, encoding="utf-8", timeout=60)

        done = cli("attach", str(self.wt), "--json")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue((self.wt / MARKER).is_file())
        done = cli("detach", "side", "--json")   # a relative directory
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertFalse((self.wt / MARKER).exists())
        self.assertEqual(cli("attach").returncode, 2, "the directory is required")


class CommandWithoutDirFd(Command):
    def setUp(self) -> None:
        super().setUp()
        patch = mock.patch.object(attach_cmd, "_by_descriptor", return_value=False)
        patch.start()
        self.addCleanup(patch.stop)


class DirectorySwappedAfterTheCheck(wtt.Layout):
    """Where the system has `dir_fd`: a `.skillsync` that became a link after the check is not opened (`O_NOFOLLOW`)."""

    def test_the_open_of_the_directory_does_not_follow_a_link(self) -> None:
        if not attach_cmd._by_descriptor():
            self.skipTest("this system has no dir_fd")
        wt = self.add_worktree("side")
        elsewhere = self.tmp / "elsewhere"
        wtt.write(elsewhere / "dashboard-attach", "keep")
        self.symlink(elsewhere, wt / ".skillsync")
        before = snapshot(self.tmp)
        with mock.patch.object(dw, "plain_dir", return_value=True):
            for action in ("attach", "detach"):
                code, answer, _out, _err = run(action, wt)
                self.assertEqual((code, answer["code"]), (2, "marker_failed"), action)
        self.assertEqual(snapshot(self.tmp), before)


# ------------------------------------------------------------------------------------------------------------------------- the server

class Server(obs.Stack):
    """A project server as `serve` builds it (`_prepare_registry`: discover, the start directory pinned) and its observer."""

    def plain(self, name, *, trace=False) -> Path:
        """A worktree that is not attached; with `trace` it has a run of its own."""
        wt = self.live_worktree(name, trace=False)
        if trace:
            self.run_dir(wt)
        return wt

    def mode(self, value) -> None:
        wtt.write(self.main / ".github" / ".skillsync.yaml", f"skills: [dashboard]\ndashboard:\n  worktrees:\n    mode: {value}\n")

    def boot(self, start=None):
        """The start of a server (again: a restart): a new registry and observer from the files alone."""
        root = Path(start) if start else self.main
        self.project = dw.project_identity(str(root))
        self.board = self.new_board(root)
        self.registry, _state_root = srv._prepare_registry(self.board, SimpleNamespace(kind="project", project=self.project), None)
        self.observer = srv.Observer(self.registry, self.board.stop, project=self.project, root=self.board.root, manifest=None,
                                     clock=lambda: self.clock[0])
        self.addCleanup(self.registry.stop_all)
        self.addCleanup(self.drop_pins, self.registry.server_id)
        return self.registry

    def tabs(self) -> list:
        return sorted(self.registry.ids())

    def expect(self, *paths) -> list:
        return sorted(["main", *(self.tab_of(path) for path in paths)])

    def reasons(self) -> dict:
        return {item["name"]: item["reason"] for item in self.registry.hidden_summary()}

    def refresh(self, times=1) -> None:
        for _ in range(times):
            self.observer.refresh()

    def test_attach_adds_the_tab_and_detach_takes_it_away_while_the_server_runs(self) -> None:
        wt = self.plain("side", trace=True)
        self.boot()
        self.refresh()
        self.assertEqual(self.tabs(), ["main"])
        self.assertEqual(self.reasons(), {"side": "unattached"})
        self.assertEqual(set(self.registry.hidden_summary()[0]), {"name", "lastActivity", "reason"}, "no path")
        self.assertEqual(run("attach", wt)[0], 0)
        self.refresh()
        self.assertEqual(self.tabs(), self.expect(wt))
        self.assertEqual(self.reasons(), {})
        self.assertEqual(run("detach", wt)[0], 0)
        self.refresh(2)
        self.assertEqual(self.tabs(), ["main"])
        self.assertEqual(self.reasons(), {"side": "unattached"})

    def test_a_restart_keeps_the_attached_tabs_only(self) -> None:
        kept, started = self.plain("kept"), self.plain("started")
        run("attach", kept)
        self.boot(started)
        self.refresh(3)
        self.assertEqual(self.tabs(), self.expect(kept, started), "the directory of `serve` is pinned for the life of the server")
        self.assertFalse((started / MARKER).exists(), "`serve` writes no marker")
        self.registry.stop_all()
        self.boot()
        self.refresh()
        self.assertEqual(self.tabs(), self.expect(kept))
        self.assertEqual(self.reasons(), {"started": "unattached"})

    def test_detach_does_not_take_a_pinned_tab_away(self) -> None:
        started = self.plain("started")
        run("attach", started)
        self.boot(started)
        run("detach", started)
        self.refresh(3)
        self.assertEqual(self.tabs(), self.expect(started))

    def test_the_mode_auto_goes_by_the_trace_and_the_change_applies_without_a_restart(self) -> None:
        traced, attached = self.plain("traced", trace=True), self.plain("attached")
        run("attach", attached)
        self.mode("auto")
        self.boot()
        self.assertEqual(self.tabs(), self.expect(traced))
        self.refresh()
        self.assertEqual(self.reasons(), {"attached": "trace"})
        self.mode("attached")
        self.refresh(2)
        self.assertEqual(self.tabs(), self.expect(attached))
        self.assertEqual(self.reasons(), {"traced": "unattached"})

    def test_a_bad_mode_leaves_the_start_tab_only_and_a_running_server_unchanged(self) -> None:
        wt = self.plain("side")
        run("attach", wt)
        self.mode("manual")
        self.boot()
        self.assertEqual(self.tabs(), ["main"], "fail closed at the start")
        self.mode("attached")
        self.refresh()
        self.assertEqual(self.tabs(), self.expect(wt))
        run("detach", wt)
        self.mode("manual")
        self.refresh(3)
        self.assertEqual(self.tabs(), self.expect(wt), "an unreadable section changes nothing")

    def test_the_limit_of_sixteen_holds_for_attached_worktrees(self) -> None:
        made = [self.plain(f"w{number:02d}") for number in range(16)]
        for number, wt in enumerate(made):
            self.run_dir(wt, mtime=time.time() - number * 60)
            run("attach", wt)
        self.boot()
        self.refresh()
        self.assertEqual(len(self.tabs()), dw.MAX_VISIBLE)
        self.assertEqual(self.reasons(), {"w15": "limit"})

    def test_an_attached_worktree_inactive_for_too_long_is_listed_as_inactive(self) -> None:
        wt = self.plain("old")
        self.run_dir(wt, mtime=time.time() - 30 * 86400)
        run("attach", wt)
        self.boot()
        self.refresh()
        self.assertEqual((self.tabs(), self.reasons()), (["main"], {"old": "inactive"}))

    def test_a_consent_works_in_an_attached_tab_and_gets_410_after_the_detach(self) -> None:
        wt = self.live_worktree("side", trace=False)
        template = obs.make_project(self.tmp / "template")
        for rel in (".skillsync", "docs"):
            shutil.copytree(template / rel, wt / rel, dirs_exist_ok=True)
        obs.wait_for_cp(wt)
        self.boot()
        self.serve()
        tab = self.tab_of(wt)
        body = {"kind": "cp", "path": obs.RUN_ID, "sha": "0" * 40, "plan": obs.PLAN}
        code, answer = self.post_json(tab, body)
        self.assertEqual((code, answer.get("code")), (404, "unknownTab"), "not attached: no tab, no consent")
        self.assertEqual(obs._approvals_rows(wt), [])
        self.assertEqual(run("attach", wt)[0], 0)
        self.refresh()
        self.assertIn(tab, self.tab_ids_listed())
        status = self.get_json(f"/api/status?tab={tab}")[1]
        offer = next(item for item in status["approvals"]["actions"] if item["kind"] == "cp" and item["state"] == "waiting")
        delivery = status["delivery"]
        body.update(sha=offer["sha"], **{key: delivery.get(key) for key in ("branch", "target", "mode", "base")})
        code, answer = self.post_json(tab, body)
        self.assertEqual(code, 200, answer)
        self.assertEqual(len(obs._approvals_rows(wt)), 1)
        self.assertEqual(run("detach", wt)[0], 0)
        self.refresh(2)
        code, answer = self.post_json(tab, body)
        self.assertEqual((code, answer.get("code")), (410, "tabGone"), answer)
        self.assertEqual(len(obs._approvals_rows(wt)), 1, "nothing more was written")


if __name__ == "__main__":
    unittest.main()
