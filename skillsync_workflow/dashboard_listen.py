"""The `dashboard:` setting (machine config and project manifest) that narrows or sets where `dashboard serve` listens.

Keys: `local_only` (true: both sockets on 127.0.0.1), `read_bind`, `approve_bind` (a literal address, `localhost`, `0.0.0.0`
or `::`), the nested `identity` (`team: true|false`, NOPASS part B: the team identity by a client certificate; it counts only when the manifest AND the
machine config both say `true`, see `team_enabled`) and the nested `worktrees` (`exclude`: list of worktree paths, `inactive_days`: integer >= 1, `mode`: `attached` (default) or `auto`;
manifest only, refused in the machine config). Precedence of the sources is flag > manifest > machine config > default (`dashboard_ports.resolve`); within one
source an explicit `read_bind`/`approve_bind` wins over the `local_only` shortcut. The manifest (a repository one may have cloned) can only
NARROW: a non-loopback bind there is refused (BLOCKED, `doctor` error); widening is for a flag or the machine config. `local_only: false` means "no preference"
(it neither widens nor overrides a narrower lower source). Messages name the key, never the offending value.
"""
import ipaddress

from . import dashboard_worktrees, layers
from .common import load_yaml

KNOWN_KEYS = ('local_only', 'read_bind', 'approve_bind', 'worktrees', 'identity')
IDENTITY_KEYS = ('team',)
WORKTREE_KEYS = ('exclude', 'inactive_days', 'mode')
DEFAULT_INACTIVE_DAYS = 7
LOOPBACK_BIND = '127.0.0.1'


def _bind_problem(value):
    if not isinstance(value, str) or not value.strip():
        return 'must be a nonempty address (a literal IP, localhost, 0.0.0.0 or ::)'
    text = value.strip()
    if text == 'localhost':
        return None
    try:
        ipaddress.ip_address(text)
    except ValueError:
        return 'must be a literal IP address, localhost, 0.0.0.0 or ::'
    return None


def _worktrees_errors(value, where):
    """Errors of the nested `worktrees` section (key names only, never values)."""
    if not isinstance(value, dict):
        return [f'{where}: must be a mapping']
    errors = [f'{where}.{key}: unknown key (known: {", ".join(WORKTREE_KEYS)})' for key in value if key not in WORKTREE_KEYS]
    if 'exclude' in value:
        paths = value['exclude']
        if not isinstance(paths, list) or not all(isinstance(item, str) and item.strip() for item in paths):
            errors.append(f'{where}.exclude: must be a list of nonempty path strings')
    if 'inactive_days' in value:
        days = value['inactive_days']
        if isinstance(days, bool) or not isinstance(days, int) or days < 1:
            errors.append(f'{where}.inactive_days: must be an integer >= 1')
    if 'mode' in value and value['mode'] not in dashboard_worktrees.MODES:
        errors.append(f'{where}.mode: must be {" or ".join(dashboard_worktrees.MODES)}')
    return errors


def _identity_errors(value, where):
    """Errors of the nested `identity` section (key names only, never values)."""
    if not isinstance(value, dict):
        return [f'{where}: must be a mapping']
    errors = [f'{where}.{key}: unknown key (known: {", ".join(IDENTITY_KEYS)})' for key in value if key not in IDENTITY_KEYS]
    if 'team' in value and not isinstance(value['team'], bool):
        errors.append(f'{where}.team: must be true or false')
    return errors


def _validate(section, where, manifest=True):
    """`(errors, warnings)` of the shape of a `dashboard:` section."""
    errors, warnings = [], []
    if section is None:
        return errors, warnings
    if not isinstance(section, dict):
        return [f'{where}: must be a mapping'], warnings
    for key in section:
        if key not in KNOWN_KEYS:
            warnings.append(f'{where}.{key}: unknown key (known: {", ".join(KNOWN_KEYS)})')
    if 'local_only' in section and not isinstance(section['local_only'], bool):
        errors.append(f'{where}.local_only: must be true or false')
    for key in ('read_bind', 'approve_bind'):
        if key in section:
            problem = _bind_problem(section[key])
            if problem:
                errors.append(f'{where}.{key}: {problem}')
    if 'identity' in section:
        errors.extend(_identity_errors(section['identity'], f'{where}.identity'))
    if 'worktrees' in section:
        if manifest:
            errors.extend(_worktrees_errors(section['worktrees'], f'{where}.worktrees'))
        else:
            errors.append(f'{where}.worktrees: not allowed in the machine config (set it in the project manifest)')
    return errors, warnings


def _is_loopback(value):
    text = str(value).strip().lower()
    if text in ('localhost', '::1'):
        return True
    try:
        return ipaddress.ip_address(text).is_loopback
    except ValueError:
        return False


def validate_dashboard(section, where='dashboard', narrow_only=False):
    """`(errors, warnings)` for a `dashboard:` section (None = absent = fine). `narrow_only` (the manifest): a bind that is not loopback is an error."""
    errors, warnings = _validate(section, where, manifest=narrow_only)
    if narrow_only and isinstance(section, dict):
        for key in ('read_bind', 'approve_bind'):
            if key in section and not errors_for(errors, where, key) and not _is_loopback(section[key]):
                errors.append(f'{where}.{key}: the manifest may only narrow (loopback); widen with a flag or the machine config')
    return errors, warnings


