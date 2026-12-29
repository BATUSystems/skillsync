"""Shared local workflow configuration and report helpers."""
from _thread import get_ident
from bisect import bisect_left
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
import copy
import errno
import fnmatch
from functools import lru_cache
import hashlib
import html
import io
import json
import math
import re
import os
from pathlib import Path, PurePosixPath
import stat
import subprocess
import sys
import time
import unicodedata
import yaml

from . import machine_config, mask_sieve, oserrors, secret_words
from .machine_config import LayerError, add_layer_argument
from .secret_words import FLAG_WORD as SECRET_FLAG_WORD, VALUE_PATTERN, WORKDIR_NAMES, environment_name, is_path, mask_token_shapes, secret_key_name, short_pairs  # noqa: F401 (re-exported)
from .secret_words import substituted, traced


def config_file():
    """Machine config path; an empty `SKILLSYNC_CONFIG=` means the default (as `layers.config_path()`)."""
    return Path(os.environ.get('SKILLSYNC_CONFIG') or str(Path.home() / '.config/skillsync/config.yaml'))


# libyaml (`CSafeLoader`) composes nodes by C recursion without a limit: deeply nested input kills the process (measured: segfault),
# where the pure loader raises RecursionError. A text goes to libyaml only when `_yaml_depth_bound` of it is at most this; at this depth
# libyaml needs under 400 KiB of stack (the smallest default among the supported systems is that of a macOS secondary thread, 512 KiB).
# Known difference: from a depth of about 490 the pure loader already raises RecursionError and libyaml still returns the value. A limit
# below that would send ordinary large files with many flow lists to the pure loader (the bound counts every bracket of a text).
YAML_C_DEPTH_LIMIT = 1000
_YAML_BREAKS = re.compile('\r\n|[\r\n\x85\u2028\u2029]')
_YAML_INDICATOR = re.compile('[-?:](?=[ \t\x00]|$)')
# the run of a tag stops at the next `!`, so the search stays linear
_YAML_READ_ALIKE = re.compile(r'[|>][-+0-9]*#|!(?=[\s,\[\]{}\x00]|\Z)|![^\s!,\[\]{}<%]*[,\[\]{}<%]|%YAML')


def _yaml_depth_bound(text):
    """Upper bound of the collection nesting of the YAML `text`, without parsing it.

    Flow: every level needs a `[` or `{`; a `[` can open two (`[a: ...]` is a mapping inside the sequence). Block: a line holds at most two
    collections per column of its indentation (a mapping and a sequence at the column of its key) and opens further ones only with an
    indicator `-`, `?` or `:` followed by a blank or the line end, wherever it stands in the line. Quotes and comments are not looked at,
    so the result can only be too high."""
    block = 0
    for line in _YAML_BREAKS.split(text):
        rest = line.lstrip(' \t\ufeff')
        block = max(block, 2 * (len(line) - len(rest)) + len(_YAML_INDICATOR.findall(rest)))
    return 2 * text.count('[') + text.count('{') + block + 2


def _libyaml_reads_alike(text):
    """False when `text` has something libyaml reads differently from the pure loader (or may), or may nest too deeply for libyaml."""
    return ('\t' not in text                                   # libyaml takes tabs the pure scanner rejects
            and text.find('\ufeff', 1) < 0                     # a BOM after the first character: skipped by libyaml, content for the pure loader
            and _YAML_READ_ALIKE.search(text) is None           # `|#`, `>#`, the lone tag `!`, a tag holding `,[]{}<%`, `%YAML`
            and not ('?' in text and ('[' in text or '{' in text))  # `?` in a flow collection ends a plain scalar only for the pure loader
            and _yaml_depth_bound(text) <= YAML_C_DEPTH_LIMIT)


def load_yaml(stream):
    """`yaml.safe_load` (str, bytes or file object) that parses with libyaml when PyYAML has it. The pure loader reads bytes, every text
    that `_libyaml_reads_alike` rejects and, again, every text on which libyaml raised anything: errors are those of `safe_load`, and
    what only the pure loader accepts keeps its value. `SKILLSYNC_YAML_PURE` (any value but empty and `0`) forces the pure loader.
    The one YAML reader of the product."""
    name = None
    if hasattr(stream, 'read'):
        name = getattr(stream, 'name', '<file>')
        stream = stream.read()

    def source():
        if name is None:
            return stream
        copy_of_file = io.StringIO(stream) if isinstance(stream, str) else io.BytesIO(stream)
        copy_of_file.name = name  # the file named by the error marks
        return copy_of_file

    libyaml = None if os.environ.get('SKILLSYNC_YAML_PURE', '') not in ('', '0') else getattr(yaml, 'CSafeLoader', None)
    if libyaml is not None and isinstance(stream, str) and _libyaml_reads_alike(stream):
        try:
            return yaml.load(source(), Loader=libyaml)
        except Exception:  # noqa: BLE001 - also UnicodeEncodeError, RecursionError…: the pure loader decides, outside this handler
            pass
    return yaml.load(source(), Loader=yaml.SafeLoader)


def read_yaml(path):
    if not Path(path).exists():
        return {}
    data = load_yaml(Path(path).read_text(encoding='utf-8'))
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise ValueError(f'Expected YAML mapping: {path}')
    return data


def read_machine_config_yaml(path):
    """`read_yaml` for the machine config, which holds secrets: every parse or construction error (also ValueError or
    KeyError of a bad tag or date) is a LayerError (a ValueError) that never quotes the file, neither in the message nor
    in the printed chain."""
    try:
        return read_yaml(path)
    except OSError:
        raise
    except Exception as exc:
        raise LayerError(f'Machine config is not a valid YAML mapping: {path} ({type(exc).__name__})') from None


def _read_manifest(path, manifest_file=None):
    """`(root, manifest)`; `manifest_file` (`--manifest PLIK`) replaces `<root>/.github/.skillsync.yaml`: the project
    root stays `path`, the manifest comes from a file outside it (e.g. a public core repository without a manifest)."""
    path = Path(path or '.').expanduser().resolve()
    if manifest_file is not None:
        file = Path(manifest_file).expanduser()
        if not file.is_file():
            raise ValueError(f'--manifest {manifest_file}: not a file')
        if not path.is_dir():
            raise ValueError('--manifest needs a project directory as the path')
        root, manifest_path = path, file
    elif path.is_file():
        if path.name != '.skillsync.yaml':
            raise ValueError('Project file must be .skillsync.yaml')
        root, manifest_path = path.parent.parent, path
    else:
        root, manifest_path = path, path / '.github/.skillsync.yaml'
    if not manifest_path.is_file():
        raise ValueError(f'Missing manifest: {manifest_path}')
    manifest = read_yaml(manifest_path)
    if manifest_file is not None and not isinstance(manifest, dict):
        raise ValueError(f'--manifest {manifest_file}: must be a mapping')
    for section in ('sync', 'instructions', 'tests'):
        if section in manifest and not isinstance(manifest[section], dict):
            raise ValueError(f'{section} must be a mapping')
    if manifest.get('version', 1) != 1:
        raise ValueError('Unsupported manifest version')
    return root, manifest


def read_project(path='.', manifest_file=None):
    """(root, manifest) without resolving layers: commands that never read a layer (`status`, `plan`,
    `claim`, `dispatch`, `checkpoint`...) do not depend on the machine config."""
    return _read_manifest(path, manifest_file)


# Class attribute of `layers.LayerSet`, read from the TYPE and only when it is `True`: the kernel recognises a LayerSet without
# importing the generator, and a mock (which answers every attribute of an instance) does not pass.
LAYERSET_MARKER = '_skillsync_layerset'


def require_layerset(layerset, what='This function'):
    """The `LayerSet` itself; anything else (e.g. a library `Path`) is a TypeError (K1)."""
    if getattr(type(layerset), LAYERSET_MARKER, False) is not True:
        raise TypeError(f'{what} needs a LayerSet (resolve the layers with `load_layer_project`), '
                        f'got {type(layerset).__name__}')
    return layerset


def safe_relative(name, label='path'):
    """`name` as a relative posix path without `..`, backslashes or an absolute prefix (ValueError)."""
    if not isinstance(name, str) or not name or '\\' in name or Path(name).is_absolute() \
            or re.match(r'[A-Za-z]:', name) or '..' in PurePosixPath(name).parts:
        raise ValueError(f'Expected a relative {label}: {name!r}')
    return PurePosixPath(name).as_posix()


def layer_file(layerset, rel):
    """File of the per-file path `rel` from the layer that owns it (later layer wins, links skipped,
    D73), or None when no active layer has it."""
    found = require_layerset(layerset, 'layer_file').resolve(safe_relative(rel))
    return found[1] if found else None


