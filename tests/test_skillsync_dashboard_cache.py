"""CORE-2700-DASH F7.3: the document lists of the status keep (title, status) of a document header per file (`dashboard._doc_content`).
The kept answer is the one a fresh read gives: every input of the key is changed here alone, and the offers of the consents never come from it."""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
from skillsync_workflow import dashboard_history, doctext, plan_docs, plan_text  # noqa: E402
from skillsync_workflow.dashboard import core as dashboard
from layers_helpers import needs_os_symlinks  # noqa: E402
from test_skillsync_dashboard_server import PLAN, RUN, ProjectCase  # noqa: E402
from tmp_paths import descend  # noqa: E402

RUN_ID = '2026-01-10-demo'
SECRET_NAME = 'DEMO_CACHE_API_TOKEN'
SECRET = 'zq' + 'x7-demo-' + 'value-12345'
PAST_NS = 1_700_000_000_000_000_000
DOC = 'docs/design/a.md'


def document(title, status='draft'):
    return f'# {title}\n\nStatus: {status}\n\n## Body\n\ntext\n'


class CacheCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='doc-cache-')).resolve()
        self.addCleanup(shutil.rmtree, self.root, True)
        for cache in (dashboard._DOC_CACHE, dashboard._PLAN_CACHE, dashboard._SPEC_CACHE):
            cache.clear()
            self.addCleanup(cache.clear)
        # the files of a test are written just now: without this nothing would be kept (the window has its own tests)
        self.patch(dashboard, 'DOC_SETTLE_NS', 0)
        self.patch(plan_docs, 'DOC_SETTLE_NS', 0)   # M3: `plan_docs` reads its own name
        environment = mock.patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop(SECRET_NAME, None)
        self.write(DOC, document('Alpha'))
        self.write('docs/specs/s.md', document('Spec one'))
        self.write('docs/plans/p.md', document('Plan one'))
        self.write('docs/domain/d.md', document('Domain one'))
        self.write(f'.skillsync/runs/{RUN_ID}/notes.md', document('Notes'))

    def patch(self, target, name, value):
        patcher = mock.patch.object(target, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def write(self, rel, text, ns=PAST_NS):
        path = descend(self.root, rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode('utf-8'))
        os.utime(path, ns=(ns, ns))
        return path

    def groups(self, lang='pl'):
        return dashboard.doc_groups(self.root, ['docs/specs/s.md'], [f'.skillsync/runs/{RUN_ID}/notes.md'], RUN_ID, lang)

    def fresh(self, lang='pl'):
        """The answer without anything kept (the reference of every comparison)."""
        with mock.patch.object(dashboard, '_DOC_CACHE', {}):
            return self.groups(lang)

    def items(self):
        return {item['path']: item for group in self.groups() for item in group['items']}

    def reads(self, call=None):
        real, calls = dashboard.read_masked, []

        def counting(path, *args, **kwargs):
            calls.append(Path(path).name)
            return real(path, *args, **kwargs)

        with mock.patch.object(dashboard, 'read_masked', counting), mock.patch.object(doctext, 'read_masked', counting), mock.patch.object(plan_docs, 'read_masked', counting):
            (call or self.groups)()
        return calls


class SameAnswer(CacheCase):
    def test_the_second_call_reads_nothing_and_answers_as_a_fresh_one(self):
        self.assertEqual(len(self.reads()), 5)
        self.assertEqual(self.reads(), [])
        self.assertEqual(self.groups(), self.fresh())

    def test_the_language_changes_the_labels_and_nothing_stays_of_the_other(self):
        polish = self.groups('pl')
        english = self.groups('en')
        self.assertEqual(english, self.fresh('en'))
        self.assertNotEqual([group['label'] for group in english], [group['label'] for group in polish])
        self.assertEqual(self.groups('pl'), polish)

    def test_a_returned_structure_may_be_changed_without_a_trace(self):
        first = self.groups()
        reference = json.loads(json.dumps(first))
        for group in first:
            for item in group['items']:
                item.update(title='broken', status='broken', path='broken', mtime='broken')
            group['items'].clear()
        first.clear()
        self.assertEqual(self.groups(), reference)

    def test_a_removed_file_goes_and_a_new_one_comes(self):
        self.assertIn(DOC, self.items())
        (self.root / DOC).unlink()
        self.write('docs/design/b.md', document('Beta'))
        found = self.items()
        self.assertNotIn(DOC, found)
        self.assertEqual(found['docs/design/b.md']['title'], 'Beta')
        self.assertEqual(self.groups(), self.fresh())

    def test_a_title_from_the_file_name_follows_the_file(self):
        self.write(DOC, 'no heading\n')
        self.write('docs/design/b.md', 'no heading\n')
        found = self.items()
        self.assertEqual((found[DOC]['title'], found['docs/design/b.md']['title']), ('a', 'b'))
        self.assertEqual(self.groups(), self.fresh())

    def test_the_milestone_documents_use_the_same_key(self):
        self.write('docs/milestones/M1-base.md', document('Base'))
        fields = {'milestones': [{'path': 'docs/milestones/M1-base.md'}], 'milestoneSource': {'path': str(self.root)}}
        call = lambda: dashboard.milestone_group(self.root, fields)   # noqa: E731
        self.assertEqual(call()['items'][0]['title'], 'Base')
        self.assertEqual(self.reads(call), [])
        self.write('docs/milestones/M1-base.md', document(f'Base {SECRET}'))
        self.assertEqual(call()['items'][0]['title'], f'Base {SECRET}')
        os.environ[SECRET_NAME] = SECRET
        self.assertEqual(call()['items'][0]['title'], 'Base [REDACTED]')

    def test_the_whole_status_and_the_mask_setting(self):
        manifest = {'language': 'pl'}

        def status(mask):
            data = dashboard.build_status(self.root, manifest={**manifest, 'tests': {'mask': mask}}, ahead=lambda *a: {})
            data.pop('generatedAt')
            return dashboard.finalize_show(data, mask == 'on')

        for mask in ('off', 'on', 'off'):
            warm = status(mask)
            with mock.patch.object(dashboard, '_DOC_CACHE', {}):
                self.assertEqual(status(mask), warm)


class LinksAfterTheWarmUp(CacheCase):
    @needs_os_symlinks
    def test_a_file_replaced_by_a_link_out_of_the_project_leaves_the_list(self):
        outside = Path(tempfile.mkdtemp(prefix='doc-cache-outside-')).resolve()
        self.addCleanup(shutil.rmtree, outside, True)
        target = outside / 'other.md'
        target.write_text(document('Outside'), encoding='utf-8')
        self.assertIn(DOC, self.items())
        self.assertEqual(self.reads(), [])
        path = descend(self.root, 'docs/design') / 'a.md'
        path.unlink()
        os.symlink(target, path)
        found = self.items()
        self.assertNotIn(DOC, found)
        self.assertNotIn('Outside', [item['title'] for item in found.values()])
        self.assertIsNone(dashboard.doc_item(self.root, DOC))


class EveryInputOfTheKey(CacheCase):
    def title(self):
        return self.items()[DOC]['title']

    def warm(self):
        self.assertEqual(self.title(), 'Alpha')
        self.assertEqual(self.reads(), [])

    def test_the_same_length_with_another_mtime(self):
        self.warm()
        self.write(DOC, document('Bravo'), ns=PAST_NS + 1_000_000_000)
        self.assertEqual(self.title(), 'Bravo')

    def test_another_size_with_the_same_mtime(self):
        self.warm()
        self.write(DOC, document('Alpha and more'))
        self.assertEqual(self.title(), 'Alpha and more')

    def test_the_same_length_and_a_restored_mtime(self):
        """Seen through the change time. On Windows `st_ctime` is the creation time: a rewrite in place that restores the mtime may keep
        the old title there (a known limit of the key), so only a title of this file is required."""
        self.warm()
        time.sleep(0.05)   # a later tick of the file system clock for the change time
        self.write(DOC, document('Bravo'))
        self.assertIn(self.title(), ('Alpha', 'Bravo') if os.name == 'nt' else ('Bravo',))

    def test_an_atomic_replacement_with_the_same_size_and_mtime(self):
        self.warm()
        other = self.write('docs/design/.a.tmp', document('Bravo'))
        os.replace(other, self.root / DOC)
        self.assertEqual(self.title(), 'Bravo')

    def test_every_field_of_the_stat_is_a_part_of_the_key(self):
        base = {'st_dev': 1, 'st_ino': 2, 'st_mtime_ns': 3, 'st_ctime_ns': 4, 'st_size': 5}
        stamp = dashboard._doc_stamp(SimpleNamespace(**base))
        for name in base:
            with self.subTest(name):
                self.assertNotEqual(dashboard._doc_stamp(SimpleNamespace(**{**base, name: 99})), stamp)

    def test_a_secret_of_the_environment_added_and_removed_after_the_warm_up(self):
        self.write(DOC, document(f'Key {SECRET}', status=f'draft ({SECRET})'))
        self.assertEqual(self.title(), f'Key {SECRET}')
        self.assertEqual(self.reads(), [])
        os.environ[SECRET_NAME] = SECRET
        self.assertEqual(self.title(), 'Key [REDACTED]')
        self.assertNotIn(SECRET, json.dumps(self.groups()))
        self.assertEqual(self.groups(), self.fresh())
        del os.environ[SECRET_NAME]
        self.assertEqual(self.title(), f'Key {SECRET}')

    def test_secrets_that_change_during_the_read_keep_nothing(self):
        self.write(DOC, document(f'Key {SECRET}'))
        os.environ[SECRET_NAME] = SECRET
        real = dashboard.read_masked

        def without_the_secret(path, *args):
            os.environ.pop(SECRET_NAME, None)
            return real(path, *args)

        with mock.patch.object(dashboard, 'read_masked', without_the_secret), mock.patch.object(doctext, 'read_masked', without_the_secret), mock.patch.object(plan_docs, 'read_masked', without_the_secret):
            dashboard.doc_item(self.root, DOC)
        os.environ[SECRET_NAME] = SECRET
        self.assertEqual(dashboard.doc_item(self.root, DOC)['title'], 'Key [REDACTED]')

    def test_the_header_limit(self):
        self.warm()
        with mock.patch.object(dashboard, 'HEADER_BYTES', 4), mock.patch.object(plan_docs, 'HEADER_BYTES', 4), mock.patch.object(plan_text, 'HEADER_BYTES', 4):
            self.assertEqual(self.title(), 'Al')

    def test_a_file_changed_during_the_read_is_read_again(self):
        real = dashboard.read_masked

        def changed_after_the_read(path, *args):
            text = real(path, *args)
            self.write(DOC, document('Bravo'), ns=PAST_NS + 1_000_000_000)
            return text

        with mock.patch.object(dashboard, 'read_masked', changed_after_the_read), mock.patch.object(doctext, 'read_masked', changed_after_the_read), mock.patch.object(plan_docs, 'read_masked', changed_after_the_read):
            self.assertEqual(dashboard.doc_item(self.root, DOC)['title'], 'Alpha')
        self.assertEqual(self.title(), 'Bravo')

    def test_a_file_written_a_moment_ago_is_not_kept(self):
        with mock.patch.object(dashboard, 'DOC_SETTLE_NS', 3_600_000_000_000), mock.patch.object(plan_docs, 'DOC_SETTLE_NS', 3_600_000_000_000):
            self.write(DOC, document('Alpha'), ns=time.time_ns())
            self.assertEqual(len(self.reads()), 5)
            self.assertEqual(len(self.reads()), 5)
        self.assertEqual(dashboard._DOC_CACHE, {})

    def test_the_age_is_taken_before_the_read(self):
        """A pause between `stat` and the end of the read must not make a file just written look settled."""
        clock = [time.time_ns()]
        real = dashboard.read_masked

        def paused(path, *args):
            text = real(path, *args)
            clock[0] += 10_000_000_000
            return text

        with mock.patch.object(dashboard, 'DOC_SETTLE_NS', 2_000_000_000), mock.patch.object(plan_docs, 'DOC_SETTLE_NS', 2_000_000_000):
            self.write(DOC, document('Alpha'), ns=clock[0])
            clock[0] = time.time_ns()
            with mock.patch.object(dashboard.time, 'time_ns', lambda: clock[0]), mock.patch.object(dashboard, 'read_masked', paused), mock.patch.object(doctext, 'read_masked', paused), mock.patch.object(plan_docs, 'read_masked', paused):
                self.assertEqual(dashboard.doc_item(self.root, DOC)['title'], 'Alpha')
        self.assertEqual(dashboard._DOC_CACHE, {})

    def test_a_file_with_a_time_of_the_future_is_not_kept(self):
        """The modification time counts too: here only it is not settled (the change time is 10 s old for the patched clock)."""
        later = time.time_ns() + 3_600_000_000_000
        self.write(DOC, document('Alpha'), ns=later)
        now = time.time_ns() + 10_000_000_000
        with mock.patch.object(dashboard, 'DOC_SETTLE_NS', 2_000_000_000), mock.patch.object(plan_docs, 'DOC_SETTLE_NS', 2_000_000_000), mock.patch.object(dashboard.time, 'time_ns', lambda: now):
            self.assertEqual(dashboard.doc_item(self.root, DOC)['title'], 'Alpha')
            self.assertEqual(dashboard._DOC_CACHE, {})
            self.assertEqual(self.reads(lambda: dashboard.doc_item(self.root, DOC)), ['a.md'])

    def test_the_settle_window_ends(self):
        with mock.patch.object(dashboard, 'DOC_SETTLE_NS', 2_000_000_000), mock.patch.object(plan_docs, 'DOC_SETTLE_NS', 2_000_000_000):
            now = time.time_ns()
            with mock.patch.object(dashboard.time, 'time_ns', lambda: now + 10_000_000_000):
                self.groups()
                self.assertEqual(self.reads(), [])


def plan_document(title, mark=' ', status='draft', run='2026-01-10-demo'):
    return f'# {title}\n\nStatus: {status}\nPrzebieg: {run}\n\n## Progress\n\n- [{mark}] S1 step\n'


class PlanSpecAndRecordCaches(CacheCase):
    """The same key for the rows of the plans and specs (`list_plans`, `list_specs`: the page, the choice of the plan, the waiting flag)
    and for the checkpoint records (`run_records`)."""
    PLAN = 'docs/plans/p.md'
    SPEC = 'docs/specs/s.md'
    RECORDS = '.skillsync/runs/demo-run.json'

    def setUp(self):
        super().setUp()
        dashboard._RECORD_CACHE.clear()
        self.addCleanup(dashboard._RECORD_CACHE.clear)
        self.write(self.PLAN, plan_document('Alpha'))
        self.write(self.SPEC, document('Alpha'))
        self.write(self.RECORDS, self.record('FAIL'))

    @staticmethod
    def record(status):
        row = {'step': 'S1', 'status': status, 'next': 'n', 'recorded_at': '2026-01-10T10:00:00+00:00',
               'provenance': 'operator-recorded', 'attempt': 1, 'cost': None, 'duration_seconds': None,
               'fingerprint': {'head': None, 'digest': 'a' * 64}, 'evidence': [{'path': 'docs/x.md', 'sha256': 'b' * 64}]}
        return json.dumps({'schema_version': 1, 'checkpoints': [row]})

    def plan(self):
        row = dashboard.list_plans(self.root)[0]
        return row['title'], row['complete'], row['run']

    def spec(self):
        return dashboard.list_specs(self.root)[0]['title']

    def step(self):
        return dashboard.run_records(self.root, 'demo-run')['S1'][1]

    def warm(self):
        self.assertEqual((self.plan(), self.spec(), self.step()), (('Alpha', False, '2026-01-10-demo'), 'Alpha', 'FAIL'))
        self.assertEqual(self.reads(lambda: (self.plan(), self.spec())), [], 'control: the answers are kept')

    def changed(self):
        return self.plan(), self.spec(), self.step()

    AFTER = (('Bravo', True, '2026-01-10-demo'), 'Bravo', 'PASS')

    def texts(self):
        return ((self.PLAN, plan_document('Bravo', 'x')), (self.SPEC, document('Bravo')), (self.RECORDS, self.record('PASS')))

    def test_an_atomic_replacement_with_the_same_size_and_mtime(self):
        self.warm()
        for rel, text in self.texts():
            target = descend(self.root, rel)
            self.assertEqual(len(text.encode('utf-8')), target.stat().st_size, 'control: the same size')
            os.replace(self.write('.new', text), target)
            self.assertEqual(target.stat().st_mtime_ns, PAST_NS, 'control: the same mtime')
        self.assertEqual(self.changed(), self.AFTER)

    def test_a_rewrite_in_place_with_the_same_size_and_a_restored_mtime(self):
        """Seen through the change time; on Windows `st_ctime` is the creation time (the known limit of the key)."""
        self.warm()
        time.sleep(0.05)   # a later tick of the file system clock for the change time
        for rel, text in self.texts():
            self.write(rel, text)
        before = (('Alpha', False, '2026-01-10-demo'), 'Alpha', 'FAIL')
        self.assertIn(self.changed(), (before, self.AFTER) if os.name == 'nt' else (self.AFTER,))

    def test_a_secret_of_the_environment_added_and_removed_after_the_warm_up(self):
        self.write(self.PLAN, plan_document(f'Key {SECRET}', run=SECRET))
        self.write(self.SPEC, document(f'Key {SECRET}'))
        shown = (f'Key {SECRET}', False, SECRET)
        self.assertEqual((self.plan(), self.spec()), (shown, f'Key {SECRET}'))
        os.environ[SECRET_NAME] = SECRET
        self.assertEqual((self.plan(), self.spec()), (('Key [REDACTED]', False, '[REDACTED]'), 'Key [REDACTED]'))
        del os.environ[SECRET_NAME]
        self.assertEqual((self.plan(), self.spec()), (shown, f'Key {SECRET}'))

    def test_secrets_that_change_during_the_read_are_never_answered_from_the_cache(self):
        self.write(self.PLAN, plan_document(f'Key {SECRET}'))
        self.write(self.SPEC, document(f'Key {SECRET}'))
        os.environ[SECRET_NAME] = SECRET
        real = dashboard.read_masked

        def without_the_secret(path, *args):
            os.environ.pop(SECRET_NAME, None)
            return real(path, *args)

        with mock.patch.object(dashboard, 'read_masked', without_the_secret), mock.patch.object(doctext, 'read_masked', without_the_secret), mock.patch.object(plan_docs, 'read_masked', without_the_secret):
            self.plan(), self.spec()
        os.environ[SECRET_NAME] = SECRET
        self.assertEqual((self.plan()[0], self.spec()), ('Key [REDACTED]', 'Key [REDACTED]'))

    def record_reads(self):
        from skillsync_workflow import runs
        real, calls = runs._read, []
        with mock.patch.object(runs, '_read', lambda path, **kw: (calls.append(path.name), real(path, **kw))[1]):   # the page passes its open handle (`doc=`)
            self.step()
        return calls

    def test_a_file_written_a_moment_ago_is_read_at_every_call(self):
        """Two writes of the same size in one tick of the file system clock leave `stat` unchanged."""
        with mock.patch.object(dashboard, 'DOC_SETTLE_NS', 3_600_000_000_000), mock.patch.object(plan_docs, 'DOC_SETTLE_NS', 3_600_000_000_000):
            call = lambda: (self.plan(), self.spec())   # noqa: E731
            for _ in range(2):
                self.assertEqual(sorted(self.reads(call)), ['p.md', 's.md'])
                self.assertEqual(self.record_reads(), ['demo-run.json'])

    def test_the_age_is_taken_before_the_read(self):
        real = dashboard.read_masked
        for call, read in ((self.plan, ['p.md']), (self.spec, ['s.md'])):
            clock = [time.time_ns()]

            def paused(path, *args):
                text = real(path, *args)
                clock[0] += 10_000_000_000
                return text

            with mock.patch.object(dashboard, 'DOC_SETTLE_NS', 2_000_000_000), mock.patch.object(plan_docs, 'DOC_SETTLE_NS', 2_000_000_000), mock.patch.object(dashboard.time, 'time_ns', lambda: clock[0]):
                with mock.patch.object(dashboard, 'read_masked', paused), mock.patch.object(doctext, 'read_masked', paused), mock.patch.object(plan_docs, 'read_masked', paused):
                    call()
                self.assertEqual(self.reads(call), read)

    def test_a_settled_file_is_read_once(self):
        with mock.patch.object(dashboard, 'DOC_SETTLE_NS', 2_000_000_000), mock.patch.object(plan_docs, 'DOC_SETTLE_NS', 2_000_000_000):
            now = time.time_ns() + 10_000_000_000
            with mock.patch.object(dashboard.time, 'time_ns', lambda: now):
                self.warm()
                self.assertEqual(self.record_reads(), [])

    def test_a_settled_record_is_read_once_when_the_name_and_the_handle_disagree_on_the_change_time(self):
        """On Windows `st_ctime` of `lstat` by the name is the creation time and differs from the one of the open handle (a few ms seen
        on Python 3.13). The entry is looked up with the stamp of `lstat`, so it is stored with that stamp, not with the one of the handle."""
        real = Path.lstat

        def lstat(path, *args, **kwargs):
            info = real(path, *args, **kwargs)
            if path.name != 'demo-run.json':
                return info
            fields = {name: getattr(info, name) for name in dir(info) if name.startswith('st_')}
            return SimpleNamespace(**{**fields, 'st_ctime_ns': info.st_ctime_ns + 7_000_000})
        with mock.patch.object(dashboard, 'DOC_SETTLE_NS', 2_000_000_000), mock.patch.object(plan_docs, 'DOC_SETTLE_NS', 2_000_000_000), mock.patch.object(Path, 'lstat', lstat):
            now = time.time_ns() + 10_000_000_000
            with mock.patch.object(dashboard.time, 'time_ns', lambda: now):
                self.warm()
                self.assertEqual(self.record_reads(), [])

    def test_the_spec_of_a_plan_just_written_is_a_part_of_the_waiting_signature(self):
        """`Board.waiting_signature` takes the `Spec:` of a plan from `_PLAN_CACHE`: a plan that is not settled yet must be there too."""
        from skillsync_workflow.dashboard import http as dashboard_http
        self.write(self.PLAN, plan_document('Alpha').replace('Przebieg:', f'Spec: {DOC}\nPrzebieg:'))
        board = dashboard_http.Board(self.root)
        self.addCleanup(board.stop.set)
        with mock.patch.object(dashboard, 'DOC_SETTLE_NS', 3_600_000_000_000), mock.patch.object(plan_docs, 'DOC_SETTLE_NS', 3_600_000_000_000):
            dashboard.list_plans(self.root)
            before = board.waiting_signature()
            self.write(DOC, document('Alpha and more'))
            self.assertNotEqual(board.waiting_signature(), before)

    def test_the_rows_of_the_status_agree_with_the_chosen_plan_after_a_replacement(self):
        def status():
            return dashboard.build_status(self.root, self.PLAN, manifest={}, ahead=lambda *a: {})

        status()
        os.replace(self.write('.new', plan_document('Bravo', 'x')), self.root / self.PLAN)
        data = status()
        row = next(row for row in data['plans'] if row['path'] == self.PLAN)
        self.assertEqual((row['title'], data['plan']['title']), ('Bravo', 'Bravo'))


class HistoryRows(CacheCase):
    """The rows of "History" (`dashboard_history.collect`: title, status and the sha that `plan-status` is asked with) use the same key."""
    PLAN = 'docs/plans/p.md'

    def setUp(self):
        super().setUp()
        dashboard_history._cache.clear()
        self.addCleanup(dashboard_history._cache.clear)
        self.write(self.PLAN, document('Alpha', 'done'))

    def row(self):
        rows = dashboard_history.collect([dashboard_history.TabRoot('main', 'demo', self.root)])['items']
        found = next(row for row in rows if row['path'] == self.PLAN)
        return found['title'], found['sha']

    def expected(self, title):
        return title, dashboard.file_sha(self.root / self.PLAN)

    def plan_reads(self):
        """CORE-2800-PLAN-READ (K12c): the history reads a plan through `doc_open`, so the read of its content is `Doc.read` (`Doc.name` is the file name)."""
        real, calls = dashboard.doc_open.Doc.read, []
        with mock.patch.object(dashboard.doc_open.Doc, 'read', lambda doc, limit: (calls.append(doc.name), real(doc, limit))[1]):
            self.row()
        return calls

    def warm(self):
        self.assertEqual(self.row(), self.expected('Alpha'))
        self.assertEqual(self.plan_reads(), [], 'control: the row is kept')

    def test_an_atomic_replacement_with_the_same_size_and_mtime(self):
        self.warm()
        target = self.root / self.PLAN
        size = target.stat().st_size
        os.replace(self.write('.new', document('Bravo', 'done')), target)
        self.assertEqual((target.stat().st_size, target.stat().st_mtime_ns), (size, PAST_NS), 'control: the same size and mtime')
        self.assertEqual(self.row(), self.expected('Bravo'))

    def test_a_rewrite_in_place_with_the_same_size_and_a_restored_mtime(self):
        """Seen through the change time; on Windows `st_ctime` is the creation time (the known limit of the key)."""
        self.warm()
        before = self.row()
        time.sleep(0.05)   # a later tick of the file system clock for the change time
        self.write(self.PLAN, document('Bravo', 'done'))
        after = self.expected('Bravo')
        self.assertIn(self.row(), (before, after) if os.name == 'nt' else (after,))

    def test_a_secret_of_the_environment_added_after_the_warm_up(self):
        self.write(self.PLAN, document(f'Key {SECRET}', 'done'))
        self.assertEqual(self.row()[0], f'Key {SECRET}')
        os.environ[SECRET_NAME] = SECRET
        self.assertEqual(self.row()[0], 'Key [REDACTED]')

    def test_a_file_written_a_moment_ago_is_read_at_every_call(self):
        with mock.patch.object(dashboard, 'DOC_SETTLE_NS', 3_600_000_000_000), mock.patch.object(plan_docs, 'DOC_SETTLE_NS', 3_600_000_000_000):
            for _ in range(2):
                self.assertEqual(self.plan_reads(), ['p.md'])


class FailuresAndLimits(CacheCase):
    def test_an_unreadable_file_is_tried_again(self):
        def refused(path, *args):
            raise PermissionError('locked')

        with mock.patch.object(dashboard, 'read_masked', refused), mock.patch.object(doctext, 'read_masked', refused), mock.patch.object(plan_docs, 'read_masked', refused):
            self.assertIsNone(dashboard.doc_item(self.root, DOC))
        self.assertEqual(dashboard.doc_item(self.root, DOC)['title'], 'Alpha')

    def test_an_exception_of_the_parser_is_not_kept(self):
        def broken(text):
            raise RuntimeError('broken')

        with mock.patch.object(dashboard, 'parse_header', broken), mock.patch.object(plan_docs, 'parse_header', broken), mock.patch.object(plan_text, 'parse_header', broken), self.assertRaises(RuntimeError):
            dashboard.doc_item(self.root, DOC)
        self.assertEqual(dashboard.doc_item(self.root, DOC)['title'], 'Alpha')

    def test_the_cache_is_bounded(self):
        for number in range(20):
            self.write(f'docs/design/n{number}.md', document(f'N{number}'))
        with mock.patch.object(dashboard, 'DOC_CACHE_MAX', 8), mock.patch.object(plan_docs, 'DOC_CACHE_MAX', 8):
            self.assertEqual(self.groups(), self.fresh())
            self.groups()
            self.assertLessEqual(len(dashboard._DOC_CACHE), 8)

    def test_many_threads_over_a_small_cache(self):
        for number in range(20):
            self.write(f'docs/design/n{number}.md', document(f'N{number}'))
        reference, answers, errors = self.fresh(), [], []

        def work():
            try:
                for _ in range(10):
                    answers.append(self.groups())
            except Exception as error:   # noqa: BLE001 - reported by the assertion below
                errors.append(error)

        with mock.patch.object(dashboard, 'DOC_CACHE_MAX', 8), mock.patch.object(plan_docs, 'DOC_CACHE_MAX', 8):
            threads = [threading.Thread(target=work) for _ in range(6)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(60)
        self.assertEqual(errors, [])
        self.assertEqual(len(answers), 60)
        self.assertTrue(all(answer == reference for answer in answers))


class ConsentsReadTheFiles(ProjectCase):
    """The offer of a button and its sha come from the files of this moment, also with a warm cache and an unchanged size and mtime."""

    def setUp(self):
        super().setUp()
        dashboard._DOC_CACHE.clear()
        self.addCleanup(dashboard._DOC_CACHE.clear)
        for module in (dashboard, plan_docs):   # M3: `plan_docs` reads its own name
            patcher = mock.patch.object(module, 'DOC_SETTLE_NS', 0)
            patcher.start()
            self.addCleanup(patcher.stop)

    def keep_stat_change(self, rel, change):
        path = descend(self.root, rel)
        before = path.stat()
        data = path.read_bytes()
        changed = change(data)
        self.assertEqual(len(changed), len(data))
        self.assertNotEqual(changed, data)
        path.write_bytes(changed)
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))

    def offer(self, kind, plan=None):
        return next(action for action in self.board.status(plan)['approvals']['actions'] if action['kind'] == kind)

    def test_the_go_offer_has_the_sha_of_the_file_of_this_moment(self):
        rel = 'docs/specs/2026-02-01-new.md'
        spec = self.root / rel
        spec.write_bytes(b'# Spec: new thing\n\nStatus: draft (czeka na GO plan)\n\n## Goal\n\ntext one\n')
        for plan in (self.root / 'docs/plans').glob('*.md'):
            os.utime(plan, ns=(PAST_NS, PAST_NS))
        os.utime(spec, ns=(PAST_NS + 1_000_000_000,) * 2)   # newer than every plan: the spec act
        shown = self.offer('spec')
        self.assertEqual((shown['path'], shown['state'], shown['sha']), (rel, 'waiting', dashboard.file_sha(spec)))
        self.assertIn(str(spec.resolve()), dashboard._DOC_CACHE, 'the cache is warm for the file of the offer')
        self.keep_stat_change(rel, lambda data: data.replace(b'text one', b'text two'))
        code, body = self.board.approve('spec', rel, shown['sha'])
        self.assertEqual((code, body.get('code')), (409, 'fileChanged'), body)
        self.assertEqual(self.offer('spec')['sha'], dashboard.file_sha(spec))
        code, body = self.board.approve('spec', rel, dashboard.file_sha(spec))
        self.assertEqual(code, 200, body)
        self.assertEqual({item['path']: item['status'] for group in self.board.status()['docs'] for item in group['items']}[rel], 'approved')

    def trail(self):
        path = self.root / RUN / 'approvals.jsonl'
        return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()] if path.exists() else []

    def test_cp_follows_a_head_and_a_plan_changed_after_the_warm_up(self):
        plan = self.root / PLAN
        plan.write_text(re.sub(r'(?m)^Status:.*$', 'Status: done', plan.read_text(encoding='utf-8'), count=1), encoding='utf-8')
        run_id = RUN.rsplit('/', 1)[-1]
        shown = self.offer('cp', PLAN)
        self.assertEqual((shown['path'], shown['state']), (run_id, 'waiting'))
        self.assertIn(str(plan.resolve()), dashboard._DOC_CACHE, 'the cache is warm for the plan of the offer')
        # the plan changes after the warm-up, with the same size and mtime: the offer of CP goes with its status
        self.keep_stat_change(PLAN, lambda data: data.replace(b'Status: done', b'Status: idle', 1))
        code, body = self.board.approve('cp', run_id, shown['sha'], PLAN)
        self.assertEqual((code, body.get('code')), (409, 'notPossible'), body)
        self.assertEqual(self.trail(), [])
        self.keep_stat_change(PLAN, lambda data: data.replace(b'Status: idle', b'Status: done', 1))
        (self.root / '.git/refs/heads/feature/demo').write_text('def5678abc1234\n', encoding='utf-8')
        code, body = self.board.approve('cp', run_id, shown['sha'], PLAN)
        self.assertEqual((code, body.get('code')), (409, 'headChanged'), body)
        self.assertEqual(self.trail(), [])
        code, body = self.board.approve('cp', run_id, 'def5678abc1234', PLAN)
        self.assertEqual(code, 200, body)
        self.assertEqual([(entry['word'], entry['sha'], entry['planState']) for entry in self.trail()], [('CP', 'def5678abc1234', 'done')])


