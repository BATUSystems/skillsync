"""One `secrets_scope` per `/api/status` request of the dashboard server (CORE-2120-RMASK-S): the environment secrets are read once in the thread
that serves the request (K1), and a title of a prototype kept in the memory of the server is masked again for a reader without a session (K12).
The list and the memory of the scope belong to one request and one thread (K2, K5), are empty after it (K11), are not open while an answer is
written or in another route (K4), and one document is masked once per request (K6):
python3 -m unittest tests.test_skillsync_dashboard_request_scope

Every case goes through the real route of a test server (port from SKILLSYNC_TEST_DASHBOARD_PORTS). Only K2 (d), which is about a call of the
function that builds the answer, names that function.
"""
from __future__ import annotations

import contextvars
import http.client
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
from skillsync_workflow import common, dashboard_plan_sources as plan_sources, dashboard_worktrees, doctext, plan_docs  # noqa: E402
from skillsync_workflow.dashboard import core as engine  # noqa: E402
from skillsync_workflow.dashboard import http as srv  # noqa: E402
from skillsync_workflow.testing import test_events  # noqa: E402
from tmp_paths import child, descend  # noqa: E402

SLUG = "demo"
SECRET_NAME = "SKILLSYNC_TEST_K12_TOKEN"   # a name that says it holds a secret
OTHER_PLAN = "docs/plans/2025-11-01-szkic.md"   # not the plan the status shows without `?p=`


def drop_environment_secrets() -> None:
    """Removes from `os.environ` every variable the mask counts as a secret (the caller holds `mock.patch.dict(os.environ)`), so that a failing case
    never prints a real secret of the machine. Only a number is reported."""
    secrets = set(common._environment_secrets())
    for name in [name for name, value in os.environ.items() if value in secrets]:
        del os.environ[name]
    left = len(common._environment_secrets())
    if left:
        raise AssertionError(f"{left} secrets of the environment could not be removed")


class RequestScopeCase(base.HttpCase):
    """The server of `HttpCase` over the demo project with one prototype."""

    def setUp(self) -> None:
        environment = mock.patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        drop_environment_secrets()   # before the server starts: only the made-up secrets of a case are in the environment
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


STEP_TITLE = "Reguły (czyste funkcje)"   # the step S2a of the chosen plan: the plan is read at every request
SPLIT_NAME = "SKILLSYNC_TEST_K2_TOKEN"
LISTED_NAME = "SKILLSYNC_TEST_K2_PLAIN"   # no word of a secret in the name: a secret only when `redact.env` names it


def scope_is_open() -> bool:
    """A list of a `secrets_scope` is reachable from the context of the calling thread."""
    scope = common._SECRETS_SCOPE.get()
    return scope is not None and scope[1] is not None


class ScopeCase(RequestScopeCase):
    """Helpers of the cases about the life of the scope."""

    def setUp(self) -> None:
        super().setUp()
        os.environ.pop(SPLIT_NAME, None)
        os.environ.pop(LISTED_NAME, None)

    def stop_observer(self) -> None:
        """No other thread fills the memories of the server or reads documents while a case counts them."""
        self.board.stop.set()
        with self.board.cond:
            self.board.cond.notify_all()

    def edit(self, rel: str, old: str, new: str) -> None:
        path = descend(self.root, rel)
        text = path.read_text(encoding="utf-8")
        self.assertIn(old, text, "control: the fixture holds the text that the case replaces")
        path.write_text(text.replace(old, new, 1), encoding="utf-8")

    def step_title(self, data: dict) -> str:
        return next(step["title"] for phase in data["progress"]["phases"] for step in phase["steps"] if step["id"] == "S2a")

    def asked(self, path: str = "/api/status", signed: bool = True, headers: dict | None = None, expect: int = 200) -> dict:
        sent = {"Cookie": self.session.pair} if signed else {}
        sent.update(headers or {})
        status, data, _headers = base.session_request(self.port, "GET", path, headers=sent)
        self.assertEqual(status, expect, data)
        return data

    def served_event(self) -> threading.Event:
        """Set when the thread of a request has left `do_GET` (the answer reaches the client earlier)."""
        done = threading.Event()
        serve = self.handler.do_GET

        def finished(handler):
            try:
                serve(handler)
            finally:
                done.set()

        patch = mock.patch.object(self.handler, "do_GET", finished)
        patch.start()
        self.addCleanup(patch.stop)
        return done


