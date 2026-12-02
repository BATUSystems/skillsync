"""Milestone'y od początku do końca: prawdziwe wejście (`./skillsync milestone ...`, `status`, `dashboard show`) na prawdziwych
tymczasowych repozytoriach git z kilkoma worktree. Dane zmyślone.

Źródło oczekiwań: spec CORE-2100-MILESTONE („Źródło i zakres projektu”, „Graf i gotowość”, „Plany z worktree”, „CLI”,
„`skillsync status` i strona statusu”; K2-K4, K7-K9, K13, K14, K19-K22).

Dowód zdolności do porażki (mutacje kodu, które muszą zaczerwienić testy):
- plany tylko z katalogu sesji -> `Parallel`, `TrackedPlans`;
- źródło = katalog argumentu -> `Parallel`, `Detection`;
- `--plan` ignorowane albo wyłączające po samej ścieżce -> `Parallel.test_own_plan_in_each_worktree`;
- brak redakcji wykluczonych -> `Excluded`;
- maskowanie wyjścia jako tożsamość -> `Secrets`;
- pola milestone'ów dodawane także bez plików -> `Unchanged`;
- git albo sieć w obsłudze milestone'ów `status` -> `NoGitNoNetwork` (sam hak sprawdza `NoGitNoNetwork.test_the_hook_sees_...`).
"""
import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from tmp_paths import descend  # noqa: E402
import test_skillsync_milestone_check as base  # noqa: E402
import test_skillsync_milestone_fixtures as fixtures  # noqa: E402
import test_skillsync_milestone_source as source_tests  # noqa: E402
from test_skillsync_milestone_source import MANIFEST, OTHER, PLAN, milestone, plan  # noqa: E402

CLI = ROOT / 'skillsync'
KEYS = {'milestoneSource', 'milestones', 'releases', 'milestoneFindings'}
RECEIVED = base.RECEIVED
SYMLINKS = os.name == 'posix'

# run in the process of the CLI: every started process and every network call is written to a log
HOOK = r'''
import json, runpy, sys
log, entry = sys.argv[1], sys.argv[2]
sys.argv = [entry] + sys.argv[3:]
WATCHED = ('subprocess.Popen', 'os.system', 'os.exec', 'os.spawn', 'os.posix_spawn', 'os.startfile', 'socket.connect', 'socket.getaddrinfo',
           'socket.gethostbyname', 'socket.gethostbyaddr', 'socket.sendto', 'socket.sendmsg', 'socket.bind')
handle = open(log, 'a', encoding='utf-8')
def hook(event, args):
    if event in WATCHED:
        detail = args[1] if event == 'subprocess.Popen' else args[1:]
        detail = [str(item) for item in detail] if isinstance(detail, (list, tuple)) else [str(detail)]
        handle.write(json.dumps([event, detail]) + '\n')
        handle.flush()
sys.addaudithook(hook)
runpy.run_path(entry, run_name='__main__')
'''


class Cli(source_tests.Repos):
    """`Repos` plus the real command line."""

    def cli(self, *args, cwd=None):
        env = {**self.env, 'PYTHONIOENCODING': 'utf-8'}
        result = subprocess.run([sys.executable, str(CLI), *map(str, args)], capture_output=True, encoding='utf-8', errors='replace',
                                timeout=120, env=env, cwd=cwd or self.base)
        return result.returncode, result.stdout, result.stderr

    def read(self, *args, code=0, cwd=None):
        found, out, err = self.cli(*args, cwd=cwd)
        self.assertEqual(found, code, f'{args}\n{out[-3000:]}\n{err[-3000:]}')
        return json.loads(out)

    def ms(self, action, session, *args, code=0):
        return self.read('milestone', action, session, *args, '--json', code=code)

    def row(self, data, identity):
        found = [row for row in data['milestones'] if row['id'] == identity]
        self.assertEqual(len(found), 1, identity)
        return found[0]

    def pkg(self, data, identity, name):
        return next(item for item in self.row(data, identity)['packages'] if item['id'] == name)

    def reasons(self, data, identity, name):
        return [(item['code'], item['ref'], item.get('worktree')) for item in self.pkg(data, identity, name)['blockedBy']]

    def found(self, data, code, key='findings'):
        return [item for item in data.get(key, []) if item['code'] == code]


# --------------------------------------------------------------------------- parallel milestones in different worktrees

