"""`scripts/import_graph.py` and `scripts/packages.yaml`: the package map and the report of the package boundaries.

The hard failures (a module in no package or in two, a violating edge of a `strict` package, a `compat` entry without an edge, unusable
input) are shown on a small fake package in a temporary directory. The last two classes check the real map on the real package (every
module is in it, the kernel is strict, the list of `compat` exceptions is closed) and on a mutated copy of it. The size of the largest
component is a report; the number of violating edges has only a ceiling.
"""
import ast
import copy
import json
import shutil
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


def package_map(low=('__init__', 'low*'), high=('high*',), strict=(), compat=None):
    data = {'version': 1, 'strict': list(strict), 'packages': [{'id': 'base', 'modules': list(low)}, {'id': 'top', 'modules': list(high)}]}
    if compat is not None:
        data['compat'] = [{'from': source, 'to': target} for source, target in compat]
    return data


IN_A_FUNCTION = 'def use():\n    from . import high\n'
UPWARD = {'from': 'low', 'to': 'high', 'from_package': 'base', 'to_package': 'top', 'lazy': True}
SECURITY_EXCEPTION = {'from': 'security.leakguard', 'to': 'layers'}
SECURITY_COMPAT = {**SECURITY_EXCEPTION, 'from_package': 'security', 'to_package': 'generator', 'lazy': True}
# the edge that was the one exception of the real map until the registry of providers (CORE-2130 A2, D8)
QUALITY_IDENTITY = {'from': 'quality', 'to': 'dashboard.identity', 'from_package': 'workflow', 'to_package': 'dashboard'}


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
        done = self.cli(package_map(low=('__init__', 'low'), high=('high*', 'low')), '--json')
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


class Compat(FakeRepo):
    """`compat`: the closed exceptions for an upward edge made only by imports that run on use."""

    def mapping(self, compat=(('low', 'high'),)):
        return package_map(strict=('base',), compat=compat)

    def test_a_deferred_edge_is_listed_apart_and_is_in_no_violation_and_no_component(self):
        self.write({'low.py': IN_A_FUNCTION, 'high.py': 'from . import low\n'})
        done = self.cli(self.mapping(), '--json')
        self.assertEqual(done.returncode, 0, done.stderr)
        report = json.loads(done.stdout)
        self.assertEqual(report['compat'], [UPWARD])
        self.assertEqual((report['violations'], report['violation_count'], report['strict_violation_count'], report['violations_by_pair']), ([], 0, 0, []))
        self.assertEqual(report['unused_compat'], [])
        self.assertEqual(report['largest_component'], {'modules': 0, 'lines': 0, 'names': []})
        self.assertEqual((report['edges'], report['lazy_edges']), (2, 1))   # still an edge of the graph

    def test_lazy_module_is_deferred_too(self):
        self.write({'low.py': "from .lazymod import lazy_module\nhigh = lazy_module(f'{__package__}.high')\n", 'lazymod.py': '', 'high.py': ''})
        report = self.report(package_map(low=('__init__', 'low', 'lazymod'), strict=('base',), compat=(('low', 'high'),)))
        self.assertEqual((report['violations'], report['compat']), ([], [UPWARD]))

    def test_the_summary_lists_the_exceptions(self):
        self.write({'low.py': IN_A_FUNCTION, 'high.py': ''})
        done = self.cli(self.mapping())
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('- compat edges (outside the violations and the component): 1', done.stdout)
        self.assertIn('  - low -> high (base -> top)', done.stdout)

    def test_an_import_that_runs_with_the_module_is_not_covered(self):
        forms = {'a statement of the module': 'from . import high\n',
                 'try': 'try:\n    from . import high\nexcept ImportError:\n    pass\n',
                 'if': 'if True:\n    from . import high\n',
                 'a class body': 'class Box:\n    from . import high\n',
                 'import_module': "import importlib\nhigh = importlib.import_module('.high', __package__)\n",
                 'also in a function': 'from . import high\n' + IN_A_FUNCTION,
                 'a function first': IN_A_FUNCTION + 'if True:\n    from . import high\n'}
        for form, text in forms.items():
            with self.subTest(form=form):
                self.write({'low.py': text, 'high.py': 'from . import low\n'})
                done = self.cli(self.mapping(), '--json')
                self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
                report = json.loads(done.stdout)
                self.assertEqual((report['violation_count'], report['strict_violation_count'], report['compat']), (1, 1, []))
                self.assertEqual(report['largest_component']['names'], ['high', 'low'])
                self.assertIn('strict package base: low imports high (top)', done.stderr)
                self.assertIn('a compat entry covers only imports that run on use', done.stderr)
                self.assertNotIn('matches no upward edge', done.stderr)

    def test_an_exception_covers_its_own_pair_only(self):
        self.write({'low.py': 'def use():\n    from . import high, high_two\n', 'high.py': '', 'high_two.py': ''})
        done = self.cli(self.mapping(), '--json')
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertEqual([(item['from'], item['to']) for item in json.loads(done.stdout)['violations']], [('low', 'high_two')])

    def test_an_entry_without_an_upward_edge_is_exit_1_in_a_strict_package_or_not(self):
        cases = {'no import': {'low.py': '', 'high.py': ''},
                 'no such module': {'low.py': IN_A_FUNCTION, 'high.py': ''},
                 'a downward edge': {'low.py': '', 'high.py': 'def use():\n    from . import low\n'}}
        entries = {'no import': ('low', 'high'), 'no such module': ('low', 'gone'), 'a downward edge': ('high', 'low')}
        for case, modules in cases.items():
            with self.subTest(case=case):
                self.write(modules)
                source, target = entries[case]
                done = self.cli(package_map(compat=(entries[case],)), '--json')
                self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
                self.assertEqual(json.loads(done.stdout)['unused_compat'], [{'from': source, 'to': target}])
                self.assertIn(f'compat entry {source} -> {target} matches no upward edge', done.stderr)

    def test_a_malformed_list_is_exit_2(self):
        self.write({'low.py': '', 'high.py': ''})
        for value in ({'low': 'high'}, ['low'], [{'from': 'low'}], [{'from': 'low', 'to': ''}], [{'from': 'low', 'to': 'high', 'why': 'x'}],
                      [{'from': 'low', 'to': 'high'}] * 2):
            with self.subTest(value=value):
                done = self.cli({**package_map(), 'compat': value})
                self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
                self.assertIn('`compat`', done.stderr)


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


