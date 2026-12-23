"""`skillsync backlog progress` (CORE-2110-BACKLOG-INTAKE, B3): rows from the checkpoints of a run, appended at the end of the progress file.

The collision tests (change in the middle, BOM, link, >1 MiB) belong to the independent test-writer; the hook for them is
`backlog._between_read_and_write` (called between the read of the progress file and the check before the write)."""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from skillsync_workflow import backlog  # noqa: E402
from tests.test_skillsync_workflow import CLI, WorkflowFixture  # noqa: E402

FILE = 'docs/backlog.md'
PROGRESS = 'docs/backlog.progress.md'
RUN = '2026-12-19-demo-run'
SECRET = 'gh' + 'p_' + 'Ab1' * 12
LOG = '\n'.join([
    'RUN=2026-12-19T09:00:00+01:00',
    '- 09:10 w toku: S1; eta: 10 min',
    '- 09:40 zrobione: S1 backlog show; czeka: na GO',
    '- 23:50 zrobione: S2',
    '- 00:20 czeka: na review',
    '',
])


class ProgressFixture(WorkflowFixture):
    def setUp(self):
        super().setUp()
        self.write('tracked.txt', 'baseline')
        self.manifest['workflow']['backlog'] = {'file': FILE}
        self.save()
        self.write(FILE, '- [ ] APP-12 Add the export\n')
        self.log(LOG)

    def log(self, text, run=RUN):
        return self.write(f'.skillsync/runs/{run}/checkpoints.md', text)

    def progress(self, *args, json_out=True, code=0, run=RUN):
        command = [sys.executable, str(CLI), 'backlog', 'progress', str(self.root), '--run', run, *map(str, args)]
        if json_out:
            command.append('--json')
        result = subprocess.run(command, capture_output=True, text=True, timeout=30, cwd=self.root)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        self.assertNotIn('Traceback', result.stderr)
        return json.loads(result.stdout) if json_out else result

    def target(self):
        return self.root / PROGRESS


class BuildTests(unittest.TestCase):
    def test_rows_use_done_and_wait_segments_only(self):
        rows, skipped = backlog.build_progress_lines(LOG, RUN, 'APP-12')
        self.assertEqual(skipped, 0)
        self.assertEqual([(item['anchor'], item['row']) for item in rows], [
            (f'{RUN}#3', f'- 2026-12-19 09:40 APP-12 [{RUN}#3] zrobione: S1 backlog show; czeka: na GO'),
            (f'{RUN}#4', f'- 2026-12-19 23:50 APP-12 [{RUN}#4] zrobione: S2'),
            (f'{RUN}#5', f'- 2026-12-20 00:20 APP-12 [{RUN}#5] czeka: na review'),   # the time went back: the next day
        ])

    def test_anchors_in_skip_are_counted_not_built(self):
        rows, skipped = backlog.build_progress_lines(LOG, RUN, 'APP-12', {f'{RUN}#3', f'{RUN}#5'})
        self.assertEqual(([item['line'] for item in rows], skipped), ([4], 2))

    def test_own_date_of_a_line_wins(self):
        rows, _ = backlog.build_progress_lines('- 2026-12-25 08:00 zrobione: S1\n', RUN, 'APP-12')
        self.assertTrue(rows[0]['row'].startswith('- 2026-12-25 08:00 APP-12 '))

    def test_day_from_the_run_id_without_a_run_line(self):
        rows, _ = backlog.build_progress_lines('- 08:00 zrobione: S1\n', RUN, 'APP-12')
        self.assertTrue(rows[0]['row'].startswith('- 2026-12-19 08:00 '))

    def test_no_day_is_an_error_not_a_guess(self):
        with self.assertRaises(backlog.BacklogError):
            backlog.build_progress_lines('- 08:00 zrobione: S1\n', 'plain-run', 'APP-12')

    def test_secret_is_masked_and_row_is_cut_to_400(self):
        text = f'- 09:00 zrobione: token {SECRET} ' + 'x' * 900 + '\n'
        rows, _ = backlog.build_progress_lines('RUN=2026-12-19T09:00:00+01:00\n' + text, RUN, 'APP-12')
        row = rows[0]['row']
        self.assertNotIn(SECRET, row)
        self.assertLessEqual(len(row), backlog.ROW_LIMIT)
        self.assertGreater(len(row), 300)

    def test_anchor_search_only_at_the_row_shape(self):
        text = f'- 2026-12-19 09:40 APP-12 [{RUN}#3] a\n- note [{RUN}#4] fake\n- 2026-12-19 09:40 APP-12 [other#5] x\n'
        self.assertEqual(backlog.existing_anchors(text, RUN), {f'{RUN}#3'})
        self.assertEqual(backlog.existing_anchors('\ufeff' + text, RUN), {f'{RUN}#3'})


