"""Soft limits of the sub-agents (CORE-2400-SMALL, S1): `workflow.limits` of the manifest and `limits` of the machine config.

Precedence `--max` > manifest > machine config > 5 and 2; wrong values are warnings and fall back to the lower source; the
machine config is read softly (never breaks `link`, `resources`, `doctor`); `doctor` prints the same texts as `resources`.
"""
import json
import os
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from cli_inprocess import skillsync_cli  # noqa: E402
from layers_helpers import SKILL_TEXT, ComposeCase  # noqa: E402
from skillsync_workflow import i18n, limits, machine_config, resources  # noqa: E402

POLISH = re.compile(r'[ąćęłńóśźżĄĆĘŁŃÓŚŹŻ]|\b(?:musi|poza|zakresem|nieznany|klucz|nieczytelny|odczytać|liczbą)\b', re.IGNORECASE)

CORE = {
    'instructions/_base.md': '# Core base\n<!-- SKILLSYNC:BASE-END -->\n',
    'instructions/proj.md': '# Project template\n',
    'skills/alpha/SKILL.md': SKILL_TEXT.format('alpha'),
}
# `Class.test` of the cases whose `resources` calls go through the wrapper `skillsync` (the others run in the test process, see `cli_inprocess`)
SUBPROCESS_ONLY = ('CommandLine.test_text_output_shows_the_source_and_the_warnings',)


class LimitsCase(ComposeCase):
    def cli(self, *args, cwd=None, env=None):
        """`resources` through `skillsync_cli`; every other command as in `LayersCase.cli`."""
        if args[:1] != ('resources',):
            return super().cli(*args, cwd=cwd, env=env)
        case = '.'.join(self.id().rsplit('.', 2)[-2:])
        return skillsync_cli(args, cwd=str(cwd or self.work), env={**os.environ, **(env or {})}, timeout=300,
                             subprocess_only=case in SUBPROCESS_ONLY)

    def with_limits(self, name='p', manifest=None, machine=None, **config):
        """Project whose manifest has `workflow.limits` = `manifest` and a machine config with `limits` = `machine`."""
        extra = {'workflow': {'limits': manifest}} if manifest is not None else {}
        project = self.new_project(name, skills=['alpha'], **extra)
        if machine is not None:
            config['limits'] = machine
        self.write_config(**config)
        return project

    def report(self, project, max_agents=None, **sources):
        sources.setdefault('load', lambda: 0.1)
        sources.setdefault('mem', lambda: 32768)
        sources.setdefault('cpus', lambda: 16)
        return resources.collect(project, max_agents, busy=None, **sources)

    def sources(self, report):
        return report['limitSource']


class Defaults(LimitsCase):
    def test_no_keys_means_five_and_two_from_default(self):
        report = self.report(self.with_limits())
        self.assertEqual((report['max'], report['writers'], report['warnings']), (5, 2, []))
        self.assertEqual(self.sources(report), {'subagents': 'default', 'writers': 'default'})

    def test_a_path_without_a_manifest_is_the_default_without_a_warning(self):
        report = self.report(self.work)
        self.assertEqual((report['max'], report['writers'], report['warnings']), (5, 2, []))

    def test_no_config_file_at_all_is_the_default(self):
        project = self.new_project('p', skills=['alpha'])
        self.assertFalse(self.config_file.exists())
        self.assertEqual(self.report(project)['warnings'], [])


