"""Language of the generated text files in a git repository (CORE-2400-LANG, F4a; spec Z4, Q3 A, L2 A, O3 A, K6, K9 a-c e, K16, R4, R7, W9).

A file the generator writes into a shared repository (tracked in git, untracked and not ignored, or in a state git could not tell) takes its
language from the manifest key `language`; a file nobody else sees (ignored) takes the language of the machine; a manifest without the key
leaves tracked files as they are (L2 A). Real `git` on temporary repositories and real `skillsync link` / `skillsync instructions` runs.
Text files: `.github/copilot-instructions.md`, `CLAUDE.md`, `.cursor/rules/base.mdc` and `project.mdc`, `.codex/skillsync-instructions.md`
(`link` only for Cursor); `AGENTS.md` is always local.
Every negative assertion has a positive control; the test of K9 itself is proved by a mutation in a copy outside the tree.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_skillsync_attached_translation as attached  # noqa: E402
from layers_helpers import SKILLSYNC, git, commit, generator_version, make_layer, write, yaml_text  # noqa: E402
from skillsync_workflow import cli, filestate, layers  # noqa: E402
from tmp_paths import child, descend  # noqa: E402

COPILOT, CLAUDE, BASE_MDC, PROJECT_MDC, CODEX = ('.github/copilot-instructions.md', 'CLAUDE.md', '.cursor/rules/base.mdc',
                                                  '.cursor/rules/project.mdc', '.codex/skillsync-instructions.md')
RELS = (COPILOT, CLAUDE, BASE_MDC, PROJECT_MDC, CODEX)
INSTRUCTIONS_RELS = (COPILOT, CLAUDE, CODEX)   # what `skillsync instructions` writes (Cursor is `link` only)
CHANGES_ONCE = 'it changes once now'


def shown(rel):
    """`rel` as the warnings write it inside the path of a file: with the separators of the system."""
    return os.path.join(*rel.split('/'))


def marker(rel, language):
    """The text only that language's layer puts into the file."""
    kind = {BASE_MDC: 'CB', PROJECT_MDC: 'CP'}.get(rel, 'PROJ')
    return f'{kind}-{language.upper()}'


class FileLanguageCase(attached.AttachedCase):
    """A core checkout whose `core` (Polish) and `core-en` (English) layers differ in every instruction the project reads."""

    def checkout(self, *, translation=True, **kwargs):
        base = child(self.work, 'checkout')
        texts = {'pl': ('PL', attached.PL_SKILL), 'en': ('EN', attached.EN_SKILL)}

        def files(language):
            tag, skill = texts[language]
            return {'instructions/_base.md': f'BASE-{tag}\n', 'instructions/proj.md': f'PROJ-{tag}\n', 'instructions/cb.md': f'CB-{tag}\n',
                    'instructions/cp.md': f'CP-{tag}\n', 'skills/feature/SKILL.md': skill}

        core = files('pl')
        core['codex.yaml'] = 'max_concurrent_threads_per_session: 3\n'
        make_layer(child(base, 'library'), 'core', 'core', core, version=generator_version())
        if translation:
            make_layer(descend(base, 'layers/core-en'), 'core-en', 'org', files('en'), extra_meta=dict(attached.EN_META))
        self.base = base
        return base

    def explicit_core_en(self):
        return [('core-en', 'org', self.base, {'subdir': 'layers/core-en', 'translation': True})]

    def manifest(self, **extra):
        data = {'version': 1, 'skills': ['feature'], 'instructions': {'merge': ['_base'], 'template': 'proj'}, 'claude': True, 'mcp': False,
                'codex': True, 'cursor': {'rules': {'base': 'cb', 'project': 'cp'}, 'skills': False}}
        data.update(extra)
        return data

    def repo(self, name='p', **manifest):
        repo = self.make_repo(name)
        self.set_manifest(repo, **manifest)
        return repo

    def set_manifest(self, repo, **manifest):
        data = self.manifest(**manifest)
        data = {key: value for key, value in data.items() if value is not None}
        write(repo / '.github' / '.skillsync.yaml', yaml_text(data))

    def run_command(self, repo, command='link', *extra, script=None, env=None):
        process = subprocess.run([sys.executable, str(script or SKILLSYNC), command, str(repo), *extra], capture_output=True, text=True,
                                 env={**os.environ, **(env or {})}, timeout=300)
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        self.assertNotIn('Traceback', process.stderr)
        return process.stdout + process.stderr

    def track(self, repo, rels=RELS, message='track'):
        """Track the generated files although they are ignored (what a team that committed them did)."""
        git(repo, 'add', '-f', '--', *rels)
        return commit(repo, message)

    def read(self, repo, rel):
        return descend(repo, rel).read_text(encoding='utf-8')

    def assert_language(self, repo, rel, language, msg=None):
        text = self.read(repo, rel)
        other = 'en' if language == 'pl' else 'pl'
        self.assertIn(marker(rel, language), text, msg or f'{rel} should be in {language}: {text!r}')
        self.assertNotIn(marker(rel, other), text, msg or f'{rel} should not have {other}: {text!r}')

    def assert_all(self, repo, language, rels=RELS):
        for rel in rels:
            self.assert_language(repo, rel, language)

    def diff(self, repo, rels=RELS):
        return git(repo, 'diff', '--', *rels).stdout

    def snapshot(self, repo, rels=RELS, mtime=False):
        """Bytes of the files (and their mtimes with `mtime`: for a run that must not touch the file at all; `link` rewrites a tracked
        copilot-instructions.md with the same bytes, which is not what these tests are about)."""
        return {rel: (descend(repo, rel).read_bytes(), descend(repo, rel).stat().st_mtime_ns if mtime else None) for rel in rels}

    def commit_changes(self, repo, message='changes'):
        git(repo, 'add', '-u')
        return commit(repo, message)

    def seeded(self, name, machine, *, tracked=RELS, **manifest):
        """A repository whose files were generated by a machine speaking `machine` (so every file is ignored) and then tracked."""
        self.configure(language=machine)
        repo = self.repo(name, **manifest)
        self.run_command(repo)
        self.assert_all(repo, machine)
        self.track(repo, tracked)
        return repo


