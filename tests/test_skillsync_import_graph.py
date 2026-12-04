"""`scripts/import_graph.py` and `scripts/packages.yaml`: the package map and the report of the package boundaries.

The hard failures (a module in no package or in two, a violating edge of a `strict` package, unusable input) are shown on a small fake
package in a temporary directory; the last class checks that the real map covers every module of the real package. The number of
violating edges and the size of the largest component of the real code are a report, so no test pins them.
"""
import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
import import_graph  # noqa: E402
from tmp_paths import descend  # noqa: E402

SCRIPT = ROOT / 'scripts' / 'import_graph.py'
PACKAGE = 'skillsync_workflow'


def run_script(*args):
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, encoding='utf-8', timeout=120)


def package_map(low=('__init__', 'low*'), high=('high*',), strict=()):
    return {'version': 1, 'strict': list(strict), 'packages': [{'id': 'base', 'modules': list(low)}, {'id': 'top', 'modules': list(high)}]}


class FakeRepo(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix='skillsync-graph-')
        self.addCleanup(directory.cleanup)
        self.repo = Path(directory.name)
        self.map_file = self.repo / 'packages.yaml'

    def write(self, modules):
        """`{path inside the package: text}`."""
        for name, text in {'__init__.py': '', **modules}.items():
            path = descend(self.repo, f'{PACKAGE}/{name}')
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding='utf-8')

    def report(self, data=None):
        self.map_file.write_text(yaml.safe_dump(data or package_map()), encoding='utf-8')
        return import_graph.build_report(self.repo, import_graph.load_map(self.map_file))

    def cli(self, data=None, *extra):
        self.map_file.write_text(yaml.safe_dump(data or package_map()), encoding='utf-8')
        return run_script('--repo', str(self.repo), '--map', str(self.map_file), *extra)

    def edges(self):
        graph = import_graph.build_graph(self.repo)
        return {(import_graph.short(source), import_graph.short(target)): lazy for (source, target), lazy in graph['edges'].items()}, graph['unresolved']


class MapFailures(FakeRepo):
    def test_a_complete_map_is_exit_0(self):
        self.write({'low.py': '', 'high.py': 'from . import low\n'})
        done = self.cli(None, '--json')
        self.assertEqual(done.returncode, 0, done.stderr)
        report = json.loads(done.stdout)
        self.assertEqual((report['schema'], report['modules'], report['edges'], report['lazy_edges'], report['violation_count']), (1, 3, 1, 0, 0))
        self.assertEqual((report['unassigned'], report['duplicated'], report['unused_patterns']), ([], [], []))

    def test_a_module_in_no_package_is_exit_1_and_the_report_is_still_written(self):
        self.write({'low.py': '', 'high.py': '', 'stray.py': '', 'sub/__init__.py': '', 'sub/inner.py': ''})
        output = self.repo / 'report.json'
        done = self.cli(None, '--output', str(output))
        self.assertEqual(done.returncode, 1, done.stdout)
        for name in ('stray', 'sub', 'sub.inner'):
            self.assertIn(f'module {name} is in no package: add it to scripts/packages.yaml', done.stderr)
        self.assertEqual(json.loads(output.read_text(encoding='utf-8'))['unassigned'], ['stray', 'sub', 'sub.inner'])

    def test_a_module_in_two_packages_is_exit_1(self):
        self.write({'low.py': '', 'high.py': ''})
        done = self.cli(package_map(high=('high*', 'low')), '--json')
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertEqual(json.loads(done.stdout)['duplicated'], [{'module': 'low', 'packages': ['base', 'top']}])
        self.assertIn('module low is in more than one package (base, top)', done.stderr)

    def test_two_patterns_of_one_package_are_not_a_duplicate_and_a_stale_pattern_is_listed(self):
        self.write({'low.py': '', 'high.py': ''})
        report = self.report(package_map(low=('__init__', 'low', 'low*', 'gone')))
        self.assertEqual(report['duplicated'], [])
        self.assertEqual(report['unused_patterns'], [{'package': 'base', 'pattern': 'gone'}])

    def test_unusable_input_is_exit_2(self):
        self.write({'low.py': ''})
        cases = {'version': {'version': 2, 'packages': [{'id': 'base', 'modules': ['*']}]},
                 'packages': {'version': 1, 'packages': []},
                 'modules': {'version': 1, 'packages': [{'id': 'base', 'modules': []}]},
                 'used twice': {'version': 1, 'packages': [{'id': 'base', 'modules': ['*']}, {'id': 'base', 'modules': ['x']}]},
                 'strict': package_map(strict=('nonexistent',))}
        for message, data in cases.items():
            with self.subTest(message=message):
                done = self.cli(data)
                self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
                self.assertIn(message, done.stderr)
        self.map_file.write_text('version: [1\n', encoding='utf-8')
        for map_file in (self.map_file, self.repo / 'missing.yaml'):
            with self.subTest(map_file=map_file.name):
                done = run_script('--repo', str(self.repo), '--map', str(map_file))
                self.assertEqual(done.returncode, 2)
                self.assertIn('cannot read the map', done.stderr)
        self.assertEqual(run_script('--no-such-option').returncode, 2)

    def test_a_parse_error_is_exit_2_with_the_file(self):
        self.write({'low.py': 'def (:\n'})
        done = self.cli()
        self.assertEqual(done.returncode, 2)
        self.assertIn('cannot parse skillsync_workflow/low.py', done.stderr)

    def test_a_missing_package_directory_and_an_unwritable_output_are_exit_2(self):
        done = self.cli()
        self.assertEqual(done.returncode, 2)
        self.assertIn('is not a directory', done.stderr)
        self.write({'low.py': '', 'high.py': ''})
        done = self.cli(None, '--output', str(self.repo / 'no' / 'report.json'))
        self.assertEqual(done.returncode, 2)
        self.assertIn('import_graph:', done.stderr)


