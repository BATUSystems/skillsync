"""The owner identity in the browser (CORE-NOPASS, step A2b): [::1], the canonical address, the signed-out state, the handover to the origin
of the prototypes, the trail of consents and the clean-up of `unpair`.

Contract (spec CORE-NOPASS, "Parowanie i sesja właściciela", "Bezpieczeństwo"; plan, step A2b):
- only on a machine where the owner identity is on (a pairing, or the `enabled` marker written by the first `identity pair`) does a status
  page take [::1] on the ports of its sockets; it says in its state file whether it holds it (`identityIpv6`); without it (another program
  there, no IPv6 loopback, a page started before the identity was on) no identity session is made or honoured and `identity pair` issues no
  token; a machine without the identity starts exactly as before (no [::1], no `identityIpv6`, no `identity` in the session API);
- with a paired browser the start line and `dashboard url` show `http://skillsync.localhost:<port>/`;
- a sign-out ends the identity session (also when a password session of the same browser is signed out) and sets the signed-out state of
  the browser (a cookie without a port or a server id), in which the page makes no identity session by itself; a click (`resume`) does;
- the identity session is handed over to the origin of the prototypes as a child session: no `approver`, no `developer`, its own cookie,
  honoured only while its page session lives and the server holds [::1] (an `unpair` of another process ends it);
- `approvals.jsonl` gets `identity: owner` for a consent of the identity session, nothing for a password session;
- `identity unpair` removes the identity sessions and the marker; `identity show` counts the identity sessions.

Every refusal has its positive control in the same test. Run:
`PYTHONPATH=.:tests SKILLSYNC_TEST_DASHBOARD_PORTS=<pool> python3 -m unittest tests.test_skillsync_identity_browser`.
"""
from __future__ import annotations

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

ROOT = Path(__file__).resolve().parents[1]
for _entry in (str(ROOT), str(ROOT / "tests")):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from skillsync_workflow.dashboard import http as srv  # noqa: E402
from skillsync_workflow.dashboard import ports  # noqa: E402
from skillsync_workflow.dashboard import sessions as ds  # noqa: E402
from skillsync_workflow.dashboard import token as dashboard_token  # noqa: E402
from skillsync_workflow.dashboard import identity  # noqa: E402
from skillsync_workflow import status as status_mod  # noqa: E402
from tests import test_skillsync_prototype_handoff as handoff  # noqa: E402
from tests.test_skillsync_identity_pairing import PairingCase, Terminal, ipv6_loopback  # noqa: E402
from tests.test_skillsync_identity_sessions import RUN2, IdentityCase, call, cookie_pair, set_cookies  # noqa: E402
from tests.unified_helpers import LAYER, free_port, http_request, port_pool, state_files  # noqa: E402

NAME = identity.proto_engine.IDENTITY_HOST
OUT = srv.IDENTITY_LOGGED_OUT_COOKIE
SERVER_ID = "0123456789abcdef"


def bindable(family, address: str, port: int) -> bool:
    """Can a listener bind `address:port` now (`SO_REUSEADDR` on POSIX: a connection of an earlier test in TIME_WAIT is no listener)?"""
    with socket.socket(family, socket.SOCK_STREAM) as probe:
        if os.name != "nt":
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if family == socket.AF_INET6:
            probe.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        try:
            probe.bind((address, port))
        except OSError:
            return False
    return True


def reuse(sock: socket.socket) -> None:
    """`SO_REUSEADDR` on POSIX, as the servers bind: a connection of an earlier test in TIME_WAIT must not stop a listener."""
    if os.name != "nt":
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)


def free_both(skip=()) -> int:
    """A port of the test pool free on 127.0.0.1 and on [::1]."""
    for port in port_pool():
        if port not in skip and bindable(socket.AF_INET, "127.0.0.1", port) and bindable(socket.AF_INET6, "::1", port):
            return port
    raise RuntimeError("no port of the test pool is free on both loopbacks")


def marker_set(cookies: list[str]) -> bool:
    return any(re.match(OUT + r"=[0-9a-f]{64};", line) for line in cookies)


def marker_cleared(cookies: list[str]) -> bool:
    return any(line.startswith(OUT + "=;") and "Max-Age=0" in line for line in cookies)


# --------------------------------------------------------------------------- the signed-out state, the readiness, the session API

