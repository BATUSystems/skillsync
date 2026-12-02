"""Diagnostics of the language (CORE-2400-LANG, F3c; spec K4-K8, K17, Q8 A; plan F3c).

`language-mismatch` is judged against the EFFECTIVE language of the texts (machine key beats manifest), the hint names
`skillsync language set` or the rule, never the shared manifest (F6); `manifest-language-without-layer` (doctor) warns for an explicit manifest `en` when the English layer cannot be attached to the files tracked in
the repository (F4a: they get it by the manifest key, not the machine key); `doctor` lists the skills that stay Polish (Q8 A); `status` repeats the mismatch best-effort; `watch` sees the
attached translation layer whatever the key says (K17) and the derived composites in `composed/.en`.
Every negative assertion has a positive control in the same test (a project of the same shape that DOES warn).
"""
import json
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_skillsync_attached_translation as attached  # noqa: E402
from layers_helpers import make_layer, generator_version, require_os_symlinks, write, yaml_text  # noqa: E402
from skillsync_workflow import cli, layers, translations  # noqa: E402
from tmp_paths import child, descend  # noqa: E402

MISMATCH = 'the language of the texts is'
MANIFEST = '.github/.skillsync.yaml'
OTHER_SKILL = '---\nname: other\ndescription: Opis\n---\n# Inny\n'


class DiagnosticsCase(attached.AttachedCase):
    def checkout(self, **kwargs):
        base = super().checkout(**kwargs)
        write(base / 'library' / 'skills' / 'other' / 'SKILL.md', OTHER_SKILL)
        return base

    def manifest_project(self, name, **manifest):
        path = descend(self.work, name)
        write(path / '.github' / '.skillsync.yaml', yaml_text(manifest) if manifest else '')
        return path

    def doctor(self, project):
        process = self.cli('doctor', str(project), '--json')
        self.assertNotIn('Traceback', process.stderr)
        try:
            return json.loads(process.stdout)
        except ValueError:
            self.fail(f'not JSON ({process.returncode}): {process.stdout!r} {process.stderr!r}')

    def status(self, project):
        process = self.cli('status', str(project), '--json')
        self.assertNotIn('Traceback', process.stderr)
        try:
            return process.returncode, json.loads(process.stdout)
        except ValueError:
            self.fail(f'not JSON ({process.returncode}): {process.stdout!r} {process.stderr!r}')

    @staticmethod
    def reasons(report, text):
        return [item for item in report.get('findings', []) if text in item['reason']]