class Parallel(Cli):
    """M1 -> (M2, M3) -> M4; the files live in the main checkout, the plans of M2 and M3 in two worktrees."""

    def setUp(self):
        super().setUp()
        self.root = self.repo(files=False)
        self.write_m1('in_progress', '')
        two = [('P1', '', '', ''), ('P2', '', '', ''), ('P3', '', 'P1', '')]
        for number, depends in ((2, 'M1'), (3, 'M1'), (4, 'M2, M3')):
            self.put(self.root, f'docs/milestones/M{number}-demo.md', milestone(number, depends=depends, packages=two))
        self.a = self.worktree(self.root, 'tree-a')
        self.b = self.worktree(self.root, 'tree-b')

    def write_m1(self, state, received, **options):
        self.put(self.root, 'docs/milestones/M1-demo.md',
                 milestone(1, status=state, packages=[('P1', '', '', received)], **options))

    def finish_m1(self):
        self.write_m1('done', RECEIVED, requirements=[('W1', 'P1', 'test_a')], decisions=['D1'], closure='D1 2026-01-07',
                      result='Delivered.')

    def test_the_graph_is_the_same_everywhere_and_shows_the_parallel_layer(self):
        outputs = []
        for session in (self.root, self.a, self.b):
            data = self.ms('graph', session)
            self.assertEqual(data['status'], 'PASS')
            self.assertEqual(data['layers'], [['M1'], ['M2', 'M3'], ['M4']])
            self.assertEqual(data['milestoneSource'], {'path': self.root.as_posix(), 'branch': 'main'})
            outputs.append(data)
        self.assertEqual(outputs[0], outputs[1])
        self.assertEqual(outputs[0], outputs[2])

    def test_a_closed_dependency_in_the_source_opens_both_branches_for_every_session(self):
        for session in (self.root, self.a):
            data = self.ms('list', session)
            for identity in ('M2', 'M3'):
                self.assertFalse(self.row(data, identity)['ready'])
                self.assertEqual(self.reasons(data, identity, 'P1'), [('milestone-dependency', 'M1', None)])
        # a copy in a worktree that says `done` changes nothing
        self.put(self.a, 'docs/milestones/M1-demo.md', milestone(1, status='done', packages=[('P1', '', '', RECEIVED)]))
        self.assertFalse(self.row(self.ms('list', self.a), 'M2')['ready'])
        self.finish_m1()
        for session in (self.root, self.a, self.b):
            data = self.ms('list', session)
            self.assertEqual({row['id']: row['ready'] for row in data['milestones']}, {'M1': False, 'M2': True, 'M3': True, 'M4': False})
            self.assertEqual({(i, p): self.pkg(data, i, p)['ready'] for i in ('M2', 'M3') for p in ('P1', 'P2', 'P3')},
                             {('M2', 'P1'): True, ('M2', 'P2'): True, ('M2', 'P3'): False,
                              ('M3', 'P1'): True, ('M3', 'P2'): True, ('M3', 'P3'): False})
        self.assertEqual(self.ms('check', self.b)['status'], 'PASS')

    def test_dispatch_sees_the_ready_packages_of_a_started_milestone(self):
        """K13: a package of an `in_progress` milestone is proposed when its dependencies are received and no plan exists anywhere."""
        self.finish_m1()
        self.put(self.root, 'docs/milestones/M2-demo.md', milestone(2, status='in_progress', depends='M1',
                 packages=[('P1', '', '', RECEIVED), ('P2', '', '', ''), ('P3', '', 'P1', ''), ('P4', '', 'P2', '')]))
        self.put(self.b, PLAN, plan('M2/P2', run='run-b'))
        for session in (self.root, self.a):
            data = self.ms('list', session)
            self.assertEqual([item['id'] for item in self.row(data, 'M2')['packages'] if item['ready']], ['P3'])
            self.assertEqual(self.reasons(data, 'M2', 'P2'), [('has-plan', 'P2', 'tree-b')])
        code, text, _err = self.cli('milestone', 'list', self.a)
        self.assertEqual(code, 0)
        block = text.split('M2 [in_progress]', 1)[1].split('M3 [', 1)[0]
        self.assertIn('ready packages: P3', block)

    def test_own_plan_in_each_worktree(self):
        self.finish_m1()
        self.put(self.a, PLAN, plan('M2/P1', run='run-a'))
        self.put(self.b, OTHER, plan('M3/P1', run='run-b'))
        for session in (self.root, self.a, self.b):
            data = self.ms('list', session)
            self.assertEqual(self.reasons(data, 'M2', 'P1'), [('has-plan', 'P1', 'tree-a')])
            self.assertEqual(self.reasons(data, 'M3', 'P1'), [('has-plan', 'P1', 'tree-b')])
        for session, identity, own, other, other_tree in ((self.a, 'M2', PLAN, 'M3', 'tree-b'), (self.b, 'M3', OTHER, 'M2', 'tree-a')):
            with self.subTest(session.name):
                data = self.ms('show', session, identity, '--plan', own)
                self.assertTrue(self.pkg(data, identity, 'P1')['ready'])
                # the own plan opens only the own package
                data = self.ms('show', session, other, '--plan', own)
                self.assertEqual(self.reasons(data, other, 'P1'), [('has-plan', 'P1', other_tree)])
        # the argument directory decides: the other worktree and the main checkout have no such file, so nothing is excluded
        for session in (self.b, self.root):
            data = self.ms('show', session, 'M2', '--plan', PLAN)
            self.assertEqual(self.reasons(data, 'M2', 'P1'), [('has-plan', 'P1', 'tree-a')])
        code, text, _err = self.cli('milestone', 'show', self.a, 'M2', '--plan', PLAN)
        self.assertEqual(code, 0)
        self.assertRegex(text, r'(?m)^  P1 .*: ready$')

    def test_status_and_dashboard_show_in_every_worktree(self):
        self.finish_m1()
        self.put(self.a, PLAN, plan('M2/P1', run='run-a'))
        self.put(self.b, OTHER, plan('M3/P1', run='run-b'))
        projected = {}
        for session, own in ((self.root, []), (self.a, [(PLAN, 'M2/P1')]), (self.b, [(OTHER, 'M3/P1')])):
            with self.subTest(session.name):
                report = self.read('status', session)
                page = self.read('dashboard', 'show', session)
                self.assertEqual(report['status'], 'PASS')
                # `plans[]` and `plans[].milestone` stay of the current directory; the project data are those of the source
                self.assertEqual([(row['path'], row.get('milestone')) for row in report['plans']], own)
                self.assertEqual([(row['path'], row.get('milestone')) for row in page['plans']], own)
                for data in (report, page):
                    self.assertEqual(data['schema'], 1)
                    self.assertEqual(data['milestoneSource'], {'path': self.root.as_posix(), 'branch': 'main'})
                    self.assertEqual(self.reasons(data, 'M2', 'P1'), [('has-plan', 'P1', 'tree-a')])
                    self.assertEqual(self.reasons(data, 'M3', 'P1'), [('has-plan', 'P1', 'tree-b')])
                self.assertEqual(page['milestones'], report['milestones'])
                self.assertEqual(page['releases'], report['releases'])
                projected[session.name] = report['milestones']
        self.assertEqual(len({json.dumps(value, sort_keys=True) for value in projected.values()}), 1)

    def test_a_worktree_nested_in_the_main_checkout(self):
        nested = descend(self.root, '.claude/worktrees/nested')
        self.git(self.root, 'worktree', 'add', '-q', '-b', 'nested', str(nested))
        self.put(nested, 'docs/milestones/M1-demo.md', milestone(title='Stale copy'))
        self.put(nested, PLAN, plan('M2/P1'))
        data = self.ms('list', nested)
        self.assertEqual(data['milestoneSource']['path'], self.root.as_posix())
        self.assertEqual(self.row(data, 'M1')['title'], 'Demo 1')
        self.assertIn(('has-plan', 'P1', 'nested'), self.reasons(self.ms('list', self.root), 'M2', 'P1'))

    def test_relative_worktree_links(self):
        """`git worktree add --relative-paths` writes both links relative; the table of the spec does not depend on the form."""
        entry = descend(self.root, '.git/worktrees/tree-a')
        (entry / 'gitdir').write_text(Path(os.path.relpath(self.a / '.git', entry)).as_posix() + '\n', encoding='utf-8')
        (self.a / '.git').unlink()   # Git for Windows hides it, and a hidden file cannot be overwritten there
        (self.a / '.git').write_text(f'gitdir: {Path(os.path.relpath(entry, self.a)).as_posix()}\n', encoding='utf-8')
        self.put(self.a, PLAN, plan('M2/P1'))
        data = self.ms('list', self.a)
        self.assertEqual(data['milestoneSource']['path'], self.root.as_posix())
        self.assertEqual(self.found(data, 'file-skipped'), [])
        self.assertIn(('has-plan', 'P1', 'tree-a'), self.reasons(self.ms('list', self.root), 'M2', 'P1'))

    @unittest.skipUnless(SYMLINKS, 'symlinks')
    def test_a_session_reached_through_a_link(self):
        link = self.path('link-to-a')
        os.symlink(self.a, link, target_is_directory=True)
        self.put(self.a, PLAN, plan('M2/P1', run='run-a'))
        self.finish_m1()
        data = self.ms('show', link, 'M2', '--plan', PLAN)
        self.assertEqual(data['milestoneSource']['path'], self.root.as_posix())
        self.assertTrue(self.pkg(data, 'M2', 'P1')['ready'])

    def test_an_error_of_an_indirect_dependency_is_seen_from_a_worktree(self):
        """K19: a broken gate row of M1 makes every package behind it not ready, with the error code."""
        self.write_m1('in_progress', '', gates=[('B1', 'P9', '')])
        self.ms('check', self.a, code=1)
        data = self.ms('list', self.a)
        for identity in ('M1', 'M2', 'M4'):
            self.assertFalse(self.row(data, identity)['ready'], identity)
            for item in self.row(data, identity)['packages']:
                self.assertFalse(item['ready'], (identity, item['id']))
                self.assertIn(('data-error', 'unknown-package'), [(b['code'], b['ref']) for b in item['blockedBy']])
        report = self.read('status', self.b)
        self.assertEqual(report['status'], 'PASS')
        self.assertFalse(self.pkg(report, 'M4', 'P1')['ready'])


