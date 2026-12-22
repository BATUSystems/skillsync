"""CORE-2800-PLAN-READ, F1: `doc_open.open_doc`, the one reader of project documents that never follows a link on the way.

What it must do (spec K9-K12, K14): open a regular file below the project root without following a link in ANY component, answer with `OSError`
for everything else (missing, link, directory, FIFO, outside the root), give the sha of the WHOLE file from the same handle, survive a plain
replacement of the file (a new regular file at the same path), and have a fallback for systems without `dir_fd` (Windows) that refuses a
path whose real path differs. `dashboard.read_masked(path, limit, root, doc)` stays the seam the existing tests substitute."""
import errno
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))

from skillsync_workflow import doc_open  # noqa: E402
from skillsync_workflow.dashboard import core as dashboard
from layers_helpers import needs_os_symlinks  # noqa: E402

BODY = b'# Plan: demo\n\nStatus: draft\n\n## Progress\n\n- [ ] S1 step\n'


def blob_sha(data):
    return hashlib.sha1(b'blob %d\0' % len(data) + data).hexdigest()


class Tree(unittest.TestCase):
    """A project root in a temporary directory with `docs/plans/a.md`, and a file outside it."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='doc-open-')).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = self.tmp / 'proj'
        (self.root / 'docs' / 'plans').mkdir(parents=True)
        self.plan = self.root / 'docs' / 'plans' / 'a.md'
        self.plan.write_bytes(BODY)
        self.outside = self.tmp / 'outside.md'
        self.outside.write_bytes(b'# OUTSIDE\n\nStatus: done\n')

    def replace_with(self, path, data):
        spare = path.with_name(path.name + '.new')
        spare.write_bytes(data)
        os.replace(spare, path)


class Basics(Tree):
    def test_a_regular_file_is_read_with_its_stat_and_name(self):
        with doc_open.open_doc(self.root, self.plan) as doc:
            self.assertEqual((doc.name, doc.info.st_size, doc.read(1000)), ('a.md', len(BODY), BODY))
            self.assertEqual(doc.read(5), BODY[:5])   # each read starts at the beginning

    def test_the_whole_text_is_not_needed_for_a_cut(self):
        with doc_open.open_doc(self.root, self.plan) as doc:
            self.assertEqual(doc.read(7), BODY[:7])

    def test_a_missing_file_is_an_oserror(self):
        with self.assertRaises(OSError):
            doc_open.open_doc(self.root, self.root / 'docs' / 'plans' / 'gone.md')

    def test_a_directory_is_an_oserror(self):
        with self.assertRaises(OSError):
            doc_open.open_doc(self.root, self.root / 'docs' / 'plans')

    @unittest.skipUnless(hasattr(os, 'mkfifo'), 'windows-only exclusion: no FIFO there')
    def test_a_fifo_is_an_oserror_and_does_not_block(self):
        fifo = self.root / 'docs' / 'plans' / 'pipe.md'
        os.mkfifo(fifo)
        outcome = []

        def attempt():
            try:
                doc_open.open_doc(self.root, fifo)
                outcome.append('opened')
            except OSError:
                outcome.append('refused')
        worker = threading.Thread(target=attempt, daemon=True)
        worker.start()
        worker.join(5)
        if worker.is_alive():   # a regression (no O_NONBLOCK) would hang here; release the open so the thread ends
            self.fail('open_doc blocks on a FIFO')
        self.assertEqual(outcome, ['refused'])

    @unittest.skipUnless(os.name == 'posix' and os.path.isdir('/proc/self/fd'), 'windows-only exclusion: no /proc/self/fd to count descriptors')
    def test_refusals_do_not_leak_descriptors(self):
        fifo = self.root / 'docs' / 'plans' / 'pipe.md'
        os.mkfifo(fifo)
        link = self.root / 'docs' / 'plans' / 'link.md'
        link.symlink_to(self.outside)
        cases = [fifo, link, self.root / 'docs' / 'plans', self.root / 'docs' / 'plans' / 'none.md', self.outside]

        def count():
            return len(os.listdir('/proc/self/fd'))
        before = count()
        for _ in range(200):
            for case in cases:
                with self.assertRaises(OSError):
                    doc_open.open_doc(self.root, case)
        self.assertEqual(count(), before)

    @unittest.skipUnless(os.name == 'posix' and os.path.isdir('/proc/self/fd'), 'windows-only exclusion: no /proc/self/fd to count descriptors')
    def test_the_fallback_does_not_leak_descriptors_when_the_file_is_not_the_one_at_the_path(self):
        def count():
            return len(os.listdir('/proc/self/fd'))
        before = count()
        with mock.patch.object(doc_open, '_by_descriptor', lambda: False), mock.patch.object(doc_open.os.path, 'samestat', lambda a, b: False), \
                mock.patch.object(doc_open.time, 'sleep'):
            for _ in range(100):
                with self.assertRaises(OSError):
                    doc_open.open_doc(self.root, self.plan)
        self.assertEqual(count(), before)

    @unittest.skipUnless(os.name == 'posix', 'windows-only exclusion: the descriptor walk exists only where `dir_fd` does')
    def test_the_descriptor_walk_is_the_one_used_on_posix(self):
        self.assertTrue(doc_open._by_descriptor())

    def test_an_empty_file_has_the_empty_blob_sha_and_a_limit_of_zero_reads_nothing(self):
        empty = self.root / 'docs' / 'plans' / 'empty.md'
        empty.write_bytes(b'')
        with doc_open.open_doc(self.root, empty) as doc:
            self.assertEqual((doc.read(10), doc.read(0), doc.sha()), (b'', b'', 'e69de29bb2d1d6434b8b29ae775ad8c2e48c5391'))

    def test_a_file_as_long_as_the_limit_is_read_whole_and_its_sha_is_right(self):
        with doc_open.open_doc(self.root, self.plan) as doc:
            self.assertEqual(doc.read(len(BODY)), BODY)
            self.assertEqual(doc.sha(), blob_sha(BODY))
            self.assertEqual(doc.read(0), b'')

    def test_a_path_outside_the_root_or_with_dots_is_an_oserror(self):
        for target in (self.outside, self.root / 'docs' / '..' / '..' / 'outside.md', self.root / 'docs' / 'plans' / '..' / 'plans' / 'a.md'):
            with self.subTest(target=str(target)), self.assertRaises(OSError):
                doc_open.open_doc(self.root, target)

    def test_a_root_spelled_with_dots_is_resolved_and_still_reads(self):
        spelled = self.root / 'docs' / '..'
        with doc_open.open_doc(spelled, self.plan) as doc:
            self.assertEqual(doc.read(1000), BODY)

    def test_a_path_outside_the_root_is_refused_also_when_the_name_exists_inside_it(self):
        (self.root / 'top.md').write_bytes(b'# INSIDE\n')
        (self.tmp / 'top.md').write_bytes(b'# OUTSIDE\n')
        with self.assertRaises(OSError):
            doc_open.open_doc(self.root, self.tmp / 'top.md')

    def test_the_context_closes_the_handle(self):
        with doc_open.open_doc(self.root, self.plan) as doc:
            self.assertFalse(doc.closed)
        self.assertTrue(doc.closed)
        doc.close()   # twice is fine

    @unittest.skipIf(os.name == 'nt', 'windows-only exclusion: the CRT opens without FILE_SHARE_DELETE, so an open file cannot be replaced')
    def test_a_plain_replacement_after_the_open_is_read_from_the_handle(self):
        with doc_open.open_doc(self.root, self.plan) as doc:
            self.replace_with(self.plan, b'# New\n')
            self.assertEqual(doc.read(1000), BODY)   # the old file, no error: the handle is the file that was checked


@needs_os_symlinks
class Links(Tree):
    def test_a_link_as_the_file_is_refused(self):
        self.plan.unlink()
        self.plan.symlink_to(self.outside)
        with self.assertRaises(OSError):
            doc_open.open_doc(self.root, self.plan)

    def test_a_link_as_a_directory_on_the_way_is_refused(self):
        moved = self.root / 'docs' / 'plans-real'
        (self.root / 'docs' / 'plans').rename(moved)
        (self.tmp / 'elsewhere').mkdir()
        (self.tmp / 'elsewhere' / 'a.md').write_bytes(b'# ELSEWHERE\n')
        (self.root / 'docs' / 'plans').symlink_to(self.tmp / 'elsewhere')
        with self.assertRaises(OSError):
            doc_open.open_doc(self.root, self.root / 'docs' / 'plans' / 'a.md')

    def test_a_root_that_is_given_through_a_link_still_reads_a_literal_path(self):
        alias = self.tmp / 'alias'
        alias.symlink_to(self.root)
        for root, target in ((alias, alias / 'docs' / 'plans' / 'a.md'), (alias, self.plan)):   # the target as under the root as given, or under its real path
            with self.subTest(root=str(root), target=str(target)), doc_open.open_doc(root, target) as doc:
                self.assertEqual(doc.read(1000), BODY)


class Sha(Tree):
    def big(self, size):
        data = (b'line of a big plan\n' * (size // 19 + 1))[:size]
        self.plan.write_bytes(data)
        return data

    def test_the_sha_is_that_of_the_whole_file_even_after_a_short_read(self):
        data = self.big(700_000)
        with doc_open.open_doc(self.root, self.plan) as doc:
            doc.read(1000)
            self.assertEqual(doc.sha(), blob_sha(data))

    def test_the_sha_after_a_whole_read_and_without_any_read(self):
        with doc_open.open_doc(self.root, self.plan) as doc:
            self.assertEqual(doc.sha(), blob_sha(BODY))
            self.assertEqual(doc.read(1000), BODY)
            self.assertEqual(doc.sha(), blob_sha(BODY))

    def test_the_sha_equals_git_hash_object(self):
        if shutil.which('git') is None:
            self.skipTest('no git here')
        data = self.big(40_000)
        git = subprocess.run(['git', 'hash-object', '--no-filters', str(self.plan)], capture_output=True, text=True, check=True).stdout.strip()
        with doc_open.open_doc(self.root, self.plan) as doc:
            self.assertEqual((doc.sha(), git), (blob_sha(data), blob_sha(data)))

    def test_a_file_that_changed_size_while_it_is_hashed_has_no_sha(self):
        self.big(200_000)
        with doc_open.open_doc(self.root, self.plan) as doc:
            os.truncate(self.plan, 1000)
            self.assertIsNone(doc.sha())


class Fallback(Tree):
    """The branch for a system without `dir_fd` (Windows), forced on this one."""

    def setUp(self):
        super().setUp()
        forced = mock.patch.object(doc_open, '_by_descriptor', lambda: False)
        forced.start()
        self.addCleanup(forced.stop)

    def test_a_regular_file_and_the_refusals(self):
        with doc_open.open_doc(self.root, self.plan) as doc:
            self.assertEqual(doc.read(1000), BODY)
        for target in (self.root / 'docs' / 'plans', self.outside, self.root / 'docs' / 'plans' / 'gone.md'):
            with self.subTest(target=str(target)), self.assertRaises(OSError):
                doc_open.open_doc(self.root, target)

    @needs_os_symlinks
    def test_links_are_refused_as_the_file_and_as_a_directory(self):
        link = self.root / 'docs' / 'plans' / 'l.md'
        link.symlink_to(self.outside)
        with self.assertRaises(OSError):
            doc_open.open_doc(self.root, link)
        (self.root / 'docs' / 'real').mkdir()
        (self.root / 'docs' / 'real' / 'b.md').write_bytes(BODY)
        (self.root / 'docs' / 'via').symlink_to(self.root / 'docs' / 'real')
        with self.assertRaises(OSError):
            doc_open.open_doc(self.root, self.root / 'docs' / 'via' / 'b.md')

    def test_a_file_that_is_not_the_one_at_the_path_is_tried_again(self):
        """`samestat` says no once (the file was replaced between the open and the check), then the real answer: the second attempt reads."""
        real = os.path.samestat
        calls = []

        def once_false(first, second):
            calls.append(1)
            return False if len(calls) == 1 else real(first, second)
        with mock.patch.object(doc_open.os.path, 'samestat', once_false), doc_open.open_doc(self.root, self.plan) as doc:
            self.assertEqual((doc.read(1000), len(calls)), (BODY, 2))

    def test_a_file_that_is_never_the_one_at_the_path_is_given_up(self):
        with mock.patch.object(doc_open.os.path, 'samestat', lambda first, second: False), mock.patch.object(doc_open.time, 'sleep'):
            with self.assertRaises(OSError):
                doc_open.open_doc(self.root, self.plan)

    def test_a_permission_error_is_retried_twice_and_then_given_up(self):
        real_open, failures = os.open, []

        def busy(path, flags, *args, **kwargs):
            if Path(path) == self.plan and len(failures) < limit:
                failures.append(path)
                raise PermissionError(errno.EACCES, 'in use')
            return real_open(path, flags, *args, **kwargs)
        for limit, reads in ((2, True), (9, False)):
            failures.clear()
            with self.subTest(failures=limit), mock.patch.object(doc_open.os, 'open', busy), mock.patch.object(doc_open.time, 'sleep'):
                if reads:
                    with doc_open.open_doc(self.root, self.plan) as doc:
                        self.assertEqual(doc.read(1000), BODY)
                else:
                    with self.assertRaises(OSError):
                        doc_open.open_doc(self.root, self.plan)

    @unittest.skipUnless(hasattr(os, 'mkfifo'), 'windows-only exclusion: no FIFO there')
    def test_what_is_not_a_regular_file_is_not_opened_at_all(self):
        """A FIFO or a directory is refused by `lstat`, before any `open`: on a system without `O_NONBLOCK` an `open` of a FIFO would wait."""
        fifo = self.root / 'docs' / 'plans' / 'pipe.md'
        os.mkfifo(fifo)
        opened = []
        real_open = os.open

        def spy(path, *args, **kwargs):
            opened.append(str(path))
            return real_open(path, *args, **kwargs)
        with mock.patch.object(doc_open.os, 'open', spy):
            for target in (fifo, self.root / 'docs' / 'plans'):
                with self.subTest(target=str(target)), self.assertRaises(OSError):
                    doc_open.open_doc(self.root, target)
        self.assertEqual(opened, [])

    @needs_os_symlinks
    def test_a_root_given_through_a_link_still_reads(self):
        alias = self.tmp / 'alias'
        alias.symlink_to(self.root)
        with doc_open.open_doc(alias, alias / 'docs' / 'plans' / 'a.md') as doc:
            self.assertEqual(doc.read(1000), BODY)


@unittest.skipUnless(os.name == 'nt', 'windows-only: mklink /J needs a real Windows file system')
class WindowsJunction(Tree):
    def test_a_junction_on_the_way_is_refused_without_the_right_to_make_symlinks(self):
        (self.tmp / 'elsewhere').mkdir()
        (self.tmp / 'elsewhere' / 'a.md').write_bytes(b'# ELSEWHERE\n')
        shutil.rmtree(self.root / 'docs' / 'plans')
        subprocess.run(['cmd', '/c', 'mklink', '/J', str(self.root / 'docs' / 'plans'), str(self.tmp / 'elsewhere')], check=True, capture_output=True)
        with self.assertRaises(OSError):
            doc_open.open_doc(self.root, self.root / 'docs' / 'plans' / 'a.md')


class ReadMaskedSeam(Tree):
    """`read_masked(path, limit=MAX_DOC_BYTES, root=None, doc=None)`: without `root` as before, with `root` through the reader, with `doc` from it."""

    def test_without_root_it_is_the_old_reader_and_the_limit_stays_second_and_optional(self):
        self.assertEqual(dashboard.read_masked(self.plan), BODY.decode())
        self.assertEqual(dashboard.read_masked(self.plan, 7), BODY[:7].decode())
        self.assertEqual(dashboard.read_masked(self.plan, 7, None, None), BODY[:7].decode())

    def test_with_root_it_reads_through_the_reader_and_refuses_what_it_refuses(self):
        self.assertEqual(dashboard.read_masked(self.plan, 7, self.root), BODY[:7].decode())
        with self.assertRaises(OSError):
            dashboard.read_masked(self.outside, 100, self.root)

    def test_with_a_doc_it_reads_that_handle_and_leaves_it_open(self):
        with doc_open.open_doc(self.root, self.plan) as doc, mock.patch.object(doc_open, 'open_doc', side_effect=AssertionError('opened again')):
            self.assertEqual(dashboard.read_masked(self.plan, 1000, self.root, doc), BODY.decode())
            self.assertFalse(doc.closed)

    def test_the_handle_opened_here_is_closed(self):
        seen = []
        real = doc_open.open_doc
        with mock.patch.object(doc_open, 'open_doc', lambda *args: seen.append(real(*args)) or seen[-1]):
            dashboard.read_masked(self.plan, 1000, self.root)
        self.assertTrue(seen and seen[0].closed)

    def test_a_secret_is_masked_before_the_cut(self):
        token = 'api_key = "' + 'x' * 30 + '"\n'
        self.plan.write_text(token + 'tail\n', encoding='utf-8')
        text = dashboard.read_masked(self.plan, 1000, self.root)
        self.assertNotIn('x' * 30, text)

    def test_a_secret_of_the_environment_cut_by_the_limit_is_masked_whole_not_shown_in_part(self):
        secret = 'S3cretValue0123456789'
        self.plan.write_text('before ' + secret + ' after\n', encoding='utf-8')
        with mock.patch.dict('os.environ', {'STATUSBOARD_TEST_PAT_TOKEN': secret}):
            text = dashboard.read_masked(self.plan, len('before ') + 10, self.root)
        self.assertNotIn('S3cret', text)
        self.assertTrue(text.startswith('before '))


if __name__ == '__main__':
    unittest.main()