class Precedence(LimitsCase):
    def test_manifest_sets_the_limit_and_the_label(self):
        report = self.report(self.with_limits(manifest={'subagents': 8}))
        self.assertEqual((report['max'], report['writers']), (8, 2))
        self.assertEqual(self.sources(report), {'subagents': 'manifest', 'writers': 'default'})
        self.assertEqual(report['limits']['byMax'], 8)

    def test_machine_config_sets_the_limit_and_the_label(self):
        report = self.report(self.with_limits(machine={'subagents': 7, 'writers': 3}))
        self.assertEqual((report['max'], report['writers']), (7, 3))
        self.assertEqual(self.sources(report), {'subagents': 'machine', 'writers': 'machine'})

    def test_manifest_beats_machine_per_key(self):
        report = self.report(self.with_limits(manifest={'subagents': 4}, machine={'subagents': 9, 'writers': 5}))
        self.assertEqual((report['max'], report['writers']), (4, 4))   # writers 5 of the machine is cut to subagents 4
        self.assertEqual(self.sources(report), {'subagents': 'manifest', 'writers': 'machine'})
        self.assertEqual(report['warnings'], [])

    def test_explicit_max_is_cli_and_beats_both(self):
        project = self.with_limits(manifest={'subagents': 8, 'writers': 4}, machine={'subagents': 9})
        report = self.report(project, 3, limits=limits.read_sources(project))   # what `resources --max 3` does
        self.assertEqual((report['max'], report['writers']), (3, 3))   # the cut by a lower --max is not a warning
        self.assertEqual(self.sources(report), {'subagents': 'cli', 'writers': 'manifest'})
        self.assertEqual(report['warnings'], [])

    def test_explicit_number_does_not_read_the_files(self):
        project = self.with_limits(manifest={'subagents': 'x'}, machine={'subagents': 'y'})
        report = self.report(project, 2)
        self.assertEqual((report['max'], report['writers'], report['warnings']), (2, 2, []))
        self.assertEqual(self.sources(report), {'subagents': 'cli', 'writers': 'default'})

    def test_injected_limits_keep_collect_pure(self):
        project = self.with_limits(manifest={'subagents': 12})   # the file is ignored when the sources are injected
        report = self.report(project, limits={'machine': {'subagents': 6, 'writers': 1}})
        self.assertEqual((report['max'], report['writers']), (6, 1))
        self.assertEqual(self.sources(report), {'subagents': 'machine', 'writers': 'machine'})

    def test_default_writers_follow_a_low_limit(self):
        report = self.report(self.with_limits(manifest={'subagents': 1}))
        self.assertEqual((report['max'], report['writers']), (1, 1))
        self.assertEqual(self.sources(report)['writers'], 'default')

    def test_the_hard_ceiling_is_sixteen(self):
        report = self.report(self.with_limits(manifest={'subagents': 16, 'writers': 16}))
        self.assertEqual((report['max'], report['writers'], report['warnings']), (16, 16, []))