# --------------------------------------------------------------------------- tracked plans: one plan, many copies

class TrackedPlans(Cli):
    def setUp(self):
        super().setUp()
        self.root = self.repo()
        self.put(self.root, PLAN, plan(run='run-a', state='draft'))
        self.git(self.root, 'add', 'docs/plans')
        self.git(self.root, 'commit', '-q', '-m', 'plan')
        self.one = self.worktree(self.root, 'one')
        self.two = self.worktree(self.root, 'two')

    def test_git_copies_are_one_plan_until_every_copy_is_archived(self):
        data = self.ms('list', self.root)
        self.assertEqual(len(self.reasons(data, 'M1', 'P1')), 1)
        self.assertEqual(self.found(data, 'duplicate-plan-link'), [])
        self.assertTrue(self.ms('show', self.one, 'M1', '--plan', PLAN)['milestones'][0]['packages'][0]['ready'])
        for root, stale in ((self.root, 'one'), (self.one, 'two')):
            self.put(root, PLAN, plan(run='run-a', state='archived'))
            data = self.ms('list', self.root)
            self.assertEqual(self.reasons(data, 'M1', 'P1'), [('has-plan', 'P1', stale)])
        self.put(self.two, PLAN, plan(run='run-a', state='archived'))
        data = self.ms('list', self.root)
        self.assertTrue(self.pkg(data, 'M1', 'P1')['ready'])
        self.assertEqual([item['code'] for item in data['findings']], ['untracked-files'])   # the milestone file is not added

    def test_a_crlf_copy_is_the_same_plan(self):
        self.put(self.one, PLAN, plan(run='run-a').replace('\n', '\r\n'))
        self.put(self.two, PLAN, plan(run='run-a').replace('\n', '\n'))
        data = self.ms('list', self.root)
        self.assertEqual(self.found(data, 'duplicate-plan-link'), [])
        self.assertEqual(len(self.reasons(data, 'M1', 'P1')), 1)
        self.assertTrue(self.ms('show', self.one, 'M1', '--plan', PLAN)['milestones'][0]['packages'][0]['ready'])

    def test_the_status_of_the_copy_with_the_run_reaches_status_of_another_worktree(self):
        self.put(self.two, PLAN, plan(run='run-a', state='in_progress'))
        self.assertEqual(self.found(self.read('status', self.one), 'progress-mismatch', 'milestoneFindings'), [])
        self.put(self.two, '.skillsync/runs/run-a/checkpoints.md', '# x\n')
        for session in (self.root, self.one):
            found = self.found(self.read('status', session), 'progress-mismatch', 'milestoneFindings')
            self.assertEqual([(item['severity'], item.get('worktree'), item['path']) for item in found],
                             [('warning', 'two', 'docs/milestones/M1-demo.md')])

    def test_two_plans_in_two_worktrees_and_an_unknown_package_warn_in_status(self):
        """K4 across worktrees: the warnings reach `status` of the main checkout, name the worktree and keep the fixed beginning."""
        first, second, unknown = 'docs/plans/2026-02-01-a.md', 'docs/plans/2026-02-02-b.md', 'docs/plans/2026-02-03-c.md'
        self.put(self.one, first, plan('M1/P2', run='run-1'))
        self.put(self.two, second, plan('M1/P2', run='run-2'))
        self.put(self.two, unknown, plan('M1/P9', run='run-3'))
        report = self.read('status', self.root)
        self.assertEqual(report['status'], 'PASS')
        self.assertEqual(sorted((item['path'], item.get('worktree')) for item in self.found(report, 'duplicate-plan-link',
                                                                                           'milestoneFindings')),
                         [(first, 'one'), (second, 'two')])
        self.assertEqual([(item['path'], item.get('worktree'), item['line'])
                          for item in self.found(report, 'unknown-plan-link', 'milestoneFindings')], [(unknown, 'two', 5)])
        self.assertTrue(any(line.startswith(f'milestone[unknown-plan-link] {unknown}:5: ') for line in report['findings']),
                        report['findings'])
        self.assertEqual(self.reasons(report, 'M1', 'P2'), [('has-plan', 'P2', 'one'), ('has-plan', 'P2', 'two')])
        # plan warnings do not turn `check` into a failure
        self.assertEqual(self.ms('check', self.root)['status'], 'PASS')


