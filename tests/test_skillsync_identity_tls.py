"""The TLS listener of the team (CORE-NOPASS, step B3b): `skillsync_workflow/dashboard/tls.py`, the `cert` context of the request, the `cert` source
of the identity sessions and the keys `dashboard.identity.tls` of the machine config.

Real servers on 127.0.0.1 (a port of the test pool, `SKILLSYNC_TEST_DASHBOARD_PORTS`), real certificates made by the `openssl` command in a
temporary directory (a CA of the team with critical `nameConstraints`, another CA, member certificates): the tests need `openssl` and a Python
with `ssl` (skipped otherwise, with the reason). Every refusal has its control in the same test: the same request without the changed condition is
answered, so removing a check makes a test fail. The handshake limit is the real one (3 s): the tests of it take that long.
Run: `PYTHONPATH=.:tests SKILLSYNC_TEST_DASHBOARD_PORTS=5160-5169 python3 -m unittest tests.test_skillsync_identity_tls`.
"""
from __future__ import annotations

import email.message
import hashlib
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
import warnings
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for _entry in (str(ROOT), str(ROOT / "tests")):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

try:
    import ssl
except ImportError:   # a CPython built without OpenSSL (the pyenv build of the station)
    ssl = None

from openssl_helpers import make_key, needs_openssl, openssl, supports_validity_dates  # noqa: E402
from skillsync_workflow import dashboard_listen, prototype_server as proto_server  # noqa: E402
from skillsync_workflow.dashboard import http as srv  # noqa: E402
from skillsync_workflow.dashboard import ports  # noqa: E402
from skillsync_workflow.dashboard import sessions as ds  # noqa: E402
from skillsync_workflow.dashboard import tls as dashboard_tls  # noqa: E402
from layers_helpers import home_env  # noqa: E402
from tests.serve_start import bind_free, release, two_free_ports  # noqa: E402
from tests.test_skillsync_dashboard_server import (ASSETS, DESCRIPTIONS, RESERVED_PORTS, ProjectCase, SessionKit, free_port,  # noqa: E402
                                                   port_range)

needs_ssl = unittest.skipUnless(ssl is not None, "no ssl module in this Python (a CPython built without OpenSSL): the TLS listener needs it")
needs_validity_dates = unittest.skipUnless(
    supports_validity_dates(), "this openssl has no x509 -not_before/-not_after (LibreSSL, or OpenSSL older than 3.4): "
                               "an already expired certificate cannot be issued here")
POSIX = os.name != "nt"
TOTAL_SECONDS = 10   # the whole answer of one test request (a read of 6 s alone would not stop a stream)
NAME = "board.team.test"
SECOND_NAME = "second.team.test"
AT = chr(64)
CLIENT_EMAIL = "ala" + AT + "team.test"


def der_fingerprint(path: Path) -> str:
    """SHA-256 of the DER of a PEM certificate, the way the registry names a certificate."""
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert(Path(path).read_text(encoding="ascii"))).hexdigest()


class Pki:
    """The certificates of the tests, in a directory of their own (removed with the module): the CA of the team, a CA that is not the team's, the
    server certificate and the client certificates of every kind the listener must tell apart."""

    def __init__(self, base: Path) -> None:
        self.base = base
        self.ca = self.make_ca("ca-team", constraints=True)
        self.rogue_ca = self.make_ca("ca-rogue", constraints=False)
        self.server = self.issue(self.ca, "server", f"DNS:{NAME},DNS:{SECOND_NAME},DNS:*.wild.team.test,IP:10.20.1.5", "serverAuth", private=True)
        self.member = self.issue(self.ca, "member", f"email:{CLIENT_EMAIL}", "clientAuth", cn="Ala")
        self.rogue = self.issue(self.rogue_ca, "rogue", f"email:{CLIENT_EMAIL}", "clientAuth", cn="Ala-rogue")
        self.server_only = self.issue(self.ca, "serveronly", "email:eve" + AT + "team.test", "serverAuth", cn="Eve")
        self.outside = self.issue(self.ca, "outside", "DNS:ala.evil.example", "clientAuth", cn="Mal")
        self.expired = None
        if supports_validity_dates():
            self.expired = self.issue(self.ca, "expired", "email:old" + AT + "team.test", "clientAuth", cn="Old", dates=("20250101000000Z", "20250102000000Z"))

    def path(self, name: str, suffix: str) -> Path:
        return self.base / (name + suffix)

    def make_ca(self, name: str, constraints: bool) -> Path:
        key, config, cert = self.path(name, ".key"), self.path(name, ".cnf"), self.path(name, ".pem")
        make_key(key)
        names = ("nameConstraints = critical, permitted;DNS:team.test, permitted;IP:10.20.0.0/255.255.0.0, permitted;email:team.test\n"
                 if constraints else "")
        config.write_text(f"[req]\ndistinguished_name = dn\nx509_extensions = ext\nprompt = no\n[dn]\nCN = {name}\n[ext]\n"
                          "basicConstraints = critical, CA:TRUE, pathlen:0\nkeyUsage = critical, keyCertSign, cRLSign\nsubjectKeyIdentifier = hash\n"
                          + names, encoding="ascii")
        openssl("req", "-new", "-x509", "-key", key, "-config", config, "-days", "3650", "-out", cert)
        return cert

    def issue(self, ca: Path, name: str, san: str, usage: str, cn: str | None = None, dates=None, private: bool = False) -> Path:
        key, config, csr, cert, ext = (self.path(name, suffix) for suffix in (".key", ".cnf", ".csr", ".pem", ".ext"))
        make_key(key)
        config.write_text(f"[req]\ndistinguished_name = dn\nprompt = no\n[dn]\nCN = {cn or name}\n", encoding="ascii")
        openssl("req", "-new", "-key", key, "-config", config, "-out", csr)
        ext.write_text(f"basicConstraints = CA:FALSE\nkeyUsage = critical, digitalSignature\nextendedKeyUsage = {usage}\nsubjectAltName = {san}\n"
                       "subjectKeyIdentifier = hash\nauthorityKeyIdentifier = keyid\n", encoding="ascii")
        ca_key = ca.with_suffix(".key")
        window = ["-days", "30"] if dates is None else ["-not_before", dates[0], "-not_after", dates[1]]
        openssl("x509", "-req", "-in", csr, "-CA", ca, "-CAkey", ca_key, "-CAcreateserial", "-extfile", ext, "-out", cert, *window)
        if private and POSIX:
            os.chmod(key, 0o600)
        return cert

    def key_of(self, cert: Path) -> Path:
        return cert.with_suffix(".key")