class ManifestKeyWinsForTrackedFilesTest(FileLanguageCase):
    """K9: with the key `language` in the manifest, two runs with different machine languages leave the tracked files as they are."""

    def test_machine_languages_do_not_change_a_tracked_file_for_link_and_instructions(self):
        for language in ('pl', 'en'):
            self.checkout()
            repo = self.seeded(f'k9-{language}', language, language=language)
            before = self.snapshot(repo)
            for machine in (None, 'en', 'pl', language):
                for command in ('link', 'instructions'):
                    with self.subTest(manifest=language, machine=machine, command=command):
                        self.configure(language=machine)
                        out = self.run_command(repo, command)
                        self.assertEqual(self.diff(repo), '', out)
                        self.assertEqual(git(repo, 'status', '--porcelain', '--', *RELS).stdout, '')
                        self.assertEqual({rel: item[0] for rel, item in self.snapshot(repo).items()}, {rel: item[0] for rel, item in before.items()})
                        self.assert_all(repo, language, RELS if command == 'link' else INSTRUCTIONS_RELS)
                        self.assertNotIn(CHANGES_ONCE, out)

    def test_a_file_nobody_tracks_has_the_language_of_the_machine(self):
        """Positive control of the previous test: the same projects with ignored files follow the machine, so the equal results are not an accident."""
        self.checkout()
        for manifest_language, machine in (('pl', 'en'), ('en', 'pl')):
            with self.subTest(manifest=manifest_language, machine=machine):
                self.configure(language=machine)
                repo = self.repo(f'ign-{machine}', language=manifest_language)
                self.run_command(repo)
                self.assert_all(repo, machine)
                self.assertEqual(git(repo, 'ls-files', '--', *RELS).stdout, '')   # nothing is tracked: all ignored
                for rel in RELS:
                    self.assertEqual(git(repo, 'check-ignore', '-q', '--', rel, check=False).returncode, 0, rel)

    def test_each_file_has_its_own_language_by_its_own_state(self):
        self.checkout()
        repo = self.seeded('mixed', 'pl', tracked=(COPILOT,), language='pl')
        self.configure(language='en')
        self.run_command(repo)
        self.assert_language(repo, COPILOT, 'pl')   # tracked: the manifest key
        for rel in (CLAUDE, BASE_MDC, PROJECT_MDC, CODEX):
            self.assert_language(repo, rel, 'en')   # ignored: the machine
        self.assertEqual(self.diff(repo, (COPILOT,)), '')

    def test_agents_md_is_always_local_and_follows_the_machine(self):
        self.checkout()
        for manifest_language, machine in (('pl', 'en'), ('en', 'pl')):
            with self.subTest(manifest=manifest_language, machine=machine):
                self.configure(language=machine)
                repo = self.repo(f'agents-{machine}', language=manifest_language, instructions={'merge': ['_base'], 'template': 'proj', 'entrypoint': 'agents'})
                self.run_command(repo)
                agents = self.read(repo, 'AGENTS.md')
                self.assertIn(f'PROJ-{machine.upper()}', agents)   # the body in AGENTS.md is the machine's (ignored file)
                self.assertNotIn(f'PROJ-{manifest_language.upper()}', agents)
                self.assertIn('@AGENTS.md', self.read(repo, CLAUDE))   # CLAUDE.md only imports it: no language in it
                self.assertEqual(git(repo, 'check-ignore', '-q', '--', 'AGENTS.md', check=False).returncode, 0)
                self.track(repo, (COPILOT, CLAUDE))
                self.configure(language=manifest_language)   # the machine now speaks the manifest language
                self.run_command(repo)
                self.assertIn(f'PROJ-{manifest_language.upper()}', self.read(repo, 'AGENTS.md'))   # control: AGENTS.md followed the machine again
                self.assert_language(repo, COPILOT, manifest_language)

    def test_a_tracked_agents_md_is_never_rewritten(self):
        self.checkout()
        self.configure(language='en')
        repo = self.repo('agents-tracked', language='pl', instructions={'merge': ['_base'], 'template': 'proj', 'entrypoint': 'agents'})
        write(repo / 'AGENTS.md', 'own instructions\n')
        git(repo, 'add', 'AGENTS.md')
        commit(repo, 'own agents')
        out = self.run_command(repo)
        agents = self.read(repo, 'AGENTS.md')
        self.assertTrue(agents.startswith('own instructions\n'), agents)
        self.assertNotIn('PROJ-', agents)   # the generated body never went into the tracked AGENTS.md (only the fixed Codex note may be added)
        self.assertIn('AGENTS.md is shared', out)
        self.assertIn('PROJ-EN', self.read(repo, CLAUDE))   # control: the body stayed in CLAUDE.md (ignored: the machine, en)


