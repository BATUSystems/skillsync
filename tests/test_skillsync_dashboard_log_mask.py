"""The log of the dashboard server process masks the environment secrets (CORE-2120-ROUTE-LOG-MASK), at each of its outlets: `log` of the server, the
log of the embedded prototype app and the warning of the start of `dashboard serve`:
python3 -m unittest tests.test_skillsync_dashboard_log_mask

The routes are asked of a test server (port from SKILLSYNC_TEST_DASHBOARD_PORTS). Stderr is redirected before anything that could keep the stream is
built, so a stream taken at the build and a stream taken at each write are both captured.
"""
from __future__ import annotations

import contextlib
import io
import os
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


class PlainLogLineTests(unittest.TestCase):
    def test_a_line_without_a_secret_keeps_its_prefix_and_text(self) -> None:
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            srv.log("tab registry: unreadable, 3 tabs kept")
        self.assertRegex(stderr.getvalue(), r"\A\[dashboard \d\d:\d\d:\d\d\] tab registry: unreadable, 3 tabs kept\n\Z")


if __name__ == "__main__":
    unittest.main()