class TargetMap(unittest.TestCase):
    """CORE-2130 A2, K1: every package of the map is strict and the list of exceptions is empty."""
    PACKAGES = ('kernel', 'security', 'generator', 'workflow', 'testing', 'prototypes', 'dashboard', 'cli')

    def test_every_package_is_strict_and_there_is_no_exception(self):
        package_map = import_graph.load_map(ROOT / 'scripts' / 'packages.yaml')
        self.assertEqual(sorted(package['id'] for package in package_map['packages']), sorted(self.PACKAGES))
        self.assertEqual(sorted(package_map['strict']), sorted(self.PACKAGES))
        self.assertEqual(package_map['compat'], [])

    def test_the_real_report_has_no_violating_edge_and_no_exception(self):
        done = run_script('--json')
        self.assertEqual(done.returncode, 0, done.stderr)
        report = json.loads(done.stdout)
        self.assertEqual((report['violation_count'], report['violations']), (0, []))
        self.assertEqual(sorted(report['strict']), sorted(self.PACKAGES))
        self.assertEqual((report['compat'], report['unused_compat']), ([], []))


class ExactNameBeforePattern(FakeRepo):
    """CORE-2130 A2, D12: a module named exactly by one package belongs to it, whatever pattern of another package matches too."""

    def test_an_exact_name_wins_over_a_pattern_of_another_package(self):
        cases = {'the later package names it': (package_map(low=('__init__', 'low*'), high=('high', 'low_moved')), 'low_moved', 2, 2),
                 'the earlier package names it': (package_map(low=('__init__', 'low', 'high_moved'), high=('high*',)), 'high_moved', 3, 1)}
        for case, (data, moved, base, top) in cases.items():
            with self.subTest(case=case):
                for left in (self.repo / PACKAGE).glob('*_moved.py'):
                    left.unlink()
                self.write({'low.py': '', 'high.py': '', moved + '.py': ''})
                done = self.cli(data, '--json')
                self.assertEqual(done.returncode, 0, done.stderr)
                report = json.loads(done.stdout)
                self.assertEqual((report['duplicated'], report['unassigned']), ([], []))
                sizes = {item['id']: item['modules'] for item in report['packages']}
                self.assertEqual(sizes, {'base': base, 'top': top})   # the moved module is counted in the package that names it

    def test_the_owner_given_by_the_exact_name_is_the_one_of_the_boundaries(self):
        self.write({'low.py': 'from . import low_moved\n', 'high.py': '', 'low_moved.py': ''})
        report = self.report(package_map(low=('__init__', 'low*'), high=('high', 'low_moved')))
        self.assertEqual([(item['from'], item['to'], item['to_package']) for item in report['violations']], [('low', 'low_moved', 'top')])

    def test_two_exact_names_or_two_patterns_are_still_a_duplicate(self):
        cases = {'two exact names': package_map(low=('__init__', 'low'), high=('high', 'low')),
                 'two patterns': package_map(low=('__init__', 'low*'), high=('high*', 'lo*'))}
        for case, data in cases.items():
            with self.subTest(case=case):
                self.write({'low.py': '', 'high.py': ''})
                done = self.cli(data, '--json')
                self.assertEqual(done.returncode, 1, done.stdout)
                self.assertEqual(json.loads(done.stdout)['duplicated'], [{'module': 'low', 'packages': ['base', 'top']}])