PKI: Pki | None = None
PKI_DIR: Path | None = None


def setUpModule() -> None:
    global PKI, PKI_DIR
    if ssl is None or not shutil.which("openssl"):
        return
    PKI_DIR = Path(tempfile.mkdtemp(prefix="skillsync-tls-test-")).resolve()
    PKI = Pki(PKI_DIR)


def tearDownModule() -> None:
    if PKI_DIR is not None:
        shutil.rmtree(PKI_DIR, ignore_errors=True)


def port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            return True
    return False


def settings_for(port: int, bind: str = "127.0.0.1") -> dict:
    return {"cert": str(PKI.server), "key": str(PKI.key_of(PKI.server)), "ca": str(PKI.ca), "port": port, "bind": bind}


class Answer:
    """What a client got: the status, the headers (lower-case names) and the JSON body when there is one."""

    def __init__(self, raw: bytes) -> None:
        head, _sep, body = raw.partition(b"\r\n\r\n")
        lines = head.decode("latin-1").split("\r\n")
        self.status = int(lines[0].split()[1])
        self.headers = {line.partition(":")[0].strip().lower(): line.partition(":")[2].strip() for line in lines[1:]}
        try:
            self.json = json.loads(body.decode("utf-8")) if body else None
        except ValueError:
            self.json = None


def client_context(cert: Path | None = None, ca: Path | None = None) -> "ssl.SSLContext":
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_verify_locations(str(ca or PKI.ca))
    if cert is not None:
        context.load_cert_chain(str(cert), str(PKI.key_of(cert)))
    return context


def request(port: int, path: str = "/healthz", method: str = "GET", host: str | None = NAME, cert: Path | None = None, context=None,
            body: bytes = b"") -> Answer:
    """One HTTPS request to 127.0.0.1:`port` (the server certificate is checked against `NAME`); raises when the connection is refused at any
    point (an alert of the handshake, a reset, an answer that never came)."""
    context = context or client_context(cert)
    with socket.create_connection(("127.0.0.1", port), timeout=6) as raw:
        with context.wrap_socket(raw, server_hostname=NAME) as tls:
            head = f"{method} {path} HTTP/1.1\r\n" + (f"Host: {host}:{port}\r\n" if host else "") + f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n"
            tls.sendall(head.encode("ascii") + body)
            data, deadline = b"", time.monotonic() + TOTAL_SECONDS
            while True:
                chunk = tls.recv(65536)
                if not chunk:
                    break
                data += chunk
                if time.monotonic() > deadline:   # a path that streams for ever (`/events`) must fail the test, not hang it
                    raise TimeoutError("the answer did not end within %d s" % TOTAL_SECONDS)
    if not data:
        raise ssl.SSLEOFError("the connection was closed without an answer (the listener refused the certificate)")
    return Answer(data)


class TlsCase(ProjectCase):
    """A running TLS listener over a board (the same objects the command makes), its handshakes recorded in `self.handshakes`."""

    def setUp(self) -> None:
        super().setUp()
        self.board = srv.Board(self.root, poll=0.2, heartbeat=0.5, prototype_port=1, assets=ASSETS, descriptions=DESCRIPTIONS, approvals=True)
        self.kit = SessionKit(self)
        self.handshakes: list = []
        self.server, self.port = bind_free(lambda number: dashboard_tls.open_tls_server(self.board, settings_for(number), self.kit.app), free_port)
        self.server.handshake_observer = lambda fingerprint, outcome: self.handshakes.append((fingerprint, outcome))
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()
        self.addCleanup(self.stop)

    def stop(self) -> None:
        self.board.stop.set()
        self.server.shutdown()
        self.server.server_close()

    def wait_for(self, count: int, seconds: float = 5.0) -> list:
        deadline = time.monotonic() + seconds
        while len(self.handshakes) < count and time.monotonic() < deadline:
            time.sleep(0.02)
        return list(self.handshakes)