class DayAndTextTests(unittest.TestCase):
    def rows(self, text, run=RUN):
        return [item['row'] for item in backlog.build_progress_lines(text, run, 'APP-12')[0]]

    def test_wait_without_anything_gives_no_row(self):
        text = '- 09:00 czeka: -\n- 09:01 waiting: nothing\n- 09:02 zrobione: S1; czeka: nic\n- 09:03 waiting: review.\n'
        self.assertEqual(self.rows(text), [f'- 2026-12-19 09:02 APP-12 [{RUN}#3] zrobione: S1',
                                           f'- 2026-12-19 09:03 APP-12 [{RUN}#4] waiting: review.'])

    def test_control_and_bidi_characters_do_not_reach_the_row(self):
        row = self.rows('- 09:00 zrobione: a\u202eb\x1b[31mc\u2028d\n')[0]
        for char in ('\u202e', '\x1b', '\u2028'):
            self.assertNotIn(char, row)
        self.assertTrue(row.startswith(f'- 2026-12-19 09:00 APP-12 [{RUN}#1] zrobione: a'))

    def test_checkpoint_text_cannot_fake_an_anchor(self):
        text = f'- 09:00 zrobione: S1 [{RUN}#9]\n- 09:01 zrobione: x\n- 2026-12-19 09:40 APP-12 [{RUN}#7] y\n'
        rows = self.rows(text)
        self.assertEqual(backlog.existing_anchors('\n'.join(rows) + '\n', RUN), {f'{RUN}#1', f'{RUN}#2'})

    def test_own_date_that_is_no_date_is_blocked(self):
        with self.assertRaises(backlog.BacklogError) as caught:
            backlog.build_progress_lines('- 2026-02-30 08:00 zrobione: S1\n', RUN, 'APP-12')
        self.assertIn('day of line 1', str(caught.exception))

    def test_bad_clock_without_a_row_is_blocked_too(self):
        with self.assertRaises(backlog.BacklogError) as caught:
            backlog.build_progress_lines('- 25:00 w toku: X\n- 10:00 zrobione: S1\n', RUN, 'APP-12')
        self.assertIn('line 1', str(caught.exception))

    def test_run_line_time_counts_for_midnight(self):
        self.assertEqual(self.rows('RUN=2026-12-19T23:50:00+01:00\n- 00:10 zrobione: S1\n', run='plain-run'),
                         ['- 2026-12-20 00:10 APP-12 [plain-run#2] zrobione: S1'])

    def test_after_midnight_without_run_line_uses_the_run_id_day(self):
        self.assertEqual(self.rows('- 00:10 zrobione: S1\n- 00:05 zrobione: S2\n'),
                         [f'- 2026-12-19 00:10 APP-12 [{RUN}#1] zrobione: S1', f'- 2026-12-20 00:05 APP-12 [{RUN}#2] zrobione: S2'])

    def test_a_later_run_line_sets_the_day_of_the_entries_after_it(self):
        text = 'RUN=2026-12-19T09:00:00+01:00\n- 10:00 zrobione: A\nRUN=2026-12-21T08:00:00+01:00\n- 08:30 zrobione: B\n'
        self.assertEqual(self.rows(text, run='plain-run'), ['- 2026-12-19 10:00 APP-12 [plain-run#2] zrobione: A',
                                                            '- 2026-12-21 08:30 APP-12 [plain-run#4] zrobione: B'])

    def test_payload_takes_the_line_end_of_the_last_line(self):
        rows = [{'row': 'r'}]
        self.assertEqual(backlog._payload(b'a\r\nb\n', rows), b'r\n')
        self.assertEqual(backlog._payload(b'a\nb\r\n', rows), b'r\r\n')
        self.assertEqual(backlog._payload(b'\r\n', rows), b'r\r\n')
        self.assertEqual(backlog._payload(None, rows), b'r\n')


