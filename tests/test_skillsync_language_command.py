"""`skillsync language [set]` and `setup --language` (CORE-2400-LANG F6b, F6c; spec Z8, Q7 A, Q14, K12, K17).

Black box where the contract is the process (exit code, JSON, stdout/stderr), `run_setup` in-process for the questions.
The machine config of every test is the isolated one (`SKILLSYNC_CONFIG`). A secret from the config must appear in no
output; every negative assertion has a positive control (the secret IS in the file, the command DID read or write it).
"""
import argparse
import builtins
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from layers_helpers import ROOT, LayersCase, write  # noqa: E402
from test_skillsync_setup import SetupCase  # noqa: E402

SECRET = 'cfg-s3cret-' + 'value-93x'
FIELDS = {'schema', 'status', 'language', 'source', 'manifestLanguage', 'machineLanguage', 'skillsLanguage', 'configPath',
          'configFromEnv', 'warnings'}
SET_FIELDS = {'changed', 'backup', 'rewritten', 'next'}
BLOCKED_FIELDS = {'schema', 'status', 'reason', 'code', 'configPath', 'configFromEnv', 'warnings'}


class LanguageCase(LayersCase):
    def setUp(self):
        super().setUp()
        self.core = self.layer_dir('core', 'core')
        self.outside = self.work / 'outside'
        self.outside.mkdir()

    def configure(self, language=None, extra=''):
        self.write_config(layers=[('core', 'core', self.core)], rules=[(['**'], ['core'])])
        text = '# my machine\n' + self.config_file.read_text(encoding='utf-8')
        text += f'prototype:\n  default_password: {SECRET}\n' + extra
        if language is not None:
            text += f'language: {language}  # chosen by me\n'
        self.config_file.write_text(text, encoding='utf-8')
        self.assertIn(SECRET, self.config_file.read_text(encoding='utf-8'))   # control of every "no secret" assertion

    def manifest(self, name, text):
        path = self.project(f'projects/{name}', name)
        write(path / '.github' / '.skillsync.yaml', text)
        return path

    def run_cli(self, *args, cwd=None):
        process = self.cli(*args, cwd=cwd or self.outside)
        self.assertNotIn(SECRET, process.stdout + process.stderr)
        self.assertNotIn('Traceback', process.stderr)
        return process

    def report(self, *args, cwd=None, code=0):
        process = self.run_cli(*args, '--json', cwd=cwd)
        self.assertEqual(process.returncode, code, process.stdout + process.stderr)
        return json.loads(process.stdout)

    def backups(self):
        return sorted(self.config_file.parent.glob(self.config_file.name + '.bak-*'))


