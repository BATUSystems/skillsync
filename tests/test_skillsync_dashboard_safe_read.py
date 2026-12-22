"""CORE-2800-PLAN-READ, F2: plans and specs of the Kokpit are read through `doc_open`, never by a path that was only checked (K1-K4, K9, K11, K12, K12b, Z8).

The injection point is after `resolve_doc` and before the file is opened: a plan that is deleted, replaced by a link, by a FIFO or by another regular file
exactly there must neither raise nor show anything from outside the project."""
import contextlib
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))

from skillsync_workflow import doc_open, plan_docs, status  # noqa: E402
from skillsync_workflow.dashboard import core as dashboard
from skillsync_workflow.testing import test_gate  # noqa: E402
import test_skillsync_dashboard_server as kit  # noqa: E402
from layers_helpers import needs_os_symlinks  # noqa: E402
import tmp_paths  # noqa: E402

CANARY = 'CANARYOUTSIDE'
OUTSIDE = f'# {CANARY}-TITLE\n\nStatus: in_progress\n\n## Progress\n\n- [ ] S1 {CANARY}-STEP\n'
LINKS = needs_os_symlinks


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='safe-read-')).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = kit.make_project(self.tmp)
        self.plan = self.root / kit.PLAN
        self.spec = self.root / kit.SPEC
        self.plan_body, self.spec_body = self.plan.read_bytes(), self.spec.read_bytes()
        self.outside = self.tmp / 'outside.md'
        self.outside.write_text(OUTSIDE, encoding='utf-8')
        for cache in (dashboard._PLAN_CACHE, dashboard._SPEC_CACHE, dashboard._RESOLVE_CACHE, dashboard._DOC_CACHE):
            cache.clear()

    # -- changes of the tree
    def delete(self, path):
        path.unlink(missing_ok=True)

    def link(self, path):
        spare = path.with_name(path.name + '.lnk')
        spare.unlink(missing_ok=True)
        spare.symlink_to(self.outside)
        os.replace(spare, path)

    def other_file(self, path):
        spare = path.with_name(path.name + '.new')
        spare.write_bytes(path.read_bytes() + b'\n<!-- replaced -->\n')
        os.replace(spare, path)

    def fifo(self, path):
        path.unlink()
        os.mkfifo(path)

    def restore(self, path, body):
        spare = path.with_name(path.name + '.back')
        spare.write_bytes(body)
        os.replace(spare, path)

    # -- the window: after the path was resolved, before it is opened
    def before_open(self, path, change):
        real, done = doc_open.open_doc, []
        self.fired = done   # a control for the tests: the change really ran

        def opening(root, target, *rest):
            if not done and Path(target) == path:
                done.append(1)
                change()
            return real(root, target, *rest)
        return mock.patch.object(doc_open, 'open_doc', opening)

    def after_open(self, path, change, nth=1):
        """`change` runs right after the `nth` open of `path` (the listing opens a plan too: the open of `build_status` is the second one)."""
        real, opened = doc_open.open_doc, []

        def opening(root, target, *rest):
            doc = real(root, target, *rest)
            if Path(target) == path:
                opened.append(1)
                if len(opened) == nth:
                    change()
            return doc
        return mock.patch.object(doc_open, 'open_doc', opening)

    def status(self, plan=None):
        return dashboard.build_status(self.root, plan, manifest={}, lang='en')

    def shown(self, report):
        """What the report says, without `docs[]` (its documents are read in F3 and covered there)."""
        return json.dumps({key: value for key, value in report.items() if key != 'docs'}, default=str)

    def paths(self, rows):
        return [row['path'] for row in rows]