class LoggedOut(IdentityCase):
    def out(self) -> str:
        """The signed-out cookie as this machine makes it (a MAC under the key of the identity store)."""
        return f"{OUT}={self.pairings.logged_out_marker()}"

    def resume(self, cookie: str, value=True) -> tuple[int, dict, list[str]]:
        body = json.dumps({"resume": value}).encode("utf-8")
        status, cookies = set_cookies(self.port, "POST", identity.SESSION_PATH, self.page_headers(Cookie=cookie), body)
        data = call(self.port, "GET", "/_api/v1/session", {"Host": self.host(), "Cookie": cookie, "Sec-Fetch-Site": "same-origin"})[1]
        return status, data, cookies

    def logout_identity(self) -> list[str]:
        pair, csrf = self.open_session()
        status, cookies = set_cookies(self.port, "POST", "/_api/v1/logout", {**self.page_headers(), "Cookie": pair, "X-Skillsync-CSRF": csrf})
        self.assertEqual(status, 204)
        return cookies

    def test_the_marker_has_no_port_and_no_server(self):
        cookies = self.logout_identity()
        line = next(line for line in cookies if line.startswith(OUT + "="))
        parts = [part.strip() for part in line.split(";")]
        self.assertEqual(parts[0], self.out())
        for wanted in ("HttpOnly", "SameSite=Strict", "Path=/"):
            self.assertIn(wanted, parts)
        self.assertNotIn(self.server_id, line)
        self.assertFalse(any(part.lower().startswith("domain=") for part in parts), line)
        self.assertGreater(int(next(part for part in parts if part.startswith("Max-Age="))[8:]), 30 * 86400)

    def test_a_logout_without_a_signed_out_marker_is_not_reported_as_done(self):
        pair, csrf = self.open_session()
        with mock.patch.object(identity.IdentityStore, "logged_out_marker", return_value=None):
            status, cookies = set_cookies(self.port, "POST", "/_api/v1/logout", {**self.page_headers(), "Cookie": pair, "X-Skillsync-CSRF": csrf})
        self.assertEqual(status, 503, cookies)
        self.assertIsNone(self.whoami(pair), "the session is ended anyway")

    def test_the_page_makes_no_session_by_itself_while_signed_out(self):
        self.logout_identity()
        out = f"{self.credential}; {self.out()}"
        status, data, headers = self.start_session(cookie=out)
        self.assertEqual((status, data.get("code")), (401, "identity_logged_out"), data)
        self.assertNotIn("skillsync_id_", headers.get("Set-Cookie") or "")
        self.open_session()   # control: without the marker the same credential makes one

    def test_a_live_session_is_not_honoured_while_signed_out(self):
        pair, _ = self.open_session()   # e.g. another tab of the same browser kept it
        self.assertIsNone(self.whoami(f"{pair}; {self.out()}"))
        self.assertIsNone(self.handler(Host=self.host(), Cookie=f"{pair}; {self.out()}")._identity_lookup())
        self.assertEqual(self.whoami(pair), ds.IDENTITY_LOGIN)   # control

    def test_a_forged_marker_blocks_nothing(self):
        """Review A2b m2: a script of the origin of the prototypes (the same host name) can set `skillsync_id_out` with any value and any
        path (e.g. `Path=/api`, which a resume that clears `Path=/` never reaches); only a value this machine made is the signed-out state."""
        pair, _ = self.open_session()
        forged = [f"{OUT}=1", f"{OUT}={'0' * 64}", f"{OUT}={self.out().partition('=')[2][:-1]}{'0' if self.out()[-1] != '0' else '1'}",
                  f"{OUT}=" + "A" * 64]
        for cookie in forged:
            with self.subTest(cookie=cookie):
                self.assertEqual(self.whoami(f"{pair}; {cookie}"), ds.IDENTITY_LOGIN, "a forged marker is no signed-out state")
                status, data, _headers = self.start_session(cookie=f"{self.credential}; {cookie}")
                self.assertEqual(status, 200, data)
        self.assertIsNone(self.whoami(f"{pair}; {forged[0]}; {self.out()}"), "control: the marker of this machine counts beside a forged one")
        status, cookies = set_cookies(self.port, "POST", identity.SESSION_PATH,
                                       self.page_headers(Cookie=f"{self.credential}; {forged[0]}"), json.dumps({"resume": True}).encode())
        self.assertEqual(status, 200)
        self.assertTrue(marker_cleared(cookies), "a resume removes a forged marker of its path too")

    def test_unpair_ends_every_marker(self):
        marker = self.out()
        self.assertTrue(self.pairings.logged_out_marker_ok(marker.partition("=")[2]))
        self.pairings.unpair()
        self.assertFalse((self.identity_dir / identity.LOGOUT_KEY_FILE).exists())
        self.assertFalse(self.pairings.logged_out_marker_ok(marker.partition("=")[2]), "the key went with the pairings")
        self.assertNotEqual(self.out(), marker, "a new key makes new markers")

    def test_a_click_resumes_and_ends_the_signed_out_state(self):
        self.logout_identity()
        out = f"{self.credential}; {self.out()}"
        status, _data, cookies = self.resume(out, value="yes")
        self.assertEqual(status, 400)
        self.assertFalse(any(line.startswith("skillsync_id_") for line in cookies))
        status, _data, cookies = self.resume(out)
        self.assertEqual(status, 200)
        self.assertTrue(marker_cleared(cookies), cookies)
        pair = next(line.split(";")[0] for line in cookies if line.startswith("skillsync_id_"))
        self.assertEqual(self.whoami(pair), ds.IDENTITY_LOGIN)

    def test_a_password_sign_out_ends_the_identity_session_too(self):
        pair, _ = self.open_session()
        both = f"{pair}; {self.session.pair}"   # the password session comes first: the sign-out is the one of the password session
        headers = {"Host": f"127.0.0.1:{self.port}", **self.session.headers(self.port), "Cookie": both}
        status, cookies = set_cookies(self.port, "POST", "/_api/v1/logout", headers)
        self.assertEqual(status, 204)
        self.assertTrue(marker_set(cookies), cookies)
        self.assertTrue(any(line.startswith(f"skillsync_id_{self.server_id}=;") for line in cookies), cookies)
        self.assertIsNone(self.whoami(pair), "the identity session ended with the sign-out")
        self.assertEqual(self.session_files(), [])
        self.assertIsNone(self.kit.app.sessions.lookup(self.session.pair.partition("=")[2], self.kit.app.users, "page")[0])

    def test_a_password_sign_out_without_the_identity_is_as_before(self):
        self.kit.app.identity_ipv6 = False   # the server does not hold [::1]: no identity, no marker
        headers = {"Host": f"127.0.0.1:{self.port}", **self.session.headers(self.port)}
        status, cookies = set_cookies(self.port, "POST", "/_api/v1/logout", headers)
        self.assertEqual(status, 204)
        self.assertFalse(any(line.startswith(OUT) for line in cookies), cookies)
        self.assertFalse(any(line.startswith("skillsync_id_") for line in cookies), cookies)

    def test_the_marker_holds_on_another_status_page(self):
        from tests.test_skillsync_dashboard_server import ASSETS, DESCRIPTIONS, SessionKit
        from tests.serve_start import bind_free
        from tests.test_skillsync_dashboard_server import free_port as kit_port
        kit = SessionKit(self, base=self.tmp / "second")
        board = srv.Board(self.root, poll=0.2, heartbeat=0.5, prototype_port=1, assets=ASSETS, descriptions=DESCRIPTIONS, approvals=True)
        server, port = bind_free(lambda number: srv.make_server(board, "127.0.0.1", number, role=ports.ROLE_PAGE, proto_app=kit.app), kit_port)
        kit.attach(server)
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.install_store(kit.app, board._tabs.server_id)
        cookies = self.logout_identity()   # signed out on the first page
        marker = next(line.split(";")[0] for line in cookies if line.startswith(OUT + "="))
        status, data, _ = self.start_session(port=port, cookie=f"{self.credential}; {marker}")
        self.assertEqual((status, data.get("code")), (401, "identity_logged_out"), data)
        self.open_session(port)   # control


