"""The registry of the team (NOPASS part B2): who may enter the status page with a client certificate, and `skillsync identity team list|check`.

The registry is ONE file in the organisation layer, `identity/team.yaml`. It counts only as it stands in the COMMITTED revision (`HEAD`) of the
layer repository, read with `git ls-tree` and `git cat-file` (a list of arguments, a minimal environment, a time limit); the working tree is only
compared against it. A file that differs from `HEAD` (edited, staged, deleted, replaced by a link), a layer that is not a git checkout of its own
(a directory inside another repository does not count), a file that is missing from `HEAD` or cannot be parsed all give NO members: the reader
never raises and never trusts the working tree, so a member added by an unreviewed edit enters only with the commit that carries it.

Schema (`schema: 1`; every other key is refused): `members` (a list of at most 200 mappings of `name`, `fingerprint` = SHA-256 of the DER certificate,
64 hex digits, `added` = a date, optional `account` and `roles`), optional `ca_fingerprint`. The name is a label for people: the certificate is
recognised by its fingerprint only (name constraints do not protect the CN, so an entry with a name instead of a fingerprint is refused).
Adding or removing a member is a commit of this file in the organisation layer; nothing here writes it.
"""
from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import sys
import unicodedata
from datetime import date, datetime
from pathlib import Path

from .. import i18n, layers
from ..common import load_yaml
from . import identity, sessions, team

SCHEMA = identity.SCHEMA
REGISTRY_PATH = 'identity/team.yaml'
MAX_BYTES = 64 * 1024
MAX_MEMBERS = 200
GIT_TIMEOUT = 15.0
REQUEST_GIT_TIMEOUT = 5.0     # on the request path (the consent gate holds a lock while it waits): a shorter limit
ROLES = ('developer', 'approver')
STATES = ('approved', 'dirty', 'missing', 'invalid', 'no-git')
_TOP_KEYS = ('schema', 'members', 'ca_fingerprint')
_MEMBER_KEYS = ('name', 'fingerprint', 'added', 'account', 'roles')
_FINGERPRINT_RE = re.compile(r'[0-9a-fA-F]{64}')
_ACCOUNT_RE = re.compile(r'[a-z0-9][a-z0-9._-]{0,31}')


class RegistryError(Exception):
    """A registry that cannot be accepted; the message names a key or an index, never a value."""


def _result(state, reason, message='', **extra):
    return {'state': state, 'reason': reason, 'message': message, 'path': REGISTRY_PATH, 'members': [], 'caFingerprint': None,
            'commit': None, **extra}


# -- the schema --

def _fingerprint(value, where):
    if not isinstance(value, str) or not _FINGERPRINT_RE.fullmatch(value):
        raise RegistryError('%s must be the SHA-256 of the certificate: 64 hex digits (a name is not accepted)' % where)
    return value.lower()


def _added(value, where):
    if isinstance(value, datetime):
        raise RegistryError('%s must be a date YYYY-MM-DD' % where)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, str) and re.fullmatch(r'\d{4}-\d\d-\d\d', value):
        try:
            return date.fromisoformat(value).isoformat()
        except ValueError:
            pass
    raise RegistryError('%s must be a date YYYY-MM-DD' % where)


