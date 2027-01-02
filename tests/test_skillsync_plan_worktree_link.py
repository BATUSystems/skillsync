"""Powiązanie plan -> worktree (`plan_worktree_link`), id planu, dedupe kopii i tokeny nagłówka planu (CORE-2120-KOKPIT-PLANY, K2)."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))

from skillsync_workflow import plan_docs, plan_text, plan_worktree_link as link  # noqa: E402


def entry(name, branch=None, main=False, run_time=None, ident=None):
    return {'id': ident or ('main' if main else name[:12].lower().ljust(12, '0')), 'name': name, 'branch': branch, 'main': main,
            'run_time': run_time}


def hidden(name, reason, branch=None):
    return {'id': name[:12].lower().ljust(12, '0'), 'name': name, 'branch': branch, 'reason': reason}


ENTRIES = [entry('Skillsync', 'main', main=True), entry('WT-A', 'feat/core-2120-kokpit-plany', run_time=200.0),
           entry('REL-2110', 'release/2.11.0', run_time=100.0)]


class Resolution(unittest.TestCase):
    def test_linked_by_directory_name(self):
        result = link.link_plan('worktree WT-A', None, ENTRIES)
        self.assertEqual((result['state'], result['reason'], result['name'], result['branch']),
                         ('linked', 'name', 'WT-A', 'feat/core-2120-kokpit-plany'))
        self.assertEqual(result['id'], ENTRIES[1]['id'])
        self.assertFalse(result['chosenNewest'])

    def test_linked_with_backticks_note_and_english_word(self):
        for raw in ('`WT-A`', 'worktree `WT-A` (rozpoczęty 28.12)', 'worktree WT-A, potem REL-2110', '**WT-A**'):
            with self.subTest(raw=raw):
                self.assertEqual(link.link_plan(raw, None, ENTRIES)['name'], 'WT-A')

    def test_path_keeps_only_the_last_segment(self):
        result = link.link_plan('/srv/someone/Repos/X-trees/WT-A/', None, ENTRIES)
        self.assertEqual((result['state'], result['name']), ('linked', 'WT-A'))
        self.assertNotIn('/home', json.dumps(result))
        windows = link.link_plan('C:\\Repos\\X-trees\\WT-A', None, ENTRIES)
        self.assertEqual(windows['name'], 'WT-A')

    def test_main_checkout(self):
        for raw in ('główny', 'main', 'Główny (repozytorium)', '`main`'):
            with self.subTest(raw=raw):
                result = link.link_plan(raw, None, ENTRIES)
                self.assertEqual((result['state'], result['reason'], result['id'], result['name']), ('linked', 'main', 'main', 'Skillsync'))

    def test_main_without_main_entry_is_none(self):
        result = link.link_plan('główny', None, [entry('A'), entry('B')])
        self.assertEqual((result['state'], result['reason']), ('none', 'no-main'))

    def test_none_without_line_or_placeholder(self):
        cases = [(None, 'no-directory'), ('', 'no-directory'), ('   ', 'no-directory'), (42, 'no-directory'),
                 ('worktree (nazwa po GO plan; katalog powstanie przy starcie)', 'placeholder'), ('worktree', 'placeholder'),
                 ('(po GO plan)', 'placeholder'), ('TBD', 'placeholder'), ('worktree …', 'placeholder'), ('..', 'placeholder'),
                 ('worktree <nazwa>', 'placeholder')]
        for raw, reason in cases:
            with self.subTest(raw=raw):
                result = link.link_plan(raw, 'feat/core-2120-kokpit-plany', ENTRIES)
                self.assertEqual((result['state'], result['reason'], result['name'], result['candidates']), ('none', reason, None, []))

    def test_unknown_name_is_none_not_found(self):
        result = link.link_plan('worktree CORE-ODDANIE', None, ENTRIES, [hidden('INNY', 'limit')])
        self.assertEqual((result['state'], result['reason']), ('none', 'not-found'))

    def test_hidden_worktree_reasons(self):
        for reason in ('unattached', 'inactive', 'limit'):
            with self.subTest(reason=reason):
                result = link.link_plan('worktree STARE', None, ENTRIES, [hidden('STARE', reason, 'feat/old')])
                self.assertEqual((result['state'], result['reason'], result['name'], result['branch']), ('linked-hidden', reason, 'STARE', 'feat/old'))

    def test_visible_wins_over_hidden_of_the_same_name(self):
        result = link.link_plan('REL-2110', None, ENTRIES, [hidden('REL-2110', 'inactive')])
        self.assertEqual((result['state'], result['reason']), ('linked', 'name'))

    def test_two_hidden_of_one_name_are_ambiguous(self):
        result = link.link_plan('STARE', None, [], [hidden('STARE', 'limit'), hidden('STARE', 'inactive')])
        self.assertEqual((result['state'], result['reason']), ('ambiguous', 'name-collision'))

    def test_name_is_case_folded_only_when_no_exact_match(self):
        self.assertEqual(link.link_plan('wt-a', None, ENTRIES)['name'], 'WT-A')
        both = [entry('Ab', run_time=1.0, ident='a' * 12), entry('ab', run_time=2.0, ident='b' * 12)]
        self.assertEqual(link.link_plan('ab', None, both)['id'], 'b' * 12)


class Candidates(unittest.TestCase):
    def pair(self, first=None, second=None, branch_a='feat/a', branch_b='feat/b'):
        return [entry('Skillsync', 'main', main=True), entry('WT', branch_a, run_time=first, ident='a' * 12),
                entry('WT', branch_b, run_time=second, ident='b' * 12)]

    def test_collision_without_any_help_is_ambiguous(self):
        result = link.link_plan('WT', None, self.pair())
        self.assertEqual((result['state'], result['reason'], result['candidates'], result['id']), ('ambiguous', 'no-run-record', ['WT', 'WT'], None))

    def test_collision_resolved_by_branch(self):
        result = link.link_plan('WT', 'feat/b', self.pair(1.0, 2.0))
        self.assertEqual((result['state'], result['reason'], result['id'], result['chosenNewest']), ('linked', 'name+branch', 'b' * 12, False))

    def test_collision_newest_run_record_wins_and_is_marked(self):
        result = link.link_plan('WT', None, self.pair(300.0, 100.0))
        self.assertEqual((result['state'], result['reason'], result['id'], result['chosenNewest']), ('linked', 'newest', 'a' * 12, True))
        self.assertEqual(len(result['candidates']), 2)

    def test_collision_with_tie_is_ambiguous(self):
        result = link.link_plan('WT', None, self.pair(5.0, 5.0))
        self.assertEqual((result['state'], result['reason']), ('ambiguous', 'tie'))

    def test_collision_narrowed_by_copies(self):
        entries = self.pair(1.0, 2.0)
        entries[2]['name'] = 'WT'
        result = link.link_plan('WT', None, entries, holders=['WT'])
        self.assertEqual(result['reason'], 'newest')   # both hold a copy by name: the newest run record decides
        other = [entry('X', run_time=1.0), entry('X', run_time=2.0)]
        self.assertEqual(link.link_plan('X', None, other, holders=['Y'])['reason'], 'newest')

    def test_invalid_branch_is_ignored(self):
        result = link.link_plan('WT', '/etc/passwd', self.pair(1.0, 2.0))
        self.assertEqual((result['reason'], result['id']), ('newest', 'b' * 12))

    def test_a_non_numeric_run_time_is_not_a_time(self):
        entries = self.pair(True, 'x')
        self.assertEqual(link.link_plan('WT', None, entries)['reason'], 'no-run-record')


class SafeValues(unittest.TestCase):
    def test_result_has_no_absolute_paths(self):
        poisoned = [{'id': 'c' * 12, 'name': '/srv/someone/secret/WT', 'branch': '/srv/someone/b', 'run_time': 1.0, 'main': False},
                    {'id': 'd' * 12, 'name': 'C:\\work\\OTHER', 'branch': 'C:\\b', 'run_time': 2.0, 'main': False}]
        views = [link.entry_view(item) for item in poisoned]
        self.assertEqual([view['name'] for view in views], ['WT', 'OTHER'])
        self.assertEqual([view['branch'] for view in views], [None, None])
        for raw in ('WT', 'OTHER'):
            dumped = json.dumps(link.link_plan(raw, None, views))
            self.assertNotIn('/home', dumped)
            self.assertNotIn('Users', dumped)

    def test_entry_view_takes_registry_entry_objects_without_the_path(self):
        class Fake:
            id, path, name, kind, branch = 'a' * 12, '/abs/WT', 'WT', 'worktree', 'feat/x'
        view = link.entry_view(Fake(), 7.5)
        self.assertEqual(view, {'id': 'a' * 12, 'name': 'WT', 'branch': 'feat/x', 'main': False, 'run_time': 7.5})
        self.assertNotIn('/abs', json.dumps(view))

    def test_hidden_views_use_reasons_of_the_registry(self):
        class Registry:
            hidden = [type('E', (), {'id': 'a' * 12, 'name': 'A', 'kind': 'worktree', 'branch': None})(),
                      type('E', (), {'id': 'b' * 12, 'name': 'B', 'kind': 'worktree', 'branch': 'x'})()]
            hidden_reasons = {'a' * 12: 'limit'}
        views = link.hidden_views(Registry())
        self.assertEqual([(view['name'], view['reason']) for view in views], [('A', 'limit'), ('B', 'hidden')])

    def test_malicious_and_overlong_values(self):
        long = 'A' * 5000
        for raw in (long, 'x' * 90, '../../etc/passwd', '..', '\x00\x1b[31m', 'a\nb', '$(rm -rf /)', 'a;b', '<script>', '"; DROP', 'ghp_' + 'a' * 36):
            with self.subTest(raw=raw[:20]):
                result = link.link_plan(raw, long, ENTRIES)
                self.assertIn(result['state'], link.STATES)
                self.assertLessEqual(len(json.dumps(result)), 600)
        self.assertEqual(link.parse_directory('x' * 90)['kind'], 'none')
        self.assertEqual(link.parse_directory('x' * 80)['kind'], 'name')
        self.assertEqual(link.parse_directory('../../etc/passwd')['name'], 'passwd')   # the last segment only; unknown to the registry
        self.assertEqual(link.link_plan('../../etc/passwd', None, ENTRIES)['state'], 'none')

    def test_secret_in_value_is_masked_before_anything_else(self):
        token = 'gh' + 'p_' + 'A1b2C3d4' * 5
        self.assertNotIn(token, json.dumps(link.header_values({'katalog': f'worktree {token}', 'karta': token})))

    def test_card_values(self):
        self.assertEqual(link.card_value('Card-2'), 'Card-2')
        self.assertEqual(link.card_value('`Agada` (druga zmiana)'), 'Agada')
        for bad in ('', '(brak)', '2fast', 'a' * 40 + '/x', 'x' * 40, '../x', 5):
            with self.subTest(bad=bad):
                self.assertIsNone(link.card_value(bad))

    def test_release_values(self):
        self.assertEqual(link.release_value('2.12.0'), '2.12.0')
        self.assertEqual(link.release_value('v2.12.0'), '2.12.0')
        self.assertEqual(link.release_value('rdzeń 1.7.0 (A + B + C + D) na main 6b6f8df'), '1.7.0')
        self.assertEqual(link.release_value('2.12'), '2.12')
        self.assertEqual(link.release_value('2.12.0-rc.1'), '2.12.0-rc.1')
        for bad in ('', 'main 6b6f8df', 'abc', '1' * 30 + '.0', 5):
            with self.subTest(bad=bad):
                self.assertIsNone(link.release_value(bad))

    def test_branch_values(self):
        self.assertEqual(link.branch_value('`feat/core-2120-kokpit-plany` (od 16edc64b)'), 'feat/core-2120-kokpit-plany')
        for bad in ('', '/abs/b', 'C:\\b', 'a/../b', 'x' * 150, 'a/..', '~root', 'b/', 7):
            with self.subTest(bad=bad):
                self.assertIsNone(link.branch_value(bad))


class PlanIds(unittest.TestCase):
    def test_id_is_stable_12_hex_of_the_pair(self):
        ident = link.plan_id('main', 'docs/plans/a.md')
        self.assertRegex(ident, r'^[0-9a-f]{12}$')
        self.assertEqual(ident, link.plan_id('main', 'docs/plans/a.md'))
        self.assertNotEqual(ident, link.plan_id('ops', 'docs/plans/a.md'))
        self.assertNotEqual(ident, link.plan_id('main', 'docs/plans/b.md'))
        self.assertNotEqual(link.plan_id('ab', 'c'), link.plan_id('a', 'bc'))   # the separator keeps the pair apart
        self.assertNotIn('plans', ident)

    def test_no_collisions_for_many_plans_and_duplicates_skipped(self):
        pairs = [(source, f'docs/plans/plan-{index}.md') for source in ('main', 'ops') for index in range(300)]
        ids = link.assign_ids(pairs + pairs[:5])
        self.assertEqual(len(ids), len(pairs))
        self.assertEqual(len(set(ids.values())), len(pairs))

    def test_a_collision_of_12_hex_skips_the_later_pair(self):
        real = link.plan_id
        link.plan_id = lambda source, rel: 'abcdef012345'
        try:
            ids = link.assign_ids([('a', 'x'), ('a', 'y'), ('b', 'x')])
        finally:
            link.plan_id = real
        self.assertEqual(ids, {('a', 'x'): 'abcdef012345'})

    def test_dedupe_copies_by_path_and_sha(self):
        items = [{'tab': 'one', 'rel': 'docs/plans/a.md', 'sha': '1'}, {'tab': 'two', 'rel': 'docs/plans/a.md', 'sha': '1'},
                 {'tab': 'two', 'rel': 'docs/plans/b.md', 'sha': '2'}, {'tab': 'three', 'rel': 'docs/plans/a.md', 'sha': '9'},
                 {'tab': 'one', 'rel': 'docs/plans/a.md', 'sha': '1'}]
        rows = link.dedupe_copies(items)
        self.assertEqual([(row['tab'], row['rel'], row['sha'], row['copies'], row['copyTabs']) for row in rows],
                         [('one', 'docs/plans/a.md', '1', 2, ['one', 'two']), ('two', 'docs/plans/b.md', '2', 1, ['two']),
                          ('three', 'docs/plans/a.md', '9', 1, ['three'])])
        self.assertNotIn('copies', items[0])   # the input is not changed


HEADER = """# Plan: demo

