"""CORE-2700-DASH F7.1: the signature of the changes covers every file the status reads (one mutation per source), and the count of commits
to push is not kept over a push or a fetch. Every mutation changes the size as well, so a coarse clock of a file system cannot hide it."""
from __future__ import annotations

import os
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

from skillsync_workflow import dashboard_http as srv  # noqa: E402
from tmp_paths import descend  # noqa: E402

RUN_ID = "2026-01-10-demo"
RUN = f".skillsync/runs/{RUN_ID}"
SHA = "a" * 40


class Project(unittest.TestCase):
    """A project with every watched source already there, a machine config of its own and one layer."""

    def setUp(self) -> None:
        base = Path(tempfile.mkdtemp(prefix="dash-sig-")).resolve()
        self.addCleanup(shutil.rmtree, base, True)
        self.root = base / "project"
        self.machine = base / "machine"
        self.config = self.machine / "config.yaml"
        self.layer = self.machine / "org"
        self.write_at(self.layer / "layer.yaml", "id: org\nkind: org\n")
        self.write_at(self.config, f"layers:\n  - id: org\n    kind: org\n    path: '{self.layer.as_posix()}'\n")
        environment = mock.patch.dict(os.environ, {"SKILLSYNC_CONFIG": str(self.config)})
        environment.start()
        self.addCleanup(environment.stop)
        for rel, text in {
            ".github/.skillsync.yaml": "skills: [dashboard]\n",
            ".gitignore": "x\n",
            "docs/.gitignore": "x\n",
            "docs/specs/.gitignore": "x\n",
            "docs/plans/.gitignore": "x\n",
            "docs/plans/p.md": "# Plan: p\n\nStatus: in_progress\nOddanie: release/9.9\n",
            "docs/specs/s.md": "# Spec: s\n\nStatus: draft\n",
            f"{RUN}/checkpoints.md": "- 10:00 zrobione: x\n",
            f"{RUN}/agents.jsonl": "{}\n",
            f"{RUN}/approvals.jsonl": "{}\n",
            f"{RUN}/tests/B1/0.jsonl": "{}\n",
            f".skillsync/runs/{RUN_ID}.json": '{"checkpoints": []}',
            f".skillsync/runs/{RUN_ID}.2.json": '{"checkpoints": []}',
            "docs/prototypes/demo/prototype.json": "{}",
            "docs/prototypes/demo/index.html": "<html></html>",
            ".git/HEAD": "ref: refs/heads/feature/demo\n",
            ".git/config": "[core]\n",
            ".git/info/exclude": "#\n",
            ".git/refs/heads/feature/demo": SHA + "\n",
            ".git/refs/remotes/origin/main": SHA + "\n",
            ".git/refs/remotes/origin/release/9.9": SHA + "\n",
        }.items():
            self.write(rel, text)

    def write_at(self, path: Path, text: str) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
        return path

    def write(self, rel: str, text: str) -> Path:
        return self.write_at(descend(self.root, rel), text)

    def grow(self, path: Path, text: str = "# more\n") -> None:
        """Overwrite in place (the same file, the folder untouched): more bytes than before."""
        with open(path, "r+b") as handle:
            handle.seek(0, os.SEEK_END)
            handle.write(text.encode("utf-8"))

    def board(self) -> srv.Board:
        return srv.Board(self.root, probe_prototype=False, prototype_port=1)