class Boundaries(FakeRepo):
    def test_an_upward_edge_is_only_reported(self):
        self.write({'low.py': 'from . import high\n', 'high.py': 'from .low import VALUE\n'})
        done = self.cli(None, '--json')
        self.assertEqual(done.returncode, 0, done.stderr)
        report = json.loads(done.stdout)
        self.assertEqual(report['violations'], [{'from': 'low', 'to': 'high', 'from_package': 'base', 'to_package': 'top', 'lazy': False}])
        self.assertEqual(report['violations_by_pair'], [{'from_package': 'base', 'to_package': 'top', 'count': 1}])
        self.assertEqual((report['violation_count'], report['strict_violation_count']), (1, 0))

    def test_strict_fails_on_an_upward_edge(self):
        self.write({'low.py': 'from . import high\n', 'high.py': ''})
        done = self.cli(package_map(strict=('base',)))
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn('strict package base: low imports high (top)', done.stderr)
        self.assertIn('### Failures', done.stdout)

    def test_strict_counts_lazy_edges_too(self):
        forms = {'in a function': 'def use():\n    from . import high\n',
                 'lazy_module': "from .lazymod import lazy_module\nhigh = lazy_module(f'{__package__}.high')\n",
                 'import_module': "import importlib\n\ndef use():\n    importlib.import_module('.high', __package__)\n"}
        for form, text in forms.items():
            with self.subTest(form=form):
                self.write({'low.py': text, 'lazymod.py': '', 'high.py': ''})
                done = self.cli(package_map(low=('__init__', 'low', 'lazymod'), strict=('base',)), '--json')
                self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
                self.assertEqual(json.loads(done.stdout)['strict_violation_count'], 1)
                self.assertIn('strict package base: low imports high (top) lazily', done.stderr)

    def test_strict_does_not_count_downward_edges_or_edges_of_other_packages(self):
        self.write({'low.py': '', 'high.py': 'from . import low\n'})
        self.assertEqual(self.cli(package_map(strict=('top', 'base'))).returncode, 0)
        self.write({'low.py': 'from . import high\n', 'high.py': 'from . import low\n'})
        self.assertEqual(self.cli(package_map(strict=('top',))).returncode, 0)

    def test_the_largest_component_and_the_share_of_each_package(self):
        self.write({'low.py': 'from . import high\n', 'high.py': 'def use():\n    from . import high_two\n', 'high_two.py': 'from . import low\n',
                    'high_alone.py': 'from . import low\n', 'low_a.py': 'from . import low_b\n', 'low_b.py': 'from . import low_a\n'})
        report = self.report()
        self.assertEqual(report['largest_component'], {'modules': 3, 'lines': 4, 'names': ['high', 'high_two', 'low']})
        sizes = {item['id']: item for item in report['packages']}
        self.assertEqual(sizes['base'], {'id': 'base', 'modules': 4, 'lines': 3, 'component_modules': 1, 'component_lines': 1, 'component_share': 0.25})
        self.assertEqual(sizes['top'], {'id': 'top', 'modules': 3, 'lines': 4, 'component_modules': 2, 'component_lines': 3, 'component_share': 0.75})

    def test_without_a_cycle_there_is_no_component(self):
        self.write({'low.py': '', 'high.py': 'from . import low\n'})
        self.assertEqual(self.report()['largest_component'], {'modules': 0, 'lines': 0, 'names': []})

    def test_the_summary_and_the_json_files_are_written_together(self):
        self.write({'low.py': 'from . import high\n', 'high.py': 'name = "x"\n\nimport importlib\nimportlib.import_module(name)\n'})
        output, summary = self.repo / 'graph.json', self.repo / 'graph.md'
        done = self.cli(None, '--output', str(output), '--summary', str(summary))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(output.read_text(encoding='utf-8'))['schema'], 1)
        text = summary.read_text(encoding='utf-8')
        self.assertEqual(text, done.stdout)
        self.assertIn('| base | top | 1 |', text)
        self.assertIn('- `skillsync_workflow/high.py:4`: `importlib.import_module(name)`', text)


