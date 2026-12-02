"""Rejestr kompozytów: zestaw równy regule i zestawy pochodne (CORE-2400-LANG F3a; C1, K20, K22).

Szkielet implementera F3a: integralność fikstury 2.1.0 (`tests/fixtures/composed-registry/release-2.1.0/`, opis i sha w `SOURCE.md`),
K20 na prawdziwym kodzie 2.1.0 z fikstury (bez gita i sieci) oraz podstawowy niezmiennik GC K22. Pełny zestaw (dwa `link`,
zestaw `en` z warstwą dołączoną po F3b, adopcja po poprzednim hashu w `.projects.lang.json`) dopisuje test-writer.
"""
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import layers_helpers as helpers  # noqa: E402
from layers_helpers import ComposeCase, SKILL_TEXT, needs_os_symlinks, require_os_symlinks, tree_snapshot, write  # noqa: E402
import tmp_paths  # noqa: E402
from skillsync_workflow import cli, layers, quality  # noqa: E402

FIXTURE_DIR = Path(__file__).resolve().parent / 'fixtures' / 'composed-registry' / 'release-2.1.0'
FIXTURE = FIXTURE_DIR / 'registry_functions.py'
BLOCK_RE = re.compile(r'^# >>> v2\.1\.0 (\S+) L(\d+)-L(\d+) sha256=([0-9a-f]{64})\n(.*?)^# <<<\n', re.M | re.S)
BLOCK_LINES = [(72, 74), (1961, 1966), (1969, 2023), (2044, 2111), (2208, 2215), (2282, 2344)]
HASH_BASE, HASH_EN = 'a' * 64, 'b' * 64
HASH_SOLO, HASH_O3 = 'e' * 64, 'd' * 64
IDS = ('core', 'core-en')
O3_IDS = ('core', 'org')                  # O3: the file for git, `core-en` taken out of the rule's set
EN_IDS = ('core', 'org', 'core-en')       # `en`: the attached translation layer
HOSTS = ('.github', '.claude', '.agents')


def release_210():
    """Moduł z fikstury: kod rejestru 2.1.0 (każdy bieg dostaje świeży moduł, `COMPOSED_ROOT` ustawia test)."""
    spec = importlib.util.spec_from_file_location('skillsync_release_210_registry', str(FIXTURE))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FixtureIntegrityTests(unittest.TestCase):
    def test_blocks_are_the_listed_ranges_with_matching_sha(self):
        blocks = BLOCK_RE.findall(FIXTURE.read_text(encoding='utf-8'))
        self.assertEqual([(int(a), int(b)) for _file, a, b, _sha, _text in blocks], BLOCK_LINES)
        for _file, first, last, sha, text in blocks:
            self.assertEqual(hashlib.sha256(text.encode('utf-8')).hexdigest(), sha, f'L{first}-L{last}')

    def test_the_whole_fixture_file_has_the_sha_recorded_in_source_md(self):
        recorded = re.search(r'sha256 pliku `registry_functions.py`: `([0-9a-f]{64})`', (FIXTURE_DIR / 'SOURCE.md').read_text(encoding='utf-8'))
        self.assertIsNotNone(recorded)
        self.assertEqual(hashlib.sha256(FIXTURE.read_bytes()).hexdigest(), recorded.group(1))

    def test_the_fixture_is_the_release_code_and_not_a_stub(self):
        # the real 2.1.0 collector: iterates `root.iterdir()`, skips names with a dot, sweeps every `<hash>` outside the entries
        text = FIXTURE.read_text(encoding='utf-8')
        self.assertIn('def _update_registry', text)
        self.assertIn('def _sweep_composite', text)
        self.assertIn('.projects.json', text)
        self.assertNotIn('projects.lang', text)
        self.assertNotIn('".en"', text)
        self.assertNotIn("'.en'", text)


class RegistryCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.work = Path(self.tmp.name).resolve()
        self.composed = self.work / 'cache' / 'composed'
        self.project = self.work / 'proj'
        self.project.mkdir()
        self.source = self.work / 'src.md'
        self.source.write_text('x\n', encoding='utf-8')
        patcher = mock.patch.object(layers, 'composed_root', lambda system=None: self.composed)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(cli.release_composed_lock)

    def composite(self, directory, digest, skill='feature'):
        path = directory / skill / digest
        path.mkdir(parents=True, exist_ok=True)
        (path / 'SKILL.md').symlink_to(self.source)
        return path

    def link(self, skill, target, host='.github'):
        folder = tmp_paths.descend(self.project, f'{host}/skills')
        folder.mkdir(parents=True, exist_ok=True)
        tmp_paths.child(folder, skill).symlink_to(target)

    def used(self, base=None, derived=None):
        value = {}
        if base:
            value[cli.variant_key(self.project)] = {'feature': base}
        if derived:
            value[cli.variant_key(self.project, IDS)] = {'feature': derived}
        return value


@needs_os_symlinks
class ReleaseCompatibilityTests(RegistryCase):
    def test_release_210_code_leaves_a_layout_written_by_this_core_untouched(self):
        base = self.composite(self.composed, HASH_BASE)
        derived = self.composite(self.composed / '.en', HASH_EN)
        cli.update_composites(self.project, self.used(HASH_BASE, HASH_EN))
        registry = self.composed / '.projects.json'
        lang = self.composed / '.projects.lang.json'
        self.assertEqual(json.loads(registry.read_text()), {str(self.project): {'feature': HASH_BASE}})
        self.assertEqual(json.loads(lang.read_text()), {f'{self.project}#core,core-en': {'feature': HASH_EN}})
        before = (registry.read_bytes(), lang.read_bytes())
        old = release_210()
        old.COMPOSED_ROOT = self.composed
        old.update_composites(self.project, {'feature': HASH_BASE})
        self.assertEqual((registry.read_bytes(), lang.read_bytes()), before)
        self.assertTrue(base.is_dir() and derived.is_dir())


