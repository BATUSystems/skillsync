"""CORE-2100-SEC K1 (spec D1, AK1): the write boundary of a project for `link`, `instructions`, `watch`, `pull`, `add`, `import` and `skills remove`.

Contract under test, through the commands only:
 * a MANAGED DIRECTORY (`.github`, `.claude`, ...) whose real path leaves the project (or `.github/skills` that resolves anywhere but to its own
   directory) blocks the project: exit 2, a message with the path and the target, nothing written in it, the other projects of the run go on;
 * every TARGET of a write or removal under the project is checked: outside the project or inside its `.git` = refused, exit 1, the target untouched
   (and not created when the link dangles); a relative path of the state with `..` or an absolute one is rejected;
 * ENTRIES of `.github/skills`: only ours go (a link, a junction, a link that git wrote as a file, an unchanged copy of the state).
Safety of this module: the code under test removes files, so EVERY decoy, project and link target lies inside the temporary directory of the test
(`plant` refuses anything else). HOME and the state directories are isolated by `IsolatedTestCase`.
Negative assertions ("the decoy did not change") have a proof that they can fail: `HarnessSelfCheck`, and the red run on the code before the fix."""
import hashlib
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
from layers_helpers import (SKILL_TEXT, SKILLSYNC, LayersCase, commit, git, needs_os_symlinks, tree_snapshot,  # noqa: E402
                            write, yaml_text)
from tmp_paths import child, descend  # noqa: E402
from skillsync_workflow import boundary  # noqa: E402

MANAGED_DIRS = ('.github', '.github/skills', '.github/instructions', '.claude', '.claude/skills', '.claude/agents', '.claude/hooks',
                '.claude/output-styles', '.codex', '.codex/agents', '.agents', '.agents/skills', '.cursor', '.cursor/rules', '.vscode')
ROW_ONE_DIRS = ('.github', '.github/skills', '.claude', '.claude/hooks', '.agents/skills', '.claude/output-styles')
MODES = ('symlink', 'copy', 'dry-run')
COPY_ROOTS = ('.github/skills', '.claude/skills', '.agents/skills')
STATE = '.github/.skillsync-state.json'
MANIFEST = '.github/.skillsync.yaml'
HOOK_SCRIPTS = ('guard-commands.py', 'check-closure.py', 'check-tests.py', 'guard-generated.py', 'session-context.py',
                'check-subagent-report.py', 'statusline.py', 'guard-tests.py')
EMPTY_TASKS = '{"version": "2.0.0", "tasks": []}\n'
OWN_CONFIG = 'model = "own"\n'
OWN_AGENTS = '# my own agents file\n'
TAKE_AWAY = 'move it out or delete it'


def base_files():
    files = {
        'instructions/_base.md': '# Core base\n<!-- SKILLSYNC:BASE-END -->\n',
        'instructions/proj.md': '# Project template\n',
        'codex.yaml': 'max_concurrent_threads_per_session: 2\nagents:\n  mechanic:\n    name: mechanic\n',
        'agents/mechanic.md': '---\nname: mechanic\ndescription: mechanic\n---\nbody\n',
        'output-styles/karta.md': '---\nname: karta\ndescription: d\n---\nbody\n',
    }
    for name in ('feature', 'foo', 'bar'):
        files[f'skills/{name}/SKILL.md'] = SKILL_TEXT.format(name)
        files[f'skills/{name}/references/ref.md'] = f'{name} reference\n'
    for script in HOOK_SCRIPTS:
        files[f'hooks/{script}'] = f'#!/usr/bin/env python3\n# {script} from the library\n'
    return files


def content_hash(text):
    """The base hash of a copy file as the state records it: SHA-256 of the content with LF line endings."""
    return hashlib.sha256(text.encode('utf-8').replace(b'\r\n', b'\n')).hexdigest()


def at(base, relative):
    """`base/relative` for a path written in this module, WITHOUT resolving it: the cases here walk through links on purpose (`tmp_paths.descend`
    refuses a path that resolves out of the base). Dot components are refused."""
    parts = relative.split('/')
    assert parts and all(part not in ('', '.', '..') for part in parts), relative
    return Path(base).joinpath(*parts)


class BoundaryCase(LayersCase):
    def setUp(self):
        super().setUp()
        self.assertTrue(self.root.is_relative_to(Path(tempfile.gettempdir()).resolve()), self.root)
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop('SKILLSYNC_NO_SYMLINK', None)   # the mode of every call is chosen by the test (manifest `sync.method`)
        os.environ.pop('CLAUDE_CONFIG_DIR', None)
        self.core = self.layer_dir('core', 'core', base_files())
        self.personal = self.layer_dir('me', 'personal', {})
        self.entries = [('core', 'core', self.core), ('me', 'personal', self.personal)]
        self.write_config(self.entries, [(['**'], ['core', 'me'])])
        self.number = 0

    # ------------------------------------------------------------ fixtures

    def fresh(self, prefix='n'):
        self.number += 1
        return f'{prefix}{self.number}'

    def manifest(self, method='symlink', **changes):
        data = {
            'version': 1,
            'skills': ['feature', 'foo'],
            'agents': ['mechanic'],
            'claude': {'output_styles': True, 'statusline': True},
            'codex': True,
            'cursor': {'skills': True, 'rules': {'base': 'proj', 'project': 'proj'}},
            'instructions': {'merge': ['_base'], 'template': 'proj'},
            'sync': {'method': method},
        }
        data.update(changes)
        return {key: value for key, value in data.items() if value is not None}

    def stop_manifest(self, method='symlink'):
        """The variant that writes the Stop hook of tests (`.claude/settings.json`): a project without the `feature` skill."""
        return self.manifest(method, skills=['foo'], hooks={'stop_tests': True}, tests={'command': 'true'})

    def make_project(self, data=None, parent=None, name=None):
        base = descend(self.work, parent or 'p')
        project = child(base, name or self.fresh('proj'))
        write(project / '.github' / '.skillsync.yaml', yaml_text(data if data is not None else self.manifest()))
        return project

    def decoy_dir(self):
        """A directory outside every project (and inside the temporary directory) with content that a wrong `link` would change."""
        decoy = child(self.root, self.fresh('decoy'))
        for rel in ('sentinel.txt', 'victim/SKILL.md', 'victim/deep/data.txt', 'foo/SKILL.md', 'mechanic.md', 'mechanic.toml', 'old.mdc',
                    'base.mdc', 'tasks.json', 'settings.local.json'):
            write(descend(decoy, rel), '{}\n' if rel.endswith('.json') else f'decoy {rel}\n')
        return decoy

    def inside_tmp(self, path):
        return Path(os.path.realpath(path)).is_relative_to(self.root)

    def plant(self, link, target):
        """A symlink `link` -> `target`; refuses a link or a target outside the temporary directory of the test."""
        link, target = Path(link), Path(target)
        self.assertTrue(self.inside_tmp(link.parent), f'unsafe link location: {link}')
        self.assertTrue(self.inside_tmp(target) and Path(os.path.realpath(target)) != self.root, f'unsafe link target: {target}')
        link.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(target, link, target_is_directory=target.is_dir())
        return link

    def cli(self, *args, cwd=None, env=None):
        """As `LayersCase.cli`, with the output decoded as UTF-8 on every system (the messages hold Polish text)."""
        return subprocess.run([sys.executable, str(SKILLSYNC), *args], capture_output=True, encoding='utf-8', errors='replace',
                              cwd=str(cwd or self.work), env={**os.environ, **(env or {})}, timeout=300)

    def sk(self, *args, cwd=None):
        process = self.cli(*args, cwd=cwd)
        process.output = (process.stdout + process.stderr).replace('\\', '/')
        return process

    def link(self, project, *extra):
        return self.sk('link', str(project), *extra)

    def link_ok(self, project, *extra):
        process = self.link(project, *extra)
        self.assertEqual(process.returncode, 0, process.output)
        self.assertNotIn('Traceback', process.output)
        return process

    def state_of(self, path):
        """Everything observable about `path` without following links; `None` when nothing is there."""
        path = Path(path)
        if path.is_symlink():
            target = os.readlink(path)
            # Windows: os.readlink returns the substitute name with the `\\?\` prefix for a link planted with a plain path.
            if os.name == 'nt' and target.startswith('\\\\?\\'):
                target = target[4:]
            return ('link', target)
        if path.is_dir():
            return ('dir', tree_snapshot(path))
        if path.is_file():
            return ('file', path.read_bytes(), path.stat().st_mtime_ns)
        return None

    def assert_unchanged(self, path, before):
        after = self.state_of(path)
        if after != before:
            if before and after and before[0] == after[0] == 'dir':
                changed = sorted(rel for rel in set(before[1]) | set(after[1]) if before[1].get(rel) != after[1].get(rel))
                self.fail(f'{path} changed: {changed[:20]}')
            self.fail(f'{path} changed: {str(before)[:200]} -> {str(after)[:200]}')

    def assert_exit(self, process, code):
        self.assertNotIn('Traceback', process.output)
        self.assertEqual(process.returncode, code, process.output)

    def assert_blocked(self, process, rel, target):
        self.assert_exit(process, 2)
        self.assertIn(rel, process.output, 'the message names the path')
        self.assertIn(str(target).replace('\\', '/'), process.output, 'the message names the target')

    def blocked_case(self, rel, data=None, dangling=False):
        """A project whose managed directory `rel` is a link out of it; returns (project, decoy, target of the link)."""
        data = data if data is not None else self.manifest()
        project = self.make_project(data)
        decoy = self.decoy_dir()
        if dangling:
            target = child(decoy, 'never-there')
        elif rel == '.github':
            target = decoy
            write(decoy / '.skillsync.yaml', yaml_text(data))
            write(decoy / 'skills' / 'victim' / 'data.txt', 'keep\n')
        else:
            target = decoy
        if rel == '.github':
            manifest = project / '.github' / '.skillsync.yaml'
            manifest.unlink()
            manifest.parent.rmdir()
        self.plant(at(project, rel), target)
        return project, decoy, target


