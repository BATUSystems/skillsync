"""CORE-2120-M4 F1 (tests written before the change): the package `generator` loses its edge to `cli` (spec K4, K7, K8).

 * K4: `hooksync.doctor_findings` (with `python_command=None`, on a linked project) does not load `skillsync_workflow.cli`; `import
   skillsync_workflow.hooksync` loads neither `layers` nor `cli` and `guardhook.secret_findings` does not load `cli` (both already true before).
 * K7: no edge from a module of `generator` to `cli`, and the upward edges of `generator` are a closed list.
 * K8: every name that moves out of `cli` stays there as an alias (an `ImportFrom`, not a second definition) and is the same object as in its
   new home: `projectcfg` (layers, skills, `claude_enabled`, file helpers) or `hooksync` (closure and progress hooks).

Every probe runs in a fresh interpreter, so modules loaded by other tests do not count."""
import ast
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(HERE / 'fixtures' / 'hooksync'))
from layers_helpers import IsolatedTestCase  # noqa: E402
from tmp_paths import child, descend  # noqa: E402
import cases  # noqa: E402

PACKAGE = REPO / 'skillsync_workflow'
CLI = 'skillsync_workflow.cli'
LAYERS = 'skillsync_workflow.layers'
HOOKSYNC = 'skillsync_workflow.hooksync'

# The closure of what `hooksync` takes from `cli` (measured on the base: `measure/closure-6db542c9.json` of the run, 33 names), by new home.
MOVED = {
    'projectcfg': (
        'load_yaml', 'config_path', 'load_config', '_layers_module', 'machine_config', 'resolve_project_layers', 'config_layers', 'LAYERSET_KEY',
        'project_skills', 'expand_skills', 'available_skills', 'safe_skill_name', 'has_feature', 'SAFE_SKILL_NAME', 'WORKFLOW_SKILL',
        'LEGACY_WORKFLOW_SKILL', 'WORKFLOW_COMPANIONS', 'REMOVED_SKILL_ALIASES', 'claude_enabled',
        'read_user_text', 'json_file_text', 'add_gitignore_entries', 'ensure_claude_gitignore', 'is_tracked'),
    'hooksync': (
        'CLOSURE_HOOK', 'PROGRESS_FLAG', '_closure_script_hook', 'build_closure_hook_entry', 'build_progress_hook_entries', 'is_closure_hook',
        'is_progress_hook', 'progress_wanted', 'progress_strict'),
}

# The upward edges of `generator` that may stay (M4 cuts only `hooksync` -> `cli`); a new one is a decision, not an edit of this list.
ALLOWED_UPWARD = {('guardhook', 'delivery_mode'), ('maintenance', 'quality')}

PROBE = """import json, sys
sys.path.insert(0, sys.argv[1])
result = None
{body}
loaded = sorted(name for name in sys.modules if name == 'skillsync_workflow' or name.startswith('skillsync_workflow.'))
print(json.dumps({{'loaded': loaded, 'result': result}}))
"""