class WriteTests(ProgressFixture):
    def test_pass_creates_the_file_and_is_idempotent(self):
        first = self.progress('--key', 'APP-12')
        self.assertEqual((first['status'], first['appended'], first['skipped'], first['created'], first['key_source']),
                         ('PASS', 3, 0, True, '--key'))
        self.assertEqual(first['file'], PROGRESS)
        content = self.target().read_text(encoding='utf-8')
        self.assertEqual(content.splitlines(), first['added'])
        second = self.progress('--key', 'APP-12')
        self.assertEqual((second['status'], second['appended'], second['skipped']), ('NOT_RUN', 0, 3))
        self.assertEqual(self.target().read_text(encoding='utf-8'), content)

    def test_deleted_row_comes_back(self):
        self.progress('--key', 'APP-12')
        lines = self.target().read_text(encoding='utf-8').splitlines()
        self.target().write_text('\n'.join([lines[0], lines[2]]) + '\n', encoding='utf-8')
        again = self.progress('--key', 'APP-12')
        self.assertEqual((again['appended'], again['skipped']), (1, 2))
        self.assertEqual(self.target().read_text(encoding='utf-8').splitlines()[-1], lines[1])

    def test_prefix_stays_byte_for_byte_and_missing_newline_is_added(self):
        prefix = '\ufeff# Progress\r\n- manual note without a newline'.encode('utf-8')
        self.target().write_bytes(prefix)
        data = self.progress('--key', 'APP-12')
        self.assertEqual((data['status'], data['created']), ('PASS', False))
        raw = self.target().read_bytes()
        self.assertTrue(raw.startswith(prefix + b'\r\n- 2026-12-19 09:40 APP-12 '), raw)   # CRLF file: the same line end
        self.assertEqual(raw.count(b'\n'), raw.count(b'\r\n'))   # every line end is CRLF
        self.assertTrue(raw.endswith(b'\r\n'))

    def test_prefix_of_a_file_with_newline_unchanged(self):
        prefix = b'# Progress\n- one\n'
        self.target().write_bytes(prefix)
        self.progress('--key', 'APP-12')
        self.assertTrue(self.target().read_bytes().startswith(prefix + b'- 2026-12-19 09:40'))

    def test_dry_run_writes_nothing_and_reports(self):
        data = self.progress('--key', 'APP-12', '--dry-run')
        self.assertEqual((data['status'], data['dry_run'], data['appended'], data['created']), ('PASS', True, 3, True))
        self.assertFalse(self.target().exists())
        self.assertFalse((self.root / '.skillsync' / 'locks').exists())

    def test_not_run_when_the_log_has_no_done_or_wait_segment(self):
        self.log('RUN=2026-12-19T09:00:00+01:00\n- 09:10 w toku: S1; eta: 10 min\n')
        data = self.progress('--key', 'APP-12')
        self.assertEqual((data['status'], data['appended']), ('NOT_RUN', 0))
        self.assertFalse(self.target().exists())

    def test_key_from_the_ticket_line_of_the_plan(self):
        self.write('docs/plans/2026-12-19-demo.md',
                   f'# Plan\n\nStatus: in_progress\nPrzebieg: {RUN}\nTicket: APP-12 (link: https://example.test/APP-12)\n')
        data = self.progress()
        self.assertEqual((data['status'], data['key'], data['key_source']), ('PASS', 'APP-12', 'plan'))
        self.assertIn(' APP-12 [', data['added'][0])

    def plan(self, *lines, eol='\n'):
        self.write('docs/plans/2026-12-19-demo.md', eol.join(['# Plan', '', 'Status: in_progress', f'Przebieg: {RUN}', *lines, '']))

    def test_key_from_the_backlog_line_with_spaces_in_the_path(self):
        self.plan('Backlog: APP-12 (file: docs/my backlog.md)')
        data = self.progress()
        self.assertEqual((data['status'], data['key'], data['key_source']), ('PASS', 'APP-12', 'plan'))

    def test_backlog_line_wins_over_the_ticket_line(self):
        self.plan('Ticket: OTHER-1 (link: https://example.test/OTHER-1)', 'Backlog: APP-12 (file: docs/backlog.md)')
        self.assertEqual(self.progress('--dry-run')['key'], 'APP-12')

    def test_backlog_line_of_a_crlf_plan(self):
        self.plan('Backlog: APP-12 (file: docs/my backlog.md)', eol='\r\n')
        data = self.progress()
        self.assertEqual((data['status'], data['key'], data['key_source']), ('PASS', 'APP-12', 'plan'))

    def test_backlog_line_wins_over_the_ticket_line_in_a_crlf_plan(self):
        self.plan('Ticket: OTHER-1 (link: https://example.test/OTHER-1)', 'Backlog: APP-12 (file: docs/backlog.md)', eol='\r\n')
        self.assertEqual(self.progress('--dry-run')['key'], 'APP-12')

    def test_backlog_line_in_a_code_block_does_not_count(self):
        self.plan('```', 'Backlog: OTHER-1 (file: docs/x.md)', '```', 'Backlog: APP-12 (file: docs/backlog.md)')
        self.assertEqual(self.progress('--dry-run')['key'], 'APP-12')

    def test_bad_key_of_the_backlog_line_is_blocked(self):
        self.plan('Backlog: app-12 (file: docs/backlog.md)')
        data = self.progress(code=2)
        self.assertIn('Backlog: or Ticket: line', data['reason'])
        self.assertFalse(self.target().exists())

    def test_secret_is_masked_in_the_file(self):
        self.log(f'RUN=2026-12-19T09:00:00+01:00\n- 09:10 zrobione: token {SECRET} and more\n')
        self.progress('--key', 'APP-12')
        self.assertNotIn(SECRET, self.target().read_text(encoding='utf-8'))

    def test_backlog_item_text_does_not_reach_the_file(self):
        self.progress('--key', 'APP-12')
        self.assertNotIn('Add the export', self.target().read_text(encoding='utf-8'))

    def test_text_output(self):
        result = self.progress('--key', 'APP-12', json_out=False)
        self.assertTrue(result.stdout.startswith('PASS: appended 3 row(s) of APP-12 to docs/backlog.progress.md'), result.stdout)
        again = self.progress('--key', 'APP-12', json_out=False)
        self.assertTrue(again.stdout.startswith('NOT_RUN: nothing new'), again.stdout)