@needs_os_symlinks
class DerivedLayoutTests(RegistryCase):
    def test_a_derived_set_builds_under_the_en_directory_and_the_rule_set_does_not(self):
        layer = layers.Layer('core', 'core', self.work)
        files = {'SKILL.md': (layer, self.source)}
        digest = cli.composite_hash(files)
        derived = cli.build_composite('feature', files, IDS)
        plain = cli.build_composite('feature', files)
        self.assertEqual(derived, tmp_paths.descend(self.composed, f'.en/feature/{digest}'))
        self.assertEqual(plain, tmp_paths.descend(self.composed, f'feature/{digest}'))
        self.assertTrue((derived / 'SKILL.md').is_symlink() and (plain / 'SKILL.md').is_symlink())

    def test_registered_hashes_read_the_file_of_the_variant(self):
        self.composite(self.composed, HASH_BASE)
        self.composite(self.composed / '.en', HASH_EN)
        cli.update_composites(self.project, self.used(HASH_BASE, HASH_EN))
        self.assertEqual(cli._registered_hashes(self.project), {'feature': HASH_BASE})
        self.assertEqual(cli._registered_hashes(self.project, IDS), {'feature': HASH_EN})
        self.assertTrue(cli._project_registered(self.composed / '.projects.json', self.composed / '.projects.lang.json', self.project))


@needs_os_symlinks
class CollectionTests(RegistryCase):
    def test_a_live_link_protects_a_directory_missing_from_the_registry_and_a_dead_one_is_swept(self):
        live = self.composite(self.composed / '.en', HASH_EN)
        dead = self.composite(self.composed / '.en', 'c' * 64, skill='solo')
        base = self.composite(self.composed, HASH_BASE)
        self.link('feature', live)
        cli.update_composites(self.project, self.used(HASH_BASE))   # the derived entry is missing on purpose
        self.assertTrue(live.is_dir() and base.is_dir())
        self.assertFalse(dead.exists())
        self.assertFalse((self.composed / '.en' / 'solo').exists())




class Layout(RegistryCase):
    """The layout of 2.4.0 for one project with three sets (K22): the rule's set (`.claude`, `.projects.json`), the O3 set (`.github`,
    the file for git without `core-en`) and the `en` set (`.agents`, the attached layer); both derived sets in `.projects.lang.json`."""

    def populate(self):
        self.base = self.composite(self.composed, HASH_BASE)
        self.solo = self.composite(self.composed, HASH_SOLO, skill='solo')
        self.o3 = self.composite(self.composed / '.en', HASH_O3)
        self.en = self.composite(self.composed / '.en', HASH_EN)
        self.link('feature', self.base, '.claude')
        self.link('solo', self.solo, '.github')
        self.link('feature', self.o3, '.github')
        self.link('feature', self.en, '.agents')
        cli.update_composites(self.project, self.used_all())

    def used_all(self):
        return {str(self.project): {'feature': HASH_BASE, 'solo': HASH_SOLO},
                f'{self.project}#core,org': {'feature': HASH_O3},
                f'{self.project}#core,org,core-en': {'feature': HASH_EN}}

    def expected_registry(self):
        return {str(self.project): {'feature': HASH_BASE, 'solo': HASH_SOLO}}

    def expected_lang(self):
        return {f'{self.project}#core,org': {'feature': HASH_O3}, f'{self.project}#core,org,core-en': {'feature': HASH_EN}}

    def registry(self, name='.projects.json'):
        path = tmp_paths.child(self.composed, name)
        return json.loads(path.read_text(encoding='utf-8')) if path.is_file() else None

    def links(self, project=None):
        """{host/skill: (real target, SKILL.md readable)} of every link in the host skill directories of a project."""
        result = {}
        for host in HOSTS:
            folder = (project or self.project) / host / 'skills'
            for entry in sorted(folder.iterdir()) if folder.is_dir() else ():
                result[f'{host}/{entry.name}'] = (os.path.realpath(entry), (entry / 'SKILL.md').exists())
        return result

    def observe(self):
        """Everything the contract of K20 speaks of: both registry files (bytes), the `.en` tree, the non-dot composite directories, the links."""
        files = {name: ((self.composed / name).read_bytes() if (self.composed / name).is_file() else None)
                 for name in ('.projects.json', '.projects.lang.json')}
        plain = sorted(path.relative_to(self.composed).as_posix() for path in self.composed.rglob('*')
                       if not path.relative_to(self.composed).parts[0].startswith('.'))
        return {'files': files, 'en': tree_snapshot(self.composed / '.en', mtimes=False), 'plain': plain, 'links': self.links()}

    def assert_all_links_alive(self):
        for name, (target, readable) in self.links().items():
            self.assertTrue(readable, f'{name} dangles ({target})')

    def release_210(self, used=None, project=None, collect=True):
        old = release_210()
        old.COMPOSED_ROOT = self.composed
        old.update_composites(project or self.project, {'feature': HASH_BASE, 'solo': HASH_SOLO} if used is None else used, collect=collect)
        return old


