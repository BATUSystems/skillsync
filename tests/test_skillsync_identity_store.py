"""The machine-level identity store (CORE-NOPASS, step A1a): `skillsync_workflow.dashboard.identity` and `skillsync identity show|unpair`.

The store keeps only the SHA-256 of an owner credential, the time of pairing and of the last use (written at most once per
`USE_WRITE_INTERVAL`, under the file lock, atomically). A store that is broken, owned by someone else, readable or writable by others,
a symlink, a hard link or a FIFO gives no identity (fail closed), never an open door. Secrets and digests never reach the CLI output.

Isolation: the default directory derives from the machine config (`SKILLSYNC_CONFIG`), so a paired store in a HOME the run does not use
changes nothing. Run: `PYTHONPATH=.:tests python3 -m unittest tests.test_skillsync_identity_store`.
"""
import hashlib
import errno
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
for _entry in (str(ROOT), str(HERE)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

import layers_helpers  # noqa: E402  (bootstrap: a test process never reads the real machine config)
from layers_helpers import isolated_paths  # noqa: E402

from skillsync_workflow.dashboard import identity  # noqa: E402

CLI = ROOT / "skillsync"
POSIX = os.name != "nt"


class Clock:
    def __init__(self, now=1_800_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


class StoreCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="skillsync-identity-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.dir = self.tmp / "config" / "identity"
        self.clock = Clock()
        self.store = identity.IdentityStore(self.dir, clock=self.clock)

    def file_text(self):
        return (self.dir / identity.PAIRINGS_FILE).read_text(encoding="utf-8")

    def rewrite(self, data):
        """Replace the pairings file with `data` (JSON) keeping its private mode."""
        path = self.dir / identity.PAIRINGS_FILE
        path.write_text(json.dumps(data), encoding="utf-8")
        if POSIX:
            os.chmod(path, 0o600)


class StoreBasics(StoreCase):
    def test_a_missing_store_is_unpaired(self):
        state = self.store.state()
        self.assertEqual((state.status, state.count, state.problem), ("unpaired", 0, None))
        self.assertIsNone(self.store.verify("x" * 43))
        self.assertFalse(self.dir.exists(), "a read must not create the directory")

    def test_a_pairing_returns_the_secret_once_and_stores_only_its_digest(self):
        pairing, secret = self.store.add_pairing()
        self.assertRegex(secret, r"^[A-Za-z0-9_-]{43}$")
        text = self.file_text()
        self.assertNotIn(secret, text)
        self.assertIn(hashlib.sha256(secret.encode("ascii")).hexdigest(), text)
        self.assertEqual(pairing.paired, self.clock.now)
        self.assertIsNone(pairing.last_used)
        state = self.store.state()
        self.assertEqual((state.status, state.count), ("paired", 1))
        self.assertEqual([item.id for item in state.pairings], [pairing.id])
        self.assertFalse(hasattr(state.pairings[0], "digest"), "a listed pairing carries no digest")

    def test_verify_accepts_only_the_secret(self):
        pairing, secret = self.store.add_pairing()
        self.assertEqual(self.store.verify(secret).id, pairing.id)
        other = ("A" if secret[0] != "A" else "B") + secret[1:]
        for wrong in (other, "", None, 42, secret + "x", secret[:-1], secret.encode("ascii"), "é" * 43,
                      hashlib.sha256(secret.encode("ascii")).hexdigest()):
            with self.subTest(wrong=wrong):
                self.assertIsNone(self.store.verify(wrong))

    def test_two_pairings_are_counted_and_each_verifies(self):
        first, one = self.store.add_pairing()
        second, two = self.store.add_pairing()
        self.assertNotEqual(first.id, second.id)
        self.assertEqual(self.store.state().count, 2)
        self.assertEqual(self.store.verify(one).id, first.id)
        self.assertEqual(self.store.verify(two).id, second.id)

    def test_the_number_of_pairings_is_bounded(self):
        for _ in range(identity.MAX_PAIRINGS):
            self.store.add_pairing()
        with self.assertRaises(identity.IdentityError) as caught:
            self.store.add_pairing()
        self.assertEqual(caught.exception.code, "too-many-pairings")
        self.assertEqual(self.store.state().count, identity.MAX_PAIRINGS)

    @unittest.skipUnless(POSIX, "modes are POSIX; Windows uses the ACL (see WindowsAcl)")
    def test_directory_is_0700_and_the_file_0600(self):
        self.store.add_pairing()
        self.assertEqual(stat.S_IMODE(os.lstat(self.dir).st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(os.lstat(self.dir / identity.PAIRINGS_FILE).st_mode), 0o600)

    def test_unpair_removes_every_pairing(self):
        _first, one = self.store.add_pairing()
        _second, two = self.store.add_pairing()
        self.assertEqual(self.store.unpair(), 2)
        self.assertIsNone(self.store.verify(one))
        self.assertIsNone(self.store.verify(two))
        self.assertEqual(self.store.state().status, "unpaired")
        self.assertEqual(self.store.unpair(), 0)

    def test_unpair_of_a_missing_store_creates_nothing(self):
        self.assertEqual(self.store.unpair(), 0)
        self.assertFalse(self.dir.exists())

    def test_a_pairing_after_unpair_works_and_the_old_secret_stays_dead(self):
        _pairing, old = self.store.add_pairing()
        self.store.unpair()
        pairing, new = self.store.add_pairing()
        self.assertIsNone(self.store.verify(old))
        self.assertEqual(self.store.verify(new).id, pairing.id)


class LastUse(StoreCase):
    def test_a_use_is_recorded_and_then_throttled(self):
        pairing, secret = self.store.add_pairing()
        self.assertEqual(self.store.use(secret).id, pairing.id)
        self.assertEqual(self.store.state().pairings[0].last_used, self.clock.now)
        first = self.clock.now
        before = self.file_text()
        self.clock.now += identity.USE_WRITE_INTERVAL / 2
        self.assertTrue(self.store.use(secret))
        self.assertEqual(self.file_text(), before, "a use within the interval writes nothing")
        self.assertEqual(self.store.state().pairings[0].last_used, first)
        self.clock.now = first + identity.USE_WRITE_INTERVAL
        self.assertTrue(self.store.record_use(pairing.id))
        self.assertEqual(self.store.state().pairings[0].last_used, self.clock.now)

    def test_the_throttle_holds_across_processes(self):
        """A second store object (another server) sees the time in the file and does not write either."""
        pairing, _secret = self.store.add_pairing()
        self.assertTrue(self.store.record_use(pairing.id))
        other = identity.IdentityStore(self.dir, clock=Clock(self.clock.now + 1))
        before = self.file_text()
        self.assertFalse(other.record_use(pairing.id))
        self.assertEqual(self.file_text(), before)

    def test_a_use_is_written_under_the_file_lock(self):
        pairing, _secret = self.store.add_pairing()
        real = identity.FileLock
        seen = []

        def spy(path, *args, **kwargs):
            seen.append(Path(path))
            return real(path, *args, **kwargs)
        with mock.patch.object(identity, "FileLock", side_effect=spy):
            self.assertTrue(self.store.record_use(pairing.id))
        self.assertEqual(seen, [self.dir / identity.LOCK_FILE])

    def test_a_lock_timeout_skips_the_write_and_keeps_the_identity(self):
        pairing, secret = self.store.add_pairing()
        with mock.patch.object(identity, "FileLock", side_effect=identity.LockTimeout()):
            self.assertFalse(self.store.record_use(pairing.id))
            self.assertEqual(self.store.use(secret).id, pairing.id)

    def test_a_use_of_an_unknown_or_removed_pairing_writes_nothing(self):
        pairing, _secret = self.store.add_pairing()
        self.assertFalse(self.store.record_use("0" * 12))
        self.store.unpair()
        self.assertFalse(self.store.record_use(pairing.id))
        self.assertFalse((self.dir / identity.PAIRINGS_FILE).exists(), "a late use must not bring a removed store back")


@unittest.skipUnless(POSIX, "modes, owners, symlinks and FIFOs of POSIX")
class FailClosed(StoreCase):
    def setUp(self):
        super().setUp()
        self.pairing, self.secret = self.store.add_pairing()
        self.path = self.dir / identity.PAIRINGS_FILE

    def assert_closed(self, status="unsafe"):
        state = self.store.state()
        self.assertEqual(state.status, status)
        self.assertEqual((state.count, state.pairings), (0, ()))
        self.assertTrue(state.problem)
        self.assertIsNone(self.store.verify(self.secret))
        self.assertIsNone(self.store.use(self.secret))
        with self.assertRaises(identity.IdentityError):
            self.store.add_pairing()

    def test_a_file_readable_by_others(self):
        os.chmod(self.path, 0o644)
        self.assert_closed()

    def test_a_file_writable_by_the_group(self):
        os.chmod(self.path, 0o620)
        self.assert_closed()

    def test_a_directory_open_to_others(self):
        for mode in (0o755, 0o770, 0o711):
            with self.subTest(mode=oct(mode)):
                os.chmod(self.dir, mode)
                self.assert_closed()
        os.chmod(self.dir, 0o700)

    def test_a_store_of_another_user(self):
        with mock.patch("os.geteuid", return_value=os.geteuid() + 1):
            self.assert_closed()

    def test_a_symlinked_directory(self):
        real = self.tmp / "real-identity"
        os.rename(self.dir, real)
        os.symlink(real, self.dir)
        self.assert_closed()

    def test_a_symlinked_file(self):
        real = self.tmp / "real-pairings.json"
        os.rename(self.path, real)
        os.symlink(real, self.path)
        self.assert_closed()

    def test_a_hard_linked_file(self):
        os.link(self.path, self.tmp / "second-name.json")
        self.assert_closed()

    def test_a_fifo_does_not_hang(self):
        os.unlink(self.path)
        os.mkfifo(self.path, 0o600)
        self.assert_closed()

    def test_damaged_content(self):
        good = json.loads(self.path.read_text(encoding="utf-8"))
        entry = good["pairings"][0]
        cases = {
            "not json": "{",
            "a list": [],
            "other version": dict(good, v=2),
            "extra key": dict(good, extra=1),
            "extra key of a pairing": dict(good, pairings=[dict(entry, secret="x")]),
            "short digest": dict(good, pairings=[dict(entry, digest="ab")]),
            "upper-case digest": dict(good, pairings=[dict(entry, digest=entry["digest"].upper())]),
            "bad id": dict(good, pairings=[dict(entry, id="../x")]),
            "boolean time": dict(good, pairings=[dict(entry, paired=True)]),
            "duplicate digest": dict(good, pairings=[entry, dict(entry, id="f" * 12)]),
            "duplicate id": dict(good, pairings=[entry, dict(entry, digest="0" * 64)]),
            "too many": dict(good, pairings=[dict(entry, id="%012x" % n, digest="%064x" % n) for n in range(identity.MAX_PAIRINGS + 1)]),
        }
        for name, data in cases.items():
            with self.subTest(name=name):
                if isinstance(data, str):
                    self.path.write_text(data, encoding="utf-8")
                else:
                    self.rewrite(data)
                self.assert_closed("damaged")

    def test_an_oversized_file(self):
        self.path.write_text(" " * (identity.MAX_FILE_BYTES + 1), encoding="utf-8")
        self.assert_closed("damaged")

    def test_unpair_clears_a_damaged_store(self):
        self.path.write_text("{", encoding="utf-8")
        self.assertEqual(self.store.unpair(), 1)
        self.assertEqual(self.store.state().status, "unpaired")

    def test_unpair_never_works_through_a_symlinked_directory(self):
        real = self.tmp / "real-identity"
        os.rename(self.dir, real)
        os.symlink(real, self.dir)
        with self.assertRaises(identity.IdentityError):
            self.store.unpair()
        self.assertTrue((real / identity.PAIRINGS_FILE).exists(), "the target of the link stays untouched")

    def test_unpair_removes_a_symlinked_file_not_its_target(self):
        real = self.tmp / "real-pairings.json"
        os.rename(self.path, real)
        os.symlink(real, self.path)
        self.assertEqual(self.store.unpair(), 1)
        self.assertFalse(os.path.lexists(self.path))
        self.assertTrue(real.exists())


class WindowsAcl(StoreCase):
    """The Windows branch through its seam: an access list that lets other accounts in closes the store."""

    def test_a_wide_acl_of_the_directory_or_the_file_closes_the_store(self):
        _pairing, secret = self.store.add_pairing()
        for wide in (self.dir, self.dir / identity.PAIRINGS_FILE):
            with self.subTest(wide=wide.name):
                with mock.patch.object(identity, "_acl_is_wide", side_effect=lambda path, wide=wide: Path(path) == wide):
                    self.assertEqual(self.store.state().status, "unsafe")
                    self.assertIsNone(self.store.verify(secret))
        self.assertIsNotNone(self.store.verify(secret))

    def test_the_acl_check_uses_winacl_only_on_windows(self):
        with mock.patch.object(identity, "_WINDOWS", False), mock.patch.object(identity.winacl, "is_owner_only", return_value=False):
            self.assertFalse(identity._acl_is_wide(self.tmp))
        with mock.patch.object(identity, "_WINDOWS", True):
            for value, wide in ((False, True), (True, False), (None, True)):   # unknown = unsafe (fail closed)
                with self.subTest(value=value), mock.patch.object(identity.winacl, "is_owner_only", return_value=value):
                    self.assertEqual(identity._acl_is_wide(self.tmp), wide)


class ReviewFixes(StoreCase):
    """Review round 1 of A1a: `unpair` never ends in a traceback, huge or late times are damage, the lock is really used."""

    def write_pairing(self, **change):
        self.store.add_pairing()
        data = json.loads(self.file_text())
        data["pairings"][0].update(change)
        self.rewrite(data)

    # -- times (MAJOR 1b, MINOR 3) --

    def test_a_huge_integer_time_is_damage_not_an_exception(self):
        for change in ({"paired": 10 ** 400}, {"lastUsed": 10 ** 400}, {"paired": -(10 ** 400)}):
            with self.subTest(change=sorted(change)):
                shutil.rmtree(self.dir, True)
                self.write_pairing(**change)
                self.assertEqual(self.store.state().status, "damaged")
                report = identity.show_report(self.store)
                self.assertEqual((report["status"], report["state"]), ("BLOCKED", "damaged"))
                with mock.patch("sys.stdout"):
                    self.assertEqual(identity._emit(report, True), 2)

    def test_a_time_after_the_upper_bound_is_damage(self):
        for value in (identity.MAX_TIME + 1, 1e300, int(identity.MAX_TIME) + 1):
            with self.subTest(value=value):
                shutil.rmtree(self.dir, True)
                self.write_pairing(paired=value)
                self.assertEqual(self.store.state().status, "damaged")
        shutil.rmtree(self.dir, True)
        self.write_pairing(paired=identity.MAX_TIME, lastUsed=identity.MAX_TIME)
        self.assertEqual(identity.show_report(self.store)["status"], "PASS")

    # -- the lock (MAJOR 1a, MAJOR 2) --

    def test_record_use_reads_again_under_the_lock(self):
        """An `unpair` of another object that lands between the unlocked read and the lock must not be undone by the write."""
        pairing, _secret = self.store.add_pairing()
        other = identity.IdentityStore(self.dir)
        real = identity.FileLock
        fired = []

        def unpair_first(path, *args, **kwargs):
            if not fired:
                fired.append(True)
                with mock.patch.object(identity, "FileLock", real):
                    self.assertEqual(other.unpair(), 1)
            return real(path, *args, **kwargs)
        with mock.patch.object(identity, "FileLock", side_effect=unpair_first):
            self.assertFalse(self.store.record_use(pairing.id))
        self.assertEqual(fired, [True])
        self.assertFalse(os.path.lexists(self.dir / identity.PAIRINGS_FILE), "the removed pairing came back")

    def test_unpair_waits_for_the_lock(self):
        self.store.add_pairing()
        with mock.patch.object(identity, "LOCK_TIMEOUT", 0.2):
            with self.store.lock():
                with self.assertRaises(identity.IdentityError) as caught:
                    self.store.unpair()
        self.assertEqual(caught.exception.code, "store-locked")
        self.assertTrue((self.dir / identity.PAIRINGS_FILE).exists())

    def test_unpair_without_system_locks_still_removes(self):
        self.store.add_pairing()
        with mock.patch.object(identity, "FileLock", side_effect=identity.LockUnavailable()):
            self.assertEqual(self.store.unpair(), 1)
        self.assertFalse(os.path.lexists(self.dir / identity.PAIRINGS_FILE))

    @unittest.skipUnless(POSIX, "symlinks")
    def test_unpair_with_an_unopenable_lock_file_still_removes(self):
        for kind in ("symlink", "directory"):
            with self.subTest(kind=kind):
                shutil.rmtree(self.dir, True)
                self.store.add_pairing()
                lock = self.dir / identity.LOCK_FILE
                os.unlink(lock)
                if kind == "symlink":
                    os.symlink(self.tmp / "elsewhere.lock", lock)
                else:
                    os.mkdir(lock, 0o700)
                self.assertEqual(self.store.unpair(), 1)
                self.assertFalse(os.path.lexists(self.dir / identity.PAIRINGS_FILE))
                self.assertFalse(os.path.lexists(self.tmp / "elsewhere.lock"), "the lock link was followed")

    def test_unpair_refuses_a_passing_lock_error_and_keeps_the_pairings(self):
        self.store.add_pairing()
        with mock.patch.object(identity.FileLock, '__enter__', side_effect=OSError(errno.EMFILE, 'too many open files')):
            with self.assertRaises(identity.IdentityError) as refused:
                self.store.unpair()
        self.assertEqual(refused.exception.code, 'store-locked')
        self.assertEqual(self.store.state().count, 1)

    def test_a_read_only_store_is_blocked_not_a_traceback(self):
        self.store.add_pairing()
        read_only = OSError(30, "read-only")
        with mock.patch.object(identity, "FileLock", side_effect=read_only), mock.patch("os.unlink", side_effect=read_only):
            report = identity.unpair_report(self.store)
        self.assertEqual((report["status"], report["code"]), ("BLOCKED", "store-write"))
        with mock.patch("sys.stdout"):
            self.assertEqual(identity._emit(report, True), 2)

    # -- junctions and the owner of the file (MINOR 5, MINOR 7) --

    def test_a_junction_as_the_directory_is_refused(self):
        _pairing, secret = self.store.add_pairing()
        with mock.patch.object(identity, "_is_junction", side_effect=lambda path: Path(path) == self.dir):
            self.assertEqual(self.store.state().status, "unsafe")
            self.assertIsNone(self.store.verify(secret))
            with self.assertRaises(identity.IdentityError):
                self.store.unpair()
        self.assertTrue((self.dir / identity.PAIRINGS_FILE).exists())

    def test_a_reparse_point_counts_as_a_junction(self):
        class Info:
            st_file_attributes = identity._REPARSE_POINT
        with mock.patch("os.path.isjunction", return_value=False, create=True), mock.patch("os.lstat", return_value=Info()):
            self.assertTrue(identity._is_junction(self.tmp))
        self.assertFalse(identity._is_junction(self.tmp))

    @unittest.skipUnless(POSIX, "owners of POSIX")
    def test_a_pairings_file_of_another_user_alone_closes_the_store(self):
        _pairing, secret = self.store.add_pairing()
        with mock.patch.object(identity.IdentityStore, "problem", return_value=None), \
                mock.patch("os.geteuid", return_value=os.geteuid() + 1):
            state = self.store.state()
            self.assertEqual(state.status, "unsafe")
            self.assertIn("owned by another user", state.problem)
            self.assertIsNone(self.store.verify(secret))

    # -- NIT --

    def test_an_empty_pairings_file_removes_nothing(self):
        self.store.add_pairing()
        self.rewrite({"v": 1, "pairings": []})
        self.assertEqual(self.store.unpair(), 0)
        self.store.add_pairing()
        path = self.dir / identity.PAIRINGS_FILE
        path.write_bytes(b"")
        self.assertEqual(self.store.unpair(), 0)
        self.assertFalse(os.path.lexists(path))

    def test_unpair_removes_leftover_temporary_files(self):
        self.store.add_pairing()
        leftover = self.dir / ".pairings.json.abcd1234.tmp"
        leftover.write_text("{}", encoding="utf-8")
        other = self.dir / "keep.txt"
        other.write_text("x", encoding="utf-8")
        self.assertEqual(self.store.unpair(), 1)
        self.assertFalse(leftover.exists())
        self.assertTrue(other.exists())


@unittest.skipUnless(POSIX, "symlinks and mode bits")
class ReviewFixesCli(unittest.TestCase):
    """Exit codes of the CLI for the cases of review round 1."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="skillsync-identity-cli2-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.env = dict(os.environ, SKILLSYNC_CONFIG=str(self.tmp / "machine" / "config.yaml"), PYTHONUTF8="1")
        self.env.pop("SKILLSYNC_FORBID_REAL_CONFIG", None)
        self.dir = self.tmp / "machine" / identity.DIRECTORY_NAME
        self.store = identity.IdentityStore(self.dir)

    def cli(self, *args):
        return subprocess.run([sys.executable, str(CLI), "identity", *args, "--json"], env=self.env, cwd=str(self.tmp),
                              capture_output=True, text=True, encoding="utf-8", timeout=60, stdin=subprocess.DEVNULL)

    def test_a_symlinked_lock_file_unpair_exits_0(self):
        self.store.add_pairing()
        lock = self.dir / identity.LOCK_FILE
        if os.path.lexists(lock):
            os.unlink(lock)
        os.symlink(self.tmp / "elsewhere.lock", lock)
        result = self.cli("unpair")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)["removed"], 1)
        self.assertNotIn("Traceback", result.stderr)

    def test_a_huge_time_show_exits_2_and_unpair_exits_0(self):
        self.store.add_pairing()
        path = self.dir / identity.PAIRINGS_FILE
        data = json.loads(path.read_text(encoding="utf-8"))
        data["pairings"][0]["paired"] = 10 ** 400
        path.write_text(json.dumps(data), encoding="utf-8")
        os.chmod(path, 0o600)
        shown = self.cli("show")
        self.assertEqual(shown.returncode, 2, shown.stdout + shown.stderr)
        self.assertEqual(json.loads(shown.stdout)["state"], "damaged")
        self.assertNotIn("Traceback", shown.stderr)
        removed = self.cli("unpair")
        self.assertEqual(removed.returncode, 0, removed.stdout + removed.stderr)
        self.assertEqual(json.loads(removed.stdout)["removed"], 1)


class RealIdentityGuard(unittest.TestCase):
    """`unified_helpers.real_identity_snapshot` sees what a test could do (pair, unpair) and ignores what a running dashboard of the
    developer does on its own (the last use, the lock)."""

    def test_the_snapshot_ignores_the_last_use_and_sees_a_new_pairing(self):
        import unified_helpers
        tmp = Path(tempfile.mkdtemp(prefix="skillsync-identity-guard-")).resolve()
        self.addCleanup(shutil.rmtree, tmp, True)
        directory = tmp / "identity"
        self.assertIsNone(unified_helpers.real_identity_snapshot(directory))
        store = identity.IdentityStore(directory, clock=Clock())
        pairing, _secret = store.add_pairing()
        before = unified_helpers.real_identity_snapshot(directory)
        store.clock.now += 3600
        self.assertTrue(store.record_use(pairing.id))
        (directory / identity.LOCK_FILE).touch()
        self.assertEqual(unified_helpers.real_identity_snapshot(directory), before)
        store.add_pairing()
        self.assertNotEqual(unified_helpers.real_identity_snapshot(directory), before)
        store.unpair()
        self.assertEqual(unified_helpers.real_identity_snapshot(directory), ("dir", None))


class Isolation(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="skillsync-identity-iso-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_the_default_directory_lies_beside_the_machine_config(self):
        config = self.tmp / "machine" / "config.yaml"
        with mock.patch.dict(os.environ, {"SKILLSYNC_CONFIG": str(config)}):
            self.assertEqual(identity.default_directory(), self.tmp / "machine" / identity.DIRECTORY_NAME)

    def test_the_guard_of_the_real_config_also_guards_the_identity(self):
        base = {key: value for key, value in os.environ.items() if key not in ("SKILLSYNC_CONFIG", "SKILLSYNC_FORBID_REAL_CONFIG")}
        with mock.patch.dict(os.environ, dict(base, SKILLSYNC_FORBID_REAL_CONFIG="1"), clear=True):
            with self.assertRaises(RuntimeError):
                identity.default_directory()

    def test_the_test_process_does_not_use_the_real_identity_directory(self):
        real = layers_helpers.REAL_HOME / ".config" / "skillsync" / identity.DIRECTORY_NAME
        self.assertNotEqual(identity.default_directory().resolve(), real.resolve())
        self.assertNotIn(layers_helpers.REAL_HOME.resolve() / ".config", identity.default_directory().resolve().parents)

    def test_the_isolated_machine_of_the_e2e_helpers_has_its_own_identity_directory(self):
        machine = self.tmp / "machine"
        machine.mkdir()
        values = isolated_paths(machine)
        with mock.patch.dict(os.environ, values):
            directory = identity.default_directory().resolve()
        self.assertIn(machine.resolve(), directory.parents)

    def test_the_e2e_guard_refuses_the_real_config_and_forbids_reading_it(self):
        import unified_helpers

        class Probe(unittest.TestCase):
            def runTest(self):
                pass
        probe = Probe()
        env = isolated_paths(self.tmp)
        unified_helpers.guard_real_identity(probe, env)
        self.assertEqual(env["SKILLSYNC_FORBID_REAL_CONFIG"], "1")
        probe.doCleanups()
        real = dict(env, SKILLSYNC_CONFIG=str(layers_helpers.REAL_HOME / ".config" / "skillsync" / "config.yaml"))
        with self.assertRaises(AssertionError):
            unified_helpers.guard_real_identity(Probe(), real)

    def test_a_paired_store_in_the_home_does_not_affect_a_run_without_it(self):
        """A paired store sitting in `~/.config/skillsync/identity` of a (fake) HOME: a test process (which imports the helpers) and the
        CLI with an isolated config see no pairing, and the store stays untouched."""
        home = self.tmp / "home"
        paired = home / ".config" / "skillsync" / identity.DIRECTORY_NAME
        _pairing, secret = identity.IdentityStore(paired).add_pairing()
        before = (paired / identity.PAIRINGS_FILE).read_bytes()
        env = {key: value for key, value in os.environ.items() if key not in ("SKILLSYNC_CONFIG", "SKILLSYNC_FORBID_REAL_CONFIG")}
        env.update({"HOME": str(home), "USERPROFILE": str(home), "PYTHONPATH": os.pathsep.join([str(ROOT), str(HERE)])})
        code = ("import sys, layers_helpers\nfrom skillsync_workflow.dashboard import identity\n"
                "store = identity.default_store()\n"
                "raise SystemExit(0 if store.state().count == 0 and store.verify(sys.argv[1]) is None else 7)")
        result = subprocess.run([sys.executable, "-c", code, secret], env=env, cwd=str(self.tmp), capture_output=True, text=True,
                                timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        env["SKILLSYNC_CONFIG"] = str(self.tmp / "machine" / "config.yaml")
        shown = subprocess.run([sys.executable, str(CLI), "identity", "show", "--json"], env=env, cwd=str(self.tmp),
                               capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
        self.assertEqual(shown.returncode, 0, shown.stderr)
        self.assertEqual(json.loads(shown.stdout)["count"], 0)
        self.assertEqual((paired / identity.PAIRINGS_FILE).read_bytes(), before)


class Cli(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="skillsync-identity-cli-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.config = self.tmp / "machine" / "config.yaml"
        self.env = {key: value for key, value in os.environ.items() if key != "SKILLSYNC_FORBID_REAL_CONFIG"}
        self.env.update({"SKILLSYNC_CONFIG": str(self.config), "PYTHONUTF8": "1", "SKILLSYNC_NO_COMPLETION": "1"})
        self.dir = self.tmp / "machine" / identity.DIRECTORY_NAME

    def cli(self, *args, env=None):
        return subprocess.run([sys.executable, str(CLI), "identity", *args], env=env or self.env, cwd=str(self.tmp),
                              capture_output=True, text=True, encoding="utf-8", timeout=60, stdin=subprocess.DEVNULL)

    def pair(self):
        return identity.IdentityStore(self.dir).add_pairing()

    def assert_no_secret(self, result, secret):
        digest = hashlib.sha256(secret.encode("ascii")).hexdigest()
        for text in (result.stdout, result.stderr):
            self.assertNotIn(secret, text)
            self.assertNotIn(digest, text)
            self.assertNotIn(digest[:16], text)

    def test_show_of_an_unpaired_machine(self):
        result = self.cli("show", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual((report["status"], report["state"], report["count"], report["pairings"]), ("PASS", "unpaired", 0, []))
        self.assertFalse(self.dir.exists(), "show creates nothing")

    def test_show_lists_pairings_without_secrets_or_digests(self):
        pairing, secret = self.pair()
        result = self.cli("show", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual((report["state"], report["count"]), ("paired", 1))
        self.assertEqual(report["pairings"][0]["id"], pairing.id)
        self.assertEqual(sorted(report["pairings"][0]), ["id", "lastUsed", "paired", "sessions"])   # A2b: the number of identity sessions
        self.assertEqual((report["pairings"][0]["sessions"], report["sessions"]), (0, 0))
        self.assert_no_secret(result, secret)
        text = self.cli("show")
        self.assertEqual(text.returncode, 0, text.stderr)
        self.assertIn(pairing.id, text.stdout)
        self.assert_no_secret(text, secret)

    def test_unpair_removes_everything_without_a_terminal(self):
        _one, secret = self.pair()
        self.pair()
        result = self.cli("unpair", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual((report["status"], report["removed"]), ("PASS", 2))
        self.assert_no_secret(result, secret)
        self.assertEqual(json.loads(self.cli("show", "--json").stdout)["count"], 0)
        again = self.cli("unpair")
        self.assertEqual(again.returncode, 0, again.stderr)

    @unittest.skipUnless(POSIX, "mode bits")
    def test_an_unsafe_store_is_blocked_and_shows_no_pairing(self):
        _pairing, secret = self.pair()
        os.chmod(self.dir / identity.PAIRINGS_FILE, 0o644)
        result = self.cli("show", "--json")
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual((report["status"], report["state"], report["count"], report["pairings"]), ("BLOCKED", "unsafe", 0, []))
        self.assert_no_secret(result, secret)
        text = self.cli("show")
        self.assertEqual(text.returncode, 2)
        self.assertIn("BLOCKED", text.stderr)

    @unittest.skipUnless(POSIX, "symlinks")
    def test_unpair_refuses_a_symlinked_store(self):
        self.pair()
        real = self.tmp / "elsewhere"
        os.rename(self.dir, real)
        os.symlink(real, self.dir)
        result = self.cli("unpair", "--json")
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)["status"], "BLOCKED")
        self.assertTrue((real / identity.PAIRINGS_FILE).exists())

    def test_the_real_config_guard_blocks_the_commands(self):
        env = {key: value for key, value in self.env.items() if key != "SKILLSYNC_CONFIG"}
        env["SKILLSYNC_FORBID_REAL_CONFIG"] = "1"
        for command in ("show", "unpair"):
            with self.subTest(command=command):
                result = self.cli(command, "--json", env=env)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertEqual(json.loads(result.stdout)["status"], "BLOCKED")

    def test_help_names_the_exit_codes(self):
        for command in ("show", "unpair"):
            with self.subTest(command=command):
                result = self.cli(command, "--help")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("Exit codes:", result.stdout)


if __name__ == "__main__":
    unittest.main()
