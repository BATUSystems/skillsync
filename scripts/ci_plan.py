#!/usr/bin/env python3
"""Which tier of the test job CI runs, the matrix for it and (for the reduced tiers) the test modules.

    python scripts/ci_plan.py --event pull_request --head-ref feat/x --base <sha> --head HEAD [--labels a,b] [--github-output FILE]
    python scripts/ci_plan.py --event push --head-ref main --base "" --head HEAD
    python scripts/ci_plan.py --event pull_request --head-ref feat/x --changed docs/cli.md --changed README.md   # dry run, no git

Tiers (the first that applies wins):
  full      every module on the full matrix (13 cells, each split into SHARDS_BY_OS shards): push, schedule, workflow_dispatch;
  release   every module on the release matrix (6 cells: Ubuntu 3.11 and 3.14 in both modes, macOS 3.13 copy, Windows 3.13 copy):
            a pull request from a `release/*` branch or with the label `ci:full`, or a change of the generator/link core
            (ARTEFACT_CORE), of `.github/workflows/`, `tests/skip-baseline.json`, `tests/ci-durations.json`, `tests/runtime-map.json`
            (it narrows the selection), `scripts/merge_modules.py`,
            `scripts/ci_*.py` (the selection, the split or the runner itself), `pyproject.toml`; an unknown base (no diff) as well. The whole suite,
            but fewer cells: the free plan runs about 20 jobs at once, macOS about 5 (see SHARDS_BY_OS);
  docs      a change of only `*.md` files at the root and under `docs/` (not `docs/examples/`, not other file types): the guard set of
            `merge_modules.py`, both front matter tests and the tests that name a changed document, or its directory (`docs/lessons`), in a string,
            on ubuntu 3.11 (one cell); `library/**/*.md` is NOT docs (tests read skill texts literally and `link` generates artefacts from them);
  selected  a pull request whose every path is in SELECTED_PATHS (`skillsync_workflow/**/*.py`, `scripts/**/*.py`, `tests/**`, `docs/**/*.md`,
            root `*.md`): `merge_modules.select` (the guards included) plus the tests that name a changed Markdown file, on the reduced matrix; more
            than SELECTED_SPLIT modules use 2 shards. Any other path (package data, `library/`, `layers/`, the launchers, shell scripts,
            non-Markdown files under `docs/`) forces `release`: `merge_modules` selects tests for some of them, for a merge, but CI does not
            narrow on that selection.
The set of the reduced tiers is a floor (see merge_modules.py); the full tier (after the merge and nightly) is the net before every release.
The map of loaded modules narrows only for the systems in its `systems`: in the `selected` tier such a cell carries `narrow: true` and runs
`modulesNarrowed`, every other cell runs `modules` (the selection without narrowing); the shards of a cell follow its own list.
A cell carries `informational` (see `informational`): the job of ci.yml reads continue-on-error from it, so the plan is the one source of what blocks.
Output: JSON {tier, reason, matrix: {include: [{os, python, mode, index, shards, label, informational, narrow?}]}, modules: [...], modulesNarrowed: [...]};
`--github-output FILE` appends `tier`, `reason`, `matrix`, `modules` (space separated, empty = discover everything) and `modules_narrowed`
(empty = no cell is narrowed) for GitHub Actions.
Exit codes: 0 = planned, 2 = unusable input. Standard library only."""
import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
import merge_modules  # noqa: E402

