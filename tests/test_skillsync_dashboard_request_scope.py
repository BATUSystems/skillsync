"""One `secrets_scope` per `/api/status` request of the dashboard server (CORE-2120-RMASK-S): the environment secrets are read once in the thread
that serves the request (K1), and a title of a prototype kept in the memory of the server is masked again for a reader without a session (K12):
python3 -m unittest tests.test_skillsync_dashboard_request_scope

Every case goes through the real route of a test server (port from SKILLSYNC_TEST_DASHBOARD_PORTS); nothing here names the function that opens the scope.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from tests import test_skillsync_dashboard_server as base  # noqa: E402
from skillsync_workflow import common, dashboard_worktrees  # noqa: E402
from skillsync_workflow.dashboard import core as engine  # noqa: E402
from skillsync_workflow.dashboard import http as srv  # noqa: E402
from tmp_paths import child, descend  # noqa: E402

SLUG = "demo"
SECRET_NAME = "SKILLSYNC_TEST_K12_TOKEN"   # a name that says it holds a secret
OTHER_PLAN = "docs/plans/2025-11-01-szkic.md"   # not the plan the status shows without `?p=`


class RequestScopeCase(base.HttpCase):
    """The server of `HttpCase` over the demo project with one prototype."""

    def setUp(self) -> None:
        # assembled at run time, so that no literal looks like a key to a secret scan
        self.secret = "".join(("Vq7m", "Xk2p", "Lw9t"))
        super().setUp()
        self.title = f"Orchid {self.secret} board"
        prototype = descend(self.root, f"{engine.PROTOTYPES_DIR}/{SLUG}")
        prototype.mkdir(parents=True, exist_ok=True)
        descend(prototype, "prototype.json").write_text(json.dumps({"slug": SLUG, "title": self.title}) + "\n", encoding="utf-8")
        descend(prototype, "index.html").write_text('<!doctype html><body><section class="screen" id="s1"><h2>x</h2></section></body>\n',
                                                    encoding="utf-8")
        self.handler = self.server.RequestHandlerClass
        self.tabs = self.handler.tabs

    def ask(self, path: str = "/api/status", method: str = "GET", signed: bool = True) -> tuple[int, dict]:
        headers = {"Cookie": self.session.pair} if signed else {}
        status, data, _headers = base.session_request(self.port, method, path, headers=headers)
        return status, data

    def title_of(self, data: dict) -> str:
        return next(row["title"] for row in data["prototypes"] if row["slug"] == SLUG)


class OneEnvironmentReadPerRequestTests(RequestScopeCase):
    """K1: the reads of the environment secrets in the thread that serves one `/api/status`. Reads of other threads (the observer, `plans-refresh`)
    are not counted."""

    def reads_of_one_request(self, path: str = "/api/status", method: str = "GET", signed: bool = True) -> tuple[int, dict]:
        readers: list[int] = []
        served: list[int] = []
        done = threading.Event()
        read = common._environment_secrets
        serve = self.handler.do_GET

        def recorded_read():
            readers.append(threading.get_ident())
            return read()

        def counted(handler):
            start = len(readers)   # a thread ident may be reused: only the reads made while this request is served count
            try:
                serve(handler)
            finally:
                if handler.path == path:
                    served.append(readers[start:].count(threading.get_ident()))
                    done.set()

        with mock.patch.object(common, "_environment_secrets", recorded_read), mock.patch.object(self.handler, "do_GET", counted):
            status, data = self.ask(path, method, signed)
            self.assertTrue(done.wait(15), "the request thread did not finish")   # the answer reaches the client before `do_GET` returns
        self.assertEqual(status, 200, data)
        self.assertEqual(len(served), 1, served)
        return served[0], data

    def assert_one_read(self, count: int) -> None:
        self.assertEqual(count, 1, f"{count} reads of the environment secrets in the thread of one /api/status")

    def test_a_signed_in_request_reads_the_environment_once(self) -> None:
        count, data = self.reads_of_one_request()
        self.assertIn("account", data["session"], "control: the answer of a signed-in reader")
        self.assertEqual(data["plan"]["path"], base.PLAN)
        self.assert_one_read(count)

    def test_a_request_without_a_session_reads_the_environment_once(self) -> None:
        count, data = self.reads_of_one_request(signed=False)
        self.assertEqual(data["project"]["path"], data["project"]["name"], "control: the public answer")
        self.assertEqual(self.title_of(data), self.title, "control: the title of the prototype goes through the public path")
        self.assert_one_read(count)

    def test_a_server_with_several_tabs_reads_the_environment_once(self) -> None:
        second = base.make_project(child(self.tmp, "second"))
        path = dashboard_worktrees.normalize_path(str(second))
        self.tabs.register(dashboard_worktrees.Entry(dashboard_worktrees.tab_id(path), path, "second", "worktree", False, False, None, None, None))
        self.addCleanup(self.tabs.stop_all)
        count, data = self.reads_of_one_request()
        self.assertEqual(len(data["worktrees"]), 2, "control: the branch of a server with several tabs")
        self.assert_one_read(count)

    def test_the_address_of_a_plan_with_a_cold_list_of_plans_reads_the_environment_once(self) -> None:
        status, listed = self.ask("/api/plans")
        self.assertEqual(status, 200, listed)
        wanted = next(item["id"] for item in listed["items"] if item["path"] == OTHER_PLAN)
        self.tabs._plans_cache = None   # cold again: the request itself has to build the list
        count, data = self.reads_of_one_request(f"/api/status?p={wanted}")
        self.assertEqual(data["plan"]["path"], OTHER_PLAN, "control: `?p=` was resolved")
        self.assertIsNotNone(self.tabs._plans_cache, "control: the list was built")
        self.assert_one_read(count)

    def test_a_head_request_reads_the_environment_once(self) -> None:
        count, data = self.reads_of_one_request(method="HEAD")
        self.assertEqual(data, {}, "control: HEAD has no body")
        self.assert_one_read(count)


class KeptPrototypeTitleTests(RequestScopeCase):
    """K12: the title is in the memory of the server from before the secret was set; the next request masks it all the same."""

    def title_after_the_secret_is_set(self, signed: bool) -> tuple[str, str]:
        """`(title of the answer, the answer as text)` of the second request: the first one filled the memory of the titles."""
        overview = mock.patch.object(engine, "prototype_overview", wraps=engine.prototype_overview)
        kept = mock.patch.object(srv, "PROTO_CACHE_S", 3600)   # the window of the memory must not close on a slow machine
        with mock.patch.dict(os.environ), overview as read, kept:
            os.environ.pop(SECRET_NAME, None)
            status, before = self.ask(signed=signed)
            self.assertEqual(status, 200, before)
            self.assertEqual(self.title_of(before), self.title, "control: nothing to mask yet")
            filled = read.call_count
            self.assertGreater(filled, 0, "control: the first answer read the titles of the prototypes")
            os.environ[SECRET_NAME] = self.secret
            status, after = self.ask(signed=signed)
            self.assertEqual(status, 200, after)
            self.assertEqual("account" in after["session"], signed, "control: the reader this case is about")
            self.assertEqual(read.call_count, filled, "control: the second answer used the title kept in memory")
            self.masked = common.redact(self.title)
            self.assertNotIn(self.secret, self.masked, "control: the variable counts as a secret")
        return self.title_of(after), json.dumps(after)

    def test_a_reader_without_a_session_gets_the_kept_title_masked(self) -> None:
        title, answer = self.title_after_the_secret_is_set(signed=False)
        self.assertEqual(title, self.masked)
        self.assertNotIn(self.secret, answer)

    def test_a_signed_in_reader_gets_the_kept_title_masked(self) -> None:
        title, answer = self.title_after_the_secret_is_set(signed=True)
        self.assertEqual(title, self.masked)
        self.assertNotIn(self.secret, answer)


if __name__ == "__main__":
    unittest.main()