@needs_os_symlinks
class ReleaseCompatibilityOnFullLayoutTests(Layout):
    """K20: the real code of 2.1.0 (the fixture, sha checked above) on the layout written by this core: no error, nothing of 2.4.0 removed or changed."""

    def test_the_layout_is_the_one_the_spec_describes(self):
        self.populate()
        self.assertEqual(self.registry(), self.expected_registry())
        self.assertEqual(self.registry('.projects.lang.json'), self.expected_lang())
        self.assertTrue(all(isinstance(value, str) for entry in (*self.registry().values(), *self.registry('.projects.lang.json').values())
                            for value in entry.values()), 'values are strings (K20)')
        self.assertEqual(sorted(path.name for path in (self.composed / '.en').iterdir()), ['feature'])
        self.assertEqual(sorted(path.name for path in (self.composed / '.en' / 'feature').iterdir()), sorted([HASH_O3, HASH_EN]))

    def test_release_210_collection_changes_nothing_and_leaves_no_link_dangling(self):
        self.populate()
        before = self.observe()
        self.release_210()
        self.assertEqual(self.observe(), before)
        self.assert_all_links_alive()
        self.assertEqual(self.registry('.projects.lang.json'), self.expected_lang())

    def test_release_210_on_composites_built_and_registered_by_this_core_itself(self):
        # no hand-placed directories: the places and the keys come from the production code (`build_composite`, `variant_key`)
        layer = layers.Layer('core', 'core', self.work)
        extra = self.work / 'extra.md'
        extra.write_text('y\n', encoding='utf-8')
        plain_files = {'SKILL.md': (layer, self.source)}
        derived_files = {'SKILL.md': (layer, self.source), 'references/extra.md': (layer, extra)}
        base = cli.build_composite('feature', plain_files)
        derived = cli.build_composite('feature', derived_files, EN_IDS)
        self.link('feature', base, '.claude')
        self.link('feature', derived, '.agents')
        cli.update_composites(self.project, {cli.variant_key(self.project): {'feature': base.name},
                                             cli.variant_key(self.project, EN_IDS): {'feature': derived.name}})
        self.assertNotEqual(base.name, derived.name)
        before = self.observe()
        self.release_210(used={'feature': base.name})
        self.assertEqual(self.observe(), before)
        self.assert_all_links_alive()
        self.assertTrue(derived.is_dir() and base.is_dir())

    def test_release_210_without_collection_changes_nothing(self):
        self.populate()
        before = self.observe()
        self.release_210(collect=False)
        self.assertEqual(self.observe(), before)

    def test_release_210_reads_only_the_entries_of_the_rule_set(self):
        self.populate()
        old = release_210()
        old.COMPOSED_ROOT = self.composed
        self.assertEqual(old._read_registry(self.composed / '.projects.json'), self.expected_registry())
        with mock.patch.object(old._layers_module(), 'composed_root', lambda: self.composed, create=True):
            self.assertEqual(old._registered_hashes(self.project), {'feature': HASH_BASE, 'solo': HASH_SOLO})

    def test_a_second_project_of_this_core_is_untouched_by_release_210_linking_the_first(self):
        self.populate()
        other = self.work / 'other'
        other.mkdir()
        cli.update_composites(other, {str(other): {'feature': HASH_BASE}, f'{other}#core,core-en': {'feature': HASH_EN}})
        before = self.observe()
        registry_before, lang_before = self.registry(), self.registry('.projects.lang.json')
        self.assertIn(f'{other}#core,core-en', lang_before)
        self.release_210()
        self.assertEqual(self.observe(), before)
        self.assertEqual((self.registry(), self.registry('.projects.lang.json')), (registry_before, lang_before))

    def test_a_project_with_only_derived_sets_is_not_touched_by_an_empty_release_210_link(self):
        derived_only = self.composite(self.composed / '.en', HASH_EN)
        self.link('feature', derived_only, '.agents')
        cli.update_composites(self.project, {f'{self.project}#core,core-en': {'feature': HASH_EN}})
        self.assertNotIn(str(self.project), self.registry() or {}, 'no entry of the rule set: only derived ones')
        before = self.observe()
        self.release_210(used={})
        self.assertEqual(self.observe(), before)
        self.assertTrue(derived_only.is_dir())

    def test_the_old_collector_is_active_here_so_the_untouched_result_is_a_proof(self):
        # control: a non-dot directory nobody registered IS removed by 2.1.0, a directory under `.en/` is out of its sight
        self.populate()
        stray = self.composite(self.composed, 'f' * 64, skill='stray')
        stray_derived = self.composite(self.composed / '.en', 'f' * 64, skill='stray')
        self.release_210()
        self.assertFalse(stray.exists())
        self.assertTrue(stray_derived.is_dir())

    def test_negative_a_derived_entry_inside_projects_json_is_dropped_by_release_210(self):
        # the broken layout (one file for both kinds of sets): 2.1.0 drops a key that is not a directory, so `observe()` sees it
        self.populate()
        registry = self.registry()
        registry[f'{self.project}#core,core-en'] = {'feature': HASH_EN}
        (self.composed / '.projects.json').write_text(json.dumps(registry, indent=2, sort_keys=True) + '\n', encoding='utf-8')
        before = self.observe()
        self.release_210()
        after = self.observe()
        self.assertNotEqual(after, before)
        self.assertNotIn(f'{self.project}#core,core-en', self.registry())

    def test_negative_a_derived_directory_beside_the_plain_ones_is_collected_by_release_210_and_the_link_dangles(self):
        # the broken layout (no `.en/`, derived hash directly under `composed/<skill>` and not in `.projects.json`)
        self.populate()
        wrong = self.composite(self.composed, 'c' * 64, skill='lang')
        self.link('lang', wrong, '.agents')
        self.assertTrue(self.links()['.agents/lang'][1])
        before = self.observe()
        self.release_210()
        self.assertNotEqual(self.observe(), before)
        self.assertFalse(self.links()['.agents/lang'][1], 'the link of the wrongly placed set dangles: the test would see it')