@needs_openssl
@needs_ssl
class HandshakeAndFingerprint(TlsCase):
    def test_a_client_without_a_certificate_is_answered_by_healthz_over_https(self):
        answer = request(self.port)
        self.assertEqual(answer.status, 200, answer.json)
        self.assertIs(answer.json["ok"], True)
        self.assertEqual(answer.json["scheme"], "https")
        self.assertEqual(sorted(answer.json), ["ok", "scheme"], "the open answer names neither the version (a counter of the changes) nor the id of the server")
        self.assertEqual(self.wait_for(1), [(None, "ok")], "no certificate sent: connection accepted, no fingerprint")

    def test_the_fingerprint_of_a_member_certificate_is_its_sha256_of_the_der(self):
        answer = request(self.port, cert=PKI.member)
        self.assertEqual(answer.status, 200, answer.json)
        shown = openssl("x509", "-in", PKI.member, "-noout", "-fingerprint", "-sha256").stdout.decode("ascii")
        tool = re.search(r"=([0-9A-Fa-f:]+)", shown).group(1).replace(":", "").lower()
        (fingerprint, outcome), = self.wait_for(1)
        self.assertEqual(outcome, "ok")
        self.assertEqual(fingerprint, tool)
        self.assertEqual(fingerprint, der_fingerprint(PKI.member))
        self.assertRegex(fingerprint, r"^[0-9a-f]{64}$")

    def test_the_handler_keeps_the_fingerprint_of_its_own_connection(self):
        seen = []
        original = dashboard_tls.TlsHandler.do_GET

        def spy(handler):
            seen.append(handler.client_fingerprint)
            return original(handler)

        dashboard_tls.TlsHandler.do_GET = spy
        self.addCleanup(setattr, dashboard_tls.TlsHandler, "do_GET", original)
        request(self.port, cert=PKI.member)
        request(self.port)
        self.assertEqual(seen, [der_fingerprint(PKI.member), None], "a connection never inherits the certificate of another one")

    def test_a_certificate_the_ca_of_the_team_does_not_vouch_for_ends_the_handshake(self):
        self.assertEqual(request(self.port, cert=PKI.member).status, 200)   # control: the same kind of certificate from the team CA
        for label, cert in (("another CA", PKI.rogue), ("no clientAuth", PKI.server_only), ("a name outside the nameConstraints", PKI.outside)):
            with self.subTest(label):
                before = len(self.wait_for(0))
                with self.assertRaises((ssl.SSLError, OSError)):
                    request(self.port, cert=cert)
                after = self.wait_for(before + 1)
                self.assertEqual(after[before][0], None)
                self.assertNotEqual(after[before][1], "ok", f"{label}: the handshake must fail on the server too")

    @needs_validity_dates
    def test_an_expired_certificate_ends_the_handshake(self):
        self.assertEqual(request(self.port, cert=PKI.member).status, 200)   # control
        before = len(self.wait_for(1))
        with self.assertRaises((ssl.SSLError, OSError)):
            request(self.port, cert=PKI.expired)
        outcome = self.wait_for(before + 1)[before]
        self.assertNotEqual(outcome[1], "ok")

    def test_the_minimum_is_tls_1_2(self):
        modern = client_context(PKI.member)
        modern.minimum_version, modern.maximum_version = ssl.TLSVersion.TLSv1_2, ssl.TLSVersion.TLSv1_2
        self.assertEqual(request(self.port, context=modern).status, 200)   # control: 1.2 is accepted
        old = client_context(PKI.member)
        try:
            old.set_ciphers("DEFAULT:@SECLEVEL=0")
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", DeprecationWarning)   # TLS 1.0 and 1.1 are deprecated names: that is the point of the test
                old.minimum_version, old.maximum_version = ssl.TLSVersion.TLSv1, ssl.TLSVersion.TLSv1_1
        except (ssl.SSLError, ValueError) as error:
            self.skipTest(f"no protocols available: this ssl cannot offer TLS 1.1 ({error})")
        try:
            request(self.port, context=old)
        except ssl.SSLError as error:
            text = f"{error.reason} {error}".upper()
            if "NO_PROTOCOLS_AVAILABLE" in text or "NO_CIPHERS" in text or "UNSUPPORTED_PROTOCOL" in text and "CLIENT" in text:
                self.skipTest(f"no protocols available: this ssl cannot offer TLS 1.1 ({error})")
        except OSError:
            pass
        else:
            self.fail("a TLS 1.1 client was answered")
        self.assertIn("ok", [outcome for _fingerprint, outcome in self.wait_for(2)])   # the control reached the server; the 1.1 attempt did not succeed
        self.assertEqual([outcome for _f, outcome in self.wait_for(2)].count("ok"), 1)


