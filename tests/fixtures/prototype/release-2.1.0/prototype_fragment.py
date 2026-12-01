"""Frozen fragment of skillsync 2.1.0 (`skillsync_workflow/prototype.py` and `common.py` at tag v2.1.0): the evaluation of `gate`
and the git merge driver of `merge-comments`, for the compatibility test of CORE-2101-ACCEPTWORD (AK9).

Only the text between the `# >>>` and `# <<<` markers comes from the tag, byte for byte (line range and sha256 of the block on the
marker; `tests/test_skillsync_prototype_release_compat.py` checks them).  The rest is glue, marked `glue:`.  Never update this file
with the generator; see SOURCE.md.
"""
import os
import re
import stat
from datetime import date  # noqa: F401  (the plan branch of prototype_gate, not used by the test)
from pathlib import Path

import yaml  # noqa: F401  (the except clause of _merge_comments_handler)

server = None   # glue: the loader binds the frozen `prototype_server.py` of 2.1.0 (this directory) here


def _settings(root, manifest):
    """glue: stands in for `prototype._settings` (manifest validation is not part of the fragment): `root` of the prototypes."""
    return {'root': Path(root) / manifest['prototype']['root']}


def _driver_directory(prototype_id):
    """glue: what the 2.1.0 function returns when the current directory holds no project (`read_project('.')` fails): None."""
    return None


def safe_report(value):
    """glue: `common.safe_report` only rewrites unsafe characters of strings; the status and the error code stay as they are."""
    return value


EMITTED = []


def emit(report, json_output=False):
    """glue: `common.emit` without printing; the exit code comes from the frozen `exit_code` below."""
    EMITTED.append(report)
    return exit_code(report)


# >>> v2.1.0 skillsync_workflow/prototype.py L55-L55 sha256=0c1a5c4bdac40ff516fda8c9ae2da9404b9893122bad4de9a2fec6a6e5b7a27f
SLUG_PATTERN = re.compile(r'[a-z0-9]+(?:-[a-z0-9]+)*')
# <<<

# >>> v2.1.0 skillsync_workflow/prototype.py L99-L104 sha256=a87130b4c569205e9b75147e29ab7f46c2ed7d41415e533eb2baef01554d3ead
class PrototypeError(ValueError):
    """Refusal of a prototype action (reported as BLOCKED with `reason` and optional `errors`)."""

    def __init__(self, reason, errors=None):
        super().__init__(reason)
        self.errors = errors
# <<<

# >>> v2.1.0 skillsync_workflow/prototype.py L132-L133 sha256=547ff127aa14f63099a161e2adc0211f32c443bb055e8c38f4690440ed1badfe
def valid_slug(slug):
    return isinstance(slug, str) and SLUG_PATTERN.fullmatch(slug) is not None
# <<<