@needs_os_symlinks
class TwoLinksGcInvariantTests(Layout):
    """K22 item 3 (and the F3a GC): GC of this core (`update_composites` after `link`) with three sets of one project."""

    def link_run(self):
        """What `link` does for the cache: the composites and the links are in place; the project is recorded and collected."""
        cli.update_composites(self.project, self.used_all())

    def assert_everything_alive(self):
        self.assertEqual(self.registry(), self.expected_registry())
        self.assertEqual(self.registry('.projects.lang.json'), self.expected_lang())
        for directory in (self.base, self.solo, self.o3, self.en):
            self.assertTrue(directory.is_dir(), f'{directory} was removed')
            self.assertTrue((directory / 'SKILL.md').exists())
        self.assertTrue((self.composed / '.en').is_dir())
        self.assert_all_links_alive()
        for name in ('.agents/feature', '.claude/feature', '.github/feature', '.github/solo'):
            self.assertIn(name, self.links())

    def test_after_each_of_two_links_all_sets_are_alive_and_nothing_is_removed(self):
        self.populate()
        snapshot = tree_snapshot(self.composed, mtimes=False)
        for _ in range(2):
            self.link_run()
            self.assert_everything_alive()
            self.assertEqual({key: value for key, value in tree_snapshot(self.composed, mtimes=False).items() if not key.endswith('.lock')},
                             {key: value for key, value in snapshot.items() if not key.endswith('.lock')})

    def test_a_hash_of_the_derived_set_that_changed_is_collected_once_no_link_points_to_it(self):
        self.populate()
        newer = self.composite(self.composed / '.en', '9' * 64)
        used = self.used_all()
        used[f'{self.project}#core,org'] = {'feature': '9' * 64}
        cli.update_composites(self.project, used)           # the link still points to the old `o3` directory: protected by the scan
        self.assertTrue(self.o3.is_dir() and newer.is_dir())
        (self.project / '.github' / 'skills' / 'feature').unlink()
        self.link('feature', newer, '.github')              # `link` replaced the link
        cli.update_composites(self.project, used)
        self.assertFalse(self.o3.exists(), 'the unused hash goes once nothing points to it')
        self.assertTrue(newer.is_dir() and self.en.is_dir() and self.base.is_dir())
        self.assertEqual(self.registry('.projects.lang.json')[f'{self.project}#core,org'], {'feature': '9' * 64})

    def test_garbage_in_both_trees_is_still_collected_and_orphans_stay(self):
        self.populate()
        dead_plain = self.composite(self.composed, '1' * 64)
        dead_derived = self.composite(self.composed / '.en', '2' * 64)
        dead_skill = self.composite(self.composed / '.en', '3' * 64, skill='gone')
        dead_plain_skill = self.composite(self.composed, '4' * 64, skill='gone')
        orphans = self.composed / '.en' / 'feature' / (HASH_EN + '.orphans')
        write(orphans / 'x.md', 'unadopted\n')
        self.link_run()
        for directory in (dead_plain, dead_derived, dead_skill, dead_plain_skill):
            self.assertFalse(directory.exists(), f'{directory} should be collected')
        self.assertFalse((self.composed / '.en' / 'gone').exists())
        self.assertFalse((self.composed / 'gone').exists())
        self.assertEqual((orphans / 'x.md').read_text(), 'unadopted\n')
        self.assert_everything_alive()

    def unregistered_with_links(self):
        """For each host and tree a directory registered in NO file, with a live link of the project to it."""
        planted = {}
        for tree, base in (('plain', self.composed), ('derived', self.composed / '.en')):
            for host in HOSTS:
                skill = f'{tree}-{host.strip(".")}'
                directory = self.composite(base, '7' * 64, skill=skill)
                self.link(skill, directory, host)
                planted[(tree, host)] = directory
        return planted

    def test_a_directory_missing_from_both_registries_but_linked_from_any_host_survives(self):
        self.populate()
        planted = self.unregistered_with_links()
        for _ in range(2):
            self.link_run()
            for (tree, host), directory in planted.items():
                with self.subTest(tree=tree, host=host, run=_):
                    self.assertTrue(directory.is_dir() and (directory / 'SKILL.md').exists())
        self.assert_everything_alive()

    def test_negative_without_the_link_scan_the_same_directories_are_collected(self):
        self.populate()
        planted = self.unregistered_with_links()
        with mock.patch.object(cli, '_live_composite_links', lambda root, projects: set()):
            self.link_run()
        for (tree, host), directory in planted.items():
            with self.subTest(tree=tree, host=host):
                self.assertFalse(directory.exists(), 'the scan is what protects it: this test can see its absence')
        self.assertTrue(self.base.is_dir() and self.o3.is_dir() and self.en.is_dir(), 'registered sets stay either way')

    def test_a_link_of_another_registered_project_protects_a_directory_too(self):
        self.populate()
        other = self.work / 'other'
        other.mkdir()
        cli.update_composites(other, {str(other): {'feature': HASH_BASE}})
        shared = self.composite(self.composed / '.en', '8' * 64, skill='shared')
        folder = other / '.claude' / 'skills'
        folder.mkdir(parents=True)
        (folder / 'shared').symlink_to(shared)
        self.link_run()
        self.assertTrue(shared.is_dir())
        (folder / 'shared').unlink()
        self.link_run()
        self.assertFalse(shared.exists())

    def test_a_relative_link_and_a_link_through_an_alias_directory_protect_as_well(self):
        self.populate()
        target = self.composite(self.composed / '.en', '6' * 64, skill='viarel')
        folder = self.project / '.github' / 'skills'
        (folder / 'viarel').symlink_to(os.path.relpath(target, folder))
        alias = self.work / 'alias-composed'
        alias.symlink_to(self.composed, target_is_directory=True)
        target2 = self.composite(self.composed, '5' * 64, skill='viaalias')
        (folder / 'viaalias').symlink_to(tmp_paths.descend(alias, 'viaalias/' + '5' * 64))
        self.link_run()
        self.assertTrue(target.is_dir() and target2.is_dir())


@needs_os_symlinks
class EnglishToPolishTests(Layout):
    def pl_link(self):
        """`link` under `pl`: only the rule's set is used; the derived links are replaced or gone."""
        for host, name in (('.github', 'feature'), ('.agents', 'feature')):
            (self.project / host / 'skills' / name).unlink()
        self.link('feature', self.base, '.github')

    def test_the_derived_entries_and_directories_are_collected_after_the_links_moved(self):
        self.populate()
        self.pl_link()
        cli.update_composites(self.project, {str(self.project): {'feature': HASH_BASE, 'solo': HASH_SOLO}})
        self.assertEqual(self.registry(), self.expected_registry())
        self.assertEqual(self.registry('.projects.lang.json') or {}, {}, 'no derived entry of the project remains')
        self.assertFalse((self.composed / '.en').exists(), 'the empty `.en` goes with the last derived directory')
        self.assertTrue(self.base.is_dir() and self.solo.is_dir())
        self.assert_all_links_alive()

    def test_a_derived_link_that_is_still_in_place_keeps_its_directory_without_an_entry(self):
        self.populate()
        (self.project / '.agents' / 'skills' / 'feature').unlink()
        cli.update_composites(self.project, {str(self.project): {'feature': HASH_BASE, 'solo': HASH_SOLO}})
        self.assertEqual(self.registry('.projects.lang.json') or {}, {})
        self.assertTrue(self.o3.is_dir(), 'still linked from `.github`')
        self.assertFalse(self.en.exists(), 'no link, no entry')

    def test_a_directory_shared_with_another_project_that_keeps_the_derived_set_stays(self):
        self.populate()
        other = self.work / 'other'
        other.mkdir()
        cli.update_composites(other, {f'{other}#core,org,core-en': {'feature': HASH_EN}})
        self.pl_link()
        cli.update_composites(self.project, {str(self.project): {'feature': HASH_BASE, 'solo': HASH_SOLO}})
        self.assertEqual(self.registry('.projects.lang.json'), {f'{other}#core,org,core-en': {'feature': HASH_EN}})
        self.assertTrue(self.en.is_dir())
        self.assertFalse(self.o3.exists())

    def test_without_any_set_the_project_leaves_both_registries(self):
        self.populate()
        for host in HOSTS:
            for entry in (self.project / host / 'skills').iterdir():
                entry.unlink()
        cli.update_composites(self.project, {})
        self.assertEqual(self.registry() or {}, {})
        self.assertEqual(self.registry('.projects.lang.json') or {}, {})
        for directory in (self.base, self.o3, self.en, self.solo):
            self.assertFalse(directory.exists())


