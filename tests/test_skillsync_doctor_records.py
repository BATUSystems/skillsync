"""`skillsync doctor`: a bad record of a lesson or domain index is reported with its position, the index file, the (truncated) `path` and the field (CORE-2400-SMALL, K7).

The error stays a BLOCKED result with exit code 2 (not a finding); the tests read the `reason` of the result. Layers are synthetic, the machine state is isolated.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from layers_helpers import write, yaml_text  # noqa: E402
from test_skillsync_layers_doctor import DoctorCase  # noqa: E402
from tmp_paths import descend  # noqa: E402

GOOD = {'path': 'a.md', 'title': 'Good record'}


class RecordCase(DoctorCase):
    def project(self, kind, records, name='proj'):
        """A project whose `docs/<kind>/index.yaml` lists `records` after one good record (position 1)."""
        self.layers(org=False)
        project = self.new_project(name, skills=['beta'])
        key = 'entries' if kind == 'domain' else 'lessons'
        folder = 'domain' if kind == 'domain' else 'lessons'
        write(descend(project, f'docs/{folder}/a.md'), 'x\n')
        write(descend(project, f'docs/{folder}/index.yaml'), yaml_text({'version': 1, key: [GOOD, *records]}))
        return project

    def blocked(self, project):
        report = self.doctor(project, code=2)
        self.assertEqual(report['status'], 'BLOCKED')
        return report['reason']


class ProjectIndexTest(RecordCase):
    def test_each_bad_field_names_position_index_path_and_field(self):
        cases = [
            ('lesson', {'title': 'No path'}, '#2', None, 'field path must be a string'),
            ('lesson', {'path': 5, 'title': 'T'}, '#2', None, 'field path must be a string'),
            ('lesson', {'path': 'b.md', 'title': 7}, '#2', 'b.md', 'field title must be a string'),
            ('lesson', {'path': 'b.md', 'title': 'T', 'tags': 'x'}, '#2', 'b.md', 'field tags must be a list of nonempty strings'),
            ('lesson', {'path': 'b.md', 'title': 'T', 'tags': ['ok', 3]}, '#2', 'b.md', 'field tags must be a list of nonempty strings'),
            ('lesson', {'path': 'b.md', 'title': 'T', 'paths': {'a': 1}}, '#2', 'b.md', 'field paths must be a list of nonempty strings'),
            ('lesson', 'just a string', '#2', None, 'record must be a mapping'),
            ('domain', {'path': 'b.md', 'title': None}, '#2', 'b.md', 'field title must be a string'),
            ('domain', {'path': 'b.md', 'title': 'T', 'paths': [None]}, '#2', 'b.md', 'field paths must be a list of nonempty strings'),
            ('domain', ['not', 'a', 'map'], '#2', None, 'record must be a mapping'),
        ]
        for kind, record, number, path, text in cases:
            with self.subTest(kind=kind, record=record):
                reason = self.blocked(self.project(kind, [record]))
                self.assertIn(f'Invalid {kind} record {number}', reason)
                if path:
                    self.assertIn(f'(path: {path})', reason)
                else:
                    self.assertNotIn('(path:', reason)
                self.assertIn(f'docs/{"domain" if kind == "domain" else "lessons"}/index.yaml', reason.replace('\\', '/'))
                self.assertIn(text, reason)

    def test_position_counts_records_of_the_list(self):
        reason = self.blocked(self.project('lesson', [{'path': 'a.md', 'title': 'Again'}, {'path': 'c.md'}]))
        self.assertIn('Invalid lesson record #3 (path: c.md)', reason)
        self.assertIn('field title must be a string', reason)

    def test_path_is_cut_to_120_characters_and_other_values_are_not_shown(self):
        long_path = 'p' * 130
        reason = self.blocked(self.project('lesson', [{'path': long_path, 'title': ['SECRET-TITLE'], 'tags': ['SECRET-TAG']}]))
        self.assertIn('(path: ' + 'p' * 120 + ')', reason)
        self.assertNotIn('p' * 121, reason)
        self.assertNotIn('SECRET', reason)


class LayerIndexTest(RecordCase):
    def test_merged_layers_number_the_record_in_the_merged_list(self):
        core = {'workflow/lessons/index.yaml': yaml_text({'version': 1, 'lessons': [
                    {'path': 'a.md', 'title': 'A'}, {'path': 'b.md', 'title': 'B'}]}),
                'workflow/lessons/a.md': 'x\n', 'workflow/lessons/b.md': 'x\n',
                'instructions/_base.md': '# Core base\n<!-- SKILLSYNC:BASE-END -->\n', 'instructions/proj.md': '# P\n'}
        org = {'workflow/lessons/index.d/org.yaml': yaml_text({'lessons': [{'path': 'c.md', 'title': 7}]})}
        self.layers(org=True, org_files=org, core_kwargs={}, )
        # `layers` builds core from CORE_FILES; add the lessons of the core layer to its directory
        for rel, text in core.items():
            write(descend(self.layer_paths['core'], rel), text)
        project = self.new_project('merged', skills=['beta'])
        reason = self.blocked(project)
        self.assertIn('Invalid lesson record #3 (path: c.md)', reason)
        self.assertIn('field title must be a string', reason)
        self.assertIn('org.yaml', reason)


if __name__ == '__main__':
    unittest.main()
