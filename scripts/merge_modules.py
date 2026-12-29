#!/usr/bin/env python3
"""Which test modules must run when merging `<base>..<head>`: a set computed from the diff, with a reason for every module.

    python scripts/merge_modules.py --base release/1.8.0 --head fix/x            # one module per line + reason
    python scripts/merge_modules.py --base 6b6f8df --head HEAD --json            # machine-readable
    python scripts/merge_modules.py --base 6b6f8df --head HEAD --system windows   # selection for another system than this one
    python scripts/merge_modules.py --base 6b6f8df --head HEAD --no-map          # without the map: tests/runtime-map.json neither narrows nor widens
    python -m unittest $(python scripts/merge_modules.py --base B --head H --names)

Rules (a module is selected when at least one holds; every hit is listed as its reason):
  changed      the test file itself is added or modified;
  import       the test imports (statically, `import`/`from`, absolute or relative, also inside functions) a changed module
               of the product (`skillsync_workflow`), of `scripts/` or a changed helper in `tests/`, directly or through
               other modules (reverse closure over the import graph); a bare `import x` resolves to `tests/…/x.py` and to `scripts/x.py`
               (both when both exist); `importlib.import_module('.x', __package__)` written with a literal
               name counts as an import (the standalone prototype server loads its siblings so). This rule alone is narrowed by the map of loaded
               modules, see "Narrowing" below;
  path         a string in the test names a changed file (`skillsync_workflow/status.py`, or `status.py` next to
               `skillsync_workflow`, or `scripts/x.py`) - for tests that run the code through a subprocess. For a file that is not code of the
               product, of `scripts/` or of `tests/` (installers, wrappers, `.github/`, the library; not Markdown, not `docs/`) the strings of the
               test and of its helpers must name it strictly: its whole path with a `/`, or - only for a name with an extension or a hyphen - the
               name together with the nearest folder that is not generic (GENERIC_FOLDERS), or a name that no other file of the repository outside
               `tests/` and `docs/` has;
  data         a file of the package that is not Python (catalogs, pattern tables, templates) is added, modified or deleted: the tests that
               import - themselves or through a helper of `tests/`, with no transitive closure - a module of the product or of `scripts/` whose
               strings name the file (its name, an f-string of its name, its data folder such as `i18n`), and the tests that name the file or
               that folder;
  literal      a string literal on an added or removed line of a changed product file (messages: at least 12 characters and
               a space, so identifiers, paths and module prefixes do not count; f-string placeholders are cut out) occurs in a string of the test (either contains the
               other) or in a fixture the test reads; the lines of a changed data file of the package (see `data`) count like those of Python - quoted strings only, so unquoted YAML values, plain
               word lists and Markdown headings give nothing;
  version      `skillsync_workflow/__init__.py` changed only on `__version__` lines (a version bump): it does NOT start the `import` rule (every importer
               of the package, about 270 modules, would run); the tests that mention `__version__` are selected instead. Any other change of the file works as before;
  fixture      a changed non-Python file under `tests/` (fixtures) is named by a string in the test (basename, the last two path components
               such as `docs/releases.md`, stem prefix
               such as `expected`, or its directory unless the directory name is generic: GENERIC_DIRS);
  expected     any file of `skillsync_workflow/` changed and the test reads `expected*` fixtures (their content mirrors the product output);
  unparsable   the test file does not parse - selected for safety;
  artefact     a file that feeds the artefacts `skillsync link` generates changed (ARTEFACT_SOURCES: the generator `cli.py`/`layers.py`/`guardhook.py`, the modules
               on the path of `link` (`machine_config`, `locks`, `project_context`, `projectcfg`, `hooksync`) and the helpers it uses for file bytes and the task command, the library hooks, instructions, skills, agents): the tests that run `link` through
               a subprocess and compare its output (ARTEFACT_TESTS: a baseline, tracked links) name no product file, so no other rule sees them;
  engine       the engine of the prototypes or its copy in the fixtures changed (ENGINE_SOURCES): the test that compares the copy with the library source
               (ENGINE_TESTS); it only compares when `SKILLSYNC_PROTOTYPE_ENGINE_V2_SOURCE` is set, so selecting it without the variable prints a warning on stderr;
  skills       a file of a library skill or of its translation changed (SKILL_SOURCES): the tests that scan every skill, some with closed lists of names
               (SKILL_TESTS), name no changed file, so no other rule sees them;
  budget       a skill, a role or the `layer.yaml` of a layer of this repository changed or was deleted (BUDGET_SOURCES): the test that checks the size
               of the skills and roles of the layer against the ratchets of its `layer.yaml` (BUDGET_TESTS) names no changed file, so no other rule sees it;
  sources      a module of the product (`skillsync_workflow`) is changed or deleted (not just its `__version__`) and the test, or a helper of it in `tests/`
               (not one reached through another test module), names the package directory and lists or parses files (the same test as the
               `reads-sources` keep reason below): such a test scans the text of every module, so no change of the product is out of its reach;
  guard        the fixed guard set (GUARDS below), always;
  loads        a test that no other rule selected, whose entry in `tests/runtime-map.json` (`loads`, with the parent packages) holds a changed or deleted
               module of `skillsync_workflow`: it may run the product only through a subprocess, see "Widening" below.
Narrowing: a module whose only rule is `import` is dropped when `tests/runtime-map.json` (written by `scripts/record_loads.py merge` from real runs)
shows that it loads no changed or deleted module of `skillsync_workflow`: neither in its recorded `loads`, nor through import edges that are not among
the recorded `edges` (a new edge of a loaded module, then everything behind its target). The edges are the static imports and the calls of
`import_module` / `lazy_module` whose name is written in the call (literals, `__name__`, `__package__`); these calls only count here, not in the
`import` rule. Missing or doubtful data keeps the module. `--json` lists
every such module in `narrowed` as `{module, dropped, why}`; the first code that holds wins:
  no-map          there is no map, or `--no-map` was given (the way back to the selection without a map: nothing is dropped and nothing added);
  map-changed     the map itself is added, modified or deleted in the range;
  unreadable-map  the map is not readable JSON of the expected shape;
  version         its `version` is not the number this script reads;
  system-not-mapped
                  the system of the run (`--system`, default: this one) is not among the `systems` the map was recorded on: what a
                  module loads differs between systems, so nothing is dropped;
  init-changed    `skillsync_workflow/__init__.py` changed beyond `__version__`;
  no-entry        the map has no entry for the test;
  empty-entry     the entry has no usable `loads`;
  deleted-import  something the test reaches imports a deleted module;
  outside-product the test reaches a changed file outside `skillsync_workflow` (a helper, another test module, a script, also by a bare name), a
                  string of the test or of its helpers holds the file name of a changed `.py` under `tests/` or `scripts/`, or it reaches a script
                  whose imports lead to a changed module (the map holds nothing about the imports of scripts);
  test-changed    the test file differs from the recorded one;
  helper-changed  a helper in `tests/` differs from the recorded one or is not recorded; for an imported test module, its own entry holds the hash;
  reads-sources   the test or a helper of it in `tests/` (not one reached through another test module) names the package directory
                  (`skillsync_workflow`, `.../skillsync_workflow/*.py`, `skillsync_workflow.__file__`) and lists or parses files (SOURCE_READERS,
                  `ast.parse`, `tokenize`): a test that reads the sources fails without loading them;
  loads-changed   a changed or deleted module is loaded, may be loaded through a new edge, is not among the recorded `edges` (new or moved since
                  the recording: then nothing is narrowed), or a module on the way does not parse;
  not-loaded      none of the above: dropped.
Hashes are SHA-256 of the content with CRLF read as LF. The map sees only what the recording ran: a loaded module that now calls an import it already
had (but did not run then) adds no edge; the full tier is the net for that.
Widening (the `loads` rule): applied after the narrowing, only adds. It takes the recorded `loads` alone (no new edges), on every system, also when the
map changed in the range or the test changed since the recording; a version bump of the package changes no module here. A name recorded before a
module moved to a subpackage (MOVED_TO, MOVED_PACKAGES) counts as the recorded name and as the name there; the former module `dashboard`
(now the package of the same name) counts as `dashboard.core` too (BECAME_PACKAGE). A module that the narrowing
dropped is not added again, a deleted test is not selected, an entry or an item of the wrong type is passed over. `--json` says in `widening`:
`applied`, `off` (`--no-map`, or `select(widen=False)`) or why the map cannot be used: `no-map`, `unreadable-map`, `version`.
The analysis reads the working tree, so the checkout must be `--head` (otherwise exit 2); the diff is `base...head` (from the merge base).
Deleted or renamed product modules select the tests that import or name them. Limits: other dynamic imports (a name or package from a variable, an absolute name) and commands named only by a string
(`skillsync status`) are not seen except through the `path`, `literal`, `expected` and `loads` rules; a data file read only through another
module than its readers, and a file named by a word without extension or hyphen at the root (`skillsync`), select nothing by `data` and `path`;
a deleted test is never selected. The set is a floor for the merge run, not a replacement for
the full suite before a release.

Owner scope (`--scope owner`; the default `--scope merge` is everything above): the tests that own the change, for a step of a plan
(`workflow.testing.selector` of `skillsync smart-test`/`test-run --selected`):

    python scripts/merge_modules.py --scope owner --worktree --base 6b6f8df --files-from changed.txt --json
    python scripts/merge_modules.py --scope owner --worktree --json          # the local changes: unstaged, staged, untracked

It keeps `changed`, `guard`, `path`, `literal`, `data`, `fixture`, `artefact`, `skills`, `budget`, `engine`, `version` and `unparsable`, leaves out the
transitive `import`, `expected`, `sources` and `loads` (the map neither narrows nor widens), and adds:
  direct       the test, or a helper of `tests/` the test imports itself, imports a changed or deleted module of the product, of `scripts/` or of
               `tests/` itself: no transitive closure, no parents of a package (`import a.b` does not depend on `a/__init__`); a call of
               `import_module` / `lazy_module` whose name is written in it is such an import (also in a command module, see `command`);
  dynamic      the test, or a helper of `tests/` it imports itself, calls `import_module` / `lazy_module` with a computed name, and a module other
               than a test module changed or was deleted: the name may be that module;
  command      the item after the launcher (a name of WRAPPER_NAMES such as `CLI` or `x.CLI`, a name the file assigns `<path> / 'skillsync'` or imports
               from a file of the suite that assigns it, an expression `<path> / 'skillsync'`, `str(…)` of any of them, the string `'skillsync'`)
               in a list or tuple literal, or the first item
               of the list given to `run_cli`/`skillsync_cli` (`tests/cli_inprocess.py`), in the test or a helper it imports itself, is a command
               whose module (`COMMAND_MODULES` of `skillsync_workflow/__init__.py` of the analysed repository, read statically) changed or
               imports a changed module itself. A command word elsewhere (a dictionary key) counts for nothing; a launcher followed by `*args`
               names no command.
The result is uncertain (`uncertain: true`: the caller runs the whole suite) when a changed path is in UNCERTAIN_PATHS (the release paths of
`ci_plan.FULL_PATHS` without `tests/skip-baseline.json`), outside CERTAIN_PATH, a deleted or renamed `.py` of the product, a change of
`skillsync_workflow/__init__.py` beyond `__version__`, a changed product file that does not parse, a selected test module not directly under
`tests/`, or an `__init__.py` of the package from which no command table can be read; `uncertainty` lists why. With `--names` an uncertain
selection prints nothing and exits 2 (a bare list cannot say that it is not enough). `--worktree` diffs from `--base` to the working tree (without `--base`: the local changes); untracked
files that git does not ignore count as added whole (also for `literal`); `--head` is optional and need not be the checkout. `--files-from`
adds the listed paths to the diff (normalised: `a//b` and `a/./b` are `a/b`; a path outside the repository or with `..` exits 2). `--json` prints `{"status": "PASS", "modules": [{"name": "tests.test_x", "reasons": [...]}],
"uncertain": false, "uncertainty": [], ...}`.
Exit codes: 0 = computed, 2 = unusable input (no git, unknown revision, an unreadable or invalid `--files-from`) or `--scope owner --names`
on an uncertain selection. Standard library only."""
import argparse
import ast
import hashlib
import json
import os
import posixpath
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

