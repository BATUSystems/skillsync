"""The attached translation layer `core-en` (CORE-2400-LANG, F3b; spec Z3, Q1 A, Q2 A, K5-K7, K16; plan W6, W7).

With the machine key `language: en` the core checkout lends its own `layers/core-en` to every set that has the core. The path comes only from the
machine config entry of the core; the layer is validated BEFORE it is attached (a bad one is a `[warn]` note, never a `blocked` finding that would
stop a project) and is never writable.
"""
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from layers_helpers import (LayersCase, ComposeCase, generator_version, make_layer, require_os_symlinks,  # noqa: E402
                            write, yaml_text)
from skillsync_workflow import layers, translations  # noqa: E402
from tmp_paths import child, descend  # noqa: E402

PL_SKILL = '---\nname: feature\ndescription: Opis\n---\n# Funkcja\n\n## Krok\n\ntekst\n'
EN_SKILL = '---\nname: feature\ndescription: Description\n---\n# Feature\n\n## Step\n\ntext\n'
EN_META = {'translation_of': 'core', 'language': 'en'}


def relative_symlink(target, link):
    os.symlink(os.path.relpath(target, Path(link).parent), link)


class AttachedCase(LayersCase):
    """A core checkout `<work>/checkout` with `library/` (the core layer) and `layers/core-en/` (its translation)."""

    def checkout(self, *, translation=True, extra_meta=None, en_files=None, **layer_kwargs):
        base = child(self.work, 'checkout')
        make_layer(child(base, 'library'), 'core', 'core', {'skills/feature/SKILL.md': PL_SKILL}, version=generator_version())
        if translation:
            meta = dict(EN_META if extra_meta is None else extra_meta)
            make_layer(descend(base, 'layers/core-en'), 'core-en', 'org', {'skills/feature/SKILL.md': EN_SKILL} if en_files is None else en_files,
                       extra_meta=meta, **layer_kwargs)
        self.base = base
        return base

    def configure(self, *, language='en', rules=True, layers_extra=(), **extra):
        entries = [('core', 'core', self.base, {'subdir': 'library'}), *layers_extra]
        use = [item[0] for item in entries]
        if language is not None:
            extra['language'] = language
        self.write_config(entries, [(['**'], use)] if rules else [], **extra)

    def resolve(self, name='proj'):
        return layers.resolve_layers(self.project(name))

    def ids(self, layerset):
        return [layer.id for layer in layerset.layers]

    def warning_codes(self, layerset):
        return [item['code'] for item in layerset.notes if item['severity'] == 'warning']

    def gate_lines(self, layerset):
        """What `LayerGate` decides for this set: (refused, printed lines)."""
        from io import StringIO
        from contextlib import redirect_stdout
        from skillsync_workflow import cli
        out = StringIO()
        with redirect_stdout(out):
            refused = cli.LayerGate().blocked(self.work, layerset)
        return refused, out.getvalue().splitlines()


