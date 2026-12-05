"""`route`: sizes of knowledge records and the cut of lessons matched only by a tag (CORE-2500-KNOWPRUNE, P1: K1, K2, K9).

Contract (spec `docs/specs/2026-12-03-core-2500-knowprune.md`, "Kontrakty"; plan, decisions after pre-implement):
- `domain[].bytes`, `lessons[].bytes` = length of the file after CRLF -> LF; `size: {domain, lessons, bootstrap, total, tokens_estimate}`;
- tag-only lessons limited by `workflow.knowledge.budgets.tag_lessons` (12) and `tag_lessons_bytes` (32768); 0 disables a limit;
  ranking: more matched topics, project before layer, later position; a lesson that does not fit is skipped and the next one checked;
- lessons matched by `paths` always stay and use no limit; `lessons_omitted: [{path, title, bytes}]` in the order of the list;
- a wrong type of `budgets` or a key never gives BLOCKED (default for that key; `null` = missing);
- an unreadable record has `bytes: null`, stays out of the sums and does not change `status`.
Every file is written with `write_bytes` (no newline translation), so the sizes are the same on Linux, macOS and Windows."""
import sys
import unittest
from pathlib import Path
from unittest import mock

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from tests.test_skillsync_workflow import WorkflowFixture  # noqa: E402
from tmp_paths import child  # noqa: E402
from skillsync_workflow import knowledge_budget  # noqa: E402

LEGACY_NOTE = 'Context selection only; instructions, lessons and domain records were not executed'


def names(records):
    return [Path(record['path']).name for record in records]


class BudgetFixture(WorkflowFixture):
    def setUp(self):
        super().setUp()
        self.lessons_dir = self.root / 'docs' / 'lessons'
        self.domain_dir = self.root / 'docs' / 'domain'

    def index(self, directory, key, records):
        directory.mkdir(parents=True, exist_ok=True)
        (directory / 'index.yaml').write_bytes(yaml.safe_dump({'version': 1, key: records}, sort_keys=False).encode('utf-8'))

    def record(self, directory, name, content, title=None, **fields):
        """One record file (exact bytes) and its index entry (returned, the caller writes the index)."""
        directory.mkdir(parents=True, exist_ok=True)
        child(directory, name).write_bytes(content if isinstance(content, bytes) else content.encode('utf-8'))
        return {'path': name, 'title': title or name, **fields}

    def sized(self, directory, name, size, tags=('t',), **fields):
        return self.record(directory, name, b'x' * size, tags=list(tags), **fields)

    def project_lessons(self, *records):
        self.index(self.lessons_dir, 'lessons', list(records))

    def budgets(self, value):
        self.manifest['workflow'].setdefault('knowledge', {})['budgets'] = value
        self.save()

    def route(self, *topics, files=()):
        args = ['--topics', *topics]
        if files:
            args += ['--files', *files]
        return self.report('route', *args)