class ShowTest(LanguageCase):
    def test_outside_a_project_default_and_machine_key(self):
        self.configure()
        report = self.report('language')
        self.assertEqual(set(report), FIELDS)
        self.assertEqual((report['status'], report['language'], report['source'], report['manifestLanguage'],
                          report['machineLanguage'], report['skillsLanguage'], report['configFromEnv']),
                         ('PASS', 'en', 'default', None, None, 'pl', True))
        self.assertEqual(Path(report['configPath']), self.config_file)
        self.assertTrue(any('SKILLSYNC_CONFIG' in item for item in report['warnings']), report)
        self.configure(language='pl')
        report = self.report('language')
        self.assertEqual((report['language'], report['source'], report['machineLanguage'], report['manifestLanguage']),
                         ('pl', 'machine', 'pl', None))

    def test_in_a_project_machine_beats_manifest_and_manifest_beats_default(self):
        project = self.manifest('p', 'language: en\n')
        nested = project / 'sub' / 'dir'
        nested.mkdir(parents=True)
        self.configure()
        report = self.report('language', cwd=nested)
        self.assertEqual((report['language'], report['source'], report['manifestLanguage'], report['machineLanguage']),
                         ('en', 'manifest', 'en', None))
        self.configure(language='pl')
        report = self.report('language', cwd=project)
        self.assertEqual((report['language'], report['source'], report['manifestLanguage']), ('pl', 'machine', 'en'))
        plain = self.manifest('plain', 'project: {name: plain}\n')
        self.configure()
        report = self.report('language', cwd=plain)
        self.assertEqual((report['language'], report['source'], report['manifestLanguage']), ('pl', 'default', None))

    def test_bad_manifest_does_not_block(self):
        self.configure()
        for index, text in enumerate(('language: [\n', '- a\n- b\n', 'language: de\n')):
            with self.subTest(text=text):
                report = self.report('language', cwd=self.manifest(f'bad{index}', text))
                self.assertEqual((report['status'], report['language'], report['manifestLanguage']), ('PASS', 'pl', None))
                self.assertTrue(any('manifest' in item for item in report['warnings']), report['warnings'])

    def test_unresolvable_layers_give_null_and_a_warning(self):
        self.config_file.write_text(f'layers: {SECRET}\n', encoding='utf-8')   # the validator would refuse it
        report = self.report('language')
        self.assertEqual((report['status'], report['skillsLanguage']), ('PASS', None))
        self.assertTrue(any('skillsLanguage' in item for item in report['warnings']), report['warnings'])
        self.configure()
        self.assertEqual(self.report('language')['skillsLanguage'], 'pl')

    def test_unreadable_config_is_only_a_warning_for_show(self):
        self.config_file.write_text(f'prototype: [{SECRET}\n  : :\n', encoding='utf-8')
        report = self.report('language')
        self.assertEqual((report['status'], report['language'], report['machineLanguage']), ('PASS', 'en', None))
        self.assertTrue(any('not valid YAML' in item for item in report['warnings']), report['warnings'])

    def test_every_parse_error_is_a_warning_without_the_content(self):
        cases = {'bad timestamp': f'password: {SECRET}\nwhen: 2026-13-45\n', 'bad int': f'password: !!int {SECRET}\n',
                 'bad bool': f'password: !!bool {SECRET}\n'}
        for name, text in cases.items():
            with self.subTest(name):
                self.config_file.write_text(text, encoding='utf-8')
                report = self.report('language')
                self.assertEqual((report['status'], report['language'], report['machineLanguage']), ('PASS', 'en', None))
                self.assertTrue(any('not valid YAML' in item and self.config_file.name in item
                                    for item in report['warnings']), report['warnings'])
                process = self.run_cli('language')
                self.assertEqual(process.returncode, 0, process.stderr)
                self.assertIn('not valid YAML', process.stdout)
                self.assertNotIn('month must be', process.stdout + process.stderr)
                process = self.run_cli('language', 'set', 'en')
                self.assertEqual((process.returncode, process.stdout), (2, ''), process.stderr)
                self.assertIn('BLOCKED', process.stderr)
                self.assertIn(self.config_file.name, process.stderr)
                self.assertEqual(self.config_file.read_text(encoding='utf-8'), text)
                self.assertEqual(self.backups(), [])

    def test_bad_tag_in_the_manifest_is_only_a_warning(self):
        self.configure()
        report = self.report('language', cwd=self.manifest('tag', f'password: !!bool {SECRET}\n'))
        self.assertEqual((report['status'], report['language'], report['manifestLanguage']), ('PASS', 'pl', None))
        self.assertTrue(any('manifest' in item for item in report['warnings']), report['warnings'])

    def test_text_output_is_in_the_effective_language_and_writes_nothing(self):
        self.configure(language='pl')
        before = self.config_file.read_bytes()
        process = self.run_cli('language')
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertIn('język tekstów: pl (źródło: config maszyny)', process.stdout)
        self.configure(language='en')
        self.assertIn('language of the texts: en (source: machine config)', self.run_cli('language').stdout)
        self.configure(language='pl')
        self.assertEqual(self.config_file.read_bytes(), before)
        self.assertEqual(self.backups(), [])