# Shards per system. The runner pool of a free organization is about 20 concurrent jobs, macOS about 5. Job time ~ suite time / shards + about 8 minutes
# of setup; suite times of one cell: Ubuntu 60-80, macOS 80-90, Windows 120-150 minutes. Ubuntu has the slots, so 4 shards (about 25 min); Windows 3
# (about 50 min, ends with the macOS jobs); macOS 3: the release and selected tiers have ONE macOS cell (CORE-2110-CI-MAC), so its 5 slots are no longer the
# bottleneck and three shards of ~110 minutes of tests (measured on the release 2.10.0: 43-66 min per job of 2 shards) take about 45-55 minutes; the full
# tier has TWO macOS cells (FULL_MACOS_CELLS): 6 test jobs and `install-smoke` for the 5 slots, so two jobs wait for the first ones to end. GitHub cancels a job
# that gets no runner (seen after 15 and 28 minutes in run 52607569329, the 15 also with one macOS job in the repository, and after 61 and 64 minutes in run
# 52705460021), so fewer jobs only lower that risk. A cancelled `test` job fails the aggregate job `tests`: do not add macOS cells or shards here without
# counting the jobs.
SHARDS_BY_OS = {'ubuntu-latest': 4, 'windows-latest': 3, 'macos-latest': 3}
SELECTED_SPLIT = 120
FULL_EVENTS = ('push', 'schedule', 'workflow_dispatch')
FULL_LABEL = 'ci:full'
FULL_BRANCH_PREFIX = 'release/'
# generator and link core: a change there can break anything, so it gets the whole suite (ARTEFACT_SOURCES of merge_modules, narrowed to the core)
ARTEFACT_CORE = ('skillsync_workflow/cli.py', 'skillsync_workflow/layers.py', 'skillsync_workflow/guardhook.py', 'skillsync_workflow/machine_config.py',
                 'skillsync_workflow/locks.py', 'skillsync_workflow/project_context.py', 'skillsync_workflow/projectcfg.py',
                 'skillsync_workflow/hooksync.py', 'library/hooks/')
FULL_PATHS = ARTEFACT_CORE + ('.github/workflows/', 'tests/skip-baseline.json', 'tests/ci-durations.json', merge_modules.MAP_PATH, 'scripts/merge_modules.py',
                              'scripts/ci_plan.py', 'scripts/ci_shards.py', 'scripts/ci_run_modules.py', 'pyproject.toml')
SYSTEMS = ('ubuntu-latest', 'windows-latest', 'macos-latest')
PYTHONS = ('3.11', '3.12', '3.13', '3.14')
MODES = ('symlink', 'copy')
# The reduced matrix of the selected tier: both link modes on Ubuntu (3.11 symlink, 3.12 copy: blocking; the informational 3.14 is not used for the copy mode),
# macOS and Windows once each, the same cells as the release tier (macOS blocks, Windows is informational).
BLOCKING_MACOS = ('macos-latest', '3.13', 'copy')
SELECTED_CELLS = (('ubuntu-latest', '3.11', 'symlink'), ('ubuntu-latest', '3.12', 'copy'), BLOCKING_MACOS, ('windows-latest', '3.13', 'copy'))
DOCS_CELLS = (('ubuntu-latest', '3.11', 'symlink'),)
# The macOS cells of the full tier (CORE-2130-CI-MACOS): both link modes, one of them informational. The suite runs on macOS with Python 3.11
# only in the local full runs before READY (both modes); 3.12 copy and 3.13 symlink run nowhere.
FULL_MACOS_CELLS = (BLOCKING_MACOS, ('macos-latest', '3.12', 'symlink'))
# A path outside these forces `release`. merge_modules selects tests for some of them too (data of the package, files that tests name), but that
# selection is for a merge; CI does not narrow on it.
SELECTED_PATHS = re.compile(r'^(?:skillsync_workflow/.+\.py|scripts/.+\.py|tests/.+|docs/.+\.md|[^/]+\.md)$')
# docs tier: Markdown at the root and under docs/, except docs/examples/ (a test layer that tests walk by directory).
DOC_FILE = re.compile(r'^(?:[^/]+\.md|docs/(?!examples/).+\.md)$')
FRONTMATTER_TESTS = ('test_skillsync_lessons_frontmatter', 'test_skillsync_domain_frontmatter')


def full_cells():
    """The 13 combinations of the full matrix: every one of Ubuntu, Windows only in copy mode and not on 3.14, macOS only FULL_MACOS_CELLS."""
    return [(system, python, mode) for system in SYSTEMS for python in PYTHONS for mode in MODES
            if not (system == 'windows-latest' and (mode == 'symlink' or python == '3.14'))
            and not (system == 'macos-latest' and (system, python, mode) not in FULL_MACOS_CELLS)]