GUARDS = ('test_skillsync_repo_hygiene', 'test_skillsync_packaging', 'test_skillsync_check_skips',
          'test_skillsync_dashboard_contract', 'test_skillsync_line_ends', 'test_skillsync_line_ends_rest',
          'test_skillsync_line_ends_checkers', 'test_skillsync_measurements', 'test_skillsync_ci_workflows',
          'test_skillsync_duplicate_defs', 'test_skillsync_no_silent_return',
          # reads every source file of the product and the hooks without importing most of them: no other rule selects it
          'test_skillsync_language_guard',
          # scans every Python source for an import of the optional native module: no other rule selects it for most of them
          'test_skillsync_native_scaffold',
          # the package map must name every module of the product: a change that only adds a module selects it by no other rule
          'test_skillsync_import_graph',
          # `route` of each package's sample module: a code change that moves or removes a sample selects it by no other rule
          'test_skillsync_package_knowledge')
# Sources of the generated `link` artefacts and the tests that run `link` through a subprocess and compare its output (a baseline, tracked links):
# they name no product file, so the import/path/literal rules see them only by accident.
ARTEFACT_SOURCES = ('skillsync_workflow/cli.py', 'skillsync_workflow/layers.py', 'skillsync_workflow/guardhook.py', 'skillsync_workflow/common.py',
                    'skillsync_workflow/selfcmd.py', 'skillsync_workflow/fsutil.py', 'skillsync_workflow/pathfmt.py', 'skillsync_workflow/machine_config.py',
                    'skillsync_workflow/locks.py', 'skillsync_workflow/project_context.py', 'skillsync_workflow/projectcfg.py', 'skillsync_workflow/hooksync.py', 'library/hooks/',
                    'library/instructions/', 'library/skills/', 'library/agents/')
ARTEFACT_TESTS = ('test_skillsync_layers_equivalence', 'test_skillsync_worktree_links')
# The engine of the prototypes: its copy in the fixtures must equal the library source, and the freshness test compares them only when it is told where the source is.
ENGINE_SOURCES = ('library/skills/prototype/assets/repo/prototype.js', 'tests/fixtures/prototype/engine-v2/')
ENGINE_TESTS = ('test_skillsync_prototype_engine',)
ENGINE_ENV = 'SKILLSYNC_PROTOTYPE_ENGINE_V2_SOURCE'
# Tests that scan every skill of the library: they name no changed skill, so no other rule sees them.
SKILL_SOURCES = ('library/skills/', 'layers/core-en/skills/')
SKILL_TESTS = ('test_skillsync_skill_argument_hint', 'test_skillsync_skill_frontmatter', 'test_skillsync_core_en')
# The size budget of the layers of this repository (`layers.budget_findings`): the skills and roles of a layer against the ratchets of its `layer.yaml`
# (a grown file, a ratchet no longer needed, a new file above the limit).
BUDGET_SOURCES = ('library/skills/', 'library/agents/', 'library/layer.yaml', 'layers/core-en/skills/', 'layers/core-en/agents/', 'layers/core-en/layer.yaml')
BUDGET_TESTS = ('test_skillsync_library_budget',)
PACKAGE = 'skillsync_workflow'
PRODUCT_DIRS = (PACKAGE, 'scripts', 'tests')
TEST_PREFIX = 'test_skillsync'
# The map of loaded modules, its format version (written by record_loads.py) and the shape of a module name in it.
MAP_PATH = 'tests/runtime-map.json'
MAP_VERSION = 1
SYSTEMS = ('linux', 'windows', 'darwin')
MAP_NAME = re.compile(PACKAGE + r'(\.[A-Za-z_][A-Za-z0-9_]*)*')
# A test reads the sources of the product when one file of it names the package directory and lists or parses files.
SOURCE_STRING = re.compile(r'(.*/)?' + PACKAGE + r'(/[^\s]*[*][^\s]*|/)?', re.DOTALL)
SOURCE_READERS = ('glob', 'rglob', 'iterdir', 'listdir', 'scandir', 'walk', 'iter_modules', 'walk_packages', 'getsource')
DYNAMIC_LOADERS = ('import_module', 'lazy_module')
# The modules that moved from the package to a subpackage, for maps recorded before a move: old last component -> new name below the package,
# equal to `_MOVED_TO` and `_MOVED_PACKAGES` of `skillsync_workflow/__init__.py` (a test keeps them so); a name in MOVED_PACKAGES covers everything
# below it.
MOVED_TO = {'test_run': 'testing.test_run', 'test_gate': 'testing.test_gate', 'test_events': 'testing.test_events',
            'test_reports': 'testing.test_reports', 'test_adapters': 'testing.test_adapters',
            'attribution': 'security.attribution', 'leakguard': 'security.leakguard', 'winacl': 'security.winacl',
            'dashboard_agents': 'dashboard.agents', 'dashboard_attach': 'dashboard.attach', 'dashboard_detach': 'dashboard.detach',
            'dashboard_estimates': 'dashboard.estimates', 'dashboard_forecast': 'dashboard.forecast', 'dashboard_http': 'dashboard.http',
            'dashboard_ports': 'dashboard.ports', 'dashboard_sessions': 'dashboard.sessions', 'dashboard_tests': 'dashboard.tests',
            'dashboard_token': 'dashboard.token', 'identity': 'dashboard.identity', 'servers': 'dashboard.servers'}