@needs_openssl
@needs_ssl
class SlowClients(TlsCase):
    def test_a_client_that_says_nothing_does_not_block_the_others_and_is_closed_after_the_limit(self):
        self.assertEqual(dashboard_tls.HANDSHAKE_SECONDS, 3.0)
        idle = socket.create_connection(("127.0.0.1", self.port), timeout=10)
        self.addCleanup(idle.close)
        started = time.monotonic()
        answer = request(self.port, cert=PKI.member)
        served = time.monotonic() - started
        self.assertEqual(answer.status, 200)
        self.assertLess(served, 1.0, "the handshake runs in the thread of the connection, not in the accept loop")
        idle.settimeout(8)
        try:
            data = idle.recv(16)
        except (socket.timeout, TimeoutError):
            self.fail("the silent connection was not closed")
        except OSError:
            data = b""
        closed = time.monotonic() - started
        self.assertEqual(data, b"")
        self.assertGreater(closed, 2.5, "not before the limit")
        self.assertLess(closed, 6.0, "closed soon after the limit of 3 s")
        self.assertEqual(request(self.port).status, 200, "the listener serves on after a refused connection")

    def test_a_client_that_drips_bytes_cannot_hold_the_handshake_open(self):
        idle = socket.create_connection(("127.0.0.1", self.port), timeout=10)
        self.addCleanup(idle.close)
        idle.sendall(b"\x16\x03\x01\x02\x00")   # the header of a handshake record that announces 512 bytes; the rest never comes whole
        started = time.monotonic()
        closed_at = None
        while time.monotonic() - started < 8:
            try:
                idle.sendall(b"\x01")
            except OSError:
                closed_at = time.monotonic() - started
                break
            time.sleep(0.4)
        if closed_at is None:
            idle.settimeout(1)
            try:
                closed_at = time.monotonic() - started if idle.recv(16) == b"" else None
            except OSError:
                closed_at = time.monotonic() - started
        self.assertIsNotNone(closed_at, "the dripping connection was never closed")
        self.assertLess(closed_at, 6.0)


@needs_openssl
@needs_ssl
class PathsAndContext(TlsCase):
    def test_only_the_listed_paths_are_answered_the_rest_is_off_with_a_message(self):
        self.assertEqual(request(self.port, "/healthz").status, 200)   # control
        for method, path in (("GET", "/events"), ("GET", "/_login"), ("GET", "/_login/link"), ("GET", "/prototypes/demo/"),
                             ("GET", "/api/prototypes"), ("POST", "/_api/v1/login"), ("POST", "/_api/v1/handoff"), ("POST", "/_identity/session"),
                             ("GET", "/_identity/session"), ("GET", "/healthz/../api/status"), ("POST", "/api/project/accept")):
            with self.subTest(f"{method} {path}"):
                answer = request(self.port, path, method=method, cert=PKI.member, body=b"{}" if method == "POST" else b"")
                self.assertEqual(answer.status, 404, answer.json)
                self.assertEqual(answer.json["code"], "tls_path_off")
                self.assertIn("TLS", answer.json["error"])

    def test_the_listed_paths_are_not_answered_with_the_tls_path_off_message(self):
        self.assertEqual(sorted(dashboard_tls.TLS_ALLOWED_PATHS), sorted(
            ["/healthz", "/", "/index.html", "/api/descriptions", "/_identity/cert-session", "/_api/v1/session", "/_api/v1/logout", "/api/approve",
             "/api/feedback-approve", "/api/plan-status", "/api/status", "/api/tabs", "/api/history", "/api/plans", "/api/plan-doc", "/api/doc", "/api/tests"]))
        for path in sorted(dashboard_tls.TLS_ALLOWED_PATHS):   # control: each reaches the handler of the page (whatever it answers, it is not the gate message)
            with self.subTest(path):
                post = path in ("/_identity/cert-session", "/_api/v1/logout", "/api/approve", "/api/feedback-approve", "/api/plan-status")
                answer = request(self.port, path, method="POST" if post else "GET", cert=PKI.member, body=b"{}" if post else b"")
                self.assertNotEqual((answer.json or {}).get("code"), "tls_path_off", answer.json)
        self.assertNotEqual((request(self.port, "/assets/app.js", cert=PKI.member).json or {}).get("code"), "tls_path_off")   # the files of the page

    def test_the_list_of_paths_is_one_constant(self):
        original = dashboard_tls.TLS_ALLOWED_PATHS
        self.assertEqual(request(self.port, "/api/prototypes").json["code"], "tls_path_off")   # control: not listed, off
        dashboard_tls.TLS_ALLOWED_PATHS = original | {"/api/prototypes"}
        self.addCleanup(setattr, dashboard_tls, "TLS_ALLOWED_PATHS", original)
        answer = request(self.port, "/api/prototypes")
        self.assertEqual((answer.status, answer.json["code"]), (401, "cert_required"), "a path added to the one list is answered, and behind the session")

    def test_the_host_must_be_a_name_of_the_server_certificate(self):
        for host in (NAME, SECOND_NAME, "a.wild.team.test", "10.20.1.5"):
            with self.subTest(host):
                self.assertEqual(request(self.port, host=host).status, 200)
        for host in ("evil.example", "127.0.0.1", "localhost", "wild.team.test", "a.b.wild.team.test", "skillsync.localhost", None):
            with self.subTest(host):
                answer = request(self.port, host=host)
                self.assertIn(answer.status, (400, 403), answer.json)

    def test_every_request_has_the_context_cert_and_a_secure_host_cookie(self):
        handler = self.handler_object(self.server)
        for headers in ({"Host": "127.0.0.1:%d" % self.port}, {"Host": NAME}, {}):
            handler.headers = message(headers)
            self.assertEqual(handler._context(), "cert", "the socket decides, never the peer (a loopback one) or the Host")
        handler.headers = message({"Host": NAME})
        self.assertTrue(handler._cookie_secure())
        cookie = handler._cookie("token-value")
        name = self.kit.app.cookie_name_for(True, "page")
        self.assertTrue(cookie.startswith("__Host-skillsync_page_"), cookie)
        self.assertTrue(cookie.startswith(name + "="), cookie)
        parts = [part.strip() for part in cookie.split(";")]
        for required in ("Secure", "Path=/", "HttpOnly", "SameSite=Strict"):
            self.assertIn(required, parts)
        self.assertFalse([part for part in parts if part.lower().startswith("domain")], "a __Host- cookie has no Domain")

    def test_the_context_of_a_page_socket_stays_local_and_plain(self):
        """Control of the test above: the same fake request on an ordinary page socket is `local`, and its cookie is not `Secure`."""
        server, _port = bind_free(lambda number: srv.make_server(self.board, "127.0.0.1", number, role=ports.ROLE_PAGE, proto_app=self.kit.app), free_port)
        self.addCleanup(server.server_close)
        handler = self.handler_object(server)
        handler.headers = message({"Host": "127.0.0.1:1"})
        self.assertEqual(handler._context(), "local")
        self.assertFalse(handler._cookie_secure())
        self.assertNotIn("Secure", handler._cookie("token-value"))

    def test_the_origin_of_a_request_is_https_and_there_are_no_prototypes(self):
        handler = self.handler_object(self.server)
        handler.headers = message({"Host": f"{NAME}:{self.port}", "Origin": f"https://{NAME}:{self.port}"})
        self.assertEqual(handler._page_url(), f"https://{NAME}:{self.port}")
        self.assertIsNone(handler._prototype_url())
        handler._check_origin()   # the https origin of the listener names this Host
        handler.headers = message({"Host": f"{NAME}:{self.port}", "Origin": "https://evil.example"})
        with self.assertRaises(proto_server.PrototypeServerError):
            handler._check_origin()
        self.assertEqual(dashboard_tls.origins_of(self.server)[0].split(":")[0], "https")
        self.assertIn(f"https://{NAME}:{self.port}", dashboard_tls.origins_of(self.server))

    def test_the_prototype_origin_may_not_equal_an_https_origin_of_the_listener(self):
        taken = dashboard_tls.origins_of(self.server)
        with self.assertRaises(ValueError):
            srv._check_distinct_origins(None, taken[0], (5100,), 5102, "en", extra_pages=taken)
        srv._check_distinct_origins(None, "http://127.0.0.1:5102", (5100,), 5102, "en", extra_pages=taken)   # control: a different origin passes

    @staticmethod
    def handler_object(server):
        """A handler of the server's class without a connection: only what `_context`, the cookie and the origin look at."""
        handler = object.__new__(server.RequestHandlerClass)
        handler.server = server
        handler.client_address = ("127.0.0.1", 50000)
        handler.headers = message({})
        return handler


