"""Layers: machine config, layer selection, file resolution and merge semantics.

A *layer* is a directory with the library layout (``skills/``, ``instructions/``,
``agents/``, ``workflow/``, ``codex.yaml``...) plus ``layer.yaml``. Layers are listed
only in the machine config (``layers``) and selected for a project only by its resolved
path (``layer_rules``). ``LayerSet`` is the single source of library paths for all
consumers (spec A, K1-K3, K9, K12).

This module has no side effects on import. Commands that write (``layers init``,
``layers add``, ``layers update``) do so only when invoked.
"""
import argparse
import copy
import fnmatch
import hashlib
import json
import os
import platform
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unicodedata
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path, PurePosixPath

import yaml

from .secret_words import mask_url_userinfo, secret_query_name
from .fsutil import isabs, rmtree_force
from . import library_budget, machine_config, tools_check, tools_index
from .security import winacl
from .common import load_yaml
from .machine_config import LayerError, add_layer_argument  # noqa: F401 (the same objects under their old names)
from .pathfmt import posix

# From `common` only `load_yaml` is imported at the top, the rest inside functions (the convention of this module); `common` itself does not
# import `layers`.

SCHEMA = 1
LAYER_SCHEMA = 1
LAYER_KINDS = ('core', 'org', 'personal')
DEFAULT_WRITABLE = {'core': False, 'org': True, 'personal': True}
TARGET_SCOPE = {'core': 'public', 'org': 'org-private', 'personal': 'private'}
LAYER_FILE = 'layer.yaml'
DEFAULT_IDENTITY = 'leakguard/identity.yaml'
FRAGMENTS_DIR = 'instructions/_base.d'
FRAGMENT_BEGIN = '<!-- SKILLSYNC:FRAGMENT begin {layer}/{name} -->'
FRAGMENT_END = '<!-- SKILLSYNC:FRAGMENT end {layer}/{name} -->'
_PRE_FRAGMENT = re.compile(r'0[0-9]-')
_ID = re.compile(r'[a-z0-9][a-z0-9-]*')
_LANGUAGE = re.compile(r'[a-z]{2,3}(-[a-z0-9]{2,8})*')
_SEMVER = re.compile(r'(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)')
_SKIP_DIRS = {'.git', '__pycache__'}
SEVERITIES = ('blocked', 'error', 'warning', 'info')
CONFIG_KEYS = ('layers', 'layer_rules', 'isolation', 'leakguard', 'allow_override', 'legacy_library', 'language')

# Merge rules (spec A, "Tabela semantyki scalania"); see `merge_rule`.
BASE_FILE = 'instructions/_base.md'   # core-only, except that a translation layer may replace it (translation_of: core)
CORE_ONLY_FILES = (BASE_FILE, 'workflow/schema.json', 'workflow/benchmark.yaml')
AGGREGATES = {
    'codex': ('codex.yaml', None),
    'defaults': ('workflow/defaults.yaml', None),
    'catalog': ('workflow/skill-catalog.yaml', 'workflow/skill-catalog.d'),
    'profiles': ('workflow/skill-profiles.yaml', 'workflow/skill-profiles.d'),
    'cause-keys': ('workflow/cause-keys.yaml', 'workflow/cause-keys.d'),
    'lessons-index': ('workflow/lessons/index.yaml', 'workflow/lessons/index.d'),
    'tools-index': ('tools/index.yaml', None),   # no `index.d` in 1.14.0
}
PER_FILE_RULES = ('skill', 'instruction', 'agent', 'per-file', 'lesson-file')
DEFAULTS_ID_LISTS = (('validation', 'checks'), ('guardrails', 'rules'))
DEFAULTS_APPEND_LISTS = (('routing', 'rules'), ('guardrails', 'checks'), ('review', 'prototype'))
CODEX_UNION_LISTS = (('exclude_skills',),)


def generator_version():
    from . import __version__
    return __version__


# --------------------------------------------------------------------------- versions

def parse_semver(value, label='version'):
    """`X.Y.Z` -> (X, Y, Z); raises LayerError otherwise."""
    if not isinstance(value, str) or not _SEMVER.fullmatch(value):
        raise LayerError(f'{label} must be a version X.Y.Z (got a {type(value).__name__})')
    return tuple(int(part) for part in value.split('.'))


def compare_versions(left, right):
    """-1/0/1 comparing two `X.Y.Z` strings."""
    a, b = parse_semver(left), parse_semver(right)
    return (a > b) - (a < b)


# --------------------------------------------------------------------------- platform paths

def current_system():
    """`Linux`, `Darwin` or `Windows` (tests patch this function)."""
    return platform.system() or 'Linux'


def _env_dir(name):
    value = os.environ.get(name)
    return Path(value) if value and isabs(value) else None


def data_home(system=None):
    """Per-user data directory of skillsync (layer checkouts live under `layers/`)."""
    system = system or current_system()
    if system == 'Windows':
        return (_env_dir('LOCALAPPDATA') or Path.home() / 'AppData' / 'Local') / 'skillsync'
    if system == 'Darwin':
        return Path.home() / 'Library' / 'Application Support' / 'skillsync'
    return (_env_dir('XDG_DATA_HOME') or Path.home() / '.local' / 'share') / 'skillsync'


def cache_home(system=None):
    """Per-user cache directory of skillsync (composed skills live under `composed/`)."""
    system = system or current_system()
    if system == 'Windows':
        return (_env_dir('LOCALAPPDATA') or Path.home() / 'AppData' / 'Local') / 'skillsync' / 'cache'
    if system == 'Darwin':
        return Path.home() / 'Library' / 'Caches' / 'skillsync'
    return (_env_dir('XDG_CACHE_HOME') or Path.home() / '.cache') / 'skillsync'


def default_layers_dir(system=None):
    return data_home(system) / 'layers'


def default_layer_path(layer_id, system=None):
    return default_layers_dir(system) / layer_id


COMPOSED_DERIVED_DIR = '.en'   # composites of derived sets: `composed/.en/<skill>/<hash>` (K22); `cli.COMPOSED_DERIVED_DIR` is the same name


def composed_root(system=None):
    return cache_home(system) / 'composed'


def config_path():
    """`machine_config.config_path()`: a delegate and not the same object, so a patch of that name covers the readers here too."""
    return machine_config.config_path()


def _expand(value, label):
    if not isinstance(value, str) or not value.strip():
        raise LayerError(f'{label} must be a nonempty string')
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise LayerError(f'{label} must be an absolute path (or start with ~): {value}')
    return Path(os.path.abspath(path))


# --------------------------------------------------------------------------- layer.yaml

def parse_layer_yaml(data, source=LAYER_FILE):
    """Validate `layer.yaml` data -> normalized dict (`version`/`core_min` may be None).

    Raises LayerError for a wrong type, an unsupported schema or bad values. Missing
    `version`/`core_min` are not errors here: `check_layers` reports them (BLOCKED).
    """
    if not isinstance(data, dict):
        raise LayerError(f'{source} must be a mapping')
    schema = data.get('schema')
    if isinstance(schema, bool) or not isinstance(schema, int):
        raise LayerError(f'{source} requires integer `schema`')
    if schema > LAYER_SCHEMA:
        raise LayerError(f'{source} uses a newer `schema`; this generator reads schema {LAYER_SCHEMA}')
    if schema != LAYER_SCHEMA:
        raise LayerError(f'{source} has an unsupported `schema` (expected {LAYER_SCHEMA})')
    layer_id = data.get('id')
    if not isinstance(layer_id, str) or not _ID.fullmatch(layer_id):
        raise LayerError(f'{source}: `id` must match [a-z0-9][a-z0-9-]*')
    kind = data.get('kind')
    if kind not in LAYER_KINDS:
        raise LayerError(f'{source}: `kind` must be one of: {", ".join(LAYER_KINDS)}')
    result = {'schema': schema, 'id': layer_id, 'kind': kind, 'version': None, 'core_min': None,
              'requires': [], 'identity': None, 'translation_of': None, 'language': None,
              'supersedes': [], 'supersedes_errors': [], 'feedback': None, 'feedback_errors': [], 'budgets': None,
              'budgets_errors': []}
    for key in ('version', 'core_min'):
        if data.get(key) is not None:
            parse_semver(data[key], f'{source}: `{key}`')
            result[key] = data[key]
    requires = data.get('requires', [])
    if not isinstance(requires, list) or not all(isinstance(item, str) and _ID.fullmatch(item) for item in requires):
        raise LayerError(f'{source}: `requires` must be a list of layer ids')
    result['requires'] = list(requires)
    identity = data.get('identity')
    if identity is not None:
        result['identity'] = _safe_rel(identity, f'{source}: `identity`')
    translation_of = data.get('translation_of')
    if translation_of is not None:
        if translation_of != 'core':
            raise LayerError(f'{source}: `translation_of` must be `core`')
        if kind != 'org':
            raise LayerError(f'{source}: `translation_of` is allowed only in a layer of kind `org`')
        result['translation_of'] = translation_of
    language = data.get('language')
    if language is not None:
        if not isinstance(language, str) or not _LANGUAGE.fullmatch(language):
            raise LayerError(f'{source}: `language` must be a lower-case language code such as `en`')
        result['language'] = language
    result['supersedes'], result['supersedes_errors'] = parse_supersedes(data.get('supersedes'))
    result['feedback'], result['feedback_errors'] = parse_feedback(data.get('feedback'))
    result['budgets'], result['budgets_errors'] = library_budget.parse_budgets(data.get('budgets'))
    return result


SUPERSEDES_MAX_ENTRIES = 100
SUPERSEDES_MAX_PATTERNS = 20
SUPERSEDES_MAX_PATTERN = 200
SUPERSEDES_MAX_TOTAL_PATTERNS = 200   # per layer (documented in docs/domain/tools-and-superseding.md): the work of a scan is files x patterns
SUPERSEDES_MAX_LIST = 20
SUPERSEDES_MAX_TEXT = 2000
_DRIVE = re.compile(r'[A-Za-z]:')


def _supersedes_text(entry, key, label):
    value = entry.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > SUPERSEDES_MAX_TEXT:
        raise ValueError(f'{label}: `{key}` must be a text of at most {SUPERSEDES_MAX_TEXT} characters')
    return value


def _supersedes_entry(entry, label):
    """One normalized `supersedes` entry; ValueError (with the reason) for a bad one. The texts are data from a layer, never run."""
    if not isinstance(entry, dict):
        raise ValueError(f'{label} must be a mapping')
    entry_id = entry.get('id')
    if not isinstance(entry_id, str) or not _ID.fullmatch(entry_id):
        raise ValueError(f'{label}: `id` must match [a-z0-9][a-z0-9-]*')
    label = f'{label} ({entry_id})'
    since = entry.get('since')
    if not isinstance(since, str) or not _SEMVER.fullmatch(since):
        raise ValueError(f'{label}: `since` must be a version such as 1.14.0')
    matches = entry.get('matches')
    if not isinstance(matches, list) or not matches or len(matches) > SUPERSEDES_MAX_PATTERNS:
        raise ValueError(f'{label}: `matches` must be a list of 1 to {SUPERSEDES_MAX_PATTERNS} path patterns')
    for pattern in matches:
        if not isinstance(pattern, str) or not pattern.strip() or len(pattern) > SUPERSEDES_MAX_PATTERN:
            raise ValueError(f'{label}: a pattern of `matches` must be a text of 1 to {SUPERSEDES_MAX_PATTERN} characters')
        text = pattern.replace('\\', '/')
        if (any(ord(char) < 32 or ord(char) == 127 for char in pattern) or text.startswith('/') or _DRIVE.match(text)
                or '..' in text.split('/')):
            raise ValueError(f'{label}: a pattern of `matches` must be relative to the project, without `..`, a drive or a leading separator')
    reported = entry.get('reported_by') or []
    if (not isinstance(reported, list) or len(reported) > SUPERSEDES_MAX_LIST
            or not all(isinstance(item, str) and len(item) <= SUPERSEDES_MAX_PATTERN for item in reported)):
        raise ValueError(f'{label}: `reported_by` must be a list of at most {SUPERSEDES_MAX_LIST} short texts')
    return {'id': entry_id, 'since': since, 'replacement': _supersedes_text(entry, 'replacement', label), 'matches': list(matches),
            'reported_by': list(reported), 'parity': _supersedes_text(entry, 'parity', label), 'migration': _supersedes_text(entry, 'migration', label)}


def parse_supersedes(value):
    """`(entries, errors)` of the `supersedes` key of `layer.yaml`: the valid entries and one message per bad entry.

    The key is advisory (it tells projects that a tool of the layer replaces local files), so a bad entry is skipped and reported (`supersedes-invalid`
    in `layers check`) instead of raising: a `LayerError` here would make the layer unreadable for every project that uses it."""
    if value is None:
        return [], []
    if not isinstance(value, list):
        return [], ['supersedes: must be a list of entries']
    entries, errors, seen, patterns = [], [], set(), 0
    for index, raw in enumerate(value):
        label = f'supersedes[{index}]'
        if index >= SUPERSEDES_MAX_ENTRIES:
            errors.append(f'{label}: more than {SUPERSEDES_MAX_ENTRIES} entries; the rest is ignored')
            break
        try:
            entry = _supersedes_entry(raw, label)
        except ValueError as exc:
            errors.append(str(exc))
            continue
        if entry['id'] in seen:
            errors.append(f'{label} ({entry["id"]}): the id is already used by an earlier entry')
            continue
        if patterns + len(entry['matches']) > SUPERSEDES_MAX_TOTAL_PATTERNS:
            errors.append(f'{label} ({entry["id"]}): more than {SUPERSEDES_MAX_TOTAL_PATTERNS} patterns in all entries of the layer; this entry is ignored')
            continue
        patterns += len(entry['matches'])
        seen.add(entry['id'])
        entries.append(entry)
    return entries, errors


FEEDBACK_KINDS = ('azure-boards',)
FEEDBACK_MAX_LABELS = 5
FEEDBACK_RESERVED_PREFIXES = ('fb-', 'fbk-', 'layer:')   # tags of the generator: a layer must not set the deduplication or idempotence keys
FEEDBACK_RESERVED_LABELS = ('feedback', 'core-candidate')
_FEEDBACK_ORG = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,99}')
_FEEDBACK_SEGMENT = re.compile(r'[A-Za-z0-9][A-Za-z0-9._ -]{0,99}')
_FEEDBACK_TYPE = re.compile(r'[A-Za-z][A-Za-z ]{0,59}')
_FEEDBACK_LABEL = re.compile(r'[a-z0-9][a-z0-9:-]{0,39}')
_FEEDBACK_KEYS = ('kind', 'organization', 'project', 'area', 'type', 'labels')


def parse_feedback(value):
    """`(section, errors)` of the `feedback` key of `layer.yaml`: the normalized section (None when absent or invalid) and the reasons.

    The section only PROPOSES where change requests to the layer go (the machine config `feedback_targets` authorizes the target), so a bad section is
    skipped and reported (`feedback-invalid` in `layers check`) instead of raising: a `LayerError` would make the layer unreadable for every project.
    Values are data from a layer: only the patterns below are accepted (no URL, `..`, `\\`, control characters or quotes), never run."""
    if value is None:
        return None, []
    if not isinstance(value, dict):
        return None, ['feedback: must be a mapping']
    unknown = sorted(str(key) for key in value if key not in _FEEDBACK_KEYS)
    if unknown:
        return None, [f'feedback: unknown keys: {", ".join(unknown)[:120]}']
    if value.get('kind') not in FEEDBACK_KINDS:
        return None, [f'feedback: `kind` must be one of: {", ".join(FEEDBACK_KINDS)}']

    def text(key, pattern, default=None):
        item = value.get(key, default)
        if not isinstance(item, str) or not pattern.fullmatch(item) or item != item.strip():
            raise ValueError(f'feedback: `{key}` does not match the allowed pattern')
        return item
    try:
        section = {'kind': value['kind'], 'organization': text('organization', _FEEDBACK_ORG), 'project': text('project', _FEEDBACK_SEGMENT),
                   'area': None, 'type': text('type', _FEEDBACK_TYPE, 'Task'), 'labels': []}
        if value.get('area') is not None:
            area = value['area']
            if not isinstance(area, str) or not area or len(area) > 400 or '\\' in area or area.startswith('/') or area.endswith('/'):
                raise ValueError('feedback: `area` must be a path of segments separated by `/`')
            segments = area.split('/')
            if not all(_FEEDBACK_SEGMENT.fullmatch(segment) and segment == segment.strip() and segment != '..' for segment in segments):
                raise ValueError('feedback: a segment of `area` does not match the allowed pattern')
            section['area'] = area
        labels = value.get('labels', [])
        if (not isinstance(labels, list) or len(labels) > FEEDBACK_MAX_LABELS
                or not all(isinstance(item, str) and _FEEDBACK_LABEL.fullmatch(item) for item in labels)):
            raise ValueError(f'feedback: `labels` must be a list of at most {FEEDBACK_MAX_LABELS} tags [a-z0-9][a-z0-9:-]{{0,39}}')
        reserved = [item for item in labels if item.startswith(FEEDBACK_RESERVED_PREFIXES) or item in FEEDBACK_RESERVED_LABELS]
        if reserved:
            raise ValueError('feedback: `labels` must not use the tags the generator sets (fb-, fbk-, layer:, feedback, core-candidate)')
        section['labels'] = list(dict.fromkeys(labels))
    except ValueError as exc:
        return None, [str(exc)]
    return section, []


def feedback_findings(layer):
    """`feedback-invalid` (a warning) when the `feedback` section of the layer is bad; the section is then ignored."""
    meta = layer.meta or {}
    return [_finding('feedback-invalid', 'warning', f'Layer {layer.id}: {message}; the section is ignored', layer.id)
            for message in meta.get('feedback_errors', [])]


def layer_budget(layer):
    """`(entries, problems)` of the size budgets of the skill and role files of a layer (`library_budget.layer_budget`)."""
    files = [f'{rel_dir}/{rel}' for rel_dir in ('skills', 'agents') for rel in layer_files(layer, rel_dir)]
    return library_budget.layer_budget(layer.root, files, (layer.meta or {}).get('budgets'))


def budget_findings(layer):
    """Warnings of the size budgets (CORE-LIBPRUNE): `budgets-invalid`, `file-over-budget`, `budget-exception-invalid`,
    `budget-exception-unneeded`; one finding per code and layer, the full list in the `budgets` field of `layers check`."""
    meta = layer.meta or {}
    errors = meta.get('budgets_errors') or []
    found = [_finding('budgets-invalid', 'warning', f'Layer {layer.id}: layer.yaml {library_budget.listed(errors, "problem")}; '
                      'the defaults apply', layer.id)] if errors else []
    _, problems = layer_budget(layer)
    if problems['over']:
        found.append(_finding('file-over-budget', 'warning', f'Layer {layer.id}: '
                              f'{library_budget.listed(problems["over"], "file")} over the size budget; cut or merge them, or '
                              'add an exception with a reason in layer.yaml `budgets.exceptions`', layer.id))
    if problems['invalid']:
        found.append(_finding('budget-exception-invalid', 'warning', f'Layer {layer.id}: '
                              f'{library_budget.listed(problems["invalid"], "exception")} of layer.yaml `budgets.exceptions` '
                              'ignored', layer.id))
    if problems['unneeded']:
        found.append(_finding('budget-exception-unneeded', 'warning', f'Layer {layer.id}: '
                              f'{library_budget.listed(problems["unneeded"], "exception")} not needed (the file fits the limit of '
                              'its kind); remove them from layer.yaml `budgets.exceptions`', layer.id))
    return found


def _changelog_text(layer):
    """The text of the `CHANGELOG*` files of a layer (root and checkout; regular files only, 1 MiB each at most), for the `supersedes` check."""
    parts = []
    for directory in {layer.root, layer.path}:
        if not directory.is_dir():
            continue
        for path in directory.glob('CHANGELOG*'):
            try:
                if path.is_file() and not is_link(path):
                    with path.open('rb') as handle:
                        parts.append(handle.read(1 << 20).decode('utf-8', 'replace'))
            except OSError:
                continue
    return '\n'.join(parts)


def supersedes_findings(layer):
    """`supersedes-invalid` (one per bad entry) and `supersedes-changelog-missing` (an entry whose id the CHANGELOG of the layer does not name), both warnings."""
    meta = layer.meta or {}
    findings = [_finding('supersedes-invalid', 'warning', f'Layer {layer.id}: {message}; the entry is ignored', layer.id)
                for message in meta.get('supersedes_errors', [])]
    entries = meta.get('supersedes', [])
    if entries:
        text = _changelog_text(layer)
        for entry in entries:
            if not re.search(r'(?<![a-z0-9-])' + re.escape(entry['id']) + r'(?![a-z0-9-])', text):
                findings.append(_finding('supersedes-changelog-missing', 'warning',
                                         f'Layer {layer.id}: the CHANGELOG does not name the `supersedes` entry {entry["id"]}', layer.id))
    return findings


def read_layer_yaml(root):
    """`(meta, error)` for `<root>/layer.yaml`; `(None, None)` when the file is absent."""
    path = Path(root) / LAYER_FILE
    if is_link(path):
        return None, f'{path}: layer.yaml is a symlink/junction; not read'
    if not path.is_file():
        return None, None
    try:
        data = load_yaml(path.read_text(encoding='utf-8'))
        return parse_layer_yaml(data, str(path)), None
    except LayerError as exc:
        return None, str(exc)
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        return None, f'{path} is unreadable ({type(exc).__name__})'


def _safe_rel(value, label):
    if not isinstance(value, str) or not value.strip():
        raise LayerError(f'{label} must be a nonempty relative path')
    text = value.replace('\\', '/').strip('/')
    pure = PurePosixPath(text)
    if value.startswith(('/', '\\')) or re.match(r'^[A-Za-z]:', value) or '..' in pure.parts:
        raise LayerError(f'{label} must be a relative path inside the layer (no absolute path, no `..`)')
    return '' if text in ('', '.') else pure.as_posix()


# --------------------------------------------------------------------------- layer objects

@dataclass(eq=False)
class Layer:
    """One layer: `path` = checkout, `root` = `path/subdir` (where `layer.yaml` lives)."""
    id: str
    kind: str
    path: Path
    subdir: str = ''
    source: str = None
    ref: str = None
    writable: bool = None
    synthetic: dict = None
    translation: bool = False   # consent of the machine config (`translation: true`), see `is_translation`
    attached: bool = False      # translation layer attached from the core checkout (not listed in the rule): its set is a derived composite variant (C1)

    def __post_init__(self):
        self.path = Path(self.path)
        if self.writable is None:
            self.writable = False if self.synthetic else DEFAULT_WRITABLE[self.kind]

    @property
    def root(self):
        return self.path / self.subdir if self.subdir else self.path

    @property
    def present(self):
        return self.root.is_dir()

    @property
    def root_clean(self):
        """False when an entry on the `subdir` path (checkout -> root) is a link (D73)."""
        return _clean(self.root, self.path)

    @cached_property
    def _meta(self):
        if not self.root_clean:
            return None, (f'Layer {self.id}: the path to the layer root ({self.subdir}) contains a symlink/junction'
                          '; the layer is not read')
        return read_layer_yaml(self.root)

    @property
    def meta(self):
        """Normalized `layer.yaml`, None when absent/invalid."""
        return self._meta[0]

    @property
    def meta_error(self):
        return self._meta[1]

    @property
    def version(self):
        return (self.meta or {}).get('version')

    @property
    def is_translation(self):
        """True for a translation of the core layer: kind `org`, `translation: true` in the entry of the MACHINE config (the consent, like
        `allow_override`) and `translation_of: core` in its `layer.yaml`. The declaration alone, which comes from the layer's own repository, never
        lifts the trust model."""
        return self.kind == 'org' and bool(self.translation) and (self.meta or {}).get('translation_of') == 'core'

    @property
    def language(self):
        return (self.meta or {}).get('language')

    def identity_file(self):
        """Declared `identity` of `layer.yaml`, else `leakguard/identity.yaml` when present.

        Fail-closed: an invalid `layer.yaml` raises LayerError (`layer-yaml-invalid`) instead
        of silently falling back to the default file."""
        if self.meta_error:
            raise LayerError(f'Layer {self.id}: invalid layer.yaml, identity file unknown ({self.meta_error})',
                             'layer-yaml-invalid')
        rel = (self.meta or {}).get('identity')
        for candidate in ([rel] if rel else []) + [DEFAULT_IDENTITY]:
            path = self.root / candidate
            if not _clean(path, self.root):  # D73: a link anywhere on the path = fail-closed
                raise LayerError(f'Layer {self.id}: identity file {candidate} is (or lies under) a symlink/junction; '
                                 'links are not allowed in layers', 'symlink-in-layer')
            if path.is_file():
                return path
        return None

    def argv_value(self):
        return f'{self.id}={self.root}'

    def as_json(self):
        return {'id': self.id, 'kind': self.kind, 'path': posix(self.path), 'subdir': self.subdir,
                'version': self.version, 'writable': bool(self.writable), 'root': posix(self.root),
                'synthetic': bool(self.synthetic), 'present': self.present, 'translation': self.is_translation,
                **({'implicit': True} if self.attached else {})}

    def __repr__(self):
        return f'Layer({self.id!r}, {self.kind!r}, {str(self.root)!r})'


def _parse_layer_entry(entry, index):
    label = f'layers[{index}]'
    if not isinstance(entry, dict):
        raise LayerError(f'{label} must be a mapping')
    layer_id = entry.get('id')
    if not isinstance(layer_id, str) or not _ID.fullmatch(layer_id):
        raise LayerError(f'{label}.id must match [a-z0-9][a-z0-9-]*')
    label = f'layers.{layer_id}'
    kind = entry.get('kind')
    if kind not in LAYER_KINDS:
        raise LayerError(f'{label}.kind must be one of: {", ".join(LAYER_KINDS)}')
    source = entry.get('source')
    if source is not None and (not isinstance(source, str) or not source.strip()):
        raise LayerError(f'{label}.source must be a URL or a path')
    if source is None and entry.get('path') is None:
        raise LayerError(f'{label} requires `source` or `path`')
    subdir = _safe_rel(entry['subdir'], f'{label}.subdir') if entry.get('subdir') not in (None, '', '.') else ''
    ref = entry.get('ref')
    if ref is not None and (not isinstance(ref, str) or not ref.strip() or ref.startswith('-')):
        raise LayerError(f'{label}.ref must be a tag, branch or commit')
    path = _expand(entry['path'], f'{label}.path') if entry.get('path') is not None else default_layer_path(layer_id)
    synthetic = entry.get('synthetic')
    if synthetic is not None:
        if kind != 'core':
            raise LayerError(f'{label}.synthetic is allowed only for the core bridge layer')
        if not isinstance(synthetic, dict):
            raise LayerError(f'{label}.synthetic must be a mapping {{version, core_min}}')
        for key in ('version', 'core_min'):
            parse_semver(synthetic.get(key), f'{label}.synthetic.{key}')
        synthetic = {'version': synthetic['version'], 'core_min': synthetic['core_min']}
    writable = entry.get('writable')
    if writable is not None and not isinstance(writable, bool):
        raise LayerError(f'{label}.writable must be boolean')
    if synthetic and writable:
        raise LayerError(f'{label}: the legacy bridge layer is read-only (writable: false)')
    translation = entry.get('translation')
    if translation is not None and not isinstance(translation, bool):
        raise LayerError(f'{label}.translation must be boolean')
    if translation and kind != 'org':
        raise LayerError(f'{label}.translation is allowed only for a layer of kind `org`')
    return Layer(layer_id, kind, path, subdir, source, ref, writable, synthetic, bool(translation))


