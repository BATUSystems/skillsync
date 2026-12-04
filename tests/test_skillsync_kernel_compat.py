"""Old names of the kernel after names moved down (CORE-2600-M0B, K4): the same objects as in their new place, one delegate.

`layers.config_path` is the one name that is NOT the same object: it delegates, so that a patch of `machine_config.config_path`
(a guard of the tests) covers every reader of the machine config.
"""
import argparse
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from skillsync_workflow import cli, common, i18n, layers, limits, machine_config, maintenance  # noqa: E402


class MachineConfigNames(unittest.TestCase):
    def test_the_error_and_the_flag_are_the_same_objects(self):
        self.assertIs(layers.LayerError, machine_config.LayerError)
        self.assertIs(layers.add_layer_argument, machine_config.add_layer_argument)

    def test_the_error_keeps_its_name_base_and_fields(self):
        error = machine_config.LayerError('message')
        self.assertIsInstance(error, ValueError)
        self.assertEqual((type(error).__name__, str(error), error.code, error.status), ('LayerError', 'message', 'layer-error', 'BLOCKED'))
        other = machine_config.LayerError('m', 'code', 'FAIL')
        self.assertEqual((other.code, other.status), ('code', 'FAIL'))

    def test_the_layer_flag_is_repeatable(self):
        parser = argparse.ArgumentParser()
        machine_config.add_layer_argument(parser)
        self.assertEqual(parser.parse_args([]).layers, [])
        self.assertEqual(parser.parse_args(['--layer', 'a=1', '--layer', 'b=2']).layers, ['a=1', 'b=2'])

    def test_config_path_follows_the_environment(self):
        named = ROOT / 'named-config.yaml'
        with mock.patch.dict(os.environ, {'SKILLSYNC_CONFIG': str(named)}):
            self.assertEqual(machine_config.config_path(), named)
            self.assertEqual(layers.config_path(), named)

    def test_the_guard_refuses_the_real_machine_config(self):
        with mock.patch.dict(os.environ, {'SKILLSYNC_FORBID_REAL_CONFIG': '1', 'SKILLSYNC_CONFIG': ''}):
            for read in (machine_config.config_path, layers.config_path):
                with self.assertRaisesRegex(RuntimeError, 'SKILLSYNC_FORBID_REAL_CONFIG'):
                    read()

    def test_a_patch_of_machine_config_reaches_every_reader(self):
        """`layers.config_path` is a delegate (another object); `layers`, `i18n` and `limits` all end in `machine_config`."""
        self.assertIsNot(layers.config_path, machine_config.config_path)
        other = ROOT / 'patched-config.yaml'
        with mock.patch.object(machine_config, 'config_path', return_value=other):
            for read in (layers.config_path, i18n._machine_config_path, limits._config_file):
                with self.subTest(read=f'{read.__module__}.{read.__name__}'):
                    self.assertEqual(read(), other)


class LayerSetMarker(unittest.TestCase):
    def test_a_layerset_and_a_subclass_of_it_pass(self):
        class Derived(layers.LayerSet):
            pass

        for kind in (layers.LayerSet, Derived):
            with self.subTest(kind=kind.__name__):
                layerset = kind((), None, 'override')
                self.assertIs(common.require_layerset(layerset), layerset)

    def test_the_marker_is_a_class_attribute_and_not_a_field(self):
        self.assertIs(getattr(layers.LayerSet, common.LAYERSET_MARKER, None), True)
        self.assertNotIn(common.LAYERSET_MARKER, layers.LayerSet.__dataclass_fields__)

    def test_anything_without_the_marker_on_its_class_is_a_type_error(self):
        class Truthy:
            pass

        setattr(Truthy, common.LAYERSET_MARKER, 1)

        class OnInstance:
            def __init__(self):
                setattr(self, common.LAYERSET_MARKER, True)

        cases = {'path': ROOT, 'none': None, 'mock': mock.MagicMock(), 'mock with the spec': mock.MagicMock(spec=layers.LayerSet),
                 'truthy but not True': Truthy(), 'on the instance only': OnInstance()}
        for label, value in cases.items():
            with self.subTest(label):
                with self.assertRaisesRegex(TypeError, 'probe needs a LayerSet'):
                    common.require_layerset(value, 'probe')


class ProfileSkills(unittest.TestCase):
    def test_maintenance_has_the_same_objects_as_common(self):
        self.assertIs(maintenance.resolve_profile_skills, common.resolve_profile_skills)
        self.assertIs(maintenance._name, common._name)

    def test_the_identifier_check_is_unchanged(self):
        self.assertEqual(maintenance._name('a.b-c_1'), 'a.b-c_1')
        for value in ('', '-a', 'a..b', 'a/b', 'a' * 81, None):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, 'Expected a safe profile/rule/revision identifier'):
                    maintenance._name(value)

class ProjectContextNames(unittest.TestCase):
    def test_the_old_names_of_common_are_the_objects_of_project_context(self):
        from skillsync_workflow import project_context
        from skillsync_workflow.common import as_layerset, load_layer_project
        for name, imported in (('load_layer_project', load_layer_project), ('as_layerset', as_layerset)):
            with self.subTest(name=name):
                self.assertIs(getattr(common, name), getattr(project_context, name))
                self.assertIs(imported, getattr(project_context, name))
                self.assertEqual(imported.__module__, 'skillsync_workflow.project_context')
                self.assertNotIn(name, vars(common), 'resolved on every read, never stored in `common`')

    def test_read_project_did_not_move(self):
        from skillsync_workflow import project_context
        self.assertEqual(common.read_project.__module__, 'skillsync_workflow.common')
        self.assertIn('read_project', vars(common))
        self.assertFalse(hasattr(project_context, 'read_project'))

    def test_another_missing_name_is_still_an_attribute_error(self):
        with self.assertRaisesRegex(AttributeError, "module 'skillsync_workflow.common' has no attribute 'no_such_name'"):
            common.no_such_name

    def test_importing_common_loads_neither_layers_nor_project_context(self):
        """A fresh process: this one has both loaded. The second half shows that the probe sees them once an old name is read."""
        code = ('import sys\n'
                'sys.path.insert(0, sys.argv[1])\n'
                'import skillsync_workflow.common as common\n'
                "names = ('skillsync_workflow.layers', 'skillsync_workflow.project_context')\n"
                'print([name in sys.modules for name in names])\n'
                'common.load_layer_project\n'
                'print([name in sys.modules for name in names])\n')
        done = subprocess.run([sys.executable, '-I', '-c', code, str(ROOT)], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.splitlines(), ['[False, False]', '[True, True]'])

    def test_skill_expansion_of_a_path_works_without_project_context(self):
        """`cli.expand_skills` without the module (an entry script next to an older package) reads the directory names only."""
        with tempfile.TemporaryDirectory(prefix='skillsync-compat-') as directory:
            skills = Path(directory) / 'skills'
            (skills / 'alpha').mkdir(parents=True)
            with mock.patch.dict(sys.modules, {'skillsync_workflow.project_context': None}):
                self.assertEqual(cli.expand_skills(['al*'], skills, {}), ['alpha'])
                with self.assertRaisesRegex(ValueError, 'Skill profiles require the skillsync_workflow package'):
                    cli.expand_skills([], skills, {}, {'workflow': {'skill_profiles': {'selected': ['x']}}})


if __name__ == '__main__':
    unittest.main()