MOVED_PACKAGES = ('test_adapters',)
# A module that became a package of the same name (2.11.0): in a map recorded before, its name means the module that now holds its code.
# The package has no alias of it (an alias would replace the package), so this is a table of the maps only.
BECAME_PACKAGE = {'dashboard': 'dashboard.core'}
VERSION_FILE = 'skillsync_workflow/__init__.py'
VERSION_LINE = re.compile(r'^\s*__version__\s*=')
# Directory names so common in test strings that naming them selects half of the suite (a new `.../docs/releases.md` fixture must not select every test that says "docs").
GENERIC_DIRS = ('tests', 'fixtures', 'fixture', 'data', 'docs', 'expected', 'library', 'scripts', 'assets')
MIN_LITERAL = 12
# directories that say nothing about which file of that name is meant
GENERIC_FOLDERS = GENERIC_DIRS + (PACKAGE, 'repo', 'hooks', 'references', 'workflow', 'workflows', '.github')
# the suffixes of data files that a name written as an f-string may end with
# what may not follow a name or a path that a string names: more of a word, or a further extension (a full stop of a sentence may)
NAME_END = r'(?![\w-]|\.\w)'
DATA_SUFFIX = re.compile(r'\.(json|md|ya?ml|txt)$')
STRING = re.compile(r"""(?P<q>'|")(?P<s>(?:\\.|(?!(?P=q)).)*)(?P=q)""")
PLACEHOLDER = re.compile(r'\{[^{}]*\}')
# The owner scope. A change of one of these paths forces the release tier in CI: the owner selection is uncertain. A copy of `ci_plan.FULL_PATHS`
# without `tests/skip-baseline.json` (only the guard of skips reads it, and that one is in GUARDS); ci_plan imports this script, so the list
# cannot be imported from there, and a test keeps both equal.
UNCERTAIN_PATHS = ('skillsync_workflow/cli.py', 'skillsync_workflow/layers.py', 'skillsync_workflow/guardhook.py', 'skillsync_workflow/machine_config.py',
                   'skillsync_workflow/locks.py', 'skillsync_workflow/project_context.py', 'skillsync_workflow/projectcfg.py', 'skillsync_workflow/hooksync.py', 'library/hooks/',
                   '.github/workflows/', 'tests/ci-durations.json', MAP_PATH, 'scripts/merge_modules.py',
                   'scripts/ci_plan.py', 'scripts/ci_shards.py', 'scripts/ci_run_modules.py', 'pyproject.toml')
# The paths the owner scope can analyse; a change of any other path (the launchers, other files at the root) is uncertain.
CERTAIN_PATH = re.compile(r'^(?:(?:' + PACKAGE + r'|scripts|tests|docs|library|layers)/.+|[^/]+\.md)$')
# The command rule: the wrapper an argv literal runs, and the helpers of `tests/cli_inprocess.py` that run a command in the process.
# names the suite gives the launcher (`CLI = ROOT / 'skillsync'`); a name assigned `<path> / 'skillsync'` in a test or imported from one counts too
WRAPPER_NAMES = ('SKILLSYNC_PATH', 'CLI', 'SKILLSYNC', 'WRAPPER')
WRAPPER_FILE = 'skillsync'
IN_PROCESS_RUNNERS = ('run_cli', 'skillsync_cli')
# a selected module that the selector contract can name: `tests.<name>`, the file `tests/<name>.py`
CONTRACT_NAME = re.compile(r'^tests\.[A-Za-z_][A-Za-z0-9_]*$')


class GitError(RuntimeError):
    pass


def git(repo, *args):
    try:
        done = subprocess.run(['git', '-C', str(repo), '-c', 'core.quotePath=false', '-c', 'diff.noprefix=false', '-c', 'color.ui=false', *args], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120)
    except (OSError, subprocess.SubprocessError) as error:
        raise GitError(str(error))
    if done.returncode != 0:
        raise GitError(done.stderr.strip()[:300] or f'git {args[0]} failed')
    return done.stdout


def changed_files(repo, base, head):
    """`{path: status}` with status A/M/D (renames count as delete + add)."""
    out = git(repo, 'diff', '--name-status', '--no-renames', '-z', f'{base}...{head}', '--').split('\0')
    result = {}
    for status, path in zip(out[0::2], out[1::2]):
        if status:
            result[path] = status[0]
    return result


def range_diff(repo, base, head, path):
    """The `-U0` diff of one file over `base...head`."""
    return git(repo, 'diff', '-U0', '--no-renames', '--no-color', '--no-ext-diff', '--src-prefix=a/', '--dst-prefix=b/', f'{base}...{head}', '--', path)


def literals_of(text):
    """Static parts of quoted strings on the added or removed lines of a diff text."""
    found = set()
    for line in text.split('\n'):
        if not line or line[0] not in '+-' or line.startswith(('+++', '---')) or line[1:].lstrip().startswith('#'):
            continue
        for match in STRING.finditer(line[1:]):
            for part in PLACEHOLDER.split(match.group('s')):
                part = part.strip()
                # a message has words; an identifier, a path or a module prefix ('skillsync_workflow') matches half of the suite
                if len(part) >= MIN_LITERAL and re.search(r'\s', part):
                    found.add(part)
    return found


def diff_literals(repo, base, head, paths):
    """Static parts of quoted strings on added or removed lines of the given Python and data files."""
    found = set()
    for path in paths:
        found |= literals_of(range_diff(repo, base, head, path))
    return found


def version_only(text):
    """True when a diff text adds and removes nothing but `__version__ = ...` lines (and is not empty)."""
    body = [line[1:] for line in text.split('\n') if line and line[0] in '+-' and not line.startswith(('+++', '---'))]
    return bool(body) and all(VERSION_LINE.match(line) for line in body)


def only_version_lines(repo, base, head, path):
    """True when the diff of `path` adds and removes nothing but `__version__ = ...` lines (and is not empty)."""
    return version_only(range_diff(repo, base, head, path))


def z_paths(text):
    return [path for path in text.split('\0') if path]


class Changes:
    """The changes the owner scope reads: `files` is `{path: A/M/D}`, `diff(path)` the `-U0` diff text of one file (a file the old tree does not
    hold reads as added whole)."""

    def __init__(self, repo, files, diff):
        self.repo, self.files, self.diff = repo, files, diff

    def literals(self, paths):
        found = set()
        for path in paths:
            found |= literals_of(self.diff(path))
        return found

    def version_only(self, path):
        return version_only(self.diff(path))


def listed_files(repo, listing):
    """The relative paths of a `--files-from` file, one per line; an absolute path must lie in the repository."""
    try:
        lines = Path(listing).read_text(encoding='utf-8-sig').splitlines()
    except (OSError, ValueError) as error:
        raise GitError(f'--files-from {listing}: {error}')
    root = Path(repo).resolve()
    found = []
    for line in lines:
        path = line.strip().replace('\\', '/')
        if not path:
            continue
        if Path(path).is_absolute():
            try:
                path = Path(path).resolve().relative_to(root).as_posix()
            except ValueError:
                raise GitError(f'--files-from {listing}: {path} is outside the repository')
        while path.startswith('./'):
            path = path[2:]
        if not path or '..' in path.split('/'):
            raise GitError(f'--files-from {listing}: {line.strip()} is not a path inside the repository')
        # `a//b` and `a/./b` name `a/b`: written so, they would pass by UNCERTAIN_PATHS
        path = posixpath.normpath(path)
        if path in ('.', '') or path.startswith('/'):
            raise GitError(f'--files-from {listing}: {line.strip()} is not a path inside the repository')
        found.append(path)
    return found


def owner_changes(repo, base=None, head=None, worktree=False, listed=()):
    """The changes of the owner scope. Without `worktree`: the diff `base...head` (the checkout is `head`). With `worktree`: from `base` to the
    working tree, or without `base` the local changes (unstaged, staged and untracked, as `skillsync smart-test` counts them); untracked files
    that are not ignored count as added whole. `listed` (from `--files-from`) is added to the diff. The status of a file outside the git diff
    comes from the old tree and the working tree: added, modified or deleted (a listed file that exists nowhere reads as deleted)."""
    repo = Path(repo)
    if worktree:
        if base:
            old = git(repo, 'rev-parse', '--verify', '--end-of-options', base + '^{commit}').strip()
            names = set(z_paths(git(repo, 'diff', '--name-only', '-z', '--no-renames', old, '--')))
        else:
            old = git(repo, 'rev-parse', '--verify', 'HEAD^{commit}').strip()
            names = set(z_paths(git(repo, 'diff', '--name-only', '-z', '--no-renames', '--')))
            names |= set(z_paths(git(repo, 'diff', '--cached', '--name-only', '-z', '--no-renames', '--')))
        names |= set(z_paths(git(repo, 'ls-files', '--others', '--exclude-standard', '-z')))
        ranged = {}
    else:
        ranged = changed_files(repo, base, head)
        old = git(repo, 'merge-base', base, head).strip()
        names = set()
    old_tree = set(z_paths(git(repo, 'ls-tree', '-r', '--name-only', '-z', old)))
    files = dict(ranged)
    for path in sorted(names | set(listed)):
        if path in files:
            continue
        exists = os.path.lexists(repo / path)
        files[path] = ('M' if path in old_tree else 'A') if exists else 'D'

    def diff(path):
        # a literal pathspec (a listed name may hold `*` or `:`) and no textconv filter of the checkout
        options = ('diff', '-U0', '--no-renames', '--no-color', '--no-ext-diff', '--no-textconv', '--src-prefix=a/', '--dst-prefix=b/')
        if path in ranged:
            return git(repo, *options, f'{base}...{head}', '--', ':(literal)' + path)
        if path not in old_tree:
            try:
                text = (repo / path).read_text(encoding='utf-8-sig', errors='replace')
            except OSError:
                return ''
            return ''.join('+' + line + '\n' for line in text.splitlines())
        return git(repo, *options, old, '--', ':(literal)' + path)

    return Changes(repo, files, diff)