def parse_registry(data):
    """`{members: [...], caFingerprint}` of the bytes of a registry file; raises RegistryError (strict: unknown keys, bad fingerprints,
    duplicates and too many entries are errors). Nothing in the text is executed (`safe_load` only)."""
    if len(data) > MAX_BYTES:
        raise RegistryError('the file is larger than %d bytes' % MAX_BYTES)
    try:
        text = data.decode('utf-8')
    except UnicodeDecodeError:
        raise RegistryError('the file is not UTF-8') from None
    try:
        document = load_yaml(text)
    except Exception:   # a YAML error may carry text of the file
        raise RegistryError('the file is not valid YAML') from None
    if not isinstance(document, dict):
        raise RegistryError('the file must be a mapping with `schema` and `members`')
    for key in document:
        if key not in _TOP_KEYS:
            raise RegistryError('unknown top-level key (known: %s)' % ', '.join(_TOP_KEYS))
    if document.get('schema') != 1 or isinstance(document.get('schema'), bool):
        raise RegistryError('`schema` must be 1')
    raw = document.get('members')
    if not isinstance(raw, list):
        raise RegistryError('`members` must be a list')
    if len(raw) > MAX_MEMBERS:
        raise RegistryError('`members` has more than %d entries' % MAX_MEMBERS)
    ca = _fingerprint(document['ca_fingerprint'], '`ca_fingerprint`') if 'ca_fingerprint' in document else None
    members, seen_prints, seen_names, seen_slugs = [], set(), set(), set()
    for index, entry in enumerate(raw):
        where = 'members[%d]' % index
        if not isinstance(entry, dict):
            raise RegistryError('%s must be a mapping' % where)
        for key in entry:
            if key not in _MEMBER_KEYS:
                raise RegistryError('%s: unknown key (known: %s)' % (where, ', '.join(_MEMBER_KEYS)))
        for key in ('name', 'fingerprint', 'added'):
            if key not in entry:
                raise RegistryError('%s.%s is missing' % (where, key))
        try:
            name = team._normalise_name(entry['name'] if isinstance(entry['name'], str) else '')
        except team.TeamError as error:
            raise RegistryError('%s.name: %s' % (where, error.message)) from None
        member = {'name': name, 'fingerprint': _fingerprint(entry['fingerprint'], '%s.fingerprint' % where),
                  'added': _added(entry['added'], '%s.added' % where), 'account': None, 'roles': []}
        if 'account' in entry:
            if not isinstance(entry['account'], str) or not _ACCOUNT_RE.fullmatch(entry['account']):
                raise RegistryError('%s.account must be 1 to 32 characters: a-z, 0-9, dot, underscore, hyphen' % where)
            member['account'] = entry['account']
        if 'roles' in entry:
            roles = entry['roles']
            if (not isinstance(roles, list) or any(not isinstance(role, str) or role not in ROLES for role in roles)
                    or len(set(roles)) != len(roles)):
                raise RegistryError('%s.roles must be a list without repeats of: %s' % (where, ', '.join(ROLES)))
            member['roles'] = list(roles)
        if member['fingerprint'] in seen_prints:
            raise RegistryError('%s.fingerprint repeats an earlier entry' % where)
        key = unicodedata.normalize('NFC', name).casefold()
        if key in seen_names:
            raise RegistryError('%s.name repeats an earlier entry' % where)
        slug = sessions.cert_slug(member)   # the login `id:<slug>` of the session of this member
        if slug.casefold() == 'owner':
            raise RegistryError('%s: the account `owner` is the owner of this computer (name or account of a member cannot be it)' % where)
        if slug in seen_slugs:
            raise RegistryError('%s: the login of the member (account, or the name cut to 32 characters) repeats an earlier entry' % where)
        seen_slugs.add(slug)
        seen_prints.add(member['fingerprint'])
        seen_names.add(key)
        members.append(member)
    return {'members': members, 'caFingerprint': ca}


# -- the committed revision --

def _git_env():
    env = {'PATH': os.environ.get('PATH', ''), 'LC_ALL': 'C', 'GIT_TERMINAL_PROMPT': '0', 'GIT_OPTIONAL_LOCKS': '0',
           'GIT_NO_REPLACE_OBJECTS': '1', 'GIT_CONFIG_NOSYSTEM': '1'}
    for name in ('HOME', 'USERPROFILE', 'SystemRoot'):
        if os.environ.get(name):
            env[name] = os.environ[name]
    return env