def deep_merge(base, override):
    result = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def _append_review_prototype(result, *levels):
    """`review.prototype` only grows: layers (already appended by `merged_defaults`), then the per-file project settings, then the
    manifest. A project adds items, never removes the core ones. Order: core, layers, project, manifest; duplicates (equal text,
    no normalisation) keep the first occurrence. A level whose value is not a list of nonempty strings (null, a scalar, a map, a
    non-text or empty item) is an error at that level: it is never skipped, because the plain merge would then hand the result to a
    later valid level and lose the core items without a word."""
    items, seen = [], set()
    for level in levels:
        review = level.get('review') if isinstance(level, dict) else None
        if not isinstance(review, dict) or 'prototype' not in review:
            continue
        value = review['prototype']
        if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
            raise ValueError('review.prototype must be a list of nonempty strings')
        for item in value:
            if item not in seen:
                seen.add(item)
                items.append(item)
    if items:
        result.setdefault('review', {})['prototype'] = items


def workflow_config(root, manifest, layerset):
    """Effective workflow settings: merged `workflow/defaults.yaml` of the layers, the per-file
    `workflow/projects/<slug>.yaml` (later layer wins), then the manifest `workflow:`."""
    layerset = require_layerset(layerset, 'workflow_config')
    defaults = layerset.merged_file('workflow/defaults.yaml').data
    override = manifest.get('workflow', {})
    if not isinstance(defaults, dict) or not isinstance(override, dict):
        raise ValueError('workflow must be a mapping')
    project = manifest.get('project', {})
    if not isinstance(project, dict):
        raise ValueError('project must be a mapping')
    name = project.get('name')
    source = {}
    if name is not None:
        if not isinstance(name, str) or not name or '..' in name or name.startswith('/') or '\\' in name:
            raise ValueError('Unsafe project configuration name')
        slug = name.replace('/', '-')
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', slug):
            raise ValueError('Unsafe project configuration slug')
        found = layerset.resolve(f'workflow/projects/{slug}.yaml')
        source = read_yaml(found[1]) if found else {}
        if 'workflow' in source:
            source = source['workflow']
        if not isinstance(source, dict):
            raise ValueError('Project workflow settings must be mapping')
    result = deep_merge(deep_merge(defaults, source), override)
    _append_review_prototype(result, defaults, source, override)
    validate_workflow(result)
    return result


def matches(path, patterns):
    return any(fnmatch.fnmatchcase(str(path), str(pattern)) or (str(pattern).startswith('**/') and fnmatch.fnmatchcase(str(path), str(pattern)[3:])) for pattern in patterns)


_WILDCARD = re.compile(r'[*?\[]')


@lru_cache(maxsize=4096)
def _glob_variants(pattern):
    """The forms of one pattern of `matches` (itself, and without a leading `**/`), compiled once:
    `(form, match, constant beginning)`."""
    forms = (pattern, pattern[3:]) if pattern.startswith('**/') else (pattern,)
    return tuple((form, re.compile(fnmatch.translate(form)).match, _WILDCARD.split(form, maxsplit=1)[0]) for form in forms)


def matches_any(sorted_names, pattern):
    """`any(matches(name, [pattern]) for name in sorted_names)` for a long sorted list of `str`: only the names that start
    with the constant beginning of the pattern are looked at (a pattern that starts with a wildcard looks at all)."""
    for form, match, prefix in _glob_variants(str(pattern)):
        start, end = bisect_left(sorted_names, prefix), len(sorted_names)
        if prefix == form:   # no wildcard: only the name itself
            if start < end and sorted_names[start] == form:
                return True
            continue
        if prefix and prefix[-1] < chr(sys.maxunicode):
            end = bisect_left(sorted_names, prefix[:-1] + chr(ord(prefix[-1]) + 1), start)
        if any(map(match, sorted_names[start:end] if prefix else sorted_names)):
            return True
    return False


def changed_files(root, base=None):
    root = Path(root)
    commands = [['git', 'diff', '--name-only', '-z', base, '--']] if base else [
        ['git', 'diff', '--name-only', '-z', 'HEAD', '--']]
    commands.append(['git', 'ls-files', '--others', '--exclude-standard', '-z'])
    files = set()
    for command in commands:
        process = subprocess.run(command, cwd=root, capture_output=True, timeout=15)
        if process.returncode:
            raise ValueError('Cannot inspect git changes; supply explicit --files')
        files.update(os.fsdecode(x) for x in process.stdout.split(b'\0') if x)
    return sorted(files)


def exit_code(report):
    return {'PASS': 0, 'NOT_RUN': 0, 'FAIL': 1, 'BLOCKED': 2, 'TIMEOUT': 3}.get(report.get('status'), 2)


def emit(report, json_output=False):
    print(json.dumps(redact(report), ensure_ascii=False, indent=2))
    return exit_code(report)


def add_project_arguments(parser):
    parser.add_argument('path', nargs='?', default='.', help='Project directory (default: .)')
    add_layer_argument(parser)
    parser.add_argument('--json', action='store_true', help='Accepted for symmetry; the report is always JSON')


def strings(value, label):
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        raise ValueError(f'{label} must be a list of nonempty strings')
    return value


# Windows: `resolve()` of a path under a directory that a parallel step is creating at this moment can return a transient form
# (seen: `test-run` steps started together, `.skillsync/logs/<id>` reported as outside the project). A real escape is stable,
# so it is reported after the retries; POSIX resolves once.
_RESOLVE_ATTEMPTS = 6 if os.name == 'nt' else 1
_RESOLVE_DELAY = 0.02


def contained(root, path):
    for number in range(1, _RESOLVE_ATTEMPTS + 1):
        base = Path(root).resolve()
        candidate = (base / path).resolve()
        if candidate.is_relative_to(base):
            return candidate
        if number < _RESOLVE_ATTEMPTS:
            time.sleep(_RESOLVE_DELAY * number)
    raise ValueError(f'Path escapes project: {path}')


SMALL_LINK = 4096   # a link that git wrote as text is a tiny file


def _link_candidate(path):
    """A small regular file that is not a link: the only kind of file that can be a link written as text. May raise OSError."""
    return not path.is_symlink() and path.is_file() and path.stat().st_size <= SMALL_LINK


def _small_bytes(path):
    """Bytes of the regular file `path`, or None: not a regular file any more, or longer than SMALL_LINK. Never waits on a FIFO.
    May raise OSError and ValueError."""
    descriptor = os.open(path, os.O_RDONLY | getattr(os, 'O_NONBLOCK', 0) | getattr(os, 'O_BINARY', 0))   # binary: the blob is of the bytes
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            return None
        with os.fdopen(descriptor, 'rb', closefd=False) as handle:
            data = handle.read(SMALL_LINK + 1)
    finally:
        os.close(descriptor)
    return None if len(data) > SMALL_LINK else data


def _written_link(path, fields):
    """True when the index entry `fields` (mode, object id, stage) is a link at stage 0 and the bytes of `path` are exactly its blob. The
    blob id is computed here, like `git hash-object --no-filters`: SHA-1 or SHA-256 by the length of the id of the index. False on any doubt."""
    if len(fields) != 3 or fields[0] != b'120000' or fields[2] != b'0':
        return False
    algorithm = {40: 'sha1', 64: 'sha256'}.get(len(fields[1]))
    if algorithm is None:
        return False
    try:
        data = _small_bytes(path)
        if data is None:
            return False
        digest = hashlib.new(algorithm, b'blob %d\0' % len(data), usedforsecurity=False)   # an object name, not a protection
    except (OSError, ValueError):
        return False
    digest.update(data)
    return digest.hexdigest().encode('ascii') == fields[1]


def checked_out_link(path):
    """True when `path` is a small regular FILE that git tracks as a symlink (mode 120000) AND whose bytes are exactly the blob of the index: git did
    not recreate the link and wrote its target as text (`core.symlinks` off, a Windows checkout or worktree without the right to create links).
    A file that differs from the blob (the user replaced the tracked link with an own file) is not one. `link` replaces such a file, so this
    answer may remove it, and `doctor` names the repair. The same rule as `checked_out_links`, for one file."""
    path = Path(path)
    return path.name in checked_out_links(path.parent, [path.name])


