"""`scripts/ci_shards.py` (deterministic shards) and `scripts/ci_plan.py` (tier, matrix and modules of the CI test job)."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
import ci_plan  # noqa: E402
import ci_shards  # noqa: E402

TESTS_DIR = ROOT / 'tests'


class ShardTests(unittest.TestCase):
    def test_every_real_module_is_in_exactly_one_shard(self):
        modules = ci_shards.discover(TESTS_DIR)
        self.assertGreater(len(modules), 100)
        for shards in (1, 2, 4, 7):
            parts = ci_shards.split(modules, shards)
            flat = [name for part in parts for name in part]
            self.assertEqual(sorted(flat), modules, shards)
            self.assertEqual(len(flat), len(set(flat)))
            self.assertLessEqual(max(map(len, parts)) - min(map(len, parts)), 1)

    def test_the_split_is_deterministic_and_ignores_input_order_and_prefix(self):
        names = [f'test_skillsync_{letter}' for letter in 'dcbaefg']
        first = ci_shards.split(names, 3)
        self.assertEqual(first, ci_shards.split(['tests.' + n for n in reversed(names)], 3))
        self.assertEqual(first[0], ['test_skillsync_a', 'test_skillsync_d', 'test_skillsync_g'])

    def test_durations_balance_the_load_and_keep_the_partition(self):
        names = ['test_skillsync_a', 'test_skillsync_b', 'test_skillsync_c', 'test_skillsync_d']
        parts = ci_shards.split(names, 2, {'test_skillsync_a': 100.0, 'test_skillsync_b': 30.0, 'test_skillsync_c': 40.0, 'test_skillsync_d': 30.0})
        self.assertEqual(parts, [['test_skillsync_a'], ['test_skillsync_b', 'test_skillsync_c', 'test_skillsync_d']])

    def test_cli_prints_a_shard_and_checks_the_partition(self):
        run = lambda *args, **kw: subprocess.run([sys.executable, str(ROOT / 'scripts' / 'ci_shards.py'), *args], capture_output=True, text=True, timeout=60, **kw)
        check = run('--shards', '4', '--check')
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
        self.assertIn('partition ok', check.stdout)
        seen = []
        for index in range(4):
            out = run('--shards', '4', '--index', str(index))
            self.assertEqual(out.returncode, 0, out.stderr)
            seen.extend(out.stdout.split())
        self.assertEqual(sorted(seen), ci_shards.discover(TESTS_DIR))
        listed = run('--shards', '2', '--index', '1', '--stdin', input='tests.test_skillsync_b\ntests.test_skillsync_a\ntest_skillsync_c\n')
        self.assertEqual(listed.stdout.split(), ['test_skillsync_b'])
        self.assertEqual(run('--shards', '2', '--index', '2').returncode, 2)
        self.assertEqual(run('--shards', '0', '--index', '0').returncode, 2)


class DecideTests(unittest.TestCase):
    def tier(self, changed, event='pull_request', head_ref='feat/x', labels=()):
        return ci_plan.decide(event, head_ref, set(labels), changed)[0]

    def test_events_force_the_full_matrix_and_release_branches_labels_and_unknown_diffs_the_release_matrix(self):
        for event in ('push', 'schedule', 'workflow_dispatch'):
            self.assertEqual(self.tier(['README.md'], event=event), 'full', event)
        self.assertEqual(self.tier(['README.md'], head_ref='release/2.1.0'), 'release')
        self.assertEqual(self.tier(['README.md'], labels=['ci:full']), 'release')
        self.assertEqual(self.tier(None), 'release')
        self.assertEqual(self.tier([]), 'release')

    def test_core_and_ci_paths_force_the_release_matrix(self):
        for path in ('skillsync_workflow/cli.py', 'skillsync_workflow/layers.py', 'skillsync_workflow/guardhook.py', 'library/hooks/x.sh',
                     '.github/workflows/ci.yml', 'tests/skip-baseline.json', 'tests/ci-durations.json', 'scripts/merge_modules.py', 'scripts/ci_plan.py',
                     'scripts/ci_shards.py', 'scripts/ci_run_modules.py', 'pyproject.toml',
                     'skillsync_workflow/machine_config.py', 'skillsync_workflow/locks.py', 'skillsync_workflow/project_context.py',
                     'skillsync_workflow/projectcfg.py', 'skillsync_workflow/hooksync.py'):
            self.assertEqual(self.tier(['docs/a.md', path]), 'release', path)

    def test_the_map_of_loaded_modules_forces_the_release_matrix(self):
        # it narrows the module selection, so the selection must not judge its own new input
        self.assertEqual(self.tier(['skillsync_workflow/status.py', 'tests/runtime-map.json']), 'release')

    def test_a_path_the_module_selection_cannot_see_forces_release(self):
        # package data, library, layers, launchers, shell scripts and non-Markdown files under docs/: merge_modules reads only Python files and tests/
        for path in ('skillsync_workflow/data/i18n/pl.json', 'skillsync_workflow/data/leakguard-patterns.yaml', 'skillsync_workflow/data/attribution-patterns.json',
                     'skillsync_workflow/data/test_tools.json', 'library/skills/feature/SKILL.md', 'library/instructions/x.md', 'layers/core/layer.yaml',
                     'skillsync', 'skillsync-ctl', 'install.sh', 'install.ps1', 'skillsync-windows.ps1', 'scripts/smoke.sh', 'scripts/smoke.ps1', 'docs/domain/index.yaml',
                     'docs/site/logo.svg', 'LICENSE', '.gitleaks.toml', 'tools/x.py'):
            for companion in (['skillsync_workflow/status.py'], ['README.md']):
                self.assertEqual(self.tier(companion + [path]), 'release', path)

    def test_documents_only_is_docs(self):
        self.assertEqual(self.tier(['README.md', 'CHANGELOG.md', 'docs/cli.md', 'docs/lessons/new.md', 'docs/domain/x.md']), 'docs')

    def test_not_docs_but_still_selected(self):
        self.assertEqual(self.tier(['docs/cli.md', 'skillsync_workflow/status.py']), 'selected')
        self.assertEqual(self.tier(['scripts/check_skips.py']), 'selected')
        self.assertEqual(self.tier(['tests/test_x.py']), 'selected')
        self.assertEqual(self.tier(['tests/fixtures/a/b.json']), 'selected')
        self.assertEqual(self.tier(['skillsync_workflow/status.py']), 'selected')
        self.assertEqual(self.tier(['docs/examples/personal-layer/README.md']), 'selected')       # a layer the tests walk by directory

    def test_the_examples_directory_is_never_docs(self):
        self.assertEqual(self.tier(['docs/examples/personal-layer/layer.yaml']), 'release')       # not Markdown: the analysis does not see it

    def test_the_reason_is_one_printable_line(self):
        reason = ci_plan.plan('pull_request', 'x', set(), 'b', 'HEAD', ROOT, ['docs/a.md', 'bad\nname\x1b[0m.dat'])['reason']
        self.assertNotRegex(reason, r'[\n\r\x00-\x1f]')
        self.assertNotIn('\n', ci_plan.one_line('a\nb\r\nc'))


class PlanTests(unittest.TestCase):
    def test_full_matrix_is_the_thirteen_cells_with_shards_per_system(self):
        cells = ci_plan.full_cells()
        # CORE-2130-CI-MACOS: the set is written out, not read from a constant of the plan (more macOS jobs wait for a runner until GitHub cancels them)
        self.assertEqual({cell for cell in cells if cell[0] == 'macos-latest'}, {('macos-latest', '3.13', 'copy'), ('macos-latest', '3.12', 'symlink')})
        self.assertEqual(len(cells), 13)
        self.assertNotIn(('windows-latest', '3.12', 'symlink'), cells)
        self.assertIn(('ubuntu-latest', '3.14', 'symlink'), cells)
        result = ci_plan.plan('push', 'main', set(), '', 'HEAD', ROOT)
        self.assertEqual(result['tier'], 'full')
        include = result['matrix']['include']
        shards = ci_plan.SHARDS_BY_OS
        self.assertEqual(len(include), 8 * shards['ubuntu-latest'] + 3 * shards['windows-latest'] + 2 * shards['macos-latest'])
        self.assertEqual(len(include), 47)
        self.assertEqual(result['modules'], [])
        for item in include:
            self.assertEqual(item['shards'], ci_plan.SHARDS_BY_OS[item['os']])
            self.assertLess(item['index'], item['shards'])
        self.assertEqual(len({(i['os'], i['python'], i['mode'], i['index']) for i in include}), len(include))

    def test_release_matrix_is_ubuntu_in_four_cells_and_one_cell_of_macos_and_windows(self):
        cells = ci_plan.release_cells()
        self.assertEqual(set(cells), {('ubuntu-latest', '3.11', 'symlink'), ('ubuntu-latest', '3.11', 'copy'), ('ubuntu-latest', '3.14', 'symlink'),
                                      ('ubuntu-latest', '3.14', 'copy'), ('macos-latest', '3.13', 'copy'), ('windows-latest', '3.13', 'copy')})
        self.assertEqual(len(cells), 6)
        self.assertLessEqual(set(cells), set(ci_plan.full_cells()))
        result = ci_plan.plan('pull_request', 'release/2.1.0', set(), 'b', 'HEAD', ROOT, ['README.md'])
        self.assertEqual(result['tier'], 'release')
        self.assertEqual(result['modules'], [])        # every module: the shards discover them
        self.assertEqual(len(result['matrix']['include']), 4 * 4 + 1 * ci_plan.SHARDS_BY_OS['macos-latest'] + 1 * 3)
        self.assertEqual(ci_plan.SHARDS_BY_OS['macos-latest'], 3)    # one cell fits the job limit with three shards (about 45-55 min of 90)

    def test_docs_tier_runs_one_cell_with_the_guards_and_the_tests_that_name_the_document(self):
        result = ci_plan.plan('pull_request', 'docs/x', set(), 'b', 'HEAD', ROOT, ['docs/upgrading.md'])
        self.assertEqual(result['tier'], 'docs')
        self.assertEqual(len(result['matrix']['include']), 1)
        self.assertEqual(result['matrix']['include'][0]['os'], 'ubuntu-latest')
        self.assertIn('test_skillsync_repo_hygiene', result['modules'])
        self.assertIn('test_skillsync_upgrading_headings', result['modules'])

    def test_a_new_lesson_selects_the_front_matter_tests_by_directory_and_by_force(self):
        result = ci_plan.plan('pull_request', 'docs/x', set(), 'b', 'HEAD', ROOT, ['docs/lessons/2026-11-30-new-lesson.md'])
        self.assertEqual(result['tier'], 'docs')
        self.assertIn('test_skillsync_lessons_frontmatter', result['modules'])
        self.assertIn('test_skillsync_domain_frontmatter', result['modules'])
        # by the directory alone, without the forced pair: a test whose text names docs/lessons
        named = ci_plan.referencing_tests(ROOT, ['docs/lessons/2026-11-30-new-lesson.md']) - set(ci_plan.FRONTMATTER_TESTS)
        self.assertTrue(named, 'some test names docs/lessons')

    def test_a_selected_pull_request_with_markdown_adds_the_tests_that_name_it(self):
        result = ci_plan.plan('pull_request', 'fix/x', set(), 'b', 'HEAD', ROOT, ['skillsync_workflow/status.py', 'docs/upgrading.md'])
        self.assertEqual(result['tier'], 'selected')
        self.assertIn('test_skillsync_upgrading_headings', result['modules'])

    def test_selected_tier_has_the_four_reduced_cells(self):
        result = ci_plan.plan('pull_request', 'fix/x', set(), 'b', 'HEAD', ROOT, ['skillsync_workflow/status.py'])
        self.assertEqual(result['tier'], 'selected')
        self.assertEqual({(i['os'], i['python'], i['mode']) for i in result['matrix']['include']}, set(ci_plan.SELECTED_CELLS))
        self.assertEqual(set(ci_plan.SELECTED_CELLS), {('ubuntu-latest', '3.11', 'symlink'), ('ubuntu-latest', '3.12', 'copy'),
                                                       ('macos-latest', '3.13', 'copy'), ('windows-latest', '3.13', 'copy')})
        self.assertIn(('ubuntu-latest', '3.12', 'copy'), ci_plan.SELECTED_CELLS)       # a blocking copy cell (3.14 is informational)
        self.assertNotIn(('ubuntu-latest', '3.14', 'copy'), ci_plan.SELECTED_CELLS)
        self.assertTrue(all(i['shards'] == 1 for i in result['matrix']['include']))

    def test_only_one_macos_cell_blocks_and_every_windows_cell_and_python_314_are_informational(self):
        # K3-K5: `informational` of a cell comes from the plan (one source for the tests and for continue-on-error of ci.yml)
        for tier_event, ref, changed in (('push', 'main', None), ('pull_request', 'release/2.1.0', ['README.md']), ('pull_request', 'fix/x', ['skillsync_workflow/status.py']),
                                         ('pull_request', 'docs/x', ['docs/upgrading.md'])):
            result = ci_plan.plan(tier_event, ref, set(), 'b', 'HEAD', ROOT, changed)
            for item in result['matrix']['include']:
                cell = (item['os'], item['python'], item['mode'])
                with self.subTest(tier=result['tier'], cell=cell):
                    self.assertIs(item['informational'], ci_plan.informational(cell))
                    want = item['os'] == 'windows-latest' or item['python'] == '3.14' or (item['os'] == 'macos-latest' and cell != ('macos-latest', '3.13', 'copy'))
                    self.assertIs(item['informational'], want)
        blocking_macos = {cell for cell in ci_plan.full_cells() if cell[0] == 'macos-latest' and not ci_plan.informational(cell)}
        self.assertEqual(blocking_macos, {('macos-latest', '3.13', 'copy')})

    def test_a_large_selected_set_uses_two_shards(self):
        original = ci_plan.SELECTED_SPLIT
        ci_plan.SELECTED_SPLIT = 5      # the guard set alone is 12 modules
        try:
            result = ci_plan.plan('pull_request', 'fix/x', set(), 'b', 'HEAD', ROOT, ['skillsync_workflow/status.py'])
        finally:
            ci_plan.SELECTED_SPLIT = original
        self.assertEqual(len(result['matrix']['include']), 2 * len(ci_plan.SELECTED_CELLS))

    def git_repo(self):
        directory = tempfile.mkdtemp(prefix='skillsync-ciplan-git-')
        self.addCleanup(__import__('shutil').rmtree, directory, ignore_errors=True)
        def git(*args):
            return subprocess.run(['git', '-C', directory, '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', '-c', 'commit.gpgsign=false', *args],
                                  check=True, capture_output=True, text=True).stdout.strip()
        git('init', '-q')
        return directory, git

    def write(self, directory, files):
        for name, text in files.items():
            path = os.path.join(directory, *name.split('/'))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'w', encoding='utf-8') as handle:
                handle.write(text)

    def test_the_git_path_selects_modules_and_falls_back_to_release(self):
        directory, git = self.git_repo()
        self.write(directory, {'skillsync_workflow/status.py': 'X = 1\n', 'tests/test_skillsync_status.py': 'from skillsync_workflow import status\n',
                               'tests/test_skillsync_other.py': 'pass\n', 'tests/test_skillsync_repo_hygiene.py': '', 'README.md': 'a\n'})
        git('add', '-A'); git('commit', '-q', '-m', 'base')
        base = git('rev-parse', 'HEAD')
        self.write(directory, {'skillsync_workflow/status.py': 'X = 2\n'})
        git('add', '-A'); git('commit', '-q', '-m', 'change')
        selected = ci_plan.plan('pull_request', 'fix/x', set(), base, 'HEAD', directory)
        self.assertEqual(selected['tier'], 'selected')
        self.assertIn('test_skillsync_status', selected['modules'])
        self.assertNotIn('test_skillsync_other', selected['modules'])
        # an empty diff (base == head) and an unknown base are not guessed: the release matrix
        self.assertEqual(ci_plan.plan('pull_request', 'fix/x', set(), git('rev-parse', 'HEAD'), 'HEAD', directory)['tier'], 'release')
        unknown = ci_plan.plan('pull_request', 'fix/x', set(), '0' * 40, 'HEAD', directory)
        self.assertEqual(unknown['tier'], 'release')
        self.assertEqual(unknown['modules'], [])
        # a pull request without a base sha at all (the event carries none) is unknown as well
        self.assertEqual(ci_plan.plan('pull_request', 'fix/x', set(), '', 'HEAD', directory)['tier'], 'release')

    def mapped_repo(self, systems, subprocess_test=False):
        """A change of `status` where the map shows that the test of `status` does not load it; returns the plan.
        `subprocess_test`: also a test that neither imports nor names anything, whose entry in the map holds `status`."""
        directory, git = self.git_repo()
        files = {'skillsync_workflow/__init__.py': '', 'skillsync_workflow/status.py': 'X = 1\n',
                 'tests/test_skillsync_status.py': 'from skillsync_workflow import status\n', 'tests/test_skillsync_repo_hygiene.py': ''}
        if subprocess_test:
            files['tests/test_skillsync_sub.py'] = 'import subprocess\n'
        self.write(directory, files)
        if systems is not None:
            sha = hashlib.sha256(files['tests/test_skillsync_status.py'].encode()).hexdigest()
            entry = {'sha': sha, 'helpers': {}, 'loads': ['skillsync_workflow']}
            tests = {'tests.test_skillsync_status': entry}
            if subprocess_test:
                tests['tests.test_skillsync_sub'] = {'loads': ['skillsync_workflow.status']}
            self.write(directory, {ci_plan.merge_modules.MAP_PATH: json.dumps({
                'version': 1, 'systems': systems, 'edges': {'skillsync_workflow': [], 'skillsync_workflow.status': []},
                'tests': tests})})
        git('add', '-A'); git('commit', '-q', '-m', 'base')
        base = git('rev-parse', 'HEAD')
        self.write(directory, {'skillsync_workflow/status.py': 'X = 2\n'})
        git('add', '-A'); git('commit', '-q', '-m', 'change')
        return ci_plan.plan('pull_request', 'fix/x', set(), base, 'HEAD', directory)

    def narrow_systems(self, result):
        return {cell['os'] for cell in result['matrix']['include'] if cell.get('narrow')}

    def test_only_the_cells_of_the_mapped_systems_run_the_narrowed_list(self):
        for systems, cells in ((['linux'], {'ubuntu-latest'}), (['darwin', 'linux'], {'ubuntu-latest', 'macos-latest'}),
                               (['windows'], {'windows-latest'})):
            with self.subTest(systems=systems):
                result = self.mapped_repo(systems)
                self.assertEqual(self.narrow_systems(result), cells)
                self.assertIn('test_skillsync_status', result['modules'])          # what an unmapped system runs
                self.assertNotIn('test_skillsync_status', result['modulesNarrowed'])
                self.assertIn('test_skillsync_repo_hygiene', result['modulesNarrowed'])

    def test_every_cell_gets_the_modules_the_map_adds(self):
        for systems, cells in ((['linux'], {'ubuntu-latest'}), (['darwin', 'linux'], {'ubuntu-latest', 'macos-latest'}),
                               (['windows'], {'windows-latest'})):
            with self.subTest(systems=systems):
                result = self.mapped_repo(systems, subprocess_test=True)
                self.assertEqual(self.narrow_systems(result), cells)
                self.assertIn('test_skillsync_sub', result['modules'])
                self.assertIn('test_skillsync_sub', result['modulesNarrowed'])
                self.assertNotIn('test_skillsync_status', result['modulesNarrowed'])

    def test_the_shards_of_a_cell_follow_its_own_list(self):
        original = ci_plan.SELECTED_SPLIT
        self.addCleanup(setattr, ci_plan, 'SELECTED_SPLIT', original)
        ci_plan.SELECTED_SPLIT = 2
        full, narrowed = ['a', 'b', 'c'], ['a', 'b']
        cells = ci_plan.selected_matrix(full, narrowed, ['linux'])['include']
        self.assertEqual({(i['os'], i.get('narrow', False), i['shards']) for i in cells},
                         {('ubuntu-latest', True, 1), ('macos-latest', False, 2), ('windows-latest', False, 2)})
        self.assertEqual({i['informational'] for i in cells if i['os'] == 'macos-latest'}, {False})    # the one macOS cell of the tier blocks

    def test_without_a_map_every_cell_runs_the_full_list(self):
        for systems in (None, []):
            with self.subTest(systems=systems):
                result = self.mapped_repo(systems)
                self.assertEqual(self.narrow_systems(result), set())
                self.assertIn('test_skillsync_status', result['modules'])
                self.assertEqual(result['modulesNarrowed'], [])

    def test_the_workflow_gives_the_narrowed_list_only_to_a_narrow_cell(self):
        text = (ROOT / '.github' / 'workflows' / 'ci.yml').read_text(encoding='utf-8')
        self.assertIn('modules_narrowed: ${{ steps.plan.outputs.modules_narrowed }}', text)
        self.assertIn('PLAN_MODULES: ${{ matrix.narrow && needs.plan.outputs.modules_narrowed || needs.plan.outputs.modules }}', text)

    def test_a_failure_of_the_module_selection_itself_is_release(self):
        original = ci_plan.merge_modules.select
        def broken(*args, **kwargs):
            raise ci_plan.merge_modules.GitError('boom')
        ci_plan.merge_modules.select = broken
        try:
            directory, git = self.git_repo()
            self.write(directory, {'a.py': ''})
            git('add', '-A'); git('commit', '-q', '-m', 'one')
            base = git('rev-parse', 'HEAD')
            self.write(directory, {'skillsync_workflow/status.py': 'X = 1\n'})
            git('add', '-A'); git('commit', '-q', '-m', 'two')
            result = ci_plan.plan('pull_request', 'fix/x', set(), base, 'HEAD', directory)
        finally:
            ci_plan.merge_modules.select = original
        self.assertEqual(result['tier'], 'release')
        self.assertIn('boom', result['reason'])

    def test_cli_dry_run_writes_github_outputs(self):
        handle, name = tempfile.mkstemp(prefix='skillsync-ciplan-')
        os.close(handle)
        out = Path(name)
        self.addCleanup(out.unlink, missing_ok=True)
        done = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'ci_plan.py'), '--event', 'pull_request', '--head-ref', 'x', '--changed', 'README.md',
                               '--github-output', str(out)], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        values = dict(line.split('=', 1) for line in out.read_text(encoding='utf-8').splitlines())
        self.assertEqual(values['tier'], 'docs')
        self.assertEqual(len(json.loads(values['matrix'])['include']), 1)
        self.assertIn('test_skillsync_ci_workflows', values['modules'].split())
        self.assertEqual(values['modules_narrowed'], '')   # written for every plan: the workflow reads it


if __name__ == '__main__':
    unittest.main()