def _git(cwd, *arguments, timeout=None):
    """The finished `git` process, or None (no git, a timeout). Never a shell; the environment has no `GIT_DIR` and the like."""
    try:
        return subprocess.run(['git', *arguments], cwd=os.fspath(cwd), capture_output=True, env=_git_env(), timeout=timeout or GIT_TIMEOUT,
                              check=False, shell=False)
    except (OSError, subprocess.SubprocessError):
        return None


def _text(process):
    return process.stdout.decode('utf-8', 'replace').strip()


def _same_dir(first, second):
    try:
        return os.path.samefile(first, second)
    except OSError:
        return False


def _committed_bytes(directory, checkout, timeout=None):
    """`(commit, bytes)` of the registry file in `HEAD` of the repository of `checkout`; raises RegistryError with `.state` for no git or no file."""
    top = _git(directory, 'rev-parse', '--show-toplevel', timeout=timeout)
    if top is None or top.returncode or not _same_dir(_text(top), checkout):
        raise _state_error('no-git', 'no-git-checkout', 'the layer is not a git checkout of its own')
    head = _git(directory, 'rev-parse', '--verify', '--quiet', 'HEAD^{commit}', timeout=timeout)
    if head is None or head.returncode or not re.fullmatch(r'[0-9a-f]{40,64}', _text(head)):
        raise _state_error('missing', 'no-commit', 'the layer repository has no commit yet')
    commit = _text(head)
    listing = _git(directory, 'ls-tree', '-z', commit, '--', REGISTRY_PATH, timeout=timeout)
    if listing is None or listing.returncode:
        raise _state_error('no-git', 'git-failed', 'git could not list the committed revision')
    row = listing.stdout.rstrip(b'\0').decode('utf-8', 'replace')
    match = re.fullmatch(r'(\d+) (\w+) ([0-9a-f]{40,64})\t(.*)', row, re.S)
    if not match:
        raise _state_error('missing', 'not-committed', 'the registry file is not in the committed revision')
    mode, kind, blob = match.group(1), match.group(2), match.group(3)
    if kind != 'blob' or mode not in ('100644', '100755'):
        raise _state_error('invalid', 'not-a-regular-file', 'the committed registry is not a regular file (a link or a directory)')
    size = _git(directory, 'cat-file', '-s', blob, timeout=timeout)
    if size is None or size.returncode or not _text(size).isdigit():
        raise _state_error('no-git', 'git-failed', 'git could not read the committed registry')
    if int(_text(size)) > MAX_BYTES:
        raise _state_error('invalid', 'too-large', 'the committed registry is larger than %d bytes' % MAX_BYTES)
    content = _git(directory, 'cat-file', 'blob', blob, timeout=timeout)
    if content is None or content.returncode:
        raise _state_error('no-git', 'git-failed', 'git could not read the committed registry')
    return commit, content.stdout


def _state_error(state, reason, message):
    error = RegistryError(message)
    error.state, error.reason = state, reason
    return error


def _tree_bytes(directory):
    """The bytes of the registry file in the working tree, or None when it is missing; a link or a non-regular file raises RegistryError."""
    path = Path(directory) / REGISTRY_PATH
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return None
    except OSError:
        raise _state_error('dirty', 'unreadable', 'the registry file in the working tree cannot be examined') from None
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise _state_error('dirty', 'not-a-regular-file', 'the registry file in the working tree is a link or not a regular file')
    if info.st_size > MAX_BYTES:
        raise _state_error('dirty', 'too-large', 'the registry file in the working tree is larger than %d bytes' % MAX_BYTES)
    try:
        with open(path, 'rb') as handle:
            return handle.read(MAX_BYTES + 1)
    except OSError:
        raise _state_error('dirty', 'unreadable', 'the registry file in the working tree cannot be read') from None


