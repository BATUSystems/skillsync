"""The native module (`rust/`): one product importer (`skillsync_workflow/linesieve.py`, lazily, with a Python fallback), pinned
versions, and a workflow that builds and checks the wheel without publishing it.

Static checks, no Rust and no wheel needed. `problems_*` functions return a list of errors; the mutation tests show that
the main checks can fail. The import check does not follow a module name passed through a variable.
"""
import ast
import copy
import re
import shutil
import sys
import tomllib
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_skillsync_ci_workflows import problems_bash_syntax, problems_shell, problems_uses, triggers  # noqa: E402

MODULE = 'skillsync_native'
SCANNED = ('skillsync_workflow', 'skillsync', 'scripts', 'tests', 'library', 'layers', 'tools')
SKIPPED_DIRS = {'__pycache__', 'node_modules'}
# calls that import (or look up) a module given as a string
IMPORTERS = {'import_module', '__import__', 'find_spec', 'lazy_module', 'LazyModule', 'run_module', 'importorskip'}
SOURCE_IMPORT = re.compile(rf'\b(?:import|from)\s+{MODULE}\b')

WORKFLOW = ROOT / '.github' / 'workflows' / 'rust-wheel.yml'
RUST = ROOT / 'rust'
PATHS = ['rust/**', '.github/workflows/rust-wheel.yml', 'skillsync_workflow/linesieve.py', 'skillsync_workflow/security/**',
         'skillsync_workflow/data/leakguard-patterns.yaml', 'skillsync_workflow/data/attribution-patterns.json', 'tests/test_skillsync_native_sieve.py',
         'tests/test_skillsync_linesieve*.py', 'tests/test_skillsync_leakguard*.py', 'tests/test_skillsync_leakcheck_text.py',
         'skillsync_workflow/common.py', 'skillsync_workflow/secret_words.py', 'skillsync_workflow/mask_sieve.py', 'tests/redact_reference.py',
         'tests/perfpy_reference.py', 'tests/test_skillsync_redact*.py']
SYSTEMS = ['ubuntu-latest', 'windows-latest', 'macos-latest']
ALLOWED_USES = {'actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1', 'actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0',
                'actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9', 'actions/download-artifact@37930b1c2abaa49bbe596cd826c3c89aef350131'}
FORBIDDEN_TEXT = ('secrets.', 'pull_request_target', 'workflow_dispatch', 'maturin publish', 'maturin upload', 'cargo publish', 'uv publish', 'twine',
                  'gh release', 'id-token', 'rulesets')