class WrongValues(LimitsCase):
    BAD = (True, False, 3.0, '4', 0, -2, 17, None, [4], {'a': 1})

    def test_wrong_subagents_warn_and_fall_back_to_the_lower_source(self):
        for bad in self.BAD:
            with self.subTest(bad=bad):
                report = self.report(self.with_limits(manifest={'subagents': bad}, machine={'subagents': 6}))
                self.assertEqual(report['max'], 6)
                self.assertEqual(self.sources(report)['subagents'], 'machine')
                self.assertEqual(len(report['warnings']), 1, report['warnings'])
                self.assertTrue(report['warnings'][0].startswith('manifest: workflow.limits.subagents'), report['warnings'])

    def test_wrong_subagents_everywhere_fall_back_to_the_default(self):
        report = self.report(self.with_limits(manifest={'subagents': 99}, machine={'subagents': 0}))
        self.assertEqual((report['max'], self.sources(report)['subagents']), (5, 'default'))
        self.assertEqual(len(report['warnings']), 2)
        self.assertTrue(report['warnings'][1].startswith('machine: limits.subagents'), report['warnings'])

    def test_wrong_writers_warn_and_fall_back(self):
        for bad in (True, 2.0, '2', 0, -1, 6):
            with self.subTest(bad=bad):
                report = self.report(self.with_limits(manifest={'writers': bad}, machine={'writers': 3}))
                self.assertEqual((report['writers'], self.sources(report)['writers']), (3, 'machine'))
                self.assertEqual(len(report['warnings']), 1, report['warnings'])
                self.assertIn('workflow.limits.writers', report['warnings'][0])

    def test_writers_are_checked_against_subagents_of_the_same_level(self):
        report = self.report(self.with_limits(manifest={'subagents': 3, 'writers': 4}, machine={'subagents': 9, 'writers': 7}))
        self.assertEqual((report['max'], report['writers']), (3, 3))   # manifest 4 > 3 is wrong; machine 7 <= 9 is right, cut to 3
        self.assertEqual(self.sources(report), {'subagents': 'manifest', 'writers': 'machine'})
        self.assertEqual(len(report['warnings']), 1)
        self.assertIn('1-3', report['warnings'][0])

    def test_writers_without_subagents_on_the_level_use_the_default_five(self):
        self.assertEqual(self.report(self.with_limits(manifest={'writers': 5}))['writers'], 5)
        report = self.report(self.with_limits(manifest={'writers': 6}))
        self.assertEqual((report['writers'], len(report['warnings'])), (2, 1))

    def test_an_invalid_subagents_makes_writers_check_against_five(self):
        report = self.report(self.with_limits(manifest={'subagents': 'x', 'writers': 5}))
        self.assertEqual((report['max'], report['writers']), (5, 5))
        self.assertEqual(len(report['warnings']), 1)

    def test_unknown_subkey_warns(self):
        report = self.report(self.with_limits(manifest={'subagents': 4, 'extra': 1}))
        self.assertEqual(report['max'], 4)
        self.assertEqual(len(report['warnings']), 1)
        self.assertIn('workflow.limits.extra', report['warnings'][0])

    def test_limits_that_is_not_a_mapping_warns(self):
        for bad in ('8', 8, [8], True):
            with self.subTest(bad=bad):
                report = self.report(self.with_limits(manifest=bad))
                self.assertEqual((report['max'], len(report['warnings'])), (5, 1))

    def test_warnings_carry_no_path_and_no_foreign_value(self):
        secret = 'sekret-wartosc-xyz'
        report = self.report(self.with_limits(manifest={'subagents': secret, 'writers': [secret]}, machine={'subagents': secret}))
        text = ' '.join(report['warnings'])
        self.assertNotIn(secret, text)
        self.assertNotIn(str(self.work), text)
        self.assertNotIn('.yaml', text)
        self.assertEqual(len(report['warnings']), 3)

    def test_an_integer_out_of_range_is_echoed_as_a_number_only(self):
        report = self.report(self.with_limits(manifest={'subagents': 40}))
        self.assertIn('40', report['warnings'][0])


