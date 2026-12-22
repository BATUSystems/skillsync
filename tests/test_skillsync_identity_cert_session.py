"""The session of a team member from a client certificate (CORE-NOPASS, step B3c): `POST /_identity/cert-session` on the TLS listener, the
fingerprint and the approved registry checked at EVERY request, the roles of the registry at the consent gate.

Real TLS listener and real certificates (helpers of `tests/test_skillsync_identity_tls.py`), a real git repository with the registry
(`identity/team.yaml`, committed), an identity session store in a temporary directory. Every refusal has its positive control in the same test.
Run: `PYTHONPATH=.:tests SKILLSYNC_TEST_DASHBOARD_PORTS=5163-5169 ~/.local/bin/python3.11 -m unittest tests.test_skillsync_identity_cert_session`.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for _entry in (str(ROOT), str(ROOT / "tests")):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from openssl_helpers import needs_openssl  # noqa: E402
from skillsync_workflow.dashboard import http as srv  # noqa: E402
from skillsync_workflow.dashboard import identity  # noqa: E402
from skillsync_workflow.dashboard import registry  # noqa: E402
from skillsync_workflow.dashboard import sessions as ds  # noqa: E402
from skillsync_workflow.dashboard import tls as dashboard_tls  # noqa: E402
from tests import test_skillsync_identity_tls as base  # noqa: E402
from tests.test_skillsync_dashboard_consent_session import RUN2, PageCase  # noqa: E402
from tests.test_skillsync_identity_tls import (NAME, Answer, client_context, der_fingerprint, needs_ssl, needs_validity_dates)  # noqa: E402

ssl = base.ssl
COMMITTER = ("-c", "user.name=Test Committer", "-c", "user.email=committer" + chr(64) + "registry.test", "-c", "commit.gpgsign=false",
             "-c", "core.hooksPath=" + os.devnull)
CERT_PATH = "/_identity/cert-session"


def setUpModule() -> None:
    base.setUpModule()


def tearDownModule() -> None:
    base.tearDownModule()


def send(port, method, path, cert=None, headers=None, body=b"", host=NAME, context=None) -> Answer:
    """One HTTPS request with the given headers (a dict, replaces nothing: sent as given) over a fresh connection."""
    context = context or client_context(cert)
    with socket.create_connection(("127.0.0.1", port), timeout=6) as raw:
        with context.wrap_socket(raw, server_hostname=NAME) as tls:
            lines = [f"{method} {path} HTTP/1.1", f"Host: {host}:{port}", f"Content-Length: {len(body)}", "Connection: close"]
            lines += [f"{key}: {value}" for key, value in (headers or {}).items()]
            tls.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1") + body)
            data, deadline = b"", time.monotonic() + base.TOTAL_SECONDS
            while True:
                chunk = tls.recv(65536)
                if not chunk:
                    break
                data += chunk
                if time.monotonic() > deadline:
                    raise TimeoutError("the answer did not end within %d s" % base.TOTAL_SECONDS)
    if not data:
        raise ssl.SSLEOFError("closed without an answer")
    return Answer(data)


def read_one(tls) -> Answer:
    """One answer from an open connection (head, then `Content-Length` bytes); raises EOFError when the server closed without one."""
    data, deadline = b"", time.monotonic() + base.TOTAL_SECONDS
    while b"\r\n\r\n" not in data:
        chunk = tls.recv(65536)
        if not chunk:
            raise EOFError("the connection was closed")
        data += chunk
        if time.monotonic() > deadline:
            raise TimeoutError("no answer")
    head, _sep, rest = data.partition(b"\r\n\r\n")
    found = [line for line in head.decode("latin-1").split("\r\n") if line.lower().startswith("content-length:")]
    length = int(found[0].partition(":")[2]) if found else None   # no length: the body ends with the connection (HTTP/1.0)
    while length is None or len(rest) < length:
        chunk = tls.recv(65536)
        if not chunk:
            if length is None:
                break
            raise EOFError("the connection was closed inside the body")
        rest += chunk
        if time.monotonic() > deadline:
            raise TimeoutError("the body did not end")
    return Answer(head + b"\r\n\r\n" + (rest if length is None else rest[:length]))


def request_text(port, method, path, headers, body=b"", close=False) -> bytes:
    lines = [f"{method} {path} HTTP/1.1", f"Host: {NAME}:{port}", f"Content-Length: {len(body)}"]
    lines += ["Connection: close"] if close else []
    lines += [f"{key}: {value}" for key, value in (headers or {}).items()]
    return ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1") + body


@needs_openssl
@needs_ssl
class CertSessionCase(base.TlsCase):
    def setUp(self) -> None:
        super().setUp()
        pki = base.PKI
        self.bo = pki.issue(pki.ca, "bo", "email:bo" + chr(64) + "team.test", "clientAuth", cn="Bo")
        self.impostor = pki.issue(pki.ca, "impostor", "email:imp" + chr(64) + "team.test", "clientAuth", cn="Ala")   # CN of a member, not in the registry
        self.layer = self.tmp / "org"
        self.layer.mkdir()
        self.git("init", "-q")
        self.team_on = [True]
        self.write_registry({"Ala": (pki.member, ["approver"]), "Bo": (self.bo, ["developer"])})
        server_id = self.board._tabs.server_id
        (self.tmp / "machine" / "identity").mkdir(parents=True, mode=0o700)
        self.store = ds.IdentitySessionStore(identity.IdentityStore(self.tmp / "machine" / "identity"), server_id)
        self.kit.app.identity_sessions = self.store
        self.server.registry_provider = lambda: registry.read_registry(self.layer)
        self.server.team_check = lambda: self.team_on[0]
        self.origin = f"https://{NAME}:{self.port}"

    def git(self, *arguments):
        process = subprocess.run(["git", *COMMITTER, *arguments], cwd=str(self.layer), capture_output=True, text=True, timeout=60)
        self.assertEqual(process.returncode, 0, process.stderr)

    def write_registry(self, members: dict, commit: bool = True) -> None:
        lines = ["schema: 1", "members:"]
        for name, (cert, roles) in members.items():
            lines += [f"  - name: {name}", f"    fingerprint: {der_fingerprint(cert)}", "    added: 2026-12-01", f"    roles: [{', '.join(roles)}]"]
        target = self.layer / registry.REGISTRY_PATH
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("\n".join(lines) + "\n", encoding="utf-8")
        if commit:
            self.git("add", "-A")
            self.git("commit", "-q", "-m", "registry")

    def page_headers(self, **extra) -> dict:
        headers = {"X-Status-Board": "1", "Content-Type": "application/json", "Origin": self.origin, "Sec-Fetch-Site": "same-origin"}
        headers.update(extra)
        return {key: value for key, value in headers.items() if value is not None}

    def sign_in(self, cert, **override) -> Answer:
        return send(self.port, "POST", CERT_PATH, cert, self.page_headers(**override), b"{}")

    def cookie_of(self, answer: Answer) -> str:
        return answer.headers["set-cookie"].split(";", 1)[0]

    def csrf_of(self, answer: Answer) -> str:
        return answer.json["csrf"]

    def session_status(self, cert, cookie) -> int:
        """200 when `/_api/v1/session` shows a signed-in user (the route answers 200 with `user: null` for no session, so that is 401 here)."""
        answer = send(self.port, "GET", "/_api/v1/session", cert, {"Cookie": cookie, "Sec-Fetch-Site": "same-origin"})
        return 200 if answer.status == 200 and (answer.json or {}).get("user") else (answer.status if answer.status != 200 else 401)


@needs_openssl
@needs_ssl
class CertSessionTests(CertSessionCase):
    def test_a_member_certificate_makes_a_session_with_a_host_cookie(self):
        answer = self.sign_in(base.PKI.member)
        self.assertEqual(answer.status, 200, answer.json)
        cookie_header = answer.headers["set-cookie"]
        self.assertTrue(cookie_header.startswith("__Host-"), cookie_header)
        for part in ("Secure", "HttpOnly", "SameSite=Strict", "Path=/"):
            self.assertIn(part, cookie_header)
        self.assertNotIn("Domain", cookie_header)
        self.assertIn("approver", answer.json["user"]["roles"])
        self.assertEqual(self.session_status(base.PKI.member, self.cookie_of(answer)), 200)   # the session answers on the same certificate

    def test_a_connection_without_a_certificate_gets_401_cert_required(self):
        answer = self.sign_in(None)
        self.assertEqual((answer.status, answer.json["code"]), (401, "cert_required"))
        self.assertEqual(self.sign_in(base.PKI.member).status, 200)   # control

    def test_a_certificate_of_the_ca_that_is_not_in_the_registry_is_refused(self):   # M-a
        self.assertEqual(self.sign_in(base.PKI.member).status, 200)   # control
        answer = self.sign_in(self.impostor)
        self.assertEqual((answer.status, answer.json["code"]), (403, "not_a_member"))
        self.assertNotIn("set-cookie", answer.headers)

    def test_the_common_name_of_a_member_is_not_an_identity(self):   # M-c
        self.assertEqual(self.sign_in(base.PKI.member).status, 200)   # control: Ala by fingerprint
        answer = self.sign_in(self.impostor)   # CN=Ala, another certificate
        self.assertEqual((answer.status, answer.json["code"]), (403, "not_a_member"))

    def test_a_registry_that_is_not_the_approved_revision_gives_no_session(self):   # M-b
        self.assertEqual(self.sign_in(base.PKI.member).status, 200)   # control: the committed registry
        self.write_registry({"Ala": (base.PKI.member, ["approver"]), "Bo": (self.bo, ["developer"]), "Imp": (self.impostor, ["approver"])}, commit=False)
        for cert in (self.impostor, base.PKI.member):   # a dirty file: nobody gets in, the impostor above all
            answer = self.sign_in(cert)
            self.assertEqual((answer.status, answer.json["code"]), (403, "registry_unavailable"))
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "approved")
        self.assertEqual(self.sign_in(self.impostor).status, 200)   # control: committed = in

    def test_a_certificate_without_client_auth_never_reaches_a_session(self):   # M-d
        self.assertEqual(self.sign_in(base.PKI.member).status, 200)
        with self.assertRaises((ssl.SSLError, OSError)):
            self.sign_in(base.PKI.server_only)

    @needs_validity_dates
    def test_an_expired_certificate_never_reaches_a_session(self):   # M-e
        self.assertEqual(self.sign_in(base.PKI.member).status, 200)
        with self.assertRaises((ssl.SSLError, OSError)):
            self.sign_in(base.PKI.expired)

    def test_a_member_removed_from_the_registry_loses_the_session_at_the_next_request(self):
        answer = self.sign_in(base.PKI.member)
        cookie = self.cookie_of(answer)
        self.assertEqual(self.session_status(base.PKI.member, cookie), 200)
        self.write_registry({"Bo": (self.bo, ["developer"])})
        self.assertEqual(self.session_status(base.PKI.member, cookie), 401)

    def test_the_cookie_without_the_certificate_or_with_another_one_is_401(self):
        answer_a = self.sign_in(base.PKI.member)
        cookie = self.cookie_of(answer_a)
        self.assertEqual(self.session_status(base.PKI.member, cookie), 200)   # control
        self.assertEqual(self.session_status(None, cookie), 401)
        again = self.sign_in(base.PKI.member)   # a new session: the one above ended with the foreign use
        cookie = self.cookie_of(again)
        self.assertEqual(self.session_status(self.bo, cookie), 401)   # a member too, but not the owner of the cookie
        self.assertEqual(self.session_status(base.PKI.member, cookie), 401, "the session is over after a foreign use")

    def test_the_team_switched_off_ends_the_sessions(self):
        cookie = self.cookie_of(self.sign_in(base.PKI.member))
        self.assertEqual(self.session_status(base.PKI.member, cookie), 200)
        self.team_on[0] = False
        self.assertEqual(self.session_status(base.PKI.member, cookie), 401)
        self.assertEqual(self.sign_in(base.PKI.member).status, 403)

    def test_a_wrong_origin_is_refused(self):
        self.assertEqual(self.sign_in(base.PKI.member).status, 200)   # control
        for label, override in (("another origin", {"Origin": "https://evil.example"}), ("http origin", {"Origin": f"http://{NAME}:{self.port}"}),
                                ("no origin", {"Origin": None}), ("no CSRF header", {"X-Status-Board": None}),
                                ("cross-site", {"Sec-Fetch-Site": "cross-site"})):
            with self.subTest(label):
                self.assertEqual(self.sign_in(base.PKI.member, **override).status, 403)

    def test_the_route_does_not_exist_on_the_loopback_http_socket(self):
        pki = base.PKI
        self.assertEqual(self.sign_in(pki.member).status, 200)   # control: the TLS socket
        plain, port = base.bind_free(lambda number: srv.make_server(self.board, "127.0.0.1", number, proto_app=self.kit.app), base.free_port)
        threading.Thread(target=plain.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()
        self.addCleanup(plain.server_close)
        self.addCleanup(plain.shutdown)
        import http.client
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        connection.request("POST", CERT_PATH, b"{}", {**self.page_headers(Origin=f"http://127.0.0.1:{port}"), "Host": f"127.0.0.1:{port}"})
        status = connection.getresponse().status
        connection.close()
        self.assertIn(status, (403, 404))

    def test_other_methods_and_paths_are_not_open_on_the_listener(self):
        self.assertEqual(send(self.port, "GET", CERT_PATH, base.PKI.member, self.page_headers()).status, 405)
        self.assertEqual(send(self.port, "POST", "/_identity/session", base.PKI.member, self.page_headers(), b"{}").status, 404)
        self.assertEqual(send(self.port, "POST", "/_identity/pair", base.PKI.member, self.page_headers(), b"{}").status, 404)

    def test_the_consent_gate_follows_the_role_of_the_registry(self):
        pki = base.PKI

        def approve(cert, answer):
            headers = self.page_headers(Cookie=self.cookie_of(answer), **{"X-Skillsync-CSRF": self.csrf_of(answer)})
            return send(self.port, "POST", "/api/approve", cert, headers, json.dumps({"target": "spec", "file": "x.md", "sha": "0" * 40}).encode())

        ala, bo = self.sign_in(pki.member), self.sign_in(self.bo)
        self.assertEqual((ala.status, bo.status), (200, 200))
        self.assertEqual((approve(self.bo, bo).status, approve(self.bo, bo).json["code"]), (403, "forbidden_role"))
        passed = approve(pki.member, ala)
        self.assertNotEqual(passed.json.get("code"), "forbidden_role", passed.json)   # control: the approver passes the gate (the body is no real consent)
        self.assertNotEqual(passed.json.get("code"), "consent_context", passed.json)
        self.assertNotIn(passed.status, (401,))
        # without a session no endpoint gives a consent
        headers = self.page_headers(**{"X-Skillsync-CSRF": "x"})
        self.assertEqual(send(self.port, "POST", "/api/approve", pki.member, headers, b"{}").status, 401)


@needs_openssl
@needs_ssl
class RegistryChangesAreSeenAtTheNextRequest(CertSessionCase):
    """A member removed by a new commit of the registry is out at the next request: on another connection, on the SAME connection and on a
    resumed TLS session; a registry that cannot be read refuses but does not delete the session."""

    def status_on(self, tls, cookie) -> int:
        tls.sendall(request_text(self.port, "GET", "/_api/v1/session", {"Cookie": cookie, "Sec-Fetch-Site": "same-origin"}))
        answer = read_one(tls)
        self.last_connection_header = answer.headers.get("connection", "").lower()
        return 200 if answer.status == 200 and (answer.json or {}).get("user") else (answer.status if answer.status != 200 else 401)

    def open(self, cert, session=None, context=None):
        raw = socket.create_connection(("127.0.0.1", self.port), timeout=6)
        self.addCleanup(raw.close)
        tls = (context or client_context(cert)).wrap_socket(raw, server_hostname=NAME, session=session)   # a session is resumed only in the context that took it
        self.addCleanup(tls.close)
        return tls

    def test_the_http_server_closes_every_connection_after_one_answer(self):
        cookie = self.cookie_of(self.sign_in(base.PKI.member))
        tls = self.open(base.PKI.member)
        self.assertEqual(self.status_on(tls, cookie), 200)
        with self.assertRaises((EOFError, OSError)):   # no second request on the connection: nothing outlives a change of the registry that way
            tls.sendall(request_text(self.port, "GET", "/healthz", {}))
            read_one(tls)

    def test_two_requests_on_one_keep_alive_connection_see_the_removal_between_them(self):
        cookie = self.cookie_of(self.sign_in(base.PKI.member))
        with mock.patch.object(dashboard_tls.TlsHandler, "protocol_version", "HTTP/1.1"):   # the connection lives on after an answer
            tls = self.open(base.PKI.member)
            self.assertEqual(self.status_on(tls, cookie), 200, "control: the member is in on the first request")
            if self.last_connection_header == "close":
                self.skipTest("the handler of this route closes the connection after its answer even under HTTP/1.1: no second request can use it")
            self.write_registry({"Bo": (self.bo, ["developer"])})   # a new commit of the registry: Ala is out
            self.assertEqual(self.status_on(tls, cookie), 401, "the second request of the same connection is not signed in")

    def test_a_resumed_tls_session_does_not_keep_a_removed_member_in(self):
        context = client_context(base.PKI.member)   # one context: the ticket is valid only there
        first = self.open(base.PKI.member, context=context)
        cookie = self.cookie_of(self.sign_in(base.PKI.member))
        self.assertEqual(self.status_on(first, cookie), 200)   # reading the answer lets the client take the session ticket (TLS 1.3)
        ticket = first.session
        first.close()
        resumed = self.open(base.PKI.member, session=ticket, context=context)
        if not resumed.session_reused:
            self.skipTest("this ssl module did not resume the TLS session (no ticket was issued or accepted): the resumption cannot be exercised here")
        self.assertEqual(self.status_on(resumed, cookie), 200, "control: the resumed connection of a member is signed in")
        resumed.close()
        self.write_registry({"Bo": (self.bo, ["developer"])})
        again = self.open(base.PKI.member, session=ticket, context=context)
        self.assertEqual(self.status_on(again, cookie), 401)
        again.close()
        refused = self.open(base.PKI.member, session=ticket, context=context)
        refused.sendall(request_text(self.port, "POST", CERT_PATH, self.page_headers(), b"{}"))
        answer = read_one(refused)
        self.assertEqual((answer.status, answer.json["code"]), (403, "not_a_member"))

    def test_a_registry_that_cannot_be_read_refuses_but_does_not_delete_the_session_and_a_removal_does(self):
        cookie = self.cookie_of(self.sign_in(base.PKI.member))
        self.assertEqual((self.session_status(base.PKI.member, cookie), self.store.count()), (200, 1))
        committed = (self.layer / registry.REGISTRY_PATH).read_text(encoding="utf-8")
        self.write_registry({"Ala": (base.PKI.member, ["approver"]), "Bo": (self.bo, ["developer"]), "New": (self.impostor, ["developer"])}, commit=False)
        self.assertEqual(self.session_status(base.PKI.member, cookie), 401, "a dirty registry vouches for nobody")
        self.assertEqual(self.store.count(), 1, "the session was not deleted: the registry was not decided")
        (self.layer / registry.REGISTRY_PATH).write_text(committed, encoding="utf-8")   # the file is as committed again
        self.assertEqual(self.session_status(base.PKI.member, cookie), 200, "the same session works again when the registry is readable")
        self.server.registry_provider = lambda: {"state": "no-git", "reason": "git-failed", "members": []}   # git cannot be read (no git, a timeout)
        self.assertEqual((self.session_status(base.PKI.member, cookie), self.store.count()), (401, 1))
        self.server.registry_provider = lambda: registry.read_registry(self.layer)
        self.assertEqual(self.session_status(base.PKI.member, cookie), 200)
        self.write_registry({"Bo": (self.bo, ["developer"])})   # a committed removal: the approved registry does not list the certificate
        self.assertEqual((self.session_status(base.PKI.member, cookie), self.store.count()), (401, 0), "the session is deleted")
        self.write_registry({"Ala": (base.PKI.member, ["approver"]), "Bo": (self.bo, ["developer"])})
        self.assertEqual(self.session_status(base.PKI.member, cookie), 401, "a member put back needs a new session")

    def test_a_certificate_keeps_at_most_four_sessions_and_the_others_are_not_touched(self):
        bo_cookie = self.cookie_of(self.sign_in(self.bo))
        cookies = [self.cookie_of(self.sign_in(base.PKI.member)) for _ in range(ds.IDENTITY_PER_CERT + 1)]
        self.assertEqual(self.session_status(base.PKI.member, cookies[0]), 401, "the oldest session of the certificate ended")
        for cookie in cookies[1:]:
            self.assertEqual(self.session_status(base.PKI.member, cookie), 200)
        self.assertEqual(self.session_status(self.bo, bo_cookie), 200, "the session of another member stays")


@needs_openssl
@needs_ssl
class LimitsOfTheSignIn(CertSessionCase):
    def test_the_failures_of_a_revoked_certificate_do_not_lock_the_members_out(self):
        for _ in range(8):   # control of the rule: a request without a certificate is not a failure of any member
            self.assertEqual(self.sign_in(None).status, 401)
        codes = [self.sign_in(self.impostor).status for _ in range(identity.PAIR_MAX_FAILURES)]
        self.assertEqual(codes, [403] * identity.PAIR_MAX_FAILURES, "the certificate is refused as long as it is not blocked")
        locked = self.sign_in(self.impostor)
        self.assertEqual((locked.status, locked.json["code"]), (429, "cert_limited"), "control: the certificate that failed 5 times is blocked")
        audit = (Path(self.store.pairings.directory) / "audit.jsonl").read_text(encoding="utf-8")
        self.assertIn('"identity_cert_refused"', audit)
        self.assertIn('"cert_limited"', audit)
        self.assertNotIn("identity_pair_refused", audit, "the limit of the certificate has its own event: there is nothing to pair")
        self.assertNotIn("pair", locked.json.get("error", ""), "the text does not send the member to `identity pair`")
        for _ in range(2):   # six refusals of the revoked certificate, and the members still sign in (the same client address)
            self.assertEqual(self.sign_in(base.PKI.member).status, 200)
            self.assertEqual(self.sign_in(self.bo).status, 200)

    def test_a_member_still_signs_in_after_thirty_failures_of_strangers_from_the_same_address(self):
        handler = SimpleNamespace(app=self.kit.app, client_address=("127.0.0.1", 1))
        by_address = srv.Handler._cert_limiters(handler, "ab" * 32)[1]
        for _ in range(srv.CERT_ADDRESS_FAILURES):   # the failures of other certificates behind the same address
            by_address.fail()
        self.assertTrue(by_address.blocked(), "control: the limit of the address is reached")
        stranger = self.sign_in(self.impostor)   # a certificate that is not in the registry meets the limit of the address
        self.assertEqual((stranger.status, stranger.json["code"]), (429, "cert_limited"))
        self.assertEqual(self.sign_in(base.PKI.member).status, 200, "a member is never refused by the limit of the address")
        self.assertEqual(self.sign_in(self.bo).status, 200)

    def test_the_failures_are_counted_for_certificates_outside_the_registry_only(self):
        handler = SimpleNamespace(app=self.kit.app, client_address=("127.0.0.1", 1))
        by_address = srv.Handler._cert_limiters(handler, "ab" * 32)[1]
        before = len(by_address._failures)
        self.assertEqual(self.sign_in(base.PKI.member).status, 200)
        self.assertEqual(len(by_address._failures), before, "a member does not count")
        self.assertEqual(self.sign_in(self.impostor).status, 403)
        self.assertEqual(len(by_address._failures), before + 1, "control: a stranger does")

    def test_the_table_of_limiters_drops_the_oldest_unblocked_entries_and_no_more_than_the_excess(self):
        app = SimpleNamespace()
        table = {("fp", str(index)): identity.PairLimiter() for index in range(2048 + 5)}
        vars(app)["identity_cert_limiters"] = table
        table[("fp", "100")].fail()
        table[("fp", "100")].fail()   # a stranger with two failures, not blocked, not among the oldest
        handler = SimpleNamespace(app=app, client_address=("192.0.2.9", 1))
        srv.Handler._cert_limiters(handler, "ef" * 32)
        self.assertEqual([key for key in table if key[0] == "fp" and key[1] in "01234" and len(key[1]) == 1], [], "the 5 oldest are gone")
        self.assertIn(("fp", "5"), table, "the sixth is the next in line: not more than the excess is dropped")
        self.assertEqual(len(table[("fp", "100")]._failures), 2, "the counters of the other entries are not zeroed")
        self.assertEqual(len(table), 2048 + 2, "the new certificate and the address are added")

    def test_the_limiters_are_one_per_certificate_and_one_per_address(self):
        handler = SimpleNamespace(app=SimpleNamespace(), client_address=("192.0.2.7", 1234))
        first, second = "ab" * 32, "cd" * 32
        a_fp, a_ip = srv.Handler._cert_limiters(handler, first)
        b_fp, b_ip = srv.Handler._cert_limiters(handler, second)
        self.assertIsNot(a_fp, b_fp)
        self.assertIs(a_ip, b_ip, "one limiter for the address, whatever the certificate")
        self.assertIs(srv.Handler._cert_limiters(handler, first)[0], a_fp)
        other = SimpleNamespace(app=handler.app, client_address=("192.0.2.8", 1))
        self.assertIsNot(srv.Handler._cert_limiters(other, first)[1], a_ip)
        self.assertGreater(srv.CERT_ADDRESS_FAILURES, identity.PAIR_MAX_FAILURES, "members behind one address are not locked by one revoked certificate")


@needs_openssl
@needs_ssl
class StoreFailuresAndLimits(CertSessionCase):
    def test_a_store_that_refuses_the_session_gives_503_identity_store_not_500(self):
        error = srv.PrototypeServerError(503, "session_unavailable", "the session could not be stored; try again")
        with mock.patch.object(self.store, "create", side_effect=error):
            answer = self.sign_in(base.PKI.member)
        self.assertEqual((answer.status, answer.json["code"]), (503, "identity_store"))
        self.assertEqual(self.sign_in(base.PKI.member).status, 200, "control: the store works again")

    def test_a_session_of_the_owner_never_pushes_a_certificate_session_out(self):
        fingerprints = ["%02x" % (index + 1) * 32 for index in range(9)]
        kept = [self.store.create(ds.CERT_PAIRING, "cert", fingerprint=fingerprint) for fingerprint in fingerprints for _ in range(4)]
        self.assertEqual(len(kept), 36, "more than the limit of the owner sessions")
        owner = [self.store.create("a" * 12, "owner") for _ in range(ds.IDENTITY_PER_SERVER)]
        self.assertTrue(all(self.store.lookup(item.token) is item for item in kept), "no certificate session was ended by an owner session")
        self.store.create("a" * 12, "owner")   # beyond its own limit: the oldest OWNER session ends
        self.assertIsNone(self.store.lookup(owner[0].token))
        self.assertTrue(all(self.store.lookup(item.token) is item for item in kept))

    def test_the_certificate_sessions_have_a_ceiling_of_their_own(self):
        self.assertEqual(ds.IDENTITY_CERT_MAX, 256)
        with mock.patch.object(ds, "IDENTITY_CERT_MAX", 6), mock.patch.object(ds, "IDENTITY_PER_CERT", 4):
            made = [self.store.create(ds.CERT_PAIRING, "cert", fingerprint="%02x" % (index + 1) * 32) for index in range(8)]
        alive = [item for item in made if self.store.lookup(item.token) is item]
        self.assertEqual(len(alive), 6)
        self.assertEqual(alive, made[2:], "the oldest ones ended")


@needs_openssl
@needs_ssl
class ServedProjectDecidesTheRegistry(CertSessionCase):
    """No `registry_provider`: the production path (`_team_registry` -> `_org_layer`) with two organisation layers, the process standing in project A."""

    def test_a_member_of_the_registry_of_another_project_gets_no_session_here(self):
        from skillsync_workflow import layers
        pki = base.PKI
        org_a, org_b = self.tmp / "org-a-dir", self.tmp / "org-b-dir"
        for directory, members in ((org_a, {"Ala": (pki.member, ["approver"])}), (org_b, {"Bo": (self.bo, ["developer"])})):
            self.layer = directory
            directory.mkdir()
            self.git("init", "-q")
            self.write_registry(members)
        project_a = self.tmp / "project-a"
        project_a.mkdir()
        raw = {"layers": [{"id": "org-a", "kind": "org", "path": str(org_a)}, {"id": "org-b", "kind": "org", "path": str(org_b)}],
               "layer_rules": [{"match": [str(project_a)], "use": ["org-a"]}, {"match": [str(self.root)], "use": ["org-b"]}]}
        config = layers.parse_machine_config(raw, self.tmp / "machine.yaml", exists=False)
        self.server.registry_provider = None   # the production path
        previous = os.getcwd()
        os.chdir(project_a)   # the cwd of the process is the project A; the server serves the project of `self.root` (B)
        self.addCleanup(os.chdir, previous)
        with mock.patch.object(registry.layers, "load_machine_config", return_value=config):
            self.assertEqual(self.sign_in(self.bo).status, 200, "control: a member of the registry of the served project signs in")
            answer = self.sign_in(base.PKI.member)
            self.assertEqual((answer.status, answer.json["code"]), (403, "not_a_member"), "a member of the registry of project A does not")
            self.assertNotIn("set-cookie", answer.headers)


@needs_openssl
@needs_ssl
class ApprovalByCertificate(PageCase):
    """A real consent of an approver session of the team (the page of `PageCase` with its spec, plan and fake CLI, and the TLS listener beside it
    on the same board): the trail and the audit name the member and the certificate, and nothing more of it."""

    def setUp(self) -> None:
        super().setUp()
        pki = base.PKI
        self.layer = self.tmp / "org"
        self.layer.mkdir()
        self.git("init", "-q")
        (self.layer / "identity").mkdir()
        lines = ["schema: 1", "members:", "  - name: Ala", f"    fingerprint: {der_fingerprint(pki.member)}", "    added: 2026-12-01", "    roles: [approver]"]
        (self.layer / registry.REGISTRY_PATH).write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "registry")
        self.tls_server, self.tls_port = base.bind_free(
            lambda number: dashboard_tls.open_tls_server(self.board, base.settings_for(number), self.kit.app), base.free_port)
        threading.Thread(target=self.tls_server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()
        self.addCleanup(self.stop_tls)
        self.tls_server.registry_provider = lambda: registry.read_registry(self.layer)
        self.tls_server.team_check = lambda: True
        (self.tmp / "machine" / "identity").mkdir(parents=True, mode=0o700)
        self.sessions = ds.IdentitySessionStore(identity.IdentityStore(self.tmp / "machine" / "identity"), self.board._tabs.server_id)
        self.kit.app.identity_sessions = self.sessions
        self.origin = f"https://{NAME}:{self.tls_port}"

    def stop_tls(self) -> None:
        self.tls_server.shutdown()
        self.tls_server.server_close()

    def git(self, *arguments) -> None:
        process = subprocess.run(["git", *COMMITTER, *arguments], cwd=str(self.layer), capture_output=True, text=True, timeout=60)
        self.assertEqual(process.returncode, 0, process.stderr)

    def test_the_trail_and_the_audit_name_the_member_and_twelve_characters_of_the_certificate(self):
        pki = base.PKI
        offer = self.offer_data   # the spec offered by the page (read on the plain page socket)
        headers = {"X-Status-Board": "1", "Content-Type": "application/json", "Origin": self.origin, "Sec-Fetch-Site": "same-origin"}
        signed = send(self.tls_port, "POST", CERT_PATH, pki.member, headers, b"{}")
        self.assertEqual(signed.status, 200, signed.json)
        cookie = signed.headers["set-cookie"].split(";", 1)[0]
        consent = {**headers, "Cookie": cookie, "X-Skillsync-CSRF": signed.json["csrf"]}
        done = send(self.tls_port, "POST", "/api/approve", pki.member, consent, json.dumps(offer).encode("utf-8"))
        self.assertEqual((done.status, done.json.get("word")), (200, "GO plan"), done.json)
        entry = self.entries(RUN2)[-1]
        self.assertEqual((entry["identity"], entry["by"], entry["role"], entry["source"]), ("cert", "id:ala", "approver", "dashboard"))
        trail = (self.root / srv.RUNS_DIR / RUN2 / srv.RUN_APPROVALS).read_text(encoding="utf-8")
        fingerprint = der_fingerprint(pki.member)
        self.assertNotIn(fingerprint[:16], trail, "the trail names the account, not the certificate")
        self.assertNotIn(cookie.partition("=")[2], trail)
        run_audit = "\n".join(json.dumps(line) for line in self.kit.audit())
        self.assertIn(fingerprint[:12], run_audit, "the audit of the consent names the certificate by its first 12 characters")
        self.assertNotIn(fingerprint[:13], run_audit)
        machine_audit = (Path(self.sessions.pairings.directory) / "audit.jsonl").read_text(encoding="utf-8")
        self.assertIn(fingerprint[:12], machine_audit)
        self.assertNotIn(fingerprint[:13], machine_audit, "only 12 characters of the certificate are written")
        self.assertIn("identity_cert_session", machine_audit)
        # control: the same consent without the cookie of the session is refused and writes nothing more
        count = len(self.entries(RUN2))
        refused = send(self.tls_port, "POST", "/api/approve", pki.member, headers, json.dumps(offer).encode("utf-8"))
        self.assertEqual(refused.status, 401)
        self.assertEqual(len(self.entries(RUN2)), count)

    def consent_with_registry_reads(self, reads_with_member: int | None) -> tuple:
        """A consent of the signed-in approver while the registry answers with the member for the first `reads_with_member` reads of the consent
        request (None = always) and without him afterwards; `(answer, number of entries of the trail added)`."""
        pki = base.PKI
        headers = {"X-Status-Board": "1", "Content-Type": "application/json", "Origin": self.origin, "Sec-Fetch-Site": "same-origin"}
        approved = registry.read_registry(self.layer)
        self.tls_server.registry_provider = lambda: approved   # the seam of an earlier call must not answer the sign-in of this one
        signed = send(self.tls_port, "POST", CERT_PATH, pki.member, headers, b"{}")
        self.assertEqual(signed.status, 200, signed.json)
        consent = {**headers, "Cookie": signed.headers["set-cookie"].split(";", 1)[0], "X-Skillsync-CSRF": signed.json["csrf"]}
        approved = registry.read_registry(self.layer)
        reads = [0]

        def provider():
            reads[0] += 1
            if reads_with_member is None or reads[0] <= reads_with_member:
                return approved
            return {**approved, "members": []}   # the approved registry NOW does not list him: the removal came between the gate and the write

        self.tls_server.registry_provider = provider
        before = len(self.entries(RUN2))
        done = send(self.tls_port, "POST", "/api/approve", pki.member, consent, json.dumps(self.offer_data).encode("utf-8"))
        return done, len(self.entries(RUN2)) - before, reads[0]

    def test_a_consent_is_not_written_for_a_member_removed_from_the_registry_after_the_gate(self):   # review r3 F2
        refused, written, _reads = self.consent_with_registry_reads(1)   # the gate (first read) lets him in, the check at the write (second read) does not
        self.assertIn(refused.status, (401, 403), refused.json)
        self.assertEqual(written, 0, "nothing is written for a member who is not in the approved registry at the moment of the write")
        # control (after the refusal, which wrote nothing, so the word is still open): in the registry at every read, the consent is written
        done, written, reads = self.consent_with_registry_reads(None)
        self.assertEqual((done.status, written), (200, 1), done.json)
        self.assertGreaterEqual(reads, 2, "the write path reads the registry again after the gate (the memo of the request is dropped)")


class RecheckDropsTheMemoOfTheRequest(unittest.TestCase):   # no openssl, no TLS: the same bytes of logic on every machine
    """`TlsHandler._consent_recheck` (review r3 F2) drops the memo of the registry read of the request before the checks of the base class."""

    def test_the_memo_is_gone_when_the_base_recheck_runs_and_its_answer_is_returned(self):
        handler = object.__new__(dashboard_tls.TlsHandler)   # no connection: only the dictionary of the instance and the method are used
        handler.__dict__["_member_memo"] = ({"name": "Ala"}, True)
        seen = []

        def base_recheck(_self, gate):
            seen.append(("_member_memo" in _self.__dict__, gate))
            return (403, "forbidden_role", "key")

        gate = {"session": None}
        with mock.patch.object(srv.Handler, "_consent_recheck", base_recheck):
            result = handler._consent_recheck(gate)
        self.assertEqual(seen, [(False, gate)], "the base class runs with no memo: its session lookup reads the registry again")
        self.assertEqual(result, (403, "forbidden_role", "key"))
        self.assertNotIn("_member_memo", handler.__dict__)
        # control: the memo of a request is kept by the member state until the recheck (one read per request)
        calls = []
        with mock.patch.object(srv.Handler, "_cert_member_state", lambda _self: calls.append(1) or ({"name": "Ala"}, True)):
            handler._cert_member_state()
            handler._cert_member_state()
        self.assertEqual(len(calls), 1, "control: the memo works between the rechecks")


class OwnerCookieOnTheLoopbackSocket(unittest.TestCase):   # no openssl, no TLS: a stub of the handler and a real store of sessions
    """`Handler._identity_lookup` (context `local`, review r3 F1): only a session whose source is `owner` is the owner of this computer; the
    session of a certificate (its token is no secret from the member's own browser) must not ride on the `skillsync_id_<serverId>` cookie."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        directory = Path(self._tmp.name) / "identity"
        directory.mkdir(mode=0o700)
        self.store = ds.IdentitySessionStore(identity.IdentityStore(directory), "0123456789abcdef")
        self.tabs = SimpleNamespace(server_id=self.store.server_id)
        self.fingerprint = "ab" * 32   # the fingerprint of a certificate that this store knows only as 64 hex characters

    def stub(self, token, site="same-origin"):
        from email.message import Message
        headers = Message()
        headers["Cookie"] = f"{self.store.cookie_name}={token}"
        headers["Sec-Fetch-Site"] = site
        return SimpleNamespace(
            headers=headers, tabs=self.tabs, _context=lambda: "local", _identity_possible=lambda: True, _identity_logged_out=lambda: False,
            _identity_sessions=lambda: self.store, _cookie_values=lambda name: srv.Handler._cookie_values(handler_of(headers), name))

    def test_the_cookie_of_the_owner_is_honoured_and_a_certificate_session_in_it_is_not(self):
        owner = self.store.create("a" * 12, "owner")
        cert = self.store.create(ds.CERT_PAIRING, "cert", fingerprint=self.fingerprint)
        self.assertIsNotNone(self.store.lookup(cert.token), "the certificate session itself is alive in the store")
        with mock.patch.object(self.store, "pairing_alive", return_value=True):   # the pairing of the owner exists on this machine
            found = srv.Handler._identity_lookup(self.stub(owner.token))
            self.assertIsNotNone(found, "control: a session of the owner on the local socket is honoured")
            self.assertIs(found[0], owner)
            self.assertIsNone(srv.Handler._identity_lookup(self.stub(cert.token)), "a certificate session is never the owner of the loopback socket")
        self.assertIs(self.store.lookup(cert.token), cert, "it is not even ended by the refusal: it stays the session of its certificate")


def handler_of(headers):
    """A bare object with `headers`, to run `Handler._cookie_values` on."""
    return SimpleNamespace(headers=headers)


if __name__ == "__main__":
    import unittest
    unittest.main()
