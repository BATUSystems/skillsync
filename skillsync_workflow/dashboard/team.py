"""The team certificates of `skillsync identity ca-init|init|sign|export|server-cert` (NOPASS parts B1 and B3a).

A team keeps its own certificate authority (CA): an EC P-256 key encrypted with a password, a self-signed certificate with CRITICAL name
constraints (permitted DNS names, IP ranges and e-mail domains; a type left out stays unconstrained), `pathlen:0`. A member makes a key and
a request (`init`), the owner of the CA signs the request (`sign`: client authentication only, the name of the request, no extension of the
request is copied), the member exports a `.p12` for the browser (`export`). The registry of the members (B2) lists the SHA-256 digest of
the certificate, so the certificate itself proves nothing without an entry.

The work is done by the `openssl` command (no Python dependency): a list of arguments (never a shell), a minimal environment, a time limit,
and no output of the child process in any report. A password reaches the child process only through a variable of ITS environment
(`-passout env:NAME`), never through an argument. Private keys and passwords never appear in a report; the report of `ca-init` names the
directory, not the key file."""
from __future__ import annotations

import base64
import getpass as getpass_module
import hashlib
import ipaddress
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

from .. import i18n
from ..security import winacl
from . import identity

SCHEMA = identity.SCHEMA
CA_DIRECTORY = 'team-ca'
CA_KEY = 'ca.key'
CA_CERT = 'ca.pem'
MEMBER_KEY = 'member.key'
MEMBER_CSR = 'member.csr'
SERVER_DIRECTORY = 'server'
SERVER_CERT = 'server.pem'
SERVER_KEY = 'server.key'
SERVER_NAMES_MAX = 20
SECRET_VARIABLE = 'SKILLSYNC_TEAM_SECRET'   # the name of the variable that carries a password to the child process
OPENSSL_TIMEOUT = 30.0
CA_DAYS = 3650
CA_MAX_DAYS = 7305
CERT_DAYS = 365
CERT_MAX_DAYS = 825
CA_PASSWORD_MIN = 12
P12_PASSWORD_MIN = 8
# The algorithms of the `.p12` (CORE-2111-P12-LEGACY): 3DES for the key and the certificates and a SHA-1 MAC, which the macOS Keychain, Windows,
# Chrome, Edge and Firefox import. The OpenSSL 3+ default (PBES2 with AES-256, MAC SHA-256) is refused by the Keychain, and `-legacy` (RC2-40)
# is unknown to LibreSSL and unreadable by OpenSSL 3+ without the legacy provider. The file only carries the identity to an import; its
# strength rests on the password (docs/security.md).
P12_ALGORITHMS = ('-keypbe', 'PBE-SHA1-3DES', '-certpbe', 'PBE-SHA1-3DES', '-macalg', 'sha1')
NAME_MAX = 64
MAX_CSR_BYTES = 16 * 1024
MAX_PEM_BYTES = 64 * 1024

_MONTHS = ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec')   # openssl prints English names
_NOFOLLOW = getattr(os, 'O_NOFOLLOW', 0)
_LABEL = r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?'
_DNS_RE = re.compile(r'\.?%s(?:\.%s)*' % (_LABEL, _LABEL))
_EMAIL_RE = re.compile(r'[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?')
_NAME_ALLOWED = frozenset(' .-')
_SUBJECT_RE = re.compile(r'CN=((?:[^\\,+="<>#;\r\n]|\\[0-9A-Fa-f]{2})+)')
_ESCAPE_RE = re.compile(r'((?:\\[0-9A-Fa-f]{2})+)')


class TeamError(Exception):
    """A refusal or a failure; `code` is stable, the message names directories, never a password, a key or the output of openssl."""

    def __init__(self, code, message, status='BLOCKED'):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


# -- the openssl command --

def openssl_path():
    """The `openssl` found on PATH, or None."""
    return shutil.which('openssl')


def _need_openssl():
    found = openssl_path()
    if not found:
        raise TeamError('no-openssl', 'openssl is not installed: install openssl (on Windows Git for Windows provides it)')
    return found


def _child_env(secret=None):
    env = {'PATH': os.environ.get('PATH', '')}
    if os.name == 'nt':
        env['SystemRoot'] = os.environ.get('SystemRoot', r'C:\Windows')
    if secret is not None:
        env[SECRET_VARIABLE] = secret
    return env


def _run(arguments, secret=None, data=None):
    """Run `openssl <arguments>`; returns the finished process. The password is only in the environment of the child."""
    executable = _need_openssl()
    try:
        return subprocess.run([executable] + list(arguments), input=data if data is not None else b'', capture_output=True,
                              env=_child_env(secret), timeout=OPENSSL_TIMEOUT, check=False, shell=False)
    except subprocess.TimeoutExpired:
        raise TeamError('openssl-timeout', 'openssl did not finish within %d seconds' % int(OPENSSL_TIMEOUT), 'FAIL') from None
    except OSError as error:
        raise TeamError('no-openssl', 'openssl cannot be run (%s)' % error.__class__.__name__) from None


def _ok(arguments, what, secret=None, data=None):
    """Stdout of a successful `openssl` call; a failure is a FAIL naming the step only (the error text may carry data)."""
    process = _run(arguments, secret, data)
    if process.returncode != 0:
        raise TeamError('openssl-failed', 'openssl failed while %s' % what, 'FAIL')
    return process.stdout


# -- directories and files --

def _unsafe(directory, why):
    return TeamError('unsafe-directory', '%s is not private: %s' % (Path(directory).as_posix(), why))


def _check_private_directory(path, info):
    """The checks of an existing directory (`info` = its `lstat`): not a symlink, a directory, of this user, no access for group and others."""
    if stat.S_ISLNK(info.st_mode) or identity._is_junction(path):
        raise _unsafe(path, 'it is a symlink or a junction')
    if not stat.S_ISDIR(info.st_mode):
        raise _unsafe(path, 'it is not a directory')
    if identity._POSIX and info.st_uid != os.geteuid():
        raise _unsafe(path, 'it is owned by another user')
    if identity._POSIX and info.st_mode & 0o077:
        raise _unsafe(path, 'its mode is %03o instead of 700' % stat.S_IMODE(info.st_mode))
    if identity._acl_is_wide(path):
        raise _unsafe(path, 'it lets other accounts in (Windows access list)')


