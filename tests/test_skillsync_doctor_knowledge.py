"""`doctor`: knowledge checks (CORE-2500-KNOWPRUNE, P2: K1 for `doctor`, K3, K5, K6, K7, K9).

Contract (spec `docs/specs/2026-12-03-core-2500-knowprune.md`, "Kontrakty"):
- a routed record (domain and project lessons) over 12288 B and a bootstrap sum over 24576 B warn; sizes are counted after CRLF -> LF,
  as in `route`; the manifest changes the limits and adds `exceptions: [{path, bytes, reason}]`;
- an exception without a reason, pointing outside the knowledge directories, to a non-record, or no longer needed warns;
- a `.md` file of a knowledge directory without an index entry (subdirectories included, `README.md` not) warns;
- frontmatter `paths` different from the index (order aside) warns;
- a project lesson with `retired: true` or `superseded_by` warns, a `superseded_by` to a missing file warns separately;
- only warnings: one per kind and knowledge directory with the count and at most 5 items; full lists in the report field `knowledge`
  (always present); `status` and the exit code do not change; messages quote no record content and no configured value.
Every file is written with `write_bytes`, so the sizes are the same on Linux, macOS and Windows. Reported paths are compared in their
exact form: relative to the project root with `/`.
Further (K5, K9): a `moved_to` stub is not unlisted, a file name that is not UTF-8 does not break the report, `reason: null`
is a missing reason, another letter case of a directory follows the file system, symlinked directories and broken links. Tests
of what a host may not be able to create (links, such names, a case-insensitive file system) mock the file system calls."""
import errno
import json
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from tests import tmp_paths  # noqa: E402
from tests.test_skillsync_workflow import WorkflowFixture  # noqa: E402
from layers_helpers import IS_WINDOWS, OS_CAN_SYMLINK  # noqa: E402
from skillsync_workflow import knowledge_budget, knowledge_checks  # noqa: E402
from tmp_paths import descend  # noqa: E402

OVER = 'over the size budget'
BOOTSTRAP = 'Bootstrap domain records total'
UNLISTED = 'without an entry in index.yaml'
FRONTMATTER = 'different from index.yaml'
RETIRED = 'are still routed'
MISSING_TARGET = 'pointing to a missing file'
DEAD = 'matching no file'
NO_REASON = 'without a reason'
OUTSIDE = 'pointing outside the knowledge directories'
NOT_RECORD = 'not pointing to an indexed record'
UNNEEDED = 'no longer needed'
EXCEPTION_PROBLEMS = (NO_REASON, OUTSIDE, NOT_RECORD, UNNEEDED)
ALL_KINDS = (OVER, BOOTSTRAP, UNLISTED, FRONTMATTER, RETIRED, MISSING_TARGET, *EXCEPTION_PROBLEMS, 'workflow.knowledge.budgets')
# lists of the report (`dead_globs`, `unresolved_globs`: test_skillsync_doctor_globs)
LISTS = ('oversized', 'unlisted', 'frontmatter_paths', 'retired', 'journal')

DOMAIN = 'project/docs/domain'
LESSONS = 'project/docs/lessons'
HEAD = '---\ntags: [x]\n---\n'


def body(size, head=HEAD):
    """Record content of exactly `size` bytes with valid frontmatter."""
    assert size >= len(head.encode('utf-8'))
    return head + 'x' * (size - len(head.encode('utf-8')))


def paths_head(paths):
    return '---\n' + yaml.safe_dump({'tags': ['x'], 'paths': paths}) + '---\n'


class KnowledgeDoctorCase(WorkflowFixture):
    def setUp(self):
        super().setUp()
        # the code resolves the project directory; compare against the same form (macOS /var, Windows 8.3 temp names)
        self.base = self.base.resolve()
        self.root = self.base / 'project'
        self.index(DOMAIN, 'domain', [])
        self.index(LESSONS, 'lessons', [])

    def put(self, relative, content):
        """A file below the fixture directory (the project is `project/`), exact bytes."""
        path = descend(self.base, relative)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode('utf-8'))
        return path

    def index(self, directory, kind, records):
        """`records`: `(name, content | None, extra index fields)`; writes the files and `index.yaml`."""
        listed = []
        for name, content, fields in records:
            if content is not None:
                self.put(f'{directory}/{name}', content)
            listed.append({'path': name, 'title': f'T {name}', **fields})
        key = 'entries' if kind == 'domain' else 'lessons'
        self.put(f'{directory}/index.yaml', yaml.safe_dump({'version': 1, key: listed}, sort_keys=False))

    def domain(self, *records):
        self.index(DOMAIN, 'domain', records)

    def lessons(self, *records):
        self.index(LESSONS, 'lessons', records)

    def isolate_git(self):
        """No `GIT_*` of the caller, no user or system git configuration, no repository above the fixture."""
        config = self.put('gitconfig-global', '')
        environ = mock.patch.dict(os.environ, {'GIT_CONFIG_GLOBAL': str(config), 'GIT_CONFIG_NOSYSTEM': '1',
                                               'GIT_CEILING_DIRECTORIES': str(self.base.parent),
                                               'XDG_CONFIG_HOME': str(self.base / 'xdg-config')})
        environ.start()
        self.addCleanup(environ.stop)
        for name in ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE', 'GIT_COMMON_DIR', 'GIT_OBJECT_DIRECTORY'):
            os.environ.pop(name, None)   # `environ.stop` restores them

    def git(self, directory, *args):
        """`git` in a directory below the fixture (`''` = the fixture itself)."""
        where = descend(self.base, directory) if directory else self.base
        subprocess.run(['git', '-C', str(where), *args], check=True, capture_output=True, timeout=60)

    def repository(self, directory, *files):
        """A repository in `directory` with `files` and everything already there added to its index (no commit is needed)."""
        for name in files:
            self.put(f'{directory}/{name}', 'x')
        descend(self.base, directory).mkdir(parents=True, exist_ok=True)
        self.git(directory, 'init', '-q')
        self.git(directory, 'add', '-A')

    def knowledge_setting(self, **settings):
        self.manifest['workflow']['knowledge'] = settings
        self.save()

    def budgets(self, value):
        self.manifest['workflow'].setdefault('knowledge', {})['budgets'] = value
        self.save()

    def exceptions(self, *items, **keys):
        self.budgets({**keys, 'exceptions': [dict(zip(('path', 'bytes', 'reason'), item)) for item in items]})

    def doctor(self, code=0):
        report = self.report('doctor', code=code)
        self.assertEqual(report['status'], 'PASS' if code == 0 else 'FAIL', report['findings'])
        return report

    @staticmethod
    def found(report, needle):
        return [f for f in report['findings'] if needle in f['reason'] or needle == f['path']]

    def one(self, report, needle):
        matching = self.found(report, needle)
        self.assertEqual(len(matching), 1, (needle, report['findings']))
        self.assertEqual(matching[0]['level'], 'warning')
        return matching[0]

    def none(self, report, *needles):
        for needle in needles:
            self.assertEqual(self.found(report, needle), [], needle)

    @staticmethod
    def listed(report, key):
        return [item['path'] for item in report['knowledge'][key]]

    @staticmethod
    def oversized(report):
        return {item['path']: (item['scope'], item['bytes'], item['limit']) for item in report['knowledge']['oversized']}