class AttachmentTest(AttachedCase):
    def test_english_machine_attaches_the_translation_right_after_the_core(self):
        self.checkout()
        self.configure()
        layerset = self.resolve()
        self.assertEqual(self.ids(layerset), ['core', 'core-en'])
        layer = layerset.layers[1]
        self.assertTrue(layer.is_translation)
        self.assertTrue(layer.attached)
        self.assertEqual(layer.kind, 'org')
        self.assertFalse(layer.writable)
        self.assertEqual(layer.root, descend(self.base, 'layers/core-en'))
        self.assertEqual(layerset.resolve('skills/feature/SKILL.md')[0].id, 'core-en')

    def test_the_translation_comes_before_the_other_layers_of_the_rule(self):
        self.checkout()
        org = self.layer_dir('org', 'org', {'skills/x/SKILL.md': '---\nname: x\ndescription: d\n---\nx\n'})
        self.configure(layers_extra=[('org', 'org', org)])
        self.assertEqual(self.ids(self.resolve()), ['core', 'core-en', 'org'])

    def test_polish_and_missing_key_attach_nothing(self):
        self.checkout()
        for language in ('pl', None, 'de', 'EN'):
            with self.subTest(language=language):
                self.configure(language=language)
                layerset = self.resolve()
                self.assertEqual(self.ids(layerset), ['core'])
                self.assertEqual([item for item in layerset.notes if 'core-en' in item['message']], [])

    def test_non_string_language_key_attaches_nothing(self):
        self.checkout()
        self.configure(language=['en'])
        self.assertEqual(self.ids(self.resolve()), ['core'])

    def test_a_manifest_language_never_attaches(self):
        """R3-3: the layer set of local files follows the machine key; the manifest cannot ask for it."""
        self.checkout()
        self.configure(language='pl')
        project = self.project('mproj')
        write(project / '.github' / '.skillsync.yaml', yaml_text({'language': 'en'}))
        self.assertEqual(self.ids(layers.resolve_layers(project)), ['core'])

    def test_no_attachment_without_the_core_in_the_set(self):
        self.checkout()
        org = self.layer_dir('org', 'org', {'skills/x/SKILL.md': '---\nname: x\ndescription: d\n---\nx\n'})
        self.write_config([('core', 'core', self.base, {'subdir': 'library'}), ('org', 'org', org)], [(['**'], ['org'])], language='en')
        layerset = self.resolve()
        self.assertEqual(self.ids(layerset), ['org'])

    def test_outside_a_project_the_all_origin_attaches_too(self):
        self.checkout()
        self.configure(rules=False)
        layerset = layers.resolve_layers(cwd=self.work)
        self.assertEqual(layerset.origin, 'all')
        self.assertEqual(self.ids(layerset), ['core', 'core-en'])

    def test_override_origin_never_attaches(self):
        self.checkout()
        self.configure()
        core_root = descend(self.base, 'library')
        layerset = layers.resolve_layers(self.project('p'), layers=[f'core={core_root}'])
        self.assertEqual(layerset.origin, 'override')
        self.assertEqual(self.ids(layerset), ['core'])

    def test_the_path_comes_only_from_the_core_entry_of_the_config(self):
        """A sibling `core-en` directory elsewhere, a project file or a manifest cannot move the layer."""
        self.checkout()
        elsewhere = make_layer(child(self.work, 'elsewhere'), 'core-en', 'org', {'skills/feature/SKILL.md': 'x\n'}, extra_meta=EN_META)
        self.configure()
        project = self.project('pp')
        write(project / '.github' / '.skillsync.yaml', yaml_text({'layers': [{'id': 'core-en', 'path': str(elsewhere)}]}))
        layerset = layers.resolve_layers(project)
        self.assertEqual([layer.root for layer in layerset.layers if layer.id == 'core-en'], [descend(self.base, 'layers/core-en')])

    def test_a_translation_declared_under_another_id_wins_and_nothing_is_attached(self):
        self.checkout()
        other = self.layer_dir('de-en', 'org', {'skills/feature/SKILL.md': EN_SKILL}, extra_meta=EN_META)
        self.write_config([('core', 'core', self.base, {'subdir': 'library'}), ('mine', 'org', other, {'translation': True})],
                          [(['**'], ['core', 'mine'])], language='en')
        layerset = self.resolve()
        self.assertEqual(self.ids(layerset), ['core', 'mine'])
        self.assertFalse(any(layer.attached for layer in layerset.layers))

    def test_an_explicit_core_en_in_the_rule_is_not_duplicated(self):
        self.checkout()
        self.configure(layers_extra=[('core-en', 'org', self.base, {'subdir': 'layers/core-en', 'translation': True})])
        layerset = self.resolve()
        self.assertEqual(self.ids(layerset), ['core', 'core-en'])
        self.assertFalse(layerset.layers[1].attached)   # the configured one, not the implicit one

    def test_a_plain_layer_that_already_has_the_id_core_en_gets_no_second_one(self):
        """The id is unique in a set: a non-translation layer named `core-en` in the rule keeps its place and nothing is attached."""
        self.checkout()
        plain = self.layer_dir('core-en', 'org', {'skills/y/SKILL.md': '---\nname: y\ndescription: d\n---\ny\n'})
        self.configure(layers_extra=[('core-en', 'org', plain)])
        layerset = self.resolve()
        self.assertEqual(self.ids(layerset), ['core', 'core-en'])
        self.assertEqual(layerset.layers[1].root, plain)
        self.assertFalse(layerset.layers[1].attached)

    def test_a_core_en_entry_outside_the_rule_does_not_block_the_attachment_and_is_not_duplicated(self):
        self.checkout()
        self.write_config([('core', 'core', self.base, {'subdir': 'library'}),
                           ('core-en', 'org', self.base, {'subdir': 'layers/core-en', 'translation': True})],
                          [(['**'], ['core'])], language='en')
        layerset = self.resolve()
        self.assertEqual(self.ids(layerset), ['core', 'core-en'])
        self.assertEqual(len(set(self.ids(layerset))), len(self.ids(layerset)))

    def test_the_polish_machine_with_a_manual_core_en_in_the_rule_keeps_the_rule(self):
        """Q2 A: an explicit translation in the matching rule wins over the machine language."""
        self.checkout()
        self.configure(language='pl', layers_extra=[('core-en', 'org', self.base, {'subdir': 'layers/core-en', 'translation': True})])
        self.assertEqual(self.ids(self.resolve()), ['core', 'core-en'])