class PlansAreReadThroughTheReader(Case):
    def test_a_plan_removed_between_the_check_and_the_open_is_not_listed(self):
        with self.before_open(self.plan, lambda: self.delete(self.plan)):
            rows = dashboard.list_plans(self.root)
        self.assertNotIn(kit.PLAN, self.paths(rows))
        self.assertIn('docs/plans/2025-12-01-starszy.md', self.paths(rows))

    @LINKS
    def test_a_plan_swapped_for_a_link_is_not_listed_and_nothing_of_the_outside_is_shown(self):
        with self.before_open(self.plan, lambda: self.link(self.plan)):
            rows = dashboard.list_plans(self.root)
        self.assertNotIn(kit.PLAN, self.paths(rows))
        self.assertNotIn(CANARY, json.dumps(rows))

    @LINKS
    def test_the_cache_is_not_poisoned_by_a_refused_plan(self):
        with self.before_open(self.plan, lambda: self.link(self.plan)):
            dashboard.list_plans(self.root)
        self.restore(self.plan, self.plan_body)
        self.assertIn(kit.PLAN, self.paths(dashboard.list_plans(self.root)))

    @unittest.skipUnless(hasattr(os, 'mkfifo'), 'windows-only exclusion: no FIFO there')
    def test_a_plan_that_became_a_fifo_is_skipped_without_blocking(self):
        with self.before_open(self.plan, lambda: self.fifo(self.plan)):
            rows = dashboard.list_plans(self.root)
        self.assertNotIn(kit.PLAN, self.paths(rows))

    def test_a_plan_replaced_by_another_regular_file_stays_listed(self):
        with self.before_open(self.plan, lambda: self.other_file(self.plan)):
            rows = dashboard.list_plans(self.root)
        self.assertIn(kit.PLAN, self.paths(rows))

    @LINKS
    @unittest.skipIf(os.name == 'nt', 'windows-only exclusion: the directory swap is closed only where `dir_fd` exists')
    def test_the_plans_directory_swapped_for_a_link_shows_nothing_of_the_outside(self):
        elsewhere = self.tmp / 'elsewhere'
        elsewhere.mkdir()
        tmp_paths.child(elsewhere, self.plan.name).write_text(OUTSIDE, encoding='utf-8')
        plans = self.root / 'docs' / 'plans'
        parked = self.root / 'docs' / 'plans.parked'

        def swap():
            os.rename(plans, parked)
            plans.symlink_to(elsewhere)
        with self.before_open(self.plan, swap):
            report = self.status()
        self.assertNotIn(CANARY, self.shown(report))


class ListsOfSpecs(Case):
    def test_a_spec_removed_between_the_check_and_the_open_is_not_listed(self):
        with self.before_open(self.spec, lambda: self.delete(self.spec)):
            rows = dashboard.list_specs(self.root)
        self.assertNotIn(kit.SPEC, self.paths(rows))

    @LINKS
    def test_a_spec_swapped_for_a_link_is_not_listed_and_comes_back_whole_afterwards(self):
        with self.before_open(self.spec, lambda: self.link(self.spec)):
            rows = dashboard.list_specs(self.root)
        self.assertNotIn(CANARY, json.dumps(rows))
        self.assertNotIn(kit.SPEC, self.paths(rows))
        self.restore(self.spec, self.spec_body)
        self.assertIn(kit.SPEC, self.paths(dashboard.list_specs(self.root)))