def checked_out_links(directory, names):
    """The names of `names` in `directory` that are links written as text (see `checked_out_link`), asked with ONE `git ls-files` for all of
    them and none when no file can be one. The names are matched EXACTLY with the index entries, byte for byte: a name is never a pathspec
    (`note[1]` is not the link `note1`). An empty set outside git and on any error (the files stay)."""
    directory = Path(directory)
    wanted = {}
    for name in names:
        try:
            if _link_candidate(directory / name):
                wanted[os.fsencode(name)] = name
        except OSError:
            continue
    if not wanted:
        return set()
    try:
        process = subprocess.run(['git', '-C', str(directory), 'ls-files', '-s', '-z'], capture_output=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        return set()
    if process.returncode:
        return set()
    found = set()
    for record in process.stdout.split(b'\0'):
        meta, _tab, entry = record.partition(b'\t')
        name = wanted.get(entry)
        if name is not None and _written_link(directory / name, meta.split()):
            found.add(name)
    return found


def normalize_files(root, files):
    """Project-relative POSIX names of a list of files (changed files from git, `--files`). The containment is checked on the path ITSELF: the
    parent directory is resolved physically (a directory that is a link to the outside is an escape), the last component is not followed, so a
    link that lies in the project (for example a tracked `.github/skills/<skill>` pointing into a layer) is a file of the project, not an escape.
    `contained` (follows every link) stays the check for the paths a command opens."""
    root = Path(root).resolve()
    return [project_file(root, path) for path in files]


def project_file(root, path):
    """Project-relative POSIX name of ONE file of a list (see `normalize_files`); ValueError "Path escapes project" for an escape."""
    root = Path(root).resolve()
    candidate = root / path
    if candidate.name in ('', '.', '..'):   # a directory or a `..` ending: the plain check
        return contained(root, path).relative_to(root).as_posix()
    entry = candidate.parent.resolve() / candidate.name
    if not entry.is_relative_to(root):
        raise ValueError(f'Path escapes project: {path}')
    return entry.relative_to(root).as_posix()


def validate_workflow(config):
    if config.get('version', 1) != 1:
        raise ValueError('Unsupported workflow version')
    for name in ('context', 'routing', 'validation', 'testing', 'readiness', 'review',
                 'environment', 'e2e', 'delivery', 'upgrade', 'skill_profiles', 'guardrails', 'knowledge', 'doctor'):
        if name in config and not isinstance(config[name], dict):
            raise ValueError(f'workflow.{name} must be a mapping')
    checks = config.get('validation', {}).get('checks', [])
    if not isinstance(checks, list):
        raise ValueError('validation.checks must be a list')
    ids = set()
    for check in checks:
        if not isinstance(check, dict):
            raise ValueError('Each validation check must be a mapping')
        identity = check.get('id')
        if not isinstance(identity, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', identity) or identity in ids:
            raise ValueError('Checks require unique safe ids')
        ids.add(identity)
        for key in ('profiles', 'paths', 'resources', 'requires_env', 'requires_executables', 'executables'):
            if key in check:
                strings(check[key], f'check.{key}')
        for key in ('required', 'allow_skips'):
            if key in check and not isinstance(check[key], bool):
                raise ValueError(f'check.{key} must be boolean')
        if 'cwd' in check and not isinstance(check['cwd'], str):
            raise ValueError('check.cwd must be string')
        kind = check.get('kind', 'test')
        if not isinstance(kind, str) or not re.fullmatch(r'[A-Za-z0-9_-]+', kind):
            raise ValueError('check.kind must be safe string')
        timeout = check.get('timeout', 300)
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or not 0 < timeout <= 86400:
            raise ValueError('check.timeout must be finite between 0 and 86400')
        if check.get('success_pattern') is not None:
            if not isinstance(check['success_pattern'], str):
                raise ValueError('success_pattern must be a string')
            try:
                re.compile(check['success_pattern'])
            except re.error as error:
                raise ValueError(f'Invalid success_pattern: {error}') from None
    rules = config.get('routing', {}).get('rules', [])
    if not isinstance(rules, list):
        raise ValueError('routing.rules must be a list')
    for rule in rules:
        if not isinstance(rule, dict):
            raise ValueError('routing rule must be a mapping')
        for key in ('paths', 'topics', 'instructions', 'skills'):
            if key in rule:
                strings(rule[key], f'routing.{key}')
    for section, key in [('readiness', 'risk_paths'), ('review', 'risks')]:
        mapping = config.get(section, {}).get(key, {})
        if not isinstance(mapping, dict):
            raise ValueError(f'{section}.{key} must be a mapping')
        for name, value in mapping.items():
            strings(value, f'{section}.{key}.{name}')
    for section, keys in [('readiness', ('required_sections', 'contract_paths')), ('review', ('core', 'project', 'ui_paths', 'ui_evidence', 'docs_paths', 'docs_checklist', 'prototype', 'prototype_paths'))]:
        for key in keys:
            if key in config.get(section, {}):
                strings(config[section][key], f'{section}.{key}')
    risk_sections = config.get('readiness', {}).get('risk_sections', {})
    if isinstance(risk_sections, dict):
        for key, value in risk_sections.items():
            strings(value, f'readiness.risk_sections.{key}')
    else:
        strings(risk_sections, 'readiness.risk_sections')
    selector = config.get('testing', {}).get('selector')   # types only; the existence of `narrows` is checked by smart-test and test-run
    if selector is not None:
        if not isinstance(selector, dict) or 'command' in selector:
            raise ValueError('testing.selector must be a mapping with argv (command is not allowed)')
        narrows = selector.get('narrows')
        if not isinstance(narrows, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', narrows):
            raise ValueError('testing.selector.narrows must be a check id')
        for key in ('argv', 'run_argv'):
            if not strings(selector.get(key), f'testing.selector.{key}'):
                raise ValueError(f'testing.selector.{key} must be a nonempty list')
        profiles = selector.get('profiles', ['quick'])
        if not isinstance(profiles, list) or any(item not in ('quick', 'final') for item in profiles):
            raise ValueError('testing.selector.profiles must be a subset of quick, final')
        for key in ('timeout', 'run_timeout'):
            value = selector.get(key, 1)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not 1 <= value <= 3600:
                raise ValueError(f'testing.selector.{key} must be a number from 1 to 3600')


SECRET_MIN_LENGTH = 8


def plan_section(text, name):
    """Body of the `## <name>` section of a Markdown document (heading compared without case, up to the next `## ` heading;
    fenced blocks are skipped when looking for headings), stripped of blank lines at both ends; None when the section is absent.
    `name` is one title or a list/tuple of alternative titles (the first heading from the top that matches any of them wins, also an empty one).
    The one reader of plan sections (`## Wynik`, the plan summary): `dashboard`, `status` and the prototype tools use it."""
    names = [name] if isinstance(name, str) else list(name)
    wanted = {' '.join(str(item).split()).lower() for item in names}
    lines, inside, in_fence, body = file_lines(str(text)), False, False, []
    for line in lines:
        if line.lstrip().startswith(('```', '~~~')):
            in_fence = not in_fence
        elif not in_fence and line.startswith('## '):
            if inside:
                break
            inside = ' '.join(line[3:].split()).lower() in wanted
            continue
        if inside:
            body.append(line)
    if not inside:
        return None
    return '\n'.join(body).strip('\n') if '\n'.join(body).strip() else ''


_LINE_END = re.compile(r'\r\n|\r|\n')


def file_lines(text):
    """Lines of the text of a project file, like `str.splitlines()` for CRLF, LF and a lone CR (the line ends of git, editors and
    `render_markdown`), but NEVER at the other characters that `splitlines()` treats as line ends: VT, FF, FS, GS, RS, NEL (U+0085), LS (U+2028)
    and PS (U+2029). Those arrive in text pasted from documents and web pages, stay inside the line and must not cut a step title, a header value, a
    checkpoint or a JSON string. No empty last element after a final line end (as `splitlines()`)."""
    lines = _LINE_END.split(text)
    if lines and lines[-1] == '':
        lines.pop()
    return lines


def detect_eol(text):
    """Line ending of the last line of `text` ("\\r\\n" or "\\n"); LF for an empty text or one without a newline."""
    last_lf = text.rfind("\n")
    return "\r\n" if last_lf > 0 and text[last_lf - 1] == "\r" else "\n"


def append_missing_lines(text, entries, key=None):
    """`text` with the `entries` that are not yet lines of it appended, or None when nothing is missing.

    The existing text stays byte for byte; the added lines use the line ending of the last line (LF for an
    empty text) and a missing final newline is completed in the same style. `key` normalizes lines before
    they are compared (default: exact match)."""
    key = key or (lambda line: line)
    present = {key(line) for line in file_lines(text)}
    missing = [entry for entry in dict.fromkeys(entries) if key(entry) not in present]
    if not missing:
        return None
    eol = detect_eol(text)
    prefix = "" if not text or text.endswith("\n") else eol
    return text + prefix + eol.join(missing) + eol


def decode_text(data, strict=False):
    """Text of the bytes of a file: UTF-16 with a byte order mark (the default output of `>` and `Out-File` in Windows PowerShell 5) is
    decoded as such, anything else as UTF-8; NUL characters are dropped (the renderer drops them too, so a secret that a NUL splits
    would otherwise be glued together again AFTER the masking). Bytes that are not valid text become the replacement character, or, with
    `strict=True`, raise `UnicodeDecodeError` (the readers of `skillsync status` report such a file as a finding, as they always did)."""
    text = data.decode('utf-16' if data[:2] in (b'\xff\xfe', b'\xfe\xff') else 'utf-8', errors='strict' if strict else 'replace')
    return text.replace('\x00', '')


# the user part ends at the first `:` after its first character: a user part that may hold `:` too would be tried again from every `:` of a long word
_URL_CREDENTIALS = re.compile(r'(?i)(https?://)[^/@\s][^/@\s:]*:[^/@\s]+@')
# the value may stand in quotes (`Authorization: "v"`, `{"Authorization": "Basic v"}`, the same with `\"` in serialized JSON): the key and the value take an
# optional quote each, the value stops at a quote, a space or a separator
_AUTHORIZATION = re.compile(r'(?i)(authorization(?:\\*[\x22\x27])?\s*[:=]\s*(?:\\*[\x22\x27])?(?:(?:bearer|basic|digest)\s+)?)[^\s\x22\x27,;]+')
# `Digest` has a list of parameters (`username="x", response="v"`, also in single quotes or with `\"`): all of them are masked, the response and the nonce are the secret part
_AUTHORIZATION_DIGEST = re.compile(r'(?i)(authorization(?:\\*[\x22\x27])?\s*[:=]\s*(?:\\*[\x22\x27])?digest\s+)(?:[\w-]+\s*=\s*(?:\\*\x22[^\x22\r\n]*\x22|\\*\x27[^\x27\r\n]*\x27|\\*[\x22\x27][^\s,;\x22\x27]*|[^\s,;\x22\x27]*)(?:\s*,\s*)?)+')
_BEARER = re.compile(r'(?i)(\bbearer\s+)[^\s\x22\x27,;]+')


_REDACT_ENV_MESSAGE = 'Machine config: redact.env must be a list of non-empty environment variable names'


def redact_env_names(config):
    """The names of the key `redact.env` of the machine config (a list of names of environment variables whose values `redact` masks whatever the
    name), as a set of case-folded names; empty when the key is not there. A wrong type is a `ValueError` with a fixed message (the same one for
    every error, it never quotes the config). `redact` itself never raises on a bad config: see `_configured_redact_env`."""
    section = config.get('redact') if isinstance(config, dict) else None
    if section is None:
        return frozenset()
    if not isinstance(section, dict):
        raise ValueError(_REDACT_ENV_MESSAGE)
    names = section.get('env')
    if names is None:
        return frozenset()
    if not isinstance(names, list) or not all(isinstance(name, str) and name.strip() and '=' not in name and '\0' not in name for name in names):
        raise ValueError(_REDACT_ENV_MESSAGE)
    return frozenset(name.strip().casefold() for name in names)


_REDACT_ENV_CACHE = (None, frozenset())   # ((path, mtime_ns, size) of the last read, the names): one tuple, replaced whole


def _configured_redact_env():
    """The case-folded names of `redact.env` from the machine config, read again only when the file changed (path, mtime and size). Fail-safe: a
    config that is missing, unreadable, forbidden to the tests (`SKILLSYNC_FORBID_REAL_CONFIG`) or wrongly typed never raises here: the string names
    that can be read are used (masking more), the built-in rules stay."""
    global _REDACT_ENV_CACHE
    try:
        path = machine_config.config_path()
        info = os.stat(path)
    except (OSError, RuntimeError):
        return frozenset()
    key = (str(path), info.st_mtime_ns, info.st_size)
    cached = _REDACT_ENV_CACHE
    if cached[0] == key:
        return cached[1]
    names = frozenset()
    try:
        config = read_machine_config_yaml(path)
        try:
            names = redact_env_names(config)
        except ValueError:
            listed = config['redact']['env'] if isinstance(config.get('redact'), dict) and isinstance(config['redact'].get('env'), list) else []
            names = frozenset(name.strip().casefold() for name in listed if isinstance(name, str) and name.strip())
    except Exception:   # an unreadable config: no names, the built-in rules stay; not remembered (a read that failed once is tried again)
        return frozenset()
    _REDACT_ENV_CACHE = (key, names)
    return names


def _windows_environment():
    """`[(name, value)]` of the environment block of this process as Windows keeps it, with the names in the case they were given (`githubPat`):
    `os.environ` upper-cases every name there, so the camelCase of a name (`name_parts`) is gone. The entries that start with `=` (`=C:=C:\\path`, the
    current directories of the drives) are not variables. `ctypes` is imported here, in the one branch that needs it. Raises `OSError` when the block cannot be read."""
    import ctypes
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.GetEnvironmentStringsW.restype = ctypes.c_void_p
    kernel.FreeEnvironmentStringsW.argtypes = [ctypes.c_void_p]
    block = kernel.GetEnvironmentStringsW()
    if not block:
        raise OSError('the environment block cannot be read')
    items, address = [], block
    try:
        while True:
            entry = ctypes.wstring_at(address)
            if not entry:
                break
            address += len(entry.encode('utf-16-le', 'surrogatepass')) + 2   # the bytes of the UTF-16 units (a pair of surrogates is one character here, two units there) and the NUL
            if entry.startswith('='):
                continue
            name, _, value = entry.partition('=')
            items.append((name, value))
    finally:
        kernel.FreeEnvironmentStringsW(block)
    return items


_ENVIRONMENT_BLOCK = []   # `[(reader, snapshot of os.environ, block)]`: the last block read on Windows with the state of `os.environ` it was read in


def _environment_items(snapshot=None):
    """`[(name, value)]` of the environment for the masking. On Windows the names come from the block of the process (original case), and every
    variable that only `os.environ` has is added (it is never fewer variables than before); a block that cannot be read leaves `os.environ` alone.
    The block is read once per state of `os.environ` (the snapshot of its items is the key): a process changes its environment through `os.environ`, so a secret set
    or removed while it runs changes the key and the block is read again. A change made by native code behind `os.environ` is not seen (docs/security.md)."""
    snapshot = tuple(os.environ.items()) if snapshot is None else snapshot   # the caller may hand over the snapshot its key was made from
    items = list(snapshot)
    if sys.platform == 'win32':
        reader = _windows_environment
        memo = _ENVIRONMENT_BLOCK[0] if _ENVIRONMENT_BLOCK else None
        if memo is not None and memo[0] is reader and memo[1] == snapshot:
            native = memo[2]
        else:
            try:
                native = reader()
            except Exception:   # not readable: the names of `os.environ` (upper case) are what there is, and nothing is remembered
                return items
            _ENVIRONMENT_BLOCK[:] = [(reader, snapshot, native)]
        seen = {name.casefold() for name, _ in native}
        return native + [(name, value) for name, value in items if name.casefold() not in seen]
    return items


_SECRETS_MEMO = []   # `[(key, secrets)]`, Windows only: the last result with the state it was computed in (the reader, `redact.env`, the snapshot of `os.environ`)


def _environment_secrets():
    """The secrets of the environment (8+ characters, a name that says so or a name of `redact.env` of the machine config), with the variants for Windows line ends
    and, for a value that holds a hidden character, its form without the hidden characters (when that is 8+ characters too).
    `os.environ` is read at every call; on Windows the result is remembered for the state of `os.environ` and `redact.env` it was computed in (any change of either
    computes it again), and only when the block of the process was read for that very state."""
    found = []
    configured = _configured_redact_env()
    key, snapshot = None, tuple(os.environ.items())   # one snapshot: the key and the items of this result are of the same state
    if sys.platform == 'win32':
        key = (_windows_environment, configured, snapshot)
        memo = _SECRETS_MEMO[0] if _SECRETS_MEMO else None
        if memo is not None and memo[0] == key:
            return list(memo[1])
    for name, secret in _environment_items(snapshot):
        if len(secret) < SECRET_MIN_LENGTH:
            continue
        if name.casefold() in configured or (environment_name(name) and name.upper() != 'PWD'   # the working directory
                                             and not (name.upper() in WORKDIR_NAMES and is_path(secret))):
            found.append(secret)
            if '\n' in secret:   # a multi-line secret (a PEM key) in a file with Windows line ends
                found.append(secret.replace('\n', '\r\n'))
            if not secret.isascii():   # a secret pasted with a hidden character in it (U+200B): its plain form is a secret too, when it is still 8+ characters
                plain = _without_format_characters(secret)
                if plain != secret and len(plain) >= SECRET_MIN_LENGTH:
                    found.append(plain)
                    if '\n' in plain:   # and its form with Windows line ends
                        found.append(plain.replace('\n', '\r\n'))
    block = _ENVIRONMENT_BLOCK[0] if _ENVIRONMENT_BLOCK else None
    if key is not None and block is not None and block[0] is key[0] and block[1] == key[2]:   # the block was read for this very state
        _SECRETS_MEMO[:] = [(key, tuple(found))]
    return found


_NOT_IN_ADDRESS = frozenset('<>()[]{}"\',;:|=/\\@')
_DOMAIN_END = re.compile(r'.*\.[^\W\d_]{2,}')
_CUT_DOMAIN = re.compile(r'[\w.-]*(?=\u2026)')


def _in_address(char):
    return char not in _NOT_IN_ADDRESS and not char.isspace()


def address_pieces(text):
    """`(start, at, end)` of every `user@domain` of `text`: the characters an address may hold on both sides of an `@`, the user not reaching
    into the piece before. One pass: each side is walked once."""
    done, at = 0, text.find('@')
    while at >= 0:
        start = at
        while start > done and _in_address(text[start - 1]):
            start -= 1
        end = at + 1
        while end < len(text) and _in_address(text[end]):
            end += 1
        if start < at and end > at + 1:
            yield start, at, end
            done = at + 1
        at = text.find('@', at + 1)


def address_spans(text):
    """`(start, end)` of every e-mail address of `text`: a domain that ends in a top level name of letters, or a piece of one that a cut text
    ends with. Two addresses written together (`a@example.com+b@example.org`) are both found."""
    spans, done, at = [], 0, text.find('@')
    while at >= 0:
        start = at
        while start > done and _in_address(text[start - 1]):
            start -= 1
        end = at + 1
        while end < len(text) and _in_address(text[end]):
            end += 1
        if start < at:
            found = _DOMAIN_END.match(text, at + 1, end) or _CUT_DOMAIN.match(text, at + 1)
            if found and (found.re is _CUT_DOMAIN or found.end() > at + 1):
                spans.append((start, found.end()))
                done = found.end()
        at = text.find('@', max(at + 1, done))
    return spans


def cut_whole(text, limit):
    """`text[:limit]`, but a cut that would go through an e-mail address drops the whole address: a piece of one is not recognised as an
    address any more, so a later mask (the anonymous view of the status page) would let it through."""
    if len(text) <= limit:
        return text
    if '@' in text:
        pieces = []
        for start, _at, end in address_pieces(text):
            if start >= limit:
                break
            pieces.append((start, end))
        cut = limit
        for start, end in reversed(pieces):   # pieces written together overlap: dropping one may cut into the one before
            if start < cut < end:
                cut = start
        if cut < limit:
            return text[:cut].rstrip()
    return text[:limit]


class WriteRefused(Exception):
    """A `before_write` callback of a writer said no, under the lock of the write: nothing was written."""


# `[thread, secrets, memory]` of the open `secrets_scope`, or None. The thread is kept because a Python that lets a new thread inherit the context of
# its parent (`-X thread_inherit_context`, the default of the free-threaded build) must not hand the old list to it. `memory` maps a whole input
# string to what `_redact` gives for it with that list (`_scope_memory`).
_SECRETS_SCOPE = ContextVar('skillsync_secrets_scope', default=None)


@contextmanager
def secrets_scope():
    """`masking_secrets` (so `redact`) inside uses the environment secrets read once here (also when there are none), in this thread only. For a command that runs
    once and ends, or for one request of a server (opened in the thread of the request around the building of the answer and closed before the
    answer is written to the socket); never around a server, a stream, a `yield` or an `await`. The list of the scope is a tuple (it cannot
    change in place: the memory below trusts it) and is dropped at the exit, so a copy of the context kept from inside reads the environment again.
    With the list the scope keeps a memory of masked strings, so one string is masked once: the key is the whole input string, the value the
    result of `_redact` for it. Only a plain `str` masked in this thread with that very list uses it (`_scope_memory`); only
    `_redact` writes into it, under the string it was given. It is dropped at the exit together with the list."""
    scope = [get_ident(), tuple(_environment_secrets()), {}]
    token = _SECRETS_SCOPE.set(scope)
    try:
        yield
    finally:
        scope[1] = None
        scope[2] = None
        _SECRETS_SCOPE.reset(token)


def masking_secrets():
    """The environment secrets that `redact` masks with now: the list of the open `secrets_scope` of this thread, else read from the
    environment. The list of a scope is a tuple: it cannot be changed. A reader that keys a cache on the secrets takes them from here, so the key
    and the masked text come from one list."""
    scope = _SECRETS_SCOPE.get()
    secrets = scope[1] if scope is not None and scope[0] == get_ident() else None
    return _environment_secrets() if secrets is None else secrets


def redact(value, _key=False):
    """Masks secrets in strings. A secret from the environment is substituted only when it has 8+ characters, in keys and
    in text alike (D6): a short value (the Windows runner has one equal to `root`) must not rename structural keys or
    ordinary words. Pattern-based masking (URL credentials, `Authorization`, `password=`...) has no length floor.
    The environment is read once per call, not once per string (a tree of thousands of strings, the `tests` of the status); inside
    `secrets_scope` it is not read again."""
    return _redact(value, masking_secrets())


def redact_in_full(text):
    """`redact` for one string by the full pass alone: the same secrets (`masking_secrets`) and the same two readings (`_redact_string`), but
    without the window sieve (`mask_sieve`) and without the memory of the scope (`_scope_memory`), which may hold what the sieve gave. For the
    check of an outgoing text (`feedback.secret_findings`): there a wrong "nothing to hide" means a secret that is sent."""
    return _redact_string(text, masking_secrets(), sieve=False)


# What the renderer of the status page may drop or move between the parts of one shown text: the marks of inline Markdown (`` ` * _ ~ ``), the
# angle brackets (the prefix of a quoted line, an autolink) and, below, any white space (the edges of a code span, the prefix of a quote, the
# lines of a paragraph that it joins). A secret of the environment is also looked for without them, so a form of a secret is searched for only
# when it keeps `SECRET_MIN_LENGTH` characters (D6): a secret made mostly of them would otherwise hide every occurrence of an ordinary word.
_RENDER_DROPPED = '`*_~<>'


def _search_form(text):
    """`text` without the hidden characters, the characters of `_RENDER_DROPPED` and any white space (Unicode white space included: what
    `str.split`, `str.strip` and the `\\s` of the renderer take). It is the text of the positions `_kept_positions` gives. The marks go with
    `str.replace`, one per mark: `str.translate` with a table works character by character on a text outside ASCII, and on long plans that step
    took ten times longer (the whole form about twice as long)."""
    text = _without_format_characters(text)
    for mark in _RENDER_DROPPED:
        text = text.replace(mark, '')
    return ''.join(text.split())


def _kept_positions(text):
    """The positions of `text` whose characters `_search_form` keeps, in order: a place found in the search form is mapped back to the source
    through them, so the two must keep the same characters (a test compares them)."""
    return [position for position, char in enumerate(text)
            if char not in _RENDER_DROPPED and not char.isspace() and (char.isascii() or not _hidden_char(char))]


def redact_markdown_source(text):
    """`redact` for the Markdown SOURCE of a document that is rendered afterwards. The renderer drops marks, white space and the prefixes of
    quoted lines and joins what lies around them, so a secret from the environment that they split in the source is in one piece in the shown
    text (and in the id of a heading), and a shorter secret that stands whole in one element would hide only its own part of a longer one. The
    environment secrets are therefore looked for also in the search form of the source (`_search_form`: without the characters the renderer
    may drop, without any white space and without the hidden characters), read the same way. The search does not follow the syntax of the
    renderer, so a new way to split a secret with those characters is covered as well; at worst it masks more than the renderer would join.
    Each place found is mapped back to the source, joined with the places found in the source as it is, and replaced there by one
    `[REDACTED]` (what lies inside it goes with it). Then the text is masked like in `redact`."""
    secrets = masking_secrets()
    forms = [form for form in (_search_form(secret) for secret in secrets) if len(form) >= SECRET_MIN_LENGTH]
    if not forms:
        return _redact(text, secrets)
    # the cheap look: no map of positions for a text whose search form holds no form of a secret (the form of the text is made once)
    plain = _search_form(text)
    if not any(form in plain for form in forms):
        return _redact(text, secrets)
    kept = _kept_positions(text)
    found = _secret_spans(''.join(text[position] for position in kept), forms)
    spans = [(kept[start], kept[end - 1] + 1) for start, end in found]
    return _redact(_masked_spans(text, _joined_spans(spans + _secret_spans(text, secrets))), secrets)


def write_all(fd, data):
    """Every byte of `data` to the descriptor: `os.write` may take a part of it (OSError when the rest cannot be written)."""
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        if written <= 0:
            raise OSError('short write')
        view = view[written:]


def append_line(fd, line):
    """Append `line` to a file opened with `O_APPEND`, under the lock of its writers: the whole line or nothing (a part is cut off again)."""
    size = os.fstat(fd).st_size
    try:
        write_all(fd, line)
        os.fsync(fd)
    except OSError:
        try:
            os.ftruncate(fd, size)
        except OSError:
            pass
        raise


def _scope_memory(secrets):
    """The memory of masked strings of the open `secrets_scope` when it belongs to this thread and `secrets` is its very list (an equal list
    is another one: it may be read at another time or hold more values), else None."""
    scope = _SECRETS_SCOPE.get()
    if scope is None or scope[0] != get_ident() or secrets is not scope[1]:
        return None
    return scope[2]


def _redact(value, secrets):
    if isinstance(value, dict):
        return {_redact(key, secrets): _redact_html(item, secrets) if is_html_field(key, item) else _redact(item, secrets)
                for key, item in value.items()}
    if isinstance(value, list):
        return [_redact(item, secrets) for item in value]
    if isinstance(value, tuple):
        return tuple(_redact(item, secrets) for item in value)
    if not isinstance(value, str):
        return value
    memory = _scope_memory(secrets) if type(value) is str else None
    if memory is None:
        return _redact_string(value, secrets)
    masked = memory.get(value)
    if masked is None:
        masked = memory[value] = _redact_string(value, secrets)
    return masked


def _redact_string(value, secrets, sieve=True):
    if not value.isascii() and _HIDDEN_HINT.search(value):   # a secret behind hidden characters (zero-width space, bidi controls, variation selectors...): the key or the value is read without them
        plain = _without_format_characters(value)
        if plain != value:
            masked = _mask_text(plain, [*secrets, *(clean for clean in map(_without_format_characters, secrets))], sieve=sieve)   # a secret that holds such a character itself is read without it too
            if masked != plain:
                return masked   # something was found behind the format characters: the result has none of them
    return _mask_text(value, secrets, sieve=sieve)


# A field of an answer that holds HTML of the renderers of the status page (`html`, `moreHtml`, `titleHtml`...): a text substitution over
# it would take a quote or a tag with the value it hides and so write markup of its own.
_HTML_PART = re.compile(r'(<[^<>]*>)')
_HTML_ATTRIBUTE = re.compile(r'(\s[A-Za-z][\w:-]*=")([^"]*)(")')
_HTML_BLOCK = re.compile(r'</?(?:p|br|li|ul|ol|div|table|thead|tbody|tr|th|td|blockquote|pre|hr|h[1-6])\b[^<>]*>')
_HTML_BLOCKS = re.compile('(' + _HTML_BLOCK.pattern + ')')
_HTML_ID = re.compile(r' id="[^"]*"')


def is_html_field(key, value):
    return isinstance(value, str) and isinstance(key, str) and (key in ('html', 'moreHtml') or key.endswith('Html'))


def map_html(rendered, change):
    """`change(text) -> text` over the text nodes and the attribute values of HTML whose own text holds no bare `<` or `>` (the renderers
    escape them): every part is unescaped, changed and escaped again, so no change reaches the markup. An unchanged part stays as it was."""
    parts = _HTML_PART.split(rendered)
    for index, part in enumerate(parts):
        if index % 2:   # a tag
            def attribute(found):
                value = html.unescape(found.group(2))
                changed = change(value)
                return found.group(0) if changed == value else found.group(1) + html.escape(changed, quote=True) + found.group(3)
            parts[index] = _HTML_ATTRIBUTE.sub(attribute, part)
        elif part:
            value = html.unescape(part)
            changed = change(value)
            if changed != value:
                parts[index] = html.escape(changed, quote=False)
    return ''.join(parts)


def visible_html_text(rendered):
    """The text a reader sees in HTML of the renderers: inline tags join what is around them, a block tag ends a line."""
    return html.unescape(_HTML_PART.sub('', _HTML_BLOCK.sub('\n', rendered)))


def _hidden_char(char):
    """Whether a display hides `char` (the characters `_without_format_characters` drops)."""
    return bool(_INVISIBLE.fullmatch(char)) or unicodedata.category(char) == 'Cf'


def _crossing_cut(fragment, secrets):
    """`(fragment, cut)` for the HTML between two block tags: every occurrence of an environment secret that runs over more than one of its text
    parts (`a<b>b</b>c`: they join in the visible text) is masked, `[REDACTED]` in the part where it starts and nothing of it in the following
    parts; `cut` says whether there was one. The occurrences are looked for as `_redact` reads a text: when the joined text holds a hidden
    character, without the hidden characters (and with the secrets read without them too), so a hidden character inside a secret neither hides
    it nor stays inside the mask. An occurrence inside one part is left to the masking of that part."""
    parts = _HTML_PART.split(fragment)
    texts = [html.unescape(part) for part in parts[0::2]]
    joined = ''.join(texts)
    if not joined.isascii() and _HIDDEN_HINT.search(joined):
        kept = [position for position, char in enumerate(joined) if not _hidden_char(char)]
        plain = ''.join(joined[position] for position in kept)
        found = _secret_spans(plain, [*secrets, *map(_without_format_characters, secrets)])
        spans = [(kept[start], kept[end - 1] + 1) for start, end in found]
    else:
        spans = _secret_spans(joined, secrets)
    bounds, at = [], 0
    for text in texts:
        bounds.append((at, at + len(text)))
        at += len(text)
    cuts = [[] for _ in texts]   # per text part: (local start, local end, mask here) of disjoint spans, in order
    for start, end in spans:
        touched = [number for number, (low, high) in enumerate(bounds) if low < end and start < high]
        if len(touched) < 2:
            continue
        for number in touched:
            low, high = bounds[number]
            cuts[number].append((max(start, low) - low, min(end, high) - low, number == touched[0]))
    if not any(cuts):
        return fragment, False
    for number, (text, cut) in enumerate(zip(texts, cuts)):
        if cut:
            pieces, done = [], 0
            for low, high, mask in cut:
                pieces += [text[done:low], '[REDACTED]' if mask else '']
                done = high
            parts[2 * number] = html.escape(''.join(pieces) + text[done:], quote=False)
    return ''.join(parts), True


def _redact_html(rendered, secrets):
    """The HTML with its secrets masked part by part. A secret that formatting splits between parts (`to**ken**=x`) shows only in the visible
    text between two block tags: that block alone becomes its text, masked, without any inline markup of the source, and the tag before it
    loses its id (the id of a heading repeats its words). A block with an environment secret that runs from one part into the next becomes its
    masked text the same way, with that secret masked first (`_crossing_cut`): masking the parts one by one would let a shorter secret in one part
    hide it, and an id or a link of the block could still spell it."""
    change = lambda text: _redact(text, secrets)   # noqa: E731
    blocks = _HTML_BLOCKS.split(rendered)
    for index, block in enumerate(blocks):
        if index % 2:   # a block tag: only its attribute values
            blocks[index] = map_html(block, change)
            continue
        fragment, cut = _crossing_cut(block, secrets)
        masked = map_html(fragment, change)
        visible = html.unescape(_HTML_PART.sub('', masked))
        shown = _redact(visible, secrets)
        if cut or shown != visible:
            blocks[index] = html.escape(shown, quote=False)
            if index:
                blocks[index - 1] = _HTML_ID.sub('', blocks[index - 1])
        else:
            blocks[index] = masked
    return ''.join(blocks)


# A cheap first look for the known blocks of the category Cf (a Polish text has none of them, so the per-character filter below does not run for it);
# the exact test is `unicodedata.category(char) == 'Cf'` in `_without_format_characters`.
_FORMAT_HINT = re.compile('[\u00ad\u0600-\u0605\u061c\u06dd\u070f\u0890\u0891\u08e2\u180e\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\ufff9-\ufffb'
                          '\U000110bd\U000110cd\U00013430-\U0001343f\U0001bca0-\U0001bca3\U0001d173-\U0001d17a\U000e0001\U000e0020-\U000e007f]')


# Default_Ignorable_Code_Point characters outside the category Cf, which a display hides all the same (so a secret can be split by one): the combining
# grapheme joiner, the Hangul fillers, the Khmer inherent vowels, the Mongolian free variation selectors, the variation selectors (FE00-FE0F and the
# supplement E0100-E01EF), the halfwidth Hangul filler and the code points that Unicode reserves as default ignorable but has not assigned (U+2065,
# U+FFF0-FFF8, U+E0000, U+E0002-E001F, U+E0080-E00FF, U+E01F0-E0FFF). Written as a table, not read from `unicodedata` (it has no such property).
_INVISIBLE = re.compile('[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180d\u180f\u2065\u3164\ufe00-\ufe0f\uffa0\ufff0-\ufff8'
                        '\U000e0000\U000e0002-\U000e001f\U000e0080-\U000e00ff\U000e0100-\U000e01ef\U000e01f0-\U000e0fff]')
# the quick look of `_redact`: any hidden character, of the category Cf or of the table above
_HIDDEN_HINT = re.compile(_FORMAT_HINT.pattern[:-1] + _INVISIBLE.pattern[1:])


def _without_format_characters(text):
    """`text` without the characters a display hides: the category Cf (zero width space and joiner, bidi controls, soft hyphen, byte order mark)
    and the table `_INVISIBLE`. The per-character filter runs only when the quick look for Cf finds something (a text with emoji has U+FE0F, not Cf)."""
    text = _INVISIBLE.sub('', text)
    if _FORMAT_HINT.search(text):
        return ''.join(char for char in text if unicodedata.category(char) != 'Cf')
    return text


def _mask_text(text, secrets, sieve=True):
    """`text` with everything secret in it masked: the stages of `_run_stages`, nothing recorded. `sieve=False`: never on windows."""
    return _run_stages(text, secrets, None, sieve)


def _mask_stages(text, secrets):
    """`(masked, stages)`: the result of `_mask_text` and, for every stage in the order they run, `(name, input, spans)` (`secret_words.traced`):
    the spans of what the stage replaced, in the coordinates of the text the stage was given (in the second round after CSI sequences that text
    holds separators, see `mask_token_shapes`). A stage that did not run has no spans. The inputs hold the secrets in the open: never log or store the
    stages, and do not keep them after the call that needs them."""
    trace = []
    return _run_stages(text, secrets, trace), trace


def _run_stages(text, secrets, trace, sieve=True):
    """The one pipeline of the masking: `secrets`, `_STAGES_BEFORE_SHAPES`, the token shapes and private key blocks (`mask_token_shapes`),
    `_STAGES_AFTER_SHAPES`. A long text goes through the same stages on windows of lines (`mask_sieve`, the same result), unless a `trace` is
    recorded or the sieve gives up; then everything behind the secrets runs over the whole text. With `sieve=False` it always does, and nothing of
    `mask_sieve` is read or called (`redact_in_full`). Every step that masks behind the secrets must be a stage of a catalogue (`_STAGES_BEFORE_SHAPES`,
    `TOKEN_SHAPES`, `_STAGES_AFTER_SHAPES`): the sieve runs the catalogues, so a step written straight into this function would be missing in long texts.

    Each pattern runs only when the text holds what every match of it must hold (a sieve, much cheaper than the search).
    The words of the sieves here are looked for in `text.casefold()`, never `lower()`: with `(?i)` the long s matches `s` and the Kelvin sign `k`
    (`mask_sieve` needs `lower()`, which keeps the length, and gives up on a text with such a letter).
    No word may hold the letter `i`: the dotless and the dotted I match it, and `casefold` keeps the first and adds a combining dot to the second. The sieves read the
    text that the patterns read (after the secrets and the format characters are gone), whole, never line by line (a match may span lines).
    The folded text is taken once: a replacement only puts `[REDACTED]` in place of a part, which makes no new word of a sieve."""
    long_text = sieve and trace is None and len(text) > mask_sieve.THRESHOLD
    text = _mask_secrets(text, secrets, None if trace is None else traced(trace, 'secrets', text))
    if long_text:
        masked = mask_sieve.sieved(text, _sieve_stages)
        if masked is not None:
            return masked
    elif sieve and trace is None:
        mask_sieve.count(('path', 'short'))
    for name, runs, mask in _STAGES_BEFORE_SHAPES:
        spans = None if trace is None else traced(trace, name, text)
        if runs(text, None, None):
            text = mask(text, spans)
    text = mask_token_shapes(text, trace=trace)
    folded = text.casefold()   # needed by the `Bearer` sieve also without a delimiter
    delimited = ':' in text or '=' in text
    for name, runs, mask in _STAGES_AFTER_SHAPES:
        spans = None if trace is None else traced(trace, name, text)
        if runs(text, folded, delimited):
            text = mask(text, spans)
    return text


# The catalogue of the stages of `_run_stages` besides the secrets and the token shapes: `(name, runs, mask)`. `runs(text, folded, delimited)` is the
# sieve, asked about the whole text (`folded` and `delimited` are those of the text behind the token shapes; None before them); `mask(text, spans)`
# runs the stage over the text it is given (`substituted`: `spans` is a list or None). Both read the patterns when called.
_STAGES_BEFORE_SHAPES = (
    ('url', lambda text, folded, delimited: '://' in text and '@' in text,
     lambda text, spans: substituted(_URL_CREDENTIALS, r'\1[REDACTED]@', text, spans)),
)
_STAGES_AFTER_SHAPES = (
    ('authorization-digest', lambda text, folded, delimited: delimited and 'author' in folded,
     lambda text, spans: substituted(_AUTHORIZATION_DIGEST, r'\1[REDACTED]', text, spans)),
    ('authorization', lambda text, folded, delimited: delimited and 'author' in folded,
     lambda text, spans: substituted(_AUTHORIZATION, r'\1[REDACTED]', text, spans)),
    ('bearer', lambda text, folded, delimited: 'bearer' in folded,
     lambda text, spans: substituted(_BEARER, r'\1[REDACTED]', text, spans)),
    # every key of `_SECRET_KEY_VALUE` holds one of these words (a new key there needs its word here)
    ('key-value', lambda text, folded, delimited: delimited and ('passw' in folded or 'token' in folded or 'secret' in folded or 'key' in folded),
     lambda text, spans: substituted(_SECRET_KEY_VALUE, _mask_value, text, spans)),
    ('short-pairs', lambda text, folded, delimited: True, lambda text, spans: _mask_short_pairs(text, spans)),
)


# The patterns each stage of the catalogue reads, for the pins of `mask_sieve.RULES`: a stage that is not listed here, or whose patterns are not the
# ones its rule was written for, switches the sieve off.
_STAGE_PATTERNS = {
    'url': lambda: (_URL_CREDENTIALS,),
    'authorization-digest': lambda: (_AUTHORIZATION_DIGEST,),
    'authorization': lambda: (_AUTHORIZATION,),
    'bearer': lambda: (_BEARER,),
    'key-value': lambda: (_SECRET_KEY_VALUE,),
    'short-pairs': lambda: secret_words.short_pair_patterns(),
}


def _sieve_stages():
    """The stages of `_run_stages` behind the secrets (the first round of the token shapes: a text with a CSI sequence never gets here) as
    `mask_sieve` takes them: `(name, run, patterns)`."""
    def listed(catalogue):
        return [(name, mask, _STAGE_PATTERNS[name]() if name in _STAGE_PATTERNS else None) for name, _runs, mask in catalogue]
    return [*listed(_STAGES_BEFORE_SHAPES), *secret_words.shape_stages(), *listed(_STAGES_AFTER_SHAPES)]


def _secret_spans(text, secrets):
    """The sorted `(start, end)` spans of `text` that hold a secret: every occurrence of every secret (each secret without overlapping itself,
    like `str.replace`), occurrences that overlap joined into one span; occurrences that only touch stay separate spans. An empty secret is skipped."""
    found = []
    for secret in secrets:
        if not secret:
            continue
        at = text.find(secret)
        while at >= 0:
            found.append((at, at + len(secret)))
            at = text.find(secret, at + len(secret))
    return _joined_spans(found)


def _joined_spans(found):
    """The sorted `(start, end)` spans of `found`, spans that overlap joined into one; spans that only touch stay separate."""
    spans = []
    for begin, finish in sorted(found):
        if spans and begin < spans[-1][1]:   # overlaps the open span
            spans[-1] = (spans[-1][0], max(spans[-1][1], finish))
        else:
            spans.append((begin, finish))
    return spans


def _mask_secrets(text, secrets, spans=None):
    """`text` with every occurrence of every secret as `[REDACTED]`, whatever the order of `secrets`. The occurrences are all found in the
    text as given (each secret without overlapping itself, like `str.replace`), and occurrences that overlap become one mask: replacing one
    secret after another would let a shorter secret that is a part of a longer one (or that overlaps it in the text) uncover the rest of it.
    Occurrences that only touch stay separate masks, so a text without overlaps reads as before. A list `spans` receives what is replaced."""
    found = _secret_spans(text, secrets)
    if spans is not None:
        spans.extend(found)
    return _masked_spans(text, found) if found else text


def _masked_spans(text, spans):
    """`text` with each of the sorted disjoint `spans` as `[REDACTED]`."""
    pieces, done = [], 0
    for start, end in spans:
        pieces += [text[done:start], '[REDACTED]']
        done = end
    pieces.append(text[done:])
    return ''.join(pieces)


def _mask_short_pairs(text, spans=None):
    """The values of the `pat` / `pwd` pairs (`secret_words.short_pairs`), masked AFTER the long keys: an empty `pat=` must not take the name of the
    next key and leave its value in the open. A list `spans` receives the `(start, end)` of every pair."""
    pieces, done = [], 0
    for start, begin, end in short_pairs(text):
        pieces += [text[done:start], _masked_pair(text[start:begin], text[begin:end])]
        if spans is not None:
            spans.append((start, end))
        done = end
    return ''.join(pieces) + text[done:] if pieces else text


# Key names whose value is masked: `password`, `passwd`, `token`, `secret`, `api_key`/`api-key`/`apikey`, `secret_key`, `access_key`,
# `private_key` (a longer name that ends in one of them, e.g. `client_secret`, matches too). After the key: an optional quote (JSON),
# `=` or `:`, and a value (`secret_words.VALUE_PATTERN`). The short keys `pat` and `pwd`: `secret_words.short_pairs`.
_SECRET_KEY_VALUE = re.compile(
    r'(?im)((?:password|passwd|token|secret|api[-_]?key|secret[-_]?key|access[-_]?key|private[-_]?key)[\x22\x27]?\s*[=:]\s*)' + VALUE_PATTERN)


def _mask_value(match):
    return _masked_pair(match.group(1), match.group(0)[len(match.group(1)):])


def _masked_pair(head, value):
    quote = value[0] if value[:1] in ('"', "'") else ''
    escapes = len(value) - len(value[:-1].rstrip('\\')) - 1 if quote and len(value) > 1 else 0   # backslashes right before the last character
    closed = bool(quote) and len(value) > 1 and value.endswith(quote) and escapes % 2 == 0   # an unterminated quote masks the rest of the line and adds no closing one
    return f'{head}{quote}[REDACTED]{quote if closed else ""}'


# Mirrors the constants of `projectcfg.py` (a test keeps them identical).
WORKFLOW_SKILL = 'feature'
LEGACY_WORKFLOW_SKILL = 'agentflow'
WORKFLOW_COMPANIONS = ('workflow', 'pre-implement', 'smart-test', 'bugfix', 'codereview')
# Removed skills kept as manifest aliases (mirror of `projectcfg:REMOVED_SKILL_ALIASES`).
REMOVED_SKILL_ALIASES = {'go-jira': 'acli'}
# Renamed skills whose old name resolves to the new one only while NO layer ships the old name any more:
# a layer that still has `skills/status-board` keeps it (and `prune_managed` keeps its links) until the layer
# is updated. Single source for both expanders: `projectcfg.py:expand_skills` imports it from here.
CONDITIONAL_SKILL_ALIASES = {'status-board': 'dashboard'}


def conditional_skill_alias(name, available):
    """`name` after a conditional rename: the new name when the old one is in no layer and the new one is."""
    target = CONDITIONAL_SKILL_ALIASES.get(name)
    if target is not None and name not in available and target in available:
        return target
    return name
# Renamed roles kept as manifest aliases for one release (mirror of `skillsync:RENAMED_ROLE_ALIASES`).
RENAMED_ROLE_ALIASES = {'Explore': 'explore'}


def _name(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,79}', value) or '..' in value:
        raise ValueError('Expected a safe profile/rule/revision identifier')
    return value


def resolve_profile_skills(manifest, library, root=None):
    """Skills of the selected profiles (merged from `workflow/skill-profiles.yaml` + `.d/` of all layers).
    `library`: `LayerSet` (`projectcfg:expand_skills` wraps its `Path` form with `as_layerset` first)."""
    layerset = require_layerset(library, 'resolve_profile_skills')
    config = workflow_config(Path(root or '.'), manifest, layerset).get('skill_profiles', {})
    selected = strings(config.get('selected', []), 'skill_profiles.selected')
    if not selected:
        return []
    catalog = layerset.merged_file('workflow/skill-profiles.yaml').data
    if catalog.get('version') != 1 or not isinstance(catalog.get('profiles'), dict):
        raise ValueError('Missing or invalid skill profile catalog')
    result = []
    for name in selected:
        _name(name)
        if name not in catalog['profiles']:
            raise ValueError('Unknown skill profile: ' + name)
        for skill in strings(catalog['profiles'][name], 'profile skills'):
            _name(skill)
            if not layerset.providers(f'skills/{skill}/SKILL.md'):
                raise ValueError('Profile references missing skill: ' + skill)
            if skill not in result:
                result.append(skill)
    return result


def expand_project_skills(manifest, layerset):
    """Expanded skill list (mirror of `projectcfg:expand_skills`) for a `LayerSet`.
    Skills = union of `skills/<n>/SKILL.md` across the layers."""
    layerset = require_layerset(layerset, 'expand_project_skills')
    specs = strings(manifest.get('skills', []), 'skills') + resolve_profile_skills(manifest, layerset)
    config = read_machine_config_yaml(config_file())
    tags = config.get('tags', {})
    if not isinstance(tags, dict):
        raise ValueError('Skill tags must be a mapping')
    available = layerset.skill_names(require_skill_md=True)
    expanded = []
    for spec in specs:
        if spec.startswith('@'):
            names = strings(tags.get(spec[1:], []), f'tag {spec}')
        elif '*' in spec or '?' in spec:
            names = [name for name in available if fnmatch.fnmatch(name, spec)
                     and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', name) and '..' not in name]  # unsafe: skipped
        else:
            names = [spec]
        for name in names:
            if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', name) or '..' in name:
                raise ValueError(f'Unsafe skill name: {name}')
            if name == LEGACY_WORKFLOW_SKILL and WORKFLOW_SKILL in available:
                name = WORKFLOW_SKILL
            if name in REMOVED_SKILL_ALIASES and REMOVED_SKILL_ALIASES[name] in available:
                name = REMOVED_SKILL_ALIASES[name]
            name = conditional_skill_alias(name, available)
            if name not in expanded:
                expanded.append(name)
    if WORKFLOW_SKILL in expanded or LEGACY_WORKFLOW_SKILL in expanded:
        for name in WORKFLOW_COMPANIONS:
            if name in available and name not in expanded:
                expanded.append(name)
    return expanded


def resolve_loop_checked(path):
    """`Path(path).resolve()` that reports a symlink loop on every Python version.

    Older Pythons raise `OSError`/`RuntimeError` from `resolve()` on a loop; newer ones (POSIX from 3.13, Windows from
    3.12) return the path they got stuck at instead. A fully resolved path has no symlink among its components, so one
    that still has a link has not been resolved: a loop. A path that merely does not exist still resolves.
    A Windows junction is no symlink (`is_symlink()` is False) but loops the same way (measured: Python 3.12 and 3.13 return the stuck path
    of a loop of two junctions, 3.11 raises), so `os.path.isjunction` (3.12+) counts as a link.
    A junction whose target is gone (dangling) is not a loop: `resolve()` returns the missing target path (measured on 3.11-3.13), which has no link."""
    resolved = Path(path).resolve()
    isjunction = getattr(os.path, 'isjunction', None)
    for part in (resolved, *resolved.parents):
        if part.is_symlink() or (isjunction is not None and isjunction(part)):
            raise oserrors.own_error(errno.ELOOP, 'Too many levels of symbolic links', str(path))
    return resolved


def discover_excludes(config):
    """Ścieżki z klucza `discover_exclude` configu maszyny (lista, `~` rozwijane, domyślnie pusta), jako rozwiązane `Path`.

    Zły typ wartości albo ścieżka, której nie da się rozwiązać, to `ValueError` ze stałym komunikatem."""
    value = config.get("discover_exclude")
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(item, str) and item.strip() for item in value):
        raise ValueError("Machine config: discover_exclude must be a list of non-empty paths")
    try:  # wykluczenia rozwiązujemy raz; `~nieznany` i pętla dowiązań nie kończą się tracebackiem
        return [resolve_loop_checked(Path(item).expanduser()) for item in value]
    except (OSError, RuntimeError):
        raise ValueError("Machine config: discover_exclude contains a path that cannot be resolved") from None


def is_excluded(path, excludes):
    """Czy `path` jest równa wykluczeniu (już rozwiązanemu przez `discover_excludes`) albo leży pod nim.

    Ścieżka, której nie da się rozwiązać, jest traktowana jak wykluczona (projekt pominięty, bez tracebacku)."""
    if not excludes:
        return False
    try:
        resolved = resolve_loop_checked(path)
    except (OSError, RuntimeError):
        return True
    return any(resolved == excluded or excluded in resolved.parents for excluded in excludes)


def parse_iso(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace('Z', '+00:00'))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.astimezone()