def message(values: dict):
    result = email.message.Message()
    for key, value in values.items():
        result[key] = value
    return result


class IdentitySessionSources(unittest.TestCase):
    SERVER = "0123456789abcdef"
    PAIRING = "0123456789ab"
    FINGERPRINT = "ab" * 32

    def record(self, **extra):
        data = {"v": 1, "source": "cert", "pairing": self.PAIRING, "server": self.SERVER, "created": 1.0, "fingerprint": self.FINGERPRINT}
        data.update(extra)
        return {key: value for key, value in data.items() if value is not None}

    def test_the_cert_source_exists_and_needs_a_fingerprint_of_64_hex(self):
        self.assertEqual(ds.IDENTITY_SOURCES, ("owner", "cert"))
        self.assertTrue(ds.identity_record_ok(self.record()))
        for bad in ({"fingerprint": None}, {"fingerprint": "ab" * 31}, {"fingerprint": "AB" * 32}, {"fingerprint": "zz" * 32}, {"fingerprint": 5},
                    {"fingerprint": "ab" * 32 + "0"}, {"parent": "cd" * 32}, {"source": "other"}):
            with self.subTest(bad):
                self.assertFalse(ds.identity_record_ok(self.record(**bad)))

    def test_no_other_source_carries_a_fingerprint_and_the_owner_records_are_unchanged(self):
        owner = {"v": 1, "source": "owner", "pairing": self.PAIRING, "server": self.SERVER, "created": 1.0}
        self.assertTrue(ds.identity_record_ok(owner))
        self.assertTrue(ds.identity_record_ok({**owner, "parent": "cd" * 32}))
        self.assertFalse(ds.identity_record_ok({**owner, "fingerprint": self.FINGERPRINT}))

    def test_the_cookie_name_gets_the_host_prefix_only_for_the_secure_context(self):
        self.assertEqual(ds.identity_cookie_name(self.SERVER), "skillsync_id_" + self.SERVER)
        self.assertEqual(ds.identity_cookie_name(self.SERVER, secure=True), "__Host-skillsync_id_" + self.SERVER)

    def test_a_store_creates_a_certificate_session_only_with_its_fingerprint(self):
        directory = Path(tempfile.mkdtemp(prefix="skillsync-tls-sessions-")).resolve()
        self.addCleanup(shutil.rmtree, directory, True)
        os.chmod(directory, 0o700) if POSIX else None
        store = ds.IdentitySessionStore(SimpleNamespace(directory=str(directory)), self.SERVER)
        self.assertEqual(store.cert_cookie_name, "__Host-skillsync_id_" + self.SERVER)
        self.assertEqual(store.cookie_name, "skillsync_id_" + self.SERVER)
        session = store.create(self.PAIRING, "cert", fingerprint=self.FINGERPRINT)
        self.assertEqual((session.source, session.fingerprint), ("cert", self.FINGERPRINT))
        self.assertEqual(store.files.read(session.digest)["fingerprint"], self.FINGERPRINT)
        for arguments in (("cert", None), ("cert", "short"), ("owner", self.FINGERPRINT)):
            with self.subTest(arguments), self.assertRaises(ValueError):
                store.create(self.PAIRING, arguments[0], fingerprint=arguments[1])
        self.assertEqual(store.create(self.PAIRING, "owner").source, "owner")   # control: the owner session is as before

    def test_one_certificate_holds_at_most_four_sessions_and_only_its_own_oldest_end(self):
        directory = Path(tempfile.mkdtemp(prefix="skillsync-tls-sessions-")).resolve()
        self.addCleanup(shutil.rmtree, directory, True)
        os.chmod(directory, 0o700) if POSIX else None
        store = ds.IdentitySessionStore(SimpleNamespace(directory=str(directory)), self.SERVER)
        other = "cd" * 32
        foreign = [store.create(ds.CERT_PAIRING, "cert", fingerprint=other) for _ in range(2)]
        own = [store.create(ds.CERT_PAIRING, "cert", fingerprint=self.FINGERPRINT) for _ in range(ds.IDENTITY_PER_CERT)]
        self.assertTrue(all(store.lookup(item.token) is item for item in own + foreign), "control: up to the cap nothing ends")
        newest = store.create(ds.CERT_PAIRING, "cert", fingerprint=self.FINGERPRINT)
        self.assertIsNone(store.lookup(own[0].token), "the oldest session of the SAME certificate ended")
        self.assertTrue(all(store.lookup(item.token) is item for item in own[1:] + [newest]))
        self.assertTrue(all(store.lookup(item.token) is item for item in foreign), "the sessions of another certificate are not touched")
        self.assertEqual(ds.IDENTITY_PER_CERT, 4)


