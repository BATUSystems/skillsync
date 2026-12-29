"""Checkpoint trust boundaries and reproducible offline benchmark contracts."""
import json
import os
from pathlib import Path
import stat
import sys
import unittest
from unittest import mock
import yaml

from test_skillsync_workflow import WorkflowFixture
from layers_helpers import needs_mode_enforcement, needs_os_symlinks, needs_posix  # noqa: E402
import sys as _sys_tmp_paths  # noqa: E402
from pathlib import Path as _Path_tmp_paths  # noqa: E402
_sys_tmp_paths.path.insert(0, str(_Path_tmp_paths(__file__).resolve().parent))  # noqa: E402
from tmp_paths import descend  # noqa: E402


class PlanOfRun:
    """Kontrakt CLOSURE (spec CORE-CLOSURE-TRACKED, Z1/K2): `checkpoint --final` dopisuje linię `Zamknięcie:` do jedynego planu przebiegu, a przy braku
    planu albo dwóch planach dodaje ostrzeżenie `plan-closure:` do `warnings`. Testy, które sprawdzają domknięty zbiór INNYCH ostrzeżeń, dają
    przebiegowi plan z `Przebieg:` (samo ostrzeżenie ma osobne testy w `PlanClosureStamp`)."""

    def plan_for(self, run):
        path = descend(self.root, f'docs/plans/{run}.md')
        if not path.exists():
            self.write(f'docs/plans/{run}.md', f'# Plan {run}\n\nStatus: in_progress\nPrzebieg: {run}\n\n## Progress\n\n- [ ] A-1 krok\n')


