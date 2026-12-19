"""CORE-2900-TGATE-OPS: the gate of the test steps for a plan outside the project (`checkpoint --plan`) and for two plans of one run."""
import hashlib
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from skillsync_workflow import quality, runs  # noqa: E402
from skillsync_workflow.testing import test_gate  # noqa: E402
from test_skillsync_workflow import WorkflowFixture  # noqa: E402
from layers_helpers import needs_os_symlinks  # noqa: E402
from test_skillsync_plan_read_b import Window  # noqa: E402

CLI = ROOT / 'skillsync'
PLAN = """# Plan: external

Status: in_progress
Przebieg: R1

## Progress

- [ ] F1.1 Code
- [ ] F1.2 [T] Tests of the code
"""
PLAN_WITHOUT_TESTS = PLAN.replace(' [T]', '')


class ExternalPlanFixture(WorkflowFixture):
    def setUp(self):
        super().setUp()
        self.write('.gitignore', '.skillsync/\n')
        self.write('proof.txt', 'x\n')
        self.init_git()
        self.external = self.base / 'ops' / 'docs' / 'plans' / '2026-12-06-external.md'
        self.external.parent.mkdir(parents=True)
        self.external.write_text(PLAN, encoding='utf-8')

    def record_path(self):
        return self.root / '.skillsync' / 'runs' / 'R1.json'

    def refused_for_the_path(self, *args):
        """A refusal (code 2) that names `--plan`, not the one of an argument the parser does not know."""
        result = self.rejected('checkpoint', *args)
        text = result.stderr + result.stdout
        self.assertEqual(result.returncode, 2, text)
        self.assertNotIn('unrecognized', text)
        self.assertIn('--plan', text)
        return result

    def record(self):
        return json.loads(self.record_path().read_text(encoding='utf-8'))

    def args(self, step, *extra, evidence=('proof.txt',)):
        out = ['--run-id', 'R1', '--step', step, '--status', 'PASS', '--next', 'n', *extra]
        return out + ['--evidence', *evidence] if evidence else out

    def run_tests(self, step='F1.2'):
        return subprocess.run([sys.executable, str(CLI), 'test-run', str(self.root), '--run', 'R1', '--step', step, '--',
                               sys.executable, '-c', "print('Ran 2 tests in 0.01s'); print('OK')"],
                              capture_output=True, text=True, timeout=120)

    def register(self, path=None, *extra):
        return self.report('checkpoint', *self.args('F1.1', '--plan', str(path or self.external), *extra))


class Registration(ExternalPlanFixture):
    def test_the_plan_is_recorded_and_the_gate_needs_a_proof_for_its_test_step(self):
        """K1."""
        result = self.register()
        plan = self.record()['plan']
        self.assertEqual(plan['path'], self.external.as_posix())
        self.assertIsInstance(plan['registered_at'], str)
        self.assertNotIn('tests-gate-not-applied', ' '.join(result.get('warnings', [])))
        refused = self.rejected('checkpoint', *self.args('F1.2'))
        self.assertIn('test step ([T])', refused.stderr + refused.stdout)
        self.assertEqual(self.run_tests().returncode, 0)
        self.report('checkpoint', *self.args('F1.2', evidence=('.skillsync/runs/R1/tests/F1.2/1.jsonl',)))

    def test_a_bad_path_is_refused_and_the_record_is_not_touched(self):
        """K2."""
        docs = self.base / 'ops' / 'docs'
        (docs / 'other').mkdir()
        (self.base / 'ops' / 'plans').mkdir()
        cases = {'missing file': docs / 'plans' / 'nothing.md',
                 'not markdown': docs / 'plans' / 'plan.txt',
                 'directory is not docs/plans': docs / 'other' / 'plan.md',
                 'plans outside docs': self.base / 'ops' / 'plans' / 'plan.md',
                 'a directory': docs / 'plans',
                 'over the size limit': docs / 'plans' / 'big.md',
                 'another run': docs / 'plans' / 'other-run.md'}
        (docs / 'plans' / 'plan.txt').write_text(PLAN, encoding='utf-8')
        (docs / 'other' / 'plan.md').write_text(PLAN, encoding='utf-8')
        (self.base / 'ops' / 'plans' / 'plan.md').write_text(PLAN, encoding='utf-8')
        (docs / 'plans' / 'big.md').write_text(PLAN + 'x' * test_gate.MAX_PLAN_BYTES, encoding='utf-8')
        (docs / 'plans' / 'other-run.md').write_text(PLAN.replace('Przebieg: R1', 'Przebieg: R2'), encoding='utf-8')
        for name, path in cases.items():
            with self.subTest(name):
                self.refused_for_the_path(*self.args('F1.1', '--plan', str(path)))
                self.assertFalse(self.record_path().exists())

    def test_a_link_is_refused(self):
        link = self.external.parent / 'link.md'
        try:
            link.symlink_to(self.external)
        except OSError:
            self.skipTest('symlinks unavailable')
        self.refused_for_the_path(*self.args('F1.1', '--plan', str(link)))
        self.assertFalse(self.record_path().exists())

    def test_the_same_path_twice_is_a_no_op_and_another_needs_replace_plan(self):
        self.register()
        first = self.record()['plan']
        self.register()
        self.assertEqual(self.record()['plan'], first)
        second = self.external.parent / '2026-12-06-second.md'
        second.write_text(PLAN, encoding='utf-8')
        self.refused_for_the_path(*self.args('F1.1', '--plan', str(second)))
        self.assertEqual(self.record()['plan'], first)
        self.register(second, '--replace-plan')
        self.assertEqual(self.record()['plan']['path'], second.as_posix())

    def test_replace_plan_needs_plan(self):
        result = self.rejected('checkpoint', *self.args('F1.1', '--replace-plan'))
        self.assertEqual(result.returncode, 2)
        self.assertNotIn('unrecognized', result.stderr + result.stdout)
        self.assertIn('--plan', result.stderr + result.stdout)

    def test_the_external_file_is_never_written(self):
        before = hashlib.sha256(self.external.read_bytes()).hexdigest()
        self.register()
        self.report('checkpoint', *self.args('F1.1', '--final'))
        self.assertEqual(hashlib.sha256(self.external.read_bytes()).hexdigest(), before)