class EverySourceMovesTheSignature(Project):
    SOURCES = (
        f".skillsync/runs/{RUN_ID}.json",
        f".skillsync/runs/{RUN_ID}.2.json",
        f"{RUN}/checkpoints.md",
        f"{RUN}/agents.jsonl",
        f"{RUN}/approvals.jsonl",
        f"{RUN}/tests/B1/0.jsonl",
        "docs/plans/p.md",
        "docs/specs/s.md",
        ".github/.skillsync.yaml",
        "docs/prototypes/demo/index.html",
        "docs/prototypes/demo/prototype.json",
        ".git/refs/remotes/origin/release/9.9",
        ".git/refs/remotes/origin/main",
        ".git/refs/heads/feature/demo",
        ".git/config",
        ".git/info/exclude",
        ".gitignore",
        "docs/.gitignore",
        "docs/specs/.gitignore",
        "docs/plans/.gitignore",
    )

    def check(self, board: srv.Board, label: str, mutate) -> None:
        with self.subTest(source=label):
            board.check_once()
            self.assertFalse(board.check_once(), "control: nothing changed, nothing is announced")
            version = board.version
            mutate()
            self.assertTrue(board.check_once(), f"{label}: the change is not in the signature")
            self.assertEqual(board.version, version + 1)

    def test_a_change_in_place_of_each_source(self) -> None:
        board = self.board()
        for rel in self.SOURCES:
            path = descend(self.root, rel)
            folder = path.parent.stat().st_mtime_ns
            self.check(board, rel, lambda path=path: self.grow(path))
            self.assertEqual(path.parent.stat().st_mtime_ns, folder, f"control: the folder of {rel} says nothing")

    def test_the_machine_config_and_the_layer_of_the_feedback(self) -> None:
        board = self.board()
        feedback = "feedback:\n  kind: azure-boards\n  organization: demo\n  project: demo\n"
        self.check(board, "layer.yaml", lambda: self.grow(self.layer / "layer.yaml", feedback))
        self.check(board, "machine config", lambda: self.grow(self.config, "language: en\n"))

    def test_a_layer_added_to_the_machine_config_is_watched_from_then_on(self) -> None:
        board = self.board()
        other = self.machine / "other"
        self.write_at(other / "layer.yaml", "id: other\nkind: org\n")
        self.grow(self.config, f"  - id: other\n    kind: org\n    path: '{other.as_posix()}'\n")
        board.check_once()
        self.check(board, "layer.yaml of the new layer", lambda: self.grow(other / "layer.yaml"))

    def test_files_that_appear(self) -> None:
        board = self.board()
        for rel in (f".skillsync/runs/{RUN_ID}.3.json", "docs/prototypes/other/index.html", ".git/refs/remotes/origin/release/10.0",
                    ".git/refs/remotes/origin/a/b/c"):
            self.check(board, rel, lambda rel=rel: self.write(rel, SHA + "\n"))

    def test_a_broken_machine_config_stops_nothing(self) -> None:
        board = self.board()
        self.check(board, "broken config", lambda: self.grow(self.config, "\t: [\n"))
        self.check(board, "plan next to a broken config", lambda: self.grow(descend(self.root, "docs/plans/p.md")))

    def test_an_append_through_a_handle_that_stays_open(self) -> None:
        board = self.board()
        for rel in (f"{RUN}/agents.jsonl", f"{RUN}/checkpoints.md", f".skillsync/runs/{RUN_ID}.json", f"{RUN}/tests/B1/0.jsonl"):
            with open(descend(self.root, rel), "ab") as handle:
                def append(handle=handle):
                    handle.write(b"{}\n")
                    handle.flush()

                self.check(board, rel, append)

    def test_the_files_of_accounts_and_sessions_are_not_part_of_it(self) -> None:
        board = self.board()
        board.check_once()
        for rel in (".skillsync/users.json", "docs/prototypes/users.json", "docs/prototypes/demo/users.json", ".skillsync/sessions/one.json",
                    f"{RUN}/notes.txt"):
            self.write(rel, "{}")
        watched = {path.name for path in board.watched_paths()}
        self.assertFalse(watched & {"users.json", "one.json", "sessions", "notes.txt"}, watched)


class CostOfTheSignature(Project):
    """F7.2: a folder is listed once, a file is statted once, nothing that a listing shows as absent is statted, no process is started."""

    RUNS = 20

    def setUp(self) -> None:
        super().setUp()
        for number in range(self.RUNS):
            self.write(f".skillsync/runs/2026-02-01-r{number:02d}/checkpoints.md", "- 10:00 x\n")

    def test_one_listing_of_a_folder_and_one_stat_of_a_file(self) -> None:
        board = self.board()
        board.signature()   # the manifest and the machine config are parsed once
        listed, statted = [], []
        real_scandir, real_stat = os.scandir, os.stat

        def scandir(path=".", *args, **kwargs):
            listed.append(os.fspath(path))
            return real_scandir(path, *args, **kwargs)

        def stat(path, *args, **kwargs):
            statted.append(os.fspath(path))
            return real_stat(path, *args, **kwargs)

        refuse = AssertionError("not part of the signature")
        with mock.patch.object(os, "scandir", scandir), mock.patch.object(os, "stat", stat), \
                mock.patch.object(Path, "glob", side_effect=refuse), mock.patch.object(Path, "iterdir", side_effect=refuse), \
                mock.patch.object(subprocess, "Popen", side_effect=refuse), mock.patch.object(os, "system", side_effect=refuse):
            signature = board.signature()
        files = {row[0] for row in signature if not row[0].startswith(("writing:", "\x00"))}
        self.assertEqual(len(listed), len(set(listed)), "a folder is listed once")
        again = [path for path in files if statted.count(path) > 1]
        # `.git`, the manifest and the machine config are also asked what they are
        self.assertLessEqual(len(again), 6, again)
        absent = [path for path in statted if os.path.basename(path) in ("agents.jsonl", "approvals.jsonl")
                  and "2026-02-01-r" in path]
        self.assertEqual(absent, [], "the listing of a run already says that it has no journal and no consents")
        self.assertLessEqual(len(statted), len(files) + 30, "nothing like a stat per candidate name")

    def test_the_rows_carry_the_inode(self) -> None:
        board = self.board()
        plan = os.path.join(board.root, "docs", "plans", "p.md")
        info = os.stat(plan)
        self.assertIn((plan, info.st_mtime_ns, info.st_size, info.st_ino, info.st_ctime_ns), board.signature())

    def test_a_rewrite_in_place_with_the_same_size_and_a_restored_mtime_is_a_change(self) -> None:
        """Seen through the change time; on Windows `st_ctime` is the creation time (the known limit of the key)."""
        board = self.board()
        plan = descend(self.root, "docs/plans/p.md")
        before = plan.stat()
        board.check_once()
        time.sleep(0.05)   # a later tick of the file system clock for the change time
        plan.write_bytes(plan.read_bytes().upper())
        os.utime(plan, ns=(before.st_atime_ns, before.st_mtime_ns))
        after = plan.stat()
        self.assertEqual((after.st_size, after.st_mtime_ns, after.st_ino), (before.st_size, before.st_mtime_ns, before.st_ino), "control")
        self.assertIn(board.check_once(), (True, False) if os.name == "nt" else (True,))

    def test_a_file_replaced_with_the_same_size_and_time_is_a_change(self) -> None:
        board = self.board()
        plan = descend(self.root, "docs/plans/p.md")
        before = plan.stat()
        other = descend(self.root, "p.new")   # outside the watched folder: on tmpfs the size of a folder counts its entries
        other.write_bytes(plan.read_bytes().upper())
        os.utime(other, ns=(before.st_atime_ns, before.st_mtime_ns))
        folder = plan.parent.stat()
        board.check_once()
        os.replace(other, plan)
        os.utime(plan.parent, ns=(folder.st_atime_ns, folder.st_mtime_ns))
        self.assertTrue(board.check_once())


