"""Lasting sessions of the status page (CORE-2700-DASH, F6).

A session of the status page does not expire with time or idleness (an `approver` one neither), survives a restart of the server and works on
every server and port of the status page of the same project: the store is a directory of files beside the users file
(`prototype_server.SessionFiles`, `<directory of users.json>/sessions/`), and the identifier in the cookie name and in the token prefix is
stable per project (`project_server_id`), not random per process. The file is the source of truth: every lookup reads it, so a logout, a
password change or the removal of an account made by another server or by the CLI ends the session at the next request.

What still ends a session: a logout (its file is removed; when that fails the logout fails), a change of the password (the account's
files are removed, and a session whose password hash no longer matches is refused anyway), the removal of the account, and
`prototype user logout`. A withdrawn role takes effect at once: the roles are read from the users file at every request.

Unchanged: the in-memory store of the engine (`prototype serve`) and of `dashboard serve --single-origin` (sessions and limits as before),
the narrowed roles of the sessions of a login link and of a handover, the origin of a session (`kind`: a session of the origin of the
prototypes never opens the page, nor the other way round), CSRF, the attributes of the cookie and the checks of the channel.

A file never holds the token: its name is the SHA-256 of the token; it holds the SHA-256 of the password hash, the account, the origin,
`via`, the CSRF token, the time of creation and the digest of the parent session (a handed-over one). At most `PER_LOGIN` sessions per
account: over the limit the oldest handed-over sessions go first, then the oldest sessions of the page (never the session just made, nor
the page session a new handed-over one depends on).
"""
from __future__ import annotations

import hashlib
import hmac
import math
import os
import re
import secrets
import threading

from .. import prototype_server as proto_engine

PER_LOGIN = 50                       # lasting sessions of one account; a new one beyond it removes the oldest
COOKIE_MAX_AGE = 400 * 24 * 3600     # the longest life browsers give a cookie; renewed at every `GET /_api/v1/session`
MAX_TOKEN = 256


def project_server_id(directory) -> str:
    """The stable identifier of the sessions of a project: 8 hex of the SHA-256 of the real path of its session directory (the same on every
    server and port of the project; two projects on one host name get two cookie names)."""
    return hashlib.sha256(os.path.realpath(os.fspath(directory)).encode("utf-8")).hexdigest()[:8]


class _ParentRef:
    """The page session a handed-over session depends on, known by the digest of its token (its token is never stored)."""

    __slots__ = ("digest",)
    limited = False

    def __init__(self, digest: str) -> None:
        self.digest = digest


class LastingSession(proto_engine.Session):
    __slots__ = ("digest",)

    def __init__(self, token, login, password_ref, csrf, now, via=None, limited=False, kind=None, parent=None):
        super().__init__(token, login, password_ref, csrf, now, via, limited, kind, parent)
        self.digest = proto_engine.session_digest(token)

    @property
    def parent_digest(self):
        return self.parent.digest if self.parent is not None else None