def read_registry(layer_dir, checkout=None, timeout=None):
    """The registry of the organisation layer in `layer_dir` (the directory with `layer.yaml`; `checkout` = the repository root when the layer lies
    in a subdirectory of it). Returns `{state, reason, message, path, members, caFingerprint, commit}`; `state` is `approved` (the members count),
    `dirty` (the working tree differs from `HEAD`), `missing` (nothing in `HEAD`), `invalid` (the committed file is refused) or `no-git`.
    Only `approved` carries members. `timeout` = the limit of every git call in seconds (default `GIT_TIMEOUT`). It never raises."""
    try:
        directory = Path(layer_dir)
        base = Path(checkout) if checkout is not None else directory
        if not directory.is_dir():
            return _result('missing', 'no-directory', 'the layer directory does not exist')
        commit, committed = _committed_bytes(directory, base, timeout)
        try:
            tree = _tree_bytes(directory)
        except RegistryError as error:
            return _result(error.state, error.reason, str(error), commit=commit[:12])
        # a working tree written with CRLF (`core.autocrlf` of Git for Windows) holds the committed text: the line ending alone is no edit
        if tree is None or tree.replace(b'\r\n', b'\n') != committed.replace(b'\r\n', b'\n'):
            reason = 'deleted-in-tree' if tree is None else 'differs-from-commit'
            return _result('dirty', reason, 'the registry file differs from the committed revision: commit it (or restore it) first', commit=commit[:12])
        try:
            parsed = parse_registry(committed)
        except RegistryError as error:
            return _result('invalid', 'bad-registry', str(error), commit=commit[:12])
        return _result('approved', 'ok', '', commit=commit[:12], **parsed)
    except RegistryError as error:
        return _result(getattr(error, 'state', 'invalid'), getattr(error, 'reason', 'error'), str(error))
    except Exception as error:   # the request path must never fail on a registry
        return _result('invalid', 'unexpected', 'the registry cannot be read (%s)' % error.__class__.__name__)


def find_member(registry, fingerprint):
    """The member of an `approved` registry whose certificate has this SHA-256 fingerprint (any letter case), else None."""
    if not isinstance(registry, dict) or registry.get('state') != 'approved' or not isinstance(fingerprint, str):
        return None
    if not _FINGERPRINT_RE.fullmatch(fingerprint):
        return None
    wanted = fingerprint.lower()
    return next((member for member in registry['members'] if member['fingerprint'] == wanted), None)


# -- the commands --

def _org_layer(overrides, project=None, layer_set=None):
    """`(layer, None)` or `(None, report)`: THE organisation layer (present, no translation, not synthetic). Exactly one counts: none is
    `no-org-layer`, two or more are `ambiguous-org` (which registry would vouch for the team is not guessed). `layer_set` = the layers the server
    resolved at its start for its own project; else they are resolved for `project` (the root of the served project), and only without a
    project for the working directory of the process (the command line)."""
    try:
        if layer_set is None:
            layer_set = layers.resolve_layers(project, layers=list(overrides or []) or None, config=layers.load_machine_config())
    except (layers.LayerError, ValueError, OSError) as error:
        return None, _blocked('layers', str(error))
    found = [layer for layer in layer_set.layers if layer.kind == 'org' and layer.present and not layer.synthetic
             and not layer.is_translation]
    if not found:
        return None, _blocked('no-org-layer', 'there is no organisation layer on this machine (the registry lives in its identity/team.yaml)')
    if len(found) > 1:
        return None, _blocked('ambiguous-org', 'there is more than one organisation layer (%s): the team registry needs exactly one' % ', '.join(layer.id for layer in found))
    return found[0], None


def _blocked(code, reason, status='BLOCKED'):
    return {'schema': SCHEMA, 'status': status, 'code': code, 'reason': reason}


def _member_view(member):
    return {key: member[key] for key in ('name', 'fingerprint', 'added', 'account', 'roles')}


def list_report(overrides=None, layer=None):
    layer, problem = (layer, None) if layer is not None else _org_layer(overrides)
    if problem:
        return problem
    registry = read_registry(layer.root, layer.path)
    return {'schema': SCHEMA, 'status': 'PASS', 'action': 'team-list', 'layer': layer.id, 'registry': {
        'state': registry['state'], 'reason': registry['reason'], 'message': registry['message'], 'path': registry['path'],
        'commit': registry['commit'], 'caFingerprint': registry['caFingerprint'], 'count': len(registry['members']),
        'members': [_member_view(member) for member in registry['members']]}}


