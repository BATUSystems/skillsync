"""State of a generated file in git and the layer set of a file (CORE-2400-LANG, F4a; spec Z4, Q3 A, L2 A, K9, K16, R7, W9).

Three groups:
- `filestate` (neutral module, no import from `cli`): tracked / untracked / ignored / outside / unknown on real git repositories, one `ls-files -z`
  and one `check-ignore --stdin -z` per project, the `.gitignore` entries a command is about to write (`planned`), a git that fails, does not
  answer or refuses ("dubious ownership") means UNKNOWN = "to git", a directory outside git means LOCAL, `LC_ALL=C` whatever the locale;
- `layers.file_layerset`: the set of a file "to git" shaped by the manifest key (`pl` takes out every translation layer in another language,
  `en` adds `core-en` with the checks of the attachment, no key leaves the set of the rule);
- `layers.layerset_from_ids`: the set rebuilt from ids (for `push` and adoption, F4c).
Every negative assertion has a positive control in the same test.
"""
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_skillsync_attached_translation as attached  # noqa: E402
from layers_helpers import IsolatedTestCase, git, make_layer, generator_version, require_os_symlinks, write, commit  # noqa: E402
from skillsync_workflow import filestate, layers  # noqa: E402
from tmp_paths import child, descend  # noqa: E402