class CleanProjectTests(KnowledgeDoctorCase):
    def test_report_without_records_has_empty_lists(self):
        report = self.doctor()
        self.assertEqual(set(report), {'status', 'findings', 'budgets', 'knowledge'})
        for key in LISTS:
            self.assertEqual(report['knowledge'].get(key), [], key)
        self.assertTrue(all(value == [] for value in report['knowledge'].values()), report['knowledge'])
        self.none(report, *ALL_KINDS)

    def test_project_within_every_rule_has_no_new_finding(self):
        before = self.doctor()
        self.domain(('boot.md', body(12288), {'load': 'bootstrap'}), ('boot2.md', body(12288), {'load': 'bootstrap'}),
                    ('sub/topic.md', body(100, paths_head(['src/**', 'lib/**'])), {'paths': ['lib/**', 'src/**']}))
        self.lessons(('l.md', body(12288), {'paths': ['src/**']}), ('kept.md', body(50), {'retired': False}))
        self.put(f'{DOMAIN}/README.md', 'readme')
        self.put('project/docs/archive/domain/old.md', body(20000, paths_head(['gone/**'])))
        self.isolate_git()
        self.repository('project', 'src/a.py', 'lib/b.py')   # the files of the globs (CORE-2500-KNOWPRUNE, P3)
        after = self.doctor()
        self.assertEqual(after['findings'], before['findings'])
        self.assertEqual(after['knowledge'], before['knowledge'])


class RecordSizeTests(KnowledgeDoctorCase):
    def test_boundary_for_domain_records_and_project_lessons(self):
        self.domain(('fits.md', body(12288), {}), ('big.md', body(12289), {}))
        self.lessons(('fits.md', body(12288), {}), ('long.md', body(13000), {}))
        report = self.doctor()
        self.assertEqual(self.oversized(report), {'docs/domain/big.md': ('record', 12289, 12288),
                                                  'docs/lessons/long.md': ('record', 13000, 12288)})
        found = self.found(report, OVER)
        self.assertEqual(sorted(f['path'].rsplit('/', 1)[-1] for f in found), ['domain', 'lessons'])
        for finding in found:
            self.assertEqual(finding['level'], 'warning')
            self.assertNotIn('fits.md', finding['reason'])
        self.none(report, BOOTSTRAP)

    def test_layer_lessons_are_not_measured_or_checked(self):
        """Positive control: the project lesson with the same defects is reported; the layer lesson stays silent."""
        head = paths_head(['a/**'])
        extra = {'paths': ['b/**'], 'retired': True, 'superseded_by': 'nowhere.md'}
        layer = self.library / 'workflow' / 'lessons'
        layer.mkdir(parents=True)
        (layer / 'layer.md').write_bytes(body(30000, head).encode('utf-8'))
        (layer / 'unlisted-layer.md').write_bytes(b'x')
        (layer / 'index.yaml').write_bytes(yaml.safe_dump(
            {'version': 1, 'lessons': [{'path': 'layer.md', 'title': 'Layer', 'tags': ['x'], **extra}]}).encode('utf-8'))
        self.lessons(('own.md', body(30000, head), extra))
        routed = self.report('route', '--topics', 'x')
        self.assertIn('layer.md', [Path(item['path']).name for item in routed['lessons'] + routed['lessons_omitted']])
        report = self.doctor()
        for key in ('oversized', 'frontmatter_paths', 'retired'):
            self.assertEqual(self.listed(report, key), ['docs/lessons/own.md'], key)
        self.assertEqual(self.listed(report, 'unlisted'), [])
        self.assertFalse(any('layer.md' in f['reason'] or 'unlisted-layer' in f['reason'] for f in report['findings']), report['findings'])

    def test_crlf_counts_like_lf_with_the_measure_of_route(self):
        text = HEAD + 'line\n' * 2000          # LF: 10018 B, CRLF: 12021 B
        lf = text.encode('utf-8')
        crlf = lf.replace(b'\n', b'\r\n')
        self.assertGreater(len(crlf), len(lf) + 1000)
        self.budgets({'record_bytes': len(lf)})
        self.domain(('crlf.md', crlf, {'tags': ['x']}))
        self.lessons(('crlf.md', crlf, {'tags': ['x']}))
        self.assertEqual(self.oversized(self.doctor()), {})
        self.budgets({'record_bytes': len(lf) - 1})
        report = self.doctor()
        self.assertEqual(self.oversized(report), {'docs/domain/crlf.md': ('record', len(lf), len(lf) - 1),
                                                  'docs/lessons/crlf.md': ('record', len(lf), len(lf) - 1)})
        routed = self.report('route', '--topics', 'x')
        self.assertEqual([routed['domain'][0]['bytes'], routed['lessons'][0]['bytes']],
                         [item['bytes'] for item in report['knowledge']['oversized']])

    def test_manifest_changes_the_record_limit_and_zero_disables_it(self):
        self.domain(('a.md', body(200), {}), ('b.md', body(20000), {}))
        self.budgets({'record_bytes': 100})
        self.assertEqual(self.oversized(self.doctor()), {'docs/domain/a.md': ('record', 200, 100),
                                                         'docs/domain/b.md': ('record', 20000, 100)})
        self.budgets({'record_bytes': 30000})
        report = self.doctor()
        self.assertEqual(self.oversized(report), {})
        self.none(report, OVER)
        self.budgets({'record_bytes': 0})
        report = self.doctor()
        self.assertEqual(self.oversized(report), {})
        self.none(report, OVER, 'workflow.knowledge.budgets')