class MismatchAgainstEffectiveLanguageTest(DiagnosticsCase):
    def test_machine_en_with_manifest_pl_and_the_attached_layer_is_quiet_in_doctor_and_status(self):
        self.checkout()
        self.configure(language='en')
        project = self.manifest_project('p1', language='pl')
        self.assertEqual(self.ids(self.resolve('p1')), ['core', 'core-en'])
        self.assertEqual(self.reasons(self.doctor(project), MISMATCH), [])
        code, report = self.status(project)
        self.assertEqual([item for item in report['findings'] if MISMATCH in item], [], report)
        # control: the same machine key, but the attached layer is gone -> the texts are en, the skills pl -> a warning
        import shutil
        shutil.rmtree(descend(self.base, 'layers/core-en'))
        found = self.reasons(self.doctor(project), MISMATCH)
        self.assertEqual([item['level'] for item in found], ['warning'], found)

    def test_machine_pl_with_a_translation_layer_in_the_rule_warns_and_names_the_rule(self):
        self.checkout()
        en = descend(self.base, 'layers/core-en')
        self.configure(language='pl', layers_extra=[('core-en', 'org', en, {'translation': True})])
        project = self.manifest_project('p2', language='pl')
        found = self.reasons(self.doctor(project), MISMATCH)
        self.assertEqual(len(found), 1, found)
        self.assertEqual((found[0]['level'], found[0]['path']), ('warning', MANIFEST))
        reason = found[0]['reason']
        self.assertIn('layer_rules[0]', reason)
        self.assertIn('core-en', reason)
        self.assertIn('`skillsync language set en`', reason)
        code, report = self.status(project)
        self.assertEqual(len([item for item in report['findings'] if MISMATCH in item]), 1, report)

    def test_machine_pl_beats_a_manifest_en_so_the_language_is_pl_and_the_en_skills_mismatch(self):
        """The machine key decides: with `pl` the texts are Polish whatever the manifest says (K3), and the rule's English layer disagrees."""
        self.checkout()
        en = descend(self.base, 'layers/core-en')
        self.configure(language='pl', layers_extra=[('core-en', 'org', en, {'translation': True})])
        project = self.manifest_project('p3', language='en')
        found = self.reasons(self.doctor(project), MISMATCH)
        self.assertEqual(len(found), 1, found)
        self.assertIn("'pl'", found[0]['reason'])
        self.assertIn('machine', found[0]['reason'])

    def test_manifest_en_without_machine_key_and_without_layer_names_the_machine_key(self):
        self.checkout()
        self.configure(language=None)
        project = self.manifest_project('p4', language='en')
        found = self.reasons(self.doctor(project), MISMATCH)
        self.assertEqual(len(found), 1, found)
        reason = found[0]['reason']
        self.assertIn('`skillsync language set en`', reason)
        self.assertNotIn('set `language` in the manifest', reason)
        code, report = self.status(project)
        self.assertEqual(len([item for item in report['findings'] if MISMATCH in item]), 1, report)

    def test_no_key_anywhere_is_quiet(self):
        self.checkout()
        self.configure(language=None)
        project = self.manifest_project('p5')
        self.assertEqual(self.reasons(self.doctor(project), MISMATCH), [])
        code, report = self.status(project)
        self.assertEqual([item for item in report['findings'] if MISMATCH in item], [])
        # control: an explicit manifest `en` on the same machine warns
        explicit = self.manifest_project('p5b', language='en')
        self.assertEqual(len(self.reasons(self.doctor(explicit), MISMATCH)), 1)

    def test_the_old_false_positive_is_gone_function_level(self):
        """Machine en + manifest pl, layers of the set in en: the language handed in is the EFFECTIVE one (en), so no finding;
        the same set judged with the manifest language pl is the old false mismatch (control: the check still fires)."""
        self.checkout()
        self.configure(language='en')
        layerset = self.resolve()
        self.assertEqual(translations.language_findings(layerset, 'en', 'machine'), [])
        old = translations.language_findings(layerset, 'pl', 'manifest')
        self.assertEqual([item['code'] for item in old], ['language-mismatch'])

    def test_the_source_is_named_and_a_flag_source_is_accepted(self):
        self.checkout()
        self.configure(language=None)
        layerset = self.resolve()
        for source in ('flag', 'machine', 'manifest'):
            with self.subTest(source=source):
                message = translations.language_findings(layerset, 'en', source)[0]['message']
                self.assertIn(f'from the {source} setting', message)
                # the machine key already says `en`: setting it again changes nothing, so the command is not advised
                self.assertEqual('`skillsync language set en`' in message, source != 'machine', message)
        self.assertNotIn('from the', translations.language_findings(layerset, 'en', 'default')[0]['message'])
        self.assertNotIn('from the', translations.language_findings(layerset, 'en')[0]['message'])


