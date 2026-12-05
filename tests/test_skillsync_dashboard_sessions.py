"""CORE-2700-DASH F6: the lasting sessions of the status page and the password of one character.

Contract (spec CORE-2700-DASH, "Sesje i hasła" and "Decyzje po pre-implement F6"):
- S1: a session of the status page (`build_proto_app`, `dashboard_sessions.PersistentSessionStore`) does not expire with time or idleness, an
  `approver` one neither; also a session of a login link and a handed-over one (Q2), whose roles stay narrowed;
- S2: it survives a restart and works on every server and port of the project (Q3: one store beside the users file, one identifier per project);
  the cookie lives 400 days and is renewed at every `GET /_api/v1/session`; a file holds no token (its name is the SHA-256 of the token) and is
  private (0700/0600, its own `.gitignore`); a damaged, foreign or wrongly shaped file is no session and no error;
- S3: a logout, a password change, the removal of the account and `prototype user logout` end it, also when another process does it; a logout whose
  file stays is no logout (503, never 204); a withdrawn `approver` role counts at once;
- the origin of a session (`kind`) is strict: a session of the origin of the prototypes never opens the page;
- Q4: with `--single-origin` the sessions are the in-memory ones of the engine; Q5: at most 50 per account, the oldest goes;
- S4: a password has at least 1 character (an empty one is refused), for every account.

The stand-alone server (`prototype serve`) keeps its in-memory sessions: its tests (`test_skillsync_prototype_server`, the expiry after 12 h and
7 days) stay unchanged as the control. `MutationControlTests` shows that the key assertions can fail (mutants by monkeypatch). Passwords are
built at run time (secret scan). Servers bind ports of `SKILLSYNC_TEST_DASHBOARD_PORTS` (two at most at once)."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import shutil
import sys
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from skillsync_workflow import dashboard_http as srv  # noqa: E402
from skillsync_workflow import dashboard_ports as ports  # noqa: E402
from skillsync_workflow import dashboard_sessions as lasting  # noqa: E402
from skillsync_workflow import prototype as proto_cli  # noqa: E402
from skillsync_workflow import prototype_server as ps  # noqa: E402
from serve_start import bind_free  # noqa: E402
from tests.test_skillsync_dashboard_server import ASSETS, DESCRIPTIONS, ProjectCase, free_port, session_request  # noqa: E402

APPROVER, COMMENTER, OTHER = "ap@example.com", "com@example.com", "inny@example.com"
PW = {APPROVER: "-".join(("Zatwierdzam", "Trwale", "2027")), COMMENTER: "-".join(("Komentuje", "Trwale", "55")),
      OTHER: "-".join(("Inne", "Konto", "66"))}
DAY = 24 * 3600


class Clock:
    def __init__(self) -> None:
        self.now = 1_800_000_000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class LastingCase(ProjectCase):
    """A project with its users file (`.skillsync/prototype/users.json`) and a store of lasting sessions beside it."""

    def setUp(self) -> None:
        super().setUp()
        self.users_path = self.root / ".skillsync" / "prototype" / "users.json"
        self.users_path.parent.mkdir(parents=True, exist_ok=True)
        self.users = ps.UsersFile(str(self.users_path), iterations=1000)
        ps.add_user(self.users, APPROVER, roles=["approver", "acceptor", "developer"], password=PW[APPROVER], via_prompt=True)
        ps.add_user(self.users, COMMENTER, role="commenter", password=PW[COMMENTER])
        ps.add_user(self.users, OTHER, role="commenter", password=PW[OTHER])
        self.directory = Path(ps.session_files_dir(self.users_path))
        self.clock = Clock()
        self.store = self.new_store()

    def new_store(self, **kw) -> lasting.PersistentSessionStore:
        """A store as another process (or a restarted server) has it: nothing in memory, the same files and identifier."""
        files = ps.SessionFiles(self.directory)
        return lasting.PersistentSessionStore(files, lasting.project_server_id(files.directory), clock=self.clock, **kw)

    def made(self, login: str, store=None, **kw):
        store = store or self.store
        return store.create(login, self.users.get(login)["password"], kind=kw.pop("kind", "page"), **kw)

    def found(self, token: str, store=None, kind: str = "page"):
        return (store or self.store).lookup(token, self.users, kind)

    def file_of(self, token: str) -> Path:
        return self.directory / (hashlib.sha256(token.encode("utf-8")).hexdigest() + ".json")


class LifetimeTests(LastingCase):
    def test_a_session_outlives_any_time_and_idleness_also_an_approver_one(self) -> None:
        sessions = {login: self.made(login) for login in (APPROVER, COMMENTER)}
        self.clock.advance(420 * DAY)   # beyond the 400 days of a cookie, without a single request or write
        for login, session in sessions.items():
            with self.subTest(login=login):
                found, user = self.found(session.token)
                self.assertIs(found, session)
                self.assertEqual(user["login"], login)
        self.assertEqual(self.store.max_age(sessions[APPROVER]), 400 * DAY)
        memory = ps.SessionStore(clock=self.clock)   # control: the same clock ends a session of the engine (`prototype serve`)
        old = memory.create(COMMENTER, self.users.get(COMMENTER)["password"], kind="page")
        self.clock.advance(13 * 3600)
        self.assertEqual(memory.lookup(old.token, self.users, "page"), (None, None))

    def test_a_restarted_server_or_another_process_finds_the_session(self) -> None:
        session = self.made(APPROVER)
        other = self.new_store()
        found, user = self.found(session.token, other)
        self.assertIsNotNone(found)
        self.assertIsNot(found, session, "control: another process, another object")
        self.assertEqual((found.login, found.kind, found.via, found.csrf), (APPROVER, "page", None, session.csrf))
        self.assertIs(self.found(session.token, other)[0], found, "the same object for the same token while its file is unchanged")
        self.assertEqual(found.limited, True, "the approver role is read from the users file")

    def test_one_identifier_per_project(self) -> None:
        self.assertEqual(lasting.project_server_id(self.directory), lasting.project_server_id(str(self.directory) + os.sep))
        elsewhere = self.tmp / "other-project" / ".skillsync" / "prototype" / "sessions"
        self.assertNotEqual(lasting.project_server_id(self.directory), lasting.project_server_id(elsewhere))
        token = self.made(COMMENTER).token
        self.assertTrue(token.startswith(lasting.project_server_id(self.directory) + "."))


class DiskTests(LastingCase):
    def test_no_token_and_no_password_hash_on_disk(self) -> None:
        session = self.made(APPROVER)
        self.assertTrue(self.file_of(session.token).is_file())
        stored = b"".join(path.read_bytes() for path in self.directory.iterdir() if path.is_file())
        names = " ".join(os.listdir(self.directory))
        secret = session.token.split(".", 1)[1]
        for value in (session.token, secret, self.users.get(APPROVER)["password"], PW[APPROVER]):
            self.assertNotIn(value.encode("utf-8"), stored)
            self.assertNotIn(value, names)
        record = json.loads(self.file_of(session.token).read_text(encoding="utf-8"))
        self.assertEqual(record["ref"], hashlib.sha256(self.users.get(APPROVER)["password"].encode("utf-8")).hexdigest())
        self.assertEqual(sorted(record), ["created", "csrf", "kind", "login", "parent", "ref", "v", "via"])

    def test_the_directory_and_the_files_are_private_and_ignored(self) -> None:
        session = self.made(COMMENTER)
        self.assertEqual((self.directory / ".gitignore").read_text(encoding="utf-8"), "*\n")
        if os.name == "nt":   # Windows has no modes: the ACL of the user only (`winacl`)
            self.assertEqual(ps.private_file_notes(str(self.file_of(session.token))), [])
        else:
            self.assertEqual(self.directory.stat().st_mode & 0o777, 0o700)
            self.assertEqual(self.file_of(session.token).stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.directory.parent, self.users_path.parent, "beside the users file of the project")

    def damaged(self) -> dict:
        """`{name: bytes}` of files a server never writes, each under the name of a token with the prefix of the project."""
        good = json.loads(self.file_of(self.made(COMMENTER).token).read_text(encoding="utf-8"))
        parent = self.made(COMMENTER).digest   # an existing page session of the same account and password: the shape alone must refuse
        variants = {"handoff on the page, real parent": dict(good, via="handoff", parent=parent),
                    "parent without handoff, real parent": dict(good, parent=parent),
                    "link with a real parent": dict(good, via="link", parent=parent), "not json": b"{", "a list": b"[]", "extra key": dict(good, token="x"), "no via": {k: v for k, v in good.items() if k != "via"},
                    "unknown kind": dict(good, kind="admin"), "handoff on the page": dict(good, via="handoff", parent="a" * 64),
                    "parent without handoff": dict(good, parent="b" * 64), "short csrf": dict(good, csrf="abc"), "bool version": dict(good, v=True),
                    "huge": dict(good, login="x" * 5000)}
        return {name: value if isinstance(value, bytes) else json.dumps(value).encode("utf-8") for name, value in variants.items()}

    def plant(self, data: bytes) -> str:
        token = f"{self.store.server_id}." + os.urandom(16).hex()
        path = self.file_of(token)
        path.write_bytes(data)
        if os.name != "nt":
            os.chmod(path, 0o600)
        return token

    def test_damaged_or_foreign_files_are_no_session_and_no_error_and_the_sweep_removes_them(self) -> None:
        planted = {name: self.plant(data) for name, data in self.damaged().items()}
        valid = self.made(OTHER)
        good = json.loads(self.file_of(valid.token).read_text(encoding="utf-8"))
        if os.name != "nt":
            wide = self.plant(json.dumps(good).encode("utf-8"))
            os.chmod(self.file_of(wide), 0o644)
            planted["mode 644"] = wide
            linked = f"{self.store.server_id}." + os.urandom(16).hex()
            os.symlink(self.file_of(valid.token), self.file_of(linked))
            planted["symlink"] = linked
        for name, token in planted.items():
            with self.subTest(name=name):
                self.assertEqual(self.found(token, self.new_store()), (None, None))
        self.assertIsNotNone(self.found(valid.token, self.new_store())[0], "control: a right file is a session")
        self.new_store().sweep(self.users)
        for name, token in planted.items():
            with self.subTest(swept=name):
                self.assertFalse(os.path.lexists(self.file_of(token)), name)
        self.assertTrue(self.file_of(valid.token).exists(), "the sweep keeps a valid session")

    def test_an_unsafe_directory_gives_no_session_and_refuses_a_sign_in(self) -> None:
        session = self.made(COMMENTER)
        if os.name != "nt":
            os.chmod(self.directory, 0o755)
            self.assertEqual(self.found(session.token, self.new_store()), (None, None))
            with self.assertRaises(ps.PrototypeServerError) as caught:
                self.made(COMMENTER, self.new_store())
            self.assertEqual(caught.exception.status, 503)
            os.chmod(self.directory, 0o700)
            moved = self.directory.with_name("sessions-real")
            self.directory.rename(moved)
            self.directory.symlink_to(moved, target_is_directory=True)
            self.assertEqual(self.found(session.token, self.new_store()), (None, None), "a symlinked directory is no store")
            self.directory.unlink()
            moved.rename(self.directory)
        else:   # Windows: a directory replaced by a file
            moved = self.directory.with_name("sessions-real")
            self.directory.rename(moved)
            self.directory.write_text("", encoding="utf-8")
            self.assertEqual(self.found(session.token, self.new_store()), (None, None), "a file instead of the directory is no store")
            self.directory.unlink()
            moved.rename(self.directory)
        self.assertIsNotNone(self.found(session.token, self.new_store())[0], "control: the private directory works again")

    def test_a_failed_write_refuses_the_sign_in(self) -> None:
        with mock.patch.object(ps, "_link_write_private", side_effect=OSError(28, "No space left on device")):
            with self.assertRaises(ps.PrototypeServerError) as caught:
                self.made(COMMENTER)
        self.assertEqual((caught.exception.status, caught.exception.code), (503, "session_unavailable"))
        self.assertEqual(self.store.count(), 0)
        self.assertEqual(self.store._items, {})
        self.assertIsNotNone(self.found(self.made(COMMENTER).token)[0], "control: the write works again")


class EndTests(LastingCase):
    def test_a_logout_in_one_process_ends_the_session_in_another(self) -> None:
        session, kept = self.made(COMMENTER), self.made(COMMENTER)
        other = self.new_store()
        self.assertIsNotNone(self.found(session.token, other)[0], "control")
        self.store.drop(session.token)
        self.assertFalse(self.file_of(session.token).exists())
        self.assertEqual(self.found(session.token, other), (None, None))
        self.assertIsNotNone(self.found(kept.token, other)[0], "a logout ends one session, not the account")

    def test_a_failed_removal_fails_the_drop_and_keeps_the_session(self) -> None:
        session = self.made(COMMENTER)
        with mock.patch.object(ps.os, "unlink", side_effect=PermissionError(13, "Permission denied")):
            with self.assertRaises(ps.SessionFilesError):
                self.store.drop(session.token)
        self.assertIsNotNone(self.found(session.token, self.new_store())[0], "the file stays, and so does the session")
        self.store.drop(session.token)
        self.assertEqual(self.found(session.token), (None, None))

    def test_a_password_change_elsewhere_ends_it_and_the_sweep_removes_the_file(self) -> None:
        session = self.made(COMMENTER)
        ps.set_password(self.users, COMMENTER, password="n")
        self.assertEqual(self.found(session.token, self.new_store()), (None, None))
        self.assertTrue(self.file_of(session.token).exists(), "a lookup removes no file")
        self.new_store().sweep(self.users)
        self.assertFalse(self.file_of(session.token).exists())

    def test_a_password_change_of_the_session_itself_keeps_it_through_the_change(self) -> None:
        session, other = self.made(COMMENTER), self.made(COMMENTER)
        encoded = ps.hash_password("n", 1000)
        self.store.begin_password_change(session, encoded)
        ps.change_own_password(self.users, COMMENTER, "n", encoded=encoded, approver_allowed=True)
        self.assertIs(self.found(session.token)[0], session, "the session that changes its password works during the change")
        self.assertTrue(self.file_of(session.token).exists(), "no file is removed while the password changes")
        self.assertEqual(self.found(other.token, self.new_store()), (None, None), "every other session of the account ends")
        self.store.finish_password_change(session, encoded, True)
        self.store.drop_login(COMMENTER)   # as `_api_password`: every session of the account, then a new one for this client
        self.assertEqual(self.store.count(), 0)
        fresh = self.store.create(COMMENTER, encoded, kind="page")
        self.assertIsNotNone(self.found(fresh.token, self.new_store())[0])

    def test_a_missing_users_file_refuses_without_wiping(self) -> None:
        session = self.made(COMMENTER)
        aside = self.users_path.with_name("users.aside")
        self.users_path.rename(aside)
        self.assertEqual(self.found(session.token, self.new_store()), (None, None))
        self.new_store().sweep(ps.UsersFile(str(self.users_path), iterations=1000))
        self.assertTrue(self.file_of(session.token).exists(), "no users file: nothing is removed")
        aside.rename(self.users_path)
        self.assertIsNotNone(self.found(session.token, self.new_store())[0], "the restored file opens the session again")

    def test_a_removed_account_ends_its_sessions(self) -> None:
        session, kept = self.made(COMMENTER), self.made(OTHER)
        ps.remove_user(self.users, COMMENTER)
        self.assertEqual(self.found(session.token, self.new_store()), (None, None))
        self.new_store().sweep(self.users)
        self.assertFalse(self.file_of(session.token).exists())
        self.assertIsNotNone(self.found(kept.token, self.new_store())[0])

    def test_a_withdrawn_approver_role_counts_at_once(self) -> None:
        session = self.made(APPROVER)
        self.assertIn("approver", ps.roles_of(self.found(session.token)[1]))
        ps.set_roles(self.users, APPROVER, ["acceptor"])
        found, user = self.found(session.token)
        self.assertIs(found, session)
        self.assertNotIn("approver", ps.roles_of(user))
        self.assertFalse(found.limited)

    def test_fifty_sessions_per_account_the_oldest_goes(self) -> None:
        theirs = self.made(OTHER)
        tokens = []
        for _ in range(lasting.PER_LOGIN + 1):
            self.clock.advance(1)
            tokens.append(self.made(COMMENTER).token)
        mine = [record for _digest, record in self.store.files.records() if record and record["login"] == COMMENTER]
        self.assertEqual(len(mine), lasting.PER_LOGIN)
        self.assertEqual(self.found(tokens[0], self.new_store()), (None, None), "the oldest one went")
        self.assertIsNotNone(self.found(tokens[1], self.new_store())[0])
        self.assertIsNotNone(self.found(tokens[-1], self.new_store())[0])
        self.assertIsNotNone(self.found(theirs.token, self.new_store())[0], "the sessions of another account stay")

    def test_over_the_limit_a_handed_over_session_goes_before_a_page_session(self) -> None:
        small = self.new_store(per_login=3)
        page = self.made(APPROVER, small)
        self.clock.advance(1)
        child = self.made(APPROVER, small, via="handoff", kind="proto", parent=page)
        self.clock.advance(1)
        second = self.made(APPROVER, small)
        self.clock.advance(1)
        third = self.made(APPROVER, small)   # the fourth of the account: one goes, and it is the handed-over one, not the oldest page session
        self.assertEqual(self.found(child.token, self.new_store(), kind="proto"), (None, None), "the handed-over session went first")
        for session in (page, second, third):
            self.assertIsNotNone(self.found(session.token, self.new_store())[0], "every page session stays")
        # the sweep at the start keeps the same order: 2 page sessions + 1 handed-over over a limit of 2
        other = self.made(OTHER)
        self.clock.advance(1)
        other_child = self.made(OTHER, via="handoff", kind="proto", parent=other)
        self.clock.advance(1)
        other_second = self.made(OTHER)
        self.new_store(per_login=2).sweep(self.users)
        self.assertFalse(self.file_of(other_child.token).exists(), "the sweep removes the handed-over session first")
        self.assertTrue(self.file_of(other.token).exists(), "the oldest page session stays")
        self.assertTrue(self.file_of(other_second.token).exists())
        mine = [record for _digest, record in self.store.files.records() if record and record["login"] == APPROVER]
        self.assertEqual(len(mine), 2, "the sweep keeps at most the limit of the account")

    def test_over_the_limit_a_new_handover_keeps_its_page_session(self) -> None:
        small = self.new_store(per_login=2)
        page = self.made(COMMENTER, small)
        self.clock.advance(1)
        younger = self.made(COMMENTER, small)
        self.clock.advance(1)
        child = self.made(COMMENTER, small, via="handoff", kind="proto", parent=page)   # the oldest page session is its parent
        self.assertIsNotNone(self.found(child.token, self.new_store(), kind="proto")[0], "the new handed-over session works")
        self.assertIsNotNone(self.found(page.token, self.new_store())[0], "its page session stays")
        self.assertEqual(self.found(younger.token, self.new_store()), (None, None), "another page session went instead")


class OriginTests(LastingCase):
    def test_a_session_keeps_its_origin(self) -> None:
        page = self.made(APPROVER)
        child = self.made(APPROVER, via="handoff", kind="proto", parent=page)
        other = self.new_store()
        self.assertEqual(self.found(page.token, other, kind="proto"), (None, None), "a page session never opens the prototypes")
        self.assertEqual(self.found(child.token, other, kind="page"), (None, None), "a handed-over session never opens the page")
        self.assertIsNotNone(self.found(page.token, other, kind="page")[0], "control")
        self.assertIsNotNone(self.found(child.token, other, kind="proto")[0], "control")
        self.assertEqual(self.found(page.token, other, kind=None), (None, None), "no origin named: no session")

    def test_a_changed_kind_in_the_file_gives_no_page_session(self) -> None:
        page = self.made(APPROVER)
        child = self.made(APPROVER, via="handoff", kind="proto", parent=page)
        record = json.loads(self.file_of(child.token).read_text(encoding="utf-8"))
        self.file_of(child.token).write_text(json.dumps(dict(record, kind="page")), encoding="utf-8")
        for kind in ("page", "proto"):
            with self.subTest(kind=kind):
                self.assertEqual(self.found(child.token, self.new_store(), kind=kind), (None, None), "a handed-over record of the page is no record")

    def test_a_handed_over_session_lasts_and_ends_with_its_page_session(self) -> None:
        page = self.made(APPROVER, via="link")
        child = self.made(APPROVER, via="handoff", kind="proto", parent=page)
        self.clock.advance(500 * DAY)
        other = self.new_store()
        found, _user = self.found(child.token, other, kind="proto")
        self.assertEqual((found.via, found.kind), ("handoff", "proto"))
        self.assertIsNotNone(found.parent, "a handed-over session never counts as an approver session")
        self.store.drop_children(page)
        self.store.drop(page.token)
        self.assertEqual(self.found(child.token, self.new_store(), kind="proto"), (None, None))
        self.assertFalse(self.file_of(child.token).exists())

    def test_a_handed_over_session_dies_with_a_page_session_removed_elsewhere(self) -> None:
        page = self.made(APPROVER)
        child = self.made(APPROVER, via="handoff", kind="proto", parent=page)
        os.unlink(self.file_of(page.token))   # another process logged the page out
        self.assertEqual(self.found(child.token, self.new_store(), kind="proto"), (None, None))


class CliTests(LastingCase):
    def args(self, action: str, login: str, **kw) -> argparse.Namespace:
        values = dict(user_command=action, login=login, users=None, role=None, name=None, account=None, password_prompt=False,
                      password_stdin=False, confirm_mixed_fleet=False, json=True)
        values.update(kw)
        return argparse.Namespace(**values)

    def test_logout_ends_every_session_of_the_account_and_only_of_it(self) -> None:
        mine = [self.made(COMMENTER) for _ in range(3)]
        theirs = self.made(OTHER)
        running = self.new_store()   # a running server that knows the sessions
        for session in mine:
            self.assertIsNotNone(self.found(session.token, running)[0])
        report = proto_cli.user_command(self.root, self.args("logout", COMMENTER.upper()))
        self.assertEqual((report["status"], report["sessions_ended"], report["user"]["login"]), ("PASS", 3, COMMENTER))
        for session in mine:
            self.assertEqual(self.found(session.token, running), (None, None), "the next request of the running server is refused")
        self.assertIsNotNone(self.found(theirs.token, running)[0], "the sessions of another account stay")
        self.assertTrue(ps.verify_password(PW[COMMENTER], self.users.get(COMMENTER)["password"]), "the password is unchanged")
        again = proto_cli.user_command(self.root, self.args("logout", COMMENTER))
        self.assertEqual(again["sessions_ended"], 0)

    def test_logout_of_an_unknown_account_or_without_a_users_file_is_an_error(self) -> None:
        with self.assertRaises(proto_cli.PrototypeError) as caught:
            proto_cli.user_command(self.root, self.args("logout", "nikt@example.com"))
        self.assertIn("user_not_found", str(caught.exception))
        self.users_path.rename(self.users_path.with_name("aside.json"))
        with self.assertRaises(proto_cli.PrototypeError) as caught:
            proto_cli.user_command(self.root, self.args("logout", COMMENTER))
        self.assertIn("users_file_missing", str(caught.exception))

    def test_logout_whose_files_stay_is_an_error(self) -> None:
        session = self.made(COMMENTER)
        with mock.patch.object(ps.os, "unlink", side_effect=PermissionError(13, "Permission denied")):
            with self.assertRaises(proto_cli.PrototypeError) as caught:
                proto_cli.user_command(self.root, self.args("logout", COMMENTER))
        self.assertIn("sessions_not_ended", str(caught.exception))
        self.assertIsNotNone(self.found(session.token, self.new_store())[0], "the session is still there: the error is the truth")

    def test_passwd_and_remove_from_the_cli_remove_the_files(self) -> None:
        session, theirs = self.made(COMMENTER), self.made(OTHER)
        with mock.patch.object(sys, "stdin", io.StringIO("n\n")):
            proto_cli.user_command(self.root, self.args("passwd", COMMENTER, password_stdin=True))
        self.assertFalse(self.file_of(session.token).exists(), "a users file restored from its .bak must not bring the session back")
        self.assertTrue(self.file_of(theirs.token).exists())
        proto_cli.user_command(self.root, self.args("remove", OTHER))
        self.assertFalse(self.file_of(theirs.token).exists())

    def test_logout_with_an_unreadable_file_is_no_pass(self) -> None:
        session = self.made(COMMENTER)
        planted = self.directory / ("c" * 64 + ".json")   # whose it is cannot be told: it may be one of the account
        planted.write_bytes(b"{")
        if os.name != "nt":
            os.chmod(planted, 0o600)
        with self.assertRaises(proto_cli.PrototypeError) as caught:
            proto_cli.user_command(self.root, self.args("logout", COMMENTER))
        self.assertIn("sessions_not_ended", str(caught.exception))
        self.assertFalse(self.file_of(session.token).exists(), "the readable files of the account are removed anyway")
        planted.unlink()
        self.assertEqual(proto_cli.user_command(self.root, self.args("logout", COMMENTER))["status"], "PASS", "control: nothing unreadable")

    def test_logout_beyond_the_scan_limit_is_no_pass(self) -> None:
        sessions = [self.made(COMMENTER) for _ in range(3)]
        with mock.patch.object(ps, "SESSION_FILES_SCAN_MAX", 2):   # .gitignore + 3 files: names the pass does not reach
            with self.assertRaises(proto_cli.PrototypeError) as caught:
                proto_cli.user_command(self.root, self.args("logout", COMMENTER))
        self.assertIn("sessions_not_ended", str(caught.exception))
        report = proto_cli.user_command(self.root, self.args("logout", COMMENTER))
        self.assertEqual(report["status"], "PASS", "control: a complete scan")
        for session in sessions:
            self.assertFalse(self.file_of(session.token).exists())

    def test_roles_with_a_new_password_end_the_sessions_and_without_one_keep_them(self) -> None:
        session, theirs = self.made(COMMENTER), self.made(OTHER)
        with mock.patch.object(proto_cli.getpass, "getpass", return_value="z"), mock.patch.object(sys, "stdin", _Tty()):
            report = proto_cli.user_command(self.root, self.args("roles", COMMENTER, role=["commenter,approver"], password_prompt=True,
                                                                 confirm_mixed_fleet=True))
        self.assertEqual(report["status"], "PASS")
        self.assertIn("approver", report["user"]["roles"])
        self.assertFalse(self.file_of(session.token).exists(), "a new approver password ends the sessions of the account")
        self.assertTrue(self.file_of(theirs.token).exists())
        proto_cli.user_command(self.root, self.args("roles", OTHER, role=["commenter,acceptor"]))
        self.assertTrue(self.file_of(theirs.token).exists(), "control: roles without a new password end nothing")


class _Tty(io.StringIO):
    """A standard input that is a terminal (the prompt of an approver's password)."""

    def isatty(self) -> bool:
        return True


class StandaloneCliTests(LastingCase):
    """`prototype_server.py user passwd|remove|roles` (the engine file run on its own) ends the lasting sessions beside its users file."""

    def run_cli(self, argv: list, stdin=None) -> dict:
        out, err = io.StringIO(), io.StringIO()
        args = ps.build_parser().parse_args(["user", *argv, "--users", str(self.users_path)])
        code = ps.run_user_command(args, stdin=stdin or io.StringIO(""), out=out, err=err, iterations=1000)
        self.assertEqual(code, 0, out.getvalue() + err.getvalue())
        self.assertNotIn("not all ended", err.getvalue())
        return json.loads(out.getvalue())

    def test_passwd_remove_and_roles_with_a_password_remove_the_files(self) -> None:
        session, theirs = self.made(COMMENTER), self.made(OTHER)
        self.run_cli(["passwd", COMMENTER, "--password-stdin"], io.StringIO("n\n"))
        self.assertFalse(self.file_of(session.token).exists(), "passwd")
        self.assertTrue(self.file_of(theirs.token).exists())
        session = self.made(COMMENTER)
        with mock.patch.object(ps, "_prompt_password", return_value="z"):
            report = self.run_cli(["roles", COMMENTER, "--role", "commenter,approver", "--password-prompt", "--confirm-mixed-fleet"], _Tty())
        self.assertIn("approver", report["user"]["roles"])
        self.assertFalse(self.file_of(session.token).exists(), "roles with a new password")
        self.run_cli(["roles", OTHER, "--role", "commenter,acceptor"])
        self.assertTrue(self.file_of(theirs.token).exists(), "control: roles without a password end nothing")
        self.run_cli(["remove", OTHER])
        self.assertFalse(self.file_of(theirs.token).exists(), "remove")


class PageServerTests(LastingCase):
    """The page of a real server (`build_proto_app` + `make_server`), two at most at once."""

    def setUp(self) -> None:
        super().setUp()
        self.board = srv.Board(self.root, prototype_port=1, assets=ASSETS, descriptions=DESCRIPTIONS, approvals=True)
        self.board.prototype_acceptance = lambda slug: None

    def serve(self, args=None, port: int | None = None):
        app = srv.build_proto_app(self.root, {}, self.board, args or SimpleNamespace())
        factory = lambda number: srv.make_server(self.board, "127.0.0.1", number, role=ports.ROLE_PAGE, proto_app=app)   # noqa: E731
        server, bound = (factory(port), port) if port is not None else bind_free(factory, free_port)
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

        def stop() -> None:
            server.shutdown()
            server.server_close()
        self.addCleanup(stop)
        return app, bound, stop

    @staticmethod
    def cookies(headers) -> list:
        return [value for key, value in headers if key.lower() == "set-cookie"]

    def login(self, port: int, login: str = COMMENTER) -> tuple[str, str, list]:
        status, data, headers = session_request(port, "POST", "/_api/v1/login", {"login": login, "password": PW[login]})
        self.assertEqual(status, 200, data)
        return self.cookies(headers)[0].split(";")[0], data["csrf"], [part.strip() for part in self.cookies(headers)[0].split(";")]

    def me(self, port: int, pair: str):
        status, data, headers = session_request(port, "GET", "/_api/v1/session", headers={"Cookie": pair})
        self.assertEqual(status, 200)
        return data, self.cookies(headers)

    def test_one_sign_in_on_two_servers_and_after_a_restart_and_the_logout_reaches_both(self) -> None:
        first, port1, stop1 = self.serve()
        second, port2, _stop2 = self.serve()
        self.assertIsInstance(first.sessions, lasting.PersistentSessionStore)
        self.assertEqual(first.cookie_name_for(False, "page"), second.cookie_name_for(False, "page"))
        pair, csrf, attributes = self.login(port1)
        self.assertEqual(attributes[1:], ["HttpOnly", "SameSite=Strict", "Path=/", f"Max-Age={400 * DAY}"])
        data, renewed = self.me(port2, pair)
        self.assertEqual(data["user"]["login"], COMMENTER, "one sign-in works on the other server of the project")
        self.assertEqual([item.split(";")[0] for item in renewed], [pair], "the cookie is renewed at a look")
        self.assertIn(f"Max-Age={400 * DAY}", renewed[0])
        self.assertEqual(self.me(port2, "")[1], [], "no session: no cookie")
        stop1()
        _third, port3, _stop3 = self.serve(port=port1)
        self.assertEqual(self.me(port3, pair)[0]["user"]["login"], COMMENTER, "a restart signs no one out")
        status, _data, headers = session_request(port2, "POST", "/_api/v1/logout", {}, headers={"Cookie": pair, "X-Skillsync-CSRF": csrf})
        self.assertEqual(status, 204)
        self.assertIn("Max-Age=0", self.cookies(headers)[0])
        self.assertIsNone(self.me(port3, pair)[0]["user"], "the logout on one server reaches the other")

    def test_a_failed_logout_is_no_logout(self) -> None:
        _app, port, _stop = self.serve()
        pair, csrf, _attributes = self.login(port)
        with mock.patch.object(ps.os, "unlink", side_effect=PermissionError(13, "Permission denied")):
            status, data, headers = session_request(port, "POST", "/_api/v1/logout", {}, headers={"Cookie": pair, "X-Skillsync-CSRF": csrf})
        self.assertEqual((status, data.get("error")), (503, "logout_failed"))
        self.assertFalse(any("Max-Age=0" in item for item in self.cookies(headers)))
        self.assertEqual(self.me(port, pair)[0]["user"]["login"], COMMENTER, "the session goes on, as the answer says")
        status, _data, _headers = session_request(port, "POST", "/_api/v1/logout", {}, headers={"Cookie": pair, "X-Skillsync-CSRF": csrf})
        self.assertEqual(status, 204, "control: the logout works again")

    def test_a_sign_in_whose_old_session_stays_is_refused(self) -> None:
        _app, port, _stop = self.serve()
        old, _csrf, _attributes = self.login(port)
        body = {"login": COMMENTER, "password": PW[COMMENTER]}
        with mock.patch.object(ps.os, "unlink", side_effect=PermissionError(13, "Permission denied")):
            status, data, headers = session_request(port, "POST", "/_api/v1/login", body, headers={"Cookie": old})
        self.assertEqual((status, data.get("error")), (503, "logout_failed"))
        self.assertEqual(self.cookies(headers), [], "no new session while the old one goes on")
        self.assertEqual(self.me(port, old)[0]["user"]["login"], COMMENTER, "the old session goes on, as the answer says")
        status, _data, headers = session_request(port, "POST", "/_api/v1/login", body, headers={"Cookie": old})
        self.assertEqual(status, 200, "control: the sign-in works again")
        self.assertIsNone(self.me(port, old)[0]["user"], "and the old session ended")

    def link_file(self, app, token: str) -> Path:
        return Path(ps.link_login_dir(app.link_dir)) / (ps.link_token_hash(token) + ".json")

    def test_a_login_link_whose_old_session_stays_is_refused_and_the_link_stays(self) -> None:
        app, port, _stop = self.serve()
        app.enable_login_link(SimpleNamespace(server_address=("127.0.0.1", port), port=port))
        self.addCleanup(app.close_link)
        self.assertIsNotNone(app.link_dir)
        old, _csrf, _attributes = self.login(port)
        token, _expires = ps.link_issue(app.link_dir, COMMENTER, "/", instance=app.instance)
        with mock.patch.object(ps.os, "unlink", side_effect=PermissionError(13, "Permission denied")):
            status, data, headers = session_request(port, "GET", "/_login/link?t=" + token, headers={"Cookie": old})
        self.assertEqual((status, data.get("error")), (503, "logout_failed"))
        self.assertEqual(self.cookies(headers), [])
        self.assertTrue(self.link_file(app, token).exists(), "the link is not used up by a refused sign-in")
        self.assertEqual(self.me(port, old)[0]["user"]["login"], COMMENTER)
        status, _data, headers = session_request(port, "GET", "/_login/link?t=" + "A" * 43, headers={"Cookie": old})
        self.assertEqual((status, dict(headers).get("Location")), (302, "/_login"))
        self.assertEqual(self.me(port, old)[0]["user"]["login"], COMMENTER, "a token that is no link ends nothing")
        status, _data, headers = session_request(port, "GET", "/_login/link?t=" + token, headers={"Cookie": old})
        self.assertEqual((status, dict(headers).get("Location")), (302, "/"), "control: the same link works once the old session can end")
        fresh = self.cookies(headers)[0].split(";")[0]
        self.assertIsNone(self.me(port, old)[0]["user"], "the old session ended")
        self.assertEqual(self.me(port, fresh)[0]["user"]["login"], COMMENTER)
        self.assertFalse(self.link_file(app, token).exists(), "one use only")

    def test_a_dead_login_link_ends_no_old_session(self) -> None:
        app, port, _stop = self.serve()
        app.enable_login_link(SimpleNamespace(server_address=("127.0.0.1", port), port=port))
        self.addCleanup(app.close_link)
        old, _csrf, _attributes = self.login(port)
        ps.set_password(self.users, OTHER, default_password="d")   # another account: the session of COMMENTER keeps its password
        self.assertTrue(self.users.get(OTHER)["mustChange"])
        dead = {"expired": ps.link_issue(app.link_dir, COMMENTER, "/", now=time.time() - 3600, ttl=60, instance=app.instance)[0],
                "another instance": ps.link_issue(app.link_dir, COMMENTER, "/", instance="another-instance")[0],
                "account must change its password": ps.link_issue(app.link_dir, OTHER, "/", instance=app.instance)[0]}
        for name, token in dead.items():
            with self.subTest(name=name):
                self.assertFalse(app.link_pending("t=" + token))
                status, _data, headers = session_request(port, "GET", "/_login/link?t=" + token, headers={"Cookie": old})
                self.assertEqual((status, dict(headers).get("Location")), (302, "/_login"))
                self.assertEqual(self.me(port, old)[0]["user"]["login"], COMMENTER, "a dead link ends no session")
        live = ps.link_issue(app.link_dir, COMMENTER, "/", instance=app.instance)[0]
        self.assertTrue(app.link_pending("t=" + live), "control: a live link")

    def test_a_handed_over_session_after_a_restart_over_http(self) -> None:
        before, _port, stop = self.serve()
        page = before.sessions.create(APPROVER, self.users.get(APPROVER)["password"], kind="page")
        child = before.sessions.create(APPROVER, self.users.get(APPROVER)["password"], via="handoff", kind="proto", parent=page)
        stop()
        after, port, _stop = self.serve()   # a restarted server: a new app over the same files
        origin = srv.PrototypeOriginServer(("127.0.0.1", 0), ps.PrototypeRequestHandler, after, origin_kind="proto")
        threading.Thread(target=origin.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

        def close() -> None:
            origin.shutdown()
            origin.server_close()
        self.addCleanup(close)
        proto_port = origin.server_address[1]
        data, _renewed = self.me(proto_port, f"{after.cookie_name_for(False, 'proto')}={child.token}")
        self.assertEqual(data["user"]["login"], APPROVER, "the handed-over session outlives the restart")
        self.assertNotIn("approver", data["user"]["roles"], "and its roles stay narrowed")
        self.assertIsNone(self.me(port, f"{after.cookie_name_for(False, 'page')}={child.token}")[0]["user"], "never the page")
        self.assertEqual(self.me(port, f"{after.cookie_name_for(False, 'page')}={page.token}")[0]["user"]["login"], APPROVER, "control")

    def test_a_password_of_one_character_on_the_page_and_never_an_empty_one(self) -> None:
        app, port, _stop = self.serve()
        pair, csrf, _attributes = self.login(port)
        self.assertEqual(self.me(port, pair)[0]["server"]["passwordMin"], 1)
        auth = {"Cookie": pair, "X-Skillsync-CSRF": csrf}
        status, data, _headers = session_request(port, "POST", "/_api/v1/password", {"current": PW[COMMENTER], "new": ""}, headers=auth)
        self.assertEqual((status, data.get("error")), (400, "weak_password"))
        status, _data, headers = session_request(port, "POST", "/_api/v1/password", {"current": PW[COMMENTER], "new": "q"}, headers=auth)
        self.assertEqual(status, 204)
        self.assertIsNone(self.me(port, pair)[0]["user"], "the old token ended with the change")
        fresh = self.cookies(headers)[0].split(";")[0]
        self.assertEqual(self.me(port, fresh)[0]["user"]["login"], COMMENTER)
        status, _data, _headers = session_request(port, "POST", "/_api/v1/login", {"login": COMMENTER, "password": "q"})
        self.assertEqual(status, 200)
        self.assertTrue(ps.verify_password("q", app.users.get(COMMENTER)["password"]))

    def test_a_login_link_session_lasts_and_stays_narrowed(self) -> None:
        app, port, stop = self.serve()
        user = self.users.get(APPROVER)
        session = app.sessions.create(APPROVER, user["password"], via="link", kind="page")
        pair = f"{app.cookie_name_for(False, 'page')}={session.token}"
        stop()
        _again, port2, _stop2 = self.serve(port=port)
        data, _renewed = self.me(port2, pair)
        self.assertEqual(data["user"]["login"], APPROVER)
        self.assertNotIn("approver", data["user"]["roles"], "a login-link session never carries approver")
        self.assertTrue(data["server"]["passwordSignIn"])

    def test_a_session_of_the_prototype_origin_never_opens_the_page(self) -> None:
        app, port, _stop = self.serve()
        page = app.sessions.create(APPROVER, self.users.get(APPROVER)["password"], kind="page")
        child = app.sessions.create(APPROVER, self.users.get(APPROVER)["password"], via="handoff", kind="proto", parent=page)
        name = app.cookie_name_for(False, "page")
        self.assertIsNone(self.me(port, f"{name}={child.token}")[0]["user"])
        self.assertEqual(self.me(port, f"{name}={page.token}")[0]["user"]["login"], APPROVER, "control")

    def test_single_origin_keeps_the_memory_sessions_of_the_engine(self) -> None:
        lasting_one = srv.build_proto_app(self.root, {}, self.board, SimpleNamespace())
        lasting_two = srv.build_proto_app(self.root, {}, self.board, SimpleNamespace())
        self.assertEqual(lasting_one.server_id, lasting_two.server_id)
        one = srv.build_proto_app(self.root, {}, self.board, SimpleNamespace(single_origin=True))
        two = srv.build_proto_app(self.root, {}, self.board, SimpleNamespace(single_origin=True))
        self.assertIs(type(one.sessions), ps.SessionStore)
        self.assertNotEqual(one.server_id, two.server_id, "a random identifier per process, as before")
        session = one.sessions.create(COMMENTER, self.users.get(COMMENTER)["password"], kind="proto")
        self.assertFalse(self.file_of(session.token).exists(), "nothing on disk")
        self.assertEqual(one.sessions.max_age(session), ps.SESSION_MAX)

    def test_single_origin_warns_at_start_that_approver_passwords_can_be_captured(self) -> None:
        warning = ps.tr("proto.srv.start.approverElsewhere", language=self.board.lang())
        with mock.patch.object(srv, "log") as logged:
            srv.build_proto_app(self.root, {}, self.board, SimpleNamespace())
            self.assertNotIn(warning, " ".join(call.args[0] for call in logged.call_args_list), "control: a server with its own page origin")
            srv.build_proto_app(self.root, {}, self.board, SimpleNamespace(single_origin=True))
        self.assertIn("WARNING: " + warning, [call.args[0] for call in logged.call_args_list])


def _run(case, name: str) -> unittest.TestResult:
    return unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(unittest.TestSuite([case(name)]))


class MutationControlTests(unittest.TestCase):
    """Each key assertion is green on the code and red with a mutant of it (monkeypatch, no edit of the code)."""

    def check(self, case, name: str, *patches) -> None:
        clean = _run(case, name)
        self.assertTrue(clean.wasSuccessful(), clean.failures + clean.errors)
        for patch in patches:
            patch.start()
        try:
            mutated = _run(case, name)
        finally:
            for patch in patches:
                patch.stop()
        self.assertEqual(mutated.testsRun, 1)
        self.assertGreater(len(mutated.failures) + len(mutated.errors), 0, f"the mutant survived: {name}")

    def test_mutant_with_the_expiry_of_the_engine(self) -> None:
        original = lasting.PersistentSessionStore.lookup

        def expiring(self, token, users_file, kind=None):
            session, user = original(self, token, users_file, kind)
            return (None, None) if session is not None and ps.SessionStore._expired(self, session, self.clock()) else (session, user)
        self.check(LifetimeTests, "test_a_session_outlives_any_time_and_idleness_also_an_approver_one",
                   mock.patch.object(lasting.PersistentSessionStore, "lookup", expiring))

    def test_mutant_that_forgets_the_origin(self) -> None:
        original = lasting.PersistentSessionStore.lookup

        def any_origin(self, token, users_file, kind=None):
            return original(self, token, users_file, "page") if original(self, token, users_file, "page")[0] else original(self, token, users_file, "proto")
        self.check(OriginTests, "test_a_session_keeps_its_origin", mock.patch.object(lasting.PersistentSessionStore, "lookup", any_origin))

    def test_mutant_whose_logout_keeps_the_file(self) -> None:
        self.check(EndTests, "test_a_logout_in_one_process_ends_the_session_in_another",
                   mock.patch.object(ps.SessionFiles, "remove", lambda self, digest: None))

    def test_mutant_without_the_limit_per_account(self) -> None:
        self.check(EndTests, "test_fifty_sessions_per_account_the_oldest_goes",
                   mock.patch.object(lasting.PersistentSessionStore, "_limit_login", lambda self, login, keep: None))

    def test_mutant_of_a_lookup_that_trusts_the_memory_only(self) -> None:
        original = lasting.PersistentSessionStore.lookup

        def memory_first(self, token, users_file, kind=None):
            with self._lock:
                cached = self._items.get(token)
            return (cached, users_file.get(cached.login)) if cached is not None else original(self, token, users_file, kind)
        self.check(CliTests, "test_logout_ends_every_session_of_the_account_and_only_of_it",
                   mock.patch.object(lasting.PersistentSessionStore, "lookup", memory_first))

    def test_mutant_that_lets_a_stuck_old_session_fail_the_sign_in(self) -> None:
        self.check(PageServerTests, "test_a_sign_in_whose_old_session_stays_is_refused",
                   mock.patch.object(ps.SessionRoutesMixin, "_drop_old_session", lambda self, old: self.app.sessions.drop(old.token)))

    def test_mutant_that_uses_the_link_before_the_old_session_ends(self) -> None:
        self.check(PageServerTests, "test_a_login_link_whose_old_session_stays_is_refused_and_the_link_stays",
                   mock.patch.object(ps.PrototypeApp, "link_pending", lambda self, query: False))

    def test_mutant_whose_limit_removes_the_parent_of_a_new_handover(self) -> None:
        original = lasting.PersistentSessionStore._limit_login
        self.check(EndTests, "test_over_the_limit_a_new_handover_keeps_its_page_session",
                   mock.patch.object(lasting.PersistentSessionStore, "_limit_login",
                                     lambda self, login, keep, parent=None: original(self, login, keep)))

    def test_mutant_whose_link_look_checks_only_the_file(self) -> None:
        def any_file(self, query):
            token = query[2:]
            return ps._link_read_token_file(str(Path(ps.link_login_dir(self.link_dir)) / (ps.link_token_hash(token) + ".json"))) is not None
        self.check(PageServerTests, "test_a_dead_login_link_ends_no_old_session", mock.patch.object(ps.PrototypeApp, "link_pending", any_file))

    def test_mutant_that_trusts_a_partial_scan(self) -> None:
        original = ps.SessionFiles.scan
        self.check(CliTests, "test_logout_beyond_the_scan_limit_is_no_pass",
                   mock.patch.object(ps.SessionFiles, "scan", lambda self: (original(self)[0], True)))

    def test_mutant_that_skips_unreadable_files(self) -> None:
        original = ps.SessionFiles.remove_login

        def lenient(self, login, keep=None):   # the code before the review: an unreadable file is skipped, not counted
            removed, failed = original(self, login, keep)
            return removed, [item for item in failed if item == "(not scanned)" or self.read(item) is not None]
        self.check(CliTests, "test_logout_with_an_unreadable_file_is_no_pass", mock.patch.object(ps.SessionFiles, "remove_login", lenient))

    def test_mutant_whose_limit_takes_the_oldest_whatever_it_is(self) -> None:
        self.check(EndTests, "test_over_the_limit_a_handed_over_session_goes_before_a_page_session",
                   mock.patch.object(lasting.PersistentSessionStore, "_removal_order", staticmethod(lambda items: sorted(items, key=lambda i: (i[0], i[1])))))

    def test_mutant_with_the_old_minimum_of_a_password(self) -> None:
        self.check(PageServerTests, "test_a_password_of_one_character_on_the_page_and_never_an_empty_one",
                   mock.patch.object(ps, "MIN_PASSWORD", 10), mock.patch.object(ps, "MIN_PASSWORD_APPROVER", 14))

    def test_mutant_that_keeps_the_sessions_in_memory(self) -> None:
        self.check(PageServerTests, "test_one_sign_in_on_two_servers_and_after_a_restart_and_the_logout_reaches_both",
                   mock.patch.object(srv.dashboard_sessions, "PersistentSessionStore",
                                     lambda files, server_id, clock=None, log=None: _MemoryOnly(server_id, clock)))


class _MemoryOnly(ps.SessionStore):
    def __init__(self, server_id, clock) -> None:
        super().__init__(clock=clock, server_id=server_id)

    def sweep(self, users_file) -> None:
        return None


if __name__ == "__main__":
    unittest.main()
