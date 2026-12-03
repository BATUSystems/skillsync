"""`doctor`: dead globs of the index `paths` (CORE-2500-KNOWPRUNE, P3: K4, K9).

Contract (spec `docs/specs/2026-12-03-core-2500-knowprune.md`, "Kontrakty", "Martwe globy"): globs are matched like
`common.matches` in the coordinates of `route` against the files git tracks and the untracked files it does not ignore, of the repository of the base (outside git: of its
direct subrepositories), the project files and a repository lying next to the base. A glob whose constant beginning git ignores
is skipped; a glob whose first segment is neither a directory of the base nor a repository next to it, in a knowledge directory
outside the project repository or with the list form, is only `unresolved_globs`. Without git the check is skipped with one
`info` finding. Only warnings and that `info`: `status` and the exit code do not change.
Repositories are made below the fixture with an isolated git environment; nothing is committed (`ls-files` reads the index).
Failures a host may not be able to create (no permission, no answer of git, names that are not UTF-8) are mocked."""
import os
import shutil
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from tests.test_skillsync_doctor_knowledge import DOMAIN, LESSONS, KnowledgeDoctorCase, body  # noqa: E402
from skillsync_workflow import common, filestate, knowledge_budget, knowledge_checks  # noqa: E402
from skillsync_workflow.quality import knowledge_coordinates  # noqa: E402
from tmp_paths import descend  # noqa: E402

DEAD = 'matching no file'
SKIPPED = 'Dead glob check skipped'


class GlobCase(KnowledgeDoctorCase):
    def setUp(self):
        super().setUp()
        self.isolate_git()

    def globs(self, *paths, directory=DOMAIN, kind='domain', name='r.md'):
        self.index(directory, kind, [(name, body(50), {'paths': list(paths)})])

    def gitlink(self, repository, path):
        """A submodule entry (mode 160000) in the index; the commit it names does not have to exist."""
        self.git(repository, 'update-index', '--add', '--cacheinfo', f'160000,{"1" * 40},{path}')

    @staticmethod
    def dead(report):
        return sorted(item['glob'] for item in report['knowledge']['dead_globs'])

    @staticmethod
    def unresolved(report):
        return sorted(item['glob'] for item in report['knowledge']['unresolved_globs'])

    def assert_globs(self, dead=(), unresolved=(), skipped=0):
        """Runs `doctor` (PASS, exit 0) and compares the lists and the findings that belong to them."""
        report = self.doctor()
        self.assertEqual(self.dead(report), sorted(dead), report['findings'])
        self.assertEqual(self.unresolved(report), sorted(unresolved), report['findings'])
        self.assertEqual(bool(self.found(report, DEAD)), bool(dead), report['findings'])
        info = self.found(report, SKIPPED)
        if skipped:
            self.assertEqual([(item['level'], item['path']) for item in info], [('info', 'workflow.knowledge')])
            self.assertIn(f'for {skipped} glob(s)', info[0]['reason'])
        else:
            self.assertEqual(info, [])
        return report


class SubmoduleTests(GlobCase):
    def test_glob_inside_a_submodule_is_unresolved(self):
        inside = ['libs/x/**', 'libs/x/src/a.py', 'libs/x/', 'libs/x/*.py']
        self.globs(*inside, 'libs/gone/**', 'libs/xy/**', 'libs/x')
        self.repository('project', 'libs/other.py')
        (self.root / 'libs' / 'x').mkdir()
        self.assert_globs(dead=[*inside, 'libs/gone/**', 'libs/xy/**', 'libs/x'])   # positive control: no gitlink yet
        self.gitlink('project', 'libs/x')
        self.assert_globs(dead=['libs/gone/**', 'libs/xy/**'], unresolved=inside)

    def test_submodule_seen_from_a_nested_base_and_a_repository_next_to_the_project(self):
        self.index('project/sub/docs/domain', 'domain', [('r.md', body(50), {'paths': ['x/**', 'gone/**']})])
        self.knowledge_setting(domain='sub/docs/domain', lessons='docs/lessons')
        self.globs('repo-a/x/**', 'repo-a/gone/**', directory=LESSONS, kind='lessons')
        self.repository('project')
        self.repository('repo-a', 'a.py')
        self.gitlink('project', 'sub/x')
        self.gitlink('repo-a', 'x')
        self.assert_globs(dead=['gone/**', 'repo-a/gone/**'], unresolved=['x/**', 'repo-a/x/**'])