class HarnessSelfCheck(BoundaryCase):
    """The proof that the negative assertions can fail."""

    def test_a_changed_decoy_is_reported_by_assert_unchanged(self):
        decoy = self.decoy_dir()
        victim = decoy / 'victim' / 'deep' / 'data.txt'
        before = self.state_of(decoy)
        self.assert_unchanged(decoy, before)
        victim.unlink()
        with self.assertRaisesRegex(AssertionError, 'victim/deep/data.txt'):
            self.assert_unchanged(decoy, before)
        absent = decoy / 'absent'
        nothing = self.state_of(absent)
        write(absent, 'created\n')
        with self.assertRaises(AssertionError):
            self.assert_unchanged(absent, nothing)

    @needs_os_symlinks
    def test_plant_refuses_a_target_outside_the_temporary_directory(self):
        outside = Path(tempfile.gettempdir()).resolve()
        with self.assertRaisesRegex(AssertionError, 'unsafe link target'):
            self.plant(self.work / 'x', outside)
        self.assertFalse(os.path.lexists(self.work / 'x'))


class PositiveControl(BoundaryCase):
    """The fixture really reaches every artefact that the refusal cases below plant a link on."""

    def test_a_clean_project_links_every_host_in_both_modes(self):
        for method in ('symlink', 'copy'):
            with self.subTest(method):
                project = self.make_project(self.manifest(method))
                self.link_ok(project)
                for rel in ('.github/skills/foo/SKILL.md', '.github/copilot-instructions.md', '.claude/skills/foo/SKILL.md',
                            '.claude/agents/mechanic.md', '.claude/output-styles/karta.md', '.codex/agents/mechanic.toml',
                            '.agents/skills/foo/SKILL.md', '.cursor/rules/base.mdc', '.vscode/tasks.json', '.mcp.json',
                            '.claude/settings.local.json', '.claude/hooks/guard-commands.py', 'CLAUDE.md', 'AGENTS.md'):
                    self.assertTrue(at(project, rel).is_file(), rel)
                self.link_ok(project)


class SecondCopyLinkChangesNothing(BoundaryCase):
    """Idempotence of `link` in copy mode over the WHOLE project: a second run rewrites no file (content, time, mode) and adds or removes nothing."""

    def everything(self, project):
        modes = {path.relative_to(project).as_posix(): path.lstat().st_mode for path in project.rglob('*')}
        return tree_snapshot(project), modes

    def test_a_second_link_in_copy_mode_rewrites_nothing(self):
        for variant, data, env in (('every host', self.manifest('copy'), {}), ('stop hook', self.stop_manifest('copy'), {}),
                                   ('symlinks switched off', self.manifest('symlink'), {'SKILLSYNC_NO_SYMLINK': '1'})):
            with self.subTest(variant), mock.patch.dict(os.environ, env):
                project = self.make_project(data)
                self.link_ok(project)
                self.assertFalse(at(project, '.claude/skills/foo').is_symlink(), 'the control: this is copy mode')
                for path in project.rglob('*'):   # an old date: a rewrite shows however coarse the clock of the file system is
                    if path.is_file() and not path.is_symlink():
                        os.utime(path, (1_000_000_000, 1_000_000_000))
                before = self.everything(project)
                self.link_ok(project)
                after = self.everything(project)
                self.assertEqual(sorted(after[0]), sorted(before[0]))
                self.assertEqual([rel for rel in before[0] if (after[0][rel], after[1][rel]) != (before[0][rel], before[1][rel])], [])


class WriteTextSkipsIdenticalBytes(BoundaryCase):
    """`boundary.write_text` leaves a regular file that already holds the bytes; every other target is written as before."""

    OLD = 1_000_000_000

    def planted(self, name, data):
        path = child(self.work, name)
        path.write_bytes(data)
        os.utime(path, (self.OLD, self.OLD))
        return path

    def test_identical_bytes_are_not_written_again(self):
        path = self.planted('same.md', 'zażółć\nline\n'.encode('utf-8'))
        boundary.write_text(path, 'zażółć\nline\n')
        self.assertEqual(path.stat().st_mtime, self.OLD)

    def test_other_content_and_other_line_endings_are_written(self):
        for name, data in (('other.md', b'old\n'), ('crlf.md', b'new\r\n'), ('longer.md', b'new\nmore\n'), ('undecodable.md', b'\xff\xfe')):
            with self.subTest(name):
                path = self.planted(name, data)
                boundary.write_text(path, 'new\n')
                self.assertEqual(path.read_bytes(), b'new\n')
                self.assertNotEqual(path.stat().st_mtime, self.OLD)

    def test_a_missing_file_is_created_also_when_empty(self):
        path = child(self.work, 'empty.md')
        boundary.write_text(path, '')
        self.assertEqual(path.read_bytes(), b'')

    @needs_os_symlinks
    def test_a_link_is_written_through_as_before(self):
        target = self.planted('target.md', b'same\n')
        link = child(self.work, 'link.md')
        os.symlink(target, link)
        boundary.write_text(link, 'same\n')
        self.assertTrue(link.is_symlink())
        self.assertNotEqual(target.stat().st_mtime, self.OLD)


class CopyOfACursorRuleStaysOurs(BoundaryCase):
    """A per-skill rule with the right bytes is kept only when it is a file of its own: a hard link to another file is replaced as before."""

    def test_a_hard_link_with_the_same_bytes_is_broken_and_the_other_file_is_left_alone(self):
        project = self.make_project(self.manifest('copy'))
        self.link_ok(project)
        rule = at(project, '.cursor/rules/foo.mdc')
        other = child(self.work, 'other.mdc')
        other.write_bytes(rule.read_bytes())
        os.chmod(other, 0o600)
        mode = other.stat().st_mode
        rule.unlink()
        os.link(other, rule)
        self.link_ok(project)
        self.assertEqual(rule.stat().st_nlink, 1)
        self.assertEqual(other.stat().st_mode, mode)


# ---------------------------------------------------------------- D1.1: managed directories