class ExplicitCoreEnWithManifestPlTest(FileLanguageCase):
    """K9a, O3 A: a manual `core-en` in the rule and `language: pl`: the tracked files change once, with a warning; the next `link` changes nothing."""

    def seeded_with_manual_core_en(self, name='o3', tracked=RELS):
        self.checkout()
        self.configure(language=None, layers_extra=self.explicit_core_en())
        repo = self.repo(name)   # no key yet: the rule decides, the files are English
        self.run_command(repo)
        self.assert_all(repo, 'en')
        self.track(repo, tracked)
        return repo

    def test_the_tracked_files_change_once_with_a_warning_and_then_stay(self):
        repo = self.seeded_with_manual_core_en()
        self.set_manifest(repo, language='pl')
        first = self.run_command(repo)
        self.assert_all(repo, 'pl')
        for rel in RELS:
            lines = [line for line in first.splitlines() if CHANGES_ONCE in line and line.startswith('[warn]') and shown(rel) in line]
            self.assertEqual(len(lines), 1, f'{rel}: {first}')
            self.assertIn('core-en', lines[0])
            self.assertIn("'pl'", lines[0])
        self.assertNotEqual(self.diff(repo), '')   # the one-time change is visible to `git diff`
        self.commit_changes(repo, 'one-time change')
        before = self.snapshot(repo)
        second = self.run_command(repo)
        self.assertNotIn(CHANGES_ONCE, second)
        self.assertEqual(self.snapshot(repo), before)   # not changed
        self.assertEqual(self.diff(repo), '')
        for machine in ('en', 'pl'):   # also under another machine language
            self.configure(language=machine, layers_extra=self.explicit_core_en())
            self.assertNotIn(CHANGES_ONCE, self.run_command(repo))
            self.assertEqual(self.diff(repo), '')
            self.assert_all(repo, 'pl')

    def test_without_the_manual_core_en_the_key_pl_warns_about_nothing(self):
        """Control: the warning needs a translation layer to take out; a plain Polish project changes nothing and says nothing."""
        self.checkout()
        repo = self.seeded('plain', 'pl', language='pl')
        self.assertNotIn(CHANGES_ONCE, self.run_command(repo))

    def test_an_ignored_file_keeps_the_rule_and_is_not_announced(self):
        repo = self.seeded_with_manual_core_en(tracked=(COPILOT, BASE_MDC))
        self.set_manifest(repo, language='pl')
        out = self.run_command(repo)
        self.assert_language(repo, COPILOT, 'pl')
        self.assert_language(repo, BASE_MDC, 'pl')
        for rel in (CLAUDE, PROJECT_MDC, CODEX):
            self.assert_language(repo, rel, 'en')   # ignored: the set of the rule, with core-en
            self.assertFalse([line for line in out.splitlines() if CHANGES_ONCE in line and shown(rel) in line], rel)
        self.assertTrue([line for line in out.splitlines() if CHANGES_ONCE in line and shown(COPILOT) in line])   # control: tracked ones are announced

    def test_instructions_announces_and_changes_once_too(self):
        repo = self.seeded_with_manual_core_en('o3-instr')
        self.set_manifest(repo, language='pl')
        first = self.run_command(repo, 'instructions')
        self.assert_all(repo, 'pl', INSTRUCTIONS_RELS)
        self.assert_all(repo, 'en', (BASE_MDC, PROJECT_MDC))   # `instructions` does not write Cursor files
        for rel in INSTRUCTIONS_RELS:
            self.assertTrue([line for line in first.splitlines() if CHANGES_ONCE in line and shown(rel) in line], f'{rel}: {first}')
        self.commit_changes(repo, 'once')
        self.assertNotIn(CHANGES_ONCE, self.run_command(repo, 'instructions'))
        self.assertEqual(self.diff(repo, INSTRUCTIONS_RELS), '')

    def test_dry_run_announces_and_writes_nothing(self):
        repo = self.seeded_with_manual_core_en('o3-dry')
        self.set_manifest(repo, language='pl')
        before = self.snapshot(repo, mtime=True)
        out = self.run_command(repo, 'link', '--dry-run')
        self.assertEqual(self.snapshot(repo, mtime=True), before)
        self.assertEqual(self.diff(repo), '')
        self.assertTrue([line for line in out.splitlines() if CHANGES_ONCE in line and shown(COPILOT) in line], out)
        self.assertIn('[dry-run] Would write', out)
        self.run_command(repo)   # control: the real run does change them
        self.assert_all(repo, 'pl')