def _fingerprint_argument(value):
    """The fingerprint named by the argument: a certificate file (PEM) or 64 hex digits."""
    candidate = Path(value).expanduser()
    if os.path.lexists(candidate):
        pem = team._read_regular(candidate, team.MAX_PEM_BYTES, 'the certificate file')
        return team.certificate_fingerprint(pem)
    return _fingerprint(value, 'the fingerprint')


def check_report(subject, overrides=None, layer=None):
    layer, problem = (layer, None) if layer is not None else _org_layer(overrides)
    if problem:
        return problem
    try:
        fingerprint = _fingerprint_argument(subject)
    except team.TeamError as error:
        return _blocked(error.code, error.message)
    except RegistryError as error:
        return _blocked('bad-argument', '%s (or a certificate file)' % error)
    registry = read_registry(layer.root, layer.path)
    if registry['state'] != 'approved':
        return {'schema': SCHEMA, 'status': 'BLOCKED', 'code': 'registry-' + registry['state'], 'reason': registry['message'] or registry['reason'],
                'layer': layer.id, 'registry': {'state': registry['state'], 'reason': registry['reason']}, 'fingerprint': fingerprint}
    member = find_member(registry, fingerprint)
    report = {'schema': SCHEMA, 'status': 'PASS' if member else 'FAIL', 'action': 'team-check', 'layer': layer.id, 'fingerprint': fingerprint,
              'member': _member_view(member) if member else None, 'registry': {'state': 'approved', 'commit': registry['commit']}}
    if not member:
        report['reason'] = 'the fingerprint is not in the committed registry'
    return report


def render(report, lang):
    if report['status'] == 'FAIL' and report.get('action') == 'team-check':
        return [i18n.t(lang, 'identity.registry.check.notMember', fingerprint=report['fingerprint'])]
    if report['status'] != 'PASS':
        return [i18n.t(lang, 'identity.blocked', reason=report['reason'])]
    if report['action'] == 'team-check':
        member = report['member']
        return [i18n.t(lang, 'identity.registry.check.member', fingerprint=report['fingerprint'], name=member['name'])]
    registry = report['registry']
    lines = [i18n.t(lang, 'identity.registry.list.header', layer=report['layer'], path=registry['path'], state=i18n.t(lang, 'identity.registry.state.' + registry['state'].replace('-git', 'Git')))]
    if registry['state'] != 'approved':
        lines.append(i18n.t(lang, 'identity.registry.list.problem', reason=registry['message'] or registry['reason']))
    else:
        if not registry['members']:
            lines.append(i18n.t(lang, 'identity.registry.list.empty'))
        for member in registry['members']:
            extra = ', '.join(part for part in (member['account'], '/'.join(member['roles'])) if part)
            lines.append(i18n.t(lang, 'identity.registry.list.member', name=member['name'], fingerprint=member['fingerprint'],
                                added=member['added'], extra=' (%s)' % extra if extra else ''))
        if registry['caFingerprint']:
            lines.append(i18n.t(lang, 'identity.registry.list.ca', fingerprint=registry['caFingerprint']))
    lines.append(i18n.t(lang, 'identity.registry.list.hint', path=registry['path']))
    return lines


def _emit(report, as_json):
    if as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        stream = sys.stdout if report['status'] == 'PASS' else sys.stderr
        for line in render(report, identity._text_language()):
            print(line, file=stream)
    return {'PASS': 0, 'FAIL': 1}.get(report['status'], 2)


def cmd_team(args):
    overrides = getattr(args, 'layers', None)
    if args.team_command == 'check':
        return _emit(check_report(args.subject, overrides), args.json)
    return _emit(list_report(overrides), args.json)
