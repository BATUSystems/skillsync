"""CORE-2800-PLAN-READ, F3: `docs[]`, `checkpoints.md`, `readiness`, `/api/doc`, history and `light_waiting` read through `doc_open` (K2 for the rest of
the keys, K3 for `_doc_content`, K7, K8, K12c for the history counter). The injection point is the same as in F2: after the path was resolved, before the
file is opened."""
import contextlib
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))

from skillsync_workflow import checkpoint_log, dashboard_history, doc_open, doctext, plan_docs, plan_text, status  # noqa: E402
from skillsync_workflow.dashboard import core as dashboard, http as srv
import test_skillsync_dashboard_server as kit  # noqa: E402
import tmp_paths  # noqa: E402
from test_skillsync_dashboard_safe_read import CANARY, LINKS, Case as Base  # noqa: E402

RUN_DIR = kit.RUN


class Case(Base):
    def run_path(self, name):
        return tmp_paths.child(self.root / RUN_DIR, name)

    def everything(self, report):
        return json.dumps(report, default=str)


class DocsOfTheBrowser(Case):
    def test_a_document_removed_between_the_check_and_the_open_is_no_row(self):
        with self.before_open(self.spec, lambda: self.delete(self.spec)):
            self.assertIsNone(dashboard.doc_item(self.root, kit.SPEC))

    @LINKS
    def test_a_document_swapped_for_a_link_is_no_row_and_comes_back_after_the_restore(self):
        with self.before_open(self.spec, lambda: self.link(self.spec)):
            self.assertIsNone(dashboard.doc_item(self.root, kit.SPEC))
        self.restore(self.spec, self.spec_body)
        self.assertEqual(dashboard.doc_item(self.root, kit.SPEC)['path'], kit.SPEC)

    @LINKS
    def test_a_document_swapped_for_a_link_after_the_listing_shows_nothing_in_any_key(self):
        report_before = self.status(kit.PLAN)
        self.assertIn(kit.SPEC, [item['path'] for group in report_before['docs'] for item in group['items']])
        report_notes = self.run_path('S1-implementer.md')
        with self.before_open(report_notes, lambda: self.link(report_notes)):
            report = self.status(kit.PLAN)
        self.assertNotIn(CANARY, self.everything(report))

    @LINKS
    def test_the_whole_status_shows_nothing_of_the_outside_when_the_plan_is_swapped_after_the_list(self):
        real = dashboard.list_plans

        def listing(root, resolve=None):
            rows = real(root, resolve)
            self.link(self.plan)
            return rows
        with mock.patch.object(dashboard, 'list_plans', listing), mock.patch.object(plan_docs, 'list_plans', listing):
            report = self.status()
        self.assertNotIn(CANARY, self.everything(report))

    def test_every_handle_of_the_browser_is_closed(self):
        seen, real = [], doc_open.open_doc
        with mock.patch.object(doc_open, 'open_doc', lambda *args: seen.append(real(*args)) or seen[-1]):
            for _ in range(2):
                self.status(kit.PLAN)
        self.assertGreater(len(seen), 5)
        self.assertTrue(all(doc.closed for doc in seen))


class CheckpointsAndReadiness(Case):
    def setUp(self):
        super().setUp()
        self.log = self.run_path('checkpoints.md')
        self.log_body = self.log.read_bytes()
        self.readiness = self.run_path(dashboard.READINESS_FILE)
        self.readiness.write_text('Readiness: PASS\nDate: 2026-01-01\n', encoding='utf-8')
        self.outside.write_text(f'- 09:00 zrobione: {CANARY}-CHECKPOINT\n\nReadiness: BLOCKED\n', encoding='utf-8')

    @LINKS
    def test_checkpoints_swapped_for_a_link_show_nothing_of_the_outside(self):
        with self.before_open(self.log, lambda: self.link(self.log)):
            report = self.status(kit.PLAN)
        self.assertNotIn(CANARY, self.everything(report))
        self.assertEqual(report['run']['checkpoints'], [])

    def test_checkpoints_removed_between_the_check_and_the_open_count_as_no_log(self):
        with self.before_open(self.log, lambda: self.delete(self.log)):
            report = self.status(kit.PLAN)
        self.assertEqual(report['run']['checkpoints'], [])
        self.assertNotIn('lastReportAt', report['run'])

    def test_the_times_of_the_log_are_those_of_the_file_that_was_read(self):
        report = self.status(kit.PLAN)
        self.assertEqual(report['run']['lastReportAt'], dashboard._iso(self.log.stat().st_mtime))

    @LINKS
    def test_readiness_swapped_for_a_link_is_not_read(self):
        with self.before_open(self.readiness, lambda: self.link(self.readiness)):
            report = self.status(kit.PLAN)
        self.assertNotEqual(report['readiness']['status'], 'BLOCKED')
        self.assertNotIn(CANARY, self.everything(report))
        self.assertIsNone(report['readiness']['source'])

    def test_readiness_of_an_ordinary_tree_is_as_before(self):
        self.assertEqual(self.status(kit.PLAN)['readiness']['status'], 'PASS')