class TwoRequestsAtOnceTests(ScopeCase):
    """K2 (a): two requests that are inside their scopes at the same time have a list and a memory each."""

    def test_a_poisoned_entry_of_one_request_does_not_reach_the_other(self) -> None:
        self.stop_observer()
        os.environ[SPLIT_NAME] = self.secret   # a list that is not empty: two empty tuples would be one object
        poison = "poisoned-entry-of-request-a"
        local = threading.local()
        serve, build = self.handler.do_GET, engine.build_status
        both = threading.Barrier(2, timeout=15)
        poisoned, b_answered = threading.Event(), threading.Event()
        scopes: dict = {}
        answers: dict = {}

        def named(handler):
            local.who = handler.headers.get("X-Case")
            serve(handler)

        def gated(*args, **kwargs):
            who = getattr(local, "who", None)
            if who is not None:
                scope = common._SECRETS_SCOPE.get()
                scopes[who] = (scope, scope[1], scope[2])   # the parts too: the list is emptied at the exit
                both.wait()   # outside every lock of the server: both requests are inside their scopes
                if who == "a":
                    scope[2][STEP_TITLE] = poison
                    poisoned.set()
                    if not b_answered.wait(20):
                        raise AssertionError("request b did not answer")
                elif not poisoned.wait(15):
                    raise AssertionError("request a did not poison its memory")
            return build(*args, **kwargs)

        def ask(who):
            answers[who] = base.session_request(self.port, "GET", "/api/status", headers={"Cookie": self.session.pair, "X-Case": who})

        with mock.patch.object(self.handler, "do_GET", named), mock.patch.object(engine, "build_status", gated):
            a = threading.Thread(target=ask, args=("a",))
            b = threading.Thread(target=ask, args=("b",))
            a.start()
            b.start()
            b.join(30)
            b_answered.set()
            a.join(30)
        self.assertEqual({who: found[0] for who, found in answers.items()}, {"a": 200, "b": 200}, answers)
        self.assertEqual(self.step_title(answers["a"][1]), poison, "control: request a answers from its memory, so the entry counts")
        self.assertEqual(self.step_title(answers["b"][1]), STEP_TITLE)
        self.assertNotIn(poison, json.dumps(answers["b"][1]))
        # `assertTrue` only: a failure must not print the list of secrets or the memory
        self.assertTrue(scopes["a"][0] is not scopes["b"][0], "one scope for two requests")
        self.assertTrue(scopes["a"][1] is not scopes["b"][1], "one list of secrets for two requests")
        self.assertTrue(scopes["a"][2] is not scopes["b"][2], "one memory of masked strings for two requests")


class FreshSecretsPerRequestTests(ScopeCase):
    """K2 (b): a field that is read from its file at every request follows the environment from one request to the next."""

    def follows(self, name: str) -> None:
        self.stop_observer()
        self.edit(base.PLAN, STEP_TITLE, f"Reguły {self.secret} koniec")
        self.assertIn(self.secret, self.step_title(self.asked()), "control: nothing to mask yet")
        os.environ[name] = self.secret
        added = self.asked()
        self.assertEqual(self.step_title(added), "Reguły [REDACTED] koniec", "a secret set after a request is masked in the next one")
        self.assertNotIn(self.secret, json.dumps(added))
        del os.environ[name]
        self.assertEqual(self.step_title(self.asked()), f"Reguły {self.secret} koniec", "a removed secret is no longer masked in the next request")

    def test_a_secret_named_by_its_variable(self) -> None:
        self.follows(SPLIT_NAME)

    def test_a_secret_named_by_redact_env(self) -> None:
        with mock.patch.object(common, "_configured_redact_env", lambda: {LISTED_NAME.casefold()}):
            self.follows(LISTED_NAME)