def _ensure_private_directory(path):
    """Create `path` (0700; the Windows access list of the owner) or check an existing one; a symlink, a directory of another user or
    with wide permissions is refused."""
    path = Path(os.path.abspath(path))
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        try:
            raced = False
            missing = [path]   # every level that does not exist yet becomes private (`makedirs` gives the ones above the last the default mode)
            while not os.path.lexists(missing[-1].parent) and missing[-1].parent != missing[-1]:
                missing.append(missing[-1].parent)
            for level in reversed(missing):
                try:
                    os.mkdir(level, 0o700)
                except FileExistsError:
                    raced = level == path   # created meanwhile by another process: left as it is; the directory itself is checked below
                    continue
                os.chmod(level, 0o700)
                if level != path and not winacl.restrict_to_owner(level, emit=False):
                    raise _unsafe(level, 'the Windows access list could not be restricted to the owner')
        except OSError as error:
            raise TeamError('directory-write', 'the directory %s cannot be created (%s)' % (path.as_posix(), error.__class__.__name__)) from None
        if raced:   # somebody else made it first: the same checks as for a directory that existed from the start
            try:
                _check_private_directory(path, os.lstat(path))
            except OSError as error:
                raise _unsafe(path, 'it cannot be examined (%s)' % error.__class__.__name__) from None
            return path
        if not winacl.restrict_to_owner(path, emit=False):
            raise _unsafe(path, 'the Windows access list could not be restricted to the owner')
        return path
    except OSError as error:
        raise _unsafe(path, 'it cannot be examined (%s)' % error.__class__.__name__) from None
    _check_private_directory(path, info)
    return path


def _create_file(path, data, existing_message):
    """Write `data` to a NEW private file (0600); an existing file is never overwritten."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | _NOFOLLOW | getattr(os, 'O_BINARY', 0)
    try:
        descriptor = os.open(path, flags, 0o600)
    except FileExistsError:
        raise TeamError('exists', existing_message) from None
    except OSError as error:
        raise TeamError('file-write', 'a file cannot be created in %s (%s)' % (Path(path).parent.as_posix(), error.__class__.__name__)) from None
    try:
        with os.fdopen(descriptor, 'wb') as handle:
            restricted = winacl.restrict_to_owner(path, emit=False)   # the empty file is narrowed BEFORE the secret is written
            if restricted:
                handle.write(data)
    except OSError as error:
        _remove(path)
        raise TeamError('file-write', 'a file cannot be written in %s (%s)' % (Path(path).parent.as_posix(), error.__class__.__name__)) from None
    if not restricted:
        _remove(path)
        raise TeamError('file-write', 'the Windows access list of a new file in %s could not be restricted' % Path(path).parent.as_posix())


def _remove(path):
    try:
        os.unlink(path)
    except OSError:
        pass


def _read_regular(path, limit, what):
    """The bytes of a regular file (no symlink) of at most `limit` bytes."""
    try:
        info = os.lstat(path)
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
            raise TeamError('bad-file', '%s is not a regular file' % what)
        if info.st_size > limit:
            raise TeamError('bad-file', '%s is larger than %d bytes' % (what, limit))
        with open(path, 'rb') as handle:
            return handle.read(limit + 1)
    except FileNotFoundError:
        raise TeamError('missing-file', '%s does not exist' % what) from None
    except OSError as error:
        raise TeamError('bad-file', '%s cannot be read (%s)' % (what, error.__class__.__name__)) from None


def _check_private_file(path, what):
    """A secret file (the key of the CA, the key of a member): of this user, no group or other bits, one name."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        raise TeamError('missing-file', '%s does not exist' % what) from None
    except OSError as error:
        raise TeamError('unsafe-file', '%s cannot be examined (%s)' % (what, error.__class__.__name__)) from None
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise TeamError('unsafe-file', '%s is not a regular file' % what)
    if identity._POSIX and (info.st_uid != os.geteuid() or info.st_mode & 0o077 or info.st_nlink != 1):
        raise TeamError('unsafe-file', '%s must be of this user, mode 600, one name' % what)
    if identity._acl_is_wide(path):
        raise TeamError('unsafe-file', '%s lets other accounts in (Windows access list)' % what)


# -- values --

def _normalise_name(name):
    """The common name of a person: letters, digits, spaces, dots and hyphens (no quotes, no slashes: the name goes into a config file)."""
    value = unicodedata.normalize('NFC', name or '')
    if not value or len(value) > NAME_MAX or value != value.strip() or '  ' in value:
        raise TeamError('bad-name', 'the name must have 1 to %d characters, no leading, trailing or doubled spaces' % NAME_MAX)
    if not value[0].isalnum() or any(not (char.isalnum() or char in _NAME_ALLOWED) for char in value):
        raise TeamError('bad-name', 'the name may contain only letters, digits, spaces, dots and hyphens, and starts with a letter or a digit')
    return value


def _slug(name):
    plain = unicodedata.normalize('NFKD', name).encode('ascii', 'ignore').decode('ascii').lower()
    return re.sub(r'[^a-z0-9]+', '-', plain).strip('-') or 'member'


def _email(value):
    if not _EMAIL_RE.fullmatch(value or ''):
        raise TeamError('bad-email', 'the e-mail address is not valid (letters, digits and . _ % + - before @, a domain after it)')
    return value


