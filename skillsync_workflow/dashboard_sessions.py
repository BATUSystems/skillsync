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
import os
import secrets
import threading

from . import prototype_server as proto_engine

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