# >>> v2.1.0 skillsync_workflow/prototype.py L989-L1015 sha256=4dc3e01fcd3af2b1bf3767057b631c945148c6f85eb63c5147c2927eeff298cc
def read_regular_bytes(path, limit):
    """Return `(data, reason)`; refuses symlinks, FIFOs, directories and files over `limit` bytes."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return None, 'missing'
    except OSError as error:
        return None, f'unreadable ({error.strerror or error})'
    if stat.S_ISLNK(info.st_mode):
        return None, 'is a symbolic link'
    if not stat.S_ISREG(info.st_mode):
        return None, 'not a regular file'
    if info.st_size > limit:
        return None, 'too large'
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0) | getattr(os, 'O_BINARY', 0)
    try:
        descriptor = server.retry_transient(lambda: os.open(path, flags))   # Windows: refused while the file is being replaced
    except OSError as error:
        return None, f'unreadable ({error.strerror or error})'
    with os.fdopen(descriptor, 'rb') as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode):
            return None, 'not a regular file'
        data = handle.read(limit + 1)
    if len(data) > limit:
        return None, 'too large'
    return data, None
# <<<

# >>> v2.1.0 skillsync_workflow/prototype.py L1055-L1069 sha256=5aa61d6e5a381261e36fa5eeef9b60800b161f3a096fde564f43b8bb92cfe262
def _relative(path, repo):
    relative = Path(path).relative_to(repo).as_posix()
    return relative or '.'


def is_prototype_dir(root, name):
    """Direct, non-symlink subdirectory named like a slug and holding `prototype.json` (any type)."""
    if not valid_slug(name):
        return False
    path = Path(root) / name
    try:
        info = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISDIR(info.st_mode) and os.path.lexists(path / 'prototype.json')
# <<<

# >>> v2.1.0 skillsync_workflow/prototype.py L1631-L1631 sha256=e1aa52a065a9b0b9db76be725dba82834dd8ac25a0a24e6941166fcad8b36062
MAX_COMMENTS_READ = 4 * 20 * 1024 * 1024   # 4 * prototype_server.MAX_FILE_BYTES (tests/test_skillsync_import_budget.py keeps them equal)
# <<<

# >>> v2.1.0 skillsync_workflow/prototype.py L3250-L3255 sha256=64dc38387ca57297084fa0bc70fdce8db343b8fb8e9b24b4d3551487e77b019d
def _server_blocked(error, **extra):
    """BLOCKED report of a `PrototypeServerError` (code, message and details)."""
    report = {'status': 'BLOCKED', 'error': error.code, 'reason': f'{error.code}: {error.message}'}
    report.update(error.details or {})
    report.update(extra)
    return report
# <<<

# >>> v2.1.0 skillsync_workflow/prototype.py L3270-L3271 sha256=3527ede0624432036a5c071d80b4903e0da76a18ec20a5de2559323161d49705
def _store(directory, slug):
    return server.CommentsStore(str(directory), slug)
# <<<

# >>> v2.1.0 skillsync_workflow/prototype.py L3489-L3492 sha256=d00816bbe55303697a0a26f162a8be5500bf8fe176f339788e055f76716da10d
def _blocked(code, reason, **extra):
    report = {'status': 'BLOCKED', 'error': code, 'reason': f'{code}: {reason}'}
    report.update(extra)
    return report
# <<<

# >>> v2.1.0 skillsync_workflow/prototype.py L3726-L3852 sha256=41ef066f0f8f49fe939862b425092128037e2d4a9e63f01c4ca32bd4f40a924d
def prototype_gate(root, manifest, plan=None, slugs=None, phase=None):
    """`gate` (K26): every screen (without `data-prototype-example`) of the named prototypes needs a current
    acceptance.  Prototypes come from the `Prototyp:` lines of the plan header or from `slugs` (under
    `prototype.root`).  PASS; FAIL (exit 1) with `missing: [{slug, path, screen, reason}]` (`brak`,
    `nieaktualna`, `needs_migration`, `brak_ekranow`, `niejednoznaczny_ekran` for a duplicate id or an unclosed screen,
    `writing` with `screen: null` for a prototype with a valid writing marker, even when every screen is accepted); BLOCKED (exit 2) with `error` for a bad plan, line or
    prototype.  A header line `Bramka prototypu: pominięta — <powód> — <osoba>, <RRRR-MM-DD>` turns FAIL into
    PASS with `bypassed`.  Shared by `readiness --plan`.

    Phases: a plan with a `[UI]` phase (table of steps, `plan_phases`) needs a `Prototyp:` line or the bypass
    (else BLOCKED `ui_phase_without_prototype`); `phase` (only with `plan`) must be a known phase id (else BLOCKED
    `unknown_phase`) and a phase without `[UI]` of such a plan passes with an empty `missing` list (or `bypassed` under an owner bypass).  A plan without
    `[UI]` phases keeps the whole-plan result and only gets `phase`.
    """
    repo = Path(root).resolve()
    if bool(plan) == bool(slugs):
        raise PrototypeError('gate needs --plan FILE or one or more prototype slugs (not both)')
    if phase is not None and not plan:
        raise PrototypeError('--phase needs --plan FILE')
    targets, bypass, report = [], None, {}
    phase_info = None
    if plan:
        plan_path = contained(repo, plan)
        text, reason = read_regular_text(plan_path, MAX_GATE_PLAN)
        if text is None:
            return _blocked('plan_unreadable', f'{plan}: {reason}')
        report['plan'] = _relative_or_absolute(plan_path, repo)
        phase_info = parse_plan_phases(text)
        bypasses = 0
        for line in _plan_header(text):
            kind = _gate_line_kind(line)
            if kind == 'prototype':
                match = GATE_PROTOTYPE_LINE.fullmatch(line)
                if not match:
                    return _blocked('invalid_prototype_line', f'Prototyp: line must hold one path: {_show_gate_line(line)}{_invisible_note(line)}')
                if match.group(1) not in targets:
                    targets.append(match.group(1))
            elif kind == 'bypass':
                match = GATE_BYPASS_LINE.fullmatch(line)
                bypasses += 1
                valid_date = False
                if match:
                    try:
                        date.fromisoformat(match.group('date'))
                        valid_date = True
                    except ValueError:
                        pass
                if not match or not valid_date or bypasses > 1:
                    note = _invisible_note(line)
                    return _blocked('invalid_bypass_line', 'expected one line: Bramka prototypu: pominięta — <powód> '
                                    '— <osoba>, <RRRR-MM-DD>' + (f'; got: {_show_gate_line(line)}{note}' if note else ''))
                bypass = {'reason': match.group('reason'), 'by': match.group('by'), 'date': match.group('date')}
        resolved = []
        for value in targets:
            directory = _gate_path(repo, value)
            if directory is None:
                return _blocked('prototype_not_found', f'{value} is not a prototype directory of this project',
                                path=value)
            resolved.append((directory.name, directory))
        ui_phases = phase_info['ui_phases']
        if ui_phases:
            report.update({'phases': phase_info['phases'], 'uiPhases': ui_phases})
        if phase is not None and phase not in phase_info['phases']:
            return {**report, **_blocked('unknown_phase', f'{phase} is not a phase of the plan (known: '
                                         f'{", ".join(phase_info["phases"]) or "none"})')}
        if ui_phases:
            report.update({'phases': phase_info['phases'], 'uiPhases': ui_phases})
            if not targets and bypass is None:
                return {**report, **_blocked('ui_phase_without_prototype', 'the plan has [UI] phases ('
                        f'{", ".join(ui_phases)}) but no Prototyp: line and no bypass line',
                        **({'phase': phase} if phase is not None else {}))}
        if phase is not None:
            report['phase'] = phase
        if ui_phases and phase is not None and phase not in ui_phases and bypass is None:
            report.update({'status': 'PASS', 'prototypes': [], 'missing': [], 'acceptances': [],
                           'note': 'faza bez znacznika [UI]'})
            return report
    else:
        settings = _settings(repo, manifest)
        resolved = []
        for slug in dict.fromkeys(slugs):
            if not is_prototype_dir(settings['root'], slug):
                return _blocked('prototype_not_found', f'no prototype {slug} under {_relative(settings["root"], repo)}',
                                path=slug)
            resolved.append((slug, settings['root'] / slug))
    prototypes, missing, acceptances = [], [], []
    for slug, directory in resolved:
        path = _relative(directory, repo)
        store = _store(directory, slug)
        if store.state() == 'v1':
            prototypes.append({'path': path, 'slug': slug, 'format': 1, 'iteration': None, 'screens': None})
            missing.append({'slug': slug, 'path': path, 'screen': None, 'reason': 'needs_migration'})
            continue
        try:
            fold = store.snapshot().fold
            info = server.screen_hashes(str(directory))
            hashes = info['screens']
        except server.PrototypeServerError as error:
            return _blocked(error.code, f'{path}: {error.message}', path=path)
        except OSError as error:
            return _blocked('prototype_unreadable', f'{path}: {error.strerror or error}', path=path)
        state = server.acceptance_state(fold, hashes, info.get('aliases'))
        prototypes.append({'path': path, 'slug': slug, 'format': 2, 'iteration': fold['currentIteration'],
                           'screens': len(hashes)})
        problems = server.unique_problems(info['ambiguous'])
        if not hashes and not problems:
            missing.append({'slug': slug, 'path': path, 'screen': None, 'reason': 'brak_ekranow'})
        for screen in sorted(hashes, key=server._utf16_key):
            entry = state.get(screen)
            if entry is None:
                missing.append({'slug': slug, 'path': path, 'screen': screen, 'reason': 'brak'})
            elif not entry['valid']:
                missing.append({'slug': slug, 'path': path, 'screen': screen, 'reason': 'nieaktualna'})
            else:
                acceptances.append({'slug': slug, 'screen': screen, 'who': entry['who'], 'at': entry['at'],
                                    'via': entry['via'], 'iteration': entry['iteration']})
        for item in problems:
            missing.append({'slug': slug, 'path': path, 'screen': item['screen'], 'reason': 'niejednoznaczny_ekran'})
        if server.read_writing(str(directory), server.clock_ms(store.clock)) is not None:
            missing.append({'slug': slug, 'path': path, 'screen': None, 'reason': 'writing'})
    status = 'FAIL' if missing and bypass is None else 'PASS'
    report.update({'status': status, 'prototypes': prototypes, 'missing': missing, 'acceptances': acceptances})
    if bypass is not None:
        report['bypassed'] = bypass
    if plan and not resolved and bypass is None:
        report['note'] = 'plan bez linii Prototyp:'
    return report
# <<<

# >>> v2.1.0 skillsync_workflow/prototype.py L4118-L4142 sha256=6b7dea90eee00c039c67c4b3197e5f5ec2ba662fe1bf6f425c0672ba856cd900
def _read_comments_file(path, slug=None):
    data, reason = read_regular_bytes(path, MAX_COMMENTS_READ)
    if data is None:
        raise PrototypeError(f'{path}: {reason}')
    try:
        return server.parse_document(data.decode('utf-8'), slug)
    except UnicodeDecodeError:
        raise PrototypeError(f'{path}: not UTF-8') from None
    except server.CommentsFileError as error:
        raise PrototypeError(f'{path}: {error.message}') from None


def _merge_report(merged, added, directory, extra=None):
    missing = server.missing_iterations(directory, merged) if directory is not None else None
    report = {'status': 'PASS', 'added': len(added), 'total': len(merged), 'missingIterations': missing}
    report.update(extra or {})
    warnings = []
    if missing:
        warnings.append('operations without iterations/<n>/ in the working copy: '
                        + ', '.join(f'{item["type"]} {item["number"]}' for item in missing))
    if missing is None:
        warnings.append('missingIterations not checked: the prototype directory was not found from the current directory')
    if warnings:
        report['warnings'] = warnings
    return report
# <<<

# >>> v2.1.0 skillsync_workflow/prototype.py L4177-L4192 sha256=a9177b7695e4905329b6259fe83a31d9bb7ae0782f5c3fa52109444c9b18aa22
def merge_comments_driver(ancestor, current, other):
    """`merge-comments --driver %O %A %B`: result = A + operations of B missing in A, written to A.
    `prototypeId` comes from the files (B must match A); a conflict leaves A untouched (exit 2)."""
    current_path, other_path = Path(current), Path(other)
    mine = _read_comments_file(current_path)
    theirs = _read_comments_file(other_path)
    if theirs.prototype_id != mine.prototype_id:
        raise PrototypeError(f'prototypeId differs: {mine.prototype_id} (A) and {theirs.prototype_id} (B)')
    try:
        merged, added = server.merge_operations(mine.operations, theirs.operations)
    except server.PrototypeServerError as error:
        return _server_blocked(error)
    if added:
        server.atomic_write_bytes(str(current_path), server.serialize_document(mine.prototype_id, merged).encode('utf-8'))
    return _merge_report(merged, added, _driver_directory(mine.prototype_id),
                         {'slug': mine.prototype_id, 'driver': True})
# <<<

# >>> v2.1.0 skillsync_workflow/prototype.py L5350-L5370 sha256=a4bcc5fe09ba3b75822dc606f310893a208804e818f82db4e2ab90b19dfc3a82
def _merge_comments_handler(args):
    """Both forms of `merge-comments`; the driver form needs no project argument."""
    try:
        if args.driver is not None:
            if args.path is not None or args.slug is not None or args.other is not None:
                raise PrototypeError('merge-comments --driver takes only %O %A %B')
            report = merge_comments_driver(*args.driver)
        else:
            if args.path is None or args.slug is None or args.other is None:
                raise PrototypeError('merge-comments needs <path> <slug> <other-file> (or --driver %O %A %B)')
            root, manifest = read_project(args.path)
            report = merge_comments_prototype(root, manifest, args.slug, args.other)
    except server.PrototypeServerError as error:
        report = _server_blocked(error)
    except PrototypeError as error:
        report = {'status': 'BLOCKED', 'reason': str(error)}
        if error.errors:
            report['errors'] = error.errors
    except (OSError, ValueError, TypeError, RuntimeError, yaml.YAMLError) as error:
        report = {'status': 'BLOCKED', 'reason': str(error) or type(error).__name__}
    return emit(safe_report(report))
# <<<

# >>> v2.1.0 skillsync_workflow/common.py L195-L196 sha256=6ad1050dafb43ad5c93e4328925fbaa66d3f76b774dd7e453db1ff6f46611d0f
def exit_code(report):
    return {'PASS': 0, 'NOT_RUN': 0, 'FAIL': 1, 'BLOCKED': 2, 'TIMEOUT': 3}.get(report.get('status'), 2)
# <<<
