"""Collision and untrusted-text tests of `skillsync backlog progress` (CORE-2110-BACKLOG-INTAKE, B3), written from the spec
(sections "Jak uniknac kolizji z recznymi zmianami" and "Tresc pliku jako dane", K4, K5, K6), not from the code.

Every case asserts the BYTES of the progress file before and after. The race cases replace `backlog._between_read_and_write`
(called between the read of the progress file and the check before the write)."""
import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unicodedata
import unittest
from argparse import Namespace
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from skillsync_workflow import backlog, backlog_cli  # noqa: E402
from tests.test_skillsync_workflow import CLI, WorkflowFixture  # noqa: E402
from tests.tmp_paths import child  # noqa: E402

FILE = 'docs/backlog.md'
PROGRESS = 'docs/backlog.progress.md'
RUN = '2026-12-19-demo-run'
SECRET = 'gh' + 'p_' + 'Ab1' * 12   # assembled at run time, never a literal
LOG = '\n'.join([
    'RUN=2026-12-19T09:00:00+01:00',
    '- 09:10 w toku: S1; eta: 10 min',
    '- 09:40 zrobione: S1 backlog show; czeka: na GO',
    '- 09:50 zrobione: S2',
    '- 10:20 czeka: na review',
    '',
])
ROW_RE = re.compile(r'- \d{4}-\d{2}-\d{2} \d{2}:\d{2} APP-12 \[[^\]]+#\d+\] .+')


class Fixture(WorkflowFixture):
    def setUp(self):
        super().setUp()
        self.write('tracked.txt', 'baseline')
        self.manifest['workflow']['backlog'] = {'file': FILE}
        self.save()
        self.write(FILE, '- [ ] APP-12 TITLEMARK of the export\n  DESCMARK description line\n')
        self.log(LOG)

    def log(self, text, run=RUN):
        return self.write(f'.skillsync/runs/{run}/checkpoints.md', text)

    def command(self, *args, run=RUN):
        return [sys.executable, str(CLI), 'backlog', 'progress', str(self.root), '--run', run, '--key', 'APP-12', *map(str, args), '--json']

    def progress(self, *args, code=0, run=RUN):
        result = subprocess.run(self.command(*args, run=run), capture_output=True, text=True, timeout=60, cwd=self.root)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        self.assertNotIn('Traceback', result.stderr)
        return json.loads(result.stdout)

    def target(self):
        return self.root / PROGRESS

    def raw(self):
        return self.target().read_bytes()

    def rows(self):
        return [line for line in self.raw().decode('utf-8', 'replace').splitlines() if line.startswith('- 20')]

    def anchors(self):
        return re.findall(r'\[([^\]]+#\d+)\]', self.raw().decode('utf-8', 'replace'))

    def blocked(self, *args, run=RUN, expect=None):
        data = self.progress(*args, code=2, run=run)
        self.assertEqual(data['status'], 'BLOCKED')
        if expect:
            self.assertIn(expect, data['reason'])
        return data

    def blocked_keeps(self, before):
        """BLOCKED rc 2 and the progress file is bytewise the same as `before` (None: it does not exist)."""
        self.blocked()
        if before is None:
            self.assertFalse(os.path.lexists(self.target()))
        else:
            self.assertEqual(self.raw(), before)

    def in_process(self, **kwargs):
        args = Namespace(path=str(self.root), run=RUN, key='APP-12', dry_run=False, json=True, manifest=None, **kwargs)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = backlog_cli.cmd_progress(args)
        return code, json.loads(out.getvalue())