def release_cells():
    """The release matrix (CORE-2110-CI-MAC): Ubuntu 3.11 and 3.14 in both modes (4 cells), ONE macOS cell (3.13 copy, blocking) and ONE Windows cell (3.13 copy,
    informational). The full tier adds Ubuntu 3.12 and 3.13 in both modes, macOS 3.12 symlink and Windows 3.11 and 3.12; the local full runs before READY cover macOS 3.11 in both modes and Windows."""
    return [cell for cell in full_cells() if cell[0] == 'ubuntu-latest' and cell[1] in ('3.11', '3.14') or cell in (BLOCKING_MACOS, ('windows-latest', '3.13', 'copy'))]


def informational(cell):
    """A cell that does not block (continue-on-error): every Windows cell, Python 3.14 and every macOS cell but the one of BLOCKING_MACOS."""
    system, python, _ = cell
    return system == 'windows-latest' or python == '3.14' or (system == 'macos-latest' and cell != BLOCKING_MACOS)


# The name a cell's system has in the `systems` of the map of loaded modules (merge_modules.system_name).
MAP_SYSTEMS = {'ubuntu-latest': 'linux', 'windows-latest': 'windows', 'macos-latest': 'darwin'}


def selected_matrix(full, narrowed, mapped):
    """The cells of the `selected` tier: a cell whose system the map was recorded on runs the narrowed list (`narrow` in the cell), any other
    runs the full one; the shards of a cell follow the size of its list."""
    include = []
    for cell in SELECTED_CELLS:
        narrow = narrowed != full and MAP_SYSTEMS[cell[0]] in mapped
        entries = matrix_of([cell], 2 if len(narrowed if narrow else full) > SELECTED_SPLIT else 1)['include']
        include.extend(dict(entry, narrow=True) if narrow else entry for entry in entries)
    return {'include': include}


def matrix_of(cells, shards=None):
    """`shards`: a number for every cell, or None = SHARDS_BY_OS."""
    include = []
    for system, python, mode in cells:
        count = shards or SHARDS_BY_OS[system]
        include.extend({'os': system, 'python': python, 'mode': mode, 'index': index, 'shards': count, 'label': f'{index + 1}/{count}',
                        'informational': informational((system, python, mode))} for index in range(count))
    return {'include': include}


def decide(event, head_ref, labels, changed):
    """`(tier, reason)`; `changed` = list of changed paths or None when the diff is unknown."""
    if event in FULL_EVENTS:
        return 'full', f'event {event}'
    if head_ref.startswith(FULL_BRANCH_PREFIX):
        return 'release', f'branch {head_ref} (release/*)'
    if FULL_LABEL in labels:
        return 'release', f'label {FULL_LABEL}'
    if changed is None:
        return 'release', 'the diff is unknown'
    if not changed:
        return 'release', 'empty diff'
    for path in changed:
        if path.startswith(FULL_PATHS):
            return 'release', f'{path} is generator/link core, CI or selection machinery'
    outside = next((path for path in changed if not SELECTED_PATHS.match(path)), None)
    if outside is not None:
        return 'release', f'{outside} is not analysed by the module selection'
    if all(DOC_FILE.match(path) for path in changed):
        return 'docs', f'only documents changed ({len(changed)} files)'
    return 'selected', f'{len(changed)} changed files'


def one_line(text, limit=200):
    """A reason is printed into a GitHub output file: one line, no control characters."""
    return ''.join(ch if ch.isprintable() else ' ' for ch in text.replace('\r', ' ').replace('\n', ' '))[:limit]


def referencing_tests(repo, changed):
    """Test modules that read a changed Markdown file: their text names its path, its file name as a whole quoted string, or (for a file in a
    subdirectory such as `docs/lessons/x.md`) the directory by path or as a quoted name (tests iterate `LESSONS.glob('*.md')`); plus both front matter tests."""
    paths = sorted(path for path in set(changed) if path.endswith('.md'))
    if not paths:
        return set()
    names = {Path(path).name for path in paths}
    for path in paths:
        parent = Path(path).parent
        if parent.parts and parent.parts != ('docs',) and parent != Path('.'):
            names.add(parent.name)
    directories = {Path(path).parent.as_posix() for path in paths if Path(path).parent.parts not in ((), ('docs',))}
    quoted = [re.compile('[\'"]' + re.escape(name) + '[\'"]') for name in sorted(names)]
    found = set(FRONTMATTER_TESTS)
    for file in sorted((Path(repo) / 'tests').glob('test_skillsync*.py')):
        text = file.read_text(encoding='utf-8', errors='replace')
        if any(path in text for path in paths) or any(directory in text for directory in directories) or any(pattern.search(text) for pattern in quoted):
            found.add(file.stem)
    return found