@needs_os_symlinks
class RegistryContractTests(Layout):
    def test_variant_key_has_the_documented_literal_form(self):
        self.assertEqual(cli.variant_key(self.project), str(self.project))
        self.assertEqual(cli.variant_key(self.project, ()), str(self.project))
        self.assertEqual(cli.variant_key(self.project, ('core', 'core-en')), f'{self.project}#core,core-en')
        self.assertEqual(cli.variant_key(self.project, ['core', 'org', 'core-en']), f'{self.project}#core,org,core-en')

    def test_variant_key_rejects_ids_outside_the_documented_alphabet(self):
        for ids in (('Core',), ('a#b',), ('a,b',), ('',), ('a b',), ('x/y',), ('..',)):
            with self.subTest(ids=ids), self.assertRaises(ValueError):
                cli.variant_key(self.project, ids)

    def test_the_project_is_the_part_before_the_last_hash(self):
        self.assertEqual(cli._lang_project('/a#b/p#core,core-en'), '/a#b/p')
        self.assertEqual(cli._lang_project('/p#core'), '/p')
        for broken in ('/p', '#core', '/p#', ''):
            self.assertIsNone(cli._lang_project(broken), broken)

    def test_projects_whose_paths_differ_only_by_a_hash_suffix_do_not_touch_each_others_entries(self):
        first = self.work / 'we'
        second = self.work / 'we#ird'
        first.mkdir()
        second.mkdir()
        cli.update_composites(second, {f'{second}#core,core-en': {'feature': HASH_EN}, str(second): {'feature': HASH_BASE}})
        cli.update_composites(first, {f'{first}#core,core-en': {'feature': HASH_O3}})
        lang = self.registry('.projects.lang.json')
        self.assertEqual(lang, {f'{first}#core,core-en': {'feature': HASH_O3}, f'{second}#core,core-en': {'feature': HASH_EN}})
        self.assertEqual(cli._registered_hashes(second, ('core', 'core-en')), {'feature': HASH_EN})
        self.assertEqual(cli._registered_hashes(first, ('core', 'core-en')), {'feature': HASH_O3})
        self.assertEqual(cli._registered_hashes(second), {'feature': HASH_BASE})
        self.assertEqual(cli._registered_hashes(first), {})
        cli.update_composites(first, {})
        self.assertEqual(self.registry('.projects.lang.json'), {f'{second}#core,core-en': {'feature': HASH_EN}})

    def test_a_project_with_a_derived_entry_only_counts_as_registered(self):
        cli.update_composites(self.project, {f'{self.project}#core,core-en': {'feature': HASH_EN}})
        self.assertTrue(cli._project_registered(self.composed / '.projects.json', self.composed / '.projects.lang.json', self.project))
        self.assertFalse(cli._project_registered(self.composed / '.projects.json', self.composed / '.projects.lang.json', self.work / 'none'))

    def test_dry_run_writes_nothing_and_a_project_without_sets_creates_no_lang_file(self):
        cli.update_composites(self.project, self.used(HASH_BASE, HASH_EN), dry_run=True)
        self.assertFalse(self.composed.exists() and any(self.composed.iterdir()))
        self.composite(self.composed, HASH_BASE)
        cli.update_composites(self.project, self.used(HASH_BASE))
        self.assertTrue((self.composed / '.projects.json').is_file())
        self.assertFalse((self.composed / '.projects.lang.json').exists())
        self.assertFalse((self.composed / '.en').exists())

    def test_recording_without_collection_never_removes_a_directory(self):
        self.populate()
        extra = self.composite(self.composed / '.en', '4' * 64)
        extra_plain = self.composite(self.composed, '4' * 64)
        cli.update_composites(self.project, self.used_all(), collect=False)
        self.assertTrue(extra.is_dir() and extra_plain.is_dir())
        self.assertEqual(self.registry(), self.expected_registry())

    def test_the_registry_files_are_written_atomically_without_a_leftover(self):
        self.populate()
        names = sorted(path.name for path in self.composed.iterdir() if path.name.startswith('.projects'))
        self.assertEqual(names, ['.projects.json', '.projects.lang.json'])
        for name in names:
            self.assertTrue(tmp_paths.child(self.composed, name).read_text().endswith('\n'))
            self.assertNotIn('\r', tmp_paths.child(self.composed, name).read_text())


@needs_os_symlinks
class FailClosedCollectionTests(Layout):
    """GC deletes data, so a wrong input, a failed write or an unreadable scan leaves every directory alone (F3a review)."""

    def snapshot(self):
        return {key: value for key, value in tree_snapshot(self.composed, mtimes=False).items() if not key.endswith('.lock')}

    def test_a_wrong_shape_of_used_raises_and_changes_nothing(self):
        self.populate()
        garbage = self.composite(self.composed, '1' * 64)
        before, registry, lang = self.snapshot(), self.registry(), self.registry('.projects.lang.json')
        other = self.work / 'other'
        other.mkdir()
        wrong = {
            'old flat {skill: hash}': {'feature': HASH_BASE},
            'key of another project': {str(other): {'feature': HASH_BASE}},
            'derived key of another project': {f'{other}#core,org': {'feature': HASH_O3}},
            'value that is not a dict': {str(self.project): HASH_BASE},
            'value of non-strings': {str(self.project): {'feature': 5}},
            'not a dict at all': [str(self.project)],
        }
        for label, used in wrong.items():
            with self.subTest(label), self.assertRaises(ValueError):
                cli.update_composites(self.project, used)
            self.assertEqual(self.snapshot(), before)
            self.assertEqual((self.registry(), self.registry('.projects.lang.json')), (registry, lang))
            self.assertTrue(garbage.is_dir() and self.o3.is_dir() and self.en.is_dir() and self.base.is_dir())
            self.assert_all_links_alive()

    def test_a_failed_registry_write_collects_nothing(self):
        # the first link of a project with a derived set only: its directory is live and not yet recorded
        derived = self.composite(self.composed / '.en', HASH_EN)
        garbage = self.composite(self.composed / '.en', '1' * 64, skill='gone')
        self.link('feature', derived, '.agents')
        with mock.patch.object(cli, '_write_registry', side_effect=OSError('disk full')), self.assertRaises(OSError):
            cli.update_composites(self.project, {f'{self.project}#core,core-en': {'feature': HASH_EN}})
        self.assertTrue(derived.is_dir() and garbage.is_dir(), 'no collection happens when the records could not be written')
        self.assert_all_links_alive()

    def test_the_project_being_linked_is_always_scanned_even_without_a_record(self):
        derived = self.composite(self.composed / '.en', HASH_EN)
        dead = self.composite(self.composed / '.en', '1' * 64, skill='gone')
        self.link('feature', derived, '.agents')
        cli.update_composites(self.project, {f'{self.project}#core,core-en': {}})   # nothing recorded for the project
        self.assertTrue(derived.is_dir(), 'its live link protects the directory')
        self.assertFalse(dead.exists())

    def test_an_unreadable_link_directory_skips_collection_with_a_warning(self):
        self.populate()
        garbage = self.composite(self.composed, '1' * 64)
        original = Path.iterdir

        def failing(path):
            if path == self.project / '.agents' / 'skills':
                raise PermissionError('denied')
            return original(path)

        output = []
        with mock.patch.object(Path, 'iterdir', failing), mock.patch('builtins.print', lambda *a, **k: output.append(' '.join(map(str, a)))):
            cli.update_composites(self.project, self.used_all())
        self.assertTrue(garbage.is_dir(), 'unknown scan = no collection (fail-closed)')
        self.assertTrue(any('[warn]' in line and 'not collected' in line for line in output), output)
        self.assertEqual(self.registry(), self.expected_registry())
        self.assert_all_links_alive()
        cli.update_composites(self.project, self.used_all())                       # readable again: the garbage goes
        self.assertFalse(garbage.exists())

    def test_the_derived_directory_name_is_the_one_of_the_layers_module(self):
        self.assertEqual(cli.COMPOSED_DERIVED_DIR, layers.COMPOSED_DERIVED_DIR)