class LibraryPathConfigTest(AttachedCase):
    """A core entry `path: <checkout>/library` without `subdir`: the checkout is never guessed from the parent, the note says how to fix it."""

    def configure_core(self, **entry):
        self.write_config([('core', 'core', entry.pop('path'), entry)], [(['**'], ['core'])], language='en')

    def message(self, layerset):
        return ' '.join(item['message'] for item in layerset.notes if item['code'] == 'translation-layer-invalid')

    def test_the_library_path_form_gets_the_repair_line_and_the_subdir_form_attaches(self):
        base = self.checkout()
        self.configure_core(path=child(base, 'library'))
        layerset = self.resolve()
        self.assertEqual(self.ids(layerset), ['core'])
        message = self.message(layerset)
        self.assertIn(f'`path: {base.as_posix()}` and `subdir: library`', message)
        self.assertIn('config.yaml', message)
        self.configure_core(path=base, subdir='library')   # the repaired form
        repaired = self.resolve('p2')
        self.assertEqual(self.ids(repaired), ['core', 'core-en'])
        self.assertEqual(self.message(repaired), '')

    def test_a_translation_not_allowed_by_isolation_gets_the_repair_line_too(self):
        base = self.checkout()
        isolation = {'allowed_layers': ['core']}   # without core-en
        self.write_config([('core', 'core', child(base, 'library'))], [(['**'], ['core'])], language='en', isolation=isolation)
        layerset = self.resolve()
        self.assertEqual(self.ids(layerset), ['core'])
        messages = [item['message'] for item in layerset.notes if item['code'] == 'translation-layer-not-allowed']
        self.assertEqual(len(messages), 1, layerset.notes)
        self.assertIn(f'`path: {base.as_posix()}` and `subdir: library`', messages[0])
        self.assertIn('config.yaml', messages[0])
        # control: the same refusal of a core entry in the `subdir` form has nothing to repair
        self.write_config([('core', 'core', base, {'subdir': 'library'})], [(['**'], ['core'])], language='en', isolation=isolation)
        messages = [item['message'] for item in self.resolve('p2').notes if item['code'] == 'translation-layer-not-allowed']
        self.assertEqual(len(messages), 1)
        self.assertNotIn('subdir: library', messages[0])

    def test_no_repair_line_without_a_translation_beside_the_library(self):
        base = self.checkout(translation=False)
        self.configure_core(path=child(base, 'library'))
        message = self.message(self.resolve())
        self.assertIn('there is no directory layers/core-en', message)
        self.assertNotIn('subdir: library', message)


