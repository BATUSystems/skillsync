"""The TLS listener of the team (CORE-NOPASS, step B3b): the socket that a member's browser reaches with a client certificate.

One more socket of `dashboard serve`, on its own port (`dashboard.identity.tls` of the machine config), only when the team identity is on for the
project (`dashboard_listen.tls_decision`) and the server certificate passes `team.server_credentials_ok`. The password of the owner stays on the
plain HTTP sockets (the loopback), as today: this socket never carries a password page and never falls back to HTTP.

* The context asks for a client certificate but does not require one (`CERT_OPTIONAL`): a request without a certificate is answered (`/healthz`, the
  page of the next step), a certificate that the CA of the team does not vouch for (another CA, expired, no `clientAuth`, a name outside the
  `nameConstraints` of the CA) ends the handshake with an alert. The minimum is TLS 1.2.
* The handshake does NOT run in the accept loop (`do_handshake_on_connect=False`): `TlsHandler.setup` runs it in the thread of the connection with a
  total limit of `HANDSHAKE_SECONDS`, so a client that opens a connection and says nothing (or drips bytes) holds only its own thread and is closed.
* The SHA-256 of the DER of the client certificate is kept on the handler (`client_fingerprint`, None without a certificate). Whether the
  fingerprint is in the registry of the team, and the session made from it, are the next step (B3c); this step only delivers the fingerprint and the context.
* The context of every request on this socket is `cert` (`SessionRoutesMixin._context`: the socket says it, no header or peer does), so the cookie
  is `Secure` and `__Host-` (`sessions.identity_cookie_name(..., secure=True)`). Only the paths of `TLS_ALLOWED_PATHS` (and the files of the page under
  `TLS_ASSET_PREFIX`) are answered; the prototypes, the login link, the frame, the handover and the stream `/events` are off here (404).
* Every read of project data (`TLS_DATA_PATHS`) needs a live `cert` session at THAT request (B3d): the fingerprint of the connection is the one of the session, and
  it is in the approved registry now; a request without a certificate, with a certificate the registry does not list, or from a member without a session is
  refused (401), also a `GET`. The stream `/events` is off: it would hold a session open past the removal of a member; the page polls instead.

Standard library only; `ssl` is imported when the listener starts, so a machine without it starts the dashboard as before.
"""
from __future__ import annotations

import hashlib
import ipaddress
import re
import socket
import threading
from urllib.parse import urlparse

from .. import i18n
from . import http as dashboard_http
from . import ports
from . import team

HANDSHAKE_SECONDS = 3.0
MAX_HANDSHAKES = 32   # handshakes running at once; a connection beyond it is closed at once (a flood of half-open connections holds no more threads)
# The paths this listener answers (one place). Everything else is 404 with a message (the prototypes, the login link, the handover, the stream `/events`).
# `TLS_OPEN_PATHS` need no session at this gate: the health check, the static shell of the page (the HTML, scripts and styles carry no data of the
# project, `/api/descriptions` is the static help text), the sign-in and session routes (they decide by themselves) and the consents (the consent
# gate checks the session, the role and the CSRF token). `TLS_DATA_PATHS` are the reads of the page: each request needs a live `cert` session of a
# certificate that is in the approved registry NOW (see `TlsHandler._session_gate`). A path that is added to `TLS_ALLOWED_PATHS` only is therefore
# answered behind the session, never open.
TLS_OPEN_PATHS = frozenset({"/healthz", "/", "/index.html", "/api/descriptions", "/_identity/cert-session", "/_api/v1/session", "/_api/v1/logout",
                            "/api/approve", "/api/feedback-approve", "/api/plan-status"})
TLS_DATA_PATHS = frozenset({"/api/status", "/api/tabs", "/api/history", "/api/plans", "/api/plan-doc", "/api/doc", "/api/tests"})
TLS_ALLOWED_PATHS = TLS_OPEN_PATHS | TLS_DATA_PATHS
TLS_ASSET_PREFIX = "/assets/"   # the static files of the page (`dashboard.http.ASSET_NAME_RE` decides which names exist)
_SAN_RE = re.compile(r"X509v3 Subject Alternative Name:[^\n]*\n\s*([^\n]+)")


def make_context(cert_path, key_path, ca_path):
    """The server context: TLS 1.2 or later, a client certificate asked for and checked against `ca_path` when it is sent, not required."""
    import ssl
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.verify_mode = ssl.CERT_OPTIONAL
    context.options |= getattr(ssl, "OP_NO_RENEGOTIATION", 0)   # no renegotiation: the certificate of a connection is the one of its handshake
    context.load_verify_locations(cafile=str(ca_path))
    context.load_cert_chain(str(cert_path), str(key_path))
    return context


