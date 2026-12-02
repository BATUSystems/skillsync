"""Soft limits of the sub-agents: the keys `workflow.limits` (project manifest) and `limits` (machine config).

Both levels have the same shape `{subagents: 1..16, writers: 1..subagents}` (both optional). The effective limit of one
session is resolved by `resolve`: `--max` (label `cli`) > manifest (`manifest`) > machine config (`machine`) > default 5 and 2
(`default`). A wrong value never stops the work: it becomes a warning text and the value of the next lower source is used.

One function (`check_level`) validates a level, so `skillsync resources` and `skillsync doctor` print the same texts. The warning
names the source by its label and the key, never a path, and echoes only an integer (never another value). The texts are in the
catalog (`limits.*`); the default language is English (the fields of the JSON results, K19), the text output of `resources` passes
the language of the project. The machine config is
read softly (`read_sources`), outside `parse_machine_config`: a bad `limits` or a bad YAML must not break `link`, `resources` or
`doctor`. Nothing here raises.
"""
from pathlib import Path

import yaml

from . import i18n
from .common import read_yaml

DEFAULT_SUBAGENTS = 5
DEFAULT_WRITERS = 2
MAX_SUBAGENTS = 16          # the hard ceiling (D3)
KEYS = ('subagents', 'writers')
LABELS = ('cli', 'manifest', 'machine', 'default')
PREFIXES = {'manifest': 'workflow.limits', 'machine': 'limits'}
_MISSING = object()


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _config_file():
    """The machine config path of the rest of the generator (`layers.config_path`): one place that a guard of the tests can hook into."""
    from . import layers   # lazy: `resources` and the hooks do not need the layers module to be imported
    return layers.config_path()


def check_level(raw, label, lang='en'):
    """`(values, warnings)` of one level (`label`: `manifest` or `machine`); `raw` is the `limits` value or `None` (absent).
    `values` has the valid keys only; a wrong value is dropped and warned about (lower sources then apply)."""
    if raw is _MISSING:
        return {}, []
    prefix = PREFIXES[label]

    def text(key, **params):
        return i18n.t(lang, 'limits.' + key, label=label, prefix=prefix, **params)

    if not isinstance(raw, dict):
        return {}, [text('notMap', keys=', '.join(KEYS))]
    values, warnings = {}, []
    for name in raw:
        if name not in KEYS:
            warnings.append(text('unknownKey', name=str(name)[:40], keys=', '.join(KEYS)))
    sub = raw.get('subagents', _MISSING)
    if sub is not _MISSING:
        if not _is_int(sub):
            warnings.append(text('notInteger', name='subagents', max=MAX_SUBAGENTS))
        elif not 1 <= sub <= MAX_SUBAGENTS:
            warnings.append(text('outOfRange', name='subagents', value=sub, max=MAX_SUBAGENTS))
        else:
            values['subagents'] = sub
    writers = raw.get('writers', _MISSING)
    if writers is not _MISSING:
        ceiling = values.get('subagents', DEFAULT_SUBAGENTS)
        if not _is_int(writers):
            warnings.append(text('notInteger', name='writers', max=ceiling))
        elif not 1 <= writers <= ceiling:
            warnings.append(text('outOfRange', name='writers', value=writers, max=ceiling))
        else:
            values['writers'] = writers
    return values, warnings


def _manifest_limits(manifest):
    section = manifest.get('workflow') if isinstance(manifest, dict) else None
    if not isinstance(section, dict) or 'limits' not in section:
        return _MISSING
    return section['limits']


def read_sources(root, lang='en'):
    """Soft read of both levels: `{'manifest': raw, 'machine': raw, 'warnings': [...]}` (`raw` is the `limits` value or the
    marker of absence). A missing manifest is the default without a warning; a manifest or machine config that cannot be read is a
    warning with the label (no path). Never raises."""
    levels = {'manifest': _MISSING, 'machine': _MISSING, 'warnings': []}
    manifest_file = Path(root) / '.github' / '.skillsync.yaml'
    try:
        if manifest_file.is_file():
            levels['manifest'] = _manifest_limits(read_yaml(manifest_file))
    except (OSError, ValueError, yaml.YAMLError):
        levels['warnings'].append(i18n.t(lang, 'limits.manifestUnreadable'))
    try:
        data = read_yaml(_config_file())
        if 'limits' in data:
            levels['machine'] = data['limits']
    except (OSError, ValueError, yaml.YAMLError):
        levels['warnings'].append(i18n.t(lang, 'limits.machineUnreadable'))
    return levels


def resolve(cli_max=None, levels=None, lang='en'):
    """The effective limits: `{subagents, writers, source: {subagents, writers}, warnings}`. `levels` is the result of
    `read_sources` (or a dict of the same shape built by a test); `None` means no file sources (defaults). An explicit
    `cli_max` (int 1..16) is the label `cli` for `subagents`; `writers` has no `--max` and is cut to `subagents` without a warning
    (its source stays the one of the value before the cut)."""
    levels = levels or {}
    warnings = list(levels.get('warnings', []))
    checked = {}
    for label in ('manifest', 'machine'):
        checked[label], found = check_level(levels.get(label, _MISSING), label, lang)
        warnings.extend(found)
    subagents, sub_source = DEFAULT_SUBAGENTS, 'default'
    if cli_max is not None:
        subagents, sub_source = cli_max, 'cli'
    else:
        for label in ('manifest', 'machine'):
            if 'subagents' in checked[label]:
                subagents, sub_source = checked[label]['subagents'], label
                break
    writers, writers_source = DEFAULT_WRITERS, 'default'
    for label in ('manifest', 'machine'):
        if 'writers' in checked[label]:
            writers, writers_source = checked[label]['writers'], label
            break
    return {'subagents': subagents, 'writers': min(writers, subagents),
            'source': {'subagents': sub_source, 'writers': writers_source}, 'warnings': warnings}


def doctor_warnings(manifest):
    """Texts for `doctor` (a JSON result: English): the same `check_level` messages for the manifest and the machine config (soft read), no I/O of the
    project. `manifest` is the parsed manifest dict."""
    found = check_level(_manifest_limits(manifest), 'manifest')[1]
    try:
        data = read_yaml(_config_file())
    except (OSError, ValueError, yaml.YAMLError):
        return found + [i18n.t('en', 'limits.machineUnreadable')]
    if 'limits' in data:
        found += check_level(data['limits'], 'machine')[1]
    return found