class Findings(ExternalPlanFixture):
    def test_the_closing_reports_a_checked_test_step_without_a_proof(self):
        """K4: the label of the finding is `external:<file>`."""
        self.external.write_text(PLAN.replace('- [ ] F1.2', '- [x] F1.2'), encoding='utf-8')
        self.register()
        found = test_gate.plan_findings(self.root, only_run='R1')
        self.assertTrue(found, found)
        self.assertEqual({label for label, _reason in found}, {f'external:{self.external.name}'})
        self.assertIn('tests-not-run', ' '.join(reason for _label, reason in found))
        self.assertTrue(test_gate.plan_findings(self.root))
        self.assertEqual(test_gate.plan_findings(self.root, only_run='R2'), [])
        result = self.report('checkpoint', *self.args('F1.1', '--final'))
        self.assertTrue(any(w.startswith('test step F1.2 ([T])') or 'tests-not-run' in w for w in result['warnings']), result['warnings'])

    def test_the_closing_line_says_that_the_plan_lies_outside_the_project(self):
        """K5."""
        self.register()
        result = self.report('checkpoint', *self.args('F1.1', '--final'))
        message = f'plan-closure: the plan of run R1 lies outside the project ({self.external.name}); the Zamknięcie: line was not written'
        self.assertIn(message, result['warnings'])
        self.assertFalse(any('no plan for run' in w for w in result['warnings']), result['warnings'])

    def test_an_unreadable_registered_plan_is_said_at_every_pass(self):
        self.register()
        self.external.unlink()
        result = self.report('checkpoint', *self.args('F1.1'))
        expected = f'tests-gate-not-applied: the plan registered for run R1 ({self.external.name}) is not readable or no longer names it'
        self.assertIn(expected, result['warnings'])
        self.external.write_text(PLAN.replace('Przebieg: R1', 'Przebieg: R2'), encoding='utf-8')
        result = self.report('checkpoint', *self.args('F1.1'))
        self.assertIn(expected, result['warnings'])


class Doctor(ExternalPlanFixture):
    """MAJOR (review): the closing findings also reach a project that has no `docs/plans` at all (the usual place of a core run: its plans are in ops)."""

    def test_doctor_reads_the_external_plan_in_a_project_without_docs_plans(self):
        self.external.write_text(PLAN.replace('- [ ] F1.2', '- [x] F1.2'), encoding='utf-8')
        self.register()
        self.assertFalse((self.root / 'docs' / 'plans').exists())
        found = quality.plan_closure_findings(self.root)
        self.assertEqual([label for label, _reason in found], [f'external:{self.external.name}'], found)
        self.assertIn('tests-not-run', found[0][1])

    def test_a_run_record_that_is_not_an_object_does_not_break_the_findings(self):
        self.register()
        for content in ('[]', 'null', '"x"', '12'):
            with self.subTest(content=content):
                (self.root / '.skillsync' / 'runs' / 'BROKEN.json').write_text(content, encoding='utf-8')
                self.assertEqual(test_gate.plan_findings(self.root), [])
                self.assertEqual(test_gate.plan_findings(self.root, only_run='BROKEN'), [])


