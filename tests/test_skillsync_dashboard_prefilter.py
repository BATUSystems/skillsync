"""CORE-2800-PLAN-READ, F6: a cached answer is checked by the `lstat` key of the path BEFORE any open (K16). A hit opens nothing and reads nothing; a file that was
swapped for a link, a directory swapped for a link, a file that is gone, an inode of 0 or a change of the file never keeps the old answer."""
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))

from skillsync_workflow import doc_open, doctext, plan_docs  # noqa: E402
from skillsync_workflow.dashboard import core as dashboard
import test_skillsync_dashboard_server as kit  # noqa: E402
import tmp_paths  # noqa: E402
from test_skillsync_dashboard_safe_read import CANARY, LINKS, Case as Base  # noqa: E402


class Warm(Base):
    def setUp(self):
        super().setUp()
        for module in (dashboard, plan_docs):   # M3: `plan_docs` reads its own name
            patcher = mock.patch.object(module, 'DOC_SETTLE_NS', 0)   # every file is settled: the answers are kept
            patcher.start()
            self.addCleanup(patcher.stop)

    def opens(self):
        """Context manager: the paths that `doc_open.open_doc` was asked for."""
        real, seen = doc_open.open_doc, []
        self.seen = seen

        def counting(root, target, *rest):
            seen.append(Path(target))
            return real(root, target, *rest)
        return mock.patch.object(doc_open, 'open_doc', counting)

    def listing(self):
        return dashboard.list_plans(self.root), dashboard.list_specs(self.root), dashboard.doc_item(self.root, kit.SPEC)

    def warm(self):
        first = self.listing()
        self.assertIn(kit.PLAN, self.paths(first[0]), 'control: the plan is listed')
        self.assertIsNotNone(first[2], 'control: the document is shown')
        return first


class AHitOpensNothing(Warm):
    def test_a_second_call_opens_no_file_and_reads_no_text(self):
        first = self.warm()
        with self.opens(), mock.patch.object(dashboard, 'read_masked', side_effect=AssertionError('a hit reads nothing')), mock.patch.object(doctext, 'read_masked', side_effect=AssertionError('a hit reads nothing')), mock.patch.object(plan_docs, 'read_masked', side_effect=AssertionError('a hit reads nothing')):
            second = self.listing()
        self.assertEqual(self.seen, [], 'a hit opens nothing')
        self.assertEqual(second, first)

    def test_an_entry_without_a_key_gets_one_at_the_next_read(self):
        real = dashboard._lstat_key
        calls = []

        def changing(path):   # the first key of the plan is not the file that is opened next: the entry is kept without a key
            gone, key = real(path)
            if Path(path) == self.plan and not calls:
                calls.append(1)
                key = (*key[:2], key[2] + 1, *key[3:])
            return gone, key
        with mock.patch.object(dashboard, '_lstat_key', changing), mock.patch.object(plan_docs, '_lstat_key', changing):
            self.listing()
        self.assertTrue(calls, 'control: the first lstat was changed')
        self.assertIsNone(dashboard._PLAN_CACHE[str(self.plan)][2], 'control: kept without a key')
        self.listing()   # opened again, the entry gets its key
        self.assertIsNotNone(dashboard._PLAN_CACHE[str(self.plan)][2])
        with self.opens():
            self.listing()
        self.assertEqual(self.seen, [])

    @unittest.skipIf(os.name == 'nt', 'windows-only exclusion: `st_ctime` of `lstat` is the creation time there, the known limit of the key')
    def test_a_rewrite_in_place_with_the_same_size_and_mtime_is_opened_again(self):
        self.warm()
        size, ns = self.plan.stat().st_size, self.plan.stat().st_mtime_ns
        body = self.plan.read_bytes()
        changed = body.replace(b'Demo', b'Demx', 1)
        self.assertEqual(len(changed), size, 'control: the same size')
        import time
        time.sleep(0.02)
        self.plan.write_bytes(changed)
        os.utime(self.plan, ns=(ns, ns))
        with self.opens():
            rows = dashboard.list_plans(self.root)
        self.assertIn(self.plan, self.seen, 'the change time is a part of the key')
        self.assertIn('Demx', ''.join(row['title'] for row in rows if row['path'] == kit.PLAN))

    def test_a_changed_file_is_opened_and_read_again(self):
        self.warm()
        self.restore(self.plan, b'# Plan: Zmieniony\n\nStatus: in_progress\n')
        with self.opens():
            rows = dashboard.list_plans(self.root)
        self.assertIn(self.plan, self.seen, 'the plan is opened')
        self.assertEqual([row['title'] for row in rows if row['path'] == kit.PLAN], ['Plan: Zmieniony'])