@needs_os_symlinks
class ManagedDirectoryBlocked(BoundaryCase):
    def run_two_projects(self, rel, mode):
        data = self.manifest('copy' if mode == 'copy' else 'symlink')
        run = self.fresh('run')
        blocked = self.make_project(data, parent=run, name='a-blocked')
        other = self.make_project(data, parent=run, name='b-ok')
        decoy = self.decoy_dir()
        if rel == '.github':
            write(decoy / '.skillsync.yaml', yaml_text(data))
            write(decoy / 'skills' / 'victim' / 'data.txt', 'keep\n')
            (blocked / '.github' / '.skillsync.yaml').unlink()
            (blocked / '.github').rmdir()
        self.plant(at(blocked, rel), decoy)
        self.write_config(self.entries, [(['**'], ['core', 'me'])], discover_paths=[str(descend(self.work, run))])
        return blocked, other, decoy

    def test_row_1_linked_directory_blocks_the_project_and_the_other_project_is_linked(self):
        for rel in ROW_ONE_DIRS:
            for mode in MODES:
                with self.subTest(rel=rel, mode=mode):
                    blocked, other, decoy = self.run_two_projects(rel, mode)
                    before_decoy, before_project, before_other = (self.state_of(item) for item in (decoy, blocked, other))
                    process = self.sk('link', *(['--dry-run'] if mode == 'dry-run' else []))
                    self.assert_unchanged(decoy, before_decoy)
                    self.assert_unchanged(blocked, before_project)
                    self.assert_blocked(process, rel, decoy)
                    self.assertIn('a-blocked', process.output)
                    if mode == 'dry-run':
                        self.assert_unchanged(other, before_other)
                        self.assertRegex(process.output, r'\[dry-run\][^\n]*b-ok')
                    else:
                        self.assertTrue((other / '.github' / 'skills' / 'foo' / 'SKILL.md').is_file(), process.output)
                        self.assertTrue((other / 'CLAUDE.md').is_file(), process.output)

    def test_every_managed_directory_that_leaves_the_project_blocks_it(self):
        for rel in MANAGED_DIRS:
            with self.subTest(rel=rel):
                project, decoy, target = self.blocked_case(rel)
                before_decoy, before_project = self.state_of(decoy), self.state_of(project)
                process = self.link(project)
                self.assert_unchanged(decoy, before_decoy)
                self.assert_unchanged(project, before_project)
                self.assert_blocked(process, rel, target)

    def test_directories_of_hosts_switched_off_in_the_manifest_block_too(self):
        data = self.manifest(skills=['foo'], agents=None, claude=False, codex=False, cursor=None)
        for rel in ('.claude', '.claude/hooks', '.codex', '.codex/agents', '.agents/skills', '.cursor/rules', '.vscode'):
            with self.subTest(rel=rel):
                project, decoy, target = self.blocked_case(rel, data)
                before_decoy, before_project = self.state_of(decoy), self.state_of(project)
                process = self.link(project)
                self.assert_unchanged(decoy, before_decoy)
                self.assert_unchanged(project, before_project)
                self.assert_blocked(process, rel, target)
        self.link_ok(self.make_project(data))   # control: the same manifest without a link

    def test_dangling_managed_directory_blocks_without_a_program_error(self):
        for rel in MANAGED_DIRS:
            if rel == '.github':
                continue   # without `.github` there is no manifest to select the project by: covered by `import` below
            with self.subTest(rel=rel):
                project, decoy, target = self.blocked_case(rel, dangling=True)
                before_decoy, before_project = self.state_of(decoy), self.state_of(project)
                process = self.link(project)
                self.assert_unchanged(decoy, before_decoy)
                self.assert_unchanged(project, before_project)
                self.assert_blocked(process, rel, target)

    def test_dangling_github_directory_blocks_import_without_a_program_error(self):
        project = child(self.work / 'p', self.fresh('proj'))
        decoy = self.decoy_dir()
        target = child(decoy, 'never-there')
        self.plant(project / '.github', target)
        before_decoy, before_project = self.state_of(decoy), self.state_of(project)
        process = self.sk('import', str(project))
        self.assert_unchanged(decoy, before_decoy)
        self.assert_unchanged(project, before_project)
        self.assert_blocked(process, '.github', target)

    def test_link_of_a_path_whose_github_leaves_the_project_without_a_manifest_is_blocked(self):
        for dangling in (False, True):
            with self.subTest(dangling=dangling):
                project = child(self.work / 'p', self.fresh('proj'))
                decoy = self.decoy_dir()
                target = child(decoy, 'never-there') if dangling else decoy   # the decoy holds no manifest
                self.plant(project / '.github', target)
                before_decoy, before_project = self.state_of(decoy), self.state_of(project)
                for extra in ((), ('--dry-run',)):
                    process = self.link(project, *extra)
                    self.assert_unchanged(decoy, before_decoy)
                    self.assert_unchanged(project, before_project)
                    self.assert_blocked(process, '.github', target)

    def test_control_github_linked_inside_the_project_without_a_manifest_is_only_a_warning(self):
        project = child(self.work / 'p', self.fresh('proj'))
        target = child(project, 'real-github')   # inside the project, no manifest behind it
        target.mkdir(parents=True)
        self.plant(project / '.github', target)
        before = self.state_of(project)
        process = self.link_ok(project)
        self.assert_unchanged(project, before)
        self.assertRegex(process.output, r'\[warn\] Missing manifest')

    def github_skills_to(self, where):
        """A project (nested, so that its ancestor holds only test data) whose `.github/skills` resolves to `where`."""
        nest = self.fresh('nest')
        project = self.make_project(parent=f'{nest}/inner')
        write(project / 'src' / 'code.txt', 'code\n')
        write(project / 'docs' / 'guide.md', 'guide\n')
        write(project / 'docs' / 'foo' / 'own.md', 'own\n')
        git(project, 'init', '-q', '-b', 'main')
        ancestor = descend(self.work, nest)
        write(ancestor / 'neighbour' / 'keep.txt', 'keep\n')
        target = {'project root': project, 'ancestor': ancestor, '.git': project / '.git', 'inside the project': project / 'docs',
                  '.github itself': project / '.github', 'a managed directory': project / '.claude'}[where]
        target.mkdir(parents=True, exist_ok=True)
        self.plant(project / '.github' / 'skills', target)
        return project, ancestor, target

    def test_github_skills_resolving_to_another_directory_blocks_the_project(self):
        for where in ('project root', 'ancestor', '.git', 'inside the project', '.github itself', 'a managed directory'):
            for extra in ((), ('--dry-run',)):
                with self.subTest(where=where, extra=extra):
                    project, ancestor, target = self.github_skills_to(where)
                    before = self.state_of(ancestor)
                    process = self.link(project, *extra)
                    self.assert_unchanged(ancestor, before)
                    self.assert_blocked(process, '.github/skills', target)

    def test_managed_directory_linked_inside_the_project_is_not_blocked(self):
        for rel in ('.claude', '.claude/hooks', '.claude/agents', '.codex', '.vscode', '.cursor/rules'):
            with self.subTest(rel=rel):
                project = self.make_project()
                target = child(project, 'real-dir')
                target.mkdir()
                self.plant(at(project, rel), target)
                self.link_ok(project)
                self.assertTrue(any(target.iterdir()), 'written through the link, inside the project')

    def test_a_project_reached_through_a_linked_path_is_not_blocked(self):
        project = self.make_project()
        alias = self.plant(child(self.work, 'alias'), project)
        self.link_ok(alias)
        self.assertTrue((project / '.github' / 'skills' / 'foo' / 'SKILL.md').is_file())