class MissingRelativeImport(FakeRepo):
    """CORE-2130 A2, K10: a relative import of a module that does not exist is a failure, in both forms."""

    def refused(self, modules):
        """The run fails and one line of the failures names both the importing module and the missing one."""
        self.write(modules)
        done = self.cli(None, '--json')
        self.assertEqual(done.returncode, 1, 'the missing import was not reported\n' + done.stderr)
        found = import_graph.problems(json.loads(done.stdout))
        self.assertTrue(any('high' in line and 'no_such' in line for line in found), found)
        self.assertEqual(done.stderr.splitlines(), [f'import_graph: {line}' for line in found])

    def test_from_a_missing_module_import_a_name(self):
        cases = {'top of the module': 'from .no_such import name\n',
                 'in a function': 'def use():\n    from .no_such import name\n'}
        for form, text in cases.items():
            with self.subTest(form=form):
                self.refused({'low.py': '', 'high.py': text})

    def test_from_dot_import_a_name_that_is_nothing(self):
        cases = {'top of the module': 'from . import no_such\n',
                 'in a function': 'def use():\n    from . import no_such\n',
                 'next to a module that exists': 'from . import low, no_such\n'}
        for form, text in cases.items():
            with self.subTest(form=form):
                self.refused({'low.py': '', 'high.py': text})

    def test_a_name_that_only_getattr_of_the_package_gives_does_not_count(self):
        self.refused({'__init__.py': 'def __getattr__(name):\n    return name\n', 'low.py': '', 'high.py': 'from . import no_such\n'})

    def test_a_name_defined_on_the_level_of_the_package_is_not_reported(self):
        cases = {'__version__': ("__version__ = '1.0'\n", '__version__'),
                 'annotated assignment': ('LIMIT: int = 1\n', 'LIMIT'),
                 'def': ('def helper():\n    pass\n', 'helper'),
                 'class': ('class Box:\n    pass\n', 'Box'),
                 'import': ('import os\n', 'os'),
                 'from import with another name': ('from json import loads as parse\n', 'parse')}
        for case, (init, name) in cases.items():
            with self.subTest(case=case):
                self.write({'__init__.py': init, 'low.py': '', 'high.py': f'from . import {name}\nfrom . import low\n'})
                done = self.cli(None, '--json')
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(import_graph.problems(json.loads(done.stdout)), [])

    def test_an_existing_module_and_subpackage_are_not_reported(self):
        self.write({'low.py': 'VALUE = 1\n', 'low_sub/__init__.py': 'VALUE = 1\n', 'high.py': 'from .low import VALUE\nfrom .low_sub import VALUE\n'
                                                                                          'from . import low, low_sub\n'})
        done = self.cli(None, '--json')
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
        The kernel has no upward edge, not even through an exception."""
        kernel = self.package_map['packages'][0]
        self.assertEqual(kernel['id'], 'kernel')
        self.assertLessEqual({'machine_config', 'secret_words'}, set(kernel['modules']))
        upward = {(item['from'], item['to']) for item in self.report['violations'] if item['from_package'] == 'kernel'}
        self.assertEqual(upward, set())
        self.assertEqual([item for item in self.report['compat'] if item['from_package'] == 'kernel'], [])

    def test_the_kernel_is_strict_and_the_list_of_exceptions_is_closed(self):
        """A new entry is a new upward dependency: it needs a decision, not an edit of the map alone. Every package is strict
        (CORE-2130 A2, K1); the list is empty: `quality` -> `dashboard.identity` (Q6) is gone, `doctor` asks the registry of
        providers instead (CORE-2130 A2, D8)."""
        self.assertEqual(self.package_map['strict'],
                         ['kernel', 'security', 'generator', 'workflow', 'testing', 'prototypes', 'dashboard', 'cli'])
        self.assertNotIn(SECURITY_EXCEPTION, self.package_map['compat'])
        self.assertEqual(self.package_map['compat'], [])
        self.assertEqual(self.report['compat'], [])
        self.assertEqual((self.report['refused_compat'], self.report['unused_compat'], self.report['strict_violation_count']), ([], [], 0))

    def test_no_kernel_module_is_in_the_largest_component(self):
        kernel = self.report['packages'][0]
        self.assertEqual((kernel['id'], kernel['component_modules']), ('kernel', 0))
        self.assertGreater(self.report['largest_component']['modules'], 0)   # the check above is about a component that exists

    def test_the_upward_edges_stay_at_most_26(self):
        # the ceiling is 22; the name keeps the id of the test comparable between runs
        self.assertLessEqual(self.report['violation_count'], 22)

    def test_the_guard_of_the_hooks_belongs_to_the_generator(self):
        """`guardhook` builds and checks the hook entries and the settings rules (generator); `security` holds the guards alone."""
        modules = {package['id']: package['modules'] for package in self.package_map['packages']}
        self.assertEqual(modules['security'], ['security', 'security.*'])
        self.assertEqual(sorted(path.relative_to(ROOT / PACKAGE).as_posix() for path in (ROOT / PACKAGE / 'security').rglob('*.py')),
                         ['security/__init__.py', 'security/attribution.py', 'security/leakguard.py', 'security/winacl.py'])
        self.assertIn('guardhook', modules['generator'])
        security = next(item for item in self.report['packages'] if item['id'] == 'security')
        self.assertEqual((security['modules'], security['component_modules']), (4, 0))

    def test_testing_is_the_subpackage_and_nothing_else(self):
        """Nothing outside the subpackage; three modules of it are named by `workflow` (CORE-2130 A2, D12, D14), and only those."""
        modules = {package['id']: package['modules'] for package in self.package_map['packages']}
        self.assertEqual(modules['testing'], ['testing', 'testing.*'])
        named = {identifier: sorted(name for name in names if name.split('.')[0] == 'testing')
                 for identifier, names in modules.items() if identifier != 'testing'}
        self.assertEqual({identifier: names for identifier, names in named.items() if names},
                         {'workflow': ['testing.test_adapters.karma_line', 'testing.test_events', 'testing.test_gate']})
        for name in named['workflow']:
            self.assertTrue((ROOT / PACKAGE / f"{name.replace('.', '/')}.py").is_file(), name)
        files = list((ROOT / PACKAGE / 'testing').rglob('*.py'))
        self.assertEqual(next(item['modules'] for item in self.report['packages'] if item['id'] == 'testing'),
                         len(files) - len(named['workflow']))

    def test_common_does_not_import_project_context(self):
        tree = ast.parse((ROOT / PACKAGE / 'common.py').read_text(encoding='utf-8'))

        def names(item):
            if isinstance(item, (ast.Import, ast.ImportFrom)):
                return [getattr(item, 'module', None) or '', *(alias.name for alias in item.names)]
            if isinstance(item, ast.Call):   # `import_module`, `lazy_module`, `__import__`: the graph counts them too
                called = getattr(item.func, 'attr', None) or getattr(item.func, 'id', None)
                if called in ('import_module', 'lazy_module', '__import__'):
                    return [ast.unparse(argument) for argument in item.args]
            return []

        self.assertEqual([item for item in ast.walk(tree) if any('project_context' in name for name in names(item))], [])
        self.assertEqual([node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == '__getattr__'], [])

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


class MutatedCopy(unittest.TestCase):
    """The real package, map and knowledge records in a temporary directory, with one change each."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix='skillsync-graph-')
        self.addCleanup(directory.cleanup)
        self.repo = Path(directory.name)
        for name in (PACKAGE, 'docs/domain', 'docs/lessons'):
            shutil.copytree(ROOT / name, descend(self.repo, name), ignore=shutil.ignore_patterns('__pycache__'))
        descend(self.repo, 'scripts').mkdir()
        shutil.copyfile(ROOT / 'scripts' / 'packages.yaml', descend(self.repo, 'scripts/packages.yaml'))

    def run_copy(self):
        return run_script('--repo', str(self.repo), '--json')

    def module(self, name):
        return descend(self.repo, f'{PACKAGE}/{name}.py')

    def append(self, name, text):
        with self.module(name).open('a', encoding='utf-8') as handle:
            handle.write(text)

    def failed(self, *messages):
        done = self.run_copy()
        self.assertEqual(done.returncode, 1, done.stderr)
        for message in messages:
            self.assertIn(message, done.stderr)
        return json.loads(done.stdout)

    def test_the_copy_itself_passes(self):
        done = self.run_copy()
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_an_upward_import_in_a_kernel_module_fails(self):
        self.append('fsutil', '\nfrom . import layers\n')
        self.failed('strict package kernel: fsutil imports layers (generator)')

    def test_a_lazy_upward_import_in_a_kernel_module_fails(self):
        self.append('fsutil', '\n\ndef _mutation():\n    from . import layers\n')
        self.failed('strict package kernel: fsutil imports layers (generator) lazily')

    def test_project_context_imported_with_common_fails(self):
        self.add_exception(lazy_edge=False)
        original = self.module('common').read_text(encoding='utf-8')
        for form, text in (('plain', '\nfrom . import project_context\n'),
                           ('try', '\ntry:\n    from . import project_context\nexcept ImportError:\n    pass\n')):
            with self.subTest(form=form):
                self.module('common').write_text(original + text, encoding='utf-8')
                report = self.failed('strict package kernel: common imports project_context (generator)',
                                     'a compat entry covers only imports that run on use')
                self.assertEqual(report['compat'], [])   # no exception for the import with `common`
                self.assertEqual(report['refused_compat'], [{'from': 'common', 'to': 'project_context'}])

    def test_an_upward_import_in_a_module_of_testing_fails(self):
        original = self.module('testing/test_gate').read_text(encoding='utf-8')
        for form, text, lazily in (('plain', '\nfrom .. import dashboard\n', ''),
                                   ('in a function', '\n\ndef _mutation():\n    from .. import dashboard\n', ' lazily')):
            with self.subTest(form=form):
                self.module('testing/test_gate').write_text(original + text, encoding='utf-8')
                self.failed(f'strict package workflow: testing.test_gate imports dashboard (dashboard){lazily}')

    def test_test_run_has_no_exception(self):
        self.append('testing/test_run', '\n\ndef _mutation():\n    from .. import dashboard, prototype\n')
        self.failed('strict package testing: testing.test_run imports dashboard (dashboard) lazily',
                    'strict package testing: testing.test_run imports prototype (prototypes) lazily')

    def test_an_upward_import_in_a_module_of_security_fails(self):
        cases = (('security/attribution', 'from .. import layers', 'security.attribution imports layers (generator)'),
                 ('security/winacl', 'from .. import dashboard', 'security.winacl imports dashboard (dashboard)'),
                 ('security/leakguard', 'from .. import dashboard', 'security.leakguard imports dashboard (dashboard)'))
        for name, line, message in cases:
            original = self.module(name).read_text(encoding='utf-8')
            for form, text, lazily in (('plain', f'\n{line}\n', ''), ('in a function', f'\n\ndef _mutation():\n    {line}\n', ' lazily')):
                with self.subTest(name=name, form=form):
                    self.module(name).write_text(original + text, encoding='utf-8')
                    self.failed(f'strict package security: {message}{lazily}')
            self.module(name).write_text(original, encoding='utf-8')

    def test_security_leakguard_has_no_exception_for_layers_in_any_form(self):
        """K2 (a) and (c) of CORE-2900-M2-LAYEREDGE: with the list of exceptions empty, `layers` is no import for the guard on the top
        of the module or in a function; `_clean` coming back from `layers` is the same upward edge."""
        original = self.module('security/leakguard').read_text(encoding='utf-8')
        cases = (('top of the module', '\nfrom .. import layers\n', ''),
                 ('in a function', '\n\ndef _mutation():\n    from .. import layers\n', ' lazily'),
                 ('_clean in a function', '\n\ndef _mutation():\n    from ..layers import _clean, is_link\n', ' lazily'),
                 ('_clean on the top', '\nfrom ..layers import _clean\n', ''),
                 ('path_case_key in a function', '\n\ndef _mutation():\n    from ..layers import path_case_key\n', ' lazily'))
        for form, text, lazily in cases:
            with self.subTest(form=form):
                self.module('security/leakguard').write_text(original + text, encoding='utf-8')
                report = self.failed(f'strict package security: security.leakguard imports layers (generator){lazily}')
                self.assertEqual(report['compat'], [])
                self.assertEqual(report['strict_violation_count'], 1)

    def test_an_upward_import_in_a_module_of_dashboard_or_prototypes_fails(self):
        """K2 of CORE-2110-M3: `dashboard` and `prototypes` are strict, with no exception on their side."""
        cases = (('dashboard/core', 'from .. import cli', 'strict package dashboard: dashboard.core imports cli (cli)'),
                 ('dashboard/http', 'from .. import cli', 'strict package dashboard: dashboard.http imports cli (cli)'),
                 ('prototype', 'from . import dashboard', 'strict package prototypes: prototype imports dashboard (dashboard)'))
        for name, line, message in cases:
            original = self.module(name).read_text(encoding='utf-8')
            for form, text, lazily in (('plain', f'\n{line}\n', ''), ('in a function', f'\n\ndef _mutation():\n    {line}\n', ' lazily')):
                with self.subTest(name=name, form=form):
                    self.module(name).write_text(original + text, encoding='utf-8')
                    self.failed(f'{message}{lazily}')
            self.module(name).write_text(original, encoding='utf-8')

    def test_an_import_of_dashboard_identity_in_quality_is_a_violating_edge(self):
        """CORE-2130 A2: no exception covers `quality` -> `dashboard.identity` any more, and `workflow` is `strict`: the edge is reported in
        `violations` and fails the script."""
        original = self.module('quality').read_text(encoding='utf-8')

        def edges(report):
            return [item for item in report['violations'] if (item['from'], item['to']) == ('quality', 'dashboard.identity')]

        done = self.run_copy()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(edges(json.loads(done.stdout)), [])
        for form, text, lazy in (('plain', '\nfrom .dashboard import identity\n', False),
                                 ('in a function', '\n\ndef _mutation():\n    from .dashboard import identity\n', True)):
            with self.subTest(form=form):
                self.module('quality').write_text(original + text, encoding='utf-8')
                report = self.failed('strict package workflow: quality imports dashboard.identity (dashboard)' + (' lazily' if lazy else ''))
                self.assertEqual(edges(report), [{**QUALITY_IDENTITY, 'lazy': lazy}])
                self.assertEqual((report['strict_violation_count'], report['compat']), (1, []))

    def test_a_compat_entry_without_an_edge_fails(self):
        """K2 (b): the old entry of `security.leakguard` is no longer a free pass; an entry without an edge is an error of the script."""
        map_file = descend(self.repo, 'scripts/packages.yaml')
        data = yaml.safe_load(map_file.read_text(encoding='utf-8'))
        data['compat'] = list(data.get('compat') or []) + [SECURITY_EXCEPTION]
        map_file.write_text(yaml.safe_dump(data), encoding='utf-8')
        report = self.failed('compat entry security.leakguard -> layers matches no upward edge')
        self.assertEqual(report['unused_compat'], [SECURITY_EXCEPTION])

    def add_exception(self, lazy_edge=True):
        """The copy gets one more entry next to the one of the real map and, unless the test writes its own import, a lazy upward edge."""
        if lazy_edge:
            self.append('common', '\n\ndef _compat_edge():\n    from . import project_context\n')
        map_file = descend(self.repo, 'scripts/packages.yaml')
        data = yaml.safe_load(map_file.read_text(encoding='utf-8'))
        data['compat'] = list(data.get('compat') or []) + [{'from': 'common', 'to': 'project_context'}]
        map_file.write_text(yaml.safe_dump(data), encoding='utf-8')

    def test_an_exception_covers_its_own_pair_only(self):
        self.add_exception()
        self.append('common', '\n\ndef _mutation():\n    from . import prototype\n')
        report = self.failed('strict package kernel: common imports prototype (prototypes) lazily')
        self.assertEqual([(item['from'], item['to']) for item in report['compat']], [('common', 'project_context')])

    def test_an_exception_whose_edge_is_gone_fails(self):
        self.add_exception()
        text = self.module('common').read_text(encoding='utf-8')
        line = '    from . import project_context\n'
        self.assertEqual(text.count(line), 1)
        self.module('common').write_text(text.replace(line, '    project_context = None\n'), encoding='utf-8')
        self.failed('compat entry common -> project_context matches no upward edge')


if __name__ == '__main__':
    unittest.main()