class BlockedTests(ProgressFixture):
    def blocked(self, *args, run=RUN, expect=None):
        data = self.progress(*args, code=2, run=run)
        self.assertEqual(data['status'], 'BLOCKED')
        if expect:
            self.assertIn(expect, data['reason'])
        self.assertFalse(self.target().exists())
        return data

    def test_no_backlog_key(self):
        del self.manifest['workflow']['backlog']
        self.save()
        self.blocked('--key', 'APP-12', expect='workflow.backlog is not set')

    def test_bad_manifest_key(self):
        self.manifest['workflow']['backlog'] = {'file': 'docs/x.txt'}
        self.save()
        self.blocked('--key', 'APP-12', expect='workflow.backlog.file')

    def test_bad_key_is_cleaned_in_the_result(self):
        data = self.blocked('--key', 'low-9\x07', expect='KEY must look like')
        self.assertNotIn('\x07', json.dumps(data))

    def test_bad_run(self):
        self.blocked('--key', 'APP-12', run='../x', expect='--run')

    def test_missing_run_log(self):
        self.blocked('--key', 'APP-12', run='2026-12-19-other', expect='no checkpoints.md')

    def test_no_key_and_no_plan(self):
        self.blocked(expect='no --key')

    def test_plan_without_ticket(self):
        self.write('docs/plans/2026-12-19-demo.md', f'# Plan\n\nStatus: in_progress\nPrzebieg: {RUN}\n')
        self.blocked(expect='no line `Backlog: KEY (file: PATH)` or `Ticket: KEY (link: URL)`')

    def test_ticket_line_without_link_names_the_expected_shape(self):
        self.write('docs/plans/2026-12-19-demo.md', f'# Plan\n\nStatus: in_progress\nPrzebieg: {RUN}\nTicket: APP-12\n')
        self.blocked(expect='`Backlog: KEY (file: PATH)` or `Ticket: KEY (link: URL)`')

    def test_bad_run_is_cleaned_in_the_result(self):
        data = self.blocked('--key', 'APP-12', run='x\u202ey\x1b', expect='--run')
        self.assertNotIn('\u202e', json.dumps(data, ensure_ascii=False))
        self.assertNotIn('\x1b', json.dumps(data, ensure_ascii=False))

    def test_bad_key_bidi_is_cleaned_in_the_result(self):
        data = self.blocked('--key', 'APP\u202e-12', expect='KEY must look like')
        self.assertNotIn('\u202e', json.dumps(data, ensure_ascii=False))

    def test_dry_run_says_what_the_write_says_about_the_size(self):
        self.target().write_bytes(b'x' * (backlog.FILE_LIMIT - 20) + b'\n')
        dry = self.progress('--key', 'APP-12', '--dry-run', code=2)
        self.assertIn('1 MiB', dry['reason'])
        write = self.progress('--key', 'APP-12', code=2)
        self.assertEqual(write['reason'], dry['reason'])
        self.assertEqual(self.target().stat().st_size, backlog.FILE_LIMIT - 19)

    def test_missing_directory_is_not_created(self):
        self.manifest['workflow']['backlog'] = {'file': FILE, 'progress': 'notes/progress.md'}
        self.save()
        self.blocked('--key', 'APP-12', expect='directory of the progress file')
        self.assertFalse((self.root / 'notes').exists())
        self.blocked('--key', 'APP-12', '--dry-run', expect='directory of the progress file')

    def test_progress_link_is_blocked(self):
        real = self.root / 'docs' / 'real.md'
        real.write_text('x\n', encoding='utf-8')
        try:
            os.symlink(real, self.target())
        except (OSError, NotImplementedError):
            self.skipTest('no symbolic links')
        data = self.progress('--key', 'APP-12', code=2)
        self.assertEqual(data['status'], 'BLOCKED')
        self.assertEqual(real.read_text(encoding='utf-8'), 'x\n')

    def test_time_out_of_range_is_blocked(self):
        self.log('RUN=2026-12-19T09:00:00+01:00\n- 25:10 zrobione: S1\n')
        self.blocked('--key', 'APP-12', expect='no clock time')

    def test_text_blocked_is_one_line_error(self):
        result = self.progress('--key', 'low-9', json_out=False, code=2)
        self.assertTrue(result.stderr.startswith('skillsync: KEY must look like'), result.stderr)

    def test_oversize_progress_is_blocked(self):
        self.target().write_bytes(b'x' * (backlog.FILE_LIMIT + 1))
        data = self.progress('--key', 'APP-12', code=2)
        self.assertIn('1 MiB', data['reason'])


