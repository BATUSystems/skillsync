"""`scripts/merge_modules.py --scope owner`: the tests that own a change (CORE-2120-TESTSCOPE, spec point 2, K3, K4, K6).

The owner scope selects the tests that check the changed code directly and leaves out the wide rules of the merge selection:
- `direct`: the test, or a helper of `tests/` that the test imports directly, imports a changed module (no transitive closure, no package parents);
- `command`: the first item of an argv literal after the wrapper (`SKILLSYNC_PATH`/`skillsync`), or the first item of the list given to
  `run_cli`/`skillsync_cli` (`tests/cli_inprocess.py`), also in a helper, names a command whose module (`COMMAND_MODULE`) is changed or imports a
  changed module directly; a command word elsewhere (a dictionary key `'status'`) counts for nothing;
- the other reasons of the merge selection except `import` (transitive), `expected`, `sources` and `loads`;
- `uncertain: true` (the caller runs the full suite) for the listed cases; the list of release paths is a copy of `ci_plan.FULL_PATHS` without
  `tests/skip-baseline.json`;
- `--worktree` (diff to the working tree, untracked files whole), `--files-from` (a union with the diff), and the JSON of the selector contract.

Every exclusion is checked against the merge scope on the same fixture: the fixture does trigger the left-out rule there, so the owner assertion
can fail. The fixture repositories are built with the helpers of `tests/test_skillsync_merge_modules.py`.
"""
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'scripts'))
from tests.test_skillsync_merge_modules import SCRIPT, Repo, modules as merge_reasons, run_git  # noqa: E402
import ci_plan  # noqa: E402
from tests.tmp_paths import descend  # noqa: E402
import merge_modules  # noqa: E402

SKIP_BASELINE = 'tests/skip-baseline.json'
NAME = re.compile(r'^tests\.[A-Za-z_][A-Za-z0-9_]*$')

# A small product with the command table in the shape of the real `skillsync_workflow/__init__.py`.
OWNER_BASE = {
    '.gitignore': '.skillsync/\n',
    'skillsync': '#!/usr/bin/env python3\nRUN = 1\n',
    'skillsync_workflow/__init__.py': (
        "__version__ = '1.0.0'\n"
        'COMMAND_MODULES = (\n'
        '    ("status", ("status", "approvals", "plan", "spec")),\n'
        '    ("backlog_cli", ("backlog",)),\n'
        '    ("milestone_cli", ("milestone",)),\n'
        ')\n'
        'COMMAND_MODULE = {command: module for module, commands in COMMAND_MODULES for command in commands}\n'),
    'skillsync_workflow/status.py': 'VALUE = 1\n',
    'skillsync_workflow/backlog_cli.py': 'from . import tracker_core\n\n\ndef register(subparsers):\n    return tracker_core\n',
    'skillsync_workflow/tracker_core.py': 'from . import storage\nLIMIT = 1\n',
    'skillsync_workflow/storage.py': 'DEPTH = 1\n',
    'skillsync_workflow/milestone_cli.py': 'def register(subparsers):\n    return None\n',
    'skillsync_workflow/doctor.py': "MESSAGE = 'Missing installed skill'\n",
    'skillsync_workflow/selfcmd.py': 'A = 1\n',
    'skillsync_workflow/dashboard/__init__.py': 'X = 1\n',
    'skillsync_workflow/dashboard/core.py': 'Y = 1\n',
    'skillsync_workflow/i18n/en.json': '{"k": "v"}\n',
    'scripts/tool.py': 'T = 1\n',
    'tests/__init__.py': '',
    'tests/cli_inprocess.py': 'def run_cli(argv, cwd=None):\n    return argv\n\n\ndef skillsync_cli(argv, cwd=None):\n    return argv\n',
    'tests/cli_module.py': "from pathlib import Path\nSKILLSYNC_PATH = Path(__file__).resolve().parent.parent / 'skillsync'\n",
    'tests/fixtures/status/expected.json': '{"mode": "pr"}\n',
    'tests/test_skillsync_unrelated.py': 'def test():\n    assert 1 + 1 == 2\n',
    'tests/test_skillsync_repo_hygiene.py': '',
    'tests/test_skillsync_language_guard.py': '',
    'tests/test_skillsync_import_graph.py': '',
}

STORAGE_USER = 'tests/test_skillsync_storage_user.py'
TRACKER_USER = 'tests/test_skillsync_tracker_user.py'
USERS = {
    STORAGE_USER: 'from skillsync_workflow import storage\n\n\ndef test():\n    assert storage.DEPTH\n',
    TRACKER_USER: 'from skillsync_workflow import tracker_core\n\n\ndef test():\n    assert tracker_core.LIMIT\n',
}


def dotted_test(path):
    return 'tests.' + Path(path).stem


def has(found, test, rule):
    """True when `test` is selected with a reason of `rule` (a reason is written `<rule>: <detail>`, as in the merge scope)."""
    return any(reason.split(':', 1)[0].strip() == rule for reason in found.get(test, []))