class ManifestLanguageWithoutLayerTest(DiagnosticsCase):
    """K6, K16 after F4a: a file tracked in the shared repository gets the translation layer by the MANIFEST key (Z4, L2 A), whatever the
    machine key says; so `manifest-language-without-layer` is a warning only when the layer cannot be attached to such a file (no
    `layers/core-en` in the core checkout, `isolation.allowed_layers` without `core-en`), never because the machine key is missing."""
    CODE = 'cannot be attached to the files tracked in the repository'

    def warns(self, name, machine, **manifest):
        self.configure(language=machine, **manifest.pop('config', {}))
        return self.reasons(self.doctor(self.manifest_project(name, **manifest)), self.CODE)

    def test_an_explicit_manifest_en_where_the_layer_cannot_be_attached_warns_in_doctor(self):
        self.checkout(translation=False)
        for machine in (None, 'pl', 'en'):
            with self.subTest(machine=machine):
                found = self.warns(f'm-{machine}', machine, language='en')
                self.assertEqual([(item['level'], item['path']) for item in found], [('warning', MANIFEST)], found)
                self.assertIn('stay in Polish', found[0]['reason'])
        # control: the same projects with a valid layers/core-en in the checkout do not warn at all
        self.checkout()
        for machine in (None, 'pl', 'en'):
            with self.subTest(control=machine):
                self.assertEqual(self.warns(f'c-{machine}', machine, language='en'), [])

    def test_an_explicit_manifest_en_with_the_layer_attachable_is_quiet_for_machine_none_and_pl(self):
        """The old contract (a warning because the machine key is not `en`) is gone: the manifest key attaches the layer to tracked files."""
        self.checkout()
        for machine in (None, 'pl'):
            with self.subTest(machine=machine):
                self.assertEqual(self.warns(f'q-{machine}', machine, language='en'), [])
        # positive control: the very same projects DO warn once the checkout has no layer
        import shutil
        shutil.rmtree(descend(self.base, 'layers/core-en'))
        self.assertEqual(len(self.warns('q-ctl', None, language='en')), 1)

    def test_isolation_without_core_en_warns_and_with_it_does_not(self):
        self.checkout()
        found = self.warns('i-no', None, language='en', config={'isolation': {'allowed_layers': ['core']}})
        self.assertEqual(len(found), 1, found)
        self.assertIn('allowed_layers', found[0]['reason'])
        self.assertEqual(self.warns('i-yes', None, language='en', config={'isolation': {'allowed_layers': ['core', 'core-en']}}), [])

    def test_no_warning_without_the_key_or_for_pl_and_the_control_warns(self):
        self.checkout(translation=False)
        self.configure(language=None)
        control = self.reasons(self.doctor(self.manifest_project('c-en', language='en')), self.CODE)
        self.assertEqual(len(control), 1)  # positive control: this checkout does warn for en
        self.assertEqual(self.reasons(self.doctor(self.manifest_project('c-none')), self.CODE), [])
        self.assertEqual(self.reasons(self.doctor(self.manifest_project('c-pl', language='pl')), self.CODE), [])
        self.configure(language='en')   # the machine key does not change the verdict for the manifest key en
        self.assertEqual(len(self.reasons(self.doctor(self.manifest_project('c-en2', language='en')), self.CODE)), 1)
        self.assertEqual(self.reasons(self.doctor(self.manifest_project('c-none2')), self.CODE), [])

    def test_machine_en_with_a_failed_attachment_names_the_cause_not_the_missing_key(self):
        self.checkout(translation=False)
        self.configure(language='en')
        found = self.reasons(self.doctor(self.manifest_project('m-fail', language='en')), self.CODE)
        self.assertEqual(len(found), 1, found)
        reason = found[0]['reason']
        self.assertIn('Translation layer core-en is not attached', reason)   # the cause of the attachment, as in the layer-set note
        self.assertIn('layers/core-en', reason)
        self.assertNotIn('only for the machine key', reason)
        self.assertNotIn('is set, but the layer core-en is not attached', reason)
        self.configure(language=None)   # the same cause without the machine key: the text never blames the missing key
        control = self.reasons(self.doctor(self.manifest_project('m-nokey', language='en')), self.CODE)
        self.assertIn('Translation layer core-en is not attached', control[0]['reason'])
        self.assertNotIn('only for the machine key', control[0]['reason'])

    def test_language_mismatch_with_machine_en_and_no_layer_points_at_the_layer_not_the_key(self):
        self.checkout(translation=False)
        self.configure(language='en')
        layerset = self.resolve()
        text = translations.language_findings(layerset, 'en', 'machine')[0]['message']
        self.assertIn('already set', text)
        self.assertIn('translation-layer-', text)
        self.assertNotIn('language set', text)
        control = translations.language_findings(layerset, 'en', 'manifest')[0]['message']   # not the machine key: asking for it is right
        self.assertIn('`skillsync language set en`', control)

    def test_status_does_not_emit_it(self):
        """K6 gives the warning to `doctor` only in F3c (the `link` variant waits for F4)."""
        self.checkout()
        self.configure(language=None)
        code, report = self.status(self.manifest_project('s-en', language='en'))
        self.assertEqual([item for item in report['findings'] if self.CODE in item], [])

    def test_the_translation_function_codes(self):
        self.checkout(translation=False)
        self.configure(language=None)
        layerset = self.resolve()
        self.assertEqual([i['code'] for i in translations.manifest_language_findings(layerset, 'en')], ['manifest-language-without-layer'])
        self.assertEqual(translations.manifest_language_findings(layerset, 'pl'), [])
        self.assertEqual(translations.manifest_language_findings(layerset, None), [])
        self.checkout()   # a valid layers/core-en: attachable to tracked files whatever the machine key is
        for machine in (None, 'pl', 'en'):
            with self.subTest(machine=machine):
                self.configure(language=machine)
                self.assertEqual(translations.manifest_language_findings(self.resolve(f'f-{machine}'), 'en'), [])

    def test_a_set_chosen_by_hand_or_without_a_rule_gives_no_finding(self):
        self.checkout(translation=False)
        self.configure(language=None)
        control = translations.manifest_language_findings(self.resolve(), 'en')
        self.assertEqual(len(control), 1)   # positive control
        by_hand = layers.resolve_layers(self.project('byhand'), layers=[f'core={self.base / "library"}'])   # `--layer`: the set is not the rule's (origin != rule)
        self.assertNotEqual(by_hand.origin, 'rule')
        self.assertEqual(translations.manifest_language_findings(by_hand, 'en'), [])