class PrefixAndIdempotenceTests(Fixture):
    def test_prefix_unchanged_for_bom_lf_crlf_and_latin1(self):
        cases = {
            'bom-lf': '\ufeff# Progress\n- manual\n'.encode('utf-8'),
            'bom-crlf': '\ufeff# Progress\r\n- manual\r\n'.encode('utf-8'),
            'crlf': b'# Progress\r\n- manual \r\n\r\n',
            'latin1': b'# caf\xe9 not utf-8\n',   # other encoding than UTF-8: appended, the rest untouched
            'blank-lines-and-spaces': b'\n\n  trailing spaces   \n\n',
        }
        for name, prefix in cases.items():
            with self.subTest(name):
                self.target().write_bytes(prefix)
                data = self.progress()
                self.assertEqual(data['status'], 'PASS', data)
                raw = self.raw()
                self.assertEqual(raw[:len(prefix)], prefix)
                tail = raw[len(prefix):]
                self.assertTrue(tail.startswith(b'- 2026-12-19 09:40 APP-12 ['), tail)
                eol = b'\r\n' if b'\r\n' in prefix else b'\n'
                self.assertEqual(tail.count(b'\n'), 3)
                self.assertEqual(tail.count(eol), 3, tail)   # one kind of line end, the one of the file
                self.assertTrue(tail.endswith(eol))
                self.target().unlink()

    def test_missing_final_newline_gets_exactly_one_line_end(self):
        for prefix in (b'# Progress\n- manual no newline', b'x'):
            with self.subTest(prefix=prefix):
                self.target().write_bytes(prefix)
                self.progress()
                raw = self.raw()
                self.assertTrue(raw.startswith(prefix + b'\n- 2026-12-19 09:40 APP-12 ['), raw)
                self.assertNotIn(b'\n\n', raw)
                self.assertNotIn(b'\r', raw)
                self.target().unlink()

    def test_second_call_changes_no_byte(self):
        self.target().write_bytes(b'\xef\xbb\xbf# P\r\n')
        self.assertEqual(self.progress()['status'], 'PASS')
        after_first = self.raw()
        stamp = self.target().stat().st_mtime_ns
        data = self.progress()
        self.assertEqual((data['status'], data['appended'], data['skipped']), ('NOT_RUN', 0, 3))
        self.assertEqual(self.raw(), after_first)
        self.assertEqual(self.target().stat().st_mtime_ns, stamp)   # not even touched

    def test_bom_and_crlf_rows_count_as_present(self):
        first = self.progress()
        rows = first['added']
        self.target().write_bytes(b'\xef\xbb\xbf' + (rows[0] + '\r\n').encode('utf-8'))
        before = self.raw()
        data = self.progress()
        self.assertEqual((data['appended'], data['skipped']), (2, 1))
        self.assertEqual(self.raw()[:len(before)], before)
        self.assertEqual(sorted(self.anchors()), sorted(set(self.anchors())))   # no anchor twice
        self.assertEqual(len(self.anchors()), 3)

    def test_row_deleted_by_hand_comes_back_without_duplicating_the_others(self):
        self.progress()
        lines = self.raw().decode('utf-8').splitlines()
        self.target().write_bytes(('\n'.join([lines[0], lines[2]]) + '\n').encode('utf-8'))
        data = self.progress()
        self.assertEqual((data['appended'], data['skipped']), (1, 2))
        self.assertEqual(self.raw().decode('utf-8').splitlines(), [lines[0], lines[2], lines[1]])
        self.assertEqual(len(self.anchors()), 3)
        self.assertEqual(len(set(self.anchors())), 3)

    def test_all_rows_deleted_come_back_in_log_order(self):
        self.progress()
        original = self.raw()
        self.target().write_bytes(b'# only a heading now\n')
        self.progress()
        self.assertEqual(self.raw(), b'# only a heading now\n' + original)

    def test_anchor_in_other_text_is_not_present(self):
        anchor = f'{RUN}#3'
        other = [
            f'- 2026-12-19 09:40 APP-12 [other-run#1] a sentence that mentions [{anchor}] in the text',
            f'- note [{anchor}] looks like it but is not a row',
            f'Mention of {anchor} and [{anchor}] on a plain line',
            f'  - 2026-12-19 09:40 APP-12 [x-{RUN}#3] a different run whose id ends with ours',
            f'- 2026-12-19 09:40 APP-12 [{RUN}#30] same run, another number',
            f'    ```\n- 2026-12-19 09:40 APP-12 [{RUN}#3x] a number with a suffix',
        ]
        prefix = ('\n'.join(other) + '\n').encode('utf-8')
        self.target().write_bytes(prefix)
        data = self.progress()
        self.assertEqual((data['status'], data['appended'], data['skipped']), ('PASS', 3, 0), data)
        self.assertEqual(self.raw()[:len(prefix)], prefix)
        self.assertEqual(self.raw().count(f'[{anchor}] zrobione: S1'.encode()), 1)

    def test_anchor_of_another_run_does_not_hide_ours(self):
        self.target().write_bytes(f'- 2026-12-19 09:40 APP-12 [{RUN}x#3] zrobione: S1\n'.encode())
        data = self.progress()
        self.assertEqual((data['appended'], data['skipped']), (3, 0))