class OwnerCase(unittest.TestCase):
    def make(self, extra=None):
        """A fixture repository with the owner base and `extra` files committed; returns `(repo, base sha)`."""
        repo = Repo(self)
        repo.write(OWNER_BASE)
        repo.write(extra or {})
        return repo, repo.commit('base')

    def change(self, repo, files=None, delete=()):
        repo.write(files or {})
        for path in delete:
            run_git(repo.dir, 'rm', '-q', path)
        return repo.commit('change')

    def run_owner(self, repo, *args):
        done = subprocess.run([sys.executable, str(SCRIPT), '--repo', str(repo.dir), '--scope', 'owner', '--json', *args],
                              capture_output=True, text=True)
        return done.returncode, done.stdout, done.stderr

    def owner(self, repo, *args):
        """The parsed owner result; the run must succeed."""
        code, out, err = self.run_owner(repo, *args)
        self.assertEqual(code, 0, f'merge_modules --scope owner {" ".join(args)} failed: {err.strip()[:600]}')
        return json.loads(out)

    def owner_range(self, repo, base):
        return self.owner(repo, '--base', base, '--head', 'HEAD')

    def found(self, result):
        return {item['name']: item['reasons'] for item in result['modules']}

    def merge(self, repo, base):
        code, result, err = repo.select(base)
        self.assertEqual(code, 0, err)
        return merge_reasons(result)


class DirectReason(OwnerCase):
    def test_a_test_that_imports_a_changed_module_is_selected_by_direct(self):
        repo, base = self.make(USERS)
        self.change(repo, {'skillsync_workflow/storage.py': 'DEPTH = 2\n'})
        found = self.found(self.owner_range(repo, base))
        self.assertTrue(has(found, dotted_test(STORAGE_USER), 'direct'), found)
        self.assertNotIn('tests.test_skillsync_unrelated', found)

    def test_a_transitive_import_selects_nothing_in_the_owner_scope(self):
        """The tracker user reaches `storage` only through `tracker_core`: the merge scope selects it by `import`, the owner scope does not."""
        repo, base = self.make(USERS)
        self.change(repo, {'skillsync_workflow/storage.py': 'DEPTH = 2\n'})
        merged = self.merge(repo, base)
        self.assertTrue(has(merged, dotted_test(TRACKER_USER), 'import'), merged)
        found = self.found(self.owner_range(repo, base))
        self.assertNotIn(dotted_test(TRACKER_USER), found)
        self.assertIn(dotted_test(STORAGE_USER), found)

    def test_a_helper_imported_by_the_test_that_imports_the_changed_module_selects_the_test(self):
        repo, base = self.make({'tests/storage_steps.py': 'from skillsync_workflow import storage\n\n\ndef depth():\n    return storage.DEPTH\n',
                                'tests/test_skillsync_via_helper.py': 'from storage_steps import depth\n\n\ndef test():\n    assert depth()\n'})
        self.change(repo, {'skillsync_workflow/storage.py': 'DEPTH = 2\n'})
        found = self.found(self.owner_range(repo, base))
        self.assertTrue(has(found, 'tests.test_skillsync_via_helper', 'direct'), found)

    def test_a_helper_reached_through_another_helper_is_not_direct(self):
        repo, base = self.make({'tests/deep_steps.py': 'from skillsync_workflow import storage\n',
                                'tests/outer_steps.py': 'import deep_steps\n',
                                'tests/test_skillsync_two_helpers.py': 'import outer_steps\n\n\ndef test():\n    assert outer_steps\n'})
        self.change(repo, {'skillsync_workflow/storage.py': 'DEPTH = 2\n'})
        self.assertIn('tests.test_skillsync_two_helpers', self.merge(repo, base))
        self.assertNotIn('tests.test_skillsync_two_helpers', self.found(self.owner_range(repo, base)))

    def test_a_changed_helper_of_tests_selects_its_direct_importer(self):
        repo, base = self.make({'tests/plain_steps.py': 'def value():\n    return 1\n',
                                'tests/test_skillsync_plain.py': 'from plain_steps import value\n\n\ndef test():\n    assert value()\n'})
        self.change(repo, {'tests/plain_steps.py': 'def value():\n    return 2\n'})
        found = self.found(self.owner_range(repo, base))
        self.assertTrue(has(found, 'tests.test_skillsync_plain', 'direct'), found)

    def test_a_changed_script_imported_by_a_bare_name_selects_the_test(self):
        repo, base = self.make({'tests/test_skillsync_tool.py': 'import tool\n\n\ndef test():\n    assert tool.T\n'})
        self.change(repo, {'scripts/tool.py': 'T = 2\n'})
        found = self.found(self.owner_range(repo, base))
        self.assertTrue(has(found, 'tests.test_skillsync_tool', 'direct'), found)

    def test_importing_a_submodule_does_not_depend_on_the_package_parent(self):
        """`import a.b.c` runs `a.b/__init__`, but the owner scope does not count the parents of a package (spec point 2)."""
        user = {'tests/test_skillsync_dash.py': 'import skillsync_workflow.dashboard.core\n\n\ndef test():\n    assert skillsync_workflow.dashboard.core.Y\n'}
        repo, base = self.make(user)
        self.change(repo, {'skillsync_workflow/dashboard/__init__.py': 'X = 2\n'})
        self.assertIn('tests.test_skillsync_dash', self.merge(repo, base))
        self.assertNotIn('tests.test_skillsync_dash', self.found(self.owner_range(repo, base)))
        repo, base = self.make(user)
        self.change(repo, {'skillsync_workflow/dashboard/core.py': 'Y = 2\n'})
        found = self.found(self.owner_range(repo, base))
        self.assertTrue(has(found, 'tests.test_skillsync_dash', 'direct'), found)