class PlanStatusTests(ProgressFixture):
    """The `Backlog:` line of a plan (decision of 22.12 13:27): no `Ticket:`, so no false "waiting for the pull request"."""

    def text(self, line):
        return '\n'.join(['# Plan', '', 'Status: in_progress', f'Przebieg: {RUN}', line, '', '## Progress', '', '- [x] S1', '- [x] S2', ''])

    def test_backlog_plan_with_all_steps_checked_waits_for_closure_not_a_pull_request(self):
        from skillsync_workflow import status
        self.assertEqual(status.plan_text_needs_human('in_progress', self.text('Backlog: APP-12 (file: docs/backlog.md)')), ['closure'])
        self.assertEqual(status.plan_text_needs_human('in_progress', self.text('Ticket: APP-12 (link: https://example.test/APP-12)')),
                         ['pull_request'])   # the contrast: the tracker line still waits for the PR

    def test_doctor_does_not_ask_for_a_pr_line(self):
        from skillsync_workflow import quality
        self.write('docs/plans/2026-12-19-demo.md', self.text('Backlog: APP-12 (file: docs/backlog.md)'))
        found = quality.plan_closure_findings(self.root)
        self.assertTrue(any('still in_progress' in reason for _path, reason in found), found)
        self.assertFalse(any('PR:' in reason or 'pull request' in reason for _path, reason in found), found)