class BootstrapTests(KnowledgeDoctorCase):
    def boot(self, *sizes):
        self.domain(*[(f'b{n}.md', body(size), {'load': 'bootstrap'}) for n, size in enumerate(sizes)],
                    ('plain.md', body(9000), {}))

    def bootstrap_entries(self, report):
        return [item for item in report['knowledge']['oversized'] if item['scope'] == 'bootstrap']

    def test_default_limit_boundary(self):
        self.boot(12288, 12288)
        report = self.doctor()
        self.none(report, BOOTSTRAP)
        self.assertEqual(self.bootstrap_entries(report), [])
        self.boot(12288, 12288, 100)
        report = self.doctor()
        self.assertIn('24676', self.one(report, BOOTSTRAP)['reason'])
        self.assertEqual([(item['bytes'], item['limit']) for item in self.bootstrap_entries(report)], [(24676, 24576)])
        self.none(report, OVER)

    def test_manifest_limit_and_zero(self):
        self.boot(300, 300)
        self.budgets({'bootstrap_bytes': 599})
        report = self.doctor()
        self.one(report, BOOTSTRAP)
        self.assertEqual([(item['bytes'], item['limit']) for item in self.bootstrap_entries(report)], [(600, 599)])
        for limit in (600, 0):
            with self.subTest(limit=limit):
                self.budgets({'bootstrap_bytes': limit})
                report = self.doctor()
                self.none(report, BOOTSTRAP)
                self.assertEqual(self.bootstrap_entries(report), [])

    def test_crlf_bootstrap_is_counted_like_route(self):
        text = (HEAD + 'line\n' * 100).encode('utf-8')
        self.domain(('b.md', text.replace(b'\n', b'\r\n'), {'load': 'bootstrap'}))
        self.budgets({'bootstrap_bytes': len(text)})
        self.none(self.doctor(), BOOTSTRAP)
        self.budgets({'bootstrap_bytes': len(text) - 1})
        report = self.doctor()
        self.one(report, BOOTSTRAP)
        self.assertEqual([item['bytes'] for item in self.bootstrap_entries(report)], [len(text)])
        self.assertEqual(self.report('route')['size']['bootstrap'], len(text))


class ExceptionTests(KnowledgeDoctorCase):
    def setUp(self):
        super().setUp()
        self.domain(('big.md', body(500), {}), ('small.md', body(50), {}))
        self.put(f'{DOMAIN}/stray.md', 'x' * 500)

    def only(self, report, problem):
        """Exactly the one exception problem `problem`."""
        finding = self.one(report, problem)
        self.none(report, *(other for other in EXCEPTION_PROBLEMS if other != problem))
        return finding

    def test_valid_exception_silences_the_record(self):
        self.budgets({'record_bytes': 100})
        self.assertEqual(self.listed(self.doctor(), 'oversized'), ['docs/domain/big.md'])
        self.exceptions(('docs/domain/big.md', 500, 'generated table'), record_bytes=100)
        report = self.doctor()
        self.assertEqual(self.listed(report, 'oversized'), [])
        self.none(report, OVER, 'workflow.knowledge.budgets', *EXCEPTION_PROBLEMS)

    def test_record_over_its_own_limit_still_warns_with_that_limit(self):
        self.exceptions(('docs/domain/big.md', 499, 'generated table'), record_bytes=100)
        report = self.doctor()
        self.assertEqual(self.oversized(report), {'docs/domain/big.md': ('record', 500, 499)})
        self.one(report, OVER)
        self.none(report, *EXCEPTION_PROBLEMS)

    def test_missing_or_blank_reason(self):
        for item in (('docs/domain/big.md', 600), ('docs/domain/big.md', 600, ''), ('docs/domain/big.md', 600, '  ')):
            with self.subTest(item=item):
                self.exceptions(item, record_bytes=100)
                self.only(self.doctor(), NO_REASON)

    def test_reason_without_a_value_is_a_missing_reason_and_the_limit_applies(self):
        self.exceptions(('docs/domain/big.md', 600, None), record_bytes=100)
        report = self.doctor()
        self.only(report, NO_REASON)
        self.assertEqual(self.listed(report, 'oversized'), [])
        self.exceptions(('docs/domain/big.md', 499, None), record_bytes=100)
        report = self.doctor()
        self.assertEqual(self.oversized(report), {'docs/domain/big.md': ('record', 500, 499)})
        self.one(report, NO_REASON)

    def test_path_outside_the_knowledge_directories(self):
        self.put('project/notes/n.md', 'x' * 500)
        self.put('project/docs/archive/domain/old.md', 'x' * 500)
        self.put('outside.md', 'x' * 500)
        absolute = (self.root / 'docs' / 'domain' / 'big.md').as_posix()
        for path in ('notes/n.md', 'docs/archive/domain/old.md', 'docs/domain/../../notes/n.md', '../outside.md', absolute,
                     '/etc/hosts', 'C:/docs/domain/big.md', 'docs\\domain\\big.md'):
            with self.subTest(path=path):
                self.exceptions((path, 600, 'why'), record_bytes=1000)
                self.only(self.doctor(), OUTSIDE)

    def test_dots_leading_back_into_a_knowledge_directory_are_allowed(self):
        self.exceptions(('docs/lessons/../domain/big.md', 600, 'why'), record_bytes=100)
        report = self.doctor()
        self.assertEqual(self.listed(report, 'oversized'), [])
        self.none(report, *EXCEPTION_PROBLEMS)

    def test_path_that_is_not_an_indexed_record(self):
        for path in ('docs/domain/stray.md', 'docs/domain/none.md', 'docs/domain/index.yaml', 'docs/domain'):
            with self.subTest(path=path):
                self.exceptions((path, 600, 'why'), record_bytes=1000)
                self.only(self.doctor(), NOT_RECORD)

    def test_unusable_path_warns_and_does_not_break_doctor(self):
        """A NUL or an overlong name: which of the two problems it is depends on the system and the Python version."""
        for path in ('docs/domain/a\x00b.md', 'docs/domain/' + 'n' * 400 + '.md'):
            with self.subTest(path=path[:60]):
                self.exceptions((path, 600, 'why'), record_bytes=1000)
                report = self.doctor()
                self.assertEqual(len(self.found(report, OUTSIDE) + self.found(report, NOT_RECORD)), 1, report['findings'])
                self.none(report, NO_REASON, UNNEEDED)

    def test_exception_no_longer_needed(self):
        self.exceptions(('docs/domain/small.md', 600, 'why'), record_bytes=100)
        self.only(self.doctor(), UNNEEDED)
        self.exceptions(('docs/domain/big.md', 600, 'why'), record_bytes=500)   # fits the record limit exactly
        self.only(self.doctor(), UNNEEDED)
        self.exceptions(('docs/domain/big.md', 600, 'why'), record_bytes=499)   # still needed
        report = self.doctor()
        self.none(report, *EXCEPTION_PROBLEMS)
        self.assertEqual(self.listed(report, 'oversized'), [])

    def test_an_exception_only_raises_the_limit(self):
        self.exceptions(('docs/domain/big.md', 100, 'why'), record_bytes=600)   # lower than the record limit
        report = self.doctor()
        self.assertEqual(self.oversized(report), {})
        self.only(report, UNNEEDED)
        self.exceptions(('docs/domain/big.md', 100, 'why'), record_bytes=400)   # lower, and the record is over the record limit
        report = self.doctor()
        self.assertEqual(self.oversized(report), {'docs/domain/big.md': ('record', 500, 400)})
        self.none(report, *EXCEPTION_PROBLEMS)
        self.exceptions(('docs/domain/big.md', 499, 'why'), record_bytes=400)   # higher
        self.assertEqual(self.oversized(self.doctor()), {'docs/domain/big.md': ('record', 500, 499)})

    def test_the_limit_of_an_exception_works_with_the_record_limit_disabled(self):
        for limit in (499, 0):
            with self.subTest(limit=limit):
                self.exceptions(('docs/domain/big.md', limit, 'why'), record_bytes=0)
                report = self.doctor()
                self.assertEqual(self.oversized(report), {'docs/domain/big.md': ('record', 500, limit)})
                self.none(report, *EXCEPTION_PROBLEMS)
        self.exceptions(('docs/domain/big.md', 500, 'why'), record_bytes=0)
        report = self.doctor()
        self.assertEqual(self.oversized(report), {})
        self.only(report, UNNEEDED)

    def test_exception_into_a_sibling_knowledge_directory(self):
        self.index('repo-a/docs/domain', 'domain', [('far.md', body(500), {})])
        self.knowledge_setting(domain=['docs/domain', '../repo-a/docs/domain'], budgets={'record_bytes': 100, 'exceptions': [
            {'path': 'docs/domain/big.md', 'bytes': 600, 'reason': 'why'}]})
        report = self.doctor()
        self.assertEqual(self.oversized(report), {'../repo-a/docs/domain/far.md': ('record', 500, 100)})
        self.manifest['workflow']['knowledge']['budgets']['exceptions'].append(
            {'path': '../repo-a/docs/domain/far.md', 'bytes': 600, 'reason': 'why'})
        self.save()
        report = self.doctor()
        self.assertEqual(self.oversized(report), {})
        self.none(report, *EXCEPTION_PROBLEMS)


