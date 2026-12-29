"""The `secrets_scope` of one `/api/status` request changes no answer (CORE-2120-RMASK-S, K3): the same project and environment, one process of
the server with the scope and one with it replaced by `contextlib.nullcontext` under the name `dashboard/http.py` uses; cold and warm answers
of a signed-in reader, of a reader without a session and of a server with several tabs are equal apart from `generatedAt`. A scope with an empty
list of secrets (the negative control) gives another answer:
python3 -m unittest tests.test_skillsync_dashboard_request_scope_diff

Each process has fresh memories of the modules (port from SKILLSYNC_TEST_DASHBOARD_PORTS).
"""
from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from tests import test_skillsync_dashboard_server as base  # noqa: E402
from tests.test_skillsync_dashboard_request_scope import drop_environment_secrets  # noqa: E402
from skillsync_workflow import common, dashboard_worktrees  # noqa: E402
from skillsync_workflow.dashboard import core as engine  # noqa: E402
from skillsync_workflow.dashboard import http as srv  # noqa: E402
from tmp_paths import child, descend  # noqa: E402

SLUG = "demo"
SECRET_NAME = "SKILLSYNC_TEST_K3_TOKEN"
VIEWS = ("signed", "anonymous", "tabs")


def secret_of_the_case() -> str:
    """Assembled at run time, so that no literal looks like a key to a secret scan."""
    return "".join(("Gt5r", "Nb8w", "Hd3z"))


def token_shape() -> str:
    return "".join(("gh", "p_", "a1B2c3D4e5F6" * 3))


def make_case_project(tmp: Path) -> Path:
    """The demo project with a secret of the environment and a text of the shape of a token in the chosen plan and in the log, and a prototype
    whose title holds the secret (two layers of the mask give the same for it)."""
    root = base.make_project(tmp)
    plan = descend(root, base.PLAN)
    text = plan.read_text(encoding="utf-8")
    for old, new in (("Reguły (czyste funkcje)", f"Reguły {secret_of_the_case()} i {token_shape()}"),
                     ("Opis celu z", f"Opis {secret_of_the_case()} celu {token_shape()} z")):
        if old not in text:
            raise AssertionError(f"the plan of the fixture has no text to replace: {old}")
        text = text.replace(old, new, 1)
    plan.write_text(text, encoding="utf-8")
    with descend(root, f"{base.RUN}/checkpoints.md").open("a", encoding="utf-8") as handle:
        handle.write(f"\n- 10:50 klucz {secret_of_the_case()} oraz {token_shape()}\n")
    prototype = descend(root, f"{engine.PROTOTYPES_DIR}/{SLUG}")
    prototype.mkdir(parents=True, exist_ok=True)
    descend(prototype, "prototype.json").write_text(json.dumps({"slug": SLUG, "title": f"Orchid {secret_of_the_case()} board"}) + "\n",
                                                    encoding="utf-8")
    descend(prototype, "index.html").write_text('<!doctype html><body><section class="screen" id="s1"><h2>x</h2></section></body>\n',
                                                encoding="utf-8")
    return root


@contextlib.contextmanager
def scope_with_no_secrets():
    """The mutant of the negative control: a real scope whose list is empty."""
    scope = common.secrets_scope()
    with mock.patch.object(common, "_environment_secrets", lambda: []):
        scope.__enter__()
    try:
        yield
    finally:
        scope.__exit__(None, None, None)


def serve_and_ask(variant: str, view: str, root: str, second: str, work: str) -> dict:
    """In the child process: the server over `root`, a cold `/api/status`, the warm-up (the list of plans, the flags of the tabs) and a warm one."""
    if variant == "without":
        srv.secrets_scope = contextlib.nullcontext
    elif variant == "empty":
        srv.secrets_scope = scope_with_no_secrets
    board = srv.Board(Path(root), poll=0.2, heartbeat=0.5, prototype_port=1, assets=base.ASSETS, descriptions=base.DESCRIPTIONS, approvals=True)
    kit = base.SessionKit(SimpleNamespace(tmp=Path(work)))
    server, port = base.bind_free(lambda number: srv.make_server(board, "127.0.0.1", number, proto_app=kit.app), base.free_port)
    kit.attach(server)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()
    tabs = server.RequestHandlerClass.tabs
    handler = server.RequestHandlerClass
    reads: list[int] = []
    counts: list[int] = []
    done = threading.Semaphore(0)
    read, serve = common._environment_secrets, handler.do_GET

    def recorded():
        reads.append(threading.get_ident())
        return read()

    def counted(one):
        start = len(reads)
        try:
            serve(one)
        finally:
            if one.path == "/api/status":
                counts.append(reads[start:].count(threading.get_ident()))
                done.release()

    try:
        session = kit.login(port)
        if view == "tabs":
            path = dashboard_worktrees.normalize_path(second)
            tabs.register(dashboard_worktrees.Entry(dashboard_worktrees.tab_id(path), path, "second", "worktree", False, False, None, None, None))
        headers = {} if view == "anonymous" else {"Cookie": session.pair}

        def ask(route):
            status, data, _headers = base.session_request(port, "GET", route, headers=headers)
            if status != 200:
                raise AssertionError((route, status, data))
            return data

        waiting = srv.Board.waiting_cached
        flags: list[bool] = []

        def counted_flags(*args, **kwargs):
            flags.append(True)
            return waiting(*args, **kwargs)

        with mock.patch.object(common, "_environment_secrets", recorded), mock.patch.object(handler, "do_GET", counted):
            answers = {"cold": ask("/api/status")}
            if not done.acquire(timeout=15):
                raise AssertionError("the cold request did not finish")
            ask("/api/plans")
            ask("/api/tabs")
            ask("/api/status")
            with mock.patch.object(srv.Board, "waiting_cached", counted_flags):
                tabs.refresh_waiting()   # the observer of a running server does this; the child starts none
            answers["warm"] = ask("/api/status")
            for _ in range(2):
                if not done.acquire(timeout=15):
                    raise AssertionError("a warm request did not finish")
        for data in answers.values():
            data.pop("generatedAt")
        text = json.dumps(answers, ensure_ascii=False, sort_keys=True).replace(f"127.0.0.1:{port}", "127.0.0.1:PORT")
        return {"answers": json.loads(text), "reads": counts, "flags": len(flags)}
    finally:
        board.stop.set()
        tabs.stop_all()
        server.shutdown()
        server.server_close()


