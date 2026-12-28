"""Identity sessions of the owner of this computer (CORE-NOPASS, step A2a): `POST /_identity/session` and the session at every request.

Contract (spec CORE-NOPASS, "Parowanie i sesja właściciela" 3-5, "Bezpieczeństwo" 9; plan, supplements of A2a):
- the owner credential of a pairing makes an identity session of THIS server: the synthetic account `id:owner` (roles `developer` and
  `approver`, no account in `users.json`), the answer of a sign-in (`user`, `csrf`, `server`), the cookie `skillsync_id_<serverId>`
  (`HttpOnly`, `SameSite=Strict`, `Path=/`, the life left of 12 h); the file in `<identity directory>/sessions/` holds no token, no CSRF
  token and no credential;
- the session is honoured at EVERY request (reads too) only when: its pairing still exists (an `unpair` of another process ends it at once),
  the context is `local`, the server has no `--single-origin` and no trusted proxy, the socket is the page's (not the read socket, not the
  origin of the prototypes) and `Sec-Fetch-Site` is absent, `none` or `same-origin`; `--allow-remote-approvals` does not widen it;
- it ends 15 min after it was made or renewed (only the identity route renews it) and 12 h after it was made;
- two status pages on one machine keep their sessions apart; a GO given with it writes the trail with `by: id:owner`; a restart keeps the
  pairing (a new session is made from the credential);
- what the mixin does with the accounts of the project for an identity session: logout ends it in the identity store (and, since A2b,
  sets the signed-out state of the browser), a new password is refused, a password sign-in replaces it; since A2b the handover and the
  prototype views and actions answer the identity session as they answer a password session of an approver (the handover itself, its
  roles and its end: `tests/test_skillsync_identity_browser.py`).

Every refusal has a positive control in the same test (the same request without the changed condition is honoured), so removing one check
makes its test fail. In-process servers (`make_server` with the `PrototypeApp` of `SessionKit`), an injected clock, a temporary identity
directory. Run: `PYTHONPATH=.:tests SKILLSYNC_TEST_DASHBOARD_PORTS=<pool> python3 -m unittest tests.test_skillsync_identity_sessions`.
"""
from __future__ import annotations

import email.message
import http.client
import json
import os
import subprocess
import sys
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _entry in (str(ROOT), str(ROOT / "tests")):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from skillsync_workflow.dashboard import http as srv  # noqa: E402
from skillsync_workflow.dashboard import ports  # noqa: E402
from skillsync_workflow.dashboard import sessions as ds  # noqa: E402
from skillsync_workflow.dashboard import identity  # noqa: E402
from skillsync_workflow import prototype_server as proto_server  # noqa: E402
from tests.serve_start import bind_free  # noqa: E402
from tests.test_skillsync_dashboard_consent_session import RUN2, PageCase, call  # noqa: E402
from tests.test_skillsync_dashboard_server import ASSETS, DESCRIPTIONS, SessionKit, free_port  # noqa: E402

NAME = proto_server.IDENTITY_HOST
POSIX = os.name != "nt"
T0 = 1_800_000_000.0