class SetTest(LanguageCase):
    def test_writes_with_backup_keeps_comments_and_is_idempotent(self):
        self.configure(language='pl')
        before = self.config_file.read_bytes()
        report = self.report('language', 'set', 'en')
        self.assertEqual(set(report), FIELDS | SET_FIELDS)
        self.assertEqual((report['status'], report['changed'], report['rewritten'], report['language'], report['source'],
                          report['machineLanguage'], report['skillsLanguage']),
                         ('PASS', True, False, 'en', 'machine', 'en', 'pl'))   # this core has no layers/core-en
        self.assertEqual(report['next'], ['skillsync link', 'skillsync-ctl restart'])
        text = self.config_file.read_text(encoding='utf-8')
        self.assertIn('# my machine\n', text)
        self.assertIn('language: en  # chosen by me\n', text)
        self.assertIn(SECRET, text)
        self.assertEqual([path.as_posix() for path in self.backups()], [Path(report['backup']).as_posix()])
        self.assertEqual(self.backups()[0].read_bytes(), before)
        written = self.config_file.read_bytes()
        again = self.report('language', 'set', 'en')
        self.assertEqual((again['status'], again['changed'], again['backup']), ('PASS', False, None))
        self.assertEqual(again['next'], report['next'])
        self.assertEqual(self.config_file.read_bytes(), written)
        self.assertEqual(len(self.backups()), 1)

    def test_json_flag_before_the_action_and_text_output(self):
        self.configure()
        process = self.run_cli('language', '--json', 'set', 'pl')
        self.assertEqual((process.returncode, json.loads(process.stdout)['changed']), (0, True), process.stderr)
        process = self.run_cli('language', 'set', 'en')
        self.assertEqual(process.returncode, 0, process.stderr)
        for expected in ('language written to the machine config: en', 'backup: ', 'skillsync link', 'skillsync-ctl restart'):
            self.assertIn(expected, process.stdout)

    def test_creates_a_missing_config(self):
        self.assertFalse(self.config_file.exists())
        report = self.report('language', 'set', 'en')
        self.assertEqual((report['changed'], report['backup']), (True, None))
        self.assertEqual(yaml.safe_load(self.config_file.read_text(encoding='utf-8')), {'language': 'en'})
        if os.name != 'nt':
            self.assertEqual(self.config_file.stat().st_mode & 0o077, 0)

    @unittest.skipIf(os.name == 'nt', 'POSIX modes; the Windows ACL is covered by test_skillsync_config_write')
    def test_private_config_and_backup_stay_private(self):
        for mode in (0o600, 0o644):
            with self.subTest(mode=oct(mode)):
                self.configure(language='pl')
                for old in self.backups():
                    old.unlink()
                os.chmod(self.config_file, mode)
                self.report('language', 'set', 'en')
                self.assertEqual(self.config_file.stat().st_mode & 0o777, mode)
                self.assertEqual(self.backups()[0].stat().st_mode & 0o777, mode)

    def test_unsupported_value_is_blocked_with_a_report_and_writes_nothing(self):
        self.configure(language='pl')
        before = self.config_file.read_bytes()
        for value in ('de', 'EN', ''):
            with self.subTest(value=value):
                report = self.report('language', 'set', value, code=2)
                self.assertEqual(set(report), BLOCKED_FIELDS)
                self.assertEqual((report['status'], report['code']), ('BLOCKED', 'bad-argument'))
        process = self.run_cli('language', 'set', 'de')
        self.assertEqual((process.returncode, process.stdout), (2, ''))
        self.assertIn('BLOCKED', process.stderr)
        self.assertEqual(self.config_file.read_bytes(), before)
        self.assertEqual(self.backups(), [])

    def test_broken_config_is_blocked_without_echo_and_without_a_write(self):
        cases = {'not yaml': f'prototype: [{SECRET}\n  : :\n', 'not a mapping': f'- {SECRET}\n',
                 'invalid value': f'layer_rules:\n- match: ["**"]\n  use: ["{SECRET}"]\n',
                 'bad timestamp': f'password: {SECRET}\nwhen: 2026-13-45\n'}
        for name, text in cases.items():
            with self.subTest(name):
                self.config_file.write_text(text, encoding='utf-8')
                report = self.report('language', 'set', 'en', code=2)
                self.assertEqual(report['status'], 'BLOCKED', report)
                self.assertEqual(set(report), BLOCKED_FIELDS)
                self.assertIn(self.config_file.name, report['reason'])
                self.assertEqual(self.run_cli('language', 'set', 'en').returncode, 2)
                self.assertEqual(self.config_file.read_text(encoding='utf-8'), text)
                self.assertEqual(self.backups(), [])

    def test_undecodable_config_is_blocked(self):
        data = b'language: \xff\xfe\n'
        self.config_file.write_bytes(data)
        self.assertEqual(self.report('language', 'set', 'en', code=2)['status'], 'BLOCKED')
        self.assertEqual(self.config_file.read_bytes(), data)

    def test_directory_instead_of_the_config_is_blocked(self):
        self.config_file.mkdir(parents=True)
        report = self.report('language', 'set', 'en', code=2)
        self.assertEqual(report['status'], 'BLOCKED')
        self.assertIn('not a regular file', report['reason'])
        self.assertEqual(list(self.config_file.iterdir()), [])
        self.assertEqual(self.report('language')['status'], 'PASS')

    def test_os_error_of_the_write_is_blocked(self):
        from skillsync_workflow import language_cli, layers
        self.configure()
        with mock.patch.object(layers, 'edit_config', side_effect=PermissionError(13, SECRET)):
            report = language_cli.set_report('en')
        self.assertEqual((report['status'], report['code']), ('BLOCKED', 'config-write'))
        self.assertNotIn(SECRET, json.dumps(report))

    def test_failed_replace_leaves_no_backup_and_no_temporary_file(self):
        from skillsync_workflow import language_cli, layers
        self.configure(language='pl')
        before = self.config_file.read_bytes()
        names = sorted(os.listdir(self.config_file.parent))
        with mock.patch.object(layers.os, 'replace', side_effect=OSError(28, SECRET)) as replace:
            report = language_cli.set_report('en')
        self.assertTrue(replace.called)
        self.assertEqual((report['status'], report['code']), ('BLOCKED', 'config-write'))
        self.assertEqual(set(report), BLOCKED_FIELDS)
        self.assertNotIn(SECRET, json.dumps(report))
        self.assertEqual(self.config_file.read_bytes(), before)
        self.assertEqual(self.backups(), [])
        self.assertEqual(sorted(os.listdir(self.config_file.parent)), names)

    def test_acl_warnings_reach_the_report(self):
        from skillsync_workflow import language_cli, layers
        self.configure()
        edited = {'changed': True, 'backup': None, 'rewritten': False, 'acl_warnings': ['cannot restrict X']}
        with mock.patch.object(layers, 'edit_config', return_value=edited):
            report = language_cli.set_report('en')
        self.assertIn('cannot restrict X', report['warnings'])
        self.assertNotIn('acl_warnings', report)

    def test_rewritten_layout_is_reported(self):
        self.config_file.write_text('{language: pl}\n', encoding='utf-8')
        report = self.report('language', 'set', 'en')
        self.assertEqual((report['changed'], report['rewritten']), (True, True))
        self.assertIsNotNone(report['backup'])


