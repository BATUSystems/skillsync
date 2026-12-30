"""CORE-2120-KOKPIT-PLANY K3: the `dashboard.plans` key (manifest + allowlist of the machine config) and the read-only reader of plan sources.

Covers: the consent of BOTH sources, unknown keys and bad types, a root outside the allowlist, `..`, relative paths, a link as the leaf of the root, a link as the
file, a file swapped for a link or deleted right before the open (K/S/L/D like `test_skillsync_plan_read_b`), a Windows junction (by its reparse tag), the manifest of a
worktree that is ignored, no absolute path in the result, and the limits. Nothing listens on a port; the config of the machine is a temporary file."""
from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))

from layers_helpers import guard_real_state, needs_os_symlinks  # noqa: E402
from tmp_paths import child  # noqa: E402
from skillsync_workflow import dashboard_listen as listen  # noqa: E402
from skillsync_workflow import dashboard_plan_sources as sources_mod  # noqa: E402
from skillsync_workflow import dashboard_worktrees  # noqa: E402
import test_skillsync_plan_read_b as readb  # noqa: E402

CANARY = readb.CANARY
BODY = '# Plan\n\nStatus: in-progress\n'


def manifest(plans, **extra):
    return {'dashboard': {'plans': plans, **extra}}


def machine(roots):
    return {'plans': {'roots': roots}}


class Base(readb.Case):
    """A temporary tree: `ops` (the repository with plans) and `outside`; the root allowed by the machine is the tree itself."""

    def setUp(self):
        super().setUp()
        self.repo = child(self.tmp, 'ops')
        self.plans = self.repo / 'docs' / 'plans'
        self.plans.mkdir(parents=True)
        self.allowed = str(self.tmp)

    def plan(self, name='alpha.md', body=BODY):
        path = child(self.plans, name)
        path.write_bytes(body.encode('utf-8'))   # not write_text: on Windows it writes CRLF, the reader returns the bytes as they are
        return path

    def read(self, entries=None, roots=None):
        found, problems = sources_mod.plan_sources(manifest([str(self.repo)] if entries is None else entries),
                                                   machine([self.allowed] if roots is None else roots))
        return sources_mod.read_plans(found), found, problems

    def names(self, **kw):
        return sorted(row['path'] for row in self.read(**kw)[0]['files'])