class PersistentSessionStore(proto_engine.SessionStore):
    """`SessionStore` with lasting sessions in `files` (a `prototype_server.SessionFiles`). The objects in memory are a cache: the same
    object answers the same token while its file is unchanged (the gates compare sessions by identity)."""

    renews_cookie = True   # `GET /_api/v1/session` sends the cookie again (`SessionRoutesMixin._session_api`)

    def __init__(self, files, server_id: str, clock=None, log=None, per_login: int = PER_LOGIN) -> None:
        super().__init__(clock=clock, server_id=server_id)
        self.files = files
        self.per_login = int(per_login)
        self._log = log
        self._write_lock = threading.Lock()   # a creation and the pruning of the account's oldest sessions, in this process

    def _say(self, text: str) -> None:
        if self._log is not None:
            self._log(text)

    # -- no expiry --

    def _expired(self, session, now):
        return False

    def max_age(self, session):
        return COOKIE_MAX_AGE

    def _prune(self, now):
        return None

    # -- creation --

    def create(self, login, password_ref, via=None, limited=False, kind=None, parent=None):
        if kind not in ("page", "proto"):
            raise ValueError("a lasting session needs its origin (page or proto)")
        parent_digest = None
        if parent is not None:
            parent_digest = getattr(parent, "digest", None)
            if parent_digest is None:
                raise ValueError("the parent of a lasting session must be a lasting session")
            parent = _ParentRef(parent_digest)
        now = self.clock()
        session = LastingSession(self._new_token(), login, password_ref, secrets.token_urlsafe(32), now, via, limited, kind, parent)
        record = {"v": proto_engine.SESSION_FILE_VERSION, "login": login, "ref": proto_engine.session_digest(password_ref), "kind": kind,
                  "via": via, "csrf": session.csrf, "created": float(now), "parent": parent_digest}
        with self._write_lock:
            try:
                self.files.write(session.digest, record)
            except proto_engine.SessionFilesError as error:
                self._say(f"WARNING: a session was not stored ({error}): sign-in refused")
                raise proto_engine.PrototypeServerError(503, "session_unavailable", "the session could not be stored; try again") from None
            self._limit_login(login, keep=session.digest, parent=parent_digest)
        with self._lock:
            self._items[session.token] = session
        return session

    @staticmethod
    def _removal_order(items):
        """`items` of `(created, digest, record)` in the order they go over the limit: first the handed-over sessions (the origin of the
        prototypes; a new handover makes them again), the oldest first, then the sessions of the page, the oldest first."""
        return sorted(items, key=lambda item: (item[2]["parent"] is None, item[0], item[1]))

    def _limit_login(self, login: str, keep: str, parent: str | None = None) -> None:
        """Keep at most `per_login` sessions of `login` (`keep`, the one just made, among them and never removed): the oldest handed-over
        sessions go first, then the oldest sessions of the page. The page session `parent` that a new handed-over one depends on counts but
        never goes (removing it would end the new session at once)."""
        mine = [(record["created"], digest, record) for digest, record in self.files.records()
                if record is not None and record["login"] == login and digest != keep]
        excess = len(mine) - (self.per_login - 1)
        candidates = [item for item in self._removal_order(mine) if item[1] != parent]
        for _created, digest, _record in candidates[:max(0, excess)]:
            try:
                self.files.remove(digest)
            except proto_engine.SessionFilesError as error:
                self._say(f"WARNING: an old session over the limit of the account stays ({error})")
            self._forget(lambda item, gone=digest: item.digest == gone)

    def rotate(self, session):
        raise NotImplementedError("a lasting session gets a new token only through a new sign-in")

    # -- lookups --

    @staticmethod
    def _matches(session, record) -> bool:
        return (session.login == record["login"] and session.kind == record["kind"] and session.via == record["via"]
                and session.parent_digest == record["parent"] and hmac.compare_digest(session.csrf, record["csrf"]))

    def _parent_ok(self, record) -> bool:
        """The page session a handed-over one depends on still exists, belongs to the same account and was made with the same password."""
        parent = self.files.read(record["parent"])
        return (parent is not None and parent["kind"] == "page" and parent["via"] != "handoff" and parent["login"] == record["login"]
                and hmac.compare_digest(parent["ref"], record["ref"]))

    def _forget(self, predicate) -> None:
        with self._lock:
            for token in [token for token, item in self._items.items() if predicate(item)]:
                del self._items[token]

    def lookup(self, token, users_file, kind=None):
        """`(session, user)` for a token whose file exists, is valid, is of the origin `kind` and was made with the account's current
        password hash (or, for the session of this process that is changing its own password, the new one); else `(None, None)`. A lookup
        never removes a file (a missing or unreadable users file must not wipe sessions): the sweep at the start does."""
        if not isinstance(token, str) or not token or len(token) > MAX_TOKEN or kind not in ("page", "proto"):
            return None, None
        if not token.startswith(self.server_id + "."):
            return None, None
        try:
            digest = proto_engine.session_digest(token)
        except UnicodeError:
            return None, None
        record = self.files.read(digest)
        with self._lock:
            cached = self._items.get(token)
        if record is None:
            self._forget(lambda item: item.token == token)
            return None, None
        if record["kind"] != kind:
            return None, None   # a session of the other origin: not this one's, and it stays
        if cached is not None and not self._matches(cached, record):
            self._forget(lambda item: item is cached)
            cached = None
        if record["parent"] is not None and not self._parent_ok(record):
            self._forget(lambda item: item.token == token)
            return None, None
        try:
            user = users_file.get(record["login"])
        except proto_engine.UserError:
            return None, None
        if user is None:
            self._forget(lambda item: item.token == token)
            return None, None
        current = user["password"]
        valid = hmac.compare_digest(proto_engine.session_digest(current), record["ref"])
        if not valid and cached is not None:
            with self._lock:
                refs = [cached.password_ref] + ([cached.pending_ref] if cached.pending_ref else [])
            valid = any(hmac.compare_digest(current, ref) for ref in refs)
        if not valid:
            self._forget(lambda item: item.token == token)
            return None, None
        if cached is None:
            parent = _ParentRef(record["parent"]) if record["parent"] is not None else None
            fresh = LastingSession(token, record["login"], current, record["csrf"], record["created"], record["via"], False, record["kind"],
                                   parent)
            with self._lock:
                cached = self._items.setdefault(token, fresh)   # two parallel first lookups end with ONE object
        limited = proto_engine.APPROVER in proto_engine.roles_of(user) and cached.parent is None
        with self._lock:
            cached.limited = limited
            cached.last_seen = self.clock()
        return cached, user

    def alive(self, session):
        with self._lock:
            if self._items.get(session.token) is not session:
                return False
        record = self.files.read(getattr(session, "digest", ""))
        return record is not None and self._matches(session, record) and (record["parent"] is None or self._parent_ok(record))

    # -- the end of sessions --

    def drop(self, token):
        """Remove the file of `token`; raises `SessionFilesError` when it stays (the logout then fails)."""
        if not isinstance(token, str) or not token:
            return
        self.files.remove(proto_engine.session_digest(token))
        self._forget(lambda item: item.token == token)

    def drop_children(self, parent):
        digest = getattr(parent, "digest", None)
        if digest is None:
            return
        for child, record in self.files.records():
            if record is not None and record["parent"] == digest:
                try:
                    self.files.remove(child)
                except proto_engine.SessionFilesError as error:
                    self._say(f"WARNING: a handed-over session file stays ({error}); it ends with its page session anyway")
        self._forget(lambda item: item.parent_digest == digest)

    def drop_login(self, login, keep=None):
        keep_digest = proto_engine.session_digest(keep) if isinstance(keep, str) and keep else None
        try:
            _removed, failed = self.files.remove_login(login, keep=keep_digest)
        except proto_engine.SessionFilesError as error:
            failed = [str(error)]
        if failed:
            self._say(f"WARNING: {len(failed)} session file(s) could not be removed or read; they no longer match the password of the account")
        self._forget(lambda item: item.login == login and item.token != keep)

    def count(self):
        return len(self.files.digests())

    # -- the start of a server --

    def sweep(self, users_file) -> None:
        """At the start: remove leftover temporary files, damaged or unsafe files, sessions of accounts that no longer exist or whose password
        changed, handed-over sessions whose page session is gone, and what is over the limit per account. Nothing is removed while the users
        file is missing or cannot be read (its absence must not wipe the sessions)."""
        problem = self.files.problem()
        if problem == "missing":
            return
        if problem is not None:
            self._say(f"WARNING: the session directory {self.files.directory} {problem}: sign-ins are refused until it is private")
            return
        self.files.sweep_temporary(self.clock())
        try:
            users = {item["login"]: item for item in users_file.users(strict=True)}
        except proto_engine.UserError:
            return
        records = self.files.records()
        valid = {}
        for digest, record in records:
            user = users.get(record["login"]) if record is not None else None
            if user is not None and hmac.compare_digest(proto_engine.session_digest(user["password"]), record["ref"]):
                valid[digest] = record
        for digest, record in list(valid.items()):
            parent = valid.get(record["parent"]) if record["parent"] is not None else None
            if record["parent"] is not None and (parent is None or parent["kind"] != "page" or parent["login"] != record["login"]):
                del valid[digest]
        per_login = {}
        for digest, record in valid.items():
            per_login.setdefault(record["login"], []).append((record["created"], digest, record))
        keep = set()
        for items in per_login.values():
            ordered = self._removal_order(items)
            keep.update(digest for _created, digest, _record in ordered[max(0, len(ordered) - self.per_login):])
        for digest, _record in records:
            if digest in keep:
                continue
            try:
                self.files.remove(digest)
            except proto_engine.SessionFilesError as error:
                self._say(f"WARNING: a stale session file stays ({error})")