class BudgetTypeTests(KnowledgeDoctorCase):
    def setUp(self):
        super().setUp()
        self.domain(('big.md', body(13000), {}), ('boot.md', body(12000), {'load': 'bootstrap'}))

    def budget_warnings(self, report):
        found = [f for f in report['findings'] if f['path'] == 'workflow.knowledge.budgets']
        self.assertTrue(all(f['level'] == 'warning' for f in found), found)
        return found

    def check(self, value, count):
        self.budgets(value)
        report = self.doctor()
        self.assertEqual(len(self.budget_warnings(report)), count, (value, report['findings']))
        # the default record limit stays in force
        self.assertEqual(self.oversized(report), {'docs/domain/big.md': ('record', 13000, 12288)})
        return report

    def test_valid_and_null_budgets_give_no_warning(self):
        for value in (None, {}, {'record_bytes': None, 'exceptions': None}):
            with self.subTest(value=value):
                self.check(value, 0)

    def test_wrong_type_of_the_whole_budgets(self):
        for value in ('12', 7, [1], True):
            with self.subTest(value=value):
                self.check(value, 1)

    def test_wrong_type_of_a_key_or_of_an_exception(self):
        for value in ({'record_bytes': '9'}, {'record_bytes': True}, {'record_bytes': -1}, {'bootstrap_bytes': 1.5},
                      {'exceptions': 'x'}, {'exceptions': ['x']}, {'exceptions': [{'path': 'docs/domain/big.md', 'reason': 'r'}]},
                      {'exceptions': [{'path': 'docs/domain/big.md', 'bytes': True, 'reason': 'r'}]}):
            with self.subTest(value=value):
                self.check(value, 1)


class MessagePrivacyTests(KnowledgeDoctorCase):
    def test_messages_quote_no_record_content_and_no_configured_value(self):
        secret = 'SENTINEL' + '-VALUE'
        head = '---\ntags: [x]\npaths: [' + secret + '-fm]\n---\n' + secret + '-body\n'
        self.domain(('a.md', body(300, head), {'load': 'bootstrap', 'paths': [secret + '-index']}))
        self.lessons(('l.md', body(300, head), {'retired': True, 'superseded_by': secret + '-successor.md'}))
        self.put(f'{DOMAIN}/stray.md', secret + '-stray')
        self.budgets({'record_bytes': 100, 'bootstrap_bytes': 100, 'tag_lessons': secret + '-key', 'exceptions': [
            {'path': secret + '-outside/x.md', 'bytes': 1, 'reason': secret + '-reason'},
            {'path': 'docs/domain/' + secret + '-none.md', 'bytes': 1, 'reason': ''},
            {'path': secret + '-broken', 'bytes': secret + '-bytes'}]})
        self.isolate_git()
        self.repository('project')   # with git the dead glob path runs too
        report = self.doctor()
        # control: every kind of warning was produced
        for needle in (OVER, BOOTSTRAP, UNLISTED, FRONTMATTER, RETIRED, MISSING_TARGET, NO_REASON, OUTSIDE, NOT_RECORD, DEAD):
            self.assertTrue(self.found(report, needle), (needle, report['findings']))
        # a dead glob of an index is the one configured value that is named: in its own warning and list only
        glob = secret + '-index'
        self.assertEqual([item['glob'] for item in report['knowledge']['dead_globs']], [glob])
        self.assertIn(glob, self.one(report, DEAD)['reason'])
        text = '\n'.join(f['path'] + ' ' + (f['reason'].replace(glob, '') if DEAD in f['reason'] else f['reason'])
                         for f in report['findings'])
        self.assertNotIn(secret, text)
        self.assertNotIn(secret, str({key: value for key, value in report['knowledge'].items() if key != 'dead_globs'}))


class InProcessCase(KnowledgeDoctorCase):
    """`check_knowledge` called in the test process, so the file system calls can be mocked."""

    def check(self, *lessons):
        """`lessons`: `(name, extra index fields)` of project lessons already written to disk."""
        directories = [('domain', self.root / 'docs' / 'domain'), ('lessons', self.root / 'docs' / 'lessons')]
        index = str(self.root / 'docs' / 'lessons' / 'index.yaml')
        records = [('lessons', {'path': str(tmp_paths.child(self.root / 'docs' / 'lessons', name)), 'index': index, **fields})
                   for name, fields in lessons]
        return knowledge_checks.check_knowledge(self.root, directories, records, *knowledge_budget.read_budgets({}))