class ReadFromTheHandle(Case):
    """Swapped for a link right BEFORE the read, after the file was resolved and opened: what is read is still the file that was opened, never the file at
    the path (a read by the path would show the outside). The change is hooked into `read_masked`, so it fires however the file was opened."""

    def setUp(self):
        super().setUp()
        self.log = self.run_path('checkpoints.md')
        self.readiness = self.run_path(dashboard.READINESS_FILE)
        self.readiness.write_text('Readiness: PASS\n', encoding='utf-8')
        self.outside.write_text(f'Readiness: BLOCKED\n\n- 09:00 czeka: GO implement {CANARY}\n', encoding='utf-8')

    def before_read(self, path, change, nth=1, limit=None):
        """`change` runs right before the `nth` call of `read_masked` for `path` (with this `limit`, when one is given)."""
        real, seen = dashboard.read_masked, []
        self.fired = seen   # a control for the tests: the change really ran

        def reading(target, *args, **kwargs):
            if Path(target) == path and (limit is None or args[:1] == (limit,)):
                seen.append(1)
                if len(seen) == nth:
                    change()
            return real(target, *args, **kwargs)
        @contextlib.contextmanager
        def patched():   # M3: `doctext` (the attribute `plan_fresh` reads) and `plan_docs` read their own names
            with mock.patch.object(dashboard, 'read_masked', reading), mock.patch.object(doctext, 'read_masked', reading), \
                    mock.patch.object(plan_docs, 'read_masked', reading):
                yield
        return patched()

    def reads_of_the_light_check(self, path, nth=1, limit=None):
        board = srv.Board(self.root, prototype_port=1)
        self.addCleanup(board.stop.set)
        seen = []
        real_header, real_log = dashboard.parse_header, dashboard.parse_checkpoints
        with self.before_read(path, lambda: self.link(path), nth, limit), \
                mock.patch.object(dashboard, 'parse_header', lambda text: (seen.append(text), real_header(text))[1]), mock.patch.object(plan_docs, 'parse_header', lambda text: (seen.append(text), real_header(text))[1]), mock.patch.object(plan_text, 'parse_header', lambda text: (seen.append(text), real_header(text))[1]), \
                mock.patch.object(dashboard, 'parse_checkpoints', lambda text: (seen.append(text), real_log(text))[1]), mock.patch.object(checkpoint_log, 'parse_checkpoints', lambda text: (seen.append(text), real_log(text))[1]):
            board.light_waiting(None)
        self.assertTrue(self.fired, 'control: the change ran')
        return seen

    @LINKS
    @unittest.skipIf(os.name == 'nt', 'windows-only exclusion: an open handle blocks `unlink` and `os.replace` there, so the file cannot change under it')
    def test_readiness_swapped_before_the_read_is_read_from_the_handle(self):
        with self.before_read(self.readiness, lambda: self.link(self.readiness), limit=64_000):
            report = self.status(kit.PLAN)
        self.assertTrue(self.fired, 'control: the change ran')
        self.assertEqual(report['readiness']['status'], 'PASS')

    @LINKS
    @unittest.skipIf(os.name == 'nt', 'windows-only exclusion: an open handle blocks `unlink` and `os.replace` there, so the file cannot change under it')
    def test_checkpoints_swapped_before_the_read_are_read_from_the_handle(self):
        with self.before_read(self.log, lambda: self.link(self.log), limit=dashboard.MAX_DOC_BYTES):
            report = self.status(kit.PLAN)
        self.assertTrue(self.fired, 'control: the change ran')
        self.assertNotIn(CANARY, self.everything(report))
        self.assertTrue(report['run']['checkpoints'])

    @LINKS
    @unittest.skipIf(os.name == 'nt', 'windows-only exclusion: an open handle blocks `unlink` and `os.replace` there, so the file cannot change under it')
    def test_a_document_swapped_before_the_read_is_served_from_the_handle(self):
        board = srv.Board(self.root, prototype_port=1)
        with self.before_read(self.spec, lambda: self.link(self.spec)):
            answer = board.doc(kit.SPEC)
        self.assertTrue(self.fired, 'control: the change ran')
        self.assertNotIn(CANARY, json.dumps(answer))
        self.assertEqual(answer['size'], len(self.spec_body))

    @LINKS
    @unittest.skipIf(os.name == 'nt', 'windows-only exclusion: an open handle blocks `unlink` and `os.replace` there, so the file cannot change under it')
    def test_light_waiting_reads_the_plan_from_the_handle(self):
        self.assertFalse(any(CANARY in text for text in self.reads_of_the_light_check(self.plan, limit=dashboard.HEADER_BYTES)))

    @LINKS
    @unittest.skipIf(os.name == 'nt', 'windows-only exclusion: an open handle blocks `unlink` and `os.replace` there, so the file cannot change under it')
    def test_light_waiting_reads_the_spec_from_the_handle(self):
        self.assertFalse(any(CANARY in text for text in self.reads_of_the_light_check(self.spec, nth=2, limit=dashboard.HEADER_BYTES)))

    @LINKS
    @unittest.skipIf(os.name == 'nt', 'windows-only exclusion: an open handle blocks `unlink` and `os.replace` there, so the file cannot change under it')
    def test_light_waiting_reads_the_checkpoints_from_the_handle(self):
        self.assertFalse(any(CANARY in text for text in self.reads_of_the_light_check(self.log)))