class CheckpointContracts(PlanOfRun, WorkflowFixture):
    def setUp(self):
        super().setUp()
        self.write('tracked.txt', 'baseline')
        self.init_git()
        self.write('.skillsync/evidence/result.log', 'Ran 1 test\nOK\n')

    def checkpoint(self, *extra, status='PASS'):
        return self.report('checkpoint', '--run-id', 'task', '--step', 'verify', '--status', status,
                           '--next', 'Independent review', '--evidence', '.skillsync/evidence/result.log', *extra)

    def test_retro_quality_sibling_dated_at_the_edge_of_the_range_does_not_count_and_does_not_crash(self):
        for label, value in (('min', '0001-01-01T00:00:00+01:00'), ('max', '9999-12-31T23:59:59-01:00')):
            with self.subTest(label):
                self.report('checkpoint', '--run-id', 'edge.2', '--step', 'retro-quality', '--status', 'PASS',
                            '--next', 'n', '--evidence', '.skillsync/evidence/result.log')
                path = self.root / '.skillsync/runs/edge.2.json'
                data = json.loads(path.read_text())
                data['checkpoints'][0]['recorded_at'] = value
                path.write_text(json.dumps(data))
                result = self.report('checkpoint', '--run-id', 'edge', '--step', 'verify', '--status', 'PASS',
                                     '--next', 'n', '--evidence', '.skillsync/evidence/result.log', '--final')
                self.assertTrue(any(w.startswith('retro-quality-missing:') for w in result['warnings']), result)
                path.unlink()
                (self.root / '.skillsync/runs/edge.json').unlink()

    def test_resume_trusts_matching_state_and_does_not_execute_next(self):
        self.checkpoint()
        report = self.report('resume', '--run-id', 'task')
        self.assertEqual(report['status'], 'PASS')
        self.assertFalse(report['stale'])
        self.assertEqual(report['next'], 'Independent review')

    def test_staged_unstaged_and_untracked_bytes_stale_checkpoint(self):
        for mode in ['staged', 'unstaged', 'untracked']:
            with self.subTest(mode=mode):
                self.checkpoint()
                if mode == 'untracked':
                    changed = self.write('untracked.txt', 'new content')
                else:
                    changed = self.write('tracked.txt', mode)
                    if mode == 'staged':
                        self.git('add', 'tracked.txt')
                report = self.report('resume', '--run-id', 'task', code=2)
                self.assertEqual(report['status'], 'BLOCKED')
                self.assertTrue(report['stale'])
                if mode == 'untracked':
                    changed.unlink()
                else:
                    self.git('restore', '--staged', '--worktree', 'tracked.txt')

    def test_modified_evidence_stales_even_when_git_state_unchanged(self):
        self.checkpoint()
        self.write('.skillsync/evidence/result.log', 'tampered evidence')
        report = self.report('resume', '--run-id', 'task', code=2)
        self.assertTrue(report['stale'])
        self.assertTrue(any('Evidence' in reason or 'evidence' in reason.lower() for reason in report['reasons']))

    def test_internal_artifacts_and_ignored_files_do_not_stale(self):
        self.write('.gitignore', 'ignored.txt\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'ignore rule')
        self.checkpoint()
        self.write('.skillsync/cache/internal.json', '{}')
        self.write('ignored.txt', 'ignored bytes')
        report = self.report('resume', '--run-id', 'task')
        self.assertFalse(report['stale'])

    def record(self, step, status, evidence, *extra):
        self.plan_for('task')   # every PASS of a run without a plan warns that the gate of the test steps is not applied
        self.write(f'.skillsync/evidence/{evidence}.log', evidence)
        return self.report('checkpoint', '--run-id', 'task', '--step', step, '--status', status, '--next', 'n',
                           '--evidence', f'.skillsync/evidence/{evidence}.log', *extra)

    def run_class(self):
        runs = self.report('metrics', '--classify')['classification']['runs']
        return next(item['class'] for item in runs if item['id'] == 'task')

    def test_retry_without_cause_warns_at_write_time_and_stays_exit_zero(self):
        self.record('verify', 'PASS', 'a')
        report = self.record('verify', 'PASS', 'b', '--attempt', '2')
        self.assertEqual(report['status'], 'PASS')
        self.assertEqual(len(report['warnings']), 1)
        self.assertIn('verify', report['warnings'][0])
        self.assertIn('--cause', report['warnings'][0])
        stored = json.loads((self.root / '.skillsync/runs/task.json').read_text(encoding='utf-8'))
        self.assertEqual(len(stored['checkpoints']), 2)

    def test_warned_step_is_explained_by_a_later_record_with_a_cause(self):
        # Rekord retro-quality PASS przed `final` (K9) trzyma poza zestawem ostrzeżeń `retro-quality-missing:`,
        # więc test dalej sprawdza wyłącznie ostrzeżenia o niewyjaśnionych krokach.
        self.record('retro-quality', 'PASS', 'rq')
        self.record('verify', 'FAIL', 'a')
        first = self.record('verify', 'PASS', 'b', '--final')
        self.assertEqual(len(first['warnings']), 1)
        self.assertIn("'verify'", first['warnings'][0])
        self.assertEqual(self.run_class(), 'unexplained')
        report = self.record('verify', 'PASS', 'c', '--cause', 'zły próg', '--final')
        self.assertNotIn('warnings', report)
        self.assertEqual(self.run_class(), 'recovery')

    def test_no_warning_for_plain_pass_open_failure_or_step_level_cause(self):
        self.assertNotIn('warnings', self.record('plain', 'PASS', 'a'))
        self.assertNotIn('warnings', self.record('open', 'FAIL', 'b'))
        self.assertNotIn('warnings', self.record('open', 'FAIL', 'c'))
        self.assertNotIn('warnings', self.record('known', 'FAIL', 'd', '--cause', 'x'))
        self.assertNotIn('warnings', self.record('known', 'PASS', 'e'))
        self.assertNotIn('warnings', self.record('keyed', 'FAIL', 'f', '--cause-key', 'test-gap'))
        self.assertNotIn('warnings', self.record('keyed', 'PASS', 'g'))

    def test_pass_reusing_failure_evidence_warns_even_with_a_cause(self):
        self.record('verify', 'FAIL', 'a', '--cause', 'x')
        report = self.record('verify', 'PASS', 'a')
        self.assertEqual(len(report['warnings']), 1)
        self.assertIn('evidence', report['warnings'][0])
        self.assertEqual(self.record('verify', 'PASS', 'b').get('warnings'), None)

    def test_final_record_lists_every_unexplained_step(self):
        self.record('retro-quality', 'PASS', 'rq')  # K9: retrospektywa przed `final`, zestaw ostrzeżeń zostaje zamknięty
        self.record('one', 'FAIL', 'a')
        self.record('one', 'PASS', 'b')
        self.record('two', 'PASS', 'c', '--attempt', '2')
        self.record('fine', 'PASS', 'd')
        self.assertNotIn('warnings', self.record('later', 'PASS', 'e'))
        report = self.record('final', 'PASS', 'f', '--final')
        self.assertEqual(len(report['warnings']), 2)
        self.assertTrue(any("'one'" in item for item in report['warnings']))
        self.assertTrue(any("'two'" in item for item in report['warnings']))
        self.assertFalse(any(item.startswith('retro-quality-') for item in report['warnings']), report['warnings'])

    def test_pass_requires_evidence_and_ids_are_path_safe(self):
        self.rejected('checkpoint', '--run-id', 'task', '--step', 'verify', '--status', 'PASS', '--next', 'review')
        for ident in ['../escape', '/tmp/escape', 'a/b', 'a' * 81]:
            with self.subTest(ident=ident):
                self.rejected('checkpoint', '--run-id', ident, '--step', 'verify', '--status', 'NOT_RUN', '--next', 'test')
        self.assertFalse((self.base / 'escape.json').exists())

    @needs_os_symlinks
    def test_evidence_traversal_symlink_and_storage_symlink_are_refused(self):
        outside = self.base / 'outside.log'
        outside.write_text('external evidence')
        (self.root / 'escape.log').symlink_to(outside)
        for evidence in ['../outside.log', 'escape.log', str(outside)]:
            with self.subTest(evidence=evidence):
                self.rejected('checkpoint', '--run-id', 'task', '--step', 'verify', '--status', 'PASS',
                              '--next', 'review', '--evidence', evidence)
        runs = self.root / '.skillsync/runs'
        target = self.base / 'external-storage'
        target.mkdir()
        if runs.exists():
            self.assertEqual(list(runs.iterdir()), [])
            runs.rmdir()
        runs.symlink_to(target, target_is_directory=True)
        self.rejected('checkpoint', '--run-id', 'task', '--step', 'verify', '--status', 'NOT_RUN', '--next', 'test')
        self.assertEqual(list(target.iterdir()), [])

    def test_invalid_measurements_and_metadata_limits_are_rejected(self):
        for option, values in [('--duration', ['-1', 'nan', 'inf']), ('--cost', ['-1', 'nan', 'inf']),
                               ('--attempt', ['0', '-1']), ('--next', ['x' * 2001])]:
            for value in values:
                with self.subTest(option=option, value=value):
                    self.rejected('checkpoint', '--run-id', 'invalid', '--step', 'verify', '--status', 'NOT_RUN',
                                  '--next', 'test', option, value)
        self.assertFalse((self.root / '.skillsync/runs/invalid.json').exists())

    def test_unfinished_checkpoint_resume_is_blocked(self):
        for status in ['NOT_RUN', 'BLOCKED', 'FAIL']:
            with self.subTest(status=status):
                self.checkpoint(status=status)
                result = self.cli('resume', '--run-id', 'task')
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertEqual(json.loads(result.stdout)['status'], 'BLOCKED')
                self.assertNotIn('Traceback', result.stderr)

    def test_malformed_metadata_never_tracebacks_or_counts_invalid_measurements(self):
        for data in [[], 17, {'schema_version': 1, 'checkpoints': [17]},
                     {'schema_version': 1, 'checkpoints': [{'step': 'x', 'cost': -3, 'duration_seconds': float('nan')}]}]:
            with self.subTest(data=data):
                self.write('.skillsync/runs/tampered.json', json.dumps(data))
                self.rejected('metrics')

    def test_metrics_rejects_corrupted_measurements_in_otherwise_valid_records(self):
        self.checkpoint('--duration', '1', '--cost', '0.2')
        path = self.root / '.skillsync/runs/task.json'
        original = json.loads(path.read_text())
        for key, value in [('cost', -1), ('cost', float('nan')), ('duration_seconds', float('inf')),
                           ('attempt', True), ('attempt', 0)]:
            with self.subTest(key=key, value=value):
                data = json.loads(json.dumps(original))
                data['checkpoints'][0][key] = value
                path.write_text(json.dumps(data))
                self.rejected('metrics')

    def test_resume_rejects_tampered_evidence_paths(self):
        self.checkpoint()
        path = self.root / '.skillsync/runs/task.json'
        data = json.loads(path.read_text())
        data['checkpoints'][0]['evidence'][0]['path'] = '../external.log'
        path.write_text(json.dumps(data))
        self.rejected('resume', '--run-id', 'task')

    def test_metadata_size_and_record_count_are_bounded(self):
        self.write('.skillsync/runs/large.json', ' ' * (2 * 1024 * 1024 + 1))
        self.rejected('metrics')
        (self.root / '.skillsync/runs/large.json').unlink()
        self.checkpoint()
        path = self.root / '.skillsync/runs/task.json'
        data = json.loads(path.read_text())
        data['checkpoints'] = data['checkpoints'] * 1001
        path.write_text(json.dumps(data))
        self.rejected('metrics')

    @needs_os_symlinks
    def test_ignored_auto_companion_reference_change_invalidates_checkpoint(self):
        self.manifest['skills'] = ['feature']
        self.save()
        self.write('.gitignore', '.agents/\n')
        for name in ['feature', 'smart-test']:
            source = self.library / 'skills' / name
            (source / 'references').mkdir(parents=True)
            (source / 'SKILL.md').write_text(f'---\nname: {name}\ndescription: Workflow\n---\nSkill')
            (source / 'references/rules.md').write_text('original rule')
            installed = self.root / '.agents/skills' / name
            installed.parent.mkdir(parents=True, exist_ok=True)
            installed.symlink_to(source, target_is_directory=True)
        self.git('add', '.')
        self.git('commit', '-qm', 'feature configuration')
        self.checkpoint()
        (self.library / 'skills/smart-test/references/rules.md').write_text('updated contract')
        report = self.report('resume', '--run-id', 'task', code=2)
        self.assertTrue(report['stale'])
        self.assertEqual(report['status'], 'BLOCKED')

    def test_metrics_keeps_currency_totals_separate_and_default_is_usd(self):
        self.checkpoint('--cost', '2')
        self.checkpoint('--cost', '3', '--cost-unit', 'PLN')
        report = self.report('metrics')
        self.assertEqual(report['cost_totals_by_unit'], {'USD': 2, 'PLN': 3})
        self.assertEqual(report['cost_known_total'], 2)
        self.assertEqual(report['cost_known_total_unit'], 'USD')
        self.assertNotEqual(report['cost_known_total'], 5)

    def test_metrics_unknown_values_are_separate_from_known_totals(self):
        self.checkpoint('--duration', '1.25', '--cost', '0.4')
        self.checkpoint(status='NOT_RUN')
        self.checkpoint('--duration', '2.75', '--cost', '0.6', '--attempt', '2', '--cause', 'regression')
        report = self.report('metrics')
        self.assertEqual(report['checkpoints'], 3)
        self.assertAlmostEqual(report['cost_known_total'], 1.0)
        self.assertEqual(report['cost_unknown_count'], 1)
        self.assertEqual(report['duration_known_seconds'], 4.0)
        self.assertEqual(report['duration_unknown_count'], 1)
        self.assertEqual(report['repeated_step_records'], 2)


class RetroQualityWarnings(PlanOfRun, WorkflowFixture):
    """K9: `checkpoint --final` ostrzega, gdy tożsamość przebiegu (`<id>.json` i `<id>.N.json`) nie ma rekordu
    `retro-quality` PASS wcześniejszego niż `final`. Kod wyjścia i zapis rekordu się nie zmieniają."""
    MISSING = 'retro-quality-missing:'
    UNVERIFIED = 'retro-quality-unverified:'

    def setUp(self):
        super().setUp()
        self.write('tracked.txt', 'baseline')
        self.init_git()

    def rec(self, run, step, status='PASS', *extra, code=0):
        self.plan_for(run)   # every PASS of a run without a plan warns that the gate of the test steps is not applied
        name = f'{run}-{step}-{status}'
        self.write(f'.skillsync/evidence/{name}.log', name)
        return self.report('checkpoint', '--run-id', run, '--step', step, '--status', status, '--next', 'n',
                           '--evidence', f'.skillsync/evidence/{name}.log', *extra, code=code)

    def final(self, run='task', *extra):
        return self.rec(run, 'closing', 'PASS', '--final', *extra)

    def stored(self, run='task'):
        return json.loads((descend(self.root, f'.skillsync/runs/{run}.json')).read_text(encoding='utf-8'))

    def edit(self, run, step, **fields):
        path = descend(self.root, f'.skillsync/runs/{run}.json')
        data = json.loads(path.read_text(encoding='utf-8'))
        for record in data['checkpoints']:
            if record['step'] == step:
                record.update(fields)
        path.write_text(json.dumps(data), encoding='utf-8')

    def assert_missing(self, report):
        self.assertEqual(len(report['warnings']), 1, report.get('warnings'))
        self.assertTrue(report['warnings'][0].startswith(self.MISSING), report['warnings'])
        self.assertTrue(self.stored()['checkpoints'][-1].get('final'), 'rekord final ma być zapisany mimo ostrzeżenia')

    def test_retro_quality_pass_before_final_gives_no_warning(self):
        self.rec('task', 'retro-quality')
        report = self.final()
        self.assertNotIn('warnings', report)
        self.assertEqual(report['status'], 'PASS')

    def test_final_without_retrospective_warns_and_still_exits_zero(self):
        self.rec('task', 'verify')
        report = self.final()
        self.assert_missing(report)
        self.assertEqual(report['status'], 'PASS')

    def closing_2(self, run='task'):
        return self.rec(run, 'final-2', 'PASS', '--final')

    def test_a_late_retrospective_and_a_new_final_clear_the_warning(self):
        """CORE-1130-RETRO-FINAL: the warning is about the final being written; an earlier final without a retrospective must not keep it forever."""
        self.assert_missing(self.final())
        self.rec('task', 'retro-quality')
        second = self.closing_2()
        self.assertFalse([w for w in second.get('warnings', []) if w.startswith(self.MISSING)], second.get('warnings'))
        self.assertEqual(second['status'], 'PASS')

    def test_a_second_final_with_no_retrospective_before_it_still_warns(self):
        self.assert_missing(self.final())
        second = self.closing_2()
        self.assertTrue([w for w in second['warnings'] if w.startswith(self.MISSING)], second['warnings'])

    def test_a_retrospective_after_the_only_final_does_not_clear_it_until_the_next_final(self):
        self.assert_missing(self.final())
        report = self.rec('task', 'retro-quality')   # not a final: nothing to warn about
        self.assertNotIn('warnings', report)

    def test_final_alone_is_a_missing_retrospective(self):
        self.assert_missing(self.final())

    def test_non_final_records_never_get_the_warning(self):
        self.assertNotIn('warnings', self.rec('task', 'verify'))
        self.assertNotIn('warnings', self.rec('task', 'retro-quality', 'FAIL'))

    def test_retro_quality_fail_does_not_count(self):
        self.rec('task', 'retro-quality', 'FAIL')
        self.assert_missing(self.final())

    def test_other_non_pass_statuses_do_not_count(self):
        for status in ('BLOCKED', 'NOT_RUN'):
            with self.subTest(status=status):
                run = 'task-' + status.lower().replace('_', '')
                self.rec(run, 'retro-quality', status)
                report = self.final(run)
                self.assertEqual(len(report['warnings']), 1, report)
                self.assertTrue(report['warnings'][0].startswith(self.MISSING))

    def test_a_pass_of_another_step_does_not_count(self):
        self.rec('task', 'retro-quality-notes')
        self.rec('task', 'retro')
        self.assert_missing(self.final())

    def test_retro_quality_recorded_after_final_does_not_count(self):
        self.rec('task', 'retro-quality')
        self.edit('task', 'retro-quality', recorded_at='2999-01-01T00:00:00+00:00')
        self.assert_missing(self.final())

    def test_a_retro_in_the_instant_of_the_first_final_does_not_make_the_second_final_warn(self):
        self.rec('task', 'retro-quality')
        report = self.final()
        self.assertNotIn('warnings', report)
        stamp = self.stored()['checkpoints'][-1]['recorded_at']
        self.edit('task', 'retro-quality', recorded_at=stamp)
        self.edit('task', 'closing', recorded_at=stamp)
        # DECYZJA UŻYTKOWNIKA 22.11 (CORE-1130-RETRO-FINAL, „Rozdzielić”): ostrzeżenie ocenia retro PASS przed ZAPISYWANYM final, nie przed
        # pierwszym. Retro w tym samym momencie co pierwszy final nie liczy się dla TEGO final, ale drugi final (późniejszy) ma retro przed sobą,
        # więc nie ostrzega. (Dawniej test wymagał ostrzeżenia: wymóg wyznaczał pierwszy final. Miara `retro` zostaje na pierwszym final.)
        report = self.rec('task', 'closing2', 'PASS', '--final')
        self.assertFalse([w for w in report.get('warnings', []) if w.startswith(self.MISSING)], report)

    def test_a_retro_in_a_sibling_attempt_file_before_the_final_being_written_clears_the_warning(self):
        # DECYZJA UŻYTKOWNIKA 22.11 (CORE-1130-RETRO-FINAL, „Rozdzielić”): ostrzeżenie ocenia retro przed ZAPISYWANYM final (nie przed pierwszym);
        # odwraca dawny test „wymóg wyznacza pierwszy final”. Miara `retro` (test_skillsync_retro) nadal liczy pierwszy final.
        self.assert_missing(self.final('task'))
        self.rec('task.2', 'retro-quality')   # spóźniona retrospektywa w pliku próby
        report = self.rec('task.2', 'closing2', 'PASS', '--final')
        self.assertFalse([w for w in report.get('warnings', []) if w.startswith(self.MISSING)], report)

    def test_retrospective_before_is_strict_about_the_instant(self):
        from datetime import datetime, timezone
        from skillsync_workflow import runs
        moment = datetime(2026, 11, 22, 12, 0, 0, tzinfo=timezone.utc)
        record = {'step': 'retro-quality', 'status': 'PASS', 'recorded_at': moment.isoformat()}
        self.assertFalse(runs.retrospective_before([record], moment))
        earlier = dict(record, recorded_at=datetime(2026, 11, 22, 11, 59, 59, tzinfo=timezone.utc).isoformat())
        self.assertTrue(runs.retrospective_before([earlier], moment))
        self.assertFalse(runs.retrospective_before([dict(earlier, status='FAIL')], moment))

    def test_retro_quality_in_a_sibling_attempt_file_counts(self):
        self.rec('task.2', 'retro-quality')
        self.assertNotIn('warnings', self.final('task'))
        self.rec('other', 'retro-quality')
        self.assertNotIn('warnings', self.final('other.3'))

    def test_attempt_files_of_another_identity_do_not_count(self):
        self.rec('task2', 'retro-quality')
        self.rec('task-2.2', 'retro-quality')
        self.rec('xtask.2', 'retro-quality')
        self.assert_missing(self.final('task'))

    def test_unreadable_sibling_gives_unverified_and_the_record_is_still_written(self):
        self.rec('task', 'verify')
        (self.root / '.skillsync/runs/task.2.json').write_text('{not json', encoding='utf-8')
        report = self.final()
        self.assertEqual(len(report['warnings']), 1, report['warnings'])
        self.assertTrue(report['warnings'][0].startswith(self.UNVERIFIED), report['warnings'])
        self.assertEqual(report['status'], 'PASS')
        self.assertTrue(self.stored()['checkpoints'][-1]['final'])

    def test_unreadable_sibling_of_another_identity_is_ignored(self):
        self.rec('task', 'verify')
        (self.root / '.skillsync/runs/other.2.json').write_text('{not json', encoding='utf-8')
        self.assert_missing(self.final())

    BAD_FINAL_DATES = ('0001-01-01T00:00:00+01:00', '9999-12-31T23:59:59-01:00', 'to nie jest data', '')
    NOT_DATES = ('to nie jest data', '')  # plik z taką datą jest nieczytelny (walidacja `_read`), nie trafia do `retrospective`

    def sibling_with_unreadable_final_date(self, value):
        """`task.2.json` ma rekord `final` z `recorded_at` poza zakresem albo niebędącym datą."""
        self.rec('task.2', 'closing', 'PASS', '--final')
        self.edit('task.2', 'closing', recorded_at=value)

    def test_sibling_final_with_an_unusable_date_does_not_crash_and_the_valid_final_decides(self):
        for value in self.BAD_FINAL_DATES:
            with self.subTest(value=value):
                for path in (self.root / '.skillsync/runs').glob('task*.json'):
                    path.unlink()
                self.sibling_with_unreadable_final_date(value)
                report = self.final('task')  # kod 0, bez Tracebacku (report() sprawdza oba)
                if value in self.NOT_DATES:  # nieczytelny plik siostrzany: ostrzeżenie unverified, rekord zapisany
                    self.assertEqual(len(report['warnings']), 1, report['warnings'])
                    self.assertTrue(report['warnings'][0].startswith(self.UNVERIFIED), report['warnings'])
                    self.assertTrue(self.stored()['checkpoints'][-1]['final'])
                else:  # poprawny plik, data poza zakresem nie liczy się: nikt nie ma retro-quality PASS
                    self.assert_missing(report)

    def test_valid_retrospective_before_the_valid_final_gives_no_warning_next_to_an_unusable_sibling_final(self):
        for value in self.BAD_FINAL_DATES:
            with self.subTest(value=value):
                for path in (self.root / '.skillsync/runs').glob('task*.json'):
                    path.unlink()
                self.sibling_with_unreadable_final_date(value)
                self.rec('task', 'retro-quality')
                report = self.final('task')
                self.assertNotIn('warnings', report)
                self.assertTrue(self.stored()['checkpoints'][-1]['final'])

    def test_exit_code_is_zero_in_every_variant(self):
        for run, prepare in (('plain', lambda r: None),
                             ('failed', lambda r: self.rec(r, 'retro-quality', 'FAIL')),
                             ('sibling', lambda r: (self.rec(r + '.2', 'retro-quality'))),
                             ('broken', lambda r: (descend(self.root, f'.skillsync/runs/{r}.2.json')).write_text('{', encoding='utf-8'))):
            with self.subTest(run=run):
                prepare(run)
                self.final(run)  # report() sprawdza kod 0

    def test_warning_set_stays_closed_when_other_final_warnings_exist(self):
        self.rec('task', 'verify', 'FAIL')
        report = self.rec('task', 'verify', 'PASS', '--final')
        kinds = sorted(item.split(':', 1)[0] if item.startswith('retro-quality-') else 'step' for item in report['warnings'])
        self.assertEqual(kinds, ['retro-quality-missing', 'step'])


class PlanClosureStamp(WorkflowFixture):
    """Kontrakt CLOSURE (spec CORE-CLOSURE-TRACKED, Z1, K2): `checkpoint --final` zapisuje w planie przebiegu `Zamknięcie: final <data UTC> <sha40>`
    bezpośrednio pod `Przebieg:`, nie zmienia reszty pliku, nie dubluje linii, a każdy problem z planem to ostrzeżenie `plan-closure:` w
    `warnings`: rekord `final` zostaje zapisany i kod wyjścia się nie zmienia."""
    PLAN = 'docs/plans/2026-11-25-demo.md'
    HEAD = '# Plan: demo\n\nStatus: in_progress\n'
    TAIL = 'Spec: docs/specs/demo.md\n\n## Progress\n\n- [ ] A-1 zażółć gęślą jaźń   \n\nostatnia linia'
    OLD_SHA = 'a' * 40

    def setUp(self):
        super().setUp()
        self.write('tracked.txt', 'baseline')
        self.init_git()
        self.write('.skillsync/evidence/result.log', 'Ran 1 test\nOK\n')

    def text(self, run='task', stamp=''):
        return f'{self.HEAD}Przebieg: {run}\n{stamp}{self.TAIL}'

    def put(self, text, name=None):
        path = descend(self.root, name or self.PLAN)
        path.parent.mkdir(parents=True, exist_ok=True)
        spec = descend(self.root, 'docs/specs/demo.md')   # the spec of `TAIL`: a missing one is a `spec-unreadable` warning at --final
        if not spec.exists():
            spec.parent.mkdir(parents=True, exist_ok=True)
            spec.write_text('# Spec: demo\n\nStatus: approved\n', encoding='utf-8')
        path.write_bytes(text.encode('utf-8') if isinstance(text, str) else text)
        return path

    def args(self, step, run='task', final=True):
        return ['--run-id', run, '--step', step, '--status', 'PASS', '--next', 'n', '--evidence', '.skillsync/evidence/result.log',
                *(['--final'] if final else [])]

    def final(self, run='task', step='closing'):
        if not descend(self.root, f'.skillsync/runs/{run}.json').exists():   # retrospektywa raz: powtórzony krok sam dałby ostrzeżenie
            self.report('checkpoint', *self.args('retro-quality', run, final=False))
        result = self.cli('checkpoint', *self.args(step, run))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn('Traceback', result.stderr)
        return json.loads(result.stdout), result.stderr

    def records(self, run='task'):
        return json.loads(descend(self.root, f'.skillsync/runs/{run}.json').read_text(encoding='utf-8'))['checkpoints']

    def stamp(self, report):
        """Oczekiwana linia z niezależnych źródeł: HEAD z gita i data rekordu."""
        from datetime import datetime, timezone
        day = datetime.fromisoformat(report['record']['recorded_at']).astimezone(timezone.utc).date().isoformat()
        head = self.git_head()
        return f'Zamknięcie: final {day} {head}'

    def git_head(self):
        import subprocess
        head = subprocess.run(['git', '-C', str(self.root), 'rev-parse', 'HEAD'], capture_output=True, text=True, check=True).stdout.strip()
        self.assertEqual(len(head), 40)
        return head

    def assert_skipped(self, report, path=None, gate=False, ambiguous=False):
        """`gate`: no readable plan names the run, so the gate of the test steps says so as well; `ambiguous`: two plans name the run, so the gate warns about that."""
        self.assertEqual(report['status'], 'PASS')
        found = report.get('warnings', [])
        expected = ['plan-closure'] + (['tests-gate-not-applied'] if gate else []) + (['tests-gate-ambiguous'] if ambiguous else [])
        self.assertEqual(sorted(item.split(':', 1)[0] for item in found), sorted(expected), found)
        self.assertEqual(report['planClosure'], {'path': path, 'action': 'none'})
        self.assertIs(self.records()[-1]['final'], True, 'rekord final ma być zapisany mimo problemu z planem')

    def no_leftovers(self):
        self.assertEqual(sorted(p.name for p in (self.root / 'docs/plans').iterdir() if p.name.startswith('.')), [])

    def test_final_inserts_the_line_directly_under_the_run_line_and_changes_nothing_else(self):
        path = self.put(self.text())
        report, stderr = self.final()
        self.assertEqual(path.read_bytes(), self.text(stamp=self.stamp(report) + '\n').encode('utf-8'))
        self.assertEqual(report['planClosure'], {'path': self.PLAN, 'action': 'added'})
        self.assertNotIn('warnings', report)
        self.assertIn(self.PLAN, stderr)
        self.assertIn('commit it', stderr)
        self.no_leftovers()

    def test_a_record_without_final_leaves_the_plan_alone(self):
        path = self.put(self.text())
        report = self.report('checkpoint', *self.args('verify', final=False))
        self.assertEqual(path.read_bytes(), self.text().encode('utf-8'))
        self.assertNotIn('planClosure', report)
        self.assertNotIn('warnings', report)

    def test_the_record_fingerprint_describes_the_state_before_the_plan_was_changed(self):
        self.put(self.text())
        before = self.report('checkpoint', *self.args('retro-quality', final=False))['record']['fingerprint']
        after = self.report('checkpoint', *self.args('closing'))['record']['fingerprint']
        self.assertEqual(after, before)
        self.assertTrue(self.report('resume', '--run-id', 'task', code=2)['stale'], 'dopisana linia zmienia stan projektu po rekordzie')

    def test_a_second_final_refreshes_the_line_without_duplicating_it(self):
        path = self.put(self.text())
        first, _ = self.final()
        old = self.stamp(first)
        self.git('add', self.PLAN)
        self.git('commit', '-qm', 'closing')
        second, _ = self.final(step='closing-2')
        new = self.stamp(second)
        self.assertNotEqual(old, new)
        self.assertEqual(path.read_bytes(), self.text(stamp=new + '\n').encode('utf-8'))
        self.assertEqual(second['planClosure'], {'path': self.PLAN, 'action': 'updated'})
        third, stderr = self.final(step='closing-3')
        self.assertEqual(path.read_bytes(), self.text(stamp=self.stamp(third) + '\n').encode('utf-8'))
        self.assertEqual(third['planClosure'], {'path': self.PLAN, 'action': 'none'})
        self.assertNotIn('warnings', third)
        self.assertNotIn('Zamknięcie', stderr, 'nic nie zapisano, więc nie ma komunikatu o zapisie')

    def test_a_stale_line_in_either_language_or_of_a_bad_shape_is_replaced_by_one_line(self):
        for label, old in (('pl', f'Zamknięcie: final 2026-01-01 {self.OLD_SHA}\n'), ('en', f'Closure: final 2026-01-01 {self.OLD_SHA}\n'),
                           ('bad', 'Zamknięcie: final wczoraj\n')):
            with self.subTest(label):
                path = self.put(self.text(stamp=old))
                report, _ = self.final(step=f'closing-{label}')
                self.assertEqual(path.read_bytes(), self.text(stamp=self.stamp(report) + '\n').encode('utf-8'))
                self.assertEqual(report['planClosure']['action'], 'updated')

    def test_an_example_line_in_a_header_code_block_is_not_removed(self):
        for fence in ('```', '~~~'):
            with self.subTest(fence):
                example = f'\n{fence}\nZamknięcie: final 2026-01-01 {self.OLD_SHA}\nClosure: final 2026-01-02 {self.OLD_SHA}\n{fence}\n'
                old = f'Zamknięcie: final 2026-02-02 {"c" * 40}\n'
                path = self.put(self.text(stamp=old + example))   # nieaktualna linia poza blokiem i przykład w bloku
                report, _ = self.final(step=f'closing-{len(fence)}-{ord(fence[0])}')
                self.assertEqual(path.read_bytes(), self.text(stamp=self.stamp(report) + '\n' + example).encode('utf-8'))
                self.assertEqual(report['planClosure']['action'], 'updated')
                path.write_bytes(self.text(stamp=example).encode('utf-8'))   # sam przykład: linia jest dopisana, nie „odświeżona”
                report, _ = self.final(step=f'again-{ord(fence[0])}')
                self.assertEqual(path.read_bytes(), self.text(stamp=self.stamp(report) + '\n' + example).encode('utf-8'))
                self.assertEqual(report['planClosure']['action'], 'added')

    def test_an_example_in_a_code_block_before_the_run_line_does_not_stop_the_write(self):
        for ending in ('\n', '\r\n'):
            with self.subTest(ending=repr(ending)):
                example = f'\n```\nPrzebieg: task\nZamknięcie: final 2026-01-01 {self.OLD_SHA}\n```\n'
                before, after = f'{self.HEAD}{example}Przebieg: task\n', self.TAIL
                path = self.put((before + after).replace('\n', ending))
                report, _ = self.final(step=f'closing-{len(ending)}')
                self.assertEqual(report['planClosure'], {'path': self.PLAN, 'action': 'added'})
                self.assertEqual(path.read_bytes(), (before + self.stamp(report) + '\n' + after).replace('\n', ending).encode('utf-8'))
                self.assertFalse([w for w in report.get('warnings', []) if w.startswith('plan-closure')])

    def test_an_example_of_another_run_in_a_code_block_does_not_hide_the_run_line(self):
        """`--final` pomija `Przebieg:` w bloku kodu (decyzja 6 raportu B-4): liczy się własna linia planu pod przykładem."""
        example = '\n```\nPrzebieg: przyklad\n```\n'
        path = self.put(f'{self.HEAD}{example}Przebieg: task\n{self.TAIL}')
        report, _ = self.final()
        self.assertEqual(report['planClosure'], {'path': self.PLAN, 'action': 'added'}, report.get('warnings'))
        self.assertEqual(path.read_bytes(), f'{self.HEAD}{example}Przebieg: task\n{self.stamp(report)}\n{self.TAIL}'.encode('utf-8'))

    def test_an_example_of_this_run_in_another_plan_does_not_make_two_plans(self):
        mine = self.put(self.text())
        other_text = f'{self.HEAD}\n```\nPrzebieg: task\n```\nPrzebieg: other\n{self.TAIL}'
        other = self.put(other_text, 'docs/plans/2026-11-26-docs.md')
        report, _ = self.final()
        self.assertEqual(report['planClosure'], {'path': self.PLAN, 'action': 'added'}, report.get('warnings'))
        self.assertEqual(mine.read_bytes(), self.text(stamp=self.stamp(report) + '\n').encode('utf-8'))
        self.assertEqual(other.read_bytes(), other_text.encode('utf-8'))

    def test_a_run_line_only_in_a_code_block_is_not_stamped(self):
        text = f'{self.HEAD}\n```\nPrzebieg: task\n```\n{self.TAIL}'
        path = self.put(text)
        report, _ = self.final()
        self.assertEqual(report['planClosure']['action'], 'none')
        self.assertEqual(sorted(w.split(':', 1)[0] for w in report['warnings']), ['plan-closure', 'tests-gate-not-applied'])
        self.assertEqual(path.read_bytes(), text.encode('utf-8'))

    def test_author_sentences_after_the_token_are_not_removed(self):
        """D2: linią do zastąpienia jest sam token albo `final` i najwyżej dwa pola; dłuższe zdanie to tekst autora."""
        kept = ('Zamknięcie: final review w piątek po spotkaniu\n', 'Zamknięcie: finalnie po review\n',
                'Closure: final sign off by the owner\n', 'Zamknięcie: planowane na grudzień\n')
        stale = (f'Zamknięcie: final 2026-01-01 {self.OLD_SHA}\n', 'Zamknięcie: final wczoraj\n', 'Zamknięcie: final 2026-01-01 abc\n',
                 'Zamknięcie:\n', 'Closure: final\n')
        path = self.put(self.text(stamp=''.join(kept + stale)))
        report, _ = self.final()
        self.assertEqual(path.read_bytes(), self.text(stamp=self.stamp(report) + '\n' + ''.join(kept)).encode('utf-8'))

    def test_an_attempt_run_id_does_not_stamp_the_plan_of_the_base_run(self):
        """D3: `--final` przebiegu `task.2` nie dopisuje linii do planu `Przebieg: task`."""
        path = self.put(self.text())
        report = self.report('checkpoint', *self.args('closing', 'task.2'))
        self.assertEqual(path.read_bytes(), self.text().encode('utf-8'))
        self.assertEqual(report['planClosure'], {'path': None, 'action': 'none'})
        self.assertTrue([w for w in report['warnings'] if w.startswith('plan-closure:') and 'task.2' in w], report['warnings'])

    def assert_not_stamped_because_of_the_lock(self, report, path):
        found = [w for w in report.get('warnings', []) if w.startswith('plan-closure:')]
        self.assertEqual(len(found), 1, report)
        self.assertIn('.skillsync/locks', found[0])
        self.assertEqual(report['planClosure'], {'path': None, 'action': 'none'})
        self.assertIs(self.records()[-1]['final'], True)
        self.assertEqual(path.read_bytes(), self.text().encode('utf-8'))

    def test_final_while_another_writer_holds_the_plan_lock_only_warns(self):
        """W1, przeplot 1: trwa zmiana statusu (blokada zajęta), `--final` nie pisze planu i kończy się jak zwykle."""
        from skillsync_workflow import status as status_core
        path = self.put(self.text())
        with status_core.plan_status_lock(self.root):
            report, _ = self.final()
        self.assert_not_stamped_because_of_the_lock(report, path)
        report, _ = self.final(step='closing-2')   # kontrola: wolna blokada
        self.assertEqual(report['planClosure']['action'], 'added')

    def test_the_stamp_holds_the_plan_lock_so_a_status_change_cannot_cross_it(self):
        """W1, przeplot 2: w trakcie zapisu linii zmiana statusu nie dostaje blokady."""
        from skillsync_workflow import plan_closure, runs, status as status_core
        path = self.put(self.text().replace('in_progress', 'done'))
        before = path.read_bytes()
        real, seen = plan_closure.stamp_plan_closure, []

        def stamp(*args):
            with mock.patch.object(status_core, 'PLAN_STATUS_LOCK_TIMEOUT', 0.2):
                try:
                    status_core.set_doc_status(self.root, self.PLAN, 'archive')
                except ValueError as error:
                    seen.append(str(error))
            self.assertEqual(path.read_bytes(), before)
            return real(*args)
        with mock.patch.object(plan_closure, 'stamp_plan_closure', stamp):
            result, warnings = runs._stamp_plan_under_lock(self.root, 'task', 'b' * 40, '2026-11-26')
        self.assertEqual((result['action'], warnings), ('added', []))
        self.assertEqual(len(seen), 1, 'zmiana statusu przeszła w trakcie zapisu linii')
        self.assertIn('locked by another writer', seen[0])
        self.assertEqual(status_core.set_doc_status(self.root, self.PLAN, 'archive')['to'], 'archived')   # po zapisie blokada wolna
        self.assertIn(b'b' * 40, path.read_bytes())

    @needs_os_symlinks
    def test_an_unusable_lock_directory_only_warns(self):
        outside = self.base / 'outside-locks'
        outside.mkdir()
        (self.root / '.skillsync/locks').symlink_to(outside, target_is_directory=True)
        path = self.put(self.text())
        report, _ = self.final()
        self.assert_not_stamped_because_of_the_lock(report, path)
        self.assertEqual(list(outside.iterdir()), [])

    def test_the_english_run_line_binds_the_plan(self):
        path = self.put(f'{self.HEAD}Run: `task`\n{self.TAIL}')
        report, _ = self.final()
        self.assertEqual(path.read_bytes(), f'{self.HEAD}Run: `task`\n{self.stamp(report)}\n{self.TAIL}'.encode('utf-8'))

    def test_windows_line_endings_are_kept(self):
        crlf = self.text().replace('\n', '\r\n')
        path = self.put(crlf)
        report, _ = self.final()
        data = path.read_bytes()
        self.assertEqual(data, self.text(stamp=self.stamp(report) + '\n').replace('\n', '\r\n').encode('utf-8'))
        self.assertEqual(data.count(b'\n'), data.count(b'\r\n'), 'żadnego samotnego LF')

    def test_a_run_line_that_ends_the_file_without_a_newline(self):
        path = self.put(f'{self.HEAD}Przebieg: task')
        report, _ = self.final()
        self.assertEqual(path.read_bytes(), f'{self.HEAD}Przebieg: task\n{self.stamp(report)}'.encode('utf-8'))

    @needs_posix
    def test_the_file_mode_is_kept(self):
        path = self.put(self.text())
        os.chmod(path, 0o640)
        report, _ = self.final()
        self.assertEqual(report['planClosure']['action'], 'added')
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o640)

    def test_only_the_plan_with_exactly_this_run_id_is_stamped(self):
        mine = self.put(self.text())
        others = {name: self.put(self.text(run=run), f'docs/plans/{name}.md') for name, run in
                  (('longer', 'task2'), ('attempt', 'task.2'), ('other', 'other'))}
        report, _ = self.final()
        self.assertEqual(report['planClosure'], {'path': self.PLAN, 'action': 'added'})
        self.assertIn('Zamknięcie:'.encode('utf-8'), mine.read_bytes())
        for name, run in (('longer', 'task2'), ('attempt', 'task.2'), ('other', 'other')):
            self.assertEqual(others[name].read_bytes(), self.text(run=run).encode('utf-8'), name)

    def test_no_plan_is_a_warning_and_nothing_is_created(self):
        report, _ = self.final()
        self.assert_skipped(report, gate=True)
        self.assertIn('task', next(w for w in report['warnings'] if w.startswith('plan-closure:')))
        self.assertFalse((self.root / 'docs').exists())

    def test_the_plan_warning_is_added_to_the_other_final_warnings(self):
        report = self.report('checkpoint', *self.args('closing'))
        kinds = sorted(item.split(':', 1)[0] for item in report['warnings'])
        self.assertEqual(kinds, ['plan-closure', 'retro-quality-missing', 'tests-gate-not-applied'])

    def test_two_plans_of_the_run_are_both_left_alone(self):
        first = self.put(self.text())
        second = self.put(self.text(), 'docs/plans/2026-11-26-second.md')
        report, _ = self.final()
        self.assert_skipped(report, ambiguous=True)
        closure = next(item for item in report['warnings'] if item.startswith('plan-closure:'))
        for name in (self.PLAN, 'docs/plans/2026-11-26-second.md'):
            self.assertIn(name, closure)
        self.assertEqual((first.read_bytes(), second.read_bytes()), (self.text().encode('utf-8'),) * 2)

    def test_a_run_line_only_in_the_body_does_not_bind_the_plan(self):
        text = '# Plan\n\nStatus: done\n\n## Notatki\n\nPrzebieg: task\n'
        path = self.put(text)
        report, _ = self.final()
        self.assert_skipped(report)
        self.assertEqual(path.read_bytes(), text.encode('utf-8'))

    def test_a_line_that_no_reader_would_see_is_not_written(self):
        text = '# Plan\n' + 'x' * 3970 + '\nPrzebieg: task\n## Progress\n'
        self.assertLess(text.index('## Progress'), 4000)
        path = self.put(text)
        report, _ = self.final()
        self.assert_skipped(report, self.PLAN)
        self.assertEqual(path.read_bytes(), text.encode('utf-8'))

    def test_a_plan_that_is_not_utf8_is_left_alone(self):
        raw = self.text().encode('utf-8') + b'\n\xff\xfe cp1250 \xb9\n'
        path = self.put(raw)
        report, _ = self.final()
        self.assert_skipped(report, self.PLAN)
        self.assertEqual(path.read_bytes(), raw)
        self.no_leftovers()

    @needs_os_symlinks
    def test_a_symlinked_plan_is_not_followed(self):
        target = self.base / 'outside.md'
        target.write_bytes(self.text().encode('utf-8'))
        (self.root / 'docs/plans').mkdir(parents=True)
        link = self.root / self.PLAN
        link.symlink_to(target)
        report, _ = self.final()
        self.assert_skipped(report, self.PLAN, gate=True)
        self.assertTrue(link.is_symlink())
        self.assertEqual(target.read_bytes(), self.text().encode('utf-8'))

    @needs_os_symlinks
    def test_a_symlinked_plans_directory_is_not_written_through(self):
        outside = self.base / 'outside-plans'
        outside.mkdir()
        (outside / 'p.md').write_bytes(self.text().encode('utf-8'))
        (self.root / 'docs').mkdir()
        (self.root / 'docs/plans').symlink_to(outside, target_is_directory=True)
        report, _ = self.final()
        self.assert_skipped(report, gate=True)
        self.assertEqual((outside / 'p.md').read_bytes(), self.text().encode('utf-8'))

    def test_a_repository_without_head_gives_a_warning_and_no_line(self):
        self.remove_git()
        self.git('init', '-q')
        path = self.put(self.text())
        report, _ = self.final()
        self.assert_skipped(report, self.PLAN)
        self.assertEqual(path.read_bytes(), self.text().encode('utf-8'))

    @needs_mode_enforcement
    def test_a_write_error_does_not_fail_the_final_record(self):
        path = self.put(self.text())
        directory = path.parent
        os.chmod(directory, 0o500)
        self.addCleanup(os.chmod, directory, 0o700)
        report, _ = self.final()
        self.assert_skipped(report, self.PLAN)
        self.assertEqual(path.read_bytes(), self.text().encode('utf-8'))
        self.no_leftovers()

    def test_with_untracked_specs_the_line_stays_local_and_no_commit_is_asked_for(self):
        self.manifest['workflow'] = {'specs': {'tracked': False}}
        self.save()
        self.write('.gitignore', '/docs/specs/\n/docs/plans/\n')
        path = self.put(self.text())
        report, stderr = self.final()
        self.assertEqual(path.read_bytes(), self.text(stamp=self.stamp(report) + '\n').encode('utf-8'))
        self.assertEqual(report['planClosure']['action'], 'added')
        self.assertIn('local plan', stderr)
        self.assertNotIn('commit it', stderr)

    def stamped_in_process(self, **patches):
        from skillsync_workflow import plan_closure
        with mock.patch.multiple(plan_closure.os, **patches):
            return plan_closure.stamp_plan_closure(self.root, 'task', 'b' * 40, '2026-11-26')

    def test_a_failed_replace_leaves_the_old_plan_whole_and_no_temporary_file(self):
        path = self.put(self.text())
        result, warnings = self.stamped_in_process(replace=mock.Mock(side_effect=OSError('disk full')))
        self.assertEqual(result, {'path': self.PLAN, 'action': 'none'})
        self.assertTrue(len(warnings) == 1 and warnings[0].startswith('plan-closure:'), warnings)
        self.assertEqual(path.read_bytes(), self.text().encode('utf-8'))
        self.no_leftovers()

    def concurrent_writer(self, path, times):
        """`chmod` pliku tymczasowego leży między odczytem planu a podmianą: tam wstrzykujemy cudzy zapis."""
        real, done = os.chmod, []

        def chmod(target, mode):
            if len(done) < times:
                done.append(1)
                with open(path, 'ab') as handle:
                    handle.write(f'\ncudza zmiana {len(done)}'.encode('utf-8'))
            return real(target, mode)
        return chmod

    def test_a_concurrent_edit_is_kept_and_the_write_is_retried_once(self):
        path = self.put(self.text())
        result, warnings = self.stamped_in_process(chmod=self.concurrent_writer(path, 1))
        self.assertEqual((result['action'], warnings), ('added', []))
        expected = self.text(stamp=f'Zamknięcie: final 2026-11-26 {"b" * 40}\n') + '\ncudza zmiana 1'
        self.assertEqual(path.read_bytes(), expected.encode('utf-8'))
        self.no_leftovers()

    def test_a_plan_that_keeps_changing_is_not_overwritten(self):
        path = self.put(self.text())
        result, warnings = self.stamped_in_process(chmod=self.concurrent_writer(path, 99))
        self.assertEqual(result['action'], 'none')
        self.assertTrue(len(warnings) == 1 and warnings[0].startswith('plan-closure:'), warnings)
        self.assertEqual(path.read_bytes(), (self.text() + '\ncudza zmiana 1\ncudza zmiana 2').encode('utf-8'))
        self.no_leftovers()