class ValidationTest(AttachedCase):
    """K6: a layer that does not validate is not attached; the note is a `[warn]`, never `blocked`; the project goes on."""

    def assert_not_attached(self, expect_code='translation-layer-invalid', fragment=None):
        self.configure()
        layerset = self.resolve()
        self.assertEqual(self.ids(layerset), ['core'])
        self.assertIn(expect_code, self.warning_codes(layerset))
        if fragment:
            self.assertTrue(any(fragment in item['message'] for item in layerset.notes), layerset.notes)
        refused, lines = self.gate_lines(layerset)
        self.assertFalse(refused, lines)
        self.assertTrue(any(line.startswith('[warn] layers:') and 'core-en' in line for line in lines), lines)
        self.assertEqual([line for line in lines if line.startswith('[blocked]')], [])
        blocked = [item for item in layers.check_layers(layerset, hooks=False, trust=True, orphans=False) if item['severity'] == 'blocked']
        self.assertEqual(blocked, [])
        return layerset

    def test_a_missing_directory(self):
        self.checkout(translation=False)
        self.assert_not_attached(fragment='no directory')

    def test_a_directory_that_is_a_file(self):
        self.checkout(translation=False)
        write(descend(self.base, 'layers/core-en'), 'file\n')
        self.assert_not_attached()

    def test_no_layer_yaml(self):
        self.checkout(meta=False)
        self.assert_not_attached(fragment='layer.yaml')

    def test_an_unparsable_layer_yaml(self):
        self.checkout()
        write(descend(self.base, 'layers/core-en/layer.yaml'), 'schema: [1\n')
        self.assert_not_attached()

    def test_a_meta_that_breaks_the_schema(self):
        self.checkout(extra_meta={'translation_of': 'other', 'language': 'en'})
        self.assert_not_attached()

    def test_a_wrong_id(self):
        base = self.checkout()
        write(descend(base, 'layers/core-en/layer.yaml'),
              yaml_text({'schema': 1, 'id': 'impostor', 'kind': 'org', 'version': '1.0.0', 'core_min': generator_version(), **EN_META}))
        self.assert_not_attached(fragment='id')

    def test_a_wrong_kind(self):
        base = self.checkout()
        write(descend(base, 'layers/core-en/layer.yaml'),
              yaml_text({'schema': 1, 'id': 'core-en', 'kind': 'personal', 'version': '1.0.0', 'core_min': generator_version()}))
        self.assert_not_attached()

    def test_no_translation_of(self):
        self.checkout(extra_meta={'language': 'en'})
        self.assert_not_attached(fragment='translation_of')

    def test_a_wrong_language(self):
        self.checkout(extra_meta={'translation_of': 'core', 'language': 'de'})
        self.assert_not_attached(fragment='language')

    def test_no_language(self):
        self.checkout(extra_meta={'translation_of': 'core'})
        self.assert_not_attached(fragment='language')

    def test_no_version(self):
        self.checkout(version=None)
        self.assert_not_attached(fragment='version')

    def test_no_core_min(self):
        self.checkout(core_min=False)
        self.assert_not_attached(fragment='core_min')

    def test_a_core_min_above_the_generator(self):
        self.checkout(core_min='99.0.0')
        self.assert_not_attached(fragment='99.0.0')

    def test_a_required_layer_that_is_not_active(self):
        self.checkout(requires=['not-there'])
        self.assert_not_attached(fragment='not-there')

    def test_a_symlink_on_the_path_to_the_layer(self):
        require_os_symlinks(self)
        base = self.checkout()
        real = child(self.work, 'real-layers')
        (base / 'layers').rename(real)
        relative_symlink(real, base / 'layers')
        self.assertTrue((base / 'layers' / 'core-en' / 'layer.yaml').exists())
        self.assert_not_attached(fragment='symlink')
        self.assertTrue((base / 'layers' / 'core-en').exists())

    def test_the_layer_directory_itself_a_symlink(self):
        require_os_symlinks(self)
        base = self.checkout()
        real = child(self.work, 'real-en')
        (base / 'layers' / 'core-en').rename(real)
        relative_symlink(real, base / 'layers' / 'core-en')
        self.assert_not_attached(fragment='symlink')

    def test_a_valid_layer_gives_no_warning_and_the_gate_passes(self):
        self.checkout()
        self.configure()
        layerset = self.resolve()
        self.assertEqual(self.warning_codes(layerset), [])
        refused, lines = self.gate_lines(layerset)
        self.assertFalse(refused, lines)
        self.assertEqual([line for line in lines if 'core-en' in line], [])

    def test_a_bad_layer_does_not_stop_link_of_the_project(self):
        self.checkout(extra_meta={'translation_of': 'core', 'language': 'de'})
        self.configure()
        project = child(self.work, 'p1')
        write(project / '.github' / '.skillsync.yaml', yaml_text({'version': 1, 'skills': ['feature'], 'claude': False, 'mcp': False}))
        process = self.cli('link', str(project))
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        self.assertRegex(process.stdout, r'\[warn\] layers: .*core-en')
        self.assertNotIn('[blocked]', process.stdout)
        self.assertTrue((project / '.github' / 'skills' / 'feature').exists())
        self.assertIn('Opis', (project / '.github' / 'skills' / 'feature' / 'SKILL.md').read_text(encoding='utf-8'))