class Edges(FakeRepo):
    def test_static_forms_and_which_of_them_are_lazy(self):
        self.write({'low.py': 'VALUE = 1\n', 'low_b.py': '', 'low_c.py': '', 'low_d.py': '', 'low_e.py': '', 'sub/__init__.py': 'from .. import low\n',
                    'sub/inner.py': 'from ..low import VALUE\nfrom . import missing\n',
                    'high.py': ('import skillsync_workflow.low\nfrom skillsync_workflow import low_b\nfrom . import high, __version__\n'
                                'try:\n    from . import low_c\nexcept ImportError:\n    pass\n'
                                'class Box:\n    from . import low_d\n'
                                'from . import low_e\ndef use():\n    from . import low_e\n'
                                'import os\nfrom json import loads\n')})
        edges, unresolved = self.edges()
        self.assertEqual(edges, {('high', 'low'): False, ('high', 'low_b'): False, ('high', '__init__'): False, ('high', 'low_c'): True,
                                 ('high', 'low_d'): True, ('high', 'low_e'): True, ('sub', 'low'): False, ('sub.inner', 'low'): False,
                                 ('sub.inner', 'sub'): False})
        self.assertEqual(unresolved, [])

    def test_a_name_written_in_the_call_is_an_edge(self):
        self.write({'low_a.py': '', 'low_b.py': '', 'low_c.py': '', 'low_d.py': '', 'low_e.py': '', 'low_f.py': '', 'low_g.py': '', 'low_h.py': '',
                    'sub/__init__.py': "from importlib import import_module\nimport_module(f'{__name__}.inner')\n", 'sub/inner.py': '',
                    'high.py': ("import importlib\nfrom importlib import import_module as load\nfrom .lazymod import lazy_module\n"
                                "a = importlib.import_module('skillsync_workflow.low_a')\n"
                                "b = lazy_module(f'{__package__}.low_b')\n"
                                "c = importlib.import_module('.low_c', __package__)\n"
                                "def use():\n    return load(__package__ + '.low_d')\n"
                                "try:\n    e = importlib.import_module(name='.low_e', package=__package__)\nexcept ImportError:\n    e = None\n"
                                "f = importlib.import_module('..low_f', __name__) if __package__ else None\n"
                                "g = lazy_module('skillsync_workflow.low_g')\n"
                                "h = lambda: importlib.import_module('.low_h', __package__)\n"
                                "importlib.import_module('json')\n"),
                    'lazymod.py': ''})
        edges, unresolved = self.edges()
        self.assertEqual(unresolved, [])
        self.assertEqual({key: lazy for key, lazy in edges.items() if key[0] == 'high'},
                         {('high', 'lazymod'): False, ('high', 'low_a'): False, ('high', 'low_b'): True, ('high', 'low_c'): False,
                          ('high', 'low_d'): True, ('high', 'low_e'): True, ('high', 'low_f'): False, ('high', 'low_g'): True,
                          ('high', 'low_h'): True})
        self.assertIs(edges[('sub', 'sub.inner')], False)

    def test_a_name_from_a_variable_gives_no_edge_and_is_listed_with_file_and_line(self):
        calls = ["import_module(name)",
                 "import_module(f'{__name__}.{name}')",
                 "import_module(__package__ + name)",
                 "import_module(__name__)",
                 "import_module('.low', anchor)",
                 "import_module('.low')",
                 "import_module(f'{__package__!r}.low')",
                 "lazy_module('.low')",
                 "import_module('skillsync_workflow.no_such_module')"]
        header = "from importlib import import_module\nname = anchor = 'low'\n"
        self.write({'low.py': '', 'high.py': header + ''.join(f'{call}\n' for call in calls)})
        edges, unresolved = self.edges()
        self.assertEqual(edges, {})
        self.assertEqual([(item['file'], item['line']) for item in unresolved],
                         [('skillsync_workflow/high.py', line) for line in range(3, 3 + len(calls))])
        self.assertEqual(unresolved[1]['expression'], "import_module(f'{__name__}.{name}')")
        self.assertEqual(self.report()['unresolved'], unresolved)

    def test_the_analysed_package_is_not_imported(self):
        self.write({'low.py': 'raise SystemExit(7)\n', 'high.py': 'from . import low\n', '__init__.py': 'raise SystemExit(7)\n'})
        done = self.cli()
        self.assertEqual(done.returncode, 0, done.stderr)