class Consent(Base):
    def test_both_agree_gives_the_plans(self):
        self.plan()
        result, found, problems = self.read()
        self.assertEqual(problems, [])
        self.assertEqual([row['path'] for row in result['files']], ['docs/plans/alpha.md'])
        self.assertEqual(result['files'][0]['text'], BODY)
        self.assertEqual(result['files'][0]['source'], found[0].id)

    def test_no_consent_in_the_machine_config(self):
        self.plan()
        for given in (None, {}, {'plans': {}}, {'plans': {'roots': []}}, {'identity': {'team': True}}):
            with self.subTest(machine=given):
                found, problems = sources_mod.plan_sources(manifest([str(self.repo)]), given)
                self.assertEqual(found, [])
                self.assertTrue(problems and 'machine config' in problems[0])

    def test_consent_only_in_the_machine_config(self):
        self.plan()
        for given in ({}, {'dashboard': {}}, None):
            found, problems = sources_mod.plan_sources(given, machine([self.allowed]))
            self.assertEqual((found, problems), ([], []))

    def test_machine_consent_read_from_the_config_file(self):
        guard_real_state(self)
        self.plan()
        config = child(self.tmp, 'config.yaml')
        config.write_text(f'dashboard:\n  plans:\n    roots:\n      - {self.allowed}\n', encoding='utf-8')
        with mock.patch.dict(os.environ, {'SKILLSYNC_CONFIG': str(config)}):
            found, problems = sources_mod.plan_sources(manifest([str(self.repo)]))
            self.assertEqual((len(found), problems), (1, []))
        config.write_text('dashboard:\n  identity:\n    team: true\n', encoding='utf-8')
        with mock.patch.dict(os.environ, {'SKILLSYNC_CONFIG': str(config)}):
            self.assertEqual(sources_mod.plan_sources(manifest([str(self.repo)]))[0], [])

    def test_unreadable_machine_config_is_no_plans_not_an_exception(self):
        guard_real_state(self)
        config = child(self.tmp, 'config.yaml')
        config.write_text('dashboard: [unclosed\n', encoding='utf-8')
        with mock.patch.dict(os.environ, {'SKILLSYNC_CONFIG': str(config)}):
            found, problems = sources_mod.plan_sources(manifest([str(self.repo)]))
        self.assertEqual(found, [])
        self.assertEqual(len(problems), 1)

    def test_root_outside_the_allowlist(self):
        self.plan()
        other = child(self.tmp, 'other-root')
        other.mkdir()
        found, problems = sources_mod.plan_sources(manifest([str(self.repo)]), machine([str(other)]))
        self.assertEqual(found, [])
        self.assertIn('outside dashboard.plans.roots', problems[0])
        self.assertNotIn(str(self.repo), ' '.join(problems))

    def test_a_prefix_sibling_is_not_under_the_root(self):
        sibling = Path(str(self.repo) + '-more')
        (sibling / 'docs' / 'plans').mkdir(parents=True)
        found, _ = sources_mod.plan_sources(manifest([str(sibling)]), machine([str(self.repo)]))
        self.assertEqual(found, [])

    def test_the_root_itself_and_duplicates(self):
        found, problems = sources_mod.plan_sources(manifest([str(self.repo), str(self.repo) + os.sep]), machine([str(self.repo)]))
        self.assertEqual((len(found), problems), (1, []))

    def test_dot_dot_and_relative_are_refused_by_validation(self):
        for entry in (f'{self.repo}/../ops', 'docs/plans', '', '  ', 5, None, ['x']):
            with self.subTest(entry=entry):
                errors, _ = listen.validate_dashboard({'plans': [entry]}, 'dashboard', narrow_only=True)
                self.assertTrue(errors, entry)
                found, problems = sources_mod.plan_sources(manifest([entry]), machine([self.allowed]))
                self.assertEqual(found, [])
                self.assertTrue(problems)

    def test_absolute_path_outside_through_dot_dot_in_roots(self):
        errors, _ = listen.validate_dashboard({'plans': {'roots': ['/srv/example/../etc']}}, 'dashboard (machine config)')
        self.assertTrue(errors)

    def test_tilde_is_expanded_in_both_sources(self):
        home = child(self.tmp, 'home')
        (home / 'ops' / 'docs' / 'plans').mkdir(parents=True)
        (home / 'ops' / 'docs' / 'plans' / 'b.md').write_text(BODY, encoding='utf-8')
        with mock.patch.dict(os.environ, {'HOME': str(home), 'USERPROFILE': str(home)}):
            found, problems = sources_mod.plan_sources(manifest(['~/ops']), machine(['~']))
            self.assertEqual(problems, [])
            self.assertEqual([row['path'] for row in sources_mod.read_plans(found)['files']], ['docs/plans/b.md'])


class Validation(unittest.TestCase):
    def test_valid_sections(self):
        self.assertEqual(listen.validate_dashboard({'plans': ['/srv/example/ops', '~/ops']}, 'dashboard', narrow_only=True), ([], []))
        self.assertEqual(listen.validate_dashboard({'plans': []}, 'dashboard', narrow_only=True), ([], []))
        self.assertEqual(listen.validate_dashboard({'plans': {'roots': ['/srv/example']}}, 'dashboard (machine config)'), ([], []))

    def test_known_key_and_types(self):
        self.assertIn('plans', listen.KNOWN_KEYS)
        self.assertIsNone(listen.blocking_unknown_keys(manifest(['/srv/example/ops']), machine(['/srv/example'])))
        for manifest_value in ('/srv/example/ops', {'roots': []}, 5, True):
            self.assertTrue(listen.validate_dashboard({'plans': manifest_value}, 'dashboard', narrow_only=True)[0], manifest_value)
        for machine_value in (['/srv/example'], 'x', 3, {'roots': '/srv/example'}, {'roots': [1]}, {'rootz': []}):
            self.assertTrue(listen.validate_dashboard({'plans': machine_value}, 'dashboard (machine config)')[0], machine_value)

    def test_a_neighbour_unknown_key_still_blocks(self):
        self.assertIn('planz: unknown key', listen.blocking_unknown_keys({'dashboard': {'planz': []}}, machine={}))

    def test_too_many_entries(self):
        entries = [f'/srv/example/r{index}' for index in range(listen.MAX_PLAN_ENTRIES + 1)]
        self.assertTrue(listen.validate_dashboard({'plans': entries}, 'dashboard', narrow_only=True)[0])

    def test_messages_never_name_the_value(self):
        secret = '/srv/example/../token-abc123'
        errors, _ = listen.validate_dashboard({'plans': [secret]}, 'dashboard', narrow_only=True)
        self.assertTrue(errors)
        self.assertNotIn('abc123', ' '.join(errors))
        errors, _ = listen.validate_dashboard({'plans': {'roots': [secret], 'x': 1}}, 'dashboard (machine config)')
        self.assertNotIn('abc123', ' '.join(errors))

    def test_invalid_section_gives_no_entries_and_a_problem_without_values(self):
        found, problems = listen.plans_decision(manifest(['/srv/example/../token-abc123']), machine(['/srv/example']))
        self.assertEqual(found, [])
        self.assertNotIn('abc123', ' '.join(problems))

    def test_settings_raise_for_bad_plans(self):
        with self.assertRaises(ValueError):
            listen.settings(manifest('nope'), machine={})