def _constraints(dns, ips, emails):
    """The `nameConstraints` extension text and the list shown in a report; a DNS or an IP list must be non-empty (e-mail domains only add to them)."""
    parts, shown = [], []
    named_hosts = False   # a DNS or IP list: the servers the team may be served from (e-mail alone leaves the server certificate unconstrained)
    for value in dns or ():
        text = (value or '').strip().lower()
        if len(text) > 253 or not _DNS_RE.fullmatch(text):
            raise TeamError('bad-constraint', 'permitted DNS name %r is not a valid domain' % value)
        parts.append('permitted;DNS:' + text)
        shown.append('DNS:' + text)
        named_hosts = True
    for value in ips or ():
        try:
            network = ipaddress.ip_network((value or '').strip(), strict=True)
        except ValueError:
            raise TeamError('bad-constraint', 'permitted address range %r is not a network in CIDR form (host bits must be zero)' % value) from None
        parts.append('permitted;IP:%s/%s' % (network.network_address, network.netmask))
        shown.append('IP:' + str(network))
        named_hosts = True
    for value in emails or ():
        text = (value or '').strip().lower()
        if len(text) > 253 or not _DNS_RE.fullmatch(text):
            raise TeamError('bad-constraint', 'permitted e-mail domain %r is not a valid domain' % value)
        parts.append('permitted;email:' + text)
        shown.append('email:' + text)
    if not parts or not named_hosts:
        raise TeamError('no-constraints', 'a team CA needs name constraints for the servers: give at least one --permitted-dns or --permitted-ip '
                                          '(--permitted-email alone leaves the server certificates of the CA unconstrained: it could vouch for any domain)')
    return 'nameConstraints = critical, ' + ', '.join(parts), shown


def _pem_der(data, label):
    """The DER of the first `label` block of `data`: the markers are found with `find` (no pattern that could backtrack on a hostile file), the body
    is the text between them without white space, decoded strictly."""
    begin = ('-----BEGIN %s-----' % label).encode('ascii')
    end = ('-----END %s-----' % label).encode('ascii')
    start = data.find(begin)
    stop = data.find(end, start + len(begin)) if start >= 0 else -1
    if start < 0 or stop < 0:
        raise TeamError('bad-file', 'no %s in the file' % label.lower())
    try:
        return base64.b64decode(b''.join(data[start + len(begin):stop].split()), validate=True)
    except ValueError:
        raise TeamError('bad-file', 'the %s is damaged' % label.lower()) from None


def certificate_fingerprint(pem):
    """SHA-256 of the DER certificate, 64 hex characters: the entry of the registry."""
    return hashlib.sha256(_pem_der(pem if isinstance(pem, bytes) else pem.encode('ascii'), 'CERTIFICATE')).hexdigest()


def _der_item(data, position):
    """`(tag, start, end)` of the DER element at `position` (definite lengths up to 4 bytes); IndexError or ValueError for damaged bytes."""
    tag, length = data[position], data[position + 1]
    position += 2
    if length & 0x80:
        count = length & 0x7f
        if count == 0 or count > 4:
            raise ValueError('length')
        length = int.from_bytes(data[position:position + count], 'big')
        position += count
    if position + length > len(data):
        raise ValueError('length')
    return tag, position, position + length


def _der_time(tag, raw):
    text = raw.decode('ascii')
    if tag == 0x17 and re.fullmatch(r'\d{12}Z', text):   # UTCTime
        year = int(text[:2])
        return datetime.strptime(('19' if year >= 50 else '20') + text[:-1], '%Y%m%d%H%M%S').replace(tzinfo=timezone.utc).timestamp()
    if tag == 0x18 and re.fullmatch(r'\d{14}Z', text):   # GeneralizedTime
        return datetime.strptime(text[:-1], '%Y%m%d%H%M%S').replace(tzinfo=timezone.utc).timestamp()
    raise ValueError('time')


def certificate_validity(pem):
    """`(notBefore, notAfter)` as timestamps, read from the DER of the first certificate in `pem` in pure Python: no openssl and no `ssl` module,
    so `skillsync doctor` can warn about an expiry cheaply. Raises TeamError('bad-file') for a damaged certificate."""
    der = _pem_der(pem if isinstance(pem, bytes) else pem.encode('ascii'), 'CERTIFICATE')
    try:
        _tag, start, _end = _der_item(der, 0)         # Certificate
        _tag, start, _end = _der_item(der, start)     # TBSCertificate
        tag, _a, end = _der_item(der, start)
        position = end if tag == 0xA0 else start      # the optional [0] version
        for _ in range(3):                            # serial number, signature algorithm, issuer
            _tag, _a, end = _der_item(der, position)
            position = end
        _tag, start, _end = _der_item(der, position)  # Validity
        tag_from, a_from, b_from = _der_item(der, start)
        tag_to, a_to, b_to = _der_item(der, b_from)
        return _der_time(tag_from, der[a_from:b_from]), _der_time(tag_to, der[a_to:b_to])
    except (IndexError, ValueError, UnicodeError):
        raise TeamError('bad-file', 'the validity dates of the certificate cannot be read') from None


def _public_key_fingerprint(public_pem):
    return hashlib.sha256(_pem_der(public_pem, 'PUBLIC KEY')).hexdigest()


def _end_date(certificate_path):
    out = _ok(['x509', '-noout', '-enddate', '-in', os.fspath(certificate_path)], 'reading the end date').decode('ascii', 'replace')
    match = re.search(r'notAfter=\s*(\w{3})\s+(\d{1,2})\s+(\d\d):(\d\d):(\d\d)\s+(\d{4})', out)
    if not match or match.group(1) not in _MONTHS:
        return None
    try:
        moment = datetime(int(match.group(6)), _MONTHS.index(match.group(1)) + 1, int(match.group(2)), int(match.group(3)),
                          int(match.group(4)), int(match.group(5)), tzinfo=timezone.utc)
    except ValueError:
        return None
    return identity._iso(moment.timestamp())


# -- the terminal and the passwords --

def _need_terminal(stdin, what):
    stream = stdin if stdin is not None else sys.stdin
    if not getattr(stream, 'isatty', lambda: False)() or not identity._is_console(stream):
        raise TeamError('no-terminal', '%s needs a terminal: run it yourself in a terminal (an agent or a script cannot give the '
                                       'password)' % what)