class FileStateGitTest(IsolatedTestCase):
    def repo(self, name='r'):
        return self.make_repo(name)

    def committed(self, repo, files, ignore=None):
        for rel, text in files.items():
            write(descend(repo, rel), text)
        if ignore is not None:
            write(repo / '.gitignore', ignore)
        git(repo, 'add', '-f', '-A')   # -f: a file the `.gitignore` of the same commit lists is tracked anyway
        commit(repo, 'seed')

    def test_the_four_states_on_a_real_repository(self):
        repo = self.repo()
        self.committed(repo, {'tracked.md': 'a\n', 'ignored.md': 'b\n'}, ignore='ignored.md\n')
        git(repo, 'rm', '-q', '--cached', 'ignored.md')   # ignored.md exists, is not tracked and is ignored
        write(repo / 'untracked.md', 'c\n')
        state = filestate.ProjectFileState(repo)
        state.prepare(['tracked.md', 'ignored.md', 'untracked.md', 'absent.md'])
        self.assertEqual(state.state('tracked.md'), filestate.TRACKED)
        self.assertEqual(state.state('ignored.md'), filestate.IGNORED)
        self.assertEqual(state.state('untracked.md'), filestate.UNTRACKED)
        self.assertEqual(state.state('absent.md'), filestate.UNTRACKED)   # a file that is about to be written is judged like an existing one
        self.assertEqual([state.to_git(rel) for rel in ('tracked.md', 'ignored.md', 'untracked.md', 'absent.md')], [True, False, True, True])

    def test_a_tracked_file_wins_over_an_ignore_entry(self):
        repo = self.repo()
        self.committed(repo, {'kept.md': 'a\n'}, ignore='kept.md\n')   # `.gitignore` lists it, but it is tracked
        state = filestate.ProjectFileState(repo, planned=[('', 'kept.md')])
        self.assertEqual(state.state('kept.md'), filestate.TRACKED)
        self.assertTrue(state.to_git('kept.md'))

    def test_outside_git_is_local_and_a_repository_is_not_confused_with_it(self):
        outside = child(self.work, 'plain')
        outside.mkdir()
        write(outside / 'a.md', 'a\n')
        with mock.patch.dict(os.environ, {'GIT_CEILING_DIRECTORIES': str(self.work)}):
            state = filestate.ProjectFileState(outside)
            self.assertEqual(state.state('a.md'), filestate.OUTSIDE)
            self.assertFalse(state.to_git('a.md'))
            repo = self.repo('inside')   # control: the same question in a repository does not say "outside"
            write(repo / 'a.md', 'a\n')
            self.assertNotEqual(filestate.ProjectFileState(repo).state('a.md'), filestate.OUTSIDE)

    def test_the_locale_does_not_change_the_answer_for_a_directory_outside_git(self):
        outside = child(self.work, 'plain-locale')
        outside.mkdir()
        with mock.patch.dict(os.environ, {'GIT_CEILING_DIRECTORIES': str(self.work), 'LC_ALL': 'pl_PL.UTF-8', 'LANG': 'pl_PL.UTF-8',
                                           'LANGUAGE': 'pl'}):
            self.assertEqual(filestate.ProjectFileState(outside).state('a.md'), filestate.OUTSIDE)

    def test_git_runs_with_lc_all_c(self):
        seen = []

        def fake(command, **kwargs):
            seen.append(kwargs.get('env', {}).get('LC_ALL'))
            return subprocess.CompletedProcess(command, 0, b'', b'')

        with mock.patch.object(filestate.subprocess, 'run', fake), mock.patch.dict(os.environ, {'LC_ALL': 'pl_PL.UTF-8'}):
            self.assertEqual(filestate.run_git(self.work, ['ls-files']), (0, b'', ''))
        self.assertEqual(seen, ['C'])

    def test_paths_are_literal_not_globs_and_may_have_spaces_and_non_ascii(self):
        repo = self.repo()
        self.committed(repo, {'x[1].md': 'a\n', 'dir with space/ąę.md': 'b\n'})
        write(repo / 'x1.md', 'c\n')
        state = filestate.ProjectFileState(repo)
        state.prepare(['x[1].md', 'x1.md', 'dir with space/ąę.md'])
        self.assertEqual(state.state('x[1].md'), filestate.TRACKED)
        self.assertEqual(state.state('x1.md'), filestate.UNTRACKED)   # control: the glob `x[1].md` must not match x1.md
        self.assertEqual(state.state('dir with space/ąę.md'), filestate.TRACKED)

    def test_planned_entries_count_as_already_written(self):
        repo = self.repo()
        write(repo / '.github' / 'copilot-instructions.md', 'a\n')
        write(repo / 'CLAUDE.md', 'b\n')
        write(repo / '.cursor' / 'rules' / 'base.mdc', 'c\n')
        control = filestate.ProjectFileState(repo)
        self.assertEqual([control.state(rel) for rel in ('.github/copilot-instructions.md', 'CLAUDE.md', '.cursor/rules/base.mdc')],
                         [filestate.UNTRACKED] * 3)
        planned = [('.github', 'copilot-instructions.md'), ('', 'CLAUDE.md'), ('.cursor/rules', '*.mdc')]
        state = filestate.ProjectFileState(repo, planned=planned)
        state.prepare(['.github/copilot-instructions.md', 'CLAUDE.md', '.cursor/rules/base.mdc', 'README.md'])
        self.assertEqual([state.state(rel) for rel in ('.github/copilot-instructions.md', 'CLAUDE.md', '.cursor/rules/base.mdc')],
                         [filestate.IGNORED] * 3)
        self.assertEqual(state.state('README.md'), filestate.UNTRACKED)   # control: nothing planned for it
        # the same state as after the entries are really written (W9): the first run gives the answer of the second
        write(repo / '.github' / '.gitignore', 'copilot-instructions.md\n')
        write(repo / '.gitignore', 'CLAUDE.md\n')
        write(repo / '.cursor' / 'rules' / '.gitignore', '*.mdc\n')
        after = filestate.ProjectFileState(repo)
        after.prepare(['.github/copilot-instructions.md', 'CLAUDE.md', '.cursor/rules/base.mdc'])
        self.assertEqual([after.state(rel) for rel in ('.github/copilot-instructions.md', 'CLAUDE.md', '.cursor/rules/base.mdc')],
                         [filestate.IGNORED] * 3)

    def test_planned_entries_obey_the_directory_of_their_gitignore(self):
        repo = self.repo()
        write(repo / 'copilot-instructions.md', 'a\n')
        write(repo / '.github' / 'copilot-instructions.md', 'b\n')
        state = filestate.ProjectFileState(repo, planned=[('.github', 'copilot-instructions.md')])
        state.prepare(['copilot-instructions.md', '.github/copilot-instructions.md'])
        self.assertEqual(state.state('.github/copilot-instructions.md'), filestate.IGNORED)
        self.assertEqual(state.state('copilot-instructions.md'), filestate.UNTRACKED)   # another directory: the entry does not reach it

    def test_one_ls_files_and_one_check_ignore_per_project(self):
        calls = []

        def fake(project_dir, args, data=None, timeout=None):
            calls.append((args[0], data))
            return (0, b'tracked.md\0', '') if args[0] == 'ls-files' else (1, b'', '')

        state = filestate.ProjectFileState(self.work, run=fake)
        rels = ['tracked.md', 'a.md', 'b.md', 'c.md']
        state.prepare(rels)
        state.prepare(rels)   # nothing new to ask
        self.assertEqual([state.state(rel) for rel in rels], [filestate.TRACKED, *[filestate.UNTRACKED] * 3])
        self.assertEqual([item[0] for item in calls], ['ls-files', 'check-ignore'])
        self.assertEqual(calls[1][1], b'a.md\0b.md\0c.md\0')   # only what is not tracked and not planned is asked; NUL separated
        state.state('d.md')   # control: a path nobody prepared costs one more question, and only that one
        self.assertEqual([item[0] for item in calls][2:], ['ls-files', 'check-ignore'])

    def test_nothing_to_check_ignore_when_everything_is_tracked_or_planned(self):
        calls = []

        def fake(project_dir, args, data=None, timeout=None):
            calls.append(args[0])
            return 0, b'tracked.md\0', ''

        state = filestate.ProjectFileState(self.work, planned=[('', 'p.md')], run=fake)
        state.prepare(['tracked.md', 'p.md'])
        self.assertEqual(calls, ['ls-files'])
        self.assertEqual([state.state('tracked.md'), state.state('p.md')], [filestate.TRACKED, filestate.IGNORED])