class MovedStubTests(KnowledgeDoctorCase):
    @staticmethod
    def stub(target):
        return '---\n' + yaml.safe_dump({'moved_to': target}) + '---\nmoved\n'

    def test_stub_pointing_to_an_existing_file_is_not_unlisted(self):
        self.domain(('new.md', body(50), {}))
        self.put('project/docs/archive/domain/old.md', body(50))
        for name, target in (('from-root.md', 'docs/domain/new.md'), ('from-dir.md', 'new.md'),
                             ('sub/up.md', '../new.md'), ('to-archive.md', 'docs/archive/domain/old.md'),
                             ('to-archive-dir.md', '../archive/domain/old.md')):
            self.put(f'{DOMAIN}/{name}', self.stub(target))
        self.put(f'{LESSONS}/crlf.md', self.stub('docs/domain/new.md').replace('\n', '\r\n'))
        report = self.doctor()
        self.assertEqual(self.listed(report, 'unlisted'), [])
        self.none(report, UNLISTED)

    def test_stub_of_a_sibling_directory_counts_from_the_directory_with_docs(self):
        self.index('repo-a/docs/domain', 'domain', [('new.md', body(50), {})])
        self.put('repo-a/docs/domain/stub.md', self.stub('docs/domain/new.md'))
        self.knowledge_setting(domain=['docs/domain', '../repo-a/docs/domain'])
        self.assertEqual(self.listed(self.doctor(), 'unlisted'), [])

    def test_unusable_stub_stays_unlisted(self):
        """The files outside the knowledge directories exist, so only the containment keeps their stubs unlisted."""
        self.domain(('new.md', body(50), {}))
        self.put('project/notes.md', body(50))
        self.put('outside.md', body(50))
        absolute = (self.root / 'docs' / 'domain' / 'new.md').as_posix()
        cases = ['docs/domain/none.md', 'notes.md', '../../notes.md', 'docs/archive/../../notes.md', '../outside.md',
                 absolute, 'docs\\domain\\new.md', 'a\x00b', 'n' * 400, 'docs/domain', '', 5, ['new.md'], None]
        contents = {f's{n}.md': self.stub(target) for n, target in enumerate(cases)}
        contents['self.md'] = self.stub('self.md')
        contents['broken-yaml.md'] = '---\nmoved_to: [new.md\n---\n'
        contents['not-utf8.md'] = b'---\nmoved_to: new.md\n---\n\xff\xfe'
        contents['no-frontmatter.md'] = 'moved_to: new.md\n'
        for name, content in contents.items():
            self.put(f'{DOMAIN}/{name}', content)
        self.assertEqual(sorted(self.listed(self.doctor(), 'unlisted')), sorted(f'docs/domain/{name}' for name in contents))


class UnprintableNameTests(InProcessCase):
    def test_name_that_is_not_utf8_is_escaped(self):
        """The name is injected into `os.walk`: not every file system can hold it."""
        fake = 'bad\udcff.md'
        real_walk, real_identity, real_is_file = os.walk, knowledge_checks._identity, knowledge_checks._is_file
        lessons = self.root / 'docs' / 'lessons'

        def walk(top, *args, **kwargs):
            for base, folders, files in real_walk(top, *args, **kwargs):
                yield base, folders, files + ([fake] if Path(base) == lessons else [])

        with mock.patch.object(knowledge_checks.os, 'walk', walk), \
                mock.patch.object(knowledge_checks, '_identity',
                                  lambda path: (-1, -1) if Path(path).name == fake else real_identity(path)), \
                mock.patch.object(knowledge_checks, '_is_file',
                                  lambda path: Path(path).name == fake or real_is_file(path)):
            findings, knowledge = self.check()
        self.assertEqual(knowledge['unlisted'], [{'path': 'docs/lessons/bad\\udcff.md'}])
        self.assertTrue(any('bad\\udcff.md' in reason for _level, _path, reason in findings), findings)
        json.dumps([knowledge, [[str(item) for item in finding] for finding in findings]], ensure_ascii=False).encode('utf-8')


class LongNameTests(InProcessCase):
    def test_a_name_in_a_message_is_one_bounded_printable_line(self):
        """The name is injected into `os.walk`: not every file system can hold it."""
        fake = 'a\nb\x1b[31m\rc' + 'n' * 300 + '.md'
        real_walk, real_identity, real_is_file = os.walk, knowledge_checks._identity, knowledge_checks._is_file
        lessons = self.root / 'docs' / 'lessons'

        def walk(top, *args, **kwargs):
            for base, folders, files in real_walk(top, *args, **kwargs):
                yield base, folders, files + ([fake] if Path(base) == lessons else [])

        with mock.patch.object(knowledge_checks.os, 'walk', walk), \
                mock.patch.object(knowledge_checks, '_identity',
                                  lambda path: (-1, -1) if Path(path).name == fake else real_identity(path)), \
                mock.patch.object(knowledge_checks, '_is_file',
                                  lambda path: Path(path).name == fake or real_is_file(path)):
            findings, _knowledge = self.check()
        [reason] = [reason for _level, _path, reason in findings if UNLISTED in reason]
        self.assertTrue(reason.isprintable(), repr(reason))
        self.assertIn('a?b?[31m?cnnn', reason)
        self.assertIn('...', reason)
        self.assertNotIn('n' * 121, reason)