def _new_password(ask, lang, prompt, again, minimum):
    first = ask(i18n.t(lang, prompt))
    if not isinstance(first, str) or len(first) < minimum:
        raise TeamError('weak-password', 'the password must have at least %d characters' % minimum)
    if ask(i18n.t(lang, again)) != first:
        raise TeamError('password-mismatch', 'the two passwords differ')
    return first


# -- the report --

def _blocked(code, reason, directory=None, status='BLOCKED'):
    return {'schema': SCHEMA, 'status': status, 'code': code, 'reason': reason, 'directory': directory}


def _guard(function, directory):
    """The report of `function`; a refusal becomes BLOCKED (or FAIL) naming the directory that `directory()` knows by then."""
    try:
        return function()
    except TeamError as error:
        shown = directory()
        return _blocked(error.code, error.message, Path(shown).as_posix() if shown else None, error.status)


# -- ca-init --

def ca_init_report(name, permitted_dns=(), permitted_ip=(), permitted_email=(), directory=None, days=CA_DAYS, stdin=None, getpass=None):
    """Create the CA of the team. BLOCKED without a terminal, without openssl, without any name constraint, with an invalid value or when
    a CA key already exists in the directory (never overwritten)."""
    shown = None

    def work():
        nonlocal shown
        _need_terminal(stdin, 'creating the team CA')
        _need_openssl()
        common = _normalise_name(name)
        if not isinstance(days, int) or not 1 <= days <= CA_MAX_DAYS:
            raise TeamError('bad-days', 'the validity must be 1 to %d days' % CA_MAX_DAYS)
        constraint, listed = _constraints(permitted_dns, permitted_ip, permitted_email)
        shown = Path(os.path.abspath(directory)) if directory else identity.default_directory() / CA_DIRECTORY
        folder = _ensure_private_directory(shown)
        key_path, cert_path = folder / CA_KEY, folder / CA_CERT
        for path in (key_path, cert_path):
            if os.path.lexists(path):
                raise TeamError('exists', 'a team CA already exists in %s; it is never overwritten' % folder.as_posix())
        lang = identity._text_language()
        password = _new_password(getpass or getpass_module.getpass, lang, 'identity.team.prompt.caPassword',
                                 'identity.team.prompt.caPasswordAgain', CA_PASSWORD_MIN)
        raw = _ok(['genpkey', '-algorithm', 'EC', '-pkeyopt', 'ec_paramgen_curve:P-256'], 'generating the CA key')
        encrypted = _ok(['pkcs8', '-topk8', '-v2', 'aes-256-cbc', '-iter', '200000', '-passout', 'env:' + SECRET_VARIABLE], 'protecting the CA key',
                        secret=password, data=raw)
        if b'BEGIN ENCRYPTED PRIVATE KEY' not in encrypted:
            raise TeamError('openssl-failed', 'openssl did not encrypt the CA key', 'FAIL')
        raw = None
        _create_file(key_path, encrypted, 'a team CA already exists in %s; it is never overwritten' % folder.as_posix())
        try:
            with tempfile.TemporaryDirectory(prefix='skillsync-team-') as work_dir:
                config = Path(work_dir) / 'ca.cnf'
                config.write_text('[req]\ndistinguished_name = dn\nx509_extensions = ext\nprompt = no\nutf8 = yes\nstring_mask = utf8only\n'
                                  '[dn]\nCN = %s\n[ext]\nbasicConstraints = critical, CA:TRUE, pathlen:0\n'
                                  'keyUsage = critical, keyCertSign, cRLSign\nsubjectKeyIdentifier = hash\n%s\n' % (common, constraint),
                                  encoding='utf-8')
                certificate = _ok(['req', '-new', '-x509', '-utf8', '-key', os.fspath(key_path), '-passin', 'env:' + SECRET_VARIABLE,
                                   '-config', os.fspath(config), '-days', str(days), '-set_serial', '0x%x' % (secrets.randbits(127) | 1)],
                                  'creating the CA certificate', secret=password)
            _create_file(cert_path, certificate, 'a team CA already exists in %s; it is never overwritten' % folder.as_posix())
        except BaseException:
            _remove(key_path)
            _remove(cert_path)
            raise
        return {'schema': SCHEMA, 'status': 'PASS', 'action': 'ca-init', 'name': common, 'directory': folder.as_posix(),
                'certificateFile': CA_CERT, 'fingerprint': certificate_fingerprint(certificate), 'notAfter': _end_date(cert_path),
                'constraints': listed}

    return _guard(work, lambda: shown)


# -- init --

def init_report(name, email=None, directory=None):
    """Create the key of a member and the request for a certificate. An existing key is never overwritten."""
    shown = None

    def work():
        nonlocal shown
        _need_openssl()
        common = _normalise_name(name)
        address = _email(email) if email else None
        shown = Path(os.path.abspath(directory)) if directory else identity.default_directory()
        folder = _ensure_private_directory(shown)
        key_path, csr_path = folder / MEMBER_KEY, folder / MEMBER_CSR
        if os.path.lexists(key_path) or os.path.lexists(csr_path):
            raise TeamError('exists', 'a member key or request already exists in %s; it is never overwritten (move it away first)' % folder.as_posix())
        raw = _ok(['genpkey', '-algorithm', 'EC', '-pkeyopt', 'ec_paramgen_curve:P-256'], 'generating the key')
        public = _ok(['pkey', '-pubout'], 'reading the public key', data=raw)
        _create_file(key_path, raw, 'a member key already exists in %s; it is never overwritten' % folder.as_posix())
        try:
            with tempfile.TemporaryDirectory(prefix='skillsync-team-') as work_dir:
                config = Path(work_dir) / 'csr.cnf'
                extension = '\n[ext]\nsubjectAltName = email:%s\n' % address if address else '\n'
                config.write_text('[req]\ndistinguished_name = dn\n%sprompt = no\nutf8 = yes\nstring_mask = utf8only\n[dn]\nCN = %s\n%s'
                                  % ('req_extensions = ext\n' if address else '', common, extension), encoding='utf-8')
                request = _ok(['req', '-new', '-utf8', '-key', os.fspath(key_path), '-config', os.fspath(config)], 'creating the request')
            _create_file(csr_path, request, 'a request already exists in %s' % folder.as_posix())
        except BaseException:
            _remove(key_path)
            _remove(csr_path)
            raise
        return {'schema': SCHEMA, 'status': 'PASS', 'action': 'init', 'name': common, 'directory': folder.as_posix(),
                'csr': csr_path.as_posix(), 'keyFingerprint': _public_key_fingerprint(public)[:16]}

    return _guard(work, lambda: shown)