class SizeTests(BudgetFixture):
    def test_bytes_count_crlf_as_lf_and_match_size(self):
        lf = self.record(self.lessons_dir, 'lf.md', b'one\ntwo\n', tags=['t'])                     # 8
        crlf = self.record(self.lessons_dir, 'crlf.md', b'one\r\ntwo\r\n', tags=['t'])             # 8 after CRLF -> LF
        lone_cr = self.record(self.lessons_dir, 'cr.md', b'a\rb', tags=['t'])                      # 3: a lone CR stays
        self.project_lessons(lf, crlf, lone_cr)
        boot = self.record(self.domain_dir, 'boot.md', b'rule\r\nmore\r\n', load='bootstrap')     # 10
        topic = self.record(self.domain_dir, 'topic.md', b'abc\n', tags=['t'])                     # 4
        other = self.record(self.domain_dir, 'other.md', b'not routed\n', tags=['nope'])
        self.index(self.domain_dir, 'entries', [boot, topic, other])
        report = self.route('t')
        self.assertEqual([(Path(r['path']).name, r['bytes']) for r in report['lessons']], [('lf.md', 8), ('crlf.md', 8), ('cr.md', 3)])
        self.assertEqual([(Path(r['path']).name, r['bytes']) for r in report['domain']], [('boot.md', 10), ('topic.md', 4)])
        # total 33: tokens_estimate = 33 // 4 = 8 (floor, not rounding)
        self.assertEqual(report['size'], {'domain': 14, 'lessons': 19, 'bootstrap': 10, 'total': 33, 'tokens_estimate': 8})
        self.assertEqual(report['lessons_omitted'], [])
        self.assertEqual(report['status'], 'NOT_RUN')

    def test_crlf_and_lf_copies_of_one_record_have_equal_bytes(self):
        text = '---\ntags: [t]\n---\n# Lesson\n\nZażółć gęślą jaźń\n'.encode('utf-8')
        self.project_lessons(self.record(self.lessons_dir, 'a.md', text, tags=['t']),
                             self.record(self.lessons_dir, 'b.md', text.replace(b'\n', b'\r\n'), tags=['t']))
        report = self.route('t')
        self.assertEqual([r['bytes'] for r in report['lessons']], [len(text), len(text)])
        self.assertEqual(report['size']['lessons'], 2 * len(text))

    def test_bootstrap_is_the_bootstrap_part_of_domain(self):
        self.index(self.domain_dir, 'entries', [
            self.sized(self.domain_dir, 'b1.md', 100, tags=[], load='bootstrap'),
            self.sized(self.domain_dir, 'b2.md', 50, tags=[], load='bootstrap'),
            self.sized(self.domain_dir, 'plain.md', 9, tags=['t'])])
        report = self.route('t')
        # 159 // 4 = 39 (159 / 4 = 39.75 would round to 40)
        self.assertEqual(report['size'], {'domain': 159, 'lessons': 0, 'bootstrap': 150, 'total': 159, 'tokens_estimate': 39})
        without = self.route('elsewhere')
        self.assertEqual(names(without['domain']), ['b1.md', 'b2.md'])
        self.assertEqual(without['size']['bootstrap'], without['size']['domain'])

    def test_empty_project_has_zero_sizes_and_the_legacy_note(self):
        report = self.route('t')
        self.assertEqual(report['size'], {'domain': 0, 'lessons': 0, 'bootstrap': 0, 'total': 0, 'tokens_estimate': 0})
        self.assertEqual(report['lessons_omitted'], [])
        self.assertEqual(report['note'], LEGACY_NOTE)