class Readiness(IdentityCase):
    def test_no_identity_without_ipv6(self):
        pair, _ = self.open_session()
        token, _ = self.pairings.issue_pair_token(self.server_id)
        self.kit.app.identity_ipv6 = False
        status, data, _ = self.start_session()
        self.assertEqual((status, data.get("code")), (503, "identity_ipv6"), data)
        status, data, _ = call(self.port, "POST", identity.PAIR_PATH, self.page_headers(), json.dumps({"token": token}).encode("utf-8"))
        self.assertEqual((status, data.get("code")), (503, "identity_ipv6"), data)
        self.assertIsNone(self.whoami(pair))
        status, data, _ = call(self.port, "GET", "/_api/v1/session", {"Host": self.host(), "Cookie": self.credential})
        self.assertNotIn("identity", data.get("server") or {}, "a server without [::1] answers as before")
        del self.kit.app.identity_ipv6   # an app where `serve` set nothing (the identity is off on the machine)
        self.assertIsNone(self.whoami(pair))
        self.kit.app.identity_ipv6 = True
        self.assertEqual(self.whoami(pair), ds.IDENTITY_LOGIN)   # control
        self.assertTrue(self.pairings.consume_pair_token(token, self.server_id), "the token was not used up by the refusals")

    def test_the_session_api_tells_the_page_about_the_identity(self):
        status, data, _ = call(self.port, "GET", "/_api/v1/session", {"Host": self.host(), "Sec-Fetch-Site": "same-origin"})
        block = data["server"]["identity"]
        self.assertEqual(block, {"paired": True, "here": True, "url": f"http://{NAME}:{self.port}/", "loggedOut": False})
        status, data, _ = call(self.port, "GET", "/_api/v1/session", {"Host": f"127.0.0.1:{self.port}"})
        self.assertIs(data["server"]["identity"]["here"], False)
        status, data, _ = call(self.port, "GET", "/_api/v1/session", {"Host": self.host(), "Cookie": f"{OUT}={self.pairings.logged_out_marker()}"})
        self.assertIs(data["server"]["identity"]["loggedOut"], True)
        status, data, _ = call(self.port, "GET", "/_api/v1/session", {"Host": self.host(), "Cookie": f"{OUT}=1"})
        self.assertIs(data["server"]["identity"]["loggedOut"], False, "a value this machine did not make is no signed-out state")
        self.clock.now = time.time()   # `identity show` and the page count sessions younger than 12 h by the clock of the machine
        pair, _ = self.open_session()
        status, data, _ = call(self.port, "GET", "/_api/v1/session", {"Host": self.host(), "Cookie": pair})
        block = data["server"]["identity"]
        self.assertEqual((block["owner"], block["pairings"], block["sessions"]), (True, 1, 1))
        self.assertRegex(block["lastUsed"], r"^\d{4}-\d\d-\d\dT")
        # a password session gets no owner part
        status, data, _ = call(self.port, "GET", "/_api/v1/session", {"Host": f"127.0.0.1:{self.port}", "Cookie": self.session.pair})
        self.assertNotIn("owner", data["server"]["identity"])
        self.kit.app.single_origin = True
        try:
            data = call(self.port, "GET", "/_api/v1/session", {"Host": self.host()})[1]
            self.assertNotIn("identity", data.get("server") or {})
        finally:
            self.kit.app.single_origin = False

    def test_the_trail_of_a_consent_names_the_identity(self):
        pair, csrf = self.open_session()
        status, answer = self.post({**self.page_headers(), "Cookie": pair, "X-Skillsync-CSRF": csrf}, self.offer_data)
        self.assertEqual(status, 200, answer)
        entry = self.entries(RUN2)[-1]
        self.assertEqual((entry["by"], entry["identity"]), (ds.IDENTITY_LOGIN, "owner"))

    def test_the_trail_of_a_password_consent_has_no_identity(self):
        status, answer = self.post({"Host": f"127.0.0.1:{self.port}", **self.session.headers(self.port)}, self.offer_data)
        self.assertEqual(status, 200, answer)
        self.assertNotIn("identity", self.entries(RUN2)[-1])