class SecretSetWhileTheAnswerIsBuiltTests(ScopeCase):
    """K2 (c): the request in flight may miss a secret set after it started (nothing is asserted about its answer); it leaves nothing behind that
    hides the secret from the next one, also in a field kept in memory under the digest of the secrets."""

    def other_titles(self, data: dict) -> list[str]:
        """The title of the plan that is not shown, from the header kept in memory: `plans[]` and the document browser."""
        rows = [row["title"] for row in data["plans"] if row["path"] == OTHER_PLAN]
        rows += [item["title"] for group in data["docs"] for item in group["items"] if item["path"] == OTHER_PLAN]
        self.assertEqual(len(rows), 2, data["docs"])
        return rows

    def test_the_next_request_masks_it_in_a_read_field_and_in_a_kept_field(self) -> None:
        self.stop_observer()
        head, tail = self.secret[:4], self.secret[4:]
        other = descend(self.root, OTHER_PLAN)
        # split by a mark of Markdown: the reader of documents joins it, the second layer over the finished answer does not
        other.write_text(f"# Szkic {head}**{tail} koniec\n" + other.read_text(encoding="utf-8").split("\n", 1)[1], encoding="utf-8")
        self.edit(base.PLAN, STEP_TITLE, f"Reguły {self.secret} koniec")
        settled = (mock.patch.object(plan_docs, "DOC_SETTLE_NS", 0), mock.patch.object(engine, "DOC_SETTLE_NS", 0))   # the headers are kept at once
        for patch in settled:
            patch.start()
            self.addCleanup(patch.stop)
        for title in self.other_titles(self.asked()):
            self.assertIn(tail, title, "control: nothing to mask yet")

        build = engine.build_status
        inside, release = threading.Event(), threading.Event()
        first: list = []

        def held(*args, **kwargs):
            if not first:
                first.append(True)
                inside.set()
                if not release.wait(15):
                    raise AssertionError("the request was not released")
            return build(*args, **kwargs)

        result: list = []
        with mock.patch.object(engine, "build_status", held):
            client = threading.Thread(target=lambda: result.append(base.session_request(self.port, "GET", "/api/status",
                                                                                        headers={"Cookie": self.session.pair})))
            client.start()
            self.assertTrue(inside.wait(15), "the request did not reach the builder")
            os.environ[SPLIT_NAME] = self.secret
            release.set()
            client.join(30)
        self.assertEqual(result[0][0], 200, result)

        after = self.asked()
        self.assertEqual(self.step_title(after), "Reguły [REDACTED] koniec")
        for title in self.other_titles(after):
            self.assertIn("[REDACTED]", title)
            self.assertNotIn(tail, title)

        read = plan_docs.read_masked
        paths: list[str] = []

        def recorded(path, *args, **kwargs):
            paths.append(Path(path).name)
            return read(path, *args, **kwargs)

        with mock.patch.object(plan_docs, "read_masked", recorded), mock.patch.object(engine, "read_masked", recorded):
            self.other_titles(self.asked())
        self.assertIn(Path(base.PLAN).name, paths, "control: the reads of this request are seen")
        self.assertNotIn(Path(OTHER_PLAN).name, paths, "control: the title of the other plan comes from the memory of the server")