class ResolvedPaths(CacheCase):
    """F7.8: `resolve_doc` keeps an accepted answer; it stays the one of a resolution without anything kept."""

    def setUp(self):
        super().setUp()
        dashboard._RESOLVE_CACHE.clear()
        self.addCleanup(dashboard._RESOLVE_CACHE.clear)
        self.base = Path(tempfile.mkdtemp(prefix='doc-resolve-')).resolve()
        self.addCleanup(shutil.rmtree, self.base, True)
        self.outside = self.base / 'outside'
        self.outside.mkdir()
        (self.outside / 'a.md').write_text(document('Outside'), encoding='utf-8')
        self.path = descend(self.root, DOC)

    def reference(self, root, rel):
        with mock.patch.object(dashboard, '_RESOLVE_CACHE', {}) as empty, mock.patch.object(plan_docs, '_RESOLVE_CACHE', empty):
            return dashboard.resolve_doc(root, rel)

    def same(self, rel=DOC, root=None):
        """The answer (twice) equals the one without the cache, in value and in spelling."""
        root = self.root if root is None else root
        want = self.reference(root, rel)
        for _ in range(2):
            got = dashboard.resolve_doc(root, rel)
            self.assertEqual(str(got), str(want))
        return want

    def resolutions(self, root=None, rel=DOC):
        real, calls = Path.resolve, []
        def counting(path, *args, **kwargs):
            calls.append(str(path))
            return real(path, *args, **kwargs)
        with mock.patch.object(Path, 'resolve', counting):
            answer = dashboard.resolve_doc(self.root if root is None else root, rel)
        return len(calls), answer

    def kept(self):
        return sorted(rel for _root, rel in dashboard._RESOLVE_CACHE)

    def prime(self, rel=DOC, root=None):
        self.same(rel, root)
        self.assertEqual(self.resolutions(root, rel)[0], 0, 'control: the answer is kept before the change')

    def test_a_regular_file_is_resolved_once(self):
        self.assertEqual(self.resolutions()[0], 2)
        count, answer = self.resolutions()
        self.assertEqual((count, str(answer)), (0, str(self.path)))
        self.assertEqual(self.kept(), [DOC])
        self.assertEqual(self.resolutions(str(self.root) + os.sep)[0], 0, 'the same root, spelled with a separator')

    def test_refusals_are_not_kept(self):
        for rel in ('docs/design/no.md', 'docs/design/../design/a.md', '.env', 'docs/design'):
            self.assertIsNone(self.same(rel), rel)
        self.assertEqual(self.kept(), [])

    def test_a_deleted_file_and_a_file_replaced_by_a_directory(self):
        self.prime()
        self.path.unlink()
        self.assertIsNone(self.same())
        self.path.mkdir()
        self.assertIsNone(self.same())

    def test_a_replaced_file_is_resolved_again(self):
        self.prime()
        other = self.path.with_name('new.tmp')
        other.write_text(document('Beta'), encoding='utf-8')
        os.replace(other, self.path)
        self.assertEqual(self.resolutions()[0], 2)

    def test_a_change_in_a_directory_of_the_path_is_resolved_again(self):
        """A rename of only the case of a name keeps every identity: the times of the directories tell (Windows follows the new case)."""
        for directory in ('docs/design', 'docs', '.'):
            with self.subTest(directory=directory):
                dashboard._RESOLVE_CACHE.clear()
                self.prime()
                where = descend(self.root, directory) if directory != '.' else self.root
                os.utime(where, ns=(PAST_NS + 1, PAST_NS + 1))
                self.assertEqual(self.resolutions()[0], 2)

    def test_a_directory_changed_a_moment_ago_keeps_nothing(self):
        with mock.patch.object(dashboard, 'DOC_SETTLE_NS', 3_600_000_000_000), mock.patch.object(plan_docs, 'DOC_SETTLE_NS', 3_600_000_000_000):
            self.same()
            self.assertEqual(self.kept(), [])

    @needs_os_symlinks
    def test_links_of_a_file_or_a_directory_are_never_kept(self):
        target = self.write('docs/design/sub/a.md', document('Sub'))
        os.symlink(self.outside / 'a.md', self.root / 'docs/design/out.md')
        os.symlink(self.path, self.root / 'docs/design/in.md')
        os.symlink(self.outside, self.root / 'docs/design/outdir', target_is_directory=True)
        os.symlink(self.root / 'docs/design/sub', self.root / 'docs/design/indir', target_is_directory=True)
        self.assertIsNone(self.same('docs/design/out.md'))
        self.assertIsNone(self.same('docs/design/outdir/a.md'))
        self.assertEqual(str(self.same('docs/design/in.md')), str(self.path))
        self.assertEqual(str(self.same('docs/design/indir/a.md')), str(target))
        self.assertEqual(self.kept(), [])

    @needs_os_symlinks
    def test_a_file_replaced_by_a_link_after_it_was_kept(self):
        self.prime()
        self.path.unlink()
        os.symlink(self.outside / 'a.md', self.path)
        self.assertIsNone(self.same())

    @needs_os_symlinks
    def test_a_directory_replaced_by_a_link_after_it_was_kept(self):
        for place, allowed in (('outside', False), ('inside', True)):
            with self.subTest(place=place):
                self.write(DOC, document('Alpha'))
                self.prime()
                target = self.base / 'moved' if place == 'outside' else self.root / 'docs/specs/moved'
                os.rename(self.root / 'docs/design', target)
                os.symlink(target, self.root / 'docs/design', target_is_directory=True)
                answer = self.same()
                self.assertEqual(answer is not None, allowed)
                if allowed:
                    self.assertEqual(str(answer), str(self.root / 'docs/specs/moved/a.md'))
                os.unlink(self.root / 'docs/design')

    @needs_os_symlinks
    def test_a_root_that_is_a_link_follows_its_target(self):
        second = self.base / 'second'
        (second / 'docs/design').mkdir(parents=True)
        (second / 'docs/design/a.md').write_text(document('Second'), encoding='utf-8')
        link = self.base / 'link'
        os.symlink(self.root, link, target_is_directory=True)
        self.assertEqual(str(self.same(root=link)), str(self.path))
        os.unlink(link)
        os.symlink(second, link, target_is_directory=True)
        self.assertEqual(str(self.same(root=link)), str(second / 'docs/design/a.md'))
        self.assertEqual(self.kept(), [])

    @needs_os_symlinks
    def test_the_root_or_an_entry_above_it_replaced_by_a_link(self):
        """The same directory under another name: every identity below stays, only the spelling of a fresh answer changes."""
        for moved in ('root', 'above'):
            with self.subTest(moved=moved):
                top = self.base / ('top-' + 'x' if moved == 'root' else 'top-y')
                root = top / 'project'
                (root / 'docs/design').mkdir(parents=True)
                (root / 'docs/design/a.md').write_text(document('P'), encoding='utf-8')
                self.prime(root=root)
                where = root if moved == 'root' else top
                new = where.with_name(where.name + '-new')
                os.rename(where, new)
                os.symlink(new, where, target_is_directory=True)
                want = self.same(root=root)
                self.assertIn('-new', str(want))

    def test_a_reparse_point_on_the_way_is_never_kept(self):
        """A junction is not `S_ISLNK`: its attribute alone keeps the path out."""
        real = os.lstat
        marked = str(self.root / 'docs')
        def lstat(path, *args, **kwargs):
            info = real(path, *args, **kwargs)
            if str(path) != marked:
                return info
            fields = {name: getattr(info, name) for name in dir(info) if name.startswith('st_')}
            return SimpleNamespace(**{**fields, 'st_file_attributes': 0x400})
        with mock.patch.object(dashboard.os, 'lstat', lstat):
            self.same()
        self.assertEqual(self.kept(), [])

    def test_the_cache_is_bounded(self):
        with mock.patch.object(dashboard, 'DOC_CACHE_MAX', 4), mock.patch.object(plan_docs, 'DOC_CACHE_MAX', 4):
            for n in range(12):
                self.write(f'docs/design/n{n}.md', document('N'))
            for n in range(12):
                dashboard.resolve_doc(self.root, f'docs/design/n{n}.md')
        self.assertTrue(0 < len(dashboard._RESOLVE_CACHE) <= 4, len(dashboard._RESOLVE_CACHE))


