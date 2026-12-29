"""The log of the dashboard server process masks the environment secrets (CORE-2120-ROUTE-LOG-MASK), at each of its outlets: `log` of the server, the
log of the embedded prototype app and the warning of the start of `dashboard serve`:
python3 -m unittest tests.test_skillsync_dashboard_log_mask

The routes are asked of a test server (port from SKILLSYNC_TEST_DASHBOARD_PORTS). Stderr is redirected before anything that could keep the stream is
built, so a stream taken at the build and a stream taken at each write are both captured. An exception that leaves the handling of a request reaches
`handle_error` of the server: each class of HTTP server of the process is asked over a real socket (the TLS one without `enable_tls`, so that the
tests need neither `ssl` nor certificates: `handle_error` belongs to the server, not to the handshake).
"""
from __future__ import annotations

import contextlib
import io
import os
import socket
import socketserver
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from tests import test_skillsync_dashboard_server as base  # noqa: E402
from skillsync_workflow import common  # noqa: E402
from skillsync_workflow.dashboard import http as srv  # noqa: E402
from skillsync_workflow.dashboard import tls as dashboard_tls  # noqa: E402
from skillsync_workflow.dashboard import token as dashboard_token  # noqa: E402

SECRET_NAME = "SKILLSYNC_TEST_LOGMASK_TOKEN"   # a name that says it holds a secret
MASK = "[REDACTED]"


class SecretInTheEnvironment:
    """A mixin: a made-up secret in the environment for the time of one test."""

    def put_a_secret_in_the_environment(self) -> None:
        # assembled at run time, so that no literal looks like a key to a secret scan; no character that `repr` would escape
        self.secret = "".join(("rl", "mask", "-", "x7Q2", "nV9k"))
        patch = mock.patch.dict(os.environ, {SECRET_NAME: self.secret})
        patch.start()
        self.addCleanup(patch.stop)
        self.assertEqual(common.redact(f"a {self.secret} b"), f"a {MASK} b", "control: the variable counts as a secret")

    def failure(self, *_args, **_kwargs):
        raise RuntimeError(f"upstream refused {self.secret} here")

    def assert_logged_masked(self, output: str, line: str) -> None:
        self.assertIn(line, output, "control: the line was written to stderr")
        self.assertNotIn(self.secret, output, "the secret of the environment is in stderr")
        self.assertIn(MASK, output)


class RouteErrorLogTests(SecretInTheEnvironment, base.HttpCase):
    """The text of an exception of a route reaches the log of the server masked, and does not reach the answer at all."""

    def setUp(self) -> None:
        self.put_a_secret_in_the_environment()
        super().setUp()

    def failed_request(self, target, name: str, method: str, path: str, body: dict | None = None, headers: dict | None = None) -> str:
        """Stderr of one request during which `target.name` raises; the answer is 500 and holds no secret."""
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr), mock.patch.object(target, name, self.failure):
            status, data, _headers = base.session_request(self.port, method, path, body=body, headers=headers)
        self.assertEqual(status, 500, data)
        self.assertNotIn(self.secret, str(data))
        return stderr.getvalue()

    def test_a_failed_get_route_is_logged_masked(self) -> None:
        output = self.failed_request(srv.Board, "status", "GET", "/api/status")
        self.assert_logged_masked(output, "error /api/status:")

    def test_a_failed_session_route_is_logged_masked(self) -> None:
        output = self.failed_request(self.server.RequestHandlerClass, "_session_route", "GET", "/_api/v1/session")
        self.assert_logged_masked(output, "error /_api/v1/session:")

    def test_a_failed_write_route_is_logged_masked(self) -> None:
        body = {"kind": "spec", "path": base.SPEC, "sha": "0" * 40, "plan": base.PLAN}
        output = self.failed_request(srv.Board, "approve", "POST", "/api/approve", body=body, headers=self.OK)
        self.assert_logged_masked(output, "error /api/approve:")