class SegmentTests(Fixture):
    def appended_rows(self, log):
        self.log('RUN=2026-12-19T09:00:00+01:00\n' + log)
        data = self.progress()
        return data

    def test_in_progress_and_eta_only_lines_give_no_row(self):
        data = self.appended_rows('- 09:10 w toku: S1; eta: 10 min\n- 09:12 eta: 5 min\n- 09:14 in progress: S2\n')
        self.assertEqual((data['status'], data['appended']), ('NOT_RUN', 0))
        self.assertFalse(self.target().exists())

    def test_cleared_wait_gives_no_row_but_done_stays(self):
        data = self.appended_rows('- 09:10 czeka: -\n- 09:11 waiting: -\n- 09:12 czeka: \u2014\n- 09:13 zrobione: A; czeka: -\n')
        self.assertEqual(data['appended'], 1)
        self.assertTrue(data['added'][0].endswith('zrobione: A'), data['added'])
        self.assertNotIn('czeka', data['added'][0])

    def test_english_done_and_waiting_give_rows(self):
        data = self.appended_rows('- 09:10 done: A\n- 09:11 waiting: review\n- 09:12 in progress: B; done: C\n')
        self.assertEqual(data['appended'], 3, data)
        self.assertTrue(data['added'][0].endswith('done: A'))
        self.assertTrue(data['added'][1].endswith('waiting: review'))
        self.assertTrue(data['added'][2].endswith('done: C'))
        self.assertNotIn('B', data['added'][2].split('] ', 1)[1])


