"""`checkpoint --note` (the line it appends to `checkpoints.md`, what it carries over, the hint without it) and the quoted blocks of the
log in the parser of the status page (`~~~`, a block that is never closed hides nothing)."""
from __future__ import annotations

import argparse
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sys
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
from layers_helpers import needs_os_symlinks  # noqa: E402
from test_skillsync_workflow import WorkflowFixture  # noqa: E402
from tmp_paths import descend  # noqa: E402
from skillsync_workflow import common, plan_fresh, runs  # noqa: E402
from skillsync_workflow.dashboard import core as dashboard

RUN = '2026-01-10-demo'
LOG = f'.skillsync/runs/{RUN}/checkpoints.md'
RECORDS = f'.skillsync/runs/{RUN}.json'
EVIDENCE = '.skillsync/evidence/result.log'
LINE = re.compile(r'- [0-2][0-9]:[0-5][0-9] ')
STEPS = '- [x] S1 one\n- [x] S2 two\n- [ ] S3 three\n- [ ] S4 four\n'


class NoteFixture(WorkflowFixture):
    def setUp(self):
        super().setUp()
        self.write('tracked.txt', 'baseline')
        self.init_git()
        self.write(EVIDENCE, 'Ran 1 test\nOK\n')

    @property
    def log(self):
        return descend(self.root, LOG)

    def args(self, *extra, status='PASS', step='S3'):
        evidence = ('--evidence', EVIDENCE) if status == 'PASS' and '--evidence' not in extra else ()
        return ('--run-id', RUN, '--step', step, '--status', status, '--next', 'n', *evidence, *extra)

    def checkpoint(self, *extra, **options):
        result = self.cli('checkpoint', *self.args(*extra, **options))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn('Traceback', result.stderr)
        return result

    def refused(self, *extra, **options):
        result = self.cli('checkpoint', *self.args(*extra, **options))
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertNotIn('Traceback', result.stderr)
        self.assertFalse(descend(self.root, RECORDS).exists())
        return result.stdout + result.stderr

    def previous(self, text, age=0):
        path = self.write(LOG, text)
        if age:
            stamp = time.time() - age
            os.utime(path, (stamp, stamp))
        return path

    def entries(self):
        return dashboard.parse_checkpoints(dashboard.read_masked(self.log))[1]

    def newest(self):
        return self.entries()[-1]['text']

    def record(self):
        return json.loads(descend(self.root, RECORDS).read_text(encoding='utf-8'))['checkpoints'][-1]

    def command(self, *extra, **options):
        """`checkpoint` in this process, for a patched function: `(call, stderr)`."""
        parser = argparse.ArgumentParser()
        runs.register(parser.add_subparsers())
        args = parser.parse_args(['checkpoint', str(self.root), *self.args(*extra, **options)])
        out, err = io.StringIO(), io.StringIO()

        def call():
            with redirect_stdout(out), redirect_stderr(err):
                return args.func(args)
        return call, err

    def link_directory(self, target, link):
        """A directory symlink; a junction on Windows."""
        link.parent.mkdir(parents=True, exist_ok=True)
        if os.name == 'nt':
            import _winapi
            _winapi.CreateJunction(str(target), str(link))
            self.addCleanup(os.rmdir, link)
        else:
            os.symlink(target, link, target_is_directory=True)

    def plan(self):
        path = self.write(f'docs/plans/{RUN}.md', f'# Plan\n\nStatus: in_progress\nPrzebieg: {RUN}\n\n## Progress\n\n{STEPS}')
        stamp = time.time() - 600
        os.utime(path, (stamp, stamp))

    def states(self):
        report = dashboard.build_status(self.root, manifest={})
        return {step['id']: step['state'] for phase in report['progress']['phases'] for step in phase['steps']}