class LetterCaseTests(InProcessCase):
    def setUp(self):
        super().setUp()
        self.domain(('big.md', body(500), {}))
        self.put('project/docs/archive/lessons/old.md', body(50))
        self.lessons(('new.md', body(50), {}),
                     ('a.md', body(50), {'superseded_by': '../Lessons/new.md'}),
                     ('b.md', body(50), {'superseded_by': 'docs/Archive/lessons/old.md'}))

    def test_other_case_follows_the_file_system(self):
        self.exceptions(('Docs/Domain/big.md', 600, 'why'), record_bytes=100)
        report = self.doctor()
        flags = {item['path']: item['missing_target'] for item in report['knowledge']['retired']}
        self.assertEqual(flags, {'docs/lessons/a.md': not (self.root / 'docs/lessons/../Lessons/new.md').is_file(),
                                 'docs/lessons/b.md': not (self.root / 'docs/Archive/lessons/old.md').is_file()})
        if (self.root / 'Docs' / 'Domain' / 'big.md').is_file():
            self.none(report, *EXCEPTION_PROBLEMS)
            self.assertEqual(self.listed(report, 'oversized'), [])
        else:
            self.one(report, OUTSIDE)
            self.assertEqual(self.listed(report, 'oversized'), ['docs/domain/big.md'])

    def test_case_insensitive_file_system(self):
        """`os.stat` that ignores the case below the fixture (all its names are lower case), on every host."""
        real_stat, base = os.stat, str(self.base)

        def stat(path, *args, **kwargs):
            if isinstance(path, (str, os.PathLike)) and str(path).startswith(base):
                path = base + str(path)[len(base):].lower()
            return real_stat(path, *args, **kwargs)

        directories = [('domain', self.root / 'docs' / 'domain')]
        record = {'path': str(self.root / 'docs' / 'domain' / 'big.md'), 'index': str(self.root / 'docs' / 'domain' / 'index.yaml')}
        budgets = knowledge_budget.read_budgets({'knowledge': {'budgets': {
            'record_bytes': 100, 'exceptions': [{'path': 'Docs/Domain/big.md', 'bytes': 600, 'reason': 'why'}]}}})
        with mock.patch.object(os, 'stat', stat):
            findings, knowledge = knowledge_checks.check_knowledge(self.root, directories, [('domain', record)], *budgets)
            _findings, lessons = self.check(('a.md', {'superseded_by': '../Lessons/new.md'}),
                                            ('b.md', {'superseded_by': 'docs/Archive/lessons/old.md'}))
        self.assertEqual(findings, [])
        self.assertEqual(knowledge['oversized'], [])
        self.assertEqual([item['missing_target'] for item in lessons['retired']], [False, False])


class LinkTests(InProcessCase):
    def link_directory(self, target, link):
        """A directory symlink; a junction on Windows without the symlink privilege."""
        try:
            os.symlink(target, link, target_is_directory=True)
        except OSError:
            if not IS_WINDOWS:
                raise
            import _winapi
            _winapi.CreateJunction(str(target), str(link))
        self.addCleanup(lambda: os.unlink(link) if os.path.islink(link) else os.rmdir(link))

    def test_symlinked_knowledge_directory_keeps_the_logical_path(self):
        domain = descend(self.base, DOMAIN)
        self.domain(('big.md', body(500), {}))
        self.put(f'{DOMAIN}/stray.md', 'x')
        store = self.base / 'store'
        domain.rename(store)
        self.link_directory(store, domain)
        self.budgets({'record_bytes': 100})
        report = self.doctor()
        self.assertEqual(self.listed(report, 'oversized'), ['docs/domain/big.md'])
        self.assertEqual(self.listed(report, 'unlisted'), ['docs/domain/stray.md'])
        self.exceptions(('docs/domain/big.md', 600, 'why'), record_bytes=100)
        report = self.doctor()
        self.assertEqual(self.listed(report, 'oversized'), [])
        self.none(report, *EXCEPTION_PROBLEMS)

    LINKED = (('a.md', {'superseded_by': 'broken.md'}), ('b.md', {'superseded_by': 'loop.md'}))

    def assert_dead_links(self, knowledge):
        self.assertEqual(knowledge['unlisted'], [])
        self.assertEqual([(item['path'], item['missing_target']) for item in knowledge['retired']],
                         [('docs/lessons/a.md', True), ('docs/lessons/b.md', True)])

    def check_mocked_dead_links(self):
        """A broken link and a loop as the system calls show them (`RuntimeError` of `resolve` before Python 3.13)."""
        self.lessons(*[(name, body(50), fields) for name, fields in self.LINKED])
        self.put(f'{LESSONS}/broken.md', 'x')
        self.put(f'{LESSONS}/loop.md', 'x')
        real_stat, real_resolve = os.stat, Path.resolve

        def stat(path, *args, **kwargs):
            name = os.path.basename(path) if isinstance(path, (str, os.PathLike)) else ''
            if name == 'broken.md':
                raise FileNotFoundError(errno.ENOENT, 'broken link')
            if name == 'loop.md':
                raise OSError(errno.ELOOP, 'loop')
            return real_stat(path, *args, **kwargs)

        def resolve(path, *args, **kwargs):
            if path.name == 'loop.md':
                raise RuntimeError('Symlink loop')
            return real_resolve(path, *args, **kwargs)

        with mock.patch.object(os, 'stat', stat), mock.patch.object(Path, 'resolve', resolve):
            _findings, knowledge = self.check(*self.LINKED)
        self.assert_dead_links(knowledge)

    def test_broken_link_and_loop_mocked(self):
        self.check_mocked_dead_links()

    def test_broken_link_and_loop(self):
        if not OS_CAN_SYMLINK:      # no file links without the privilege: the same branches through the mock, not a skip
            self.check_mocked_dead_links()
            return
        self.lessons(*[(name, body(50), fields) for name, fields in self.LINKED])
        for name, target in (('broken.md', 'nowhere.md'), ('loop.md', 'loop2.md'), ('loop2.md', 'loop.md')):
            os.symlink(target, descend(self.base, LESSONS) / name)
        report = self.doctor()
        self.assert_dead_links(report['knowledge'])
        self.one(report, MISSING_TARGET)


class UnlistedTests(KnowledgeDoctorCase):
    def test_files_without_an_entry_including_subdirectories(self):
        self.domain(('listed.md', body(50), {}), ('sub/listed.md', body(50), {}))
        self.put(f'{DOMAIN}/loose.md', 'x')
        self.put(f'{DOMAIN}/sub/deep/loose.md', 'x')
        self.put(f'{LESSONS}/other.md', 'x')
        self.put(f'{DOMAIN}/README.md', 'x')
        self.put(f'{DOMAIN}/sub/README.md', 'x')
        self.put(f'{DOMAIN}/data.txt', 'x')
        self.put('project/docs/archive/domain/old.md', 'x')
        self.put('project/docs/archive/lessons/old.md', 'x')
        self.put('project/docs/other.md', 'x')
        report = self.doctor()
        self.assertEqual(sorted(self.listed(report, 'unlisted')),
                         ['docs/domain/loose.md', 'docs/domain/sub/deep/loose.md', 'docs/lessons/other.md'])
        found = self.found(report, UNLISTED)
        self.assertEqual(sorted(f['path'].rsplit('/', 1)[-1] for f in found), ['domain', 'lessons'])
        text = ' '.join(f['reason'] for f in found)
        self.assertIn('sub/deep/loose.md', text)
        self.assertNotIn('README.md', text)
        self.assertNotIn('old.md', text)

    def test_directory_without_an_index(self):
        descend(self.base, f'{LESSONS}/index.yaml').unlink()
        self.put(f'{LESSONS}/orphan.md', 'x')
        report = self.doctor()
        self.assertEqual(self.listed(report, 'unlisted'), ['docs/lessons/orphan.md'])
        self.one(report, UNLISTED)