class BenchmarkContracts(WorkflowFixture):
    def suite(self, cases):
        return self.write('suite.yaml', yaml.safe_dump({'cases': cases}))

    def test_no_run_does_not_create_storage_or_execute_command(self):
        sentinel = self.base / 'executed'
        suite = self.suite([{'id': 'plan', 'argv': [sys.executable, '-c', f'from pathlib import Path; Path({str(sentinel)!r}).touch()']}])
        report = self.report('benchmark', '--suite', suite)
        self.assertEqual(report['status'], 'NOT_RUN')
        self.assertFalse(sentinel.exists())
        self.assertFalse((self.root / '.skillsync').exists())

    def test_fresh_fixture_repeatable_output_and_expected_exit(self):
        case = {'id': 'fresh', 'fixture': {'input.txt': 'fixture input'},
                'argv': ['{python}', '-c', 'from pathlib import Path; assert not Path("created").exists(); Path("created").touch(); print(Path("input.txt").read_text()); raise SystemExit(3)'],
                'expected_exit': 3, 'expected_output': 'fixture input'}
        suite = self.suite([case, {**case, 'id': 'fresh-again'}])
        first = self.report('benchmark', '--suite', suite, '--run')
        second = self.report('benchmark', '--suite', suite, '--run')
        self.assertEqual(first['status'], 'PASS')
        self.assertEqual(first['suite_sha256'], second['suite_sha256'])
        self.assertEqual([c['output_sha256'] for c in first['cases']], [c['output_sha256'] for c in second['cases']])
        self.assertTrue(all(c['exit_code'] == 3 and c['duration_seconds'] >= 0 for c in first['cases']))
        self.assertFalse((self.root / 'created').exists())
        self.assertIsNone(first['model_scores'])
        self.assertIsNone(first['cost'])

    def test_wrong_output_exit_and_timeout_fail(self):
        suite = self.suite([
            {'id': 'output', 'argv': ['{python}', '-c', 'print("actual")'], 'expected_output': 'expected'},
            {'id': 'exit', 'argv': ['{python}', '-c', 'raise SystemExit(9)'], 'expected_exit': 0},
            {'id': 'timeout', 'argv': ['{python}', '-c', 'import time; time.sleep(5)'], 'timeout': .02}])
        report = self.report('benchmark', '--suite', suite, '--run', code=2)
        self.assertEqual(report['status'], 'BLOCKED')
        self.assertEqual([c['status'] for c in report['cases']], ['FAIL', 'FAIL', 'BLOCKED'])
        self.assertTrue(report['cases'][2]['timeout'])

    @needs_posix
    def test_interrupt_terminates_benchmark_tree(self):
        pid_file = self.root / 'benchmark-pids.json'
        suite = self.suite([{'id': 'interrupt', 'argv': ['{python}', '-c', self.sleeping_tree_script(pid_file)], 'timeout': 180}])
        self.cancel_cli_with_tree('benchmark', ['--suite', suite, '--run'], pid_file)

    def test_invalid_suites_and_fixture_traversal_are_refused_before_execution(self):
        cases = [
            [{'id': 'bad', 'argv': ['{python}', '-c', 'print(1)'], 'fixture': {'../escape': 'bad'}}],
            [{'id': 'bad', 'argv': ['{python}', '-c', 'print(1)'], 'timeout': float('nan')}],
            [{'id': 'bad', 'argv': 'echo unsafe'}],
            [{'id': 'same', 'argv': ['true']}, {'id': 'same', 'argv': ['true']}],
            []]
        for data in cases:
            with self.subTest(cases=data):
                self.rejected('benchmark', '--suite', self.suite(data), '--run')
                self.assertFalse((self.root / '.skillsync/runs').exists())
        self.assertFalse((self.base / 'escape').exists())


if __name__ == '__main__':
    unittest.main()