# -- sign --

def _inspect_csr(csr_file):
    """The common name (validated) and the e-mail of the request; refuses a bad signature, a key other than EC P-256, any name part but CN."""
    arguments = ['req', '-in', os.fspath(csr_file), '-noout']
    if _run(arguments + ['-verify']).returncode != 0:
        raise TeamError('bad-csr', 'the signature of the request is not valid (or the file is not a request)')
    text = _ok(arguments + ['-text'], 'reading the request').decode('utf-8', 'replace')
    algorithm = re.search(r'^\s*Public Key Algorithm:\s*(\S+)\s*$', text, re.M)
    curve = re.search(r'^\s*ASN1 OID:\s*(\S+)\s*$', text, re.M)   # a line of its own: a name (CN) that says "P-256" is not the key
    if not algorithm or algorithm.group(1) != 'id-ecPublicKey' or not curve or curve.group(1) != 'prime256v1':
        raise TeamError('bad-csr', 'the request must carry an EC P-256 key')
    subject = _ok(arguments + ['-subject', '-nameopt', 'RFC2253'], 'reading the request name').decode('utf-8', 'replace').strip()
    subject = re.sub(r'^subject\s*=\s*', '', subject).strip()
    match = _SUBJECT_RE.fullmatch(subject)
    if not match:
        raise TeamError('bad-csr', 'the request name must be a single common name (CN) and nothing else')
    raw = match.group(1)
    try:
        raw = _ESCAPE_RE.sub(lambda hit: bytes.fromhex(hit.group(1).replace('\\', '')).decode('utf-8'), raw)
    except UnicodeDecodeError:
        raise TeamError('bad-csr', 'the request name is not valid UTF-8') from None
    common = _normalise_name(raw)
    found = set(re.findall(r'email:([^\s,]+)', text))
    if len(found) > 1:
        raise TeamError('bad-csr', 'the request names more than one e-mail address')
    return common, (next(iter(found)) if found else None)


def sign_report(csr, days=CERT_DAYS, ca_dir=None, out=None, email=None, stdin=None, getpass=None):
    """The CA signs a request: client authentication only, `CA:FALSE`, the name of the request, optionally one e-mail. A certificate that the
    name constraints of the CA refuse (an e-mail outside them) is not written."""
    shown = None

    def work():
        nonlocal shown
        _need_terminal(stdin, 'signing a certificate')
        _need_openssl()
        if not isinstance(days, int) or not 1 <= days <= CERT_MAX_DAYS:
            raise TeamError('bad-days', 'the validity must be 1 to %d days' % CERT_MAX_DAYS)
        shown = Path(os.path.abspath(ca_dir)) if ca_dir else identity.default_directory() / CA_DIRECTORY
        folder = _ensure_private_directory(shown) if os.path.lexists(shown) else None
        if folder is None:
            raise TeamError('missing-ca', 'there is no team CA in %s: run `skillsync identity ca-init` first' % shown.as_posix())
        key_path, ca_path = folder / CA_KEY, folder / CA_CERT
        _check_private_file(key_path, 'the CA key')
        if b'BEGIN ENCRYPTED PRIVATE KEY' not in _read_regular(key_path, MAX_PEM_BYTES, 'the CA key'):
            raise TeamError('unsafe-file', 'the CA key is not encrypted: refusing to use it')
        _read_regular(ca_path, MAX_PEM_BYTES, 'the CA certificate')
        csr_path = Path(os.path.abspath(csr))
        _read_regular(csr_path, MAX_CSR_BYTES, 'the request')
        common, requested = _inspect_csr(csr_path)
        address = _email(email) if email else (_email(requested) if requested else None)
        target = Path(os.path.abspath(out)) if out else csr_path.parent / (_slug(common) + '.pem')
        if os.path.lexists(target):
            raise TeamError('exists', 'the file %s already exists; it is never overwritten' % target.as_posix())
        password = (getpass or getpass_module.getpass)(i18n.t(identity._text_language(), 'identity.team.prompt.caPasswordOnce'))
        if not isinstance(password, str) or not password:
            raise TeamError('wrong-password', 'the CA key password was not given')
        if _run(['pkey', '-in', os.fspath(key_path), '-noout', '-passin', 'env:' + SECRET_VARIABLE], secret=password).returncode != 0:
            raise TeamError('wrong-password', 'the CA key cannot be opened: wrong password')
        extensions = ('basicConstraints = CA:FALSE\nkeyUsage = critical, digitalSignature\nextendedKeyUsage = clientAuth\n'
                      'subjectKeyIdentifier = hash\nauthorityKeyIdentifier = keyid\n')
        if address:
            extensions += 'subjectAltName = email:%s\n' % address
        with tempfile.TemporaryDirectory(prefix='skillsync-team-') as work_dir:
            extension_file, issued_file = Path(work_dir) / 'leaf.ext', Path(work_dir) / 'leaf.pem'
            extension_file.write_text(extensions, encoding='ascii')
            certificate = _ok(['x509', '-req', '-in', os.fspath(csr_path), '-CA', os.fspath(ca_path), '-CAkey', os.fspath(key_path),
                               '-passin', 'env:' + SECRET_VARIABLE, '-set_serial', '0x%x' % (secrets.randbits(127) | 1), '-days', str(days),
                               '-extfile', os.fspath(extension_file)], 'signing the request', secret=password)
            issued_file.write_bytes(certificate)
            if _run(['verify', '-CAfile', os.fspath(ca_path), '-purpose', 'sslclient', os.fspath(issued_file)]).returncode != 0:
                raise TeamError('outside-constraints', 'the certificate would not be accepted under this CA (the e-mail address is outside its '
                                                       'name constraints?); nothing was written')
            not_after = _end_date(issued_file)
        _create_file(target, certificate, 'the file %s already exists; it is never overwritten' % target.as_posix())
        return {'schema': SCHEMA, 'status': 'PASS', 'action': 'sign', 'name': common, 'email': address, 'days': days, 'notAfter': not_after,
                'certificate': target.as_posix(), 'fingerprint': certificate_fingerprint(certificate), 'directory': folder.as_posix()}

    return _guard(work, lambda: shown)