class RaceTests(Fixture):
    """The file changes between the read and the write (K5)."""

    def call(self, hook, **kwargs):
        with mock.patch.object(backlog, '_between_read_and_write', hook):
            return backlog.append_progress(self.root, self.manifest, RUN, 'APP-12', **kwargs)

    def test_one_change_is_retried_and_the_append_lands_at_the_end_of_the_new_content(self):
        self.target().write_bytes(b'# P\n')
        calls = []

        def hook():
            calls.append(1)
            if len(calls) == 1:
                with self.target().open('ab') as handle:
                    handle.write(b'- hand written meanwhile\n')

        result = self.call(hook)
        self.assertEqual((result['status'], result['appended']), ('PASS', 3))
        self.assertEqual(len(calls), 2)
        self.assertTrue(self.raw().startswith(b'# P\n- hand written meanwhile\n- 2026-12-19 09:40 APP-12 ['))
        self.assertEqual(len(self.anchors()), 3)

    def test_change_every_time_blocks_and_leaves_the_last_state(self):
        self.target().write_bytes(b'# P\n')
        calls = []

        def hook():
            calls.append(1)
            with self.target().open('ab') as handle:
                handle.write(f'- hand {len(calls)}\n'.encode())

        with self.assertRaises(backlog.BacklogError):
            self.call(hook)
        self.assertEqual(self.raw(), b'# P\n- hand 1\n- hand 2\n')
        self.assertEqual(len(calls), 2)   # one retry, not a loop

    def test_blocked_exit_code_and_json_in_process(self):
        self.target().write_bytes(b'# P\n')

        def hook():
            with self.target().open('ab') as handle:
                handle.write(b'x\n')

        with mock.patch.object(backlog, '_between_read_and_write', hook):
            code, data = self.in_process()
        self.assertEqual((code, data['status']), (2, 'BLOCKED'))
        self.assertNotIn('APP-12 [', self.raw().decode())

    def test_mtime_change_alone_is_a_change(self):
        self.target().write_bytes(b'# P\n')
        calls = []
        base = self.target().stat().st_mtime_ns
        step = 5_000_000_000   # the change the hook makes; NTFS keeps 100 ns, FAT 2 s: 5 s is kept by every file system the tests run on

        def hook():
            calls.append(1)
            stamp = base + len(calls) * step
            os.utime(self.target(), ns=(stamp, stamp))   # same size, same inode, other mtime

        before_size = self.target().stat().st_size
        try:   # the probe asks for the change the hook makes, not a finer one (a 1 ns probe skipped this test on NTFS)
            os.utime(self.target(), ns=(base + step, base + step))
            if self.target().stat().st_mtime_ns == base:
                self.skipTest('the file system does not keep a 5 s change of mtime')
            os.utime(self.target(), ns=(base, base))
        except OSError:
            self.skipTest('os.utime not possible')
        with self.assertRaises(backlog.BacklogError):
            self.call(hook)
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.raw(), b'# P\n')
        self.assertEqual(self.target().stat().st_size, before_size)

    def test_one_mtime_change_is_retried(self):
        self.target().write_bytes(b'# P\n')
        base = self.target().stat().st_mtime_ns
        calls = []

        def hook():
            calls.append(1)
            if len(calls) == 1:
                os.utime(self.target(), ns=(base + 7_000_000_000, base + 7_000_000_000))

        result = self.call(hook)
        self.assertEqual(result['status'], 'PASS')
        self.assertEqual(len(calls), 2)
        self.assertTrue(self.raw().startswith(b'# P\n- 2026-12-19'))

    def swap(self, content, keep_stamp_of):
        """Replace the progress file by another file (another inode) of `content`, with the size and mtime of the old one."""
        old = os.stat(self.target())
        fresh = self.target().with_name('swap.tmp')
        fresh.write_bytes(content)
        os.utime(fresh, ns=(old.st_atime_ns, old.st_mtime_ns))
        os.replace(fresh, self.target())
        return old

    def test_replaced_file_with_the_same_size_and_mtime_is_a_change(self):
        self.target().write_bytes(b'AAAA\n')
        calls = []

        def hook():
            calls.append(1)
            if len(calls) == 1:
                old = self.swap(b'BBBB\n', None)
                new = os.stat(self.target())
                self.assertEqual((old.st_size, old.st_mtime_ns), (new.st_size, new.st_mtime_ns))
                self.assertNotEqual(old.st_ino, new.st_ino)

        result = self.call(hook)
        self.assertEqual(result['status'], 'PASS')
        self.assertEqual(len(calls), 2)   # the swap was seen: a second read
        self.assertTrue(self.raw().startswith(b'BBBB\n- 2026-12-19 09:40 APP-12 ['))

    def test_replaced_file_every_time_blocks(self):
        self.target().write_bytes(b'AAAA\n')
        calls = []

        def hook():
            calls.append(1)
            self.swap(b'CCCC\n' if len(calls) % 2 else b'DDDD\n', None)

        with self.assertRaises(backlog.BacklogError):
            self.call(hook)
        self.assertEqual(self.raw(), b'DDDD\n')

    def test_file_replaced_by_a_link_is_not_followed(self):
        victim = self.root / 'docs' / 'victim.md'
        victim.write_bytes(b'victim\n')
        self.target().write_bytes(b'# P\n')

        def hook():
            self.target().unlink()
            try:
                os.symlink(victim, self.target())
            except (OSError, NotImplementedError):
                self.skipTest('no symbolic links')

        with self.assertRaises(backlog.BacklogError):
            self.call(hook)
        self.assertEqual(victim.read_bytes(), b'victim\n')

    def test_file_created_by_somebody_else_meanwhile_is_not_overwritten(self):
        calls = []

        def hook():
            calls.append(1)
            if len(calls) == 1:
                self.target().write_bytes(b'# somebody was faster\n')

        result = self.call(hook)
        self.assertEqual(result['status'], 'PASS')
        self.assertFalse(result['created'])
        self.assertTrue(self.raw().startswith(b'# somebody was faster\n- 2026-12-19'))

    def test_file_deleted_meanwhile_is_not_resurrected_with_stale_content(self):
        self.target().write_bytes(b'# P\n')
        calls = []

        def hook():
            calls.append(1)
            if len(calls) == 1:
                self.target().unlink()

        try:
            result = self.call(hook)
        except backlog.BacklogError:
            self.assertFalse(self.target().exists())   # blocked: nothing written
            return
        self.assertEqual(result['status'], 'PASS')
        self.assertFalse(self.raw().startswith(b'# P'))   # the old text must not come back


