"""Klucz `workflow.escalation` (CORE-2110-ESCALATE, E1): walidator i odczyt reguł."""
import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from skillsync_workflow.escalation import (  # noqa: E402
    EFFORTS, escalation_info, escalation_rules, validate_escalation)
from skillsync_workflow import escalation, runs  # noqa: E402
import subprocess  # noqa: E402
from tests.test_skillsync_workflow import CLI, WorkflowFixture  # noqa: E402


def manifest_with(value):
    return {'workflow': {'escalation': value}}


def errors_of(value):
    errors, warnings = validate_escalation(manifest_with(value))
    assert warnings == []
    return errors


class MissingKeyTests(unittest.TestCase):
    def test_missing_key_is_off_and_valid(self):
        for manifest in ({}, None, {'workflow': {}}, {'workflow': None}, {'workflow': 'x'}, {'workflow': ['escalation']}):
            self.assertEqual(validate_escalation(manifest), ([], []), manifest)
            self.assertEqual(escalation_rules(manifest), [], manifest)
            self.assertEqual(escalation_info(manifest), {'enabled': False, 'rules': []}, manifest)


class ValidRulesTests(unittest.TestCase):
    def test_full_example_from_the_spec(self):
        value = [{'role': 'implementer', 'cause_key': 'wrong-assumption', 'after': 2, 'model': 'opus', 'effort': 'high'},
                 {'after': 3, 'effort': 'xhigh'}]
        self.assertEqual(errors_of(value), [])
        self.assertEqual(escalation_rules(manifest_with(value)), [
            {'role': 'implementer', 'cause_key': 'wrong-assumption', 'after': 2, 'model': 'opus', 'effort': 'high'},
            {'role': None, 'cause_key': None, 'after': 3, 'model': None, 'effort': 'xhigh'}])
        self.assertTrue(escalation_info(manifest_with(value))['enabled'])

    def test_only_model_or_only_effort(self):
        self.assertEqual(errors_of([{'after': 2, 'model': 'claude-opus-5-5'}]), [])
        for effort in EFFORTS:
            self.assertEqual(errors_of([{'after': 2, 'effort': effort}]), [], effort)

    def test_cause_key_bounds(self):
        self.assertEqual(errors_of([{'after': 2, 'effort': 'high', 'cause_key': 'a' * 48}]), [])
        self.assertEqual(len(errors_of([{'after': 2, 'effort': 'high', 'cause_key': 'a' * 49}])), 1)

    def test_manifest_order_is_kept(self):
        value = [{'after': 3, 'effort': 'high'}, {'after': 2, 'effort': 'low'}]
        self.assertEqual([r['after'] for r in escalation_rules(manifest_with(value))], [3, 2])


