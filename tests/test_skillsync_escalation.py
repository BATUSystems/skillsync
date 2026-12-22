"""Klucz `workflow.escalation` (CORE-2110-ESCALATE, E1): walidator i odczyt reguł."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from skillsync_workflow.escalation import (  # noqa: E402
    EFFORTS, escalation_info, escalation_rules, validate_escalation)
from tests.test_skillsync_workflow import WorkflowFixture  # noqa: E402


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


if __name__ == '__main__':
    unittest.main()