def _string_list(value, label, pattern=None):
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        raise LayerError(f'{label} must be a list of nonempty strings')
    if pattern is not None:
        for item in value:
            if not pattern.fullmatch(item):
                raise LayerError(f'{label}: invalid id {item!r}')
    return list(value)


@dataclass
class MachineConfig:
    """Parsed machine config (only the layer keys are validated; the rest stays in `raw`)."""
    path: Path
    raw: dict
    exists: bool
    layers: dict = field(default_factory=dict)          # id -> Layer, config order
    rules: list = field(default_factory=list)           # [{'match': [...], 'use': [...]}]
    allowed_layers: list = None                         # isolation.allowed_layers (None = not configured)
    identity_dir: Path = None
    targets: dict = field(default_factory=dict)         # leakguard.targets (raw entries)
    trailer_allow: list = field(default_factory=list)
    allow_override: list = field(default_factory=list)
    feedback_targets: list = field(default_factory=list)   # [{layer, kind, organization, project}]: targets a human approved (CORE-1140-FEEDBACK)
    legacy_library: Path = None
    warnings: list = field(default_factory=list)

    @property
    def language(self):
        """The machine key `language` (`pl` or `en`), or None when absent or unusable. Not validated by `parse_machine_config` (a bad value
        is a warning of `i18n.machine_language`, never an error, so a typo cannot block a command)."""
        value = self.raw.get('language') if isinstance(self.raw, dict) else None
        return value if isinstance(value, str) and value in ('pl', 'en') else None

    @property
    def legacy_library_key(self):
        """Value of the old `library:` key (D41: detected, never used as a layer)."""
        return legacy_library_key(self.raw)

    def ordered_layers(self):
        """All configured layers: core, org (config order), personal (config order)."""
        return [layer for kind in LAYER_KINDS for layer in self.layers.values() if layer.kind == kind]

    def targets_with_kind(self):
        """`leakguard.targets` with `kind` filled from `layers[].kind` (input for `leakguard`)."""
        result = {}
        for target_id, entry in self.targets.items():
            entry = dict(entry) if isinstance(entry, dict) else entry
            if isinstance(entry, dict) and entry.get('kind') is None and target_id in self.layers:
                entry['kind'] = self.layers[target_id].kind
            result[target_id] = entry
        return result


def legacy_library_key(raw):
    """The old machine-config key `library:` (pre-layers). Only for detection and migration."""
    value = raw.get('library') if isinstance(raw, dict) else None
    return value if isinstance(value, str) and value.strip() else None


def parse_machine_config(raw, path=None, exists=True):
    """Validate the layer keys of a machine config mapping -> MachineConfig (raises LayerError)."""
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise LayerError(f'Machine config must be a mapping: {path}')
    config = MachineConfig(Path(path) if path else config_path(), raw, exists)
    entries = raw.get('layers') or []
    if not isinstance(entries, list):
        raise LayerError('layers must be a list')
    for index, entry in enumerate(entries):
        layer = _parse_layer_entry(entry, index)
        if layer.id in config.layers:
            raise LayerError(f'Duplicate layer id: {layer.id}')
        config.layers[layer.id] = layer
    cores = [layer.id for layer in config.layers.values() if layer.kind == 'core']
    if len(cores) > 1:
        raise LayerError(f'Exactly one core layer is allowed, found: {", ".join(cores)}')
    rules = raw.get('layer_rules') or []
    if not isinstance(rules, list):
        raise LayerError('layer_rules must be a list')
    for index, rule in enumerate(rules):
        label = f'layer_rules[{index}]'
        if not isinstance(rule, dict):
            raise LayerError(f'{label} must be a mapping {{match, use}}')
        match = _string_list(rule.get('match'), f'{label}.match')
        use = _string_list(rule.get('use'), f'{label}.use', _ID)
        unknown = [item for item in use if item not in config.layers]
        if unknown:
            raise LayerError(f'{label}.use refers to unknown layers: {", ".join(unknown)}')
        if len(set(use)) != len(use):
            raise LayerError(f'{label}.use lists a layer twice')
        personal = [item for item in use if config.layers[item].kind == 'personal']
        if len(personal) > 1:
            raise LayerError(f'{label}.use has more than one personal layer: {", ".join(personal)}')
        config.rules.append({'match': match, 'use': use, 'index': index})
    isolation = raw.get('isolation')
    if isolation is not None:
        if not isinstance(isolation, dict):
            raise LayerError('isolation must be a mapping')
        if isolation.get('allowed_layers') is not None:
            config.allowed_layers = _string_list(isolation['allowed_layers'], 'isolation.allowed_layers', _ID)
    guard = raw.get('leakguard')
    if guard is not None:
        if not isinstance(guard, dict):
            raise LayerError('leakguard must be a mapping')
        for key in guard:
            if key not in ('identity_dir', 'targets', 'trailer_allow'):
                config.warnings.append(f'Unknown key leakguard.{key} ignored')
        if guard.get('identity_dir') is not None:
            config.identity_dir = _expand(guard['identity_dir'], 'leakguard.identity_dir')
        targets = guard.get('targets') or {}
        if not isinstance(targets, dict):
            raise LayerError('leakguard.targets must be a mapping')
        config.targets = targets
        if guard.get('trailer_allow') is not None:
            config.trailer_allow = _string_list(guard['trailer_allow'], 'leakguard.trailer_allow')
        from .security import leakguard
        try:
            leakguard.validate_targets(config.targets_with_kind())
        except leakguard.LeakguardError as exc:
            raise LayerError(f'leakguard.targets: {exc}') from None
    if raw.get('allow_override') is not None:
        config.allow_override = _string_list(raw['allow_override'], 'allow_override')
    if raw.get('legacy_library') is not None:
        config.legacy_library = _expand(raw['legacy_library'], 'legacy_library')
    config.feedback_targets = parse_feedback_targets(raw.get('feedback_targets'), config.layers)
    return config


def parse_feedback_targets(value, known_layers):
    """The machine config key `feedback_targets`: the organization and project a human approved per layer for change requests (`skillsync feedback trust`).

    A `layer.yaml` may come from an untrusted repository, so its `feedback:` section is only a proposal; this list is the authorization. Strict: a bad
    entry raises LayerError (the file is written by the user, and a silently ignored entry would send nothing or, worse, hide a typo)."""
    if value is None:
        return []
    if not isinstance(value, list):
        raise LayerError('feedback_targets must be a list')
    entries, seen = [], set()
    for index, raw in enumerate(value):
        label = f'feedback_targets[{index}]'
        if not isinstance(raw, dict):
            raise LayerError(f'{label} must be a mapping {{layer, kind, organization, project}}')
        extra = sorted(str(key) for key in raw if key not in ('layer', 'kind', 'organization', 'project'))
        if extra:
            raise LayerError(f'{label} has unknown keys: {", ".join(extra)[:120]}')
        layer_id = raw.get('layer')
        if not isinstance(layer_id, str) or not _ID.fullmatch(layer_id):
            raise LayerError(f'{label}.layer must match [a-z0-9][a-z0-9-]*')
        if layer_id not in known_layers:
            raise LayerError(f'{label}.layer refers to an unknown layer: {layer_id}')
        if layer_id in seen:
            raise LayerError(f'{label}.layer lists layer {layer_id} twice')
        if raw.get('kind') not in FEEDBACK_KINDS:
            raise LayerError(f'{label}.kind must be one of: {", ".join(FEEDBACK_KINDS)}')
        organization, project = raw.get('organization'), raw.get('project')
        if not isinstance(organization, str) or not _FEEDBACK_ORG.fullmatch(organization):
            raise LayerError(f'{label}.organization does not match the allowed pattern')
        if not isinstance(project, str) or not _FEEDBACK_SEGMENT.fullmatch(project) or project != project.strip():
            raise LayerError(f'{label}.project does not match the allowed pattern')
        seen.add(layer_id)
        entries.append({'layer': layer_id, 'kind': raw['kind'], 'organization': organization, 'project': project})
    return entries


def read_config_text(path=None):
    path = Path(path) if path else config_path()
    try:
        return path.read_text(encoding='utf-8') if path.is_file() else None
    except (OSError, UnicodeDecodeError) as exc:
        raise LayerError(f'Machine config is unreadable: {path} ({type(exc).__name__})') from None


def load_machine_config(path=None):
    """Read and parse the machine config; a missing file gives an empty config (`exists=False`)."""
    path = Path(path) if path else config_path()
    text = read_config_text(path)
    if text is None:
        return parse_machine_config({}, path, exists=False)
    try:
        raw = load_yaml(text)
    except Exception as exc:   # also ValueError, KeyError… of a bad tag or date, with the value in the message: type only
        raise LayerError(f'Machine config is not valid YAML: {path} ({type(exc).__name__})') from None
    return parse_machine_config(raw, path, exists=True)


# --------------------------------------------------------------------------- --layer flag

_SYNTHETIC_REFUSED = '--layer ...,synthetic (the legacy bridge) is no longer supported; pass a real layer directory'


@dataclass(frozen=True)
class LayerOverride:
    """Parsed `--layer id=path` (path = layer root). `synthetic` exists only to refuse the 0.9.x bridge form."""
    id: str
    path: Path
    synthetic: bool = False

    def argv_value(self):
        return f'{self.id}={self.path}'


def parse_layer_flag(value, *, cwd=None):
    """Parse one `--layer` value; the old bridge form `id=path,synthetic` is refused (`synthetic-refused`)."""
    if isinstance(value, LayerOverride):
        if value.synthetic:
            raise LayerError(_SYNTHETIC_REFUSED, 'synthetic-refused')
        return value
    if not isinstance(value, str) or '=' not in value:
        raise LayerError(f'--layer expects id=path, got {value!r}', 'bad-layer-flag')
    layer_id, _, rest = value.partition('=')
    synthetic = False
    if rest.endswith(',synthetic'):
        rest, synthetic = rest[:-len(',synthetic')], True
    if not _ID.fullmatch(layer_id):
        raise LayerError(f'--layer id must match [a-z0-9][a-z0-9-]*: {layer_id!r}', 'bad-layer-flag')
    if not rest:
        raise LayerError(f'--layer {layer_id}= needs a path', 'bad-layer-flag')
    if synthetic:
        raise LayerError(_SYNTHETIC_REFUSED, 'synthetic-refused')
    path = Path(rest).expanduser()
    if not path.is_absolute():
        path = Path(cwd or os.getcwd()) / path
    return LayerOverride(layer_id, Path(os.path.abspath(path)), synthetic)


def layer_argv(layerset):
    """argv for own child `skillsync` processes: `['--layer', 'id=root', ...]` (K3)."""
    argv = []
    for layer in layerset.layers:
        argv += ['--layer', layer.argv_value()]
    return argv


# --------------------------------------------------------------------------- path matching

def _darwin_key(text):
    """macOS (APFS/HFS+): case-insensitive and NFC/NFD-insensitive names."""
    return unicodedata.normalize('NFD', unicodedata.normalize('NFD', text).casefold())


def path_case_key(text, system=None):
    """A local path string for comparison, case-insensitive on Windows and macOS.

    One mapping: Windows = `normcase` (lower case) with `/` separators; macOS = Unicode NFD,
    `casefold`, NFD again (`normcase` keeps the case there; separators unchanged); Linux and
    others = unchanged (a `\\` stays part of a name). `system=None` = the host (`sys.platform`;
    the case step on Windows goes through `os.path.normcase`); an explicit `system`
    (`layer_rules`, `current_system()`) gives the result for that system without the host.
    Shared by `layer_rules` matching, `_path_key` (isolation keys), the D73 link ban in
    `leakguard_inputs` and the leakguard local-path comparisons (`remote_match`, `select_target`)."""
    if system is None:
        text = os.path.normcase(text)
        if sys.platform == 'win32':
            return text.replace('\\', '/')
        return _darwin_key(text) if sys.platform == 'darwin' else text
    if system == 'Windows':
        return text.replace('\\', '/').lower()
    return _darwin_key(text) if system == 'Darwin' else text


def _key_within(inner, outer):
    """`inner` equals `outer` or lies below it; both are `path_case_key` strings."""
    return inner == outer or inner.startswith(outer.rstrip('/') + '/')


def _norm_text(text, system):
    return path_case_key(text, system)


def _is_abs_text(text):
    return text.startswith('/') or bool(re.match(r'^[A-Za-z]:/', text))


def normalize_path(path, system=None):
    """Resolved path as a `/`-separated string, case-folded on Windows and macOS."""
    system = system or current_system()
    text = os.path.realpath(os.path.expanduser(str(path)))
    # On a Windows host a backslash is a separator whatever system the result is computed for (a test or a rule of
    # another system still gets real host paths): only on a POSIX host does it stay a part of a name.
    return _norm_text(text.replace('\\', '/') if os.name == 'nt' else text, system)


def _segment_regex(segment):
    out = []
    for char in segment:
        if char == '*':
            out.append('[^/]*')
        elif char == '?':
            out.append('[^/]')
        else:
            out.append(re.escape(char))
    return ''.join(out)


def glob_regex(pattern, system=None):
    """Compile a `layer_rules` glob: `~` expanded, literal prefix resolved, `*`/`?` in a segment,
    `**` any number of segments (like `.gitignore`); a relative pattern may match anywhere."""
    system = system or current_system()
    text = os.path.expanduser(pattern)
    text = text.replace('\\', '/') if system == 'Windows' or os.name == 'nt' else text   # a Windows host: `\\` always separates
    if text == '**':
        return re.compile(r'.*', re.S)
    segments = text.split('/')
    absolute = _is_abs_text(text)
    if absolute:
        count = next((index for index, segment in enumerate(segments) if any(char in segment for char in '*?')),
                     len(segments))
        literal = '/'.join(segments[:count]) or '/'
        if isabs(literal):  # resolve symlinks in the literal prefix (only for native paths; `/a` counts on Windows too, as before Python 3.13)
            resolved = os.path.realpath(literal).replace('\\', '/')
            rest = segments[count:]
            text = resolved if not rest else resolved.rstrip('/') + '/' + '/'.join(rest)
    text = _norm_text(text, system)
    segments = text.split('/')
    parts = [] if absolute or segments[0] == '**' else ['(?:.*/)?']
    for index, segment in enumerate(segments):
        last = index == len(segments) - 1
        if segment == '**':
            if index == 0:
                parts.append('(?:.*/)?')  # leading `**/`: any prefix, including the root `/` or `C:/`
            else:
                parts.append('.+' if last else '(?:[^/]+/)*')
            continue
        parts.append(_segment_regex(segment))
        if not last:
            parts.append('/')
    return re.compile(''.join(parts), re.S)


def path_matches(path, pattern, system=None):
    """True when the resolved `path` matches the `layer_rules` glob `pattern`."""
    system = system or current_system()
    return bool(glob_regex(pattern, system).fullmatch(normalize_path(path, system)))


def _git_text(cwd, *args, timeout=30):
    try:
        process = subprocess.run(['git', *args], cwd=str(cwd), capture_output=True, text=True,
                                 timeout=timeout, env={**os.environ, 'GIT_TERMINAL_PROMPT': '0', 'LC_ALL': 'C',
                                                       'LANGUAGE': ''})
    except (OSError, subprocess.SubprocessError):
        return None
    return process


_GIT_LOCATION_ENV = ('GIT_DIR', 'GIT_COMMON_DIR', 'GIT_WORK_TREE', 'GIT_OBJECT_DIRECTORY')
_HEAD_LINE = re.compile(rb'(?:ref: refs/[^\n]+|[0-9a-f]{40}|[0-9a-f]{64})\n?\Z')


def _small_file(path, limit=65536):
    """Content of a regular file of git, or None (missing, not a regular file, longer than `limit`)."""
    try:
        if not stat.S_ISREG(os.stat(path).st_mode):
            return None
        with open(path, 'rb') as handle:
            data = handle.read(limit + 1)
    except (OSError, ValueError):
        return None
    return None if len(data) > limit else data


def _plain_checkout(path):
    """True when the files alone prove that git takes `path/.git` as the repository of `path` and as its own common directory (or fails
    on it), so `main_worktree` is None without a git process: a real directory with a regular `HEAD`, `objects` and `refs`, no
    `commondir`, and no variable that moves the repository. Anything else is left to git."""
    if any(name in os.environ for name in _GIT_LOCATION_ENV):
        return False
    git = os.path.join(str(path), '.git')
    try:
        info, head = os.lstat(git), os.lstat(os.path.join(git, 'HEAD'))
    except (OSError, ValueError):
        return False
    if not stat.S_ISDIR(info.st_mode) or getattr(info, 'st_file_attributes', 0) & _REPARSE_POINT or not stat.S_ISREG(head.st_mode):
        return False
    if os.path.lexists(os.path.join(git, 'commondir')):
        return False
    for name in ('objects', 'refs'):
        directory = os.path.join(git, name)
        if not os.path.isdir(directory) or not os.access(directory, os.X_OK):
            return False   # git would pass this `.git` by and look in a parent
    return bool(_HEAD_LINE.match(_small_file(os.path.join(git, 'HEAD')) or b''))


def main_worktree(path):
    """Path of the main repository when `path` is inside a linked git worktree, else None.

    The answer is the one of `git rev-parse`. A plain checkout is answered from its files (`_plain_checkout`); everything else (a linked
    worktree, a subfolder, a bare repository, no repository) asks git at every call."""
    if _plain_checkout(path):
        return None
    both = _git_text(path, 'rev-parse', '--git-common-dir', '--git-dir')
    if not both or both.returncode:
        return None
    answers = both.stdout.splitlines()
    if len(answers) != 2:   # a line end inside a path: ask for each alone
        common = _git_text(path, 'rev-parse', '--git-common-dir')
        own = _git_text(path, 'rev-parse', '--git-dir')
        if not common or not own or common.returncode or own.returncode:
            return None
        answers = [common.stdout, own.stdout]
    common_dir = (Path(path) / answers[0].strip()).resolve()
    own_dir = (Path(path) / answers[1].strip()).resolve()
    if common_dir == own_dir:
        return None
    return common_dir.parent if common_dir.name == '.git' else common_dir


def find_project_root(start):
    """Nearest directory (start or a parent) with `.github/.skillsync.yaml`, else None."""
    current = Path(start).expanduser().resolve()
    for candidate in (current, *current.parents):
        if (candidate / '.github' / '.skillsync.yaml').is_file():
            return candidate
    return None


def match_rule(config, path, system=None):
    """First `layer_rules` entry matching `path` (worktree: main repo path first) -> (rule, matched path)."""
    system = system or current_system()
    candidates = []
    main = main_worktree(path)
    if main is not None:
        candidates.append(main)
    candidates.append(Path(path))
    for candidate in candidates:
        for rule in config.rules:
            if any(path_matches(candidate, pattern, system) for pattern in rule['match']):
                return rule, Path(os.path.realpath(candidate))
    return None, None


# --------------------------------------------------------------------------- LayerSet

def _finding(code, severity, message, layer=None):
    return {'code': code, 'layer': layer, 'message': message, 'severity': severity}


@dataclass(eq=False)
class LayerSet:
    """Active layers for one command, ascending precedence (later wins)."""
    _skillsync_layerset = True           # not a field: the marker `common.require_layerset` reads (`common.LAYERSET_MARKER`)
    layers: tuple
    config: MachineConfig
    origin: str = 'rule'                 # rule | override | all
    project: Path = None
    rule: dict = None
    matched_path: Path = None
    notes: list = field(default_factory=list)   # findings from resolution (see `check_layers`)

    # ---- identity
    @property
    def ids(self):
        return [layer.id for layer in self.layers]

    def get(self, layer_id):
        for layer in self.layers:
            if layer.id == layer_id:
                return layer
        return None

    def index(self, layer_id):
        return self.ids.index(layer_id)

    @property
    def core(self):
        return next((layer for layer in self.layers if layer.kind == 'core'), None)

    @property
    def personal(self):
        return next((layer for layer in self.layers if layer.kind == 'personal'), None)

    @property
    def roots(self):
        return [layer.root for layer in self.layers]

    def argv(self):
        return layer_argv(self)

    # ---- files
    def providers(self, rel, kind='file'):
        """[(Layer, Path)] of layers that have `rel` (ascending precedence)."""
        rel = _rel(rel)
        found = []
        for layer in self.layers:
            path = layer.root / rel
            present = (kind == 'file' and path.is_file()) or (kind == 'dir' and path.is_dir()) or (kind == 'any' and path.exists())
            if present and layer.root_clean and _clean(path, layer.root):  # D73: links are never read
                found.append((layer, path))
        return found

    def resolve(self, rel):
        """(owner Layer, Path) of a per-file `rel` according to the merge table, or None.

        Aggregated files (`codex.yaml`, `workflow/defaults.yaml`, catalogs...) raise
        LayerError: use `merged_file`. Not composed files (`layer.yaml`, README...) give None.
        """
        rel = _rel(rel)
        rule = merge_rule(rel)
        if rule in ('not-composed', 'base-fragment'):
            return None
        if rule in AGGREGATES:
            raise LayerError(f'{rel} is merged across layers; use merged_file()', 'aggregate-file')
        found = self.providers(rel)
        if rule == 'core-only':
            found = [item for item in found if item[0].kind == 'core' or (rel == BASE_FILE and item[0].is_translation)]
        return found[-1] if found else None

    def listing(self, rel_dir, suffix=None, dirs=False):
        """{name: (owner Layer, Path)} of entries in `rel_dir` across layers, later wins."""
        result = {}
        for layer, directory in self.providers(rel_dir, 'dir'):
            for entry in _entries(layer, directory):
                if (dirs and not entry.is_dir()) or (not dirs and not entry.is_file()):
                    continue
                if suffix and not entry.name.endswith(suffix):
                    continue
                result[entry.name] = (layer, entry)
        return dict(sorted(result.items()))

    def skill_names(self, require_skill_md=True):
        names = set()
        for layer, directory in self.providers('skills', 'dir'):
            for entry in _entries(layer, directory):
                if entry.is_dir() and (not require_skill_md or ((entry / 'SKILL.md').is_file()
                                                                and not is_link(entry / 'SKILL.md'))):
                    names.add(entry.name)
        return sorted(names)

    def skill_providers(self, name):
        return [layer for layer, _ in self.providers(f'skills/{name}', 'dir')]

    def skill_files(self, name):
        """{relative path in the skill: (owner Layer, Path)}; per file the later layer wins.

        Built from `layer_files` (links skipped, D73); the composite and copy mode (2.2a) must
        use this method (or `layer_files`), never their own directory walk. `name` must be one safe
        path segment (no `..`, separators or absolute paths): LayerError otherwise."""
        _skill_segment(name)
        result = {}
        for layer in self.layers:
            for rel in layer_files(layer, f'skills/{name}'):
                result[rel] = (layer, layer.root / 'skills' / name / rel)
        return dict(sorted(result.items()))

    def skill_new_file_owner(self, name):
        """Layer receiving a new file of skill `name` (K4): last provider of `SKILL.md`, else personal. The translation layer attached
        from the core checkout is left out: it is read-only and no layer of the rule, so a new file is judged as without it."""
        found = [item for item in self.providers(f'skills/{name}/SKILL.md') if not item[0].attached]
        return found[-1][0] if found else self.personal

    def instruction_files(self):
        return {name: value for name, value in self.listing('instructions', '.md').items() if name != '_base.md'}

    def agent_files(self):
        return self.listing('agents', '.md')

    def base_fragments(self):
        """Fragments of `instructions/_base.d/*.md` in order: `00-`..`09-` (before the core base)
        then the rest; within a group by layer order, then file name."""
        fragments = []
        for position, layer in enumerate(self.layers):
            directory = layer.root / FRAGMENTS_DIR
            if not directory.is_dir():
                continue
            for entry in _entries(layer, directory):
                if entry.is_file() and entry.name.endswith('.md'):
                    pre = bool(_PRE_FRAGMENT.match(entry.name))
                    fragments.append({'layer': layer.id, 'name': entry.name, 'path': entry,
                                      'position': 'pre' if pre else 'post', '_order': (0 if pre else 1, position, entry.name)})
        fragments.sort(key=lambda item: item['_order'])
        for item in fragments:
            del item['_order']
        return fragments

    def merged_file(self, rel):
        """MergeResult for an aggregated file (see AGGREGATES)."""
        rule = merge_rule(_rel(rel))
        if rule not in AGGREGATES:
            raise LayerError(f'{rel} is not an aggregated file', 'not-aggregate')
        return MERGERS[rule](self)

    def lesson_file(self, path):
        return self.resolve(f'workflow/lessons/{path}')

    # ---- reports
    def to_list_json(self, system=None):
        """`layers list --json` (K14) plus additive fields."""
        return {'schema': SCHEMA, 'status': 'PASS', 'generator_version': generator_version(),
                'layers': [layer.as_json() for layer in self.layers],
                'composed_root': posix(composed_root(system)), 'origin': self.origin,
                'project': posix(self.project) if self.project else None,
                'rule': self.rule['index'] if self.rule else None,
                'notes': list(self.notes)}


_SKILL_SEGMENT = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]*')


def _skill_segment(name):
    """A skill name as one path segment (same rule as the skill expansion); LayerError otherwise."""
    if not isinstance(name, str) or not _SKILL_SEGMENT.fullmatch(name) or '..' in name:
        raise LayerError(f'Unsafe skill name: {name!r}', 'bad-argument')
    return name


def _rel_strict(rel):
    """`_rel` that also rejects absolute paths (POSIX, drive letters, UNC) instead of stripping them."""
    text = str(rel)
    if text.startswith(('/', '\\')) or re.match(r'[A-Za-z]:', text):
        raise LayerError(f'Path escapes the layer: {rel}')
    return _rel(text)


def _rel(rel):
    text = str(rel).replace('\\', '/').strip('/')
    if '..' in PurePosixPath(text).parts:
        raise LayerError(f'Path escapes the layer: {rel}')
    return text


_REPARSE_POINT = 0x400  # FILE_ATTRIBUTE_REPARSE_POINT


def is_link(path):
    """True for a symlink, a junction or another reparse point (D73: not allowed in layers).

    POSIX: `os.lstat` + `S_ISLNK`; Windows also `st_file_attributes & FILE_ATTRIBUTE_REPARSE_POINT`
    and `os.path.isjunction` (Python 3.12+; absent on 3.11, where the attribute covers it)."""
    try:
        info = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & _REPARSE_POINT:
        return True
    isjunction = getattr(os.path, 'isjunction', None)
    return bool(isjunction and isjunction(path))


def _clean(path, root):
    """True when no entry between `root` (exclusive) and `path` (inclusive) is a link."""
    path, root = Path(path), Path(root)
    try:
        parts = path.relative_to(root).parts
    except ValueError:
        return False
    current = root
    for part in parts:
        current = current / part
        if is_link(current):
            return False
    return True