class MainManifestOnly(Base):
    def test_the_manifest_of_a_worktree_is_not_read(self):
        from skillsync_workflow.dashboard import token
        self.plan()
        main_dir, worktree = child(self.tmp, 'main-co'), child(self.tmp, 'wt-co')
        for directory in (main_dir, worktree):
            (directory / '.github').mkdir(parents=True)
        (worktree / '.github' / '.skillsync.yaml').write_text(f'dashboard:\n  plans:\n    - {self.repo}\n', encoding='utf-8')
        (main_dir / '.github' / '.skillsync.yaml').write_text('name: x\n', encoding='utf-8')
        project = SimpleNamespace(main_path=str(main_dir))
        with mock.patch.object(listen, 'machine_section', return_value=machine([self.allowed])):
            found, problems = token.plan_sources(project, str(worktree), {'dashboard': {'plans': [str(self.repo)]}})
        self.assertEqual((found, problems), ([], []))
        (main_dir / '.github' / '.skillsync.yaml').write_text(f'name: x\ndashboard:\n  plans:\n    - {self.repo}\n', encoding='utf-8')
        with mock.patch.object(listen, 'machine_section', return_value=machine([self.allowed])):
            found, problems = token.plan_sources(project, str(worktree), {})
        self.assertEqual((len(found), problems), (1, []))

    def test_an_unknown_key_of_another_dashboard_entry_is_a_problem_of_the_plans_not_a_silence(self):
        from skillsync_workflow.dashboard import token
        main_dir = child(self.tmp, 'main-co')
        (main_dir / '.github').mkdir(parents=True)
        project = SimpleNamespace(main_path=str(main_dir))
        asked = {'dashboard': {'plans': [str(self.repo)], 'future_key': 1}}
        (main_dir / '.github' / '.skillsync.yaml').write_text(f'name: x\ndashboard:\n  future_key: 1\n  plans:\n    - {self.repo}\n', encoding='utf-8')
        with mock.patch.object(listen, 'machine_section', return_value=machine([self.allowed])):
            found, problems = token.plan_sources(project, str(main_dir), asked)
        self.assertEqual(found, [])
        self.assertEqual(len(problems), 1)
        self.assertTrue(problems[0].startswith('dashboard.plans: ignored'), problems)
        self.assertIn('future_key', problems[0])
        self.assertNotIn(str(self.tmp), problems[0])
        (main_dir / '.github' / '.skillsync.yaml').write_text('name: x\ndashboard:\n  future_key: 1\n', encoding='utf-8')   # no `plans` asked: nothing to explain
        with mock.patch.object(listen, 'machine_section', return_value=machine([self.allowed])):
            self.assertEqual(token.plan_sources(project, str(main_dir), {'dashboard': {'future_key': 1}}), ([], []))

    def test_without_a_main_checkout_there_is_nothing(self):
        from skillsync_workflow.dashboard import token
        found, problems = token.plan_sources(SimpleNamespace(main_path=None), str(self.tmp), manifest([str(self.repo)]))
        self.assertEqual((found, problems), ([], []))