def dotted(path):
    parts = Path(path).with_suffix('').parts
    return '.'.join(parts[:-1] if parts[-1] == '__init__' else parts)


def internal_modules(repo):
    """`{dotted name: relative path}` of every Python file in the product, scripts and tests."""
    found = {}
    for top in PRODUCT_DIRS:
        for file in sorted((Path(repo) / top).rglob('*.py')):
            relative = file.relative_to(repo).as_posix()
            found[dotted(relative)] = relative
    return found


def sibling_load(node):
    """`x` of a call written `importlib.import_module('.x', __package__)`, else None (a name or package from a variable gives nothing)."""
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == 'import_module'
            and isinstance(node.func.value, ast.Name) and node.func.value.id == 'importlib' and node.args):
        return None
    name = node.args[0]
    package = node.args[1] if len(node.args) > 1 else next((item.value for item in node.keywords if item.arg == 'package'), None)
    if not (isinstance(name, ast.Constant) and isinstance(name.value, str) and isinstance(package, ast.Name) and package.id == '__package__'):
        return None
    tail = name.value[1:]
    return tail if name.value.startswith('.') and tail and not tail.startswith('.') else None


def imports_of(tree, own, modules, is_package=False):
    """`(resolved, raw)`: internal modules imported by a parsed file and every dotted name it mentions
    (own = its dotted name, for relative imports; is_package = the file is an `__init__.py`)."""
    names = set()
    package = own if is_package else (own.rsplit('.', 1)[0] if '.' in own else '')
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base_parts = package.split('.') if package else []
                if node.level > 1:
                    base_parts = base_parts[:len(base_parts) - (node.level - 1)]
                base = '.'.join(base_parts + ([node.module] if node.module else []))
            else:
                base = node.module or ''
            if base:
                names.add(base)
            names.update((base + '.' + alias.name) if base else alias.name for alias in node.names)
        elif package and sibling_load(node):
            names.add(package + '.' + sibling_load(node))
    expanded = set()
    for name in names:  # `import a.b.c` also runs a and a.b
        parts = name.split('.')
        expanded.update('.'.join(parts[:i]) for i in range(1, len(parts) + 1))
    by_last = {}
    for dotted_name in modules:
        by_last.setdefault(dotted_name.rsplit('.', 1)[-1], []).append(dotted_name)
    resolved = set()
    for name in expanded:
        if name in modules:
            resolved.add(name)
        elif '.' not in name and name not in ('tests', 'scripts', 'skillsync_workflow'):
            # a bare `import helper`: unittest discovery and sys.path.insert put tests/ (or a fixture directory) or scripts/ on the path;
            # a name that is in both depends on both (which one wins is up to the order of sys.path at run time)
            resolved.update(candidate for candidate in by_last.get(name, []) if candidate.startswith('tests.') or candidate == 'scripts.' + name)
    return resolved, expanded


def lf_sha(path):
    """SHA-256 of the file with CRLF read as LF: the same on a checkout of every system."""
    return hashlib.sha256(Path(path).read_bytes().replace(b'\r\n', b'\n')).hexdigest()


def is_product(path):
    return path.startswith(PACKAGE + '/')


def is_test_module(path):
    return path.startswith('tests/') and Path(path).name.startswith(TEST_PREFIX)


def parse_tree(repo, path):
    """The parsed file, or None when it cannot be read or parsed."""
    try:
        return ast.parse((Path(repo) / path).read_text(encoding='utf-8-sig', errors='replace'), filename=path)
    except (SyntaxError, ValueError, OSError):
        return None


def parse_imports(repo, modules, parsed=None):
    """`(imports, raw imports)` by dotted name of every file that parses; `parsed` holds trees already built (None = does not parse) and
    receives the ones built here, so that nothing is parsed twice."""
    parsed = {} if parsed is None else parsed
    imports, raw_imports = {}, {}
    for name, path in modules.items():
        if name not in parsed:
            parsed[name] = parse_tree(repo, path)
        tree = parsed[name]
        if tree is not None:
            imports[name], raw_imports[name] = imports_of(tree, name, modules, path.endswith('__init__.py'))
    return imports, raw_imports


def static_reach(start, imports):
    """`start` and every internal module it imports, directly or not."""
    seen, queue = {start}, [start]
    while queue:
        for target in imports.get(queue.pop(), ()):
            if target not in seen:
                seen.add(target)
                queue.append(target)
    return seen


def is_data(path):
    """A file of the package that is not Python: catalogs, pattern tables, templates."""
    return path.startswith(PACKAGE + '/') and not path.endswith('.py')


def data_folder(path):
    """The name of the data folder of a data file (`i18n`), or None when it lies in `data/` or the package itself."""
    parent = Path(path).parent.name
    return None if parent in ('data', PACKAGE) else parent


def name_patterns(tree):
    """Regular expressions of the file names written as f-strings (`f'plan-template.{lang}.md'`)."""
    for node in ast.walk(tree):
        if not isinstance(node, ast.JoinedStr):
            continue
        fixed = [value.value for value in node.values if isinstance(value, ast.Constant)]
        text = ''.join(fixed)
        # a bare `{lang}.json` would match every catalog and every other JSON file
        if len(fixed) and DATA_SUFFIX.search(text) and len(DATA_SUFFIX.sub('', text)) >= 4:
            yield ''.join(re.escape(value.value) if isinstance(value, ast.Constant) else r'[A-Za-z0-9_-]+' for value in node.values)


def data_readers(path, modules, parsed):
    """Modules of the product and of `scripts/` whose strings name the data file `path`: its name, a name written as an f-string, or its data
    folder. `parsed` holds the trees of the files. The package itself is left out: every test imports it."""
    name, folder = Path(path).name, data_folder(path)
    found = set()
    for module, source in modules.items():
        if module == PACKAGE or not source.startswith((PACKAGE + '/', 'scripts/')):
            continue
        tree = parsed.get(module)
        if tree is None:
            continue
        values = string_constants(tree)
        if (any(value == name or value.endswith('/' + name) for value in values) or any(re.fullmatch(pattern, name) for pattern in name_patterns(tree))
                or (folder and any(value == folder or value.endswith('data/' + folder) for value in values))):
            found.add(module)
    return found


def names_data(path, values):
    """True when a string names the data file (as a whole name, not as the end of a longer one) or its data folder."""
    name, folder = Path(path).name, data_folder(path)
    whole = re.compile(r'(?<![\w.-])' + re.escape(name) + NAME_END)
    return any(whole.search(value) or (folder and (value == folder or value.replace('\\', '/').endswith('data/' + folder))) for value in values)


def is_other_file(path):
    """A file that no rule reads as code or data of the package: installers, wrappers, workflows, the library. Markdown, `docs/`, `tests/` and
    the Python of the product and of `scripts/` have rules of their own."""
    return not (path.startswith(('tests/', 'docs/', PACKAGE + '/')) or path.endswith('.md') or (path.startswith('scripts/') and path.endswith('.py')))


def names_file(path, values, unique):
    """True when the strings of a test (`values`: a set, `\\` already read as `/`) name the file strictly: its whole path (with a `/`), or - for a name with an extension or a hyphen -
    its name together with the nearest ancestor directory that is not generic, or its name alone when no other file of the repository has it."""
    if '/' in path:
        whole = re.compile(re.escape(path) + NAME_END)
        if any(path in value and whole.search(value) for value in values):
            return True
    *folders, name = path.split('/')
    if not ('.' in name[1:] or '-' in name):
        return False   # `skillsync`, `.gitignore`: a name that is a word of its own matches half of the suite
    folder = next((part for part in reversed(folders) if part not in GENERIC_FOLDERS), None)
    if folder and ((name in values and folder in values)
                   or any(('/' + path).endswith('/' + value) and folder in value.split('/')[:-1] and value.endswith('/' + name) for value in values)):
        return True
    return unique and any(value == name or value.endswith('/' + name) for value in values)


def reached_helpers(start, imports, modules):
    """Files under tests/ (test modules themselves excluded) that `start` imports, directly or not."""
    paths = (modules[name] for name in static_reach(start, imports) if name != start)
    return sorted(path for path in paths if path.startswith('tests/') and not Path(path).name.startswith(TEST_PREFIX))