# -- the identity sessions of the owner of this computer (CORE-NOPASS, step A2a) --
#
# A browser paired with `skillsync identity pair` holds the owner credential (`identity.CREDENTIAL_COOKIE`, `Path=/_identity/`); with it
# `POST /_identity/session` makes an identity session of THIS server. The session is not a session of the project: it has no account in
# `users.json`, no password hash and no file in the session directory of the project. Its account is synthetic (`IDENTITY_LOGIN`, a name
# outside the logins of the projects: no e-mail address has a colon before the `@`) with the roles `developer` and `approver`.
#
# Files: `<identity directory>/sessions/<sha256 of the token>.json` (0600, the directory 0700 like the session directory of a project):
# `{v, source, pairing, server, created}`, never the token, the CSRF token or the credential. The objects in memory are the source of truth
# (the consent gate compares sessions by identity, and only this process knows the CSRF token); the file says that the session still
# exists, so a removal by another process ends it at once. The cookie name and the token prefix carry the `serverId` of the process, so two
# status pages on one machine (one host name, two ports: a browser sends both cookies to both) never take or overwrite each other's session,
# and a restart makes new sessions from the credential.
#
# A session ends: `IDENTITY_IDLE` seconds after it was made or renewed (only `POST /_identity/session` renews it; a read or a write does
# not), `IDENTITY_MAX` seconds after it was made, when the pairing it came from is gone (`skillsync identity unpair`, from any process),
# when its file is gone, at a logout and when a password sign-in replaces it. The conditions of each request (context `local`, the socket of
# the page, no `--single-origin`, `Sec-Fetch-Site`) are checked by the status page (`dashboard_http.Handler._identity_lookup`).
#
# A handover to the origin of the prototypes (step A2b) makes a CHILD session (`kind='proto'`, `via='handoff'`, its own cookie
# `identity_child_cookie_name`, the record with the digest of its `parent`): like a handed-over session of a password it has neither
# `approver` nor `developer` (`PrototypeApp.effective_roles`), and it lives only while its parent lives (the parent's lookup: its file, its
# pairing, its idle and absolute limits; a logout of the parent ends it) and at most `IDENTITY_MAX` after it was made.