class TwentyFiveLessonsTests(BudgetFixture):
    """K2: 25 lessons of one tag, before (limits off) and after (default limits)."""

    def make(self, size):
        self.project_lessons(*[self.sized(self.lessons_dir, f'l{n:02d}.md', size, title=f'Lesson {n:02d}') for n in range(25)])

    def test_count_limit_keeps_the_last_twelve(self):
        self.make(2000)
        self.budgets({'tag_lessons': 0, 'tag_lessons_bytes': 0})
        before = self.route('t')
        self.budgets({})
        after = self.route('t')
        all_names = [f'l{n:02d}.md' for n in range(25)]
        # before: 25 lessons, 50000 B; after: 12 lessons, 24000 B (count limit binds, the later positions win)
        self.assertEqual((len(before['lessons']), before['size']['lessons']), (25, 50000))
        self.assertEqual(names(before['lessons']), all_names)
        self.assertEqual((len(after['lessons']), after['size']['lessons']), (12, 24000))
        self.assertEqual(names(after['lessons']), all_names[13:])
        self.assertEqual(names(after['lessons_omitted']), all_names[:13])
        self.assertEqual(after['status'], 'NOT_RUN')

    def test_byte_limit_keeps_what_fits_in_32768(self):
        self.make(3000)
        self.budgets({'tag_lessons': 0, 'tag_lessons_bytes': 0})
        before = self.route('t')
        self.budgets(None)
        after = self.route('t')
        # before: 25 lessons, 75000 B; after: 10 lessons, 30000 B (an 11th would give 33000 > 32768)
        self.assertEqual((len(before['lessons']), before['size']['lessons']), (25, 75000))
        self.assertEqual((len(after['lessons']), after['size']['lessons']), (10, 30000))
        self.assertEqual(names(after['lessons']), [f'l{n:02d}.md' for n in range(15, 25)])
        self.assertEqual(len(after['lessons_omitted']), 15)

    def test_omitted_items_have_path_title_bytes_in_list_order(self):
        self.make(2000)
        report = self.route('t')
        omitted = report['lessons_omitted']
        self.assertTrue(all(set(item) == {'path', 'title', 'bytes'} for item in omitted), omitted)
        self.assertEqual([item['title'] for item in omitted], [f'Lesson {n:02d}' for n in range(13)])
        self.assertEqual({item['bytes'] for item in omitted}, {2000})
        self.assertTrue(all(item['path'].endswith(f'docs/lessons/l{n:02d}.md') for n, item in enumerate(omitted)), omitted)
        self.assertTrue(all('\\' not in item['path'] for item in omitted), omitted)
        # omitted lessons do not enter the sums
        self.assertEqual(report['size']['lessons'], 24000)
        self.assertEqual(report['size']['total'], 24000)

    def test_note_names_the_count_and_both_keys_only_when_something_is_omitted(self):
        self.make(2000)
        cut = self.route('t')
        self.assertTrue(cut['note'].startswith(LEGACY_NOTE), cut['note'])
        self.assertIn('not executed', cut['note'])
        self.assertIn('13', cut['note'])
        self.assertIn('lessons_omitted', cut['note'])
        self.assertIn('workflow.knowledge.budgets.tag_lessons ', cut['note'])
        self.assertIn('workflow.knowledge.budgets.tag_lessons_bytes', cut['note'])
        self.budgets({'tag_lessons': 0, 'tag_lessons_bytes': 0})
        full = self.route('t')
        self.assertEqual(full['lessons_omitted'], [])
        self.assertEqual(full['note'], LEGACY_NOTE)