def written_name(node, dunders):
    """The value of an expression made of literals and `__name__` / `__package__`, or None when anything else takes part."""
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, str) else None
    if isinstance(node, ast.Name):
        return dunders.get(node.id)
    if isinstance(node, ast.FormattedValue):
        return written_name(node.value, dunders) if node.conversion == -1 and node.format_spec is None else None
    if isinstance(node, ast.JoinedStr):
        parts = [written_name(value, dunders) for value in node.values]
        return None if None in parts else ''.join(parts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = written_name(node.left, dunders), written_name(node.right, dunders)
        return None if left is None or right is None else left + right
    return None


def loader_calls(tree):
    """`(node, keywords)` of every call of `import_module` / `lazy_module` of a parsed file, also under an alias of a `from … import … as`."""
    loaders = set(DYNAMIC_LOADERS)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            loaders.update(alias.asname for alias in node.names if alias.name in DYNAMIC_LOADERS and alias.asname)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and ((isinstance(node.func, ast.Name) and node.func.id in loaders)
                                           or (isinstance(node.func, ast.Attribute) and node.func.attr in DYNAMIC_LOADERS)):
            yield node, {item.arg: item.value for item in node.keywords}


def computed_load(tree, own, is_package=False):
    """True when a loader call takes a name that cannot be read from the source (a variable, an f-string of one)."""
    dunders = {'__name__': own, '__package__': own if is_package else own.rsplit('.', 1)[0]}
    for node, keywords in loader_calls(tree):
        name = node.args[0] if node.args else keywords.get('name')
        if name is not None and written_name(name, dunders) is None:
            return True
    return False


def dynamic_targets(tree, own, is_package=False):
    """Names written in the calls of `import_module` / `lazy_module` of a parsed file (the forms `scripts/import_graph.py` reads; that script
    needs PyYAML, so it cannot be imported here)."""
    package = own if is_package else own.rsplit('.', 1)[0]
    dunders = {'__name__': own, '__package__': package}
    found = set()
    for node, keywords in loader_calls(tree):
        name = written_name(node.args[0] if node.args else keywords.get('name'), dunders)
        if name is None:
            continue
        if name.startswith('.'):
            anchor = written_name(node.args[1] if len(node.args) > 1 else keywords.get('package'), dunders) or package
            level = len(name) - len(name.lstrip('.'))
            base = anchor.split('.')
            name = '.'.join(base[:max(len(base) - (level - 1), 0)] + ([name[level:]] if name[level:] else []))
        found.add(name)
    return found


def all_targets(repo, name, imports, modules, parsed=None):
    """Internal modules a file imports statically or by a name written in a loader call."""
    targets = set(imports.get(name, ()))
    tree = parsed[name] if parsed and name in parsed else parse_tree(repo, modules[name])
    if tree is not None:
        for target in dynamic_targets(tree, name, modules[name].endswith('__init__.py')):
            targets.update(part for part in with_parents(target) if part in modules)
    return targets


def product_edges(repo, imports, modules, parsed=None):
    """`{module of the product: sorted modules of the product it imports}`, statically or by a name written in a loader call."""
    product = {name for name, path in modules.items() if is_product(path)}
    return {name: sorted((all_targets(repo, name, imports, modules, parsed) & product) - {name}) for name in sorted(product)}


def reads_sources(tree, text):
    """True when one file both names the package directory and lists or parses files."""
    if not (PACKAGE + '.__file__' in text or any(SOURCE_STRING.fullmatch(value.replace('\\', '/')) for value in string_constants(tree))):
        return False
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            owner = node.value.id if isinstance(node.value, ast.Name) else None
            if node.attr in SOURCE_READERS or owner == 'tokenize' or (owner == 'ast' and node.attr == 'parse'):
                return True
        elif isinstance(node, ast.ImportFrom):
            if node.module == 'tokenize' or any(alias.name in SOURCE_READERS or (node.module == 'ast' and alias.name == 'parse') for alias in node.names):
                return True
    return False


def own_files(start, imports, modules):
    """The test and the helpers under tests/ it reaches, never through another test module."""
    seen, queue = {start}, [start]
    while queue:
        for target in imports.get(queue.pop(), ()):
            if target not in seen and modules[target].startswith('tests/') and not is_test_module(modules[target]):
                seen.add(target)
                queue.append(target)
    return sorted(modules[name] for name in seen)


def system_name():
    """The name of this system as the map writes it in `systems`: `linux`, `windows`, `darwin`."""
    return 'windows' if sys.platform == 'win32' else 'linux' if sys.platform.startswith('linux') else sys.platform


def names_list(value):
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def load_map(repo):
    """`(map, None)`, or `(None, why)` when it cannot be used; a map of any content never raises."""
    path = Path(repo) / MAP_PATH
    if not os.path.lexists(path):
        return None, 'no-map'
    if not path.is_file():
        return None, 'unreadable-map'
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError, RecursionError):
        return None, 'unreadable-map'
    if not isinstance(data, dict):
        return None, 'unreadable-map'
    version = data.get('version')
    if type(version) is not int or version != MAP_VERSION:   # `true` and `1.0` compare equal to 1
        return None, 'version'
    edges = data.get('edges')
    if not (isinstance(edges, dict) and all(names_list(targets) for targets in edges.values()) and isinstance(data.get('tests'), dict)
            and names_list(data.get('systems'))):
        return None, 'unreadable-map'
    return data, None


def with_parents(name):
    """Importing `a.b.c` runs `a` and `a.b` too."""
    parts = name.split('.')
    return ['.'.join(parts[:i]) for i in range(1, len(parts) + 1)]


def moved_names(name):
    """The recorded name and, for a module that moved to a subpackage, the name it has there."""
    parts = name.split('.')
    if len(parts) > 1 and parts[0] == PACKAGE and parts[1] in MOVED_TO and (len(parts) == 2 or parts[1] in MOVED_PACKAGES):
        return [name, '.'.join([PACKAGE, MOVED_TO[parts[1]], *parts[2:]])]
    if len(parts) == 2 and parts[0] == PACKAGE and parts[1] in BECAME_PACKAGE:
        return [name, f'{PACKAGE}.{BECAME_PACKAGE[parts[1]]}']
    return [name]


def recorded_loads(entry):
    """What an entry of the map says the test loaded, old names translated, parents included; anything of the wrong type is passed over."""
    loads = entry.get('loads') if isinstance(entry, dict) else None
    if not isinstance(loads, list):
        return set()
    return {part for value in loads if isinstance(value, str) for name in moved_names(value) for part in with_parents(name)}


def may_load(loads, recorded, current):
    """The recorded loads and what they may load now: a target of an edge that is new since the recording, with everything it imports
    (it was not loaded then, so its recorded edges count as well as the current ones)."""
    found = {part for name in loads for part in with_parents(name)}
    queue = []

    def follow(targets):
        for target in targets:
            for part in with_parents(target):
                if part not in found:
                    found.add(part)
                    queue.append(part)

    for name in sorted(found):
        follow(set(current.get(name, ())) - set(recorded.get(name, ())))
    while queue:
        name = queue.pop()
        follow(set(current.get(name, ())) | set(recorded.get(name, ())))
    return found


def same_content(repo, path, recorded):
    try:
        return recorded == lf_sha(Path(repo) / path)
    except OSError:
        return False


def keep_reason(name, data, repo, modules, imports, raw_imports, edges, loadable, changed, changed_loadable, deleted_modules):
    """Why a test selected only by `import` stays; None = the map shows that it loads nothing that changed."""
    entry = data['tests'].get(name)
    if not isinstance(entry, dict):
        return 'no-entry'
    loads = entry.get('loads')
    if not (names_list(loads) and loads and all(MAP_NAME.fullmatch(value) for value in loads)):
        return 'empty-entry'
    # the whole static reach, not the one chain named in the reason; scripts imported by a bare name (sys.path) belong to it
    # (`imports` holds the plain `import tool`; the second line also covers a dotted bare name, a module of a package under scripts/)
    reach, queue = set(), [name]
    while queue:
        current = queue.pop()
        if current not in reach:
            reach.add(current)
            queue.extend(imports.get(current, ()))
            queue.extend('scripts.' + raw for raw in raw_imports.get(current, ()) if 'scripts.' + raw in modules)
    if any(raw_imports.get(reached, set()) & deleted_modules for reached in reach):
        return 'deleted-import'
    others = sorted(reached for reached in reach - {name} if not is_product(modules[reached]))
    for reached in others:
        if modules[reached] in changed:
            return 'outside-product'
        if modules[reached].startswith('scripts/') and static_reach(reached, loadable) & changed_loadable:
            return 'outside-product'
    sources = []   # `(tree, text)` of the test and its own helpers
    for file in own_files(name, imports, modules):
        tree = parse_tree(repo, file)
        if tree is None:
            return 'loads-changed'
        sources.append((tree, (Path(repo) / file).read_text(encoding='utf-8-sig', errors='replace')))
    values = [value for tree, _ in sources for value in string_constants(tree)]
    # a changed file may be run or read by its name, without any import of it
    names = {Path(file).name for file in changed
             if file.endswith('.py') and file.startswith(('tests/', 'scripts/')) and not is_test_module(file)}
    if any(file in value for file in names for value in values):
        return 'outside-product'
    path = modules[name]
    if not same_content(repo, path, entry.get('sha')):
        return 'test-changed'
    helpers = entry.get('helpers')
    if not isinstance(helpers, dict):
        return 'helper-changed'
    known = set(modules.values())
    if any(helper not in helpers for helper in reached_helpers(name, imports, modules)):
        return 'helper-changed'
    # only files of the checkout are read: a recorded path that is no longer one of them is a change
    if any(helper not in known or not same_content(repo, helper, recorded) for helper, recorded in helpers.items()):
        return 'helper-changed'
    for reached in others:
        if is_test_module(modules[reached]):
            other = data['tests'].get(reached)
            if not (isinstance(other, dict) and same_content(repo, modules[reached], other.get('sha'))):
                return 'helper-changed'
    if any(reads_sources(tree, text) for tree, text in sources):
        return 'reads-sources'
    loaded = may_load(loads, data['edges'], edges)
    # a changed module the map does not know (new or moved since the recording) may be loaded by any way the edges do not show
    if changed_loadable - set(data['edges']) or loaded & changed_loadable or any(module in modules and module not in imports for module in loaded | reach):
        return 'loads-changed'
    return None


