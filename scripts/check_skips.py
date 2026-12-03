#!/usr/bin/env python3
"""Check the skipped tests of a `python -m unittest -v` run against `tests/skip-baseline.json` (K13).

A skip outside the baseline is a FAIL: a test that quietly stopped running must not look like a green run.

    python -m unittest discover -s tests -p 'test_skillsync*.py' -v 2>&1 | python scripts/check_skips.py
    python scripts/check_skips.py run.log --system ubuntu-latest --mode copy
    python scripts/check_skips.py run.log --emit        # print the baseline entries for this run
    python scripts/check_skips.py run.log --partial     # a shard or a selected set of modules: only a count of the entries not met
    cat run1.log run2.log | python scripts/check_skips.py --partial   # several runs in one input

Several runs: a run ends with the first OK/FAILED/"NO TESTS RAN" line after its "Ran N tests" line. Every run is checked on its own (collected tests, skip count against
its summary) and the verdict covers the skips of all of them; test results or a "Ran" line after the last complete run mean an interrupted run.

Baseline: `{"baselines": {"<system>/<mode>": [{"id": ..., "category": ...}, ...] | null}, "categories": {...}}`.
`null` = not measured yet (the first CI run on that runner): a warning and exit 0.
Optional top-level `"environment_categories"`: categories (names from `"categories"`) whose skips depend on the machine, e.g. `needs-git-2-48`; such a skip is allowed on every key without an entry.

Exit codes: 0 = within the baseline (or `null`), 1 = FAIL (skip outside the baseline or with another reason),
2 = unusable input (bad JSON, missing key, no test results, skip count differs from the summary in any run, interrupted run).
Standard library only.
"""
import argparse
import json
import os
import re
import sys
from pathlib import Path

DEFAULT_BASELINE = Path(__file__).resolve().parent.parent / 'tests' / 'skip-baseline.json'
ID_LINE = re.compile(r'^(?P<name>test\w*|setUpClass|setUpModule) \((?P<id>[\w.]+)\)(?: \.\.\. (?P<rest>.*))?$')
# repr() of the reason uses "..." when the text has an apostrophe, so both quotes are valid
REASON = r"""(?:'(?P<single>.*)'|"(?P<double>.*)")\s*$"""
SKIP_INLINE = re.compile(r'\.\.\. skipped ' + REASON)
SKIP_ALONE = re.compile(r'^skipped ' + REASON)
SKIP_REST = re.compile(r'skipped ' + REASON)
RAN = re.compile(r'^Ran (?P<count>\d+) tests? in ')
SUMMARY_SKIPPED = re.compile(r'^(?:OK|FAILED) \(.*\bskipped=(?P<count>\d+)')
SUMMARY = re.compile(r'^(?:OK|FAILED|NO TESTS RAN)\b')


class InputError(Exception):
    """The input cannot be judged (exit 2)."""


def normalise_id(raw):
    """`tests.test_x.Class.test_y` and `test_x.Class.test_y` are the same test."""
    return raw[len('tests.'):] if raw.startswith('tests.') else raw


def reason_of(match):
    return match['single'] if match['single'] is not None else match['double']


def parse_skips(text):
    """Return `(skips, tests_ran, skipped_in_summary)`; `skips` = [(test id, reason)] in log order."""
    skips, ran, summary_skipped, current = [], None, None, None
    for line in text.splitlines():
        match = RAN.match(line)
        if match:
            ran = int(match['count'])
            continue
        if SUMMARY.match(line):
            found = SUMMARY_SKIPPED.match(line)
            summary_skipped = int(found['count']) if found else 0
            continue
        ident = ID_LINE.match(line)
        if ident:
            current = normalise_id(ident['id'])  # a docstring test prints its result on the NEXT line
            if ident['name'] in ('setUpClass', 'setUpModule'):
                current = f"{ident['name']}:{current}"  # a fixture skip is its own entry, never a test id
            found = SKIP_REST.match(ident['rest'] or '')
            if found:
                skips.append((current, reason_of(found)))
            continue
        found = SKIP_INLINE.search(line) or SKIP_ALONE.match(line)
        if found and current is not None:
            skips.append((current, reason_of(found)))
    return skips, ran, summary_skipped