class ManifestEnWithMachinePlTest(FileLanguageCase):
    """K9b: machine `pl`, manifest `en`: the tracked files get the translation layer attached from the checkout."""

    def test_tracked_files_get_the_attached_layer_by_the_manifest_key(self):
        self.checkout()
        repo = self.seeded('b', 'pl', language='pl')   # committed in Polish
        self.set_manifest(repo, language='en')
        self.configure(language='pl')
        out = self.run_command(repo)
        self.assert_all(repo, 'en')
        self.assertNotEqual(self.diff(repo), '')
        self.assertNotIn('manifest-language-without-layer', out)
        self.assertNotIn('cannot be attached', out)
        self.commit_changes(repo, 'translated')
        before = self.snapshot(repo)
        self.run_command(repo)
        self.assertEqual(self.snapshot(repo), before)   # and then it stays
        self.configure(language=None)
        self.run_command(repo, 'instructions')
        self.assertEqual(self.diff(repo), '')

    def test_the_attached_layer_is_not_written_to_the_machine_set(self):
        """Control: an ignored file of the same project still gets the machine language (pl), only tracked ones get the layer."""
        self.checkout()
        repo = self.seeded('b2', 'pl', tracked=(COPILOT,), language='pl')
        self.set_manifest(repo, language='en')
        self.configure(language='pl')
        self.run_command(repo)
        self.assert_language(repo, COPILOT, 'en')
        for rel in (CLAUDE, CODEX, BASE_MDC, PROJECT_MDC):
            self.assert_language(repo, rel, 'pl')

    def test_link_and_instructions_warn_when_the_layer_cannot_be_attached(self):
        """K6, K16: manifest `en`, no `layers/core-en` in the checkout: the files stay Polish and the command says so, never blocks."""
        self.checkout(translation=False)
        repo = self.seeded('b3', 'pl', language='pl')
        self.set_manifest(repo, language='en')
        for command in ('link', 'instructions'):
            with self.subTest(command=command):
                self.configure(language='pl')
                out = self.run_command(repo, command)
                warns = [line for line in out.splitlines() if line.startswith('[warn]') and 'cannot be attached' in line]
                self.assertEqual(len(warns), 1, out)
                self.assertIn('stay in Polish', warns[0])
                self.assertEqual(self.diff(repo), '')
                self.assert_all(repo, 'pl', RELS if command == 'link' else INSTRUCTIONS_RELS)

    def test_isolation_without_core_en_warns(self):
        self.checkout()
        repo = self.seeded('b4', 'pl', language='pl')
        self.set_manifest(repo, language='en')
        self.configure(language='pl', isolation={'allowed_layers': ['core']})
        out = self.run_command(repo)
        self.assertEqual(len([line for line in out.splitlines() if line.startswith('[warn]') and 'cannot be attached' in line]), 1, out)
        self.assertIn('allowed_layers', out)
        self.assertEqual(self.diff(repo), '')
        self.configure(language='pl', isolation={'allowed_layers': ['core', 'core-en']})   # control: allowed -> translated, no warning
        self.assertNotIn('cannot be attached', self.run_command(repo))
        self.assert_all(repo, 'en')

    def test_no_such_warning_without_the_key_or_with_pl(self):
        self.checkout(translation=False)
        for name, manifest in (('nokey', {}), ('pl', {'language': 'pl'})):
            with self.subTest(manifest=name):
                self.configure(language='pl')
                repo = self.repo(f'w-{name}', **manifest)
                self.assertNotIn('cannot be attached', self.run_command(repo))
        self.configure(language='pl')   # control: the same checkout with the key `en` does warn
        self.assertIn('cannot be attached', self.run_command(self.repo('w-en', language='en')))


