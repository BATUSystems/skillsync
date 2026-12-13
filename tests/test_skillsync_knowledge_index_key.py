"""`doctor` and `route`: a knowledge index with the list key of the other kind (CORE-2810-LESSONKEY).

Contract (plan `2026-12-13-core-2810-lessonkey`):
- a lessons index (`docs/lessons/index.yaml`) lists its records under `lessons:`, a domain index under `entries:`; the format is unchanged
  and the other key is never read;
- the other key present (`entries:` in a lessons index, `lessons:` in a domain index), with or without the right one: `doctor` reports an
  `error` on the index file naming the expected and the found key (status `FAIL`, exit 1) and no "without an entry in index.yaml"
  warning for that directory;
- `route` stays exit 0, routes only the records under the right key and adds `warnings` (one text per such index, the index path relative
  to the project and both keys); without a problem the report has no `warnings` field."""
import sys
import unittest
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from tests.test_skillsync_doctor_knowledge import DOMAIN, HEAD, LESSONS, UNLISTED, KnowledgeDoctorCase  # noqa: E402

TAGGED = '---\ntags: [x]\n---\nbody\n'


class IndexKeyCase(KnowledgeDoctorCase):
    def write_index(self, directory, data):
        self.put(f'{directory}/index.yaml', yaml.safe_dump({'version': 1, **data}, sort_keys=False))

    def record(self, directory, name):
        self.put(f'{directory}/{name}', TAGGED)
        return {'path': name, 'title': f'T {name}', 'tags': ['x']}

    def key_errors(self, report, directory):
        index = f'{directory}/index.yaml'
        return [item for item in report['findings']
                if item['level'] == 'error' and Path(item['path']).as_posix().endswith(index)]

    def unlisted(self, report, directory):
        return [item for item in report['findings']
                if UNLISTED in item['reason'] and Path(item['path']).as_posix().endswith(directory)]

    def assert_key_error(self, report, directory, expected, found):
        self.assertEqual(report['status'], 'FAIL', report['findings'])
        errors = self.key_errors(report, directory)
        self.assertEqual(len(errors), 1, report['findings'])
        self.assertIn(f'`{expected}:`', errors[0]['reason'])
        self.assertIn(f'`{found}:`', errors[0]['reason'])
        self.assertEqual(self.unlisted(report, directory), [], report['findings'])

    def assert_route_warning(self, route, directory, expected, found):
        warnings = route.get('warnings')
        self.assertIsInstance(warnings, list, route)
        self.assertEqual(len(warnings), 1, warnings)
        self.assertIn(f'{directory.split("/", 1)[1]}/index.yaml', warnings[0])
        self.assertIn(f'`{expected}:`', warnings[0])
        self.assertIn(f'`{found}:`', warnings[0])


class LessonsIndexWithEntries(IndexKeyCase):
    def setUp(self):
        super().setUp()
        self.write_index(LESSONS, {'entries': [self.record(LESSONS, 'trap.md')]})

    def test_doctor_reports_an_error_with_the_expected_key_instead_of_unlisted_files(self):
        report = self.report('doctor', code=1)
        self.assert_key_error(report, LESSONS, 'lessons', 'entries')

    def test_route_warns_and_routes_nothing_from_that_index(self):
        route = self.report('route', '--topic', 'x')
        self.assertEqual(route['lessons'], [])
        self.assert_route_warning(route, LESSONS, 'lessons', 'entries')


class DomainIndexWithLessons(IndexKeyCase):
    def setUp(self):
        super().setUp()
        self.write_index(DOMAIN, {'lessons': [self.record(DOMAIN, 'rule.md')]})

    def test_doctor_reports_an_error_with_the_expected_key_instead_of_unlisted_files(self):
        report = self.report('doctor', code=1)
        self.assert_key_error(report, DOMAIN, 'entries', 'lessons')

    def test_route_warns_and_routes_nothing_from_that_index(self):
        route = self.report('route', '--topic', 'x')
        self.assertEqual(route['domain'], [])
        self.assert_route_warning(route, DOMAIN, 'entries', 'lessons')


class BothKeys(IndexKeyCase):
    def setUp(self):
        super().setUp()
        self.write_index(LESSONS, {'lessons': [self.record(LESSONS, 'kept.md')], 'entries': [self.record(LESSONS, 'other.md')]})

    def test_doctor_reports_the_other_key_although_the_right_one_is_there(self):
        report = self.report('doctor', code=1)
        self.assert_key_error(report, LESSONS, 'lessons', 'entries')

    def test_route_reads_only_the_right_key_and_warns(self):
        route = self.report('route', '--topic', 'x')
        self.assertEqual([Path(item['path']).name for item in route['lessons']], ['kept.md'])
        self.assert_route_warning(route, LESSONS, 'lessons', 'entries')


class RightKeys(IndexKeyCase):
    def setUp(self):
        super().setUp()
        self.lessons(('trap.md', TAGGED, {'tags': ['x']}))
        self.domain(('rule.md', TAGGED, {'tags': ['x']}))

    def test_doctor_has_no_key_error(self):
        report = self.doctor()
        self.assertEqual(self.key_errors(report, LESSONS) + self.key_errors(report, DOMAIN), [])

    def test_route_routes_both_records_without_warnings(self):
        route = self.report('route', '--topic', 'x')
        self.assertEqual([Path(item['path']).name for item in route['lessons']], ['trap.md'])
        self.assertEqual([Path(item['path']).name for item in route['domain']], ['rule.md'])
        self.assertNotIn('warnings', route)

    def test_an_unlisted_file_is_still_reported(self):
        self.put(f'{LESSONS}/loose.md', HEAD + 'x\n')
        report = self.doctor()
        self.assertEqual(len(self.unlisted(report, LESSONS)), 1, report['findings'])


if __name__ == '__main__':
    unittest.main()