class Reader(Base):
    def test_only_markdown_files_of_docs_plans_and_sorted(self):
        self.plan('b.md')
        self.plan('a.md')
        self.plan('notes.txt')
        (self.plans / 'sub').mkdir()
        (self.plans / 'sub' / 'c.md').write_text(BODY, encoding='utf-8')
        (self.repo / 'docs' / 'specs').mkdir()
        (self.repo / 'docs' / 'specs' / 's.md').write_text(BODY, encoding='utf-8')
        self.assertEqual(self.names(), ['docs/plans/a.md', 'docs/plans/b.md'])

    def test_no_absolute_path_in_the_result(self):
        self.plan()
        result, found, _ = self.read()
        dump = json.dumps(result, default=str) + repr(found)
        self.assertNotIn(str(self.tmp), dump)
        self.assertNotIn(str(self.repo), dump)
        for row in result['files']:
            self.assertEqual(sorted(row), ['mtime', 'path', 'sha', 'size', 'source', 'text'])
            self.assertFalse(os.path.isabs(row['path']))

    def test_missing_directories_are_empty_not_an_error(self):
        self.assertEqual(self.read()[0], {'files': [], 'truncated': False, 'skipped': 0})
        self.assertEqual(self.read(entries=[str(child(self.tmp, 'nothing'))])[0]['files'], [])

    def test_read_document_accepts_only_plan_paths(self):
        self.plan()
        source = self.read()[1][0]
        self.assertEqual(sources_mod.read_document(source, 'docs/plans/alpha.md')['text'], BODY)
        for rel in ('docs/specs/alpha.md', 'docs/plans/../plans/alpha.md', '../alpha.md', 'docs/plans/sub/a.md', 'docs/plans/alpha.txt', '/etc/passwd',
                    'docs/plans/', '', None, 'docs/plans/a\0.md'):
            with self.subTest(rel=rel), self.assertRaises(OSError):
                sources_mod.read_document(source, rel)

    def test_limit_of_files(self):
        with mock.patch.object(sources_mod, 'MAX_FILES', 3):
            for index in range(5):
                self.plan(f'p{index}.md')
            result = self.read()[0]
        self.assertEqual(len(result['files']), 3)
        self.assertTrue(result['truncated'])

    def test_limit_of_file_size(self):
        self.plan('big.md', 'x' * 200)
        self.plan('small.md')
        with mock.patch.object(sources_mod, 'MAX_FILE_BYTES', 100):
            result = self.read()[0]
        self.assertEqual([row['path'] for row in result['files']], ['docs/plans/small.md'])
        self.assertEqual(result['skipped'], 1)

    def test_limit_of_total_size(self):
        for index in range(4):
            self.plan(f'p{index}.md', 'y' * 60)
        with mock.patch.object(sources_mod, 'MAX_TOTAL_BYTES', 130):
            result = self.read()[0]
        self.assertEqual(len(result['files']), 2)
        self.assertTrue(result['truncated'])

    def test_limit_of_sources(self):
        with mock.patch.object(sources_mod, 'MAX_SOURCES', 2):
            repos = []
            for index in range(3):
                repo = child(self.tmp, f'r{index}')
                (repo / 'docs' / 'plans').mkdir(parents=True)
                repos.append(str(repo))
            found, _ = sources_mod.plan_sources(manifest(repos), machine([self.allowed]))
        self.assertEqual(len(found), 2)

    def test_not_utf8_is_skipped(self):
        (self.plans / 'bad.md').write_bytes(b'\xff\xfe\x00bad')
        self.plan()
        result = self.read()[0]
        self.assertEqual([row['path'] for row in result['files']], ['docs/plans/alpha.md'])
        self.assertEqual(result['skipped'], 1)

    def test_junction_by_reparse_tag_is_refused(self):
        """Windows junctions and mount points have no symlink flag: the reparse tag decides (`dashboard_worktrees._LINK_TAGS`); simulated here, on every system."""
        self.plan()
        tag = 0xA0000003
        real = os.lstat

        def fake(path, *args, **kwargs):
            info = real(path, *args, **kwargs)
            if os.path.basename(os.fspath(path)) == 'plans':
                return SimpleNamespace(st_mode=info.st_mode, st_reparse_tag=tag)
            return info
        self.assertEqual(self.names(), ['docs/plans/alpha.md'])
        with mock.patch.object(dashboard_worktrees, '_LINK_TAGS', (tag,)), mock.patch.object(dashboard_worktrees.os, 'lstat', fake):
            self.assertEqual(self.names(), [])
            with self.assertRaises(OSError):
                sources_mod.read_document(self.read()[1][0], 'docs/plans/alpha.md')

    def test_file_with_reparse_tag_is_not_listed(self):
        self.plan()
        entry = SimpleNamespace(st_mode=stat.S_IFREG | 0o644, st_reparse_tag=0xA000000C)
        with mock.patch.object(dashboard_worktrees, '_LINK_TAGS', (0xA000000C,)):
            self.assertFalse(sources_mod._plain_file(entry))
        self.assertTrue(sources_mod._plain_file(SimpleNamespace(st_mode=stat.S_IFREG | 0o644)))


