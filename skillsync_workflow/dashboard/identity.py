"""The identity of the owner of this computer (CORE-NOPASS): the machine-level store and `skillsync identity show|unpair|pair`.

A browser paired once in a terminal holds an owner credential (a random secret of 256 bits). The store keeps only its SHA-256 digest, the
time of the pairing and the time of the last use; the secret is returned once, by `IdentityStore.add_pairing`, and never written. The
store is one directory per machine beside the machine config (`default_directory`: `<directory of the machine config>/identity`, so
`SKILLSYNC_CONFIG` and `SKILLSYNC_FORBID_REAL_CONFIG` isolate it like the config itself); every caller may pass another directory.

Files (the directory is private like the session directory of the status page: 0700, owned by the user, not a symlink, an inheriting
user-only ACL on Windows; it ignores itself in git):

    identity/pairings.json     0600  {"v": 1, "pairings": [{"id", "digest", "paired", "lastUsed"}]}
    identity/pair-tokens.json  0600  {"v": 1, "tokens": [{"digest", "expires", "server"}]}  pending one-time tokens of `identity pair`
    identity/audit.jsonl       0600  pairings and refused pairing tokens (`proto_engine.link_audit_append`; never a token or a digest)
    identity/enabled           0600  {"v": 1}: the owner identity is turned on although nothing is paired yet (`identity pair` writes it
                                     before the first pairing; a status page started afterwards holds [::1], see below)
    identity/sessions/         0700  the identity sessions of the status pages (`dashboard_sessions.IdentitySessionStore`)
    identity/.lock                   the file lock of every write (`locks.FileLock`)
    identity/.gitignore              `*`

Pairing (`skillsync identity pair`, a terminal only): a one-time token valid `PAIR_TTL` seconds, bound to the `serverId` of one running
status page, is printed as `http://skillsync.localhost:<port>/_identity/pair#t=<token>`; the page (`dashboard_http`) takes it once, in the
context `local` only, and sets the owner credential (cookie `CREDENTIAL_COOKIE`, `Path=/_identity/`).

Reads fail closed: a directory or file that is missing is "unpaired"; one that is a symlink (or a Windows junction), a hard link, not a
regular file, owned by another user, open to the group or to others (on Windows: an access list not known to be private, an unknown
answer included) is "unsafe"; one that cannot be parsed or has a shape the store never writes (a time outside 0..`MAX_TIME` too) is
"damaged". Unsafe and damaged stores give no identity and refuse new pairings; `unpair` (the safe direction) removes the pairings file of
a damaged store or of one with wide permissions, also when the lock file cannot be opened, but never works through a symlinked, junction
or foreign directory. macOS extended ACLs are not examined (the mode bits are). Writes are atomic (temporary file, fsync, rename) and happen under the file lock. The last use is written at most
once per `USE_WRITE_INTERVAL` per pairing (also across processes: the time in the file counts).

[::1] (step A2b): a browser opens `skillsync.localhost` on [::1] first, so a status page gives an identity only while it holds [::1] on the
ports of all its sockets itself. It takes [::1] at its start, and only on a machine where the identity is turned on (`active`: a pairing,
or the `enabled` marker of `identity pair`); without it nothing changes. `identity pair` issues a token only for a status page whose state
file says it holds [::1]; the very first `pair` turns the identity on and asks for a restart of the status page (the chicken and the egg:
an unpaired page does not hold [::1]).

`unpair` removes every pairing, every pending token, the `enabled` marker, the sign-out key and the identity sessions at once; it has
no per-pairing variant on purpose. The identity sessions themselves are written by `dashboard_sessions` (`directory`, `lock`, `ensure` are shared).
"""
from __future__ import annotations

import errno
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import stat
import sys
import threading
import time
from collections import namedtuple
from datetime import datetime, timezone
from pathlib import Path

from .. import i18n, machine_config
from .. import prototype_server as proto_engine
from ..locks import FileLock, LockTimeout, LockUnavailable, retry_transient
from ..oserrors import describe
from ..security import winacl

SCHEMA = 1                      # the schema of the JSON reports of the CLI
FILE_VERSION = 1                # the field `v` of the pairings file
DIRECTORY_NAME = 'identity'
PAIRINGS_FILE = 'pairings.json'
LOCK_FILE = '.lock'
MAX_PAIRINGS = 16               # browsers (profiles) paired at once; one more is refused until `unpair`
MAX_FILE_BYTES = 64 * 1024
USE_WRITE_INTERVAL = 60.0       # seconds: the last use of a pairing is written at most this often
TOKENS_FILE = 'pair-tokens.json'
ENABLED_FILE = 'enabled'        # the identity is turned on before the first pairing (`identity pair`); `unpair` removes it
SESSIONS_DIR = 'sessions'       # `dashboard_sessions.IDENTITY_SESSIONS_DIR`
LOGOUT_KEY_FILE = 'logout-key'  # the key of the signed-out marker of the browser (`logged_out_marker`); `unpair` removes it
_LOGOUT_LABEL = b'skillsync identity signed out v1'
_LOGOUT_KEY_RE = re.compile(rb'[0-9a-f]{64}')
_MARKER_RE = re.compile(r'[0-9a-f]{64}')
SESSION_MAX_AGE = 12 * 3600     # `dashboard_sessions.IDENTITY_MAX`: a session file older than this opens nothing (it is not counted)
PAIR_TTL = 120.0                # seconds a pairing token of `skillsync identity pair` is valid
MAX_PENDING_TOKENS = 8
PAIR_MAX_FAILURES = 5           # wrong tokens a status page takes within `PAIR_FAILURE_WINDOW` before it refuses every pairing for the rest of it
PAIR_FAILURE_WINDOW = 600.0
PAIR_PATH = '/_identity/pair'
SESSION_PATH = '/_identity/session'
CREDENTIAL_COOKIE = 'skillsync_owner'
CREDENTIAL_PATH = '/_identity/'
CREDENTIAL_MAX_AGE = 400 * 86400   # the longest life a browser gives a cookie
SECRET_BYTES = 32
LOCK_TIMEOUT = 5.0
# why the lock file cannot be opened and never will be until someone repairs the store (`unpair` then removes without the lock)
_LASTING_LOCK_ERRORS = frozenset((errno.ELOOP, errno.EISDIR, errno.EROFS, errno.EACCES, errno.EPERM))
MAX_TIME = 32503680000.0        # 3000-01-01 UTC: a later time (or a huge number) is a damaged store, never an error of `show`
_REPARSE_POINT = 0x400          # FILE_ATTRIBUTE_REPARSE_POINT: a Windows junction is a link like a symlink