class SingleRepositoryTests(GlobCase):
    def test_alive_and_dead_globs_of_domain_and_lessons(self):
        self.globs('src/**', 'src/*.py', '**/a.py', 'src/a.py', '*.py', 'gone/**', 'src/missing.py', 'SRC/**')
        self.globs('lost/**', 'src/**', directory=LESSONS, kind='lessons', name='l.md')
        self.repository('project', 'src/a.py', 'top.py')
        report = self.assert_globs(dead=['gone/**', 'src/missing.py', 'SRC/**', 'lost/**'])
        self.assertEqual({(item['path'], item['glob']) for item in report['knowledge']['dead_globs']},
                         {('docs/domain/r.md', 'gone/**'), ('docs/domain/r.md', 'src/missing.py'),
                          ('docs/domain/r.md', 'SRC/**'), ('docs/lessons/l.md', 'lost/**')})
        found = self.found(report, DEAD)
        self.assertEqual([(item['level'], item['path'].rsplit('/', 1)[-1]) for item in found],
                         [('warning', 'domain'), ('warning', 'lessons')])
        self.assertIn('3 glob(s)', found[0]['reason'])
        self.assertIn('r.md: gone/**', found[0]['reason'])
        self.assertIn('l.md: lost/**', found[1]['reason'])

    def test_at_most_five_items_in_the_message_and_all_in_the_report(self):
        globs = [f'gone{n}/**' for n in range(7)]
        self.globs(*globs)
        self.repository('project')
        reason = self.assert_globs(dead=globs)['findings']
        reason = next(item['reason'] for item in reason if DEAD in item['reason'])
        self.assertIn('7 glob(s)', reason)
        self.assertIn('gone4/**', reason)
        self.assertNotIn('gone5/**', reason)
        self.assertIn('(+2 more)', reason)

    def test_untracked_files_count_and_a_removed_directory_is_dead(self):
        self.globs('old/**', 'new/**')
        self.repository('project', 'old/a.py')
        self.assert_globs(dead=['new/**'])   # positive control: no such file yet
        self.put('project/new/b.py', 'x')   # untracked
        self.assert_globs()
        self.git('project', 'add', '-A')
        self.assert_globs()
        shutil.rmtree(self.root / 'old')
        self.git('project', 'add', '-A')
        self.assert_globs(dead=['old/**'])

    def test_an_ignored_untracked_file_does_not_keep_a_glob_alive(self):
        self.put('project/.gitignore', '*.log\n')
        self.globs('**/*.log', '**/*.txt')
        self.repository('project')
        self.put('project/new/a.log', 'x')   # ignored
        self.put('project/new/a.txt', 'x')   # untracked, not ignored
        self.assert_globs(dead=['**/*.log'])

    def test_an_untracked_nested_repository_is_like_a_submodule(self):
        self.globs('vendor/x/**', 'vendor/x', 'vendor/gone/**')
        self.repository('project', 'src/a.py')
        self.repository('project/vendor/x', 'a.py')
        report = self.assert_globs(dead=['vendor/gone/**'], unresolved=['vendor/x/**'])
        self.assertNotIn('vendor/x', self.dead(report))

    def test_ignored_constant_beginning_is_skipped(self):
        self.put('project/.gitignore', 'build/\n*.local\nout/gen\ncache*\n')
        self.globs('build/**', 'build/sub/*.js', 'build/', 'out/gen/*.js', 'secret.local', 'cache1/**',
                   'builder/**', 'out/other/*.js', '*.nothing', '**/never.local')
        self.repository('project')
        self.assert_globs(dead=['builder/**', 'out/other/*.js', '*.nothing', '**/never.local'])

    def test_a_blank_crlf_line_does_not_ignore_a_missing_directory(self):
        # git matches the blank line of a CRLF `.gitignore` to `name/` of a directory it knows nothing about
        self.put('project/.gitignore', '')
        (self.root / '.gitignore').write_bytes(b'x.log\r\nbuilt/\r\n\r\nout/gen\r\n\r\n')
        self.globs('gone/**', 'gone/', 'src/gone/deep/*.py', 'built/**', 'built/', 'built/sub/*.js', 'out/gen/*.js',
                   'out/other/*.js', 'x.log')
        self.repository('project', 'src/a.py')
        probe = knowledge_checks._Git._ask(self.root, ['check-ignore', '-v', '--', './gone/'])
        self.assertEqual(probe[0], 0, 'positive control: git itself reports the missing directory')
        self.assert_globs(dead=['gone/**', 'gone/', 'src/gone/deep/*.py', 'out/other/*.js'])

    def test_a_negated_rule_does_not_ignore(self):
        self.put('project/.gitignore', '*.tmp\n!keep.tmp\n')
        self.globs('keep.tmp', 'keep.tmp/**', 'other.tmp', 'other.tmp/**')
        self.repository('project', 'src/a.py')
        self.assert_globs(dead=['keep.tmp', 'keep.tmp/**'])

    def test_nested_base_with_a_file_of_the_project_outside_it(self):
        self.index('project/sub/docs/domain', 'domain', [('r.md', body(50), {'paths': [
            'lib/**', 'project/top.py', 'gone/**', 'project/gone.py']})])
        self.knowledge_setting(domain='sub/docs/domain')
        self.repository('project', 'sub/lib/a.py', 'top.py')
        # `project` is neither a directory of the base nor a repository next to it, but the knowledge is in the project repository
        self.assert_globs(dead=['gone/**', 'project/gone.py'])

    def test_repository_next_to_the_project(self):
        self.globs('repo-a/lib/**', 'repo-a/gone/**', 'repo-z/**', 'project/src/**')
        self.repository('project', 'src/a.py')
        self.repository('repo-a', 'lib/a.py')
        self.put('repo-a/.gitignore', 'gen/\n')
        # `project/...` is not a route coordinate of the project itself
        self.assert_globs(dead=['repo-a/gone/**', 'repo-z/**', 'project/src/**'])
        self.repository('repo-z', 'z.py')   # positive control: cloned now
        self.assert_globs(dead=['repo-a/gone/**', 'project/src/**'])
        self.globs('repo-a/gen/**')
        self.assert_globs()   # ignored by the repository that owns it

    def test_list_form_leaves_a_missing_repository_unresolved(self):
        self.globs('nowhere/**', 'src/gone.py', 'repo-a/gone/**', 'src/**')
        self.knowledge_setting(domain=['docs/domain'])
        self.repository('project', 'src/a.py')
        self.repository('repo-a', 'a.py')
        self.assert_globs(dead=['src/gone.py', 'repo-a/gone/**'], unresolved=['nowhere/**'])

    def test_list_form_of_lessons(self):
        self.globs('nowhere/**', 'src/gone.py', 'src/**', directory=LESSONS, kind='lessons')
        self.repository('project', 'src/a.py')
        self.assert_globs(dead=['nowhere/**', 'src/gone.py'])   # positive control: the string form
        self.knowledge_setting(lessons=['docs/lessons'])
        self.assert_globs(dead=['src/gone.py'], unresolved=['nowhere/**'])

    def test_knowledge_in_another_repository_than_the_project(self):
        self.index('kb/docs/domain', 'domain', [('r.md', body(50), {'paths': [
            'nowhere/**', 'notes/**', 'notes/gone.md', 'project/src/**']})])
        self.knowledge_setting(domain='../kb/docs/domain', lessons='docs/lessons')
        self.globs('nowhere/**', directory=LESSONS, kind='lessons')   # positive control: in the project repository
        self.repository('project', 'src/a.py')
        self.repository('kb', 'notes/a.md')
        report = self.assert_globs(dead=['notes/gone.md', 'nowhere/**'], unresolved=['nowhere/**'])
        self.assertEqual([item['path'] for item in report['knowledge']['dead_globs'] if item['glob'] == 'nowhere/**'],
                         ['docs/lessons/r.md'])

    def test_ignored_beginning_with_a_base_nested_in_the_repository(self):
        self.index('project/sub/docs/domain', 'domain', [('r.md', body(50), {'paths': ['build/**', 'gone/**']})])
        self.knowledge_setting(domain='sub/docs/domain')
        self.repository('project', 'sub/a.py')
        self.assert_globs(dead=['build/**', 'gone/**'])   # positive control: not ignored yet
        self.put('project/.gitignore', 'sub/build/\n')
        self.assert_globs(dead=['gone/**'])

    def test_repository_next_to_the_project_that_cannot_be_listed(self):
        self.globs('repo-b/**', 'gone/**')
        self.repository('project', 'src/a.py')
        self.put('repo-b/.git', 'garbage\n')
        report = self.assert_globs(dead=['gone/**'], skipped=1)
        self.assertIn('list the files of ../repo-b (', self.found(report, SKIPPED)[0]['reason'])
        (self.base / 'repo-b' / '.git').unlink()
        self.repository('repo-b', 'b.py')   # positive control: listable now
        self.assert_globs(dead=['gone/**'])

    def test_layer_lessons_are_not_checked(self):
        layer = self.library / 'workflow' / 'lessons'
        layer.mkdir(parents=True)
        (layer / 'layer.md').write_bytes(body(50).encode('utf-8'))
        (layer / 'index.yaml').write_bytes(b'version: 1\nlessons:\n- {path: layer.md, title: L, tags: [x], paths: [layer-gone/**]}\n')
        self.globs('own-gone/**', directory=LESSONS, kind='lessons')
        self.repository('project')
        self.assert_globs(dead=['own-gone/**'])