class EmbeddedAppLogTests(SecretInTheEnvironment, base.ProjectCase):
    """The app of `build_proto_app` (the one the dashboard server embeds, with the log stream it is given there)."""

    def setUp(self) -> None:
        self.put_a_secret_in_the_environment()
        super().setUp()
        self.stderr = io.StringIO()
        redirect = contextlib.redirect_stderr(self.stderr)
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)

    def embedded_app(self, **options):
        app = srv.build_proto_app(self.root, {}, self.board, SimpleNamespace(**options))
        self.assertIsNotNone(app, "control: the server embeds a prototype app")
        return app

    def test_a_line_of_the_app_is_logged_masked(self) -> None:
        self.embedded_app().log(f"logout failed: {self.secret}")
        self.assert_logged_masked(self.stderr.getvalue(), "logout failed: ")

    def test_the_traceback_of_an_internal_error_is_logged_masked(self) -> None:
        # `--single-origin`: the server of the page hands the paths that are not its own to the dispatch of the prototype engine
        app = self.embedded_app(single_origin=True)
        server, port = base.bind_free(lambda number: srv.make_server(self.board, "127.0.0.1", number, proto_app=app), base.free_port)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 10)
        self.addCleanup(server.shutdown)
        with mock.patch.object(base.proto_server.PrototypeRequestHandler, "_static", self.failure):
            status, data, _headers = base.session_request(port, "GET", "/demo/index.html")
        self.assertEqual(status, 500, data)
        self.assertNotIn(self.secret, str(data))
        output = self.stderr.getvalue()
        self.assertIn("Traceback (most recent call last):", output, "control: the traceback of the internal error was written")
        self.assert_logged_masked(output, "RuntimeError: upstream refused ")

    def test_a_line_without_a_secret_is_written_unchanged(self) -> None:
        self.embedded_app().log("logout failed: disk is full")
        self.assertIn("logout failed: disk is full\n", self.stderr.getvalue())

    def test_without_a_stderr_the_app_logs_nothing_and_goes_on(self) -> None:
        # `pythonw` or no standard handles: the app given no stream at all writes nothing; the masked stream must not raise either
        app = self.embedded_app()
        with mock.patch.object(sys, "stderr", None):
            app.log(f"logout failed: {self.secret}")


class ServeStartWarningTests(SecretInTheEnvironment, base.ProjectCase):
    def setUp(self) -> None:
        self.put_a_secret_in_the_environment()
        super().setUp()

    def test_the_warning_of_the_start_is_printed_masked(self) -> None:
        # an exception that is not an unreadable directory: `plan_serve` says it on stderr and starts a separate server
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr), mock.patch.object(common, "read_project", self.failure):
            plan = dashboard_token.plan_serve(SimpleNamespace(path=str(self.root), language="en"))
        self.assertEqual((plan.mode, plan.kind), ("start", "standalone"))
        self.assert_logged_masked(stderr.getvalue(), "WARNING: dashboard serve: cannot determine the project server (RuntimeError: ")

    def test_the_warning_is_masked_before_its_cut(self) -> None:
        # the warning keeps 300 characters of the text of the error: a secret across that border must be masked whole first, not cut into a part
        # that no longer matches
        lead = "p" * (300 - 4)
        failure = RuntimeError(lead + self.secret)
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr), mock.patch.object(common, "read_project", side_effect=failure):
            dashboard_token.plan_serve(SimpleNamespace(path=str(self.root), language="en"))
        output = stderr.getvalue()
        self.assertIn(lead, output, "control: the text of the error was written up to the secret")
        self.assertNotIn(self.secret[:4], output.split(lead, 1)[1], "a cut part of the secret is in stderr")

    def test_the_warning_is_masked_before_its_lines_are_joined(self) -> None:
        # a secret that spans two lines: joined into one line first, it would no longer match the secret of the environment
        secret = "".join(("rl", "mask", "\n", "x7Q2", "nV9k"))
        with mock.patch.dict(os.environ, {SECRET_NAME: secret}):
            self.assertNotIn("x7Q2", common.redact(f"a {secret} b"), "control: a secret with a line break counts as a secret")
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr), mock.patch.object(common, "read_project", side_effect=RuntimeError(f"refused {secret} here")):
                dashboard_token.plan_serve(SimpleNamespace(path=str(self.root), language="en"))
        output = stderr.getvalue()
        self.assertIn("refused ", output, "control: the warning was written")
        self.assertNotIn("x7Q2", output, "a part of the secret is in stderr")

    def test_the_reason_of_a_refused_tab_is_masked_before_its_cut(self) -> None:
        # `check_tab` refuses the manifest of the main checkout: the start is standalone and the reason, cut to 200 characters, goes to the log
        lead = "p" * (200 - 4)
        refusal = ValueError(lead + self.secret)
        with mock.patch.object(common, "read_project", return_value=(self.root, {})), \
                mock.patch.object(dashboard_token.dashboard_worktrees, "project_identity", return_value=SimpleNamespace(common_dir=str(self.root))), \
                mock.patch.object(dashboard_token, "servers_for_project", return_value=[]), \
                mock.patch.object(dashboard_token, "check_tab", side_effect=refusal):
            plan = dashboard_token.plan_serve(SimpleNamespace(path=str(self.root), language="en"))
        reasons = [values["reason"] for key, values in plan.notes if key == "srv.serve.mainManifest"]
        self.assertEqual(len(reasons), 1, f"control: the refusal reached the note of the plan: {plan.notes}")
        self.assertIn(lead, reasons[0], "control: the reason carries the text of the refusal up to the secret")
        self.assertNotIn(self.secret[:4], reasons[0].split(lead, 1)[1], "a cut part of the secret is in the reason")

    def test_the_reason_of_an_unreadable_main_manifest_is_masked_before_its_cut(self) -> None:
        main = self.root / "main"
        main.mkdir()
        lead = "p" * (200 - 4)
        failure = RuntimeError(lead + self.secret)
        with mock.patch.object(common, "read_project", side_effect=failure), self.assertRaises(ValueError) as raised:
            dashboard_token._main_manifest(SimpleNamespace(main_path=str(main)), self.root, {})
        reason = str(raised.exception)
        self.assertIn(lead, reason, "control: the reason carries the text of the error up to the secret")
        self.assertNotIn(self.secret[:4], reason.split(lead, 1)[1], "a cut part of the secret is in the reason")