# -- export --

def export_report(cert=None, out=None, directory=None, ca_cert=None, stdin=None, getpass=None):
    """Make a `.p12` (the key and certificate of the member, the CA certificate) protected by a password typed twice."""
    shown = None

    def work():
        nonlocal shown
        _need_terminal(stdin, 'exporting a .p12 file')
        _need_openssl()
        shown = Path(os.path.abspath(directory)) if directory else identity.default_directory()
        folder = _ensure_private_directory(shown)
        key_path = folder / MEMBER_KEY
        _check_private_file(key_path, 'the member key')
        if cert:
            cert_path = Path(os.path.abspath(cert))
        else:
            found = sorted(path for path in folder.glob('*.pem') if path.name != CA_CERT)
            if len(found) != 1:
                raise TeamError('cert-needed', 'say which certificate to export with --cert (%d candidates in %s)' % (len(found), folder.as_posix()))
            cert_path = found[0]
        ca_path = Path(os.path.abspath(ca_cert)) if ca_cert else folder / CA_CERT
        certificate = _read_regular(cert_path, MAX_PEM_BYTES, 'the certificate')
        _read_regular(ca_path, MAX_PEM_BYTES, 'the CA certificate (--ca-cert)')
        certificate_fingerprint(certificate)
        mine = _ok(['pkey', '-in', os.fspath(key_path), '-pubout'], 'reading the member key')
        theirs = _ok(['x509', '-in', os.fspath(cert_path), '-noout', '-pubkey'], 'reading the certificate')
        if _public_key_fingerprint(mine) != _public_key_fingerprint(theirs):
            raise TeamError('key-mismatch', 'the certificate does not belong to the member key in %s' % folder.as_posix())
        if _run(['verify', '-CAfile', os.fspath(ca_path), '-purpose', 'sslclient', os.fspath(cert_path)]).returncode != 0:
            raise TeamError('bad-certificate', 'the certificate is not accepted under the CA certificate (expired, or from another CA)')
        target = Path(os.path.abspath(out)) if out else cert_path.with_suffix('.p12')
        if os.path.lexists(target):
            raise TeamError('exists', 'the file %s already exists; it is never overwritten' % target.as_posix())
        password = _new_password(getpass or getpass_module.getpass, identity._text_language(), 'identity.team.prompt.p12Password',
                                 'identity.team.prompt.p12PasswordAgain', P12_PASSWORD_MIN)
        bundle = _ok(['pkcs12', '-export', '-inkey', os.fspath(key_path), '-in', os.fspath(cert_path), '-certfile', os.fspath(ca_path),
                      *P12_ALGORITHMS, '-passout', 'env:' + SECRET_VARIABLE], 'building the .p12 file', secret=password)
        _create_file(target, bundle, 'the file %s already exists; it is never overwritten' % target.as_posix())
        return {'schema': SCHEMA, 'status': 'PASS', 'action': 'export', 'file': target.as_posix(), 'directory': folder.as_posix(),
                'fingerprint': certificate_fingerprint(certificate)}

    return _guard(work, lambda: shown)


# -- server-cert (B3a) --

_SERVER_LABEL_RE = re.compile(_LABEL)


def _server_names(hosts, ips):
    """The validated DNS names and addresses of a server certificate, as (SAN entries, short list); at least one name is needed. A DNS name
    is letters, digits, dots and hyphens; a wildcard `*.` is accepted only as the first label (and needs a domain after it)."""
    entries = []
    for value in hosts or ():
        text = (value or '').strip().lower()
        wildcard = text.startswith('*.')
        body = text[2:] if wildcard else text
        labels = body.split('.')
        try:
            ipaddress.ip_address(body)
            numeric = True
        except ValueError:
            numeric = False
        if (not body or len(text) > 253 or numeric or not all(_SERVER_LABEL_RE.fullmatch(label) for label in labels)
                or (wildcard and len(labels) < 2)):
            raise TeamError('bad-host', 'the name %r is not a valid DNS name (letters, digits, dots and hyphens; `*.` only as the first '
                                        'label; use --ip for an address)' % value)
        entries.append('DNS:' + text)
    for value in ips or ():
        try:
            address = ipaddress.ip_address((value or '').strip())
        except ValueError:
            raise TeamError('bad-ip', 'the address %r is not an IP address' % value) from None
        if address.is_unspecified or address.is_multicast:
            raise TeamError('bad-ip', 'the address %s cannot be the address of a server' % address)
        entries.append('IP:' + str(address))
    entries = list(dict.fromkeys(entries))
    if not entries:
        raise TeamError('no-names', 'a server certificate needs at least one name: give --host or --ip')
    if len(entries) > SERVER_NAMES_MAX:
        raise TeamError('bad-host', 'at most %d names are accepted' % SERVER_NAMES_MAX)
    return entries