class TheDocumentRoute(Case):
    def board(self):
        return srv.Board(self.root, prototype_port=1)

    def test_a_document_removed_between_the_check_and_the_open_is_no_document(self):
        with self.before_open(self.spec, lambda: self.delete(self.spec)):
            self.assertIsNone(self.board().doc(kit.SPEC))

    @LINKS
    def test_a_document_swapped_for_a_link_is_no_document(self):
        with self.before_open(self.spec, lambda: self.link(self.spec)):
            answer = self.board().doc(kit.SPEC)
        self.assertIsNone(answer)

    def test_an_ordinary_document_is_served_as_before(self):
        answer = self.board().doc(kit.SPEC)
        self.assertEqual((answer['path'], answer['size']), (kit.SPEC, len(self.spec_body)))
        self.assertEqual(answer['mtime'], dashboard._iso(self.spec.stat().st_mtime))

    def test_a_document_longer_than_the_limit_is_truncated_with_its_whole_size(self):
        self.spec.write_bytes(self.spec_body + b'\n<!-- ' + b'x' * (dashboard.MAX_DOC_BYTES + 100) + b' -->\n')
        answer = self.board().doc(kit.SPEC)
        self.assertTrue(answer['truncated'])
        self.assertEqual(answer['size'], self.spec.stat().st_size)