class TheStatus(Case):
    def test_a_plan_removed_after_the_list_is_no_failure_and_the_status_chooses_again(self):
        real = dashboard.list_plans

        def listing(root, resolve=None):
            rows = real(root, resolve)
            self.delete(self.plan)
            return rows
        with mock.patch.object(dashboard, 'list_plans', listing), mock.patch.object(plan_docs, 'list_plans', listing):
            report = self.status()
        self.assertNotEqual((report['plan'] or {}).get('path'), kit.PLAN)

    def after_the_list(self, change):
        real = dashboard.list_plans

        def listing(root, resolve=None):
            rows = real(root, resolve)
            change()
            return rows
        @contextlib.contextmanager
        def patched():   # M3: `plan_docs` reads its own name
            with mock.patch.object(dashboard, 'list_plans', listing), mock.patch.object(plan_docs, 'list_plans', listing):
                yield
        return patched()

    def test_a_requested_plan_that_cannot_be_read_is_an_unknown_plan(self):
        with self.after_the_list(lambda: self.delete(self.plan)):
            report = self.status(kit.PLAN)
        self.assertTrue(report['planAuto'])
        self.assertNotEqual((report['plan'] or {}).get('path'), kit.PLAN)
        self.assertNotIn(kit.PLAN, self.paths(report['plans']))

    def test_the_plan_that_cannot_be_read_leaves_the_list_of_plans_of_the_status(self):
        with self.after_the_list(lambda: self.delete(self.plan)):
            report = self.status()
        self.assertNotIn(kit.PLAN, self.paths(report['plans']))

    @LINKS
    @unittest.skipIf(os.name == 'nt', 'windows-only exclusion: an open handle blocks `unlink` and `os.replace` there, so the file cannot change under it')
    def test_a_plan_swapped_for_a_link_after_it_was_opened_is_read_from_the_handle_not_from_the_path(self):
        with self.after_open(self.plan, lambda: self.link(self.plan), nth=2):
            report = self.status(kit.PLAN)
        self.assertNotIn(CANARY, self.shown(report))
        self.assertEqual(report['plan']['fileSha'], status.git_blob_sha(self.plan_body))

    @unittest.skipIf(os.name == 'nt', 'windows-only exclusion: an open handle blocks `unlink` and `os.replace` there, so the file cannot change under it')
    def test_a_plan_removed_after_it_was_opened_is_still_the_plan_with_its_own_sha(self):
        with self.after_open(self.plan, lambda: self.delete(self.plan), nth=2):
            report = self.status(kit.PLAN)
        self.assertEqual(report['plan']['path'], kit.PLAN)
        self.assertEqual(report['plan']['fileSha'], status.git_blob_sha(self.plan_body))

    @LINKS
    @unittest.skipIf(os.name == 'nt', 'windows-only exclusion: an open handle blocks `unlink` and `os.replace` there, so the file cannot change under it')
    def test_a_spec_swapped_for_a_link_after_it_was_opened_is_read_from_the_handle(self):
        with self.after_open(self.spec, lambda: self.link(self.spec)):
            report = self.status(kit.PLAN)
        self.assertNotIn(CANARY, self.shown(report))
        self.assertEqual(report['spec']['fileSha'], status.git_blob_sha(self.spec_body))

    def test_when_every_plan_drops_out_in_the_choice_there_is_no_plan(self):
        """The list had them all; each one is gone by the time the status opens it (the loop of Z8 ends with no plan)."""
        def clear():
            for row in (self.root / 'docs' / 'plans').glob('*.md'):
                row.unlink()
        with self.after_the_list(clear):
            report = self.status()
        self.assertIsNone(report['plan'])
        self.assertEqual(report['plans'], [])

    def test_two_plans_that_drop_out_one_after_the_other_leave_the_third(self):
        def drop():
            self.plan.unlink()
            (self.root / 'docs' / 'plans' / '2025-11-01-szkic.md').unlink()
        with self.after_the_list(drop):
            report = self.status()
        self.assertEqual(report['plan']['path'], 'docs/plans/2025-12-01-starszy.md')
        self.assertEqual(self.paths(report['plans']), ['docs/plans/2025-12-01-starszy.md'])

    def test_a_plan_that_dropped_out_does_not_hold_its_spec_or_its_run(self):
        """`Spec:` and `Przebieg:` of a plan that cannot be read count for nothing: with the plan gone, its spec is a spec without a plan (a spec act)."""
        with self.after_the_list(lambda: self.delete(self.plan)):
            report = self.status()
        self.assertNotEqual((report['plan'] or {}).get('path'), kit.PLAN)
        self.assertNotIn(kit.PLAN, self.paths(report['plans']))
        self.assertIsNone(report['spec']['path'])
        self.assertIsNone(report['run']['id'])

    def test_the_plan_handle_is_closed_when_a_spec_or_run_act_hides_the_plan(self):
        seen, real = [], doc_open.open_doc
        with mock.patch.object(doc_open, 'open_doc', lambda *args: seen.append(real(*args)) or seen[-1]), \
                mock.patch.object(dashboard, 'choose_spec_act', lambda plans, specs, chosen: {'path': kit.SPEC}):
            report = self.status()
        self.assertIsNone(report['plan'])
        self.assertTrue(seen and all(doc.closed for doc in seen))

    def test_the_plan_handle_is_closed_when_the_choice_of_the_act_fails(self):
        seen, real = [], doc_open.open_doc

        def failing(*args):
            raise RuntimeError('boom')
        with mock.patch.object(doc_open, 'open_doc', lambda *args: seen.append(real(*args)) or seen[-1]), \
                mock.patch.object(dashboard, 'list_specs', failing), mock.patch.object(plan_docs, 'list_specs', failing):
            with self.assertRaises(RuntimeError):
                self.status()
        self.assertTrue(seen and all(doc.closed for doc in seen))

    def test_when_no_plan_can_be_read_there_is_no_plan(self):
        def refusing(root, target, *rest):
            raise OSError('refused')
        with mock.patch.object(doc_open, 'open_doc', refusing):
            report = self.status()
        self.assertIsNone(report['plan'])

    @LINKS
    def test_a_plan_swapped_for_a_link_shows_nothing_of_the_outside_in_any_field(self):
        real = dashboard.list_plans

        def listing(root, resolve=None):
            rows = real(root, resolve)
            self.link(self.plan)
            return rows
        with mock.patch.object(dashboard, 'list_plans', listing), mock.patch.object(plan_docs, 'list_plans', listing):
            report = self.status()
        self.assertNotIn(CANARY, self.shown(report))
        self.assertNotIn(status.git_blob_sha(self.outside.read_bytes()), self.shown(report))

    @LINKS
    def test_a_spec_swapped_for_a_link_after_the_check_shows_nothing_of_the_outside(self):
        with self.before_open(self.spec, lambda: self.link(self.spec)):
            report = self.status(kit.PLAN)
        self.assertNotIn(CANARY, self.shown(report))
        self.assertFalse(report['spec']['exists'])

    @unittest.skipIf(os.name == 'nt', 'windows-only exclusion: an open handle blocks `unlink` and `os.replace` there, so the file cannot change under it')
    def test_a_spec_removed_after_it_was_opened_is_read_from_the_handle(self):
        with self.after_open(self.spec, lambda: self.delete(self.spec)):
            report = self.status(kit.PLAN)
        self.assertTrue(report['spec']['exists'])
        self.assertTrue(report['spec'].get('title'))

    def test_a_spec_removed_between_its_check_and_its_open_does_not_exist(self):
        with self.before_open(self.spec, lambda: self.delete(self.spec)):
            report = self.status(kit.PLAN)
        self.assertEqual((report['spec']['exists'], report['spec'].get('title')), (False, None))