def certificate_names(cert_path) -> frozenset:
    """The DNS names (lower case, a wildcard as written) and the IP addresses of the subjectAltName of a certificate; the `Host` names of the listener."""
    text = team._ok(["x509", "-noout", "-text", "-in", str(cert_path)], "reading the server certificate").decode("utf-8", "replace")
    found = _SAN_RE.search(text)
    names = set()
    for item in (found.group(1).split(",") if found else ()):
        kind, _sep, value = item.strip().partition(":")
        value = value.strip().lower()
        if kind == "DNS" and value:
            names.add(value)
        elif kind == "IP Address" and value:
            try:
                names.add(str(ipaddress.ip_address(value)))
            except ValueError:
                continue
    return frozenset(names)


def host_listed(host: str, names) -> bool:
    """Is `host` (a `Host` without its port) one of `names`: an exact name or address, or `x.example` under a `*.example` entry (one label)."""
    host = (host or "").strip().lower()
    if not host:
        return False
    try:
        host = str(ipaddress.ip_address(host))
    except ValueError:
        pass
    if host in names:
        return True
    head, dot, rest = host.partition(".")
    return bool(dot and head and ("*." + rest) in names)


class TlsHandler(dashboard_http.Handler):
    """A request on the TLS listener: the handshake in this thread (limit `HANDSHAKE_SECONDS`), the fingerprint of the client certificate and the
    short list of the paths this socket answers."""

    role = ports.ROLE_PAGE
    client_fingerprint = None   # SHA-256 (hex) of the DER of the certificate the client sent on THIS connection; None = it sent none
    handshake_ok = False

    def setup(self):
        self.client_fingerprint, self.handshake_ok = None, False
        sock, limit, outcome = self.request, float(getattr(self.server, "handshake_seconds", HANDSHAKE_SECONDS)), "ok"

        def expire():   # the total limit: a client that drips bytes would renew a plain socket timeout for ever
            try:
                socket.socket.shutdown(sock, socket.SHUT_RDWR)
            except (OSError, ValueError):
                pass

        slots = getattr(self.server, "handshake_slots", None)
        if slots is not None and not slots.acquire(blocking=False):   # too many handshakes at once: this one is closed without being read
            outcome = "Busy"
            expire()
        else:
            timer = None
            try:   # the slot is released whatever happens below, also when the timer cannot be created or started
                timer = threading.Timer(limit, expire)
                timer.daemon = True
                timer.start()
                sock.settimeout(limit)
                sock.do_handshake()
                der = sock.getpeercert(binary_form=True)
                self.client_fingerprint = hashlib.sha256(der).hexdigest() if der else None
                self.handshake_ok = True
            except (OSError, ValueError) as error:   # an alert, a reset, the limit: the connection is closed, nothing reaches the loop
                outcome = type(error).__name__
            except RuntimeError as error:   # the timer could not be started: the connection is refused, the slot is released below
                outcome = type(error).__name__
                self.handshake_ok = False
            finally:
                if timer is not None:
                    timer.cancel()
                if slots is not None:
                    slots.release()
        observer = getattr(self.server, "handshake_observer", None)
        if observer is not None:
            observer(self.client_fingerprint, outcome)
        super().setup()   # sets the ordinary socket timeout of the handler and the streams

    def handle(self):
        if not self.handshake_ok:
            self.close_connection = True
            return
        super().handle()

    def _host_allowed(self, host: str) -> bool:
        return host_listed(host, getattr(self.server, "tls_names", frozenset()))

    def _page_url(self):
        return "https://" + (self.headers.get("Host") or "")   # the origin of this request (the `Host` passed `_host_allowed`)

    def _prototype_url(self):
        return None   # no prototypes on this socket

    def _prototype_facts(self, board) -> dict:
        return {**super()._prototype_facts(board), "url": None, "frame": False}   # no link, no frame and no handover whatever the flags say

    def _canonical_redirect(self, route: str) -> bool:
        return False   # a document of this socket is never sent to the (plain) origin that `--public-url` names

    def _with_frame_notice(self, body: bytes) -> bytes:
        return body   # the notice names the plain address of the page: there is no frame here

    def _html_policy(self) -> str:
        return dashboard_http.CSP + "; frame-src 'none'"   # the CSP of the page, and no frame at all

    def _common_headers(self) -> None:
        super()._common_headers()   # no-store, nosniff, no-referrer, DENY, same-origin opener
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Vary", "Cookie")   # the answer depends on the cookie (and the certificate): no shared cache may reuse it

    def _session_gate(self) -> bool:
        """True when this request holds a live `cert` session of a certificate that is in the approved registry now (`_cert_lookup`: the session of
        THIS connection's certificate, the registry read at this request, the team on). Otherwise the answer is sent here, with no data of the project:
        401 `cert_required` (no certificate), 401 `not_a_member` (a certificate the registry does not list), 401 `cert_session_required` (a member
        without a session: sign in at `/_identity/cert-session`), 403 `registry_unavailable` (the registry cannot be read: nobody is let in)."""
        if self._cert_lookup() is not None:
            return True
        member, decided = self._cert_member_state()
        if not getattr(self, "client_fingerprint", None):
            status, code, key = 401, "cert_required", "identity.srv.certRequired"
        elif not decided:
            status, code, key = 403, "registry_unavailable", "identity.srv.registryUnavailable"
        elif member is None:
            status, code, key = 401, "not_a_member", "identity.srv.notMember"
        else:
            status, code, key = 401, "cert_session_required", "identity.srv.certSessionRequired"
        self._json(status, {"error": i18n.t(self.board.lang(), key), "code": code})
        return False

    def _tls_gate(self) -> bool:
        """True when the request may go on to the handler of the page (a path of `TLS_ALLOWED_PATHS` or a file under `TLS_ASSET_PREFIX`, and for a
        path outside `TLS_OPEN_PATHS` a live session); otherwise it is answered here."""
        if self._host_refused():
            return False
        route = urlparse(self.path).path
        shell = route.startswith(TLS_ASSET_PREFIX)
        if route not in TLS_ALLOWED_PATHS and not shell:
            self._json(404, {"error": i18n.t(self.board.lang(), "identity.tls.pathOff"), "code": "tls_path_off"})
            return False
        if route == "/healthz" and self.command in ("GET", "HEAD"):
            self._json(200, {"ok": True, "scheme": "https"})   # no version (a counter of the changes of the project) and no id of the server: this answer is open to everybody
            return False
        if not shell and route not in TLS_OPEN_PATHS:
            return self._session_gate()
        return True

    def _cert_member_state(self):
        """One request = one read of the registry: the answer is kept on the handler until the next request (`_new_request`), so the gate, the session
        lookup and the route read it once together. It is still read at EVERY request (a keep-alive connection starts the next one with no memo)."""
        memo = self.__dict__.get("_member_memo")
        if memo is None:
            memo = self._member_memo = super()._cert_member_state()
        return memo

    def _consent_recheck(self, gate: dict):
        """A consent is written only for a member who is still in the approved registry NOW: the memo of the request is dropped, so the check made
        after the body is read and the lock is held reads the registry again."""
        self.__dict__.pop("_member_memo", None)
        return super()._consent_recheck(gate)

    def _new_request(self) -> None:
        self.__dict__.pop("_member_memo", None)

    # The answers of the server's own errors (a method that is not served, a bad request line): JSON as everywhere here, no HTML page and no version.
    server_version = "dashboard"
    sys_version = ""

    def version_string(self) -> str:
        return "dashboard"   # no Python version, no version of the program in the `Server` header

    def send_error(self, code, message=None, explain=None):
        if code == 501:   # any other method (PUT, TRACE, OPTIONS, ...): the same plain 404 as for a write route
            code = 404
        if code == 404 or code == 405:
            self._json(code, {"error": i18n.t(self.board.lang(), "srv.http.noPage")})
            return
        self.close_connection = True
        self._json(code, {"error": self.responses.get(code, ("error",))[0]})

    def do_GET(self):  # noqa: N802
        self._new_request()
        if self._tls_gate():
            super().do_GET()

    def do_HEAD(self):  # noqa: N802
        self._new_request()
        self.do_GET()

    def do_POST(self):  # noqa: N802
        self._new_request()
        if self._tls_gate():
            super().do_POST()

    def _no_route(self) -> None:
        self._json(404, {"error": i18n.t(self.board.lang(), "srv.http.noPage")})

    do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_TRACE = do_CONNECT = _no_route  # noqa: N815