class LimitTests(BudgetFixture):
    def test_both_limits_zero_give_the_full_list_in_the_legacy_order(self):
        """Positive control: layer lessons first, then the project index order (as in 2.4.0), nothing omitted."""
        layer_dir = self.library / 'workflow' / 'lessons'
        self.index(layer_dir, 'lessons', [self.sized(layer_dir, 'layer-a.md', 40000), self.sized(layer_dir, 'layer-b.md', 10)])
        self.project_lessons(*[self.sized(self.lessons_dir, f'p{n:02d}.md', 5000) for n in range(15)],
                             self.sized(self.lessons_dir, 'unrelated.md', 10, tags=['other']))
        self.budgets({'tag_lessons': 0, 'tag_lessons_bytes': 0})
        report = self.route('t')
        self.assertEqual(names(report['lessons']), ['layer-a.md', 'layer-b.md'] + [f'p{n:02d}.md' for n in range(15)])
        self.assertEqual(report['lessons_omitted'], [])
        self.assertEqual(report['size']['lessons'], 40000 + 10 + 15 * 5000)
        self.assertEqual(report['note'], LEGACY_NOTE)

    def test_count_zero_leaves_only_the_byte_limit(self):
        self.project_lessons(*[self.sized(self.lessons_dir, f'p{n:02d}.md', 100) for n in range(20)])
        self.budgets({'tag_lessons': 0, 'tag_lessons_bytes': 1500})
        report = self.route('t')
        self.assertEqual(len(report['lessons']), 15)
        self.assertEqual(report['size']['lessons'], 1500)   # the sum may reach the limit exactly

    def test_byte_zero_leaves_only_the_count_limit(self):
        self.project_lessons(*[self.sized(self.lessons_dir, f'p{n:02d}.md', 40000) for n in range(5)])
        self.budgets({'tag_lessons': 3, 'tag_lessons_bytes': 0})
        report = self.route('t')
        self.assertEqual(names(report['lessons']), ['p02.md', 'p03.md', 'p04.md'])
        self.assertEqual(report['size']['lessons'], 120000)

    def test_default_byte_limit_applies_when_only_count_is_zero(self):
        self.project_lessons(*[self.sized(self.lessons_dir, f'p{n:02d}.md', 10000) for n in range(5)])
        self.budgets({'tag_lessons': 0})
        report = self.route('t')
        self.assertEqual(names(report['lessons']), ['p02.md', 'p03.md', 'p04.md'])   # 30000 <= 32768 < 40000

    def test_a_lesson_over_the_limit_is_skipped_and_the_next_smaller_one_enters(self):
        # ranking = later position first: big (over the limit alone), then mid, then small
        self.project_lessons(self.sized(self.lessons_dir, 'small.md', 30), self.sized(self.lessons_dir, 'mid.md', 60),
                             self.sized(self.lessons_dir, 'big.md', 101))
        self.budgets({'tag_lessons_bytes': 100})
        report = self.route('t')
        self.assertEqual(names(report['lessons']), ['small.md', 'mid.md'])
        self.assertEqual(report['lessons_omitted'], [{'path': report['lessons_omitted'][0]['path'], 'title': 'big.md', 'bytes': 101}])
        self.assertEqual(report['size']['lessons'], 90)

    def test_a_lesson_that_does_not_fit_the_rest_is_skipped_and_a_later_ranked_one_still_checked(self):
        # ranking: c (60) in, b (50) would give 110 > 100 -> out, a (30) gives 90 -> in
        self.project_lessons(self.sized(self.lessons_dir, 'a.md', 30), self.sized(self.lessons_dir, 'b.md', 50),
                             self.sized(self.lessons_dir, 'c.md', 60))
        self.budgets({'tag_lessons_bytes': 100})
        report = self.route('t')
        self.assertEqual(names(report['lessons']), ['a.md', 'c.md'])
        self.assertEqual(names(report['lessons_omitted']), ['b.md'])

    def test_domain_records_are_never_cut(self):
        self.index(self.domain_dir, 'entries', [self.sized(self.domain_dir, f'd{n:02d}.md', 5000) for n in range(30)])
        report = self.route('t')
        self.assertEqual(len(report['domain']), 30)
        self.assertEqual(report['size']['domain'], 150000)
        self.assertEqual(report['lessons_omitted'], [])
        self.assertEqual(report['note'], LEGACY_NOTE)