class UntranslatedSkillsInfoTest(DiagnosticsCase):
    def info(self, report):
        return [item for item in report['findings'] if item['path'] == 'skills' and 'without a translation' in item['reason']]

    def test_english_machine_lists_the_skills_the_core_keeps(self):
        self.checkout()
        self.configure(language='en')
        project = self.manifest_project('q1', skills=['feature', 'other'])
        found = self.info(self.doctor(project))
        self.assertEqual([item['level'] for item in found], ['info'], found)
        self.assertIn('other', found[0]['reason'].split(': ')[-1].split(', '))
        self.assertNotIn('feature', found[0]['reason'].split(': ')[-1].split(', '))

    def test_polish_machine_has_no_such_info(self):
        self.checkout()
        self.configure(language='en')
        self.assertEqual(len(self.info(self.doctor(self.manifest_project('q2', skills=['feature', 'other'])))), 1)  # control
        self.configure(language='pl')
        self.assertEqual(self.info(self.doctor(self.manifest_project('q3', skills=['feature', 'other']))), [])

    def test_everything_translated_gives_no_info(self):
        self.checkout(en_files={'skills/feature/SKILL.md': attached.EN_SKILL, 'skills/other/SKILL.md': attached.EN_SKILL.replace('feature', 'other')})
        self.configure(language='en')
        self.assertEqual(self.info(self.doctor(self.manifest_project('q4', skills=['feature', 'other']))), [])

    def test_function_level_list_is_sorted_and_empty_at_pl(self):
        self.checkout()
        self.configure(language='en')
        layerset = self.resolve()
        self.assertEqual(translations.untranslated_skills(layerset, ['other', 'feature']), ['other'])
        self.configure(language='pl')
        self.assertEqual(translations.untranslated_skills(self.resolve(), ['other', 'feature']), [])