class SetupLanguageTest(SetupCase):
    def setup_args(self, **overrides):
        values = dict(yes=False, dry_run=False, core_source=str(self.core_src), core_ref='vtest-1', org=None, org_source=None,
                      org_ref=None, match=None, json=False, language=None)
        values.update(overrides)
        return argparse.Namespace(**values)

    def interactive(self, answer, **overrides):
        """`run_setup` on a terminal; the language question gets `answer`, every other one an empty line."""
        from skillsync_workflow import setup_wizard
        asked = []

        def fake_input(prompt=''):
            asked.append(prompt)
            return answer if 'Language of the texts' in prompt else ''

        stdin = mock.Mock()
        stdin.isatty.return_value = True
        with mock.patch.object(sys, 'stdin', stdin), mock.patch.object(builtins, 'input', fake_input), \
                mock.patch.object(builtins, 'print'):
            report = setup_wizard.run_setup(self.setup_args(**overrides))
        return report, sum('Language of the texts' in prompt for prompt in asked)

    def step(self, report, name='language'):
        return next(item for item in report['steps'] if item['step'] == name)

    def test_flag_writes_the_key_and_a_second_run_is_unchanged(self):
        args = self.base_args(org=False, match=(), extra=('--language', 'en'))
        process, report = self.setup_cli(*args)
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        self.assertEqual(self.results(report)['language'], 'done')
        self.assertEqual(self.config()['language'], 'en')
        self.assertEqual(self.config()['layer_rules'], [{'match': ['**'], 'use': ['core']}])   # the later steps work on that file
        before = self.digest()
        process, report = self.setup_cli(*args)
        self.assertEqual((process.returncode, self.results(report)['language']), (0, 'unchanged'))
        self.assertEqual(self.digest(), before)

    def test_bad_flag_is_blocked_before_any_write(self):
        self.set_git_identity('')
        git_config = Path(os.environ['GIT_CONFIG_GLOBAL'])
        before = git_config.read_bytes()
        process, report = self.setup_cli(*self.base_args(org=False, match=(), extra=('--language', 'de')))
        self.assertEqual((process.returncode, report['status']), (2, 'BLOCKED'), process.stderr)
        self.assertEqual([(item['step'], item['result']) for item in report['steps']], [('language', 'blocked')])
        self.assertFalse(self.config_file.exists())
        self.assertFalse(self.core_checkout().exists())
        self.assertEqual(git_config.read_bytes(), before)

    def test_dry_run_plans_and_writes_nothing(self):
        process, report = self.setup_cli(*self.base_args(org=False, match=(), extra=('--language', 'pl', '--dry-run')))
        self.assertEqual((process.returncode, self.results(report)['language']), (0, 'planned'), process.stderr)
        self.assertFalse(self.config_file.exists())
        report, asked = self.interactive('en', dry_run=True)
        self.assertEqual((asked, self.step(report)['result']), (1, 'planned'))
        self.assertFalse(self.config_file.exists())

    def test_dry_run_with_an_existing_key_changes_nothing(self):
        self.setup_cli(*self.base_args(org=False, match=()))
        with self.config_file.open('a', encoding='utf-8') as handle:
            handle.write('language: pl\n')
        before = self.config_file.read_bytes()
        pattern = self.config_file.name + '.bak-*'
        backups = sorted(self.config_file.parent.glob(pattern))   # the first setup already edited the config
        process, report = self.setup_cli(*self.base_args(org=False, match=(), extra=('--language', 'en', '--dry-run')))
        self.assertEqual((process.returncode, self.results(report)['language']), (0, 'planned'), process.stderr)
        self.assertEqual(self.config_file.read_bytes(), before)
        self.assertEqual(sorted(self.config_file.parent.glob(pattern)), backups)

    def test_bad_key_in_the_config_is_a_warning(self):
        self.setup_cli(*self.base_args(org=False, match=()))
        with self.config_file.open('a', encoding='utf-8') as handle:
            handle.write('language: de\n')
        report, asked = self.interactive('')
        self.assertEqual((asked, self.step(report)['result']), (1, 'skipped'), report)
        self.assertTrue(any("key 'language'" in item for item in report['warnings']), report['warnings'])

    def test_yes_never_asks_and_saves_nothing(self):
        report, asked = self.interactive('en', yes=True)
        self.assertEqual((asked, self.step(report)['result'], report['status']), (0, 'skipped', 'PASS'), report)
        self.assertNotIn('language', self.config())

    def test_non_interactive_process_does_not_ask(self):
        process, report = self.setup_cli('--core-source', str(self.core_src), '--core-ref', 'vtest-1')
        self.assertEqual((process.returncode, self.results(report)['language']), (0, 'skipped'), process.stderr)
        self.assertNotIn('language', self.config())

    def test_empty_and_wrong_answer_save_nothing(self):
        report, asked = self.interactive('')
        self.assertEqual((asked, self.step(report)['result'], report['status']), (1, 'skipped', 'PASS'), report)
        self.assertNotIn('language', self.config())
        self.assertFalse(any('language' in item.lower() for item in report['warnings']), report['warnings'])
        report, asked = self.interactive('deutsch')
        self.assertEqual((asked, self.step(report)['result']), (1, 'skipped'))
        self.assertNotIn('language', self.config())
        self.assertTrue(any('skillsync language set' in item for item in report['warnings']), report['warnings'])

    def test_answer_is_saved_and_a_valid_key_is_not_asked_again(self):
        report, asked = self.interactive('pl')
        self.assertEqual((asked, self.step(report)['result']), (1, 'done'))
        self.assertEqual(self.config()['language'], 'pl')
        report, asked = self.interactive('en')
        self.assertEqual((asked, self.step(report)['result']), (0, 'unchanged'))
        self.assertEqual(self.config()['language'], 'pl')

    def test_flag_changes_an_existing_key_with_a_backup_and_no_secret_in_the_output(self):
        self.setup_cli(*self.base_args(org=False, match=()))
        with self.config_file.open('a', encoding='utf-8') as handle:
            handle.write(f'language: pl\nprototype:\n  default_password: {SECRET}\n')
        original = self.config_file.read_bytes()
        for json_out in (True, False):
            with self.subTest(json_out=json_out):
                self.config_file.write_bytes(original)   # both modes do a real write, not `unchanged`
                process, report = self.setup_cli(*self.base_args(org=False, match=(), extra=('--language', 'en')),
                                                 json_out=json_out)
                self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
                self.assertNotIn(SECRET, process.stdout + process.stderr)
                if json_out:
                    self.assertEqual(self.results(report)['language'], 'done')
                else:
                    self.assertIn('[done] language: language of this machine set to en (backup: ', process.stdout)
                self.assertEqual(self.config()['language'], 'en')
        text = self.config_file.read_text(encoding='utf-8')
        self.assertIn(SECRET, text)
        self.assertEqual(yaml.safe_load(text)['language'], 'en')
        self.assertTrue(list(self.config_file.parent.glob(self.config_file.name + '.bak-*')))

    def test_unwritable_config_blocks_and_later_steps_do_not_run(self):
        from skillsync_workflow import layers, setup_wizard
        with mock.patch.object(layers, 'edit_config', side_effect=PermissionError(13, 'denied')):
            report = setup_wizard.run_setup(self.setup_args(yes=True, language='en'))
        self.assertEqual((report['status'], [item['step'] for item in report['steps']]), ('BLOCKED', ['author-email', 'language']))
        self.assertEqual(self.step(report)['result'], 'blocked')

    def test_warnings_of_layers_add_and_of_the_default_rule_reach_the_report(self):
        from skillsync_workflow import layers, setup_wizard
        real_add, real_rule = layers.layers_add, layers.layers_ensure_core_rule

        def add(*args, **kwargs):
            report = real_add(*args, **kwargs)
            report['warnings'] = report.get('warnings', []) + [f'acl of add {args[0]}']
            return report

        def rule():
            report = real_rule()
            report['warnings'] = ['acl of rule']
            return report

        with mock.patch.object(layers, 'layers_add', add), mock.patch.object(layers, 'layers_ensure_core_rule', rule):
            report = setup_wizard.run_setup(self.setup_args(yes=True))
            org = setup_wizard.run_setup(self.setup_args(yes=True, org='acme', org_source=str(self.org_src), match=['**']))
        for expected in ('acl of add core', 'acl of rule'):
            self.assertIn(expected, report['warnings'])
        self.assertIn('acl of add acme', org['warnings'])