class RankingTests(BudgetFixture):
    def test_more_matched_topics_win_over_a_later_position(self):
        self.project_lessons(self.sized(self.lessons_dir, 'two.md', 10, tags=['t', 'u']),
                             self.sized(self.lessons_dir, 'one.md', 10, tags=['t']),
                             self.sized(self.lessons_dir, 'one-more.md', 10, tags=['u', 'unrelated']))
        self.budgets({'tag_lessons': 1})
        report = self.route('t', 'u')
        self.assertEqual(names(report['lessons']), ['two.md'])
        self.assertEqual(names(report['lessons_omitted']), ['one.md', 'one-more.md'])

    def test_topics_are_counted_once_per_tag(self):
        """`len(set(topics) & set(tags))`: a repeated tag or topic is one match."""
        self.project_lessons(self.sized(self.lessons_dir, 'dup.md', 10, tags=['t', 't']),
                             self.sized(self.lessons_dir, 'single.md', 10, tags=['t']))
        self.budgets({'tag_lessons': 1})
        report = self.route('t', 't')
        self.assertEqual(names(report['lessons']), ['single.md'])   # equal topics -> the later position wins

    def test_later_position_wins_a_tie(self):
        self.project_lessons(*[self.sized(self.lessons_dir, name, 10) for name in ('a.md', 'b.md', 'c.md')])
        self.budgets({'tag_lessons': 2})
        report = self.route('t')
        self.assertEqual(names(report['lessons']), ['b.md', 'c.md'])
        self.assertEqual(names(report['lessons_omitted']), ['a.md'])

    def test_project_lesson_before_layer_lesson_at_a_tie(self):
        layer_dir = self.library / 'workflow' / 'lessons'
        self.index(layer_dir, 'lessons', [self.sized(layer_dir, 'layer.md', 10)])
        self.project_lessons(self.sized(self.lessons_dir, 'project.md', 10))
        self.budgets({'tag_lessons': 1})
        report = self.route('t')
        self.assertEqual(names(report['lessons']), ['project.md'])
        self.assertEqual(names(report['lessons_omitted']), ['layer.md'])

    def test_project_lesson_before_a_layer_that_lies_inside_the_project(self):
        inner = self.root / 'vendor' / 'team-layer'
        self.use_layers(('core', 'core', self.library), ('team', 'personal', inner))
        layer_dir = inner / 'workflow' / 'lessons'
        self.index(layer_dir, 'lessons', [self.sized(layer_dir, 'inner-a.md', 10), self.sized(layer_dir, 'inner-b.md', 10)])
        self.project_lessons(self.sized(self.lessons_dir, 'project.md', 10))
        self.budgets({'tag_lessons': 2})
        report = self.route('t')
        self.assertEqual(names(report['lessons']), ['inner-b.md', 'project.md'])
        self.assertEqual(names(report['lessons_omitted']), ['inner-a.md'])
        # The exact form 2.4.0 returns: the layer root as configured (absolute, links and short names not resolved), `/` separators.
        # Through `route` layer lessons always precede project lessons, so this checks the order; the origin rule is in RankingFunctionTests.
        self.assertEqual(report['lessons'][0]['path'], (layer_dir / 'inner-b.md').as_posix())

    def test_layer_lesson_with_more_topics_beats_a_project_lesson(self):
        layer_dir = self.library / 'workflow' / 'lessons'
        self.index(layer_dir, 'lessons', [self.sized(layer_dir, 'layer.md', 10, tags=['t', 'u'])])
        self.project_lessons(self.sized(self.lessons_dir, 'project.md', 10, tags=['t']))
        self.budgets({'tag_lessons': 1})
        report = self.route('t', 'u')
        self.assertEqual(names(report['lessons']), ['layer.md'])


class RankingFunctionTests(unittest.TestCase):
    """The origin criterion directly: in `route` layer lessons always precede project lessons, so there "project first" and
    "later position" agree; here a layer lesson stands later to show that the origin is ranked before the position."""

    def test_origin_ranks_before_position(self):
        project = {'path': 'p.md', 'title': 'P', 'bytes': 10}
        layer = {'path': 'l.md', 'title': 'L', 'bytes': 10}
        kept, omitted = knowledge_budget.prune_tag_lessons([(project, True, 1, True), (layer, True, 1, False)], 1, 0)
        self.assertEqual(kept, [project])
        self.assertEqual(omitted, [{'path': 'l.md', 'title': 'L', 'bytes': 10}])

    def test_unreadable_candidate_counts_as_zero_bytes(self):
        broken = {'path': 'x.md', 'title': 'X', 'bytes': None}
        fine = {'path': 'y.md', 'title': 'Y', 'bytes': 100}
        kept, omitted = knowledge_budget.prune_tag_lessons([(fine, True, 1, True), (broken, True, 1, True)], 0, 100)
        self.assertEqual((kept, omitted), ([fine, broken], []))