CORE_FILES = {'skills/feature/SKILL.md': SKILL_TEXT.format('feature'), 'skills/feature/references/core.md': 'core reference\n'}
ORG_FILES = {'skills/feature/references/org.md': 'org reference\n'}


@needs_os_symlinks
class RealLinkTests(ComposeCase):
    """The real `link` of this core (a subprocess) in the isolated environment, then the real code of 2.1.0 on its cache."""

    def setUp(self):
        super().setUp()
        self.add_layers(core=CORE_FILES, org=ORG_FILES)
        self.project = self.new_project('real', skills=('feature',))
        self.composed = helpers.composed_root()

    def tree(self):
        return {key: value for key, value in tree_snapshot(self.composed, mtimes=False).items() if not key.endswith('.lock')}

    def test_a_set_equal_to_the_rule_creates_neither_the_derived_registry_nor_the_derived_directory(self):
        self.link_ok(self.project)
        self.assertTrue((self.composed / '.projects.json').is_file())
        self.assertFalse((self.composed / '.projects.lang.json').exists())
        self.assertFalse((self.composed / '.en').exists())
        entries = json.loads((self.composed / '.projects.json').read_text())
        self.assertEqual(list(entries.values()), [{'feature': next(self.composed.joinpath('feature').iterdir()).name}])

    def test_two_real_links_keep_the_cache_and_the_links_as_they_are(self):
        self.link_ok(self.project)
        first = self.tree()
        link = self.skill_dir(self.project, 'feature')
        target = os.path.realpath(link)
        self.link_ok(self.project)
        self.assertEqual(self.tree(), first)
        self.assertEqual(os.path.realpath(link), target)
        self.assertTrue((link / 'SKILL.md').exists())

    def test_release_210_on_the_cache_of_a_real_link_changes_nothing(self):
        self.link_ok(self.project)
        before = self.tree()
        registry = (self.composed / '.projects.json').read_bytes()
        old = release_210()
        old.COMPOSED_ROOT = self.composed
        old.update_composites(self.project, json.loads(registry)[str(self.project.resolve())])
        self.assertEqual(self.tree(), before)
        self.assertEqual((self.composed / '.projects.json').read_bytes(), registry)
        self.assertTrue((self.skill_dir(self.project, 'feature') / 'SKILL.md').exists())


@needs_os_symlinks
class AdoptionByVariantTests(ComposeCase):
    """`adopt_composite_files(layerset, name, variant)` finds the previous composite of the variant in ITS registry (F3a).
    Adoption at `push` and its `[conflict]` (K21 a) are F4 and are not tested here."""

    OWNER_FILE = 'skills/feature/references/org.md'

    def setUp(self):
        super().setUp()
        from cli_module import fresh_cli
        self.gen = fresh_cli()
        self.addCleanup(self.gen.release_composed_lock)
        self.add_layers(core=CORE_FILES, org=ORG_FILES)
        self.project = self.new_project('adopt', skills=('feature',))
        self.ids = ('core', 'org')

    def layerset(self):
        return layers.resolve_layers(self.project)

    def previous_composite(self, variant, register):
        layerset = self.layerset()
        directory = self.gen.build_composite('feature', layerset.skill_files('feature'), variant)
        if register is not None:
            self.gen.update_composites(self.project, {register: {'feature': directory.name}})
        self.gen.release_composed_lock()
        edited = directory / 'references' / 'org.md'
        temporary = edited.with_name('.org.md.swp')
        temporary.write_text('edited in the editor\n')
        os.replace(temporary, edited)       # the editor's atomic save over a link
        # the layers change afterwards: the current hash is another one than the registered one
        write(self.layer_paths['org'] / 'skills/feature/references/extra.md', 'extra\n')
        return directory

    def owner_text(self):
        return (self.layer_paths['org'] / self.OWNER_FILE).read_text()

    def test_an_edit_in_the_previous_derived_composite_is_adopted_through_the_lang_registry(self):
        previous = self.previous_composite(self.ids, self.gen.variant_key(self.project, self.ids))
        self.assertIn('.en', previous.parts)
        self.assertEqual(json.loads((self.composed_dir() / '.projects.lang.json').read_text()),
                         {f'{self.project.resolve()}#core,org': {'feature': previous.name}})
        plain = self.composed_dir() / '.projects.json'
        self.assertEqual(json.loads(plain.read_text()) if plain.exists() else {}, {}, 'no entry of the rule set: the lookup cannot come from there')
        self.gen.adopt_composite_files(self.layerset(), 'feature', self.ids)
        self.assertEqual(self.owner_text(), 'edited in the editor\n')

    def test_an_edit_in_the_previous_plain_composite_is_adopted_through_projects_json(self):
        self.previous_composite(None, self.gen.variant_key(self.project))
        self.assertFalse((self.composed_dir() / '.projects.lang.json').exists())
        self.gen.adopt_composite_files(self.layerset(), 'feature')
        self.assertEqual(self.owner_text(), 'edited in the editor\n')

    def test_without_an_entry_the_previous_composite_is_unknown_and_no_layer_is_written(self):
        self.previous_composite(self.ids, None)
        before = {layer_id: tree_snapshot(path, mtimes=False) for layer_id, path in self.layer_paths.items()}
        self.gen.adopt_composite_files(self.layerset(), 'feature', self.ids)
        self.assertEqual(self.owner_text(), 'org reference\n')
        after = {layer_id: tree_snapshot(path, mtimes=False) for layer_id, path in self.layer_paths.items()}
        self.assertEqual(after, before)

    def test_the_entry_of_the_other_registry_does_not_answer_for_the_variant(self):
        # the plain entry (`.projects.json`) is not the previous composite of the derived set (they live in different trees)
        self.previous_composite(self.ids, self.gen.variant_key(self.project, self.ids))
        self.assertEqual(self.gen._registered_hashes(self.project), {})
        self.assertEqual(list(self.gen._registered_hashes(self.project, self.ids)), ['feature'])

    def composed_dir(self):
        return helpers.composed_root()