@readb.needs_os_symlinks
class Links(Base):
    def test_symlinked_root_leaf_is_refused(self):
        real = child(self.tmp, 'real-ops')
        (real / 'docs' / 'plans').mkdir(parents=True)
        (real / 'docs' / 'plans' / 'x.md').write_text(f'{CANARY}\n', encoding='utf-8')
        link = child(self.tmp, 'linked-ops')
        link.symlink_to(real, target_is_directory=True)
        self.assertEqual(self.names(entries=[str(link)]), [])
        self.assertEqual(self.names(entries=[str(real)]), ['docs/plans/x.md'])   # control: the same repository without the link
        # the leaf of the allowed root itself
        self.assertEqual(self.names(entries=[str(link)], roots=[str(link)]), [])

    def test_symlinked_docs_or_plans_directory_is_refused(self):
        outside = self.outside / 'plans'
        outside.mkdir()
        (outside / 'x.md').write_text(f'{CANARY}\n', encoding='utf-8')
        self.plans.rmdir()
        self.plans.symlink_to(outside, target_is_directory=True)
        self.assertEqual(self.names(), [])
        self.plans.unlink()
        (self.repo / 'docs').rmdir()
        (self.repo / 'docs').symlink_to(self.outside, target_is_directory=True)
        (self.outside / 'plans').mkdir(exist_ok=True)
        self.assertEqual(self.names(), [])

    def test_symlinked_entry_below_the_root_is_refused(self):
        group = child(self.tmp, 'group')
        group.mkdir()
        (group / 'ops').symlink_to(self.repo, target_is_directory=True)
        self.plan()
        self.assertEqual(self.names(entries=[str(group / 'ops')]), [])
        real_group = child(self.tmp, 'real-group')
        real_group.mkdir()
        link_dir = child(self.tmp, 'ln')
        link_dir.symlink_to(real_group, target_is_directory=True)
        (real_group / 'ops2' / 'docs' / 'plans').mkdir(parents=True)
        (real_group / 'ops2' / 'docs' / 'plans' / 'x.md').write_text(BODY, encoding='utf-8')
        self.assertEqual(self.names(entries=[str(link_dir / 'ops2')]), [])

    def test_the_manifest_cannot_climb_out_of_the_allowlist_with_a_link(self):
        link = child(self.tmp, 'ops-link')
        link.symlink_to(self.outside, target_is_directory=True)
        (self.outside / 'docs' / 'plans').mkdir(parents=True)
        (self.outside / 'docs' / 'plans' / 'x.md').write_text(f'{CANARY}\n', encoding='utf-8')
        self.assertEqual(self.names(entries=[str(link)], roots=[str(self.repo)]), [])   # outside the allowlist
        self.assertEqual(self.names(entries=[str(link)]), [])   # inside it, but a link

    def test_triad_of_a_plan_file(self):
        def setup():
            self.repo = child(self.tmp, 'ops')
            self.plans = self.repo / 'docs' / 'plans'
            self.plans.mkdir(parents=True, exist_ok=True)
            target = self.plans / 'alpha.md'
            target.write_text(BODY, encoding='utf-8')
            return target, self.out('c.md', f'{CANARY} plan\n')
        self.triad(setup, lambda: sources_mod.read_plans(sources_mod.plan_sources(manifest([str(self.repo)]), machine([str(self.tmp)]))[0]))

    def test_listing_is_by_leaf_not_by_target(self):
        """A link named `*.md` that points to a regular file outside is not even listed, and `read_document` refuses it."""
        outside = self.out('c.md', f'{CANARY}\n')
        (self.plans / 'evil.md').symlink_to(outside)
        self.plan()
        result, found, _ = self.read()
        self.assertEqual([row['path'] for row in result['files']], ['docs/plans/alpha.md'])
        with self.assertRaises(OSError):
            sources_mod.read_document(found[0], 'docs/plans/evil.md')


if __name__ == '__main__':
    unittest.main()