# --------------------------------------------------------------------------- `--source` and layouts without a detectable source

class ExplicitSource(Cli):
    def setUp(self):
        super().setUp()
        self.root = self.repo()
        self.clone = self.path('clone')
        self.git(self.base, 'clone', '-q', str(self.root), str(self.clone))

    def test_a_separate_clone_with_its_own_stale_files(self):
        self.put(self.clone, 'docs/milestones/M1-demo.md', milestone(title='Stale clone'))
        self.put(self.clone, PLAN, plan(run='run-c'))
        stale = self.ms('list', self.clone)
        self.assertEqual((self.row(stale, 'M1')['title'], stale['milestoneSource']['path']), ('Stale clone', self.clone.as_posix()))
        data = self.ms('list', self.clone, '--source', str(self.root))
        self.assertEqual((self.row(data, 'M1')['title'], data['milestoneSource']['path']), ('Demo 1', self.root.as_posix()))
        self.assertEqual(self.reasons(data, 'M1', 'P1'), [('has-plan', 'P1', 'clone')])
        # `--plan` belongs to the project argument (the clone), not to the source
        data = self.ms('show', self.clone, 'M1', '--source', str(self.root), '--plan', PLAN)
        self.assertTrue(self.pkg(data, 'M1', 'P1')['ready'])
        data = self.ms('show', self.root, 'M1', '--source', str(self.root), '--plan', PLAN)
        self.assertTrue(self.pkg(data, 'M1', 'P1')['ready'], 'the plan of the clone is not visible from the source repository alone')
        self.assertEqual(self.ms('show', self.root, 'M1')['milestones'][0]['packages'][0]['ready'], True)

    def test_worktrees_of_both_repositories(self):
        mine, theirs = self.worktree(self.root, 'source-side'), self.worktree(self.clone, 'clone-side')
        self.put(mine, PLAN, plan(run='run-s'))
        self.put(theirs, OTHER, plan(run='run-c'))
        for session, source in ((theirs, self.root), (self.clone, self.root)):
            data = self.ms('list', session, '--source', str(source))
            self.assertEqual(sorted(self.reasons(data, 'M1', 'P1'), key=str),
                             [('has-plan', 'P1', 'clone-side'), ('has-plan', 'P1', 'source-side')])
        data = self.ms('show', theirs, 'M1', '--source', str(self.root), '--plan', OTHER)
        self.assertEqual(self.reasons(data, 'M1', 'P1'), [('has-plan', 'P1', 'source-side')])

    def test_a_relative_source_and_every_command_names_it(self):
        side = self.worktree(self.clone, 'clone-side')
        for args in (('list',), ('graph',), ('check',), ('show',)):
            with self.subTest(args[0]):
                extra = ('M1',) if args[0] == 'show' else ()
                data = self.read('milestone', args[0], side, *extra, '--source', self.root.name, '--json', cwd=self.base)
                self.assertEqual(data['milestoneSource'], {'path': self.root.as_posix(), 'branch': 'main'})
                self.assertEqual(data['status'], 'PASS')

    def test_a_directory_without_git_as_the_session(self):
        session = self.path('plain-session')
        self.put(session, '.github/.skillsync.yaml', MANIFEST)
        self.put(session, PLAN, plan())
        data = self.ms('list', session, '--source', str(self.root))
        self.assertEqual(self.reasons(data, 'M1', 'P1'), [('has-plan', 'P1', 'plain-session')])

    def test_a_subdirectory_project_with_a_source_in_a_clone(self):
        origin = self.repo('mono', sub='apps/one')
        other = self.path('mono-clone')
        self.git(self.base, 'clone', '-q', str(origin), str(other))
        side = self.worktree(origin, 'mono-side')
        self.put(descend(side, 'apps/one'), PLAN, plan(run='run-m'))
        self.put(side, OTHER, plan(run='run-outside'))   # not under the relative path of the project
        data = self.ms('list', descend(other, 'apps/one'), '--source', str(descend(origin, 'apps/one')))
        self.assertEqual([(item['path'], item.get('worktree')) for item in self.pkg(data, 'M1', 'P1')['blockedBy']],
                         [(PLAN, 'mono-side')])

    def test_a_bare_repository(self):
        store = self.path('store.git')
        self.git(self.base, 'clone', '-q', '--bare', str(self.root), str(store))
        side, second = self.worktree(store, 'bare-side'), self.worktree(store, 'bare-second')
        self.put(side, 'docs/milestones/M1-demo.md', milestone(title='Copy in a bare worktree'))
        self.put(second, PLAN, plan(run='run-b'))
        for args in (('list', side), ('graph', side), ('check', side), ('show', side, 'M1')):
            with self.subTest(args[0]):
                data = self.read('milestone', *args, '--json', code=2)
                self.assertEqual((data['status'], 'milestones' in data), ('BLOCKED', False))
                code, out, _err = self.cli('milestone', *args)
                self.assertEqual(code, 2)
                self.assertNotIn('Copy in a bare worktree', out)
        for command in (('status',), ('dashboard', 'show')):
            with self.subTest(command[-1]):
                data = self.read(*command, side)
                self.assertEqual(KEYS & set(data), {'milestoneFindings'})
                self.assertEqual([item['code'] for item in data['milestoneFindings']], ['milestone-unverified'])
                self.assertNotIn('Copy in a bare worktree', json.dumps(data))
        data = self.ms('list', side, '--source', str(self.root))
        self.assertEqual(self.row(data, 'M1')['title'], 'Demo 1')
        self.assertEqual(self.reasons(data, 'M1', 'P1'), [('has-plan', 'P1', 'bare-second')])

    def test_a_bad_source_is_blocked(self):
        empty = self.path('empty')
        empty.mkdir()
        a_file = self.put(self.base, 'a-file', 'x')
        for given in (empty, a_file, self.path('missing')):
            for action in ('list', 'graph', 'check'):
                with self.subTest(given=given.name, action=action):
                    data = self.ms(action, self.root, '--source', str(given), code=2)
                    self.assertEqual(data['status'], 'BLOCKED')
                    self.assertIn('--source', data['reason'])

    def test_source_branch_and_the_frd_are_of_the_named_source(self):
        """K7, K20: the manifest, the branch and the FRD of the source decide; the files of the session do not."""
        frd = self.put(self.root, 'docs/frd.md', 'FRD\n')
        sha = base.mc.blob_sha(frd.read_bytes())
        self.put(self.root, 'docs/milestones/M1-demo.md', milestone(source=f'FRD docs/frd.md @ {sha}'))
        self.put(self.root, '.github/.skillsync.yaml', MANIFEST + 'delivery:\n  mode: direct\n  base: main\n')
        self.put(self.clone, 'docs/frd.md', 'another text\n')
        side = self.worktree(self.root, 'side')
        self.put(side, 'docs/frd.md', 'changed in the worktree\n')
        for session, extra in ((side, ()), (self.clone, ('--source', str(self.root)))):
            self.assertEqual({item['code'] for item in self.ms('check', session, *extra)['findings']}, {'untracked-files'})
        frd.write_bytes(b'FRD v2\n')
        data = self.ms('check', side)
        self.assertEqual([item['severity'] for item in self.found(data, 'source-changed')], ['warning'])
        frd.unlink()
        data = self.ms('check', side)   # the worktree has the file: it never counts
        self.assertEqual((len(self.found(data, 'source-unverified')), self.found(data, 'source-changed')), (1, []))
        self.git(self.root, 'switch', '-q', '-c', 'other')
        for session, extra in ((side, ()), (self.clone, ('--source', str(self.root)))):
            data = self.ms('list', session, *extra)
            self.assertEqual((data['milestoneSource']['branch'], len(self.found(data, 'source-branch'))), ('other', 1))
        for command in (('status',), ('dashboard', 'show')):
            data = self.read(*command, side)
            self.assertEqual(data['milestoneSource']['branch'], 'other')
            self.assertEqual(len(self.found(data, 'source-branch', 'milestoneFindings')), 1)

    @unittest.skipUnless(SYMLINKS, 'symlinks')
    def test_an_frd_through_a_link_is_bad_source(self):
        outside = self.put(self.path('outside'), 'frd.md', 'FRD\n')
        sha = base.mc.blob_sha(outside.read_bytes())
        os.symlink(outside.parent, self.path(self.root.name) / 'linked', target_is_directory=True)
        self.put(self.root, 'docs/milestones/M1-demo.md', milestone(source=f'FRD linked/frd.md @ {sha}'))
        side = self.worktree(self.root, 'side')
        data = self.ms('check', side, code=1)
        self.assertEqual([item['code'] for item in data['findings'] if item['severity'] == 'error'], ['bad-source'])
        self.assertFalse(self.pkg(self.ms('list', side), 'M1', 'P1')['ready'])