def plan(event, head_ref, labels, base, head, repo, changed_override=None):
    changed = None
    if changed_override is not None:
        changed = list(changed_override)
    elif event == 'pull_request' and base:
        try:
            changed = sorted(merge_modules.changed_files(repo, base, head))
        except merge_modules.GitError:
            changed = None
    tier, reason = decide(event, head_ref, labels, changed)
    reason = one_line(reason)
    if tier in ('full', 'release'):
        cells = full_cells() if tier == 'full' else release_cells()
        return {'tier': tier, 'reason': reason, 'matrix': matrix_of(cells), 'modules': [], 'modulesNarrowed': []}
    mapped, dropped = [], set()
    if changed_override is None:
        data, _ = merge_modules.load_map(repo)
        mapped = [name for name in MAP_SYSTEMS.values() if data is not None and name in data['systems']]
        try:
            selection = merge_modules.select(repo, base, head, system=mapped[0] if mapped else None)
        except merge_modules.GitError as error:   # the analysis failed: do not guess, run everything
            return {'tier': 'release', 'reason': one_line(f'the module selection failed: {error}'), 'matrix': matrix_of(release_cells()), 'modules': [],
                    'modulesNarrowed': []}
        modules = {item['module'].removeprefix('tests.') for item in selection['modules']}
        dropped = {item['module'].removeprefix('tests.') for item in selection['narrowed'] if item['dropped']} if mapped else set()
    else:
        modules = {name.removeprefix('tests.') for name in merge_modules.GUARDS}
    referenced = referencing_tests(repo, changed)
    narrowed = sorted(modules | referenced)
    full = sorted(modules | dropped | referenced)   # what a system outside the map runs: the selection without narrowing
    if tier == 'docs':
        return {'tier': tier, 'reason': reason, 'matrix': matrix_of(DOCS_CELLS, 1), 'modules': full, 'modulesNarrowed': []}
    return {'tier': tier, 'reason': reason, 'matrix': selected_matrix(full, narrowed, mapped), 'modules': full,
            'modulesNarrowed': narrowed if narrowed != full else []}


def main(argv=None):
    parser = argparse.ArgumentParser(description='Tier, matrix and test modules of the CI test job.')
    parser.add_argument('--event', required=True)
    parser.add_argument('--head-ref', default='')
    parser.add_argument('--labels', default='', help='comma separated pull request labels')
    parser.add_argument('--base', default='')
    parser.add_argument('--head', default='HEAD')
    parser.add_argument('--repo', default=str(ROOT))
    parser.add_argument('--changed', action='append', help='dry run: a changed path (repeatable); skips git and the module analysis')
    parser.add_argument('--github-output', help='file of GitHub Actions step outputs to append to')
    args = parser.parse_args(argv)
    labels = {label.strip() for label in args.labels.split(',') if label.strip()}
    try:
        result = plan(args.event, args.head_ref, labels, args.base, args.head, args.repo, args.changed)
    except merge_modules.GitError as error:
        print(f'ci_plan: {error}', file=sys.stderr)
        return 2
    print(json.dumps(result, indent=1))
    if args.github_output:
        with open(args.github_output, 'a', encoding='utf-8', newline='\n') as handle:
            handle.write(f"tier={result['tier']}\nreason={result['reason']}\n")
            handle.write(f"matrix={json.dumps(result['matrix'], separators=(',', ':'))}\n")
            handle.write(f"modules={' '.join(result['modules'])}\n")
            handle.write(f"modules_narrowed={' '.join(result['modulesNarrowed'])}\n")
    return 0


if __name__ == '__main__':
    sys.exit(main())
