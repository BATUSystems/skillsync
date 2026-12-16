"""Pairing of the owner's browser (CORE-NOPASS, step A1b): `skillsync identity pair`, `GET|POST /_identity/pair` and `POST /_identity/session`.

The routes exist only on a socket of the page that carries sessions (never the read socket, never the origin of the prototypes), never with
`--single-origin`, only under `Host` `skillsync.localhost:<port of the socket>` and only in the context `local` (a loopback peer, no header of an
intermediary). The session route also needs `Origin` equal to `Host`, `Sec-Fetch-Site: same-origin`, `X-Status-Board: 1`, JSON and the owner
credential; it makes an identity session (step A2a, `test_skillsync_identity_sessions`). Every refusal has a control: the same token
works afterwards, so the refusal came from the checked condition and the token was not used up.

Real `skillsync dashboard serve` processes and plain HTTP (`unified_helpers`), plus unit tests of the store, the CLI report and the name.
Run: `PYTHONPATH=.:tests SKILLSYNC_TEST_DASHBOARD_PORTS=<pool> python3 -m unittest tests.test_skillsync_identity_pairing`.
"""
from __future__ import annotations

import base64
import email.message
import hashlib
import http.client
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
for _entry in (str(ROOT), str(HERE)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from serve_start import state_files  # noqa: E402
from unified_helpers import CLI, Reply, UnifiedCase, free_port, http_request  # noqa: E402

from skillsync_workflow import dashboard_http as dh  # noqa: E402
from skillsync_workflow import dashboard_ports as ports  # noqa: E402
from skillsync_workflow import identity  # noqa: E402
from skillsync_workflow import prototype_server as ps  # noqa: E402

NAME = "skillsync.localhost"
SERVER_ID = "0123456789abcdef"
OTHER_ID = "fedcba9876543210"
POSIX = os.name != "nt"


class Clock:
    def __init__(self, now=1_800_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


def ipv6_loopback() -> bool:
    if not socket.has_ipv6:
        return False
    try:
        with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as probe:
            probe.bind(("::1", 0))
        return True
    except OSError:
        return False


def headers_of(**values) -> email.message.Message:
    message = email.message.Message()
    for key, value in values.items():
        message[key.replace("_", "-")] = value
    return message


# --------------------------------------------------------------------------- the name and the lists of `Host`

class IdentityName(unittest.TestCase):
    def test_exactly_the_identity_name_is_a_loopback_host(self):
        for value in (NAME, f"{NAME}:5160", "Skillsync.Localhost:5160", f" {NAME}:80 "):
            with self.subTest(value=value):
                self.assertTrue(ps.link_is_loopback_host_header([value]))
        for value in (f"a.{NAME}:5160", f"{NAME}.:5160", f"x{NAME}:5160", f"{NAME}.example.org", f"[{NAME}]:5160", f"{NAME}:51x0",
                      f"{NAME}:5160/x", f"user@{NAME}:5160", "other.localhost:5160", "localhost.:5160"):
            with self.subTest(value=value):
                self.assertFalse(ps.link_is_loopback_host_header([value]))
        self.assertFalse(ps.link_is_loopback_host_header([f"{NAME}:5160", f"{NAME}:5160"]), "two Host headers")
        for value in ("localhost:5160", "127.0.0.1:5160", "[::1]:5160"):   # unchanged
            self.assertTrue(ps.link_is_loopback_host_header([value]), value)

    def test_the_name_is_on_the_host_list_but_never_an_address_to_bind(self):
        self.assertIn(NAME, dh.LOOPBACK_HOSTS)
        self.assertNotIn(NAME, ports.LOOPBACK_NAMES)
        self.assertEqual(ports.LOOPBACK_NAMES, frozenset({"127.0.0.1", "localhost", "::1"}))
        self.assertIn("_identity", dh._ROUTE_ROOTS)
        self.assertEqual(dh._hide_quoted("/_identity/pair"), "/_identity/pair", "a route of the server is no path of the machine")

    def test_a_prototype_origin_under_the_identity_name_of_the_page_is_refused(self):
        with self.assertRaises(ValueError):
            dh._check_distinct_origins(None, f"http://{NAME}:5160", (5160,), 5162, "en")
        dh._check_distinct_origins(None, f"http://{NAME}:5162", (5160,), 5162, "en")   # control: another port is another origin

    def test_origins_take_the_identity_name_as_direct_and_never_redirect_it(self):
        origins = ports.Origins("https://status.example.test", None, (5160,), 5162)
        handler = SimpleNamespace(headers=headers_of(Host=f"{NAME}:5160"), _origin_kind=lambda: "page")
        self.assertTrue(origins.direct(handler))
        self.assertIsNone(origins.redirect(handler))
        self.assertEqual(origins.page(handler), f"http://{NAME}:5160")
        self.assertEqual(origins.prototype(handler), f"http://{NAME}:5162")
        variant = SimpleNamespace(headers=headers_of(Host=f"a.{NAME}:5160"), _origin_kind=lambda: "page")   # control
        self.assertFalse(origins.direct(variant))
        self.assertEqual(origins.redirect(variant), "https://status.example.test")
        proxied = SimpleNamespace(headers=headers_of(Host=f"{NAME}:5160", X_Forwarded_For="203.0.113.9"), _origin_kind=lambda: "page")
        self.assertFalse(origins.direct(proxied))


# --------------------------------------------------------------------------- the one-time tokens of the store

class TokenStore(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="skillsync-identity-pair-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.dir = self.tmp / "config" / "identity"
        self.clock = Clock()
        self.store = identity.IdentityStore(self.dir, clock=self.clock)

    def test_a_token_is_used_once_and_only_its_digest_is_written(self):
        token, expires = self.store.issue_pair_token(SERVER_ID)
        self.assertEqual(expires, self.clock.now + identity.PAIR_TTL)
        text = (self.dir / identity.TOKENS_FILE).read_text(encoding="utf-8")
        self.assertNotIn(token, text)
        self.assertIn(hashlib.sha256(token.encode("ascii")).hexdigest(), text)
        if POSIX:
            self.assertEqual((self.dir / identity.TOKENS_FILE).stat().st_mode & 0o777, 0o600)
        self.assertTrue(self.store.consume_pair_token(token, SERVER_ID))
        self.assertFalse(self.store.consume_pair_token(token, SERVER_ID), "a token is used once")

    def test_a_token_of_another_server_is_refused_and_stays(self):
        token, _ = self.store.issue_pair_token(OTHER_ID)
        self.assertFalse(self.store.consume_pair_token(token, SERVER_ID))
        self.assertTrue(self.store.consume_pair_token(token, OTHER_ID), "control: it was not used up")

    def test_an_expired_token_is_refused_and_removed(self):
        token, _ = self.store.issue_pair_token(SERVER_ID)
        self.clock.now += identity.PAIR_TTL + 1
        self.assertFalse(self.store.consume_pair_token(token, SERVER_ID))
        self.clock.now -= identity.PAIR_TTL + 1
        self.assertFalse(self.store.consume_pair_token(token, SERVER_ID), "the expired token was removed")

    def test_a_token_too_far_in_the_future_is_refused(self):
        token, _ = self.store.issue_pair_token(SERVER_ID)
        self.clock.now -= 3600   # the clock went back (or the file was edited): longer than `PAIR_TTL` ahead
        self.assertFalse(self.store.consume_pair_token(token, SERVER_ID))

    def test_the_life_of_a_token_is_capped(self):
        _token, expires = self.store.issue_pair_token(SERVER_ID, ttl=3600)
        self.assertEqual(expires, self.clock.now + identity.PAIR_TTL)

    def test_malformed_tokens_and_server_ids(self):
        token, _ = self.store.issue_pair_token(SERVER_ID)
        for value in (None, "", token + "x", token[:-1], token.upper() if token.upper() != token else token + "!", 42):
            self.assertFalse(self.store.consume_pair_token(value, SERVER_ID), value)
        with self.assertRaises(identity.IdentityError):
            self.store.issue_pair_token("not-a-server-id")
        self.assertTrue(self.store.consume_pair_token(token, SERVER_ID))

    def test_pending_tokens_are_limited(self):
        for _ in range(identity.MAX_PENDING_TOKENS):
            self.store.issue_pair_token(SERVER_ID)
        with self.assertRaises(identity.IdentityError) as caught:
            self.store.issue_pair_token(SERVER_ID)
        self.assertEqual(caught.exception.code, "too-many-tokens")
        self.clock.now += identity.PAIR_TTL + 1   # expired ones make room
        self.store.issue_pair_token(SERVER_ID)

    def test_unpair_removes_the_pending_tokens(self):
        token, _ = self.store.issue_pair_token(SERVER_ID)
        self.store.add_pairing()
        self.assertEqual(self.store.unpair(), 1)
        self.assertFalse((self.dir / identity.TOKENS_FILE).exists())
        self.assertFalse(self.store.consume_pair_token(token, SERVER_ID))

    def test_a_damaged_tokens_file_takes_no_token_and_is_replaced_on_the_next_issue(self):
        token, _ = self.store.issue_pair_token(SERVER_ID)
        path = self.dir / identity.TOKENS_FILE
        path.write_text("{not json", encoding="utf-8")
        if POSIX:
            os.chmod(path, 0o600)
        self.assertFalse(self.store.consume_pair_token(token, SERVER_ID))
        fresh, _ = self.store.issue_pair_token(SERVER_ID)
        self.assertTrue(self.store.consume_pair_token(fresh, SERVER_ID))

    @unittest.skipUnless(POSIX, "mode bits")
    def test_a_tokens_file_open_to_others_takes_no_token_and_blocks_issuing(self):
        token, _ = self.store.issue_pair_token(SERVER_ID)
        os.chmod(self.dir / identity.TOKENS_FILE, 0o644)
        self.assertFalse(self.store.consume_pair_token(token, SERVER_ID))
        with self.assertRaises(identity.IdentityError) as caught:
            self.store.issue_pair_token(SERVER_ID)
        self.assertEqual(caught.exception.code, "store-unsafe")

    def test_a_damaged_pairings_file_blocks_issuing(self):
        self.store.ensure()
        path = self.dir / identity.PAIRINGS_FILE
        path.write_text("[]", encoding="utf-8")
        if POSIX:
            os.chmod(path, 0o600)
        with self.assertRaises(identity.IdentityError) as caught:
            self.store.issue_pair_token(SERVER_ID)
        self.assertEqual(caught.exception.code, "store-damaged")

    def test_the_audit_holds_no_token(self):
        token, _ = self.store.issue_pair_token(SERVER_ID)
        self.assertTrue(self.store.audit("identity_paired", pairing="abc", source="127.0.0.1"))
        text = (self.dir / "audit.jsonl").read_text(encoding="utf-8")
        self.assertIn("identity_paired", text)
        self.assertIn('"pairing": "abc"', text, "positive control: the fields of the event are written")
        self.assertNotIn(token, text)


class Limiter(unittest.TestCase):
    def test_the_limit_holds_for_the_window_and_a_pairing_resets_it(self):
        clock = Clock(100.0)
        limiter = identity.PairLimiter(limit=3, window=60, clock=clock)
        self.assertEqual([limiter.fail() for _ in range(3)], [False, False, True])
        self.assertTrue(limiter.blocked())
        clock.now += 61
        self.assertFalse(limiter.blocked())
        limiter.fail()
        limiter.reset()
        self.assertFalse(limiter.blocked())

    def test_a_locked_window_is_audited_once_with_the_suppressed_count(self):
        clock = Clock(100.0)
        limiter = identity.PairLimiter(limit=1, window=60, clock=clock)
        limiter.fail()
        self.assertEqual([limiter.note_blocked() for _ in range(4)], [(True, 0), (False, 0), (False, 0), (False, 0)])
        clock.now += 61
        self.assertEqual(limiter.note_blocked(), (True, 3))

    def test_a_wrong_token_past_the_limit_is_not_counted(self):
        limiter = identity.PairLimiter(limit=2, window=60)
        self.assertEqual([limiter.fail() for _ in range(4)], [False, True, None, None])


# --------------------------------------------------------------------------- the report of `skillsync identity pair`

class Terminal:
    def __init__(self, tty=True):
        self.tty = tty

    def isatty(self):
        return self.tty


class PairReport(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="skillsync-identity-report-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.store = identity.IdentityStore(self.tmp / "identity")
        self.found = [{"port": 5160, "serverId": SERVER_ID, "identityIpv6": True}]   # a page that holds [::1] (A2b)
        self.answers = {"127.0.0.1": ("answer", SERVER_ID), "::1": ("free", None)}

    def report(self, tty=True, port=None):
        return identity.pair_report(port=port, stdin=Terminal(tty), store=self.store, servers=lambda _port: list(self.found),
                                    probe=lambda address, _port: self.answers[address])

    def test_a_terminal_is_required(self):
        report = self.report(tty=False)
        self.assertEqual((report["status"], report["code"]), ("BLOCKED", "no-terminal"))
        self.assertFalse((self.tmp / "identity" / identity.TOKENS_FILE).exists())

    def test_a_tty_that_is_not_a_console_is_no_terminal(self):
        """Windows: `NUL` answers `isatty()` with true, so the console check decides as well."""
        with mock.patch.object(identity, "_is_console", lambda _stream: False):
            report = self.report()
        self.assertEqual((report["status"], report["code"]), ("BLOCKED", "no-terminal"))
        self.assertFalse((self.tmp / "identity" / identity.TOKENS_FILE).exists())

    def test_the_console_check_tells_a_console_from_nul(self):
        """Windows: `CONIN$` (when this process has a console) passes and `NUL` does not; elsewhere the check leaves `isatty()` alone."""
        with open(os.devnull, encoding="utf-8") as nothing:
            self.assertEqual(identity._is_console(nothing), os.name != "nt")
        if os.name == "nt":
            try:
                console = open("CONIN$", encoding="utf-8")
            except OSError:
                console = None   # no console at all: only the refusal above can be checked
            if console is not None:
                with console:
                    self.assertTrue(identity._is_console(console))

    def test_no_status_page(self):
        self.found = []
        self.assertEqual(self.report()["code"], "no-dashboard")

    def test_a_page_that_refuses_the_name_or_is_another_server(self):
        for answer in (("other", None), ("answer", OTHER_ID), ("free", None)):
            with self.subTest(answer=answer):
                self.answers["127.0.0.1"] = answer
                self.assertEqual(self.report()["code"], "name-refused")

    def test_another_program_on_the_ipv6_loopback(self):
        for answer in (("other", None), ("answer", OTHER_ID)):
            with self.subTest(answer=answer):
                self.answers["::1"] = answer
                self.assertEqual(self.report()["code"], "ipv6-taken")

    def test_the_address_and_its_token(self):
        for answer in (("free", None), ("answer", SERVER_ID)):   # nothing on [::1], or the same server there
            with self.subTest(answer=answer):
                self.answers["::1"] = answer
                report = self.report()
                self.assertEqual(report["status"], "PASS")
                found = re.fullmatch(r"http://skillsync\.localhost:5160/_identity/pair#t=([A-Za-z0-9_-]{43})", report["url"])
                self.assertIsNotNone(found, report["url"])
                self.assertTrue(self.store.consume_pair_token(found.group(1), SERVER_ID))
                lines = identity.render(report, "en")
                self.assertIn(report["url"], "\n".join(lines))

    def test_the_default_page_port_is_preferred(self):
        self.found = [{"port": 5139, "serverId": OTHER_ID, "identityIpv6": True},
                      {"port": ports.DEFAULT_READ_PORT, "serverId": SERVER_ID, "identityIpv6": True}]
        report = identity.pair_report(stdin=Terminal(), store=self.store, servers=lambda _port: list(self.found),
                                      probe=lambda address, _port: ("answer", SERVER_ID) if address == "127.0.0.1" else ("free", None))
        self.assertEqual(report["port"], ports.DEFAULT_READ_PORT)

    def test_the_probe_sees_another_program(self):
        """`probe_identity_host` against a listener that is not a status page (and against nothing at all)."""
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(4)
        port = listener.getsockname()[1]

        def answer():
            try:
                connection, _ = listener.accept()
                with connection:
                    connection.recv(4096)
                    connection.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: 11\r\nConnection: close\r\n\r\n{"ok": true}')
            except OSError:
                pass

        thread = threading.Thread(target=answer, daemon=True)
        thread.start()
        try:
            self.assertEqual(identity.probe_identity_host("127.0.0.1", port), ("other", None))
        finally:
            listener.close()
            thread.join(5)
        self.assertEqual(identity.probe_identity_host("127.0.0.1", port), ("free", None))


# --------------------------------------------------------------------------- the routes on a real server

def request(port: int, method: str, path: str, headers: dict, body=None, source: str | None = None) -> Reply:
    """One request to 127.0.0.1:`port` with exactly `headers` (a value None is left out); `source`: the address the client binds."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30, source_address=(source, 0) if source else None)
    data = json.dumps(body).encode("utf-8") if isinstance(body, (dict, list)) else body
    try:
        conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        for key, value in headers.items():
            if value is not None:
                conn.putheader(key, value)
        if data is not None or method == "POST":
            conn.putheader("Content-Length", str(len(data or b"")))
        conn.endheaders(data)
        response = conn.getresponse()
        return Reply(response.status, response.getheaders(), response.read())
    finally:
        conn.close()


class PairingCase(UnifiedCase):
    """The owner identity is turned on before the servers start (the marker of the first `identity pair`, A2b), so every server of the
    test holds [::1] on its ports; a machine without the IPv6 loopback cannot hold it, and there the routes are refused (503)."""

    def setUp(self) -> None:
        if not ipv6_loopback():
            self.skipTest("no IPv6 loopback on this machine: the identity routes need [::1] (A2b)")
        super().setUp()
        self.identity_dir = Path(self.env["SKILLSYNC_CONFIG"]).parent / "identity"
        self.store = identity.IdentityStore(self.identity_dir)
        self.store.enable()

    def start(self, *extra: str, mode: str = "page") -> tuple:
        server = self.serve(*extra, mode=mode)
        health = http_request("127.0.0.1", server.port, "GET", "/healthz")
        self.assertEqual(health.status, 200, health.text)
        return server, server.port, health.data["serverId"]

    def host(self, port: int) -> str:
        return f"{NAME}:{port}"

    def page_headers(self, port: int, **override) -> dict:
        headers = {"Host": self.host(port), "Origin": f"http://{self.host(port)}", "Sec-Fetch-Site": "same-origin", "X-Status-Board": "1",
                   "Content-Type": "application/json"}
        headers.update({key.replace("_", "-"): value for key, value in override.items()})
        return headers

    def pair(self, port: int, token: str, source: str | None = None, **override) -> Reply:
        return request(port, "POST", identity.PAIR_PATH, self.page_headers(port, **override), {"token": token}, source)

    def session(self, port: int, cookie: str | None, **override) -> Reply:
        return request(port, "POST", identity.SESSION_PATH, self.page_headers(port, Cookie=cookie, **override), {})

    def assert_refused(self, reply: Reply, status: int, code: str | None = None) -> None:
        self.assertEqual(reply.status, status, reply.text[:300])
        if code is not None:
            self.assertEqual(reply.data.get("code"), code, reply.text[:300])
        self.assertNotIn(identity.CREDENTIAL_COOKIE, reply.set_cookie)

    def assert_paired(self, reply: Reply) -> str:
        self.assertEqual(reply.status, 200, reply.text[:300])
        cookie = reply.set_cookie
        parts = [part.strip() for part in cookie.split(";")]
        name, _, secret = parts[0].partition("=")
        self.assertEqual(name, identity.CREDENTIAL_COOKIE)
        self.assertRegex(secret, r"^[A-Za-z0-9_-]{43}$")
        for wanted in ("HttpOnly", "SameSite=Strict", "Path=/_identity/", f"Max-Age={identity.CREDENTIAL_MAX_AGE}"):
            self.assertIn(wanted, parts)
        self.assertIsNotNone(self.store.verify(secret))
        return parts[0]

    def audit_text(self) -> str:
        path = self.identity_dir / "audit.jsonl"
        return path.read_text(encoding="utf-8") if path.exists() else ""


class PairingSuccess(PairingCase):
    def test_the_page_the_pairing_and_the_session_seam(self):
        _server, port, server_id = self.start()
        page = request(port, "GET", identity.PAIR_PATH, {"Host": self.host(port)})
        self.assertEqual(page.status, 200, page.text[:300])
        self.assertEqual(page.header("X-Frame-Options"), "DENY")
        self.assertEqual(page.header("Referrer-Policy"), "no-referrer")
        self.assertEqual(page.header("Cache-Control"), "no-cache, no-store, must-revalidate")
        policy = page.header("Content-Security-Policy") or ""
        self.assertIn("frame-ancestors 'none'", policy)
        self.assertNotIn("unsafe-inline", policy)
        script = re.search(r"<script>(.*?)</script>", page.text, re.S).group(1)
        self.assertIn("'sha256-" + base64.b64encode(hashlib.sha256(script.encode("utf-8")).digest()).decode("ascii") + "'", policy)
        self.assertIn("history.replaceState", script)
        self.assertIn('data-done="', page.text)

        token, _ = self.store.issue_pair_token(server_id)
        paired = self.pair(port, token)
        cookie = self.assert_paired(paired)
        self.assertEqual(self.store.state().count, 1)
        self.assert_refused(self.pair(port, token), 403, "pair_refused")   # once
        self.assertEqual(self.store.state().count, 1)
        audit = self.audit_text()
        self.assertIn('"identity_paired"', audit)
        self.assertIn(f'"pairing": "{paired.data["pairing"]}"', audit, "positive control: the pairing itself is audited")
        self.assertNotIn(token, audit)
        self.assertNotIn(cookie.partition("=")[2], audit)
        log = _server.log()
        self.assertIn(str(port), log, "positive control: the log of the server was captured")
        self.assertNotIn(token, log)
        self.assertNotIn(cookie.partition("=")[2], log)

        # the session route: every check passed, an identity session of this server is made (step A2a)
        reply = self.session(port, cookie)
        self.assertEqual(reply.status, 200, reply.text[:300])
        self.assertTrue(reply.set_cookie.startswith(f"skillsync_id_{server_id}="), reply.set_cookie)
        self.assert_refused(self.session(port, None), 401, "identity_unpaired")
        self.assert_refused(self.session(port, identity.CREDENTIAL_COOKIE + "=" + "A" * 43), 401, "identity_unpaired")
        twice = self.session(port, f"{cookie}; {identity.CREDENTIAL_COOKIE}=" + "B" * 43)   # two credentials: none, with a way out
        self.assert_refused(twice, 401, "identity_cookie_duplicate")
        self.assertIn("skillsync.localhost", twice.data["error"])
        self.assert_refused(self.session(port, f"{cookie}; {cookie}"), 401, "identity_cookie_duplicate")
        self.assertEqual(self.session(port, cookie).status, 200, "control")

    def test_the_cli_needs_a_terminal_and_prints_an_address_that_pairs(self):
        _server, port, _server_id = self.start()
        done = self.cli("identity", "pair")
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertIn("terminal", done.stderr)
        self.assertFalse((self.identity_dir / identity.TOKENS_FILE).exists())
        code, out, shown = self.cli_on_terminal("", "identity", "pair", "--port", str(port))
        self.assertEqual(code, 0, out + shown)
        found = re.search(r"http://skillsync\.localhost:(\d+)/_identity/pair#t=([A-Za-z0-9_-]{43})", out)
        self.assertIsNotNone(found, out + shown)
        self.assertEqual(int(found.group(1)), port)
        self.assert_paired(self.pair(port, found.group(2)))


class PairingRefusals(PairingCase):
    def test_refusals_of_the_chain_on_the_page_socket(self):
        _server, port, server_id = self.start()
        token, _ = self.store.issue_pair_token(server_id)
        hosts = {"127.0.0.1": (f"127.0.0.1:{port}", "identity_host"), "localhost": (f"localhost:{port}", "identity_host"),
                 "another port": (f"{NAME}:{port + 1}", "identity_host"), "no port": (NAME, "identity_host"),
                 "*.localhost": (f"a.{NAME}:{port}", None), "suffix": (f"{NAME}.example.org:{port}", None)}
        for label, (host, code) in hosts.items():
            with self.subTest(host=label):
                self.assert_refused(self.pair(port, token, Host=host, Origin=f"http://{host}"), 403, code)
                self.assert_refused(request(port, "GET", identity.PAIR_PATH, {"Host": host}), 403, code)
        for header in ("X-Forwarded-For", "Forwarded", "X-Real-IP", "Via"):
            with self.subTest(proxy=header):
                self.assert_refused(self.pair(port, token, **{header: "203.0.113.9"}), 403, "identity_context")
        requests = {"wrong Origin": {"Origin": f"http://127.0.0.1:{port}"}, "Origin of the prototypes": {"Origin": f"http://{NAME}:{port + 2}"},
                    "no Origin": {"Origin": None}, "Origin null": {"Origin": "null"}, "same-site": {"Sec-Fetch-Site": "same-site"},
                    "cross-site": {"Sec-Fetch-Site": "cross-site"}, "no Sec-Fetch-Site": {"Sec-Fetch-Site": None},
                    "no X-Status-Board": {"X-Status-Board": None}, "text/plain": {"Content-Type": "text/plain"},
                    "form": {"Content-Type": "application/x-www-form-urlencoded"}}
        for label, override in requests.items():
            with self.subTest(request=label):
                self.assert_refused(self.pair(port, token, **override), 403, "identity_request")
        self.assert_refused(request(port, "GET", "/_identity/other", {"Host": self.host(port)}), 404, "not_found")
        self.assertEqual(self.store.state().count, 0)
        self.assertNotIn('"identity_paired"', self.audit_text())
        cookie = self.assert_paired(self.pair(port, token))   # control: the token was never used up
        for label, override in requests.items():
            with self.subTest(session=label):
                self.assert_refused(self.session(port, cookie, **override), 403, "identity_request")
        for label, (host, code) in hosts.items():
            with self.subTest(session_host=label):
                self.assert_refused(self.session(port, cookie, Host=host, Origin=f"http://{host}"), 403, code)
        self.assert_refused(self.session(port, cookie, X_Forwarded_For="203.0.113.9"), 403, "identity_context")
        self.assert_refused(request(port, "GET", identity.SESSION_PATH, self.page_headers(port, Cookie=cookie)), 405)
        self.assertEqual(self.session(port, cookie).status, 200, "control")

    def test_a_peer_outside_the_loopback_is_refused(self):
        try:
            with socket.socket() as probe:
                probe.bind(("127.0.0.2", 0))
        except OSError:
            self.skipTest("127.0.0.2 is not an address of this machine")
        _server, port, server_id = self.start()
        token, _ = self.store.issue_pair_token(server_id)
        self.assert_refused(self.pair(port, token, source="127.0.0.2"), 403, "identity_context")
        self.assert_paired(self.pair(port, token))   # control

    def test_used_expired_foreign_and_limited_tokens(self):
        _server, port, server_id = self.start()
        expired, _ = identity.IdentityStore(self.identity_dir, clock=lambda: time.time() - identity.PAIR_TTL - 5).issue_pair_token(server_id)
        self.assert_refused(self.pair(port, expired), 403, "pair_refused")
        foreign, _ = self.store.issue_pair_token(OTHER_ID)
        self.assert_refused(self.pair(port, foreign), 403, "pair_refused")
        self.assertTrue(self.store.consume_pair_token(foreign, OTHER_ID), "a token of another server is not used up")
        good, _ = self.store.issue_pair_token(server_id)
        self.assert_refused(request(port, "POST", identity.PAIR_PATH, self.page_headers(port), b"[]"), 400)   # not counted
        oversized = json.dumps({"token": good, "padding": "x" * 600}).encode("utf-8")   # valid JSON with the right token, over 512 B
        self.assertGreater(len(oversized), dh.IDENTITY_MAX_BODY)
        self.assert_refused(request(port, "POST", identity.PAIR_PATH, self.page_headers(port), oversized), 400)
        for value in ("A" * 43, "", "x"):
            self.assert_refused(self.pair(port, value), 403, "pair_refused")
        # 2 + 3 wrong tokens: the limit (5) is reached; the right token is refused now and not used up
        for _ in range(6):
            self.assert_refused(self.pair(port, good), 429, "pair_limited")
        self.assertTrue(self.store.consume_pair_token(good, server_id), "neither refusal used the token up")
        self.assertEqual(self.store.state().count, 0)
        audit = self.audit_text()
        # one line when the limit is reached, one for the locked window; the other refusals of the window are not written
        self.assertEqual(audit.count('"pair_limited"'), 2, audit)
        self.assertEqual(audit.count('"pair_refused"'), 4, audit)
        for value in (expired, foreign, good):
            self.assertNotIn(value, audit)

    def test_two_parallel_pairings_with_one_token_give_one_pairing(self):
        _server, port, server_id = self.start()
        token, _ = self.store.issue_pair_token(server_id)
        replies, start = [], threading.Barrier(2)

        def send():
            start.wait()
            replies.append(self.pair(port, token))

        threads = [threading.Thread(target=send) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(60)
        self.assertEqual(sorted(reply.status for reply in replies), [200, 403], [reply.text[:200] for reply in replies])
        self.assertEqual(self.store.state().count, 1)

    def test_parallel_wrong_tokens_cannot_pass_the_limit(self):
        _server, port, _server_id = self.start()
        replies = []
        # every request looks at the limiter before any of them has counted its wrong token
        with mock.patch.object(identity.PairLimiter, "blocked", return_value=False):
            threads = [threading.Thread(target=lambda: replies.append(self.pair(port, "x" * 43)))
                       for _ in range(identity.PAIR_MAX_FAILURES + 4)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(60)
        self.assertEqual(sorted(reply.status for reply in replies), [403] * identity.PAIR_MAX_FAILURES + [429] * 4)

    def test_single_origin_behind_a_trusted_proxy_has_no_identity_routes(self):
        _server, port, _server_id = self.start("--single-origin", "--trust-proxy", "--proxy-address", "127.0.0.1")
        self.assert_refused(request(port, "GET", identity.PAIR_PATH, {"Host": self.host(port)}), 404, "not_found")

    def test_a_full_store_does_not_burn_the_token(self):
        _server, port, server_id = self.start()
        for _ in range(identity.MAX_PAIRINGS):
            self.store.add_pairing()
        token, _ = self.store.issue_pair_token(server_id)
        reply = self.pair(port, token)
        self.assert_refused(reply, 409, "too_many_pairings")
        self.assertIn("identity unpair", reply.data["error"])
        self.assertEqual(self.store.state().count, identity.MAX_PAIRINGS)
        self.assertTrue(self.store.consume_pair_token(token, server_id), "the token was not used up")

    def test_a_server_behind_a_trusted_proxy_has_no_identity_routes(self):
        _server, port, server_id = self.start("--trust-proxy", "--proxy-address", "127.0.0.1")
        token, _ = self.store.issue_pair_token(server_id)
        self.assert_refused(request(port, "GET", identity.PAIR_PATH, {"Host": self.host(port)}), 404, "not_found")
        self.assert_refused(self.pair(port, token), 404, "not_found")
        self.assert_refused(self.session(port, None), 404, "not_found")
        self.assertTrue(self.store.consume_pair_token(token, server_id), "not used up")

    def test_single_origin_has_no_pairing(self):
        _server, port, server_id = self.start("--single-origin")
        token, _ = self.store.issue_pair_token(server_id)
        self.assert_refused(self.pair(port, token), 403, "identity_single_origin")
        self.assert_refused(request(port, "GET", identity.PAIR_PATH, {"Host": self.host(port)}), 403, "identity_single_origin")
        self.assert_refused(self.session(port, None), 403, "identity_single_origin")
        self.assertTrue(self.store.consume_pair_token(token, server_id), "not used up")

    def test_the_read_socket_has_no_identity_routes(self):
        server, port, server_id = self.start(mode="two")
        read_port = server.ports[0]
        token, _ = self.store.issue_pair_token(server_id)
        self.assert_refused(self.pair(read_port, token), 404)   # every POST of the read socket is its plain 404
        self.assert_refused(request(read_port, "GET", identity.PAIR_PATH, {"Host": self.host(read_port)}), 404, "not_found")
        self.assert_refused(self.session(read_port, None), 404)
        self.assert_paired(self.pair(port, token))   # control: the consent socket of the same server pairs

    def test_the_origin_of_the_prototypes_cannot_pair_or_open_a_session(self):
        _server, port, server_id = self.start()
        status = http_request("127.0.0.1", port, "GET", "/api/status").data
        proto = status["prototype"]["port"]
        self.assertNotEqual(proto, port)
        token, _ = self.store.issue_pair_token(server_id)
        reply = self.pair(proto, token)   # `Host` skillsync.localhost:<port of the prototypes>, its own `Origin`
        self.assertNotEqual(reply.status, 200, reply.text[:300])
        self.assertNotIn(identity.CREDENTIAL_COOKIE, reply.set_cookie)
        page = request(proto, "GET", identity.PAIR_PATH, {"Host": self.host(proto)})
        self.assertNotIn('data-done="', page.text)
        cookie = self.assert_paired(self.pair(port, token))   # control: not used up there
        reply = self.session(proto, cookie)
        self.assertNotIn(reply.status, (200, 501), reply.text[:300])
        # a script of the prototypes that calls the page: its `Origin` is the prototype origin, `Sec-Fetch-Site` same-site
        self.assert_refused(self.session(port, cookie, Origin=f"http://{self.host(proto)}", Sec_Fetch_Site="same-site"), 403,
                            "identity_request")


@unittest.skipUnless(ipv6_loopback(), "no IPv6 loopback on this machine")
class PairingIpv6(PairingCase):
    def test_pair_refuses_when_another_program_listens_on_the_ipv6_loopback(self):
        # another program holds [::1] at the port of the page before the page starts: the page cannot hold it (A2b), says so in its state
        # file, and `identity pair` issues no token for it
        port = free_port()
        other = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
        try:
            if os.name != "nt":   # as the servers bind: a connection of an earlier test in TIME_WAIT is no listener
                other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            other.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            other.bind(("::1", port))
        except OSError:
            other.close()
            self.skipTest("[::1] at the port of the page cannot be taken")
        other.listen(4)
        self.addCleanup(other.close)
        server = self.serve(port=port)
        self.assertEqual(server.port, port)
        code, out, shown = self.cli_on_terminal("", "identity", "pair", "--port", str(port))
        self.assertEqual(code, 2, out + shown)
        self.assertIn("[::1]", shown + out)
        self.assertFalse((self.identity_dir / identity.TOKENS_FILE).exists(), "no token was issued")


if __name__ == "__main__":
    unittest.main()