class InvalidKeyTests(unittest.TestCase):
    def test_wrong_container(self):
        for value in (None, 'x', 5, True, {'after': 2, 'effort': 'high'}):
            errors = errors_of(value)
            self.assertEqual(len(errors), 1, repr(value))
            self.assertTrue(errors[0].startswith('workflow.escalation:'), repr(value))
            info = escalation_info(manifest_with(value))
            self.assertEqual((info['enabled'], info['rules'], info['error']), (False, [], errors[0]))
            self.assertEqual(escalation_rules(manifest_with(value)), [])

    def test_empty_list(self):
        self.assertEqual(len(errors_of([])), 1)

    def test_rule_not_a_mapping(self):
        for rule in (None, 'x', 3, ['after']):
            errors = errors_of([rule])
            self.assertEqual(len(errors), 1, repr(rule))
            self.assertTrue(errors[0].startswith('workflow.escalation[0]'), repr(rule))

    def test_after_must_be_an_integer_at_least_two(self):
        for after in (1, 0, -1, 2.0, '2', True, None, [2]):
            errors = errors_of([{'after': after, 'effort': 'high'}])
            self.assertEqual(len(errors), 1, repr(after))
            self.assertIn('.after', errors[0], repr(after))
        self.assertEqual(len(errors_of([{'effort': 'high'}])), 1)

    def test_model_and_effort_values(self):
        for model in ('', '  ', None, 5, ['opus']):
            errors = errors_of([{'after': 2, 'model': model, 'effort': 'high'}])
            self.assertTrue(any('.model' in e for e in errors), repr(model))
        for model in ('x; y', 'opus pro', 'a' * 101, 'opus\n', 'model<1>'):   # `;` splits a Cockpit line; bounded, no space
            errors = errors_of([{'after': 2, 'model': model}])
            self.assertTrue(any('.model' in e for e in errors), repr(model))
            self.assertFalse(any(model in e for e in errors if model.strip()), errors)
        for model in ('opus', 'claude-opus-5-5', 'opus[1m]', 'org/model:tag', 'gpt-5.2', 'a' * 100):
            self.assertEqual(errors_of([{'after': 2, 'model': model}]), [], model)
        for effort in ('High', 'HIGH', 'ultra', '', None, 3, ['high']):
            errors = errors_of([{'after': 2, 'effort': effort, 'model': 'opus'}])
            self.assertTrue(any('.effort' in e for e in errors), repr(effort))

    def test_one_of_model_and_effort_is_required(self):
        errors = errors_of([{'after': 2}])
        self.assertEqual(len(errors), 1)
        self.assertIn('at least one of model and effort', errors[0])

    def test_role_and_cause_key_values(self):
        for role in ('', ' ', None, 7):
            self.assertTrue(any('.role' in e for e in errors_of([{'after': 2, 'effort': 'low', 'role': role}])), repr(role))
        for cause in ('', 'Wrong', '-x', 'a b', 'a_b', None, 5):
            self.assertTrue(any('.cause_key' in e for e in errors_of([{'after': 2, 'effort': 'low', 'cause_key': cause}])), repr(cause))

    def test_unknown_rule_key_is_an_error(self):
        errors = errors_of([{'after': 2, 'effort': 'high', 'modell': 'opus'}])
        self.assertEqual(len(errors), 1)
        self.assertIn('unknown rule key', errors[0])

    def test_every_rule_is_checked_with_its_index(self):
        errors = errors_of([{'after': 2, 'effort': 'high'}, {'after': 1, 'effort': 'high'}, {'after': 2}])
        self.assertEqual(len(errors), 2)
        self.assertTrue(errors[0].startswith('workflow.escalation[1]'))
        self.assertTrue(errors[1].startswith('workflow.escalation[2]'))

    def test_messages_never_contain_the_offending_value(self):
        secret = 'sekretna-wartosc'
        for rule in ({'after': 2, 'effort': secret}, {'after': 2, 'cause_key': secret + '!', 'effort': 'low'},
                     {'after': secret, 'effort': 'low'}, {'after': 2, 'effort': 'low', secret: 1}):
            for message in errors_of([rule]):
                self.assertNotIn(secret, message)

    def test_invalid_rule_turns_the_whole_key_off(self):
        value = [{'after': 2, 'effort': 'high'}, {'after': 1, 'effort': 'high'}]
        self.assertEqual(escalation_rules(manifest_with(value)), [])
        self.assertFalse(escalation_info(manifest_with(value))['enabled'])


class ReadOnlyTests(unittest.TestCase):
    def test_input_is_not_modified(self):
        value = [{'after': 2, 'effort': 'high'}]
        manifest = manifest_with(value)
        escalation_rules(manifest)
        escalation_info(manifest)
        validate_escalation(manifest)
        self.assertEqual(manifest, {'workflow': {'escalation': [{'after': 2, 'effort': 'high'}]}})


class DoctorTests(WorkflowFixture):
    """E1b: `doctor` reports an invalid `workflow.escalation` as an error, stays silent for a valid or a missing key."""

    BAD = ('', None, 'high', {'after': 2, 'effort': 'high'}, [], [{'after': 2}], [{'after': 0, 'effort': 'high'}], [{'after': 2, 'effort': 'ultra'}], [5])

    def findings(self, report):
        return [(f['level'], f['reason']) for f in report['findings'] if 'workflow.escalation' in f['reason']]

    def test_a_bad_key_is_an_error_of_doctor(self):
        for value in self.BAD:
            with self.subTest(value=value):
                self.manifest['workflow']['escalation'] = value
                self.save()
                report = self.report('doctor', code=1)
                self.assertEqual(report['status'], 'FAIL')
                self.assertEqual([level for level, _ in self.findings(report)][:1], ['error'])

    def test_a_valid_or_missing_key_is_silent(self):
        self.assertEqual(self.findings(self.report('doctor')), [])
        self.manifest['workflow']['escalation'] = [{'role': 'implementer', 'after': 2, 'model': 'opus', 'effort': 'high'}, {'after': 3, 'effort': 'xhigh'}]
        self.save()
        report = self.report('doctor')
        self.assertEqual((report['status'], self.findings(report)), ('PASS', []))

    def test_the_message_never_quotes_the_value(self):
        self.manifest['workflow']['escalation'] = [{'after': 2, 'effort': 'sekretna-wartosc'}]
        self.save()
        self.assertNotIn('sekretna-wartosc', repr(self.findings(self.report('doctor', code=1))))



def rule(after, role=None, cause_key=None, model=None, effort=None):
    return {'role': role, 'cause_key': cause_key, 'after': after, 'model': model, 'effort': effort}


def count_of(value):
    assert isinstance(value, int) and not isinstance(value, bool), value   # the contract: counts are integers
    return value