# --------------------------------------------------------------------------- exit codes of the real command on every code of the spec

class ExitCodes(Cli):
    def project(self, name, side):
        self.number = getattr(self, 'number', 0) + 1
        target = self.path(f'p{self.number}')
        shutil.copytree(descend(fixtures.SCENARIOS, f'{name}/{side}'), target)
        self.put(target, '.github/.skillsync.yaml', MANIFEST)
        return target

    def test_every_data_error_gives_1_and_fail(self):
        """K2."""
        for name, (code, expected, _paths, affected) in fixtures.ERROR_SCENARIOS.items():
            with self.subTest(scenario=name):
                root = self.project(name, 'bad')
                data = self.ms('check', root, code=1)
                self.assertEqual((data['status'], {item['code'] for item in data['findings']}), ('FAIL', expected))
                self.assertEqual(self.ms('check', self.project(name, 'ok'))['findings'], [])

    def test_list_and_show_give_0_with_the_errors_and_graph_fails_only_for_the_graph(self):
        for name, graph_code in (('cycle', 1), ('duplicate-id', 1), ('bad-table', 0), ('done-incomplete', 0), ('release-order', 0)):
            with self.subTest(scenario=name):
                root = self.project(name, 'bad')
                checked = self.ms('check', root, code=1)['findings']
                for data in (self.ms('list', root), self.ms('show', root, 'M1')):
                    self.assertEqual((data['status'], data['findings']), ('PASS', checked))
                graph = self.ms('graph', root, code=graph_code)
                self.assertEqual(graph['status'], 'FAIL' if graph_code else 'PASS')

    def test_every_warning_gives_0_and_pass(self):
        for name, (code, _paths) in fixtures.WARNING_SCENARIOS.items():
            with self.subTest(scenario=name):
                data = self.ms('check', self.project(name, 'bad'))
                self.assertEqual((data['status'], {(item['code'], item['severity']) for item in data['findings']}),
                                 ('PASS', {(code, 'warning')}))

    def test_a_bad_table_names_the_row(self):
        root = self.project('bad-table', 'bad')
        found = self.ms('check', root, code=1)['findings']
        line = fixtures.line_of(descend(root, 'docs/milestones/M1-demo.md'), '| B1 |')
        self.assertEqual([item['line'] for item in found], [line])
        code, out, _err = self.cli('milestone', 'check', root)
        self.assertEqual(code, 1)
        self.assertIn(f'docs/milestones/M1-demo.md:{line}:', out)

    def test_input_errors_give_2_and_blocked(self):
        root = self.repo()
        broken = self.path('broken-manifest')
        self.put(broken, '.github/.skillsync.yaml', 'project: [\n')
        a_file = self.put(self.base, 'a-file', 'x')
        cases = [('check', broken), ('check', a_file), ('check', self.path('missing')), ('list', root, '--release', '7.7.7'),
                 ('show', root, 'M7'), ('show', root, 'm1'), ('show', root, 'M1', '--plan', '../x.md')]
        for args in cases:
            with self.subTest(args=[getattr(item, 'name', item) for item in args]):
                data = self.read('milestone', *args, '--json', code=2)
                self.assertEqual(data['status'], 'BLOCKED')
        for args in (('check', root, '--unknown'), ('nothing', root), ()):
            with self.subTest(args=len(args)):
                self.assertEqual(self.cli('milestone', *args)[0], 2)