class DoctorSetOfATrackedSkillTest(FileLanguageCase):
    """`doctor` judges an installed skill with the set `link` built it from: a tracked entry by the manifest key, not by the machine."""

    ENTRY = '.claude/skills/feature'

    def findings(self, repo):
        process = subprocess.run([sys.executable, str(SKILLSYNC), 'doctor', str(repo)], capture_output=True, text=True,
                                 env=dict(os.environ), timeout=300)
        self.assertNotIn('Traceback', process.stderr, process.stderr)
        return [item for item in json.loads(process.stdout)['findings'] if item['path'].endswith(self.ENTRY)]

    def test_a_tracked_skill_entry_is_not_foreign_on_a_machine_of_the_other_language(self):
        for method in ('symlink', 'copy'):
            with self.subTest(method=method):
                self.checkout()
                self.configure(language='pl')
                repo = self.repo(f'doctor-{method}', language='pl', sync={'method': method})
                self.run_command(repo)
                self.track(repo, (self.ENTRY,))
                self.configure(language='en')
                self.run_command(repo)
                self.assertEqual((repo / '.claude' / 'skills' / 'feature' / 'SKILL.md').read_text(encoding='utf-8'), attached.PL_SKILL)
                self.assertEqual(self.findings(repo), [])
                git(repo, 'rm', '-r', '-q', '--cached', '--', self.ENTRY)   # control: now local, so the set of the machine judges it
                self.assertTrue(self.findings(repo))


class UnknownOrUntrackedStateTest(FileLanguageCase):
    """K9c: a git error, or a file that is neither tracked nor ignored: the set by the manifest key."""

    def test_a_file_untracked_and_not_ignored_gets_the_manifest_language(self):
        """`instructions` writes no `.github/.gitignore`, so a new copilot-instructions.md is untracked and not ignored."""
        self.checkout()
        for manifest_language, machine in (('pl', 'en'), ('en', 'pl')):
            with self.subTest(manifest=manifest_language, machine=machine):
                self.configure(language=machine)
                repo = self.repo(f'u-{machine}', language=manifest_language)
                self.run_command(repo, 'instructions')
                self.assertEqual(git(repo, 'check-ignore', '-q', '--', COPILOT, check=False).returncode, 1)   # not ignored
                self.assertEqual(git(repo, 'ls-files', '--', COPILOT).stdout, '')   # not tracked
                self.assert_language(repo, COPILOT, manifest_language)
                for rel in (CLAUDE, CODEX):   # control: these are ignored (planned by `instructions`), so they follow the machine
                    self.assert_language(repo, rel, machine)

    def test_a_git_error_gives_the_manifest_language_to_every_file(self):
        self.checkout()
        self.configure(language='en')
        control = self.repo('healthy', language='pl')
        self.run_command(control)
        self.assert_all(control, 'en')   # a healthy git: ignored files, the machine language
        broken = self.repo('broken', language='pl')
        write(broken / '.git' / 'index', 'this is not an index\n')   # `git ls-files` fails: "index file corrupt"
        self.assertNotEqual(git(broken, 'ls-files', check=False).returncode, 0)
        out = self.run_command(broken)
        self.assert_all(broken, 'pl')   # the safe side is the manifest
        self.assertNotIn(CHANGES_ONCE, out)

    def test_a_git_error_with_the_key_en_attaches_the_layer(self):
        self.checkout()
        self.configure(language='pl')
        broken = self.repo('broken-en', language='en')
        write(broken / '.git' / 'index', 'this is not an index\n')
        self.run_command(broken)
        self.assert_all(broken, 'en')

    def test_an_untracked_file_equal_to_the_machine_output_is_not_rewritten(self):
        """R4: not tracked, so its state may flip between runs; it is byte for byte the output of the other set, so it stays (no write, no conflict)."""
        self.checkout()
        self.configure(language='en')
        repo = self.repo('r4', language='pl')
        self.run_command(repo, 'instructions')   # copilot: untracked, not ignored -> pl
        self.run_command(repo)                   # `link` ignores it from now on: the machine language (en) is the output
        self.assert_language(repo, COPILOT, 'en')
        (repo / '.github' / '.gitignore').unlink()   # forget the entries again (a fresh clone, W9)
        before = self.snapshot(repo, (COPILOT,), mtime=True)
        out = self.run_command(repo, 'instructions')   # untracked and not ignored: manifest set (pl); the file is the machine output (en)
        self.assertEqual(self.snapshot(repo, (COPILOT,), mtime=True), before)
        self.assert_language(repo, COPILOT, 'en')
        self.assertNotIn(CHANGES_ONCE, out)
        descend(repo, COPILOT).write_text('something else\n', encoding='utf-8')   # control: a file that is neither output is rewritten
        self.run_command(repo, 'instructions')
        self.assert_language(repo, COPILOT, 'pl')