class HookTests(ProgressFixture):
    def test_change_in_the_middle_retries_once_then_blocks(self):
        from skillsync_workflow.backlog import append_progress
        manifest = self.manifest
        calls = []

        def touch():
            calls.append(1)
            with self.target().open('a', encoding='utf-8') as handle:
                handle.write(f'- manual {len(calls)}\n')

        self.target().write_text('# P\n', encoding='utf-8')
        with mock.patch.object(backlog, '_between_read_and_write', touch):
            with self.assertRaises(backlog.BacklogError):
                append_progress(self.root, manifest, RUN, 'APP-12')
        self.assertEqual(len(calls), 2)
        self.assertNotIn('APP-12', self.target().read_text(encoding='utf-8'))

    def test_one_change_is_retried_and_written(self):
        from skillsync_workflow.backlog import append_progress
        calls = []

        def touch():
            calls.append(1)
            if len(calls) == 1:
                with self.target().open('a', encoding='utf-8') as handle:
                    handle.write('- manual\n')

        self.target().write_text('# P\n', encoding='utf-8')
        with mock.patch.object(backlog, '_between_read_and_write', touch):
            result = append_progress(self.root, self.manifest, RUN, 'APP-12')
        self.assertEqual(result['status'], 'PASS')
        self.assertTrue(self.target().read_text(encoding='utf-8').startswith('# P\n- manual\n- 2026-12-19'))

    def test_disk_error_is_named_not_called_a_lock_problem(self):
        from skillsync_workflow.backlog import append_progress
        with mock.patch('skillsync_workflow.common.append_line', side_effect=OSError(28, 'no space')):
            with self.assertRaises(backlog.BacklogError) as caught:
                append_progress(self.root, self.manifest, RUN, 'APP-12')
        self.assertIn('disk error', str(caught.exception))
        self.assertNotIn('lock', str(caught.exception))

    def test_failed_close_after_the_write_is_a_pass(self):
        from skillsync_workflow.backlog import append_progress
        real_close, real_open = os.close, backlog._open_for_append
        opened, closed = [], []

        def open_for_append(*args, **kwargs):
            opened.append(real_open(*args, **kwargs))
            return opened[-1]

        def close(descriptor):   # only the descriptor of the progress file fails to close
            real_close(descriptor)
            if descriptor in opened:   # once: the number can be used again by a later file
                opened.remove(descriptor)
                closed.append(descriptor)
                raise OSError(5, 'close failed')

        with mock.patch.object(backlog, '_open_for_append', open_for_append), mock.patch.object(backlog.os, 'close', close):
            result = append_progress(self.root, self.manifest, RUN, 'APP-12')
        self.assertEqual((result['status'], result['appended']), ('PASS', 3))
        self.assertTrue(closed)
        self.assertEqual(self.target().read_text(encoding='utf-8').splitlines(), result['added'])

    def test_failed_release_of_the_lock_after_the_write_is_a_pass(self):
        from skillsync_workflow import locks
        from skillsync_workflow.backlog import append_progress
        real_exit = locks.FileLock.__exit__

        def exit_then_fail(lock, *info):
            real_exit(lock, *info)
            raise OSError(5, 'unlock failed')

        with mock.patch.object(locks.FileLock, '__exit__', exit_then_fail):
            result = append_progress(self.root, self.manifest, RUN, 'APP-12')
        self.assertEqual((result['status'], result['appended']), ('PASS', 3))
        self.assertEqual(self.target().read_text(encoding='utf-8').splitlines(), result['added'])

    def test_failed_release_of_the_lock_before_any_write_is_blocked(self):
        from skillsync_workflow import locks
        from skillsync_workflow.backlog import append_progress
        real_exit = locks.FileLock.__exit__

        def exit_then_fail(lock, *info):
            real_exit(lock, *info)
            raise OSError(5, 'unlock failed')

        with mock.patch.object(backlog, '_write_rows', side_effect=OSError(5, 'read failed')), \
                mock.patch.object(locks.FileLock, '__exit__', exit_then_fail):
            with self.assertRaises(backlog.BacklogError) as caught:
                append_progress(self.root, self.manifest, RUN, 'APP-12')
        self.assertIn('nothing was written', str(caught.exception))
        self.assertFalse(self.target().exists())

    def test_file_system_without_locks_is_named(self):
        from skillsync_workflow import locks
        from skillsync_workflow.backlog import append_progress
        with mock.patch.object(locks.FileLock, '__enter__', side_effect=locks.LockUnavailable()):
            with self.assertRaises(backlog.BacklogError) as caught:
                append_progress(self.root, self.manifest, RUN, 'APP-12')
        self.assertIn('no file locks', str(caught.exception))
        self.assertFalse(self.target().exists())


if __name__ == '__main__':
    unittest.main()