class RunLevelFindings(ExternalPlanFixture):
    """MINOR (review): a waiver and a test run belong to the run, so two plans of one run do not repeat or contradict them."""

    def setUp(self):
        super().setUp()
        self.write('docs/plans/a-first.md', PLAN_WITHOUT_TESTS)
        self.git('add', '.')
        self.git('commit', '-qm', 'internal plan')
        self.register()

    def test_a_waiver_is_reported_once(self):
        self.report('checkpoint', *self.args('F1.2', '--no-tests', 'no tests in this fixture'))
        waived = [(label, reason) for label, reason in test_gate.plan_findings(self.root, only_run='R1') if 'tests-waived' in reason]
        self.assertEqual(len(waived), 1, waived)

    def test_a_test_run_of_a_step_marked_in_another_plan_is_not_unmarked(self):
        self.assertEqual(self.run_tests().returncode, 0)
        found = [reason for _label, reason in test_gate.plan_findings(self.root, only_run='R1') if 'tests-step-not-marked' in reason]
        self.assertEqual(found, [])

    def test_the_names_in_the_ambiguity_warning_are_distinct_when_the_files_share_a_name(self):
        same = self.base / 'ops2' / 'docs' / 'plans' / 'a-first.md'
        same.parent.mkdir(parents=True)
        same.write_text(PLAN, encoding='utf-8')
        self.register(same, '--replace-plan')
        text = test_gate.ambiguity_reason(self.root, 'R1')
        self.assertIn('a-first.md, external:a-first.md', text)


class Unreadable(ExternalPlanFixture):
    def test_an_unreadable_registered_plan_is_said_also_when_an_internal_plan_names_the_run(self):
        self.write('docs/plans/a-first.md', PLAN_WITHOUT_TESTS)
        self.git('add', '.')
        self.git('commit', '-qm', 'internal plan')
        self.register()
        self.external.unlink()
        result = self.report('checkpoint', *self.args('F1.1'))
        self.assertTrue(any(w.startswith('tests-gate-not-applied: the plan registered for run R1') for w in result['warnings']), result['warnings'])

    @unittest.skipUnless(hasattr(os, 'mkfifo'), 'POSIX only: no named pipes here')
    def test_a_named_pipe_is_refused_without_hanging(self):
        fifo = self.external.parent / 'pipe.md'
        os.mkfifo(fifo)
        result = self.rejected('checkpoint', *self.args('F1.1', '--plan', str(fifo)))
        self.assertEqual(result.returncode, 2)
        self.assertNotIn('unrecognized', result.stderr + result.stdout)

    def test_a_forged_path_in_the_record_is_validated_again_when_read(self):
        """The record is a local file: a hand-edited `plan.path` does not skip the conditions of `--plan`."""
        self.register()
        elsewhere = self.base / 'notes.md'
        elsewhere.write_text(PLAN.replace('- [ ] F1.2', '- [x] F1.2'), encoding='utf-8')
        record = self.record()
        record['plan']['path'] = elsewhere.as_posix()
        self.record_path().write_text(json.dumps(record), encoding='utf-8')
        self.assertEqual(test_gate.plan_findings(self.root, only_run='R1'), [])
        self.assertEqual(test_gate.test_steps_of_run(self.root, 'R1'), [])


class TwoPlans(ExternalPlanFixture):
    def setUp(self):
        super().setUp()
        self.write('docs/plans/a-first.md', PLAN_WITHOUT_TESTS)
        self.write('docs/plans/b-second.md', PLAN)
        self.git('add', '.')
        self.git('commit', '-qm', 'two plans')

    def test_the_test_steps_of_all_plans_are_summed(self):
        """K3."""
        self.assertEqual(test_gate.test_steps_of_run(self.root, 'R1'), ['F1.2'])
        refused = self.rejected('checkpoint', *self.args('F1.2'))
        self.assertIn('test step ([T])', refused.stderr + refused.stdout)

    def test_a_pass_warns_that_the_plan_is_ambiguous(self):
        result = self.report('checkpoint', *self.args('F1.1'))
        ambiguous = [w for w in result['warnings'] if w.startswith('tests-gate-ambiguous: more than one plan names run R1 (')]
        self.assertEqual(len(ambiguous), 1, result['warnings'])
        self.assertIn('a-first.md', ambiguous[0])
        self.assertIn('b-second.md', ambiguous[0])

    def test_an_internal_and_an_external_plan_are_both_checked(self):
        self.git('rm', '-q', 'docs/plans/b-second.md')
        self.git('commit', '-qm', 'one plan')
        self.assertEqual(test_gate.test_steps_of_run(self.root, 'R1'), [])
        self.register()
        self.assertEqual(test_gate.test_steps_of_run(self.root, 'R1'), ['F1.2'])
        result = self.report('checkpoint', *self.args('F1.1'))
        self.assertTrue(any(w.startswith('tests-gate-ambiguous') for w in result['warnings']), result['warnings'])