class AnswerWithoutTheScopeIsTheSameTests(unittest.TestCase):
    def setUp(self) -> None:
        base.guard_real_state(self)
        environment = mock.patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        drop_environment_secrets()   # the child processes get this environment: a failure prints no real secret
        self.tmp = Path(tempfile.mkdtemp(prefix="status-scope-diff-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.root = make_case_project(self.tmp)
        self.second = base.make_project(child(self.tmp, "second"))

    def answers_of(self, variant: str, view: str) -> dict:
        work = child(self.tmp, f"{variant}-{view}")
        work.mkdir()
        environment = {**os.environ, SECRET_NAME: secret_of_the_case(), "PYTHONUTF8": "1"}
        run = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--serve", variant, view, str(self.root), str(self.second), str(work)],
                             capture_output=True, text=True, encoding="utf-8", env=environment, timeout=120)
        self.assertEqual(run.returncode, 0, run.stderr[-4000:])
        return json.loads(run.stdout.splitlines()[-1])

    def assert_the_case(self, view: str, answer: dict) -> None:
        """Control: the answer is the one of this view and holds the texts that the mask works on."""
        text = json.dumps(answer, ensure_ascii=False)
        self.assertNotIn(secret_of_the_case(), text)
        self.assertNotIn(token_shape(), text)
        self.assertEqual(self.step_title(answer), "Reguły [REDACTED] i [REDACTED]", "the secret and the token of the plan are in the answer, masked")
        self.assertEqual([item["text"] for item in answer["run"]["checkpoints"] if "klucz" in item["text"]], ["klucz [REDACTED] oraz [REDACTED]"],
                         "the secret and the token of the log are in the answer, masked")
        self.assertEqual("account" in answer["session"], view != "anonymous")
        self.assertEqual("worktrees" in answer, view == "tabs")
        title = next(row["title"] for row in answer["prototypes"] if row["slug"] == SLUG)
        self.assertEqual(title, "Orchid [REDACTED] board")

    @staticmethod
    def step_title(answer: dict) -> str:
        return next(step["title"] for phase in answer["progress"]["phases"] for step in phase["steps"] if step["id"] == "S2a")

    def test_cold_and_warm_answers_are_equal_with_and_without_the_scope(self) -> None:
        for view in VIEWS:
            with self.subTest(view=view):
                with_scope = self.answers_of("with", view)
                without = self.answers_of("without", view)
                self.assertEqual(with_scope["reads"], [1, 1, 1], "control: the scope is in force")
                self.assertTrue(all(count > 1 for count in without["reads"]) and len(without["reads"]) == 3,
                                f"control: the scope was replaced under the name the server uses: {without['reads']}")
                for found in (with_scope, without):
                    self.assertGreaterEqual(found["flags"], 1, "control: the flags of the tabs were computed before the warm request")
                for state in ("cold", "warm"):
                    self.assert_the_case(view, with_scope["answers"][state])
                    self.assertEqual(with_scope["answers"][state], without["answers"][state], f"{view}, {state}")

    def test_a_scope_with_an_empty_list_of_secrets_gives_another_answer(self) -> None:
        with_scope = self.answers_of("with", "signed")
        empty = self.answers_of("empty", "signed")
        for state in ("cold", "warm"):
            self.assertNotEqual(with_scope["answers"][state], empty["answers"][state], state)
            self.assertIn(secret_of_the_case(), self.step_title(empty["answers"][state]), "the secret of the environment in the plan is shown")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--serve"]:
        print(json.dumps(serve_and_ask(*sys.argv[2:7]), ensure_ascii=False))
    else:
        unittest.main()