@needs_os_symlinks
class OtherCommandsBlocked(BoundaryCase):
    DIRS = ('.claude', '.github/skills', '.github/instructions', '.agents/skills', '.vscode')

    def commands(self, project):
        return {
            'add': ['add', str(project), 'bar'],
            'skills remove': ['skills', 'remove', str(project), 'foo'],
            'skills remove --no-link': ['skills', 'remove', str(project), 'foo', '--no-link'],
            'skills remove --json': ['skills', 'remove', str(project), 'foo', '--json'],
            'skills remove --no-link --json': ['skills', 'remove', str(project), 'foo', '--no-link', '--json'],
            'instructions': ['instructions', str(project)],
            'instructions --dry-run': ['instructions', str(project), '--dry-run'],
        }

    def test_commands_that_edit_the_manifest_or_instructions_work_on_a_clean_project(self):
        for label in self.commands('x'):
            with self.subTest(label):
                project = self.make_project()
                self.assert_exit(self.sk(*self.commands(project)[label]), 0)

    def test_add_skills_remove_and_instructions_are_blocked_and_leave_the_manifest(self):
        for rel in self.DIRS:
            for label in self.commands('x'):
                with self.subTest(rel=rel, command=label):
                    project, decoy, target = self.blocked_case(rel)
                    before_decoy, before_project = self.state_of(decoy), self.state_of(project)
                    process = self.sk(*self.commands(project)[label])
                    self.assert_unchanged(decoy, before_decoy)
                    self.assert_unchanged(project, before_project)
                    self.assert_exit(process, 2)
                    self.assertIn(rel, process.output)
                    self.assertIn(str(target).replace('\\', '/'), process.output)
                    if '--json' in label:
                        self.assertEqual(json.loads(process.stdout)['status'], 'BLOCKED', process.output)

    def test_commands_with_a_linked_github_directory_are_blocked(self):
        for label in self.commands('x'):
            with self.subTest(command=label):
                project, decoy, target = self.blocked_case('.github')
                before_decoy, before_project = self.state_of(decoy), self.state_of(project)
                process = self.sk(*self.commands(project)[label])
                self.assert_unchanged(decoy, before_decoy)
                self.assert_unchanged(project, before_project)
                self.assert_exit(process, 2)

    def importable(self):
        project = child(self.work / 'p', self.fresh('proj'))
        write(project / '.github' / 'copilot-instructions.md', 'own instructions\n')
        return project

    def test_import_works_on_a_clean_project(self):
        project = self.importable()
        self.assert_exit(self.sk('import', str(project)), 0)
        self.assertTrue((project / MANIFEST).is_file())

    def test_import_is_blocked_before_the_manifest_is_written(self):
        for rel in ('.claude', '.github/skills', '.github/instructions', '.vscode'):
            for extra in ((), ('--dry-run',)):
                with self.subTest(rel=rel, extra=extra):
                    project = self.importable()
                    decoy = self.decoy_dir()
                    self.plant(at(project, rel), decoy)
                    before_decoy, before_project = self.state_of(decoy), self.state_of(project)
                    process = self.sk('import', str(project), *extra)
                    self.assert_unchanged(decoy, before_decoy)
                    self.assert_unchanged(project, before_project)
                    self.assert_blocked(process, rel, decoy)

    def test_import_of_a_linked_github_directory_is_blocked(self):
        project = child(self.work / 'p', self.fresh('proj'))
        decoy = self.decoy_dir()
        write(decoy / 'copilot-instructions.md', 'outside instructions\n')
        self.plant(project / '.github', decoy)
        before_decoy, before_project = self.state_of(decoy), self.state_of(project)
        process = self.sk('import', str(project))
        self.assert_unchanged(decoy, before_decoy)
        self.assert_unchanged(project, before_project)
        self.assert_blocked(process, '.github', decoy)

    def test_pull_is_blocked_for_the_project(self):
        self.assert_exit(self.sk('pull', str(self.make_project())), 0)   # control: exit 2 below comes from the project
        project, decoy, target = self.blocked_case('.claude')
        before_decoy, before_project = self.state_of(decoy), self.state_of(project)
        process = self.sk('pull', str(project))
        self.assert_unchanged(decoy, before_decoy)
        self.assert_unchanged(project, before_project)
        self.assert_blocked(process, '.claude', target)

    def test_watch_skips_the_blocked_project_and_links_the_other_one(self):
        run = self.fresh('run')
        blocked = self.make_project(parent=run, name='a-blocked')
        other = self.make_project(parent=run, name='b-ok')
        decoy = self.decoy_dir()
        self.plant(blocked / '.github' / 'skills', decoy)
        self.write_config(self.entries, [(['**'], ['core', 'me'])], discover_paths=[str(descend(self.work, run))])
        before_decoy, before_project = self.state_of(decoy), self.state_of(blocked)
        process = subprocess.Popen([sys.executable, str(SKILLSYNC), 'watch', '--interval', '0.2'], cwd=str(self.work),
                                   encoding='utf-8', errors='replace', stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env={**os.environ, 'PYTHONUNBUFFERED': '1'})
        lines = []
        reader = threading.Thread(target=lambda: lines.extend(iter(process.stdout.readline, '')), daemon=True)
        reader.start()
        try:
            self.wait_for(lambda: any(line.startswith('Watching') for line in lines), lines)
            write(self.core / 'skills' / 'foo' / 'SKILL.md', SKILL_TEXT.format('foo') + 'changed\n')
            # the last artefact of `link` of the second project (it comes after the blocked one)
            self.wait_for(lambda: (other / '.vscode' / 'tasks.json').is_file(), lines)
            time.sleep(1.0)   # let the cycle return before the interrupt
            process.send_signal(signal.SIGINT if os.name == 'posix' else signal.SIGTERM)
            code = process.wait(timeout=60)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=30)
            reader.join(timeout=30)
            process.stdout.close()
        output = ''.join(lines).replace('\\', '/')
        self.assert_unchanged(decoy, before_decoy)
        self.assert_unchanged(blocked, before_project)
        self.assertNotIn('Traceback (most recent', output.split('KeyboardInterrupt')[0])
        self.assertIn('.github/skills', output)
        self.assertIn(str(decoy).replace('\\', '/'), output)
        if os.name == 'posix':
            self.assertEqual(code, 2, output)

    def wait_for(self, condition, lines, limit=60):
        deadline = time.monotonic() + limit
        while not condition():
            if time.monotonic() > deadline:
                self.fail('watch did not reach the expected state:\n' + ''.join(lines))
            time.sleep(0.1)


# ---------------------------------------------------------------- D1.2: targets of writes and removals

# (label, path in the project, manifest variant, files that must exist before `link`, content of an existing outside target or None when only
# a dangling link makes `link` write there)
FILE_TARGETS = (
    ('hook guard-commands', '.claude/hooks/guard-commands.py', 'base', {}, 'outside\n'),
    ('hook attribution data', '.claude/hooks/attribution-patterns.json', 'base', {}, 'outside\n'),
    ('hook check-closure', '.claude/hooks/check-closure.py', 'base', {}, 'outside\n'),
    ('hook guard-tests', '.claude/hooks/guard-tests.py', 'base', {}, 'outside\n'),
    ('hook test-tools', '.claude/hooks/test-tools.json', 'base', {}, 'outside\n'),
    ('hook secret data', '.claude/hooks/secret-files.json', 'base', {}, 'outside\n'),
    ('hook session-context', '.claude/hooks/session-context.py', 'base', {}, 'outside\n'),
    ('hook guard-generated', '.claude/hooks/guard-generated.py', 'base', {}, 'outside\n'),
    ('hook statusline', '.claude/hooks/statusline.py', 'base', {}, 'outside\n'),
    ('hook check-tests', '.claude/hooks/check-tests.py', 'stop', {}, 'outside\n'),
    ('settings.local.json', '.claude/settings.local.json', 'base', {}, '{}\n'),
    ('settings.json', '.claude/settings.json', 'stop', {}, '{}\n'),
    ('settings.local.json backup', '.claude/settings.local.json.skillsync-backup', 'base', {'.claude/settings.local.json': '{}\n'}, 'outside\n'),
    ('settings.json backup', '.claude/settings.json.skillsync-backup', 'stop', {'.claude/settings.json': '{}\n'}, 'outside\n'),
    ('root .gitignore', '.gitignore', 'base', {}, 'outside\n'),
    ('.github/.gitignore', '.github/.gitignore', 'base', {}, 'outside\n'),
    ('.claude/.gitignore', '.claude/.gitignore', 'base', {}, 'outside\n'),
    ('.cursor/rules/.gitignore', '.cursor/rules/.gitignore', 'base', {}, 'outside\n'),
    ('.codex/.gitignore', '.codex/.gitignore', 'base', {}, 'outside\n'),
    ('.agents/.gitignore', '.agents/.gitignore', 'base', {}, 'outside\n'),
    ('.mcp.json', '.mcp.json', 'base', {}, '{}\n'),
    ('tasks.json', '.vscode/tasks.json', 'base', {}, EMPTY_TASKS),
    ('tasks.json backup', '.vscode/tasks.json.skillsync-backup', 'base', {'.vscode/tasks.json': EMPTY_TASKS}, 'outside\n'),
    ('codex config', '.codex/config.toml', 'base', {}, OWN_CONFIG),
    ('codex config backup', '.codex/config.toml.skillsync-backup', 'base', {'.codex/config.toml': OWN_CONFIG}, None),
    ('AGENTS.md backup', 'AGENTS.md.skillsync-backup', 'base', {'AGENTS.md': OWN_AGENTS}, None),
    ('codex instructions', '.codex/skillsync-instructions.md', 'base', {}, None),
    ('codex role', '.codex/agents/mechanic.toml', 'base', {}, None),
    ('CLAUDE.md', 'CLAUDE.md', 'base', {}, 'outside\n'),
    ('copilot instructions', '.github/copilot-instructions.md', 'base', {}, 'outside\n'),
    ('cursor base rule', '.cursor/rules/base.mdc', 'base', {}, 'outside\n'),
    ('cursor project rule', '.cursor/rules/project.mdc', 'base', {}, 'outside\n'),
    ('state file (copy mode)', STATE, 'copy', {}, '{}\n'),
)