class Compatibility(ExternalPlanFixture):
    def test_a_run_without_the_key_behaves_as_before(self):
        """K6: one plan in docs/plans, no `plan` key: no new warning."""
        self.write('docs/plans/only.md', PLAN)
        self.git('add', '.')
        self.git('commit', '-qm', 'plan')
        result = self.report('checkpoint', *self.args('F1.1'))
        self.assertEqual(result.get('warnings', []), [])
        self.assertNotIn('plan', self.record())

    def test_a_record_with_the_key_survives_a_read_and_a_write_of_the_old_code(self):
        """K7: 2.8.0 ignores the key and keeps it (`_read` validates only `schema_version` and `checkpoints`)."""
        self.register()
        path = self.record_path()
        data = runs._read(path)
        self.assertIn('plan', data)
        runs._write(path, data)
        self.assertEqual(runs._read(path)['plan']['path'], self.external.as_posix())
        self.assertEqual(test_gate.plan_findings(self.root), [])


@needs_os_symlinks
class PlanReadsThroughDocOpen(ExternalPlanFixture):
    """K3 of MERGE-2900: every plan the gate reads (docs/plans and the registered one) is read through `doc_open`; a plan swapped for a link
    right before it is opened gives nothing from the file the link points to. Each case has a positive control (the same content as a regular
    file is seen), so a negative result proves something."""

    CHECKED = PLAN.replace('# Plan: external', '# Plan: CANARYOUTSIDE').replace('- [ ] F1.2', '- [x] F1.2')

    def setUp(self):
        super().setUp()
        self.base = self.base.resolve()   # `Window` compares spelled paths and `doc_open` opens the real one (macOS /private, Windows 8.3 names)
        self.root, self.external = self.base / 'project', self.base / self.external.relative_to(self.external.parents[3])
        self.outside = self.base / 'outside.md'
        self.outside.write_text(self.CHECKED, encoding='utf-8')

    def swap(self, target):
        spare = target.with_name('spare.md.tmp')
        spare.symlink_to(self.outside)
        os.replace(spare, target)

    def check(self, target, call, seen):
        """Positive control on a regular file, then the same call with the file swapped for a link at its open."""
        target.write_text(self.CHECKED, encoding='utf-8')
        self.assertTrue(seen(call()), 'positive control: the content of a regular plan must be seen')
        target.write_text(PLAN, encoding='utf-8')
        with Window(target, lambda: self.swap(target)) as window:
            try:
                value = call()
            except ValueError:
                value = None
        self.assertTrue(window.fired, 'the swap did not happen, the case proves nothing')
        self.assertTrue(target.is_symlink())
        self.assertFalse(value is not None and seen(value), 'the content of the file behind the link is seen')

    def test_a_plan_of_docs_plans(self):
        target = self.root / 'docs' / 'plans' / 'inside.md'
        target.parent.mkdir(parents=True)
        self.check(target, lambda: test_gate.plans_for_run(self.root, 'R1'), lambda found: 'CANARYOUTSIDE' in json.dumps(found))

    def test_the_findings_of_a_plan_of_docs_plans(self):
        target = self.root / 'docs' / 'plans' / 'inside.md'
        target.parent.mkdir(parents=True)
        self.check(target, lambda: test_gate.plan_findings(self.root, 'R1'), lambda found: any('tests-not-run' in reason for _label, reason in found))

    def test_the_registered_plan(self):
        self.check(self.external, lambda: test_gate.validate_plan_file(self.external, 'R1'), lambda value: 'CANARYOUTSIDE' in value[1])

    def test_the_findings_of_the_registered_plan(self):
        self.assertEqual(self.register().get('status'), 'PASS')
        self.check(self.external, lambda: test_gate.plan_findings(self.root, 'R1'), lambda found: any('tests-not-run' in reason for _label, reason in found))


if __name__ == '__main__':
    unittest.main()