# --------------------------------------------------------------------------- the example of „Postęp w wydaniach”

def counted(state, done, total, covered, requirements):
    return {'state': state, 'packages': {'done': done, 'total': total}, 'requirements': {'covered': covered, 'total': requirements}}


class ProgressOfReleases(Cli):
    """K14, K8: M2 in 2.1.0 and 2.2.0, W3 names P2 and P3; the table of the spec on every surface, from the source and from a worktree."""

    def example(self, language):
        root = self.repo(f'example-{language}', files=False)
        shutil.copytree(descend(fixtures.SCENARIOS, f'progress-example/{language}/docs'), descend(root, 'docs'))
        return root

    def test_the_table_on_every_surface(self):
        slices = [{'version': '2.1.0', **counted('complete', 2, 2, 2, 2)}, {'version': '2.2.0', **counted('open', 0, 2, 0, 2)}]
        total = {'packages': {'done': 2, 'total': 4}, 'requirements': {'covered': 2, 'total': 4}}
        for language in ('pl', 'en'):
            root = self.example(language)
            side = self.worktree(root, f'side-{language}')
            for session in (root, side):
                surfaces = {'list': self.ms('list', session), 'show': self.ms('show', session, 'M2'),
                            'status': self.read('status', session), 'dashboard show': self.read('dashboard', 'show', session)}
                for label, data in surfaces.items():
                    with self.subTest(language=language, session=session.name, surface=label):
                        row = self.row(data, 'M2')
                        self.assertEqual((row['status'], row['releases'], row['progress']), ('in_progress', slices, total))
                        releases = {item['version']: item for item in data['releases']}
                        self.assertEqual(releases['2.1.0']['status'], 'released')
                        self.assertIn({'id': 'M2', **counted('complete', 2, 2, 2, 2)}, releases['2.1.0']['milestones'])
                        self.assertIn({'id': 'M2', **counted('open', 0, 2, 0, 2)}, releases['2.2.0']['milestones'])

    def test_text_and_release_filter(self):
        root = self.example('en')
        for args in (('list', root), ('show', root, 'M2')):
            code, out, _err = self.cli('milestone', *args)
            self.assertEqual(code, 0)
            self.assertIn('total: packages 2/4, requirements 2/4', out)
            self.assertIn('release 2.1.0: complete, packages 2/2, requirements 2/2', out)
            self.assertIn('release 2.2.0: open, packages 0/2, requirements 0/2', out)
        data = self.ms('list', root, '--release', '2.2.0')
        self.assertEqual([row['id'] for row in data['milestones']], ['M2', 'M3'])
        self.assertEqual(self.row(data, 'M2')['progress'],
                         {'packages': {'done': 0, 'total': 2}, 'requirements': {'covered': 0, 'total': 2}})
        self.assertEqual([item['version'] for item in data['releases']], ['2.2.0'])

    def test_only_the_complete_slice_can_be_released(self):
        root = self.example('en')
        self.assertEqual(self.ms('check', root)['status'], 'PASS')   # 2.1.0 is `released` while M2 is `in_progress`
        releases = descend(root, 'docs/releases.md')
        releases.write_text(releases.read_text(encoding='utf-8').replace('Status: planned', 'Status: released'), encoding='utf-8')
        data = self.ms('check', root, code=1)
        self.assertEqual({item['code'] for item in data['findings'] if item['severity'] == 'error'}, {'released-incomplete'})


# --------------------------------------------------------------------------- no network, no git in `status`