class NoKeyKeepsTrackedFilesTest(FileLanguageCase):
    """K9e, L2 A: a manifest without the key (or with a key the generator does not know) does not change a tracked file, whatever the machine says."""

    def test_machine_en_does_not_translate_a_tracked_polish_file(self):
        for manifest in ({}, {'language': 'de'}, {'language': ''}):
            with self.subTest(manifest=manifest):
                self.checkout()
                repo = self.seeded(f'e-{len(manifest) and manifest["language"] or "none"}-pl', 'pl', **manifest)
                self.configure(language='en')
                for command in ('link', 'instructions'):
                    out = self.run_command(repo, command)
                    self.assertEqual(self.diff(repo), '', out)
                    self.assert_all(repo, 'pl', RELS if command == 'link' else INSTRUCTIONS_RELS)
                    self.assertNotIn(CHANGES_ONCE, out)

    def test_machine_en_translates_the_same_project_when_the_files_are_ignored(self):
        """Control: the very same machine and manifest give English files when nothing is tracked."""
        self.checkout()
        self.configure(language='en')
        repo = self.repo('e-ctl')
        self.run_command(repo)
        self.assert_all(repo, 'en')

    def test_a_manual_core_en_in_the_rule_is_not_taken_out_whatever_the_machine_says(self):
        self.checkout()
        self.configure(language=None, layers_extra=self.explicit_core_en())
        repo = self.repo('e-manual')
        self.run_command(repo)
        self.assert_all(repo, 'en')
        self.track(repo)
        for machine in ('en', 'pl', None):
            for command in ('link', 'instructions'):
                with self.subTest(machine=machine, command=command):
                    self.configure(language=machine, layers_extra=self.explicit_core_en())
                    out = self.run_command(repo, command)
                    self.assertEqual(self.diff(repo), '', out)
                    self.assertNotIn(CHANGES_ONCE, out)
                    self.assert_all(repo, 'en')
        # control: the key `pl` in the same project does take it out (K9a)
        self.set_manifest(repo, language='pl')
        self.run_command(repo)
        self.assert_all(repo, 'pl')

    def test_no_key_and_no_attachable_layer_gives_no_warning(self):
        self.checkout(translation=False)
        self.configure(language='en')
        out = self.run_command(self.repo('e-quiet'))
        self.assertNotIn('cannot be attached to the files tracked', out)