Status: in_progress
Przebieg: 2026-12-22-demo
{lines}

## Progress

- [x] K0 first
- [x] K1 second
- [ ] K2 third
"""


class HeaderTokens(unittest.TestCase):
    def fields(self, lines):
        return plan_text.parse_header(HEADER.format(lines=lines))[1]

    def test_polish_header_lines(self):
        fields = self.fields('Karta: Card-2\nWydanie: 2.12.0\nKatalog: worktree WT-A\nGałąź: feat/core-2120-kokpit-plany')
        self.assertEqual(link.header_values(fields), {'card': 'Card-2', 'release': '2.12.0', 'directory': 'worktree WT-A',
                                                      'branch': 'feat/core-2120-kokpit-plany'})
        self.assertEqual(link.link_from_header(fields, ENTRIES)['name'], 'WT-A')

    def test_english_aliases_read_like_polish(self):
        english = self.fields('Card: Card-2\nRelease: 2.12.0\nDirectory: worktree WT-A\nBranch: feat/core-2120-kokpit-plany')
        polish = self.fields('Karta: Card-2\nWydanie: 2.12.0\nKatalog: worktree WT-A\nGałąź: feat/core-2120-kokpit-plany')
        self.assertEqual(link.header_values(english), link.header_values(polish))
        self.assertEqual(link.link_from_header(english, ENTRIES), link.link_from_header(polish, ENTRIES))

    def test_missing_lines_give_none_values(self):
        fields = self.fields('')
        self.assertEqual(link.header_values(fields), {'card': None, 'release': None, 'directory': None, 'branch': None})
        self.assertEqual(link.link_from_header(fields, ENTRIES)['reason'], 'no-directory')
        self.assertEqual(link.link_from_header(None, ENTRIES)['state'], 'none')

    def test_tokens_are_in_the_token_table(self):
        from skillsync_workflow import protocol_tokens as pt
        for key, pl, en in (('card', 'Karta:', 'Card:'), ('release', 'Wydanie:', 'Release:'), ('directory', 'Katalog:', 'Directory:'),
                            ('branch', 'Gałąź:', 'Branch:')):
            self.assertEqual(pt.names(key), (pl, en))


class PlanRows(unittest.TestCase):
    """`list_plans` carries the new fields only when they have a value; the link lines stay internal."""

    def listing(self, lines, progress=True):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'docs/plans').mkdir(parents=True)
            text = HEADER.format(lines=lines)
            if not progress:
                text = text.split('## Progress')[0]
            (root / 'docs/plans/demo.md').write_text(text, encoding='utf-8')
            return plan_docs.list_plans(root)[0]

    def test_new_fields_with_values(self):
        row = self.listing('Karta: Card-2\nWydanie: 2.12.0\nKatalog: worktree WT-A\nBranch: feat/x')
        self.assertEqual((row['card'], row['release'], row['steps']), ('Card-2', '2.12.0', {'done': 2, 'total': 3}))
        self.assertEqual((row['directoryLine'], row['branchLine']), ('worktree WT-A', 'feat/x'))

    def test_absent_or_invalid_values_add_no_key(self):
        row = self.listing('Karta: (brak)\nWydanie: main 6b6f8df', progress=False)
        for key in ('card', 'release', 'steps', 'directoryLine', 'branchLine'):
            self.assertNotIn(key, row)

    def test_plan_content_keeps_the_old_positions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'docs/plans').mkdir(parents=True)
            path = root / 'docs/plans/demo.md'
            path.write_text(HEADER.format(lines='Spec: docs/specs/s.md\nKarta: Agada'), encoding='utf-8')
            content = plan_docs._plan_content(path, None, path, root)
        self.assertEqual((content[0], content[1], content[2], content[3], content[4]), ('Plan: demo', 'in_progress', 'docs/specs/s.md', '2026-12-22-demo', False))
        self.assertEqual(len(content), 10)   # CORE-2130 KOKPIT-ETYKIETA: `statusText` appended at the end, the old positions stay
        self.assertEqual(content[7]['card'], 'Agada')
        self.assertEqual(content[8], (2, 3))
        self.assertEqual(content[9], 'in_progress')

    def test_dashboard_row_does_not_leak_link_lines(self):
        from skillsync_workflow.dashboard import core
        self.assertIn('directoryLine', core.PLAN_ROW_INTERNAL)
        self.assertIn('branchLine', core.PLAN_ROW_INTERNAL)
        self.assertNotIn('steps', core.PLAN_ROW_INTERNAL)   # public since K4: `plans[].steps`


if __name__ == '__main__':
    unittest.main()
