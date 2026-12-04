"""The native module scaffold (`rust/`): nothing depends on it, and its workflow only builds a wheel.

Static checks, no Rust and no wheel needed. `problems_*` functions return a list of errors; the mutation tests show that
each check can fail. When the product starts to use the module, the import check changes together with the Python fallback.
"""
import ast
import copy
import re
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
PATHS = ['rust/**', '.github/workflows/rust-wheel.yml']
SYSTEMS = ['ubuntu-latest', 'windows-latest', 'macos-latest']
ALLOWED_USES = {'actions/checkout@v4', 'actions/setup-python@v5', 'actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9'}
FORBIDDEN_TEXT = ('secrets.', 'pull_request_target', 'workflow_dispatch', 'maturin publish', 'maturin upload', 'cargo publish', 'twine',
                  'gh release', 'id-token', 'rulesets')
RUST_COMMAND = re.compile(r'\b(?:rustup|rustc|cargo|maturin)\b')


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
    jobs = wf.get('jobs', {})
    if list(jobs) != ['wheel']:
        errs.append(f'jobs: {list(jobs)}')
    for name, job in jobs.items():
        if 'permissions' in job or 'environment' in job:
            errs.append(f'{name}: job permissions or environment')
        if job.get('strategy', {}).get('matrix') != {'os': SYSTEMS}:
            errs.append(f'{name}: matrix {job.get("strategy", {}).get("matrix")}')
        if job.get('timeout-minutes') != 20:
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


class NothingDependsOnTheModuleTests(unittest.TestCase):
    def test_no_source_imports_the_native_module(self):
        files = list(python_sources())
        names = {path.relative_to(ROOT).as_posix() for path in files}
        # the scan is not empty and reaches every kind of source
        self.assertTrue({'skillsync', 'skillsync_workflow/cli.py', 'scripts/ci_plan.py', 'tests/test_skillsync_native_scaffold.py',
                         'library/hooks/guard-commands.py'} <= names, sorted(names)[:20])
        own = Path(__file__).resolve()
        hits = [f'{path.relative_to(ROOT).as_posix()}:{line}' for path in files if path.resolve() != own
                for line in native_references(path.read_text(encoding='utf-8', errors='replace'))]
        self.assertEqual(hits, [], f'{MODULE} is optional and unused; an import needs a Python fallback and a change of this test')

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
        self.assertEqual(cargo['dependencies'], {'pyo3': {'version': '=0.30.1', 'features': ['abi3-py311']}})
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

    def test_embedded_bash_syntax(self):
        # a hosted system without bash cannot run `bash -n`; the check then passes vacuously instead of adding a skip
        import shutil
        wf, _text = load_workflow()
        bash = shutil.which('bash')
        if bash and sys.platform != 'win32':
            self.assertEqual(problems_bash_syntax({'rust-wheel.yml': wf}, bash), [])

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
            'fewer systems': lambda w: w['jobs']['wheel']['strategy'].update(matrix={'os': SYSTEMS[:1]}),
            'new action': lambda w: steps(w).append({'uses': 'pypa/gh-action-pypi-publish@v1'}),
            'credentials kept': lambda w: steps(w)[0]['with'].pop('persist-credentials'),
            'cargo at the root': lambda w: steps(w).append({'name': 'x', 'run': 'cargo build'}),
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
