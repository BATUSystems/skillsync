"""The command layer of the leak guard (`leakcheck`, `leakguard patterns`, `leakguard install-hook`): the parsers, the output and the machine
config that decides the inputs. The guard itself (`security.leakguard`: `prepare`, `scan_texts`, `leakcheck`, `install_hook`, ...) takes resolved
inputs and does not read the machine config; this module lives in the generator package, which knows the config (CORE-2900-M2-LAYEREDGE)."""
import argparse
import json
import sys
from pathlib import Path

from .common import exit_code, redact
from .security.leakguard import (PATH_CLASS_RULES, SCHEMA, TEXT_LIMIT_BYTES, LeakguardError, _read_yaml, install_hook, leakcheck, patterns_report,
                                 prepare)   # `_read_yaml`: the reader of the explicit targets file, shared with the guard


def _add_inputs(parser):
    parser.add_argument('--target', help='Target id (default: the remote matched against leakguard.targets)')
    # D200: inputs for ops tools and diagnostics (explicit identity files, targets file, trailer addresses):
    # they work as before but are not shown in --help; normal use reads them from the machine config.
    parser.add_argument('--targets-json', help=argparse.SUPPRESS)          # JSON/YAML {id: {scope, authors, remote_match, kind}}
    parser.add_argument('--identity', action='append', default=[], help=argparse.SUPPRESS)       # identity.yaml (repeatable)
    parser.add_argument('--trailer-allow', action='append', default=[], help=argparse.SUPPRESS)  # Co-Authored-By address


def _print(report, json_output, title):
    if json_output:
        print(json.dumps(redact(report), ensure_ascii=False, indent=2))
        return exit_code(report)
    stream = sys.stdout if report['status'] in ('PASS', 'NOT_RUN') else sys.stderr
    line = f'{title}: {report["status"]}'
    if 'coverage' in report:
        line += f' (coverage: {report["coverage"]}, target: {report.get("target") or "-"})'
    print(line, file=stream)
    if report.get('reason'):
        prefix = '[info] ' if report.get('info') else ''
        print(f'  {prefix}{report["reason"]}', file=stream)
    for finding in report.get('findings', []):
        print(f'  {finding["path"]} {finding["location"]} [{finding["category"]}]', file=stream)
    for hook in report.get('hooks', []):
        print(f'  {hook["name"]}: {hook["action"]} ({hook["path"]})', file=stream)
        if hook.get('reason'):
            print(f'    [info] {hook["reason"]}', file=stream)
    for warning in report.get('warnings', []):
        print(f'  [warn] {warning}', file=stream)
    for notice in report.get('notices', []):
        print(f'  [info] {notice["path"]} {notice["category"]}', file=stream)
    return exit_code(report)


def _targets_from(args):
    if not args.targets_json:
        return None
    return _read_yaml(args.targets_json, 'Targets file')


def _explicit_inputs(args):
    return bool(args.identity or args.targets_json or args.trailer_allow)


def config_inputs(path=None, target=None):
    """Guard inputs from the machine config (`layers.leakguard_inputs`); raises LeakguardError."""
    from .layers import LayerError, leakguard_inputs
    try:
        return leakguard_inputs(path=path, target=target)
    except LayerError as exc:
        raise LeakguardError(f'Machine config: {exc}') from None