IDENTITY_SESSIONS_DIR = "sessions"
IDENTITY_FILE_VERSION = 1
IDENTITY_IDLE = 15 * 60              # seconds without a renewal
IDENTITY_MAX = 12 * 3600             # seconds after the creation, renewals or not
IDENTITY_PER_SERVER = 32             # page identity sessions of one server process; a new one beyond it ends the oldest (each has at most one child)
IDENTITY_LOGIN = "id:owner"          # the synthetic account (its `login` and its pseudonym `account`)
IDENTITY_ROLES = ("developer", "approver")
CERT_PAIRING = "0" * 12               # a `cert` session has no pairing (the member is proven by the certificate and the registry): this fixed value fills the field
IDENTITY_PER_CERT = 4                # live sessions of ONE certificate; a new one beyond it ends the oldest of the SAME certificate only
IDENTITY_CERT_MAX = 256              # live `cert` sessions of one server process (the ceiling over all certificates); a new one beyond it ends the oldest
IDENTITY_SOURCES = ("owner", "cert")  # how the identity was proven: the pairing of this computer, or a client certificate of the team (TLS)
_IDENTITY_KEYS = frozenset(("v", "source", "pairing", "server", "created"))
_IDENTITY_CHILD_KEYS = _IDENTITY_KEYS | {"parent"}   # a session handed over to the origin of the prototypes (owner sessions only)
_IDENTITY_CERT_KEYS = _IDENTITY_KEYS | {"fingerprint"}   # a session of a certificate: the SHA-256 of its DER (64 hex), checked again at every request
_IDENTITY_FINGERPRINT_RE = re.compile(r"[0-9a-f]{64}")
_IDENTITY_DIGEST_RE = re.compile(r"[0-9a-f]{64}")
_IDENTITY_PAIRING_RE = re.compile(r"[0-9a-f]{12}")
_IDENTITY_SERVER_RE = re.compile(r"[0-9a-f]{16}")