def string_constants(tree):
    values = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            values.append(node.value)
    return values


def own_imports(tree, own, known, by_last, is_package=False):
    """Internal modules a parsed file imports itself, without the parents of a package: `import a.b` depends on `a.b`, `from a import b` on the
    module `a.b` when there is one, else on `a`, a loader call (`dynamic_targets`) on the name written in it; a bare name resolves to `tests/…`
    and `scripts/` as in `imports_of`. `known` holds the dotted names of the files (deleted ones included), `by_last` the same names by their
    last component."""
    package = own if is_package else (own.rsplit('.', 1)[0] if '.' in own else '')
    wanted = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            wanted.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base_parts = package.split('.') if package else []
                if node.level > 1:
                    base_parts = base_parts[:len(base_parts) - (node.level - 1)]
                base = '.'.join(base_parts + ([node.module] if node.module else []))
            else:
                base = node.module or ''
            for alias in node.names:
                full = (base + '.' + alias.name) if base else alias.name
                wanted.add(full if full in known or not base else base)
    wanted.update(dynamic_targets(tree, own, is_package))
    found = set()
    for name in wanted:
        if name in known:
            found.add(name)
        elif '.' not in name and name not in ('tests', 'scripts', PACKAGE):
            found.update(candidate for candidate in by_last.get(name, ()) if candidate.startswith('tests.') or candidate == 'scripts.' + name)
    return found - {own}


def command_table(repo):
    """`{command: dotted module}` read statically from `COMMAND_MODULES` (or a literal `COMMAND_MODULE`) of the package `__init__.py` of the
    analysed repository; importing the package is not an option here (standard library only, and it installs an import hook)."""
    tree = parse_tree(repo, VERSION_FILE)
    table = {}
    for node in tree.body if tree is not None else ():
        if not (isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)):
            continue
        try:
            value = ast.literal_eval(node.value)
        except (ValueError, TypeError, SyntaxError, RecursionError):
            continue
        if node.targets[0].id == 'COMMAND_MODULES' and isinstance(value, (tuple, list)):
            for item in value:
                if isinstance(item, (tuple, list)) and len(item) == 2 and isinstance(item[0], str) and isinstance(item[1], (tuple, list)):
                    table.update((command, item[0]) for command in item[1] if isinstance(command, str))
        elif node.targets[0].id == 'COMMAND_MODULE' and isinstance(value, dict):
            table.update((command, module) for command, module in value.items() if isinstance(command, str) and isinstance(module, str))
    return {command: PACKAGE + '.' + module for command, module in table.items()}


def callee(node):
    return node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else None


def launcher_path(node):
    """True for an expression `<anything> / 'skillsync'` (a path to the launcher)."""
    return (isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div) and isinstance(node.right, ast.Constant)
            and node.right.value == WRAPPER_FILE)


def launcher_names(tree):
    """The names a parsed file assigns a path to the launcher (`CLI = ROOT / 'skillsync'`, also inside a function)."""
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None and launcher_path(node.value):
            for target in (node.targets if isinstance(node, ast.Assign) else [node.target]):
                if isinstance(target, ast.Name):
                    found.add(target.id)
    return found


def is_wrapper(node, names=WRAPPER_NAMES):
    """The launcher in an argv literal: a name of `names` (also an attribute `x.CLI`, also `str(…)`/`os.fspath(…)` of it), an expression
    `<path> / 'skillsync'`, or the string `skillsync` (a path ending in it)."""
    if isinstance(node, ast.Call) and callee(node.func) in ('str', 'fspath') and len(node.args) == 1 and not node.keywords:
        node = node.args[0]
    if isinstance(node, (ast.Name, ast.Attribute)):
        return callee(node) in names
    if launcher_path(node):
        return True
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        value = node.value.replace('\\', '/')
        return value == WRAPPER_FILE or value.endswith('/' + WRAPPER_FILE)
    return False


def commands_named(tree, names=WRAPPER_NAMES):
    """The words in a command position of a parsed file: the item after the launcher in a list or tuple literal, or the first item of the list
    given to `run_cli`/`skillsync_cli`. A command word anywhere else (a dictionary key, an argument of another command) is not one. `names`:
    the names of the launcher in this file."""
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.List, ast.Tuple)):
            items = node.elts
            for index, item in enumerate(items[:-1]):
                following = items[index + 1]
                if is_wrapper(item, names) and isinstance(following, ast.Constant) and isinstance(following.value, str):
                    found.add(following.value)
        elif isinstance(node, ast.Call) and callee(node.func) in IN_PROCESS_RUNNERS:
            argv = node.args[0] if node.args else next((item.value for item in node.keywords if item.arg == 'argv'), None)
            if isinstance(argv, (ast.List, ast.Tuple)) and argv.elts and isinstance(argv.elts[0], ast.Constant) and isinstance(argv.elts[0].value, str):
                found.add(argv.elts[0].value)
    return found


def imported_from(node, own, is_package, known, by_last):
    """The internal module a `from … import …` statement reads from (a bare name resolves under `tests/` or `scripts/`), or None."""
    package = own if is_package else (own.rsplit('.', 1)[0] if '.' in own else '')
    if node.level:
        base_parts = package.split('.') if package else []
        if node.level > 1:
            base_parts = base_parts[:len(base_parts) - (node.level - 1)]
        base = '.'.join(base_parts + ([node.module] if node.module else []))
    else:
        base = node.module or ''
    if base in known:
        return base
    if base and '.' not in base:
        return next((candidate for candidate in by_last.get(base, ()) if candidate.startswith('tests.') or candidate == 'scripts.' + base), None)
    return None


def uncertainty_of(changed, version_bump, unparsable):
    """Why the owner selection cannot be trusted (an empty list: it can); every item is written `<rule>: <detail>`."""
    found = []
    for path, status in sorted(changed.items()):
        if path.startswith(UNCERTAIN_PATHS):
            found.append(f'release-path: {path} forces the release tier in CI')
        if not CERTAIN_PATH.match(path):
            found.append(f'outside: {path} is outside the paths the owner scope analyses')
        if status == 'D' and is_product(path) and path.endswith('.py'):
            found.append(f'deleted: {path} is deleted or renamed')
    if VERSION_FILE in changed and not version_bump:
        found.append(f'init: {VERSION_FILE} changed beyond __version__')
    for path in sorted(unparsable):
        found.append(f'unparsable: {path} does not parse')
    return found


def owner_result(repo, base, head, worktree, changed, version_bump, modules, by_path, tests, parsed, changed_py, deleted_py, reasons, add):
    """The `direct` and `command` rules and the uncertainty of the owner scope, on top of the rules it shares with the merge scope; the result
    in the shape of the selector contract."""
    deleted = {dotted(path) for path in deleted_py if path.startswith(tuple(top + '/' for top in PRODUCT_DIRS))}
    known = set(modules) | deleted
    by_last = {}
    for name in sorted(known):
        by_last.setdefault(name.rsplit('.', 1)[-1], []).append(name)
    # a change the `direct` rule follows: a module of the product, of `scripts/` or of `tests/`, added, modified or deleted
    targets = {by_path[path] for path in changed_py if path in by_path} | deleted
    own = {}

    def imports(name):
        if name not in own:
            tree = parsed.get(name)
            own[name] = own_imports(tree, name, known, by_last, modules[name].endswith('__init__.py')) if tree is not None else set()
        return own[name]

    def direct_helpers(name):
        """The helpers of `tests/` (not test modules) the test imports itself."""
        return sorted(item for item in imports(name) if item in modules and modules[item].startswith('tests/') and not is_test_module(modules[item]))

    commands = command_table(repo)
    assigned = {}

    def launchers(name):
        """The names of the launcher in a file: the fixed ones, the ones it assigns, the ones it imports from a file that assigns them."""
        tree = parsed.get(name)
        if tree is None:
            return set(WRAPPER_NAMES)
        found = set(WRAPPER_NAMES) | assigned.setdefault(name, launcher_names(tree))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                source = imported_from(node, name, modules[name].endswith('__init__.py'), known, by_last)
                if source in modules and parsed.get(source) is not None:
                    names = assigned.setdefault(source, launcher_names(parsed[source]))
                    found.update(alias.asname or alias.name for alias in node.names if alias.name in names)
        return found

    triggered = {}   # command module -> why it counts
    for module in sorted(set(commands.values())):
        if module not in modules:
            continue
        if module in targets:
            triggered[module] = f'{module} changed'
        else:
            hit = sorted(imports(module) & targets)
            if hit:
                triggered[module] = f'{module} imports {", ".join(hit)}'
    loaded = sorted(target for target in targets if not target.startswith('tests.' + TEST_PREFIX))   # what another file can load
    for name in sorted(tests):
        if parsed.get(name) is None:
            continue
        for target in sorted(imports(name) & targets):
            add(name, f'direct: {name} -> {target}')
        helpers = direct_helpers(name)
        for helper in helpers:
            for target in sorted(imports(helper) & targets):
                add(name, f'direct: {name} -> {helper} -> {target}')
        for file in [name] + helpers:
            tree = parsed.get(file)
            # a name computed at run time may be any changed module: it widens the selection (no `uncertain`, that would end every narrowing)
            if loaded and tree is not None and computed_load(tree, file, modules[file].endswith('__init__.py')):
                where = '' if file == name else f' (in {modules[file]})'
                add(name, f'dynamic: {name} loads a module by a computed name{where}')
            for command in sorted(commands_named(tree, launchers(file)) if tree is not None else ()):
                module = commands.get(command)
                if module in triggered:
                    where = '' if file == name else f' (in {modules[file]})'
                    add(name, f'command: {command}{where} -> {triggered[module]}')
    unparsable = [path for path in changed_py if is_product(path) and path in by_path and parsed.get(by_path[path]) is None]
    uncertainty = uncertainty_of(changed, version_bump, unparsable)
    if not commands and (repo / VERSION_FILE).is_file():
        # the table may be written in another form: without it the `command` rule would select nothing, silently
        uncertainty.append(f'commands: no command table (COMMAND_MODULES) could be read from {VERSION_FILE}')
    selected = []
    for name in sorted(reasons):
        if CONTRACT_NAME.fullmatch(name):
            selected.append({'name': name, 'reasons': reasons[name]})
        else:   # the contract names only `tests/<name>.py`: a selected module elsewhere cannot be run alone, so the whole suite runs
            uncertainty.append(f'nested: {name} is selected but is not a module directly under tests/')
    return {'status': 'PASS', 'scope': 'owner', 'base': base, 'head': head, 'worktree': worktree, 'changedFiles': len(changed),
            'uncertain': bool(uncertainty), 'uncertainty': uncertainty, 'modules': selected}