class RefusalTests(Fixture):
    """Each of these is BLOCKED rc 2 and the file is untouched."""

    def test_link_as_the_progress_file(self):
        real = self.root / 'docs' / 'real.md'
        real.write_bytes(b'real\n')
        try:
            os.symlink(real, self.target())
        except (OSError, NotImplementedError):
            self.skipTest('no symbolic links')
        self.blocked()
        self.assertEqual(real.read_bytes(), b'real\n')
        self.progress('--dry-run', code=2)
        self.assertEqual(real.read_bytes(), b'real\n')

    def test_dangling_link_as_the_progress_file(self):
        gone = self.root / 'docs' / 'gone.md'
        try:
            os.symlink(gone, self.target())
        except (OSError, NotImplementedError):
            self.skipTest('no symbolic links')
        self.blocked()
        self.assertFalse(gone.exists())   # the link target was not created through the link

    def test_link_as_the_parent_directory(self):
        outside = Path(tempfile.mkdtemp(prefix='skillsync-outside-'))
        self.addCleanup(lambda: __import__('shutil').rmtree(outside, ignore_errors=True))
        try:
            os.symlink(outside, self.root / 'notes', target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest('no symbolic links')
        self.manifest['workflow']['backlog'] = {'file': FILE, 'progress': 'notes/progress.md'}
        self.save()
        self.blocked()
        self.progress('--dry-run', code=2)
        self.assertEqual(list(outside.iterdir()), [])
        (outside / 'progress.md').write_bytes(b'existing\n')
        self.blocked()
        self.assertEqual((outside / 'progress.md').read_bytes(), b'existing\n')

    def test_parent_directory_replaced_by_a_link_during_the_race(self):
        outside = Path(tempfile.mkdtemp(prefix='skillsync-outside-'))
        self.addCleanup(lambda: __import__('shutil').rmtree(outside, ignore_errors=True))
        (outside / 'backlog.progress.md').write_bytes(b'outside\n')
        self.target().write_bytes(b'# P\n')

        def hook():
            moved = self.root / 'docs-moved'
            (self.root / 'docs').rename(moved)
            try:
                os.symlink(outside, self.root / 'docs', target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest('no symbolic links')

        with mock.patch.object(backlog, '_between_read_and_write', hook):
            with self.assertRaises(backlog.BacklogError):
                backlog.append_progress(self.root, self.manifest, RUN, 'APP-12')
        self.assertEqual((outside / 'backlog.progress.md').read_bytes(), b'outside\n')

    def test_file_over_one_mib(self):
        for size in (backlog.FILE_LIMIT + 1, backlog.FILE_LIMIT * 2):
            with self.subTest(size=size):
                before = b'x' * (size - 1) + b'\n'
                self.target().write_bytes(before)
                self.blocked(expect='1 MiB')
                self.assertEqual(self.raw(), before)

    def test_append_that_would_cross_one_mib(self):
        for gap in (0, 1, 50):   # the file is `gap` bytes short of the limit: three rows (~170 bytes) do not fit
            with self.subTest(gap=gap):
                before = b'y' * (backlog.FILE_LIMIT - gap - 1) + b'\n'
                self.target().write_bytes(before)
                self.blocked(expect='1 MiB')
                self.assertEqual(self.raw(), before)

    def test_utf16_with_bom(self):
        for name, bom, codec in (('le', b'\xff\xfe', 'utf-16-le'), ('be', b'\xfe\xff', 'utf-16-be')):
            with self.subTest(name):
                before = bom + '# Progress\n'.encode(codec)
                self.target().write_bytes(before)
                self.blocked(expect='UTF-16')
                self.assertEqual(self.raw(), before)

    def test_utf16_file_of_one_character_and_empty_file_edges(self):
        self.target().write_bytes(b'\xff\xfe')   # only a BOM
        self.blocked()
        self.assertEqual(self.raw(), b'\xff\xfe')
        self.target().write_bytes(b'')   # an empty file is a valid progress file
        self.assertEqual(self.progress()['status'], 'PASS')
        self.assertTrue(self.raw().startswith(b'- 2026-12-19 09:40'))   # no leading line end for an empty file

    def test_progress_path_outside_the_project_or_not_matching_the_manifest_rules(self):
        outside = Path(tempfile.mkdtemp(prefix='skillsync-outside-'))
        self.addCleanup(lambda: __import__('shutil').rmtree(outside, ignore_errors=True))
        bad = ['../outside.md', 'docs/../../outside.md', str(outside / 'p.md'), '/etc/skillsync-progress.md', 'docs/progress.txt',
               'docs\\progress.md', 'C:/progress.md', '~/progress.md', './docs/progress.md', 'docs//progress.md', FILE, FILE.upper(),
               'docs/.md', 'docs/p\x07.md']
        for value in bad:
            with self.subTest(progress=value):
                self.manifest['workflow']['backlog'] = {'file': FILE, 'progress': value}
                self.save()
                for extra in ((), ('--dry-run',)):
                    self.progress(*extra, code=2)
                self.assertEqual(list(outside.iterdir()), [])
                self.assertEqual(sorted(path.name for path in (self.root / 'docs').iterdir()), ['backlog.md'])
                self.assertFalse((self.root.parent / 'outside.md').exists())
                self.assertFalse(Path('/etc/skillsync-progress.md').exists())

    def test_missing_parent_directory_is_never_created(self):
        for value in ('notes/progress.md', 'a/b/c/progress.md'):
            with self.subTest(progress=value):
                self.manifest['workflow']['backlog'] = {'file': FILE, 'progress': value}
                self.save()
                self.blocked()
                self.progress('--dry-run', code=2)
                self.assertFalse(child(self.root, value.split('/')[0]).exists())

    def test_parent_is_a_regular_file(self):
        self.write('notes', 'a file, not a directory\n')
        self.manifest['workflow']['backlog'] = {'file': FILE, 'progress': 'notes/progress.md'}
        self.save()
        self.blocked()
        self.assertEqual((self.root / 'notes').read_bytes(), b'a file, not a directory\n')

    def test_progress_path_is_a_directory(self):
        self.target().mkdir()
        self.blocked()
        self.assertTrue(self.target().is_dir())
        self.assertEqual(list(self.target().iterdir()), [])


class DryRunTests(Fixture):
    def test_dry_run_leaves_a_missing_file_missing_and_writes_no_state(self):
        data = self.progress('--dry-run')
        self.assertEqual((data['status'], data['appended'], data['created'], data['dry_run']), ('PASS', 3, True, True))
        self.assertFalse(os.path.lexists(self.target()))
        self.assertFalse((self.root / '.skillsync' / 'locks').exists())
        self.assertEqual(sorted(path.name for path in (self.root / 'docs').iterdir()), ['backlog.md'])

    def test_dry_run_leaves_an_existing_file_byte_and_mtime_identical(self):
        self.target().write_bytes(b'\xef\xbb\xbf# P\r\n- partial')
        before, stamp = self.raw(), self.target().stat().st_mtime_ns
        data = self.progress('--dry-run')
        self.assertEqual(data['appended'], 3)
        self.assertEqual((self.raw(), self.target().stat().st_mtime_ns), (before, stamp))
        self.assertTrue(data['added'][0].startswith('- 2026-12-19 09:40 APP-12 ['))

    def test_dry_run_reports_what_the_real_run_writes(self):
        planned = self.progress('--dry-run')['added']
        real = self.progress()['added']
        self.assertEqual(planned, real)
        self.assertEqual(self.raw().decode('utf-8').splitlines(), real)


class UntrustedTextTests(Fixture):
    def test_secret_in_a_checkpoint_is_masked_in_the_file(self):
        self.log(f'RUN=2026-12-19T09:00:00+01:00\n- 09:10 zrobione: token {SECRET}\n- 09:11 czeka: na {SECRET} i {SECRET}\n')
        data = self.progress()
        self.assertEqual(data['appended'], 2)
        content = self.raw().decode('utf-8')
        self.assertNotIn(SECRET, content)
        self.assertNotIn('Ab1Ab1', content)
        self.assertNotIn(SECRET, json.dumps(data))

    def test_secret_on_the_cut_boundary_leaves_no_fragment(self):
        lines = ['RUN=2026-12-19T09:00:00+01:00']
        for pad in range(300, 380, 4):
            lines.append(f'- 09:{pad % 60:02d} zrobione: ' + 'x' * pad + f' {SECRET} tail')
        self.log('\n'.join(lines) + '\n')
        self.progress()
        content = self.raw().decode('utf-8')
        self.assertNotIn('Ab1Ab1', content)
        self.assertNotIn(SECRET[:10], content)
        for row in self.rows():
            self.assertLessEqual(len(row), 400)

    def test_secret_split_by_the_two_segments_and_in_a_second_pass_form(self):
        self.log(f'RUN=2026-12-19T09:00:00+01:00\n- 09:10 zrobione: password={SECRET}; czeka: Authorization: Bearer {SECRET}\n')
        self.progress()
        self.assertNotIn('Ab1Ab1', self.raw().decode('utf-8'))

    def test_every_row_is_at_most_400_characters(self):
        long_text = ' '.join(f'word{i}' for i in range(3000))
        wide = '\u0105\u017c\u00f3\u0142\u0107 ' * 400 + '\U0001f600' * 300
        self.log('RUN=2026-12-19T09:00:00+01:00\n'
                 f'- 09:10 zrobione: {long_text}\n'
                 f'- 09:11 zrobione: {wide}; czeka: {long_text}\n'
                 f'- 09:12 zrobione: {"x" * 100000}\n'
                 '- 09:13 zrobione: short\n')
        data = self.progress()
        self.assertEqual(data['appended'], 4)
        lines = self.raw().decode('utf-8').split('\n')
        self.assertEqual(lines[-1], '')
        self.assertEqual(len(lines) - 1, 4)
        for line in lines[:-1]:
            self.assertLessEqual(len(line), 400, len(line))
            self.assertRegex(line, ROW_RE)
        self.assertTrue(lines[3].endswith('zrobione: short'))   # a long row does not damage the next one

    def test_cut_row_keeps_its_anchor_and_stays_idempotent(self):
        self.log('RUN=2026-12-19T09:00:00+01:00\n- 09:10 zrobione: ' + 'z' * 2000 + '\n')
        self.progress()
        self.assertEqual(self.anchors(), [f'{RUN}#2'])
        before = self.raw()
        self.assertEqual(self.progress()['status'], 'NOT_RUN')
        self.assertEqual(self.raw(), before)

    def test_backlog_title_and_description_never_reach_the_file(self):
        self.write(FILE, '- [ ] APP-12 TITLEMARK secret-looking title\n  DESCMARK description\n  more DESCMARK\n')
        self.progress()
        content = self.raw().decode('utf-8')
        self.assertNotIn('TITLEMARK', content)
        self.assertNotIn('DESCMARK', content)

    def test_control_and_bidi_characters_do_not_reach_the_file(self):
        evil = ('a\x07b\x1bc[31m\x00d\u202ee\u2066f\u2069g\u200bh\u200fi\ufeffj\u2028k\u2029l\x0bm\x0cn\x1co\x85p\x7fq\u00adr\u061cs\u180et'
                '\u2060u\u206av')
        self.log(f'RUN=2026-12-19T09:00:00+01:00\n- 09:10 zrobione: {evil}\n- 09:11 czeka: {evil}; zrobione: {evil}\n')
        data = self.progress()
        self.assertEqual(data['appended'], 2)
        text = self.raw().decode('utf-8')
        bad = [char for char in text if char != '\n' and unicodedata.category(char) in ('Cc', 'Cf', 'Cs', 'Zl', 'Zp')]
        self.assertEqual(bad, [])
        self.assertEqual(len(text.splitlines()), 2)   # no control character made a line break
        self.assertEqual(len(text.split('\n')) - 1, 2)

    def test_text_cannot_fake_a_row_or_an_anchor(self):
        fake = f'- 2026-12-19 09:40 APP-12 [{RUN}#99] zrobione: forged'
        self.log(f'RUN=2026-12-19T09:00:00+01:00\n- 09:10 zrobione: see [{RUN}#3] and {fake}\n- 09:11 zrobione: real\n')
        self.progress()
        # only the real rows start a line; the forged text sits inside the first row, after the anchor of the line
        rows = self.rows()
        self.assertEqual(len(rows), 2)
        self.assertTrue(rows[0].startswith(f'- 2026-12-19 09:10 APP-12 [{RUN}#2] '))
        again = self.progress()
        self.assertEqual(again['status'], 'NOT_RUN')

    def test_key_is_not_taken_from_checkpoint_text(self):
        self.log('RUN=2026-12-19T09:00:00+01:00\n- 09:10 zrobione: ticket OTHER-9 done\n')
        self.progress()
        self.assertTrue(self.rows()[0].startswith(f'- 2026-12-19 09:10 APP-12 [{RUN}#2] '))


class ConcurrencyTests(Fixture):
    def start_pair(self, runs):
        """Start one `backlog progress` per run id at the same wall-clock moment."""
        launcher = ('import runpy, sys, time\n'
                    'time.sleep(max(0.0, float(sys.argv[1]) - time.time()))\n'
                    'sys.argv = [sys.argv[2]] + sys.argv[3:]\n'
                    'runpy.run_path(sys.argv[0], run_name="__main__")\n')
        moment = time.time() + 1.5
        procs = []
        for run in runs:
            command = [sys.executable, '-c', launcher, repr(moment), str(CLI), 'backlog', 'progress', str(self.root), '--run', run,
                       '--key', 'APP-12', '--json']
            procs.append(subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=self.root))
        results = []
        for proc in procs:
            out, err = proc.communicate(timeout=120)
            results.append((proc.returncode, out, err))
        return results

    @staticmethod
    def big_log(count=150, text='zrobione: step'):
        return 'RUN=2026-12-19T09:00:00+01:00\n' + ''.join(f'- 09:{index % 60:02d} {text} {index} ' + 'p' * 150 + '\n' for index in range(count))

    def test_two_processes_on_the_same_run_write_every_anchor_once(self):
        self.log(self.big_log())
        for round_number in range(3):
            if self.target().exists():
                self.target().unlink()
            results = self.start_pair([RUN, RUN])
            for code, out, err in results:
                self.assertEqual(code, 0, out + err)
                self.assertNotIn('Traceback', err)
            statuses = sorted(json.loads(out)['status'] for _, out, _ in results)
            self.assertEqual(statuses, ['NOT_RUN', 'PASS'], statuses)
            self.assertEqual(sorted(self.anchors()), sorted(f'{RUN}#{number}' for number in range(2, 152)))
            self.assertEqual(len(set(self.anchors())), 150, round_number)
            content = self.raw().decode('utf-8')
            self.assertTrue(content.endswith('\n'))
            for line in content.split('\n')[:-1]:
                self.assertRegex(line, ROW_RE)   # no interleaved halves of two writes

    def test_two_runs_into_the_same_progress_file_do_not_interleave(self):
        other = '2026-12-19-other-run'
        self.log(self.big_log(120, 'zrobione: first'))
        self.log(self.big_log(120, 'zrobione: second'), run=other)
        self.target().write_bytes(b'# P\n')
        results = self.start_pair([RUN, other])
        for code, out, err in results:
            self.assertEqual(code, 0, out + err)
        raw = self.raw()
        self.assertTrue(raw.startswith(b'# P\n'))
        lines = raw.decode('utf-8').split('\n')
        self.assertEqual(lines[-1], '')
        body = lines[1:-1]
        self.assertEqual(len(body), 240)
        for line in body:
            self.assertRegex(line, ROW_RE)
        anchors = self.anchors()
        self.assertEqual(len(anchors), 240)
        self.assertEqual(len(set(anchors)), 240)
        # one writer's rows are one block: the append is one write under the lock
        owners = [line.split('[', 1)[1].split('#', 1)[0] for line in body]
        switches = sum(1 for a, b in zip(owners, owners[1:]) if a != b)
        self.assertEqual(switches, 1, 'the rows of the two runs are mixed')


if __name__ == '__main__':
    unittest.main()