class ChooseRuleTests(unittest.TestCase):
    """E2, K2: wybór reguły dla licznika porażek."""

    def test_stop_threshold_is_three(self):
        self.assertEqual(escalation.STOP_AFTER, 3)

    def test_stop_ceiling_is_one_past_the_largest_matching_after(self):
        """Decision of 22.12 11:54: stop at max(3, 1 + the largest `after` of the matching rules)."""
        cases = [([], 3), ([rule(2, effort='high')], 3), ([rule(2, effort='high'), rule(3, effort='xhigh')], 4),
                 ([rule(5, effort='max')], 6)]
        for rules, ceiling in cases:
            with self.subTest(rules=rules):
                self.assertEqual(escalation.stop_after(rules), ceiling)
                self.assertFalse(escalation.is_stop(rules, ceiling - 1, False))
                self.assertTrue(escalation.is_stop(rules, ceiling, False))
                self.assertTrue(escalation.is_stop(rules, ceiling + 3, False))
                self.assertFalse(escalation.is_stop(rules, ceiling, True))   # a step closed PASS never stops

    def test_after_five_runs_three_and_four_without_a_rule_five_with_it_and_stops_at_six(self):
        rules = [rule(5, effort='max')]
        for failures, index, stop in ((3, None, False), (4, None, False), (5, 0, False), (6, 0, True)):
            with self.subTest(failures=failures):
                self.assertEqual(escalation.choose_rule(rules, failures)[0], index)
                self.assertEqual(escalation.is_stop(rules, failures, False), stop)

    def test_only_rules_that_match_role_and_cause_key_lift_the_ceiling(self):
        rules = [rule(5, role='implementer', effort='max'), rule(4, cause_key='k-one', effort='high')]
        self.assertEqual(escalation.stop_after(rules), 3)
        self.assertEqual(escalation.stop_after(rules, role='implementer'), 6)
        self.assertEqual(escalation.stop_after(rules, cause_key='k-one'), 5)
        self.assertEqual(escalation.stop_after(rules, role='reviewer', cause_key='other'), 3)

    def test_no_rules_or_below_every_threshold(self):
        self.assertEqual(escalation.choose_rule([], 5), (None, None))
        self.assertEqual(escalation.choose_rule([rule(2, effort='high')], 1), (None, None))
        self.assertEqual(escalation.choose_rule([rule(2, effort='high')], 0), (None, None))

    def test_thresholds_two_and_three(self):
        rules = [rule(2, model='opus', effort='high'), rule(3, effort='xhigh')]
        self.assertEqual(escalation.choose_rule(rules, 2), (0, rules[0]))
        self.assertEqual(escalation.choose_rule(rules, 3), (1, rules[1]))
        self.assertEqual(escalation.choose_rule(rules, 7), (1, rules[1]))

    def test_the_largest_after_wins_regardless_of_manifest_order(self):
        rules = [rule(3, effort='xhigh'), rule(2, effort='low')]
        self.assertEqual(escalation.choose_rule(rules, 3), (0, rules[0]))
        self.assertEqual(escalation.choose_rule(rules, 2), (1, rules[1]))

    def test_a_tie_goes_to_the_later_rule(self):
        rules = [rule(2, effort='low'), rule(2, effort='max'), rule(2, model='m')]
        self.assertEqual(escalation.choose_rule(rules, 2), (2, rules[2]))
        self.assertEqual(escalation.choose_rule(rules[:2], 4), (1, rules[1]))

    def test_role_filter(self):
        rules = [rule(2, role='implementer', effort='high'), rule(3, effort='xhigh')]
        self.assertEqual(escalation.choose_rule(rules, 2, role='implementer'), (0, rules[0]))
        self.assertEqual(escalation.choose_rule(rules, 2, role='reviewer'), (None, None))
        self.assertEqual(escalation.choose_rule(rules, 2), (None, None))      # reguła z rolą nie pasuje bez roli
        self.assertEqual(escalation.choose_rule(rules, 3), (1, rules[1]))
        self.assertEqual(escalation.choose_rule(rules, 3, role='reviewer'), (1, rules[1]))

    def test_cause_key_filter(self):
        rules = [rule(2, cause_key='wrong-assumption', effort='high'), rule(2, effort='low')]
        self.assertEqual(escalation.choose_rule(rules, 2, cause_key='wrong-assumption'), (1, rules[1]))   # remis: późniejsza
        rules = [rule(2, effort='low'), rule(2, cause_key='wrong-assumption', effort='high')]
        self.assertEqual(escalation.choose_rule(rules, 2, cause_key='wrong-assumption'), (1, rules[1]))
        self.assertEqual(escalation.choose_rule(rules, 2, cause_key='other'), (0, rules[0]))
        self.assertEqual(escalation.choose_rule(rules, 2), (0, rules[0]))
        self.assertEqual(escalation.choose_rule(rules[1:], 2), (None, None))

    def test_role_and_cause_key_together(self):
        rules = [rule(2, role='implementer', cause_key='k', effort='high'), rule(2, role='implementer', effort='low')]
        self.assertEqual(escalation.choose_rule(rules, 2, role='implementer', cause_key='k'), (1, rules[1]))
        self.assertEqual(escalation.choose_rule(rules[:1], 2, role='implementer', cause_key='x'), (None, None))
        self.assertEqual(escalation.choose_rule(rules[:1], 2, role='implementer', cause_key='k'), (0, rules[0]))

    def test_the_rules_are_not_modified(self):
        rules = [rule(2, effort='high'), rule(3, effort='low')]
        before = json.dumps(rules)
        escalation.choose_rule(rules, 3)
        self.assertEqual(json.dumps(rules), before)