@needs_os_symlinks
class ProducedKeyTests(ComposeCase):
    """The key `skill_source` records (`variant_key(layerset.project, ids)`) is the one `update_composites` accepts and `_registered_hashes` finds."""

    def setUp(self):
        super().setUp()
        from cli_module import fresh_cli
        self.gen = fresh_cli()
        self.addCleanup(self.gen.release_composed_lock)
        self.add_layers(core=CORE_FILES, org=ORG_FILES)
        self.project = self.new_project('keys', skills=('feature',))
        self.ids = ('core', 'org')

    def composed_dir(self):
        return helpers.composed_root()

    def produced(self, project, layerset):
        config = self.gen.with_layers({}, layerset)
        self.assertIsNotNone(self.gen.skill_source(config, 'feature', 'symlink', variant=self.ids))
        return config[self.gen.COMPOSITES_KEY]

    def check(self, project, layerset):
        used = self.produced(project, layerset)
        expected = f'{self.project.resolve()}#core,org'
        self.assertEqual(list(used), [expected], 'the key is variant_key(layerset.project, ids) with the resolved project')
        self.gen.update_composites(project, used)
        self.assertEqual(list(json.loads((self.composed_dir() / '.projects.lang.json').read_text())), [expected])
        self.assertEqual(self.gen._registered_hashes(project, self.ids), used[expected])

    def test_a_symlinked_project_path_gives_the_key_of_the_real_one(self):
        alias = self.work / 'alias-of-project'
        alias.symlink_to(self.project, target_is_directory=True)
        self.check(alias, layers.resolve_layers(alias))

    def test_an_unresolved_project_in_the_layerset_gives_the_same_key(self):
        alias = self.work / 'alias-of-project'
        alias.symlink_to(self.project, target_is_directory=True)
        layerset = layers.resolve_layers(self.project)
        layerset.project = alias                       # a layerset that kept the path as typed
        self.check(self.project, layerset)

    def test_a_layer_override_gives_the_same_key(self):
        layerset = layers.resolve_layers(self.project, layers=[f'{layer_id}={path}' for layer_id, path in self.layer_paths.items() if layer_id in self.ids])
        self.check(self.project, layerset)

    def test_negative_a_key_of_the_unresolved_path_is_caught_by_the_registry(self):
        alias = self.work / 'alias-of-project'
        alias.symlink_to(self.project, target_is_directory=True)
        used = {f'{alias}#core,org': {'feature': HASH_O3}}
        with self.assertRaises(ValueError):
            self.gen.update_composites(self.project, used)
        self.assertFalse((self.composed_dir() / '.projects.lang.json').exists())