class LoaderCalls(OwnerCase):
    """A module loaded by `import_module` / `lazy_module`, with no `import` statement anywhere in the test."""

    def test_a_loader_call_with_a_written_name_is_a_direct_import(self):
        calls = {'full name': "import importlib\n\n\ndef test():\n    assert importlib.import_module('skillsync_workflow.storage')\n",
                 'alias': "from importlib import import_module as load\n\n\ndef test():\n    assert load('skillsync_workflow.storage')\n",
                 'lazy': "from cli_inprocess import lazy_module\n\nS = lazy_module('skillsync_workflow.storage')\n"}
        for label, text in calls.items():
            with self.subTest(label):
                repo, base = self.make({'tests/test_skillsync_loaded.py': text})
                self.change(repo, {'skillsync_workflow/storage.py': 'DEPTH = 2\n'})
                result = self.owner_range(repo, base)
                found = self.found(result)
                self.assertTrue(has(found, 'tests.test_skillsync_loaded', 'direct'), found)
                self.assertFalse(result['uncertain'], result['uncertainty'])

    def test_a_loader_call_in_a_helper_selects_the_test(self):
        repo, base = self.make({'tests/load_steps.py': "import importlib\n\n\ndef storage():\n    return importlib.import_module('skillsync_workflow.storage')\n",
                                'tests/test_skillsync_via_loader.py': 'from load_steps import storage\n\n\ndef test():\n    assert storage()\n'})
        self.change(repo, {'skillsync_workflow/storage.py': 'DEPTH = 2\n'})
        found = self.found(self.owner_range(repo, base))
        self.assertTrue(has(found, 'tests.test_skillsync_via_loader', 'direct'), found)

    def test_a_computed_name_widens_the_selection_without_uncertainty(self):
        text = "import importlib\n\n\ndef test(name='storage'):\n    assert importlib.import_module(f'skillsync_workflow.{name}')\n"
        repo, base = self.make({'tests/test_skillsync_computed.py': text})
        self.change(repo, {'skillsync_workflow/storage.py': 'DEPTH = 2\n'})
        result = self.owner_range(repo, base)
        found = self.found(result)
        self.assertTrue(has(found, 'tests.test_skillsync_computed', 'dynamic'), found)
        self.assertNotIn('tests.test_skillsync_unrelated', found)
        self.assertFalse(result['uncertain'], result['uncertainty'])

    def test_a_computed_name_selects_nothing_when_only_a_test_module_changed(self):
        text = "import importlib\n\n\ndef test(name='x'):\n    assert importlib.import_module(name)\n"
        repo, base = self.make({'tests/test_skillsync_computed.py': text})
        self.change(repo, {'tests/test_skillsync_unrelated.py': 'def test():\n    assert 2 + 2 == 4\n'})
        self.assertNotIn('tests.test_skillsync_computed', self.found(self.owner_range(repo, base)))


SUBPROCESS_FORMS = {
    'wrapper name': "from cli_module import SKILLSYNC_PATH\nimport subprocess\nimport sys\n\n\ndef test():\n    subprocess.run([sys.executable, SKILLSYNC_PATH, 'backlog', 'list'])\n",
    'wrapper str()': "from cli_module import SKILLSYNC_PATH\nimport subprocess\nimport sys\n\n\ndef test():\n    subprocess.run([sys.executable, str(SKILLSYNC_PATH), 'backlog', 'list'])\n",
    'wrapper literal': "import subprocess\n\n\ndef test():\n    subprocess.run(['skillsync', 'backlog', 'list'])\n",
}
IN_PROCESS_FORMS = {
    'run_cli': "from cli_inprocess import run_cli\n\n\ndef test():\n    run_cli(['backlog', 'list'], cwd='.')\n",
    'skillsync_cli': "from cli_inprocess import skillsync_cli\n\n\ndef test():\n    skillsync_cli(['backlog', 'list'])\n",
}
COMMAND_USER = 'tests/test_skillsync_backlog_command.py'


class CommandReason(OwnerCase):
    """K4: the command module `backlog_cli` imports `tracker_core` directly; the test names no file and imports nothing of the product."""

    def assert_command_selected(self, files, change, test=COMMAND_USER):
        repo, base = self.make(files)
        self.change(repo, change)
        found = self.found(self.owner_range(repo, base))
        self.assertTrue(has(found, dotted_test(test), 'command'), found)
        return found

    def test_a_command_in_a_subprocess_argv_selects_the_test_when_its_module_imports_the_changed_module(self):
        for form, text in SUBPROCESS_FORMS.items():
            with self.subTest(form=form):
                found = self.assert_command_selected({COMMAND_USER: text}, {'skillsync_workflow/tracker_core.py': 'from . import storage\nLIMIT = 2\n'})
                self.assertFalse(has(found, dotted_test(COMMAND_USER), 'path'), found)

    def test_a_command_run_in_process_selects_the_test(self):
        for form, text in IN_PROCESS_FORMS.items():
            with self.subTest(form=form):
                self.assert_command_selected({COMMAND_USER: text}, {'skillsync_workflow/tracker_core.py': 'from . import storage\nLIMIT = 2\n'})

    def test_a_command_run_by_a_helper_of_the_test_selects_the_test(self):
        files = {'tests/backlog_steps.py': "from cli_inprocess import run_cli\n\n\ndef backlog(*args):\n    return run_cli(['backlog', *args])\n",
                 COMMAND_USER: "from backlog_steps import backlog\n\n\ndef test():\n    backlog('list')\n"}
        self.assert_command_selected(files, {'skillsync_workflow/tracker_core.py': 'from . import storage\nLIMIT = 2\n'})

    def test_a_change_of_the_command_module_itself_selects_the_test(self):
        self.assert_command_selected({COMMAND_USER: IN_PROCESS_FORMS['run_cli']},
                                     {'skillsync_workflow/backlog_cli.py': 'from . import tracker_core\nEXTRA = 1\n\n\ndef register(subparsers):\n    return tracker_core\n'})

    def test_a_module_reached_by_the_command_module_only_transitively_selects_nothing(self):
        """`backlog_cli` -> `tracker_core` -> `storage`: a change of `storage` is not imported directly by the command module."""
        repo, base = self.make({COMMAND_USER: IN_PROCESS_FORMS['run_cli']})
        self.change(repo, {'skillsync_workflow/storage.py': 'DEPTH = 2\n'})
        self.assertNotIn(dotted_test(COMMAND_USER), self.found(self.owner_range(repo, base)))

    def test_a_command_word_outside_a_command_position_selects_nothing(self):
        """K4 negative: `'status'` as a dictionary key, after `git`, or as an argument of another command; the in-process `status` call in the same
        repository is selected, so the fixture can select."""
        repo, base = self.make({
            'tests/test_skillsync_status_key.py': "DATA = {'status': 'ok'}\n\n\ndef test():\n    assert DATA['status'] == 'ok'\n",
            'tests/test_skillsync_git_status.py': "import subprocess\n\n\ndef test():\n    subprocess.run(['git', 'status'])\n",
            'tests/test_skillsync_backlog_status.py': "from cli_inprocess import run_cli\n\n\ndef test():\n    run_cli(['backlog', 'status'])\n",
            'tests/test_skillsync_status_command.py': "from cli_inprocess import run_cli\n\n\ndef test():\n    run_cli(['status'])\n",
        })
        self.change(repo, {'skillsync_workflow/status.py': 'VALUE = 2\n'})
        found = self.found(self.owner_range(repo, base))
        self.assertTrue(has(found, 'tests.test_skillsync_status_command', 'command'), found)
        for name in ('tests.test_skillsync_status_key', 'tests.test_skillsync_git_status', 'tests.test_skillsync_backlog_status'):
            self.assertNotIn(name, found)