def split_runs(text):
    """Return `(runs, tail)`: `runs` = the text of every complete run (up to its OK/FAILED line after "Ran N tests"), `tail` = the rest."""
    runs, lines, counted = [], [], False
    for line in text.splitlines():
        if RAN.match(line):
            if counted:   # a second "Ran" before the summary of the first: that run was cut and must not be swallowed by this one
                raise InputError(f'run {len(runs) + 1}: no OK/FAILED summary line before the next "Ran N tests" line (run interrupted?)')
            counted = True
        lines.append(line)
        if counted and SUMMARY.match(line):
            runs.append('\n'.join(lines))
            lines, counted = [], False
    return runs, '\n'.join(lines)


def read_runs(text):
    """Return `(skips, tests_ran, number_of_runs)` of all runs in the input; InputError when any run cannot be judged."""
    runs, tail = split_runs(text)
    if not runs:
        runs = [text]   # no complete run: the checks below say what is missing
    elif any(RAN.match(line) or ID_LINE.match(line) or SKIP_INLINE.search(line) or SKIP_ALONE.match(line) for line in tail.splitlines()):
        raise InputError('test results after the last complete run (interrupted run?)')
    skips, total = [], 0
    for number, run in enumerate(runs, 1):
        where = f'run {number} of {len(runs)}: ' if len(runs) > 1 else ''
        found, ran, summary_skipped = parse_skips(run)
        if not ran:
            raise InputError(f'{where}no "Ran N tests" line in the input: zero collected tests is not a result')
        if summary_skipped is None:
            raise InputError(f'{where}no OK/FAILED summary line in the input (run interrupted?)')
        if summary_skipped != len(found):
            raise InputError(f'{where}the summary says skipped={summary_skipped}, the lines show {len(found)}: the log is cut or '
                             'a result line was not recognised')
        skips.extend(found)
        total += ran
    return skips, total, len(runs)


def load_baseline(path):
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        raise InputError(f'baseline {path} is unreadable or not JSON: {error}')
    if not isinstance(data, dict) or not isinstance(data.get('baselines'), dict):
        raise InputError(f'baseline {path}: expected an object with a "baselines" object')
    categories = data.get('categories', {})
    if not isinstance(categories, dict):
        raise InputError(f'baseline {path}: "categories" must be an object of category -> [reason fragments]')
    environment = data.get('environment_categories', [])
    if not isinstance(environment, list) or not all(isinstance(name, str) and name in categories for name in environment):
        raise InputError(f'baseline {path}: "environment_categories" must be a list of names from "categories"')
    for key, entries in data['baselines'].items():
        if entries is None:
            continue
        if not isinstance(entries, list) or not all(
                isinstance(item, dict) and isinstance(item.get('id'), str) and isinstance(item.get('category'), str)
                for item in entries):
            raise InputError(f'baseline {path}: "{key}" must be null or a list of {{"id", "category"}} objects')
        ids = [item['id'] for item in entries]
        if len(ids) != len(set(ids)):
            raise InputError(f'baseline {path}: "{key}" lists a test id twice')
    return data


def classify(reason, categories):
    for category, fragments in categories.items():
        if any(fragment in reason for fragment in fragments):
            return category
    return 'unclassified'


def default_system():
    return {'linux': 'linux', 'win32': 'windows', 'darwin': 'macos'}.get(sys.platform, sys.platform)


def default_mode():
    return 'copy' if os.environ.get('SKILLSYNC_NO_SYMLINK') else 'symlink'