class GuardTests(unittest.TestCase):
    """`guard_real_state` (tests/layers_helpers.py) knows `.projects.lang.json`, its `.tmp-<pid>` and `composed/.en/`."""

    def watched(self):
        tmp = Path(tempfile.mkdtemp(prefix='state-guard-lang-'))
        self.addCleanup(__import__('shutil').rmtree, tmp, ignore_errors=True)
        composed = tmp / 'skillsync' / 'composed'
        (composed / '.en' / 'feature' / 'abc123').mkdir(parents=True)
        (composed / '.en' / 'feature' / 'abc123' / 'SKILL.md').write_text('x', encoding='utf-8')
        return tmp / 'skillsync', composed

    def difference(self, watched, change):
        with mock.patch.object(helpers, 'REAL_STATE_DIRS', (watched,)):
            before = helpers.real_state_snapshot()
            change()
            return helpers.real_state_difference(before, helpers.real_state_snapshot())

    def lang(self, composed, entries):
        (composed / '.projects.lang.json').write_text(json.dumps(entries), encoding='utf-8')

    def other_process_rewrite(self, composed, entries):
        """A different process writes `.projects.lang.json.tmp-<its pid>` and replaces the registry with it (the atomic write of `_write_registry`)."""
        script = ('import os, sys\nd = sys.argv[1]\ntmp = d + "/.projects.lang.json.tmp-" + str(os.getpid())\n'
                  'open(tmp, "w").write(sys.argv[2])\nos.replace(tmp, d + "/.projects.lang.json")\nprint(os.getpid())\n')
        done = subprocess.run([sys.executable, '-I', '-c', script, str(composed), json.dumps(entries)], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertFalse(tmp_paths.child(composed, f'.projects.lang.json.tmp-{done.stdout.strip()}').exists())

    def test_the_atomic_rewrite_by_another_process_without_a_change_of_a_temporary_project_is_not_a_difference(self):
        watched, composed = self.watched()
        inside = str(Path(tempfile.gettempdir()) / 'state-guard-lang-a')
        self.lang(composed, {f'{inside}#core,core-en': {'feature': 'a'}, '/srv/real#core,core-en': {'feature': 'b'}})
        # the entry of the real project (outside the temporary directory) changes: not compared; the temporary one is the same
        self.assertEqual(self.difference(watched, lambda: self.other_process_rewrite(
            composed, {f'{inside}#core,core-en': {'feature': 'a'}, '/srv/real#core,core-en': {'feature': 'CHANGED'}})), [])

    def test_a_changed_entry_of_a_temporary_project_is_one_readable_difference_line(self):
        watched, composed = self.watched()
        inside = str(Path(tempfile.gettempdir()) / 'state-guard-lang-b')
        self.lang(composed, {f'{inside}#core,core-en': {'feature': 'a'}})
        lines = self.difference(watched, lambda: self.other_process_rewrite(composed, {f'{inside}#core,core-en': {'feature': 'b'}}))
        self.assertEqual(len(lines), 1, lines)
        self.assertIn(f'.projects.lang.json[{inside}#core,core-en]', lines[0])

    def test_a_new_entry_of_a_temporary_project_is_seen_and_its_key_is_compared_by_the_project_before_the_last_hash(self):
        watched, composed = self.watched()
        inside = str(Path(tempfile.gettempdir()) / 'state-guard-lang#c')
        self.assertEqual(len(self.difference(watched, lambda: self.lang(composed, {f'{inside}#core,core-en': {'feature': 'a'}}))), 1)
        watched, composed = self.watched()
        self.assertEqual(self.difference(watched, lambda: self.lang(composed, {'/srv/other#core': {'feature': 'b'}})), [],
                         'a project outside the temporary directory: no entry is compared')

    def test_a_key_without_a_project_part_is_never_compared(self):
        watched, composed = self.watched()
        self.assertEqual(self.difference(watched, lambda: self.lang(composed, {'#core': {'feature': 'a'}, 'plain': {'feature': 'b'}})), [])

    def test_a_leftover_temporary_file_of_the_derived_registry_is_ignored(self):
        watched, composed = self.watched()
        self.assertEqual(self.difference(watched, lambda: (composed / '.projects.lang.json.tmp-4242').write_text('{', encoding='utf-8')), [])

    def test_a_file_that_merely_starts_like_the_registry_is_seen(self):
        watched, composed = self.watched()
        self.assertNotEqual(self.difference(watched, lambda: (composed / '.projects.lang.jsonx').write_text('{', encoding='utf-8')), [])
        self.assertNotEqual(self.difference(watched, lambda: (composed / 'projects.lang.json.tmp-1').write_text('{', encoding='utf-8')), [])

    def test_a_new_or_changed_content_of_the_derived_directory_is_seen_while_its_mtime_alone_is_not(self):
        watched, composed = self.watched()
        derived = composed / '.en'
        os.utime(derived, ns=(10 ** 9, 10 ** 9))
        self.assertEqual(self.difference(watched, lambda: os.utime(derived, ns=(5 * 10 ** 9, 5 * 10 ** 9))), [])
        self.assertNotEqual(self.difference(watched, lambda: (derived / 'feature' / 'fresh').mkdir()), [])
        self.assertNotEqual(self.difference(watched, lambda: (derived / 'feature' / 'abc123' / 'new.md').write_text('x', encoding='utf-8')), [])
        self.assertNotEqual(self.difference(watched, lambda: __import__('shutil').rmtree(derived / 'feature' / 'abc123')), [])


@needs_os_symlinks
class DerivedViewsTests(ComposeCase):
    """`skill_link_state` and the `orphans` finding see the derived tree (`composed/.en/`)."""

    def setUp(self):
        super().setUp()
        from cli_module import fresh_cli
        self.gen = fresh_cli()
        self.addCleanup(self.gen.release_composed_lock)
        self.add_layers(core=CORE_FILES, org=ORG_FILES)
        self.project = self.new_project('views', skills=('feature',))
        self.layerset = layers.resolve_layers(self.project)
        self.files = self.layerset.skill_files('feature')
        self.cache = helpers.composed_root()

    def linked(self, target, name='lnk'):
        path = tmp_paths.child(self.work, name)
        path.symlink_to(target, target_is_directory=True)
        return path

    def test_a_link_to_a_composite_of_a_derived_set_is_ok_and_not_foreign(self):
        derived = self.gen.build_composite('feature', self.files, ('core', 'org'))
        self.assertEqual(derived.parent.parent, self.cache / '.en')
        self.assertEqual(quality.skill_link_state(self.layerset, 'feature', self.linked(derived)), 'ok')
        plain = self.gen.build_composite('feature', self.files)
        self.assertEqual(quality.skill_link_state(self.layerset, 'feature', self.linked(plain, 'lnk2')), 'ok')

    def test_a_derived_composite_that_no_longer_matches_the_layers_is_stale(self):
        derived = self.gen.build_composite('feature', self.files, ('core', 'org'))
        write(derived / 'references' / 'stray.md', 'regular file\n')
        self.assertEqual(quality.skill_link_state(self.layerset, 'feature', self.linked(derived)), 'stale')

    def test_orphans_and_other_skills_under_the_derived_tree_are_foreign(self):
        derived = self.gen.build_composite('feature', self.files, ('core', 'org'))
        orphans = derived.with_name(derived.name + '.orphans')
        write(orphans / 'x.md', 'x\n')
        self.assertEqual(quality.skill_link_state(self.layerset, 'feature', self.linked(orphans)), 'foreign')
        other = self.cache / '.en' / 'another' / ('1' * 64)
        write(other / 'SKILL.md', 'x\n')
        self.assertEqual(quality.skill_link_state(self.layerset, 'feature', self.linked(other, 'lnk3')), 'foreign')
        deeper = self.cache / '.en' / 'feature' / 'dir' / ('2' * 64)
        write(deeper / 'SKILL.md', 'x\n')
        self.assertEqual(quality.skill_link_state(self.layerset, 'feature', self.linked(deeper, 'lnk4')), 'foreign')

    def findings(self, **kwargs):
        return [item for item in layers.check_layers(layers.resolve_layers(self.project), **kwargs) if item['code'] == 'orphans']

    def test_orphans_of_the_derived_tree_are_listed_and_empty_ones_are_not(self):
        write(self.cache / '.en' / 'feature' / 'abc123.orphans' / 'stray.md', 'x\n')
        (self.cache / '.en' / 'feature' / 'def456.orphans').mkdir(parents=True)
        write(self.cache / '.en' / 'feature' / 'abc123' / 'SKILL.md', 'a regular composite entry\n')
        found = self.findings()
        self.assertEqual([item['severity'] for item in found], ['warning'])
        self.assertIn('abc123.orphans', found[0]['message'])
        self.assertIn('.en', found[0]['message'])
        self.assertNotIn('def456', found[0]['message'])
        self.assertEqual(self.findings(orphans=False), [])

    def test_orphans_of_both_trees_are_both_listed_and_a_wrong_depth_is_not(self):
        write(self.cache / 'feature' / 'aaa.orphans' / 'a.md', 'x\n')
        write(self.cache / '.en' / 'feature' / 'bbb.orphans' / 'b.md', 'x\n')
        write(self.cache / '.en' / 'feature' / 'deep' / 'ccc.orphans' / 'd.md', 'x\n')  # too deep
        messages = ' '.join(item['message'] for item in self.findings())
        self.assertEqual(len(self.findings()), 2, messages)
        self.assertIn('aaa.orphans', messages)
        self.assertIn('bbb.orphans', messages)
        self.assertNotIn('ccc.orphans', messages)


if __name__ == '__main__':
    unittest.main()
