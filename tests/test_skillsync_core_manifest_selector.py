"""The workflow settings of the core repository (`library/workflow/projects/BATUSystems-Skillsync.yaml`): the selector of the owner scope and the full check."""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from skillsync_workflow.common import read_yaml, validate_workflow  # noqa: E402
from skillsync_workflow.layers import Layer, LayerSet, MachineConfig  # noqa: E402
from skillsync_workflow.selection import plan_selection  # noqa: E402

SETTINGS = ROOT / 'library' / 'workflow' / 'projects' / 'BATUSystems-Skillsync.yaml'
FULL_LINUX_RUN_SECONDS = 9706      # the longest known full Linux run (15306 tests, 2026-12-04), see the comment of the setting


class CoreSettingsSelectorTests(unittest.TestCase):
    def setUp(self):
        self.config = read_yaml(SETTINGS)
        self.checks = {check['id']: check for check in self.config['validation']['checks']}
        self.selector = self.config['testing']['selector']

    def test_the_settings_pass_the_workflow_validation(self):
        validate_workflow(self.config)

    def test_the_selector_narrows_a_declared_check(self):
        self.assertIn(self.selector['narrows'], self.checks)

    def test_the_scripts_of_the_selector_exist_in_the_repository(self):
        for key in ('argv', 'run_argv'):
            with self.subTest(key):
                scripts = [item for item in self.selector[key] if item.endswith('.py')]
                self.assertTrue(scripts, self.selector[key])
                for script in scripts:
                    self.assertTrue((ROOT / script).is_file(), script)

    def test_the_full_check_has_time_for_a_fallback_run_of_every_module(self):
        self.assertGreaterEqual(self.checks['skillsync-unit']['timeout'], 2 * FULL_LINUX_RUN_SECONDS)

    def test_a_change_of_one_module_is_narrowed_by_the_selector(self):
        """A wide path or a missing rule over the modules would leave the selector INACTIVE (`fallback-plan`) with every other test here green."""
        with tempfile.TemporaryDirectory() as project:   # no checkout: the changed file is given, not read from git
            # only the library of this checkout: the layers and the config of the machine must not change the result
            layers = LayerSet((Layer('core', 'core', ROOT / 'library'),), MachineConfig(Path(project) / 'config.yaml', {}, False))
            plan = plan_selection(project, {'project': {'name': 'BATUSystems/Skillsync'}}, layers, files=['skillsync_workflow/selfcmd.py'])
        self.assertFalse(plan['fallback'], plan['reasons'])
        self.assertIn('selector', plan, plan['reasons'])
        self.assertEqual((plan['selector']['status'], plan['selector']['reason'], plan['selector']['narrows']),
                         ('NOT_RUN', None, self.selector['narrows']), plan['reasons'])


if __name__ == '__main__':
    unittest.main()