class ImportProbe(IsolatedTestCase):
    """K4: what a fresh interpreter has loaded after one call."""

    def probe(self, body, *args):
        done = subprocess.run([sys.executable, '-c', PROBE.format(body=body), str(REPO), *args], capture_output=True, text=True,
                              encoding='utf-8', timeout=180, cwd=str(self.work), env=self.subprocess_env(PYTHONDONTWRITEBYTECODE='1'))
        self.assertEqual(done.returncode, 0, done.stderr)
        data = json.loads(done.stdout.splitlines()[-1])
        return set(data['loaded']), data['result']

    def linked_project(self):
        cases.write_machine_config(self.env['SKILLSYNC_CONFIG'])
        project = child(self.work, 'linked')
        project.mkdir()
        self.manifest = {'version': 1, 'project': {'name': 'Org/M4', 'type': 'local'}, 'skills': ['feature']}
        self.write_manifest(project)
        cases.run_link(project)
        return project

    def write_manifest(self, project):
        path = descend(project, '.github/.skillsync.yaml')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yaml.safe_dump(self.manifest, sort_keys=False), encoding='utf-8')

    def test_the_probe_reports_a_planted_import(self):
        """Proof that the negative assertions below can fail."""
        loaded, _ = self.probe('import skillsync_workflow.layers\nimport skillsync_workflow.cli')
        self.assertIn(CLI, loaded)
        self.assertIn(LAYERS, loaded)

    def test_import_of_hooksync_loads_neither_layers_nor_cli(self):
        loaded, _ = self.probe('import skillsync_workflow.hooksync')
        self.assertIn(HOOKSYNC, loaded)
        self.assertEqual(sorted(loaded & {CLI, LAYERS}), [], 'importing hooksync must stay cheap')

    def test_doctor_findings_of_hooksync_does_not_load_cli(self):
        project = self.linked_project()
        self.manifest['hooks'] = {'progress_nudge': False}   # no `link` after it: the progress comparison has something to report
        self.write_manifest(project)
        loaded, found = self.probe(
            'from skillsync_workflow import hooksync\n'
            'result = hooksync.doctor_findings(sys.argv[2], json.loads(sys.argv[3]), ["feature"], python_command=None)',
            str(project), json.dumps(self.manifest))
        reasons = [reason for _, _, reason in found]
        self.assertTrue(any('progress entry' in reason for reason in reasons), reasons)   # the whole path ran, the config included
        self.assertTrue(any(level == 'info' for level, _, _ in found), found)
        self.assertNotIn(CLI, loaded, '`hooksync.doctor_findings` loads `skillsync_workflow.cli` (spec K4)')

    def test_secret_findings_of_guardhook_does_not_load_cli(self):
        project = self.linked_project()
        loaded, _ = self.probe(
            'from skillsync_workflow import guardhook\n'
            'result = guardhook.secret_findings(sys.argv[2], json.loads(sys.argv[3]))',
            str(project), json.dumps(self.manifest))
        self.assertIn(HOOKSYNC, loaded)   # the function imports it on use: the call ran
        self.assertNotIn(CLI, loaded)


def graph_report(repo):
    """The JSON report of `scripts/import_graph.py` of this checkout for the sources of `repo`."""
    done = subprocess.run([sys.executable, str(REPO / 'scripts' / 'import_graph.py'), '--repo', str(repo), '--map',
                           str(REPO / 'scripts' / 'packages.yaml'), '--json'], capture_output=True, text=True, encoding='utf-8', timeout=180)
    if not done.stdout.startswith('{'):
        raise AssertionError(f'no report ({done.returncode}): {done.stderr}')
    return json.loads(done.stdout)


def upward_of_generator(report):
    """Every upward edge of `generator`, the ones an exception of the map (`compat`) hides included."""
    return {(item['from'], item['to']) for item in report['violations'] + report['compat'] if item['from_package'] == 'generator'}


class GeneratorEdges(unittest.TestCase):
    """K7."""

    def test_no_edge_from_generator_to_cli(self):
        found = sorted(edge for edge in upward_of_generator(graph_report(REPO)) if edge[1] == 'cli')
        self.assertEqual(found, [], f'modules of `generator` import `cli`: {found}')

    def test_upward_edges_of_generator_are_the_closed_list(self):
        new = sorted(upward_of_generator(graph_report(REPO)) - ALLOWED_UPWARD)
        self.assertEqual(new, [], f'new upward edges of `generator` (allowed: {sorted(ALLOWED_UPWARD)}): {new}')

    def test_a_planted_edge_is_reported(self):
        """Proof that the two tests above can fail: a copy of the package with one lazy import of `cli` added to a module of `generator`."""
        with tempfile.TemporaryDirectory(prefix='skillsync-m4-graph-') as temp:
            copy = Path(temp) / 'skillsync_workflow'
            shutil.copytree(PACKAGE, copy, ignore=shutil.ignore_patterns('__pycache__'))
            with (copy / 'maintenance.py').open('a', encoding='utf-8') as stream:
                stream.write('\n\ndef _planted():\n    from . import cli\n    return cli\n')
            self.assertIn(('maintenance', 'cli'), upward_of_generator(graph_report(temp)))