def identity_cookie_name(server_id: str, secure: bool = False) -> str:
    """The cookie of the identity sessions of the server `server_id`. `secure` (the context `cert`, the TLS listener): `__Host-` in front, so
    the browser takes it only with `Secure`, `Path=/` and no `Domain`; the owner sessions (the context `local`) have no prefix."""
    return ("__Host-" if secure else "") + "skillsync_id_" + server_id


def identity_child_cookie_name(server_id: str) -> str:
    """The cookie of the identity sessions handed over to the origin of the prototypes of the server `server_id`."""
    return "skillsync_idh_" + server_id


def identity_record_ok(data) -> bool:
    """True for an identity session record of the exact shape (a session of the page, or a handed-over one with the digest of its parent)."""
    if not isinstance(data, dict) or set(data) not in (_IDENTITY_KEYS, _IDENTITY_CHILD_KEYS, _IDENTITY_CERT_KEYS) or isinstance(data["v"], bool):
        return False
    if data["v"] != IDENTITY_FILE_VERSION:
        return False
    if ("fingerprint" in data) != (data["source"] == "cert"):   # a certificate session has its fingerprint, no other source has one
        return False
    if "fingerprint" in data and not (isinstance(data["fingerprint"], str) and _IDENTITY_FINGERPRINT_RE.fullmatch(data["fingerprint"])):
        return False
    if "parent" in data and data["source"] != "owner":   # no handover from a certificate session (the TLS listener has no prototypes)
        return False
    if "parent" in data and not (isinstance(data["parent"], str) and _IDENTITY_DIGEST_RE.fullmatch(data["parent"])):
        return False
    if data["source"] not in IDENTITY_SOURCES:
        return False
    if not isinstance(data["pairing"], str) or not _IDENTITY_PAIRING_RE.fullmatch(data["pairing"]):
        return False
    if not isinstance(data["server"], str) or not _IDENTITY_SERVER_RE.fullmatch(data["server"]):
        return False
    created = data["created"]
    return not isinstance(created, bool) and isinstance(created, (int, float)) and math.isfinite(created) and created >= 0


class IdentitySessionFiles(proto_engine.SessionFiles):
    """The files of the identity sessions: the private directory and the atomic writes of `SessionFiles`, records of `identity_record_ok`."""

    record_ok = staticmethod(identity_record_ok)