@needs_openssl
@needs_ssl
class HandshakeLimit(TlsCase):
    def test_a_handshake_beyond_the_slots_is_closed_at_once_and_the_slot_comes_back(self):
        self.assertEqual(dashboard_tls.MAX_HANDSHAKES, 32)
        self.assertIsInstance(self.server.handshake_slots, threading.BoundedSemaphore)
        slots = threading.BoundedSemaphore(1)
        self.server.handshake_slots = slots
        self.assertTrue(slots.acquire(blocking=False))   # the only slot is in use
        started = time.monotonic()
        with self.assertRaises((ssl.SSLError, OSError)):
            request(self.port, cert=PKI.member)
        self.assertLess(time.monotonic() - started, 2.0, "closed at once, not after the limit of the handshake")
        self.assertEqual(self.wait_for(1)[0][1], "Busy")
        slots.release()
        self.assertEqual(request(self.port, cert=PKI.member).status, 200, "control: with a free slot the same client is answered")
        self.assertTrue(slots.acquire(blocking=False), "the slot of the answered handshake was given back")

    def test_a_timer_that_cannot_start_still_gives_the_slot_back(self):
        slots = threading.BoundedSemaphore(1)
        self.server.handshake_slots = slots
        with mock.patch.object(threading.Timer, "start", side_effect=RuntimeError("can't start new thread")):
            with self.assertRaises((ssl.SSLError, OSError)):
                request(self.port, cert=PKI.member)
            self.assertEqual(self.wait_for(1)[0][1], "RuntimeError")
        self.assertTrue(slots.acquire(blocking=False), "the slot is back although the timer failed to start")
        slots.release()
        self.assertEqual(request(self.port, cert=PKI.member).status, 200, "control: the next connection is not told Busy")

    def test_a_failed_handshake_gives_the_slot_back(self):
        slots = threading.BoundedSemaphore(1)
        self.server.handshake_slots = slots
        self.server.handshake_seconds = 0.6
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as raw:   # not TLS at all: an alert or a reset
            raw.sendall(b"GET / HTTP/1.1\r\n\r\n")
            try:
                raw.recv(1024)
            except OSError:
                pass
        self.assertNotEqual(self.wait_for(1)[0][1], "ok")
        self.assertTrue(slots.acquire(blocking=False), "the slot of the failed handshake came back")
        slots.release()
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as idle:   # says nothing: the limit of the handshake ends it
            try:
                idle.recv(1024)
            except OSError:
                pass
            self.assertEqual(len(self.wait_for(2)), 2)
        self.assertNotEqual(self.handshakes[1][1], "ok")
        self.assertTrue(slots.acquire(blocking=False), "the slot of the handshake that timed out came back")
        slots.release()
        self.assertEqual(request(self.port, cert=PKI.member).status, 200, "control")

    def test_the_ca_file_must_hold_exactly_one_certificate(self):
        pem = Path(PKI.ca).read_text(encoding="ascii")
        settings = {**settings_for(0), "ca": str(self.tmp / "bundle.pem")}
        Path(settings["ca"]).write_text(pem, encoding="ascii")
        self.assertIsNone(dashboard_tls.credentials_problem(settings), "control: one certificate")
        Path(settings["ca"]).write_text(pem + pem, encoding="ascii")
        self.assertIn("one certificate expected", dashboard_tls.credentials_problem(settings) or "")

    @unittest.skipUnless(hasattr(ssl, "OP_NO_RENEGOTIATION"), "this ssl module has no OP_NO_RENEGOTIATION (OpenSSL older than 1.1.0h)")
    def test_the_context_refuses_renegotiation(self):
        context = dashboard_tls.make_context(PKI.server, PKI.key_of(PKI.server), PKI.ca)
        self.assertTrue(context.options & ssl.OP_NO_RENEGOTIATION)
        self.assertEqual(context.minimum_version, ssl.TLSVersion.TLSv1_2)


