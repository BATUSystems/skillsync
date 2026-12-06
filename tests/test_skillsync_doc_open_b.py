"""CORE-2900-PLAN-READ-B, R2: what the reader of phase B needs from `doc_open` (H1-H3), on top of the contract of phase A.

H1 `Doc.read_at(offset, limit)` and `Doc.tail(limit)`: a read from an offset and of the end of the file, from the same handle.
H2 a base that is not the project root (the git directory, the store of drafts): `open_doc(base, target)` reads below that base, refuses a link on
the way inside it and everything that lies outside it (the base itself is resolved, like the root).
H3 `doc_stat(root, target)`: the `os.stat_result` of a regular file, or None (a link, a directory, a missing file, outside the root); no content is read."""
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))

from layers_helpers import needs_os_symlinks  # noqa: E402
from skillsync_workflow import doc_open  # noqa: E402
from test_skillsync_doc_open import BODY, Tree  # noqa: E402


class ReadAt(Tree):
    def test_read_at_returns_the_bytes_from_the_offset(self):
        with doc_open.open_doc(self.root, self.plan) as doc:
            self.assertEqual(doc.read_at(5, 10), BODY[5:15])
            self.assertEqual(doc.read_at(0, 4), BODY[:4])
            self.assertEqual(doc.read_at(len(BODY) - 3, 100), BODY[-3:])
            self.assertEqual(doc.read_at(len(BODY), 10), b'')
            self.assertEqual(doc.read_at(len(BODY) + 50, 10), b'')
            self.assertEqual(doc.read_at(3, 0), b'')

    def test_read_at_does_not_disturb_read_and_sha(self):
        with doc_open.open_doc(self.root, self.plan) as doc:
            doc.read_at(7, 5)
            self.assertEqual(doc.read(10), BODY[:10])
            doc.read_at(7, 5)
            self.assertEqual(doc.sha(), __import__('hashlib').sha1(b'blob %d\0' % len(BODY) + BODY).hexdigest())

    def test_negative_arguments_are_refused(self):
        with doc_open.open_doc(self.root, self.plan) as doc:
            for offset, limit in ((-1, 5), (0, -1)):
                with self.subTest(offset=offset, limit=limit), self.assertRaises(ValueError):
                    doc.read_at(offset, limit)

    def test_tail_is_the_end_of_the_file(self):
        with doc_open.open_doc(self.root, self.plan) as doc:
            self.assertEqual(doc.tail(8), BODY[-8:])
            self.assertEqual(doc.tail(len(BODY) + 100), BODY)
            self.assertEqual(doc.tail(0), b'')

    def test_a_closed_document_refuses_reads(self):
        doc = doc_open.open_doc(self.root, self.plan)
        doc.close()
        for call in (lambda: doc.read_at(0, 1), lambda: doc.tail(1)):
            with self.assertRaises(ValueError):
                call()


class Base(Tree):
    """H2: the base is a git directory that is not the project root."""

    def setUp(self):
        super().setUp()
        self.git = self.tmp / 'gitdirs' / 'wt'
        (self.git / 'refs' / 'heads').mkdir(parents=True)
        (self.git / 'HEAD').write_bytes(b'ref: refs/heads/main\n')
        (self.git / 'refs' / 'heads' / 'main').write_bytes(b'c' * 40 + b'\n')

    def test_files_below_the_base_are_read(self):
        with doc_open.open_doc(self.git, self.git / 'HEAD') as doc:
            self.assertEqual(doc.read(100), b'ref: refs/heads/main\n')
        with doc_open.open_doc(self.git, self.git / 'refs' / 'heads' / 'main') as doc:
            self.assertEqual(doc.read(100), b'c' * 40 + b'\n')

    def test_a_target_outside_the_base_is_refused_even_when_it_is_in_the_project(self):
        for target in (self.plan, self.outside, self.git.parent / 'wt' / '..' / 'wt' / 'HEAD'):
            with self.subTest(target=str(target)), self.assertRaises(OSError):
                doc_open.open_doc(self.git, target)

    @needs_os_symlinks
    def test_a_link_inside_the_base_is_refused_and_a_link_in_the_path_of_the_base_is_resolved(self):
        (self.git / 'config').symlink_to(self.outside)
        with self.assertRaises(OSError):
            doc_open.open_doc(self.git, self.git / 'config')
        (self.git / 'refs' / 'heads' / 'trick').symlink_to(self.outside)
        with self.assertRaises(OSError):
            doc_open.open_doc(self.git, self.git / 'refs' / 'heads' / 'trick')
        alias = self.tmp / 'alias'
        alias.symlink_to(self.git, target_is_directory=True)   # the base itself may be spelled through a link: it is resolved, as the project root is
        with doc_open.open_doc(alias, alias / 'HEAD') as doc:
            self.assertEqual(doc.read(100), b'ref: refs/heads/main\n')

    @needs_os_symlinks
    def test_a_directory_below_the_base_swapped_for_a_link_is_refused(self):
        moved = self.git / 'refs2'
        moved.symlink_to(self.outside.parent, target_is_directory=True)
        with self.assertRaises(OSError):
            doc_open.open_doc(self.git, moved / 'outside.md')


class Stat(Tree):
    def test_a_regular_file_gives_its_stat(self):
        info = doc_open.doc_stat(self.root, self.plan)
        self.assertEqual((info.st_size, info.st_mtime), (len(BODY), self.plan.stat().st_mtime))

    def test_everything_else_is_none(self):
        for target in (self.root / 'docs' / 'plans', self.root / 'docs' / 'plans' / 'gone.md', self.outside, self.root / 'docs' / '..' / '..' / 'outside.md'):
            with self.subTest(target=str(target)):
                self.assertIsNone(doc_open.doc_stat(self.root, target))

    @needs_os_symlinks
    def test_a_link_is_none_and_its_target_mtime_is_not_taken(self):
        link = self.root / 'docs' / 'plans' / 'link.md'
        link.symlink_to(self.outside)
        os.utime(self.outside, (4_000_000_000, 4_000_000_000))
        self.assertIsNone(doc_open.doc_stat(self.root, link))

    @unittest.skipUnless(hasattr(os, 'mkfifo'), 'windows-only exclusion: no FIFO there')
    def test_a_fifo_is_none_without_blocking(self):
        fifo = self.root / 'docs' / 'plans' / 'pipe.md'
        os.mkfifo(fifo)
        self.assertIsNone(doc_open.doc_stat(self.root, fifo))


if __name__ == '__main__':
    unittest.main()