class IdentitySession(proto_engine.Session):
    """A session of the owner: of the page origin (`kind='page'`, `via` = its source `owner`, so `PrototypeApp.effective_roles` keeps
    `approver`), or handed over to the origin of the prototypes (`kind='proto'`, `via='handoff'`, `parent` = the page session: no `approver`,
    no `developer`). `password_ref` is empty: it never matches a password hash."""

    __slots__ = ("digest", "pairing", "source", "renewed", "fingerprint")

    def __init__(self, token, csrf, now, pairing, source="owner", parent=None, fingerprint=None):
        child = parent is not None
        super().__init__(token, IDENTITY_LOGIN, "", csrf, now, via="handoff" if child else source, limited=False,
                         kind="proto" if child else "page", parent=parent)
        self.digest = proto_engine.session_digest(token)
        self.pairing = pairing
        self.source = source
        self.renewed = now
        self.fingerprint = fingerprint

    @property
    def parent_digest(self):
        return self.parent.digest if self.parent is not None else None


def is_identity_session(session) -> bool:
    return isinstance(session, IdentitySession)


def cert_slug(member: dict) -> str:
    """The account part of the login of a `cert` session: the `account` of the member or its name, lower case, `[a-z0-9._-]`, at most 32 characters
    (`member` when nothing is left). The registry refuses `owner` and a repeated slug, so two members never share a login."""
    return re.sub(r"[^a-z0-9._-]+", "-", (member.get("account") or member["name"]).lower()).strip("-")[:32] or "member"


def cert_user(member: dict) -> dict:
    """The synthetic account of a `cert` session: the member of the team registry (`registry.find_member`), the roles of the registry (none = no
    role of its own: it reads like a commenter and cannot consent). The login lives in the `id:` space, so it never equals a login of `users.json`;
    `id:owner` is the owner of the computer and belongs to nobody else."""
    slug = cert_slug(member)
    if slug.casefold() == "owner":   # unreachable through the registry (it refuses the name); never the login of the owner
        slug = "owner-member"
    return {"login": "id:" + slug, "account": "id:" + slug, "name": member["name"], "roles": list(member.get("roles") or []), "role": None,
            "mustChange": False, "password": ""}


def identity_user() -> dict:
    """The synthetic account of an identity session (a fresh dict at every call: a caller may narrow it)."""
    return {"login": IDENTITY_LOGIN, "account": IDENTITY_LOGIN, "name": None, "roles": list(IDENTITY_ROLES), "role": "developer",
            "mustChange": False, "password": ""}