class ScopeAfterAFailedBuildTests(ScopeCase):
    """K2 (d): the function that builds the answer raises; the same thread then reads the environment again."""

    def test_masking_secrets_after_the_call_reads_the_environment(self) -> None:
        build = engine.build_status
        answer = self.handler._status_answer
        read = common._environment_secrets
        reads: list[int] = []
        after: list = []
        done = threading.Event()

        def recorded():
            reads.append(threading.get_ident())
            return read()

        def failing(*args, **kwargs):
            build(*args, **kwargs)
            raise RuntimeError("the build of the case")

        def checked(handler, query):
            try:
                return answer(handler, query)
            finally:
                start = len(reads)
                common.masking_secrets()
                scope = common._SECRETS_SCOPE.get()
                after.append((reads[start:].count(threading.get_ident()), scope is None or scope[1] is None))
                done.set()

        with mock.patch.object(common, "_environment_secrets", recorded), mock.patch.object(engine, "build_status", failing), \
                mock.patch.object(self.handler, "_status_answer", checked):
            self.asked(expect=500)
            self.assertTrue(done.wait(15))
        self.assertEqual(after, [(1, True)])


class NoScopeOutsideTheBuildTests(ScopeCase):
    """K4: no list of a scope is open while an answer of `/api/status` is written, in the stream and in the other routes."""

    def setUp(self) -> None:
        super().setUp()
        self.written: list[tuple[str, int, bool]] = []   # `(path, code, a scope is open)` at every write of an answer
        write, event = self.handler._json, self.handler._sse

        def probed_json(handler, code, data):
            self.written.append((handler.path, code, scope_is_open()))
            return write(handler, code, data)

        def probed_sse(handler, name, data, retry=None):
            self.written.append((handler.path, 200, scope_is_open()))
            return event(handler, name, data, retry)

        for patch in (mock.patch.object(self.handler, "_json", probed_json), mock.patch.object(self.handler, "_sse", probed_sse)):
            patch.start()
            self.addCleanup(patch.stop)

    def probe(self, owner, name: str) -> list[bool]:
        """`owner.name`, a function that builds an answer, records at every call whether a scope is open."""
        original = getattr(owner, name)
        seen: list[bool] = []

        def probed(*args, **kwargs):
            seen.append(scope_is_open())
            return original(*args, **kwargs)

        patch = mock.patch.object(owner, name, probed)
        patch.start()
        self.addCleanup(patch.stop)
        return seen

    def assert_built_without_a_scope(self, seen: list[bool]) -> None:
        self.assertTrue(seen, "the function that builds the answer was not called")
        self.assertFalse(any(seen), "a scope was open while the answer was built")

    def assert_written_without_a_scope(self, path: str, code: int) -> None:
        self.assertEqual([row for row in self.written if row[0] == path], [(path, code, False)])

    def test_the_probe_sees_an_open_scope_while_the_status_is_built(self) -> None:
        build = engine.build_status
        seen: list[bool] = []

        def probed(*args, **kwargs):
            seen.append(scope_is_open())
            return build(*args, **kwargs)

        with mock.patch.object(engine, "build_status", probed):
            self.asked()
        self.assertEqual(seen, [True], "control of the probe: the answer is built inside a scope")

    def test_the_answer_of_the_status_is_written_after_the_scope(self) -> None:
        self.asked()
        self.assert_written_without_a_scope("/api/status", 200)

    def test_an_unknown_tab_is_written_after_the_scope(self) -> None:
        data = self.asked("/api/status?tab=nieznana", expect=404)
        self.assertEqual(data["code"], "unknownTab")
        self.assert_written_without_a_scope("/api/status?tab=nieznana", 404)

    def test_a_failed_build_is_written_after_the_scope(self) -> None:
        with mock.patch.object(engine, "build_status", side_effect=RuntimeError("the build of the case")):
            self.asked(expect=500)
        self.assert_written_without_a_scope("/api/status", 500)

    def test_the_stream_of_events_has_no_scope(self) -> None:
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        try:
            connection.request("GET", "/events", headers={"Host": f"127.0.0.1:{self.port}", "Cookie": self.session.pair})
            response = connection.getresponse()
            self.assertEqual(response.status, 200)
            seen = b""
            while b"event: ping" not in seen:   # the greeting and one event of the loop
                line = response.readline()
                self.assertTrue(line, seen)
                seen += line
        finally:
            connection.close()
        events = [row for row in self.written if row[0] == "/events"]
        self.assertGreaterEqual(len(events), 2, events)
        self.assertEqual({row[2] for row in events}, {False})

    def assert_route(self, path: str, code: int, owner, name: str, signed: bool = True) -> dict:
        seen = self.probe(owner, name)
        self.written.clear()
        data = self.asked(path, signed=signed, expect=code)
        self.assert_written_without_a_scope(path, code)
        self.assert_built_without_a_scope(seen)
        return data

    def test_the_document_route_has_no_scope(self) -> None:
        self.assert_route("/api/doc?path=" + base.PLAN, 200, srv.Board, "doc")

    def test_the_list_of_plans_has_no_scope(self) -> None:
        self.assert_route("/api/plans", 200, srv, "plans_response")

    def test_the_history_has_no_scope(self) -> None:
        self.assert_route("/api/history", 200, srv, "history_response")

    def test_the_document_of_a_plan_of_a_source_has_no_scope(self) -> None:
        repo = child(self.tmp, "ops-repo")
        plans = descend(repo, "docs/plans")
        plans.mkdir(parents=True)
        descend(plans, "2026-12-22-ops.md").write_text("# Plan: Ops\n\nStatus: draft\n\n## Progress\n- [ ] K1 krok\n", encoding="utf-8")
        found, _problems = plan_sources.plan_sources({"dashboard": {"plans": [str(repo)]}}, {"plans": {"roots": [str(self.tmp)]}})
        patch = mock.patch.object(srv, "plan_sources_of", lambda registry: (found, []))
        patch.start()
        self.addCleanup(patch.stop)
        self.tabs._plans_cache = None
        listed = self.asked("/api/plans")
        ident = next(item["id"] for item in listed["items"] if item.get("readOnly"))
        for signed in (True, False):
            with self.subTest(signed=signed):
                doc = self.assert_route(f"/api/plan-doc?p={ident}", 200, srv, "plan_document", signed)
                self.assertEqual(doc["title"], "Plan: Ops")

    def test_the_route_of_the_tests_of_a_run_has_no_scope(self) -> None:
        run = Path(base.RUN).name
        path, number = test_events.new_attempt(self.root, run, "F1.1")
        writer = test_events.EventWriter(path)
        writer.start(run=run, step="F1.1", stepSource="flag", command="tool", tool="unittest", pid=os.getpid())
        writer.test("mod::a", "a", "passed", group="mod")
        writer.close()
        for signed in (True, False):
            with self.subTest(signed=signed):
                body = self.assert_route(f"/api/tests?run={run}&step=F1.1&attempt={number}", 200, srv.dashboard_tests, "tests_response", signed)
                self.assertEqual(body["total"], 1)

    def test_a_post_route_has_no_scope(self) -> None:
        seen = self.probe(srv.Board, "status")   # `approve` of a plan builds the status to see what the page offers
        body = {"kind": "plan", "path": base.PLAN, "sha": "0" * 40}
        status, data, _headers = base.session_request(self.port, "POST", "/api/approve", body, headers=self.session.headers(self.port))
        self.assertEqual(status, 409, data)   # past the gate of the consent: refused by `Board.approve`, after it built the status
        self.assert_written_without_a_scope("/api/approve", 409)
        self.assert_built_without_a_scope(seen)