def select(repo, base, head, use_map=True, system=None, widen=True):
    """The selection for `base...head`. `use_map`: the map of loaded modules may narrow the `import` rule; `widen`: it may add tests (`loads`)."""
    return _selection(repo, base, head, use_map=use_map, system=system, widen=widen)


def select_owner(repo, base=None, head=None, worktree=False, listed=()):
    """The owner selection (`--scope owner`) in the shape of the selector contract: `{"status": "PASS", "modules": [{"name", "reasons"}],
    "uncertain": bool, ...}`. The arguments are those of `owner_changes`."""
    changes = owner_changes(repo, base, head, worktree, listed)
    return _selection(repo, base, head, owner=changes, worktree=worktree)


def _selection(repo, base, head, use_map=True, system=None, widen=True, owner=None, worktree=False):
    """The rules of both scopes. `owner` = None: the merge scope, the changes come from `changed_files` of `base...head`; else the `Changes` of
    the owner scope."""
    repo = Path(repo)
    changed = changed_files(repo, base, head) if owner is None else owner.files
    modules = internal_modules(repo)
    by_path = {path: name for name, path in modules.items()}
    tests = {name: path for name, path in modules.items() if is_test_module(path)}
    reasons = {}

    def add(test, text):
        reasons.setdefault(test, [])
        if text not in reasons[test]:
            reasons[test].append(text)

    version_bump = changed.get(VERSION_FILE) == 'M' and (only_version_lines(repo, base, head, VERSION_FILE) if owner is None else owner.version_only(VERSION_FILE))
    changed_py = {path for path, status in changed.items() if path.endswith('.py') and status != 'D' and not (version_bump and path == VERSION_FILE)}
    changed_modules = {by_path[path] for path in changed_py if path in by_path}
    deleted_py = {path for path, status in changed.items() if path.endswith('.py') and status == 'D'}
    # a bare `import helper` / `import script` counts too (tests/ and scripts/ are put on sys.path)
    deleted_modules = {dotted(path) for path in deleted_py} | {dotted(path).rsplit('.', 1)[-1] for path in deleted_py if path.startswith(('tests/', 'scripts/'))}
    # deleted product files count too: tests that named or imported them break at the merge
    changed_product = sorted(path for path in changed_py | deleted_py if path.startswith(('skillsync_workflow/', 'scripts/')))
    changed_fixtures = sorted(path for path in changed if path.startswith('tests/') and not path.endswith('.py'))
    data_changed = sorted(path for path in changed if is_data(path))
    literals = diff_literals(repo, base, head, changed_product + data_changed) if owner is None else owner.literals(changed_product + data_changed)

    parsed, constants = {}, {}
    for name, path in tests.items():
        parsed[name] = parse_tree(repo, path)
        if parsed[name] is not None:
            constants[name] = string_constants(parsed[name])
    imports, raw_imports = parse_imports(repo, modules, parsed)

    # reverse closure: module -> the changed module it depends on (first found), with the chain for the reason
    def chain_to_changed(start):
        seen, queue = {start}, [(start, [start])]
        while queue:
            current, trail = queue.pop(0)
            for target in sorted(imports.get(current, ())):
                if Path(modules[target]).name.startswith('test_skillsync') and target not in changed_modules:
                    continue  # an imported test module is selected on its own merits
                if target in changed_modules:
                    return trail + [target]
                if target not in seen:
                    seen.add(target)
                    queue.append((target, trail + [target]))
        return None

    all_fixtures = sorted((repo / 'tests').rglob('*.json')) if (repo / 'tests').is_dir() else []
    def reachable(start):
        """`(module, trail)` for the module itself and every non-test module it imports, directly or not."""
        seen, queue = {start}, [(start, [start])]
        while queue:
            current, trail = queue.pop(0)
            yield current, trail
            for target in sorted(imports.get(current, ())):
                if target not in seen and not Path(modules[target]).name.startswith('test_skillsync'):
                    seen.add(target)
                    queue.append((target, trail + [target]))

    fixture_by_name = {}
    for file in all_fixtures:
        fixture_by_name.setdefault(file.name, []).append(file)

    for name, path in tests.items():
        if changed.get(path) in ('A', 'M'):
            add(name, 'changed: test file changed')
        if parsed[name] is None:
            add(name, 'unparsable: test file does not parse')
            continue
        # the owner scope has the `direct` rule instead of the transitive `import` one (below)
        if owner is None and (name not in changed_modules or changed.get(path) not in ('A', 'M')):
            trail = chain_to_changed(name)
            if trail:
                add(name, 'import: ' + ' -> '.join(trail))
        for reached, trail in reachable(name) if owner is None else ():
            gone = sorted(raw_imports.get(reached, set()) & deleted_modules)
            if gone:
                add(name, 'import: ' + ' -> '.join(trail) + ' imports deleted ' + ', '.join(gone))
        values = constants[name]
        for product in changed_product:
            stem = Path(product).name
            parent = Path(product).parent.name
            if any(product in value for value in values) or (stem in values and parent in values):
                add(name, f'path: names {product}')
        # once per test, not once per literal: building the paths was most of the run time
        basenames = [Path(value).name for value in values] if literals else []
        for literal in sorted(literals):
            if any(len(value) >= MIN_LITERAL and re.search(r'\s', value) and (literal in value or value in literal) for value in values):
                add(name, f'literal: "{literal[:60]}"')
                break
            # fixtures the test reads by name
            for basename in basenames:
                for file in fixture_by_name.get(basename, []):
                    if literal in file.read_text(encoding='utf-8', errors='replace'):
                        add(name, f'literal: "{literal[:60]}" in fixture {file.relative_to(repo).as_posix()}')
                        break
        for fixture in changed_fixtures:
            file = Path(fixture)
            keys = {file.name}
            if file.stem.startswith('expected'):
                keys.add('expected')
            keys.add(file.parent.name + '/' + file.name)   # `docs/releases.md`: the last two components name the file better than the directory alone
            case = file.parent.name if file.parent.name not in GENERIC_DIRS and len(file.parent.name) >= 4 else None
            if any(key in value.replace('\\', '/') for key in keys for value in values) or (case and any(case in value for value in values)):
                add(name, f'fixture: {fixture}')
        if owner is None and any(path.startswith('skillsync_workflow/') for path in changed_product) and any('expected' in value for value in values):
            add(name, 'expected: reads expected* fixtures and the product changed')

    if version_bump:
        for name, path in tests.items():
            if '__version__' in (repo / path).read_text(encoding='utf-8-sig', errors='replace'):
                add(name, f'version: {VERSION_FILE} changed only in __version__')
    artefact_hits = sorted(path for path, status in changed.items() if status != 'D' and path.startswith(ARTEFACT_SOURCES))
    if artefact_hits:
        for name in ARTEFACT_TESTS:
            if 'tests.' + name in tests:
                add('tests.' + name, f'artefact: {artefact_hits[0]} feeds the generated link artefacts (baseline comparison)')
    engine_hits = sorted(path for path, status in changed.items() if status != 'D' and path.startswith(ENGINE_SOURCES))
    if engine_hits:
        for name in ENGINE_TESTS:
            if 'tests.' + name in tests:
                add('tests.' + name, f'engine: {engine_hits[0]} changed, the copy of the engine in the fixtures must equal the library source')
    skill_hits = sorted(path for path in changed if path.startswith(SKILL_SOURCES))
    if skill_hits:
        for name in SKILL_TESTS:
            if 'tests.' + name in tests:
                add('tests.' + name, f'skills: {skill_hits[0]} changed, this test scans every skill of the library')
    budget_hits = sorted(path for path in changed if path.startswith(BUDGET_SOURCES))
    if budget_hits:
        for name in BUDGET_TESTS:
            if 'tests.' + name in tests:
                add('tests.' + name, f'budget: {budget_hits[0]} changed, this test checks the size of the skills and roles of the layer')
    # a data file of the package: the tests that import a module which reads it, themselves or through a helper (no transitive closure, the
    # catalog loader is loaded by most of the suite), and the tests that name it
    other_changed = sorted(path for path in changed if is_other_file(path))
    if data_changed or other_changed:
        # the test with its helpers under tests/, and the strings of all of them
        by_file = {path: name for name, path in modules.items()}
        own = {name: [by_file[file] for file in own_files(name, imports, modules)] for name in tests}
        for helper in {helper for helpers in own.values() for helper in helpers}:
            if helper not in constants and parsed.get(helper) is not None:
                constants[helper] = string_constants(parsed[helper])
        said = {name: {value.replace('\\', '/') for helper in own[name] for value in constants.get(helper, ())} for name in tests}
    for path in data_changed:
        readers = data_readers(path, modules, parsed)
        for name in tests:
            imported = sorted(set().union(*(imports.get(helper, set()) for helper in own[name])) & readers)
            if imported:
                add(name, f'data: {path} is read by {", ".join(imported)}')
            if names_data(path, said[name]):
                add(name, f'data: names {path}')
    if other_changed:
        listed = [file for file in git(repo, 'ls-files', '-z').split('\0') if file and not file.startswith(('tests/', 'docs/'))]
        count = Counter(file.rsplit('/', 1)[-1] for file in listed)
        for path in other_changed:
            # no other file of that name: the deleted file itself is not listed any more
            unique = count[path.rsplit('/', 1)[-1]] == (0 if changed[path] == 'D' else 1)
            for name in tests:
                if names_file(path, said[name], unique):
                    add(name, f'path: names {path}')
    for guard in GUARDS:
        if 'tests.' + guard in tests:
            add('tests.' + guard, 'guard: fixed guard set')
    # a test that lists or parses the sources of the package (itself or through a helper in `tests/`) scans the new text of any changed module,
    # without importing it: no other rule selects it (the `import` rule reaches it only through a module it happens to import)
    if owner is None and any(path.startswith(PACKAGE + '/') for path in changed_py | deleted_py):
        for name in tests:
            for file in own_files(name, imports, modules):
                tree = parse_tree(repo, file)
                if tree is not None and reads_sources(tree, (repo / file).read_text(encoding='utf-8-sig', errors='replace')):
                    add(name, f'sources: reads the sources of the package ({file})')
                    break
    if owner is not None:
        return owner_result(repo, base, head, worktree, changed, version_bump, modules, by_path, tests, parsed, changed_py, deleted_py, reasons, add)

    # the map of loaded modules, after every other rule has had its say: first it narrows the `import` rule, then it widens (`loads`)
    recorded_map, map_problem = load_map(repo)
    if not use_map:
        data, no_data = None, 'no-map'
    elif MAP_PATH in changed:
        data, no_data = None, 'map-changed'
    else:
        data, no_data = recorded_map, map_problem
    if data is not None and (system or system_name()) not in data['systems']:
        no_data = 'system-not-mapped'
    if data is not None and not no_data and VERSION_FILE in changed and not version_bump:
        no_data = 'init-changed'
    # without a usable map nothing is dropped: none of the closures below is needed
    edges = product_edges(repo, imports, modules, parsed) if data is not None and not no_data else {}
    # for the closure of a script: what it and everything behind it may import, written loader calls included
    loadable = {name: set(edges[name]) if name in edges else all_targets(repo, name, imports, modules, parsed) if path.startswith('scripts/')
                else imports.get(name, set()) for name, path in modules.items()}
    changed_loadable = {dotted(path) for path in changed_py | deleted_py if is_product(path)}
    narrowed = []
    for name in sorted(reasons):
        if not all(reason.startswith('import:') for reason in reasons[name]):
            continue
        why = no_data or keep_reason(name, data, repo, modules, imports, raw_imports, edges, loadable, changed, changed_loadable, deleted_modules)
        narrowed.append({'module': name, 'dropped': why is None, 'why': why or 'not-loaded'})
        if why is None:
            del reasons[name]
    widening = 'off' if not widen else map_problem or 'applied'
    if widening == 'applied':
        dropped = {item['module'] for item in narrowed if item['dropped']}
        for name in sorted(set(tests) - set(reasons) - dropped):
            loaded = sorted(recorded_loads(recorded_map['tests'].get(name)) & changed_loadable)
            if loaded:
                add(name, f"loads: {MAP_PATH} records {', '.join(loaded)}")
    return {'base': base, 'head': head, 'changedFiles': len(changed),
            'modules': [{'module': name, 'reasons': reasons[name]} for name in sorted(reasons)], 'narrowed': narrowed, 'widening': widening}