class WhatTheKeyMustNotTrust(Warm):
    @LINKS
    def test_a_plan_swapped_for_a_link_is_opened_and_refused(self):
        self.warm()
        self.link(self.plan)
        with self.opens():
            rows = dashboard.list_plans(self.root, lambda root, rel: root / rel)   # the answer of `resolve_doc` from before the swap
        self.assertIn(self.plan, self.seen, 'a link changes the key: the reader is asked')
        self.assertNotIn(kit.PLAN, self.paths(rows))
        self.assertNotIn(CANARY, json.dumps(rows))

    @LINKS
    def test_a_spec_swapped_for_a_link_shows_nothing_of_the_outside(self):
        self.warm()
        self.link(self.spec)
        stale = lambda root, rel: root / rel   # noqa: E731 - the answer of `resolve_doc` from before the swap
        with self.opens():
            specs, item = dashboard.list_specs(self.root, stale), dashboard.doc_item(self.root, kit.SPEC, stale)
        self.assertIn(self.spec, self.seen)
        self.assertNotIn(CANARY, json.dumps([specs, item]))
        self.assertNotIn(kit.SPEC, self.paths(specs))
        self.assertIsNone(item)

    @LINKS
    @unittest.skipIf(os.name == 'nt', 'windows-only exclusion: a directory link needs a junction there, covered by the junction probe of the measurement')
    def test_the_directory_of_the_plans_swapped_for_a_link_shows_nothing_of_the_outside(self):
        self.warm()
        elsewhere = self.tmp / 'elsewhere'
        elsewhere.mkdir()
        tmp_name = Path(kit.PLAN).name
        tmp_paths.child(elsewhere, tmp_name).write_text(self.outside.read_text(encoding='utf-8'), encoding='utf-8')
        plans = self.root / 'docs' / 'plans'
        parked = self.root / 'docs' / 'plans.parked'
        os.replace(plans, parked)
        plans.symlink_to(elsewhere, target_is_directory=True)
        rows = dashboard.list_plans(self.root, lambda root, rel: root / rel)   # the answer of `resolve_doc` from before the swap
        self.assertNotIn(CANARY, json.dumps(rows))
        self.assertNotIn(kit.PLAN, self.paths(rows))
        self.assertIsNone(dashboard._plan_content(self.plan, None, self.plan, self.root))

    def test_a_plan_that_is_gone_drops_out_of_the_list_and_of_the_cache(self):
        self.warm()
        key = str(self.plan)
        self.assertIn(key, dashboard._PLAN_CACHE, 'control: the plan is kept')
        self.delete(self.plan)
        self.assertIsNone(dashboard._plan_content(self.plan, None, self.plan, self.root))
        self.assertNotIn(key, dashboard._PLAN_CACHE)
        self.assertNotIn(kit.PLAN, self.paths(dashboard.list_plans(self.root)))

    def test_a_spec_and_a_document_that_are_gone_drop_out(self):
        self.warm()
        self.delete(self.spec)
        stale = lambda root, rel: root / rel   # noqa: E731 - the answer of `resolve_doc` from before the removal
        self.assertIsNone(dashboard._spec_header(self.spec, None, self.spec, self.root))
        self.assertNotIn(str(self.spec), dashboard._SPEC_CACHE)
        self.assertIsNone(dashboard.doc_item(self.root, kit.SPEC, stale))
        self.assertNotIn(str(self.spec), dashboard._DOC_CACHE)
        self.assertNotIn(kit.SPEC, self.paths(dashboard.list_specs(self.root)))

    def test_an_inode_of_zero_is_never_trusted(self):
        real_key, real = dashboard._lstat_key, os.lstat

        def without_inode(path, *args, **kwargs):
            info = real(path, *args, **kwargs)
            return os.stat_result((info.st_mode, 0, info.st_dev, info.st_nlink, info.st_uid, info.st_gid, info.st_size,
                                   info.st_atime, info.st_mtime, info.st_ctime))

        def key_without_inode(path):   # only the key of the pre-filter sees an inode of 0 (the rest of the module needs the real `lstat`)
            with mock.patch.object(dashboard.os, 'lstat', without_inode):
                return real_key(path)
        with mock.patch.object(dashboard, '_lstat_key', key_without_inode), mock.patch.object(plan_docs, '_lstat_key', key_without_inode):
            self.warm()   # the answers are kept, but never with a key that has no inode
            with self.opens():
                self.listing()
        self.assertIn(self.plan, self.seen, 'without an inode the file is opened at every call')
        self.assertIn(self.spec, self.seen)

    def test_a_secret_added_after_the_warm_up_is_not_answered_from_the_cache(self):
        self.warm()
        secret = 'zq' + 'x7-demo-' + 'value-12345'   # assembled at run time: no token-like literal in the source
        self.restore(self.plan, f'# Plan: Key {secret}\n\nStatus: in_progress\n'.encode('utf-8'))
        os.utime(self.plan, ns=(1_700_000_000_000_000_000,) * 2)
        self.listing()   # the changed plan is read and kept with the key
        with mock.patch.dict(os.environ, {'DEMO_PREFILTER_API_TOKEN': secret}), self.opens():
            rows = dashboard.list_plans(self.root)
        self.assertIn(self.plan, self.seen, 'another set of secrets is another key: the file is opened')
        self.assertNotIn(secret, json.dumps(rows))


if __name__ == '__main__':
    unittest.main()