class OtherOwnerReasons(OwnerCase):
    """The reasons the owner scope keeps from the merge scope (spec point 2), one fixture each."""

    def assert_reason(self, extra, change, test, rule):
        repo, base = self.make(extra)
        self.change(repo, change)
        result = self.owner_range(repo, base)
        found = self.found(result)
        self.assertTrue(has(found, test, rule), found)
        self.assertIs(result['uncertain'], False, result)
        return found

    def test_changed(self):
        self.assert_reason({}, {'tests/test_skillsync_unrelated.py': 'def test():\n    assert 2 + 2 == 4\n'}, 'tests.test_skillsync_unrelated', 'changed')

    def test_guard(self):
        self.assert_reason(USERS, {'skillsync_workflow/storage.py': 'DEPTH = 2\n'}, 'tests.test_skillsync_repo_hygiene', 'guard')

    def test_path(self):
        self.assert_reason({'tests/test_skillsync_names_storage.py': "SOURCE = 'skillsync_workflow/storage.py'\n"},
                           {'skillsync_workflow/storage.py': 'DEPTH = 2\n'}, 'tests.test_skillsync_names_storage', 'path')

    def test_literal(self):
        found = self.assert_reason({'tests/test_skillsync_doctor_text.py': "def test():\n    assert 'Missing installed skill' in ''\n"},
                                   {'skillsync_workflow/doctor.py': "MESSAGE = 'Missing installed skill: run link'\n"},
                                   'tests.test_skillsync_doctor_text', 'literal')
        self.assertNotIn('tests.test_skillsync_unrelated', found)

    def test_data(self):
        self.assert_reason({'tests/test_skillsync_catalog.py': "CATALOG = 'i18n/en.json'\n"}, {'skillsync_workflow/i18n/en.json': '{"k": "w"}\n'},
                           'tests.test_skillsync_catalog', 'data')

    def test_fixture(self):
        self.assert_reason({'tests/test_skillsync_status_fixture.py': "EXPECTED = 'fixtures/status/expected.json'\n"},
                           {'tests/fixtures/status/expected.json': '{"mode": "direct"}\n'}, 'tests.test_skillsync_status_fixture', 'fixture')

    def test_artefact(self):
        self.assert_reason({'tests/test_skillsync_layers_equivalence.py': 'def test():\n    pass\n'}, {'skillsync_workflow/selfcmd.py': 'A = 2\n'},
                           'tests.test_skillsync_layers_equivalence', 'artefact')

    def test_skills(self):
        self.assert_reason({'tests/test_skillsync_skill_frontmatter.py': 'def test():\n    pass\n', 'library/skills/x/SKILL.md': '# X\n'},
                           {'library/skills/x/SKILL.md': '# X\n\nMore.\n'}, 'tests.test_skillsync_skill_frontmatter', 'skills')

    def test_budget(self):
        self.assert_reason({'tests/test_skillsync_library_budget.py': 'def test():\n    pass\n', 'library/skills/x/SKILL.md': '# X\n'},
                           {'library/skills/x/SKILL.md': '# X\n\nMore.\n'}, 'tests.test_skillsync_library_budget', 'budget')
        self.assert_reason({'tests/test_skillsync_library_budget.py': 'def test():\n    pass\n', 'layers/core-en/agents/x.md': 'a\n'},
                           {'layers/core-en/agents/x.md': 'a\nb\n'}, 'tests.test_skillsync_library_budget', 'budget')

    def test_engine(self):
        self.assert_reason({'tests/test_skillsync_prototype_engine.py': 'def test():\n    pass\n',
                            'library/skills/prototype/assets/repo/prototype.js': 'var a = 1;\n'},
                           {'library/skills/prototype/assets/repo/prototype.js': 'var a = 2;\n'}, 'tests.test_skillsync_prototype_engine', 'engine')

    def test_version(self):
        init = OWNER_BASE['skillsync_workflow/__init__.py']
        self.assert_reason({'tests/test_skillsync_version.py': "from skillsync_workflow import __version__\n"},
                           {'skillsync_workflow/__init__.py': init.replace("'1.0.0'", "'1.0.1'")}, 'tests.test_skillsync_version', 'version')

    def test_unparsable_test_file_is_a_reason_not_uncertainty(self):
        self.assert_reason({}, {'tests/test_skillsync_broken.py': 'def (:\n'}, 'tests.test_skillsync_broken', 'unparsable')


