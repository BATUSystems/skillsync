#!/usr/bin/env python3
"""Deterministic split of the unittest modules of `tests/test_skillsync*.py` into shards for the CI matrix.

    python scripts/ci_shards.py --shards 4 --index 0                 # modules of the first shard, one per line
    python scripts/ci_shards.py --shards 2 --index 1 --modules "tests.test_skillsync_a test_skillsync_b"
    python scripts/merge_modules.py ... --names | python scripts/ci_shards.py --shards 2 --index 0 --stdin
    python scripts/ci_shards.py --shards 4 --check                   # every module lands in exactly one shard (exit 1 when not)

Without `--modules`/`--stdin` the modules are the files `tests/test_skillsync*.py` of the checkout. Names are printed bare
(`test_skillsync_x`, a leading `tests.` is cut): CI puts `tests/` on PYTHONPATH, exactly as `unittest discover -s tests` does.
Assignment: the sorted names; with a durations file (`tests/ci-durations.json`, `{"test_skillsync_x": seconds}`, optional) the longest
module goes to the least loaded shard (modules missing from the file count as the mean of the known ones), without it round-robin.
The result depends only on the module set, the shard count and the durations file.
Exit codes: 0 = ok, 1 = `--check` found a module in no shard or in two, 2 = unusable input. Standard library only."""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DURATIONS = ROOT / 'tests' / 'ci-durations.json'


def bare(name):
    name = name.strip()
    return name[len('tests.'):] if name.startswith('tests.') else name


def discover(tests_dir):
    return sorted(path.stem for path in Path(tests_dir).glob('test_skillsync*.py'))


def load_durations(path):
    path = Path(path) if path else None
    if not path or not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        raise ValueError(f'durations file {path} is unreadable or not JSON: {error}')
    if not isinstance(data, dict) or not all(isinstance(v, (int, float)) and v >= 0 for v in data.values()):
        raise ValueError(f'durations file {path}: expected an object module -> seconds')
    return {bare(k): float(v) for k, v in data.items()}


def split(modules, shards, durations=None):
    """List of `shards` lists; every module of the (deduplicated) input in exactly one of them, each list sorted."""
    if shards < 1:
        raise ValueError('--shards must be at least 1')
    names = sorted({bare(name) for name in modules if name.strip()})
    result = [[] for _ in range(shards)]
    if not durations:
        for position, name in enumerate(names):
            result[position % shards].append(name)
        return result
    known = [durations[name] for name in names if name in durations]
    mean = sum(known) / len(known) if known else 1.0
    load = [0.0] * shards
    for name in sorted(names, key=lambda item: (-durations.get(item, mean), item)):
        target = min(range(shards), key=lambda index: (load[index], index))
        result[target].append(name)
        load[target] += durations.get(name, mean)
    return [sorted(part) for part in result]


def main(argv=None):
    parser = argparse.ArgumentParser(description='Deterministic shards of the unittest modules.')
    parser.add_argument('--shards', type=int, required=True)
    parser.add_argument('--index', type=int, help='0-based shard to print')
    parser.add_argument('--modules', help='space or newline separated module names instead of the files in tests/')
    parser.add_argument('--stdin', action='store_true', help='read the module names from stdin')
    parser.add_argument('--tests-dir', default=str(ROOT / 'tests'))
    parser.add_argument('--durations', default=str(DEFAULT_DURATIONS))
    parser.add_argument('--check', action='store_true', help='verify the partition instead of printing a shard')
    args = parser.parse_args(argv)
    if args.modules is not None:
        modules = args.modules.split()
    elif args.stdin:
        modules = sys.stdin.read().split()
    else:
        modules = discover(args.tests_dir)
    try:
        parts = split(modules, args.shards, load_durations(args.durations))
    except ValueError as error:
        print(f'ci_shards: {error}', file=sys.stderr)
        return 2
    if args.check:
        flat = [name for part in parts for name in part]
        expected = sorted({bare(name) for name in modules if name.strip()})
        ok = sorted(flat) == expected and len(flat) == len(set(flat))
        print(f'{len(expected)} modules, shards: {[len(part) for part in parts]}, partition {"ok" if ok else "BROKEN"}')
        return 0 if ok else 1
    if args.index is None or not 0 <= args.index < args.shards:
        print('ci_shards: --index must be in 0..shards-1', file=sys.stderr)
        return 2
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(newline='\n')   # on Windows a CRLF would stay inside the names in bash
    print('\n'.join(parts[args.index]))
    return 0


if __name__ == '__main__':
    sys.exit(main())