@needs_os_symlinks
class FileTargetRefused(BoundaryCase):
    def project_for(self, variant, seed):
        data = {'base': self.manifest(), 'stop': self.stop_manifest(), 'copy': self.manifest('copy')}[variant]
        project = self.make_project(data)
        for rel, text in seed.items():
            write(at(project, rel), text)
        return project

    def test_control_every_listed_target_is_written_by_link_on_a_clean_project(self):
        for label, rel, variant, seed, _existing in FILE_TARGETS:
            with self.subTest(label):
                project = self.project_for(variant, seed)
                self.link_ok(project)
                target = at(project, rel)
                self.assertTrue(target.is_file() and not target.is_symlink(), f'{rel} was not written: the case would prove nothing')

    def refused(self, rel, variant, seed, target):
        project = self.project_for(variant, seed)
        self.plant(at(project, rel), target)
        before = self.state_of(target)
        process = self.link(project)
        self.assert_unchanged(target, before)
        self.assert_exit(process, 1)
        self.assertIn(Path(rel).name, process.output, 'the message names the refused path')

    def test_a_file_linked_to_an_existing_file_outside_is_not_written(self):
        for label, rel, variant, seed, existing in FILE_TARGETS:
            if existing is None:
                continue
            with self.subTest(label):
                target = write(child(self.decoy_dir(), 'target'), existing)
                self.refused(rel, variant, seed, target)

    def test_a_dangling_link_to_outside_creates_nothing(self):
        for label, rel, variant, seed, _existing in FILE_TARGETS:
            with self.subTest(label):
                self.refused(rel, variant, seed, child(self.decoy_dir(), 'never-there'))

    def test_a_target_resolving_into_git_of_the_project_is_refused(self):
        cases = (
            ('.claude/settings.local.json', '.git/hooks/settings.json', None),
            ('.claude/hooks/guard-commands.py', '.git/hooks/pre-commit', '#!/bin/sh\nexit 0\n'),
            ('.gitignore', '.git/info/exclude', '# exclude\n'),
            ('.mcp.json', '.git/never-there.json', None),
            ('.vscode/tasks.json', '.git/tasks.json', EMPTY_TASKS),
            ('.github/.gitignore', '.git/config', 'keep-config'),
            ('CLAUDE.md', '.git/description', 'description\n'),
        )
        for rel, inside, content in cases:
            with self.subTest(rel=rel, target=inside):
                project = self.make_project()
                git(project, 'init', '-q', '-b', 'main')
                target = at(project, inside)
                if content is not None and content != 'keep-config':
                    write(target, content)
                before = self.state_of(target)
                self.plant(at(project, rel), target)
                process = self.link(project)
                self.assert_unchanged(target, before)
                self.assert_exit(process, 1)
                self.assertIn(Path(rel).name, process.output)

    def test_a_managed_directory_resolving_into_git_receives_no_file(self):
        project = self.make_project()
        git(project, 'init', '-q', '-b', 'main')
        hooks = project / '.git' / 'hooks'
        write(hooks / 'guard-commands.py', 'own\n')
        before = self.state_of(hooks)
        self.plant(project / '.claude' / 'hooks', hooks)
        process = self.link(project)
        self.assert_unchanged(hooks, before)
        self.assert_exit(process, 1)

    def test_dangling_manifest_is_refused_by_link_and_not_created(self):
        project = self.make_project()
        (project / MANIFEST).unlink()
        target = child(self.decoy_dir(), 'never-there.yaml')
        self.plant(project / MANIFEST, target)
        process = self.link(project)
        self.assertFalse(os.path.lexists(target))
        self.assert_exit(process, 1)
        self.assertIn('.skillsync.yaml', process.output)

    def test_dangling_manifest_is_refused_by_import_and_not_created(self):
        for extra in ((), ('--dry-run',)):
            with self.subTest(extra=extra):
                project = child(self.work / 'p', self.fresh('proj'))
                write(project / '.github' / 'copilot-instructions.md', 'own\n')
                target = child(self.decoy_dir(), 'never-there.yaml')
                self.plant(project / MANIFEST, target)
                process = self.sk('import', str(project), *extra)
                self.assertFalse(os.path.lexists(target))
                self.assert_exit(process, 1)
                self.assertIn('.skillsync.yaml', process.output)

    def test_a_manifest_linked_outside_is_not_edited(self):
        for label, argv in (('add', ['add', '{p}', 'bar']), ('skills remove', ['skills', 'remove', '{p}', 'foo', '--no-link']),
                            ('skills remove --json', ['skills', 'remove', '{p}', 'foo', '--no-link', '--json'])):
            with self.subTest(label):
                project = self.make_project()
                target = write(child(self.decoy_dir(), 'manifest.yaml'), yaml_text(self.manifest()))
                (project / MANIFEST).unlink()
                self.plant(project / MANIFEST, target)
                before = self.state_of(target)
                process = self.sk(*[item.format(p=project) for item in argv])
                self.assert_unchanged(target, before)
                self.assert_exit(process, 1)
                self.assertIn('.skillsync.yaml', process.output)

    def test_add_and_skills_remove_report_a_refused_file_of_their_link(self):
        for label, argv in (('add', ['add', '{p}', 'bar']), ('skills remove', ['skills', 'remove', '{p}', 'foo']),
                            ('skills remove --json', ['skills', 'remove', '{p}', 'foo', '--json'])):
            with self.subTest(label):
                project = self.make_project()
                target = write(child(self.decoy_dir(), 'ignore'), 'outside\n')
                self.plant(project / '.gitignore', target)
                before = self.state_of(target)
                process = self.sk(*[item.format(p=project) for item in argv])
                self.assert_unchanged(target, before)
                self.assertNotIn('Traceback', process.output)
                self.assertEqual(process.returncode, 1, process.output)
                if '--json' in label:
                    self.assertEqual(json.loads(process.stdout)['status'], 'FAIL', process.output)

    def test_instructions_and_import_refuse_a_file_linked_outside(self):
        for label, rel in (('instructions', '.github/copilot-instructions.md'), ('instructions', 'CLAUDE.md'),
                           ('import', '.github/.gitignore')):
            with self.subTest(command=label, rel=rel):
                project = self.make_project()
                if label == 'import':
                    write(project / '.github' / 'copilot-instructions.md', 'own\n')
                target = write(child(self.decoy_dir(), 'file'), 'outside\n')
                self.plant(at(project, rel), target)
                before = self.state_of(target)
                process = self.sk(label, str(project))
                self.assert_unchanged(target, before)
                self.assert_exit(process, 1)
                self.assertIn(Path(rel).name, process.output)

    def test_a_linked_output_style_keeps_its_target(self):
        project = self.make_project()
        target = write(child(self.decoy_dir(), 'style.md'), 'outside\n')
        self.plant(project / '.claude' / 'output-styles' / 'karta.md', target)
        before = self.state_of(target)
        process = self.link(project)
        self.assert_unchanged(target, before)
        self.assert_exit(process, 1)   # D1.2 (orchestrator's decision for interpretation 6): a link out of the project is a refused write
        self.assertIn('karta.md', process.output)


