"""`skillsync language [set <pl|en>]`: show or set the language of the texts a human sees (K12, K17).

`language` reads only: the effective language and its source, the key of the manifest and of the machine config, the
language of the skills the layers provide, and where the machine config lives. It runs inside a project and outside any.
`language set` writes the key `language` of the machine config through `layers.edit_config` (comments kept, backup,
private files stay private). No part of the config is ever printed: JSON fields are English, the text output is in the
effective language, and an error names the file, never its content.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import yaml

from . import i18n, layers
from .common import exit_code, load_yaml, redact

SCHEMA = 1
KEY = 'language'
NEXT_COMMANDS = ('skillsync link', 'skillsync-ctl restart')   # K17: projects are relinked, the watch service reads the key at its start


def register(subparsers):
    codes = ', '.join(i18n.SUPPORTED_LANGUAGES)
    parser = subparsers.add_parser(
        'language', help='Show or set the language of the texts a human sees (machine config key `language`)',
        description='Show the language of the texts a human sees, where it comes from, the language of the skills and the machine config '
                    'in use. Read only, inside a project or outside any; `language set` writes the key of the machine config.')
    parser.add_argument('--json', action='store_true', help='Print the report as JSON instead of text')
    parser.set_defaults(func=_cmd, language_action=None)
    actions = parser.add_subparsers(dest='language_action', metavar='{set}')
    setter = actions.add_parser(
        'set', help='Write the key `language` of the machine config',
        description='Write the key `language` of the machine config (comments kept, backup copy next to it, access rights kept). '
                    'The same value changes nothing. Afterwards run `skillsync link` and `skillsync-ctl restart`.')
    # no `choices`: an unsupported value is answered with a BLOCKED report, not with a usage error
    setter.add_argument('value', metavar='pl|en', help=f'language code: one of {codes}')
    setter.add_argument('--json', action='store_true', default=argparse.SUPPRESS, help='Print the report as JSON instead of text')


def _project():
    """`(root or None, warnings)` of the current directory."""
    try:
        return layers.find_project_root(os.getcwd()), []
    except OSError:
        return None, ['the current directory cannot be read; no project is used']


def _manifest(root):
    """`(manifest mapping or None, warnings)`; a bad manifest is a warning, never an error and never echoed."""
    if root is None:
        return None, []
    path = root / '.github' / '.skillsync.yaml'
    try:
        data = load_yaml(path.read_text(encoding='utf-8'))
    except Exception:   # any read or parse error; the message could quote the file
        return None, [f'project manifest {path}: cannot be read; its key language is ignored']
    if data is not None and not isinstance(data, dict):
        return None, [f'project manifest {path}: must be a mapping; its key language is ignored']
    return data, []


def _skills_language(root):
    """`(language or None, warnings)` of the skills the layers provide here. The reason of a failure is not repeated:
    messages of the config validator can quote its values."""
    from . import translations
    try:
        return translations.skill_language(layers.resolve_layers(root)), []
    except Exception as exc:   # also KeyError and the like of the YAML loader on a bad tag
        code = getattr(exc, 'code', None) or type(exc).__name__
        return None, [f'the layers cannot be resolved ({code}), so skillsLanguage is unknown; see `skillsync layers list`']


def status_report():
    """The report of `skillsync language`."""
    root, warnings = _project()
    manifest, found = _manifest(root)
    warnings += found
    config = layers.config_path()
    language, source, found = i18n.effective_language(manifest, with_project=root is not None, config_path=config)
    warnings += found
    declared = manifest.get(KEY) if isinstance(manifest, dict) else None
    skills, found = _skills_language(root)
    warnings += found
    from_env = bool(os.environ.get('SKILLSYNC_CONFIG'))
    if from_env:
        warnings.append(f'the machine config comes from the environment variable SKILLSYNC_CONFIG: {layers.posix(config)}')
    return {'schema': SCHEMA, 'status': 'PASS', 'language': language, 'source': source,
            'manifestLanguage': declared if isinstance(declared, str) and declared in i18n.SUPPORTED_LANGUAGES else None,
            'machineLanguage': i18n.machine_language(config)[0], 'skillsLanguage': skills,
            'configPath': layers.posix(config), 'configFromEnv': from_env, 'warnings': warnings}


def write_language(value):
    """Set the key `language` of the machine config; the result of `layers.edit_config` (never with `preview`).
    Every failure is a LayerError whose message names the file, never its content."""
    path = layers.config_path()
    try:
        return layers.edit_config(path, [layers.set_top_op(KEY, value)], redact_errors=True)
    except layers.LayerError:
        raise
    except OSError as exc:
        raise layers.LayerError(f'Cannot write the machine config {path} ({type(exc).__name__})', 'config-write') from None
    except (ValueError, yaml.YAMLError, RecursionError):
        raise layers.LayerError(f'Machine config is not valid: {path}') from None


def _blocked(reason, code):
    config = layers.config_path()
    return {'schema': SCHEMA, 'status': 'BLOCKED', 'reason': reason, 'code': code, 'configPath': layers.posix(config),
            'configFromEnv': bool(os.environ.get('SKILLSYNC_CONFIG')), 'warnings': []}


def set_report(value):
    """The report of `skillsync language set <value>`."""
    try:
        i18n.parse_language_flag(value)
    except ValueError:
        return _blocked(f"the language must be one of {', '.join(i18n.SUPPORTED_LANGUAGES)} (got {i18n._safe(value)!r})", 'bad-argument')
    try:
        edited = write_language(value)
    except layers.LayerError as exc:
        return _blocked(str(exc), exc.code)
    report = status_report()
    report['warnings'] = list(edited.get('acl_warnings', [])) + report['warnings']
    report.update(changed=edited['changed'], backup=edited['backup'], rewritten=edited['rewritten'], next=list(NEXT_COMMANDS))
    return report


def _text_language():
    """The language of the text output: the effective one (machine key, else the manifest, else the default)."""
    root, _ = _project()
    manifest, _ = _manifest(root)
    return i18n.effective_language(manifest, with_project=root is not None)[0]


def render(report, lang):
    """Lines of the text output of a report, in `lang`; warnings and reasons are diagnostics and stay English."""
    def value(item, missing='srv.language.unset'):
        return item if item else i18n.t(lang, missing)
    if report['status'] == 'BLOCKED':
        lines = [i18n.t(lang, 'srv.language.blocked', reason=report['reason'])]
        return lines + [i18n.t(lang, 'srv.language.warning', text=item) for item in report['warnings']]
    lines = []
    if 'changed' in report:
        key = 'srv.language.written' if report['changed'] else 'srv.language.unchanged'
        lines.append(i18n.t(lang, key, language=report['machineLanguage']))
        if report['backup']:
            lines.append(i18n.t(lang, 'srv.language.backup', path=report['backup']))
        if report['rewritten']:
            lines.append(i18n.t(lang, 'srv.language.rewritten'))
    source = {'machine': 'srv.language.sourceMachine', 'manifest': 'srv.language.sourceManifest'}.get(report['source'], 'srv.language.sourceDefault')
    lines += [i18n.t(lang, 'srv.language.effective', language=report['language'], source=i18n.t(lang, source)),
              i18n.t(lang, 'srv.language.machine', value=value(report['machineLanguage'])),
              i18n.t(lang, 'srv.language.manifest', value=value(report['manifestLanguage'])),
              i18n.t(lang, 'srv.language.skills', value=value(report['skillsLanguage'], 'srv.language.unknown')),
              i18n.t(lang, 'srv.language.config', path=report['configPath'])]
    lines += [i18n.t(lang, 'srv.language.warning', text=item) for item in report['warnings']]
    if report.get('next'):
        lines.append(i18n.t(lang, 'srv.language.next'))
        lines += [f'  {command}' for command in report['next']]
    return lines


def _cmd(args):
    report = set_report(args.value) if args.language_action == 'set' else status_report()
    report = redact(report)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        stream = sys.stdout if report['status'] == 'PASS' else sys.stderr
        for line in render(report, _text_language()):
            print(line, file=stream)
    return exit_code(report)