class FileStateBehindLinkTest(IsolatedTestCase):
    """`git check-ignore` refuses the whole batch for one path "beyond a symbolic link": such a path is judged by the link, the others normally."""

    BEHIND = ['.claude/skills/a', '.claude/skills/b/SKILL.md']

    def linked_repo(self, name, ignore):
        require_os_symlinks(self)
        repo = self.make_repo(name)
        outside = child(self.work, name + '-target')
        outside.mkdir()
        (repo / '.claude').mkdir()
        os.symlink(outside, repo / '.claude' / 'skills', target_is_directory=True)
        write(repo / 'CLAUDE.md', 'a\n')
        write(repo / 'plain.md', 'b\n')
        write(repo / '.gitignore', ignore)
        return repo

    def states(self, repo, **kwargs):
        rels = ['CLAUDE.md', 'plain.md', *self.BEHIND]
        state = filestate.ProjectFileState(repo, **kwargs)
        state.prepare(rels)
        return [state.state(rel) for rel in rels]

    def test_a_path_behind_a_linked_directory_does_not_spoil_the_other_paths(self):
        repo = self.linked_repo('r1', 'CLAUDE.md\n')
        self.assertEqual(self.states(repo), [filestate.IGNORED, filestate.UNTRACKED, filestate.UNTRACKED, filestate.UNTRACKED])

    def test_a_path_behind_an_ignored_link_is_ignored(self):
        repo = self.linked_repo('r2', 'CLAUDE.md\n.claude/skills\n')
        self.assertEqual(self.states(repo), [filestate.IGNORED, filestate.UNTRACKED, filestate.IGNORED, filestate.IGNORED])

    def test_a_path_behind_a_tracked_link_goes_to_git_but_is_not_called_tracked(self):
        repo = self.linked_repo('r3', 'CLAUDE.md\n')
        git(repo, 'add', '.claude/skills')
        self.assertEqual(self.states(repo), [filestate.IGNORED, filestate.UNTRACKED, filestate.UNTRACKED, filestate.UNTRACKED])

    def test_a_planned_entry_applies_to_the_link_as_git_would_apply_it(self):
        repo = self.linked_repo('r4', 'CLAUDE.md\n')
        directory_only = self.states(repo, planned=[('.claude', 'skills/')])   # `dir/` does not ignore a symlink
        self.assertEqual(directory_only[2:], [filestate.UNTRACKED] * 2)
        by_name = self.states(repo, planned=[('.claude', 'skills')])
        self.assertEqual(by_name[2:], [filestate.IGNORED] * 2)

    def test_a_refused_batch_is_asked_path_by_path(self):
        asked = []

        def fake(project_dir, args, data=None, timeout=None):
            if args[0] == 'ls-files':
                return 0, b'', ''
            paths = [item for item in data.split(b'\0') if item]
            asked.append(paths)
            if b'bad' in paths:
                return 128, b'', 'fatal: pathspec is in a submodule'
            return (0, data, '') if paths == [b'ignored'] else (1, b'', '')

        state = filestate.ProjectFileState(self.work, run=fake)
        state.prepare(['ignored', 'bad', 'plain'])
        self.assertEqual([state.state(rel) for rel in ('ignored', 'bad', 'plain')], [filestate.IGNORED, filestate.UNKNOWN, filestate.UNTRACKED])
        self.assertEqual(asked[1:], [[b'ignored'], [b'bad'], [b'plain']])


    def test_the_first_single_question_without_an_answer_ends_the_loop(self):
        asked = []

        def fake(project_dir, args, data=None, timeout=None):
            if args[0] == 'ls-files':
                return 0, b'', ''
            paths = [item for item in data.split(b'\0') if item]
            asked.append(paths)
            if len(paths) > 1:
                return 128, b'', 'fatal: pathspec is in a submodule'
            return None if paths == [b'slow'] else (1, b'', '')   # None: what `run_git` says after a time limit

        state = filestate.ProjectFileState(self.work, run=fake)
        rels = ['plain', 'slow', 'later', 'last']
        state.prepare(rels)
        self.assertEqual([state.state(rel) for rel in rels], [filestate.UNTRACKED, *[filestate.UNKNOWN] * 3])
        self.assertEqual(asked[1:], [[b'plain'], [b'slow']])


