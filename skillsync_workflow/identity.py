"""The identity of the owner of this computer (CORE-NOPASS): the machine-level store and `skillsync identity show|unpair`.

A browser paired once in a terminal holds an owner credential (a random secret of 256 bits). The store keeps only its SHA-256 digest, the
time of the pairing and the time of the last use; the secret is returned once, by `IdentityStore.add_pairing`, and never written. The
store is one directory per machine beside the machine config (`default_directory`: `<directory of the machine config>/identity`, so
`SKILLSYNC_CONFIG` and `SKILLSYNC_FORBID_REAL_CONFIG` isolate it like the config itself); every caller may pass another directory.

Files (the directory is private like the session directory of the status page: 0700, owned by the user, not a symlink, an inheriting
user-only ACL on Windows; it ignores itself in git):

    identity/pairings.json   0600  {"v": 1, "pairings": [{"id", "digest", "paired", "lastUsed"}]}
    identity/.lock                 the file lock of every write (`locks.FileLock`)
    identity/.gitignore            `*`

Reads fail closed: a directory or file that is missing is "unpaired"; one that is a symlink (or a Windows junction), a hard link, not a
regular file, owned by another user, open to the group or to others (on Windows: an access list not known to be private, an unknown
answer included) is "unsafe"; one that cannot be parsed or has a shape the store never writes (a time outside 0..`MAX_TIME` too) is
"damaged". Unsafe and damaged stores give no identity and refuse new pairings; `unpair` (the safe direction) removes the pairings file of
a damaged store or of one with wide permissions, also when the lock file cannot be opened, but never works through a symlinked, junction
or foreign directory. macOS extended ACLs are not examined (the mode bits are). Writes are atomic (temporary file, fsync, rename) and happen under the file lock. The last use is written at most
once per `USE_WRITE_INTERVAL` per pairing (also across processes: the time in the file counts).

Later steps keep their own files in the same directory (`directory`, `lock`, `ensure`): the one-time pairing tokens and the identity
sessions are not part of this module yet. `unpair` removes every pairing at once; it has no per-pairing variant on purpose.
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

from . import i18n, machine_config
from . import prototype_server as proto_engine
from .locks import FileLock, LockTimeout, LockUnavailable, retry_transient
from .oserrors import describe
from .security import winacl

SCHEMA = 1                      # the schema of the JSON reports of the CLI
FILE_VERSION = 1                # the field `v` of the pairings file
DIRECTORY_NAME = 'identity'
PAIRINGS_FILE = 'pairings.json'
LOCK_FILE = '.lock'
MAX_PAIRINGS = 16               # browsers (profiles) paired at once; one more is refused until `unpair`
MAX_FILE_BYTES = 64 * 1024
USE_WRITE_INTERVAL = 60.0       # seconds: the last use of a pairing is written at most this often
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
_POSIX = os.name != 'nt'
_WINDOWS = os.name == 'nt'      # test seam of the access-list check (pathlib breaks under a patched `os.name`)
_NOFOLLOW = getattr(os, 'O_NOFOLLOW', 0)

Pairing = namedtuple('Pairing', ('id', 'paired', 'last_used'))   # what a caller may show: no digest, no secret
_Entry = namedtuple('_Entry', ('id', 'digest', 'paired', 'last_used'))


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

    def _load(self):
        """`(status, entries, problem)`: `entries` is a list only for `paired`/`unpaired`."""
        problem = self.problem()
        if problem == 'missing':
            return 'unpaired', [], None
        if problem is not None:
            return 'unsafe', None, 'the directory %s' % problem
        try:
            info = os.lstat(self.path)   # no O_NOFOLLOW on Windows: the link is refused before the open
        except FileNotFoundError:
            return 'unpaired', [], None
        except OSError as error:
            return 'unsafe', None, 'the pairings file cannot be examined (%s)' % describe(error)
        if stat.S_ISLNK(info.st_mode):
            return 'unsafe', None, 'the pairings file is a symlink'
        if not stat.S_ISREG(info.st_mode):
            return 'unsafe', None, 'the pairings file is not a regular file'
        try:
            # O_NONBLOCK: a FIFO planted under the name must not hang the caller (it is refused as no regular file)
            descriptor = retry_transient(lambda: os.open(self.path, os.O_RDONLY | _NOFOLLOW | getattr(os, 'O_NONBLOCK', 0)
                                                         | getattr(os, 'O_BINARY', 0)))
        except FileNotFoundError:
            return 'unpaired', [], None
        except OSError as error:
            if error.errno == errno.ELOOP:
                return 'unsafe', None, 'the pairings file is a symlink'
            return 'unsafe', None, 'the pairings file cannot be opened (%s)' % describe(error)
        try:
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode):
                return 'unsafe', None, 'the pairings file is not a regular file'
            if _POSIX:
                if info.st_uid != os.geteuid():
                    return 'unsafe', None, 'the pairings file is owned by another user'
                if info.st_mode & 0o077:
                    return 'unsafe', None, 'the pairings file has mode %03o instead of 600' % stat.S_IMODE(info.st_mode)
                if info.st_nlink != 1:
                    return 'unsafe', None, 'the pairings file has more than one name (a hard link)'
            if _acl_is_wide(self.path):
                return 'unsafe', None, 'the pairings file lets other accounts in (Windows access list)'
            if info.st_size > MAX_FILE_BYTES:
                return 'damaged', None, 'the pairings file is larger than %d bytes' % MAX_FILE_BYTES
            raw = os.read(descriptor, MAX_FILE_BYTES + 1)
        except OSError as error:
            return 'unsafe', None, 'the pairings file cannot be read (%s)' % describe(error)
        finally:
            os.close(descriptor)
        if len(raw) > MAX_FILE_BYTES:
            return 'damaged', None, 'the pairings file is larger than %d bytes' % MAX_FILE_BYTES
        try:
            entries = _parse(proto_engine.strict_json_loads(raw.decode('utf-8')))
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
        """Remove the pairings file (and leftover temporary files of interrupted writes); never raises an `OSError`."""
        status, entries, _problem = self._load()
        self._remove_leftovers()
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

    def _remove_leftovers(self):
        """Remove `.pairings.json.<random>.tmp` files left by an interrupted write (best effort; a link is removed, never its target)."""
        prefix = '.%s.' % PAIRINGS_FILE
        try:
            names = os.listdir(self.directory)
        except OSError:
            return
        for name in names:
            if name.startswith(prefix) and name.endswith('.tmp'):
                try:
                    os.unlink(os.path.join(self.directory, name))
                except OSError:
                    pass


# -- the CLI: `skillsync identity show|unpair` (registered by `cli.py`) --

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
    """The report of `skillsync identity show`: the pairings without secrets or digests; BLOCKED for an unsafe or damaged store."""
    if store is None:
        store, blocked = _store_or_report()
        if blocked is not None:
            return blocked
    state = store.state()
    directory = Path(store.directory).as_posix()
    if not state.usable:
        return _blocked('store-' + state.status, store._unsafe_text(state.problem, damaged=state.status == 'damaged'), directory,
                        state.status)
    return {'schema': SCHEMA, 'status': 'PASS', 'state': state.status, 'count': state.count,
            'pairings': [{'id': item.id, 'paired': _iso(item.paired), 'lastUsed': _iso(item.last_used)} for item in state.pairings],
            'directory': directory}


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
    if 'removed' in report:
        lines.append(i18n.t(lang, 'identity.unpair.removed', n=report['removed']) if report['removed']
                     else i18n.t(lang, 'identity.unpair.nothing'))
    elif report['count']:
        lines.append(i18n.t(lang, 'identity.show.paired', n=report['count']))
        never = i18n.t(lang, 'identity.show.never')
        for item in report['pairings']:
            lines.append(i18n.t(lang, 'identity.show.pairing', id=item['id'], paired=item['paired'], lastUsed=item['lastUsed'] or never))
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