class SharedKnowledgeTests(GlobCase):
    """Knowledge next to the repositories, in a directory outside git."""
    SHARED = 'docs/domain'

    def setUp(self):
        super().setUp()
        self.knowledge_setting(domain='../docs/domain', lessons='docs/lessons')
        self.repository('project', 'src/a.py')
        self.put('repo-a/.gitignore', 'build/\n')
        self.repository('repo-a', 'lib/a.py')

    def test_repositories_of_the_shared_directory(self):
        self.globs('project/src/**', 'repo-a/lib/**', '**/a.py', 'repo-a/build/**', 'repo-a/gone/**', 'repo-b/**', 'src/**',
                   directory=self.SHARED)
        self.assert_globs(dead=['repo-a/gone/**'], unresolved=['repo-b/**', 'src/**'])
        self.repository('repo-b', 'b.py')   # positive control: cloned now
        self.assert_globs(dead=['repo-a/gone/**'], unresolved=['src/**'])

    def test_project_lessons_in_the_string_form_use_project_coordinates(self):
        self.globs('project/src/**', directory=self.SHARED)
        self.globs('src/**', 'project/src/**', 'repo-a/lib/**', directory=LESSONS, kind='lessons')
        # `repo-a` lies next to the project, `project` is the project itself
        self.assert_globs(dead=['project/src/**'])

    def test_broken_repository_leaves_unmatched_globs_unchecked(self):
        self.put('repo-c/.git', 'garbage\n')
        self.globs('repo-a/lib/**', 'repo-a/gone/**', directory=self.SHARED)
        report = self.assert_globs(skipped=1)
        self.assertIn('list the files of ../repo-c (', self.found(report, SKIPPED)[0]['reason'])

    def test_directory_in_no_listed_repository_is_unresolved(self):
        self.put('tools/run.sh', 'x')
        self.put('group/inner/a.py', 'x')
        self.repository('group/inner')   # a repository, but not a direct subdirectory: not listed
        self.globs('tools/**', 'tools/gone/*.sh', 'group/inner/gone/**', 'repo-a/gone/**', directory=self.SHARED)
        self.assert_globs(dead=['repo-a/gone/**'], unresolved=['tools/**', 'tools/gone/*.sh', 'group/inner/gone/**'])
        self.repository('tools')   # positive control: now a listed repository
        self.assert_globs(dead=['repo-a/gone/**', 'tools/gone/*.sh'], unresolved=['group/inner/gone/**'])

    def test_submodule_of_a_subrepository(self):
        self.gitlink('repo-a', 'vendor/x')
        self.globs('repo-a/vendor/x/**', 'repo-a/vendor/gone/**', directory=self.SHARED)
        self.assert_globs(dead=['repo-a/vendor/gone/**'], unresolved=['repo-a/vendor/x/**'])