class FileStateGitEnvironmentTest(IsolatedTestCase):
    def test_the_variables_of_a_git_hook_do_not_move_the_question_to_another_repository(self):
        repo, other = self.make_repo('asked'), self.make_repo('hooked')
        write(repo / 'a.md', 'a\n')
        git(repo, 'add', 'a.md')
        write(other / '.gitignore', 'a.md\n')
        hook = {'GIT_DIR': str(other / '.git'), 'GIT_WORK_TREE': str(other), 'GIT_INDEX_FILE': str(other / '.git' / 'index')}
        with mock.patch.dict(os.environ, hook):
            self.assertEqual(filestate.ProjectFileState(repo).state('a.md'), filestate.TRACKED)


    def test_the_pathspec_variables_do_not_change_the_meaning_of_the_literal_paths(self):
        repo = self.make_repo('pathspecs')
        write(repo / 'a.md', 'a\n')
        git(repo, 'add', 'a.md')
        for name in ('GIT_LITERAL_PATHSPECS', 'GIT_GLOB_PATHSPECS', 'GIT_NOGLOB_PATHSPECS', 'GIT_ICASE_PATHSPECS'):
            with self.subTest(name=name), mock.patch.dict(os.environ, {name: '1'}):
                state = filestate.ProjectFileState(repo)
                state.prepare(['a.md', 'A.md'])
                self.assertEqual([state.state('a.md'), state.state('A.md')], [filestate.TRACKED, filestate.UNTRACKED])