class OneResolutionPerStatus(CacheCase):
    """CORE-2800-DASH-C2: one `build_status` resolves every document path at most once, and keeps nothing for the next call.
    Exception: the spec of the task and `readiness.md`, whose content is read, are checked again (at most twice)."""

    READINESS = f'.skillsync/runs/{RUN_ID}/readiness.md'

    def setUp(self):
        super().setUp()
        dashboard._RESOLVE_CACHE.clear()
        self.addCleanup(dashboard._RESOLVE_CACHE.clear)
        self.outside = Path(tempfile.mkdtemp(prefix='doc-outside-'))
        self.addCleanup(shutil.rmtree, self.outside, True)
        (self.outside / 'a.md').write_text(document('Outside'), encoding='utf-8')
        self.write('docs/plans/p.md', '# Plan one\n\nStatus: in_progress\nSpec: docs/specs/s.md\n'
                   f'Przebieg: {RUN_ID}\n\n## Progress\n\n- [ ] E1 step\n')
        self.write('docs/design/elsewhere.md', document('Spec outside docs/specs'))
        self.write('docs/plans/other.md', '# Plan two\n\nStatus: done\nSpec: docs/design/elsewhere.md\n')
        self.write(f'.skillsync/runs/{RUN_ID}/readiness.md', '# Readiness\n\nStatus: READY\n')

    def status(self, plan=None):
        report = dashboard.build_status(self.root, plan, manifest={}, lang='pl')
        report.pop('generatedAt')
        return report

    def without_memory(self, plan=None):
        with mock.patch.object(dashboard, '_resolve_for_one_call', lambda: lambda root, rel, again=False: dashboard.resolve_doc(root, rel)):
            return self.status(plan)

    def counted(self, plan=None):
        real, calls = dashboard.resolve_doc, []

        def counting(root, rel):
            calls.append(rel)
            return real(root, rel)

        with mock.patch.object(dashboard, 'resolve_doc', counting), mock.patch.object(plan_docs, 'resolve_doc', counting):
            report = self.status(plan)
        return calls, report

    def repeated(self, calls, report):
        """The paths resolved more often than allowed."""
        twice = {report['spec']['path'], self.READINESS}
        return sorted(rel for rel in set(calls) if calls.count(rel) > (2 if rel in twice else 1))

    def listed(self, report):
        return ({row['path'] for row in report['plans']}, {item['path'] for group in report['docs'] for item in group['items']})

    def test_every_path_is_resolved_at_most_once(self):
        for plan in (None, 'docs/plans/p.md', 'docs/plans/other.md'):
            with self.subTest(plan=plan):
                calls, report = self.counted(plan)
                self.assertEqual(self.repeated(calls, report), [])
                paths = self.listed(report)[1]
                self.assertIn('docs/domain/d.md', paths, 'control: the documents are listed')
                self.assertLessEqual(paths, set(calls), 'control: every listed document went through the resolution')
                self.assertIn('docs/design/elsewhere.md' if plan == 'docs/plans/other.md' else 'docs/specs/s.md', calls)

    def test_the_report_is_the_one_without_the_memory(self):
        for plan in (None, 'docs/plans/p.md', 'docs/plans/other.md'):
            with self.subTest(plan=plan):
                self.assertEqual(self.status(plan), self.without_memory(plan))

    @needs_os_symlinks
    def test_links_out_of_the_project_are_listed_nowhere(self):
        os.symlink(self.outside / 'a.md', self.root / 'docs/plans/out.md')
        os.symlink(self.outside / 'a.md', self.root / 'docs/design/out.md')
        report = self.status()
        plans, docs = self.listed(report)
        self.assertEqual({'docs/plans/out.md', 'docs/design/out.md'} & (plans | docs), set())
        self.assertEqual(report, self.without_memory())

    def test_a_spec_without_a_plan_is_resolved_once_too(self):
        self.write('docs/specs/new.md', document('New spec'), ns=time.time_ns())
        calls, report = self.counted()
        self.assertEqual((report['mode'], report['spec']['path']), ('spec', 'docs/specs/new.md'), 'control: the act of a spec')
        self.assertEqual(self.repeated(calls, report), [])

    @needs_os_symlinks
    def test_links_out_of_the_project_named_by_the_plan_or_the_run_are_refused(self):
        run = f'.skillsync/runs/{RUN_ID}'
        for rel in ('docs/specs/s.md', f'{run}/notes.md', f'{run}/readiness.md'):
            path = descend(self.root, rel)
            path.unlink()
            os.symlink(self.outside / 'a.md', path)
        report = self.status('docs/plans/p.md')
        self.assertEqual((report['spec']['exists'], report['spec'].get('title'), report['run']['files']), (False, None, []))
        self.assertEqual({'docs/specs/s.md', f'{run}/notes.md', f'{run}/readiness.md'} & self.listed(report)[1], set())
        self.assertNotIn('Outside', json.dumps(report))
        self.assertEqual(report, self.without_memory('docs/plans/p.md'))

    def after(self, name, change):
        """Run `change` right after `dashboard.<name>` returns, once: a write that lands in the middle of a status."""
        real, done = getattr(dashboard, name), []

        def wrapped(*args, **kwargs):
            answer = real(*args, **kwargs)
            if not done:
                done.append(True)
                change()
            return answer

        self.patch(dashboard, name, wrapped)
        return done

    def test_a_spec_removed_during_the_status_does_not_exist(self):
        self.assertTrue(self.status()['spec']['exists'], 'control: the spec of the chosen plan')
        done = self.after('list_specs', descend(self.root, 'docs/specs/s.md').unlink)
        report = self.status()
        self.assertTrue(done)
        self.assertEqual((report['spec']['path'], report['spec']['exists']), ('docs/specs/s.md', False))

    def test_a_spec_removed_between_its_check_and_its_open_does_not_exist(self):
        """CORE-2800-PLAN-READ (K12c): the removal moved from before the read to before the open, the answer stays."""
        real = dashboard.doc_open.open_doc
        path = descend(self.root, 'docs/specs/s.md')

        opened = []

        def opening(root, target, *rest):
            if Path(target) == path:
                opened.append(1)
                if len(opened) == 2 and path.exists():   # the first open is the one of `list_specs`; the second is the open of the content
                    path.unlink()
            return real(root, target, *rest)

        self.patch(dashboard.doc_open, 'open_doc', opening)
        report = self.status()
        self.assertEqual(len(opened), 2, 'control: the content of the spec was opened after the listing')
        self.assertFalse(path.exists(), 'control: removed right before the open')
        self.assertEqual((report['spec']['exists'], report['spec'].get('title')), (False, None))

    @unittest.skipIf(os.name == 'nt', 'windows-only exclusion: an open handle blocks `unlink` and `os.replace` there, so the file cannot change under it')
    def test_a_spec_removed_after_it_was_opened_is_read_from_the_handle(self):
        """The new behaviour: what was opened is what is read, a removal after the open changes nothing."""
        real = dashboard.doc_open.open_doc
        path = descend(self.root, 'docs/specs/s.md')

        opened = []

        def opening(root, target, *rest):
            doc = real(root, target, *rest)
            if Path(target) == path:
                opened.append(1)
                if len(opened) == 2 and path.exists():   # the first open is the one of `list_specs`, the second reads the content of the spec
                    path.unlink()
            return doc

        self.patch(dashboard.doc_open, 'open_doc', opening)
        report = self.status()
        self.assertFalse(path.exists(), 'control: removed right after the open')
        self.assertTrue(report['spec']['exists'])
        self.assertTrue(report['spec'].get('title'))

    @needs_os_symlinks
    def test_a_spec_or_readiness_swapped_for_a_link_during_the_status_is_not_read(self):
        (self.outside / 'a.md').write_text('# Outside\n\nStatus: approved\nREADY\n', encoding='utf-8')

        def swap(rel):
            path = descend(self.root, rel)
            path.unlink()
            os.symlink(self.outside / 'a.md', path)

        for rel, name in (('docs/specs/s.md', 'list_specs'), (self.READINESS, 'parse_checkpoints')):
            with self.subTest(rel=rel):
                self.write(f'.skillsync/runs/{RUN_ID}/checkpoints.md', '- 10:00 zrobione: start; w toku: E1\n')
                done = self.after(name, lambda rel=rel: swap(rel))
                report = self.status()
                self.assertTrue(done, 'control: swapped in the middle of the status')
                if name == 'list_specs':
                    self.assertEqual((report['spec']['exists'], report['spec'].get('title')), (False, None))
                    self.assertNotIn('Outside', json.dumps(report))
                else:
                    self.assertEqual((report['readiness']['status'], report['readiness']['source']), (None, None))

    @needs_os_symlinks
    def test_nothing_survives_the_call(self):
        for rel in ('docs/plans/other.md', 'docs/design/a.md'):
            with self.subTest(rel=rel):
                plans, docs = self.listed(self.status())
                self.assertIn(rel, plans | docs)
                path = descend(self.root, rel)
                path.unlink()
                os.symlink(self.outside / 'a.md', path)
                plans, docs = self.listed(self.status())
                self.assertNotIn(rel, plans | docs)


if __name__ == '__main__':
    unittest.main()