class BackgroundThreadTests(ScopeCase):
    """K5: the thread `plans-refresh` that a request starts uses neither the list nor the memory of the scope of that request, also when it gets a
    copy of its context (`-X thread_inherit_context`)."""

    def setUp(self) -> None:
        super().setUp()
        self.stop_observer()
        second = base.make_project(child(self.tmp, "second"))
        path = dashboard_worktrees.normalize_path(str(second))
        self.tabs.register(dashboard_worktrees.Entry(dashboard_worktrees.tab_id(path), path, "second", "worktree", False, False, None, None, None))
        self.addCleanup(self.tabs.stop_all)

    def run_refresh(self, inherit: bool) -> None:
        reads: list[int] = []
        read, links, state = common._environment_secrets, srv.plans_links, srv.plans_state
        refreshed, served = threading.Event(), self.served_event()
        found: dict = {}
        marker = "probe of the refresh thread"

        def recorded():
            reads.append(threading.get_ident())
            return read()

        def reads_of(call) -> tuple[int, object]:
            start = len(reads)
            value = call()
            return reads[start:].count(threading.get_ident()), value

        def refresh_state(registry):
            if threading.current_thread().name == "plans-refresh" and not refreshed.is_set():
                try:
                    scope = common._SECRETS_SCOPE.get()
                    found["inherited"] = scope is found["list"]
                    count, secrets = reads_of(common.masking_secrets)
                    common.redact(marker)
                    found["thread"] = (count, self.secret in secrets, secrets is found["secrets"], marker in found["memory"])
                    found["context"] = contextvars.copy_context()
                finally:
                    refreshed.set()
            return state(registry)

        def held_links(registry):
            scope = common._SECRETS_SCOPE.get()
            found.update(list=scope, secrets=scope[1], memory=scope[2])
            found["own"] = reads_of(common.masking_secrets)[0]
            os.environ[SPLIT_NAME] = self.secret   # set after the scope of the request was opened: only a fresh read sees it
            result = links(registry)   # starts `plans-refresh`
            found["waited"] = refreshed.wait(15)   # the scope of the request is still open while the thread looks
            return result

        class Inheriting:
            """`threading` of the server module: `plans-refresh` runs in a copy of the context of the thread that starts it."""

            def __getattr__(self, name):
                return getattr(threading, name)

            @staticmethod
            def Thread(*args, **kwargs):
                if kwargs.get("name") == "plans-refresh":
                    context, work = contextvars.copy_context(), kwargs["target"]
                    kwargs["target"] = lambda: context.run(work)
                return threading.Thread(*args, **kwargs)

        self.tabs._plans_cache = None
        with mock.patch.object(common, "_environment_secrets", recorded), mock.patch.object(srv, "plans_links", held_links), \
                mock.patch.object(srv, "plans_state", refresh_state), mock.patch.object(srv, "threading", Inheriting() if inherit else threading):
            self.asked()
            self.assertTrue(served.wait(15))
            self.assertTrue(found.get("waited"), "the refresh thread did not run")
            # the thread ends before the patches are removed
            self.assertTrue(self.tabs._plans_refreshing.acquire(timeout=15), "the refresh thread did not finish")
            self.tabs._plans_refreshing.release()
            self.assertEqual(found["own"], 0, "control: the thread of the request uses the list of its scope")
            if inherit:
                self.assertTrue(found["inherited"], "control: the thread got the list of the request with the context")
            self.assertEqual(found["thread"], (1, True, False, False),
                             "(reads, sees the new secret, has the list of the request, wrote into its memory)")
            if inherit:
                scope = found["context"].run(common._SECRETS_SCOPE.get)
                self.assertTrue(scope is found["list"], "the copy does not see the list of the request")
                self.assertTrue(scope[1] is None and scope[2] is None, "the list of the scope or its memory is kept after the request")
                self.assertEqual(found["context"].run(reads_of, common.masking_secrets)[0], 1, "the copy reads the environment again")

    def test_a_thread_of_the_server_reads_the_environment_itself(self) -> None:
        self.run_refresh(inherit=False)

    def test_a_thread_with_a_copy_of_the_context_reads_the_environment_itself(self) -> None:
        self.run_refresh(inherit=True)