class LeftOutRules(OwnerCase):
    """The owner scope leaves out the transitive `import` (DirectReason), `expected`, `sources` and `loads`; the merge scope selects each fixture."""

    def assert_left_out(self, extra, test, rule):
        repo, base = self.make(extra)
        self.change(repo, {'skillsync_workflow/storage.py': 'DEPTH = 2\n'})
        merged = self.merge(repo, base)
        self.assertTrue(has(merged, test, rule), merged)
        self.assertNotIn(test, self.found(self.owner_range(repo, base)))

    def test_expected(self):
        self.assert_left_out({'tests/test_skillsync_expected_reader.py': "EXPECTED = 'fixtures/out/expected-out.json'\n"},
                             'tests.test_skillsync_expected_reader', 'expected')

    def test_sources(self):
        self.assert_left_out({'tests/test_skillsync_reads_sources.py': (
            "import ast\nfrom pathlib import Path\n\n\ndef test():\n"
            "    for file in Path('skillsync_workflow').glob('*.py'):\n        ast.parse(file.read_text())\n")},
            'tests.test_skillsync_reads_sources', 'sources')

    def test_loads(self):
        recorded = {'version': merge_modules.MAP_VERSION, 'systems': list(merge_modules.SYSTEMS), 'edges': {},
                    'tests': {'tests.test_skillsync_loader': {'loads': ['skillsync_workflow.storage'], 'sha': '0', 'helpers': {}}}}
        self.assert_left_out({'tests/test_skillsync_loader.py': 'def test():\n    pass\n', merge_modules.MAP_PATH: json.dumps(recorded) + '\n'},
                             'tests.test_skillsync_loader', 'loads')


class Uncertainty(OwnerCase):
    """`uncertain: true` for every case of the list in spec point 2 (K3); each case has a certain control."""

    def owner_after(self, extra, change=None, delete=()):
        repo, base = self.make(extra)
        self.change(repo, change, delete)
        return self.owner_range(repo, base)

    def test_the_list_of_release_paths_equals_ci_plan_full_paths_without_the_skip_baseline(self):
        self.assertEqual(set(merge_modules.UNCERTAIN_PATHS), set(ci_plan.FULL_PATHS) - {SKIP_BASELINE})
        self.assertEqual(len(merge_modules.UNCERTAIN_PATHS), len(set(merge_modules.UNCERTAIN_PATHS)))

    def test_a_change_under_every_release_path_is_uncertain(self):
        paths = [path for path in ci_plan.FULL_PATHS if path != SKIP_BASELINE]
        self.assertGreater(len(paths), 10)
        for prefix in paths:
            path = prefix + 'changed.yml' if prefix.endswith('/') else prefix
            with self.subTest(path=path):
                result = self.owner_after({path: 'A = 1\n'}, {path: 'A = 2\n'})
                self.assertIs(result['uncertain'], True, result)

    def test_a_change_of_the_skip_baseline_is_certain(self):
        result = self.owner_after({SKIP_BASELINE: '{}\n'}, {SKIP_BASELINE: '{"a": 1}\n'})
        self.assertIs(result['uncertain'], False, result)

    def test_a_file_outside_the_certain_set_is_uncertain(self):
        for path in ('install.sh', 'skillsync-ctl', 'skillsync', 'setup.ps1', 'Makefile', 'tools/x.py'):
            with self.subTest(path=path):
                result = self.owner_after({path: 'A = 1\n'}, {path: 'A = 2\n'})
                self.assertIs(result['uncertain'], True, result)

    def test_a_file_inside_the_certain_set_is_certain(self):
        for path in ('README.md', 'docs/guide.md', 'library/skills/x/SKILL.md', 'layers/core-en/skills/x/SKILL.md', 'scripts/other.py',
                     'scripts/data.txt', 'tests/fixtures/a/data.json', 'skillsync_workflow/storage.py'):
            with self.subTest(path=path):
                result = self.owner_after({path: 'A = 1\n'}, {path: 'A = 2\n'})
                self.assertIs(result['uncertain'], False, result)

    def test_a_deleted_product_module_is_uncertain(self):
        result = self.owner_after(USERS, delete=('skillsync_workflow/storage.py',))
        self.assertIs(result['uncertain'], True, result)

    def test_a_renamed_product_module_is_uncertain(self):
        repo, base = self.make(USERS)
        run_git(repo.dir, 'mv', 'skillsync_workflow/storage.py', 'skillsync_workflow/storage2.py')
        repo.commit('rename')
        result = self.owner_range(repo, base)
        self.assertIs(result['uncertain'], True, result)

    def test_an_added_product_module_is_certain(self):
        result = self.owner_after({}, {'skillsync_workflow/fresh.py': 'F = 1\n'})
        self.assertIs(result['uncertain'], False, result)

    def test_a_package_init_change_beyond_the_version_is_uncertain(self):
        init = OWNER_BASE['skillsync_workflow/__init__.py']
        result = self.owner_after({}, {'skillsync_workflow/__init__.py': init + 'EXTRA = 1\n'})
        self.assertIs(result['uncertain'], True, result)
        result = self.owner_after({}, {'skillsync_workflow/__init__.py': init.replace("'1.0.0'", "'1.0.1'")})
        self.assertIs(result['uncertain'], False, result)

    def test_a_product_file_that_does_not_parse_is_uncertain(self):
        result = self.owner_after(USERS, {'skillsync_workflow/storage.py': 'def (:\n'})
        self.assertIs(result['uncertain'], True, result)
        result = self.owner_after(USERS, {'skillsync_workflow/storage.py': 'DEPTH = 3\n'})
        self.assertIs(result['uncertain'], False, result)