class AppendedLine(NoteFixture):
    def test_a_new_file_starts_with_the_run_line_and_the_parser_reads_the_note(self):
        result = self.checkpoint('--note', 'w toku: S4')
        data = self.log.read_bytes()
        lines = data.decode('utf-8').split('\n')
        self.assertEqual((len(lines), lines[2]), (3, ''))
        self.assertTrue(lines[0].startswith('RUN='))
        self.assertIsNotNone(datetime.fromisoformat(lines[0][4:]).tzinfo)
        self.assertRegex(lines[1], LINE)
        self.assertNotIn(b'\r', data)
        self.assertEqual(self.newest(), 'w toku: S4')
        self.assertEqual(dashboard.unread_checkpoint_lines(data.decode('utf-8')), [])
        self.assertEqual(result.stderr, '')

    def test_the_answer_on_stdout_has_the_same_keys_as_without_a_note(self):
        plain = json.loads(self.checkpoint(step='S1').stdout)
        noted = json.loads(self.checkpoint('--note', 'x', step='S2').stdout)
        self.assertEqual(sorted(plain), sorted(noted))
        self.assertEqual(sorted(plain['record']), sorted(noted['record']))

    def test_a_missing_final_line_end_is_completed_and_the_old_bytes_stay(self):
        before = self.previous('- 09:00 first')
        self.checkpoint('--note', 'second')
        self.assertTrue(before.read_bytes().startswith(b'- 09:00 first\n- '))
        self.assertEqual([item['text'] for item in self.entries()], ['first', 'second'])
        self.assertNotIn('RUN=', before.read_text(encoding='utf-8'))

    def test_windows_line_ends_are_kept(self):
        self.previous('- 09:00 first\r\n')
        self.checkpoint('--note', 'second')
        data = self.log.read_bytes()
        self.assertEqual(data.count(b'\r\n'), 2)
        self.assertEqual(data.count(b'\n'), 2)

    def test_line_ends_of_the_note_become_spaces(self):
        self.checkpoint('--note', 'one\r\ntwo\nthree\rfour')
        self.assertEqual(self.newest(), 'one two three four')
        self.assertEqual(len(self.entries()), 1)

    def test_secrets_of_the_whole_note_are_masked(self):
        secret = ''.join(('Zq9Xw3', 'Lm7Rt2', 'Vb5Nc8', 'Kd'))   # assembled at run time: no literal token for the secret scanners
        word = ''.join(('hunt', 'er2x'))
        with mock.patch.dict(os.environ, {'SOME_API_TOKEN': secret}):
            self.checkpoint('--note', f'wynik {secret}; password={word}')
        text = self.log.read_text(encoding='utf-8')
        self.assertNotIn(secret, text)
        self.assertNotIn(word, text)

    def test_an_empty_note_and_a_note_over_the_limit_write_nothing(self):
        for label, note in (('empty', ''), ('blank', '  \r\n '), ('separators', ' ; ; '), ('long', 'x' * 2001)):
            with self.subTest(label):
                self.assertIn('--note', self.refused('--note', note))
                self.assertFalse(self.log.exists())

    def test_a_note_at_the_limit_is_written(self):
        self.checkpoint('--note', 'x' * 2000)
        self.assertEqual(self.newest(), 'x' * 2000)

    def test_every_other_check_comes_before_the_line(self):
        for label, extra, options in (('attempt', ('--attempt', '0'), {}), ('currency', ('--cost-unit', 'usd'), {}),
                                      ('evidence', (), {'status': 'PASS', 'step': 'S3 x'}),
                                      ('final', ('--final',), {'status': 'FAIL'})):
            with self.subTest(label):
                self.refused('--note', 'x', *extra, **options)
                self.assertFalse(self.log.exists())

    def test_an_unbalanced_bracket_warns_and_the_line_is_written(self):
        result = self.checkpoint('--note', 'w toku: S4 (open')
        self.assertIn('skillsync: warning:', result.stderr)
        self.assertIn('bracket', result.stderr)
        self.assertEqual(self.newest(), 'w toku: S4 (open')

    def test_a_utf16_log_is_left_alone(self):
        data = '- 09:00 first\n'.encode('utf-16')
        descend(self.root, f'.skillsync/runs/{RUN}').mkdir(parents=True)
        self.log.write_bytes(data)
        result = self.checkpoint('--note', 'second')
        self.assertEqual(self.log.read_bytes(), data)
        self.assertIn('UTF-16', result.stderr)
        self.assertEqual(self.record()['step'], 'S3')

    def test_a_log_that_is_a_directory_writes_nothing(self):
        self.log.mkdir(parents=True)
        self.assertIn('--note', self.refused('--note', 'x'))

    def test_a_run_directory_that_is_a_file_writes_nothing(self):
        self.write(f'.skillsync/runs/{RUN}', 'not a directory')
        self.assertIn('--note', self.refused('--note', 'x'))

    @needs_os_symlinks
    def test_a_linked_log_writes_nothing(self):
        target = self.write('elsewhere.md', 'outside\n')
        descend(self.root, f'.skillsync/runs/{RUN}').mkdir(parents=True)
        os.symlink(target, self.log)
        self.assertIn('--note', self.refused('--note', 'x'))
        self.assertEqual(target.read_text(encoding='utf-8'), 'outside\n')

    @needs_os_symlinks
    def test_a_linked_run_directory_writes_nothing(self):
        target = self.base / 'outside'
        target.mkdir()
        descend(self.root, '.skillsync/runs').mkdir(parents=True, exist_ok=True)
        os.symlink(target, descend(self.root, f'.skillsync/runs/{RUN}'), target_is_directory=True)
        self.assertIn('--note', self.refused('--note', 'x'))
        self.assertEqual(list(target.iterdir()), [])

    def test_a_failed_write_of_the_line_keeps_the_record_and_warns(self):
        before = self.previous('- 09:00 first\n')

        def partial(fd, data):
            os.write(fd, data[:4])
            raise OSError('disk full')
        call, err = self.command('--note', 'x', status='FAIL')
        with mock.patch.object(common, 'write_all', side_effect=partial):
            self.assertEqual(call(), 0)
        self.assertIn('the note was not written', err.getvalue())
        self.assertEqual(self.record()['status'], 'FAIL')
        self.assertEqual(before.read_bytes().replace(b'\r\n', b'\n'), b'- 09:00 first\n')   # the part is cut off again

    def test_a_failed_write_of_the_record_says_that_the_line_is_there(self):
        call, err = self.command('--note', 'x', status='FAIL')
        with mock.patch.object(runs, '_write', side_effect=OSError('disk full')), self.assertRaises(OSError):
            call()
        self.assertIn('the line was appended', err.getvalue())
        self.assertIn('record was not saved', err.getvalue())
        self.assertEqual(self.newest(), 'x')
        self.assertFalse(descend(self.root, RECORDS).exists())

    def test_a_failed_write_of_the_record_without_a_note_says_nothing_about_a_line(self):
        call, err = self.command(status='FAIL')
        with mock.patch.object(runs, '_write', side_effect=OSError('disk full')), self.assertRaises(OSError):
            call()
        self.assertNotIn('appended', err.getvalue())

    def test_the_limits_of_the_record_file_come_before_the_line(self):
        for name, message in (('MAX_RECORDS', 'Checkpoint limit'), ('MAX_METADATA', 'Metadata limit')):
            with self.subTest(name):
                call, _err = self.command('--note', 'x', status='FAIL')
                with mock.patch.object(runs, name, 0), self.assertRaisesRegex(ValueError, message):
                    call()
                self.assertFalse(self.log.exists())

    def test_a_log_longer_than_the_page_reads_gets_the_line_and_carries_nothing(self):
        head = '- 09:00 w toku: S4\n' + '# filler\n' * (dashboard.MAX_DOC_BYTES // 9 + 1)
        self.previous(head)
        result = self.checkpoint('--note', 'second')
        self.assertIn('longer than the Cockpit reads', result.stderr)
        last = self.log.read_text(encoding='utf-8').splitlines()[-1]
        self.assertRegex(last, LINE)
        self.assertTrue(last.endswith(' second'), last)

    def test_a_secret_of_the_previous_line_is_not_copied(self):
        secret = ''.join(('Zq9Xw3', 'Lm7Rt2', 'Vb5Nc8', 'Kd'))
        split = secret[:9] + '\x00' + secret[9:]
        with mock.patch.dict(os.environ, {'SOME_API_TOKEN': secret}):
            for value in (secret, split):
                with self.subTest(split=value != secret):
                    self.previous(f'- 09:00 w toku: S4 ({value}); czeka: klucz {value}\n')
                    self.checkpoint('--note', 'x')
                    last = self.log.read_text(encoding='utf-8').splitlines()[-1]
                    self.assertIn('czeka: klucz', last)
                    self.assertNotIn(secret, last.replace('\x00', ''))

    def test_a_nul_in_the_note_does_not_split_a_secret_past_the_masking(self):
        secret = ''.join(('Zq9Xw3', 'Lm7Rt2', 'Vb5Nc8', 'Kd'))
        with mock.patch.dict(os.environ, {'SOME_API_TOKEN': secret}):
            found = runs._note_text(f'wynik {secret[:9]}\x00{secret[9:]} koniec')
        self.assertNotIn(secret, found)
        self.assertNotIn('\x00', found)
        self.assertTrue(found.startswith('wynik ') and found.endswith(' koniec'), found)

    def test_a_junction_or_link_in_place_of_the_log_writes_nothing(self):
        outside = self.base / 'outside'
        outside.mkdir()
        self.link_directory(outside, self.log)
        self.assertIn('--note', self.refused('--note', 'x'))
        self.assertEqual(list(outside.iterdir()), [])

    def test_a_junction_or_link_as_the_run_directory_writes_nothing_and_the_hint_names_it(self):
        outside = self.base / 'outside'
        outside.mkdir()
        self.link_directory(outside, descend(self.root, f'.skillsync/runs/{RUN}'))
        self.assertIn('--note', self.refused('--note', 'x'))
        self.assertEqual(list(outside.iterdir()), [])
        self.assertIn('the run directory is a link', self.checkpoint().stderr)

    def test_evidence_that_is_the_log_has_the_hash_of_the_file_with_the_new_line(self):
        self.previous('- 09:00 first\n')
        self.checkpoint('--evidence', LOG, '--note', 'second')
        self.assertEqual(self.record()['evidence'], [{'path': LOG, 'sha256': hashlib.sha256(self.log.read_bytes()).hexdigest()}])
        self.assertEqual(self.report('resume', '--run-id', RUN)['status'], 'PASS')


class RecordIsNewerThanTheLine(NoteFixture):
    def assert_newer(self):
        moment = datetime.fromisoformat(self.record()['recorded_at']).timestamp()
        self.assertGreater(moment, self.log.stat().st_mtime)

    def test_a_pass_takes_the_step_of_the_note_off_in_progress(self):
        self.plan()
        self.checkpoint('--note', 'w toku: S3')
        self.assert_newer()
        self.assertEqual(self.states(), {'S1': 'done', 'S2': 'done', 'S3': 'reported', 'S4': 'active'})

    def test_a_failure_withdraws_the_reported_mark_of_the_note(self):
        self.plan()
        self.checkpoint('--note', 'zrobione: S3; w toku: S4', status='FAIL')
        self.assert_newer()
        self.assertEqual(self.states()['S3'], 'planned')

    def test_the_command_moves_the_record_past_a_file_time_ahead_of_the_clock(self):
        real = plan_fresh.append_note

        def ahead(path, *rest):
            found = real(path, *rest)
            stamp = time.time() + 0.8
            os.utime(path, (stamp, stamp))
            return found
        call, _err = self.command('--note', 'x', status='FAIL')
        with mock.patch.object(plan_fresh, 'append_note', side_effect=ahead):
            self.assertEqual(call(), 0)
        self.assert_newer()

    def test_a_coarse_file_clock_does_not_tie_with_the_record(self):
        self.previous('- 09:00 first\n')
        now = datetime.fromisoformat('2026-01-11T10:00:00+00:00')
        for ahead, moved in ((0.0, True), (0.5, True), (-0.5, False), (3600, False)):
            with self.subTest(ahead=ahead):
                os.utime(self.log, (now.timestamp() + ahead, now.timestamp() + ahead))
                found = runs._after_note(now, self.log)
                self.assertEqual(found > now, moved)
                if moved:
                    self.assertGreater(found.timestamp(), self.log.stat().st_mtime)


PREVIOUS = 'w toku: S3, S4; czeka: CP (kto: akceptujący); eta: bieg do 10:00; trwa: tests; zrobione: S1 abc1234'


class CarriedSegments(unittest.TestCase):
    def test_the_four_segments_are_carried_and_done_is_not(self):
        self.assertEqual(dashboard.carried_segments(PREVIOUS, 'opis'),
                         ['w toku: S3, S4', 'czeka: CP (kto: akceptujący)', 'eta: bieg do 10:00', 'trwa: tests'])

    def test_a_segment_of_the_note_replaces_the_carried_one(self):
        for note, kept in (('w toku: S4', ['czeka', 'eta', 'trwa']), ('czeka: -', ['w toku', 'eta', 'trwa']),
                           ('x; eta: -', ['w toku', 'czeka', 'trwa']), ('trwa: review', ['w toku', 'czeka', 'eta']),
                           ('in progress: S4; waiting: GO', ['eta', 'trwa'])):
            with self.subTest(note):
                self.assertEqual([item.split(':')[0] for item in dashboard.carried_segments(PREVIOUS, note)], kept)

    def test_nothing_values_are_not_carried(self):
        for previous in ('w toku: nic; czeka: nic; eta: -; trwa: brak', 'w toku: brak.; czeka: —; eta: –; trwa: -', 'opis', ''):
            with self.subTest(previous):
                self.assertEqual(dashboard.carried_segments(previous, 'x', 'S3'), [])

    def test_in_progress_goes_on_only_with_step_ids_or_as_a_dash(self):
        self.assertEqual(dashboard.carried_segments('w toku: -', 'x', 'S3'), ['w toku: -'])
        for previous in ('push w toku od rana', 'w toku: testy', 'review w toku', 'w toku: (S3)'):
            with self.subTest(previous):
                self.assertEqual(dashboard.carried_segments(previous, 'x'), [])

    def test_an_unclosed_bracket_is_cut_and_does_not_grow(self):
        previous = 'w toku: S3, S4 (open; czeka: CP [kto'
        carried = dashboard.carried_segments(previous, 'x')
        self.assertEqual(carried, ['w toku: S3, S4', 'czeka: CP'])
        for _round in range(3):
            self.assertEqual(dashboard.carried_segments('; '.join(['x', *carried]), 'x'), carried)

    def test_cutting_a_done_report_keeps_the_other_ids_and_the_addressee(self):
        for previous, expected in (
                ('w toku: S4 (zrobione: S3 abc1234), S5', ['w toku: S4, S5']),
                ('w toku: S4 zrobione S3 abc1234, S5 (opis)', ['w toku: S4, S5 (opis)']),
                ('w toku: S4, zrobione: S3 abc1234, S5', ['w toku: S4, S5']),
                ('czeka: CP (zrobione: S3 abc1234) (kto: akceptujący)', ['czeka: CP (kto: akceptujący)']),
                ('czeka: CP, zrobione S3 abc1234 (kto: akceptujący)', ['czeka: CP (kto: akceptujący)']),
                ('czeka: CP po zrobionej paczce (who: developer ann)', ['czeka: CP po (who: developer ann)']),
                ('trwa: review (done: S3 (abc1234)), tests', ['trwa: review, tests'])):
            with self.subTest(previous):
                found = dashboard.carried_segments(previous, 'x')
                self.assertEqual(found, expected)
                line = '; '.join(['x', *found])
                self.assertEqual(dashboard.ids_reported_done(line), [])

    def test_english_segments_keep_their_words(self):
        self.assertEqual(dashboard.carried_segments('in progress: S3; waiting: GO plan', 'x'), ['in progress: S3', 'waiting: GO plan'])

    def test_a_passed_step_leaves_the_list_by_its_exact_id_only(self):
        for value, step, expected in (('S3, S4', 'S3', 'w toku: S4'), ('F1, F1.2', 'F1', 'w toku: F1.2'),
                                      ('F1, F1.2', 'F1.2', 'w toku: F1'), ('F1', 'F1.2', 'w toku: F1'),
                                      ('F1.1 ‖ F1.2 (opis), F2 (a, b)', 'F1.1', 'w toku: F1.2 (opis), F2 (a, b)'),
                                      ('S3 (review; retry)', 'S3', 'w toku: -'), ('S3', 'S3', 'w toku: -')):
            with self.subTest(value=value, step=step):
                self.assertEqual(dashboard.carried_segments(f'w toku: {value}', 'x', step), [expected])

    def test_eta_stays_behind_only_when_the_passed_step_was_in_the_list(self):
        previous = 'w toku: S3, S4; eta: bieg do 10:00'
        self.assertEqual(dashboard.carried_segments(previous, 'x', 'S3'), ['w toku: S4'])
        self.assertEqual(dashboard.carried_segments(previous, 'w toku: S4', 'S3'), [])
        self.assertEqual(dashboard.carried_segments(previous, 'x', 'S2'), ['w toku: S3, S4', 'eta: bieg do 10:00'])
        self.assertEqual(dashboard.carried_segments('eta: bieg do 10:00', 'x', 'S3'), ['eta: bieg do 10:00'])

    def test_without_a_pass_the_list_stays(self):
        self.assertEqual(dashboard.carried_segments('w toku: S3', 'x'), ['w toku: S3'])

    def test_a_carried_segment_is_cut_before_done(self):
        for previous, expected in (('w toku: S4, zrobione: S3 abc1234', ['w toku: S4']),
                                   ('czeka: CP (zrobione: S3 abc1234)', ['czeka: CP']),
                                   ('czeka: CP, done: S3 abc1234', ['czeka: CP']),
                                   ('w toku: zrobione: S3 abc1234', [])):
            with self.subTest(previous):
                self.assertEqual(dashboard.carried_segments(previous, 'x'), expected)

    def test_in_progress_words_inside_a_waiting_segment_are_not_a_list(self):
        self.assertEqual(dashboard.carried_segments('czeka: aż bieg w toku się skończy', 'x'),
                         ['czeka: aż bieg w toku się skończy'])


class CarriedByTheCommand(NoteFixture):
    def test_only_the_last_entry_gives_segments(self):
        self.previous('- 09:00 w toku: S3\n- 09:10 opis\n')
        self.checkpoint('--note', 'x')
        self.assertEqual(self.newest(), 'x')

    def test_an_indented_continuation_belongs_to_the_last_entry(self):
        self.previous('- 09:00 w toku: S3;\n  czeka: GO\n')
        self.checkpoint('--note', 'x;', status='FAIL')
        self.assertEqual(self.newest(), 'x; w toku: S3; czeka: GO')

    def test_a_pass_of_the_current_step_leaves_a_dash(self):
        self.previous('- 09:00 w toku: S3; eta: bieg do 10:00\n')
        self.checkpoint('--note', 'x')
        self.assertEqual(self.newest(), 'x; w toku: -')
        self.assertEqual(dashboard.ids_in_progress(self.newest()), [])

    def series(self):
        """`(eta, [(steps, state is closed)])` of the log, by the readers of the status page."""
        start, entries = dashboard.parse_checkpoints(dashboard.read_masked(self.log))
        timing = dashboard.build_timing(start, entries, [], [])
        rows = dashboard.build_estimates(start, entries, 'in_progress', timing) or []
        return (dashboard.build_eta(start, entries, 'in_progress', timing),
                [(row['steps'], row['state'] != 'open') for row in rows])

    def test_a_passed_step_leaves_no_estimate_to_the_next_step(self):
        for note in ('zrobione: S3 abc1234; w toku: S4', 'x'):
            with self.subTest(note):
                self.previous('RUN=2026-01-10T09:00:00+01:00\n- 09:05 w toku: S3; eta: bieg do 10:00\n')
                self.checkpoint('--note', note)
                self.assertNotIn('eta:', self.newest())
                self.assertEqual(self.series(), (None, [(['S3'], True)]))

    def test_the_estimate_goes_on_when_the_list_does_not_lose_the_passed_step(self):
        for status, step in (('PASS', 'S2'), ('FAIL', 'S3'), ('NOT_RUN', 'S3'), ('BLOCKED', 'S3')):
            with self.subTest(status=status, step=step):
                self.previous('RUN=2026-01-10T09:00:00+01:00\n- 09:05 w toku: S3; eta: bieg do 10:00\n')
                self.checkpoint('--note', 'x', status=status, step=step)
                self.assertEqual(self.newest(), 'x; w toku: S3; eta: bieg do 10:00')
                eta, rows = self.series()
                self.assertEqual((eta['steps'], rows), (['S3'], [(['S3'], False)]))

    def test_a_cleared_wait_is_not_a_wait(self):
        self.previous('- 09:00 czeka: CP\n')
        self.checkpoint('--note', 'czeka: -')
        self.assertEqual(self.newest(), 'czeka: -')
        self.assertIsNone(dashboard.wait_marker(self.newest()))

    def test_carrying_alone_reports_no_step_as_done_but_unchecked(self):
        for previous in ('zrobione: S3 abc1234; w toku: S4', 'w toku: S4, zrobione: S3 abc1234', 'czeka: CP (zrobione: S3 abc1234)',
                         'w toku: S4 (zrobione: S3 abc1234), S2'):
            with self.subTest(previous):
                self.plan()
                self.previous(f'- 09:00 {previous}\n')
                before = {item['code'] for item in plan_fresh.analyze(self.root, allowed=0)['findings']}
                self.assertIn('step-reported-unchecked', before)
                self.checkpoint('--note', 'x', status='FAIL', step='S4')
                after = {item['code'] for item in plan_fresh.analyze(self.root, allowed=0)['findings']}
                self.assertNotIn('step-reported-unchecked', after)


class HintWithoutANote(NoteFixture):
    def hint(self, *extra, **options):
        result = self.checkpoint(*extra, **options)
        self.assertTrue(result.stderr.isascii(), result.stderr)
        self.assertEqual(len(result.stdout.splitlines()), len(json.dumps(json.loads(result.stdout), indent=2).splitlines()))
        return [line for line in result.stderr.splitlines() if line.startswith('skillsync: hint:')]

    def test_a_missing_log(self):
        found = self.hint()
        self.assertEqual(len(found), 1)
        self.assertIn('is missing', found[0])
        self.assertIn('the checkpoint record is saved, do not repeat the command', found[0])
        self.assertIn('create it by hand, first line `RUN=<date -Iseconds>`, then a line `- HH:MM ...`', found[0])
        self.assertIn('--note only together with a new step record', found[0])
        self.assertFalse(self.log.exists())

    def test_a_fresh_readable_log_gives_no_hint(self):
        for text in ('- 09:00 x\n', 'a line nobody reads\n- 09:00 x\n', 'RUN=2026-01-10T09:00:00+01:00\n'):
            with self.subTest(text):
                self.previous(text)
                self.assertEqual(self.hint(), [])

    def test_an_old_log(self):
        self.previous('- 09:00 x\n', age=31 * 60)
        found = self.hint()[0]
        self.assertIn('older than 30 minutes', found)
        self.assertIn('append a line `- HH:MM ...` to it by hand', found)
        self.assertNotIn('RUN=', found)

    def test_a_log_with_no_line_that_is_read(self):
        self.previous('a line nobody reads\n')
        self.assertIn('no line the Cockpit reads', self.hint()[0])

    def test_a_log_that_is_not_a_file(self):
        self.log.mkdir(parents=True)
        found = self.hint()[0]
        self.assertIn('is not readable', found)
        self.assertIn('make it a readable regular file', found)
        self.assertNotIn('append a line', found)

    def test_no_hint_with_the_final_record_or_with_a_note(self):
        self.assertEqual(self.hint('--final'), [])
        self.assertEqual(self.hint('--note', 'x'), [])

    def test_without_a_note_the_log_is_not_touched(self):
        before = self.previous('- 09:00 x', age=3600)
        stamp = before.stat().st_mtime_ns
        self.checkpoint()
        self.assertEqual((before.read_bytes(), before.stat().st_mtime_ns), (b'- 09:00 x', stamp))


def times(text):
    return [item['time'] for item in dashboard.parse_checkpoints(text)[1]]


class QuotedBlocks(unittest.TestCase):
    """A dated line (`2026-01-10 10:00 x`) is an entry outside a closed block only, so it shows what a block hides."""

    DATED = '2026-01-10 10:00 hidden or read'

    def read(self, *lines):
        return times('\n'.join(lines) + '\n')

    def test_a_closed_tilde_fence_quotes_like_a_backtick_fence(self):
        for mark in ('~~~', '```'):
            with self.subTest(mark):
                text = f'- 09:00 x\n{mark}text\n{self.DATED}\n10:05 bare\n{mark}\n'
                self.assertEqual(times(text), ['09:00'])
                self.assertEqual(dashboard.unread_checkpoint_lines(text), [])

    def test_a_fence_is_closed_only_by_its_own_mark_of_at_least_its_length_without_text(self):
        for opener, other in (('```', '~~~'), ('~~~', '```'), ('````', '```'), ('~~~~', '~~~'), ('```', '```bash'), ('~~~', '~~~ end')):
            with self.subTest(opener=opener, other=other):
                self.assertEqual(self.read(opener, 'log', other, self.DATED), ['10:00'])   # never closed: nothing hidden
                self.assertEqual(self.read(opener, other, self.DATED, opener + opener[0] + '  ', '- 11:00 after'), ['11:00'])

    def test_an_unclosed_fence_is_reported_and_hides_nothing(self):
        for mark in ('~~~', '```'):
            with self.subTest(mark):
                text = f'- 09:00 x\n{mark}\n{self.DATED}\n'
                self.assertEqual(times(text), ['09:00', '10:00'])
                self.assertEqual(dashboard.unread_checkpoint_lines(text), [2])

    def test_a_comment_cut_by_another_comment_or_a_fence_is_not_closed(self):
        for label, later in (('comment', ['<!-- note -->']), ('inline', ['text <!-- note -->']), ('fence', ['```', 'log', '```']),
                             ('tilde', ['~~~', 'log', '~~~']), ('reopened', ['<!--', '-->'])):
            with self.subTest(label):
                self.assertEqual(self.read('<!--', self.DATED, *later), ['10:00'])
        text = f'<!--\n{self.DATED}\n<!-- note -->\n'
        self.assertEqual(dashboard.unread_checkpoint_lines(text), [1])
        self.assertEqual(self.read('<!-- a <!-- b -->', self.DATED), ['10:00'])

    def test_closed_comments_stay_quoted(self):
        dated = self.DATED
        for lines in (['<!--', dated, '-->'], ['<!-- one line -->'], ['<!--', dated, 'end --> <!-- again -->'], ['<!-->']):
            with self.subTest(lines=lines):
                self.assertEqual(self.read('- 09:00 x', *lines), ['09:00'])

    def test_the_documented_shape_is_read_as_before_also_inside_blocks(self):
        text = ('RUN=2026-01-10T09:00:00+01:00\n- 09:10 w toku: S3\n  czeka: GO\n```\n- 09:20 in a block\n```\n~~~\n- 09:30 tilde\n~~~\n'
                '<!--\n- 09:40 comment\n-->\n- 09:50 last\n')
        self.assertEqual(dashboard.parse_checkpoints(text), ('2026-01-10T09:00:00+01:00', [
            {'time': '09:10', 'text': 'w toku: S3 czeka: GO'}, {'time': '09:20', 'text': 'in a block'}, {'time': '09:30', 'text': 'tilde'},
            {'time': '09:40', 'text': 'comment'}, {'time': '09:50', 'text': 'last'}]))
        self.assertEqual(dashboard.unread_checkpoint_lines(text), [])


if __name__ == '__main__':
    unittest.main()