class FileStateFailureTest(unittest.TestCase):
    """A git that does not tell is "unknown": the safe side is the manifest ("to git"), never "local" (K9c)."""

    RELS = ['a.md', 'b.md']

    def states(self, answer, **kwargs):
        def fake(project_dir, args, data=None, timeout=None):
            result = answer(args) if callable(answer) else answer
            return result

        state = filestate.ProjectFileState(Path('/nonexistent-project'), run=fake, **kwargs)
        state.prepare(self.RELS)
        return [state.state(rel) for rel in self.RELS], state

    def test_a_git_that_cannot_be_run_or_does_not_answer_in_time_is_unknown(self):
        got, state = self.states(None)
        self.assertEqual(got, [filestate.UNKNOWN] * 2)
        self.assertTrue(all(state.to_git(rel) for rel in self.RELS))

    def test_run_git_turns_a_timeout_and_a_missing_git_into_none(self):
        for error in (subprocess.TimeoutExpired('git', 1), FileNotFoundError('git'), PermissionError('git')):
            with self.subTest(error=type(error).__name__):
                with mock.patch.object(filestate.subprocess, 'run', side_effect=error):
                    self.assertIsNone(filestate.run_git(Path('/x'), ['ls-files']))
        ok = subprocess.CompletedProcess(['git'], 0, b'x\0', b'')   # control: a normal answer is not None
        with mock.patch.object(filestate.subprocess, 'run', return_value=ok):
            self.assertEqual(filestate.run_git(Path('/x'), ['ls-files']), (0, b'x\0', ''))

    def test_dubious_ownership_and_other_errors_are_unknown_not_outside(self):
        for text in ('fatal: detected dubious ownership in repository at /x', 'fatal: index file corrupt', 'fatal: unable to read tree',
                     'error: bad signature 0x00000000'):
            with self.subTest(stderr=text):
                got, _ = self.states((128, b'', text))
                self.assertEqual(got, [filestate.UNKNOWN] * 2)

    def test_only_a_plain_not_a_repository_is_outside_git(self):
        got, state = self.states((128, b'', 'fatal: not a git repository (or any of the parent directories): .git'))
        self.assertEqual(got, [filestate.OUTSIDE] * 2)
        self.assertFalse(any(state.to_git(rel) for rel in self.RELS))

    def test_a_failing_check_ignore_makes_only_the_unasked_files_unknown(self):
        def answer(args):
            return (0, b'a.md\0', '') if args[0] == 'ls-files' else (128, b'', 'fatal: bad pattern')

        got, _ = self.states(answer)
        self.assertEqual(got, [filestate.TRACKED, filestate.UNKNOWN])   # a tracked file needs no check-ignore

    def test_check_ignore_none_is_unknown_and_status_1_is_untracked(self):
        def timeout(args):
            return (0, b'', '') if args[0] == 'ls-files' else None

        self.assertEqual(self.states(timeout)[0], [filestate.UNKNOWN] * 2)
        control = self.states(lambda args: (0, b'', '') if args[0] == 'ls-files' else (1, b'', ''))[0]   # status 1 = nothing ignored
        self.assertEqual(control, [filestate.UNTRACKED] * 2)

    def test_check_ignore_reports_only_the_ignored_ones(self):
        got, _ = self.states(lambda args: (0, b'', '') if args[0] == 'ls-files' else (0, b'b.md\0', ''))
        self.assertEqual(got, [filestate.UNTRACKED, filestate.IGNORED])

    def test_states_partition_into_to_git_and_local(self):
        self.assertEqual(filestate.TO_GIT, {filestate.TRACKED, filestate.UNTRACKED, filestate.UNKNOWN})
        self.assertEqual(filestate.LOCAL, {filestate.IGNORED, filestate.OUTSIDE})
        self.assertFalse(filestate.TO_GIT & filestate.LOCAL)

    def test_the_module_does_not_import_from_cli(self):
        source = Path(filestate.__file__).read_text(encoding='utf-8')
        self.assertNotIn('import cli', source)
        self.assertNotIn('from .cli', source)
        self.assertNotIn('from skillsync_workflow.cli', source)


class EntryMatchesTest(unittest.TestCase):
    """Planned `.gitignore` lines in the shapes the generator writes."""

    CASES = [
        ('.github', 'copilot-instructions.md', '.github/copilot-instructions.md', True),
        ('.github', 'copilot-instructions.md', 'copilot-instructions.md', False),
        ('.github', 'copilot-instructions.md', '.github/sub/copilot-instructions.md', True),     # an unanchored name matches at any depth below
        ('.github', 'skills/', '.github/skills/feature/SKILL.md', True),
        ('.github', 'skills/', '.github/skills', False),                                       # `dir/` is a directory: the path of a file called so is not
        ('', 'CLAUDE.md', 'CLAUDE.md', True),
        ('', 'CLAUDE.md', 'docs/CLAUDE.md', True),
        ('', '/CLAUDE.md', 'docs/CLAUDE.md', False),
        ('.cursor/rules', '*.mdc', '.cursor/rules/base.mdc', True),
        ('.cursor/rules', '*.mdc', '.cursor/rules/base.md', False),
        ('.cursor/rules', '*.mdc', '.cursor/base.mdc', False),
        ('.codex', 'config.toml', '.codex/config.toml', True),
        ('.codex', 'skillsync-instructions.md', '.codex/skillsync-instructions.md', True),
        ('.codex', 'skillsync-instructions.md', '.codex/agents/skillsync-instructions.md', True),
        ('', 'a/b.md', 'a/b.md', True),
        ('', 'a/b.md', 'x/a/b.md', False),                                                      # an entry with a slash is anchored
        ('', '# comment', '# comment', False),
        ('', '!CLAUDE.md', 'CLAUDE.md', False),                                                 # no negation
        ('', '', 'CLAUDE.md', False),
        ('', 'CLAUDE.m?', 'CLAUDE.md', True),
        ('', 'CLAUDE.md', 'CLAUDE.mdx', False),
    ]

    def test_table(self):
        for directory, entry, rel, expected in self.CASES:
            with self.subTest(directory=directory, entry=entry, rel=rel):
                self.assertEqual(filestate.entry_matches(directory, entry, rel), expected)