class Worktree(OwnerCase):
    """`--worktree` (spec point 2, uwaga W8): the diff reaches the working tree; untracked files count whole."""

    def test_with_base_the_commits_and_the_local_changes_count(self):
        repo, base = self.make(USERS)
        self.change(repo, {'skillsync_workflow/tracker_core.py': 'from . import storage\nLIMIT = 2\n'})
        repo.write({'skillsync_workflow/storage.py': 'DEPTH = 2\n'})   # unstaged
        found = self.found(self.owner(repo, '--worktree', '--base', base))
        self.assertTrue(has(found, dotted_test(TRACKER_USER), 'direct'), found)
        self.assertTrue(has(found, dotted_test(STORAGE_USER), 'direct'), found)

    def test_head_is_optional_and_need_not_be_the_checkout(self):
        repo, base = self.make(USERS)
        self.change(repo, {'skillsync_workflow/storage.py': 'DEPTH = 2\n'})
        found = self.found(self.owner(repo, '--worktree', '--base', base, '--head', base))
        self.assertTrue(has(found, dotted_test(STORAGE_USER), 'direct'), found)

    def test_without_base_only_the_local_changes_count(self):
        for kind in ('unstaged', 'staged', 'untracked'):
            with self.subTest(kind=kind):
                repo, _ = self.make({**USERS, 'tests/test_skillsync_fresh_user.py': 'from skillsync_workflow import fresh\n'})
                self.change(repo, {'skillsync_workflow/tracker_core.py': 'from . import storage\nLIMIT = 2\n'})   # committed: not local
                if kind == 'untracked':
                    repo.write({'skillsync_workflow/fresh.py': 'F = 1\n'})
                    expected = 'tests.test_skillsync_fresh_user'
                else:
                    repo.write({'skillsync_workflow/storage.py': 'DEPTH = 2\n'})
                    if kind == 'staged':
                        run_git(repo.dir, 'add', 'skillsync_workflow/storage.py')
                    expected = dotted_test(STORAGE_USER)
                result = self.owner(repo, '--worktree')
                found = self.found(result)
                self.assertTrue(has(found, expected, 'direct'), found)
                self.assertNotIn(dotted_test(TRACKER_USER), found)
                self.assertIs(result['uncertain'], False, result)

    def test_an_untracked_file_counts_whole_for_the_literal_rule(self):
        for args in ((), ('--base', 'BASE')):
            with self.subTest(args=args):
                repo, base = self.make({'tests/test_skillsync_notice.py': "def test():\n    assert 'Brand new notice for the user' in ''\n"})
                repo.write({'skillsync_workflow/fresh.py': "NOTICE = 'Brand new notice for the user'\n"})
                found = self.found(self.owner(repo, '--worktree', *[base if item == 'BASE' else item for item in args]))
                self.assertTrue(has(found, 'tests.test_skillsync_notice', 'literal'), found)

    def test_an_ignored_untracked_file_is_no_change_and_an_unignored_one_is(self):
        repo, _ = self.make()
        repo.write({'.skillsync/cache/smart-test/files.txt': 'skillsync_workflow/storage.py\n'})
        self.assertIs(self.owner(repo, '--worktree')['uncertain'], False)
        repo.write({'notes.txt': 'local\n'})   # outside the certain set
        self.assertIs(self.owner(repo, '--worktree')['uncertain'], True)

    def test_base_stays_required_without_worktree(self):
        repo, _ = self.make()
        code, _, err = self.run_owner(repo, '--head', 'HEAD')
        self.assertEqual(code, 2)
        self.assertIn('--base', err)
        self.owner(repo, '--worktree')   # the same call with --worktree runs


class FilesFrom(OwnerCase):
    def files_list(self, *paths):
        folder = Path(tempfile.mkdtemp(prefix='skillsync-mergemods-'))
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        listed = folder / 'files.txt'
        listed.write_text(''.join(path + '\n' for path in paths), encoding='utf-8')
        return str(listed)

    def test_the_listed_files_are_added_to_the_diff(self):
        repo, base = self.make(USERS)
        self.change(repo, {'skillsync_workflow/tracker_core.py': 'from . import storage\nLIMIT = 2\n'})
        found = self.found(self.owner(repo, '--worktree', '--base', base, '--files-from', self.files_list('skillsync_workflow/storage.py')))
        self.assertTrue(has(found, dotted_test(STORAGE_USER), 'direct'), found)    # listed only
        self.assertTrue(has(found, dotted_test(TRACKER_USER), 'direct'), found)    # in the diff only

    def test_a_listed_release_path_is_uncertain(self):
        repo, base = self.make(USERS)
        result = self.owner(repo, '--worktree', '--base', base, '--files-from', self.files_list('skillsync_workflow/cli.py'))
        self.assertIs(result['uncertain'], True, result)