class WaitingWithoutTheStatus(Case):
    def board(self):
        board = srv.Board(self.root, prototype_port=1)
        self.addCleanup(board.stop.set)
        return board

    def texts_parsed(self):
        seen, real = [], dashboard.parse_header

        def parse(text):
            seen.append(text)
            return real(text)
        @contextlib.contextmanager
        def patched():   # M3: `plan_text` (the attribute `plan_fresh` reads) and `plan_docs` read their own names
            with mock.patch.object(dashboard, 'parse_header', parse), mock.patch.object(plan_docs, 'parse_header', parse), \
                    mock.patch.object(plan_text, 'parse_header', parse):
                yield
        return seen, patched()

    @LINKS
    def test_a_plan_swapped_for_a_link_is_not_read_by_light_waiting(self):
        board = self.board()
        real = dashboard.list_plans

        def listing(root, resolve=None):
            rows = real(root, resolve)
            self.link(self.plan)
            return rows
        seen, parse = self.texts_parsed()
        with mock.patch.object(dashboard, 'list_plans', listing), mock.patch.object(plan_docs, 'list_plans', listing), parse:
            board.light_waiting(None)
        self.assertFalse(any(CANARY in text for text in seen))

    def test_a_plan_removed_after_the_list_is_no_failure(self):
        board = self.board()
        real = dashboard.list_plans

        def listing(root, resolve=None):
            rows = real(root, resolve)
            self.delete(self.plan)
            return rows
        with mock.patch.object(dashboard, 'list_plans', listing), mock.patch.object(plan_docs, 'list_plans', listing):
            self.assertIn(board.light_waiting(None), (True, False))

    def test_a_plan_that_cannot_be_opened_is_not_counted_in_the_history(self):
        """`history_count` counts the plans that came back from the read: the finished plan that is gone by the time the choice opens it is not one of them."""
        board = self.board()
        finished = self.root / 'docs' / 'plans' / '2025-12-01-starszy.md'
        self.status()   # warm everything
        board.light_waiting(None)
        before = board.history_count
        real = dashboard.list_plans

        def listing(root, resolve=None):
            rows = real(root, resolve)
            for path in (self.plan, self.root / 'docs' / 'plans' / '2025-11-01-szkic.md', finished):
                path.unlink()
            return rows
        with mock.patch.object(dashboard, 'list_plans', listing), mock.patch.object(plan_docs, 'list_plans', listing):
            board.light_waiting(None)
        self.assertEqual((before, board.history_count), (1, 0))

    def test_the_handles_of_light_waiting_are_closed(self):
        board = self.board()
        seen, real = [], doc_open.open_doc
        with mock.patch.object(doc_open, 'open_doc', lambda *args: seen.append(real(*args)) or seen[-1]):
            board.light_waiting(None)
            with mock.patch.object(dashboard, 'choose_spec_act', lambda plans, specs, chosen: {'path': kit.SPEC}):
                board.light_waiting(None)
        self.assertTrue(seen and all(doc.closed for doc in seen))

    def test_the_plans_that_came_back_are_the_ones_counted(self):
        board = self.board()
        with mock.patch.object(dashboard, 'list_plans', wraps=dashboard.list_plans) as listing, mock.patch.object(plan_docs, 'list_plans', listing):
            board.light_waiting(None)
        self.assertEqual(listing.call_count, 1, 'light_waiting asks for the list once')


class History(Case):
    def collect(self):
        rows = dashboard_history.collect([dashboard_history.TabRoot('main', 'demo', self.root)])['items']
        return {row['path']: row for row in rows}

    def test_an_ordinary_finished_plan_has_the_sha_of_the_whole_file(self):
        row = self.collect()['docs/plans/2025-12-01-starszy.md']
        done = self.root / 'docs/plans/2025-12-01-starszy.md'
        self.assertEqual(row['sha'], status.git_blob_sha(done.read_bytes()))

    @LINKS
    def test_a_finished_plan_swapped_for_a_link_is_no_row(self):
        done = self.root / 'docs/plans/2025-12-01-starszy.md'
        with self.before_open(done, lambda: self.link(done)):
            rows = self.collect()
        self.assertNotIn(done.relative_to(self.root).as_posix(), rows)
        self.assertNotIn(CANARY, json.dumps(rows))

    def test_a_finished_plan_removed_between_the_check_and_the_open_is_no_row(self):
        done = self.root / 'docs/plans/2025-12-01-starszy.md'
        with self.before_open(done, lambda: self.delete(done)):
            rows = self.collect()
        self.assertNotIn(done.relative_to(self.root).as_posix(), rows)

    def test_the_second_collect_of_unchanged_plans_reads_no_content(self):
        self.collect()
        reads = []
        real = doc_open.Doc.read
        with mock.patch.object(dashboard.time, 'time_ns', lambda: 10 ** 19), \
                mock.patch.object(doc_open.Doc, 'read', lambda doc, limit: reads.append(doc.name) or real(doc, limit)):
            self.collect()
            reads.clear()
            self.collect()
        self.assertEqual(reads, [])

    def test_the_handles_of_the_history_are_closed(self):
        seen, real = [], doc_open.open_doc
        with mock.patch.object(doc_open, 'open_doc', lambda *args: seen.append(real(*args)) or seen[-1]):
            self.collect()
            self.collect()
        self.assertTrue(seen)
        self.assertTrue(all(doc.closed for doc in seen))


if __name__ == '__main__':
    unittest.main()