class IsolationTest(AttachedCase):
    """K16: `isolation.allowed_layers` binds the attached layer like any other."""

    def test_a_list_without_core_en_does_not_attach_and_warns(self):
        self.checkout()
        self.configure(isolation={'allowed_layers': ['core']})
        layerset = self.resolve()
        self.assertEqual(self.ids(layerset), ['core'])
        self.assertIn('translation-layer-not-allowed', self.warning_codes(layerset))
        refused, lines = self.gate_lines(layerset)
        self.assertFalse(refused, lines)

    def test_a_list_with_core_en_attaches(self):
        self.checkout()
        self.configure(isolation={'allowed_layers': ['core', 'core-en']})
        layerset = self.resolve()
        self.assertEqual(self.ids(layerset), ['core', 'core-en'])
        self.assertEqual(self.warning_codes(layerset), [])

    def test_isolation_findings_do_not_name_core_en_when_it_is_not_attached(self):
        self.checkout()
        for language in ('pl', None):
            with self.subTest(language=language):
                self.configure(language=language, isolation={'allowed_layers': ['core']})
                found = layers.isolation_findings(layers.load_machine_config())
                self.assertEqual([item for item in found if item.get('layer') == 'core-en' or 'core-en' in item['message']], [])

    def test_isolation_findings_name_core_en_only_when_it_really_is_attached(self):
        self.checkout()
        self.configure(isolation={'allowed_layers': ['core', 'core-en']})
        config = layers.load_machine_config()
        self.assertEqual([item for item in layers.isolation_findings(config) if item['severity'] == 'error' and 'core-en' in item['message']], [])
        # not listed: not attached, so not an isolation error either (the warning of resolution is the only report)
        self.configure(isolation={'allowed_layers': ['core']})
        self.assertEqual([item for item in layers.isolation_findings(layers.load_machine_config()) if 'core-en' in item['message']], [])

    def test_an_invalid_layer_is_not_an_isolation_finding(self):
        self.checkout(extra_meta={'translation_of': 'core', 'language': 'de'})
        self.configure(isolation={'allowed_layers': ['core', 'core-en']})
        found = layers.isolation_findings(layers.load_machine_config())
        self.assertEqual([item for item in found if 'core-en' in item['message']], [])

    def test_isolation_still_flags_other_configured_layers_not_on_the_list(self):
        self.checkout()
        org = self.layer_dir('org', 'org', {'skills/x/SKILL.md': '---\nname: x\ndescription: d\n---\nx\n'})
        self.configure(layers_extra=[('org', 'org', org)], isolation={'allowed_layers': ['core', 'core-en']})
        found = layers.isolation_findings(layers.load_machine_config())
        self.assertTrue(any(item['code'] == 'isolation-layer-not-allowed' and item.get('layer') == 'org' for item in found), found)

    def test_layers_check_isolation_command(self):
        self.checkout()
        self.configure(isolation={'allowed_layers': ['core', 'core-en']})
        process = self.cli('layers', 'check', '--isolation', '--json', cwd=self.work)
        self.assertNotIn('Traceback', process.stderr)
        data = json.loads(process.stdout)
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        self.assertEqual(data.get('status'), 'PASS', data)
        self.assertNotIn('core-en', ''.join(item.get('message', '') for item in data.get('findings', [])
                                           if item.get('severity') in ('error', 'blocked')))