def _read_text_input(args):
    """`[(label, text)]` for `--text FILE` / `--stdin`; raises LeakguardError. The label is the file name, never the text."""
    if args.from_stdin:
        label = '<stdin>'
        try:
            data = sys.stdin.buffer.read(TEXT_LIMIT_BYTES + 1)
        except (AttributeError, OSError, ValueError):
            raise LeakguardError('Cannot read the text from standard input') from None
    else:
        try:
            source = Path(args.text_file).expanduser()
            label = source.name or 'text'
            if not source.is_file():
                raise LeakguardError(f'Not a file: {label}')
            with open(source, 'rb') as handle:
                data = handle.read(TEXT_LIMIT_BYTES + 1)
        except (OSError, RuntimeError) as exc:
            raise LeakguardError(f'Cannot read the text file: {getattr(exc, "strerror", None) or type(exc).__name__}') from None
    if len(data) > TEXT_LIMIT_BYTES:
        raise LeakguardError(f'Text is larger than {TEXT_LIMIT_BYTES} bytes')
    if b'\0' in data[:8192]:
        raise LeakguardError('The text looks binary; leakcheck --text expects a text file')
    try:
        text = data.decode('utf-8-sig')   # strict: a text in another encoding would hide identities with diacritics
    except UnicodeDecodeError:
        raise LeakguardError('The text is not valid UTF-8; convert it before the check') from None
    if not text.strip():
        raise LeakguardError('The text is empty: nothing to check (a failed producer must not pass the gate)')
    return [(label, text)]


def _cmd_leakcheck(args):
    text_mode = args.text_file is not None or args.from_stdin   # `--text ''` is still the text mode (then BLOCKED), never a worktree scan
    mode = 'text' if text_mode else ('range' if args.rev_range else (args.mode or 'worktree'))
    target, warnings, select = args.target, [], True
    texts = None
    try:
        if text_mode:
            texts = _read_text_input(args)
        if _explicit_inputs(args) or args.no_config:
            targets, identity_files, trailer_allow = _targets_from(args), args.identity, args.trailer_allow
        else:
            # No explicit inputs: identities, targets and trailer allowlist from the machine config.
            inputs = config_inputs(args.path, args.target)
            targets, identity_files = inputs['targets'], inputs['identity_files']
            trailer_allow, target, warnings = inputs['trailer_allow'], inputs['target'], inputs['warnings']
            select = False  # the target was chosen by `layers.leakguard_inputs` (single source)
    except LeakguardError as exc:
        report = {'schema': SCHEMA, 'status': 'BLOCKED', 'coverage': 'generic', 'target': args.target,
                  'findings': [], 'reason': str(exc)}
        return _print(report, args.json, 'leakcheck')
    report = leakcheck(args.path, mode=mode, rev_range=args.rev_range, target=target, targets=targets,
                       identity_files=identity_files, target_patterns=args.target_patterns,
                       require=args.require, trailer_allow=trailer_allow, select=select, texts=texts)
    report['warnings'] = warnings + report.get('warnings', [])
    return _print(report, args.json, 'leakcheck')


def target_patterns_report(target, target_patterns=None, patterns_file=None):
    """`leakguard patterns --target ID`: builtin patterns merged with the target's additions.

    Additions: `target_patterns` when given, else `.leakguard/patterns.yaml` in the git root
    of the checkout of layer `target`. They are validated against the identities of the
    other local layers (D37). Values of identities are never part of the report.
    """
    report = {'schema': SCHEMA, 'status': 'BLOCKED', 'patterns': [], 'allow': [],
              'path_class_rules': PATH_CLASS_RULES, 'target': target, 'warnings': []}
    try:
        from .layers import LayerError, load_machine_config, target_patterns_file
        try:
            config = load_machine_config()
        except LayerError as exc:
            raise LeakguardError(f'Machine config: {exc}') from None
        inputs = config_inputs(None, target)
        targets = inputs['targets'] or {}
        if target not in targets:
            report['warnings'].append(f'Target {target} is unknown in leakguard targets; no target additions')
        prepared = prepare(target=target, targets=targets or None, identity_files=inputs['identity_files'],
                           patterns_file=patterns_file)
        try:
            additions = target_patterns or target_patterns_file(config, target)
        except LayerError as exc:  # D73: a linked target additions file is BLOCKED
            raise LeakguardError(str(exc)) from None
        merged = patterns_report(additions, patterns_file, prepared.matcher)
        report.update({key: merged[key] for key in ('status', 'patterns', 'allow')})
        if merged.get('reason'):
            report['reason'] = merged['reason']
        report['target_patterns'] = bool(additions)
    except LeakguardError as exc:
        report['status'] = 'BLOCKED'
        report['reason'] = str(exc)
    return report


