"""Size budgets of library files (CORE-LIBPRUNE): `budgets` in `layer.yaml`, the warnings of `layers check` and `doctor`, the `budgets` field.

Contract (spec `docs/specs/2026-12-16-core-libprune.md`): defaults SKILL.md 24 KiB, other `.md` of a skill 32 KiB, `agents/*.md` 8 KiB;
`0` = no limit; bytes after CRLF -> LF; an exception raises the limit of one file; every finding is a warning, so the status and the
exit code do not change; a bad section never blocks the layer. Names are neutral examples."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from layers_helpers import LayersCase, generator_version, make_layer  # noqa: E402
from skillsync_workflow import layers, library_budget  # noqa: E402
from tmp_paths import child, descend  # noqa: E402

KIB = 1024
CODES = {'file-over-budget', 'budget-exception-invalid', 'budget-exception-unneeded', 'budgets-invalid'}


def parse(budgets):
    return layers.parse_layer_yaml({'schema': 1, 'id': 'acme', 'kind': 'org', 'budgets': budgets})


class ParsingTest(unittest.TestCase):
    def test_without_the_section_the_defaults_apply_and_there_is_no_error(self):
        meta = layers.parse_layer_yaml({'schema': 1, 'id': 'acme', 'kind': 'org'})
        self.assertEqual(meta['budgets_errors'], [])
        self.assertEqual({key: meta['budgets'][key] for key in library_budget.DEFAULT_BUDGETS}, library_budget.DEFAULT_BUDGETS)
        self.assertEqual(library_budget.DEFAULT_BUDGETS, {'skill_bytes': 24 * KIB, 'reference_bytes': 32 * KIB, 'agent_bytes': 8 * KIB})
        self.assertEqual(meta['budgets']['exceptions'], [])

    def test_values_override_the_defaults_one_by_one(self):
        meta = parse({'skill_bytes': 1000, 'agent_bytes': 0})
        self.assertEqual(meta['budgets_errors'], [])
        self.assertEqual((meta['budgets']['skill_bytes'], meta['budgets']['reference_bytes'], meta['budgets']['agent_bytes']),
                         (1000, 32 * KIB, 0))

    def test_bad_values_and_unknown_keys_give_a_problem_and_the_default(self):
        for budgets, expected in (
                ({'skill_bytes': True}, 'skill_bytes'), ({'skill_bytes': -1}, 'skill_bytes'), ({'skill_bytes': '24KiB'}, 'skill_bytes'),
                ({'skill_byte': 1000}, 'skill_byte'), (['x'], 'budgets'), ({'exceptions': 'x'}, 'exceptions')):
            with self.subTest(budgets=budgets):
                meta = parse(budgets)
                self.assertEqual(len(meta['budgets_errors']), 1, meta['budgets_errors'])
                self.assertIn(expected, meta['budgets_errors'][0])
                self.assertEqual(meta['budgets']['skill_bytes'], 24 * KIB)

    def test_a_bad_section_never_raises_and_the_rest_stays_readable(self):
        meta = layers.parse_layer_yaml({'schema': 1, 'id': 'acme', 'kind': 'org', 'version': '1.0.0', 'budgets': 7})
        self.assertEqual(meta['version'], '1.0.0')
        self.assertTrue(meta['budgets_errors'])


class ClassifyTest(unittest.TestCase):
    def test_kinds(self):
        for rel, kind in (('skills/a/SKILL.md', 'skill'), ('skills/a/references/x.md', 'reference'), ('skills/a/notes.md', 'reference'),
                          ('skills/a/references/deep/y.md', 'reference'), ('agents/reviewer.md', 'agent'), ('skills/README.md', None),
                          ('agents/sub/x.md', None), ('skills/a/script.py', None), ('workflow/x.md', None), ('skills/a/b/SKILL.md', 'reference')):
            with self.subTest(rel=rel):
                self.assertEqual(library_budget.classify(rel), kind)


class FindingsTest(LayersCase):
    def build(self, files, budgets=None):
        base = child(self.work, 'budget-layers')
        core = make_layer(child(base, 'core'), 'core', 'core', {'skills/a/SKILL.md': 'x\n'}, version=generator_version())
        org = make_layer(child(base, 'org'), 'org', 'org', files, extra_meta={'budgets': budgets} if budgets is not None else None)
        self.write_config([('core', 'core', core), ('org', 'org', org)], [(['**'], ['core', 'org'])])
        return layers.resolve_layers(self.project('budget-project')), org

    def found(self, layerset):
        findings = layers.check_layers(layerset, hooks=False, orphans=False)
        return [f for f in findings if f['code'] in CODES], layers.findings_status(findings)

    def test_files_over_the_defaults_are_one_warning_per_layer_and_the_status_stays(self):
        layerset, _ = self.build({'skills/big/SKILL.md': 'x' * (24 * KIB + 1), 'skills/big/references/r.md': 'y' * (32 * KIB + 1),
                                  'agents/role.md': 'z' * (8 * KIB + 1), 'skills/ok/SKILL.md': 'x' * (24 * KIB)})
        found, status = self.found(layerset)
        self.assertEqual(status, 'PASS')
        self.assertEqual([(f['code'], f['severity'], f['layer']) for f in found], [('file-over-budget', 'warning', 'org')])
        message = found[0]['message']
        for rel in ('skills/big/SKILL.md', 'skills/big/references/r.md', 'agents/role.md'):
            self.assertIn(rel, message)
        self.assertNotIn('skills/ok/SKILL.md', message)
        self.assertIn('3 file(s)', message)

    def test_crlf_counts_as_lf(self):
        layerset, org = self.build({'skills/a/SKILL.md': 'x'})
        descend(org, 'skills/a/SKILL.md').write_bytes(b'x\r\n' * (12 * KIB))   # 36 KiB on disk, 24 KiB after CRLF -> LF
        self.assertEqual(self.found(layerset)[0], [])

    def test_an_exception_raises_the_limit_of_one_file(self):
        files = {'skills/big/SKILL.md': 'x' * (30 * KIB), 'skills/other/SKILL.md': 'x' * (30 * KIB)}
        layerset, _ = self.build(files, {'exceptions': [{'path': 'skills/big/SKILL.md', 'bytes': 30 * KIB, 'reason': 'split planned'}]})
        found, _ = self.found(layerset)
        self.assertEqual([f['code'] for f in found], ['file-over-budget'])
        self.assertIn('skills/other/SKILL.md', found[0]['message'])
        self.assertNotIn('skills/big/SKILL.md', found[0]['message'])

    def test_a_file_that_grew_past_its_exception_is_reported(self):
        layerset, _ = self.build({'skills/big/SKILL.md': 'x' * (30 * KIB + 1)},
                                 {'exceptions': [{'path': 'skills/big/SKILL.md', 'bytes': 30 * KIB, 'reason': 'ratchet'}]})
        found, _ = self.found(layerset)
        self.assertEqual([f['code'] for f in found], ['file-over-budget'])

    def test_bad_exceptions(self):
        files = {'skills/big/SKILL.md': 'x' * (30 * KIB), 'skills/other/SKILL.md': 'x' * (30 * KIB), 'skills/small/SKILL.md': 'x\n',
                 'workflow/x.md': 'x' * (40 * KIB)}
        exceptions = [
            {'path': 'skills/big/SKILL.md', 'bytes': 30 * KIB, 'reason': 'split planned'},
            {'path': 'skills/other/SKILL.md', 'bytes': 30 * KIB, 'reason': ''},           # no reason: the file stays over
            {'path': '../outside.md', 'bytes': 1, 'reason': 'r'},
            {'path': '/abs/SKILL.md', 'bytes': 1, 'reason': 'r'},
            {'path': 'skills/gone/SKILL.md', 'bytes': 1, 'reason': 'r'},
            {'path': 'workflow/x.md', 'bytes': 50 * KIB, 'reason': 'r'},                 # not a skill or role file
            {'path': 'skills/big/SKILL.md', 'bytes': 31 * KIB, 'reason': 'twice'},       # duplicate
            {'path': 'skills/small/SKILL.md', 'bytes': 1, 'reason': 'r'},                 # fits the limit
            'not a mapping',
        ]
        layerset, _ = self.build(files, {'exceptions': exceptions})
        found, status = self.found(layerset)
        self.assertEqual(status, 'PASS')
        codes = sorted(f['code'] for f in found)
        self.assertEqual(codes, ['budget-exception-invalid', 'budget-exception-unneeded', 'file-over-budget'])
        invalid = next(f for f in found if f['code'] == 'budget-exception-invalid')['message']
        self.assertIn('7 exception(s)', invalid)
        unneeded = next(f for f in found if f['code'] == 'budget-exception-unneeded')['message']
        self.assertIn('skills/small/SKILL.md', unneeded)

    def test_backslashes_in_an_exception_path_are_normalized(self):
        layerset, _ = self.build({'skills/big/SKILL.md': 'x' * (30 * KIB)},
                                 {'exceptions': [{'path': 'skills\\big\\SKILL.md', 'bytes': 30 * KIB, 'reason': 'r'}]})
        self.assertEqual(self.found(layerset)[0], [])

    def test_zero_is_no_limit_and_makes_an_exception_unneeded(self):
        layerset, _ = self.build({'skills/big/SKILL.md': 'x' * (30 * KIB)},
                                 {'skill_bytes': 0, 'exceptions': [{'path': 'skills/big/SKILL.md', 'bytes': 30 * KIB, 'reason': 'r'}]})
        found, _ = self.found(layerset)
        self.assertEqual([f['code'] for f in found], ['budget-exception-unneeded'])

    def test_a_bad_section_is_a_warning(self):
        layerset, _ = self.build({'skills/a/SKILL.md': 'x\n'}, {'skill_byte': 1})
        found, status = self.found(layerset)
        self.assertEqual(([f['code'] for f in found], status), (['budgets-invalid'], 'PASS'))

    def test_several_problems_of_the_section_are_one_warning(self):
        layerset, _ = self.build({'skills/a/SKILL.md': 'x\n'}, {'skill_byte': 1, 'agent_bytes': -1})
        found, status = self.found(layerset)
        self.assertEqual(([f['code'] for f in found], status), (['budgets-invalid'], 'PASS'))
        self.assertIn('2 problem(s)', found[0]['message'])

    def test_a_long_exception_path_is_cut_in_the_message(self):
        long_path = 'skills/' + 'n' * 300 + '/SKILL.md'
        layerset, _ = self.build({'skills/a/SKILL.md': 'x\n'}, {'exceptions': [{'path': long_path, 'bytes': 1, 'reason': 'r'}]})
        message = self.found(layerset)[0][0]['message']
        self.assertIn('n' * 70, message)
        self.assertNotIn('n' * 81, message)

    def test_doctor_reports_the_budget_codes_as_warnings(self):
        layerset, org = self.build({'skills/big/SKILL.md': 'x' * (24 * KIB + 1)}, {'skill_byte': 1})
        from skillsync_workflow import quality
        found = [item for item in quality.layer_findings(self.project('budget-project'), {}, layerset)
                 if item[1] == 'layer:org' and ('size budget' in item[2] or 'skill_byte' in item[2])]
        self.assertEqual([item[0] for item in found], ['warning', 'warning'], found)

    def test_more_than_five_files_are_counted(self):
        layerset, _ = self.build({f'skills/s{n}/SKILL.md': 'x' * (24 * KIB + 1) for n in range(7)})
        message = self.found(layerset)[0][0]['message']
        self.assertIn('7 file(s)', message)
        self.assertIn('and 2 more', message)


class ReportFieldTest(LayersCase):
    def test_layers_check_lists_the_files_over_the_kind_limit_in_budgets(self):
        base = child(self.work, 'report-layers')
        core = make_layer(child(base, 'core'), 'core', 'core', {'skills/a/SKILL.md': 'x\n'}, version=generator_version())
        org = make_layer(child(base, 'org'), 'org', 'org', {'skills/big/SKILL.md': 'x' * (30 * KIB), 'skills/huge/SKILL.md': 'x' * (40 * KIB),
                                                            'skills/ok/SKILL.md': 'x\n'},
                         extra_meta={'budgets': {'exceptions': [{'path': 'skills/big/SKILL.md', 'bytes': 30 * KIB, 'reason': 'r'}]}})
        self.write_config([('core', 'core', core), ('org', 'org', org)], [(['**'], ['core', 'org'])])
        code, report = self.cli_json('layers', 'check', '--project', str(self.project('report-project')))
        # the synthetic writable layer is no git clone (`hook-missing`); the budget findings themselves are warnings
        budget = [item for item in report['findings'] if item['code'] in CODES]
        self.assertEqual([(item['code'], item['severity']) for item in budget], [('file-over-budget', 'warning')], report)
        self.assertEqual(report['budgets'], [
            {'layer': 'org', 'path': 'skills/big/SKILL.md', 'kind': 'skill', 'bytes': 30 * KIB, 'limit': 30 * KIB, 'exception': 30 * KIB},
            {'layer': 'org', 'path': 'skills/huge/SKILL.md', 'kind': 'skill', 'bytes': 40 * KIB, 'limit': 24 * KIB, 'exception': None}])
        self.assertEqual(set(budget[0]), {'code', 'layer', 'message', 'severity'})


class FileBytesTest(LayersCase):
    def test_the_file_is_read_only_above_the_limit(self):
        path = child(self.work, 'sized.md')
        path.write_bytes(b'a\r\nb\r\n')
        from unittest import mock
        with mock.patch.object(Path, 'read_bytes', side_effect=AssertionError('read')) as read:
            self.assertEqual(library_budget.file_bytes(path, 100), 6)
            read.assert_not_called()
        self.assertEqual(library_budget.file_bytes(path, 5), 4)


REPO = Path(__file__).resolve().parent.parent
REPO_LAYERS = (('core', 'core', 'library'), ('core-en', 'org', 'layers/core-en'))


class RepositoryLayersTest(LayersCase):
    """The ratchets of this repository: `budgets.exceptions` of `library/layer.yaml` and `layers/core-en/layer.yaml` hold the
    size of every file above the limit of its kind (rounded up to a full KiB), so a file that grows, a ratchet that is no longer needed
    and a new file above the limit each give a budget code here. After cutting a file, lower or remove its exception."""

    def codes(self, layer_id, kind, path):
        return [item['code'] for item in layers.budget_findings(layers.Layer(id=layer_id, kind=kind, path=path))]

    def test_the_layers_of_this_repository_give_no_budget_code(self):
        for layer_id, kind, rel in REPO_LAYERS:
            with self.subTest(layer=layer_id):
                self.assertEqual(self.codes(layer_id, kind, REPO / rel), [])

    def test_a_ratcheted_file_that_grows_gives_a_warning(self):
        for layer_id, kind, rel in REPO_LAYERS:
            with self.subTest(layer=layer_id):
                source = REPO / rel
                copy = child(self.work, f'ratchet-{layer_id}')
                descend(copy, 'layer.yaml').parent.mkdir(parents=True, exist_ok=True)
                descend(copy, 'layer.yaml').write_bytes((source / 'layer.yaml').read_bytes())
                exceptions = layers.Layer(id=layer_id, kind=kind, path=source).meta['budgets']['exceptions']
                self.assertTrue(exceptions)
                for item in exceptions:
                    target = descend(copy, item['path'])
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(descend(source, item['path']).read_bytes())
                self.assertEqual(self.codes(layer_id, kind, copy), [])
                grown = descend(copy, exceptions[0]['path'])
                grown.write_bytes(grown.read_bytes() + b'x' * (2 * KIB))
                self.assertEqual(self.codes(layer_id, kind, copy), ['file-over-budget'])


if __name__ == '__main__':
    unittest.main()