class JsonContract(OwnerCase):
    def test_the_owner_json_is_the_selector_contract(self):
        repo, base = self.make(USERS)
        self.change(repo, {'skillsync_workflow/storage.py': 'DEPTH = 2\n'})
        result = self.owner_range(repo, base)
        self.assertTrue({'status', 'modules', 'uncertain'} <= set(result), result)
        self.assertEqual(result['status'], 'PASS')
        self.assertIs(result['uncertain'], False)
        self.assertIsInstance(result['modules'], list)
        names = [item['name'] for item in result['modules']]
        self.assertEqual(len(names), len(set(names)), names)
        self.assertIn(dotted_test(STORAGE_USER), names)
        for item in result['modules']:
            self.assertNotIn('module', item)
            self.assertRegex(item['name'], NAME)
            self.assertTrue(descend(repo.dir, 'tests/' + item['name'].split('.', 1)[1] + '.py').is_file(), item)
            self.assertTrue(item['reasons'] and all(isinstance(reason, str) for reason in item['reasons']), item)

    def test_scope_merge_is_the_default_selection(self):
        """K6: an explicit `--scope merge` gives the JSON of a run without `--scope`, which keeps its shape."""
        repo, base = self.make(USERS)
        self.change(repo, {'skillsync_workflow/storage.py': 'DEPTH = 2\n'})
        code, default, err = repo.select(base)
        self.assertEqual(code, 0, err)
        self.assertTrue({'base', 'head', 'changedFiles', 'modules', 'narrowed', 'widening'} <= set(default), default)
        self.assertTrue(all(set(item) == {'module', 'reasons'} for item in default['modules']), default)
        code, explicit, err = repo.select(base, 'HEAD', '--scope', 'merge')
        self.assertEqual(code, 0, err)
        self.assertEqual(explicit, default)



TRACKER_CHANGE = {'skillsync_workflow/tracker_core.py': 'from . import storage\nLIMIT = 2\n'}
ROOT_LINE = 'from pathlib import Path\nimport subprocess\nimport sys\nROOT = Path(__file__).resolve().parent.parent\n'


class LauncherForms(OwnerCase):
    """Review R1 M1: the launcher of the suite is mostly `CLI = ROOT / 'skillsync'`, local or imported from another test module."""
    assert_command_selected = CommandReason.assert_command_selected

    def test_a_launcher_assigned_in_the_test_selects_it(self):
        for name in ('CLI', 'SKILLSYNC', 'WRAPPER', 'LAUNCHER'):
            with self.subTest(name=name):
                text = ROOT_LINE + f"{name} = ROOT / 'skillsync'\n\n\ndef test():\n    subprocess.run([sys.executable, str({name}), 'backlog', 'list'])\n"
                self.assert_command_selected({COMMAND_USER: text}, TRACKER_CHANGE)

    def test_a_launcher_imported_from_another_test_module_selects_the_test(self):
        base_cli = {'tests/test_skillsync_base_cli.py': ROOT_LINE + "LAUNCHER = ROOT / 'skillsync'\nCLI = LAUNCHER\n\n\ndef test():\n    pass\n"}
        forms = {
            'package import': "from tests.test_skillsync_base_cli import LAUNCHER\nimport subprocess\nimport sys\n\n\ndef test():\n    subprocess.run([sys.executable, str(LAUNCHER), 'backlog', 'list'])\n",
            'bare import, alias': "from test_skillsync_base_cli import LAUNCHER as RUN\nimport subprocess\nimport sys\n\n\ndef test():\n    subprocess.run([sys.executable, str(RUN), 'backlog', 'list'])\n",
            'fixed name CLI': "from tests.test_skillsync_base_cli import CLI\nimport subprocess\nimport sys\n\n\ndef test():\n    subprocess.run([sys.executable, str(CLI), 'backlog', 'list'])\n",
        }
        for form, text in forms.items():
            with self.subTest(form=form):
                self.assert_command_selected({**base_cli, COMMAND_USER: text}, TRACKER_CHANGE)

    def test_an_attribute_and_an_inline_path_of_the_launcher_select_the_test(self):
        forms = {
            'attribute': "import cli_paths\nimport subprocess\nimport sys\n\n\ndef test():\n    subprocess.run([sys.executable, str(cli_paths.CLI), 'backlog', 'list'])\n",
            'inline path': ROOT_LINE + "\n\ndef test():\n    subprocess.run([sys.executable, str(ROOT / 'skillsync'), 'backlog', 'list'])\n",
        }
        for form, text in forms.items():
            with self.subTest(form=form):
                self.assert_command_selected({'tests/cli_paths.py': ROOT_LINE + "CLI = ROOT / 'skillsync'\n", COMMAND_USER: text}, TRACKER_CHANGE)

    def test_a_path_to_another_program_is_no_launcher(self):
        text = ROOT_LINE + "TOOL = ROOT / 'other-tool'\n\n\ndef test():\n    subprocess.run([sys.executable, str(TOOL), 'backlog', 'list'])\n"
        repo, base = self.make({COMMAND_USER: text})
        self.change(repo, TRACKER_CHANGE)
        self.assertNotIn(dotted_test(COMMAND_USER), self.found(self.owner_range(repo, base)))