_SECRET_RE = re.compile(r'[A-Za-z0-9_-]{43}')
_ID_RE = re.compile(r'[0-9a-f]{12}')
_DIGEST_RE = re.compile(r'[0-9a-f]{64}')
_FILE_KEYS = frozenset(('v', 'pairings'))
_PAIRING_KEYS = frozenset(('id', 'digest', 'paired', 'lastUsed'))
_TOKENS_KEYS = frozenset(('v', 'tokens'))
_TOKEN_KEYS = frozenset(('digest', 'expires', 'server'))
_SERVER_RE = re.compile(r'[0-9a-f]{16}')    # `serverId` of a status page (`dashboard_token.new_server_id`)
_POSIX = os.name != 'nt'
_WINDOWS = os.name == 'nt'      # test seam of the access-list check (pathlib breaks under a patched `os.name`)
_NOFOLLOW = getattr(os, 'O_NOFOLLOW', 0)

Pairing = namedtuple('Pairing', ('id', 'paired', 'last_used'))   # what a caller may show: no digest, no secret
_Entry = namedtuple('_Entry', ('id', 'digest', 'paired', 'last_used'))
_Token = namedtuple('_Token', ('digest', 'expires', 'server'))


class IdentityError(Exception):
    """A refused change of the store; `code` is stable, the message names paths, never a secret or a digest."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


class StoreState(namedtuple('StoreState', ('status', 'pairings', 'problem'))):
    """`status`: `unpaired`, `paired`, `unsafe` or `damaged`; `pairings`: a tuple of `Pairing` (empty unless paired); `problem`: why the
    store is unsafe or damaged (None otherwise)."""

    @property
    def count(self):
        return len(self.pairings)

    @property
    def usable(self):
        return self.status in ('unpaired', 'paired')


def default_directory():
    """The identity directory of this machine: beside the machine config. Raises RuntimeError under `SKILLSYNC_FORBID_REAL_CONFIG`
    without `SKILLSYNC_CONFIG` (a test run never reaches the real one)."""
    return Path(os.path.abspath(machine_config.config_path())).parent / DIRECTORY_NAME


def default_store(clock=None):
    return IdentityStore(default_directory(), clock=clock)


def _acl_is_wide(path):
    """Windows: True unless the access list of `path` is known to let only the user, SYSTEM and the administrators in. Stricter than the
    other private files of the package: an unknown answer (`is_owner_only` None) counts as wide, so the store fails closed. Other systems:
    False (the mode bits are checked instead)."""
    if not _WINDOWS:
        return False
    return winacl.is_owner_only(os.fspath(path)) is not True


def _is_junction(path):
    """True for a Windows junction (or another reparse point) at `path`; `lstat` does not report it as a symlink."""
    isjunction = getattr(os.path, 'isjunction', None)
    try:
        if isjunction is not None and isjunction(path):
            return True
        return bool(getattr(os.lstat(path), 'st_file_attributes', 0) & _REPARSE_POINT)
    except OSError:
        return False


def _digest(secret):
    return hashlib.sha256(secret.encode('ascii')).hexdigest()


def _time_ok(value, optional=False):
    """A time of the file: a number from 0 to `MAX_TIME` (a huge integer is compared, never converted: no OverflowError)."""
    if value is None:
        return optional
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    if isinstance(value, float) and not math.isfinite(value):
        return False
    return 0 <= value <= MAX_TIME


def _parse(data):
    """The entries of a pairings record of the exact shape, else None (damaged)."""
    if not isinstance(data, dict) or set(data) != _FILE_KEYS or isinstance(data['v'], bool) or data['v'] != FILE_VERSION:
        return None
    items = data['pairings']
    if not isinstance(items, list) or len(items) > MAX_PAIRINGS:
        return None
    entries, ids, digests = [], set(), set()
    for item in items:
        if not isinstance(item, dict) or set(item) != _PAIRING_KEYS:
            return None
        pairing_id, digest = item['id'], item['digest']
        if not isinstance(pairing_id, str) or not _ID_RE.fullmatch(pairing_id) or pairing_id in ids:
            return None
        if not isinstance(digest, str) or not _DIGEST_RE.fullmatch(digest) or digest in digests:
            return None
        if not _time_ok(item['paired']) or not _time_ok(item['lastUsed'], optional=True):
            return None
        ids.add(pairing_id)
        digests.add(digest)
        entries.append(_Entry(pairing_id, digest, float(item['paired']),
                              None if item['lastUsed'] is None else float(item['lastUsed'])))
    return entries


def _parse_tokens(data):
    """The `_Token`s of a tokens record of the exact shape, else None (damaged)."""
    if not isinstance(data, dict) or set(data) != _TOKENS_KEYS or isinstance(data['v'], bool) or data['v'] != FILE_VERSION:
        return None
    items = data['tokens']
    if not isinstance(items, list) or len(items) > MAX_PENDING_TOKENS:
        return None
    tokens, digests = [], set()
    for item in items:
        if not isinstance(item, dict) or set(item) != _TOKEN_KEYS:
            return None
        digest, server = item['digest'], item['server']
        if not isinstance(digest, str) or not _DIGEST_RE.fullmatch(digest) or digest in digests:
            return None
        if not isinstance(server, str) or not _SERVER_RE.fullmatch(server) or not _time_ok(item['expires']):
            return None
        digests.add(digest)
        tokens.append(_Token(digest, float(item['expires']), server))
    return tokens


def _token_record(tokens):
    return {'v': FILE_VERSION, 'tokens': [{'digest': item.digest, 'expires': item.expires, 'server': item.server} for item in tokens]}


def _record(entries):
    return {'v': FILE_VERSION, 'pairings': [{'id': entry.id, 'digest': entry.digest, 'paired': entry.paired, 'lastUsed': entry.last_used}
                                            for entry in entries]}


def _public(entry):
    return Pairing(entry.id, entry.paired, entry.last_used)


class IdentityStore(object):
    """The pairings of the owner on this machine, in `directory` (see the module text)."""

    def __init__(self, directory, clock=None, use_interval=USE_WRITE_INTERVAL):
        self.directory = os.path.abspath(os.fspath(directory))
        self.path = os.path.join(self.directory, PAIRINGS_FILE)
        self.lock_path = os.path.join(self.directory, LOCK_FILE)
        self.tokens_path = os.path.join(self.directory, TOKENS_FILE)
        self.enabled_path = os.path.join(self.directory, ENABLED_FILE)
        self.sessions_path = os.path.join(self.directory, SESSIONS_DIR)
        self.logout_key_path = os.path.join(self.directory, LOGOUT_KEY_FILE)
        self.clock = clock or time.time
        self.use_interval = float(use_interval)
        self._written = {}               # pairing id -> the last use this object wrote or saw in the file (the throttle in memory)
        self._memory_lock = threading.Lock()

    # -- the directory --

    def problem(self):
        """None for a usable directory, `'missing'`, or a short description of what is wrong with it."""
        problem = proto_engine.link_directory_problem(self.directory)
        if problem is None and _is_junction(self.directory):
            return 'is a junction'
        if problem is None and _acl_is_wide(self.directory):
            return 'lets other accounts in (Windows access list)'
        return problem

    def ensure(self):
        """Create the directory when absent (private, ignored by git); raises `IdentityError` when it is not private."""
        problem = proto_engine.link_prepare_run_dir(self.directory)
        if problem is None:
            problem = self.problem()
        if problem is not None:
            raise IdentityError('store-unsafe', self._unsafe_text('the directory ' + problem))

    def lock(self):
        """The file lock of every write of the store (the directory must exist and be private)."""
        return FileLock(self.lock_path, LOCK_TIMEOUT, mode=0o600)

    def _unsafe_text(self, problem, damaged=False):
        """The reason of a refusal: what is wrong (`problem`, a phrase about the directory or the file) and how to recover."""
        fix = ('run `skillsync identity unpair`, then pair again' if damaged else
               'make it private again (directory 700, file 600, owned by you, no links) or remove the directory, then pair again')
        return 'the identity store %s is not used (%s): no identity is given until it is fixed; %s' % (self.directory, problem, fix)

    # -- reading --

    def _read_private(self, path, label):
        """`(status, value)` of one private file of the store: `('missing', None)`, `('unsafe', problem)`, `('damaged', problem)` or
        `('ok', bytes)`. `label` names the file in a problem ("the pairings file")."""
        problem = self.problem()
        if problem == 'missing':
            return 'missing', None
        if problem is not None:
            return 'unsafe', 'the directory %s' % problem
        try:
            info = os.lstat(path)   # no O_NOFOLLOW on Windows: the link is refused before the open
        except FileNotFoundError:
            return 'missing', None
        except OSError as error:
            return 'unsafe', '%s cannot be examined (%s)' % (label, describe(error))
        if stat.S_ISLNK(info.st_mode):
            return 'unsafe', '%s is a symlink' % label
        if not stat.S_ISREG(info.st_mode):
            return 'unsafe', '%s is not a regular file' % label
        try:
            # O_NONBLOCK: a FIFO planted under the name must not hang the caller (it is refused as no regular file)
            descriptor = retry_transient(lambda: os.open(path, os.O_RDONLY | _NOFOLLOW | getattr(os, 'O_NONBLOCK', 0)
                                                         | getattr(os, 'O_BINARY', 0)))
        except FileNotFoundError:
            return 'missing', None
        except OSError as error:
            if error.errno == errno.ELOOP:
                return 'unsafe', '%s is a symlink' % label
            return 'unsafe', '%s cannot be opened (%s)' % (label, describe(error))
        try:
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode):
                return 'unsafe', '%s is not a regular file' % label
            if _POSIX:
                if info.st_uid != os.geteuid():
                    return 'unsafe', '%s is owned by another user' % label
                if info.st_mode & 0o077:
                    return 'unsafe', '%s has mode %03o instead of 600' % (label, stat.S_IMODE(info.st_mode))
                if info.st_nlink != 1:
                    return 'unsafe', '%s has more than one name (a hard link)' % label
            if _acl_is_wide(path):
                return 'unsafe', '%s lets other accounts in (Windows access list)' % label
            if info.st_size > MAX_FILE_BYTES:
                return 'damaged', '%s is larger than %d bytes' % (label, MAX_FILE_BYTES)
            raw = os.read(descriptor, MAX_FILE_BYTES + 1)
        except OSError as error:
            return 'unsafe', '%s cannot be read (%s)' % (label, describe(error))
        finally:
            os.close(descriptor)
        if len(raw) > MAX_FILE_BYTES:
            return 'damaged', '%s is larger than %d bytes' % (label, MAX_FILE_BYTES)
        return 'ok', raw

    def _load(self):
        """`(status, entries, problem)`: `entries` is a list only for `paired`/`unpaired`."""
        status, value = self._read_private(self.path, 'the pairings file')
        if status == 'missing':
            return 'unpaired', [], None
        if status != 'ok':
            return status, None, value
        try:
            entries = _parse(proto_engine.strict_json_loads(value.decode('utf-8')))
        except (ValueError, UnicodeDecodeError, RecursionError):
            entries = None
        if entries is None:
            return 'damaged', None, 'the pairings file is damaged'
        return ('paired' if entries else 'unpaired'), entries, None

    def state(self):
        """The `StoreState` of the store now (fails closed; never raises)."""
        status, entries, problem = self._load()
        pairings = tuple(_public(entry) for entry in entries) if entries is not None else ()
        return StoreState(status, pairings, problem)

    def count(self):
        """The number of usable pairings (0 for an unsafe or damaged store)."""
        return self.state().count

    def active(self):
        """Is the owner identity turned on on this machine: a pairing, or the `enabled` marker of `identity pair` (an unsafe or damaged store
        is not: it gives no identity anyway)? A status page holds [::1] only then; never raises."""
        if self.state().status == 'paired':
            return True
        return self._read_private(self.enabled_path, 'the enabled marker')[0] == 'ok'

    def enable(self):
        """Turn the identity on before the first pairing (`identity pair`, a terminal only): the `enabled` marker. Raises `IdentityError`
        for an unsafe or damaged store or a write that fails."""
        self.ensure()
        try:
            with self.lock():
                status, _entries, problem = self._load()
                if status in ('unsafe', 'damaged'):
                    raise IdentityError('store-' + status, self._unsafe_text(problem, damaged=status == 'damaged'))
                proto_engine._link_write_private(self.enabled_path, b'{"v": 1}\n')
        except (LockTimeout, LockUnavailable) as error:
            raise IdentityError('store-locked', 'the identity store %s cannot be locked (%s)' % (self.directory, error.message)) from None
        except OSError as error:
            raise IdentityError('store-write', 'the identity store %s cannot be written (%s)' % (self.directory, describe(error))) from None

    # -- the signed-out marker of a browser (A2b) --

    def _logout_key(self, create):
        """The key of the signed-out marker (64 hex digits, a private file of the store), None when there is none (or it is unsafe or damaged
        and `create` is False). `create`: write a new one when it is missing or damaged; raises `IdentityError`, `LockTimeout`,
        `LockUnavailable` or `OSError` when that fails."""
        def read():
            status, value = self._read_private(self.logout_key_path, 'the sign-out key')
            if status == 'ok':
                key = value.strip()
                return ('ok', key) if _LOGOUT_KEY_RE.fullmatch(key) else ('damaged', None)
            return status, None
        status, key = read()
        if status == 'ok' or not create or status == 'unsafe':
            return key
        self.ensure()
        with self.lock():
            status, key = read()
            if status == 'ok' or status == 'unsafe':
                return key
            key = secrets.token_hex(32).encode('ascii')
            proto_engine._link_write_private(self.logout_key_path, key + b'\n')
        return key

    @staticmethod
    def _marker_of(key):
        return hmac.new(key, _LOGOUT_LABEL, hashlib.sha256).hexdigest()

    def logged_out_marker(self):
        """The value of the signed-out cookie of a browser (a MAC under the key of this store: a script of another origin of the same host
        name, which can set a cookie there, cannot make one that counts), None when the key cannot be had. Never raises."""
        try:
            key = self._logout_key(create=True)
        except (IdentityError, LockTimeout, LockUnavailable, OSError):
            return None
        return self._marker_of(key) if key is not None else None

    def logged_out_marker_ok(self, value):
        """Is `value` a signed-out marker made by this store (`logged_out_marker`)? A forged or malformed value, or no key: False. Never
        raises."""
        if not isinstance(value, str) or not _MARKER_RE.fullmatch(value):
            return False
        key = self._logout_key(create=False)
        return key is not None and hmac.compare_digest(self._marker_of(key), value)

    def session_counts(self):
        """`{pairing id: number of identity session files}` of the pairings that exist now, sessions younger than `SESSION_MAX_AGE` only
        (a file of a stopped status page counts until it expires: the number is an upper bound). Never raises; {} for an unusable store."""
        state = self.state()
        if state.status != 'paired':
            return {}
        from . import sessions as dashboard_sessions   # only `show` and the status page count them
        files = dashboard_sessions.IdentitySessionFiles(self.sessions_path)
        counts = {item.id: 0 for item in state.pairings}
        problem = files.problem()
        if problem is not None:
            return counts if problem == 'missing' else {}
        now = float(self.clock())
        try:
            records = files.records()
        except (OSError, proto_engine.SessionFilesError):
            return {}
        for _digest, record in records:
            if record is not None and record['pairing'] in counts and 0 <= now - record['created'] <= SESSION_MAX_AGE:
                counts[record['pairing']] += 1
        return counts

    def verify(self, secret):
        """The `Pairing` whose credential is `secret`, else None (a malformed secret, no pairing, an unsafe or damaged store)."""
        if not isinstance(secret, str) or not _SECRET_RE.fullmatch(secret):
            return None
        status, entries, _problem = self._load()
        if status != 'paired':
            return None
        digest = _digest(secret)
        found = None
        for entry in entries:   # every digest is compared (no early exit)
            if hmac.compare_digest(entry.digest, digest) and found is None:
                found = entry
        return _public(found) if found is not None else None

    # -- writing --

    def _write(self, entries):
        data = (json.dumps(_record(entries), ensure_ascii=True, sort_keys=True) + '\n').encode('ascii')
        proto_engine._link_write_private(self.path, data)

    def add_pairing(self):
        """`(Pairing, secret)`: a new pairing; the secret exists only in the return value. Raises `IdentityError` for an unsafe or damaged
        store, too many pairings, or a lock or write failure."""
        self.ensure()
        secret = secrets.token_urlsafe(SECRET_BYTES)
        try:
            with self.lock():
                status, entries, problem = self._load()
                if status in ('unsafe', 'damaged'):
                    raise IdentityError('store-' + status, self._unsafe_text(problem, damaged=status == 'damaged'))
                if len(entries) >= MAX_PAIRINGS:
                    raise IdentityError('too-many-pairings', 'this computer has %d paired browsers already (the limit); run '
                                        '`skillsync identity unpair` first' % len(entries))
                taken = {entry.id for entry in entries}
                pairing_id = secrets.token_hex(6)
                while pairing_id in taken:
                    pairing_id = secrets.token_hex(6)
                entry = _Entry(pairing_id, _digest(secret), float(self.clock()), None)
                self._write(entries + [entry])
        except (LockTimeout, LockUnavailable) as error:
            raise IdentityError('store-locked', 'the identity store %s cannot be locked (%s)' % (self.directory, error.message)) from None
        except OSError as error:
            raise IdentityError('store-write', 'the identity store %s cannot be written (%s)' % (self.directory, describe(error))) from None
        return _public(entry), secret

    def record_use(self, pairing_id):
        """Write the time of a use of `pairing_id`, at most once per `use_interval`; True when written. Best effort: a busy lock, an
        unsafe store or a failed write is False and never an error (the identity itself does not depend on it)."""
        now = float(self.clock())
        with self._memory_lock:
            seen = self._written.get(pairing_id)
        if seen is not None and now - seen < self.use_interval:
            return False
        status, entries, _problem = self._load()
        entry = next((item for item in entries or () if item.id == pairing_id), None) if status == 'paired' else None
        if entry is None:
            return False
        if entry.last_used is not None and now - entry.last_used < self.use_interval:
            self._remember(pairing_id, entry.last_used)
            return False
        try:
            with self.lock():
                status, entries, _problem = self._load()   # again under the lock: an `unpair` or another writer may have come first
                if status != 'paired':
                    return False
                index = next((number for number, item in enumerate(entries) if item.id == pairing_id), None)
                if index is None:
                    return False
                current = entries[index]
                if current.last_used is not None and now - current.last_used < self.use_interval:
                    self._remember(pairing_id, current.last_used)
                    return False
                entries[index] = current._replace(last_used=now)
                self._write(entries)
        except (LockTimeout, LockUnavailable, OSError):
            return False
        self._remember(pairing_id, now)
        return True

    def _remember(self, pairing_id, when):
        with self._memory_lock:
            self._written[pairing_id] = when

    def use(self, secret):
        """`verify` plus `record_use`: the `Pairing` of `secret` (its last use as before this call), else None."""
        pairing = self.verify(secret)
        if pairing is not None:
            self.record_use(pairing.id)
        return pairing

    # -- the one-time pairing tokens (`skillsync identity pair`) --

    def _load_tokens(self):
        """`(status, tokens, problem)`: `tokens` is a list of `_Token` for `ok`; a missing file is `ok` with none."""
        status, value = self._read_private(self.tokens_path, 'the pairing tokens file')
        if status == 'missing':
            return 'ok', [], None
        if status != 'ok':
            return status, None, value
        try:
            tokens = _parse_tokens(proto_engine.strict_json_loads(value.decode('utf-8')))
        except (ValueError, UnicodeDecodeError, RecursionError):
            tokens = None
        if tokens is None:
            return 'damaged', None, 'the pairing tokens file is damaged'
        return 'ok', tokens, None

    def _write_tokens(self, tokens):
        data = (json.dumps(_token_record(tokens), ensure_ascii=True, sort_keys=True) + '\n').encode('ascii')
        proto_engine._link_write_private(self.tokens_path, data)

    def issue_pair_token(self, server_id, ttl=PAIR_TTL):
        """`(token, expires)`: a one-time pairing token for the status page with the id `server_id`, valid `ttl` seconds (at most
        `PAIR_TTL`). Only its digest is written. Raises `IdentityError` for an unsafe or damaged store, too many pending tokens or a lock
        or write failure. A damaged tokens file (never the pairings file) is replaced: it only held tokens nobody can use any more."""
        if not isinstance(server_id, str) or not _SERVER_RE.fullmatch(server_id):
            raise IdentityError('server-unknown', 'the status page has no server id')
        self.ensure()
        now = float(self.clock())
        token = secrets.token_urlsafe(SECRET_BYTES)
        try:
            with self.lock():
                status, _entries, problem = self._load()
                if status in ('unsafe', 'damaged'):
                    raise IdentityError('store-' + status, self._unsafe_text(problem, damaged=status == 'damaged'))
                status, tokens, problem = self._load_tokens()
                if status == 'unsafe':
                    raise IdentityError('store-unsafe', self._unsafe_text(problem))
                tokens = [item for item in tokens or () if now <= item.expires <= now + PAIR_TTL]   # the expired ones go
                if len(tokens) >= MAX_PENDING_TOKENS:
                    raise IdentityError('too-many-tokens', 'there are %d unused pairing tokens already; wait %d seconds until they expire'
                                        % (len(tokens), int(PAIR_TTL)))
                expires = now + min(float(ttl), PAIR_TTL)   # never rounded up: a token is never valid longer than `PAIR_TTL`
                tokens.append(_Token(_digest(token), expires, server_id))
                self._write_tokens(tokens)
        except (LockTimeout, LockUnavailable) as error:
            raise IdentityError('store-locked', 'the identity store %s cannot be locked (%s)' % (self.directory, error.message)) from None
        except OSError as error:
            raise IdentityError('store-write', 'the identity store %s cannot be written (%s)' % (self.directory, describe(error))) from None
        return token, expires

    def consume_pair_token(self, token, server_id):
        """True when `token` is a pending token of the server `server_id` (it is used up now, exactly once: under the file lock). A token
        of another server stays (not used up); an expired one is removed. False for anything wrong; raises `IdentityError` only when the
        store cannot be locked or written (the token may then still be there)."""
        if not isinstance(token, str) or not _SECRET_RE.fullmatch(token) or not isinstance(server_id, str):
            return False
        if self.problem() is not None:
            return False
        now = float(self.clock())
        digest = _digest(token)
        try:
            with self.lock():
                status, tokens, _problem = self._load_tokens()
                if status != 'ok' or not tokens:
                    return False
                found = None
                for item in tokens:   # every digest is compared (no early exit)
                    if hmac.compare_digest(item.digest, digest) and found is None:
                        found = item
                if found is None or not hmac.compare_digest(found.server, server_id):
                    return False
                kept = [item for item in tokens if item is not found and now <= item.expires <= now + PAIR_TTL]
                self._write_tokens(kept)
                return now <= found.expires <= now + PAIR_TTL
        except (LockTimeout, LockUnavailable) as error:
            raise IdentityError('store-locked', 'the identity store %s cannot be locked (%s)' % (self.directory, error.message)) from None
        except OSError as error:
            raise IdentityError('store-write', 'the identity store %s cannot be written (%s)' % (self.directory, describe(error))) from None

    def audit(self, event, **fields):
        """One line of `audit.jsonl` in the identity directory (0600, under its own lock): the time, `event` and `fields`; never a token, a
        credential or a digest. False when it cannot be written (the caller logs it; the event itself happened)."""
        record = {'at': proto_engine.format_at(proto_engine.clock_ms(self.clock)), 'event': event}
        record.update(fields)
        try:
            proto_engine.link_audit_append(self.directory, record, LOCK_TIMEOUT)
        except (OSError, proto_engine.PrototypeServerError):
            return False
        return True

    def unpair(self):
        """Remove every pairing; returns how many were removed (an unreadable pairings file counts as one). Never follows a symlinked
        directory and never touches a directory of another user (`IdentityError`); a damaged file or one with wide permissions in our own
        directory is removed. A missing store is left missing."""
        try:
            info = os.lstat(self.directory)
        except FileNotFoundError:
            return 0
        except OSError as error:
            raise IdentityError('store-unsafe', self._unsafe_text('the directory cannot be examined (%s)' % describe(error))) from None
        if stat.S_ISLNK(info.st_mode) or _is_junction(self.directory):
            raise IdentityError('store-unsafe', self._unsafe_text('the directory is a symlink or a junction'))
        if not stat.S_ISDIR(info.st_mode):
            raise IdentityError('store-unsafe', self._unsafe_text('the path is not a directory'))
        if _POSIX and info.st_uid != os.geteuid():
            raise IdentityError('store-unsafe', self._unsafe_text('the directory is owned by another user'))
        try:
            with self.lock():
                return self._remove_pairings()
        except LockUnavailable:
            # no system locks here: nothing can write a pairing back either (every write needs the lock)
            return self._remove_pairings()
        except LockTimeout as error:
            raise IdentityError('store-locked', 'the identity store %s cannot be locked (%s); try again' % (self.directory, error.message)) from None
        except OSError as error:
            # a lasting reason (the lock name is a symlink or a directory, a read-only file system, no permission): no write can take
            # that lock either, so removing without it is safe, and `unpair` is the only way to cut a credential off. A passing one
            # (no free descriptors or memory) is refused: a writer holding the lock would put the removed pairings back.
            if error.errno not in _LASTING_LOCK_ERRORS:
                raise IdentityError('store-locked', 'the identity store %s cannot be locked (%s); try again'
                                    % (self.directory, describe(error))) from None
            return self._remove_pairings()

    def _remove_pairings(self):
        """Remove the pairings file, the pending pairing tokens (a token left would pair a browser again), the `enabled` marker, the
        sign-out key (a signed-out marker of a browser counts no more), the identity sessions and leftover temporary files of interrupted writes; never raises an `OSError`."""
        status, entries, _problem = self._load()
        self._remove_leftovers()
        for path in (self.tokens_path, self.enabled_path, self.logout_key_path):
            try:
                retry_transient(lambda path=path: os.unlink(path))
            except OSError:
                pass   # missing, or it cannot be removed: a token expires within `PAIR_TTL` anyway; the marker only keeps [::1] taken
        self._remove_sessions()
        try:
            info = os.lstat(self.path)
        except OSError:
            return 0
        empty = stat.S_ISREG(info.st_mode) and info.st_size == 0
        try:
            retry_transient(lambda: os.unlink(self.path))
        except FileNotFoundError:
            return 0
        except OSError as error:
            raise IdentityError('store-write', 'the pairings file %s cannot be removed (%s)' % (self.path, describe(error))) from None
        with self._memory_lock:
            self._written.clear()
        if status in ('paired', 'unpaired'):
            return len(entries)
        return 0 if empty else 1   # an unreadable file counts as one pairing (an empty one holds none)

    def _remove_sessions(self):
        """Remove the identity session directory and its files (best effort: every session ends anyway, its pairing is gone). Never
        follows a link: a symlinked or junction directory is only unlinked itself, entries are unlinked, never their targets."""
        try:
            info = os.lstat(self.sessions_path)
        except OSError:
            return
        if stat.S_ISLNK(info.st_mode) or _is_junction(self.sessions_path) or not stat.S_ISDIR(info.st_mode):
            try:
                os.unlink(self.sessions_path)
            except OSError:
                pass
            return
        try:
            names = os.listdir(self.sessions_path)
        except OSError:
            return
        for name in names:
            path = os.path.join(self.sessions_path, name)
            try:
                if stat.S_ISDIR(os.lstat(path).st_mode):
                    continue   # never written by the store: left for a person to look at
                retry_transient(lambda path=path: os.unlink(path))
            except OSError:
                pass
        try:
            os.rmdir(self.sessions_path)
        except OSError:
            pass

    def _remove_leftovers(self):
        """Remove `.pairings.json.<random>.tmp` files left by an interrupted write (best effort; a link is removed, never its target)."""
        prefixes = ('.%s.' % PAIRINGS_FILE, '.%s.' % TOKENS_FILE, '.%s.' % ENABLED_FILE, '.%s.' % LOGOUT_KEY_FILE)
        try:
            names = os.listdir(self.directory)
        except OSError:
            return
        for name in names:
            if name.startswith(prefixes) and name.endswith('.tmp'):
                try:
                    os.unlink(os.path.join(self.directory, name))
                except OSError:
                    pass


class PairLimiter(object):
    """The attempt limit of the pairing route of one status page: after `limit` wrong tokens within `window` seconds every pairing is
    refused until the window of the first of them is over (also with the right token, which is then not used up). A pairing resets it."""

    def __init__(self, limit=PAIR_MAX_FAILURES, window=PAIR_FAILURE_WINDOW, clock=None):
        self.limit, self.window = int(limit), float(window)
        self.clock = clock or time.monotonic
        self._failures = []
        self._noted = None        # when the last refusal of the locked state was audited
        self._suppressed = 0      # refusals of the locked state not audited since
        self._lock = threading.Lock()

    def _recent(self, now):
        self._failures = [moment for moment in self._failures if 0 <= now - moment < self.window]
        return self._failures

    def blocked(self):
        with self._lock:
            return len(self._recent(self.clock())) >= self.limit

    def fail(self):
        """Count a wrong token; True when this one reached the limit, None when the limit was reached already (not counted: a request that
        passed `blocked` before others filled the window is refused like a later one)."""
        with self._lock:
            now = self.clock()
            recent = self._recent(now)
            if len(recent) >= self.limit:
                return None
            recent.append(now)
            return len(recent) == self.limit

    def note_blocked(self):
        """A refusal while blocked: `(audit, suppressed)`. At most one audit line per `window` (a flood of refusals must not rotate the
        lines of the pairings out of the audit); `suppressed` counts the refusals not audited since the last line."""
        with self._lock:
            now = self.clock()
            if self._noted is not None and 0 <= now - self._noted < self.window:
                self._suppressed += 1
                return False, 0
            suppressed, self._noted, self._suppressed = self._suppressed, now, 0
            return True, suppressed

    def reset(self):
        with self._lock:
            self._failures = []
            self._noted, self._suppressed = None, 0


def pair_url(port):
    """The address `skillsync identity pair` prints (without the fragment): the identity name, never `localhost` or an IP."""
    return 'http://%s:%d%s' % (proto_engine.IDENTITY_HOST, int(port), PAIR_PATH)


# -- which identity mode is active and what weakens it (K7): the start of a status page and `skillsync doctor` --

def mode_notes(store, single_origin=False, trust_proxy=False, held=True, network=False):
    """`[(level, key, params)]` (`level`: `info` or `warning`; `key`: a catalog key `identity.mode.*`) of the owner identity for one start of a
    status page, or for this machine (the defaults, `doctor`). Empty on a machine where the identity is off (no pairing, no marker of
    `identity pair`): nothing changes there. An unsafe or damaged store is a warning. `single_origin` / `trust_proxy` turn the identity off;
    `held` False ([::1] not taken) adds no line here (the start has its own warning); `network`: a socket of the page listens beyond the
    loopback (information). Never raises."""
    state = store.state()
    if not state.usable:
        return [('warning', 'identity.mode.' + state.status, {'path': Path(store.directory).as_posix()})]
    if state.status != 'paired' and not store.active():
        return []
    if single_origin:
        return [('info', 'identity.mode.singleOrigin', {})]
    if trust_proxy:
        return [('info', 'identity.mode.proxy', {})]
    if not held:
        return []
    if state.status == 'paired':
        notes = [('info', 'identity.mode.paired', {'n': state.count})]
    else:
        notes = [('info', 'identity.mode.unpaired', {})]
    if network:
        notes.append(('info', 'identity.mode.network', {}))
    return notes


def _running_pages():
    """The running status pages of this version on this machine that carry the session routes (`dashboard_token`)."""
    return _pairable_servers(prune=False)


def identity_findings(language):
    """The owner identity lines of `skillsync doctor` (`doctor_findings`); `quality.doctor` reaches them through the `doctor` provider of
    the package `dashboard`, which `cli.register_providers` registers (`contrib`). Moved from `dashboard` in M3."""
    return doctor_findings(language)


def team_findings(language, manifest, layer_set, machine_path):
    """The team identity lines of `skillsync doctor` (`team_doctor.findings`): only for a project that asks for it in its manifest (B4).
    Reached through the same `doctor` provider as `identity_findings`, so `quality` imports no module of `dashboard`."""
    from . import team_doctor
    return team_doctor.findings(language, manifest, layer_set, machine_path)


def doctor_findings(lang, store=None, servers=None):
    """`[(level, path, reason)]` of `skillsync doctor`: the lines of `mode_notes` for this machine and, where the identity is on, what each
    running status page says in its state file: it does not hold [::1], it gives no identity, or it listens beyond the loopback. Nothing
    on a machine without the identity (no probe of any server there)."""
    if store is None:
        try:
            store = default_store()
        except RuntimeError:   # SKILLSYNC_FORBID_REAL_CONFIG without SKILLSYNC_CONFIG
            return []
    path = Path(store.directory).as_posix()
    notes = mode_notes(store)
    findings = [(level, path, i18n.t(lang, key, **params)) for level, key, params in notes]
    if not notes or not store.state().usable:
        return findings
    from .ports import is_loopback_bind
    for item in (servers or _running_pages)():
        port = item['port']
        if item.get('identityIpv6') is False:
            findings.append(('warning', path, i18n.t(lang, 'identity.mode.serverNoIpv6', port=port)))
        elif item.get('identityIpv6') is None:
            findings.append(('info', path, i18n.t(lang, 'identity.mode.serverOff', port=port)))
        elif isinstance(item.get('bind'), str) and item['bind'] and not is_loopback_bind(item['bind']):
            findings.append(('info', path, i18n.t(lang, 'identity.mode.serverNetwork', port=port)))
    return findings


# -- the CLI: `skillsync identity show|unpair|pair` (registered by `cli.py`) --

def _iso(value):
    if value is None:
        return None
    try:
        return datetime.fromtimestamp(value, timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')
    except (OverflowError, OSError, ValueError):   # unreachable for a parsed store (`MAX_TIME`); a report never crashes
        return None


def _blocked(code, reason, directory=None, state='unavailable'):
    return {'schema': SCHEMA, 'status': 'BLOCKED', 'state': state, 'count': 0, 'pairings': [], 'code': code, 'reason': reason,
            'directory': directory}


def _store_or_report():
    try:
        return default_store(), None
    except RuntimeError as error:   # SKILLSYNC_FORBID_REAL_CONFIG without SKILLSYNC_CONFIG
        return None, _blocked('config-forbidden', str(error))


def show_report(store=None):
    """The report of `skillsync identity show`: the pairings without secrets or digests, their last use and their identity sessions
    (`sessions`: files of sessions younger than 12 h, also of status pages that stopped, so an upper bound); BLOCKED for an unsafe or damaged
    store."""
    if store is None:
        store, blocked = _store_or_report()
        if blocked is not None:
            return blocked
    state = store.state()
    directory = Path(store.directory).as_posix()
    if not state.usable:
        return _blocked('store-' + state.status, store._unsafe_text(state.problem, damaged=state.status == 'damaged'), directory,
                        state.status)
    counts = store.session_counts()
    return {'schema': SCHEMA, 'status': 'PASS', 'state': state.status, 'count': state.count,
            'pairings': [{'id': item.id, 'paired': _iso(item.paired), 'lastUsed': _iso(item.last_used), 'sessions': counts.get(item.id, 0)}
                         for item in state.pairings],
            'sessions': sum(counts.values()), 'directory': directory}


def unpair_report(store=None):
    """The report of `skillsync identity unpair`: every pairing removed (no terminal needed: it only takes rights away)."""
    if store is None:
        store, blocked = _store_or_report()
        if blocked is not None:
            return blocked
    directory = Path(store.directory).as_posix()
    try:
        removed = store.unpair()
    except IdentityError as error:
        return _blocked(error.code, error.message, directory, 'unsafe' if error.code == 'store-unsafe' else 'unavailable')
    return {'schema': SCHEMA, 'status': 'PASS', 'state': 'unpaired', 'removed': removed, 'count': 0, 'pairings': [],
            'directory': directory}


# Windows retries a refused loopback connection for about 2 s before it says so: a shorter wait takes a free port for another program
PROBE_TIMEOUT = 5.0 if os.name == 'nt' else 1.0
# a connection to [::1] that fails with one of these finds nothing listening there (no IPv6, no listener): the browser then uses 127.0.0.1
_NOTHING_THERE = frozenset(filter(None, (getattr(errno, name, None) for name in
                                         ('ECONNREFUSED', 'EADDRNOTAVAIL', 'ENETUNREACH', 'EHOSTUNREACH', 'EAFNOSUPPORT', 'EPROTONOSUPPORT'))))


def probe_identity_host(address, port, timeout=PROBE_TIMEOUT):
    """What answers on `address:port` (a loopback literal) for `GET /healthz` with `Host: skillsync.localhost:<port>`: `('free', None)` when
    nothing listens there, `('answer', serverId)` for a status page of this version that accepts the name, `('other', None)` for anything
    else (another program, an earlier version that refuses the name, no answer in time). Never a name lookup: the system resolver of
    macOS and Windows does not know the name."""
    import http.client   # only this command needs it
    connection = http.client.HTTPConnection(address, int(port), timeout=timeout)
    try:
        connection.putrequest('GET', '/healthz', skip_host=True, skip_accept_encoding=True)
        connection.putheader('Host', '%s:%d' % (proto_engine.IDENTITY_HOST, int(port)))
        connection.putheader('Connection', 'close')
        connection.endheaders()
        response = connection.getresponse()
        raw = response.read(4096)
        status = response.status
    except ConnectionRefusedError:
        return 'free', None
    except OSError as error:
        return ('free', None) if error.errno in _NOTHING_THERE else ('other', None)
    except (http.client.HTTPException, ValueError):
        return 'other', None
    finally:
        connection.close()
    try:
        data = json.loads(raw.decode('utf-8'))
    except (ValueError, UnicodeDecodeError):
        return 'other', None
    server_id = data.get('serverId') if isinstance(data, dict) else None
    if status != 200 or data.get('ok') is not True or not isinstance(server_id, str) or not _SERVER_RE.fullmatch(server_id):
        return 'other', None
    return 'answer', server_id


def _pairable_servers(port=None, prune=True):
    """The running status pages of this version on this machine that carry the session routes (never a read socket, never an earlier
    version), by port."""
    from . import token as dashboard_token   # only this command needs it
    found = dashboard_token._collect(lambda _name, record: record.get('schema') == dashboard_token.SCHEMA_TABS, port, None, prune)
    return sorted((item for item in found if not item['legacy'] and item['role'] in ('page', 'both', 'approve')
                   and isinstance(item.get('serverId'), str) and _SERVER_RE.fullmatch(item['serverId'])),
                  key=lambda item: item['port'])


def _is_console(stream):
    """Windows calls every character device a tty, `NUL` included, so a redirected stdin passes `isatty()`: only a console has a console
    mode. Other systems, and a stream without a file descriptor, are left to `isatty()`."""
    if os.name != 'nt' or not hasattr(stream, 'fileno'):
        return True
    import ctypes   # Windows only
    import msvcrt
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel32.GetConsoleMode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    try:
        handle = msvcrt.get_osfhandle(stream.fileno())
    except (OSError, ValueError):
        return False
    return bool(kernel32.GetConsoleMode(handle, ctypes.byref(wintypes.DWORD())))


def pair_report(port=None, stdin=None, store=None, probe=None, servers=None):
    """The report of `skillsync identity pair`: a one-time token for a running status page and the address that redeems it. BLOCKED
    without a terminal, without a status page, when the page does not answer under `skillsync.localhost` on 127.0.0.1, when its state file
    does not say that it holds [::1] on its ports (a browser tries [::1] first and would hand the token to whatever listens there), or when
    something else answers on [::1] at its port. The first `pair` of a machine turns the identity on (`enable`) and asks for a restart of
    the status page: only a page started afterwards takes [::1] (`restart-needed`)."""
    stream = stdin if stdin is not None else sys.stdin
    if not getattr(stream, 'isatty', lambda: False)() or not _is_console(stream):
        return _blocked('no-terminal', 'pairing needs a terminal: run `skillsync identity pair` yourself in a terminal (an agent or a '
                                       'script cannot pair a browser)')
    if store is None:
        store, blocked = _store_or_report()
        if blocked is not None:
            return blocked
    directory = Path(store.directory).as_posix()
    state = store.state()
    if not state.usable:
        return _blocked('store-' + state.status, store._unsafe_text(state.problem, damaged=state.status == 'damaged'), directory,
                        state.status)
    probe = probe or probe_identity_host
    found = (servers or _pairable_servers)(port)
    if not found:
        where = ' on port %d' % port if port is not None else ''
        return _blocked('no-dashboard', 'no status page of this version runs%s; start `skillsync dashboard serve <project>` first' % where,
                        directory)
    from .ports import DEFAULT_READ_PORT
    target = next((item for item in found if item['port'] == DEFAULT_READ_PORT), found[0])
    number, server_id = target['port'], target['serverId']
    kind, answered = probe('127.0.0.1', number)
    if kind != 'answer' or answered != server_id:
        return _blocked('name-refused', 'the status page on port %d does not answer under %s on 127.0.0.1 (a server of an earlier version, '
                                        'or another program took the port): restart it with this version' % (number, proto_engine.IDENTITY_HOST),
                        directory)
    held = target.get('identityIpv6')
    if held is not True:
        if held is False:
            return _blocked('ipv6-unavailable', 'the status page on port %d could not take [::1] on the ports of its sockets (another program '
                                                'holds one of them, or this machine has no IPv6 loopback): a browser would open %s there; stop '
                                                'that program and restart the status page, or serve it on other ports' % (number, proto_engine.IDENTITY_HOST),
                            directory)
        if not store.active():
            try:
                store.enable()
            except IdentityError as error:
                return _blocked(error.code, error.message, directory, 'unsafe' if error.code == 'store-unsafe' else 'unavailable')
        return _blocked('restart-needed', 'the status page on port %d started before the owner identity was turned on, so it does not hold '
                                          '[::1] on its ports: restart it (stop it and run `skillsync dashboard serve` again), then run '
                                          '`skillsync identity pair` again' % number, directory)
    kind, answered = probe('::1', number)
    if kind == 'other' or (kind == 'answer' and answered != server_id):
        return _blocked('ipv6-taken', 'something else listens on [::1]:%d: a browser opens %s there first and would give it the token; stop '
                                      'that program or serve the status page on another port' % (number, proto_engine.IDENTITY_HOST),
                        directory)
    try:
        token, expires = store.issue_pair_token(server_id)
    except IdentityError as error:
        return _blocked(error.code, error.message, directory, 'unsafe' if error.code == 'store-unsafe' else 'unavailable')
    return {'schema': SCHEMA, 'status': 'PASS', 'port': number, 'url': '%s#t=%s' % (pair_url(number), token), 'expires': _iso(expires),
            'seconds': int(PAIR_TTL), 'directory': directory}


def _text_language():
    """The language of the text output: the machine key, else English (the command runs outside any project)."""
    try:
        return i18n.effective_language(None, with_project=False)[0]
    except (RuntimeError, ValueError):
        return i18n.NO_PROJECT_LANGUAGE


def render(report, lang):
    """Lines of the text output; the reason of a refusal is a diagnostic and stays English."""
    if report['status'] == 'BLOCKED':
        return [i18n.t(lang, 'identity.blocked', reason=report['reason'])]
    lines = []
    if 'url' in report:
        return [i18n.t(lang, 'identity.pair.open', seconds=report['seconds']), '  ' + report['url'], i18n.t(lang, 'identity.pair.browsers')]
    if 'removed' in report:
        lines.append(i18n.t(lang, 'identity.unpair.removed', n=report['removed']) if report['removed']
                     else i18n.t(lang, 'identity.unpair.nothing'))
    elif report['count']:
        lines.append(i18n.t(lang, 'identity.show.paired', n=report['count']))
        never = i18n.t(lang, 'identity.show.never')
        for item in report['pairings']:
            lines.append(i18n.t(lang, 'identity.show.pairing', id=item['id'], paired=item['paired'], lastUsed=item['lastUsed'] or never))
            lines.append(i18n.t(lang, 'identity.show.sessions', n=item.get('sessions', 0)))
    else:
        lines.append(i18n.t(lang, 'identity.show.unpaired'))
    if report.get('directory'):
        lines.append(i18n.t(lang, 'identity.directory', path=report['directory']))
    return lines


def _emit(report, as_json):
    if as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        stream = sys.stdout if report['status'] == 'PASS' else sys.stderr
        for line in render(report, _text_language()):
            print(line, file=stream)
    return 0 if report['status'] == 'PASS' else 2


def cmd_show(args):
    return _emit(show_report(), args.json)


def cmd_unpair(args):
    return _emit(unpair_report(), args.json)


def cmd_pair(args):
    return _emit(pair_report(port=getattr(args, 'port', None)), False)