class TlsServer(dashboard_http.Server):
    """The listening socket of the TLS listener: wrapped by `enable_tls` after the bind; the handshake happens in the handler, never in `accept`."""

    tls_listener = True
    origin_kind = "page"
    handshake_seconds = HANDSHAKE_SECONDS
    handshake_observer = None   # a seam of the tests and of the next step: `observer(fingerprint_or_None, outcome)` after every handshake
    tls_names = frozenset()
    layer_set = None   # the layers resolved for the SERVED project (the organisation layer of the registry); None = resolved from the project root
    handshake_slots = None   # a `threading.BoundedSemaphore(MAX_HANDSHAKES)` (set in `open_tls_server`)

    def enable_tls(self, context):
        self.tls_context = context
        self.socket = context.wrap_socket(self.socket, server_side=True, do_handshake_on_connect=False)


def credentials_problem(settings) -> str | None:
    """Why the listener may not start with these paths (the reason of the BLOCKED answer), else None: the certificate and key (`team`) and the CA file."""
    ok, reason = team.server_credentials_ok(settings["cert"], settings["key"])
    if not ok:
        return f"TLS listener (dashboard.identity.tls): {reason}"
    try:
        data = team._read_regular(settings["ca"], team.MAX_PEM_BYTES, "the CA certificate of the team")
        if len(re.findall(rb"-----BEGIN CERTIFICATE-----", data)) != 1:   # a bundle would make the first block the only one that counts
            return "TLS listener (dashboard.identity.tls): ca: one certificate expected"
        team.certificate_fingerprint(data)
    except team.TeamError as error:
        return f"TLS listener (dashboard.identity.tls): {error.message}"
    return None