class WithoutGitTests(GlobCase):
    def setUp(self):
        super().setUp()
        self.globs('src/**', 'gone/**')

    def test_project_outside_git_gives_one_info(self):
        self.globs('x/**', directory=LESSONS, kind='lessons')
        self.put('project/src/a.py', 'x')
        self.assert_globs(skipped=3)

    def test_no_globs_no_info(self):
        self.index(DOMAIN, 'domain', [('r.md', body(50), {})])
        self.assert_globs()

    def test_no_git_executable(self):
        self.repository('project', 'src/a.py')
        self.assert_globs(dead=['gone/**'])   # positive control
        empty = self.base / 'empty-path'
        empty.mkdir()
        with mock.patch.dict(os.environ, {'PATH': str(empty)}):
            self.assert_globs(skipped=2)

    def test_broken_repository(self):
        self.put('project/.git', 'garbage\n')
        self.assert_globs(skipped=2)

    def test_broken_index_of_the_repository(self):
        self.repository('project', 'src/a.py')
        (self.root / '.git' / 'index').write_bytes(b'garbage')
        self.assert_globs(skipped=2)

    def test_git_variables_of_another_repository_are_dropped(self):
        self.repository('project', 'src/a.py')
        self.repository('other', 'gone/a.py')
        other = self.base / 'other'
        with mock.patch.dict(os.environ, {'GIT_DIR': str(other / '.git'), 'GIT_WORK_TREE': str(other),
                                          'GIT_INDEX_FILE': str(other / '.git' / 'index')}):
            self.assert_globs(dead=['gone/**'])