class SoftMachineConfig(LimitsCase):
    def test_invalid_yaml_is_a_machine_warning_not_an_exception(self):
        project = self.new_project('p', skills=['alpha'])
        self.config_file.write_text('limits: [unclosed\n  - : :\n', encoding='utf-8')
        report = self.report(project)
        self.assertEqual((report['max'], len(report['warnings'])), (5, 1))
        self.assertTrue(report['warnings'][0].startswith('machine:'), report['warnings'])
        self.assertNotIn(str(self.config_file), report['warnings'][0])

    def test_a_config_that_is_not_a_mapping_is_a_machine_warning(self):
        project = self.new_project('p', skills=['alpha'])
        self.config_file.write_text('- just\n- a list\n', encoding='utf-8')
        report = self.report(project)
        self.assertEqual((report['max'], len(report['warnings'])), (5, 1))
        self.assertTrue(report['warnings'][0].startswith('machine:'))

    def test_machine_limits_of_a_wrong_type_warn(self):
        for bad in ('x', 5, [1]):
            with self.subTest(bad=bad):
                report = self.report(self.with_limits(machine=bad))
                self.assertEqual((report['max'], len(report['warnings'])), (5, 1))
                self.assertTrue(report['warnings'][0].startswith('machine: limits'))

    def test_a_manifest_that_does_not_parse_is_a_warning_not_a_crash(self):
        project = self.new_project('p', skills=['alpha'])
        (project / '.github' / '.skillsync.yaml').write_text('workflow: [unclosed\n', encoding='utf-8')
        report = self.report(project)
        self.assertEqual((report['max'], len(report['warnings'])), (5, 1))
        self.assertTrue(report['warnings'][0].startswith('manifest:'))

    def test_bad_machine_limits_do_not_break_link_resources_or_doctor(self):
        self.add_layers(core=dict(CORE))
        project = self.new_project('p', skills=['alpha'])
        for bad in ({'subagents': 'x', 'writers': -1}, 'junk'):
            with self.subTest(bad=bad):
                self.write_config(layers=[('core', 'core', self.layer_paths['core'])], rules=[(['**'], ['core'])], limits=bad)
                self.link_ok(project)
                done = self.cli('resources', str(project), '--json')
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                self.assertTrue(any(item.startswith('machine:') for item in json.loads(done.stdout)['warnings']))
                self.assertNotIn('Traceback', done.stderr)
                doctor = self.cli('doctor', str(project), '--json')
                self.assertNotIn('Traceback', doctor.stderr)
                findings = json.loads(doctor.stdout)['findings']
                self.assertTrue([item for item in findings if item['level'] == 'warning' and item['reason'].startswith('machine: limits')], findings)


class CommandLine(LimitsCase):
    def resources(self, project, *args):
        done = self.cli('resources', str(project), '--json', *args)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return json.loads(done.stdout)

    def test_json_has_the_new_fields(self):
        data = self.resources(self.with_limits(manifest={'subagents': 8, 'writers': 3}))
        self.assertEqual((data['max'], data['writers']), (8, 3))
        self.assertEqual(data['limitSource'], {'subagents': 'manifest', 'writers': 'manifest'})
        self.assertEqual(data['warnings'], [])

    def test_the_cli_max_wins_and_is_labelled(self):
        data = self.resources(self.with_limits(manifest={'subagents': 8, 'writers': 4}), '--max', '2')
        self.assertEqual((data['max'], data['writers']), (2, 2))
        self.assertEqual(data['limitSource'], {'subagents': 'cli', 'writers': 'manifest'})

    def test_max_accepts_one_to_sixteen_and_rejects_the_rest(self):
        project = self.with_limits()
        for good in ('1', '16'):
            self.assertEqual(self.resources(project, '--max', good)['max'], int(good))
        for bad in ('0', '17', '-1', 'x', '4.0', ''):
            done = self.cli('resources', str(project), '--max', bad)
            self.assertEqual(done.returncode, 2, (bad, done.stdout, done.stderr))
            self.assertNotIn('Traceback', done.stderr)

    def test_help_does_not_list_sixteen_values(self):
        done = self.cli('resources', '--help')
        self.assertEqual(done.returncode, 0)
        self.assertNotIn('{1,2,3', done.stdout)
        self.assertIn('1-16', done.stdout)

    def test_text_output_shows_the_source_and_the_warnings(self):
        project = self.with_limits(manifest={'subagents': 8, 'writers': 'x'})
        done = self.cli('resources', str(project))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn('limit: 8 (manifest), writers 2 (default)', done.stdout)
        warnings = [line for line in done.stdout.splitlines() if line.startswith('warning: ')]
        self.assertEqual(len(warnings), 1, done.stdout)
        self.assertIn('workflow.limits.writers', warnings[0])


