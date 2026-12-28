"""`skillsync_workflow/checkpoint_log.py`: the readers of `checkpoints.md` live in the kernel (CORE-2700-CPLINES).

K1: the module belongs to the kernel and its import loads kernel modules only. K2: `test-run` reads the step from the log without
the status page module. K4: every moved name stays readable from `dashboard` and is the same object. The behaviour of the readers
is tested through those old names (`test_skillsync_dashboard*.py`).
"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

NAMES = ('STEP_ID', 'CHECKPOINT_RE', 'IN_PROGRESS_RE', 'DONE_RE', 'IN_PROGRESS_EN_RE', 'DONE_EN_RE', 'ID_LIST_RE', 'ID_FIND_RE',
         '_LOG_FENCE_RE', '_fence_open', '_fence_closing', '_comment_end', '_quoted_lines', '_checkpoint_lines', 'parse_checkpoints',
         'unread_checkpoint_lines', 'split_segments', '_first_segment_match', '_keyword_match', 'split_top_level', '_lead_ids',
         'ids_reported_done', 'ids_in_progress')

# A child interpreter: what it loaded is only what the code under test asked for, not what other tests of this process imported.
LOADED = ("import json, sys\n"
          "sys.path.insert(0, sys.argv[1])\n"
          "{body}\n"
          "print(json.dumps({{'result': result, 'loaded': sorted(n for n in sys.modules if n.split('.')[0] == 'skillsync_workflow')}}))\n")


def fresh(body, *args):
    done = subprocess.run([sys.executable, '-c', LOADED.format(body=body), str(ROOT), *args], capture_output=True, text=True,
                          encoding='utf-8', timeout=120)
    if done.returncode:
        raise AssertionError(done.stderr)
    return json.loads(done.stdout)


def kernel_modules():
    data = yaml.safe_load((ROOT / 'scripts' / 'packages.yaml').read_text(encoding='utf-8'))
    return next(package['modules'] for package in data['packages'] if package['id'] == 'kernel')


class KernelModule(unittest.TestCase):
    def test_the_import_loads_modules_of_the_kernel_only(self):
        kernel = kernel_modules()
        self.assertIn('checkpoint_log', kernel)
        loaded = fresh("import skillsync_workflow.checkpoint_log\nresult = None")['loaded']
        self.assertIn('skillsync_workflow.checkpoint_log', loaded)
        names = {'__init__' if name == 'skillsync_workflow' else name.partition('.')[2] for name in loaded}
        self.assertEqual(sorted(names - set(kernel)), [])


class TestRunStep(unittest.TestCase):
    def test_the_step_is_read_without_the_status_page_module(self):
        with tempfile.TemporaryDirectory(prefix='skillsync-cplog-') as directory:
            run = Path(directory) / '.skillsync' / 'runs' / 'R1'
            run.mkdir(parents=True)
            (run / 'checkpoints.md').write_text('- 10:00 w toku: F1.1\n', encoding='utf-8')
            report = fresh("from skillsync_workflow.testing import test_run\n"
                           "result = test_run.resolve_step(sys.argv[2], 'R1', None)", directory)
        self.assertEqual(report['result'], ['F1.1', 'checkpoint'])
        self.assertNotIn('skillsync_workflow.dashboard.core', report['loaded'])


class OldNames(unittest.TestCase):
    def test_every_moved_name_is_the_same_object_in_the_dashboard(self):
        from skillsync_workflow import checkpoint_log
        from skillsync_workflow.dashboard import core as dashboard
        self.assertEqual(len(set(NAMES)), 23)
        for name in NAMES:
            with self.subTest(name=name):
                self.assertIs(getattr(dashboard, name), getattr(checkpoint_log, name))


if __name__ == '__main__':
    unittest.main()