@needs_os_symlinks
class CopyContentBoundary(BoundaryCase):
    """Writes and removals inside a managed copy whose parts lead out of the project."""

    def copied(self):
        project = self.make_project(self.manifest('copy'))
        self.link_ok(project)
        for root in COPY_ROOTS:
            self.assertTrue(at(project, f'{root}/foo/references/ref.md').is_file(), root)
        return project

    def linked_subdirectory(self, project, root):
        decoy = child(self.decoy_dir(), 'references')
        write(decoy / 'ref.md', 'foo reference\n')   # equal to the base of the state: a naive `link` removes or overwrites it
        write(decoy / 'other.txt', 'other\n')
        sub = at(project, f'{root}/foo/references')
        (sub / 'ref.md').unlink()
        sub.rmdir()
        self.plant(sub, decoy)
        return decoy

    def change_layer(self, change):
        reference = self.core / 'skills' / 'foo' / 'references' / 'ref.md'
        if change == 'update':
            write(reference, 'foo reference, version two\n')
        elif change == 'remove':
            reference.unlink()
        else:
            write(reference.parent / 'new.md', 'new in the layer\n')

    def restore_layer(self):
        write(self.core / 'skills' / 'foo' / 'references' / 'ref.md', 'foo reference\n')
        new = self.core / 'skills' / 'foo' / 'references' / 'new.md'
        if new.is_file():
            new.unlink()

    def test_control_a_real_copy_is_updated_extended_and_pruned(self):
        for change in ('update', 'remove', 'add'):
            with self.subTest(change):
                self.restore_layer()
                project = self.copied()
                self.change_layer(change)
                self.link_ok(project)
                for root in COPY_ROOTS:
                    references = at(project, f'{root}/foo/references')
                    if change == 'update':
                        self.assertIn('version two', (references / 'ref.md').read_text())
                    elif change == 'remove':
                        self.assertFalse((references / 'ref.md').exists())
                    else:
                        self.assertTrue((references / 'new.md').is_file())

    def test_a_subdirectory_linked_outside_gets_no_write_and_no_removal(self):
        for change in ('update', 'remove', 'add'):
            for root in COPY_ROOTS:
                with self.subTest(change=change, root=root):
                    self.restore_layer()
                    project = self.copied()
                    decoy = self.linked_subdirectory(project, root)
                    before = self.state_of(decoy)
                    self.change_layer(change)
                    process = self.link(project)
                    self.assert_unchanged(decoy, before)
                    self.assert_exit(process, 1)
                    self.assertIn(f'{root}/foo/references', process.output)

    def test_dropping_a_skill_with_a_linked_subdirectory_leaves_the_outside_files(self):
        for root in COPY_ROOTS:
            with self.subTest(root=root):
                project = self.copied()
                decoy = self.linked_subdirectory(project, root)
                before = self.state_of(decoy)
                write(project / MANIFEST, yaml_text(self.manifest('copy', skills=['feature'])))
                process = self.link(project)
                self.assert_unchanged(decoy, before)
                self.assert_exit(process, 1)   # AK1: the removal of a copy whose part leads out of the project is refused
                self.assertIn(f'{root}/foo/references', process.output)
                self.assertTrue(os.path.lexists(at(project, f'{root}/foo/references')), 'the copy (and its link) stays')

    def test_a_file_of_a_copy_linked_to_an_existing_file_outside_is_not_written(self):
        for root in COPY_ROOTS:
            with self.subTest(root=root):
                self.restore_layer()
                project = self.copied()
                target = write(child(self.decoy_dir(), 'ref.md'), 'foo reference\n')
                entry = at(project, f'{root}/foo/references/ref.md')
                entry.unlink()
                self.plant(entry, target)
                before = self.state_of(target)
                self.change_layer('update')
                process = self.link(project)
                self.assert_unchanged(target, before)
                self.assert_exit(process, 1)
                self.assertIn(f'{root}/foo/references/ref.md', process.output)

    def test_a_dangling_file_of_a_copy_is_not_created_outside(self):
        for root in COPY_ROOTS:
            with self.subTest(root=root):
                self.restore_layer()
                project = self.copied()
                target = child(self.decoy_dir(), 'never-there.md')
                self.plant(at(project, f'{root}/foo/references/new.md'), target)
                self.change_layer('add')
                process = self.link(project)
                self.assertFalse(os.path.lexists(target), process.output)
                self.assert_exit(process, 1)
                self.assertIn(f'{root}/foo/references/new.md', process.output)

    def legacy_state(self):
        """A state file that `push` has to rewrite (an entry of the old form is converted)."""
        return json.dumps({'github-skill:foo': '0' * 64}) + '\n'

    def test_control_push_rewrites_the_state_of_a_copy(self):
        project = self.copied()
        write(project / STATE, self.legacy_state())
        self.assert_exit(self.sk('push', str(project)), 0)
        self.assertNotEqual((project / STATE).read_text(encoding='utf-8'), self.legacy_state())

    def test_push_does_not_write_a_state_file_linked_outside(self):
        project = self.copied()
        target = write(child(self.decoy_dir(), 'state.json'), self.legacy_state())
        (project / STATE).unlink()
        self.plant(project / STATE, target)
        before = self.state_of(target)
        process = self.sk('push', str(project))
        self.assert_unchanged(target, before)
        self.assert_exit(process, 1)
        self.assertIn('.skillsync-state.json', process.output)

    def test_a_path_of_the_state_with_dotdot_or_absolute_is_rejected(self):
        for root, prefix in (('.github/skills', 'github-skill'), ('.claude/skills', 'claude-skill'), ('.agents/skills', 'codex-skill')):
            for form in ('dotdot inside the project', 'dotdot out of the project', 'absolute'):
                with self.subTest(root=root, form=form):
                    project = self.copied()
                    text = 'must stay\n'
                    name = self.fresh('keep')
                    if form == 'dotdot inside the project':
                        victim, rel = child(project, name), f'../../../{name}'
                    elif form == 'dotdot out of the project':
                        victim, rel = child(project.parent, name), f'../../../../{name}'
                    else:
                        victim = child(self.decoy_dir(), name)
                        rel = str(victim)
                    write(victim, text)
                    self.assertTrue(self.inside_tmp(victim))
                    state = json.loads((project / STATE).read_text(encoding='utf-8'))
                    state['files'][f'{prefix}:foo/{rel}'] = {'owner': 'core', 'base': content_hash(text)}
                    write(project / STATE, json.dumps(state, indent=2) + '\n')
                    before = self.state_of(victim)
                    process = self.link(project)
                    self.assert_unchanged(victim, before)
                    self.assert_exit(process, 1)
                    self.assertIn(name, process.output)


# ---------------------------------------------------------------- D1.3: entries of the managed directories