class WholeFileSha(Case):
    """The sha of a document is that of the WHOLE file even when only a part of it is read (K12)."""

    def test_a_plan_and_a_spec_longer_than_the_read_limit_have_the_sha_of_the_whole_file(self):
        self.plan.write_bytes(self.plan_body + b'\n<!-- ' + b'p' * (dashboard.MAX_DOC_BYTES + 5000) + b' -->\n')
        self.spec.write_bytes(self.spec_body + b'\n<!-- ' + b's' * 450_000 + b' -->\n')
        report = self.status(kit.PLAN)
        self.assertEqual(report['plan']['fileSha'], status.git_blob_sha(self.plan.read_bytes()))
        self.assertEqual(report['spec']['fileSha'], status.git_blob_sha(self.spec.read_bytes()))

    def test_the_sha_of_an_ordinary_plan_is_the_one_set_doc_status_compares(self):
        report = self.status(kit.PLAN)
        self.assertEqual(report['plan']['fileSha'], status.git_blob_sha(self.plan_body))


class TheCacheKeepsOnlyAStat(Case):
    def test_a_second_listing_of_unchanged_files_reads_no_content(self):
        dashboard.list_plans(self.root)
        dashboard.list_specs(self.root)
        time_ns = mock.patch.object(dashboard.time, 'time_ns', lambda: 10 ** 19)   # everything is settled
        with time_ns:
            dashboard.list_plans(self.root)
            dashboard.list_specs(self.root)
            reads = []
            real = doc_open.Doc.read
            with mock.patch.object(doc_open.Doc, 'read', lambda self, limit: reads.append(limit) or real(self, limit)):
                dashboard.list_plans(self.root)
                dashboard.list_specs(self.root)
        self.assertEqual(reads, [])

    def test_the_plan_handle_is_closed_before_the_lists_of_specs_are_made(self):
        """The handle lives only for the read of the plan: on Windows an open handle blocks the replace of the file while the lists are built."""
        seen, real = [], doc_open.open_doc
        states = []
        real_specs = dashboard.list_specs

        def specs(root, resolve=None):
            states.append([doc.closed for doc in seen])
            return real_specs(root, resolve)
        with mock.patch.object(doc_open, 'open_doc', lambda *args: seen.append(real(*args)) or seen[-1]), mock.patch.object(dashboard, 'list_specs', specs), mock.patch.object(plan_docs, 'list_specs', specs):
            self.status()
        self.assertTrue(states and states[0] and all(states[0]), states)

    def test_every_handle_of_a_listing_is_closed_on_a_miss_and_on_a_hit(self):
        seen, real = [], doc_open.open_doc
        with mock.patch.object(doc_open, 'open_doc', lambda *args: seen.append(real(*args)) or seen[-1]):
            for _ in range(2):
                dashboard.list_plans(self.root)
                dashboard.list_specs(self.root)
                self.status()
        self.assertGreater(len(seen), 6)
        self.assertTrue(all(doc.closed for doc in seen))

    def test_the_header_is_the_prefix_of_the_text_as_before_one_read(self):
        """A `Spec:` line that lies beyond `HEADER_BYTES` is no header field: one whole read must not change what the header says."""
        self.plan.write_text('# T\n\nStatus: draft\n\n' + 'x' * (dashboard.HEADER_BYTES + 1000) + '\n\nSpec: docs/specs/late.md\n', encoding='utf-8')
        row = next(row for row in dashboard.list_plans(self.root) if row['path'] == kit.PLAN)
        self.assertIsNone(row['spec'])