class ThePrototypeTableAfterASwap(Project):
    """`_accept_table`: the title and the acceptance kept for a prototype never outlive a swap of its file, also one that keeps size and mtime."""

    META = "docs/prototypes/demo/prototype.json"

    def setUp(self) -> None:
        super().setUp()
        self.write(self.META, '{"title": "Alpha"}\n')
        self.meta = descend(self.root, self.META)
        self.subject = self.board()
        self.assertEqual(self.title(), "Alpha")

    def title(self) -> str:
        return self.subject.prototype_overview("demo")["title"]

    def test_an_atomic_replacement_with_the_same_size_and_mtime(self) -> None:
        before = self.meta.stat()
        other = self.write("p.new", '{"title": "Bravo"}\n')
        os.utime(other, ns=(before.st_atime_ns, before.st_mtime_ns))
        os.replace(other, self.meta)
        after = self.meta.stat()
        self.assertEqual((after.st_size, after.st_mtime_ns), (before.st_size, before.st_mtime_ns), "control")
        self.assertEqual(self.title(), "Bravo")

    def test_a_rewrite_in_place_with_the_same_size_and_a_restored_mtime(self) -> None:
        """Seen through the change time; on Windows `st_ctime` is the creation time (the known limit of the key)."""
        before = self.meta.stat()
        time.sleep(0.05)   # a later tick of the file system clock for the change time
        self.write(self.META, '{"title": "Bravo"}\n')
        os.utime(self.meta, ns=(before.st_atime_ns, before.st_mtime_ns))
        self.assertIn(self.title(), ("Alpha", "Bravo") if os.name == "nt" else ("Bravo",))


class AheadAfterAPushOrFetch(Project):
    def setUp(self) -> None:
        super().setUp()
        self.calls: list[str | None] = []

        def ahead(_root, branch):
            self.calls.append(branch)
            return {"ahead": len(self.calls)}

        patcher = mock.patch.object(srv.engine, "git_ahead", ahead)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.subject = self.board()

    def ask(self) -> int:
        return self.subject.ahead("feature/demo", SHA[:12])["ahead"]

    def test_kept_while_nothing_of_origin_changes(self) -> None:
        self.assertEqual((self.ask(), self.ask()), (1, 1))
        self.grow(descend(self.root, "docs/plans/p.md"))
        self.assertEqual(self.ask(), 1, "a document says nothing about origin")

    def test_asked_again_at_once_after_each_kind_of_write(self) -> None:
        packed = descend(self.root, ".git/packed-refs")
        steps = (
            ("push to the target", lambda: self.grow(descend(self.root, ".git/refs/remotes/origin/release/9.9"))),
            ("push of a new branch", lambda: self.write(".git/refs/remotes/origin/feature/demo", SHA + "\n")),
            ("fetch into packed-refs", lambda: packed.write_bytes(f"{SHA} refs/remotes/origin/x\n".encode("ascii"))),
            ("a ref removed by prune", lambda: os.unlink(descend(self.root, ".git/refs/remotes/origin/main"))),
            ("another origin", lambda: self.grow(descend(self.root, ".git/config"))),
        )
        for expected, (label, mutate) in enumerate(steps, start=2):
            with self.subTest(label):
                self.ask()
                mutate()
                self.assertEqual((self.ask(), self.ask()), (expected, expected))


if __name__ == "__main__":
    unittest.main()
