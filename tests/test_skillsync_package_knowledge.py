"""The knowledge of the packages: the records `route` returns for each package, the agreement of `paths`, and the budget report.

`scripts/packages.yaml` names for every package a sample module, the records `route` has to return for it and a budget in bytes.
The check calls the real `skillsync route` on a copy of `docs/domain` and `docs/lessons` of this repository, with an isolated machine
config and HOME and a core layer without any knowledge, so only the `paths` of the repository's own records decide. Budgets, excesses and
modules without a record are a report (`scripts/import_graph.py`), shown here on a fake package in a temporary directory.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
import import_graph  # noqa: E402
from layers_helpers import generator_version, home_env, make_layer  # noqa: E402
from skillsync_workflow.common import matches as route_matches  # noqa: E402
from tmp_paths import descend  # noqa: E402

KNOWLEDGE = (('docs/domain', 'entries'), ('docs/lessons', 'lessons'))
PACKAGE_MAP = import_graph.load_map(ROOT / 'scripts' / 'packages.yaml')


def index_records(repo):
    """`{record path from the repository root: index entry}` of both knowledge indexes."""
    return {f'{directory}/{entry["path"]}': entry
            for directory, key in KNOWLEDGE
            for entry in yaml.safe_load((Path(repo) / directory / 'index.yaml').read_text(encoding='utf-8'))[key]}


def sample_file(package):
    name = package['knowledge']['sample']
    return 'skillsync_workflow/' + name.replace('.', '/') + '.py'


class RecordPaths(unittest.TestCase):
    """`paths` of a record have one meaning: a frontmatter that repeats them repeats the index."""

    @classmethod
    def setUpClass(cls):
        cls.records = index_records(ROOT)

    def test_frontmatter_paths_equal_the_index(self):
        different = []
        for name, entry in self.records.items():
            front = yaml.safe_load((ROOT / name).read_text(encoding='utf-8').split('---', 2)[1])
            if 'paths' in front and front['paths'] != entry.get('paths'):
                different.append(name)
        self.assertEqual(different, [], 'align `paths` of the frontmatter with index.yaml (or remove them from the frontmatter)')

    def test_the_wrapper_is_never_the_only_path_of_a_record(self):
        # `skillsync` is a wrapper of a few lines: a record that names nothing else is not routed by a change of the code it describes
        self.assertEqual([name for name, entry in self.records.items() if entry.get('paths') == ['skillsync']], [])


class RouteReturnsTheExpectedRecords(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix='skillsync-knowledge-')
        self.addCleanup(directory.cleanup)
        base = Path(directory.name).resolve()
        self.project = base / 'project'
        for knowledge, _key in KNOWLEDGE:
            shutil.copytree(ROOT / knowledge, descend(self.project, knowledge))
        manifest = descend(self.project, '.github/.skillsync.yaml')
        manifest.parent.mkdir()
        manifest.write_text('workflow: {}\n', encoding='utf-8')
        library = base / 'library'
        make_layer(library, 'core', 'core', version=generator_version())
        config = base / 'config.yaml'
        config.write_text(yaml.safe_dump({'layers': [{'id': 'core', 'kind': 'core', 'path': str(library), 'source': str(library)}],
                                          'layer_rules': [{'match': [base.as_posix() + '/**'], 'use': ['core']}]}), encoding='utf-8')
        (base / 'home').mkdir()
        self.environment = {**os.environ, **home_env(base), 'SKILLSYNC_CONFIG': str(config)}

    def missing(self, package):
        """Expected records of the package that `route` does not return for its sample module."""
        done = subprocess.run([sys.executable, str(ROOT / 'skillsync'), 'route', str(self.project), '--files', sample_file(package), '--json'],
                              capture_output=True, text=True, encoding='utf-8', timeout=60, env=self.environment, cwd=self.project)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        report = json.loads(done.stdout)
        returned = {Path(record['path']).resolve().relative_to(self.project).as_posix() for record in report['domain'] + report['lessons']}
        return [name for name in package['knowledge']['expect'] if name not in returned]

    def test_the_sample_of_every_package_gets_its_records(self):
        for package in PACKAGE_MAP['packages']:
            with self.subTest(package=package['id']):
                self.assertEqual(self.missing(package), [], f'`route --files {sample_file(package)}`: check `paths` of these records')

    def test_a_record_without_its_paths_is_reported_missing(self):
        for package in PACKAGE_MAP['packages']:
            with self.subTest(package=package['id']):
                expected = package['knowledge']['expect'][0]
                directory, name = expected.rsplit('/', 1)
                index = descend(self.project, directory + '/index.yaml')
                original = index.read_bytes()
                data = yaml.safe_load(original.decode('utf-8'))
                key = dict(KNOWLEDGE)[directory]
                entry = next(item for item in data[key] if item['path'] == name)
                del entry['paths']
                index.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding='utf-8')
                try:
                    self.assertEqual(self.missing(package), [expected])
                finally:
                    index.write_bytes(original)


class RealMap(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.records = index_records(ROOT)
        cls.report = import_graph.build_report(ROOT, PACKAGE_MAP)

    def test_every_package_names_a_sample_expected_records_and_a_budget(self):
        modules = {package['id']: package for package in self.report['knowledge']['packages']}
        self.assertEqual(list(modules), [package['id'] for package in PACKAGE_MAP['packages']])
        for package in PACKAGE_MAP['packages']:
            with self.subTest(package=package['id']):
                self.assertIn('knowledge', package)
                self.assertIs(modules[package['id']]['sample_in_package'], True, 'the sample is not a module of the package')
                self.assertEqual(modules[package['id']]['budget'], package['knowledge']['max_bytes'])
                for name in package['knowledge']['expect']:
                    self.assertIn(name, self.records)
                    # a bootstrap record comes with every `route`: expecting it would check nothing
                    self.assertNotEqual(self.records[name].get('load'), 'bootstrap', name)

    def test_the_report_counts_every_module_once(self):
        knowledge = self.report['knowledge']
        self.assertEqual(knowledge['modules'], self.report['modules'])
        self.assertEqual(sum(item['modules'] for item in knowledge['packages']), self.report['modules'])
        self.assertEqual(knowledge['modules'] - knowledge['modules_with_record'],
                         sum(len(item['without_record']) for item in knowledge['packages']))

    def test_the_script_matches_paths_like_route(self):
        paths = [path.relative_to(ROOT).as_posix() for path in sorted((ROOT / 'skillsync_workflow').rglob('*.py'))]
        paths += ['skillsync', 'common.py', 'a/b/common.py', 'Skillsync_workflow/common.py']
        patterns = sorted({pattern for entry in self.records.values() for pattern in entry.get('paths', [])}
                          | {'**/common.py', '**/skillsync', 'skillsync_workflow/testing/test_adapters/[a-c]*.py'})
        different = [(path, pattern) for path in paths for pattern in patterns
                     if import_graph.matches(path, [pattern]) != route_matches(path, [pattern])]
        self.assertEqual(different, [])


class BudgetReport(unittest.TestCase):
    """K8/K9 on a fake repository: sizes per module file, excesses and modules without a record; none of it fails the script."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix='skillsync-knowledge-')
        self.addCleanup(directory.cleanup)
        self.repo = Path(directory.name)
        for name in ('__init__', 'low', 'low_alone', 'high'):
            self.write(f'skillsync_workflow/{name}.py', 'VALUE = 1\n' * (3 if name == 'low' else 1))
        self.map = {'version': 1, 'strict': [], 'packages': [
            {'id': 'base', 'modules': ['__init__', 'low*'],
             'knowledge': {'sample': 'low', 'expect': ['docs/domain/one.md'], 'max_bytes': 25}},
            {'id': 'top', 'modules': ['high']}]}
        self.records = {'docs/domain': [('one.md', b'x' * 20, {'paths': ['skillsync_workflow/low.py']}),
                                        ('boot.md', b'b' * 500, {'load': 'bootstrap', 'paths': ['skillsync_workflow/low_alone.py']}),
                                        ('all.md', b'a' * 7, {'paths': ['skillsync_workflow/*.py']}),
                                        ('topic.md', b't' * 900, {})],
                        'docs/lessons': [('crlf.md', b'line\r\nline\r\n', {'paths': ['skillsync_workflow/low.py', 'skillsync_workflow/high.py']})]}
        self.write_knowledge()

    def write(self, name, content):
        path = descend(self.repo, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode('utf-8'))
        return path

    def write_knowledge(self):
        for directory, key in KNOWLEDGE:
            entries = []
            for name, content, fields in self.records[directory]:
                self.write(f'{directory}/{name}', content)
                entries.append({'path': name, 'title': name, **fields})
            self.write(f'{directory}/index.yaml', yaml.safe_dump({'version': 1, key: entries}))

    def cli(self, *extra):
        map_file = self.write('packages.yaml', yaml.safe_dump(self.map))
        return subprocess.run([sys.executable, str(ROOT / 'scripts' / 'import_graph.py'), '--repo', str(self.repo), '--map', str(map_file), *extra],
                              capture_output=True, text=True, encoding='utf-8', timeout=120)

    def knowledge(self):
        done = self.cli('--json')
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)['knowledge']

    def test_sizes_excesses_and_modules_without_a_record(self):
        knowledge = self.knowledge()
        base, top = knowledge['packages']
        # low: one (20) + all (7) + crlf (10 after CRLF -> LF) = 37; __init__ and low_alone: only the record of every module (7);
        # the bootstrap record and the record without `paths` cost nothing
        self.assertEqual(base, {'id': 'base', 'modules': 3, 'modules_with_record': 1, 'budget': 25, 'median_bytes': 7, 'max_bytes': 37,
                                'max_file': 'skillsync_workflow/low.py', 'over_budget': [{'file': 'skillsync_workflow/low.py', 'bytes': 37}],
                                'without_record': ['__init__', 'low_alone'], 'sample': 'low', 'sample_in_package': True, 'largest_module': 'low'})
        self.assertEqual((top['budget'], top['max_bytes'], top['over_budget'], top['without_record'], top['sample']), (None, 17, [], [], None))
        self.assertEqual((knowledge['modules'], knowledge['modules_with_record']), (4, 2))

    def test_an_excess_is_only_reported(self):
        done = self.cli()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stderr, '')
        self.assertIn('| base | 25 | 7 | 37 | skillsync_workflow/low.py | 1 | 2 |', done.stdout)
        self.assertIn('- over budget (base): `skillsync_workflow/low.py` 37 > 25', done.stdout)
        self.assertIn('- without a record (base): __init__, low_alone', done.stdout)
        self.assertIn('Modules named by a record: 2 of 4', done.stdout)
        self.assertNotIn('no longer its largest', done.stdout)

    def test_a_sample_that_is_not_the_largest_module_is_a_line_of_the_summary(self):
        self.map['packages'][0]['knowledge']['sample'] = 'low_alone'
        done = self.cli()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('- the sample of base (low_alone) is no longer its largest module (low)', done.stdout)

    def test_a_sample_outside_the_package_is_only_reported(self):
        # the completeness of the map (exit 1) must not be hidden when the module taken out of the map is also a sample
        self.map['packages'][0]['knowledge']['sample'] = 'high'
        done = self.cli()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('- the sample of base (high) is not a module of the package', done.stdout)

    def test_a_repository_without_knowledge_has_no_cost(self):
        shutil.rmtree(self.repo / 'docs')
        base = self.knowledge()['packages'][0]
        self.assertEqual((base['max_bytes'], base['over_budget'], base['without_record']), (0, [], ['__init__', 'low', 'low_alone']))

    def test_a_malformed_entry_is_exit_2(self):
        good = dict(self.map['packages'][0]['knowledge'])
        malformed = '`knowledge` needs'
        cases = [{**good, 'expect': []}, {**good, 'expect': [1]}, {**good, 'max_bytes': 0}, {**good, 'max_bytes': True},
                 {**good, 'sample': None}, ['low']]
        for value in cases:
            with self.subTest(value=value):
                self.map['packages'][0]['knowledge'] = value
                done = self.cli()
                self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
                self.assertIn(malformed, done.stderr)

    def test_an_unusable_knowledge_index_is_exit_2(self):
        def expect(message):
            done = self.cli()
            self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
            self.assertIn(message, done.stderr)

        self.write('docs/domain/index.yaml', 'version: [1\n')
        expect('cannot read the knowledge index')
        self.write('docs/domain/index.yaml', 'version: 1\nentries: {}\n')
        expect('the list `entries`')
        for entry in ({'path': '../outside.md'}, {'path': 'one.md', 'paths': 'skillsync'}, {'title': 'no path'}):
            with self.subTest(entry=entry):
                self.write('docs/domain/index.yaml', yaml.safe_dump({'version': 1, 'entries': [entry]}))
                expect('every record needs')
        self.write('docs/domain/index.yaml', yaml.safe_dump({'version': 1, 'entries': [{'path': 'gone.md'}]}))
        expect('cannot read the record docs/domain/gone.md')


if __name__ == '__main__':
    unittest.main()