class SameLimitEverywhere(LimitsCase):
    def test_the_limit_function_is_the_one_doctor_uses(self):
        manifest = {'workflow': {'limits': {'subagents': 'x', 'writers': 0, 'zzz': 1}}}
        report = self.report(self.with_limits(manifest=manifest['workflow']['limits']))
        self.assertEqual(limits.doctor_warnings(manifest), report['warnings'])

    def test_doctor_reports_the_manifest_warnings_as_warning_findings(self):
        self.add_layers(core=dict(CORE))
        project = self.new_project('p', skills=['alpha'], workflow={'limits': {'subagents': 99, 'writers': 'x'}})
        self.link_ok(project)
        findings = json.loads(self.cli('doctor', str(project), '--json').stdout)['findings']
        mine = [item for item in findings if item['reason'].startswith('manifest: workflow.limits')]
        self.assertEqual({item['level'] for item in mine}, {'warning'}, findings)
        self.assertEqual({item['path'] for item in mine}, {'.github/.skillsync.yaml'})
        expected = self.report(project)['warnings']
        self.assertEqual([item['reason'] for item in mine], expected)


class Languages(LimitsCase):
    """K19 and K12: the warnings of `resources` (JSON and text) and of `doctor` are English whatever the project language."""

    BAD = {'subagents': 99, 'writers': 'x', 'zzz': 1}

    def project(self, lang):
        extra = {'workflow': {'limits': self.BAD}, **({'language': lang} if lang else {})}
        self.add_layers(core=dict(CORE))
        project = self.new_project(f'p-{lang}', skills=['alpha'], **extra)
        self.write_config(layers=[('core', 'core', self.layer_paths['core'])], rules=[(['**'], ['core'])], limits='junk')
        return project

    def test_json_text_and_doctor_are_english_whatever_the_project_says(self):
        for lang in (None, 'pl', 'en'):
            with self.subTest(lang):
                project = self.project(lang)
                data = json.loads(self.cli('resources', str(project), '--json').stdout)
                self.assertEqual(len(data['warnings']), 4, data['warnings'])
                self.assertEqual([item for item in data['warnings'] if POLISH.search(item)], [])
                self.assertIn('machine: limits must be a mapping with the keys subagents, writers', data['warnings'])
                findings = json.loads(self.cli('doctor', str(project), '--json').stdout)['findings']
                mine = [item['reason'] for item in findings if item['reason'].startswith(('manifest: workflow.limits', 'machine: limits'))]
                self.assertEqual(sorted(mine), sorted(data['warnings']))
                shown = [line[len('warning: '):] for line in self.cli('resources', str(project)).stdout.splitlines() if line.startswith('warning: ')]
                self.assertEqual(shown, data['warnings'])

    def test_every_limits_key_has_both_languages_with_the_same_parameters(self):
        keys = [key for key in i18n.catalog('en') if key.startswith('limits.')]
        self.assertEqual(len(keys), 6)
        for key in keys:
            with self.subTest(key):
                english, polish = i18n.catalog('en')[key], i18n.catalog('pl')[key]
                self.assertEqual(sorted(re.findall(r'\{(\w+)\}', english)), sorted(re.findall(r'\{(\w+)\}', polish)))
                self.assertIsNone(POLISH.search(english))

    def test_the_machine_config_is_read_through_one_path_of_the_kernel(self):
        """K15: one place decides which machine config is read (`machine_config.config_path`, to which `layers.config_path` delegates),
        so a guard of the tests covers the limits too."""
        project = self.new_project('p', skills=['alpha'])
        other = self.work / 'other-config.yaml'
        other.write_text('limits: {subagents: 7}\n', encoding='utf-8')
        with mock.patch.object(machine_config, 'config_path', return_value=other):
            self.assertEqual(limits.read_sources(project)['machine'], {'subagents': 7})
            self.assertEqual(limits.doctor_warnings({}), [])
        with mock.patch.object(machine_config, 'config_path', side_effect=RuntimeError('guard')):
            for call in (lambda: limits.read_sources(project), lambda: limits.doctor_warnings({})):
                with self.assertRaises(RuntimeError):
                    call()


if __name__ == '__main__':
    unittest.main()
