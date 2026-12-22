"""Dashboard data from the checkpoint records of a run (`.skillsync/runs/<run-id>.json`, `<run-id>.N.json`): progress, last activity,
the choice of the plan and the fields `run.unloggedSteps`, `run.unreadableLines`, `run.staleMinutes`."""
from __future__ import annotations

import builtins
from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
from layers_helpers import guard_real_state, home_env, needs_fifo, needs_os_symlinks  # noqa: E402
from tmp_paths import child  # noqa: E402
from skillsync_workflow import doctext, plan_docs, runs  # noqa: E402
from skillsync_workflow.dashboard import core as dashboard, http as dashboard_http

CLI = ROOT / 'skillsync'
SHAPES = ROOT / 'tests' / 'fixtures' / 'dashboard_progress'
RUN = '2026-01-10-demo'
NEW_FIELDS = ('unloggedSteps', 'unreadableLines', 'staleMinutes')
BASE = datetime(2026, 1, 11, 10, 0, tzinfo=timezone.utc)   # the time of `checkpoints.md` unless a test says otherwise
STEPS = '- [x] S1 one\n- [x] S2 two\n- [ ] S3 three\n- [ ] S4 four\n- [ ] S5 five\n'
PHASES = '### Faza 1: A\n- [ ] F1.1 one\n- [ ] F1.2 two\n### Faza 2: B\n- [ ] F2.1 three\n'


def at(minutes=0):
    """`recorded_at`: `minutes` after the time of `checkpoints.md`."""
    return (BASE + timedelta(minutes=minutes)).isoformat()


def record(step, status='PASS', when=None, **extra):
    return {'step': step, 'status': status, 'evidence': [{'path': 'docs/x.md', 'sha256': 'b' * 64}], 'next': 'next step',
            'fingerprint': {'head': None, 'digest': 'a' * 64}, 'recorded_at': when or at(), 'duration_seconds': None, 'cost': None,
            'cost_unit': 'USD', 'attempt': 1, 'cause': None, 'provenance': 'operator-recorded', **extra}


def moment(value):
    return datetime.fromisoformat(value)