class RealRepository(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.package_map = import_graph.load_map(ROOT / 'scripts' / 'packages.yaml')
        cls.report = import_graph.build_report(ROOT, cls.package_map)

    def test_every_module_is_in_exactly_one_package(self):
        self.assertEqual(import_graph.problems(self.report), [])
        files = list((ROOT / PACKAGE).rglob('*.py'))
        self.assertEqual(self.report['modules'], len(files))
        self.assertEqual(sum(item['modules'] for item in self.report['packages']), len(files))

    def test_the_packages_are_the_layers_in_order(self):
        self.assertEqual([package['id'] for package in self.package_map['packages']],
                         ['kernel', 'security', 'generator', 'workflow', 'testing', 'prototypes', 'dashboard', 'cli'])

    def test_the_command_line_reports_the_real_repository(self):
        done = run_script('--json')
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout), self.report)

    def test_the_kernel_owns_the_machine_config_and_the_secret_words(self):
        """CORE-2600-M0B: `common`, `i18n` and `limits` reach neither the profiles nor the machine config path through the generator.
        The lazy edge `common` -> `project_context` (the old names) is the only upward one the kernel has."""
        kernel = self.package_map['packages'][0]
        self.assertEqual(kernel['id'], 'kernel')
        self.assertLessEqual({'machine_config', 'secret_words'}, set(kernel['modules']))
        upward = {(item['from'], item['to']) for item in self.report['violations'] if item['from_package'] == 'kernel'}
        self.assertEqual(upward, {('common', 'project_context')})

    def test_a_module_taken_out_of_the_real_map_fails(self):
        data = copy.deepcopy(self.package_map)
        data['version'] = 1
        data['packages'][0]['modules'].remove('common')
        with tempfile.TemporaryDirectory(prefix='skillsync-graph-') as directory:
            map_file = Path(directory) / 'packages.yaml'
            map_file.write_text(yaml.safe_dump(data), encoding='utf-8')
            done = run_script('--map', str(map_file))
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn('module common is in no package', done.stderr)


if __name__ == '__main__':
    unittest.main()
