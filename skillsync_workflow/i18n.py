"""Interface-text catalog (`data/i18n/<lang>.json`) and the manifest key `language`.

The catalog is flat (`srv.wait.generic`), values are either a string or an object of plural forms
(`one`/`few`/`many`/`other`) and parameters are written `{name}`. Keys `srv.*` are translated on the server (the sentences of the
status JSON are ready); keys `ui.*` go to the renderer (`catalog_for_client`) in the status JSON field `texts` together with `lang`;
a renderer without `texts` falls back to its built-in Polish.
`resolve_language` is the only source of truth for the manifest key `language` (default `pl`; unknown value = warning and `pl`).
`effective_language` is the one place that settles the language of the texts a human sees: flag > machine config key `language` >
manifest key `language` > default (`pl` in a project, `en` outside any project); it returns the language, its source and the warnings.
"""
from __future__ import annotations

import json
import os
import re
from functools import lru_cache
from pathlib import Path

DEFAULT_LANGUAGE = 'pl'
SUPPORTED_LANGUAGES = ('pl', 'en')
CATALOG_DIR = Path(__file__).resolve().parent / 'data' / 'i18n'
_PLURAL_FORMS = ('one', 'few', 'many', 'other')
_PARAM = re.compile(r'\{(\w+)\}')
NO_PROJECT_LANGUAGE = 'en'   # the language of the commands that run outside any project, when neither a flag nor the machine key sets one (Q14)
# Closed list of the commands that run without a project (spec "Zakres"); a test compares it with the registered subcommands.
COMMANDS_WITHOUT_PROJECT = ('setup', 'completion', 'servers', 'layers list', 'resources', 'language')


def _safe(value, limit=40):
    """A short single-line rendering of an untrusted value for a warning (no control characters, bounded)."""
    text = value if isinstance(value, str) else type(value).__name__
    text = ''.join(ch if ch.isprintable() and ch not in '\r\n' else '?' for ch in text)
    return text[:limit] + ('…' if len(text) > limit else '')


def resolve_language(manifest):
    """`(language, warning)` for a project manifest (a mapping, or `None`). Missing key = `pl` without a warning;
    anything that is not exactly a supported language code = `pl` plus a warning (never an error: a manifest may be written
    before the catalog of its language exists)."""
    value = manifest.get('language') if isinstance(manifest, dict) else None
    if value is None:
        return DEFAULT_LANGUAGE, None
    if isinstance(value, str) and value in SUPPORTED_LANGUAGES:
        return value, None
    return DEFAULT_LANGUAGE, (f"manifest key 'language' must be one of {', '.join(SUPPORTED_LANGUAGES)} "
                              f"(got {_safe(value)!r}); using '{DEFAULT_LANGUAGE}'")


def plural_category(lang, n):
    """CLDR-like plural category of the integer `n` for `lang`; non-integers (also booleans, strings, negatives) are `other`."""
    if isinstance(n, bool) or not isinstance(n, int) or n < 0:
        return 'other'
    if lang == 'pl':
        if n == 1:
            return 'one'
        if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
            return 'few'
        return 'many'
    return 'one' if n == 1 else 'other'


def pick_plural(lang, forms, n):
    """The text for `n` from an object of plural forms: its own category, then `other`, then `many`."""
    for key in (plural_category(lang, n), 'other', 'many'):
        if key in forms:
            return forms[key]
    return next(iter(forms.values()), '')


def fmt(template, **params):
    """Substitutes `{name}` once from `params`; unknown placeholders stay, and substituted values are never re-read."""
    return _PARAM.sub(lambda m: str(params[m.group(1)]) if m.group(1) in params else m.group(0), template)


def _read(path):
    return json.loads(path.read_text(encoding='utf-8'))


@lru_cache(maxsize=None)
def _load(lang):
    """`<lang>.json` plus every fragment `<lang>.<namespace>.json` (e.g. `pl.proto.json`) merged into one flat catalog. A fragment may
    hold only keys of its own namespace (`<namespace>.…`), so independent packages add keys without touching the main file;
    a key present twice is an error."""
    merged = dict(_read(CATALOG_DIR / f'{lang}.json'))
    for path in sorted(CATALOG_DIR.glob(f'{lang}.*.json')):
        namespace = path.name[len(lang) + 1:-len('.json')]
        for key, value in _read(path).items():
            if not key.startswith(namespace + '.'):
                raise ValueError(f'{path.name}: key {key!r} is outside the namespace {namespace!r}')
            if key in merged:
                raise ValueError(f'{path.name}: duplicate key {key!r}')
            merged[key] = value
    return merged


def catalog(lang):
    """The whole catalog of `lang` (a copy); an unsupported language gets the Polish one."""
    return dict(_load(lang if lang in SUPPORTED_LANGUAGES else DEFAULT_LANGUAGE))


def catalog_for_client(lang):
    """The part of the catalog the renderer receives in the status JSON (`texts`): keys `ui.*`. The server keys (`srv.*`) are
    translated on the server and stay in the sentences of the JSON."""
    return {key: value for key, value in catalog(lang).items() if key.startswith('ui.')}


def catalog_for_prefix(lang, prefix):
    """The part of the catalog of `lang` whose keys start with `prefix` (e.g. `proto.` for the prototype pages)."""
    return {key: value for key, value in catalog(lang).items() if key.startswith(prefix)}