class OverrideAndChildProcessTest(AttachedCase):
    """K7: the status of a translation passes through `--layer` only for the computed path."""

    def test_layer_argv_of_an_attached_set_restores_the_translation_in_a_child(self):
        self.checkout()
        self.configure()
        layerset = self.resolve()
        argv = layers.layer_argv(layerset)
        self.assertIn(f'core-en={descend(self.base, "layers/core-en")}', argv)
        values = [argv[index + 1] for index in range(0, len(argv), 2)]
        rebuilt = layers.resolve_layers(self.project('child'), layers=values)
        self.assertEqual(self.ids(rebuilt), ['core', 'core-en'])
        layer = rebuilt.layers[1]
        self.assertTrue(layer.is_translation)
        self.assertFalse(layer.writable)
        self.assertEqual(rebuilt.origin, 'override')

    def test_layer_flag_with_another_path_has_no_translation_status(self):
        self.checkout()
        self.configure()
        foreign = make_layer(child(self.work, 'foreign'), 'core-en', 'org', {'skills/feature/SKILL.md': 'FOREIGN\n'}, extra_meta=EN_META)
        core_root = descend(self.base, 'library')
        rebuilt = layers.resolve_layers(self.project('p'), layers=[f'core={core_root}', f'core-en={foreign}'])
        layer = next(item for item in rebuilt.layers if item.id == 'core-en')
        self.assertFalse(layer.is_translation)
        self.assertFalse(layer.attached)

    def test_layer_flag_with_another_path_has_no_status_even_with_a_configured_entry_of_another_path(self):
        self.checkout()
        foreign = make_layer(child(self.work, 'foreign'), 'core-en', 'org', {'skills/feature/SKILL.md': 'FOREIGN\n'}, extra_meta=EN_META)
        self.write_config([('core', 'core', self.base, {'subdir': 'library'}),
                           ('core-en', 'org', self.base, {'subdir': 'layers/core-en', 'translation': True})], [(['**'], ['core'])], language='en')
        rebuilt = layers.resolve_layers(self.project('p'), layers=[f'core={descend(self.base, "library")}', f'core-en={foreign}'])
        self.assertFalse(next(item for item in rebuilt.layers if item.id == 'core-en').is_translation)

    def test_the_status_depends_on_the_id_core_en_and_the_path_only(self):
        """A foreign layer under another id never gets the status from a path equal to the computed one."""
        self.checkout()
        self.configure()
        core_root = descend(self.base, 'library')
        rebuilt = layers.resolve_layers(self.project('p'), layers=[f'core={core_root}', f'other={descend(self.base, "layers/core-en")}'])
        self.assertFalse(next(item for item in rebuilt.layers if item.id == 'other').is_translation)

    def test_layer_flag_of_the_computed_path_is_not_a_translation_when_the_layer_is_invalid(self):
        self.checkout(extra_meta={'translation_of': 'core', 'language': 'de'})
        self.configure()
        rebuilt = layers.resolve_layers(self.project('p'), layers=[f'core={descend(self.base, "library")}',
                                                                   f'core-en={descend(self.base, "layers/core-en")}'])
        self.assertFalse(next(item for item in rebuilt.layers if item.id == 'core-en').is_translation)

    def test_a_polish_machine_passes_no_core_en_flag_to_a_child_process(self):
        """The child process of a polish machine never gets `core-en` from its parent (nothing was attached), so nothing to restore."""
        self.checkout()
        self.configure(language='pl')
        layerset = self.resolve()
        self.assertEqual([item for item in layers.layer_argv(layerset) if item.startswith('core-en=')], [])

    def test_a_child_process_sees_the_attached_layer_in_layers_list(self):
        self.checkout()
        self.configure()
        layerset = self.resolve()
        core_flag, en_flag = layers.layer_argv(layerset)[1], layers.layer_argv(layerset)[3]
        code, data = self.cli_json('layers', 'list', '--layer', core_flag, '--layer', en_flag, cwd=self.project('c'))
        self.assertEqual(code, 0, data)
        row = next(item for item in data['layers'] if item['id'] == 'core-en')
        self.assertTrue(row['translation'])
        self.assertFalse(row['writable'])

    def test_a_foreign_path_in_a_child_process_is_not_a_translation(self):
        self.checkout()
        self.configure()
        foreign = make_layer(child(self.work, 'foreign'), 'core-en', 'org', {'skills/feature/SKILL.md': 'FOREIGN\n'}, extra_meta=EN_META)
        code, data = self.cli_json('layers', 'list', '--layer', f'core={descend(self.base, "library")}', '--layer', f'core-en={foreign}',
                                   cwd=self.project('c'))
        rows = {item['id']: item for item in data['layers']}
        self.assertFalse(rows['core-en']['translation'])
        self.assertNotIn('implicit', rows['core-en'])