class CommandTable(OwnerCase):
    """Review R1 m1: the table is read statically; a table that cannot be read makes the selection uncertain, not silently narrower."""

    def test_the_table_of_this_repository_equals_command_module(self):
        import skillsync_workflow
        expected = {command: 'skillsync_workflow.' + module for command, module in skillsync_workflow.COMMAND_MODULE.items()}
        self.assertGreater(len(expected), 20)
        self.assertEqual(merge_modules.command_table(ROOT), expected)

    def test_an_init_without_a_readable_table_is_uncertain(self):
        repo, base = self.make({**USERS, 'skillsync_workflow/__init__.py': "__version__ = '1.0.0'\nCOMMAND_MODULES = tuple(build())\n"})
        self.change(repo, {'skillsync_workflow/storage.py': 'DEPTH = 2\n'})
        result = self.owner_range(repo, base)
        self.assertIs(result['uncertain'], True, result)
        self.assertTrue(any(reason.startswith('commands:') for reason in result['uncertainty']), result)


class WorktreeDeletions(OwnerCase):
    """Review R1 m2: a product module deleted or renamed in the working tree, with and without `--base`."""

    def test_a_deleted_or_moved_product_module_in_the_working_tree_is_uncertain(self):
        for kind in ('rm', 'git mv'):
            for with_base in (False, True):
                with self.subTest(kind=kind, base=with_base):
                    repo, base = self.make(USERS)
                    if kind == 'rm':
                        descend(repo.dir, 'skillsync_workflow/storage.py').unlink()
                    else:
                        run_git(repo.dir, 'mv', 'skillsync_workflow/storage.py', 'skillsync_workflow/storage2.py')
                    result = self.owner(repo, '--worktree', *(('--base', base) if with_base else ()))
                    self.assertIs(result['uncertain'], True, result)
                    self.assertTrue(any(reason.startswith('deleted: skillsync_workflow/storage.py') for reason in result['uncertainty']), result)


class FilesFromChecks(OwnerCase):
    """Review R1 m3, m6: a listed release path that exists, normalised paths, invalid lists."""
    files_list = FilesFrom.files_list
    CLI_FILE = {'skillsync_workflow/cli.py': 'C = 1\n'}

    def release_reasons(self, result):
        return [reason for reason in result['uncertainty'] if reason.startswith('release-path:')]

    def test_a_listed_existing_release_path_is_uncertain_by_the_release_rule(self):
        repo, base = self.make({**USERS, **self.CLI_FILE})
        result = self.owner(repo, '--worktree', '--base', base, '--files-from', self.files_list('skillsync_workflow/cli.py'))
        self.assertIs(result['uncertain'], True, result)
        self.assertTrue(self.release_reasons(result), result)
        self.assertFalse(any(reason.startswith('deleted:') for reason in result['uncertainty']), result)

    def test_a_listed_path_is_normalised(self):
        for written in ('skillsync_workflow//cli.py', 'skillsync_workflow/./cli.py', './skillsync_workflow/cli.py'):
            with self.subTest(written=written):
                repo, base = self.make({**USERS, **self.CLI_FILE})
                result = self.owner(repo, '--worktree', '--base', base, '--files-from', self.files_list(written))
                self.assertEqual(self.release_reasons(result), ['release-path: skillsync_workflow/cli.py forces the release tier in CI'], result)

    def test_an_invalid_list_exits_2(self):
        repo, base = self.make(USERS)
        outside = self.files_list('x')   # an absolute path outside the repository
        missing = str(Path(self.files_list('x')).parent / 'missing.txt')
        for label, listing in (('outside', self.files_list(outside)), ('parent', self.files_list('skillsync_workflow/../../x.py')), ('missing', missing)):
            with self.subTest(label=label):
                code, out, err = self.run_owner(repo, '--worktree', '--base', base, '--files-from', listing)
                self.assertEqual(code, 2, (out, err))
                self.assertEqual(out, '')
                self.assertIn('--files-from', err)


class NestedAndNames(OwnerCase):
    def test_a_selected_module_below_tests_is_uncertain_and_not_listed(self):
        """Review R1 m4: the contract names only `tests/<name>.py`."""
        repo, base = self.make({**USERS, 'tests/sub/__init__.py': '', 'tests/sub/test_skillsync_nested.py': 'from skillsync_workflow import storage\n'})
        self.change(repo, {'skillsync_workflow/storage.py': 'DEPTH = 2\n'})
        result = self.owner_range(repo, base)
        self.assertIs(result['uncertain'], True, result)
        self.assertIn('nested: tests.sub.test_skillsync_nested is selected but is not a module directly under tests/', result['uncertainty'])
        self.assertNotIn('tests.sub.test_skillsync_nested', self.found(result))
        self.assertIn(dotted_test(STORAGE_USER), self.found(result))

    def names(self, repo, base):
        done = subprocess.run([sys.executable, str(SCRIPT), '--repo', str(repo.dir), '--scope', 'owner', '--names', '--base', base, '--head', 'HEAD'],
                              capture_output=True, text=True)
        return done.returncode, done.stdout, done.stderr

    def test_names_refuse_an_uncertain_selection(self):
        """Review R1 m5: `python -m unittest $(… --names)` must not run a narrow set when the selection is uncertain."""
        repo, base = self.make({**USERS, 'install.sh': 'A = 1\n'})
        self.change(repo, {'install.sh': 'A = 2\n', 'skillsync_workflow/storage.py': 'DEPTH = 2\n'})
        code, out, err = self.names(repo, base)
        self.assertEqual((code, out), (2, ''), err)
        self.assertIn('uncertain', err)
        repo, base = self.make(USERS)
        self.change(repo, {'skillsync_workflow/storage.py': 'DEPTH = 2\n'})
        code, out, err = self.names(repo, base)
        self.assertEqual(code, 0, err)
        self.assertIn(dotted_test(STORAGE_USER), out.split())


if __name__ == '__main__':
    unittest.main()