class TlsSettings(unittest.TestCase):
    GOOD = {"cert": "/srv/s.pem", "key": "/srv/s.key", "ca": "/srv/ca.pem", "port": 5165}

    def machine(self, **tls):
        return {"identity": {"team": True, "tls": {**self.GOOD, **tls}}}

    def test_a_good_section_is_read_with_the_default_bind(self):
        settings = dashboard_listen.tls_settings(self.machine())
        self.assertEqual(settings, {**self.GOOD, "bind": "0.0.0.0"})
        self.assertEqual(dashboard_listen.tls_settings(self.machine(bind="127.0.0.1"))["bind"], "127.0.0.1")
        self.assertIsNone(dashboard_listen.tls_settings({"identity": {"team": True}}))
        self.assertIsNone(dashboard_listen.tls_settings({}))

    def test_an_unknown_key_a_missing_key_or_a_bad_value_is_an_error_naming_the_key_only(self):
        for tls, key in (({"extra": 1}, "extra"), ({"port": "5165"}, "port"), ({"port": 80}, "port"), ({"port": 1024}, "port"), ({"port": 5200}, "port"), ({"port": True}, "port"),
                         ({"cert": ""}, "cert"), ({"key": 3}, "key"), ({"ca": None}, "ca"), ({"bind": "not an address"}, "bind")):
            with self.subTest(tls), self.assertRaises(ValueError) as caught:
                dashboard_listen.tls_settings(self.machine(**tls))
            self.assertIn(f"identity.tls.{key}", str(caught.exception))
            self.assertNotIn("not an address", str(caught.exception))
        for key in ("cert", "key", "ca", "port"):
            tls = {name: value for name, value in self.GOOD.items() if name != key}
            with self.subTest(f"missing {key}"), self.assertRaises(ValueError) as caught:
                dashboard_listen.tls_settings({"identity": {"team": True, "tls": tls}})
            self.assertIn(f"identity.tls.{key}: required", str(caught.exception))

    def test_the_manifest_may_not_set_tls(self):
        errors, _warnings = dashboard_listen.validate_dashboard({"identity": {"team": True, "tls": self.GOOD}}, "dashboard (manifest)", narrow_only=True)
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("identity.tls: not allowed in the project manifest", errors[0])
        self.assertEqual(dashboard_listen.validate_dashboard({"identity": {"team": True, "tls": self.GOOD}}, "dashboard (machine config)"), ([], []))

    def test_the_decision_needs_the_team_identity(self):
        manifest_on = {"dashboard": {"identity": {"team": True}}}
        settings, problem = dashboard_listen.tls_decision(manifest_on, self.machine())
        self.assertEqual((settings["port"], problem), (5165, None))   # control: both consent, the listener may start
        self.assertEqual(dashboard_listen.tls_decision({}, self.machine()), (None, None), "this project does not use the team: no listener, no refusal")
        self.assertEqual(dashboard_listen.tls_decision(manifest_on, {}), (None, None), "no tls set: nothing to start")
        for machine in ({"identity": {"tls": self.GOOD}}, {"identity": {"team": False, "tls": self.GOOD}}):
            with self.subTest(machine):
                settings, problem = dashboard_listen.tls_decision(manifest_on, machine)
                self.assertIsNone(settings)
                self.assertIn("dashboard.identity.team is not true", problem)
        settings, problem = dashboard_listen.tls_decision(manifest_on, {"identity": {"team": True, "tls": {**self.GOOD, "extra": 1}}})
        self.assertIsNone(settings)
        self.assertIn("identity.tls.extra", problem)


