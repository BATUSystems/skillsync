"""`layers check`, `doctor`, `route` and `link`: a layer lessons index with `entries:` (CORE-LESSONKEY-LAYERS).

Contract (spec `2026-12-14-core-lessonkey-layers`): the index of a layer (`workflow/lessons/index.yaml` and `index.d/*.yaml`) lists its
records under `lessons:`. With `entries:` in it (alone or next to `lessons:`) `layers check` reports `lessons-index-key` (`error`, FAIL),
`doctor` an `error`, `route` stays exit 0 and adds a warning, `link` only warns. A correct layer gets nothing new."""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from layers_helpers import git, link_mode, yaml_text  # noqa: E402
from tests.test_skillsync_layers_doctor import CORE_FILES, DoctorCase  # noqa: E402

LESSON = '---\ntags: [x]\n---\nbody\n'
BASE = 'workflow/lessons/index.yaml'
EXTRA = 'workflow/lessons/index.d/org.yaml'


def record(name):
    return {'path': name, 'title': f'T {name}', 'tags': ['x']}


class LayerLessonsKeyCase(DoctorCase):
    def setup_project(self, base=None, extra=None):
        core = dict(CORE_FILES)
        core['hooks/guard-commands.py'] = 'pass\n'   # without it `layers check` already fails (hook-missing)
        core['workflow/lessons/a.md'] = LESSON
        core[BASE] = yaml_text({'version': 1, **(base if base is not None else {'lessons': [record('a.md')]})})
        org = {'instructions/y.md': 'org instruction that is longer than ten bytes\n', 'workflow/lessons/b.md': LESSON,
               EXTRA: yaml_text({'version': 1, 'layer': 'org', **(extra if extra is not None else {'lessons': [record('b.md')]})})}
        self.layer_paths['core'] = self.layer_dir('core', 'core', core, version=self.version)
        self.layer_paths['org'] = self.layer_dir('org', 'org', org)
        git(self.layer_paths['org'], 'init', '-q')   # a writable layer must be a git clone
        self.write_config(layers=[(name, kind, self.layer_paths[name]) for name, kind in (('core', 'core'), ('org', 'org'))],
                          rules=[(['**'], ['core', 'org'])])
        hooks = self.cli('leakguard', 'install-hook', str(self.layer_paths['org']))
        self.assertEqual(hooks.returncode, 0, hooks.stdout + hooks.stderr)
        return self.project('p')

    def run_json(self, *args, code):
        with link_mode('symlink'):
            process = self.cli(*args, '--json')
        self.assertNotIn('Traceback', process.stderr)
        self.assertEqual(process.returncode, code, process.stdout + process.stderr)
        return json.loads(process.stdout)

    def key_findings(self, project):
        report = self.run_json('layers', 'check', '--project', str(project), code=1)
        self.assertEqual(report['status'], 'FAIL', report)
        return [item for item in report['findings'] if item['code'] == 'lessons-index-key']

    def route(self, project):
        report = self.run_json('route', str(project), '--topic', 'x', code=0)
        return report, sorted(Path(item['path']).name for item in report['lessons'])

    def assert_reported(self, project, layer, rel):
        findings = self.key_findings(project)
        self.assertEqual([(item['layer'], item['severity']) for item in findings], [(layer, 'error')], findings)
        for text in (rel, '`lessons:`', '`entries:`'):
            self.assertIn(text, findings[0]['message'])
        doctor = self.doctor(project, code=1)
        self.assertEqual(self.levels(doctor, '`entries:`', f'layer:{layer}'), ['error'], doctor['findings'])
        report, _ = self.route(project)
        warnings = report.get('warnings')
        self.assertEqual(len(warnings or []), 1, report)
        self.assertIn(rel, warnings[0])


class WrongKey(LayerLessonsKeyCase):
    def test_entries_in_the_index_of_a_layer_is_reported(self):
        project = self.setup_project(base={'entries': [record('a.md')]})
        self.assert_reported(project, 'core', BASE)
        self.assertEqual(self.route(project)[1], ['b.md'])

    def test_entries_in_an_index_d_file_is_reported(self):
        project = self.setup_project(extra={'entries': [record('b.md')]})
        self.assert_reported(project, 'org', EXTRA)
        self.assertEqual(self.route(project)[1], ['a.md'])

    def test_with_both_keys_the_right_one_is_still_routed(self):
        project = self.setup_project(extra={'lessons': [record('b.md')], 'entries': [record('c.md')]})
        self.assert_reported(project, 'org', EXTRA)
        self.assertEqual(self.route(project)[1], ['a.md', 'b.md'])

    def test_link_warns_and_does_not_refuse(self):
        project = self.setup_project(extra={'entries': [record('b.md')]})
        with link_mode('symlink'):
            process = self.cli('link', str(project))
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        self.assertIn('`entries:`', process.stdout)
        self.assertNotIn('[blocked]', process.stdout)


class BrokenIndex(LayerLessonsKeyCase):
    def test_a_broken_index_next_to_a_wrong_one_does_not_stop_the_check(self):
        project = self.setup_project(base={'entries': [record('a.md')]})
        (self.layer_paths['org'] / EXTRA).write_text('lessons: [\n', encoding='utf-8')
        report = self.run_json('layers', 'check', '--project', str(project), code=1)
        found = {(item['code'], item['layer']) for item in report['findings']}
        self.assertLessEqual({('lessons-index-key', 'core'), ('merge-invalid', 'org')}, found, report['findings'])


class RightKey(LayerLessonsKeyCase):
    def test_correct_layers_get_nothing_new(self):
        project = self.setup_project()
        report = self.run_json('layers', 'check', '--project', str(project), code=0)
        self.assertNotIn('lessons-index-key', [item['code'] for item in report['findings']])
        self.assertEqual(self.levels(self.doctor(project), '`entries:`'), [])
        route, names = self.route(project)
        self.assertNotIn('warnings', route)
        self.assertEqual(names, ['a.md', 'b.md'])


if __name__ == '__main__':
    unittest.main()