def module_statements(tree):
    """The statements that run at import of the module: the body and the bodies of its `if`/`try`/`with`/loop statements, never of a
    function or class."""
    pending = list(tree.body)
    while pending:
        node = pending.pop(0)
        yield node
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            for field in ('body', 'orelse', 'finalbody', 'handlers', 'cases'):
                pending.extend(getattr(node, field, ()))


def module_bindings(path):
    """`(imports, definitions)`: `{name: {(source module, name there)}}` of the `from ... import` statements and the names bound at module
    level in any other way (`def`, `class`, assignment)."""
    tree = ast.parse(path.read_text(encoding='utf-8'), filename=path.name)
    imports, definitions = {}, set()
    for node in module_statements(tree):
        if isinstance(node, ast.ImportFrom):
            source = '.' * node.level + (node.module or '')
            for alias in node.names:
                imports.setdefault(alias.asname or alias.name, set()).add((source, alias.name))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            definitions.add(node.name)
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.For, ast.AsyncFor)):
            for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                definitions.update(item.id for item in ast.walk(target) if isinstance(item, ast.Name) and isinstance(item.ctx, ast.Store))
    return imports, definitions


class CliAliases(unittest.TestCase):
    """K8: the names stay in `cli` (until 2.14.0 at the earliest) as the objects of their new home."""

    def test_the_list_has_the_33_names(self):
        names = [name for group in MOVED.values() for name in group]
        self.assertEqual((len(names), len(set(names))), (33, 33))

    def test_cli_imports_every_name_and_defines_none(self):
        imports, definitions = module_bindings(PACKAGE / 'cli.py')
        for home, names in MOVED.items():
            sources = {f'.{home}', f'skillsync_workflow.{home}'}
            with self.subTest(home=home):
                own = [name for name in names if name in definitions]
                not_imported = [name for name in names
                                if not any(source in sources and original == name for source, original in imports.get(name, ()))]
                self.assertTrue(not own and not not_imported,
                                f'`cli` still defines: {own}; `cli` has no `from .{home} import` of: {not_imported}')

    def test_the_new_home_defines_every_name(self):
        for home, names in MOVED.items():
            path = PACKAGE / f'{home}.py'
            with self.subTest(module=home):
                self.assertTrue(path.is_file(), f'skillsync_workflow/{home}.py does not exist')
                definitions = module_bindings(path)[1]
                self.assertEqual([name for name in names if name not in definitions], [], f'names not defined in `{home}`')

    def test_every_alias_is_the_same_object(self):
        code = (
            'import importlib, json, sys\n'
            'sys.path.insert(0, sys.argv[1])\n'
            'from skillsync_workflow import cli\n'
            'missing = object()\n'
            'wrong = []\n'
            'for home, names in json.loads(sys.argv[2]).items():\n'
            '    try:\n'
            '        module = importlib.import_module("skillsync_workflow." + home)\n'
            '    except ModuleNotFoundError:\n'
            '        wrong.append("no module " + home)\n'
            '        continue\n'
            '    for name in names:\n'
            '        there = getattr(module, name, missing)\n'
            '        if there is missing or getattr(cli, name, missing) is not there:\n'
            '            wrong.append(home + "." + name)\n'
            'print(json.dumps(wrong))\n')
        done = subprocess.run([sys.executable, '-c', code, str(REPO), json.dumps(MOVED)], capture_output=True, text=True, encoding='utf-8',
                              timeout=180)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout.splitlines()[-1]), [], '`cli.<name>` is not the object of its new home')


if __name__ == '__main__':
    unittest.main()
