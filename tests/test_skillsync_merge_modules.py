"""`scripts/merge_modules.py`: the test set for a merge, computed from the diff, with a reason per module.

The three regressions that motivated it are rebuilt as small synthetic repos (not from history): a changed doctor message
asserted literally by a test that never imports the module, a changed `status.py` reached by a test only through other modules,
and a new output field mirrored by `expected*.json` fixtures read by a test without any import of the product.
"""
import ast
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
import sys as _sys_tmp_paths  # noqa: E402
from pathlib import Path as _Path_tmp_paths  # noqa: E402
_sys_tmp_paths.path.insert(0, str(_Path_tmp_paths(__file__).resolve().parent))  # noqa: E402
from tmp_paths import descend  # noqa: E402
SCRIPT = ROOT / 'scripts' / 'merge_modules.py'
_sys_tmp_paths.path.insert(0, str(ROOT / 'scripts'))
import merge_modules  # noqa: E402


def run_git(repo, *args):
    subprocess.run(['git', '-C', str(repo), '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', '-c', 'commit.gpgsign=false', *args],
                   check=True, capture_output=True, text=True)


class Repo:
    def __init__(self, test):
        self.dir = Path(tempfile.mkdtemp(prefix='skillsync-mergemods-'))
        test.addCleanup(__import__('shutil').rmtree, self.dir, ignore_errors=True)
        run_git(self.dir, 'init', '-q')

    def write(self, files):
        for name, text in files.items():
            path = descend(self.dir, name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding='utf-8')

    def commit(self, message='c'):
        run_git(self.dir, 'add', '-A')
        run_git(self.dir, 'commit', '-q', '-m', message)
        return subprocess.run(['git', '-C', str(self.dir), 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout.strip()

    def select(self, base, head='HEAD', *extra):
        done = subprocess.run([sys.executable, str(SCRIPT), '--repo', str(self.dir), '--base', base, '--head', head, '--json', *extra],
                              capture_output=True, text=True)
        return done.returncode, (json.loads(done.stdout) if done.stdout.strip() else None), done.stderr


def modules(result):
    return {item['module']: item['reasons'] for item in result['modules']}


BASE = {
    'skillsync_workflow/__init__.py': '',
    'skillsync_workflow/common.py': 'X = 1\n',
    'skillsync_workflow/doctor.py': "MESSAGE = 'Missing installed skill'\n",
    'skillsync_workflow/status.py': 'VALUE = 1\n',
    'skillsync_workflow/cli.py': 'from . import status\n',
    'skillsync_workflow/delivery.py': "def out():\n    return {'mode': 'pr'}\n",
    'tests/__init__.py': '',
    'tests/test_skillsync_dispatch.py': "import subprocess\n\n\ndef test():\n    out = subprocess.run(['skillsync', 'doctor'])\n    assert 'Missing installed skill' in out\n",
    'tests/test_skillsync_ide_contract.py': 'from skillsync_workflow import cli\n',
    'tests/test_skillsync_status_fixtures.py': "import json\nEXPECTED = 'fixtures/status/expected.json'\n",
    'tests/fixtures/status/expected.json': '{"mode": "pr"}\n',
    'tests/test_skillsync_unrelated.py': "def test():\n    assert 1 + 1 == 2\n",
    'tests/test_skillsync_repo_hygiene.py': '',
    'tests/test_skillsync_duplicate_defs.py': '',
    'tests/test_skillsync_no_silent_return.py': '',
    'tests/test_skillsync_language_guard.py': '',
    'tests/test_skillsync_packaging.py': '',
    'tests/test_skillsync_import_graph.py': '',
    'tests/test_skillsync_package_knowledge.py': '',
}


class MergeModules(unittest.TestCase):
    def setUp(self):
        self.repo = Repo(self)
        self.repo.write(BASE)
        self.base = self.repo.commit('base')

    def test_changed_message_found_by_literal_without_import(self):
        self.repo.write({'skillsync_workflow/doctor.py': "MESSAGE = 'Missing installed skill: run link'\n"})
        self.repo.commit()
        code, result, _ = self.repo.select(self.base)
        found = modules(result)
        self.assertEqual(code, 0)
        self.assertIn('tests.test_skillsync_dispatch', found)
        self.assertTrue(any(reason.startswith('literal:') for reason in found['tests.test_skillsync_dispatch']))
        self.assertNotIn('tests.test_skillsync_unrelated', found)

    def test_generator_or_library_change_selects_the_tests_that_compare_the_link_artefacts(self):
        """180-O: these tests run `skillsync link` through a subprocess and name no product file, so only this rule selects them."""
        for changed in ('library/hooks/guard-commands.py', 'skillsync_workflow/cli.py', 'skillsync_workflow/guardhook.py', 'skillsync_workflow/selfcmd.py',
                        'library/skills/x/SKILL.md', 'library/instructions/_base.md',
                        'skillsync_workflow/machine_config.py', 'skillsync_workflow/locks.py', 'skillsync_workflow/project_context.py',
                        'skillsync_workflow/projectcfg.py', 'skillsync_workflow/hooksync.py'):
            with self.subTest(changed=changed):
                repo = Repo(self)
                repo.write(BASE)
                repo.write({'tests/test_skillsync_layers_equivalence.py': "def test():\n    pass\n", 'tests/test_skillsync_worktree_links.py': "def test():\n    pass\n",
                            changed: 'A = 1\n'})
                base = repo.commit('with the artefact tests')
                repo.write({changed: 'A = 2\n'})
                repo.commit()
                code, result, _ = repo.select(base)
                found = modules(result)
                self.assertEqual(code, 0)
                for name in ('tests.test_skillsync_layers_equivalence', 'tests.test_skillsync_worktree_links'):
                    self.assertTrue(any(reason.startswith('artefact:') for reason in found.get(name, [])), found)
                self.assertNotIn('tests.test_skillsync_unrelated', found)

    def test_a_deleted_artefact_source_selects_nothing_by_this_rule(self):
        self.repo.write({'tests/test_skillsync_layers_equivalence.py': "def test():\n    pass\n", 'library/hooks/old.py': 'A = 1\n'})
        base = self.repo.commit('with the artefact test and a hook')
        (self.repo.dir / 'library/hooks/old.py').unlink()
        self.repo.commit('delete the hook')
        _, result, _ = self.repo.select(base)
        found = modules(result)
        self.assertFalse(any(reason.startswith('artefact:') for reason in found.get('tests.test_skillsync_layers_equivalence', [])), found)

    def test_a_change_outside_the_artefact_sources_leaves_the_artefact_tests_out(self):
        self.repo.write({'tests/test_skillsync_layers_equivalence.py': "def test():\n    pass\n"})
        base = self.repo.commit('with the artefact test')
        self.repo.write({'skillsync_workflow/status.py': 'VALUE = 2\n'})
        self.repo.commit()
        _, result, _ = self.repo.select(base)
        self.assertNotIn('tests.test_skillsync_layers_equivalence', modules(result))

    def engine_run(self, base, env_value):
        env = {key: value for key, value in os.environ.items() if key != 'SKILLSYNC_PROTOTYPE_ENGINE_V2_SOURCE'}
        if env_value:
            env['SKILLSYNC_PROTOTYPE_ENGINE_V2_SOURCE'] = env_value
        done = subprocess.run([sys.executable, str(SCRIPT), '--repo', str(self.repo.dir), '--base', base, '--head', 'HEAD', '--json'], capture_output=True, text=True, env=env)
        return done.returncode, modules(json.loads(done.stdout)), done.stderr

    def test_a_change_of_the_engine_selects_the_freshness_test_and_warns_without_the_variable(self):
        """180-AA: the library source and the copy of the engine are not named by the test, so only this rule selects it."""
        for changed in ('library/skills/prototype/assets/repo/prototype.js', 'tests/fixtures/prototype/engine-v2/prototype.js'):
            with self.subTest(changed=changed):
                repo = Repo(self)
                repo.write(BASE)
                repo.write({'tests/test_skillsync_prototype_engine.py': "def test():\n    pass\n", changed: 'A = 1\n'})
                base = repo.commit('with the engine test')
                repo.write({changed: 'A = 2\n'})
                repo.commit()
                self.repo = repo
                code, found, stderr = self.engine_run(base, '')
                self.assertEqual(code, 0)
                self.assertTrue(any(reason.startswith('engine:') for reason in found.get('tests.test_skillsync_prototype_engine', [])), found)
                self.assertIn('WARNING', stderr)
                self.assertIn('SKILLSYNC_PROTOTYPE_ENGINE_V2_SOURCE', stderr)
                _, _, quiet = self.engine_run(base, '/x/prototype.js')
                self.assertNotIn('WARNING', quiet)

    def test_a_change_elsewhere_leaves_the_engine_test_and_the_warning_out(self):
        self.repo.write({'tests/test_skillsync_prototype_engine.py': "def test():\n    pass\n"})
        base = self.repo.commit('with the engine test')
        self.repo.write({'skillsync_workflow/status.py': 'VALUE = 3\n'})
        self.repo.commit()
        code, found, stderr = self.engine_run(base, '')
        self.assertEqual(code, 0)
        self.assertFalse(any(reason.startswith('engine:') for reason in found.get('tests.test_skillsync_prototype_engine', [])), found)
        self.assertNotIn('WARNING', stderr)

    def test_a_deleted_engine_source_selects_nothing_by_the_engine_rule(self):
        self.repo.write({'tests/test_skillsync_prototype_engine.py': "def test():\n    pass\n", 'library/skills/prototype/assets/repo/prototype.js': 'A = 1\n'})
        base = self.repo.commit('with the engine')
        (self.repo.dir / 'library/skills/prototype/assets/repo/prototype.js').unlink()
        self.repo.commit('delete')
        _, found, _ = self.engine_run(base, '')
        self.assertFalse(any(reason.startswith('engine:') for reason in found.get('tests.test_skillsync_prototype_engine', [])), found)

    def test_a_change_of_a_skill_selects_the_tests_that_read_the_skills_by_a_list_or_a_glob(self):
        # these tests name no changed file (an EXPECTED dict, a glob over `*/SKILL.md`, the translation lock), so no other rule sees them
        readers = ('test_skillsync_skill_argument_hint', 'test_skillsync_skill_frontmatter', 'test_skillsync_core_en')
        cases = (('library/skills/feature/SKILL.md', 'edit'), ('layers/core-en/skills/feature/SKILL.md', 'edit'), ('library/skills/feature/SKILL.md', 'delete'))
        for changed, how in cases:
            with self.subTest(changed=changed, how=how):
                repo = Repo(self)
                repo.write(BASE)
                repo.write({f'tests/{name}.py': "def test():\n    pass\n" for name in readers})
                repo.write({changed: 'one\n'})
                base = repo.commit('base')
                if how == 'delete':
                    descend(repo.dir, changed).unlink()
                else:
                    repo.write({changed: 'two\n'})
                repo.commit('change')
                code, result, err = repo.select(base)
                self.assertEqual(code, 0, err)
                found = modules(result)
                for name in readers:
                    self.assertTrue(any(reason.startswith(f'skills: {changed}') for reason in found.get('tests.' + name, [])), (name, found))

    def test_a_change_outside_the_skills_leaves_the_skill_readers_out(self):
        self.repo.write({'tests/test_skillsync_skill_argument_hint.py': "def test():\n    pass\n", 'tests/test_skillsync_core_en.py': "def test():\n    pass\n"})
        base = self.repo.commit('readers')
        self.repo.write({'library/agents/x.md': 'a\n'})
        self.repo.commit('change')
        code, result, err = self.repo.select(base)
        self.assertEqual(code, 0, err)
        self.assertNotIn('tests.test_skillsync_skill_argument_hint', modules(result))
        self.assertNotIn('tests.test_skillsync_core_en', modules(result))

    def test_a_change_of_a_skill_a_role_or_a_layer_yaml_selects_the_size_budget_test(self):
        # the budget test checks the size of the skills and roles of `library/` and `layers/core-en/` against the ratchets and names no changed file
        cases = (('library/skills/skillsync/SKILL.md', 'edit'), ('library/agents/x.md', 'edit'), ('layers/core-en/agents/x.md', 'edit'),
                 ('layers/core-en/skills/x/SKILL.md', 'edit'), ('library/layer.yaml', 'edit'), ('layers/core-en/layer.yaml', 'edit'),
                 ('library/agents/x.md', 'delete'))
        for changed, how in cases:
            with self.subTest(changed=changed, how=how):
                repo = Repo(self)
                repo.write(BASE)
                repo.write({'tests/test_skillsync_library_budget.py': "def test():\n    pass\n", changed: 'one\n'})
                base = repo.commit('base')
                if how == 'delete':
                    descend(repo.dir, changed).unlink()
                else:
                    repo.write({changed: 'two\n'})
                repo.commit('change')
                code, result, err = repo.select(base)
                self.assertEqual(code, 0, err)
                found = modules(result)
                self.assertTrue(any(reason.startswith(f'budget: {changed}') for reason in found.get('tests.test_skillsync_library_budget', [])), found)

    def test_a_change_outside_the_skills_and_roles_leaves_the_size_budget_test_out(self):
        self.repo.write({'tests/test_skillsync_library_budget.py': "def test():\n    pass\n"})
        base = self.repo.commit('budget test')
        self.repo.write({'docs/x.md': 'a\n', 'library/instructions/x.md': 'a\n', 'layers/core-en/hooks/x.md': 'a\n'})
        self.repo.commit('change')
        code, result, err = self.repo.select(base)
        self.assertEqual(code, 0, err)
        self.assertNotIn('tests.test_skillsync_library_budget', modules(result))

    def test_changed_status_reaches_test_through_another_module(self):
        self.repo.write({'skillsync_workflow/status.py': 'VALUE = 2\n'})
        self.repo.commit()
        _, result, _ = self.repo.select(self.base)
        found = modules(result)
        self.assertIn('tests.test_skillsync_ide_contract', found)
        reason = found['tests.test_skillsync_ide_contract'][0]
        self.assertTrue(reason.startswith('import:') and 'skillsync_workflow.cli' in reason and reason.endswith('skillsync_workflow.status'), reason)
        self.assertNotIn('tests.test_skillsync_unrelated', found)

    def dynamic_selection(self, call):
        """The modules selected by a change of `locks.py` that only `server.py` loads, with `call`."""
        repo = Repo(self)
        repo.write(BASE)
        repo.write({'skillsync_workflow/locks.py': 'X = 1\n',
                    'skillsync_workflow/server.py': f"import importlib\nNAME = '.locks'\nif __package__:\n    _locks = {call}\n",
                    'tests/test_skillsync_server.py': 'from skillsync_workflow import server\n'})
        base = repo.commit('a dynamic load')
        repo.write({'skillsync_workflow/locks.py': 'X = 2\n'})
        repo.commit()
        code, result, err = repo.select(base)
        self.assertEqual(code, 0, err)
        return modules(result)

    def test_a_written_import_module_of_a_sibling_is_a_dependency(self):
        for call in ("importlib.import_module('.locks', __package__)", "importlib.import_module('.locks', package=__package__)"):
            with self.subTest(call=call):
                found = self.dynamic_selection(call)
                self.assertEqual(found.get('tests.test_skillsync_server'),
                                 ['import: tests.test_skillsync_server -> skillsync_workflow.server -> skillsync_workflow.locks'])
                self.assertNotIn('tests.test_skillsync_unrelated', found)

    def test_a_name_or_a_package_from_a_variable_is_no_dependency(self):
        for call in ('importlib.import_module(NAME, __package__)', "importlib.import_module('.locks', NAME)",
                     "importlib.import_module(f'.{NAME}', __package__)", "importlib.import_module('.locks')"):
            with self.subTest(call=call):
                self.assertNotIn('tests.test_skillsync_server', self.dynamic_selection(call))

    def test_the_prototype_server_tests_follow_the_modules_the_server_loads_dynamically(self):
        """The real checkout, a change of `locks.py` alone: `prototype_server` has no static import of the package, so only the written
        `import_module` call reaches it."""
        with mock.patch.object(merge_modules, 'changed_files', return_value={'skillsync_workflow/locks.py': 'M'}), \
                mock.patch.object(merge_modules, 'diff_literals', return_value=set()):
            found = modules(merge_modules.select(ROOT, 'base', 'head'))
        self.assertIn('import: tests.test_skillsync_prototype_server -> skillsync_workflow.prototype_server -> skillsync_workflow.locks',
                      found.get('tests.test_skillsync_prototype_server', []))

    def bare_script_selection(self, files, change=None, delete=()):
        self.repo.write(files)
        base = self.repo.commit('scripts')
        for name in delete:
            descend(self.repo.dir, name).unlink()
        self.repo.write(change or {})
        self.repo.commit('change')
        code, result, err = self.repo.select(base)
        self.assertEqual(code, 0, err)
        return modules(result)

    def test_a_script_imported_by_a_bare_name_is_a_dependency(self):
        """The tests put `scripts/` on `sys.path` and write `import <script>`: also inside a function, with `from`, and through another script."""
        cases = {'top': ({}, 'import tool\n', 'tool'), 'function': ({}, 'def test():\n    import tool\n', 'tool'),
                 'from': ({}, 'from tool import X\n', 'tool'),
                 'through a script': ({'scripts/outer.py': 'import tool\n'}, 'import outer\n', 'outer -> scripts.tool')}
        for name, (extra, source, trail) in cases.items():
            with self.subTest(name):
                self.setUp()
                found = self.bare_script_selection(dict(extra, **{'scripts/tool.py': 'X = 1\n', 'tests/test_skillsync_tool.py': source}),
                                                   {'scripts/tool.py': 'X = 2\n'})
                chain = trail if name == 'through a script' else 'tool'
                self.assertEqual(found.get('tests.test_skillsync_tool'), [f'import: tests.test_skillsync_tool -> scripts.{chain}'])
                self.assertNotIn('tests.test_skillsync_unrelated', found)

    def test_a_deleted_script_imported_by_a_bare_name_selects_the_test(self):
        found = self.bare_script_selection({'scripts/tool.py': 'X = 1\n', 'tests/test_skillsync_tool.py': 'import tool\n'},
                                           delete=('scripts/tool.py',))
        self.assertEqual(found.get('tests.test_skillsync_tool'), ['import: tests.test_skillsync_tool imports deleted tool'])
        self.setUp()   # the same through another script
        found = self.bare_script_selection({'scripts/tool.py': 'X = 1\n', 'scripts/outer.py': 'import tool\n',
                                            'tests/test_skillsync_tool.py': 'import outer\n'}, delete=('scripts/tool.py',))
        self.assertEqual(found.get('tests.test_skillsync_tool'), ['import: tests.test_skillsync_tool -> scripts.outer imports deleted tool'])

    def test_a_bare_name_that_is_both_a_helper_and_a_script_depends_on_both(self):
        files = {'tests/shared.py': 'X = 1\n', 'scripts/shared.py': 'X = 1\n', 'tests/test_skillsync_shared.py': 'import shared\n'}
        for changed, module in (('tests/shared.py', 'tests.shared'), ('scripts/shared.py', 'scripts.shared')):
            with self.subTest(changed):
                self.setUp()
                found = self.bare_script_selection(files, {changed: 'X = 2\n'})
                self.assertEqual(found.get('tests.test_skillsync_shared'), [f'import: tests.test_skillsync_shared -> {module}'])

    def test_a_bare_name_of_a_product_module_is_no_dependency(self):
        for name, change, delete in (('changed', {'skillsync_workflow/status.py': 'VALUE = 2\n'}, ()), ('deleted', None, ('skillsync_workflow/status.py',))):
            with self.subTest(name):
                self.setUp()
                found = self.bare_script_selection({'tests/test_skillsync_tool.py': 'import status\n'}, change, delete)
                self.assertNotIn('tests.test_skillsync_tool', found)

    def test_the_real_tests_follow_the_scripts_they_import(self):
        """The real checkout, one script changed at a time: these tests import it by a bare name,
        directly or through another script, so the `import` rule must name them."""
        for script, test in (('check_release', 'install_ps1'), ('check_skips', 'ci_run_modules'), ('check_wheel', 'adapter_contract'),
                             ('import_graph', 'merge_modules'), ('merge_modules', 'platform_sensitive')):
            with self.subTest(script), mock.patch.object(merge_modules, 'changed_files', return_value={f'scripts/{script}.py': 'M'}), \
                    mock.patch.object(merge_modules, 'diff_literals', return_value=set()):
                found = modules(merge_modules.select(ROOT, 'base', 'head'))
                reasons = found.get('tests.test_skillsync_' + test, [])
                self.assertTrue(any(r.startswith('import:') and script in r for r in reasons), reasons)

    def test_new_output_field_selects_test_reading_expected_fixtures(self):
        self.repo.write({'skillsync_workflow/delivery.py': "def out():\n    return {'mode': 'pr', 'commits': []}\n"})
        self.repo.commit()
        _, result, _ = self.repo.select(self.base)
        found = modules(result)
        self.assertIn('tests.test_skillsync_status_fixtures', found)
        self.assertTrue(any(reason.startswith('expected:') for reason in found['tests.test_skillsync_status_fixtures']))
        self.assertNotIn('tests.test_skillsync_unrelated', found)

    def test_changed_fixture_selects_its_reader(self):
        self.repo.write({'tests/fixtures/status/expected.json': '{"mode": "direct"}\n'})
        self.repo.commit()
        _, result, _ = self.repo.select(self.base)
        found = modules(result)
        self.assertTrue(any(reason.startswith('fixture:') for reason in found['tests.test_skillsync_status_fixtures']))
        self.assertNotIn('tests.test_skillsync_unrelated', found)

    def test_changed_test_and_guards_always(self):
        self.repo.write({'tests/test_skillsync_unrelated.py': "def test():\n    assert 2 + 2 == 4\n"})
        self.repo.commit()
        _, result, _ = self.repo.select(self.base)
        found = modules(result)
        self.assertEqual(found['tests.test_skillsync_unrelated'], ['changed: test file changed'])
        self.assertEqual(found['tests.test_skillsync_repo_hygiene'], ['guard: fixed guard set'])
        self.assertEqual(found['tests.test_skillsync_packaging'], ['guard: fixed guard set'])
        for guard in ('duplicate_defs', 'no_silent_return'):   # the guards of the test files themselves (180-A5)
            self.assertEqual(found['tests.test_skillsync_' + guard], ['guard: fixed guard set'])
        self.assertEqual(found['tests.test_skillsync_language_guard'], ['guard: fixed guard set'])   # it scans files that it does not name

    def test_a_change_that_only_adds_a_module_selects_the_package_map_test(self):
        self.repo.write({'skillsync_workflow/added.py': 'X = 1\n'})
        self.repo.commit('add a module')
        code, result, err = self.repo.select(self.base)
        self.assertEqual(code, 0, err)
        self.assertEqual(modules(result)['tests.test_skillsync_import_graph'], ['guard: fixed guard set'])
        self.assertEqual(modules(result)['tests.test_skillsync_package_knowledge'], ['guard: fixed guard set'])

    def test_helper_change_selects_importers_and_path_rule(self):
        self.repo.write({'tests/helpers.py': 'X = 1\n', 'tests/test_skillsync_uses_helper.py': 'import helpers\n',
                         'tests/test_skillsync_runs_script.py': "P = ['skillsync_workflow', 'common.py']\n"})
        base = self.repo.commit('add')
        self.repo.write({'tests/helpers.py': 'X = 2\n', 'skillsync_workflow/common.py': 'X = 2\n'})
        self.repo.commit()
        _, result, _ = self.repo.select(base)
        found = modules(result)
        self.assertIn('tests.test_skillsync_uses_helper', found)
        self.assertTrue(any(reason.startswith('path:') for reason in found['tests.test_skillsync_runs_script']))

    def test_unparsable_test_is_selected_and_deleted_is_not(self):
        self.repo.write({'tests/test_skillsync_broken.py': 'def (:\n'})
        self.repo.commit()
        run_git(self.repo.dir, 'rm', '-q', 'tests/test_skillsync_unrelated.py')
        self.repo.commit('rm')
        _, result, _ = self.repo.select(self.base)
        found = modules(result)
        self.assertIn('unparsable: test file does not parse', found['tests.test_skillsync_broken'])
        self.assertNotIn('tests.test_skillsync_unrelated', found)

    def test_deleted_product_module_selects_its_importer(self):
        run_git(self.repo.dir, 'mv', 'skillsync_workflow/status.py', 'skillsync_workflow/state.py')
        self.repo.commit('rename')
        self.repo.write({'tests/test_skillsync_old_import.py': 'from skillsync_workflow import status\n'})
        base = self.base
        self.repo.commit('x')
        _, result, _ = self.repo.select(base)
        found = modules(result)
        self.assertTrue(any('imports deleted skillsync_workflow.status' in r for r in found['tests.test_skillsync_old_import']), found)
        self.assertNotIn('tests.test_skillsync_unrelated', found)

    def test_identifier_literals_and_scripts_do_not_select_the_suite(self):
        # a new script holding 'skillsync_workflow' and 'test_skillsync_x' strings (as merge_modules itself does) must not pull in
        # every test that mentions those words, nor the tests that read expected* fixtures
        self.repo.write({'scripts/tool.py': "DIRS = ('skillsync_workflow', 'test_skillsync_something')\nMSG = 'one two three'\n",
                         'tests/test_skillsync_mentions.py': "A = 'skillsync_workflow'\nB = 'test_skillsync_something'\nC = 'expected'\n"})
        self.repo.commit()
        _, result, _ = self.repo.select(self.base)
        found = modules(result)
        self.assertEqual(found['tests.test_skillsync_mentions'], ['changed: test file changed'])
        self.assertNotIn('tests.test_skillsync_status_fixtures', found)
        self.assertNotIn('tests.test_skillsync_dispatch', found)

    def test_deleted_module_reaches_untouched_test_through_another_module(self):
        run_git(self.repo.dir, 'rm', '-q', 'skillsync_workflow/status.py')
        self.repo.commit('rm status')
        _, result, _ = self.repo.select(self.base)
        found = modules(result)
        self.assertTrue(any('imports deleted skillsync_workflow.status' in r for r in found['tests.test_skillsync_ide_contract']), found)
        self.assertNotIn('tests.test_skillsync_unrelated', found)

    def test_deleted_bare_helper_selects_untouched_importer(self):
        self.repo.write({'tests/helpers.py': 'X = 1\n', 'tests/test_skillsync_uses_helper.py': 'import helpers\n'})
        base = self.repo.commit('add')
        run_git(self.repo.dir, 'rm', '-q', 'tests/helpers.py')
        self.repo.commit('rm')
        _, result, _ = self.repo.select(base)
        self.assertTrue(any('imports deleted' in r for r in modules(result)['tests.test_skillsync_uses_helper']))

    def test_checkout_must_be_head(self):
        run_git(self.repo.dir, 'checkout', '-q', '-b', 'feature')
        self.repo.write({'skillsync_workflow/status.py': 'VALUE = 3\n'})
        self.repo.commit('f')
        run_git(self.repo.dir, 'checkout', '-q', self.base)
        code, _, error = self.repo.select(self.base, 'feature')
        self.assertEqual(code, 2)
        self.assertIn('check out the merged tree', error)

    def test_package_init_relative_import_and_bare_fixture_helper(self):
        self.repo.write({'skillsync_workflow/__init__.py': 'from .status import VALUE\n',
                         'tests/fixtures/layers/make_baseline.py': 'X = 1\n',
                         'tests/test_skillsync_baseline.py': 'import make_baseline\n',
                         'tests/test_skillsync_sub_only.py': 'import skillsync_workflow.cli\n'})
        base = self.repo.commit('add')
        self.repo.write({'tests/fixtures/layers/make_baseline.py': 'X = 2\n', 'skillsync_workflow/status.py': 'VALUE = 9\n'})
        self.repo.commit()
        _, result, _ = self.repo.select(base)
        found = modules(result)
        self.assertIn('tests.test_skillsync_baseline', found)
        self.assertIn('tests.test_skillsync_sub_only', found)  # runs the package __init__, which imports status

    def test_a_version_bump_of_the_package_init_selects_the_version_tests_not_every_importer(self):
        self.repo.write({'skillsync_workflow/__init__.py': '"""Doc."""\n\n__version__ = "1.0.0"\n', 'tests/test_skillsync_version.py': 'from skillsync_workflow import __version__\n'})
        base = self.repo.commit('init with a version')
        self.repo.write({'skillsync_workflow/__init__.py': '"""Doc."""\n\n__version__ = "1.0.1"\n'})
        self.repo.commit()
        _, result, _ = self.repo.select(base)
        found = modules(result)
        self.assertTrue(found['tests.test_skillsync_version'][0].startswith('version:'), found)
        self.assertNotIn('tests.test_skillsync_ide_contract', found)       # imports the package, but not the version
        self.assertNotIn('tests.test_skillsync_unrelated', found)

    def test_any_other_change_of_the_package_init_still_selects_its_importers(self):
        self.repo.write({'skillsync_workflow/__init__.py': '__version__ = "1.0.0"\n'})
        base = self.repo.commit('init')
        self.repo.write({'skillsync_workflow/__init__.py': '__version__ = "1.0.1"\nVALUE = 2\n'})   # the bump plus another line
        self.repo.commit()
        _, result, _ = self.repo.select(base)
        self.assertIn('tests.test_skillsync_ide_contract', modules(result))

    def test_a_new_fixture_in_a_generic_directory_is_not_selected_by_the_directory_name(self):
        self.repo.write({'tests/test_skillsync_says_docs.py': "NAME = 'docs'\nOTHER = 'docs/guide.md'\n",
                         'tests/test_skillsync_reads_releases.py': "PATH = 'docs/releases.md'\n",
                         'tests/test_skillsync_reads_name.py': "NAME = 'releases.md'\n"})
        base = self.repo.commit('tests')
        self.repo.write({'tests/fixtures/docs/releases.md': 'x\n'})
        self.repo.commit()
        _, result, _ = self.repo.select(base)
        found = modules(result)
        self.assertNotIn('tests.test_skillsync_says_docs', found)
        self.assertIn('tests.test_skillsync_reads_releases', found)     # the last two components name the file
        self.assertIn('tests.test_skillsync_reads_name', found)         # so does the file name
        self.assertNotIn('tests.test_skillsync_unrelated', found)

    def test_a_fixture_in_a_specific_directory_is_still_selected_by_the_directory(self):
        self.repo.write({'tests/test_skillsync_reads_dir.py': "DIR = 'dashboard'\n"})
        base = self.repo.commit('tests')
        self.repo.write({'tests/fixtures/dashboard/new-case.json': '{}\n'})
        self.repo.commit()
        _, result, _ = self.repo.select(base)
        self.assertIn('tests.test_skillsync_reads_dir', modules(result))

    def test_unknown_revision_is_exit_2_and_text_output(self):
        code, _, error = self.repo.select('nonexistent')
        self.assertEqual(code, 2)
        self.assertIn('merge_modules:', error)
        done = subprocess.run([sys.executable, str(SCRIPT), '--repo', str(self.repo.dir), '--base', self.base, '--head', 'HEAD', '--names'], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0)
        self.assertIn('tests.test_skillsync_repo_hygiene', done.stdout.split())


# Narrowing of the `import` rule by the map of loaded modules (`tests/runtime-map.json`).

MAP_PATH = 'tests/runtime-map.json'
PKG = 'skillsync_workflow'
CLI, STATUS, COMMON, OTHER = (PKG + '.' + name for name in ('cli', 'status', 'common', 'other'))
CLI_USER = 'tests.test_skillsync_cli_user'
CLI_SOURCE = 'def run():\n    from . import status\n    return status\n'
STATUS_SOURCE = 'from . import common\nVALUE = 1\n'
STATUS_CHANGED = {'skillsync_workflow/status.py': 'from . import common\nVALUE = 2\n'}
NARROW_BASE = {
    'skillsync_workflow/__init__.py': '__version__ = "1.0.0"\n',
    'skillsync_workflow/cli.py': CLI_SOURCE,
    'skillsync_workflow/status.py': STATUS_SOURCE,
    'skillsync_workflow/common.py': 'X = 1\n',
    'skillsync_workflow/other.py': 'X = 1\n',
    'tests/__init__.py': '',
    'tests/test_skillsync_cli_user.py': 'from skillsync_workflow import cli\n',
}
# the static imports at the time of the recording
EDGES = {PKG: [], CLI: [PKG, STATUS], STATUS: [PKG, COMMON], COMMON: [], OTHER: []}
# what the run of `CLI_USER` really loaded: `status` is imported inside a function that the test never calls
LOADS = [PKG, CLI]


def lf_sha(path):
    return hashlib.sha256(path.read_bytes().replace(b'\r\n', b'\n')).hexdigest()


class NarrowingCase(unittest.TestCase):
    def setUp(self):
        self.repo = Repo(self)
        self.repo.write(NARROW_BASE)

    def entry(self, test=CLI_USER, loads=LOADS, helpers=()):
        return {'sha': lf_sha(descend(self.repo.dir, test.replace('.', '/') + '.py')),
                'helpers': {name: lf_sha(descend(self.repo.dir, name)) for name in helpers}, 'loads': list(loads)}

    def map_text(self, tests=None, edges=None, **top):
        data = {'version': 1, 'recordedAt': '2026-12-05', 'commit': '0' * 40, 'systems': [merge_modules.system_name()],
                'edges': EDGES if edges is None else edges, 'tests': {CLI_USER: self.entry()} if tests is None else tests}
        data.update(top)
        return json.dumps(data, indent=1, sort_keys=True) + '\n'

    def record(self, tests=None, edges=None, **top):
        self.repo.write({MAP_PATH: self.map_text(tests, edges, **top)})

    def change(self, files=None, delete=()):
        base = self.repo.commit('base')
        for name in delete:
            descend(self.repo.dir, name).unlink()
        self.repo.write(files or {})
        self.repo.commit('change')
        return base

    def selection(self, base, *extra):
        code, result, err = self.repo.select(base, 'HEAD', *extra)
        self.assertEqual(code, 0, err)
        return result

    def assert_dropped(self, result, test=CLI_USER):
        self.assertIn('narrowed', result)
        items = [item for item in result['narrowed'] if item['module'] == test]
        self.assertEqual(items, [{'module': test, 'dropped': True, 'why': 'not-loaded'}])
        self.assertNotIn(test, modules(result))

    def assert_kept_by_sources(self, result, test=CLI_USER):
        """The map would drop the test (it loads nothing that changed), but it reads the sources: the `sources` rule keeps it besides `import`."""
        found = modules(result)
        self.assertIn(test, found)
        self.assertTrue(any(reason.startswith('sources:') for reason in found[test]), found[test])
        self.assertEqual([item for item in result['narrowed'] if item['module'] == test], [])   # a test with another reason is not narrowed

    def assert_kept(self, result, why, test=CLI_USER):
        found = modules(result)
        self.assertIn(test, found)
        self.assertTrue(all(reason.startswith('import:') for reason in found[test]), found[test])   # the scenario isolates the narrowed rule
        self.assertIn('narrowed', result)
        items = [item for item in result['narrowed'] if item['module'] == test]
        self.assertEqual(len(items), 1, result['narrowed'])
        self.assertIs(items[0]['dropped'], False)
        self.assertIn(items[0]['why'], (why,) if isinstance(why, str) else why)


class NarrowingByLoads(NarrowingCase):
    def test_a_test_that_loaded_no_changed_module_is_dropped(self):
        self.record()
        self.assert_dropped(self.selection(self.change(STATUS_CHANGED)))

    def test_a_changed_module_in_the_loads_keeps_the_test(self):
        for loads, files in ((LOADS, {'skillsync_workflow/cli.py': CLI_SOURCE + 'X = 1\n'}), (LOADS + [STATUS], STATUS_CHANGED)):
            with self.subTest(loads=loads):
                self.setUp()
                self.record({CLI_USER: self.entry(loads=loads)})
                self.assert_kept(self.selection(self.change(files)), 'loads-changed')

    def test_a_deleted_module_in_the_loads_keeps_the_test(self):
        self.repo.write({'skillsync_workflow/gone.py': 'X = 1\n'})   # loaded at run time only, no static import names it
        self.record({CLI_USER: self.entry(loads=LOADS + [PKG + '.gone'])})
        base = self.change(STATUS_CHANGED, delete=('skillsync_workflow/gone.py',))
        self.assert_kept(self.selection(base), 'loads-changed')

    def test_each_test_is_judged_by_its_own_loads(self):
        self.repo.write({'tests/test_skillsync_status_user.py': 'from skillsync_workflow import status\n'})
        status_user = 'tests.test_skillsync_status_user'
        self.record({CLI_USER: self.entry(), status_user: self.entry(status_user, [PKG, STATUS, COMMON])})
        result = self.selection(self.change(STATUS_CHANGED))
        self.assert_dropped(result)
        self.assert_kept(result, 'loads-changed', status_user)

    def test_a_product_module_reached_through_a_helper_can_be_dropped(self):
        self.repo.write({'tests/helper_a.py': 'import helper_b\n', 'tests/helper_b.py': 'from skillsync_workflow import cli\n',
                         'tests/test_skillsync_cli_user.py': 'import helper_a\n'})
        self.record({CLI_USER: self.entry(helpers=('tests/helper_a.py', 'tests/helper_b.py'))})
        self.assert_dropped(self.selection(self.change(STATUS_CHANGED)))

    def test_crlf_files_match_the_hashes_of_their_lf_content(self):
        self.repo.write({'tests/helper_a.py': 'from skillsync_workflow import cli\n', 'tests/test_skillsync_cli_user.py': 'import helper_a\n'})
        self.record({CLI_USER: self.entry(helpers=('tests/helper_a.py',))})
        (self.repo.dir / 'tests/helper_a.py').write_bytes(b'from skillsync_workflow import cli\r\n')
        (self.repo.dir / 'tests/test_skillsync_cli_user.py').write_bytes(b'import helper_a\r\n')
        self.assert_dropped(self.selection(self.change(STATUS_CHANGED)))

    def test_a_version_only_change_of_the_package_init_does_not_stop_the_narrowing(self):
        self.record()
        files = dict(STATUS_CHANGED, **{'skillsync_workflow/__init__.py': '__version__ = "1.0.1"\n'})
        self.assert_dropped(self.selection(self.change(files)))


class NarrowingPerSystem(NarrowingCase):
    """The map narrows only for the systems it was recorded on."""

    def other(self):
        return next(name for name in merge_modules.SYSTEMS if name != merge_modules.system_name())

    def test_a_system_outside_the_map_drops_nothing(self):
        self.record(systems=[self.other()])
        base = self.change(STATUS_CHANGED)
        self.assert_kept(self.selection(base), 'system-not-mapped')
        self.assert_dropped(self.selection(base, '--system', self.other()))

    def test_the_system_option_judges_the_named_system(self):
        self.record()
        base = self.change(STATUS_CHANGED)
        self.assert_dropped(self.selection(base, '--system', merge_modules.system_name()))
        self.assert_kept(self.selection(base, '--system', self.other()), 'system-not-mapped')

    def test_a_map_without_a_list_of_systems_is_unreadable(self):
        for systems in (None, 'linux', [1]):
            with self.subTest(systems=systems):
                self.setUp()
                self.record(systems=systems)
                self.assert_kept(self.selection(self.change(STATUS_CHANGED)), 'unreadable-map')


class NarrowingByNewEdges(NarrowingCase):
    # `other` is the only change of the range; the import that leads to it appears after the recording, before the base

    def after_recording(self, files, edges=None):
        self.record(edges=edges)
        self.repo.write(files)
        return self.change({'skillsync_workflow/other.py': 'X = 2\n'})

    def test_a_new_import_of_a_loaded_module_widens_the_entry(self):
        cases = {'at the top': 'from . import other\n' + CLI_SOURCE,
                 'inside a function': CLI_SOURCE + '\n\ndef late():\n    from . import other\n    return other\n',
                 'literal import_module': "import importlib\n" + CLI_SOURCE + "\n\ndef late():\n    return importlib.import_module('.other', __package__)\n"}
        for name, source in cases.items():
            with self.subTest(name):
                self.setUp()
                self.assert_kept(self.selection(self.after_recording({'skillsync_workflow/cli.py': source})), 'loads-changed')

    def test_a_new_import_added_in_the_range_itself_widens_the_entry(self):
        self.record()
        base = self.change({'skillsync_workflow/cli.py': 'from . import common\n' + CLI_SOURCE, 'skillsync_workflow/common.py': 'X = 2\n'})
        self.assert_kept(self.selection(base), 'loads-changed')

    def test_a_new_target_brings_everything_it_imports_also_by_recorded_edges(self):
        self.repo.write({'skillsync_workflow/middle.py': 'from . import deeper\n', 'skillsync_workflow/deeper.py': 'from . import other\n'})
        edges = dict(EDGES, **{PKG + '.middle': [PKG, PKG + '.deeper'], PKG + '.deeper': [PKG, OTHER]})
        base = self.after_recording({'skillsync_workflow/cli.py': 'from . import middle\n' + CLI_SOURCE}, edges)
        self.assert_kept(self.selection(base), 'loads-changed')

    def test_a_new_target_unknown_to_the_map_is_followed(self):
        base = self.after_recording({'skillsync_workflow/cli.py': 'from . import fresh\n' + CLI_SOURCE, 'skillsync_workflow/fresh.py': 'from . import other\n'})
        self.assert_kept(self.selection(base), 'loads-changed')

    def test_a_new_import_of_a_module_that_was_not_loaded_widens_nothing(self):
        base = self.after_recording({'skillsync_workflow/status.py': 'from . import common, other\nVALUE = 1\n'})
        self.assert_dropped(self.selection(base))


class NarrowingNeedsData(NarrowingCase):
    # missing or doubtful data keeps today's selection and the output says why

    def test_no_map(self):
        self.assert_kept(self.selection(self.change(STATUS_CHANGED)), 'no-map')

    def test_unreadable_map(self):
        for content, why in ((b'{"version": 1, ', 'unreadable-map'), (b'\xff\xfe\x00', 'unreadable-map'), (b'[]\n', ('unreadable-map', 'version'))):
            with self.subTest(content=content):
                self.setUp()
                (self.repo.dir / MAP_PATH).write_bytes(content)
                self.assert_kept(self.selection(self.change(STATUS_CHANGED)), why)

    def test_unknown_version(self):
        for version in (2, '1', None):
            with self.subTest(version=version):
                self.setUp()
                self.record(version=version)
                self.assert_kept(self.selection(self.change(STATUS_CHANGED)), 'version')

    def test_no_entry_for_the_test(self):
        self.record({})
        self.assert_kept(self.selection(self.change(STATUS_CHANGED)), 'no-entry')

    def test_an_entry_without_loads(self):
        for loads in ([], None):
            with self.subTest(loads=loads):
                self.setUp()
                entry = self.entry()
                if loads is None:
                    del entry['loads']
                else:
                    entry['loads'] = loads
                self.record({CLI_USER: entry})
                self.assert_kept(self.selection(self.change(STATUS_CHANGED)), 'empty-entry')

    def test_the_test_file_differs_from_the_recorded_one(self):
        self.record()
        self.repo.write({'tests/test_skillsync_cli_user.py': 'from skillsync_workflow import cli\nZ = 1\n'})   # before the base
        self.assert_kept(self.selection(self.change(STATUS_CHANGED)), 'test-changed')

    def test_a_helper_differs_from_the_recorded_one(self):
        helpers = ('tests/helper_a.py', 'tests/helper_b.py')
        files = {'tests/helper_a.py': 'import helper_b\n', 'tests/helper_b.py': 'from skillsync_workflow import cli\n',
                 'tests/test_skillsync_cli_user.py': 'import helper_a\n'}
        cases = {'direct': ('tests/helper_a.py', 'import helper_b\nZ = 1\n', helpers),
                 'transitive': ('tests/helper_b.py', 'from skillsync_workflow import cli\nZ = 1\n', helpers),
                 'reached but never recorded': (None, None, helpers[:1])}
        for name, (path, text, recorded) in cases.items():
            with self.subTest(name):
                self.setUp()
                self.repo.write(files)
                self.record({CLI_USER: self.entry(helpers=recorded)})
                if path:
                    self.repo.write({path: text})   # before the base
                self.assert_kept(self.selection(self.change(STATUS_CHANGED)), 'helper-changed')

    def test_a_map_changed_in_the_range(self):
        for how in ('modified', 'added'):
            with self.subTest(how=how):
                self.setUp()
                if how == 'modified':
                    self.record()
                    new = self.map_text(recordedAt='2026-12-06')
                else:
                    new = self.map_text()
                base = self.change(dict(STATUS_CHANGED, **{MAP_PATH: new}))
                self.assert_kept(self.selection(base), 'map-changed')

    def test_a_map_deleted_in_the_range(self):
        self.record()
        base = self.change(STATUS_CHANGED, delete=(MAP_PATH,))
        self.assert_kept(self.selection(base), ('no-map', 'map-changed'))

    def test_a_changed_script_reached_by_the_test(self):
        self.repo.write({'scripts/tool.py': 'X = 1\n', 'tests/test_skillsync_cli_user.py': 'import scripts.tool\nfrom skillsync_workflow import cli\n'})
        self.record()
        base = self.change(dict(STATUS_CHANGED, **{'scripts/tool.py': 'X = 2\n'}))
        self.assert_kept(self.selection(base), 'outside-product')

    def test_a_helper_changed_in_the_range(self):
        # with the recorded hash of the old content both codes are true; with the hash of the new content only the range tells
        for hash_of, why in (('old', ('outside-product', 'helper-changed')), ('new', 'outside-product')):
            with self.subTest(hash_of=hash_of):
                self.setUp()
                self.repo.write({'tests/helper_a.py': 'from skillsync_workflow import cli\nZ = 2\n', 'tests/test_skillsync_cli_user.py': 'import helper_a\n'})
                new = self.entry(helpers=('tests/helper_a.py',))
                self.repo.write({'tests/helper_a.py': 'from skillsync_workflow import cli\nZ = 1\n'})
                self.record({CLI_USER: new if hash_of == 'new' else self.entry(helpers=('tests/helper_a.py',))})
                base = self.change({'tests/helper_a.py': 'from skillsync_workflow import cli\nZ = 2\n'})
                self.assert_kept(self.selection(base), why)

    def test_another_test_module_imported_by_the_test_and_changed(self):
        self.repo.write({'tests/test_skillsync_shared.py': 'Z = 1\n',
                         'tests/test_skillsync_cli_user.py': 'import test_skillsync_shared\nfrom skillsync_workflow import cli\n'})
        self.record()
        base = self.change(dict(STATUS_CHANGED, **{'tests/test_skillsync_shared.py': 'Z = 2\n'}))
        self.assert_kept(self.selection(base), 'outside-product')

    def test_an_import_of_a_deleted_module(self):
        self.record()
        base = self.change(delete=('skillsync_workflow/status.py',))
        result = self.selection(base)
        self.assertTrue(any('imports deleted' in reason for reason in modules(result).get(CLI_USER, [])), result)
        # `status` is not in the loads, so only the deleted import keeps the test
        self.assert_kept(result, 'deleted-import')

    def test_a_change_of_the_package_init_beyond_the_version(self):
        for source in ('__version__ = "1.0.0"\nVALUE = 2\n', '__version__ = "1.0.1"\nVALUE = 2\n'):
            with self.subTest(source=source):
                self.setUp()
                self.record({CLI_USER: self.entry(loads=[CLI])})   # the package is not in the loads: the rule alone keeps the test
                base = self.change(dict(STATUS_CHANGED, **{'skillsync_workflow/__init__.py': source}))
                self.assert_kept(self.selection(base), 'init-changed')


class NarrowingLeavesOtherRules(NarrowingCase):
    def mixed_range(self):
        imports = 'from skillsync_workflow import cli\n'
        tests = {'test_skillsync_path_too': imports + "P = 'skillsync_workflow/status.py'\n",
                 'test_skillsync_literal_too': imports + "M = 'Missing installed skill'\n",
                 'test_skillsync_fixture_too': imports + "F = 'answer.json'\n",
                 'test_skillsync_expected_too': imports + "E = 'expected'\n",
                 'test_skillsync_changed_too': imports + 'Z = 2\n',
                 'test_skillsync_version_too': imports + 'from skillsync_workflow import __version__\n',
                 'test_skillsync_repo_hygiene': imports,
                 'test_skillsync_layers_equivalence': imports,
                 'test_skillsync_unrelated': 'Z = 1\n'}
        self.repo.write({f'tests/{name}.py': text for name, text in tests.items()})
        self.repo.write({'skillsync_workflow/status.py': STATUS_SOURCE + "MESSAGE = 'Missing installed skill'\n", 'tests/fixtures/x/answer.json': '{}\n'})
        # every test has a valid entry that loads no changed module, so only the other rules protect it
        self.record({f'tests.{name}': self.entry(f'tests.{name}') for name in [*tests, 'test_skillsync_cli_user']})
        self.repo.write({'tests/test_skillsync_changed_too.py': imports + 'Z = 1\n'})
        return self.change({'tests/test_skillsync_changed_too.py': tests['test_skillsync_changed_too'],
                            'skillsync_workflow/status.py': STATUS_SOURCE + "MESSAGE = 'Missing installed skill: run link'\n",
                            'skillsync_workflow/common.py': 'X = 2\n',
                            'skillsync_workflow/__init__.py': '__version__ = "1.0.1"\n',
                            'tests/fixtures/x/answer.json': '{"a": 1}\n'})

    def test_only_modules_whose_one_rule_is_import_can_leave_the_set(self):
        base = self.mixed_range()
        full = modules(self.selection(base, '--no-map'))
        result = self.selection(base)
        narrow = modules(result)
        import_only = {name for name, reasons in full.items() if all(reason.startswith('import:') for reason in reasons)}
        self.assertEqual(import_only, {CLI_USER}, full)   # the scenario: every other module has one more rule
        for name, rule in (('path_too', 'path'), ('literal_too', 'literal'), ('fixture_too', 'fixture'), ('expected_too', 'expected'), ('changed_too', 'changed'),
                           ('version_too', 'version'), ('repo_hygiene', 'guard'), ('layers_equivalence', 'artefact')):
            found = full['tests.test_skillsync_' + name]
            self.assertTrue(any(reason.startswith(rule + ':') for reason in found), (name, found))
            if rule != 'changed':   # a changed test file never gets the `import` reason
                self.assertTrue(any(reason.startswith('import:') for reason in found), (name, found))
        self.assertEqual(set(full) - set(narrow), {CLI_USER})
        self.assertEqual(narrow, {name: reasons for name, reasons in full.items() if name != CLI_USER})   # a subset, with the same reasons
        self.assertEqual(result.get('narrowed'), [{'module': CLI_USER, 'dropped': True, 'why': 'not-loaded'}])

    def test_no_map_flag_gives_the_selection_without_a_map(self):
        self.record()
        base = self.change(STATUS_CHANGED)
        result = self.selection(base, '--no-map')
        self.assertEqual(list(modules(result)), [CLI_USER])
        self.assertFalse(any(item['dropped'] for item in result.get('narrowed', [])), result)
        self.assert_dropped(self.selection(base))

    def test_the_names_and_text_outputs_follow_the_narrowing(self):
        self.record()
        base = self.change(STATUS_CHANGED)
        command = [sys.executable, str(SCRIPT), '--repo', str(self.repo.dir), '--base', base, '--head', 'HEAD']
        for extra in (['--names'], []):
            with self.subTest(extra=extra):
                without = subprocess.run(command + extra + ['--no-map'], capture_output=True, text=True)
                self.assertEqual(without.returncode, 0, without.stderr)
                self.assertIn(CLI_USER, without.stdout)
                done = subprocess.run(command + extra, capture_output=True, text=True)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertNotIn(CLI_USER, [line.strip() for line in done.stdout.splitlines()])

    def test_narrowed_is_empty_when_no_module_depends_on_the_import_rule_alone(self):
        self.record()
        result = self.selection(self.change({'docs/x.md': 'x\n'}))
        self.assertEqual(result.get('narrowed'), [])


class NarrowingKeepsWhatTheLoadsCannotShow(NarrowingCase):
    def setup_test(self, source, helpers=(), files=None):
        self.repo.write(dict(files or {}, **{'tests/test_skillsync_cli_user.py': 'from skillsync_workflow import cli\n' + source}))
        self.record({CLI_USER: self.entry(helpers=helpers)})

    def test_a_test_that_reads_the_sources_is_kept(self):
        sources = {'glob': "P = ROOT / 'skillsync_workflow'\nF = P.rglob('*.py')\n",
                   'pattern': "F = ROOT.glob('skillsync_workflow/*.py')\n",
                   'parse': "import ast\nT = ast.parse((ROOT / 'x/skillsync_workflow/' ).read_text())\n",
                   'package file': "import skillsync_workflow\nimport os\nF = os.listdir(os.path.dirname(skillsync_workflow.__file__))\n"}
        for name, source in sources.items():
            with self.subTest(name):
                self.setUp()
                self.setup_test(source)
                self.assert_kept_by_sources(self.selection(self.change(STATUS_CHANGED)))

    def test_a_helper_that_reads_the_sources_keeps_the_test(self):
        self.setup_test('import grep\n', ('tests/grep.py',), {'tests/grep.py': "def scan(root):\n    return (root / 'skillsync_workflow').glob('*.py')\n"})
        self.assert_kept_by_sources(self.selection(self.change(STATUS_CHANGED)))

    def test_naming_the_package_or_listing_files_alone_does_not_keep(self):
        for source in ("N = 'skillsync_workflow'\n", "F = ROOT.glob('*.md')\n", "N = 'skillsync_workflow/other.py'\nF = ROOT.glob('*.md')\n"):
            with self.subTest(source):
                self.setUp()
                self.setup_test(source)
                self.assert_dropped(self.selection(self.change(STATUS_CHANGED)))

    def test_a_new_written_loader_call_widens_the_entry(self):
        calls = {'lazy package': "X = lazy_module(f'{__package__}.other')\n",
                 'lazy absolute': "X = lazy_module('skillsync_workflow.other')\n",
                 'importlib absolute': "import importlib\nX = importlib.import_module('skillsync_workflow.other')\n",
                 'name f-string': "from importlib import import_module\ndef late():\n    return import_module(f'{__name__}.x') or import_module(__package__ + '.other')\n",
                 'bare alias': "from importlib import import_module as load\ndef late():\n    return load('.other', __package__)\n"}
        for name, source in calls.items():
            with self.subTest(name):
                self.setUp()
                self.record()
                self.repo.write({'skillsync_workflow/cli.py': CLI_SOURCE + source})
                self.assert_kept(self.selection(self.change({'skillsync_workflow/other.py': 'X = 2\n', **STATUS_CHANGED})), 'loads-changed')

    def test_the_edges_cover_every_edge_of_the_import_graph_of_the_product(self):
        import import_graph
        modules_here = merge_modules.internal_modules(ROOT)
        edges = merge_modules.product_edges(ROOT, merge_modules.parse_imports(ROOT, modules_here)[0], modules_here)
        missing = [(source, target) for source, target in import_graph.build_graph(ROOT)['edges'] if target not in edges.get(source, ())]
        self.assertEqual(missing, [])

    def test_the_known_scanners_of_the_product_sources_are_recognised(self):
        # `reads-sources` depends on the shape of the test code (the package path and a reader in one file, or in an own helper): moving
        # either away would switch the protection off without a word, so the scanners that must never be narrowed are listed here
        modules_here = merge_modules.internal_modules(ROOT)
        imports = merge_modules.parse_imports(ROOT, modules_here)[0]
        for name in ('isabs', 'selfcmd', 'layers_consumers', 'kernel_compat', 'dashboard_tests'):
            with self.subTest(name):
                files = merge_modules.own_files('tests.test_skillsync_' + name, imports, modules_here)
                texts = [descend(ROOT, path).read_text(encoding='utf-8-sig') for path in files]
                self.assertTrue(any(merge_modules.reads_sources(ast.parse(text), text) for text in texts), files)

    def test_a_loader_call_does_not_start_the_import_rule(self):
        self.repo.write({'skillsync_workflow/cli.py': CLI_SOURCE + "X = lazy_module('skillsync_workflow.other')\n"})
        result = self.selection(self.change({'skillsync_workflow/other.py': 'X = 2\n'}), '--no-map')
        self.assertNotIn(CLI_USER, modules(result))

    def test_a_script_imported_by_a_bare_name(self):
        self.setup_test('import tool\n', files={'scripts/tool.py': 'X = 1\n'})
        self.assert_kept(self.selection(self.change(dict(STATUS_CHANGED, **{'scripts/tool.py': 'X = 2\n'}))), 'outside-product')

    def test_a_test_selected_only_for_a_script_is_kept(self):
        """The map records no script: a change of a script alone, imported by a bare name directly or through another script, drops nothing."""
        for name, extra, source in (('direct', {}, 'import tool\n'), ('through a script', {'scripts/outer.py': 'import tool\n'}, 'import outer\n')):
            with self.subTest(name):
                self.setUp()
                self.setup_test(source, files=dict(extra, **{'scripts/tool.py': 'X = 1\n'}))
                self.assert_kept(self.selection(self.change({'scripts/tool.py': 'X = 2\n'})), 'outside-product')

    def test_a_dotted_bare_name_under_scripts_keeps_the_test(self):
        """`import pkg.tool` of a package under `scripts/` starts no `import` edge, but the narrowing still counts it as reached."""
        self.setup_test('import pkg.tool\n', files={'scripts/pkg/tool.py': 'X = 1\n'})
        self.assert_kept(self.selection(self.change(dict(STATUS_CHANGED, **{'scripts/pkg/tool.py': 'X = 2\n'}))), 'outside-product')

    def test_a_script_that_leads_to_a_changed_module(self):
        for source in ('from skillsync_workflow import status\n', "X = lazy_module('skillsync_workflow.status')\n"):
            with self.subTest(source):
                self.setUp()
                self.setup_test('import tool\n', files={'scripts/tool.py': source})
                self.assert_kept(self.selection(self.change(STATUS_CHANGED)), 'outside-product')

    def test_a_changed_file_named_by_a_string(self):
        for changed in ('scripts/tool.py', 'tests/fixtures/x/stub.py'):
            for where in ('test', 'helper'):
                with self.subTest(changed=changed, where=where):
                    self.setUp()
                    line = f"RUN = 'run {Path(changed).name}'\n"
                    if where == 'test':
                        self.setup_test(line, files={changed: 'X = 1\n'})
                    else:
                        self.setup_test('import named\n', ('tests/named.py',), {changed: 'X = 1\n', 'tests/named.py': line})
                    self.assert_kept(self.selection(self.change(dict(STATUS_CHANGED, **{changed: 'X = 2\n'}))), 'outside-product')

    def test_a_changed_module_unknown_to_the_map_stops_the_narrowing(self):
        self.repo.write({'skillsync_workflow/moved.py': 'X = 1\n'})
        self.record()
        self.assert_kept(self.selection(self.change(dict(STATUS_CHANGED, **{'skillsync_workflow/moved.py': 'X = 2\n'}))), 'loads-changed')

    def test_a_module_on_the_way_that_does_not_parse(self):
        for name in ('skillsync_workflow/broken.py', 'tests/broken.py'):
            with self.subTest(name):
                self.setUp()
                helper = name.startswith('tests/')
                self.repo.write({name: 'def (\n'})
                if helper:
                    self.setup_test('import broken\n', (name,))
                else:
                    self.record({CLI_USER: self.entry(loads=LOADS + [PKG + '.broken'])}, dict(EDGES, **{PKG + '.broken': []}))
                self.assert_kept(self.selection(self.change(STATUS_CHANGED)), 'loads-changed')


# The same map widens the selection (the `loads` rule): a test that runs the product through a subprocess names and imports nothing.

SUB = 'tests.test_skillsync_sub'
SUB_FILE = 'tests/test_skillsync_sub.py'
SUB_SOURCE = "import subprocess\n\nRUN = ['tool', 'go']\n"
TESTING = PKG + '.testing'


class WideningCase(NarrowingCase):
    def setUp(self):
        super().setUp()
        self.repo.write({SUB_FILE: SUB_SOURCE})

    def record_sub(self, loads, **top):
        self.record({CLI_USER: self.entry(), SUB: self.entry(SUB, loads)}, **top)

    def direct(self, base, **options):
        return merge_modules.select(self.repo.dir, base, 'HEAD', **options)

    def assert_widened(self, result, *loaded, test=SUB):
        self.assertEqual(modules(result).get(test), [f"loads: {MAP_PATH} records {', '.join(loaded)}"], result)
        self.assertEqual(result.get('widening'), 'applied')

    def assert_not_selected(self, result, test=SUB):
        self.assertNotIn(test, modules(result))


class WideningByLoads(WideningCase):
    def test_a_test_whose_entry_holds_a_changed_module_is_selected(self):
        other = 'tests.test_skillsync_other_sub'
        self.repo.write({'tests/test_skillsync_other_sub.py': SUB_SOURCE})
        self.record({CLI_USER: self.entry(), SUB: self.entry(SUB, [PKG, STATUS]), other: self.entry(other, [PKG, COMMON])})
        result = self.selection(self.change(STATUS_CHANGED))
        self.assert_widened(result, STATUS)
        self.assert_not_selected(result, other)
        self.assert_dropped(result)

    def test_every_changed_module_of_the_entry_is_in_the_one_reason(self):
        self.record_sub([PKG, STATUS, COMMON])
        base = self.change(dict(STATUS_CHANGED, **{'skillsync_workflow/common.py': 'X = 2\n'}))
        self.assert_widened(self.selection(base), COMMON, STATUS)

    def test_a_deleted_module_of_the_entry_selects_the_test(self):
        self.repo.write({'skillsync_workflow/gone.py': 'X = 1\n'})
        self.record_sub([PKG, PKG + '.gone'])
        self.assert_widened(self.selection(self.change(delete=('skillsync_workflow/gone.py',))), PKG + '.gone')

    def test_a_parent_of_a_loaded_module_counts(self):
        self.repo.write({'skillsync_workflow/sub/__init__.py': '', 'skillsync_workflow/sub/leaf.py': 'X = 1\n'})
        self.record_sub([PKG + '.sub.leaf'])
        self.assert_widened(self.selection(self.change({'skillsync_workflow/sub/__init__.py': 'X = 2\n'})), PKG + '.sub')

    def test_a_module_selected_by_another_rule_gets_no_new_reason(self):
        self.repo.write({SUB_FILE: SUB_SOURCE + "P = 'skillsync_workflow/status.py'\n"})
        self.record_sub([PKG, STATUS])
        base = self.change(STATUS_CHANGED)
        found = modules(self.selection(base))[SUB]
        self.assertEqual(found, ['path: names skillsync_workflow/status.py'])
        self.assertEqual(self.direct(base)['widening'], 'applied')

    def test_a_version_bump_adds_nothing_and_any_other_change_of_the_package_init_does(self):
        init = 'skillsync_workflow/__init__.py'
        self.record_sub([PKG])
        self.assert_not_selected(self.selection(self.change({init: '__version__ = "1.0.1"\n'})))
        self.setUp()
        self.record_sub([PKG])
        self.assert_widened(self.selection(self.change({init: '__version__ = "1.0.1"\nVALUE = 2\n'})), PKG)


class WideningWithTheMapAsItIs(WideningCase):
    def test_every_system_is_widened(self):
        other = next(name for name in merge_modules.SYSTEMS if name != merge_modules.system_name())
        self.record_sub([PKG, STATUS], systems=[other])
        base = self.change(STATUS_CHANGED)
        for extra in ((), ('--system', merge_modules.system_name()), ('--system', other)):
            with self.subTest(extra=extra):
                self.assert_widened(self.selection(base, *extra), STATUS)

    def test_a_map_changed_in_the_range_still_widens(self):
        new = self.map_text({SUB: self.entry(SUB, [PKG, STATUS])})
        base = self.change(dict(STATUS_CHANGED, **{MAP_PATH: new}))
        self.assert_widened(self.selection(base), STATUS)

    def test_an_entry_of_a_test_changed_since_the_recording_still_widens(self):
        self.record_sub([PKG, STATUS])
        self.repo.write({SUB_FILE: SUB_SOURCE + 'Z = 1\n'})   # before the base
        self.assert_widened(self.selection(self.change(STATUS_CHANGED)), STATUS)

    def test_without_a_usable_map_nothing_is_added_and_the_output_says_why(self):
        cases = {'no-map': None, 'unreadable-map': '{"version": 1, ', 'version': 2}
        for why, content in cases.items():
            with self.subTest(why):
                self.setUp()
                if why == 'unreadable-map':
                    self.repo.write({MAP_PATH: content})
                elif why == 'version':
                    self.record_sub([PKG, STATUS], version=content)
                result = self.selection(self.change(STATUS_CHANGED))
                self.assert_not_selected(result)
                self.assertEqual(result.get('widening'), why)

    def test_a_deleted_test_of_the_map_is_not_selected(self):
        self.record_sub([PKG, STATUS])
        result = self.selection(self.change(STATUS_CHANGED, delete=(SUB_FILE,)))
        self.assert_not_selected(result)
        self.assertEqual(result.get('widening'), 'applied')

    def test_a_broken_entry_does_not_stop_the_script_and_its_valid_items_still_select(self):
        for entry in (None, 'text', 7, [STATUS], {}, {'loads': None}, {'loads': STATUS}, {'loads': {STATUS: 1}}):
            with self.subTest(entry=entry):
                self.setUp()
                self.record({SUB: entry})
                result = self.selection(self.change(STATUS_CHANGED))
                self.assert_not_selected(result)
                self.assertEqual(result.get('widening'), 'applied')
        self.setUp()
        self.record_sub([None, 3, [PKG], {}, '', STATUS])
        self.assert_widened(self.selection(self.change(STATUS_CHANGED)), STATUS)


class WideningOnlyAdds(WideningCase):
    def test_the_selection_is_a_superset_and_the_narrowed_list_is_the_same(self):
        self.record_sub([PKG, STATUS])
        base = self.change(STATUS_CHANGED)
        before, after = self.direct(base, widen=False), self.direct(base)
        self.assertEqual({name: reasons for name, reasons in modules(after).items() if name in modules(before)}, modules(before))
        self.assertEqual(set(modules(after)) - set(modules(before)), {SUB})
        self.assertEqual(after['narrowed'], before['narrowed'])
        self.assert_dropped(after)

    def test_a_dropped_module_is_not_brought_back_by_a_translated_name(self):
        # a map that knows the new name too: the narrowing drops the test, so the old name in its entry must not select it again
        self.repo.write({'skillsync_workflow/testing/__init__.py': '', 'skillsync_workflow/testing/test_run.py': 'X = 1\n',
                         'tests/test_skillsync_cli_user.py': 'from skillsync_workflow.testing import test_run\n'})
        run = TESTING + '.test_run'
        self.record({CLI_USER: self.entry(loads=[PKG, PKG + '.test_run'])}, dict(EDGES, **{TESTING: [], run: []}))
        base = self.change({'skillsync_workflow/testing/test_run.py': 'X = 2\n'})
        result = self.selection(base)
        self.assert_dropped(result)
        self.assertEqual(result.get('widening'), 'applied')

    def test_no_map_flag_and_the_two_parameters_of_select(self):
        self.record_sub([PKG, STATUS])
        base = self.change(STATUS_CHANGED)
        flag = self.selection(base, '--no-map')
        self.assertEqual(flag.get('widening'), 'off')
        self.assert_not_selected(flag)
        self.assertEqual(flag['modules'], self.direct(base, use_map=False, widen=False)['modules'])
        unnarrowed = self.direct(base, use_map=False)
        self.assertEqual(unnarrowed['widening'], 'applied')
        self.assertEqual(set(modules(unnarrowed)), {CLI_USER, SUB})
        for use_map in (True, False):
            with self.subTest(use_map=use_map):
                unwidened = self.direct(base, use_map=use_map, widen=False)
                self.assertEqual(unwidened['widening'], 'off')
                self.assert_not_selected(unwidened)


class WideningOldNames(WideningCase):
    """A map recorded before the modules moved to `testing/` names them without that package."""

    FILES = {'skillsync_workflow/testing/__init__.py': 'X = 1\n',
             'skillsync_workflow/testing/test_run.py': 'X = 1\n',
             'skillsync_workflow/testing/test_gate.py': 'X = 1\n',
             'skillsync_workflow/testing/test_events.py': 'X = 1\n',
             'skillsync_workflow/testing/test_reports.py': 'X = 1\n',
             'skillsync_workflow/testing/test_adapters/__init__.py': 'X = 1\n',
             'skillsync_workflow/testing/test_adapters/tap.py': 'X = 1\n'}

    def widened_by(self, recorded, files=None, delete=(), present=None):
        self.setUp()
        self.repo.write(self.FILES if present is None else present)
        self.record_sub([PKG, recorded])
        return self.selection(self.change(files, delete))

    def test_the_old_name_of_a_changed_module_selects(self):
        for leaf in ('test_run', 'test_gate', 'test_events', 'test_reports', 'test_adapters.tap', 'test_adapters'):
            with self.subTest(leaf):
                file = 'skillsync_workflow/testing/' + leaf.replace('.', '/') + ('/__init__.py' if leaf == 'test_adapters' else '.py')
                self.assert_widened(self.widened_by(PKG + '.' + leaf, {file: 'X = 2\n'}), TESTING + '.' + leaf)

    def test_a_change_of_the_init_of_testing_selects_by_the_parents_of_the_translated_name(self):
        result = self.widened_by(PKG + '.test_gate', {'skillsync_workflow/testing/__init__.py': 'X = 2\n'})
        self.assert_widened(result, TESTING)

    def test_a_module_deleted_under_the_old_name_selects(self):
        old = 'skillsync_workflow/test_run.py'
        self.assert_widened(self.widened_by(PKG + '.test_run', delete=(old,), present={old: 'X = 1\n'}), PKG + '.test_run')

    def test_the_old_name_of_a_changed_guard_selects(self):
        for leaf in ('attribution', 'leakguard', 'winacl'):
            with self.subTest(leaf):
                file = f'skillsync_workflow/security/{leaf}.py'
                result = self.widened_by(f'{PKG}.{leaf}', {file: 'X = 2\n'}, present={file: 'X = 1\n'})
                self.assert_widened(result, f'{PKG}.security.{leaf}')

    def test_the_old_name_of_a_changed_module_of_the_cockpit_selects(self):
        """2.11.0: `dashboard_http` is `dashboard.http`, `identity` is `dashboard.identity`; the new name drops the prefix."""
        for old, new in (('dashboard_http', 'http'), ('dashboard_ports', 'ports'), ('identity', 'identity'), ('servers', 'servers')):
            with self.subTest(old):
                file = f'skillsync_workflow/dashboard/{new}.py'
                present = {'skillsync_workflow/dashboard/__init__.py': '', file: 'X = 1\n'}
                result = self.widened_by(f'{PKG}.{old}', {file: 'X = 2\n'}, present=present)
                self.assert_widened(result, f'{PKG}.dashboard.{new}')

    def test_the_former_module_dashboard_counts_as_its_core(self):
        """A map recorded before 2.11.0 names the module `dashboard`, whose code is `dashboard.core` now (`BECAME_PACKAGE`)."""
        file = 'skillsync_workflow/dashboard/core.py'
        present = {'skillsync_workflow/dashboard/__init__.py': '', file: 'X = 1\n'}
        self.assert_widened(self.widened_by(f'{PKG}.dashboard', {file: 'X = 2\n'}, present=present), f'{PKG}.dashboard.core')
        self.assertEqual(merge_modules.moved_names(f'{PKG}.dashboard'), [f'{PKG}.dashboard', f'{PKG}.dashboard.core'])
        for name in (f'{PKG}.dashboard.http', f'{PKG}.dashboard_history', f'{PKG}.dashboard_http.x'):
            with self.subTest(name):
                self.assertEqual(merge_modules.moved_names(name), [name])

    def test_a_name_below_a_guard_is_not_translated(self):
        self.assertEqual(merge_modules.moved_names(f'{PKG}.leakguard.x'), [f'{PKG}.leakguard.x'])
        self.assertEqual(merge_modules.moved_names(f'{PKG}.security.leakguard'), [f'{PKG}.security.leakguard'])

    def test_a_name_that_never_moved_is_not_translated(self):
        for leaf in ('status', 'test_runner', 'test_run_x'):
            with self.subTest(leaf):
                file = f'skillsync_workflow/testing/{leaf}.py'
                self.assert_not_selected(self.widened_by(f'{PKG}.{leaf}', {file: 'X = 2\n'}, present={file: 'X = 1\n'}))

    def test_the_table_of_the_script_equals_the_one_of_the_package(self):
        sys.path.insert(0, str(ROOT))
        self.addCleanup(sys.path.remove, str(ROOT))
        import skillsync_workflow
        self.assertEqual(merge_modules.MOVED_TO, skillsync_workflow._MOVED_TO)
        self.assertEqual(merge_modules.MOVED_PACKAGES, skillsync_workflow._MOVED_PACKAGES)


DATA_REPO = {
    'skillsync_workflow/__init__.py': '',
    'skillsync_workflow/reader.py': "TABLE = 'table.json'\n",
    'skillsync_workflow/user.py': 'from . import reader\n',
    'skillsync_workflow/sub/__init__.py': '',
    'skillsync_workflow/sub/deep.py': "WORDS = 'data/deep.txt'\n",
    'skillsync_workflow/texts.py': "FOLDER = 'words'\n",
    'skillsync_workflow/form.py': "def name(lang):\n    return f'form.{lang}.md'\n",
    'skillsync_workflow/data/table.json': '{"a": "b"}\n',
    'skillsync_workflow/data/deep.txt': 'x\n',
    'skillsync_workflow/data/words/pl.json': '{"a": "b"}\n',
    'skillsync_workflow/data/form.pl.md': 'x\n',
    'tests/__init__.py': '',
    'tests/help_data.py': 'from skillsync_workflow import reader\n',
    'tests/test_skillsync_direct.py': 'from skillsync_workflow import reader\n',
    'tests/test_skillsync_helper.py': 'import help_data\n',
    'tests/test_skillsync_indirect.py': 'from skillsync_workflow import user\n',
    'tests/test_skillsync_deep.py': 'from skillsync_workflow.sub import deep\n',
    'tests/test_skillsync_words.py': 'from skillsync_workflow import texts\n',
    'tests/test_skillsync_form.py': 'from skillsync_workflow import form\n',
    'tests/test_skillsync_naming.py': "NAME = 'data/table.json'\n",
    'tests/test_skillsync_lookalike.py': "NAME = 'notable.json'\n",
}


class DataFiles(unittest.TestCase):
    """A file of the package that is not Python: the tests that import a module reading it, directly, and the tests that name it."""

    def selected(self, change=None, delete=()):
        repo = Repo(self)
        repo.write(DATA_REPO)
        base = repo.commit('base')
        for name in delete:
            descend(repo.dir, name).unlink()
        repo.write(change or {})
        repo.commit('change')
        code, result, err = repo.select(base)
        self.assertEqual(code, 0, err)
        return {name.removeprefix('tests.test_skillsync_'): reasons for name, reasons in modules(result).items()
                if any(reason.startswith('data:') for reason in reasons)}

    def test_each_way_of_naming_a_data_file_finds_its_reader(self):
        for name, file, expected in (('file name', 'data/table.json', {'direct', 'helper', 'naming'}),
                                     ('path in a subpackage', 'data/deep.txt', {'deep'}),
                                     ('data folder', 'data/words/pl.json', {'words'}),
                                     ('f-string', 'data/form.pl.md', {'form'})):
            with self.subTest(name):
                self.assertEqual(set(self.selected({'skillsync_workflow/' + file: 'changed\n'})), expected)

    def test_a_deleted_data_file_selects_the_same_tests(self):
        self.assertEqual(set(self.selected(delete=('skillsync_workflow/data/table.json',))), {'direct', 'helper', 'naming'})

    def test_an_added_data_file_selects_by_its_folder(self):
        self.assertEqual(set(self.selected({'skillsync_workflow/data/words/en.json': '{}\n'})), {'words'})

    def test_a_new_text_of_a_data_file_quoted_by_a_test_is_found_by_literal(self):
        repo = Repo(self)
        repo.write(dict(DATA_REPO, **{'tests/test_skillsync_quote.py': "TEXT = 'Run the link again'\n"}))
        base = repo.commit('base')
        repo.write({'skillsync_workflow/data/words/pl.json': '{"a": "Run the link again"}\n'})
        repo.commit('change')
        code, result, err = repo.select(base)
        self.assertEqual(code, 0, err)
        self.assertEqual(modules(result).get('tests.test_skillsync_quote'), ['literal: "Run the link again"'])

    def test_a_change_of_python_and_markdown_only_selects_the_same_as_without_the_new_rules(self):
        repo = Repo(self)
        repo.write(dict(DATA_REPO, **{'README.md': 'x\n', 'scripts/tool.py': 'X = 1\n',
                                      'tests/test_skillsync_names.py': "P = ('README.md', 'skillsync_workflow/reader.py', 'scripts/tool.py')\n"}))
        base = repo.commit('base')
        repo.write({'skillsync_workflow/reader.py': "TABLE = 'table.json'  # same\n", 'README.md': 'y\n', 'scripts/tool.py': 'X = 2\n'})
        repo.commit('change')
        now = merge_modules.select(repo.dir, base, 'HEAD')
        with mock.patch.object(merge_modules, 'is_data', return_value=False), mock.patch.object(merge_modules, 'is_other_file', return_value=False):
            before = merge_modules.select(repo.dir, base, 'HEAD')
        self.assertIn('tests.test_skillsync_names', modules(now))
        self.assertEqual(now, before)


_TREES, _IMPORTS, _STRINGS = {}, {}, {}


def real_selection(files):
    """`select` on the real tree with the list of changes replaced in memory. The trees, their imports and their strings are read once
    per test run: reading the checkout is most of the time of a selection."""
    parse, imports_of, string_constants = merge_modules.parse_tree, merge_modules.imports_of, merge_modules.string_constants

    def strings(tree):   # the trees stay in `_TREES`, so their ids stay theirs
        if id(tree) not in _STRINGS:
            _STRINGS[id(tree)] = string_constants(tree)
        return _STRINGS[id(tree)]

    def parsed(repo, path):
        key = (str(repo), path)
        if key not in _TREES:
            _TREES[key] = parse(repo, path)
        return _TREES[key]

    def imported(tree, own, modules, is_package=False):
        if own not in _IMPORTS:
            _IMPORTS[own] = imports_of(tree, own, modules, is_package)
        return _IMPORTS[own]

    with mock.patch.object(merge_modules, 'changed_files', return_value={file: 'M' for file in files}), \
            mock.patch.object(merge_modules, 'diff_literals', return_value=set()), \
            mock.patch.object(merge_modules, 'parse_tree', parsed), mock.patch.object(merge_modules, 'imports_of', imported), \
            mock.patch.object(merge_modules, 'string_constants', strings):
        return modules(merge_modules.select(ROOT, 'base', 'head'))


class DataFilesOfTheCheckout(unittest.TestCase):
    """The real tree, the list of changes replaced in memory."""

    CATALOG_TESTS = ('i18n', 'proto_i18n', 'dashboard_i18n')

    def selected(self, *files):
        return {name.removeprefix('tests.test_skillsync_'): reasons for name, reasons in real_selection(files).items()}

    def assert_data(self, found, names):
        for name in names:
            self.assertTrue(any(reason.startswith('data:') for reason in found.get(name, [])), (name, found.get(name)))

    def test_a_catalog_of_one_language_selects_the_catalog_tests(self):
        for file in ('pl.proto.json', 'en.proto.json', 'en.json'):
            with self.subTest(file):
                self.assert_data(self.selected('skillsync_workflow/data/i18n/' + file), self.CATALOG_TESTS)

    def test_the_catalog_of_the_dashboard_selects_its_tests(self):
        self.assert_data(self.selected('skillsync_workflow/data/i18n/pl.json'), ('i18n', 'dashboard_i18n', 'dashboard_renderer_i18n'))

    def test_every_data_file_of_the_package_has_a_reader_and_a_test(self):
        """A new data file that no module of the product names turns this red: the `data` rule could not find its tests."""
        files = subprocess.run(['git', '-C', str(ROOT), 'ls-files', '-z', '--', 'skillsync_workflow'], capture_output=True, text=True,
                               encoding='utf-8', check=True).stdout.split('\0')
        data = [file for file in files if file and not file.endswith('.py')]
        self.assertTrue(data)
        known = merge_modules.internal_modules(ROOT)
        parsed = {name: merge_modules.parse_tree(ROOT, path) for name, path in known.items()}
        guards = {name.removeprefix('test_skillsync_') for name in merge_modules.GUARDS}
        for file in data:
            with self.subTest(file):
                self.assertTrue(merge_modules.data_readers(file, known, parsed))
        found = self.selected(*data)
        for file in data:
            with self.subTest(file):
                named = {name for name, reasons in found.items()
                         if any(reason == f'data: names {file}' or reason.startswith(f'data: {file} is read by ') for reason in reasons)}
                self.assertTrue(named - guards)


OTHER_REPO = {
    'library/skills/board/assets/index.html': 'x\n',
    'library/skills/other/assets/index.html': 'x\n',
    'library/skills/board/assets/board-render.js': 'x\n',
    'library/hooks/guard-x.py': 'X = 1\n',
    'library/workflow/rules.yaml': 'a: 1\n',
    'install.sh': 'x\n',
    'tool': 'x\n',
    '.gitignore': 'x\n',
    'docs/table.json': '{}\n',
    'README.md': 'x\n',
    'tests/__init__.py': '',
    'tests/assets.py': "HOOK = 'guard-x.py'\n",
    'tests/test_skillsync_full.py': "P = 'library/workflow/rules.yaml'\n",
    'tests/test_skillsync_unique.py': "P = 'board-render.js'\n",
    'tests/test_skillsync_helper.py': 'import assets\n',
    'tests/test_skillsync_parts.py': "P = ('library', 'skills', 'board', 'assets', 'index.html')\n",
    'tests/test_skillsync_tail.py': "P = 'board/assets/index.html'\n",
    'tests/test_skillsync_bare.py': "P = ('assets/index.html', 'index.html', 'tool', '.gitignore', 'docs/table.json', 'README.md')\n",
    'tests/test_skillsync_install.py': "P = 'install.sh'\n",
    'tests/test_skillsync_lookalike.py': "P = 'my-install.sh'\n",
}


class FilesOutsideThePackage(unittest.TestCase):
    """Installers, wrappers and files of the library: the tests that name them, by a strict match."""

    def selected(self, change=None, delete=()):
        repo = Repo(self)
        repo.write(OTHER_REPO)
        base = repo.commit('base')
        for name in delete:
            descend(repo.dir, name).unlink()
        repo.write(change or {})
        repo.commit('change')
        code, result, err = repo.select(base)
        self.assertEqual(code, 0, err)
        return {name.removeprefix('tests.test_skillsync_') for name, reasons in modules(result).items()
                if any(reason.startswith('path:') for reason in reasons)}

    def test_each_strict_way_of_naming_a_file(self):
        for file, expected in (('library/workflow/rules.yaml', {'full'}),
                               ('library/skills/board/assets/board-render.js', {'unique'}),
                               ('library/hooks/guard-x.py', {'helper'}),
                               ('library/skills/board/assets/index.html', {'parts', 'tail'}),
                               ('install.sh', {'install'})):
            with self.subTest(file):
                self.assertEqual(self.selected({file: 'changed\n'}), expected)

    def test_a_deleted_file_selects_the_same_tests(self):
        self.assertEqual(self.selected(delete=('library/skills/board/assets/board-render.js',)), {'unique'})

    def test_deleting_one_of_two_files_of_a_name_selects_nothing_by_the_name_alone(self):
        self.assertEqual(self.selected(delete=('library/skills/other/assets/index.html',)), set())

    def test_a_longer_name_is_not_the_file(self):
        for value, file in (('library/workflow/rules.yaml.bak', 'library/workflow/rules.yaml'), ('library/workflow/rules.yamls', 'library/workflow/rules.yaml')):
            with self.subTest(value):
                self.assertFalse(merge_modules.names_file(file, {value}, True))
        self.assertTrue(merge_modules.names_file('library/workflow/rules.yaml', {'see library/workflow/rules.yaml.'}, False))
        for value in ('data/pl.json.bak', 'pl.jsonl', 'x-pl.json'):
            with self.subTest(value):
                self.assertFalse(merge_modules.names_data('skillsync_workflow/data/pl.json', [value]))
        self.assertTrue(merge_modules.names_data('skillsync_workflow/data/pl.json', ['read pl.json.']))

    def test_generic_names_documents_and_markdown_select_nothing(self):
        for file in ('tool', '.gitignore', 'docs/table.json', 'README.md', 'library/skills/other/assets/index.html'):
            with self.subTest(file):
                self.assertEqual(self.selected({file: 'changed\n'}), set())


CATALOGS = 'skillsync_workflow/data/i18n/'
# Three merges that changed catalogs together with code, by their lists of changed files (no history is needed: CI may have a shallow clone).
# `1cc26c4a..7043bd3d` and `40b15a29..5b188c87` (the approver account of the prototypes) and the commit `9e05fc70` (its follow-up).
CASE_DATA = {'1cc26c4a..7043bd3d': ('en.json', 'en.proto.json', 'pl.json', 'pl.proto.json'),
             '40b15a29..5b188c87': ('en.proto.json', 'pl.proto.json'),
             '9e05fc70': ('en.proto.json', 'pl.proto.json')}
APPROVER_CODE = ('skillsync_workflow/dashboard/core.py', 'skillsync_workflow/dashboard/http.py', 'skillsync_workflow/prototype_server.py',
                 'library/skills/prototype/assets/repo/prototype.js', 'tests/fixtures/prototype/engine-v2/prototype.js',
                 'tests/test_skillsync_proto_i18n.py', 'tests/test_skillsync_prototype_engine.py')
CASE_OTHER = {'1cc26c4a..7043bd3d': APPROVER_CODE + ('library/skills/dashboard/assets/app.js', 'library/skills/dashboard/assets/dashboard-render.js',
                                                    'tests/test_skillsync_dashboard_sessions.py'),
              '40b15a29..5b188c87': APPROVER_CODE + ('tests/test_skillsync_prototype_approver.py',),
              '9e05fc70': ('library/skills/prototype/assets/repo/prototype.js', 'skillsync_workflow/prototype_server.py',
                           'tests/fixtures/prototype/engine-v2/prototype.js', 'tests/test_skillsync_proto_i18n.py',
                           'tests/test_skillsync_prototype_engine.py')}


class CatalogCases(unittest.TestCase):
    def test_the_catalogs_alone_and_the_whole_change_select_the_catalog_guard(self):
        for case, catalogs in CASE_DATA.items():
            data = tuple(CATALOGS + name for name in catalogs)
            for what, files in (('catalogs alone', data), ('whole change', data + CASE_OTHER[case])):
                with self.subTest(case=case, what=what):
                    reasons = real_selection(files).get('tests.test_skillsync_i18n', [])
                    self.assertTrue(any(reason.startswith('data:') for reason in reasons), reasons)


class FilesOutsideThePackageOfTheCheckout(unittest.TestCase):
    def test_the_tests_naming_a_file_are_selected(self):
        for file, test in (('library/skills/dashboard/assets/dashboard-render.js', 'dashboard_a11y'),
                           ('library/hooks/guard-commands.py', 'guard_hook'),
                           ('library/workflow/defaults.yaml', 'ceremony'),
                           ('install.sh', 'install_ps1')):
            with self.subTest(file):
                found = real_selection((file,))
                self.assertIn(f'path: names {file}', found.get('tests.test_skillsync_' + test, []))


SCAN = 'tests.test_skillsync_scan_sources'
SCAN_SOURCE = "from pathlib import Path\nFILES = sorted((Path(__file__).parents[1] / 'skillsync_workflow').rglob('*.py'))\n"


class SourcesRule(NarrowingCase):
    """A test that lists or parses the sources of the package scans the new text of every changed module (`load_yaml`, `report_paths`
    failed at the merge of 2.10.0 because nothing selected them: they import no module that changed)."""

    def with_scan(self, source=SCAN_SOURCE, files=None):
        self.repo.write(dict(files or {}, **{'tests/test_skillsync_scan_sources.py': source}))

    def reasons(self, result, test=SCAN):
        return modules(result).get(test, [])

    def assert_selected_by_sources(self, result, test=SCAN):
        self.assertTrue(any(reason.startswith('sources:') for reason in self.reasons(result, test)), self.reasons(result, test))

    def test_a_change_of_a_module_selects_the_test_that_scans_the_sources(self):
        for mapped in (False, True):
            with self.subTest(mapped=mapped):
                self.setUp()
                self.with_scan()
                if mapped:
                    self.record({CLI_USER: self.entry(), SCAN: self.entry(SCAN, loads=[PKG])})   # recorded as loading nothing that changed
                self.assert_selected_by_sources(self.selection(self.change(STATUS_CHANGED)))

    def test_a_helper_that_scans_the_sources_selects_the_test(self):
        self.with_scan('import grep\n', {'tests/grep.py': "def scan(root):\n    return (root / 'skillsync_workflow').glob('*.py')\n"})
        self.assert_selected_by_sources(self.selection(self.change(STATUS_CHANGED)))

    def test_a_deleted_module_selects_it_too(self):
        self.with_scan()
        self.assert_selected_by_sources(self.selection(self.change(delete=('skillsync_workflow/other.py',))))

    def test_what_is_not_a_change_of_the_product_selects_nothing(self):
        changes = {'a script': {'scripts/tool.py': 'X = 1\n'}, 'a document': {'docs/note.md': 'text\n'},
                   'a version bump': {'skillsync_workflow/__init__.py': '__version__ = "1.0.1"\n'}}
        for what, files in changes.items():
            with self.subTest(what):
                self.setUp()
                self.with_scan()
                self.assertEqual(self.reasons(self.selection(self.change(files))), [])

    def test_naming_the_package_or_listing_files_alone_selects_nothing(self):
        for source in ("N = 'skillsync_workflow'\n", "F = ROOT.glob('*.md')\n", "N = 'skillsync_workflow/other.py'\nF = ROOT.glob('*.md')\n"):
            with self.subTest(source):
                self.setUp()
                self.with_scan(source)
                self.assertEqual(self.reasons(self.selection(self.change(STATUS_CHANGED))), [])


if __name__ == '__main__':
    unittest.main()