RUN = '2026-12-22-escalate'
RUN_DIR = f'.skillsync/runs/{RUN}'
RECORDS = f'.skillsync/runs/{RUN}.json'
LOG = f'{RUN_DIR}/checkpoints.md'
EVIDENCE = '.skillsync/evidence/result.log'
NOTE_LINE = re.compile(r'^- [0-2][0-9]:[0-5][0-9] eskalacja: ')
RULES = [{'role': 'implementer', 'cause_key': 'wrong-assumption', 'after': 2, 'model': 'opus', 'effort': 'high'},
         {'after': 3, 'effort': 'xhigh'}]


class EscalateFixture(WorkflowFixture):
    def setUp(self):
        super().setUp()
        self.write('tracked.txt', 'baseline')
        self.init_git()
        self.write(EVIDENCE, 'Ran 1 test\nOK\n')

    def enable(self, rules=RULES):
        self.manifest['workflow']['escalation'] = rules
        self.save()

    def record(self, step, status, *extra):
        args = ['--run-id', RUN, '--step', step, '--status', status, '--next', 'n', *extra]
        if status == 'PASS' and '--evidence' not in extra:
            args += ['--evidence', EVIDENCE]
        result = self.cli('checkpoint', *args)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def fails(self, step, count, key=None, status='FAIL'):
        for _ in range(count):
            self.record(step, status, *(('--cause-key', key) if key else ()))

    def stored(self):
        return json.loads((self.root / RECORDS).read_text(encoding='utf-8'))['checkpoints']

    def escalate(self, step='S1', *extra, code=0):
        return self.report('escalate', '--run', RUN, '--step', step, *extra, code=code)

    def snapshot(self):
        base = self.root / '.skillsync'
        return {str(p.relative_to(base)): p.read_bytes() for p in sorted(base.rglob('*')) if p.is_file()}


class StepFailuresTests(EscalateFixture):
    """E2, K3: `runs.step_failures` zgodne z `_is_problem` i `_classify_run`."""

    def failures_of(self, step):
        return runs.step_failures(self.stored(), step)

    def test_each_problem_kind_is_counted(self):
        self.record('S1', 'FAIL')
        self.assertEqual(count_of(self.failures_of('S1')['failures']), 1)
        self.record('S2', 'BLOCKED')
        self.assertEqual(count_of(self.failures_of('S2')['failures']), 1)
        self.record('S3', 'NOT_RUN')
        self.assertEqual(count_of(self.failures_of('S3')['failures']), 1)
        self.record('S4', 'PASS', '--attempt', '2')
        self.assertEqual(count_of(self.failures_of('S4')['failures']), 1)
        self.record('S5', 'PASS')
        result = self.failures_of('S5')
        self.assertEqual((count_of(result['failures']), result['passed'], result['last_status']), (0, True, 'PASS'))

    def test_a_repeat_of_the_step_is_a_problem_even_without_a_failure_status(self):
        self.record('S1', 'PASS')
        self.record('S1', 'PASS')
        result = self.failures_of('S1')
        self.assertEqual((count_of(result['records']), count_of(result['failures'])), (2, 1))

    def test_a_step_closed_with_pass_after_failures_keeps_them(self):
        self.fails('S1', 2, 'wrong-assumption')
        self.record('S1', 'PASS')
        result = self.failures_of('S1')
        self.assertEqual((count_of(result['failures']), result['passed'], result['last_status']), (3, True, 'PASS'))
        self.assertEqual(result['cause_key'], 'wrong-assumption')

    def test_cause_key_comes_from_the_last_problem_record_that_has_one(self):
        self.record('S1', 'FAIL', '--cause-key', 'first-key')
        self.record('S1', 'FAIL', '--cause-key', 'second-key')
        self.record('S1', 'FAIL')
        result = self.failures_of('S1')
        self.assertEqual((count_of(result['failures']), result['cause_key'], result['last_status']), (3, 'second-key', 'FAIL'))
        self.record('S2', 'FAIL')
        self.assertIsNone(self.failures_of('S2')['cause_key'])

    def test_other_steps_and_unknown_steps_do_not_count(self):
        self.fails('S1', 3)
        self.record('S2', 'PASS')
        result = self.failures_of('S2')
        self.assertEqual((count_of(result['records']), count_of(result['failures'])), (1, 0))
        none = self.failures_of('S9')
        self.assertEqual((count_of(none['records']), count_of(none['failures']), none['passed'], none['cause_key']), (0, 0, False, None))

    def test_problem_in_classify_run_exactly_when_failures_are_positive(self):
        scenarios = [[('A', 'PASS', ()), ('B', 'FAIL', ()), ('C', 'BLOCKED', ()), ('D', 'NOT_RUN', ()), ('E', 'PASS', ('--attempt', '3'))],
                     [('A', 'FAIL', ()), ('A', 'PASS', ()), ('B', 'PASS', ()), ('B', 'PASS', ()), ('C', 'PASS', ())],
                     [('A', 'FAIL', ('--cause-key', 'k')), ('A', 'FAIL', ()), ('B', 'PASS', ()), ('C', 'NOT_RUN', ()), ('C', 'PASS', ())]]
        for number, scenario in enumerate(scenarios):
            with self.subTest(scenario=number):
                path = self.root / '.skillsync'
                if path.exists():
                    import shutil
                    shutil.rmtree(path)
                    self.write(EVIDENCE, 'Ran 1 test\nOK\n')
                for step, status, extra in scenario:
                    self.record(step, status, *extra)
                records = self.stored()
                _, steps = runs._classify_run(None, records)
                for name, info in steps.items():
                    self.assertEqual(info['problem'], count_of(runs.step_failures(records, name)['failures']) > 0, name)