class ListAndTranslationsTest(AttachedCase):
    def test_layers_list_marks_the_attached_layer_implicit_and_read_only(self):
        self.checkout()
        self.configure()
        code, data = self.cli_json('layers', 'list', cwd=self.project('p'))
        self.assertEqual(code, 0, data)
        rows = {item['id']: item for item in data['layers']}
        self.assertEqual(list(rows), ['core', 'core-en'])
        self.assertIs(rows['core-en']['implicit'], True)
        self.assertIs(rows['core-en']['writable'], False)
        self.assertIs(rows['core-en']['translation'], True)
        self.assertNotIn('implicit', rows['core'])

    def test_a_configured_core_en_is_not_implicit(self):
        self.checkout()
        self.configure(layers_extra=[('core-en', 'org', self.base, {'subdir': 'layers/core-en', 'translation': True})])
        code, data = self.cli_json('layers', 'list', cwd=self.project('p'))
        rows = {item['id']: item for item in data['layers']}
        self.assertNotIn('implicit', rows['core-en'])

    def test_polish_machine_lists_no_core_en(self):
        self.checkout()
        self.configure(language='pl')
        code, data = self.cli_json('layers', 'list', cwd=self.project('p'))
        self.assertEqual([item['id'] for item in data['layers']], ['core'])

    def test_layers_check_passes_with_the_attached_layer(self):
        self.checkout()
        self.configure()
        layerset = self.resolve()
        translations.update_lock(layerset.layers[1], layerset.core)
        code, data = self.cli_json('layers', 'check', cwd=self.project('p'))
        self.assertEqual(code, 0, data)
        self.assertEqual([item for item in data['findings'] if item['severity'] in ('blocked', 'error')], [])

    def test_translations_update_skips_the_attached_layer_and_writes_no_lock(self):
        self.checkout()
        self.configure()
        layerset = self.resolve()
        translations.update_lock(layerset.layers[1], layerset.core)   # a lock of the checkout, as shipped with the core
        write(descend(self.base, 'library/skills/feature/SKILL.md'), PL_SKILL + '\nzmiana\n')   # the core moves on: `--update` of a writable layer would rewrite the lock
        lock_dir = descend(self.base, 'layers/core-en')
        before = {path.relative_to(lock_dir).as_posix(): path.read_bytes() for path in lock_dir.rglob('*') if path.is_file()}
        process = self.cli('layers', 'translations', '--update', '--json', cwd=self.project('p'))
        data = json.loads(process.stdout)
        self.assertNotIn('Traceback', process.stderr)
        self.assertNotIn('layer-readonly', process.stdout + process.stderr)
        self.assertEqual([row['changed'] for row in data['translations']], [[]])
        after = {path.relative_to(lock_dir).as_posix(): path.read_bytes() for path in lock_dir.rglob('*') if path.is_file()}
        self.assertEqual(after, before)

    def test_translations_update_rewrites_the_lock_of_a_configured_writable_translation(self):
        """Control of the test above: the same change makes `--update` report changes for a configured (writable) translation."""
        self.checkout()
        self.configure(layers_extra=[('core-en', 'org', self.base, {'subdir': 'layers/core-en', 'translation': True})])
        layerset = self.resolve()
        translations.update_lock(layerset.layers[1], layerset.core)
        write(descend(self.base, 'library/skills/feature/SKILL.md'), PL_SKILL + '\nzmiana\n')
        process = self.cli('layers', 'translations', '--update', '--json', cwd=self.project('p'))
        data = json.loads(process.stdout)
        self.assertEqual([bool(row['changed']) for row in data['translations']], [True])

    def test_translations_update_still_refuses_a_configured_read_only_translation(self):
        self.checkout()
        self.configure(layers_extra=[('core-en', 'org', self.base, {'subdir': 'layers/core-en', 'translation': True, 'writable': False})])
        process = self.cli('layers', 'translations', '--update', '--json', cwd=self.project('p'))
        self.assertNotEqual(process.returncode, 0, process.stdout)
        self.assertIn('layer-readonly', process.stdout + process.stderr)


class ManagedRootsTest(AttachedCase):
    def managed(self):
        from skillsync_workflow import cli
        return cli.managed_roots(self.resolve())

    def test_the_attached_root_is_managed_at_english_and_polish(self):
        self.checkout()
        root = descend(self.base, 'layers/core-en')
        for language in ('en', 'pl', None):
            with self.subTest(language=language):
                self.configure(language=language)
                self.assertIn(root, self.managed())

    def test_a_root_behind_a_link_is_not_managed(self):
        require_os_symlinks(self)
        base = self.checkout()
        real = child(self.work, 'real-layers')
        (base / 'layers').rename(real)
        relative_symlink(real, base / 'layers')
        self.configure()
        managed = self.managed()
        self.assertNotIn(base / 'layers' / 'core-en', managed)
        self.assertNotIn(real / 'core-en', managed)

    def test_without_a_core_layer_nothing_is_added(self):
        org = self.layer_dir('org', 'org', {'skills/x/SKILL.md': '---\nname: x\ndescription: d\n---\nx\n'})
        self.base = child(self.work, 'checkout')
        self.write_config([('org', 'org', org)], [(['**'], ['org'])], language='en')
        self.assertEqual([item for item in self.managed() if item.name == 'core-en'], [])