class ProjectWithoutGitTests(GlobCase):
    """The project is outside git and has repositories as direct subdirectories."""

    def test_directory_of_the_project_in_no_repository_is_unresolved(self):
        self.globs('scripts/**', 'scripts/gone.sh', 'backend/src/**', 'backend/gone/**')
        self.put('project/scripts/run.sh', 'x')
        self.repository('project/backend', 'src/a.py')
        self.assert_globs(dead=['backend/gone/**'], unresolved=['scripts/**', 'scripts/gone.sh'])
        self.repository('project/scripts')   # positive control: now a listed repository
        self.assert_globs(dead=['backend/gone/**', 'scripts/gone.sh'])


def counted_matches():
    """`(names asked, patcher)`: every call of a compiled pattern of `common.matches_any`."""
    calls, real = [], common._glob_variants

    def counted(match):
        def run(name):
            calls.append(name)
            return match(name)
        return run

    def variants(pattern):
        return tuple((form, counted(match), prefix) for form, match, prefix in real(pattern))

    return calls, mock.patch.object(common, '_glob_variants', variants)


class MatchesAnyTests(unittest.TestCase):
    """`common.matches_any` answers like `common.matches` over the list and does not walk the whole list."""
    NAMES = ['', 'a', 'a.py', 'a/b.py', 'A/b.py', 'a\nb', 'a\\b', 'a*b', '.hidden/x', 'src', 'src/', 'src/a.py', 'src/b.py',
             'src/deep/a.py', 'srcx/a.py', 'top.py', 'x1.md', 'x[1].md', 'x[', 'x?', 'lib/[id]/p.ts', 'lib/i/p.ts',
             'z\udcff', '\ud7ff1', '\ue000', chr(sys.maxunicode), chr(sys.maxunicode) + 'a', 'zz']
    PATTERNS = ['', '*', '**', '?', '**/*', '**/a.py', '**/src/**', '**/**/a.py', '**/', 'a', 'a*', 'a?b', 'a\\b', 'A/*',
                'src', 'src/', 'src*', 'src/*', 'src/**', 'src/?.py', 'src/[ab].py', 'src/[!a].py', 'x[1].md', 'x[[]1].md',
                'x[', 'x[?]', 'lib/[id]/*', 'lib/[[]id]/*', '[', 'gone/**', 'z\udcff*', '\ud7ff*', chr(sys.maxunicode),
                chr(sys.maxunicode) + '*', 'SRC/**', '*.py', 'src/a.py', 'zzz*']

    def test_same_answer_as_matches(self):
        lists = [sorted(self.NAMES), []] + [[name] for name in self.NAMES] + [sorted(self.NAMES[start::3]) for start in range(3)]
        hits = 0
        for pattern in self.PATTERNS:
            for names in lists:
                expected = any(common.matches(name, [pattern]) for name in names)
                hits += expected
                self.assertEqual(common.matches_any(names, pattern), expected, (pattern, names))
        self.assertGreater(hits, 100)   # positive control: the set is not all dead

    def test_only_the_names_of_the_constant_beginning_are_compared(self):
        names = sorted(f'mod{number % 100:02d}/file{number:05d}.py' for number in range(20000))
        for pattern, answer, limit in (('gone/**', False, 0), ('mod99/**', True, 1), ('mod50/gone*', False, 0),
                                       ('mod50/*.md', False, 200), ('mod07/file00007.py', True, 0), ('zzz', False, 0)):
            with self.subTest(pattern=pattern):
                calls, patched = counted_matches()
                with patched:
                    self.assertIs(common.matches_any(names, pattern), answer)
                self.assertLessEqual(len(calls), limit)
        calls, patched = counted_matches()
        with patched:
            self.assertFalse(common.matches_any(names, '**/gone.py'))
        # a leading wildcard looks at every name; the form without `**/` has a constant beginning
        self.assertEqual(len(calls), len(names))

    def test_a_pattern_is_compiled_once(self):
        common._glob_variants.cache_clear()
        with mock.patch.object(common.fnmatch, 'translate', wraps=common.fnmatch.translate) as translate:
            for _ in range(5):
                common.matches_any(['a', 'b'], '**/once-only*')
        self.assertEqual([call.args[0] for call in translate.call_args_list], ['**/once-only*', 'once-only*'])