class SkillEntries(BoundaryCase):
    def library_copy(self, project, name, eol='\n'):
        """A hand-made directory `.github/skills/<name>` with the content of the library skill."""
        directory = at(project, f'.github/skills/{name}')
        source = descend(self.core, f'skills/{name}')
        for path in sorted(source.rglob('*')):
            if path.is_file():
                target = descend(directory, path.relative_to(source).as_posix())
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(path.read_bytes().replace(b'\n', eol.encode()))
        return directory

    def test_unknown_directory_and_file_survive_prune_with_a_warning(self):
        for method in ('symlink', 'copy'):
            with self.subTest(method=method):
                project = self.make_project(self.manifest(method))
                own = write(project / '.github' / 'skills' / 'handmade' / 'SKILL.md', 'handmade\n').parent
                note = write(project / '.github' / 'skills' / 'notes.txt', 'notes\n')
                equal = self.library_copy(project, 'bar')   # equal to a library skill, but not listed in the manifest
                before = [self.state_of(item) for item in (own, note, equal)]
                for process in (self.link_ok(project), self.link_ok(project)):
                    for item, state in zip((own, note, equal), before):
                        self.assert_unchanged(item, state)
                        self.assertRegex(process.output, rf'\[(warn|conflict)\][^\n]*{item.name}', f'no warning for {item.name}')
                self.assertTrue((project / '.github' / 'skills' / 'foo' / 'SKILL.md').is_file())

    def test_dry_run_does_not_announce_the_removal_of_an_unknown_entry(self):
        project = self.make_project()
        write(project / '.github' / 'skills' / 'handmade' / 'SKILL.md', 'handmade\n')
        process = self.link_ok(project, '--dry-run')
        self.assertNotRegex(process.output, r'Would remove[^\n]*handmade')

    def test_unknown_directory_identical_with_the_listed_skill_is_taken_over(self):
        for method in ('symlink', 'copy'):
            for variant in ('identical', 'crlf', 'empty directories'):
                with self.subTest(method=method, variant=variant):
                    write(self.core / 'skills' / 'foo' / 'references' / 'ref.md', 'foo reference\n')
                    project = self.make_project(self.manifest(method))
                    directory = self.library_copy(project, 'foo', '\r\n' if variant == 'crlf' else '\n')
                    if variant == 'empty directories':
                        (directory / 'empty' / 'deeper').mkdir(parents=True)
                    process = self.link_ok(project)
                    self.assertNotIn(TAKE_AWAY, process.output.lower())
                    write(self.core / 'skills' / 'foo' / 'references' / 'ref.md', 'second version\n')
                    self.link_ok(project)
                    self.assertEqual((directory / 'references' / 'ref.md').read_text(), 'second version\n', 'taken over = managed')
        write(self.core / 'skills' / 'foo' / 'references' / 'ref.md', 'foo reference\n')

    def differing(self, project, variant):
        entry = project / '.github' / 'skills' / 'foo'
        if variant == 'plain file':
            return write(entry, 'a file where the skill goes\n')
        directory = self.library_copy(project, 'foo')
        if variant == 'changed content':
            write(directory / 'references' / 'ref.md', 'my own change\n')
        elif variant == 'extra file':
            write(directory / 'mine.md', 'mine\n')
        elif variant == 'missing file':
            (directory / 'references' / 'ref.md').unlink()
        elif variant == 'git inside':
            write(directory / '.git' / 'HEAD', 'ref: refs/heads/main\n')
        elif variant == 'nested git inside':
            write(directory / 'references' / '.git' / 'config', '[core]\n')
        else:   # a link inside, even to equal content
            outside = write(child(self.decoy_dir(), 'ref.md'), 'foo reference\n')
            if variant == 'extra link inside':
                self.plant(directory / 'extra-link.md', outside)
            else:
                (directory / 'references' / 'ref.md').unlink()
                self.plant(directory / 'references' / 'ref.md', outside)
        return directory

    def assert_kept_with_error(self, variant, method):
        project = self.make_project(self.manifest(method))
        entry = self.differing(project, variant)
        before = self.state_of(entry)
        process = self.link(project)
        self.assert_unchanged(entry, before)
        self.assert_exit(process, 1)
        self.assertIn(TAKE_AWAY, process.output.lower())
        self.assertIn('foo', process.output)
        # the rest of the project is linked
        self.assertTrue((project / '.github' / 'skills' / 'feature' / 'SKILL.md').is_file(), process.output)
        self.assertTrue((project / '.claude' / 'skills' / 'foo' / 'SKILL.md').is_file(), process.output)
        self.assertTrue((project / 'CLAUDE.md').is_file(), process.output)
        again = self.link(project)   # not adopted silently by the next run either
        self.assert_unchanged(entry, before)
        self.assert_exit(again, 1)

    def test_unknown_entry_differing_from_the_listed_skill_stays_and_fails(self):
        for variant in ('changed content', 'extra file', 'missing file', 'plain file'):
            for method in ('symlink', 'copy'):
                with self.subTest(variant=variant, method=method):
                    self.assert_kept_with_error(variant, method)

    @needs_os_symlinks
    def test_unknown_directory_with_a_link_inside_is_different(self):
        for variant in ('extra link inside', 'file replaced by a link'):
            for method in ('symlink', 'copy'):
                with self.subTest(variant=variant, method=method):
                    self.assert_kept_with_error(variant, method)

    def test_unknown_directory_with_git_inside_stays_and_fails_even_when_equal(self):
        for variant in ('git inside', 'nested git inside'):
            for method in ('symlink', 'copy'):
                with self.subTest(variant=variant, method=method):
                    self.assert_kept_with_error(variant, method)

    def test_dry_run_keeps_a_differing_entry_and_does_not_announce_its_replacement(self):
        project = self.make_project()
        entry = self.differing(project, 'changed content')
        before = self.state_of(entry)
        process = self.link(project, '--dry-run')
        self.assert_unchanged(entry, before)
        self.assertNotRegex(process.output, r'Would replace[^\n]*\.github/skills/foo')
        self.assert_exit(process, 1)

    def test_skills_remove_json_returns_the_code_of_the_entry_error(self):
        project = self.make_project(self.manifest(skills=['feature', 'foo', 'bar']))
        entry = self.differing(project, 'changed content')
        before = self.state_of(entry)
        process = self.sk('skills', 'remove', str(project), 'bar', '--json')
        self.assert_unchanged(entry, before)
        self.assertEqual(process.returncode, 1, process.output)
        self.assertEqual(json.loads(process.stdout)['status'], 'FAIL', process.output)

    def test_an_entry_error_does_not_stop_the_other_project_of_the_run(self):
        run = self.fresh('run')
        failing = self.make_project(parent=run, name='a-fails')
        other = self.make_project(parent=run, name='b-ok')
        entry = self.differing(failing, 'changed content')
        before = self.state_of(entry)
        self.write_config(self.entries, [(['**'], ['core', 'me'])], discover_paths=[str(descend(self.work, run))])
        process = self.sk('link')
        self.assert_unchanged(entry, before)
        self.assertTrue((other / '.github' / 'skills' / 'foo' / 'SKILL.md').is_file(), process.output)
        self.assert_exit(process, 1)

    def test_our_obsolete_link_or_unchanged_copy_is_removed(self):
        for method in ('symlink', 'copy'):
            with self.subTest(method=method):
                project = self.make_project(self.manifest(method, skills=['feature', 'foo', 'bar']))
                self.link_ok(project)
                layer = self.state_of(self.core / 'skills' / 'bar')
                entry = project / '.github' / 'skills' / 'bar'
                self.assertTrue(os.path.lexists(entry))
                write(project / MANIFEST, yaml_text(self.manifest(method)))
                self.link_ok(project)
                self.assertFalse(os.path.lexists(entry))
                self.assert_unchanged(self.core / 'skills' / 'bar', layer)

    def test_a_locally_changed_obsolete_copy_stays_with_a_warning(self):
        for variant in ('changed file', 'new file'):
            with self.subTest(variant):
                project = self.make_project(self.manifest('copy', skills=['feature', 'foo', 'bar']))
                self.link_ok(project)
                entry = project / '.github' / 'skills' / 'bar'
                write(entry / ('references/ref.md' if variant == 'changed file' else 'mine.md'), 'local work\n')
                before = self.state_of(entry)
                write(project / MANIFEST, yaml_text(self.manifest('copy')))
                for _run in range(2):
                    process = self.link_ok(project)
                    self.assert_unchanged(entry, before)
                    self.assertRegex(process.output, r'\[(warn|conflict)\][^\n]*bar')

    @needs_os_symlinks
    def test_any_obsolete_link_entry_goes_but_never_its_target(self):
        project = self.make_project()
        decoy = self.decoy_dir()
        file_target = write(child(self.decoy_dir(), 'file.md'), 'file\n')
        entries = [self.plant(project / '.github' / 'skills' / 'foreign-dir', decoy),
                   self.plant(project / '.github' / 'skills' / 'foreign-file', file_target),
                   self.plant(project / '.github' / 'skills' / 'foreign-dangling', child(decoy, 'never-there'))]
        before = self.state_of(decoy), self.state_of(file_target)
        self.link_ok(project)
        self.assert_unchanged(decoy, before[0])
        self.assert_unchanged(file_target, before[1])
        self.assertEqual([str(item) for item in entries if os.path.lexists(item)], [])

    @needs_os_symlinks
    def test_a_listed_skill_linked_elsewhere_is_repointed_without_touching_the_target(self):
        for method in ('symlink', 'copy'):
            with self.subTest(method=method):
                project = self.make_project(self.manifest(method))
                decoy = self.decoy_dir()
                entry = self.plant(project / '.github' / 'skills' / 'foo', decoy)
                before = self.state_of(decoy)
                self.link_ok(project)
                self.assert_unchanged(decoy, before)
                self.assertEqual((entry / 'references' / 'ref.md').read_text(), 'foo reference\n')

    @needs_os_symlinks
    def test_linked_agents_md_stays_as_today(self):
        for entrypoint in ('inline', 'agents'):
            for dangling in (False, True):
                with self.subTest(entrypoint=entrypoint, dangling=dangling):
                    project = self.make_project(self.manifest(instructions={'merge': ['_base'], 'template': 'proj', 'entrypoint': entrypoint}))
                    decoy = self.decoy_dir()
                    target = child(decoy, 'AGENTS.md')
                    if not dangling:
                        write(target, 'shared agents file\n')
                    entry = self.plant(project / 'AGENTS.md', target)
                    before = self.state_of(decoy)
                    process = self.link_ok(project)
                    self.assert_unchanged(decoy, before)
                    self.assertTrue(entry.is_symlink())
                    self.assertIn('AGENTS.md left intact', process.output)

    @needs_os_symlinks
    def test_external_skill_links_in_directories_we_do_not_own_stay(self):
        project = self.make_project()
        decoy = self.decoy_dir()
        listed = self.plant(project / '.agents' / 'skills' / 'foo', decoy)
        unlisted = self.plant(project / '.agents' / 'skills' / 'external', decoy)
        claude = self.plant(project / '.claude' / 'skills' / 'external', decoy)
        before = self.state_of(decoy)
        self.link_ok(project)
        self.assert_unchanged(decoy, before)
        for entry in (listed, unlisted, claude):
            self.assertEqual(self.state_of(entry), ('link', str(decoy)))