def _cmd_patterns(args):
    if args.target:
        return _print(target_patterns_report(args.target, args.target_patterns), True, 'leakguard patterns')
    return _print(patterns_report(args.target_patterns), True, 'leakguard patterns')


def _cmd_install_hook(args):
    report = install_hook(args.repo, remove=args.remove, identity_files=args.identity,
                          targets_json=args.targets_json, target=args.target, trailer_allow=args.trailer_allow)
    return _print(report, args.json, 'leakguard install-hook')


def register(subparsers):
    check = subparsers.add_parser('leakcheck', help='Scan content, file names and commits for leaks',
                                   description='Scan content, file names and commits for leaks (secrets, identities, blocked names). Read-only; the mode is one of --worktree (default), --staged, --range, --history, --text, --stdin.')
    check.add_argument('path', nargs='?', default='.', help='Repository or directory to scan (default: .)')
    modes = check.add_mutually_exclusive_group()
    modes.add_argument('--worktree', dest='mode', action='store_const', const='worktree',
                       help='Files in the working tree (default)')
    modes.add_argument('--staged', dest='mode', action='store_const', const='staged', help='Staged files')
    modes.add_argument('--range', dest='rev_range', metavar='A..B',
                       help='Commits in a range (a single revision = its whole history)')
    modes.add_argument('--history', dest='mode', action='store_const', const='history',
                       help='Whole history of HEAD')
    modes.add_argument('--text', dest='text_file', metavar='FILE',
                       help='A text outside git (a PR or release description written to a file); never pass the text itself')
    modes.add_argument('--stdin', dest='from_stdin', action='store_true',
                       help='Scan the text read from standard input (a PR or release description)')
    _add_inputs(check)
    check.add_argument('--target-patterns', help=argparse.SUPPRESS)   # D200; default: <git root>/.leakguard/patterns.yaml
    check.add_argument('--require', choices=['full'], help='BLOCKED unless coverage is full')
    check.add_argument('--no-config', action='store_true',
                       help='Do not read identities/targets from the machine config (generic patterns only)')
    check.add_argument('--json', action='store_true', help='Print the report as JSON instead of text')
    check.set_defaults(func=_cmd_leakcheck, mode=None, text_file=None, from_stdin=False)

    guard = subparsers.add_parser('leakguard', help='Leak guard patterns and git hooks',
                                   description='Leak guard tools: print the merged patterns, or install and remove the git hooks that run the leak check.')
    actions = guard.add_subparsers(dest='leakguard_command', required=True)
    patterns = actions.add_parser('patterns', help='Merged builtin and target patterns as JSON',
                                    description='Print the merged builtin and target patterns as JSON. Read-only.')
    patterns.add_argument('--target-patterns', help=argparse.SUPPRESS)   # D200: target additions file to merge
    patterns.add_argument('--target', help='Target id: merge its additions (.leakguard/patterns.yaml of the layer checkout)')
    patterns.add_argument('--json', action='store_true', help='JSON output (the only format)')
    patterns.set_defaults(func=_cmd_patterns)
    hook = actions.add_parser('install-hook', help='Managed block in local pre-commit and pre-push hooks',
                              description='Install (or with --remove delete) a managed block in the local pre-commit and pre-push hooks of a repository. Writes the hook files.')
    hook.add_argument('repo', help='Path of the git repository')
    hook.add_argument('--remove', action='store_true', help='Remove the managed block')
    _add_inputs(hook)
    hook.add_argument('--json', action='store_true', help='Print the report as JSON instead of text')
    hook.set_defaults(func=_cmd_install_hook)
