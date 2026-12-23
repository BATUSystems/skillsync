"""The notes of `skillsync doctor` about the team identity by a client certificate (CORE-NOPASS, step B4).

Nothing here starts a server or changes a file. The notes appear only for a project that asks for the team identity: its manifest says
`dashboard.identity.team: true` (a project without the key gets none, whatever the machine config says). They are warnings, never
errors: `dashboard serve` decides by itself whether it starts (BLOCKED with the same reason). The dates of certificates are read from the PEM
in Python (`team.certificate_validity`), without openssl and without the `ssl` module; only the check of the server credentials
(`team.server_credentials_ok`) runs openssl, and only where a `tls` section is set and the openssl command exists.
Messages name keys and paths of the user's own configuration, never a key, a password or a fingerprint.

`check` returns `[(code, where, params)]` (stable codes, `where` = `manifest`, `machine` or `registry`); `findings` renders them as the
`(level, path, reason)` lines of `doctor`.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

from .. import dashboard_listen, i18n
from . import registry, team

EXPIRY_DAYS = 30
MANIFEST_PATH = '.github/.skillsync.yaml'
_PEM_BEGIN = re.compile(rb'-----BEGIN CERTIFICATE-----')


def _identity(section):
    value = section.get('identity') if isinstance(section, dict) else None
    return value if isinstance(value, dict) else {}


def _section_of_machine():
    """`(section, error)`: the `dashboard:` section of the machine config; a file that cannot be read gives `(None, message)`."""
    try:
        return dashboard_listen.machine_section(), None
    except (ValueError, RuntimeError) as error:   # RuntimeError: SKILLSYNC_FORBID_REAL_CONFIG without SKILLSYNC_CONFIG
        return None, str(error)


def _expiry(pem, now, prefix, notes, where, params):
    """Adds the expiry note of the certificate (30 days ahead); True when it has expired already."""
    try:
        _before, after = team.certificate_validity(pem)
    except team.TeamError:
        return False
    if after <= now:
        notes.append((prefix + 'Expired', where, params))
        return True
    if after - now <= EXPIRY_DAYS * 86400:
        notes.append((prefix + 'Expires', where, dict(params, days=int((after - now) // 86400) + 1)))
    return False


def _tls_notes(settings, now, notes):
    cert_path, key_path, ca_path = settings['cert'], settings['key'], settings['ca']
    expired = False
    try:
        expired = _expiry(team._read_regular(cert_path, team.MAX_PEM_BYTES, 'the server certificate'), now, 'server', notes, 'machine', {})
    except team.TeamError:
        pass   # a missing or unreadable file is already the reason of `credentials` (with openssl) or of the start of `serve`
    if team.openssl_path() and not expired:   # an expired certificate has its own note: the same fact is not told twice
        ok, reason = team.server_credentials_ok(cert_path, key_path)
        if not ok:
            notes.append(('credentials', 'machine', {'reason': reason}))
    actual = None
    try:
        data = team._read_regular(ca_path, team.MAX_PEM_BYTES, 'the CA certificate of the team')
    except team.TeamError as error:
        notes.append(('caFile', 'machine', {'reason': error.message}))
        data = None
    if data is not None:
        if len(_PEM_BEGIN.findall(data)) != 1:
            notes.append(('caCount', 'machine', {}))
        else:
            try:
                actual = team.certificate_fingerprint(data)
            except team.TeamError as error:
                notes.append(('caFile', 'machine', {'reason': error.message}))
            _expiry(data, now, 'ca', notes, 'machine', {})
    return actual


def _registry_notes(layer_set, actual, notes):
    layer, problem = registry._org_layer(None, layer_set=layer_set)
    if problem:
        notes.append(('registry' + {'no-org-layer': 'NoOrg', 'ambiguous-org': 'Ambiguous'}.get(problem['code'], 'Layers'), 'registry',
                      {'reason': problem['reason']}))
        return
    found = registry.read_registry(layer.root, layer.path)
    if found['state'] != 'approved':
        suffix = {'dirty': 'Dirty', 'missing': 'Missing', 'invalid': 'Invalid', 'no-git': 'NoGit'}.get(found['state'], 'Invalid')
        notes.append(('registry' + suffix, 'registry', {'layer': layer.id, 'path': registry.REGISTRY_PATH, 'reason': found['message'] or found['reason']}))
    elif actual and found.get('caFingerprint') and found['caFingerprint'] != actual:
        notes.append(('caMismatch', 'machine', {'path': registry.REGISTRY_PATH}))


def check(manifest, layer_set, machine=None, now=None):
    """`[(code, where, params)]` for the team identity of this project on this machine; `[]` where it is not asked for. `machine` = the `dashboard:`
    section of the machine config (None: read it)."""
    notes = []
    manifest = manifest if isinstance(manifest, dict) else {}
    project_on = _identity(manifest.get('dashboard')).get('team') is True
    if not project_on:
        return []   # the project does not ask for the team identity: nothing of it is the business of this project
    if machine is None:
        machine, unreadable = _section_of_machine()
        if unreadable:
            return [('machineUnreadable', 'machine', {'reason': unreadable})]
    now = now if now is not None else datetime.now(timezone.utc).timestamp()
    errors, warnings = dashboard_listen.validate_dashboard(machine, 'dashboard (machine config)')
    for message in errors + warnings:
        notes.append(('machineKeys', 'machine', {'reason': message}))
    if not team.openssl_path():
        notes.append(('noOpenssl', 'machine', {}))
    machine_on = _identity(machine).get('team') is True
    if not machine_on:
        notes.append(('manifestOnly', 'machine', {}))
    try:
        settings = dashboard_listen.tls_settings(machine)
    except ValueError:
        return notes   # the invalid keys are already named by `machineKeys`
    if settings is None:
        if machine_on:
            notes.append(('tlsMissing', 'machine', {}))
        actual = None
    else:
        actual = _tls_notes(settings, now, notes)
    _registry_notes(layer_set, actual, notes)
    return notes


def findings(lang, manifest, layer_set, machine_path, machine=None, now=None):
    """The `(level, path, reason)` lines of `doctor` (all warnings) for `check`."""
    paths = {'manifest': MANIFEST_PATH, 'machine': str(machine_path), 'registry': registry.REGISTRY_PATH}
    return [('warning', paths[where], i18n.t(lang, 'identity.doctor.' + code, **params))
            for code, where, params in check(manifest, layer_set, machine, now)]