class ServerErrorLogTests(SecretInTheEnvironment, base.HttpCase):
    """An exception that leaves the handling of a request (past the `try` of the routes) is written by `handle_error` of the server, masked."""

    def setUp(self) -> None:
        self.put_a_secret_in_the_environment()
        super().setUp()

    def serve(self, make):
        """A server of `make(port)` on a port of the test pool, serving in a thread until the end of the test."""
        server, _port = base.bind_free(make, base.free_port)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 10)
        self.addCleanup(server.shutdown)
        return server

    def assert_escaped_exception_is_logged_masked(self, server) -> None:
        """One request whose handler raises outside every route; stderr is read after `handle_error` of the server has returned."""
        handled = threading.Event()
        handle_error = server.handle_error

        def handle_error_and_tell(request, client_address):
            try:
                handle_error(request, client_address)
            finally:
                handled.set()

        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr), mock.patch.object(server, "handle_error", handle_error_and_tell), \
                mock.patch.object(server.RequestHandlerClass, "handle_one_request", self.failure):
            # no byte is sent: the handler raises before it reads, and unread bytes would turn the close of the server into a reset
            with socket.create_connection(("127.0.0.1", server.server_address[1]), timeout=10):
                self.assertTrue(handled.wait(10), "control: the exception reached `handle_error` of the server")
        output = stderr.getvalue()
        self.assertIn("Traceback (most recent call last):", output, "control: the traceback of the escaped exception was written")
        self.assert_logged_masked(output, "RuntimeError: upstream refused ")

    def test_an_exception_past_the_routes_of_the_page_server_is_logged_masked(self) -> None:
        self.assert_escaped_exception_is_logged_masked(self.server)

    def test_an_exception_past_the_routes_of_the_tls_server_is_logged_masked(self) -> None:
        server = self.serve(lambda number: srv.make_server(self.board, "127.0.0.1", number, server_class=dashboard_tls.TlsServer))
        self.assertIsInstance(server, dashboard_tls.TlsServer, "control: the server under test is the TLS one")
        self.assert_escaped_exception_is_logged_masked(server)
        self.assertIsNot(dashboard_tls.TlsServer.handle_error, socketserver.BaseServer.handle_error,
                         "the TLS server writes the traceback the way of the stdlib, without the mask")

    def test_an_exception_past_the_routes_of_the_prototype_origin_is_logged_masked(self) -> None:
        server = self.serve(lambda number: srv.PrototypeOriginServer(("127.0.0.1", number), srv.ProtoOriginHandler, self.kit.app, origin_kind="proto"))
        self.assert_escaped_exception_is_logged_masked(server)


class PlainLogLineTests(unittest.TestCase):
    def test_a_line_without_a_secret_keeps_its_prefix_and_text(self) -> None:
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            srv.log("tab registry: unreadable, 3 tabs kept")
        self.assertRegex(stderr.getvalue(), r"\A\[dashboard \d\d:\d\d:\d\d\] tab registry: unreadable, 3 tabs kept\n\Z")


if __name__ == "__main__":
    unittest.main()