class OneMaskPerDocumentAndRequestTests(ScopeCase):
    """K6: the memory of the scope lives in one request: the chosen plan is masked once in it and again in the next one."""

    MARKER = "wypełniacz dużego dokumentu"

    def setUp(self) -> None:
        super().setUp()
        self.stop_observer()
        for module in (plan_docs, engine):   # no header is ever kept: both reads of the plan happen however slow the machine is
            patch = mock.patch.object(module, "DOC_SETTLE_NS", 10 ** 18)
            patch.start()
            self.addCleanup(patch.stop)
        self.edit(base.PLAN, STEP_TITLE, f"Reguły {self.secret} koniec")
        with descend(self.root, base.PLAN).open("a", encoding="utf-8") as handle:
            handle.write("\n## Aneks\n\n" + "".join(f"{self.MARKER} {number}\n" for number in range(400)))

    def one_request(self) -> tuple[int, int, str]:
        """`(calls of the reader of documents with the big plan, passes of `_mask_text` over it, the step title)` of one request."""
        local = threading.local()
        serve, mask, source = self.handler.do_GET, common._mask_text, doctext.redact_markdown_source
        counts = {"read": 0, "mask": 0}

        def big(text) -> bool:
            return len(text) > 12000 and self.MARKER in text   # the whole plan, not the window of 8192 characters its status is read from

        def marked(handler):
            local.request = True
            serve(handler)

        def counted_mask(text, secrets):
            if getattr(local, "request", False) and big(text):
                counts["mask"] += 1
            return mask(text, secrets)

        def counted_source(text):
            if getattr(local, "request", False) and big(text):
                counts["read"] += 1
            return source(text)

        with mock.patch.object(self.handler, "do_GET", marked), mock.patch.object(common, "_mask_text", counted_mask), \
                mock.patch.object(doctext, "redact_markdown_source", counted_source):
            data = self.asked()
        return counts["read"], counts["mask"], self.step_title(data)

    def test_the_plan_is_masked_once_in_a_request_and_again_in_the_next(self) -> None:
        for number, title in ((1, f"Reguły {self.secret} koniec"), (2, f"Reguły {self.secret} koniec"), (3, "Reguły [REDACTED] koniec")):
            with self.subTest(request=number):
                if number == 3:
                    os.environ[SPLIT_NAME] = self.secret
                read, masked, shown = self.one_request()
                self.assertGreaterEqual(read, 2, "control: the plan goes through the reader of documents at least twice in one request")
                self.assertEqual(masked, 1)
                self.assertEqual(shown, title)