class NoGitNoNetwork(Cli):
    def hooked(self, *args, entry=CLI):
        self.number = getattr(self, 'number', 0) + 1
        script = self.put(self.base, 'audit_hook.py', HOOK)
        log = self.path(f'events-{self.number}.jsonl')
        result = subprocess.run([sys.executable, str(script), str(log), str(entry), *map(str, args)], capture_output=True,
                                encoding='utf-8', errors='replace', timeout=120, env=self.env, cwd=self.base)
        events = [json.loads(line) for line in log.read_text(encoding='utf-8').splitlines()] if log.exists() else []
        return result, events

    def test_the_hook_sees_processes_and_sockets(self):
        """The control of this class: a planted process and a planted connection are recorded."""
        probe = self.put(self.base, 'probe.py',
                         'import socket, subprocess, sys\n'
                         'subprocess.run([sys.executable, "-c", "pass"], check=True, timeout=60)\n'
                         'listener = socket.socket(); listener.bind(("127.0.0.1", 0)); listener.listen(1)\n'
                         'socket.create_connection(listener.getsockname(), timeout=10).close()\n'
                         'listener.close()\n')
        result, events = self.hooked(entry=probe)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertLessEqual({'subprocess.Popen', 'socket.connect'}, {event for event, _detail in events})

    def prepared(self):
        root = self.repo(files=False)
        self.put(root, 'docs/plans/2026-01-05-without.md', plan(link=None))
        side = self.worktree(root)
        self.put(side, 'docs/plans/2026-01-06-without.md', plan(link=None))
        return root, side

    def add_files(self, root, side):
        frd = self.put(root, 'docs/frd.md', 'FRD\n')
        self.put(root, 'docs/milestones/M1-demo.md', milestone(source=f'FRD docs/frd.md @ {base.mc.blob_sha(frd.read_bytes())}'))
        self.put(root, 'docs/releases.md', '## Release 1.0\n\nStatus: planned\n')
        self.put(side, PLAN, plan())

    def test_status_and_the_page_start_no_further_process_because_of_milestones(self):
        root, side = self.prepared()
        commands = [(*command, session) for command in (('status',), ('dashboard', 'show')) for session in (root, side)]
        before = {args: self.hooked(*args) for args in commands}
        self.add_files(root, side)
        for args in commands:
            with self.subTest(command=args[:-1], session=args[-1].name):
                result, events = self.hooked(*args)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('milestones', json.loads(result.stdout))
                self.assertEqual([item for item in events if item[0].startswith('socket.')], [])
                processes = lambda found: sorted(json.dumps(item) for item in found)
                self.assertEqual(processes(events), processes(before[args][1]))
                self.assertNotIn('ls-files -z --cached -- docs/milestones', ' '.join(' '.join(detail) for _e, detail in events))

    def test_the_commands_use_no_network_and_only_ls_files(self):
        root, side = self.prepared()
        self.add_files(root, side)
        for args in (('list', side), ('graph', side), ('check', side), ('show', side, 'M1', '--plan', PLAN),
                     ('check', side, '--source', root)):
            with self.subTest(args=args[0]):
                result, events = self.hooked('milestone', *args)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual([item for item in events if item[0].startswith('socket.')], [])
                started = [detail for event, detail in events if event == 'subprocess.Popen']
                self.assertTrue(started, 'check asks git for untracked files')
                for detail in started:
                    self.assertIn('ls-files', ' '.join(detail))

    def test_the_commands_write_nothing_in_any_checkout(self):
        root, side = self.prepared()
        self.add_files(root, side)

        def snapshot():
            return sorted((path.relative_to(self.base).as_posix(), path.stat().st_mtime_ns, path.read_bytes())
                          for tree in (root, side) for path in tree.rglob('*') if path.is_file())

        before = snapshot()
        for args in (('list', side), ('graph', side), ('check', side), ('show', side, 'M1')):
            self.ms(*args)
        self.read('status', side)
        self.assertEqual(snapshot(), before)


# --------------------------------------------------------------------------- excluded worktrees, end to end

class Excluded(Cli):
    """Every kind of finding about excluded worktrees, through the real `status` and `dashboard show`."""
    NAMES = ('hidden-marked', 'hidden-missing', 'hidden-locked', 'hidden-broken')
    PIECES = NAMES + ('private-plan', 'private-run', 'private-value')

    def setUp(self):
        super().setUp()
        self.root = self.repo()
        self.trees = {name: self.worktree(self.root, name) for name in self.NAMES}
        self.shown_tree = self.worktree(self.root, 'visible')
        marked = self.trees['hidden-marked']
        self.put(marked, '.skillsync/no-dashboard', '')
        self.put(marked, 'docs/plans/2026-03-01-private-plan.md', plan(run='private-run', state='done'))
        self.put(marked, 'docs/plans/2026-03-02-private-plan.md', plan(link='M9/P9 private-value'))
        self.put(marked, 'docs/plans/2026-03-03-private-plan.md', b'\xff\n## A\n')
        self.put(self.shown_tree, PLAN, plan(run='run-v'))
        shutil.rmtree(self.trees['hidden-missing'])
        shutil.rmtree(self.trees['hidden-locked'])
        self.put(self.root, '.git/worktrees/hidden-locked/locked', 'private-value\n')
        (self.trees['hidden-broken'] / '.git').unlink()
        self.exclude = ', '.join(f'"../{name}"' for name in self.NAMES[1:])
        self.manifest = MANIFEST + f'dashboard:\n  worktrees:\n    exclude: [{self.exclude}]\n'

    def outputs(self, session):
        found = {}
        for command in (('status',), ('dashboard', 'show')):
            code, out, err = self.cli(*command, session)
            self.assertEqual(code, 0, err)
            found[command[-1]] = (json.loads(out), out + err)
        return found

    def test_the_control_without_exclusion_names_them(self):
        (self.trees['hidden-marked'] / '.skillsync' / 'no-dashboard').unlink()
        for label, (data, text) in self.outputs(self.root).items():
            with self.subTest(label):
                for piece in self.NAMES + ('private-plan',):
                    self.assertIn(piece, text)

    def test_nothing_of_an_excluded_worktree_is_named(self):
        self.put(self.root, '.github/.skillsync.yaml', self.manifest)
        for session in (self.root, self.shown_tree):
            for label, (data, text) in self.outputs(session).items():
                with self.subTest(session=session.name, surface=label):
                    for piece in self.PIECES:
                        self.assertNotIn(piece, text)
                    codes = {item['code'] for item in data['milestoneFindings']}
                    self.assertLessEqual({'file-skipped', 'worktree-skipped', 'unknown-plan-link'}, codes)
                    # the readiness still counts the excluded plans, only without naming them
                    package = self.pkg(data, 'M1', 'P1')
                    self.assertFalse(package['ready'])
                    self.assertIn({'code': 'has-plan', 'ref': 'P1', 'path': None}, package['blockedBy'])
                    self.assertIn('visible', [item.get('worktree') for item in package['blockedBy']])
        # the commands of the owner's session name them
        data = self.ms('list', self.root)
        text = json.dumps(data)
        for name in self.NAMES:
            self.assertIn(name, text)