def _cert_date(certificate_path, field):
    out = _ok(['x509', '-noout', '-startdate' if field == 'notBefore' else '-enddate', '-in', os.fspath(certificate_path)], 'reading a date').decode('ascii', 'replace')
    match = re.search(r'not(?:Before|After)=\s*(\w{3})\s+(\d{1,2})\s+(\d\d):(\d\d):(\d\d)\s+(\d{4})', out)
    if not match or match.group(1) not in _MONTHS:
        return None
    try:
        return datetime(int(match.group(6)), _MONTHS.index(match.group(1)) + 1, int(match.group(2)), int(match.group(3)),
                        int(match.group(4)), int(match.group(5)), tzinfo=timezone.utc).timestamp()
    except ValueError:
        return None


def server_cert_report(hosts=(), ips=(), days=CERT_DAYS, ca_dir=None, out_dir=None, stdin=None, getpass=None):
    """The CA signs a certificate for the Kokpit server: a new EC P-256 key (not encrypted: the server starts without a person), server
    authentication only, `CA:FALSE`, the given names in the subject alternative name, a random serial. The result is checked with
    `openssl verify -purpose sslserver` under the CA (so also against its name constraints) BEFORE anything is written; a refusal writes
    nothing. Existing files are never overwritten."""
    shown = None

    def work():
        nonlocal shown
        _need_terminal(stdin, 'issuing a server certificate')
        _need_openssl()
        names = _server_names(hosts, ips)
        if not isinstance(days, int) or not 1 <= days <= CERT_MAX_DAYS:
            raise TeamError('bad-days', 'the validity must be 1 to %d days' % CERT_MAX_DAYS)
        ca_shown = Path(os.path.abspath(ca_dir)) if ca_dir else identity.default_directory() / CA_DIRECTORY
        shown = ca_shown
        if not os.path.lexists(ca_shown):
            raise TeamError('missing-ca', 'there is no team CA in %s: run `skillsync identity ca-init` first' % ca_shown.as_posix())
        folder = _ensure_private_directory(ca_shown)
        key_path, ca_path = folder / CA_KEY, folder / CA_CERT
        _check_private_file(key_path, 'the CA key')
        if b'BEGIN ENCRYPTED PRIVATE KEY' not in _read_regular(key_path, MAX_PEM_BYTES, 'the CA key'):
            raise TeamError('unsafe-file', 'the CA key is not encrypted: refusing to use it')
        ca_pem = _read_regular(ca_path, MAX_PEM_BYTES, 'the CA certificate')
        certificate_fingerprint(ca_pem)
        target = Path(os.path.abspath(out_dir)) if out_dir else identity.default_directory() / SERVER_DIRECTORY
        shown = target
        cert_target, key_target = target / SERVER_CERT, target / SERVER_KEY
        for path in (cert_target, key_target):
            if os.path.lexists(path):
                raise TeamError('exists', 'a server certificate or key already exists in %s; it is never overwritten (move it away first)'
                                % target.as_posix())
        password = (getpass or getpass_module.getpass)(i18n.t(identity._text_language(), 'identity.team.prompt.caPasswordOnce'))
        if not isinstance(password, str) or not password:
            raise TeamError('wrong-password', 'the CA key password was not given')
        if _run(['pkey', '-in', os.fspath(key_path), '-noout', '-passin', 'env:' + SECRET_VARIABLE], secret=password).returncode != 0:
            raise TeamError('wrong-password', 'the CA key cannot be opened: wrong password')
        first = names[0].split(':', 1)[1]
        # the common name is the first host name; an address (and a name too long for the field) gets a fixed one: OpenSSL 3.x checks a common name that looks like a
        # DNS name (an IPv4 address does: digits and dots) against the DNS name constraints of the CA, so a certificate of an address alone was refused
        common = first if names[0].startswith('DNS:') and len(first) <= NAME_MAX else 'skillsync-server'
        with tempfile.TemporaryDirectory(prefix='skillsync-team-') as work_dir:
            work_path = Path(work_dir)
            raw_key = _ok(['genpkey', '-algorithm', 'EC', '-pkeyopt', 'ec_paramgen_curve:P-256'], 'generating the server key')
            server_key = work_path / 'server.key'
            server_key.write_bytes(raw_key)
            config = work_path / 'csr.cnf'
            config.write_text('[req]\ndistinguished_name = dn\nprompt = no\nutf8 = yes\n[dn]\nCN = %s\n' % common, encoding='utf-8')
            request = _ok(['req', '-new', '-utf8', '-key', os.fspath(server_key), '-config', os.fspath(config)], 'creating the request')
            csr = work_path / 'server.csr'
            csr.write_bytes(request)
            extension_file, issued = work_path / 'server.ext', work_path / 'server.pem'
            extension_file.write_text('basicConstraints = CA:FALSE\nkeyUsage = critical, digitalSignature\nextendedKeyUsage = serverAuth\n'
                                      'subjectKeyIdentifier = hash\nauthorityKeyIdentifier = keyid\nsubjectAltName = %s\n' % ','.join(names),
                                      encoding='ascii')
            certificate = _ok(['x509', '-req', '-in', os.fspath(csr), '-CA', os.fspath(ca_path), '-CAkey', os.fspath(key_path),
                               '-passin', 'env:' + SECRET_VARIABLE, '-set_serial', '0x%x' % (secrets.randbits(127) | 1), '-days', str(days),
                               '-extfile', os.fspath(extension_file)], 'signing the server certificate', secret=password)
            issued.write_bytes(certificate)
            if _run(['verify', '-CAfile', os.fspath(ca_path), '-purpose', 'sslserver', os.fspath(issued)]).returncode != 0:
                raise TeamError('outside-constraints', 'the certificate would not be accepted under this CA (a name or an address is outside '
                                                       'its name constraints?); nothing was written')
            not_before, not_after = _cert_date(issued, 'notBefore'), _cert_date(issued, 'notAfter')
        bundle = certificate.rstrip(b'\n') + b'\n' + ca_pem.strip() + b'\n'
        folder_out = _ensure_private_directory(target)
        written = []
        try:
            _create_file(key_target, raw_key, 'a server key already exists in %s; it is never overwritten' % folder_out.as_posix())
            written.append(key_target)
            _create_file(cert_target, bundle, 'a server certificate already exists in %s; it is never overwritten' % folder_out.as_posix())
        except BaseException:
            for path in written:
                _remove(path)
            raise
        return {'schema': SCHEMA, 'status': 'PASS', 'action': 'server-cert', 'directory': folder_out.as_posix(),
                'certificate': cert_target.as_posix(), 'key': key_target.as_posix(), 'fingerprint': certificate_fingerprint(certificate),
                'san': names, 'days': days, 'notBefore': identity._iso(not_before) if not_before else None,
                'notAfter': identity._iso(not_after) if not_after else None}

    return _guard(work, lambda: shown)