def _entries(layer, directory):
    """Sorted entries of `directory` of `layer` without `.git`/`__pycache__` and without links."""
    if not layer.root_clean or not _clean(directory, layer.root):
        return []
    try:
        items = sorted(Path(directory).iterdir(), key=lambda item: item.name)
    except OSError:
        return []
    return [item for item in items if item.name not in _SKIP_DIRS and not is_link(item)]


def _walk_files(directory, links=None):
    """Relative posix paths of regular files under `directory` (`followlinks=False`).

    D73: a link (symlink, junction, reparse point) is never read; a linked directory excludes
    its whole subtree. Paths of skipped links (relative to `directory`) go to `links`."""
    directory = Path(directory)
    found = []
    for current, dirs, files in os.walk(directory, followlinks=False):
        base = Path(current)
        kept = []
        for name in sorted(dirs):
            if name in _SKIP_DIRS:
                continue
            if is_link(base / name):
                if links is not None:
                    links.append((base / name).relative_to(directory).as_posix())
                continue
            kept.append(name)
        dirs[:] = kept
        for name in files:
            path = base / name
            if is_link(path):
                if links is not None:
                    links.append(path.relative_to(directory).as_posix())
                continue
            if not name.endswith('.pyc'):
                found.append(path.relative_to(directory).as_posix())
    return sorted(found)


def layer_files(layer, rel_dir=''):
    """API for all readers of a layer tree (generator, trust model, composite and copy mode in
    2.2a): relative paths of regular files under `<root>/<rel_dir>`, links skipped (D73). A link
    on the path to `rel_dir` itself gives no files."""
    rel_dir = _rel_strict(rel_dir) if rel_dir else ''
    directory = layer.root / rel_dir if rel_dir else layer.root
    if not layer.root_clean or not directory.is_dir() or not _clean(directory, layer.root):
        return []
    return _walk_files(directory)


def layer_links(layer):
    """D73 violations: paths (relative to the checkout `layer.path`) of links.

    - inside the layer root (`path/subdir`) and on the `subdir` path itself: every link,
      tracked or not (these are what readers would see);
    - elsewhere in the checkout: only links tracked by git (`git ls-files -s -z`, mode 120000),
      so untracked/ignored artefacts (e.g. `.claude/skills/*` written by `skillsync link`) are
      not violations; a checkout without git: every link outside `.git`.
    """
    if not layer.path.is_dir():
        return []
    links = set()
    prefix = f'{layer.subdir}/' if layer.subdir else ''
    current = layer.path
    for part in Path(layer.subdir).parts if layer.subdir else ():
        current = current / part
        if is_link(current):
            links.add(current.relative_to(layer.path).as_posix())
            break
    if layer.root_clean and layer.root.is_dir():
        found = []
        _walk_files(layer.root, found)
        links.update(prefix + rel for rel in found)
    if layer.subdir:
        listed = _git_text(layer.path, 'ls-files', '-s', '-z')
        if listed is not None and listed.returncode == 0:
            for record in listed.stdout.split('\0'):
                meta, _, rel = record.partition('\t')
                if meta.startswith('120000 ') and rel:
                    links.add(rel)
        else:
            found = []
            _walk_files(layer.path, found)
            links.update(found)
    return sorted(links)


def _manifest_name(project):
    path = Path(project) / '.github' / '.skillsync.yaml'
    try:
        data = load_yaml(path.read_text(encoding='utf-8')) if path.is_file() else None
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return None
    name = (data or {}).get('project', {}).get('name') if isinstance(data, dict) and isinstance(data.get('project', {}), dict) else None
    return name if isinstance(name, str) and name else None


def _no_layers_error(config):
    if not config.exists:
        return LayerError(f'Missing machine config: {config.path}. Create layers with `skillsync layers init`/'
                          '`layers add`, or run `skillsync layers migrate`', 'missing-config')
    if config.legacy_library_key:
        return LayerError('Machine config uses the legacy `library:` key, which this generator no longer reads. '
                          'Run `skillsync layers migrate --layer-source core=PATH` (dry-run by default) to convert it '
                          'to `layers`.', 'legacy-config')
    return LayerError('No layers configured. Add one with `skillsync layers add` or run `skillsync layers migrate`.',
                      'no-layers')


def _check_bridge(layer):
    """A config entry with `synthetic` (the legacy bridge of 0.9.x) is refused: BLOCKED with the migration."""
    if layer.synthetic:
        raise LayerError(f'Layer {layer.id} is the legacy bridge (`synthetic`), which this generator no longer '
                         'supports. Run `skillsync layers migrate --layer-source core=PATH --apply` to replace it '
                         'with a real core layer.', 'legacy-config')


def _order_notes(layers, notes):
    kinds = [layer.kind for layer in layers]
    if 'core' in kinds and kinds[0] != 'core':
        notes.append(_finding('core-not-first', 'warning', 'The core layer should be first in `use`', 'core'))
    if 'personal' in kinds and kinds[-1] != 'personal':
        personal = next(layer.id for layer in layers if layer.kind == 'personal')
        notes.append(_finding('personal-not-last', 'warning', 'The personal layer should be last in `use`', personal))


# --------------------------------------------------------------------------- attached translation layer (Z3, Q1 A)

ATTACHED_ID = 'core-en'
ATTACHED_SUBDIR = 'layers/core-en'
ATTACHED_LANGUAGE = 'en'


def _attached_candidate(config):
    """The translation layer of the core checkout (`<core checkout>/layers/core-en`), or None without a core layer. The path comes only
    from `config.layers['core']`: never from a project, a manifest or a `--layer` value. Not read or validated here."""
    core = config.layers.get('core')
    if core is None or core.kind != 'core':
        return None
    return Layer(ATTACHED_ID, 'org', core.path, ATTACHED_SUBDIR, None, None, False, translation=True, attached=True)


def _same_path(left, right):
    return path_case_key(os.path.abspath(str(left))) == path_case_key(os.path.abspath(str(right)))


def _library_path_hint(config):
    """The repair of a core entry `path: <checkout>/library` without `subdir`, else ''. The checkout is NOT taken from the parent of `path`
    (K6: the translation comes only from the checkout the config names); the user names it. Only the existence of the sibling is looked at."""
    core = config.layers.get('core')
    if core is None or core.kind != 'core' or core.subdir or core.path.name != 'library' \
            or (core.path / ATTACHED_SUBDIR).is_dir() or not (core.path.parent / ATTACHED_SUBDIR).is_dir():
        return ''
    return (f' (the core entry of {config.path} names the `library` directory itself; to use the translation beside it set '
            f'`path: {core.path.parent.as_posix()}` and `subdir: library` for the layer `core`)')


def _attached_problem(candidate, ids):
    """Why the candidate may not be attached (a message), else None. Checked BEFORE attaching, so that an invalid layer is never
    in a LayerSet (and cannot make `LayerGate` refuse a project): the same conditions as the `blocked` findings of `check_layers`
    plus the declaration of a translation of the core in the language `en`."""
    if not candidate.root.is_dir():
        return f'there is no directory {ATTACHED_SUBDIR} in the core checkout ({candidate.path})'
    if not candidate.root_clean:
        return f'the path {ATTACHED_SUBDIR} in the core checkout contains a symlink/junction'
    if candidate.meta_error:
        return f'layer.yaml is not valid ({candidate.meta_error})'
    meta = candidate.meta
    if meta is None:
        return 'it has no layer.yaml'
    wrong = [name for name, ok in (('id', meta['id'] == ATTACHED_ID), ('kind', meta['kind'] == 'org'),
                                    ('translation_of', meta['translation_of'] == 'core'),
                                    ('language', meta['language'] == ATTACHED_LANGUAGE)) if not ok]
    if wrong:
        return (f'layer.yaml is not a translation of core with id {ATTACHED_ID} and language {ATTACHED_LANGUAGE} '
                f'(wrong: {", ".join(wrong)})')
    if meta['version'] is None or meta['core_min'] is None:
        return 'layer.yaml has no version or core_min'
    if compare_versions(meta['core_min'], generator_version()) > 0:
        return f'it needs generator >= {meta["core_min"]}'
    missing = [item for item in meta['requires'] if item not in ids and item != ATTACHED_ID]
    if missing:
        return f'it requires layers that are not active ({", ".join(missing)})'
    return None


def attached_translation(config, ids=(), language=None):
    """`(Layer or None, findings)`: the translation layer attached from the core checkout when the key `language` is `en`: the key of the
    machine (R3-3, `language=None`) or, for the file set of a file tracked in a shared repository (Z4, F4), the key of the manifest
    (`language='en'`). `ids` are the ids of the layers
    already in the set. None without a finding when nothing is to be attached (another language, no core, a translation or an id
    `core-en` already in the set); a `warning` finding and None when it cannot be attached: `isolation.allowed_layers` without `core-en`
    (K16), a directory that is missing or does not validate (K6). The layer is `writable=False` and `attached=True`."""
    if (config.language if language is None else language) != ATTACHED_LANGUAGE:
        return None, []
    core, candidate = config.layers.get('core'), _attached_candidate(config)
    if candidate is None or not core.present:
        return None, []
    ids = set(ids)
    if ATTACHED_ID in ids:
        return None, []

    def warn(code, text):
        return None, [_finding(code, 'warning', f'Translation layer {ATTACHED_ID} is not attached: {text}; skills, roles and '
                               'instructions stay in Polish', ATTACHED_ID)]

    if config.allowed_layers is not None and ATTACHED_ID not in config.allowed_layers:
        return warn('translation-layer-not-allowed', f'{ATTACHED_ID} is not in isolation.allowed_layers{_library_path_hint(config)}')
    problem = _attached_problem(candidate, ids)
    if problem:
        return warn('translation-layer-invalid', problem + _library_path_hint(config))
    return candidate, []


def attached_translation_root(config):
    """Root of the attached translation layer for `managed_roots` (W7): always (any language), but only for a clean path (no link
    between the core checkout and the root); None otherwise."""
    candidate = _attached_candidate(config)
    return candidate.root if candidate is not None and candidate.root_clean else None


def rule_layers(layerset):
    """Layers of the set the rule chooses: the project set without the translation layer attached from the machine key."""
    return tuple(layer for layer in layerset.layers if not layer.attached)


def _derived_layerset(layerset, layers_):
    """`layerset` itself when `layers_` are its layers (same ids), else a copy with `layers_` and no resolution notes."""
    if [layer.id for layer in layers_] == layerset.ids:
        return layerset
    return LayerSet(tuple(layers_), layerset.config, layerset.origin, layerset.project, layerset.rule, layerset.matched_path, [])


def file_layerset(layerset, language):
    """`(LayerSet, findings)`: the set of layers a generated file tracked in a shared repository is built from (Z4, Q3 A, L2 A): the set of the
    rule (never the layer attached from the machine key) shaped by the manifest key `language`:
    - None (no key): the set of the rule unchanged, also with a translation layer chosen by hand (K9e);
    - `pl`: without every translation layer whose `language` is declared and is not `pl` (R7, O3 A);
    - `en`: with a translation layer of the rule, else with `core-en` attached from the core checkout, with the same checks as the
      attachment of the machine key (isolation, validation); a layer that cannot be attached is a `warning` finding, never BLOCKED.
    A command with `--layer` and a set without a rule keep their set. The layers are the same objects as in `layerset`."""
    if layerset.origin != 'rule':
        return layerset, []
    base, findings = list(rule_layers(layerset)), []
    if language == 'pl':
        base = [layer for layer in base if not (layer.is_translation and layer.language not in (None, 'pl'))]
    elif language == 'en' and not any(layer.is_translation for layer in base):
        core_at = next((index for index, layer in enumerate(base) if layer.kind == 'core'), None)
        if core_at is not None:
            attached = next((layer for layer in layerset.layers if layer.attached), None)
            found = None
            if attached is None:
                found, findings = attached_translation(layerset.config, [layer.id for layer in base], language='en')
            else:
                found = attached
            if found is not None:
                base.insert(core_at + 1, found)
    return _derived_layerset(layerset, base), findings


def layerset_from_ids(config, ids, *, project=None, rule=None, matched_path=None, origin='rule', rule_ids=None):
    """LayerSet of the layers named by `ids` (ascending precedence) from the machine `config`: the layers of the config, and `core-en` from the
    core checkout when it is not configured (validated like the attached layer). Rebuilds the set a composite or a file was made from
    (`push`, adoption: C2, K21). With `rule_ids` (the ids of the set of the rule) a `core-en` the rule does not name is the attached
    one even when it is also configured. A layer that is not configured, is configured but absent on disk (a set without it would give
    its files to another owner) or cannot be attached (also: `core-en` outside `isolation.allowed_layers`, as `attached_translation`)
    is a LayerError (`bad-variant`); no notes."""
    active = []
    for item in ids:
        layer = config.layers.get(item)
        if item == ATTACHED_ID and (layer is None or (rule_ids is not None and item not in rule_ids)):
            if config.allowed_layers is not None and item not in config.allowed_layers:
                raise LayerError(f'Layer {item} cannot be rebuilt: it is not in isolation.allowed_layers', 'bad-variant')
            candidate = _attached_candidate(config)
            problem = _attached_problem(candidate, set(ids)) if candidate is not None else 'there is no core layer'
            if problem:
                raise LayerError(f'Layer {item} cannot be rebuilt: {problem}', 'bad-variant')
            layer = candidate
        if layer is None:
            raise LayerError(f'Layer {item} is not configured; the set {list(ids)} cannot be rebuilt', 'bad-variant')
        if not layer.present:
            raise LayerError(f'Layer {item} cannot be rebuilt: it is not present at {layer.root}', 'bad-variant')
        active.append(layer)
    return LayerSet(tuple(active), config, origin, project, rule, matched_path, [])


def resolve_layers(project=None, *, layers=None, config=None, cwd=None, system=None):
    """Resolve the active LayerSet.

    - `layers` (`--layer` values) replaces the configured layers for one command;
    - `project`: the first `layer_rules` entry matching the resolved project path (a linked
      worktree matches by its main repository first); no rule = LayerError `no-rule` (BLOCKED);
    - no project: the rule for `cwd` (or its project); inside a project without a rule =
      BLOCKED; outside any project and without a rule: all layers (core, org, personal).
    Absent layer directories are skipped with an `info` note (`layer-absent`).
    """
    system = system or current_system()
    config = config if config is not None else load_machine_config()
    notes = []
    if layers:
        return _override_set(layers, config, notes, project)
    if not config.layers:
        raise _no_layers_error(config)
    origin, rule, matched = 'rule', None, None
    if project is not None:
        project = Path(project).expanduser()
        if project.is_file() and project.name == '.skillsync.yaml':
            project = project.parent.parent
        if not project.exists():
            raise LayerError(f'Project path does not exist: {project}', 'bad-project')
        project = project.resolve()
        rule, matched = match_rule(config, project, system)
        if rule is None:
            raise LayerError(f'No layer_rules entry matches {project}. Add one with '
                             '`skillsync layers use <id> --match <glob>` (or a default rule `match: ["**"]`).', 'no-rule')
    else:
        here = Path(cwd or os.getcwd()).resolve()
        found = find_project_root(here)
        rule, matched = match_rule(config, found or here, system)
        if rule is None and found is not None:
            raise LayerError(f'No layer_rules entry matches {found}. Add one with '
                             '`skillsync layers use <id> --match <glob>`.', 'no-rule')
        project = found
        if rule is None:
            origin = 'all'
    chosen = [config.layers[item] for item in rule['use']] if rule else config.ordered_layers()
    active = []
    for layer in chosen:
        _check_bridge(layer)
        if layer.present:
            active.append(layer)
        else:
            notes.append(_finding('layer-absent', 'info', f'Layer {layer.id} is not present at {layer.root}; skipped', layer.id))
    core_at = next((index for index, layer in enumerate(active) if layer.kind == 'core'), None)
    if core_at is not None and not any(layer.is_translation for layer in active):   # never for --layer; right after the core (Q1 A)
        attached, found = attached_translation(config, [layer.id for layer in active])
        notes.extend(found)
        if attached is not None:
            active.insert(core_at + 1, attached)
    if rule:
        _order_notes(chosen, notes)
        for other in config.rules:   # the first matching rule wins, so a later rule with the very same match never takes effect
            if other['index'] > rule['index'] and other['match'] == rule['match']:
                notes.append(_finding('rule-unreachable', 'warning',
                                      f'layer_rules[{other["index"]}] has the same match as layer_rules[{rule["index"]}], which is '
                                      'chosen first, so it never takes effect; merge its layers into the first one or delete it'))
    if project is not None and rule is not None:
        name = _manifest_name(project)
        if name:
            paths = [normalize_path(item, system) for item in {project, matched} if item]
            wanted = '/' + _norm_text(name.strip('/'), system)
            if not any(item.endswith(wanted) for item in paths):
                notes.append(_finding('project-name-mismatch', 'warning',
                                      f'project.name {name!r} does not match the project path; layers are chosen '
                                      'by path only'))
    return LayerSet(tuple(active), config, origin, project, rule, matched, notes)


def _override_set(values, config, notes, project):
    active, seen = [], set()
    ids = [parse_layer_flag(value).id for value in values]
    for value in values:
        override = parse_layer_flag(value)
        if override.id in seen:
            raise LayerError(f'--layer {override.id} given twice', 'bad-layer-flag')
        seen.add(override.id)
        known = config.layers.get(override.id)
        meta, _ = read_layer_yaml(override.path)
        kind = known.kind if known else (meta or {}).get('kind') or ('core' if override.id == 'core' else None)
        if kind is None:
            raise LayerError(f'--layer {override.id}: kind unknown (no config entry and no layer.yaml)', 'bad-layer-flag')
        writable = known.writable if known and not known.synthetic else None
        translation, attached = bool(known and known.translation), False
        if override.id == ATTACHED_ID:   # the status of a translation only for the computed directory (K7): the path is compared for this id only
            candidate = _attached_candidate(config)
            matches = candidate is not None and _same_path(candidate.root, override.path) \
                and _attached_problem(candidate, {item.id for item in active} | set(ids)) is None
            configured = bool(known and known.translation and _same_path(known.root, override.path))
            translation, attached = configured or matches, matches and not configured
            if attached:
                writable = False
        layer = Layer(override.id, kind, override.path, '', known.source if known else None, None, writable,
                      translation=translation, attached=attached)
        if layer.present:
            active.append(layer)
        else:
            notes.append(_finding('layer-absent', 'info', f'Layer {layer.id} is not present at {layer.root}; skipped', layer.id))
    personal = [layer.id for layer in active if layer.kind == 'personal']
    if len(personal) > 1:
        raise LayerError(f'More than one personal layer: {", ".join(personal)}', 'bad-layer-flag')
    cores = [layer.id for layer in active if layer.kind == 'core']
    if len(cores) > 1:
        raise LayerError(f'More than one core layer: {", ".join(cores)}', 'bad-layer-flag')
    _order_notes(active, notes)
    if project is not None:
        project = Path(project).expanduser().resolve()
    return LayerSet(tuple(active), config, 'override', project, None, None, notes)


# --------------------------------------------------------------------------- merge semantics

def merge_rule(rel):
    """Row of the merge table for a path relative to a layer root.

    Values: `not-composed`, `core-only`, `base-fragment`, `instruction`, `skill`, `agent`,
    `per-file`, `lesson-file` and the AGGREGATES keys (`codex`, `defaults`, `catalog`,
    `profiles`, `cause-keys`, `lessons-index`).
    """
    rel = _rel(rel)
    parts = rel.split('/')
    first = parts[0]
    if (rel == LAYER_FILE or first in ('leakguard', '.leakguard', '.git', '.github')
            or (len(parts) == 1 and re.match(r'(?i)(README|CHANGELOG|NOTICE|LICENSE)', rel))
            or (len(parts) == 1 and rel.startswith('.git'))):
        return 'not-composed'
    if rel in CORE_ONLY_FILES or first in ('hooks', 'output-styles'):
        return 'core-only'
    if rel.startswith(FRAGMENTS_DIR + '/'):
        return 'base-fragment'
    for name, (base, directory) in AGGREGATES.items():
        if rel == base or (directory and rel.startswith(directory + '/')):
            return name
    if first == 'instructions' and len(parts) == 2 and rel.endswith('.md'):
        return 'instruction'
    if first == 'skills':
        return 'skill'
    if first == 'agents':
        return 'agent'
    if rel.startswith('workflow/lessons/'):
        return 'lesson-file'
    return 'per-file'


@dataclass
class MergeResult:
    """Merged data of an aggregated file.

    `owners`: element key -> layer id (keys as in `allow_override`, e.g.
    `validation.checks:<id>`, `codex.yaml:agents.reviewer.sandbox_mode`); `sources`:
    [(layer id, Path)] in merge order; `overrides`: [(key, previous layer, new layer)] when a
    later layer replaced an element with a different value (informational, "later wins");
    the trust model does not use it (see `trust_findings`, which compares with core values);
    `conflicts`: findings (e.g. `alias-collision`).
    """
    data: dict
    owners: dict = field(default_factory=dict)
    sources: list = field(default_factory=list)
    overrides: list = field(default_factory=list)
    conflicts: list = field(default_factory=list)


def _load_mapping(path, layer_id):
    try:
        data = load_yaml(Path(path).read_text(encoding='utf-8'))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        raise LayerError(f'Layer {layer_id}: {path} is unreadable ({type(exc).__name__})', 'merge-invalid') from None
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise LayerError(f'Layer {layer_id}: {path} must be a mapping', 'merge-invalid')
    return data


def _aggregate_sources(layerset, name):
    base, directory = AGGREGATES[name]
    sources = []
    for layer in layerset.layers:
        path = layer.root / base
        if path.is_file() and layer.root_clean and _clean(path, layer.root):
            sources.append((layer, path))
        if directory and (layer.root / directory).is_dir():
            for entry in _entries(layer, layer.root / directory):
                if entry.is_file() and entry.suffix in ('.yaml', '.yml'):
                    sources.append((layer, entry))
    return sources


def _content_key(item):
    return json.dumps(item, sort_keys=True, ensure_ascii=False, default=str)


def _merge_owned(base, over, layer_id, prefix, result, special):
    """Deep merge `over` into `base` (maps merged, lists replaced) recording leaf owners."""
    for key, value in over.items():
        path = prefix + (key,)
        dotted = '.'.join(str(part) for part in path)
        rule = special(path)
        current = base.get(key)
        if rule == 'id-list' and isinstance(value, list):
            base[key] = _merge_id_list(current if isinstance(current, list) else [], value, layer_id, dotted, result)
        elif rule in ('append', 'union') and isinstance(value, list):
            items = list(current) if isinstance(current, list) else []
            seen = {_content_key(item) for item in items}
            for item in value:
                if _content_key(item) not in seen:
                    seen.add(_content_key(item))
                    items.append(copy.deepcopy(item))
            base[key] = items
        elif isinstance(value, dict):
            if not isinstance(current, dict):
                _record_override(result, result['prefix'] + dotted, layer_id, key in base and current != value)
                base[key] = {}
            _merge_owned(base[key], value, layer_id, path, result, special)
        else:
            owner_key = result['prefix'] + dotted
            _record_override(result, owner_key, layer_id, key in base and current != value)
            base[key] = copy.deepcopy(value)
            result['owners'][owner_key] = layer_id


def _record_override(result, owner_key, layer_id, changed):
    previous = result['owners'].get(owner_key)
    if changed and previous is not None and previous != layer_id:
        result['overrides'].append((owner_key, previous, layer_id))


def _merge_id_list(current, value, layer_id, dotted, result):
    items = [copy.deepcopy(item) for item in current]
    positions = {item.get('id'): index for index, item in enumerate(items) if isinstance(item, dict) and isinstance(item.get('id'), str)}
    for item in value:
        identity = item.get('id') if isinstance(item, dict) else None
        if not isinstance(identity, str):
            items.append(copy.deepcopy(item))
            continue
        key = f'{dotted}:{identity}'
        if identity in positions:
            _record_override(result, key, layer_id, items[positions[identity]] != item)
            items[positions[identity]] = copy.deepcopy(item)
        else:
            positions[identity] = len(items)
            items.append(copy.deepcopy(item))
        result['owners'][key] = layer_id
    return items


def _merge_generic(layerset, name, special, prefix, unwrap=None):
    merged = MergeResult({})
    state = {'owners': merged.owners, 'overrides': merged.overrides, 'prefix': prefix}
    for layer, path in _aggregate_sources(layerset, name):
        data = _load_mapping(path, layer.id)
        if unwrap and unwrap in data and isinstance(data[unwrap], dict):
            data = data[unwrap]
        merged.sources.append((layer.id, path))
        _merge_owned(merged.data, data, layer.id, (), state, special)
    return merged


def merged_defaults(layerset):
    """`workflow/defaults.yaml`: maps merged, lists replaced; `validation.checks[]` and
    `guardrails.rules[]` joined by `id`; `routing.rules[]`, `guardrails.checks[]` and `review.prototype[]` appended
    in layer order with deduplication by content. Owner keys: `<section>.<list>:<id>`."""
    def special(path):
        if path in DEFAULTS_ID_LISTS:
            return 'id-list'
        if path in DEFAULTS_APPEND_LISTS:
            return 'append'
        return None
    return _merge_generic(layerset, 'defaults', special, '', unwrap='workflow')


def merged_codex(layerset):
    """`codex.yaml`: maps merged deeply, `exclude_skills` = union; owner keys `codex.yaml:<dotted>`."""
    return _merge_generic(layerset, 'codex', lambda path: 'union' if path in CODEX_UNION_LISTS else None, 'codex.yaml:')


def _merge_named_maps(layerset, name, sections, prefix):
    merged = MergeResult({})
    for layer, path in _aggregate_sources(layerset, name):
        data = _load_mapping(path, layer.id)
        merged.sources.append((layer.id, path))
        for key, value in data.items():
            if key in sections and isinstance(value, dict):
                target = merged.data.setdefault(key, {})
                if not isinstance(target, dict):
                    target = merged.data[key] = {}
                for item, entry in value.items():
                    owner = f'{prefix}:{key}.{item}'
                    previous = merged.owners.get(owner)
                    if previous is not None and previous != layer.id and target.get(item) != entry:
                        merged.overrides.append((owner, previous, layer.id))
                    target[item] = copy.deepcopy(entry)
                    merged.owners[owner] = layer.id
            else:
                merged.data[key] = copy.deepcopy(value)
    return merged


def merged_skill_catalog(layerset):
    """`skill-catalog.yaml` + `skill-catalog.d/*.yaml`: union of `skills` and `orgs`; key collision: later."""
    return _merge_named_maps(layerset, 'catalog', ('skills', 'orgs'), 'skill-catalog')


def merged_skill_profiles(layerset):
    """`skill-profiles.yaml` + `.d/`: per profile (and `default`) union of skill lists, deduplicated."""
    merged = MergeResult({})
    for layer, path in _aggregate_sources(layerset, 'profiles'):
        data = _load_mapping(path, layer.id)
        merged.sources.append((layer.id, path))
        for key, value in data.items():
            if key == 'default' and isinstance(value, list):
                target = merged.data.setdefault('default', [])
                target.extend(item for item in value if item not in target)
            elif key == 'profiles' and isinstance(value, dict):
                profiles = merged.data.setdefault('profiles', {})
                for profile, skills in value.items():
                    target = profiles.setdefault(profile, [])
                    for item in skills if isinstance(skills, list) else []:
                        if item not in target:
                            target.append(item)
                    merged.owners.setdefault(f'skill-profiles:{profile}', layer.id)
            else:
                merged.data[key] = copy.deepcopy(value)
    return merged