# --------------------------------------------------------------------------- K21: secrets that come from worktrees and from the source

class Secrets(Cli):
    def test_secrets_of_names_branches_and_plan_headers_stay_hidden_on_every_surface(self):
        in_path = 'zq-path-' + 'secret-3141'
        in_branch = 'zq-branch-' + 'secret-2718'
        in_run = 'zq-run-' + 'secret-1618'
        pair_value = 'Zmyslone' + 'Haslo77'
        pair = 'pass' + 'word=' + pair_value
        secrets = {'DEMO_TOKEN': in_path, 'DEMO_SECRET': in_branch, 'DEMO_API_KEY': in_run}
        self.env.update(secrets)
        root = self.repo(in_path)
        self.put(root, '.github/.skillsync.yaml', MANIFEST + 'delivery:\n  mode: direct\n  base: main\n')
        self.git(root, 'switch', '-q', '-c', in_branch)
        side = self.worktree(root, f'tree-{in_path}', '-b', 'side-branch')
        other = self.worktree(root, 'plain', '-b', 'plain-branch')
        # one path, two runs: the message of `duplicate-plan-link` names the runs; the line carries a secret too
        self.put(side, PLAN, plan(run=in_run))
        self.put(other, PLAN, plan(run=pair))
        self.put(side, OTHER, plan(link=f'M9/P1 {pair}', run=in_run))
        self.put(side, '.skillsync/runs/' + in_run + '/checkpoints.md', '# x\n')
        commands = [('status', other), ('dashboard', 'show', other), ('status', side), ('dashboard', 'show', side)]
        for action in (('list',), ('graph',), ('check',), ('show', 'M1')):
            for flags in ((), ('--json',)):
                commands.append(('milestone', action[0], side, *action[1:], *flags))
                commands.append(('milestone', action[0], other, *action[1:], '--source', root, *flags))
        commands.append(('milestone', 'check', other, '--source', self.base / f'missing-{in_branch}'))
        everything = ''
        for args in commands:
            with self.subTest(command=' '.join(str(item) for item in args[:2])):
                code, out, err = self.cli(*args)
                self.assertIn(code, (0, 2), err)
                for secret in (in_path, in_branch, in_run, pair_value):
                    self.assertNotIn(secret, out + err)
                everything += out
        # the surfaces did carry the fields the secrets stand in
        for fragment in ('duplicate-plan-link', 'source-branch', 'milestoneSource', '[REDACTED]', 'has-plan'):
            self.assertIn(fragment, everything)


# --------------------------------------------------------------------------- K9: projects without milestone files are unchanged

class Unchanged(Cli):
    def clean(self, data):
        return {key: value for key, value in data.items() if key != 'generatedAt'}

    def assert_untouched(self, session):
        for command in (('status',), ('dashboard', 'show')):
            data = self.read(*command, session)
            self.assertEqual(KEYS & set(data), set(), command)
            self.assertFalse([row for row in data['plans'] if 'milestone' in row], command)
            self.assertNotIn('milestone[', json.dumps(data))

    def test_files_in_a_worktree_only_and_plans_with_the_line_elsewhere_change_nothing(self):
        root = self.repo(files=False)
        side = self.worktree(root)
        self.put(root, 'docs/plans/2026-01-05-a.md', plan(link=None))
        before = self.clean(self.read('status', root))
        self.put(root, 'docs/milestones/README.md', '# Milestones\n')
        self.put(root, 'docs/releases.md', '# Releases\n\n## Plan\n\nFree text.\n')
        self.put(side, 'docs/milestones/M1-demo.md', milestone())
        self.put(side, 'docs/releases.md', '## Release 1.0\n\nStatus: planned\n')
        self.put(side, PLAN, plan())
        self.assertEqual(self.clean(self.read('status', root)), before)
        self.assert_untouched(root)

    def test_a_worktree_session_ignores_its_own_copies_when_the_main_checkout_has_none(self):
        root = self.repo(files=False)
        side = self.worktree(root)
        self.put(side, 'docs/milestones/M1-demo.md', milestone())
        self.assert_untouched(side)

    def test_a_bare_worktree_without_files(self):
        root = self.repo(files=False)
        store = self.path('store.git')
        self.git(self.base, 'clone', '-q', '--bare', str(root), str(store))
        side = self.worktree(store, 'bare-side')
        self.put(side, 'docs/plans/2026-01-05-a.md', plan(link=None))
        self.assert_untouched(side)

    def test_a_plan_with_the_line_without_files_in_the_source(self):
        root = self.repo(files=False)
        side = self.worktree(root)
        self.put(side, PLAN, plan())
        for command in (('status',), ('dashboard', 'show')):
            with self.subTest(command[-1]):
                data = self.read(*command, side)
                self.assertEqual(KEYS & set(data), {'milestoneSource', 'milestoneFindings'})
                self.assertEqual(data['milestoneSource'], {'path': root.as_posix(), 'branch': 'main'})
                self.assertEqual([(item['code'], item['path']) for item in data['milestoneFindings']], [('milestone-unverified', PLAN)])
                self.assertEqual(data['plans'][0]['milestone'], 'M1/P1')
        report = self.read('status', side)
        self.assertEqual((report['status'], report['schema']), ('PASS', 1))


if __name__ == '__main__':
    unittest.main()