def open_tls_server(board_or_registry, settings, proto_app, verbose: bool = False) -> TlsServer:
    """The bound TLS listener (not serving yet). Raises OSError (the port), ValueError (names unreadable) or `ssl.SSLError` (a file `ssl` refuses)."""
    names = certificate_names(settings["cert"])
    if not names:
        raise ValueError("TLS listener (dashboard.identity.tls): the server certificate has no subjectAltName: no Host name can be allowed")
    try:
        context = make_context(settings["cert"], settings["key"], settings["ca"])
    except ImportError:
        raise ValueError("TLS listener (dashboard.identity.tls): this Python has no ssl module; use a Python built with OpenSSL") from None
    except OSError as error:   # ssl.SSLError: a file ssl refuses (the text names the reason, never a key)
        raise ValueError("TLS listener (dashboard.identity.tls): the certificate, key or CA file was refused by ssl (%s)" % (getattr(error, "reason", None) or type(error).__name__)) from None
    server = dashboard_http.make_server(board_or_registry, settings["bind"], settings["port"], verbose, role=ports.ROLE_PAGE, proto_app=proto_app,
                                        exclusive=True, handler_base=TlsHandler, server_class=TlsServer)
    server.tls_names = names
    server.handshake_slots = threading.BoundedSemaphore(MAX_HANDSHAKES)
    try:
        server.enable_tls(context)
    except Exception:
        server.server_close()
        raise
    return server


def ca_problem(settings, layer_set) -> str | None:
    """Why the listener may not start although its CA file reads: the committed registry names a `ca_fingerprint` and the CA file of the machine
    has another one (the registry then vouches for members of a different CA). No registry, or none that is approved, or one that names no CA:
    None (the sign-in then refuses by itself, at every request)."""
    if layer_set is None:
        raise ValueError("TLS listener (dashboard.identity.tls): the layers of the served project are required")   # never the working directory
    from . import registry
    layer, problem = registry._org_layer(None, layer_set=layer_set)
    if problem:
        return None
    found = registry.read_registry(layer.root, layer.path, timeout=registry.REQUEST_GIT_TIMEOUT)
    declared = found.get("caFingerprint") if found.get("state") == "approved" else None
    if not declared:
        return None
    try:   # a file that cannot be read here is a reason to refuse the start, not an exception out of `serve` with the sockets open
        actual = team.certificate_fingerprint(team._read_regular(settings["ca"], team.MAX_PEM_BYTES, "the CA certificate of the team"))
    except team.TeamError as error:
        return f"TLS listener (dashboard.identity.tls): {error.message}"
    if actual != declared:
        return "TLS listener (dashboard.identity.tls.ca): the CA file is not the CA named by ca_fingerprint in the team registry (%s)" % registry.REGISTRY_PATH
    return None


def start_plan(board, settings, proto_app, verbose: bool, taken_ports, layer_set) -> TlsServer:
    """The listener for `dashboard serve`: the checks that make the start BLOCKED (ValueError, OSError), then `open_tls_server`. `taken_ports`: the
    ports of the other sockets of this process."""
    problem = dashboard_http.port_problem(settings["port"])
    if problem:
        raise ValueError(f"TLS listener (dashboard.identity.tls.port): {problem}")
    if settings["port"] in taken_ports:
        raise ValueError("TLS listener (dashboard.identity.tls.port): the port is also used by a page socket; give it a port of its own")
    problem = credentials_problem(settings)
    if problem:
        raise ValueError(problem)
    problem = ca_problem(settings, layer_set)
    if problem:
        raise ValueError(problem)
    if ports.port_taken(settings["bind"], settings["port"]):
        import errno
        raise OSError(errno.EADDRINUSE, "Address already in use")
    server = open_tls_server(board, settings, proto_app, verbose)
    server.layer_set = layer_set
    return server


def origins_of(server: TlsServer) -> list[str]:
    """The `https` origins of the listener (one per name of its certificate): the pages that the prototype origin must never equal."""
    return [f"https://{'[%s]' % name if ':' in name else name}:{server.server_address[1]}" for name in sorted(server.tls_names) if not name.startswith("*")]