class StatusBestEffortTest(DiagnosticsCase):
    def test_a_broken_machine_config_never_breaks_status(self):
        self.checkout()
        self.configure(language=None)
        project = self.manifest_project('b1', language='en')   # manifest en without a layer: the mismatch is reported
        code, good = self.status(project)
        self.assertEqual(code, 0, good)
        positive = [item for item in good.get('findings', []) if MISMATCH in item]
        self.assertEqual(len(positive), 1, good)   # positive control: with a sound config this project warns
        self.config_file.write_text('layers: [unclosed\n  language: : :\n', encoding='utf-8')
        code, report = self.status(project)
        self.assertEqual(code, 0, report)
        self.assertIn('status', report)
        self.assertEqual([item for item in report.get('findings', []) if MISMATCH in item], [])

    def test_a_non_string_language_key_does_not_raise(self):
        self.checkout()
        self.configure(language=['en'])
        code, report = self.status(self.manifest_project('b2', language='en'))
        self.assertEqual(code, 0, report)

    def test_a_project_without_a_matching_rule_does_not_raise(self):
        self.checkout()
        self.configure(language='en', rules=False)
        code, report = self.status(self.manifest_project('b3'))
        self.assertIn('status', report)
        self.assertNotIn('Traceback', json.dumps(report))


class WatchTest(DiagnosticsCase):
    def machine(self):
        return cli.machine_config(cli.load_config())

    def keys(self, machine):
        return [layers._path_key(root) for root in cli.watch_roots(machine)]

    def attached_key(self):
        return layers._path_key(descend(self.base, 'layers/core-en'))

    def test_the_attached_layer_is_watched_whatever_the_key_says(self):
        self.checkout()
        for language in ('pl', None, 'en'):
            with self.subTest(language=language):
                self.configure(language=language)
                self.assertIn(self.attached_key(), self.keys(self.machine()))

    def test_no_duplicate_when_the_layer_is_configured_and_attached(self):
        self.checkout()
        en = descend(self.base, 'layers/core-en')
        self.configure(language='en', layers_extra=[('core-en', 'org', en, {'translation': True})])
        keys = self.keys(self.machine())
        self.assertEqual(keys.count(self.attached_key()), 1, keys)

    def test_a_missing_directory_adds_nothing_and_a_polish_machine_without_the_checkout_layer_is_unchanged(self):
        self.checkout(translation=False)
        self.configure(language='en')
        keys = self.keys(self.machine())
        self.assertNotIn(self.attached_key(), keys)
        self.checkout()
        self.assertIn(self.attached_key(), self.keys(self.machine()))  # control: same machine, the directory appears

    def test_a_symlink_on_the_path_to_the_attached_layer_is_not_watched(self):
        require_os_symlinks(self)
        base = self.checkout()
        self.configure(language='pl')
        key = self.attached_key()
        self.assertIn(key, self.keys(self.machine()))   # control: the clean path is watched
        real = child(self.work, 'real-layers')
        (base / 'layers').rename(real)
        os.symlink(os.path.relpath(real, base), base / 'layers')
        self.assertTrue(Path(base, 'layers', 'core-en', 'layer.yaml').exists())
        self.assertIsNone(layers.attached_translation_root(self.machine()))
        self.assertNotIn(key, self.keys(self.machine()))

    def test_watch_snapshot_sees_a_change_in_composed_en(self):
        self.checkout()
        self.configure(language='en')
        composed = layers.composed_root()
        target = composed / '.en' / 'feature' / 'abc123' / 'SKILL.md'
        write(target, 'one\n')
        before = cli.watch_snapshot(self.machine())
        self.assertIn(str(target), before)
        write(descend(composed / '.en' / 'feature' / 'abc123', 'extra.md'), 'two\n')
        after_new = cli.watch_snapshot(self.machine())
        self.assertNotEqual(before, after_new)
        stat = target.stat()
        os.utime(target, (stat.st_atime, stat.st_mtime + 10))
        self.assertNotEqual(after_new, cli.watch_snapshot(self.machine()))
        # control: an unchanged tree gives an equal snapshot
        self.assertEqual(cli.watch_snapshot(self.machine()), cli.watch_snapshot(self.machine()))

    def test_watch_snapshot_sees_a_change_in_the_attached_layer(self):
        self.checkout()
        self.configure(language='pl')
        before = cli.watch_snapshot(self.machine())
        skill = descend(self.base, 'layers/core-en') / 'skills' / 'feature' / 'SKILL.md'
        stat = skill.stat()
        os.utime(skill, (stat.st_atime, stat.st_mtime + 10))
        self.assertNotEqual(before, cli.watch_snapshot(self.machine()))


if __name__ == '__main__':
    unittest.main()