def judge(text, baseline, key, partial=False):
    """Return `(exit_code, report_lines)`. `partial`: the log covers only some test modules (a shard, a selected set), so baseline entries
    that did not skip are expected and reported as one count; a skip outside the baseline still fails."""
    skips, ran, runs = read_runs(text)
    if key not in baseline['baselines']:
        known = ', '.join(sorted(baseline['baselines'])) or 'none'
        raise InputError(f'no baseline key "{key}" (known: {known}); add it, with null if not measured yet')
    allowed = baseline['baselines'][key]
    lines = [f'[skips] {key}: {len(skips)} skipped of {ran} tests' + (f' in {runs} runs' if runs > 1 else '')]
    skips = list(dict.fromkeys(skips))   # the same test skipped in two runs is named once
    if allowed is None:
        lines.append(f'[warn] baseline "{key}" is null (not measured yet): skips are NOT enforced. Measure with '
                     '`--emit` after the first CI run and put the list in the baseline.')
        lines.extend(f'  skipped: {ident}  ({reason})' for ident, reason in skips)
        return 0, lines
    wanted = {item['id']: item['category'] for item in allowed}
    categories = baseline.get('categories', {})
    environment = set(baseline.get('environment_categories', []))   # categories that depend on the machine (a tool too old), allowed on EVERY key
    outside, changed, seen, by_environment = [], [], set(), []
    for ident, reason in skips:
        seen.add(ident)
        if ident not in wanted and classify(reason, categories) in environment:
            by_environment.append((ident, reason))
        elif ident not in wanted:
            outside.append((ident, reason))
        elif classify(reason, categories) != wanted[ident]:
            changed.append((ident, reason, wanted[ident]))
    stale = sorted(set(wanted) - seen)
    if by_environment:
        lines.append(f'[info] {len(by_environment)} skip(s) of an environment category (allowed on every key):')
        lines.extend(f'  = {ident}  ({reason})' for ident, reason in by_environment)
    if outside:
        lines.append(f'[FAIL] {len(outside)} test(s) skipped outside the baseline:')
        lines.extend(f'  + {ident}  ({reason})' for ident, reason in outside)
    if changed:
        lines.append(f'[FAIL] {len(changed)} test(s) skipped for another reason than their category:')
        lines.extend(f'  ~ {ident}  ({reason}); baseline category: {category}' for ident, reason, category in changed)
    if stale and partial:
        lines.append(f'[info] partial run: {len(stale)} baseline entr{"y" if len(stale) == 1 else "ies"} not met (not listed)')
    elif stale:
        lines.append(f'[info] {len(stale)} baseline entr{"y" if len(stale) == 1 else "ies"} not skipped in this run '
                     '(fine for a partial run; otherwise tighten the baseline):')
        lines.extend(f'  - {ident}' for ident in stale)
    if outside or changed:
        return 1, lines
    lines.append('[ok] every skip is in the baseline')
    return 0, lines


def emit(text, baseline_path):
    skips, _ran, _summary = parse_skips(text)
    categories = {}
    if baseline_path and Path(baseline_path).is_file():
        try:
            categories = load_baseline(baseline_path).get('categories', {})
        except InputError:
            pass
    return json.dumps([{'id': ident, 'category': classify(reason, categories)} for ident, reason in sorted(set(skips))],
                      indent=1, ensure_ascii=False)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('log', nargs='?', default='-', help='file with `unittest -v` output, `-` = stdin')
    parser.add_argument('--baseline', default=str(DEFAULT_BASELINE))
    parser.add_argument('--system', help='baseline key part (linux, ubuntu-latest, windows-latest, macos-latest...); '
                                          'default from the platform')
    parser.add_argument('--mode', choices=('symlink', 'copy'), help='default: copy when SKILLSYNC_NO_SYMLINK is set')
    parser.add_argument('--partial', action='store_true', help='the log covers only some modules (CI shard or selected tier): '
                                                             'unmet baseline entries are only counted; a new skip still fails')
    parser.add_argument('--emit', action='store_true', help='print the baseline entries for this run and exit 0')
    args = parser.parse_args(argv)
    try:
        if args.log == '-':
            text = sys.stdin.buffer.read().decode('utf-8', 'replace')
        else:
            text = Path(args.log).read_bytes().decode('utf-8', 'replace')
    except OSError as error:
        print(f'[error] cannot read the input: {error}', file=sys.stderr)
        return 2
    if args.emit:
        print(emit(text, args.baseline))
        return 0
    key = f'{args.system or default_system()}/{args.mode or default_mode()}'
    try:
        code, lines = judge(text, load_baseline(args.baseline), key, args.partial)
    except InputError as error:
        print(f'[error] {error}', file=sys.stderr)
        return 2
    print('\n'.join(lines))
    return code


if __name__ == '__main__':
    sys.exit(main())