def merged_cause_keys(layerset):
    """`cause-keys.yaml` + `.d/`: union of keys and aliases; a duplicate key: the later layer's
    `description`; an alias claimed by two keys (or equal to a key) across layers is a conflict
    (`alias-collision`, error in `layers check`) and is not added."""
    merged = MergeResult({})
    aliases = {}   # alias -> (key, layer)
    owners = {}    # key -> layer
    for layer, path in _aggregate_sources(layerset, 'cause-keys'):
        data = _load_mapping(path, layer.id)
        merged.sources.append((layer.id, path))
        for top, value in data.items():
            if top != 'keys':
                merged.data[top] = copy.deepcopy(value)
        keys = data.get('keys') or {}
        if not isinstance(keys, dict):
            raise LayerError(f'Layer {layer.id}: {path}: keys must be a mapping', 'merge-invalid')
        target = merged.data.setdefault('keys', {})
        for key, entry in keys.items():
            entry = entry if isinstance(entry, dict) else {}
            if key in aliases:
                holder = aliases[key]
                merged.conflicts.append(_finding('alias-collision', 'error', f'cause key {key} (layer {layer.id}) is '
                                                 f'already an alias of {holder[0]} (layer {holder[1]})', layer.id))
                continue
            current = target.setdefault(key, {'description': None, 'aliases': []})
            if 'description' in entry:
                current['description'] = entry['description']
            if key in owners and owners[key] != layer.id:
                merged.overrides.append((f'cause-keys:{key}', owners[key], layer.id))
            owners[key] = layer.id
            merged.owners[f'cause-keys:{key}'] = layer.id
            for alias in entry.get('aliases') or []:
                holder = aliases.get(alias)
                if alias in target and alias != key:
                    merged.conflicts.append(_finding('alias-collision', 'error', f'alias {alias} of {key} (layer '
                                                     f'{layer.id}) is a cause key of layer {owners.get(alias)}', layer.id))
                    continue
                if holder is not None and holder[0] != key:
                    merged.conflicts.append(_finding('alias-collision', 'error', f'alias {alias} of {key} (layer '
                                                     f'{layer.id}) already belongs to {holder[0]} (layer {holder[1]})',
                                                     layer.id))
                    continue
                if alias not in current['aliases']:
                    current['aliases'].append(alias)
                aliases.setdefault(alias, (key, layer.id))
    return merged


def merged_lessons_index(layerset):
    """`workflow/lessons/index.yaml` + `index.d/`: union of records by `path` (later replaces in place)."""
    merged = MergeResult({})
    records, positions = [], {}
    for layer, path in _aggregate_sources(layerset, 'lessons-index'):
        data = _load_mapping(path, layer.id)
        merged.sources.append((layer.id, path))
        for key, value in data.items():
            if key != 'lessons':
                merged.data[key] = copy.deepcopy(value)
        for record in data.get('lessons') or []:
            rel = record.get('path') if isinstance(record, dict) else None
            if not isinstance(rel, str):
                records.append(copy.deepcopy(record))
                continue
            key = f'lessons:{rel}'
            if rel in positions:
                previous = merged.owners.get(key)
                if previous is not None and previous != layer.id and records[positions[rel]] != record:
                    merged.overrides.append((key, previous, layer.id))
                records[positions[rel]] = copy.deepcopy(record)
            else:
                positions[rel] = len(records)
                records.append(copy.deepcopy(record))
            merged.owners[key] = layer.id
    merged.data['lessons'] = records
    return merged


def merged_tools_index(layerset):
    """`tools/index.yaml` of the layers (CORE-1140-SUP-TOOLS): the records of all layers in one deterministic list.

    `data['tools']`: the visible records, `data['hidden']`: the records a higher layer replaced through `supersedes` (each with `hidden_by`: the id of
    the record and of its layer). A record has the fields of `tools_index.parse_record` plus `layer`, `layer_kind` and `root` (the root of the layer
    that wrote it: `path` is relative to THAT root, never resolved through `resolve`, where the later layer wins per file).
    Rules: the order of `layerset.layers` is the order of merging; the same id in several layers: the later layer replaces the whole record and the
    record keeps the position of the first occurrence (`info` `tool-id-shadowed`); a record hides records of LOWER layers listed in its `supersedes`
    (a hidden record loses its own `supersedes`, so there are no chains and no cycles); a `supersedes` of itself, of an unknown id or of a record of the
    same or a higher layer is ignored (`info` `tool-supersedes-ignored`). A broken file or record is skipped with `tools-index-invalid` (warning) and
    never raises: the tools are an aid and must not block `route` or `doctor`."""
    merged = MergeResult({'tools': [], 'hidden': []})
    order, effective, rank = [], {}, {}
    for position, layer in enumerate(layerset.layers):
        path = layer.root / tools_index.INDEX_PATH
        try:
            present = layer.root_clean and (path.is_symlink() or path.is_file())
        except OSError:   # no permission on the directory: the same as a missing index
            present = False
        if not present:
            continue
        if not _clean(path, layer.root):   # a link anywhere on the way (D73): never read, like the other aggregates
            merged.conflicts.append(_finding('tools-index-invalid', 'warning',
                                             f'{layer.id}:{tools_index.INDEX_PATH}: a link on the way; links in layers are never read', layer.id))
            continue
        records, errors = tools_index.read_index_file(path, f'{layer.id}:{tools_index.INDEX_PATH}')
        merged.sources.append((layer.id, path))
        for message in errors:
            merged.conflicts.append(_finding('tools-index-invalid', 'warning', message, layer.id))
        for record in records:
            record = dict(record, layer=layer.id, layer_kind=layer.kind, root=posix(layer.root))
            if record['id'] in effective:
                merged.conflicts.append(_finding('tool-id-shadowed', 'info', f'tool {record["id"]} of layer {layer.id} replaces the one of layer '
                                                 f'{effective[record["id"]]["layer"]}', layer.id))
            else:
                order.append(record['id'])
            effective[record['id']] = record
            rank[record['id']] = position
            merged.owners[f'tools:{record["id"]}'] = layer.id
    hidden = {}
    for record_id in sorted(effective, key=lambda item: (-rank[item], item)):   # from the highest layer down; a hidden record applies nothing
        record = effective[record_id]
        if record_id in hidden:
            continue
        for target in record['supersedes']:
            if target == record_id or target not in effective or rank[target] >= rank[record_id]:
                merged.conflicts.append(_finding('tool-supersedes-ignored', 'info', f'tool {record_id} of layer {record["layer"]}: `supersedes` {target} '
                                                 'names itself, an unknown tool or a tool of the same or a higher layer; ignored', record['layer']))
            elif target not in hidden:
                hidden[target] = {'id': record_id, 'layer': record['layer']}
    for record_id in order:
        record = effective[record_id]
        if record_id in hidden:
            merged.data['hidden'].append(dict(record, hidden_by=hidden[record_id]))
        else:
            merged.data['tools'].append(record)
    return merged


MERGERS = {
    'codex': merged_codex,
    'defaults': merged_defaults,
    'catalog': merged_skill_catalog,
    'profiles': merged_skill_profiles,
    'cause-keys': merged_cause_keys,
    'lessons-index': merged_lessons_index,
    'tools-index': merged_tools_index,
}


def fragment_block(layer_id, name, text):
    """Text of one `_base.d` fragment wrapped in its markers."""
    body = text if text.endswith('\n') else text + '\n'
    return (FRAGMENT_BEGIN.format(layer=layer_id, name=name) + '\n' + body
            + FRAGMENT_END.format(layer=layer_id, name=name) + '\n')


# --------------------------------------------------------------------------- findings engine

def override_allowed(config, key):
    """True when `allow_override` contains the element key or core file path.

    Entries are `fnmatch.fnmatchcase` globs: `*` matches any characters **including `/` and
    `.`** (so `skills/feature/*` covers nested files, `codex.yaml:agents.*` every role key)."""
    return any(fnmatch.fnmatchcase(key, pattern) for pattern in config.allow_override)


def _element_allowed(config, key):
    """Consent for a guarded element key.

    `codex.yaml` keys are paths in a tree: consent for a key also covers all its descendants
    (`key + '.'` prefix), including after a change of type (leaf replaced by a subtree).
    Elements of lists with `id` (`validation.checks:<id>`, `guardrails.rules:<id>`) are atomic:
    consent for `a` does not cover `a.b`. Globs as in `override_allowed`.
    """
    if override_allowed(config, key):
        return True
    if _role_of(key) is None:
        return False
    parts = key.split('.')
    return any(override_allowed(config, '.'.join(parts[:end])) for end in range(len(parts) - 1, 1, -1))


TRUST_FILE_RULES = ('skill', 'agent')
TRANSLATABLE_RULES = ('skill', 'agent')   # the file kinds (Markdown texts only) a translation layer may replace without `allow_override`
TRUST_FILE_PREFIXES = ('workflow/trackers/', 'hooks/')


def _fold_rel(rel):
    """Case-insensitive identity of a relative path (same result on every system)."""
    return '/'.join(part.casefold() for part in _rel(rel).split('/'))


def _trusted_file(rel):
    """Core files guarded by the trust model: skill files, roles, tracker adapters, hooks.
    Classified on the case-folded path (`Skills/X/SKILL.md` is a skill file)."""
    folded = _fold_rel(rel)
    return merge_rule(folded) in TRUST_FILE_RULES or folded.startswith(TRUST_FILE_PREFIXES)


def _case_groups(names):
    groups = {}
    for name in names:
        groups.setdefault(name.casefold(), []).append(name)
    return [sorted(set(items)) for items in groups.values() if len(set(items)) > 1]


def case_collisions(layerset):
    """`case-collision` (error): names that differ only by letter case in what the generator
    lists across the active layers (skills, files of a skill, instructions, roles, tracker and
    project files). On a case-insensitive file system they would be the same file."""
    findings = []

    def report(where, names):
        for group in _case_groups(names):
            findings.append(_finding('case-collision', 'error',
                                     f'{where}: {", ".join(group)} differ only by letter case'))

    names = set()
    for layer, directory in layerset.providers('skills', 'dir'):
        names.update(entry.name for entry in _entries(layer, directory) if entry.is_dir())
    report('skills', names)
    variants = {}
    for name in sorted(names):
        variants.setdefault(name.casefold(), []).append(name)
    for group in variants.values():  # files of one skill (all its case variants) across layers
        files = [rel for name in group for layer, directory in layerset.providers(f'skills/{name}', 'dir')
                 for rel in layer_files(layer, f'skills/{name}')]
        report(f'skills/{group[0]}', files)
    for rel_dir in ('instructions', 'agents', 'workflow/trackers', 'workflow/projects'):
        entries = set()
        for layer, directory in layerset.providers(rel_dir, 'dir'):
            entries.update(entry.name for entry in _entries(layer, directory))
        report(rel_dir, entries)
    return findings


def _same_file(left, right):
    try:
        return Path(left).read_bytes() == Path(right).read_bytes()
    except OSError:
        return False


def _flat(value, prefix=()):
    """{dotted key: leaf value} of a mapping (lists are leaves)."""
    if isinstance(value, dict) and value:
        result = {}
        for key, item in value.items():
            result.update(_flat(item, prefix + (str(key),)))
        return result
    return {'.'.join(prefix): value}


def _protected_elements(layerset):
    """{element key: value} of trust-guarded elements in the merge result of `layerset`.

    Keys: `validation.checks:<id>`, `guardrails.rules:<id>` (merged `workflow/defaults.yaml`)
    and `codex.yaml:agents.<role>.<dotted key>` (leaves of each role in merged `codex.yaml`).
    Computed from the same MERGERS as the generator uses, so whatever a layer does to the
    containers (`null`, `{}`, a scalar, another type) shows up as a missing or changed element.
    """
    elements = {}
    defaults = merged_defaults(layerset).data
    for section, name in DEFAULTS_ID_LISTS:
        container = defaults.get(section)
        items = container.get(name) if isinstance(container, dict) else None
        for item in items if isinstance(items, list) else []:
            if isinstance(item, dict) and isinstance(item.get('id'), str):
                elements[f'{section}.{name}:{item["id"]}'] = item
    for record in merged_tools_index(layerset).data['tools']:   # `usage` of a record is run by an agent: replacing or hiding it needs consent
        elements[f'tools:{record["id"]}'] = {key: value for key, value in record.items() if key not in ('layer', 'layer_kind', 'root')}
    agents = merged_codex(layerset).data.get('agents')
    if isinstance(agents, dict):
        for role, value in agents.items():
            if isinstance(value, dict):
                # `_flat` keeps an empty role as `agents.<role>: {}`, so adding a key to an empty
                # core role is a change of that element and needs consent.
                for key, leaf in _flat(value, ('agents', str(role))).items():
                    elements[f'codex.yaml:{key}'] = leaf
            else:
                elements[f'codex.yaml:agents.{role}'] = value
    return elements


_ROLE_PREFIX = 'codex.yaml:agents.'


def _role_of(key):
    """Role name of a `codex.yaml:agents.<role>[.<key>]` element key, else None."""
    return key[len(_ROLE_PREFIX):].split('.')[0] if key.startswith(_ROLE_PREFIX) else None


def _changed_elements(core_elements, merged_elements):
    """Keys of guarded core elements that vanished or changed in a merge result, plus new keys
    in roles that exist in core (all role keys of core roles are guarded)."""
    changed = [key for key, value in core_elements.items()
               if key not in merged_elements or merged_elements[key] != value]
    roles = {_role_of(key) for key in core_elements} - {None}
    for key in merged_elements:
        if key not in core_elements and _role_of(key) in roles:
            changed.append(key)
    return sorted(set(changed))


def _collapse_role_keys(keys):
    """Report a leaf replaced by a subtree (or back) once: among `codex.yaml` role keys keep
    the outermost of prefix-related keys. Element keys with `id` are never collapsed (an id
    may contain dots)."""
    kept = []
    for key in sorted(set(keys), key=lambda item: (item.count('.'), item)):
        if _role_of(key) is not None and any(_role_of(other) is not None and key.startswith(other + '.')
                                             for other in kept):
            continue
        kept.append(key)
    return sorted(kept)


def merge_findings(layerset):
    """Findings of the merge semantics (independent of the trust model): `merge-invalid`,
    `alias-collision` and other merge conflicts, `core-only-ignored`, `instruction-collision`."""
    findings = []
    for layer in layerset.layers:
        if layer.kind == 'core':
            continue
        for rel in layer_files(layer):
            if merge_rule(rel) == 'core-only' and not (rel == BASE_FILE and layer.is_translation):
                findings.append(_finding('core-only-ignored', 'warning',
                                         f'{rel} is taken only from the core layer; ignored in {layer.id}', layer.id))
    seen = {}
    for layer in layerset.layers:
        for rel in layer_files(layer):
            if merge_rule(rel) == 'instruction' and not layer.is_translation:   # a translation replaces the text of the core by design
                seen.setdefault(rel, []).append(layer.id)
    for rel, owners in sorted(seen.items()):
        if len(owners) > 1:
            findings.append(_finding('instruction-collision', 'warning',
                                     f'{rel} is provided by {", ".join(owners)}; {owners[-1]} wins', owners[-1]))
    findings.extend(case_collisions(layerset))
    for merger in MERGERS.values():
        try:
            findings.extend(merger(layerset).conflicts)
        except LayerError as exc:
            findings.append(_finding('merge-invalid', 'error', str(exc)))
    return findings


def trust_findings(layerset):
    """`override-without-consent` (error) for an org layer that changes a guarded core element
    without `allow_override`.

    Guarded (spec, "Model zaufania"): existing core skill files, roles `agents/*`, tracker
    adapters `workflow/trackers/*` (file content compared with core), checks with `id`
    (`validation.checks`, `guardrails.rules`) and every role key of a core role in `codex.yaml`
    (change, removal and addition; a new org role is allowed). Elements are compared on the
    merge result of [core, org] for each org layer separately, so a changed container type
    cannot hide a removal and an identical copy (or `{}`) is not an override. `hooks/*` are
    core-only; catalog entries and cause-key descriptions follow "later wins".
    """
    core = layerset.core
    if core is None:
        return []
    findings = []
    # Same lookup as the generator (`layer_files`: links are skipped, never followed, D73);
    # paths are compared case-insensitively on every system.
    core_files = {}
    for rel in layer_files(core):
        if _trusted_file(rel):
            core_files.setdefault(_fold_rel(rel), rel)
    try:
        core_elements = _protected_elements(LayerSet((core,), layerset.config, 'override'))
    except LayerError:
        core_elements = None  # reported by merge_findings
    for layer in layerset.layers:
        if layer.kind != 'org':
            continue
        for rel in layer_files(layer):
            core_rel = core_files.get(_fold_rel(rel))
            if core_rel is None or _same_file(layer.root / rel, core.root / core_rel):
                continue
            if layer.is_translation and _fold_rel(rel).endswith('.md') and merge_rule(_fold_rel(rel)) in TRANSLATABLE_RULES:
                continue   # a translation replaces skill and role texts of the core by design; trackers and hooks stay guarded
            if not (override_allowed(layerset.config, core_rel) or override_allowed(layerset.config, rel)):
                findings.append(_finding('override-without-consent', 'error',
                                         f'{rel} overrides a core file without allow_override', layer.id))
        if core_elements is None:
            continue
        try:
            merged = _protected_elements(LayerSet((core, layer), layerset.config, 'override'))
        except LayerError:
            continue  # unreadable layer file: merge-invalid from merge_findings
        denied = [key for key in _changed_elements(core_elements, merged)
                  if not _element_allowed(layerset.config, key)]
        for key in _collapse_role_keys(denied):
            findings.append(_finding('override-without-consent', 'error',
                                     f'{key} overrides a core element without allow_override', layer.id))
    return findings


def _requires_cycles(layers):
    graph = {layer.id: list((layer.meta or {}).get('requires', [])) for layer in layers}
    cycles, state = [], {}

    def visit(node, stack):
        state[node] = 1
        for nxt in graph.get(node, []):
            if nxt not in graph:
                continue
            if state.get(nxt) == 1:
                cycles.append(stack[stack.index(nxt):] + [nxt])
            elif not state.get(nxt):
                visit(nxt, stack + [nxt])
        state[node] = 2

    for node in graph:
        if not state.get(node):
            visit(node, [node])
    return cycles


def _hook_findings(layer):
    from .security import leakguard
    state = leakguard.hook_state(layer.path)
    broken = []
    if state['state'] in ('ok', 'legacy'):
        broken = [_finding('hook-command-missing', 'error',
                           f'The {item["hook"]} hook of layer {layer.id} runs a {item["kind"]} that does not exist '
                           f'({Path(item["path"]).name}); run `skillsync leakguard install-hook {layer.path}` '
                           f'(or `skillsync layers add` for the layer) or remove the managed block', layer.id)
                  for item in leakguard.hook_command_problems(layer.path)]
    if state['state'] == 'ok':
        return broken
    if state['state'] == 'legacy':
        return broken + [_finding('hook-legacy', 'warning', f'Hooks of layer {layer.id} use the old explicit-input block; '
                         f'run `skillsync leakguard install-hook {layer.path}`', layer.id)]
    if state['state'] == 'not-git':
        return [_finding('hook-missing', 'error', f'Writable layer {layer.id} is not a git repository; '
                         'pre-commit/pre-push hooks cannot guard it. A writable layer must be a git clone: clone its repository and register '
                         'that clone with `skillsync layers add <id> --kind <kind> --source <repository>`', layer.id)]
    hint = state.get('reason') or f'run `skillsync leakguard install-hook {layer.path}`'
    return [_finding('hook-missing', 'error', f'Writable layer {layer.id} lacks the leakguard pre-commit/pre-push '
                     f'hooks ({", ".join(state["missing"])}); {hint}', layer.id)]


ATTRIBUTION_DIRS = ('instructions', 'skills', 'agents', 'workflow', 'output-styles', 'tools')
ATTRIBUTION_SUFFIXES = ('.md', '.yaml', '.yml', '.txt', '.toml', '.json')
ATTRIBUTION_FILE_LIMIT = 1 << 20


def attribution_findings(layer):
    """`attribution-text` (error) for every text file of the layer (instructions, skills, agents, workflow) that matches a pattern of the ban on
    AI attribution: a layer that tells the agent to add such a footer contradicts the core rule. The message names the file,
    the line and the pattern id, never the matched text."""
    from .security import attribution
    try:
        rules = attribution.enforced()
    except attribution.AttributionError as error:
        return [_finding('attribution-data-invalid', 'blocked', str(error), layer.id)]
    found = []
    for sub in ATTRIBUTION_DIRS:
        base = layer.root / sub
        if not base.is_dir() or is_link(base):
            continue
        for directory, names, files in os.walk(base):
            names[:] = sorted(name for name in names if not is_link(Path(directory) / name))
            for name in sorted(files):
                path = Path(directory) / name
                if path.suffix.lower() not in ATTRIBUTION_SUFFIXES or is_link(path):
                    continue
                try:
                    if path.stat().st_size > ATTRIBUTION_FILE_LIMIT:
                        continue
                    text = path.read_text(encoding='utf-8', errors='replace')
                except OSError:
                    continue
                for number, line in enumerate(text.splitlines(), 1):
                    for rule in rules:
                        if rule['compiled'].search(line):
                            found.append(_finding('attribution-text', 'error',
                                                  f'Layer {layer.id}: {path.relative_to(layer.root).as_posix()}:{number} contains text of the banned '
                                                  f'AI attribution (pattern {rule["id"]}); remove it, the core rule forbids footers and signatures of AI tools',
                                                  layer.id))
                            break   # one finding per line
    return found


def check_layers(layerset, *, version=None, hooks=True, trust=True, orphans=True, cache_dir=None):
    """Findings `[{code, layer, message, severity}]` for a LayerSet (severity: blocked,
    error, warning, info). Status mapping: `findings_status`. `layers check` (2.4), `link`
    (2.2a) and `doctor` (2.3) build on it. `trust=False` skips only `override-without-consent`
    (`merge_findings` always run)."""
    version = version or generator_version()
    findings = list(layerset.notes)
    if layerset.core is None:
        findings.append(_finding('core-missing', 'blocked', 'No core layer is active'))
    ids = set(layerset.ids)
    for layer in layerset.layers:
        meta = layer.meta
        if layer.meta_error:
            findings.append(_finding('layer-yaml-invalid', 'blocked', layer.meta_error, layer.id))
        elif meta is None:
            findings.append(_finding('layer-yaml-missing', 'blocked',
                                     f'Layer {layer.id} has no layer.yaml (version and core_min unknown)', layer.id))
        else:
            if meta['id'] != layer.id:
                findings.append(_finding('id-mismatch', 'blocked', f'layer.yaml id {meta["id"]} differs from the '
                                         f'configured id {layer.id}', layer.id))
            if meta['kind'] != layer.kind:
                findings.append(_finding('kind-mismatch', 'blocked', f'layer.yaml kind {meta["kind"]} differs from '
                                         f'the configured kind {layer.kind}', layer.id))
            if meta['version'] is None:
                findings.append(_finding('version-missing', 'blocked', f'Layer {layer.id}: layer.yaml has no version', layer.id))
            if meta['core_min'] is None:
                findings.append(_finding('core-min-missing', 'blocked', f'Layer {layer.id}: layer.yaml has no core_min', layer.id))
            elif compare_versions(meta['core_min'], version) > 0:
                findings.append(_finding('core-min-unmet', 'blocked', f'Layer {layer.id} needs generator '
                                         f'>= {meta["core_min"]}, this is {version}', layer.id))
            for required in meta['requires']:
                if required not in ids:
                    findings.append(_finding('requires-unmet', 'blocked',
                                             f'Layer {layer.id} requires layer {required}, which is not active', layer.id))
            if layer.kind == 'core' and meta['version'] and meta['version'] != version:
                findings.append(_finding('core-version-mismatch', 'warning', f'Core layer version {meta["version"]} '
                                         f'differs from the generator version {version}', layer.id))
        for label, pattern in (('README', 'README*'), ('CHANGELOG', 'CHANGELOG*')):
            if not any(any(directory.glob(pattern)) for directory in {layer.root, layer.path} if directory.is_dir()):
                findings.append(_finding(f'{label.lower()}-missing', 'warning', f'Layer {layer.id} has no {label}', layer.id))
        if hooks and layer.writable:
            findings.extend(_hook_findings(layer))
        if layer.meta is not None:
            findings.extend(attribution_findings(layer))
            findings.extend(supersedes_findings(layer))
            findings.extend(feedback_findings(layer))
            findings.extend(budget_findings(layer))
            findings.extend(_finding(code, 'warning', message, layer.id) for code, message in tools_check.layer_findings(layer))
        for rel in layer_links(layer):
            findings.append(_finding('symlink-in-layer', 'error', f'Layer {layer.id}: {rel} is a symlink/junction; '
                                     'links are not allowed in layers and are never read', layer.id))
        try:
            identity = layer.identity_file()
        except LayerError:
            identity = None  # already reported: `layer-yaml-invalid` or `symlink-in-layer`
        if identity is not None:
            try:
                data = load_yaml(identity.read_text(encoding='utf-8'))
                if isinstance(data, dict) and data.get('layer') != layer.id:
                    findings.append(_finding('identity-layer-mismatch', 'warning',
                                             f'{identity.name} of layer {layer.id} declares another layer', layer.id))
            except (OSError, UnicodeDecodeError, yaml.YAMLError):
                findings.append(_finding('identity-invalid', 'error', f'Identity file of layer {layer.id} is unreadable', layer.id))
    for cycle in _requires_cycles(layerset.layers):
        findings.append(_finding('requires-cycle', 'blocked', 'Cycle in requires: ' + ' -> '.join(cycle), cycle[0]))
    findings.extend(merge_findings(layerset))
    findings.extend(_finding('lessons-index-key', 'error', f"Layer {item['layer']}: {item['index']}: a lessons index lists its records "
                             'under `lessons:`, found `entries:`; records under `entries:` are not read, rename the key', item['layer'])
                    for item in lessons_index_key_problems(layerset))
    if trust:
        findings.extend(trust_findings(layerset))
    from . import translations   # the module imports this one at the top
    findings.extend(translations.conformance_findings(layerset))
    if orphans:
        root = Path(cache_dir) if cache_dir else composed_root()
        if root.is_dir():
            # `<skill>/<hash>.orphans` of the rule's set and `.en/<skill>/<hash>.orphans` of derived sets (C1)
            for directory in sorted([*root.glob('*/*.orphans'), *root.glob(f'{COMPOSED_DERIVED_DIR}/*/*.orphans')]):
                if directory.is_dir() and any(directory.iterdir()):
                    findings.append(_finding('orphans', 'warning', f'Unadopted files in {directory} (never removed '
                                             'automatically; move them to a layer or delete)'))
    return findings


def lessons_index_key_problems(layerset) -> list:
    """Layer lessons indexes (`workflow/lessons/index.yaml`, `index.d/*.yaml`) holding `entries:`, the list key of a domain index, with or
    without `lessons:`: `{'kind', 'layer', 'index', 'expected', 'found'}`. The merge reads only `lessons:`, so those records would be dropped without a word
    (CORE-LESSONKEY-LAYERS; the project indexes: `quality.knowledge_index_key_problems`)."""
    problems = []
    for layer, path in _aggregate_sources(layerset, 'lessons-index'):
        try:
            data = _load_mapping(path, layer.id)
        except LayerError:
            continue   # reported by `merge_findings`
        if 'entries' in data:
            problems.append({'kind': 'lesson', 'layer': layer.id, 'index': posix(path), 'expected': 'lessons', 'found': 'entries'})
    return problems