class FileLayerSetTest(attached.AttachedCase):
    """`layers.file_layerset(layerset, language)`: the set of a file "to git" for the manifest key (Z4, Q3 A, L2 A, O3 A, R7)."""

    def rule_with_core_en(self, **extra):
        self.checkout()
        self.configure(language=extra.pop('language', None), layers_extra=[('core-en', 'org', self.base, {'subdir': 'layers/core-en', 'translation': True})],
                       **extra)

    def foreign_translation(self, language='de', translation=True):
        """A translation layer of the core in another language, listed in the rule."""
        path = self.layer_dir('core-de', 'org', {'skills/feature/SKILL.md': attached.EN_SKILL},
                              extra_meta={'translation_of': 'core', 'language': language})
        return ('core-de', 'org', path, {'translation': translation})

    def ids(self, layerset):
        return [layer.id for layer in layerset.layers]

    def test_pl_takes_out_the_explicit_core_en_and_leaves_the_rest(self):
        self.rule_with_core_en()
        layerset = self.resolve()
        self.assertEqual(self.ids(layerset), ['core', 'core-en'])
        got, findings = layers.file_layerset(layerset, 'pl')
        self.assertEqual((self.ids(got), findings), (['core'], []))
        self.assertIs(got.layers[0], layerset.layers[0])   # the same objects, not copies
        self.assertEqual(self.ids(layerset), ['core', 'core-en'])   # the input set is not changed
        self.assertEqual(self.ids(layers.file_layerset(layerset, None)[0]), ['core', 'core-en'])   # control: without a key the rule stays

    def test_pl_takes_out_every_translation_in_another_language_not_only_core_en(self):
        """R7: the subtraction is by `is_translation` and a declared `language` other than `pl`."""
        self.checkout()
        self.configure(language=None, layers_extra=[self.foreign_translation('de')])
        layerset = self.resolve()
        self.assertEqual(self.ids(layerset), ['core', 'core-de'])
        self.assertTrue(layerset.layers[1].is_translation and layerset.layers[1].language == 'de')   # control: it is a translation in `de`
        self.assertEqual(self.ids(layers.file_layerset(layerset, 'pl')[0]), ['core'])

    def test_pl_keeps_a_layer_that_is_not_a_translation_or_is_one_in_pl(self):
        self.checkout()
        plain = self.layer_dir('extra', 'org', {'skills/other/SKILL.md': attached.PL_SKILL})
        self.configure(language=None, layers_extra=[('extra', 'org', plain), self.foreign_translation('de', translation=False)])
        layerset = self.resolve()
        self.assertEqual(self.ids(layerset), ['core', 'extra', 'core-de'])
        self.assertFalse(layerset.layers[2].is_translation)   # `translation: true` was not granted by the machine config
        self.assertEqual(self.ids(layers.file_layerset(layerset, 'pl')[0]), ['core', 'extra', 'core-de'])
        pl_translation = self.layer_dir('core-pl', 'org', {'skills/feature/SKILL.md': attached.PL_SKILL},
                                        extra_meta={'translation_of': 'core', 'language': 'pl'})
        self.configure(language=None, layers_extra=[('core-pl', 'org', pl_translation, {'translation': True})])
        got = self.resolve('p2')
        self.assertTrue(got.layers[1].is_translation)
        self.assertEqual(self.ids(layers.file_layerset(got, 'pl')[0]), ['core', 'core-pl'])   # a translation INTO pl is not subtracted by `pl`

    def test_pl_without_a_translation_in_the_set_returns_the_very_same_set(self):
        self.checkout()
        self.configure(language=None)
        layerset = self.resolve()
        got, findings = layers.file_layerset(layerset, 'pl')
        self.assertIs(got, layerset)
        self.assertEqual(findings, [])

    def test_pl_drops_the_layer_attached_from_the_machine_key(self):
        self.checkout()
        self.configure(language='en')
        layerset = self.resolve()
        self.assertEqual(self.ids(layerset), ['core', 'core-en'])
        self.assertTrue(layerset.layers[1].attached)   # control: the machine set has it
        self.assertEqual(self.ids(layers.file_layerset(layerset, 'pl')[0]), ['core'])
        self.assertEqual(self.ids(layers.file_layerset(layerset, None)[0]), ['core'])   # no key: the rule, never the machine's attachment

    def test_no_key_leaves_the_rule_with_a_manual_translation_whatever_the_machine_says(self):
        for machine in (None, 'pl', 'en'):
            with self.subTest(machine=machine):
                self.rule_with_core_en(language=machine)
                got = layers.file_layerset(self.resolve(f'n-{machine}'), None)[0]
                self.assertEqual(self.ids(got), ['core', 'core-en'])
                self.assertFalse(got.layers[1].attached)   # the configured layer, not an attached copy

    def test_en_attaches_core_en_from_the_checkout_with_the_checks_of_the_attachment(self):
        self.checkout()
        self.configure(language='pl')
        layerset = self.resolve()
        self.assertEqual(self.ids(layerset), ['core'])
        got, findings = layers.file_layerset(layerset, 'en')
        self.assertEqual((self.ids(got), findings), (['core', 'core-en'], []))
        self.assertTrue(got.layers[1].attached and not got.layers[1].writable)
        self.assertEqual(self.ids(layerset), ['core'])   # the input set is not changed

    def test_en_reuses_the_layer_the_machine_key_attached_and_the_one_of_the_rule(self):
        self.checkout()
        self.configure(language='en')
        layerset = self.resolve()
        got, findings = layers.file_layerset(layerset, 'en')
        self.assertEqual((self.ids(got), findings), (['core', 'core-en'], []))
        self.assertIs(got, layerset)   # nothing to change: the same set
        self.rule_with_core_en()
        manual = self.resolve('manual')
        got, findings = layers.file_layerset(manual, 'en')
        self.assertEqual((self.ids(got), findings), (['core', 'core-en'], []))
        self.assertFalse(got.layers[1].attached)   # the rule's own translation wins; no second one

    def test_en_without_an_attachable_layer_is_a_warning_and_the_set_of_the_rule(self):
        self.checkout(translation=False)
        self.configure(language='pl')
        layerset = self.resolve()
        got, findings = layers.file_layerset(layerset, 'en')
        self.assertEqual(self.ids(got), ['core'])
        self.assertEqual([(item['code'], item['severity']) for item in findings], [('translation-layer-invalid', 'warning')])
        self.assertIn('layers/core-en', findings[0]['message'])
        self.checkout()   # control: with the layer in the checkout the same call attaches and says nothing
        self.assertEqual(layers.file_layerset(layerset, 'en')[1], [])

    def test_en_respects_the_isolation_and_never_blocks(self):
        self.checkout()
        self.configure(language='pl', isolation={'allowed_layers': ['core']})
        got, findings = layers.file_layerset(self.resolve(), 'en')
        self.assertEqual(self.ids(got), ['core'])
        self.assertEqual([(item['code'], item['severity']) for item in findings], [('translation-layer-not-allowed', 'warning')])
        self.configure(language='pl', isolation={'allowed_layers': ['core', 'core-en']})   # control
        self.assertEqual(self.ids(layers.file_layerset(self.resolve('iso2'), 'en')[0]), ['core', 'core-en'])

    def test_en_with_an_invalid_layer_is_a_warning_not_a_block(self):
        self.checkout(extra_meta={'translation_of': 'core', 'language': 'de'})   # a translation, but not in `en`
        self.configure(language='pl')
        got, findings = layers.file_layerset(self.resolve(), 'en')
        self.assertEqual(self.ids(got), ['core'])
        self.assertEqual([item['severity'] for item in findings], ['warning'])
        self.assertIn('language', findings[0]['message'])

    def test_a_set_chosen_by_hand_is_not_touched(self):
        self.checkout()
        self.configure(language='pl')
        by_hand = layers.resolve_layers(self.project('hand'), layers=[f'core={self.base / "library"}'])
        self.assertNotEqual(by_hand.origin, 'rule')
        for language in ('pl', 'en', None):
            with self.subTest(language=language):
                got, findings = layers.file_layerset(by_hand, language)
                self.assertIs(got, by_hand)
                self.assertEqual(findings, [])
        self.assertEqual(self.ids(layers.file_layerset(self.resolve('rule'), 'en')[0]), ['core', 'core-en'])   # control: the rule's set does change

    def test_the_rule_layers_are_the_set_without_the_attached_layer(self):
        self.checkout()
        self.configure(language='en')
        layerset = self.resolve()
        self.assertEqual([layer.id for layer in layers.rule_layers(layerset)], ['core'])
        self.assertEqual(self.ids(layerset), ['core', 'core-en'])