def errors_for(errors, where, key):
    return [message for message in errors if message.startswith(f'{where}.{key}:')]


def _binds(section, where, narrow_only=False):
    """`(read_bind, approve_bind)` of one source; None = this source has no preference. Raises ValueError (key names only)."""
    errors, _warnings = validate_dashboard(section, where, narrow_only)
    if errors:
        raise ValueError('; '.join(errors))
    if not section:
        return None, None
    shortcut = LOOPBACK_BIND if section.get('local_only') is True else None
    read = section['read_bind'].strip() if 'read_bind' in section else shortcut
    approve = section['approve_bind'].strip() if 'approve_bind' in section else shortcut
    return read, approve


def machine_section():
    """The `dashboard:` section of the machine config (missing file or section: None). A file that exists but cannot be read as a mapping
    is an error (ValueError naming the file, never its content): the narrowing of the machine must not vanish silently."""
    path = layers.config_path()
    try:
        text = path.read_text(encoding='utf-8')
    except FileNotFoundError:
        return None
    except (OSError, UnicodeError):
        raise ValueError(f'machine config {path}: cannot be read; fix it or the dashboard: setting is unknown') from None
    try:
        data = load_yaml(text)
    except Exception:   # also ValueError, KeyError… of a bad tag or date, with the value in the message
        raise ValueError(f'machine config {path}: not valid YAML; fix it or the dashboard: setting is unknown') from None
    if data is None:
        return None
    if not isinstance(data, dict):
        raise ValueError(f'machine config {path}: must be a mapping')
    return data.get('dashboard')


def team_enabled(manifest, machine=None):
    """`(enabled, reason)`: the team identity (a client certificate checked against the registry of the team) is on only when the project manifest
    (`dashboard.identity.team: true`) AND the machine config (the consent of this computer, the same key) both say so. `machine` is the
    `dashboard:` section of the machine config (None: read it). `reason` is None when on, else `manifest-off`, `machine-off`, `both-off` or
    `invalid-config` (a section that cannot be read counts as off, never as an exception: this is asked on the request path)."""
    try:
        project = manifest.get('dashboard') if isinstance(manifest, dict) else None
        section = machine_section() if machine is None else machine
        for where, value in (('manifest', project), ('machine', section)):
            errors, _warnings = validate_dashboard(value, where, narrow_only=where == 'manifest')
            if errors:
                return False, 'invalid-config'
    except (ValueError, OSError, RuntimeError):
        return False, 'invalid-config'

    def on(value):
        identity = value.get('identity') if isinstance(value, dict) else None
        return isinstance(identity, dict) and identity.get('team') is True

    project_on, machine_on = on(project), on(section)
    if project_on and machine_on:
        return True, None
    return False, 'both-off' if not project_on and not machine_on else ('manifest-off' if not project_on else 'machine-off')


def worktree_settings(manifest):
    """`{exclude, inactive_days, mode}` of `dashboard.worktrees` in the manifest (defaults `[]`, 7 and `attached`). Raises ValueError for a bad key or
    value."""
    section = manifest.get('dashboard') if isinstance(manifest, dict) else None
    errors, _warnings = validate_dashboard(section, 'dashboard (manifest)', narrow_only=True)
    if errors:
        raise ValueError('; '.join(errors))
    given = section.get('worktrees') if isinstance(section, dict) else None
    given = given if isinstance(given, dict) else {}
    return {'exclude': [item.strip() for item in given.get('exclude', [])], 'inactive_days': given.get('inactive_days', DEFAULT_INACTIVE_DAYS),
            'mode': given.get('mode', dashboard_worktrees.DEFAULT_MODE)}


def settings(manifest, machine=None):
    """`{read_bind, approve_bind}` (None = default) from the manifest over the machine config, plus `worktrees` (`worktree_settings`)
    when the manifest sets it. Raises ValueError for a bad key or value."""
    machine = machine_section() if machine is None else machine
    project = manifest.get('dashboard') if isinstance(manifest, dict) else None
    machine_read, machine_approve = _binds(machine, 'dashboard (machine config)')
    project_read, project_approve = _binds(project, 'dashboard (manifest)', narrow_only=True)
    result = {'read_bind': project_read or machine_read, 'approve_bind': project_approve or machine_approve}
    if isinstance(project, dict) and 'worktrees' in project:
        result['worktrees'] = worktree_settings(manifest)
    return result


def approve_bind_sources(manifest, machine=None):
    """The sources (`dashboard (manifest)`, `dashboard (machine config)`) that name `approve_bind` themselves (not through `local_only`)."""
    sections = (('dashboard (manifest)', manifest.get('dashboard') if isinstance(manifest, dict) else None),
                ('dashboard (machine config)', machine_section() if machine is None else machine))
    return [where for where, section in sections if isinstance(section, dict) and 'approve_bind' in section]


def blocking_unknown_keys(manifest, machine=None):
    """A message naming the first unknown key of either source (`serve` is BLOCKED by it, as `doctor` warns), else None."""
    for where, section in (('dashboard (machine config)', machine_section() if machine is None else machine),
                           ('dashboard (manifest)', manifest.get('dashboard') if isinstance(manifest, dict) else None)):
        _errors, warnings = validate_dashboard(section, where)
        if warnings:
            return warnings[0]
    return None