class IdentitySessionStore:
    """The identity sessions of ONE server process (`server_id`), kept in memory and in `<pairings.directory>/sessions/`. `pairings` is an
    `identity.IdentityStore` (passed in: this module does not import the identity module)."""

    def __init__(self, pairings, server_id: str, clock=None, log=None, idle: float = IDENTITY_IDLE, maximum: float = IDENTITY_MAX,
                 limit: int = IDENTITY_PER_SERVER) -> None:
        if not isinstance(server_id, str) or not _IDENTITY_SERVER_RE.fullmatch(server_id):
            raise ValueError("an identity session store needs the id of its server")
        self.pairings = pairings
        self.server_id = server_id
        self.cookie_name = identity_cookie_name(server_id)
        self.cert_cookie_name = identity_cookie_name(server_id, secure=True)
        self.child_cookie_name = identity_child_cookie_name(server_id)
        self.files = IdentitySessionFiles(os.path.join(pairings.directory, IDENTITY_SESSIONS_DIR))
        self.clock = clock or proto_engine.system_clock
        self.idle, self.maximum, self.limit = float(idle), float(maximum), int(limit)
        self._log = log
        self._items = {}
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()

    def _say(self, text: str) -> None:
        if self._log is not None:
            self._log(text)

    def _expired(self, session, now) -> bool:
        # a clock that went back more than a renewal ago counts as expired too (fail closed); a handed-over session has no idle limit of its
        # own: it lives while its parent lives
        if session.kind == "proto":
            return now - session.created > self.maximum or now < session.created
        return (now - session.renewed > self.idle or now - session.created > self.maximum or now < session.created
                or now < session.renewed)

    def _forget(self, session) -> None:
        with self._lock:
            if self._items.get(session.token) is session:
                del self._items[session.token]

    def _end(self, session) -> None:
        """Forget `session` and the sessions handed over from it and remove their files (best effort: a file left names no live session
        of any process)."""
        if session.kind == "page":
            self.drop_children(session)
        self._forget(session)
        try:
            self.files.remove(session.digest)
        except proto_engine.SessionFilesError as error:
            self._say(f"WARNING: an ended identity session file stays ({error})")

    def pairing_alive(self, pairing_id: str) -> bool:
        """The pairing still exists in the store (read from the file at every call: an `unpair` of another process counts at once)."""
        state = self.pairings.state()
        return state.status == "paired" and any(item.id == pairing_id for item in state.pairings)

    def max_age(self, session) -> int:
        """Seconds the cookie may live: what is left of the absolute limit."""
        return max(1, int(self.maximum - (self.clock() - session.created)))

    def create(self, pairing_id: str, source: str = "owner", parent=None, fingerprint=None):
        """A new identity session from the pairing `pairing_id` (with `parent`: handed over from that page session); raises
        `PrototypeServerError` 503 when it cannot be stored. A `cert` session needs the `fingerprint` of the certificate (64 hex) and has no parent."""
        if source not in IDENTITY_SOURCES or not isinstance(pairing_id, str) or not _IDENTITY_PAIRING_RE.fullmatch(pairing_id):
            raise ValueError("an identity session needs a pairing")
        if (source == "cert") != (fingerprint is not None) or (fingerprint is not None and not (
                isinstance(fingerprint, str) and _IDENTITY_FINGERPRINT_RE.fullmatch(fingerprint) and parent is None)):
            raise ValueError("a certificate session needs the fingerprint of the certificate, and no other session has one")
        now = self.clock()
        session = IdentitySession("%s.%s" % (self.server_id, secrets.token_urlsafe(32)), secrets.token_urlsafe(32), now, pairing_id, source,
                                  parent=parent, fingerprint=fingerprint)
        record = {"v": IDENTITY_FILE_VERSION, "source": source, "pairing": pairing_id, "server": self.server_id, "created": float(now)}
        if fingerprint is not None:
            record["fingerprint"] = fingerprint
        if parent is not None:
            record["parent"] = parent.digest
        with self._write_lock:
            try:
                self.files.write(session.digest, record)
            except proto_engine.SessionFilesError as error:
                self._say(f"WARNING: an identity session was not stored ({error})")
                raise proto_engine.PrototypeServerError(503, "session_unavailable", "the session could not be stored; try again") from None
            with self._lock:
                self._items[session.token] = session
                # the limit counts the page sessions only: a handover (`create_child`) never ends a page session. A page session has at
                # most ONE handed-over session (a new handover ends the earlier one), so the children are bounded by the limit too.
                if parent is not None:
                    excess = [item for item in self._items.values() if item.parent is parent and item is not session]
                else:
                    ordered = sorted((item for item in self._items.values() if item.kind == "page" and item.source == source),
                                     key=lambda item: (item.created, item.token))
                    if fingerprint is not None:   # a certificate session: its own oldest ones end beyond the limit of ONE certificate, then the oldest of all `cert` ones beyond the ceiling
                        own = [item for item in ordered if item.fingerprint == fingerprint]
                        excess = own[:max(0, len(own) - IDENTITY_PER_CERT)]
                        rest = [item for item in ordered if item not in excess]
                        excess += rest[:max(0, len(rest) - IDENTITY_CERT_MAX)]
                    else:   # the limit of the owner sessions counts the sessions of the SAME source only: members never push the owner out, nor the owner a member
                        excess = ordered[:max(0, len(ordered) - self.limit)]
            for old in excess:
                if old is not session:
                    self._end(old)
        return session

    def create_child(self, parent):
        """A session handed over to the origin of the prototypes from the live page session `parent` of this store, else None."""
        if not is_identity_session(parent) or parent.kind != "page" or self.lookup(parent.token) is not parent:
            return None
        return self.create(parent.pairing, parent.source, parent=parent)

    def lookup(self, token, kind="page"):
        """The live `IdentitySession` of `token` and of the origin `kind`, else None: a token of this server, an object of this process,
        not expired, its file present and matching, its pairing present, and for a handed-over session (`kind='proto'`) its parent alive
        (the same lookup). An ended session is forgotten and its file removed."""
        if not isinstance(token, str) or not token or len(token) > MAX_TOKEN or not token.startswith(self.server_id + "."):
            return None
        with self._lock:
            session = self._items.get(token)
        if session is None or session.kind != kind:
            return None
        if self._expired(session, self.clock()):
            self._end(session)
            return None
        record = self.files.read(session.digest)
        if (record is None or record["pairing"] != session.pairing or record["server"] != self.server_id
                or record["source"] != session.source or record.get("parent") != session.parent_digest
                or record.get("fingerprint") != session.fingerprint):
            self._forget(session)
            return None
        if session.parent is not None and self.lookup(session.parent.token) is not session.parent:
            self._end(session)   # its page session ended (a logout, an expiry, an `unpair`)
            return None
        if session.source != "cert" and not self.pairing_alive(session.pairing):   # a certificate has no pairing (its registry is checked by the page)
            self._end(session)
            return None
        return session

    def renew(self, session):
        """`POST /_identity/session` with a live session: its idle time starts again (never past the absolute limit). The session, or None
        when it is no longer live."""
        now = self.clock()
        with self._lock:
            if self._items.get(session.token) is not session or session.kind != "page" or self._expired(session, now):
                return None
            session.renewed = now
        return session

    def alive(self, session) -> bool:
        return is_identity_session(session) and self.lookup(session.token, session.kind) is session

    def drop(self, session) -> None:
        """End `session` (a logout, a password sign-in that replaces it) and the sessions handed over from it; raises `SessionFilesError`
        when its file stays (the handed-over ones end with it anyway: their lookup needs the parent)."""
        self.drop_children(session)
        self.files.remove(session.digest)
        self._forget(session)

    def drop_children(self, parent) -> None:
        """End every session handed over from `parent` (best effort for their files)."""
        with self._lock:
            children = [item for item in self._items.values() if item.parent is parent]
        for child in children:
            self._end(child)

    def count(self) -> int:
        with self._lock:
            return len(self._items)

    def sweep(self) -> None:
        """At the first use in a process: remove leftover temporary files, damaged records, sessions whose pairing is gone and sessions older
        than the absolute limit (of any server: no process can use them any more). Live sessions of other servers stay."""
        problem = self.files.problem()
        if problem is not None:
            if problem != "missing":
                self._say(f"WARNING: the identity session directory {self.files.directory} {problem}: no identity session until it is private")
            return
        now = self.clock()
        self.files.sweep_temporary(now)
        state = self.pairings.state()
        if not state.usable:
            return   # an unsafe or damaged pairings store: nothing is decided from it (no session is honoured either)
        alive = {item.id for item in state.pairings}
        for digest, record in self.files.records():
            if record is not None and (record["source"] == "cert" or record["pairing"] in alive) and 0 <= now - record["created"] <= self.maximum:
                continue
            if record is None and not os.path.lexists(self.files.path(digest)):
                continue
            try:
                self.files.remove(digest)
            except proto_engine.SessionFilesError as error:
                self._say(f"WARNING: a stale identity session file stays ({error})")