class RecordApproval(unittest.TestCase):
    def test_only_a_known_identity_is_written(self):
        tmp = Path(tempfile.mkdtemp(prefix="skillsync-identity-trail-")).resolve()
        self.addCleanup(shutil.rmtree, tmp, True)
        (tmp / ".skillsync" / "runs" / "r1").mkdir(parents=True)
        common = dict(sha="a" * 40, source="dashboard", by="id:owner", target="main", branch="main")
        refused = status_mod.record_approval(tmp, "CP", "r1", identity="password", **common)
        self.assertEqual(refused["status"], "BLOCKED", refused)
        self.assertIn("identity", refused["reason"])
        self.assertFalse((tmp / ".skillsync" / "runs" / "r1" / "approvals.jsonl").exists())
        result = status_mod.record_approval(tmp, "CP", "r1", identity="owner", **common)
        self.assertEqual(result["status"], "PASS", result)
        line = json.loads((tmp / ".skillsync" / "runs" / "r1" / "approvals.jsonl").read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual(line["identity"], "owner")
        latest = status_mod.read_approvals(tmp)
        self.assertEqual([item.get("word") for item in latest], ["CP"], "the readers of before still read the entry")


# --------------------------------------------------------------------------- the handover to the origin of the prototypes

class OwnerHandover(handoff.Base):
    def setUp(self) -> None:
        self.env = handoff.Env(self)
        env = self.env
        proto = srv.PrototypeOriginServer(("127.0.0.1", 0), srv.ProtoOriginHandler, env.app, origin_kind="proto")
        env.proto = env._start(proto)
        env.config.prototype_url = "http://127.0.0.1:%d" % env.xp
        # as `serve` does: the origins as each request sees them (a request under skillsync.localhost has its page and prototypes there)
        env.app.origins = ports.Origins(None, None, [env.pp], env.xp)
        self.identity_dir = Path(env.tmp.name) / "machine" / "identity"
        self.pairings = identity.IdentityStore(self.identity_dir)
        self.pairing, secret = self.pairings.add_pairing()
        self.credential = f"{identity.CREDENTIAL_COOKIE}={secret}"
        self.server_id = env.page.RequestHandlerClass.tabs.server_id
        self.store = ds.IdentitySessionStore(identity.IdentityStore(self.identity_dir), self.server_id, clock=env.clock)
        env.app.identity_sessions = self.store
        env.app.identity_ipv6 = True

    def page_headers(self, **extra) -> dict:
        host = f"{NAME}:{self.env.pp}"
        return {"Host": host, "Origin": f"http://{host}", "Sec-Fetch-Site": "same-origin", "X-Status-Board": "1", **extra}

    def owner(self) -> SimpleNamespace:
        response = handoff.request(self.env.pp, "POST", identity.SESSION_PATH, body={}, origin=False, headers=self.page_headers(Cookie=self.credential))
        self.assertEqual(response.status, 200, response.body)
        pair = response.cookie_named("skillsync_id_").split(";")[0]
        return SimpleNamespace(pair=pair, csrf=response.json()["csrf"], auth={"Cookie": pair, "X-Skillsync-CSRF": response.json()["csrf"]})

    def proto(self, method: str, path: str, port: int | None = None, **kw):
        """A request of the browser to the origin of the prototypes under skillsync.localhost."""
        port = port or self.env.xp
        return handoff.request(port, method, path, host=f"{NAME}:{port}", origin=f"http://{NAME}:{port}", **kw)

    def begin(self, port: int | None = None) -> tuple[str, str]:
        response = self.proto("GET", "/_handoff/begin", port)
        self.assertEqual(response.status, 303, response.body)
        return response.cookie().split(";")[0], re.search(r"challenge=([0-9a-f]{64})$", response.headers["location"]).group(1)

    def issue(self, who, challenge: str):
        return handoff.request(self.env.pp, "POST", "/_api/v1/handoff", body={"challenge": challenge}, origin=False,
                               headers=self.page_headers(**who.auth))

    def hand_over(self, who) -> tuple:
        """`(answer of the exchange, child cookie pair or None)`."""
        nonce, challenge = self.begin()
        issued = self.issue(who, challenge)
        self.assertEqual(issued.status, 200, issued.body)
        done = self.proto("POST", "/_handoff", form="code=%s" % issued.json()["code"], headers={"Cookie": nonce})
        child = done.cookie_named(self.store.child_cookie_name)
        return done, child.split(";")[0] if child else None

    def me(self, cookie: str, **headers) -> dict:
        return self.proto("GET", "/_api/v1/session", headers={"Cookie": cookie, **headers}).json()

    def test_the_owner_is_handed_over_without_approver_and_developer(self):
        who = self.owner()
        done, child = self.hand_over(who)
        self.assertEqual(done.status, 303, done.body)
        self.assertTrue(child.startswith(f"skillsync_idh_{self.server_id}="), child)
        line = done.cookie_named(self.store.child_cookie_name)
        for flag in ("HttpOnly", "SameSite=Strict", "Path=/"):
            self.assertIn(flag, line)
        me = self.me(child)
        self.assertEqual(me["user"]["login"], ds.IDENTITY_LOGIN)
        for role in ("approver", "acceptor", "developer"):
            self.assertNotIn(role, me["user"]["roles"])
        self.assertIsNotNone(me["csrf"])
        record = [json.loads(path.read_text(encoding="utf-8")) for path in (self.identity_dir / ds.IDENTITY_SESSIONS_DIR).glob("*.json")]
        self.assertEqual(sorted("parent" in item for item in record), [False, True], "a page session and its child")
        # the child cookie opens nothing on the page, the page cookie nothing on the origin of the prototypes
        token = child.partition("=")[2]
        page = handoff.request(self.env.pp, "GET", "/_api/v1/session", origin=False,
                               headers={"Host": f"{NAME}:{self.env.pp}", "Cookie": f"skillsync_id_{self.server_id}={token}"})
        self.assertIsNone(page.json()["user"])
        self.assertIsNone(self.me(who.pair)["user"])
        # no new password there either
        refused = self.proto("POST", "/_api/v1/password", body={"current": "a" * 20, "new": "b" * 20},
                             headers={"Cookie": child, "X-Skillsync-CSRF": me["csrf"]})
        self.assertEqual(refused.status, 403, refused.body)

    def test_the_journal_names_the_owner(self):
        who = self.owner()
        done, _child = self.hand_over(who)
        self.assertEqual(done.status, 303)
        lines = [json.loads(line) for line in (Path(self.env.run_dir) / "audit.jsonl").read_text(encoding="utf-8").splitlines()]
        events = {(line.get("event"), line.get("account")) for line in lines}
        self.assertIn(("handoff_issued", ds.IDENTITY_LOGIN), events, lines)
        self.assertIn(("handoff_redeemed", ds.IDENTITY_LOGIN), events, lines)

    def test_the_child_cannot_accept_a_project(self):
        # `developer` and `acceptor` need a password session of the page: the handed-over owner is refused like any handed-over account
        who = self.owner()
        _done, child = self.hand_over(who)
        csrf = self.me(child)["csrf"]
        refused = self.proto("POST", "/_api/v1/project/accept", body={"cid": "cid-owner-1", "versions": {}},
                             headers={"Cookie": child, "X-Skillsync-CSRF": csrf})
        self.assertEqual((refused.status, refused.json().get("error")), (403, "forbidden"), refused.body)

    def test_the_child_ends_with_an_unpair_of_another_process(self):
        who = self.owner()
        _done, child = self.hand_over(who)
        self.assertEqual(self.me(child)["user"]["login"], ds.IDENTITY_LOGIN)   # control
        code = ("import sys; sys.path.insert(0, sys.argv[1]); from skillsync_workflow.dashboard import identity; "
                "print(identity.IdentityStore(sys.argv[2]).unpair())")
        done = subprocess.run([sys.executable, "-c", code, str(ROOT), str(self.identity_dir)], capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, done.stdout.strip()), (0, "1"), done.stderr)
        self.assertIsNone(self.me(child)["user"])
        self.assertFalse((self.identity_dir / ds.IDENTITY_SESSIONS_DIR).exists() and any((self.identity_dir / ds.IDENTITY_SESSIONS_DIR).iterdir()))

    def test_the_child_ends_with_its_page_session(self):
        who = self.owner()
        _done, child = self.hand_over(who)
        self.env.clock.advance(ds.IDENTITY_IDLE + 1)   # the page session is idle too long; the child has no idle limit of its own
        self.assertIsNone(self.me(child)["user"])
        who = self.owner()
        _done, child = self.hand_over(who)
        self.assertEqual(self.me(child)["user"]["login"], ds.IDENTITY_LOGIN)   # control
        out = handoff.request(self.env.pp, "POST", "/_api/v1/logout", body={}, origin=False, headers=self.page_headers(**who.auth))
        self.assertEqual(out.status, 204, out.body)
        self.assertIsNone(self.me(child)["user"])

    def test_the_child_ends_at_the_absolute_limit(self):
        who = self.owner()
        _done, child = self.hand_over(who)
        for _ in range(int(ds.IDENTITY_MAX // (ds.IDENTITY_IDLE - 60)) + 1):   # the page renews its session all the time
            self.env.clock.advance(ds.IDENTITY_IDLE - 60)
            handoff.request(self.env.pp, "POST", identity.SESSION_PATH, body={}, origin=False,
                            headers=self.page_headers(Cookie=f"{who.pair}; {self.credential}"))
        self.assertIsNone(self.me(child)["user"])

    def test_the_child_needs_the_conditions_of_the_identity(self):
        who = self.owner()
        _done, child = self.hand_over(who)
        app = self.env.app
        for name, value in (("identity_ipv6", False), ("single_origin", True)):
            with self.subTest(flag=name):
                before = getattr(app, name, None)
                setattr(app, name, value)
                try:
                    self.assertIsNone(self.me(child)["user"])
                finally:
                    setattr(app, name, before)
        app.config.trust_proxy = True
        try:
            self.assertIsNone(self.me(child)["user"])
        finally:
            app.config.trust_proxy = False
        self.assertIsNone(self.me(child, **{"X-Forwarded-For": "203.0.113.9"})["user"])
        self.assertEqual(self.me(child)["user"]["login"], ds.IDENTITY_LOGIN)   # control

    def test_no_handover_while_the_server_does_not_hold_ipv6(self):
        who = self.owner()
        self.env.app.identity_ipv6 = False
        _nonce, challenge = self.begin()
        issued = self.issue(who, challenge)
        self.assertNotEqual(issued.status, 200, "without [::1] the identity session is not honoured, so no code")
        self.env.app.identity_ipv6 = True
        done, child = self.hand_over(who)   # control
        self.assertEqual(done.status, 303)
        self.assertIsNotNone(child)

    def test_the_engine_handler_alone_takes_no_identity_handover(self):
        # the origin of the prototypes without the handler of the status page (a host of the engine): the code is redeemed by nothing
        who = self.owner()
        plain = handoff.ps.PrototypeHTTPServer(("127.0.0.1", 0), handoff.ps.PrototypeRequestHandler, self.env.app, origin_kind="proto")
        self.env._start(plain)
        number = plain.server_address[1]
        self.env.config.prototype_url = "http://127.0.0.1:%d" % number
        self.env.app.origins = ports.Origins(None, None, [self.env.pp], number)
        nonce, challenge = self.begin(number)
        issued = self.issue(who, challenge)
        self.assertEqual(issued.status, 200, issued.body)
        done = self.proto("POST", "/_handoff", number, form="code=%s" % issued.json()["code"], headers={"Cookie": nonce})
        self.assertNotEqual(done.status, 303)
        self.assertIsNone(done.cookie_named("skillsync_idh_"))
        self.assertIsNone(done.cookie_named("skillsync_proto_"))


# --------------------------------------------------------------------------- the store: the marker, the sessions, `show`, `pair`

class StoreA2b(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="skillsync-identity-a2b-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.store = identity.IdentityStore(self.tmp / "identity")
        self.found = [{"port": 5160, "serverId": SERVER_ID}]

    def report(self):
        return identity.pair_report(stdin=Terminal(), store=self.store, servers=lambda _port: list(self.found),
                                    probe=lambda address, _port: ("answer", SERVER_ID) if address == "127.0.0.1" else ("free", None))

    def test_the_first_pair_turns_the_identity_on_and_asks_for_a_restart(self):
        self.assertFalse(self.store.active())
        report = self.report()
        self.assertEqual((report["status"], report["code"]), ("BLOCKED", "restart-needed"))
        self.assertTrue(self.store.active())
        self.assertTrue((self.tmp / "identity" / identity.ENABLED_FILE).is_file())
        self.assertFalse((self.tmp / "identity" / identity.TOKENS_FILE).exists(), "no token for a page that does not hold [::1]")
        self.assertEqual(self.report()["code"], "restart-needed", "a page still without [::1] gets no token")
        self.found[0]["identityIpv6"] = True
        self.assertEqual(self.report()["status"], "PASS")   # control

    def test_a_page_that_could_not_take_ipv6(self):
        self.found[0]["identityIpv6"] = False
        report = self.report()
        self.assertEqual((report["status"], report["code"]), ("BLOCKED", "ipv6-unavailable"))
        self.assertIn("[::1]", report["reason"])
        self.assertFalse((self.tmp / "identity" / identity.TOKENS_FILE).exists())

    def test_unpair_removes_the_marker_and_the_sessions(self):
        self.store.enable()
        pairing, _secret = self.store.add_pairing()
        sessions = ds.IdentitySessionStore(identity.IdentityStore(self.tmp / "identity"), SERVER_ID)
        sessions.create(pairing.id)
        directory = self.tmp / "identity" / ds.IDENTITY_SESSIONS_DIR
        self.assertEqual(len(list(directory.glob("*.json"))), 1)
        self.assertEqual(self.store.unpair(), 1)
        self.assertFalse(directory.exists())
        self.assertFalse(self.store.active())
        self.assertFalse((self.tmp / "identity" / identity.ENABLED_FILE).exists())

    def test_unpair_of_a_marker_alone(self):
        self.store.enable()
        self.assertTrue(self.store.active())
        self.assertEqual(self.store.unpair(), 0)
        self.assertFalse(self.store.active())

    @unittest.skipUnless(os.name != "nt", "symlinks")
    def test_unpair_never_follows_a_linked_sessions_directory(self):
        self.store.add_pairing()
        elsewhere = self.tmp / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "keep.json").write_text("{}", encoding="utf-8")
        os.symlink(elsewhere, self.tmp / "identity" / ds.IDENTITY_SESSIONS_DIR)
        self.store.unpair()
        self.assertTrue((elsewhere / "keep.json").is_file())
        self.assertFalse((self.tmp / "identity" / ds.IDENTITY_SESSIONS_DIR).exists())

    def test_show_counts_the_identity_sessions(self):
        pairing, _secret = self.store.add_pairing()
        report = identity.show_report(self.store)
        self.assertEqual((report["sessions"], report["pairings"][0]["sessions"]), (0, 0))
        sessions = ds.IdentitySessionStore(identity.IdentityStore(self.tmp / "identity"), SERVER_ID)
        sessions.create(pairing.id)
        sessions.create(pairing.id)
        report = identity.show_report(self.store)
        self.assertEqual((report["sessions"], report["pairings"][0]["sessions"]), (2, 2))
        lines = identity.render(report, "en")
        self.assertTrue(any("2 identity sessions" in line for line in lines), lines)
        self.assertTrue(any("2 sesje" in line for line in identity.render(report, "pl")))


class Canonical(unittest.TestCase):
    def test_the_canonical_address_needs_ipv6_a_pairing_and_a_page_socket(self):
        server = {"identityIpv6": True, "role": "page"}
        with mock.patch.object(dashboard_token, "owner_paired", return_value=True):
            self.assertTrue(dashboard_token.canonical_identity(server))
            self.assertTrue(dashboard_token.canonical_identity({"identityIpv6": True, "role": "both"}))
            for other in ({"identityIpv6": False, "role": "page"}, {"role": "page"}, {"identityIpv6": True, "role": "read"}):
                self.assertFalse(dashboard_token.canonical_identity(other), other)
        with mock.patch.object(dashboard_token, "owner_paired", return_value=False):
            self.assertFalse(dashboard_token.canonical_identity(server))


class HoldIpv6(unittest.TestCase):
    def test_nothing_is_taken_on_a_machine_without_the_identity(self):
        with mock.patch.object(identity.IdentityStore, "active", return_value=False), \
                mock.patch.object(identity, "default_store", return_value=identity.IdentityStore(Path(tempfile.gettempdir()) / "x")):
            self.assertFalse(srv.identity_wanted(SimpleNamespace()))
        with mock.patch.object(identity, "default_store", return_value=SimpleNamespace(active=lambda: True)):
            self.assertTrue(srv.identity_wanted(SimpleNamespace()))
            self.assertFalse(srv.identity_wanted(SimpleNamespace(single_origin=True)))
            self.assertFalse(srv.identity_wanted(SimpleNamespace(trust_proxy=True)))
        self.assertEqual(srv._identity_start(SimpleNamespace(), False, [], "en"), [])

    @unittest.skipUnless(ipv6_loopback(), "no IPv6 loopback on this machine")
    def test_one_port_taken_on_ipv6_keeps_nothing(self):
        made = []

        def make(port):
            def build(address):
                sock = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
                reuse(sock)
                sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
                sock.bind((address, port))
                sock.listen(1)
                item = SimpleNamespace(sock=sock, closed=False)
                item.server_close = lambda: (sock.close(), setattr(item, "closed", True))
                made.append(item)
                return item
            return build

        first = free_both()
        second = free_both(skip=(first,))
        other = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
        reuse(other)
        other.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        try:
            other.bind(("::1", second))
        except OSError:
            other.close()
            self.skipTest("[::1] at the second port cannot be taken")
        other.listen(1)
        self.addCleanup(other.close)
        servers, problem = srv.hold_ipv6_loopback([(first, ["127.0.0.1"], make(first)), (second, ["127.0.0.1"], make(second))])
        self.assertEqual(servers, [])
        self.assertIn(f"[::1]:{second}", problem)
        self.assertTrue(all(item.closed for item in made), "the socket of the first port is closed again")
        other.close()
        servers, problem = srv.hold_ipv6_loopback([(first, ["127.0.0.1"], make(first)), (second, ["::"], make(second))])
        self.assertIsNone(problem)   # control; a port bound to `::` is covered by its own socket
        self.assertEqual(len(servers), 1)
        for item in servers:
            item.server_close()

    def test_the_prototype_port_skips_a_port_whose_ipv6_is_taken(self):
        """Review A2b m6: with the identity on, the automatic port of the prototypes is not one where another program holds [::1] (the
        server could not hold [::1] there and the whole identity would be off); without the identity, or with `--prototype-port`, as before."""
        class Origin:
            def __init__(self, address, *args, **kwargs):
                self.port, self.companion = address[1], None

        def chosen(ipv6, bind="127.0.0.1", explicit=None):
            app = SimpleNamespace(public_url=None, config=SimpleNamespace(prototype_url=None))
            board = SimpleNamespace(lang=lambda: "en", approve_hosts=set(), read_hosts=set())
            taken = lambda address, port: address == "::1" and port == 5173   # noqa: E731 - [::1] of page + 2 belongs to another program
            with mock.patch.object(srv, "PrototypeOriginServer", Origin), mock.patch.object(srv, "open_loopback_companion", return_value=None), \
                    mock.patch.object(srv.ports, "port_taken", side_effect=taken), mock.patch.object(dashboard_token, "port_owner", return_value=None):
                return srv.open_prototype_origin(app, board, SimpleNamespace(prototype_port=explicit), bind, 5171, (5171,), single_port=False,
                                                 ipv6=ipv6).port

        self.assertEqual(chosen(True), 5174)
        self.assertEqual(chosen(False), 5173, "control: without the identity [::1] is not looked at")
        self.assertEqual(chosen(True, bind="::"), 5173, "a socket on :: holds [::1] itself")
        self.assertEqual(chosen(True, explicit=5173), 5173, "an explicit port is kept (the identity is then off, with a warning)")

    def test_the_proto_app_says_whether_it_holds_ipv6(self):
        app = SimpleNamespace()
        with mock.patch.object(srv, "hold_ipv6_loopback", return_value=([], "[::1]:1 (taken)")), mock.patch.object(srv, "log") as said:
            self.assertEqual(srv._identity_start(app, True, [], "en"), [])
        self.assertIs(app.identity_ipv6, False)
        self.assertIn("[::1]:1", said.call_args[0][0])
        self.assertIs(srv._identity_state(app, True), False)
        self.assertIsNone(srv._identity_state(app, False))
        with mock.patch.object(srv, "hold_ipv6_loopback", return_value=([], None)):
            srv._identity_start(app, True, [], "en")
        self.assertIs(app.identity_ipv6, True)
        self.assertIs(srv._identity_state(app, True), True)


# --------------------------------------------------------------------------- the real server: [::1], the state file, the address

class RealServer(PairingCase):
    """`dashboard serve` of a temporary project on an isolated machine (`PairingCase` turns the identity on before the start)."""

    def state(self, port: int) -> dict:
        for path in state_files(self.env):
            record = json.loads(path.read_text(encoding="utf-8"))
            if record.get("port") == port:
                return record
        self.fail(f"no state file of port {port}")

    def ipv6_taken(self, port: int) -> bool:
        return not bindable(socket.AF_INET6, "::1", port)

    def test_a_page_of_a_machine_with_the_identity_holds_ipv6(self):
        self.store.add_pairing()
        server, port, server_id = self.start()
        proto = http_request("127.0.0.1", port, "GET", "/api/status").data["prototype"]["port"]
        self.assertIs(self.state(port).get("identityIpv6"), True)
        self.assertTrue(self.ipv6_taken(port), "[::1] at the port of the page")
        self.assertTrue(self.ipv6_taken(proto), "[::1] at the port of the prototypes")
        conn = http.client.HTTPConnection("::1", port, timeout=10)
        try:
            conn.putrequest("GET", "/healthz", skip_host=True, skip_accept_encoding=True)
            conn.putheader("Host", f"{NAME}:{port}")
            conn.endheaders()
            answer = json.loads(conn.getresponse().read())
        finally:
            conn.close()
        self.assertEqual(answer["serverId"], server_id, "the page itself answers on [::1]")
        self.assertIn(f"http://{NAME}:{port}/", server.log())
        done = self.cli("dashboard", "url", str(self.project), "--port", str(port), "--json", *LAYER)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn(f"http://{NAME}:{port}/", done.stdout)

    def ipv6_health(self, port: int) -> tuple[int, dict]:
        conn = http.client.HTTPConnection("::1", port, timeout=10)
        try:
            conn.putrequest("GET", "/healthz", skip_host=True, skip_accept_encoding=True)
            conn.putheader("Host", f"localhost:{port}")
            conn.endheaders()
            response = conn.getresponse()
            return response.status, json.loads(response.read() or b"{}")
        finally:
            conn.close()

    def test_two_ports_hold_ipv6_on_the_read_and_the_approve_port(self):
        """Review A2b m4/m5: `--read-port R --approve-port A` on a paired machine holds [::1] on R, A and the port of the prototypes (the
        page itself answers there); `dashboard url` names the approve socket by the identity, its `readUrl` never (no identity on R)."""
        self.store.add_pairing()
        server = self.serve(mode="two")
        read_port, approve_port = server.ports
        server_id = http_request("127.0.0.1", approve_port, "GET", "/healthz").data["serverId"]
        proto = http_request("127.0.0.1", approve_port, "GET", "/api/status").data["prototype"]["port"]
        for port, role in ((read_port, "read"), (approve_port, "approve")):
            with self.subTest(role=role):
                self.assertIs(self.state(port).get("identityIpv6"), True)
                self.assertTrue(self.ipv6_taken(port), f"[::1] at the {role} port")
                status, answer = self.ipv6_health(port)
                self.assertEqual((status, answer.get("serverId")), (200, server_id), f"the page itself answers on [::1] at the {role} port")
        self.assertTrue(self.ipv6_taken(proto), "[::1] at the port of the prototypes")
        done = self.cli("dashboard", "url", str(self.project), "--port", str(approve_port), "--json", *LAYER)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        answer = json.loads(done.stdout)
        self.assertEqual(answer["url"], f"http://{NAME}:{approve_port}/")
        self.assertEqual(answer["readUrl"], f"http://127.0.0.1:{read_port}/", "the read socket has no identity: never skillsync.localhost")

    def test_without_a_pairing_the_address_stays_the_loopback(self):
        _server, port, _server_id = self.start()   # the marker only: [::1] is held, no browser is paired yet
        self.assertIs(self.state(port).get("identityIpv6"), True)
        done = self.cli("dashboard", "url", str(self.project), "--port", str(port), "--json", *LAYER)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertNotIn(NAME, done.stdout)
        self.assertIn(f"127.0.0.1:{port}", done.stdout)

    def test_a_page_that_cannot_take_ipv6_says_so_and_gives_no_session(self):
        _pairing, secret = self.store.add_pairing()
        port = free_both()
        other = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
        reuse(other)
        try:
            other.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            other.bind(("::1", port))
        except OSError:
            other.close()
            self.skipTest("[::1] at the port of the page cannot be taken")
        other.listen(4)
        self.addCleanup(other.close)
        server = self.serve(port=port)
        self.assertIs(self.state(port).get("identityIpv6"), False)
        self.assertIn("[::1]", server.log())
        reply = self.session(port, f"{identity.CREDENTIAL_COOKIE}={secret}")
        self.assertEqual((reply.status, reply.data.get("code")), (503, "identity_ipv6"), reply.text[:300])
        self.assertNotIn(f"http://{NAME}:{port}/", server.log())


EXCLUSIVE_SPY = '''import json, os, sys
sys.path.insert(0, {root!r})
from skillsync_workflow.dashboard import http as _srv


def _spy():
    """`exclusive_option` of the server: records the address of every socket that asks for its address exclusively (`SO_EXCLUSIVEADDRUSE`
    on Windows) and asks for nothing (None), so the test sees on every system what Windows would get."""
    owner = sys._getframe(1).f_locals.get("self")
    address = getattr(owner, "server_address", None) or ("?", 0)
    with open(os.environ["SKILLSYNC_TEST_EXCLUSIVE_SPY"], "a", encoding="utf-8") as handle:
        handle.write(json.dumps([os.getpid(), str(address[0]), int(address[1])]) + "\\n")
    return None


_srv.exclusive_option = _spy
'''


def loopback_alias_bindable() -> bool:
    """127.0.0.2 is an address of this machine (Linux, Windows; not macOS without an alias)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.2", 0))
        return True
    except OSError:
        return False


class ExclusiveSockets(PairingCase):
    """Review A2b M1: on a machine with the owner identity every socket of the page asks for its address exclusively (Windows: another
    process could otherwise bind the narrower address beside it and take the connections of the identity): the page socket and the one
    beside it in the single-port mode, and [::1] of the page and of the prototypes in both modes. Without the identity the calls stay those
    of 2.8. The real `dashboard serve` runs with `exclusive_option` replaced by a recorder (a `sitecustomize` of the test)."""

    def setUp(self) -> None:
        super().setUp()
        spy = self.tmp / "spy"
        spy.mkdir()
        (spy / "sitecustomize.py").write_text(EXCLUSIVE_SPY.format(root=str(ROOT)), encoding="utf-8")
        self.record = self.tmp / "exclusive.jsonl"
        self.env["SKILLSYNC_TEST_EXCLUSIVE_SPY"] = str(self.record)
        self.env["PYTHONPATH"] = os.pathsep.join(filter(None, (str(spy), str(ROOT), self.env.get("PYTHONPATH"))))

    def exclusive(self, server) -> set:
        lines = self.record.read_text(encoding="utf-8").splitlines() if self.record.exists() else []
        # one server per test, so every line is its own: no pid filter (a Windows venv starts the server as a child of `server.proc`)
        return {(address, port) for _pid, address, port in map(json.loads, lines)}

    def proto_port(self, asked: set, pages) -> int:
        found = {port for _address, port in asked} - set(pages)
        self.assertEqual(len(found), 1, asked)
        return found.pop()

    def single_port(self, identity_on: bool) -> None:
        if not identity_on:
            self.store.unpair()
        address = "127.0.0.2" if loopback_alias_bindable() else "127.0.0.1"
        server = self.serve(mode="port", address=address)
        page = server.port
        asked = self.exclusive(server)
        proto = self.proto_port(asked, (page,))
        beside = {("127.0.0.1", page)} if address != "127.0.0.1" else set()
        proto_beside = {("127.0.0.1", proto)} if address != "127.0.0.1" else set()
        if identity_on:
            expected = {(address, page), ("::1", page), (address, proto), ("::1", proto)} | beside | proto_beside
        else:
            expected = {(address, proto)} | proto_beside   # as in 2.8: the single-port page socket (and the one beside it) is not exclusive
        self.assertEqual(asked, expected)

    def two_ports(self, identity_on: bool) -> None:
        if not identity_on:
            self.store.unpair()
        server = self.serve(mode="two")
        read_port, approve_port = server.ports
        asked = self.exclusive(server)
        proto = self.proto_port(asked, server.ports)
        expected = {("127.0.0.1", read_port), ("127.0.0.1", approve_port), ("127.0.0.1", proto)}
        if identity_on:
            expected |= {("::1", read_port), ("::1", approve_port), ("::1", proto)}
        self.assertEqual(asked, expected)

    def test_single_port_with_the_identity(self):
        self.single_port(True)

    def test_single_port_without_the_identity(self):
        self.single_port(False)

    def test_two_ports_with_the_identity(self):
        self.two_ports(True)

    def test_two_ports_without_the_identity(self):
        self.two_ports(False)


STOP_SPY = '''import os, sys
sys.path.insert(0, {root!r})
from skillsync_workflow.dashboard import http as _srv

_real = _srv._start_listeners


def _stop(servers, name):
    """A Ctrl+C in the start window: just before the [::1] sockets of the page would start serving."""
    if name == "serve-ipv6":
        with open(os.environ["SKILLSYNC_TEST_STOP_SPY"], "a", encoding="utf-8") as handle:
            handle.write("%d\\n" % len(servers))
        raise KeyboardInterrupt
    return _real(servers, name)


_srv._start_listeners = _stop
'''


class StopInTheStartWindow(PairingCase):
    """Review A2b m3: a stop (Ctrl+C, SIGTERM) before the [::1] sockets of the single-port page serve ends the server; `shutdown` of a socket
    that never served would wait for ever."""

    def test_a_stop_before_the_ipv6_sockets_serve_does_not_hang(self):
        spy = self.tmp / "spy"
        spy.mkdir()
        (spy / "sitecustomize.py").write_text(STOP_SPY.format(root=str(ROOT)), encoding="utf-8")
        record = self.tmp / "stopped.txt"
        self.env["SKILLSYNC_TEST_STOP_SPY"] = str(record)
        self.env["PYTHONPATH"] = os.pathsep.join(filter(None, (str(spy), str(ROOT), self.env.get("PYTHONPATH"))))
        port = free_both()
        done = self.cli("dashboard", "serve", str(self.project), "--port", str(port), "--host", "127.0.0.1", *LAYER, timeout=60)
        self.assertEqual(record.read_text(encoding="utf-8").split(), ["1"], "the page held [::1] and was stopped before it served there")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        report = done.stdout[[match.start() for match in re.finditer(r"(?m)^\{", done.stdout)][-1]:]   # the JSON report is the last block
        self.assertEqual((json.loads(report)["status"], json.loads(report).get("stopped")), ("PASS", True), done.stdout)


@unittest.skipUnless(ipv6_loopback(), "no IPv6 loopback on this machine")
class RealServerWithoutIdentity(PairingCase):
    def setUp(self) -> None:
        super().setUp()
        self.store.unpair()   # PairingCase turned it on: this machine has no identity (K6)

    def test_a_machine_without_the_identity_starts_as_before(self):
        _server, port, _server_id = self.start()
        record = next(json.loads(path.read_text(encoding="utf-8")) for path in state_files(self.env)
                      if json.loads(path.read_text(encoding="utf-8")).get("port") == port)
        self.assertNotIn("identityIpv6", record)
        self.assertTrue(bindable(socket.AF_INET6, "::1", port), "nothing of the page on [::1]")
        data = http_request("127.0.0.1", port, "GET", "/_api/v1/session").data
        self.assertNotIn("identity", data.get("server") or {})
        self.assertFalse(self.store.active())


if __name__ == "__main__":
    unittest.main()