class LinkDryRunTest(AttachedCase, ComposeCase):
    """K5: `link` of a project on an English machine uses the attached translation (the result is the layer set, not a manifest key)."""

    def setUp(self):
        super().setUp()
        self.layer_paths = {}

    def test_link_dry_run_on_an_english_machine_takes_the_english_skill_and_changes_nothing(self):
        self.checkout()
        self.configure()
        project = self.new_project('k5')
        from layers_helpers import tree_snapshot
        before = tree_snapshot(project)
        process = self.link(project, '--dry-run')
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        self.assertNotIn('Traceback', process.stderr)
        self.assertEqual(tree_snapshot(project), before)
        self.assertNotRegex(process.stdout, r'\[blocked\]')

    def test_link_on_an_english_machine_places_the_english_skill_and_polish_machine_the_polish_one(self):
        self.checkout()
        for language, word in (('en', 'Description'), ('pl', 'Opis')):
            with self.subTest(language=language):
                self.configure(language=language)
                project = self.new_project(f'k5-{language}')
                self.link_ok(project)
                text = (self.skill_dir(project, 'feature') / 'SKILL.md').read_text(encoding='utf-8')
                self.assertIn(word, text)

    def test_layers_list_of_the_linked_project_shows_core_and_core_en(self):
        self.checkout()
        self.configure()
        project = self.new_project('k5-list')
        code, data = self.cli_json('layers', 'list', cwd=project)
        self.assertEqual([item['id'] for item in data['layers']], ['core', 'core-en'])


class WriteRefusalTest(AttachedCase, ComposeCase):
    """The attached layer is read-only for the real write path (`LayerWriter`), also when it is named by `--to-layer`."""

    REL = 'skills/feature/references/new.md'

    def setUp(self):
        super().setUp()
        self.layer_paths = {}

    def writer(self):
        from skillsync_workflow import cli
        self.checkout()
        self.configure()
        layerset = self.resolve()
        self.assertTrue(layerset.get('core-en').attached)
        return cli.LayerWriter(layerset, 'core-en'), layerset

    def plan(self, writer, layerset):
        from io import StringIO
        from contextlib import redirect_stdout
        out = StringIO()
        with redirect_stdout(out):
            planned = writer.plan(layerset.get('core-en'), self.REL, b'x', 'l')
        return planned, out.getvalue()

    def test_the_writer_refuses_the_attached_layer_as_read_only(self):
        writer, layerset = self.writer()
        planned, printed = self.plan(writer, layerset)
        self.assertFalse(planned)
        self.assertEqual(writer.status, 2)
        self.assertIn('read-only', printed)
        self.assertEqual(writer.planned, {})

    def test_control_the_refusal_comes_from_writable_false(self):
        """Negative control: a writer that skipped `writable` for the attached layer would plan the write (the test above would fail)."""
        writer, layerset = self.writer()
        layerset.get('core-en').writable = True
        planned, printed = self.plan(writer, layerset)
        self.assertTrue(planned, printed)
        self.assertEqual(writer.status, 0)

    def test_push_to_the_attached_layer_dry_run_writes_nothing(self):
        from layers_helpers import tree_snapshot
        self.checkout()
        self.configure()
        project = self.new_project('k5-push')
        self.link_ok(project, mode='copy')
        write(self.skill_dir(project, 'feature') / 'references/new.md', 'new\n')
        en_root = descend(self.base, 'layers/core-en')
        before = (tree_snapshot(en_root), tree_snapshot(descend(self.base, 'library')))
        process = self.cli('push', str(project), '--to-layer', 'core-en', '--dry-run')
        self.assertNotIn('Traceback', process.stderr)
        self.assertEqual(process.returncode, 2, process.stdout + process.stderr)
        self.assertIn('read-only', process.stdout)
        self.assertEqual((tree_snapshot(en_root), tree_snapshot(descend(self.base, 'library'))), before)
        self.assertFalse((en_root / self.REL).exists())


if __name__ == '__main__':
    unittest.main()