@needs_os_symlinks
class TrackedLinksRepaired(BoundaryCase):
    """Row `worktree_links`: links tracked by git and the files that git writes in their place are ours."""

    def tracked(self):
        project = self.make_project(self.manifest(skills=['feature', 'foo', 'bar']))
        git(project, 'init', '-q', '-b', 'main')
        git(project, 'config', 'user.email', 'dev@example.test')
        git(project, 'config', 'user.name', 'Dev')
        self.link_ok(project)
        git(project, 'add', '-f', MANIFEST, '.github/skills/foo', '.github/skills/bar')
        commit(project, 'tracked skill links')
        return project

    def test_a_tracked_link_that_points_elsewhere_is_repaired(self):
        project = self.tracked()
        entry = project / '.github' / 'skills' / 'foo'
        decoy = self.decoy_dir()
        entry.unlink()
        self.plant(entry, decoy)
        before = self.state_of(decoy)
        self.link_ok(project)
        self.assert_unchanged(decoy, before)
        self.assertEqual(os.path.realpath(entry), os.path.realpath(self.core / 'skills' / 'foo'))

    def test_files_written_by_git_in_place_of_links_are_replaced_or_removed(self):
        project = self.tracked()
        worktree = child(self.work, self.fresh('wt'))
        git(project, '-c', 'core.symlinks=false', 'worktree', 'add', '-q', '-b', 'work', str(worktree))
        listed, obsolete = worktree / '.github' / 'skills' / 'foo', worktree / '.github' / 'skills' / 'bar'
        for entry in (listed, obsolete):
            self.assertTrue(entry.is_file() and not entry.is_symlink(), f'fixture: git wrote {entry.name} as a file')
        write(worktree / MANIFEST, yaml_text(self.manifest()))
        self.link_ok(worktree)
        self.assertTrue(listed.is_dir(), 'the listed one is replaced by the skill')
        self.assertFalse(os.path.lexists(obsolete), 'the obsolete one is ours: removed')


# ---------------------------------------------------------------- review 1: reparse points, a directory as a copy target, the guard entry

class ReparsePoints(BoundaryCase):
    """`boundary.is_link` on Windows: only a name-surrogate reparse point (symlink, junction) is a link; other reparse points (OneDrive CLOUD_*,
    dedup, ProjFS) are the user's files. The attributes are planted with a substituted `os.lstat`, so the case runs on every system."""
    REPARSE = 0x400
    TAGS = {'cloud': (0x9000001A, False), 'mount point': (0xA0000003, True), 'symlink': (0xA000000C, True), 'dedup': (0x80000013, False)}

    def fake_lstat(self, paths, tag):
        real = os.lstat
        wanted = {os.path.normcase(os.path.abspath(path)) for path in paths}

        def lstat(path, *args, **kwargs):
            info = real(path, *args, **kwargs)
            if os.path.normcase(os.path.abspath(os.fspath(path))) not in wanted:
                return info
            fields = {name: getattr(info, name) for name in dir(info) if name.startswith('st_')}
            fields.update(st_file_attributes=self.REPARSE, st_reparse_tag=tag)
            return mock.Mock(spec=[*fields], **fields)
        return mock.patch('os.lstat', lstat)

    def test_only_a_name_surrogate_reparse_point_is_a_link(self):
        from skillsync_workflow import boundary
        directory = child(self.work, 'plain-dir')
        directory.mkdir()
        file = write(child(self.work, 'plain.txt'), 'x\n')
        for label, (tag, expected) in self.TAGS.items():
            for path in (directory, file):
                with self.subTest(tag=label, path=path.name), self.fake_lstat([path], tag):
                    self.assertIs(boundary.is_link(path), expected)
        self.assertFalse(boundary.is_link(directory))   # without the attribute: a plain directory

    def test_prune_of_github_skills_keeps_a_cloud_entry(self):
        from skillsync_workflow import boundary, cli
        project = self.make_project()
        skills = project / '.github' / 'skills'
        cloud_dir = write(skills / 'handmade' / 'SKILL.md', 'mine\n').parent
        cloud_file = write(skills / 'notes.txt', 'mine\n')
        before = [self.state_of(item) for item in (cloud_dir, cloud_file)]
        with self.fake_lstat([cloud_dir, cloud_file], self.TAGS['cloud'][0]), boundary.project(project) as ctx:
            cli.prune_managed(skills, 'github-skill', {'foo'}, [], {}, owned=True)
        for item, state in zip((cloud_dir, cloud_file), before):
            self.assert_unchanged(item, state)
        self.assertFalse(ctx.failed)


@needs_os_symlinks
class CopyIntoDirectory(BoundaryCase):
    def test_copy_file_to_a_directory_never_writes_through_a_link_inside_it(self):
        from skillsync_workflow import boundary
        project = self.make_project()
        source = write(child(self.work, 'guard-commands.py'), 'new\n')
        decoy = self.decoy_dir()
        outside = write(child(decoy, 'outside.py'), 'outside\n')
        directory = project / '.claude' / 'hooks' / 'guard-commands.py'   # a directory where the file goes
        directory.mkdir(parents=True)
        self.plant(directory / 'guard-commands.py', outside)              # copy2 would write dest/<name>, through this link
        before = self.state_of(outside)
        with boundary.project(project) as ctx:
            boundary.copy_file(source, directory)
        self.assert_unchanged(outside, before)
        self.assertTrue(ctx.failed)


@needs_os_symlinks
class GuardEntryAfterARefusal(BoundaryCase):
    def test_a_refused_data_file_of_the_guard_keeps_its_settings_entry(self):
        for rel in ('.claude/hooks/attribution-patterns.json', '.claude/hooks/test-tools.json', '.claude/hooks/secret-files.json'):
            with self.subTest(rel=rel):
                project = self.make_project()
                target = write(child(self.decoy_dir(), 'data.json'), '{}\n')
                self.plant(at(project, rel), target)
                before = self.state_of(target)
                process = self.link(project)
                self.assert_unchanged(target, before)
                self.assert_exit(process, 1)
                settings = json.loads((project / '.claude' / 'settings.local.json').read_text(encoding='utf-8'))
                commands = [hook.get('command', '') for group in settings.get('hooks', {}).get('PreToolUse', []) for hook in group.get('hooks', [])]
                self.assertTrue(any('guard-commands.py' in command for command in commands), commands)


# ---------------------------------------------------------------- Windows junctions

@unittest.skipUnless(os.name == 'nt', 'windows-only: mklink /J needs a real Windows file system')
class WindowsJunctionTest(BoundaryCase):
    def junction(self, link, target):
        link, target = Path(link), Path(target)
        self.assertTrue(self.inside_tmp(link.parent) and self.inside_tmp(target), f'unsafe junction: {link} -> {target}')
        link.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(['cmd', '/c', 'mklink', '/J', str(link), str(target)], check=True, capture_output=True)
        return link

    def test_a_managed_directory_that_is_a_junction_out_of_the_project_blocks_it(self):
        for rel in ('.github/skills', '.claude', '.claude/hooks', '.agents/skills'):
            with self.subTest(rel=rel):
                project = self.make_project(self.manifest('copy'))
                decoy = self.decoy_dir()
                self.junction(at(project, rel), decoy)
                before_decoy, before_project = self.state_of(decoy / 'victim'), self.state_of(project / MANIFEST)
                process = self.link(project)
                self.assert_unchanged(decoy / 'victim', before_decoy)
                self.assert_unchanged(project / MANIFEST, before_project)
                self.assertFalse((project / 'CLAUDE.md').exists())
                self.assert_blocked(process, rel, decoy.name)

    def test_an_obsolete_junction_entry_goes_without_its_target(self):
        project = self.make_project(self.manifest('copy'))
        decoy = self.decoy_dir()
        entry = self.junction(project / '.github' / 'skills' / 'foreign', decoy)
        before = self.state_of(decoy)
        self.link_ok(project)
        self.assert_unchanged(decoy, before)
        self.assertFalse(os.path.lexists(entry))

    def test_a_junction_inside_a_copy_gets_no_write_and_no_removal(self):
        project = self.make_project(self.manifest('copy'))
        self.link_ok(project)
        decoy = child(self.decoy_dir(), 'references')
        write(decoy / 'ref.md', 'foo reference\n')
        sub = project / '.github' / 'skills' / 'foo' / 'references'
        (sub / 'ref.md').unlink()
        sub.rmdir()
        self.junction(sub, decoy)
        before = self.state_of(decoy)
        write(self.core / 'skills' / 'foo' / 'references' / 'ref.md', 'version two\n')
        process = self.link(project)
        self.assert_unchanged(decoy, before)
        self.assert_exit(process, 1)


if __name__ == '__main__':
    unittest.main()