def main(argv=None):
    parser = argparse.ArgumentParser(description='Test modules to run when merging <base>..<head>, with a reason per module.')
    # required without --worktree (checked below: --worktree makes them optional)
    parser.add_argument('--base')
    parser.add_argument('--head')
    parser.add_argument('--repo', default='.', help='repository root (default: current directory)')
    parser.add_argument('--json', action='store_true')
    parser.add_argument('--names', action='store_true', help='only dotted module names (for `python -m unittest`), one per line')
    parser.add_argument('--no-map', action='store_true', help=f'do not use {MAP_PATH}: it neither narrows the `import` rule nor adds tests by `loads`')
    parser.add_argument('--system', choices=SYSTEMS, help='narrow for this system (default: the one the script runs on)')
    parser.add_argument('--scope', choices=('merge', 'owner'), default='merge',
                        help='merge (default): the floor of the merge run; owner: the tests that own the change, in the shape of the selector contract')
    parser.add_argument('--worktree', action='store_true',
                        help='owner scope: from --base (optional) to the working tree, without --base the local changes; --head is optional')
    parser.add_argument('--files-from', metavar='FILE', help='owner scope: a file with one changed path per line, added to the diff')
    args = parser.parse_args(argv)
    if not args.worktree:
        missing = [flag for flag, value in (('--base', args.base), ('--head', args.head)) if value is None]
        if missing:
            parser.error('the following arguments are required: ' + ', '.join(missing))
    owner = args.scope == 'owner'
    if not owner and (args.worktree or args.files_from):
        parser.error('--worktree and --files-from need --scope owner')
    if owner and (args.no_map or args.system):
        parser.error('--no-map and --system belong to the merge scope (the owner scope does not use the map)')
    try:
        if args.worktree:
            if args.head is not None:
                git(args.repo, 'rev-parse', '--verify', '--end-of-options', args.head + '^{commit}')
        else:
            head = git(args.repo, 'rev-parse', '--verify', '--end-of-options', args.head + '^{commit}').strip()
            current = git(args.repo, 'rev-parse', 'HEAD').strip()
            if head != current:
                raise GitError(f'the checkout is {current[:10]}, not --head {args.head} ({head[:10]}): the analysis reads the working tree, check out the merged tree first')
        if owner:
            listed = listed_files(args.repo, args.files_from) if args.files_from else ()
            result = select_owner(args.repo, args.base, args.head, worktree=args.worktree, listed=listed)
        else:
            result = select(args.repo, args.base, args.head, use_map=not args.no_map, system=args.system, widen=not args.no_map)
    except GitError as error:
        print(f'merge_modules: {error}', file=sys.stderr)
        return 2
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', newline='\n')
    key = 'name' if owner else 'module'
    if not os.environ.get(ENGINE_ENV) and any(item[key] == 'tests.' + name for item in result['modules'] for name in ENGINE_TESTS):
        print(f'merge_modules: WARNING: {ENGINE_TESTS[0]} is selected; without {ENGINE_ENV}=<library>/skills/prototype/assets/repo/prototype.js '
              'its freshness test skips and a stale copy of the engine passes (the full-run driver and CI set it)', file=sys.stderr)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=1))
    elif args.names:
        if owner and result['uncertain']:
            # a bare list of names cannot say that it is not enough: `python -m unittest $(… --names)` would run a narrow set
            print('merge_modules: the owner selection is uncertain, run the whole suite: ' + '; '.join(result['uncertainty']), file=sys.stderr)
            return 2
        print('\n'.join(item[key] for item in result['modules']))
    else:
        for item in result['modules']:
            print(item[key])
            for reason in item['reasons']:
                print(f'    {reason}')
        if owner:
            for reason in result['uncertainty']:
                print(f'uncertain: {reason}')
            span = 'local changes' if args.worktree and not args.base else f"{args.base}..{'working tree' if args.worktree else args.head}"
            print(f"{len(result['modules'])} modules from {result['changedFiles']} changed files ({span}){', uncertain: run the whole suite' if result['uncertain'] else ''}")
        else:
            print(f"{len(result['modules'])} modules from {result['changedFiles']} changed files ({args.base}..{args.head})")
    return 0


if __name__ == '__main__':
    sys.exit(main())
