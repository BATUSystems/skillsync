"""The source checkout of the milestones and the plans of the worktrees (`milestone_source.py` and its use in `milestone_cli.py`): the table
"Położenie katalogu" of the spec on real temporary git repositories, `--source`, plan copies and `--plan`, missing, locked and unreadable
data, the limits, excluded worktrees in `status` and `dashboard show`, the total limit of reasons. Dane zmyślone.

Dowód zdolności do porażki (mutacje, które muszą zaczerwienić testy):
- źródło = zawsze katalog argumentu -> `SourceTable.test_a_linked_worktree_reads_the_main_checkout`;
- cichy powrót do kopii z worktree przy bare albo uszkodzonym wpisie -> `SourceTable.test_layouts_without_a_source_are_undetectable`;
- błąd odczytu `commondir` jako brak pliku -> `SourceTable.test_a_read_error_is_not_absence`;
- plany tylko z katalogu sesji -> `Copies.test_a_plan_in_any_worktree_blocks`;
- brak `run` w kopiach albo `--plan` po samej ścieżce -> `Copies.test_own_plan_and_a_restored_copy`;
- brakujący `locked` worktree jak zwykły brakujący -> `Unreadable.test_missing_and_locked_worktrees`;
- brak redakcji wykluczonych -> `Excluded.test_status_and_page_name_nothing_of_an_excluded_worktree`;
- brak łącznego limitu powodów -> `TotalReasons.test_status_and_page_hold_2000_reasons_commands_do_not`;
- zbieranie planów przy wyłączonej funkcji -> `FunctionOff.test_no_other_directory_is_read`.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from layers_helpers import home_env  # noqa: E402
from tmp_paths import descend  # noqa: E402
from skillsync_workflow import milestone_cli, milestone_source as msrc, status  # noqa: E402
from skillsync_workflow.dashboard import core as dashboard
import test_skillsync_milestone_check as base  # noqa: E402

CLI = ROOT / 'skillsync'
PLAN = 'docs/plans/2026-01-01-widok.md'
OTHER = 'docs/plans/2026-01-02-inny.md'
MANIFEST = 'project:\n  name: demo\n'
POSIX_PERMISSIONS = os.name == 'posix' and getattr(os, 'geteuid', lambda: 0)() != 0


def plan(link='M1/P1', state='in_progress', run=None, body=''):
    head = f'# Plan\n\nStatus: {state}\n' + (f'Przebieg: {run}\n' if run else '') + (f'Milestone: {link}\n' if link else '')
    return head + f'\n## Progress\n\n- [ ] S1 x\n{body}'


def milestone(number=1, title=None, **options):
    options.setdefault('packages', [('P1', '', '', ''), ('P2', '', '', '')])
    text = base.doc(number, **options)
    return text.replace(f'Demo {number}', title) if title else text


@unittest.skipUnless(shutil.which('git'), 'git is needed')
class Repos(unittest.TestCase):
    """Temporary git repositories; git runs without the configuration of the user and never outside the temporary directory."""

    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix='milestone-source-')).resolve()
        self.addCleanup(shutil.rmtree, self.base, True)
        env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
        self.env = {**env, 'TZ': 'UTC', 'SKILLSYNC_CONFIG': str(self.base / 'machine-config.yaml'), **home_env(self.base),
                    'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1', 'GIT_AUTHOR_NAME': 'demo',
                    'GIT_AUTHOR_EMAIL': 'demo@example.invalid', 'GIT_COMMITTER_NAME': 'demo', 'GIT_COMMITTER_EMAIL': 'demo@example.invalid'}
        patch = unittest.mock.patch.dict(os.environ, self.env, clear=True)
        patch.start()
        self.addCleanup(patch.stop)

    def path(self, name):
        return descend(self.base, name)

    def put(self, root, rel, content):
        target = descend(root, rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content if isinstance(content, bytes) else content.encode('utf-8'))
        return target

    def git(self, cwd, *args):
        subprocess.run(['git', '-c', 'protocol.file.allow=always', '-c', 'commit.gpgsign=false', *args], cwd=cwd, check=True,
                       capture_output=True, env=self.env, timeout=60)

    def repo(self, name='demo', files=True, sub=''):
        """A repository with one commit (a manifest only); the milestone files, written after the commit, are in this checkout only."""
        root = self.path(name)
        root.mkdir(parents=True)
        self.git(root, 'init', '-q', '-b', 'main')
        project = descend(root, sub) if sub else root
        self.put(project, '.github/.skillsync.yaml', MANIFEST)
        self.git(root, 'add', '-A')
        self.git(root, 'commit', '-q', '-m', 'demo')
        if files:
            self.put(project, 'docs/milestones/M1-demo.md', milestone())
        return root

    def worktree(self, root, name='side', *extra):
        target = self.path(name)
        self.git(root, 'worktree', 'add', '-q', *(extra or ('-b', name.replace('/', '-'))), str(target))
        return target

    def check(self, session, source=None, action='check', **options):
        return milestone_cli.run(action, str(session), source=None if source is None else str(source), **options)

    def shown(self, session, plan_path=None, source=None):
        data = self.check(session, source, 'show', identity='M1', plan=plan_path)
        self.assertEqual(data['status'], 'PASS', data)
        return data

    def package(self, data, identity='P1'):
        return next(item for item in data['milestones'][0]['packages'] if item['id'] == identity)

    def codes(self, data, key='findings'):
        return sorted(item['code'] for item in data.get(key, []))

    def status_report(self, root):
        return status.masked_report(status.project_status(root, {}))

    def page(self, root):
        return dashboard.finalize_show(dashboard.build_status(root, manifest={}))


class SourceTable(Repos):
    def test_without_git_the_directory_itself(self):
        root = self.path('plain/project')
        self.put(root, '.github/.skillsync.yaml', MANIFEST)
        self.put(root, 'docs/milestones/M1-demo.md', milestone())
        self.assertEqual(msrc.detect_source(root), root)
        data = self.check(root)
        self.assertEqual((data['status'], data['milestoneSource']), ('PASS', {'path': root.as_posix(), 'branch': None}))

    def test_the_main_checkout_and_its_subdirectory(self):
        root = self.repo()
        self.assertEqual(msrc.detect_source(root), root)
        sub = descend(root, 'apps/one')
        self.put(sub, '.github/.skillsync.yaml', MANIFEST)
        self.assertEqual(msrc.detect_source(sub), sub)
        self.assertEqual(self.check(sub)['milestoneSource'], {'path': sub.as_posix(), 'branch': 'main'})

    def test_a_linked_worktree_reads_the_main_checkout(self):
        root = self.repo()
        side = self.worktree(root)
        self.put(side, 'docs/milestones/M1-demo.md', milestone(title='Stale copy'))
        self.assertEqual(msrc.detect_source(side), root)
        data = self.check(side, action='list')
        self.assertEqual([row['title'] for row in data['milestones']], ['Demo 1'])
        self.assertEqual(data['milestoneSource'], {'path': root.as_posix(), 'branch': 'main'})
        (descend(side, 'docs/milestones/M1-demo.md')).unlink()
        report = self.status_report(side)
        self.assertEqual([row['title'] for row in report['milestones']], ['Demo 1'])
        self.assertEqual(report['milestoneSource']['path'], root.as_posix())
        self.assertEqual(self.page(side)['milestones'], report['milestones'])

    def test_a_worktree_without_files_in_the_main_checkout_never_reads_its_copy(self):
        root = self.repo(files=False)
        side = self.worktree(root)
        self.put(side, 'docs/milestones/M1-demo.md', milestone(title='Only here'))
        self.assertEqual(self.check(side, action='list')['milestones'], [])
        self.assertNotIn('milestones', self.status_report(side))

    def test_a_subdirectory_project_in_a_worktree(self):
        root = self.repo(sub='apps/one')
        side = self.worktree(root)
        sub = descend(side, 'apps/one')
        main_sub = descend(root, 'apps/one')
        self.assertEqual(msrc.detect_source(sub), main_sub)
        self.put(sub, PLAN, plan())
        blocked = self.package(self.shown(sub))['blockedBy']
        self.assertEqual(blocked, [{'code': 'has-plan', 'ref': 'P1', 'path': PLAN, 'worktree': 'side'}])
        self.assertEqual(self.package(self.shown(main_sub))['blockedBy'], blocked)

    def test_a_separate_clone_is_its_own_source(self):
        root = self.repo()
        clone = self.path('clone')
        self.git(self.base, 'clone', '-q', str(root), str(clone))
        self.assertEqual(msrc.detect_source(clone), clone)
        self.assertEqual(self.check(clone, action='list')['milestones'], [])

    def test_a_separate_git_dir(self):
        root = self.path('work')
        self.git(self.base, 'init', '-q', '-b', 'main', f'--separate-git-dir={self.path("store")}', str(root))
        self.put(root, '.github/.skillsync.yaml', MANIFEST)
        self.git(root, 'add', '-A')
        self.git(root, 'commit', '-q', '-m', 'demo')
        self.put(root, 'docs/milestones/M1-demo.md', milestone())
        self.assertEqual(msrc.detect_source(root), root)
        side = self.worktree(root)
        with self.assertRaises(msrc.Undetectable):
            msrc.detect_source(side)
        self.put(side, PLAN, plan())
        # named explicitly: the plans of the worktrees of the separate repository are collected
        self.assertEqual(self.package(self.shown(root))['blockedBy'][0]['worktree'], 'side')
        self.assertEqual(self.package(self.shown(side, source=root))['blockedBy'][0]['worktree'], 'side')

    def test_a_submodule(self):
        library = self.repo('library', files=False)
        root = self.repo('super', files=False)
        self.git(root, 'submodule', 'add', '-q', str(library), 'module')
        module = descend(root, 'module')
        self.assertEqual(msrc.detect_source(module), module)
        side = self.worktree(module, 'module-side')
        with self.assertRaises(msrc.Undetectable):
            msrc.detect_source(side)

    def bare(self):
        root = self.repo('origin', files=False)
        store = self.path('store.git')
        self.git(self.base, 'clone', '-q', '--bare', str(root), str(store))
        return self.worktree(store, 'from-bare')

    def test_layouts_without_a_source_are_undetectable(self):
        side = self.bare()
        self.put(side, 'docs/milestones/M1-demo.md', milestone())
        cases = {'bare': side}
        root = self.repo('second')
        lost = self.worktree(root, 'lost')
        entry = descend(root, '.git/worktrees/lost')
        (entry / 'gitdir').write_text(str(self.path('elsewhere/.git')) + '\n', encoding='utf-8')
        cases['back link'] = lost
        cut = self.worktree(root, 'cut')
        (descend(root, '.git/worktrees/cut') / 'commondir').unlink()
        cases['no commondir'] = cut
        gone = self.worktree(root, 'gone')
        shutil.rmtree(descend(root, '.git/worktrees/gone'))
        cases['no entry'] = gone
        broken = self.path('broken')
        self.put(broken, '.git', 'not a gitdir line\n')
        self.put(broken, '.github/.skillsync.yaml', MANIFEST)
        cases['damaged'] = broken
        copied = self.path('copied')
        shutil.copytree(self.worktree(root, 'original'), copied)
        cases['copied directory'] = copied
        for label, directory in cases.items():
            with self.subTest(label):
                with self.assertRaises(msrc.Undetectable):
                    msrc.detect_source(directory)
                data = self.check(directory)
                self.assertEqual(data['status'], 'BLOCKED', label)
                self.assertIn('--source', data['reason'])

    def test_status_with_an_undetectable_source(self):
        side = self.bare()
        self.assertFalse(set(milestone_cli.STATUS_KEYS) & set(self.status_report(side)))
        self.put(side, 'docs/milestones/README.md', '# x\n')
        self.put(side, 'docs/releases.md', '# R\n\n## Plan\n')
        self.assertFalse(set(milestone_cli.STATUS_KEYS) & set(self.status_report(side)))
        for label, rel, content, path in (('release plan', 'docs/releases.md', '## Release 1.0\nStatus: planned\n', 'docs/releases.md'),
                                          ('milestone', 'docs/milestones/M1-demo.md', milestone(), 'docs/milestones'),
                                          ('plan with the line', PLAN, plan(), PLAN)):
            with self.subTest(label):
                self.put(side, rel, content)
                report = self.status_report(side)
                page = self.page(side)
                for data in (report, page):
                    self.assertEqual(set(milestone_cli.STATUS_KEYS) & set(data), {'milestoneFindings'})
                    self.assertEqual([(item['code'], item['path']) for item in data['milestoneFindings']], [('milestone-unverified', path)])
                self.assertEqual(len([line for line in report['findings'] if line.startswith('milestone[')]), 1)
                self.assertEqual(report['status'], 'PASS')

    @unittest.skipUnless(POSIX_PERMISSIONS, 'POSIX permissions as a normal user')
    def test_a_read_error_is_not_absence(self):
        root = self.repo()
        side = self.worktree(root)
        # files that cannot be read, and an entry that cannot be searched (`stat` of `commondir` fails with another error than absence)
        for rel, mode in (('.git/worktrees/side/commondir', 0o644), ('.git/config', 0o644), ('.git/worktrees/side', 0o755),
                          (None, 0o644)):
            target = side / '.git' if rel is None else descend(root, rel)
            with self.subTest(target.name):
                target.chmod(0)
                try:
                    with self.assertRaises(msrc.Undetectable):
                        msrc.detect_source(side)
                finally:
                    target.chmod(mode)

    def test_explicit_source(self):
        root = self.repo()
        side = self.bare()
        data = self.check(side, source=root, action='list')
        self.assertEqual((data['status'], [row['id'] for row in data['milestones']]), ('PASS', ['M1']))
        self.assertEqual(data['milestoneSource'], {'path': root.as_posix(), 'branch': 'main'})
        self.assertEqual(self.check(side, source=side)['status'], 'BLOCKED')
        self.assertEqual(self.check(side, source=self.path('missing'))['status'], 'BLOCKED')
        self.assertEqual(self.check(side, source='')['status'], 'BLOCKED')
        only_releases = self.path('only-releases')
        self.put(only_releases, 'docs/releases.md', '## Release 1.0\nStatus: planned\n')
        self.assertEqual(self.check(side, source=only_releases)['status'], 'PASS')
        # not detected from the given directory: a worktree given as the source is read itself
        linked = self.worktree(root, 'linked')
        self.put(linked, 'docs/milestones/M1-demo.md', milestone(title='From the worktree'))
        data = self.check(root, source=linked, action='list')
        self.assertEqual([row['title'] for row in data['milestones']], ['From the worktree'])

    def test_the_command_line_takes_source_and_prints_it(self):
        root = self.repo()
        side = self.bare()
        run = lambda *args: subprocess.run([sys.executable, str(CLI), 'milestone', *args], capture_output=True, text=True, timeout=120,
                                           env=self.env, cwd=self.base)
        blocked = run('check', str(side), '--json')
        self.assertEqual((blocked.returncode, json.loads(blocked.stdout)['status']), (2, 'BLOCKED'))
        for args in (('list', str(side)), ('graph', str(side)), ('check', str(side)), ('show', str(side), 'M1')):
            with self.subTest(args[0]):
                found = run(*args, '--source', str(root))
                self.assertEqual(found.returncode, 0, found.stdout + found.stderr)
                self.assertIn(f'source: {root.as_posix()} (branch main)', found.stdout)

    def test_source_branch(self):
        root = self.repo()
        manifest = MANIFEST + 'delivery:\n  mode: direct\n  base: main\n'
        self.put(root, '.github/.skillsync.yaml', manifest)
        self.assertNotIn('source-branch', self.codes(self.check(root)))
        self.git(root, 'switch', '-q', '-c', 'feature')
        data = self.check(root)
        self.assertEqual((data['status'], self.codes(data).count('source-branch')), ('PASS', 1))
        self.assertEqual(data['milestoneSource']['branch'], 'feature')
        side = self.worktree(root)
        self.assertIn('source-branch', self.codes(self.status_report(side), 'milestoneFindings'))
        self.git(root, 'switch', '-q', '--detach')
        data = self.check(root)
        self.assertIsNone(data['milestoneSource']['branch'])
        self.assertIn('source-branch', self.codes(data))

    def test_frd_and_untracked_files_come_from_the_source(self):
        root = self.repo()
        frd = self.put(root, 'docs/frd.md', 'FRD\n')
        sha = subprocess.run(['git', 'hash-object', str(frd)], capture_output=True, text=True, check=True, env=self.env,
                             timeout=60).stdout.strip()
        self.put(root, 'docs/milestones/M1-demo.md', milestone(source=f'FRD docs/frd.md @ {sha}'))
        side = self.worktree(root)
        self.put(side, 'docs/frd.md', 'changed in the worktree\n')
        self.assertEqual([code for code in self.codes(self.check(side)) if code.startswith('source-')], [])
        self.assertIn('untracked-files', self.codes(self.check(side)))
        self.git(root, 'add', 'docs/milestones')
        self.assertNotIn('untracked-files', self.codes(self.check(side)))


class Copies(Repos):
    def setUp(self):
        super().setUp()
        self.root = self.repo()
        self.one = self.worktree(self.root, 'one')
        self.two = self.worktree(self.root, 'two')

    def test_a_plan_in_any_worktree_blocks(self):
        self.put(self.two, PLAN, plan())
        for session in (self.root, self.one, self.two):
            with self.subTest(session.name):
                package = self.package(self.shown(session))
                self.assertEqual((package['ready'], package['blockedBy']),
                                 (False, [{'code': 'has-plan', 'ref': 'P1', 'path': PLAN, 'worktree': 'two'}]))
        report = self.status_report(self.one)
        self.assertEqual(report['milestones'][0]['packages'][0]['blockedBy'][0]['worktree'], 'two')
        self.assertEqual(report['plans'], [])   # `plans[]` stays of the current directory

    def test_copies_are_one_plan_and_any_unarchived_copy_blocks(self):
        for root in (self.root, self.one, self.two):
            self.put(root, PLAN, plan(run='run-a', state='archived'))
        data = self.shown(self.root)
        self.assertTrue(self.package(data)['ready'])
        self.put(self.two, PLAN, plan(run='run-a', state='draft'))
        data = self.shown(self.root)
        self.assertEqual(self.package(data)['blockedBy'], [{'code': 'has-plan', 'ref': 'P1', 'path': PLAN, 'worktree': 'two'}])
        self.assertNotIn('duplicate-plan-link', self.codes(data))
        self.put(self.one, OTHER, plan(run='run-b'))
        self.assertEqual(self.codes(self.shown(self.root)).count('duplicate-plan-link'), 2)

    def test_the_status_comes_from_the_directory_with_the_run(self):
        self.put(self.root, PLAN, plan(run='run-a', state='draft'))
        self.put(self.one, PLAN, plan(run='run-a', state='done'))
        self.put(self.two, PLAN, plan(run='run-a', state='in_progress'))
        mismatch = lambda: [(item['message'], item.get('worktree')) for item in self.shown(self.root)['findings']
                            if item['code'] == 'progress-mismatch']
        self.assertEqual(mismatch(), [])   # the source says `draft`
        self.put(self.two, '.skillsync/runs/run-a/checkpoints.md', 'x\n')
        found = mismatch()
        self.assertEqual([worktree for _message, worktree in found], ['two'])
        self.assertIn('in_progress', found[0][0])

    def test_a_copy_without_the_line_counts_for_the_status(self):
        self.put(self.root, PLAN, plan(run='run-a', state='draft'))
        self.put(self.one, PLAN, plan(link=None, run='run-a', state='done'))
        self.put(self.one, '.skillsync/runs/run-a/checkpoints.md', 'x\n')
        self.assertIn('progress-mismatch', self.codes(self.shown(self.root)))

    def test_an_invalid_run_id_never_becomes_a_path(self):
        self.put(self.root, PLAN, plan(run='../../..', state='draft'))
        with unittest.mock.patch.object(msrc, '_has_run_dir', side_effect=AssertionError('a path from the file')):
            self.shown(self.root)

    def test_own_plan_and_a_restored_copy(self):
        for root in (self.root, self.one):
            self.put(root, PLAN, plan(run='run-a'))
        self.assertTrue(self.package(self.shown(self.one, PLAN))['ready'])
        self.assertTrue(self.package(self.shown(self.one, './' + PLAN))['ready'])
        # the same file restored in another worktree with another run line (or none) is another plan
        for label, run in (('other run', 'run-b'), ('no run', None)):
            with self.subTest(label):
                self.put(self.two, PLAN, plan(run=run))
                package = self.package(self.shown(self.one, PLAN))
                self.assertEqual(package['blockedBy'], [{'code': 'has-plan', 'ref': 'P1', 'path': PLAN, 'worktree': 'two'}])
        # the argument directory has no such file: nothing is excluded
        side = self.worktree(self.root, 'three')
        self.assertEqual(len(self.package(self.shown(side, PLAN))['blockedBy']), 2)
        # an own plan without the `Milestone:` line still names its run
        (descend(self.two, PLAN)).unlink()
        self.put(side, PLAN, plan(link=None, run='run-a'))
        self.assertTrue(self.package(self.shown(side, PLAN))['ready'])

    def test_the_main_checkouts_of_both_repositories_are_read(self):
        clone = self.path('clone')
        self.git(self.base, 'clone', '-q', str(self.root), str(clone))
        clone_side = self.worktree(clone, 'clone-side')
        self.put(self.one, PLAN, plan(run='run-a'))
        self.put(clone, OTHER, plan(run='run-b'))
        blocked = self.package(self.shown(clone_side, source=self.root))['blockedBy']
        self.assertEqual([(item['path'], item.get('worktree')) for item in blocked], [(PLAN, 'one'), (OTHER, 'clone')])
        # without `--source` the clone is its own project: nothing of the other repository
        self.assertEqual(self.check(clone_side, action='list')['milestones'], [])

    def test_a_bom_utf16_and_a_fence_in_the_header(self):
        self.put(self.one, PLAN, b'\xef\xbb\xbf' + plan(run='run-a').encode('utf-8'))
        self.put(self.two, OTHER, plan(run='run-b').encode('utf-16'))
        fenced = plan(run='run-c').replace('Milestone:', '```\n## not a heading\n```\nMilestone:')
        self.put(self.root, 'docs/plans/2026-01-03-c.md', fenced)
        data = self.shown(self.root)
        self.assertEqual([item.get('worktree') for item in self.package(data)['blockedBy']], ['one', 'two', None])   # by path
        self.assertNotIn('file-skipped', self.codes(data))


class Unreadable(Repos):
    def setUp(self):
        super().setUp()
        self.root = self.repo()
        self.side = self.worktree(self.root, 'side')

    def skipped(self, session=None):
        data = self.shown(session or self.root)
        return data, [(item['path'], item.get('worktree')) for item in data['findings'] if item['code'] == 'file-skipped']

    def assert_blocked(self, expected):
        data, found = self.skipped()
        self.assertEqual(found, expected)
        for identity in ('P1', 'P2'):
            package = self.package(data, identity)
            self.assertFalse(package['ready'])
            self.assertEqual(package['blockedBy'][0]['ref'], 'file-skipped')
        self.assertEqual((self.check(self.root, action='graph')['status'], self.check(self.root)['status']), ('PASS', 'FAIL'))

    def test_unreadable_plans(self):
        long_header = '# P\n\n' + 'x' * msrc.HEAD_BYTES + '\n## Progress\n'
        cases = {'too large': plan(body='x' * msrc.MAX_PLAN_BYTES), 'not UTF-8': b'# P\n\xff\xfe\n## A\n', 'long header': long_header}
        for label, content in cases.items():
            with self.subTest(label):
                self.put(self.side, PLAN, content)
                self.assert_blocked([(PLAN, 'side')])
        # only the header is read: bytes after it do not matter
        self.put(self.side, PLAN, plan(link=None).encode('utf-8') + b'\xff' * msrc.HEAD_BYTES)
        self.assertEqual(self.skipped()[1], [])

    @unittest.skipUnless(hasattr(os, 'symlink') and os.name == 'posix', 'symlinks')
    def test_links(self):
        outside = self.put(self.path('outside'), 'x.md', plan())
        link = descend(self.side, PLAN)
        link.parent.mkdir(parents=True)
        os.symlink(outside, link)
        self.assert_blocked([(PLAN, 'side')])
        shutil.rmtree(link.parent)
        os.symlink(outside.parent, link.parent)
        self.assert_blocked([('docs/plans', 'side')])

    @unittest.skipUnless(POSIX_PERMISSIONS, 'POSIX permissions as a normal user')
    def test_permission_errors(self):
        folder = self.put(self.side, PLAN, plan()).parent
        for target, expected in ((folder, [('docs/plans', 'side')]), (folder.parent, [('docs/plans', 'side')]),
                                 (descend(self.root, '.git/worktrees'), [('.git/worktrees', None)])):
            with self.subTest(target.name):
                target.chmod(0)
                try:
                    self.assert_blocked(expected)
                finally:
                    target.chmod(0o755)

    def test_missing_and_locked_worktrees(self):
        shutil.rmtree(self.side)
        data = self.shown(self.root)
        self.assertTrue(self.package(data)['ready'])
        self.assertEqual([(item['code'], item.get('worktree')) for item in data['findings'] if item['code'].endswith('-skipped')],
                         [('worktree-skipped', 'side')])
        self.put(self.root, '.git/worktrees/side/locked', 'on a drive\n')
        self.assert_blocked([('.git/worktrees/side', 'side')])

    def test_an_existing_worktree_that_cannot_be_verified(self):
        (descend(self.side, '.git')).unlink()
        self.assert_blocked([('.git/worktrees/side', 'side')])
        self.put(self.side, '.git', f'gitdir: {self.path("elsewhere")}\n')
        self.assert_blocked([('.git/worktrees/side', 'side')])

    def test_an_entry_that_cannot_be_read(self):
        (descend(self.root, '.git/worktrees/side/gitdir')).unlink()
        self.assert_blocked([('.git/worktrees/side', 'side')])


class Limits(Repos):
    def entry(self, root, name):
        """A worktree written by hand (as git does), without a checkout of files."""
        target = self.path('many/' + name)
        entry = descend(root, '.git/worktrees/' + name)
        self.put(target, '.git', f'gitdir: {entry}\n')
        self.put(target, '.github/.skillsync.yaml', MANIFEST)
        self.put(entry, 'gitdir', f'{target / ".git"}\n')
        self.put(entry, 'commondir', '../..\n')
        self.put(entry, 'HEAD', 'ref: refs/heads/main\n')
        return target

    def test_worktrees(self):
        root = self.repo()
        trees = [self.entry(root, f'w{number:03d}') for number in range(msrc.MAX_WORKTREES)]
        self.put(trees[0], PLAN, plan())
        data = self.shown(root)
        self.assertEqual(self.package(data)['blockedBy'], [{'code': 'has-plan', 'ref': 'P1', 'path': PLAN, 'worktree': 'w000'}])
        self.assertNotIn('file-skipped', self.codes(data))
        self.entry(root, f'w{msrc.MAX_WORKTREES:03d}')
        data = self.shown(root)
        self.assertIn('file-skipped', self.codes(data))
        self.assertFalse(self.package(data, 'P2')['ready'])
        # the session is read even when its entry is beyond the limit
        self.assertIn('w000', [item.get('worktree') for item in self.package(self.shown(trees[0]))['blockedBy']])

    def test_plans(self):
        root = self.repo()
        for number in range(msrc.MAX_PLANS):
            self.put(root, f'docs/plans/2026-01-01-p{number:04d}.md', plan(link=None))
        self.put(root, 'docs/plans/2026-01-01-p0000.md', plan())
        data = self.shown(root)
        self.assertFalse(self.package(data)['ready'])
        self.assertNotIn('file-skipped', self.codes(data))
        self.put(root, 'docs/plans/2026-01-02-new.md', plan(link=None))
        data = self.shown(root)
        self.assertEqual([item['code'] for item in self.package(data)['blockedBy']], ['data-error'])   # the oldest name is not read
        self.assertIn('file-skipped', self.codes(data))


class Excluded(Repos):
    SECRET_NAME = 'hidden-tree-5150'

    def setUp(self):
        super().setUp()
        self.root = self.repo()
        self.hidden = self.worktree(self.root, self.SECRET_NAME)
        self.shown_tree = self.worktree(self.root, 'visible')
        self.put(self.hidden, 'docs/plans/2026-01-01-secretplan.md', plan(run='secretrun', state='done'))
        self.put(self.hidden, 'docs/plans/2026-01-02-secretbad.md', b'\xff\n## A\n')
        self.put(self.hidden, 'docs/plans/2026-01-03-secretlink.md', plan(link='M9/P9 secretvalue'))
        self.put(self.shown_tree, PLAN, plan(run='run-v'))

    def assert_hidden(self):
        report, page = self.status_report(self.root), self.page(self.root)
        for label, data in (('status', report), ('page', page)):
            text = json.dumps(data)
            for piece in (self.SECRET_NAME, 'secretplan', 'secretbad', 'secretlink', 'secretvalue', 'secretrun'):
                self.assertNotIn(piece, text, label)
        package = report['milestones'][0]['packages'][0]
        self.assertIn({'code': 'has-plan', 'ref': 'P1', 'path': None}, package['blockedBy'])
        self.assertIn({'code': 'has-plan', 'ref': 'P1', 'path': PLAN, 'worktree': 'visible'}, package['blockedBy'])
        self.assertIn({'code': 'data-error', 'ref': 'file-skipped', 'path': None}, package['blockedBy'])
        hidden = [item for item in report['milestoneFindings'] if item['message'] == milestone_cli.EXCLUDED_MESSAGE]
        self.assertEqual(sorted({item['code'] for item in hidden}),
                         ['duplicate-plan-link', 'file-skipped', 'progress-mismatch', 'unknown-plan-link'])
        for item in hidden:
            self.assertNotIn('worktree', item)
            self.assertIn(item['path'], (None, 'docs/milestones/M1-demo.md'))
        self.assertTrue(any(line.startswith('milestone[file-skipped] (excluded worktree): ') for line in report['findings']))
        return report

    def test_status_and_page_name_nothing_of_an_excluded_worktree(self):
        self.put(self.hidden, '.skillsync/no-dashboard', '')
        self.assert_hidden()
        # the commands run in the session of the owner show everything
        data = self.shown(self.root)
        self.assertIn(self.SECRET_NAME, [item.get('worktree') for item in self.package(data)['blockedBy']])

    def test_the_manifest_of_the_main_checkout_excludes(self):
        self.put(self.root, '.github/.skillsync.yaml', MANIFEST + f'dashboard:\n  worktrees:\n    exclude: ["../{self.SECRET_NAME}"]\n')
        self.assert_hidden()
        self.put(self.shown_tree, '.github/.skillsync.yaml', MANIFEST)
        text = json.dumps(self.status_report(self.shown_tree))
        self.assertNotIn(self.SECRET_NAME, text)

    def test_the_mode_of_the_tabs_excludes_nothing(self):
        # `dashboard.worktrees.mode` is a known key: it chooses tabs of the status page, it is no exclusion
        for mode in ('attached', 'auto'):
            with self.subTest(mode):
                self.put(self.root, '.github/.skillsync.yaml', MANIFEST + f'dashboard:\n  worktrees:\n    mode: {mode}\n')
                report = self.status_report(self.root)
                self.assertIn(self.SECRET_NAME, json.dumps(report))
                self.assertFalse([item for item in report['milestoneFindings'] if item['message'] == milestone_cli.EXCLUDED_MESSAGE])

    def test_a_bad_dashboard_section_excludes_every_worktree(self):
        for label, section in (('bad value', 'dashboard:\n  worktrees:\n    exclude: 5\n'), ('unknown key', 'dashboard:\n  worktres: {}\n'),
                               ('bad mode', 'dashboard:\n  worktrees:\n    mode: manual\n'),
                               ('not yaml', 'dashboard: [\n')):
            with self.subTest(label):
                self.put(self.root, '.github/.skillsync.yaml', MANIFEST + section)
                text = json.dumps(self.status_report(self.root))
                self.assertNotIn(self.SECRET_NAME, text)
                self.assertNotIn('visible', text)

    def test_without_exclusion_the_names_are_shown(self):
        report = self.status_report(self.root)
        self.assertIn(self.SECRET_NAME, json.dumps(report))
        self.assertTrue(any(line.endswith(f'(worktree {self.SECRET_NAME})') for line in report['findings']))

    def test_a_secret_in_the_name_of_a_worktree_is_masked(self):
        secret = 'zq-env-' + 'secret-7731'
        side = self.worktree(self.root, secret)
        self.put(side, PLAN, plan())
        with unittest.mock.patch.dict(os.environ, {'DEMO_TOKEN': secret}):
            for data in (self.status_report(self.root), self.page(self.root),
                         milestone_cli.mask(self.check(self.root, action='show', identity='M1'))):
                self.assertNotIn(secret, json.dumps(data))


class TotalReasons(Repos):
    def test_status_and_page_hold_2000_reasons_commands_do_not(self):
        root = self.repo(files=False)
        # 3 milestones of 50 packages, each package with 15 open dependencies of packages: 3 x 50 x 15 = 2250 reasons
        packages = [(f'P{number}', '', '', '') for number in range(1, 16)]
        packages += [(f'P{number}', '', ', '.join(f'P{k}' for k in range(1, 16)), '') for number in range(16, 66)]
        for number in (1, 2, 3):
            self.put(root, f'docs/milestones/M{number}-demo.md', milestone(number, packages=packages))
        self.put(root, PLAN, plan('M3/P65'))
        data = self.check(root, action='list')
        every = [package for row in data['milestones'] for package in row['packages']]
        total = sum(len(package['blockedBy']) for package in every)
        self.assertEqual(total, 3 * 50 * 15 + 1)
        self.assertFalse([package for package in every if package.get('blockedByTruncated')])
        for report in (self.status_report(root), self.page(root)):
            rows = [package for row in report['milestones'] for package in row['packages']]
            self.assertEqual(sum(len(package['blockedBy']) for package in rows), milestone_cli.PAGE_MAX_REASONS)
            self.assertEqual([package['ready'] for package in rows], [package['ready'] for package in every])
            cut = [index for index, package in enumerate(rows) if package.get('blockedByTruncated')]
            first = cut[0]
            self.assertEqual(len(rows[first]['blockedBy']), 2000 % 15)   # the package on which the limit ends: a part of its list
            # every later package with a reason is marked and empty; a ready one is not marked
            self.assertEqual(cut[1:], [index for index in range(first + 1, len(rows)) if not every[index]['ready']])
            self.assertTrue(all(rows[index]['blockedBy'] == [] for index in cut[1:]))
        with unittest.mock.patch.object(milestone_cli, 'PAGE_MAX_REASONS', total):
            report = self.status_report(root)
        self.assertFalse([package for row in report['milestones'] for package in row['packages'] if package.get('blockedByTruncated')])


class FunctionOff(Repos):
    def test_no_other_directory_is_read(self):
        """K9: without milestone files no other directory is read, with or without a `Milestone:` line."""
        root = self.repo(files=False)
        side = self.worktree(root)
        self.put(root, PLAN, plan())
        refuse = AssertionError('another directory is read')
        with unittest.mock.patch.object(msrc, 'collect_plans', side_effect=refuse), \
                unittest.mock.patch.object(msrc, '_read_head', side_effect=refuse):
            report = self.status_report(side)
            self.assertFalse(set(milestone_cli.STATUS_KEYS) & set(report))
            self.assertFalse([line for line in report['findings'] if 'milestone' in line.lower()])
            report = self.status_report(root)
        self.assertEqual(set(milestone_cli.STATUS_KEYS) & set(report), {'milestoneSource', 'milestoneFindings'})
        self.assertEqual(self.codes(report, 'milestoneFindings'), ['milestone-unverified'])
        # the commands read the plans of the session only
        data = self.check(side)
        self.assertEqual((data['status'], data['findings']), ('PASS', []))
        self.assertEqual(self.codes(self.check(root)), ['milestone-unverified'])


class MainCheckoutOfSeparateRepositories(Repos):
    """The main checkout of a repository whose common directory is not `.git` (submodule, `--separate-git-dir`), read with `--source`."""

    def setUp(self):
        super().setUp()
        self.other = self.repo('other')

    def separate(self):
        root = self.path('work')
        self.git(self.base, 'init', '-q', '-b', 'main', f'--separate-git-dir={self.path("store")}', str(root))
        self.put(root, '.github/.skillsync.yaml', MANIFEST)
        self.git(root, 'add', '-A')
        self.git(root, 'commit', '-q', '-m', 'demo')
        return root, self.worktree(root)

    def reasons(self, session):
        data = self.shown(session, source=self.other)
        lost = [item for item in data['findings'] if item['code'] == 'file-skipped' and 'cannot be located' in item['message']]
        return data, [(item['code'], item.get('worktree')) for item in self.package(data)['blockedBy']], lost

    def test_a_submodule_worktree_reads_the_main_checkout_of_the_submodule(self):
        library = self.repo('library', files=False)
        root = self.repo('super', files=False)
        self.git(root, 'submodule', 'add', '-q', str(library), 'module')
        module = descend(root, 'module')
        side = self.worktree(module, 'module-side')
        self.put(module, PLAN, plan(run='run-m'))
        _data, blocked, lost = self.reasons(side)
        self.assertEqual((blocked, lost), ([('has-plan', 'module')], []))

    def test_a_separate_git_dir_with_core_worktree(self):
        root, side = self.separate()
        self.put(root, PLAN, plan(run='run-m'))
        for value in (str(root).replace('\\', '\\\\'), '../work', f'"{root.as_posix()}"  # note'):
            with self.subTest(value):
                config = descend(self.path('store'), 'config')
                before = config.read_text(encoding='utf-8')
                config.write_text(before + f'[Core]\n\tWorktree = {value}\n', encoding='utf-8')
                _data, blocked, lost = self.reasons(side)
                config.write_text(before, encoding='utf-8')
                self.assertEqual((blocked, lost), ([('has-plan', 'work')], []))

    def test_a_main_checkout_that_cannot_be_located_blocks(self):
        root, side = self.separate()
        self.put(root, PLAN, plan(run='run-m'))
        config = descend(self.path('store'), 'config')
        before = config.read_text(encoding='utf-8')
        stranger = self.path('stranger')
        self.put(stranger, '.git', f'gitdir: {self.path("elsewhere")}\n')
        for label, added in (('no core.worktree', ''), ('a directory without `.git`', f'[core]\n\tworktree = {self.path("nothing")}\n'),
                             ('a `.git` of another repository', f'[core]\n\tworktree = {stranger}\n'),
                             ('the key of a subsection', f'[core "x"]\n\tworktree = {root}\n'),
                             ('an unterminated quote', f'[core]\n\tworktree = "{root}\n')):
            with self.subTest(label):
                config.write_text(before + added, encoding='utf-8')
                data, blocked, lost = self.reasons(side)
                self.assertEqual([(item['path'], item.get('worktree')) for item in lost], [('.git', None)])
                self.assertEqual(blocked, [('data-error', None)])
                self.assertNotIn(str(self.base), lost[0]['message'])
                self.assertFalse(self.package(data, 'P2')['ready'])

    def test_the_main_checkout_as_session_or_source_and_a_bare_repository(self):
        root, side = self.separate()
        self.put(root, PLAN, plan(run='run-m'))
        self.assertEqual(self.reasons(root)[1:], ([('has-plan', 'work')], []))
        data = self.shown(side, source=self.other)
        self.assertTrue([item for item in data['findings'] if 'cannot be located' in item['message']])
        self.put(root, 'docs/milestones/M1-demo.md', milestone())
        self.assertNotIn('file-skipped', self.codes(self.shown(side, source=root)))
        store = self.path('store.git')
        self.git(self.base, 'clone', '-q', '--bare', str(self.other), str(store))
        bare = self.worktree(store, 'from-bare')
        self.assertEqual(self.reasons(bare)[1:], ([], []))


class ReviewFixes(Repos):
    def setUp(self):
        super().setUp()
        self.root = self.repo()

    def test_a_secret_over_lines_that_starts_on_the_run_line(self):
        first, second = 'zq-first-' + 'part-7731', 'zq-second-' + 'part-9911'
        one, two = self.worktree(self.root, 'one'), self.worktree(self.root, 'two')
        self.put(one, PLAN, plan(run=f'{first}\n{second}'))
        self.put(two, PLAN, plan(run='run-b'))
        with unittest.mock.patch.dict(os.environ, {'DEMO_TOKEN': f'{first}\n{second}'}):
            links, problems = msrc.collect_plans(self.root, self.root)
            data = self.check(self.root, action='show', identity='M1')
        self.assertIn('duplicate-plan-link', self.codes(data))
        for text in (repr(links), repr(problems), json.dumps(data)):
            self.assertNotIn(first, text)
        self.assertEqual(sorted(link.run for link in links), ['[REDACTED]', 'run-b'])

    def test_a_linked_header_is_masked_once(self):
        self.put(self.root, PLAN, plan(run='run-a'))
        with unittest.mock.patch.object(msrc, '_redact', wraps=msrc._redact) as masking:
            links, _problems = msrc.collect_plans(self.root, self.root)
        self.assertEqual([(link.value, link.status, link.run) for link in links], [('M1/P1', 'in_progress', 'run-a')])
        self.assertEqual(masking.call_count, 1)

    def test_the_masked_text_is_what_the_cache_key_holds(self):
        head = '# P\n\nStatus: draft\nMilestone: M1/P1\n\n'
        paths = [self.put(self.root, f'docs/plans/{name}.md', head + '## A\n' + 'ą' * 2500 + name + '\n') for name in ('a', 'b')]
        memo = msrc._Memo()
        with unittest.mock.patch.object(msrc, '_redact', wraps=msrc._redact) as masking:
            for path in paths:
                msrc._header_of(str(path), memo)
        limit = len(head.encode('utf-8')) + msrc.HEAD_MARGIN
        for call in masking.call_args_list:
            self.assertLessEqual(len(call.args[0].encode('utf-8')), limit + 2)   # a character cut in two is replaced

    def test_unverified_worktrees_do_not_lend_their_repository(self):
        foreign = self.repo('foreign', files=False)
        original = self.worktree(foreign, 'original')
        self.put(foreign, OTHER, plan(run='run-foreign'))
        copied = self.path('copied')
        shutil.copytree(original, copied)
        self.put(copied, '.github/.skillsync.yaml', MANIFEST)
        for session, source in ((copied, self.root), (self.root, copied)):
            with self.subTest(session=session.name):
                if source == copied:
                    self.put(copied, 'docs/milestones/M1-demo.md', milestone())
                data = self.shown(session, source=source)
                skipped = [(item['path'], item['message']) for item in data['findings'] if item['code'] == 'file-skipped']
                self.assertEqual([path for path, _message in skipped], ['.git'])
                self.assertIn('not verified', skipped[0][1])
                self.assertNotIn(OTHER, json.dumps(data))
                self.assertFalse(self.package(data, 'P2')['ready'])

    def test_text_output_names_the_worktree(self):
        side = self.worktree(self.root, 'side')
        self.put(side, PLAN, plan(run='run-a'))
        self.put(side, OTHER, plan(link='M9/P9'))
        for action, options in (('list', {}), ('show', {'identity': 'M1'})):
            with self.subTest(action):
                text = milestone_cli.render_text(action, self.check(self.root, action=action, **options))
                self.assertIn(f'has-plan P1 {PLAN} (worktree side)', text)
                line = next(line for line in text.splitlines() if 'unknown-plan-link' in line)
                self.assertTrue(line.endswith('(worktree side)'), line)
        hidden = {'severity': 'warning', 'code': 'unknown-plan-link', 'path': None, 'line': None, 'message': 'x'}
        self.assertEqual(milestone_cli._finding_lines([hidden]), ['  warning unknown-plan-link (excluded worktree): x'])
        self.assertEqual(milestone_cli._blockers([{'code': 'has-plan', 'ref': 'P1', 'path': None}]), 'has-plan P1')

    def test_the_session_and_the_collector_cut_the_header_alike(self):
        fenced = '# P\n\n```\n## not a heading\n```\nMilestone: M1/P1\n\n## A\nMilestone: M1/P2\n'
        self.assertEqual(milestone_cli.plan_link(fenced), ('M1/P1', 6))
        self.assertEqual(milestone_cli.plan_link(fenced, masked=True), ('M1/P1', 6))
        long = '# P\n\n' + 'x' * msrc.HEAD_BYTES + '\nMilestone: M1/P1\n\n## A\n'
        self.assertIsNone(milestone_cli.plan_link(long))
        self.assertIsNone(milestone_cli.plan_link(long, masked=True))
        wide = '# P\n\n' + 'ą' * (msrc.HEAD_BYTES // 2) + '\nMilestone: M1/P1\n'
        self.assertIsNone(milestone_cli.plan_link(wide))   # bytes, as the collector counts
        self.put(self.root, PLAN, fenced)
        self.assertEqual([link.value for link in msrc.read_plans(self.root)], ['M1/P1'])

    def test_a_branch_that_cannot_be_determined(self):
        self.put(self.root, '.github/.skillsync.yaml', MANIFEST + 'delivery:\n  mode: direct\n  base: main\n')
        head = descend(self.root, '.git/HEAD')
        head.write_text('ref: refs/heads/.invalid\n', encoding='utf-8')
        self.assertEqual(msrc.source_branch_problem(self.root), [])
        self.assertEqual(msrc.branch_of(self.root), (True, None))
        for label, content in (('unprintable', 'ref: refs/heads/ma‮in\n'), ('control', 'ref: refs/heads/a\x1bb\n'),
                               ('damaged', 'nonsense\n')):
            with self.subTest(label):
                head.write_text(content, encoding='utf-8')
                self.assertEqual(msrc.branch_of(self.root), (True, None))
                self.assertEqual([item.code for item in msrc.source_branch_problem(self.root)], ['source-branch'])

    def test_a_nul_in_commondir_is_undetectable(self):
        side = self.worktree(self.root, 'side')
        descend(self.root, '.git/worktrees/side/commondir').write_bytes(b'..\x00/..\n')
        with self.assertRaises(msrc.Undetectable):
            msrc.locate(side)

    def test_a_directory_named_like_a_plan(self):
        descend(self.root, 'docs/plans/2026-01-01-folder.md').mkdir(parents=True)
        data = self.shown(self.root)
        self.assertEqual([item['message'] for item in data['findings'] if item['code'] == 'file-skipped'],
                         ['file skipped: a directory, not a file'])
        self.assertFalse(self.package(data)['ready'])


if __name__ == '__main__':
    unittest.main()