class EscalateCommandTests(EscalateFixture):
    """E2, K2-K4: polecenie `escalate`."""

    def test_without_the_key_it_is_off_and_never_writes(self):
        self.fails('S1', 3)
        before = self.snapshot()
        for extra in ((), ('--note',)):
            data = self.escalate('S1', *extra)
            self.assertEqual((data['status'], data['enabled'], data['rule'], data['model'], data['effort']), ('NOT_RUN', False, None, None, None))
            self.assertEqual((data['failures'], data['step'], data['noted']), (3, 'S1', False))
            self.assertTrue(data['stop'])
        self.assertEqual(self.snapshot(), before)

    def test_without_the_key_stop_needs_three_failures_and_no_pass(self):
        self.fails('S1', 2)
        self.assertFalse(self.escalate('S1')['stop'])
        self.fails('S2', 2)
        self.record('S2', 'PASS')
        self.assertFalse(self.escalate('S2')['stop'])

    def test_without_the_key_a_missing_run_or_step_is_off_with_exit_0(self):
        for run, step in (('2026-01-01-missing', 'S1'), (RUN, 'S9')):
            with self.subTest(run=run, step=step):
                if run == RUN:
                    self.fails('S1', 1)
                before = self.snapshot() if (self.root / '.skillsync').exists() else None
                data = self.report('escalate', '--run', run, '--step', step, '--note')
                self.assertEqual((data['status'], data['enabled'], data['records'], data['failures'], data['stop'], data['noted']),
                                 ('NOT_RUN', False, 0, 0, False, False))
                if before is not None:
                    self.assertEqual(self.snapshot(), before)
        self.assertFalse((self.root / '.skillsync/runs/2026-01-01-missing').exists())

    def test_a_pass_in_the_middle_does_not_close_the_step(self):
        """K3 and the decision of 22.12 11:54: only the last record PASS closes the step; new failures after it stop again."""
        self.fails('S1', 2)
        self.record('S1', 'PASS')
        data = self.escalate('S1')
        self.assertEqual((data['failures'], data['stop']), (3, False))
        self.fails('S1', 1)
        data = self.escalate('S1')
        self.assertEqual((data['failures'], data['stop']), (4, True))
        self.enable([{'after': 2, 'effort': 'high'}])
        self.assertTrue(self.escalate('S1')['stop'])

    def test_thresholds_two_and_three(self):
        self.enable()
        self.fails('S1', 1)
        data = self.escalate('S1')
        self.assertEqual((data['status'], data['enabled'], data['failures'], data['rule'], data['model'], data['effort']),
                         ('PASS', True, 1, None, None, None))
        self.fails('S1', 1)
        data = self.escalate('S1')       # reguła 0 ma rolę i klucz: bez nich nie pasuje
        self.assertEqual((data['failures'], data['rule']), (2, None))
        data = self.escalate('S1', '--role', 'implementer')
        self.assertEqual((data['rule'], data['role']), (None, 'implementer'))
        self.fails('S1', 1)
        data = self.escalate('S1')
        self.assertEqual((data['failures'], data['rule'], data['model'], data['effort']), (3, 1, None, 'xhigh'))

    def test_role_and_cause_key_narrow_the_rule(self):
        self.enable()
        self.fails('S1', 2, 'wrong-assumption')
        data = self.escalate('S1', '--role', 'implementer')
        self.assertEqual((data['rule'], data['model'], data['effort'], data['cause_key'], data['role']),
                         (0, 'opus', 'high', 'wrong-assumption', 'implementer'))
        self.assertIsNone(self.escalate('S1', '--role', 'reviewer')['rule'])
        self.fails('S2', 2, 'other-cause')
        self.assertIsNone(self.escalate('S2', '--role', 'implementer')['rule'])

    def test_counter_follows_is_problem_for_every_kind(self):
        self.enable([{'after': 2, 'effort': 'high'}])
        self.record('S1', 'FAIL')
        self.record('S1', 'BLOCKED')
        self.assertEqual(self.escalate('S1')['failures'], 2)
        self.record('S2', 'NOT_RUN')
        self.record('S2', 'PASS', '--attempt', '2')
        data = self.escalate('S2')
        self.assertEqual((data['failures'], data['rule'], data['effort']), (2, 0, 'high'))
        self.record('S3', 'PASS')
        self.assertEqual(self.escalate('S3')['failures'], 0)

    def test_a_step_closed_with_pass_counts_failures_but_never_stops(self):
        self.enable([{'after': 2, 'effort': 'high'}])
        self.fails('S1', 3)
        self.record('S1', 'PASS')
        data = self.escalate('S1')
        self.assertEqual(data['failures'], 4)
        self.assertFalse(data['stop'])

    def test_stop_without_a_rule_that_reaches_the_threshold(self):
        self.enable([{'after': 2, 'effort': 'high'}])
        self.fails('S1', 2)
        self.assertFalse(self.escalate('S1')['stop'])
        self.fails('S1', 1)
        data = self.escalate('S1')
        self.assertEqual((data['failures'], data['rule'], data['stop']), (3, 0, True))

    def test_a_rule_with_after_three_lifts_the_stop(self):
        self.enable([{'after': 2, 'effort': 'high'}, {'after': 3, 'effort': 'xhigh'}])
        self.fails('S1', 3)
        data = self.escalate('S1')
        self.assertEqual((data['failures'], data['rule'], data['stop']), (3, 1, False))
        self.fails('S1', 1)
        data = self.escalate('S1')       # reguła after 3 opłaca próbę 4; przy 4 porażkach stop
        self.assertEqual((data['failures'], data['stop']), (4, True))
        self.enable([{'after': 5, 'effort': 'max'}])
        data = self.escalate('S1')       # sufit 6: przy 4 porażkach jeszcze bez reguły i bez stop
        self.assertEqual((data['failures'], data['rule'], data['stop']), (4, None, False))
        self.fails('S1', 1)
        self.assertEqual((self.escalate('S1')['rule'], self.escalate('S1')['stop']), (0, False))
        self.fails('S1', 1)
        data = self.escalate('S1')
        self.assertEqual((data['failures'], data['rule'], data['stop']), (6, 0, True))

    def test_a_rule_for_another_role_does_not_lift_the_stop(self):
        self.enable([{'role': 'implementer', 'after': 3, 'effort': 'high'}])
        self.fails('S1', 3)
        self.assertTrue(self.escalate('S1')['stop'])
        self.assertFalse(self.escalate('S1', '--role', 'implementer')['stop'])

    def test_the_manifest_option_is_used(self):
        self.fails('S1', 2)
        outside = self.base / 'outside.yaml'
        import yaml
        outside.write_text(yaml.safe_dump({'workflow': {'escalation': [{'after': 2, 'effort': 'high'}]}}), encoding='utf-8')
        data = self.escalate('S1', '--manifest', outside)
        self.assertEqual((data['enabled'], data['rule'], data['effort']), (True, 0, 'high'))

    def test_a_bad_key_or_a_missing_run_is_blocked(self):
        self.fails('S1', 2)
        self.enable([{'after': 2, 'effort': 'ultra'}])
        before = self.snapshot()
        data = self.escalate('S1', '--note', code=2)
        self.assertEqual(data['status'], 'BLOCKED')
        self.assertIs(data['noted'], False)
        self.assertEqual(self.snapshot(), before)
        self.enable()
        for extra in ((), ('--note',)):
            result = self.cli('escalate', '--run', '2026-01-01-missing', '--step', 'S1', '--json', *extra)   # the fixture adds --json anyway
            self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
            self.assertNotIn('Traceback', result.stderr)
            data = json.loads(result.stdout)
            self.assertEqual((data['status'], data['enabled'], data['noted']), ('BLOCKED', False, False))
            self.assertIn('No records of run 2026-01-01-missing', data['reason'])
        self.assertFalse((self.root / '.skillsync/runs/2026-01-01-missing').exists())

    def test_a_missing_step_or_a_bad_id_is_blocked_with_the_option_name(self):
        self.enable()
        self.fails('S1', 1)
        before = self.snapshot()
        for args, reason in ((('--run', RUN, '--step', 'S9'), f'No records of step S9 in run {RUN}'),
                             (('--run', RUN, '--step', '../S1'), '--step'),
                             (('--run', '../runs', '--step', 'S1'), '--run')):
            with self.subTest(args=args):
                data = self.report('escalate', *args, '--note', code=2)
                self.assertEqual((data['status'], data['enabled'], data['noted']), ('BLOCKED', False, False))
                self.assertIn(reason, data['reason'])
                self.assertNotIn('--run-id', data['reason'])
        self.assertEqual(self.snapshot(), before)

    def test_every_string_of_the_answer_is_redacted(self):
        token = 'gh' + 'p_' + 'Ab1' * 12   # built at run time: no literal token in the source
        self.enable()
        self.fails('S1', 2)
        for args, code in ((('--step', 'S1', '--role', token), 0), (('--step', 'S9', '--role', token), 2)):
            with self.subTest(code=code):
                result = self.cli('escalate', '--run', RUN, *args)
                self.assertEqual(result.returncode, code, result.stdout + result.stderr)
                self.assertNotIn(token, result.stdout + result.stderr)
                self.assertIn('[REDACTED]', json.loads(result.stdout)['role'])

    def plain(self, *args):
        """The command without --json (the fixture's `cli` always adds it)."""
        return subprocess.run([sys.executable, str(CLI), 'escalate', str(self.root), '--run', RUN, *map(str, args)],
                              capture_output=True, text=True, timeout=20, cwd=self.root)

    def test_text_output_without_json(self):
        self.fails('S1', 2)
        result = self.plain('--step', 'S1')
        self.assertEqual((result.returncode, result.stdout.splitlines()), (0, ['NOT_RUN: S1 failures=2 stop=no (workflow.escalation is off)']))
        self.enable([{'after': 2, 'effort': 'high'}])
        result = self.plain('--step', 'S1')
        self.assertEqual((result.returncode, result.stdout.splitlines()), (0, ['PASS: S1 failures=2 stop=no', 'rule=0 model=- effort=high']))
        before = self.snapshot()
        result = self.plain('--step', 'S9', '--note')
        self.assertEqual((result.returncode, result.stdout), (2, ''))
        self.assertIn(f'skillsync: No records of step S9 in run {RUN}', result.stderr)
        self.assertNotIn('Traceback', result.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_without_note_the_run_files_stay_byte_identical(self):
        self.enable()
        self.fails('S1', 3, 'wrong-assumption')
        before = self.snapshot()
        self.escalate('S1', '--role', 'implementer')
        self.escalate('S1')
        self.assertEqual(self.snapshot(), before)

    def log_lines(self):
        path = self.root / LOG
        return path.read_text(encoding='utf-8').splitlines() if path.exists() else []

    def test_note_appends_exactly_one_line_in_the_format(self):
        self.enable()
        self.fails('S1', 2, 'wrong-assumption')
        before_lines = [line for line in self.log_lines() if line.startswith('- ')]
        before_records = (self.root / RECORDS).read_bytes()
        data = self.escalate('S1', '--role', 'implementer', '--note')
        self.assertTrue(data['noted'])
        after = [line for line in self.log_lines() if line.startswith('- ')]
        self.assertEqual(len(after), len(before_lines) + 1)
        self.assertEqual(after[:len(before_lines)], before_lines)
        self.assertRegex(after[-1], NOTE_LINE)
        self.assertEqual(after[-1][len('- HH:MM '):], 'eskalacja: S1 próba 3 (wrong-assumption) -> model=opus effort=high')
        self.assertEqual((self.root / RECORDS).read_bytes(), before_records)

    def test_note_variants_effort_only_no_key_no_rule_and_stop(self):
        self.enable([{'after': 2, 'effort': 'xhigh'}, {'after': 3, 'model': 'opus'}])
        self.fails('S1', 2)
        self.escalate('S1', '--note')
        self.assertEqual(self.log_lines()[-1][len('- HH:MM '):], 'eskalacja: S1 próba 3 (bez klucza) -> effort=xhigh')
        self.fails('S1', 1)
        self.escalate('S1', '--note')
        self.assertEqual(self.log_lines()[-1][len('- HH:MM '):], 'eskalacja: S1 próba 4 (bez klucza) -> model=opus')
        self.fails('S1', 1)
        self.escalate('S1', '--note')
        self.assertEqual(self.log_lines()[-1][len('- HH:MM '):], 'eskalacja: S1 próba 5 (bez klucza) -> stop')   # sufit 4: reguła after 3
        self.fails('S2', 1)
        self.escalate('S2', '--note')
        self.assertEqual(self.log_lines()[-1][len('- HH:MM '):], 'eskalacja: S2 próba 2 (bez klucza) -> bez zmiany')

    def test_note_with_stop_and_no_change(self):
        self.enable([{'after': 2, 'effort': 'low'}])
        self.fails('S1', 3, 'k-one')
        self.escalate('S1', '--note')
        self.assertRegex(self.log_lines()[-1], NOTE_LINE)
        self.assertTrue(self.log_lines()[-1].endswith('eskalacja: S1 próba 4 (k-one) -> stop'))   # bez `;`: Kokpit dzieli linię po `;`
        self.enable([{'role': 'x', 'after': 2, 'effort': 'low'}])
        self.escalate('S1', '--note')
        self.assertTrue(self.log_lines()[-1].endswith('eskalacja: S1 próba 4 (k-one) -> stop'))
        self.assertNotIn(';', self.log_lines()[-1])

    def test_note_in_the_language_of_the_project(self):
        self.manifest['language'] = 'en'
        self.enable([{'after': 2, 'effort': 'low'}])
        self.fails('S1', 2)
        self.escalate('S1', '--note')
        self.assertEqual(self.log_lines()[-1][len('- HH:MM '):], 'escalation: S1 attempt 3 (no key) -> effort=low')
        self.fails('S2', 1, 'k-one')
        self.escalate('S2', '--note')
        self.assertEqual(self.log_lines()[-1][len('- HH:MM '):], 'escalation: S2 attempt 2 (k-one) -> no change')
        self.fails('S1', 1)
        self.escalate('S1', '--note')
        self.assertEqual(self.log_lines()[-1][len('- HH:MM '):], 'escalation: S1 attempt 4 (no key) -> stop')

    def test_a_note_the_file_refuses_is_blocked(self):
        # E5 review 1: a UTF-16 `checkpoints.md` is never written; the answer is BLOCKED (exit 2), not `noted: false` with exit 0
        self.enable()
        self.fails('S1', 2)
        path = self.root / LOG
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes('RUN=2026-12-22T09:00:00+01:00\n'.encode('utf-16'))
        before = path.read_bytes()
        data = self.escalate('S1', '--note', code=2)
        self.assertEqual((data['status'], data['noted']), ('BLOCKED', False))
        self.assertIn('UTF-16', data['reason'])
        self.assertEqual(path.read_bytes(), before)

    def test_a_linked_log_or_run_directory_is_blocked(self):
        # E5 review 7: `_note_path` refuses a link at the file and at the directory of the run; nothing is written through it
        self.enable()
        self.fails('S1', 2)
        outside = self.root / 'outside'
        outside.mkdir()
        target = outside / 'checkpoints.md'
        target.write_text('- 09:00 zrobione: x\n', encoding='utf-8')
        log, run_dir = self.root / LOG, self.root / RUN_DIR
        run_dir.mkdir(parents=True, exist_ok=True)
        try:
            log.symlink_to(target)
        except (OSError, NotImplementedError):
            self.skipTest('symbolic links are not available here')
        data = self.escalate('S1', '--note', code=2)
        self.assertEqual((data['status'], data['noted']), ('BLOCKED', False))
        self.assertIn('is a link', data['reason'])
        log.unlink()
        run_dir.rmdir()
        run_dir.symlink_to(outside, target_is_directory=True)
        data = self.escalate('S1', '--note', code=2)
        self.assertIn('is a link', data['reason'])
        self.assertEqual(target.read_text(encoding='utf-8'), '- 09:00 zrobione: x\n')

    def test_a_note_over_the_limit_is_blocked_as_json(self):
        # E5 review 3: the note text is checked inside the guarded block, so --json answers JSON and exit 2, not a bare message
        import argparse
        import contextlib
        import io
        from unittest import mock
        self.enable()
        self.fails('S1', 2)
        args = argparse.Namespace(path=str(self.root), manifest=None, run=RUN, step='S1', role=None, note=True, json=True)
        out = io.StringIO()
        with mock.patch.object(runs, 'MAX_NOTE', 10), contextlib.redirect_stdout(out):
            code = escalation.cmd_escalate(args)
        data = json.loads(out.getvalue())
        self.assertEqual((code, data['status'], data['noted']), (2, 'BLOCKED', False))
        self.assertIn('exceeds the limit', data['reason'])
        self.assertFalse((self.root / LOG).exists())

    def test_the_key_changes_no_answer_of_checkpoint_route_or_doctor(self):
        # K1 (plan E5): the same calls before and after the key is set give the same statuses and the same fields
        def answers(step):
            checkpoint = self.cli('checkpoint', '--run-id', RUN, '--step', step, '--status', 'FAIL', '--next', 'n')
            self.assertEqual(checkpoint.returncode, 0, checkpoint.stdout + checkpoint.stderr)
            stored = self.stored()[-1]
            route = self.report('route')
            doctor = self.report('doctor')
            return (json.loads(checkpoint.stdout)['status'], sorted(json.loads(checkpoint.stdout)), sorted(stored),
                    sorted(route), route.get('status'), doctor['status'], sorted(f.get('code', '') for f in doctor.get('findings', [])))
        before = answers('S1')
        self.enable()
        self.assertEqual(answers('S2'), before)

    def test_every_call_with_note_adds_one_more_line(self):
        self.enable()
        self.fails('S1', 2)
        self.escalate('S1', '--note')
        count = len(self.log_lines())
        self.escalate('S1', '--note')
        self.assertEqual(len(self.log_lines()), count + 1)
        self.assertEqual(sum(1 for line in self.log_lines() if NOTE_LINE.match(line)), 2)


if __name__ == '__main__':
    unittest.main()