def server_credentials_ok(cert_path, key_path):
    """(ok, reason) for the certificate and key of a TLS listener: the key is a private file (mode 600 or the Windows list narrowed) and not
    encrypted, the certificate is a regular file, a leaf (not a CA) with server authentication, valid now, and the key belongs to it.
    The reason names the problem, never a key or a password."""
    try:
        _need_openssl()
        _check_private_file(key_path, 'the server key')
        key_bytes = _read_regular(key_path, MAX_PEM_BYTES, 'the server key')
        if b'ENCRYPTED' in key_bytes:
            return False, 'the server key is encrypted: the server cannot start without a person'
        cert_bytes = _read_regular(cert_path, MAX_PEM_BYTES, 'the server certificate')
        certificate_fingerprint(cert_bytes)
        text = _ok(['x509', '-noout', '-text', '-in', os.fspath(cert_path)], 'reading the server certificate').decode('utf-8', 'replace')
        usage = re.search(r'X509v3 Extended Key Usage:[^\n]*\n([^\n]*)', text)
        if not usage or 'TLS Web Server Authentication' not in usage.group(1):
            return False, 'the certificate is not for server authentication (no serverAuth in its extended key usage)'
        if 'CA:TRUE' in text:
            return False, 'the certificate is a CA certificate, not a server certificate'
        now = datetime.now(timezone.utc).timestamp()
        not_before, not_after = _cert_date(cert_path, 'notBefore'), _cert_date(cert_path, 'notAfter')
        if not_after is None or not_before is None:
            return False, 'the validity dates of the certificate cannot be read'
        if not_after <= now:
            return False, 'the server certificate has expired'
        if not_before > now:
            return False, 'the server certificate is not valid yet'
        mine = _ok(['pkey', '-in', os.fspath(key_path), '-pubout'], 'reading the server key')
        theirs = _ok(['x509', '-in', os.fspath(cert_path), '-noout', '-pubkey'], 'reading the server certificate')
        if _public_key_fingerprint(mine) != _public_key_fingerprint(theirs):
            return False, 'the server key does not belong to the certificate'
    except TeamError as error:
        return False, error.message
    return True, 'ok'


# -- the CLI --

def render(report, lang):
    if report['status'] != 'PASS':
        key = 'identity.team.failed' if report['status'] == 'FAIL' else 'identity.blocked'
        return [i18n.t(lang, key, reason=report['reason'])]
    action = report['action']
    if action == 'ca-init':
        return [i18n.t(lang, 'identity.team.caInit.done', path=report['directory'], fingerprint=report['fingerprint'], notAfter=report['notAfter'] or '?'),
                i18n.t(lang, 'identity.team.caInit.constraints', list=', '.join(report['constraints'])),
                i18n.t(lang, 'identity.team.caInit.give', file=report['certificateFile']),
                i18n.t(lang, 'identity.team.caInit.keep')]
    if action == 'init':
        return [i18n.t(lang, 'identity.team.init.done', path=report['directory']), i18n.t(lang, 'identity.team.init.csr', file=report['csr']),
                i18n.t(lang, 'identity.team.init.fingerprint', fingerprint=report['keyFingerprint'])]
    if action == 'sign':
        return [i18n.t(lang, 'identity.team.sign.done', name=report['name'], file=report['certificate']),
                i18n.t(lang, 'identity.team.sign.fingerprint', fingerprint=report['fingerprint']),
                i18n.t(lang, 'identity.team.sign.until', notAfter=report['notAfter'] or '?')]
    if action == 'server-cert':
        return [i18n.t(lang, 'identity.team.server.done', file=report['certificate'], keyFile=report['key']),
                i18n.t(lang, 'identity.team.server.fingerprint', fingerprint=report['fingerprint']),
                i18n.t(lang, 'identity.team.server.names', list=', '.join(report['san'])),
                i18n.t(lang, 'identity.team.server.valid', notBefore=report['notBefore'] or '?', notAfter=report['notAfter'] or '?'),
                i18n.t(lang, 'identity.team.server.config')]
    return [i18n.t(lang, 'identity.team.export.done', file=report['file']), i18n.t(lang, 'identity.team.export.import')]


def _emit(report, as_json):
    if as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        stream = sys.stdout if report['status'] == 'PASS' else sys.stderr
        for line in render(report, identity._text_language()):
            print(line, file=stream)
    return {'PASS': 0, 'FAIL': 1}.get(report['status'], 2)


def cmd_ca_init(args):
    return _emit(ca_init_report(args.name, args.permitted_dns, args.permitted_ip, args.permitted_email, directory=args.dir, days=args.days), args.json)


def cmd_init(args):
    return _emit(init_report(args.name, args.email, directory=args.dir), args.json)


def cmd_sign(args):
    return _emit(sign_report(args.csr, days=args.days, ca_dir=args.ca_dir, out=args.out, email=args.email), args.json)


def cmd_export(args):
    return _emit(export_report(args.cert, args.out, directory=args.dir, ca_cert=args.ca_cert), args.json)


def cmd_server_cert(args):
    return _emit(server_cert_report(args.host, args.ip, days=args.days, ca_dir=args.ca_dir, out_dir=args.out_dir), args.json)