class PathsLessonsTests(BudgetFixture):
    def test_lessons_matched_by_paths_always_stay_and_use_no_limit(self):
        self.project_lessons(
            self.sized(self.lessons_dir, 'paths-big.md', 50000, tags=[], paths=['src/**']),
            self.sized(self.lessons_dir, 'paths-and-tag.md', 300, paths=['src/**']),
            self.sized(self.lessons_dir, 'tag-a.md', 60),
            self.sized(self.lessons_dir, 'tag-b.md', 60),
            self.sized(self.lessons_dir, 'paths-late.md', 400, tags=['t'], paths=['src/api/**']))
        self.budgets({'tag_lessons': 1, 'tag_lessons_bytes': 100})
        report = self.route('t', files=['src/api/x.py'])
        # the three lessons by `paths` stay (one bigger than the byte limit, one with the tag too); one tag-only lesson still fits
        self.assertEqual(names(report['lessons']), ['paths-big.md', 'paths-and-tag.md', 'tag-b.md', 'paths-late.md'])
        self.assertEqual(names(report['lessons_omitted']), ['tag-a.md'])
        self.assertEqual(report['size']['lessons'], 50000 + 300 + 60 + 400)

    def test_paths_lessons_stay_with_every_limit(self):
        self.project_lessons(*[self.sized(self.lessons_dir, f'p{n:02d}.md', 3000, tags=[], paths=['src/**']) for n in range(20)])
        report = self.route('t', files=['src/a.py'])
        self.assertEqual(len(report['lessons']), 20)
        self.assertEqual(report['lessons_omitted'], [])
        self.assertEqual(report['note'], LEGACY_NOTE)

    def test_list_form_cuts_across_directories_and_keeps_paths_in_list_coordinates(self):
        first = self.root / 'docs' / 'lessons'
        second = self.root / 'other' / 'docs' / 'lessons'
        self.index(first, 'lessons', [self.sized(first, 'first-a.md', 10), self.sized(first, 'first-b.md', 10)])
        self.index(second, 'lessons', [self.sized(second, 'second-a.md', 10),
                                       self.sized(second, 'second-paths.md', 10, tags=[], paths=['src/**'])])
        self.manifest['workflow']['knowledge'] = {'domain': ['docs/domain', 'other/docs/domain'],
                                                  'lessons': ['docs/lessons', 'other/docs/lessons'],
                                                  'budgets': {'tag_lessons': 2}}
        self.save()
        report = self.route('t', files=['other/src/a.py'])
        self.assertEqual(names(report['lessons']), ['first-b.md', 'second-a.md', 'second-paths.md'])
        self.assertEqual(names(report['lessons_omitted']), ['first-a.md'])


class BudgetTypesTests(BudgetFixture):
    def setUp(self):
        super().setUp()
        self.project_lessons(*[self.sized(self.lessons_dir, f'p{n:02d}.md', 100) for n in range(25)])

    def kept(self, budgets):
        self.budgets(budgets)
        report = self.route('t')
        self.assertEqual(report['status'], 'NOT_RUN')
        return len(report['lessons'])

    def test_wrong_type_of_the_whole_budgets_gives_defaults(self):
        for value in ('12', 7, ['tag_lessons', 1], True):
            with self.subTest(value=value):
                self.assertEqual(self.kept(value), 12)

    def test_wrong_type_of_a_key_gives_its_default_only(self):
        for bad in (-1, 1.5, 3.0, '3', True, False):
            with self.subTest(bad=bad):
                self.assertEqual(self.kept({'tag_lessons': bad, 'tag_lessons_bytes': 500}), 5)   # bytes limit still applied
                self.assertEqual(self.kept({'tag_lessons': 3, 'tag_lessons_bytes': bad}), 3)     # count limit still applied

    def test_null_means_missing(self):
        self.assertEqual(self.kept({'tag_lessons': None, 'tag_lessons_bytes': None}), 12)
        self.assertEqual(self.kept(None), 12)

    def test_read_budgets_reports_problems_without_quoting_the_value(self):
        values, problems = knowledge_budget.read_budgets({'knowledge': {'budgets': {'tag_lessons': 'SECRET-VALUE', 'record_bytes': -5,
                                                                                    'tag_lessons_bytes': 7}}})
        self.assertEqual((values['tag_lessons'], values['record_bytes'], values['tag_lessons_bytes']), (12, 12288, 7))
        self.assertEqual(len(problems), 2, problems)
        self.assertFalse(any('SECRET-VALUE' in p or '-5' in p for p in problems), problems)
        whole, whole_problems = knowledge_budget.read_budgets({'knowledge': {'budgets': 'SECRET-VALUE'}})
        self.assertEqual({k: whole[k] for k in knowledge_budget.DEFAULT_BUDGETS}, knowledge_budget.DEFAULT_BUDGETS)
        self.assertEqual(len(whole_problems), 1)
        self.assertNotIn('SECRET-VALUE', whole_problems[0])