@needs_openssl
@needs_ssl
class ServeCommand(unittest.TestCase):
    """`dashboard serve` as a process (the explicit two-port mode, the listener beside it): it starts the listener only with the team identity
    on in the manifest AND the machine config and a server certificate that passes `server_credentials_ok`, and otherwise opens no socket on the
    TLS port. The paths of the certificate and its key are private by mode: POSIX."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="skillsync-tls-serve-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        from tests.test_skillsync_dashboard_server import make_project
        self.project = make_project(self.tmp)
        self.manifest = self.project / srv.MANIFEST
        self.manifest.parent.mkdir(parents=True, exist_ok=True)
        self.config = self.tmp / "machine.yaml"
        self.env = {**os.environ, **home_env(self.tmp / "state"), "SKILLSYNC_CONFIG": str(self.config), "PYTHONUTF8": "1"}
        first, second = two_free_ports(free_port)
        taken = {first, second, first + 2, second + 2}   # the automatic port of the prototype origin is the page port + 2: not the one of the listener
        third = next(port for port in port_range() if port not in taken and port not in RESERVED_PORTS and not port_in_use(port))
        self.read_port, self.approve_port, self.tls_port = first, second, third

    def write(self, team_in_manifest: bool, team_on_machine: bool = True, key: Path | None = None, tls: bool = True) -> None:
        self.manifest.write_text("skills: [dashboard]\n" + ("dashboard:\n  identity:\n    team: true\n" if team_in_manifest else ""), encoding="utf-8")
        lines = ["dashboard:", "  identity:", f"    team: {'true' if team_on_machine else 'false'}"]
        if tls:
            lines += ["    tls:", f"      cert: '{PKI.server}'", f"      key: '{key or PKI.key_of(PKI.server)}'", f"      ca: '{PKI.ca}'",
                      f"      port: {self.tls_port}", "      bind: 127.0.0.1"]
        self.config.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def start(self) -> subprocess.Popen:
        command = [sys.executable, str(ROOT / "skillsync"), "dashboard", "serve", str(self.project), "--read-port", str(self.read_port),
                   "--approve-port", str(self.approve_port), "--read-bind", "127.0.0.1", "--approve-bind", "127.0.0.1", "--layer", f"core={ROOT / 'library'}"]
        proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", env=self.env)
        self.addCleanup(release, proc)
        return proc

    def listening(self, port: int) -> bool:
        try:
            socket.create_connection(("127.0.0.1", port), timeout=1).close()
            return True
        except OSError:
            return False

    def wait_started(self, proc) -> bool:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and proc.poll() is None:
            if self.listening(self.read_port):
                return True
            time.sleep(0.2)
        return False

    def blocked(self, proc) -> str:
        out, _err = proc.communicate(timeout=30)
        self.assertEqual(json.loads(out)["status"], "BLOCKED", out)
        self.assertNotEqual(proc.returncode, 0)
        return json.loads(out)["reason"]

    @unittest.skipUnless(POSIX, "the mode 600 check of the server key is POSIX only (the Windows list has its own tests in test_skillsync_identity_server_cert)")
    def test_the_listener_starts_with_the_team_identity_and_good_credentials_and_speaks_tls_only(self):
        self.write(team_in_manifest=True)
        proc = self.start()
        self.assertTrue(self.wait_started(proc), "the server did not start")
        deadline = time.monotonic() + 15
        while not self.listening(self.tls_port) and time.monotonic() < deadline:
            time.sleep(0.2)
        answer = request(self.tls_port)
        self.assertEqual((answer.status, answer.json["scheme"]), (200, "https"))
        with socket.create_connection(("127.0.0.1", self.tls_port), timeout=5) as plain:   # never plain HTTP on this port
            plain.sendall(b"GET /healthz HTTP/1.1\r\nHost: localhost\r\n\r\n")
            plain.settimeout(5)
            try:
                data = plain.recv(100)
            except OSError:
                data = b""
        self.assertNotIn(b"200 OK", data)
        self.assertEqual(request(self.tls_port, "/healthz").status, 200)

    @unittest.skipUnless(POSIX, "the mode 600 check of the server key is POSIX only (the Windows list has its own tests in test_skillsync_identity_server_cert)")
    def test_without_the_machine_consent_serve_is_blocked_and_nothing_listens(self):
        self.write(team_in_manifest=True, team_on_machine=False)
        reason = self.blocked(self.start())
        self.assertIn("dashboard.identity.team is not true", reason)
        self.assertFalse(self.listening(self.tls_port))
        self.assertFalse(self.listening(self.read_port))

    @unittest.skipUnless(POSIX, "the mode 600 check of the server key is POSIX only (the Windows list has its own tests in test_skillsync_identity_server_cert)")
    def test_a_project_without_the_team_identity_starts_without_the_listener(self):
        self.write(team_in_manifest=False)
        proc = self.start()
        self.assertTrue(self.wait_started(proc), "the server did not start")
        time.sleep(1.0)
        self.assertFalse(self.listening(self.tls_port), "no team identity in the manifest: no TLS socket")

    @unittest.skipUnless(POSIX, "the mode 600 check of the server key is POSIX only (the Windows list has its own tests in test_skillsync_identity_server_cert)")
    def test_single_origin_with_the_tls_listener_is_blocked_with_a_message_and_nothing_listens(self):
        self.write(team_in_manifest=True)
        command = [sys.executable, str(ROOT / "skillsync"), "dashboard", "serve", str(self.project), "--single-origin", "--layer", f"core={ROOT / 'library'}"]
        proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", env=self.env)
        self.addCleanup(release, proc)
        reason = self.blocked(proc)
        self.assertIn("--single-origin", reason)
        self.assertIn("TLS", reason)
        self.assertFalse(self.listening(self.tls_port))
        from skillsync_workflow import i18n
        for lang in ("pl", "en"):   # the message exists in both languages
            self.assertIn("single-origin", i18n.t(lang, "identity.tls.singleOrigin"))

    @unittest.skipUnless(POSIX, "the mode 600 check of the server key is POSIX only (the Windows list has its own tests in test_skillsync_identity_server_cert)")
    def test_credentials_that_do_not_pass_block_serve_and_nothing_listens(self):
        stranger = self.tmp / "stranger.key"   # a private key that does not belong to the certificate
        make_key(stranger)
        os.chmod(stranger, 0o600)
        self.write(team_in_manifest=True, key=stranger)
        reason = self.blocked(self.start())
        self.assertIn("does not belong to the certificate", reason)
        self.assertFalse(self.listening(self.tls_port))
        self.assertFalse(self.listening(self.read_port), "serve refused: the plain sockets are not opened either")
        open_key = self.tmp / "open.key"   # the right key, but readable by everybody
        shutil.copy(PKI.key_of(PKI.server), open_key)
        os.chmod(open_key, 0o644)
        self.write(team_in_manifest=True, key=open_key)
        self.assertTrue(self.blocked(self.start()))


if __name__ == "__main__":
    unittest.main()
