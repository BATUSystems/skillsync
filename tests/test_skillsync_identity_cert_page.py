"""The status page on the TLS listener of the team (CORE-NOPASS, step B3d): every read needs a live `cert` session, the shell of the page carries no data,
the link, the frame, the handover, the prototypes and the stream are off, the consents come only from an approver session.

Real TLS listener beside the plain page socket of `PageCase` (the demo project with its spec, plan and fake CLI), real certificates (helpers of
`tests/test_skillsync_identity_tls.py`), a real git repository with the registry. Every refusal has its positive control in the same test.
Run: `PYTHONPATH=.:tests SKILLSYNC_TEST_DASHBOARD_PORTS=5181-5189 ~/.local/bin/python3.11 -m unittest tests.test_skillsync_identity_cert_page`.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _entry in (str(ROOT), str(ROOT / "tests")):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from openssl_helpers import needs_openssl  # noqa: E402
from skillsync_workflow import i18n  # noqa: E402
from skillsync_workflow.dashboard import identity  # noqa: E402
from skillsync_workflow.dashboard import registry  # noqa: E402
from skillsync_workflow.dashboard import sessions as ds  # noqa: E402
from skillsync_workflow.dashboard import tls as dashboard_tls  # noqa: E402
from tests import test_skillsync_identity_tls as base  # noqa: E402
from tests.test_skillsync_dashboard_consent_session import RUN2, PageCase  # noqa: E402
from tests.test_skillsync_identity_cert_session import CERT_PATH, COMMITTER, send  # noqa: E402
from tests.test_skillsync_identity_tls import NAME, Answer, der_fingerprint, needs_ssl  # noqa: E402

ssl = base.ssl
MARKER = "demo-etap-1"   # the plan of the demo project: in every status of it, in no shell of the page
PAGE_ASSETS = Path(ROOT) / "library" / "skills" / "dashboard" / "assets"


def setUpModule() -> None:
    base.setUpModule()


def tearDownModule() -> None:
    base.tearDownModule()


@needs_openssl
@needs_ssl
class CertPageCase(PageCase):
    """The plain page socket (`PageCase`) and the TLS listener over the SAME board: Ala (approver) and Bo (developer) are in the registry."""

    def setUp(self) -> None:
        super().setUp()
        pki = base.PKI
        self.bo = pki.issue(pki.ca, "bo", "email:bo" + chr(64) + "team.test", "clientAuth", cn="Bo")
        self.stranger = pki.issue(pki.ca, "stranger", "email:str" + chr(64) + "team.test", "clientAuth", cn="Str")   # the team CA signed it, the registry does not list it
        self.layer = self.tmp / "org"
        self.layer.mkdir()
        self.git("init", "-q")
        self.write_registry({"Ala": (pki.member, ["approver"]), "Bo": (self.bo, ["developer"])})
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

    def write_registry(self, members: dict) -> None:
        lines = ["schema: 1", "members:"]
        for name, (cert, roles) in members.items():
            lines += [f"  - name: {name}", f"    fingerprint: {der_fingerprint(cert)}", "    added: 2026-12-01", f"    roles: [{', '.join(roles)}]"]
        target = self.layer / registry.REGISTRY_PATH
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "registry")

    def page_headers(self, **extra) -> dict:
        headers = {"X-Status-Board": "1", "Content-Type": "application/json", "Origin": self.origin, "Sec-Fetch-Site": "same-origin"}
        headers.update(extra)
        return headers

    def sign_in(self, cert) -> Answer:
        answer = send(self.tls_port, "POST", CERT_PATH, cert, self.page_headers(), b"{}")
        self.assertEqual(answer.status, 200, answer.json)
        return answer

    def cookie_of(self, answer: Answer) -> str:
        return answer.headers["set-cookie"].split(";", 1)[0]

    def read(self, path: str, cert=None, cookie: str | None = None, method: str = "GET") -> Answer:
        headers = {"Sec-Fetch-Site": "same-origin"}
        if cookie:
            headers["Cookie"] = cookie
        return send(self.tls_port, method, path, cert, headers)

    def text_of(self, answer: Answer) -> str:
        return json.dumps(answer.json, ensure_ascii=False)


@needs_openssl
@needs_ssl
class ReadsNeedASession(CertPageCase):
    DATA = ("/api/status", "/api/tabs", "/api/history", "/api/doc?path=docs/plans/2026-01-10-demo-etap-1.md", "/api/tests?run=x&step=y")

    def test_a_read_with_a_member_session_is_answered_with_the_data_of_the_project(self):   # the positive control of every refusal below
        cert = base.PKI.member
        cookie = self.cookie_of(self.sign_in(cert))
        status = self.read("/api/status", cert, cookie)
        self.assertEqual(status.status, 200, status.json)
        self.assertIn(MARKER, self.text_of(status))
        self.assertIs(status.json["approvals"]["here"], True, "the consents are possible here: the page shows them to the approver")
        self.assertEqual(self.read("/api/tabs", cert, cookie).status, 200)
        self.assertEqual(self.read("/api/history", cert, cookie).status, 200)

    def test_a_read_without_a_certificate_is_refused_with_no_data(self):
        self.assertEqual(self.read("/api/status", base.PKI.member, self.cookie_of(self.sign_in(base.PKI.member))).status, 200)   # control
        for path in self.DATA:
            with self.subTest(path):
                answer = self.read(path)
                self.assertEqual((answer.status, answer.json["code"]), (401, "cert_required"), answer.json)
                self.assertNotIn(MARKER, self.text_of(answer))
        self.assertEqual(self.read("/api/status", method="HEAD").status, 401, "a HEAD is a read too")

    def test_a_certificate_of_another_ca_does_not_get_a_connection(self):
        self.assertEqual(self.read("/api/status", base.PKI.member, self.cookie_of(self.sign_in(base.PKI.member))).status, 200)   # control
        with self.assertRaises((ssl.SSLError, OSError)):
            self.read("/api/status", base.PKI.rogue)

    def test_a_certificate_of_the_team_that_is_not_in_the_registry_is_refused(self):
        self.assertEqual(self.read("/api/status", base.PKI.member, self.cookie_of(self.sign_in(base.PKI.member))).status, 200)   # control
        for path in self.DATA:
            with self.subTest(path):
                answer = self.read(path, self.stranger)
                self.assertEqual((answer.status, answer.json["code"]), (401, "not_a_member"), answer.json)
                self.assertNotIn(MARKER, self.text_of(answer))

    def test_a_member_without_a_session_is_refused(self):
        self.assertEqual(self.read("/api/status", base.PKI.member, self.cookie_of(self.sign_in(base.PKI.member))).status, 200)   # control
        for path in self.DATA:
            with self.subTest(path):
                answer = self.read(path, base.PKI.member)
                self.assertEqual((answer.status, answer.json["code"]), (401, "cert_session_required"), answer.json)
                self.assertNotIn(MARKER, self.text_of(answer))

    def test_the_removal_of_a_member_closes_the_reads_at_the_next_request(self):
        cert = base.PKI.member
        cookie = self.cookie_of(self.sign_in(cert))
        self.assertEqual(self.read("/api/status", cert, cookie).status, 200)   # control
        self.write_registry({"Bo": (self.bo, ["developer"])})   # a new commit: Ala is out
        for path in ("/api/status", "/api/tabs", "/api/history"):
            with self.subTest(path):
                answer = self.read(path, cert, cookie)
                self.assertEqual((answer.status, answer.json["code"]), (401, "not_a_member"), answer.json)
                self.assertNotIn(MARKER, self.text_of(answer))

    def test_the_session_of_one_certificate_does_not_open_a_connection_with_another(self):
        ala, bo = base.PKI.member, self.bo
        cookie = self.cookie_of(self.sign_in(ala))
        self.assertEqual(self.read("/api/status", ala, cookie).status, 200)   # control: the certificate of the session
        answer = self.read("/api/status", bo, cookie)   # Bo is a member too, but the session is Ala's
        self.assertEqual((answer.status, answer.json["code"]), (401, "cert_session_required"), answer.json)
        self.assertNotIn(MARKER, self.text_of(answer))
        self.assertEqual(self.read("/api/status", ala, cookie).status, 401, "the session that met another certificate is over")

    def test_the_variants_of_a_data_path_are_off_and_give_no_data(self):
        cert = base.PKI.member
        cookie = self.cookie_of(self.sign_in(cert))
        self.assertEqual(self.read("/api/status", cert, cookie).status, 200)   # control
        for path in ("/API/status", "/api/STATUS", "/api/status/", "/api%2fstatus", "/api/%73tatus", "/api//status", "/x/../api/status"):
            with self.subTest(path):
                answer = self.read(path, cert, cookie)
                self.assertEqual((answer.status, (answer.json or {}).get("code")), (404, "tls_path_off"), answer.json)
                self.assertNotIn(MARKER, self.text_of(answer))

    def test_a_path_with_parameters_or_in_the_absolute_form_is_a_data_path_behind_the_same_gate(self):
        # `;params` and `GET http://host/path` are read by `urlparse` as the data path itself, so they need the session like it: no session, no data
        cert = base.PKI.member
        cookie = self.cookie_of(self.sign_in(cert))
        absolute = f"https://{NAME}:{self.tls_port}/api/status"
        for path in ("/api/status;x=1", absolute):
            with self.subTest(path):
                refused = self.read(path, cert)
                self.assertEqual((refused.status, refused.json["code"]), (401, "cert_session_required"), refused.json)
                self.assertNotIn(MARKER, self.text_of(refused))
        self.assertEqual(self.read("/api/status", cert, cookie).status, 200)   # control: the plain form with the session is answered

    def test_a_read_that_is_not_from_the_page_is_refused(self):
        cert = base.PKI.member
        cookie = self.cookie_of(self.sign_in(cert))
        ok = send(self.tls_port, "GET", "/api/status", cert, {"Cookie": cookie, "Sec-Fetch-Site": "same-origin"})
        self.assertEqual(ok.status, 200)   # control
        for site in ("cross-site", "same-site"):
            with self.subTest(site):
                answer = send(self.tls_port, "GET", "/api/status", cert, {"Cookie": cookie, "Sec-Fetch-Site": site})
                self.assertEqual((answer.status, answer.json["code"]), (401, "cert_session_required"), answer.json)
                self.assertNotIn(MARKER, self.text_of(answer))
        two = send(self.tls_port, "GET", "/api/status", cert, {"Cookie": cookie + "; " + cookie, "Sec-Fetch-Site": "same-origin"})   # two cookies of the name: fail closed
        self.assertEqual((two.status, two.json["code"]), (401, "cert_session_required"), two.json)
        self.assertNotIn(MARKER, self.text_of(two))

    def test_a_registry_that_cannot_be_read_refuses_the_reads_and_keeps_the_session(self):
        cert = base.PKI.member
        cookie = self.cookie_of(self.sign_in(cert))
        self.assertEqual(self.read("/api/status", cert, cookie).status, 200)   # control
        target = self.layer / registry.REGISTRY_PATH
        original = target.read_text(encoding="utf-8")
        target.write_text(original + "# edited, not committed\n", encoding="utf-8")   # a dirty registry is not `approved`
        for path in ("/api/status", "/api/tabs", "/api/history"):
            with self.subTest(path):
                answer = self.read(path, cert, cookie)
                self.assertEqual((answer.status, answer.json["code"]), (403, "registry_unavailable"), answer.json)
                self.assertNotIn(MARKER, self.text_of(answer))
        target.write_text(original, encoding="utf-8")
        self.assertEqual(self.read("/api/status", cert, cookie).status, 200, "an unreadable registry deleted nobody's session")
        self.tls_server.team_check = lambda: False   # the team is off: the same refusal
        off = self.read("/api/status", cert, cookie)
        self.assertEqual((off.status, off.json["code"]), (403, "registry_unavailable"), off.json)

    def test_one_request_reads_the_registry_once_and_the_next_request_reads_it_again(self):
        cert = base.PKI.member
        cookie = self.cookie_of(self.sign_in(cert))
        calls = []

        def spy():
            calls.append(1)
            return registry.read_registry(self.layer)
        self.tls_server.registry_provider = spy
        self.assertEqual(self.read("/api/status", cert, cookie).status, 200)
        self.assertEqual(len(calls), 1, "the gate, the session and the route share one read")
        self.assertEqual(self.read("/api/status", cert, cookie).status, 200)
        self.assertEqual(len(calls), 2, "the next request reads again")
        self.write_registry({"Bo": (self.bo, ["developer"])})   # Ala is out: the very next request sees it
        calls.clear()
        answer = self.read("/api/status", cert, cookie)
        self.assertEqual((answer.status, answer.json["code"]), (401, "not_a_member"), answer.json)
        self.assertEqual(len(calls), 1)

    def test_a_session_of_the_password_of_the_project_gives_nothing_on_the_listener(self):
        cert = base.PKI.member
        password_cookie = self.session.pair   # the approver session of the plain page socket (a password)
        refused = self.read("/api/status", cert, password_cookie)
        self.assertEqual((refused.status, refused.json["code"]), (401, "cert_session_required"), refused.json)
        self.assertEqual(self.read("/api/status", cert, self.cookie_of(self.sign_in(cert)) + "; " + password_cookie).status, 200)   # control: the cert session beside it
        offer = json.dumps(self.offer_data).encode("utf-8")
        bo = self.sign_in(self.bo)   # a developer by the certificate, an approver by the password cookie: the roles are the certificate's
        headers = self.page_headers(Cookie=self.cookie_of(bo) + "; " + password_cookie, **{"X-Skillsync-CSRF": self.session.csrf})
        answer = send(self.tls_port, "POST", "/api/approve", self.bo, headers, offer)
        self.assertGreaterEqual(answer.status, 400, answer.json)
        self.assertEqual(self.entries(RUN2), [], "nothing is written")


@needs_openssl
@needs_ssl
class WhatIsOffOnTheListener(CertPageCase):
    OFF = (("GET", "/_login"), ("GET", "/_login/link"), ("POST", "/_api/v1/login"), ("POST", "/_api/v1/handoff"), ("GET", "/_handoff/begin"),
           ("POST", "/_handoff/begin"), ("GET", "/prototypes/demo/"), ("GET", "/api/prototypes"), ("GET", "/api/prototypes/demo"),
           ("POST", "/api/prototypes/demo/accept"), ("POST", "/api/project/accept"), ("GET", "/events"), ("POST", "/_identity/session"),
           ("GET", "/_identity/pair"))

    def test_the_link_the_frame_the_handover_the_prototypes_and_the_stream_are_off_also_with_a_session(self):
        cert = base.PKI.member
        cookie = self.cookie_of(self.sign_in(cert))
        self.assertEqual(self.read("/api/status", cert, cookie).status, 200)   # control: this session reads
        for method, path in self.OFF:
            with self.subTest(f"{method} {path}"):
                answer = send(self.tls_port, method, path, cert, {"Cookie": cookie, "Sec-Fetch-Site": "same-origin"}, b"{}" if method == "POST" else b"")
                self.assertEqual((answer.status, answer.json["code"]), (404, "tls_path_off"), answer.json)

    def test_the_status_offers_no_prototype_address_and_no_frame(self):
        cert = base.PKI.member
        cookie = self.cookie_of(self.sign_in(cert))
        shown = self.read("/api/status", cert, cookie).json["prototype"]
        self.assertIsNone(shown["url"], shown)
        self.assertIs(shown["frame"], False, shown)
        self.assertIn("url", shown, "the listener names the keys, with no value")
        _plain_status, plain = self.get("/api/status")   # control: the plain page socket answers with the same block (a prototype that does not run has no address there)
        self.assertIn("port", plain["prototype"])
        self.assertIsNone(plain["prototype"].get("url"), plain["prototype"])

    def test_the_session_answer_says_it_is_the_listener_of_the_certificate_and_names_no_owner(self):
        cert = base.PKI.member
        anonymous = self.read("/_api/v1/session", cert)
        self.assertEqual((anonymous.status, anonymous.json["user"]), (200, None))
        self.assertEqual(anonymous.json["server"]["identity"], {"cert": True}, "the page learns from the anonymous answer that it must sign in with the certificate")
        signed = self.sign_in(cert)
        self.assertEqual(signed.json["server"]["identity"], {"cert": True})
        self.assertEqual(signed.json["user"]["login"], "id:ala")
        self.assertIn("approver", signed.json["user"]["roles"])
        self.assertNotIn("owner", signed.json["server"]["identity"])


@needs_openssl
@needs_ssl
class TheShellCarriesNoData(CertPageCase):
    def test_the_shell_of_the_page_is_open_and_names_nothing_of_the_project(self):
        cert = base.PKI.member
        cookie = self.cookie_of(self.sign_in(cert))
        self.assertIn(MARKER, self.text_of(self.read("/api/status", cert, cookie)))   # control: behind the session the plan is named
        for path in ("/", "/index.html", "/assets/app.js", "/assets/dashboard-render.js", "/assets/app.css", "/assets/theme.js", "/api/descriptions"):
            with self.subTest(path):
                answer = send(self.tls_port, "GET", path, None, {})   # no certificate, no session
                self.assertEqual(answer.status, 200, path)
                self.assertNotIn(MARKER, self.raw(path))
                self.assertNotIn(str(self.root), self.raw(path))

    def raw(self, path: str) -> str:
        import socket
        context = base.client_context(None)
        with socket.create_connection(("127.0.0.1", self.tls_port), timeout=6) as sock:
            with context.wrap_socket(sock, server_hostname=NAME) as tls:
                tls.sendall(f"GET {path} HTTP/1.1\r\nHost: {NAME}:{self.tls_port}\r\nConnection: close\r\n\r\n".encode("ascii"))
                data = b""
                while True:
                    chunk = tls.recv(65536)
                    if not chunk:
                        break
                    data += chunk
        return data.decode("utf-8", "replace")

    def test_a_file_that_is_not_an_asset_is_not_served_under_the_assets_path(self):
        self.assertEqual(send(self.tls_port, "GET", "/assets/app.js", None, {}).status, 200)   # control
        for path in ("/assets/../api/status", "/assets/%2e%2e/api/status", "/assets/nothing.js", "/assets/"):
            with self.subTest(path):
                self.assertNotEqual(send(self.tls_port, "GET", path, None, {}).status, 200)


@needs_openssl
@needs_ssl
class HeadersOfTheListener(CertPageCase):
    def test_every_answer_is_not_cached_and_sniffs_nothing(self):
        cert = base.PKI.member
        cookie = self.cookie_of(self.sign_in(cert))
        answers = {"data": self.read("/api/status", cert, cookie), "refused": self.read("/api/status"), "off": self.read("/_login", cert, cookie),
                   "shell": send(self.tls_port, "GET", "/", None, {}), "asset": send(self.tls_port, "GET", "/assets/app.js", None, {}),
                   "session": self.read("/_api/v1/session", cert, cookie)}
        self.assertEqual(answers["data"].status, 200)   # control: the checks below look at a real answer of every kind
        for name, answer in answers.items():
            with self.subTest(name):
                headers = answer.headers
                self.assertIn("no-store", headers.get("cache-control", ""))
                self.assertEqual(headers.get("x-content-type-options"), "nosniff")
                self.assertEqual(headers.get("referrer-policy"), "no-referrer")
                self.assertEqual(headers.get("x-frame-options"), "DENY")
                self.assertEqual(headers.get("cross-origin-resource-policy"), "same-origin")
                self.assertIn("Cookie", headers.get("vary", ""))

    def test_the_errors_of_the_server_are_json_with_no_version_and_the_same_headers(self):
        cert = base.PKI.member
        cookie = self.cookie_of(self.sign_in(cert))
        control = self.read("/api/status", cert, cookie)
        self.assertEqual(control.headers.get("server"), "dashboard")
        for method in ("PUT", "TRACE", "OPTIONS", "DELETE", "FOO"):
            with self.subTest(method):
                answer = send(self.tls_port, method, "/api/status", cert, {"Cookie": cookie, "Sec-Fetch-Site": "same-origin"})
                self.assertEqual(answer.status, 404)
                self.assertIsNotNone(answer.json, "JSON, no HTML page")
                self.assertEqual(answer.headers.get("server"), "dashboard")
                self.assertNotIn("python", json.dumps(answer.headers).lower())
                self.assertIn("no-store", answer.headers.get("cache-control", ""))
                self.assertEqual(answer.headers.get("x-content-type-options"), "nosniff")
                self.assertIn("json", answer.headers.get("content-type", ""))

    def test_the_html_has_the_policy_of_the_page_with_no_frame_and_no_other_host(self):
        shell = send(self.tls_port, "GET", "/", None, {})
        policy = shell.headers.get("content-security-policy", "")
        self.assertIn("default-src 'self'", policy)
        self.assertIn("frame-src 'none'", policy)
        self.assertIn("frame-ancestors 'none'", policy)
        self.assertIsNone(re.search(r"https?://", policy), policy)
        self.assertNotIn("'unsafe-inline'", policy)
        self.assertNotIn("script-src 'unsafe", policy)


@needs_openssl
@needs_ssl
class ConsentsComeOnlyFromAnApprover(CertPageCase):
    def consent_headers(self, answer: Answer) -> dict:
        return self.page_headers(Cookie=self.cookie_of(answer), **{"X-Skillsync-CSRF": answer.json["csrf"]})

    def test_a_developer_session_may_read_but_not_consent_and_an_approver_session_may(self):
        offer = json.dumps(self.offer_data).encode("utf-8")
        bo = self.sign_in(self.bo)
        self.assertEqual(self.read("/api/status", self.bo, self.cookie_of(bo)).status, 200, "a developer reads")
        refused = send(self.tls_port, "POST", "/api/approve", self.bo, self.consent_headers(bo), offer)
        self.assertEqual((refused.status, refused.json["code"]), (403, "forbidden_role"), refused.json)
        self.assertEqual(self.entries(RUN2), [], "nothing is written for a developer")
        ala = self.sign_in(base.PKI.member)
        done = send(self.tls_port, "POST", "/api/approve", base.PKI.member, self.consent_headers(ala), offer)   # control: the same offer from the approver
        self.assertEqual((done.status, done.json.get("word")), (200, "GO plan"), done.json)
        self.assertEqual(len(self.entries(RUN2)), 1)

    def test_a_consent_without_a_session_is_refused_and_writes_nothing(self):
        offer = json.dumps(self.offer_data).encode("utf-8")
        refused = send(self.tls_port, "POST", "/api/approve", base.PKI.member, self.page_headers(), offer)
        self.assertEqual(refused.status, 401, refused.json)
        self.assertEqual(self.entries(RUN2), [])
        ala = self.sign_in(base.PKI.member)
        self.assertEqual(send(self.tls_port, "POST", "/api/approve", base.PKI.member, self.consent_headers(ala), offer).status, 200)   # control


class ThePageHasTheCertificateMode(unittest.TestCase):
    """The page itself (no browser here, so the texts and the calls it holds): the message about what is off in both languages, the sign-in call, no stream."""

    def test_the_catalogs_say_what_is_off_in_polish_and_in_english(self):
        pl = i18n.catalog_for_client("pl")["ui.session.certNote"]
        en = i18n.catalog_for_client("en")["ui.session.certNote"]
        for part in ("link", "ramka", "przekazanie sesji", "akcje na prototypach"):
            self.assertIn(part, pl)
        for part in ("link", "frame", "session handover", "prototype actions"):
            self.assertIn(part, en)
        self.assertNotEqual(pl, en)
        for lang in ("pl", "en"):
            catalog = i18n.catalog_for_client(lang)
            for key in ("certChip", "certLoggedOut", "certNote", "certOff", "certSignIn", "certSignInFailed"):
                self.assertTrue(catalog["ui.session." + key], (lang, key))
                self.assertNotRegex(catalog["ui.session." + key], "[<>]")
        self.assertIn("wyczyść wybór certyfikatu", i18n.catalog_for_client("pl")["ui.session.certLoggedOut"])
        self.assertIn("clear the certificate choice", i18n.catalog_for_client("en")["ui.session.certLoggedOut"])

    def test_the_sources_of_the_page_sign_in_with_the_certificate_and_open_no_stream_there(self):
        # Only what the adapter does with the network stays a check of the source (no browser runs here): the call of the sign-in, the poll instead of the stream,
        # the start on https. What the renderer draws (the note, the chip, `certOff`, the stop screen, no prototype action) is run in the scenarios of
        # `test_skillsync_dashboard_renderer_i18n` (`session-cert*`, `protos-cert`).
        app = (PAGE_ASSETS / "app.js").read_text(encoding="utf-8")
        self.assertIn('"/_identity/cert-session"', app)
        self.assertIn("certMode() || !(\"EventSource\" in window)", app, "the stream is off on the listener: the page polls")
        self.assertNotIn("location.protocol", app[app.rindex("---- start"):], "the start does not depend on the protocol")
        self.assertIn("if (certMode() && !(await certStart())) return;", app, "the start on the certificate is decided by the session of the server")
        for code in ("cert_required", "not_a_member", "cert_session_required", "registry_unavailable"):
            self.assertIn(f'"{code}"', app, "the stop screen answers every refusal of the gate")
        self.assertIn("onLogin: () => (certMode() ? certSignIn() : goToLogin())", app)


if __name__ == "__main__":
    unittest.main()