RUST_COMMAND = re.compile(r'\b(?:rustup|rustc|cargo|maturin)\b')
# what the job has to do; without these a green job would prove nothing
REQUIRED = {
    'wheel': ('rustup toolchain install', 'cargo fmt --check', 'cargo clippy --locked -- -D warnings',
               'maturin build --release --locked', 'import sys, skillsync_native', 'assert sys.version_info[:2] == (3, 11)',
               'assert sys.version_info[:2] == (3, 13)'),
    # the differential job: the wheel installed, the tests of the sieve run, and a skipped test fails the job
    'differential': ('pip install "${wheels[0]}"', 'unittest -v tests.test_skillsync_native_sieve tests.test_skillsync_linesieve ',
                     'tests.test_skillsync_linesieve_native', 'skipped|\\(skipped=', 'exit 1',
                     # the masking against its frozen reference, in the same command: the wheel used, no skipped test (CORE-2120-RMASK)
                     'tests.test_skillsync_linesieve_native tests.test_skillsync_redact_differential tests.test_skillsync_redact_linear'
                     ' tests.test_skillsync_redact_sieve tests.test_skillsync_redact_native 2>&1 | tee "$RUNNER_TEMP/sieve.log"',
                     # the suites of the leak scanner with the wheel and without it, compared (R1 S6 review M1)
                     'suites="tests.test_skillsync_leakguard_differential tests.test_skillsync_leakguard tests.test_skillsync_leakguard_cli'
                     ' tests.test_skillsync_leakguard_reader tests.test_skillsync_leakguard_smoke tests.test_skillsync_leakcheck_text"',
                     '| tee "$RUNNER_TEMP/guard-1.log"', '| tee "$RUNNER_TEMP/guard-0.log"',
                     '"$RUNNER_TEMP/guard-1.log" || true; } | sort > "$RUNNER_TEMP/guard-skips-1.txt"',
                     '"$RUNNER_TEMP/guard-0.log" || true; } | sort > "$RUNNER_TEMP/guard-skips-0.txt"', 'SKILLSYNC_NATIVE=1 "$PY" -m unittest -v $suites',
                     'SKILLSYNC_NATIVE=0 "$PY" -m unittest -v $suites', 'diff -u "$RUNNER_TEMP/guard-skips-0.txt" "$RUNNER_TEMP/guard-skips-1.txt"'),
    'checksums': ('hashlib.sha256', "newline='\\n'", "assert lines, 'no wheel'"),
}
UPLOAD = {'name': 'rust-wheel-${{ matrix.os }}', 'path': 'rust/dist/*.whl', 'if-no-files-found': 'error', 'retention-days': 7}
UPLOAD_SUMS = {'name': 'rust-wheel-sha256-${{ matrix.os }}', 'path': 'wheel/SHA256SUMS-${{ matrix.os }}.txt', 'if-no-files-found': 'error', 'retention-days': 7}
MATRIX = {'wheel': {'os': SYSTEMS}, 'differential': {'os': SYSTEMS, 'python': ['3.11', '3.13']}, 'checksums': {'os': SYSTEMS}}
UPLOADS = {'wheel': [UPLOAD], 'differential': [], 'checksums': [UPLOAD_SUMS]}
SKIP_CHECK = r'(?m)^if grep -Eq \'[^\']*skipped[^\']*\' "\$RUNNER_TEMP/sieve\.log"; then echo "::error::[^"]*"; exit 1; fi$'
DOWNLOAD = {'name': 'rust-wheel-${{ matrix.os }}', 'path': 'wheel'}


def python_sources(root=ROOT):
    """Python files of the scanned roots: `*.py` and extensionless scripts with a Python shebang."""
    for name in SCANNED:
        top = root / name
        files = [top] if top.is_file() else sorted(top.rglob('*'))
        for path in files:
            if SKIPPED_DIRS & set(path.parts) or not path.is_file():
                continue
            if path.suffix == '.py':
                yield path
            elif not path.suffix:
                with open(path, 'rb') as handle:
                    first = handle.readline(200)
                if first.startswith(b'#!') and b'python' in first:
                    yield path