class Clock:
    def __init__(self, now: float = T0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def set_cookies(port: int, method: str, path: str, headers: dict, body: bytes = b"") -> tuple[int, list[str]]:
    """`(status, every Set-Cookie line)` of one request (`call` folds repeated headers into the last one)."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.putrequest(method, path, skip_host="Host" in headers, skip_accept_encoding=True)
        for key, value in headers.items():
            conn.putheader(key, value)
        conn.putheader("Content-Length", str(len(body)))
        conn.endheaders()
        if body:
            conn.send(body)
        response = conn.getresponse()
        response.read()
        return response.status, response.msg.get_all("Set-Cookie") or []
    finally:
        conn.close()


def cookie_pair(headers: dict, name_prefix: str) -> str:
    """`name=value` of the Set-Cookie of an answer (http.client folds repeated headers: one cookie is set by these routes)."""
    value = headers.get("Set-Cookie") or ""
    pair = value.split(";", 1)[0].strip()
    assert pair.startswith(name_prefix), value
    return pair


class IdentityCase(PageCase):
    """The page socket of `PageCase` (a password session of an approver is there too), plus a paired owner: `self.credential` (the cookie of
    the credential), `self.pairings` (the identity store) and `self.sessions` (the identity session store of the server, injected with
    `self.clock`)."""

    def setUp(self) -> None:
        super().setUp()
        self.identity_dir = self.tmp / "machine" / "identity"
        self.pairings = identity.IdentityStore(self.identity_dir)
        self.pairing, secret = self.pairings.add_pairing()
        self.credential = f"{identity.CREDENTIAL_COOKIE}={secret}"
        self.clock = Clock()
        self.server_id = self.board._tabs.server_id
        self.sessions = self.install_store(self.kit.app, self.server_id)

    def install_store(self, app, server_id: str) -> ds.IdentitySessionStore:
        store = ds.IdentitySessionStore(identity.IdentityStore(self.identity_dir), server_id, clock=self.clock)
        app.identity_sessions = store
        app.identity_ipv6 = True   # as `serve` sets it after it took [::1] on a machine with the owner identity on (step A2b)
        return store

    # --- requests
    def host(self, port: int | None = None) -> str:
        return f"{NAME}:{port or self.port}"

    def page_headers(self, port: int | None = None, **override) -> dict:
        headers = {"Host": self.host(port), "Origin": f"http://{self.host(port)}", "Sec-Fetch-Site": "same-origin", "X-Status-Board": "1",
                   "Content-Type": "application/json"}
        headers.update({key.replace("_", "-"): value for key, value in override.items()})
        return {key: value for key, value in headers.items() if value is not None}

    def start_session(self, port: int | None = None, cookie: str | None = None, **override) -> tuple[int, dict, dict]:
        cookie = self.credential if cookie is None else cookie
        return call(port or self.port, "POST", identity.SESSION_PATH, self.page_headers(port, Cookie=cookie, **override), b"{}")

    def open_session(self, port: int | None = None) -> tuple[str, str]:
        """`(cookie pair, csrf)` of a new identity session."""
        status, data, headers = self.start_session(port)
        self.assertEqual(status, 200, data)
        return cookie_pair(headers, "skillsync_id_"), data["csrf"]

    def whoami(self, cookie: str, port: int | None = None, **override) -> str | None:
        """The login of `GET /_api/v1/session` with exactly these headers (a browser that reads the session of the page)."""
        headers = {"Host": self.host(port), "Sec-Fetch-Site": "same-origin", "Cookie": cookie}
        headers.update({key.replace("_", "-"): value for key, value in override.items()})
        status, data, _ = call(port or self.port, "GET", "/_api/v1/session", {k: v for k, v in headers.items() if v is not None})
        self.assertEqual(status, 200, data)
        return (data.get("user") or {}).get("login")

    def session_files(self) -> list[Path]:
        directory = self.identity_dir / ds.IDENTITY_SESSIONS_DIR
        return sorted(directory.glob("*.json")) if directory.is_dir() else []

    def handler(self, role: str = ports.ROLE_PAGE, peer: str = "127.0.0.1", **header_values):
        """A request handler of the page server without a socket, for `_identity_lookup` alone (the read socket has no route that shows it)."""
        bound = type("BoundHandler", (srv.ReadHandler if role == ports.ROLE_READ else srv.Handler,),
                     {"board": self.board, "tabs": self.board._tabs, "role": role, "own_port": self.port})
        handler = bound.__new__(bound)
        handler.server, handler.client_address = self.server, (peer, 40000)
        message = email.message.Message()
        for key, value in header_values.items():
            message[key.replace("_", "-")] = value
        handler.headers = message
        return handler


class Creation(IdentityCase):
    def test_the_credential_makes_a_session_of_this_server_with_the_answer_of_a_sign_in(self):
        status, data, headers = self.start_session()
        self.assertEqual(status, 200, data)
        self.assertEqual(data["user"]["login"], ds.IDENTITY_LOGIN)
        self.assertEqual(set(data["user"]["roles"]), {"developer", "approver"})
        self.assertFalse(data["user"]["mustChange"])
        self.assertRegex(data["csrf"], r"^[A-Za-z0-9_-]{43}$")
        self.assertIs(data["server"]["passwordChange"], False)
        self.assertIs(data["server"]["passwordSignIn"], False)
        parts = [part.strip() for part in headers["Set-Cookie"].split(";")]
        name, _, token = parts[0].partition("=")
        self.assertEqual(name, f"skillsync_id_{self.server_id}")
        self.assertTrue(token.startswith(self.server_id + "."), token)
        for wanted in ("HttpOnly", "SameSite=Strict", "Path=/", f"Max-Age={int(ds.IDENTITY_MAX)}"):
            self.assertIn(wanted, parts)
        self.assertNotIn("Secure", parts)
        # the file: in the identity directory, private, without the token, the CSRF token or the credential
        files = self.session_files()
        self.assertEqual(len(files), 1)
        text = files[0].read_text(encoding="utf-8")
        record = json.loads(text)
        self.assertEqual(record, {"v": 1, "source": "owner", "pairing": self.pairing.id, "server": self.server_id, "created": T0})
        for secret in (token, data["csrf"], self.credential.partition("=")[2]):
            self.assertNotIn(secret, text)
        if POSIX:
            self.assertEqual(files[0].stat().st_mode & 0o777, 0o600)
            self.assertEqual(files[0].parent.stat().st_mode & 0o777, 0o700)
        # the account is synthetic: nothing in the users file of the project
        self.assertIsNone(self.kit.app.users.get(ds.IDENTITY_LOGIN))
        self.assertNotIn(ds.IDENTITY_LOGIN, Path(self.kit.users_path).read_text(encoding="utf-8"))
        # the session works on the page: the session API and the status
        self.assertEqual(self.whoami(parts[0]), ds.IDENTITY_LOGIN)
        status, answer, _ = call(self.port, "GET", "/api/status", {"Host": self.host(), "Cookie": parts[0]})
        self.assertEqual(status, 200)
        self.assertEqual((answer["session"]["account"], answer["session"]["mode"]), (ds.IDENTITY_LOGIN, "owner"))
        self.assertIn("approver", answer["session"]["roles"])
        self.assertIn('"identity_session"', (self.identity_dir / "audit.jsonl").read_text(encoding="utf-8"))

    def test_without_a_valid_credential_there_is_no_session(self):
        for label, cookie in (("none", ""), ("wrong", identity.CREDENTIAL_COOKIE + "=" + "A" * 43)):
            with self.subTest(credential=label):
                status, data, headers = self.start_session(cookie=cookie)
                self.assertEqual((status, data.get("code")), (401, "identity_unpaired"))
                self.assertNotIn("Set-Cookie", headers)
        self.assertEqual(self.session_files(), [])
        self.open_session()   # control

    def test_the_session_cookie_alone_opens_nothing_on_the_identity_route(self):
        pair, _csrf = self.open_session()
        status, data, _ = self.start_session(cookie=pair)   # the session cookie, no credential
        self.assertEqual((status, data.get("code")), (401, "identity_unpaired"))


class EveryRequest(IdentityCase):
    """Each condition of `_identity_lookup` alone: the same session with the condition changed is not honoured; unchanged it is."""

    def test_the_context_must_be_local(self):
        pair, _ = self.open_session()
        for header in ("X-Forwarded-For", "Forwarded", "X-Real-IP", "Via"):
            with self.subTest(proxy=header):
                self.assertIsNone(self.whoami(pair, **{header: "203.0.113.9"}))
        # a `Host` that is no loopback name (a name listed with `--read-host` passes the `Host` check of the socket, not the context)
        self.assertIsNone(self.handler(Host=f"status.example.test:{self.port}", Cookie=pair)._identity_lookup())
        self.assertIsNotNone(self.handler(Host=self.host(), Cookie=pair)._identity_lookup())
        self.assertEqual(self.whoami(pair), ds.IDENTITY_LOGIN)   # control

    def test_remote_approvals_do_not_widen_it(self):
        pair, _ = self.open_session()
        self.kit.app.allow_remote_approvals = True
        self.assertIsNone(self.whoami(pair, X_Forwarded_For="203.0.113.9"))
        self.assertEqual(self.whoami(pair), ds.IDENTITY_LOGIN)   # control

    def test_a_peer_outside_the_loopback_is_not_local(self):
        pair, _ = self.open_session()
        handler = self.handler(peer="192.0.2.7", Host=self.host(), Cookie=pair, Sec_Fetch_Site="same-origin")
        self.assertIsNone(handler._identity_lookup())
        control = self.handler(Host=self.host(), Cookie=pair, Sec_Fetch_Site="same-origin")
        self.assertIs(control._identity_lookup()[0], self.sessions.lookup(pair.partition("=")[2]))

    def test_sec_fetch_site(self):
        pair, _ = self.open_session()
        for value in ("same-site", "cross-site", "Same-Site", "bogus"):
            with self.subTest(site=value):
                self.assertIsNone(self.whoami(pair, Sec_Fetch_Site=value))
        for value in ("same-origin", "none", "None", None):   # `None`: the header is left out
            with self.subTest(allowed=value):
                self.assertEqual(self.whoami(pair, Sec_Fetch_Site=value), ds.IDENTITY_LOGIN)
        two = self.handler(Host=self.host(), Cookie=pair)
        two.headers["Sec-Fetch-Site"] = "same-origin"
        two.headers["Sec-Fetch-Site"] = "cross-site"
        self.assertIsNone(two._identity_lookup())

    def test_single_origin_ends_it(self):
        pair, _ = self.open_session()
        self.kit.app.single_origin = True   # the configuration of the origin stays `page`: only the check of `--single-origin` can refuse
        try:
            self.assertEqual(self.kit.app.config.origin_kind, "page")
            self.assertIsNone(self.handler(Host=self.host(), Cookie=pair)._identity_lookup())
            self.assertIsNone(self.whoami(pair))
        finally:
            self.kit.app.single_origin = False
        self.assertEqual(self.whoami(pair), ds.IDENTITY_LOGIN)   # control

    def test_a_trusted_proxy_ends_it(self):
        pair, _ = self.open_session()
        self.kit.app.config.trust_proxy = True
        try:
            self.assertIsNone(self.handler(Host=self.host(), Cookie=pair)._identity_lookup())
        finally:
            self.kit.app.config.trust_proxy = False
        self.assertIsNotNone(self.handler(Host=self.host(), Cookie=pair)._identity_lookup())   # control

    def test_only_the_socket_of_the_page(self):
        pair, _ = self.open_session()
        self.assertIsNone(self.handler(role=ports.ROLE_READ, Host=self.host(), Cookie=pair)._identity_lookup())
        self.server.origin_kind = "proto"   # this socket as the origin of the prototypes (two origins over one app)
        try:
            self.assertIsNone(self.whoami(pair))
        finally:
            del self.server.origin_kind
        for role in (ports.ROLE_PAGE, ports.ROLE_APPROVE, ports.ROLE_BOTH):   # control
            with self.subTest(role=role):
                self.assertIsNotNone(self.handler(role=role, Host=self.host(), Cookie=pair)._identity_lookup())
        self.assertEqual(self.whoami(pair), ds.IDENTITY_LOGIN)

    def test_the_origin_of_the_prototypes_gets_nothing(self):
        # a smoke test of the real prototypes handler (it has no identity code); the guard itself is `test_only_the_socket_of_the_page`
        pair, _ = self.open_session()
        proto, proto_port = bind_free(lambda port: srv.PrototypeOriginServer(("127.0.0.1", port), proto_server.PrototypeRequestHandler,
                                                                           self.kit.app, origin_kind="proto"), free_port)
        threading.Thread(target=proto.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()
        self.addCleanup(proto.server_close)
        self.addCleanup(proto.shutdown)
        both = f"{pair}; {self.credential}"
        status, data, _ = call(proto_port, "GET", "/_api/v1/session", {"Host": self.host(proto_port), "Cookie": both, "Sec-Fetch-Site": "same-origin"})
        self.assertEqual(status, 200, data)
        self.assertIsNone(data["user"])
        self.assertIsNone(data["csrf"])
        status, data, headers = self.start_session(port=proto_port, cookie=both)
        self.assertNotEqual(status, 200, data)
        self.assertNotIn("skillsync_id_", headers.get("Set-Cookie") or "")
        self.assertEqual(self.whoami(pair), ds.IDENTITY_LOGIN)   # control: the page honours it

    def test_one_cookie_of_this_server_only(self):
        pair, _ = self.open_session()
        name, _, token = pair.partition("=")
        self.assertIsNone(self.whoami(f"{pair}; {name}=" + self.server_id + ".x"))   # two values: none
        self.assertIsNone(self.whoami(f"{name}={'0' * 16}.{token.partition('.')[2]}"))   # another prefix
        self.assertIsNone(self.whoami(f"skillsync_id_{'0' * 16}={token}"))   # the cookie name of another server
        self.assertEqual(self.whoami(pair), ds.IDENTITY_LOGIN)   # control

    def test_a_password_session_of_the_same_browser_comes_first(self):
        pair, _ = self.open_session()
        both = f"{pair}; {self.session.pair}"
        status, data, _ = call(self.port, "GET", "/_api/v1/session", {"Host": self.host(), "Cookie": both})
        self.assertEqual(status, 200)
        self.assertNotEqual(data["user"]["login"], ds.IDENTITY_LOGIN)
        self.assertEqual(self.whoami(pair), ds.IDENTITY_LOGIN)   # control


class Ending(IdentityCase):
    def test_idle_expiry_and_renewal_by_the_identity_route(self):
        pair, csrf = self.open_session()
        self.clock.now += ds.IDENTITY_IDLE - 1
        self.assertEqual(self.whoami(pair), ds.IDENTITY_LOGIN)   # a read does not renew
        self.clock.now += 2
        self.assertIsNone(self.whoami(pair))
        self.assertEqual(self.session_files(), [], "an ended session leaves no file")

        pair, csrf = self.open_session()
        for _ in range(3):   # renewed every 14 minutes: alive for 42 minutes
            self.clock.now += ds.IDENTITY_IDLE - 60
            status, data, headers = self.start_session(cookie=f"{pair}; {self.credential}")
            self.assertEqual(status, 200, data)
            self.assertEqual(data["csrf"], csrf, "a renewal keeps the session")
            self.assertEqual(cookie_pair(headers, "skillsync_id_"), pair)
            self.assertEqual(self.whoami(pair), ds.IDENTITY_LOGIN)
        self.assertIn(f"Max-Age={int(ds.IDENTITY_MAX - 3 * (ds.IDENTITY_IDLE - 60))}", headers["Set-Cookie"])
        self.assertEqual(len(self.session_files()), 1)

    def test_the_absolute_limit_holds_whatever_the_renewals(self):
        pair, csrf = self.open_session()
        made = self.clock.now
        while self.clock.now + 600 <= made + ds.IDENTITY_MAX:
            self.clock.now += 600
            status, data, _ = self.start_session(cookie=f"{pair}; {self.credential}")
            self.assertEqual((status, data["csrf"]), (200, csrf))
        self.clock.now = made + ds.IDENTITY_MAX + 1
        self.assertIsNone(self.whoami(pair))
        status, data, headers = self.start_session(cookie=f"{pair}; {self.credential}")   # a new one from the credential
        self.assertEqual(status, 200, data)
        self.assertNotEqual(data["csrf"], csrf)
        self.assertNotEqual(cookie_pair(headers, "skillsync_id_"), pair)

    def test_a_clock_that_went_back_ends_it(self):
        pair, _ = self.open_session()
        self.clock.now -= 5
        self.assertIsNone(self.whoami(pair))

    def test_a_clock_that_went_back_after_a_renewal_ends_it(self):
        pair, _ = self.open_session()
        self.clock.now += 600
        status, data, headers = self.start_session(cookie=f"{pair}; {self.credential}")   # renews the session
        self.assertEqual(status, 200, data)
        renewed = (headers.get("Set-Cookie") or "").split(";")[0] or pair
        self.assertEqual(self.whoami(renewed), ds.IDENTITY_LOGIN)
        self.clock.now -= 300   # after `created`, before the renewal
        self.assertIsNone(self.whoami(renewed))

    def test_unpair_from_another_process_ends_it_at_once(self):
        pair, csrf = self.open_session()
        self.assertEqual(self.whoami(pair), ds.IDENTITY_LOGIN)   # control: the object is in memory, its file there
        code = ("import sys; sys.path.insert(0, sys.argv[1]); from skillsync_workflow.dashboard import identity; "
                "print(identity.IdentityStore(sys.argv[2]).unpair())")
        done = subprocess.run([sys.executable, "-c", code, str(ROOT), str(self.identity_dir)], capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, done.stdout.strip()), (0, "1"), done.stderr)
        self.assertIsNone(self.whoami(pair))
        self.assertEqual(self.session_files(), [], "the session of a removed pairing leaves no file")
        status, data, _ = self.start_session()
        self.assertEqual((status, data.get("code")), (401, "identity_unpaired"))
        go = self.offer_data
        status, answer = self.post({**self.page_headers(), "Cookie": pair, "X-Skillsync-CSRF": csrf}, go)
        self.assertEqual((status, answer.get("code")), (401, "login_required"), answer)
        self.assert_no_write()

    def test_a_new_pairing_does_not_bring_an_old_session_back(self):
        pair, _ = self.open_session()
        self.pairings.unpair()
        self.pairings.add_pairing()
        self.assertIsNone(self.whoami(pair))

    def test_the_file_removed_by_another_process_ends_it(self):
        pair, _ = self.open_session()
        for path in self.session_files():
            path.unlink()
        self.assertIsNone(self.whoami(pair))
        self.open_session()   # control: a new one

    def test_logout_ends_it_and_expires_its_cookie(self):
        pair, csrf = self.open_session()
        headers = {**self.page_headers(), "Cookie": pair, "X-Skillsync-CSRF": csrf}
        status, _data, answer = call(self.port, "POST", "/_api/v1/logout", {**headers, "X-Skillsync-CSRF": "x" * 43})
        self.assertEqual(status, 403)   # CSRF unchanged
        self.assertEqual(self.whoami(pair), ds.IDENTITY_LOGIN)
        status, cookies = set_cookies(self.port, "POST", "/_api/v1/logout", headers)
        self.assertEqual(status, 204)
        cookie = next((line for line in cookies if line.startswith("skillsync_id_" + self.server_id + "=")), "")
        self.assertTrue(cookie.startswith(f"skillsync_id_{self.server_id}=;"), cookies)
        self.assertIn("Max-Age=0", cookie)
        marker = f"{srv.IDENTITY_LOGGED_OUT_COOKIE}={self.pairings.logged_out_marker()};"
        self.assertTrue(any(line.startswith(marker) for line in cookies), cookies)   # A2b: signed out (the MAC of this machine)
        self.assertIsNone(self.whoami(pair))
        self.assertEqual(self.session_files(), [])
        self.assertIsNotNone(self.kit.app.sessions.lookup(self.session.pair.partition("=")[2], self.kit.app.users, "page")[0],
                             "the password session of the project is not touched")

    def test_a_password_sign_in_replaces_it(self):
        pair, _ = self.open_session()
        status, data, headers = call(self.port, "POST", "/_api/v1/login", {**self.page_headers(), "Cookie": pair},
                                     json.dumps({"login": "approver@example.com", "password": "x"}).encode("utf-8"))
        self.assertEqual(status, 401, data)   # a wrong password: nothing replaced
        self.assertEqual(self.whoami(pair), ds.IDENTITY_LOGIN)
        login = self.kit.login(self.port)   # without the cookie: control that the account signs in
        self.assertEqual(login.status, 200)
        from tests.test_skillsync_dashboard_server import APPROVER_LOGIN, SESSION_PW
        status, data, headers = call(self.port, "POST", "/_api/v1/login", {**self.page_headers(), "Cookie": pair},
                                     json.dumps({"login": APPROVER_LOGIN, "password": SESSION_PW}).encode("utf-8"))
        self.assertEqual(status, 200, data)
        self.assertFalse(headers["Set-Cookie"].startswith("skillsync_id_"))
        self.assertIsNone(self.whoami(pair))
        self.assertEqual(self.session_files(), [])


class MixinPlaces(IdentityCase):
    """The places of the session routes that assume an account of the project: a new password stays refused for an identity session; the
    handover and the prototype views and actions answer it as a password session of an approver (A2b; the handover in full:
    `tests/test_skillsync_identity_browser.py`)."""

    def test_no_new_password(self):
        pair, csrf = self.open_session()
        status, data, _ = call(self.port, "POST", "/_api/v1/password", {**self.page_headers(), "Cookie": pair, "X-Skillsync-CSRF": csrf},
                               json.dumps({"current": "a" * 20, "new": "b" * 20}).encode("utf-8"))
        self.assertEqual((status, data.get("error")), (403, "password_change_unavailable"), data)
        self.assertEqual(self.whoami(pair), ds.IDENTITY_LOGIN)

    def test_the_handover_answers_as_for_a_password_session(self):
        # this server has no origin of the prototypes: both sessions get the same answer of the mixin (not the refusal of A2a)
        pair, csrf = self.open_session()
        body = json.dumps({"challenge": "0" * 64}).encode("utf-8")
        status, data, _ = call(self.port, "POST", "/_api/v1/handoff", {**self.page_headers(), "Cookie": pair, "X-Skillsync-CSRF": csrf}, body)
        control = call(self.port, "POST", "/_api/v1/handoff", {"Host": f"127.0.0.1:{self.port}", **self.session.headers(self.port)}, body)
        self.assertEqual((status, data.get("error")), (control[0], control[1].get("error")), (data, control[1]))
        self.assertEqual(self.kit.app.sessions.count(), 1, "only the password session of PageCase: nothing handed over")

    def test_the_session_api_sends_the_identity_cookie_again_never_the_cookie_of_the_project(self):
        pair, _ = self.open_session()
        self.kit.app.sessions.renews_cookie = True   # as the lasting store of the project does
        self.clock.now += 100
        status, data, headers = call(self.port, "GET", "/_api/v1/session", {"Host": self.host(), "Cookie": pair})
        self.assertEqual((status, data["user"]["login"]), (200, ds.IDENTITY_LOGIN))
        self.assertTrue(headers["Set-Cookie"].startswith(pair + ";"), headers["Set-Cookie"])
        self.assertIn(f"Max-Age={int(ds.IDENTITY_MAX - 100)}", headers["Set-Cookie"])
        self.assertIs(data["server"]["passwordChange"], False)

    def test_prototype_views_and_actions_answer_as_for_a_password_session(self):
        pair, csrf = self.open_session()
        status, data, _ = call(self.port, "GET", "/api/prototypes", {"Host": self.host(), "Cookie": pair})
        control = call(self.port, "GET", "/api/prototypes", {"Host": f"127.0.0.1:{self.port}", "Cookie": self.session.pair})
        self.assertNotEqual(control[0], 403, control[1])
        self.assertEqual((status, data.get("code")), (control[0], control[1].get("code")), data)
        body = json.dumps({"tab": self.board._tabs.default_id, "cid": "c1", "threadId": "t1"}).encode("utf-8")
        status, data, _ = call(self.port, "POST", "/api/prototypes/demo/resolve", {**self.page_headers(), "Cookie": pair, "X-Skillsync-CSRF": csrf}, body)
        control = call(self.port, "POST", "/api/prototypes/demo/resolve", {"Host": f"127.0.0.1:{self.port}", **self.session.headers(self.port)}, body)
        self.assertNotEqual(control[1].get("code"), "forbidden_role", control[1])
        self.assertEqual((status, data.get("code")), (control[0], control[1].get("code")), data)


class Consent(IdentityCase):
    def test_a_go_with_an_identity_session_writes_the_trail(self):
        pair, csrf = self.open_session()
        offer = self.offer_data
        status, answer = self.post({**self.page_headers(), "Cookie": pair, "X-Skillsync-CSRF": "x" * 43}, offer)
        self.assertEqual((status, answer.get("code")), (403, "consent_refused"), answer)   # CSRF unchanged
        status, answer = self.post({**self.page_headers(), "Cookie": pair, "X-Skillsync-CSRF": csrf, "Sec-Fetch-Site": "same-site"}, offer)
        self.assertEqual((status, answer.get("code")), (403, "consent_refused"), answer)   # Sec-Fetch-Site of a write unchanged
        status, answer = self.post({**self.page_headers(), "Cookie": pair, "X-Skillsync-CSRF": csrf}, offer)
        self.assertEqual((status, answer["word"]), (200, "GO plan"), answer)
        entry = self.entries(RUN2)[-1]
        self.assertEqual((entry["word"], entry["by"], entry["role"], entry["source"]), ("GO plan", ds.IDENTITY_LOGIN, "approver", "dashboard"))
        self.assertRegex(entry["session"], r"^[0-9a-f]{8}$")
        text = (self.root / srv.RUNS_DIR / RUN2 / srv.RUN_APPROVALS).read_text(encoding="utf-8")
        for secret in (pair.partition("=")[2], csrf, self.credential.partition("=")[2]):
            self.assertNotIn(secret, text)

    def test_the_recheck_before_the_write_needs_the_same_session_object(self):
        pair, csrf = self.open_session()
        token = pair.partition("=")[2]
        original = self.sessions.lookup
        calls = []

        def fresh_after_the_gate(value):   # the second lookup (the recheck) answers an equal but other object
            found = original(value)
            calls.append(found)
            if len(calls) > 1 and found is not None:
                clone = ds.IdentitySession(found.token, found.csrf, found.created, found.pairing)
                return clone
            return found

        self.sessions.lookup = fresh_after_the_gate
        try:
            status, answer = self.post({**self.page_headers(), "Cookie": pair, "X-Skillsync-CSRF": csrf}, self.offer_data)
        finally:
            self.sessions.lookup = original
        self.assertEqual((status, answer.get("code")), (401, "session_expired"), answer)
        self.assert_no_write()
        self.assertIsNotNone(self.sessions.lookup(token))


class TwoServers(IdentityCase):
    def test_two_status_pages_keep_their_sessions_apart(self):
        kit = SessionKit(self, base=self.tmp / "second")
        board = srv.Board(self.root, poll=0.2, heartbeat=0.5, prototype_port=1, assets=ASSETS, descriptions=DESCRIPTIONS, approvals=True)
        server, port = bind_free(lambda number: srv.make_server(board, "127.0.0.1", number, role=ports.ROLE_PAGE, proto_app=kit.app), free_port)
        kit.attach(server)
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        other_id = board._tabs.server_id
        self.assertNotEqual(other_id, self.server_id)
        self.install_store(kit.app, other_id)
        first, _ = self.open_session()
        second, _ = self.open_session(port)
        self.assertNotEqual(first.partition("=")[0], second.partition("=")[0])
        both = f"{first}; {second}"   # one host name: the browser sends both cookies to both ports
        self.assertEqual(self.whoami(both), ds.IDENTITY_LOGIN)
        self.assertEqual(self.whoami(both, port=port), ds.IDENTITY_LOGIN)
        self.assertIsNone(self.whoami(second), "the session of the other page opens nothing here")
        self.assertIsNone(self.whoami(first, port=port))
        renewed, _ = self.open_session()   # a new session on the first page leaves the second alone
        self.assertEqual(self.whoami(second, port=port), ds.IDENTITY_LOGIN)
        self.assertEqual(len(self.session_files()), 3)
        self.assertEqual(self.whoami(renewed), ds.IDENTITY_LOGIN)


class Restart(IdentityCase):
    def test_a_restart_keeps_the_pairing(self):
        pair, _ = self.open_session()
        self.stop()
        board = srv.Board(self.root, poll=0.2, heartbeat=0.5, prototype_port=1, assets=ASSETS, descriptions=DESCRIPTIONS, approvals=True)
        kit = SessionKit(self, base=self.tmp / "restart")
        server, port = bind_free(lambda number: srv.make_server(board, "127.0.0.1", number, role=ports.ROLE_PAGE, proto_app=kit.app), free_port)
        kit.attach(server)
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        store = self.install_store(kit.app, board._tabs.server_id)
        store.sweep()
        self.assertEqual(len(self.session_files()), 1, "the live file of the stopped server stays until it expires")
        self.assertIsNone(self.whoami(pair, port=port), "a session of the stopped process opens nothing")
        status, data, headers = self.start_session(port=port)
        self.assertEqual(status, 200, data)
        self.assertTrue(headers["Set-Cookie"].startswith(f"skillsync_id_{board._tabs.server_id}="))
        self.assertEqual(self.whoami(cookie_pair(headers, "skillsync_id_"), port=port), ds.IDENTITY_LOGIN)
        self.clock.now += ds.IDENTITY_MAX + 1
        store.sweep()
        self.assertEqual(self.session_files(), [], "expired files of any server go at the next sweep")

    def stop(self) -> None:   # PageCase registers `stop` as a cleanup: the second call must not fail
        if getattr(self, "_stopped", False):
            return
        self._stopped = True
        super().stop()


class Store(unittest.TestCase):
    def setUp(self):
        import shutil
        import tempfile
        self.tmp = Path(tempfile.mkdtemp(prefix="skillsync-identity-sessions-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.pairings = identity.IdentityStore(self.tmp / "identity")
        self.pairing, _ = self.pairings.add_pairing()
        self.clock = Clock()
        self.store = ds.IdentitySessionStore(self.pairings, "0123456789abcdef", clock=self.clock)

    def test_records_of_a_wrong_shape_are_no_sessions(self):
        good = {"v": 1, "source": "owner", "pairing": "0123456789ab", "server": "0123456789abcdef", "created": T0}
        self.assertTrue(ds.identity_record_ok(good))
        for change in ({"v": 2}, {"v": True}, {"source": "password"}, {"pairing": "x"}, {"server": "ABC"}, {"created": float("nan")},
                       {"created": -1}, {"created": True}, {"extra": 1}):
            with self.subTest(change=change):
                self.assertFalse(ds.identity_record_ok({**good, **change}))
        missing = dict(good)
        del missing["server"]
        self.assertFalse(ds.identity_record_ok(missing))
        self.assertFalse(proto_server.session_record_ok(good), "the project store never reads an identity record")

    def test_a_damaged_file_ends_the_session_and_the_sweep_removes_it(self):
        session = self.store.create(self.pairing.id)
        self.assertIs(self.store.lookup(session.token), session)
        path = Path(self.store.files.path(session.digest))
        path.write_text("{}", encoding="utf-8")
        self.assertIsNone(self.store.lookup(session.token))
        self.store.sweep()
        self.assertFalse(path.exists())

    def test_the_limit_per_server_ends_the_oldest(self):
        store = ds.IdentitySessionStore(self.pairings, "0123456789abcdef", clock=self.clock, limit=3)
        made = []
        for _ in range(4):
            made.append(store.create(self.pairing.id))
            self.clock.now += 1
        self.assertIsNone(store.lookup(made[0].token))
        self.assertTrue(all(store.lookup(item.token) is item for item in made[1:]))
        self.assertEqual(len(list((self.tmp / "identity" / ds.IDENTITY_SESSIONS_DIR).glob("*.json"))), 3)

    def test_handovers_never_end_the_page_session(self):
        """Review A2b m1: a loop of handovers (`/_handoff/begin`) must not push the page session out of the limit; a page session keeps
        one handed-over session (a new handover ends the earlier one), and the limit counts the page sessions only."""
        store = ds.IdentitySessionStore(self.pairings, "0123456789abcdef", clock=self.clock, limit=3)
        page = store.create(self.pairing.id)
        children = []
        for _ in range(5):
            self.clock.now += 1
            children.append(store.create_child(page))
        self.assertIs(store.lookup(page.token), page, "the page session outlives every handover")
        self.assertIs(store.lookup(children[-1].token, "proto"), children[-1])
        self.assertTrue(all(store.lookup(item.token, "proto") is None for item in children[:-1]), "one live child per page session")
        self.assertEqual(store.count(), 2)
        others = []
        for _ in range(2):   # the limit still holds for page sessions, and a child does not count
            self.clock.now += 1
            others.append(store.create(self.pairing.id))
        self.assertIs(store.lookup(page.token), page)
        self.clock.now += 1
        newest = store.create(self.pairing.id)   # the fourth page session ends the oldest one, and its child with it
        self.assertIsNone(store.lookup(page.token))
        self.assertIsNone(store.lookup(children[-1].token, "proto"))
        self.assertTrue(all(store.lookup(item.token) is item for item in (*others, newest)))

    def test_the_sweep_keeps_live_sessions_of_other_servers(self):
        other = ds.IdentitySessionStore(self.pairings, "fedcba9876543210", clock=self.clock)
        theirs = other.create(self.pairing.id)
        self.store.sweep()
        self.assertIs(other.lookup(theirs.token), theirs)
        self.assertIsNone(self.store.lookup(theirs.token), "a token of another server is not this store's")

    def test_a_store_needs_its_server_id(self):
        for value in (None, "", "xyz", "0123456789ABCDEF"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    ds.IdentitySessionStore(self.pairings, value)

    def test_an_unwritable_directory_refuses_the_session(self):
        directory = self.tmp / "identity" / ds.IDENTITY_SESSIONS_DIR
        directory.parent.mkdir(parents=True, exist_ok=True)
        directory.write_text("not a directory", encoding="utf-8")
        with self.assertRaises(proto_server.PrototypeServerError) as caught:
            self.store.create(self.pairing.id)
        self.assertEqual(caught.exception.status, 503)
        self.assertEqual(self.store.count(), 0)


if __name__ == "__main__":
    unittest.main()