class StateOnceBeforeWritesTest(FileLanguageCase):
    """W9: the state is computed once, before the first write, with the `.gitignore` entries the command is about to write."""

    def test_first_link_on_a_fresh_clone_gives_the_result_of_the_second_one(self):
        self.checkout()
        self.configure(language=None, layers_extra=self.explicit_core_en())
        repo = self.repo('w9', language='pl')
        self.track(repo, ('.github/.skillsync.yaml',), 'manifest')   # a clone has the manifest and nothing generated
        for rel in RELS:
            if rel != CODEX:   # a codex instruction file the generator did not write is the user's: it is kept (existing rule)
                write(descend(repo, rel), 'stale\n')   # untracked, and no `.gitignore` lists them yet
        first = self.run_command(repo)
        # the files are ignored after this run, so they were "local" for it (the machine set: the rule with core-en = English)
        self.assert_all(repo, 'en')
        self.assertNotIn(CHANGES_ONCE, first)
        after_first = self.snapshot(repo)
        second = self.run_command(repo)
        self.assertNotIn(CHANGES_ONCE, second)
        self.assertEqual(self.snapshot(repo), after_first)   # the second run changes nothing

    def test_dry_run_on_a_fresh_clone_judges_like_the_real_run(self):
        self.checkout()
        self.configure(language=None, layers_extra=self.explicit_core_en())
        repo = self.repo('w9-dry', language='pl')
        for rel in RELS:
            write(descend(repo, rel), 'stale\n')   # (a generated Codex file that is not the generator's is kept, so it is not asked about here)
        out = self.run_command(repo, 'link', '--dry-run')
        self.assertNotIn(CHANGES_ONCE, out)   # as local files they are not announced (the real run does not either)
        for rel in RELS:
            self.assertEqual(self.read(repo, rel), 'stale\n')   # nothing written
        self.assertEqual(git(repo, 'ls-files', '--others', '--exclude-standard', '--', '.gitignore').stdout, '')   # no .gitignore either
        self.assertFalse((repo / '.gitignore').exists())
        # control: `instructions` does not plan the `.github` entries, so a tracked copilot-instructions.md is "to git" there and is announced
        self.run_command(repo)   # the machine output (English) in every file
        self.track(repo, (COPILOT,))
        out = self.run_command(repo, 'instructions', '--dry-run')
        self.assertTrue([line for line in out.splitlines() if CHANGES_ONCE in line and shown(COPILOT) in line], out)
        self.assertFalse([line for line in out.splitlines() if CHANGES_ONCE in line and shown(CLAUDE) in line], out)

    def planned_states(self, repo, command):
        config = cli.with_layers(cli.load_config(), layers.resolve_layers(repo))
        manifest = cli.load_yaml(repo / '.github' / '.skillsync.yaml')
        cli.prepare_file_state(repo, manifest, config, command)
        state = config[cli.FILESTATE_KEY]
        return {rel: state.state(rel) for rel in RELS}

    def real_states(self, repo):
        state = filestate.ProjectFileState(repo)
        state.prepare(RELS)
        return {rel: state.state(rel) for rel in RELS}

    def test_the_state_before_the_writes_is_the_state_after_the_first_link_and_after_the_dry_run(self):
        self.checkout()
        self.configure(language='en')
        origin = self.repo('origin', language='pl')
        self.track(origin, ('.github/.skillsync.yaml',), 'manifest')
        clone = child(self.work, 'clone')
        git(self.work, 'clone', '-q', str(origin), str(clone))
        before = self.planned_states(clone, 'link')   # a fresh clone: no `.gitignore` entry exists yet
        self.assertEqual(self.real_states(clone), {rel: filestate.UNTRACKED for rel in RELS})   # control: without the planned entries it is untracked
        self.assertEqual(before, {rel: filestate.IGNORED for rel in RELS})
        self.run_command(clone, 'link', '--dry-run')
        self.assertEqual(self.real_states(clone), {rel: filestate.UNTRACKED for rel in RELS})   # a dry run writes no entry
        self.assertEqual(self.planned_states(clone, 'link'), before)
        self.run_command(clone)
        self.assertEqual(self.real_states(clone), before)   # the first link: the state it started with is the state it leaves
        self.assertEqual(self.planned_states(clone, 'link'), before)   # and the second link agrees

    def test_instructions_plans_only_its_own_entries(self):
        self.checkout()
        self.configure(language='en')
        repo = self.repo('instr-plan', language='pl')
        states = self.planned_states(repo, 'instructions')
        self.assertEqual(states[COPILOT], filestate.UNTRACKED)   # `instructions` writes no `.github/.gitignore`
        self.assertEqual(states[CLAUDE], filestate.IGNORED)
        self.assertEqual(states[CODEX], filestate.IGNORED)
        self.assertEqual(self.planned_states(repo, 'link')[COPILOT], filestate.IGNORED)   # control: `link` does

    def git_calls(self, repo, command='link'):
        trace = child(self.root, f'git-trace-{repo.name}-{command}.log')
        self.run_command(repo, command, env={'GIT_TRACE': str(trace)})
        lines = trace.read_text(encoding='utf-8', errors='replace').splitlines()
        listing = [line for line in lines if re.search(r'\bls-files\b', line) and ':(literal)' in line]
        ignoring = [line for line in lines if re.search(r'\bcheck-ignore\b', line) and '--stdin' in line]
        self.assertTrue([line for line in lines if re.search(r'\bgit\b', line)])   # control: the trace sees git calls, so the counts are not an empty log
        return listing, ignoring

    def test_git_is_asked_once_per_project(self):
        self.checkout()
        self.configure(language='en')
        listing, ignoring = self.git_calls(self.repo('once', language='pl'))
        self.assertEqual(len(listing), 1, listing)
        self.assertTrue(all(f':(literal){rel}' in listing[0] for rel in RELS), listing)
        self.assertLessEqual(len(ignoring), 1, ignoring)   # `link` plans every entry, so nothing is left for check-ignore

    def test_check_ignore_is_one_call_for_everything_the_entries_do_not_decide(self):
        self.checkout()
        self.configure(language='en')
        listing, ignoring = self.git_calls(self.repo('once-instr', language='pl'), 'instructions')
        self.assertEqual(len(listing), 1, listing)
        self.assertEqual(len(ignoring), 1, ignoring)   # `instructions` plans no `.github` entry: copilot-instructions.md and the Cursor files are asked

    def test_two_projects_are_asked_separately(self):
        self.checkout()
        self.configure(language='en')
        first, second = self.repo('multi-1', language='pl'), self.repo('multi-2', language='pl')
        trace = self.root / 'git-trace-multi.log'
        self.run_command(first, env={'GIT_TRACE': str(trace)})
        self.run_command(second, env={'GIT_TRACE': str(trace)})
        lines = trace.read_text(encoding='utf-8', errors='replace').splitlines()
        self.assertEqual(len([line for line in lines if re.search(r'\bls-files\b', line) and ':(literal)' in line]), 2)