def native_references(source):
    """Line numbers on which the source imports the native module, statically, by name or as code in a string."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return [number for number, line in enumerate(source.splitlines(), 1) if SOURCE_IMPORT.search(line)]
    hits = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            if any(alias.name.split('.')[0] == MODULE for alias in node.names):
                hits.add(node.lineno)
        elif isinstance(node, ast.ImportFrom):
            if (node.module or '').split('.')[0] == MODULE:
                hits.add(node.lineno)
        elif isinstance(node, ast.Call):
            called = getattr(node.func, 'attr', None) or getattr(node.func, 'id', None)
            if called in IMPORTERS:
                values = [*node.args, *(keyword.value for keyword in node.keywords)]
                if any(isinstance(part, ast.Constant) and isinstance(part.value, str) and MODULE in part.value
                       for value in values for part in ast.walk(value)):
                    hits.add(node.lineno)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and SOURCE_IMPORT.search(node.value):
            hits.add(node.lineno)
    return sorted(hits)


PRODUCT_IMPORTER = 'skillsync_workflow/linesieve.py'


def importer_problems(source):
    """What is wrong with the one product importer (K8): exactly one import of the module, written as `import` (not by name in a string), inside a function,
    in the body of a `try` that has an `except` handler."""
    tree = ast.parse(source)
    imports = [node for node in ast.walk(tree) if isinstance(node, (ast.Import, ast.ImportFrom)) and (
        any(alias.name.split('.')[0] == MODULE for alias in getattr(node, 'names', [])) or (getattr(node, 'module', None) or '').split('.')[0] == MODULE)]
    if len(imports) != 1 or len(native_references(source)) != 1:
        return [f'expected exactly one import of {MODULE}, found {len(imports)} (references: {native_references(source)})']
    problems, target = [], imports[0]
    for function in (node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))):
        for node in ast.walk(function):
            if isinstance(node, ast.Try) and node.handlers and any(target is inner for item in node.body for inner in ast.walk(item)):
                return []
    problems.append('the import is not in the body of a try with a handler inside a function')
    return problems


def problems_workflow(wf, text):
    errs = []
    on = triggers(wf) or {}
    if set(on) != {'pull_request', 'push'}:
        errs.append(f'triggers: {sorted(map(str, on))}')
    if on.get('pull_request') != {'paths': PATHS}:
        errs.append(f'pull_request: {on.get("pull_request")}')
    if on.get('push') != {'branches': ['main'], 'tags': ['v*'], 'paths': PATHS}:
        errs.append(f'push: {on.get("push")}')
    if wf.get('permissions') != {'contents': 'read'}:
        errs.append(f'permissions: {wf.get("permissions")}')
    errs.extend(f'forbidden text: {word}' for word in FORBIDDEN_TEXT if word in text)
    # the parsed document has no comments: any other way of reaching the secrets context is caught here
    if re.search(r'\bsecrets\b', yaml.safe_dump(wf)):
        errs.append('secrets are referenced')
    jobs = wf.get('jobs', {})
    if list(jobs) != list(REQUIRED):
        errs.append(f'jobs: {list(jobs)}')
    for name, job in jobs.items():
        if 'permissions' in job or 'environment' in job:
            errs.append(f'{name}: job permissions or environment')
        if job.get('strategy', {}).get('matrix') != MATRIX.get(name):
            errs.append(f'{name}: matrix {job.get("strategy", {}).get("matrix")}')
        if job.get('runs-on') != '${{ matrix.os }}':
            errs.append(f'{name}: runs-on {job.get("runs-on")}')
        if any({'if', 'continue-on-error'} & set(part) for part in [job, *job.get('steps', [])]):
            errs.append(f'{name}: a condition or continue-on-error can hide a failure')
        runs = '\n'.join(step.get('run', '') for step in job.get('steps', []))
        errs.extend(f'{name}: missing command: {command}' for command in REQUIRED.get(name, ()) if command not in runs)
        uploads = [step.get('with') for step in job.get('steps', []) if step.get('uses', '').startswith('actions/upload-artifact@')]
        if uploads != UPLOADS.get(name):
            errs.append(f'{name}: upload {uploads}')
        downloads = [step.get('with') for step in job.get('steps', []) if step.get('uses', '').startswith('actions/download-artifact@')]
        if downloads != ([] if name == 'wheel' else [DOWNLOAD]):
            errs.append(f'{name}: download {downloads}')
        if name == 'differential':
            tests = [step for step in job.get('steps', []) if 'tests.test_skillsync_native_sieve' in step.get('run', '')]
            if len(tests) != 1 or tests[0].get('env', {}).get('SKILLSYNC_NATIVE') != '1':
                errs.append('differential: the tests of the sieve must run once, with SKILLSYNC_NATIVE=1')
            script = tests[0].get('run', '') if tests else ''
            # whole, uncommented lines: a comment or a dead branch must not pass for the check
            if not re.search(r'(?m)^set -o pipefail$', script):
                errs.append('differential: the pipe into tee must run with pipefail')
            if not re.search(SKIP_CHECK, script):
                errs.append('differential: a skipped test must fail the job')
            guard = [step for step in job.get('steps', []) if '$suites' in step.get('run', '')]
            guard_script = guard[0].get('run', '') if len(guard) == 1 else ''
            if not guard_script or 'SKILLSYNC_NATIVE' in guard[0].get('env', {}):
                errs.append('differential: the suites of the leak scanner must run once, with the wheel and without it')
            if not re.search(r'(?m)^set -o pipefail$', guard_script):
                errs.append('differential: the suites of the leak scanner must run with pipefail')
            if not re.search(r'(?m)^if ! diff -u "\$RUNNER_TEMP/guard-skips-0\.txt" "\$RUNNER_TEMP/guard-skips-1\.txt"; then echo "::error::[^"]*"; exit 1; fi$',
                             guard_script):
                errs.append('differential: the skipped tests of the leak scanner must be the same with the wheel and without it')
        if job.get('timeout-minutes') != (40 if name == 'differential' else 20):
            errs.append(f'{name}: timeout {job.get("timeout-minutes")}')
        for step in job.get('steps', []):
            uses = step.get('uses')
            if uses and uses not in ALLOWED_USES:
                errs.append(f'{name}: action outside the list: {uses}')
            if uses and uses.startswith('actions/checkout@') and step.get('with', {}).get('persist-credentials') is not False:
                errs.append(f'{name}: checkout keeps the credentials')
            if RUST_COMMAND.search(step.get('run', '')) and step.get('working-directory') != 'rust':
                errs.append(f'{name}/{step.get("name")}: Rust command outside rust/ (the toolchain file would be ignored)')
    return errs + problems_uses({'rust-wheel.yml': wf}) + problems_shell(wf, 'rust-wheel.yml')


def toml(path):
    with open(path, 'rb') as handle:
        return tomllib.load(handle)


def load_workflow():
    text = WORKFLOW.read_text(encoding='utf-8')
    return yaml.safe_load(text), text


class OneLazyImporterTests(unittest.TestCase):
    def test_no_source_imports_the_native_module(self):
        files = list(python_sources())
        names = {path.relative_to(ROOT).as_posix() for path in files}
        # the scan is not empty and reaches every kind of source
        self.assertTrue({'skillsync', 'skillsync_workflow/cli.py', 'scripts/ci_plan.py', 'tests/test_skillsync_native_scaffold.py',
                         'library/hooks/guard-commands.py'} <= names, sorted(names)[:20])
        # the sieve tests import the module on purpose (skipped where no wheel is installed); the product has exactly one importer (K8)
        own = {Path(__file__).resolve(), (ROOT / 'tests' / 'test_skillsync_native_sieve.py').resolve(), (ROOT / PRODUCT_IMPORTER).resolve()}
        hits = [f'{path.relative_to(ROOT).as_posix()}:{line}' for path in files if path.resolve() not in own
                for line in native_references(path.read_text(encoding='utf-8', errors='replace'))]
        self.assertEqual(hits, [], f'{MODULE} is optional; only {PRODUCT_IMPORTER} may import it, lazily and with a Python fallback')

    def test_the_one_product_importer_imports_lazily_in_a_try(self):
        source = (ROOT / PRODUCT_IMPORTER).read_text(encoding='utf-8')
        self.assertEqual(importer_problems(source), [])

    def test_the_importer_check_can_fail(self):
        good = f'def load():\n    try:\n        import {MODULE}\n    except ImportError:\n        return None\n    return {MODULE}\n'
        self.assertEqual(importer_problems(good), [])
        for name, source in (('a second importer', good + good.replace('load', 'again')),
                             ('a module level import', f'import {MODULE}\n' + good),
                             ('an import with no try', f'def load():\n    import {MODULE}\n    return {MODULE}\n'),
                             ('a try with no handler', f'def load():\n    try:\n        import {MODULE}\n    finally:\n        pass\n'),
                             ('an import in the handler', f'def load():\n    try:\n        pass\n    except ImportError:\n        import {MODULE}\n'),
                             ('no import at all', 'def load():\n    return None\n'),
                             ('a dynamic import', f'import importlib\ndef load():\n    try:\n        return importlib.import_module("{MODULE}")\n    except ImportError:\n        return None\n')):
            with self.subTest(case=name):
                self.assertTrue(importer_problems(source), name)

    def test_the_import_check_can_fail(self):
        for source in (f'import {MODULE}', f'from {MODULE} import x', f'import os, {MODULE} as n',
                       f'import importlib\nimportlib.import_module("{MODULE}")', f'__import__("{MODULE}")',
                       f'from importlib.util import find_spec\nfind_spec("{MODULE}")', f'lazy_module("{MODULE}")',
                       f'@skipUnless(find_spec(name="{MODULE}"), "x")\ndef test_x():\n    pass',
                       f'run([python, "-c", "import {MODULE}"])', f'import {MODULE}\nthis is not python ('):
            with self.subTest(source=source):
                self.assertTrue(native_references(source))
        self.assertEqual(native_references(f'# import {MODULE}\nNAME = "{MODULE}"\nimport skillsync_workflow'), [])


class ManifestTests(unittest.TestCase):
    def test_versions_are_pinned_and_the_package_cannot_be_published(self):
        cargo = toml(RUST / 'Cargo.toml')
        self.assertEqual(cargo['package']['version'], '0.0.0')
        self.assertIs(cargo['package']['publish'], False)
        self.assertEqual(cargo['lib'], {'name': MODULE, 'crate-type': ['cdylib']})
        self.assertEqual(cargo['dependencies'], {'pyo3': {'version': '=0.30.1', 'features': ['abi3-py311']}, 'aho-corasick': '=1.1.5'})
        locked = {(package['name'], package['version']) for package in toml(RUST / 'Cargo.lock')['package']}
        self.assertIn(('pyo3', '0.30.1'), locked)
        self.assertEqual(toml(RUST / 'rust-toolchain.toml')['toolchain']['channel'], '1.97.1')

    def test_the_native_project_is_separate_from_the_main_package(self):
        native, main = toml(RUST / 'pyproject.toml'), toml(ROOT / 'pyproject.toml')
        self.assertEqual(native['build-system'], {'requires': ['maturin==1.16.0'], 'build-backend': 'maturin'})
        self.assertIn('Private :: Do Not Upload', native['project']['classifiers'])
        self.assertEqual(native['project']['requires-python'], main['project']['requires-python'])
        self.assertEqual(main['build-system']['build-backend'], 'hatchling.build')
        self.assertEqual(main['project']['dependencies'], ['PyYAML>=6'])
        # "pyproject.toml" in `include` would also take rust/pyproject.toml into the source distribution
        self.assertEqual(main['tool']['hatch']['build']['targets']['sdist']['exclude'], ['/rust'])


class WorkflowTests(unittest.TestCase):
    def test_the_workflow_only_builds_a_wheel(self):
        wf, text = load_workflow()
        self.assertEqual(problems_workflow(wf, text), [])

    def test_the_workflow_pins_the_same_maturin_as_the_project(self):
        _wf, text = load_workflow()
        required = toml(RUST / 'pyproject.toml')['build-system']['requires']
        self.assertEqual(re.findall(r'maturin==[0-9.]+', text), required)

    @unittest.skipUnless(shutil.which('bash'), 'brak bash w PATH: nie można uruchomić bash -n')
    def test_embedded_bash_syntax(self):
        wf, _text = load_workflow()
        self.assertEqual(problems_bash_syntax({'rust-wheel.yml': wf}, shutil.which('bash')), [])

    def test_the_workflow_checks_can_fail(self):
        wf, text = load_workflow()
        steps = lambda changed: changed['jobs']['wheel']['steps']
        mutations = {
            'extra trigger': lambda w: triggers(w).update(workflow_dispatch=None),
            'wider paths': lambda w: triggers(w)['pull_request'].pop('paths'),
            'push without tags': lambda w: triggers(w)['push'].pop('tags'),
            'write permission': lambda w: w.update(permissions={'contents': 'write'}),
            'job permission': lambda w: w['jobs']['wheel'].update(permissions={'contents': 'write'}),
            'second job': lambda w: w['jobs'].update(publish={'runs-on': 'ubuntu-latest', 'steps': []}),
            'no differential job': lambda w: w['jobs'].pop('differential'),
            'one Python only': lambda w: w['jobs']['differential']['strategy']['matrix'].update(python=['3.11']),
            'skips allowed': lambda w: w['jobs']['differential']['steps'].pop(),
            'sieve not required': lambda w: w['jobs']['differential']['steps'][-1]['env'].update(SKILLSYNC_NATIVE='0'),
            'condition on the tests': lambda w: w['jobs']['differential']['steps'][-1].update({'if': "github.ref == 'x'"}),
            'download of another artifact': lambda w: w['jobs']['differential']['steps'][2]['with'].update(name='x'),
            'extra upload': lambda w: w['jobs']['checksums']['steps'].append({'uses': 'actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9', 'with': {'name': 'y'}}),
            'no sums': lambda w: w['jobs']['checksums']['steps'][-2].update(run='true'),
            'no pipefail': lambda w: w['jobs']['differential']['steps'][-1].update(run=w['jobs']['differential']['steps'][-1]['run'].replace('set -o pipefail', 'true')),
            'failure hidden after the check': lambda w: w['jobs']['differential']['steps'][-1].update(
                run=w['jobs']['differential']['steps'][-1]['run'].replace('if grep -Eq ', 'if false; then :; fi # if grep -Eq ')),
            'masking not compared': lambda w: w['jobs']['differential']['steps'][-1].update(
                run=w['jobs']['differential']['steps'][-1]['run'].replace(' tests.test_skillsync_redact_differential', '')),
            'masking outside the paths': lambda w: triggers(w)['pull_request']['paths'].remove('skillsync_workflow/mask_sieve.py'),
            'leak scanner suites dropped': lambda w: w['jobs']['differential']['steps'].pop(-2),
            'leak scanner skips not compared': lambda w: w['jobs']['differential']['steps'][-2].update(
                run=w['jobs']['differential']['steps'][-2]['run'].replace('if ! diff -u ', 'if false && diff -u ')),
            'leak scanner suites without the wheel only': lambda w: w['jobs']['differential']['steps'][-2].update(env={'PYTHONPATH': 'tests', 'SKILLSYNC_NATIVE': '0'}),
            'fewer systems': lambda w: w['jobs']['wheel']['strategy'].update(matrix={'os': SYSTEMS[:1]}),
            'new action': lambda w: steps(w).append({'uses': 'pypa/gh-action-pypi-publish@v1'}),
            'credentials kept': lambda w: steps(w)[0]['with'].pop('persist-credentials'),
            'cargo at the root': lambda w: steps(w).append({'name': 'x', 'run': 'cargo build'}),
            'one runner': lambda w: w['jobs']['wheel'].update({'runs-on': 'ubuntu-latest'}),
            'ignored failure': lambda w: steps(w)[3].update({'continue-on-error': True}),
            'skipped job': lambda w: w['jobs']['wheel'].update({'if': False}),
            'no lint': lambda w: steps(w)[3].update(run='cargo fmt --check'),
            'build without the lock': lambda w: steps(w)[4].update(run=steps(w)[4]['run'].replace(' --locked', '')),
            'no upload': lambda w: steps(w).pop(),
            'longer retention': lambda w: steps(w)[-1]['with'].update({'retention-days': 90}),
            'secrets in env': lambda w: w['jobs']['wheel'].update(env={'ALL': '${{ toJSON(secrets) }}'}),
        }
        for name, mutate in mutations.items():
            with self.subTest(mutation=name):
                changed = copy.deepcopy(wf)
                mutate(changed)
                self.assertTrue(problems_workflow(changed, text))
        for word in FORBIDDEN_TEXT:
            with self.subTest(forbidden=word):
                self.assertTrue(problems_workflow(wf, f'{text}\n# {word}'))


if __name__ == '__main__':
    unittest.main()