class FrontmatterPathsTests(KnowledgeDoctorCase):
    def test_differences_and_equal_forms_in_domain_and_lessons(self):
        records = [
            ('different.md', body(80, paths_head(['a/**'])), {'paths': ['b/**']}),
            ('subset.md', body(80, paths_head(['a/**'])), {'paths': ['a/**', 'b/**']}),
            ('superset.md', body(80, paths_head(['a/**', 'b/**'])), {'paths': ['a/**']}),
            ('not-in-index.md', body(80, paths_head(['a/**'])), {}),
            ('reordered.md', body(80, paths_head(['b/**', 'a/**'])), {'paths': ['a/**', 'b/**']}),
            ('same.md', body(80, paths_head(['a/**'])), {'paths': ['a/**']}),
            ('index-only.md', body(80), {'paths': ['a/**']}),
            ('neither.md', body(80), {}),
        ]
        self.domain(*records)
        self.lessons(*records)
        report = self.doctor()
        expected = [f'docs/{kind}/{name}' for kind in ('domain', 'lessons')
                    for name in ('different.md', 'not-in-index.md', 'subset.md', 'superset.md')]
        self.assertEqual(sorted(self.listed(report, 'frontmatter_paths')), expected)
        found = self.found(report, FRONTMATTER)
        self.assertEqual(sorted(f['path'].rsplit('/', 1)[-1] for f in found), ['domain', 'lessons'])
        for finding in found:
            self.assertEqual(finding['level'], 'warning')
            self.assertTrue(finding['reason'].startswith('4 '), finding)
            for name in ('reordered.md', 'same.md', 'index-only.md', 'neither.md'):
                self.assertNotIn(name, finding['reason'])

    def test_crlf_frontmatter_is_compared_too(self):
        self.domain(('same.md', body(80, paths_head(['a/**'])).replace('\n', '\r\n'), {'paths': ['a/**']}),
                    ('different.md', body(80, paths_head(['a/**'])).replace('\n', '\r\n'), {'paths': ['b/**']}))
        self.assertEqual(self.listed(self.doctor(), 'frontmatter_paths'), ['docs/domain/different.md'])


class RetiredTests(KnowledgeDoctorCase):
    def flags(self, report):
        return {item['path']: (item['retired'], item['superseded'], item['missing_target']) for item in report['knowledge']['retired']}

    def test_retired_and_superseded_by_lessons(self):
        self.put('project/docs/archive/lessons/old.md', body(50))
        self.lessons(
            ('new.md', body(50), {}),
            ('retired.md', body(50), {'retired': True}),
            ('by-index.md', body(50), {'superseded_by': 'new.md'}),
            ('by-archive.md', body(50), {'superseded_by': 'docs/archive/lessons/old.md'}),
            ('gone.md', body(50), {'superseded_by': 'nope.md'}),
            ('gone-archive.md', body(50), {'superseded_by': 'docs/archive/lessons/nope.md'}),
            ('active.md', body(50), {'retired': False}),
        )
        self.domain(('d.md', body(50), {'retired': True, 'superseded_by': 'nope.md'}))   # K7: lessons only
        report = self.doctor()
        self.assertEqual(self.flags(report), {
            'docs/lessons/retired.md': (True, False, False),
            'docs/lessons/by-index.md': (False, True, False),
            'docs/lessons/by-archive.md': (False, True, False),
            'docs/lessons/gone.md': (False, True, True),
            'docs/lessons/gone-archive.md': (False, True, True),
        })
        routed = self.one(report, RETIRED)
        self.assertTrue(routed['reason'].startswith('5 '), routed)
        self.assertNotIn('active.md', routed['reason'])
        missing = self.one(report, MISSING_TARGET)
        self.assertTrue(missing['reason'].startswith('2 '), missing)
        self.assertIn('gone.md', missing['reason'])
        self.assertIn('gone-archive.md', missing['reason'])
        for name in ('retired.md', 'by-index.md', 'by-archive.md'):
            self.assertNotIn(name, missing['reason'])

    def test_existing_targets_give_no_missing_warning(self):
        self.lessons(('new.md', body(50), {'tags': ['x']}),
                     ('old.md', body(50), {'tags': ['x'], 'retired': True, 'superseded_by': 'new.md'}))
        # the flags do not cut a lesson from `route`, so the warning says it is still routed
        self.assertEqual([Path(item['path']).name for item in self.report('route', '--topics', 'x')['lessons']], ['new.md', 'old.md'])
        report = self.doctor()
        self.one(report, RETIRED)
        self.none(report, MISSING_TARGET)

    def test_target_leaving_the_allowed_directories_is_missing(self):
        """The files exist, so only the containment makes them "missing"."""
        self.put(f'{DOMAIN}/exists.md', body(50))
        self.put('project/notes.md', body(50))
        self.put('outside.md', body(50))
        absolute = (self.root / 'notes.md').as_posix()
        for target in ('../domain/exists.md', '../../notes.md', 'docs/archive/../../notes.md', 'docs/archive/../domain/exists.md',
                       '../../../outside.md', absolute, '..\\domain\\exists.md', 'a\x00b', 'n' * 400, 5, ['new.md'], ''):
            with self.subTest(target=str(target)[:60]):
                self.lessons(('old.md', body(50), {'superseded_by': target}))
                report = self.doctor()
                self.assertEqual(self.flags(report)['docs/lessons/old.md'], (False, True, True))
                self.one(report, MISSING_TARGET)

    def test_archive_of_a_sibling_directory_of_a_list(self):
        self.put('repo-a/docs/archive/lessons/old.md', body(50))
        self.put('project/docs/archive/lessons/only-here.md', body(50))
        self.index('repo-a/docs/lessons', 'lessons', [
            ('ok.md', body(50), {'superseded_by': 'docs/archive/lessons/old.md'}),
            ('bad.md', body(50), {'superseded_by': 'docs/archive/lessons/only-here.md'})])
        self.index('repo-a/docs/domain', 'domain', [])
        self.knowledge_setting(domain=['docs/domain', '../repo-a/docs/domain'])
        report = self.doctor()
        self.assertEqual(self.flags(report), {'../repo-a/docs/lessons/ok.md': (False, True, False),
                                              '../repo-a/docs/lessons/bad.md': (False, True, True)})