class CommandsWithoutTextsOfTheListTest(unittest.TestCase):
    """K12 (R11) for `completion` and `servers`: they have no text of the Q13 namespaces, so "flag > key > English" holds
    because they never read a language: their output is English whatever the key says. `resources` does have texts for a
    person (the limit warnings of its text output): see `TextOutputLanguageTest`."""

    def test_no_language_is_resolved_by_these_modules(self):
        needles = ('i18n', 'effective_language', 'machine_language', 'server_language')
        for name in ('completion', 'completion_install', 'servers'):
            with self.subTest(name):
                source = (ROOT / 'skillsync_workflow' / f'{name}.py').read_text(encoding='utf-8')
                self.assertEqual([needle for needle in needles if needle in source], [])
        control = (ROOT / 'skillsync_workflow' / 'language_cli.py').read_text(encoding='utf-8')
        self.assertIn('effective_language', control)


class TextOutputLanguageTest(unittest.TestCase):
    """The text output of `resources` and `plan check` follows the effective language (machine key > manifest > `pl` in a
    project, machine key > `en` without one); their JSON stays English."""

    def setUp(self):
        import tempfile
        temporary = tempfile.TemporaryDirectory(prefix='text-language-')
        self.addCleanup(temporary.cleanup)
        self.tmp = Path(temporary.name)
        (self.tmp / 'project' / '.github').mkdir(parents=True)
        (self.tmp / 'plain').mkdir()
        self.config = self.tmp / 'config.yaml'
        patcher = mock.patch.dict(os.environ, {'SKILLSYNC_CONFIG': str(self.config)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.manifest(None)

    def manifest(self, language):
        text = 'version: 1\nproject: {name: A/B, type: local}\n' + (f'language: {language}\n' if language else '')
        (self.tmp / 'project' / '.github' / '.skillsync.yaml').write_text(text, encoding='utf-8')

    def machine(self, language):
        self.config.write_text(f'language: {language}\n' if language else '{}\n', encoding='utf-8')

    def test_resources_text_language(self):
        from skillsync_workflow import resources
        cases = ((None, None, 'pl', 'en'), (None, 'en', 'en', 'en'), ('en', 'pl', 'en', 'en'), ('pl', 'en', 'pl', 'pl'))
        for machine, manifest, in_project, without_project in cases:
            with self.subTest(machine=machine, manifest=manifest):
                self.machine(machine)
                self.manifest(manifest)
                self.assertEqual(resources.text_language(str(self.tmp / 'project')), in_project)
                self.assertEqual(resources.text_language(str(self.tmp / 'plain')), without_project)

    def test_plan_check_text_follows_the_machine_and_json_stays_english(self):
        import argparse
        from skillsync_workflow import status
        asked = []
        report = {'schema': 1, 'status': 'PASS', 'reason': '', 'plan': 'p.md', 'violations': []}
        self.manifest('pl')
        for machine, as_json, expected in (('en', False, 'en'), (None, False, 'pl'), ('pl', True, 'en')):
            with self.subTest(machine=machine, json=as_json):
                self.machine(machine)
                with mock.patch.object(status, 'check_plan', lambda root, doc, language: asked.append(language) or report), \
                        mock.patch.object(status, '_emit_plan_report', lambda *a: 0):
                    status._cmd_plan_check(argparse.Namespace(path=str(self.tmp / 'project'), doc='p.md', json=as_json, layers=None))
                self.assertEqual(asked[-1], expected)


if __name__ == '__main__':
    unittest.main()