def findings_status(findings):
    """BLOCKED when any `blocked`, FAIL when any `error`, else PASS."""
    severities = {item['severity'] for item in findings}
    if 'blocked' in severities:
        return 'BLOCKED'
    if 'error' in severities:
        return 'FAIL'
    return 'PASS'


# --------------------------------------------------------------------------- leak guard inputs

def leakguard_inputs(config=None, *, path=None, target=None):
    """Inputs for `leakguard.prepare`/`leakcheck` from the machine config (N5-2).

    identity files: every configured layer present locally (`layer.yaml` `identity`, else
    `leakguard/identity.yaml`) plus `leakguard.identity_dir/**/*.y*ml`; targets: config
    `leakguard.targets` with `kind` from `layers`; target: given, else a unique
    `remote_match` hit of the scanned repo, else the layer whose checkout is the scanned
    repo. A missing config gives empty inputs.
    """
    from .security import leakguard
    config = config if config is not None else load_machine_config()
    identity_files = []
    for layer in config.ordered_layers():
        if layer.present:
            found = layer.identity_file()
            if found is not None and found not in identity_files:
                identity_files.append(found)
    if config.identity_dir is not None and config.identity_dir.is_dir():
        for item in sorted(config.identity_dir.rglob('*')):
            if item.is_file() and item.suffix in ('.yaml', '.yml') and '.git' not in item.parts:
                identity_files.append(item)
    targets = config.targets_with_kind() or None
    warnings = list(config.warnings)
    if target is None and path is not None and Path(path).expanduser().is_dir():
        checkouts = {layer.id: layer.path for layer in config.layers.values()}
        target, chosen = leakguard.select_target(Path(path).expanduser().resolve(), targets, checkouts)
        warnings.extend(chosen)
    if path is not None:
        # D73: scanning a layer whose tree contains links is BLOCKED (structural input error,
        # not a leak finding; FAIL stays reserved for leaks), fail-closed like a bad identity file.
        scanned = path_case_key(os.path.realpath(Path(path).expanduser()))
        for layer in config.layers.values():
            checkout = path_case_key(os.path.realpath(layer.path))
            if layer.path.is_dir() and (_key_within(scanned, checkout) or _key_within(checkout, scanned)):
                links = layer_links(layer)
                if links:
                    raise LayerError(f'Layer {layer.id} contains symlinks/junctions ({", ".join(links[:5])}'
                                     f'{", ..." if len(links) > 5 else ""}); links are not allowed in layers',
                                     'symlink-in-layer')
    return {'identity_files': [str(item) for item in identity_files], 'targets': targets,
            'trailer_allow': list(config.trailer_allow), 'target': target, 'warnings': warnings}


def target_patterns_file(config, target):
    """`.leakguard/patterns.yaml` in the git root of the checkout of layer `target`, if any."""
    from .security import leakguard
    layer = config.layers.get(target)
    if layer is None or not layer.path.is_dir():
        return None
    top = Path(leakguard.git_root(layer.path) or layer.path)
    candidate = top / leakguard.TARGET_PATTERNS_REL
    if (candidate.exists() or is_link(candidate)) and not _clean(candidate, top):
        raise LayerError(f'Layer {target}: {leakguard.TARGET_PATTERNS_REL} is (or lies under) a symlink/junction'
                         '; not read', 'symlink-in-layer')
    return candidate if candidate.is_file() else None


# --------------------------------------------------------------------------- config editing

def _yaml_scalar(value):
    text = yaml.safe_dump([value], default_flow_style=True, allow_unicode=True, width=10 ** 6).strip()
    return text[1:-1]


def _indent(text, prefix):
    return ''.join(prefix + line if line.strip() else line for line in text.splitlines(keepends=True))


_TOP = re.compile(r'^[^\s#-]')


def _top_block(lines, key):
    """(start, end, inline) of top-level `key:` block or None; inline = text after the colon."""
    pattern = re.compile(rf'^{re.escape(key)}:(.*)$')
    for index, line in enumerate(lines):
        match = pattern.match(line.rstrip('\n'))
        if match:
            end = index + 1
            while end < len(lines) and not _TOP.match(lines[end]):
                end += 1
            inline = match.group(1).split(' #')[0].strip()
            return index, end, inline
    return None


def _last_content(lines, start, end):
    last = start
    for index in range(start + 1, end):
        stripped = lines[index].strip()
        if stripped and not stripped.startswith('#'):
            last = index
    return last


def _ensure_newline(lines):
    if lines and not lines[-1].endswith('\n'):
        lines[-1] += '\n'


def _text_append_list(text, key, entry):
    """Append an item to the top-level list `key:`; None when the layout is uncertain."""
    lines = text.splitlines(keepends=True)
    _ensure_newline(lines)
    item = yaml.safe_dump([entry], sort_keys=False, default_flow_style=False, allow_unicode=True)
    block = _top_block(lines, key)
    if block is None:
        return ''.join(lines) + f'{key}:\n' + _indent(item, '  ')
    start, end, inline = block
    if inline:
        return None
    indent = '  '
    for index in range(start + 1, end):
        match = re.match(r'^(\s*)- ', lines[index])
        if match:
            indent = match.group(1)
            break
    position = _last_content(lines, start, end) + 1
    return ''.join(lines[:position]) + _indent(item, indent) + ''.join(lines[position:])


def text_append_layer(text, entry):
    """Append an item to the top-level `layers:` list; None when the layout is uncertain."""
    return _text_append_list(text, 'layers', entry)


def text_append_feedback_target(text, entry):
    """Append an item to the top-level `feedback_targets:` list; None when the layout is uncertain."""
    return _text_append_list(text, 'feedback_targets', entry)


def text_set_feedback_target(text, entry):
    """Add the `feedback_targets` entry of a layer by appending; None (a rewrite of the YAML, a backup is kept) when the layer already has one."""
    try:
        data = load_yaml(text) if text.strip() else {}
    except Exception:
        return None
    items = data.get('feedback_targets') if isinstance(data, dict) else None
    if isinstance(items, list) and any(isinstance(item, dict) and item.get('layer') == entry['layer'] for item in items):
        return None
    return text_append_feedback_target(text, entry)


def text_add_target(text, target_id, stub):
    """Add `leakguard.targets.<id>`; None when the layout is uncertain."""
    lines = text.splitlines(keepends=True)
    _ensure_newline(lines)
    entry = yaml.safe_dump({target_id: stub}, sort_keys=False, default_flow_style=None, allow_unicode=True)
    block = _top_block(lines, 'leakguard')
    if block is None:
        return ''.join(lines) + 'leakguard:\n  targets:\n' + _indent(entry, '    ')
    start, end, inline = block
    if inline:
        return None
    child = '  '
    for index in range(start + 1, end):
        stripped = lines[index].strip()
        if stripped and not stripped.startswith('#'):
            child = re.match(r'^(\s*)', lines[index]).group(1)
            break
    target_line = None
    for index in range(start + 1, end):
        match = re.match(rf'^{re.escape(child)}targets:(.*)$', lines[index].rstrip('\n'))
        if match:
            if match.group(1).split(' #')[0].strip():
                return None
            target_line = index
            break
    if target_line is None:
        return (''.join(lines[:start + 1]) + f'{child}targets:\n' + _indent(entry, child * 2)
                + ''.join(lines[start + 1:]))
    sub_end = target_line + 1
    while sub_end < end:
        stripped = lines[sub_end].strip()
        if stripped and not stripped.startswith('#') and len(lines[sub_end]) - len(lines[sub_end].lstrip()) <= len(child):
            break
        sub_end += 1
    grand = child * 2
    for index in range(target_line + 1, sub_end):
        stripped = lines[index].strip()
        if stripped and not stripped.startswith('#'):
            grand = re.match(r'^(\s*)', lines[index]).group(1)
            break
    position = _last_content(lines, target_line, sub_end) + 1
    return ''.join(lines[:position]) + _indent(entry, grand) + ''.join(lines[position:])


def text_set_layer_field(text, layer_id, key, value):
    """Set `key: value` in the `layers` item with `id: <layer_id>`; None when uncertain."""
    lines = text.splitlines(keepends=True)
    _ensure_newline(lines)
    block = _top_block(lines, 'layers')
    if block is None or block[2]:
        return None
    start, end, _ = block
    items = [index for index in range(start + 1, end) if re.match(r'^\s*-\s', lines[index])]
    id_pattern = re.compile(rf'^id:\s*(["\']?){re.escape(layer_id)}\1\s*(#.*)?$')
    for number, item_start in enumerate(items):
        item_end = items[number + 1] if number + 1 < len(items) else end
        dash = re.match(r'^\s*-\s+', lines[item_start].rstrip('\n'))
        if dash is None:
            return None  # `-` alone on its line: uncertain layout, caller rewrites
        dash = dash.group(0)
        column = ' ' * len(dash)

        def key_line(index):
            line = lines[index]
            if index == item_start:
                return dash, line[len(dash):]
            if line.startswith(column) and len(line) > len(column) and not line[len(column)].isspace():
                return column, line[len(column):]
            return None

        keyed = [(index, key_line(index)) for index in range(item_start, item_end)]
        keyed = [(index, item) for index, item in keyed if item is not None]
        id_line = next((index for index, (_, rest) in keyed if id_pattern.match(rest.rstrip('\n'))), None)
        if id_line is None:
            continue
        for index, (prefix, rest) in keyed:
            if re.match(rf'^{re.escape(key)}:', rest):
                lines[index] = f'{prefix}{key}: {_yaml_scalar(value)}\n'
                return ''.join(lines)
        lines.insert(id_line + 1, f'{column}{key}: {_yaml_scalar(value)}\n')
        return ''.join(lines)
    return None


def text_fill_remote_match(text, target_id, patterns):
    """Replace an empty `remote_match: []` of `leakguard.targets.<id>` (flow or block style);
    None when the layout is uncertain."""
    lines = text.splitlines(keepends=True)
    _ensure_newline(lines)
    block = _top_block(lines, 'leakguard')
    if block is None or block[2]:
        return None
    start, end, _ = block
    value = _yaml_scalar(list(patterns))
    key = re.escape(target_id)
    for index in range(start + 1, end):
        line = lines[index].rstrip('\n')
        flow = re.match(rf'^(\s+["\']?{key}["\']?:\s*\{{.*?)\bremote_match:\s*\[\s*\](.*\}}\s*(#.*)?)$', line)
        if flow:
            lines[index] = f'{flow.group(1)}remote_match: {value}{flow.group(2)}\n'
            return ''.join(lines)
        head = re.match(rf'^(\s+)["\']?{key}["\']?:\s*(#.*)?$', line)
        if head:
            indent = len(head.group(1))
            for inner in range(index + 1, end):
                stripped = lines[inner].strip()
                if not stripped or stripped.startswith('#'):
                    continue
                if len(lines[inner]) - len(lines[inner].lstrip()) <= indent:
                    break
                found = re.match(r'^(\s+)remote_match:\s*\[\s*\]\s*(#.*)?$', lines[inner].rstrip('\n'))
                if found:
                    lines[inner] = f'{found.group(1)}remote_match: {value}\n'
                    return ''.join(lines)
            return None
    return None


def text_insert_rule(text, rule, index):
    """Insert `rule` into the top-level `layer_rules:` list before item `index` (append when
    `index` = number of items); None when the layout is uncertain."""
    lines = text.splitlines(keepends=True)
    _ensure_newline(lines)
    item = yaml.safe_dump([rule], sort_keys=False, default_flow_style=None, allow_unicode=True, width=10 ** 6)
    block = _top_block(lines, 'layer_rules')
    if block is None:
        return ''.join(lines) + 'layer_rules:\n' + _indent(item, '  ') if index == 0 else None
    start, end, inline = block
    if inline:
        return None
    items = [number for number in range(start + 1, end) if re.match(r'^\s*-\s', lines[number])]
    if not items:
        return None
    indent = re.match(r'^(\s*)-', lines[items[0]]).group(1)
    items = [number for number in items if re.match(r'^(\s*)-', lines[number]).group(1) == indent]
    if index > len(items):
        return None
    position = items[index] if index < len(items) else _last_content(lines, start, end) + 1
    return ''.join(lines[:position]) + _indent(item, indent) + ''.join(lines[position:])


def text_append_top(text, key, value):
    """Append a new top-level `key:` (absent before); None when the key already exists."""
    lines = text.splitlines(keepends=True)
    _ensure_newline(lines)
    if _top_block(lines, key) is not None:
        return None
    if not isinstance(value, (dict, list)):
        return ''.join(lines) + f'{key}: {_yaml_scalar(value)}\n'
    dumped = yaml.safe_dump(value, sort_keys=False, default_flow_style=None, allow_unicode=True, width=10 ** 6)
    return ''.join(lines) + f'{key}:\n' + _indent(dumped, '  ')


def _inline_comment(rest):
    """The comment (with the blanks before it) that ends `rest`, the part of a line after `key:`; '' when there is none.
    A `#` inside a quoted value is not a comment: the part before the comment has to be valid YAML on its own."""
    for match in re.finditer(r'[ \t]+#', rest):
        try:
            load_yaml(rest[:match.start()])
        except Exception:
            continue
        return rest[match.start():]
    return ''


def text_set_top_key(text, key, value):
    """Set the top-level scalar `key: value`, present or not, keeping the comments: the comment of the key line stays, the
    whole old value (also a list or a block) is replaced. The same value gives `text` unchanged. None when the layout is
    uncertain (a BOM, a quoted key, `key :`, a flow document, a repeated key, a comment inside the old value that cannot
    be carried over: after an alias or on a later line of the value): the caller rewrites the file."""
    try:
        data = (load_yaml(text) if text.strip() else {}) or {}
    except Exception:
        return None
    if not isinstance(data, dict) or isinstance(value, (dict, list)):
        return None
    if key in data and type(data[key]) is type(value) and data[key] == value:
        return text
    if text.startswith('\ufeff'):
        return None
    lines = text.splitlines(keepends=True)
    _ensure_newline(lines)
    plain = [line for line in lines if re.match(rf'^{re.escape(key)}:(\s|$)', line)]
    if key not in data:
        return None if plain else text_append_top(text, key, value)
    if len(plain) != 1:
        return None
    start, end, _ = _top_block(lines, key)
    last = _last_content(lines, start, end)
    rest = lines[start].rstrip('\n')[len(key) + 1:]
    comment = _inline_comment(rest)
    if not comment and re.search(r'[ \t]#', rest):
        try:
            load_yaml(rest)        # valid alone: the `#` is a part of a quoted value
        except Exception:
            return None                 # e.g. `*alias # c`: a comment would be lost without a word
    value_start = rest[:len(rest) - len(comment)].strip()
    if value_start.startswith(('|', '>')):      # a block scalar: an indented line that starts with `#` is a part of the value
        last = max([i for i in range(start, end) if i == start or (lines[i][:1] in ' \t' and lines[i].strip())])
        kept = []
    else:
        kept = []
        for line in lines[start + 1:last + 1]:
            if line.lstrip().startswith('#'):
                kept.append(line)
            elif re.search(r'[ \t]#', line):      # a comment after a part of the old value
                return None
    return ''.join(lines[:start] + [f'{key}: {_yaml_scalar(value)}{comment}\n'] + kept + lines[last + 1:])


def text_rename_top_key(text, old, new):
    """Rename the top-level key `old:` to `new:` (value and comments kept); None when absent or
    when `new` already exists."""
    lines = text.splitlines(keepends=True)
    _ensure_newline(lines)
    block = _top_block(lines, old)
    if block is None or _top_block(lines, new) is not None:
        return None
    lines[block[0]] = new + lines[block[0]][len(old):]
    return ''.join(lines)


def text_remove_top_key(text, key):
    """Remove the top-level `key:` with its value (comments after its last value line stay);
    None when absent."""
    lines = text.splitlines(keepends=True)
    _ensure_newline(lines)
    block = _top_block(lines, key)
    if block is None:
        return None
    start, end, _ = block
    last = _last_content(lines, start, end)
    return ''.join(lines[:start] + lines[last + 1:])


def _backup_path(path):
    stamp = time.strftime('%Y%m%d-%H%M%S')
    candidate = path.with_name(f'{path.name}.bak-{stamp}')
    counter = 1
    while os.path.lexists(candidate):
        counter += 1
        candidate = path.with_name(f'{path.name}.bak-{stamp}-{counter}')
    return candidate


def _acl_refused(path):
    return LayerError(f'Cannot restrict access to the new files of the private machine config {path} (Windows ACL); '
                      'the config was not changed. Likely cause: the volume has no access control lists (FAT/exFAT, a '
                      'network share) or you may not change the permissions there. Move the config to a directory that '
                      'you own on an NTFS drive (set SKILLSYNC_CONFIG) or fix the permissions of its directory, then run '
                      'the command again.', 'config-acl')


def _restrict_new(created, config, private, warnings, keep=None, name=None):
    """Windows ACL of the new, still empty file `created` of the machine config, reported as `name` (the backup; default:
    `config`, which `created` replaces). A private (or unknown) config: the user, SYSTEM and the administrators; a failure
    refuses the write. A config that others can access: `keep` ({'source': the old config, 'kept': []}) hands its access
    list over and `name` is added to `kept`. When that fails this file is restricted instead; when that fails too, it stays
    with the permissions its directory gives (a warning only, the write goes on). The state is per file."""
    name = name or config
    if keep is not None and winacl.copy_dacl(keep['source'], created):
        keep['kept'].append(name)
        return
    restricted = winacl.restrict_to_owner(created, emit=False, label=config)
    if not restricted and private:
        raise _acl_refused(config)
    if restricted:
        if keep is not None:
            warnings.append(f'Cannot keep the old access list (Windows ACL) on {name}; this file is restricted to you, '
                            'SYSTEM and the administrators')
        return
    accounts = winacl.foreign_accounts(created)
    command = winacl.owner_only_command(name, [sid for sid, _name, _reads in accounts])
    failed = 'keep the old access list on, nor restrict access to,' if keep is not None else 'restrict access to'
    warnings.append(f'Cannot {failed} {name} (Windows ACL); the file has the permissions its directory gives, so other '
                    f'users of this computer may be able to read it{_account_list(accounts)}. To restrict it, run in '
                    f'PowerShell: {command}')


def _account_list(accounts):
    """`; ...` naming the `winacl.foreign_accounts` entries: those that can read, then those with other access only."""
    text = ''
    readers = ', '.join(name for _sid, name, reads in accounts if reads)
    if readers:
        text += f'; other accounts that can read it: {readers}'
    others = ', '.join(name for _sid, name, reads in accounts if not reads)
    if others:
        text += f'; other accounts with access but no read right (e.g. write or change of permissions): {others}'
    return text


def _discard(path):
    """Remove a temporary file or backup this module has just created; never raises. Windows refuses to delete a
    read-only file (the mode copied from a read-only config), so the write bit is set and the removal repeated."""
    try:
        os.unlink(path)
    except OSError:
        try:
            os.chmod(path, stat.S_IREAD | stat.S_IWRITE)
            os.unlink(path)
        except OSError:
            pass