class GroupingTests(KnowledgeDoctorCase):
    def test_one_warning_per_kind_and_directory_with_at_most_five_items(self):
        names = [f'r{n}.md' for n in range(7)]
        records = [(name, body(200, paths_head(['a/**'])), {'paths': ['b/**'], 'retired': True, 'superseded_by': 'nope.md'})
                   for name in names]
        self.index(DOMAIN, 'domain', records)
        self.index(LESSONS, 'lessons', records)
        self.index('repo-a/docs/domain', 'domain', records[:2])
        self.index('repo-a/docs/lessons', 'lessons', [])
        for n in range(7):
            self.put(f'{DOMAIN}/u{n}.md', 'x')
        self.put('repo-a/docs/domain/u0.md', 'x')
        self.knowledge_setting(domain=['docs/domain', '../repo-a/docs/domain'], budgets={'record_bytes': 100})
        report = self.doctor()

        def groups(needle):
            result = {}
            for finding in self.found(report, needle):
                self.assertEqual(finding['level'], 'warning')
                key = '/'.join(finding['path'].split('/')[-3:])
                self.assertNotIn(key, result, (needle, report['findings']))
                result[key] = finding['reason']
            return result

        def check(needle, pattern, expected):
            found = groups(needle)
            self.assertEqual(sorted(found), sorted(expected), needle)
            for directory, count in expected.items():
                self.assertTrue(found[directory].startswith(f'{count} '), found[directory])
                shown = set(re.findall(pattern, found[directory]))
                self.assertEqual(len(shown), min(count, 5), found[directory])

        own_domain, own_lessons, sibling = 'project/docs/domain', 'project/docs/lessons', 'repo-a/docs/domain'
        check(OVER, r'r\d\.md', {own_domain: 7, own_lessons: 7, sibling: 2})
        check(FRONTMATTER, r'r\d\.md', {own_domain: 7, own_lessons: 7, sibling: 2})
        check(UNLISTED, r'u\d\.md', {own_domain: 7, sibling: 1})
        check(RETIRED, r'r\d\.md', {own_lessons: 7})
        check(MISSING_TARGET, r'r\d\.md', {own_lessons: 7})
        expected = sorted([f'docs/domain/{n}' for n in names] + [f'docs/lessons/{n}' for n in names]
                          + [f'../repo-a/docs/domain/{n}' for n in names[:2]])
        self.assertEqual(sorted(self.listed(report, 'oversized')), expected)
        self.assertEqual(sorted(self.listed(report, 'frontmatter_paths')), expected)
        self.assertEqual(sorted(self.listed(report, 'unlisted')),
                         sorted([f'docs/domain/u{n}.md' for n in range(7)] + ['../repo-a/docs/domain/u0.md']))
        self.assertEqual(sorted(self.listed(report, 'retired')), [f'docs/lessons/{n}' for n in names])


class NotUtf8RecordTests(KnowledgeDoctorCase):
    """A record saved in a code page (cp1250) is a warning that names the file; the other records are still checked."""

    def test_a_record_that_is_not_utf8_is_a_warning_with_its_name(self):
        self.domain(('bad.md', b'---\ntags: [x]\n---\nZa\xbf\xf3\xb3\xe6 g\xea\xb6l\xb9 ja\xbc\xf1\n', {}),
                    ('good.md', '---\ntags: [x]\n---\nok\n', {}))
        self.lessons(('worse.md', b'---\ntags: [x]\n---\n\xff\xfe\n', {}), ('broken.md', 'no frontmatter\n', {}))
        report = self.doctor(code=1)   # `broken.md` is an error of the check that still runs after the two warnings
        for name in ('bad.md', 'worse.md'):
            found = [item for item in self.found(report, 'is not valid UTF-8') if item['path'].endswith(name)]
            self.assertEqual([item['level'] for item in found], ['warning'], (name, report['findings']))
        self.assertTrue(any(item['path'].endswith('broken.md') and 'frontmatter' in item['reason'] for item in report['findings']),
                        report['findings'])

    def test_a_record_that_cannot_be_read_is_an_error_with_its_name(self):
        # no access (mocked: a host may not be able to deny reading to its own user); the system message is not quoted
        from skillsync_workflow import cli, contrib, quality
        self.addCleanup(contrib.restore, contrib.snapshot())   # `quality.doctor` is called directly: register as `cli.main` does
        cli.register_providers()
        self.domain(('locked.md', '---\ntags: [x]\n---\nok\n', {}), ('good.md', '---\ntags: [x]\n---\nok\n', {}))
        self.lessons(('broken.md', 'no frontmatter\n', {}))
        read = Path.read_text

        def denied(path, *args, **kwargs):
            if path.name == 'locked.md':
                raise PermissionError(errno.EACCES, 'odmowa dostępu', str(path))
            return read(path, *args, **kwargs)

        with mock.patch.object(Path, 'read_text', denied):
            report = quality.doctor(self.root, self.manifest, self.layerset())
        found = [item for item in report['findings'] if item['path'].endswith('locked.md')]
        self.assertEqual([(item['level'], item['reason']) for item in found],
                         [('error', 'Domain record cannot be read (EACCES: Permission denied)')], report['findings'])
        self.assertTrue(any(item['path'].endswith('broken.md') and 'frontmatter' in item['reason'] for item in report['findings']),
                        report['findings'])


class StatusTests(KnowledgeDoctorCase):
    def test_every_warning_together_keeps_pass_and_an_error_still_fails(self):
        records = [('a.md', body(30000, paths_head(['a/**'])), {'retired': True, 'superseded_by': 'nope.md'})]
        self.lessons(*records)
        self.domain(('b.md', body(30000), {'load': 'bootstrap'}))
        self.put(f'{DOMAIN}/stray.md', 'x')
        self.exceptions(('nowhere/x.md', 1, ''))
        report = self.doctor(code=0)
        for needle in (OVER, BOOTSTRAP, UNLISTED, FRONTMATTER, RETIRED, MISSING_TARGET, NO_REASON, OUTSIDE):
            found = self.found(report, needle)
            self.assertTrue(found, (needle, report['findings']))
            self.assertEqual({f['level'] for f in found}, {'warning'}, needle)
        self.domain(('b.md', body(30000), {'load': 'always'}))   # an error of 2.4.0
        failed = self.doctor(code=1)
        self.assertTrue(self.found(failed, OVER))
        for key in LISTS:
            self.assertIn(key, failed['knowledge'])


if __name__ == '__main__':
    unittest.main()