class Project(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory(prefix='skillsync-progress-')
        self.addCleanup(holder.cleanup)
        self.base = Path(os.path.realpath(holder.name))
        guard_real_state(self)
        self.env = {**home_env(self.base), 'SKILLSYNC_CONFIG': str(self.base / 'machine-config.yaml')}
        patch = mock.patch.dict(os.environ, self.env)
        patch.start()
        self.addCleanup(patch.stop)
        self.root = child(self.base, 'demo')
        self.runs = self.root / '.skillsync' / 'runs'
        self.root.mkdir()

    def write(self, rel, text, when=BASE):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
        os.utime(path, (when.timestamp(), when.timestamp()))
        return path

    def plan(self, steps=STEPS, status='in_progress', run=RUN, name='2026-01-10-demo'):
        return self.write(f'docs/plans/{name}.md', f'# Plan: {name}\n\nStatus: {status}\nPrzebieg: {run}\n\n## Progress\n\n{steps}')

    def records(self, *rows, name=f'{RUN}.json', **extra):
        return self.write(f'.skillsync/runs/{name}', json.dumps({'schema_version': 1, 'checkpoints': list(rows), **extra}))

    def log(self, text, when=BASE, run=RUN):
        return self.write(f'.skillsync/runs/{run}/checkpoints.md', text, when)

    def status(self, **options):
        return dashboard.build_status(self.root, manifest={}, **options)

    def states(self, report):
        return {step['id']: step['state'] for phase in report['progress']['phases'] for step in phase['steps']}


class RecordsWithoutRunDirectory(Project):
    def test_a_passed_record_is_reported_and_the_percentage_stays_with_the_marks(self):
        self.plan()
        self.records(record('S1'), record('S3', when=at(5)))
        report = self.status()
        self.assertFalse(report['run']['exists'])
        self.assertEqual(self.states(report), {'S1': 'done', 'S2': 'done', 'S3': 'reported', 'S4': 'active', 'S5': 'planned'})
        progress = report['progress']
        self.assertEqual((progress['percent'], progress['pending'], progress['reported']), (40, 1, ['S3']))
        self.assertEqual((progress['active'], progress['activeSource']), (['S4'], 'first-unchecked'))
        self.assertNotIn('lastReportAt', report['run'])
        self.assertEqual(moment(report['silence']['since']), moment(at(5)))
        self.assertEqual(report['silence']['thresholdMin'], 35)
        self.assertEqual(moment(report['lastUpdate']), moment(at(5)))
        self.assertEqual([report['run'][key] for key in NEW_FIELDS], [['S1'], 0, None])

    def test_without_a_file_and_records_there_is_no_silence_and_the_fields_are_empty(self):
        self.plan()
        report = self.status()
        self.assertIsNone(report['silence'])
        self.assertEqual([report['run'][key] for key in NEW_FIELDS], [[], 0, None])

    def test_a_failed_blocked_or_not_run_record_does_not_report_a_step(self):
        self.plan()
        self.records(record('S3', 'FAIL'), record('S4', 'BLOCKED'), record('S5', 'NOT_RUN'))
        report = self.status()
        self.assertEqual((report['progress']['reported'], report['progress']['active']), ([], ['S3']))

    def test_next_and_cause_of_a_record_are_not_in_the_answer(self):
        self.plan()
        self.records(record('S3', next='kanarek-next-4471', cause='kanarek-cause-4471'), record('X9', next='kanarek-next-4471'))
        text = json.dumps(self.status(), ensure_ascii=False)
        self.assertNotIn('kanarek', text)
        self.assertNotIn('X9', text)


class UnreadableRecordFiles(Project):
    def setUp(self):
        super().setUp()
        self.plan()
        self.records(record('S3'), name=f'{RUN}.1.json')

    def assert_only_the_good_file(self):
        report = self.status()
        self.assertEqual(report['progress']['reported'], ['S3'])
        self.assertEqual(report['plan']['status'], 'in_progress')

    def test_broken_content_is_skipped(self):
        good = record('S4')
        broken = ['{', '', '[]', 'null', '{"schema_version": 2, "checkpoints": []}', '{"schema_version": 1, "checkpoints": [1]}',
                  '[' * 100000, '{"schema_version": 1, "checkpoints": [], "checkpoints": []}',
                  json.dumps({'schema_version': 1, 'checkpoints': [good, {'step': 'S5'}]}),
                  json.dumps({'schema_version': 1, 'checkpoints': [{**good, 'duration_seconds': 10 ** 400}]}),
                  json.dumps({'schema_version': 1, 'checkpoints': [{**good, 'status': ['PASS']}]}),
                  json.dumps({'schema_version': 1, 'checkpoints': [], 'benchmark': {'cases': []}})]
        for number, text in enumerate(broken):
            with self.subTest(number=number):
                self.write(f'.skillsync/runs/{RUN}.json', text, BASE + timedelta(seconds=number))
                self.assert_only_the_good_file()
        (self.runs / f'{RUN}.json').write_bytes(b'\xff\xfe\x00not json')
        self.assert_only_the_good_file()

    def test_a_directory_and_a_file_over_the_limit_are_skipped(self):
        (self.runs / f'{RUN}.2.json').mkdir()
        self.records(record('S4'), name=f'{RUN}.json', padding='x' * (runs.MAX_METADATA + 1))
        self.assert_only_the_good_file()

    @needs_os_symlinks
    def test_a_symlinked_record_file_is_skipped(self):
        outside = self.write('outside.json', json.dumps({'schema_version': 1, 'checkpoints': [record('S4')]}))
        (self.runs / f'{RUN}.json').symlink_to(outside)
        (self.runs / f'{RUN}.2.json').symlink_to(self.root / 'missing.json')
        self.assert_only_the_good_file()

    @needs_fifo
    def test_a_fifo_is_skipped_without_hanging(self):
        os.mkfifo(self.runs / f'{RUN}.json')
        self.assert_only_the_good_file()

    @needs_os_symlinks
    def test_a_symlinked_run_directory_hides_the_records(self):
        target = child(self.base, 'elsewhere')
        target.mkdir()
        (self.runs / RUN).symlink_to(target, target_is_directory=True)
        report = self.status()
        self.assertEqual((report['progress']['reported'], report['silence']), ([], None))

    @needs_os_symlinks
    def test_a_symlinked_runs_directory_is_not_read(self):
        moved = child(self.base, 'moved')
        self.runs.rename(moved)
        self.runs.symlink_to(moved, target_is_directory=True)
        self.assertEqual(self.status()['progress']['reported'], [])

    def test_an_invalid_run_id_reads_nothing(self):
        self.write('.skillsync/outside.json', json.dumps({'schema_version': 1, 'checkpoints': [record('S4')]}))
        for run_id in ('../outside', '.', '..', 'a/b', '', None):
            with self.subTest(run_id=run_id):
                self.assertEqual(dashboard.run_records(self.root, run_id), {})


class SeveralRecordFiles(Project):
    def test_the_newest_record_of_a_step_wins_whatever_the_order(self):
        self.plan()
        self.records(record('S3', 'FAIL', at(20)), record('S4', 'PASS', at(5)), record('S3', 'PASS', at(10)))
        self.records(record('S4', 'FAIL', at(15)), record('S5', 'PASS', at(30)), name=f'{RUN}.2.json')
        self.records(record('S5', 'FAIL', at(25)), name=f'{RUN}.10.json')
        report = self.status()
        self.assertEqual(report['progress']['reported'], ['S5'])
        self.assertEqual(moment(report['silence']['since']), moment(at(30)))

    def test_other_names_are_not_records_of_the_run(self):
        self.plan()
        for name in (f'{RUN}.pack.json', f'{RUN}-x.json', f'{RUN}.1.2.json', f'{RUN}x.json', f'{RUN}.json.bak'):
            self.records(record('S3'), name=name)
        report = self.status()
        self.assertEqual((report['progress']['reported'], report['silence']), ([], None))


class RecordDates(Project):
    EDGES = ('0001-01-01T00:00:00+00:00', '0001-01-01T00:00:00', '0001-01-01T00:00:00+01:00', '9999-12-31T23:59:59+00:00',
             '9999-12-31T23:59:59', '9999-12-31T23:59:59-01:00', '0001-01-01T23:00:00-12:00')

    def test_edge_dates_never_break_the_page(self):
        self.plan()
        for number, edge in enumerate(self.EDGES):
            with self.subTest(edge=edge):
                self.records(record('S3', when=edge), name=f'{RUN}.json')
                os.utime(self.runs / f'{RUN}.json', (number + 1, number + 1))
                report = self.status()
                json.dumps(report, allow_nan=False)
                if report['silence']:
                    self.assertLessEqual(moment(report['silence']['since']), datetime.now(timezone.utc))

    def test_show_survives_edge_dates_in_other_time_zones(self):
        self.plan()
        (self.root / '.github').mkdir()
        (self.root / '.github' / '.skillsync.yaml').write_text('skills: []\n', encoding='utf-8')
        for zone in ('America/New_York', 'Asia/Tokyo'):
            for edge in self.EDGES:
                with self.subTest(zone=zone, edge=edge):
                    self.records(record('S3', when=edge))
                    result = subprocess.run([sys.executable, str(CLI), 'dashboard', 'show', str(self.root)], capture_output=True,
                                            text=True, timeout=60, env={**os.environ, 'TZ': zone}, cwd=self.base)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertEqual(json.loads(result.stdout)['schema'], 1)

    def test_one_bad_date_does_not_hide_the_other_records(self):
        self.plan()
        self.records(record('S3', when='9999-12-31T23:59:59-01:00'), record('S4', when=at(5)))
        report = self.status()
        self.assertEqual(report['progress']['reported'], ['S4'])
        self.assertEqual(moment(report['silence']['since']), moment(at(5)))

    def test_a_time_from_the_future_is_cut_to_now(self):
        self.plan()
        self.log('- 10:00 w toku: S3\n')
        self.records(record('S4', when='2999-01-01T00:00:00+00:00'))
        before = datetime.now(timezone.utc).replace(microsecond=0)
        report = self.status()
        after = datetime.now(timezone.utc)
        for value in (report['silence']['since'], report['lastUpdate']):
            self.assertTrue(before <= moment(value) <= after, value)
        minutes = report['run']['staleMinutes']
        self.assertTrue(int((before - BASE).total_seconds() // 60) <= minutes <= int((after - BASE).total_seconds() // 60), minutes)


class RecordsAgainstLines(Project):
    def test_a_newer_pass_reports_and_deactivates_the_step_of_the_line(self):
        self.plan()
        self.log('- 10:00 w toku: S3\n')
        self.records(record('S3', when=at(1)))
        report = self.status()
        self.assertEqual(self.states(report)['S3'], 'reported')
        self.assertEqual((report['progress']['active'], report['progress']['activeSource']), (['S4'], 'first-unchecked'))

    def test_a_line_newer_than_the_pass_keeps_the_step_active(self):
        self.plan()
        self.log('- 10:00 w toku: S3\n')
        self.records(record('S3', when=at(-1)))
        report = self.status()
        self.assertEqual((report['progress']['active'], report['progress']['activeSource'], report['progress']['reported']),
                         (['S3'], 'checkpoint', []))

    def test_an_older_pass_of_a_step_the_line_does_not_name_is_still_reported(self):
        self.plan()
        self.log('- 10:00 w toku: S4\n')
        self.records(record('S3', when=at(-30)))
        report = self.status()
        self.assertEqual((report['progress']['active'], report['progress']['reported']), (['S4'], ['S3']))

    def test_a_newer_failure_withdraws_the_reported_mark_of_the_line(self):
        for status in ('FAIL', 'BLOCKED'):
            with self.subTest(status=status):
                self.plan()
                self.log('- 10:00 zrobione: S3; w toku: S4\n')
                self.records(record('S3', status, at(1)))
                report = self.status()
                self.assertEqual((report['progress']['reported'], self.states(report)['S3']), ([], 'planned'))
                self.assertEqual(report['run']['unloggedSteps'], [])

    def test_a_line_added_after_the_record_makes_every_earlier_line_newer(self):
        # the lines have no date of their own: only the time of the whole file is compared with a record
        self.plan()
        self.log('- 10:00 zrobione: S3\n')
        self.records(record('S3', 'FAIL', at(1)))
        self.assertEqual(self.status()['progress']['reported'], [])
        self.log('- 10:00 zrobione: S3\n- 10:02 w toku: S4\n', BASE + timedelta(minutes=2))
        progress = self.status()['progress']
        self.assertEqual((progress['reported'], progress['active']), (['S3'], ['S4']))

    def test_an_older_failure_and_a_newer_not_run_keep_the_reported_mark(self):
        self.plan()
        self.log('- 10:00 zrobione: S3, S5; w toku: S4\n')
        self.records(record('S3', 'FAIL', at(-1)), record('S5', 'NOT_RUN', at(1)))
        self.assertEqual(self.status()['progress']['reported'], ['S3', 'S5'])


class DefaultActiveStep(Project):
    def test_a_step_reported_by_a_line_is_not_the_first_unchecked_one(self):
        self.plan()
        self.log('- 10:00 zrobione: S3\n')
        progress = self.status()['progress']
        self.assertEqual((progress['active'], progress['reported'], progress['pending']), (['S4'], ['S3'], 1))
        self.assertEqual(progress['percent'] + progress['pendingPercent'] + progress['activePercent'], 70)

    def test_the_phase_of_a_line_skips_the_reported_sub_steps(self):
        self.plan(PHASES)
        self.log('- 10:00 w toku: F1\n')
        self.records(record('F1.1', when=at(-5)))
        progress = self.status()['progress']
        self.assertEqual((progress['active'], progress['activeSource'], progress['reported']), (['F1.2'], 'checkpoint', ['F1.1']))

    def test_nothing_is_active_when_every_open_step_is_reported(self):
        self.plan(PHASES)
        self.log('- 10:00 w toku: F1; zrobione: F2.1\n')
        self.records(record('F1.1'), record('F1.2'))
        report = self.status()
        progress = report['progress']
        self.assertEqual((progress['active'], progress['activeSource'], progress['current']), ([], None, None))
        self.assertEqual((progress['pending'], progress['activePercent'], progress['percent']), (3, 0, 0))
        self.assertEqual(len(report['acts']), 3)
        self.assertTrue(report['acts'][2]['detail'])

    def test_a_record_of_a_phase_does_not_cover_its_sub_steps(self):
        self.plan(PHASES)
        self.log('- 10:00 w toku: F1\n')
        self.records(record('F1', when=at(10)))
        progress = self.status()['progress']
        self.assertEqual((progress['active'], progress['reported']), (['F1.1'], []))


class StaleMinutes(Project):
    def minutes(self, *rows):
        self.records(*rows)
        os.utime(self.runs / f'{RUN}.json', None)
        return self.status()['run']['staleMinutes']

    def test_whole_minutes_only_when_more_than_the_threshold(self):
        self.plan()
        self.log('- 10:00 w toku: S3\n')
        for delta, expected in ((-90, None), (0, None), (35, None), (35.9, None), (36, 36), (36.9, 36), (1500, 1500)):
            with self.subTest(delta=delta):
                self.records(record('retro-quality', when=at(delta)), name=f'{RUN}.json')
                os.utime(self.runs / f'{RUN}.json', (int(delta * 60) + 100000, int(delta * 60) + 100000))
                self.assertEqual(self.status()['run']['staleMinutes'], expected)

    def test_no_value_without_a_file(self):
        self.plan()
        self.assertIsNone(self.minutes(record('S3', when=at(500))))


class UnloggedSteps(Project):
    def test_checked_steps_with_a_record_of_any_status_and_no_line_in_plan_order(self):
        self.plan('- [x] S2 two\n- [x] S1 one\n- [x] S3 three\n- [x] S4 four\n- [x] S2 again\n- [ ] S5 five\n')
        self.log('- 10:00 zrobione: S3\n')
        self.records(record('S1', 'FAIL'), record('S2', 'NOT_RUN'), record('S3'), record('S5'), record('Z1'))
        self.assertEqual(self.status()['run']['unloggedSteps'], ['S2', 'S1'])

    def test_empty_with_a_file_and_no_records(self):
        self.plan()
        self.log('- 10:00 w toku: S3\n')
        self.assertEqual(self.status()['run']['unloggedSteps'], [])

    def test_empty_without_a_plan(self):
        self.write(f'docs/specs/{RUN}.md', '# Spec: demo\n\nStatus: draft\n')
        (self.runs / RUN).mkdir(parents=True)
        self.records(record('S1', when=at(60)))
        report = self.status()
        self.assertIsNone(report['plan'])
        self.assertEqual((report['run']['id'], report['run']['exists']), (RUN, True))
        self.assertIsNone(report['silence'])   # silence needs a plan in progress
        self.assertEqual(moment(report['lastUpdate']), moment(at(60)))   # control: the records of the run are read
        self.assertEqual([report['run'][key] for key in NEW_FIELDS], [[], 0, None])


class FileAndActivity(Project):
    def test_unreadable_lines_are_counted(self):
        self.plan()
        self.log('RUN=2026-01-11T10:00:00Z\nfree text\n- 10:00 w toku: S3\n- without a time\n')
        self.assertEqual(self.status()['run']['unreadableLines'], 2)

    def test_silence_is_the_newer_of_the_file_and_the_record(self):
        self.plan()
        self.log('- 10:00 w toku: S3\n')
        for delta in (-60, 60):
            with self.subTest(delta=delta):
                self.records(record('S4', when=at(delta)))
                os.utime(self.runs / f'{RUN}.json', (1000 + delta, 1000 + delta))
                report = self.status()
                self.assertEqual(moment(report['run']['lastReportAt']), BASE)
                self.assertEqual(moment(report['silence']['since']), BASE + timedelta(minutes=max(delta, 0)))
                self.assertEqual(moment(report['lastUpdate']), BASE + timedelta(minutes=max(delta, 0)))

    def test_waiting_in_the_newest_line_silences_also_after_a_newer_record(self):
        self.plan()
        self.log('- 10:00 czeka: CP\n')
        self.records(record('S3', when=at(60)))
        report = self.status()
        self.assertIsNone(report['silence'])
        self.assertEqual(report['waiting'][0]['source'], 'checkpoint')

    def assert_no_file(self):
        self.records(record('S3', when=at(60)))
        report = self.status()
        self.assertNotIn('lastReportAt', report['run'])
        self.assertEqual((report['run']['checkpoints'], report['run']['unreadableLines'], report['run']['staleMinutes']), ([], 0, None))
        self.assertEqual(moment(report['silence']['since']), moment(at(60)))

    @needs_os_symlinks
    def test_a_symlinked_log_counts_as_no_log(self):
        self.plan()
        outside = self.write('outside.md', 'junk\n- 10:00 w toku: S4\n')
        (self.runs / RUN).mkdir(parents=True)
        (self.runs / RUN / 'checkpoints.md').symlink_to(outside)
        self.assert_no_file()

    def test_an_unreadable_log_counts_as_no_log(self):
        self.plan()
        self.log('- 10:00 w toku: S4\n')
        real = dashboard.read_masked

        def refuse(path, *args):
            if Path(path).name == 'checkpoints.md':
                raise PermissionError(13, 'denied')
            return real(path, *args)

        with mock.patch.object(dashboard, 'read_masked', refuse), mock.patch.object(doctext, 'read_masked', refuse), mock.patch.object(plan_docs, 'read_masked', refuse):
            self.assert_no_file()

    def test_show_and_the_server_give_the_same_run_and_progress(self):
        self.plan()
        self.log('junk\n- 10:00 w toku: S3\n')
        self.records(record('S1'), record('S3', when=at(50)))
        shown = self.status()
        served = dashboard_http.Board(self.root).status()
        for key in ('run', 'silence', 'lastUpdate'):
            self.assertEqual(served[key], shown[key], key)
        self.assertEqual(served['progress']['reported'], shown['progress']['reported'])
        self.assertEqual([served['run'][key] for key in NEW_FIELDS], [['S1'], 1, 50])


class PlanChoice(Project):
    def two_plans(self):
        self.plan(run='run-a', name='2026-01-09-older')
        self.plan(run='run-b', name='2026-01-10-newer')

    def chosen(self):
        return dashboard.choose_plan(dashboard.list_plans(self.root))['path']

    def test_a_record_makes_the_run_of_an_incomplete_plan_alive(self):
        self.two_plans()
        self.assertEqual(self.chosen(), 'docs/plans/2026-01-10-newer.md')
        self.records(record('S3'), name='run-a.1.json')
        self.assertEqual(self.chosen(), 'docs/plans/2026-01-09-older.md')

    def test_the_newest_record_is_the_activity(self):
        self.two_plans()
        self.records(record('S3', when=at(10)), name='run-a.json')
        self.records(record('S3', when=at(5)), name='run-b.json')
        self.assertEqual(self.chosen(), 'docs/plans/2026-01-09-older.md')

    def test_a_complete_plan_stays_an_orphan_whatever_its_records(self):
        self.plan(steps='- [x] S1 one\n', run='run-a', name='2026-01-10-finished')
        self.plan(status='draft', run='run-b', name='2026-01-09-draft')
        self.records(record('S1', when=at(10)), name='run-a.json')
        rows = {row['path']: row for row in dashboard.list_plans(self.root)}
        self.assertFalse(rows['docs/plans/2026-01-10-finished.md']['runAlive'])
        self.assertEqual(self.chosen(), 'docs/plans/2026-01-09-draft.md')

    def test_one_listing_a_call_and_an_unchanged_record_file_is_not_read_again(self):
        self.two_plans()
        path = self.records(record('S3'), name='run-a.json')
        self.records(record('S3'), name='run-b.json')
        dashboard._RECORD_CACHE.clear()
        opened, listed = [], []
        real_open, real_listdir = io.open, os.listdir

        def spy_open(file, *args, **kwargs):
            opened.append(str(file))
            return real_open(file, *args, **kwargs)

        def spy_listdir(target='.'):
            listed.append(str(target))
            return real_listdir(target)

        real_os_open = os.open

        def spy_os_open(file, *args, **kwargs):   # the record file is opened by `doc_open` (a name below a directory descriptor, or a path)
            opened.append(str(file))
            return real_os_open(file, *args, **kwargs)

        with mock.patch.object(io, 'open', spy_open), mock.patch.object(builtins, 'open', spy_open), mock.patch.object(os, 'open', spy_os_open), \
                mock.patch.object(os, 'listdir', spy_listdir), mock.patch.object(dashboard, 'DOC_SETTLE_NS', 0), mock.patch.object(plan_docs, 'DOC_SETTLE_NS', 0):   # files just written
            dashboard.list_plans(self.root)
            # control: the spy sees the reading of a record file
            self.assertEqual(sorted(Path(name).name for name in opened if name.endswith('.json')), ['run-a.json', 'run-b.json'])
            del opened[:], listed[:]
            dashboard.list_plans(self.root)
        self.assertEqual([name for name in opened if name.endswith('.json')], [])
        self.assertEqual(listed.count(str(self.runs)), 1)
        # a rewrite by `os.replace` (as `checkpoint` does) is noticed
        fresh = self.write('fresh.json', json.dumps({'schema_version': 1, 'checkpoints': [record('S3'), record('S4', when=at(90))]}),
                           BASE + timedelta(minutes=90))
        os.replace(fresh, path)
        self.assertEqual(set(dashboard.run_records(self.root, 'run-a')), {'S3', 'S4'})


class RewrittenRecord(Project):
    """A record file rewritten the way `checkpoint` does it (`runs._write`: a temporary file and `os.replace`)."""

    def setUp(self):
        super().setUp()
        self.plan()
        self.path = self.records(record('S3'))

    def rewrite(self, *rows):
        runs._write(self.path, {'schema_version': 1, 'checkpoints': list(rows)})

    def test_the_server_notices_the_rewrite(self):
        board = dashboard_http.Board(self.root)
        # an old time of the directory: a rewrite in the same clock tick would otherwise keep it
        os.utime(self.runs, (BASE.timestamp(), BASE.timestamp()))
        board.check_once()
        self.assertFalse(board.check_once())   # control: nothing changed
        self.rewrite(record('S3'), record('S4', when=at(5)))
        self.assertTrue(board.check_once())

    def test_reading_a_record_does_not_block_the_next_write(self):
        self.assertEqual(self.status()['progress']['reported'], ['S3'])
        self.rewrite(record('S3'), record('S4', when=at(5)))
        self.assertEqual(self.status()['progress']['reported'], ['S3', 'S4'])
        self.rewrite(record('S5', when=at(10)))
        self.assertEqual(set(dashboard.run_records(self.root, RUN)), {'S5'})


class ShapesForThePage(Project):
    """`tests/fixtures/dashboard_progress/*.json`: `run` objects for the page; their keys and types are those of the builder."""

    def build(self, name):
        self.plan()
        log = 'RUN=2026-01-11T09:00:00Z\n- 10:00 w toku: S3\n'
        rows = []
        if name == 'unlogged-steps':
            rows = [record('S1', when=at(-20)), record('S2', when=at(-10))]
        elif name == 'unreadable-lines':
            log += 'free text\nmore free text\n'
        elif name == 'stale-minutes':
            rows = [record('S3', 'FAIL', at(47))]
        self.log(log)
        if rows:
            self.records(*rows)
        return self.status()['run']

    def test_fixtures_match_the_builder(self):
        expected = {'empty': ([], 0, None), 'unlogged-steps': (['S1', 'S2'], 0, None), 'unreadable-lines': ([], 2, None),
                    'stale-minutes': ([], 0, 47)}
        self.assertEqual(sorted(path.stem for path in SHAPES.glob('*.json')), sorted([*expected, 'old-server']))
        for name, values in expected.items():
            with self.subTest(name=name):
                shape = json.loads((SHAPES / f'{name}.json').read_text(encoding='utf-8'))['run']
                self.runs.mkdir(parents=True, exist_ok=True)
                (self.runs / f'{RUN}.json').unlink(missing_ok=True)
                built = self.build(name)
                self.assertEqual(sorted(shape), sorted(built))
                self.assertEqual({key: type(value) for key, value in shape.items()}, {key: type(value) for key, value in built.items()})
                self.assertEqual(tuple(shape[key] for key in NEW_FIELDS), values)
                self.assertEqual(tuple(built[key] for key in NEW_FIELDS), values)
                self.assertEqual(shape['checkpoints'], built['checkpoints'])

    def test_the_old_server_shape_is_the_empty_one_without_the_fields(self):
        empty = json.loads((SHAPES / 'empty.json').read_text(encoding='utf-8'))['run']
        old = json.loads((SHAPES / 'old-server.json').read_text(encoding='utf-8'))['run']
        self.assertEqual(old, {key: value for key, value in empty.items() if key not in NEW_FIELDS})


if __name__ == '__main__':
    unittest.main()
