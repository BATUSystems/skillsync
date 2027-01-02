"""CORE-2120-KOKPIT-PLANY K4: the list of the plans of a whole server (`GET /api/plans`), the document of a plan of `dashboard.plans` (`GET /api/plan-doc`), the
link plan -> worktree in `plans[]` of `/api/status` and the page parameter `?p=<id>`.

Two layers. The aggregator (`dashboard_plans_api.collect`) is tested on temporary directories without a server: copies, the choice among copies, the four states of the
link, the time of a run, ids, limits, plans of a plan source (read only), the cost of 16 tabs of 40 plans and of 185 source files. The routes are tested on the server of two
tabs of the tabs tests (a real HTTP server on a random port in a temporary directory): the fields, the cache, the readers without a session (no absolute path, no key off the
lists, fail closed), `TLS_DATA_PATHS`, the refusals of the document route."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))

from tmp_paths import child  # noqa: E402
from skillsync_workflow import dashboard_plan_sources as sources_mod  # noqa: E402
from skillsync_workflow import dashboard_plans_api as api  # noqa: E402
from skillsync_workflow import plan_worktree_link as link  # noqa: E402
from skillsync_workflow.dashboard import http as srv  # noqa: E402
from skillsync_workflow.dashboard import tls as dashboard_tls  # noqa: E402
from tests.test_skillsync_dashboard_tabs_approvals import TabsCase  # noqa: E402


def plan_text(title='Plan: Demo', status='in_progress', header='', steps=('[x] K1 pierwszy', '[ ] K2 drugi')):
    body = ''.join(f'- {step}\n' for step in steps)
    return f'# {title}\n\nStatus: {status}\n{header}\n## Progress\n\n{body}'


def tab_id(name):
    return hashlib.sha256(name.encode('utf-8')).hexdigest()[:12]


def entry(name, ident=None, branch=None, main=False):
    return link.entry_view({'id': ident or ('main' if main else tab_id(name)), 'name': name, 'branch': branch,
                            'kind': 'main' if main else 'worktree'})


class Tree(unittest.TestCase):
    """A temporary directory with helpers: tab roots with plans and run directories."""

    def setUp(self):
        self.tmp = Path(os.path.realpath(tempfile.mkdtemp(prefix='plans-api-')))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def tab(self, name, ident=None, plans=None, main=False):
        root = child(self.tmp, name)
        (root / 'docs' / 'plans').mkdir(parents=True)
        for rel, text in (plans or {}).items():
            child(root / 'docs' / 'plans', rel).write_text(text, encoding='utf-8')
        return api.TabRoot(ident or ('main' if main else tab_id(name)), name, root)

    def make_run(self, tab, run_id, moment):
        directory = tab.root / '.skillsync' / 'runs' / run_id
        directory.mkdir(parents=True, exist_ok=True)
        note = directory / 'checkpoints.md'
        note.write_text('RUN=x\n', encoding='utf-8')
        os.utime(note, (moment, moment))
        os.utime(directory, (moment, moment))

    def collect(self, tabs, entries=None, hidden=(), files=(), **kwargs):
        entries = [entry(tab.name, tab.id, main=tab.id == 'main') for tab in tabs] if entries is None else entries
        return api.collect(tabs, entries, hidden, files, **kwargs)


class Copies(Tree):
    def test_the_same_plan_in_two_tabs_is_one_row_with_two_copies(self):
        text = plan_text(header='Karta: Card-1\nWydanie: 2.12.0\nKatalog: worktree wt-a\n')
        main = self.tab('main-repo', plans={'2026-12-22-demo.md': text}, main=True)
        wta = self.tab('wt-a', plans={'2026-12-22-demo.md': text})
        found = self.collect([main, wta])
        self.assertEqual(found['count'], 1)
        row = found['items'][0]
        self.assertEqual((row['copies'], row['tab'], row['card'], row['release'], row['steps']), (2, 'main', 'Card-1', '2.12.0', {'done': 1, 'total': 2}))
        self.assertEqual(row['worktree']['state'], 'linked')
        self.assertEqual((row['worktree']['name'], row['worktree']['id']), ('wt-a', wta.id))
        self.assertEqual(row['id'], link.plan_id(api.PROJECT_SOURCE, 'docs/plans/2026-12-22-demo.md'))
        self.assertEqual(found['links'][('main', 'docs/plans/2026-12-22-demo.md')], found['links'][(wta.id, 'docs/plans/2026-12-22-demo.md')])

    def test_copies_that_differ_give_the_copy_of_the_linked_worktree(self):
        header = 'Katalog: worktree wt-a\n'
        main = self.tab('main-repo', plans={'2026-12-22-demo.md': plan_text(header=header, steps=('[ ] K1 a',))}, main=True)
        wta = self.tab('wt-a', plans={'2026-12-22-demo.md': plan_text(header=header, steps=('[x] K1 a',))})
        row = self.collect([main, wta])['items'][0]
        self.assertEqual((row['tab'], row['copies'], row['steps']), (wta.id, 1, {'done': 1, 'total': 1}))

    def test_copies_that_differ_without_a_link_give_the_newest(self):
        main = self.tab('main-repo', plans={'2026-12-22-demo.md': plan_text(steps=('[ ] K1 a',))}, main=True)
        other = self.tab('wt-b', plans={'2026-12-22-demo.md': plan_text(steps=('[x] K1 a',))})
        old = time.time() - 3600
        os.utime(main.root / 'docs' / 'plans' / '2026-12-22-demo.md', (old, old))
        row = self.collect([main, other])['items'][0]
        self.assertEqual((row['tab'], row['worktree']['state']), (other.id, 'none'))

    def test_a_plan_unknown_to_the_other_tab_is_still_listed_once(self):
        main = self.tab('main-repo', plans={'2026-12-22-a.md': plan_text('Plan: A'), '2026-12-23-b.md': plan_text('Plan: B')}, main=True)
        other = self.tab('wt-b', plans={'2026-12-22-a.md': plan_text('Plan: A')})
        found = self.collect([main, other])
        self.assertEqual([row['title'] for row in found['items']], ['Plan: B', 'Plan: A'])


class States(Tree):
    def test_the_four_states_with_their_reasons(self):
        main = self.tab('main-repo', main=True, plans={
            '2026-12-01-linked.md': plan_text(header='Katalog: worktree wt-a\n'),
            '2026-12-02-none.md': plan_text(header='Katalog: worktree (nazwa po GO plan)\n'),
            '2026-12-03-missing.md': plan_text(header='Katalog: worktree gone-dir\n'),
            '2026-12-04-hidden.md': plan_text(header='Katalog: worktree old-dir\n'),
            '2026-12-05-main.md': plan_text(header='Katalog: główny\n'),
            '2026-12-06-noline.md': plan_text()})
        wta = self.tab('wt-a')
        hidden = [link.hidden_view({'name': 'old-dir'}, 'inactive')]
        found = self.collect([main, wta], hidden=hidden)
        by = {row['path'].split('/')[-1][11:-3]: row['worktree'] for row in found['items']}
        self.assertEqual((by['linked']['state'], by['linked']['reason']), ('linked', 'name'))
        self.assertEqual((by['none']['state'], by['none']['reason']), ('none', 'placeholder'))
        self.assertEqual((by['missing']['state'], by['missing']['reason']), ('none', 'not-found'))
        self.assertEqual((by['hidden']['state'], by['hidden']['reason'], by['hidden']['id']), ('linked-hidden', 'inactive', None))
        self.assertEqual((by['main']['state'], by['main']['id']), ('linked', 'main'))
        self.assertEqual((by['noline']['state'], by['noline']['reason']), ('none', 'no-directory'))
        self.assertNotIn('candidates', by['linked'])

    def test_a_name_held_by_two_worktrees_is_decided_by_the_run_or_ambiguous(self):
        header = 'Katalog: worktree twin\nPrzebieg: 2026-12-22-demo\n'
        main = self.tab('main-repo', main=True, plans={'2026-12-22-demo.md': plan_text(header=header)})
        first = child(self.tmp, 'one')
        first.mkdir()
        second = child(self.tmp, 'two')
        second.mkdir()
        (first / 'docs' / 'plans').mkdir(parents=True)
        (second / 'docs' / 'plans').mkdir(parents=True)
        a = api.TabRoot('aaaaaaaaaaaa', 'twin', first)
        b = api.TabRoot('bbbbbbbbbbbb', 'twin', second)
        entries = [entry('main-repo', 'main', main=True), entry('twin', a.id), entry('twin', b.id)]
        found = self.collect([main, a, b], entries)
        self.assertEqual((found['items'][0]['worktree']['state'], found['items'][0]['worktree']['reason']), ('ambiguous', 'no-run-record'))
        self.assertEqual(found['items'][0]['worktree']['candidates'], ['twin', 'twin'])
        now = time.time()
        self.make_run(a, '2026-12-22-demo', now - 500)
        self.make_run(b, '2026-12-22-demo', now - 10)
        row = self.collect([main, a, b], entries)['items'][0]
        self.assertEqual((row['worktree']['state'], row['worktree']['reason'], row['worktree']['id']), ('linked', 'newest', b.id))
        self.assertEqual(len(row['worktree']['candidates']), 2)

    def test_a_hidden_worktree_carries_no_id_and_no_path(self):
        main = self.tab('main-repo', main=True, plans={'2026-12-22-x.md': plan_text(header='Katalog: worktree far\n')})
        found = self.collect([main], hidden=[link.hidden_view({'name': 'far'}, 'limit')])
        self.assertEqual(found['items'][0]['worktree'], {'id': None, 'name': 'far', 'branch': None, 'state': 'linked-hidden', 'reason': 'limit'})
        self.assertNotIn(str(self.tmp), json.dumps(found['items']))


class Awaits(Tree):
    """CORE-2130 KOKPIT-ETYKIETA K2: the rows of `/api/plans` (`collect`) carry `awaits`; a plan of `dashboard.plans` never does (D8)."""

    def fixture_tab(self, case):
        root = child(self.tmp, case)
        shutil.copytree(ROOT / 'tests' / 'fixtures' / 'dashboard' / case / 'input', root)
        return api.TabRoot('main', case, root)

    def test_the_plan_with_an_approved_spec_has_the_field_in_the_list(self):
        rows = self.collect([self.fixture_tab('readiness-blocked')])['items']
        self.assertEqual([(row['path'], row['status'], row.get('awaits')) for row in rows],
                         [('docs/plans/2026-01-11-demo-export.md', 'draft', 'goImplement')])

    def test_a_draft_plan_without_the_condition_has_no_key_in_the_list(self):
        rows = {row['path']: row for row in self.collect([self.fixture_tab('milestones')])['items']}
        self.assertEqual(rows['docs/plans/2026-01-11-raport.md']['status'], 'draft', 'control')
        for row in rows.values():
            self.assertNotIn('awaits', row)

    def spec_in(self, tab, status):
        directory = tab.root / 'docs' / 'specs'
        directory.mkdir(parents=True, exist_ok=True)
        child(directory, 'demo.md').write_text(f'# Spec: demo\n\nStatus: {status}\n', encoding='utf-8')

    def test_identical_copies_take_the_field_from_the_copy_the_page_opens(self):
        """Review r1 M1: one row for two identical copies; `awaits` follows the spec beside the copy of the linked worktree (the page opens its board)."""
        text = plan_text(status='draft', header='Spec: docs/specs/demo.md\nKatalog: worktree wt-a\n')
        for approved_in, expected in (('wt-a', 'goImplement'), ('main-repo', None)):
            with self.subTest(approved_in=approved_in):
                main = self.tab('main-repo', plans={'2026-12-22-demo.md': text}, main=True)
                wta = self.tab('wt-a', plans={'2026-12-22-demo.md': text})
                for tab in (main, wta):
                    self.spec_in(tab, 'approved' if tab.name == approved_in else 'draft')
                found = self.collect([main, wta])
                self.assertEqual((found['count'], found['items'][0]['copies'], found['items'][0]['worktree']['id']), (1, 2, wta.id), 'control: one row, the linked worktree')
                self.assertEqual(found['items'][0].get('awaits'), expected)
                if expected is None:
                    self.assertNotIn('awaits', found['items'][0])
                shutil.rmtree(main.root)
                shutil.rmtree(wta.root)

    def test_the_stamp_of_the_list_follows_a_spec(self):
        """Review r1 m2: GO plan changes the spec only; the stamp of `/api/plans` changes with it, so the cached answer is not reused."""
        main = self.tab('main-repo', plans={'2026-12-22-demo.md': plan_text(status='draft', header='Spec: docs/specs/demo.md\n')}, main=True)
        self.spec_in(main, 'draft')
        before = api.stamp([main])
        self.spec_in(main, 'approved')
        self.assertNotEqual(api.stamp([main]), before)

    def test_a_plan_of_a_source_never_has_the_field(self):
        directory = child(self.tmp, 'ops-repo') / 'docs' / 'plans'
        directory.mkdir(parents=True)
        child(directory, '2026-12-22-ops.md').write_text(plan_text('Plan: Ops', status='draft (czeka na GO implement)'), encoding='utf-8')
        found, problems = sources_mod.plan_sources({'dashboard': {'plans': [str(self.tmp / 'ops-repo')]}}, {'plans': {'roots': [str(self.tmp)]}})
        self.assertEqual(problems, [])
        rows = self.collect([self.tab('main-repo', main=True)], files=sources_mod.read_plans(found)['files'])['items']
        self.assertEqual([(row['readOnly'], row['status']) for row in rows], [(True, 'draft')], 'control: the plan of the source is listed')
        self.assertNotIn('awaits', rows[0])


class Limits(Tree):
    def test_the_limit_of_rows_and_of_a_tab_mark_the_answer_truncated(self):
        plans = {f'2026-12-{day:02d}-p.md': plan_text(f'Plan: {day}') for day in range(1, 21)}
        main = self.tab('main-repo', main=True, plans=plans)
        found = self.collect([main], limit=5)
        self.assertEqual((found['count'], found['truncated']), (5, True))
        self.assertEqual(found['items'][0]['title'], 'Plan: 20')   # the newest names first
        per_tab = self.collect([main], per_tab=8)
        self.assertEqual((per_tab['count'], per_tab['truncated']), (8, True))
        self.assertEqual(per_tab['items'][0]['title'], 'Plan: 20')
        self.assertFalse(self.collect([main])['truncated'])

    def test_a_collision_of_ids_leaves_the_later_plan_out(self):
        main = self.tab('main-repo', main=True, plans={'2026-12-01-a.md': plan_text('Plan: A'), '2026-12-02-b.md': plan_text('Plan: B')})
        with mock.patch.object(link, 'plan_id', return_value='abcdefabcdef'):
            found = self.collect([main])
        self.assertEqual(found['count'], 1)

    def test_a_symlinked_plan_file_or_directory_is_not_listed(self):
        main = self.tab('main-repo', main=True, plans={'2026-12-01-a.md': plan_text('Plan: A')})
        outside = child(self.tmp, 'outside.md')
        outside.write_text(plan_text('Plan: Outside'), encoding='utf-8')
        try:
            os.symlink(str(outside), str(main.root / 'docs' / 'plans' / '2026-12-02-link.md'))
        except (OSError, NotImplementedError):
            self.skipTest('no symlinks')
        self.assertEqual([row['title'] for row in self.collect([main])['items']], ['Plan: A'])


class Sources(Tree):
    def source(self, plans):
        repo = child(self.tmp, 'ops-repo')
        (repo / 'docs' / 'plans').mkdir(parents=True, exist_ok=True)
        for name, text in plans.items():
            child(repo / 'docs' / 'plans', name).write_text(text, encoding='utf-8')
        found, problems = sources_mod.plan_sources({'dashboard': {'plans': [str(repo)]}}, {'plans': {'roots': [str(self.tmp)]}})
        self.assertEqual(problems, [])
        return found

    def test_a_plan_of_a_source_is_read_only_and_linked_by_its_directory_line(self):
        wta = self.tab('wt-a')
        found = self.source({'2026-12-22-ops.md': plan_text('Plan: Ops', header='Karta: Card-2\nWydanie: 2.12.0\nKatalog: worktree wt-a\n')})
        read = sources_mod.read_plans(found)
        result = self.collect([wta], files=read['files'])
        row = result['items'][0]
        self.assertEqual((row['readOnly'], row['title'], row['card'], row['worktree']['state'], row['worktree']['id']), (True, 'Plan: Ops', 'Card-2', 'linked', wta.id))
        self.assertNotIn('tab', row)
        self.assertNotIn('copies', row)
        self.assertEqual(row['id'], link.plan_id(found[0].id, 'docs/plans/2026-12-22-ops.md'))
        self.assertEqual(result['index'][row['id']]['source'], found[0].id)
        self.assertNotIn(str(self.tmp), json.dumps(result['items']))

    def test_a_plan_of_a_source_without_a_directory_is_linked_to_the_worktree_that_holds_its_run(self):
        wta = self.tab('wt-a')
        other = self.tab('wt-b')
        self.make_run(wta, '2026-12-22-ops', time.time() - 5)
        read = sources_mod.read_plans(self.source({'2026-12-22-ops.md': plan_text('Plan: Ops', header='Przebieg: 2026-12-22-ops\n')}))
        row = self.collect([wta, other], files=read['files'])['items'][0]
        self.assertEqual((row['worktree']['state'], row['worktree']['reason'], row['worktree']['id']), ('linked', 'run', wta.id))
        self.assertEqual(row['run'], '2026-12-22-ops')
        none = sources_mod.read_plans(self.source({'2026-12-23-ops.md': plan_text('Plan: Ops2', header='Przebieg: 2026-12-23-none\n')}))
        self.assertEqual(self.collect([wta], files=none['files'])['items'][0]['worktree']['state'], 'none')

    def test_the_same_path_in_a_source_and_in_a_tab_are_two_plans_with_two_ids(self):
        main = self.tab('main-repo', main=True, plans={'2026-12-22-ops.md': plan_text('Plan: Ops')})
        read = sources_mod.read_plans(self.source({'2026-12-22-ops.md': plan_text('Plan: Ops')}))
        found = self.collect([main], files=read['files'])
        self.assertEqual(found['count'], 2)
        self.assertEqual(len({row['id'] for row in found['items']}), 2)
        self.assertEqual(sorted(bool(row.get('readOnly')) for row in found['items']), [False, True])


class Cost(Tree):
    def test_forty_plans_in_sixteen_tabs_and_185_files_of_a_source_stay_cheap(self):
        plans = {f'2026-11-{number:03d}-plan.md': plan_text(f'Plan: {number}', header='Karta: Card-1\nKatalog: worktree t1\n') for number in range(40)}
        tabs = [self.tab(f't{index}', plans=plans, main=index == 0) for index in range(16)]
        repo = child(self.tmp, 'ops-repo')
        (repo / 'docs' / 'plans').mkdir(parents=True)
        for number in range(185):
            (repo / 'docs' / 'plans' / f'2026-10-{number:03d}-ops.md').write_text(plan_text(f'Ops {number}', header='Katalog: worktree t3\n'), encoding='utf-8')
        sources, problems = sources_mod.plan_sources({'dashboard': {'plans': [str(repo)]}}, {'plans': {'roots': [str(self.tmp)]}})
        self.assertEqual(problems, [])
        started = time.monotonic()
        before = api.stamp(tabs, sources)
        stamped = time.monotonic() - started
        self.assertEqual(before, api.stamp(tabs, sources), 'an unchanged tree has an unchanged stamp')
        read = sources_mod.read_plans(sources)
        found = self.collect(tabs, files=read['files'])
        cold = time.monotonic() - started
        self.assertEqual((found['count'], found['truncated']), (40 + 185, False))
        self.assertEqual(sorted(row.get('copies', 0) for row in found['items'] if not row.get('readOnly'))[0], 16)
        again = time.monotonic()
        api.collect(tabs, [entry(tab.name, tab.id, main=tab.id == 'main') for tab in tabs], [], read['files'])
        warm = time.monotonic() - again
        self.assertLess(cold, 30, 'a guard, not a measurement: 40 plans x 16 tabs and 185 files of a source')
        self.assertLess(stamped, 5)
        self.assertLess(warm, 30, 'a guard, not a measurement: the second `collect` without the cache of the server')
        print(f'\nK4 cost (synthetic, 16 tabs x 40 plans + 185 source files): stamp {stamped * 1000:.0f} ms, cold {cold * 1000:.0f} ms, warm {warm * 1000:.0f} ms',
              file=sys.stderr)

    def test_the_stamp_changes_with_a_plan_file(self):
        main = self.tab('main-repo', main=True, plans={'2026-12-22-a.md': plan_text()})
        before = api.stamp([main])
        path = main.root / 'docs' / 'plans' / '2026-12-22-a.md'
        path.write_text(plan_text(steps=('[x] K1 a',)), encoding='utf-8')
        self.assertNotEqual(before, api.stamp([main]))
        child(main.root / 'docs' / 'plans', '2026-12-23-b.md').write_text(plan_text(), encoding='utf-8')
        self.assertNotEqual(api.stamp([main]), before)


class PublicRows(unittest.TestCase):
    def test_only_the_listed_keys_survive_and_a_row_that_is_not_an_object_goes(self):
        row = {'id': 'a' * 12, 'path': 'docs/plans/x.md', 'title': 'T', 'status': 'draft', 'spec': None, 'run': None, 'newField': 'x', 'sha': 'f' * 40,
               'steps': {'done': 1, 'total': 2, 'extra': 1}, 'copies': 2, 'tab': 'main', 'secret': 's',
               'worktree': {'id': 'b' * 12, 'name': 'wt', 'branch': 'feat/x', 'state': 'linked', 'reason': 'name', 'candidates': ['wt', '/abs/dir', 'C:\\x'],
                            'path': '/srv/example/wt'}}
        shown = srv.public_plan(row)
        self.assertEqual(set(shown) - {'worktree', 'steps'}, set(row) & srv.PUBLIC_PLANS_ITEM_KEYS - {'worktree', 'steps'})
        self.assertNotIn('newField', shown)
        self.assertNotIn('secret', shown)
        self.assertEqual(shown['steps'], {'done': 1, 'total': 2})
        self.assertEqual(shown['worktree'], {'id': 'b' * 12, 'name': 'wt', 'branch': 'feat/x', 'state': 'linked', 'reason': 'name', 'candidates': ['wt']})
        self.assertEqual(srv.public_plan('docs/plans/x.md'), {})
        bad = srv.public_plan({'path': 'p', 'worktree': 'not an object', 'steps': 7})
        self.assertEqual(bad, {'path': 'p'})

    def test_a_branch_or_a_name_that_looks_like_a_path_is_dropped(self):
        shown = srv.public_plan({'path': 'p', 'worktree': {'id': None, 'name': '/srv/example/wt', 'branch': 'C:\\w', 'state': 'none', 'reason': 'x'}})
        self.assertEqual((shown['worktree']['name'], shown['worktree']['branch']), (None, None))

    def test_the_lists_are_what_the_contract_says(self):
        self.assertEqual(srv.PUBLIC_PLANS_KEYS, {'schema', 'truncated', 'count', 'items', 'here'})
        self.assertEqual(srv.PUBLIC_WORKTREE_KEYS, {'id', 'name', 'branch', 'state', 'reason', 'candidates'})
        self.assertEqual(srv.PUBLIC_PLANS_ITEM_KEYS, srv.PUBLIC_PLAN_KEYS | {'id', 'tab', 'readOnly', 'sha', 'mtime', 'copyTabs'})
        self.assertNotIn('problems', srv.PUBLIC_PLANS_KEYS)
        for path in ('/api/plans', '/api/plan-doc'):
            self.assertIn(path, dashboard_tls.TLS_DATA_PATHS)
            self.assertIn(path, dashboard_tls.TLS_ALLOWED_PATHS)
            self.assertNotIn(path, dashboard_tls.TLS_OPEN_PATHS)


DEMO = 'docs/plans/2026-01-10-demo-etap-1.md'
NEWPLAN = 'docs/plans/2026-12-22-nowy.md'


class Routes(TabsCase):
    def signed(self, path):
        code, raw = self.http('GET', path, headers={'Cookie': self.session.pair})
        return code, json.loads(raw.decode('utf-8'))

    def write_plan(self, root, text, rel=NEWPLAN):
        path = Path(root) / rel
        path.write_text(text, encoding='utf-8')
        return path

    def link_text(self, name):
        return plan_text('Plan: Nowy', header=f'Karta: Card-1\nWydanie: 2.12.0\nKatalog: worktree {name}\nPrzebieg: 2026-12-22-nowy\n')

    def newest_run_in_b(self):
        """Both tabs are named `proj`: the plan names the directory twice, and the run record of the second tab is the newer one."""
        now = time.time()
        for root, moment in ((self.root_a, now - 600), (self.root_b, now - 5)):
            directory = Path(root) / '.skillsync' / 'runs' / '2026-12-22-nowy'
            directory.mkdir(parents=True, exist_ok=True)
            note = directory / 'checkpoints.md'
            note.write_text('RUN=x\n', encoding='utf-8')
            os.utime(note, (moment, moment))
            os.utime(directory, (moment, moment))

    def row(self, answer, rel=NEWPLAN):
        return next(item for item in answer['items'] if item['path'] == rel)

    def test_the_list_has_the_fields_the_contract_names(self):
        text = self.link_text(self.root_b.name)
        for root in (self.root_a, self.root_b):
            self.write_plan(root, text)
        self.newest_run_in_b()
        code, answer = self.signed('/api/plans')
        self.assertEqual(code, 200, answer)
        self.assertEqual((answer['schema'], answer['truncated'], answer['count'], answer['problems'], answer['here']), (1, False, len(answer['items']), [], True))
        row = self.row(answer)
        self.assertEqual((row['copies'], row['tab'], row['card'], row['release'], row['steps'], row['status']),
                         (2, self.id_a, 'Card-1', '2.12.0', {'done': 1, 'total': 2}, 'in_progress'))
        self.assertEqual((row['worktree']['state'], row['worktree']['reason'], row['worktree']['id'], row['worktree']['name'], row['worktree']['branch']),
                         ('linked', 'newest', self.id_b, self.root_b.name, 'feature/other'))
        self.assertEqual(row['worktree']['candidates'], [self.root_a.name, self.root_b.name])
        self.assertEqual(row['id'], link.plan_id(api.PROJECT_SOURCE, NEWPLAN))
        self.assertTrue(set(row) <= srv.PUBLIC_PLANS_ITEM_KEYS | {'sha'})
        self.assertNotIn(str(self.tmp), json.dumps(answer))

    def test_two_tabs_of_one_name_without_a_run_record_are_ambiguous(self):
        for root in (self.root_a, self.root_b):
            self.write_plan(root, self.link_text(self.root_b.name))
        code, answer = self.signed('/api/plans')
        self.assertEqual(code, 200)
        worktree = self.row(answer)['worktree']
        self.assertEqual((worktree['state'], worktree['reason'], worktree['id']), ('ambiguous', 'no-run-record', None))
        self.assertEqual(worktree['candidates'], [self.root_a.name, self.root_b.name])

    def test_status_plans_get_the_worktree_and_the_steps_on_a_server_of_several_tabs(self):
        self.write_plan(self.root_a, self.link_text(self.root_b.name))
        self.write_plan(self.root_b, self.link_text(self.root_b.name))
        self.newest_run_in_b()
        self.signed('/api/plans')   # the status takes the links of the list that was built last (it never builds it): the page asks for the list first
        code, status = self.signed(f'/api/status?tab={self.id_a}')
        self.assertEqual(code, 200)
        row = next(item for item in status['plans'] if item['path'] == NEWPLAN)
        self.assertEqual((row['card'], row['release'], row['steps']), ('Card-1', '2.12.0', {'done': 1, 'total': 2}))
        self.assertEqual((row['worktree']['state'], row['worktree']['id']), ('linked', self.id_b))
        self.assertNotIn('copies', row)
        demo = next(item for item in status['plans'] if item['path'] == DEMO)
        self.assertEqual(demo['worktree']['state'], 'none')
        self.assertIn('steps', demo)

    def test_the_status_never_waits_for_the_build_of_the_list(self):
        """M3: a cold list is built in the background; the status answers at once (without `worktree`), and other routes are not held by the build."""
        self.write_plan(self.root_a, self.link_text(self.root_b.name))
        gate, started = threading.Event(), threading.Event()
        self.addCleanup(gate.set)

        real = api.collect

        def slow(*args, **kwargs):
            started.set()
            gate.wait(20)
            return real(*args, **kwargs)
        self.reg._plans_cache = None
        with mock.patch.object(srv.dashboard_plans_api, 'collect', slow):
            begun = time.monotonic()
            code, status = self.signed(f'/api/status?tab={self.id_a}')
            self.assertEqual(code, 200)
            self.assertLess(time.monotonic() - begun, 10, 'the status did not wait for the 20 s build')
            self.assertTrue(started.wait(10), 'the build runs in the background')
            row = next(item for item in status['plans'] if item['path'] == NEWPLAN)
            self.assertNotIn('worktree', row, 'a cold list: no link yet')
            for path in ('/healthz', f'/api/status?tab={self.id_b}', '/api/tabs'):   # the lock of the build holds nothing else
                code, _body = self.signed(path)
                self.assertEqual(code, 200, path)
            gate.set()
            for _ in range(100):
                if self.reg._plans_cache is not None:
                    break
                time.sleep(0.1)
            self.assertIsNotNone(self.reg._plans_cache, 'the background build ended')
        code, status = self.signed(f'/api/status?tab={self.id_a}')
        self.assertIn('worktree', next(item for item in status['plans'] if item['path'] == NEWPLAN), 'the next status has the links')

    def test_a_stale_list_is_used_as_it_is_and_one_refresh_runs_at_a_time(self):
        self.write_plan(self.root_a, self.link_text(self.root_b.name))
        self.signed('/api/plans')
        with mock.patch.object(srv, 'PLANS_CACHE_S', 0.0), mock.patch.object(srv, 'plans_state', wraps=srv.plans_state) as state:
            self.reg._plans_refreshing.acquire()   # a refresh is running: the request starts none
            try:
                code, status = self.signed(f'/api/status?tab={self.id_a}')
            finally:
                self.reg._plans_refreshing.release()
            self.assertEqual(code, 200)
            self.assertIn('worktree', next(item for item in status['plans'] if item['path'] == NEWPLAN), 'the old links are shown')
            self.assertEqual(state.call_count, 0)

    def test_a_lasting_error_of_the_background_build_is_retried_no_sooner_than_every_ten_seconds_and_logged_once(self):
        def settle():
            for _ in range(200):
                if self.reg._plans_refreshing.acquire(blocking=False):
                    self.reg._plans_refreshing.release()
                    return
                time.sleep(0.01)
            self.fail('the refresh in the background did not end')

        self.reg._plans_cache = None
        with mock.patch.object(srv, 'plans_state', side_effect=RuntimeError('broken')) as state, mock.patch.object(srv, 'log') as logged:
            for _ in range(5):   # five polls of the status
                srv.plans_links(self.reg)
                settle()
            self.assertEqual(state.call_count, 1, 'the polls after the error start no thread')
            self.assertEqual(logged.call_count, 1, 'one line of the log')
            self.reg._plans_failed_at -= srv.PLANS_RETRY_S + 1   # ten seconds later
            srv.plans_links(self.reg)
            settle()
            self.assertEqual(state.call_count, 2, 'the next try after the pause')
            self.assertEqual(logged.call_count, 1, 'the same error is not logged again within a minute')
        with mock.patch.object(srv, 'plans_state', return_value={'links': {}}) as state:
            self.reg._plans_failed_at -= srv.PLANS_RETRY_S + 1
            srv.plans_links(self.reg)
            settle()
            self.assertEqual(state.call_count, 1)
            self.assertIsNone(self.reg._plans_failed_at, 'a success ends the pause')

    def test_a_plan_linked_to_a_worktree_without_its_copy_names_the_tabs_that_hold_it(self):
        self.write_plan(self.root_a, self.link_text(self.root_b.name))   # the plan lies in A only, the name of the directory is B's (and A's: both are named alike)
        self.newest_run_in_b()
        _, answer = self.signed('/api/plans')
        row = self.row(answer)
        self.assertEqual(row['copyTabs'], [self.id_a])
        self.assertEqual(row['worktree']['id'], self.id_b)
        code, status = self.signed(f'/api/status?p={row["id"]}')
        self.assertEqual(code, 200)
        self.assertEqual(status['plan']['path'], NEWPLAN, 'the tab that holds the file, never another plan')
        _, in_a = self.signed(f'/api/status?tab={self.id_a}&plan={NEWPLAN}')
        self.assertEqual(status['project'], in_a['project'])

    def test_a_reader_without_a_session_sees_awaits_in_the_status_and_in_the_list(self):
        """CORE-2130 KOKPIT-ETYKIETA K3."""
        self.write_plan(self.root_a, plan_text('Plan: Nowy', status='draft (czeka na GO implement)'))
        for who, ask in (('signed in', self.signed), ('anonymous', self.get_json)):
            with self.subTest(reader=who):
                code, answer = ask('/api/plans')
                self.assertEqual(code, 200, answer)
                self.assertEqual(self.row(answer).get('awaits'), 'goImplement')
                code, status = ask(f'/api/status?tab={self.id_a}')
                self.assertEqual(code, 200, status)
                row = next(item for item in status['plans'] if item['path'] == NEWPLAN)
                self.assertEqual(row.get('awaits'), 'goImplement')
                code, chosen = ask(f'/api/status?tab={self.id_a}&plan={NEWPLAN}')
                self.assertEqual((code, chosen['plan']['path'], chosen['plan'].get('awaits')), (200, NEWPLAN, 'goImplement'))

    def test_the_cache_serves_the_poll_and_a_changed_file_breaks_it(self):
        self.write_plan(self.root_a, self.link_text(self.root_b.name))
        with mock.patch.object(srv.dashboard_plans_api, 'collect', wraps=api.collect) as collect:
            self.signed('/api/plans')
            self.signed('/api/plans')
            self.signed(f'/api/status?tab={self.id_a}')
            self.assertEqual(collect.call_count, 1)
            self.write_plan(self.root_a, self.link_text(self.root_b.name).replace('[ ] K2', '[x] K2'))
            _, answer = self.signed('/api/plans')
            self.assertEqual(collect.call_count, 2)
            self.assertEqual(self.row(answer)['steps'], {'done': 2, 'total': 2})
            self.signed('/api/plans')
            self.assertEqual(collect.call_count, 2)

    def test_the_cache_expires_by_age(self):
        with mock.patch.object(srv.dashboard_plans_api, 'collect', wraps=api.collect) as collect, mock.patch.object(srv, 'PLANS_CACHE_S', 0.0):
            self.signed('/api/plans')
            self.signed('/api/plans')
            self.assertEqual(collect.call_count, 2)

    def test_a_reader_without_a_session_gets_the_lists_of_keys_and_no_path(self):
        self.write_plan(self.root_a, self.link_text(self.root_b.name) + f'\nZob. {self.root_a}/docs i /srv/example/x/y.md\n')
        code, answer = self.get_json('/api/plans')
        self.assertEqual(code, 200, answer)
        self.assertEqual(set(answer), srv.PUBLIC_PLANS_KEYS)
        self.assertNotIn('problems', answer)
        for row in answer['items']:
            self.assertTrue(set(row) <= srv.PUBLIC_PLANS_ITEM_KEYS, set(row) - srv.PUBLIC_PLANS_ITEM_KEYS)
            self.assertTrue(set(row.get('worktree', {})) <= srv.PUBLIC_WORKTREE_KEYS)
        text = json.dumps(answer)
        for forbidden in (str(self.tmp), str(self.root_a), str(self.root_b), '/srv/example'):
            self.assertNotIn(forbidden, text)

    def test_fail_closed_a_new_key_of_a_row_does_not_leave_the_server_for_a_reader_without_a_session(self):
        original = srv.plans_response
        def listed(registry):
            answer = original(registry)
            return {**answer, 'newField': 'canary-9182', 'items': [{**row, 'newField': 'canary-9182', 'worktree': {**row['worktree'], 'newField': 'canary-9182'}}
                                                                    for row in answer['items']]}
        with mock.patch.object(srv, 'plans_response', listed):
            code, anonymous = self.get_json('/api/plans')
            _, signed = self.signed('/api/plans')
        self.assertNotIn('canary-9182', json.dumps(anonymous))
        self.assertIn('canary-9182', json.dumps(signed), 'control: a session gets everything')
        original_status = srv.Board.status
        def with_row(board, plan=None):
            data = original_status(board, plan)
            data['plans'] = [{**row, 'newField': 'canary-9182'} for row in data['plans']]
            return data
        with mock.patch.object(srv.Board, 'status', with_row):
            _, status = self.get_json(f'/api/status?tab={self.id_a}')
            _, own = self.signed(f'/api/status?tab={self.id_a}')
        self.assertNotIn('canary-9182', json.dumps(status))
        self.assertTrue(status['plans'])
        self.assertIn('canary-9182', json.dumps(own), 'control: a session gets everything')

    def test_the_page_parameter_finds_the_plan_and_the_worktree(self):
        self.write_plan(self.root_a, self.link_text(self.root_b.name))
        self.write_plan(self.root_b, self.link_text(self.root_b.name), NEWPLAN)
        self.newest_run_in_b()
        _, answer = self.signed('/api/plans')
        ident = self.row(answer)['id']
        code, status = self.signed(f'/api/status?p={ident}')
        self.assertEqual(code, 200, status)
        self.assertEqual(status['plan']['path'], NEWPLAN)
        self.assertFalse(status['planAuto'])
        _, in_b = self.signed(f'/api/status?tab={self.id_b}&plan={NEWPLAN}')
        _, in_a = self.signed(f'/api/status?tab={self.id_a}&plan={NEWPLAN}')
        self.assertEqual(status['project'], in_b['project'], 'the status of the worktree of the plan')
        self.assertNotEqual(status['project'], in_a['project'])

    def test_the_page_parameter_leaves_the_other_parameters_alone(self):
        _, answer = self.signed('/api/plans')
        ident = next(item for item in answer['items'] if item['path'] == DEMO)['id']
        for query in ('?p=zzzzzzzzzzzz', '?p=0123456789ab', '?p=../../etc', f'?p={ident}&plan={DEMO}&tab={self.id_b}'):
            with self.subTest(query=query):
                code, status = self.signed('/api/status' + query)
                self.assertEqual(code, 200, status)
        code, status = self.signed(f'/api/status?plan={DEMO}&tab={self.id_b}')
        self.assertEqual((code, status['plan']['path']), (200, DEMO))
        code, unknown = self.signed('/api/status?p=0123456789ab')
        self.assertTrue(unknown['planAuto'], 'an unknown id changes nothing')

    def test_a_plan_of_a_tab_has_no_document_on_the_plan_doc_route_and_the_refusal_names_no_path(self):
        _, answer = self.signed('/api/plans')
        ident = next(item for item in answer['items'] if item['path'] == DEMO)['id']
        for query in (f'p={ident}', 'p=0123456789ab', 'p=', 'p=../../etc/passwd', ''):
            with self.subTest(query=query):
                code, body = self.signed('/api/plan-doc?' + query)
                self.assertEqual((code, body['code']), (404, 'unavailable'))
                self.assertNotIn(str(self.tmp), json.dumps(body))
                code, body = self.get_json('/api/plan-doc?' + query)
                self.assertEqual(code, 404)


class RunView(Tree):
    """M1: the run of a plan of `dashboard.plans` read from the root of a worktree: only a plain run directory of the right shape, no link, no absolute path."""

    LOG = 'RUN=2026-12-22T10:00:00+00:00\n- 10:05 zrobione: K1; w toku: K2\n- 10:40 K2 trwa\n'

    def put_run(self, root, run_id='2026-12-22-ops', log=LOG):
        directory = root / '.skillsync' / 'runs' / run_id
        directory.mkdir(parents=True, exist_ok=True)
        if log is not None:
            (directory / 'checkpoints.md').write_text(log, encoding='utf-8')
        return directory

    def view(self, root, run_id='2026-12-22-ops'):
        from skillsync_workflow.dashboard import plan_run
        return plan_run.run_view(root, run_id, plan_text('Plan: Ops'))

    def test_the_progress_the_checkpoints_and_the_ids_come_from_the_run_directory(self):
        root = self.tab('wt-a').root
        self.put_run(root)
        shown = self.view(root)
        self.assertEqual(shown['id'], '2026-12-22-ops')
        self.assertEqual([item['time'] for item in shown['checkpoints']], ['10:40', '10:05'], 'the newest first')
        self.assertEqual((shown['checkpointsTotal'], shown['reported'], shown['inProgress'], shown['start']), (2, ['K1'], ['K2'], '2026-12-22T10:00:00+00:00'))
        self.assertNotIn(str(self.tmp), json.dumps(shown))

    def test_a_run_id_of_another_shape_reads_nothing(self):
        root = self.tab('wt-a').root
        self.put_run(root)
        outside = child(self.tmp, 'outside')
        outside.mkdir()
        (outside / 'checkpoints.md').write_text(self.LOG, encoding='utf-8')
        for run_id in ('../../outside', '..', '.', '2026-12-22-ops/../x', '/etc', str(outside), '', None, 'a b', '2026-12-22-ops\0'):
            with self.subTest(run=run_id):
                self.assertIsNone(self.view(root, run_id))

    def test_a_run_directory_that_is_a_link_is_not_read(self):
        root = self.tab('wt-a').root
        outside = child(self.tmp, 'elsewhere')
        outside.mkdir()
        (outside / 'checkpoints.md').write_text(self.LOG + '- 11:00 SEKRET-POZA\n', encoding='utf-8')
        runs = root / '.skillsync' / 'runs'
        runs.mkdir(parents=True)
        try:
            os.symlink(str(outside), str(runs / '2026-12-22-ops'))
        except (OSError, NotImplementedError):
            self.skipTest('no symlinks')
        self.assertIsNone(self.view(root))

    def test_a_skillsync_directory_or_a_runs_directory_that_is_a_link_is_not_read(self):
        root = self.tab('wt-a').root
        real = child(self.tmp, 'real-skillsync')
        (real / 'runs' / '2026-12-22-ops').mkdir(parents=True)
        (real / 'runs' / '2026-12-22-ops' / 'checkpoints.md').write_text(self.LOG, encoding='utf-8')
        try:
            os.symlink(str(real), str(root / '.skillsync'))
        except (OSError, NotImplementedError):
            self.skipTest('no symlinks')
        self.assertIsNone(self.view(root))

    def test_a_log_that_is_a_link_is_no_log_and_its_content_is_never_read(self):
        root = self.tab('wt-a').root
        directory = self.put_run(root, log=None)
        outside = child(self.tmp, 'secret.md')
        outside.write_text(self.LOG + '- 11:00 SEKRET-POZA\n', encoding='utf-8')
        try:
            os.symlink(str(outside), str(directory / 'checkpoints.md'))
        except (OSError, NotImplementedError):
            self.skipTest('no symlinks')
        shown = self.view(root)
        self.assertEqual((shown['checkpoints'], shown['checkpointsTotal']), ([], 0))
        self.assertNotIn('SEKRET-POZA', json.dumps(shown))

    def test_a_missing_directory_and_a_missing_log(self):
        root = self.tab('wt-a').root
        self.assertIsNone(self.view(root))
        self.put_run(root, log=None)
        self.assertEqual(self.view(root)['checkpoints'], [])


class SingleTab(TabsCase):
    SINGLE = True

    def test_a_server_of_one_tab_has_no_worktree_in_the_plans_of_the_status_but_has_the_steps(self):
        code, raw = self.http('GET', '/api/status', headers={'Cookie': self.session.pair})
        status = json.loads(raw.decode('utf-8'))
        self.assertEqual(code, 200)
        self.assertTrue(status['plans'])
        for row in status['plans']:
            self.assertNotIn('worktree', row)
        self.assertIn('steps', next(row for row in status['plans'] if row['path'] == DEMO))
        self.assertNotIn('worktrees', status)


class SourceRoutes(TabsCase):
    def setUp(self):
        super().setUp()
        self.repo = child(self.tmp, 'ops-repo')
        (self.repo / 'docs' / 'plans').mkdir(parents=True)
        self.plan = child(self.repo / 'docs' / 'plans', '2026-12-22-ops.md')
        self.plan.write_text(plan_text('Plan: Ops', header=f'Karta: Card-3\nKatalog: worktree {self.root_b.name}\n') + f'\nSciezka {self.repo}/x\n', encoding='utf-8')
        found, _problems = sources_mod.plan_sources({'dashboard': {'plans': [str(self.repo)]}}, {'plans': {'roots': [str(self.tmp)]}})
        patcher = mock.patch.object(srv.dashboard_token, 'plan_sources', lambda project, root, manifest: (found, []))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.source_id = found[0].id
        self.reg._plan_sources_cache = None   # the setup of the server already asked for the sources (without the patch)
        self.reg._plans_cache = None

    def signed(self, path):
        code, raw = self.http('GET', path, headers={'Cookie': self.session.pair})
        return code, json.loads(raw.decode('utf-8'))

    def ident(self):
        _, answer = self.signed('/api/plans')
        return next(row for row in answer['items'] if row.get('readOnly'))

    def test_the_plan_of_a_source_is_listed_read_only_and_linked(self):
        row = self.ident()
        self.assertEqual((row['title'], row['readOnly'], row['card']), ('Plan: Ops', True, 'Card-3'))
        self.assertEqual((row['worktree']['state'], row['worktree']['reason']), ('ambiguous', 'no-run-record'), 'both tabs are named alike')
        self.assertNotIn('tab', row)
        self.assertNotIn(str(self.tmp), json.dumps(row))

    def test_its_document_comes_from_the_read_only_route_and_the_status_ignores_its_id(self):
        row = self.ident()
        code, doc = self.signed(f'/api/plan-doc?p={row["id"]}')
        self.assertEqual(code, 200, doc)
        self.assertEqual((doc['readOnly'], doc['title'], doc['path']), (True, 'Plan: Ops', 'docs/plans/2026-12-22-ops.md'))
        self.assertIn('K1', doc['html'])
        code, status = self.signed(f'/api/status?p={row["id"]}')
        self.assertEqual(code, 200)
        self.assertTrue(status['planAuto'])

    def test_a_reader_without_a_session_gets_the_document_without_a_path(self):
        row = self.ident()
        code, raw = self.http('GET', f'/api/plan-doc?p={row["id"]}')
        self.assertEqual(code, 200)
        self.assertNotIn(str(self.tmp), raw.decode('utf-8'))
        code, listed = self.get_json('/api/plans')
        self.assertNotIn(str(self.tmp), json.dumps(listed))
        self.assertTrue(any(item.get('readOnly') for item in listed['items']))

    def test_a_file_swapped_for_a_link_after_the_listing_is_refused_with_no_path(self):
        row = self.ident()
        outside = child(self.tmp, 'outside.md')
        outside.write_text('# Plan: Poza\n\nStatus: draft\n', encoding='utf-8')
        self.plan.unlink()
        try:
            os.symlink(str(outside), str(self.plan))
        except (OSError, NotImplementedError):
            self.skipTest('no symlinks')
        code, body = self.signed(f'/api/plan-doc?p={row["id"]}')
        self.assertEqual((code, body['code']), (404, 'unavailable'))
        self.assertNotIn(str(self.tmp), json.dumps(body))
        self.assertNotIn('Poza', json.dumps(body))

    def run_plan(self, name, run_id, text=None):
        plan = child(self.repo / 'docs' / 'plans', name)
        plan.write_text(text or plan_text('Plan: Run', header=f'Przebieg: {run_id}\n'), encoding='utf-8')
        self.reg._plans_cache = None
        return plan

    def run_of(self, name):
        _, answer = self.signed('/api/plans')
        row = next(item for item in answer['items'] if item['path'].endswith(name))
        return row, self.signed(f'/api/plan-doc?p={row["id"]}')

    def test_the_document_of_a_plan_carries_the_run_of_the_worktree_that_holds_it(self):
        self.run_plan('2026-12-23-run.md', '2026-12-23-run')
        directory = Path(self.root_b) / '.skillsync' / 'runs' / '2026-12-23-run'
        directory.mkdir(parents=True)
        (directory / 'checkpoints.md').write_text('RUN=2026-12-23T08:00:00+00:00\n- 08:10 zrobione: K1; w toku: K2\n', encoding='utf-8')
        row, (code, doc) = self.run_of('2026-12-23-run.md')
        self.assertEqual((row['worktree']['state'], row['worktree']['reason'], row['worktree']['id']), ('linked', 'run', self.id_b))
        self.assertEqual(code, 200, doc)
        self.assertEqual((doc['run']['id'], doc['run']['inProgress'], doc['run']['reported']), ('2026-12-23-run', ['K2'], ['K1']))
        self.assertEqual(doc['run']['checkpoints'][0]['time'], '08:10')
        self.assertNotIn(str(self.tmp), json.dumps(doc))
        code, raw = self.http('GET', f'/api/plan-doc?p={row["id"]}')   # a reader without a session: the same run, no path
        self.assertEqual(code, 200)
        self.assertIn('2026-12-23-run', raw.decode('utf-8'))
        self.assertNotIn(str(self.tmp), raw.decode('utf-8'))

    def test_a_plan_without_a_linked_worktree_or_with_an_unsafe_run_has_no_run(self):
        self.run_plan('2026-12-23-none.md', '2026-12-23-none')   # no run directory anywhere
        _row, (code, doc) = self.run_of('2026-12-23-none.md')
        self.assertEqual(code, 200)
        self.assertNotIn('run', doc)
        self.run_plan('2026-12-23-bad.md', '../../outside')
        outside = child(self.tmp, 'outside')
        outside.mkdir(exist_ok=True)
        (outside / 'checkpoints.md').write_text('- 08:10 SEKRET-POZA\n', encoding='utf-8')
        _row, (code, doc) = self.run_of('2026-12-23-bad.md')
        self.assertEqual(code, 200)
        self.assertNotIn('run', doc)
        self.assertNotIn('SEKRET-POZA', json.dumps(doc))

    def test_a_linked_plan_with_a_run_id_outside_the_pattern_has_no_run_though_the_directory_exists(self):
        """The link is given (a linked, visible worktree), the run id is not of the pattern: the directory exists in the worktree and is still never read."""
        from skillsync_workflow.dashboard import plan_run
        outside = Path(self.root_b) / '.skillsync' / 'outside'
        outside.mkdir(parents=True, exist_ok=True)
        (outside / 'checkpoints.md').write_text('- 08:10 SEKRET-POZA\n', encoding='utf-8')
        linked = {'state': 'linked', 'id': self.id_b}
        for run_id in ('../outside', '../../outside', '..', 'a/b', '.hidden', 'x' * 300):
            with self.subTest(run_id=run_id[:20]):
                text = plan_text('Plan: Run', header=f'Przebieg: {run_id}\n')
                self.assertIsNone(plan_run.run_view(Path(self.root_b), run_id, text), 'the check of the run id is the one of `run_view`')
                self.assertIsNone(srv.plan_run_of(self.reg, linked, text, 'docs/plans/x.md'), 'the answer of the route for a linked plan')

    def test_a_run_directory_that_is_a_link_in_the_worktree_gives_no_run(self):
        self.run_plan('2026-12-23-link.md', '2026-12-23-link')
        elsewhere = child(self.tmp, 'elsewhere')
        elsewhere.mkdir()
        (elsewhere / 'checkpoints.md').write_text('- 08:10 SEKRET-POZA\n', encoding='utf-8')
        runs = Path(self.root_b) / '.skillsync' / 'runs'
        runs.mkdir(parents=True, exist_ok=True)
        try:
            os.symlink(str(elsewhere), str(runs / '2026-12-23-link'))
        except (OSError, NotImplementedError):
            self.skipTest('no symlinks')
        row, (code, doc) = self.run_of('2026-12-23-link.md')
        self.assertEqual(code, 200)
        self.assertNotEqual(row['worktree']['reason'], 'run', 'a link is not a run directory')
        self.assertNotIn('run', doc)
        self.assertNotIn('SEKRET-POZA', json.dumps(doc))

    def test_a_deleted_file_is_a_refusal_not_an_error(self):
        row = self.ident()
        self.plan.unlink()
        code, body = self.signed(f'/api/plan-doc?p={row["id"]}')
        self.assertEqual((code, body['code']), (404, 'unavailable'))


if __name__ == '__main__':
    unittest.main()