def _write_atomic(path, text, *, private=False, acl=None, keep=None):
    """Atomic write (temporary file + `os.replace`); a symlinked file (e.g. dotfiles) is written at its target,
    so the link stays. The options are for the machine config (`edit_config`): with `acl` (a list of warnings) the
    temporary file gets its Windows ACL (`_restrict_new`, handed over by `os.replace`) before any data is written; a failure
    is a warning added to the list, or with `private` a refusal to replace."""
    from .locks import retry_transient      # Windows: a short retry while another process has the file open
    if os.path.islink(path):
        path = Path(os.path.realpath(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=str(path.parent), prefix='.' + path.name + '.')
    replaced = False
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as handle:
            if acl is not None:
                _restrict_new(temp, path, private, acl, keep)
            handle.write(text)
        if path.exists():
            shutil.copymode(path, temp)
        retry_transient(lambda: os.replace(temp, path))
        replaced = True
    finally:
        if not replaced:
            _discard(temp)


class _NotMapping(LayerError):
    """The edited file is valid YAML but not a mapping; the message quotes nothing from it."""


def _edit_text(original, operations, label):
    """(new text, expected data, rewritten) after `operations` [(text_function, args, mutate)].

    Each text function returns the new text or None (uncertain layout). The result is verified
    by parsing: when it differs from the expected data (or any step is uncertain), the whole
    YAML is rewritten with `yaml.safe_dump` (comments lost; the caller keeps a backup)."""
    text = original or ''
    try:
        data = load_yaml(text) if text.strip() else None
    except Exception as exc:
        raise LayerError(f'{label} is not valid YAML ({type(exc).__name__})') from None
    if data is None:
        data = {}
    if not isinstance(data, dict):      # also `[]`, `false` and `0`: never overwritten as if the file were empty
        raise _NotMapping(f'{label} must be a mapping (`key: value` lines); nothing was written. Fix the file by hand '
                          '(or empty it to start from an empty config) and run the command again')
    expected = copy.deepcopy(data)
    rewritten = False
    for function, args, mutate in operations:
        mutate(expected)
        if not rewritten:
            updated = function(text, *args)
            if updated is None:
                rewritten = True
            else:
                text = updated
    if not rewritten:
        try:
            rewritten = load_yaml(text) != expected
        except Exception:
            rewritten = True
    if rewritten:
        text = yaml.safe_dump(expected, sort_keys=False, allow_unicode=True, default_flow_style=False)
    return text, expected, rewritten


def _write_backup(backup, data, mode, private, config, warnings, keep=None):
    """A new file (`O_EXCL`, 0600; never through a link) with `data`, its ACL set before the data is written
    (`_restrict_new`). The mode of the original is set at the end."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0)
    fd = os.open(backup, flags, 0o600)
    complete = False
    try:
        with os.fdopen(fd, 'wb') as handle:
            _restrict_new(backup, config, private, warnings, keep, name=backup)
            handle.write(data)
        os.chmod(backup, mode)
        complete = True
    finally:
        if not complete:
            _discard(backup)


def _write_with_backup(path, target, text):
    """Backup of the existing file (`<name>.bak-<stamp>` next to `path`; for a symlink: the target's content next
    to the link) and an atomic write of `target` (the resolved `path`); returns `(backup path or None, acl warnings)`.

    On Windows the write keeps the access of the old config. A private one (anything but a clear "others can access it"):
    both new files are restricted to the owner, and a failure refuses the write. Otherwise each gets the access list of the
    old config (or, when that fails, what `_restrict_new` says), and a warning names the files that kept it, the other
    accounts and the commands that close the access. The new text has LF line ends; the backup keeps the bytes of the
    original."""
    warnings = []
    if not os.path.exists(target):
        _write_atomic(target, text, acl=warnings)
        return None, warnings
    data = target.read_bytes()
    mode = stat.S_IMODE(os.stat(target).st_mode)
    private = winacl.is_owner_only(target) is not False      # unknown counts as private
    keep = {'source': target, 'kept': []} if winacl.IS_WINDOWS and not private else None
    others = winacl.foreign_accounts(target) if keep else []
    backup = _backup_path(path)
    _write_backup(backup, data, mode, private, target, warnings, keep)
    written = False
    try:
        _write_atomic(target, text, private=private, acl=warnings, keep=keep)
        written = True
    finally:
        # The copy has no use when the config still has its old bytes (an interrupt right after `os.replace` keeps it).
        if not written and _has_bytes(target, data):
            _discard(backup)
    if keep and keep['kept']:
        warnings.append(_wide_config_warning(target, keep['kept'], others))
    return backup, warnings


def _wide_config_warning(config, kept, accounts):
    """The warning about the files in `kept` (the config, its backup, or both) that have the old, wider access list."""
    files = ' and '.join(f'the machine config {path}' if path == config else f'the backup {path} of the machine config'
                         for path in kept)
    named = _account_list(accounts) or '; it is not restricted to you (other accounts may have access)'
    sids = [sid for sid, _name, _reads in accounts]
    commands = '; '.join(winacl.owner_only_command(path, sids) for path in kept)
    return f'The write kept the old access list (Windows ACL) on {files}{named}. To restrict, run in PowerShell: {commands}'


def _has_bytes(path, data):
    try:
        return path.read_bytes() == data
    except OSError:
        return False


def edit_config(path, operations, *, apply=True, redact_errors=False):
    """Apply `operations` [(text_function, args, mutate)] to the config text, keeping comments
    (see `_edit_text`). Returns `{config, backup, rewritten, changed}` (and `acl_warnings` when the ACL of a written
    file could not be set, or others can access the config and the write kept that; a report takes the result through `edit_report`); written atomically after a backup copy. `apply=False` (dry-run) writes nothing and
    adds `preview` (the new text: the whole config, secrets included, never for a report). A result equal to the
    current text writes nothing (no backup either). A symlinked config is resolved once and written at its target.
    `redact_errors`: a rejected config is reported without the validator message, which can quote its values."""
    path = Path(path)
    target = Path(os.path.realpath(path))
    if os.path.lexists(target) and not os.path.isfile(target):
        raise LayerError(f'Machine config is not a regular file: {path}')
    original = read_config_text(target)
    try:
        text, expected, rewritten = _edit_text(original, operations, f'Machine config {path}')
        parse_machine_config(expected, path)
    except _NotMapping:
        raise
    except Exception:
        if not redact_errors:
            raise
        raise LayerError(f'Machine config is not valid: {path}') from None
    changed = text != (original or '')
    result = {'config': posix(path), 'backup': None, 'rewritten': rewritten, 'changed': changed}
    if not apply:
        result['preview'] = text
        return result
    if changed:
        backup, warnings = _write_with_backup(path, target, text)
        result['backup'] = posix(backup) if backup else None
        if warnings:
            result['acl_warnings'] = warnings
    return result


def _add_layer_op(entry):
    def mutate(data):
        layers = data.get('layers')
        if not isinstance(layers, list):
            layers = data['layers'] = []
        layers.append(copy.deepcopy(entry))
    return (text_append_layer, (entry,), mutate)


def _add_target_op(target_id, stub):
    def mutate(data):
        guard = data.get('leakguard')
        if not isinstance(guard, dict):
            guard = data['leakguard'] = {}
        targets = guard.get('targets')
        if not isinstance(targets, dict):
            targets = guard['targets'] = {}
        targets[target_id] = copy.deepcopy(stub)
    return (text_add_target, (target_id, stub), mutate)


def feedback_target_op(entry):
    """Operation for `edit_config`: set the `feedback_targets` entry of the layer (add, or replace the existing one for the same layer)."""
    def mutate(data):
        items = data.get('feedback_targets')
        if not isinstance(items, list):
            items = data['feedback_targets'] = []
        for index, item in enumerate(items):
            if isinstance(item, dict) and item.get('layer') == entry['layer']:
                items[index] = copy.deepcopy(entry)
                return
        items.append(copy.deepcopy(entry))
    return (text_set_feedback_target, (entry,), mutate)


def _set_layer_op(layer_id, key, value):
    def mutate(data):
        for entry in data.get('layers') or []:
            if isinstance(entry, dict) and entry.get('id') == layer_id:
                entry[key] = value
    return (text_set_layer_field, (layer_id, key, value), mutate)


def _fill_remote_match_op(target_id, patterns):
    def mutate(data):
        data['leakguard']['targets'][target_id]['remote_match'] = list(patterns)
    return (text_fill_remote_match, (target_id, list(patterns)), mutate)


def _insert_rule_op(rule, index):
    def mutate(data):
        rules = data.get('layer_rules')
        if not isinstance(rules, list):
            rules = data['layer_rules'] = []
        rules.insert(index, copy.deepcopy(rule))
    return (text_insert_rule, (rule, index), mutate)


def edit_report(edited, warnings=None):
    """The result of `edit_config` as keys of a command report: never `preview` (the whole config, secrets included),
    `acl_warnings` appended to `warnings` (the warnings of the command, when it has any)."""
    keys = {key: value for key, value in edited.items() if key not in ('preview', 'acl_warnings')}
    merged = list(warnings or []) + list(edited.get('acl_warnings', []))
    if warnings is not None or merged:
        keys['warnings'] = merged
    return keys


def set_top_op(key, value):
    """Operation for `edit_config`: set the top-level scalar `key` (added or replaced, comments kept)."""
    def mutate(data):
        data[key] = value
    return (text_set_top_key, (key, value), mutate)


def _append_top_op(key, value):
    def mutate(data):
        data[key] = copy.deepcopy(value)
    return (text_append_top, (key, value), mutate)


def _rename_top_op(old, new):
    def mutate(data):
        data[new] = data.pop(old)
    return (text_rename_top_key, (old, new), mutate)


def _remove_top_op(key):
    def mutate(data):
        data.pop(key, None)
    return (text_remove_top_key, (key,), mutate)


# --------------------------------------------------------------------------- git helpers

def _git(cwd, *args, timeout=300):
    process = _git_text(cwd, *args, timeout=timeout)
    if process is None:
        raise LayerError(f'git {" ".join(args[:2])} could not run in {cwd}', 'git-error')
    return process


_URL_QUERY_KEY = re.compile(r'[?&]([^=&?#\s\'"]+)=')
_URL_QUERY_VALUE = re.compile(r'[^&\s\'"]+')


def _mask_credentials(text):
    """Credentials in URLs (`scheme://user:secret@host`, `?token=...`) replaced by `***`."""
    text = mask_url_userinfo(text)
    pieces, done = [], 0
    for found in _URL_QUERY_KEY.finditer(text):   # every key, also one inside the value of another (`?next=/cb?token=x`)
        value = found.end() > done and secret_query_name(found.group(1)) and _URL_QUERY_VALUE.match(text, found.end())
        if value:
            pieces += [text[done:found.end()], '***']
            done = value.end()
    return ''.join(pieces) + text[done:]


def _git_tail(process):
    lines = [line for line in (process.stderr or process.stdout or '').splitlines() if line.strip()]
    return _mask_credentials(lines[-1].strip()) if lines else f'exit {process.returncode}'


def _git_message(process, max_lines=6, max_chars=600):
    """Whole short git message (non-empty stderr/stdout lines joined with ` | `), with credentials of
    URLs (`scheme://user:secret@host`) replaced by `***`; limited to `max_lines` lines and `max_chars`."""
    lines = [line.strip() for line in (process.stderr or process.stdout or '').splitlines() if line.strip()]
    if not lines:
        return f'exit {process.returncode}'
    text = ' | '.join(_mask_credentials(line) for line in lines[:max_lines])
    if len(lines) > max_lines:
        text += ' | …'
    return text if len(text) <= max_chars else text[:max_chars - 1] + '…'


def _git_email(path):
    process = _git_text(path, 'config', 'user.email')
    return process.stdout.strip() if process and not process.returncode and process.stdout.strip() else None


def remote_patterns(source):
    """Exact `remote_match` patterns for a layer source: `[<base>, <base>.git]` (URL without
    scheme/user and `.git`), or `[<absolute path>]` for a local source. No `*`, so a stub never
    matches other repositories sharing a name prefix."""
    from .security import leakguard
    if _looks_local(source):
        return [_glob_escape(Path(os.path.abspath(Path(source).expanduser())).as_posix())]
    stripped = leakguard._strip_remote(source).rstrip('/')
    if stripped.endswith('.git'):
        stripped = stripped[:-4]
    base = _glob_escape(stripped)
    return [base, base + '.git']


def _glob_escape(text):
    return re.sub(r'([*?\[])', r'[\1]', text)


def _looks_local(source):
    """True for a local path source (not `scheme://...` and not scp-like `[user@]host:path`)."""
    if re.match(r'^[a-z][a-z0-9+.-]*://', source, re.IGNORECASE):
        return False
    if re.match(r'^[A-Za-z]:[\\/]', source):
        return True
    if re.match(r'^[^/\\\s:]+:[^/\\]', source) or re.match(r'^[^/\\\s]+@[^/\\\s:]+:', source):
        return False
    return True


def target_stub(kind, checkout, source=None):
    """`leakguard.targets.<id>` stub for a new layer (K9)."""
    email = _git_email(checkout) if checkout and Path(checkout).is_dir() else None
    return {'scope': TARGET_SCOPE[kind], 'remote_match': remote_patterns(source) if source else [],
            'authors': [email] if email else []}


def ref_kind(path, ref):
    """`tag`, `branch`, `commit` or None for `ref` in the checkout `path`."""
    def exists(name):
        process = _git_text(path, 'show-ref', '--verify', '--quiet', name)
        return process is not None and process.returncode == 0
    if exists(f'refs/tags/{ref}'):
        return 'tag'
    if exists(f'refs/remotes/origin/{ref}') or exists(f'refs/heads/{ref}'):
        return 'branch'
    process = _git_text(path, 'rev-parse', '--verify', '--quiet', f'{ref}^{{commit}}')
    if process is not None and process.returncode == 0:
        return 'commit'
    return None


def _head(path):
    process = _git_text(path, 'rev-parse', 'HEAD')
    return process.stdout.strip() if process and not process.returncode else None


def apply_ref(path, ref, fetch=True):
    """Move checkout `path` to `ref` (tag: checkout; branch: ff-only; commit: detached;
    None: `pull --ff-only`). Returns `(status, action, reason)`."""
    status = _git(path, 'status', '--porcelain', '--untracked-files=no')
    if status.returncode:
        return 'BLOCKED', 'error', _git_tail(status)
    if status.stdout.strip():
        return 'BLOCKED', 'dirty', 'Working tree has uncommitted changes; commit or stash them first'
    if ref is None:
        if fetch:   # a remote that cannot be reached is `fetch-failed` (with git's reason), not a diverged history
            fetched = _git(path, 'fetch', '--quiet')
            if fetched.returncode:
                return 'BLOCKED', 'fetch-failed', _git_tail(fetched)
        pulled = _git(path, 'pull', '--ff-only', '--quiet')
        return ('PASS', 'pulled', None) if not pulled.returncode else ('BLOCKED', 'no-fast-forward', _git_tail(pulled))
    if fetch:
        fetched = _git(path, 'fetch', '--tags', '--quiet', 'origin')
        if fetched.returncode:
            return 'BLOCKED', 'fetch-failed', _git_tail(fetched)
    kind = ref_kind(path, ref)
    if kind is None:
        return 'BLOCKED', 'unknown-ref', f'Unknown ref {ref}'
    if kind in ('tag', 'commit'):
        target = f'refs/tags/{ref}^{{commit}}' if kind == 'tag' else f'{ref}^{{commit}}'
        moved = _git(path, '-c', 'advice.detachedHead=false', 'checkout', '--quiet', '--detach', target)
        return ('PASS', f'checkout-{kind}', None) if not moved.returncode else ('BLOCKED', 'checkout-failed', _git_tail(moved))
    current = _git_text(path, 'symbolic-ref', '--quiet', '--short', 'HEAD')
    if not current or current.returncode or current.stdout.strip() != ref:
        moved = _git(path, 'checkout', '--quiet', ref)
        if moved.returncode:
            return 'BLOCKED', 'checkout-failed', _git_tail(moved)
    if _git_text(path, 'show-ref', '--verify', '--quiet', f'refs/remotes/origin/{ref}').returncode == 0:
        merged = _git(path, 'merge', '--ff-only', '--quiet', f'origin/{ref}')
        if merged.returncode:
            return 'BLOCKED', 'no-fast-forward', _git_tail(merged)
    return 'PASS', 'fast-forward', None


def _untagged_release(layer):
    """Warning for a checkout on a tag when `layer.yaml` on the default branch of origin declares a version above the newest
    `v<X.Y.Z>` tag (a release merged without its tag: `layers update` stays on the old tag); None when it cannot be told
    (no `origin/HEAD`, no readable `layer.yaml` there, no version tag). Reads only refs already fetched."""
    head = _git_text(layer.path, 'symbolic-ref', '--quiet', '--short', 'refs/remotes/origin/HEAD')
    branch = head.stdout.strip() if head is not None and not head.returncode else ''
    tags = _git_text(layer.path, 'tag', '--list', 'v*')
    if not branch or tags is None or tags.returncode:
        return None
    versions = [name[1:] for name in tags.stdout.split() if _SEMVER.fullmatch(name[1:])]
    shown = _git_text(layer.path, 'show', f'{branch}:{layer.subdir + "/" if layer.subdir else ""}layer.yaml')
    if not versions or shown is None or shown.returncode:
        return None
    try:
        declared = yaml.safe_load(shown.stdout)
    except yaml.YAMLError:
        return None
    declared = declared.get('version') if isinstance(declared, dict) else None
    newest = max(versions, key=parse_semver)
    if not isinstance(declared, str) or not _SEMVER.fullmatch(declared) or compare_versions(declared, newest) <= 0:
        return None
    return (f'{branch} declares version {declared}, the newest tag is v{newest}: the release is not tagged; tag it in the layer '
            f'repository, then run `skillsync layers update {layer.id}`')


def _install_hooks(layer):
    from .security import leakguard
    return leakguard.install_hook(layer.path, target=layer.id)


# --------------------------------------------------------------------------- commands

def _report(status='PASS', **extra):
    return {'schema': SCHEMA, 'status': status, **extra}


def _blocked(exc, **extra):
    return _report('BLOCKED', reason=str(exc), code=getattr(exc, 'code', 'layer-error'), **extra)


def _skeleton(layer_id, kind):
    persona = ('<!-- Optional persona fragment of this layer. Text here is added to the base instructions\n'
               '     of every project using the layer. Leave it empty to keep neutral instructions. -->\n')
    return {
        LAYER_FILE: yaml.safe_dump({'schema': LAYER_SCHEMA, 'id': layer_id, 'kind': kind, 'version': '0.1.0',
                                    'core_min': generator_version(), 'requires': [], 'identity': DEFAULT_IDENTITY},
                                   sort_keys=False),
        'README.md': f'# {layer_id}\n\nskillsync layer (`kind: {kind}`). Layout: `skills/`, `instructions/`, '
                     '`agents/`, `workflow/`; metadata in `layer.yaml`.\n',
        'CHANGELOG.md': '# Changelog\n\n## [Unreleased]\n\n- Layer created with `skillsync layers init`.\n',
        f'{FRAGMENTS_DIR}/10-persona.md': persona,
        DEFAULT_IDENTITY: yaml.safe_dump({'schema': 1, 'layer': layer_id, 'terms': []}, sort_keys=False),
        '.gitignore': '__pycache__/\n*.pyc\n.DS_Store\n',
    }


def layers_init(directory, kind, layer_id=None, *, register_target=True):
    """`layers init <dir> --kind personal|org`: skeleton, `git init`, hooks, target stub."""
    directory = Path(directory).expanduser()
    directory = Path(os.path.abspath(directory))
    if kind not in ('personal', 'org'):
        return _blocked(LayerError('--kind must be personal or org', 'bad-argument'))
    layer_id = layer_id or re.sub(r'[^a-z0-9-]+', '-', directory.name.lower()).strip('-')
    if not _ID.fullmatch(layer_id or ''):
        return _blocked(LayerError(f'Invalid layer id {layer_id!r}; pass --id', 'bad-argument'))
    if (directory / LAYER_FILE).exists():
        return _blocked(LayerError(f'{directory} is already a layer', 'exists'))
    if directory.exists() and (not directory.is_dir() or any(directory.iterdir())):
        return _blocked(LayerError(f'{directory} exists and is not empty', 'exists'))
    existed = directory.exists()
    try:
        return _init_layer(directory, kind, layer_id, register_target)
    except BaseException as exc:
        # Clean up only what this command created: the directory itself, or its new content.
        if not existed:
            rmtree_force(directory, ignore_errors=True)
        elif directory.is_dir():
            for entry in directory.iterdir():
                rmtree_force(entry, ignore_errors=True) if entry.is_dir() and not entry.is_symlink() else entry.unlink()
        if isinstance(exc, (LayerError, OSError)):
            return _blocked(exc)
        raise


def _init_layer(directory, kind, layer_id, register_target):
    config = load_machine_config()
    created = []
    for rel, text in _skeleton(layer_id, kind).items():
        path = directory / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8', newline='\n')
        created.append(rel)
    initialized = _git(directory, 'init', '--quiet')
    if initialized.returncode:
        raise LayerError(f'git init failed: {_git_tail(initialized)}', 'git-error')
    from .security import leakguard
    hooks = leakguard.install_hook(directory, target=layer_id)
    report = _report('PASS', layer={'id': layer_id, 'kind': kind, 'path': posix(directory)}, created=created,
                     hooks=hooks.get('hooks', []), warnings=[])
    if hooks['status'] not in ('PASS',):
        report['warnings'].append(f'hooks: {hooks.get("reason") or hooks["status"]}')
    if register_target and layer_id not in config.targets:
        stub = target_stub(kind, directory)
        report.update(edit_report(edit_config(config.path, [_add_target_op(layer_id, stub)]), report['warnings']))
        report['target'] = stub
    elif layer_id in config.targets:
        report['warnings'].append(f'leakguard.targets.{layer_id} already exists; left unchanged')
    quoted = _quote_arg(str(directory))
    report['next'] = (f'git -C {quoted} add -A && git -C {quoted} commit -m "Layer skeleton" && '
                      f'skillsync layers add {layer_id} --kind {kind} --source {quoted}')
    return report


def _quote_arg(value):
    """One command-line argument for the `next` hint. POSIX: `shlex.quote`. Windows: the path with `/` in double quotes when it needs
    quoting: `git -C "C:/My Repos/x"` runs in cmd.exe, PowerShell and Git bash alike (apostrophes do not in cmd.exe)."""
    if os.name != 'nt':
        return shlex.quote(value)
    text = value.replace('\\', '/')
    return f'"{text}"' if re.search(r'[\s&|<>()^%!";,]', text) else text


def layers_add(layer_id, kind, source, *, subdir=None, ref=None, path=None, writable=None, translation=False, default_rule=True):
    """`layers add`: clone to the default path, config entry (textual edit + backup), target
    stub, hooks for writable layers. `default_rule=False`: a core layer on a config without rules adds no `**` rule
    (`setup` writes its rules in its own step)."""
    try:
        if not isinstance(layer_id, str) or not _ID.fullmatch(layer_id):
            raise LayerError(f'Invalid layer id {layer_id!r}', 'bad-argument')
        if kind not in LAYER_KINDS:
            raise LayerError(f'--kind must be one of: {", ".join(LAYER_KINDS)}', 'bad-argument')
        if not source:
            raise LayerError('--source is required', 'bad-argument')
        if ref is not None and (not isinstance(ref, str) or not ref.strip() or ref.startswith('-')):
            raise LayerError('--ref must be a tag, branch or commit', 'bad-argument')
        if translation and kind != 'org':
            raise LayerError('--translation is allowed only with --kind org', 'bad-argument')
        config = load_machine_config()
        if layer_id in config.layers:
            raise LayerError(f'Layer {layer_id} already exists in {config.path}', 'conflict')
        configured_core = next((layer for layer in config.layers.values() if layer.kind == 'core'), None)
        if kind == 'core' and configured_core is not None:
            if configured_core.synthetic:
                raise LayerError(f'The configured core layer {configured_core.id} is the 0.9.x legacy bridge; replace it '
                                 'with `skillsync layers migrate --layer-source core=PATH --apply`', 'conflict')
            raise LayerError('A core layer is already configured', 'conflict')
        subdir = _safe_rel(subdir, '--subdir') if subdir not in (None, '', '.') else ''
        if path:
            path = str(Path(os.path.abspath(Path(path).expanduser()))) if not path.startswith('~') else path
        checkout = _expand(path, '--path') if path else default_layer_path(layer_id)
        clone_source = source
        if _looks_local(source):
            clone_source = str(Path(os.path.abspath(Path(source).expanduser())))
            if not source.startswith('~') and not isabs(source):
                source = clone_source
        if checkout.exists() and (not checkout.is_dir() or any(checkout.iterdir())):
            raise LayerError(f'Checkout path {checkout} exists and is not empty', 'conflict')
        checkout.parent.mkdir(parents=True, exist_ok=True)
        cloned = _git(checkout.parent, 'clone', '--quiet', '--', clone_source, str(checkout), timeout=900)
        if cloned.returncode:
            rmtree_force(checkout, ignore_errors=True)
            raise LayerError(f'git clone failed: {_git_message(cloned)}', 'git-error')
        try:
            return _register_clone(config, layer_id, kind, source, subdir, ref, path, writable, checkout, translation, default_rule)
        except BaseException:
            rmtree_force(checkout, ignore_errors=True)  # any failure after `clone`: no checkout left behind
            raise
    except (LayerError, OSError) as exc:
        return _blocked(exc)


def _register_clone(config, layer_id, kind, source, subdir, ref, path, writable, checkout, translation=False, default_rule=True):
    warnings = []
    head = _git_text(checkout, 'rev-parse', '--verify', '-q', 'HEAD')
    if not ref and (head is None or head.returncode):
        warnings.append(f'Source {source} has no commits (an empty repository): the checkout is empty; '
                        'commit the layer in its source (for a new layer: `git add -A && git commit`)')
    if ref:
        status, action, reason = apply_ref(checkout, ref, fetch=False)
        if status != 'PASS':
            raise LayerError(f'Cannot check out {ref}: {reason}', action)
    layer = Layer(layer_id, kind, checkout, subdir, source, ref, writable)
    if not layer.root.is_dir():
        raise LayerError(f'subdir {subdir} does not exist in the checkout', 'bad-argument')
    if layer.meta_error:
        raise LayerError(layer.meta_error, 'layer-yaml-invalid')
    if layer.meta is None:
        warnings.append(f'{layer.root / LAYER_FILE} is missing; `layers check` reports BLOCKED until it exists')
    elif layer.meta['id'] != layer_id or layer.meta['kind'] != kind:
        raise LayerError(f'layer.yaml declares {layer.meta["id"]}/{layer.meta["kind"]}, expected '
                         f'{layer_id}/{kind}', 'layer-yaml-invalid')
    entry = {'id': layer_id, 'kind': kind, 'source': source}
    if subdir:
        entry['subdir'] = subdir
    if ref:
        entry['ref'] = ref
    if path:
        entry['path'] = path
    if writable is not None:
        entry['writable'] = writable
    if translation:
        entry['translation'] = True
        if layer.meta is not None and layer.meta.get('translation_of') != 'core':
            warnings.append('layer.yaml has no `translation_of: core`; `layers check` reports translation-not-declared until it has')
    operations = [_add_layer_op(entry)]
    stub = None
    existing = config.targets.get(layer_id)
    if layer_id not in config.targets:
        stub = target_stub(kind, checkout, source)
        operations.append(_add_target_op(layer_id, stub))
    elif isinstance(existing, dict) and existing.get('remote_match') == [] and source:
        # Stub written by `layers init` (empty `remote_match`): filled from the source (2.4).
        stub = dict(existing, remote_match=remote_patterns(source))
        operations.append(_fill_remote_match_op(layer_id, stub['remote_match']))
        warnings.append(f'leakguard.targets.{layer_id}: empty remote_match filled from the source')
    else:
        warnings.append(f'leakguard.targets.{layer_id} already exists; left unchanged')
    hooks = None
    if layer.writable:
        hooks = _install_hooks(layer)
        if hooks['status'] == 'BLOCKED':
            raise LayerError(f'hooks: {hooks.get("reason")}', 'hook-error')
        if hooks['status'] != 'PASS':
            warnings.append(f'hooks: {hooks.get("reason") or hooks["status"]}')
    rules_updated = []
    if kind == 'core' and not config.rules and default_rule:
        # a config without rules matches no project (`no-rule`), and `layers use` refuses the core layer: the default rule
        rule = {'match': ['**'], 'use': [layer_id]}
        operations.append(_insert_rule_op(rule, 0))
        rules_updated = [rule]
        warnings.append(f'Added the default layer_rules entry `**: [{layer_id}]` (the config had no rules; every project uses '
                        'the core layer)')
    elif kind == 'core':
        # The core layer is part of every rule: rules written before it was added get it as the first layer.
        updates = {rule['index']: [layer_id] + [item for item in rule['use'] if item != layer_id]
                   for rule in config.rules if layer_id not in rule['use']}
        if updates:
            operations.append(_set_rule_use_op(updates))
            rules_updated = [{'match': list(config.rules[index]['match']), 'use': use} for index, use in sorted(updates.items())]
            warnings.append(f'Core layer {layer_id} added to {len(updates)} existing layer_rules '
                            f'entr{"y" if len(updates) == 1 else "ies"} (the core layer is part of every rule); '
                            'the config is rewritten without its comments, the backup keeps the original')
    edited = edit_config(config.path, operations)  # last step: the config changes only on success
    if not any(rule for rule in config.rules if layer_id in rule['use']) and kind != 'core':
        warnings.append(f'No layer_rules entry uses {layer_id}; add one with `skillsync layers use {layer_id} --match <glob>`')
    return _report('PASS', layer=layer.as_json(), target=stub, hooks=(hooks or {}).get('hooks', []),
                   rules_updated=rules_updated, **edit_report(edited, warnings))


def _declared_supersedes(layer):
    """`(version, [supersedes entries])` of the layer.yaml of a checkout of the machine config; `(None, [])` when it cannot be read (a link, no file,
    a bad file): `update` must never fail because of an advisory field."""
    try:
        root = layer.path / layer.subdir if layer.subdir else layer.path
        if any(is_link(item) for item in [root, root / LAYER_FILE]) or not layer.path.is_dir():
            return None, []
        meta, _ = read_layer_yaml(root)
    except (OSError, LayerError):
        return None, []
    return (meta.get('version'), list(meta.get('supersedes') or [])) if meta else (None, [])


def newly_declared_supersedes(before, after):
    """How many entries of `after` have a `since` in (version before, version after]: declared by the update itself, not by an older version of the layer.
    Both are `_declared_supersedes` results; no version on either side counts nothing."""
    (old, _), (new, entries) = before, after
    if not old or not new or old == new:
        return 0
    count = 0
    for entry in entries:
        try:
            if compare_versions(entry['since'], old) > 0 and compare_versions(entry['since'], new) <= 0:
                count += 1
        except (LayerError, KeyError, TypeError):
            continue
    return count


SUPERSEDED_LINE = 'superseded tools: {count} newly declared by updated layers; run skillsync doctor in each project'


def superseded_summary(report):
    """The one line of `layers update` / `pull` about new `supersedes` entries (None when there are none): the count comes from versions read from
    layer.yaml before and after the update. Only a count, no text of a layer; nothing is run and no project is scanned."""
    counts = report.get('superseded') if isinstance(report, dict) else None
    total = sum(value for value in (counts or {}).values() if isinstance(value, int))
    return SUPERSEDED_LINE.format(count=total) if total else None


def layers_update(layer_id=None, *, ref=None):
    """`layers update [id] [--ref R]`: per layer tag/branch/commit/pull; dirty tree or no
    fast-forward = BLOCKED for that layer, the others continue. `--ref` updates the config."""
    try:
        config = load_machine_config()
        if ref is not None and layer_id is None:
            raise LayerError('--ref needs a layer id', 'bad-argument')
        if ref is not None and (not ref.strip() or ref.startswith('-')):
            raise LayerError('--ref must be a tag, branch or commit', 'bad-argument')
        if layer_id is not None and layer_id not in config.layers:
            raise LayerError(f'Unknown layer {layer_id}', 'bad-argument')
        selected = [config.layers[layer_id]] if layer_id else config.ordered_layers()
        for layer in selected:
            _check_bridge(layer)
        results, edited, superseded = [], None, {}
        for layer in selected:
            wanted = ref if ref is not None else layer.ref
            item = {'id': layer.id, 'ref': wanted, 'from': None, 'to': None}
            git_dir = _git_text(layer.path, 'rev-parse', '--git-dir') if layer.path.is_dir() else None
            if not layer.path.is_dir():
                item.update(status='BLOCKED', action='missing',
                            reason=f'Checkout {layer.path} does not exist; remove the entry and run `layers add`')
            elif git_dir is None or git_dir.returncode:
                item.update(status='NOT_RUN', action='not-git', reason='Not a git checkout')
            else:
                item['from'] = _head(layer.path)
                declared_before = _declared_supersedes(layer)   # the version BEFORE: the report has commits, the versions are read from layer.yaml
                status, action, reason = apply_ref(layer.path, wanted)
                item.update(status=status, action=action, to=_head(layer.path))
                if status == 'PASS' and action == 'checkout-tag':
                    untagged = _untagged_release(layer)
                    if untagged:
                        item['warning'] = untagged
                if status == 'PASS':
                    news = newly_declared_supersedes(declared_before, _declared_supersedes(layer))
                    if news:
                        item['superseded'] = superseded[layer.id] = news
                if reason:
                    item['reason'] = reason
                if status == 'PASS' and layer.writable:
                    item['hooks'] = _install_hooks(layer).get('hooks', [])
            results.append(item)
        if ref is not None and results and results[0]['status'] == 'PASS' and ref != config.layers[layer_id].ref:
            edited = edit_config(config.path, [_set_layer_op(layer_id, 'ref', ref)])
        statuses = {item['status'] for item in results}
        if 'BLOCKED' in statuses:
            status = 'BLOCKED'
        elif 'PASS' not in statuses and 'NOT_RUN' in statuses:
            status = 'NOT_RUN'  # nothing was updated (e.g. only non-git checkouts)
        else:
            status = 'PASS'
        return _report(status, layers=results, **({'superseded': superseded} if superseded else {}),
                       **edit_report(edited or {}))
    except (LayerError, OSError) as exc:
        return _blocked(exc)


def layers_list(project=None, *, layers=None, isolation=False):
    try:
        report = resolve_layers(project, layers=layers).to_list_json()
    except LayerError as exc:
        return _blocked(exc, generator_version=generator_version())
    if isolation:  # additive field; the status of `list` stays the resolution status
        checked = layers_check(isolation=True)
        report['isolation'] = {'status': checked['status'], 'findings': checked.get('findings', []),
                               **({'reason': checked['reason']} if checked.get('reason') else {})}
    return report


# --------------------------------------------------------------------------- isolation (K10)

LEGACY_LIBRARY_DIR = ('.local', 'copilot-library')   # known location of the old library clone
LEGACY_REPO_NAME = 'copilotskills'                   # old library repository name under `discover_paths`
_WALK_SKIP = {'.git', 'node_modules', '__pycache__', '.venv', 'venv'}
_LEGACY_SEARCH_DEPTH = 4


def _path_key(path):
    return path_case_key(os.path.realpath(os.path.expanduser(str(path))))


def _library_roots(path):
    """[(root, meta, error)] of `layer.yaml` at `path`, else one level below (a checkout with `subdir`)."""
    path = Path(path)
    candidates = [path]
    if not ((path / LAYER_FILE).exists() or is_link(path / LAYER_FILE)):
        try:
            candidates = sorted(child for child in path.iterdir()
                                if child.is_dir() and not is_link(child) and child.name not in _WALK_SKIP)
        except OSError:
            candidates = []
    found = []
    for candidate in candidates:
        if (candidate / LAYER_FILE).exists() or is_link(candidate / LAYER_FILE):
            meta, error = read_layer_yaml(candidate)
            found.append((candidate, meta, error or (None if meta else f'{candidate / LAYER_FILE} is unreadable')))
    return found


def _legacy_repo_dirs(discover_paths, depth=_LEGACY_SEARCH_DEPTH):
    """Directories named like the old library repository (`CopilotSkills`, any case) under `discover_paths`
    (at most `depth` levels deep; hidden directories, `.git` and `node_modules` skipped)."""
    found = []
    if isinstance(discover_paths, str):
        discover_paths = [discover_paths]
    for value in discover_paths if isinstance(discover_paths, list) else []:
        if not isinstance(value, str) or not value.strip():
            continue
        root = Path(value).expanduser()
        if not root.is_absolute() or not root.is_dir():
            continue
        base = len(root.parts)
        for current, dirs, _ in os.walk(root, followlinks=False):
            here = Path(current)
            dirs[:] = sorted(name for name in dirs if name not in _WALK_SKIP and not name.startswith('.'))
            hits = [name for name in dirs if name.lower() == LEGACY_REPO_NAME]
            found.extend(here / name for name in hits)
            if len(here.parts) - base + 1 >= depth:
                dirs[:] = []
            else:
                dirs[:] = [name for name in dirs if name not in hits]
    return found


def _identity_layer(path):
    """`layer` declared by an identity file (`{schema, layer, terms}` or `{schema, layer, empty}`), else None."""
    try:
        data = load_yaml(Path(path).read_text(encoding='utf-8'))
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return None
    if isinstance(data, dict) and ('terms' in data or 'empty' in data) and isinstance(data.get('layer'), str):
        return data['layer']
    return None


def _identity_files(tree, everywhere=False):
    """YAML files under `leakguard/` directories of `tree` (every YAML file when `everywhere`)."""
    found = []
    for current, dirs, files in os.walk(tree, followlinks=False):
        dirs[:] = sorted(name for name in dirs if name not in _WALK_SKIP)
        if not everywhere and Path(current).name != 'leakguard':
            continue
        for name in sorted(files):
            path = Path(current) / name
            if name.endswith(('.yaml', '.yml')) and not is_link(path):
                found.append(path)
    return found


def isolation_findings(config, system=None):
    """Findings of `layers check --isolation` (K10); every violation is `error` (FAIL).

    (1) each configured layer id is in `isolation.allowed_layers` and each present layer has a
    `layer.yaml` with an allowed id (the legacy bridge has none: FAIL on purpose, K15);
    (2) the layers directory of the system, `legacy_library`, the old `library:` path, the known
    location `~/.local/copilot-library` and `CopilotSkills` directories under `discover_paths`
    hold no library with an id outside the list and no library directory without `layer.yaml`;
    (3) no identity file (`leakguard/*.yaml` of these trees, `leakguard.identity_dir`) declares
    a layer outside the list; owners in `leakguard.identity_dir` that are configured `leakguard.targets`
    (targets that are no layer) are skipped there."""
    system = system or current_system()
    allowed = set(config.allowed_layers or [])
    findings, seen, trees = [], set(), []

    def error(code, message, layer=None):
        findings.append(_finding(code, 'error', message, layer))

    attached = attached_translation(config, config.layers)[0]   # only when it really is attached (language en, listed, valid)
    configured = list(config.ordered_layers())
    if attached is not None and not any(_path_key(item.root) == _path_key(attached.root) for item in configured):
        configured.append(attached)
    for layer in configured:
        if layer.id not in allowed:
            error('isolation-layer-not-allowed', f'Layer {layer.id} is configured but not in isolation.allowed_layers',
                  layer.id)
        if layer.synthetic:  # before the existence check: a bridge to a missing directory still fails (K15)
            error('isolation-legacy-bridge', f'Layer {layer.id} is the legacy bridge: an old library without '
                  'layer.yaml; isolation can pass only after the bridge is removed', layer.id)
        if not layer.path.exists():
            findings.append(_finding('isolation-layer-absent', 'info', f'Layer {layer.id} has no checkout at '
                                     f'{layer.path}', layer.id))
            continue
        seen.update({_path_key(layer.path), _path_key(layer.root)})
        trees.append(layer.root)  # the layer's library, not the whole clone (examples in `docs/` are no identity)
        if layer.synthetic:
            pass
        elif layer.meta_error:
            error('isolation-layer-yaml-invalid', layer.meta_error, layer.id)
        elif layer.meta is None:
            error('isolation-no-layer-yaml', f'Layer {layer.id}: {layer.root} has no layer.yaml', layer.id)
        elif layer.meta['id'] not in allowed:
            error('isolation-foreign-library', f'{layer.root}: layer.yaml declares {layer.meta["id"]}, which is not '
                  'in isolation.allowed_layers', layer.id)
    candidates = []
    layers_dir = default_layers_dir(system)
    if layers_dir.is_dir():
        try:
            candidates += [('checkout', child) for child in sorted(layers_dir.iterdir()) if child.is_dir()]
        except OSError:
            pass
    legacy = [config.legacy_library] if config.legacy_library else []
    old = legacy_library_key(config.raw)
    if old and Path(old).expanduser().is_absolute():
        legacy.append(Path(old).expanduser())
    legacy.append(Path.home().joinpath(*LEGACY_LIBRARY_DIR))
    legacy += _legacy_repo_dirs(config.raw.get('discover_paths'))
    candidates += [('legacy', path) for path in legacy]
    for origin, path in candidates:
        path = Path(path)
        if not path.is_dir() or _path_key(path) in seen:
            continue
        seen.add(_path_key(path))
        roots = _library_roots(path)
        # identity files are looked up in the library directory only; a tree without `layer.yaml` is scanned whole
        trees.extend([root for root, _meta, _problem in roots] or [path])
        if not roots:
            if origin == 'checkout':
                error('isolation-unknown-checkout', f'{path}: a checkout in the layers directory without layer.yaml')
            else:
                error('isolation-legacy-library', f'{path}: an old library clone (no layer.yaml); delete it after '
                      'moving any local changes')
            continue
        for root, meta, problem in roots:
            if problem:
                error('isolation-layer-yaml-invalid', problem)
            elif meta['id'] not in allowed:
                error('isolation-foreign-library', f'{root}: a library of layer {meta["id"]}, which is not in '
                      'isolation.allowed_layers', meta['id'])
    identity = [(tree, False) for tree in trees]
    if config.identity_dir is not None and config.identity_dir.is_dir():
        identity.append((config.identity_dir, True))
    reported = set()
    targets = set(config.targets or {})
    for tree, everywhere in identity:
        for path in _identity_files(tree, everywhere):
            owner = _identity_layer(path)
            # D13: `identity_dir` (everywhere=True) holds the identity of every target of the machine, also those that are
            # no layer; its owners that are configured `leakguard.targets` are not a foreign library
            if everywhere and owner in targets:
                continue
            if owner is not None and owner not in allowed and _path_key(path) not in reported:
                reported.add(_path_key(path))
                error('isolation-foreign-identity', f'{path}: identity file of layer {owner}, which is not in '
                      'isolation.allowed_layers', owner)
    return findings


# --------------------------------------------------------------------------- layers check / use

_SEVERITY_STATUS = {'blocked': 'BLOCKED', 'error': 'FAIL'}


def _public_finding(item):
    return {'code': item['code'], 'layer': item.get('layer'), 'message': item['message'],
            'severity': item.get('severity')}


def layers_check(project=None, *, layers=None, isolation=False, system=None):
    """`layers check` (K2, K4, K9, K12, K15): findings of `check_layers` for the effective layers
    (BLOCKED > FAIL > PASS); `--isolation` (K10): only the isolation findings (NOT_RUN without
    `isolation.allowed_layers`). Schema: `{schema, status, findings: [{code, layer, message}]}` plus
    additive `severity`, `layers` (per-layer status; absent layers NOT_RUN) and `project`."""
    try:
        if isolation:
            ignored = [flag for flag, value in (('--project', project), ('--layer', layers)) if value]
            warnings = ([f'{" and ".join(ignored)} ignored: --isolation checks the whole machine (machine config)']
                        if ignored else [])
            config = load_machine_config()
            if config.allowed_layers is None:
                return _report('NOT_RUN', isolation=True, findings=[], warnings=warnings,
                               reason='isolation.allowed_layers is not configured in the machine config')
            findings = isolation_findings(config, system)
            return _report(findings_status(findings), isolation=True, allowed_layers=list(config.allowed_layers),
                           findings=[_public_finding(item) for item in findings], warnings=warnings)
        layerset = resolve_layers(project, layers=layers, system=system)
        findings = check_layers(layerset, version=None)
        per_layer = []
        for layer in layerset.layers:
            severities = {item['severity'] for item in findings if item.get('layer') == layer.id}
            status = next((_SEVERITY_STATUS[key] for key in ('blocked', 'error') if key in severities), 'PASS')
            per_layer.append({**layer.as_json(), 'status': status})
        for note in layerset.notes:
            known = layerset.config.layers.get(note.get('layer') or '')
            if note['code'] == 'layer-absent' and known is not None:
                per_layer.append({**known.as_json(), 'status': 'NOT_RUN'})
        budgets = [{'layer': layer.id, **entry} for layer in layerset.layers if layer.meta is not None
                   for entry in layer_budget(layer)[0]]
        return _report(findings_status(findings), project=posix(layerset.project) if layerset.project else None,
                       rule=layerset.rule['index'] if layerset.rule else None, layers=per_layer,
                       findings=[_public_finding(item) for item in findings], budgets=budgets)
    except (LayerError, OSError) as exc:
        code = getattr(exc, 'code', 'layer-error')
        return _blocked(exc, findings=[{'code': code, 'layer': None, 'message': str(exc), 'severity': 'blocked'}])


def layers_translations(project=None, *, update=False, system=None):
    """`layers translations`: conformance of the translation layers with the core (`translations.conformance_findings`);
    `--update` first writes `translations.lock.yaml` of each writable translation layer from the current core files.
    Schema: `{schema, status, translations: [{layer, language, files, changed}], findings}`."""
    from . import translations
    try:
        layerset = resolve_layers(project, system=system)
        found = [layer for layer in layerset.layers if layer.is_translation]
        if not found:
            return _report('NOT_RUN', reason='no translation layer (layer.yaml `translation_of: core`) is active for this project',
                           translations=[], findings=[])
        if layerset.core is None:
            raise LayerError('No core layer is active', 'core-missing')
        if update:
            for layer in found:   # all or none: a read-only layer stops the command before any lock is written (the attached one is skipped)
                if not layer.writable and not layer.attached:
                    raise LayerError(f'Layer {layer.id} is read-only; its lock file cannot be updated', 'layer-readonly')
        rows = []
        for layer in found:
            row = {'layer': layer.id, 'language': layer.language,
                   'files': len(translations.translated_files(layer, layerset.core)), 'changed': []}
            if update and not layer.attached:
                row['changed'] = translations.update_lock(layer, layerset.core)[1]
            rows.append(row)
        findings = translations.conformance_findings(layerset)
        return _report(findings_status(findings), translations=rows, updated=bool(update),
                       findings=[_public_finding(item) for item in findings])
    except (LayerError, OSError) as exc:
        code = getattr(exc, 'code', 'layer-error')
        return _blocked(exc, findings=[{'code': code, 'layer': None, 'message': str(exc), 'severity': 'blocked'}])


def _default_rule(config):
    return next((rule for rule in config.rules if rule['match'] == ['**']), None)


def _rule_use(config, layer_id, base=None, warnings=None):
    """`use` of a new rule for `layer_id`: the default rule's `use`, with `layer_id` inserted before the
    personal layer (a personal `layer_id` replaces the personal layer). Without a default rule (`**`) the
    base is `[core]` plus the only configured personal layer, so the order of `layers use` commands never
    drops it; with several personal layers none is added and `warnings` gets the instruction. A default rule
    without a personal layer (`**: [core]` of `setup` or `layers add core`) gets the only one the same way."""
    if base is None:
        default = _default_rule(config)
        personal = [layer.id for layer in config.layers.values() if layer.kind == 'personal']
        if default:
            base = list(default['use'])
            if len(personal) == 1 and not any(item in config.layers and config.layers[item].kind == 'personal' for item in base):
                base.append(personal[0])
        else:
            core = next((layer.id for layer in config.layers.values() if layer.kind == 'core'), None)
            base = ([core] if core else []) + (personal if len(personal) == 1 else [])
            if len(personal) > 1 and warnings is not None and config.layers.get(layer_id) is not None \
                    and config.layers[layer_id].kind != 'personal':
                warnings.append(f'No default rule (`**`) and several personal layers ({", ".join(personal)}): the new '
                                'rule has no personal layer. Choose one with `skillsync layers use <personal> --match '
                                "'**'` and add it to this rule if needed")
    kinds = {item: (config.layers[item].kind if item in config.layers else None) for item in base}
    use = [item for item in base if item != layer_id]
    kind = config.layers[layer_id].kind if layer_id in config.layers else None
    if kind == 'personal':
        return [item for item in use if kinds.get(item) != 'personal'] + [layer_id]
    position = next((index for index, item in enumerate(use) if kinds.get(item) == 'personal'), len(use))
    return use[:position] + [layer_id] + use[position:]


def layers_use(layer_id, match, *, position=None):
    """`layers use <id> --match G [--position N]` (K9): a new `layer_rules` entry with the `use` of the
    default rule (`**`) and `<id>` before the personal layer, inserted before the default rule (or at
    index N, 0-based). When a rule with exactly the same `match` exists, the first of them (the one that wins)
    gets `<id>` in its own `use` instead (no duplicate, core, org, personal order; a personal id replaces the
    personal layer); `--position` is refused then. No change of `use` = PASS without a change."""
    try:
        config = load_machine_config()
        if not config.layers:
            raise _no_layers_error(config)
        if layer_id not in config.layers:
            raise LayerError(f'Unknown layer {layer_id}; add it first with `skillsync layers add`', 'bad-argument')
        if config.layers[layer_id].kind == 'core':
            raise LayerError('The core layer is part of every rule; `layers use` takes an org or personal layer',
                             'bad-argument')
        globs = _string_list(list(match or []), '--match')
        warnings = []
        same = next((item for item in config.rules if item['match'] == globs), None)
        if same is not None:   # the first matching rule wins, so a second one with this `match` would never take effect
            if position is not None:
                raise LayerError(f'--position applies to a new rule; layer_rules[{same["index"]}] already has this --match '
                                 f'and {layer_id} is added to its `use`', 'bad-argument')
            if layer_id in same['use']:   # already there, wherever it stands: the order decides which layer wins, so it is not touched
                return _report('PASS', changed=False, rule={'match': globs, 'use': list(same['use'])}, index=same['index'],
                               config=posix(config.path),
                               warnings=['The layer_rules entry with this match already uses the layer; nothing changed'])
            use = _rule_use(config, layer_id, base=list(same['use']))
            rule = {'match': globs, 'use': use}
            edited = edit_config(config.path, [_extend_rule_use_op(same['index'], use)])
            note = f'Added to the existing layer_rules entry {same["index"]} with this match (no second rule)'
            return _report('PASS', rule=rule, index=same['index'], extended=True, **edit_report(edited, [note]))
        rule = {'match': globs, 'use': _rule_use(config, layer_id, warnings=warnings)}
        default = _default_rule(config)
        if position is None:
            index = default['index'] if default else len(config.rules)
        elif isinstance(position, bool) or not isinstance(position, int) or not 0 <= position <= len(config.rules):
            raise LayerError(f'--position must be 0..{len(config.rules)} (0-based index in layer_rules)', 'bad-argument')
        else:
            index = position
        if default is not None and index > default['index']:
            warnings.append('The rule is placed after the default rule (`**`), so it never matches')
        edited = edit_config(config.path, [_insert_rule_op(rule, index)])
        return _report('PASS', rule=rule, index=index, **edit_report(edited, warnings))
    except (LayerError, OSError) as exc:
        return _blocked(exc)


def layers_ensure_core_rule():
    """`skillsync setup`: a machine with only the core layer has no `layer_rules` entry, and `link` needs one
    (`no-rule`). With no rules at all this inserts the default rule `**: [core]`; existing rules are never touched."""
    try:
        config = load_machine_config()
        core = next((layer for layer in config.layers.values() if layer.kind == 'core'), None)
        if core is None:
            raise LayerError('No core layer is configured; add one with `skillsync layers add core --kind core ...`',
                             'bad-argument')
        if config.rules:
            return _report('PASS', changed=False, rules=len(config.rules), config=posix(config.path))
        rule = {'match': ['**'], 'use': [core.id]}
        edited = edit_config(config.path, [_insert_rule_op(rule, 0)])
        return _report('PASS', rule=rule, **edit_report(edited))   # `edited` carries `changed`
    except (LayerError, OSError) as exc:
        return _blocked(exc)


# --------------------------------------------------------------------------- layers migrate (K11, K15)

def _pairs(values, label):
    """`ID=VALUE` values of a repeatable flag -> {id: [values]} (LayerError `bad-argument` otherwise)."""
    result = {}
    for value in values or []:
        key, sep, rest = str(value).partition('=')
        if not sep or not _ID.fullmatch(key) or not rest.strip():
            raise LayerError(f'{label} expects ID=VALUE, got {value!r}', 'bad-argument')
        result.setdefault(key, []).append(rest.strip())
    return result


def _single(pairs, label):
    for key, values in pairs.items():
        if len(values) > 1:
            raise LayerError(f'{label} {key}= given twice', 'bad-argument')
    return {key: values[0] for key, values in pairs.items()}


def _stored_path(value):
    """Path as written in the config: `~` and absolute paths kept, relative paths made absolute."""
    if value.startswith('~') or isabs(value):
        return value
    return str(Path(os.path.abspath(value)))


def _origin_url(path):
    process = _git_text(path, 'remote', 'get-url', 'origin')
    url = process.stdout.strip() if process is not None and not process.returncode else ''
    return url or None


def migrate_layer_entry(layer_id, kind, stored):
    """Config entry of a local layer used in place (`path` = the directory, `source` = its git origin)."""
    checkout = _expand(stored, f'layers.{layer_id}.path')
    return {'id': layer_id, 'kind': kind, 'source': _origin_url(checkout) or stored, 'path': stored}


def _replace_bridge_op(bridge_id, entry):
    """Replace the bridge entry with a real core layer (rewrite with backup: no textual edit)."""
    def mutate(data):
        data['layers'] = [copy.deepcopy(entry) if isinstance(item, dict) and item.get('id') == bridge_id else item
                          for item in data.get('layers') or []]
        if entry['id'] != bridge_id:
            for rule in data.get('layer_rules') or []:
                if isinstance(rule, dict) and isinstance(rule.get('use'), list):
                    rule['use'] = [entry['id'] if item == bridge_id else item for item in rule['use']]
            isolation = data.get('isolation')
            if isinstance(isolation, dict) and isinstance(isolation.get('allowed_layers'), list):
                isolation['allowed_layers'] = [entry['id'] if item == bridge_id else item
                                               for item in isolation['allowed_layers']]
    return (lambda text: None, (), mutate)


def text_set_rule_use(text, index, use):
    """Replace the flow list `use: [a, b]` of `layer_rules[index]` in place (the rest of the text, comments outside the list included, is
    kept byte for byte; comments inside a multi-line list are lost); None when the layout is uncertain (a block list, an anchor or a tag,
    a missing key or an unexpected structure): the caller then rewrites the file."""
    try:
        root = yaml.compose(text)
    except Exception:
        return None
    if not isinstance(root, yaml.MappingNode):
        return None
    rules = next((value for key, value in root.value if getattr(key, 'value', None) == 'layer_rules'), None)
    if not isinstance(rules, yaml.SequenceNode) or not 0 <= index < len(rules.value) or not isinstance(rules.value[index], yaml.MappingNode):
        return None
    target = next((value for key, value in rules.value[index].value if getattr(key, 'value', None) == 'use'), None)
    if not isinstance(target, yaml.SequenceNode) or not target.flow_style or text[target.start_mark.index:target.start_mark.index + 1] != '[':
        return None   # a block list, or a flow list with an anchor or a tag in front of it (they would be dropped): rewrite instead
    flow = yaml.safe_dump(list(use), default_flow_style=True, allow_unicode=True, width=10 ** 6).strip()
    return text[:target.start_mark.index] + flow + text[target.end_mark.index:]


def _extend_rule_use_op(index, use):
    """`use` of ONE existing rule replaced in the text (comments kept when it is a flow list); else a rewrite with backup."""
    def mutate(data):
        rules = data.get('layer_rules') or []
        if 0 <= index < len(rules) and isinstance(rules[index], dict):
            rules[index]['use'] = list(use)
    return (text_set_rule_use, (index, use), mutate)


def _set_rule_use_op(updates):
    """Rewrite `use` of existing `layer_rules` entries ({index: use}); a rewrite with backup (no textual edit)."""
    def mutate(data):
        rules = data.get('layer_rules') or []
        for index, use in updates.items():
            if 0 <= index < len(rules) and isinstance(rules[index], dict):
                rules[index]['use'] = list(use)
    return (lambda text: None, (), mutate)


def _extend_allowed_layers_op(layer_ids):
    """Append layer ids to `isolation.allowed_layers` (those missing); a rewrite with backup."""
    def mutate(data):
        isolation = data.get('isolation')
        if isinstance(isolation, dict) and isinstance(isolation.get('allowed_layers'), list):
            for layer_id in layer_ids:
                if layer_id not in isolation['allowed_layers']:
                    isolation['allowed_layers'].append(layer_id)
    return (lambda text: None, (), mutate)


def migrate_config(*, sources=(), kinds=(), matches=(), apply=False):
    """`layers migrate` (K11, D41): the machine config with the old single-library key -> `layers` +
    `layer_rules` (+ `isolation`, `leakguard.targets` stubs); the old key becomes `legacy_library`; every
    other key is kept. Dry-run unless `apply`; a backup before writing; idempotent (an already migrated
    config gives PASS without a change).

    Core layer: `--layer-source core=PATH`, else the old library when it has `layer.yaml`. A config with the
    0.9.x legacy bridge (a `synthetic` core entry) gets the bridge replaced by that core layer (D162). `--layer-source ID=PATH`
    registers local layers in place (`--kind ID=KIND` when the directory has no `layer.yaml`);
    `--match ID=GLOB` gives an org layer its own rule. Remote sources are added later with `layers add`.

    A config with the legacy bridge (synthetic core) behaves like the old `library:` key for the layers added in
    the same call (D166): a personal layer joins the default rule `**` (rewritten, not duplicated) and every org rule, and
    every added layer joins `isolation.allowed_layers` (the config is rewritten, comments are lost, a backup is
    kept). A config already on layers keeps its rules and `allowed_layers` (decision 2.4); the warnings say what to
    add with `layers use`."""
    path = config_path()
    text = read_config_text(path)
    source_map = _single(_pairs(sources, '--layer-source'), '--layer-source')
    kind_map = _single(_pairs(kinds, '--kind'), '--kind')
    match_map = _pairs(matches, '--match')
    if text is None and not source_map:
        raise LayerError(f'Missing machine config: {path}; nothing to migrate (pass --layer-source core=PATH to '
                         'create one)', 'missing-config')
    try:
        raw = (load_yaml(text) if text and text.strip() else {}) or {}
    except Exception as exc:
        raise LayerError(f'Machine config is not valid YAML: {path} ({type(exc).__name__})') from None
    if not isinstance(raw, dict):
        raise LayerError(f'Machine config must be a mapping: {path}')
    config = parse_machine_config(raw, path, exists=text is not None)
    old = legacy_library_key(raw)
    for layer_id, kind in kind_map.items():
        if layer_id not in source_map:
            raise LayerError(f'--kind {layer_id}= needs --layer-source {layer_id}=PATH', 'bad-argument')
        if kind not in LAYER_KINDS:
            raise LayerError(f'--kind {layer_id}= must be one of: {", ".join(LAYER_KINDS)}', 'bad-argument')
    changes, warnings, operations, new_entries = [], [], [], []
    core = next((layer for layer in config.layers.values() if layer.kind == 'core'), None)
    replace_bridge = None

    for layer_id, value in source_map.items():
        kind = kind_map.get(layer_id)
        if not _looks_local(value):
            raise LayerError(f'--layer-source {layer_id}: a remote source is cloned with `skillsync layers add '
                             f'{layer_id} --kind <kind> --source {value}` (after the migration)', 'bad-argument')
        stored = _stored_path(value)
        checkout = _expand(stored, f'--layer-source {layer_id}')
        if not checkout.is_dir():
            raise LayerError(f'--layer-source {layer_id}: directory not found: {checkout}', 'bad-argument')
        meta, problem = read_layer_yaml(checkout)
        if problem:
            raise LayerError(problem, 'layer-yaml-invalid')
        if meta is not None:
            if meta['id'] != layer_id:
                raise LayerError(f'{checkout / LAYER_FILE} declares id {meta["id"]}, expected {layer_id}', 'layer-yaml-invalid')
            if kind is not None and kind != meta['kind']:
                raise LayerError(f'{checkout / LAYER_FILE} declares kind {meta["kind"]}, not {kind}', 'layer-yaml-invalid')
            kind = meta['kind']
        elif kind is None:
            raise LayerError(f'--layer-source {layer_id}: {checkout} has no layer.yaml; pass --kind '
                             f'{layer_id}=core|org|personal', 'bad-argument')
        else:
            warnings.append(f'{checkout} has no layer.yaml; `layers check` reports BLOCKED until it exists')
        existing = config.layers.get(layer_id)
        if existing is not None and not (existing.synthetic and kind == 'core'):
            if existing.kind == kind and _path_key(existing.path) == _path_key(checkout):
                continue
            raise LayerError(f'Layer {layer_id} is already configured differently ({existing.kind} at {existing.path})',
                             'conflict')
        entry = migrate_layer_entry(layer_id, kind, stored)
        if kind == 'core' and core is not None:
            if not core.synthetic:
                if _path_key(core.path) == _path_key(checkout) and core.id == layer_id:
                    continue
                raise LayerError(f'A core layer is already configured ({core.id} at {core.path})', 'conflict')
            if replace_bridge is not None:
                raise LayerError(f'Two core layers replace the legacy bridge {core.id}: {replace_bridge[1]["id"]} and '
                                 f'{layer_id}; pass one --layer-source of kind core', 'conflict')
            replace_bridge = (core.id, entry)
            continue
        new_entries.append(entry)

    if core is not None and core.synthetic and replace_bridge is None:
        raise LayerError(f'The machine config has the 0.9.x legacy bridge (core layer {core.id} is `synthetic`), which '
                         'this generator no longer supports; pass --layer-source core=PATH with a real core layer to '
                         'replace it', 'no-core')
    new_ids = [entry['id'] for entry in new_entries]
    if len(set(new_ids)) != len(new_ids) or any(item in config.layers for item in new_ids):
        raise LayerError('A layer id is defined twice', 'conflict')
    if core is None and not any(entry['kind'] == 'core' for entry in new_entries):
        if old:
            library = _expand(_stored_path(old), 'library')
            meta, problem = read_layer_yaml(library) if library.is_dir() else (None, None)
            if problem:
                raise LayerError(problem, 'layer-yaml-invalid')
            if meta is None or meta['kind'] != 'core':
                raise LayerError(f'The old library {library} has no core layer.yaml. Pass --layer-source core=PATH '
                                 'with a real core layer', 'no-core')
            new_entries.insert(0, migrate_layer_entry(meta['id'], 'core', _stored_path(old)))
        else:
            raise LayerError('No core layer: pass --layer-source core=PATH', 'no-core')

    all_kinds = {layer.id: layer.kind for layer in config.layers.values()}
    all_kinds.update({entry['id']: entry['kind'] for entry in new_entries})
    if replace_bridge is not None:
        all_kinds.pop(replace_bridge[0], None)
        all_kinds[replace_bridge[1]['id']] = 'core'
    personal = [item for item, kind in all_kinds.items() if kind == 'personal']
    if len(personal) > 1:
        raise LayerError(f'More than one personal layer: {", ".join(personal)}', 'conflict')
    for layer_id in match_map:
        if all_kinds.get(layer_id) != 'org':
            raise LayerError(f'--match {layer_id}= applies to org layers only', 'bad-argument')
    core_id = next(item for item, kind in all_kinds.items() if kind == 'core')
    personal_id = personal[0] if personal else None

    if old:
        if config.legacy_library is not None:
            if _path_key(config.legacy_library) != _path_key(_expand(_stored_path(old), 'library')):
                raise LayerError(f'legacy_library ({config.legacy_library}) differs from the old library key ({old})',
                                 'conflict')
            operations.append(_remove_top_op('library'))
        else:
            operations.append(_rename_top_op('library', 'legacy_library'))
        changes.append(f'library: {old} -> legacy_library (only to recognise old managed symlinks)')

    if replace_bridge is not None:
        operations.append(_replace_bridge_op(*replace_bridge))
        changes.append(f'layers: the bridge {replace_bridge[0]} replaced by the core layer {replace_bridge[1]["id"]} '
                       f'({replace_bridge[1]["path"]})')
    for entry in new_entries:
        operations.append(_add_layer_op(entry))
        changes.append(f'layers: + {entry["id"]} ({entry["kind"]}) at {entry["path"]}')

    bridge_config = bool(core is not None and core.synthetic)  # the legacy bridge is the core layer
    bridge_id = replace_bridge[0] if replace_bridge is not None else None

    def use_for(org=None):
        return [core_id] + ([org] if org else []) + ([personal_id] if personal_id else [])

    rule_updates = {}
    if not config.rules:
        rules = [{'match': list(globs), 'use': use_for(org)} for org, globs in match_map.items()]
        rules.append({'match': ['**'], 'use': use_for()})
        if 'layer_rules' in raw:
            operations.append(_remove_top_op('layer_rules'))
        operations.append(_append_top_op('layer_rules', rules))
        changes.extend(f'layer_rules: + {rule["match"]} -> {rule["use"]}' for rule in rules)
    else:
        default = _default_rule(config)
        index = default['index'] if default else len(config.rules)
        # A config with the legacy bridge (synthetic core) and a personal layer added in this call behaves like
        # the old `library:` key: the personal layer joins the default rule and the org rules (the default
        # rule is rewritten, not duplicated). A config already on layers is not touched (decision 2.4).
        joins_personal = bool(bridge_config and personal_id
                              and any(entry['kind'] == 'personal' for entry in new_entries))
        if joins_personal:
            for existing in config.rules:
                use = [core_id if item == bridge_id else item for item in existing['use']]
                if personal_id not in use:
                    use.append(personal_id)
                if use != list(existing['use']):
                    rule_updates[existing['index']] = use
        if rule_updates:
            operations.append(_set_rule_use_op(rule_updates))
            for rule_index, use in rule_updates.items():
                changes.append(f'layer_rules: {config.rules[rule_index]["match"]} -> {use} (personal layer added)')
        for org, globs in match_map.items():
            use = use_for(org) if joins_personal else _rule_use(config, org, warnings=warnings)
            rule = {'match': list(globs), 'use': use}
            if any(existing['match'] == rule['match']
                   and rule_updates.get(existing['index'], [core_id if item == bridge_id else item
                                                            for item in existing['use']]) == rule['use']
                   for existing in config.rules):
                continue  # the rule exists already (as rewritten by this call)
            operations.append(_insert_rule_op(rule, index))
            changes.append(f'layer_rules: + {rule["match"]} -> {rule["use"]} (at {index})')
            index += 1
    used = {item for rule in config.rules for item in rule['use']} if config.rules else set(use_for())
    used |= {item for use in rule_updates.values() for item in use}
    used |= set(match_map)
    for entry in new_entries:
        if entry['id'] not in used:
            warnings.append(f'No layer_rules entry uses {entry["id"]}; add one with `skillsync layers use '
                            f'{entry["id"]} --match <glob>`')

    if 'isolation' not in raw:
        ordered = [item for kind in LAYER_KINDS for item, value in all_kinds.items() if value == kind]
        operations.append(_append_top_op('isolation', {'allowed_layers': ordered}))
        changes.append(f'isolation.allowed_layers: {ordered}')
    elif config.allowed_layers is None:
        warnings.append('`isolation:` has no `allowed_layers`; left unchanged. Add `allowed_layers: [<layer ids>]` '
                        'under `isolation:` (needed by `layers check --isolation` and `layers migrate --finish`)')
    else:
        allowed = list(config.allowed_layers or [])
        if bridge_id is not None:
            allowed = [core_id if item == bridge_id else item for item in allowed]
        if bridge_config:
            extend = [entry['id'] for entry in sorted(new_entries, key=lambda item: LAYER_KINDS.index(item['kind']))
                      if entry['id'] not in allowed]
            if extend:  # the legacy bridge config: layers added in this call join the isolation list
                operations.append(_extend_allowed_layers_op(extend))
                changes.append(f'isolation.allowed_layers: + {", ".join(extend)}')
                allowed += extend
        missing = [item for item in all_kinds if item not in allowed]
        if missing:
            warnings.append(f'isolation.allowed_layers lacks {", ".join(missing)}; left unchanged')

    targets = dict(config.targets)
    for entry in new_entries + ([replace_bridge[1]] if replace_bridge else []):
        if entry['id'] in targets:
            continue
        stub = target_stub(entry['kind'], _expand(entry['path'], 'path'), entry.get('source'))
        targets[entry['id']] = stub
        operations.append(_add_target_op(entry['id'], stub))
        changes.append(f'leakguard.targets: + {entry["id"]} (stub, scope {stub["scope"]})')

    if not operations:
        return _report('PASS', dry_run=not apply, changed=False, changes=[], warnings=warnings, config=posix(path),
                       message='The machine config is already migrated; nothing to do')
    edited = edit_config(path, operations, apply=apply)
    if apply:
        hint = ('Check with `skillsync layers check` and `skillsync link --dry-run`; then `skillsync layers migrate '
                '--manifests` for project manifests')
    else:
        hint = 'Dry-run: nothing written. Rerun with --apply to write (a backup copy is kept)'
    return _report('PASS', dry_run=not apply, changes=changes, next=hint, **edit_report(edited, warnings))


def migrate_manifest_text(text):
    """Remove `library:` from the top-level `sync:` block of a manifest (the block too when it becomes
    empty); None when the layout is uncertain (inline mapping, multi-line value)."""
    lines = text.splitlines(keepends=True)
    _ensure_newline(lines)
    block = _top_block(lines, 'sync')
    if block is None or block[2]:
        return None
    start, end, _ = block
    content = [index for index in range(start + 1, end)
               if lines[index].strip() and not lines[index].lstrip().startswith('#')]
    if not content:
        return None
    child = len(lines[content[0]]) - len(lines[content[0]].lstrip())
    keyed = [index for index in content if len(lines[index]) - len(lines[index].lstrip()) == child]
    target = next((index for index in keyed if re.match(r'^\s*library:\s*\S', lines[index])), None)
    if target is None:
        return None
    following = [index for index in content if index > target]
    if following and len(lines[following[0]]) - len(lines[following[0]].lstrip()) > child:
        return None  # multi-line value
    del lines[target]
    if len(keyed) == 1:  # `library` was the only key: drop the whole block
        last = _last_content(lines, start, end - 1)
        del lines[start:last + 1]
    return ''.join(lines)


def migrate_discover_manifests(raw, projects=()):
    """Manifests for `--manifests`: the given projects, else every `.github/.skillsync.yaml` under
    `discover_paths` (as `skillsync link` without a path)."""
    found, warnings = [], []
    if projects:
        for value in projects:
            path = Path(value).expanduser()
            manifest = path if path.is_file() else path / '.github' / '.skillsync.yaml'
            if manifest.is_file():
                found.append(manifest)
            else:
                warnings.append(f'No manifest at {manifest}')
    else:
        roots = raw.get('discover_paths') or []
        for root in [roots] if isinstance(roots, str) else roots:
            root_path = Path(str(root)).expanduser()
            if root_path.is_dir():
                found.extend(root_path.rglob('.github/.skillsync.yaml'))
    unique = []
    for manifest in found:
        if manifest.resolve() not in [item.resolve() for item in unique]:
            unique.append(manifest)
    return sorted(unique), warnings


def migrate_encode_path(path):
    """One safe directory name for a project path: readable characters kept, the rest `_`, plus a short hash
    of the resolved path (distinct projects never share a backup directory)."""
    resolved = os.path.realpath(os.path.expanduser(str(path)))
    readable = re.sub(r'[^A-Za-z0-9._-]+', '_', resolved).strip('_.')[-80:] or 'project'
    digest = hashlib.sha256(resolved.encode('utf-8', 'surrogateescape')).hexdigest()[:10]
    return f'{readable}-{digest}'


def migrate_backup_dir(system=None):
    """New `<data dir>/backups/manifests/<stamp>` for the manifest backups of one `migrate --manifests --apply`."""
    base = data_home(system) / 'backups' / 'manifests'
    stamp = time.strftime('%Y%m%d-%H%M%S')
    candidate, counter = base / stamp, 1
    while candidate.exists():
        counter += 1
        candidate = base / f'{stamp}-{counter}'
    candidate.mkdir(parents=True)
    return candidate


def migrate_manifests(projects=(), *, apply=False):
    """`layers migrate --manifests` (K11): remove the ignored library setting (`sync: {library}`) from the
    project manifests. Backups never land in the project repositories (an untracked `.bak` could be committed and
    would be scanned by the leak guard): `<data dir>/backups/manifests/<stamp>/<encoded project path>/.skillsync.yaml`
    (`migrate_backup_dir`); the report gives each backup path."""
    raw = {}
    text = read_config_text()
    if text and text.strip():
        try:
            raw = load_yaml(text) or {}
        except Exception as exc:
            raise LayerError(f'Machine config is not valid YAML ({type(exc).__name__})') from None
    if not isinstance(raw, dict):
        raise LayerError('Machine config must be a mapping')
    manifests, warnings = migrate_discover_manifests(raw, projects)
    results, changes = [], []
    backup_root = None  # created only when a manifest is written

    def drop(data):
        data['sync'].pop('library', None)
        if not data['sync']:
            data.pop('sync')

    for manifest in manifests:
        try:
            original = manifest.read_text(encoding='utf-8')
            data = load_yaml(original)
        except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
            warnings.append(f'{manifest}: unreadable ({type(exc).__name__}); skipped')
            continue
        sync = data.get('sync') if isinstance(data, dict) else None
        if not isinstance(sync, dict) or 'library' not in sync:
            continue
        new_text, _, rewritten = _edit_text(original, [(migrate_manifest_text, (), drop)], str(manifest))
        item = {'manifest': posix(manifest), 'rewritten': rewritten, 'backup': None}
        if apply:
            try:
                backup_root = backup_root or migrate_backup_dir()
                project = manifest.parent.parent if manifest.parent.name == '.github' else manifest.parent
                backup = backup_root / migrate_encode_path(project) / manifest.name
                backup.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(manifest, backup)  # a symlinked manifest: the target's content
                item['backup'] = posix(backup)
                _write_atomic(manifest, new_text)  # a symlinked manifest is written at its target
            except OSError as exc:
                # Stop at the first IO error; the report keeps every backup written so far (and this one, if any).
                item['error'] = f'{type(exc).__name__}: {exc}'
                results.append(item)
                return _report('BLOCKED', code='io-error', dry_run=False, changed=any('error' not in x for x in results),
                               reason=f'Writing {manifest} failed ({type(exc).__name__}); earlier manifests were '
                                      'written, their backups are listed', manifests=results, changes=changes,
                               warnings=warnings)
        results.append(item)
        changes.append(f'{manifest}: remove the ignored library setting from `sync`'
                       + (' (whole file rewritten, comments only in the backup)' if rewritten else ''))
    hint = None if apply or not results else 'Dry-run: nothing written. Rerun with --apply to write (with backups)'
    report = _report('PASS', dry_run=not apply, changed=bool(results), manifests=results, changes=changes,
                     warnings=warnings)
    if hint:
        report['next'] = hint
    return report


def migrate_finish(*, apply=False, system=None):
    """`layers migrate --finish` (K11): remove `legacy_library` once the old clone is deleted and
    `layers check --isolation` gives PASS; BLOCKED with the reasons otherwise."""
    config = load_machine_config()
    if not config.layers:
        raise _no_layers_error(config)
    if config.legacy_library_key:
        raise LayerError('The old `library:` key is still in the machine config; run `skillsync layers migrate` first',
                         'legacy-config')
    if config.legacy_library is None:
        return _report('PASS', dry_run=not apply, changed=False, changes=[], config=posix(config.path),
                       message='No legacy_library in the machine config; nothing to do')
    reasons, findings = [], []
    in_use = {_path_key(path) for layer in config.layers.values() for path in (layer.path, layer.root)}
    if _path_key(config.legacy_library) in in_use:
        pass  # the old library became a configured layer: not an old clone to delete
    elif config.legacy_library.exists() or is_link(config.legacy_library):
        reasons.append(f'the old library clone still exists at {config.legacy_library}; move any local changes and '
                       'delete it first')
    if config.allowed_layers is None:
        reasons.append('isolation.allowed_layers is not configured, so `layers check --isolation` cannot PASS')
    else:
        findings = [_public_finding(item) for item in isolation_findings(config, system)]
        if findings_status(findings) != 'PASS':
            reasons.append('`skillsync layers check --isolation` does not PASS')
    if reasons:
        return _report('BLOCKED', code='finish-blocked', reason='Cannot finish the migration: ' + '; '.join(reasons),
                       findings=findings)
    edited = edit_config(config.path, [_remove_top_op('legacy_library')], apply=apply)
    report = _report('PASS', dry_run=not apply, changes=[f'legacy_library: {config.legacy_library} removed'],
                     **edit_report(edited))
    if not apply:
        report['next'] = 'Dry-run: nothing written. Rerun with --apply to write (a backup copy is kept)'
    return report


def layers_migrate(*, adopt_legacy=None, sources=(), kinds=(), matches=(), manifests=False, finish=False,
                   projects=(), apply=False):
    """Entry of `layers migrate`: config (default), `--manifests` or `--finish`; dry-run unless `apply`."""
    try:
        if adopt_legacy is not None:
            raise LayerError('--adopt-legacy (the 0.9.x legacy bridge) was removed in 1.0; pass '
                             '--layer-source core=PATH with a real core layer', 'bad-argument')
        if manifests or finish:
            extra = [name for name, value in (('--layer-source', sources), ('--kind', kinds), ('--match', matches)) if value]
            if extra or (manifests and finish):
                raise LayerError(f'--manifests and --finish are separate steps (not with {", ".join(extra) or "each other"})',
                                 'bad-argument')
            if finish:
                if projects:
                    raise LayerError('--project applies to --manifests only', 'bad-argument')
                return migrate_finish(apply=apply)
            return migrate_manifests(projects, apply=apply)
        if projects:
            raise LayerError('--project applies to --manifests only', 'bad-argument')
        return migrate_config(sources=sources, kinds=kinds, matches=matches, apply=apply)
    except (LayerError, OSError) as exc:
        return _blocked(exc)


# --------------------------------------------------------------------------- CLI

def _print(report, json_output, title):
    from .common import exit_code, redact
    if json_output:
        print(json.dumps(redact(report), ensure_ascii=False, indent=2, default=str))
        return exit_code(report)
    stream = sys.stdout if report['status'] in ('PASS', 'NOT_RUN') else sys.stderr
    suffix = ' (dry-run)' if report.get('dry_run') else ''
    print(f'{title}: {report["status"]}{suffix}', file=stream)
    for key in ('reason', 'message'):
        if report.get(key):
            print(f'  {report[key]}', file=stream)
    for layer in report.get('layers', []):
        if 'kind' in layer:
            flags = 'rw' if layer.get('writable') else 'ro'
            status = f'{layer["status"]:<8} ' if layer.get('status') else ''
            print(f'  {status}{layer["id"]:<16} {layer["kind"]:<9} {layer.get("version") or "-":<9} {flags:<14} '
                  f'{layer["root"]}', file=stream)
        else:
            line = f'  {layer["id"]}: {layer["status"]} ({layer.get("action")})'
            if layer.get('reason'):
                line += f' {layer["reason"]}'
            print(line, file=stream)
            if layer.get('warning'):
                print(f'    [warn] {layer["warning"]}', file=stream)
    for note in report.get('notes', []):
        print(f'  [{note["severity"]}] {note["message"]}', file=stream)
    for finding in report.get('findings', []):
        if finding.get('code') == report.get('code') and finding.get('message') == report.get('reason'):
            continue
        where = f' ({finding["layer"]})' if finding.get('layer') else ''
        print(f'  [{finding.get("severity") or "info"}] {finding["code"]}{where}: {finding["message"]}', file=stream)
    isolation = report.get('isolation')
    if isinstance(isolation, dict):
        print(f'  isolation: {isolation["status"]}', file=stream)
        for finding in isolation.get('findings', []):
            print(f'    [{finding.get("severity") or "info"}] {finding["code"]}: {finding["message"]}', file=stream)
    for change in report.get('changes', []):
        print(f'  {"would change" if report.get("dry_run") else "changed"}: {change}', file=stream)
    for key in ('config', 'backup', 'next'):
        if report.get(key):
            print(f'  {key}: {report[key]}', file=stream)
    for item in report.get('manifests', []):
        if item.get('backup'):
            print(f'  backup: {item["backup"]}', file=stream)
    for hook in report.get('hooks', []):
        print(f'  hook {hook["name"]}: {hook["action"]}', file=stream)
    for warning in report.get('warnings', []):
        print(f'  [warn] {warning}', file=stream)
    return exit_code(report)


def _cmd_init(args):
    return _print(layers_init(args.directory, args.kind, args.id), args.json, 'layers init')


def _cmd_add(args):
    writable = None if args.writable is None else args.writable
    report = layers_add(args.id, args.kind, args.source, subdir=args.subdir, ref=args.ref, path=args.path,
                        writable=writable, translation=args.translation)
    return _print(report, args.json, 'layers add')


def _cmd_update(args):
    report = layers_update(args.id, ref=args.ref)
    code = _print(report, args.json, 'layers update')
    line = None if args.json else superseded_summary(report)
    if line:
        print(f'  {line}')
    return code


def _cmd_list(args):
    return _print(layers_list(args.project, layers=args.layers, isolation=args.isolation), args.json, 'layers list')


def _cmd_check(args):
    return _print(layers_check(args.project, layers=args.layers, isolation=args.isolation), args.json, 'layers check')


def _cmd_translations(args):
    return _print(layers_translations(args.project, update=args.update), args.json, 'layers translations')


def _cmd_use(args):
    return _print(layers_use(args.id, args.match, position=args.position), args.json, 'layers use')


def _cmd_migrate(args):
    report = layers_migrate(adopt_legacy=args.adopt_legacy, sources=args.layer_sources, kinds=args.kinds,
                            matches=args.matches, manifests=args.manifests, finish=args.finish, projects=args.projects,
                            apply=args.apply)
    return _print(report, args.json, 'layers migrate')


def register(subparsers):
    parser = subparsers.add_parser('layers', help='Layers of the library (machine config)',
                                   description='Manage the layers of the library (core, organisation, personal): create, register, rule, update, '
                                               'list and check them. The layer list lives in the machine config.')
    actions = parser.add_subparsers(dest='layers_command', required=True)
    init = actions.add_parser('init', help='Create a new layer skeleton (git repo with leakguard hooks)',
                              description='Create a new layer skeleton in a directory (a git repository with leakguard hooks) and register it in the machine config.')
    init.add_argument('directory', help='Directory of the new layer (created when missing)')
    init.add_argument('--kind', required=True, choices=['personal', 'org'], help='Kind of the new layer: personal or org')
    init.add_argument('--id', help='Layer id (default: directory name)')
    init.add_argument('--json', action='store_true', help='Print the report as JSON instead of text')
    init.set_defaults(func=_cmd_init)
    add = actions.add_parser('add', help='Clone a layer and register it in the machine config',
                             description='Clone a layer from a repository (or register a local path) and write it to the machine config.')
    add.add_argument('id', help='Id of the layer to register')
    add.add_argument('--kind', required=True, choices=list(LAYER_KINDS), help='Kind of the layer')
    add.add_argument('--source', required=True, help='Repository URL or local path')
    add.add_argument('--subdir', help='Directory with the library layout inside the repository')
    add.add_argument('--ref', help='Tag, branch or commit')
    add.add_argument('--path', help='Checkout path (default: per-user data dir)')
    add.add_argument('--translation', action='store_true',
                     help='Consent: this org layer is a translation of the core (layer.yaml translation_of: core); it may then replace '
                          'the texts of skills and roles and instructions/_base.md without allow_override')
    access = add.add_mutually_exclusive_group()
    access.add_argument('--writable', dest='writable', action='store_const', const=True, default=None,
                        help='Mark the layer as writable (default: decided by the layer kind)')
    access.add_argument('--read-only', dest='writable', action='store_const', const=False,
                        help='Mark the layer as read-only (default: decided by the layer kind)')
    add.add_argument('--json', action='store_true', help='Print the report as JSON instead of text')
    add.set_defaults(func=_cmd_add)
    use = actions.add_parser('use', help='Add a layer_rules entry: use a layer for projects matching a glob',
                             description='Add a layer_rules entry to the machine config so the layer applies to projects whose path matches a glob.')
    use.add_argument('id', help='Id of a registered layer')
    use.add_argument('--match', action='append', required=True, metavar='GLOB',
                     help='Project path glob (repeatable; `~` expanded, `*` in a segment, `**` any segments)')
    use.add_argument('--position', type=int, metavar='N',
                     help='0-based index in layer_rules (default: before the default rule `**`)')
    use.add_argument('--json', action='store_true', help='Print the report as JSON instead of text')
    use.set_defaults(func=_cmd_use)
    update = actions.add_parser('update', help='Update layer checkouts (tag, branch ff-only, commit, pull)',
                                   description='Update the checkouts of the layers: move to the tag or commit, fast-forward the branch, or pull. Writes the checkouts.')
    update.add_argument('id', nargs='?', help='Id of one layer (default: all layers of the machine config)')
    update.add_argument('--ref', help='New ref for the layer (also stored in the config)')
    update.add_argument('--json', action='store_true', help='Print the report as JSON instead of text')
    update.set_defaults(func=_cmd_update)
    listing = actions.add_parser('list', help='Effective layers (for a project or the current directory)',
                                 description='List the effective layers for a project (read-only).')
    listing.add_argument('--project', help='Project path')
    listing.add_argument('--isolation', action='store_true', help='Add the isolation check to the report')
    add_layer_argument(listing)
    listing.add_argument('--json', action='store_true', help='Print the report as JSON instead of text')
    listing.set_defaults(func=_cmd_list)
    check = actions.add_parser('check', help='Check the effective layers (versions, requires, hooks, collisions, '
                                             'orphans) or, with --isolation, the machine isolation',
                               description='Check the effective layers: versions, requires, hooks, collisions and orphans, or with --isolation the machine isolation (read-only).')
    check.add_argument('--project', help='Project path')
    check.add_argument('--isolation', action='store_true',
                       help='Only the isolation check: no checkouts, ids or old library clones outside '
                            'isolation.allowed_layers')
    add_layer_argument(check)
    check.add_argument('--json', action='store_true', help='Print the report as JSON instead of text')
    check.set_defaults(func=_cmd_check)
    translations = actions.add_parser('translations', help='Check the translation layers against the core (files, headings, lock) '
                                                           'or, with --update, rewrite their translations.lock.yaml',
                                      description='Check the translation layers against the core (files, headings, lock). With --update it rewrites translations.lock.yaml; without it the command is read-only.')
    translations.add_argument('--project', help='Project path')
    translations.add_argument('--update', action='store_true',
                              help='Write translations.lock.yaml from the current core files (after the translations were reviewed)')
    translations.add_argument('--json', action='store_true', help='Print the report as JSON instead of text')
    translations.set_defaults(func=_cmd_translations)
    migrate = actions.add_parser('migrate', help='Convert the machine config to layers (dry-run unless --apply)',
                                 description='Convert the machine config to layers. It only shows the planned changes unless --apply is given (a backup copy is kept).')
    mode = migrate.add_mutually_exclusive_group()
    mode.add_argument('--apply', action='store_true', help='Write the changes (a backup copy is kept)')
    mode.add_argument('--dry-run', action='store_true', help='Only show the planned changes (default)')
    # Removed in 1.0 (the 0.9.x bridge): kept hidden only to answer with the migration instruction (BLOCKED).
    migrate.add_argument('--adopt-legacy', nargs='?', const=True, default=None, help=argparse.SUPPRESS)
    migrate.add_argument('--layer-source', dest='layer_sources', action='append', default=[], metavar='ID=PATH',
                         help='Register a local layer directory in place (repeatable)')
    migrate.add_argument('--kind', dest='kinds', action='append', default=[], metavar='ID=KIND',
                         help='Kind of a --layer-source without layer.yaml (core, org, personal)')
    migrate.add_argument('--match', dest='matches', action='append', default=[], metavar='ID=GLOB',
                         help='Project path glob for an org layer (repeatable)')
    migrate.add_argument('--manifests', action='store_true',
                         help='Remove the ignored library setting from project manifests (with backups)')
    migrate.add_argument('--project', dest='projects', action='append', default=[], metavar='PATH',
                         help='With --manifests: only these projects (default: discover_paths)')
    migrate.add_argument('--finish', action='store_true',
                         help='Remove legacy_library after the old clone is deleted and isolation passes')
    migrate.add_argument('--json', action='store_true', help='Print the report as JSON instead of text')
    migrate.set_defaults(func=_cmd_migrate)
    return parser