def t(lang, key, n=None, **params):
    """Text for `key`; plural forms are chosen with `n` (also available as `{n}`). Unknown key returns the key itself."""
    value = _load(lang if lang in SUPPORTED_LANGUAGES else DEFAULT_LANGUAGE).get(key)
    if value is None:
        return key
    if isinstance(value, dict):
        value = pick_plural(lang if lang in SUPPORTED_LANGUAGES else DEFAULT_LANGUAGE, value, n)
    return fmt(value, **({'n': n} if n is not None else {}), **params)


def parse_language_flag(value):
    """The value of a `--language` flag: exactly `pl` or `en`; anything else raises ValueError (the command answers with exit 2)."""
    if isinstance(value, str) and value in SUPPORTED_LANGUAGES:
        return value
    raise ValueError(f"--language must be one of {', '.join(SUPPORTED_LANGUAGES)} (got {_safe(value)!r})")


def _machine_config_path():
    """The machine config file (`SKILLSYNC_CONFIG` or the default); the single place a test guard can hook into."""
    from . import machine_config
    return machine_config.config_path()


def machine_language(path=None):
    """`(language, warnings)` of the key `language` in the machine config. The language is `pl`, `en` or `None` (no file, no key, or
    a value that cannot be used); `warnings` name the file, never its content, and an unreadable config is a warning, not an error
    (the language then comes from the next source). Reading the key does not need a private file (a language is not a secret)."""
    path = Path(path) if path else _machine_config_path()
    where = str(path) if len(str(path)) <= 120 else '...' + str(path)[-117:]
    try:
        text = path.read_text(encoding='utf-8') if path.is_file() else None
    except (OSError, UnicodeError):
        return None, [f'machine config {where}: cannot be read; its key language is ignored']
    if text is None:
        return None, []
    from .common import load_yaml
    try:
        data = load_yaml(text)
    except Exception:   # the loader also raises ValueError, KeyError, AttributeError… for bad tags, with values in the message
        return None, [f'machine config {where}: not valid YAML; its key language is ignored']
    if data is None:
        return None, []
    if not isinstance(data, dict):
        return None, [f'machine config {where}: must be a mapping; its key language is ignored']
    if 'language' not in data or data['language'] is None:
        return None, []
    value = data['language']
    if isinstance(value, str) and value in SUPPORTED_LANGUAGES:
        return value, []
    return None, [f"machine config {where}: key 'language' must be one of {', '.join(SUPPORTED_LANGUAGES)} "
                  f"(got {_safe(value)!r}); ignored"]


def effective_language(manifest=None, *, flag=None, with_project=True, config_path=None):
    """`(language, source, warnings)`; `source` is `flag`, `machine`, `manifest` or `default`.

    Order: `flag` > machine config key > manifest key > default. With `with_project=False` (commands that run outside a project, Q14)
    the manifest is not consulted and the default is `en`; in a project the default is `pl`. A server of a tab passes the manifest of
    that tab. A bad `flag` raises ValueError (`parse_language_flag`); every other bad value is a warning and the next source decides."""
    warnings = []
    if flag is not None:
        return parse_language_flag(flag), 'flag', warnings
    machine, machine_warnings = machine_language(config_path)
    warnings.extend(machine_warnings)
    if machine:
        manifest_warning = resolve_language(manifest)[1] if with_project else None
        if manifest_warning:
            warnings.append(manifest_warning)
        return machine, 'machine', warnings
    if with_project:
        language, manifest_warning = resolve_language(manifest)
        if manifest_warning:
            warnings.append(manifest_warning)
        has_key = isinstance(manifest, dict) and manifest.get('language') is not None
        return language, ('manifest' if has_key and not manifest_warning else 'default'), warnings
    return NO_PROJECT_LANGUAGE, 'default', warnings


class ServerLanguage:
    """The language of one dashboard server, settled once at its start (never again per request): the flag or the machine key fix it for every
    tab (`fixed`, with its `source`); without either, each tab takes the language of its own manifest (`of`, `resolve`), the default being `pl`."""

    def __init__(self, fixed=None, source='default', warnings=()):
        self.fixed = fixed
        self.source = source if fixed else 'default'
        self.warnings = list(warnings)

    def resolve(self, manifest=None):
        """`(language, source, warnings)` for the manifest of a tab: the fixed language, else the manifest's (same order as `effective_language`)."""
        if self.fixed:
            return self.fixed, self.source, list(self.warnings)
        language, warning = resolve_language(manifest)
        has_key = isinstance(manifest, dict) and manifest.get('language') is not None
        return language, ('manifest' if has_key and not warning else 'default'), self.warnings + ([warning] if warning else [])

    def of(self, manifest=None):
        return self.resolve(manifest)[0]


def server_language(flag=None, *, config_path=None):
    """The `ServerLanguage` of a server or command that has the `--language` flag `flag` (None = not given): flag > machine key; a bad flag
    raises ValueError. Reads the machine config once (here), so the caller keeps the result."""
    if flag is not None:
        return ServerLanguage(parse_language_flag(flag), 'flag')
    machine, warnings = machine_language(config_path)
    return ServerLanguage(machine, 'machine', warnings)


def add_language_argument(parser):
    """The `--language pl|en` flag of a command (the language of the texts a human sees; `i18n.effective_language`)."""
    parser.add_argument('--language', default=None, metavar='pl|en',
                        help='language of the texts a human sees (overrides the key `language` of the machine config and of the manifest)')