class LayerSetFromIdsTest(attached.AttachedCase):
    """`layers.layerset_from_ids(config, ids)`: the set of a composite or a file rebuilt from ids (`push`, adoption: C2, K21)."""

    def build(self, ids, **kwargs):
        return layers.layerset_from_ids(self.resolve().config, ids, **kwargs)

    def test_configured_layers_in_the_given_order(self):
        self.checkout()
        org = self.layer_dir('org', 'org', {'skills/other/SKILL.md': attached.PL_SKILL})
        self.configure(language=None, layers_extra=[('org', 'org', org)])
        layerset = self.build(['core', 'org'], project='p', rule='r', matched_path='m')
        self.assertEqual([layer.id for layer in layerset.layers], ['core', 'org'])
        self.assertEqual((layerset.origin, layerset.project, layerset.rule, layerset.matched_path, layerset.notes), ('rule', 'p', 'r', 'm', []))
        self.assertEqual([layer.id for layer in self.build(['org', 'core']).layers], ['org', 'core'])   # the order is the caller's (precedence)
        self.assertEqual(self.build(['core'], origin='explicit').origin, 'explicit')

    def test_core_en_comes_from_the_checkout_when_it_is_not_configured(self):
        self.checkout()
        self.configure(language=None)
        layerset = self.build(['core', 'core-en'])
        self.assertEqual([layer.id for layer in layerset.layers], ['core', 'core-en'])
        self.assertTrue(layerset.layers[1].attached and not layerset.layers[1].writable)
        self.assertEqual(layerset.layers[1].root, descend(self.base, 'layers/core-en'))

    def test_a_configured_core_en_is_used_as_configured(self):
        self.checkout()
        self.configure(language=None, layers_extra=[('core-en', 'org', self.base, {'subdir': 'layers/core-en', 'translation': True})])
        got = self.build(['core', 'core-en'])
        self.assertFalse(got.layers[1].attached)

    def test_an_unconfigured_or_unknown_layer_is_a_bad_variant_error(self):
        self.checkout()
        self.configure(language=None)
        control = self.build(['core'])   # control: the same call with a known id works
        self.assertEqual([layer.id for layer in control.layers], ['core'])
        for ids in (['core', 'nope'], ['nope'], ['core', 'core-en', 'nope']):
            with self.subTest(ids=ids):
                with self.assertRaises(layers.LayerError) as caught:
                    self.build(ids)
                self.assertEqual(caught.exception.code, 'bad-variant')
                self.assertIn('nope', str(caught.exception))

    def test_core_en_that_cannot_be_attached_is_a_bad_variant_error(self):
        self.checkout(translation=False)
        self.configure(language=None)
        with self.assertRaises(layers.LayerError) as caught:
            self.build(['core', 'core-en'])
        self.assertEqual(caught.exception.code, 'bad-variant')
        self.assertIn('layers/core-en', str(caught.exception))

    def test_an_invalid_core_en_is_a_bad_variant_error(self):
        self.checkout(extra_meta={'translation_of': 'core', 'language': 'de'})
        self.configure(language=None)
        with self.assertRaises(layers.LayerError) as caught:
            self.build(['core', 'core-en'])
        self.assertEqual(caught.exception.code, 'bad-variant')
        self.assertIn('language', str(caught.exception))


if __name__ == '__main__':
    unittest.main()