class PlanForRun(unittest.TestCase):
    """`testing/test_gate.plan_for_run` (also behind `approvals.actions[].planState`) reads through the reader, raw bytes, decoded like `read_text`."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='plan-for-run-')).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = self.tmp / 'proj'
        (self.root / 'docs' / 'plans').mkdir(parents=True)
        self.plan = self.root / 'docs' / 'plans' / 'p.md'
        self.plan.write_bytes(b'# Plan\r\n\r\nStatus: in_progress\r\nPrzebieg: run-1\r\n\r\n- [ ] S1 step\r\n')
        self.outside = self.tmp / 'outside.md'
        self.outside.write_text(OUTSIDE + 'Przebieg: run-1\n', encoding='utf-8')

    def test_the_text_is_decoded_like_read_text_with_universal_newlines(self):
        found = test_gate.plan_for_run(self.root, 'run-1')
        self.assertEqual(found[0], 'docs/plans/p.md')
        self.assertNotIn('\r', found[1])
        self.assertIn('Przebieg: run-1\n', found[1])

    def test_a_plan_removed_between_the_check_and_the_open_is_no_plan_of_the_run(self):
        real = doc_open.open_doc

        def opening(root, target, *rest):
            self.plan.unlink()
            return real(root, target, *rest)
        with mock.patch.object(doc_open, 'open_doc', opening):
            self.assertIsNone(test_gate.plan_for_run(self.root, 'run-1'))

    @LINKS
    def test_a_plan_swapped_for_a_link_is_not_read(self):
        real = doc_open.open_doc

        def opening(root, target, *rest):
            spare = self.plan.with_name('p.lnk')
            spare.symlink_to(self.outside)
            os.replace(spare, self.plan)
            return real(root, target, *rest)
        with mock.patch.object(doc_open, 'open_doc', opening):
            found = test_gate.plan_for_run(self.root, 'run-1')
        self.assertIsNone(found)

    def test_a_plan_over_the_limit_is_still_skipped(self):
        self.plan.write_bytes(self.plan.read_bytes() + b'x' * test_gate.MAX_PLAN_BYTES)
        self.assertIsNone(test_gate.plan_for_run(self.root, 'run-1'))

    @LINKS
    def test_the_plan_state_of_an_approval_is_none_for_a_plan_that_became_a_link(self):
        real = doc_open.open_doc

        def opening(root, target, *rest):
            spare = self.plan.with_name('p.lnk')
            spare.symlink_to(self.outside)
            os.replace(spare, self.plan)
            return real(root, target, *rest)
        with mock.patch.object(doc_open, 'open_doc', opening):
            self.assertIsNone(status.plan_state_for_run(self.root, 'run-1'))


if __name__ == '__main__':
    unittest.main()