class MutationProvesTheTestOfK9(FileLanguageCase):
    """Positive control: a generator that gives a tracked file the set of the MACHINE changes the file; the K9 scenario catches it."""

    NEEDLE = 'chosen, _found = _layers_module().file_layerset(project_set, language)'

    def mutant(self):
        target = child(self.root, 'mutant')
        target.mkdir()
        shutil.copytree(Path(layers.__file__).parent, descend(target, 'skillsync_workflow'), ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copy2(SKILLSYNC, descend(target, 'skillsync'))
        source = descend(target, 'skillsync_workflow/cli.py')
        text = source.read_text(encoding='utf-8')
        self.assertEqual(text.count(self.NEEDLE), 1, 'the mutation target moved: update NEEDLE to the line of `file_set` that chooses the set')
        source.write_text(text.replace(self.NEEDLE, 'chosen, _found = project_set, []'), encoding='utf-8')   # a tracked file gets the machine's set
        return descend(target, 'skillsync')

    def scenario(self, name, script):
        self.checkout()
        repo = self.seeded(name, 'pl', language='pl')
        self.configure(language='en')
        self.run_command(repo, script=script)
        return repo

    def test_the_mutant_changes_a_tracked_file_and_the_real_generator_does_not(self):
        real = self.scenario('mut-real', SKILLSYNC)
        self.assertEqual(self.diff(real), '')
        self.assert_all(real, 'pl')
        mutant = self.scenario('mut-mutant', self.mutant())
        self.assertNotEqual(self.diff(mutant), '')   # the machine's English reached the tracked files
        self.assertIn(marker(COPILOT, 'en'), self.read(mutant, COPILOT))


class FixesAfterReviewTest(FileLanguageCase):
    """F4A review: dry-run and `keep`, the warning only when the layer is the cause, the name of `file_variant`, git only when it matters."""

    def writer_output(self, build, repo, keep):
        from contextlib import redirect_stdout
        from io import StringIO
        config = cli.with_layers(cli.load_config(), layers.resolve_layers(repo))
        manifest = cli.load_yaml(repo / '.github' / '.skillsync.yaml')
        out = StringIO()
        with unittest.mock.patch.object(cli, 'generated_text', return_value=('text\n', keep)), redirect_stdout(out):
            build(repo, manifest, config, dry_run=True)
        return out.getvalue()

    def test_dry_run_does_not_announce_a_write_the_real_run_skips(self):
        self.checkout()
        self.configure(language='en')
        repo = self.repo('dry-keep', language='pl')
        for build, rel in ((cli.build_claude_md, 'CLAUDE.md'), (cli.build_cursor_rules, '.cursor/rules/')):
            self.assertIn('Would write', self.writer_output(build, repo, False), rel)   # control: the announcement exists
            self.assertNotIn('Would write', self.writer_output(build, repo, True), rel)

    def test_a_template_change_alone_is_not_announced_as_a_layer_change(self):
        repo = self.seeded_with_manual_core_en('o3-template')
        self.set_manifest(repo, language='pl')
        self.run_command(repo)
        self.commit_changes(repo, 'once')
        write(self.base / 'layers' / 'core-en' / 'instructions' / 'proj.md', 'PROJ-EN CHANGED\n')
        write(self.base / 'library' / 'instructions' / 'proj.md', 'PROJ-PL CHANGED\n')
        out = self.run_command(repo)
        self.assertNotIn(CHANGES_ONCE, out)
        self.assertIn('CHANGED', self.read(repo, COPILOT))   # control: the file did change

    def test_the_announcement_is_kept_when_the_layer_is_the_cause(self):
        repo = self.seeded_with_manual_core_en('o3-cause')
        self.set_manifest(repo, language='pl')
        self.assertTrue([line for line in self.run_command(repo).splitlines() if CHANGES_ONCE in line and shown(COPILOT) in line])

    def test_a_local_codex_file_that_the_writer_refuses_is_not_announced(self):
        repo = self.seeded_with_manual_core_en('o3-conflict')
        self.set_manifest(repo, language='pl')
        path = descend(repo, CODEX)
        text = path.read_text(encoding='utf-8')
        path.write_text(text.replace('PROJ-EN', 'PROJ-EN edited'), encoding='utf-8')   # hand edit: the state hash no longer matches
        out = self.run_command(repo)
        self.assertIn('[conflict]', out)
        self.assertFalse([line for line in out.splitlines() if CHANGES_ONCE in line and shown(CODEX) in line], out)

    def test_file_variant_names_do_not_shadow_file_set(self):
        import inspect
        self.assertNotIn('file_set', inspect.signature(cli.file_variant).parameters)
        self.checkout()
        self.configure(language='pl')
        layerset = layers.resolve_layers(self.repo('variant'))
        self.assertEqual(cli.file_variant(layerset, layerset), [])   # the set of the rule
        self.configure(language='en')
        derived = layers.resolve_layers(self.repo('variant-en'))
        self.assertEqual(cli.file_variant(derived, derived), tuple(derived.ids))   # a derived set: its ids

    def test_git_is_not_asked_when_the_state_cannot_change_the_output(self):
        self.checkout()
        self.configure(language='pl')
        listing, ignoring = self.git_calls_of(self.repo('nostate'))   # machine pl, no key: the same set for every state
        self.assertEqual((listing, ignoring), ([], []))
        self.configure(language='en')   # control: with an attached layer the state decides, so git is asked
        listing, _ignoring = self.git_calls_of(self.repo('nostate-control', language='pl'))
        self.assertEqual(len(listing), 1, listing)

    def git_calls_of(self, repo, command='link'):
        trace = child(self.root, f'git-trace-{repo.name}-{command}.log')
        self.run_command(repo, command, env={'GIT_TRACE': str(trace)})
        lines = trace.read_text(encoding='utf-8', errors='replace').splitlines()
        return ([line for line in lines if re.search(r'\bls-files\b', line) and ':(literal)' in line],
                [line for line in lines if re.search(r'\bcheck-ignore\b', line) and '--stdin' in line])

    seeded_with_manual_core_en = ExplicitCoreEnWithManifestPlTest.seeded_with_manual_core_en


if __name__ == '__main__':
    unittest.main()