class ManifestOverrideTests(BudgetFixture):
    def layer_defaults(self, budgets):
        workflow = self.library / 'workflow'
        workflow.mkdir(parents=True, exist_ok=True)
        (workflow / 'defaults.yaml').write_bytes(yaml.safe_dump({'knowledge': {'budgets': budgets}}).encode('utf-8'))

    def test_layer_defaults_set_the_budget(self):
        self.project_lessons(*[self.sized(self.lessons_dir, f'p{n:02d}.md', 10) for n in range(6)])
        self.layer_defaults({'tag_lessons': 2})
        self.assertEqual(len(self.route('t')['lessons']), 2)

    def test_manifest_overrides_one_key_of_the_layer_defaults(self):
        self.project_lessons(*[self.sized(self.lessons_dir, f'p{n:02d}.md', 10) for n in range(6)])
        self.layer_defaults({'tag_lessons': 2, 'tag_lessons_bytes': 40})
        self.budgets({'tag_lessons': 5})
        # count from the manifest (5), bytes from the layer (40): 4 lessons of 10 B
        self.assertEqual(len(self.route('t')['lessons']), 4)
        self.budgets({'tag_lessons': 5, 'tag_lessons_bytes': 0})
        self.assertEqual(len(self.route('t')['lessons']), 5)


class UnreadableRecordTests(BudgetFixture):
    """An unreadable record: `bytes: null`, out of the sums, `status` unchanged. A mock instead of chmod (no skip on any system)."""

    def test_unreadable_lesson_and_domain_record(self):
        from skillsync_workflow.project_context import load_layer_project
        from skillsync_workflow import quality
        self.project_lessons(self.sized(self.lessons_dir, 'ok.md', 10), self.sized(self.lessons_dir, 'locked.md', 20))
        self.index(self.domain_dir, 'entries', [self.sized(self.domain_dir, 'boot.md', 30, tags=[], load='bootstrap'),
                                                self.sized(self.domain_dir, 'locked-domain.md', 40, tags=[], load='bootstrap')])
        original = Path.read_bytes
        locked = {'locked.md', 'locked-domain.md'}

        def read_bytes(path):
            if path.name in locked:
                raise PermissionError(13, 'Permission denied', str(path))
            return original(path)

        root, manifest, library = load_layer_project(self.root)
        with mock.patch.object(Path, 'read_bytes', read_bytes):
            report = quality.route(root, manifest, library, [], ['t'])
        self.assertEqual(report['status'], 'NOT_RUN')
        self.assertEqual([(Path(r['path']).name, r['bytes']) for r in report['lessons']], [('ok.md', 10), ('locked.md', None)])
        self.assertEqual([(Path(r['path']).name, r['bytes']) for r in report['domain']], [('boot.md', 30), ('locked-domain.md', None)])
        self.assertEqual(report['size'], {'domain': 30, 'lessons': 10, 'bootstrap': 30, 'total': 40, 'tokens_estimate': 10})
        self.assertEqual(report['lessons_omitted'], [])
        # control: the same project without the mock reads both records
        plain = quality.route(root, manifest, library, [], ['t'])
        self.assertEqual(plain['size'], {'domain': 70, 'lessons': 30, 'bootstrap': 70, 'total': 100, 'tokens_estimate': 25})


if __name__ == '__main__':
    unittest.main()