class InProcessTests(GlobCase):
    """`check_knowledge` in the test process: what git is asked and how it fails."""

    def setUp(self):
        super().setUp()
        self.repository('project', 'src/a.py')

    def check(self, *globs, listed=()):
        directory = self.root / 'docs' / 'domain'
        record = {'path': str(descend(directory, 'r.md')), 'index': str(directory / 'index.yaml'), 'paths': list(globs)}
        findings, knowledge = knowledge_checks.check_knowledge(
            self.root, [('domain', directory)], [], *knowledge_budget.read_budgets({}),
            glob_records=[('domain', record, self.root)], listed=listed, coordinates=knowledge_coordinates)
        return ([item['glob'] for item in knowledge['dead_globs']], [item['glob'] for item in knowledge['unresolved_globs']],
                [item for item in findings if item[1] == 'workflow.knowledge' or DEAD in item[2]])

    def recorded(self, answer=None):
        """`run_git` that records its calls; `answer(args)` may replace a result (`...` = ask git)."""
        calls, real = [], knowledge_checks.run_git

        def run(directory, args, data=None, **options):
            calls.append((args, data))
            result = ... if answer is None else answer(args)
            return real(directory, args, data=data, **options) if result is ... else result

        return calls, mock.patch.object(knowledge_checks, 'run_git', run)

    def test_git_is_only_read_and_gets_no_glob_as_an_argument(self):
        hostile = ['--output=written', '-x/**', ':(top)src/**', '../outside/**', 'a\x00b/**', 'a\\b/**', '/etc/**',
                   'src/../gone', 'n' * 400 + '/**', 'bad\udcff/**', 'bad\ud800/**']
        calls, patched = self.recorded()
        with patched:
            dead, unresolved, findings = self.check(*hostile)
        self.assertEqual((len(dead), unresolved, len(findings)), (len(hostile), [], 1), (dead, findings))
        allowed = {('rev-parse', '--show-toplevel'), ('ls-files', '--stage', '-z'),
                   ('ls-files', '--others', '--exclude-standard', '-z'), ('check-ignore', '-v', '-z', '--stdin')}
        asked = [data for args, data in calls if 'check-ignore' in args]
        self.assertEqual(len(asked), 1, asked)   # one batch for one repository
        names = asked[0].split(b'\0')[:-1]
        self.assertIn(b'./:(top)src', names)   # `./`: a path of stdin is never pathspec magic
        self.assertTrue(all(name.startswith(b'./') for name in names), names)
        for args, _data in calls:
            self.assertEqual(args[:3], ['--no-optional-locks', '-c', 'core.fsmonitor=false'])
            self.assertIn(tuple(args[3:]), allowed)
        self.assertFalse((self.root / 'written').exists())
        for _level, _path, reason in findings:
            reason.encode('utf-8')

    def test_a_path_git_refuses_decides_only_for_itself(self):
        self.put('project/.gitignore', 'build/\n')
        real = knowledge_checks.run_git

        def run(directory, args, data=None, **options):
            if 'check-ignore' in args and b'./bad/' in data.split(b'\0'):
                return 128, b'', 'fatal: pathspec is beyond a symbolic link'
            return real(directory, args, data=data, **options)

        with mock.patch.object(knowledge_checks, 'run_git', run):
            dead, unresolved, findings = self.check('gone/**', 'bad/**', 'build/**', 'lost/**')
        self.assertEqual((dead, unresolved), (['gone/**', 'bad/**', 'lost/**'], []), findings)

    def test_message_of_a_glob_is_one_bounded_line(self):
        _dead, _unresolved, findings = self.check('a\nb/**', 'c' * 500)
        reason = findings[0][2]
        self.assertNotIn('\n', reason)
        self.assertIn('a?b/**', reason)
        self.assertLess(len(reason), 400)

    def test_no_answer_of_git_is_not_a_dead_glob(self):
        for command in ('rev-parse', 'ls-files', 'check-ignore'):
            with self.subTest(command=command):
                _calls, patched = self.recorded(lambda args: None if command in args else ...)
                with patched:
                    dead, unresolved, findings = self.check('gone/**', 'src/**')
                self.assertEqual((dead, unresolved), ([], []))
                self.assertEqual([item[0] for item in findings], ['info'])

    def test_first_segment_with_a_backslash_is_not_looked_up(self):
        asked, real = [], knowledge_checks._is_dir

        def is_dir(path):
            asked.append(str(path))
            return real(path)

        unc = '\\\\server\\share'
        with mock.patch.object(knowledge_checks, '_is_dir', is_dir):
            _dead, unresolved, _findings = self.check(f'{unc}/**', unc, 'src/gone/**', listed={'domain'})
        self.assertEqual(unresolved, [f'{unc}/**', unc])
        self.assertTrue(any(path.endswith('src') for path in asked), asked)   # positive control
        self.assertEqual([path for path in asked if 'server' in path], [])

    def test_git_never_fetches_lazily(self):
        environments, real = [], filestate.subprocess.run

        def run(command, *args, **kwargs):
            environments.append(kwargs.get('env'))
            return real(command, *args, **kwargs)

        with mock.patch.dict(os.environ, {'GIT_NO_LAZY_FETCH': '0'}), mock.patch.object(filestate.subprocess, 'run', run):
            self.check('gone/**', 'src/**')
        self.assertGreaterEqual(len(environments), 4)
        self.assertEqual({env.get('GIT_NO_LAZY_FETCH') for env in environments}, {'1'})

    def test_a_dead_glob_with_a_constant_beginning_looks_at_no_other_file(self):
        for number in range(30):
            self.put(f'project/src/f{number}.py', 'x')
        calls, patched = counted_matches()
        with patched:
            dead, _unresolved, _findings = self.check('gone/**', 'src/gone*', 'zzz.py', 'src/f7*')
        self.assertEqual(dead, ['gone/**', 'src/gone*', 'zzz.py'])
        self.assertEqual(calls, ['src/f7.py'])

    def test_a_segment_with_a_drive_is_not_looked_up(self):
        """On Windows `base / 'C:'` leaves the base."""
        asked, real_dir, real_git = [], knowledge_checks._is_dir, knowledge_checks._has_git

        def is_dir(path):
            asked.append(Path(path).as_posix())
            return real_dir(path)

        def has_git(path):
            asked.append(Path(path).as_posix())
            return real_git(path)

        with mock.patch.object(knowledge_checks, '_is_dir', is_dir), mock.patch.object(knowledge_checks, '_has_git', has_git):
            _dead, unresolved, _findings = self.check('C:/**', 'c:x/y', 'src/C:/*', 'src/gone/**', listed={'domain'})
        self.assertIn('C:/**', unresolved)
        self.assertIn('c:x/y', unresolved)
        self.assertTrue(any(path.endswith('src') for path in asked), asked)   # positive control
        self.assertEqual([path for path in asked if 'C:/' in path[3:] or path.endswith(('C:', 'c:x'))], [])

    def test_info_names_the_directory_without_the_error_of_git(self):
        _calls, patched = self.recorded(lambda args: (128, b'', 'fatal: private-detail') if 'ls-files' in args else ...)
        with patched:
            _dead, _unresolved, findings = self.check('gone/**')
        self.assertEqual([item[0] for item in findings], ['info'])
        self.assertIn('list the files of . (', findings[0][2])
        self.assertNotIn('private-detail', findings[0][2])

    def test_info_names_a_directory_that_is_not_utf8(self):
        real_stat, blocked = os.stat, self.base / 'bad\udcff' / '.git'

        def stat(path, *args, **kwargs):
            if isinstance(path, (str, os.PathLike)) and Path(path) == blocked:
                raise PermissionError(13, 'denied')
            return real_stat(path, *args, **kwargs)

        with mock.patch.object(os, 'stat', stat):
            _dead, _unresolved, findings = self.check('bad\udcff/**')
        self.assertEqual([item[0] for item in findings], ['info'])
        self.assertIn('list the files of ../bad\\udcff (', findings[0][2])
        findings[0][2].encode('utf-8')

    def test_file_name_that_is_not_utf8(self):
        _calls, patched = self.recorded(lambda args: (0, b'100644 ' + b'0' * 40 + b' 0\tbad\xff/a.py\0', '') if '--stage' in args else ...)
        with patched:
            dead, _unresolved, _findings = self.check('bad*/**', 'gone/**')
        self.assertEqual(dead, ['gone/**'])

    def test_no_permission_next_to_the_project_is_not_a_dead_glob(self):
        real_stat, blocked = os.stat, self.base / 'closed' / '.git'

        def stat(path, *args, **kwargs):
            if isinstance(path, (str, os.PathLike)) and Path(path) == blocked:
                raise PermissionError(13, 'denied')
            return real_stat(path, *args, **kwargs)

        with mock.patch.object(os, 'stat', stat):
            dead, unresolved, findings = self.check('closed/**', 'gone/**')
        self.assertEqual((dead, unresolved), (['gone/**'], []))
        self.assertEqual([item[0] for item in findings], ['warning', 'info'])


if __name__ == '__main__':
    unittest.main()