class EmptyScopeAfterTheRequestTests(ScopeCase):
    """K11: after the request the list of its scope holds neither secrets nor masked strings, also when the build or a later layer raises."""

    def check(self, module, name: str, *, fails: bool, signed: bool = True) -> None:
        original = getattr(module, name)
        kept: list = []
        served = self.served_event()

        def capturing(*args, **kwargs):
            if not kept:
                scope = common._SECRETS_SCOPE.get()
                kept.append((contextvars.copy_context(), scope, scope is not None and scope[1] is not None and isinstance(scope[2], dict)))
            if fails:
                raise RuntimeError("the failure of the case")
            return original(*args, **kwargs)

        with mock.patch.object(module, name, capturing):
            self.asked(signed=signed, expect=500 if fails else 200)
        self.assertTrue(served.wait(15))
        self.assertEqual(len(kept), 1, "the function of the case was not reached")
        context, scope, was_open = kept[0]
        self.assertTrue(was_open, "control: the scope was open inside the request")
        self.assertTrue(context.run(common._SECRETS_SCOPE.get) is scope, "the copy does not see the list of the request")
        self.assertTrue(scope[1] is None and scope[2] is None, "the list of the scope or its memory is kept after the request")

    def test_after_an_answer(self) -> None:
        self.check(engine, "finalize_show", fails=False)

    def test_after_a_failed_build(self) -> None:
        self.check(engine, "build_status", fails=True)

    def test_after_a_failure_of_the_public_answer(self) -> None:
        self.check(srv, "public_status", fails=True, signed=False)

    def test_after_a_failure_of_the_second_layer(self) -> None:
        self.check(engine, "finalize_show", fails=True)


if __name__ == "__main__":
    unittest.main()
